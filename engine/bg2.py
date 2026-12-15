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
    # S6: the back row goes on past the frame (a tracking camera or a wide sees them): more background life
    (1010, "eat", "c18a5f", "9fc7e8", "221a16"),
    (1135, "listen", "a8714c", "f0d27a", "2a1e18"),
    (1455, "sleep", "c99268", "b9d79a", "1b1513"),
    (1575, "whisper", "b07650", "e6b0c8", "231915"),
    (1695, "whisper", "c48f6a", "a7b5e0", "1f1714"),
    (-175, "listen", "b98560", "e7c08a", "2b1f19"),
    (-300, "eat", "a36d48", "c9a0e0", "1f1613"),
    (-560, "sleep", "c28b63", "9cd3c8", "241a16"),
]
FLOOR_Y = 800
DESK_Y = 742


def _chalk_font(c, size):
    c.select_font_face("Chalkboard SE", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
    c.set_font_size(size)


def classroom(c, t, d, p, pal=None, offs=None):
    """offs: S6 track camera parallax, extra design x offsets of the pieces deeper or nearer than the wall: `far`
    (the view through the window) and `fan` (the ceiling fan, half way into the room)."""
    offs = offs or {}
    P = dict(CLASSROOM)
    P.update(pal or {})
    shift = val(p.get("shift", 0), t, d) if isinstance(p, dict) else 0.0
    wall = P["wall"]
    src(c, wall); c.paint()
    c.save(); c.translate(shift * .6, 0)
    lw = 3.2
    # ceiling, wall stripe, dado, skirting
    c.rectangle(-1400, -1100, 3600, 1170); src(c, P["ceiling"]); c.fill()
    c.rectangle(-1400, 66, 3600, 8); src(c, darker(wall, .8)); c.fill()
    c.rectangle(-1400, 560, 3600, 12); src(c, darker(wall, .93)); c.fill()
    c.rectangle(-1400, 572, 3600, FLOOR_Y - 572); src(c, P["dado"]); c.fill()
    # window (the light source: upper left) with sky, sun and a swaying branch
    wx, wy, ww, wh = -40, 190, 150, 270
    rrect_path(c, wx, wy, ww, wh, 6); fill_ink(c, P["frame"], lw)
    c.rectangle(wx + 10, wy + 10, ww - 20, wh - 20); src(c, mix(P["window"], wall, .12)); c.fill()
    c.save(); c.rectangle(wx + 10, wy + 10, ww - 20, wh - 20); c.clip()
    c.translate(offs.get("far", 0.0), 0)
    ell_path(c, wx + 100, wy + 60, 20, 20); src(c, "fff1c2"); c.fill()
    sw = math.sin(t * 1.7) * .05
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
    for k_, fx_ in enumerate(FANS_X):
        cx_ = piece_dx(offs, f"fan{k_}")
        if cx_ is not None:     # None: the camera leaves this fan out (engine/framing.py clear_set)
            fan(c, fx_ + cx_ + shift * .4 + offs.get("fan", 0.0), FAN_Y["classroom"], t + (fx_ - 360) * .0007, P, lw)
    c.save(); c.translate(shift * .6, 0)
    # wall clock: second hand ticks every second
    clock(c, 668, 132, 38, t, P, lw)
    # wall poster without text
    rrect_path(c, 650, 300, 90, 120, 6); fill_ink(c, mix(P["main"], wall, .45), lw)
    ell_path(c, 695, 345, 22, 22); src(c, mix(P["accent"], wall, .35)); c.fill()
    # floor with planks and the window's light patch
    c.rectangle(-1400, FLOOR_Y, 3600, 1800); src(c, P["floor"]); c.fill()
    for y in (830, 875, 940, 1030, 1150, 1300, 1480, 1700, 1960):
        c.rectangle(-1400, y, 3600, 3); src(c, darker(P["floor"], .92)); c.fill()
    poly_path(c, [(-60, 815), (120, 815), (230, 905), (20, 905)]); src(c, mix(P["floor"], "ffffff", .14)); c.fill()
    c.rectangle(-1400, FLOOR_Y - 8, 3600, 10); src(c, darker(wall, .7)); c.fill()
    # S6: the room goes on past the frame for tracking shots and wides (door, notice board, steel almirah, more
    # windows, a chart, a dustbin); nothing inside the original composition moves
    classroom_wings(c, t, P, lw, offs)
    # teacher desk (behind the back row, right of centre)
    teacher_desk(c, 470, 640, P, lw)
    if p.get("students", True) if isinstance(p, dict) else True:
        students(c, t, P, lw)
    c.restore()


FANS_X = (-390.0, 360.0, 1110.0)
FAN_Y = {"classroom": 58.0, "home": 52.0}
FAN_R = 121.0                   # blade tip (105) + blade half width (13) + ink
FAN_CHEAT = 150.0               # how far (wall design units) the camera may cheat a fan sideways for a shot
LOTA_XY = (290.0, 770.0)        # the steel lota on the floor beside the tulsi stool (home)
LOTA_CHEAT = 70.0               # ... it may stand up to this far either side for a shot (in front of the stool too)


def fan_box(x, y):
    """Wall-layer design box of a ceiling fan drawn at (x, y): rod, hub and the blades' sweep."""
    return (x - FAN_R, -10.0, x + FAN_R, y + 26.0)


# Set pieces the camera keeps clear of the cast (engine/framing.py clear_set). Thin or small pieces only: a fan blade
# that meets a face reads as a stick in the mouth or through the head, and a small floor piece cut to a sliver by a
# figure reads as an unreadable blob. Big pieces (photo, calendar, sofa, board) may sit behind a head as usual.
#   avoid "face": the piece's box may not meet a visible face (head incl. hair, plus a margin). The camera cheats it
#                 sideways up to `cheat` design units (as a film crew moves a background piece for a close-up), or
#                 leaves it out of the shot when that is not enough.
#   avoid "figure": the piece may not meet any part of a figure (face, body, hands, held items): cheated sideways up
#                 to `cheat`, else left out of the shot.
# layer: "wall" (inside the wall layer) or "fan" (the fan's S6 parallax depth). x_shift: share of the `shift`
# parameter the piece moves with (the wall moves 0.6, the fans 0.4).
def set_pieces(name, params=None, d=1.0):
    """-> [{id, kind, box (wall-layer design units, over the shot's `shift` range), avoid, cheat, layer}]."""
    L = _loc(name)
    if L is not None:
        return L.set_pieces(name, params, d)
    if name not in FUNCS:
        return []
    p = params if isinstance(params, dict) else {}
    shifts = sorted({float(val(p.get("shift", 0), tt, d)) for tt in (0.0, d * .5, d)}) if d > 0 else [0.0]

    def over(b, share):
        xs = [v * share for v in shifts]
        return (b[0] + min(xs), b[1], b[2] + max(xs), b[3])
    out = [{"id": f"fan{k}", "kind": "fan", "box": over(fan_box(fx, FAN_Y[name]), .4), "avoid": "face",
            "cheat": FAN_CHEAT, "layer": "fan"} for k, fx in enumerate(FANS_X)]
    if name == "home":
        lx, ly = LOTA_XY
        out.append({"id": "lota", "kind": "lota", "box": over((lx - 18, ly - 26, lx + 18, ly + 14), .6),
                    "avoid": "figure", "cheat": LOTA_CHEAT, "layer": "wall"})
    return out


# Strong horizontal architectural lines of each redrawn location (wall-layer design y range of the drawn band):
# engine/framing.py clear_lines keeps them out of the big faces of a close shot (no line through a head or along a
# chin / neck: a "decapitation" tangent), by cheating the set up or down when no feet are in the frame.
SET_LINES = {"home": [("cornice", 56.0, 64.0), ("skirting", 770.0, 782.0)],
             "classroom": [("cornice", 66.0, 74.0), ("dado", 560.0, 572.0), ("skirting", FLOOR_Y - 8.0, FLOOR_Y + 2.0)]}


def set_lines(name):
    """-> [{id, y0, y1}]: the location's strong horizontal lines (wall-layer design units)."""
    L = _loc(name)
    if L is not None:
        return L.set_lines(name)
    return [{"id": i, "y0": a, "y1": b} for i, a, b in SET_LINES.get(name, [])]


def piece_dx(offs, pid):
    """The camera's sideways cheat (design units) of set piece pid for this shot; None: left out of the shot."""
    return ((offs or {}).get("set") or {}).get(pid, 0.0)


def lota(c, x, y, steel, lw):
    """A steel lota standing on the floor at (x, y): round belly, a neck and a flared rim, a highlight."""
    ell_path(c, x, y - 2, 15, 12); fill_ink(c, steel, lw * .8)
    poly_path(c, [(x - 7, y - 12), (x + 7, y - 12), (x + 10, y - 20), (x - 10, y - 20)]); fill_ink(c, steel, lw * .8)
    ell_path(c, x, y - 21, 12, 3.5); fill_ink(c, mix(steel, "ffffff", .25), lw * .8)
    ell_path(c, x - 6, y - 5, 3.5, 5); src(c, mix(steel, "ffffff", .6)); c.fill()


def _window2(c, wx, wy, ww, wh, t, P, lw, far):
    """A second classroom window (sky, a far roof line and a tree), frame drawn like the first one."""
    wall = P["wall"]
    rrect_path(c, wx, wy, ww, wh, 6); fill_ink(c, P["frame"], lw)
    c.rectangle(wx + 10, wy + 10, ww - 20, wh - 20); src(c, mix(P["window"], wall, .12)); c.fill()
    c.save(); c.rectangle(wx + 10, wy + 10, ww - 20, wh - 20); c.clip()
    c.translate(far, 0)
    for j, (dx, hh) in enumerate(((0, 60), (40, 95), (95, 70))):
        c.rectangle(wx + dx, wy + wh - 10 - hh, 46, hh); src(c, mix("9fb2c4", P["window"], .3)); c.fill()
    sw = math.sin(t * 1.3 + wx) * 3
    ell_path(c, wx + 30 + sw, wy + 70, 34, 26); src(c, mix(P["plant"], "ffffff", .1)); c.fill()
    c.restore()
    c.rectangle(wx + ww / 2 - 4, wy + 10, 8, wh - 20); src(c, P["frame"]); c.fill()
    c.rectangle(wx + 10, wy + wh / 2 - 4, ww - 20, 8); src(c, P["frame"]); c.fill()


def classroom_wings(c, t, P, lw, offs):
    """The classroom past the 720-wide composition: right - a half-open door to the corridor, a notice board with
    pinned chits, a steel almirah, a second window; left - a chart of the planets, a dustbin, a third window."""
    wall = P["wall"]
    far = offs.get("far", 0.0)
    # door (painted green, half open on a dark corridor, a latch, a ventilator above)
    dx0, dy0, dw, dh = 790, 340, 150, FLOOR_Y - 340
    rrect_path(c, dx0 - 12, dy0 - 12, dw + 24, dh + 12, 4); fill_ink(c, darker(P["wood"], .95), lw)
    c.rectangle(dx0, dy0, dw, dh); src(c, "3a3540"); c.fill()
    c.rectangle(dx0, dy0 + dh - 70, dw, 70); src(c, "4a4452"); c.fill()          # the corridor floor beyond
    poly_path(c, [(dx0 + dw, dy0), (dx0 + dw + 46, dy0 - 18), (dx0 + dw + 46, dy0 + dh + 8), (dx0 + dw, dy0 + dh)])
    fill_ink(c, "4f8f6f", lw)
    for yy in (dy0 + 40, dy0 + dh * .55):
        poly_path(c, [(dx0 + dw + 8, yy), (dx0 + dw + 38, yy - 10), (dx0 + dw + 38, yy + 110), (dx0 + dw + 8, yy + 118)])
        src(c, darker("4f8f6f", .88)); c.fill()
    line(c, [(dx0 + dw + 12, dy0 + dh * .5), (dx0 + dw + 30, dy0 + dh * .49)], "d8c06a", 4)
    rrect_path(c, dx0 + 20, dy0 - 70, dw - 40, 38, 3); fill_ink(c, P["frame"], lw)
    for k_ in range(4):
        c.rectangle(dx0 + 30 + k_ * 24, dy0 - 64, 4, 26); src(c, darker(P["frame"], .8)); c.fill()
    # notice board with chits (no text: scribble lines, a timetable grid, a doodle)
    nx, ny, nw, nh = 975, 250, 190, 180
    rrect_path(c, nx - 8, ny - 8, nw + 16, nh + 16, 6); fill_ink(c, P["wood"], lw)
    c.rectangle(nx, ny, nw, nh); src(c, "d9b27c"); c.fill()
    chits = [(nx + 12, ny + 14, 60, 70, "fff4c8", -.05), (nx + 82, ny + 10, 90, 64, "ffffff", .03),
             (nx + 18, ny + 96, 70, 66, "cfe8ff", .04), (nx + 100, ny + 86, 72, 80, "ffd6d6", -.04)]
    for cx_, cy_, cw_, ch_, col, rot in chits:
        c.save(); c.translate(cx_ + cw_ / 2, cy_ + ch_ / 2); c.rotate(rot)
        c.rectangle(-cw_ / 2, -ch_ / 2, cw_, ch_); fill_ink(c, mix(col, wall, .1), lw * .6)
        for r_ in range(3):
            line(c, [(-cw_ / 2 + 8, -ch_ / 2 + 16 + r_ * 14), (cw_ / 2 - 10 - (r_ % 2) * 12, -ch_ / 2 + 16 + r_ * 14)],
                 mix("6c6a70", col, .3), 2)
        ell_path(c, 0, -ch_ / 2 + 4, 4, 4); src(c, P["accent"]); c.fill()
        c.restore()
    # steel almirah (two doors, a handle, a lock)
    ax, ay, aw, ah = 1225, 410, 140, FLOOR_Y - 410
    rrect_path(c, ax, ay, aw, ah, 6); fill_ink(c, mix("9aa3ad", wall, .15), lw)
    line(c, [(ax + aw / 2, ay + 8), (ax + aw / 2, ay + ah - 8)], darker("9aa3ad", .75), 2.5)
    for hx_ in (ax + aw / 2 - 12, ax + aw / 2 + 12):
        rrect_path(c, hx_ - 3, ay + ah * .4, 6, 44, 2); fill_ink(c, "d8dce2", lw * .6)
    ell_path(c, ax + aw / 2 + 24, ay + ah * .4 + 60, 5, 7); fill_ink(c, "c9a23a", lw * .5)
    rrect_path(c, ax + 14, ay - 26, 46, 26, 3); fill_ink(c, mix(P["accent"], wall, .3), lw)   # a box on top
    _window2(c, 1430, 190, 150, 270, t, P, lw, far)
    _window2(c, -620, 190, 150, 270, t, P, lw, far)
    # chart of the planets (original art, no text)
    qx, qy, qw, qh = -330, 250, 160, 190
    rrect_path(c, qx, qy, qw, qh, 4); fill_ink(c, mix("23305a", wall, .1), lw)
    ell_path(c, qx + 14, qy + qh / 2, 30, 60); src(c, mix("ffcf4a", wall, .1)); c.fill()
    for j, (r_, col) in enumerate(((6, "c9c3b8"), (9, "e8b067"), (10, "5aa0e0"), (7, "d0684a"), (16, "e2b98a"),
                                   (14, "e8d39a"))):
        px_ = qx + 56 + j * 18 + (j > 3) * 6
        ell_path(c, px_, qy + qh / 2 + (j % 2) * 14 - 7, r_, r_); src(c, mix(col, wall, .1)); c.fill()
    # dustbin with a paper ball
    rrect_path(c, -130, 735, 50, 65, 6); fill_ink(c, mix("3f8f5a", wall, .15), lw)
    ell_path(c, -105, 732, 14, 11); fill_ink(c, "f4f1e6", lw * .6)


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
        elif mode == "eat":
            # secretly eating from a tiffin under the desk lid: the hand goes to the mouth now and then
            k_ = ((t + i * .9) % 3.2) / 3.2
            bite = max(0.0, min(1.0, (k_ - .55) / .12)) * max(0.0, min(1.0, (.95 - k_) / .12))
            rrect_path(c, -28, -76, 56, 92, 20); _fi(c, shirt, ink, lw)
            c.save(); c.translate(0, -98); c.rotate(-.06 * bite)
            ell_path(c, 0, 0, 24, 27); _fi(c, skin, ink, lw)
            c.move_to(-26, -3); c.curve_to(-28, -34, 28, -34, 26, -3); c.curve_to(13, -16, -13, -16, -26, -3)
            _fi(c, hair, ink, lw)
            for ex in (-8, 8):
                ell_path(c, ex - 3, 2, 2.6, 3.4); src(c, ink); c.fill()
            ell_path(c, 0, 14, 5 if bite > .5 else 4, 4 if bite > .5 else 2); src(c, ink); c.fill()   # chewing
            c.restore()
            hx, hy = 18 - 14 * bite, -40 - 50 * bite
            line(c, [(20, -60), (hx, hy)], shirt, 12)
            ell_path(c, hx, hy, 8, 8); _fi(c, skin, ink, lw)
            # the steel tiffin on the desk
            rrect_path(c, -30, -22, 30, 22, 4); _fi(c, mix("c9ccd2", wall, HAZE), ink, lw * .8)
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


def home(c, t, d, p, pal=None, offs=None):
    """Living room, Remotion-style composition: light from the window on the left, a garlanded family photo, wall
    clock and a calendar above the sofa, ceiling fan, tulsi plant on a stool, a rug. Floor line at HOME_FLOOR_Y so
    full-body staging has room (feet on the floor, faces in the safe box). Colours: legacy `home` palette keys
    (genre presets keep working: horror's dark home), plus HOME defaults for the new pieces."""
    offs = offs or {}
    P = dict(HOME)
    P.update({k: v for k, v in (pal or {}).items() if isinstance(v, str)})
    shift = val(p.get("shift", 0), t, d) if isinstance(p, dict) else 0.0
    wall = P["wall"]
    lw = 3.2
    src(c, wall); c.paint()
    c.save(); c.translate(shift * .6, 0)
    # wallpaper stripes, ceiling, cornice
    for k in range(-20, 34):
        c.rectangle(k * 70, 60, 30, HOME_FLOOR_Y - 60); src(c, P["wall2"]); c.fill()
    c.rectangle(-1400, -1100, 3600, 1160); src(c, P["ceiling"]); c.fill()
    c.rectangle(-1400, 56, 3600, 8); src(c, darker(wall, .8)); c.fill()
    # window (light source, upper left) with curtains that sway a little
    wx, wy, ww, wh = -30, 170, 190, 280
    rrect_path(c, wx, wy, ww, wh, 6); fill_ink(c, mix("fff6e6", wall, .1), lw)
    c.rectangle(wx + 10, wy + 10, ww - 20, wh - 20); src(c, mix(P["window"], wall, .1)); c.fill()
    c.save(); c.rectangle(wx + 10, wy + 10, ww - 20, wh - 20); c.clip()
    c.translate(offs.get("far", 0.0), 0)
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
    for k_, fx_ in enumerate(FANS_X):
        cx_ = piece_dx(offs, f"fan{k_}")
        if cx_ is not None:
            fan(c, fx_ + cx_ + shift * .4 + offs.get("fan", 0.0), FAN_Y["home"], t + (fx_ - 360) * .0007,
                {"wall": wall}, lw)
    c.save(); c.translate(shift * .6, 0)
    # floor: tiles (flat bands, no ramps), skirting, rug
    c.rectangle(-1400, HOME_FLOOR_Y, 3600, 1900); src(c, P["floor"]); c.fill()
    for i, y in enumerate((812, 862, 935, 1035, 1170, 1340, 1560, 1830, 2150)):
        c.rectangle(-1400, y, 3600, 3); src(c, darker(P["floor"], .9)); c.fill()
    for k in range(-14, 26):
        line(c, [(360 + (k - 6) * 60, HOME_FLOOR_Y), (360 + (k - 6) * 410, 2600)], darker(P["floor"], .92), 3)
    c.rectangle(-1400, HOME_FLOOR_Y - 10, 3600, 12); src(c, darker(wall, .72)); c.fill()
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
    if piece_dx(offs, "lota") is not None:
        lota(c, LOTA_XY[0], LOTA_XY[1], P["steel"], lw)
    home_wings(c, t, P, lw, offs)
    # rug in the middle of the room
    rrect_path(c, 120, 960, 480, 120, 20); fill_ink(c, P["rug"], lw)
    rrect_path(c, 140, 976, 440, 88, 14); src(c, P["rug2"]); c.set_line_width(5); c.stroke()
    c.restore()


def home_wings(c, t, P, lw, offs):
    """The living room past the 720-wide composition: right - a TV with its crocheted cover on a showcase of good
    plates, the kitchen doorway with a curtain and a marigold toran; left - a shoe rack with chappals, a decorative
    wall plate, a dining chair."""
    wall = P["wall"]
    F = HOME_FLOOR_Y
    # showcase cabinet with glass doors and the guests-only crockery
    sx, sy, sw_, sh_ = 820, 560, 250, F - 560
    rrect_path(c, sx, sy, sw_, sh_, 6); fill_ink(c, P["frame"], lw)
    for j in range(2):
        gx = sx + 14 + j * (sw_ - 28) / 2
        c.rectangle(gx, sy + 16, (sw_ - 40) / 2, sh_ - 70); src(c, mix("cfe6ee", P["frame"], .35)); c.fill()
        for q in range(3):
            ell_path(c, gx + 22 + q * 34, sy + 60, 14, 14); fill_ink(c, mix("f6efe2", wall, .1), lw * .5)
        for q in range(2):
            rrect_path(c, gx + 24 + q * 46, sy + 112, 26, 30, 4); fill_ink(c, mix(("e2a44a", "6fa0d8")[q], wall, .1),
                                                                          lw * .5)
    c.rectangle(sx + 10, sy + sh_ - 46, sw_ - 20, 30); src(c, darker(P["frame"], .85)); c.fill()
    # the TV on top, with its crocheted cover (lace scallops)
    tx, ty, tw, th = sx + 40, sy - 140, 170, 130
    rrect_path(c, tx, ty, tw, th, 8); fill_ink(c, "2c2c34", lw)
    rrect_path(c, tx + 12, ty + 12, tw - 24, th - 34, 4); src(c, mix("3d4b5c", wall, .05)); c.fill()
    c.move_to(tx - 6, ty - 4); c.line_to(tx + tw + 6, ty - 4); c.line_to(tx + tw + 6, ty + 30)
    for q in range(8, -1, -1):
        c.arc(tx - 6 + (q + .5) * (tw + 12) / 9, ty + 30, (tw + 12) / 18, 0, math.pi)
    c.close_path(); fill_ink(c, "fbf7ee", lw * .6)
    rrect_path(c, tx + tw / 2 - 24, ty + th, 48, 10, 2); fill_ink(c, "2c2c34", lw * .6)
    # kitchen doorway: a dark opening, a printed curtain drawn to one side, a marigold toran
    kx, ky, kw, kh = 1140, 330, 150, F - 330
    rrect_path(c, kx - 10, ky - 10, kw + 20, kh + 10, 4); fill_ink(c, darker(P["frame"], .9), lw)
    c.rectangle(kx, ky, kw, kh); src(c, "5a4a3e"); c.fill()
    c.rectangle(kx, ky + kh * .55, kw, kh * .45); src(c, "6b5a4c"); c.fill()
    sway = math.sin(t * 1.1) * 4
    poly_path(c, [(kx, ky), (kx + 58, ky), (kx + 40 + sway, ky + kh), (kx, ky + kh)]); fill_ink(c, P["curtain"], lw)
    for q in range(5):
        for r_ in range(2):
            ell_path(c, kx + 12 + r_ * 20 + q * 2, ky + 40 + q * 85, 4, 4); src(c, mix("fff1d6", P["curtain"], .2))
            c.fill()
    for q in range(11):
        u = q / 10
        ell_path(c, kx - 6 + (kw + 12) * u, ky - 4 + 16 * math.sin(math.pi * u), 7, 7)
        src(c, P["marigold"] if q % 2 else mix(P["marigold"], "e24a2a", .35)); c.fill()
    # left: shoe rack with chappals, a wall plate, a dining chair
    rx, ry = -290, 690
    rrect_path(c, rx, ry, 160, F - ry, 4); fill_ink(c, mix(P["frame"], wall, .15), lw)
    for r_ in range(2):
        c.rectangle(rx + 8, ry + 14 + r_ * 40, 144, 4); src(c, darker(P["frame"], .8)); c.fill()
        for q in range(3):
            ell_path(c, rx + 30 + q * 48, ry + 10 + r_ * 40, 16, 6); fill_ink(c, ("c0483e", "3a3a48", "e0a030")[q], lw * .5)
    ell_path(c, -210, 300, 46, 46); fill_ink(c, mix("f4efe4", wall, .1), lw)
    for q in range(8):
        a = q / 8 * TAU
        ell_path(c, -210 + 30 * math.cos(a), 300 + 30 * math.sin(a), 6, 6); src(c, mix(P["rug"], wall, .2)); c.fill()
    ell_path(c, -210, 300, 14, 14); src(c, mix(P["marigold"], wall, .2)); c.fill()
    cx_ = -520
    rrect_path(c, cx_, 560, 70, 150, 8); fill_ink(c, mix(P["frame"], wall, .05), lw)
    rrect_path(c, cx_ - 10, 690, 110, 18, 4); fill_ink(c, darker(P["frame"], .9), lw)
    for lx in (cx_ - 4, cx_ + 84):
        c.rectangle(lx, 706, 10, F - 706 + 6); src(c, darker(P["frame"], .8)); c.fill()


def _fi(c, fill, ink, lw):
    src(c, fill); c.fill_preserve(); src(c, ink); c.set_line_width(lw); c.stroke()


# G9: the hand-drawn G1-G8 classroom and home are kept as the visual reference of their YAML ports
# (locations/classroom.yaml, locations/home.yaml); every location id with a YAML file is drawn from data.
FUNCS = {"classroom": classroom, "home": home}
KIT = dict(FUNCS)


class _Dark(set):
    """Locations that get the rim light automatically: legacy dark sets plus YAML locations lit at night / dark."""
    def __contains__(self, name):
        if set.__contains__(self, name):
            return True
        from . import locations
        try:
            return locations.is_dark(name)
        except Exception:      # noqa: BLE001
            return False


DARK = _Dark({"night-room", "forest", "dark-corridor", "abandoned-house", "stage", "gym"})


def _loc(name):
    from . import locations
    return locations if locations.has(name) else None


def has(name):
    return _loc(name) is not None or name in FUNCS


def draw(c, name, t, d, params, pal=None, legacy_pal=None, offs=None, kit=False):
    """pal: the preset's direction palette (classroom keys); legacy_pal: the preset's backgrounds.colors.<name>
    (home keys), so genre colours carry over to the redrawn locations. offs: S6 parallax offsets (classroom).
    G9: a location with a YAML file is drawn by engine/locations.py (kit=True draws the G1-G8 hand-drawn set)."""
    L = None if kit else _loc(name)
    if L is not None:
        L.draw_set(c, name, t, d, params or {}, None, offs)
        return
    FUNCS[name](c, t, d, params or {}, legacy_pal if name == "home" else pal, offs=offs)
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
    L = _loc(name)
    return L.stand(name) if L is not None else STAND.get(name)


# S5 camera framing (engine/framing.py): the drawn set extends far beyond the 720x1280 frame (walls, ceiling and floor
# bands above), so a camera that pulls back, rolls (dutch) or tilts (low/high angle) never shows an empty edge.
EXTENT = {"classroom": (-1400.0, -1100.0, 2200.0, 2600.0), "home": (-1400.0, -1100.0, 2200.0, 2680.0)}
# Eye-level horizon of each drawn set (design y): the eye line of a reference adult standing anywhere on the floor in
# the reference (staged) view. Wide rows stand with their eyes on it, so camera height and perspective follow it.
HORIZON = {"classroom": 560.0, "home": 560.0}
# Details an insert or an extreme close-up can frame (design box on the wall layer)
DETAILS = {"classroom": {"clock": (626.0, 90.0, 710.0, 174.0), "board": (138.0, 148.0, 632.0, 472.0),
                         "window": (-40.0, 190.0, 110.0, 460.0), "fan": (250.0, 25.0, 470.0, 75.0),
                         "poster": (650.0, 300.0, 740.0, 420.0), "chai": (604.0, 610.0, 640.0, 642.0),
                         "teacher-desk": (470.0, 600.0, 660.0, 766.0)},
           "home": {"clock": (612.0, 102.0, 688.0, 178.0), "photo": (290.0, 196.0, 460.0, 350.0),
                    "calendar": (516.0, 216.0, 616.0, 344.0), "window": (-30.0, 170.0, 160.0, 450.0),
                    "sofa": (312.0, 600.0, 768.0, 782.0), "plant": (190.0, 600.0, 272.0, 780.0)}}


def extent(name):
    """Design-space box the location is drawn over (None: only the 720x1280 frame is safe)."""
    L = _loc(name)
    return L.extent(name) if L is not None else EXTENT.get(name)


def details(name):
    """Focus targets of a location: {name: design box on the wall layer}."""
    L = _loc(name)
    return L.details(name) if L is not None else DETAILS.get(name) or {}


def detail_box(name, detail):
    dd = details(name)
    if detail in dd:
        return dd[detail]
    alt = str(detail or "").replace("-", "_")
    return dd.get(alt) or dd.get(str(detail or "").replace("_", "-"))


def horizon(name, stand=None):
    L = _loc(name)
    if L is not None:
        return L.horizon(name)
    if name in HORIZON:
        return HORIZON[name]
    return (stand - 285.0) if stand is not None else 560.0
