from collections import Counter
from datetime import datetime, timedelta

import pytest

from youtube_api.studio import insights
from youtube_api.studio import next_upload as nu

NOW = datetime(2026, 12, 28, 12, 0)


def hours(*per_day):
    """Hourly views from daily totals, spread evenly (each total is a multiple of 24, or lands in one hour)."""
    c = Counter()
    for d, n in enumerate(per_day):
        if n % 24:
            c[d * 24] += n
        else:
            for h in range(24):
                c[d * 24 + h] += n // 24
    return c


def video(vid, age_hours, views=0):
    return {"video_id": vid, "title": vid, "privacy": "public", "views": views,
            "published": (NOW - timedelta(hours=age_hours)).isoformat(timespec="minutes")}


def test_steady_then_dead_is_flat():
    h = hours(480, 408, 600, 20)
    assert nu.is_flat(h, 96, nu.best_window(h, 96))
    assert not nu.is_flat(h, 72, nu.best_window(h, 72))


def test_quiet_second_day_is_never_called_flat():
    h = hours(72, 0, 240, 240, 0)
    assert not nu.is_flat(h, 48, nu.best_window(h, 48))
    assert nu.flat_after(h, 120) > 96


def test_still_running_has_no_flat_hour():
    assert nu.flat_after(hours(240, 240, 240, 240), 96) is None


def test_forecast_only_uses_videos_that_lasted_longer():
    assert nu.forecast([80, 90, 100, 200], 95)["expected"] == 150
    assert nu.forecast([80, 90, 100, 200], 95)["based_on"] == 2
    assert nu.forecast([80, 90, 100, 200], 250) is None
    assert nu.forecast([80, 90], 10) is None


def test_best_slot_wraps_into_the_next_day():
    # 28 Dec 2026 is a Monday
    online = [{"day": "Mon", "hour": 9, "viewers": 1.0}, {"day": "Tue", "hour": 9, "viewers": 0.8},
              {"day": "Mon", "hour": 20, "viewers": 0.5}]
    assert nu.best_slot(NOW + timedelta(minutes=30), online) == datetime(2026, 12, 29, 9)
    assert nu.best_slot(NOW, "not_enough_data") is None


def setup(latest_hours, age, counter=None):
    old = [video(f"old{i}", 400 + 48 * i) for i in range(5)]
    latest = video("new", age, sum(latest_hours.values()) if counter is None else counter)
    return [latest, *old], {"new": latest_hours, **{v["video_id"]: hours(240, 240, 240, 0) for v in old}}


def test_recommend_upload_now():
    r = nu.recommend(*setup(hours(240, 480, 240, 2), 96), None, NOW)
    assert r["verdict"] == "upload_now" and r["ready_at"] == "2026-12-28T12:00"
    assert "UPLOAD NOW" in nu.describe(r)


def test_recommend_wait_predicts_the_usual_push_length():
    r = nu.recommend(*setup(hours(240, 480), 48), None, NOW)
    assert r["verdict"] == "wait"
    assert datetime.fromisoformat(r["ready_at"]) == NOW + timedelta(hours=r["typical_push_hours"] - 48)
    assert "WAIT" in nu.describe(r)


@pytest.mark.parametrize("counter, verdict", [(100, "upload_now"), (1000, "unknown")])
def test_incomplete_hourly_data_is_not_read_as_flat(counter, verdict):
    r = nu.recommend(*setup(Counter({0: 90}), 96, counter), None, NOW)
    assert r["verdict"] == verdict
    nu.describe(r)


ONLINE = [{"day": d, "hour": h, "viewers": h} for d in insights.DAYS for h in range(24)]
ASKED = ["Are the numbers complete?", "Is it 3 days old?", "Is it quiet now?", "When is the push over?", "Which hour is best?"]


