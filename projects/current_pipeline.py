#!/usr/bin/env python3
"""
Current Content Pipeline Summary Tool.
Scans the YT Projects folder (shared.paths.YT_PROJECTS_DIR, or a custom directory) and displays a summary of
video projects, their current stage in the content pipeline, and the next step required.

Stages:
  1. New               - New project folder created, needs outline.md (the video script).
  2. Needs Thumbnail   - outline.md (filled-in "# Hook" & "# Outline" sections, plus a
                         [LIKE / SUBSCRIBE] marker for the engagement CTA) created, or the video recorded,
                         but no thumbnail yet. Every video without one waits here until it has one, also
                         when it's recorded, edited or finished: its next step says what else is left.
                         The packaging comes before the recording so the recording can be shaped to
                         deliver on the thumbnail. An .excalidraw presentation is optional (B-roll is generated).
  3. Needs Recording   - outline.md and thumbnail(s) are there, needs the raw video recording.
  4. Recorded          - The recording (raw.mp4) is present, needs Phantom processing (final.mp4).
  5. B-roll            - Processing complete (final.mp4), needs its B-roll (the excalidraw-broll skill). The render
                         delivers a new final.mp4 and keeps the face-only video as final-face.mp4, which is how
                         this tool knows. `phantom projects skip-broll` skips it for a video that gets none.
                         A video also stays here while it has no title.
  6. Reviewed          - Has its B-roll (or skipped it), a title and a thumbnail; needs the rest of metadata.json
                         (every key in REQUIRED_METADATA_KEYS and a URL for every entry in "resources").
  7. Ready to Schedule - final.mp4 + complete metadata.json + thumbnail(s), ready for release/upload.
  8. Scheduled         - Ready to Schedule with a publishDate in metadata.json, needs YouTube upload
                         (`phantom publish yt` uploads it privately, set to go public on that date).
                         An unfinished project with a publishDate stays at its real stage.
  9. Uploaded          - Video uploaded to YouTube (metadata.json has valid YT URL). Complete!
 10. Needs Repackaging - 48h after publish, its first days' CTR was below the channel's 28-day CTR.
                         Needs a new title & thumbnail; goes back to Uploaded once the title or
                         thumbnail on YouTube no longer matches metadata.json / the local thumbnails,
                         or once repackaging is skipped with `phantom meta skip-repackage`.
 11. Repurpose         - Uploaded, but no Shorts have been built from it yet (no clip folder under
                         shorts/). Run the repurpose-shorts skill on it; it goes to Uploaded once
                         `phantom shorts make` has rendered at least one clip. Needs Repackaging
                         comes first when a video needs both.

A stage never claims something that isn't there: nothing is past Needs Thumbnail without a thumbnail, or
Reviewed without a title. What can be done meanwhile (the edit, the B-roll) goes by the files, not by the
stage: see `edit_due` and `broll_due`.

48 hours after publish (the scheduled publishDate if it has one), each uploaded video's analytics
are read from YouTube Studio and stored in its metadata.json under "performanceCheck" (see
youtube_api/performance_check.py). That check runs once per video; later runs use the stored
result. A video that can never be checked (a Short, deleted, not on the channel) gets
"performanceCheckSkipped" with the reason instead, and is never tried again.
"""

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any, List, Optional

from metadata.check_resource_links import blank_resources
from metadata.read_metadata import DEFAULT_TWEET_TEMPLATE, parse_metadata_dict, read_metadata
from projects.google_sheet_utils import sync_projects_to_sheet
from shared import colors
from shared.media import VIDEO_EXTENSIONS
from shared.paths import YT_PROJECTS_DIR
from youtube_api.video_id import extract_video_id, is_valid_yt_url

PERFORMANCE_CHECK_KEY = "performanceCheck"
# Set instead of PERFORMANCE_CHECK_KEY when the video can never be checked: {"reason", "skipped_at"}
PERFORMANCE_CHECK_SKIPPED_KEY = "performanceCheckSkipped"
# How long after publish the performance check runs (youtube_api/performance_check.py CHECK_AFTER)
PERFORMANCE_CHECK_DELAY = timedelta(hours=48)
# Set under performanceCheck by `phantom meta skip-repackage` (metadata/skip_repackage.py)
REPACKAGING_SKIPPED_KEY = "repackagingSkipped"

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".svg"}
# The recording is the video named "raw" (raw.mp4): the name the app and organize-recordings file it under, and
# the one the edit, autopilot and sync look for. Any other video in the folder (a clip to talk over, B-roll,
# a set-aside render) says nothing about whether the video has been recorded.
RAW_VIDEO_STEM = "raw"
# The face-only video: broll_kit/render.sh moves it here when it delivers the B-roll cut as final.mp4. Processing
# deletes it with the next final.mp4 (projects/pipeline), so the B-roll is due again.
FACE_VIDEO_STEM = "final-face"
BROLL_DIRNAME = "broll"
# Set in metadata.json by `phantom projects skip-broll` (projects/skip_broll.py)
BROLL_SKIPPED_KEY = "brollSkipped"
THUMBNAIL_STAGE = 2
BROLL_STAGE = 5
UPLOADED_STAGE = 9
# Post-upload flags, outside the 1-9 pipeline
REPACKAGE_STAGE = 10
REPURPOSE_STAGE = 11
SHORTS_DIRNAME = "shorts"
SHORTS_PLAN_FILENAME = "plan.json"
OUTLINE_FILENAME = "outline.md"
OUTLINE_SECTIONS = ("Hook", "Outline")
# Marks where in the video to ask viewers to like & subscribe; must appear somewhere in outline.md.
OUTLINE_CTA_MARKER = "[LIKE / SUBSCRIBE]"
OUTLINE_CTA_PATTERN = re.compile(r"\[\s*LIKE\s*/\s*SUBSCRIBE\s*\]", re.IGNORECASE)
# Keys metadata.json must have a filled-in value for the metadata step to count as done.
# "resources" is written by `phantom meta resources` and may be an empty list (nothing promised),
# but each entry's "url" must be filled in.
REQUIRED_METADATA_KEYS = ("title", "titles", "description", "tweetTemplate", "recommendations", "timestamps", "resources")


