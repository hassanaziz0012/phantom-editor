"""Which checks run on which files of a project, and the cache that makes a re-run free.

    final     final.mp4 (the delivered long video: the pipeline's encode, or the B-roll film that replaced it)
    audio     raw-audio.wav -> processed-audio.wav (noise reduction + loudness)
    transcript trimmed.srt
    shorts    every rendered shorts/<id>-*/short.mp4

A check's result is cached in <project>/.qc-cache.json under the fingerprints (size, mtime) of the files it
read, so `phantom publish yt` after `phantom qc` doesn't measure the same file twice.
"""

from __future__ import annotations

import functools
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

from qc import checks as C
from qc.checks import FAIL, PASS, SKIP, WARN, Result

FPS = 30
CACHE_FILE = ".qc-cache.json"


def _code_version() -> str:
    """Hash of the QC code: a changed check never reuses a result an older version of it cached."""
    import hashlib
    h = hashlib.sha1()
    here = Path(__file__).resolve().parent
    for f in sorted(here.glob("*.py")) + [here.parent / "shorts" / "qc.py"]:
        h.update(f.read_bytes())
    return h.hexdigest()[:12]


CACHE_VERSION = _code_version()


def _fp(path: Path) -> list | None:
    try:
        st = Path(path).stat()
        return [str(path), st.st_size, st.st_mtime_ns]
    except OSError:
        return None


# Independent checks run side by side: most of their time is ffmpeg/ffprobe children and numpy, which release the
# GIL. One core is left free (full-core jobs starve the desktop, see broll_kit/heavy.sh).
WORKERS = max(1, min(3, len(os.sched_getaffinity(0))))


def _parallel(jobs: list) -> list[Result]:
    """Run functions that each return a list of Results; their results in the order the jobs are listed."""
    with ThreadPoolExecutor(WORKERS) as pool:
        return [r for results in pool.map(lambda job: job(), jobs) for r in results]


class Cache:
    def __init__(self, project: Path, enabled: bool = True, fresh: bool = False):
        """``fresh`` measures everything again, replacing what was saved."""
        self.path = project / CACHE_FILE
        self.enabled = enabled
        self.fresh = fresh
        self.data: dict = {}
        if enabled:
            try:
                d = json.loads(self.path.read_text())
                if d.get("version") == CACHE_VERSION:
                    self.data = d.get("results", {})
            except (OSError, ValueError):
                pass
        self.dirty = False

    def run(self, key: str, files: list[Path], fn) -> list[Result]:
        """Results of fn() (a Result or list of them), cached under key + the files' fingerprints."""
        fps = [_fp(f) for f in files]
        hit = self.data.get(key) if self.enabled and not self.fresh else None
        if hit and hit["files"] == fps:
            return [Result(r["check"], r["status"], r["detail"], tuple(r["issues"]), r.get("data", {}))
                    for r in hit["results"]]
        out = fn()
        results = out if isinstance(out, list) else [out]
        # A result caused by an error is not cached: the next run should look again.
        if any(r.error for r in results):
            self.dirty |= self.data.pop(key, None) is not None
        elif None not in fps:
            self.data[key] = {"files": fps, "results": [asdict(r) for r in results]}
            self.dirty = True
        return results

    def save(self) -> None:
        if self.enabled and self.dirty:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"version": CACHE_VERSION, "results": self.data}, indent=1))
            tmp.replace(self.path)


# ---------------------------------------------------------------- long video

def _relight_requested(project: Path) -> bool | None:
    """--relight as the pipeline's state recorded it for the encode step (None when unknown)."""
    try:
        state = json.loads((project / ".pipeline-state.json").read_text())
        rec = state.get("steps", {}).get("encode") or {}
        return rec.get("inputs", {}).get("relight")
    except (OSError, ValueError, AttributeError):
        return None


