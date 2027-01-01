"""Put a third-party clip (a quote from someone else's video, a trailer, a demo) into a project's final.mp4.

    phantom edit insert-clip <project> <clip> --at 1:21            near this time
    phantom edit insert-clip <project> <clip> --at "entire video"  right after this phrase
        [--style framed|full] [--theme dark|light] [--from S] [--to S] [--dry-run]

The film is cut in the pause closest to the wanted place. The clip plays there with its own sound, at the film's
loudness: framed (on a dotted Excalidraw canvas with a hand-drawn border) or full screen. Only the few frames between
the cut and the keyframes around it are encoded again; the rest of the picture is copied.

Everything that follows the film's clock moves with it: trimmed.srt, trimmed-1word.srt, the chapters in metadata.json
and processed-audio.wav (the pipeline transcribes that one again on a metadata run). The untouched film is kept as
final-before-clip.mp4, and clips.json lists what was inserted. Run it again for another clip; times then mean the film
with the first clip in it.

Insert clips before the B-roll is made: every B-roll scene is timed to the film. With a delivered B-roll cut
(final-face.mp4) the command refuses.
"""

import argparse
import json
import math
import random
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

import numpy as np

from shared.hwenc import BT709_TAGS, VAAPI_UPLOAD, vaapi_input_args, vaapi_ok, vaapi_video_args
from shared.jsonio import read_json, write_json_atomic
from shared.srt import parse_srt
from shared.timecodes import format_srt_timestamp, format_timestamp, parse_timestamp

QP = 22                 # the pipeline's own (projects/pipeline/steps/raw.py): the new frames look like the ones beside them
FRAMED = (1536, 864)    # the clip's box on the 1920x1080 canvas, before fitting its own aspect ratio
RATE = 48000
SEARCH = 1.5            # s around the wanted time in which the cut may land
CLIPS = "clips.json"
THEMES = {"dark": ("#121212", "#2b2b2b", "#e3e3e3", "#8a8a8a"), "light": ("#ffffff", "#e4e4e4", "#1e1e1e", "#868e96")}


class ClipError(Exception):
    pass


def run(cmd: list[str]) -> str:
    r = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, errors="replace")
    if r.returncode:
        raise ClipError(f"{cmd[0]} failed:\n{r.stderr.strip()[-1500:]}")
    return r.stdout


def ffmpeg(*args) -> None:
    run(["ffmpeg", "-nostdin", "-y", "-v", "error", *args])


# ---------------------------------------------------------------- probing
def probe(path: Path) -> dict:
    """The streams of a media file: {'video': {...}, 'audio': {...} or None, 'duration', 'tags'}."""
    d = json.loads(run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", path]))
    kinds = {}
    for s in d["streams"]:
        if not s.get("disposition", {}).get("attached_pic"):
            kinds.setdefault(s["codec_type"], s)
    return {"video": kinds.get("video"), "audio": kinds.get("audio"), "duration": float(d["format"]["duration"]),
            "tags": d["format"].get("tags", {})}


def keyframes(path: Path) -> tuple[int, list[int], int]:
    """(number of frames, the keyframes a stream copy may be cut at, how many frames B-frames delay the decoder).
    A keyframe counts when every frame stored before it is also shown before it (a closed GOP)."""
    rows = [r.split(",") for r in run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts,flags", "-of", "csv=p=0",
                                       path]).split()]
    pts = [int(r[0]) for r in rows]
    rank = {t: i for i, t in enumerate(sorted(pts))}    # place in display order
    keys, highest = [], -1
    for n, (t, r) in enumerate(zip(pts, rows)):
        if r[1].startswith("K") and rank[t] == n and highest == n - 1:
            keys.append(n)
        highest = max(highest, rank[t])
    return len(rows), keys, max((n - rank[t] for n, t in enumerate(pts)), default=0)


