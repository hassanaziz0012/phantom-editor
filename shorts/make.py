#!/usr/bin/env python3
"""
Cut vertical Shorts out of a finished long-form project.

    phantom shorts make [<project>] [--count N] [--replan] [--only 1,3] [--face-x F] [--dry-run]

1. An LLM reads the project's sentences (from trimmed-1word.srt) and picks clips. Each clip is
   a body (a run of sentences, in order) plus an optional hook sentence moved to the front.
   The plan is cached in <project>/shorts/plan.json; --replan asks the LLM again.
2. Each clip is cut at word boundaries and composed at 1080x1920:
   - talking-head parts: a 9:16 crop of final-face.mp4 around the face
   - B-roll parts (timed from broll/scene-list.txt): B-roll on top (broll/renders/packed.mp4,
     or final.mp4 with its face bubble covered), and the face crop on the bottom half
   The face position is detected per layout piece (OpenCV Haar cascade, median over frames).
3. Shorts captions (the `shorts` preset from auto_caption) are burned in.

Writes <project>/shorts/NN/short.mp4 and meta.json.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image

import metadata.utils as utils
from shared.srt import parse_srt
from shared.timecodes import format_srt_timestamp
from video_editing.auto_caption import PRESETS, convert_srt_to_ass

W, H = 1080, 1920
SRC_W, SRC_H = 1920, 1080
FPS = 30
MIN_LEN, MAX_LEN = 15.0, 60.0
# Where the face bubble sits in final.mp4's B-roll frames (1920x1080), with some margin.
PIP_BOX = (1480, 640, 440, 440)  # x, y, w, h
# Gaps around each cut, clamped so a cut never reaches into the neighbouring word.
LEAD_IN, TAIL_OUT = 0.06, 0.15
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

def ask_for_plan(project: Path, sentences: list[Sentence], count: int, profile: str | None) -> dict:
    meta_path = project / "metadata.json"
    title = project.name
    if meta_path.is_file():
        title = json.loads(meta_path.read_text()).get("title") or title
    summary_path = project / "summary.md"
    summary = ""
    if (project / "outline.md").is_file():
        summary = (project / "outline.md").read_text()[:4000]
    elif summary_path.is_file():
        summary = summary_path.read_text()
    listing = "\n".join(f"[{s.id}] {s.start:.1f}-{s.end:.1f} {s.text}" for s in sentences)
    prompt = utils.load_prompt(
        "pick_shorts_clips.md", title=title, summary=summary or "(none)", sentences=listing, count=count
    )
    print(f"🤖 Asking Claude to pick {count} clips from {len(sentences)} sentences...")
    raw = utils.ask_browserllm(prompt, model="sonnet-5.5", effort="high", output_json=True, profile=profile)
    parsed = utils.parse_json_response(raw)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("clips"), list):
        raise ValueError(f"Unexpected LLM response:\n{raw}")
    return parsed


def _range(value, n: int) -> tuple[int, int] | None:
    if not value:
        return None
    a, b = int(value[0]), int(value[-1])
    a, b = max(0, min(a, b)), min(n - 1, max(a, b))
    return (a, b)


def build_segments(clip: dict, sentences: list[Sentence], all_words: list[Word]) -> list[Segment]:
    """Turns a clip's hook/body sentence ranges into cut segments, hook first."""
    n = len(sentences)
    body = _range(clip.get("body"), n)
    if body is None:
        raise ValueError("clip has no body")
    hook = _range(clip.get("hook"), n)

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
        prev_end = all_words[first - 1].end if first > 0 else 0.0
        next_start = all_words[last + 1].start if last + 1 < len(all_words) else words[-1].end + TAIL_OUT
        start = max(words[0].start - LEAD_IN, (prev_end + words[0].start) / 2, 0.0)
        end = min(words[-1].end + TAIL_OUT, (words[-1].end + next_start) / 2)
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


class BrollSource:
    """Where the stacked layout's top half comes from.

    Prefers broll/renders/packed.mp4 (the B-roll alone, no face bubble), mapped from final.mp4
    time through broll/research/render-plan.json. Falls back to final.mp4 with the face bubble
    painted over.
    """

    def __init__(self, project: Path):
        self.final = project / "final.mp4"
        self.packed = project / "broll" / "renders" / "packed.mp4"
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


_CASCADE = None


