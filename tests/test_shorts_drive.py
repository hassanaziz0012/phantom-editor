"""Shorts on Drive (shorts/drive.py) against fake Drive and Sheets services: nothing here touches Google."""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import sys

import httplib2
import pytest
from googleapiclient.errors import HttpError

from shorts import drive, plan, post, sheet, status

SHEET_ID = "sheet-1"
OK_ROW = {"Project": "proj", "Clip ID": "b1_2", "Status": "Rendered", "Decision": "Selected", "Title": "A title"}


def http_error(code: int) -> HttpError:
    return HttpError(httplib2.Response({"status": code}), b"{}")


class Call:
    def __init__(self, fn):
        self.fn = fn

    def execute(self, num_retries=0):
        return self.fn()

    def next_chunk(self, num_retries=0):
        return None, self.fn()


class FakeDrive:
    """files() only: a permissions() call (sharing) would raise AttributeError."""

    def __init__(self):
        self.store: dict[str, dict] = {}
        self.ids = (f"id{n}" for n in itertools.count(1))
        self.log: list[tuple[str, str]] = []
        self.fail_upload = self.fail_delete = None
        self.on_list = None

    def files(self):
        return self

    def add(self, **f) -> str:
        fid = next(self.ids)
        self.store[fid] = {"id": fid, "ownedByMe": True, "createdTime": fid, "mimeType": "video/mp4",
                           "parents": ["root"], **f}
        return fid

    def folder(self) -> str:
        return self.add(name="Phantom Shorts", mimeType=drive.FOLDER_MIME, appProperties={drive.FOLDER_MARK: "1"})

    def short(self, folder: str, key=("proj", "b1_2"), md5="old", sheet_id=SHEET_ID, **extra) -> str:
        return self.add(**{"name": "x.mp4", "parents": [folder], "md5Checksum": md5, "appProperties": {
            drive.FILE_MARK: "1", drive.SHEET_MARK: sheet_id, drive.CLIP_MARK: drive.clip_mark(key)}, **extra})

    def list(self, q, **_):
        def run():
            parent = re.match(r"'(\w+)' in parents", q)
            found = [dict(f) for f in self.store.values()
                     if (parent[1] in f["parents"] if parent else f["mimeType"] == drive.FOLDER_MIME)]
            if parent and self.on_list:
                self.on_list()
            return {"files": found}
        return Call(run)

    def get(self, fileId, fields):
        def run():
            if fileId not in self.store:
                raise http_error(404)
            return dict(self.store[fileId])
        return Call(run)

    def _upload(self, fid, body, media):
        if self.fail_upload:
            raise self.fail_upload
        data = media.getbytes(0, media.size())
        if fid is None:
            fid = self.add()
            self.log.append(("create", fid))
        else:
            self.log.append(("update", fid))
        self.store[fid].update(body, md5Checksum=hashlib.md5(data).hexdigest())
        return {"id": fid}

    def create(self, body, fields, media_body=None):
        if media_body is None:
            return Call(lambda: {"id": self.add(**body)})
        return Call(lambda: self._upload(None, body, media_body))

    def update(self, fileId, body, media_body, fields):
        return Call(lambda: self._upload(fileId, body, media_body))

    def delete(self, fileId):
        def run():
            if self.fail_delete:
                raise self.fail_delete
            del self.store[fileId]
            self.log.append(("delete", fileId))
        return Call(run)


class FakeSheets:
    """One 'Short Videos' tab as a grid of text."""

    def __init__(self, rows: list[dict], headers=None):
        self.headers = list(headers or sheet.HEADERS)
        self.grid = [self.headers] + [[r.get(h, "") for h in self.headers] for r in rows]

    def spreadsheets(self):
        return self

    def values(self):
        return FakeValues(self)

    def get(self, **_):
        return Call(lambda: {"sheets": [{"properties": {"title": sheet.SHEET_NAME, "sheetId": 7}}]})

    def batchUpdate(self, **_):
        return Call(lambda: {})

    def cell(self, header: str, row: int = 2) -> str:
        r, i = self.grid[row - 1], self.grid[0].index(header)
        return r[i] if i < len(r) else ""


