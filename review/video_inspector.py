#!/usr/bin/env python3
import os
import re
import sys
import json
import math
import argparse
import subprocess

from review.utils import Colors, colorize, format_time, parse_time_to_seconds
from shared.ffmpeg_qc import Glitch, QCLogParser
from shared.hwenc import gpu_frames_ok, vaapi_decode_args

def compute_aspect_ratio(width: int, height: int) -> str:
    """Computes simplified aspect ratio from width and height."""
    if not width or not height:
        return "Unknown"
    gcd = math.gcd(width, height)
    return f"{width // gcd}:{height // gcd}"

def probe_video_stream(video_path: str) -> dict:
    """Uses one ffprobe call to gather resolution, aspect ratio, frame rate, and duration."""
    cmd = [
        'ffprobe', '-v', 'error',
        '-select_streams', 'v:0',
        '-show_entries', 'stream=width,height,display_aspect_ratio,sample_aspect_ratio,r_frame_rate,duration:format=duration',
        '-of', 'json',
        video_path
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, check=True)
        data = json.loads(result.stdout)
    except (subprocess.CalledProcessError, ValueError):
        return {}

    streams = data.get('streams') or [{}]
    meta = dict(streams[0])
    # MKV/WebM carry no stream-level duration; fall back to the container's
    for raw in (meta.pop('duration', None), (data.get('format') or {}).get('duration')):
        try:
            meta['duration'] = float(raw)
            break
        except (TypeError, ValueError):
            continue
    return meta

def run_inspection(video_path: str, args) -> tuple:
    """The glitch scan, on the iGPU when it can decode this video, else (or if that fails) on the CPU."""
    if args.scale_width and args.scale_width > 0 and gpu_frames_ok(video_path):
        try:
            return _run_inspection(video_path, args, on_gpu=True)
        except ScanFailed:
            print("iGPU scan failed; scanning on the CPU.", file=sys.stderr)
    try:
        return _run_inspection(video_path, args, on_gpu=False)
    except ScanFailed as e:
        print(colorize(f"Error: ffmpeg failed with exit code {e.returncode}; the file may be corrupt.", Colors.FAIL), file=sys.stderr)
        print(e.tail, file=sys.stderr)
        sys.exit(1)


class ScanFailed(Exception):
    def __init__(self, returncode: int, tail: str):
        super().__init__(f"ffmpeg exited with code {returncode}")
        self.returncode, self.tail = returncode, tail


def _run_inspection(video_path: str, args, on_gpu: bool) -> tuple:
    """Runs ffmpeg blackdetect and freezedetect filters and parses outputs in real time."""
    # Build filtergraph with optional downscaling for performance
    detect = (f"blackdetect=d={args.black_duration}:pic_th={args.black_pic_th}:pix_th={args.black_pix_th},"
              f"freezedetect=d={args.freeze_duration}:n={args.freeze_noise}")
    scaled = bool(args.scale_width and args.scale_width > 0)
    if on_gpu:   # decoded and shrunk on the iGPU, so only the small frames reach the CPU (~2.5x faster)
        hw_args = vaapi_decode_args()
        vf_chain = f"scale_vaapi=w={args.scale_width}:h=-2,hwdownload,format=nv12,{detect}"
    else:
        hw_args = ['-threads', '0']
        vf_chain = f"scale={args.scale_width}:-2:flags=fast_bilinear,{detect}" if scaled else detect

    cmd = [
        'ffmpeg', '-y',
        *hw_args,
        '-i', video_path,
        '-an',
        '-vf', vf_chain,
        '-f', 'null', '-'
    ]

    # ffmpeg time status e.g. time=00:01:23.45
    time_regex = re.compile(r'time=([0-9:.]+)')

    black_glitches = []
    freeze_glitches = []
    parser = QCLogParser()

    print(colorize("Starting glitch detection scan...", Colors.BOLD + Colors.BLUE))

    process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, bufsize=4096)

    buffer = ""
    stderr_tail = []
    total_duration = args.total_duration

    def report_glitch(glitch: Glitch) -> None:
        label = "BLACK" if glitch.kind == "black" else "FREEZE"
        found = black_glitches if glitch.kind == "black" else freeze_glitches
        found.append((glitch.start, glitch.end, glitch.duration))
        # Clear progress line to output glitch warning cleanly
        sys.stdout.write("\r" + " " * 80 + "\r")
        print(colorize(
            f"⚠️  {label} DETECTED: {format_time(glitch.start)} --> {format_time(glitch.end)} (Duration: {glitch.duration:.2f}s)",
            Colors.WARNING,
        ))

    def handle_line(line_text: str):
        line_clean = line_text.strip()
        if not line_clean:
            return
        stderr_tail.append(line_clean)
        del stderr_tail[:-10]

        for glitch in parser.handle_line(line_clean):
            report_glitch(glitch)

        # Parse progress time
        time_match = time_regex.search(line_clean)
        if time_match and total_duration > 0:
            cur_time_str = time_match.group(1)
            cur_sec = parse_time_to_seconds(cur_time_str)
            pct = min(100.0, (cur_sec / total_duration) * 100.0)

            # Generate simple text progress bar (width of 20)
            bar_len = 20
            filled_len = int(round(bar_len * pct / 100.0))
            bar = '=' * filled_len + '-' * (bar_len - filled_len)

            sys.stdout.write(f"\rScanning: [{bar}] {pct:.1f}% ({format_time(cur_sec)} / {format_time(total_duration)})")
            sys.stdout.flush()

    try:
        while True:
            chunk = process.stderr.read(4096)
            if not chunk:
                # Check for process completion
                if process.poll() is not None:
                    if buffer:
                        handle_line(buffer)
                        buffer = ""
                    break
                continue

            buffer += chunk
            lines = re.split(r'[\r\n]+', buffer)
            buffer = lines.pop()  # Keep uncompleted trailing line
            for l in lines:
                handle_line(l)

    except KeyboardInterrupt:
        process.terminate()
        sys.stdout.write("\r" + " " * 80 + "\r")
        print(colorize("\nScan cancelled by user.", Colors.FAIL))
        sys.exit(1)

    # Clean the last progress line
    sys.stdout.write("\r" + " " * 80 + "\r")
    sys.stdout.flush()

    if process.returncode != 0:
        raise ScanFailed(process.returncode, "\n".join(stderr_tail))

    # Check for a freeze frame that was in progress when the video ended
    for glitch in parser.finish(total_duration, args.tail_freeze_duration):
        freeze_glitches.append((glitch.start, glitch.end, glitch.duration))

    return black_glitches, freeze_glitches

