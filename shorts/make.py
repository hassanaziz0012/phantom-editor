#!/usr/bin/env python3
"""
Cut vertical Shorts out of a finished long-form project.

    phantom shorts make [<project>] [--count N] [--replan] [--only 1,b45_48h46] [--selected] [--face-x F]
                        [--no-short-broll] [--cut-only] [--force] [--no-sheet] [--plan-only]

1. Two LLM passes over the project's sentences (from trimmed-1word.srt). Pass 1 finds every
   candidate clip (no fixed count; --count is only a hint). Pass 2 tightens, scores (hook,
   standalone, payoff, pull, overall), dedupes and ranks them as keep / maybe / drop. Each clip
   is a body (a run of sentences, in order) plus an optional hook sentence moved to the front.
   The ranked plan is cached in <project>/shorts/plan.json (the old one is kept as plan.prev.json);
   --replan asks again. Clip numbers are ranks; every clip also has a stable ID (shorts/plan.py).
   Without --only / --selected, the clips ranked keep are rendered; --plan-only prints the ranking
   and every clip without rendering. Every clip is synced to the 'Short Videos' sheet tab
   (shorts/sheet.py); --selected renders the rows marked Selected there. A Short that is already on
   YouTube is skipped unless --force; its upload record in meta.json is kept either way.
2. Each clip is cut at word boundaries, each cut snapped to the real pause in final.mp4's audio
   (the transcript's word times can run into the next word), and composed at 1080x1920:
   - talking-head parts: a 9:16 crop of final-face.mp4 (or final.mp4 without B-roll) around the face
   - B-roll parts, from one of two sources:
     * per-Short B-roll (built by the shorts-broll skill, .claude/skills/shorts-broll): if
       <clip>/broll/renders/broll.mp4 and the plan it was rendered from exist (render-plan.rendered.json
       beside it, else broll/research/render-plan.json) and the plan was
       built for this clip's segments, the layout pieces come from the plan's beats (short time):
       "face" = face crop, "stacked" = broll.mp4 (top 1080x960) over the face crop,
       "broll" = full-screen broll.mp4. broll/renders/fx.m4a (SFX + BGM) is mixed under the voice.
       A plan built for other segments is stale: it is ignored with a warning.
       --no-short-broll forces the long-form source below.
     * long-form B-roll (timed from broll/scene-list.txt): B-roll on top
       (broll/renders/packed.mp4, or final.mp4 with its face bubble covered), face crop below.
   The face is detected per layout piece (OpenCV Haar cascade, see shorts/face.py); not for
   full-screen "broll" pieces.
3. Captions are burned in (shorts/captions.py): one short line at a time with the spoken word
   highlighted, placed per layout piece so they stay off the face.

Writes <project>/shorts/<id>-<slug>/short.mp4 and meta.json, then updates the sheet (Status, Short path).
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from PIL import Image

import metadata.utils as utils
from shorts import plan as plans
from shorts import qc
from shared.audio_filters import MONO_TO_STEREO, TRUE_PEAK_LIMITER
from shared.hwenc import VAAPI_UPLOAD, run_ffmpeg_hw, vaapi_input_args, vaapi_ok, vaapi_video_args
from shared.jsonio import write_json_atomic
from shared.media import probe_duration
from shared.paths import YT_PROJECTS_DIR
from shared.srt import parse_srt
from shorts.captions import DEFAULT_STYLE, STYLES, CaptionWord, Piece, build_ass, subtitles_filter
from shorts.face import detect_face

# h264_vaapi QP of the final Short; matched by VMAF to the x264 medium CRF 18 it replaced.
VAAPI_QP = 18

VERBOSE = False


def vprint(*a, **k) -> None:
    """Detail lines, shown with -v/--verbose only (the default output is kept short for LLM callers)."""
    if VERBOSE:
        print(*a, **k)


W, H = 1080, 1920
SRC_W, SRC_H = 1920, 1080
FPS = 30
MIN_LEN, MAX_LEN = 15.0, 60.0
# Where the face bubble sits in final.mp4's B-roll frames (1920x1080), with some margin.
PIP_BOX = (1480, 640, 440, 440)  # x, y, w, h
# Gaps around each cut, clamped so a cut never reaches into the neighbouring word.
LEAD_IN, TAIL_OUT = 0.06, 0.15
# The transcript's word times are off by up to a few hundred ms (a word's end often runs into the next
# word), so each cut is snapped to the real pause in final.mp4's audio, looked for this far either side.
SNAP_REACH = 0.4
# final-face.mp4 has a jump cut wherever the long-form edit trimmed a pause, i.e. right where Shorts cut too.
# A Short cut a few frames off one plays a sliver of the other take: a flash of a different face. A jump
# this close inside a segment's edge is where its picture starts or stops; the frames in between are held.
JUMP_REACH = 0.3
MIN_PIECE = 0.5  # layout switches shorter than this are merged into the previous piece
# final.mp4 slides between face and B-roll over the B-roll scene's edge; skip this much of it.
TRANSITION = 0.45
AUDIO_FADE = 0.012


@dataclass
class Word:
    start: float
    end: float
    text: str


@dataclass
class Sentence:
    id: int
    words: list[Word]

    @property
    def start(self) -> float:
        return self.words[0].start

    @property
    def end(self) -> float:
        return self.words[-1].end

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)


@dataclass
class Segment:
    """A contiguous stretch of source time that plays in the Short."""
    start: float
    end: float
    words: list[Word] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return self.end - self.start


# ---------------------------------------------------------------- transcript

def load_words(project: Path) -> list[Word]:
    srt = project / "trimmed-1word.srt"
    if not srt.is_file():
        raise FileNotFoundError(f"{srt} not found. Run the main pipeline first.")
    return [Word(s, e, t.strip()) for s, e, t in parse_srt(srt) if t.strip()]


def split_sentences(words: list[Word]) -> list[Sentence]:
    sentences: list[Sentence] = []
    current: list[Word] = []
    for i, w in enumerate(words):
        current.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        ends = re.search(r"[.?!][\"')\]]*$", w.text) is not None
        long_pause = nxt is not None and nxt.start - w.end > 1.2
        if ends or long_pause or nxt is None:
            sentences.append(Sentence(len(sentences), current))
            current = []
    return sentences


# ---------------------------------------------------------------- planning

def _context(project: Path) -> tuple[str, str]:
    meta_path = project / "metadata.json"
    title = project.name
    if meta_path.is_file():
        title = json.loads(meta_path.read_text()).get("title") or title
    summary = ""
    if (project / "outline.md").is_file():
        summary = (project / "outline.md").read_text()[:4000]
    elif (project / "summary.md").is_file():
        summary = (project / "summary.md").read_text()
    return title, summary


def _ask_json(prompt: str, key: str, profile: str | None) -> list:
    raw = utils.ask_browserllm(prompt, model="sonnet-5.5", effort="high", output_json=True, profile=profile)
    parsed = utils.parse_json_response(raw)
    if not isinstance(parsed, dict) or not isinstance(parsed.get(key), list):
        raise ValueError(f"Unexpected LLM response (no {key!r} list):\n{raw}")
    return parsed[key]


def clip_text(clip: dict, sentences: list[Sentence], words: list[Word]) -> tuple[float, str]:
    """(spoken length, text as it plays) for a clip's hook/body ranges. Raises ValueError if they're unusable."""
    try:
        segments = build_segments(clip, sentences, words)
    except IndexError as e:
        raise ValueError(str(e)) from e
    length = sum(s.duration for s in segments)
    parts = [" ".join(w.text for w in s.words) for s in segments]
    if clip.get("hook") and len(parts) > 1:
        return length, "HOOK: " + parts[0] + "\n      BODY: " + " … ".join(parts[1:])
    return length, "BODY: " + " … ".join(parts)


VERDICT_ORDER = {"keep": 0, "maybe": 1, "drop": 2}


def ask_for_plan(project: Path, sentences: list[Sentence], words: list[Word], count: int | None,
                 profile: str | None) -> dict:
    """Two passes: find every candidate (no fixed count), then score, tighten, dedupe and rank them."""
    title, summary = _context(project)
    listing = "\n".join(f"[{s.id}] {s.start:.1f}-{s.end:.1f} {s.text}" for s in sentences)
    hint = f" The creator asked for about {count}; go over or under if the video calls for it." if count else ""
    prompt = utils.load_prompt("pick_shorts_clips.md", title=title, summary=summary or "(none)", sentences=listing,
                               minutes=f"{sentences[-1].end / 60:.0f}", count_hint=hint)
    vprint(f"🤖 Pass 1: finding candidate clips in {len(sentences)} sentences...")
    found = _ask_json(prompt, "candidates", profile)

    candidates, blocks = [], []
    for c in found:
        try:
            length, text = clip_text(c, sentences, words)
        except ValueError as e:
            print(f"   ⚠️  candidate dropped, bad ranges ({e}): {c}")
            continue
        candidates.append(c)
        n = len(candidates)
        blocks.append(f"[{n}] {length:.1f}s  hook {c.get('hook')}  body {c.get('body')}  idea: {c.get('idea', '')}\n"
                      f"      {text}")
    if not candidates:
        raise ValueError("pass 1 returned no usable candidates")
    vprint(f"   {len(candidates)} candidates")

    prompt = utils.load_prompt("rank_shorts_clips.md", title=title, sentences=listing, candidates="\n\n".join(blocks))
    vprint(f"🤖 Pass 2: scoring and ranking {len(candidates)} candidates...")
    judged = _ask_json(prompt, "clips", profile)

    clips = []
    for j in judged:
        try:
            cand = candidates[int(j.get("candidate")) - 1]
        except (TypeError, ValueError, IndexError):
            continue
        clip = {**j, "idea": cand.get("idea"), "found": {"hook": cand.get("hook"), "body": cand.get("body")}}
        try:
            clip["duration"] = round(clip_text(clip, sentences, words)[0], 1)
        except ValueError:   # the judge's tightened ranges don't work: keep pass 1's
            clip["hook"], clip["body"] = cand.get("hook"), cand.get("body")
            clip["duration"] = round(clip_text(clip, sentences, words)[0], 1)
        if not MIN_LEN <= clip["duration"] <= MAX_LEN and clip.get("verdict") == "keep":
            clip["verdict"] = "maybe"
            clip["reason"] = f"{clip.get('reason', '')} ({clip['duration']:.0f}s is outside {MIN_LEN:.0f}-{MAX_LEN:.0f}s)"
        clips.append(clip)
    clips.sort(key=lambda c: (VERDICT_ORDER.get(c.get("verdict"), 1), -float(c.get("score") or 0)))
    return {
        "clips": [c for c in clips if c.get("verdict") != "drop"],
        "dropped": [c for c in clips if c.get("verdict") == "drop"],
        "candidates": candidates,
    }


def print_ranking(plan: dict) -> None:
    clips = plan["clips"]
    if not any("score" in c for c in clips):
        return
    extra = f"  {'hook':>4} {'alone':>5} {'pay':>3} {'pull':>4}" if VERBOSE else ""
    print(f"{'#':>3}  {'id':<14} {'verdict':<7} {'score':>5} {'len':>5}{extra}  title")
    for n, c in enumerate(clips, start=1):
        sc = c.get("scores") or {}
        extra = (f"  {sc.get('hook', '?'):>4} {sc.get('standalone', '?'):>5} {sc.get('payoff', '?'):>3} {sc.get('pull', '?'):>4}"
                 if VERBOSE else "")
        print(f"{n:>3}  {c.get('id', ''):<14} {c.get('verdict', '?'):<7} {c.get('score', '?'):>5} {c.get('duration', 0):>4.0f}s"
              f"{extra}  {c.get('title', '')}")
    if plan.get("dropped"):
        print(f"     + {len(plan['dropped'])} dropped (see plan.json \"dropped\")")


class Loudness:
    """10 ms RMS frames of a video's audio, to find the real pause between two words."""
    STEP = 0.01
    EXTEND = 1.0   # how far a pause found near a cut is followed outward

    def __init__(self, path: Path):
        import numpy as np
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000",
                              "-f", "s16le", "-"], capture_output=True, check=True).stdout
        x = np.frombuffer(raw, np.int16).astype(np.float32)
        n = len(x) // 160
        self.rms = np.sqrt((x[:n * 160].reshape(n, 160) ** 2).mean(1)) if n else np.zeros(1)
        # Silence: a little above the room's noise floor, and well under speech.
        self.quiet = max(2 * np.percentile(self.rms, 5), 0.05 * np.percentile(self.rms, 90))

    def pause(self, lo: float, hi: float) -> tuple[float, float] | None:
        """(start, end) of the longest silence in [lo, hi]; the quietest instant if none. None if the window is empty."""
        import numpy as np
        i, j = max(int(round(lo / self.STEP)), 0), min(int(round(hi / self.STEP)), len(self.rms))
        if j - i < 1:
            return None
        quiet = self.rms[i:j] < self.quiet
        best, run_start = None, None
        for k, q in enumerate(list(quiet) + [False]):
            if q and run_start is None:
                run_start = k
            elif not q and run_start is not None:
                if best is None or k - run_start > best[1] - best[0]:
                    best = (run_start, k)
                run_start = None
        if best is None or best[1] - best[0] < 2:
            smooth = np.convolve(self.rms[i:j], np.ones(3) / 3, mode="same")
            k = int(smooth.argmin())
            t = (i + k + 0.5) * self.STEP
            return (t, t)
        # The transcript can stretch a word over the pause next to it, so the pause may run past the
        # window: follow it to the real speech on both sides (a cut left inside it plays dead air).
        a, z = i + best[0], i + best[1]
        reach = int(self.EXTEND / self.STEP)
        floor_a, ceil_z = max(a - reach, 0), min(z + reach, len(self.rms))
        while a > floor_a and self.rms[a - 1] < self.quiet:
            a -= 1
        while z < ceil_z and self.rms[z] < self.quiet:
            z += 1
        return (a * self.STEP, z * self.STEP)


