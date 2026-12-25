"""H.264 encoding on the Intel iGPU (VAAPI), with libx264 as the fallback.

The machine's i5-4460S iGPU encodes through VAAPI; the GTX 660 beside it runs nouveau
and can't encode. Which of the two is /dev/dri/renderD128 and which is renderD129 depends
on the boot (the kernel numbers them in probe order), so the node is looked up by vendor. Encoding there is ~2x
faster than x264 veryfast and leaves the CPU free (heavy jobs are capped at 3 of
the 4 cores, see broll_kit/heavy.sh).

A/V sync: frames are always decoded and filtered in software and only uploaded
to the GPU as the last filter (``VAAPI_UPLOAD``), after the graph has already
put every frame on its final timestamp (fps/select/setpts). The encoder then
sees a plain constant-frame-rate stream, the same input x264 gets. (Hardware
*decode* in front of select/setpts on the VFR-capable OBS path was what the
reverted 2026-09 attempt did.)

``PHANTOM_X264=1`` forces software; ``PHANTOM_VAAPI_DEVICE`` picks another node.
A copy of this logic lives in broll_kit/scripts/plumbing/hwenc.py (the kit's
scripts are copied into each project and can't import the repo).
"""

import functools
import glob
import json
import os
import subprocess


def intel_render_node(sysfs: str = "/sys/class/drm") -> str:
    """The Intel GPU's /dev/dri/renderD* node ("" when there is none)."""
    for vendor in sorted(glob.glob(f"{sysfs}/renderD*/device/vendor")):
        try:
            with open(vendor) as f:
                if f.read().strip() == "0x8086":
                    return f"/dev/dri/{vendor.split('/')[-3]}"
        except OSError:
            continue
    return ""


VAAPI_DEVICE = os.environ.get("PHANTOM_VAAPI_DEVICE") or intel_render_node()

# Append as the last filter of the video chain that feeds h264_vaapi.
VAAPI_UPLOAD = "format=nv12,hwupload"

# BT.709 limited-range tags: VAAPI doesn't carry the input frames' colour tags into
# the stream like x264 does, and players guess BT.601 for untagged streams.
BT709_TAGS = ["-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"]


@functools.cache
def vaapi_ok() -> bool:
    """True if h264_vaapi can encode on VAAPI_DEVICE (and PHANTOM_X264 isn't set)."""
    if os.environ.get("PHANTOM_X264") == "1" or not os.path.exists(VAAPI_DEVICE):
        return False
    try:
        r = subprocess.run(
            ["ffmpeg", "-v", "error", "-vaapi_device", VAAPI_DEVICE, "-f", "lavfi",
             "-i", "testsrc=size=320x240:rate=30", "-frames:v", "5",
             "-vf", VAAPI_UPLOAD, "-c:v", "h264_vaapi", "-f", "null", "-"],
            capture_output=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def vaapi_input_args() -> list[str]:
    """Global args that open the VAAPI device; put them before the first -i."""
    return ["-vaapi_device", VAAPI_DEVICE]


def vaapi_video_args(qp: int, gop: int = 30) -> list[str]:
    """h264_vaapi in constant-QP mode with a fixed GOP, BT.709-tagged."""
    return ["-c:v", "h264_vaapi", "-qp", str(qp), "-g", str(gop), "-keyint_min", str(gop), *BT709_TAGS]


def vaapi_decode_args() -> list[str]:
    """Hardware decode for analysis-only passes. Follow with ``scale_vaapi=...,hwdownload,format=nv12``."""
    return ["-hwaccel", "vaapi", "-hwaccel_device", VAAPI_DEVICE, "-hwaccel_output_format", "vaapi"]


@functools.lru_cache(maxsize=64)
def gpu_frames_ok(video: str) -> bool:
    """True if ``video`` can stay on the iGPU from decode to encode and come out as the CPU path would make it.

    Only 8-bit 4:2:0 H.264 tagged BT.709 limited range, without a rotation tag (what OBS records): anything
    else needs a pixel or colour conversion, or ffmpeg's auto-rotate, and those can't run on GPU frames.
    """
    if not vaapi_ok():
        return False
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_streams", "-of", "json",
                            str(video)], capture_output=True, text=True, check=True)
        s = json.loads(r.stdout)["streams"][0]
    except (OSError, subprocess.CalledProcessError, ValueError, LookupError):
        return False
    rotated = any(d.get("rotation") for d in s.get("side_data_list", [])) or s.get("tags", {}).get("rotate")
    return (s.get("codec_name") == "h264" and s.get("pix_fmt") == "yuv420p" and s.get("color_range") == "tv"
            and s.get("color_space") == "bt709"
            and s.get("field_order", "progressive") in ("progressive", "unknown") and not rotated)


def gpu_frames_input_args() -> list[str]:
    """Put before the ``-i`` of a ``gpu_frames_ok`` video: its frames are decoded on the iGPU and stay there.

    fps, select, setpts, trim and split only touch timestamps, so they work on GPU frames; use scale_vaapi to
    resize and h264_vaapi to encode, with no hwupload. ~1.5x faster than decoding on the CPU and uploading.
    The extra surfaces cover the frames fps/split hold on to.
    """
    return ["-init_hw_device", f"vaapi=igpu:{VAAPI_DEVICE}", "-filter_hw_device", "igpu",
            "-hwaccel", "vaapi", "-hwaccel_device", "igpu", "-hwaccel_output_format", "vaapi",
            "-extra_hw_frames", "16"]


def hw_decode_args() -> list[str]:
    """iGPU decode with the frames downloaded to system memory, for analysis passes with CPU filters.

    H.264 decoding is bit-exact, so the filters see the same pixels as with a CPU decode (and the
    thresholds tuned on it still hold); the CPU is spared the decode. Empty when VAAPI is unavailable.
    Callers should retry without it if ffmpeg fails (e.g. a codec the iGPU can't decode).
    """
    return ["-hwaccel", "vaapi", "-hwaccel_device", VAAPI_DEVICE] if vaapi_ok() else []


def run_ffmpeg_hw(args: list[str], **kwargs) -> subprocess.CompletedProcess:
    """``subprocess.run(["ffmpeg", *hw_decode_args(), *args])``, retried without the iGPU if it fails.

    ``args`` start with the input options (e.g. ["-ss", t, "-i", video, ...]). ``check=True`` applies to the
    final attempt only.
    """
    check = kwargs.pop("check", False)
    hw = hw_decode_args()
    if hw:
        r = subprocess.run(["ffmpeg", *hw, *args], **kwargs)
        if r.returncode == 0:
            return r
    return subprocess.run(["ffmpeg", *args], check=check, **kwargs)