def loudness(path: Path, start: float = 0.0, dur: float | None = None) -> float:
    """Integrated loudness in LUFS (-70 for silence)."""
    span = ["-ss", f"{start:.3f}"] + (["-t", f"{dur:.3f}"] if dur else [])
    r = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", *span, "-i", str(path), "-vn", "-af", "ebur128", "-f", "null", "-"],
                       capture_output=True, text=True, errors="replace")
    found = re.findall(r"I:\s+(-?[\d.]+|-inf) LUFS", r.stderr)
    return max(-70.0, float(found[-1])) if found and found[-1] != "-inf" else -70.0


# ---------------------------------------------------------------- where to cut
def words_of(project: Path) -> list[tuple[float, float, str]]:
    srt = project / "trimmed-1word.srt"
    if not srt.exists():
        raise ClipError("a phrase needs trimmed-1word.srt in the project; use a time instead")
    return parse_srt(srt)


def norm(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower().replace("'", "").replace("’", ""))


def phrase_end(words: list[tuple[float, float, str]], phrase: str) -> float:
    """When the phrase has just been said. It must occur exactly once."""
    flat = [(tok, end) for _, end, text in words for tok in norm(text)]
    want = norm(phrase)
    hits = [flat[i + len(want) - 1][1] for i in range(len(flat) - len(want) + 1)
            if want and [t for t, _ in flat[i:i + len(want)]] == want]
    if not hits:
        raise ClipError(f"'{phrase}' is not in the captions")
    if len(hits) > 1:
        raise ClipError(f"'{phrase}' is said {len(hits)} times ({', '.join(format_timestamp(h, 1) for h in hits)}): use a longer phrase or a time")
    return hits[0]


