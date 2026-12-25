#!/usr/bin/env python3
"""
audio_review.py

Detects unwanted noise events (coughs, throat clearing, sighs, mic thumps, clicks, etc.)
in a video or audio file using PANNs (Cnn14), batched for CPU inference.

Usage:
    phantom edit review-audio input.mp4
    phantom edit review-audio input.wav --json-out flagged.json --threshold 0.15
    phantom edit review-audio input.mp4 --batch-size 64 --min-duration 0.15
"""

import argparse
import json
import os
import sys
import tempfile

from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

import numpy as np
import soundfile as sf

from review.utils import Colors, colorize
from shared.media import extract_audio
from shared.timecodes import format_timestamp

SAMPLE_RATE = 32000  # PANNs was trained at this rate — don't change

DEFAULT_TARGET_CLASSES = [
    # Vocal bloopers & mouth sounds
    "Cough",
    "Throat clearing",
    "Sniff",
    "Sneeze",
    "Sigh",
    "Gasp",
    "Burping, eructation",
    "Hiccup",
    "Laughter",
    "Chuckle, chortle",
    # Desk, mouse & mic impacts
    "Thump, thud",
    "Knock",
    "Tap",
    "Clicking",
    # Room & outside interruptions
    "Door",
    "Ringtone",
    "Bark",
    "Siren",
]


PANNS_DIR = Path.home() / "panns_data"
CHECKPOINT = PANNS_DIR / "Cnn14_mAP=0.431.pth"
LABELS_CSV = PANNS_DIR / "class_labels_indices.csv"
# Made from the checkpoint on first use. Bump the name when review/cnn14.py changes what it computes.
ONNX_MODEL = PANNS_DIR / "Cnn14-phantom-v1.onnx"
# Full-core jobs starve the desktop (see broll_kit/heavy.sh), so one core is left free.
WORKERS = max(1, min(3, len(os.sched_getaffinity(0))))
# Windows per inference call. Each worker runs its own calls on one core, which beats one call on all of them.
CHUNK = 4


@lru_cache(maxsize=1)
def load_labels() -> list[str]:
    """The 527 AudioSet class names, in the model's output order."""
    if not LABELS_CSV.is_file():
        from panns_inference import labels   # downloads the CSV
        return list(labels)
    import csv
    with open(LABELS_CSV, encoding="utf-8") as f:
        return [row[2] for row in list(csv.reader(f))[1:]]


def load_model():
    """A callable: float32 windows [B, samples] -> class probabilities [B, 527], both numpy.

    onnxruntime runs the network ~1.3x faster than torch on this CPU and starts without importing it. Same
    weights, same numbers (within 1e-6). Falls back to torch if the ONNX file can't be made or loaded.
    """
    if not CHECKPOINT.is_file() or CHECKPOINT.stat().st_size < 3e8:
        from panns_inference import AudioTagging
        AudioTagging(checkpoint_path=None, device="cpu")   # downloads the checkpoint
    try:
        if not ONNX_MODEL.is_file():
            from review.cnn14 import export_onnx
            print("Converting the PANNs model for faster inference (first run only)...", file=sys.stderr)
            export_onnx(str(CHECKPOINT), ONNX_MODEL)
        import onnxruntime
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = options.inter_op_num_threads = 1
        session = onnxruntime.InferenceSession(str(ONNX_MODEL), options, providers=["CPUExecutionProvider"])
        return lambda windows: session.run(None, {"wave": windows})[0]
    except Exception as e:  # noqa: BLE001 - any problem with the fast path means the slow one
        print(f"onnxruntime unavailable ({type(e).__name__}: {e}); using torch.", file=sys.stderr)
    import torch
    from review.cnn14 import Cnn14
    torch.set_num_threads(1)
    model = Cnn14(str(CHECKPOINT))

    def run(windows):
        with torch.inference_mode():
            return model(torch.from_numpy(windows)).numpy()
    return run


def extract_wav_to_temp(input_path: str) -> str:
    """
    Extracts mono 32kHz WAV audio from any video/audio file using ffmpeg.
    Returns path to a temp .wav file. Caller is responsible for cleanup.
    """
    fd, wav_path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    try:
        extract_audio(input_path, wav_path, sample_rate=SAMPLE_RATE)
    except Exception:
        os.remove(wav_path)
        raise
    return wav_path


def load_audio_file(file_path: str, target_sr: int = SAMPLE_RATE) -> tuple[np.ndarray, int]:
    """
    Fast audio loader using soundfile (raw PCM read, ~65x faster than librosa.load).
    Falls back to librosa.resample only when the file's sample rate differs
    from the PANNs target rate.
    """
    audio, sr = sf.read(file_path, dtype='float32')
    if audio.ndim > 1:
        audio = np.mean(audio, axis=1)
    if sr != target_sr:
        import librosa
        audio = librosa.resample(audio, orig_sr=sr, target_sr=target_sr)
    return audio, target_sr


