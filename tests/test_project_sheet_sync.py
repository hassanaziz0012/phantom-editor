"""The YouTube tab sync (projects/google_sheet_utils.py) against a fake Sheets service."""

from __future__ import annotations

import itertools
import re
from types import SimpleNamespace

import pytest

from projects import google_sheet_utils as g

OLD_HEADERS = ["Project", "Title", "Status", "URL", "Publish Date", "Platform"]


class Call:
    def __init__(self, fn):
        self.execute = fn


class FakeSheets:
    def __init__(self, grid, columns=26):
        self.grid = [list(r) for r in grid]
        self.columns = columns
        self.writes: list[str] = []

    def spreadsheets(self):
        return self

    def values(self):
        return SimpleNamespace(get=lambda **_: Call(lambda: {"values": [list(r) for r in self.grid]}),
                               batchUpdate=lambda spreadsheetId, body: Call(lambda: self._write(body["data"])))

    def get(self, **_):
        return Call(lambda: {"sheets": [{"properties": {
            "title": "YouTube", "sheetId": 0, "gridProperties": {"columnCount": self.columns}}}]})

    def batchUpdate(self, spreadsheetId, body):
        def run():
            self.columns += body["requests"][0]["appendDimension"]["length"]
        return Call(run)

    def _write(self, data):
        for d in data:
            letters, row = re.search(r"!([A-Z]+)(\d+)$", d["range"]).groups()
            col = 0
            for c in letters:
                col = col * 26 + ord(c) - 64
            assert col - 1 + len(d["values"][0]) <= self.columns, "write past the grid"
            self.writes.append(letters + row)
            while len(self.grid) < int(row):
                self.grid.append([])
            line = self.grid[int(row) - 1]
            line += [""] * (col - 1 + len(d["values"][0]) - len(line))
            line[col - 1:col - 1 + len(d["values"][0])] = d["values"][0]


def project(name="p1", next_step="Record it", **kw):
    return SimpleNamespace(**{"name": name, "title": "T", "stage_name": "Scripted", "yt_url": None,
                              "next_step": next_step, **kw})


@pytest.fixture(autouse=True)
def lock(tmp_path, monkeypatch):
    monkeypatch.setattr(g, "SYNC_LOCK_FILE", tmp_path / "lock")


def sync(tab, *projects):
    return g.sync_projects_to_sheet(list(projects), "id", service=tab)


def test_column_is_added_and_only_changes_are_written():
    tab = FakeSheets([OLD_HEADERS, ["p1", "T", "Scripted", "", "", "YouTube"], ["", "a manual row"]])
    sync(tab, project())
    assert tab.grid[0] == OLD_HEADERS + ["Next step"] and tab.grid[1][6] == "Record it"
    assert tab.writes == ["G1", "G2"] and tab.grid[2] == ["", "a manual row"]
    tab.writes.clear()
    sync(tab, project())
    assert tab.writes == []


def test_added_column_skips_headerless_data_and_widens_the_grid():
    tab = FakeSheets([OLD_HEADERS, ["p1", "T", "Scripted", "", "", "YouTube", "", "my note"]], columns=8)
    sync(tab, project())
    assert tab.grid[1][7] == "my note" and tab.grid[0][8] == "Next step" and tab.grid[1][8] == "Record it"


def test_found_by_name_anywhere_and_in_new_rows():
    tab = FakeSheets([["next STEP ", *OLD_HEADERS]])
    sync(tab, project())
    assert tab.grid[1] == ["Record it", "p1", "T", "Scripted", "", "", "YouTube"]


def test_empty_sheet_gets_all_headers():
    tab = FakeSheets([])
    sync(tab, project())
    assert tab.grid[0] == OLD_HEADERS + ["Next step"] and tab.grid[1][6] == "Record it"


def test_archived_rows_are_cleared():
    row = ["", "", "", "YouTube", "Do something"]
    tab = FakeSheets([OLD_HEADERS + ["Next step"], ["gone", "T", "Scripted", *row[1:]], ["old", "T", "Archived", *row[1:]],
                      ["p1", "T", "Scripted", *row[1:4], "Record it"]])
    assert sync(tab, project())["archived"] == 1
    assert [r[2] for r in tab.grid[1:]] == ["Archived", "Archived", "Scripted"]
    assert [r[6] for r in tab.grid[1:]] == ["", "", "Record it"]
    assert sorted(tab.writes) == ["C2", "G2", "G3"]


def test_a_manual_row_above_the_projects_own_is_left_alone():
    url = "https://youtu.be/abcdefghij1"
    for manual in (["", "T", "Idea", "", "", "X"], ["", "Mine", "Idea", url, "", "X"]):
        tab = FakeSheets([OLD_HEADERS + ["Next step"], manual, ["p1", "T", "Old", "", "", "YouTube", ""]])
        sync(tab, project(yt_url=url))
        assert tab.grid[1] == manual and tab.grid[2][:4] == ["p1", "T", "Scripted", url]


def test_next_step_is_one_line_of_plain_text():
    tab = FakeSheets([OLD_HEADERS])
    sync(tab, project(next_step="\x1b[1m\x1b[38;5;208mFix\x1b[0m  metadata\n(bad)"))
    assert tab.grid[1][6] == "Fix metadata (bad)"


def test_mapping_never_confuses_next_step_with_another_field():
    fields = {"project": "Project", "title": "Title", "status": "Status", "url": "URL",
              "publish_date": "Publish Date", "platform": "Platform"}
    # any one other column missing, Next step in any position (including the fallback positions)
    for missing, pos in itertools.product([None, *fields], range(7)):
        headers = [h for k, h in fields.items() if k != missing]
        headers.insert(pos, "Next step")
        at = headers.index("Next step")
        mapping = g.parse_header_mapping(headers)
        assert mapping["next_step"] == at
        assert all(i != at for k, i in mapping.items() if k != "next_step"), headers
    assert g.parse_header_mapping(OLD_HEADERS)["next_step"] == -1
    # a second "Next step" column belongs to nobody
    assert g.parse_header_mapping([*OLD_HEADERS[:5], "Next step", "Next step"])["platform"] == -1
