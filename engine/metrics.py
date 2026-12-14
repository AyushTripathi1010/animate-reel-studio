"""Image and video measurements shared by the direction checker, the golden gate and the tests.

    ssim(a, b) -> float                   # mean SSIM of two greyscale (or RGB) images, 7x7 uniform window
    iter_video_gray(path, size=None)      # yields uint8 greyscale frames decoded by ffmpeg
    probe(path) -> dict                   # ffprobe summary: size, fps, codecs, profile, pix_fmt, audio rate/channels
    frame_diff(a, b) -> float             # mean absolute difference (0..255)
    components(mask) -> list[int]         # pixel counts of the 8-connected blobs of a boolean mask, largest first
    label(mask) -> (labels, sizes)        # the same blobs as a label image
"""
import json
import shutil
import subprocess
from fractions import Fraction

import numpy as np

FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


def _gray(a):
    a = np.asarray(a, np.float64)
    if a.ndim == 3:
        a = a[..., :3] @ np.array([.299, .587, .114])
    return a


def _box(a, k):
    """Mean over k x k windows ('valid' region) with integral images."""
    c = np.pad(a, ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    return (c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) / (k * k)


def ssim(a, b, k=7, L=255.0):
    """Mean structural similarity (Wang et al. 2004) with a k x k uniform window, as skimage's default."""
    x, y = _gray(a), _gray(b)
    if x.shape != y.shape:
        raise ValueError(f"shape mismatch {x.shape} vs {y.shape}")
    c1, c2 = (.01 * L) ** 2, (.03 * L) ** 2
    mx, my = _box(x, k), _box(y, k)
    n = k * k
    cov = n / (n - 1)
    vx = (_box(x * x, k) - mx * mx) * cov
    vy = (_box(y * y, k) - my * my) * cov
    vxy = (_box(x * y, k) - mx * my) * cov
    s = ((2 * mx * my + c1) * (2 * vxy + c2)) / ((mx * mx + my * my + c1) * (vx + vy + c2))
    return float(s.mean())


def label(mask):
    """8-connected components of a 2-D boolean mask -> (labels int32 array, 0 = background, ids 1..n;
    sizes {id: pixel count}). Run-length union-find, no scipy."""
    m = np.asarray(mask, bool)
    parent, sizes, allruns = [], [], []

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    runs_prev = []                      # (start, end, label) of the previous row, end exclusive
    for y, row in enumerate(m):
        if not row.any():
            runs_prev = []
            continue
        d = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
        starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
        runs = []
        j = 0
        for a, b in zip(starts.tolist(), ends.tolist()):
            lab = None
            while j < len(runs_prev) and runs_prev[j][1] < a:        # ends before column a-1: cannot touch
                j += 1
            jj = j
            while jj < len(runs_prev) and runs_prev[jj][0] <= b:       # 8-connected: [a-1, b] overlaps
                r = find(runs_prev[jj][2])
                if lab is None:
                    lab = r
                elif r != lab:
                    parent[r] = lab
                    sizes[lab] += sizes[r]
                    sizes[r] = 0
                jj += 1
            if lab is None:
                lab = len(parent)
                parent.append(lab)
                sizes.append(0)
            sizes[lab] += b - a
            runs.append((a, b, lab))
            allruns.append((y, a, b, lab))
        runs_prev = runs
    roots = {}
    out = np.zeros(m.shape, np.int32)
    for y, a, b, lab in allruns:
        r = find(lab)
        rid = roots.setdefault(r, len(roots) + 1)
        out[y, a:b] = rid
    return out, {rid: sizes[r] for r, rid in roots.items()}


def components(mask):
    """Sizes of the 8-connected blobs of a boolean mask, largest first. Used by the rig gate: a figure whose
    every forearm connects to its hand is one blob (comic marks such as a sweat drop are separate on purpose)."""
    return sorted(label(mask)[1].values(), reverse=True)


def frame_diff(a, b):
    return float(np.abs(_gray(a) - _gray(b)).mean())


def probe(path):
    out = subprocess.run([FFPROBE, "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                         capture_output=True, text=True, check=True).stdout
    j = json.loads(out)
    v = next((s for s in j["streams"] if s["codec_type"] == "video"), {})
    a = next((s for s in j["streams"] if s["codec_type"] == "audio"), {})
    fps = float(Fraction(v["r_frame_rate"])) if v.get("r_frame_rate") else None
    return {"width": v.get("width"), "height": v.get("height"), "fps": fps, "vcodec": v.get("codec_name"),
            "profile": v.get("profile"), "pix_fmt": v.get("pix_fmt"), "color_primaries": v.get("color_primaries"),
            "color_transfer": v.get("color_transfer"), "color_space": v.get("color_space"),
            "nb_frames": int(v["nb_frames"]) if v.get("nb_frames") else None,
            "acodec": a.get("codec_name"), "sample_rate": int(a["sample_rate"]) if a.get("sample_rate") else None,
            "channels": a.get("channels"), "abitrate": int(a["bit_rate"]) if a.get("bit_rate") else None,
            "vbitrate": int(v["bit_rate"]) if v.get("bit_rate") else None,
            "duration": float(j["format"]["duration"]) if j.get("format", {}).get("duration") else None}


def iter_video_gray(path, size=None):
    """Yield greyscale uint8 frames (H, W). size=(w, h) scales in ffmpeg (area filter)."""
    p = probe(path)
    w, h = size or (p["width"], p["height"])
    vf = ["-vf", f"scale={w}:{h}:flags=area"] if size else []
    proc = subprocess.Popen([FFMPEG, "-v", "error", "-i", str(path), *vf, "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    n = w * h
    try:
        while True:
            buf = proc.stdout.read(n)
            if len(buf) < n:
                break
            yield np.frombuffer(buf, np.uint8).reshape(h, w)
    finally:
        proc.stdout.close(); proc.wait()


def read_video_gray(path, size=None):
    return list(iter_video_gray(path, size))


def video_ssim(a_path, b_path, size=None, every=1):
    """-> dict(frames_a, frames_b, min, mean) comparing two videos frame by frame (every n-th frame)."""
    vals, na, nb = [], 0, 0
    ia, ib = iter_video_gray(a_path, size), iter_video_gray(b_path, size)
    for k, (fa, fb) in enumerate(zip(ia, ib)):
        na += 1; nb += 1
        if k % every == 0:
            vals.append(ssim(fa, fb))
    na += sum(1 for _ in ia); nb += sum(1 for _ in ib)
    return {"frames_a": na, "frames_b": nb, "min": min(vals) if vals else None,
            "mean": float(np.mean(vals)) if vals else None}
