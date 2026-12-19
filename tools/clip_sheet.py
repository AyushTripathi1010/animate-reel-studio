"""Contact sheets of action clips (Stage 0b): one row per (clip, character), frames across the clip's length.

    app-env/bin/python tools/clip_sheet.py --clips drink,slap --who pappu,chintu --out DIR [--cols 6]
                                           [--size full|medium] [--location home] [--partner bunty]

A one-person clip is played by each --who; a two-person clip (verb) by each --who as its first role with
--partner as the second. Writes DIR/<clip>.png (rows: characters) and prints the paths. Nothing is executed from
data: the clips are the engine's own registry (engine/library/clips).
"""
import argparse
import sys
import tempfile
from pathlib import Path

import cairo
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import clips, render  # noqa: E402

TW, TH = 300, 533


def episode(clip, who, partner, size, location, extra=None):
    e = clips.get(clip)
    at = .4
    if e is not None and e["kind"] == "verb":
        cast = [{"who": who}, {"who": partner}]
        action = [dict({"clip": clip, "who": [who, partner], "at": f"{at}s"}, **(extra or {}))]
        chars = [who, partner]
        dur = e["dur"]
    else:
        dur = (e["cycle"] * 2 if e and e["kind"] in ("loop", "gesture") else e["dur"] if e else 1.5)
        cast = [{"who": who, "do": [dict({"clip": clip, "at": f"{at}s", "dur": f"{dur}s"}, **(extra or {}))]}]
        action = None
        chars = [who]
    s = {"id": "01_clip", "location": location, "size": "two-shot" if action and size == "full" else size, "cast": cast,
         "min_seconds": at + dur + .6}
    if action:
        s["action"] = action
    return {"format": 2, "id": "clipsheet", "title": "clips", "genre": "comedy", "language": "hinglish",
            "characters": chars, "shots": [s]}, at, dur


def sheet(clip, whos, partner, cols, size, location, out_dir):
    rows = []
    for who in whos:
        ep, at, dur = episode(clip, who, partner, size, location)
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "e.yaml"
            p.write_text(yaml.safe_dump(ep, sort_keys=False), encoding="utf-8")
            R = render.prepare(p)
            d = render.preview_lengths(R)[0]
            fps = R["out"].fps
            tiles = []
            for j in range(cols):
                t = at + dur * j / max(1, cols - 1)
                t = min(d - 1 / fps, round(t * fps) / fps)
                s = cairo.ImageSurface(cairo.FORMAT_RGB24, TW, TH)
                render.draw_full_frame(s, R, 0, t, d, .3, int(round(t * fps)), {})
                tiles.append((t, s))
            rows.append((who, tiles))
    W = TW * cols
    H = (TH + 22) * len(rows)
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    c = cairo.Context(out)
    c.set_source_rgb(.12, .12, .14)
    c.paint()
    for r, (who, tiles) in enumerate(rows):
        y = r * (TH + 22)
        for j, (t, s) in enumerate(tiles):
            c.set_source_surface(s, j * TW, y + 22)
            c.paint()
            c.set_source_rgb(1, 1, 1)
            c.select_font_face("Sans")
            c.set_font_size(14)
            c.move_to(j * TW + 6, y + 16)
            c.show_text(f"{clip} / {who} t={t:.2f}" if j == 0 else f"t={t:.2f}")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{clip}.png"
    out.write_to_png(str(path))
    return path


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--clips", required=True)
    ap.add_argument("--who", default="pappu")
    ap.add_argument("--partner", default="bunty")
    ap.add_argument("--cols", type=int, default=6)
    ap.add_argument("--size", default="full")
    ap.add_argument("--location", default="home")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    names = clips.ids() if a.clips == "all" else [x.strip() for x in a.clips.split(",") if x.strip()]
    for nm in names:
        print(sheet(nm, [w.strip() for w in a.who.split(",")], a.partner, a.cols, a.size, a.location,
                    Path(a.out)))


if __name__ == "__main__":
    main()
