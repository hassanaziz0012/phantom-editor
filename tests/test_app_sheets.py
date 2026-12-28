"""The local copy of the sheet: edits show at once, leave in batches, find their row by key, and approvals go through the command."""

from __future__ import annotations

import pytest

from app import sheets_worker
from app.sheets import SheetsError, idea_id, plain_error, refusals, segments_from
from tests.test_app_support import add_project, ended, engine, make_engine, stage, wait_for  # noqa: F401


def clip(n: int, **more) -> dict:
    return {"project": "My video", "clip id": f"b{n}", "rank": str(n), "decision": "", "status": "Candidate", "title": f"Clip {n}", "verdict": "keep", **more}


@pytest.fixture
def filled(engine, stage):
    add_project(engine)
    stage.shorts = [clip(1), clip(2, status="Rendered"), clip(3, status="Rendered"), clip(4, status="Rendered")]
    stage.ideas = [{"idea": "One", "source": "a https://x.com/1", "decision": "", "reason": ""}, {"idea": "Two", "source": "", "decision": "", "reason": ""}]
    engine.sheets.sync()
    stage.sheet_calls.clear()
    return engine


def status(engine, clip_id: str) -> str:
    return next(c["status"] for c in engine.sheets.clips() if c["id"] == clip_id)


def test_edit_shows_at_once_and_leaves_in_one_trip(filled, stage):
    s = filled.sheets
    s.edit_short("My video", "b1", {"decision": "Selected"})
    s.edit_short("My video", "b1", {"decision": "Discarded", "title": "Better"})
    s.edit_idea(idea_id("One", "a https://x.com/1"), {"decision": "Yes"})
    assert s.shorts()["pending_writes"] == 3 and s.clips()[0]["decision"] == "Discarded" and not stage.sheet_calls
    s.sync()
    assert [(e["field"], e["value"]) for e in stage.sheet_calls[0]["edits"]] == [("decision", "Discarded"), ("title", "Better"), ("decision", "Yes")]
    assert s.shorts()["pending_writes"] == 0 and stage.shorts[0]["title"] == "Better" and s.idea_list()[0]["decision"] == "Yes"
    assert s.idea_list()[0]["source_url"] == "https://x.com/1"


def test_edits_survive_no_connection_and_a_restart(tmp_path, filled, stage):
    filled.sheets.edit_short("My video", "b1", {"decision": "Selected"})
    stage.sheet_error = RuntimeError("Unable to resolve host")
    filled.sheets.sync()
    assert filled.sheets.shorts()["error"] == "No connection to Google Sheets." and filled.sheets.clips()[0]["decision"] == "Selected"
    assert [i for i in filled.today() if i["kind"] == "sheets_error"]
    again = make_engine(tmp_path, stage)
    assert again.sheets.clips()[0]["decision"] == "Selected"
    stage.sheet_error = None
    again.sheets.sync()
    assert stage.shorts[0]["decision"] == "Selected" and again.sheets.shorts()["error"] is None
    again.stop()


def test_row_that_left_the_sheet(filled, stage):
    filled.sheets.edit_idea(idea_id("Two", ""), {"decision": "No"})
    stage.ideas.pop()   # archived meanwhile
    filled.sheets.sync()
    assert filled.sheets.shorts()["pending_writes"] == 0
    assert any(e == "toast" and "no longer in the sheet" in d["body"] for e, d in filled.events)


@pytest.mark.parametrize("changes", [{"status": "Posted"}, {"decision": "Maybe"}, {"rank": "1"}, {}, {"title": 5}, {"status": "Approved"}])
def test_edits_that_are_refused(filled, changes):
    with pytest.raises(SheetsError):
        filled.sheets.edit_short("My video", "b1", changes)   # b1 isn't rendered, so it can't be approved either
    with pytest.raises(KeyError):
        filled.sheets.edit_short("My video", "nope", {"decision": ""})


def test_approving_goes_through_the_command_and_a_refusal_comes_back(filled, stage):
    def command(job):
        stage.shorts[1]["status"], stage.shorts[3]["status"] = "Approved", "Rejected"   # what it writes to the sheet
        return ("print('❌ b3              not approved: the render QC fails (re-render it, or --skip-qc):')\n"
                                "print('     black: 1.2 s of black at 00:14 [B3]')\nprint('b2 Rendered -> Approved')")

    stage.script = command
    for name, verdict in (("b2", "Approved"), ("b3", "Approved"), ("b4", "Rejected")):
        filled.sheets.edit_short("My video", name, {"status": verdict})
    assert status(filled, "b3") == "Approved"
    filled.sheets.sync()
    [argv] = stage.ran_argv() or wait_for(stage.ran_argv)
    assert argv == ["shorts", "status", str(filled.projects_dir / "My video"), "--approve=b2,b3", "--reject=b4"]
    wait_for(lambda: filled.sheets.shorts()["pending_writes"] == 0)
    assert [status(filled, f"b{n}") for n in (2, 3, 4)] == ["Approved", "Rendered", "Rejected"]
    assert not [e for call in stage.sheet_calls for e in call["edits"]]   # the worker never writes a status
    problem = next(c["problem"] for c in filled.sheets.clips() if c["id"] == "b3")
    assert problem == "black: 1.2 s of black at 00:14"
    assert any(e == "toast" and d["title"] == "Not approved: Clip 3" and d["body"] == problem for e, d in filled.events)


