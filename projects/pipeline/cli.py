"""Command-line entry point: parse arguments, show the plan, run the steps."""

import argparse
import sys
import time
from pathlib import Path

from video_editing.utils import VideoInfo, get_video_info, print_error, print_info, print_success, print_warning

from projects.pipeline.colab import ColabEncoder
from projects.pipeline.common import PipelineError, only_edit
from projects.pipeline.context import Outputs, PipelineContext, Scripts
from projects.pipeline.cuts import CUTS_FILENAME, load_cuts
from projects.pipeline.runner import Decision, PipelineRunner, plan_steps
from projects.pipeline.state import PipelineState
from projects.pipeline.status import RULE, confirm_execution, print_overview
from projects.pipeline.steps import build_steps, step_index
from projects.pipeline.summary import RunSummary, format_duration, write_summary
from shared.jsonio import read_cache
from youtube_api.video_id import video_id_or_none

# Widescreen only: anything else would need cropping or padding, which the pipeline
# won't guess. The tolerance allows rounding such as 1920x1088 or 1366x768.
ASPECT_RATIO = 16 / 9
ASPECT_TOLERANCE = 0.01


def get_main_input(args: argparse.Namespace) -> str | None:
    """Resolve the input path from ``--raw <path>`` or the positional."""
    if isinstance(args.raw, str):
        return args.raw
    return args.video


def _volume_percent(text: str) -> int:
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"--volume must be a whole number from 0 to 100, got {text!r}") from None
    if not 0 <= value <= 100:
        raise argparse.ArgumentTypeError(f"--volume must be between 0 and 100 (a percentage of the music's level), got {value}")
    return value


def parse_cli_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Full video processing pipeline for a pre-composed recording (e.g. OBS): "
                    "silence trimming, audio processing, BGM addition, encode, review and metadata "
                    "generation (with a Groq cloud transcription of the cut)."
    )
    parser.add_argument("video", nargs="?", help="Path to the raw video file.")
    # --raw <path> (or -r) is the usual way to pass the recording; the positional works too.
    parser.add_argument("--raw", "-r", dest="raw", nargs="?", const=True, help=argparse.SUPPRESS)
    parser.add_argument("--bgm", "--bgm-track", dest="bgm", help="BGM track file path or track name in BGM directory.")
    parser.add_argument("--title", "-t",
                        help="Optional custom title for the video project (default: project folder name).")
    parser.add_argument("--volume", type=_volume_percent, default=10, help="Volume percentage for BGM (0-100, default: 10).")
    parser.add_argument("-y", "--yes", action="store_true", help="Skip confirmation prompt and proceed automatically.")
    parser.add_argument("-f", "--force", action="store_true",
                        help="Force re-execution of all pipeline steps, ignoring existing step files.")
    parser.add_argument("--skip-review", action="store_true", help="Skip the review steps (audio/video inspection and repetition review).")
    parser.add_argument(
        "--encoder", choices=("vaapi", "colab", "local"),
        help="Where the encode step encodes final.mp4: 'vaapi' (this machine's Intel iGPU; the default), "
             "'colab' (free Colab T4 GPU, NVENC; the default with --relight) or 'local' (x264 on the CPU). "
             "'vaapi' falls back to x264 if the iGPU can't encode; 'colab' falls back to a local encode "
             "if the T4 is unavailable.",
    )
    parser.add_argument(
        "--relight", action="store_true",
        help="Relight the face during the encode step on the Colab T4: cleaner, brighter face and a softly dimmed, "
             "muted room (AI matte with a feathered light falloff). 1080p only; implies --encoder colab. "
             "Falls back to a plain Colab encode if the relight fails; stops with an error (no local "
             "fallback) if Colab itself is unavailable.",
    )
    parser.add_argument(
        "--clean-intermediates", action="store_true",
        help="Delete the intermediate raw-audio.wav after final.mp4 is verified.",
    )

    args = parser.parse_args()
    if args.encoder is None:
        # Uploading the raw to Colab costs more than the iGPU encode it saves; only the relight needs the T4.
        args.encoder = "colab" if args.relight else "vaapi"
    if args.relight and args.encoder != "colab":
        parser.error(f"--relight runs on the Colab T4 GPU; it can't be combined with --encoder {args.encoder}")
    if not get_main_input(args):
        print_error("Error: Input raw video file is required.")
        parser.print_help()
        sys.exit(1)
    return args


def resolve_input(args: argparse.Namespace) -> Path:
    """Return the raw video path, checking the file exists.

    A symlinked recording is not followed: everything is written next to the path that was given. Following it
    once made a test run overwrite the metadata.json (and its YouTube link) of the project the link pointed to.
    """
    given = Path(get_main_input(args))
    main_video = given.parent.resolve() / given.name
    if not main_video.is_file():
        raise PipelineError(f"Raw video file not found at '{main_video}'")
    return main_video


def check_video(main_video: Path, info: VideoInfo) -> None:
    """Refuse a recording that is unreadable or not 16:9 (it would be stretched)."""
    if info.width <= 0 or info.height <= 0 or info.duration <= 0:
        raise PipelineError(
            f"'{main_video.name}' has no readable video stream or duration "
            f"({info.width}x{info.height}, {info.duration:.1f}s); the file may be corrupt or incomplete."
        )
    ratio = info.width / info.height
    if abs(ratio / ASPECT_RATIO - 1) > ASPECT_TOLERANCE:
        raise PipelineError(
            f"'{main_video.name}' is {info.width}x{info.height} (aspect {ratio:.3f}), not 16:9. "
            "Fix the recording first (re-record, or crop/pad it to 16:9, e.g. 1920x1080); "
            "the pipeline won't stretch it."
        )


