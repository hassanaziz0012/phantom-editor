"""The deterministic QC checks. Each one guards against a failure that really happened (docs/render-issues.md;
the ids are in each Result) and measures the rendered files, not the code that made them.

A check returns a Result: PASS, WARN (worth a look, doesn't block), FAIL (blocks publishing) or SKIP (the
inputs it needs aren't there, e.g. a render from before the file existed). Thresholds sit at a known-bad /
known-good boundary measured on real projects and on synthetic broken files (tests/test_qc_checks.py).
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from qc import media
from qc.media import MediaError

PASS, WARN, FAIL, SKIP = "PASS", "WARN", "FAIL", "SKIP"


@dataclass
class Result:
    check: str                     # e.g. "final.av_duration"
    status: str
    detail: str
    issues: tuple[str, ...] = ()   # docs/render-issues.md ids this guards
    data: dict = field(default_factory=dict)
    error: bool = False            # the check couldn't measure, so the result isn't worth keeping

    @property
    def failed(self) -> bool:
        return self.status == FAIL


def _guard(check: str, issues: tuple[str, ...], fn, *args, **kw) -> Result:
    """Run a measurement; an unreadable file or any other error is a FAIL of that check, not a crash of the
    whole run."""
    try:
        return fn(*args, **kw)
    except FileNotFoundError as e:
        return Result(check, SKIP, f"missing: {e.filename or e}", issues, error=True)
    except Exception as e:  # noqa: BLE001
        return Result(check, FAIL, str(e) or type(e).__name__, issues, error=True)


# ---------------------------------------------------------------- container / encode

def readable(check: str, path: Path, need_audio: bool = True) -> Result:
    """ffprobe parses the file and it has a video (and an audio) stream. (A10: truncated file, no moov atom.)"""
    def run():
        p = media.probe(path)
        missing = [k for k, s in (("video", p.video), ("audio", p.audio if need_audio else True)) if not s]
        if missing:
            return Result(check, FAIL, f"no {' or '.join(missing)} stream", ("A10",))
        return Result(check, PASS, f"{p.duration:.2f}s, {p.video.width}x{p.video.height}", ("A10",))
    return _guard(check, ("A10",), run)


def stream_integrity(check: str, path: Path) -> Result:
    """Every packet of every stream parses: ``ffmpeg -c copy`` to null prints no error. Catches zero-filled or
    torn mdat ranges ("Invalid NAL unit size (0 > N)", A3) at disk speed, without decoding."""
    def run():
        r = media._run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-map", "0", "-c", "copy",
                        "-f", "null", "-"], text=True, errors="replace")
        lines = [l for l in r.stderr.splitlines() if l.strip()]
        if r.returncode != 0 or lines:
            return Result(check, FAIL, f"{len(lines)} error line(s): {'; '.join(lines[:3]) or r.returncode}", ("A3",))
        return Result(check, PASS, "all packets parse", ("A3",))
    return _guard(check, ("A3",), run)


def full_decode(check: str, path: Path) -> Result:
    """Decoding every frame prints no error (A3). Minutes on a long film, so only with --full."""
    def run():
        errors = media.decode_errors(path)
        if errors:
            return Result(check, FAIL, f"decode errors: {'; '.join(errors[:3])}", ("A3",))
        return Result(check, PASS, "decodes cleanly", ("A3",))
    return _guard(check, ("A3",), run)


def av_duration(check: str, path: Path, tolerance: float = 1 / 30 + 0.002, issues=("A3", "B1", "C3")) -> Result:
    """The video and audio streams play for the same time (within a frame). A Short whose pieces each kept a
    partial frame ran 0.05-0.22 s longer than its audio (B1); a truncated or stalled encode ends one stream early
    (A3). Uses the stream durations the player uses (the MP4 edit list trims AAC's priming and padding, which
    counting packets would include)."""
    def run():
        p = media.probe(path)
        vd, ad = p.video.duration, p.audio.duration
        delta = vd - ad
        ok = abs(delta) <= tolerance
        detail = f"video {vd:.3f}s, audio {ad:.3f}s (video {'+' if delta >= 0 else ''}{delta * 1000:.0f} ms)"
        return Result(check, PASS if ok else FAIL, detail, issues, {"delta": delta})
    return _guard(check, issues, run)


def frame_count(check: str, path: Path, expected: int, tolerance: int = 1, issues=("B1", "B11")) -> Result:
    """The video has the frame count its cut list implies (a dropped or padded piece shifts everything after it)."""
    def run():
        _, _, n = media.stream_extent(path, "v:0")
        ok = abs(n - expected) <= tolerance
        return Result(check, PASS if ok else FAIL, f"{n} frames, expected {expected}", issues)
    return _guard(check, issues, run)


def keyframes(check: str, path: Path, max_gap: float = 1.05) -> Result:
    """A keyframe at least every second. x264's default (250 frames, 8.3 s) made frame-accurate seeks in the
    B-roll kit freeze, then jump (A4)."""
    def run():
        gap, at = media.keyframe_gaps(path)
        ok = gap <= max_gap
        where = f" (from {at:.1f}s)" if at is not None and not ok else ""
        return Result(check, PASS if ok else FAIL, f"max keyframe gap {gap:.2f}s{where}", ("A4",))
    return _guard(check, ("A4",), run)


def frame_rate(check: str, path: Path, expected: float, source: Path | None = None) -> Result:
    """Constant frame rate at the pipeline's rate; a source at another rate is converted, which is noted (A11)."""
    def run():
        p = media.probe(path)
        fps = p.video.fps
        if abs(fps - expected) > 0.01:
            return Result(check, FAIL, f"{fps:g} fps, expected {expected:g}", ("A11",))
        note = ""
        if source is not None and Path(source).is_file():
            src = media.probe(source).video
            if src and abs(src.fps - expected) > 0.05:
                return Result(check, WARN, f"{fps:g} fps from a {src.fps:g} fps source (converted)", ("A11",))
        return Result(check, PASS, f"{fps:g} fps{note}", ("A11",))
    return _guard(check, ("A11",), run)


