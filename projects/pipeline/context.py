"""State shared by every step of one pipeline run."""

import argparse
import importlib.util
from dataclasses import dataclass, field
from pathlib import Path

from video_editing.utils import VideoInfo

from shared.paths import REPO_ROOT
from projects.pipeline.colab import ColabEncoder
from projects.pipeline.common import PipelineError
from projects.pipeline.state import PipelineState
from projects.pipeline.summary import RunSummary

# Output size of the final encode: recordings above it are downscaled, never upscaled.
TARGET_SIZE = (1920, 1080)


@dataclass(frozen=True)
class Outputs:
    """Files the pipeline produces inside the project directory."""

    srt: Path
    srt_1word: Path
    # Captions of final.mp4 (silences and cuts removed), for the metadata step.
    trimmed_srt: Path
    # Trimmed speech audio (Step 2), cleaned up into processed_audio by Step 3.
    raw_audio: Path
    processed_audio: Path
    final: Path
    metadata: Path
    # Step 8's repetition review of trimmed.srt.
    repetition: Path

    @classmethod
    def for_project(cls, main_video: Path, video_dir: Path) -> "Outputs":
        stem = main_video.stem
        return cls(
            srt=video_dir / f"{stem}.srt",
            srt_1word=video_dir / f"{stem}-1word.srt",
            trimmed_srt=video_dir / "trimmed.srt",
            raw_audio=video_dir / "raw-audio.wav",
            processed_audio=video_dir / "processed-audio.wav",
            # Always MP4: the H.264/AAC encode can't go in e.g. a .webm.
            final=video_dir / "final.mp4",
            metadata=video_dir / "metadata.json",
            repetition=video_dir / "repetition.json",
        )


@dataclass(frozen=True)
class Scripts:
    """External scripts the steps shell out to: shell scripts by path, Python by module name."""

    transcribe_cloud: str
    process_audio: Path
    auto_create_metadata: str
    audio_review: str
    video_inspector: str
    repetition_review: str

    @classmethod
    def locate(cls) -> "Scripts":
        scripts = cls(
            transcribe_cloud="video_editing.transcribe_cloud",
            process_audio=REPO_ROOT / "audio_processing" / "process_audio.sh",
            auto_create_metadata="metadata.auto_create_metadata",
            audio_review="review.audio_review",
            video_inspector="review.video_inspector",
            repetition_review="review.repetition_review",
        )
        for script in vars(scripts).values():
            found = script.is_file() if isinstance(script, Path) else importlib.util.find_spec(script) is not None
            if not found:
                raise PipelineError(f"Required pipeline script not found: '{script}'")
        return scripts


@dataclass
class PipelineContext:
    args: argparse.Namespace
    main_video: Path
    video_dir: Path
    video_info: VideoInfo
    outputs: Outputs
    scripts: Scripts
    summary: RunSummary
    state: PipelineState
    # Why every remaining step must run: set once a step really runs (its
    # outputs changed, so later steps' inputs did too). Seeded from --force.
    force_reason: str | None = None
    # Extra data a running step wants kept in its .pipeline-state.json record.
    step_data: dict[str, dict] = field(default_factory=dict)
    # Speech intervals detected in Step 2, reused by the Step 4 encode.
    speech_intervals: list[tuple[float, float]] | None = None
    # The project's cuts.txt (if any) and the ranges it removes.
    cuts_file: Path | None = None
    cuts: list[tuple[float, float]] = field(default_factory=list)
    # Set with --encoder colab when Step 4 will run: the T4 session that encodes it.
    colab: ColabEncoder | None = None

    @property
    def needs_downscale(self) -> bool:
        return self.video_info.width > TARGET_SIZE[0] or self.video_info.height > TARGET_SIZE[1]

    @property
    def output_size(self) -> tuple[int, int]:
        return TARGET_SIZE if self.needs_downscale else (self.video_info.width, self.video_info.height)
