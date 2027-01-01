#!/usr/bin/env python3
"""
repetition_review.py

Finds places where a video says the same thing twice, from its captions (trimmed.srt,
the captions of final.mp4).

Three layers:
  1. Deterministic matching: signpost phrases ("like I said", "as I mentioned"),
     numbers/stats said again far apart, and word runs repeated far apart.
  2. Embedding similarity (Gemini): caption windows far apart in time that say
     the same thing in different words.
  3. A judge (Claude Sonnet, high effort, via BrowserLLM) that sees the whole
     numbered transcript plus every candidate from 1 and 2, and returns the
     repeats worth cutting or tightening.

If the embeddings or the judge fail, the layers that ran are still reported.

Usage:
    phantom edit review-repetition <project>/trimmed.srt
    phantom edit review-repetition trimmed.srt --no-llm --json-out flags.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from shared.srt import parse_srt
from shared.timecodes import format_timestamp

# Two mentions closer than this are one passage, not a repeat.
MIN_GAP_SEC = 30.0
# Caption windows embedded for the similarity layer.
WINDOW_TARGET_SEC = 12.0
# One video is one topic, so every window pair scores fairly high (Gemini: mean ~0.77). A pair
# is a candidate when its cosine similarity is at least this many standard
# deviations above the mean of all far-apart pairs, and above the absolute floor.
SIMILARITY_Z = 1.5
SIMILARITY_FLOOR = 0.75
MAX_SIMILARITY_PAIRS = 20
# Word-run repeats: n words, of which at least MIN_CONTENT_WORDS are not stopwords.
NGRAM_N = 4
MIN_CONTENT_WORDS = 2
# A number said more often than this is a name or the video's topic ("Opus 5.5"), not a restated stat.
MAX_NUMBER_MENTIONS = 4

SIGNPOSTS = [
    r"like i (?:said|mentioned|told you)",
    r"as i (?:said|mentioned|told you|explained)",
    r"i (?:already|just) (?:said|mentioned|told you|explained)",
    r"like i mentioned",
    r"as (?:i )?mentioned (?:before|earlier|above)",
    r"(?:said|mentioned) (?:it )?(?:before|earlier|in the intro)",
    r"to recap",
    r"(?:just )?to reiterate",
    r"once again",
    r"again,? (?:the|this|that)",
    r"remember,? (?:the|this|that|how|when|i)",
    r"so (?:yeah|basically|again)",
    r"in other words",
    r"the bottom line is",
]

STOPWORDS = set("""
a about above after again all also am an and any are as at be because been before being below
between both but by can could did do does doing don down during each even few for from further
get go going gonna got had has have having he her here hers him his how i if in into is it its
itself just know let like literally me more most my myself no nor not now of off on once only or
other our out over own really right same she should so some something stuff such than that the
their them then there these they thing things this those through to too um uh under until up
us very was we were what when where which while who whom why will with would yeah you your
yours actually basically okay ok kind sort mean want gotta
""".split())

LLM_TIMEOUT_SEC = 900


@dataclass
class Cue:
    id: int
    start: float
    end: float
    text: str


@dataclass
class Window:
    id: int
    first_cue: int
    last_cue: int
    start: float
    end: float
    text: str


@dataclass
class Candidates:
    signposts: list[dict] = field(default_factory=list)
    repeated_numbers: list[dict] = field(default_factory=list)
    repeated_phrases: list[dict] = field(default_factory=list)
    similar_windows: list[dict] = field(default_factory=list)
    embedding_error: str | None = None

    def count(self) -> int:
        return (len(self.signposts) + len(self.repeated_numbers)
                + len(self.repeated_phrases) + len(self.similar_windows))


def load_cues(srt_path: Path) -> list[Cue]:
    return [Cue(i + 1, s, e, t) for i, (s, e, t) in enumerate(parse_srt(srt_path))]


def build_windows(cues: list[Cue], target_sec: float = WINDOW_TARGET_SEC) -> list[Window]:
    """Group consecutive cues into windows of about ``target_sec`` seconds."""
    windows: list[Window] = []
    group: list[Cue] = []
    for cue in cues:
        group.append(cue)
        if group[-1].end - group[0].start >= target_sec:
            windows.append(_window(len(windows) + 1, group))
            group = []
    if group:
        if windows and group[-1].end - group[0].start < target_sec / 2:
            last = windows.pop()
            merged = [c for c in cues if last.first_cue <= c.id]
            windows.append(_window(last.id, merged))
        else:
            windows.append(_window(len(windows) + 1, group))
    return windows


def _window(wid: int, group: list[Cue]) -> Window:
    return Window(wid, group[0].id, group[-1].id, group[0].start, group[-1].end, " ".join(c.text for c in group))


def words_of(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:[.'][a-z0-9]+)*%?", text.lower())


# ---------------------------------------------------------------- layer 1


def find_signposts(cues: list[Cue]) -> list[dict]:
    pattern = re.compile(r"\b(?:" + "|".join(SIGNPOSTS) + r")\b", re.IGNORECASE)
    hits = []
    for cue in cues:
        for m in pattern.finditer(cue.text):
            hits.append({"cue": cue.id, "time": format_timestamp(cue.start), "phrase": m.group(0)})
    return hits


NUMBER_RE = re.compile(r"(?<![\w.])(\$?\d[\d,]*(?:\.\d+)?\s?(?:%|percent\b|k\b|x\b)?)", re.IGNORECASE)


def _normalize_number(raw: str) -> str:
    n = raw.lower().replace(",", "").replace(" ", "").replace("percent", "%")
    return n


def find_repeated_numbers(cues: list[Cue], min_gap: float = MIN_GAP_SEC) -> list[dict]:
    mentions: dict[str, list[Cue]] = defaultdict(list)
    for cue in cues:
        for m in NUMBER_RE.finditer(cue.text):
            num = _normalize_number(m.group(1))
            digits = re.sub(r"\D", "", num)
            # Single digits ("2 things", "step 3") are too common to mean anything.
            if len(digits) < 2 and not num.endswith("%"):
                continue
            mentions[num].append(cue)
    results = []
    for num, hits in mentions.items():
        if len(hits) > MAX_NUMBER_MENTIONS:
            continue
        if hits[-1].start - hits[0].start < min_gap:
            continue
        results.append({
            "number": num,
            "cues": [c.id for c in hits],
            "times": [format_timestamp(c.start) for c in hits],
        })
    return results


def find_repeated_phrases(cues: list[Cue], min_gap: float = MIN_GAP_SEC, n: int = NGRAM_N) -> list[dict]:
    """Word runs of ``n``+ words said again at least ``min_gap`` seconds later, grown to their full length."""
    tokens: list[tuple[str, Cue]] = [(w, c) for c in cues for w in words_of(c.text)]
    words = [w for w, _ in tokens]
    index: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for i in range(len(words) - n + 1):
        gram = tuple(words[i:i + n])
        if sum(w not in STOPWORDS for w in gram) >= MIN_CONTENT_WORDS:
            index[gram].append(i)

    seen: set[tuple[int, int]] = set()
    results = []
    for positions in index.values():
        for a_idx, a in enumerate(positions):
            for b in positions[a_idx + 1:]:
                if tokens[b][1].start - tokens[a][1].start < min_gap:
                    continue
                # Skip pairs already covered by a longer match found from an earlier n-gram.
                if (a, b) in seen:
                    continue
                length = n
                while b + length < len(words) and a + length < b and words[a + length] == words[b + length]:
                    length += 1
                for k in range(length - n + 1):
                    seen.add((a + k, b + k))
                results.append({
                    "phrase": " ".join(words[a:a + length]),
                    "first_cue": tokens[a][1].id,
                    "first_time": format_timestamp(tokens[a][1].start),
                    "repeat_cue": tokens[b][1].id,
                    "repeat_time": format_timestamp(tokens[b][1].start),
                })
    results.sort(key=lambda r: (r["first_cue"], r["repeat_cue"]))
    return results


# ---------------------------------------------------------------- layer 2


def embed_texts(texts: list[str]) -> np.ndarray:
    from metadata.recommendations.embed_my_videos import DEFAULT_BATCH_SIZE, fetch_embeddings_batch

    vectors: list[list[float]] = []
    for i in range(0, len(texts), DEFAULT_BATCH_SIZE):
        vectors += fetch_embeddings_batch(texts[i:i + DEFAULT_BATCH_SIZE], retry_delay=5.0)
    matrix = np.asarray(vectors, dtype=np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-9
    return matrix


def find_similar_windows(windows: list[Window], embeddings: np.ndarray, min_gap: float = MIN_GAP_SEC) -> list[dict]:
    sims = embeddings @ embeddings.T
    pairs = []
    for i in range(len(windows)):
        for j in range(i + 1, len(windows)):
            if windows[j].start - windows[i].end >= min_gap:
                pairs.append((float(sims[i, j]), i, j))
    if not pairs:
        return []
    values = np.array([p[0] for p in pairs])
    cutoff = max(SIMILARITY_FLOOR, float(values.mean() + SIMILARITY_Z * values.std()))
    picked = sorted((p for p in pairs if p[0] >= cutoff), reverse=True)[:MAX_SIMILARITY_PAIRS]
    return [
        {
            "similarity": round(s, 3),
            "first_window": windows[i].id,
            "first_cues": [windows[i].first_cue, windows[i].last_cue],
            "first_time": f"{format_timestamp(windows[i].start)}-{format_timestamp(windows[i].end)}",
            "repeat_window": windows[j].id,
            "repeat_cues": [windows[j].first_cue, windows[j].last_cue],
            "repeat_time": f"{format_timestamp(windows[j].start)}-{format_timestamp(windows[j].end)}",
        }
        for s, i, j in sorted(picked, key=lambda p: (p[1], p[2]))
    ]


def collect_candidates(cues: list[Cue], windows: list[Window], use_embeddings: bool = True) -> Candidates:
    cands = Candidates(
        signposts=find_signposts(cues),
        repeated_numbers=find_repeated_numbers(cues),
        repeated_phrases=find_repeated_phrases(cues),
    )
    if use_embeddings:
        try:
            cands.similar_windows = find_similar_windows(windows, embed_texts([w.text for w in windows]))
        except Exception as e:  # noqa: BLE001 - a failed embedding call only costs this layer
            cands.embedding_error = str(e)
            print(f"⚠️  Embedding layer failed, continuing without it: {e}", file=sys.stderr)
    return cands


# ---------------------------------------------------------------- layer 3


def numbered_transcript(cues: list[Cue]) -> str:
    return "\n".join(f"C{c.id} [{format_timestamp(c.start)}] {c.text}" for c in cues)


def judge(cues: list[Cue], cands: Candidates) -> list[dict]:
    from agentic.ask_browserllm import ask_browserllm, load_prompt, parse_json_response

    candidates_json = json.dumps({k: v for k, v in asdict(cands).items() if k != "embedding_error"}, indent=1)
    # transcript goes last so braces inside it are never mistaken for other placeholders
    prompt = load_prompt("review_repetition.md", candidates=candidates_json, transcript=numbered_transcript(cues))
    raw = ask_browserllm(prompt, provider="claude", model="sonnet", effort="high",
                         output_json=True, timeout=LLM_TIMEOUT_SEC)
    parsed = parse_json_response(raw)
    items = parsed.get("repeats", False) if isinstance(parsed, dict) else parsed
    if items is not None and not isinstance(items, list):
        raise ValueError(f"The judge's reply has no list of repeats: {raw[:300]}")
    return [f for f in (_resolve_flag(item, cues) for item in items or []) if f is not None]


def _cue_id(value: object) -> int | None:
    m = re.search(r"\d+", str(value))
    return int(m.group(0)) if m else None


def _resolve_flag(item: dict, cues: list[Cue]) -> dict | None:
    """Turn the judge's cue references into times, dropping anything that points nowhere."""
    by_id = {c.id: c for c in cues}
    ids = [_cue_id(item.get(k)) for k in ("repeat_from", "repeat_to", "original_from", "original_to")]
    rf, rt, of, ot = ids
    if rf not in by_id:
        return None
    rt = rt if rt in by_id and rt >= rf else rf
    flag = {
        "start": by_id[rf].start,
        "end": by_id[rt].end,
        "repeat_cues": [rf, rt],
        "action": str(item.get("action", "cut")).lower(),
        "reason": str(item.get("reason", "")).strip(),
        "quote": str(item.get("quote", "")).strip(),
    }
    if of in by_id:
        ot = ot if ot in by_id and ot >= of else of
        flag.update(original_start=by_id[of].start, original_end=by_id[ot].end, original_cues=[of, ot])
    return flag