def true_peak(check: str, path: Path, ceiling: float = -1.0) -> Result:
    """True peak (4x oversampled) at or under -1 dBTP: a B-roll mix once peaked at +0.3 dBFS (A8), and a sample-peak
    limiter lets inter-sample peaks through the AAC encode."""
    def run():
        l = media.loudness(path)
        ok = l.true_peak <= ceiling
        return Result(check, PASS if ok else FAIL,
                      f"true peak {l.true_peak:+.1f} dBTP, {l.integrated:.1f} LUFS", ("A8",),
                      {"true_peak": l.true_peak, "lufs": l.integrated})
    return _guard(check, ("A8",), run)


def encoded_sound(check: str, video: Path, source: Path) -> Result:
    """No AAC frame of the file was damaged by the encoder (A12): compared with the uncompressed audio it came from."""
    def run():
        from broll_kit.scripts.plumbing import soundcheck
        hurt = soundcheck.damaged(str(video), str(source))
        if hurt is None:
            return Result(check, SKIP, f"{source.name} isn't this file's sound (spliced or mixed since)", ("A12",))
        if hurt:
            return Result(check, FAIL, f"{len(hurt)} frame(s) damaged by the AAC encoder (pops) at "
                          f"{', '.join(f'{t:.2f}s' for t in hurt[:8])}", ("A12",), {"at": hurt})
        return Result(check, PASS, f"every AAC frame matches {source.name}", ("A12",))
    return _guard(check, ("A12",), run)


def encode_stamp(check: str, path: Path, relight_requested: bool | None) -> Result:
    """final.mp4 says what its encode really did (comment tag, written by the pipeline). --relight once fell back to
    a plain encode while the log said relight was on (E2), and was skipped because final.mp4 existed (E1)."""
    def run():
        r = media._run(["ffprobe", "-v", "error", "-show_entries", "format_tags=comment", "-of",
                        "default=nw=1:nk=1", str(path)], text=True)
        tag = r.stdout.strip()
        if not tag.startswith("phantom-encode"):
            return Result(check, SKIP, "no encode stamp (encoded before stamps existed, or by the B-roll kit)",
                          ("E1", "E2"))
        fields = dict(kv.split("=", 1) for kv in tag.split("/")[1:] if "=" in kv)
        relit = fields.get("relit") == "1"
        if relight_requested and not relit:
            return Result(check, FAIL, f"--relight was requested but the encode was not relit ({tag})", ("E1", "E2"))
        return Result(check, PASS, tag, ("E1", "E2"), fields)
    return _guard(check, ("E1", "E2"), run)