@pytest.mark.parametrize("latest, online, verdict, states", [
    (dict(latest_hours=hours(240, 480, 240, 2), age=96), ONLINE, "upload_now", "yes yes yes skip found"),
    (dict(latest_hours=hours(240, 480, 240, 2), age=96), None, "upload_now", "yes yes yes skip no"),
    (dict(latest_hours=hours(240, 480), age=48), ONLINE, "wait", "yes no no found found"),
    (dict(latest_hours=hours(240, 2), age=48), ONLINE, "wait", "yes no yes found found"),   # quiet, but too early to call
    (dict(latest_hours=hours(*[240] * 8), age=192), ONLINE, "wait", "yes yes no no skip"),   # outlasted all the others
    (dict(latest_hours=Counter({0: 90}), age=96, counter=1000), ONLINE, "unknown", "no skip skip skip skip"),
])
def test_why_follows_the_verdict(latest, online, verdict, states):
    r = nu.recommend(*setup(**latest), online, NOW)
    why = r["why"]
    assert r["verdict"] == verdict
    assert [w["ask"] for w in why] == ASKED
    assert " ".join(w["state"] for w in why) == states
    # The first three decide it, exactly as the rule does
    assert (verdict == "upload_now") == all(w["state"] == "yes" for w in why[:3])
    # The times in it are the ones it recommends
    if why[4]["state"] == "found":
        assert why[4]["answer"] == f"{{{r['suggested_slot']}}}"
    if why[3]["state"] == "found":
        assert why[3]["answer"] == f"{{{r['ready_at']}}}"
        assert all(f"{{{t}}}" in why[3]["text"] for t in r["ready_between"]) or r["ready_between"][0] == r["ready_between"][1]


def test_why_has_too_little_history():
    videos, h = setup(hours(240, 480), 48)
    why = nu.recommend(videos[:3], h, ONLINE, NOW)["why"]
    assert why[3]["answer"] == "Can't tell" and "at least 4, and there are 2" in why[3]["text"]
    assert why[4]["state"] == "skip"


def test_why_says_the_thresholds_in_use(monkeypatch):
    for name, value in dict(MIN_AGE_HOURS=48, FLAT_SHARE=0.2, FLAT_VIEWS=7, MIN_COVERAGE=0.4, HISTORY_VIDEOS=9).items():
        monkeypatch.setattr(nu, name, value)
    r = nu.recommend(*setup(hours(240, 480, 0), 72), ONLINE, NOW)
    text = " ".join(w["ask"] + w["text"] for w in r["why"])
    assert r["verdict"] == "upload_now"
    for said in ("Below 40%", "Is it 2 days old?", "Quiet is 96 or fewer: 20%", "(480), but at least 7", "your last 9 finished"):
        assert said in text


def test_quiet_limit_is_the_rule():
    for best in range(0, 500):
        limit = nu.quiet_views(best)
        for last in (limit, limit + 1):
            assert nu.is_flat(Counter({80: last}), 96, best) == (last <= max(nu.FLAT_VIEWS, nu.FLAT_SHARE * best))


def test_hourly_views_counts_the_publish_hour():
    v = {"video_id": "a", "published": "2026-12-01T10:40"}
    rows = [{"video": "a", "hour": "2026-12-01T10:00", "external_views": 5},
            {"video": "a", "hour": "2026-12-01T12:00", "external_views": 7},
            {"video": "b", "hour": "2026-12-01T12:00", "external_views": 9}]
    assert nu.hourly_views(rows, [v]) == {"a": Counter({0: 5, 1: 7})}


def test_audience_hours_are_shifted_from_utc_to_local():
    online = [0.0] * 168
    online[6 * 24 + 21] = 1.0   # Sunday 21:00 UTC
    peak = lambda offset: max(insights._local_week(online, offset), key=lambda r: r["viewers"])
    assert (peak(0)["day"], peak(0)["hour"]) == ("Sun", 21)
    assert (peak(5)["day"], peak(5)["hour"]) == ("Mon", 2)
