"""Generate metadata.json (LLM title, description, etc.) from a transcript of the cut."""

from shared.commands import python_module
from video_editing.insert_clip import shift_points
from projects.pipeline.common import require_output, run_command
from projects.pipeline.context import PipelineContext
from projects.pipeline.steps.raw import speech_joins
from projects.pipeline.steps.transcribe import transcribe_to


def create_metadata(ctx: PipelineContext) -> None:
    # Every generator (description, tweet, timestamps) reads trimmed.srt, the
    # captions of final.mp4, so cut takes and silences never reach the LLM.
    # It transcribes processed-audio.wav: final.mp4's voice track on the same
    # timeline (the encode step maps it from 0 and cuts at the same length), minus any BGM.
    # So this step needs no video and starts as soon as the audio is processed,
    # overlapping the encode.
    # Re-transcribed on every run: a trimmed.srt left by an earlier run would
    # describe an older cut of the video.
    trimmed_srt = ctx.outputs.trimmed_srt
    transcribe_to(ctx, ctx.outputs.processed_audio, trimmed_srt, cut_points=shift_points(ctx.video_dir, speech_joins(ctx)))

    cmd = python_module(ctx.scripts.auto_create_metadata, str(trimmed_srt))
    if ctx.args.title:
        cmd += ["--title", ctx.args.title]
    run_command(cmd, label="auto_create_metadata.py")
    require_output(ctx.outputs.metadata)
