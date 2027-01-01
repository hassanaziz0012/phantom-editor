"""
The door for phones (app/native/src/engine/phone.rs): a real engine on this computer whose door is on 127.0.0.1 instead of
Tailscale's address, and a phone that is this file. The Android app's own side is in app/android.
"""

import hashlib
import hmac
import http.client
import json
import os
import socket
import time

import pytest

from tests.app_support import Machine, needs_engine, wait, write

pytestmark = needs_engine


class Phone:
    def __init__(self, pc: Machine, port: int):
        self.pc, self.port, self.id, self.key = pc, port, "", b""

    def send(self, method, path, body=b"", headers=None):
        """One request as it is: (status, answer)."""
        line = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        line.request(method, path, body or None, headers or {})
        answer = line.getresponse()
        got = answer.read()
        line.close()
        return answer.status, got

    def signed(self, method, path, body=b"", at=None, once=None, key=None):
        at, once, sent = str(int(at or time.time())), once or os.urandom(16).hex(), hashlib.sha256(body).hexdigest()
        sign = hmac.new(key or self.key, f"{method}\n{path}\n{at}\n{once}\n{sent}".encode(), "sha256").hexdigest()
        return {"X-Phantom-Phone": self.id, "X-Phantom-Time": at, "X-Phantom-Once": once, "X-Phantom-Body": sent, "X-Phantom-Sign": sign}

    def ask(self, method, path, body=None, **how):
        data = b"" if body is None else json.dumps(body).encode()
        status, got = self.send(method, path, data, self.signed(method, path, data, **how))
        return status, json.loads(got) if got[:1] in (b"{", b"[") else got

    def pair(self, code, name="Pixel"):
        status, got = self.send("POST", "/api/phone/pair", json.dumps({"secret": code.replace("-", "")[4:], "name": name}).encode())
        got = json.loads(got)
        if status == 200:
            self.id, self.key = got["id"], bytes.fromhex(got["key"])
        return status, got


@pytest.fixture
def pc(tmp_path):
    machine = Machine(tmp_path, env={"PHANTOM_APP_PHONE_AT": "127.0.0.1:0"})
    yield machine
    machine.stop()


def code(pc):
    return pc.ask("POST", "/api/phone", {"do": "pair"})[1]["pairing"]["code"]


def door(pc):
    note = pc.home / "data" / "phone-port"
    wait(lambda: pc.get("/api/phone")["open"] and note.exists())
    return Phone(pc, int(note.read_text()))


@pytest.fixture
def phone(pc):
    shown = code(pc)
    it = door(pc)
    assert it.pair(shown)[0] == 200
    return it


