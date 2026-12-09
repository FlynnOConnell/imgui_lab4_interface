"""
Reads the pml_envs environment this window runs from, lists what an update would change, and starts the update.

pml_envs installs the suite into a folder (pyproject.toml, uv.lock, .venv) and keeps its spec on GitLab. An update
writes that spec into the folder and runs `uv sync --frozen --inexact`, which moves every package to its pin in the
new lock and leaves packages the lock does not name alone. pml_envs is optional here: a checkout run from its own
.venv has none, and `read` then says why there is nothing to update.
"""

import dataclasses
import importlib.util
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

import psutil

if importlib.util.find_spec("pml_envs") is not None:
    from pml_envs import environment as pml_environment
else:
    pml_environment = None

INSTALL_HINT = "curl -fsSL https://gitlab.com/losonczylab/pml_envs/-/raw/main/scripts/install.sh | bash"
# what an update does to a package, in the order the table lists them
KINDS = {
    "by hand": "installed by hand (another branch, a checkout); the update puts the released build back",
    "update": "a newer release is upstream",
    "new": "added upstream, not installed here yet",
    "dropped": "no longer in the suite upstream; it stays installed",
    "current": "at the released pin",
}
# pml-envs update ends its log with one of these lines
LOG_OK, LOG_ERROR = "synced ", "error: "
# an install that swaps torch puts in PyPI's build, CPU-only on Windows, so the confirm dialog always names these
NAMES_TORCH = ("torch", "torchvision")
CHECK_TORCH = "import torch; print(torch.__version__, torch.cuda.is_available())"
TIMEOUT_TORCH_S = 120.0


@dataclasses.dataclass
class Change:
    """
    One package and what an update does to it.

    Attributes:
        name: distribution name
        installed: the commit (git source) or version in .venv; empty when not installed
        target: the pin the update leaves installed
        kind: a key of KINDS
        git: whether it comes from a git repository, i.e. a lab package
    """

    name: str
    installed: str
    target: str
    kind: str
    git: bool


@dataclasses.dataclass
class Program:
    """Another running program started from the environment's .venv."""

    pid: int
    command: str


@dataclasses.dataclass
class Torch:
    """The torch build .venv imports and whether it sees a CUDA device; error is why the import failed."""

    version: str
    cuda: bool
    error: str


@dataclasses.dataclass
class LastUpdate:
    """How the last update from this window ended, read from the environment's update.log."""

    when: datetime
    ok: bool
    line: str
    path: Path


@dataclasses.dataclass
class Environment:
    """
    The environment this window runs from, compared with its spec on pml_envs main.

    Attributes:
        dir_env: the folder holding pyproject.toml, uv.lock and .venv
        source: the envs/<source> spec it follows
        extras: extras synced into .venv, which an update keeps
        changes: git packages and every package an update changes, ordered as KINDS
        error_remote: why the spec upstream could not be read; empty when it was
        programs: other programs running from .venv
        last_update: the last update's outcome; None when none ran from this window
        torch: the torch build in use; None when torch is not installed
        pyproject_differs: whether pyproject.toml here differs from upstream's, which an update replaces
    """

    dir_env: Path
    source: str
    extras: list[str]
    changes: list[Change]
    error_remote: str
    programs: list[Program]
    last_update: Optional[LastUpdate]
    torch: Optional[Torch]
    pyproject_differs: bool

    @property
    def pending(self) -> list[Change]:
        """The changes an update makes: everything but current and dropped packages."""
        return [c for c in self.changes if c.kind in ("by hand", "update", "new")]

    @property
    def blocked(self) -> str:
        """Why an update cannot start now; empty when it can."""
        if self.error_remote:
            return self.error_remote
        if not self.pending:
            return "nothing to update"
        if sys.platform == "win32" and self.programs:
            # uv cannot replace a .pyd or .exe a running process has loaded, and would stop half way
            return "close the other programs running from this environment first"
        return ""


def change_of(package) -> Change:
    """The Change for one pml_envs Package (name, locked, installed, remote, git, drifted, changed_upstream)."""
    target = package.remote if package.changed_upstream else package.locked
    if package.remote == "removed":
        kind, target = "dropped", package.installed
    elif package.drifted:
        kind = "by hand"
    elif package.changed_upstream:
        kind = "update" if package.installed else "new"
    else:
        kind = "current"
    return Change(
        name=package.name, installed=package.installed, target=target, kind=kind, git=package.git
    )


def is_under(dir_venv: Path, paths: list[str]) -> bool:
    """Whether any of a process's executable and first argument is a file inside dir_venv."""
    return any(path and Path(path).is_relative_to(dir_venv) for path in paths)


