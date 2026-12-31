"""Run summary: per-step outcomes, review flags, and the summary.md report."""

from dataclasses import dataclass, field
from pathlib import Path

from projects.pipeline.common import to_float
from projects.pipeline.cuts import format_cut
from shared.timecodes import format_timestamp

# Audio-review confidence below which a flag is called out as borderline.
BORDERLINE_CONFIDENCE = 0.25
# Video flags ending within this many seconds of the end are marked as such.
END_OF_VIDEO_MARGIN = 3.0


@dataclass
class StepRecord:
    name: str
    status: str  # "ran", "skipped" or "failed"
    duration_seconds: float


@dataclass
class AudioFlag:
    label: str
    start: float
    end: float
    confidence: float

    @classmethod
    def from_json(cls, item: dict) -> "AudioFlag":
        return cls(
            label=str(item.get("label", item.get("class", "Unknown"))),
            start=to_float(item.get("start")),
            end=to_float(item.get("end")),
            confidence=to_float(item.get("confidence")),
        )


@dataclass
class VideoFlag:
    kind: str  # "black" or "freeze"
    start: float
    end: float
    duration: float

    @classmethod
    def from_json(cls, kind: str, item: dict) -> "VideoFlag":
        return cls(
            kind=kind,
            start=to_float(item.get("start")),
            end=to_float(item.get("end")),
            duration=to_float(item.get("duration")),
        )


@dataclass
class RepetitionFlag:
    start: float
    end: float
    action: str  # "cut", "tighten", or "check" when the judge didn't run
    reason: str
    quote: str
    original_start: float | None = None
    original_end: float | None = None

    @classmethod
    def from_json(cls, item: dict) -> "RepetitionFlag":
        has_original = "original_start" in item
        return cls(
            start=to_float(item.get("start")),
            end=to_float(item.get("end")),
            action=str(item.get("action", "check")),
            reason=str(item.get("reason", "")),
            quote=str(item.get("quote", "")),
            original_start=to_float(item.get("original_start")) if has_original else None,
            original_end=to_float(item.get("original_end")) if has_original else None,
        )


@dataclass
class RunSummary:
    project_title: str
    raw_input_filename: str
    bgm_track: str | None
    resolution: str  # e.g. "1920x1080"
    fps: float
    final_duration: float = 0.0
    # Ranges removed via cuts.txt.
    cuts: list[tuple[float, float]] = field(default_factory=list)
    # Keyed by step number so the report keeps pipeline order even though the
    # background steps finish out of order.
    steps: dict[int, StepRecord] = field(default_factory=dict)
    audio_flags: list[AudioFlag] = field(default_factory=list)
    video_flags: list[VideoFlag] = field(default_factory=list)
    # The repetition step: passages that repeat something said earlier (from repetition.json).
    repetition_flags: list[RepetitionFlag] = field(default_factory=list)
    # Why the repetition flags are incomplete (judge or embeddings failed, or a
    # skipped step reusing an earlier repetition.json); empty when all went well.
    repetition_note: str = ""
    # Set when a skipped review step reports the flags of an earlier review of the same final.mp4.
    review_note: str = ""
    # True when the encode step already ran black-screen detection inline, so the review step
    # does not need the standalone video inspector.
    inline_video_qc: bool = False
    # False when the verify step found final.mp4 truncated or stuck on one frame.
    encode_integrity_ok: bool = True
    # The verify step's render QC failures and warnings ("FAIL check: detail"); None when it didn't run this time.
    qc_problems: list[str] | None = None
    # Which encoder made final.mp4 on this run (empty when the encode step was skipped).
    encoder: str = ""
    output_files: list[str] = field(default_factory=list)
    total_execution_time: float = 0.0

    def record_step(self, index: int, name: str, status: str, duration_seconds: float) -> None:
        self.steps[index] = StepRecord(name, status, duration_seconds)

    def ordered_steps(self) -> list[StepRecord]:
        return [self.steps[i] for i in sorted(self.steps)]


