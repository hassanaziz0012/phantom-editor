#!/usr/bin/env python3
"""
Shorts sheet: the 'Short Videos' tab of the content calendar
=============================================================
One row per clip in a project's shorts/plan.json (ranked keep and maybe clips, then the
dropped ones), keyed by Project + Clip ID (see shorts/plan.py). This is where Shorts are
chosen: fill in Decision (Selected / Discarded), then `phantom shorts make --selected`
renders the Selected rows.

    phantom shorts sync [<project> ...] [--dry-run]

Sync rules:
  - Decision, Notes, Posted URLs and Publish date are never written.
  - Title is only written while empty, so a title edited in the sheet sticks.
  - Status goes Candidate -> Rendered when the clip's short.mp4 exists. Any other Status
    (Approved, Rejected, Scheduled, Posted) is left alone.
  - Every other column follows plan.json and the clip's folder.
  - A row whose clip is no longer in plan.json (after --replan) is kept, with Rank cleared
    and Verdict 'replaced'.
  - "Drive file ID" is written by shorts/drive.py, which every sync runs at the end: it uploads the
    Shorts waiting for review to a private Drive folder and deletes the copies no longer needed.
Columns are found by header name; missing headers are added at the end of row 1.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from projects.google_sheet_utils import column_letter, get_sheets_service, get_spreadsheet_id
from shared.paths import YT_PROJECTS_DIR
from shared.timecodes import format_timestamp
from shorts import plan as plans

SHEET_NAME = "Short Videos"
HEADERS = [
    "Project", "Clip ID", "Rank", "Score", "Verdict", "Duration (s)", "Decision", "Status", "Title",
    "Hook line", "Hook", "Alone", "Payoff", "Pull", "Idea", "Reason", "Transcript", "Source times",
    "B-roll", "Short path", "Long video URL", "Posted URLs", "Publish date", "Notes",
    "Drive file ID",
]
DECISION_OPTIONS = ["Selected", "Discarded"]
STATUS_OPTIONS = ["Candidate", "Rendered", "Approved", "Rejected", "Scheduled", "Posted"]
SELECTED = "Selected"
# Filled in by Hassan or by later steps (review gate, posting queue): sync never writes them.
NOT_SYNCED = {"decision", "notes", "posted urls", "publish date", "drive file id"}
FILL_ONCE = {"title"}
REPLACED = "replaced"




def _key(header: str) -> str:
    return header.strip().lower()


def _cell(value) -> str:
    """How a value reads back from the sheet, for comparing."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _a1(row: int, col: int) -> str:
    return f"'{SHEET_NAME}'!{column_letter(col)}{row}"


# ---------------------------------------------------------------- tab and headers

def _tab_id(service, sheet_id: str) -> int | None:
    meta = service.spreadsheets().get(spreadsheetId=sheet_id, fields="sheets.properties").execute()
    return next((s["properties"]["sheetId"] for s in meta["sheets"] if s["properties"]["title"] == SHEET_NAME), None)


def _dropdown(tab_id: int, col: int, options: list[str]) -> dict:
    return {"setDataValidation": {
        "range": {"sheetId": tab_id, "startRowIndex": 1, "startColumnIndex": col, "endColumnIndex": col + 1},
        "rule": {
            "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": o} for o in options]},
            "showCustomUi": True,
            "strict": True,
        },
    }}


def _read_headers(service, sheet_id: str) -> list[str]:
    res = service.spreadsheets().values().get(spreadsheetId=sheet_id, range=f"'{SHEET_NAME}'!1:1").execute()
    headers = [str(c).strip() for c in (res.get("values") or [[]])[0]]
    while headers and not headers[-1]:
        headers.pop()
    return headers


