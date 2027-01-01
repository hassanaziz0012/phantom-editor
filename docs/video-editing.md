# Video Editing

This directory contains scripts for automating video editing tasks such as mixing background music and generating/burning auto captions.

## Scripts

### [add_bgm_to_video.sh](../video_editing/add_bgm_to_video.sh)
Mixes a background music (BGM) track into a video's audio track. Loops the music if it is shorter than the video, adjusts BGM volume, and outputs a new video file while performing a lossless video stream copy.

* **CLI Command**: `phantom edit add-bgm <path_to_video_or_folder> <bgm_track> [arguments]`
* **Usage**: `./video_editing/add_bgm_to_video.sh <path_to_video_or_folder> <bgm_track> [--volume <percentage>] [-R|--recursive]`
* **Default Output**: `<video_name>-bgm.mp4` in the same directory as the source video for single file mode. For directory mode, outputs are saved as `.mp4` under a parallel `added_bgm/` directory next to the folder's parent directory, preserving the original folder structure. Re-running overwrites the previous output. Clips with no audio get the music alone, and video codecs MP4 can't hold (e.g. VP8/VP9 in `.webm`) are re-encoded to H.264.
* **BGM Library**: Looks up tracks relative to `~/Videos/Asset Library/BGM` if a full path is not provided.
* **Usage/Arguments**:
  - `--volume <percentage>`: Set the BGM volume (1-100). Default is `10`%.
  - `-R`, `--recursive`: Recursively process videos if the input path is a folder. If not specified, folder mode only processes top-level videos.

### [insert_clip.py](../video_editing/insert_clip.py)
Puts a third-party clip into a project's `final.mp4`, in the pause closest to a time or right after a spoken phrase, at the film's loudness.

* **CLI Command**: `phantom edit insert-clip <project> <clip> --at <time|"phrase"> [--style framed|full] [--theme dark|light] [--from <time>] [--to <time>] [--dry-run]`
* Only the frames between the cut and its neighbouring keyframes are re-encoded. `trimmed.srt`, `trimmed-1word.srt`, the chapters in `metadata.json` and `processed-audio.wav` move with it. The film without the clip is kept as `final-before-clip.mp4`; `clips.json` lists the inserts. Run it once per clip.
* Do it before the B-roll: it refuses when a B-roll cut exists (`final-face.mp4`).

### [drive_desktop.py](../video_editing/drive_desktop.py)
Screenshots and recordings of any desktop app (GNOME on Wayland), from a JSON steps file with mouse and keyboard steps.

* **CLI Command**: `phantom edit drive-desktop <steps.json> --out <folder> --user-ok`, or `--info` to check the machine. `--help` has the steps.
* It takes over the real mouse and keyboard, so ask the user before every run. Input only goes to the window named in the file.

### [auto_caption.py](../video_editing/auto_caption.py)
Transcribes audio from a video with Groq Cloud's Whisper API (via `transcribe_cloud.py`), generates a subtitles `.srt` file, and burns the captions directly into the video using `ffmpeg` with custom styling or presets (e.g. for shorts and longs).

