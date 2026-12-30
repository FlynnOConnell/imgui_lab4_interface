"""
PML Studio in a browser, on the Lab4 website: one window process per signed-in person and one per viewer, in tabs.
ARCHITECTURE.md describes the sign-in and the limits on viewers.

    /                       the tabs (assets/tabs.html)
    /window/                the caller's PML Studio
    /viewers                the caller's viewers, as json
    /viewers/<id>/          one viewer
    /viewers/<id>/close     stops it (POST)
    /open                   starts one (POST, from a window)

    python -m imgui_lab4_interface.hosted serve --lab4 http://127.0.0.1:5000 --biohpc /biohpc
"""

import argparse
import asyncio
import hashlib
import hmac
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple, Optional
from urllib.parse import urlsplit

import imgui_data_loader as idl
from imgui_bundle import hello_imgui, imgui
from imgui_bundle import icons_fontawesome_6 as fa
from mbo_utilities.arrays.mesc import list_mesc_units
from mbo_utilities.gui.canvas_server import (
    SESSION_KEY_ENV,
    SESSION_KEY_HEADER,
    BrowserCanvas,
    CanvasServer,
    client_js,
    page_html,
    select_http_backend,
)
from mbo_utilities.gui.gateway import (
    Gateway,
    Session,
    SessionLimitError,
    _free_port,
    _respond,
    _status_page,
)
from mbo_utilities.gui.studio_server import _stop_with
from mbo_utilities.gui.window_server import CanvasWindow
from rendercanvas.http import resources

from imgui_lab4_interface import confine, staging
from imgui_lab4_interface.app import (
    DIM,
    ERROR,
    OK,
    PAGES,
    THEME,
    TITLE_WINDOW,
    WARN,
    Lab4App,
    draw_wrapped,
    format_time,
    human_bytes,
)
from imgui_lab4_interface.catalog import KINDS, classify_local
from imgui_lab4_interface.config import Settings, data_dir
from imgui_lab4_interface.storage import MountedStorage, is_writable
from imgui_lab4_interface.shortcut import DIR_ASSETS

ROOT = "/biohpc"
# pages that work without the user's own computer: Transfer reads local files, the rest start programs on it
PAGES_HOSTED = ("recordings", "browse", "staging")
PAGE_STAGING = ("staging", fa.ICON_FA_BOX_ARCHIVE, "Staging")
SIZE_FONT = 15.0
SIZE_CANVAS = (1280, 800)
FONTS = ("fonts/DroidSans.ttf", "fonts/Font_Awesome_6_Free-Solid-900.otf")
ROUNDINGS = (
    "child_rounding",
    "frame_rounding",
    "grab_rounding",
    "popup_rounding",
    "scrollbar_rounding",
    "tab_rounding",
)
PORT = 8810
# the person's name, given to their window
NAME_ENV = "LAB4_STUDIO_NAME"
# pml_utilities puts its badges bottom right, over the window's own buttons; the connection badge has a
# button only while disconnected, and shows only then
STYLE_PAGE = (
    "<style>#fit, #canvas .renderview-resizer, #status:not(:has(button)) { display: none; }"
    " #status { inset: 4px auto auto 50%; transform: translateX(-50%); }</style>"
)
# exit codes of a window that is running, was closed, or was stopped by the host
ENDED = (None, 0, -signal.SIGTERM, -signal.SIGKILL)
# the website is asked about a cookie again after this, so a window closes this long after signing out
SECONDS_CALLER = 30
SECONDS_TIMEOUT = 10
BYTES_REQUEST_MAX = 65536
PAGE_TABS = DIR_ASSETS / "tabs.html"
# viewer: (module and its first arguments, name in a tab)
VIEWERS = {
    "studio": (("mbo_utilities.gui.studio_server",), ""),
    "dashboard": (("mbo_utilities.gui.window_server", "dashboard"), "dashboard"),
    "stack-annotate": (
        ("mbo_utilities.gui.window_server", "stack-annotate"),
        "annotation",
    ),
}
# a .mesc holds several Z-stacks, so the user picks its unit
KINDS_STACK = ("mesc", "tiff", "zarr")
# the staging folder's name in the default folder, for a server that has none for the user
FOLDER_STAGING = "staging"
# the user's folders are read again after this
SECONDS_FOLDERS = 30
# libraries, drivers and their settings, which a viewer reads besides /biohpc and its Python
FOLDERS_SYSTEM = ("/usr", "/lib", "/lib64", "/bin", "/etc", "/proc", "/sys")


