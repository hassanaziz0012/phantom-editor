"""The app's tests refuse a build that's older than its code, so they never pass for code that wasn't built."""

import pytest

from tests import app_support


@pytest.fixture
def built(tmp_path, monkeypatch):
    """A repo with one source file and a program, as ``build(source_age, program_age)`` in seconds."""
    monkeypatch.delenv("PHANTOM_APP_BINARY", raising=False)
    monkeypatch.setattr(app_support, "REPO", tmp_path)
    monkeypatch.setattr(app_support, "BINARY", tmp_path / "phantom-app")
    app_support.stale_build.cache_clear()

    def build(source: str, source_age: float, program_age: float):
        app_support.write(tmp_path / "app/native" / source, "source", source_age)
        app_support.write(app_support.BINARY, "program", program_age)
        return app_support.stale_build()

    yield build
    app_support.stale_build.cache_clear()


@pytest.mark.parametrize("source", ["src/engine/api.rs", "ui/app.slint", "player/player.c", "Cargo.lock"])
def test_a_newer_source_is_named(built, source):
    assert f"older than app/native/{source}" in built(source, 10, 100)


def test_a_newer_build_is_used(built):
    assert built("src/main.rs", 100, 10) is None


def test_a_program_that_was_asked_for_is_taken_as_it_is(built, monkeypatch):
    monkeypatch.setenv("PHANTOM_APP_BINARY", "phantom-app")
    assert built("src/main.rs", 10, 100) is None
