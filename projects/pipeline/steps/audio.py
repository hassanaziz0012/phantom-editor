"""The audio step: clean up the speech audio (DeepFilterNet + loudness normalization)."""

from pathlib import Path

from video_editing.utils import print_info, print_warning

from projects.pipeline.common import PipelineError, is_valid_file, part_path, promote, remove_quietly, run_command
from projects.pipeline.context import PipelineContext


def require_no_crackle(ctx: PipelineContext, processed: Path, advice: str) -> None:
    """Stop the run when the background of ``processed`` snaps on and off (render-issues A2b), so a crackling voice
    never reaches the encode or the B-roll."""
    from qc import checks as C
    result = C.audio_gating("audio.gating", ctx.outputs.raw_audio, processed)
    if result.status == C.FAIL:
        ctx.summary.qc_problems = [f"FAIL {result.check}: {result.detail}"]
        raise PipelineError(f"the processed voice crackles: {result.detail}. {advice}")
    (print_warning if result.status == C.WARN else print_info)(f"Crackle check: {result.status}, {result.detail}")


def audio_skipped(ctx: PipelineContext) -> None:
    """The step is up to date, but its file may be older than the crackle fix. It isn't redone on its own: that would
    re-encode final.mp4, which may be a finished B-roll film."""
    if is_valid_file(ctx.outputs.raw_audio):
        require_no_crackle(ctx, ctx.outputs.processed_audio,
                           "It was made by an older version: run again with -f (this makes final.mp4 again, without B-roll).")


def process_audio(ctx: PipelineContext) -> None:
    # Written under a .part name and renamed once complete, so an interrupted run
    # never leaves a truncated processed-audio.wav behind.
    output = ctx.outputs.processed_audio
    partial = part_path(output)
    try:
        run_command(
            ["bash", str(ctx.scripts.process_audio), "--pipeline-mode",
             "--output-file", str(partial), str(ctx.outputs.raw_audio)],
            label="process_audio.sh",
        )
        require_no_crackle(ctx, partial, "Nothing after this step ran; see docs/render-issues.md A2b.")
        promote(partial, output)
    finally:
        remove_quietly(partial)


def processed_audio_legacy_complete(ctx: PipelineContext) -> bool:
    """Before .pipeline-state.json: trust processed-audio.wav once a later final.mp4 was made from it."""
    final, audio = ctx.outputs.final, ctx.outputs.processed_audio
    return is_valid_file(final) and final.stat().st_mtime >= audio.stat().st_mtime