def quiet_cut(samples: np.ndarray, rate: int, offset: float, want: float, fps: Fraction) -> tuple[float, float]:
    """(cut time on a frame, how long the pause around it is) from mono samples that start at ``offset`` s: the middle of
    the pause closest to ``want``. A pause = 20 ms blocks well below the speech around them."""
    n = rate // 50
    blocks = samples[: len(samples) // n * n].reshape(-1, n).astype(np.float64)
    level = 10 * np.log10(np.mean(blocks ** 2, axis=1) + 1e-10)
    limit = np.percentile(level, 90) - 22    # breaths and room noise in a pause sit about 25 dB under the voice
    runs, start = [], None
    for i, quiet in enumerate([*(level < limit), False]):
        if quiet and start is None:
            start = i
        elif not quiet and start is not None:
            runs.append((start * 0.02 + offset, i * 0.02 + offset))
            start = None
    runs = [r for r in runs if r[1] - r[0] >= 0.1]
    if not runs:
        raise ClipError(f"no pause within {SEARCH:g} s of {format_timestamp(want, 1)}: nobody stops talking there, pick another place")
    # a longer pause may be a little further away
    a, b = min(runs, key=lambda r: max(r[0] - want, want - r[1], 0) - min(r[1] - r[0], 0.6) * 0.5)
    aim = min(max(want, a + 0.05), b - 0.05) if b - a > 0.4 else (a + b) / 2
    return float(round(aim * fps) / fps), b - a


def find_cut(project: Path, film: Path, at: str, duration: float, fps: Fraction) -> tuple[float, float]:
    try:
        want = low = parse_timestamp(at)
        low -= SEARCH
    except ValueError:
        want = phrase_end(words_of(project), at)
        low = want - 0.4    # caption times run a little late, so the pause may start before the phrase "ends"
    if not 0 < want < duration:
        raise ClipError(f"{at} is outside the film ({format_timestamp(duration)})")
    low = max(0.0, low)
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{low:.3f}", "-t", f"{want + SEARCH - low:.3f}", "-i", str(film),
                          "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "-"], capture_output=True, check=True).stdout
    return quiet_cut(np.frombuffer(raw, np.float32), 16000, low, want, fps)


# ---------------------------------------------------------------- the frame around the clip
def canvas(out: Path, box: tuple[int, int, int, int], theme: str, size: tuple[int, int]) -> None:
    """Dotted paper with a hand-drawn double border around ``box`` (drawn at 2x, then shrunk)."""
    from PIL import Image, ImageDraw
    paper, dot, ink, second = THEMES[theme]
    (w0, h0), (x, y, w, h) = size, box
    im = Image.new("RGB", (w0 * 2, h0 * 2), paper)
    d = ImageDraw.Draw(im)
    for gx in range(20, w0, 40):
        for gy in range(20, h0, 40):
            d.ellipse((gx * 2 - 3, gy * 2 - 3, gx * 2 + 3, gy * 2 + 3), fill=dot)
    r = random.Random(4)
    for off, colour, width in ((14, ink, 6), (18, second, 3)):
        a, b, c, e, rad = x - off, y - off, x + w + off, y + h + off, 26

        def arc(cx, cy, s):
            return [(cx + rad * math.cos(math.radians(s + i * 9)), cy + rad * math.sin(math.radians(s + i * 9))) for i in range(11)]

        def seg(p, q, n=9):
            return [(p[0] + (q[0] - p[0]) * i / n + r.uniform(-1.6, 1.6), p[1] + (q[1] - p[1]) * i / n + r.uniform(-1.6, 1.6))
                    for i in range(1, n)]
        corners = [arc(a + rad, b + rad, 180), arc(c - rad, b + rad, 270), arc(c - rad, e - rad, 0), arc(a + rad, e - rad, 90)]
        pts = [p for i, k in enumerate(corners) for p in k + seg(k[-1], corners[(i + 1) % 4][0])]
        d.line([(u * 2, v * 2) for u, v in pts + pts[:1]], fill=colour, width=width * 2, joint="curve")
    im.resize((w0, h0), Image.LANCZOS).save(out)


# ---------------------------------------------------------------- picture and sound
def encoder(fps: Fraction, film: dict) -> tuple[list[str], str, list[str]]:
    """(args before the inputs, last video filter, encoder args). The new frames carry the film's own colour tags: a change of
    tags in the middle of a file makes some players shift the colours."""
    gop = round(fps)
    before, last, args = _encoder(gop)
    i = args.index(BT709_TAGS[0])
    tags = [x for flag, key in (("-color_range", "color_range"), ("-colorspace", "color_space"), ("-color_primaries", "color_primaries"),
                                ("-color_trc", "color_transfer")) if film.get(key) not in (None, "unknown") for x in (flag, film[key])]
    return before, last, args[:i] + tags + args[i + len(BT709_TAGS):]


def _encoder(gop: int) -> tuple[list[str], str, list[str]]:
    if vaapi_ok():
        return vaapi_input_args(), VAAPI_UPLOAD, [*vaapi_video_args(QP, gop), "-bf", "0"]
    return [], "format=yuv420p", ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-profile:v", "high", "-g", str(gop), "-bf", "0",
                                  "-pix_fmt", "yuv420p", *BT709_TAGS]


def around(cut: int, keys: list[int], total: int) -> tuple[int, int]:
    """The keyframes on both sides of the cut: the film is copied up to the first and from the second on."""
    return max(k for k in keys if k <= cut), min((k for k in keys if k >= cut), default=total)


