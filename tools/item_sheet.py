"""Catalog sheet of the item registry (engine/library/items): every item, and every declared state, in a cell of
its own, scaled to its cell by its ink (items.draw_fitted). A worn item is shown worn (on the library's picture
person, engine/library_view: a backpack from behind, earphones in both ears, a stethoscope round the neck), and a
physics-only body (debris, drawn by code per body) as the library shows it: a few bodies on a floor line.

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

PIC_CACHE = {}


def _picture(iid):
    """The library's picture of an item (engine/library_view: worn on a person, or thrown bodies on a floor) as a
    cairo surface, or None."""
    if iid not in PIC_CACHE:
        import tempfile
        from engine import library_view
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "pic.png"
            try:
                library_view._item_thumb(iid, str(p))
                PIC_CACHE[iid] = cairo.ImageSurface.create_from_png(str(p))
            except Exception:       # noqa: BLE001 - the sheet falls back to the item drawn alone
                PIC_CACHE[iid] = None
    return PIC_CACHE[iid]


def _shown_on_picture(i, st):
    e = items.get(i)
    if st:
        return False
    if e["family"] == "worn":
        return True
    rs = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
    return not items.draw_fitted(cairo.Context(rs), i, (0, 0, 100, 100))


def _draw_bodies(c, i, box):
    """A physics-only item (debris: its outline made per body, engine/physics.py): a few seeded bodies in a row,
    scaled to the cell. -> True if drawn."""
    from engine import flat, physics
    bbs = physics.expand({"bodies": [{"item": i, "x": 0.0, "y": 0.0, "count": 5}], "seed": 3}, 2.0, {})
    if not bbs:
        return False
    span = sum(2.6 * bb["r"] for bb in bbs)
    k = min((box[2] - box[0]) * .9 / span, (box[3] - box[1]) * .5 / (2.4 * max(bb["r"] for bb in bbs)))
    c.save()
    c.translate(box[0] + (box[2] - box[0] - span * k) / 2, (box[1] + box[3]) / 2)
    c.scale(k, k)
    x = 0.0
    for j, bb in enumerate(bbs):
        x += 1.3 * bb["r"]
        physics.draw_body(c, bb, x, (j % 2 - .5) * .8 * bb["r"], .6 * j, flat.ink_width(1.0) / k * 2)
        x += 1.3 * bb["r"]
    c.restore()
    return True


def _draw_picture(c, s, box):
    bw, bh = box[2] - box[0], box[3] - box[1]
    k = min(bw / s.get_width(), bh / s.get_height())
    c.save()
    c.translate(box[0] + (bw - s.get_width() * k) / 2, box[1] + (bh - s.get_height() * k) / 2)
    c.scale(k, k)
    c.set_source_surface(s, 0, 0)
    c.paint()
    c.restore()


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
        box = (x0 + 14, y0 + 34, x0 + cell - 14, y0 + ch - 30)
        worn = items.get(i)["family"] == "worn"
        pic = _picture(i) if worn and _shown_on_picture(i, st) else None
        if not worn and _shown_on_picture(i, st) and _draw_bodies(c, i, box):
            pass
        elif pic is not None:
            _draw_picture(c, pic, box)
        else:
            items.draw_fitted(c, i, box, {"state": st} if st else None)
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
