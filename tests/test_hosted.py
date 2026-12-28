"""The window as the Lab4 website shows it, against a made-up website; no window process is started."""

import asyncio
import json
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
    )
    server.shutdown()


def scope(cookie: str, **headers) -> dict:
    headers = {"cookie": cookie, "host": "lab4", **headers}
    return {
        "type": "http",
        "path": "/",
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
    app = HostedApp(mount_root=str(tmp_path / "mount"))
    assert app.page == "recordings"
    assert [k for k in ("home", "transfer", "settings", "browse") if app.shows(k)] == [
        "browse"
    ]
    with pytest.raises(PermissionError):
        app.storage.mkdir("/biohpc/data4/x")
    app.open_local(local=Path("/biohpc/data4/x.h5"), kind="masknmf")
    assert app.failed and app.launched is None
    app.close()