class FakeValues:
    def __init__(self, tab):
        self.tab = tab

    def get(self, spreadsheetId, range):
        return Call(lambda: {"values": [list(r) for r in (
            self.tab.grid[:1] if range.endswith("!1:1") else self.tab.grid[1:])]})

    def _write(self, rng, values):
        letters, first = re.search(r"!([A-Z]+)(\d+)", rng).groups()
        col = 0
        for c in letters:
            col = col * 26 + ord(c) - 64
        for r, row in enumerate(values, start=int(first) - 1):
            while len(self.tab.grid) <= r:
                self.tab.grid.append([])
            line = self.tab.grid[r]
            line += [""] * (col - 1 + len(row) - len(line))
            line[col - 1:col - 1 + len(row)] = [str(v) for v in row]

    def update(self, spreadsheetId, range, valueInputOption, body):
        return Call(lambda: self._write(range, body["values"]))

    def batchUpdate(self, spreadsheetId, body):
        return Call(lambda: [self._write(d["range"], d["values"]) for d in body["data"]] and None)


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    """A YT Projects folder with one rendered Short, and no way to reach the real sign-in."""
    root = tmp_path / "projects"
    monkeypatch.setattr(drive, "YT_PROJECTS_DIR", root)
    monkeypatch.setattr(sheet, "YT_PROJECTS_DIR", root)
    monkeypatch.setattr(drive, "LOCK_FILE", tmp_path / "drive.lock")
    monkeypatch.setattr(sheet, "LOCK_FILE", tmp_path / "sheet.lock")
    monkeypatch.setattr(plan, "LOCK_FILE", tmp_path / "files.lock")
    monkeypatch.setattr(drive, "TOKEN_FILE", tmp_path / "token.json")
    monkeypatch.setattr(drive, "CLIENT_SECRETS_FILE", tmp_path / "secret.json")
    clip = root / "proj" / "shorts" / "b1_2-a-title"
    clip.mkdir(parents=True)
    (clip / "short.mp4").write_bytes(b"video one")
    (clip / "meta.json").write_text("{}")
    (clip.parent / "plan.json").write_text('{"clips": []}')
    return clip


def run(tab, d, **kw):
    return drive.sync(tab, SHEET_ID, drive=d, **kw)


def videos(d) -> list[str]:
    return [i for i, f in d.store.items() if f["mimeType"] != drive.FOLDER_MIME]


# ---------------------------------------------------------------- upload

def test_uploads_once_into_marked_private_folder():
    d, tab = FakeDrive(), FakeSheets([OK_ROW])
    run(tab, d)
    [folder] = drive.find_folders(d)
    [fid] = videos(d)
    assert tab.cell("Drive file ID") == fid
    assert drive.is_ours(d.store[fid], {folder}, SHEET_ID)
    run(tab, d)
    assert d.log == [("create", fid)]


def test_rerender_replaces_the_same_file(env):
    d, tab = FakeDrive(), FakeSheets([OK_ROW])
    run(tab, d)
    [fid] = videos(d)
    (env / "short.mp4").write_bytes(b"video two")
    run(tab, d)
    assert d.log == [("create", fid), ("update", fid)] and videos(d) == [fid]
    assert d.store[fid]["md5Checksum"] == hashlib.md5(b"video two").hexdigest()


def test_lost_cell_is_filled_without_a_second_upload():
    d, tab = FakeDrive(), FakeSheets([OK_ROW])
    fid = d.short(d.folder(), md5=hashlib.md5(b"video one").hexdigest())
    run(tab, d)
    assert tab.cell("Drive file ID") == fid and d.log == []


