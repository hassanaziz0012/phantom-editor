"""The tweet writer and the poster count a post's length the way X does."""

import pytest

from metadata.auto_gen_tweet import format_tweet_template
from twitter.length import X_LIMIT, x_length

LINK = "https://youtu.be/abcdefghijk"


@pytest.mark.parametrize("text, length", [
    ("hello", 5), (LINK, 23), (f"see {LINK}.", 28), ("🎬", 2), ("👨‍👩‍👧‍👦", 2), ("👍🏽", 2), ("❤️", 2), ("🇵🇰", 2), ("1️⃣", 2),
    ("🎬🎬", 4), ("it’s — ok", 9), ("…", 2), ("日本", 4), ("e\u0301", 1),
])
def test_counts_like_x(text, length):
    assert x_length(text) == length


@pytest.mark.parametrize("word", ["word ", "🎬 ", "日本 ", "w"])
def test_a_long_tweet_is_cut_to_what_x_takes(word):
    tweet = format_tweet_template(word * 300).format(url=LINK)
    assert X_LIMIT - 12 < x_length(tweet) <= X_LIMIT


def test_a_tweet_that_fits_is_kept():
    assert format_tweet_template("a" * 255) == "a" * 255 + "\n\n{url}"
