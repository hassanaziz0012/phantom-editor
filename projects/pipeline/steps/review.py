"""Automated review: the audio review of processed-audio.wav (PANNs) and the video review of final.mp4.

The audio review only reads processed-audio.wav, so it is its own step: with
the iGPU or Colab encoder it runs in the background, alongside the encode.
"""

import json
import os
import tempfile
from dataclasses import asdict

from shared.commands import python_module
from video_editing.utils import print_info, print_success

from projects.pipeline.common import remove_quietly, require_output, run_command
from projects.pipeline.context import PipelineContext
from projects.pipeline.runner import Decision
from projects.pipeline.summary import AudioFlag, VideoFlag


def run_review_script(module: str, script_args: list[str]) -> object:
    """Run a review script that writes its findings to ``--json-out`` and parse them.

    Returns None when the script wrote no readable JSON, so a malformed report
    only costs the flags it would have contributed.
    """
    fd, json_path = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    try:
        run_command(python_module(module, *script_args, "--json-out", json_path), label=module)
        try:
            with open(json_path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return None
    finally:
        remove_quietly(json_path)


def review_skip_check(ctx: PipelineContext, force_reason: str | None) -> Decision | None:
    """--skip-review skips it; otherwise the default rule: it runs unless this
    final.mp4 was already reviewed (its record in .pipeline-state.json)."""
    if ctx.args.skip_review:
        return Decision.skipped("skipped via --skip-review")
    return None


def restore_review(ctx: PipelineContext) -> None:
    """Put the video flags of the earlier review of this final.mp4 into this run's summary."""
    record = ctx.state.get("review") or {}
    flags = record.get("flags")
    if ctx.args.skip_review or not isinstance(flags, dict):
        return
    ctx.summary.video_flags = [VideoFlag(**item) for item in flags.get("video", [])]
    ctx.summary.review_note = "from an earlier run (final.mp4 unchanged)"


def restore_audio_review(ctx: PipelineContext) -> None:
    """Put the flags of the earlier audio review of this processed-audio.wav into this run's summary."""
    record = ctx.state.get("audio_review") or {}
    flags = record.get("flags")
    if ctx.args.skip_review or not isinstance(flags, list):
        return
    ctx.summary.audio_flags = [AudioFlag(**item) for item in flags]
    ctx.summary.review_note = ctx.summary.review_note or "audio flags from an earlier run (audio unchanged)"


def audio_review(ctx: PipelineContext) -> None:
    print_info(f"Running audio review on '{ctx.outputs.processed_audio.name}'...")
    audio_data = run_review_script(
        ctx.scripts.audio_review, [str(ctx.outputs.processed_audio), "--hop-sec", "1.0"]
    )
    ctx.summary.audio_flags = [AudioFlag.from_json(item) for item in audio_data or []]
    # Kept in the step's state record, so a skipped review still reports them.
    ctx.step_data["audio_review"] = {"flags": [asdict(flag) for flag in ctx.summary.audio_flags]}


def review(ctx: PipelineContext) -> None:
    final = ctx.outputs.final
    require_output(final)

    if ctx.summary.inline_video_qc:
        # The encode step already ran blackdetect while encoding.
        print_success("Video inspector not needed: black frames were checked during the encode.")
    else:
        print_info(f"Running video quality inspector on '{final.name}'...")
        video_data = run_review_script(ctx.scripts.video_inspector, [str(final)]) or {}
        for kind, key in (("black", "black_glitches"), ("freeze", "freeze_glitches")):
            ctx.summary.video_flags += [VideoFlag.from_json(kind, item) for item in video_data.get(key, [])]

    # Kept in the step's state record, so a skipped review still reports them.
    ctx.step_data["review"] = {"flags": {"video": [asdict(flag) for flag in ctx.summary.video_flags]}}
