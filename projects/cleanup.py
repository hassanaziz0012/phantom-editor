#!/usr/bin/env python3
"""
Cleanup script for YT Projects.
Shows what will happen and asks once (skip with --yes). On yes, it moves a finished
project's files to YT Archive/<project>, then deletes the video and audio files left
behind and removes the project folder. On no, nothing is touched. The Sheets sync then
marks the project's row Archived.

Without --full, video/audio files and node_modules folders aren't archived: they're the
large, re-creatable part of a project. With --full, everything is archived.
"""

import argparse
import os
import shutil
import sys
from pathlib import Path

from projects.delete_finished import NOTE
from shared.media import AUDIO_EXTENSIONS, VIDEO_EXTENSIONS
from shared.paths import YT_PROJECTS_DIR

# Where finished projects are archived. PHANTOM_ARCHIVE_DIR overrides it (e.g. in .env).
YT_ARCHIVE_DIR = Path(os.environ.get("PHANTOM_ARCHIVE_DIR") or Path.home() / "Videos" / "YT Archive").expanduser()

MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS
# Folders left out of the archive without --full (dependencies that a reinstall brings back)
SKIPPED_DIRS = {"node_modules"}
# How many of the files to archive the plan lists by name
PLAN_LIST_LIMIT = 40


def find_project_path(project_arg: str | None) -> Path:
    """The project folder from the argument or the current directory; a path inside a project
    (e.g. its broll/ subfolder) resolves to the project folder itself."""
    path = Path(project_arg).expanduser().resolve() if project_arg else Path.cwd().resolve()
    if project_arg and not path.is_dir():
        print(f"Error: Project folder does not exist: {path}")
        sys.exit(1)

    projects_dir = YT_PROJECTS_DIR.resolve()
    if path == projects_dir:
        print("Error: That's the YT Projects root, not a specific project folder.")
        print("Please provide a project path or run from within a project folder.")
        sys.exit(1)
    if projects_dir in path.parents:
        return projects_dir / path.relative_to(projects_dir).parts[0]
    if project_arg:
        print(f"Error: {path} is not inside the YT Projects folder ({projects_dir}), so it won't be archived or deleted.")
        sys.exit(1)

    print("Error: Could not determine project folder.")
    print("Either run this script from within a YT project folder,")
    print("or provide the project path as an argument.")
    sys.exit(1)


def is_archived(path: Path, full_backup: bool) -> bool:
    """Whether a file (relative to the project) goes to the archive."""
    if full_backup:
        return True
    return path.suffix.lower() not in MEDIA_EXTENSIONS and not SKIPPED_DIRS.intersection(path.parts[:-1])


def free_destination(dest: Path) -> Path:
    """``dest``, or "name (2).ext", "name (3).ext"... if it's taken, so nothing in the archive is overwritten."""
    candidate, n = dest, 2
    while candidate.exists():
        candidate = dest.with_name(f"{dest.stem} ({n}){dest.suffix}")
        n += 1
    return candidate


def files_to_archive(project_path: Path, full_backup: bool) -> list[Path]:
    """The project's files (relative paths) that go to the archive."""
    found = []
    for root, dirs, files in os.walk(project_path):
        if not full_backup:
            dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS]
        for name in sorted(files):
            rel = (Path(root) / name).relative_to(project_path)
            if rel == Path(NOTE):   # its countdown must not go on when the folder is brought back
                continue
            if is_archived(rel, full_backup):
                found.append(rel)
    return found


def archive_files(project_path: Path, archive_path: Path, files: list[Path]) -> list[str]:
    """Move ``files`` (relative to the project) into the archive, keeping their subfolders. Returns the errors."""
    errors = []
    for rel in files:
        src = project_path / rel
        dest = archive_path / rel
        if dest.exists():
            renamed = free_destination(dest)
            print(f"Warning: {rel} already exists in the archive, saving as {renamed.name}.")
            dest = renamed
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
            print(f"Moved: {rel}")
        except OSError as e:
            errors.append(f"{rel}: {e}")
            print(f"Error: Could not move {rel}: {e}")
    return errors


def remaining_files(project_path: Path, archived: list[Path]) -> list[Path]:
    """Every file in the project that won't be archived, so is deleted with the folder."""
    moving = {project_path / rel for rel in archived} | {project_path / NOTE}
    return sorted(p for p in project_path.rglob("*") if (p.is_file() or p.is_symlink()) and p not in moving)


def format_size(num_bytes: float) -> str:
    for unit in ("B", "KB", "MB"):
        if num_bytes < 1024:
            return f"{num_bytes:.0f} {unit}" if unit == "B" else f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} GB"


def print_plan(project_path: Path, archive_path: Path, archived: list[Path], leftovers: list[Path]) -> None:
    print(f"To archive in {archive_path} ({len(archived)} file(s)):")
    for rel in archived[:PLAN_LIST_LIMIT]:
        print(f"  {rel}")
    if len(archived) > PLAN_LIST_LIMIT:
        print(f"  ...and {len(archived) - PLAN_LIST_LIMIT} more")
    if not archived:
        print("  (nothing)")
    if leftovers:
        total = sum(p.lstat().st_size for p in leftovers)
        print(f"\nTo delete, not archived ({len(leftovers)} file(s), {format_size(total)}):")
        shown = [p for p in leftovers if not SKIPPED_DIRS.intersection(p.relative_to(project_path).parts[:-1])]
        for p in shown:
            print(f"  {p.relative_to(project_path)}  ({format_size(p.lstat().st_size)})")
        for skipped in sorted({d for p in leftovers for d in p.relative_to(project_path).parts[:-1] if d in SKIPPED_DIRS}):
            print(f"  ...and every {skipped}/ folder")
    print(f"\nThen the project folder {project_path.name} is deleted.")


def confirm(prompt: str) -> bool:
    """y/N question; Ctrl-D or Ctrl-C count as no."""
    try:
        return input(prompt).strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        print()
        return False


def main():
    parser = argparse.ArgumentParser(description="Archive a finished YT project and delete its project folder")
    parser.add_argument("project", nargs="?", help="Path to YT project folder (default: the one you're in)")
    parser.add_argument("--full", action="store_true", help="Archive everything, video and audio files included")
    parser.add_argument("-y", "--yes", action="store_true", help="Don't ask: archive and delete right away")
    args = parser.parse_args()

    project_path = find_project_path(args.project)
    archive_path = YT_ARCHIVE_DIR / project_path.name

    print(f"Project: {project_path.name}")
    print(f"Source: {project_path}")
    print(f"Archive: {archive_path}")
    print(f"Full backup: {args.full}")
    print()

    archived = files_to_archive(project_path, args.full)
    leftovers = remaining_files(project_path, archived)
    print_plan(project_path, archive_path, archived, leftovers)

    if not args.yes and not confirm("\nArchive these files and delete the project folder? [y/N] "):
        print("Cancelled. Nothing was moved or deleted.")
        return

    errors = archive_files(project_path, archive_path, archived)
    if errors:
        print(f"\n{len(errors)} file(s) could not be archived, so nothing was deleted:")
        for error in errors:
            print(f"  {error}")
        sys.exit(1)

    shutil.rmtree(project_path)
    print(f"Deleted the project folder: {project_path}")
    print("\nDone!")


if __name__ == "__main__":
    main()