* **CLI Command**: `phantom edit caption <video_path> [arguments]`
* An existing `<video>.srt` is reused. One this command made (it has a `<video>.srt.json` beside it) is redone when the model, `--max-words`, uppercase or the video changed.
* **Usage/Arguments**:
  - `-h`, `--help`: Show the help message and exit.
  - `-m MODEL`, `--model MODEL`: Whisper model to use on Groq Cloud: `whisper-large-v3` or `whisper-large-v3-turbo` (default: `whisper-large-v3`). The old local sizes (`small`, `medium`, `large`) are still accepted and use the default.
  - `-w MAX_WORDS`, `--max-words MAX_WORDS`: Maximum words per caption segment.
  - `-v OUTPUT_VIDEO`, `--output-video OUTPUT_VIDEO`: Path to the output video file with burned captions (default: `<input_basename>_captioned{ext}`). Cannot be specified in directory mode.
  - `-c CAPTIONS`, `--captions CAPTIONS`: Path to an existing SRT captions file to use instead of generating them. Cannot be specified in directory mode.
  - `--uppercase` / `--no-uppercase`: Convert captions to uppercase (default: `False`, but `True` in `shorts` preset).
  - `-f FONT_SIZE`, `--font-size FONT_SIZE`: Font size for the burned captions (default: `16`).
  - `--preview`: Only process the first 5 seconds of the video for a fast preview test. The output is `<stem>_preview_captioned.mp4`, and a throwaway `<stem>_preview.srt` is removed afterwards, so a real `<stem>.srt` is never touched.
  - `-b BOTTOM_MARGIN`, `--bottom-margin BOTTOM_MARGIN`: Bottom margin for the burned captions in pixels (default: `10`).
  - `--width WIDTH`: Maximum line width in characters for text wrapping (default: `20`).
  - `--font`, `--font-name FONT_NAME`: Font family name to use for the captions (default: `Google Sans`).
  - `--animated` / `--no-animated`: Enable or disable bouncy popup animation for captions (default: `False`, but `True` in `shorts` preset).
  - `--preset {shorts, longs}`: Apply a predefined set of styling options.
  - `-R`, `--recursive`: Recursively process videos if the input path is a directory.

### [downscale.py](../video_editing/downscale.py)
Downscales a 16:9 video that is larger than 1080p to 1920x1080 using FFmpeg with bicubic scaling. A video that is already 1080p or smaller is left alone (nothing is written, never upscaled), and a video that is not 16:9 is refused with an error.