def build_video(film: Path, clip: Path, work: Path, cut: int, total: int, keys: list[int], delay: int, frames: int, info: dict, clip_info: dict,
                span: tuple[float, float], style: str, theme: str, fps: Fraction) -> Path:
    """The film's picture with the clip at frame ``cut``, as an mp4 without sound."""
    v, cv = info["video"], clip_info["video"]
    size = (int(v["width"]), int(v["height"]))
    before, last, enc = encoder(fps, v)
    k0, k1 = around(cut, keys, total)
    # The film in up to three pieces, copied and split by frame count: seeking to a keyframe can land on the one before it.
    marks = [k for k in dict.fromkeys((k0, k1)) if 0 < k < total]
    if marks:
        ffmpeg("-i", film, "-map", "0:v:0", "-c", "copy", "-f", "segment", "-segment_frames", ",".join(map(str, marks)),
               "-segment_format", "mpegts", work / "film%d.ts")
    pieces = [work / f"film{i}.ts" for i in range(len(marks) + 1)]
    parts = []

    def part(name: str, n: int, *args) -> None:
        if n > 0:
            ffmpeg(*args, "-an", "-frames:v", n, "-f", "mpegts", work / name)
            parts.append((work / name, n))
    seek = lambda k: ["-ss", f"{max(0.0, float((k - Fraction(1, 4)) / fps)):.5f}"]
    if k0 > 0:
        parts.append((pieces[0], k0))
    part("b.ts", cut - k0, *before, *seek(k0), "-i", film, "-vf", last, *enc)
    sar = 1.0
    if cv.get("sample_aspect_ratio", "1:1") not in ("1:1", "0:1", "N/A"):
        a, b = cv["sample_aspect_ratio"].split(":")
        sar = int(a) / int(b)
    cw, ch = int(cv["width"]) * sar, int(cv["height"])
    if any(abs(int(s.get("rotation") or 0)) % 180 == 90 for s in cv.get("side_data_list", [])):
        cw, ch = ch, cw
    fit = (FRAMED[0] * size[0] // 1920, FRAMED[1] * size[1] // 1080) if style == "framed" else size
    k = min(fit[0] / cw, fit[1] / ch)
    w, h = round(cw * k / 2) * 2, round(ch * k / 2) * 2
    x, y = (size[0] - w) // 2 // 2 * 2, (size[1] - h) // 2 // 2 * 2
    if style == "framed":
        canvas(work / "bg.png", (x, y, w, h), theme, size)
        paper = ["-loop", "1", "-framerate", str(fps), "-i", work / "bg.png"]
    else:
        paper = ["-f", "lavfi", "-i", f"color=black:s={size[0]}x{size[1]}:r={fps}"]
    part("c.ts", frames, *before, *paper, "-ss", f"{span[0]:.3f}", "-t", f"{span[1] - span[0]:.3f}", "-i", clip, "-filter_complex",
         f"[1:v]fps={fps},scale={w}:{h}:flags=lanczos,setsar=1,tpad=stop_mode=clone:stop_duration=2[c];"
         f"[0:v][c]overlay={x}:{y}:shortest=1,{last}[out]", "-map", "[out]", *enc)
    part("d.ts", k1 - cut, *before, *seek(cut), "-i", film, "-vf", last, *enc)
    if k1 < total:
        parts.append((pieces[-1], total - k1))
    for path, n in parts:
        got = keyframes(path)
        if got[0] != n or got[1][:1] != [0]:    # (keyframes() also proves the frame order)
            raise ClipError(f"part {path.name} has {got[0]} frames instead of {n}" if got[0] != n else f"part {path.name} starts without a keyframe")
    lst = work / "parts.txt"
    lst.write_text("".join(f"file '{p.name}'\nduration {float(n / fps):.6f}\n" for p, n in parts))
    out = work / "video.mp4"
    tick = f"({Fraction(90000) / fps})"    # mpegts clock: every frame is put exactly on its place, in display and in decoding order
    ffmpeg("-f", "concat", "-safe", "0", "-i", lst, "-c", "copy",
           "-bsf:v", f"setts=pts=round((PTS-STARTPTS)/{tick})*{tick}:dts=(N-{delay})*{tick}",
           "-video_track_timescale", str(fps.numerator * 512), out)
    return out


def splice_audio(film: Path, clip: Path, out: Path, at: float, length: float, start: float, gain: float, has_sound: bool,
                 fmt: tuple[int, int], codec: list[str]) -> None:
    """The film's sound with ``length`` s of the clip at ``at``; tiny fades hide the cut."""
    rate, channels = fmt
    layout = "mono" if channels == 1 else "stereo"
    src = ["-ss", f"{start:.3f}", "-i", clip] if has_sound else ["-f", "lavfi", "-i", f"anullsrc=r={rate}:cl={layout}"]
    mix = f"aresample={rate},aformat=sample_fmts=fltp:channel_layouts={layout}"
    ffmpeg("-i", film, *src, "-vn", "-filter_complex",
           f"[0:a]{mix},asplit[p][q];[p]atrim=0:{at:.6f},asetpts=PTS-STARTPTS,afade=t=out:st={at - 0.02:.3f}:d=0.02[a];"
           f"[q]atrim=start={at:.6f},asetpts=PTS-STARTPTS,afade=t=in:d=0.01[b];"
           f"[1:a]{mix},volume={gain:.2f}dB,alimiter=limit=0.8:level=disabled:latency=1,afade=t=in:d=0.08,"
           f"afade=t=out:st={max(0.0, length - 0.15):.3f}:d=0.15,apad,atrim=0:{length:.6f},asetpts=PTS-STARTPTS[c];"
           f"[a][c][b]concat=n=3:v=0:a=1[out]", "-map", "[out]", *codec, out)


# ---------------------------------------------------------------- everything on the film's clock
def moved(t: float, at: float, length: float) -> float:
    return t + length if t >= at - 1e-6 else t


def shift_srt(path: Path, at: float, length: float) -> str:
    """The captions with a gap of ``length`` at ``at``. One that spans the cut is split there, its words shared out by time."""
    out = []
    for start, end, text in parse_srt(path):
        if start < at - 0.05 and end > at + 0.05:
            toks = text.split()
            n = round(len(toks) * (at - start) / (end - start))
            pieces = [(start, at, toks[:n]), (at + length, end + length, toks[n:])]
            if not toks[:n] or not toks[n:]:    # one word: it stays on the side it is mostly on
                pieces = [(start, at, toks)] if at - start >= end - at else [(at + length, end + length, toks)]
            out += [(a, b, " ".join(t)) for a, b, t in pieces]
        elif (start + end) / 2 >= at:
            out.append((max(start, at) + length, end + length, text))
        else:
            out.append((start, min(end, at), text))
    return "\n".join(f"{i}\n{format_srt_timestamp(a)} --> {format_srt_timestamp(b)}\n{t}\n" for i, (a, b, t) in enumerate(out, 1))


def holds_clips(project: Path) -> bool:
    """Whether the project's processed-audio.wav has the inserted clips in it: a fresh one from the pipeline has none."""
    wav, done = project / "processed-audio.wav", read_json(project / CLIPS, default=None) or {}
    return wav.exists() and done.get("audio_size") == wav.stat().st_size


def shift_points(project: Path, points: list[float]) -> list[float]:
    """Times of the film as it was encoded -> times now, with the inserted clips (the pipeline's metadata step). Only for the
    processed-audio.wav the clips are in."""
    if not points or not holds_clips(project):
        return points
    for c in read_json(project / CLIPS)["clips"]:
        points = [moved(t, c["at"], c["duration"]) for t in points]
    return points


def insert(project: Path, clip: Path, at: str, style: str, theme: str | None, start: float, stop: float | None, dry: bool) -> None:
    film = project / "final.mp4"
    for p in (film, clip):
        if not p.is_file():
            raise ClipError(f"no such file: {p}")
    if (project / "final-face.mp4").exists():
        raise ClipError("this project already has a B-roll cut (final-face.mp4), and its scenes are timed to the film as it is now. "
                        "Put final-face.mp4 back as final.mp4, insert the clip, then make the B-roll again.")
    info, clip_info = probe(film), probe(clip)
    if not clip_info["video"]:
        raise ClipError(f"{clip.name} has no picture")
    if not info["audio"]:
        raise ClipError("final.mp4 has no sound to cut in")
    fps = Fraction(info["video"]["avg_frame_rate"])
    if Fraction(info["video"]["r_frame_rate"]) != fps:
        fps = Fraction(info["video"]["r_frame_rate"])
    span = (start, min(stop or clip_info["duration"], clip_info["duration"]))
    frames = math.floor((span[1] - span[0]) * fps + 1e-6)
    if frames < 2:
        raise ClipError("nothing of the clip is left between --from and --to")
    length = float(frames / fps)
    t, pause = find_cut(project, film, at, info["duration"], fps)
    if not theme:
        saved = project / "broll" / "research" / "theme.txt"
        theme = saved.read_text().strip() if saved.exists() else "dark"
        theme = theme if theme in THEMES else "dark"
    wav = project / "processed-audio.wav"
    same_clock = wav.exists() and abs(probe(wav)["duration"] - info["duration"]) < 0.3   # the film's voice on the same clock
    with ThreadPoolExecutor(4) as pool:
        jobs = [pool.submit(loudness, film), pool.submit(loudness, clip, span[0], length) if clip_info["audio"] else None,
                pool.submit(loudness, wav) if same_clock else None, pool.submit(keyframes, film)]
        voice, own, level = (j.result() if j else -70.0 for j in jobs[:3])
        total, keys, delay = jobs[3].result()
    gain = 0.0 if own <= -69 else max(-30.0, min(30.0, voice - own))
    print(f"cut at {format_timestamp(t, 2)} ({pause:.2f} s pause); clip {length:.2f} s, {style}, {own:.1f} LUFS {gain:+.1f} dB -> film's {voice:.1f} LUFS")
    if dry:
        return
    cut = round(t * fps)
    work = project / ".insert-clip"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    try:
        a, sound = info["audio"], bool(clip_info["audio"])
        w = probe(wav)["audio"] if same_clock else None
        new_wav = work / "processed-audio.wav" if same_clock else None
        with ThreadPoolExecutor(3) as pool:   # picture, sound and voice track don't need each other
            jobs = [pool.submit(build_video, film, clip, work, cut, total, keys, delay, frames, info, clip_info, span, style, theme, fps),
                    pool.submit(splice_audio, film, clip, work / "audio.m4a", t, length, span[0], gain, sound,
                                (int(a["sample_rate"]), int(a["channels"])), ["-c:a", "aac", "-aac_tns", "0", "-b:a", "192k"])]
            if w:
                jobs.append(pool.submit(splice_audio, wav, clip, new_wav, t, length, span[0], 0.0 if own <= -69 else gain + level - voice, sound,
                                        (int(w["sample_rate"]), int(w["channels"])), ["-c:a", w["codec_name"]]))
            video = [job.result() for job in jobs][0]
        out = work / "final.mp4"
        ffmpeg("-i", video, "-i", work / "audio.m4a", "-i", film, "-map", "0:v:0", "-map", "1:a:0", "-map_metadata", "2", "-c", "copy",
               "-movflags", "+faststart", "-t", f"{float((total + frames) / fps):.6f}", out)
        check(out, total + frames, fps, t, length, voice, own > -69)
        k0, k1 = around(cut, keys, total)
        same_picture(film, out, fps, [k for k in keys if k < k0 or k >= k1], cut, frames)
        captions = {n: shift_srt(project / n, t, length) for n in ("trimmed.srt", "trimmed-1word.srt") if (project / n).exists()}
        meta = read_json(project / "metadata.json", default=None)
        for c in (meta or {}).get("timestamps") or []:
            c["timestamp"] = format_timestamp(moved(parse_timestamp(c["timestamp"]), math.floor(t), length))
        # everything is made and checked: now put it in place
        kept = project / "final-before-clip.mp4"
        if kept.exists():
            shutil.copystat(film, out)
        else:
            film.rename(kept)
        out.replace(film)
        if new_wav:
            new_wav.replace(wav)
        for name, text in captions.items():
            (project / name).write_text(text, encoding="utf-8")
        if meta:
            write_json_atomic(project / "metadata.json", meta)
        done = read_json(project / CLIPS, default=None) or {"clips": []}
        done["clips"].append({"file": clip.name, "at": round(t, 6), "duration": round(length, 6), "from": span[0], "style": style})
        done["audio_size"] = wav.stat().st_size if new_wav else None
        write_json_atomic(project / CLIPS, done)
        stale = [p for d, names in (("video", ("face.mp4", "pip.mp4")), ("audio", ("voice.m4a", "bgm.m4a")))
                 for p in (project / "broll" / "assets" / d / n for n in names) if p.exists()]
        for p in stale:    # copies setup.sh made of the film without the clip
            p.unlink()
        print(f"final.mp4 now has the clip at {format_timestamp(t, 1)}-{format_timestamp(t + length, 1)} (the film without it: {kept.name})")
        if stale:
            print("B-roll was set up for the old film: run setup.sh again, keep the board a face segment while the clip plays, "
                  "and check scenes after it (times moved)")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def check(out: Path, frames: int, fps: Fraction, at: float, length: float, voice: float, sound: bool) -> None:
    """Every frame there, evenly spaced, decodable around the joins, seekable, and the clip as loud as the film."""
    rows = [r.split(",") for r in run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
                                       "-of", "csv=p=0", out]).split()]
    if len(rows) != frames:
        raise ClipError(f"the new film has {len(rows)} frames, expected {frames}")
    times = sorted(float(r[0]) for r in rows)
    if any(abs(t - float(i / fps)) > 0.002 for i, t in enumerate(times)):
        raise ClipError("the new film's frames are not evenly spaced")
    keys = [float(r[0]) for r in rows if r[1].startswith("K")]
    gap = max((b - a for a, b in zip(keys, keys[1:])), default=0)
    if abs(probe(out)["duration"] - float(frames / fps)) > 0.1:
        raise ClipError("the new film's sound and picture differ in length")
    for t in (at, at + length):
        r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, t - 2):.3f}", "-t", "4", "-i", str(out), "-f", "null", "-"],
                           capture_output=True, text=True, errors="replace")
        if r.returncode or r.stderr.strip():
            raise ClipError(f"the join at {format_timestamp(t, 1)} does not decode cleanly: {r.stderr.strip()[:300]}")
    now = loudness(out, at, length) if sound and length > 1 else voice
    note = "" if abs(now - voice) < 2 else "  (more than 2 LU apart: listen to it)"
    print(f"checked: {frames} frames, evenly spaced, keyframes {gap:.2f} s apart at most, clip {now:.1f} LUFS beside the film's {voice:.1f}{note}")


