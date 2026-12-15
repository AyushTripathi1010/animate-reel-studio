"""Model sheets for the permanent v2 characters: characters/sheets/<id>.png.

    render_sheet(character, labels=True, scale=1.0) -> cairo.ImageSurface
    write_sheet(cid, out_png=None, root=ROOT) -> path
    python -m engine.sheets [ids...]          # all characters when no id is given

A sheet shows the turnaround (front, 3/4, side) at the same scale for every character (so heights compare across
sheets), a height ruler and six expressions (idle, happy, angry, scared, shocked, smug). tests/test_engine_v2_sheets.py
renders every sheet without text and compares it with tests/golden/sheets/<id>.png, so a character's look cannot
drift by accident.
"""
import sys
from pathlib import Path

import cairo

from . import ROOT, rig, flat
from .flat import INK, src, rrect_path, line

W0, H0 = 2400, 1560
BG = "f3efe6"
CELL = "e6dfd0"
FLOOR = "d9cfbb"
GROUND_Y = 940
K_TURN = 1.0                      # same scale on every sheet: 1 unit = 1 px
VIEWS = [("front", 0.0, 0.0), ("3/4", .55, .62), ("side", .93, .97)]


def _font(c, size, bold=True):
    c.select_font_face("Arial Rounded MT Bold" if bold else "Helvetica", cairo.FONT_SLANT_NORMAL,
                       cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    c.set_font_size(size)


def _text(c, x, y, s, size, col=INK, bold=True, centre=False):
    _font(c, size, bold)
    if centre:
        ext = c.text_extents(s)
        x -= ext.width / 2 + ext.x_bearing
    c.move_to(x, y); src(c, col); c.show_text(s)


def render_sheet(char, labels=True, scale=1.0, t=0.4):
    """char: character YAML dict or id. -> ARGB surface (W0 x H0 times scale)."""
    from .characters import load_character
    d = load_character(char) if isinstance(char, str) else char
    C = rig.build(d)
    w, h = int(W0 * scale), int(H0 * scale)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(surf)
    c.scale(scale, scale)
    src(c, BG); c.paint()
    light = flat.light_vec("upper-left")
    shadow = flat.darker(FLOOR, .86)
    # turnaround panel
    rrect_path(c, 40, 120, 1720, 880, 26); src(c, CELL); c.fill()
    c.rectangle(40, GROUND_Y, 1720, 60); src(c, FLOOR); c.fill()
    # height ruler: one mark per 100 units, the young-adult reference height in accent
    rx = 110
    line(c, [(rx, GROUND_Y), (rx, GROUND_Y - 760)], "a89c84", 3)
    for k in range(8):
        y = GROUND_Y - k * 100
        line(c, [(rx - 14, y), (rx + 14, y)], "a89c84", 3)
    ref = GROUND_Y - rig.STAND_HEIGHT
    line(c, [(rx - 30, ref), (1700, ref)], "c9b996", 2)
    top = GROUND_Y - rig.figure_height(C) * K_TURN
    line(c, [(rx - 30, top), (1700, top)], "e8483a", 3)
    for i, (name, f, ht) in enumerate(VIEWS):
        x = 400 + i * 520
        rig.render(c, C, x, GROUND_Y, K_TURN, light=light, shadow=shadow, f=f, ht=ht, mood="idle", gesture="none",
                   t=t, look=None, blink=0.0)
        if labels:
            _text(c, x, 985, name, 30, "6b5f4c", centre=True)
    # expressions
    # G15: a detail-tier character shows its own expression set (characters/<id>.yaml v2.expressions)
    moods = list(C.get("expressions") or rig.SHEET_EXPRESSIONS) if C.get("detail") == "high" else \
        list(rig.SHEET_EXPRESSIONS)
    n = len(moods)
    cw = (W0 - 80 - (n - 1) * 20) / n
    for i, mood in enumerate(moods):
        x0 = 40 + i * (cw + 20)
        y0, ch = 1030, 490
        rrect_path(c, x0, y0, cw, ch, 22); src(c, CELL); c.fill()
        c.save(); rrect_path(c, x0, y0, cw, ch, 22); c.clip()
        k = 1.55 if C["kind"] == "human" else (1.25 if C["kind"] == "animal" else 1.05)
        if C.get("detail") == "high":
            k = 1.55 * 80.0 / C["head_ry"] * .92        # same face size on the sheet as a cartoon head
        hc = rig.head_centre_height(C)
        # head (plus the comic marks above it: shock lines reach ~1.65 head radii) starts below the label
        hr_ = C["head_ry"] if C["kind"] == "human" else 62 * C["height"]
        cx, cy = x0 + cw / 2, max(y0 + ch * .52, y0 + 66 + hr_ * 1.7 * k)
        rig.render(c, C, cx, cy + hc * k, k, light=light, f=.12 if C["kind"] != "animal" else .5,
                   ht=.18 if C["kind"] != "animal" else .45, mood=mood, gesture="none", t=t, look=None, blink=0.0)
        c.restore()
        if labels:
            _text(c, x0 + cw / 2, y0 + 44, mood, 30, "6b5f4c", centre=True)
    # side panel: identity and palette
    px = 1800
    rrect_path(c, px, 120, 560, 880, 26); src(c, CELL); c.fill()
    if labels:
        _text(c, 40, 82, f"{C['name']}  ({C['id']})", 54)
        _text(c, 760, 80, "model sheet v2 - permanent look", 28, "6b5f4c", bold=False)
        desc = str(d.get("description", ""))
        _wrap(c, desc, px + 30, 180, 500, 30)
        rows = [("height", f"{C['height']:.2f}  ({rig.figure_height(C):.0f} units)"),
                ("kind", C["kind"] + (f" / {C['species']}" if C.get("species") else ""))]
        # humans always have an age and gender (the rig's proportions use them); for animals and creatures only
        # what the YAML states is printed, never a default
        if C["kind"] == "human":
            rows.append(("age / gender", f"{C['age']} / {C['gender']}"))
        else:
            if C.get("age_given"):
                rows.append(("age", str(C["age"])))
            if C.get("gender_given"):
                rows.append(("gender", str(C["gender"])))
        if C["kind"] == "human":
            rows += [("face", C["face_shape"]), ("hair", C["hair"]), ("top", C["top"]), ("bottom", C["bottom"]),
                     ("shoes", C["shoes"])]
            acc = ", ".join(sorted(C["acc"])) or "-"
            rows.append(("extras", acc))
        y = 330
        for k_, v in rows:
            _text(c, px + 30, y, k_, 24, "6b5f4c", bold=False)
            _wrap(c, str(v), px + 200, y, 330, 24, bold=True)
            y += 46
    sw = swatches(C)
    for i, (name, col) in enumerate(sw):
        x = px + 30 + (i % 4) * 128
        y = 780 + (i // 4) * 100
        rrect_path(c, x, y, 108, 52, 10); flat.fill_ink(c, col, 3)
        if labels:
            _text(c, x, y + 78, name, 18, "6b5f4c", bold=False)
    surf.flush()
    return surf


# ------------------------------------------------------------------ G15: detail-tier face sheets
FACE_TURNS = (("front", 0.0), ("3/4", .5))


def _face_grid(C, cells, cols, cell_w, cell_h, labels, title, scale, draw_cell):
    rows = (len(cells) + cols - 1) // cols
    w0, h0 = 40 + cols * (cell_w + 20) + 20, 130 + rows * (cell_h + 20) + 20
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(w0 * scale), int(h0 * scale))
    c = cairo.Context(surf)
    c.scale(scale, scale)
    src(c, BG); c.paint()
    if labels:
        _text(c, 40, 82, title, 46)
    for i, cell in enumerate(cells):
        x0 = 40 + (i % cols) * (cell_w + 20)
        y0 = 120 + (i // cols) * (cell_h + 20)
        rrect_path(c, x0, y0, cell_w, cell_h, 22); src(c, CELL); c.fill()
        c.save(); rrect_path(c, x0, y0, cell_w, cell_h, 22); c.clip()
        draw_cell(c, cell, x0, y0)
        c.restore()
        if labels:
            _text(c, x0 + cell_w / 2, y0 + 40, cell[0], 28, "6b5f4c", centre=True)
    surf.flush()
    return surf


def _head_render(c, C, cx, cy, k, **kw):
    """Draw the character so its head centre lands at (cx, cy) at k design px per unit."""
    hc = rig.head_centre_height(C)
    rig.render(c, C, cx, cy + hc * k, k, light=flat.light_vec("upper-left"), look=None, blink=0.0, **kw)


def render_expression_sheet(char, labels=True, scale=1.0, t=0.4):
    """G15: a detail-tier character's expressions, large, front and 3/4 (characters/<id>.yaml v2.expressions)."""
    from .characters import load_character
    d = load_character(char) if isinstance(char, str) else char
    C = rig.build(d)
    moods = list(C.get("expressions") or rig.SHEET_EXPRESSIONS)
    cells = [(f"{m} ({tn})", m, ht) for m in moods for tn, ht in FACE_TURNS]
    k = 300.0 / C["head_ry"] / 2.0

    def cell(c, cl, x0, y0):
        _head_render(c, C, x0 + 210, y0 + 250, k, f=cl[2] * .6, ht=cl[2], mood=cl[1], gesture="none", t=t)
    return _face_grid(C, cells, 4, 420, 480, labels, f"{C['name']}: expressions", scale, cell)


def render_mouth_sheet(char, labels=True, scale=1.0, mood="calm"):
    """G15: the detail tier's viseme set (engine/hd.py VISEMES: lips, teeth, tongue), mouth close-ups."""
    from .characters import load_character
    from . import hd
    d = load_character(char) if isinstance(char, str) else char
    C = rig.build(d)
    cells = [(v, v) for v in hd.VISEME_ORDER]
    k = 700.0 / C["head_ry"] / 2.0

    def cell(c, cl, x0, y0):
        v = cl[1]
        talk = 0.0 if v in ("rest", "mbp") else .8
        vis = "closed" if v in ("rest", "mbp") else "wide"
        # the mouth (head centre + about .62 head radii) at the cell centre
        _head_render(c, C, x0 + 180, y0 + 230 - C["head_ry"] * .62 * k, k, f=0.0, ht=0.0, mood=mood,
                     gesture="none", t=0.0, talk=talk, vis=vis, fine=v, jaw=None if talk == 0 else .8)
    return _face_grid(C, cells, 5, 360, 360, labels, f"{C['name']}: mouth shapes (visemes)", scale, cell)


def render_reference_panel(char, ref_png, labels=True, height=1400):
    """G15: the model sheet's front view next to a reference picture (same height), for a side-by-side look."""
    from .characters import load_character
    d = load_character(char) if isinstance(char, str) else char
    C = rig.build(d)
    ref = cairo.ImageSurface.create_from_png(str(ref_png))
    rs = height / ref.get_height()
    rw = ref.get_width() * rs
    fh = rig.figure_height(C)
    k = (height - 120) / fh
    w0 = int(rw + 40 + 900)
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w0, height + 80)
    c = cairo.Context(surf)
    src(c, BG); c.paint()
    c.save(); c.translate(20, 60); c.scale(rs, rs); c.set_source_surface(ref, 0, 0); c.paint(); c.restore()
    rrect_path(c, rw + 40, 60, 880, height, 26); src(c, CELL); c.fill()
    rig.render(c, C, rw + 40 + 440, 60 + height - 40, k, light=flat.light_vec("upper-left"), f=0.0, ht=0.0,
               mood="calm", gesture="hand-on-hip", t=0.4, look=None, blink=0.0)
    if labels:
        _text(c, 30, 44, "reference", 32, "6b5f4c")
        _text(c, rw + 60, 44, f"{C['name']} (engine, detail: {C.get('detail', 'normal')})", 32, "6b5f4c")
    surf.flush()
    return surf


def _wrap(c, s, x, y, wmax, size, bold=False):
    _font(c, size, bold)
    words, ln, yy = s.split(), "", y
    for wd in words:
        trial = (ln + " " + wd).strip()
        if c.text_extents(trial).width > wmax and ln:
            c.move_to(x, yy); src(c, INK); c.show_text(ln)
            yy += size * 1.3
            ln = wd
        else:
            ln = trial
    if ln:
        c.move_to(x, yy); src(c, INK); c.show_text(ln)
    return yy


def swatches(C):
    if C["kind"] == "animal":
        return [("fur", C["fur"]), ("fur 2", C["fur2"]), ("ears", C["ear_col"]), ("shade", flat.darker(C["fur"], .78))]
    if C["kind"] == "creature":
        return [("ghost", C["ghost"]), ("shade", C["ghost_d"]), ("brow", C["brow_col"])]
    out = [("skin", C["skin"]), ("skin shade", C["skin_d"]), ("hair", C["hair_col"]), ("top", C["top_col"]),
           ("bottom", C["bottom_col"]), ("shoes", C["shoes_col"])]
    if C.get("tie_col"):
        out.append(("tie", C["tie_col"]))
    if C.get("moustache"):
        out.append(("moustache", C["moustache_col"]))
    if C.get("detail") == "high":
        out = out[:6] + [("border", C.get("drape_border", "ae2c19"))] + \
            [(a, C["acc"][a]) for a in ("rudraksha", "hoops", "tripundra") if C["acc"].get(a)]
    return out[:8]


def face_sheet_paths(cid, root=ROOT):
    """G15: (expressions, mouths) sheet paths of a detail-tier character."""
    d = Path(root) / "characters" / "sheets"
    return d / f"{cid}_expressions.png", d / f"{cid}_mouths.png"


def write_face_sheets(cid, root=ROOT):
    pe, pm = face_sheet_paths(cid, root)
    pe.parent.mkdir(parents=True, exist_ok=True)
    render_expression_sheet(cid).write_to_png(str(pe))
    render_mouth_sheet(cid).write_to_png(str(pm))
    return [str(pe), str(pm)]


def sheet_path(cid, root=ROOT):
    return Path(root) / "characters" / "sheets" / f"{cid}.png"


def write_sheet(cid, out_png=None, root=ROOT, labels=True, scale=1.0):
    from .characters import load_character
    d = load_character(cid, root)
    out = Path(out_png) if out_png else sheet_path(cid, root)
    out.parent.mkdir(parents=True, exist_ok=True)
    render_sheet(d, labels=labels, scale=scale).write_to_png(str(out))
    return str(out)


GOLDEN_DIR = ROOT / "tests" / "golden" / "sheets"
GOLDEN_SCALE = .35            # art-only goldens (no text: fonts differ between machines), RGB


def sheet_array(cid, root=ROOT, scale=GOLDEN_SCALE, d=None):
    """-> art-only model sheet of a character as an RGB uint8 array (the regression test's picture)."""
    import numpy as np
    from .characters import load_character
    surf = render_sheet(d if d is not None else load_character(cid, root), labels=False, scale=scale)
    surf.flush()
    w, h, stride = surf.get_width(), surf.get_height(), surf.get_stride()
    a = np.frombuffer(surf.get_data(), np.uint8).reshape(h, stride // 4, 4)[:, :w, :3]
    return np.ascontiguousarray(a[..., ::-1])                            # cairo stores BGRA


def sheet_similarity(a, b):
    """Lowest per-channel SSIM of two RGB sheet arrays (catches colour swaps of equal brightness)."""
    from .metrics import ssim
    return min(ssim(a[..., i], b[..., i]) for i in range(3))


def write_golden(cid, root=ROOT, out_dir=None):
    from PIL import Image
    out = Path(out_dir or GOLDEN_DIR) / f"{cid}.png"
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(sheet_array(cid, root)).save(out, optimize=True)
    return str(out)


def main(argv=None):
    """python -m engine.sheets [ids]            write characters/sheets/<id>.png (all characters by default)
    python -m engine.sheets --golden [ids]   re-bless tests/golden/sheets/<id>.png after an intended look change"""
    from .characters import list_characters
    args = list(argv if argv is not None else sys.argv[1:])
    golden = "--golden" in args
    ids = [a for a in args if not a.startswith("--")] or list_characters()
    for cid in ids:
        print(write_golden(cid) if golden else write_sheet(cid))
        if not golden:
            from .characters import load_character
            if (load_character(cid).get("v2") or {}).get("detail") == "high":
                for p in write_face_sheets(cid):      # G15: expressions + mouth shapes of a detail-tier character
                    print(p)
    return 0


if __name__ == "__main__":
    sys.exit(main())
