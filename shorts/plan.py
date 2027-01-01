"""
shorts/plan.json helpers: stable clip IDs and where each clip's folder is.

Ranks change on every --replan, so a clip is known by an ID built from its sentence ranges,
e.g. ``b45_48h46`` (body sentences 45-48, hook sentence 46). A re-plan that picks the same
ranges gets the same ID, so its sheet row (and the Decision on it) and its folder carry over.
The ID is stored in plan.json once and never recomputed, so editing a clip's ranges by hand
keeps its ID.

Folders are ``shorts/<id>-<slug>/``. Folders from before IDs (``shorts/NN-<slug>/``) are
linked to their clip through the clip's ``dir`` field.
"""

from __future__ import annotations

import json
import re
from contextlib import contextmanager
from pathlib import Path

from shared.jsonio import write_json_atomic
from shorts.locks import Busy, file_lock

PLAN_NAME = "plan.json"
# Kept outside the projects: touching a file in a finished project would count as working on it.
LOCK_FILE = Path.home() / ".cache" / "phantom-editor" / "shorts_files.lock"


@contextmanager
def files_lock():
    """Around every read-change-write of a plan.json or meta.json: several builders work on one project at once."""
    with file_lock(LOCK_FILE, 60, Busy("another Shorts command is still writing plan.json or meta.json")):
        yield


def plan_path(project: Path) -> Path:
    return project / "shorts" / PLAN_NAME


def load_plan(project: Path) -> dict | None:
    path = plan_path(project)
    return json.loads(path.read_text()) if path.is_file() else None


def save_plan(project: Path, plan: dict) -> None:
    write_json_atomic(plan_path(project), plan)


def save_clip_dir(project: Path, clip_id: str, name: str) -> None:
    """Stores a clip's folder name, leaving whatever else changed in plan.json meanwhile."""
    with files_lock():
        plan = load_plan(project)
        for _, clip in all_clips(plan) if plan else []:
            if clip.get("id") == clip_id and clip.get("dir") != name:
                clip["dir"] = name
                save_plan(project, plan)


def make_id(clip: dict) -> str:
    """``b<first>_<last>`` for the body, plus ``h<first>[_<last>]`` for a hook."""
    body = clip.get("body") or [0]
    out = f"b{int(body[0])}_{int(body[-1])}"
    hook = clip.get("hook")
    if hook:
        a, z = int(hook[0]), int(hook[-1])
        out += f"h{a}" + (f"_{z}" if z != a else "")
    return out


def all_clips(plan: dict) -> list[tuple[int | None, dict]]:
    """(rank, clip) for the ranked clips, then (None, clip) for the dropped ones."""
    return [(n, c) for n, c in enumerate(plan.get("clips", []), start=1)] + [
        (None, c) for c in plan.get("dropped", [])
    ]


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")[:40] or "clip"


def assign_ids(plan: dict, project: Path | None = None, write_meta: bool = True) -> bool:
    """Gives every clip without one an ID, and links pre-ID ``NN-<slug>`` folders. True if anything changed.

    Linking also stores the ID in the folder's meta.json, unless ``write_meta`` is False (dry runs).
    """
    changed = False
    taken = {c["id"] for _, c in all_clips(plan) if c.get("id")}
    for _, clip in all_clips(plan):
        if clip.get("id"):
            continue
        base = cid = make_id(clip)
        n = 2
        while cid in taken:   # two clips with the same ranges: only a duplicate the ranker missed
            cid, n = f"{base}x{n}", n + 1
        clip["id"] = cid
        taken.add(cid)
        changed = True
    if project is not None:
        changed |= _link_legacy_dirs(plan, project / "shorts", write_meta)
    return changed


def _link_legacy_dirs(plan: dict, shorts_dir: Path, write_meta: bool = True) -> bool:
    """A ranked clip whose rank names an old ``NN-*`` folder with the same title owns that folder."""
    changed = False
    for rank, clip in all_clips(plan):
        if rank is None or clip.get("dir"):
            continue
        for d in sorted(shorts_dir.glob(f"{rank:02d}-*")):
            meta_path = d / "meta.json"
            if not meta_path.is_file():
                continue
            meta = json.loads(meta_path.read_text())
            if meta.get("title") != clip.get("title"):
                continue
            clip["dir"] = d.name
            if write_meta and meta.get("id") != clip["id"]:
                meta["id"] = clip["id"]
                write_json_atomic(meta_path, meta)
            changed = True
            break
    return changed


