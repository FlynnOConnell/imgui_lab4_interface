"""
Processing before a transfer: `mbo vnoiser --recommended --register` on each .mesc in the sources, which registers
every scan that has no registration file yet and writes its traces and events into <name>_processed beside the file;
the transfer then sends that folder with the .mesc. Also the .mesc header reading the Results and raw-data pages use.
"""

import shlex
import subprocess
from pathlib import Path
from typing import NamedTuple, Optional

import h5py

SUFFIX_MESC = ".mesc"
ROLE_MEASUREMENT = "measurement"
# MEScan MethodTypes that are movies: unset, time series, chessboard, ribbons
METHODS_MOVIE = (0, 1, 8, 9, 10)
# pml_utilities writes what it makes from <name>.mesc into <name>_processed beside it
SUFFIX_PROCESSED = "_processed"


class MescUnit(NamedTuple):
    """
    One unit of a .mesc file, from its headers only.

    Attributes:
        key (str): The full key the pipeline takes, e.g. MSession_0/MUnit_14
        role (str): "measurement" for a scan; "background" or "motionCorrection" for snapshots and RTMC streams
        frames (int): Frames in the first channel
        fs (float | None): Frame rate, None when unknown
        comment (str): The operator's comment
        method (int): MEScan's MethodType, e.g. 1 time series, 2 z-stack, 8 chessboard, 10 ribbon, 11 multicube
    """

    key: str
    role: str
    frames: int
    fs: Optional[float]
    comment: str
    method: int = 0

    @property
    def seconds(self) -> Optional[float]:
        return self.frames / self.fs if self.fs else None


def read_attr(group: h5py.Group, name: str, default=None):
    """An HDF5 attribute with byte strings and character arrays decoded."""
    value = group.attrs.get(name, default)
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if hasattr(value, "dtype") and value.dtype.kind in "SU":
        return "".join(v.decode() if isinstance(v, bytes) else str(v) for v in value)
    return value


def list_units(path: Path) -> list[MescUnit]:
    """Units with a Channel_0, in number order."""
    units = []
    with h5py.File(path, "r") as f:
        for name_session in sorted(
            (k for k in f if k.startswith("MSession")), key=number
        ):
            session = f[name_session]
            for name_unit in sorted(
                (k for k in session if k.startswith("MUnit")), key=number
            ):
                unit = session[name_unit]
                if "Channel_0" not in unit:
                    continue
                step_ms = float(read_attr(unit, "TStepInMs") or 0)
                units.append(
                    MescUnit(
                        key=f"{name_session}/{name_unit}",
                        role=str(read_attr(unit, "ImageRoleDebugString", "") or ""),
                        frames=int(unit["Channel_0"].shape[0]),
                        fs=1000.0 / step_ms if step_ms > 0 else None,
                        comment=str(read_attr(unit, "Comment", "") or ""),
                        method=int(read_attr(unit, "MethodType", 0) or 0),
                    )
                )
    return units


def number(name: str) -> tuple[int, str]:
    """Sort MUnit_10 after MUnit_9."""
    tail = name.rsplit("_", 1)[-1]
    return (int(tail), name) if tail.isdigit() else (1 << 30, name)


def find_mesc(sources: list[Path]) -> list[tuple[Path, str]]:
    """Every .mesc in sources, folders searched, with its path relative to the destination."""
    found = []
    for source in sources:
        if source.is_file() and source.suffix.lower() == SUFFIX_MESC:
            found.append((source, source.name))
        elif source.is_dir():
            found += [
                (p, f"{source.name}/{p.relative_to(source).as_posix()}")
                for p in sorted(source.rglob(f"*{SUFFIX_MESC}", case_sensitive=False))
            ]
    return found


def processed_folder(mesc: Path) -> Path:
    """Where mbo writes what it makes from mesc, registration files and vnoiser results among them."""
    return mesc.with_name(f"{mesc.stem}{SUFFIX_PROCESSED}")


def vnoiser_command(mbo: str, mesc: Path) -> list[str]:
    """The command that registers each scan of mesc that has no registration file, then runs vnoiser on it."""
    return [mbo, "vnoiser", str(mesc), "--recommended", "--register"]


class Processing:
    """
    Runs vnoiser_command on each .mesc in turn, appending its output to log. Run it on a worker; the window reads
    its counters.

    Args:
        mbo (str): The mbo executable
        mescs (list[Path]): The .mesc files, in order
        log (Path): The file every command's output is appended to
    """

    def __init__(self, mbo: str, mescs: list[Path], log: Path):
        self.mbo = mbo
        self.mescs = mescs
        self.log = log
        self.done = 0
        self.current = ""
        self.cancelled = False
        self.process: Optional[subprocess.Popen] = None

    @property
    def fraction(self) -> float:
        return self.done / len(self.mescs) if self.mescs else 0.0

    def run(self) -> tuple[list[Path], list[str]]:
        """
        Process every .mesc, going on past one that fails: the processed folders of those it finished, and a line
        per .mesc it did not.

        Raises:
            RuntimeError: When the run is cancelled
        """
        self.log.parent.mkdir(parents=True, exist_ok=True)
        folders, failed = [], []
        with self.log.open("a", encoding="utf-8") as out:
            for mesc in self.mescs:
                if self.cancelled:
                    raise RuntimeError("processing cancelled")
                self.current = mesc.name
                command = vnoiser_command(self.mbo, mesc)
                out.write(f"$ {shlex.join(command)}\n")
                out.flush()
                self.process = subprocess.Popen(
                    command, stdout=out, stderr=subprocess.STDOUT
                )
                code = self.process.wait()
                if self.cancelled:
                    raise RuntimeError("processing cancelled")
                self.done += 1
                if code != 0:
                    failed.append(f"{mesc.name} (exit {code})")
                elif processed_folder(mesc).is_dir():
                    folders.append(processed_folder(mesc))
        self.current = ""
        return folders, failed

    def cancel(self) -> None:
        """Stop the command running now and skip the rest."""
        self.cancelled = True
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
