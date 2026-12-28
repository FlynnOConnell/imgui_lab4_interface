"""
PML Studio in a browser, as the Lab4 website shows it: one window process per signed-in person.

Host answers /studio-live/ behind the website's Caddy. It passes the browser's Lab4 cookie on to the website to learn
who is asking, and starts that person a window of their own with their own Lab4 credentials. Nothing the browser sends
names a person or a window, so nobody can reach another's.

Needs pml_utilities with its server extra, which draws the window and carries it to the browser.

    python -m imgui_lab4_interface.hosted serve --lab4 http://127.0.0.1:5000 --biohpc /biohpc
"""

import argparse
import asyncio
import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import NamedTuple, Optional
from urllib.parse import urlsplit

import imgui_data_loader as idl
from imgui_bundle import hello_imgui, imgui
from mbo_utilities.gui.canvas_server import (
    SESSION_KEY_ENV,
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

from imgui_lab4_interface.app import THEME, TITLE_WINDOW, Lab4App
from imgui_lab4_interface.config import Settings
from imgui_lab4_interface.shortcut import DIR_ASSETS

ROOT = "/biohpc"
# pages that work without the user's own computer: Transfer reads local files, the rest start programs on it
PAGES_HOSTED = ("recordings", "browse")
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
# pml_utilities puts its badges bottom right, over the window's own buttons
STYLE_PAGE = (
    "<style>#fit, #canvas .renderview-resizer { display: none; }"
    " #status { inset: 4px auto auto 50%; transform: translateX(-50%); }</style>"
)
# exit codes of a window that is running, was closed, or was stopped by the host
ENDED = (None, 0, -signal.SIGTERM, -signal.SIGKILL)
# how long one answer from the website stands for a cookie, so signing out reaches the window within it
SECONDS_CALLER = 30
TIMEOUT_LAB4 = 10


class HostedApp(Lab4App):
    """
    The window on the website: signed in with its user's credentials, limited to PAGES_HOSTED, and never writing
    outside the user's Lab4 folders. Until the folders are known it writes nowhere.
    """

    hosted = True
    page_start = "recordings"

    def __init__(self, mount_root: str):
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

    def open_local(
        self, local: Path, kind: Optional[str], unit: Optional[str] = None
    ) -> None:
        """Viewers are programs on a desktop; the website cannot show them yet."""
        self.message = f"open {local.name} from PML Studio on your computer; the website cannot show it yet"
        self.failed = True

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


def serve_window(port: int, mount_root: str, parent_pid: int) -> None:
    """Draw one HostedApp for the browser until the host stops it or is gone."""
    select_http_backend()
    app = HostedApp(mount_root=mount_root)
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
    """A signed-in Lab4 user, as the website names them."""

    user_id: int
    username: str


class Host(Gateway):
    """
    Serves each signed-in Lab4 user their own window at /.

    Args:
        lab4 (str): The website's address, asked who a cookie belongs to
        mount_root (str): Local folder /biohpc is mounted at
        dir_state (Path): Holds a folder per user: credentials, settings and log
    """

    def __init__(self, lab4: str, mount_root: str, dir_state: Path, **options):
        super().__init__(**options)
        self.lab4 = lab4.rstrip("/")
        self.mount_root = mount_root
        self.dir_state = dir_state
        # sha256 of a cookie header: the caller and when the answer expires
        self.callers: dict[str, tuple[Optional[Caller], float]] = {}

    def ask_lab4(self, path: str, cookie: str) -> dict:
        request = urllib.request.Request(
            f"{self.lab4}/api/v1/{path}", headers={"Cookie": cookie}
        )
        with urllib.request.urlopen(request, timeout=TIMEOUT_LAB4) as response:
            return json.load(response)

    async def caller(self, scope) -> tuple[Optional[Caller], str]:
        """Who sent the request, None when signed out, and their cookie header."""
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
                caller = Caller(int(user["gitlabUserId"]), user["username"])
            self.callers[key] = caller, now + SECONDS_CALLER
        return self.callers[key][0], cookie

    def start(self, caller: Caller, credentials: dict) -> Session:
        """Start the caller's window process; the watcher marks it ready once it listens."""
        if len(self.live()) >= self.max_sessions:
            raise SessionLimitError(
                f"{self.max_sessions} people are using PML Studio, the most this server runs"
            )
        folder = self.dir_state / str(caller.user_id)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path_credentials = folder / "secrets.json"
        path_credentials.touch(mode=0o600)
        path_credentials.write_text(json.dumps(credentials))
        port, key = _free_port(), os.urandom(24).hex()
        log = folder / "window.log"
        with log.open("wb") as out:
            process = subprocess.Popen(
                [
                    *(sys.executable, "-m", "imgui_lab4_interface.hosted", "window"),
                    *("--port", str(port), "--biohpc", self.mount_root),
                    *("--parent-pid", str(os.getpid())),
                ],
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                env={
                    **os.environ,
                    SESSION_KEY_ENV: key,
                    "IMGUI_LAB4_HOME": str(folder),
                    "LAB4_SECRETS_PATH": str(path_credentials),
                },
                start_new_session=True,
            )
        session = Session(
            str(caller.user_id), Path(caller.username), "", port, key, log, process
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
        name = scope["path"].lstrip("/")
        if name == "renderview-client.js":
            await _respond(send, 200, client_js(), "text/javascript")
            return
        if name in resources and name != "index.html":
            content_type, body = resources[name]
            await _respond(send, 200, body, content_type)
            return
        if name:
            await _respond(send, 404, b"Not Found")
            return
        status, heading, detail, log = 200, "Starting PML Studio", "", ""
        try:
            caller, cookie = await self.caller(scope)
            if caller is None:
                status, heading = 401, "Sign in to Lab4 to use PML Studio"
            else:
                session = self.sessions.get(str(caller.user_id))
                failed = session is not None and session.proc.poll() not in ENDED
                if not failed or scope["query_string"] == b"again":
                    session = await self.session_for(caller, cookie)
                else:
                    status, heading = 500, "PML Studio stopped with an error"
                    detail = "Send the text below to a Lab4 owner."
                    log = session.log_tail()
                if session.state == "ready":
                    page = page_html(TITLE_WINDOW, "Connecting to PML Studio ...")
                    page = page.replace("</head>", f"{STYLE_PAGE}</head>")
                    await _respond(send, 200, page, "text/html; charset=utf-8")
                    return
        except SessionLimitError as e:
            status, heading, detail = 503, "PML Studio is full", str(e)
        except urllib.error.HTTPError as e:
            status, heading = 502, "Lab4 refused to give your credentials"
            detail = f"{e.code} {e.reason}; ask a Lab4 owner"
        except OSError as e:
            status, heading, detail = 502, "Lab4 does not answer", str(e)
        page = _status_page(heading, detail, log, "./", refresh=status == 200)
        link = " <a href='./?again'>Start it again</a>" if status == 500 else ""
        page = page.replace(" <a href='./'>sessions</a>", link)
        await _respond(send, status, page, "text/html; charset=utf-8")

    async def _websocket(self, scope, receive, send) -> None:
        """Carry the caller's own window; a page of another site is refused, whatever cookie came with it."""
        headers = dict(scope["headers"])
        origin = urlsplit(headers.get(b"origin", b"").decode("latin-1")).netloc
        try:
            caller, _ = await self.caller(scope)
        except OSError:
            caller = None
        if caller is None or origin != headers.get(b"host", b"").decode("latin-1"):
            await send({"type": "websocket.close", "code": 1008})
            return
        window = asyncio.create_task(
            super()._websocket(
                {**scope, "path": f"/s/{caller.user_id}/"}, receive, send
            )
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
    serve.add_argument("--max-users", type=int, default=20)
    serve.add_argument(
        "--idle-minutes", type=float, default=30, help="stop a window nobody has open"
    )
    serve.add_argument(
        "--state", type=Path, default=Path.home() / ".imgui_lab4_interface" / "hosted"
    )
    window = commands.add_parser("window", help="one user's window; the host runs it")
    window.add_argument("--port", type=int, required=True)
    window.add_argument("--parent-pid", type=int, required=True)
    for command in (serve, window):
        command.add_argument(
            "--biohpc", default=ROOT, help="where /biohpc is mounted here"
        )
    args = parser.parse_args()
    if args.command == "window":
        serve_window(args.port, args.biohpc, args.parent_pid)
        return
    Host(
        lab4=args.lab4,
        mount_root=args.biohpc,
        dir_state=args.state,
        host=args.host,
        port=args.port,
        max_sessions=args.max_users,
        idle_timeout=60 * args.idle_minutes,
    ).serve()


if __name__ == "__main__":
    main()
