# Performance audit: fix guide for agents

This lists every issue from the December 2026 performance audit with what an agent needs to fix it. (The human-facing HTML report was deleted; it is in git history as `perf-audit.html`.) Every file:line reference was checked against commit `7bbecb6` (2026-12-09). If the code has moved since, find the quoted code by searching for it.

## Brief to paste into a new session

> Fix these issues from the performance audit: **<IDs>**. Read `perf-audit-agent-guide.md` first: start with "Ground rules", then the "Shared iGPU encode helper" section if any chosen issue depends on it, then each issue's entry. Do the issues in the order of the "Depends on" lines. For each one: make the change, run its **Verify** steps on synthetic clips in `/tmp` (never on real projects in `~/Videos`), and measure before and after with the benchmark commands. Commit each fix separately. Issues marked **Needs Hassan's sign-off** must stop for his review before they become the default: ship them behind a flag or env var and tell him what to listen to or look at. When you're done, report the measured before and after times for each issue.

## Ground rules

- **Machine:** i5-4460S, 4 cores and 4 threads (Haswell), 15 GB RAM. The GTX 660 runs nouveau (`renderD128`), so NVENC is unusable. The Intel iGPU is `/dev/dri/renderD129` (i915). VAAPI H.264 encode and decode work there through the i965 driver. The `libva: /usr/lib/dri/iHD_drv_video.so init failed` line is harmless: it falls back to i965. `renderD128` cannot encode ("No usable encoding profile found").
- **The iGPU's node number is not fixed.** The kernel numbers the two GPUs in probe order, so renderD128 and renderD129 swap between boots (seen 2026-12-25: every encode had silently gone back to x264). The code now finds the Intel node by vendor (`intel_render_node` in `shared/hwenc.py`, `broll_kit/scripts/plumbing/hwenc.py` and `broll_kit/lib.sh`); check `ls -l /dev/dri/by-path` before pasting the commands below.
- **Benchmark with compiled bytecode.** Agent shells may set `PYTHONDONTWRITEBYTECODE=1`; a fresh worktree's venv then recompiles every import and looks 2x slower. Run `python -m compileall` on it first.
- **Never use more cores.** `broll_kit/heavy.sh` caps heavy jobs at 3 cores, `CPUQuota=250%`, one job at a time, because full-core renders got GNOME Shell SIGKILLed (2026-12-09). Fixes must do less work, move work to the iGPU, or overlap work that waits on the network.
- **Don't trigger real side effects while testing:** no uploads, posts, emails, Sheets writes, or paid API calls. Use dry-run flags where they exist, or mock.
- **No test suite.** Verify with synthetic clips and with dry-run or `--help` runs.
- **`ffmpeg` has `libvmaf` and `ssim` filters.** Use them for every encoder change.
- **User conventions:** use `rg`, not grep. Commits carry no Claude attribution. Per Hassan's global instructions, test, commit and push your own work.

## Shared iGPU encode helper (needed by V1, V2, V12, B1, B4, B6, B9, B13)

Build this once, then reuse it everywhere. Suggested home: `shared/media.py` or a new `shared/hwenc.py`, plus a bash twin in `broll_kit/lib.sh` for the shell scripts.

```python
VAAPI_DEVICE = os.environ.get("PHANTOM_VAAPI_DEVICE", "/dev/dri/renderD129")

@functools.cache
def vaapi_ok() -> bool:
    """True if h264_vaapi can open on VAAPI_DEVICE. Set PHANTOM_X264=1 to force software."""
    if os.environ.get("PHANTOM_X264") == "1" or not os.path.exists(VAAPI_DEVICE):
        return False
    r = subprocess.run(["ffmpeg", "-v", "error", "-vaapi_device", VAAPI_DEVICE, "-f", "lavfi",
                        "-i", "testsrc=size=320x240:rate=30", "-frames:v", "5",
                        "-vf", "format=nv12,hwupload", "-c:v", "h264_vaapi", "-f", "null", "-"],
                       capture_output=True)
    return r.returncode == 0

def vaapi_input_args() -> list[str]:            # before the first -i
    return ["-vaapi_device", VAAPI_DEVICE]

VAAPI_UPLOAD = "format=nv12,hwupload"           # append as the last filter on the encoded video chain

def vaapi_video_args(qp: int, gop: int = 30) -> list[str]:
    return ["-c:v", "h264_vaapi", "-qp", str(qp), "-g", str(gop), "-keyint_min", str(gop)]
```

Notes:
- **Keep the x264 path** as the fallback, and select it automatically when `vaapi_ok()` is false.
- **Keep the bt709 tags.** The `-colorspace` and `-color_*` args still apply with VAAPI.
- **Expect bigger files.** At equal quality the Haswell encoder makes files about 1.4x (qp 24) to 2x (qp 16-20) the size of x264. That's fine for YouTube uploads and intermediates.
- **Haswell encode has no B-frames by default.** That's fine, but don't pass x264-only options (`-x264-params`, `-preset`, `-crf`, `-tune`) to h264_vaapi.
- **Hardware decode for analysis-only passes:** `-hwaccel vaapi -hwaccel_device /dev/dri/renderD129 -hwaccel_output_format vaapi`, then `scale_vaapi=w=W:h=H,hwdownload,format=nv12` before any CPU filter.

### Quality check (use for every encoder switch)

