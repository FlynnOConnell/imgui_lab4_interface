"""The window as the Lab4 website shows it, against a made-up website; no window process is started."""

import asyncio
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

pytest.importorskip("mbo_utilities.gui.window_server")
pytest.importorskip("uvicorn")

from imgui_lab4_interface import hosted
from imgui_lab4_interface.hosted import Caller, Host, HostedApp

USERS = {"session=a": (1, "ann"), "session=b": (2, "bo")}


class Website(BaseHTTPRequestHandler):
    """Lab4's session and credentials endpoints for USERS."""

    signed_out: set = set()

    def do_GET(self):
        cookie = self.headers["Cookie"]
        user = None if cookie in self.signed_out else USERS.get(cookie)
        if self.path == "/api/v1/session":
            body = {"authenticated": user is not None}
            if user:
                body["user"] = {"gitlabUserId": user[0], "username": user[1]}
        else:
            body = {"DB_USER": f"lab4_u_{user[0]}"}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def log_message(self, *args):
        pass


class RecordingHost(Host):
    """A host that notes who it would start a window for."""

    def start(self, caller, credentials):
        self.started = [*getattr(self, "started", []), (caller, credentials)]
        raise hosted.SessionLimitError("not started in tests")


@pytest.fixture
def host(tmp_path):
    Website.signed_out = set()
    server = HTTPServer(("127.0.0.1", 0), Website)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield RecordingHost(
        lab4=f"http://127.0.0.1:{server.server_port}",
        mount_root=str(tmp_path),
        dir_state=tmp_path / "state",
        max_viewers=2,
        max_sessions=5,
    )
    server.shutdown()


def scope(cookie: str, **headers) -> dict:
    headers = {"cookie": cookie, "host": "lab4", **headers}
    return {
        "type": "http",
        "method": "GET",
        "path": "/window/",
        "query_string": b"",
        "headers": [(k.encode(), v.encode()) for k, v in headers.items()],
    }


class Sent(list):
    """An ASGI send that keeps the messages."""

    async def __call__(self, message):
        self.append(message)


def test_each_person_gets_their_own_credentials(host):
    for cookie in USERS:
        asyncio.run(host._http(scope(cookie), None, Sent()))
    assert host.started == [
        (Caller(1, "ann"), {"DB_USER": "lab4_u_1"}),
        (Caller(2, "bo"), {"DB_USER": "lab4_u_2"}),
    ]


def test_signed_out_and_foreign_pages_get_no_window(host):
    sent = Sent()
    asyncio.run(host._http(scope("session=nobody"), None, sent))
    assert sent[0]["status"] == 401
    for request in (
        scope("session=nobody", origin="http://lab4"),
        scope("session=a", origin="http://evil.example"),
        scope("session=a"),
    ):
        sent = Sent()
        asyncio.run(host._websocket(request, None, sent))
        assert sent == [{"type": "websocket.close", "code": 1008}]
    assert not hasattr(host, "started")


def test_signing_out_ends_the_wait(host, monkeypatch):
    monkeypatch.setattr(hosted, "SECONDS_CALLER", 0.05)
    Website.signed_out = {"session=a"}
    waiting = host.wait_sign_out(scope("session=a"), Caller(1, "ann"))
    asyncio.run(asyncio.wait_for(waiting, 5))