def final_checks(project: Path, video: Path | None = None, full: bool = False, cache: Cache | None = None) -> list[Result]:
    """The delivered long video: integrity, A/V length, keyframes, frame rate, voice level and timing, true peak."""
    cache = cache or Cache(project, enabled=False)
    video = Path(video) if video else project / "final.mp4"
    if not video.is_file():
        return [Result("final", SKIP, f"no {video.name}")]
    processed = project / "processed-audio.wav"
    face = project / "final-face.mp4"
    raw = project / "raw.mp4"
    out: list[Result] = []
    out += cache.run("final.readable", [video], lambda: C.readable("final.readable", video))
    if out[-1].failed:
        return out
    run = functools.partial
    jobs = [run(cache.run, "final.stream_integrity", [video], lambda: C.stream_integrity("final.stream_integrity", video))]
    if full:
        jobs.append(run(cache.run, "final.decode", [video], lambda: C.full_decode("final.decode", video)))
    jobs += [
        run(cache.run, "final.av_duration", [video], lambda: C.av_duration("final.av_duration", video)),
        run(cache.run, "final.keyframes", [video], lambda: C.keyframes("final.keyframes", video)),
        run(cache.run, "final.fps", [video, raw],
            lambda: C.frame_rate("final.fps", video, FPS, raw if raw.is_file() else None)),
        run(cache.run, "final.true_peak", [video], lambda: C.true_peak("final.true_peak", video)),
    ]
    if processed.is_file():
        jobs += [
            run(cache.run, "final.voice", [video, processed], lambda: C.voice_level("final.voice", video, processed)),
            run(cache.run, "final.length", [video, processed],
                lambda: C._guard("final.length", ("A3", "A10"), _length_vs, video, processed)),
        ]
    if face.is_file() and face.resolve() != video.resolve():
        # final.mp4 is the B-roll film: it must run exactly as long as the face cut it was built on (C3).
        jobs.append(run(cache.run, "final.film_length", [video, face],
                        lambda: C._guard("final.film_length", ("C3",), _film_length, video, face)))
    # The uncompressed audio final.mp4 was encoded from: the B-roll film's mix, or the voice of a face cut without music
    # (with music there is no such file, and the check says so).
    mix = project / "broll" / "renders" / "broll.mix.flac"
    source = mix if face.is_file() else processed
    if source.is_file():
        jobs.append(run(cache.run, "final.encoded_sound", [video, source],
                        lambda: C.encoded_sound("final.encoded_sound", video, source)))
    jobs.append(run(cache.run, "final.encode_stamp", [video],
                    lambda: C.encode_stamp("final.encode_stamp", video, _relight_requested(project))))
    out += _parallel(jobs)
    qc_txt = project / "broll" / "research" / "qc.txt"
    if qc_txt.is_file() and face.is_file():
        out.append(_broll_qc(qc_txt, video))
    return out


def _length_vs(video: Path, processed: Path) -> Result:
    """final.mp4 lasts as long as the voice track it was cut with (a truncated encode is shorter, A3/A10)."""
    from qc import media
    v = media.probe(video).duration
    a = media.probe(processed).duration
    # The B-roll film ends up to 2 frames early on purpose (its build drops a last frame, and the AAC voice
    # track rounds down), so up to 3 frames short is fine; longer, or shorter than that, is not.
    ok = -3.5 / FPS <= v - a <= 1.5 / FPS
    return Result("final.length", PASS if ok else FAIL, f"{v:.3f}s vs voice track {a:.3f}s", ("A3", "A10"))


def _film_length(video: Path, face: Path) -> Result:
    from qc import media
    v, f = media.probe(video).video, media.probe(face).video
    dv, df = v.duration, f.duration
    ok = -3.5 / FPS <= dv - df <= 1.5 / FPS   # up to 3 frames trimmed off the end by the build (see above)
    return Result("final.film_length", PASS if ok else FAIL, f"film {dv:.3f}s vs face cut {df:.3f}s", ("C3",))


def _broll_qc(qc_txt: Path, video: Path) -> Result:
    """The B-roll kit's own QC (black frames, frozen face, face a frame off at cuts: C1, C2, C4; every HARD
    layout.py finding, e.g. rings cutting through text or text on text: D1, D2) on this film."""
    lines = qc_txt.read_text().splitlines()
    fails = [l[5:] for l in lines if l.startswith("FAIL ")]
    stale = qc_txt.stat().st_mtime < video.stat().st_mtime - 600
    issues = ("C1", "C2", "C4", "D1", "D2")
    if fails:
        return Result("final.broll_qc", FAIL, f"B-roll QC failed: {'; '.join(fails)[:300]}", issues)
    if stale:
        return Result("final.broll_qc", WARN, "B-roll QC (broll/research/qc.txt) is older than final.mp4", issues)
    return Result("final.broll_qc", PASS, lines[0][:120] if lines else "PASS", issues)


def audio_checks(project: Path, cache: Cache | None = None) -> list[Result]:
    cache = cache or Cache(project, enabled=False)
    raw, processed = project / "raw-audio.wav", project / "processed-audio.wav"
    if not (raw.is_file() and processed.is_file()):
        return [Result("audio", SKIP, "no raw-audio.wav / processed-audio.wav")]
    return _parallel([
        functools.partial(cache.run, "audio.alignment", [raw, processed],
                          lambda: C.processed_matches_raw("audio.alignment", raw, processed)),
        functools.partial(cache.run, "audio.gating", [raw, processed],
                          lambda: C.audio_gating("audio.gating", raw, processed)),
        functools.partial(cache.run, "audio.dropouts", [raw, processed],
                          lambda: C.audio_dropouts("audio.dropouts", raw, processed)),
    ])