# ---------------------------------------------------------------- audio

def _excerpt_starts(duration: float, length: float, count: int) -> list[float]:
    if duration <= length:
        return [0.0]
    return [float(t) for t in np.linspace(0.0, duration - length, count)]


def voice_level(check: str, mix: Path, voice: Path, tolerance_db: float = 0.3, max_lag: float = 0.002,
                fail_lag: float = 0.02, excerpts: int = 5, length: float = 20.0) -> Result:
    """The voice plays in ``mix`` at the level and time it has in ``voice`` (the processed voice track), on every
    channel. Fit per excerpt: the least-squares gain of the voice inside each channel, which music and SFX (not
    correlated with the voice) don't bias, and the cross-correlation lag.

    Catches amix halving the voice under BGM (-6 dB, A6), a mono voice upmixed at -3 dB per side, a limiter's
    make-up gain (+0.45 dB) and its 5 ms look-ahead delay, and any shift of the whole soundtrack. A shift over
    `fail_lag` (20 ms: the 30 ms DeepFilterNet lag of A2 would fail) FAILs; a smaller one is a WARN."""
    issues = ("A6", "A7", "A9")

    def run():
        dur = min(media.probe(mix).audio.duration, media.probe(voice).audio.duration)
        gains, lags, used = [], [], 0
        for t in _excerpt_starts(dur, length, excerpts):
            ref = media.load_audio(voice, start=t, duration=length)
            if not len(ref) or media.db(np.sqrt(np.mean(ref ** 2))) < -40:
                continue                                    # no speech here
            out = media.load_audio(mix, start=t, duration=length, mono=False)
            n = min(len(ref), len(out))
            for ch in range(out.shape[1]):
                lag, corr = media.lag_seconds(ref[:n], out[:n, ch], 48000, max_lag=0.25)
                k = int(round(lag * 48000))
                r = ref[: n - abs(k)] if k >= 0 else ref[-k:n]
                o = out[k:n, ch] if k >= 0 else out[: n + k, ch]
                m = min(len(r), len(o))
                # Median of 200 ms block gains over the speech: the limiter turning down a loud SFX or a shout for
                # a moment is legitimate and doesn't move the median; a level change of the whole voice does.
                b = 9600
                k_n = m // b
                rb, ob = r[: k_n * b].reshape(k_n, b), o[: k_n * b].reshape(k_n, b)
                rr = np.einsum("ij,ij->i", rb, rb)
                speech = rr > b * (10 ** (-35 / 10))
                if not speech.any():
                    continue
                g = np.einsum("ij,ij->i", ob, rb)[speech] / rr[speech]
                gains.append(20 * np.log10(max(float(np.median(g)), 1e-6)))
                lags.append(lag)
            used += 1
        if not used or not gains:
            return Result(check, SKIP, "no excerpt with speech", issues)
        worst_gain = max(gains, key=abs)
        worst_lag = max(lags, key=abs)
        bad, small = [], []
        if abs(worst_gain) > tolerance_db:
            bad.append(f"voice at {worst_gain:+.2f} dB")
        if abs(worst_lag) > fail_lag:
            bad.append(f"voice shifted {worst_lag * 1000:+.1f} ms")
        elif abs(worst_lag) > max_lag:
            small.append(f"voice shifted {worst_lag * 1000:+.1f} ms (a filter delay; inaudible, but not zero)")
        detail = (f"voice {min(gains):+.2f}..{max(gains):+.2f} dB, lag {min(lags) * 1000:+.1f}..{max(lags) * 1000:+.1f}"
                  f" ms over {used} excerpt(s) x {max(1, len(gains) // used)} channel(s)")
        status = FAIL if bad else WARN if small else PASS
        return Result(check, status, ("; ".join(bad + small) + " | " if bad or small else "") + detail, issues,
                      {"gain_db": worst_gain, "lag": worst_lag})
    return _guard(check, issues, run)