```bash
# NEW and REF must have the same frame count and resolution
ffmpeg -hide_banner -nostats -i NEW.mp4 -i REF.mp4 -lavfi "[0:v][1:v]libvmaf=n_threads=3" -f null - 2>&1 | rg VMAF
ffmpeg -hide_banner -nostats -i NEW.mp4 -i REF.mp4 -lavfi "[0:v][1:v]ssim" -f null - 2>&1 | rg SSIM
ffprobe -v error -count_frames -select_streams v:0 -show_entries stream=nb_read_frames -of csv=p=0 NEW.mp4
```

Target VMAF ≥ 95 against the x264 output. If it falls short, lower the qp by 2 and re-check. For the B-roll, `python3 broll_kit/scripts/tools.py compare NEW.mp4 REF.mp4` also exists.

## Benchmark commands

Run each before and after a change, pinned like heavy jobs: `taskset -c 1-3`. Busy machines skew timings by up to 2x, so run back to back and compare ratios, not absolute seconds.

```bash
mkdir -p /tmp/perfbench && cd /tmp/perfbench
# synthetic 1080p sources (busy content, so encoders work for real)
ffmpeg -y -v error -f lavfi -i testsrc2=size=1920x1080:rate=30 -f lavfi -i sine=f=220:sample_rate=48000 -t 60 -c:v libx264 -preset ultrafast -crf 18 -g 120 -c:a aac -shortest src60.mp4
ffmpeg -y -v error -f lavfi -i "sine=f=200:sample_rate=48000,volume=0.3" -t 1200 -ac 1 -c:a pcm_s24le speech20m.wav

# the hero benchmark from the report (20 s, 1080p30)
time ffmpeg -v error -vaapi_device /dev/dri/renderD129 -f lavfi -i testsrc2=size=1920x1080:rate=30 -t 20 -vf format=nv12,hwupload -c:v h264_vaapi -qp 20 -y v.mp4            # 4.3 s
time ffmpeg -v error -f lavfi -i testsrc2=size=1920x1080:rate=30 -t 20 -c:v libx264 -preset veryfast -crf 20 -threads 3 -y x.mp4                                     # 8.2 s
time ffmpeg -v error -f lavfi -i testsrc2=size=1920x1080:rate=30 -t 20 -c:v libx264 -preset medium -crf 20 -threads 3 -y m.mp4                                       # 15.6 s

# decode cost: CPU vs VAAPI (B6 / B9)
time ffmpeg -v error -i src60.mp4 -an -vf scale=192:108 -f null -                                                                                                      # ~7.7 s
time ffmpeg -v error -hwaccel vaapi -hwaccel_device /dev/dri/renderD129 -hwaccel_output_format vaapi -i src60.mp4 -an -vf "scale_vaapi=w=192:h=108,hwdownload,format=nv12" -f null -   # ~2.9 s

# loudness: with and without video decode (B5)
time ffmpeg -nostats -i src60.mp4 -af ebur128=peak=true -f null -        # ~6 s
time ffmpeg -nostats -i src60.mp4 -vn -af ebur128=peak=true -f null -    # ~0.4 s

# loudnorm vs measure-then-gain (V7)
time ffmpeg -v error -i speech20m.wav -af loudnorm=I=-16:TP=-1.5:LRA=11 -ar 48000 -c:a pcm_s24le -y ln.wav   # ~27 s
```

For pipeline-level timing, the pipeline's own step summary prints durations. Run it on a short real-looking test project copied into `/tmp`, never on a project in `~/Videos`.

---

# Issues

Each issue lists: the files, the problem, the fix, how to verify it, any dependencies, and whether it needs Hassan's sign-off.

## Long videos (`projects/pipeline`, `audio_processing`, `video_editing`)

### V1. The local export compresses on the CPU instead of the iGPU
- **Files:** `projects/pipeline/ffmpeg.py:13-16` (`X264_ARGS`), `projects/pipeline/steps/raw.py:289-313` (`build_cmd`), `raw.py:337-345` (the local path), `projects/pipeline/cli.py:62` (`--encoder` choices).
- **Problem:** `--encoder local` always uses libx264 veryfast CRF 20 with `-threads 0`, which runs on all 4 cores outside `heavy.sh`. In the audit's measurement of the real Step 4 graph (60 s source, 29.4 s output), x264 took 9.6 s, VAAPI encode with software decode took 5.6 s, and with hardware decode too it took 5.0 s. It produced the correct frame count (882).
- **Fix:**
  1. Add `"vaapi"` to the `--encoder` choices.
  2. The graph is `[0:v]{video_filter},split=2[v_enc][v_qc];[v_qc]{INLINE_QC_FILTER}[v_qc_out]` (`raw.py:298`). For VAAPI with software decode, change the encode branch to `split=2[v_pre][v_qc];[v_pre]format=nv12,hwupload[v_enc]`, add `-vaapi_device /dev/dri/renderD129` to the input args, and use `vaapi_video_args(qp=23)` instead of `X264_ARGS`. Add `BT709_TAGS` (`raw.py:52`) too.
  3. Optional full-hardware version: inputs `-hwaccel vaapi -hwaccel_device … -hwaccel_output_format vaapi`. The `fps`/`select`/`setpts` filters need software frames, so measure first. The cut uses `select`, and software decode plus hwupload is the simple safe path. Only the downscale branch would become `scale_vaapi=1920:1080`.
  4. Fall back to x264 when `vaapi_ok()` is false.
- **Verify:**
  - Frame count matches the x264 output.
  - `blackdetect` lines are still parsed by `VideoQCCollector`.
  - VMAF ≥ 95 against the x264 output on a real-looking clip.
  - The A/V duration matches (`ffprobe` on both streams).
  - Time it with the pipeline on a copied test project.
