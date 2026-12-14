"""Frame strips and contact sheets for reviewing a render (video-direction skill §16/§17).

    python tools/frame_strip.py VIDEO [--out strip.png] [--fps 4] [--cols 8] [--overlay]
                                [--shots shots.png] [--keys DIR] [--key-times 0,1.5,3]

--fps      frames per second of video in the strip (default 4, the skill's minimum for studying reels)
--overlay  draw telemetry on the thumbnails (needs <video>.direction.json): safe box (cyan), face boxes (green
           inside the platform safe box, red outside), hand boxes (yellow), objects (magenta); format 2 also the
           rig: skeleton (white), ground line (orange), sole contacts (red), head centre (white dot), set pieces
           kept clear of faces (lilac). Everything is clipped to the thumbnail.
--shots    one row per shot: first, middle and last frame, labelled with the shot id (needs telemetry)
--keys     write full-size PNGs of key frames (the middle frame of every shot, or --key-times seconds)
"""
import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

import cairo
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import metrics, telemetry as tel_mod  # noqa: E402

BG = (.12, .12, .14)


def grab_frames(video, frame_numbers, size=None):
    """-> {frame_no: RGB uint8 array} decoded with ffmpeg's select filter (exact frame numbers)."""
    p = metrics.probe(video)
    w, h = size or (p["width"], p["height"])
    want = sorted(set(int(n) for n in frame_numbers))
    if not want:
        return {}
    out = {}
    for k in range(0, len(want), 60):          # keep the filter expression short
        chunk = want[k:k + 60]
        sel = "+".join(f"eq(n\\,{n})" for n in chunk)
        vf = f"select='{sel}'" + (f",scale={w}:{h}:flags=area" if size else "")
        r = subprocess.run([metrics.FFMPEG, "-v", "error", "-i", str(video), "-vf", vf, "-fps_mode", "passthrough",
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True)
        n = w * h * 3
        for i, fno in enumerate(chunk):
            buf = r.stdout[i * n:(i + 1) * n]
            if len(buf) == n:
                out[fno] = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    return out


def _surface(rgb):
    h, w = rgb.shape[:2]
    a = np.zeros((h, w, 4), np.uint8)
    a[..., 0], a[..., 1], a[..., 2], a[..., 3] = rgb[..., 2], rgb[..., 1], rgb[..., 0], 255
    return cairo.ImageSurface.create_for_data(bytearray(a.tobytes()), cairo.FORMAT_ARGB32, w, h)


def _overlay(c, tel, fno, k):
    """Draw telemetry boxes for frame fno; k = thumbnail px per output px. Clipped to the thumbnail: a framed-out
    character (a reverse close-up's partner) keeps its place in the world, far outside the frame."""
    if not tel or fno >= len(tel["frames"]):
        return
    c.save()
    c.rectangle(0, 0, tel["width"] * k, tel["height"] * k); c.clip()
    try:
        _overlay_boxes(c, tel, fno, k)
    finally:
        c.restore()


def _overlay_boxes(c, tel, fno, k):
    fr = tel["frames"][fno]
    sb = tel["safe_box"]
    c.set_line_width(1.2)
    c.set_source_rgba(0, .9, 1, .9)
    c.rectangle(sb[0] * k, sb[1] * k, (sb[2] - sb[0]) * k, (sb[3] - sb[1]) * k); c.stroke()

    def box(b, col):
        c.set_source_rgba(*col)
        c.rectangle(b[0] * k, b[1] * k, (b[2] - b[0]) * k, (b[3] - b[1]) * k); c.stroke()
    for ch in fr.get("chars", []):
        f = ch["face"]
        inside = f[0] >= sb[0] and f[1] >= sb[1] and f[2] <= sb[2] and f[3] <= sb[3]
        box(f, (.2, 1, .3, .95) if inside else (1, .2, .2, .95))
        for hb in ch.get("hands", []):
            box(hb, (1, .9, .1, .8))
        for fb in ch.get("feet", []):
            box(fb, (1, .5, 0, .8))
        _rig(c, ch.get("rig"), k)
    for o in fr.get("objs", []):
        if o.get("kind") != "fx":
            box(o["box"], (1, .2, 1, .8))
    for pc in fr.get("set", []):
        if not pc.get("hidden"):
            box(pc["box"], (.6, .6, 1, .7))            # S7 set pieces kept clear of faces (fans, lota)


BONES = (("pelvis", "chest"), ("chest", "neck"), ("shoulder", "elbow"), ("elbow", "hand"), ("hip", "knee"),
         ("knee", "ankle"))


def _rig(c, r, k):
    """S4 rig overlay: skeleton (white), ground line (orange) and each sole's contact (red tick)."""
    if not r or not r.get("j"):
        return
    j = r["j"]
    c.set_line_width(max(1.0, 2.2 * k * 2))
    c.set_source_rgba(1, 1, 1, .85)
    for a, b in BONES:
        if a not in j or b not in j:
            continue
        pa, pb = j[a], j[b]
        for i in range(max(len(pa), len(pb))):
            p, q = pa[min(i, len(pa) - 1)], pb[min(i, len(pb) - 1)]
            c.move_to(p[0] * k, p[1] * k); c.line_to(q[0] * k, q[1] * k)
    c.stroke()
    xs = [p[0] for p in j.get("ankle", [])]
    if xs:
        c.set_source_rgba(1, .55, 0, .95)
        c.move_to((min(xs) - 60) * k, r["ground"] * k); c.line_to((max(xs) + 60) * k, r["ground"] * k); c.stroke()
        c.set_source_rgba(1, .1, .1, .95)
        for x, y in zip(xs, r.get("sole", [])):
            c.move_to((x - 14) * k, y * k); c.line_to((x + 14) * k, y * k)
        c.stroke()
    hx, hy = r["head"]
    c.set_source_rgba(1, 1, 1, .9)
    c.arc(hx * k, hy * k, max(2.0, 5 * k * 2), 0, 2 * math.pi); c.fill()


def _label(c, x, y, text, size=13):
    c.select_font_face("Helvetica", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    c.set_font_size(size)
    c.set_source_rgb(.92, .92, .92)
    c.move_to(x, y); c.show_text(text)


def _shot_of(tel, fno):
    if not tel:
        return None
    for s in tel["shots"]:
        if s["start_frame"] <= fno < s["start_frame"] + s["frames"]:
            return s
    return None


def strip(video, out_png, fps=4.0, cols=8, thumb_w=180, overlay=False, tel=None):
    """Contact sheet of the whole video at `fps` frames per second. -> (out_png, number of thumbnails)."""
    p = metrics.probe(video)
    vfps, n_total = p["fps"], p["nb_frames"] or int(p["duration"] * p["fps"])
    step = max(1, int(round(vfps / fps)))
    fnos = list(range(0, n_total, step))
    tw = thumb_w
    th = int(round(tw * p["height"] / p["width"]))
    frames = grab_frames(video, fnos, (tw, th))
    rows = math.ceil(len(fnos) / cols)
    pad, lab = 6, 22
    sheet = cairo.ImageSurface(cairo.FORMAT_RGB24, cols * (tw + pad) + pad, rows * (th + lab + pad) + pad)
    c = cairo.Context(sheet)
    c.set_source_rgb(*BG); c.paint()
    k = tw / p["width"]
    for i, fno in enumerate(fnos):
        x, y = pad + (i % cols) * (tw + pad), pad + (i // cols) * (th + lab + pad)
        if fno in frames:
            c.save(); c.translate(x, y)
            c.set_source_surface(_surface(frames[fno]), 0, 0); c.paint()
            if overlay:
                _overlay(c, tel, fno, k)
            c.restore()
        s = _shot_of(tel, fno)
        _label(c, x + 2, y + th + 15, f"{fno / vfps:5.2f}s f{fno}" + (f" {s['id']}" if s else ""), 11)
    sheet.write_to_png(str(out_png))
    return str(out_png), len(fnos)


def shot_sheet(video, tel, out_png, thumb_w=200, overlay=True):
    """One row per shot: first, middle, last frame."""
    p = metrics.probe(video)
    tw = thumb_w
    th = int(round(tw * p["height"] / p["width"]))
    picks = []
    for s in tel["shots"]:
        a, n = s["start_frame"], s["frames"]
        picks.append([a, a + n // 2, a + max(0, n - 1)])
    frames = grab_frames(video, [f for row in picks for f in row], (tw, th))
    pad, lab = 6, 20
    left = 150
    sheet = cairo.ImageSurface(cairo.FORMAT_RGB24, left + 3 * (tw + pad) + pad, len(picks) * (th + lab + pad) + pad)
    c = cairo.Context(sheet)
    c.set_source_rgb(*BG); c.paint()
    k = tw / p["width"]
    for r, (s, row) in enumerate(zip(tel["shots"], picks)):
        y = pad + r * (th + lab + pad)
        _label(c, 8, y + 18, s["id"], 13)
        _label(c, 8, y + 36, f"{s.get('type') or ''}", 11)
        _label(c, 8, y + 52, f"cam {s.get('camera')}", 11)
        _label(c, 8, y + 68, f"{s['frames'] / tel['fps']:.2f}s", 11)
        for j, fno in enumerate(row):
            x = left + pad + j * (tw + pad)
            if fno in frames:
                c.save(); c.translate(x, y)
                c.set_source_surface(_surface(frames[fno]), 0, 0); c.paint()
                if overlay:
                    _overlay(c, tel, fno, k)
                c.restore()
            _label(c, x + 2, y + th + 14, f"f{fno} {fno / tel['fps']:.2f}s", 11)
    sheet.write_to_png(str(out_png))
    return str(out_png)


def key_frames(video, out_dir, tel=None, times=None):
    """Full-size PNGs: the middle frame of every shot (telemetry) or the given times. -> [paths]."""
    p = metrics.probe(video)
    out_dir = Path(out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    if times:
        picks = [(int(round(t * p["fps"])), f"t{t:05.2f}s") for t in times]
    elif tel:
        picks = [(s["start_frame"] + s["frames"] // 2, f"{s['index']:02d}_{s['id']}") for s in tel["shots"]]
    else:
        picks = [(int(round(t * p["fps"])), f"t{t:05.2f}s") for t in np.arange(0, p["duration"], 2.0)]
    frames = grab_frames(video, [f for f, _ in picks])
    paths = []
    for fno, name in picks:
        if fno in frames:
            path = out_dir / f"key_{name}_f{fno}.png"
            _surface(frames[fno]).write_to_png(str(path))
            paths.append(str(path))
    return paths


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video")
    ap.add_argument("--out", help="strip PNG (default <video>.strip.png)")
    ap.add_argument("--fps", type=float, default=4.0)
    ap.add_argument("--cols", type=int, default=8)
    ap.add_argument("--thumb", type=int, default=180)
    ap.add_argument("--overlay", action="store_true")
    ap.add_argument("--shots", help="per-shot contact sheet PNG")
    ap.add_argument("--keys", help="directory for full-size key frames")
    ap.add_argument("--key-times", help="comma-separated seconds for --keys")
    a = ap.parse_args(argv)
    v = Path(a.video)
    side = tel_mod.sidecar_path(v)
    tel = json.loads(side.read_text()) if side.exists() else None
    if (a.overlay or a.shots) and tel is None:
        print(f"note: no telemetry ({side.name}); overlay and shot sheet need it", file=sys.stderr)
    out = a.out or str(v.with_suffix(".strip.png"))
    res = {"strip": strip(v, out, a.fps, a.cols, a.thumb, a.overlay, tel)[0]}
    if a.shots and tel:
        res["shots"] = shot_sheet(v, tel, a.shots)
    if a.keys:
        times = [float(x) for x in a.key_times.split(",")] if a.key_times else None
        res["keys"] = key_frames(v, a.keys, tel, times)
    print(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
