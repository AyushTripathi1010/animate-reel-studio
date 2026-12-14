"""Backgrounds. Each background takes colours from the genre preset (backgrounds.colors.<name>),
which can be overridden per shot (`bg: {colors: {...}}`). Code defaults are neutral.

Common shot parameters (`bg:` mapping on a shot):
    shift:  anim, horizontal parallax offset in px (e.g. {value: 0, rate: -20} pans slowly)
    dark:   0..1 darkening overlay
    colors: mapping of colour overrides (or a [c1, c2] list for burst)
    speed:  animation speed multiplier (burst rotation, drifting clouds ...)
"""
import math
import random

import cairo

from . import W, H
from .anim import val
from .draw import TAU, INK, rgb, rgba, ell, rrect, stroke, poly, parse_color, shade, mix

DEFAULTS = {
    "classroom": {"wall_top": [.98, .80, .45], "wall_bottom": [.80, .45, .30], "board_frame": "8a5a34",
                  "board": "24584a", "chalk": "9fc4b4", "window": "bfe6f5", "desk_edge": "a4673c", "floor": "7c4a2c"},
    "burst": {"c1": "2b4a8f", "c2": "34589f"},
    "plain": {"color": "e8e4dc"},
    "gradient": {"top": "6a7fdb", "bottom": "f2a65a"},
    "phone-bg": {"top": "3a1f4f", "bottom": "6b3a8a", "bubble": "ffffff"},
    "street": {"sky_top": "7ec8f0", "sky_bottom": "fde7c0", "building": "8a7a9a", "building2": "6a5a7a",
               "window": "ffe9a8", "road": "4a4a52", "footpath": "b0a090", "line": "f2f2f2"},
    "home": {"wall": "f3d9b1", "wall2": "e9c999", "window": "aee0f5", "curtain": "d65a5a", "sofa": "5a7bd6",
             "floor": "a0704a", "frame": "6b4a2b"},
    "office": {"wall": "dfe6ee", "window": "a9d8f5", "blind": "f5f7fa", "desk": "8a6a4a", "monitor": "2a2f3a",
               "floor": "7f8a99", "plant": "3f9e5a"},
    "night-room": {"wall_top": "1a2240", "wall_bottom": "2c2350", "window": "0d1530", "moon": "f5f0c8",
                   "bed": "5a4a8a", "lamp": "ffcf6a", "floor": "201a30"},
    "forest": {"sky_top": "0f1d2e", "sky_bottom": "33506a", "moon": "eef2d0", "tree1": "1d3b2f", "tree2": "142a22",
               "tree3": "0b1813", "ground": "0e1a14", "fog": "c8d6e0"},
    "temple": {"sky_top": "f39c4a", "sky_bottom": "fde3a8", "temple": "c0622f", "temple2": "9e4a22",
               "flag": "ff7a1a", "step": "d9b38c", "bell": "e8b830", "diya": "ffb347"},
    "stage": {"back": "1a0f1f", "curtain": "a3162a", "curtain2": "7a0f1f", "light": "fff2c0", "floor": "4a2e1e"},
    "dark-corridor": {"wall": "2a2f33", "wall2": "1e2326", "floor": "17191b", "ceiling": "121416",
                      "door": "3a2a22", "light": "d8e8c8", "end": "000000"},
    "abandoned-house": {"sky_top": "0b0f1e", "sky_bottom": "2a2440", "moon": "e8e4c8", "house": "141018",
                        "window": "c8a040", "tree": "0a080c", "ground": "0c0a10", "fog": "aab0c8"},
    "rooftop-sunrise": {"sky_top": "2a3a7a", "sky_mid": "f07a4a", "sky_bottom": "ffd27a", "sun": "fff2b0",
                        "city": "3a2a4a", "city2": "5a3a5a", "roof": "6a5a6a", "tank": "4a3a4a"},
    "track": {"sky_top": "4aa8f0", "sky_bottom": "cfeaff", "stands": "5a6a8a", "track": "c8553a",
              "line": "ffffff", "grass": "4caf50"},
    "gym": {"wall": "2e3440", "wall2": "3b4252", "mirror": "8fa8c0", "rack": "1e2228", "weight": "c0392b",
            "floor": "1a1c20", "mat": "2f6f4f"},
    "mountains": {"sky_top": "5aa0e8", "sky_bottom": "ffe0b0", "sun": "fff0a0", "m1": "8a9ac8", "m2": "5a6aa0",
                  "m3": "3a4878", "snow": "ffffff", "cloud": "ffffff"},
    "sky": {"top": "4a90e2", "bottom": "bfe3ff", "cloud": "ffffff", "stars": False},
}
NAMES = list(DEFAULTS.keys())