def ensure_headers(service, sheet_id: str) -> list[str]:
    """Creates the tab if needed and adds any missing header (with its dropdown). Returns row 1."""
    tab_id = _tab_id(service, sheet_id)
    requests = []
    if tab_id is None:
        reply = service.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": [{"addSheet": {
            "properties": {"title": SHEET_NAME, "gridProperties": {"frozenRowCount": 1}},
        }}]}).execute()
        tab_id = reply["replies"][0]["addSheet"]["properties"]["sheetId"]
        requests.append({"repeatCell": {
            "range": {"sheetId": tab_id, "startRowIndex": 0, "endRowIndex": 1},
            "cell": {"userEnteredFormat": {"textFormat": {"bold": True}}},
            "fields": "userEnteredFormat.textFormat.bold",
        }})
    headers = _read_headers(service, sheet_id)
    have = {_key(h) for h in headers}
    missing = [h for h in HEADERS if _key(h) not in have]
    if missing:
        service.spreadsheets().values().update(
            spreadsheetId=sheet_id, range=_a1(1, len(headers)),
            valueInputOption="RAW", body={"values": [missing]},
        ).execute()
        for h in missing:
            if h == "Decision":
                requests.append(_dropdown(tab_id, len(headers), DECISION_OPTIONS))
            elif h == "Status":
                requests.append(_dropdown(tab_id, len(headers), STATUS_OPTIONS))
            headers.append(h)
    if requests:
        service.spreadsheets().batchUpdate(spreadsheetId=sheet_id, body={"requests": requests}).execute()
    return headers


def read_rows(service, sheet_id: str, headers: list[str]) -> list[tuple[int, dict]]:
    """(sheet row number, {header key: text}) for every non-empty data row."""
    res = service.spreadsheets().values().get(
        spreadsheetId=sheet_id, range=f"'{SHEET_NAME}'!A2:{column_letter(len(headers) - 1)}",
    ).execute()
    out = []
    for n, row in enumerate(res.get("values", []), start=2):
        if not any(str(c).strip() for c in row):
            continue
        out.append((n, {_key(h): (str(row[i]).strip() if i < len(row) else "") for i, h in enumerate(headers)}))
    return out


# ---------------------------------------------------------------- rows from plan.json

def _fmt_time(t: float) -> str:
    """MM:SS.t (tenths), e.g. 01:00.0."""
    return format_timestamp(t, decimals=1)


def _long_url(project: Path) -> str:
    meta = project / "metadata.json"
    if meta.is_file():
        vid = json.loads(meta.read_text()).get("videoId")
        if vid:
            return f"https://youtu.be/{vid}"
    return ""


def _short_path(path: Path) -> str:
    home = str(Path.home())
    s = str(path)
    return "~" + s[len(home):] if s.startswith(home + "/") else s


def plan_rows(project: Path, plan: dict) -> list[dict]:
    """The sheet values (by header key) for every clip of the plan, in rank order, dropped last."""
    from shorts.make import build_segments, load_words, split_sentences

    words = load_words(project)
    sentences = split_sentences(words)
    long_url = _long_url(project)
    rows = []
    for rank, clip in plans.all_clips(plan):
        try:
            segments = build_segments(clip, sentences, words)
        except (ValueError, IndexError):
            segments = []
        try:
            hook = plans.sentence_range(clip.get("hook"), len(sentences))
        except ValueError:   # bad ranges from the LLM: the row still shows, without a hook
            hook = None
        scores = clip.get("scores") or {}
        folder = plans.find_clip_dir(project, clip)
        short = folder / "short.mp4" if folder else None
        meta = plans.load_meta(folder)
        rendered = bool(short and short.is_file())
        duration = clip.get("duration") or round(sum(s.duration for s in segments), 1)
        rows.append({
            "project": project.name,
            "clip id": clip["id"],
            "rank": rank if rank is not None else "",
            "score": clip.get("score", ""),
            "verdict": clip.get("verdict", "") or ("drop" if rank is None else ""),
            "duration (s)": duration,
            "title": clip.get("title", ""),
            "hook line": " ".join(sentences[i].text for i in range(hook[0], hook[1] + 1)) if hook else "",
            "hook": scores.get("hook", ""),
            "alone": scores.get("standalone", ""),
            "payoff": scores.get("payoff", ""),
            "pull": scores.get("pull", ""),
            "idea": clip.get("idea", ""),
            "reason": clip.get("reason", ""),
            "transcript": " … ".join(" ".join(w.text for w in s.words) for s in segments),
            "source times": ", ".join(f"{_fmt_time(s.start)}-{_fmt_time(s.end)}" for s in segments),
            "b-roll": {"short": "Short", "long": "Long-form"}.get(meta.get("broll_source"), "") if rendered else "",
            "short path": _short_path(short) if rendered else "",
            "long video url": long_url,
            "_rendered": rendered,
        })
    return rows


