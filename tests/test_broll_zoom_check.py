"""layout.py's checks of what the viewer sees while the camera is zoomed in: a drawn text cut by the frame edge or
hidden behind the face square (reviewers kept finding these by eye, and some shipped)."""

from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parent.parent / "broll_kit"


@pytest.fixture(scope="module")
def layout():
    old = os.getcwd()
    os.chdir(KIT)
    sys.path.insert(0, str(KIT / "scripts"))
    try:
        yield importlib.import_module("plumbing.layout")
    finally:
        os.chdir(old)
        sys.path.remove(str(KIT / "scripts"))


def text(box, sid="tt", **kw):
    return dict({"kind": "text", "id": sid, "txt": "3 strategies", "box": box, "lines": [box], "shown": 1.0}, **kw)


def zoomed(item, n=3, scale=1.2):
    return [(1 + 0.25 * i, {"cam": [scale, 0, 0], "items": [item]}) for i in range(n)]


def codes(layout, samples, **kw):
    return {k[0] for k in layout.analyse_zoom(samples, kw.pop("face", True), **kw)}


def test_text_cut_by_the_edge(layout):
    assert codes(layout, zoomed(text([424, -40, 1072, 60]))) == {"zoom_cut"}
    assert codes(layout, zoomed(text([1549, 300, 2003, 360]))) == {"zoom_cut"}


def test_text_in_view_is_fine(layout):
    assert codes(layout, zoomed(text([424, 100, 1072, 200]))) == set()


def test_text_that_left_the_view_is_fine(layout):
    assert codes(layout, zoomed(text([-700, 100, -100, 200]))) == set()


def test_behind_the_face_square(layout):
    x, y, w, h = layout.PIP
    hidden = zoomed(text([x + 20, y + 40, x + 300, y + 100]))
    assert codes(layout, hidden) == {"zoom_under_face"}
    assert codes(layout, hidden, face=False) == set()
    beside = zoomed(text([x - 400, y + 40, x - 5, y + 100]))
    assert codes(layout, beside) == set()


def test_what_may_be_cut(layout):
    cut = [424, -40, 1072, 60]
    assert codes(layout, zoomed(text(cut, shown=0.22))) == set()       # dimmed by k.focus
    assert codes(layout, zoomed(text(cut, under=True))) == set()       # the page behind a lifted card
    assert codes(layout, zoomed(text(cut, sid="sh-url"))) == set()     # a browser frame's address bar
    waist = {"kind": "character", "id": "me", "box": [800, 800, 1000, 1200], "shown": 1.0}
    assert codes(layout, zoomed(waist)) == set()
    assert codes(layout, zoomed(dict(waist, box=[-60, 300, 200, 700]))) == {"zoom_cut"}


def test_a_passing_moment_is_not_a_hold_but_the_last_one_counts(layout):
    cut = text([424, -40, 1072, 60])
    assert codes(layout, zoomed(cut, n=1) + [(1.25, None), (1.5, None)]) == set()
    assert codes(layout, [(1.0, None)] + zoomed(cut, n=1)) == {"zoom_cut"}


def test_character_on_a_text(layout):
    word = text([600, 130, 880, 230], sid="lc", size=96)
    bot = {"kind": "character", "id": "rb", "box": [560, 90, 860, 420], "shown": 1.0}
    away = dict(bot, box=[150, 90, 450, 420])
    run = lambda b: {k[0] for k in layout.analyse([(t, [word, b]) for t in (1.0, 1.5, 2.0)], 5.0)}
    assert "cast_on_text" in run(bot)
    assert "cast_on_text" not in run(away)