def _c(pal, k):
    return pal.get(k)


# Flat mode (engine v2, format-2 episodes): no gradient is ever drawn. Vertical gradients become FLAT_BANDS flat
# colour bands and radial glows become a few concentric flat discs (engine/flat.py style rules). Set by
# draw_background(..., flat=True) for the duration of one background draw; False keeps the legacy look exactly.
FLAT = False
FLAT_BANDS = 5


def _stop_color(stops, k):
    cols = [(off, parse_color(col)[:3]) for off, col in stops]
    if k <= cols[0][0]:
        return cols[0][1]
    for (o0, c0), (o1, c1) in zip(cols, cols[1:]):
        if k <= o1:
            u = (k - o0) / max(o1 - o0, 1e-9)
            return tuple(c0[i] + (c1[i] - c0[i]) * u for i in range(3))
    return cols[-1][1]


def _grad(c, stops, y0=0, y1=H):
    if FLAT:
        c.set_source_rgb(*_stop_color(stops, 0.0)); c.paint()
        n = FLAT_BANDS
        for i in range(n):
            top = y0 + (y1 - y0) * i / n
            c.set_source_rgb(*_stop_color(stops, (i + .5) / n))
            c.rectangle(-2000, top, 5000, (y1 - y0) / n + (5000 if i == n - 1 else 1)); c.fill()
        return
    g = cairo.LinearGradient(0, y0, 0, y1)
    for off, col in stops:
        g.add_color_stop_rgb(off, *parse_color(col)[:3])
    c.set_source(g); c.paint()


def _glow(c, x, y, r0, r1, col, a0, a1=0.0):
    """Radial glow painted over the whole frame (legacy) or as 3 flat discs (flat mode)."""
    if FLAT:
        for k in range(3):
            r = r0 + (r1 - r0) * (1 - k / 3) * .8
            c.arc(x, y, max(r, 1), 0, TAU); c.set_source_rgba(col[0], col[1], col[2], (a0 - a1) / 3.5); c.fill()
        return
    g = cairo.RadialGradient(x, y, r0, x, y, r1)
    g.add_color_stop_rgba(0, col[0], col[1], col[2], a0); g.add_color_stop_rgba(1, col[0], col[1], col[2], a1)
    c.set_source(g); c.paint()


def classroom(c, t, shift, pal, p):
    if FLAT:
        _grad(c, [(0, pal["wall_top"]), (1, pal["wall_bottom"])])
    else:
        g = cairo.LinearGradient(0, 0, 0, H)
        g.add_color_stop_rgb(0, *parse_color(pal["wall_top"])[:3]); g.add_color_stop_rgb(1, *parse_color(pal["wall_bottom"])[:3])
        c.set_source(g); c.paint()
    rrect(c, 60 + shift, 150, 600, 340, 14, pal["board_frame"], 6)
    rrect(c, 80 + shift, 170, 560, 300, 6, pal["board"], 0)
    if p.get("chalk", True):
        for k in range(5): stroke(c, [(120 + shift, 215 + k * 52), (120 + shift + 180 + (k * 97) % 250, 215 + k * 52)], pal["chalk"], 6)
    for x in (-70, 690): rrect(c, x + shift * 1.6, 200, 130, 250, 12, pal["window"], 8)
    rrect(c, -20, 830 + shift * .3, 760, 50, 10, pal["desk_edge"], 7)
    rrect(c, -20, 880, 760, 420, 0, pal["floor"], 0)


def burst(c, t, shift, pal, p):
    col1, col2 = pal["c1"], pal["c2"]
    cx, cy = p.get("cx", 360), p.get("cy", 520)
    t = t * p.get("speed", 1.0)
    rgb(c, col1); c.paint()
    for k in range(18):
        a = k * TAU / 18 + t * .5
        c.move_to(cx, cy); c.arc(cx, cy, 1500, a, a + TAU / 36); c.close_path(); rgb(c, col2); c.fill()


