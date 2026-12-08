"""The pipeline's step list."""

from projects.pipeline.context import PipelineContext
from projects.pipeline.runner import Decision, Step
from projects.pipeline.steps import raw
from projects.pipeline.steps.audio import process_audio, processed_audio_legacy_complete
from projects.pipeline.steps.metadata import create_metadata
from projects.pipeline.steps.repetition import repetition_skip_check, restore_repetition, review_repetition
from projects.pipeline.steps.review import restore_review, review, review_skip_check
from projects.pipeline.steps.transcribe import transcribe
from projects.pipeline.steps.verify import verify_final

ENCODE_STEP = 4
METADATA_STEP = 6
REVIEW_STEP = 7
REPETITION_STEP = 8


def build_steps(ctx: PipelineContext) -> list[Step]:
    """Steps in execution order (and numbered in that order).

    Step 6 (metadata) only needs final.mp4 (which it transcribes into
    trimmed.srt), so it starts in the background and its transcription and LLM
    calls overlap the Step 7 review. Step 1 also runs in the background: nothing
    before the metadata step needs it. Step 8 (repetition review) reads
    trimmed.srt, so it waits for Step 6.
    """
    args = ctx.args
    return [
        Step(
            1, "transcribe", "Transcription", "Transcribe Video (Groq Cloud)",
            "Transcribe via Groq cloud -> captions .srt",
            transcribe, outputs=lambda o: (o.srt_1word, o.srt), inputs=raw.raw_inputs,
            background=True, invalidates_downstream=False, legacy_complete=lambda ctx: True,
        ),
        Step(
            2, "speech", "Speech Extraction", "Speech Extraction (Silero VAD + Audio-Only Trim)",
            "Extract speech (Silero VAD) -> raw-audio.wav",
            raw.extract_speech, outputs=lambda o: (o.raw_audio,), inputs=raw.speech_inputs,
            legacy_complete=raw.speech_legacy_complete,
        ),
        Step(
            3, "audio", "Audio Processing", "Process Audio (DeepFilterNet + Normalize)",
            "Process audio (DeepFilterNet + normalize) -> processed-audio.wav",
            process_audio, outputs=lambda o: (o.processed_audio,),
            legacy_complete=processed_audio_legacy_complete,
        ),
        Step(
            ENCODE_STEP, "encode", "Final Encode & Multiplex", "Final Encode & Multiplex (Single Pass)",
            f"Encode video + processed audio{' + BGM' if args.bgm else ''} -> final.mp4",
            raw.encode_final, outputs=lambda o: (o.final,), inputs=raw.encode_inputs,
            legacy_complete=lambda ctx: True,
        ),
        Step(
            5, "verify", "Verify Final", "Verify Final Output",
            "Verify final output (encode integrity)",
            verify_final, skip_check=lambda ctx, force_reason: Decision.run(), invalidates_downstream=False,
        ),
        Step(
            METADATA_STEP, "metadata", "Auto Create Metadata", "Generate Project Metadata",
            "Transcribe final video + generate project metadata -> metadata.json",
            create_metadata, outputs=lambda o: (o.metadata,), legacy_complete=lambda ctx: True,
            invalidates_downstream=False, background=True, affected_by=(2,),
        ),
        Step(
            REVIEW_STEP, "review", "Audio & Video Review", "Review Final Video (Audio & Video Inspection)",
            "Review final video (audio_review.py + video_inspector.py)",
            review, skip_check=review_skip_check, on_skip=restore_review, invalidates_downstream=False,
        ),
        Step(
            REPETITION_STEP, "repetition", "Repetition Review", "Review Transcript for Repetition",
            "Find repeated passages in trimmed.srt (phrases + Gemini + Claude) -> repetition.json",
            review_repetition, skip_check=repetition_skip_check, on_skip=restore_repetition,
            invalidates_downstream=False, waits_for=(METADATA_STEP,),
        ),
    ]