def same_picture(film: Path, out: Path, fps: Fraction, keys: list[int], cut: int, frames: int) -> None:
    """The copied keyframes on both sides (near the clip and at the far ends) are the old film's, bit for bit."""
    before, after = [k for k in keys if k < cut], [k for k in keys if k >= cut]
    picks = sorted({*before[:1], *before[-2:-1], *after[:1], *after[-1:]})

    def shot(path: Path, n: int) -> str:
        return run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{max(0.0, float((n - Fraction(1, 4)) / fps)):.5f}", "-i", path, "-map", "0:v:0",
                    "-frames:v", "3", "-f", "md5", "-"])
    with ThreadPoolExecutor(4) as pool:
        pairs = list(pool.map(lambda k: (shot(film, k), shot(out, k + (frames if k >= cut else 0))), picks))
    wrong = [format_timestamp(float(k / fps), 1) for k, (a, b) in zip(picks, pairs) if a != b]
    if wrong:
        raise ClipError(f"the film's own picture moved or changed at {', '.join(wrong)}")


def main() -> None:
    ap = argparse.ArgumentParser(prog="phantom edit insert-clip", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("project", type=Path)
    ap.add_argument("clip", type=Path)
    ap.add_argument("--at", required=True, help="a time (81.4, 1:21) or a phrase from the captions")
    ap.add_argument("--style", choices=("framed", "full"), default="framed")
    ap.add_argument("--theme", choices=tuple(THEMES), help="of the framed canvas (default: the project's B-roll theme, else dark)")
    ap.add_argument("--from", dest="start", type=parse_timestamp, default=0.0, help="use the clip from this time")
    ap.add_argument("--to", dest="stop", type=parse_timestamp, help="... to this time")
    ap.add_argument("--dry-run", action="store_true", help="only say where it would cut")
    a = ap.parse_args()
    clip = a.clip.expanduser()
    if not clip.is_file() and (a.project / a.clip).is_file():
        clip = a.project / a.clip
    try:
        insert(a.project.expanduser().resolve(), clip.resolve(), a.at, a.style, a.theme, a.start, a.stop, a.dry_run)
    except ClipError as e:
        sys.exit(f"[!] {e}")


if __name__ == "__main__":
    main()