def plain(c, t, shift, pal, p):
    rgb(c, pal["color"]); c.paint()


def gradient(c, t, shift, pal, p):
    _grad(c, [(0, pal["top"]), (1, pal["bottom"])])


def phone_bg(c, t, shift, pal, p):
    _grad(c, [(0, pal["top"]), (1, pal["bottom"])])
    rng = random.Random(5)
    for k in range(9):
        x = rng.uniform(40, 680) + shift * .5
        y = (rng.uniform(0, 1400) - t * 60 * p.get("speed", 1.0)) % 1500 - 100
        w = rng.uniform(120, 260)
        c.save(); c.translate(x, y)
        rrect(c, -w / 2, -35, w, 70, 32, None, 0)
        c.new_sub_path()
        r = 32
        for cx, cy, a in ((w / 2 - r, -35 + r, -90), (w / 2 - r, 35 - r, 0), (-w / 2 + r, 35 - r, 90), (-w / 2 + r, -35 + r, 180)):
            c.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
        c.close_path(); rgba(c, pal["bubble"], .12); c.fill()
        c.restore()


def street(c, t, shift, pal, p):
    _grad(c, [(0, pal["sky_top"]), (.7, pal["sky_bottom"])], 0, 900)
    rng = random.Random(11)
    for layer, (col, base, hmin, hmax, par) in enumerate(((pal["building2"], 760, 250, 480, .4),
                                                           (pal["building"], 860, 200, 420, .8))):
        x = -200 + (shift * par) % 160
        while x < 900:
            w = rng.uniform(110, 190); h = rng.uniform(hmin, hmax)
            rrect(c, x, base - h, w, h + 400, 6, col, 5)
            for wy in range(int(base - h + 30), int(base - 30), 56):
                for wx in range(int(x + 18), int(x + w - 30), 40):
                    if rng.random() < .55:
                        rrect(c, wx, wy, 22, 30, 3, pal["window"], 0)
            x += w + rng.uniform(8, 30)
    rrect(c, -100, 860, 920, 90, 0, pal["footpath"], 6)
    rrect(c, -100, 950, 920, 500, 0, pal["road"], 0)
    off = (shift * 2) % 160
    for k in range(-1, 7):
        rrect(c, k * 160 + off - 40, 1100, 90, 16, 6, pal["line"], 0)


def home(c, t, shift, pal, p):
    rgb(c, pal["wall"]); c.paint()
    for k in range(-2, 14):
        rrect(c, k * 70 + (shift * .3) % 70, -50, 30, 1000, 0, pal["wall2"], 0)
    rrect(c, 440 + shift * .6, 170, 230, 300, 10, pal["window"], 8)
    stroke(c, [(555 + shift * .6, 170), (555 + shift * .6, 470)], INK, 6)
    for side in (-1, 1):
        x = 555 + shift * .6 + side * 135
        poly(c, [(x - 30, 150), (x + 30, 150), (x + 20 * side + 10, 500), (x - 20, 500)], pal["curtain"], 6)
    rrect(c, 70 + shift * .6, 210, 170, 210, 8, pal["frame"], 8)
    rrect(c, 90 + shift * .6, 230, 130, 170, 4, mix(pal["wall"], "ffffff", .5), 0)
    rrect(c, -40, 900, 800, 500, 0, pal["floor"], 0)
    rrect(c, -60 + shift, 700, 520, 220, 40, pal["sofa"], 7)
    rrect(c, -40 + shift, 640, 480, 110, 40, shade(pal["sofa"], .85), 7)


def office(c, t, shift, pal, p):
    rgb(c, pal["wall"]); c.paint()
    rrect(c, 60 + shift * .5, 120, 600, 420, 10, pal["window"], 8)
    for k in range(9):
        rrect(c, 66 + shift * .5, 130 + k * 46, 588, 18, 4, pal["blind"], 0)
    rrect(c, -40, 960, 800, 400, 0, pal["floor"], 0)
    rrect(c, -40 + shift, 820, 800, 40, 8, pal["desk"], 7)
    for x in (60, 470):
        rrect(c, x + shift, 650, 190, 130, 10, pal["monitor"], 7)
        rrect(c, x + 85 + shift, 780, 20, 40, 0, pal["monitor"], 0)
    ell(c, 680 + shift, 720, 70, 110, pal["plant"], 6)


