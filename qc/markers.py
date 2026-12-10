"""Sync-marker clips: a white flash frame and a 1 kHz beep at the same instant, many times over a clip.

Push one through any cut or encode path and measure where each flash and each beep came out: the offsets say
whether audio and video stayed together (A9, B1, C3), and which markers survived say whether a cut dropped or
leaked material at its edges (A1). Used by the regression tests (tests/test_cut_sync.py).
"""

from __future__ import annotations

import subprocess
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from qc import media

RATE = 48000
BEEP_HZ = 1000.0


def make_clip(path: Path, duration: float, markers: list[float], fps: int = 30, gop: int = 120,
              size: str = "640x360") -> None:
    """An H.264/AAC mp4 of `duration` s: mid-grey frames with a white frame at each marker (snapped to the frame
    grid) and a 1-frame-long 1 kHz beep starting at the same instant, over quiet noise. `gop` = keyframe interval
    in frames (120 = 4 s, like an OBS recording)."""
    path = Path(path)
    frames = sorted({int(round(t * fps)) for t in markers})
    n = int(round(duration * RATE))
    rng = np.random.default_rng(7)
    audio = (rng.standard_normal(n) * 0.003).astype(np.float32)
    beep_len = RATE // fps
    tone = 0.5 * np.sin(2 * np.pi * BEEP_HZ * np.arange(beep_len) / RATE).astype(np.float32)
    for k in frames:
        i = int(round(k / fps * RATE))
        if i + beep_len <= n:
            audio[i:i + beep_len] += tone
    wav = path.with_suffix(".markers.wav")
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
    flash = "+".join(f"eq(n\\,{k})" for k in frames) or "0"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=0x808080:s={size}:r={fps}:d={duration}",
         "-i", str(wav), "-vf", f"drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='{flash}'",
         "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p", "-g", str(gop),
         "-keyint_min", str(gop), "-c:a", "aac", "-b:a", "192k", "-shortest", str(path)],
        check=True)
    wav.unlink()


@dataclass
class Found:
    flashes: list[float]          # video times of white frames
    beeps: list[float]            # audio onset times of beeps
    pairs: list[tuple[float, float]]   # (flash time, beep - flash) for each flash with a beep within 0.25 s
    unpaired_flashes: list[float]
    unpaired_beeps: list[float]

    @property
    def offsets(self) -> np.ndarray:
        return np.array([o for _, o in self.pairs])


def find(path: Path, fps: int = 30) -> Found:
    """Where the flashes and beeps of a marker clip are in a processed copy of it."""
    frames = media.gray_frames(path, 32, 18)
    means = frames.reshape(len(frames), -1).mean(axis=1)
    flashes = [k / fps for k in np.nonzero(means > 200)[0]]
    x = media.load_audio(path, rate=RATE)
    # 1 kHz energy in 1 ms hops: correlate with a 2 ms windowed tone, take the envelope.
    m = int(0.002 * RATE)
    t = np.arange(m) / RATE
    kern = np.hanning(m) * np.exp(-2j * np.pi * BEEP_HZ * t)
    env = np.abs(np.convolve(x, kern, mode="same")) / (m / 2)
    hop = RATE // 1000
    e = env[: len(env) // hop * hop].reshape(-1, hop).max(axis=1)
    on = e > 0.15
    starts = np.nonzero(on & ~np.r_[False, on[:-1]])[0]
    beeps = []
    for s in starts:
        if not beeps or s / 1000 - beeps[-1] > 0.02:
            # the onset: first sample of the hop where the envelope passes half its local peak
            seg = env[s * hop - hop if s else 0: s * hop + 4 * hop]
            k = int(np.argmax(seg > 0.5 * seg.max()))
            beeps.append((max(s * hop - hop, 0) + k) / RATE)
    pairs, used = [], set()
    for f in flashes:
        cand = [(abs(b - f), i) for i, b in enumerate(beeps) if i not in used and abs(b - f) <= 0.25]
        if cand:
            _, i = min(cand)
            used.add(i)
            pairs.append((f, beeps[i] - f))
    paired_f = {f for f, _ in pairs}
    return Found(flashes, beeps, pairs, [f for f in flashes if f not in paired_f],
                 [b for i, b in enumerate(beeps) if i not in used])
