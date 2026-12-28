"""The app's HTTP side: who may talk to it, which files it gives out, ranges and the event stream."""

from __future__ import annotations

import http.client
import json
import socket
import threading
import time
from urllib.parse import quote

import pytest

from app import server
from tests.test_app_support import METADATA, add_project, engine, ready_project, stage, wait_for  # noqa: F401

OK = {"X-Phantom": "1"}


@pytest.fixture
def ask(engine):
    """ask(method, path, body, headers) -> (status, headers, bytes), sent exactly as written."""
    web = server.make_server(engine, 0)
    threading.Thread(target=web.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    port = web.server_port

    def ask(method, path, body=None, headers=None, host=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        connection.putrequest(method, path, skip_host=True)
        connection.putheader("Host", host or f"127.0.0.1:{port}")
        for name, value in {**(OK if headers is None else headers), "Content-Length": str(len(data or b""))}.items():
            connection.putheader(name, value)
        connection.endheaders(data)
        reply = connection.getresponse()
        out = reply.status, dict(reply.getheaders()), reply.read()
        connection.close()
        return out

    ask.port = port
    yield ask
    web.shutdown()
    web.server_close()


def data(reply) -> dict:
    assert reply[0] == 200, reply
    return json.loads(reply[2])


def test_only_our_own_page_gets_in(ask):
    settings = {"schedule_goal_per_week": 2}
    assert ask("GET", "/api/settings", headers={})[0] == 200
    assert ask("GET", "/api/settings", host="evil.example")[0] == 403                       # DNS rebinding
    assert ask("GET", "/api/settings", host=f"evil.example:{ask.port}")[0] == 403
    assert ask("GET", "/api/settings", host="127.0.0.1:1")[0] == 403
    assert ask("GET", "/", host="evil.example")[0] == 403
    assert ask("GET", "/api/settings", host=f"localhost:{ask.port}")[0] == 200
    assert ask("PATCH", "/api/settings", settings, headers={})[0] == 403                    # no X-Phantom
    assert ask("PATCH", "/api/settings", settings, headers={**OK, "Origin": "https://evil.example"})[0] == 403
    assert ask("PATCH", "/api/settings", settings, headers={**OK, "Origin": "null"})[0] == 403
    assert ask("PATCH", "/api/settings", settings, headers={**OK, "Origin": f"http://127.0.0.1:{ask.port}"})[0] == 200
    reply = ask("OPTIONS", "/api/settings")
    assert reply[0] == 501 and not any("access-control" in h.lower() for h in reply[1])


def test_listens_on_this_computer_only(engine):
    web = server.make_server(engine, 0)
    assert web.server_address[0] == "127.0.0.1"
    web.server_close()


@pytest.mark.parametrize("path", [
    "../../../data/secret.txt", "..%2f..%2f..%2fdata%2fsecret.txt", "%2fetc%2fpasswd", "/etc/passwd", "link.txt", "linkdir/secret.txt",
    "a%00b", "", "missing.txt", "shorts",
])
def test_files_outside_the_project_stay_private(engine, ask, tmp_path, path):
    folder = add_project(engine)
    (folder / "shorts").mkdir()
    secret = tmp_path / "data" / "secret.txt"
    secret.write_text("SECRET")
    (folder / "link.txt").symlink_to(secret)
    (folder / "linkdir").symlink_to(secret.parent)
    for kind in ("media", "thumb"):
        status, _, body = ask("GET", f"/{kind}/{quote('My video')}/{path}")
        assert status in (400, 404) and b"SECRET" not in body and b"root:" not in body


@pytest.mark.parametrize("project", ["..", "%2e%2e", "..%2f..", ".", "", "%2f", "_channel"])
def test_project_names_that_climb(ask, project):
    assert ask("GET", f"/media/{project}/app.json")[0] == 404
    assert ask("GET", f"/api/projects/{project}")[0] in (400, 404) or project == ""
    assert ask("PUT", f"/api/projects/{project}/outline", {"text": "x", "base_mtime": None})[0] in (400, 404)


def test_page_files(ask):
    status, headers, body = ask("GET", "/")
    assert status == 200 and b"<html" in body.lower() and "script-src" not in headers["Content-Security-Policy"]
    assert ask("GET", "/video/Some%20name")[2] == body
    assert ask("GET", "/", headers={"If-None-Match": headers["ETag"]})[0] == 304
    for path in ("/../server.py", "/..%2fserver.py", "/%2e%2e/config.py", "/js/../../api.py"):
        assert ask("GET", path)[0] == 404


def test_project_files_cannot_run_as_the_page(engine, ask):
    (add_project(engine) / "evil.html").write_text("<script>1</script>")
    headers = ask("GET", "/media/My%20video/evil.html")[1]
    assert "sandbox" in headers["Content-Security-Policy"] and headers["X-Content-Type-Options"] == "nosniff"


def test_ranges(engine, ask):
    (add_project(engine) / "final.mp4").write_bytes(bytes(range(100)))
    get = lambda value: ask("GET", "/media/My%20video/final.mp4", headers={"Range": value})
    for value, first, last in (("bytes=0-9", 0, 9), ("bytes=90-", 90, 99), ("bytes=-5", 95, 99), ("bytes=50-1000", 50, 99)):
        status, headers, body = get(value)
        assert (status, headers["Content-Range"], body) == (206, f"bytes {first}-{last}/100", bytes(range(first, last + 1)))
    assert get("bytes=100-")[0] == 416
    assert (get("bytes=1-2,5-6")[0], get("nonsense")[0]) == (200, 200)
    status, headers, body = ask("HEAD", "/media/My%20video/final.mp4")
    assert (status, headers["Content-Length"], body) == (200, "100", b"")


def test_requests_that_make_no_sense(engine, ask):
    ready_project(engine)
    assert ask("GET", "/api/nothing")[0] == 404
    assert ask("DELETE", "/api/state")[0] == 405
    assert ask("POST", "/api/jobs", b"{broken")[0] == 400
    assert ask("POST", "/api/jobs", b"[1]")[0] == 400
    assert ask("POST", "/api/jobs/none/cancel")[0] == 404
    assert ask("PATCH", "/api/settings", {"nope": 1})[0] == 400
    assert ask("PATCH", "/api/settings", {"peer": {"ssh_host": "-oProxyCommand=x"}})[0] == 400
    assert ask("PATCH", "/api/projects/My%20video/metadata", {"url": "x"})[0] == 400
    assert ask("PATCH", "/api/projects/My%20video/metadata", b"x" * 3_000_000)[0] == 413
    assert all("Traceback" not in ask("POST", f"/api/{p}", {"what": 5, "name": 5, "file": 5, "type": 5})[2].decode()
               for p in ("projects", "jobs", "refresh", "recordings/assign", "projects/My%20video/open", "projects/My%20video/upload"))


def test_every_read_answers(engine, ask):
    ready_project(engine)
    for path in ("state", "projects", "projects/My%20video", "shorts", "ideas", "channel", "jobs", "commands", "settings", "recordings"):
        assert isinstance(data(ask("GET", f"/api/{path}")), dict)
    names = [(c["group"], c["name"]) for c in data(ask("GET", "/api/commands"))["commands"]]
    assert ("research reddit", "post") in names and ("shorts post", "yt") in names and not [n for n in names if n[0] == "app"]


def test_two_requests_on_one_connection(engine, ask):
    connection = http.client.HTTPConnection("127.0.0.1", ask.port)
    for _ in range(3):
        connection.request("PATCH", "/api/settings", '{"schedule_goal_per_week": 4}', OK)
        assert json.loads(connection.getresponse().read())["schedule_goal_per_week"] == 4
    connection.close()


def test_event_stream(engine, ask):
    engine.publish = engine.hub.publish = server.Hub.publish.__get__(engine.hub)
    s = socket.create_connection(("127.0.0.1", ask.port))
    s.sendall(f"GET /api/events HTTP/1.1\r\nHost: 127.0.0.1:{ask.port}\r\n\r\n".encode())
    wait_for(engine.hub.listening)
    engine.publish("change", {"what": ["jobs"]})
    text = b""
    while b'"jobs"' not in text:
        text += s.recv(4096)
    assert b"text/event-stream" in text and b'event: change\ndata: {"what": ["jobs"]}\n\n' in text
    s.close()
    for _ in range(3):   # a closed page is noticed at the next writes
        engine.publish("change", {})
        time.sleep(0.05)
    wait_for(lambda: not engine.hub.listening())


def test_thumbnails_are_small_and_kept(engine, ask, tmp_path):
    from PIL import Image
    Image.effect_noise((1280, 720), 60).save(add_project(engine) / "thumbnail.png")
    status, headers, body = ask("GET", "/thumb/My%20video/thumbnail.png?w=320")
    assert (status, headers["Content-Type"]) == (200, "image/jpeg") and len(body) < 60_000
    assert ask("GET", "/thumb/My%20video/thumbnail.png?w=320")[2] == body and len(list((tmp_path / "cache/thumbs").iterdir())) == 1
    assert ask("GET", "/thumb/My%20video/outline.md")[0] == 404


def test_uploading_a_thumbnail(engine, ask):
    folder = ready_project(engine)
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    assert data(ask("POST", "/api/projects/My%20video/thumbnail?name=x.png", png)) == {"name": "thumbnail.png"}
    assert (folder / "thumbnail.png").read_bytes() == png and (folder / "thumbnail-old.png").read_bytes() == b"0" * 100
    assert ask("POST", "/api/projects/My%20video/thumbnail", b"<svg onload=1>")[0] == 400


def test_open_uses_only_the_three_known_things(engine, stage, ask):
    folder = ready_project(engine)
    assert ask("POST", "/api/projects/My%20video/open", {"what": "final"})[0] == 200
    assert ask("POST", "/api/projects/My%20video/open", {"what": "/etc"})[0] == 400
    assert stage.opened == [folder / "final.mp4"]
