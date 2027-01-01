#!/usr/bin/env python3
"""
Approve or reject rendered Shorts.

    phantom shorts status [<project>]                          list the project's rows
    phantom shorts status [<project>] --approve <ids|all> --reject <ids> [--dry-run]

Sets Status (Approved / Rejected) on the project's rows of the 'Short Videos' tab and `status`
(approved / rejected) in each clip's meta.json. `all` = every Rendered row not named in --reject.
A Short that's already on YouTube (Scheduled or Posted) is not rejected: that wouldn't stop it going public.
A rejected Short's private Drive copy (shorts/drive.py) is deleted.
The project defaults to the current directory, like `phantom shorts make`.
"""

from __future__ import annotations

import argparse
import sys

from projects.google_sheet_utils import get_sheets_service, get_spreadsheet_id
from shorts import drive, sheet
from shorts.locks import Busy
from shorts.plan import find_folder, load_meta, update_meta, uploaded_id


def _ids(text: str | None) -> list[str]:
    return [x.strip() for x in (text or "").split(",") if x.strip()]


def _qc_failures(project, folder) -> list[str]:
    """The render QC's failures for a Short's folder (qc/suite.py short_checks; cached per file)."""
    if folder is None or not (folder / "short.mp4").is_file():
        return []
    from qc import suite
    cache = suite.Cache(project)
    try:
        results = suite.short_checks(folder, project, cache)
    finally:
        cache.save()
    return [f"{r.check}: {r.detail} [{', '.join(r.issues)}]" for r in results if r.failed]


def main() -> None:
    p = argparse.ArgumentParser(description="Approve or reject rendered Shorts (sheet Status + meta.json).")
    p.add_argument("project", nargs="?", default=".", help="Project folder or name (default: current directory)")
    p.add_argument("--approve", help="Clip IDs (comma-separated) to mark Approved, or 'all' (every Rendered row not rejected)")
    p.add_argument("--reject", help="Clip IDs (comma-separated) to mark Rejected")
    p.add_argument("--dry-run", action="store_true", help="Show the changes without writing")
    p.add_argument("--skip-qc", action="store_true", help="Approve even if a Short fails the render QC")
    p.add_argument("--sheet-id", help="Google Sheets ID (default: CONTENT_CALENDAR_SHEET_ID)")
    args = p.parse_args()

    project = sheet.resolve_project(args.project)
    service = get_sheets_service()
    sheet_id = get_spreadsheet_id(args.sheet_id)
    if not args.approve and not args.reject:
        for r in _project_rows(service, sheet_id, project):
            print(f"{r['clip id']:<17} {r['status'] or '-':<10} {r['decision'] or '-':<9} {r['title']}")
        return
    if args.dry_run:
        _change(args, service, sheet_id, project)
        return
    try:
        with sheet.sheet_lock():   # so a Short being uploaded right now isn't marked Rejected on its way out
            changed = _change(args, service, sheet_id, project)
    except Busy as e:
        sys.exit(f"❌ {e}")
    drive.cleanup_clips(service, sheet_id, changed)


def _project_rows(service, sheet_id: str, project) -> list[dict]:
    headers = sheet._read_headers(service, sheet_id)
    rows = [r for _, r in sheet.read_rows(service, sheet_id, headers) if r.get("project") == project.name]
    if not rows:
        sys.exit(f"No rows for {project.name} in the '{sheet.SHEET_NAME}' tab.")
    return rows


def _change(args, service, sheet_id: str, project) -> set[sheet.Key]:
    """Approves and rejects the clips the arguments name. Returns the ones whose Status changed."""
    rows = _project_rows(service, sheet_id, project)
    reject = set(_ids(args.reject))
    approve_all = args.approve == "all"
    approve = set() if approve_all else set(_ids(args.approve))
    known = {r["clip id"] for r in rows}
    unknown = (reject | approve) - known
    if unknown:
        sys.exit(f"❌ Not in the sheet for {project.name}: {', '.join(sorted(unknown))}")
    if reject & approve:
        sys.exit(f"❌ In both --approve and --reject: {', '.join(sorted(reject & approve))}")

    values: dict[sheet.Key, dict[str, object]] = {}
    for r in rows:
        cid, old = r["clip id"], r["status"]
        if cid in reject:
            new = "Rejected"
        elif cid in approve or (approve_all and old == "Rendered"):
            new = "Approved"
        else:
            continue
        folder = find_folder(project, cid)
        meta = load_meta(folder)
        if new == "Rejected" and (old in ("Scheduled", "Posted") or uploaded_id(meta)):
            print(f"❌ {cid:<15} not rejected: it's already on YouTube:")
            print("     Rejecting it here wouldn't stop it going public. First unschedule or delete it in YouTube "
                  "Studio, then set its Status to Rejected in the sheet")
            continue
        rerendered = bool(meta.get("rerendered"))   # approved before the latest render: this approval is a new one
        if new == "Approved" and (old != new or rerendered) and not args.skip_qc:
            failed = _qc_failures(project, folder)
            if failed:
                print(f"❌ {cid:<15} not approved: the render QC fails (re-render it, or --skip-qc):")
                for line in failed:
                    print(f"     {line}")
                continue
        print(f"{cid:<17} {old or '-'} -> {new}")
        if old == new and not rerendered:
            continue
        values[project.name, cid] = {"status": new}
        if not (folder and (folder / "meta.json").is_file()):
            print(f"   (no meta.json for {cid}: sheet only)")
        elif not args.dry_run:
            update_meta(folder, status=new.lower(), rerendered=None)
    if not args.dry_run:
        for _, cid in sorted(sheet.write_values(service, sheet_id, values)):
            print(f"⚠️  {cid}: its row is gone from the sheet, so its Status wasn't saved there")
    if not values:
        print("Nothing to change.")
    return set(values)


if __name__ == "__main__":
    main()
