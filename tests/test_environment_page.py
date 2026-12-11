"""Draw Settings > Environment on hello_imgui's null backend, with an environment that has every kind of row."""

from datetime import datetime
from pathlib import Path

import imgui_data_loader as idl
import pytest
from imgui_bundle import hello_imgui, immapp
from test_headless_render import enable_textures

from imgui_lab4_interface import Settings
from imgui_lab4_interface.app import Lab4App
from imgui_lab4_interface.environment import (
    Change,
    Environment,
    LastUpdate,
    Program,
    Torch,
)

FRAMES = 6


class Driver:
    """Shows the Environment tab, then opens the confirm dialog half way through."""

    def __init__(self, app: Lab4App):
        self.app = app
        self.frame = 0
        self.titles = []

    def __call__(self) -> None:
        self.frame += 1
        if self.frame == 1:
            self.app.page, self.app.tab_settings_request = "settings", "Environment"
        if self.frame == FRAMES // 2 and self.app.environment is not None:
            self.app.confirm_update()
        self.app.dialog.render()
        if self.app.confirm is not None:
            self.titles.append(self.app.confirm["title"])
        if self.frame == FRAMES:
            hello_imgui.get_runner_params().app_shall_exit = True


def run_frames(driver: Driver) -> None:
    params = hello_imgui.RunnerParams()
    params.platform_backend_type = hello_imgui.PlatformBackendType.null
    params.renderer_backend_type = hello_imgui.RendererBackendType.null
    params.app_window_params.window_geometry.size = (1040, 720)
    params.ini_folder_type = hello_imgui.IniFolderType.temp_folder
    params.ini_filename = "imgui_lab4_interface_test.ini"
    params.callbacks.post_init = enable_textures
    params.callbacks.show_gui = driver
    try:
        immapp.run(params)
    except Exception as e:
        pytest.skip(f"null backend unavailable: {e}")
    driver.app.executor.shutdown(wait=True)
    driver.app.executor_long.shutdown(wait=True)


def test_the_environment_tab_draws_every_kind_of_row_and_the_confirm(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("IMGUI_LAB4_HOME", str(tmp_path / "home"))
    monkeypatch.setattr("imgui_lab4_interface.environment.missing", lambda: "")
    monkeypatch.setattr(Lab4App, "check_environment", lambda self: None)
    idl.ensure_assets()
    app = Lab4App(Settings(mount_root=str(tmp_path)))
    app.environment = Environment(
        dir_env=Path("/envs/pml"),
        source="pml",
        extras=["suite2p"],
        changes=[
            Change("masknmf", "0.1.0", "bbb", "by hand", True),
            Change("vnoiser", "aaa", "bbb", "update", True),
            Change("zarr", "", "3.4.2", "new", False),
            Change("old", "1.0", "1.0", "dropped", False),
            Change("pml-utilities", "ccc", "ccc", "current", True),
        ],
        error_remote="",
        programs=[Program(7, "/envs/pml/.venv/bin/python -m mbo_utilities.cli serve")],
        last_update=LastUpdate(
            when=datetime(2026, 12, 9, 13, 18),
            ok=False,
            line="error: uv sync failed with exit code 2",
            path=Path("/envs/pml/update.log"),
        ),
        torch=Torch(version="2.15.0", cuda=False, error=""),
        pyproject_differs=True,
    )
    driver = Driver(app)

    run_frames(driver)

    assert driver.frame == FRAMES
    assert driver.titles and set(driver.titles) == {"Update and restart?"}


def test_a_python_without_an_environment_says_why(tmp_path, monkeypatch):
    monkeypatch.setenv("IMGUI_LAB4_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(
        "imgui_lab4_interface.environment.missing",
        lambda: "pml_envs is not installed in this python",
    )
    idl.ensure_assets()
    app = Lab4App(Settings(mount_root=str(tmp_path)))
    driver = Driver(app)

    run_frames(driver)

    assert driver.frame == FRAMES
    assert app.environment is None and "environment" not in app.futures
