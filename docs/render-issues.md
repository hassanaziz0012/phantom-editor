# Past render / encode issues (QC regression catalogue)

Compiled 2026-12-10 from Claude Code session history for this repo (271 sessions; 125 whose messages
mentioned sync/audio/render/trim/frames etc. were read in full). Each entry links the session ID so the
original transcript can be opened from `~/.claude/projects/-home-hassan-Desktop-programming-phantom-editor/<id>.jsonl`.

Purpose: give a QC/test agent a concrete list of failure modes that have actually happened, each with a
deterministic check that would have caught it. Section A is the core cut/encode/audio path; B is
Shorts-specific; C is B-roll compositing; D is visual/design defects inside B-roll scenes (lower priority
for automated QC); E is pipeline control-flow bugs that silently produced the wrong output.

## Verification and coverage (2026-12-10)

Every entry below was checked against its session transcript, git history and the current code. The checks
that now guard each one are described in [qc.md](qc.md) (`phantom qc check`, the publish gates and
`uv run pytest tests/`).

| Id | Real? | Root cause (corrected where the entry below is wrong) | Status | Guarded by |
|---|---|---|---|---|
| A1 | yes | concat-demuxer `inpoint` on a 4 s GOP pulled packets back to the previous keyframe; the overlapping audio was dropped by `aresample=async=1` and truncated by `-t` | fixed (eecbe54, then the one-pass frame-grid cut 15560bd) | marker test through trim-silences and `encode_final` |
| A2 | yes | per-chunk `deep-filter` without `-D`: +30 ms lag and 30 ms silence at every chunk start; sample counts stayed equal, so only the lag shows it | fixed (2165e9f); the old method is re-run in the tests and fails | `audio.alignment`, `audio.dropouts`, `test_noise_reduction_*` |
| A3 | yes | never established. `(0 > N)` NAL sizes mean zero-filled mdat ranges with an intact moov (an interrupted or torn write), and the local final encode wrote final.mp4 in place | **fixed now**: the local encode writes `final.part.mp4` and renames on success | `final.stream_integrity` (disk speed), `--full` decode |
| A4 | yes | `X264_ARGS` had no `-g` (x264 default 250 frames = 8.3 s) | fixed (7e01b72); **also fixed now** in trim-silences' x264 fallback, which still had no `-g` | `final.keyframes`, marker test |
| A5 | yes | needless AAC re-encode with no temp file; a 44-byte stub passed a `[ -f ]` guard. Why the encoder spun was never found | fixed (8426f7c) | — (B-roll setup; the stall watchdog below covers the assemble) |
| A6 | yes | `amix` without `normalize=0` | fixed (12-06). **Two more level bugs found and fixed now**: the BGM paths upmixed the mono voice with `aformat=stereo` (-3 dB a side), and `alimiter` added +0.45 dB make-up gain | `final.voice`, mix tests, static amix/alimiter test |
| A7 | yes | a metering convention (dual-mono reads +3 LU over mono), not an audible defect; the no-BGM final is still mono on purpose | fixed for B-roll (7ebfccb) | `final.voice` (per channel) |
| A8 | yes | sample-peak limiters at 48 kHz; every B-roll film measured -0.5 to -0.9 dBTP and the Shorts +0.0 to +0.1 dBTP | **fixed now**: one shared 4x-oversampled limiter (`shared/audio_filters.py`) everywhere | `true_peak`, mix tests |
| A9 | no defect found | the user's memory of a reverted 2026-09 attempt; VAAPI measures the same as x264. **But** every `alimiter` without `latency=1` delayed its mix by 5 ms: the constant 5 ms offset the perf work saw, and every B-roll film's voice is 5 ms late | 5 ms delay **fixed now** | marker tests on x264 and VAAPI, `final.voice` lag |
| A10 | yes | outputs written in place | mostly fixed (539e699); **fixed now** for the local final encode, trim-silences and short.mp4 | `readable`, `stream_integrity`, `length` |
| A11 | audit only | hardcoded `fps=30` (a deliberate conversion; the audio blocks follow the same grid) | warns | `final.fps` (WARN for a non-30 recording) |
| B1 | yes | each piece cut with `-ss/-t` + `fps=30` kept its partial frame, always the same direction | fixed (86d653a) | `av_duration`, `frames` (old renders fail by 68-233 ms) |
| B2 | yes | cuts from `trimmed-1word.srt` word midpoints, whose ends run into the next word | fixed (dd0116b); a few run-together sentences still cut on speech | `cut_on_speech` (WARN) |
| B3 | yes | segment start = transcript start minus lead-in | fixed (dd0116b) | `dead_air` |
| B4 | yes | midpoint, then start-time word filters | fixed (fb662ed) | `broll_words` |
| B5 | yes | cuts made without knowing final-face.mp4's own jump cuts | fixed (86d653a) | `flashes` |
| B6 | yes | jump alignment only at segment edges; `_find_jumps` a frame late; B-roll read between frames | fixed (86d653a); the check is **now on the approve and post path** | `flashes`, `black` |
| B7 | yes | the caption HOLD rule kept a line up across a cut | fixed (86d653a); captions.ass is **now kept** so it can be checked | `captions_cuts` |
| B8 | yes | an uncommitted first draft sampled final.mp4 during its slide | fixed in the first commit | — (per-Short B-roll uses hard cuts) |
| B9 | yes | hardcoded `--face-x` | fixed (f4100e0) | `face_centre` (WARN) |
| B10 | yes | word split fixed (2f820c8); placement redesigned (99bad52); nothing checked the output | fixed | `captions_mouth` |
| B11 | yes | windows clamped to the unrounded frame time while the last scene ends on the ms-rounded total: fails for every frame count ≡ 2 (mod 3) | fixed 12-06, **regressed today in d61eae1, fixed again now** (`core.pack_windows` clamps to the same value) | `test_shorts_broll_windows_cover_every_length` (fails on the regression) |
| B12 | yes, partly | b93 was a manual fix, but the whole batch went stale hours later and 7 stale Shorts were scheduled | **fixed now**: meta.json `render` stamp + `RENDER_EPOCH` | `stale` |
| B13 | yes | — | fixed (a1963bd); **now** uses the hook's real last word (`hook_end`), not the first sentence | `hook` |
| C1 | yes | ms-rounded clip edges left 1 ms gaps | fixed (2d08dd7) | B-roll `qc.py`, Shorts `black` |
| C2 | yes | HyperFrames floors media start | fixed; edges with no clear match were skipped silently, **now** reported when < 80% were checked | B-roll `qc.py` |
| C3 | a dev bug, caught before delivery | reversed window order in the first assemble.py; no "30 s drift" is in the transcript | fixed | `final.film_length`, B-roll `qc.py` edges |
| C4 | yes | — | fixed (c767c0a, 7bbecb6) | B-roll `qc.py` |
| C5 | yes, not reproduced | **no stall detector existed** (the entry below is wrong) | **watchdog added now** in assemble.py (no progress for 180 s → killed) | — |
| C6 | yes | one 1080p face `<video>` over the 2 GB plan cap | fixed (52fd414) | — |
| C7 | yes | paths spliced into `bash -c` strings | **already fixed** (c9c738d), the entry below is wrong | — |
| D1 | yes | `k.ring`'s flat oval clipped wide boxes; guessed image px; rings on phrases inside paragraphs | **fixed now** (ring encloses its box, `k.underline_text` for phrases) | layout.py `ring_cuts_text`, `final.broll_qc`, `test_broll_rings` |
| D2 | yes | a scene's screenshot arrived after the only whole-film layout.py run, so the scene was never checked with its image; render.sh and qc.py then gated on `ring_cuts_text` only | **fixed now** (s53 moved; render.sh and qc.py stop on every HARD code) | render.sh `layout` stage, `final.broll_qc`, `test_text_overlap_is_hard_and_gates_the_render` |
| D false start | yes | `repetition_review.py` ignores repeats < 30 s apart | — | `transcript.false_starts` (WARN) |
| E1 | yes | final.mp4's existence skipped the encode | fixed (539e699); an old project with no state file still adopted final.mp4 under `--relight`, **fixed now** | `encode_stamp` |
| E2 | yes | Colab upload dropped → silent x264 | fixed (hard fail under `--relight`); the state recorded the request, not what ran: **final.mp4 is now stamped** | `encode_stamp` |

