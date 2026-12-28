"""The one part of the app that is still Python: the short trip to the sheet (app/sheets_worker.py). It writes by key, never by row number."""

import pytest

from app import sheets_worker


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
