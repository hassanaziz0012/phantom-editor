# Audio Processing Scripts

This directory contains utility scripts for extracting and cleaning audio streams from video projects.

## Scripts

### [extract_wav_from_mp4.sh](../audio_processing/extract_wav_from_mp4.sh)
Extracts audio from an MP4 video file to a 16-bit, 48 kHz mono WAV file using FFmpeg.

* **Usage**: `./extract_wav_from_mp4.sh <input.mp4> [--output-file <output.wav>]`
* **Default Output**: `<input_name>.wav` next to the input

### [noise_reduction.sh](../audio_processing/noise_reduction.sh)
Applies noise reduction to a WAV file using `deep-filter`. WAV input only (anything else is rejected).

* **Usage**: `./noise_reduction.sh <input.wav> [--output-file <output.wav> | -o <output.wav>] [-h | --help]`
* **Default Output**: `<input_name>_filtered.wav` in the input file's directory

### [process_audio.sh](../audio_processing/process_audio.sh)
Runs the entire audio processing pipeline (extraction, noise filtering, loudness normalization, and track replacement) for video projects.

* **CLI Command**: `phantom edit process-audio [-R|--recursive] <path>`
* **Usage**: 
  - **Single file mode**: `./process_audio.sh <path_to_mp4>`
    - *Workflow*: Creates a hidden, uniquely named `.process-audio.*` folder next to the input file for intermediates (removed when done), saves the final WAV to `<video-stem>-processed.wav`, and saves the combined MP4 to `<video-stem>-processed.mp4` in the input file's directory, so processing several videos in one folder never overwrites an earlier result. Files already named `*-processed*` or `*after-audio-processing*` are skipped as input in recursive mode.
    - **Pipeline mode**: `./process_audio.sh --pipeline-mode --output-file <out.wav> <path_to_mp4>` writes only the processed WAV to `<out.wav>`, with no video remux. `--output-file` is required with `--pipeline-mode`. `phantom projects process` always calls it this way.
  - **Recursive mode**: `./process_audio.sh -R|--recursive <folder_path>`
    - Processes all video files inside the specified folder.
    - Uses a hidden `.process-audio.*` folder next to each input file for intermediates (removed afterwards).
    - Saves final video results into a sibling directory named `audio-processed/` relative to the input folder, preserving original subdirectory structures. With `--pipeline-mode` it saves only the processed audio, as `<name>.wav`. Does not require the `yt-projects/` folder structure.
* **Pipeline steps**:
  1. Extracts raw WAV audio.
  2. Runs noise reduction via `deep-filter`, fed at -20 LUFS (it silences everything under -70 dBFS, which made quiet recordings crackle) and returned to the original level.
  3. Levels the loudness once at 48 kHz: measures the integrated loudness (`ebur128`), applies one gain to -16 LUFS and a -1.5 dBTP limiter that runs at 4x the sample rate (so inter-sample peaks are caught). It keeps the recording's own dynamics. `PHANTOM_FAST_LOUDNESS=0` uses FFmpeg's dynamic `loudnorm` (I -16, TP -1.5, LRA 11) instead, about 4x slower.
  4. Combines the processed audio track back into the video (AAC, 48 kHz) using `ffmpeg` with copy on the video stream.

