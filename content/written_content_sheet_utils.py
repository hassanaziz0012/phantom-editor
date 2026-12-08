#!/usr/bin/env python3
"""
Written Content Google Sheets Utility Module
============================================
Handles interaction with the 'Written' tab in the Google Sheets Content Calendar.

Columns:
  - Post: Text content of the generated post
  - Platform: Dropdown (LinkedIn, Substack, Twitter, Threads)
  - Status: Dropdown (Draft, Reviewed, Posted)
  - URL: Direct link to published post (empty initially)
  - Media: Image ideas or media descriptions for the post
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional

from content.sheet_headers import ensure_header_row
from projects.google_sheet_utils import column_letter, escape_formula, get_sheets_service, get_spreadsheet_id

WRITTEN_SHEET_NAME = "Written"
DEFAULT_WRITTEN_HEADERS = ["Post", "Platform", "Status", "URL", "Media"]

# Standard canonical platform names matching dropdown data validation
PLATFORM_CANONICAL = {
    "linkedin": "LinkedIn",
    "substack": "Substack",
    "twitter": "Twitter",
    "threads": "Threads",
}

VALID_STATUSES = ["Draft", "Reviewed", "Posted"]
DEFAULT_STATUS = "Draft"


@dataclass
class WrittenPostRecord:
    row_index: int  # 1-based row index in Google Sheet
    post: str = ""
    platform: str = "LinkedIn"
    status: str = "Draft"
    url: str = ""
    media: str = ""


def format_platform(platform: str) -> str:
    """
    Normalizes platform name to match the Google Sheet dropdown options:
    'LinkedIn', 'Substack', 'Twitter', 'Threads'.
    """
    clean = platform.strip().lower()
    if clean in PLATFORM_CANONICAL:
        return PLATFORM_CANONICAL[clean]

    # Check for prefix or substring match
    for k, v in PLATFORM_CANONICAL.items():
        if clean.startswith(k) or k in clean:
            return v

    return platform.capitalize()


def ensure_written_sheet_headers(
    service=None,
    spreadsheet_id: Optional[str] = None,
    sheet_name: str = WRITTEN_SHEET_NAME,
) -> List[str]:
    """
    Checks if the Written sheet has a header row. If empty, initializes DEFAULT_WRITTEN_HEADERS.
    Returns the current headers list.
    """
    sheet_id = get_spreadsheet_id(spreadsheet_id)
    if service is None:
        service = get_sheets_service()

    return ensure_header_row(service, sheet_id, sheet_name, DEFAULT_WRITTEN_HEADERS)[0]


def parse_written_header_mapping(headers: List[str]) -> Dict[str, int]:
    """Maps field names to column indexes in the Written sheet."""
    mapping = {
        "post": -1,
        "platform": -1,
        "status": -1,
        "url": -1,
        "media": -1,
    }
    for idx, h in enumerate(headers):
        h_norm = h.strip().lower()
        if h_norm == "post" and mapping["post"] == -1:
            mapping["post"] = idx
        elif h_norm == "platform" and mapping["platform"] == -1:
            mapping["platform"] = idx
        elif h_norm in ("status", "state") and mapping["status"] == -1:
            mapping["status"] = idx
        elif h_norm in ("url", "link") and mapping["url"] == -1:
            mapping["url"] = idx
        elif h_norm in ("media", "image", "images") and mapping["media"] == -1:
            mapping["media"] = idx

    # Fallback to default header indices if not identified
    if mapping["post"] == -1 and len(headers) > 0:
        mapping["post"] = 0
    if mapping["platform"] == -1 and len(headers) > 1:
        mapping["platform"] = 1
    if mapping["status"] == -1 and len(headers) > 2:
        mapping["status"] = 2
    if mapping["url"] == -1 and len(headers) > 3:
        mapping["url"] = 3
    if mapping["media"] == -1 and len(headers) > 4:
        mapping["media"] = 4

    return mapping


def append_written_post(
    post: str,
    platform: str,
    media: str = "",
    status: str = DEFAULT_STATUS,
    url: str = "",
    spreadsheet_id: Optional[str] = None,
    sheet_name: str = WRITTEN_SHEET_NAME,
    service=None,
) -> WrittenPostRecord:
    """
    Appends a new written post to the 'Written' sheet tab.
    - Matches Platform dropdown capitalization (e.g. 'LinkedIn', 'Substack').
    - Status defaults to 'Draft'.
    - Media receives generated image ideas or media description.
    """
    sheet_id = get_spreadsheet_id(spreadsheet_id)
    if service is None:
        service = get_sheets_service()

    headers = ensure_written_sheet_headers(service, sheet_id, sheet_name)
    col_map = parse_written_header_mapping(headers)

    norm_platform = format_platform(platform)
    norm_status = status.strip().capitalize() if status else DEFAULT_STATUS
    if norm_status not in VALID_STATUSES:
        # If unknown status, default to Draft to satisfy dropdown validation
        norm_status = DEFAULT_STATUS

    row_len = max(len(headers), max(col_map.values()) + 1 if col_map else len(DEFAULT_WRITTEN_HEADERS))
    row_data = [""] * row_len

    if col_map["post"] >= 0:
        row_data[col_map["post"]] = escape_formula(post)
    if col_map["platform"] >= 0:
        row_data[col_map["platform"]] = escape_formula(norm_platform)
    if col_map["status"] >= 0:
        row_data[col_map["status"]] = norm_status
    if col_map["url"] >= 0:
        row_data[col_map["url"]] = escape_formula(url)
    if col_map["media"] >= 0:
        row_data[col_map["media"]] = escape_formula(media)

    # Find the next available empty row (starting from row 2) so we preserve
    # the user's existing pre-formatted dropdown smart chips and styles.
    res = service.spreadsheets().values().get(
        spreadsheetId=sheet_id,
        range=f"{sheet_name}!A2:A",
    ).execute()
    rows = res.get("values", [])

    target_row = 2
    for idx, r in enumerate(rows, start=2):
        if not r or not str(r[0]).strip():
            target_row = idx
            break
    else:
        target_row = len(rows) + 2

    # Update the target row in place using USER_ENTERED
    # This leaves existing data validations, smart chips, and colors intact.
    service.spreadsheets().values().update(
        spreadsheetId=sheet_id,
        range=f"{sheet_name}!A{target_row}:{column_letter(row_len - 1)}{target_row}",
        valueInputOption="USER_ENTERED",
        body={"values": [row_data]},
    ).execute()

    return WrittenPostRecord(
        row_index=target_row,
        post=post,
        platform=norm_platform,
        status=norm_status,
        url=url,
        media=media,
    )
