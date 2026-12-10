"""Groq Cloud transcription into captions (used by the metadata step)."""

import json
from pathlib import Path

from shared.commands import python_module
from projects.pipeline.common import part_path, promote, remove_quietly, require_output, run_command
from projects.pipeline.context import PipelineContext


def one_word_srt(srt: Path) -> Path:
    """The word-by-word captions transcribe_cloud.py writes next to ``srt``."""
    return srt.with_name(f"{srt.stem}-1word.srt")


def transcribe_to(ctx: PipelineContext, source: Path, srt: Path, cut_points: list[float] | None = None) -> None:
    """Transcribe ``source`` into ``srt`` (and its -1word.srt).

    ``cut_points`` are known pauses to split long audio at (saves a silencedetect pass).
    Both are written under .part names and renamed only when complete, so an
    interrupted run never leaves truncated captions behind.
    """
    partial = part_path(srt)
    cuts_file = srt.with_name(f".{srt.stem}.cut-points.json")
    try:
        cmd = python_module(ctx.scripts.transcribe_cloud, str(source), "--output", str(partial))
        if cut_points:
            cuts_file.write_text(json.dumps([round(t, 3) for t in cut_points]))
            cmd += ["--cut-points", str(cuts_file)]
        run_command(cmd, label="transcribe_cloud.py")
        if one_word_srt(partial).exists():  # only written when the transcript has word timings
            promote(one_word_srt(partial), one_word_srt(srt))
        promote(partial, srt)
    finally:
        remove_quietly(partial)
        remove_quietly(one_word_srt(partial))
        remove_quietly(cuts_file)

