#!/usr/bin/env python3
"""
Export Ideas to Google Sheets
=============================
Utility functions to export generated content ideas to the 'Ideas' tab in the
Google Sheets Content Calendar (configured via CONTENT_CALENDAR_SHEET_ID).

Sheet Columns:
  - Idea: Explanation of the video/content idea
  - Source: Source comment or reference text along with URL
  - Source Type: e.g. "YT Comments", "Reddit", "Twitter", etc.
  - Confidence Score: Optional rating (e.g. 0-10)
  - Best Formats: multi-select dropdown, e.g. "YT short, Twitter thread"
  - Decision: review verdict dropdown (Yes / No / Maybe), filled in by hand
  - Reason: why that decision was made, filled in by hand

Rows with a Decision are moved to the 'Ideas Archive' tab by
`phantom ideas archive` (ideas/archive_reviewed_ideas.py).
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from googleapiclient.errors import HttpError

from content.sheet_headers import ensure_header_row
from projects.google_sheet_utils import column_letter, escape_formula, get_sheets_service, get_spreadsheet_id

logger = logging.getLogger("phantom.ideas.export")

IDEAS_SHEET_NAME = "Ideas"
ARCHIVE_SHEET_NAME = "Ideas Archive"
DEFAULT_IDEAS_HEADERS = ["Idea", "Source", "Source Type", "Confidence Score", "Best Formats", "Decision", "Reason"]

# Options of the "Decision" dropdown in the sheet
DECISION_OPTIONS = ["Yes", "No", "Maybe"]

# Options of the "Best Formats" multi-select dropdown in the sheet (must match exactly)
BEST_FORMAT_OPTIONS = ["YT video", "YT short", "LinkedIn post", "Twitter thread", "IG carousel", "Substack newsletter", "Reddit post"]
BEST_FORMAT_ALIASES = {
    "youtube video": "YT video",
    "youtube": "YT video",
    "yt long-form": "YT video",
    "youtube short": "YT short",
    "youtube shorts": "YT short",
    "yt shorts": "YT short",
    "yt short series": "YT short",
    "short": "YT short",
    "linkedin": "LinkedIn post",
    "linkedin carousel": "LinkedIn post",
    "twitter post": "Twitter thread",
    "twitter": "Twitter thread",
    "tweet": "Twitter thread",
    "x thread": "Twitter thread",
    "x post": "Twitter thread",
    "instagram carousel": "IG carousel",
    "instagram post": "IG carousel",
    "ig post": "IG carousel",
    "substack": "Substack newsletter",
    "substack post": "Substack newsletter",
    "newsletter": "Substack newsletter",
    "reddit": "Reddit post",
    "reddit thread": "Reddit post",
}


def normalize_best_formats(best_formats: Union[List[str], str, None]) -> List[str]:
    """
    Maps free-form format names onto the sheet's dropdown options so they render as chips.
    Unrecognized formats are dropped.
    """
    items = best_formats if isinstance(best_formats, list) else str(best_formats or "").split(",")
    lookup = {opt.lower(): opt for opt in BEST_FORMAT_OPTIONS}
    lookup.update(BEST_FORMAT_ALIASES)

    normalized: List[str] = []
    for item in items:
        key = " ".join(str(item).strip().lower().split())
        if not key:
            continue
        option = lookup.get(key)
        if option is None:
            logger.warning("Dropping unrecognized format %r (not a Best Formats dropdown option)", item)
        elif option not in normalized:
            normalized.append(option)
    return normalized


@dataclass
class ContentIdea:
    idea: str
    source: str = ""
    source_type: str = "YT Comments"
    confidence_score: Union[str, int, float] = ""
    best_formats: Union[List[str], str] = ""

    def to_row(self, headers: Optional[List[str]] = None) -> List[str]:
        if not headers:
            headers = DEFAULT_IDEAS_HEADERS

        formats_str = ", ".join(normalize_best_formats(self.best_formats))

        row: List[str] = []
        for h in headers:
            h_norm = h.strip().lower()
            if "idea" in h_norm or "title" in h_norm:
                row.append(escape_formula(str(self.idea or "").strip()))
            elif "source type" in h_norm or "type" in h_norm:
                row.append(escape_formula(str(self.source_type or "YT Comments").strip()))
            elif "source" in h_norm:
                row.append(escape_formula(str(self.source or "").strip()))
            elif "confidence" in h_norm or "score" in h_norm:
                row.append(escape_formula(str(self.confidence_score if self.confidence_score is not None else "").strip()))
            elif "format" in h_norm:
                row.append(formats_str)
            else:
                row.append("")
        return row


def ensure_ideas_sheet_headers(
    service=None,
    spreadsheet_id: Optional[str] = None,
    sheet_name: str = IDEAS_SHEET_NAME,
) -> List[str]:
    """
    Ensures that the Ideas sheet exists and has the proper header row.
    Returns the header list.
    """
    sheet_id = get_spreadsheet_id(spreadsheet_id)
    if service is None:
        service = get_sheets_service()

    headers, created = ensure_header_row(service, sheet_id, sheet_name, DEFAULT_IDEAS_HEADERS)
    if created:
        set_decision_dropdown(service, sheet_id, sheet_name, DEFAULT_IDEAS_HEADERS.index("Decision"))
        return headers

    # Add any columns introduced after the sheet was created
    for keyword, header in (("format", "Best Formats"), ("decision", "Decision"), ("reason", "Reason")):
        if any(keyword in h.lower() for h in headers):
            continue
        service.spreadsheets().values().update(
            spreadsheetId=sheet_id,
            range=f"{sheet_name}!{column_letter(len(headers))}1",
            valueInputOption="USER_ENTERED",
            body={"values": [[header]]}
        ).execute()
        if header == "Decision":
            set_decision_dropdown(service, sheet_id, sheet_name, len(headers))
        headers.append(header)

    return headers



def set_decision_dropdown(service, spreadsheet_id: str, sheet_name: str, col_idx: int) -> None:
    """Puts the Yes / No / Maybe dropdown on every data row of the Decision column."""
    meta = service.spreadsheets().get(spreadsheetId=spreadsheet_id, fields="sheets.properties").execute()
    tab_id = next(s["properties"]["sheetId"] for s in meta["sheets"] if s["properties"]["title"] == sheet_name)
    service.spreadsheets().batchUpdate(
        spreadsheetId=spreadsheet_id,
        body={"requests": [{
            "setDataValidation": {
                "range": {"sheetId": tab_id, "startRowIndex": 1, "startColumnIndex": col_idx, "endColumnIndex": col_idx + 1},
                "rule": {
                    "condition": {"type": "ONE_OF_LIST", "values": [{"userEnteredValue": o} for o in DECISION_OPTIONS]},
                    "showCustomUi": True,
                    "strict": True,
                },
            }
        }]},
    ).execute()


def normalize_idea_text(text: Any) -> str:
    """An idea's text for duplicate checks: lower case, no punctuation, single spaces."""
    return " ".join(re.sub(r"[\W_]+", " ", str(text or "").lower()).split())