class HostedApp(Lab4App):
    """
    The window on the website: signed in with its user's credentials, limited to PAGES_HOSTED, and never writing
    outside the user's Lab4 folders. Until the folders are known it writes nowhere.
    """

    hosted = True
    page_start = "recordings"
    pages = (*PAGES, PAGE_STAGING)

    def __init__(self, mount_root: str, host: str):
        self.host = host
        # the .mesc whose Z-stacks are offered, and their list once it is read
        self.stacks: Optional[tuple[str, Future]] = None
        self.items: list[staging.Item] = []
        self.error_staging = ""
        self.page_drawn = ""
        self.time_folders = time.monotonic()
        super().__init__(
            settings=Settings(
                backend="mounted",
                mount_root=mount_root,
                mount_base=ROOT,
                destinations=[[ROOT, ""]],
            )
        )
        self.sign_in()

    @property
    def folders(self) -> list[str]:
        return super().folders or []

    @property
    def folder_staging(self) -> Optional[str]:
        """The /biohpc folder viewers save new work in; None without folders."""
        chosen = self.schema.staging if self.schema is not None else None
        if chosen and is_writable(self.folders, chosen):
            return chosen
        return f"{self.folders[0]}/{FOLDER_STAGING}" if self.folders else None

    def poll(self) -> None:
        """Also read the user's folders again now and then, and handle the Staging page's workers."""
        now = time.monotonic()
        if self.schema is not None and now - self.time_folders > SECONDS_FOLDERS:
            self.time_folders = now
            self.submit("folders", self.db.folders)
        for name in ("folders", "staging", "staging_keep", "staging_delete"):
            future = self.futures.get(name)
            if future is None or not future.done():
                continue
            del self.futures[name]
            error = future.exception()
            if name == "folders":
                if error is None and self.schema is not None:
                    self.schema.folders, self.schema.staging = future.result()
                    self.follow_folders()
            elif name == "staging":
                self.items = [] if error is not None else future.result()
                self.error_staging = "" if error is None else str(error)
            else:
                self.failed = error is not None
                doing = "keep" if name == "staging_keep" else "delete"
                if error is not None:
                    self.message = f"cannot {doing} it: {error}"
                elif doing == "keep":
                    self.message = f"copied to {future.result().target}"
                else:
                    self.message = f"deleted {future.result().folder}"
                self.list_staging()
        super().poll()

    def list_staging(self) -> None:
        self.submit(
            "staging", staging.list_items, data_dir(), self.storage, self.folders
        )

    def draw_page(self, key: str) -> None:
        if key == "staging" and self.page_drawn != key:
            self.list_staging()
        self.page_drawn = key
        if key == "staging":
            self.draw_staging()
        else:
            super().draw_page(key)

    def draw_staging(self) -> None:
        """The staging folder, then a row per recording with work in it."""
        em = imgui.get_font_size()
        if self.folder_staging is None:
            draw_wrapped("Ask a Lab4 owner for a BioHPC folder to save in.", DIM)
            return
        listing = "staging" in self.futures
        imgui.begin_disabled(listing)
        if imgui.button(f"{fa.ICON_FA_ARROWS_ROTATE}##refresh_staging"):
            self.list_staging()
        imgui.end_disabled()
        imgui.same_line()
        imgui.align_text_to_frame_padding()
        imgui.text(self.folder_staging)
        if imgui.is_item_hovered():
            idl.wrapped_tooltip(
                "Viewers save here. Change the folder in Profile & credentials on the Lab4 website; viewers opened after that use it."
            )
        if self.error_staging:
            draw_wrapped(self.error_staging, ERROR)
        busy = next(
            (
                text
                for name, text in (
                    ("staging_keep", "copying..."),
                    ("staging_delete", "deleting..."),
                )
                if name in self.futures
            ),
            "",
        )
        if busy or (listing and not self.items):
            imgui.text_disabled(busy or "listing...")
        if not self.items:
            return
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.resizable
        )
        if not imgui.begin_table("##staging", 5, flags):
            return
        imgui.table_setup_scroll_freeze(0, 1)
        fixed = imgui.TableColumnFlags_.width_fixed
        imgui.table_setup_column("recording", imgui.TableColumnFlags_.width_stretch)
        imgui.table_setup_column("size", fixed, 5 * em)
        imgui.table_setup_column("saved", fixed, 8 * em)
        imgui.table_setup_column("files to keep", fixed, 9 * em)
        imgui.table_setup_column("##actions", fixed, 13 * em)
        imgui.table_headers_row()
        for item in self.items:
            imgui.push_id(item.folder)
            self.draw_item(item, bool(busy))
            imgui.pop_id()
        imgui.end_table()

    def draw_item(self, item: staging.Item, busy: bool) -> None:
        imgui.table_next_row()
        imgui.table_next_column()
        imgui.align_text_to_frame_padding()
        imgui.text(item.recording.rpartition("/")[2])
        if imgui.is_item_hovered():
            idl.wrapped_tooltip(f"{item.recording}\nsaved in {item.folder}")
        imgui.table_next_column()
        imgui.text_disabled(human_bytes(item.size))
        imgui.table_next_column()
        imgui.text_disabled(format_time(item.modified))
        imgui.table_next_column()
        if item.kept:
            imgui.text_colored(OK, "kept")
        else:
            counts = ((len(item.new), "new"), (len(item.changed), "changed"))
            imgui.text_colored(
                WARN, ", ".join(f"{n} {word}" for n, word in counts if n)
            )
        if imgui.is_item_hovered():
            idl.wrapped_tooltip("\n".join([item.target, *item.new, *item.changed]))
        imgui.table_next_column()
        if imgui.small_button("Open"):
            local = self.storage.local_path(item.recording)
            try:
                self.open_local(local, classify_local(local))
            except OSError as e:
                self.message, self.failed = str(e), True
        imgui.same_line()
        imgui.begin_disabled(busy or item.kept)
        if imgui.small_button("Keep"):
            self.confirm_keep(item)
        imgui.end_disabled()
        imgui.same_line()
        imgui.begin_disabled(busy)
        if imgui.small_button("Delete"):
            self.confirm_delete(item)
        imgui.end_disabled()

    def confirm_keep(self, item: staging.Item) -> None:
        lines = [f"from {item.folder}", f"to {item.target}"]
        if item.new:
            lines.append(f"{len(item.new)} new: {shorten(item.new)}")
        if item.changed:
            lines.append(f"{len(item.changed)} replaced: {shorten(item.changed)}")
        if item.older:
            lines.append(f"The copy being replaced is newer: {shorten(item.older)}")
        self.confirm = {
            "title": "Keep this work?",
            "lines": lines,
            "button": "Keep",
            "run": self.submit,
            "args": (
                *("staging_keep", staging.keep),
                *(item, self.storage, list(self.folders)),
            ),
        }

    def confirm_delete(self, item: staging.Item) -> None:
        lines = [f"{item.folder}, {human_bytes(item.size)}"]
        if not item.kept:
            files = [*item.new, *item.changed]
            lines.append(f"{len(files)} not kept, lost for good: {shorten(files)}")
        beside = staging.folder_beside(self.storage.local(item.recording))
        if self.storage.local(item.target) != beside:
            lines.append("Viewers then open the recording without this work.")
        lines.append("Close the recording's tabs first: an open one can save again.")
        self.confirm = {
            "title": "Delete from staging?",
            "lines": lines,
            "button": "Delete",
            "run": self.submit,
            "args": (
                *("staging_delete", staging.delete),
                *(item, data_dir(), self.storage, list(self.folders)),
            ),
        }

    def follow_folders(self) -> None:
        """Also make the default folder the first time, and show it in Browse storage."""
        super().follow_folders()
        if not self.folders or self.path_browse != ROOT:
            return
        try:
            self.storage.mkdir(self.folders[0])
        except OSError as e:
            self.message, self.failed = f"cannot make {self.folders[0]}: {e}", True
        else:
            self.browse(path=self.folders[0])

    def shows(self, key: str) -> bool:
        return key in PAGES_HOSTED

    def draw_rail(self) -> None:
        """The pages, and the user and storage state at the bottom."""
        super().draw_rail()
        lines = 2 * imgui.get_text_line_height_with_spacing()
        imgui.set_cursor_pos_y(
            max(imgui.get_cursor_pos_y(), imgui.get_window_height() - lines)
        )
        name = os.environ.get(NAME_ENV) or self.user
        user = name if self.schema is not None else "signed out"
        imgui.text_disabled(f"{fa.ICON_FA_USER}  {user}")
        color, state = self.storage_state()
        imgui.text_colored(color, f"{fa.ICON_FA_CIRCLE}  {state}")
        if self.status and imgui.is_item_hovered():
            imgui.set_tooltip(self.status)

    def draw_other_viewers(self, path: str, kind: str) -> None:
        if kind == "mesc":
            imgui.same_line()
            if imgui.small_button(f"{fa.ICON_FA_CHART_LINE}  Dashboard"):
                self.open_local(self.storage.local_path(path), kind, viewer="dashboard")
        if kind not in KINDS_STACK:
            return
        imgui.same_line()
        if imgui.small_button(f"{fa.ICON_FA_CUBE}  Annotate Z-stack"):
            local = self.storage.local_path(path)
            if kind == "mesc":
                self.stacks = path, self.executor.submit(list_mesc_units, local)
                imgui.open_popup("##stacks")
            else:
                self.open_local(local, kind, viewer="stack-annotate")
        if imgui.begin_popup("##stacks"):
            self.draw_stacks()
            imgui.end_popup()

    def draw_stacks(self) -> None:
        """The Z-stacks of the .mesc asked about; picking one opens it in the annotator."""
        path, listing = self.stacks
        if not listing.done():
            imgui.text_disabled("reading units...")
            return
        if listing.exception() is not None:
            imgui.text(str(listing.exception()))
            return
        stacks = [unit for unit in listing.result() if unit["kind"] == "zstack"]
        if not stacks:
            imgui.text_disabled("no Z-stacks in this file")
        for unit in stacks:
            size = " x ".join(str(n) for n in unit["shape"][2:])
            label = f"{unit['key']}   {size}   {unit['comment'] or ''}"
            if imgui.selectable(label, False)[0]:
                self.open_local(
                    self.storage.local_path(path), "mesc", unit["key"], "stack-annotate"
                )

    def open_local(
        self,
        local: Path,
        kind: Optional[str],
        unit: Optional[str] = None,
        viewer: str = "studio",
    ) -> None:
        """Ask the host to open local in a tab, in one of VIEWERS."""
        self.failed = True
        if kind is None or KINDS[kind][:2] != ("mbo", []):
            self.message = f"{local.name} opens only in PML Studio on your computer"
            return
        request = urllib.request.Request(
            f"{self.host}/open",
            data=json.dumps(
                {
                    "viewer": viewer,
                    "path": str(local),
                    "unit": unit,
                    "folders": self.folders,
                    "staging_folder": self.folder_staging,
                }
            ).encode(),
            headers={SESSION_KEY_HEADER: os.environ[SESSION_KEY_ENV]},
        )
        try:
            with urllib.request.urlopen(request, timeout=SECONDS_TIMEOUT):
                pass
        except urllib.error.HTTPError as e:
            self.message = e.read().decode()
        except OSError as e:
            self.message = f"cannot open {local.name}: {e}"
        else:
            self.message, self.failed = f"opened {local.name} in a tab", False

    def check_environment(self) -> None:
        """The server's environment is not the user's to update."""

    def detect_mounts(self) -> None:
        """The mount is given."""
        self.mounts, self.detected = [], True

    def index_files(self) -> None:
        """Only Human slices reads the index, and it is not shown."""

    def quit(self) -> None:
        """The host stops the window."""

    def close(self) -> None:
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.executor_long.shutdown(wait=False, cancel_futures=True)


