"""Shorts cut from a long video's B-roll read the plan that B-roll was rendered from."""

import json

import pytest

from shorts.make import BrollSource


def plan(path, offset):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"windows": [[10.0, 20.0, offset]]}))


@pytest.fixture
def project(tmp_path):
    plan(tmp_path / "broll/research/render-plan.json", 7.0)   # a check after the render wrote this one
    (tmp_path / "broll/renders").mkdir()
    (tmp_path / "broll/renders/packed.mp4").touch()
    return tmp_path


def test_the_rendered_plan_wins(project):
    plan(project / "broll/renders/packed-plan.json", 3.0)
    assert BrollSource(project).locate(11.0, 12.0) == (project / "broll/renders/packed.mp4", 4.0, False)


def test_an_older_render_has_only_the_live_plan(project):
    assert BrollSource(project).locate(11.0, 12.0) == (project / "broll/renders/packed.mp4", 8.0, False)
