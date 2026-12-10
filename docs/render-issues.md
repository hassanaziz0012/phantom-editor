# Past render / encode issues (QC regression catalogue)

Compiled 2026-12-10 from Claude Code session history for this repo (271 sessions; 125 whose messages
mentioned sync/audio/render/trim/frames etc. were read in full). Each entry links the session ID so the
original transcript can be opened from `~/.claude/projects/-home-hassan-Desktop-programming-phantom-editor/<id>.jsonl`.

Purpose: give a QC/test agent a concrete list of failure modes that have actually happened, each with a
deterministic check that would have caught it. Section A is the core cut/encode/audio path; B is
Shorts-specific; C is B-roll compositing; D is visual/design defects inside B-roll scenes (lower priority
for automated QC); E is pipeline control-flow bugs that silently produced the wrong output.

---

## A. Core cut / encode / audio (highest priority)

### A1. Silence trimming dropped words — `phantom edit trim-silences`
- **Session** 7e5c410f · 2026-11-30
- **Symptom** (user): raw audio fine but trimmed file "missing some of the words I say" in the first 10 s —
  "on your email setup" → "on you", "to spam" cut, "more" dropped, "no charge" missing.
- **Cause**: kept sections were cut as one stream; cuts snapped to keyframes (4 s GOP in that recording), the
  extra pre-roll overlapped the previous clip and overlapping audio was dropped. The earlier "looks fine"
  check only inspected removed sections and used a fixed −35 dB threshold while speech averaged ~−42 dB.
- **Fix**: each kept section encoded separately with exact cut points, then concatenated.
- **Check**: transcribe output and diff against the raw transcript of the kept spans (no missing words);
  verify first/last ~300 ms of every kept section contain speech; derive silence threshold from measured
  speech level, not a fixed dB.

### A2. Noise reduction (DeepFilterNet) dropped 30 ms of speech every 20 s and lagged audio 30 ms
- **Session** cea34d16 · 2026-10-17 (found by Claude while benchmarking)
- **Cause**: `deep-filter` delays output ~30 ms and, without `-D`, pads 30 ms silence at the start and
  drops the last 30 ms. `noise_reduction.sh` runs per 20 s chunk → a gap at every chunk start (~11 gaps in
  a 3:48 video; e.g. at 80.04 s input RMS 0.0076 vs output 0.0). Using `-D` alone would drift ~0.36 s short.
- **Fix**: overlapping chunks (+0.5 s head / +0.1 s tail), `-D`, trim to exact sample count. Output sample
  count == input, lag 0 ms.
- **Check**: cross-correlate processed vs source audio (lag ≈ 0); sample count equal to input; no
  near-zero RMS windows at chunk boundaries (multiples of 20 s) where the source has speech.

### A3. Corrupt final.mp4 from a local encode fallback
- **Session** 5ad79657 · 2026-11-17
- **Symptom**: final.mp4 "full of H.264 and AAC decode errors" (`Invalid NAL unit size`); Step 7 failed.
  raw.mp4 decoded clean, so corruption came from the local encode.
- **Fix**: file quarantined, re-encoded on Colab. Whole-file decode of the new file was never completed
  (timed out), so cleanliness wasn't confirmed.
- **Check**: `ffmpeg -v error -i final.mp4 -f null -` must print nothing; video vs audio stream duration
  delta and final vs source duration within tolerance.

### A4. Long keyframe interval → frozen-then-jumping frames when seeking
- **Sessions** f6ea9fee · 2026-11-10, 61440c19 · 2026-11-10
- **Symptom**: face clips inside HyperFrames B-roll froze then jumped; final.mp4 had keyframes up to
  8.333 s apart.
- **Fix**: `projects/pipeline/ffmpeg.py` final encode uses `-g 30 -keyint_min 30`; B-roll `setup.sh`
  measures max GOP and only stream-copies when ≤ ~1 s.
- **Check**: ffprobe packet flags, max keyframe gap ≤ 1 s on final.mp4.

### A5. Hung AAC re-encode while extracting the voice track
- **Session** c96476b3 · 2026-12-09
- **Symptom**: ffmpeg AAC encode at 100 % CPU for 15+ min, 44-byte output, ignored SIGTERM, held the shared
  CPU lock and stalled three sessions.
- **Fix**: `broll_kit/setup.sh` stream-copies AAC sources, re-encodes only otherwise, writes via temp file
  (commit 8426f7c).
- **Check**: watchdog: ffmpeg output not growing for N s → kill + fail; extracted audio duration == source.

### A6. Background music halves the voice (−6 dB) in every `--bgm` final.mp4
- **Session** 94d49816 · 2026-12-05 (code audit, ISSUES.md; not fixed at the time)
- **Check**: compare voice-band loudness of final mix with vs without `--bgm` (should be ≈ equal);
  compare against the Shorts mix path, which is correct.

