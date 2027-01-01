"""How long a post is by X's own count, for both the tweet writer and the poster."""

import re
import unicodedata

X_LIMIT = 280
X_LINK_LENGTH = 23   # every link, whatever its real length

_LINK = re.compile(r"https?://\S*[\w/#=&%-]", re.IGNORECASE)
_PICTURE = "(?:[\u2190-\u21ff\u2300-\u23ff\u2600-\u27bf\u2900-\u297f\u2b00-\u2bff\U0001f000-\U0001faff][\ufe0f\U0001f3fb-\U0001f3ff]*)"
_EMOJI = re.compile(
    "[\U0001f1e6-\U0001f1ff]{2}"                      # flags
    "|[0-9#*]\ufe0f?\u20e3"                           # keycaps
    "|[\u00a9\u00ae\u203c\u2049\u2122\u2139]\ufe0f"   # letters and signs drawn as emoji
    f"|{_PICTURE}[\U000e0020-\U000e007f]*(?:\u200d{_PICTURE})*"   # one emoji, or several joined into one
)
# Characters that count as 1 (Latin, Greek, Cyrillic, Arabic, dashes, quotes...); all others count as 2
_SINGLE = ((0, 4351), (8192, 8205), (8208, 8223), (8242, 8247))


def x_length(text: str) -> int:
    """The post's length as X counts it: a link is 23, an emoji is 2."""
    text, links = _LINK.subn("", unicodedata.normalize("NFC", text))
    text, emoji = _EMOJI.subn("", text)
    return links * X_LINK_LENGTH + emoji * 2 + sum(1 if any(a <= ord(c) <= b for a, b in _SINGLE) else 2 for c in text)
