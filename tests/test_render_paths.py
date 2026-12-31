"""The real cut / encode / audio code paths, run on generated media and measured with the QC checks.

Each test pushes a fixture through the code that once had the bug (docs/render-issues.md id per test) and
asserts the measurable property that bug broke.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

import numpy as np
import pytest

from qc import checks as C
from qc import markers
from qc.checks import FAIL, PASS
from shared.audio_filters import MONO_TO_STEREO, TRUE_PEAK_LIMITER
from tests.conftest import ffmpeg, speechlike, write_wav

REPO = Path(__file__).resolve().parents[1]
FPS = 30


# ---------------------------------------------------------------- cutting (trim-silences / the pipeline's cut)

def test_trim_silences_cut_keeps_sync_and_edges(tmp_path, encoder):
    """A1 (words dropped at cut edges), A4 (keyframes), A9 (encoder drift), A11 (fps), B1 (A/V length).

    A 60 s marker clip with a 4 s GOP (like OBS) is cut to 9 intervals whose edges sit 40-60 ms from markers on
    both sides. Every marker inside a kept interval must come out once, in sync, at its expected time; none from
    the removed parts may leak in."""
    from video_editing.trim_silences import cut_video_with_ffmpeg
    src = tmp_path / "src.mp4"
    marks = [round(0.5 + i * 0.6, 3) for i in range(98)]
    markers.make_clip(src, 60, marks, gop=120)
    intervals = []
    for i in range(9):
        a = 2.0 + i * 6.3
        intervals.append((a + 0.013, a + 3.5 + 0.021))   # not on the frame grid
    out = tmp_path / "cut.mp4"
    cut_video_with_ffmpeg(str(src), str(out), intervals, fps=FPS)

    # Where each source frame lands in the output: the cut widens intervals to whole frames.
    frames, t_out = [], 0
    for a, b in intervals:
        f0, f1 = int(np.floor(a * FPS)), int(np.ceil(b * FPS))
        frames.append((f0, f1, t_out))
        t_out += f1 - f0
    expected = []
    for m in marks:
        k = int(round(m * FPS))
        for f0, f1, o in frames:
            if f0 <= k < f1:
                expected.append((o + k - f0) / FPS)
    found = markers.find(out)
    assert not found.unpaired_flashes and not found.unpaired_beeps, (found.unpaired_flashes, found.unpaired_beeps)
    assert len(found.pairs) == len(expected), f"{len(found.pairs)} markers out, {len(expected)} expected (A1)"
    got = np.array([f for f, _ in found.pairs])
    assert np.allclose(got, expected, atol=0.5 / FPS), "markers moved (a cut leaked or dropped frames)"
    offs = found.offsets
    assert np.abs(offs).max() < 0.012, f"audio vs video offset up to {np.abs(offs).max() * 1000:.1f} ms (A9)"
    assert offs.max() - offs.min() < 0.004, "offset drifts along the clip (A9/B1)"

    assert C.av_duration("x", out).status == PASS
    assert C.frame_count("x", out, t_out).status == PASS
    assert C.keyframes("x", out).status == PASS, f"{encoder}: keyframes too far apart (A4)"
    assert C.frame_rate("x", out, FPS).status == PASS
    assert C.stream_integrity("x", out).status == PASS
    assert not Path(f"{out}.part").exists()


def test_pipeline_cut_expression_matches_trim_silences(tmp_path):
    """The pipeline cuts with the same select expression (raw.py _select_expr); markers must survive it the same
    way through an x264 encode (A1/A9 for the long-form encode, without running the whole pipeline)."""
    from projects.pipeline.steps.raw import _select_expr
    src = tmp_path / "src.mp4"
    marks = [round(0.5 + i * 0.6, 3) for i in range(48)]
    markers.make_clip(src, 30, marks, gop=120)
    intervals = [(round(a * FPS) / FPS, round((a + 3.0) * FPS) / FPS) for a in (1.0, 6.2, 12.4, 20.0)]
    expr = _select_expr(intervals)
    out = tmp_path / "cut.mp4"
    total = sum(round((b - a) * FPS) for a, b in intervals)
    ffmpeg("-i", str(src), "-filter_complex",
           f"[0:v]fps={FPS},select='{expr}',setpts=N/{FPS}/TB[v];"
           f"[0:a]aresample=48000:async=1:first_pts=0,asetnsamples=n=1600:p=0,aselect='{expr}',asetpts=N/SR/TB[a]",
           "-map", "[v]", "-map", "[a]", "-fps_mode", "cfr", "-c:v", "libx264", "-preset", "ultrafast",
           "-g", "30", "-c:a", "aac", "-frames:v", str(total), str(out))
    found = markers.find(out)
    assert not found.unpaired_flashes and not found.unpaired_beeps
    assert np.abs(found.offsets).max() < 0.012
    assert C.av_duration("x", out).status == PASS


# ---------------------------------------------------------------- noise reduction (A2)

def test_noise_reduction_is_sample_exact(tmp_path, speech_excerpt):
    """DeepFilterNet per chunk: same sample count, no lag, no holes at chunk edges (70 s -> 20 s chunks)."""
    out = tmp_path / "nr.wav"
    subprocess.run([str(REPO / "audio_processing" / "noise_reduction.sh"), str(speech_excerpt),
                    "--output-file", str(out)], check=True, capture_output=True)
    assert C.processed_matches_raw("x", speech_excerpt, out).status == PASS
    res = {r.check: r for r in C.audio_dropouts("d", speech_excerpt, out)}
    assert res["d.processing"].status == PASS, res["d.processing"].detail


def test_old_noise_reduction_would_fail(tmp_path, speech_excerpt):
    """The A2 bug itself, reproduced (deep-filter per 20 s chunk without -D): the checks must catch it."""
    import shutil
    if not shutil.which("deep-filter"):
        pytest.skip("deep-filter not installed")
    chunks = tmp_path / "chunks"
    outs = tmp_path / "outs"
    chunks.mkdir()
    outs.mkdir()
    ffmpeg("-i", str(speech_excerpt), "-f", "segment", "-segment_time", "20", "-c:a", "pcm_s16le",
           str(chunks / "c%03d.wav"))
    for c in sorted(chunks.iterdir()):
        subprocess.run(["deep-filter", "-o", str(outs), str(c)], check=True, capture_output=True)
    lst = tmp_path / "list.txt"
    lst.write_text("".join(f"file '{p}'\n" for p in sorted(outs.iterdir())))
    old = tmp_path / "old.wav"
    ffmpeg("-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(old))
    r = C.processed_matches_raw("x", speech_excerpt, old)
    assert r.status == FAIL, r.detail


def test_quiet_recording_is_not_gated(tmp_path, speech_excerpt):
    """A2b: DeepFilterNet zeroes frames under -70 dBFS; a quiet recording crackled. The script must not, the bare
    tool must (else this test and the check prove nothing), and the level must come back unchanged."""
    import shutil
    if not shutil.which("deep-filter"):
        pytest.skip("deep-filter not installed")
    quiet, out = tmp_path / "quiet.wav", tmp_path / "nr.wav"
    gain = -42 - C.media.loudness(speech_excerpt).integrated
    ffmpeg("-i", str(speech_excerpt), "-t", "40", "-af", f"volume={gain}dB", "-c:a", "pcm_s16le", str(quiet))
    subprocess.run([str(REPO / "audio_processing" / "noise_reduction.sh"), str(quiet), "--output-file", str(out)],
                   check=True, capture_output=True)
    assert C.audio_gating("g", quiet, out).status == PASS
    assert C.processed_matches_raw("x", quiet, out).status == PASS
    r, p = C._rms_db_file(quiet, 0.01), C._rms_db_file(out, 0.01)
    assert abs(np.percentile(r, 95) - np.percentile(p, 95)) < 1.0, "level changed"
    subprocess.run(["deep-filter", "-D", "-o", str(tmp_path / "bare"), str(quiet)], check=True, capture_output=True)
    assert C.audio_gating("g", quiet, tmp_path / "bare" / "quiet.wav").status != PASS


# ---------------------------------------------------------------- mixes (A6, A7, A8)

@pytest.fixture
def hot_voice(tmp_path) -> Path:
    """A processed-style voice: mono, peaks at -1.5 dBFS (process_audio.sh's ceiling)."""
    x = speechlike(65, seed=11)
    x = x / np.abs(x).max() * 10 ** (-1.5 / 20)
    return write_wav(tmp_path / "voice.wav", x)


@pytest.fixture
def music(tmp_path) -> Path:
    out = tmp_path / "music.wav"
    ffmpeg("-f", "lavfi", "-i", "anoisesrc=d=70:c=pink:a=0.5:seed=4", "-f", "lavfi", "-i",
           "anoisesrc=d=70:c=pink:a=0.5:seed=5", "-filter_complex", "[0][1]amerge=inputs=2", "-ar", "48000", str(out))
    return out


def _assert_mix_ok(mix: Path, voice: Path):
    v = C.voice_level("x", mix, voice)
    assert v.status == PASS, v.detail
    tp = C.true_peak("x", mix)
    assert tp.status == PASS, tp.detail


def test_pipeline_bgm_mix(tmp_path, hot_voice, music):
    from projects.pipeline.steps.raw import bgm_audio_filter
    out = tmp_path / "mix.m4a"
    ffmpeg("-i", str(hot_voice), "-stream_loop", "-1", "-i", str(music), "-filter_complex",
           bgm_audio_filter(30, "0:a", "1:a", "out"), "-map", "[out]", "-c:a", "aac", "-b:a", "384k", "-ac", "2", str(out))
    _assert_mix_ok(out, hot_voice)


def test_add_bgm_script(tmp_path, hot_voice, music):
    video = tmp_path / "final.mp4"
    ffmpeg("-f", "lavfi", "-i", "color=gray:s=320x180:r=30:d=65", "-i", str(hot_voice), "-c:v", "libx264",
           "-preset", "ultrafast", "-c:a", "aac", "-b:a", "384k", "-shortest", str(video))
    subprocess.run([str(REPO / "video_editing" / "add_bgm_to_video.sh"), str(video), str(music), "--volume", "30"],
                   check=True, capture_output=True, input=b"y\n")
    outs = [p for p in tmp_path.glob("*.mp4") if p != video]
    assert outs, "add_bgm_to_video.sh wrote no file"
    _assert_mix_ok(max(outs, key=lambda p: p.stat().st_mtime), hot_voice)


def test_shorts_voice_fx_mix(tmp_path, hot_voice, music):
    out = tmp_path / "short.m4a"
    ffmpeg("-i", str(hot_voice), "-i", str(music), "-filter_complex",
           f"[0:a]{MONO_TO_STEREO}[v2];[1:a]volume=0.3,aresample=48000[fx];"
           f"[v2][fx]amix=inputs=2:normalize=0:duration=first,{TRUE_PEAK_LIMITER}[aout]",
           "-map", "[aout]", "-c:a", "aac", "-b:a", "192k", str(out))
    _assert_mix_ok(out, hot_voice)


def test_broll_assemble_mix(tmp_path, hot_voice, music):
    import sys
    sys.path.insert(0, str(REPO / "broll_kit" / "scripts" / "plumbing"))
    import assemble
    sfx = tmp_path / "sfx.wav"
    ffmpeg("-f", "lavfi", "-i", "sine=f=2000:d=0.4:sample_rate=48000", "-af", "volume=0.9", str(sfx))
    ev = {"total": 60.0, "voice": [str(hot_voice), 1.0], "bgm": [str(music), 0.13, 1.5],
          "sfx": [[str(sfx), 5.0 + 4 * i, 0.4, 1.0] for i in range(10)]}
    args, lines, label = assemble.audio_graph(ev, 0)
    out = tmp_path / "film.m4a"
    ffmpeg(*args, "-filter_complex", ";".join(lines), "-map", label, "-c:a", "aac", "-b:a", "192k", str(out))
    _assert_mix_ok(out, hot_voice)


def test_every_limiter_and_mix_is_safe():
    """Static guard (A6-A8): every amix keeps levels (normalize=0) and every alimiter has no make-up gain
    (level off) and no look-ahead delay (latency=1)."""
    bad = []
    tracked = subprocess.run(["git", "ls-files", "*.py", "*.sh"], cwd=REPO, capture_output=True, text=True,
                             check=True).stdout.split()
    for path in (REPO / f for f in tracked):
        if path.parts[len(REPO.parts)] in ("tests", "site") or not path.is_file():
            continue
        for n, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
            if line.lstrip().startswith("#"):
                continue
            for m in re.finditer(r"alimiter=[^,\"'\[;]*", line):
                if "latency=1" not in m.group(0) or not re.search(r"level=(false|disabled|0)", m.group(0)):
                    bad.append(f"{path.relative_to(REPO)}:{n}: {m.group(0)}")
            for m in re.finditer(r"amix=[^,\"'\[;]*", line):
                if "normalize=0" not in m.group(0):
                    bad.append(f"{path.relative_to(REPO)}:{n}: {m.group(0)}")
    assert not bad, "\n".join(bad)


# ---------------------------------------------------------------- Shorts B-roll windows (B11)

def test_shorts_broll_windows_cover_every_length(tmp_path):
    """B11: with a B-roll last beat, the packed render windows must contain every scene for every Short length
    (it failed for every frame count that is 2 mod 3)."""
    import importlib
    import sys
    sys.path.insert(0, str(REPO / "broll_kit" / "scripts"))
    core = importlib.import_module("plumbing.core")
    failures = []
    for n in range(450, 1801):
        total = np.floor(n) / FPS
        end = round(total, 3)
        core.setup(root=str(tmp_path), total=end, fps=FPS, transcript="", voice="", bgm=None)
        last = round(end - 2.0, 3)
        beats = [[0.0, 3.0, "face"], [3.0, round(last, 3), "stacked"], [round(last, 3), end, "broll"]]
        core.HOSTS.clear()
        core.HOSTS.extend([("s01", 3.0, last - 3.0, "a"), ("s02", last, end - last, "b")])
        exact, packed, packed_total = core.pack_windows(beats, 0.6)
        try:
            core.write_packed("render.html", exact, "", max(packed_total, 1.0 / FPS))
        except ValueError as e:
            failures.append(f"{n} frames: {e}")
    assert not failures, f"{len(failures)} lengths fail, e.g. {failures[:3]}"


# ---------------------------------------------------------------- the pipeline's final encode (A9, A6, A10, E2)

@pytest.mark.parametrize("with_bgm", [False, True])
def test_pipeline_final_encode(tmp_path, encoder, with_bgm, music):
    """encode_final itself, on a marker recording: the speech intervals cut the video, the processed audio (made
    here by cutting the source audio the same way) is muxed in. Flashes and beeps must stay paired, the voice must
    keep its level and timing (with BGM too), final.mp4 must be stamped with what the encode did, and no
    final.part.mp4 may be left."""
    from types import SimpleNamespace
    from projects.pipeline.steps import raw
    from video_editing.utils import get_video_info

    src = tmp_path / "raw.mp4"
    marks = [round(0.4 + i * 0.55, 3) for i in range(70)]
    markers.make_clip(src, 40, marks, gop=120)
    intervals = [(round(a * FPS) / FPS, round((a + 4.0) * FPS) / FPS) for a in (1.0, 7.3, 15.1, 24.0, 31.2)]
    expr = raw._select_expr(intervals)
    processed = tmp_path / "processed-audio.wav"
    ffmpeg("-i", str(src), "-af", f"aresample=48000:async=1:first_pts=0,asetnsamples=n=1600:p=0,"
           f"aselect='{expr}',asetpts=N/SR/TB", "-ac", "1", "-c:a", "pcm_s16le", str(processed))
    final = tmp_path / "final.mp4"
    args = SimpleNamespace(bgm=str(music) if with_bgm else None, volume=30, encoder="vaapi", relight=False)
    ctx = SimpleNamespace(
        args=args, main_video=src, video_dir=tmp_path, colab=None, cuts=[], speech_intervals=intervals,
        outputs=SimpleNamespace(processed_audio=processed, final=final),
        video_info=get_video_info(src), output_size=(640, 360), needs_downscale=False,
        summary=SimpleNamespace(encoder=None, video_flags=[], inline_video_qc=False),
    )
    raw.encode_final(ctx)

    assert final.is_file() and not (tmp_path / "final.part.mp4").exists()
    found = markers.find(final)
    assert not found.unpaired_flashes and len(found.pairs) >= 35
    assert np.abs(found.offsets).max() < 0.012, f"A/V offset {np.abs(found.offsets).max() * 1000:.1f} ms"
    assert found.offsets.max() - found.offsets.min() < 0.004
    stamp = C.encode_stamp("x", final, relight_requested=False)
    assert stamp.status == PASS and stamp.data["relit"] == "0" and stamp.data["bgm"] == str(int(with_bgm))
    assert C.encode_stamp("x", final, relight_requested=True).status == FAIL
    for check in (C.av_duration("x", final), C.keyframes("x", final), C.frame_rate("x", final, FPS),
                  C.stream_integrity("x", final), C.voice_level("x", final, processed), C.true_peak("x", final)):
        assert check.status == PASS, f"{check.check}: {check.detail}"


def test_every_aac_encode_turns_tns_off():
    """Static guard (A12): ffmpeg 9.1's AAC encoder with TNS (its default) blows up single frames into loud pops."""
    bad = []
    for path in [*REPO.rglob("*.py"), *REPO.rglob("*.sh")]:
        rel = path.relative_to(REPO)
        if rel.parts[0] in ("tests", "app", "qc", "site") or any(p.startswith(".") or p == "node_modules" for p in rel.parts):
            continue
        for i, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
            if re.search(r"-c:a['\"]?,? ['\"]?aac\b", line) and "aac_tns" not in line:
                bad.append(f"{rel}:{i}")
    assert not bad, f"add -aac_tns 0: {bad}"
