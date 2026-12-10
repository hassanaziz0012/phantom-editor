"""The audio step: clean up the speech audio (DeepFilterNet + loudness normalization)."""

from projects.pipeline.common import is_valid_file, part_path, promote, remove_quietly, run_command
from projects.pipeline.context import PipelineContext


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
        promote(partial, output)
    finally:
        remove_quietly(partial)


def processed_audio_legacy_complete(ctx: PipelineContext) -> bool:
    """Before .pipeline-state.json: trust processed-audio.wav once a later final.mp4 was made from it."""
    final, audio = ctx.outputs.final, ctx.outputs.processed_audio
    return is_valid_file(final) and final.stat().st_mtime >= audio.stat().st_mtime
