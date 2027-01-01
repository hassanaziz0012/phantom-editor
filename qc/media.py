"""Measurements on media files, for the QC checks. Every function here only reads its inputs.

All of these are deterministic: the same file gives the same numbers. They shell out to ffprobe/ffmpeg and
use numpy for the signal maths; nothing is decoded more than the measurement needs.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import numpy as np


class MediaError(RuntimeError):
    """ffprobe/ffmpeg could not read a file (missing, truncated, no moov atom...)."""


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, **kw)
    if r.returncode < 0:   # killed from outside (out of memory, a busy machine): says nothing about the file
        raise MediaError(f"{cmd[0]} was killed by signal {-r.returncode}")
    return r


# ----- container and streams -----

@dataclass(frozen=True)
class Stream:
    kind: str                  # "video" / "audio"
    codec: str
    duration: float            # seconds (stream duration, else from the last packet)
    fps: float = 0.0           # video: average frame rate
    frames: int = 0            # video: frame count (nb_frames, else counted)
    width: int = 0
    height: int = 0
    sample_rate: int = 0       # audio
    channels: int = 0          # audio
    start: float = 0.0         # stream start_time


@dataclass(frozen=True)
class Probe:
    path: Path
    duration: float            # container
    video: Stream | None
    audio: Stream | None


def _ratio(s: str | None) -> float:
    num, _, den = str(s or "").partition("/")
    try:
        return float(num) / float(den) if den and float(den) else float(num or 0)
    except ValueError:
        return 0.0


def _f(x, default: float = 0.0) -> float:
    try:
        return float(x)
    except (TypeError, ValueError):
        return default


@lru_cache(maxsize=64)
def _probe_cached(path: str, mtime: float, size: int) -> Probe:
    r = _run(["ffprobe", "-v", "error", "-show_entries",
              "format=duration:stream=index,codec_type,codec_name,duration,avg_frame_rate,r_frame_rate,nb_frames,"
              "width,height,sample_rate,channels,start_time",
              "-of", "json", path], text=True)
    if r.returncode != 0:
        raise MediaError(f"ffprobe can't read {path}: {r.stderr.strip()[:300]}")
    data = json.loads(r.stdout or "{}")
    container = _f(data.get("format", {}).get("duration"))
    video = audio = None
    for s in data.get("streams", []):
        kind = s.get("codec_type")
        if kind == "video" and video is None and s.get("codec_name") not in ("png", "mjpeg"):
            fps = _ratio(s.get("avg_frame_rate")) or _ratio(s.get("r_frame_rate"))
            video = Stream("video", s.get("codec_name", ""), _f(s.get("duration"), container), fps=fps,
                           frames=int(_f(s.get("nb_frames"))), width=int(s.get("width") or 0),
                           height=int(s.get("height") or 0), start=_f(s.get("start_time")))
        elif kind == "audio" and audio is None:
            audio = Stream("audio", s.get("codec_name", ""), _f(s.get("duration"), container),
                           sample_rate=int(_f(s.get("sample_rate"))), channels=int(s.get("channels") or 0),
                           start=_f(s.get("start_time")))
    if video is None and audio is None:
        raise MediaError(f"{path} has no audio or video stream")
    return Probe(Path(path), container, video, audio)


def probe(path: str | Path) -> Probe:
    p = Path(path)
    if not p.is_file():
        raise MediaError(f"{p} does not exist")
    st = p.stat()
    return _probe_cached(str(p), st.st_mtime, st.st_size)


def packet_times(path: str | Path, stream: str = "v:0") -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(pts seconds, duration seconds, keyframe flag) of every packet of one stream, in decode order.

    Reads the container index only (no decoding), so it takes seconds even on a 30-minute film.
    """
    r = _run(["ffprobe", "-v", "error", "-select_streams", stream, "-show_entries",
              "packet=pts_time,duration_time,flags", "-of", "csv=p=0", str(path)], text=True)
    if r.returncode != 0:
        raise MediaError(f"ffprobe can't read the packets of {path}: {r.stderr.strip()[:300]}")
    pts, dur, key = [], [], []
    for line in r.stdout.splitlines():
        parts = line.split(",")
        if len(parts) < 3 or parts[0] in ("", "N/A"):
            continue
        pts.append(_f(parts[0]))
        dur.append(_f(parts[1]))
        key.append("K" in parts[2])
    return np.array(pts), np.array(dur), np.array(key, bool)


def stream_extent(path: str | Path, stream: str) -> tuple[float, float, int]:
    """(first pts, end = last pts + its duration, packet count) of a stream, from its packets.

    This is the length a player actually plays, which can differ from the header's duration on a
    truncated or badly muxed file.
    """
    pts, dur, _ = packet_times(path, stream)
    if not len(pts):
        return 0.0, 0.0, 0
    i = int(np.argmax(pts))
    return float(pts.min()), float(pts[i] + dur[i]), len(pts)