def transcript_checks(project: Path, cache: Cache | None = None) -> list[Result]:
    cache = cache or Cache(project, enabled=False)
    srt = project / "trimmed.srt"
    if not srt.is_file():
        return [Result("transcript", SKIP, "no trimmed.srt")]
    return cache.run("transcript.false_starts", [srt], lambda: C.false_starts("transcript.false_starts", srt))


# ---------------------------------------------------------------- Shorts

def short_dirs(project: Path, only: set[str] | None = None) -> list[Path]:
    root = project / "shorts"
    if not root.is_dir():
        return []
    dirs = sorted(d for d in root.iterdir() if d.is_dir() and (d / "meta.json").is_file())
    if only:
        dirs = [d for d in dirs if d.name.split("-", 1)[0] in only]
    return dirs


_LEVELS: dict[str, C.SpeechLevels] = {}
_LEVELS_LOCK = threading.Lock()


def _levels(source: Path) -> C.SpeechLevels:
    key = repr(_fp(source))
    with _LEVELS_LOCK:   # Shorts of one project share a source: measured once, the others wait for it
        if key not in _LEVELS:
            _LEVELS[key] = C.SpeechLevels(source)
        return _LEVELS[key]


def _decoded_once(video: Path):
    """A function returning the Short's media.ShortFrames, decoded on its first call only."""
    from qc import media
    return functools.lru_cache(maxsize=1)(lambda: media.short_frames(video))


def short_checks(clip_dir: Path, project: Path, cache: Cache | None = None) -> list[Result]:
    """One rendered Short: stale render, integrity, A/V length, frame count, flashes, black frames, cut edges,
    captions vs cuts and vs the mouth, the hook's face, the face crop."""
    from shorts import qc as shorts_qc
    cache = cache or Cache(project, enabled=False)
    cid = clip_dir.name.split("-", 1)[0]
    video, meta_path = clip_dir / "short.mp4", clip_dir / "meta.json"
    ass = clip_dir / shorts_qc.CAPTIONS_FILE
    p = f"short.{cid}"
    if not video.is_file():
        return [Result(p, SKIP, "not rendered")]
    try:
        meta = json.loads(meta_path.read_text())
    except (OSError, ValueError) as e:
        return [Result(f"{p}.meta", FAIL, f"meta.json unreadable: {e}", ("B12",))]
    out: list[Result] = [_stale(p, video, meta, shorts_qc.RENDER_EPOCH)]
    out += cache.run(f"{p}.readable", [video], lambda: C.readable(f"{p}.readable", video))
    if out[-1].failed:
        return out
    out += cache.run(f"{p}.stream_integrity", [video], lambda: C.stream_integrity(f"{p}.stream_integrity", video))
    out += cache.run(f"{p}.av_duration", [video], lambda: C.av_duration(f"{p}.av_duration", video, issues=("B1",)))
    segments = meta.get("segments") or []
    if segments:
        expected = round(sum(z - a for a, z in segments) * FPS)
        out += cache.run(f"{p}.frames", [video, meta_path], lambda: C.frame_count(f"{p}.frames", video, expected))
    out += cache.run(f"{p}.true_peak", [video], lambda: C.true_peak(f"{p}.true_peak", video))
    pieces = shorts_qc.layout_times(meta) if meta.get("layout") else []
    frames = _decoded_once(video)
    if pieces:
        out += cache.run(f"{p}.flashes", [video, meta_path], lambda: _flashes(p, video, pieces, frames))
    out += cache.run(f"{p}.black", [video], lambda: C.black_frames(f"{p}.black", video, load=frames))
    source = project / "final-face.mp4"
    source = source if source.is_file() else project / "final.mp4"
    if segments and source.is_file():
        out += cache.run(f"{p}.cuts", [meta_path, source],
                         lambda: C._guard(f"{p}.cuts", ("B2", "B3"), lambda: C.cut_edges(p, segments, _levels(source))))
    if segments and ass.is_file():
        cuts = []
        t = 0.0
        for a, z in segments[:-1]:
            t += z - a
            cuts.append(int(t * FPS + 1e-6) / FPS)
        out += cache.run(f"{p}.captions_cuts", [ass, meta_path],
                         lambda: C.captions_cross_cuts(f"{p}.captions_cuts", ass, cuts))
    elif segments:
        out.append(Result(f"{p}.captions_cuts", SKIP, "no captions.ass (rendered before it was kept)", ("B7",)))
    if meta.get("layout"):
        out.append(C.broll_in_hook(f"{p}.hook", meta["layout"], meta.get("hook_end")))
    if pieces:
        from shorts.captions import FONTS_DIR
        out += cache.run(f"{p}.face", [video, ass, meta_path],
                         lambda: C.face_and_captions(p, video, ass if ass.is_file() else None, pieces, FONTS_DIR,
                                                     load=frames))
    words = clip_dir / "broll" / "research" / "words.txt"
    if words.is_file() and meta.get("transcript"):
        out.append(_broll_words(p, words, meta["transcript"]))
    return out


