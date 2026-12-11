import subprocess
import sys

from imgui_lab4_interface import Settings, viewers
from imgui_lab4_interface.app import Lab4App, kind_of
from imgui_lab4_interface.catalog import classify_local


def test_a_path_opens_in_the_viewer_for_what_it_holds(tmp_path):
    (tmp_path / "movie.tif").write_bytes(b"")
    (tmp_path / "run").mkdir()
    (tmp_path / "run" / "config.json").write_text("{}")
    (tmp_path / "run" / "demixing_results.hdf5").write_bytes(b"")
    (tmp_path / "s2p" / "plane0").mkdir(parents=True)
    (tmp_path / "s2p" / "plane0" / "ops.npy").write_bytes(b"")
    (tmp_path / "trace.npy").write_bytes(b"")
    settings = Settings(command_masknmf="/env/bin/masknmf")

    assert [
        classify_local(tmp_path / name)
        for name in ("movie.tif", "run", "s2p", "trace.npy")
    ] == ["tiff", "masknmf-run", "suite2p-run", None]
    assert viewers.command_open(settings, tmp_path / "run", None, []) == (
        "masknmf",
        ["/env/bin/masknmf", "view", str(tmp_path / "run")],
    )
    assert viewers.command_open(settings, tmp_path / "trace.npy", None, []) == (
        "mbo",
        ["mbo", str(tmp_path / "trace.npy")],
    )
    assert viewers.command_open(
        settings, tmp_path / "run", "mbo", ["view", "--metadata"]
    ) == ("mbo", ["mbo", "view", "--metadata", str(tmp_path / "run")])
    assert kind_of(str(tmp_path / "missing.tif")) == (
        str(tmp_path / "missing.tif"),
        False,
        None,
    )


def test_beta_pages_stay_off_until_turned_on(tmp_path, monkeypatch):
    monkeypatch.setenv("IMGUI_LAB4_HOME", str(tmp_path))
    app = Lab4App(Settings())
    assert (app.shows("slices"), app.shows("results"), app.shows("settings")) == (
        False,
        True,
        True,
    )
    app.settings.pages.update(slices=True, results=False)
    assert (app.shows("slices"), app.shows("results")) == (True, False)


def test_a_viewer_that_exits_while_starting_is_reported_with_the_end_of_its_log(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("IMGUI_LAB4_HOME", str(tmp_path))
    app = Lab4App(Settings())
    log = tmp_path / "viewer.log"
    with log.open("w") as out:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                "import sys; print('cannot read raw.bin'); sys.exit(3)",
            ],
            stdout=out,
        )
    app.watch_launch(name="raw.bin", viewer="Studio viewer", process=process, log=log)
    assert (app.message, app.failed) == (
        f"starting Studio viewer on raw.bin (log: {log})",
        False,
    )
    process.wait()
    app.check_launch()
    assert app.failed
    assert app.message.startswith("Studio viewer did not open raw.bin: exit code 3")
    assert app.launched["tail"] == "cannot read raw.bin"
    assert app.launched["report"].endswith(f"log: {log}\n\ncannot read raw.bin")
    app.executor.shutdown(wait=True)
    app.executor_long.shutdown(wait=True)
