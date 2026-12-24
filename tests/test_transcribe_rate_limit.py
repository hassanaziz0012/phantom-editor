"""Groq rate limits must slow a transcription down, not fail it."""
import groq
import httpx
import pytest

from video_editing import transcribe_cloud as tc


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(tc.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(tc.time, "sleep", lambda s: now.__setitem__(0, now[0] + s))
    return now


def error(status, headers=None):
    response = httpx.Response(status, headers=headers, request=httpx.Request("POST", "http://groq.test"))
    kind = {429: groq.RateLimitError, 401: groq.AuthenticationError}.get(status, groq.InternalServerError)
    return kind("nope", response=response, body=None)


def answers(monkeypatch, outcomes):
    calls = []

    def once(chunk, client, model, total):
        calls.append(client)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(tc, "_transcribe_chunk_once", once)
    return calls


def test_many_rate_limits_do_not_fail_the_chunk(monkeypatch, clock):
    calls = answers(monkeypatch, [error(429, {"retry-after": "6"}) for _ in range(10)] + ["ok"])
    assert tc.transcribe_single_chunk({"index": 0}, ["a"], "m", 1) == "ok"
    assert len(calls) == 11
    assert clock[0] >= 1060


def test_waits_as_long_as_groq_asks(monkeypatch, clock):
    answers(monkeypatch, [error(429, {"retry-after": "900"}), "ok"])
    assert tc.transcribe_single_chunk({"index": 0}, ["a"], "m", 1) == "ok"
    assert clock[0] >= 1900


def test_moves_to_a_free_key_without_waiting(monkeypatch, clock):
    calls = answers(monkeypatch, [error(429, {"retry-after": "900"}), "ok"])
    assert tc.transcribe_single_chunk({"index": 0}, ["a", "b"], "m", 1) == "ok"
    assert calls == ["a", "b"] and clock[0] == 1000


def test_gives_up_at_once_when_the_wait_is_too_long(monkeypatch, clock):
    answers(monkeypatch, [error(429, {"retry-after": "20000"})])
    with pytest.raises(RuntimeError, match="gave up"):
        tc.transcribe_single_chunk({"index": 0}, ["a"], "m", 1)
    assert clock[0] == 1000


def test_server_errors_still_stop_after_three_attempts(monkeypatch, clock):
    calls = answers(monkeypatch, [error(500) for _ in range(5)])
    with pytest.raises(RuntimeError, match="after 3 attempts"):
        tc.transcribe_single_chunk({"index": 0}, ["a"], "m", 1)
    assert len(calls) == 3


def test_a_refused_key_is_skipped(monkeypatch, clock):
    calls = answers(monkeypatch, [error(401), "ok"])
    assert tc.transcribe_single_chunk({"index": 0}, ["a", "b"], "m", 1) == "ok"
    assert calls == ["a", "b"]


def test_fails_at_once_when_every_key_is_refused(monkeypatch, clock):
    answers(monkeypatch, [error(401), error(401)])
    with pytest.raises(RuntimeError, match="refused every key"):
        tc.transcribe_single_chunk({"index": 0}, ["a", "b"], "m", 1)