def closed(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def test_closed_until_he_pairs_one(pc):
    assert not (pc.home / "data" / "phone-port").exists()
    assert pc.get("/api/phone") == {"phones": [], "address": "127.0.0.1:0", "open": False, "pairing": None, "problem": None}


def test_pairing_and_removing(pc):
    shown = code(pc)
    phone = door(pc)
    assert phone.pair("XXXX-XXXX-XXXX")[0] == 403
    status, got = phone.pair(shown)
    assert status == 200 and got["name"] == "arch"
    assert Phone(pc, phone.port).pair(shown)[0] == 403, "a code works once"
    listed = pc.get("/api/phone")
    assert [p["name"] for p in listed["phones"]] == ["Pixel"] and "key" not in json.dumps(listed)
    assert (pc.home / "data" / "phones.json").stat().st_mode & 0o077 == 0
    assert phone.ask("GET", "/api/state")[1]["machine"]["name"] == "arch"
    pc.stop()
    pc.start()
    phone.port = door(pc).port
    assert phone.ask("GET", "/api/state")[0] == 200, "still paired after a restart"
    pc.ask("POST", "/api/phone", {"do": "remove", "id": phone.id})
    wait(lambda: closed(phone.port))


def test_a_few_wrong_codes_end_it(pc):
    shown = code(pc)
    phone = door(pc)
    assert [phone.pair("0000-0000-0000")[0] for _ in range(5)] == [403] * 5
    try:
        assert phone.pair(shown)[0] == 403
    except OSError:
        pass  # nothing to pair with: the door is shut again
    assert pc.get("/api/phone")["phones"] == []


def test_the_pc_proves_itself(phone):
    got = phone.ask("GET", "/api/phone/hello?challenge=abc")[1]
    assert got["proof"] == hmac.new(phone.key, b"hello\nabc", "sha256").hexdigest()


def test_only_signed_requests(phone):
    assert phone.send("GET", "/api/state")[0] == 401
    assert phone.ask("GET", "/api/state", key=b"x" * 32)[0] == 401
    assert phone.ask("GET", "/api/state", at=time.time() - 900)[0] == 400
    good = phone.signed("GET", "/api/state")
    assert phone.send("GET", "/api/jobs", headers=good)[0] == 401, "a signature is for one address"
    assert phone.send("GET", "/api/state", headers=good)[0] == 200
    assert phone.send("GET", "/api/state", headers=good)[0] == 409, "and for one time"
    swapped = phone.signed("POST", "/api/ideas", b'{"idea": "mine"}')
    assert phone.send("POST", "/api/ideas", b'{"idea": "evil"}', swapped)[0] >= 400
    assert phone.send("GET", "/media/x/final.mp4")[0] == 401


def test_what_a_phone_may_not_do(pc, phone):
    for method, path, body in [
        ("GET", "/api/phone", None), ("POST", "/api/phone", {"do": "pair"}), ("POST", "/api/%70hone", {"do": "pair"}), ("GET", "/api/peer/state", None),
        ("POST", "/api/projects/A/open", {"what": "folder"}), ("PATCH", "/api/settings", {"peer": {"role": "laptop"}}),
        ("PATCH", "/api/settings", {"claude": {"permission_mode": "bypassPermissions"}}),
    ]:
        assert phone.ask(method, path, body)[0] == 403, path
    assert phone.ask("PATCH", "/api/settings", {"schedule_goal_per_week": 4})[0] == 200
    assert pc.get("/api/settings")["schedule_goal_per_week"] == 4


def test_it_works_like_the_window(pc, phone):
    assert phone.ask("POST", "/api/projects", {"name": "From the phone"})[0] == 200
    assert (pc.projects / "From the phone" / "outline.md").exists() or (pc.home / "fake" / "ran.txt").exists()
    write(pc.projects / "From the phone" / "final.mp4", bytes(range(256)) * 400)
    path = "/media/From%20the%20phone/final.mp4"
    wait(lambda: phone.ask("GET", path)[0] == 200)
    status, part = phone.send("GET", path, headers={**phone.signed("GET", path), "Range": "bytes=256-259"})
    assert status == 206 and part == bytes(range(4)), "a video can be played from anywhere"
    assert phone.ask("GET", "/small/From%20the%20phone/final.mp4")[0] == 404, "no small copy yet: the app plays the whole one"


def test_news_for_the_phone(pc, phone):
    now = phone.ask("GET", "/api/phone/notices?after=0")[1]
    assert set(now) == {"now", "in_use", "notices"}
    write(pc.fake / "projects-status.sh", "exit 3\n")
    assert phone.ask("POST", "/api/jobs", {"type": "command", "argv": ["projects", "status"], "title": "Look"})[0] == 200
    news = wait(lambda: phone.ask("GET", f"/api/phone/notices?after={now['now']}")[1]["notices"])
    assert "Look" in news[0]["title"] and news[0]["route"].startswith("/jobs")


def test_an_open_line_ends_when_its_phone_is_removed(pc, phone):
    line = http.client.HTTPConnection("127.0.0.1", phone.port, timeout=40)
    line.request("GET", "/api/events", headers=phone.signed("GET", "/api/events"))
    answer = line.getresponse()
    assert answer.status == 200
    pc.ask("POST", "/api/phone", {"do": "remove", "id": phone.id})
    assert answer.read() is not None  # comes back once the PC hangs up