def test_id_is_written_to_the_row_the_clip_moved_to():
    d, tab = FakeDrive(), FakeSheets([OK_ROW])
    d.folder()
    d.on_list = lambda: tab.grid.insert(1, ["other", "b9_9"])   # a row is added above while syncing
    run(tab, d)
    assert tab.cell("Drive file ID", 3) == videos(d)[0] and tab.cell("Drive file ID", 2) == ""


def test_duplicates_are_reduced_to_the_one_in_the_sheet():
    d = FakeDrive()
    folder, md5 = d.folder(), hashlib.md5(b"video one").hexdigest()
    d.short(folder, md5=md5)
    second = d.short(folder, md5=md5)
    run(FakeSheets([{**OK_ROW, "Drive file ID": second}]), d)
    assert videos(d) == [second]


# ---------------------------------------------------------------- cleanup

@pytest.mark.parametrize("change", [{"Status": "Rejected"}, {"Status": "Scheduled"}, {"Status": "Posted"},
                                    {"Decision": "Discarded"}, {"Verdict": "replaced"}])
def test_finished_short_is_deleted_and_cell_cleared(change):
    d = FakeDrive()
    fid = d.short(d.folder())
    tab = FakeSheets([{**OK_ROW, **change, "Drive file ID": fid}])
    run(tab, d)
    assert videos(d) == [] and tab.cell("Drive file ID") == ""


@pytest.mark.parametrize("value", ["Candidate", "", "Something new"])
def test_unclear_status_neither_deletes_nor_uploads(value):
    d = FakeDrive()
    fid = d.short(d.folder())
    run(FakeSheets([{**OK_ROW, "Status": value, "Drive file ID": fid}]), d)
    assert videos(d) == [fid] and d.log == []


def test_missing_clip_folder_deletes_but_missing_video_does_not(env):
    d = FakeDrive()
    fid = d.short(d.folder())
    tab = FakeSheets([{**OK_ROW, "Drive file ID": fid}])
    (env / "short.mp4").unlink()
    run(tab, d)
    assert videos(d) == [fid]
    (env / "meta.json").unlink()
    env.rmdir()
    run(tab, d)
    assert videos(d) == [] and tab.cell("Drive file ID") == ""


def test_unmounted_projects_folder_deletes_nothing(tmp_path, monkeypatch):
    d = FakeDrive()
    fid = d.short(d.folder())
    tab = FakeSheets([{**OK_ROW, "Drive file ID": fid}])
    (tmp_path / "empty").mkdir()
    for root in (tmp_path / "missing", tmp_path / "empty"):
        monkeypatch.setattr(drive, "YT_PROJECTS_DIR", root)
        run(tab, d)
    assert videos(d) == [fid] and tab.cell("Drive file ID") == fid


def test_project_outside_the_projects_folder_is_found_by_short_path(tmp_path):
    clip = tmp_path / "elsewhere" / "shorts" / "b3_4-x"
    clip.mkdir(parents=True)
    (clip / "short.mp4").write_bytes(b"v")
    tab = FakeSheets([{**OK_ROW, "Project": "elsewhere", "Clip ID": "b3_4", "Short path": str(clip / "short.mp4")}])
    d = FakeDrive()
    run(tab, d)
    assert tab.cell("Drive file ID") == videos(d)[0]


# ---------------------------------------------------------------- what the sweep may delete

def test_sweep_only_deletes_phantoms_own_orphans():
    d = FakeDrive()
    folder = d.folder()
    orphan = d.short(folder, ("gone", "b5_6"))
    keep = [
        d.add(name="mine.mp4", parents=[folder]),                          # no marker
        d.add(name="half.mp4", parents=[folder], appProperties={drive.FILE_MARK: "1"}),
        d.short(folder, ("gone", "b5_6"), sheet_id="another-sheet"),
        d.short("root", ("gone", "b5_6")),                                 # marked, but moved out of the folder
        d.short(folder, ("gone", "b5_6"), ownedByMe=False),
    ]
    run(FakeSheets([{**OK_ROW, "Status": "Candidate"}]), d)
    assert d.log == [("delete", orphan)] and set(videos(d)) == set(keep)


