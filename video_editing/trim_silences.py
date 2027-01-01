import math
import os
import sys
import argparse
import subprocess

from shared.lazy import lazy
from shared.media import is_video_file
from video_editing.utils import get_video_info

np = lazy("numpy")


def load_audio_with_ffmpeg(file_path, sampling_rate=16000):
    """
    Decodes the audio from a file using an ffmpeg subprocess.
    This is extremely robust against codec and packet errors compared to PyAV.
    """
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-threads",
        "0",
        "-i",
        file_path,
        "-f",
        "s16le",
        "-ac",
        "1",
        "-acodec",
        "pcm_s16le",
        "-ar",
        str(sampling_rate),
        "-"
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, check=True)
        out = result.stdout
    except subprocess.CalledProcessError as e:
        raise RuntimeError(f"Failed to load audio: {e.stderr.decode('utf-8', errors='ignore') if e.stderr else str(e)}") from e

    return np.frombuffer(out, np.int16).flatten().astype(np.float32) / 32768.0

def _load_vad():
    """faster_whisper's Silero VAD module, without the rest of the package.

    ``import faster_whisper`` pulls in ctranslate2 and torch (~3 s) for transcription; the VAD is a small ONNX
    model that needs neither. A bare package entry stands in while its vad module is imported.
    """
    import importlib
    import importlib.util
    import types
    if "faster_whisper" in sys.modules:
        return importlib.import_module("faster_whisper.vad")
    spec = importlib.util.find_spec("faster_whisper")
    if spec is None:
        raise ModuleNotFoundError("No module named 'faster_whisper'", name="faster_whisper")
    stand_in = types.ModuleType("faster_whisper")
    stand_in.__path__ = list(spec.submodule_search_locations)
    sys.modules["faster_whisper"] = stand_in
    try:
        return importlib.import_module("faster_whisper.vad")
    finally:
        # A later real `import faster_whisper` must get the whole package.
        for name in [n for n in sys.modules if n.split(".")[0] == "faster_whisper"]:
            del sys.modules[name]


def get_speech_intervals(video_path, padding=0.15, min_silence=0.4, threshold=0.5):
    """
    Decodes audio from video_path and uses Silero VAD to detect active speech intervals.
    Returns: list of (start_sec, end_sec) tuples.
    """
    vad = _load_vad()
    audio = load_audio_with_ffmpeg(video_path, sampling_rate=16000)
    vad_options = vad.VadOptions(
        threshold=threshold,
        min_silence_duration_ms=int(min_silence * 1000),
        speech_pad_ms=int(padding * 1000)
    )

    speech_timestamps = vad.get_speech_timestamps(audio, vad_options, sampling_rate=16000)

    intervals = []
    for item in speech_timestamps:
        start_sec = item['start'] / 16000.0
        end_sec = item['end'] / 16000.0
        intervals.append((start_sec, end_sec))

    return intervals

# A speech interval this short, with at least ISLAND_MIN_GAP of silence on both sides (the start or end
# of the recording counts as silence), is not speech: it's a VAD false positive on a breath, mouth click
# or desk bump. Kept, it becomes a fraction-of-a-second clip followed by a jump cut. The P vs NP video
# (2026-12) opened with 0.43 s of silent noise from 2.07 s in the recording, 42 s before the first word,
# then cut to a different pose.
ISLAND_MAX_LEN = 1.0
ISLAND_MIN_GAP = 5.0


def drop_speech_islands(intervals, max_len=ISLAND_MAX_LEN, min_gap=ISLAND_MIN_GAP):
    """Remove short intervals isolated by long silence on both sides. Returns (kept, dropped)."""
    kept, dropped = [], []
    for i, (start, end) in enumerate(intervals):
        gap_before = start - intervals[i - 1][1] if i > 0 else float("inf")
        gap_after = intervals[i + 1][0] - end if i + 1 < len(intervals) else float("inf")
        if end - start < max_len and gap_before >= min_gap and gap_after >= min_gap:
            dropped.append((start, end))
        else:
            kept.append((start, end))
    return kept, dropped


