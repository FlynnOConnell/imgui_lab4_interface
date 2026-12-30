import os
from pathlib import Path

import h5py
import numpy as np
import pytest
from imgui_bundle import hello_imgui, imgui, immapp

from imgui_lab4_interface.processing import (
    Processing,
    find_mesc,
    list_units,
    processed_folder,
    vnoiser_command,
)
from test_headless_render import enable_textures
from test_transfer_page import destination, settle, transfer_app

# stands in for mbo: `mbo vnoiser <name>.mesc ...` writes <name>_processed/vnoiser/results.txt, then exits as told
FAKE_MBO = """#!/bin/sh
folder="${2%.*}_processed/vnoiser"
mkdir -p "$folder" && echo "$@" > "$folder/results.txt"
exit EXIT_CODE
"""


def write_mesc(path, units: dict) -> None:
    """A .mesc with only what list_units reads: per unit a Channel_0 of (frames, 2, 2) and its header attributes."""
    with h5py.File(path, "w") as f:
        for key, (frames, attrs) in units.items():
            group = f.create_group(key)
            group.create_dataset(
                "Channel_0", data=np.zeros((frames, 2, 2), dtype=np.uint16)
            )
            for name, value in attrs.items():
                group.attrs[name] = value


UNITS = {
    "MSession_0/MUnit_14": (
        500,
        {
            "ImageRoleDebugString": b"measurement",
            "TStepInMs": 1.29,
            "Comment": b"0.35,770Hz",
            "MethodType": 10,
        },
    ),
    "MSession_0/MUnit_9": (
        300,
        {"ImageRoleDebugString": b"measurement", "TStepInMs": 0.87, "MethodType": 8},
    ),
    "MSession_0/MUnit_4": (
        602,
        {"ImageRoleDebugString": b"measurement", "TStepInMs": 13.5, "MethodType": 11},
    ),
    "MSession_0/MUnit_13": (
        1,
        {"ImageRoleDebugString": b"measurement", "TStepInMs": 1966.0},
    ),
    "MSession_0/MUnit_18": (10, {"ImageRoleDebugString": b"measurement"}),
    "MSession_1/MUnit_23": (
        500,
        {"ImageRoleDebugString": b"motionCorrection", "TStepInMs": 1.29},
    ),
}


def fake_mbo(tmp_path, exit_code: int = 0) -> Path:
    path = tmp_path / "mbo"
    path.write_text(FAKE_MBO.replace("EXIT_CODE", str(exit_code)))
    path.chmod(0o755)
    return path


def test_list_units_reads_the_headers(tmp_path):
    write_mesc(tmp_path / "scan.mesc", UNITS)
    units = list_units(tmp_path / "scan.mesc")
    assert [u.key for u in units] == [
        "MSession_0/MUnit_4",
        "MSession_0/MUnit_9",
        "MSession_0/MUnit_13",
        "MSession_0/MUnit_14",
        "MSession_0/MUnit_18",
        "MSession_1/MUnit_23",
    ]
    unit = units[3]
    assert (unit.role, unit.frames, unit.comment, unit.method) == (
        "measurement",
        500,
        "0.35,770Hz",
        10,
    )
    assert unit.fs == pytest.approx(1000 / 1.29) and unit.seconds == pytest.approx(
        0.645
    )


def test_find_mesc_in_files_and_folders(tmp_path):
    (tmp_path / "day" / "sub").mkdir(parents=True)
    for path in (
        tmp_path / "a.mesc",
        tmp_path / "day" / "sub" / "b.MESC",
        tmp_path / "day" / "notes.txt",
    ):
        path.write_bytes(b"")
    found = find_mesc(
        [tmp_path / "a.mesc", tmp_path / "day", tmp_path / "day" / "notes.txt"]
    )
    assert [relative for _, relative in found] == ["a.mesc", "day/sub/b.MESC"]


def test_vnoiser_registers_then_runs_and_writes_beside_the_mesc():
    mesc = Path("/data/scan.mesc")
    assert vnoiser_command("mbo", mesc) == [
        "mbo",
        "vnoiser",
        "/data/scan.mesc",
        "--recommended",
        "--register",
    ]
    assert processed_folder(mesc) == Path("/data/scan_processed")


skip_windows = pytest.mark.skipif(os.name == "nt", reason="the fake mbo is a sh script")


