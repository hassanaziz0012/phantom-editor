"""The shared decode and the shorter FFT must give the checks exactly what they measured before."""

import numpy as np
import pytest

from qc import media
from shorts import qc as shorts_qc

from tests.conftest import ffmpeg


def test_one_decode_gives_the_same_pixels(tmp_path):
    video = tmp_path / "s.mp4"
    ffmpeg("-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=2.4", "-c:v", "libx264", "-preset", "ultrafast",
           "-pix_fmt", "yuv420p", str(video))
    f = media.short_frames(video)
    assert np.array_equal(f.black, media.gray_frames(video, 36, 64))
    assert np.array_equal(f.face, media.gray_frames(video, 360, 640, vf_before=f"fps=1/{media.FACE_STEP}"))
    assert f.flash.shape == (72, shorts_qc.H, shorts_qc.W)
    assert (media.SHORT_VIEWS[0][:2]) == (shorts_qc.W, shorts_qc.H)
    pieces = [(0.0, 1.2, "face"), (1.2, 2.4, "stacked")]
    assert shorts_qc.find_flashes(video, pieces, f.flash) == shorts_qc.find_flashes(video, pieces)


@pytest.mark.parametrize("shift", [0, 37, -480, 11999])
def test_lag_is_exact(shift):
    rng = np.random.default_rng(3)
    x = rng.standard_normal(20 * 48000 + 24000).astype(np.float32)
    a, b = x[12000:12000 + 20 * 48000], x[12000 - shift:12000 - shift + 20 * 48000]
    lag, corr = media.lag_seconds(a, b, 48000, max_lag=0.25)
    assert round(lag * 48000) == shift and corr > 0.98


def test_sfx_lanes_place_every_effect():
    import sys
    from shared.paths import REPO_ROOT
    sys.path.insert(0, str(REPO_ROOT / "broll_kit" / "scripts"))
    from plumbing.assemble import RATE, sfx_lanes
    rng = np.random.default_rng(1)
    sfx = [["f", round(float(s), 3), round(float(d), 3), 1.0] for s, d in zip(rng.uniform(0, 60, 200), rng.uniform(0.05, 2, 200))]
    lanes, where = sfx_lanes(sfx)
    assert sorted(i for lane in lanes for i in lane) == list(range(200))
    for lane in lanes:
        t = 0
        for i in lane:
            gap, length = where[i]
            assert gap >= 0
            assert abs((t + gap) / RATE - sfx[i][1]) < 1.5 / RATE
            assert abs(length / RATE - sfx[i][2]) < 1.5 / RATE
            t += gap + length
