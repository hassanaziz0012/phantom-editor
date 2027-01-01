"""Studio sends at most 10,000 rows, oldest first: the newest must never go missing without a word."""

from datetime import date, datetime, timedelta, timezone

import pytest

from youtube_api import performance_check, video_info
from youtube_api.models import Video
from youtube_api.studio import analytics
from youtube_api.studio.session import StudioError


class FakeStudio:
    """A channel with `per_day` rows for every day asked for."""
    channel_id = "c"

    def __init__(self, per_day=1):
        self.per_day, self.calls = per_day, 0

    def call(self, _, body):
        self.calls += 1
        q = body["nodes"][0]["value"]["query"]
        r = q["timeRange"]["dateIdRange"]
        day, end = (datetime.strptime(str(r[k]), "%Y%m%d").date() for k in ("inclusiveStart", "exclusiveEnd"))
        days = []
        while day < end:
            days += [analytics._date_id(day)] * self.per_day
            day += timedelta(days=1)
        days = days[: q["limit"]["pageSize"]]
        return {"results": [{"value": {"resultTable": {
            "dimensionColumns": [{"dimension": q["dimensions"][0], "dateIds": {"values": days}}],
            "metricColumns": [{"metric": {"type": "EXTERNAL_VIEWS"}, "counts": {"values": list(range(len(days)))}}]}}}]}


YESTERDAY = (date.today() - timedelta(days=1)).isoformat()


def test_a_daily_report_reaches_the_newest_day(capsys):
    rows = analytics.report(FakeStudio(), "daily", period="90d")
    assert len(rows) == 90 and rows[-1]["day"] == YESTERDAY
    assert not capsys.readouterr().err


def test_a_limit_that_cuts_says_so(capsys):
    assert len(analytics.query(FakeStudio(), ["DAY"], ["EXTERNAL_VIEWS"], period="90d", limit=10)) == 10
    assert "only the first 10 rows" in capsys.readouterr().err
    assert len(analytics.query(FakeStudio(), ["DAY"], ["EXTERNAL_VIEWS"], period="7d", limit=7)) == 7
    assert not capsys.readouterr().err


def test_more_rows_than_studio_sends_are_asked_for_in_parts():
    studio = FakeStudio(per_day=300)
    rows = analytics.query(studio, ["DAY", "VIDEO"], ["EXTERNAL_VIEWS"], period="90d")
    assert len(rows) == 300 * 90 and studio.calls > 1
    assert [r["day"] for r in rows] == sorted(r["day"] for r in rows) and rows[-1]["day"] == YESTERDAY


def test_a_day_that_is_too_big_fails():
    with pytest.raises(StudioError, match="newest rows are missing"):
        analytics.query(FakeStudio(per_day=20_000), ["DAY"], ["EXTERNAL_VIEWS"], period="7d")


PUBLISHED = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)


def window(*days):
    rows = [{"day": f"2026-12-0{i}", "impressions": n, "ctr": c, "views": 1} for i, (n, c) in enumerate(days, 1)]
    return performance_check.window_stats(PUBLISHED, rows)


def test_a_number_studio_holds_back_is_not_a_zero():
    assert window((100, 5.0), (300, 1.0))["ctr"] == 2.0
    assert window((100, None), (300, 1.0)) is None
    assert window((None, None), (300, 1.0)) is None
    assert window((0, None), (300, 1.0))["ctr"] == 1.0
    assert window((0, None), (0, None))["ctr"] is None


def test_info_shows_your_own_videos_analytics(monkeypatch):
    video = Video("abcdefghijk", "T", "", PUBLISHED, "", "c", "C")
    video.duration = "PT10S"
    studio = {"videos": {"abcdefghijk": {"totals": {"views": 5, "avg_view_duration_ms": 5000}, "daily": []}}, "channel": None}
    monkeypatch.setattr(video_info.video_analytics, "get_cached_channel_id", lambda: None)
    monkeypatch.setattr(video_info.video_analytics, "_scrape", lambda *a: pytest.fail("contacted Studio"))
    monkeypatch.setattr(video_info.video_analytics, "fetch_studio", lambda *a, **k: studio)
    result = video_info.get_owner_analytics(video)
    assert result["status"] == "ok" and result["data"]["totals"]["avg_view_percentage"] == 50.0
    monkeypatch.setattr(video_info.video_analytics, "fetch_studio", lambda *a, **k: None)
    assert video_info.get_owner_analytics(video) == {"status": "not_owner"}
