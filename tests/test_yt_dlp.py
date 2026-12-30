"""YouTube blocks the IPv4 address, so yt-dlp must use IPv6 when there is one; unfinished streams are skipped."""

from datetime import datetime

import pytest

from metadata.recommendations import summarize_my_channel as channel
from shared import yt_dlp
from youtube_api.models import Video


@pytest.mark.parametrize("ipv6", [True, False])
def test_ipv6_only_when_available(monkeypatch, ipv6):
    monkeypatch.setattr(yt_dlp, "has_public_ipv6", lambda: ipv6)
    command = yt_dlp.yt_dlp_command()
    assert command[:3] == ["yt-dlp", "--js-runtimes", "node"]
    assert ("--force-ipv6" in command) is ipv6


@pytest.mark.parametrize("status", ["live", "upcoming"])
def test_unfinished_stream_is_not_downloaded(monkeypatch, tmp_path, status):
    stream = Video("abc", "Stream", "", datetime(2026, 12, 29), "", "c", "C", live_broadcast=status)
    monkeypatch.setattr(channel, "load_channel_videos", lambda *a, **k: ([stream], "c", None))
    monkeypatch.setattr(channel, "summarize_single_video", lambda v: pytest.fail("tried to download the stream"))
    assert channel.summarize_channel(output_path=tmp_path / "videos.json") == []