def existing_idea_keys(service, spreadsheet_id: str, sheet_name: str, headers: List[str]) -> set:
    """Normalized text of every idea already in the tab, whatever its source."""
    idea_col = next((i for i, h in enumerate(headers) if "idea" in h.lower() or "title" in h.lower()), 0)
    letter = column_letter(idea_col)
    result = service.spreadsheets().values().get(
        spreadsheetId=spreadsheet_id, range=f"{sheet_name}!{letter}2:{letter}"
    ).execute()
    return {normalize_idea_text(row[0]) for row in result.get("values", []) if row}


def archived_idea_keys(service, spreadsheet_id: str) -> set:
    """Normalized text of every reviewed idea moved to the archive tab; empty if there's no such tab yet."""
    try:
        rows = service.spreadsheets().values().get(
            spreadsheetId=spreadsheet_id, range=f"'{ARCHIVE_SHEET_NAME}'!A1:Z"
        ).execute().get("values", [])
    except HttpError as e:
        if e.resp.status == 400:   # "Unable to parse range": the tab doesn't exist
            return set()
        raise
    if not rows:
        return set()
    idea_col = next((i for i, h in enumerate(rows[0]) if "idea" in h.lower() or "title" in h.lower()), 0)
    return {normalize_idea_text(row[idea_col]) for row in rows[1:] if len(row) > idea_col}