- **Depends on:** the helper.
- **Needs Hassan's sign-off:** yes, before it becomes the default (that's V2). Bigger files and a quality check on a real recording.

### V2. Colab is the default encoder
- **Files:** `projects/pipeline/cli.py:62` (`default="colab"`), `projects/pipeline/colab.py:211` (whole-raw upload at start), `colab.py:454` (`wait_ready()` blocks Step 4).
- **Problem:** the raw upload is bound by the home uplink. A 2 GB raw at 20 Mbps is about 13 min, plus about 2 min of VM start and download (an estimate). A local VAAPI encode is probably a few minutes.
- **Fix:** make `vaapi` the default once V1 lands, and auto-use Colab only for `--relight`, which needs the T4. Keep `--encoder colab` available. Optional: auto-pick by comparing the raw size divided by the measured upload rate against an estimated local encode time.
- **Verify:** `phantom` pipeline `--help` shows the new default. Do a dry pipeline run on a copied test project and confirm Colab is not started without `--relight`.
- **Depends on:** V1.
- **Needs Hassan's sign-off:** yes. It changes the default behaviour.

### V3. The Colab upload includes cut material
- **Files:** `projects/pipeline/colab.py:211`, `projects/pipeline/steps/raw.py:55-64` (`_detect_speech`).
- **Problem:** the keep-list is known seconds into the run (Silero takes about 1.6 s per 5 min of audio), but the whole raw is uploaded.
- **Fix:**
  - Simple version: drop only `cuts.txt` ranges longer than about 8 s, using a `-c copy` keyframe-aligned pre-cut.
  - Full version: run `_detect_speech` before starting the upload, then stream-copy the GOP-aligned spans that cover the kept intervals (with 4 s padding) into one file. Upload that file, and shift the `select` expression by each span's new offset.
- **Verify:** the encoded `final.mp4` is identical in duration and frame count to the unoptimised Colab path. Spot-check that A/V sync at three cut points is unchanged.
- **Depends on:** none. Skip it if V2 makes Colab rare.
- **Needs Hassan's sign-off:** no, but confirm with him that it's still wanted after V2.

### V4. Metadata transcription waits for the export
- **Files:** `projects/pipeline/steps/metadata.py:15` (`transcribe_to(ctx, ctx.outputs.final, trimmed_srt)`), `projects/pipeline/steps/__init__.py:59-64` (the METADATA_STEP definition: `background=True, affected_by=(2,)`, placed after ENCODE_STEP).
- **Problem:** the final's audio is `processed-audio.wav`, mapped as-is (`raw.py:285`) or mixed with BGM, and cut with the same `-t duration`. So the cleaned WAV has the same timeline, and transcription doesn't need to wait for the encode.
- **Fix:**
  1. Transcribe `ctx.outputs.processed_audio` instead of `final`.
  2. Move the step's position, or its start trigger, so it begins right after Step 3: `affected_by=(2, 3)`.
  3. `REPETITION_STEP` already `waits_for=(METADATA_STEP,)`. Check that the runner (`projects/pipeline/runner.py`) can start a background step before the encode, and read how `background` and `waits_for` are scheduled there first.
  4. If the auto-metadata LLM calls need `final.mp4` (for example its duration), pass the planned duration instead.
- **Verify:** the `trimmed.srt` timestamps match a transcription of `final.mp4` within about 50 ms at the start, middle and end. Metadata is still produced. The pipeline's step timings show it overlapping Step 4.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### V5. The audio review could overlap the encode
- **Files:** `projects/pipeline/steps/review.py:55-63` (the audio part of `review`), `projects/pipeline/steps/__init__.py:65-69` (REVIEW_STEP).
- **Problem:** PANNs only reads `processed-audio.wav`. During a Colab or VAAPI encode the CPU is mostly idle. The code says a 3:48 video infers in about 13 s, so roughly 50 s for 15 min.
- **Fix:** split the audio review into its own background step after Step 3, run only when the encoder is Colab or VAAPI. Keep the video-inspector part and the `step_data["review"]` flags record in REVIEW_STEP, merging the audio flags from the new step. Under x264 keep today's order, because it would fight the encoder for CPU.
- **Verify:** the same audio flags come out as before on a test project. Skip and restore (`restore_review`) still work. The step timings show the overlap.
- **Depends on:** V1 or V2 to matter.
- **Needs Hassan's sign-off:** no.

### V6. Step 1 transcribes the uncut raw, and nothing reads it
- **Files:** `projects/pipeline/steps/__init__.py:30-35` (step 1), `projects/pipeline/steps/transcribe.py:36`, `metadata/utils.py:151` (the only reader: a `*.srt` glob fallback when `trimmed.srt` is missing).
- **Problem:** it wastes an audio extraction, a FLAC encode and a silencedetect pass on long files, and uses Groq quota, which raises the odds of 429 sleeps in the transcription that matters (`video_editing/transcribe_cloud.py:213-217`).
- **Fix:** make Step 1 opt-in with `--raw-captions`, or remove it. Before removing it, run `rg -n '\.srt|srt_1word|outputs\.srt' --type py` and check the organize-recordings skill and `broll_kit` for readers of `<stem>.srt` or `<stem>-1word.srt`. The audit found none apart from `metadata/utils.py:151`.
- **Verify:** the pipeline runs end to end on a test project with no step 1, and metadata still finds `trimmed.srt`.
- **Depends on:** none.
- **Needs Hassan's sign-off:** yes, briefly: confirm he never uses the raw `.srt` by hand.

