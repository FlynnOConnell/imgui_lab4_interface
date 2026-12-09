"""
Creates the Studio launcher with the seahorse icon: an app-menu entry on Linux, a Desktop shortcut on Windows.

    lab4-shortcut

The pml_envs installer runs it after a sync and prints the one line it writes to stdout.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

from imgui_lab4_interface.config import data_dir

NAME_APP = "Studio"
COMMENT_APP = "Transfers, Lab4 metadata, results and viewers"
## NOTE: the desktop entry's file name, its StartupWMClass and the window's WM_CLASS instance (app.run) are this
## one string; GNOME and KDE show the launcher's icon on the open window only when they agree
ID_LAUNCHER = "lab4-studio"
DIR_IMAGES = Path(__file__).parent / "assets" / "images"


def filepath_lab4() -> Path:
    """The lab4 command of the environment this python runs from."""
    executable = shutil.which("lab4", path=str(Path(sys.executable).parent))
    if executable is None:
        raise RuntimeError(f"no lab4 command beside {sys.executable}")
    return Path(executable)


def copy_icon(suffix: str) -> Path:
    """Copy the packaged icon into the data dir, so the launcher keeps it across updates; returns the copy."""
    filepath_icon = data_dir() / f"icon{suffix}"
    shutil.copyfile(DIR_IMAGES / f"icon{suffix}", filepath_icon)
    return filepath_icon


def create_linux_launcher(filepath_exe: Path) -> Path:
    """Write the desktop entry into the user's applications folder; returns its path."""
    dir_data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    filepath_entry = dir_data / "applications" / f"{ID_LAUNCHER}.desktop"
    filepath_entry.parent.mkdir(parents=True, exist_ok=True)
    filepath_entry.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={NAME_APP}\n"
        f"Comment={COMMENT_APP}\n"
        f'Exec="{filepath_exe}"\n'
        f"Icon={copy_icon('.png')}\n"
        f"StartupWMClass={ID_LAUNCHER}\n"
        "Terminal=false\n"
        "Categories=Science;\n",
        encoding="utf-8",
    )
    return filepath_entry


def create_windows_shortcut(filepath_exe: Path) -> Path:
    """Write Studio.lnk onto the Desktop, started through wscript so no console opens; returns its path."""
    filepath_vbs = data_dir() / "lab4_launcher.vbs"
    filepath_vbs.write_text(
        f'CreateObject("WScript.Shell").Run """{filepath_exe}""", 0, False\r\n',
        encoding="ascii",
    )
    ## NOTE: the paths go through the environment, since quoting them into the powershell source breaks on spaces
    script = (
        "$ErrorActionPreference='Stop'\n"
        "$lnk=Join-Path ([Environment]::GetFolderPath('Desktop')) ($env:LAB4_SC_NAME + '.lnk')\n"
        "$sc=(New-Object -ComObject WScript.Shell).CreateShortcut($lnk)\n"
        "$sc.TargetPath='wscript.exe'\n"
        "$sc.Arguments='\"' + $env:LAB4_SC_VBS + '\"'\n"
        "$sc.WorkingDirectory=[Environment]::GetFolderPath('UserProfile')\n"
        "$sc.IconLocation=$env:LAB4_SC_ICON\n"
        "$sc.Description=$env:LAB4_SC_COMMENT\n"
        "$sc.Save()\n"
        "Write-Output $lnk\n"
    )
    done = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env={
            **os.environ,
            "LAB4_SC_NAME": NAME_APP,
            "LAB4_SC_VBS": str(filepath_vbs),
            "LAB4_SC_ICON": str(copy_icon(".ico")),
            "LAB4_SC_COMMENT": COMMENT_APP,
        },
        capture_output=True,
        text=True,
        check=True,
    )
    return Path(done.stdout.strip())


def create_shortcut() -> Path:
    """Make this platform's launcher for the running environment's lab4; returns its path."""
    if sys.platform == "win32":
        return create_windows_shortcut(filepath_lab4())
    if sys.platform.startswith("linux"):
        return create_linux_launcher(filepath_lab4())
    raise RuntimeError(f"no launcher is made on {sys.platform}")


def main() -> None:
    print(create_shortcut())
