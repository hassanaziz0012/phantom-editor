"""Step 6: generate metadata.json (LLM title, description, etc.)."""

from shared.commands import python_module
from projects.pipeline.common import require_output, run_command
from projects.pipeline.context import PipelineContext
from projects.pipeline.steps.transcribe import transcribe_to


def create_metadata(ctx: PipelineContext) -> None:
    # Every generator (description, tweet, timestamps) reads trimmed.srt, the
    # captions of final.mp4, so cut takes and silences never reach the LLM.
    # Re-transcribed on every run: a trimmed.srt left by an earlier run would
    # describe an older cut of the video.
    trimmed_srt = ctx.outputs.trimmed_srt
    transcribe_to(ctx, ctx.outputs.final, trimmed_srt)

    cmd = python_module(ctx.scripts.auto_create_metadata, str(trimmed_srt))
    if ctx.args.title:
        cmd += ["--title", ctx.args.title]
    run_command(cmd, label="auto_create_metadata.py")
    require_output(ctx.outputs.metadata)
