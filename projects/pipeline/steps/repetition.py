"""The repetition step: find passages that repeat something said earlier, from trimmed.srt."""

import json

from shared.commands import python_module
from video_editing.utils import print_warning

from projects.pipeline.common import PipelineError, is_valid_file, run_command
from projects.pipeline.context import PipelineContext
from projects.pipeline.runner import Decision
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


def repetition_skip_check(ctx: PipelineContext, force_reason: str | None) -> Decision:
    if ctx.args.skip_review:
        return Decision.skipped("skipped via --skip-review")
    if force_reason:
        return Decision.run(force_reason)
    report_path, srt = ctx.outputs.repetition, ctx.outputs.trimmed_srt
    # Checked again when the step's turn comes (after the metadata step has rewritten trimmed.srt),
    # so a fresh transcription is always reviewed.
    if not (is_valid_file(report_path) and srt.exists()):
        return Decision.run()
    if report_path.stat().st_mtime < srt.stat().st_mtime:
        return Decision.run("trimmed.srt is newer than repetition.json")
    if load_repetition_report(ctx) is None:
        return Decision.run(f"{report_path.name} is unreadable")
    return Decision.up_to_date(f"already complete -> {report_path.name}")


def restore_repetition(ctx: PipelineContext) -> None:
    """Put the earlier run's flags into this run's summary when the step is skipped."""
    report = load_repetition_report(ctx) if not ctx.args.skip_review else None
    if report is not None:
        apply_report(ctx, report, note="from an earlier run (trimmed.srt unchanged)")


def review_repetition(ctx: PipelineContext) -> None:
    srt = ctx.outputs.trimmed_srt
    if not is_valid_file(srt):
        raise PipelineError(f"trimmed.srt missing at '{srt}' (the metadata step makes it)")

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