def test_failed_approval_puts_everything_back(filled, stage):
    stage.script = lambda job: "import sys; sys.exit('No rows for this video')"
    filled.sheets.edit_short("My video", "b2", {"status": "Approved"})
    filled.sheets.sync()
    wait_for(lambda: filled.sheets.shorts()["pending_writes"] == 0)
    assert status(filled, "b2") == "Rendered" and filled.sheets.clips()[1]["problem"] == "No rows for this video"


def test_laptop_hands_approvals_to_the_pc(filled, stage):
    filled.config.update({"peer": {"role": "laptop"}})
    filled.sheets.edit_short("My video", "b2", {"status": "Approved"})
    filled.sheets.sync()
    [waiting] = filled.jobs.waiting_for_pc()
    assert waiting["spec"] == {"method": "PATCH", "path": "/api/shorts/My%20video/b2", "body": {"status": "Approved"}}
    filled.jobs.handed_over(waiting["id"])
    assert filled.sheets.shorts()["pending_writes"] == 0 and status(filled, "b2") == "Approved" and not stage.ran


def test_small_parsers():
    assert segments_from("00:05.0-00:12.5, 01:00.0-01:20.0, junk") == [{"start": 5, "end": 12.5}, {"start": 60, "end": 80}]
    assert refusals("b1 Rendered -> Approved\n❌ b2  not approved: x:\n     a: one [Q1]\n     b: two [Q2]\n") == {"b2": "a: one; b: two"}
    assert plain_error(ValueError("Google Sheets Spreadsheet ID is missing.")) == "Google Sheets isn't set up on this computer."


class FakeSheet:
    """Just enough of Google's client: a grid per tab. ``before_write`` lets the phone app get in between."""

    def __init__(self, **tabs):
        self.tabs, self.writes, self.before_write = tabs, [], lambda: None

    spreadsheets = values = lambda self: self

    def get(self, spreadsheetId, range=None, fields=None):
        if fields:
            return Reply({"sheets": [{"properties": {"title": "Short Videos", "sheetId": 1}}]})
        tab, cells = range.replace("'", "").split("!")
        rows = [list(r) for r in self.tabs[tab]]
        return Reply({"values": rows[:1] if cells == "1:1" else rows[1:] if cells.startswith("A2") else rows})

    def batchUpdate(self, spreadsheetId, body):
        self.before_write()
        for cell in body["data"]:
            tab, place = cell["range"].replace("'", "").split("!")
            self.writes.append((tab, place, cell["values"][0][0]))
            row = self.tabs[tab][int(place[1:]) - 1]
            column = ord(place[0]) - 65
            row.extend([""] * (column + 1 - len(row)))
            row[column] = cell["values"][0][0]
        return Reply({})


class Reply(dict):
    def execute(self):
        return self


@pytest.fixture
def sheet():
    return FakeSheet(**{"Ideas": [["Idea", "Source", "Source Type", "Confidence Score", "Best Formats", "Decision", "Reason"], ["One", "s1"], ["Two", "s2"], ["Two", "other"]],
                        "Short Videos": [["Project", "Clip ID", "Decision", "Title"], ["P", "b1", "", "x"], ["P", "b2", "", "y"]]})


def edit(tab, field, value, **key):
    return {"id": f"{field}-{value}", "tab": tab, "key": key, "field": field, "value": value}


def test_worker_finds_rows_by_key(sheet):
    reply = sheets_worker.sync(sheet, "id", [edit("ideas", "decision", "Yes", idea="Two", source="other"), edit("ideas", "reason", "r", idea="Gone", source=""),
                                             edit("shorts", "decision", "Selected", project="P", **{"clip id": "b2"})])
    assert sheet.writes == [("Ideas", "F4", "Yes"), ("Short Videos", "C3", "Selected")]
    assert reply["written"] == ["decision-Yes", "decision-Selected"] and reply["missing"] == ["reason-r"]
    assert reply["ideas"][2]["decision"] == "Yes" and reply["shorts"][1]["title"] == "y"


def test_worker_does_not_claim_a_write_that_missed(sheet):
    sheet.before_write = lambda: sheet.tabs["Ideas"].insert(1, ["New", "phone"])   # rows move at that very moment
    reply = sheets_worker.sync(sheet, "id", [edit("ideas", "decision", "Yes", idea="One", source="s1")])
    assert reply["written"] == [] and reply["missing"] == []
