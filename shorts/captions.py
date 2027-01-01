"""Burned-in captions for vertical Shorts (1080x1920).

Writes an ASS file where every word is placed by hand:
- one short line at a time (up to `max_words`, never wider than MAX_LINE_W), words never split:
  a word too long for the line shrinks the line instead;
- the word being spoken is highlighted (colour, a little pop, and a pill behind it for `pill`);
- the line's height is chosen per layout piece so it stays off the face:
  stacked -> on the seam between B-roll and face (pushed up if the face reaches the seam),
  face    -> under the chin if there's room above the Shorts UI, else above the brows,
  broll   -> lower third (full-screen B-roll, no face).

Fonts ship in shorts/fonts (OFL); pass FONTS_DIR to ffmpeg's subtitles filter as `fontsdir`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

from shorts.face import FaceBox

W, H = 1080, 1920
FONTS_DIR = Path(__file__).parent / "fonts"

MAX_LINE_W = 900   # px; keeps clear of the Shorts action buttons on the right
SAFE_TOP = 250     # Shorts top bar
SAFE_BOTTOM = 1500  # title / channel / description overlay starts around here
GAP = 36           # min space between a caption and the face
MIN_SCALE = 0.55   # smallest a line may shrink to (long words, tight zones)
PAUSE_BREAK = 0.35  # a silence this long starts a new line
HOLD = 0.5         # a line stays up through gaps shorter than this


@dataclass
class Style:
    name: str
    font_file: str
    font_name: str
    size: int                 # ASS \fs at full scale
    uppercase: bool
    text: str                 # colours as RRGGBB
    active: str
    outline: str = "000000"
    outline_w: float = 8
    shadow: float = 0         # soft drop shadow offset (0 = none)
    pill: str | None = None   # colour of a rounded box behind the active word
    pop: int = 112            # active word scale %, at the peak of its pop
    max_words: int = 3
    word_gap: float = 0.32    # space between words, in em


STYLES = {
    # Bold white caps, thick black outline, soft shadow, active word in yellow.
    "punch": Style("punch", "Montserrat-Black.ttf", "Montserrat Black", 112, True,
                   text="FFFFFF", active="FFD60A", outline_w=9, shadow=7),
    # Mixed case, white with a thin outline; the active word sits on a violet pill.
    "pill": Style("pill", "Poppins-Black.ttf", "Poppins Black", 118, False,
                  text="FFFFFF", active="FFFFFF", outline_w=6, shadow=6, pill="7C3AED", pop=106),
    # Tall condensed caps, hard shadow, active word in green. Two words at a time.
    "anton": Style("anton", "Anton-Regular.ttf", "Anton", 150, True,
                   text="FFFFFF", active="4ADE80", outline_w=7, shadow=8, max_words=2),
}
DEFAULT_STYLE = "pill"


@dataclass
class CaptionWord:
    start: float  # output time, seconds
    end: float
    text: str


@dataclass
class Piece:
    """A stretch of the output with one layout."""
    start: float  # output time, seconds
    end: float
    layout: str   # "face" | "stacked" | "broll"
    face: FaceBox | None = None


# ---------------------------------------------------------------- font metrics

@dataclass
class _Metrics:
    em_per_fs: float   # libass sizes text so fs == winAscent + winDescent
    ascent: float      # winAscent / (winAscent + winDescent)
    cap: float         # cap height, in em


@lru_cache(maxsize=None)
def _metrics(font_file: str) -> _Metrics:
    from fontTools.ttLib import TTFont

    t = TTFont(FONTS_DIR / font_file)
    os2, upm = t["OS/2"], t["head"].unitsPerEm
    total = os2.usWinAscent + os2.usWinDescent
    cap = getattr(os2, "sCapHeight", 0) or 0.7 * upm
    return _Metrics(upm / total, os2.usWinAscent / total, cap / upm)


@lru_cache(maxsize=None)
def _pil_font(font_file: str, px: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS_DIR / font_file), px)


def _word_width(style: Style, text: str, fs: float) -> float:
    m = _metrics(style.font_file)
    em = fs * m.em_per_fs
    # Measure at a fixed size and scale; PIL rounds sizes to whole pixels.
    return _pil_font(style.font_file, 200).getlength(text) * em / 200


def _line_width(style: Style, words: list[str], fs: float) -> float:
    em = fs * _metrics(style.font_file).em_per_fs
    return sum(_word_width(style, w, fs) for w in words) + style.word_gap * em * (len(words) - 1)


# ---------------------------------------------------------------- text and grouping

def display_text(text: str, style: Style) -> str:
    text = re.sub(r"[.,;:]+$", "", text.strip())  # keep ? and !
    return text.upper() if style.uppercase else text


def _piece_at(pieces: list[Piece], t: float) -> int:
    for i, p in enumerate(pieces):
        if t < p.end:
            return i
    return len(pieces) - 1


def group_words(words: list[CaptionWord], pieces: list[Piece], style: Style) -> list[list[CaptionWord]]:
    """Splits words into caption lines: max_words, one line wide, broken at punctuation, pauses
    and layout switches."""
    groups: list[list[CaptionWord]] = []
    cur: list[CaptionWord] = []
    for w in words:
        if cur:
            texts = [display_text(x.text, style) for x in cur + [w]]
            if (len(cur) >= style.max_words
                    or w.start - cur[-1].end > PAUSE_BREAK
                    or _piece_at(pieces, w.start) != _piece_at(pieces, cur[0].start)
                    or _line_width(style, texts, style.size) > MAX_LINE_W):
                groups.append(cur)
                cur = []
        cur.append(w)
        if re.search(r"[.?!,;:]$", w.text):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    return groups


# ---------------------------------------------------------------- placement

def face_span(piece: Piece) -> tuple[float, float] | None:
    """(top, bottom) of the face in output pixels (hairline to chin), or None."""
    f = piece.face
    if f is None or piece.layout == "broll":
        return None
    top = f.top                          # Haar box top: about the hairline
    bottom = f.bottom + 0.06 * f.height  # Haar box bottom is about the chin
    if piece.layout == "stacked":       # face crop fills the bottom half
        return H / 2 + top * H / 2, H / 2 + bottom * H / 2
    return top * H, bottom * H          # face crop fills the frame


def place(piece: Piece, line_h: float) -> tuple[float, float]:
    """(centre y, scale) for a line of height line_h in this piece."""
    span = face_span(piece)
    if piece.layout == "broll":
        return 0.70 * H, 1.0
    if piece.layout == "stacked":
        y = H / 2
        if span and y + line_h / 2 > span[0] - GAP:
            y = span[0] - GAP - line_h / 2
        return max(y, SAFE_TOP + line_h / 2), 1.0
    # face
    if span is None:
        return SAFE_BOTTOM - line_h / 2, 1.0
    below = (span[1] + GAP, SAFE_BOTTOM)
    above = (SAFE_TOP, span[0] - GAP)
    for lo, hi in (below, above):
        if hi - lo >= line_h:
            return (lo + line_h / 2 if (lo, hi) == below else hi - line_h / 2), 1.0
    # Neither fits at full size: shrink into the roomier zone, as close to the face as allowed.
    zone = max(below, above, key=lambda z: z[1] - z[0])
    scale = min(max((zone[1] - zone[0]) / line_h, MIN_SCALE), 1.0)
    hs = line_h * scale
    return (zone[0] + hs / 2 if zone == below else zone[1] - hs / 2), scale


# ---------------------------------------------------------------- ASS output
# The ASS colour and timestamp helpers live here: shared/ has no ASS equivalent.

def _ass_colour(rgb: str, alpha: int = 0) -> str:
    r, g, b = rgb[0:2], rgb[2:4], rgb[4:6]
    return f"&H{alpha:02X}{b}{g}{r}&".upper()


def _ts(t: float) -> str:
    t = max(t, 0)
    cs = int(round(t * 100))
    h, cs = divmod(cs, 360000)
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _rounded_rect(w: float, h: float, r: float) -> str:
    k = r * 0.448  # bezier handle for a quarter circle
    return (f"m {r:.0f} 0 l {w - r:.0f} 0 b {w - k:.0f} 0 {w:.0f} {k:.0f} {w:.0f} {r:.0f} "
            f"l {w:.0f} {h - r:.0f} b {w:.0f} {h - k:.0f} {w - k:.0f} {h:.0f} {w - r:.0f} {h:.0f} "
            f"l {r:.0f} {h:.0f} b {k:.0f} {h:.0f} 0 {h - k:.0f} 0 {h - r:.0f} "
            f"l 0 {r:.0f} b 0 {k:.0f} {k:.0f} 0 {r:.0f} 0")


def _header(style: Style) -> str:
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: W,{style.font_name},{style.size},{_ass_colour(style.text)},{_ass_colour(style.text)},{_ass_colour(style.outline)},{_ass_colour('000000', 0x60)},0,0,0,0,100,100,0,0,1,{style.outline_w},0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


@dataclass
class _LineLayout:
    fs: float
    em: float
    cap_px: float
    cy: float      # centre of the capitals
    pos_y: float   # \\pos y that puts them there
    xs: list[float]
    widths: list[float]
    bord: float


def _layout_line(style: Style, texts: list[str], piece: Piece) -> _LineLayout:
    m = _metrics(style.font_file)
    # Size: shrink a line that is too wide (a long word), then shrink further if the zone is tight.
    fs = float(style.size)
    width = _line_width(style, texts, fs)
    if width > MAX_LINE_W:
        fs *= max(MAX_LINE_W / width, MIN_SCALE)
    line_h = fs * m.em_per_fs * m.cap + 2 * style.outline_w + 40
    cy, scale = place(piece, line_h)
    fs *= scale
    em = fs * m.em_per_fs
    cap_px = em * m.cap
    # \\an5 centres the font's line box; shift so the capitals are centred on cy.
    pos_y = cy + fs / 2 - fs * m.ascent + cap_px / 2
    widths = [_word_width(style, t, fs) for t in texts]
    total = sum(widths) + style.word_gap * em * (len(texts) - 1)
    xs, x = [], W / 2 - total / 2
    for wd in widths:
        xs.append(x + wd / 2)
        x += wd + style.word_gap * em
    return _LineLayout(fs, em, cap_px, cy, pos_y, xs, widths, style.outline_w * fs / style.size)


def _split_by_pieces(t0: float, t1: float, pieces: list[Piece]) -> list[tuple[float, float, int]]:
    """(start, end, piece index) parts of t0..t1. The last piece runs on forever."""
    out = []
    for i, p in enumerate(pieces):
        end = p.end if i + 1 < len(pieces) else float("inf")
        a, b = max(t0, p.start if i else float("-inf")), min(t1, end)
        if b - a > 1e-3:
            out.append((a, b, i))
    return out


def build_ass(words: list[CaptionWord], pieces: list[Piece], path: Path, style_name: str = DEFAULT_STYLE,
              cuts: list[float] = ()) -> None:
    """Writes the captions. ``cuts`` are the output times where the Short jumps in source time: a line
    held through a gap never crosses one (the old words would hang over the next take)."""
    style = STYLES[style_name]
    groups = group_words(words, pieces, style)
    events: list[str] = []

    def emit(layer: int, a: float, b: float, text: str) -> None:
        events.append(f"Dialogue: {layer},{_ts(a)},{_ts(b)},W,,0,0,0,,{text}")

    for gi, group in enumerate(groups):
        texts = [display_text(w.text, style) for w in group]
        g_start = group[0].start
        g_end = group[-1].end
        if gi + 1 < len(groups) and groups[gi + 1][0].start - g_end < HOLD:
            g_end = groups[gi + 1][0].start
        g_end = min([g_end] + [c for c in cuts if c > g_start])
        layouts: dict[int, _LineLayout] = {}

        for k, w in enumerate(group):
            t0 = g_start if k == 0 else w.start
            t1 = group[k + 1].start if k + 1 < len(group) else g_end
            # A line held over a layout switch moves to where the new layout wants it.
            for a, b, pi in _split_by_pieces(t0, t1, pieces):
                if b - a < 0.01:
                    continue
                L = layouts.get(pi) or layouts.setdefault(pi, _layout_line(style, texts, pieces[pi]))
                starts_word = a == t0  # animate only where the word (or line) actually begins
                fade = "\\fad(70,0)" if starts_word and k == 0 else ""
                for j, text in enumerate(texts):
                    is_active = j == k
                    base = f"\\an5\\pos({L.xs[j]:.1f},{L.pos_y:.1f})\\fs{L.fs:.1f}{fade}"
                    pop = ""
                    if is_active and starts_word:
                        p = style.pop
                        pop = f"\\t(0,70,\\fscx{p}\\fscy{p})\\t(70,170,\\fscx100\\fscy100)"
                    if style.shadow:
                        # soft shadow: a blurred, offset copy of the outline underneath
                        sh = style.shadow * L.fs / style.size
                        emit(0, a, b, f"{{\\an5\\pos({L.xs[j]:.1f},{L.pos_y + sh:.1f})\\fs{L.fs:.1f}{fade}"
                                      f"\\bord{L.bord + 3:.1f}\\1a&HFF&\\3c&H000000&\\3a&H70&\\blur8}}{text}")
                    if is_active and style.pill:
                        pw, ph = L.widths[j] + 0.5 * L.em, L.cap_px + 0.55 * L.em
                        emit(1, a, b, f"{{\\an5\\pos({L.xs[j]:.1f},{L.cy:.1f})\\bord0\\shad0{fade}"
                                      f"\\1c{_ass_colour(style.pill)}{pop}\\p1}}"
                                      f"{_rounded_rect(pw, ph, min(ph * 0.3, 26))}")
                    tags = base + f"\\bord{L.bord:.1f}"
                    if is_active:
                        tags += f"\\1c{_ass_colour(style.active)}{pop}"
                        if style.pill:
                            tags += f"\\3c{_ass_colour(style.pill)}"
                    emit(2, a, b, f"{{{tags}}}{text}")

    path.write_text(_header(style) + "\n".join(events) + "\n", encoding="utf-8")


def subtitles_filter(ass_name: str) -> str:
    """ffmpeg filter that burns the ASS file in with the bundled fonts."""
    return f"subtitles={ass_name}:fontsdir='{FONTS_DIR}'"
