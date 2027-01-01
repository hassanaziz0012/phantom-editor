"""The pipeline's step list."""

from video_editing.insert_clip import CLIPS, holds_clips

from projects.pipeline.common import is_valid_file
from projects.pipeline.context import PipelineContext
from projects.pipeline.runner import Decision, Step
from projects.pipeline.steps import raw
from projects.pipeline.steps.audio import audio_skipped, process_audio, processed_audio_legacy_complete
from projects.pipeline.steps.metadata import create_metadata
from projects.pipeline.steps.repetition import repetition_skip_check, restore_repetition, review_repetition
from projects.pipeline.steps.review import (
    audio_review, restore_audio_review, restore_review, review, review_skip_check,
)
from projects.pipeline.steps.verify import verify_final


def step_index(steps: list[Step], key: str) -> int:
    """The number of the step with ``key`` (step numbers follow the run order, which depends on the encoder)."""
    return next(step.index for step in steps if step.key == key)


def build_steps(ctx: PipelineContext) -> list[Step]:
    """Steps in execution order (and numbered in that order).

    The metadata step transcribes processed-audio.wav (final.mp4's voice track),
    so it starts in the background as soon as the audio is processed and its
    transcription and LLM calls overlap the encode. The repetition review reads
    its trimmed.srt, so it waits for it.

    The audio review only reads processed-audio.wav too. With the iGPU or Colab
    encoder the CPU is mostly free during the encode, so it runs alongside it in
    the background; under x264 it waits for the encode, which would fight it for
    the CPU.
    """
    args = ctx.args
    overlap_audio_review = args.encoder != "local"

    def due(key: str) -> bool:
        """Whether that step runs for a reason of its own."""
        return not steps[step_index(steps, key) - 1].decide(ctx, None).skip

    def speech_check(ctx: PipelineContext, force_reason: str | None) -> Decision | None:
        """Only the audio step reads raw-audio.wav, so a finished project can do without (--clean-intermediates)."""
        record = ctx.state.get("speech")
        if (force_reason is None and record is not None and record.get("inputs") == raw.speech_inputs(ctx)
                and not is_valid_file(ctx.outputs.raw_audio) and not due("audio")):
            return Decision.up_to_date(f"already complete -> {ctx.outputs.processed_audio.name}")
        return None

    # A new final.mp4 is cut from the recording, so it doesn't have the clips of `phantom edit insert-clip`.
    def audio_check(ctx: PipelineContext, force_reason: str | None) -> Decision | None:
        if force_reason is None and holds_clips(ctx.video_dir) and due("encode"):
            return Decision.run(f"{ctx.outputs.processed_audio.name} has an inserted clip in it")
        return None

    def metadata_check(ctx: PipelineContext, force_reason: str | None) -> Decision | None:
        if force_reason is None and (ctx.video_dir / CLIPS).exists() and due("encode"):
            return Decision.run("the captions and chapters leave room for an inserted clip")
        return None

    speech = dict(
        key="speech", name="Speech Extraction", title="Speech Extraction (Silero VAD + Audio-Only Trim)",
        description="Extract speech (Silero VAD) -> raw-audio.wav",
        run=raw.extract_speech, outputs=lambda o: (o.raw_audio,), inputs=raw.speech_inputs,
        skip_check=speech_check, legacy_complete=raw.speech_legacy_complete, on_skip=raw.speech_skipped,
    )
    audio = dict(
        key="audio", name="Audio Processing", title="Process Audio (DeepFilterNet + Normalize)",
        description="Process audio (DeepFilterNet + normalize) -> processed-audio.wav",
        run=process_audio, outputs=lambda o: (o.processed_audio,), skip_check=audio_check,
        legacy_complete=processed_audio_legacy_complete, on_skip=audio_skipped,
    )
    metadata = dict(
        key="metadata", name="Auto Create Metadata", title="Generate Project Metadata",
        description="Transcribe processed audio + generate project metadata -> metadata.json",
        run=create_metadata, outputs=lambda o: (o.metadata,), skip_check=metadata_check, legacy_complete=lambda ctx: True,
        invalidates_downstream=False, background=True, affected_by=("speech",),
    )
    audio_rev = dict(
        key="audio_review", name="Audio Review", title="Review Processed Audio (audio_review.py)",
        description="Review processed audio for noises (audio_review.py)",
        run=audio_review, skip_check=review_skip_check, on_skip=restore_audio_review,
        invalidates_downstream=False, background=overlap_audio_review, affected_by=("speech", "audio"),
    )
    encode = dict(
        key="encode", name="Final Encode & Multiplex", title="Final Encode & Multiplex (Single Pass)",
        description=f"Encode video + processed audio{' + BGM' if args.bgm else ''} -> final.mp4",
        run=raw.encode_final, outputs=lambda o: (o.final,), inputs=raw.encode_inputs,
        # An old final.mp4 (no state record) can't prove it was relit, so --relight always re-encodes it
        # (render-issues E1: --relight was skipped because final.mp4 already existed).
        legacy_complete=lambda ctx: not getattr(ctx.args, "relight", False),
    )
    verify = dict(
        key="verify", name="Verify Final", title="Verify Final Output",
        description="Verify final output (encode integrity)",
        run=verify_final, skip_check=lambda ctx, force_reason: Decision.run(), invalidates_downstream=False,
    )
    video_rev = dict(
        key="review", name="Video Review", title="Review Final Video (Video Inspection)",
        description="Review final video (video_inspector.py, unless the encode already checked it)",
        run=review, skip_check=review_skip_check, on_skip=restore_review, invalidates_downstream=False,
        waits_for=("audio_review",),
    )
    repetition = dict(
        key="repetition", name="Repetition Review", title="Review Transcript for Repetition",
        description="Find repeated passages in trimmed.srt (phrases + Gemini + Claude) -> repetition.json",
        run=review_repetition, skip_check=repetition_skip_check, on_skip=restore_repetition,
        invalidates_downstream=False, waits_for=("metadata",),
    )

    if overlap_audio_review:
        order = [speech, audio, metadata, audio_rev, encode, verify, video_rev, repetition]
    else:
        order = [speech, audio, metadata, encode, verify, audio_rev, video_rev, repetition]
    index = {spec["key"]: i for i, spec in enumerate(order, start=1)}
    steps = []
    for i, spec in enumerate(order, start=1):
        spec = dict(spec)
        if spec.get("affected_by") is not None:
            spec["affected_by"] = tuple(index[key] for key in spec["affected_by"])
        spec["waits_for"] = tuple(index[key] for key in spec.get("waits_for", ()))
        steps.append(Step(index=i, **spec))
    return steps
