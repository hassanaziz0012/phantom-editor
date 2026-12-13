"""Light / dark theme for the B-roll, picked per project by research/theme.txt ('light' or 'dark', default dark).

Dark has been the default since 2026-12-13; builds from before then carry research/theme.txt = light
(setup.sh writes it for an older build that has scenes.py but no theme.txt).

Scenes are always written in the light palette (INK, RED_BG, '#fff', ...). With the dark theme, every colour
the kit emits (svg fills/strokes, inline css, k.css, k.js colour values) is remapped the way Excalidraw's own
dark mode does it: invert(93%) hue-rotate(180deg). White paper becomes #121212, ink becomes light grey, colours
keep their hue. Screenshots, videos and brand logos are not touched.
"""
import os, re

ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))   # broll/
FILE = os.path.join(ROOT, 'research', 'theme.txt')


def name():
    t = open(FILE).read().strip().lower() if os.path.exists(FILE) else 'dark'
    if t not in ('light', 'dark'):
        raise SystemExit("%s: theme must be 'light' or 'dark', not %r" % (FILE, t))
    return t


DARK = name() == 'dark'

# hue-rotate(180deg) colour matrix (CSS filter spec)
_HUE = ((-0.574, 1.430, 0.144), (0.426, 0.430, 0.144), (0.426, 1.430, -0.856))


def dark_hex(h):
    """'#rgb' / '#rgba' / '#rrggbb' / '#rrggbbaa' -> the colour under Excalidraw's dark-mode filter (alpha kept)."""
    s = h.lstrip('#')
    if len(s) in (3, 4):
        s = ''.join(ch * 2 for ch in s)
    rgb = [int(s[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    inv = [0.93 - 0.86 * v for v in rgb]   # invert(93%)
    out = [min(1.0, max(0.0, sum(m * v for m, v in zip(row, inv)))) for row in _HUE]
    return '#' + ''.join('%02x' % round(v * 255) for v in out) + s[6:8]


def color(h):
    """One palette colour in the current theme."""
    return dark_hex(h) if DARK else h


# A colour value: after ':' / '=' (optionally a quote) or ',' (gradients). Not after '(' or a bare quote, so
# JS selectors like tl.to('#face01') and text such as a "#bad" hashtag are left alone; not HTML entities (&#123;).
_VAL = re.compile(r'''((?:[:=]\s?['"]?|,\s?))#([0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3,4})(?![0-9a-zA-Z_-])''')


def recolor(s):
    """Every colour value in an html / css / js string, in the current theme (unchanged when light)."""
    if not DARK or not s:
        return s
    return _VAL.sub(lambda m: m.group(1) + dark_hex(m.group(2)), s)
