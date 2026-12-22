#!/usr/bin/env python3
"""
Shorts on Google Drive: private copies the phone app plays before you approve
=============================================================================
    phantom shorts drive login               one-time Google sign-in (opens the browser)
    phantom shorts drive sync [--dry-run]    upload what's missing, delete what's no longer needed

Every sheet sync (`phantom shorts sync`, and `phantom shorts make` after a render) runs this too. A Short
waiting for review or posting (Status Rendered or Approved) has one copy in the private Drive folder
"Phantom Shorts", and its row's "Drive file ID" names it. A re-rendered short.mp4 replaces the content of the
same Drive file. No sharing link is ever created.

Cleanup: the copy is deleted for good (not trashed) and the cell cleared once the Short is Rejected, Scheduled,
Posted, Discarded, replaced, or its row or clip folder is gone. Rules that keep the cleanup safe:
  - Only files phantom uploaded for this sheet are ever deleted: each delete first reads the file again and
    checks the markers in its appProperties, its owner and its parent folder.
  - A sheet that can't be read, has no Shorts rows or lacks a needed column deletes nothing.
  - While the YT Projects folder is missing or empty (not mounted), a missing clip folder deletes nothing.
  - A row whose Status or files leave any doubt (Candidate, unknown, no short.mp4 in its folder) keeps its copy.

Sign-in uses the user's own OAuth (service accounts can't own Drive files) with the drive.file scope: phantom
only sees files it created itself. Only `login` ever opens a browser.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import sys
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from projects.google_sheet_utils import get_sheets_service, get_spreadsheet_id
from shared.jsonio import write_text_atomic
from shared.paths import YT_PROJECTS_DIR
from shorts import plan as plans
from shorts import sheet

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
CONFIG_DIR = Path.home() / ".config" / "phantom-android"
CLIENT_SECRETS_FILE = CONFIG_DIR / "drive_client_secret.json"
TOKEN_FILE = CONFIG_DIR / "drive_token.json"
LOGIN_TIMEOUT_SECONDS = 300
LOGIN_COMMAND = "phantom shorts drive login"

FOLDER_NAME = "Phantom Shorts"
FOLDER_MIME = "application/vnd.google-apps.folder"
# appProperties markers (Drive allows 124 bytes per name + value, so the clip is stored as a hash)
FOLDER_MARK = "phantomShortsFolder"
FILE_MARK = "phantomShort"
SHEET_MARK = "phantomSheet"
CLIP_MARK = "phantomClip"
FILE_FIELDS = "id,name,md5Checksum,createdTime,parents,appProperties,ownedByMe,mimeType"

COLUMN = "drive file id"
NEEDED_COLUMNS = ("project", "clip id", "status", "decision", "verdict")
WANTED_STATUSES = {"rendered", "approved"}
FINISHED_STATUSES = {"rejected", "scheduled", "posted"}
WANTED, KEEP, FINISHED = "wanted", "keep", "finished"

CHUNK_SIZE = 8 * 1024 * 1024
RETRIES = 3   # the API client's own retries, with backoff, on 5xx, rate limits and dropped connections
LOCK_FILE = Path.home() / ".cache" / "phantom-editor" / "shorts_drive.lock"

Key = tuple[str, str]   # (project, clip ID)


class DriveError(Exception):
    """Drive can't be used right now, with a message that says what to do."""


class NotSignedIn(DriveError):
    pass


# ---------------------------------------------------------------- sign-in

