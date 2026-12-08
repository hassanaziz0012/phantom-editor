#!/usr/bin/env python3
import sys
import argparse
import subprocess
from pathlib import Path


from video_editing.utils import get_video_info, resolve_output_path

TARGET_WIDTH, TARGET_HEIGHT = 1920, 1080
ASPECT_TOLERANCE = 0.005  # relative; allows for odd rounded sizes like 1366x768


def _audio_codec(path: Path) -> str:
    result = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name",
         "-of", "csv=p=0", str(path)],
        capture_output=True, text=True,
    )
    return result.stdout.strip()


def downscale_video(
    input_path: Path,
    output_path: Path,
    crf: str = "20",
    preset: str = "veryfast"
):
    if not input_path.is_file():
        print(f"Error: Input video file not found at '{input_path}'", file=sys.stderr)
        sys.exit(1)

    info = get_video_info(input_path)
    if info.width <= 0 or info.height <= 0:
        print(f"Error: could not read the video size of '{input_path}'.", file=sys.stderr)
        sys.exit(1)
    if abs(info.width / info.height - 16 / 9) > ASPECT_TOLERANCE * 16 / 9:
        print(
            f"Error: '{input_path}' is {info.width}x{info.height}, which is not 16:9. "
            "Only 16:9 recordings are supported; fix the video first.",
            file=sys.stderr,
        )
        sys.exit(1)
    if info.height <= TARGET_HEIGHT:
        print(f"'{input_path}' is {info.width}x{info.height}, already 1080p or smaller. Nothing to do.")
        return

    # MP4 can hold AAC/MP3/AC-3 as they are; anything else (opus, PCM...) is re-encoded
    audio = _audio_codec(input_path)
    if audio in ("aac", "mp3", "ac3"):
        audio_args = ["-c:a", "copy"]
    elif audio:
        audio_args = ["-c:a", "aac", "-b:a", "384k"]
    else:
        audio_args = ["-an"]

    print(f"Downscaling video: {input_path} ({info.width}x{info.height} -> {TARGET_WIDTH}x{TARGET_HEIGHT})")
    print(f"Output video path: {output_path}")
    print(f"Using CRF: {crf}, Preset: {preset}")

    cmd = [
        "ffmpeg", "-y",
        "-threads", "0",
        "-i", str(input_path),
        "-vf", f"scale={TARGET_WIDTH}:{TARGET_HEIGHT}:flags=bicubic,setsar=1",
        "-c:v", "libx264",
        "-preset", preset,
        "-crf", str(crf),
        "-pix_fmt", "yuv420p",
        *audio_args,
        "-movflags", "+faststart",
        str(output_path)
    ]

    try:
        subprocess.run(cmd, check=True)
        print(f"Successfully downscaled video to: {output_path}")
    except subprocess.CalledProcessError as e:
        print(f"Error executing ffmpeg command: {e}", file=sys.stderr)
        sys.exit(e.returncode)

def main():
    parser = argparse.ArgumentParser(
        description="Downscale a 16:9 video larger than 1080p to 1920x1080 using FFmpeg. Smaller videos are left alone and non-16:9 videos are refused."
    )
    parser.add_argument(
        "video_path",
        help="Path to the input video file."
    )
    parser.add_argument(
        "--output", "-o",
        default=None,
        help="Path to save the downscaled output video (default: <input_basename>-1080.<ext> in the input file's directory)."
    )
    parser.add_argument(
        "--crf",
        default="20",
        help="Constant Rate Factor (CRF) for video quality (lower = higher quality, default: 20)."
    )
    parser.add_argument(
        "--preset",
        default="veryfast",
        help="FFmpeg H.264 encoding preset (e.g. slower, slow, medium, fast, veryfast, default: veryfast)."
    )

    args = parser.parse_args()

    input_path = Path(args.video_path).resolve()
    output_path = resolve_output_path(input_path, args.output, "-1080")

    downscale_video(
        input_path,
        output_path,
        crf=args.crf,
        preset=args.preset
    )

if __name__ == "__main__":
    main()