### V7. loudnorm is the slow way to level volume
- **Files:** `audio_processing/process_audio.sh:82` (`LOUDNORM="loudnorm=I=-16:TP=-1.5:LRA=11"`), `process_audio.sh:124-126`.
- **Problem:** dynamic loudnorm upsamples to 192 kHz internally and runs on one core. It took 27 s per 20 min of audio, against 1.3 s for an ebur128 measurement plus 1.2 s for volume and alimiter.
- **Fix:** two passes.
  1. `ffmpeg -i in.wav -af ebur128=framelog=quiet -f null -`, then parse `I:` from the summary.
  2. Apply `-af "volume=$(( -16 - I ))dB,alimiter=limit=0.84:level=false"`. 0.84 is about -1.5 dBTP. Use `bc` or python for the float maths.

  This drops loudnorm's dynamic range shaping (LRA=11).
- **Verify:** the output's integrated loudness is within ±0.5 LU of -16, and the true peak is ≤ -1.4 dBTP (`ebur128=peak=true`). Make the A/B pair on a real recording's `processed-audio.wav`.
- **Depends on:** none.
- **Needs Hassan's sign-off:** **yes, it changes how videos sound.** Add it behind `PHANTOM_FAST_LOUDNESS=1` and give him the A/B pair to listen to.

### V8. The audio goes to Colab as 24-bit WAV
- **Files:** `projects/pipeline/colab.py:454-461` (the `extra_inputs` upload loop), `audio_processing/process_audio.sh:125`.
- **Problem:** 24-bit 48 kHz mono is about 8.6 MB per minute. It ends up as AAC anyway.
- **Fix:** in the upload loop, convert `.wav` extras to `.flac` before uploading: `ffmpeg -i x.wav -c:a flac -sample_fmt s16 x.flac`. Point the remote command's input path at the FLAC through the existing `paths` mapping.
- **Verify:** the remote command line references `.flac`. The output's audio duration is unchanged.
- **Depends on:** none. It only matters while Colab is used.
- **Needs Hassan's sign-off:** no.

### V9. trim-silences spawns one encode per interval
- **Files:** `video_editing/trim_silences.py:138-176`.
- **Problem:** a new ffmpeg per interval, each with a keyframe seek-back (OBS uses a 4 s GOP), x264 startup and lookahead flush, then a concat and an AAC encode. Measured 20.4 s against 9.6 s single-pass for 42 intervals on a 60 s clip.
- **Fix:** reuse the pipeline's approach from `raw.py:258-261` and `_select_expr`. Use one `fps=30,select='…',setpts=N/30/TB` video chain plus `aselect='…',asetpts=N/SR/TB` (or `asetnsamples` plus `aselect`) for audio over the intervals from `get_silence_trim_expressions`, in a single encode. Optionally use the VAAPI helper.
- **Verify:** the output duration equals the sum of the intervals (±1 frame), and A/V sync at the last interval is under 40 ms. Time it against the old version on `src60.mp4` with silences added.
- **Depends on:** none (VAAPI optional).
- **Needs Hassan's sign-off:** no.

### V10. DeepFilterNet restarts every 20 s of audio
- **Files:** `audio_processing/noise_reduction.sh:98` (`CORES=$(nproc …)`), `noise_reduction.sh:123` (`CHUNK_LEN=20`).
- **Problem:** about 0.5-0.6 s of startup per chunk against 5.3 s of work. Also, `CORES=4` ignores the 3-core rule.
- **Fix:** `CHUNK_LEN=60` and `CORES=$(( $(nproc) > 3 ? 3 : $(nproc) ))`. Optionally use input `-ss`/`-t` instead of `atrim` (a negligible gain).
- **Verify:** the output WAV duration is identical, and there's no audible seam at a chunk boundary. Diff the RMS around 60 s against the old output.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### V11. The Colab download waits for the whole remote encode
- **Files:** `projects/pipeline/colab.py:472-473`, `projects/pipeline/steps/raw.py:313` (`+faststart`).
- **Fix:** fragmented MP4 (`-movflags frag_keyframe+empty_moov+default_base_moof`) to a pipe, then a local `-c copy -movflags +faststart` remux. Colab allows one ssh connection per runtime, so this needs care.
- **Recommendation:** don't do it unless Colab stays the default after V2.
- **Needs Hassan's sign-off:** confirm it's still wanted.

### V12. Caption burn-in re-encodes audio, and burn-in and downscale skip the iGPU
- **Files:** `video_editing/auto_caption.py:241-250`, `video_editing/downscale.py:61-73`.
- **Fix:**
  - auto_caption: add `-c:a copy`, append `,format=nv12,hwupload` to the `subtitles=` filter, and add the VAAPI input and video args (qp 23).
  - downscale: `-hwaccel vaapi -hwaccel_device … -hwaccel_output_format vaapi -vf scale_vaapi=1920:1080 -c:v h264_vaapi -qp 23`.
  - Keep the x264 fallback in both.
- **Verify:** the captions render identically (compare one frame visually), the audio stream is bit-identical (`ffmpeg -i x -map 0:a -f md5 -`), and VMAF ≥ 95.
- **Depends on:** the helper.
- **Needs Hassan's sign-off:** no. It's the same quality rule as V1.