def night_room(c, t, shift, pal, p):
    _grad(c, [(0, pal["wall_top"]), (1, pal["wall_bottom"])])
    rrect(c, 400 + shift * .5, 150, 260, 320, 10, pal["window"], 8)
    ell(c, 560 + shift * .5, 250, 50, 50, pal["moon"], 0)
    rng = random.Random(3)
    for k in range(12):
        x, y = rng.uniform(410, 650) + shift * .5, rng.uniform(160, 460)
        a = .5 + .5 * math.sin(t * 3 + k)
        ell(c, x, y, 2.5, 2.5, None, 0)
        c.arc(x, y, 2.5, 0, TAU); rgba(c, "ffffff", a); c.fill()
    stroke(c, [(530 + shift * .5, 150), (530 + shift * .5, 470)], INK, 6)
    lc = parse_color(pal["lamp"])
    _glow(c, 120 + shift, 650, 10, 330, lc, .45)
    rrect(c, 90 + shift, 600, 60, 80, 20, pal["lamp"], 6)
    rrect(c, -40, 950, 800, 400, 0, pal["floor"], 0)
    rrect(c, 300 + shift, 820, 520, 200, 30, pal["bed"], 7)


def _trees(c, pal_col, base, n, hmin, hmax, xoff, seed):
    rng = random.Random(seed)
    x = -160 + xoff % 120
    while x < 900:
        h = rng.uniform(hmin, hmax); w = h * rng.uniform(.35, .5)
        poly(c, [(x, base - h), (x - w, base), (x + w, base)], pal_col, 0)
        poly(c, [(x, base - h * 1.25), (x - w * .7, base - h * .45), (x + w * .7, base - h * .45)], pal_col, 0)
        x += w * rng.uniform(.9, 1.4)


def forest(c, t, shift, pal, p):
    _grad(c, [(0, pal["sky_top"]), (1, pal["sky_bottom"])], 0, 900)
    ell(c, 520 + shift * .1, 230, 70, 70, pal["moon"], 0)
    _trees(c, pal["tree1"], 700, 0, 300, 450, shift * .3, 1)
    _trees(c, pal["tree2"], 860, 0, 380, 560, shift * .6, 2)
    rrect(c, -100, 850, 920, 600, 0, pal["ground"], 0)
    _trees(c, pal["tree3"], 1100, 0, 500, 700, shift * 1.0, 3)
    fog(c, t, pal["fog"], .22, 820, p.get("speed", 1.0))


def fog(c, t, col, alpha, y, speed=1.0):
    fc = parse_color(col)
    for k in range(4):
        x = (t * 25 * speed * (1 + k * .3) + k * 260) % 1300 - 300
        _glow(c, x, y + k * 40, 10, 380, fc, alpha)


def temple(c, t, shift, pal, p):
    _grad(c, [(0, pal["sky_top"]), (1, pal["sky_bottom"])], 0, 1000)
    x0 = 360 + shift * .5
    for k in range(5):
        w = 300 - k * 50; y = 820 - k * 110
        poly(c, [(x0 - w, y), (x0 + w, y), (x0 + w * .8, y - 110), (x0 - w * .8, y - 110)],
             pal["temple"] if k % 2 == 0 else pal["temple2"], 6)
    ell(c, x0, 255, 30, 34, pal["bell"], 6)
    stroke(c, [(x0, 225), (x0, 120)], INK, 6)
    poly(c, [(x0, 120), (x0 + 80, 140 + 8 * math.sin(t * 4)), (x0, 160)], pal["flag"], 5)
    for k in range(4):
        rrect(c, -40, 820 + k * 40, 800, 44, 0, shade(pal["step"], 1 - k * .06), 5)
    rrect(c, -40, 980, 800, 400, 0, shade(pal["step"], .8), 0)
    for side in (-1, 1):
        bx = x0 + side * 230
        sw = .25 * math.sin(t * 2.5 + side)
        c.save(); c.translate(bx, 380); c.rotate(sw)
        stroke(c, [(0, 0), (0, 90)], INK, 5); ell(c, 0, 110, 26, 30, pal["bell"], 5)
        c.restore()
    for k in range(5):
        x = 80 + k * 140 + shift
        ell(c, x, 960, 26, 12, "a0522d", 4)
        fl = 1 + .15 * math.sin(t * 13 + k)
        ell(c, x, 935, 9 * fl, 18 * fl, pal["diya"], 0)


