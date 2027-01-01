"""Shrink the raw video before the Colab upload: keep only the GOPs around the speech.

The Colab upload is bound by the home uplink, and roughly a third to a half of
a raw recording is silence or cut takes that the encode step throws away. Once the speech step
knows the speech intervals, ``build_precut`` stream-copies (no re-encode) the
keyframe-aligned spans that cover them, video only, into one file. Every span
starts and ends on a keyframe, so the copy holds exactly the source's frames
with their spacing, and ``remap`` moves each speech interval to where its span
landed in the new file. The encode step's fps/select/setpts graph then picks the very
same frames out of the precut file as out of the raw (checked frame by frame
with framemd5 when this was written).

Any doubt (no keyframe index, a variable frame rate, a packet count that does
not add up) returns None, and the whole raw is uploaded as before.
"""

import subprocess
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from pathlib import Path

from video_editing.utils import print_info, print_warning

# Kept around each speech interval before widening to keyframes: the fps filter
# looks at neighbouring frames, and this keeps every span edge far from a cut.
MARGIN = 1.0
# Not worth a second file for less than this share of the raw saved.
MIN_SAVING = 0.10


@dataclass(frozen=True)
class Precut:
    path: Path
    # (source start, source end, offset in the precut file) per span, in order.
    spans: list[tuple[float, float, float]]
    saved_fraction: float

    def remap(self, intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
        """Source-time intervals -> the same intervals on the precut file's timeline."""
        out = []
        for start, end in intervals:
            for s0, s1, offset in self.spans:
                if s0 <= start and end <= s1:
                    out.append((start - s0 + offset, end - s0 + offset))
                    break
            else:
                raise ValueError(f"interval {start:.3f}-{end:.3f} is not inside a precut span")
        return out


def _video_packets(video: Path) -> tuple[list[float], int, float, str]:
    """(keyframe times, packet count, duration, r_frame_rate) of the first video stream, read without decoding."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,flags",
         "-of", "csv=p=0", str(video)],
        capture_output=True, text=True, check=True,
    ).stdout
    keys, count, last = [], 0, 0.0
    for line in out.splitlines():
        pts, _, flags = line.partition(",")
        try:
            t = float(pts)
        except ValueError:
            continue
        count += 1
        last = max(last, t)
        if "K" in flags:
            keys.append(t)
    rate = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate,avg_frame_rate",
         "-of", "csv=p=0", str(video)], capture_output=True, text=True, check=True,
    ).stdout.strip()
    return sorted(set(keys)), count, last, rate


def _spans(intervals, keys: list[float], end_of_file: float) -> list[tuple[float, float]]:
    """Keyframe-aligned [start, end) spans covering every interval plus MARGIN, merged."""
    spans: list[list[float]] = []
    for start, end in intervals:
        i = bisect_right(keys, max(0.0, start - MARGIN)) - 1
        s0 = keys[max(i, 0)]
        j = bisect_left(keys, end + MARGIN)
        s1 = keys[j] if j < len(keys) else end_of_file
        if spans and s0 <= spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], s1)
        else:
            spans.append([s0, s1])
    return [(a, b) for a, b in spans]


def build_precut(video: Path, intervals: list[tuple[float, float]], fps: int, out: Path) -> Precut | None:
    """Write the speech spans of ``video`` to ``out``; None (and no file) when it isn't safe or worth it."""
    if not intervals:
        return None
    try:
        keys, packets, last_pts, rate = _video_packets(video)
    except (subprocess.CalledProcessError, OSError) as e:
        print_warning(f"Precut skipped: could not index {video.name} ({e}).")
        return None
    r_rate, _, avg_rate = rate.partition(",")
    frame = 1.0 / fps
    if r_rate != f"{fps}/1" or (avg_rate and avg_rate != r_rate) or len(keys) < 2:
        print_info(f"Precut skipped: {video.name} is not a constant {fps} fps stream with keyframes ({rate}).")
        return None
    # Keyframes must sit on the frame grid, so the copied spans keep it exactly.
    if any(abs(k * fps - round(k * fps)) > 1e-3 for k in keys):
        print_info("Precut skipped: the keyframes are off the frame grid.")
        return None
    end_of_file = last_pts + frame
    spans = _spans(intervals, keys, end_of_file)
    kept = sum(b - a for a, b in spans)
    saved = 1 - kept / end_of_file
    if saved < MIN_SAVING:
        print_info(f"Precut skipped: it would only save {saved:.0%} of the upload.")
        return None

    concat = out.with_suffix(".txt")
    lines = ["ffconcat version 1.0"]
    source = video.as_posix().replace("'", r"'\''")
    for a, b in spans:
        lines += [f"file '{source}'", f"inpoint {a:.6f}"]
        if b < end_of_file:
            lines.append(f"outpoint {b:.6f}")
    concat.write_text("\n".join(lines) + "\n")
    try:
        subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-f", "concat", "-safe", "0",
             "-i", str(concat), "-map", "0:v:0", "-c", "copy", "-f", "mp4", str(out)],
            check=True, capture_output=True,
        )
        expected = round(kept * fps)
        got = int(subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_packets", "-show_entries",
             "stream=nb_read_packets", "-of", "csv=p=0", str(out)],
            capture_output=True, text=True, check=True,
        ).stdout.strip() or 0)
    except (subprocess.CalledProcessError, OSError, ValueError) as e:
        print_warning(f"Precut failed ({e}); uploading the whole raw video.")
        out.unlink(missing_ok=True)
        return None
    finally:
        concat.unlink(missing_ok=True)
    if got != expected:
        print_warning(f"Precut has {got} frames, expected {expected}; uploading the whole raw video.")
        out.unlink(missing_ok=True)
        return None

    offsets, offset = [], 0.0
    for a, b in spans:
        offsets.append((a, b, offset))
        offset += b - a
    return Precut(out, offsets, saved)
