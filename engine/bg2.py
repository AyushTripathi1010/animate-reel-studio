"""Flat v2 locations (format-2 episodes). Drawn in the 720x1280 design space, no gradients (engine/flat.py).

Best of both prototypes (docs/ENGINE_V2_LOG.md G1):
* composition from the Remotion prototype: window on the left, wall clock, ceiling fan, a big board with real chalk
  work (formulas, a graph, doodles), teacher desk;
* background life from the pycairo prototype: a back row of students behind desks, one asleep with a rising Zzz,
  two whispering, one nodding along; all hazed towards the wall colour so they never compete with faces.

The home is re-drawn the same way (window light, garlanded family photo, calendar, fan, sofa, tulsi plant, rug)
with its floor line raised to HOME_FLOOR_Y so full-body staging keeps feet on the floor and faces in the safe box.

Locations that are not re-drawn here fall back to engine/backgrounds.py in flat mode (gradients become flat bands).
"""
import math
import random

import cairo

from .anim import val
from .flat import (INK, TAU, src, mix, shade, ell_path, rrect_path, poly_path, fill_ink, line, curve, darker)

CLASSROOM = {"wall": "f9c86b", "ceiling": "eab65e", "dado": "e9a85a", "floor": "c98d55", "board": "2f4f45",
             "wood": "8a5a2e", "chalk": "efebdc", "window": "a9d8f2", "frame": "fff4dc", "main": "2f7fd6",
             "accent": "e8483a", "desk": "b07b45", "plant": "7daa4e"}
BOARD = ["E = mc²", "x² + y² = ?", "Kal TEST hai!!"]
HAZE = .32                      # background figures blend this much towards the wall colour (flat haze)
STUDENTS = [  # x, mode, skin, shirt, hair
    (70, "sleep", "b98058", "f3efe4", "2a1d19"),
    (205, "whisper", "c58f66", "6fa89a", "1e1715"),
    (300, "listen", "9d6a49", "d98a7a", "2c1f1a"),
    (610, "listen", "c48a62", "8c8fc4", "241818"),
    (690, "whisper", "b27c55", "e2a7a1", "1e1414"),
]
FLOOR_Y = 800
DESK_Y = 742


