"""
One trip to Google Sheets for app/sheets.py, as its own process: writes the edits it's given on
stdin, reads both tabs back, and prints one line of JSON.

Rows move (the phone app and `phantom ideas archive` change them too), so every edit finds its row
by key in a fresh read, and is only reported as written once a second read shows it there.
The same idea can be in the tab more than once. An edit goes to every copy: one left blank would come back as a new idea.
An edit carries what its cell held before ("old"). When no copy holds that any more, someone changed it meanwhile: the sheet
keeps its value, and the edit is reported as kept.
An edit of the field "new row" adds its idea to the end of the Ideas tab, unless it's there already.
"""

import json
import sys

IDEA_COLUMNS = {"idea": ("idea", "title"), "source type": ("type",), "source": ("source",), "score": ("score", "confidence"),
                "formats": ("format",), "decision": ("decision",), "reason": ("reason",)}
NEW = "new row"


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


def find_rows(rows: list[tuple[int, dict]], key: dict) -> list[tuple[int, dict]]:
    """Every row with this key, not only the first."""
    return [(n, r) for n, r in rows if all(r.get(k, "").strip() == v for k, v in key.items())]


def add_ideas(service, sheet_id: str, rows: list[tuple[int, dict]], edits: list[dict]) -> None:
    """Adds the ideas he typed in to the end of the tab, except those that are there already."""
    from ideas.export_ideas_to_sheet import IDEAS_SHEET_NAME, ensure_ideas_sheet_headers
    from projects.google_sheet_utils import column_letter

    new = [e for e in edits if not find_rows(rows, e["key"])]
    if not new:
        return
    headers = ensure_ideas_sheet_headers(service, sheet_id)
    columns = idea_columns(headers)
    grid = []
    for edit in new:
        cells = {**edit["key"], "source type": edit["value"]}
        if any(value and field not in columns for field, value in cells.items() if field != "source type"):
            raise ValueError("The Ideas tab has no column for the idea or its source")
        grid.append([next((cells.get(f, "") for f, at in columns.items() if at == i), "") for i in range(len(headers))])
    # OVERWRITE fills the empty rows below the table, which already carry the dropdowns (see export_ideas_to_sheet).
    # RAW: what he typed stays as it is, also when it starts with = or looks like a date.
    service.spreadsheets().values().append(
        spreadsheetId=sheet_id, range=f"'{IDEAS_SHEET_NAME}'!A:{column_letter(len(headers) - 1)}",
        valueInputOption="RAW", insertDataOption="OVERWRITE", body={"values": grid},
    ).execute()


def sync(service, sheet_id: str, edits: list[dict]) -> dict:
    from ideas.export_ideas_to_sheet import IDEAS_SHEET_NAME
    from projects.google_sheet_utils import column_letter
    from shorts.sheet import SHEET_NAME

    names = {"ideas": IDEAS_SHEET_NAME, "shorts": SHEET_NAME}
    readers = {"ideas": read_ideas, "shorts": read_shorts}
    written, missing, kept, waiting, tabs = [], [], [], [], {}
    adds = [e for e in edits if e["field"] == NEW]
    if adds:
        add_ideas(service, sheet_id, read_ideas(service, sheet_id)[1], adds)
        written += [e["id"] for e in adds]   # Google confirmed the rows: adding them again would double them
    for tab, read in readers.items():
        columns, rows = tabs[tab] = read(service, sheet_id)   # right before its write, so rows have no time to move in between
        cells = []
        for edit in edits:
            if edit["tab"] != tab or edit["field"] == NEW:
                continue
            found = find_rows(rows, edit["key"])
            if not found or edit["field"] not in columns:
                missing.append(edit["id"])
                continue
            there = [row.get(edit["field"], "") for _, row in found]
            other = [n for (n, _), value in zip(found, there) if value != edit["value"]]
            if not other:
                written.append(edit["id"])
            elif edit.get("old") and not {value.strip() for value in edit["old"]} & set(there):
                kept.append({"id": edit["id"], "value": next(value for value in there if value != edit["value"])})
            else:
                waiting.append(edit)
                column = column_letter(columns[edit["field"]])
                cells += [{"range": f"'{names[tab]}'!{column}{n}", "values": [[edit["value"]]]} for n in other]
        if cells:
            service.spreadsheets().values().batchUpdate(
                spreadsheetId=sheet_id, body={"valueInputOption": "RAW", "data": cells},
            ).execute()
    if waiting:
        tabs = {tab: read(service, sheet_id) for tab, read in readers.items()}
        for edit in waiting:
            found = find_rows(tabs[edit["tab"]][1], edit["key"])
            # One that isn't there (the row moved at that very moment) stays queued and is tried again
            if found and all(row.get(edit["field"], "") == edit["value"].strip() for _, row in found):
                written.append(edit["id"])
    return {"written": written, "missing": missing, "kept": kept, **{tab: [r for _, r in rows] for tab, (_, rows) in tabs.items()}}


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