Found while verifying (not in the list below):

- DeepFilterNet itself mutes 6-30 ms at the end of some words (0-5 per video), never at chunk edges.
  Reported as `dropouts.word_ends` (WARN) with times; a 30 ms one in "Why Chinese Models Suck Now" at 643.51 s
  fails. `deep-filter --atten-lim` would stop it but changes how the noise reduction sounds.
- Recordings have 0-4 dropped audio packets (6-26 ms of silence in the raw recording): `dropouts.recording`.
- `shorts make --cut-only` copied the old layout/QC forward even when the cut changed: now only when unchanged.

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

### A2b. Noise reduction crackled on quiet recordings ("the mic is glitching")
- **Found** 2026-12-31, by ear, in the five videos recorded 2026-12-30
- **Cause**: `deep-filter` outputs digital silence for every 10 ms frame below -70 dBFS. Those recordings (speech
  near -40 LUFS) had their room noise at that level: the background switched on/off 150-250 times a minute, and the
  loudness step then raised it ~22-25 dB. Not new: most recordings since 2026-10-27 have 45-185 a minute; the louder
  ones (2026-10-08, 2026-12-09) have 0-17.
- **Fix**: `noise_reduction.sh` raises the voice to -20 LUFS before `deep-filter` and takes the gain off after.
- **Check**: `audio.gating` (switches per minute).

