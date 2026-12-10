"""Shared fixtures for the render regression tests (see docs/qc.md).

Media is generated with ffmpeg into pytest's tmp_path. Tests that need real speech (noise reduction, the
dropout detector) cut a short excerpt out of a local project's raw-audio.wav into tmp_path (read-only on the
project) and are skipped on a machine without one: the repo is public, so no voice recordings are committed.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import numpy as np
import pytest

from shared import hwenc

PROJECTS = Path(os.environ.get("PHANTOM_YT_PROJECTS", Path.home() / "Videos" / "YT Projects"))


def ffmpeg(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


def write_wav(path: Path, x: np.ndarray, rate: int = 48000) -> Path:
    import soundfile as sf
    sf.write(str(path), x, rate, subtype="PCM_16")
    return path


def speechlike(duration: float, rate: int = 48000, seed: int = 1) -> np.ndarray:
    """Voiced 'syllables' (a 120 Hz sawtooth through two formants, 4 per second) with short pauses, over a
    -70 dB noise floor: enough structure for level, lag and hole measurements."""
    from scipy.signal import lfilter
    rng = np.random.default_rng(seed)
    n = int(duration * rate)
    t = np.arange(n) / rate
    voiced = 2 * ((120 * t) % 1.0) - 1          # a sawtooth glottal source: energy in every 2 ms window
    for f, bw in ((700, 130), (1200, 150)):
        r = np.exp(-np.pi * bw / rate)
        a = [1, -2 * r * np.cos(2 * np.pi * f / rate), r * r]
        voiced = lfilter([1 - r], a, voiced)
    env = np.clip(np.sin(2 * np.pi * 4 * t + rng.uniform(0, 6)), 0, None) ** 0.5
    env *= (rng.random(int(duration * 2) + 1).repeat(rate // 2)[:n] > 0.15)
    x = voiced * env
    x = 0.25 * x / (np.abs(x).max() + 1e-9) + rng.standard_normal(n) * 10 ** (-70 / 20)
    return x.astype(np.float32)


@pytest.fixture
def speech_excerpt(tmp_path) -> Path:
    """70 s of a real recording's raw-audio.wav (48 kHz mono), copied into tmp_path. Skips without one."""
    for wav in sorted(PROJECTS.glob("*/raw-audio.wav"), key=lambda p: p.stat().st_mtime, reverse=True):
        if wav.stat().st_size > 48000 * 2 * 120:
            out = tmp_path / "speech.wav"
            ffmpeg("-ss", "30", "-t", "70", "-i", str(wav), "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(out))
            return out
    pytest.skip("no local project with raw-audio.wav to take real speech from")


@pytest.fixture(params=["x264", "vaapi"])
def encoder(request, monkeypatch):
    """Run a test once per local encoder: x264, and the iGPU when this machine has one."""
    hwenc.vaapi_ok.cache_clear()
    if request.param == "x264":
        monkeypatch.setenv("PHANTOM_X264", "1")
    else:
        monkeypatch.delenv("PHANTOM_X264", raising=False)
        if not hwenc.vaapi_ok():
            pytest.skip("no VAAPI encoder on this machine")
    hwenc.vaapi_ok.cache_clear()
    yield request.param
    hwenc.vaapi_ok.cache_clear()