### A7. Mono mix ~3 dB quieter than approved video
- **Session** 2c5cb838 · 2026-11-11 (fast B-roll pipeline; fixed before ship)
- **Fix**: output stereo (dual-mono) like HyperFrames; loudness then −14.2 LUFS matching.
- **Check**: channel count == 2; integrated LUFS within ±0.5 of target / approved reference.

### A8. Audio peaking above 0 dBFS in final B-roll render
- **Session** ec52fec0 · 2026-11-10 (−15.1 LUFS, peak +0.3 dBFS; unresolved)
- **Check**: true peak (`ebur128=peak=true`) ≤ −1 dBTP.

### A9. iGPU (VAAPI) encodes — A/V drift / artifacts (user-recalled, no specifics)
- **Session** 055c1fec · 2026-12-10
- **Symptom** (user): "video and audio would go out of sync or drift apart, or some other issues" when
  using the iGPU encoder.
- **Status**: Claude built a flash+1 kHz beep sync clip and checker (x264 baseline: 131/131 markers paired,
  constant 5 ms offset). VAAPI comparison and VMAF were pending. Relevant to the current uncommitted
  `shared/hwenc.py` work.
- **Check**: run the sync-marker clip through every encoder path; flag offset drift beyond baseline; VMAF
  vs x264 above a floor.

### A10. Truncated output after crash / power loss
- **Sessions** 9f2a8a5c · 2026-11-10 (system crash mid-processing left partial final.mp4, wavs, srts),
  ec52fec0 · 2026-11-10 (power loss left 280 MB `video-only.mp4` with no moov atom)
- **Check**: never treat an existing output as done unless ffprobe succeeds, durations match source, and a
  success marker exists; write to temp then rename.

### A11. Possible frame-rate mismatch in `trim-silences`
- **Session** 57247576 · 2026-12-06. Output forced to 30 fps; now warns if source differs. Original symptom
  not recorded.
- **Check**: output fps == source fps (or explicit, documented conversion).

---

## B. Shorts (`phantom shorts make`)

### B1. Shorts A/V drift (video lagged audio up to 0.22 s)
- **Session** 2ff76806 · 2026-12-06
- **Symptom** (user): abrupt jump at 00:35; asked why A/V drift at all.
- **Cause**: `shorts/make.py` rounded each of the video pieces to whole frames independently and ffmpeg kept
  the partial frame; errors accumulated (+0.12 s at 00:35, +0.15–0.22 s at end). Concat never checked
  against audio.
- **Fix**: pieces cut to exact frames on one shared timeline (~line 578). End offsets became 0.00 / −0.015 /
  −0.03 s.
- **Check**: video vs audio stream duration delta ≤ 1 frame; sum of video piece durations == sum of audio
  piece durations; every layout switch within ½ frame of its audio cut.

### B2. Cuts landing mid-word ("very abrupt and horrible cut")
- **Session** 9c4e8d09 · 2026-12-06
- **Cause**: cut points taken from `trimmed-1word.srt`, whose word ends stretch into the next word; cut at
  151.63 s was 90 ms into "Now," while the real pause was 151.18–151.53 s.
- **Fix**: `shorts/make.py` snaps each cut into the real pause from final.mp4 loudness (±0.4 s, fallback to
  quietest point). Commit dd0116b. 5 cuts in run-together sentences still land on speech.
- **Check**: audio RMS at every cut below a silence threshold; first/last word of each segment fully inside it.

### B3. Dead air / look-away at segment starts
- **Session** 9c4e8d09 · 2026-12-06 (user: "that in-between frame is just completely dead and useless")
- **Cause**: segment started at transcript time 384.64 s, speech actually began 385.22 s.
- **Fix**: body cut follows silence until voice resumes; max dead air at a cut 0.43 s → 0.15 s over 184 cuts.
- **Check**: silence before first speech onset / after last speech offset per segment ≤ 0.15–0.2 s.

### B4. Words leaked / dropped at segment edges; B-roll render failed
- **Session** 9c4e8d09 · 2026-12-06 (Short b93_98h102; later b41_47h42_43)
- **Cause**: words chosen by midpoint-in-segment, so straddling words ("But", "me.") were dropped; later
  start-time ordering dropped "is" so anchor "Sentry is" wasn't found.
- **Fix**: meta.json records words per segment; transcript-order filter. Commit fb662ed.
- **Check**: every B-roll anchor phrase exists in the Short's word list; no partial word at segment ends.

