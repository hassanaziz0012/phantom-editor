"""`phantom ideas archive` (ideas/archive_reviewed_ideas.py) against a fake Sheets service."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from ideas import archive_reviewed_ideas as a

HEADERS = ["Idea", "Source", "Source Type", "Confidence Score", "Best Formats", "Decision", "Reason"]


def idea(name, decision=""):
    return [name, f"src {name}", "YT Comments", "7", "YT video", decision, ""]


class Call:
    def __init__(self, fn):
        self.execute = fn


class FakeSheets:
    """Ideas and Ideas Archive as grids. ``meanwhile`` runs once, right after the rows are archived."""

    def __init__(self, rows, blank=3, meanwhile=None):
        self.ideas = [list(HEADERS)] + [list(r) for r in rows] + [[""] * 7 for _ in range(blank)]
        self.archive = [HEADERS + ["Reviewed"]]
        self.meanwhile = meanwhile
        self.batches = 0

    def spreadsheets(self):
        return self

    def get(self, **_):
        return Call(lambda: {"sheets": [
            {"properties": {"title": "Ideas", "sheetId": 5, "gridProperties": {"rowCount": len(self.ideas)}}},
            {"properties": {"title": "Ideas Archive", "sheetId": 6, "gridProperties": {"rowCount": 100}}}]})

    def values(self):
        return SimpleNamespace(get=self._get, append=self._append)

    def _get(self, range, **_):
        start = int(range.split("!A")[1].split(":")[0]) - 1
        grid = [list(r) for r in self.ideas[start:]]
        for r in grid:   # the API leaves out trailing empty cells and rows
            while r and r[-1] == "":
                r.pop()
        while grid and not grid[-1]:
            grid.pop()
        return Call(lambda: {"values": grid})

    def _append(self, body, **_):
        def run():
            self.archive += body["values"]
            if self.meanwhile:
                self.meanwhile(self.ideas)
        return Call(run)

    def batchUpdate(self, body, **_):
        def run():
            self.batches += 1
            for r in body["requests"]:
                if "updateCells" in r:
                    i = r["updateCells"]["range"]["startRowIndex"]
                    self.ideas[i] = [""] * 7
                else:
                    m = r["moveDimension"]
                    row = self.ideas.pop(m["source"]["startIndex"])
                    self.ideas.insert(m["destinationIndex"] - 1, row)
        return Call(run)

    def names(self):
        return [(r[0], r[5]) for r in self.ideas[1:] if r[0]]


@pytest.fixture
def run(monkeypatch):
    def go(sheet, **kwargs):
        monkeypatch.setattr(a, "get_sheets_service", lambda: sheet)
        monkeypatch.setattr(a, "ensure_ideas_sheet_headers", lambda *_: list(HEADERS))
        return a.archive_reviewed_ideas("sheet", **kwargs)
    return go


def test_moves_reviewed_rows_and_keeps_the_grid(run):
    s = FakeSheets([idea("a", "Yes"), idea("b"), idea("c", "No"), idea("d")])
    size = len(s.ideas)
    assert run(s) == {"archived": 2, "remaining": 2}
    assert s.names() == [("b", ""), ("d", "")]
    assert [r[0] for r in s.archive[1:]] == ["a", "c"]
    assert len(s.ideas) == size and s.batches == 1


def test_a_decision_made_meanwhile_survives(run):
    def decide(rows):
        rows[2][5] = "Maybe"
    s = FakeSheets([idea("a", "Yes"), idea("b"), idea("c", "No")], meanwhile=decide)
    run(s)
    assert s.names() == [("b", "Maybe")]


def test_rows_added_or_moved_meanwhile_are_found_again(run):
    s = FakeSheets([idea("a", "Yes"), idea("b")], meanwhile=lambda rows: rows.insert(1, idea("new")))
    run(s)
    assert s.names() == [("new", ""), ("b", "")]


def test_a_changed_decision_is_left_alone(run, capsys):
    def flip(rows):
        rows[1][5] = "No"
    s = FakeSheets([idea("a", "Yes"), idea("b")], meanwhile=flip)
    run(s)
    assert s.names() == [("a", "No"), ("b", "")]
    assert "changed meanwhile" in capsys.readouterr().out


def test_only_as_many_duplicates_as_were_archived(run):
    s = FakeSheets([idea("a", "Yes"), idea("a", "Yes"), idea("a")], blank=0)
    run(s)
    assert s.names() == [("a", "")]


def test_changed_columns_and_dry_run_touch_nothing(run):
    s = FakeSheets([idea("a", "Yes")], meanwhile=lambda rows: rows[0].reverse())
    run(s)
    assert s.batches == 0
    s = FakeSheets([idea("a", "Yes")])
    assert run(s, dry_run=True) == {"archived": 1, "remaining": 0}
    assert s.batches == 0 and len(s.archive) == 1