def export_ideas_to_sheet(
    ideas: List[Union[Dict[str, Any], ContentIdea]],
    spreadsheet_id: Optional[str] = None,
    sheet_name: str = IDEAS_SHEET_NAME,
    service=None,
) -> Dict[str, Any]:
    """
    Appends a list of content ideas to the 'Ideas' sheet in Google Sheets.
    Does NOT delete or overwrite any existing records.

    :param ideas: List of ContentIdea objects or dicts containing 'idea', 'source', etc.
    :param spreadsheet_id: Optional Google Spreadsheet ID (defaults to env CONTENT_CALENDAR_SHEET_ID)
    :param sheet_name: Target tab name (default: 'Ideas')
    :param service: Optional pre-authenticated Google Sheets service instance
    :return: Summary dict with count of appended rows and response details
    """
    if not ideas:
        return {"appended_count": 0, "updates": {}}

    sheet_id = get_spreadsheet_id(spreadsheet_id)
    if service is None:
        service = get_sheets_service()

    headers = ensure_ideas_sheet_headers(service, sheet_id, sheet_name)

    # Skip ideas already in the sheet or its archive (any source), and repeats within this batch
    seen = existing_idea_keys(service, sheet_id, sheet_name, headers)
    if sheet_name == IDEAS_SHEET_NAME:
        seen |= archived_idea_keys(service, sheet_id)
    skipped_duplicates = 0

    # Convert ideas to rows
    rows_to_append: List[List[str]] = []
    for item in ideas:
        text = item.idea if isinstance(item, ContentIdea) else item.get("idea", "") if isinstance(item, dict) else ""
        key = normalize_idea_text(text)
        if key and key in seen:
            skipped_duplicates += 1
            continue
        seen.add(key)
        if isinstance(item, ContentIdea):
            rows_to_append.append(item.to_row(headers))
        elif isinstance(item, dict):
            raw_formats = (
                item.get("best_formats")
                if item.get("best_formats") is not None
                else item.get("best formats")
                if item.get("best formats") is not None
                else item.get("bestFormats")
            )
            ci = ContentIdea(
                idea=item.get("idea", ""),
                source=item.get("source", ""),
                source_type=item.get("source_type", item.get("sourceType", "YT Comments")),
                confidence_score=item.get("confidence_score", item.get("confidenceScore", "")),
                best_formats=raw_formats if raw_formats is not None else "",
            )
            rows_to_append.append(ci.to_row(headers))

    if skipped_duplicates:
        logger.info("Skipped %d idea(s) already in the '%s' tab.", skipped_duplicates, sheet_name)
    if not rows_to_append:
        return {"appended_count": 0, "skipped_duplicates": skipped_duplicates, "updates": {}}

    # OVERWRITE fills the empty rows below the table, which already carry the
    # Best Formats dropdown; INSERT_ROWS would add fresh rows without it.
    append_result = service.spreadsheets().values().append(
        spreadsheetId=sheet_id,
        range=f"{sheet_name}!A:{column_letter(len(headers) - 1)}",
        valueInputOption="USER_ENTERED",
        insertDataOption="OVERWRITE",
        body={"values": rows_to_append},
    ).execute()

    return {
        "appended_count": len(rows_to_append),
        "skipped_duplicates": skipped_duplicates,
        "updates": append_result.get("updates", {}),
    }


def main():
    parser = argparse.ArgumentParser(description="Export content ideas to the Google Sheets Content Calendar.")
    parser.add_argument(
        "--file", "-f", help="Path to JSON file containing ideas array (each with idea, source, confidence_score).",
    )
    parser.add_argument("--idea", help="Idea text (for quick single idea append).")
    parser.add_argument("--source", default="", help="Source comment and URL.")
    parser.add_argument("--source-type", default="YT Comments", help="Source type (default: 'YT Comments').")
    parser.add_argument("--confidence-score", default="", help="Confidence score (e.g. 0-10).")
    parser.add_argument(
        "--best-formats", default="", help=f"Comma-separated best formats, from: {', '.join(BEST_FORMAT_OPTIONS)}.",
    )
    parser.add_argument("--sheet-id", help="Google Sheets ID (defaults to CONTENT_CALENDAR_SHEET_ID in .env).")

    args = parser.parse_args()

    ideas: List[ContentIdea] = []
    if args.file:
        file_path = Path(args.file)
        if not file_path.exists():
            print(f"Error: File not found: {file_path}", file=sys.stderr)
            sys.exit(1)
        data = json.loads(file_path.read_text(encoding="utf-8"))
        raw_list = data.get("ideas", []) if isinstance(data, dict) else data
        for item in raw_list:
            if isinstance(item, dict):
                raw_formats = (
                    item.get("best_formats")
                    if item.get("best_formats") is not None
                    else item.get("best formats")
                    if item.get("best formats") is not None
                    else item.get("bestFormats")
                )
                ideas.append(
                    ContentIdea(
                        idea=item.get("idea", ""),
                        source=item.get("source", ""),
                        source_type=item.get("source_type", "YT Comments"),
                        confidence_score=item.get("confidence_score", ""),
                        best_formats=raw_formats if raw_formats is not None else "",
                    )
                )
    elif args.idea:
        ideas.append(
            ContentIdea(
                idea=args.idea,
                source=args.source,
                source_type=args.source_type,
                confidence_score=args.confidence_score,
                best_formats=args.best_formats,
            )
        )
    else:
        print("Please provide --file with a JSON file or --idea with an idea string.", file=sys.stderr)
        sys.exit(1)

    print(f"Exporting {len(ideas)} idea(s) to Google Sheet (tab: '{IDEAS_SHEET_NAME}')...")
    res = export_ideas_to_sheet(ideas, spreadsheet_id=args.sheet_id)
    print(f"✓ Successfully appended {res['appended_count']} record(s) to Google Sheets.")
    if res.get("skipped_duplicates"):
        print(f"  Skipped {res['skipped_duplicates']} idea(s) already in the sheet.")


if __name__ == "__main__":
    main()
