"""A confined command against the kernel it runs on."""

import os
import subprocess
import sys

import pytest

from imgui_lab4_interface import confine

SCRIPT = """
import os, sys
for name, action in (
    ("write mine", lambda: open("mine/new", "w")),
    ("read theirs", lambda: open("theirs/a").read()),
    ("write theirs", lambda: open("theirs/a", "w")),
    ("add to theirs", lambda: open("theirs/new", "w")),
    ("delete theirs", lambda: os.remove("theirs/a")),
    ("write through a link", lambda: open("mine/link", "w")),
    ("read hidden", lambda: open("hidden/a").read()),
    ("write from a child", lambda: os.system("echo x > theirs/a") and open("theirs/a", "w")),
):
    try:
        action()
    except PermissionError:
        continue
    print(name)
"""


@pytest.mark.parametrize("abi", [1, sys.maxsize])
def test_a_confined_command_writes_only_where_it_may(tmp_path, abi):
    try:
        confine.version()
    except OSError as e:
        pytest.skip(str(e))
    for name in ("mine", "theirs", "hidden"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "a").write_text("kept")
    (tmp_path / "mine" / "link").symlink_to(tmp_path / "theirs" / "a")
    system = [
        p for p in ("/usr", "/lib", "/lib64", "/bin", "/etc") if os.path.exists(p)
    ]
    read = [*system, sys.prefix, sys.base_prefix, str(tmp_path / "theirs")]
    result = subprocess.run(
        [
            *(sys.executable, "-I", confine.__file__, "--abi", str(abi)),
            *(f"--read={p}" for p in read),
            *(f"--write={p}" for p in (tmp_path / "mine", "/dev")),
            *("--", sys.executable, "-c", SCRIPT),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["write mine", "read theirs"]
    assert (tmp_path / "theirs" / "a").read_text() == "kept"