def format_duration(seconds: float) -> str:
    """Format a duration as '9.9s', '2m52s' or '1h02m52s'."""
    seconds = max(0.0, seconds)
    if seconds < 60:
        return f"{seconds:.1f}s"
    hours, remainder = divmod(int(round(seconds)), 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h{minutes:02d}m{secs:02d}s"
    return f"{minutes}m{secs:02d}s"


def _review_lines(summary: RunSummary) -> list[str]:
    lines = []
    for flag in summary.audio_flags:
        conf = f"conf {flag.confidence:.2f}"
        if flag.confidence < BORDERLINE_CONFIDENCE:
            conf += ", borderline"
        lines.append(f"- Audio: {flag.label} @ {format_timestamp(flag.start)}-{format_timestamp(flag.end)} ({conf})")
    for flag in summary.video_flags:
        at_end = ""
        if summary.final_duration > 0 and flag.end >= summary.final_duration - END_OF_VIDEO_MARGIN:
            at_end = " (at end of video)"
        lines.append(
            f"- Video: {flag.kind} @ {format_timestamp(flag.start)}-{format_timestamp(flag.end)} "
            f"({flag.duration:.1f}s){at_end}"
        )
    return lines


def _repetition_lines(summary: RunSummary) -> list[str]:
    lines = []
    for flag in summary.repetition_flags:
        line = f"- {format_timestamp(flag.start)}-{format_timestamp(flag.end)}"
        if flag.original_start is not None:
            line += f" repeats {format_timestamp(flag.original_start)}-{format_timestamp(flag.original_end)}"
        line += f" [{flag.action}]"
        if flag.reason:
            line += f": {flag.reason}"
        if flag.quote:
            line += f' ("{flag.quote}")'
        lines.append(line)
    return lines


def write_summary(summary: RunSummary, review_step_index: int, repetition_step_index: int, output_dir: Path) -> Path:
    """Write summary.md for the run and return its path."""
    fps = summary.fps
    fps_str = f"{int(fps)}" if fps.is_integer() else f"{fps:g}"

    ran, skipped, timing = [], [], []
    for step in summary.ordered_steps():
        if step.status == "ran":
            ran.append(step.name)
            timing.append(f"{step.name} {format_duration(step.duration_seconds)}")
        elif step.status == "failed":
            ran.append(f"{step.name} (failed)")
            timing.append(f"{step.name} failed")
        else:
            skipped.append(step.name)
    timing.append(f"total {format_duration(summary.total_execution_time)}")

    steps_line = f"Steps: {', '.join(ran)}"
    if skipped:
        steps_line += f" (skipped: {', '.join(skipped)})"

    review_step = summary.steps.get(review_step_index)
    if review_step is None or review_step.status == "failed" or (
        review_step.status == "skipped" and not summary.review_note
    ):
        review_body = "review not run"
    else:
        review_body = "\n".join(_review_lines(summary)) or "none"
        if summary.review_note:
            review_body = f"Note: {summary.review_note}\n{review_body}"

    repetition_step = summary.steps.get(repetition_step_index)
    if repetition_step is None or repetition_step.status == "failed" or (
        repetition_step.status == "skipped" and not summary.repetition_note
    ):
        repetition_body = "repetition review not run"
    else:
        repetition_body = "\n".join(_repetition_lines(summary)) or "none"
        if summary.repetition_note:
            repetition_body = f"Note: {summary.repetition_note}\n{repetition_body}"

    if summary.qc_problems is None:
        qc_body = "not run this time (see `phantom qc check`)"
    else:
        qc_body = "\n".join(f"- {p}" for p in summary.qc_problems) or "none"

    cuts_line = ""
    if summary.cuts:
        cuts_line = f"Cuts (cuts.txt): {', '.join(format_cut(c) for c in summary.cuts)}\n"

    encoder_line = f"Encoder: {summary.encoder}\n" if summary.encoder else ""

    md = f"""# phantom pipeline: {summary.project_title}
BGM: {summary.bgm_track or "none"}
Input: {summary.raw_input_filename} ({summary.resolution}, {fps_str}fps) -> final.mp4 ({format_timestamp(summary.final_duration)})
{encoder_line}{cuts_line}{steps_line}

## QC
{qc_body}

## Review flags
{review_body}

## Repetition flags
{repetition_body}

## Timing
{" | ".join(timing)}

## Outputs
{", ".join(summary.output_files)}
"""
    summary_path = output_dir / "summary.md"
    summary_path.write_text(md)
    return summary_path
