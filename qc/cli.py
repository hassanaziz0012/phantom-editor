#!/usr/bin/env python3
"""
Deterministic QC of a project's rendered files.

    phantom qc [<project>] [--final] [--audio] [--transcript] [--shorts] [--only <id,...>] [--full] [--no-cache] [-v]

With no part flags, every part runs. Each check guards against a render bug that really happened (its id from
docs/render-issues.md is printed next to it). Exit code 1 when any check FAILs; WARNs never fail.
--full adds a whole-file decode of final.mp4 (minutes on a long video). Results are cached per file in
<project>/.qc-cache.json, so a re-run on unchanged files is instant.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from qc import suite

PARTS = ("final", "audio", "transcript", "shorts")


def resolve(project: str) -> Path:
    from shorts.sheet import resolve_project
    return resolve_project(project)


def gate(project: Path, parts: set[str], skip: bool, what: str, only: set[str] | None = None,
         video: Path | None = None) -> dict:
    """For publish commands: run the checks, print problems, and exit unless they pass or ``skip`` is set.
    Returns the results."""
    print(f"🔎 QC: {what}...", flush=True)
    results = suite.run_project(project, parts, only=only, video=video)
    fails = suite.failures(results)
    text = suite.report(results)
    if fails or "⚠️" in text:
        print(text)
    if fails:
        if skip:
            print(f"⚠️  {len(fails)} QC failure(s) ignored (--skip-qc).")
        else:
            sys.exit(f"❌ {len(fails)} QC failure(s): not publishing. Fix and re-render, or pass --skip-qc "
                     f"if you've checked them and they're fine.")
    else:
        print("✅ QC passed.")
    return results


def main() -> None:
    p = argparse.ArgumentParser(description="Deterministic QC of a project's rendered files (see docs/qc.md).")
    p.add_argument("project", nargs="?", default=".", help="Project folder or name (default: current directory)")
    for part in PARTS:
        p.add_argument(f"--{part}", action="store_true", help=f"Check the {part} part")
    p.add_argument("--video", help="Check this file as the final video instead of <project>/final.mp4")
    p.add_argument("--only", help="Short clip IDs (comma-separated)")
    p.add_argument("--full", action="store_true", help="Also decode every frame of final.mp4")
    p.add_argument("--no-cache", action="store_true", help="Measure again even if the files haven't changed")
    p.add_argument("-v", "--verbose", action="store_true", help="Show passing checks too")
    args = p.parse_args()

    project = resolve(args.project)
    if not project.is_dir():
        sys.exit(f"❌ No such project folder: {project}")
    parts = {x for x in PARTS if getattr(args, x)} or set(PARTS)
    only = {x.strip() for x in (args.only or "").split(",") if x.strip()} or None
    if only and "shorts" in parts:
        unknown = only - {d.name.split("-", 1)[0] for d in suite.short_dirs(project)}
        if unknown:
            sys.exit(f"❌ No such Short in {project.name}: {', '.join(sorted(unknown))}")
    results = suite.run_project(project, parts, full=args.full, only=only, use_cache=not args.no_cache,
                                video=Path(args.video) if args.video else None)
    print(suite.report(results, verbose=args.verbose))
    fails = suite.failures(results)
    total = sum(len(r) for r in results.values())
    print(f"{total} checks, {len(fails)} failed")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
