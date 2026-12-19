import pytest

from youtube_api.studio import content


class FakeStudio:
    def __init__(self, video):
        self.video = video

    def call(self, endpoint, body):
        return {"videos": [self.video]}


@pytest.mark.parametrize("tags, lang, expected", [
    ({"values": ["a", "b"]}, {"value": "en"}, ["a", "b"]),
    (["a", "b"], "en", ["a", "b"]),
    ([{"value": "a"}, {"value": "b"}], "en", ["a", "b"]),
    (None, None, None),
    ({}, {}, None),
])
def test_get_videos_tags_and_language_shapes(tags, lang, expected):
    video = {"videoId": "x", "tags": tags, "audioLanguage": lang}
    out = content.get_videos(FakeStudio(video), ["x"])[0]
    assert out["tags"] == expected
    assert out["audio_language"] == ("en" if lang else None)
