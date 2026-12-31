"""Each QC check must FAIL on a file with the defect it guards against and PASS on a clean one.

The broken files reproduce the measured signature of each past bug (docs/render-issues.md id in each test).
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import numpy as np
import pytest

from qc import checks as C
from qc import suite
from qc.checks import FAIL, PASS, SKIP, WARN
from tests.conftest import ffmpeg, speechlike, write_wav

RATE = 48000


@pytest.fixture
def clip(tmp_path) -> Path:
    """10 s 30 fps H.264 + AAC, 1 s GOP, with a moving test pattern and speech-like audio."""
    wav = write_wav(tmp_path / "v.wav", speechlike(10))
    out = tmp_path / "clip.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=10", "-i", str(wav), "-c:v", "libx264", "-preset",
           "ultrafast", "-g", "30", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k", "-shortest", str(out))
    return out


# ---------------------------------------------------------------- container

def test_stream_integrity_catches_zeroed_mdat(clip, tmp_path):   # A3
    assert C.stream_integrity("x", clip).status == PASS
    bad = tmp_path / "zeroed.mp4"
    data = bytearray(clip.read_bytes())
    mid = len(data) // 2
    data[mid:mid + 40000] = bytes(40000)
    bad.write_bytes(bytes(data))
    assert C.readable("x", bad).status == PASS          # ffprobe alone still trusts it...
    assert C.stream_integrity("x", bad).status == FAIL  # ...the packet pass does not


def test_readable_catches_truncated_file(clip, tmp_path):       # A10
    bad = tmp_path / "cut.mp4"
    ffmpeg("-i", str(clip), "-c", "copy", str(tmp_path / "slow.mp4"))   # moov at the end, like a crashed encode
    data = (tmp_path / "slow.mp4").read_bytes()
    bad.write_bytes(data[: len(data) // 2])
    assert C.readable("x", bad).status == FAIL


def test_av_duration(clip, tmp_path):                            # B1 / A3
    assert C.av_duration("x", clip).status == PASS
    long_video = tmp_path / "drift.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=10.2", "-i", str(clip), "-map", "0:v", "-map", "1:a",
           "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "copy", str(long_video))
    r = C.av_duration("x", long_video)
    assert r.status == FAIL and r.data["delta"] > 0.15


def test_keyframes(tmp_path):                                    # A4
    good, bad = tmp_path / "g.mp4", tmp_path / "b.mp4"
    for path, gop in ((good, "30"), (bad, "250")):
        ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=12", "-c:v", "libx264", "-preset", "ultrafast",
               "-g", gop, "-keyint_min", gop, "-sc_threshold", "0", str(path))
    assert C.keyframes("x", good).status == PASS
    assert C.keyframes("x", bad).status == FAIL


def test_frame_rate(clip, tmp_path):                             # A11
    assert C.frame_rate("x", clip, 30).status == PASS
    other = tmp_path / "25.mp4"
    ffmpeg("-i", str(clip), "-r", "25", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "copy", str(other))
    assert C.frame_rate("x", other, 30).status == FAIL
    assert C.frame_rate("x", clip, 30, source=other).status == WARN


def test_frame_count(clip):                                      # B1 / B11
    assert C.frame_count("x", clip, 300).status == PASS
    assert C.frame_count("x", clip, 296).status == FAIL


def test_encode_stamp(tmp_path, clip):                           # E1 / E2
    for relit, want in (("1", PASS), ("0", FAIL)):
        out = tmp_path / f"stamp{relit}.mp4"
        ffmpeg("-i", str(clip), "-c", "copy", "-metadata",
               f"comment=phantom-encode/relit={relit}/video=h264_nvenc/bgm=0", str(out))
        assert C.encode_stamp("x", out, relight_requested=True).status == want
        assert C.encode_stamp("x", out, relight_requested=False).status == PASS
    assert C.encode_stamp("x", clip, relight_requested=True).status == SKIP


# ---------------------------------------------------------------- audio

def test_true_peak(tmp_path):                                    # A8
    hot = write_wav(tmp_path / "hot.wav", 0.99 * np.sin(2 * np.pi * 997 * np.arange(RATE * 3) / RATE).astype(np.float32))
    ok = write_wav(tmp_path / "ok.wav", 0.4 * np.sin(2 * np.pi * 997 * np.arange(RATE * 3) / RATE).astype(np.float32))
    assert C.true_peak("x", hot).status == FAIL
    assert C.true_peak("x", ok).status == PASS


def _mix(tmp_path, name, voice_wav, af, stereo=True) -> Path:
    out = tmp_path / f"{name}.m4a"
    ffmpeg("-i", str(voice_wav), "-af", af, "-ac", "2" if stereo else "1", "-c:a", "aac", "-b:a", "256k", str(out))
    return out


@pytest.fixture
def voice(tmp_path) -> Path:
    return write_wav(tmp_path / "voice.wav", speechlike(65, seed=3))


def test_voice_level_catches_level_and_shift(tmp_path, voice):   # A6, A7, A9
    good = _mix(tmp_path, "good", voice, "pan=stereo|c0=c0|c1=c0")
    assert C.voice_level("x", good, voice).status == PASS
    halved = _mix(tmp_path, "half", voice, "volume=0.5,pan=stereo|c0=c0|c1=c0")       # amix normalize (A6)
    r = C.voice_level("x", halved, voice)
    assert r.status == FAIL and r.data["gain_db"] == pytest.approx(-6.0, abs=0.3)
    upmixed = _mix(tmp_path, "up", voice, "aformat=channel_layouts=stereo")           # plain upmix: -3 dB a side
    r = C.voice_level("x", upmixed, voice)
    assert r.status == FAIL and r.data["gain_db"] == pytest.approx(-3.0, abs=0.3)
    late = _mix(tmp_path, "late", voice, "adelay=30:all=1,pan=stereo|c0=c0|c1=c0")    # DeepFilterNet lag (A2)
    assert C.voice_level("x", late, voice).status == FAIL
    lim = _mix(tmp_path, "lim", voice, "alimiter=limit=0.95,pan=stereo|c0=c0|c1=c0")  # look-ahead delay, make-up
    r = C.voice_level("x", lim, voice)
    assert r.status in (WARN, FAIL) and r.data["lag"] == pytest.approx(0.005, abs=0.0006)


def test_processed_matches_raw(tmp_path):                        # A2
    raw = write_wav(tmp_path / "raw.wav", speechlike(70, seed=5))
    x, _ = __import__("soundfile").read(str(raw), dtype="float32")
    same = write_wav(tmp_path / "same.wav", x * 2.0)
    assert C.processed_matches_raw("x", raw, same).status == PASS
    lag = int(0.030 * RATE)
    late = write_wav(tmp_path / "late.wav", np.r_[np.zeros(lag, np.float32), x[:-lag]] * 2.0)   # same length!
    r = C.processed_matches_raw("x", raw, late)
    assert r.status == FAIL and r.data["lag"] == pytest.approx(0.030, abs=0.001)
    longer = write_wav(tmp_path / "long.wav", np.r_[x, np.zeros(100, np.float32)])
    assert C.processed_matches_raw("x", raw, longer).status == FAIL


def test_dropouts_in_speech(tmp_path):                           # A2
    x = speechlike(70, seed=9)
    raw = write_wav(tmp_path / "raw.wav", x * 0.1)
    clean = write_wav(tmp_path / "clean.wav", x)
    res = C.audio_dropouts("d", raw, clean)
    assert res[0].status == PASS
    # 30 ms of silence at each 20 s chunk start, in the middle of a syllable (the old DeepFilterNet chunking)
    holed = x.copy()
    env = np.abs(x)
    starts = []
    for edge in (20.0, 40.0, 60.0):
        i = int(edge * RATE)
        k = i + int(np.argmax(np.convolve(env[i:i + RATE], np.ones(4800) / 4800, "same")))   # mid-syllable
        holed[k:k + int(0.030 * RATE)] = 0
        starts.append(k / RATE)
    bad = write_wav(tmp_path / "holed.wav", holed)
    res = {r.check: r for r in C.audio_dropouts("d", raw, bad)}
    assert res["d.processing"].status == FAIL
    assert len(res["d.processing"].data["holes"]) == 3
    # the same holes already in the raw recording are the recording's, not the processing's
    raw_holed = write_wav(tmp_path / "raw_holed.wav", holed * 0.1)
    res = {r.check: r for r in C.audio_dropouts("d", raw_holed, bad)}
    assert res["d.processing"].status == PASS and res["d.recording"].status == WARN


def test_dropouts_on_real_speech(tmp_path, speech_excerpt):      # A2, with a real voice
    import soundfile as sf
    x, rate = sf.read(str(speech_excerpt), dtype="float32")
    assert C.audio_dropouts("d", speech_excerpt, speech_excerpt)[0].status == PASS
    holed = x.copy()
    # in the loudest 0.2 s after each 20 s edge: inside a word
    for edge in (20, 40, 60):
        i = edge * rate
        win = np.convolve(np.abs(x[i:i + rate]), np.ones(rate // 50), "same")
        k = i + int(np.argmax(win))
        holed[k:k + int(0.03 * rate)] = 0
    bad = write_wav(tmp_path / "holed.wav", holed, rate)
    res = {r.check: r for r in C.audio_dropouts("d", speech_excerpt, bad)}
    assert res["d.processing"].status == FAIL and len(res["d.processing"].data["holes"]) == 3


# ---------------------------------------------------------------- transcript

def test_false_starts(tmp_path):                                 # D (false start left in)
    srt = tmp_path / "t.srt"
    srt.write_text("1\n00:00:01,000 --> 00:00:03,000\nNow, the main technique here is\n\n"
                   "2\n00:00:04,000 --> 00:00:07,000\nNow, the main technique here is to cut early.\n\n"
                   "3\n00:00:40,000 --> 00:00:42,000\nsomething else entirely here\n")
    assert C.false_starts("x", srt).status == WARN
    srt.write_text("1\n00:00:01,000 --> 00:00:03,000\nNow, the main technique here is\n\n"
                   "2\n00:00:30,000 --> 00:00:33,000\nNow, the main technique here is to cut early.\n")
    assert C.false_starts("x", srt).status == PASS


# ---------------------------------------------------------------- Shorts

def test_captions_cross_cuts(tmp_path):                          # B7
    ass = tmp_path / "c.ass"
    head = "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    ass.write_text(head + "Dialogue: 0,0:00:01.00,0:00:02.00,W,,0,0,0,,one\n"
                          "Dialogue: 0,0:00:02.03,0:00:03.00,W,,0,0,0,,two\n")
    assert C.captions_cross_cuts("x", ass, [2.0333]).status == PASS
    ass.write_text(head + "Dialogue: 0,0:00:01.00,0:00:02.20,W,,0,0,0,,lingers\n")   # 0.2 s over the next take
    assert C.captions_cross_cuts("x", ass, [2.0]).status == FAIL


def test_broll_in_hook():                                        # B13
    layout = [{"layout": "face", "at": [0, 2.5]}, {"layout": "broll", "at": [2.5, 6]}]
    assert C.broll_in_hook("x", layout, 2.4).status == PASS
    assert C.broll_in_hook("x", layout, 4.0).status == FAIL
    assert C.broll_in_hook("x", layout, None).status == SKIP


def test_black_flash(tmp_path):                                  # C1 / B6
    good = tmp_path / "g.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=4", "-c:v", "libx264", "-preset", "ultrafast", str(good))
    assert C.black_frames("x", good).status == PASS
    bad = tmp_path / "b.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=4", "-vf",
           "drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='eq(n,50)'",
           "-c:v", "libx264", "-preset", "ultrafast", str(bad))
    r = C.black_frames("x", bad)
    assert r.status == FAIL and "1.67s" in r.detail
    # a dark beat (many frames of the dark theme's video-black canvas) is not a flash
    dark = tmp_path / "d.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=180x320:r=30:d=4", "-vf",
           "drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='between(n,30,80)'",
           "-c:v", "libx264", "-preset", "ultrafast", str(dark))
    assert C.black_frames("x", dark).status == PASS


def _short(tmp_path, clip) -> tuple[Path, Path]:
    project = tmp_path / "proj"
    d = project / "shorts" / "b1_2-test"
    d.mkdir(parents=True)
    shutil.copy(clip, d / "short.mp4")
    st = (d / "short.mp4").stat()
    from shorts.qc import RENDER_EPOCH
    meta = {"segments": [[0, 10]], "render": {"epoch": RENDER_EPOCH, "size": st.st_size, "mtime_ns": st.st_mtime_ns}}
    (d / "meta.json").write_text(json.dumps(meta))
    return project, d


def test_stale_short(tmp_path, clip):                            # B12
    project, d = _short(tmp_path, clip)
    meta = json.loads((d / "meta.json").read_text())
    from shorts.qc import RENDER_EPOCH
    assert suite._stale("s", d / "short.mp4", meta, RENDER_EPOCH).status == PASS
    assert suite._stale("s", d / "short.mp4", {}, RENDER_EPOCH).status == FAIL                       # unstamped
    old = {**meta, "render": {**meta["render"], "epoch": RENDER_EPOCH - 1}}
    assert suite._stale("s", d / "short.mp4", old, RENDER_EPOCH).status == FAIL                      # older fix
    os.utime(d / "short.mp4", ns=(1, 1))
    assert suite._stale("s", d / "short.mp4", meta, RENDER_EPOCH).status == FAIL                     # swapped file


def test_short_suite_runs_on_a_clean_short(tmp_path, clip):
    project, d = _short(tmp_path, clip)
    results = {r.check: r for r in suite.short_checks(d, project)}
    assert results["short.b1_2.stale"].status == PASS
    assert results["short.b1_2.av_duration"].status == PASS
    assert results["short.b1_2.frames"].status == PASS
    assert not [r for r in results.values() if r.failed], [r for r in results.values() if r.failed]


def test_encoded_sound_catches_one_damaged_frame(tmp_path):      # A12
    x = speechlike(30, seed=5)
    src = write_wav(tmp_path / "mix.wav", x)
    good, bad = tmp_path / "good.m4a", tmp_path / "bad.m4a"
    ffmpeg("-i", str(src), "-c:a", "aac", "-aac_tns", "0", "-b:a", "192k", str(good))
    assert C.encoded_sound("x", good, src).status == PASS
    hurt = x.copy()
    hurt[12 * RATE:12 * RATE + 1024] += 0.15 * np.sin(np.arange(1024) * 0.9).astype(hurt.dtype)   # one 21 ms burst
    ffmpeg("-i", str(write_wav(tmp_path / "hurt.wav", hurt)), "-c:a", "aac", "-aac_tns", "0", "-b:a", "192k", str(bad))
    r = C.encoded_sound("x", bad, src)
    assert r.status == FAIL and all(abs(t - 12) < 0.05 for t in r.data["at"]), r.detail
    other = write_wav(tmp_path / "other.wav", speechlike(30, seed=6))
    assert C.encoded_sound("x", good, other).status == SKIP