* **CLI Command**: `phantom edit downscale <video_path> [arguments]`
* **Usage/Arguments**:
  - `video_path`: Path to the input video file.
  - `-o`, `--output`: Path to save the downscaled output video (default: `<input_basename>-1080.<ext>` in the input file's directory).
  - `--crf`: Constant Rate Factor for video quality; lower means higher quality (default: `20`).
  - `--preset`: FFmpeg H.264 encoding preset, e.g. `slower`, `slow`, `medium`, `fast`, `veryfast` (default: `veryfast`).
* **Key Features**:
  - Uses FFmpeg's `scale=1920:1080:flags=bicubic` filter along with `libx264` (by default `-preset veryfast`, `-crf 20`) outputs `yuv420p` with `-movflags +faststart`, and copies AAC/MP3/AC-3 audio (anything else is re-encoded to AAC 384k).

### [transcribe_cloud.py](../video_editing/transcribe_cloud.py)
Transcribes audio from a video using Groq Cloud's Whisper API and outputs a standardized subtitle `.srt` file.

* **CLI Command**: `phantom edit transcribe-cloud <video_path> [arguments]`
* **Usage/Arguments**:
  - `--model`, `-m`: Whisper model to use on Groq Cloud: `whisper-large-v3` or `whisper-large-v3-turbo` (default: `whisper-large-v3`).
  - `--max-words`, `-w`: Maximum words per caption segment (for short-form video formats).
  - `--uppercase` / `--no-uppercase`: Convert captions to uppercase (default: `False`).
  - `--preview`: Only process the first 5 seconds of the video for a fast preview test.
  - `--output`, `-o`: Path to save the generated subtitles `.srt` file (default: same folder and basename as input video file with `.srt` extension).
  - `--threads`, `-t`: Number of parallel transcription requests to Groq (default: `4`).
* **Key Features**:
  - Automatically handles the 25 MB file size limit of Groq Cloud by compressing audio, or splitting it into chunks of about 300 s (5 minutes) using `ffmpeg`. Cuts are placed at silences, so no word is split at a seam.
  - Removes text Whisper invents for stretches without speech (such as "Thank you."), judged by its own confidence scores. Each removal is printed.
  - Waits out Groq's rate limits (requests per minute, audio per hour) for as long as Groq asks, up to 50 minutes per chunk, instead of failing. It uses `GROQ_API_KEY`, any `GROQ_API_KEY_*`, and every Groq key in the `secrets` vault (while it is unlocked), and moves to a free key before waiting.
  - Runs transcription in the cloud for near-instant speeds compared to local execution.
  - Processes word-level timestamps returned from Groq's top-level `"words"` response array and always saves a companion 1-word-per-timestamp subtitle file named `{output_file}-1word.srt` in the same directory.

### [trim_silences.py](../video_editing/trim_silences.py)
Trims silences from a video using Silero VAD (Voice Activity Detection) via `faster_whisper.vad` to detect speech.

* **CLI Command**: `phantom edit trim-silences <video_path> [arguments]`
* **Usage/Arguments**:
  - `-o`, `--output`: Path to save the trimmed output video (default: `trimmed_output.mp4` in input video's directory). Cannot be used with `--recursive`.
  - `-R`, `--recursive`: Process a folder recursively, searching for and trimming all videos (outputs saved to a parallel `trimmed/` directory in the parent folder, always as `.mp4`; two files with the same name, like `clip.mkv` and `clip.mp4`, don't overwrite each other: the second gets its old type added, e.g. `clip_mp4.mp4`).
  - `--padding`: Padding in seconds to add to the start and end of each speech interval to keep transitions natural (default: `0.15`s).
  - `--min-silence`: Minimum silence duration in seconds to split segments. Gaps smaller than this are merged to maintain flow (default: `0.4`s).
  - `--threshold`: Speech threshold. Probabilities above this value are considered speech (default: `0.5`).
* **Key Features**:
  - Decodes mono audio at 16kHz directly from the video without transcribing to text first.
  - Automatically loads and runs the pre-trained Silero VAD ONNX model using ONNX Runtime.
  - Encodes each speech interval as its own frame-aligned clip (libx264 + PCM), then joins them without a second video encode. Don't switch back to the concat demuxer's `inpoint`/`outpoint` on the source: inpoint seeks land on the previous keyframe, which made words go missing.

### [generate_timestamps.py](../metadata/generate_timestamps.py)
Generates YouTube chapters and video topics with start timestamps from a phrase-level `.srt` captions file using Claude via BrowserLLM, and updates the project's `metadata.json`.

* **CLI Command**: `phantom meta timestamps [<captions_srt_path>] [--metadata <path>]`
* **Usage/Arguments**:
  - `captions`: Path to the phrase-level `.srt` captions subtitle file, video file, or project directory (phrase-level captions, not 1-word).
  - `-m`, `--metadata`: Path to a custom `metadata.json` (default: `metadata.json` in the project directory).
* **Key Features**:
  - Formats phrase-level captions with timestamp cues into a clean transcript.
  - Constructs prompt using [`agentic/prompts/generate_timestamps.md`](../agentic/prompts/generate_timestamps.md).
  - Queries Claude through BrowserLLM and parses the generated JSON schema.
  - Ensures the first chapter starts at `00:00` for YouTube chapter compatibility.
  - Updates the `"timestamps"` array directly in the project's existing `metadata.json`.

### [utils.py](../video_editing/utils.py)
A shared utility module with helpers used by the other video scripts:

- `get_video_info(video_path)`: Probes a video with `ffprobe` and returns a `VideoInfo` (path, duration, width, height, fps, whether it has audio).
- `resolve_output_path(input_path, output_arg, default_suffix)`: Picks the output path (`<stem><suffix>.mp4` by default) and swaps a `.webm` output for `.mp4`.
- `create_preview_clip(video_path, duration)`: Cuts the first few seconds into a temporary MP4 for `--preview` runs.
- `run_ffmpeg_with_progress(cmd, total_duration, ...)`: Runs `ffmpeg` with a progress bar.
- `VideoQCCollector`: Collects black-screen and freeze-frame glitches from `ffmpeg` output while an encode runs.
- `print_info`, `print_success`, `print_warning`, `print_error`: Coloured console output.

SRT parsing (`parse_srt` and friends) lives in `shared/srt.py`.