def processed_matches_raw(check: str, raw: Path, processed: Path, max_lag: float = 0.001) -> Result:
    """processed-audio.wav (noise reduction + loudness) is the same length as raw-audio.wav and lines up with it
    to the millisecond. DeepFilterNet run per chunk without -D delayed the output 30 ms and swallowed 30 ms at
    every chunk start (A2): sample counts can still match, so the lag is measured (start, middle, end)."""
    def run():
        nr, rr = media.audio_sample_count(raw)
        np_, rp = media.audio_sample_count(processed)
        if rr != rp:
            return Result(check, FAIL, f"sample rates differ: raw {rr}, processed {rp}", ("A2",))
        if nr != np_:
            return Result(check, FAIL, f"processed has {np_ - nr:+d} samples ({(np_ - nr) / rr * 1000:+.1f} ms) vs raw",
                          ("A2",))
        lags = []
        for t in _excerpt_starts(nr / rr, 20.0, 3):
            a = media.load_audio(raw, rate=rr, start=t, duration=20.0)
            b = media.load_audio(processed, rate=rr, start=t, duration=20.0)
            lag, corr = media.lag_seconds(a, b, rr, max_lag=0.1)
            if corr > 0.3:
                lags.append(lag)
        if not lags:
            return Result(check, WARN, f"{nr} samples each; no excerpt correlated well enough to measure the lag",
                          ("A2",))
        worst = max(lags, key=abs)
        ok = abs(worst) <= max_lag
        return Result(check, PASS if ok else FAIL,
                      f"{nr} samples each, lag {worst * 1000:+.1f} ms", ("A2",), {"lag": worst})
    return _guard(check, ("A2",), run)


def _rms_db_file(path: Path, win: float) -> np.ndarray:
    """dB RMS of consecutive `win`-second windows of a WAV/FLAC file (channels averaged), read in blocks."""
    import soundfile as sf
    rate = sf.info(str(path)).samplerate
    n = int(round(win * rate))
    out = []
    for block in sf.blocks(str(path), blocksize=n * 30000, dtype="float32", always_2d=True):
        x = block.mean(axis=1)
        m = len(x) // n
        if m:
            out.append(np.sqrt(np.mean(x[: m * n].reshape(m, n).astype(np.float64) ** 2, axis=1)))
    return media.db(np.concatenate(out) if out else np.zeros(0))


def find_holes(levels: np.ndarray, win: float, floor: float = -65.0, below_speech: float = 15.0,
               min_len: float = 0.006, max_len: float = 0.08) -> list[tuple[float, float]]:
    """(start, length) of abrupt holes in speech: a run of windows under `floor` dB, 6-80 ms long, with speech at
    most 2 windows before and after it (within `below_speech` dB of the file's speech level, its 90th percentile
    window). A natural pause or a stop consonant fades out over 10-20 ms and doesn't qualify; a dropped packet or
    a zeroed chunk edge drops out at once. (DeepFilterNet also zeroes a few ms of room noise between words; at
    room-noise level that is inaudible and below the speech edge, so it isn't counted.)"""
    finite = levels[levels > -150]
    edge = (np.percentile(finite, 90) if len(finite) else 0.0) - below_speech
    hole = levels < floor
    out, i, n = [], 0, len(levels)
    lo, hi = max(1, int(round(min_len / win))), int(round(max_len / win))
    while i < n:
        if not hole[i]:
            i += 1
            continue
        j = i
        while j < n and hole[j]:
            j += 1
        if lo <= j - i <= hi and i >= 2 and j + 2 <= n and levels[i - 2:i].max() > edge and levels[j:j + 2].max() > edge:
            out.append((round(i * win, 3), round((j - i) * win, 3)))
        i = j
    return out


def gate_switches(raw_db: np.ndarray, proc_db: np.ndarray, below_speech: float = 70.0) -> np.ndarray:
    """Indexes of the 10 ms windows where the processed track snaps to (or back from) silence (`below_speech` dB under
    its speech level, the 90th percentile window) although the raw track has sound there (the raw level is taken over +-40 ms: DeepFilterNet's frames are offset)."""
    n = min(len(raw_db), len(proc_db))
    padded = np.pad(raw_db[:n], 4, mode="edge")
    alive = np.lib.stride_tricks.sliding_window_view(padded, 9).min(axis=1) > -100   # not silent in the recording
    speech = np.percentile(proc_db[:n], 90) if n else 0.0
    off = (proc_db[:n] < speech - below_speech) & alive
    return np.flatnonzero(np.diff(off.astype(np.int8))) + 1


