"""Intel iGPU (VAAPI) H.264 encode/decode for the kit's ffmpeg passes, with x264 / CPU decode as the fallback.

A copy of shared/hwenc.py: the kit's scripts are copied into each project and can't import the repo.
BROLL_X264=1 (or PHANTOM_X264=1) forces software; PHANTOM_VAAPI_DEVICE picks another render node.
"""
import functools
import glob
import os
import subprocess


def intel_render_node(sysfs='/sys/class/drm'):
    """The Intel GPU's /dev/dri/renderD* node ('' when there is none). Its number changes between boots."""
    for vendor in sorted(glob.glob(sysfs + '/renderD*/device/vendor')):
        try:
            with open(vendor) as f:
                if f.read().strip() == '0x8086':
                    return '/dev/dri/' + vendor.split('/')[-3]
        except OSError:
            continue
    return ''


VAAPI_DEVICE = os.environ.get('PHANTOM_VAAPI_DEVICE') or intel_render_node()
VAAPI_UPLOAD = 'format=nv12,hwupload'
BT709 = ['-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709']


@functools.lru_cache(maxsize=None)
def vaapi_ok():
    """True if h264_vaapi can encode on VAAPI_DEVICE (and software isn't forced)."""
    if os.environ.get('BROLL_X264') == '1' or os.environ.get('PHANTOM_X264') == '1' or not os.path.exists(VAAPI_DEVICE):
        return False
    try:
        r = subprocess.run(['ffmpeg', '-v', 'error', '-vaapi_device', VAAPI_DEVICE, '-f', 'lavfi',
                            '-i', 'testsrc=size=320x240:rate=30', '-frames:v', '5', '-vf', VAAPI_UPLOAD,
                            '-c:v', 'h264_vaapi', '-f', 'null', '-'], capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def encode_args(qp, gop=30):
    """h264_vaapi at constant QP, BT.709-tagged. Put VAAPI_UPLOAD last on the encoded video chain."""
    return ['-c:v', 'h264_vaapi', '-qp', str(qp), '-g', str(gop), '-keyint_min', str(gop)] + BT709


def decode_args():
    """Hardware decode with the frames downloaded to system memory, so every CPU filter after it is unchanged
    (H.264 decoding is bit-exact, so the pixels are the same as a CPU decode). Put before an -i."""
    return ['-hwaccel', 'vaapi', '-hwaccel_device', VAAPI_DEVICE] if vaapi_ok() else []


def decode_scaled(w, h):
    """(input args, filters) that decode on the iGPU and shrink there to w x h, so only the small frames are
    copied back and scaled further on the CPU. For measurements that shrink the picture anyway."""
    if not vaapi_ok():
        return None
    return (['-hwaccel', 'vaapi', '-hwaccel_device', VAAPI_DEVICE, '-hwaccel_output_format', 'vaapi'],
            'scale_vaapi=w=%d:h=%d:mode=hq,hwdownload,format=nv12,' % (w, h))


def vaapi_input_args():
    """Opens the VAAPI device for the encoder's hwupload; put before the first -i."""
    return ['-vaapi_device', VAAPI_DEVICE]
