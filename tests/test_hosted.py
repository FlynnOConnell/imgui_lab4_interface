"""The window as the Lab4 website shows it, against a made-up website; no window process is started."""

import asyncio
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from test_transfer_page import settle

pytest.importorskip("mbo_utilities.gui.window_server")
pytest.importorskip("uvicorn")

from imgui_lab4_interface import hosted, staging
from imgui_lab4_interface.database import Schema
from imgui_lab4_interface.hosted import Caller, Host, HostedApp

USERS = {"session=a": (1, "ann"), "session=b": (2, "bo")}
NAMES = {1: "Ann Lee"}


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
                body["user"]["displayName"] = NAMES.get(user[0])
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
        (Caller(1, "Ann Lee"), {"DB_USER": "lab4_u_1"}),
        (Caller(2, "bo"), {"DB_USER": "lab4_u_2"}),
    ]


def test_a_window_asks_the_address_its_host_listens_on(host, monkeypatch):
    commands = []
    monkeypatch.setattr(
        hosted, "start_process", lambda command, *_: commands.append(command)
    )
    for listens, asked in (("10.0.0.7", "10.0.0.7"), ("0.0.0.0", "127.0.0.1")):
        host.host = listens
        Host.start(host, Caller(1, "ann"), {})
        command = commands[-1]
        address = command[command.index("--studio") + 1]
        assert address == f"http://{asked}:{host.port}"
        host.sessions.clear()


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


def test_every_viewer_saves_in_the_staging_folder(viewers, tmp_path):
    (tmp_path / "data4" / "ann" / "own.mesc").touch()
    folders, state = ["/biohpc/data4/ann"], tmp_path / "state" / "1"
    settings = state / "viewers" / ".mbo" / "settings" / "preferences.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"options": {"roi_autosave": False}, "x": 1}))
    for path, folder in (("a.mesc", "staging"), ("ann/own.mesc", "work/new")):
        local = str(tmp_path / "data4" / path)
        chosen = f"/biohpc/data4/ann/{folder}"
        viewers.open_viewer("1", "studio", local, None, folders, chosen)
        root = tmp_path / "data4" / "ann" / folder
        assert root.is_dir()
        assert json.loads(settings.read_text()) == {
            "options": {"roi_autosave": False, "roi_folder": str(root)},
            "x": 1,
        }
    assert viewers.settings_viewers == [state / "viewers" / ".mbo"] * 2
    items = staging.read_opened(state)
    assert list(items.values()) == [
        "/biohpc/data4/a.mesc",
        "/biohpc/data4/ann/own.mesc",
    ]
    assert [folder.rpartition("/")[0] for folder in items] == [
        "/biohpc/data4/ann/staging",
        "/biohpc/data4/ann/work/new",
    ]


def test_a_recording_goes_on_where_it_has_staged_work(viewers, tmp_path):
    folders, state = ["/biohpc/data4/ann"], tmp_path / "state" / "1"
    settings = state / "viewers" / ".mbo" / "settings" / "preferences.json"
    old, new = "/biohpc/data4/ann/staging", "/biohpc/data4/ann/new"
    local = str(tmp_path / "data4" / "a.mesc")
    viewers.max_viewers = 4
    viewers.open_viewer("1", "studio", local, None, folders, old)
    options = json.loads(settings.read_text())["options"]
    assert options["roi_autosave"]
    (item,) = staging.read_opened(state)
    (tmp_path / item.removeprefix("/biohpc/")).mkdir()
    for name, root in (("a", "staging"), ("b", "new")):
        local = str(tmp_path / "data4" / f"{name}.mesc")
        viewers.open_viewer("1", "dashboard", local, None, folders, new)
        options = json.loads(settings.read_text())["options"]
        assert options["roi_folder"] == str(tmp_path / "data4" / "ann" / root)


def test_staging_outside_the_users_folders_opens_nothing(viewers, tmp_path):
    local = str(tmp_path / "data4" / "a.mesc")
    for folder in ("/biohpc/data4/bo", "/biohpc/data4/ann/../bo", "/biohpc/data4/ann"):
        with pytest.raises(PermissionError, match="not in one of your Lab4 folders"):
            viewers.open_viewer(
                "1", "studio", local, None, ["/biohpc/data4/ann"], folder
            )
    assert viewers.started_viewers == []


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


def test_the_staging_page_lists_keeps_and_deletes(tmp_path, monkeypatch):
    monkeypatch.setenv("IMGUI_LAB4_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("LAB4_SECRETS_PATH", str(tmp_path / "missing.json"))
    mount = tmp_path / "mount"
    recording = mount / "data4" / "ann" / "own.mesc"
    recording.parent.mkdir(parents=True)
    recording.touch()
    app = HostedApp(mount_root=str(mount), host="http://127.0.0.1:1")
    folders = ["/biohpc/data4/ann"]
    app.schema = Schema("ann", {}, {}, [], [], folders, "/biohpc/data4/other")
    app.follow_folders()
    # a staging folder outside the user's folders is not used
    assert app.folder_staging == "/biohpc/data4/ann/staging"
    item = staging.item_folder(recording, mount / "data4" / "ann" / "staging")
    item.mkdir(parents=True)
    (item / "t.csv").write_text("x")
    os.utime(item / "t.csv", (1e9, 1e9))
    staging.record_item(
        tmp_path / "home",
        f"{app.folder_staging}/{item.name}",
        "/biohpc/data4/ann/own.mesc",
    )
    app.list_staging()
    settle(app)
    app.confirm_keep(app.items[0])
    app.confirm["run"](*app.confirm["args"])
    settle(app)
    assert app.message == "copied to /biohpc/data4/ann/own_processed"
    assert app.items[0].kept
    app.confirm_delete(app.items[0])
    assert "Viewers then" not in " ".join(app.confirm["lines"])
    app.confirm["run"](*app.confirm["args"])
    settle(app)
    assert app.items == []
    assert (mount / "data4" / "ann" / "own_processed" / "t.csv").exists()
    app.close()