### V13. Long audio gets an extra silencedetect pass before chunking
- **Files:** `video_editing/transcribe_cloud.py:93-168`.
- **Fix:** when called from the pipeline, pass the known speech intervals in as cut points. Alternatively, upload about 32 kbps Opus/ogg, which Groq accepts, so files rarely exceed the size limit.
- **Verify:** the transcripts are unchanged on a long test file, and the chunk count drops.
- **Depends on:** mostly moot after V6.
- **Needs Hassan's sign-off:** no.

## B-roll and Shorts (`broll_kit`, `shorts`)

Context: `excalidraw-broll/render.md:20` says a 7-min film at 86% B-roll takes about 14.5 min. Chrome takes about 9 min, assemble about 4.7 min and QC about 1.5 min. All of it runs through `heavy.sh`.

### B1. Assemble encodes with x264
- **Files:** `broll_kit/scripts/plumbing/assemble.py:25-29` (`X264`: veryfast, CRF 15, aq-mode 3, bt709 tags, and `FFMPEG_THREADS` caps), `assemble.py:162` (the command: `-/filter_complex renders/assemble-graph.txt -map [vout] … + X264`), `assemble.py:153` (the last `[vout]` line).
- **Problem:** about 75% of assemble's time is the encode. Measured on 20 s of busy 1080p with an overlay: filters only 2.3 s, x264 9.2 s, h264_vaapi qp18 4.2 s.
- **Fix:**
  1. Append `,format=nv12,hwupload` to the `[vout]` line at `assemble.py:153`, before `[vout]`.
  2. Prepend `-vaapi_device /dev/dri/renderD129` to the inputs.
  3. Replace `X264` with `['-c:v','h264_vaapi','-qp','16','-g','30','-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709']`.
  4. Fall back to `X264` when the device is missing or `BROLL_X264=1` is set.
- **Verify:** run `RENDER_SPAN` (a short test render, see `render.sh` and `render.md`) on an existing B-roll project copied to `/tmp`. Then `tools.py compare`, VMAF ≥ 95 against the x264 cut, and an identical frame count. QC (`qc.py`) still passes.
- **Depends on:** the helper (or a bash or inline equivalent).
- **Needs Hassan's sign-off:** yes, before it becomes the default. Show him one frame comparison.

### B2. HyperFrames encodes its throwaway intermediate with preset "fast"
- **Files:** `broll_kit/lib.sh:26` (`--quality delivery --crf "$3"`). It's called from `broll_kit/render.sh` and `broll_kit/shorts/render.sh`.
- **Problem:** in HyperFrames, `delivery` maps to `high`, which is x264 `preset fast`. `--crf` overrides only the CRF (see `broll_kit/node/node_modules/hyperframes/dist/chunk-*.js`). `packed.mp4` and `broll.mp4` are always re-encoded downstream. Measured on 20 s of 1080p: fast CRF 12 took 10.1 s, ultrafast CRF 12 took 4.8 s. This encode shares the CPU quota with Chrome capture.
- **Fix:** `--quality draft --crf "$3"`. First confirm that `draft` is ultrafast and that `--crf` still applies, by reading the HyperFrames quality-preset map; search the dist for `ultrafast`. HyperFrames' `--gpu` hardcodes `/dev/dri/renderD128`, which is wrong on this machine, so don't use it unless you patch that.
- **Verify:** a `RENDER_SPAN` render of the same span takes less Chrome-stage time (`research/render.log` timings). After assemble, the final's VMAF against the old final is ≥ 97, because CRF 12 ultrafast is still near-lossless.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### B3. Stage-A Shorts are fully encoded, then discarded
- **Files:** `shorts/make.py:722-730` (the libx264 medium encode), the QC decode after it, `broll_kit/shorts/setup.py` (it reads only `meta.json`), and the flow in `.claude/skills/shorts-broll/SKILL.md` and `.claude/skills/repurpose-shorts/SKILL.md`.
- **Problem:** finalize and repurpose run `phantom shorts make` (encode, QC), then build B-roll, then recompose with `broll_kit/shorts/finish.sh`. The first `short.mp4` is thrown away. Stage A also runs outside `heavy.sh`, on all cores.
- **Fix:** add `--cut-only` to `phantom shorts make`. It writes `meta.json` (segments, word_starts and whatever `setup.py` reads) and skips the encode, the QC and the face work not needed for meta. Use it in both skill files where stage A precedes B-roll. Keep the default behaviour for Shorts that get no B-roll.
- **Verify:** `meta.json` from `--cut-only` is byte-identical to the one from a full run of the same clip. The B-roll flow still works end to end on one test Short.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no (it changes the skill flow, so mention it).

### B4. The final Short encode uses libx264 medium
- **Files:** `shorts/make.py:726`.
- **Fix:** keep the subtitles and lanczos filters, append `format=nv12,hwupload` to the final video label in `filters`, add the VAAPI input arg, and use `-c:v h264_vaapi -qp 18`. Keep the x264 fallback.
- **Verify:** caption edges look clean (compare one frame visually at 100%), VMAF ≥ 95, and `shorts/qc.py` passes.
- **Depends on:** the helper.
- **Needs Hassan's sign-off:** yes. Show him one frame comparison, because caption sharpness matters on Shorts.