def shorten(names: list[str]) -> str:
    """The first three names, and how many more there are."""
    more = f" and {len(names) - 3} more" if len(names) > 3 else ""
    return ", ".join(names[:3]) + more


def style_window() -> None:
    """Load the fonts and theme hello_imgui gives the desktop window into the canvas's imgui context."""
    hello_imgui.add_assets_search_path(str(DIR_ASSETS))
    idl.ensure_assets()
    fonts = imgui.get_io().fonts
    fonts.clear()
    for i, font in enumerate(FONTS):
        config = imgui.ImFontConfig()
        config.merge_mode = i > 0
        fonts.add_font_from_file_ttf(
            hello_imgui.asset_file_full_path(font), SIZE_FONT, config
        )
    # apply_theme works only inside hello_imgui's own window
    theme = hello_imgui.theme_to_style(hello_imgui.ImGuiTheme_.darcula_darker)
    style = imgui.get_style()
    for color in range(imgui.Col_.count):
        style.set_color_(color, theme.color_(color))
    for name in ROUNDINGS:
        setattr(style, name, getattr(theme, name))
    style.set_color_(imgui.Col_.window_bg, imgui.ImVec4(*THEME.bg))


def serve_window(port: int, mount_root: str, host: str, parent_pid: int) -> None:
    """Draw one HostedApp for the browser until the host stops it or is gone."""
    select_http_backend()
    app = HostedApp(mount_root=mount_root, host=host)
    canvas = BrowserCanvas(size=SIZE_CANVAS, max_fps=30.0)
    server = CanvasServer(
        CanvasWindow(canvas, app.dialog.render, app.close),
        title=TITLE_WINDOW,
        waiting="",
        host="127.0.0.1",
        port=port,
        key=os.environ[SESSION_KEY_ENV],
    )
    style_window()
    threading.Thread(target=_stop_with, args=(parent_pid, server), daemon=True).start()
    server.serve()