class AnalysisCache:
    """Memo of find_jumps / detect_face answers in <clip_dir>/.analysis-cache.json.

    A recompose of the same Short (after B-roll edits) re-asks the same questions about the same stretches of
    final-face.mp4, each one an ffmpeg decode. Keyed by (abs path, size, mtime_ns, a, z, function version), so a
    changed video or changed function misses. Inactive (no file) until render_clip sets it for a clip.
    """
    VERSION = {"find_jumps": 1, "detect_face": 1}   # bump when the function's output could change
    FILE = ".analysis-cache.json"

    def __init__(self, clip_dir: Path):
        self.path = clip_dir / self.FILE
        try:
            self.data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.data = {}
        self.dirty = False

    def key(self, fn: str, video: Path, a: float, z: float) -> str:
        st = video.resolve().stat()
        return json.dumps([str(video.resolve()), st.st_size, st.st_mtime_ns, f"{a:.4f}", f"{z:.4f}", fn,
                           self.VERSION[fn]])

    def get(self, fn: str, video: Path, a: float, z: float, compute):
        k = self.key(fn, video, a, z)
        if k not in self.data:
            self.data[k] = compute()
            self.dirty = True
        return self.data[k]

    def save(self) -> None:
        if self.dirty:
            self.path.write_text(json.dumps(self.data))
            self.dirty = False