@dataclass
class VideoProject:
    name: str
    path: Path
    script_files: List[Path] = field(default_factory=list)
    outline_file: Optional[Path] = None
    outline_missing_sections: List[str] = field(default_factory=list)
    outline_has_cta: bool = False
    raw_files: List[Path] = field(default_factory=list)
    final_file: Optional[Path] = None
    # final.mp4 has its B-roll (final-face.mp4 is next to it)
    broll_made: bool = False
    # broll/ was made for this final.mp4: someone has started on it
    broll_started: bool = False
    # This video gets no B-roll (`phantom projects skip-broll`)
    broll_skipped: bool = False
    metadata_file: Optional[Path] = None
    metadata_missing_keys: List[str] = field(default_factory=list)
    # Keys of metadata.json "resources" entries whose "url" is still blank
    metadata_blank_resources: List[str] = field(default_factory=list)
    # Why metadata.json couldn't be read or parsed, if it couldn't
    metadata_error: Optional[str] = None
    thumbnail_files: List[Path] = field(default_factory=list)
    yt_url: Optional[str] = None
    title: Optional[str] = None
    # False while the title is the pipeline's auto-pick, until `phantom meta approve-title`
    title_reviewed: bool = True
    scheduled_date: Optional[str] = None
    uploaded_date: Optional[str] = None
    performance_check: Optional[dict] = None
    # Why the performance check can never run for this video (it is then never retried)
    performance_check_skipped: Optional[str] = None
    # shorts/plan.json exists (`phantom shorts make --plan-only` has ranked the clips)
    shorts_planned: bool = False
    # Clip folders under shorts/ (one per Short rendered by `phantom shorts make`)
    shorts_built: int = 0
    stage_num: int = 1
    stage_name: str = "New"
    next_step: str = ""
    status_color: str = colors.RESET

    @property
    def has_outline(self) -> bool:
        return self.outline_file is not None and not self.outline_missing_sections and self.outline_has_cta

    @property
    def has_metadata(self) -> bool:
        return (
            self.metadata_file is not None
            and self.metadata_error is None
            and not self.metadata_missing_keys
            and not self.metadata_blank_resources
        )

    @property
    def is_scripted(self) -> bool:
        # An .excalidraw presentation is optional: B-roll is generated from the outline instead.
        return self.has_outline

    @property
    def has_title(self) -> bool:
        return bool(self.title and self.title.strip())

    @property
    def is_recorded(self) -> bool:
        return bool(self.raw_files) or self.final_file is not None

    @property
    def edit_due(self) -> bool:
        """Recorded and not processed yet, whatever its stage."""
        return bool(self.raw_files) and self.final_file is None and not self.yt_url

    @property
    def broll_due(self) -> bool:
        """Processed, without B-roll, and not marked to go without, whatever its stage."""
        return self.final_file is not None and not self.broll_made and not self.broll_skipped and not self.yt_url

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "path": str(self.path),
            "stage_num": self.stage_num,
            "stage_name": self.stage_name,
            "next_step": self.next_step,
            "has_script": len(self.script_files) > 0,
            "script_files": [f.name for f in self.script_files],
            "has_outline": self.has_outline,
            "outline_missing_sections": self.outline_missing_sections,
            "outline_has_cta": self.outline_has_cta,
            "raw_files": [f.name for f in self.raw_files],
            "final_file": self.final_file.name if self.final_file else None,
            "broll_made": self.broll_made,
            "broll_started": self.broll_started,
            "broll_skipped": self.broll_skipped,
            "has_metadata": self.has_metadata,
            "metadata_missing_keys": self.metadata_missing_keys,
            "metadata_blank_resources": self.metadata_blank_resources,
            "metadata_error": self.metadata_error,
            "title": self.title,
            "title_reviewed": self.title_reviewed,
            "thumbnails": [f.name for f in self.thumbnail_files],
            "yt_url": self.yt_url,
            "scheduled_date": self.scheduled_date,
            "uploaded_date": self.uploaded_date,
            "performance_check": self.performance_check,
            "performance_check_skipped": self.performance_check_skipped,
            "shorts_planned": self.shorts_planned,
            "shorts_built": self.shorts_built,
        }


def is_script_file(file_path: Path) -> bool:
    """Check if a file is an Excalidraw script / presentation file."""
    return file_path.name.lower().endswith((".excalidraw", ".excalidraw.json", ".excalidraw.svg"))


def missing_outline_sections(outline_file: Path) -> List[str]:
    """Return the OUTLINE_SECTIONS that outline.md lacks a "# <Section>" heading for, or that have no text.

    Only "# <Section>" headings for OUTLINE_SECTIONS start a new section; any other "# " heading
    (e.g. a title line inside the outline) counts as text of the current section.
    """
    section_names = {name.lower() for name in OUTLINE_SECTIONS}
    sections = {}
    current = None
    for line in outline_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("# ") and line[2:].strip().lower() in section_names:
            current = line[2:].strip().lower()
            sections.setdefault(current, False)
        # Blank lines, "---" separators and empty bullets don't count as text.
        elif current is not None and not re.fullmatch(r"[-*_\s]*", line):
            sections[current] = True
    return [name for name in OUTLINE_SECTIONS if not sections.get(name.lower())]


def has_outline_cta(outline_file: Path) -> bool:
    """Check if outline.md contains the OUTLINE_CTA_MARKER anywhere (case and spacing are ignored)."""
    return bool(OUTLINE_CTA_PATTERN.search(outline_file.read_text(encoding="utf-8", errors="replace")))


def is_filled_in(key: str, value: Any) -> bool:
    """Whether a REQUIRED_METADATA_KEYS value counts as done (not blank, not a placeholder)."""
    if key == "resources":
        return isinstance(value, list)
    if isinstance(value, str):
        value = value.strip()
        return bool(value) and not (key == "tweetTemplate" and value == DEFAULT_TWEET_TEMPLATE)
    return bool(value)


