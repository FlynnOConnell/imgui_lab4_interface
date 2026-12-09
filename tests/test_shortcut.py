import sys

import pytest

from imgui_lab4_interface import shortcut


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the .desktop entry is the Linux launcher")
def test_linux_launcher_runs_lab4_with_the_seahorse_icon(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setenv("IMGUI_LAB4_HOME", str(tmp_path / "home"))
    filepath_exe = tmp_path / "env dir" / "bin" / "lab4"

    filepath_entry = shortcut.create_linux_launcher(filepath_exe)

    assert filepath_entry == tmp_path / "share" / "applications" / "lab4-studio.desktop"
    lines = filepath_entry.read_text().splitlines()
    assert f'Exec="{filepath_exe}"' in lines
    filepath_icon = tmp_path / "home" / "icon.png"
    assert f"Icon={filepath_icon}" in lines
    assert "StartupWMClass=lab4-studio" in lines
    assert filepath_icon.read_bytes() == (shortcut.DIR_IMAGES / "icon.png").read_bytes()
