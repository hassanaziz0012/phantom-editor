# Render QC

Deterministic checks on rendered files, so a broken render is caught by a command, not by watching the video.
Every check exists because the failure it measures really happened; the ids (A1, B7, ...) point to
[render-issues.md](render-issues.md), which has the root cause of each one.

```bash
phantom qc check "<project>"            # everything: final, audio, transcript, shorts
phantom qc check "<project>" --shorts --only b44_52h51
phantom qc check "<project>" --final --full   # adds a whole-file decode of final.mp4 (minutes)
```

Each check reports PASS, WARN (worth a look, never blocks), FAIL (blocks publishing) or SKIP (the render is
older than the file the check needs). Results are cached per file (size + mtime) in `<project>/.qc-cache.json`,
so a re-run on unchanged files is instant. A result caused by an error (ffmpeg killed, a file that can't be read) isn't
cached, and `--no-cache` measures again and replaces what was saved. A project folder that doesn't exist, or an
`--only` ID with no such Short, is an error.

## Where it runs

| When | What | On a FAIL |
|---|---|---|
| `phantom projects process` (Audio step) | `audio.gating` on the new processed-audio.wav (or the existing one, when the step is skipped) | the run stops: no encode, no metadata |
| `phantom projects process` (Verify step) | final + audio | warning in the run and in summary.md; intermediates are kept |
| `phantom publish yt` | final + audio of the file being uploaded | refuses to upload; `--skip-qc` overrides |
| `phantom shorts status --approve` | each Short being approved | that Short isn't approved; `--skip-qc` overrides |
| `phantom shorts post yt` (and `--dry-run`) | each queued Short | nothing is uploaded; `--skip-qc` overrides |
| B-roll `render.sh` (stage `qc`) | the kit's own `qc.py`: black frames, frozen face, face a frame off at cuts, sound damaged by the encoder | the film isn't delivered (`QC_FORCE=1`) |
| `uv run pytest tests/` | the cut / encode / mix code paths on generated media | a code change broke one of the properties below |

## The checks

### final.mp4 (the delivered long video)

| Check | Measures | Fails when | Guards |
|---|---|---|---|
| `readable` | ffprobe parses it, video and audio streams | unreadable / no moov | A10 |
| `stream_integrity` | `ffmpeg -c copy` over every packet (disk speed, no decode) | any error line (e.g. `Invalid NAL unit size (0 > N)` from zero-filled data) | A3 |
| `decode` (`--full`) | decodes every frame | any decode error | A3 |
| `av_duration` | video vs audio stream duration | differ by more than a frame | A3, B1, C3 |
| `length` / `film_length` | final.mp4 vs processed-audio.wav (and the B-roll film vs final-face.mp4) | longer by > 1.5 frames or shorter by > 3.5 (the B-roll build trims up to 2 frames on purpose) | A3, A10, C3 |
| `keyframes` | largest gap between keyframes (packet flags, no decode) | > 1.05 s | A4 |
| `fps` | frame rate | not 30; WARN when the recording was another rate | A11 |
| `true_peak` | EBU R128 true peak | > -1.0 dBTP | A8 |
| `encoded_sound` | every AAC frame against the uncompressed audio it was encoded from (`broll/renders/broll.mix.flac`, or processed-audio.wav for a face cut without music) | any damaged frame (a pop); SKIP when there is no matching source | A12 |
| `voice` | the voice from processed-audio.wav inside each channel of final.mp4: median gain over 200 ms blocks of speech, and the cross-correlation lag, in 5 excerpts | gain off by > 0.3 dB, or shifted > 20 ms (WARN over 2 ms) | A6, A7, A9 |
| `encode_stamp` | the `phantom-encode/relit=…/video=…/bgm=…` comment the encode writes | `--relight` was requested and the file isn't relit | E1, E2 |
| `broll_qc` | the B-roll kit's `research/qc.txt` (incl. every HARD layout.py finding: rings cutting text, text on text...) | it failed; WARN when older than final.mp4 | C1, C2, C4, D1, D2 |

### Audio (raw-audio.wav → processed-audio.wav)

| Check | Measures | Fails when | Guards |
|---|---|---|---|
| `alignment` | sample counts and lag (start, middle, end) | counts differ, or lag > 1 ms | A2 |
| `gating` | how often the processed track snaps to digital silence and back where the recording has sound | ≥ 60 a minute (WARN from 10) | A2b |
| `dropouts.processing` | abrupt holes (≥ 6 ms under -65 dB with speech both sides, 2 ms resolution) in the processed track that the raw track doesn't have | a hole ≥ 24 ms where the raw audio is speaking | A2 |
| `dropouts.word_ends` | shorter holes where the raw audio fades out (DeepFilterNet cutting a word's tail) | WARN only, with times | A2 |
| `dropouts.recording` | holes already in the recording (dropped audio packets in OBS) | WARN only, with times | |

### Transcript

| Check | Measures | Fails when | Guards |
|---|---|---|---|
| `false_starts` | the same 6 words said twice within 8 s in trimmed.srt | WARN only (a retake the cuts missed, or deliberate repetition) | D |

### Shorts (each `shorts/<id>-*/short.mp4`)

| Check | Measures | Fails when | Guards |
|---|---|---|---|
| `stale` | meta.json's `render` stamp: render epoch and the file's size/mtime | no stamp, an epoch older than `shorts/qc.py` `RENDER_EPOCH`, or short.mp4 replaced after the render | B12 |
| `av_duration`, `frames` | stream durations; frame count vs Σ segments × 30 | more than a frame off | B1, B11 |
| `true_peak` | as above | > -1.0 dBTP | A8 |
| `flashes` | face shots under 5 frames (shorts/qc.py) | any | B5, B6 |
| `black` | 1-3 near-black frames with picture on both sides | any (long dark stretches are the dark theme, not a flash) | C1, B6 |
| `dead_air` | silence between each segment edge and its first/last sound, on the source voice | > 0.3 s (WARN > 0.2 s) | B3 |
| `cut_on_speech` | sound within 20 ms of a cut | WARN only (run-together sentences have no pause) | B2 |
| `captions_cuts` | captions.ass cues vs the cuts | a cue on screen across a cut | B7 |
| `hook` | layout vs meta.json `hook_end` | full-screen B-roll starts inside the hook | B13 |
| `captions_mouth` | the captions rendered alone vs the mouth area of the face detected in the same frame, every 0.5 s | > 3% of the mouth area covered | B10 |
| `face_centre` | face centre in face/stacked pieces | WARN when > 15% of the width off centre | B9 |
| `broll_words` | the Short's B-roll words.txt vs meta.json's transcript | any word differs | B4 |

`shorts make` now keeps `captions.ass` next to short.mp4 and writes `hook_end` and `render` into meta.json; a
Short rendered before that SKIPs those checks and FAILs `stale`.

## When a render fix changes Shorts output

Bump `RENDER_EPOCH` in `shorts/qc.py` (and note why). Every Short rendered before it then fails `stale` and must
be re-rendered before it can be approved or posted.

## Regression tests

`uv run pytest tests/` (about 10 minutes) runs the real code on generated media:

- `qc/markers.py` makes a clip with a white flash and a 1 kHz beep at the same instant, many times over.
  trim-silences' cut and the pipeline's `encode_final` (x264 and the iGPU, with and without BGM) must keep
  every marker inside the kept intervals, drop every other one, and keep the flash/beep offset under 12 ms
  with no drift (A1, A9, B1), plus keyframes, fps, A/V length and the encode stamp.
- `noise_reduction.sh` on 70 s of a real recording (cut from a local project into a temp folder; skipped where
  there is none): equal samples, zero lag, no holes. The old per-chunk method without `-D` is run too and must
  fail the checks (A2).
- Every mix (pipeline BGM, `add-bgm`, a Short's voice + SFX, the B-roll film) keeps the voice at 0 dB / 0 ms and
  the true peak under -1 dBTP (A6-A8); a static test rejects any `amix` without `normalize=0` and any
  `alimiter` with make-up gain or look-ahead delay.
- The Shorts B-roll render windows contain every scene for every length from 450 to 1800 frames (B11).
- Every check fails on a file with its defect (`tests/test_qc_checks.py`).