_CACHE: AnalysisCache | None = None


def find_jumps(video: Path, lo: float, hi: float) -> list[float]:
    """Memoised per clip (see AnalysisCache); the decode itself is _find_jumps."""
    if _CACHE is None:
        return _find_jumps(video, lo, hi)
    return _CACHE.get("find_jumps", video, lo, hi, lambda: _find_jumps(video, lo, hi))


def cached_detect_face(video: Path, a: float, z: float, fallback_x: float = 0.5):
    """detect_face, memoised per clip. The fallback x only applies when no face is found, so it stays out of the key."""
    from shorts.face import FaceBox
    if _CACHE is None:
        return detect_face(video, a, z, fallback_x=fallback_x)
    d = _CACHE.get("detect_face", video, a, z,
                   lambda: (lambda b: dict(cx=b.cx, top=b.top, bottom=b.bottom, height=b.height, found=b.found))(
                       detect_face(video, a, z, fallback_x=0.5)))
    if not d["found"]:
        return FaceBox(fallback_x, d["top"], d["bottom"], d["height"], found=False)
    return FaceBox(**d)


def _find_jumps(video: Path, lo: float, hi: float) -> list[float]:
    """Times of the frames in video, between lo and hi, that follow a hard cut (a jump cut in the long-form edit).

    A hard cut is a frame that differs from the one before it far more than the talking-head motion around it.
    Times are exact: on the video's frame grid (constant FPS, starting at 0).
    """
    import numpy as np
    w, h, pad = 160, 90, 0.5   # pad: context on both sides, for the typical motion
    k0 = max(int((lo - pad) * FPS), 0)   # first frame decoded
    n = int((hi + pad) * FPS) - k0 + 1
    raw = run_ffmpeg_hw(["-v", "error", "-ss", f"{(k0 - 0.5) / FPS if k0 else 0:.4f}", "-i", str(video),
                          "-frames:v", str(n), "-vf", f"scale={w}:{h},format=gray",
                          # passthrough: the seek lands half a frame before k0, and the default would
                          # duplicate frame k0 to fill that gap, putting every jump a frame late.
                          "-fps_mode", "passthrough", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    frames = np.frombuffer(raw, np.uint8)[:len(raw) // (w * h) * w * h].reshape(-1, h, w).astype(np.float32)
    if len(frames) < 3:
        return []
    diff = np.abs(np.diff(frames, axis=0)).mean((1, 2))
    limit = max(5 * float(np.median(diff)), 4.0)
    return [t for i, d in enumerate(diff) if d > limit and lo < (t := (k0 + i + 1) / FPS) < hi]


def align_to_jumps(pieces: list[tuple[float, float, str, float]], face: Path,
                   ) -> list[tuple[float, float, str, float, float, float]]:
    """Lines a segment's face edges up with the long-form jump cuts next to them.

    final-face.mp4 has a jump cut wherever the long-form edit trimmed a pause. An edge of the face a few
    frames off one plays a sliver of the other take: a flash of a different face. So:
    - a layout switch inside the segment moves onto a jump less than qc.MIN_SHOT frames away (the B-roll
      side gives or takes the frames; a jump further off leaves a face shot long enough to read as a shot,
      and moving the switch that far would show B-roll from outside its beat, e.g. a blank canvas);
    - at the segment's own edges (the audio cut, which can't move) the face starts or stops on the jump
      and the frames between are held (they sit in the pause).
    Returns (source a, source z, kind, short-time start, face from, face to) per piece.
    """
    ps = [list(p) for p in pieces]
    shows = [p[2] != "broll" for p in ps]
    min_len = 3 / FPS
    for i in range(len(ps) - 1):
        if not (shows[i] or shows[i + 1]):
            continue
        b = ps[i][1]
        reach = (qc.MIN_SHOT - 0.5) / FPS
        lo = max(b - reach if shows[i] else b - 0.5 / FPS, ps[i][0] + min_len)
        hi = min(b + reach if shows[i + 1] else b + 0.5 / FPS, ps[i + 1][1] - min_len)
        jumps = find_jumps(face, lo, hi) if hi > lo else []
        if jumps:
            j = min(jumps, key=lambda t: abs(t - b))
            ps[i][1] = ps[i + 1][0] = j
            ps[i + 1][3] += j - b
    out = []
    for i, (a, z, kind, short_a) in enumerate(ps):
        f_a, f_z = a, z
        if kind != "broll":
            if i == 0 and (jumps := find_jumps(face, a, min(a + JUMP_REACH, z - min_len))):
                f_a = jumps[0]
            if i == len(ps) - 1 and (jumps := find_jumps(face, max(z - JUMP_REACH, f_a + min_len), z)):
                f_z = jumps[-1]
        out.append((a, z, kind, short_a, f_a, f_z))
    return out


def _gap(before: Word, after: Word, loud: Loudness | None) -> tuple[float, float]:
    """The pause between two adjacent words: from the audio if given, else from the transcript."""
    a, b = sorted((before.end, after.start))
    if loud:
        found = loud.pause(max(a - SNAP_REACH, before.start + 0.05), min(b + SNAP_REACH, after.end - 0.05))
        if found:
            return found
    return (before.end, max(before.end, after.start))


RENDER_EPOCH, CAPTIONS_FILE = qc.RENDER_EPOCH, qc.CAPTIONS_FILE


def render_stamp(video: Path) -> dict:
    """What meta.json records about the render: the epoch, when, and the file it made (to spot a replaced file)."""
    st = video.stat()
    return {"epoch": RENDER_EPOCH, "at": datetime.now().isoformat(timespec="seconds"),
            "size": st.st_size, "mtime_ns": st.st_mtime_ns}


def hook_end(segments: list[Segment], sentences: list[Sentence], hook: tuple[int, int] | None) -> float | None:
    """Short time at which the hook's last word ends (segments play back to back, the hook's first)."""
    if not hook or not segments:
        return None
    last = sentences[hook[1]].words[-1]
    t = 0.0
    for seg in segments:
        if any(w is last for w in seg.words):
            return round(t + min(last.end, seg.end) - seg.start, 3)
        t += seg.duration
    return None


def build_segments(clip: dict, sentences: list[Sentence], all_words: list[Word],
                   loud: Loudness | None = None) -> list[Segment]:
    """Turns a clip's hook/body sentence ranges into cut segments, hook first.

    With ``loud`` (final.mp4's audio), each cut lands in the real pause next to its word; without it
    (planning, the sheet) the transcript's word times are used, which can put a cut inside a neighbouring word.
    """
    n = len(sentences)
    body = plans.sentence_range(clip.get("body"), n)
    if body is None:
        raise ValueError("clip has no body")
    hook = plans.sentence_range(clip.get("hook"), n)

    groups: list[list[int]] = []
    if hook:
        groups.append(list(range(hook[0], hook[1] + 1)))
    hook_ids = set(groups[0]) if groups else set()
    run: list[int] = []
    for i in range(body[0], body[1] + 1):
        if i in hook_ids:
            if run:
                groups.append(run)
            run = []
        else:
            run.append(i)
    if run:
        groups.append(run)
    # A hook that is already the body's opening line isn't moved, so merge it back.
    if hook and len(groups) > 1 and groups[1][0] == groups[0][-1] + 1:
        groups = [groups[0] + groups[1]] + groups[2:]

    word_index = {id(w): i for i, w in enumerate(all_words)}
    segments = []
    for g in groups:
        words = [w for sid in g for w in sentences[sid].words]
        first, last = word_index[id(words[0])], word_index[id(words[-1])]
        if first > 0:
            g0, g1 = _gap(all_words[first - 1], words[0], loud)
            start = max(g1 - LEAD_IN, (g0 + g1) / 2)
        else:
            start = max(words[0].start - LEAD_IN, 0.0)
        if last + 1 < len(all_words):
            g0, g1 = _gap(words[-1], all_words[last + 1], loud)
            end = min(g0 + TAIL_OUT, (g0 + g1) / 2)
        else:
            end = words[-1].end + TAIL_OUT
        segments.append(Segment(start, end, words))
    return segments


# ---------------------------------------------------------------- layout

def load_broll_scenes(project: Path, total: float) -> list[tuple[float, float, bool]]:
    """(start, end, is_broll) for the whole of final.mp4. All face when there's no B-roll.

    Runs of B-roll scenes are shrunk by TRANSITION at each end that meets a face scene: final.mp4
    slides between face and B-roll inside the B-roll scene, and the stacked layout shouldn't show
    half a slide. Those edges play as full face instead.
    """
    scene_list = project / "broll" / "scene-list.txt"
    if not scene_list.is_file():
        return [(0.0, total, False)]
    rows = []
    for line in scene_list.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 3:
            rows.append((float(parts[1]), parts[2] != "FACE"))
    runs: list[list] = []  # merged [start, end, is_broll]
    for i, (start, is_broll) in enumerate(rows):
        end = rows[i + 1][0] if i + 1 < len(rows) else total
        if runs and runs[-1][2] == is_broll:
            runs[-1][1] = end
        else:
            runs.append([start, end, is_broll])
    out: list[tuple[float, float, bool]] = []
    for i, (start, end, is_broll) in enumerate(runs):
        if not is_broll:
            out.append((start, end, False))
            continue
        a = start + (TRANSITION if i > 0 else 0)
        z = end - (TRANSITION if i + 1 < len(runs) else 0)
        if z - a < MIN_PIECE:
            out.append((start, end, False))
            continue
        if a > start:
            out.append((start, a, False))
        out.append((a, z, True))
        if z < end:
            out.append((z, end, False))
    return out


@dataclass
class ShortBroll:
    """A per-Short B-roll build: video (and optional SFX/BGM) in SHORT time plus its beats."""
    video: Path
    fx: Path | None
    beats: list[tuple[float, float, str]]  # (start, end, "face"|"stacked"|"broll"), short time
    # (short a, short z, offset in video): video holds only these spans, back to back. None = the whole Short
    # from 0 (a plan built before windows existed).
    windows: list[tuple[float, float, float]] | None = None


def load_short_broll(clip_dir: Path, segments: list[Segment]) -> ShortBroll | None:
    """The clip's own B-roll build, or None (with a warning if it's stale or unreadable)."""
    video = clip_dir / "broll" / "renders" / "broll.mp4"
    # The plan the video was rendered from: research/render-plan.json may have been rebuilt since. Renders from
    # before the copy was kept only have that one.
    plan_path = video.with_name("render-plan.rendered.json")
    if not plan_path.is_file():
        plan_path = clip_dir / "broll" / "research" / "render-plan.json"
    if not (plan_path.is_file() and video.is_file()):
        return None
    stale = "⚠️  shorts B-roll is stale (built for other segments): ignoring it; re-run the shorts-broll build"
    try:
        plan = json.loads(plan_path.read_text())
        segs = plan["segments"]
        beats = [(float(b[0]), float(b[1]), str(b[2])) for b in plan["beats"]]
        if len(segs) != len(segments) or any(
            abs(float(a) - s.start) > 0.02 or abs(float(z) - s.end) > 0.02 for (a, z), s in zip(segs, segments)
        ):
            print(f"   {stale}")
            return None
    except (KeyError, ValueError, TypeError, IndexError) as e:
        print(f"   ⚠️  shorts B-roll plan unreadable ({e}): ignoring it")
        return None
    if any(k not in ("face", "stacked", "broll") for _, _, k in beats):
        print("   ⚠️  shorts B-roll plan has an unknown beat kind: ignoring it")
        return None
    fx = clip_dir / "broll" / "renders" / "fx.m4a"
    try:
        windows = [(float(a), float(z), float(o)) for a, z, o in plan["windows"]] if "windows" in plan else None
    except (ValueError, TypeError):
        print("   ⚠️  shorts B-roll plan has unreadable windows: ignoring it")
        return None
    return ShortBroll(video, fx if fx.is_file() else None, beats, windows)


def broll_frame(short_broll: ShortBroll, k0: int) -> int:
    """Frame of short_broll.video that shows Short frame k0 (windows: the video holds only the B-roll beats)."""
    if short_broll.windows is None:
        return k0
    for ws, we, o in short_broll.windows:
        k_a = round(ws * FPS)
        if k_a <= k0 < round(we * FPS):
            return round(o * FPS) + k0 - k_a
    return k0


def split_by_beats(seg: Segment, out_t: float, beats) -> list[tuple[float, float, str, float]]:
    """(source a, source z, kind, short-time start) pieces of a segment that starts at out_t in the Short.

    Beats are in short time; a piece never crosses the segment's edges. Pieces shorter than
    MIN_PIECE are merged into the previous piece (or the next one, for the first).
    """
    out_z = out_t + seg.duration
    pieces: list[list] = []
    for s, e, kind in beats:
        a, z = max(out_t, s), min(out_z, e)
        if z - a > 1e-3:
            pieces.append([a, z, kind])
    merged: list[list] = []
    for p in pieces:
        if merged and p[1] - p[0] < MIN_PIECE:
            merged[-1][1] = p[1]
        else:
            merged.append(p)
    if len(merged) > 1 and merged[0][1] - merged[0][0] < MIN_PIECE:
        merged[1][0] = merged[0][0]
        merged.pop(0)
    return [(seg.start + a - out_t, seg.start + z - out_t, k, a) for a, z, k in merged]


class BrollSource:
    """Where the stacked layout's top half comes from.

    Prefers broll/renders/packed.mp4 (the B-roll alone, no face bubble), mapped from final.mp4
    time through the plan it was rendered from (broll/renders/packed-plan.json; an older render
    only has broll/research/render-plan.json, which later checks rewrite). Falls back to final.mp4
    with the face bubble painted over.
    """

    def __init__(self, project: Path):
        self.final = project / "final.mp4"
        self.packed = project / "broll" / "renders" / "packed.mp4"
        plan = self.packed.with_name("packed-plan.json")
        if not plan.is_file():
            plan = project / "broll" / "research" / "render-plan.json"
        self.windows: list[tuple[float, float, float]] = []
        if self.packed.is_file() and plan.is_file():
            try:
                self.windows = [tuple(w) for w in json.loads(plan.read_text())["windows"]]
            except (KeyError, ValueError, TypeError):
                self.windows = []

    def locate(self, a: float, z: float) -> tuple[Path, float, bool]:
        """(file, start time in that file, needs the face bubble masked) for final.mp4 span a..z."""
        for ws, we, offset in self.windows:
            if ws - 1e-3 <= a and z <= we + 1e-3:
                return self.packed, offset + (a - ws), False
        return self.final, a, True


def split_by_layout(seg: Segment, scenes) -> list[tuple[float, float, bool]]:
    pieces = []
    for s, e, b in scenes:
        a, z = max(seg.start, s), min(seg.end, e)
        if z - a > 1e-3:
            pieces.append([a, z, b])
    # A B-roll piece too short to read plays as face. Face pieces are never turned into B-roll:
    # the face gaps next to B-roll hide final.mp4's slide transitions.
    for p in pieces:
        if p[2] and p[1] - p[0] < MIN_PIECE:
            p[2] = False
    merged: list[list] = []
    for p in pieces:
        if merged and merged[-1][2] == p[2]:
            merged[-1][1] = p[1]
        else:
            merged.append(p)
    return [tuple(p) for p in merged]


def sample_broll_background(final: Path, scenes) -> str:
    """Colour of the B-roll canvas, read from the top-left corner of the first B-roll scene."""
    t = next(((s + e) / 2 for s, e, b in scenes if b), None)
    if t is None:
        return "white"
    with tempfile.TemporaryDirectory() as tmp:
        png = Path(tmp) / "f.png"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(final), "-frames:v", "1", str(png)],
            check=True,
        )
        r, g, b = Image.open(png).convert("RGB").getpixel((8, 8))
    return f"0x{r:02X}{g:02X}{b:02X}"


def face_crop(width: int, face_x: float) -> str:
    x = int(min(max(face_x * SRC_W - width / 2, 0), SRC_W - width))
    return f"crop={width}:{SRC_H}:{x}:0"


# ---------------------------------------------------------------- rendering

def render_clip(project: Path, segments: list[Segment], scenes, out: Path, face_x: float | None, bg: str,
                broll: BrollSource, caption_style: str = DEFAULT_STYLE,
                short_broll: ShortBroll | None = None) -> list[dict]:
    """Renders the Short. Returns the layout pieces it used, for meta.json."""
    global _CACHE
    _CACHE = AnalysisCache(out.parent)
    try:
        return _render_clip(project, segments, scenes, out, face_x, bg, broll, caption_style, short_broll)
    finally:
        _CACHE.save()
        _CACHE = None


def _render_clip(project: Path, segments: list[Segment], scenes, out: Path, face_x: float | None, bg: str,
                 broll: BrollSource, caption_style: str = DEFAULT_STYLE,
                 short_broll: ShortBroll | None = None) -> list[dict]:
    final, face = project / "final.mp4", project / "final-face.mp4"
    if not face.is_file():   # no long-form B-roll: final.mp4 is already all face
        face = final
    layout: list[dict] = []
    last_x = 0.5
    pieces: list[Piece] = []
    words: list[CaptionWord] = []
    out_t = 0.0  # where the current segment starts in the Short
    with tempfile.TemporaryDirectory(prefix="shorts_") as tmp:
        tmpd = Path(tmp)

        inputs: list[str] = []
        filters: list[str] = []
        vlabels: list[str] = []
        alabels: list[str] = []
        idx = 0

        def add_input(path: Path, start: float, dur: float) -> int:
            nonlocal idx
            inputs.extend(["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(path)])
            idx += 1
            return idx - 1

        def grid(short_a: float, dur: float) -> tuple[float, float]:
            """Seek into the per-Short B-roll (on the Short's own frame grid) so that the piece's output frame k
            is B-roll frame k. Seeking between frames lets fps pick the neighbour: a blank frame from the next beat."""
            k0 = broll_frame(short_broll, round(short_a * FPS)) if short_broll else round(short_a * FPS)
            return max((k0 - 0.5) / FPS, 0.0), dur + 1.0 / FPS

        px, py, pw, ph = PIP_BOX
        for si, seg in enumerate(segments):
            if short_broll:
                seg_pieces = split_by_beats(seg, out_t, short_broll.beats)
            else:
                seg_pieces = [(a, z, "stacked" if b else "face", out_t + a - seg.start)
                              for a, z, b in split_by_layout(seg, scenes)]
            for pi, (a, z, kind, short_a, f_a, f_z) in enumerate(align_to_jumps(seg_pieces, face)):
                dur = z - a
                tag = f"s{si}p{pi}"
                # Exactly as many frames as this piece spans on the Short's frame grid. Letting each piece
                # round on its own adds up to a frame per piece, so the picture drifts behind the voice and
                # captions (0.15 s by the end of a 9-piece Short) and every cut lands after its audio cut.
                n_frames = max(round((short_a + dur) * FPS) - round(short_a * FPS), 1)
                fit = (f"setpts=PTS-STARTPTS,fps={FPS},tpad=stop_mode=clone:stop_duration=0.5,"
                       f"trim=end_frame={n_frames},setpts=PTS-STARTPTS")
                if kind == "broll":
                    box = None
                    pieces.append(Piece(short_a, short_a + dur, kind, None))
                    layout.append({"start": round(a, 3), "end": round(z, 3), "layout": kind,
                                   "at": [round(short_a, 3), round(short_a + dur, 3)]})
                    b_in = add_input(short_broll.video, *grid(short_a, dur))
                    filters.append(f"[{b_in}:v]scale={W}:{H},setsar=1,{fit}[{tag}]")
                    vlabels.append(f"[{tag}]")
                    continue
                box = cached_detect_face(face, a, z, fallback_x=last_x)
                if face_x is not None:
                    box.cx = face_x
                fx = last_x = box.cx
                pieces.append(Piece(short_a, short_a + dur, kind, box))
                layout.append({"start": round(a, 3), "end": round(z, 3), "layout": kind,
                               "at": [round(short_a, 3), round(short_a + dur, 3)], **box.to_json()})
                if (f_a, f_z) != (a, z):
                    vprint(f"   {a:.2f}-{z:.2f}: face {f_a:.2f}-{f_z:.2f}, on the jump cut in {face.name}")
                # Half a frame early: a jump time is a frame's exact time, so this starts on that frame and
                # stops on the one before it. fit's tpad holds the last frame to the end of the piece.
                face_v = f"[{add_input(face, max(f_a - 0.5 / FPS, 0), f_z - f_a)}:v]"
                hold = f_a - a
                if hold > 0:
                    filters.append(f"{face_v}setpts=PTS-STARTPTS,tpad=start_mode=clone:start_duration={hold:.3f}[{tag}h]")
                    face_v = f"[{tag}h]"
                if kind == "stacked":
                    if short_broll:
                        b_in = add_input(short_broll.video, *grid(short_a, dur))
                        filters.append(f"[{b_in}:v]crop={W}:{H // 2}:0:0,setsar=1[{tag}t]")
                    else:
                        src, src_t, mask = broll.locate(a, z)
                        b_in = add_input(src, src_t, dur)
                        pre = f"drawbox=x={px}:y={py}:w={pw}:h={ph}:color={bg}:t=fill," if mask else ""
                        filters.append(
                            f"[{b_in}:v]{pre}scale={W}:-2,pad={W}:{H // 2}:(ow-iw)/2:(oh-ih)/2:color={bg},setsar=1[{tag}t]"
                        )
                    filters.append(f"{face_v}{face_crop(round(SRC_H * W / (H // 2)), fx)},scale={W}:{H // 2},setsar=1[{tag}b]")
                    filters.append(f"[{tag}t][{tag}b]vstack,{fit}[{tag}]")
                else:
                    filters.append(
                        f"{face_v}{face_crop(round(SRC_H * W / H), fx)},scale={W}:{H}:flags=lanczos,"
                        f"setsar=1,{fit}[{tag}]"
                    )
                vlabels.append(f"[{tag}]")
            a_in = add_input(final, seg.start, seg.duration)
            fade_out = max(seg.duration - AUDIO_FADE, 0)
            filters.append(
                f"[{a_in}:a]aresample=48000,asetpts=PTS-STARTPTS,afade=t=in:d={AUDIO_FADE},"
                f"afade=t=out:st={fade_out:.3f}:d={AUDIO_FADE}[a{si}]"
            )
            alabels.append(f"[a{si}]")
            # A word's transcript times can reach past the cut (the cut sits in the real pause): clamp them.
            for w in seg.words:
                a = min(max(w.start, seg.start), seg.end - 0.01)
                z = max(min(w.end, seg.end), a + 0.01)
                words.append(CaptionWord(out_t + a - seg.start, out_t + z - seg.start, w.text))
            out_t += seg.duration

        # On the frame grid, rounded down: the old line is gone by the new take's first frame.
        cuts = [int(c * FPS + 1e-6) / FPS for c in itertools.accumulate(s.duration for s in segments)][:-1]
        build_ass(words, pieces, tmpd / "c.ass", caption_style, cuts=cuts)
        part = out.with_name(f"{out.stem}.part{out.suffix}")

        filters.append(f"{''.join(vlabels)}concat=n={len(vlabels)}:v=1:a=0[vc]")
        if short_broll and short_broll.fx:
            filters.append(f"{''.join(alabels)}concat=n={len(alabels)}:v=0:a=1[voice]")
            fx_in = add_input(short_broll.fx, 0.0, out_t)
            filters.append(f"[{fx_in}:a]aresample=48000,asetpts=PTS-STARTPTS[fx]")
            # Voice at unity on both sides (a plain upmix is -3 dB per side) and a true-peak limiter with no
            # make-up gain or delay: shared/audio_filters.py.
            filters.append(f"[voice]{MONO_TO_STEREO}[voice2]")
            filters.append(f"[voice2][fx]amix=inputs=2:normalize=0:duration=first,{TRUE_PEAK_LIMITER}[aout]")
        else:
            filters.append(f"{''.join(alabels)}concat=n={len(alabels)}:v=0:a=1[aout]")
        # The captions are drawn on the CPU (libass) and only the finished frames go to the iGPU encoder
        # (qp matched to x264 medium CRF 18 by VMAF); x264 when the iGPU can't (PHANTOM_X264=1 forces it).
        use_vaapi = vaapi_ok()
        upload = f",{VAAPI_UPLOAD}" if use_vaapi else ""
        filters.append(f"[vc]{subtitles_filter('c.ass')}{upload}[vout]")
        video_args = (vaapi_video_args(VAAPI_QP) if use_vaapi
                      else ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p"])

        cmd = [
            "ffmpeg", "-v", "error", "-y", *(vaapi_input_args() if use_vaapi else []), *inputs,
            "-filter_complex", ";".join(filters),
            "-map", "[vout]", "-map", "[aout]",
            *video_args,
            "-c:a", "aac", "-aac_tns", "0", "-b:a", "192k", "-movflags", "+faststart",
            str(part.resolve()),
        ]
        subprocess.run(cmd, check=True, cwd=tmpd)
        # Kept beside short.mp4: the QC checks read the cue times (no caption over a cut, render-issues B7).
        shutil.copyfile(tmpd / "c.ass", out.parent / CAPTIONS_FILE)
    os.replace(part, out)   # never a half-written short.mp4 under the real name
    return layout


# ---------------------------------------------------------------- main

def sync_sheet(project: Path) -> None:
    """Best effort: a sheet problem never stops a render."""
    from shorts.sheet import print_summary, sync_project
    try:
        print_summary(project, sync_project(project), dry_run=False)
    except Exception as e:  # noqa: BLE001 - network, credentials, quota
        print(f"⚠️  Sheet not updated ({type(e).__name__}: {e}). Run `phantom shorts sync \"{project}\"` later.")


def skip_uploaded(project: Path, chosen: list[tuple[int | None, dict]], force: bool) -> list[tuple[int | None, dict]]:
    """The clips to render: without those already on YouTube (unless forced), or whose upload record is unreadable."""
    out = []
    for n, clip in chosen:
        folder = plans.find_clip_dir(project, clip)
        try:
            video_id = plans.uploaded_id(plans.load_meta(folder))
        except ValueError as e:
            print(f"⚠️  {clip['id']}: skipped, {folder / 'meta.json'} is damaged ({e}), so there is no telling "
                  "whether this Short is on YouTube. Fix or delete that file")
            continue
        if video_id and not force:
            print(f"⚠️  {clip['id']}: skipped, already uploaded to YouTube ({video_id}). --force renders it again")
            continue
        out.append((n, clip))
    return out


def save_clip_meta(clip_dir: Path, meta: dict, rendered_over: bool = False) -> None:
    """Writes a new meta.json, keeping what the old one knows about review and upload.

    Rendering over an earlier short.mp4 (``rendered_over``) leaves a `rerendered` mark: a Short approved before
    that needs approving again (the sheet sync and shorts/post.py look at it). Not once it's uploaded: the
    video on YouTube is the one that counts then.
    """
    with plans.files_lock():
        prev = plans.load_meta(clip_dir)   # read only now: a render takes minutes, and the upload may have ended
        uploaded = plans.uploaded_id(prev)
        if "youtube" in prev:
            meta["youtube"] = prev["youtube"]
        if uploaded or not meta.get("source_video_id"):
            meta["source_video_id"] = prev.get("source_video_id") or meta.get("source_video_id")
        meta["status"] = prev.get("status") or meta["status"]
        if prev.get("rerendered"):
            meta["rerendered"] = prev["rerendered"]
        if rendered_over and not uploaded:
            meta["rerendered"] = meta["render"]["mtime_ns"]
            if meta["status"] == "approved":
                meta["status"] = "pending_review"
        write_json_atomic(clip_dir / "meta.json", meta)


def make_project(project: Path, args, only: list[str] | None, titles: dict[str, str] | None = None) -> None:
    """Plans (or reuses the plan) and renders the clips named in ``only`` (ranks or IDs), else the keep ones.

    ``titles`` ({clip ID: title}, from the sheet) replace the plan's titles: a title edited in the
    sheet, or typed in for a dropped clip (the ranker writes none for those), is the one rendered.
    """
    if not (project / "final.mp4").is_file():
        sys.exit(f"❌ {project / 'final.mp4'} not found.")

    words = load_words(project)
    sentences = split_sentences(words)
    shorts_dir = project / "shorts"
    shorts_dir.mkdir(exist_ok=True)
    plan_path = plans.plan_path(project)

    plan = plans.load_plan(project)
    planned = plan is None or args.replan
    if planned:
        plan = ask_for_plan(project, sentences, words, args.count, args.profile)
    else:
        vprint(f"📄 Reusing {plan_path} (pass --replan to pick clips again)")
    with plans.files_lock():
        if not planned:
            plan = plans.load_plan(project) or plan
        elif plan_path.is_file():
            shutil.copy(plan_path, shorts_dir / "plan.prev.json")
        changed = plans.assign_ids(plan, project)
        for _, clip in plans.all_clips(plan):
            if (titles or {}).get(clip["id"]) and titles[clip["id"]] != clip.get("title"):
                clip["title"] = titles[clip["id"]]
                changed = True
        if changed or planned:
            plans.save_plan(project, plan)
    if args.plan_only or planned or not only or VERBOSE:   # --only/--selected already know what they render
        print_ranking(plan)
    if (planned or args.plan_only) and not args.no_sheet:
        sync_sheet(project)

    if only and args.selected:   # a Selected row whose clip left the plan (after --replan)
        known = {c.get("id") for _, c in plans.all_clips(plan)}
        for cid in only:
            if cid not in known:
                print(f"⚠️  {cid} is marked Selected but isn't in plan.json any more: skipped")
        only = [cid for cid in only if cid in known]
        if not only:
            return
    if only:
        try:
            chosen = plans.pick(plan, only)
        except ValueError as e:
            sys.exit(f"❌ {e}")
    elif args.plan_only:
        chosen = plans.all_clips(plan)[:len(plan["clips"])]
    else:
        chosen = [(n, c) for n, c in plans.all_clips(plan) if n and c.get("verdict", "keep") == "keep"]
        print(f"Rendering the clips ranked keep: {', '.join(str(n) for n, _ in chosen) or 'none'}"
              " (pick others with --only or --selected)")
    if not args.plan_only:
        chosen = skip_uploaded(project, chosen, args.force)
    if not chosen:
        return

    final = project / "final.mp4"
    cut_only = bool(getattr(args, "cut_only", False))
    scenes = bg = broll = loud = None
    if not args.plan_only:   # planning needs no B-roll scenes, background sample or audio decode (cuts are approximate)
        if not cut_only:   # a cut-only run renders nothing: it needs the exact cuts (loud) and no layout inputs
            scenes = load_broll_scenes(project, probe_duration(final))
            bg = sample_broll_background(final, scenes)
            broll = BrollSource(project)
        loud = Loudness(final)
    video_id = None
    meta_path = project / "metadata.json"
    if meta_path.is_file():
        video_id = json.loads(meta_path.read_text()).get("videoId")

    rendered = 0
    flashed: list[str] = []
    for n, clip in chosen:
        try:
            segments = build_segments(clip, sentences, words, loud)
        except (ValueError, IndexError) as e:
            print(f"⚠️  Clip {clip['id']}: skipped ({e})")
            continue
        length = sum(s.duration for s in segments)
        hook = plans.sentence_range(clip.get("hook"), len(sentences))
        hook_text = " ".join(sentences[i].text for i in range(hook[0], hook[1] + 1)) if hook else None
        score = f"score {clip['score']} {clip.get('verdict', '')}, " if "score" in clip else ""
        rank = f"{n:02d}" if n else "--"
        vprint(f"\n🎬 {rank} {clip['id']}  {clip.get('title')}  ({score}{length:.1f}s, {len(segments)} segment(s))")
        if hook_text:
            vprint(f"   hook: {hook_text}")
        for s in segments:
            vprint(f"   {s.start:7.2f}-{s.end:7.2f}  {' '.join(w.text for w in s.words)[:90]}")
        if not MIN_LEN <= length <= MAX_LEN:
            print(f"⚠️  {clip['id']}: {length:.1f}s is outside {MIN_LEN:.0f}-{MAX_LEN:.0f}s")
        if args.plan_only:
            continue

        clip_dir = plans.clip_dir(project, clip)
        clip_dir.mkdir(exist_ok=True)
        clip["dir"] = clip_dir.name
        short_broll = None if args.no_short_broll or cut_only else load_short_broll(clip_dir, segments)
        if short_broll:
            vprint(f"   🎞  per-Short B-roll: {short_broll.video.relative_to(project)}"
                  f"{' + fx.m4a' if short_broll.fx else ''}")
        rendered_over = (clip_dir / "short.mp4").is_file()
        # --cut-only: the cuts and meta.json only (what broll_kit/shorts/setup.py reads), no encode, no QC, no
        # face work. The B-roll flow composes the real short.mp4 afterwards (shorts-broll's finish.sh).
        layout = None if cut_only else render_clip(project, segments, scenes, clip_dir / "short.mp4", args.face_x,
                                                 bg, broll, args.captions, short_broll)
        meta = {
            "id": clip["id"],
            "title": clip.get("title"),
            "description": clip.get("description"),
            "hashtags": clip.get("hashtags", []),
            "reason": clip.get("reason"),
            "rank": n,
            "score": clip.get("score"),
            "scores": clip.get("scores"),
            "verdict": clip.get("verdict"),
            "hook": hook_text,
            "duration": round(length, 2),
            "segments": [[round(s.start, 3), round(s.end, 3)] for s in segments],
            # Per segment, the transcript start of its first and last word: which words it plays, even
            # where a word's transcript times reach past the cut (broll_kit/shorts/setup.py reads this).
            "word_starts": [[round(s.words[0].start, 3), round(s.words[-1].start, 3)] for s in segments],
            "transcript": " ".join(w.text for s in segments for w in s.words),
            # Short time where the hook's last word ends (the hook must show the face up to here).
            "hook_end": hook_end(segments, sentences, hook),
            "layout": layout,
            "broll_source": "short" if short_broll else "long",
            "caption_style": args.captions,
            "source_project": project.name,
            "source_video_id": video_id,
            "status": "pending_review",
        }
        if cut_only:
            old = clip_dir / "meta.json"
            try:   # keep what an earlier full run measured (the layout and QC of the short.mp4 still there)
                prev = json.loads(old.read_text())
                # ...but only while the cut is the same: a new cut makes them describe a different video.
                if prev.get("segments") == meta["segments"]:
                    for key in ("layout", "qc", "render"):
                        if key in prev:
                            meta[key] = prev[key]
            except (OSError, ValueError):
                pass
            if meta["layout"] is None:
                meta["layout"] = []
                meta["cut_only"] = True   # no short.mp4 yet: the next full run rewrites this meta.json
            save_clip_meta(clip_dir, meta)
            plans.save_clip_dir(project, clip["id"], clip_dir.name)
            print(f"✂️  {clip['id']}  {clip_dir}  ({length:.0f}s, cuts only: meta.json written, no short.mp4)", flush=True)
            continue
        meta["render"] = render_stamp(clip_dir / "short.mp4")
        # Independent check of the rendered file: a face shot a few frames long (shorts/qc.py).
        flashes = qc.find_flashes(clip_dir / "short.mp4", qc.layout_times(meta))
        meta["qc"] = {"flashes": flashes}
        save_clip_meta(clip_dir, meta, rendered_over)
        plans.save_clip_dir(project, clip["id"], clip_dir.name)
        rendered += 1
        if flashes:
            flashed.append(clip["id"])
            print(f"⚠️  {clip['id']}: FLASH in short.mp4 at {qc.describe(flashes)}. Check it before approving.",
                  flush=True)
        else:
            print(f"✅ {clip['id']}  {clip_dir}  ({length:.0f}s)", flush=True)
    if rendered and not args.no_sheet:
        sync_sheet(project)
    if flashed:
        print(f"⚠️  {len(flashed)} Short(s) with a flash: {', '.join(flashed)}. Re-check: phantom shorts check")


def main() -> None:
    p = argparse.ArgumentParser(description="Cut vertical Shorts from a finished project.")
    p.add_argument("project", nargs="?",
                   help="Project folder or name (default: current directory; with --selected: every project in the sheet)")
    p.add_argument("--count", type=int,
                   help="Rough number of candidates to look for (default: as many as the video supports)")
    p.add_argument("--replan", action="store_true", help="Ask the LLM again instead of reusing shorts/plan.json")
    p.add_argument("--only", help="Render only these clips, by rank or ID, e.g. 1,b45_48h46. "
                                  "Default: every clip ranked 'keep'")
    p.add_argument("--selected", action="store_true",
                   help="Render the clips marked Selected in the 'Short Videos' sheet tab that aren't rendered yet")
    p.add_argument("--face-x", type=float,
                   help="Force the horizontal centre of your face, 0-1 (default: detected per layout piece)")
    p.add_argument("--no-short-broll", action="store_true",
                   help="Ignore the per-Short B-roll (<clip>/broll) and use the long-form B-roll")
    p.add_argument("--captions", choices=sorted(STYLES), default=DEFAULT_STYLE,
                   help=f"Caption look (default {DEFAULT_STYLE})")
    p.add_argument("--cut-only", action="store_true",
                   help="Only cut: write each clip's meta.json (segments, word_starts, title...) and skip the "
                        "encode, the QC and the face work. For Shorts that get B-roll, which recompose short.mp4 "
                        "afterwards (shorts-broll). The sheet is not updated")
    p.add_argument("-f", "--force", action="store_true",
                   help="Also render Shorts that are already on YouTube (the uploaded video doesn't change)")
    p.add_argument("--no-sheet", action="store_true", help="Don't read or update the 'Short Videos' sheet tab")
    p.add_argument("--plan-only", action="store_true",
                   help="Plan and rank the clips and sync them to the sheet, without rendering")
    p.add_argument("-v", "--verbose", action="store_true",
                   help="Show every step: LLM passes, hook and segments per clip, full ranking scores, sheet changes")
    p.add_argument("--profile", help="BrowserLLM profile")
    args = p.parse_args()
    global VERBOSE
    VERBOSE = args.verbose

    if not shutil.which("ffmpeg"):
        sys.exit("❌ ffmpeg not found.")
    only = [x for x in args.only.split(",") if x.strip()] if args.only else None

    if not args.selected:
        from shorts.sheet import resolve_project
        make_project(resolve_project(args.project or "."), args, only)
        return

    if args.only or args.no_sheet:
        sys.exit("❌ --selected reads the sheet: don't combine it with --only or --no-sheet.")
    from shorts.sheet import resolve_project, selected_clips
    project = resolve_project(args.project) if args.project else None
    picked = selected_clips(project.name if project else None)
    if not picked:
        print("Nothing to render: no row is marked Selected with Status Candidate"
              f"{' for ' + project.name if project else ''}.")
        return
    for name, titles in picked.items():
        vprint(f"\n📁 {name}: {', '.join(titles)}")
        folder = project or YT_PROJECTS_DIR / name
        if not (folder / "final.mp4").is_file():
            print(f"⚠️  {folder} has no final.mp4: skipped")
            continue
        make_project(folder, args, list(titles), titles)


if __name__ == "__main__":
    main()
