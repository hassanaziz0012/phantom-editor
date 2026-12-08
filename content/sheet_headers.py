"""The "make sure the tab has a header row" step shared by the Ideas and Written sheet helpers."""

from __future__ import annotations

from typing import List, Tuple


def ensure_header_row(service, spreadsheet_id: str, sheet_name: str, default_headers: List[str]) -> Tuple[List[str], bool]:
    """Returns (headers, created): row 1 of the tab, writing ``default_headers`` first if it is empty."""
    result = service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id,
        range=f"{sheet_name}!A1:ZZ1",
    ).execute()
    rows = result.get("values", [])

    if not rows or not any(str(c).strip() for c in rows[0]):
        service.spreadsheets().values().update(
            spreadsheetId=spreadsheet_id,
            range=f"{sheet_name}!A1",
            valueInputOption="USER_ENTERED",
            body={"values": [default_headers]},
        ).execute()
        return list(default_headers), True

    headers = [str(c).strip() for c in rows[0]]
    while headers and not headers[-1]:
        headers.pop()
    return headers, False
