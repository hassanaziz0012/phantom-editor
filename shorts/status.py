#!/usr/bin/env python3
"""
Approve or reject rendered Shorts.

    phantom shorts status [<project>]                          list the project's rows
    phantom shorts status [<project>] --approve <ids|all> --reject <ids> [--dry-run]

Sets Status (Approved / Rejected) on the project's rows of the 'Short Videos' tab and `status`
(approved / rejected) in each clip's meta.json. `all` = every Rendered row not named in --reject.
A rejected Short's private Drive copy (shorts/drive.py) is deleted.
The project defaults to the current directory, like `phantom shorts make`.
"""

from __future__ import annotations

import argparse
import json
import sys

from projects.google_sheet_utils import get_sheets_service, get_spreadsheet_id
from shorts import drive, sheet
from shorts.plan import find_folder, load_meta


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
    p.add_argument("--sheet-id", default=None, help="Google Sheets ID (default: CONTENT_CALENDAR_SHEET_ID)")
    args = p.parse_args()

    project = sheet.resolve_project(args.project)
    service = get_sheets_service()
    sheet_id = get_spreadsheet_id(args.sheet_id)
    headers = sheet._read_headers(service, sheet_id)
    rows = [(n, r) for n, r in sheet.read_rows(service, sheet_id, headers) if r.get("project") == project.name]
    if not rows:
        sys.exit(f"No rows for {project.name} in the '{sheet.SHEET_NAME}' tab.")

    if not args.approve and not args.reject:
        for _, r in rows:
            print(f"{r['clip id']:<17} {r['status'] or '-':<10} {r['decision'] or '-':<9} {r['title']}")
        return

    reject = set(_ids(args.reject))
    approve_all = args.approve == "all"
    approve = set() if approve_all else set(_ids(args.approve))
    known = {r["clip id"] for _, r in rows}
    unknown = (reject | approve) - known
    if unknown:
        sys.exit(f"❌ Not in the sheet for {project.name}: {', '.join(sorted(unknown))}")
    if reject & approve:
        sys.exit(f"❌ In both --approve and --reject: {', '.join(sorted(reject & approve))}")

    status_col = headers.index("Status")
    data = []
    changed = set()
    for n, r in rows:
        cid, old = r["clip id"], r["status"]
        if cid in reject:
            new = "Rejected"
        elif cid in approve or (approve_all and old == "Rendered"):
            new = "Approved"
        else:
            continue
        if new == "Approved" and old != new and not args.skip_qc:
            failed = _qc_failures(project, find_folder(project, cid))
            if failed:
                print(f"❌ {cid:<15} not approved: the render QC fails (re-render it, or --skip-qc):")
                for line in failed:
                    print(f"     {line}")
                continue
        print(f"{cid:<17} {old or '-'} -> {new}")
        if old == new:
            continue
        data.append({"range": f"'{sheet.SHEET_NAME}'!{sheet.column_letter(status_col)}{n}", "values": [[new]]})
        changed.add((project.name, cid))
        folder = find_folder(project, cid)
        meta_path = folder / "meta.json" if folder else None
        has_meta = bool(meta_path and meta_path.is_file())
        if has_meta and not args.dry_run:
            meta = load_meta(folder)
            meta["status"] = new.lower()
            meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False))
        elif not has_meta:
            print(f"   (no meta.json for {cid}: sheet only)")
    if data and not args.dry_run:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=sheet_id, body={"valueInputOption": "RAW", "data": data}).execute()
        drive.cleanup_clips(service, sheet_id, changed)
    if not data:
        print("Nothing to change.")


if __name__ == "__main__":
    main()