def _stale(p: str, video: Path, meta: dict, epoch: int) -> Result:
    """A Short rendered before the latest render fix, or a short.mp4 swapped after its render (B12)."""
    render = meta.get("render")
    if not render:
        return Result(f"{p}.stale", FAIL, "no render stamp in meta.json: rendered before 2026-12-10's fixes "
                                          "(re-render with phantom shorts make)", ("B12",))
    if render.get("epoch", 0) < epoch:
        return Result(f"{p}.stale", FAIL, f"rendered at epoch {render.get('epoch')}; render fixes since then make it "
                                          f"epoch {epoch} (see shorts/qc.py RENDER_EPOCH): re-render", ("B12",))
    st = video.stat()
    if (st.st_size, st.st_mtime_ns) != (render.get("size"), render.get("mtime_ns")):
        return Result(f"{p}.stale", FAIL, "short.mp4 changed after phantom shorts make wrote meta.json", ("B12",))
    return Result(f"{p}.stale", PASS, f"epoch {render['epoch']}, rendered {render.get('at')}", ("B12",))


def _flashes(p: str, video: Path, pieces, frames) -> Result:
    from shorts import qc as shorts_qc
    try:
        flashes = shorts_qc.find_flashes(video, pieces, frames().flash)
    except Exception as e:  # noqa: BLE001
        return Result(f"{p}.flashes", FAIL, str(e), ("B5", "B6"), error=True)
    if flashes:
        return Result(f"{p}.flashes", FAIL, f"face flash at {shorts_qc.describe(flashes)}", ("B5", "B6"))
    return Result(f"{p}.flashes", PASS, "no face shot under 5 frames", ("B5", "B6"))


def _broll_words(p: str, words_txt: Path, transcript: str) -> Result:
    """The Short's B-roll was built on exactly the Short's words (a dropped edge word broke an anchor, B4)."""
    import re
    norm = lambda s: [re.sub(r"[^\w']", "", w.lower()) for w in s.split() if re.sub(r"[^\w']", "", w)]  # noqa: E731
    got = norm(" ".join(l.split(None, 2)[2] for l in words_txt.read_text().splitlines() if len(l.split(None, 2)) == 3))
    want = norm(transcript)
    if got != want:
        import difflib
        diff = [d for d in difflib.ndiff(want, got) if d[:1] in "+-"][:6]
        return Result(f"{p}.broll_words", FAIL, f"B-roll words differ from the Short's: {' '.join(diff)}", ("B4",))
    return Result(f"{p}.broll_words", PASS, f"{len(got)} words match", ("B4",))


# ---------------------------------------------------------------- whole project

def run_project(project: Path, parts: set[str], full: bool = False, only: set[str] | None = None,
                use_cache: bool = True, video: Path | None = None) -> dict[str, list[Result]]:
    """{"final": [...], "audio": [...], "transcript": [...], "short <id>": [...]} for the requested parts."""
    cache = Cache(project, fresh=not use_cache)
    out: dict[str, list[Result]] = {}
    try:
        if "final" in parts:
            out["final"] = final_checks(project, video, full, cache)
        if "audio" in parts:
            out["audio"] = audio_checks(project, cache)
        if "transcript" in parts:
            out["transcript"] = transcript_checks(project, cache)
        if "shorts" in parts:
            dirs = short_dirs(project, only)
            with ThreadPoolExecutor(WORKERS) as pool:
                for d, results in zip(dirs, pool.map(lambda d: short_checks(d, project, cache), dirs)):
                    out[f"short {d.name.split('-', 1)[0]}"] = results
    finally:
        cache.save()
    return out


def failures(results: dict[str, list[Result]]) -> list[Result]:
    return [r for rs in results.values() for r in rs if r.status == FAIL]


ICON = {PASS: "✅", WARN: "⚠️ ", FAIL: "❌", SKIP: "·"}


def report(results: dict[str, list[Result]], verbose: bool = False) -> str:
    lines = []
    for group, rs in results.items():
        bad = [r for r in rs if r.status in (FAIL, WARN)]
        head = "❌" if any(r.failed for r in rs) else ("⚠️ " if bad else "✅")
        lines.append(f"{head} {group}")
        for r in rs:
            if verbose or r.status in (FAIL, WARN):
                ids = f" [{', '.join(r.issues)}]" if r.issues else ""
                lines.append(f"   {ICON[r.status]} {r.check}: {r.detail}{ids}")
    return "\n".join(lines)
