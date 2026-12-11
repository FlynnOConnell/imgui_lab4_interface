import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from imgui_lab4_interface import environment
from imgui_lab4_interface.environment import Change, Environment, Program


def package(
    name, locked, installed, remote, git=True, drifted=False, changed_upstream=False
):
    """A stand-in for pml_envs.environment.Package, which this checkout's environment may not have."""
    return SimpleNamespace(
        name=name,
        locked=locked,
        installed=installed,
        remote=remote,
        git=git,
        drifted=drifted,
        changed_upstream=changed_upstream,
    )


def found(
    changes, programs=(), error_remote="", pyproject_differs=False
) -> Environment:
    return Environment(
        dir_env=Path("/envs/pml"),
        source="pml",
        extras=["suite2p"],
        changes=list(changes),
        error_remote=error_remote,
        programs=list(programs),
        last_update=None,
        torch=None,
        pyproject_differs=pyproject_differs,
    )


def test_a_released_package_with_a_newer_pin_upstream_is_an_update():
    change = environment.change_of(
        package("masknmf", "aaa", "aaa", "bbb", changed_upstream=True)
    )
    assert (change.kind, change.installed, change.target) == ("update", "aaa", "bbb")


def test_a_package_installed_by_hand_goes_back_to_the_released_pin():
    swapped = environment.change_of(
        package("masknmf", "aaa", "0.1.0", "aaa", drifted=True)
    )
    assert (swapped.kind, swapped.target) == ("by hand", "aaa")
    both = environment.change_of(
        package("masknmf", "aaa", "0.1.0", "bbb", drifted=True, changed_upstream=True)
    )
    assert (both.kind, both.target) == ("by hand", "bbb")


def test_new_dropped_and_current_packages():
    new = environment.change_of(
        package("zarr", "", "", "3.4.2", git=False, changed_upstream=True)
    )
    assert (new.kind, new.target) == ("new", "3.4.2")
    dropped = environment.change_of(
        package("old", "1.0", "1.0", "removed", git=False, changed_upstream=True)
    )
    assert (dropped.kind, dropped.target) == ("dropped", "1.0")
    assert (
        environment.change_of(package("vnoiser", "aaa", "aaa", "aaa")).kind == "current"
    )


def test_only_changes_an_update_makes_are_pending():
    current = Change("vnoiser", "aaa", "aaa", "current", True)
    dropped = Change("old", "1.0", "1.0", "dropped", False)
    update = Change("masknmf", "aaa", "bbb", "update", True)
    assert found([current, dropped]).blocked == "nothing to update"
    assert found([current, dropped, update]).pending == [update]
    assert found([update]).blocked == ""
    assert (
        found([update], error_remote="cannot read the spec").blocked
        == "cannot read the spec"
    )


def test_other_programs_block_the_update_on_windows_only(monkeypatch):
    update = Change("masknmf", "aaa", "bbb", "update", True)
    busy = found([update], programs=[Program(7, "python -m mbo_utilities.cli serve")])
    monkeypatch.setattr(sys, "platform", "linux")
    assert busy.blocked == ""
    monkeypatch.setattr(sys, "platform", "win32")
    assert "close the other programs" in busy.blocked


def test_a_program_counts_by_its_executable_or_its_first_argument():
    dir_venv = Path("/envs/pml/.venv")
    assert environment.is_under(
        dir_venv, ["/usr/bin/python3.12", "/envs/pml/.venv/bin/python"]
    )
    assert environment.is_under(dir_venv, ["/envs/pml/.venv/bin/python", None])
    assert not environment.is_under(
        dir_venv, ["/usr/bin/python3.12", "/envs/pml-old/.venv/bin/python"]
    )
    assert not environment.is_under(dir_venv, [None])


def test_this_process_is_not_one_of_the_other_programs():
    programs = environment.read_programs(Path(sys.prefix))
    assert os.getpid() not in [program.pid for program in programs]


def test_the_last_update_is_judged_by_the_logs_last_outcome_line(tmp_path):
    log = tmp_path / "update.log"
    assert environment.read_last_update(log) is None
    log.write_text("waiting for process 12 to exit\n + zarr==3.4.2\n")
    assert environment.read_last_update(log) is None
    log.write_text(
        "waiting for process 12 to exit\nerror: uv sync failed with exit code 2\n"
    )
    failed = environment.read_last_update(log)
    assert (failed.ok, failed.line) == (False, "error: uv sync failed with exit code 2")
    assert isinstance(failed.when, datetime)
    log.write_text(
        "Installed 1 package in 9ms\nsynced /envs/pml to envs/pml on pml_envs main\n"
    )
    assert environment.read_last_update(log).ok


def test_the_confirm_names_lab_packages_torch_and_what_is_replaced():
    lines = environment.lines_confirm(
        found(
            [
                Change("masknmf", "0.1.0", "bbb", "by hand", True),
                Change("vnoiser", "aaa", "bbb", "update", True),
                Change("torch", "2.15.0", "2.11.0+cu128", "by hand", False),
                Change("zarr", "3.4.1", "3.4.2", "update", False),
                Change("pml-utilities", "ccc", "ccc", "current", True),
            ],
            programs=[Program(7, "mbo serve")],
            pyproject_differs=True,
        )
    )
    text = "\n".join(lines)
    assert "masknmf: 0.1.0 -> bbb  (installed by hand; replaced)" in text
    assert "vnoiser: aaa -> bbb" in text
    assert "torch: 2.15.0 -> 2.11.0+cu128  (installed by hand; replaced)" in text
    assert "and 1 other package, listed in the table" in text
    assert "pml-utilities" not in text
    assert "pyproject.toml here differs" in text
    assert "Extras stay: suite2p" in text
    assert "1 other program from this environment" in text


def test_a_python_without_pml_envs_has_nothing_to_update(monkeypatch):
    monkeypatch.setattr(environment, "pml_environment", None)
    assert environment.missing() == "pml_envs is not installed in this python"