def audio_gating(check: str, raw: Path, processed: Path, warn: float = 10.0, fail: float = 60.0) -> Result:
    """The background doesn't snap on and off. DeepFilterNet zeroes every 10 ms frame under -70 dBFS, so a quiet
    recording fed to it at its own level came out crackling (A2b): 150-250 switches a minute, against ~1 now."""
    def run():
        r, p = _rms_db_file(raw, 0.01), _rms_db_file(processed, 0.01)
        at = gate_switches(r, p) * 0.01
        rate = len(at) / max(len(p) * 0.01 / 60, 1e-9)
        status = FAIL if rate >= fail else WARN if rate >= warn else PASS
        tail = "" if status == PASS else " (sounds like a glitching mic): run the audio step again"
        return Result(check, status, f"background switches on/off {rate:.0f}x a minute{tail}", ("A2b",),
                      {"per_minute": round(rate, 1)})
    return _guard(check, ("A2b",), run)


def audio_dropouts(check: str, raw: Path, processed: Path, win: float = 0.002, fail_len: float = 0.024) -> list[Result]:
    """Holes of silence punched into speech, over the whole processed track (chunk lengths are 20-60 s now, so no
    fixed grid) and the raw track it was made from. Three results:

    * `.processing`: a hole of `fail_len` (24 ms) or more where the raw audio has speech: FAIL. DeepFilterNet run
      per chunk without -D silenced 30 ms at every chunk start (A2). (Longer silences in a pause, around a click
      or a breath, are noise reduction doing its job and are ignored.)
    * `.word_ends`: holes where the raw audio fades out under the hole: DeepFilterNet itself mutes or chops the
      tail of a word as the raw audio drops towards the room noise. A few per video are normal; dozens came
      with the crackle of A2b. A WARN with the times, to listen to.
    * `.recording`: holes the raw recording already has (a dropped audio packet in OBS; DeepFilterNet smears it
      up to 30 ms earlier): a WARN with their times in the cut."""
    def run():
        r = _rms_db_file(raw, win)
        p = _rms_db_file(processed, win)
        raw_holes = find_holes(r, win)
        proc_holes = find_holes(p, win)
        made = [(t, d) for t, d in proc_holes if not any(-0.06 <= rt - t <= 0.06 for rt, _ in raw_holes)]
        # What the raw audio does under each hole: speech (the processing cut a word) or a pause (DeepFilterNet
        # gating room noise around a click or breath, which is its job).
        finite = r[r > -150]
        raw_speech = (np.percentile(finite, 90) if len(finite) else 0.0) - 15
        span = lambda t, d: r[int(t / win):int((t + d) / win) + 1]  # noqa: E731
        # FAIL only where the raw audio speaks through most of the hole (A2's chunk-start holes were mid-word);
        # where it fades out inside the hole, it's a word end DeepFilterNet cut short: a WARN.
        long_ = [(t, d) for t, d in made if d >= fail_len and float(np.median(span(t, d))) > raw_speech]
        short = [(t, d) for t, d in made if (t, d) not in long_ and float(span(t, d).max()) > raw_speech - 10]
        fmt = lambda hs: ", ".join(f"{t:.2f}s ({d * 1000:.0f} ms)" for t, d in hs[:8])  # noqa: E731
        out = []
        if long_:
            out.append(Result(f"{check}.processing", FAIL, f"{len(long_)} hole(s) in speech made by the audio "
                              f"processing at {fmt(long_)} (final.mp4 time)", ("A2",), {"holes": long_}))
        else:
            out.append(Result(f"{check}.processing", PASS, f"no holes of {fail_len * 1000:.0f}+ ms made by the "
                              f"processing in {len(p) * win:.0f}s", ("A2",)))
        if short:
            out.append(Result(f"{check}.word_ends", WARN, f"{len(short)} word end(s) muted by DeepFilterNet at "
                              f"{fmt(short)} (final.mp4 time, to listen to)", ("A2",), {"holes": short}))
        if raw_holes:
            out.append(Result(f"{check}.recording", WARN, f"{len(raw_holes)} dropout(s) already in the recording "
                              f"(cut time {fmt(raw_holes)}): a click; check the mic/OBS", ("A2",), {"holes": raw_holes}))
        return out
    try:
        return run()
    except Exception as e:  # noqa: BLE001
        return [Result(f"{check}.processing", FAIL, str(e), ("A2",), error=True)]