def check_metadata(data: Any) -> tuple[List[str], List[str]]:
    """Return (the REQUIRED_METADATA_KEYS metadata.json lacks or has blank, the "resources" keys with a blank URL).

    ``data`` is the file's raw JSON (None if unreadable); all keys count as missing unless
    it's an object. It has to be the raw JSON: read_metadata() fills in defaults, so it
    can't tell a missing key from a default.
    """
    if not isinstance(data, dict):
        return list(REQUIRED_METADATA_KEYS), []
    missing = [key for key in REQUIRED_METADATA_KEYS if not is_filled_in(key, data.get(key))]
    return missing, blank_resources(data.get("resources"))


def metadata_todo(project: VideoProject) -> str:
    """What's left to do for the project's metadata.json."""
    if project.metadata_file is None:
        return f"Create metadata.json file ({', '.join(REQUIRED_METADATA_KEYS)})"
    if project.metadata_error:
        return f"Fix metadata.json ({project.metadata_error})"
    todos = []
    if project.metadata_missing_keys:
        todos.append(f"Fill in metadata.json ({', '.join(project.metadata_missing_keys)})")
    if project.metadata_blank_resources:
        todos.append(f"Fill in the resource URLs in metadata.json ({', '.join(project.metadata_blank_resources)})")
    return " AND ".join(todos)


def is_raw_video_file(file_path: Path) -> bool:
    """Check if a file is the project's recording, not a reference clip or an edited/generated video."""
    if file_path.suffix.lower() not in VIDEO_EXTENSIONS:
        return False
    return file_path.stem.lower() == RAW_VIDEO_STEM


def is_thumbnail_file(file_path: Path) -> bool:
    """Check if a file is a designed thumbnail image."""
    if file_path.suffix.lower() not in IMAGE_EXTENSIONS:
        return False
    return file_path.stem.lower().startswith("thumbnail")


def describe_performance_check(check: dict) -> str:
    """One-line comparison of a stored performance check's CTR with the channel's 28-day CTR."""
    video, channel = check.get("video", {}), check.get("channel_28d", {})

    def pct(value) -> str:
        return f"{value:.2f}%" if isinstance(value, (int, float)) else "?"

    def duration(ms) -> str:
        if not isinstance(ms, (int, float)):
            return "?"
        minutes, seconds = divmod(round(ms / 1000), 60)
        return f"{minutes}:{seconds:02}"

    sign = "<" if check.get("needs_repackaging") else "≥"
    return (
        f"CTR {pct(video.get('ctr'))} in its first {check.get('window_days', '?')} days {sign} "
        f"channel's 28-day {pct(channel.get('ctr'))} "
        f"(avg view {duration(video.get('avg_view_duration_since_publish_ms'))} since publish "
        f"vs channel's {duration(channel.get('avg_view_duration_ms'))})"
    )


def publish_moment(project: VideoProject) -> Optional[datetime]:
    """When the video went (or goes) public: the later of its scheduled publishDate and its upload
    date, or None if neither can be read. An upload date has no time of day, so it counts from
    that day's start (the check confirms the exact publish time from YouTube)."""
    moments = []
    if project.scheduled_date and project.scheduled_date.strip():
        # Imported here: it's only needed for scheduled videos, and the module is slow to load.
        from youtube_api.upload_video import parse_publish_date
        try:
            moments.append(parse_publish_date(project.scheduled_date))
        except ValueError:
            pass
    if project.uploaded_date:
        try:
            uploaded = date.fromisoformat(project.uploaded_date.strip()[:10])
            moments.append(datetime.combine(uploaded, time()).astimezone())
        except ValueError:
            pass
    return max(moments) if moments else None


def is_performance_check_due(project: VideoProject) -> bool:
    """
    Whether an uploaded video still needs its performance check: not checked or permanently
    skipped yet, and 48h past its publish time (so scheduled videos aren't checked early).
    """
    if not project.yt_url or project.performance_check or project.performance_check_skipped:
        return False
    if not project.metadata_file:
        return False
    published = publish_moment(project)
    if published is None:
        return True
    return published + PERFORMANCE_CHECK_DELAY <= datetime.now().astimezone()