def _status(current: str, rendered: bool) -> str:
    if current in ("", "Candidate"):
        return "Rendered" if rendered else "Candidate"
    return current


# ---------------------------------------------------------------- sync

def read_sheet_state(service, sheet_id: str, dry_run: bool = False) -> tuple[list[str], list[tuple[int, dict]]]:
    """(headers, existing rows) of the tab. Read once and shared by every project of a sync."""
    if not dry_run:
        headers = ensure_headers(service, sheet_id)
        return headers, read_rows(service, sheet_id, headers)
    if _tab_id(service, sheet_id) is None:
        return list(HEADERS), []
    # a dry run adds no headers: use row 1 plus the missing ones
    headers = _read_headers(service, sheet_id)
    existing = read_rows(service, sheet_id, headers)
    headers += [h for h in HEADERS if _key(h) not in {_key(x) for x in headers}]
    return headers, existing


def plan_sync(project: Path, plan: dict | None, headers: list[str], existing: list[tuple[int, dict]],
              dry_run: bool = False) -> dict:
    """What syncing the project would change, without writing to the sheet.

    Returns the counts plus "cells" ([(row, col, value)] edits) and "new_rows" (rows to add, in header order).
    """
    project = Path(project).expanduser().resolve()
    if plan is None:
        plan = plans.load_plan(project)
        if plan is None:
            raise FileNotFoundError(f"{plans.plan_path(project)} not found: run `phantom shorts make --plan-only` first")
    if plans.assign_ids(plan, project, write_meta=not dry_run) and not dry_run:
        plans.save_plan(project, plan)

    col = {_key(h): i for i, h in enumerate(headers)}
    mine = {r["clip id"]: (n, r) for n, r in existing if r.get("project") == project.name}
    cells: list[tuple[int, int, object]] = []   # (row, col, value)
    new_rows: list[list] = []
    summary = {"added": 0, "updated": 0, "replaced": 0, "unchanged": 0}

    for want in plan_rows(project, plan):
        rendered = want.pop("_rendered")
        if want["clip id"] not in mine:
            want["status"] = "Rendered" if rendered else "Candidate"
            new_rows.append([want.get(_key(h), "") for h in headers])
            summary["added"] += 1
            continue
        n, have = mine.pop(want["clip id"])
        want["status"] = _status(have.get("status", ""), rendered)
        before = len(cells)
        for k, v in want.items():
            if k in NOT_SYNCED or k not in col:
                continue
            if k in FILL_ONCE and have.get(k):
                continue
            if _cell(v) != have.get(k, ""):
                cells.append((n, col[k], v))
        summary["updated" if len(cells) > before else "unchanged"] += 1

    for n, have in mine.values():   # rows whose clip left the plan
        if have.get("verdict") != REPLACED or have.get("rank"):
            cells += [(n, col["rank"], ""), (n, col["verdict"], REPLACED)]
            summary["replaced"] += 1

    summary["_cells"] = cells
    summary["new_rows"] = new_rows
    if dry_run:
        summary["cells"] = [(f"{column_letter(c)}{r}", v) for r, c, v in cells]
    return summary


def write_sync(service, sheet_id: str, headers: list[str], existing: list[tuple[int, dict]],
               cells: list[tuple[int, int, object]], new_rows: list[list]) -> None:
    """Writes the edits of one or more projects: one values.batchUpdate for the cells, one update for the new rows."""
    last_row = max((n for n, _ in existing), default=1)
    if cells:
        service.spreadsheets().values().batchUpdate(spreadsheetId=sheet_id, body={
            "valueInputOption": "RAW",
            "data": [{"range": _a1(r, c), "values": [[v]]} for r, c, v in cells],
        }).execute()
    if new_rows:
        service.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range=f"'{SHEET_NAME}'!A{last_row + 1}:{column_letter(len(headers) - 1)}{last_row + len(new_rows)}",
            valueInputOption="RAW", body={"values": new_rows},
        ).execute()