def get_drive_service():
    """The Drive API with the saved sign-in, refreshed if needed. Never opens a browser."""
    from google.auth.exceptions import GoogleAuthError, RefreshError
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    if not TOKEN_FILE.is_file():
        raise NotSignedIn(f"not signed in to Google Drive: run `{LOGIN_COMMAND}` once")
    try:
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE))
    except (OSError, ValueError) as e:
        raise NotSignedIn(f"{TOKEN_FILE} can't be read ({e}): run `{LOGIN_COMMAND}`") from e
    if not creds.has_scopes(SCOPES):
        raise NotSignedIn(f"the saved Drive sign-in lacks the drive.file permission: run `{LOGIN_COMMAND}`")
    if not creds.valid:
        try:
            creds.refresh(Request())
        except RefreshError as e:
            if getattr(e, "retryable", False):
                raise DriveError(f"Google sign-in is unavailable right now ({e})") from e
            raise NotSignedIn(f"the Drive sign-in expired or was revoked: run `{LOGIN_COMMAND}`") from e
        except GoogleAuthError as e:
            raise DriveError(f"can't reach Google ({e})") from e
        write_text_atomic(TOKEN_FILE, creds.to_json(), mode=0o600)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def login() -> None:
    """The one-time browser sign-in; saves the token owner-only."""
    from google_auth_oauthlib.flow import InstalledAppFlow, WSGITimeoutError

    if not CLIENT_SECRETS_FILE.is_file():
        sys.exit(f"❌ {CLIENT_SECRETS_FILE} not found. Create a Desktop OAuth client in the Google Cloud project "
                 "(with the Drive API enabled) and save its JSON there.")
    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRETS_FILE), SCOPES)
    try:
        # prompt=consent: Google then always returns a refresh token, also on a repeated sign-in
        creds = flow.run_local_server(port=0, timeout_seconds=LOGIN_TIMEOUT_SECONDS, prompt="consent")
    except WSGITimeoutError:
        sys.exit(f"❌ Nobody approved the sign-in within {LOGIN_TIMEOUT_SECONDS}s. Run `{LOGIN_COMMAND}` again.")
    write_text_atomic(TOKEN_FILE, creds.to_json(), mode=0o600)
    print(f"✅ Signed in to Google Drive ({TOKEN_FILE}). Next: phantom shorts drive sync --dry-run")


# ---------------------------------------------------------------- Drive files

def clip_mark(key: Key) -> str:
    return hashlib.sha1("\0".join(key).encode()).hexdigest()


def is_ours(f: dict, folder_ids: set[str], sheet_id: str) -> bool:
    """Whether phantom uploaded this file for this sheet and it's still in the Phantom Shorts folder."""
    props = f.get("appProperties") or {}
    return (props.get(FILE_MARK) == "1" and props.get(SHEET_MARK) == sheet_id and bool(props.get(CLIP_MARK))
            and bool(folder_ids & set(f.get("parents") or []))
            and f.get("ownedByMe") is True and f.get("mimeType") != FOLDER_MIME)


def _list(drive, query: str) -> list[dict]:
    out, token = [], None
    while True:
        res = drive.files().list(q=query, spaces="drive", pageSize=1000, pageToken=token, orderBy="createdTime",
                                 fields=f"nextPageToken,files({FILE_FIELDS})").execute(num_retries=RETRIES)
        out += res.get("files", [])
        token = res.get("nextPageToken")
        if not token:
            return out


def find_folders(drive) -> list[str]:
    """IDs of the folders phantom made, oldest first (normally one; found by marker, so it can be renamed or moved)."""
    found = _list(drive, f"mimeType = '{FOLDER_MIME}' and trashed = false and "
                         f"appProperties has {{ key='{FOLDER_MARK}' and value='1' }}")
    return [f["id"] for f in found if f.get("ownedByMe") and (f.get("appProperties") or {}).get(FOLDER_MARK) == "1"]


def create_folder(drive) -> str:
    return drive.files().create(body={"name": FOLDER_NAME, "mimeType": FOLDER_MIME, "appProperties": {FOLDER_MARK: "1"}},
                                fields="id").execute(num_retries=RETRIES)["id"]


def list_files(drive, folder_ids: list[str], sheet_id: str) -> list[dict]:
    files = [f for fid in folder_ids for f in _list(drive, f"'{fid}' in parents and trashed = false")]
    return [f for f in files if is_ours(f, set(folder_ids), sheet_id)]