def detect_face_x(video: Path, a: float, z: float, fallback: float = 0.5) -> float:
    """Horizontal centre (0-1) of the face in video between a and z.

    Samples frames evenly (every 0.5s, 3-20 frames), finds the largest frontal face in each with
    OpenCV's Haar cascade and returns the median centre. Same input, same answer.
    """
    global _CASCADE
    import cv2
    import numpy as np

    if _CASCADE is None:
        _CASCADE = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    dw, dh = 640, 360
    dur = max(z - a, 0.1)
    n = int(min(max(dur / 0.5, 3), 20))
    fps = n / dur
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-ss", f"{a:.3f}", "-t", f"{dur:.3f}", "-i", str(video),
         "-vf", f"fps={fps:.5f},scale={dw}:{dh},format=gray", "-f", "rawvideo", "-"],
        capture_output=True, check=True,
    ).stdout
    frames = np.frombuffer(raw, np.uint8)[: len(raw) // (dw * dh) * dw * dh].reshape(-1, dh, dw)
    centres = []
    for f in frames:
        faces = _CASCADE.detectMultiScale(f, scaleFactor=1.1, minNeighbors=6, minSize=(dh // 6, dh // 6))
        if len(faces):
            x, y, w, h = max(faces, key=lambda r: r[2] * r[3])
            centres.append((x + w / 2) / dw)
    return float(np.median(centres)) if centres else fallback


# ---------------------------------------------------------------- rendering

def write_captions(segments: list[Segment], path: Path) -> None:
    preset = PRESETS["shorts"]
    entries = []
    offset = 0.0
    for seg in segments:
        group: list[Word] = []

        def flush():
            if group:
                entries.append((offset + group[0].start - seg.start, offset + group[-1].end - seg.start,
                                " ".join(w.text for w in group)))
                group.clear()

        for i, w in enumerate(seg.words):
            if group and (len(group) >= preset.max_words or w.start - group[-1].end > 0.35):
                flush()
            group.append(w)
            if re.search(r"[.?!,;:]$", w.text):
                flush()
        flush()
        offset += seg.duration
    # Hold each caption until the next one starts (no flicker in short gaps).
    lines = []
    for i, (s, e, text) in enumerate(entries):
        if i + 1 < len(entries) and entries[i + 1][0] - e < 0.5:
            e = entries[i + 1][0]
        lines.append(f"{i + 1}\n{format_srt_timestamp(max(s, 0))} --> {format_srt_timestamp(e)}\n{text}\n")
    path.write_text("\n".join(lines), encoding="utf-8")


def render_clip(project: Path, segments: list[Segment], scenes, out: Path, face_x: float | None, bg: str,
                broll: BrollSource) -> list[dict]:
    """Renders the Short. Returns the layout pieces it used, for meta.json."""
    final, face = project / "final.mp4", project / "final-face.mp4"
    layout: list[dict] = []
    last_x = 0.5
    preset = PRESETS["shorts"]
    with tempfile.TemporaryDirectory(prefix="shorts_") as tmp:
        tmpd = Path(tmp)
        srt, ass = tmpd / "c.srt", tmpd / "c.ass"
        write_captions(segments, srt)
        convert_srt_to_ass(
            str(srt), str(ass), W, H, preset.font_size, preset.bottom_margin,
            uppercase=preset.uppercase, width=preset.width, font_name=preset.font_name, animated=preset.animated,
        )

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

        px, py, pw, ph = PIP_BOX
        for si, seg in enumerate(segments):
            for pi, (a, z, is_broll) in enumerate(split_by_layout(seg, scenes)):
                dur = z - a
                fx = face_x if face_x is not None else detect_face_x(face, a, z, fallback=last_x)
                last_x = fx
                layout.append({"start": round(a, 3), "end": round(z, 3),
                               "layout": "stacked" if is_broll else "face", "face_x": round(fx, 3)})
                f_in = add_input(face, a, dur)
                tag = f"s{si}p{pi}"
                if is_broll:
                    src, src_t, mask = broll.locate(a, z)
                    b_in = add_input(src, src_t, dur)
                    pre = f"drawbox=x={px}:y={py}:w={pw}:h={ph}:color={bg}:t=fill," if mask else ""
                    filters.append(
                        f"[{b_in}:v]{pre}scale={W}:-2,pad={W}:{H // 2}:(ow-iw)/2:(oh-ih)/2:color={bg},setsar=1[{tag}t]"
                    )
                    filters.append(f"[{f_in}:v]{face_crop(round(SRC_H * W / (H // 2)), fx)},scale={W}:{H // 2},setsar=1[{tag}b]")
                    filters.append(f"[{tag}t][{tag}b]vstack,fps={FPS},setpts=PTS-STARTPTS[{tag}]")
                else:
                    filters.append(
                        f"[{f_in}:v]{face_crop(round(SRC_H * W / H), fx)},scale={W}:{H}:flags=lanczos,"
                        f"setsar=1,fps={FPS},setpts=PTS-STARTPTS[{tag}]"
                    )
                vlabels.append(f"[{tag}]")
            a_in = add_input(final, seg.start, seg.duration)
            fade_out = max(seg.duration - AUDIO_FADE, 0)
            filters.append(
                f"[{a_in}:a]aresample=48000,asetpts=PTS-STARTPTS,afade=t=in:d={AUDIO_FADE},"
                f"afade=t=out:st={fade_out:.3f}:d={AUDIO_FADE}[a{si}]"
            )
            alabels.append(f"[a{si}]")

        filters.append(f"{''.join(vlabels)}concat=n={len(vlabels)}:v=1:a=0[vc]")
        filters.append(f"{''.join(alabels)}concat=n={len(alabels)}:v=0:a=1[aout]")
        filters.append("[vc]subtitles=c.ass[vout]")

        cmd = [
            "ffmpeg", "-v", "error", "-y", *inputs,
            "-filter_complex", ";".join(filters),
            "-map", "[vout]", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            str(out.resolve()),
        ]
        subprocess.run(cmd, check=True, cwd=tmpd)
    return layout


# ---------------------------------------------------------------- main

def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True,
    )
    return float(out.stdout.strip())


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40] or "clip"


def main() -> None:
    p = argparse.ArgumentParser(description="Cut vertical Shorts from a finished project.")
    p.add_argument("project", nargs="?", default=".", help="Project folder (default: current directory)")
    p.add_argument("--count", type=int, default=5, help="How many clips to ask for (default 5)")
    p.add_argument("--replan", action="store_true", help="Ask the LLM again instead of reusing shorts/plan.json")
    p.add_argument("--only", help="Render only these clip numbers, e.g. 1,3")
    p.add_argument("--face-x", type=float, default=None,
                   help="Force the horizontal centre of your face, 0-1 (default: detected per layout piece)")
    p.add_argument("--dry-run", action="store_true", help="Print the plan without rendering")
    p.add_argument("--profile", help="BrowserLLM profile")
    args = p.parse_args()

    project = Path(args.project).expanduser().resolve()
    for name in ("final.mp4", "final-face.mp4"):
        if not (project / name).is_file():
            sys.exit(f"❌ {project / name} not found.")
    if not shutil.which("ffmpeg"):
        sys.exit("❌ ffmpeg not found.")

    words = load_words(project)
    sentences = split_sentences(words)
    shorts_dir = project / "shorts"
    shorts_dir.mkdir(exist_ok=True)
    plan_path = shorts_dir / "plan.json"

    if plan_path.is_file() and not args.replan:
        plan = json.loads(plan_path.read_text())
        print(f"📄 Reusing {plan_path} (pass --replan to pick clips again)")
    else:
        plan = ask_for_plan(project, sentences, args.count, args.profile)
        plan_path.write_text(json.dumps(plan, indent=2, ensure_ascii=False))

    final = project / "final.mp4"
    scenes = load_broll_scenes(project, probe_duration(final))
    bg = sample_broll_background(final, scenes)
    broll = BrollSource(project)
    video_id = None
    meta_path = project / "metadata.json"
    if meta_path.is_file():
        video_id = json.loads(meta_path.read_text()).get("videoId")

    only = {int(x) for x in args.only.split(",")} if args.only else None
    for n, clip in enumerate(plan["clips"], start=1):
        if only and n not in only:
            continue
        try:
            segments = build_segments(clip, sentences, words)
        except (ValueError, IndexError) as e:
            print(f"⚠️  Clip {n}: skipped ({e})")
            continue
        length = sum(s.duration for s in segments)
        hook = _range(clip.get("hook"), len(sentences))
        hook_text = " ".join(sentences[i].text for i in range(hook[0], hook[1] + 1)) if hook else None
        print(f"\n🎬 {n:02d}. {clip.get('title')}  ({length:.1f}s, {len(segments)} segment(s))")
        if hook_text:
            print(f"   hook: {hook_text}")
        for s in segments:
            print(f"   {s.start:7.2f}-{s.end:7.2f}  {' '.join(w.text for w in s.words)[:90]}")
        if not MIN_LEN <= length <= MAX_LEN:
            print(f"   ⚠️  {length:.1f}s is outside {MIN_LEN:.0f}-{MAX_LEN:.0f}s")
        if args.dry_run:
            continue

        clip_dir = shorts_dir / f"{n:02d}-{slugify(clip.get('title', 'clip'))}"
        for old in shorts_dir.glob(f"{n:02d}-*"):
            if old != clip_dir and old.is_dir():
                shutil.rmtree(old)
        clip_dir.mkdir(exist_ok=True)
        layout = render_clip(project, segments, scenes, clip_dir / "short.mp4", args.face_x, bg, broll)
        meta = {
            "title": clip.get("title"),
            "description": clip.get("description"),
            "hashtags": clip.get("hashtags", []),
            "reason": clip.get("reason"),
            "hook": hook_text,
            "duration": round(length, 2),
            "segments": [[round(s.start, 3), round(s.end, 3)] for s in segments],
            "transcript": " ".join(w.text for s in segments for w in s.words),
            "layout": layout,
            "source_project": project.name,
            "source_video_id": video_id,
            "status": "pending_review",
        }
        (clip_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
        print(f"   ✅ {clip_dir / 'short.mp4'}")


if __name__ == "__main__":
    main()
