"""Picture of a format-2 render's sound (G11): one row per stem (loudness envelope, 50 ms RMS in dB), with the shot
cuts, the line windows, foot plants (picture) and footstep sounds, other action sounds, beats and the quiet windows.

    app-env/bin/python tools/sound_plan.py VIDEO.mp4 [--out plan.png] [--width 2400]
"""
import argparse
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import SR, sound, sound_gate  # noqa: E402

COL = {"voice": (230, 80, 60), "music": (70, 120, 220), "ambience": (60, 160, 90), "sfx": (200, 140, 30),
       "foley": (140, 80, 190), "mix": (40, 40, 40)}


def env_db(a, hop=.05):
    h = int(hop * SR)
    m = max(1, len(a) // h)
    e = np.sqrt(np.mean(np.asarray(a[:m * h], np.float64).reshape(m, h) ** 2, axis=1))
    return 20 * np.log10(np.maximum(e, 1e-6))


def main(argv=None):
    from PIL import Image, ImageDraw
    ap = argparse.ArgumentParser(prog="tools/sound_plan.py")
    ap.add_argument("video")
    ap.add_argument("--out")
    ap.add_argument("--width", type=int, default=2400)
    a = ap.parse_args(argv)
    plan, stems, tel = sound_gate.load(a.video)
    fps = (tel or {}).get("fps") or 30
    mix = sound_gate.decode_audio(a.video)
    rows = list(sound.STEMS) + ["mix"]
    sig = dict(stems, mix=mix)
    total = len(stems["voice"]) / SR
    Wd, rh, top, left = a.width, 110, 40, 90
    img = Image.new("RGB", (Wd, top + rh * len(rows) + 60), "white")
    d = ImageDraw.Draw(img)
    X = lambda t: left + (Wd - left - 10) * t / total          # noqa: E731
    lo_db, hi_db = -70.0, 0.0
    for q in plan.get("quiet") or []:
        d.rectangle([X(q[0]), top, X(q[1]), top + rh * len(rows)], fill=(235, 235, 245))
    for w in plan.get("lines") or []:
        d.rectangle([X(w["t0"]), top, X(w["t1"]), top + rh], fill=(255, 235, 228))
        d.text((X(w["t0"]) + 2, top - 14), w["id"], fill=(160, 60, 40))
    for k, name in enumerate(rows):
        y0 = top + k * rh
        d.line([left, y0 + rh, Wd - 10, y0 + rh], fill=(220, 220, 220))
        d.text((6, y0 + rh / 2 - 6), name, fill=COL[name])
        e = env_db(sig[name])
        pts = [(X(i * .05), y0 + rh - (min(hi_db, max(lo_db, v)) - lo_db) / (hi_db - lo_db) * (rh - 8))
               for i, v in enumerate(e)]
        if len(pts) > 1:
            d.line(pts, fill=COL[name], width=2)
        for db in (-20, -40, -60):
            yy = y0 + rh - (db - lo_db) / (hi_db - lo_db) * (rh - 8)
            d.text((left - 34, yy - 6), f"{db}", fill=(170, 170, 170))
    yb = top + rh * len(rows)
    for s in (tel or {}).get("shots", []):
        x = X(s["start_frame"] / fps)
        d.line([x, top, x, yb], fill=(0, 0, 0), width=1)
        d.text((x + 2, yb + 4), s["id"], fill=(0, 0, 0))
    for b in ((plan.get("beats") or {}).get("beats") or []):
        if b <= total:
            d.line([X(b), yb, X(b), yb + 6], fill=(70, 120, 220))
    fy = top + 4 * rh
    for p in sound_gate.plants(tel) if tel else []:
        d.line([X(p["f"] / fps), fy + 4, X(p["f"] / fps), fy + 30], fill=(0, 0, 0), width=2)
    for e in plan.get("events") or []:
        if e.get("kind") == "foley":
            x = X(e["at"])
            c = (140, 80, 190) if e.get("type") == "footstep" else (220, 30, 30)
            d.ellipse([x - 3, fy + 32, x + 3, fy + 38], fill=c)
            if e.get("type") != "footstep":
                d.text((x + 4, fy + 30), e["type"], fill=c)
    d.text((left, 8), f"{Path(a.video).name}: stems (50 ms RMS dB), red bands = lines, grey = quiet windows, black "
                      f"ticks on foley = drawn foot plants, dots = foley sounds, blue ticks = beats", fill=(0, 0, 0))
    out = a.out or str(Path(a.video).with_suffix("")) + "_soundplan.png"
    img.save(out)
    print(out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