def stage(c, t, shift, pal, p):
    rgb(c, pal["back"]); c.paint()
    lc = parse_color(pal["light"])
    cx = 360 + shift + 30 * math.sin(t * .8)
    c.move_to(cx - 60, -50); c.line_to(cx + 60, -50); c.line_to(cx + 330, 1100); c.line_to(cx - 330, 1100); c.close_path()
    if FLAT:
        c.set_source_rgba(lc[0], lc[1], lc[2], .2); c.fill()
    else:
        g = cairo.LinearGradient(0, 0, 0, 1100)
        g.add_color_stop_rgba(0, lc[0], lc[1], lc[2], .35); g.add_color_stop_rgba(1, lc[0], lc[1], lc[2], .08)
        c.set_source(g); c.fill()
    rrect(c, -40, 980, 800, 400, 0, pal["floor"], 0)
    for k in range(6):
        stroke(c, [(-40, 1000 + k * 50), (760, 1000 + k * 50)], shade(pal["floor"], .8), 4)
    ell(c, cx, 1030, 300, 50, None, 0)
    c.save(); c.translate(cx, 1030); c.scale(300, 50); c.arc(0, 0, 1, 0, TAU); c.restore()
    c.set_source_rgba(lc[0], lc[1], lc[2], .25); c.fill()
    for side in (-1, 1):
        for k in range(4):
            x = 360 + side * (420 - k * 45)
            rrect(c, x - 40, -50, 80, 1100, 30, pal["curtain"] if k % 2 else pal["curtain2"], 5)
    rrect(c, -40, -40, 800, 110, 20, pal["curtain2"], 6)


def dark_corridor(c, t, shift, pal, p):
    vx, vy = 360 + shift * .3, 560
    rgb(c, pal["ceiling"]); c.paint()
    poly(c, [(-200, -100), (vx - 70, vy - 90), (vx - 70, vy + 90), (-200, 1500)], pal["wall"], 0)
    poly(c, [(920, -100), (vx + 70, vy - 90), (vx + 70, vy + 90), (920, 1500)], pal["wall2"], 0)
    poly(c, [(-200, 1500), (vx - 70, vy + 90), (vx + 70, vy + 90), (920, 1500)], pal["floor"], 0)
    rrect(c, vx - 70, vy - 90, 140, 180, 0, pal["end"], 0)
    for k in range(3):
        f = .25 + k * .22
        for side in (-1, 1):
            xa = vx + side * (70 + (1 - f) * 600)
            xb = vx + side * (70 + (1 - f - .12) * 600)
            ya, yb = vy - 90 - (1 - f) * 400, vy - 90 - (1 - f - .12) * 400
            poly(c, [(xa, ya + 80 * (1 - f)), (xb, yb + 70 * (1 - f)), (xb, vy + 90 + (1 - f - .12) * 500),
                     (xa, vy + 90 + (1 - f) * 560)], pal["door"], 4)
    rng = random.Random(int(t * 12) * 7 + 1)
    flick = 1.0 if rng.random() > .18 * p.get("flicker", 1.0) else .25
    lc = parse_color(pal["light"])
    _glow(c, vx, 220, 10, 600, lc, .55 * flick)
    rrect(c, vx - 70, 190, 140, 22, 8, pal["light"] if flick > .5 else "556055", 4)


