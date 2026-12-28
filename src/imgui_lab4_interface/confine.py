"""
Run a command that the Linux kernel holds to chosen folders (Landlock, Linux 5.13 or later).

Everything outside the folders named is closed to the command and to whatever it starts, and it cannot undo this. It
runs under python -I with the standard library alone, before the command loads anything.

    python -I confine.py --read /usr --write /biohpc/data4/flynn -- <command>
"""

import argparse
import ctypes
import os
import platform
import stat
import sys

# x86-64 and arm64 share these numbers
SYS_CREATE_RULESET, SYS_ADD_RULE, SYS_RESTRICT_SELF = 444, 445, 446
FLAG_VERSION = 1
RULE_PATH_BENEATH = 1
PR_SET_NO_NEW_PRIVS = 38

EXECUTE, WRITE_FILE, READ_FILE, READ_DIR = (1 << i for i in range(4))
# remove and make each type of entry
CHANGE_DIR = sum(1 << i for i in range(4, 13))
REFER = 1 << 13
TRUNCATE = 1 << 14
READ = EXECUTE | READ_FILE | READ_DIR
ON_A_FILE = EXECUTE | WRITE_FILE | READ_FILE


class PathBeneath(ctypes.Structure):
    """struct landlock_path_beneath_attr"""

    _pack_ = 1
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


LIBC = ctypes.CDLL(None, use_errno=True)


def call(number: int, *args) -> int:
    result = LIBC.syscall(ctypes.c_long(number), *args)
    if result < 0:
        error = ctypes.get_errno()
        raise OSError(error, f"Landlock: {os.strerror(error)}")
    return result


def version() -> int:
    """The kernel's Landlock version; raises OSError where it has none."""
    return call(
        SYS_CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(FLAG_VERSION)
    )


def confine(read: list[str], write: list[str], abi: int) -> None:
    """
    Close every file outside read and write to this thread and what it starts.

    Args:
        read (list[str]): Folders to read and run programs from
        write (list[str]): Folders to also write in
        abi (int): Landlock version to hold to. Below 3 the kernel does not stop truncate(2), below 2 nothing moves
            from one folder to another
    """
    change = WRITE_FILE | CHANGE_DIR
    if abi >= 2:
        change |= REFER
    if abi >= 3:
        change |= TRUNCATE
    handled = ctypes.c_uint64(READ | change)
    ruleset = call(
        SYS_CREATE_RULESET,
        ctypes.byref(handled),
        ctypes.c_size_t(ctypes.sizeof(handled)),
        ctypes.c_uint32(0),
    )
    for access, paths in ((READ, read), (READ | change, write)):
        for path in paths:
            fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
            is_dir = stat.S_ISDIR(os.fstat(fd).st_mode)
            rule = PathBeneath(access if is_dir else access & ON_A_FILE, fd)
            call(
                SYS_ADD_RULE,
                ctypes.c_int(ruleset),
                ctypes.c_int(RULE_PATH_BENEATH),
                ctypes.byref(rule),
                ctypes.c_uint32(0),
            )
            os.close(fd)
    if LIBC.prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_NO_NEW_PRIVS)")
    call(SYS_RESTRICT_SELF, ctypes.c_int(ruleset), ctypes.c_uint32(0))
    os.close(ruleset)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.strip().split("\n\n")[0])
    parser.add_argument("--read", action="append", default=[], metavar="FOLDER")
    parser.add_argument("--write", action="append", default=[], metavar="FOLDER")
    parser.add_argument(
        "--abi", type=int, default=sys.maxsize, help="hold to an older Landlock version"
    )
    parser.add_argument("command", nargs="+")
    args = parser.parse_args()
    if platform.machine() not in ("x86_64", "aarch64"):
        parser.error(f"no Landlock system calls known for {platform.machine()}")
    confine(args.read, args.write, min(args.abi, version()))
    os.execv(args.command[0], args.command)


if __name__ == "__main__":
    main()
