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

    def append(self, spreadsheetId, range, valueInputOption, insertDataOption, body):
        assert (valueInputOption, insertDataOption) == ("RAW", "OVERWRITE")
        rows = self.tabs[range.replace("'", "").split("!")[0]]
        while rows and not any(rows[-1]):   # the blank rows below the table are filled first
            rows.pop()
        rows.extend(list(r) for r in body["values"])
        self.appended = body["values"]
        return Reply({})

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


def test_worker_looks_again_right_before_it_writes(sheet):
    """The phone moved rows while the other tab was being read."""
    read, moved = sheet.get, []
    def get(**what):
        reply = read(**what)
        if "Short Videos" in what.get("range", "") and not moved:
            moved.append(sheet.tabs["Ideas"].insert(1, ["New", "phone"]))
        return reply
    sheet.get = get
    reply = sheets_worker.sync(sheet, "id", [edit("ideas", "decision", "Yes", idea="One", source="s1"), edit("shorts", "decision", "Selected", project="P", **{"clip id": "b1"})])
    assert reply["written"] == ["decision-Yes", "decision-Selected"] and [r["decision"] for r in reply["ideas"]] == ["", "Yes", "", ""]


def test_worker_keeps_a_newer_value(sheet):
    sheet.tabs["Short Videos"][1][2:] = ["Discarded", "x"]
    b1 = {"project": "P", "clip id": "b1"}
    reply = sheets_worker.sync(sheet, "id", [{**edit("shorts", "decision", "Selected", **b1), "old": [""]}, {**edit("shorts", "title", "z", **b1), "old": ["w", "x"]}])
    assert reply["kept"] == [{"id": "decision-Selected", "value": "Discarded"}] and reply["written"] == ["title-z"] and not reply["missing"]
    assert sheet.writes == [("Short Videos", "D2", "z")]
    reply = sheets_worker.sync(sheet, "id", [{**edit("shorts", "decision", "Discarded", **b1), "old": [""]}])
    assert reply["written"] == ["decision-Discarded"] and not reply["kept"], "the same answer given twice is no clash"


def test_worker_answers_every_copy_of_an_idea(sheet):
    """An idea that's in the tab twice kept coming back: only the first copy got the answer."""
    sheet.tabs["Ideas"].append(["Two", " s2 "])
    yes = [edit("ideas", "decision", "Yes", idea="Two", source="s2")]
    reply = sheets_worker.sync(sheet, "id", yes)
    assert sheet.writes == [("Ideas", "F3", "Yes"), ("Ideas", "F5", "Yes")] and reply["written"] == ["decision-Yes"]
    assert [r["decision"] for r in reply["ideas"]] == ["", "Yes", "", "Yes"], "the same words from another source are another idea"
    sheets_worker.sync(sheet, "id", yes)
    assert len(sheet.writes) == 2, "nothing left to write"


def test_worker_answers_the_copy_left_blank_before(sheet):
    sheet.tabs["Ideas"] += [["Two", "s2"], ["Two", "s2", "", "", "", "No"]]
    sheet.tabs["Ideas"][2] = ["Two", "s2", "", "", "", "Yes"]
    reply = sheets_worker.sync(sheet, "id", [edit("ideas", "decision", "Yes", idea="Two", source="s2")])
    assert sheet.writes == [("Ideas", "F5", "Yes"), ("Ideas", "F6", "Yes")] and reply["written"] == ["decision-Yes"]


def test_worker_waits_for_every_copy(sheet):
    sheet.tabs["Ideas"].append(["Two", "s2"])
    sheet.before_write = lambda: sheet.tabs["Ideas"].insert(4, ["New", "phone"])   # the second copy moves at that very moment
    reply = sheets_worker.sync(sheet, "id", [edit("ideas", "decision", "Yes", idea="Two", source="s2")])
    assert reply["written"] == [] and reply["missing"] == []


def new(idea, source=""):
    return {"id": f"new-{idea}", "tab": "ideas", "key": {"idea": idea, "source": source}, "field": "new row", "value": "My idea"}


def test_worker_adds_his_own_ideas(sheet):
    sheet.tabs["Ideas"].append([""] * 7)
    edits = [new("=SUM of my week", "https://x.com/1"), new("5/6"), new("One", "s1"), edit("ideas", "decision", "Yes", idea="5/6", source="")]
    reply = sheets_worker.sync(sheet, "id", edits)
    assert sheet.appended == [["=SUM of my week", "https://x.com/1", "My idea", "", "", "", ""], ["5/6", "", "My idea", "", "", "", ""]]   # "One" is there already
    assert sheet.writes == [("Ideas", "F6", "Yes")] and sheet.tabs["Ideas"][1:4] == [["One", "s1"], ["Two", "s2"], ["Two", "other"]]
    assert sorted(reply["written"]) == ["decision-Yes", "new-5/6", "new-=SUM of my week", "new-One"] and not reply["missing"]
    assert [(r["idea"], r["source type"], r["decision"]) for r in reply["ideas"][3:]] == [("=SUM of my week", "My idea", ""), ("5/6", "My idea", "Yes")]
    rows = len(sheet.tabs["Ideas"])
    assert "new-5/6" in sheets_worker.sync(sheet, "id", edits)["written"] and len(sheet.tabs["Ideas"]) == rows, "asking twice adds it once"


def test_worker_adds_by_header_and_never_half(sheet):
    sheet.tabs["Ideas"] = [["Decision", "Reason", "Type", "Best Formats", "Title", "Source"], ["", "", "Reddit", "", "Old", "s"]]
    sheets_worker.sync(sheet, "id", [new("Mine", "a note")])
    assert sheet.tabs["Ideas"][2] == ["", "", "My idea", "", "Mine", "a note"]
    sheet.tabs["Ideas"] = [["Idea", "Decision", "Reason", "Best Formats"], ["Old"]]
    with pytest.raises(ValueError):
        sheets_worker.sync(sheet, "id", [new("Mine", "a note")])
    assert len(sheet.tabs["Ideas"]) == 2
