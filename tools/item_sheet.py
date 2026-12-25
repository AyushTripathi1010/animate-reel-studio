"""Catalog sheet of the item registry (engine/library/items): every item, and every declared state, in a cell of
its own, scaled to its cell by its ink (items.draw_fitted: a worn earphone or whistle as legible as a suitcase).

    app-env/bin/python tools/item_sheet.py --out SHEET.png [--cols 8] [--cell 260]

Labels: the id, the state in brackets, and family / how it is used. Nothing is executed from data.
"""
import argparse
import sys
from pathlib import Path

import cairo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import items  # noqa: E402


def cells():
    out = []
    for i in items.ids():
        e = items.get(i)
        sts = e.get("states") or [None]
        use = ("two-hand" if e["two_hand"] else "hand") if e["holdable"] else (e.get("attach") or e["family"])
        for st in sts:
            out.append((i, st, f"{e['family']} / {use}"))
    return out


def render(out, cols=8, cell=260):
    cs = cells()
    rows = (len(cs) + cols - 1) // cols
    ch = int(cell * 1.15)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, cols * cell, rows * ch)
    c = cairo.Context(surf)
    c.set_source_rgb(.94, .93, .9)
    c.paint()
    for n, (i, st, how) in enumerate(cs):
        x0, y0 = (n % cols) * cell, (n // cols) * ch
        c.set_source_rgb(1, 1, 1)
        c.rectangle(x0 + 3, y0 + 3, cell - 6, ch - 6)
        c.fill()
        items.draw_fitted(c, i, (x0 + 14, y0 + 34, x0 + cell - 14, y0 + ch - 30), {"state": st} if st else None)
        c.set_source_rgb(.1, .1, .12)
        c.select_font_face("Helvetica", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        c.set_font_size(15)
        c.move_to(x0 + 10, y0 + 22)
        c.show_text(i + (f" [{st}]" if st else ""))
        c.set_font_size(11)
        c.move_to(x0 + 10, y0 + ch - 12)
        c.show_text(how)
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    surf.write_to_png(str(out))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cols", type=int, default=8)
    ap.add_argument("--cell", type=int, default=260)
    a = ap.parse_args(argv)
    print(render(a.out, a.cols, a.cell))
    return 0


if __name__ == "__main__":
    sys.exit(main())