# ---------------------------------------------------------------- transcript

def false_starts(check: str, srt: Path, n: int = 6, window: float = 8.0) -> Result:
    """The same run of n words said twice within `window` seconds in trimmed.srt: usually a false start that a cut
    missed ("Now, the main technique..." twice, D). WARN: a speaker can repeat themself on purpose."""
    from shared.srt import parse_srt

    def run():
        words: list[tuple[float, str]] = []
        for start, end, text in parse_srt(srt):
            toks = [re.sub(r"[^\w']", "", w.lower()) for w in text.split()]
            toks = [t for t in toks if t]
            for i, t in enumerate(toks):
                words.append((start + (end - start) * i / max(len(toks), 1), t))
        seen: dict[tuple, float] = {}
        hits = []
        last_hit = -1e9
        for i in range(len(words) - n + 1):
            gram = tuple(w for _, w in words[i:i + n])
            t = words[i][0]
            prev = seen.get(gram)
            if prev is not None and 0 < t - prev <= window and t - last_hit > window:
                hits.append(f"{prev:.1f}s/{t:.1f}s \"{' '.join(gram)}\"")
                last_hit = t
            seen[gram] = t
        if hits:
            return Result(check, WARN, f"{len(hits)} repeat(s): {'; '.join(hits[:5])}", ("D",), {"hits": hits})
        return Result(check, PASS, f"no {n}-word repeat within {window:.0f}s", ("D",))
    return _guard(check, ("D",), run)


# ---------------------------------------------------------------- Shorts

def parse_ass_events(path: Path) -> list[tuple[float, float, str]]:
    """(start, end, text) of every Dialogue line of an ASS file."""
    def ts(s: str) -> float:
        h, m, sec = s.split(":")
        return int(h) * 3600 + int(m) * 60 + float(sec)
    out = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("Dialogue:"):
            parts = line[len("Dialogue:"):].split(",", 9)
            out.append((ts(parts[1].strip()), ts(parts[2].strip()), parts[9] if len(parts) > 9 else ""))
    return out


def captions_cross_cuts(check: str, ass: Path, cuts: list[float], fps: int = 30) -> Result:
    """No caption is on screen across a cut: the last line of one take hung 0.2 s over the next take (B7)."""
    def run():
        half = 0.5 / fps + 0.002
        bad = []
        for a, b, text in parse_ass_events(ass):
            for c in cuts:
                if a < c - half and b > c + half:
                    bad.append(f"{c:.2f}s ({a:.2f}-{b:.2f})")
        if bad:
            return Result(check, FAIL, f"caption over the cut at {', '.join(sorted(set(bad))[:6])}", ("B7",))
        return Result(check, PASS, f"{len(cuts)} cut(s) clear", ("B7",))
    return _guard(check, ("B7",), run)


def broll_in_hook(check: str, layout: list[dict], hook_end: float | None) -> Result:
    """The hook shows the face: no full-screen B-roll beat starts before the hook ends (B13)."""
    if hook_end is None:
        return Result(check, SKIP, "meta.json has no hook_end (rendered before it was recorded)", ("B13",))
    bad = [p for p in layout if p.get("layout") == "broll" and "at" in p and p["at"][0] < hook_end - 0.05]
    if bad:
        return Result(check, FAIL, f"full-screen B-roll at {bad[0]['at'][0]:.2f}s inside the hook (0-{hook_end:.2f}s)",
                      ("B13",))
    return Result(check, PASS, f"face through the hook (0-{hook_end:.2f}s)", ("B13",))


class SpeechLevels:
    """10 ms RMS of a source video's voice, and its silence level (as shorts/make.py's Loudness defines it:
    a little above the room's noise floor and well under speech)."""
    STEP = 0.01

    def __init__(self, path: Path):
        x = media.load_audio(path, rate=16000)
        self.rms = media.rms_windows(x, 16000, self.STEP)
        self.quiet = max(2 * np.percentile(self.rms, 5), 0.05 * np.percentile(self.rms, 90))

    def loud(self, a: float, z: float) -> np.ndarray:
        i, j = max(int(round(a / self.STEP)), 0), min(int(round(z / self.STEP)), len(self.rms))
        return self.rms[i:j] > self.quiet