def find_clip_dir(project: Path, clip: dict) -> Path | None:
    """The clip's existing folder, or None if it was never rendered."""
    shorts_dir = project / "shorts"
    if clip.get("dir") and (shorts_dir / clip["dir"]).is_dir():
        return shorts_dir / clip["dir"]
    if clip.get("id"):
        found = sorted(shorts_dir.glob(f"{clip['id']}-*"))
        if found:
            return found[0]
    return None


def find_folder(project: Path, clip_id: str) -> Path | None:
    """The folder of the clip with this ID: through the plan (its ``dir`` also covers legacy NN-slug folders), else by name."""
    try:
        plan = load_plan(project)
    except (OSError, ValueError):
        plan = None
    for _, clip in all_clips(plan) if plan else []:
        if clip.get("id") == clip_id and (folder := find_clip_dir(project, clip)):
            return folder
    found = sorted((project / "shorts").glob(f"{clip_id}-*"))
    return next((f for f in found if f.is_dir()), None)


def load_meta(folder: Path | None) -> dict:
    """The folder's meta.json, or {} when there is no folder or file yet."""
    path = folder / "meta.json" if folder else None
    return json.loads(path.read_text()) if path and path.is_file() else {}


def update_meta(folder: Path, **fields) -> dict:
    """Changes only these fields of the folder's meta.json (None removes one). Returns the new content."""
    with files_lock():
        meta = load_meta(folder)
        meta.update(fields)
        meta = {k: v for k, v in meta.items() if k not in fields or v is not None}
        write_json_atomic(folder / "meta.json", meta)
    return meta


def clear_rerendered(folder: Path, mark) -> None:
    """Removes meta.json's `rerendered` mark, unless it was rendered yet again since ``mark`` was read."""
    with files_lock():
        meta = load_meta(folder)
        if meta.get("rerendered") == mark:
            del meta["rerendered"]
            write_json_atomic(folder / "meta.json", meta)


def uploaded_id(meta: dict) -> str | None:
    """The Short's YouTube video ID, once it's uploaded."""
    return (meta.get("youtube") or {}).get("video_id")


def sentence_range(value, n: int) -> tuple[int, int] | None:
    """A clip's ``body`` / ``hook`` ([first] or [first, last] sentence numbers) clamped to n sentences; None if empty.
    Raises ValueError on anything else (bad ranges from the LLM)."""
    if not value:
        return None
    if (not isinstance(value, (list, tuple)) or len(value) not in (1, 2)
            or not all(isinstance(v, (int, float)) and not isinstance(v, bool) and v == int(v) for v in value)):
        raise ValueError(f"expected a list of 1-2 sentence numbers, got {value!r}")
    a, b = int(value[0]), int(value[-1])
    return (max(0, min(a, b)), min(n - 1, max(a, b)))


def clip_dir(project: Path, clip: dict) -> Path:
    """Where the clip renders: its existing folder, else ``shorts/<id>-<slug>``."""
    slug = slugify(clip.get("title") or clip.get("idea"))
    return find_clip_dir(project, clip) or project / "shorts" / f"{clip['id']}-{slug}"


def pick(plan: dict, tokens: list[str]) -> list[tuple[int | None, dict]]:
    """Clips named by rank (``3``) or ID (``b45_48h46``), in the order given. Raises ValueError on an unknown one."""
    clips = all_clips(plan)
    by_id = {c.get("id"): (r, c) for r, c in clips}
    out = []
    for t in tokens:
        t = t.strip()
        if not t:
            continue
        if t.isdigit():
            n = int(t)
            if not 1 <= n <= len(plan.get("clips", [])):
                raise ValueError(f"no clip ranked {n} (the plan has {len(plan.get('clips', []))})")
            out.append((n, plan["clips"][n - 1]))
        elif t in by_id:
            out.append(by_id[t])
        else:
            raise ValueError(f"no clip with ID {t!r} in plan.json")
    return out