### B5. The loudness check decodes the video
- **Files:** `broll_kit/render.sh:90`.
- **Fix:** add `-vn` after `-i "$OUT"`. Better still, merge it into the QC decode (B6): a combined `-af ebur128 -vf …signalstats` run measured 5.2 s against 7.4 + 0.4 s separately.
- **Verify:** the printed `I:` and `Peak:` values are identical with and without `-vn` on a test file.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### B6. QC decodes on the CPU
- **Files:** `broll_kit/scripts/plumbing/qc.py:25-30` (`scan`: `scale=192:108,freezedetect,signalstats`), `qc.py:52` (the face freeze scan), `shorts/face.py:48-51`, `shorts/make.py:308` (`find_jumps`), `shorts/qc.py`.
- **Problem:** every analysis decode downsizes straight away, so hardware decode loses nothing. Measured on 60 s of 1080p: 7.7 s on the CPU against 2.9 s on VAAPI.
- **Fix:** prefix `-hwaccel vaapi -hwaccel_device /dev/dri/renderD129 -hwaccel_output_format vaapi` and replace `scale=W:H` with `scale_vaapi=w=W:h=H,hwdownload,format=nv12`. In `face.py` add `,format=gray` after it as today. Fall back to the CPU command if the hwaccel run fails (non-zero exit).
- **Verify:** QC verdicts are identical on a known-good cut and a known-bad one; inject black frames to make the bad one. YAVG values are within ±1, and freeze intervals within ±1 frame. The `DARK` and freezedetect thresholds may need re-tuning; the latest commit (`7bbecb6`, "Don't fail QC when the sitter holds still") touched this logic, so read it first.
- **Depends on:** the helper (device detection).
- **Needs Hassan's sign-off:** no, unless the thresholds change.

### B7. No per-window render cache
- **Files:** `broll_kit/render.sh:70` (`REUSE_PACKED` only on an exact length match), `broll_kit/lib.sh:26` (`hf_render`), `broll_kit/scripts/build.py` (writes `render-plan.json` with `windows`), `broll_kit/scripts/plumbing/core.py` (`write_packed`), `broll_kit/scripts/plumbing/assemble.py` (places windows by offset), `broll_kit/shorts/finish.sh:24-27` (mtime staleness over `INPUTS`, which includes `research/storyboard.md`).
- **Problem:** a one-scene fix re-renders every window, about 9 min for a 7-min film. For Shorts, editing `storyboard.md`, which the skill tells agents to do, marks the render stale.
- **Fix (long-form):**
  1. For each window in `render-plan.json`, compute sha1 over: the window's host HTML, the `compositions/sXX.html` it references, the bytes of the assets it references, the kit's git rev (`git -C broll_kit rev-parse HEAD` or a hash of `broll_kit/scripts`), and the HyperFrames version.
  2. Render only the missing windows to `renders/win/<sha1>.mp4`. Each is a separate `hf_render` of a single-window packed HTML, or one batch render of the missing windows split afterwards.
  3. Concat them in window order with the concat demuxer and `-c copy` into `packed.mp4`. The encode settings are identical, so the concat is safe.
  4. Keep `REUSE_PACKED` working.
- **Fix (Shorts):** replace the mtime `stale()` with a hash of `render.html` plus `compositions/*` plus the scripts, stored next to the output, and drop `research/storyboard.md` from `INPUTS`.
- **Verify:**
  - A full render with the cache produces a `packed.mp4` with the same frame count as before, and VMAF ≥ 99 against the uncached one.
  - Edit one scene and re-render: only that window renders (check `render.log`).
  - For Shorts, touching `storyboard.md` no longer triggers a render.
- **Depends on:** do B2 first, so cached windows use the fast preset.
- **Needs Hassan's sign-off:** no, but it's the largest change. Keep it in its own commit or PR and tell him.

### B8. A Short's B-roll render draws face-only beats
- **Files:** `broll_kit/shorts/build.py:88` (`core.write_packed('render.html', [[0.0, round(TOTAL, 3), 0.0]], '', TOTAL)`). Consumers are in `shorts/make.py` around `grid()` (search for `broll` and `grid(`).
- **Fix:** build the windows list from the non-face beats (as long-form does in `broll_kit/scripts/build.py`), store the offsets in `render-plan.json`, and map times through them where `make.py` reads `broll.mp4`.
- **Verify:** the composed `short.mp4` is visually identical to before at 5 sampled times, including the beat boundaries. The Chrome-stage time drops.
- **Depends on:** none. It pairs well with B7's Shorts part.
- **Needs Hassan's sign-off:** no.

### B9. Assemble decodes face.mp4 under fully covered B-roll
- **Files:** `broll_kit/scripts/plumbing/assemble.py` (graph built around lines 100-162; the base is `assets/video/face.mp4`, `FACE` at line 20).
- **Fix:**
  - Easy: add `-hwaccel vaapi -hwaccel_device … -hwaccel_output_format vaapi` to the face and packed inputs, with `hwdownload,format=nv12` before the CPU overlay filters. This must coexist with B1's hwupload at the end.
  - Fuller: build the base as a concat of face trims (gaps only) and packed trims (windows) instead of overlaying every window on a full face decode.
- **Verify:** VMAF ≥ 99 against the current assemble output, with the same frame count.
- **Depends on:** B1 (to share VAAPI setup).
- **Needs Hassan's sign-off:** no.

### B10. Screenshot capture uses fixed waits, one page at a time
- **Files:** `broll_kit/scripts/plumbing/shoot.py:45` (`WAIT=4500`), `shoot.py:76` (`wait_for_timeout(WAIT)`), `shoot.py:271` (`main`: the per-target loop with a new context each time).
- **Fix:**
  1. `await p.wait_for_load_state('networkidle', timeout=WAIT)` (catch the timeout), then `await p.evaluate('document.fonts.ready')`, then `wait_for_timeout(400)`.
  2. Run the targets with `asyncio.gather` under `asyncio.Semaphore(3)` on the one browser.
  3. Keep the consent-click logic per page.
