"""Phrase -> word timestamp lookup over words.txt (see srt_to_words.py).

    load('research/words.txt')
    T('two critical')              # start time of the first match
    T('hacked', after=1.5)         # first match at/after 1.5 s
    T('websites', end=True)        # end time of the last word of the match

Matching ignores case and punctuation (keeps % and $).
"""
import re

W = []  # (start, end, normalized word)


def _norm(word):
    return re.sub(r"[^a-z0-9%$]", '', word.lower())


def read_words(path):
    """Parse words.txt (`start end word` per line, seconds) into [(start, end, word)]. The one parser for it."""
    out = []
    with open(path, encoding='utf-8') as f:
        for line in f:
            if line.strip():
                a, b, w = line.rstrip('\n').split(' ', 2)
                out.append((float(a), float(b), w))
    return out


def load(path):
    W.clear()
    W.extend((a, b, _norm(w)) for a, b, w in read_words(path))
    return W


def _find(phrase, after):
    ws = [_norm(x) for x in phrase.split()]
    if not W:
        raise RuntimeError('anchors: no transcript loaded, call load(path) first')
    for i in range(len(W) - len(ws) + 1):
        if W[i][0] >= after - 1e-6 and all(W[i + k][2] == ws[k] for k in range(len(ws))):
            return i, len(ws)
    raise KeyError(f'phrase not found: {phrase!r} after {after}. ' + _near(ws, after))


def _near(ws, after):
    """The transcript's closest word runs, so a miss (a contraction, a word Whisper heard differently) is easy to fix."""
    import difflib
    n, want = len(ws), ' '.join(ws)
    runs = [(difflib.SequenceMatcher(None, want, ' '.join(w[2] for w in W[i:i + n])).ratio(), i)
            for i in range(len(W) - n + 1) if W[i][0] >= after - 1e-6]
    best = sorted(runs, reverse=True)[:3]
    return 'Closest: ' + ', '.join('%r at %.2f' % (' '.join(w[2] for w in W[i:i + n]), W[i][0]) for _, i in best)


def matches(phrase, after=0.0):
    """Start times of every match at/after `after` (a phrase said more than once needs after=)."""
    ws = [_norm(x) for x in phrase.split()]
    return [W[i][0] for i in range(len(W) - len(ws) + 1)
            if W[i][0] >= after - 1e-6 and all(W[i + k][2] == ws[k] for k in range(len(ws)))]


def T(phrase, after=0.0, end=False):
    i, n = _find(phrase, after)
    return W[i + n - 1][1] if end else W[i][0]

