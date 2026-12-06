# 🔍 Video Quality Review & Inspection

The **Review** module provides quality control (QC) tools to inspect video files before publishing. It has three commands:

* `phantom edit inspect-video`: scans a video for black screens and frozen frames, and reports its aspect ratio and resolution.
* `phantom edit review-audio`: finds unwanted noises (coughs, throat clearing, sighs, mic thumps, clicks).
* `phantom edit review-repetition`: finds passages where the video repeats itself, from its captions.

`phantom projects process` runs all three automatically (unless `--skip-review`).

---

## 🚀 Quick Start

Run the quality check on a video file:

```bash
phantom edit inspect-video /path/to/video.mp4
```

---

## 🛠️ How It Works

The script executes under-the-hood checks using **ffprobe** and **ffmpeg** (Epic MPEGs) filters to analyze video signals:

1. **Metadata Inspection**: Reads raw resolution, sample aspect ratio (SAR), display aspect ratio (DAR), exact duration, and average frame rate. If display aspect ratio is missing, it computes the ratio dynamically from width and height.
2. **Black Screen Detection (`blackdetect`)**: Scans for contiguous periods of black or near-black frames.
3. **Freeze Frame Detection (`freezedetect`)**: Scans for segments where video frames become completely static or frozen.

Any detected issues are logged live to the console with the exact timestamps in `HH:MM:SS.mmm` format, making it easy to hop into your editor and fix the sequence.

---

## 📋 Command Arguments

`inspect-video` accepts several options to customize filter thresholds:

| Option | Short | Type | Default | Description |
| :--- | :--- | :--- | :--- | :--- |
| `video_path` | | Positional | | Path to the video file (required). |
| `--black-duration` | `-bd` | float | `0.1` | Minimum black screen duration in seconds to trigger a warning. |
| `--black-pix-th` | `-bx` | float | `0.10` | Threshold for pixel luminance below which it is considered black. |
| `--black-pic-th` | `-bp` | float | `0.98` | Minimum ratio of pixels below the luminance threshold to count as black. |
| `--freeze-duration` | `-fd` | float | `0.5` | Minimum duration in seconds of frozen video to trigger a warning. |
| `--tail-freeze-duration` | `-tfd` | float | `2.0` | Minimum duration in seconds of frozen video at the very end (EOF) before flagging. |
| `--freeze-noise` | `-fn` | float | `0.003` | Noise tolerance threshold for freeze detection. |
| `--scale-width` | `-sw` | int | `640` | Downscale width used for faster inspection; `0` disables downscaling. |
| `--json-out` | | Path | `None` | Also write the detected glitches to this JSON file. |

### Example custom run:

```bash
phantom edit inspect-video my_video.mp4 -bd 0.5 -fd 1.0 -tfd 3.0 -fn 0.005
```

---

## 📊 Sample Report Output

When you run `phantom edit inspect-video video.mp4`, you will receive a terminal report matching the following style:

```text
================================================================================
VIDEO QUALITY CONTROL INSPECTION REPORT
================================================================================
File Path:       /home/hassan/Desktop/programming/phantom-editor/review/video.mp4
Resolution:      1920x1080 (1080p Full HD)
Aspect Ratio:    16:9 [Ratio: 1.78]
Pixel Aspect:    1:1
Duration:        00:01:30.000 (90.000 seconds)
Frame Rate:      60.00 fps
--------------------------------------------------------------------------------
Scan Parameters:
  • Black Detect:  min_duration=0.1s, pixel_th=0.1, pic_th=0.98
  • Freeze Detect: min_duration=0.5s, noise_tolerance=0.003
--------------------------------------------------------------------------------
❌ SCAN COMPLETED: Found 2 potential issue(s). Details below:

■ BLACK SCREEN DETECTIONS (1):
  1. 00:00:15.200 --> 00:00:15.500     [15.200s to 15.500s]   Duration: 0.300s

■ FREEZE FRAME DETECTIONS (1):
  1. 00:00:45.000 --> 00:00:46.250     [45.000s to 46.250s]   Duration: 1.250s

Note: Review these timestamps in your video editor to fix bad frames/glitches.
================================================================================
```

---

## 🔊 Audio Review: `phantom edit review-audio`

Detects unwanted noise events (coughs, throat clearing, sniffs, sighs, mic thumps, clicks and similar) in a video or audio file with PANNs (Cnn14), run on the CPU in batches. Each hit is merged with adjacent hits of the same class and printed with its timestamps.

```bash
phantom edit review-audio input.mp4
phantom edit review-audio input.wav --json-out flagged.json --threshold 0.15
```

| Option | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `input` | Positional | | Video or audio file to scan. |
| `--threshold` | float | `0.15` | Confidence threshold. |
| `--win-sec` | float | `2.0` | Analysis window size in seconds. |
| `--hop-sec` | float | `1.0` | Hop between windows in seconds. |
| `--batch-size` | int | `64` | Inference batch size. |
| `--gap-thresh` | float | `1.0` | Max gap in seconds to merge adjacent hits of the same class. |
| `--min-duration` | float | `0.15` | Drop merged segments shorter than this, in seconds. |
| `--classes` | list | built-in list | Override the target classes (case-insensitive search or exact label name). |
| `--all-classes` | flag | `False` | Flag all 527 sound classes above the threshold, not only the target list. |
| `--top-classes` | int | `3` | Number of top detected classes to show in the summary (`0` disables it). |
| `--list-classes [filter]` | | | List or search the available PANNs/AudioSet labels. |
| `--json-out` / `--output` | Path | `None` | Write the result to this JSON file (the two are aliases). |

---

## 🔁 Repetition Review: `phantom edit review-repetition`

Finds places where the video says the same thing twice, from its captions (`trimmed.srt`, the captions of `final.mp4`). It works in three layers:

1. **Deterministic matching**: signpost phrases ("like I said", "as I mentioned"), numbers or stats repeated far apart, and word runs repeated far apart.
2. **Embedding similarity (Gemini)**: caption windows far apart in time that say the same thing in different words.
3. **A judge (Claude, via BrowserLLM)**: reads the whole numbered transcript plus every candidate from layers 1 and 2, and returns the repeats worth cutting or tightening.

If the embeddings or the judge fail, the layers that ran are still reported.

```bash
phantom edit review-repetition <project>/trimmed.srt
phantom edit review-repetition trimmed.srt --no-llm --json-out flags.json
```

| Option | Type | Default | Description |
| :--- | :--- | :--- | :--- |
| `srt` | Positional | | Captions file, normally `<project>/trimmed.srt`. |
| `--json-out` | Path | `None` | Write the full report as JSON. |
| `--no-embeddings` | flag | `False` | Skip the Gemini embedding layer. |
| `--no-llm` | flag | `False` | Skip the Claude judge and report the raw candidates. |

In the pipeline this is Step 8, and it writes `repetition.json` next to `final.mp4`.