def build_context(args: argparse.Namespace) -> PipelineContext:
    main_video = resolve_input(args)
    video_dir = main_video.parent
    video_info = get_video_info(main_video)
    check_video(main_video, video_info)
    summary = RunSummary(
        project_title=args.title or video_dir.name,
        raw_input_filename=main_video.name,
        bgm_track=args.bgm,
        resolution=f"{video_info.width}x{video_info.height}",
        fps=video_info.fps,
    )
    cuts_file = video_dir / CUTS_FILENAME
    if not cuts_file.is_file():
        cuts_file = None
    else:
        summary.cuts = load_cuts(cuts_file, video_info.duration)
    return PipelineContext(
        args=args,
        main_video=main_video,
        video_dir=video_dir,
        video_info=video_info,
        outputs=Outputs.for_project(main_video, video_dir),
        scripts=Scripts.locate(),
        summary=summary,
        state=PipelineState.load(video_dir),
        force_reason="forced with -f/--force" if args.force else None,
        cuts_file=cuts_file,
        cuts=summary.cuts,
    )


def check_not_finished(ctx: PipelineContext, encode: Decision) -> None:
    """Refuse to encode over a video that's done, unless -f asks for it: the new final.mp4 has no B-roll."""
    if encode.skip or ctx.args.force:
        return
    meta = read_cache(ctx.outputs.metadata)
    if (ctx.video_dir / "final-face.mp4").exists():
        done = "already has its B-roll"
    elif video_id_or_none(meta.get("url")) or video_id_or_none(meta.get("videoId")):
        done = "is already on YouTube"
    else:
        return
    raise PipelineError(f"this video {done}, and this run would make a new final.mp4 without B-roll "
                        f"({encode.reason}). Nothing was changed. To edit it again anyway, add -f.")


def existing_output_names(ctx: PipelineContext) -> list[str]:
    o = ctx.outputs
    candidates = [
        o.raw_audio, o.processed_audio, o.final, o.metadata,
        o.trimmed_srt, ctx.video_dir / "trimmed-1word.srt", o.repetition,
    ]
    return list(dict.fromkeys(p.name for p in candidates if p.exists()))


def clean_intermediates(ctx: PipelineContext) -> None:
    """Delete the speech step's intermediate. processed-audio.wav stays: the audio review reads it."""
    path = ctx.outputs.raw_audio
    if not path.exists():
        return
    try:
        path.unlink()
        print_info(f"Cleaned up intermediate file: {path.name}")
    except OSError as e:
        print_warning(f"Could not delete intermediate file {path}: {e}")


def print_completion(ctx: PipelineContext, total: float) -> None:
    print()
    print_success(RULE)
    print_success(" 🎉 FULL VIDEO PROCESSING PIPELINE COMPLETED SUCCESSFULLY!")
    print_success(f" Final review video saved at: {ctx.outputs.final}")
    print_success(f" Project metadata saved at:   {ctx.outputs.metadata}")
    if not ctx.summary.encode_integrity_ok:
        print_warning(" ⚠️  RENDER QC WARNING: final.mp4 failed the encode/QC checks (see the Verify step above).")
    print_info("-" * 60)
    print_info(" Step Execution Timing Summary:")
    for index, step in sorted(ctx.summary.steps.items()):
        label = f"  Step {index} ({step.name}):"
        print(f"{label:<38}{format_duration(step.duration_seconds)}")
    print_info("-" * 60)
    print_success(f" Total Execution Time:            {format_duration(total)}")
    print_success(RULE)


def finish_summary(ctx: PipelineContext, total: float, ok: bool = False) -> None:
    """Fill in the end-of-run fields and write summary.md (also after a failure).

    ``ok`` is True only for a run that completed; intermediates are cleaned only then."""
    summary = ctx.summary
    summary.total_execution_time = total
    final = ctx.outputs.final
    summary.final_duration = get_video_info(final).duration if final.exists() else 0.0
    if ctx.args.clean_intermediates and ok and final.exists() and summary.encode_integrity_ok:
        clean_intermediates(ctx)
    summary.output_files = existing_output_names(ctx)
    steps = build_steps(ctx)
    path = write_summary(summary, step_index(steps, "review"), step_index(steps, "repetition"), ctx.video_dir)
    print_success(f" Run summary saved at: {path}")


def main() -> None:
    args = parse_cli_args()
    try:
        with only_edit(resolve_input(args).parent):
            process(args)
    except PipelineError as e:
        print_error(f"Error: {e}")
        sys.exit(e.exit_code)


def process(args: argparse.Namespace) -> None:
    ctx = build_context(args)
    steps = build_steps(ctx)
    plan = plan_steps(steps, ctx)
    check_not_finished(ctx, plan[step_index(steps, "encode")])

    print_overview(ctx, steps, plan)
    confirm_execution(args.yes)
    if args.encoder == "colab" and not plan[step_index(steps, "encode")].skip:
        # Start the VM now so it boots during the speech and audio steps; the upload of the
        # raw video's speech spans starts as soon as the speech step has found them.
        ctx.colab = ColabEncoder(ctx.main_video, relight=args.relight, project=ctx.video_dir.name)
        ctx.colab.start()

    print()
    print_info("Starting video processing pipeline...")
    start = time.perf_counter()
    exit_code = 0
    completed = False
    try:
        PipelineRunner(steps, ctx).run()
        completed = True
        print_completion(ctx, time.perf_counter() - start)
    except PipelineError as e:
        print_error(f"[ERROR] {e}")
        exit_code = e.exit_code
    except KeyboardInterrupt:
        print()
        print_error("Processing cancelled by user.")
        exit_code = 130
    finally:
        if ctx.colab is not None:
            ctx.colab.stop()
        finish_summary(ctx, time.perf_counter() - start, ok=completed)
    if exit_code:
        sys.exit(exit_code)