def window_starts(n_samples: int, sr: int, win_sec: float, hop_sec: float) -> list[int]:
    """Start sample of every fixed-length overlapping analysis window (always at least one)."""
    win_size = int(win_sec * sr)
    hop_size = int(hop_sec * sr)
    return list(range(0, max(1, n_samples - win_size + hop_size), hop_size))


def run_batched_inference(model, audio: np.ndarray, starts: list[int], win_size: int, batch_size: int = CHUNK):
    """
    Class probabilities [N, num_classes] of the windows at ``starts``.

    WORKERS threads each run ``batch_size`` windows at a time. A batch is sliced out of ``audio`` when its turn
    comes, so the overlapping windows (about 1 GB for a one-hour file) are never all held in memory at once.
    ``model`` maps a float32 array [B, win_size] to [B, num_classes].
    """
    from tqdm import tqdm

    def run(i: int) -> np.ndarray:
        batch_starts = starts[i:i + batch_size]
        batch = np.zeros((len(batch_starts), win_size), dtype=np.float32)
        for row, start in enumerate(batch_starts):
            chunk = audio[start:start + win_size]
            batch[row, :len(chunk)] = chunk  # a short last window is zero-padded
        return model(batch)

    all_probs = []
    with ThreadPoolExecutor(WORKERS) as pool, \
            tqdm(total=len(starts), desc="Inference progress", unit="windows", file=sys.stderr) as pbar:
        for probs in pool.map(run, range(0, len(starts), batch_size)):
            all_probs.append(probs)
            pbar.update(len(probs))
    return np.concatenate(all_probs)


def collect_hits(probs: np.ndarray, start_times: list, target_idx: dict, threshold: float):
    hits = []
    for row_idx, row in enumerate(probs):
        t = start_times[row_idx]
        for class_name, ci in target_idx.items():
            conf = float(row[ci])
            if conf > threshold:
                hits.append({"time": round(t, 2), "class": class_name, "confidence": round(conf, 3)})
    return hits


def merge_hits(hits: list, win_sec: float, gap_thresh: float = 1.0, min_duration: float = 0.0):
    """
    Merges overlapping/adjacent hits of the same class into single segments.
    """
    hits = sorted(hits, key=lambda h: (h["class"], h["time"]))
    merged = []
    for h in hits:
        if (merged
                and h["class"] == merged[-1]["class"]
                and h["time"] - merged[-1]["end"] <= gap_thresh):
            merged[-1]["end"] = max(merged[-1]["end"], h["time"] + win_sec)
            merged[-1]["confidence"] = max(merged[-1]["confidence"], h["confidence"])
        else:
            merged.append({
                "start": h["time"],
                "end": h["time"] + win_sec,
                "class": h["class"],
                "confidence": h["confidence"],
            })

    if min_duration > 0:
        merged = [m for m in merged if (m["end"] - m["start"]) >= min_duration]

    merged.sort(key=lambda m: m["start"])
    return merged


def summarize_detected_classes(probs: np.ndarray, start_times: list, top_k: int = 15, min_conf: float = 0.05):
    """
    Finds the highest confidence sound classes detected across all windows in the file.
    """
    labels = load_labels()
    max_probs = np.max(probs, axis=0)
    top_indices = np.argsort(max_probs)[::-1]

    summary = []
    for idx in top_indices:
        conf = float(max_probs[idx])
        if conf < min_conf:
            break
        best_win = int(np.argmax(probs[:, idx]))
        peak_time = start_times[best_win]
        summary.append({"class": labels[idx], "max_confidence": round(conf, 3), "peak_time": round(peak_time, 2)})
        if top_k and len(summary) >= top_k:
            break
    return summary