- **Verify:** shoot a 5-target `targets.json` of public pages to `/tmp`. The PNGs and box JSON match the old ones (allow pixel noise), and the wall time drops.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### B11. The layout check re-probes every scene
- **Files:** `broll_kit/scripts/plumbing/layout.py:207-216` (the loop over `scene-list.txt`), `broll_kit/scripts/tools.py:151-188` (`check_all`: build, layout, then `snap.sh`, which builds again; snap is called at about line 188).
- **Fix:** cache the per-scene findings in `research/.layout-cache.json`, keyed by the sha1 of `compositions/sXX.html` plus `canvas.json` plus `layout.py`. Add a `--no-build` option to `snap.sh` and pass it from `check_all`.
- **Verify:** the second `check` run with no edits skips every scene and prints the same findings. Editing one scene re-probes only that scene.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### B12. Face detection and jump search are redone on every recompose
- **Files:** `shorts/make.py:308` (`find_jumps`), `make.py:355-366` (the calls), `make.py:659` (`detect_face`), `shorts/face.py`.
- **Fix:** memoise both functions to `<clip_dir>/.analysis-cache.json`, keyed by `(abs path, size, mtime_ns, a, z, function version)`.
- **Verify:** the second compose of the same Short makes no ffmpeg calls for them (log or strace), and gives identical output.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### B13. Slow presets on temporary clips
- **Files:** `broll_kit/scripts/plumbing/record.py:108` (`-preset slow -crf 16`), `broll_kit/setup.sh:46` (the background face.mp4 re-encode, `-preset medium -crf 15`, used only when `final.mp4` keyframes are more than 1.05 s apart).
- **Fix:** record.py: `-preset veryfast -crf 14`. setup.sh: `h264_vaapi -qp 14 -g 30` with `format=nv12,hwupload`, or x264 veryfast as the fallback.
- **Verify:** the outputs decode and the frame counts match. VMAF ≥ 97.
- **Depends on:** the helper for the setup.sh part.
- **Needs Hassan's sign-off:** no.

## Publishing and data

