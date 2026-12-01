"""Step 8: find passages that repeat something said earlier, from trimmed.srt."""

import json

from shared.commands import python_module
from video_editing.utils import print_warning

from projects.pipeline.common import PipelineError, is_valid_file, run_command
from projects.pipeline.context import PipelineContext
from projects.pipeline.summary import RepetitionFlag


def load_repetition_report(ctx: PipelineContext) -> dict | None:
    try:
        return json.loads(ctx.outputs.repetition.read_text())
    except (OSError, ValueError):
        return None


def apply_report(ctx: PipelineContext, report: dict, note: str = "") -> None:
    """Copy repetition.json's flags (and why they may be incomplete) into the run summary."""
    ctx.summary.repetition_flags = [RepetitionFlag.from_json(item) for item in report.get("flags", [])]
    notes = [note] if note else []
    if report.get("judge_error"):
        notes.append(f"the Claude judge failed, flags are unjudged candidates ({report['judge_error'][:200]})")
    if (report.get("candidates") or {}).get("embedding_error"):
        notes.append("the Gemini embedding layer failed, paraphrased repeats may be missing")
    ctx.summary.repetition_note = "; ".join(notes)


def repetition_skip_reason(ctx: PipelineContext, force: bool) -> str | None:
    if ctx.args.skip_review:
        return "skipped via --skip-review"
    report_path, srt = ctx.outputs.repetition, ctx.outputs.trimmed_srt
    # Checked again when the step's turn comes (after Step 7 has rewritten trimmed.srt),
    # so a fresh transcription is always reviewed.
    if (not force and is_valid_file(report_path) and srt.exists()
            and report_path.stat().st_mtime >= srt.stat().st_mtime):
        report = load_repetition_report(ctx)
        if report is not None:
            apply_report(ctx, report, note="from an earlier run (trimmed.srt unchanged)")
            return f"already complete -> {report_path.name}"
    return None


def review_repetition(ctx: PipelineContext) -> None:
    srt = ctx.outputs.trimmed_srt
    if not is_valid_file(srt):
        raise PipelineError(f"trimmed.srt missing at '{srt}' (Step 7 makes it)")

    # The script already survives embedding and judge failures; anything worse costs
    # only these flags, never the run, since final.mp4 and metadata are done by now.
    try:
        run_command(
            python_module(ctx.scripts.repetition_review, str(srt), "--json-out", str(ctx.outputs.repetition)),
            label="repetition_review.py",
        )
    except PipelineError as e:
        print_warning(f"Repetition review failed: {e}")
        ctx.summary.repetition_flags = []
        ctx.summary.repetition_note = f"repetition review crashed ({e})"
        return

    report = load_repetition_report(ctx)
    if report is None:
        ctx.summary.repetition_flags = []
        ctx.summary.repetition_note = "repetition review wrote no readable report"
        return
    apply_report(ctx, report)
