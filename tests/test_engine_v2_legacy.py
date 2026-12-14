"""Engine v2 G0: format-1 episodes (Part 1 and the samples) keep their exact look.

Golden frames were rendered at G0 with the engine before any v2 change (tools/golden.py, greyscale, quarter
size, frame 0 and the middle of every shot). SSIM must stay >= 0.99. The full-video gate (every frame of the
three episodes against videos/goldens/legacy/*.mp4) runs with REEL_SLOW_GATES=1 or `python tools/golden.py check`.
"""
import os
import sys

import numpy as np
import pytest

from engine import ROOT
from engine.metrics import ssim

sys.path.insert(0, str(ROOT / "tools"))
import golden  # noqa: E402

CASES = [(ep, name, i, t) for ep in golden.LEGACY for (name, i, t) in golden.golden_frames(ep)]


def test_golden_set_complete():
    assert len(CASES) == 2 * (12 + 7 + 7)
    for _, name, _, _ in CASES:
        assert (golden.FRAME_DIR / name).exists(), name


@pytest.mark.parametrize("ep,name,i,t", CASES, ids=[c[1] for c in CASES])
def test_legacy_frame_matches_golden(ep, name, i, t):
    from PIL import Image
    want = np.asarray(Image.open(golden.FRAME_DIR / name))
    got = golden.frame_array(ep, i, t)
    assert ssim(want, got) >= .99


@pytest.mark.skipif(not os.environ.get("REEL_SLOW_GATES") or not (golden.VIDEO_DIR / "part1.mp4").exists(),
                    reason="slow full-video gate: set REEL_SLOW_GATES=1 (needs videos/goldens/legacy)")
def test_legacy_full_videos_match_golden(tmp_path):
    res = golden.check(golden.VIDEO_DIR, .99, work=tmp_path)
    for k, v in res.items():
        assert v["pass"], (k, v)