def upload(drive, key: Key, title: str, video: Path, folder_id: str, sheet_id: str, file_id: str | None) -> str:
    """Uploads short.mp4 as a new file, or as the new content of ``file_id``. Returns the file's ID."""
    from googleapiclient.http import MediaFileUpload

    body = {"name": f"{key[0]} - {title or key[1]}.mp4",
            "appProperties": {FILE_MARK: "1", SHEET_MARK: sheet_id, CLIP_MARK: clip_mark(key)}}
    media = MediaFileUpload(str(video), mimetype="video/mp4", chunksize=CHUNK_SIZE, resumable=True)
    if file_id:
        request = drive.files().update(fileId=file_id, body=body, media_body=media, fields="id")
    else:
        request = drive.files().create(body={**body, "parents": [folder_id]}, media_body=media, fields="id")
    response = None
    while response is None:
        _, response = request.next_chunk(num_retries=RETRIES)
    return response["id"]


def delete_file(drive, file_id: str, folder_ids: set[str], sheet_id: str) -> bool:
    """Deletes the file if, read again just now, it's still phantom's own. False if it was left alone."""
    from googleapiclient.errors import HttpError

    try:
        f = drive.files().get(fileId=file_id, fields=FILE_FIELDS).execute(num_retries=RETRIES)
        if not is_ours(f, folder_ids, sheet_id):
            return False
        drive.files().delete(fileId=file_id).execute(num_retries=RETRIES)
    except HttpError as e:
        if e.resp.status != 404:   # 404: already gone
            raise
    return True


# ---------------------------------------------------------------- what each row needs

def projects_available() -> bool:
    """False while the YT Projects folder is missing or empty (not mounted): then no clip counts as gone."""
    return YT_PROJECTS_DIR.is_dir() and any(d.is_dir() for d in YT_PROJECTS_DIR.iterdir())


def find_video(row: dict) -> tuple[Path | None, bool]:
    """(the row's short.mp4 if it exists, whether its clip folder exists)."""
    folder = plans.find_folder(YT_PROJECTS_DIR / row["project"], row["clip id"])
    if folder is None and row.get("short path"):   # a project kept outside the YT Projects folder
        path = Path(row["short path"]).expanduser()
        if path.name == "short.mp4" and path.parent.is_dir():
            folder = path.parent
    if folder is None:
        return None, False
    video = folder / "short.mp4"
    return (video if video.is_file() else None), True


def row_state(row: dict, video: Path | None, has_folder: bool, available: bool) -> str:
    status = row.get("status", "").lower()
    if (status in FINISHED_STATUSES or row.get("decision", "").lower() == "discarded"
            or row.get("verdict", "").lower() == sheet.REPLACED):
        return FINISHED
    if not has_folder:
        return FINISHED if available else KEEP
    return WANTED if video and status in WANTED_STATUSES else KEEP


def _md5(path: Path) -> str:
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "md5").hexdigest()


@dataclass
class Changes:
    uploads: list[tuple[Key, str, Path, str | None]] = field(default_factory=list)   # key, title, video, file to replace
    deletes: list[tuple[dict, str]] = field(default_factory=list)                    # Drive file, why
    cells: dict[Key, str] = field(default_factory=dict)                              # Drive file ID to write


