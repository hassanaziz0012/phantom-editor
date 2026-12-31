"""The render QC's problems reach summary.md: on 2026-12-30 they were only printed, and nobody saw them (A2b)."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from projects.pipeline import summary as S
from projects.pipeline.common import PipelineError
from projects.pipeline.steps import audio, verify
from qc import suite
from qc.checks import FAIL, PASS, WARN, Result
from tests.conftest import speechlike, write_wav


@pytest.mark.parametrize("problems, expected", [
    (None, "not run this time"), ([], "none"), (["FAIL audio.gating: 250x a minute"], "- FAIL audio.gating: 250x a minute")])
def test_summary_has_a_qc_section(tmp_path, problems, expected):
    s = S.RunSummary("t", "raw.mp4", "", "1920x1080", 30.0)
    s.qc_problems = problems
    text = S.write_summary(s, 7, 8, tmp_path).read_text()
    assert text.split("## QC\n")[1].split("\n\n## ")[0].startswith(expected)


def test_verify_records_failures_first(tmp_path, monkeypatch):
    final = tmp_path / "final.mp4"
    final.write_bytes(b"x")
    monkeypatch.setattr(verify, "require_output", lambda p: None)
    monkeypatch.setattr(verify, "check_encode_integrity", lambda p: (True, "fine"))
    monkeypatch.setattr(suite, "run_project", lambda *a, **k: {
        "final": [Result("final.fps", WARN, "25 fps", ()), Result("final.x", PASS, "ok", ())],
        "audio": [Result("audio.gating", FAIL, "250x a minute", ("A2b",))]})
    ctx = SimpleNamespace(outputs=SimpleNamespace(final=final), video_dir=tmp_path, summary=S.RunSummary("t", "raw.mp4", "", "1920x1080", 30.0))
    verify.verify_final(ctx)
    assert ctx.summary.qc_problems == ["FAIL audio.gating: 250x a minute", "WARN final.fps: 25 fps"]
    assert not ctx.summary.encode_integrity_ok


def _audio_ctx(tmp_path, crackly: bool):
    """A project whose process_audio.sh is a stub that writes a clean voice, or one gated like the A2b bug."""
    raw, made = tmp_path / "raw-audio.wav", tmp_path / "made.wav"
    x = speechlike(20, seed=3) + 0.002 * np.random.default_rng(1).standard_normal(20 * 48000).astype(np.float32)
    write_wav(raw, x * 0.1)
    if crackly:
        x = x.copy()
        for i in range(0, len(x), 9600):   # 40 ms of digital silence, 5 times a second
            x[i:i + 1920] = 0
    write_wav(made, x)
    script = tmp_path / "process_audio.sh"
    script.write_text(f'cp "{made}" "$3"\n')   # --pipeline-mode --output-file <out> <in>
    outputs = SimpleNamespace(raw_audio=raw, processed_audio=tmp_path / "processed-audio.wav")
    return SimpleNamespace(outputs=outputs, scripts=SimpleNamespace(process_audio=script),
                           summary=S.RunSummary("t", "raw.mp4", "", "1920x1080", 30.0))


def test_audio_step_accepts_a_clean_voice(tmp_path):
    ctx = _audio_ctx(tmp_path, crackly=False)
    audio.process_audio(ctx)
    assert ctx.outputs.processed_audio.is_file()
    audio.audio_skipped(ctx)


def test_audio_step_stops_on_a_crackling_voice(tmp_path):
    ctx = _audio_ctx(tmp_path, crackly=True)
    with pytest.raises(PipelineError, match="crackles"):
        audio.process_audio(ctx)
    assert not ctx.outputs.processed_audio.exists() and not list(tmp_path.glob("*.part.*"))
    assert ctx.summary.qc_problems[0].startswith("FAIL audio.gating")
    (tmp_path / "made.wav").rename(ctx.outputs.processed_audio)   # one made before the fix: the skipped step stops too
    with pytest.raises(PipelineError, match="-f"):
        audio.audio_skipped(ctx)
