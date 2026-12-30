"""A cut that falls exactly between two frames must not put a face clip one frame off its footage: the clip's place in
the packed render and its media start have to round the tie the same way."""

from __future__ import annotations

import importlib
import os
import re
import sys
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parent.parent / "broll_kit"
FPS = 30


@pytest.fixture(scope="module")
def core():
    old = os.getcwd()
    os.chdir(KIT)
    sys.path.insert(0, str(KIT / "scripts"))
    try:
        mod = importlib.import_module("plumbing.core")
        before = mod.CFG["fps"]
        mod.CFG["fps"] = FPS
        yield mod
        mod.CFG["fps"] = before
    finally:
        os.chdir(old)
        sys.path.remove(str(KIT / "scripts"))


def shown(core, x0, x1, by):
    """(film frame the clip is placed on, film frame its footage starts at)."""
    start = float(re.search(r'data-start="([\d.]+)"', core.clip_span(*core.shift_span(x0, x1, by))).group(1))
    first = -int(-start * FPS // 1)                     # first output frame at or after the clip's start
    return first - round(by * FPS), int(float(core.media_start(x0)) * FPS)


def test_the_cut_that_stuttered(core):
    """Cut at 229.45 s, film window 173.2 s placed at 145.5667 s: the clip started a frame after its footage."""
    placed, footage = shown(core, 229.45 - 0.7, 230.1333333, 145.5666667 - 173.2)
    assert placed == footage


def test_every_half_frame_tie(core):
    for frame in range(300, 9000, 7):
        for by in (0, -173.2, 145.5666667 - 173.2, 8.6 - 10.9333333, -(frame // 2) / FPS):
            if frame + round(by * FPS) < 1:
                continue
            placed, footage = shown(core, (frame + 0.5) / FPS, (frame + 42) / FPS, by)
            assert placed == footage, (frame, by)