def read_programs(dir_venv: Path) -> list[Program]:
    """
    Other running programs started from dir_venv, oldest first.

    The first argument is checked beside the executable: on Linux and macOS a venv's python is a symlink, so the
    executable psutil reports is the interpreter outside the venv.
    """
    found = []
    for process in psutil.process_iter(["pid", "exe", "cmdline", "create_time"]):
        info = process.info
        cmdline = info["cmdline"] or []
        if info["pid"] == os.getpid() or not is_under(dir_venv, [info["exe"], *cmdline[:1]]):
            continue
        found.append((info["create_time"], Program(pid=info["pid"], command=" ".join(cmdline))))
    return [program for _, program in sorted(found, key=lambda pair: pair[0])]


def read_last_update(path_log: Path) -> Optional[LastUpdate]:
    """The outcome in path_log, judged by its last LOG_OK or LOG_ERROR line; None without the file or such a line."""
    if not path_log.is_file():
        return None
    lines = [
        line
        for line in path_log.read_text(errors="replace").splitlines()
        if line.startswith((LOG_OK, LOG_ERROR))
    ]
    if not lines:
        return None
    return LastUpdate(
        when=datetime.fromtimestamp(path_log.stat().st_mtime),
        ok=lines[-1].startswith(LOG_OK),
        line=lines[-1],
        path=path_log,
    )


def read_torch() -> Optional[Torch]:
    """
    Import torch in a python of its own and ask for its build and CUDA; None when torch is not installed.

    A process of its own keeps torch's memory and import time out of the window.
    """
    if importlib.util.find_spec("torch") is None:
        return None
    done = subprocess.run(
        [sys.executable, "-c", CHECK_TORCH], capture_output=True, text=True, timeout=TIMEOUT_TORCH_S
    )
    if done.returncode != 0:
        return Torch(version="", cuda=False, error=done.stderr.strip().splitlines()[-1])
    version, cuda = done.stdout.split()
    return Torch(version=version, cuda=cuda == "True", error="")


def read_pyproject_differs(dir_env: Path, source: str) -> bool:
    """Whether dir_env's pyproject.toml differs from envs/<source> on pml_envs main; False when upstream is unreachable."""
    try:
        upstream = pml_environment.fetch_spec(source)["pyproject.toml"]
    except OSError:
        return False
    return (dir_env / "pyproject.toml").read_text() != upstream


def missing() -> str:
    """Why this python has no environment to update; empty when it has one."""
    if pml_environment is None:
        return "pml_envs is not installed in this python"
    if pml_environment.resolve() is None:
        return f"{sys.prefix} was not made by the pml_envs installer"
    return ""


def read() -> Environment:
    """Compare the running environment with its spec upstream, over https; needs missing() empty."""
    dir_env = pml_environment.resolve()
    status = pml_environment.status(dir_env)
    order = list(KINDS)
    changes = sorted(
        (change_of(package) for package in status.packages),
        key=lambda c: (order.index(c.kind), not c.git, c.name),
    )
    return Environment(
        dir_env=dir_env,
        source=status.source,
        extras=status.extras,
        changes=changes,
        error_remote=status.error_remote,
        programs=read_programs(dir_env / ".venv"),
        last_update=read_last_update(dir_env / pml_environment.FILENAME_LOG),
        torch=read_torch(),
        pyproject_differs=read_pyproject_differs(dir_env, status.source),
    )


def argv_relaunch() -> list[str]:
    """The command that opens this window again from the same environment, without a console on Windows."""
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    return [
        str(pythonw if pythonw.is_file() else python),
        "-c",
        "from imgui_lab4_interface.app import run; run()",
    ]


def start_update(dir_env: Path) -> Path:
    """
    Start the update in its own process, which waits for this one to exit, syncs, and opens the window again.

    The caller must quit right after. Returns the log file the update writes.
    """
    return pml_environment.update_detached(dir_env, wait_pid=os.getpid(), then=argv_relaunch())


def lines_confirm(environment: Environment) -> list[str]:
    """What the update will do, one line each, for the confirm dialog."""
    pending = environment.pending
    lab = [c for c in pending if c.git or c.kind == "by hand" or c.name in NAMES_TORCH]
    lines = [f"update {environment.dir_env} to envs/{environment.source} on pml_envs main:"]
    for change in lab:
        was = change.installed or "not installed"
        note = "  (installed by hand; replaced)" if change.kind == "by hand" else ""
        lines.append(f"  {change.name}: {was} -> {change.target}{note}")
    others = len(pending) - len(lab)
    if others:
        lines.append(f"  and {others} other package{'s' if others != 1 else ''}, listed in the table")
    if environment.pyproject_differs:
        lines.append(
            f"pyproject.toml here differs from upstream's and is replaced; a copy goes to {environment.dir_env / '.pml-backup'}."
        )
    kept = ", ".join(environment.extras) or "none"
    lines.append(f"Extras stay: {kept}. Packages the suite does not name stay installed.")
    if environment.programs:
        count = len(environment.programs)
        lines.append(
            f"{count} other program{'s' if count != 1 else ''} from this environment keep the old code until restarted."
        )
    if (Path.home() / ".claude").is_dir():
        lines.append("The lab's Claude Code skills in ~/.claude/skills are refreshed; edited copies are kept.")
    lines.append("This window closes, and opens again when the update ends.")
    return lines