class Caller(NamedTuple):
    """A signed-in Lab4 user."""

    user_id: int
    name: str


@dataclass
class Viewer(Session):
    """One viewer process; widget is its key in VIEWERS."""

    unit: str = ""
    # time of the user's last request to open it; the tabs show a viewer when this changes
    asked: float = 0.0

    @property
    def detail(self) -> str:
        """The unit and the viewer's name, e.g. "MUnit_30 annotation"."""
        return f"{self.unit.rpartition('/')[2]} {VIEWERS[self.widget][1]}".strip()

    @property
    def title(self) -> str:
        return f"{self.name} {self.detail}".strip()


def start_process(
    command: list[str], log: Path, environment: dict, cwd: Optional[Path] = None
) -> subprocess.Popen:
    """Start command in a session of its own, with its output in log."""
    with log.open("wb") as out:
        return subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            env=environment,
            cwd=cwd,
            start_new_session=True,
        )


def command_confined(
    command: list[str], mount_root: str, home: Path, folders: list[Path]
) -> list[str]:
    """command, held to reading mount_root and its own programs and to writing in home and folders."""
    read = [
        *FOLDERS_SYSTEM,
        *(sys.prefix, sys.base_prefix),
        # the environment's packages, and checkouts installed editable
        *(p for p in sys.path if os.path.isdir(p)),
        mount_root,
    ]
    options = [f"--read={p}" for p in read]
    # /dev holds the GPU; its other devices keep their own permissions
    options += [f"--write={p}" for p in ("/dev", home, *folders)]
    return [sys.executable, "-I", confine.__file__, *options, "--", *command]


