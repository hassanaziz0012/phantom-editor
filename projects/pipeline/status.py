"""Pre-run overview of the inputs and what each step will do."""

import sys

from shared.colors import BLUE, GREEN, RESET, YELLOW
from video_editing.utils import print_error, print_info, print_warning

from projects.pipeline.context import PipelineContext
from projects.pipeline.cuts import format_cut
from projects.pipeline.runner import Decision, Step

RULE = "=" * 60


def _status_label(decision: Decision) -> str:
    if not decision.skip:
        text = f"WILL EXECUTE: {decision.reason}" if decision.reason else "WILL EXECUTE"
        return f"{YELLOW}[{text}]{RESET}"
    if decision.complete:
        return f"{GREEN}[ALREADY COMPLETE - SKIPPING]{RESET}"
    return f"{BLUE}[SKIPPING: {decision.reason}]{RESET}"


def print_overview(ctx: PipelineContext, steps: list[Step], plan: dict[int, Decision]) -> None:
    args = ctx.args
    print_info(RULE)
    print_info("            FULL VIDEO PROCESSING PIPELINE")
    print_info(RULE)
    print(f" Raw video:        {ctx.main_video}")
    if ctx.cuts:
        print_warning(f" Manual cuts:      {', '.join(format_cut(c) for c in ctx.cuts)} (from {ctx.cuts_file.name})")

    print(f" Output directory: {ctx.video_dir}")
    print(f" Project title:    {ctx.summary.project_title}")
    if args.bgm:
        print(f" BGM track:        {args.bgm} (Volume: {args.volume}%)")
    else:
        print_warning(" BGM track:        None specified")
    if ctx.needs_downscale:
        w, h = ctx.output_size
        print_warning(f" Resolution check: >1080p, downscaled to {w}x{h} during the final encode")
    else:
        print_info(f" Resolution:       {ctx.summary.resolution}")
    if args.encoder == "colab":
        print_info(" Encoder:          Colab T4 GPU (NVENC), falls back to a local encode")
    elif args.encoder == "vaapi":
        print_info(" Encoder:          local Intel iGPU (VAAPI), falls back to x264")
    else:
        print_info(" Encoder:          local x264")
    if args.relight:
        from projects.pipeline.steps import step_index
        if not plan[step_index(steps, "encode")].skip:
            print_info(" Face relight:     ON (Colab T4 during the encode step; plain encode if it fails)")
        else:
            print_warning(" Face relight:     final.mp4 was already encoded with --relight; pass -f to re-encode")
    if args.force:
        print_warning(" Force re-run:     --force option enabled (re-executing all steps)")

    print_info("-" * 60)
    print_info("Pipeline Steps Overview:")
    for step in sorted(steps, key=lambda s: s.index):
        print(f" {step.index}. {step.description:<68} {_status_label(plan[step.index])}")
    print_info(RULE)


def confirm_execution(skip_confirm: bool) -> None:
    """Ask for confirmation unless -y was given; exit when the user declines."""
    if skip_confirm:
        return
    try:
        answer = input("Proceed with video processing? [Y/n]: ").strip()
    except (KeyboardInterrupt, EOFError):
        print()
        print_error("Processing cancelled.")
        sys.exit(1)
    if answer.lower().startswith("n"):
        print_warning("Processing cancelled by user.")
        sys.exit(0)