def keyframe_gaps(path: str | Path) -> tuple[float, float | None]:
    """(largest gap between consecutive keyframes, its start) of the video, in seconds."""
    pts, _, key = packet_times(path, "v:0")
    ks = np.sort(pts[key])
    if len(ks) < 2:
        end = float(pts.max()) if len(pts) else 0.0
        return end - (float(ks[0]) if len(ks) else 0.0), (float(ks[0]) if len(ks) else None)
    gaps = np.diff(ks)
    i = int(np.argmax(gaps))
    return float(gaps[i]), float(ks[i])


def decode_errors(path: str | Path, max_lines: int = 20) -> list[str]:
    """ffmpeg's error lines from decoding every audio and video frame (empty = the file decodes cleanly).

    CPU decode on purpose: the hardware decoder can paper over bitstream errors. A 25-minute 1080p film
    takes a few minutes.
    """
    r = _run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0:v?", "-map", "0:a?",
              "-f", "null", "-"], text=True, errors="replace")
    lines = [l for l in r.stderr.splitlines() if l.strip()]
    if r.returncode != 0 and not lines:
        lines = [f"ffmpeg exited with code {r.returncode}"]
    return lines[:max_lines]


# ----- audio -----

def load_audio(path: str | Path, rate: int = 48000, mono: bool = True, start: float | None = None,
               duration: float | None = None, stream: str = "a:0") -> np.ndarray:
    """Decoded audio as float32 in [-1, 1]: shape (n,) when mono (channels averaged), else (n, channels)."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error"]
    if start is not None:
        cmd += ["-ss", f"{start:.6f}"]
    if duration is not None:
        cmd += ["-t", f"{duration:.6f}"]
    cmd += ["-i", str(path), "-map", f"0:{stream}", "-vn", "-ar", str(rate)]
    if mono:
        cmd += ["-ac", "1"]
    cmd += ["-f", "f32le", "-acodec", "pcm_f32le", "-"]
    r = _run(cmd)
    if r.returncode != 0:
        raise MediaError(f"ffmpeg can't decode the audio of {path}: {r.stderr.decode(errors='replace')[:300]}")
    x = np.frombuffer(r.stdout, np.float32)
    if not mono:
        ch = probe(path).audio.channels or 1
        x = x[: len(x) // ch * ch].reshape(-1, ch)
    return x


def audio_sample_count(path: str | Path) -> tuple[int, int]:
    """(samples per channel, sample rate) of a WAV/FLAC file, exactly (read from the header)."""
    import soundfile as sf
    info = sf.info(str(path))
    return info.frames, info.samplerate


def rms_windows(x: np.ndarray, rate: int, win: float = 0.02) -> np.ndarray:
    """RMS of consecutive non-overlapping windows of ``win`` seconds (mono input)."""
    n = max(1, int(round(win * rate)))
    m = len(x) // n
    if m == 0:
        return np.zeros(0)
    return np.sqrt(np.mean(x[: m * n].reshape(m, n).astype(np.float64) ** 2, axis=1))


def db(x: float | np.ndarray) -> float | np.ndarray:
    return 20 * np.log10(np.maximum(x, 1e-9))


def _fast_len(n: int) -> int:
    """The smallest 2^a * 3^b * 5^c >= n: a length the FFT is fast at."""
    best, five = 1 << int(np.ceil(np.log2(max(n, 1)))), 1
    while five < best:
        three = five
        while three < best:
            size = three
            while size < n:
                size *= 2
            best = min(best, size)
            three *= 3
        five *= 5
    return best


def lag_seconds(a: np.ndarray, b: np.ndarray, rate: int, max_lag: float = 0.5) -> tuple[float, float]:
    """(lag, normalised correlation) of b against a: positive lag = b is late (its content comes after a's).

    FFT cross-correlation of the two signals, searched within +-max_lag.
    """
    n = min(len(a), len(b))
    if n < rate // 10:
        return 0.0, 0.0
    a = a[:n].astype(np.float64) - np.mean(a[:n])
    b = b[:n].astype(np.float64) - np.mean(b[:n])
    m = int(max_lag * rate)
    # Circular correlation only wraps lags beyond size - n, so n + m samples keep every searched lag exact.
    size = _fast_len(n + m + 1)
    c = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)
    window = np.r_[c[: m + 1], c[-m:]] if m else c[:1]
    lags = np.r_[np.arange(0, m + 1), np.arange(-m, 0)] if m else np.zeros(1, int)
    i = int(np.argmax(window))
    norm = np.sqrt(np.sum(a * a) * np.sum(b * b)) or 1.0
    return float(lags[i]) / rate, float(window[i] / norm)


@dataclass(frozen=True)
class Loudness:
    integrated: float          # LUFS
    true_peak: float           # dBTP (max over channels)
    lra: float


def loudness(path: str | Path) -> Loudness:
    """EBU R128 integrated loudness and true peak (ffmpeg ebur128, 4x oversampled peak)."""
    r = _run(["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-i", str(path), "-vn", "-map", "0:a:0",
              "-af", "ebur128=peak=true", "-f", "null", "-"], text=True, errors="replace")
    tail = r.stderr[r.stderr.rfind("Summary:"):] if "Summary:" in r.stderr else ""
    i = re.search(r"I:\s*(-?[\d.]+|-inf) LUFS", tail)
    lra = re.search(r"LRA:\s*(-?[\d.]+) LU", tail)
    peak = re.search(r"True peak:\s*Peak:\s*(-?[\d.]+|-inf) dBFS", tail, re.S)
    if not i or not peak:
        raise MediaError(f"ffmpeg ebur128 gave no summary for {path}")
    conv = lambda s: float("-inf") if s == "-inf" else float(s)  # noqa: E731
    return Loudness(conv(i.group(1)), conv(peak.group(1)), _f(lra.group(1)) if lra else 0.0)


# ----- video -----

def gray_frames(path: str | Path, w: int, h: int, start: float | None = None, frames: int | None = None,
                vf_before: str = "") -> np.ndarray:
    """Decoded frames scaled to w x h grey, as uint8 (n, h, w). ``vf_before`` is a filter run before the scale
    (e.g. a crop)."""
    from shared.hwenc import run_ffmpeg_hw
    args = ["-nostdin", "-v", "error"]
    if start is not None:
        args += ["-ss", f"{max(0.0, start):.4f}"]
    args += ["-i", str(path), "-an"]
    if frames is not None:
        args += ["-frames:v", str(frames)]
    vf = (vf_before + "," if vf_before else "") + f"scale={w}:{h}:flags=area,format=gray"
    args += ["-vf", vf, "-f", "rawvideo", "-"]
    r = run_ffmpeg_hw(args, capture_output=True)
    if r.returncode != 0:
        raise MediaError(f"ffmpeg can't decode the video of {path}: {r.stderr.decode(errors='replace')[:300]}")
    raw = r.stdout
    n = len(raw) // (w * h)
    return np.frombuffer(raw[: n * w * h], np.uint8).reshape(n, h, w)


@dataclass(frozen=True)
class ShortFrames:
    """The three small grey copies of a Short that its checks read, all from one decode."""
    flash: np.ndarray          # 90x160, every frame (shorts/qc.py find_flashes)
    black: np.ndarray          # 36x64, every frame (checks.black_frames)
    face: np.ndarray           # 360x640, one frame per FACE_STEP seconds (checks.face_and_captions)


FACE_STEP = 0.5
SHORT_VIEWS = (
    # (width, height, filter chain): the chains the checks ran on their own, so the pixels are the same
    (90, 160, "scale=90:160,format=gray"),
    (36, 64, "scale=36:64:flags=area,format=gray"),
    (360, 640, f"fps=1/{FACE_STEP},scale=360:640:flags=area,format=gray"),
)


def short_frames(path: str | Path) -> ShortFrames:
    """Decode a Short once and return every view its checks need (each check decoding it itself took 3x longer)."""
    from shared.hwenc import run_ffmpeg_hw
    n = len(SHORT_VIEWS)
    graph = f"[0:v]split={n}" + "".join(f"[i{k}]" for k in range(n)) + ";"
    graph += ";".join(f"[i{k}]{vf}[o{k}]" for k, (_, _, vf) in enumerate(SHORT_VIEWS))
    with tempfile.TemporaryDirectory(prefix="shortqc_") as tmp:
        files = [Path(tmp) / f"{k}.gray" for k in range(n)]
        args = ["-nostdin", "-v", "error", "-y", "-i", str(path), "-an", "-filter_complex", graph]
        for k, f in enumerate(files):
            args += ["-map", f"[o{k}]", "-f", "rawvideo", str(f)]
        r = run_ffmpeg_hw(args, capture_output=True)
        if r.returncode != 0:
            raise MediaError(f"ffmpeg can't decode the video of {path}: {r.stderr.decode(errors='replace')[:300]}")
        views = []
        for f, (w, h, _) in zip(files, SHORT_VIEWS):
            raw = np.fromfile(f, np.uint8)
            views.append(raw[: len(raw) // (w * h) * w * h].reshape(-1, h, w))
    return ShortFrames(*views)
