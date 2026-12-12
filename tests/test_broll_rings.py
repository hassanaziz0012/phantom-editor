"""k.ring must enclose the box it is given, and layout.py's ring_cuts_text must catch a ring whose stroke runs
through text in a screenshot (render-issues D1: rings off their target / too tight, cutting headlines and
tweet text in three videos) while passing one on empty paper or across a single rule."""

from __future__ import annotations

import importlib
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from tests.conftest import ffmpeg

KIT = Path(__file__).resolve().parent.parent / "broll_kit"


@pytest.fixture(scope="module")
def kit(tmp_path_factory):
    """sketch.ring_points and plumbing.layout, imported the way a project runs them (cwd = a broll/ folder)."""
    import os
    old = os.getcwd()
    os.chdir(KIT)
    sys.path.insert(0, str(KIT / "scripts"))
    try:
        layout = importlib.import_module("plumbing.layout")
        src = (KIT / "scripts" / "sketch.py").read_text()
        ns = {"math": math}
        exec(src[src.index("def ring_points"):src.index("def png_size")], ns)   # no rough.js / node needed
        yield ns["ring_points"], layout
    finally:
        os.chdir(old)
        sys.path.remove(str(KIT / "scripts"))


def inside(poly, p):
    """Ray casting: is p inside the closed polygon?"""
    x, y, c = p[0], p[1], False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            c = not c
    return c


@pytest.mark.parametrize("box", [(100, 100, 577, 69), (50, 50, 120, 120), (0, 0, 300, 28), (10, 20, 60, 220),
                                 (0, 0, 994, 352), (0, 0, 80, 24)])
def test_ring_encloses_box(kit, box):
    ring_points, _ = kit
    pts = ring_points(*box, sw=4)
    loop = pts[:85]   # one full turn (the rest is the overshoot)
    x, y, w, h = box
    m = 4   # stroke half-width + a little rough.js jitter still clear of the box
    for cx, cy in ((x - m, y - m), (x + w + m, y - m), (x - m, y + h + m), (x + w + m, y + h + m),
                   (x + w / 2, y - m), (x + w / 2, y + h + m)):
        assert inside(loop, (cx, cy)), (box, (cx, cy))
    # and it hugs a line of text: no more than ~20 px of room above and below
    if w >= 4 * h:
        ys = [p[1] for p in loop]
        assert min(ys) > y - 22 and max(ys) < y + h + 22


def _page(tmp_path: Path) -> Path:
    """1000x400 white page: a 'paragraph' of glyph-like strokes in y 100-130 and 150-180, one rule at y 300."""
    img = np.full((400, 1000), 255, np.uint8)
    for y0 in (100, 150):
        for x in range(100, 900, 11):   # a glyph every 11 px, 3 px stems, some letters wider
            img[y0 + 6:y0 + 26, x:x + 3] = 20
            if (x // 11) % 3 == 0:
                img[y0 + 14:y0 + 17, x:x + 8] = 20
    img[300:302, 50:950] = 40
    raw = tmp_path / "page.gray"
    raw.write_bytes(img.tobytes())
    png = tmp_path / "page.png"
    ffmpeg("-f", "rawvideo", "-pix_fmt", "gray", "-s", "1000x400", "-i", str(raw), str(png))
    return png


def _ring(cx, cy, a, b, n=400):
    return [[round(cx + a * math.cos(2 * math.pi * i / n)), round(cy + b * math.sin(2 * math.pi * i / n))]
            for i in range(n + 1)]


def test_ring_on_image(kit, tmp_path):
    _, layout = kit
    png = _page(tmp_path)
    im = {"src": str(png), "map": [0, 0, 1.0], "box": [0, 0, 1000, 400]}
    # through the paragraph (an oval squeezed onto the first line, cutting both lines): fails
    assert layout.ring_on_image(_ring(500, 125, 300, 40), im)
    # off target, like the Quanta ring: centred under the text, its top edge through the second line: fails
    assert layout.ring_on_image(_ring(500, 200, 380, 40), im)
    # around the whole paragraph with room to spare: passes
    assert layout.ring_on_image(_ring(500, 140, 520, 80), im) is None
    # on empty paper, crossing only the single rule at y 300: passes
    assert layout.ring_on_image(_ring(500, 300, 200, 50), im) is None
    # the same picture placed at half size on the canvas: the mapping is honoured
    im2 = {"src": str(png), "map": [100, 50, 0.5], "box": [100, 50, 600, 250]}
    assert layout.ring_on_image(_ring(350, 50 + 62, 150, 20), im2)
    assert layout.ring_on_image(_ring(350, 50 + 70, 260, 40), im2) is None


def test_ring_nicks_one_letter(kit, tmp_path):
    """A ring whose side clips a single letter (P vs NP: the "n" of "proven") is caught; one that crosses a
    double border (two long rules close together) is not."""
    _, layout = kit
    img = np.full((300, 600), 255, np.uint8)
    img[100:124, 200:203] = 20          # an "n": two stems and the arch
    img[100:103, 200:212] = 20
    img[100:124, 210:213] = 20
    img[40:42, 0:600] = 40              # a double border far from the letter
    img[46:48, 0:600] = 40
    raw = tmp_path / "n.gray"
    raw.write_bytes(img.tobytes())
    png = tmp_path / "n.png"
    ffmpeg("-f", "rawvideo", "-pix_fmt", "gray", "-s", "600x300", "-i", str(raw), str(png))
    im = {"src": str(png), "map": [0, 0, 1.0], "box": [0, 0, 600, 300]}
    assert layout.ring_on_image([[x, 112] for x in range(150, 260, 2)], im)            # through the letter
    assert layout.ring_on_image([[300, y] for y in range(10, 90, 2)], im) is None     # across both rules


def test_underline_on_next_line(kit, tmp_path):
    """k.underline_text lines go through the same pixel check: one in the gap under a line passes, one drawn
    through the next line (an unmeasured baseline on tight leading, the planets headline) fails."""
    _, layout = kit
    im = {"src": str(_page(tmp_path)), "map": [0, 0, 1.0], "box": [0, 0, 1000, 400]}
    gap = [[x, 138] for x in range(100, 900, 2)]
    through = [[x, 160] for x in range(100, 900, 2)]
    assert layout.ring_on_image(gap, im) is None
    assert layout.ring_on_image(through, im)


def test_ring_cuts_text_is_hard(kit):
    _, layout = kit
    from plumbing.layout_codes import HARD
    assert "ring_cuts_text" in HARD
    # a page text crossed by a ring's stroke is reported as ring_cuts_text, not line_on_text
    text = {"kind": "text", "id": "t", "box": [100, 100, 400, 140], "lines": [[100, 100, 400, 140]], "shown": 1,
            "size": 40, "txt": "hello"}
    ring = {"kind": "shape", "id": "r", "box": [80, 90, 420, 200], "shape": "ring", "shown": 1,
            "pts": [[x, 120] for x in range(120, 380, 2)]}
    found = layout.analyse([(1.0, [text, ring]), (1.5, [text, ring])], 5.0, geo=([0, 0, 1920, 1080], [0, 0, 1920, 1080], []))
    assert any(code == "ring_cuts_text" for code, _ in found)
