"""Launch dataset viewers as detached processes that log to a file."""

import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from imgui_lab4_interface.catalog import KINDS
from imgui_lab4_interface.config import Settings, data_dir
from imgui_lab4_interface.resources import record_launch

FLAGS_DETACHED = (
    subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    if sys.platform == "win32"
    else 0
)


def command(
    settings: Settings, kind: str, local: Path, unit: Optional[str] = None
) -> list[str]:
    """
    The command line that opens a dataset of kind at local, e.g. ["masknmf", "view", "<path>"]; unit opens one unit of a
    .mesc, e.g. "MSession_0/MUnit_3", where mbo would otherwise ask which.
    """
    tool, args, _ = KINDS[kind]
    executable = settings.command_mbo if tool == "mbo" else settings.command_masknmf
    return [executable, *args, str(local), *(["--unit", unit] if unit else [])]


def resolve(command: str) -> Optional[str]:
    """
    command's executable: the running environment's scripts folder first, so mbo and masknmf come from the
    environment lab4 was installed with, then PATH; None when neither has it.
    """
    return shutil.which(command, path=str(Path(sys.executable).parent)) or shutil.which(
        command
    )


def launch(argv: list[str]) -> Path:
    """Start argv detached and record it for the Processes page; returns its log file."""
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
    return log