def main():
    parser = argparse.ArgumentParser(description="Detect unwanted noise events in a video/audio file.")
    parser.add_argument("input", nargs="?", help="Path to input video or audio file")
    parser.add_argument("--list-classes", nargs="?", const="",
                        help="List or search available PANNs/AudioSet labels (optional search filter)")
    parser.add_argument("--json-out", help="Optional path to output JSON (default: None, prints to terminal only)")
    parser.add_argument("--threshold", type=float, default=0.15, help="Confidence threshold (default: 0.15)")
    parser.add_argument("--win-sec", type=float, default=2.0, help="Window size in seconds (default: 2.0)")
    parser.add_argument("--hop-sec", type=float, default=1.0, help="Hop size in seconds (default: 1.0)")
    parser.add_argument("--batch-size", type=int, default=CHUNK,
                        help=f"Windows per inference call, per worker (default: {CHUNK})")
    parser.add_argument("--gap-thresh", type=float, default=1.0, help="Max gap (sec) to merge adjacent hits of the same class (default: 1.0)")
    parser.add_argument("--min-duration", type=float, default=0.15, help="Drop merged segments shorter than this, in seconds (default: 0.15)")
    parser.add_argument("--classes", nargs="*",
                         help="Override target class names (case-insensitive search or exact label name)")
    parser.add_argument("--all-classes", action="store_true",
                        help="Flag events for ALL 527 sound classes exceeding threshold (not just target list)")
    parser.add_argument("--top-classes", type=int, default=3,
                        help="Number of top detected sound classes across the entire file to display in summary (default: 3, 0 to disable)")
    args = parser.parse_args()

    labels = load_labels()

    if args.list_classes is not None:
        query = args.list_classes.strip().lower()
        matched = [lbl for lbl in labels if query in lbl.lower()] if query else labels
        print(f"Found {len(matched)} matching class(es):")
        for lbl in matched:
            print(f"  - {lbl}")
        return

    if not args.input:
        parser.error("the following arguments are required: input")

    input_path = args.input

    # Resolve class names (case-insensitive lookup)
    if args.all_classes:
        target_classes = labels
    else:
        label_map = {lbl.lower(): lbl for lbl in labels}
        requested_classes = args.classes if args.classes else DEFAULT_TARGET_CLASSES

        target_classes = []
        missing = []
        for c in requested_classes:
            if c in labels:
                target_classes.append(c)
            elif c.lower() in label_map:
                target_classes.append(label_map[c.lower()])
            else:
                missing.append(c)

        if missing:
            print(f"Error: unknown class name(s): {missing}", file=sys.stderr)
            print("Use --list-classes <query> to search available AudioSet labels.", file=sys.stderr)
            sys.exit(1)

    target_idx = {c: labels.index(c) for c in target_classes}

    input_path = os.path.expanduser(input_path)
    ext = os.path.splitext(input_path)[1].lower()
    temp_wav = None
    if ext == ".wav":
        wav_path = input_path
    else:
        print(f"Extracting audio from {input_path} ...", file=sys.stderr)
        temp_wav = extract_wav_to_temp(input_path)
        wav_path = temp_wav

    try:
        print("Loading audio...", file=sys.stderr)
        audio, sr = load_audio_file(wav_path, target_sr=SAMPLE_RATE)

        win_size = int(args.win_sec * sr)
        starts = window_starts(len(audio), sr, args.win_sec, args.hop_sec)
        start_times = [start / sr for start in starts]
        print(f"{len(starts)} windows to process", file=sys.stderr)

        print("Loading PANNs model (CPU)...", file=sys.stderr)
        model = load_model()

        print("Running inference...", file=sys.stderr)
        probs = run_batched_inference(model, audio, starts, win_size, args.batch_size)

        # Show top detected classes across all 527 AudioSet classes in the entire audio
        if args.top_classes > 0:
            top_summary = summarize_detected_classes(probs, start_times, top_k=args.top_classes)
            print("\n" + colorize("--- Top Detected Sounds in File (Overall) ---", Colors.BOLD + Colors.CYAN))
            for i, item in enumerate(top_summary, 1):
                time_str = format_timestamp(item["peak_time"], decimals=2)
                print(f"  {i:2d}. {item['class']:<30} max conf: {item['max_confidence']:.2f} (peak at {time_str} / {item['peak_time']:.2f}s)")
            print("-" * 50)

        raw_hits = collect_hits(probs, start_times, target_idx, args.threshold)
        segments = merge_hits(raw_hits, args.win_sec, args.gap_thresh, args.min_duration)

        if args.json_out:
            with open(args.json_out, "w") as f:
                json.dump(segments, f, indent=2)

        print("\n" + "=" * 80)
        print(colorize("AUDIO REVIEW INSPECTION REPORT", Colors.BOLD + Colors.HEADER))
        print("=" * 80)
        print(f"File Path:       {os.path.abspath(input_path)}")
        print(f"Threshold:       {args.threshold}")
        print(f"Target Classes:  {len(target_classes)} class(es) monitored")
        print("-" * 80)

        if not segments:
            print(colorize(f"✅ SUCCESS: No unwanted noise events detected above threshold ({args.threshold})!", Colors.BOLD + Colors.GREEN))
        else:
            print(colorize(f"⚠️  FLAGGED AUDIO EVENTS ({len(segments)}):", Colors.BOLD + Colors.WARNING))
            print()
            for idx, s in enumerate(segments, 1):
                t_start = format_timestamp(s['start'], decimals=2)
                t_end = format_timestamp(s['end'], decimals=2)
                dur = s['end'] - s['start']
                time_range = f"{t_start} --> {t_end}"
                sec_range = f"[{s['start']:.2f}s to {s['end']:.2f}s]"
                print(f"  {idx:2d}. {time_range:<22} {sec_range:<20} Duration: {dur:.2f}s | {s['class']:<20} (conf: {s['confidence']:.2f})")
            print()
            print(colorize("Note: Review these timestamps in your video/audio editor to cut out flagged noise.", Colors.DIM))

        print("=" * 80)

    finally:
        if temp_wav and os.path.exists(temp_wav):
            os.remove(temp_wav)


if __name__ == "__main__":
    main()