def abandoned_house(c, t, shift, pal, p):
    _grad(c, [(0, pal["sky_top"]), (1, pal["sky_bottom"])], 0, 1000)
    mc = parse_color(pal["moon"])
    _glow(c, 540, 230, 60, 260, mc, .35)
    ell(c, 540 + shift * .1, 230, 85, 85, pal["moon"], 0)
    x0 = 300 + shift * .5
    poly(c, [(x0 - 260, 1000), (x0 - 260, 560), (x0 - 300, 560), (x0 - 60, 330), (x0 + 30, 400), (x0 + 30, 300),
             (x0 + 80, 300), (x0 + 80, 450), (x0 + 200, 560), (x0 + 170, 560), (x0 + 170, 1000)], pal["house"], 0)
    rng = random.Random(int(t * 6) + 2)
    for (wx, wy) in ((-200, 620), (-60, 620), (80, 620), (-130, 780)):
        lit = .55 + .45 * (rng.random() > .3)
        rrect(c, x0 + wx, wy, 70, 90, 4, None, 0)
        c.rectangle(x0 + wx, wy, 70, 90); rgba(c, pal["window"], lit * .7); c.fill()
        stroke(c, [(x0 + wx, wy), (x0 + wx + 70, wy + 90)], pal["house"], 6)
    for tx, s in ((-30, 1.0), (640, .8)):
        bx = tx + shift * .8
        stroke(c, [(bx, 1050), (bx + 10, 700), (bx - 10, 560)], pal["tree"], 26 * s)
        for k in range(5):
            a = -1.2 + k * .55
            stroke(c, [(bx, 700 - k * 30), (bx + math.cos(a) * 150 * s, 640 - k * 30 + math.sin(a) * 120 * s)],
                   pal["tree"], 10 * s)
    rrect(c, -100, 990, 920, 500, 0, pal["ground"], 0)
    fog(c, t, pal["fog"], .2, 980, p.get("speed", 1.0))


def rooftop_sunrise(c, t, shift, pal, p):
    _grad(c, [(0, pal["sky_top"]), (.55, pal["sky_mid"]), (1, pal["sky_bottom"])], 0, 900)
    sy = 700 - 90 * min(1.0, t / 4.0) * p.get("speed", 1.0)
    sc = parse_color(pal["sun"])
    for k in range(14):
        a = k * TAU / 14 + t * .15
        c.move_to(360, sy); c.arc(360, sy, 1400, a, a + TAU / 40); c.close_path()
        c.set_source_rgba(sc[0], sc[1], sc[2], .10); c.fill()
    _glow(c, 360, sy, 60, 330, sc, .7)
    ell(c, 360, sy, 120, 120, pal["sun"], 0)
    rng = random.Random(9)
    for col, base, par in ((pal["city2"], 780, .3), (pal["city"], 840, .6)):
        x = -200 + (shift * par) % 100
        while x < 900:
            w = rng.uniform(70, 150); h = rng.uniform(80, 300)
            c.rectangle(x, base - h, w, h + 600); rgb(c, col); c.fill()
            x += w + rng.uniform(0, 12)
    rrect(c, -60, 880, 840, 500, 0, pal["roof"], 7)
    rrect(c, -60, 860, 840, 40, 6, shade(pal["roof"], 1.15), 6)
    rrect(c, 560 + shift, 700, 150, 170, 14, pal["tank"], 6)


def track(c, t, shift, pal, p):
    _grad(c, [(0, pal["sky_top"]), (1, pal["sky_bottom"])], 0, 600)
    rrect(c, -100, 380, 920, 230, 0, pal["stands"], 0)
    rng = random.Random(4)
    for k in range(60):
        x, y = rng.uniform(-80, 800) + shift * .3, rng.uniform(400, 590)
        ell(c, x, y, 9, 9, shade(pal["stands"], rng.uniform(.6, 1.4)), 0)
    rrect(c, -100, 600, 920, 900, 0, pal["grass"], 0)
    poly(c, [(-400, 1400), (250, 660), (470, 660), (1120, 1400)], pal["track"], 0)
    rrect(c, -400, 1300, 1600, 200, 0, pal["track"], 0)
    for k in range(7):
        f = k / 6
        x_top = 250 + 220 * f
        x_bot = -400 + 1520 * f
        stroke(c, [(x_top, 660), (x_bot, 1400)], pal["line"], 3 + 4 * abs(f - .5))
    for k in range(6):
        y = 700 + ((k * 120 + t * 400 * p.get("speed", 1.0)) % 720)
        stroke(c, [(330 + (y - 660) * .02, y), (360 + (y - 660) * .02, y)], pal["line"], 3)


def gym(c, t, shift, pal, p):
    _grad(c, [(0, pal["wall"]), (1, pal["wall2"])])
    rrect(c, 80 + shift * .5, 140, 560, 520, 10, pal["mirror"], 8)
    c.move_to(120 + shift * .5, 600); c.line_to(300 + shift * .5, 160); c.set_line_width(26); rgba(c, "ffffff", .15); c.stroke()
    rrect(c, -40 + shift, 720, 800, 30, 6, pal["rack"], 6)
    for k in range(6):
        x = 20 + k * 120 + shift
        ell(c, x, 700, 32, 32, pal["weight"], 6); ell(c, x + 60, 700, 32, 32, pal["weight"], 6)
        rrect(c, x, 692, 60, 16, 4, "9aa0a8", 4)
    rrect(c, -40, 900, 800, 500, 0, pal["floor"], 0)
    rrect(c, 60, 960, 600, 260, 20, pal["mat"], 6)


