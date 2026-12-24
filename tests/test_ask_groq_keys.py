"""ask_groq must move to another key when one is limited or refused."""
from types import SimpleNamespace

import groq
import httpx
import pytest

from agentic import ask_groq as ag

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}


def error(status, headers=None):
    response = httpx.Response(status, headers=headers, request=httpx.Request("POST", "http://groq.test"))
    return {429: groq.RateLimitError, 401: groq.AuthenticationError}[status]("nope", response=response, body=None)


class Client:
    def __init__(self, *outcomes):
        self.outcomes, self.calls = list(outcomes), 0
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, **_):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='{"ok": true}'))])


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(ag.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(ag.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    return now


def ask(monkeypatch, *clients):
    monkeypatch.setattr(ag, "groq_clients", lambda timeout: list(clients))
    return ag.ask_groq("s", "u", SCHEMA)


def test_switches_key_without_waiting(monkeypatch, clock):
    clients = Client(error(429, {"retry-after": "900"})), Client(error(401)), Client("ok")
    assert ask(monkeypatch, *clients) == {"ok": True}
    assert [c.calls for c in clients] == [1, 1, 1] and clock[0] == 1000


def test_waits_when_every_key_is_limited(monkeypatch, clock):
    a, b = Client(error(429, {"retry-after": "30"}), "ok"), Client(error(429, {"retry-after": "900"}))
    assert ask(monkeypatch, a, b) == {"ok": True}
    assert 1030 <= clock[0] < 1040


def test_every_key_refused(monkeypatch, clock):
    with pytest.raises(groq.AuthenticationError):
        ask(monkeypatch, Client(error(401)), Client(error(401)))
