"""
One trip to Google Sheets for app/sheets.py, as its own process: writes the edits it's given on
stdin, reads both tabs back, and prints one line of JSON.

Rows move (the phone app and `phantom ideas archive` change them too), so every edit finds its row
by key in a fresh read, and is only reported as written once a second read shows it there.
"""

import json
import sys

IDEA_COLUMNS = {"idea": ("idea", "title"), "source type": ("type",), "source": ("source",), "score": ("score", "confidence"),
                "formats": ("format",), "decision": ("decision",), "reason": ("reason",)}


def idea_columns(headers: list[str]) -> dict[str, int]:
    """Our field names -> column, by header words like ideas/export_ideas_to_sheet.py does."""
    out: dict[str, int] = {}
    for i, header in enumerate(headers):
        name = header.strip().lower()
        for field, words in IDEA_COLUMNS.items():
            if field not in out and any(w in name for w in words):
                out[field] = i
                break
    return out


def read_ideas(service, sheet_id: str) -> tuple[dict[str, int], list[tuple[int, dict]]]:
    from ideas.export_ideas_to_sheet import IDEAS_SHEET_NAME
    grid = service.spreadsheets().values().get(spreadsheetId=sheet_id, range=f"'{IDEAS_SHEET_NAME}'!A1:ZZ").execute().get("values", [])
    if not grid:
        return {}, []
    columns = idea_columns([str(h) for h in grid[0]])
    rows = []
    for n, cells in enumerate(grid[1:], start=2):
        row = {field: str(cells[i]).strip() if i < len(cells) else "" for field, i in columns.items()}
        if row.get("idea"):
            rows.append((n, row))
    return columns, rows


def read_shorts(service, sheet_id: str) -> tuple[dict[str, int], list[tuple[int, dict]]]:
    from shorts import sheet
    if sheet._tab_id(service, sheet_id) is None:
        return {}, []
    headers = sheet._read_headers(service, sheet_id)
    return {h.strip().lower(): i for i, h in enumerate(headers)}, sheet.read_rows(service, sheet_id, headers) if headers else []


def find_row(rows: list[tuple[int, dict]], key: dict) -> tuple[int, dict] | None:
    return next(((n, r) for n, r in rows if all(r.get(k, "").strip() == v for k, v in key.items())), None)


def sync(service, sheet_id: str, edits: list[dict]) -> dict:
    from ideas.export_ideas_to_sheet import IDEAS_SHEET_NAME
    from projects.google_sheet_utils import column_letter
    from shorts.sheet import SHEET_NAME

    names = {"ideas": IDEAS_SHEET_NAME, "shorts": SHEET_NAME}
    readers = {"ideas": read_ideas, "shorts": read_shorts}
    tabs = {tab: read(service, sheet_id) for tab, read in readers.items()}
    written, missing, cells = [], [], []
    for edit in edits:
        columns, rows = tabs[edit["tab"]]
        found = find_row(rows, edit["key"])
        if found is None or edit["field"] not in columns:
            missing.append(edit["id"])
        elif found[1].get(edit["field"], "") == edit["value"]:
            written.append(edit["id"])
        else:
            cells.append((edit, f"'{names[edit['tab']]}'!{column_letter(columns[edit['field']])}{found[0]}"))
    if cells:
        service.spreadsheets().values().batchUpdate(spreadsheetId=sheet_id, body={
            "valueInputOption": "RAW", "data": [{"range": place, "values": [[edit["value"]]]} for edit, place in cells],
        }).execute()
        tabs = {tab: read(service, sheet_id) for tab, read in readers.items()}
        for edit, _ in cells:
            found = find_row(tabs[edit["tab"]][1], edit["key"])
            # One that isn't there (the row moved at that very moment) stays queued and is tried again
            if found and found[1].get(edit["field"], "") == edit["value"].strip():
                written.append(edit["id"])
    return {"written": written, "missing": missing, **{tab: [r for _, r in rows] for tab, (_, rows) in tabs.items()}}


def main() -> None:
    try:
        from projects.google_sheet_utils import get_sheets_service, get_spreadsheet_id
        request = json.load(sys.stdin)
        reply = sync(get_sheets_service(), get_spreadsheet_id(), request.get("edits") or [])
    except Exception as e:
        reply = {"error": f"{type(e).__name__}: {e}"}
    print(json.dumps(reply, ensure_ascii=False))


if __name__ == "__main__":
    main()