class Host(Gateway):
    """
    Serves each signed-in Lab4 user their own window and viewers, as tabs at /.

    Args:
        lab4 (str): The website's address, asked who a cookie belongs to
        mount_root (str): Local folder /biohpc is mounted at
        dir_state (Path): Holds a folder per user: credentials, settings and logs
        max_viewers (int): Most viewers one person has open
        max_sessions (int): Most windows and viewers of everyone together
    """

    def __init__(
        self, lab4: str, mount_root: str, dir_state: Path, max_viewers: int, **options
    ):
        super().__init__(**options)
        self.max_viewers = max_viewers
        self.lab4 = lab4.rstrip("/")
        self.mount_root = mount_root
        self.dir_state = dir_state
        # sha256 of a cookie header: the caller and when the answer expires
        self.callers: dict[str, tuple[Optional[Caller], float]] = {}

    def ask_lab4(self, path: str, cookie: str) -> dict:
        request = urllib.request.Request(
            f"{self.lab4}/api/v1/{path}", headers={"Cookie": cookie}
        )
        with urllib.request.urlopen(request, timeout=SECONDS_TIMEOUT) as response:
            return json.load(response)

    async def caller(self, scope) -> tuple[Optional[Caller], str]:
        """The sender of the request, None when signed out, and their cookie header."""
        cookie = "; ".join(
            value.decode("latin-1")
            for name, value in scope["headers"]
            if name == b"cookie"
        )
        key = hashlib.sha256(cookie.encode()).hexdigest()
        now = time.monotonic()
        self.callers = {k: v for k, v in self.callers.items() if v[1] > now}
        if key not in self.callers:
            answer = await asyncio.to_thread(self.ask_lab4, "session", cookie)
            caller = None
            if answer["authenticated"]:
                user = answer["user"]
                name = user.get("displayName") or user["username"]
                caller = Caller(int(user["gitlabUserId"]), name)
            self.callers[key] = caller, now + SECONDS_CALLER
        return self.callers[key][0], cookie

    def check_room(self) -> None:
        if len(self.live()) >= self.max_sessions:
            raise SessionLimitError(
                f"PML Studio is full: {self.max_sessions} windows and viewers are open on this server"
            )

    def viewers(self, user: str) -> list[Viewer]:
        """The viewers user has open or that stopped with an error, oldest first."""
        return [
            s
            for s in self.sessions.values()
            if isinstance(s, Viewer)
            and s.id.startswith(f"{user}-")
            and s.proc.poll() not in ENDED[1:]
        ]

    def open_viewer(
        self,
        user: str,
        viewer: str,
        path: str,
        unit: Optional[str],
        folders: list[str],
        staging_folder: Optional[str] = None,
    ) -> Viewer:
        """
        Start a viewer on path for user, or return the one already on it.

        Args:
            user (str): Lab4 user id, the name of their folder in dir_state
            viewer (str): Key in VIEWERS
            path (str): Local path below mount_root
            unit (str): Unit of a .mesc, else its first
            folders (list[str]): /biohpc folders the user can write in
            staging_folder (str): /biohpc folder in one of those where the viewer saves new work
        """
        unit = unit or ""
        root = Path(self.mount_root).resolve(strict=True)
        local = Path(path).resolve(strict=True)
        if not local.is_relative_to(root):
            raise PermissionError(f"{local.name} is outside {ROOT}")
        opened = self.viewers(user)
        for session in opened:
            if (session.widget, session.path, session.unit) == (viewer, local, unit):
                session.asked = time.time()
                return session
        if len(opened) >= self.max_viewers:
            raise SessionLimitError(
                f"{self.max_viewers} viewers are open, the most one person can have; close a tab first"
            )
        self.check_room()
        # confine.py opens every folder it is given, so one that does not exist is left out
        writable = [
            p
            for p in (
                (root / f.removeprefix(ROOT).lstrip("/")).resolve() for f in folders
            )
            if p.is_dir() and p != root and p.is_relative_to(root)
        ]
        home = self.dir_state / user / "viewers"
        (home / "tmp").mkdir(mode=0o700, parents=True, exist_ok=True)
        settings = home / ".mbo"
        self.save_in_staging(
            self.dir_state / user, settings, local, staging_folder, writable
        )
        name = f"{user}-{secrets.token_hex(4)}"
        port, key = _free_port(), os.urandom(24).hex()
        command = [
            *(sys.executable, "-m", *VIEWERS[viewer][0], str(local)),
            *("--port", str(port), "--parent-pid", str(os.getpid())),
            *(["--unit", unit] if unit else []),
        ]
        log = home / f"{name}.log"
        environment = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
        environment |= {
            SESSION_KEY_ENV: key,
            "HOME": str(home),
            "MBO_DIR": str(settings),
            "TMPDIR": str(home / "tmp"),
        }
        process = start_process(
            command_confined(command, str(root), home, writable), log, environment, home
        )
        session = Viewer(name, local, viewer, port, key, log, process)
        session.unit, session.asked = unit, time.time()
        self.sessions[name] = session
        return session

    def save_in_staging(
        self,
        state: Path,
        settings: Path,
        recording: Path,
        folder: Optional[str],
        writable: list[Path],
    ) -> None:
        """
        Make folder the save folder in the user's mbo settings, and record the item recording gets in it; a recording
        with work in an earlier staging folder goes on there. A folder outside writable raises PermissionError.
        """
        root = Path(self.mount_root).resolve()
        chosen = ""
        if folder and writable:
            local = (root / folder.removeprefix(ROOT).lstrip("/")).resolve()
            if not staging.is_inside(local, writable):
                raise PermissionError(f"{folder} is not in one of your Lab4 folders")
            local.mkdir(parents=True, exist_ok=True)
            storage = MountedStorage(str(root), ROOT)
            opened = f"{ROOT}/{recording.relative_to(root)}"
            item = staging.item_folder(recording, local).relative_to(root)
            item = staging.folder_for(
                opened, f"{ROOT}/{item}", state, storage, writable
            )
            staging.record_item(state, item, opened)
            chosen = str(storage.local(item).parent)
        path = settings / "settings" / "preferences.json"
        preferences = {}
        if path.exists():
            try:
                preferences = json.loads(path.read_text())
            except json.JSONDecodeError:
                # a viewer stopped while it wrote them; mbo starts them over too
                pass
        options = preferences.setdefault("options", {})
        options["roi_folder"] = chosen
        # a closed tab would lose ROIs that were not saved
        options.setdefault("roi_autosave", True)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(preferences, indent=2))

    def start(self, caller: Caller, credentials: dict) -> Session:
        """Start the caller's window process; the watcher marks it ready once it listens."""
        self.check_room()
        folder = self.dir_state / str(caller.user_id)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path_credentials = folder / "secrets.json"
        path_credentials.touch(mode=0o600)
        path_credentials.write_text(json.dumps(credentials))
        port, key = _free_port(), os.urandom(24).hex()
        log = folder / "window.log"
        address = "127.0.0.1" if self.host == "0.0.0.0" else self.host
        command = [
            *(sys.executable, "-m", "imgui_lab4_interface.hosted", "window"),
            *("--port", str(port), "--biohpc", self.mount_root),
            *("--studio", f"http://{address}:{self.port}"),
            *("--parent-pid", str(os.getpid())),
        ]
        environment = {
            **os.environ,
            SESSION_KEY_ENV: key,
            NAME_ENV: caller.name,
            "IMGUI_LAB4_HOME": str(folder),
            "LAB4_SECRETS_PATH": str(path_credentials),
        }
        process = start_process(command, log, environment)
        session = Session(
            str(caller.user_id), Path(caller.name), "", port, key, log, process
        )
        self.sessions[session.id] = session
        return session

    async def session_for(self, caller: Caller, cookie: str) -> Session:
        session = self.sessions.get(str(caller.user_id))
        if session is None or session.state == "exited":
            credentials = await asyncio.to_thread(self.ask_lab4, "credentials", cookie)
            # another request may have started it meanwhile
            session = self.sessions.get(str(caller.user_id))
            if session is None or session.state == "exited":
                session = self.start(caller, credentials)
        return session

    async def _http(self, scope, receive, send) -> None:
        path = scope["path"].strip("/")
        name = path.rpartition("/")[2]
        if name == "renderview-client.js":
            await _respond(send, 200, client_js(), "text/javascript")
        elif name in resources and name != "index.html":
            content_type, body = resources[name]
            await _respond(send, 200, body, content_type)
        elif path == "open":
            await self._http_open(scope, receive, send)
        elif path in ("", "window") or path.partition("/")[0] == "viewers":
            await self._http_caller(path, scope, send)
        else:
            await _respond(send, 404, b"Not Found")

    async def _http_open(self, scope, receive, send) -> None:
        """Start a viewer for the window whose key the request carries."""
        key = dict(scope["headers"]).get(SESSION_KEY_HEADER.encode(), b"")
        user = next(
            (
                s.id
                for s in self.live()
                if s.id.isdecimal() and hmac.compare_digest(key, s.key.encode())
            ),
            None,
        )
        if user is None or scope["method"] != "POST":
            await _respond(send, 403, b"Forbidden")
            return
        body, more = b"", True
        while more and len(body) <= BYTES_REQUEST_MAX:
            message = await receive()
            body += message.get("body", b"")
            more = message.get("more_body", False)
        try:
            session = self.open_viewer(user, **json.loads(body))
        except (SessionLimitError, OSError) as e:
            await _respond(send, 409, str(e).encode(), "text/plain; charset=utf-8")
            return
        await _respond(send, 200, json.dumps(session.id), "application/json")

    async def _http_caller(self, path: str, scope, send) -> None:
        """Answer the signed-in caller: the tabs, their window, or their viewers."""
        status, heading, detail, log = 200, "Starting PML Studio", "", ""
        again = ""
        try:
            caller, cookie = await self.caller(scope)
            if caller is None:
                status, heading = 401, "Sign in to Lab4 to use PML Studio"
            elif path == "":
                page = PAGE_TABS.read_bytes()
                await _respond(send, 200, page, "text/html; charset=utf-8")
                return
            elif path != "window":
                await self._http_viewers(path, str(caller.user_id), scope, send)
                return
            else:
                session = self.sessions.get(str(caller.user_id))
                failed = session is not None and session.proc.poll() not in ENDED
                if not failed or scope["query_string"] == b"again":
                    session = await self.session_for(caller, cookie)
                else:
                    status, heading = 500, "PML Studio stopped with an error"
                    detail = "Send the text below to a Lab4 owner."
                    log = session.log_tail()
                    again = " <a href='./?again'>Start it again</a>"
                if session.state == "ready":
                    await self._canvas(send, TITLE_WINDOW)
                    return
        except SessionLimitError as e:
            status, heading, detail = 503, "PML Studio is full", str(e)
        except urllib.error.HTTPError as e:
            status, heading = 502, "Lab4 refused to give your credentials"
            detail = f"{e.code} {e.reason}; ask a Lab4 owner"
        except OSError as e:
            status, heading, detail = 502, "Lab4 does not answer", str(e)
        await self._status(send, status, heading, detail, log, again)

    async def _http_viewers(self, path: str, user: str, scope, send) -> None:
        """The user's viewers as json, one of them, or closing it."""
        opened = {s.id: s for s in self.viewers(user)}
        _, _, rest = path.partition("/")
        name, _, action = rest.partition("/")
        if not rest:
            # the tabs ask for this while they are open, so a hidden viewer is not idle
            now = time.monotonic()
            for session in (*opened.values(), self.sessions.get(user)):
                if session is not None:
                    session.idle_since = now
            body = [
                {
                    "id": s.id,
                    "asked": s.asked,
                    "name": s.name,
                    "detail": s.detail,
                    "path": f"{ROOT}/{s.path.relative_to(Path(self.mount_root).resolve())}",
                }
                for s in opened.values()
            ]
            await _respond(send, 200, json.dumps(body), "application/json")
        elif name not in opened or action not in ("", "close"):
            await _respond(send, 404, b"Not Found")
        elif action == "close":
            if scope["method"] != "POST" or not self.same_site(scope):
                await _respond(send, 403, b"Forbidden")
                return
            await self.stop(name, "closed")
            self.sessions.pop(name, None)
            await _respond(send, 200, b"closed")
        elif opened[name].proc.poll() is not None:
            await self._status(
                send,
                500,
                f"{opened[name].title} stopped with an error",
                "Close the tab and open it again.",
                opened[name].log_tail(),
            )
        elif opened[name].state == "ready":
            await self._canvas(send, opened[name].title)
        else:
            await self._status(send, 200, f"Opening {opened[name].title}")

    async def _canvas(self, send, title: str) -> None:
        page = page_html(title, f"Connecting to {title} ...")
        page = page.replace("</head>", f"{STYLE_PAGE}</head>")
        await _respond(send, 200, page, "text/html; charset=utf-8")

    async def _status(
        self, send, status: int, heading: str, detail="", log="", link=""
    ) -> None:
        page = _status_page(heading, detail, log, "./", refresh=status == 200)
        page = page.replace(" <a href='./'>sessions</a>", link)
        await _respond(send, status, page, "text/html; charset=utf-8")

    def same_site(self, scope) -> bool:
        """Whether the request came from a page of this site; another site's page can send the visitor's cookie too."""
        headers = dict(scope["headers"])
        origin = urlsplit(headers.get(b"origin", b"").decode("latin-1")).netloc
        return origin == headers.get(b"host", b"").decode("latin-1")

    async def _websocket(self, scope, receive, send) -> None:
        """Carry the caller's window or viewer, for pages of this site only."""
        try:
            caller, _ = await self.caller(scope)
        except OSError:
            caller = None
        path = scope["path"].strip("/")
        name = path.removeprefix("viewers/")
        if path == "window" and caller is not None:
            name = str(caller.user_id)
        elif caller is None or not name.startswith(f"{caller.user_id}-"):
            name = None
        if name is None or not self.same_site(scope):
            await send({"type": "websocket.close", "code": 1008})
            return
        window = asyncio.create_task(
            super()._websocket({**scope, "path": f"/s/{name}/"}, receive, send)
        )
        signed_out = asyncio.create_task(self.wait_sign_out(scope, caller))
        await asyncio.wait({window, signed_out}, return_when=asyncio.FIRST_COMPLETED)
        signed_out.cancel()
        if not window.done():
            window.cancel()
            await send({"type": "websocket.close", "code": 1008})
        await asyncio.gather(window, signed_out, return_exceptions=True)

    async def wait_sign_out(self, scope, caller: Caller) -> None:
        """Return once the website no longer knows the cookie as caller's; an unreachable website changes nothing."""
        while True:
            await asyncio.sleep(SECONDS_CALLER)
            try:
                now, _ = await self.caller(scope)
            except OSError:
                continue
            if now != caller:
                return


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="serve every signed-in Lab4 user")
    serve.add_argument("--lab4", required=True, help="address of the Lab4 website")
    serve.add_argument("--host", default="127.0.0.1", help="interface to listen on")
    serve.add_argument("--port", type=int, default=PORT)
    serve.add_argument(
        "--max-sessions", type=int, default=20, help="windows and viewers, everyone's"
    )
    serve.add_argument(
        "--max-viewers", type=int, default=4, help="viewers one person has open"
    )
    serve.add_argument(
        "--idle-minutes", type=float, default=30, help="stop a window nobody has open"
    )
    serve.add_argument(
        "--state", type=Path, default=Path.home() / ".imgui_lab4_interface" / "hosted"
    )
    window = commands.add_parser("window", help="one user's window; the host runs it")
    window.add_argument("--port", type=int, required=True)
    window.add_argument("--studio", required=True, help="the host's address")
    window.add_argument("--parent-pid", type=int, required=True)
    for command in (serve, window):
        command.add_argument(
            "--biohpc", default=ROOT, help="local folder /biohpc is mounted at"
        )
    args = parser.parse_args()
    if args.command == "window":
        serve_window(args.port, args.biohpc, args.studio, args.parent_pid)
        return
    Host(
        lab4=args.lab4,
        mount_root=args.biohpc,
        dir_state=args.state,
        host=args.host,
        port=args.port,
        max_sessions=args.max_sessions,
        max_viewers=args.max_viewers,
        idle_timeout=60 * args.idle_minutes,
    ).serve()


if __name__ == "__main__":
    main()