def get_silence_trim_expressions(intervals):
    """
    Calculates select expression, shift expression, and total duration for FFmpeg silence trimming.
    Returns: tuple (select_expr, shift_expr, total_duration)
    """
    if not intervals:
        return None, None, 0.0

    gaps = []
    shift_points = []
    for i in range(len(intervals)):
        if i == 0:
            gaps.append(intervals[0][0])
        else:
            gaps.append(intervals[i][0] - intervals[i-1][1])
            midpoint = (intervals[i-1][1] + intervals[i][0]) / 2.0
            shift_points.append(midpoint)

    shift_terms = [f"gt(T,{shift_points[i]:.3f})*{gaps[i+1]:.3f}" for i in range(len(shift_points))]

    def build_shift_tree(left_idx, right_idx):
        if left_idx == right_idx:
            return shift_terms[left_idx]
        mid = (left_idx + right_idx) // 2
        left_expr = build_shift_tree(left_idx, mid)
        right_expr = build_shift_tree(mid + 1, right_idx)
        return f"({left_expr})+({right_expr})"

    if shift_terms:
        shift_expr = f"{gaps[0]:.3f}+{build_shift_tree(0, len(shift_terms) - 1)}"
    else:
        shift_expr = f"{gaps[0]:.3f}"

    select_terms = [f"between(t,{start:.3f},{end:.3f})" for start, end in intervals]

    def build_select_tree(left_idx, right_idx):
        if left_idx == right_idx:
            return select_terms[left_idx]
        mid = (left_idx + right_idx) // 2
        left_expr = build_select_tree(left_idx, mid)
        right_expr = build_select_tree(mid + 1, right_idx)
        return f"({left_expr})+({right_expr})"

    select_expr = build_select_tree(0, len(select_terms) - 1)
    total_duration = sum(end - start for start, end in intervals)

    return select_expr, shift_expr, total_duration

def cut_video_with_ffmpeg(input_video, output_video, intervals, fps=30):
    """
    Cuts the speech intervals out of the video in ONE decode and ONE encode.

    Each interval is widened to whole frames on a 1/fps grid. The video keeps
    the grid frames inside the intervals (fps + select); the audio is resampled
    to 48 kHz, split into frame-sized blocks (1600 samples) and the same select
    expression keeps the same blocks, so every interval has exactly the same
    length in both streams and the cuts can't drift apart. (This is the cut the
    project pipeline uses; the old version encoded one clip per interval and
    joined them, ~2x slower.)

    Don't cut with the concat demuxer's inpoint/outpoint on the source: inpoint
    seeks land on the previous keyframe (every 4 s in OBS recordings), and the
    extra lead-in makes words go missing.
    """
    from shared.hwenc import (
        VAAPI_UPLOAD, gpu_frames_input_args, gpu_frames_ok, vaapi_input_args, vaapi_ok, vaapi_video_args,
    )

    if not intervals:
        print("No active speech intervals found to keep.")
        return

    abs_input = os.path.abspath(input_video)
    source_fps = get_video_info(abs_input).fps
    if abs(source_fps - fps) > 0.01:
        print(f"WARNING: source is {source_fps:g} fps; output will be {fps} fps.")

    # Widen to whole frames, then merge any intervals that now touch.
    frames = []
    for start, end in intervals:
        first, last = math.floor(start * fps), math.ceil(end * fps)
        if frames and first <= frames[-1][1]:
            frames[-1][1] = max(frames[-1][1], last)
        elif last > first:
            frames.append([first, last])
    # Bounds half a frame early: frames first..last-1 pass, never an edge frame twice.
    half = 0.5 / fps
    select_expr, _, _ = get_silence_trim_expressions([((a / fps) - half, (b / fps) - half) for a, b in frames])
    total_frames = sum(b - a for a, b in frames)
    duration = total_frames / fps
    audio_rate = 48000

    video_chain = f"fps={fps},select='{select_expr}',setpts=N/{fps}/TB"
    # (label, input args, video chain, encoder args), best first; the next one runs if ffmpeg fails.
    attempts = []
    if vaapi_ok():
        gpu_args = vaapi_video_args(qp=22)
        if gpu_frames_ok(abs_input):
            attempts.append(("iGPU decode + h264_vaapi", gpu_frames_input_args(), video_chain, gpu_args))
        attempts.append(("iGPU h264_vaapi", vaapi_input_args(), f"{video_chain},{VAAPI_UPLOAD}", gpu_args))
    # A keyframe every second like the iGPU path: x264's default (250 frames, 8.3 s) makes frame-accurate
    # seeks in the B-roll kit freeze and jump (docs/render-issues.md A4).
    attempts.append(("x264", [], video_chain, [
        '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p',
        '-g', str(fps), '-keyint_min', str(fps)]))
    audio_chain = (f"aresample={audio_rate}:async=1:first_pts=0,asetnsamples=n={audio_rate // fps}:p=0,"
                   f"aselect='{select_expr}',asetpts=N/SR/TB")

    # Written beside the output and renamed when complete: a crash never leaves a truncated file under the
    # real name (docs/render-issues.md A10).
    part = f"{output_video}.part"
    try:
        for i, (label, input_args, chain, video_args) in enumerate(attempts):
            print(f"Cutting {len(frames)} intervals ({duration:.1f}s) in one pass ({label})...")
            result = subprocess.run([
                'ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-stats', '-y',
                *input_args,
                '-i', abs_input,
                '-filter_complex', f"[0:v:0]{chain}[v];[0:a:0]{audio_chain}[a]",
                '-map', '[v]', '-map', '[a]',
                '-fps_mode', 'cfr', *video_args,
                '-c:a', 'aac', '-aac_tns', '0', '-b:a', '384k',
                '-frames:v', str(total_frames), '-t', f"{duration:.6f}",
                '-f', 'mp4', part,
            ])
            if result.returncode == 0:
                break
            if i + 1 == len(attempts):
                result.check_returncode()
            print(f"{label} failed (exit {result.returncode}); trying the next encoder.")
        os.replace(part, output_video)
    finally:
        if os.path.exists(part):   # a failed cut
            os.remove(part)