### B5. Double jump cut (Short cut 3 frames from a long-form jump cut)
- **Session** 36317299 · 2026-12-06 (user: same 00:35 issue "came back")
- **Cause**: Short cut 727.07→739.74 s while final-face.mp4 had its own jump cut at 739.84 s.
- **Fix**: `find_jump()` in `shorts/make.py` aligns Short edges to nearby (≤0.3 s) hard cuts.
- **Check**: detect hard cuts (frame-diff spikes) in source; flag any Short cut within ~10 frames of one.

### B6. Single-frame face flashes and 1-frame black glitch
- **Session** 36317299 · 2026-12-06 (user: "a single frame showing my face in a completely different
  position"; Claude found more at 40.10 s, 31.27 s and a black frame at 25.47 s)
- **Fix**: `shorts/qc.py` flags face shots < 5 frames as FLASH; runs after every `shorts make`;
  `phantom shorts check` scans existing renders. Not run by `--approve` / post yt.
- **Check**: the qc.py check; add it to the publish path too.

### B7. Caption from previous clip lingers ~0.2 s over the next clip
- **Session** 36317299 · 2026-12-06
- **Fix**: `shorts/captions.py` ends a line at the next cut (frame-grid rounded). First attempt left a
  5-frame overlap, caught frame-by-frame.
- **Check**: no caption cue spans a cut timestamp.

### B8. Broken slide transition between face and B-roll layouts
- **Session** 7e1889da · 2026-12-03 (user: "my face sliding in from the top right in a very broken layout")
- **Cause**: stacked top half sampled final.mp4 during its 0.3 s face↔B-roll slide.
- **Fix**: top half from `broll/renders/packed.mp4`; 0.45 s edges of B-roll stretches shown as full face.
- **Check**: frames ±2 around each layout switch: no partial-slide frames, no stray face in top half.

### B9. Hardcoded face crop drifting off the face
- **Session** 7e1889da · 2026-12-03 (face x drifted 0.59–0.66 of width)
- **Fix**: per-piece Haar face detection median, stored in meta.json; `--face-x` override.
- **Check**: crop centre vs detected face centre per sampled frame within a few % of width.

### B10. Captions split a word across lines / cover the mouth
- **Session** 7e1889da · 2026-12-03 ("VULNERABILITIES" with "S" on next line; captions "cover my ENTIRE
  face"). Word split fixed in `video_editing/auto_caption.py` (affects long-form too); size/placement not
  fixed then.
- **Check**: no token split across lines; caption bbox ∩ detected face/mouth bbox ≈ 0.

### B11. Some Short lengths fail to build (~1 in 3) when last beat is B-roll
- **Session** 94d49816 · 2026-12-05 (audit; rounding mismatch; unfixed then)
- **Check**: sweep lengths; output duration == requested.

### B12. Stale Short uploaded from before a render fix
- **Session** a0c7c363 · 2026-12-06 (b93_98h102 older than the other re-renders)
- **Check**: refuse to schedule a short.mp4 older than the last render-code change / its meta.json.

### B13. Full-screen B-roll inside the hook ("non-human and AI-slop-like")
- **Session** 02b8a01e · 2026-12-03. Build now fails if a full-screen beat starts before hook end.

---

## C. B-roll compositing (excalidraw-broll kit, HyperFrames)

### C1. Random fully black frames
- **Session** 9e2de7d8 · 2026-11-15 (user: black at 10:50–10:52; also 7:14.13 and 0:37.47 in another video)
- **Cause**: `build.py`/`core.py` rounded face clip edges to ms independently → 1 ms gaps between clips.
- **Fix**: frame-grid-snapped edges; build fails if any frame uncovered; `qc.py` stage in `render.sh`
  (black frames, ≥0.5 s face freeze outside B-roll, 1-frame face shift at cuts); final.mp4 not replaced on
  QC fail. Older projects keep old kit copies.
- **Check**: decode every frame, flag near-black luma; frame coverage of render.html.

### C2. Face square one frame behind/ahead of footage at B-roll cuts
- **Session** 9e2de7d8 · 2026-11-15 (11 cut edges affected). HyperFrames floors media start; fix seeks
  pip.mp4 a quarter frame early. **Session** de81550e · 2026-11-30: QC still caught a 1-frame face offset
  at 1039.5 s; user approved delivery anyway.
- **Check**: frame-hash compare face region vs face.mp4 at every cut edge.

### C3. Fast B-roll pipeline drifted up to ~30 s ahead of the audio
- **Session** 2c5cb838 · 2026-11-11 (found by Claude; mean SSIM 0.78 vs approved). A 20 s test passed
  because it never reached the second B-roll stretch. Cause: remap nesting order.
- **Check**: always compare the **full** film frame-by-frame against a reference (`tools.py compare`), not a
  short span.

### C4. QC false positive on freezes that exist in the source recording
- **Session** b0159bd1 · 2026-11-24 (and 6fd628d6). `qc.py` now ignores freezes also present in source.
- **Check**: freezedetect on output and source at same timestamps; only output-only freezes fail.

### C5. ffmpeg assemble stall (340/360 frames, not reproduced)
- **Session** 9e2de7d8 · 2026-11-15. Stall detector added.

### C6. Partial render "too large" (4 GB frames vs 2 GB HyperFrames plan cap)
- **Session** 81bd5da8 · 2026-11-11. Fixed with a 360×360 face video for the overlay. Odd "145 frames for
  50 s" log line was never explained.

### C7. Project names with `$` or `'` break render / hang
- **Session** 94d49816 · 2026-12-05 (audit): `$15,000` → `5,000` in `finish.sh`; apostrophe breaks
  `setup.sh` face re-encode and `render.sh` waits forever.
- **Check**: run the kit against a temp project path containing `$` and `'`.

---

## D. Visual defects inside B-roll scenes (mostly design QC)

- Multi-line text revealed all lines at once instead of line by line — e11f14d5 · 2026-11-26 (user; fixed in
  `sketch.py` WRITE).
- Arrows cutting through text labels — f9dd99d7 · 2026-11-26 (user: "make sure it can never happen again";
  layout checker now tests arrow paths vs text).
- List-card number not centred in circle — 7c37e547 · 2026-11-16 (user).
- Wrong domain on screen ("hustondev" vs "hassandev") and placeholder assets — 53c37813 · 2026-11-10 (user).
- Wrong app screenshots (Strong vs Stronger) — 6fd628d6 · 2026-11-26.
- Scenes opening on blank paper 3–4 s, blank beat openings, sparse/half-built frames — e0637d03, f1dbf45d,
  ec52fec0, 3d14c891, bd05a5a1.
- Text still being written when scene exits / overlay held only 1.4 s — 64e329ff, 31fa81b7, f9dd99d7.
- Elements visible before their cue, duplicated title text, low contrast (2.55:1, red X on red logo) —
  1790e635, ebb515bc.
- Clipped "%" / zoom cropping text / badge over title / wrap at hyphen — edc37df7, f1dbf45d.
- Slam animation ~0.4 s off the spoken word — bcb57f34.
- Clip content not matching narration (drone, flying car timing) — bd05a5a1, c721896b.
- Leftover false-start take ("Now, the main technique…" twice) because a manual cut range started late —
  31fa81b7 · 2026-11-14. **Check**: repeated-phrase detection on trimmed.srt.
- Face relight experiments (green frame, washed-out blacks, poster face picked up, hard mask edges) —
  91014193 · 2026-11-15 (scratch scripts, not pipeline).

---

## E. Control-flow bugs that silently produced the wrong output

- `--relight` silently skipped because final.mp4 already existed (8edf04c1 · 2026-11-16, 5ad79657 ·
  2026-11-17). **Check**: fail if an encode-affecting flag is requested but the encode step is skipped.
- Colab upload dropped → silent local x264 fallback without relight while the log still said "Face relight:
  ON" (5ad79657 · 2026-11-17). Fixed: resumable retries; hard fail with `--relight`. **Check**: the reported
  encode path/features must match what actually ran.

---

## Suggested deterministic check suite (derived from the above)

Run on every changed encode/cut path, against fixture recordings and the sync-marker clip:

1. Full decode has zero errors (A3).
2. |video duration − audio duration| ≤ 1 frame; output duration == expected from cut list (A3, B1, C3).
3. Sync-marker clip: flash/beep offset constant and ≤ baseline across the whole length, for every encoder
   (x264, VAAPI, Colab) (A9, B1, C3).
4. Processed audio vs source: cross-correlation lag ≈ 0, sample count equal, no dropouts at chunk
   boundaries (A2).
5. Transcript of output vs expected kept text: no missing/extra words (A1, B4, D false start).
6. RMS at each cut is silence; dead air at segment edges ≤ 0.15–0.2 s (B2, B3).
7. No black frames; no face shot < 5 frames; no output-only freezes ≥ 0.5 s (B6, C1, C4).
8. Face region at every cut edge matches source frame exactly (C2).
9. Max keyframe gap ≤ 1 s (A4).
10. Stereo, integrated loudness within ±0.5 LU of target, true peak ≤ −1 dBTP, voice level unchanged by BGM
    (A6–A8).
11. Captions: no cue spans a cut; no word split across lines (B7, B10).
12. Output fps == source fps (A11).
13. Requested features (relight etc.) actually applied; stale outputs never reused silently (E, B12, A10).
