"""
The staging folder on the Lab4 website: viewers save new work there, one item per recording, until its user keeps it.

Keep copies an item to its final place; the item stays until it is deleted.
"""

import json
import os
import posixpath
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path

from mbo_utilities.annotation.paths import folder_beside, roi_folder

# item folder: its recording, both as /biohpc paths
FILE_ITEMS = "staged.json"
# files changed this recently can still be being written
SECONDS_SETTLED = 10
# a store of many files is copied and replaced as one
SUFFIX_STORE = ".zarr"
# file systems keep modification times to different fractions of a second
SECONDS_MTIME = 1.0


@dataclass
class Item:
    """
    One recording's work in staging.

    Attributes:
        folder (str): The item, as a /biohpc path
        recording (str): The recording the work was made from
        target (str): Where Keep copies the item
        size (int): Bytes
        modified (float): Newest modification time
        new (list): Files and stores the target does not have
        changed (list): Files and stores that differ from the target's
        older (list): Those of changed that the target has a newer copy of
    """

    folder: str
    recording: str
    target: str
    size: int
    modified: float
    new: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    older: list[str] = field(default_factory=list)

    @property
    def kept(self) -> bool:
        return not self.new and not self.changed


def read_opened(state: Path) -> dict[str, str]:
    """Item folder -> recording, as each was opened."""
    path = state / FILE_ITEMS
    return json.loads(path.read_text()) if path.exists() else {}


def read_items(state: Path) -> dict[str, str]:
    """
    Item folder -> recording, for every recording opened, in every staging folder used: a viewer open while the staging
    folder moves goes on in the new one.
    """
    opened = read_opened(state)
    roots = dict.fromkeys(posixpath.dirname(folder) for folder in opened)
    return {
        f"{root}/{posixpath.basename(folder)}": recording
        for root in roots
        for folder, recording in opened.items()
    }


def record_item(state: Path, folder: str, recording: str) -> None:
    items = read_opened(state)
    if items.get(folder) == recording:
        return
    path = state / FILE_ITEMS
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps({**items, folder: recording}, indent=1))
    temporary.replace(path)


def item_folder(recording: Path, staging: Path) -> Path:
    """The folder in staging that viewers save the recording's work in."""
    return roi_folder(recording, root=staging)


def folder_for(
    recording: str, item: str, state: Path, storage, folders: list[Path]
) -> str:
    """item, or where the recording has work from an earlier staging folder when item does not exist."""
    if storage.exists(item):
        return item
    earlier = [
        folder
        for folder, opened in read_items(state).items()
        if opened == recording
        and storage.exists(folder)
        and is_inside(storage.local(folder), folders)
    ]
    return max(earlier, key=lambda f: storage.local(f).stat().st_mtime, default=item)


def is_inside(path: Path, folders: list[Path]) -> bool:
    """Whether path, with its links followed, is below one of folders."""
    path = path.resolve()
    return any(
        path != folder.resolve() and path.is_relative_to(folder.resolve())
        for folder in folders
    )


def target_folder(recording: Path, item: Path, folders: list[Path]) -> Path:
    """
    The final place of an item: the recording's _processed folder, where every viewer looks for its work, or the item's
    own name in the default folder when the recording is outside the user's folders.
    """
    beside = folder_beside(recording)
    return beside if is_inside(beside, folders) else folders[0] / item.name


def contents(folder: Path) -> dict[str, dict[str, tuple[int, float]]]:
    """
    The files below folder, links left out.

    Returns:
        dict: relative path of each file or store -> path in it ("" for a file) -> (bytes, modification time)
    """
    found: dict[str, dict[str, tuple[int, float]]] = {}
    for parent, _, names in os.walk(folder):
        for name in names:
            path = Path(parent) / name
            if path.is_symlink():
                continue
            relative = path.relative_to(folder)
            store = next(
                (
                    p
                    for p in reversed(relative.parents)
                    if p.name.endswith(SUFFIX_STORE)
                ),
                None,
            )
            status = path.stat()
            unit = str(store or relative)
            inside = str(relative.relative_to(store)) if store else ""
            found.setdefault(unit, {})[inside] = status.st_size, status.st_mtime
    return found


