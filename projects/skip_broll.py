#!/usr/bin/env python3
"""
Skip the B-roll of a Video
==========================
Every processed video waits at B-roll (Stage 5) in `phantom projects status` until its B-roll is rendered.
This command lets a video go without, so it moves on to its details and upload:

    phantom projects skip-broll <project>          # no B-roll for this video
    phantom projects skip-broll <project> --undo   # it gets B-roll after all

It can be said at any time before the upload, also before the video is recorded. It's stored in
metadata.json as brollSkipped. <project> is a project folder path, or a folder name inside the YT Projects folder.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime

import metadata.utils as utils
from metadata.approve_title import resolve_project_dir
from metadata.read_metadata import write_metadata_json
from projects.current_pipeline import BROLL_SKIPPED_KEY, analyze_project


def skip_broll(project: str, undo: bool = False) -> str:
    """Marks (or with ``undo``, unmarks) a project's B-roll as skipped. Returns a status message."""
    project_dir = resolve_project_dir(project)
    now = analyze_project(project_dir)
    if now.yt_url:
        raise ValueError(f"{project_dir.name} is already on YouTube.")
    if now.broll_made:
        raise ValueError(f"The B-roll of {project_dir.name} is already in final.mp4.")
    meta_path = project_dir / "metadata.json"
    metadata = utils.load_metadata_json(meta_path) if meta_path.is_file() else {}

    if undo:
        if BROLL_SKIPPED_KEY not in metadata:
            return f"{project_dir.name}: B-roll wasn't skipped, nothing to undo."
        del metadata[BROLL_SKIPPED_KEY]
        write_metadata_json(meta_path, metadata)
        return f"{project_dir.name}: gets B-roll again."

    if metadata.get(BROLL_SKIPPED_KEY):
        return f"{project_dir.name}: B-roll was already skipped."
    metadata[BROLL_SKIPPED_KEY] = {"skipped_at": datetime.now().astimezone().isoformat(timespec="seconds")}
    write_metadata_json(meta_path, metadata)
    return f"{project_dir.name}: no B-roll for this video."


def main():
    parser = argparse.ArgumentParser(description="Let a video go without B-roll, so it doesn't wait at that stage.")
    parser.add_argument("project", help="Project folder path, or a folder name in the YT Projects folder.")
    parser.add_argument("--undo", action="store_true", help="The video gets B-roll after all.")
    args = parser.parse_args()

    try:
        print(f"✅ {skip_broll(args.project, undo=args.undo)}")
    except Exception as e:
        print(f"❌ Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
