"""`lab4-shortcut`: a launcher with the PML seahorse icon that opens the `lab4` window from this environment."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .config import data_dir

NAME = "Lab4 BioHPC"
COMMENT = "Move PML data to BioHPC with Lab4 metadata"
# hello_imgui reads the window icon from app_settings/icon.png under the assets folder
DIR_ASSETS = Path(__file__).resolve().parent / "assets"
# NOTE: glfw sets the window's Wayland app_id and X11 WM_CLASS to its title, app.TITLE_WINDOW;
# StartupWMClass must match it for docks to group the window under this launcher
CLASS_WINDOW = "Lab4 · BioHPC"


def copy_icon(suffix: str) -> Path:
    """Copy the bundled icon into the data folder, so the launcher keeps it when the package is reinstalled."""
    path = data_dir() / f"icon{suffix}"
    shutil.copyfile(DIR_ASSETS / "app_settings" / f"icon{suffix}", path)
    return path


def create_linux() -> Path:
    """Write ``lab4.desktop`` to ``~/.local/share/applications``, where app launchers and menus list it."""
    exe = Path(sys.executable).parent / "lab4"
    if not exe.is_file():
        raise RuntimeError(
            f"{exe} does not exist; install imgui_lab4_interface in this environment first"
        )
    base = os.environ.get("XDG_DATA_HOME")
    folder = (Path(base) if base else Path.home() / ".local" / "share") / "applications"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "lab4.desktop"
    path.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={NAME}\n"
        f"Comment={COMMENT}\n"
        f"Exec={exe}\n"
        f"Icon={copy_icon('.png')}\n"
        f"StartupWMClass={CLASS_WINDOW}\n"
        "Terminal=false\n"
        "Categories=Utility;\n",
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


def create_windows() -> Path:
    """Put ``Lab4 BioHPC.lnk`` on the Desktop; it runs pythonw, so no console window opens."""
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        raise RuntimeError(f"{pythonw} does not exist")
    # values pass as environment variables, so paths with spaces or quotes need no escaping
    script = (
        "$ErrorActionPreference='Stop'\n"
        "$lnk=Join-Path ([Environment]::GetFolderPath('Desktop')) ($env:LAB4_NAME + '.lnk')\n"
        "$sc=(New-Object -ComObject WScript.Shell).CreateShortcut($lnk)\n"
        "$sc.TargetPath=$env:LAB4_PYTHONW\n"
        "$sc.Arguments='-c \"from imgui_lab4_interface.app import run; run()\"'\n"
        "$sc.WorkingDirectory=[Environment]::GetFolderPath('UserProfile')\n"
        "$sc.IconLocation=$env:LAB4_ICON\n"
        "$sc.Description=$env:LAB4_COMMENT\n"
        "$sc.Save()\n"
        "Write-Output $lnk\n"
    )
    env = dict(
        os.environ,
        LAB4_NAME=NAME,
        LAB4_PYTHONW=str(pythonw),
        LAB4_ICON=str(copy_icon(".ico")),
        LAB4_COMMENT=COMMENT,
    )
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        env=env,
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip())
    return Path(result.stdout.strip())


def main() -> None:
    """`lab4-shortcut`: create the launcher for this platform and print its path."""
    argparse.ArgumentParser(
        prog="lab4-shortcut",
        description=f"Add a '{NAME}' launcher with the PML seahorse icon: the app menu on Linux, the Desktop on Windows.",
    ).parse_args()
    if sys.platform == "win32":
        print(create_windows())
    elif sys.platform.startswith("linux"):
        print(create_linux())
    else:
        raise SystemExit(f"lab4-shortcut does not support {sys.platform}")
