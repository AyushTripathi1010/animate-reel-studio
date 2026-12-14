"""Golden renders of the legacy (format 1) episodes for the "legacy look never changes" gate.

    python tools/golden.py make  [--out DIR]          # render goldens: MP4s (synthetic voice) + PNG frames
    python tools/golden.py check [--out DIR] [--min 0.99]   # re-render and compare with SSIM

Audio is synthetic and deterministic (a buzzy vowel per line, length from the dialogue), so the gate never
depends on the user's recordings. MP4 goldens live in videos/goldens/legacy/ (gitignored); a few PNG frames
per shot live in tests/golden/legacy/ for the fast pytest gate (tests/test_engine_v2_legacy.py).
"""
import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import schema, render, SR  # noqa: E402
from engine.metrics import video_ssim  # noqa: E402

LEGACY = ["episodes/part1.yaml", "samples/horror_sample.yaml", "samples/motivational_sample.yaml"]
VIDEO_DIR = ROOT / "videos" / "goldens" / "legacy"
FRAME_DIR = ROOT / "tests" / "golden" / "legacy"
# frame points per shot for the PNG goldens: fraction of the (preview) shot length
FRAME_POINTS = (0.0, 0.5)
FRAME_SCALE = 4      # PNG goldens are greyscale at quarter size (180x320) to keep the repo small


def synth_line(dialogue, sr=SR):
    """Deterministic voice-like buzz: harmonics of 140 Hz with a syllable envelope."""
    secs = render.estimate_voiced(dialogue)
    t = np.arange(int(secs * sr)) / sr
    v = sum(np.sin(2 * np.pi * 140 * h * t) / h for h in range(1, 6))
    env = np.abs(np.sin(np.pi * t * 4.5)) ** 1.5
    a = (v * env * .3).astype(np.float32)
    pad = np.zeros(int(.15 * sr), np.float32)
    return np.concatenate([pad, a, pad])


def write_audio(ep_path, audio_dir):
    ep = schema.load_episode(ROOT / ep_path)
    audio_dir.mkdir(parents=True, exist_ok=True)
    for s in ep["shots"]:
        if s.get("speaker"):
            sf.write(str(audio_dir / f"{s['id']}.wav"), synth_line(s.get("dialogue", "")), SR)
    return ep


def golden_frames(ep_path):
    """-> [(name, shot_index, t)] for the PNG goldens of one episode."""
    R = render.prepare(ROOT / ep_path)
    lens = render.preview_lengths(R)
    out = []
    for i, (s, d) in enumerate(zip(R["shots"], lens)):
        for p in FRAME_POINTS:
            out.append((f"{R['ep']['id']}__{i:02d}_{s['id']}__{int(p * 100):03d}.png", i, round(d * p, 4)))
    return out


def frame_array(ep_path, i, t, scale=FRAME_SCALE):
    """Render one legacy preview frame and return it greyscale, downscaled by mean pooling, as uint8."""
    from PIL import Image
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "f.png"
        render.render_shot_preview(ROOT / ep_path, i, p, t=t)
        im = Image.open(p).convert("RGB")
    a = np.asarray(im, np.float32) @ np.array([.299, .587, .114], np.float32)
    h, w = a.shape[0] // scale, a.shape[1] // scale
    a = a[:h * scale, :w * scale].reshape(h, scale, w, scale).mean((1, 3))
    return np.clip(a + .5, 0, 255).astype(np.uint8)


def make(out_dir, frames=True, videos=True):
    from PIL import Image
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {}
    if frames:
        FRAME_DIR.mkdir(parents=True, exist_ok=True)
        for ep in LEGACY:
            for name, i, t in golden_frames(ep):
                Image.fromarray(frame_array(ep, i, t)).save(FRAME_DIR / name, optimize=True)
    if videos:
        for ep in LEGACY:
            with tempfile.TemporaryDirectory() as td:
                e = write_audio(ep, Path(td))
                t0 = time.time()
                r = render.render_episode(ROOT / ep, Path(td), out_dir / f"{e['id']}.mp4")
                report[e["id"]] = {"duration": r["duration"], "render_seconds": round(time.time() - t0, 2)}
        (out_dir / "golden.json").write_text(json.dumps(report, indent=1))
    return report


def check(golden_dir, min_ssim=.99, work=None):
    golden_dir = Path(golden_dir)
    work = Path(work or tempfile.mkdtemp(prefix="legacy_gate_"))
    work.mkdir(parents=True, exist_ok=True)
    res = {}
    for ep in LEGACY:
        with tempfile.TemporaryDirectory() as td:
            e = write_audio(ep, Path(td))
            t0 = time.time()
            r = render.render_episode(ROOT / ep, Path(td), work / f"{e['id']}.mp4")
            secs = time.time() - t0
        v = video_ssim(golden_dir / f"{e['id']}.mp4", work / f"{e['id']}.mp4")
        res[e["id"]] = {"frames_golden": v["frames_a"], "frames_new": v["frames_b"], "ssim_min": round(v["min"], 5),
                        "ssim_mean": round(v["mean"], 5), "render_seconds": round(secs, 2),
                        "duration": r["duration"], "pass": v["frames_a"] == v["frames_b"] and v["min"] >= min_ssim}
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["make", "check", "frames"])
    ap.add_argument("--out", default=str(VIDEO_DIR))
    ap.add_argument("--min", type=float, default=.99)
    a = ap.parse_args(argv)
    if a.cmd == "make":
        print(json.dumps(make(a.out), indent=1))
    elif a.cmd == "frames":
        make(a.out, frames=True, videos=False)
    else:
        r = check(a.out, a.min)
        print(json.dumps(r, indent=1))
        return 0 if all(v["pass"] for v in r.values()) else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
