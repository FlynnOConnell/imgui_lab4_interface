"""Launch dataset viewers as detached processes that log to a file."""

import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from imgui_lab4_interface.catalog import KINDS, classify_local
from imgui_lab4_interface.config import Settings, data_dir
from imgui_lab4_interface.resources import record_launch

# viewer: the Settings field holding its command, and its name in the window. A new viewer (fiji, napari, suite2p)
# is a Settings field and an entry here, then KINDS entries for what it opens.
VIEWERS = {
    "mbo": ("command_mbo", "Studio viewer"),
    "masknmf": ("command_masknmf", "fastophys viewer"),
}

FLAGS_DETACHED = (
    subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    if sys.platform == "win32"
    else 0
)


def command(
    settings: Settings, kind: str, local: Path, unit: Optional[str] = None
) -> list[str]:
    """
    The command line that opens a dataset of kind at local, e.g. ["fastophys", "view", "<path>"]; unit opens one unit of a
    .mesc, e.g. "MSession_0/MUnit_3", where mbo would otherwise ask which.
    """
    tool, args, _ = KINDS[kind]
    executable = getattr(settings, VIEWERS[tool][0])
    return [executable, *args, str(local), *(["--unit", unit] if unit else [])]


def viewer_for(kind: Optional[str]) -> str:
    """The viewer that opens kind; the Studio viewer (mbo) for a kind KINDS does not list."""
    return "mbo" if kind is None else KINDS[kind][0]


def label_open(kind: str) -> str:
    """The button that opens kind: "Open" for the Studio viewer, else naming the program."""
    return "Open" if viewer_for(kind) == "mbo" else "Open in fastophys"


def command_open(
    settings: Settings, path: Path, viewer: Optional[str], args: list[str]
) -> tuple[str, list[str]]:
    """
    The viewer and the command that open path in it, with args before the path; viewer None picks the viewer and its
    arguments from path's kind.
    """
    if viewer is None:
        kind = classify_local(path)
        if kind is not None:
            return viewer_for(kind), command(settings, kind, path)
        viewer, args = "mbo", []
    return viewer, [getattr(settings, VIEWERS[viewer][0]), *args, str(path)]


def resolve(command: str) -> Optional[str]:
    """
    command's executable: the running environment's scripts folder first, so mbo and fastophys come from the
    environment lab4 was installed with, then PATH; None when neither has it.
    """
    return shutil.which(command, path=str(Path(sys.executable).parent)) or shutil.which(
        command
    )


def launch(argv: list[str]) -> tuple[subprocess.Popen, Path]:
    """Start argv detached and record it for the Processes page; returns the process and its log file."""
    executable = resolve(argv[0])
    if executable is None:
        raise FileNotFoundError(
            f"{argv[0]} not found; set its path in Settings > Viewers"
        )
    logs = data_dir() / "logs"
    logs.mkdir(exist_ok=True)
    log = logs / f"{datetime.now():%Y%m%dT%H%M%S}_{Path(argv[0]).stem}.log"
    with log.open("w") as out:
        process = subprocess.Popen(
            [executable, *argv[1:]],
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            creationflags=FLAGS_DETACHED,
            start_new_session=sys.platform != "win32",
        )
    record_launch(pid=process.pid, argv=[executable, *argv[1:]], log=log)
    return process, log


def read_log_tail(log: Path, lines: int = 6) -> str:
    """The last lines of a launch log, for the message when a viewer exits."""
    return "\n".join(log.read_text(errors="replace").strip().splitlines()[-lines:])