def save_performance_check_skip(project: VideoProject, reason: str) -> None:
    """Record in metadata.json that the video can never be checked, so it's never retried."""
    meta = read_metadata(project.metadata_file)
    meta.raw_data[PERFORMANCE_CHECK_SKIPPED_KEY] = {
        "reason": reason,
        "skipped_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    meta.save()


def run_performance_checks(projects: List[VideoProject], quiet: bool = False) -> List[VideoProject]:
    """
    Run the 48h performance check for every uploaded project that's due, store each result
    in its metadata.json, and return the projects re-analyzed with their new stage.
    """
    due = [p for p in projects if is_performance_check_due(p)]
    if not due:
        return projects

    # Imported here so status stays fast (no Playwright or API client) when nothing is due.
    from youtube_api.performance_check import check_videos

    by_video_id = {}
    for project in due:
        try:
            by_video_id[extract_video_id(project.yt_url)] = project
        except ValueError:
            pass
    if not by_video_id:
        return projects

    if not quiet:
        print(f"{colors.CYAN}📈 Running the 48h performance check for {len(by_video_id)} uploaded video(s)...{colors.RESET}")
    try:
        results = check_videos(list(by_video_id))
    except Exception as e:
        if not quiet:
            print(f"{colors.YELLOW}⚠️ Note: Could not run the performance check: {e}{colors.RESET}\n")
        return projects

    checked = set()
    for video_id, outcome in results.items():
        project = by_video_id[video_id]
        if outcome["status"] == "error" and outcome.get("permanent"):
            try:
                save_performance_check_skip(project, outcome["reason"])
                checked.add(project.path)
                if not quiet:
                    print(f"{colors.GRAY}⏭️ {project.name}: performance check skipped for good: {outcome['reason']}{colors.RESET}")
            except Exception as e:
                if not quiet:
                    print(f"{colors.YELLOW}⚠️ {project.name}: could not save the skipped check: {e}{colors.RESET}")
        elif outcome["status"] == "ok":
            try:
                meta = read_metadata(project.metadata_file)
                meta.raw_data[PERFORMANCE_CHECK_KEY] = outcome["result"]
                meta.save()
                checked.add(project.path)
                if not quiet:
                    verdict = "needs repackaging" if outcome["result"]["needs_repackaging"] else "passed"
                    print(f"{colors.GREEN}✓ {project.name}: {verdict}{colors.RESET}")
            except Exception as e:
                if not quiet:
                    print(f"{colors.YELLOW}⚠️ {project.name}: could not save the performance check: {e}{colors.RESET}")
        elif quiet:
            continue
        elif outcome["status"] == "waiting":
            ready_at = datetime.fromisoformat(outcome["ready_at"]).astimezone()
            print(f"{colors.GRAY}⏳ {project.name}: not 48h old yet, check runs after {ready_at:%b %d %H:%M}{colors.RESET}")
        else:
            print(f"{colors.YELLOW}⚠️ {project.name}: {outcome['reason']}{colors.RESET}")
    if not quiet:
        print()

    return [analyze_project(p.path) if p.path in checked else p for p in projects]


def run_repackaging_checks(projects: List[VideoProject], quiet: bool = False) -> List[VideoProject]:
    """
    For every project that needs repackaging, check whether its YouTube title or thumbnail
    has changed from the metadata.json title and local thumbnails. Once one has, it's
    recorded under performanceCheck.repackaged and the project goes back to Uploaded.
    """
    flagged = [p for p in projects if p.stage_num == REPACKAGE_STAGE]
    if not flagged:
        return projects

    # Imported here so status stays fast when nothing needs repackaging.
    from youtube_api.performance_check import check_repackaged

    by_video_id = {}
    for project in flagged:
        try:
            by_video_id[extract_video_id(project.yt_url)] = project
        except ValueError:
            pass
    try:
        results = check_repackaged({
            video_id: {"title": project.title, "thumbnails": project.thumbnail_files}
            for video_id, project in by_video_id.items()
        })
    except Exception as e:
        if not quiet:
            print(f"{colors.YELLOW}⚠️ Note: Could not check for repackaged videos: {e}{colors.RESET}\n")
        return projects

    repackaged = set()
    for video_id, outcome in results.items():
        project = by_video_id[video_id]
        if outcome["status"] != "ok":
            if not quiet:
                print(f"{colors.YELLOW}⚠️ {project.name}: {outcome['reason']}{colors.RESET}")
            continue
        if not outcome["repackaged"]:
            continue
        try:
            meta = read_metadata(project.metadata_file)
            meta.raw_data[PERFORMANCE_CHECK_KEY]["repackaged"] = {
                "detected_at": datetime.now().astimezone().isoformat(),
                "title_changed": outcome["title_changed"],
                "thumbnail_changed": outcome["thumbnail_changed"],
                "youtube_title": outcome["youtube_title"],
            }
            meta.save()
            repackaged.add(project.path)
            if not quiet:
                print(f"{colors.GREEN}✓ {project.name}: repackaged ({describe_repackaging(meta.raw_data[PERFORMANCE_CHECK_KEY]['repackaged'])}){colors.RESET}")
        except Exception as e:
            if not quiet:
                print(f"{colors.YELLOW}⚠️ {project.name}: could not save the repackaging: {e}{colors.RESET}")
    if repackaged and not quiet:
        print()

    return [analyze_project(p.path) if p.path in repackaged else p for p in projects]


def describe_repackaging(repackaged: dict) -> str:
    changed = [name for name, key in (("title", "title_changed"), ("thumbnail", "thumbnail_changed")) if repackaged.get(key)]
    return f"new {' & '.join(changed)}" if changed else "changed"


def stage_label(stage_num: int) -> str:
    # Needs Repackaging is a post-upload flag, so it isn't shown as part of the 9-step pipeline.
    return f"Stage {stage_num}/{UPLOADED_STAGE}" if stage_num <= UPLOADED_STAGE else f"Stage {stage_num}"


def broll_todo(project: VideoProject) -> str:
    todo = "Finish the B-roll (broll/ is there, not rendered yet)" if project.broll_started else "Make the B-roll: run /excalidraw-broll on this project"
    return f"{todo} (or `phantom projects skip-broll`)"


PROCESS_TODO = "Process video using Phantom (`phantom projects process`)"


def with_title_todo(project: VideoProject, next_step: str) -> str:
    """Append the title review for projects whose title is still the pipeline's auto-pick."""
    if project.title_reviewed:
        return next_step
    return f"{next_step} AND approve a title (`phantom meta approve-title`)"


def analyze_project(project_dir: Path) -> VideoProject:
    """Scan a project directory and evaluate its pipeline stage."""
    project = VideoProject(name=project_dir.name, path=project_dir)

    if not project_dir.is_dir():
        return project

    broll_dir = None
    for item in project_dir.iterdir():
        if item.is_dir():
            if item.name == SHORTS_DIRNAME:
                project.shorts_planned = (item / SHORTS_PLAN_FILENAME).is_file()
                project.shorts_built = sum(1 for d in item.iterdir() if d.is_dir() and not d.name.startswith("."))
            elif item.name == BROLL_DIRNAME:
                broll_dir = item
            continue

        stem_lower = item.stem.lower()
        ext_lower = item.suffix.lower()

        # Check output / milestone files
        if stem_lower == "final" and ext_lower in VIDEO_EXTENSIONS:
            project.final_file = item
        elif stem_lower == FACE_VIDEO_STEM and ext_lower in VIDEO_EXTENSIONS:
            project.broll_made = True
        elif item.name.lower() == "metadata.json":
            project.metadata_file = item
            try:
                data = json.loads(item.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                data = None
                project.metadata_error = f"not valid JSON: {e}"
            project.metadata_missing_keys, project.metadata_blank_resources = check_metadata(data)
            if isinstance(data, dict):
                project.broll_skipped = bool(data.get(BROLL_SKIPPED_KEY))
                try:
                    meta = parse_metadata_dict(data, file_path=item)
                except (TypeError, ValueError) as e:
                    project.metadata_error = f"a value has the wrong type: {e}"
                else:
                    project.title = meta.title or None
                    project.title_reviewed = data.get("titleReviewed") is not False
                    if meta.url and is_valid_yt_url(meta.url):
                        project.yt_url = meta.url
                    project.scheduled_date = meta.publish_date or None
                    project.uploaded_date = meta.uploaded_date or None
                    if isinstance(meta.raw_data.get(PERFORMANCE_CHECK_KEY), dict):
                        project.performance_check = meta.raw_data[PERFORMANCE_CHECK_KEY]
                    skipped = meta.raw_data.get(PERFORMANCE_CHECK_SKIPPED_KEY)
                    if isinstance(skipped, dict):
                        project.performance_check_skipped = str(skipped.get("reason") or "can't be checked")
            elif data is not None:
                project.metadata_error = "not a JSON object"
        elif item.name.lower() == OUTLINE_FILENAME:
            project.outline_file = item
            try:
                project.outline_missing_sections = missing_outline_sections(item)
                project.outline_has_cta = has_outline_cta(item)
            except OSError:
                project.outline_missing_sections = list(OUTLINE_SECTIONS)
        elif is_script_file(item):
            project.script_files.append(item)
        elif is_thumbnail_file(item):
            project.thumbnail_files.append(item)
        elif is_raw_video_file(item):
            project.raw_files.append(item)

    # Older than final.mp4, it belongs to a cut that was replaced (the skill then starts again)
    project.broll_started = broll_dir is not None and (
        project.final_file is None or broll_dir.stat().st_mtime >= project.final_file.stat().st_mtime
    )
    has_scheduled_date = bool(project.scheduled_date and project.scheduled_date.strip())
    is_ready = bool(project.final_file and project.has_metadata and project.thumbnail_files)

    # Determine stage
    check = project.performance_check or {}

    # Stage 10: Needs Repackaging (uploaded, the 48h performance check found its CTR below the
    # channel's 28-day CTR, its YouTube title & thumbnail still match the originals, and
    # repackaging wasn't skipped with `phantom meta skip-repackage`)
    if (
        project.yt_url
        and check.get("needs_repackaging")
        and not check.get("repackaged")
        and not check.get(REPACKAGING_SKIPPED_KEY)
    ):
        project.stage_num = REPACKAGE_STAGE
        project.stage_name = "Needs Repackaging"
        project.next_step = (
            f"Rework the title & thumbnail (or `phantom meta skip-repackage`): "
            f"{describe_performance_check(project.performance_check)}"
        )
        project.status_color = colors.RED

    # Stage 11: Repurpose (uploaded, no Shorts built from it yet)
    elif project.yt_url and not project.shorts_built:
        project.stage_num = REPURPOSE_STAGE
        project.stage_name = "Repurpose"
        if project.shorts_planned:
            project.next_step = (
                "Clips are ranked: set Decision = Selected in the Short Videos sheet, "
                "then run /repurpose-shorts again to render them"
            )
        else:
            project.next_step = "Turn it into Shorts: run /repurpose-shorts on this project"
        project.status_color = colors.MAGENTA

    # Stage 9: Uploaded (metadata.json contains a valid YouTube URL, Shorts built)
    elif project.yt_url:
        project.stage_num = UPLOADED_STAGE
        project.stage_name = "Uploaded"
        date_str = project.scheduled_date or project.uploaded_date
        if not date_str:
            date_info = ""
        elif date_str.strip()[:10] > date.today().isoformat():
            date_info = f" (Scheduled to go public: {date_str})"
        else:
            date_info = f" (Published: {date_str})"
        if check.get("repackaged"):
            check_info = (
                f" Repackaged ({describe_repackaging(check['repackaged'])}) after a below-average "
                f"performance check: {describe_performance_check(check)}"
            )
        elif check.get(REPACKAGING_SKIPPED_KEY):
            check_info = f" Repackaging skipped after a below-average performance check: {describe_performance_check(check)}"
        elif check:
            check_info = f" Performance check passed: {describe_performance_check(check)}"
        elif project.performance_check_skipped:
            check_info = f" Performance check skipped: {project.performance_check_skipped}"
        else:
            check_info = " Performance check runs 48h after publish."
        shorts_info = f" {project.shorts_built} Short(s) built."
        project.next_step = f"Video uploaded to YouTube{date_info}! All pipeline stages complete! 🚀{shorts_info}{check_info}"
        project.status_color = colors.GREEN

    # Stage 2: Needs Thumbnail (scripted or recorded, no thumbnail yet: however far the rest is)
    elif not project.thumbnail_files and (project.is_scripted or project.is_recorded):
        project.stage_num = THUMBNAIL_STAGE
        project.stage_name = "Needs Thumbnail"
        todo = ["Design the thumbnail (e.g. thumbnail.png)"]
        if not project.is_recorded:
            todo[0] += " before recording"
        elif project.edit_due:
            todo.append(PROCESS_TODO)
        else:
            if project.broll_due:
                todo.append(broll_todo(project))
            if not project.has_metadata:
                todo.append(metadata_todo(project))
        project.next_step = with_title_todo(project, " AND ".join(todo))
        project.status_color = colors.ORANGE

    # Stage 5: B-roll (final.mp4 exists, without B-roll, and this video isn't marked to go without; or it has no title)
    elif project.final_file and (project.broll_due or not project.has_title):
        project.stage_num = BROLL_STAGE
        project.stage_name = "B-roll"
        project.next_step = broll_todo(project) if project.broll_due else metadata_todo(project)
        project.status_color = colors.MAGENTA

    # Stage 8: Scheduled (ready to upload, with a publish date in metadata.json). An unfinished
    # project with a publish date stays at its real stage, with the date added to its next step.
    elif is_ready and has_scheduled_date:
        project.stage_num = 8
        project.stage_name = "Scheduled"
        project.next_step = with_title_todo(
            project, f"Upload video to YouTube (`phantom publish yt`); it goes public on {project.scheduled_date} 🚀"
        )
        project.status_color = colors.YELLOW

    # Stage 7: Ready to Schedule (final.mp4 + metadata.json + thumbnail(s))
    elif is_ready:
        project.stage_num = 7
        project.stage_name = "Ready to Schedule"
        project.next_step = with_title_todo(
            project, "Upload video to YouTube (`phantom publish yt`) or set publishDate in metadata.json"
        )
        project.status_color = colors.CYAN

    # Stage 6: Reviewed (B-roll settled, with a title and a thumbnail, metadata.json isn't complete)
    elif project.final_file:
        project.stage_num = 6
        project.stage_name = "Reviewed"
        project.next_step = metadata_todo(project)
        project.status_color = colors.PURPLE

    # Stage 4: Recorded (raw.mp4 present, no final.mp4)
    elif project.raw_files:
        project.stage_num = 4
        project.stage_name = "Recorded"
        project.next_step = PROCESS_TODO
        project.status_color = colors.MAGENTA

    # Stage 3: Needs Recording (scripted + thumbnail(s), no raw video files)
    elif project.is_scripted:
        project.stage_num = 3
        project.stage_name = "Needs Recording"
        project.next_step = "Record the video so it delivers on the thumbnail, and save it here as raw.mp4"
        project.status_color = colors.BLUE

    # Stage 1: New (No raw video files, and a filled-in outline.md is missing)
    else:
        project.stage_num = 1
        project.stage_name = "New"
        todo = []
        if not project.outline_file:
            todo.append(
                f"write {OUTLINE_FILENAME} with {' & '.join(f'# {s}' for s in OUTLINE_SECTIONS)} sections"
                f" and a {OUTLINE_CTA_MARKER} marker"
            )
        else:
            if project.outline_missing_sections:
                sections = " & ".join(f"# {s}" for s in project.outline_missing_sections)
                todo.append(f"fill in the {sections} section(s) of {OUTLINE_FILENAME}")
            if not project.outline_has_cta:
                todo.append(f"add a {OUTLINE_CTA_MARKER} marker to {OUTLINE_FILENAME} where the viewer should be asked to engage")
        project.next_step = f"Script the video ({'; '.join(todo)})"
        project.status_color = colors.GRAY

    if has_scheduled_date and project.stage_num <= 6:
        project.next_step += f" (scheduled to go public on {project.scheduled_date})"

    return project


def get_all_projects(projects_dir: Path) -> List[VideoProject]:
    """Find and analyze all project subdirectories in the projects directory."""
    if not projects_dir.exists() or not projects_dir.is_dir():
        return []

    projects = []
    for item in sorted(projects_dir.iterdir()):
        if item.is_dir() and not item.name.startswith("."):
            projects.append(analyze_project(item))
    
    return projects


# Display order, most actionable first: in-progress stages (1-6), then videos to repackage,
# then ready to schedule, scheduled, videos to repurpose into Shorts, and finally uploaded
# videos that need nothing more.
DISPLAY_ORDER = (1, 2, 3, 4, 5, 6, 10, 7, 8, 11, 9)


def sort_by_actionability(projects: List[VideoProject]) -> List[VideoProject]:
    """Sort projects for display by DISPLAY_ORDER, then by name within a stage."""
    return sorted(projects, key=lambda p: (DISPLAY_ORDER.index(p.stage_num), p.name.lower()))


def render_stage_bar(proj: VideoProject) -> str:
    """Render a visual step pipeline indicator checking actual completion of each step."""
    # Each is what the stage of that number waits for, checked by its own files
    steps = ["Outline", "Thumb", "Record", "Edit", "B-roll", "Details", "Ready", "Sched", "Upload"]
    edited = proj.final_file is not None
    complete = [
        proj.is_scripted or proj.is_recorded or proj.stage_num > 2,
        bool(proj.thumbnail_files),
        proj.is_recorded or proj.stage_num > 3,
        edited or proj.stage_num > 4,
        proj.stage_num > 5 or proj.broll_made or proj.broll_skipped,
        proj.stage_num > 6 or (edited and proj.has_metadata),
        proj.stage_num > 7 or (edited and proj.has_metadata and bool(proj.thumbnail_files)),
        proj.stage_num > 8 or bool(proj.yt_url) or bool(proj.uploaded_date),
        proj.stage_num == 9 or bool(proj.yt_url),
    ]
    parts = []
    for idx, (name, is_complete) in enumerate(zip(steps, complete), 1):
        if idx == proj.stage_num:
            parts.append(f"{colors.BOLD}{colors.GREEN}[{idx}:{name}]{colors.RESET}")
        elif is_complete:
            parts.append(f"{colors.GREEN}✓{idx}{colors.RESET}")
        else:
            parts.append(f"{colors.GRAY}{idx}:{name}{colors.RESET}")
    if proj.stage_num == REPACKAGE_STAGE:
        parts.append(f"{colors.BOLD}{colors.RED}[{REPACKAGE_STAGE}:Repack]{colors.RESET}")
    if proj.stage_num == REPURPOSE_STAGE:
        parts.append(f"{colors.BOLD}{colors.MAGENTA}[{REPURPOSE_STAGE}:Repurpose]{colors.RESET}")
    return " ➔ ".join(parts)


def print_terminal_summary(projects: List[VideoProject], projects_dir: Path, verbose: bool = False) -> None:
    """Print a clean, visually rich terminal summary of all video projects."""
    width = 78
    print(f"\n{colors.BOLD}{colors.CYAN}{'=' * width}{colors.RESET}")
    print(f"{colors.BOLD}{colors.WHITE} 🎬  YOUTUBE CONTENT PIPELINE SUMMARY{colors.RESET}")
    print(f"{colors.GRAY} Directory: {projects_dir}{colors.RESET}")
    print(f"{colors.BOLD}{colors.CYAN}{'=' * width}{colors.RESET}\n")

    if not projects:
        print(f"{colors.YELLOW}No project folders found in {projects_dir}{colors.RESET}\n")
        return

    stage_counts = {i: 0 for i in range(1, REPURPOSE_STAGE + 1)}

    for idx, proj in enumerate(projects, 1):
        stage_counts[proj.stage_num] += 1
        color = proj.status_color
        
        print(f"{colors.BOLD}{idx}. {proj.name}{colors.RESET}")
        print(f"   {stage_label(proj.stage_num)}: {color}{colors.BOLD}[{proj.stage_name}]{colors.RESET}")
        print(f"   Pipeline: {render_stage_bar(proj)}")
        print(f"   {colors.BOLD}➜ Next Step:{colors.RESET} {proj.next_step}")

        # Checklists for files (the .excalidraw script is optional, so it's only listed when present)
        file_statuses = []
        if proj.script_files:
            script_names = ", ".join([f.name for f in proj.script_files])
            file_statuses.append(f"{colors.GREEN}✓ script ({script_names}){colors.RESET}")

        if proj.has_outline:
            outline_status = f"{colors.GREEN}✓ {proj.outline_file.name}{colors.RESET}"
        elif proj.outline_file:
            missing = ", ".join([f"# {s}" for s in proj.outline_missing_sections]
                                + ([] if proj.outline_has_cta else [OUTLINE_CTA_MARKER]))
            outline_status = f"{colors.YELLOW}✗ {proj.outline_file.name} (missing/empty: {missing}){colors.RESET}"
        else:
            outline_status = f"{colors.GRAY}✗ {OUTLINE_FILENAME}{colors.RESET}"

        raw_info = f"{len(proj.raw_files)} raw file(s)" if proj.raw_files else "No raw files"
        final_status = f"{colors.GREEN}✓ {proj.final_file.name}{colors.RESET}" if proj.final_file else f"{colors.GRAY}✗ final.mp4{colors.RESET}"
        
        if proj.metadata_error:
            meta_status = f"{colors.RED}✗ metadata.json ({proj.metadata_error}){colors.RESET}"
        elif proj.metadata_file and (proj.metadata_missing_keys or proj.metadata_blank_resources):
            problems = []
            if proj.metadata_missing_keys:
                problems.append(f"missing: {', '.join(proj.metadata_missing_keys)}")
            if proj.metadata_blank_resources:
                problems.append(f"resource URLs needed: {', '.join(proj.metadata_blank_resources)}")
            meta_status = f"{colors.YELLOW}✗ metadata.json ({'; '.join(problems)}){colors.RESET}"
        elif proj.metadata_file:
            if proj.yt_url:
                date_str = proj.uploaded_date or proj.scheduled_date
                date_label = f" (Uploaded: {date_str})" if date_str else " (URL set)"
                meta_status = f"{colors.GREEN}✓ metadata.json{date_label}{colors.RESET}"
            elif proj.scheduled_date:
                meta_status = f"{colors.GREEN}✓ metadata.json (Scheduled: {proj.scheduled_date}){colors.RESET}"
            else:
                meta_status = f"{colors.GREEN}✓ metadata.json{colors.RESET}"
        else:
            meta_status = f"{colors.GRAY}✗ metadata.json{colors.RESET}"
        
        if proj.thumbnail_files:
            thumb_names = ", ".join([f.name for f in proj.thumbnail_files])
            thumb_status = f"{colors.GREEN}✓ thumbnail ({thumb_names}){colors.RESET}"
        else:
            thumb_status = f"{colors.GRAY}✗ thumbnail{colors.RESET}"

        file_statuses += [outline_status, raw_info, final_status, meta_status, thumb_status]
        print(f"   Files: {' | '.join(f'[{s}]' for s in file_statuses)}")

        if verbose and (proj.script_files or proj.raw_files or proj.thumbnail_files or proj.title):
            if proj.title:
                pending = "" if proj.title_reviewed else " (auto-picked, awaiting approval)"
                print(f"   {colors.GRAY}└── Video title: {proj.title}{pending}{colors.RESET}")
            if proj.script_files:
                script_names = ", ".join([f.name for f in proj.script_files])
                print(f"   {colors.GRAY}└── Script / Presentation: {script_names}{colors.RESET}")
            if proj.raw_files:
                raw_names = ", ".join([f.name for f in proj.raw_files])
                print(f"   {colors.GRAY}└── Raw footage: {raw_names}{colors.RESET}")

        print(f"{colors.GRAY}{'-' * width}{colors.RESET}")

    # Summary Statistics
    print(f"\n{colors.BOLD}{colors.WHITE}📊 PIPELINE OVERVIEW & STATS{colors.RESET}")
    print(f" Total Projects: {colors.BOLD}{len(projects)}{colors.RESET}")
    
    stat_line = (
        f" {colors.GRAY}New: {stage_counts[1]}{colors.RESET} | "
        f"{colors.ORANGE}Needs thumbnail: {stage_counts[THUMBNAIL_STAGE]}{colors.RESET} | "
        f"{colors.BLUE}Needs recording: {stage_counts[3]}{colors.RESET} | "
        f"{colors.MAGENTA}Recorded: {stage_counts[4]}{colors.RESET} | "
        f"{colors.MAGENTA}B-roll: {stage_counts[BROLL_STAGE]}{colors.RESET} | "
        f"{colors.PURPLE}Reviewed: {stage_counts[6]}{colors.RESET} | "
        f"{colors.CYAN}Ready: {stage_counts[7]}{colors.RESET} | "
        f"{colors.YELLOW}Scheduled: {stage_counts[8]}{colors.RESET} | "
        f"{colors.GREEN}Uploaded: {stage_counts[UPLOADED_STAGE]}{colors.RESET} | "
        f"{colors.RED}Repackage: {stage_counts[REPACKAGE_STAGE]}{colors.RESET} | "
        f"{colors.MAGENTA}Repurpose: {stage_counts[REPURPOSE_STAGE]}{colors.RESET}"
    )
    print(stat_line)

    # Everything but Uploaded still needs something from you
    action_needed = len(projects) - stage_counts[UPLOADED_STAGE]
    ready_to_sched = stage_counts[7]
    scheduled_cnt = stage_counts[8]
    uploaded_cnt = stage_counts[UPLOADED_STAGE]
    repackage_cnt = stage_counts[REPACKAGE_STAGE]
    repurpose_cnt = stage_counts[REPURPOSE_STAGE]
    
    if action_needed > 0:
        print(f"\n {colors.YELLOW}⚡ Action Required: {action_needed} video(s) in progress / awaiting next steps{colors.RESET}")
    if ready_to_sched > 0:
        print(f" {colors.CYAN}📋 Ready to Schedule: {ready_to_sched} video(s) fully reviewed with metadata & thumbnail!{colors.RESET}")
    if scheduled_cnt > 0:
        print(f" {colors.YELLOW}📅 Scheduled (Needs Upload): {scheduled_cnt} video(s) scheduled awaiting YouTube upload{colors.RESET}")
    if uploaded_cnt > 0:
        print(f" {colors.GREEN}🎉 Uploaded: {uploaded_cnt} video(s) published on YouTube!{colors.RESET}")
    if repackage_cnt > 0:
        print(f" {colors.RED}🔁 Needs Repackaging: {repackage_cnt} video(s) with CTR below the channel's 28-day CTR{colors.RESET}")
    if repurpose_cnt > 0:
        print(f" {colors.MAGENTA}✂️ Repurpose: {repurpose_cnt} uploaded video(s) with no Shorts yet (run /repurpose-shorts){colors.RESET}")

    print(f"\n{colors.BOLD}{colors.CYAN}{'=' * width}{colors.RESET}\n")


def print_concise_summary(projects: List[VideoProject]) -> None:
    """Print a concise one-line-per-project summary."""
    if not projects:
        print(f"{colors.YELLOW}No matching project folders found.{colors.RESET}")
        return
    for idx, proj in enumerate(projects, 1):
        color = proj.status_color
        print(f"{idx}. {proj.name} ({color}{stage_label(proj.stage_num)}: {proj.stage_name}{colors.RESET})")


def main():
    parser = argparse.ArgumentParser(
        description="Display summary of current YouTube video projects and pipeline stage."
    )
    parser.add_argument(
        "--dir", "-d", default=str(YT_PROJECTS_DIR),
        help=f"Path to YouTube projects directory (default: {YT_PROJECTS_DIR}).",
    )
    parser.add_argument("--new", action="store_true", help="Display only new stage projects (Stage 1).")
    parser.add_argument(
        "--needs-thumbnail", "--scripted", action="store_true",
        help="Display only projects without a thumbnail, recorded or not (Stage 2).",
    )
    parser.add_argument(
        "--pending", action="store_true",
        help="Display in-progress stages (Stages 2-6: Needs Thumbnail through Reviewed).",
    )
    parser.add_argument("--broll", action="store_true", help="Display only processed projects that still need B-roll, with or without a thumbnail.")
    parser.add_argument(
        "--finished", action="store_true",
        help="Display ready to schedule, scheduled, uploaded, needs-repackaging or repurpose projects (Stages 7-11).",
    )
    parser.add_argument(
        "--repackage", action="store_true", help="Display only projects that need repackaging (Stage 10).",
    )
    parser.add_argument(
        "--repurpose", action="store_true", help="Display only uploaded projects with no Shorts built yet (Stage 11).",
    )
    parser.add_argument("--json", action="store_true", help="Output summary in JSON format.")
    parser.add_argument("--less", "-l", action="store_true", help="Display a concise one-line-per-project summary.")
    parser.add_argument("--verbose", "-v", action="store_true", help="Show detailed file list for each project.")
    parser.add_argument("--no-sync", action="store_true", help="Skip syncing pipeline status with Google Sheets.")
    parser.add_argument(
        "--no-analytics",
        action="store_true",
        help="Skip the 48h performance check and repackaging check of uploaded videos "
             "(the performance check reads YouTube Studio).",
    )
    args = parser.parse_args()

    projects_dir = Path(args.dir).expanduser().resolve()
    all_projects = get_all_projects(projects_dir)
    if not args.no_analytics:
        all_projects = run_performance_checks(all_projects, quiet=args.json)
        all_projects = run_repackaging_checks(all_projects, quiet=args.json)

    filter_stages = set()
    if args.new:
        filter_stages.add(1)
    if args.needs_thumbnail:
        filter_stages.add(THUMBNAIL_STAGE)
    if args.pending:
        filter_stages.update([THUMBNAIL_STAGE, 3, 4, BROLL_STAGE, 6])
    if args.finished:
        filter_stages.update([7, 8, UPLOADED_STAGE, REPACKAGE_STAGE, REPURPOSE_STAGE])
    if args.repackage:
        filter_stages.add(REPACKAGE_STAGE)
    if args.repurpose:
        filter_stages.add(REPURPOSE_STAGE)

    if filter_stages or args.broll:
        projects = [p for p in all_projects if p.stage_num in filter_stages or (args.broll and p.broll_due)]
    else:
        projects = all_projects
    projects = sort_by_actionability(projects)

    if args.json:
        data = {
            "projects_dir": str(projects_dir),
            "total_projects": len(projects),
            "projects": [p.to_dict() for p in projects]
        }
        print(json.dumps(data, indent=2))
    elif args.less:
        print_concise_summary(projects)
    else:
        print_terminal_summary(projects, projects_dir, verbose=args.verbose)

    # Automatically synchronize project statuses with Google Sheets. Only for the real projects
    # folder: the sheet mirrors it, so syncing another folder would mark every project Archived.
    if not args.no_sync and projects_dir != YT_PROJECTS_DIR.resolve():
        print(f"Skipped the Google Sheets sync: {projects_dir} isn't the projects folder ({YT_PROJECTS_DIR}).", file=sys.stderr)
    elif not args.no_sync:
        if args.json:
            # stdout is the JSON, so the outcome goes to stderr
            try:
                sync_projects_to_sheet(all_projects)
            except Exception as e:
                print(f"Could not sync with Google Sheets: {e}", file=sys.stderr)
        else:
            try:
                print(f"{colors.CYAN}🔄 Syncing video projects with Google Sheets...{colors.RESET}", end="", flush=True)
                stats = sync_projects_to_sheet(all_projects)
                details = []
                if stats.get("added"):
                    details.append(f"{stats['added']} added")
                if stats.get("updated"):
                    details.append(f"{stats['updated']} updated")
                if stats.get("archived"):
                    details.append(f"{stats['archived']} archived")
                detail_str = f" ({', '.join(details)})" if details else " (all up to date)"
                print(f"\r{colors.GREEN}✓ Synced {stats['total']} project(s) with Google Sheets{detail_str}.{colors.RESET}\n")
            except Exception as e:
                print(f"\r{colors.YELLOW}⚠️ Note: Could not sync with Google Sheets: {e}{colors.RESET}\n")


if __name__ == "__main__":
    main()
