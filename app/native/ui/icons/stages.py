#!/usr/bin/env python3
"""Draws the stage names on their side (stage-1.svg to stage-11.svg) for the empty columns of the Videos board: the app's
renderer can't turn text. Run it again when a name in src/ui/videos.rs changes:
    uv run --no-project --with fonttools app/native/ui/icons/stages.py"""

import re
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont

HERE = Path(__file__).resolve().parent
SIZE, WIDTH, LENGTH = 14, 20, 140   # of the text, and of every picture: the longest name fits


def main():
    font = TTFont(HERE / "../../fonts/650.ttf")
    glyphs, cmap, scale = font.getGlyphSet(), font.getBestCmap(), SIZE / font["head"].unitsPerEm
    line = (WIDTH - SIZE * 0.711) / 2   # capitals in the middle
    stages = re.search(r"const STAGES.*?;\n", (HERE / "../../src/ui/videos.rs").read_text())[0]
    for number, name in re.findall(r'\((\d+), "([^"]+)", "', stages):
        pen, at = SVGPathPen(glyphs, lambda v: f"{v:.2f}".rstrip("0").rstrip(".")), 0
        for letter in name:
            glyph = glyphs[cmap[ord(letter)]]
            glyph.draw(TransformPen(pen, (0, scale, scale, 0, line, at)))   # a quarter turn to the right
            at += glyph.width * scale
        assert at <= LENGTH, name
        (HERE / f"stage-{number}.svg").write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{WIDTH}" height="{LENGTH}" viewBox="0 0 {WIDTH} {LENGTH}"><title>{name}</title><path fill="#fff" d="{pen.getCommands()}"/></svg>\n')


if __name__ == "__main__":
    main()
