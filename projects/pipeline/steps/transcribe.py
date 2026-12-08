"""Step 1: transcribe the main video with Groq Cloud."""

from pathlib import Path

from shared.commands import python_module
from projects.pipeline.common import part_path, promote, remove_quietly, require_output, run_command
from projects.pipeline.context import PipelineContext


def one_word_srt(srt: Path) -> Path:
    """The word-by-word captions transcribe_cloud.py writes next to ``srt``."""
    return srt.with_name(f"{srt.stem}-1word.srt")


def transcribe_to(ctx: PipelineContext, source: Path, srt: Path) -> None:
    """Transcribe ``source`` into ``srt`` (and its -1word.srt).

    Both are written under .part names and renamed only when complete, so an
    interrupted run never leaves truncated captions behind.
    """
    partial = part_path(srt)
    try:
        run_command(
            python_module(ctx.scripts.transcribe_cloud, str(source), "--output", str(partial)),
            label="transcribe_cloud.py",
        )
        if one_word_srt(partial).exists():  # only written when the transcript has word timings
            promote(one_word_srt(partial), one_word_srt(srt))
        promote(partial, srt)
    finally:
        remove_quietly(partial)
        remove_quietly(one_word_srt(partial))


def transcribe(ctx: PipelineContext) -> None:
    transcribe_to(ctx, ctx.main_video, ctx.outputs.srt)
    require_output(ctx.outputs.srt_1word)