### P1. Shorts are linked one by one between uploads, and Chrome starts per try
- **Files:** `shorts/post.py:489-504` (the `for s in queue:` loop: upload, then finish, then link), `post.py:60-61` (`LINK_TRIES=8`, `LINK_WAIT=15`), `post.py:243-265` (`link_related`), `youtube_api/studio/related.py:26-89` (`_set` launches headless Chrome through `ensure_chrome_cdp` if it isn't running, closes it in `finally`, and is wrapped in `asyncio.run` per call).
- **Fix:**
  1. Phase 1: upload every Short, write the meta and sheet row as now, and record the links still pending.
  2. Phase 2: one `async` function that starts or attaches Chrome once and links each pending Short in its own tab, retrying failures with backoff.
  3. Refactor `related.py` to expose `async def set_related_many(pairs)`, keeping `set_related_video` as a wrapper.
  4. Make sure an interrupted run can resume the pending links (store a `linked: false` flag in meta).
- **Verify:** with the upload and Studio calls mocked, the order of operations is: all uploads, then all links. Chrome launches once. A failed link is retried and reported. Test for real only with Hassan's go-ahead, because it posts.
- **Depends on:** none.
- **Needs Hassan's sign-off:** yes, for the first live run.

### P2. Post-upload posts run one after another
- **Files:** `youtube_api/upload_video.py:742-767` (the `steps` list and the `subprocess.run` loop at about line 762).
- **Fix:** start each step with `subprocess.Popen` (keep `PYTHONUNBUFFERED=1`). Prefix each line of output with the step name using a reader thread per process, or capture the output and print it per step when done. Wait for all of them, then report success or failure per step as today. X and Substack share the CDP Chrome through separate tabs (`scraper_page`), which is safe. The email is a pure API call.
- **Verify:** with the commands replaced by `sleep 3; echo ok` stubs, the total takes about 3 s, not about 9 s, and a failing stub is reported while the others still complete. Don't run it for real without his go-ahead.
- **Depends on:** none.
- **Needs Hassan's sign-off:** yes, for the first live run.

### P3. Fixed 30 s sleep between embedding batches
- **Files:** `metadata/recommendations/embed_my_videos.py:37` (`DEFAULT_DELAY_SECONDS = 30.0`), its batch size constant (search `DEFAULT_BATCH_SIZE`), the sleep in `generate_video_embeddings` (about lines 252-254), 429 handling with `Retry-After` at about lines 122-132, and `review/repetition_review.py:234-240` (`embed_texts`).
- **Fix:** `DEFAULT_DELAY_SECONDS = 0` and `DEFAULT_BATCH_SIZE = 100`, the `batchEmbedContents` maximum. Confirm the 429 path still sleeps on `Retry-After`.
- **Verify:** unit-test with a mocked session that returns 429 then 200: it waits the `Retry-After` value, then succeeds. Running `--help` still works.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### P4. Outlier summaries are never cached
- **Files:** `ideas/generate_from_outlier.py:45-63` (`get_or_create_summary` always calls `summarize_video`), `ideas/summarize_video.py:157-198`, `metadata/recommendations/summarize_my_channel.py:66-84`.
- **Fix:**
  1. Cache `{transcript, summary, takeaways}` as JSON in `~/.cache/phantom/summaries/<video_id>.json`, with the summary and takeaways keyed by model.
  2. On a hit, skip the download, transcription and LLM call.
  3. Add `--fresh` to bypass the cache.
  4. Reuse the cached transcript in `summarize_my_channel`.
  5. Optional: try `yt-dlp --write-auto-subs --skip-download --sub-format vtt` before downloading the audio.
- **Verify:** with `summarize_video` mocked, the second call doesn't invoke it. `--fresh` does invoke it.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### P5. Shorts sync re-reads the sheet per project
- **Files:** `shorts/sheet.py:230-238` (`sync_project` calls `ensure_headers` and `read_rows`), `sheet.py:328-344` (the `main` loop), plus the helpers at about lines 95-132.
- **Fix:** read the headers and rows once in `main`, and pass them into `sync_project`, which returns its cell edits and new rows instead of writing. Then send one `values.batchUpdate` for the edits and one `values.append` for the new rows. Keep `--dry-run` working.
- **Verify:** `--dry-run` across several projects prints the same planned changes as before. Count the API calls with a mocked service.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no. Test writes against the real sheet only with dry-run.

### P6. Studio requests open a new TLS connection each time
- **Files:** `youtube_api/studio/session.py:280-285` (`urllib.request.urlopen` per `_post`), `session.py:111-125` (`_update_cookies` takes `_file_lock()` and re-reads the session file on every response).
- **Fix:** one `requests.Session` per `StudioSession`, with an `HTTPAdapter(pool_maxsize=16)`. Compare the Set-Cookie values in memory and only take the lock and write when something changed.
- **Verify:** `phantom studio` read-only commands return the same data, for example the summary for one video, run before and after and diffed. Studio calls are free, so they're OK to run.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### P7. Studio dump runs per-video work only after every report finishes
- **Files:** `youtube_api/studio/cli.py:270-312` (`run_all` twice).
- **Fix:** use one `ThreadPoolExecutor`, and submit the per-video tasks from a `content_all` done-callback or an `as_completed` loop.
- **Verify:** the dump output files are identical (same set, same contents modulo timestamps), and the wall time is the same or shorter.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### P8. X profile lookups use fixed sleeps
- **Files:** `twitter/growth_spy.py:142` (3500 ms after load), `growth_spy.py:173` (1500 ms between handles), `twitter/feed.py:196` (4000 ms).
- **Fix:** for profile-only collection (`max_posts == 0`), wrap the `goto` in `async with page.expect_response(lambda r: "/UserByScreenName" in r.url, timeout=15000)` and drop the 3.5 s wait. Replace the 1.5 s wait with a random 300-800 ms. Leave the feed scrolling waits alone unless they can wait on the timeline responses.
- **Verify:** `phantom research x spy profile <2 handles>` (read-only) returns the same fields, faster.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### P9. Substack note posting visits the profile before and after
- **Files:** `substack/post_note.py:80-117` (`_own_notes` and the after-polling), `post_note.py:151-165` (`_publish_note`: home, then profile, then home).
- **Fix:** wrap the publish click in `page.expect_response` matching the note-creation POST, and read the note id or URL from its JSON. Drop the before-snapshot and the after-polling, but keep them as the fallback if the response isn't matched.
- **Verify:** this can only be fully tested with a live post, so get Hassan's go-ahead, or post as part of a real upload he's doing anyway. Find the endpoint first by logging responses on a manual compose without posting.
- **Depends on:** none.
- **Needs Hassan's sign-off:** yes (live post).

### P10. `ideas from-x` reads the feed and Studio in sequence
- **Files:** `ideas/from_x.py:121-124`.
- **Fix:** start `channel_context()` in a `ThreadPoolExecutor` future before `asyncio.run(scrape_feed(...))`, and take `.result()` after.
- **Verify:** the output is unchanged and it's faster. It's read-only apart from the LLM call, so mock `ask_*` when testing.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### P11. The thumbnail check is serial and re-hashes local files
- **Files:** `youtube_api/performance_check.py:171-217`.
- **Fix:** fetch the live thumbnails with `ThreadPoolExecutor(4).map(_download_image, urls)`. Cache the local thumbnail hashes in a JSON file keyed by `(path, mtime_ns, size)`.
- **Verify:** the same repackaged and not-repackaged verdicts on the current projects (it's read-only).
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

### P12. 25 MB upload chunks
- **Files:** `youtube_api/upload_video.py:56` (`CHUNK_SIZE`), with the upload loop at about lines 452-476 (`next_chunk_with_retry`).
- **Fix:** `CHUNK_SIZE = 128 * 1024 * 1024`. It must be a multiple of 256 KiB. Make sure the progress output still updates, even if less often.
- **Verify:** an import check, plus the arithmetic `CHUNK_SIZE % (256*1024) == 0`. The real effect shows on the next real upload.
- **Depends on:** none.
- **Needs Hassan's sign-off:** no.

## Things not to "fix"

These were checked and are already efficient. Don't rewrite them:

- Step 4's single-pass cut, mux and blackdetect.
- `face.mp4` stream-copy.
- Captions burned in through libass.
- Sampled face detection.
- `progress.py`'s incremental reads.
- The rough.js bridge.
- Embedding incrementality.
- Batched YouTube and Sheets calls.
- `meta create`'s parallel LLM calls.
- The `heavy.sh` limits.