def _chalk_font(c, size):
    c.select_font_face("Chalkboard SE", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    c.set_font_size(size)


def classroom(c, t, d, p, pal=None):
    P = dict(CLASSROOM)
    P.update(pal or {})
    shift = val(p.get("shift", 0), t, d) if isinstance(p, dict) else 0.0
    wall = P["wall"]
    src(c, wall); c.paint()
    c.save(); c.translate(shift * .6, 0)
    lw = 3.2
    # ceiling, wall stripe, dado, skirting
    c.rectangle(-400, -100, 1600, 170); src(c, P["ceiling"]); c.fill()
    c.rectangle(-400, 66, 1600, 8); src(c, darker(wall, .8)); c.fill()
    c.rectangle(-400, 560, 1600, 12); src(c, darker(wall, .93)); c.fill()
    c.rectangle(-400, 572, 1600, FLOOR_Y - 572); src(c, P["dado"]); c.fill()
    # window (the light source: upper left) with sky, sun and a swaying branch
    wx, wy, ww, wh = -40, 190, 150, 270
    rrect_path(c, wx, wy, ww, wh, 6); fill_ink(c, P["frame"], lw)
    c.rectangle(wx + 10, wy + 10, ww - 20, wh - 20); src(c, mix(P["window"], wall, .12)); c.fill()
    ell_path(c, wx + 100, wy + 60, 20, 20); src(c, "fff1c2"); c.fill()
    sw = math.sin(t * 1.7) * .05
    c.save(); c.rectangle(wx + 10, wy + 10, ww - 20, wh - 20); c.clip()
    c.translate(wx + ww, wy + 150); c.rotate(sw)
    line(c, [(0, 0), (-60, -8), (-110, 20)], "5c7a3a", 6)
    for i in range(4):
        ell_path(c, -20 - i * 26, -8 + (i % 2) * 14, 18, 10); src(c, P["plant"] if i % 2 else mix(P["plant"], "ffffff", .15))
        c.fill()
    c.restore()
    c.rectangle(wx + ww / 2 - 4, wy + 10, 8, wh - 20); src(c, P["frame"]); c.fill()
    c.rectangle(wx + 10, wy + wh / 2 - 4, ww - 20, 8); src(c, P["frame"]); c.fill()
    # board with chalk work: formulas, a graph, a triangle, a smiley doodle, a desi warning
    bx, by, bw, bh = 150, 160, 470, 300
    rrect_path(c, bx - 12, by - 12, bw + 24, bh + 24, 8); fill_ink(c, P["wood"], lw)
    c.rectangle(bx, by, bw, bh); src(c, P["board"]); c.fill()
    chalk = mix(P["chalk"], P["board"], .12)
    faint = mix(P["chalk"], P["board"], .45)
    lines_ = p.get("board", BOARD) if isinstance(p, dict) else BOARD
    lines_ = list(lines_ or []) + [""] * 3
    _chalk_font(c, 40)
    c.move_to(bx + 26, by + 58); src(c, chalk); c.show_text(str(lines_[0]))
    _chalk_font(c, 26)
    c.move_to(bx + 255, by + 118); src(c, faint); c.show_text(str(lines_[1]))
    # graph
    gx, gy = bx + 30, by + 260
    line(c, [(gx, gy - 140), (gx, gy), (gx + 200, gy)], chalk, 3.5)
    pts = [(gx + 8 + i * 9.5, gy - 30 - 70 * (.5 + .5 * math.sin(i * .33 - .8))) for i in range(20)]
    line(c, pts, chalk, 3.5)
    line(c, [(gx + 40, by + 86), (gx + 170, by + 86)], faint, 3)
    # triangle with angle mark
    line(c, [(bx + 270, by + 250), (bx + 330, by + 150), (bx + 390, by + 250), (bx + 270, by + 250)], faint, 3)
    # smiley doodle
    cx, cy = bx + 425, by + 190
    c.new_sub_path(); c.arc(cx, cy, 24, 0, TAU); src(c, chalk); c.set_line_width(3); c.stroke()
    line(c, [(cx - 11, cy - 6), (cx - 5, cy - 6)], chalk, 3); line(c, [(cx + 5, cy - 6), (cx + 11, cy - 6)], chalk, 3)
    curve(c, (cx - 12, cy + 7), (cx, cy + 17), (cx + 12, cy + 7), chalk, 3)
    # warning in the corner, underlined twice
    if lines_[2]:
        _chalk_font(c, 22)
        c.move_to(bx + 290, by + 285); src(c, mix("ffd9d0", P["board"], .1)); c.show_text(str(lines_[2]))
        line(c, [(bx + 290, by + 291), (bx + 450, by + 293)], mix("ffd9d0", P["board"], .3), 2.5)
    # chalk ledge and duster
    rrect_path(c, bx - 4, by + bh, bw + 8, 12, 3); fill_ink(c, darker(P["wood"], .85), lw)
    c.rectangle(bx + 60, by + bh - 6, 26, 7); src(c, P["chalk"]); c.fill()
    c.restore()
    # ceiling fan (no parallax shift: hangs from the ceiling above the camera)
    fan(c, 360 + shift * .4, 58, t, P, lw)
    c.save(); c.translate(shift * .6, 0)
    # wall clock: second hand ticks every second
    clock(c, 668, 132, 38, t, P, lw)
    # wall poster without text
    rrect_path(c, 650, 300, 90, 120, 6); fill_ink(c, mix(P["main"], wall, .45), lw)
    ell_path(c, 695, 345, 22, 22); src(c, mix(P["accent"], wall, .35)); c.fill()
    # floor with planks and the window's light patch
    c.rectangle(-400, FLOOR_Y, 1600, 600); src(c, P["floor"]); c.fill()
    for y in (830, 875, 940, 1030, 1150):
        c.rectangle(-400, y, 1600, 3); src(c, darker(P["floor"], .92)); c.fill()
    poly_path(c, [(-60, 815), (120, 815), (230, 905), (20, 905)]); src(c, mix(P["floor"], "ffffff", .14)); c.fill()
    c.rectangle(-400, FLOOR_Y - 8, 1600, 10); src(c, darker(wall, .7)); c.fill()
    # teacher desk (behind the back row, right of centre)
    teacher_desk(c, 470, 640, P, lw)
    if p.get("students", True) if isinstance(p, dict) else True:
        students(c, t, P, lw)
    c.restore()


def fan(c, x, y, t, P, lw):
    body = mix("5d6470", P["wall"], .3)
    c.rectangle(x - 3, -10, 6, y + 4); src(c, body); c.fill()
    a0 = t * 7.5
    for i in sorted(range(3), key=lambda i: math.sin(a0 + i * TAU / 3)):
        a = a0 + i * TAU / 3
        tip = (x + 105 * math.cos(a), y + 105 * math.sin(a) * .2)
        nrm = (-math.sin(a) * 13, math.cos(a) * 13 * .2)
        poly_path(c, [(x + nrm[0] * .4, y + nrm[1] * .4), (tip[0] + nrm[0], tip[1] + nrm[1]),
                      (tip[0] - nrm[0], tip[1] - nrm[1]), (x - nrm[0] * .4, y - nrm[1] * .4)])
        fill_ink(c, mix("7d8590", P["wall"], .25), lw * .7)
    ell_path(c, x, y - 2, 20, 9); fill_ink(c, body, lw)


def clock(c, x, y, r, t, P, lw):
    ell_path(c, x, y, r, r); fill_ink(c, mix("ffffff", P["wall"], .12), lw * 1.3)
    for i in range(12):
        a = i / 12 * TAU
        line(c, [(x + r * .78 * math.cos(a), y + r * .78 * math.sin(a)), (x + r * .9 * math.cos(a), y + r * .9 * math.sin(a))],
             INK, 2)
    line(c, [(x, y), (x + r * .45 * math.cos(-1.1), y + r * .45 * math.sin(-1.1))], INK, 4)
    line(c, [(x, y), (x + r * .72 * math.cos(1.9 + t * .01), y + r * .72 * math.sin(1.9 + t * .01))], INK, 3)
    sa = -math.pi / 2 + math.floor(t) * TAU / 60
    line(c, [(x, y), (x + r * .82 * math.cos(sa), y + r * .82 * math.sin(sa))], P["accent"], 1.8)
    ell_path(c, x, y, 3, 3); src(c, P["accent"]); c.fill()


def teacher_desk(c, x, y, P, lw):
    tdc = mix(darker(P["desk"], .85), P["wall"], .25)
    rrect_path(c, x, y, 190, 16, 4); fill_ink(c, mix(tdc, "ffffff", .12), lw)
    rrect_path(c, x + 10, y + 16, 170, 110, 4); fill_ink(c, tdc, lw)
    rrect_path(c, x + 30, y - 22, 54, 22, 3); fill_ink(c, mix(P["main"], P["wall"], .3), lw)
    rrect_path(c, x + 36, y - 38, 42, 16, 3); fill_ink(c, mix(P["accent"], P["wall"], .3), lw)
    ell_path(c, x + 150, y - 14, 12, 14); fill_ink(c, mix("f2efe6", P["wall"], .2), lw)     # chai cup on the desk
    c.new_sub_path(); c.arc(x + 163, y - 14, 6, -1.4, 1.4); src(c, INK); c.set_line_width(lw); c.stroke()


def whisper_env(t, ph=0.0):
    k = ((t + ph) % 2.6) / 2.6
    return max(0.0, min(1.0, (k - .1) / .1)) * max(0.0, min(1.0, (.65 - k) / .1))


def students(c, t, P, lw):
    wall = P["wall"]
    desk = mix(P["desk"], wall, .25)
    for i, (x, mode, skin, shirt, hair) in enumerate(STUDENTS):
        skin, shirt, hair = (mix(col, wall, HAZE) for col in (skin, shirt, hair))
        ink = mix(INK, wall, HAZE)
        c.save(); c.translate(x, DESK_Y)
        if mode == "sleep":
            br = 2 * math.sin(t * TAU / 2.6)
            rrect_path(c, -30, -46 - br, 60, 70, 20); _fi(c, shirt, ink, lw)
            ell_path(c, 0, -14, 38, 14); _fi(c, shirt, ink, lw)
            ell_path(c, 8, -32 - br * .5, 24, 20, .5); _fi(c, skin, ink, lw)
            ell_path(c, 2, -42 - br * .5, 24, 15, .5); _fi(c, hair, ink, lw)
            for k in range(3):
                ph = (t * .55 + k / 3) % 1.0
                zx, zy, zs = 38 + ph * 30 + k * 3, -60 - ph * 80, 5 + ph * 7
                line(c, [(zx - zs, zy - zs), (zx + zs, zy - zs), (zx - zs, zy + zs), (zx + zs, zy + zs)],
                     mix("3b3550", wall, .3), 2.6)
        else:
            env = whisper_env(t, i * .7)
            lean = (.24 if x < 400 else -.24) * env if mode == "whisper" else 0.0
            nod = .1 * math.sin(t * 15 + i) * env if mode == "listen" else .05 * math.sin(t * 9) * env
            look = (1 if x < 400 else -1) if mode == "whisper" else (-1 if x < 400 else 1)
            c.save(); c.rotate(lean)
            rrect_path(c, -28, -76, 56, 92, 20); _fi(c, shirt, ink, lw)
            c.save(); c.translate(0, -98); c.rotate(nod)
            ell_path(c, 0, 0, 24, 27); _fi(c, skin, ink, lw)
            c.move_to(-26, -3); c.curve_to(-28, -34, 28, -34, 26, -3); c.curve_to(13, -16, -13, -16, -26, -3)
            _fi(c, hair, ink, lw)
            for ex in (-8, 8):
                ell_path(c, ex + look * 5, 2, 2.6, 3.4 if env < .5 else 4); src(c, ink); c.fill()
            if mode == "whisper":
                ell_path(c, look * 12, 14, 4, 2.5 + 2 * abs(math.sin(t * 14)) * env); src(c, ink); c.fill()
            else:
                line(c, [(-9, 14), (0, 16), (7, 14)], ink, 2)
            c.restore()
            if mode == "whisper" and env > .05:
                ell_path(c, look * 28, -90, 8, 10); _fi(c, skin, ink, lw)
            c.restore()
        # desk in front, with its flat shadow on the floor (light from the upper left: shadow to the right)
        c.rectangle(-36, 80, 110, 14); src(c, darker(P["floor"], .82)); c.fill()
        rrect_path(c, -52, 0, 104, 13, 3); _fi(c, mix(desk, "ffffff", .1), ink, lw)
        rrect_path(c, -46, 13, 92, 66, 2); _fi(c, desk, ink, lw)
        c.restore()


HOME = {"wall": "f3d9b1", "wall2": "e9c999", "window": "aee0f5", "curtain": "d65a5a", "sofa": "5a7bd6",
        "floor": "a0704a", "frame": "6b4a2b", "ceiling": "e6c79a", "rug": "c0483e", "rug2": "f0b44a",
        "plant": "5f9a45", "steel": "c9ccd2", "marigold": "f39a1e"}
HOME_FLOOR_Y = 780


def home(c, t, d, p, pal=None):
    """Living room, Remotion-style composition: light from the window on the left, a garlanded family photo, wall
    clock and a calendar above the sofa, ceiling fan, tulsi plant on a stool, a rug. Floor line at HOME_FLOOR_Y so
    full-body staging has room (feet on the floor, faces in the safe box). Colours: legacy `home` palette keys
    (genre presets keep working: horror's dark home), plus HOME defaults for the new pieces."""
    P = dict(HOME)
    P.update({k: v for k, v in (pal or {}).items() if isinstance(v, str)})
    shift = val(p.get("shift", 0), t, d) if isinstance(p, dict) else 0.0
    wall = P["wall"]
    lw = 3.2
    src(c, wall); c.paint()
    c.save(); c.translate(shift * .6, 0)
    # wallpaper stripes, ceiling, cornice
    for k in range(-6, 20):
        c.rectangle(k * 70, 60, 30, HOME_FLOOR_Y - 60); src(c, P["wall2"]); c.fill()
    c.rectangle(-400, -100, 1600, 160); src(c, P["ceiling"]); c.fill()
    c.rectangle(-400, 56, 1600, 8); src(c, darker(wall, .8)); c.fill()
    # window (light source, upper left) with curtains that sway a little
    wx, wy, ww, wh = -30, 170, 190, 280
    rrect_path(c, wx, wy, ww, wh, 6); fill_ink(c, mix("fff6e6", wall, .1), lw)
    c.rectangle(wx + 10, wy + 10, ww - 20, wh - 20); src(c, mix(P["window"], wall, .1)); c.fill()
    c.save(); c.rectangle(wx + 10, wy + 10, ww - 20, wh - 20); c.clip()
    for i, (bx, bh) in enumerate(((wx + 20, 70), (wx + 62, 110), (wx + 108, 85), (wx + 140, 130))):
        c.rectangle(bx, wy + wh - 10 - bh, 34, bh); src(c, mix("8fa3b8", P["window"], .35)); c.fill()   # skyline
    c.restore()
    c.rectangle(wx + ww / 2 - 4, wy + 10, 8, wh - 20); src(c, mix("fff6e6", wall, .1)); c.fill()
    sw = math.sin(t * 1.3) * 5
    for side in (-1, 1):
        x = wx + ww / 2 + side * (ww / 2 + 8)
        poly_path(c, [(x - 26, wy - 18), (x + 26, wy - 18), (x + 20 + side * 8 + sw, wy + wh + 30),
                      (x - 20 + side * 8 + sw, wy + wh + 30)]); fill_ink(c, P["curtain"], lw)
        line(c, [(x - 4, wy - 10), (x - 2 + side * 6 + sw * .7, wy + wh + 20)], darker(P["curtain"], .82), 3)
    rrect_path(c, wx - 40, wy - 26, ww + 80, 10, 4); fill_ink(c, P["frame"], lw)
    # family photo with a marigold garland (desi living-room staple; generic figures, no real people)
    fx, fy, fw, fh = 300, 200, 150, 120
    rrect_path(c, fx, fy, fw, fh, 6); fill_ink(c, P["frame"], lw)
    c.rectangle(fx + 12, fy + 12, fw - 24, fh - 24); src(c, mix("f6ead2", wall, .15)); c.fill()
    for i, (hx_, hr) in enumerate(((fx + 48, 15), (fx + 78, 17), (fx + 106, 13))):
        ell_path(c, hx_, fy + 58, hr, hr); src(c, mix("8a6a55", wall, .3)); c.fill()
        rrect_path(c, hx_ - hr - 3, fy + 72, (hr + 3) * 2, 40, 8); src(c, mix(("c0483e", "3f7fbf", "e0a030")[i], wall, .3))
        c.fill()
    for i in range(13):
        u = i / 12
        gx = fx + 6 + (fw - 12) * u
        gy = fy + fh - 4 + 26 * math.sin(math.pi * u)
        ell_path(c, gx, gy, 7, 7); src(c, P["marigold"] if i % 2 else mix(P["marigold"], "e24a2a", .35)); c.fill()
    # calendar (no text: a picture and a date grid)
    cx0, cy0 = 520, 220
    rrect_path(c, cx0, cy0, 92, 120, 3); fill_ink(c, mix("ffffff", wall, .1), lw)
    c.rectangle(cx0 + 8, cy0 + 8, 76, 40); src(c, mix(P["marigold"], wall, .25)); c.fill()
    for r_ in range(4):
        for q in range(5):
            c.rectangle(cx0 + 10 + q * 15, cy0 + 56 + r_ * 14, 9, 7)
            src(c, mix("e24a2a" if (r_, q) == (2, 3) else "8d8a86", wall, .2)); c.fill()
    clock(c, 650, 140, 34, t, {"wall": wall, "accent": "e24a2a"}, lw)
    c.restore()
    fan(c, 360 + shift * .4, 52, t, {"wall": wall}, lw)
    c.save(); c.translate(shift * .6, 0)
    # floor: tiles (flat bands, no ramps), skirting, rug
    c.rectangle(-400, HOME_FLOOR_Y, 1600, 700); src(c, P["floor"]); c.fill()
    for i, y in enumerate((812, 862, 935, 1035, 1170)):
        c.rectangle(-400, y, 1600, 3); src(c, darker(P["floor"], .9)); c.fill()
    for k in range(-4, 16):
        line(c, [(360 + (k - 6) * 60, HOME_FLOOR_Y), (360 + (k - 6) * 160, 1300)], darker(P["floor"], .92), 3)
    c.rectangle(-400, HOME_FLOOR_Y - 10, 1600, 12); src(c, darker(wall, .72)); c.fill()
    # sofa against the wall (right), cushions, a folded shawl
    sx, sy, sw_, sh = 330, 600, 420, 182
    rrect_path(c, sx, sy, sw_, 95, 28); fill_ink(c, darker(P["sofa"], .86), lw)
    rrect_path(c, sx - 18, sy + 70, sw_ + 36, sh - 70, 22); fill_ink(c, P["sofa"], lw)
    rrect_path(c, sx + 18, sy + 60, (sw_ - 50) / 2, 40, 14); fill_ink(c, mix(P["sofa"], "ffffff", .12), lw)
    rrect_path(c, sx + 32 + (sw_ - 50) / 2, sy + 60, (sw_ - 50) / 2, 40, 14); fill_ink(c, mix(P["sofa"], "ffffff", .12), lw)
    rrect_path(c, sx + 40, sy + 22, 70, 58, 16); fill_ink(c, P["rug2"], lw)
    rrect_path(c, sx + 290, sy + 26, 66, 54, 16); fill_ink(c, P["rug"], lw)
    for lx in (sx + 6, sx + sw_ - 18):
        c.rectangle(lx, sy + sh - 4, 12, 8); src(c, INK); c.fill()
    # tulsi plant on a stool (left corner) and a steel lota
    rrect_path(c, 196, 700, 70, 80, 4); fill_ink(c, mix(P["frame"], wall, .2), lw)
    rrect_path(c, 206, 650, 50, 52, 6); fill_ink(c, mix(P["rug"], wall, .2), lw)
    for i in range(5):
        a = -2.4 + i * .45 + .04 * math.sin(t * 2 + i)
        ell_path(c, 231 + 26 * math.cos(a), 640 + 30 * math.sin(a), 14, 8, a); src(c, P["plant"]); c.fill()
    ell_path(c, 290, 770, 14, 12); fill_ink(c, P["steel"], lw * .8)
    # rug in the middle of the room
    rrect_path(c, 120, 960, 480, 120, 20); fill_ink(c, P["rug"], lw)
    rrect_path(c, 140, 976, 440, 88, 14); src(c, P["rug2"]); c.set_line_width(5); c.stroke()
    c.restore()


def _fi(c, fill, ink, lw):
    src(c, fill); c.fill_preserve(); src(c, ink); c.set_line_width(lw); c.stroke()


FUNCS = {"classroom": classroom, "home": home}
DARK = {"night-room", "forest", "dark-corridor", "abandoned-house", "stage", "gym"}


def has(name):
    return name in FUNCS


def draw(c, name, t, d, params, pal=None, legacy_pal=None):
    """pal: the preset's direction palette (classroom keys); legacy_pal: the preset's backgrounds.colors.<name>
    (home keys), so genre colours carry over to the redrawn locations."""
    FUNCS[name](c, t, d, params or {}, legacy_pal if name == "home" else pal)
    dark = val((params or {}).get("dark", 0), t, d)
    if dark:
        c.set_source_rgba(.05, 0, .1, dark); c.paint()


# Stand lines: design y of the back edge of the floor where feet can stand (engine/stage2.py plants every standing
# character on or below it). v2 classroom: in front of the back row's desks and their shadows; v2 home: just in
# front of the skirting and the sofa's legs. The others are the
# flat-drawn engine/backgrounds.py locations (their floor rectangles, plus a margin so feet are clearly on the
# floor and not on the skirting or the sofa/bed front). None = no floor (abstract, sky, phone screen).
STAND = {"classroom": 845.0, "home": HOME_FLOOR_Y + 20.0, "office": 975.0, "night-room": 965.0, "stage": 995.0, "street": 880.0,
         "gym": 915.0, "temple": 985.0, "forest": 870.0, "abandoned-house": 1005.0, "rooftop-sunrise": 900.0,
         "track": 640.0, "dark-corridor": 700.0, "mountains": None, "burst": None, "plain": None,
         "gradient": None, "phone-bg": None, "sky": None}


def stand_line(name):
    return STAND.get(name)