def is_same(files: dict, others: dict) -> bool:
    return files.keys() == others.keys() and all(
        size == others[name][0] and abs(modified - others[name][1]) <= SECONDS_MTIME
        for name, (size, modified) in files.items()
    )


def time_saved(files: dict) -> float:
    return max((modified for _, modified in files.values()), default=0.0)


def read_item(folder: str, recording: str, target: str, storage) -> Item:
    staged = contents(storage.local(folder))
    kept = contents(storage.local(target))
    changed = sorted(
        u for u in staged.keys() & kept.keys() if not is_same(staged[u], kept[u])
    )
    return Item(
        folder=folder,
        recording=recording,
        target=target,
        size=sum(size for unit in staged.values() for size, _ in unit.values()),
        modified=max((time_saved(unit) for unit in staged.values()), default=0.0),
        new=sorted(staged.keys() - kept.keys()),
        changed=changed,
        older=[u for u in changed if time_saved(kept[u]) > time_saved(staged[u])],
    )


def list_items(state: Path, storage, folders: list[str]) -> list[Item]:
    """
    The user's staged work, newest first, in every staging folder they have used.

    Args:
        state (Path): Folder holding FILE_ITEMS
        storage (MountedStorage): Where /biohpc is mounted
        folders (list[str]): The user's /biohpc folders, the default first
    """
    local_folders = [storage.local(f) for f in folders]
    items = []
    for folder, recording in read_items(state).items():
        local = storage.local(folder)
        if not local.is_dir() or not is_inside(local, local_folders):
            continue
        target = target_folder(storage.local(recording), local, local_folders)
        relative = target.relative_to(storage.root).as_posix()
        item = read_item(folder, recording, f"{storage.base}/{relative}", storage)
        if item.modified:
            items.append(item)
    return sorted(items, key=lambda item: -item.modified)


def remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def copy_unit(source: Path, target: Path) -> None:
    """Copy one file or store beside its target, then put it in place of what is there."""
    target.parent.mkdir(parents=True, exist_ok=True)
    copying = target.with_name(f".{target.name}.keeping")
    replaced = target.with_name(f".{target.name}.replaced")
    remove(copying)
    try:
        if source.is_dir():
            shutil.copytree(source, copying, symlinks=True)
        else:
            shutil.copy2(source, copying)
        if target.is_dir():
            remove(replaced)
            target.rename(replaced)
        copying.replace(target)
    except BaseException:
        remove(copying)
        if replaced.exists() and not target.exists():
            replaced.rename(target)
        raise
    remove(replaced)


def check_settled(item: Item) -> None:
    if time.time() - item.modified < SECONDS_SETTLED:
        raise OSError("it is still being saved; try again in a few seconds")


def keep(item: Item, storage, folders: list[str]) -> Item:
    """Copy what is new or changed in item to its target; other files there stay."""
    local_folders = [storage.local(f) for f in folders]
    source, target = storage.local(item.folder), storage.local(item.target)
    if not is_inside(source, local_folders) or not is_inside(target, local_folders):
        raise PermissionError(f"{item.target} is not in one of your Lab4 folders")
    now = read_item(item.folder, item.recording, item.target, storage)
    check_settled(now)
    if (now.new, now.changed) != (item.new, item.changed):
        raise OSError("it changed since it was listed; look at the list again")
    for unit in (*now.new, *now.changed):
        if not is_inside(target / unit, local_folders):
            raise PermissionError(f"{target / unit} leads outside your Lab4 folders")
        copy_unit(source / unit, target / unit)
    after = read_item(item.folder, item.recording, item.target, storage)
    if not after.kept:
        raise OSError("it was saved again while it was copied; keep it once more")
    return after


def delete(item: Item, state: Path, storage, folders: list[str]) -> Item:
    """Delete item from staging; its target stays."""
    local = storage.local(item.folder)
    if read_items(state).get(item.folder) != item.recording or not is_inside(
        local, [storage.local(f) for f in folders]
    ):
        raise PermissionError(f"{item.folder} is not in your staging folder")
    check_settled(read_item(item.folder, item.recording, item.target, storage))
    shutil.rmtree(local)
    return item