### A12. ffmpeg's AAC encoder added pops
- **Found** 2026-12-31: final.mp4 at +3 dBTP though its mix was limited to -1.5; a single 21 ms frame had blown up
- **Cause**: TNS (on by default) in ffmpeg 9.1's native `aac` encoder. 6-8 damaged frames per 15-20 min mix, at 192k and
  384k alike. The limiter runs before the encoder, so it can't help.
- **Since**: the ffmpeg 9.0.2 -> 9.1 upgrade (2026-11-21 on the PC). The same input gives the +3 dBTP pop on 9.1 and not on 9.0.2
  (9.0.2 is coarser everywhere, but has no pops). Films rendered 2026-12-22/23 have 0-4 damaged frames in their first
  5 minutes, none of them loud.
- **Why it got through**: every check measured the voice before the B-roll mix, or the loudness of the whole file. Nothing
  compared the encoded film with its own mix.
- **Fix**: `-aac_tns 0` on every AAC encode: 0 damaged frames on the same two mixes.
- **Check**: `final.encoded_sound` and the kit's `qc.py` compare every AAC frame with the uncompressed mix (so a future encoder
  bug is caught too); `test_every_aac_encode_turns_tns_off`; `final.true_peak` catches the loud ones.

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
- **D1. Rings ("circles") cutting through text** — 2026-12-12 (user, "Be More Ambitious with AI Agents",
  Quanta headline; seen in light and dark). Three causes: `k.ring` drew a flat ellipse that clipped the
  corners of any wide box by design; scenes placed rings on guessed image px (`s.r_img(...)`) although a
  measured box existed (the Quanta ring sat 38 px low); and rings were drawn on phrases inside tweet
  paragraphs, where any ring crosses the lines above and below. 14 rings in the three Dec 9-11 videos cut
  text. **Fixed**: `k.ring` is a superellipse through points outside every corner of its box (it always
  encloses it); phrases in a paragraph get `k.underline_text(sid, s.lines('phrase'))` (shoot.py now saves
  each phrase's per-line boxes and baseline); scenes use measured boxes. **Check**: layout.py
  `ring_cuts_text` (hard): samples each ring's real stroke and reads the screenshot's pixels under it (many
  short ink crossings close together = cut glyphs; page text crossed by a ring too). render.sh runs it
  before Chrome and the B-roll `qc.py` fails the cut on it (`final.broll_qc`). Tests: `tests/test_broll_rings.py`.
- **D2. Text drawn on top of text** — 2026-12-12 ("Be More Ambitious with AI Agents", s53 `s_ci` at 9:04-9:10,
  light and dark): the green arrow annotation "all green" sat on the second line of "every agent change / runs
  the tests". layout.py reports it as `text_overlap` (hard), but it shipped twice. Dec 9: the GitHub Actions
  screenshot was shot at 14:56, after the only whole-film layout.py run (14:48); until then `s_ci` drew its
  no-image fallback, so the screenshot version (whose arrow height comes from the image's measured boxes) was
  never checked; later layout runs were scoped to the scenes being edited, and the reviewer missed the small
  text on the contact sheet. render.sh had no layout gate. Dec 12: render.sh's new `rings` stage ran the
  whole-film layout.py and wrote the finding to research/layout.txt, but stopped only on `ring_cuts_text`, and
  qc.py failed the cut only on it. **Fixed**: "all green" above the arrow's tail, the label below it.
  **Check**: render.sh's `layout` stage runs layout.py on the whole film before Chrome and stops on every HARD
  code in `layout_codes.py` (or when layout.py fails); qc.py fails the cut on any HARD line in
  research/layout.txt (`final.broll_qc`). `QC_FORCE=1` overrides both. Test:
  `test_text_overlap_is_hard_and_gates_the_render`.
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