def recursive_outputs(videos, input_dir, output_dir):
    """Each video with its output path in ``output_dir``: always .mp4, which is what gets written."""
    taken, pairs = set(), []
    for video in sorted(videos):
        stem, ext = os.path.splitext(os.path.relpath(os.path.abspath(video), start=input_dir))
        name = stem
        if name in taken:   # clip.mkv beside clip.mp4
            name = f"{stem}_{ext[1:].lower()}"
        taken.add(name)
        pairs.append((video, os.path.join(output_dir, f"{name}.mp4")))
    return pairs


def process_video(video_path, output_path, padding, min_silence, threshold):
    print(f"\nDecoding audio from {video_path}...")
    print("Running voice activity detection on decoded audio...")
    intervals = get_speech_intervals(video_path, padding=padding, min_silence=min_silence, threshold=threshold)
    intervals, dropped = drop_speech_islands(intervals)
    for start, end in dropped:
        print(f"Dropped a {end - start:.2f}s isolated blip at {start:.2f}s (not speech).")

    print(f"Detected {len(intervals)} speech intervals.")
    if not intervals:
        print("No active speech intervals found to keep. Skipping trimming.")
        return

    print(f"Trimming silences in video: {video_path}...")
    cut_video_with_ffmpeg(video_path, output_path, intervals)

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Trim silences from a video using Silero VAD to detect speech.")
    parser.add_argument("video_path", help="Path to the input video file (or folder path if -R/--recursive is used).")
    parser.add_argument(
        "--output", "-o",
        help="Path to save the trimmed output video (default: trimmed_output.mp4 in the input video's directory). Cannot be used with --recursive."
    )
    parser.add_argument(
        "--recursive", "-R", action="store_true",
        help="Process a folder instead of a single video file, searching recursively for videos.",
    )
    parser.add_argument(
        "--padding", type=float, default=0.15,
        help="Padding in seconds to add to the start and end of each speech interval (default: 0.15).",
    )
    parser.add_argument(
        "--min-silence", type=float, default=0.4,
        help="Minimum silence duration in seconds to split segments (default: 0.4).",
    )
    parser.add_argument(
        "--threshold", type=float, default=0.5,
        help="Speech threshold. Probabilities above this value are considered speech (default: 0.5).",
    )

    args = parser.parse_args()

    if args.recursive:
        if not os.path.isdir(args.video_path):
            print(f"Error: Specify a valid directory path when using --recursive. '{args.video_path}' is not a directory.", file=sys.stderr)
            sys.exit(1)
        if args.output:
            print("Error: --output option cannot be used when --recursive is specified.", file=sys.stderr)
            sys.exit(1)

        input_dir = os.path.abspath(args.video_path)
        parent_dir = os.path.dirname(input_dir)
        output_dir = os.path.join(parent_dir, "trimmed")

        # Walk through the directory tree
        videos_to_process = []
        for root, dirs, files in os.walk(args.video_path):
            for file in files:
                if is_video_file(file):
                    videos_to_process.append(os.path.join(root, file))

        if not videos_to_process:
            print(f"No video files found in '{args.video_path}'.")
            sys.exit(0)

        print(f"Found {len(videos_to_process)} video(s) to process recursively.")
        pairs = recursive_outputs(videos_to_process, input_dir, output_dir)
        for idx, (video_file, output_video) in enumerate(pairs, start=1):
            os.makedirs(os.path.dirname(output_video), exist_ok=True)
            print(f"\n[{idx}/{len(videos_to_process)}] Processing: {video_file}")
            print(f"Target output: {output_video}")
            try:
                process_video(
                    video_path=video_file,
                    output_path=output_video,
                    padding=args.padding,
                    min_silence=args.min_silence,
                    threshold=args.threshold
                )
            except Exception as e:
                print(f"❌ Error processing '{video_file}': {e}", file=sys.stderr)
        print("\n🎉 Recursive trim silences processing complete!")

    else:
        if not os.path.isfile(args.video_path):
            print(f"Error: Video file does not exist at '{args.video_path}'. If you meant to process a directory, please use -R/--recursive.", file=sys.stderr)
            sys.exit(1)

        video_dir = os.path.dirname(os.path.abspath(args.video_path))
        if args.output:
            output_video = args.output
        else:
            output_video = os.path.join(video_dir, "trimmed_output.mp4")

        process_video(
            video_path=args.video_path,
            output_path=output_video,
            padding=args.padding,
            min_silence=args.min_silence,
            threshold=args.threshold
        )
        print("\n🎉 Trim silences complete!")