def cut_edges(check: str, segments: list[list[float]], levels: SpeechLevels, max_dead: float = 0.3,
              warn_dead: float = 0.2) -> list[Result]:
    """Two results for a Short's cut list, measured on the source voice:

    * dead air: silence between a segment's edge and its first/last sound. A segment once started 0.58 s before
      its speech (a look-away and dead frame, B3); FAIL over `max_dead`.
    * cut on speech: sound within 20 ms of a cut, i.e. a word clipped. Cuts were once placed 90 ms into the next
      word (B2). A WARN: a few cuts in run-together sentences have no pause to land in."""
    dead, on_speech = [], []
    worst = 0.0
    for a, z in segments:
        head = levels.loud(a, min(z, a + 1.5))
        tail = levels.loud(max(a, z - 1.5), z)
        lead = (np.argmax(head) if head.any() else len(head)) * levels.STEP
        trail = (np.argmax(tail[::-1]) if tail.any() else len(tail)) * levels.STEP
        for gap, at in ((lead, a), (trail, z)):
            worst = max(worst, gap)
            if gap > warn_dead:
                dead.append((gap, at))
        for t in (a, z):
            if levels.loud(t - 0.02, t + 0.02).any() and t not in on_speech:
                on_speech.append(t)
    fails = [f"{g:.2f}s at {t:.2f}" for g, t in dead if g > max_dead]
    warns = [f"{g:.2f}s at {t:.2f}" for g, t in dead if g <= max_dead]
    if fails:
        r1 = Result(f"{check}.dead_air", FAIL, f"dead air {', '.join(fails[:5])}", ("B3",))
    elif warns:
        r1 = Result(f"{check}.dead_air", WARN, f"dead air {', '.join(warns[:5])}", ("B3",))
    else:
        r1 = Result(f"{check}.dead_air", PASS, f"max {worst:.2f}s of silence at a cut", ("B3",))
    if on_speech:
        r2 = Result(f"{check}.cut_on_speech", WARN,
                    f"{len(on_speech)} cut(s) on speech (source {', '.join(f'{t:.2f}s' for t in on_speech[:6])})",
                    ("B2",))
    else:
        r2 = Result(f"{check}.cut_on_speech", PASS, f"{2 * len(segments)} cut edge(s) in silence", ("B2",))
    return [r1, r2]


def black_frames(check: str, path: Path, fps: int = 30, dark: float = 20.0, max_run: int = 3,
                 load=None) -> Result:
    """No frame drops to black for a moment: 1-3 near-black frames with picture on both sides. A frame between two
    clips once showed the empty page (C1; a 1-frame black glitch in a Short, B6). Longer dark stretches are left
    alone: the dark theme's canvas is video black, and a beat may open on it.

    ``load`` returns the video's media.ShortFrames when the caller shares one decode between checks."""
    def run():
        frames = load().black if load else media.gray_frames(path, 36, 64)
        means = frames.reshape(len(frames), -1).mean(axis=1)
        is_dark = means < dark
        hits, k, n = [], 0, len(means)
        while k < n:
            if not is_dark[k]:
                k += 1
                continue
            j = k
            while j < n and is_dark[j]:
                j += 1
            if j - k <= max_run and k > 0 and j < n and min(means[k - 1], means[j]) > means[k:j].max() + 15:
                hits.append((k, j - k))
            k = j
        if hits:
            return Result(check, FAIL, f"{len(hits)} black flash(es) at "
                          f"{', '.join(f'{k / fps:.2f}s ({m} frame{'s' if m > 1 else ''})' for k, m in hits[:8])}",
                          ("C1", "B6"))
        return Result(check, PASS, f"{n} frames, no black flash", ("C1", "B6"))
    return _guard(check, ("C1", "B6"), run)


_LOCAL = threading.local()   # an OpenCV classifier can't be shared by threads checking different Shorts