@skip_windows
def test_processing_runs_each_mesc_and_returns_their_folders(tmp_path):
    mescs = [tmp_path / "a.mesc", tmp_path / "b.mesc"]
    for mesc in mescs:
        mesc.write_bytes(b"")
    run = Processing(str(fake_mbo(tmp_path)), mescs, tmp_path / "logs" / "run.log")
    assert run.run() == [tmp_path / "a_processed", tmp_path / "b_processed"]
    assert (run.done, run.fraction) == (2, 1.0)
    written = tmp_path / "a_processed" / "vnoiser" / "results.txt"
    assert written.read_text().split() == vnoiser_command("mbo", mescs[0])[1:]
    assert (tmp_path / "logs" / "run.log").read_text().count("$ ") == 2


@skip_windows
def test_a_failed_run_stops_before_the_next_mesc(tmp_path):
    mescs = [tmp_path / "a.mesc", tmp_path / "b.mesc"]
    for mesc in mescs:
        mesc.write_bytes(b"")
    run = Processing(str(fake_mbo(tmp_path, 3)), mescs, tmp_path / "run.log")
    with pytest.raises(RuntimeError, match=r"stopped on a\.mesc \(exit 3\)"):
        run.run()
    assert run.done == 0 and not (tmp_path / "b_processed").exists()


def processing_app(tmp_path, monkeypatch, exit_code: int = 0):
    app = transfer_app(tmp_path, monkeypatch)
    write_mesc(tmp_path / "scan.mesc", UNITS)
    app.sources = [str(tmp_path / "scan.mesc")]
    app.process = True
    app.settings.command_mbo = str(fake_mbo(tmp_path, exit_code))
    destination(app, "/biohpc/data2/M231")
    app.read_mesc()
    settle(app)
    return app


def send(app) -> None:
    app.act()
    settle(app)
    app.confirm["run"](*app.confirm["args"])
    settle(app)


@skip_windows
def test_each_mesc_is_sent_with_its_processed_folder(tmp_path, monkeypatch):
    app = processing_app(tmp_path, monkeypatch)
    assert app.problems() == []
    assert app.label_action().endswith("Send 1 item, run vnoiser on 1 .mesc")
    send(app)
    assert not app.failed, app.message
    sent = tmp_path / "mount" / "data2" / "M231"
    assert (sent / "scan.mesc").is_file()
    assert (sent / "scan_processed" / "vnoiser" / "results.txt").is_file()
    assert not (sent / "scan_processed.lab4.json").exists()
    assert app.processing is None and app.transfer is None


@skip_windows
def test_a_failed_run_sends_nothing(tmp_path, monkeypatch):
    app = processing_app(tmp_path, monkeypatch, exit_code=2)
    send(app)
    assert app.failed and "stopped on scan.mesc (exit 2)" in app.message
    assert app.message.endswith("nothing sent")
    assert not (tmp_path / "mount" / "data2" / "M231" / "scan.mesc").exists()


def test_processing_needs_a_mesc_and_mbo(tmp_path, monkeypatch):
    app = processing_app(tmp_path, monkeypatch)
    missing = tmp_path / "nowhere" / "mbo"
    app.settings.command_mbo = str(missing)
    assert app.problems() == [f"{missing} not found; set it in Settings > Viewers"]
    app.sources = [str(tmp_path / "rec.tif")]
    assert app.problems() == ["looking for .mesc files..."]
    app.read_mesc()
    settle(app)
    assert app.problems() == ["no .mesc files in the sources"]


class TransferDriver:
    """Draws the transfer page, step 4 and a processing run in progress included, for three frames."""

    def __init__(self, app):
        self.app = app
        self.frames = 0

    def __call__(self) -> None:
        self.frames += 1
        imgui.begin("transfer")
        self.app.draw_transfer()
        imgui.end()
        if self.frames >= 3:
            hello_imgui.get_runner_params().app_shall_exit = True


def test_processing_widgets_render(tmp_path, monkeypatch):
    app = processing_app(tmp_path, monkeypatch)
    app.processing = Processing("mbo", [tmp_path / "scan.mesc"], tmp_path / "run.log")
    draw = TransferDriver(app)

    params = hello_imgui.RunnerParams()
    params.platform_backend_type = hello_imgui.PlatformBackendType.null
    params.renderer_backend_type = hello_imgui.RendererBackendType.null
    params.ini_folder_type = hello_imgui.IniFolderType.temp_folder
    params.ini_filename = "imgui_lab4_interface_processing_test.ini"
    params.callbacks.post_init = enable_textures
    params.callbacks.show_gui = draw
    try:
        immapp.run(params)
    except Exception as e:
        pytest.skip(f"null backend unavailable: {e}")
    assert draw.frames == 3
