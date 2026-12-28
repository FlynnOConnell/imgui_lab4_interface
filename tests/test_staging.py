"""Staged work kept, replaced and deleted on a made-up /biohpc."""

import os
import time
from pathlib import Path

import pytest

pytest.importorskip("mbo_utilities.annotation.paths")

from imgui_lab4_interface import staging
from imgui_lab4_interface.storage import MountedStorage

FOLDERS = ["/biohpc/data4/ann", "/biohpc/data5/ann"]
RECORDINGS = ("/biohpc/data5/ann/day1/own.mesc", "/biohpc/data4/bo/theirs.mesc")
STAGING = "/biohpc/data4/ann/staging"


def write(path: Path, text: str, age: float = 60) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    os.utime(path, (time.time() - age,) * 2)


@pytest.fixture
def staged(tmp_path):
    """Two recordings, one the user's own, each with a store of ROIs and a table in staging."""
    storage = MountedStorage(str(tmp_path / "mount"), "/biohpc")
    storage.folders = FOLDERS
    state = tmp_path / "state"
    state.mkdir()
    for recording in RECORDINGS:
        write(storage.local(recording), "movie")
        item = staging.item_folder(storage.local(recording), storage.local(STAGING))
        for name in ("a.rois.zarr/zarr.json", "a.rois.zarr/0/c/0", "MUnit_1/t.csv"):
            write(item / name, name)
        staging.record_item(state, f"{STAGING}/{item.name}", recording)
    return state, storage


def listed(staged) -> dict[str, staging.Item]:
    return {i.recording: i for i in staging.list_items(*staged, FOLDERS)}


def test_each_recording_has_one_place_to_be_kept(staged):
    items = listed(staged)
    own, theirs = (items[r] for r in RECORDINGS)
    assert own.target == "/biohpc/data5/ann/day1/own_processed"
    assert theirs.target == f"/biohpc/data4/ann/{theirs.folder.rpartition('/')[2]}"
    assert own.new == ["MUnit_1/t.csv", "a.rois.zarr"]
    assert not own.kept


def test_keep_copies_and_leaves_other_files(staged):
    _, storage = staged
    item = listed(staged)[RECORDINGS[0]]
    target = storage.local(item.target)
    write(target / "notes.txt", "mine")
    write(target / "a.rois.zarr" / "stale", "from an earlier save", age=5)
    item = listed(staged)[RECORDINGS[0]]
    assert (item.new, item.changed, item.older) == (
        ["MUnit_1/t.csv"],
        ["a.rois.zarr"],
        ["a.rois.zarr"],
    )
    assert staging.keep(item, storage, FOLDERS).kept
    assert listed(staged)[RECORDINGS[0]].kept
    assert (target / "notes.txt").read_text() == "mine"
    assert not (target / "a.rois.zarr" / "stale").exists()
    assert sorted(p.name for p in target.iterdir()) == [
        "MUnit_1",
        "a.rois.zarr",
        "notes.txt",
    ]


def test_work_saved_after_keeping_is_kept_again(staged):
    _, storage = staged
    staging.keep(listed(staged)[RECORDINGS[0]], storage, FOLDERS)
    item = listed(staged)[RECORDINGS[0]]
    write(storage.local(item.folder) / "MUnit_1" / "t.csv", "edited", age=30)
    item = listed(staged)[RECORDINGS[0]]
    assert (item.new, item.changed, item.older) == ([], ["MUnit_1/t.csv"], [])


def test_work_being_saved_is_left_alone(staged):
    state, storage = staged
    item = listed(staged)[RECORDINGS[0]]
    write(storage.local(item.folder) / "MUnit_1" / "t.csv", "half", age=0)
    with pytest.raises(OSError, match="still being saved"):
        staging.keep(item, storage, FOLDERS)
    with pytest.raises(OSError, match="still being saved"):
        staging.delete(item, state, storage, FOLDERS)
    write(storage.local(item.folder) / "new.csv", "since the list was read")
    write(storage.local(item.folder) / "MUnit_1" / "t.csv", "whole")
    with pytest.raises(OSError, match="changed since"):
        staging.keep(item, storage, FOLDERS)


def test_a_failed_copy_leaves_the_kept_files(staged, monkeypatch):
    _, storage = staged
    item = listed(staged)[RECORDINGS[0]]
    rois = storage.local(item.target) / "a.rois.zarr"
    write(rois / "zarr.json", "kept before")
    item = listed(staged)[RECORDINGS[0]]
    monkeypatch.setattr(staging.shutil, "copytree", raise_full)
    with pytest.raises(OSError, match="no space"):
        staging.keep(item, storage, FOLDERS)
    assert (rois / "zarr.json").read_text() == "kept before"
    assert not list(rois.parent.glob(".*"))


def raise_full(*args, **kwargs):
    raise OSError("no space")


def test_delete_takes_one_item_and_not_the_kept_copy(staged):
    state, storage = staged
    item = staging.keep(listed(staged)[RECORDINGS[0]], storage, FOLDERS)
    staging.delete(item, state, storage, FOLDERS)
    assert list(listed(staged)) == [RECORDINGS[1]]
    assert (storage.local(item.target) / "a.rois.zarr" / "zarr.json").exists()


def test_nothing_outside_the_folders_or_the_record_is_touched(staged, tmp_path):
    state, storage = staged
    item = listed(staged)[RECORDINGS[0]]
    with pytest.raises(PermissionError):
        staging.keep(item, storage, ["/biohpc/data4/ann"])
    for folder in (STAGING, "/biohpc/data4/ann", "/biohpc/data4/bo"):
        item.folder = folder
        with pytest.raises(PermissionError):
            staging.delete(item, state, storage, FOLDERS)
    outside = tmp_path / "outside"
    write(outside / "x.csv", "x")
    link = storage.local(STAGING) / "link_12345678"
    link.symlink_to(outside)
    staging.record_item(state, f"{STAGING}/link_12345678", RECORDINGS[1])
    assert len(staging.list_items(state, storage, FOLDERS)) == 2


def test_items_of_an_earlier_staging_folder_stay_listed(staged):
    state, storage = staged
    moved = f"/biohpc/data5/ann/new/{Path(listed(staged)[RECORDINGS[0]].folder).name}"
    write(storage.local(moved) / "t.csv", "later", age=20)
    staging.record_item(state, moved, RECORDINGS[0])
    folders = [i.folder for i in staging.list_items(state, storage, FOLDERS)]
    assert len(folders) == 3
    assert folders[0] == moved
    # a viewer opened before the move saves the other recording there too
    name = Path(listed(staged)[RECORDINGS[1]].folder).name
    write(storage.local(f"/biohpc/data5/ann/new/{name}") / "t.csv", "later", age=15)
    assert len(staging.list_items(state, storage, FOLDERS)) == 4