def mountains(c, t, shift, pal, p):
    _grad(c, [(0, pal["sky_top"]), (1, pal["sky_bottom"])], 0, 900)
    ell(c, 520, 330, 90, 90, pal["sun"], 0)
    for k in range(3):
        x = (t * 18 * (k + 1) * p.get("speed", 1.0) + k * 300) % 1100 - 200
        for dx, r in ((0, 50), (50, 65), (110, 45)):
            ell(c, x + dx, 180 + k * 70, r, r * .7, pal["cloud"], 0)
    rng = random.Random(21)
    for li, (col, base, hmax, par) in enumerate(((pal["m1"], 760, 360, .2), (pal["m2"], 880, 330, .5),
                                                 (pal["m3"], 1010, 300, .9))):
        x = -300 + (shift * par) % 200
        pts = [(x, 1400)]
        peaks = []
        while x < 1000:
            w = rng.uniform(160, 300); h = rng.uniform(hmax * .5, hmax)
            pts += [(x + w / 2, base - h), (x + w, base)]
            peaks.append((x + w / 2, base - h, w))
            x += w
        pts.append((x, 1400))
        poly(c, pts, col, 0)
        if li < 2:
            for (px, py, w) in peaks:
                poly(c, [(px, py), (px - w * .14, py + 60), (px - w * .04, py + 48), (px + w * .05, py + 64),
                         (px + w * .14, py + 56)], pal["snow"], 0)


def sky(c, t, shift, pal, p):
    _grad(c, [(0, pal["top"]), (1, pal["bottom"])])
    if pal.get("stars"):
        rng = random.Random(8)
        for k in range(60):
            x, y = rng.uniform(0, 720), rng.uniform(0, 900)
            c.arc(x, y, rng.uniform(1, 3), 0, TAU); rgba(c, "ffffff", .4 + .6 * abs(math.sin(t * 2 + k))); c.fill()
    for k in range(4):
        x = (t * 20 * p.get("speed", 1.0) + k * 260 + shift) % 1100 - 200
        for dx, r in ((0, 60), (60, 80), (130, 55)):
            ell(c, x + dx, 250 + k * 180, r, r * .65, pal["cloud"], 0)


FUNCS = {"classroom": classroom, "burst": burst, "plain": plain, "gradient": gradient, "phone-bg": phone_bg,
         "street": street, "home": home, "office": office, "night-room": night_room, "forest": forest,
         "temple": temple, "stage": stage, "dark-corridor": dark_corridor, "abandoned-house": abandoned_house,
         "rooftop-sunrise": rooftop_sunrise, "track": track, "gym": gym, "mountains": mountains, "sky": sky}


def palette_for(name, preset_colors, shot_colors, shot_index=0, preset=None):
    pal = dict(DEFAULTS.get(name, {}))
    pal.update((preset_colors or {}).get(name, {}) or {})
    if name == "burst" and preset is not None and not (preset_colors or {}).get("burst"):
        pairs = preset.get("palette", {}).get("burst") or []
        if pairs:
            c1, c2 = pairs[shot_index % len(pairs)]
            pal.update(c1=c1, c2=c2)
    if isinstance(shot_colors, (list, tuple)) and len(shot_colors) >= 2:
        pal.update(c1=shot_colors[0], c2=shot_colors[1])
    elif isinstance(shot_colors, dict):
        pal.update(shot_colors)
    return pal


def draw_background(c, name, t, d, params, pal, flat=False):
    global FLAT
    params = params or {}
    shift = val(params.get("shift", 0), t, d)
    FLAT = bool(flat)
    try:
        FUNCS.get(name, gradient)(c, t, shift, pal, params)
    finally:
        FLAT = False
    dark = val(params.get("dark", 0), t, d)
    if dark:
        dc = parse_color(params.get("dark_color", pal.get("dark", [.05, 0, .1])))
        c.set_source_rgba(dc[0], dc[1], dc[2], dark); c.paint()