@pytest.mark.parametrize("change", [{"parents": ["root"]}, {"appProperties": {}}])
def test_file_is_checked_again_right_before_the_delete(change):
    d = FakeDrive()
    orphan = d.short(d.folder(), ("gone", "b5_6"))
    d.on_list = lambda: d.store[orphan].update(change)   # changed after it was listed
    run(FakeSheets([{**OK_ROW, "Status": "Candidate"}]), d)
    assert videos(d) == [orphan]


@pytest.mark.parametrize("rows", [[], [{"Title": "a row with no project or clip ID"}]])
def test_empty_sheet_deletes_nothing(rows):
    d = FakeDrive()
    fid = d.short(d.folder())
    run(FakeSheets(rows), d)
    assert videos(d) == [fid]


@pytest.mark.parametrize("column", ["Project", "Clip ID", "Status", "Decision", "Verdict"])
def test_missing_column_deletes_nothing(column):
    d = FakeDrive()
    fid = d.short(d.folder(), ("gone", "b5_6"))
    with pytest.raises(drive.DriveError):
        run(FakeSheets([OK_ROW], [h for h in sheet.HEADERS if h != column]), d)
    assert videos(d) == [fid] and d.log == []


def test_unreadable_sheet_deletes_nothing(monkeypatch, capsys):
    d = FakeDrive()
    fid = d.short(d.folder(), ("gone", "b5_6"))

    def broken(*_):
        raise http_error(503)
    monkeypatch.setattr(sheet, "read_rows", broken)
    assert drive.sync_quietly(FakeSheets([OK_ROW]), SHEET_ID, drive=d) is False
    assert videos(d) == [fid] and capsys.readouterr().out.count("⚠️") == 1


def test_dry_run_changes_nothing():
    d = FakeDrive()
    orphan = d.short(d.folder(), ("gone", "b5_6"))
    tab = FakeSheets([OK_ROW])
    before = json.dumps(tab.grid)
    c = run(tab, d, dry_run=True)
    assert (len(c.uploads), len(c.deletes)) == (1, 1)
    assert videos(d) == [orphan] and d.log == [] and json.dumps(tab.grid) == before


# ---------------------------------------------------------------- problems never fail the caller

def test_failed_upload_is_one_warning_and_the_next_sync_catches_up(capsys):
    d, tab = FakeDrive(), FakeSheets([OK_ROW])
    d.fail_upload = http_error(403)
    assert drive.sync_quietly(tab, SHEET_ID, drive=d) is False
    assert capsys.readouterr().out.count("⚠️") == 1 and tab.cell("Drive file ID") == ""
    d.fail_upload = None
    assert drive.sync_quietly(tab, SHEET_ID, drive=d) is True
    assert tab.cell("Drive file ID") == videos(d)[0]


def test_failed_delete_keeps_the_cell_until_it_works():
    d = FakeDrive()
    fid = d.short(d.folder())
    tab = FakeSheets([{**OK_ROW, "Status": "Rejected", "Drive file ID": fid}])
    d.fail_delete = http_error(500)
    assert drive.sync_quietly(tab, SHEET_ID, drive=d) is False
    assert tab.cell("Drive file ID") == fid
    d.fail_delete = None
    run(tab, d)
    assert videos(d) == [] and tab.cell("Drive file ID") == ""


def test_not_signed_in_warns_only_when_a_short_needs_drive(capsys):
    assert drive.sync_quietly(FakeSheets([OK_ROW]), SHEET_ID) is False
    assert drive.LOGIN_COMMAND in capsys.readouterr().out
    assert drive.sync_quietly(FakeSheets([{**OK_ROW, "Status": "Candidate"}]), SHEET_ID) is True
    assert capsys.readouterr().out == ""