def print_report(video_path: str, meta: dict, black_glitches: list, freeze_glitches: list, args):
    """Formats and prints the final QC audit report."""
    print("=" * 80)
    print(colorize("VIDEO QUALITY CONTROL INSPECTION REPORT", Colors.BOLD + Colors.HEADER))
    print("=" * 80)
    print(f"File Path:       {os.path.abspath(video_path)}")
    
    # 1. Video Specifications
    width = meta.get('width', 0)
    height = meta.get('height', 0)
    
    # Resolution tag
    res_tag = ""
    if width == 1920 and height == 1080:
        res_tag = " (1080p Full HD)"
    elif width == 1280 and height == 720:
        res_tag = " (720p HD)"
    elif width == 3840 and height == 2160:
        res_tag = " (4K UHD)"
    elif width == height and width > 0:
        res_tag = " (Square 1:1)"
        
    print(f"Resolution:      {width}x{height}{res_tag}")
    
    # Aspect Ratio display (DAR / Custom aspect ratio computation)
    dar = meta.get('display_aspect_ratio', 'N/A')
    computed_ar = compute_aspect_ratio(width, height)
    
    if dar == '0:1' or dar == 'N/A':
        dar_display = f"{computed_ar} (Calculated)"
    else:
        dar_display = dar
        if dar != computed_ar:
            dar_display += f" (Computed raw pixel ratio: {computed_ar})"
            
    # Add decimal ratio representation
    if width and height:
        decimal_ar = width / height
        dar_display += f" [Ratio: {decimal_ar:.2f}]"
        
    print(f"Aspect Ratio:    {dar_display}")
    
    # Pixel aspect ratio
    sar = meta.get('sample_aspect_ratio', 'N/A')
    print(f"Pixel Aspect:    {sar}")
    
    # Duration display
    duration = meta.get('duration', 0.0)
    print(f"Duration:        {format_time(duration)} ({duration:.3f} seconds)")
    
    # Frame rate
    fps_raw = meta.get('r_frame_rate', 'N/A')
    fps_display = "N/A"
    if '/' in fps_raw:
        try:
            num, den = map(int, fps_raw.split('/'))
            if den > 0:
                fps_display = f"{num / den:.2f} fps"
        except ValueError:
            fps_display = fps_raw
    else:
        fps_display = f"{fps_raw} fps"
    print(f"Frame Rate:      {fps_display}")
    
    print("-" * 80)
    print(colorize("Scan Parameters:", Colors.BOLD + Colors.CYAN))
    print(f"  • Black Detect:  min_duration={args.black_duration}s, pixel_th={args.black_pix_th}, pic_th={args.black_pic_th}")
    print(f"  • Freeze Detect: min_duration={args.freeze_duration}s (tail_threshold={args.tail_freeze_duration}s), noise_tolerance={args.freeze_noise}")
    scale_msg = f"{args.scale_width}px (disabled)" if args.scale_width == 0 else f"{args.scale_width}px"
    print(f"  • Inspection Scale: {scale_msg}")
    print("-" * 80)

    # 2. Detailed glitches
    total_issues = len(black_glitches) + len(freeze_glitches)
    
    if total_issues == 0:
        print(colorize("✅ SUCCESS: No video glitches or bad frames detected under current thresholds!", Colors.BOLD + Colors.GREEN))
    else:
        print(colorize(f"❌ SCAN COMPLETED: Found {total_issues} potential issue(s). Details below:", Colors.BOLD + Colors.FAIL))
        print()
        
        # Black screens
        if black_glitches:
            print(colorize(f"■ BLACK SCREEN DETECTIONS ({len(black_glitches)}):", Colors.BOLD + Colors.WARNING))
            for idx, (start, end, dur) in enumerate(black_glitches, 1):
                timestamp_range = f"{format_time(start)} --> {format_time(end)}"
                seconds_range = f"[{start:.3f}s to {end:.3f}s]"
                print(f"  {idx}. {timestamp_range:<25} {seconds_range:<22} Duration: {dur:.3f}s")
            print()
            
        # Freeze frames
        if freeze_glitches:
            print(colorize(f"■ FREEZE FRAME DETECTIONS ({len(freeze_glitches)}):", Colors.BOLD + Colors.WARNING))
            for idx, (start, end, dur) in enumerate(freeze_glitches, 1):
                timestamp_range = f"{format_time(start)} --> {format_time(end)}"
                seconds_range = f"[{start:.3f}s to {end:.3f}s]"
                print(f"  {idx}. {timestamp_range:<25} {seconds_range:<22} Duration: {dur:.3f}s")
            print()
            
        print(colorize("Note: Review these timestamps in your video editor to fix bad frames/glitches.", Colors.DIM))

    print("=" * 80)
    
    # Write JSON output if requested
    if args.json_out:
        output_data = {
            "video_path": os.path.abspath(video_path),
            "width": width,
            "height": height,
            "duration": duration,
            "fps": fps_display,
            "black_glitches": [
                {"start": start, "end": end, "duration": dur, "type": "black"}
                for start, end, dur in black_glitches
            ],
            "freeze_glitches": [
                {"start": start, "end": end, "duration": dur, "type": "freeze"}
                for start, end, dur in freeze_glitches
            ]
        }
        with open(args.json_out, "w") as f:
            json.dump(output_data, f, indent=2)

