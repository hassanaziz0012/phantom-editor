"""The render QC's problems reach summary.md: on 2026-12-30 they were only printed, and nobody saw them (A2b)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from projects.pipeline import summary as S
from projects.pipeline.steps import verify
from qc import suite
from qc.checks import FAIL, PASS, WARN, Result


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