def test_expired_token_is_refreshed_and_saved_owner_only(monkeypatch):
    from google.oauth2.credentials import Credentials
    drive.TOKEN_FILE.write_text(json.dumps({
        "token": "old", "refresh_token": "r", "client_id": "c", "client_secret": "s", "scopes": drive.SCOPES,
        "token_uri": "https://example.invalid", "expiry": "2020-01-01T00:00:00Z"}))
    monkeypatch.setattr(Credentials, "refresh", lambda self, _: setattr(self, "token", "new"))
    drive.get_drive_service()
    assert json.loads(drive.TOKEN_FILE.read_text())["token"] == "new"
    assert drive.TOKEN_FILE.stat().st_mode & 0o777 == 0o600


# ---------------------------------------------------------------- the commands that trigger it

@pytest.fixture
def signed_in(monkeypatch):
    d = FakeDrive()
    monkeypatch.setattr(drive, "get_drive_service", lambda: d)
    return d


def fake_plan(monkeypatch):
    monkeypatch.setattr(sheet, "plan_rows", lambda *_: [
        {"project": "proj", "clip id": "b1_2", "title": "A title", "_rendered": True}])


def test_sheet_sync_adds_the_column_and_uploads(env, monkeypatch, signed_in):
    fake_plan(monkeypatch)
    old_headers = [h for h in sheet.HEADERS if h != "Drive file ID"]
    tab = FakeSheets([{**OK_ROW, "Status": "Candidate"}], old_headers)
    sheet.sync_project(env.parents[1], tab, SHEET_ID)
    assert tab.grid[0] == sheet.HEADERS
    assert tab.cell("Status") == "Rendered" and tab.cell("Drive file ID") == videos(signed_in)[0]


def test_sync_into_an_empty_tab_does_not_sweep(env, monkeypatch, signed_in):
    fake_plan(monkeypatch)
    other = signed_in.short(signed_in.folder(), ("other project", "b5_6"))
    tab = FakeSheets([])
    sheet.sync_project(env.parents[1], tab, SHEET_ID)
    assert other in signed_in.store and len(videos(signed_in)) == 2


def test_sheet_sync_survives_a_drive_failure(env, monkeypatch, signed_in):
    fake_plan(monkeypatch)
    signed_in.fail_upload = OSError("offline")
    tab = FakeSheets([{**OK_ROW, "Status": "Candidate"}])
    assert sheet.sync_project(env.parents[1], tab, SHEET_ID)["updated"] == 1
    assert tab.cell("Status") == "Rendered"


def test_reject_deletes_only_that_clips_copy(env, monkeypatch, signed_in):
    folder = signed_in.folder()
    fid, orphan = signed_in.short(folder), signed_in.short(folder, ("gone", "b5_6"))
    tab = FakeSheets([{**OK_ROW, "Drive file ID": fid}])
    monkeypatch.setattr(status, "get_sheets_service", lambda: tab)
    monkeypatch.setattr(sys, "argv", ["status", str(env.parents[1]), "--reject", "b1_2", "--sheet-id", SHEET_ID])
    status.main()
    assert tab.cell("Status") == "Rejected" and tab.cell("Drive file ID") == ""
    assert signed_in.log == [("delete", fid)] and orphan in signed_in.store


def test_posting_deletes_the_copy(env, monkeypatch, signed_in):
    from datetime import datetime
    project = env.parents[1]
    fid = signed_in.short(signed_in.folder())
    tab = FakeSheets([{**OK_ROW, "Status": "Approved", "Drive file ID": fid}])
    monkeypatch.setattr(post, "upload", lambda *a, **k: "vid12345678")
    monkeypatch.setattr(post, "link_many", lambda studio, items, on_done: {items[0][0]: True})
    s = post.Short(2, project, "b1_2", 1, env, "A title", {})
    post.run_real(None, None, tab, SHEET_ID, [s], [], [], iter([datetime.now().astimezone()]),
                  {project: "longvideoid"}, {})
    assert tab.cell("Status") == "Scheduled" and tab.cell("Drive file ID") == "" and videos(signed_in) == []