def sync_projects(projects: list[Path], service=None, spreadsheet_id: str | None = None,
                  dry_run: bool = False, plans_by_project: dict | None = None) -> list[tuple[Path, dict]]:
    """Syncs several projects with one read of the sheet and one write. Returns [(project, summary)].

    A project that fails to plan (no plan.json, say) doesn't stop the ones before it from being written;
    its error is raised after they are.
    """
    sheet_id = get_spreadsheet_id(spreadsheet_id)
    service = service or get_sheets_service()
    headers, existing = read_sheet_state(service, sheet_id, dry_run)
    results: list[tuple[Path, dict]] = []
    cells: list = []
    new_rows: list = []
    error = None
    for project in projects:
        try:
            summary = plan_sync(project, (plans_by_project or {}).get(project), headers, existing, dry_run)
        except Exception as e:
            error = e
            break
        cells += summary.pop("_cells")
        new_rows += summary["new_rows"]
        results.append((Path(project).expanduser().resolve(), summary))
    if not dry_run:
        write_sync(service, sheet_id, headers, existing, cells, new_rows)
        from shorts import drive
        # A tab that came back empty now holds only this sync's projects: too little to clean up by
        drive.sync_quietly(service, sheet_id, cleanup=bool(existing))
    if error:
        raise error
    return results


def sync_project(project: Path, plan: dict | None = None, service=None, spreadsheet_id: str | None = None,
                 dry_run: bool = False) -> dict:
    """Upserts the project's clips into the tab by Project + Clip ID. Returns counts of what changed."""
    project = Path(project).expanduser().resolve()
    [(_, summary)] = sync_projects([project], service, spreadsheet_id, dry_run, {project: plan} if plan else None)
    return summary


def selected_clips(project_name: str | None = None, service=None, spreadsheet_id: str | None = None,
                   ) -> dict[str, dict[str, str]]:
    """{project: {clip ID: sheet title}} of rows marked Selected that aren't rendered yet (Status empty or Candidate)."""
    sheet_id = get_spreadsheet_id(spreadsheet_id)
    service = service or get_sheets_service()
    if _tab_id(service, sheet_id) is None:
        return {}
    headers = _read_headers(service, sheet_id)
    out: dict[str, dict[str, str]] = {}
    for _, row in read_rows(service, sheet_id, headers):
        if row.get("decision") != SELECTED or row.get("status", "") not in ("", "Candidate"):
            continue
        if project_name and row.get("project") != project_name:
            continue
        out.setdefault(row.get("project", ""), {})[row.get("clip id", "")] = row.get("title", "")
    return out


def resolve_project(name_or_path: str) -> Path:
    """A project folder from a path or a name under the YT Projects folder."""
    p = Path(name_or_path).expanduser()
    if not p.is_dir() and (YT_PROJECTS_DIR / name_or_path).is_dir():
        p = YT_PROJECTS_DIR / name_or_path
    return p.resolve()


def print_summary(project: Path, s: dict, dry_run: bool) -> None:
    verb = "would add" if dry_run else "added"
    print(f"📊 {project.name}: {verb} {s['added']}, updated {s['updated']}, "
          f"marked replaced {s['replaced']}, unchanged {s['unchanged']} ('{SHEET_NAME}' tab)")
    if dry_run:
        for row in s["new_rows"]:
            print(f"   + {row[:9]}")
        for ref, v in s["cells"]:
            print(f"   ~ {ref} = {str(v)[:80]!r}")


def main() -> None:
    p = argparse.ArgumentParser(description=f"Sync Shorts clip candidates (shorts/plan.json) to the '{SHEET_NAME}' tab.")
    p.add_argument("projects", nargs="*",
                   help="Project folders or names (default: every project in the YT Projects folder with a shorts/plan.json)")
    p.add_argument("--dry-run", action="store_true", help="Show what would change without writing")
    p.add_argument("--sheet-id", default=None, help="Google Sheets ID (default: CONTENT_CALENDAR_SHEET_ID)")
    args = p.parse_args()

    projects = [resolve_project(x) for x in args.projects] or sorted(
        d for d in YT_PROJECTS_DIR.iterdir() if plans.plan_path(d).is_file()
    )
    if not projects:
        sys.exit("No project with a shorts/plan.json found.")
    for project, s in sync_projects(projects, spreadsheet_id=args.sheet_id, dry_run=args.dry_run):
        print_summary(project, s, args.dry_run)


if __name__ == "__main__":
    main()