def test_the_window_writes_nowhere_until_its_folders_are_known(tmp_path, monkeypatch):
    monkeypatch.setenv("IMGUI_LAB4_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("LAB4_SECRETS_PATH", str(tmp_path / "missing.json"))
    (tmp_path / "mount" / "data4").mkdir(parents=True)
    app = HostedApp(mount_root=str(tmp_path / "mount"), host="http://127.0.0.1:1")
    assert app.page == "recordings"
    assert [k for k in ("home", "transfer", "settings", "browse") if app.shows(k)] == [
        "browse"
    ]
    with pytest.raises(PermissionError):
        app.storage.mkdir("/biohpc/data4/x")
    app.open_local(local=Path("/biohpc/data4/x"), kind="masknmf-run")
    assert app.failed and app.launched is None
    app.close()


@pytest.fixture
def viewers(host, tmp_path, monkeypatch):
    """The host with three recordings on its /biohpc; a viewer it starts only sleeps, its command kept in started."""
    started, homes = [], []

    def popen(command, **options):
        started.append(command)
        homes.append(Path(options["env"]["MBO_DIR"]))
        options = {k: v for k, v in options.items() if k in ("stdout", "stderr")}
        sleep = [sys.executable, "-c", "import time; time.sleep(60)"]
        return POPEN(sleep, start_new_session=True, **options)

    monkeypatch.setattr(hosted.subprocess, "Popen", popen)
    (tmp_path / "data4" / "ann").mkdir(parents=True)
    for name in "abc":
        (tmp_path / "data4" / f"{name}.mesc").touch()
    host.started_viewers, host.settings_viewers = started, homes
    yield host
    for session in host.sessions.values():
        session.proc.kill()


POPEN = subprocess.Popen


def request(host, path: str, cookie: str, method: str = "GET", **headers) -> Sent:
    sent = Sent()
    asked = {**scope(cookie, **headers), "path": path, "method": method}
    asyncio.run(host._http(asked, None, sent))
    return sent


def test_a_viewer_writes_only_in_its_users_folders(viewers, tmp_path):
    viewers.open_viewer(
        "1",
        "studio",
        str(tmp_path / "data4" / "a.mesc"),
        "MUnit_1",
        ["/biohpc/data4/ann", "/biohpc/data4/missing", "/biohpc", "/biohpc/../state"],
    )
    command = viewers.started_viewers[0]
    assert [o for o in command if o.startswith("--write")] == [
        "--write=/dev",
        f"--write={tmp_path / 'state' / '1' / 'viewers'}",
        f"--write={tmp_path / 'data4' / 'ann'}",
    ]
    assert command[-2:] == ["--unit", "MUnit_1"]
    with pytest.raises(PermissionError, match="outside /biohpc"):
        viewers.open_viewer("1", "studio", "/etc/hostname", None, [])


def test_a_recording_opens_once_and_viewers_are_limited(viewers, tmp_path):
    paths = [str(tmp_path / "data4" / f"{name}.mesc") for name in "abc"]
    first = viewers.open_viewer("1", "studio", paths[0], None, [])
    asked = first.asked
    assert viewers.open_viewer("1", "studio", paths[0], None, []) is first
    assert first.asked > asked
    viewers.open_viewer("1", "studio", paths[1], None, [])
    with pytest.raises(hosted.SessionLimitError, match="close a tab first"):
        viewers.open_viewer("1", "studio", paths[2], None, [])
    assert viewers.open_viewer("2", "studio", paths[0], None, []) is not first


def test_work_on_anothers_recording_is_saved_in_the_users_folder(viewers, tmp_path):
    (tmp_path / "data4" / "ann" / "own.mesc").touch()
    for path in ("a.mesc", "ann/own.mesc"):
        local = str(tmp_path / "data4" / path)
        viewers.open_viewer("1", "studio", local, None, ["/biohpc/data4/ann"])
    preferences = [
        folder / "settings" / "preferences.json" for folder in viewers.settings_viewers
    ]
    assert json.loads(preferences[0].read_text()) == {
        "options": {"roi_folder": str(tmp_path / "data4" / "ann" / "studio")}
    }
    assert not preferences[1].exists()


def test_a_recording_opens_in_each_viewer(viewers, tmp_path):
    path = str(tmp_path / "data4" / "a.mesc")
    viewers.max_viewers = 3
    titles = [
        viewers.open_viewer("1", viewer, path, "MSession_0/MUnit_1", []).title
        for viewer in hosted.VIEWERS
    ]
    assert titles == [
        "a.mesc MUnit_1",
        "a.mesc MUnit_1 dashboard",
        "a.mesc MUnit_1 annotation",
    ]
    assert viewers.started_viewers[2][-8:-6] == ["stack-annotate", path]


def test_a_viewer_answers_only_the_person_who_opened_it(viewers, tmp_path):
    path = str(tmp_path / "data4" / "a.mesc")
    name = viewers.open_viewer("1", "studio", path, "MSession_0/MUnit_1", []).id
    (viewer,) = json.loads(request(viewers, "/viewers", "session=a")[1]["body"])
    del viewer["asked"]
    assert viewer == {
        "id": name,
        "name": "a.mesc",
        "detail": "MUnit_1",
        "path": "/biohpc/data4/a.mesc",
    }
    assert json.loads(request(viewers, "/viewers", "session=b")[1]["body"]) == []
    page, close, site = f"/viewers/{name}/", f"/viewers/{name}/close", "http://lab4"
    assert request(viewers, page, "session=a")[0]["status"] == 200
    assert request(viewers, page, "session=b")[0]["status"] == 404
    assert request(viewers, page, "session=nobody")[0]["status"] == 401
    sent = Sent()
    asked = {**scope("session=b", origin=site), "path": page}
    asyncio.run(viewers._websocket(asked, None, sent))
    assert sent == [{"type": "websocket.close", "code": 1008}]
    for cookie, method, origin, status in (
        ("session=b", "POST", site, 404),
        ("session=a", "POST", "http://evil.example", 403),
        ("session=a", "GET", site, 403),
        ("session=a", "POST", site, 200),
    ):
        sent = request(viewers, close, cookie, method, origin=origin)
        assert sent[0]["status"] == status
    assert viewers.viewers("1") == []


def test_only_a_window_opens_viewers(viewers):
    for key in ("", "wrong"):
        sent = request(
            viewers, "/open", "session=a", "POST", **{hosted.SESSION_KEY_HEADER: key}
        )
        assert sent[0]["status"] == 403
