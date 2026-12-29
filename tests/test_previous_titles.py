"""A title that is replaced stays in metadata.json, whichever command replaces it."""

import json

import pytest

from metadata.approve_title import approve_title
from metadata.read_metadata import read_metadata


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "metadata.json").write_text(json.dumps({"title": "Mine", "titleReviewed": False, "titles": [{"rank": 1, "title": "Idea one"}]}))
    return tmp_path


def saved(folder):
    return json.loads((folder / "metadata.json").read_text())


def test_approve_title(folder):
    approve_title(str(folder), "1")
    assert (saved(folder)["title"], saved(folder)["previousTitles"]) == ("Idea one", ["Mine"])
    approve_title(str(folder), "1")
    assert saved(folder)["previousTitles"] == ["Mine"], "the same title again replaces nothing"
    approve_title(str(folder), "Mine")
    assert (saved(folder)["title"], saved(folder)["previousTitles"]) == ("Mine", ["Idea one"])


def test_title_picked_while_uploading(folder):
    upload = pytest.importorskip("youtube_api.upload_video")
    upload.confirm_title(read_metadata(folder), "1", keep=False)
    assert (saved(folder)["title"], saved(folder)["previousTitles"]) == ("Idea one", ["Mine"])
