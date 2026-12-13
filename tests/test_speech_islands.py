"""drop_speech_islands: short VAD hits isolated by long silence are noise, not speech (a jump cut if kept)."""
from types import SimpleNamespace

from projects.pipeline.steps import raw
from video_editing.trim_silences import drop_speech_islands


def test_drops_leading_blip_before_long_silence():
    # P vs NP: 0.43 s of noise at 2.07 s, first real word at 45 s.
    intervals = [(2.0667, 2.5), (45.0667, 46.3333), (46.6333, 51.1333)]
    kept, dropped = drop_speech_islands(intervals)
    assert dropped == [(2.0667, 2.5)]
    assert kept == intervals[1:]


def test_drops_trailing_and_middle_islands():
    intervals = [(0.5, 10.0), (20.0, 20.4), (30.0, 40.0), (50.0, 50.6)]
    kept, dropped = drop_speech_islands(intervals)
    assert dropped == [(20.0, 20.4), (50.0, 50.6)]
    assert kept == [(0.5, 10.0), (30.0, 40.0)]


def test_keeps_short_words_next_to_speech():
    # Short but close to other speech on one side: a real word ("So.") before a pause.
    intervals = [(0.2, 0.6), (1.0, 8.0), (8.3, 8.8), (20.0, 25.0)]
    kept, dropped = drop_speech_islands(intervals)
    assert dropped == []
    assert kept == intervals


def test_keeps_long_isolated_speech_and_lone_interval():
    assert drop_speech_islands([(0.0, 3.0), (60.0, 62.0)]) == ([(0.0, 3.0), (60.0, 62.0)], [])
    assert drop_speech_islands([]) == ([], [])


def test_detect_speech_drops_islands_after_cuts(monkeypatch):
    # A manual cut that leaves a sliver behind the blip-free speech is handled too.
    monkeypatch.setattr(raw, "get_speech_intervals", lambda _: [(2.0, 2.4), (45.0, 60.0)])
    ctx = SimpleNamespace(main_video="raw.mp4", cuts=[(45.5, 55.0)], cuts_file=SimpleNamespace(name="cuts.txt"))
    # (45.0, 45.5) is a 0.5 s sliver but sits 9.5 s from the next speech and 42.6 s after the blip: dropped.
    assert raw._detect_speech(ctx) == [(55.0, 60.0)]