def unjudged_flags(cands: Candidates, cues: list[Cue]) -> list[dict]:
    """Fallback when the judge can't run: the embedding pairs and repeated phrases as raw flags."""
    by_id = {c.id: c for c in cues}
    flags = []
    for p in cands.similar_windows:
        a, b = p["first_cues"], p["repeat_cues"]
        flags.append({
            "start": by_id[b[0]].start, "end": by_id[b[1]].end, "repeat_cues": b,
            "original_start": by_id[a[0]].start, "original_end": by_id[a[1]].end, "original_cues": a,
            "action": "check", "reason": f"similar wording (similarity {p['similarity']})", "quote": "",
        })
    for p in cands.repeated_phrases:
        c, o = by_id[p["repeat_cue"]], by_id[p["first_cue"]]
        flags.append({
            "start": c.start, "end": c.end, "repeat_cues": [c.id, c.id],
            "original_start": o.start, "original_end": o.end, "original_cues": [o.id, o.id],
            "action": "check", "reason": "same phrase said again", "quote": p["phrase"],
        })
    flags.sort(key=lambda f: f["start"])
    return flags


# ---------------------------------------------------------------- report


def review(srt_path: Path, use_embeddings: bool = True, use_llm: bool = True) -> dict:
    cues = load_cues(srt_path)
    if not cues:
        return {"judged": False, "judge_error": "no captions", "flags": [], "candidates": asdict(Candidates())}
    windows = build_windows(cues)
    print(f"📖 {len(cues)} captions, {len(windows)} windows from {srt_path.name}")
    cands = collect_candidates(cues, windows, use_embeddings)
    print(f"🔎 Candidates: {len(cands.signposts)} signposts, {len(cands.repeated_numbers)} repeated numbers, "
          f"{len(cands.repeated_phrases)} repeated phrases, {len(cands.similar_windows)} similar window pairs")

    judged, judge_error = False, None
    if use_llm:
        print("🤖 Judging repeats with Claude Sonnet (high effort) via BrowserLLM...")
        try:
            flags = judge(cues, cands)
            judged = True
        except Exception as e:  # noqa: BLE001 - fall back to the deterministic candidates
            judge_error = str(e)
            print(f"⚠️  Judge failed, reporting unjudged candidates: {e}", file=sys.stderr)
            flags = unjudged_flags(cands, cues)
    else:
        flags = unjudged_flags(cands, cues)

    flags.sort(key=lambda f: f["start"])
    return {"judged": judged, "judge_error": judge_error, "flags": flags, "candidates": asdict(cands)}


