"""QC results that come from an error aren't kept, --no-cache replaces saved ones, captions are checked in a
folder with an apostrophe in its name, and a wrong project or Short ID isn't a pass."""

from __future__ import annotations

import sys

import pytest

from qc import checks as C
from qc import cli, suite
from qc.checks import FAIL, PASS, SKIP
from tests.conftest import ffmpeg


def test_an_error_is_a_failure_that_is_measured_again(tmp_path):
    f = tmp_path / "f"
    f.write_text("x")
    cache = suite.Cache(tmp_path)

    def busy():
        raise RuntimeError("the computer was busy")

    assert cache.run("k", [f], lambda: C._guard("k", (), busy))[0].status == FAIL
    assert cache.run("k", [f], lambda: C.Result("k", PASS, ""))[0].status == PASS


def test_no_cache_replaces_the_saved_result(tmp_path):
    f = tmp_path / "f"
    f.write_text("x")

    def run(fresh, status):
        cache = suite.Cache(tmp_path, fresh=fresh)
        got = cache.run("k", [f], lambda: C.Result("k", status, ""))[0].status
        cache.save()
        return got

    assert run(False, FAIL) == FAIL
    assert run(True, PASS) == PASS
    assert run(False, FAIL) == PASS


@pytest.mark.parametrize("ass_text", ["[Script Info]\nPlayResX: 1080\nPlayResY: 1920\n", None])
def test_captions_in_a_folder_with_an_apostrophe(tmp_path, ass_text):
    folder = tmp_path / "it's here"
    folder.mkdir()
    video, ass = folder / "short.mp4", folder / "captions.ass"
    ffmpeg("-f", "lavfi", "-i", "color=s=360x640:d=1", "-pix_fmt", "yuv420p", str(video))
    if ass_text:
        ass.write_text(ass_text)
    else:
        ass.mkdir()   # ffmpeg can't read it: a failure, not "no captions"
        ass = ass.parent / "missing.ass"
        ass.write_bytes(b"")
    result = C.face_and_captions("s", video, ass, [(0.0, 1.0, "face")])[0]
    assert result.status == (PASS if ass_text else FAIL), result.detail


@pytest.mark.parametrize("args", [["nope"], [".", "--only", "zz"]])
def test_a_wrong_project_or_clip_id_is_an_error(tmp_path, monkeypatch, args):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["qc", *args])
    with pytest.raises(SystemExit) as exit_:
        cli.main()
    assert exit_.value.code not in (0, None) and "No such" in str(exit_.value.code)