def plan_changes(rows: list[tuple[int, dict]], files: list[dict], cleanup: bool = True,
                 only: set[Key] | None = None) -> Changes:
    """What to upload, delete and write, from the sheet's rows and phantom's Drive files. Changes nothing.

    ``cleanup=False``: uploads only. ``only``: just the cleanup of these clips (no uploads, no sweep).
    """
    out = Changes()
    by_clip: dict[str, list[dict]] = {}
    for f in files:
        by_clip.setdefault(f["appProperties"][CLIP_MARK], []).append(f)
    groups: dict[Key, list[dict]] = {}
    for _, r in rows:
        if r.get("project") and r.get("clip id"):
            groups.setdefault((r["project"], r["clip id"]), []).append(r)
    if not groups:   # an empty or unreadable tab says nothing about what's still needed
        return out

    available = projects_available()
    for key, same in groups.items():
        copies = by_clip.pop(clip_mark(key), [])
        if only is not None and key not in only:
            continue
        video, has_folder = find_video(same[0])
        states = [row_state(r, video, has_folder, available) for r in same]
        state = next(s for s in (WANTED, KEEP, FINISHED) if s in states)
        cell_ids = {r.get(COLUMN, "") for r in same}
        if state == FINISHED and cleanup:
            out.deletes += [(f, "no longer needed") for f in copies]
            if cell_ids != {""}:
                out.cells[key] = ""
        elif state == WANTED and only is None:
            current = next((f for f in copies if f["id"] in cell_ids), copies[0] if copies else None)
            if cleanup:
                out.deletes += [(f, "duplicate") for f in copies if f is not current]
            if current is None or current.get("md5Checksum") != _md5(video):
                title = next((r["title"] for r in same if r.get("title")), "")
                out.uploads.append((key, title, video, current["id"] if current else None))
            elif cell_ids != {current["id"]}:
                out.cells[key] = current["id"]
    if cleanup and only is None:
        out.deletes += [(f, "no row in the sheet") for left in by_clip.values() for f in left]
    return out


# ---------------------------------------------------------------- run

@contextmanager
def _lock(wait: float):
    """One Drive sync at a time on this machine: Shorts render in parallel, and two syncs would upload twice."""
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(LOCK_FILE, "w") as f:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise DriveError("another Drive sync is still running") from None
                time.sleep(1)
        yield


def write_cells(service, sheet_id: str, values: dict[Key, str]) -> None:
    """Writes Drive file IDs, finding each row again first (an upload takes long enough for rows to move)."""
    headers = sheet._read_headers(service, sheet_id)
    col = next((i for i, h in enumerate(headers) if sheet._key(h) == COLUMN), None)
    if col is None or not values:
        return
    data = [{"range": sheet._a1(n, col), "values": [[values[key]]]}
            for n, r in sheet.read_rows(service, sheet_id, headers)
            if (key := (r.get("project", ""), r.get("clip id", ""))) in values and r.get(COLUMN, "") != values[key]]
    if data:
        service.spreadsheets().values().batchUpdate(
            spreadsheetId=sheet_id, body={"valueInputOption": "RAW", "data": data}).execute()


def _read(service, sheet_id: str) -> list[tuple[int, dict]]:
    if sheet._tab_id(service, sheet_id) is None:
        raise DriveError(f"the sheet has no '{sheet.SHEET_NAME}' tab")
    headers = sheet._read_headers(service, sheet_id)
    missing = [c for c in NEEDED_COLUMNS if c not in {sheet._key(h) for h in headers}]
    if missing:
        raise DriveError(f"the '{sheet.SHEET_NAME}' tab has no {', '.join(missing)} column")
    return sheet.read_rows(service, sheet_id, headers)


def sync(service=None, sheet_id: str | None = None, drive=None, cleanup: bool = True, only: set[Key] | None = None,
         dry_run: bool = False, quiet_if_idle: bool = False, wait: float = 600) -> Changes:
    """Brings Drive and the "Drive file ID" column in line with the sheet. Raises on the first problem that
    stops it; what was done until then is kept, and the next sync continues from there.

    ``quiet_if_idle``: not being signed in is only a problem when some Short needs Drive."""
    sheet_id = get_spreadsheet_id(sheet_id)
    service = service or get_sheets_service()
    with _lock(wait):   # rows are read inside the lock: older ones could miss a Short another sync just uploaded
        rows = _read(service, sheet_id)
        try:
            drive = drive or get_drive_service()
        except NotSignedIn:
            idle = plan_changes(rows, [], cleanup, only)
            if quiet_if_idle and not idle.uploads and not idle.cells:
                return Changes()
            raise
        folders = find_folders(drive)
        changes = plan_changes(rows, list_files(drive, folders, sheet_id), cleanup, only)
        if dry_run:
            return changes

        # Deletes first: they free the space the uploads may need
        failed: Exception | None = None
        for f, why in changes.deletes:
            try:
                if delete_file(drive, f["id"], set(folders), sheet_id):
                    print(f"🗑  Drive: deleted {f.get('name')} ({why})")
            except Exception as e:  # noqa: BLE001 - one stuck file doesn't hold up the rest
                failed = failed or e
        if not failed:   # a cell keeps its ID until the file is really gone
            write_cells(service, sheet_id, changes.cells)
        else:
            write_cells(service, sheet_id, {k: v for k, v in changes.cells.items() if v})
        for key, title, video, file_id in changes.uploads:
            if not folders:
                folders = [create_folder(drive)]
            new_id = upload(drive, key, title, video, folders[0], sheet_id, file_id)
            write_cells(service, sheet_id, {key: new_id})   # after each one, so an interrupted batch keeps its IDs
            print(f"☁️  Drive: {'replaced' if file_id else 'uploaded'} {key[0]} / {key[1]}")
        if failed:
            raise failed
    return changes