def main():
    parser = argparse.ArgumentParser(description="Inspects video for properties (resolution, aspect ratio) and scans for glitches (black screens, freeze frames).")
    parser.add_argument("video_path", help="Path to the video file to inspect.")
    parser.add_argument("--black-duration", "-bd", type=float, default=0.1, help="Minimum duration of black screen in seconds (default: 0.1).")
    parser.add_argument("--black-pix-th", "-bx", type=float, default=0.10, help="Pixel luminance threshold to count as black (default: 0.10).")
    parser.add_argument("--black-pic-th", "-bp", type=float, default=0.98, help="Threshold ratio of pixels below pixel threshold to count as black (default: 0.98).")
    parser.add_argument("--freeze-duration", "-fd", type=float, default=0.5, help="Minimum duration of frozen video in seconds (default: 0.5).")
    parser.add_argument("--tail-freeze-duration", "-tfd", type=float, default=2.0, help="Minimum duration of frozen video at the very end of video in seconds before flagging (default: 2.0).")
    parser.add_argument("--freeze-noise", "-fn", type=float, default=0.003, help="Noise tolerance threshold for freeze detection (default: 0.003).")
    parser.add_argument("--scale-width", "-sw", type=int, default=640, help="Downscale width for faster inspection (default: 640, 0 to disable).")
    parser.add_argument("--json-out", help="Optional path to output JSON with detected glitches (default: None, prints to terminal only)")
    
    args = parser.parse_args()

    # Verify video path exists
    if not os.path.exists(args.video_path):
        print(colorize(f"Error: Video file not found at '{args.video_path}'", Colors.FAIL), file=sys.stderr)
        sys.exit(1)

    # Get metadata
    print(colorize("Analyzing video structure...", Colors.BOLD + Colors.BLUE))
    meta = probe_video_stream(args.video_path)
    
    # Store total duration for progress parsing
    args.total_duration = meta.get('duration', 0.0)

    # Run inspection
    black_glitches, freeze_glitches = run_inspection(args.video_path, args)

    # Print final QC report
    print_report(args.video_path, meta, black_glitches, freeze_glitches, args)

if __name__ == "__main__":
    main()
