#!/usr/bin/env python3
"""
Check rendered Shorts for face flashes.

    phantom shorts check [<project>] [--only <id,...>]

A flash is a face shot only a few frames long: a sliver of one take between a cut and a layout switch,
or between two cuts. It comes from a long-form jump cut (in final-face.mp4) landing a frame or two from
a Short's own cut or layout switch.

The check reads only the rendered short.mp4 and meta.json's layout (which stretch of the Short is face,
stacked or B-roll), so it is independent of how make.py built the Short. It looks for hard cuts in
the face area only (the whole frame in a face piece, the bottom half in a stacked one), where B-roll
animation can't fake one. `phantom shorts make` runs it after every render, prints a ⚠️ line per flash
and stores the result in meta.json as `qc`. Exit code 1 if any Short has a flash.
"""

from __future__ import annotations

import argparse
import json
from shared.hwenc import run_ffmpeg_hw
import sys
from pathlib import Path

# Bumped whenever a fix changes what a render looks or sounds like. A short.mp4 rendered at an older epoch is
# stale: QC fails it (render-issues B12, a Short uploaded from before a render fix). History:
#   1  2026-12-06 (86d653a): pieces on one frame grid (A/V drift), cuts aligned to jump cuts, captions end at cuts
#   2  2026-12-10: voice at unity on both channels under the B-roll SFX, true-peak limiter without make-up gain
RENDER_EPOCH = 2
CAPTIONS_FILE = "captions.ass"   # the burnt-in captions, kept beside short.mp4

FPS = 30
MIN_SHOT = 5          # face shots shorter than this many frames are flashes (5 frames = 0.17 s)
W, H = 90, 160        # analysis size (9:16)


def layout_times(meta: dict) -> list[tuple[float, float, str]]:
    """(Short start, Short end, layout) per piece. Older meta.json has no "at": rebuilt from the segments."""
    layout = meta["layout"]
    if all("at" in p for p in layout):
        return [(p["at"][0], p["at"][1], p["layout"]) for p in layout]
    out, li, t = [], 0, 0.0
    for s, e in meta["segments"]:
        while li < len(layout) and layout[li]["start"] >= s - 1e-3 and layout[li]["end"] <= e + 1e-3:
            p = layout[li]
            out.append((t + p["start"] - s, t + p["end"] - s, p["layout"]))
            li += 1
        t += e - s
    return out


def find_flashes(video: Path, pieces: list[tuple[float, float, str]], frames=None) -> list[dict]:
    """Face shots shorter than MIN_SHOT frames that a hard cut creates. [{"at": seconds, "frames": n}]

    ``frames``: the video as W x H grey uint8 frames, if the caller has already decoded it."""
    import numpy as np
    if frames is None:
        raw = run_ffmpeg_hw(["-v", "error", "-i", str(video), "-vf", f"scale={W}:{H},format=gray",
                             "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
        frames = np.frombuffer(raw, np.uint8)[:len(raw) // (W * H) * W * H].reshape(-1, H, W)
    frames = frames.astype(np.float32)
    n = len(frames)
    # Each piece edge is a layout switch or a segment cut: snap it to the biggest whole-frame change
    # within a frame of the nominal time (meta.json's times are rounded, which can be a frame off).
    whole = np.r_[0.0, np.abs(np.diff(frames, axis=0)).mean((1, 2))]   # whole[k]: frame k vs k-1
    edges_at: dict[float, int] = {}
    for t in sorted({a for a, _, _ in pieces[1:]}):
        k = round(t * FPS)
        cand = [c for c in (k - 1, k, k + 1) if 0 < c < n]
        edges_at[t] = max(cand, key=lambda c: whole[c]) if cand else k
    flashes = []
    for a, z, kind in pieces:
        if kind == "broll":
            continue
        i0 = edges_at.get(a, round(a * FPS))
        i1 = min(edges_at.get(z, round(z * FPS)), n)   # the piece's frames: i0 .. i1-1
        if i1 <= i0:
            continue
        rows = slice(H // 2, H) if kind == "stacked" else slice(0, H)
        clip = frames[i0:i1, rows]
        d = np.abs(np.diff(clip, axis=0)).mean((1, 2)) if len(clip) > 1 else np.zeros(0)
        limit = max(5 * float(np.median(d)) if len(d) else 0.0, 6.0)
        cuts = [i0 + k + 1 for k, v in enumerate(d) if v > limit]
        # Shots inside the piece: between its edges and the cuts. A layout switch at a piece edge is a
        # cut too, so a short shot at either end counts.
        edges = [i0] + cuts + [i1]
        for s, e in zip(edges, edges[1:]):
            if e - s < MIN_SHOT and (s in cuts or e in cuts or i1 - i0 < MIN_SHOT):
                flashes.append({"at": round(s / FPS, 2), "frames": e - s})
    return flashes


def check_clip(clip_dir: Path) -> list[dict] | None:
    """Flashes in clip_dir/short.mp4, or None if it isn't rendered."""
    video, meta_path = clip_dir / "short.mp4", clip_dir / "meta.json"
    if not (video.is_file() and meta_path.is_file()):
        return None
    return find_flashes(video, layout_times(json.loads(meta_path.read_text())))


def describe(flashes: list[dict]) -> str:
    return ", ".join(f"{f['at']:.2f}s ({f['frames']} frame{'s' if f['frames'] > 1 else ''})" for f in flashes)


def main() -> None:
    from shorts.sheet import resolve_project
    p = argparse.ArgumentParser(description="Check rendered Shorts for face flashes (a face shot a few frames long).")
    p.add_argument("project", nargs="?", default=".", help="Project folder or name (default: current directory)")
    p.add_argument("--only", help="Clip IDs (comma-separated); default: every rendered Short")
    args = p.parse_args()

    project = resolve_project(args.project)
    only = {x.strip() for x in (args.only or "").split(",") if x.strip()}
    bad = checked = 0
    for clip_dir in sorted(d for d in (project / "shorts").iterdir() if d.is_dir()):
        clip_id = clip_dir.name.split("-", 1)[0]
        if only and clip_id not in only:
            continue
        flashes = check_clip(clip_dir)
        if flashes is None:
            continue
        checked += 1
        if flashes:
            bad += 1
            print(f"⚠️  {clip_id}: face flash at {describe(flashes)}")
        else:
            print(f"✅ {clip_id}")
    print(f"{checked} checked, {bad} with flashes")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