def _explain(e: Exception) -> str:
    from googleapiclient.errors import HttpError

    if isinstance(e, DriveError):
        return str(e)
    if isinstance(e, HttpError):
        return f"Google answered {e.resp.status}: {e.reason}"
    return f"{type(e).__name__}: {e}"


def sync_quietly(service=None, sheet_id: str | None = None, **kwargs) -> bool:
    """sync() for the other shorts commands: a Drive problem is one warning, never a failure."""
    try:
        sync(service, sheet_id, quiet_if_idle=True, **kwargs)
        return True
    except Exception as e:  # noqa: BLE001 - offline, quota, sign-in...
        print(f"⚠️  Shorts on Drive not fully synced ({_explain(e)}). The next `phantom shorts sync` catches up.")
        return False


def cleanup_clips(service, sheet_id: str, keys: set[Key]) -> None:
    """After a Status change: deletes these clips' Drive copies if their row no longer needs them."""
    if keys:
        sync_quietly(service, sheet_id, only=keys, wait=60)


# ---------------------------------------------------------------- CLI

def print_changes(c: Changes) -> None:
    for f, why in c.deletes:
        print(f"   - delete {f.get('name')} ({why})")
    for key, _, video, file_id in c.uploads:
        print(f"   + {'replace' if file_id else 'upload'} {key[0]} / {key[1]} ({video.stat().st_size / 1e6:.0f} MB)")
    for key, value in c.cells.items():
        print(f"   ~ {key[0]} / {key[1]}: Drive file ID = {value or '(cleared)'}")


def main() -> None:
    p = argparse.ArgumentParser(prog="phantom shorts drive", description=f"Private Drive copies of Shorts ('{FOLDER_NAME}').")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("login", help="Sign in to Google Drive once (opens the browser)")
    s = sub.add_parser("sync", aliases=["sweep"], help="Upload missing or re-rendered Shorts, delete the ones no longer needed")
    s.add_argument("--dry-run", action="store_true", help="Show what would change without touching Drive or the sheet")
    s.add_argument("--sheet-id", default=None, help="Google Sheets ID (default: CONTENT_CALENDAR_SHEET_ID)")
    args = p.parse_args()
    if args.command == "login":
        return login()

    try:
        sheet_id = get_spreadsheet_id(args.sheet_id)
        service = get_sheets_service()
        if not args.dry_run and sheet._tab_id(service, sheet_id) is not None:
            sheet.ensure_headers(service, sheet_id)
        changes = sync(service, sheet_id, dry_run=args.dry_run)
    except Exception as e:  # noqa: BLE001 - one line instead of a traceback
        sys.exit(f"❌ {_explain(e)}")
    if args.dry_run:
        print_changes(changes)
    print(f"{'DRY RUN: would upload' if args.dry_run else '✅ Uploaded'} {len(changes.uploads)}, "
          f"delete{'' if args.dry_run else 'd'} {len(changes.deletes)}.")


if __name__ == "__main__":
    main()