def _faces(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    import cv2
    if not hasattr(_LOCAL, "cascade"):
        _LOCAL.cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    h = gray.shape[0]
    return [tuple(map(int, f)) for f in
            _LOCAL.cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=6, minSize=(h // 10, h // 10))]


def face_and_captions(check: str, video: Path, ass: Path | None, pieces: list[tuple[float, float, str]],
                      fonts_dir: Path | None = None, step: float = media.FACE_STEP, mouth_limit: float = 0.03,
                      load=None) -> list[Result]:
    """Two results from frames sampled every `step` s in the face and stacked pieces of a 9:16 Short:

    * captions over the mouth: the captions are rendered alone (on grey) and compared with the mouth area of the
      face detected in the same frame (B10, captions "cover my ENTIRE face");
    * face off-centre: the face's centre is within 15% of the frame width from the middle; a fixed crop once
      drifted off the face (B9). WARN: a crop clamped at the frame edge is legitimately off-centre.
    """
    W, H = 360, 640
    issues_c, issues_f = ("B10",), ("B9",)

    def run():
        dur = media.probe(video).duration
        frames = load().face if load and step == media.FACE_STEP else media.gray_frames(video, W, H, vf_before=f"fps=1/{step}")
        cap = cap_error = None
        if ass is not None and Path(ass).is_file():
            fd = f":fontsdir='{fonts_dir}'" if fonts_dir else ""
            r = media._run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                            f"color=c=0x808080:s=1080x1920:r={1 / step:g}:d={dur:.3f}",
                            "-vf", f"subtitles={Path(ass).name}{fd},scale={W}:{H}:flags=area,format=gray",
                            "-f", "rawvideo", "-"], cwd=Path(ass).parent)   # by name: no path to escape
            if r.returncode == 0:
                n = len(r.stdout) // (W * H)
                cap = np.abs(np.frombuffer(r.stdout[: n * W * H], np.uint8).reshape(n, H, W).astype(np.int16) - 128) > 12
            else:
                cap_error = r.stderr.decode(errors="replace").strip()[-300:] or f"exit code {r.returncode}"
        covered, offc, sampled, seen, fracs = [], [], 0, 0, []
        for k, f in enumerate(frames):
            t = k * step
            kind = next((kd for a, z, kd in pieces if a + 0.1 <= t < z - 0.1), None)
            if kind not in ("face", "stacked"):
                continue
            sampled += 1
            region = f[H // 2:] if kind == "stacked" else f
            y_off = H // 2 if kind == "stacked" else 0
            faces = _faces(region)
            if not faces:
                continue
            seen += 1
            x, y, w, h = max(faces, key=lambda b: b[2] * b[3])
            y += y_off
            cx = (x + w / 2) / W
            if abs(cx - 0.5) > 0.15:
                offc.append(f"{t:.1f}s (x {cx:.2f})")
            if cap is not None and k < len(cap):
                m0, m1 = int(y + 0.62 * h), min(H, int(y + 1.08 * h))
                mouth = cap[k, m0:m1, int(x + 0.2 * w):int(x + 0.8 * w)]
                frac = float(mouth.mean()) if mouth.size else 0.0
                fracs.append(frac)
                if frac > mouth_limit:
                    covered.append(f"{t:.1f}s ({frac:.0%})")
        out = []
        if cap_error:
            out.append(Result(f"{check}.captions_mouth", FAIL, f"ffmpeg couldn't draw the captions: {cap_error}",
                              issues_c, error=True))
        elif cap is None:
            out.append(Result(f"{check}.captions_mouth", SKIP, "no captions.ass beside short.mp4", issues_c))
        elif covered:
            out.append(Result(f"{check}.captions_mouth", FAIL, f"captions over the mouth at {', '.join(covered[:6])}",
                              issues_c))
        else:
            out.append(Result(f"{check}.captions_mouth", PASS, f"{seen} face frame(s) clear", issues_c,
                              {"max": max(fracs, default=0.0)}))
        if not seen:
            out.append(Result(f"{check}.face_centre", WARN if sampled else SKIP,
                              f"no face found in {sampled} sampled frame(s)", issues_f))
        elif offc:
            out.append(Result(f"{check}.face_centre", WARN, f"face off-centre at {', '.join(offc[:6])}", issues_f))
        else:
            out.append(Result(f"{check}.face_centre", PASS, f"face centred in {seen} frame(s)", issues_f))
        return out

    try:
        return run()
    except Exception as e:  # noqa: BLE001
        return [Result(f"{check}.captions_mouth", FAIL, str(e), issues_c, error=True)]