def format_flag(flag: dict) -> str:
    line = f"{format_timestamp(flag['start'])}-{format_timestamp(flag['end'])}"
    if "original_start" in flag:
        line += f" repeats {format_timestamp(flag['original_start'])}-{format_timestamp(flag['original_end'])}"
    line += f" [{flag.get('action', 'check')}]"
    if flag.get("reason"):
        line += f": {flag['reason']}"
    if flag.get("quote"):
        line += f' ("{flag["quote"]}")'
    return line


def main() -> None:
    parser = argparse.ArgumentParser(description="Find repeated passages in a video's captions (trimmed.srt).")
    parser.add_argument("srt", help="Captions file, normally <project>/trimmed.srt")
    parser.add_argument("--json-out", help="Write the full report as JSON here.")
    parser.add_argument("--no-embeddings", action="store_true", help="Skip the Gemini embedding layer.")
    parser.add_argument("--no-llm", action="store_true", help="Skip the Claude judge; report raw candidates.")
    args = parser.parse_args()

    srt_path = Path(args.srt).resolve()
    if not srt_path.is_file():
        sys.exit(f"Captions file not found: {srt_path}")

    report = review(srt_path, use_embeddings=not args.no_embeddings, use_llm=not args.no_llm)
    print()
    if report["flags"]:
        print(f"Repetition flags ({'judged' if report['judged'] else 'unjudged'}):")
        for flag in report["flags"]:
            print(f"  - {format_flag(flag)}")
    else:
        print("No repetition flags.")
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
