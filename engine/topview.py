"""S5 top view (`angle: top`): the location as a floor plan and the cast seen from directly above.

Skill section 4: top view = plan or isolation. The camera looks straight down, so there is no horizon and no
perspective: the plan is drawn in the 720x1280 design space (the board wall at the top, desks and the background
students in the middle, the open floor where the cast stands at the bottom) and the framing camera only zooms,
shifts and rolls it.

Characters from above keep their identity from characters/<id>.yaml (v2 rig data): head = hair colour and style
(bald patch, bun, ponytail, braid, turban, hijab, cap) with a crescent of skin and the nose towards the facing,
shoulders in the top colour, arms and hands per gesture (point, hands-up, phone, hold, arms-crossed, ...), shoes
peeking out in front, held items in the hands. The dog and the ghost have their own plan shapes. A character's plan
position comes from the same world staging as the front views (x, and the depth of its ground line on the floor),
so a cut from a wide front shot to the top view keeps everyone's place.
"""
import math

import cairo

from . import W, H, stage2, bg2
from .anim import active
from .flat import INK, TAU, src, mix, darker, lighter, ell_path, rrect_path, poly_path, fill_ink, line, curve
from . import telemetry as tel_mod

PLAN_Y0 = 610.0           # plan y of the floor's stand line (the front edge of the desks area)
PLAN_DEPTH = 0.9          # plan px per design px of ground depth in the front view
PLAN_K = .7               # plan px per rig unit (cartoon-exaggerated: people read at a glance)
PLAN_MAX_Y = 1180.0


# ------------------------------------------------------------------ plan positions
def plan_pos(st, stand):
    x = st["root"][0]
    g = st["root"][1]
    s = stand if stand is not None else 845.0
    y = PLAN_Y0 + max(0.0, g - s) * PLAN_DEPTH
    return x, min(PLAN_MAX_Y, y)


def _heading(st, others, stand):
    """Plan heading (radians, 0 = facing down the screen) towards the character's look target."""
    px, py = plan_pos(st, stand)
    tgt = st.get("target")
    if tgt is not None:
        best = None
        for o in others:
            if o is st:
                continue
            ox, oy = plan_pos(o, stand)
            dd = abs(o["face"][0] - tgt[0]) + abs(o["face"][1] - tgt[1])
            if best is None or dd < best[0]:
                best = (dd, ox, oy)
        if best is not None:
            return math.atan2(-(best[1] - px), best[2] - py)
    if st.get("look") is not None and abs(st["f"]) > .05:
        return -math.copysign(.9, st["f"])
    return 0.0


# ------------------------------------------------------------------ the plan drawings
def classroom_plan(c, t, P, students=True):
    floor = P["floor"]
    src(c, floor); c.paint()
    for k in range(-30, 60):                    # planks
        c.rectangle(-2000, k * 46, 6000, 3); src(c, darker(floor, .9)); c.fill()
    # window light patch from the left wall
    poly_path(c, [(0, 300), (0, 520), (260, 620), (260, 400)]); src(c, mix(floor, "ffffff", .14)); c.fill()
    # walls: thick bands seen from above, the board on the top wall, window on the left, door on the right
    wall = darker(P["wall"], .9)
    c.rectangle(-2000, -2000, 6000, 2080); src(c, wall); c.fill()
    c.rectangle(-2000, -2000, 2000 - 0, 6000); src(c, wall); c.fill()
    c.rectangle(W, -2000, 2000, 6000); src(c, wall); c.fill()
    for x0, x1 in ((-14, 0), (W, W + 14)):
        c.rectangle(x0, 80, x1 - x0, 4000); src(c, darker(wall, .8)); c.fill()
    c.rectangle(-2000, 70, 6000, 14); src(c, darker(wall, .8)); c.fill()
    rrect_path(c, 150, 84, 440, 26, 4); fill_ink(c, P["board"], 3)
    c.rectangle(170, 110, 400, 8); src(c, P["wood"]); c.fill()
    c.rectangle(250, 110, 30, 6); src(c, P["chalk"]); c.fill()
    c.rectangle(-10, 290, 14, 240); src(c, P["window"]); c.fill()
    c.rectangle(W - 6, 900, 14, 150); src(c, "8a5a2e"); c.fill()
    c.save(); c.translate(W - 6, 900); c.rotate(.5)
    c.rectangle(-150, -6, 150, 12); src(c, "a8744a"); c.fill(); c.restore()
    # teacher desk with a chai cup, a register and a duster
    rrect_path(c, 470, 160, 200, 90, 6); fill_ink(c, mix(darker(P["desk"], .85), "ffffff", .12), 3)
    rrect_path(c, 490, 175, 60, 44, 3); fill_ink(c, mix(P["main"], P["wall"], .3), 2.5)
    ell_path(c, 630, 195, 13, 13); fill_ink(c, "f2efe6", 2.5)
    ell_path(c, 630, 195, 8, 8); src(c, "b07a45"); c.fill()
    if students:
        _students(c, t, P)
    # the ceiling fan's shadow turning on the floor (background life)
    c.save(); c.translate(360, 640); c.rotate(t * 7.5)
    for i in range(3):
        c.save(); c.rotate(i * TAU / 3)
        rrect_path(c, 10, -10, 120, 20, 10); src(c, "000000", .07); c.fill()
        c.restore()
    c.restore()


DESKS = [(70, 330), (290, 330), (510, 330), (70, 480), (290, 480), (510, 480)]


def _students(c, t, P):
    wall = P["wall"]
    desk = P["desk"]
    shirts = ["f3efe4", "6fa89a", "d98a7a", "8c8fc4", "e2a7a1", "e6c068", "9cc6e8", "c7a2d8", "a8d08d", "f0b47a",
              "b9b4ac", "7fb3a8"]
    hairs = ["2a1d19", "1e1715", "2c1f1a", "241818", "1e1414", "3a2a20"]
    n = 0
    for di, (dx, dy) in enumerate(DESKS):
        for sx in (35, 105):
            x, y = dx + sx, dy
            mode = "sleep" if (di, sx) == (0, 35) else "whisper" if (di, sx) in ((4, 105), (5, 35)) else "sit"
            shirt = mix(shirts[n % len(shirts)], wall, .25)
            hair = mix(hairs[n % len(hairs)], wall, .2)
            skin = mix(("c58f66", "9d6a49", "c48a62", "b27c55")[n % 4], wall, .2)
            n += 1
            # sitting above (north of) the desk, facing down towards the cast
            if mode == "sleep":
                ell_path(c, x, y - 28, 28, 18); fill_ink(c, shirt, 2.5)
                ell_path(c, x - 14, y + 4, 12, 8); fill_ink(c, skin, 2)
                ell_path(c, x + 14, y + 4, 12, 8); fill_ink(c, skin, 2)
                ell_path(c, x, y + 2, 17, 17); fill_ink(c, hair, 2.5)
                ph = (t * .55) % 1.0
                for k in range(2):
                    zx, zy, zs = x + 22 + k * 10 + ph * 18, y - 20 - k * 14 - ph * 30, 4 + ph * 4
                    line(c, [(zx - zs, zy - zs), (zx + zs, zy - zs), (zx - zs, zy + zs), (zx + zs, zy + zs)],
                         mix("3b3550", wall, .3), 2)
                continue
            lean = 0.0
            if mode == "whisper":
                env = .5 + .5 * math.sin(t * 2.4 + n)
                lean = (12 if sx == 105 else -12) * env
            ell_path(c, x, y - 30, 26, 16); fill_ink(c, shirt, 2.5)
            ell_path(c, x - 22, y - 10, 7, 7); fill_ink(c, skin, 2)
            ell_path(c, x + 22, y - 10, 7, 7); fill_ink(c, skin, 2)
            ell_path(c, x + lean, y - 30, 17, 17); fill_ink(c, skin, 2.5)
            ell_path(c, x + lean, y - 34, 17, 14); fill_ink(c, hair, 2.5)
        rrect_path(c, dx, dy - 6, 140, 44, 4); fill_ink(c, mix(desk, "ffffff", .08), 2.5)
        rrect_path(c, dx + 12, dy + 2, 34, 24, 2); src(c, mix("f7f3e8", wall, .15)); c.fill()   # notebook
        rrect_path(c, dx + 88, dy + 4, 28, 20, 2); src(c, mix("5a7bd6", wall, .3)); c.fill()


def home_plan(c, t, P):
    floor = P["floor"]
    src(c, floor); c.paint()
    for k in range(-30, 60):
        c.rectangle(-2000, k * 64, 6000, 3); src(c, darker(floor, .9)); c.fill()
        c.rectangle(k * 64, -2000, 3, 6000); src(c, darker(floor, .9)); c.fill()
    wall = darker(P["wall"], .9)
    c.rectangle(-2000, -2000, 6000, 2080); src(c, wall); c.fill()
    c.rectangle(-2000, -2000, 2000, 6000); src(c, wall); c.fill()
    c.rectangle(W, -2000, 2000, 6000); src(c, wall); c.fill()
    c.rectangle(-2000, 70, 6000, 14); src(c, darker(wall, .8)); c.fill()
    c.rectangle(-10, 260, 14, 220); src(c, P["window"]); c.fill()
    poly_path(c, [(0, 260), (0, 480), (240, 580), (240, 360)]); src(c, mix(floor, "ffffff", .13)); c.fill()
    # sofa against the top wall (U shape), cushions; tulsi pot; rug
    rrect_path(c, 300, 90, 400, 70, 18); fill_ink(c, darker(P["sofa"], .86), 3)
    rrect_path(c, 300, 140, 400, 110, 22); fill_ink(c, P["sofa"], 3)
    for cx_ in (370, 470, 570, 650):
        rrect_path(c, cx_ - 40, 150, 70, 60, 14); fill_ink(c, lighter(P["sofa"], .12), 2.5)
    ell_path(c, 230, 160, 40, 40); fill_ink(c, mix(P["rug"], P["wall"], .2), 3)
    for i in range(7):
        a = i * TAU / 7 + .05 * math.sin(t * 2 + i)
        ell_path(c, 230 + 24 * math.cos(a), 160 + 24 * math.sin(a), 16, 8, a); src(c, P["plant"]); c.fill()
    rrect_path(c, 120, 560, 480, 300, 20); fill_ink(c, P["rug"], 3)
    rrect_path(c, 140, 580, 440, 260, 14); src(c, P["rug2"]); c.set_line_width(6); c.stroke()
    c.save(); c.translate(360, 640); c.rotate(t * 7.5)
    for i in range(3):
        c.save(); c.rotate(i * TAU / 3)
        rrect_path(c, 10, -10, 120, 20, 10); src(c, "000000", .07); c.fill()
        c.restore()
    c.restore()


def generic_plan(c, t, floor="8a6a4a", wall="5a4a40"):
    src(c, floor); c.paint()
    for k in range(-30, 60):
        c.rectangle(-2000, k * 80, 6000, 3); src(c, darker(floor, .88)); c.fill()
        c.rectangle(k * 80, -2000, 3, 6000); src(c, darker(floor, .88)); c.fill()
    c.rectangle(-2000, -2000, 6000, 2080); src(c, wall); c.fill()


def draw_plan(c, bgname, t, R):
    pal2 = (R["preset"].get("direction") or {}).get("palette") if isinstance(R["preset"].get("direction"), dict) \
        else None
    if bgname == "classroom":
        P = dict(bg2.CLASSROOM); P.update(pal2 or {})
        classroom_plan(c, t, P)
    elif bgname == "home":
        P = dict(bg2.HOME)
        cols = (R["preset"].get("backgrounds") or {}).get("colors") or {}
        P.update({k: v for k, v in (cols.get("home") or {}).items() if isinstance(v, str)})
        home_plan(c, t, P)
    else:
        generic_plan(c, t)


# ------------------------------------------------------------------ characters from above
ARM = 1.0


def _hands(C, gesture, sw, t):
    """Hand positions (local plan units, +y = facing direction) per gesture."""
    fw = 1.0
    if gesture == "point":
        return [(-sw - 4, 26), (-sw * .2, sw * 2.4)], "R"
    if gesture in ("hands-up", "open-arms", "shrug"):
        return [(-sw - 52, 18), (sw + 52, 18)], None
    if gesture in ("phone", "texting", "hold", "hold-up", "snatch"):
        return [(-16, 52), (16, 52)], "both"
    if gesture == "arms-crossed":
        return [(-sw * .45, 30), (sw * .45, 30)], None
    if gesture in ("cower", "facepalm", "scratch-head", "hand-on-neck"):
        return [(-sw * .4, 8), (sw * .45, 6)], None
    if gesture in ("fist", "namaste", "pray", "clap"):
        return [(-10, 50), (10, 50)], None
    if gesture == "belly":
        return [(-sw * .6, 34), (sw * .6, 34)], None
    if gesture == "wave":
        return [(-sw - 4, 26), (sw + 40, -20 + 12 * math.sin(t * 12))], None
    return [(-sw - 6, 20 * fw), (sw + 6, 20 * fw)], None


def draw_top_char(c, C, gesture, mood, t, item=None, talk=0.0, opacity=1.0):
    """One character from above at the origin, facing +y, in rig units (the caller scales and rotates)."""
    lw = 5.0
    if C["kind"] == "animal":
        return _dog_top(c, C, mood, t, lw)
    if C["kind"] == "creature":
        return _ghost_top(c, C, t, lw)
    sw = C.get("sw", 60) + 22
    rx = C.get("head_rx", 72) * .78
    breathe = 1 + .02 * math.sin(t * 2.2 + C.get("seed", 0) % 7)
    # shoes peeking out in front of the body
    shoe = C.get("shoes_col") or "2a2027"
    for sx in (-1, 1):
        ell_path(c, sx * sw * .45, sw * .55, 16, 26); fill_ink(c, shoe, lw)
    # skirts / saree / kurta hem around the hips
    if C.get("bottom") in ("saree", "skirt") or C.get("top") in ("saree", "kurta", "dress"):
        col = C.get("accent") if C.get("bottom") == "saree" else C.get("bottom_col", C.get("top_col"))
        ell_path(c, 0, 12, sw * 1.15, sw * .7); fill_ink(c, col or C["top_col"], lw)
    hands, which = _hands(C, gesture, sw, t)
    skin = C["skin"]
    top = C["top_col"]
    for (hx, hy), sx in zip(hands, (-1, 1)):
        sh = (sx * sw * .92, 2)
        line(c, [sh, (hx, hy)], INK, 30)
        line(c, [sh, (hx, hy)], top if C.get("top") not in ("saree", "tshirt", "uniform", "dress") else skin, 22)
        ell_path(c, hx, hy, 13, 13); fill_ink(c, skin, lw)
    if item and which == "both":
        _item_top(c, item, (hands[0][0] + hands[1][0]) / 2, (hands[0][1] + hands[1][1]) / 2 + 10, lw)
    elif item:
        _item_top(c, item, hands[0][0], hands[0][1] + 8, lw)
    # shoulders
    c.save(); c.scale(breathe, breathe)
    rrect_path(c, -sw, -sw * .42, sw * 2, sw * .84, sw * .4); fill_ink(c, top, lw)
    c.save(); rrect_path(c, -sw, -sw * .42, sw * 2, sw * .84, sw * .4); c.clip()
    rrect_path(c, -sw, -sw * .42, sw * 2, sw * .3, 0); src(c, darker(top, .85)); c.fill()      # back in shade
    c.restore()
    if C.get("tie_col"):
        poly_path(c, [(-7, sw * .25), (7, sw * .25), (0, sw * .48)]); src(c, C["tie_col"]); c.fill()
    c.restore()
    # head: skin crescent and nose at the front, hair over the rest
    hy0 = 4 + (2 * math.sin(t * 14) if talk > .2 else 0.0)
    ell_path(c, 0, hy0, rx, rx); fill_ink(c, skin, lw)
    ell_path(c, 0, hy0 + rx * .92, 10, 9); fill_ink(c, skin, lw * .8)                # nose tip
    hair, st = C.get("hair_col", "2a1d19"), C.get("hair", "short")
    acc = C.get("acc") or {}
    c.save(); ell_path(c, 0, hy0, rx, rx); c.clip()
    if st in ("bald", "none"):
        ell_path(c, -rx * .25, hy0 - rx * .2, rx * .35, rx * .2, -.4); src(c, C.get("skin_l", lighter(skin))); c.fill()
    elif st == "bald-sides":
        c.new_sub_path(); c.arc(0, hy0, rx * .98, math.pi * .05, math.pi * .95 + math.pi)
        c.set_line_width(rx * .35); src(c, hair); c.stroke()
        ell_path(c, -rx * .2, hy0 - rx * .1, rx * .3, rx * .18, -.4); src(c, C.get("skin_l", lighter(skin))); c.fill()
    elif st == "hijab":
        src(c, C.get("accent", hair)); c.paint()
    else:
        ell_path(c, 0, hy0 - rx * .3, rx * 1.05, rx * .98); src(c, hair); c.fill()
        dk = darker(hair, .75)
        for u in (-.5, 0, .5):
            curve(c, (rx * u, hy0 - rx * .9), (rx * u * 1.2, hy0 - rx * .2), (rx * u * .9, hy0 + rx * .4), dk, 3)
        if st == "spiky":
            for k in range(7):
                a = math.pi + k * math.pi / 6
                poly_path(c, [(rx * .8 * math.cos(a - .15), hy0 + rx * .8 * math.sin(a - .15)),
                              (rx * 1.1 * math.cos(a), hy0 + rx * 1.1 * math.sin(a)),
                              (rx * .8 * math.cos(a + .15), hy0 + rx * .8 * math.sin(a + .15))]); src(c, hair); c.fill()
    c.restore()
    ell_path(c, 0, hy0, rx, rx); src(c, INK); c.set_line_width(lw); c.stroke()
    if st == "bun":
        ell_path(c, 0, hy0 - rx * .55, rx * .38, rx * .38); fill_ink(c, hair, lw)
    elif st in ("ponytail", "braid"):
        for k in range(4 if st == "braid" else 1):
            ell_path(c, 0, hy0 - rx * (1.05 + .3 * k), rx * .22, rx * (.25 if st == "braid" else .5)); fill_ink(c, hair, lw)
    elif st == "long":
        ell_path(c, 0, hy0 - rx * .9, rx * .9, rx * .6); fill_ink(c, hair, lw)
        ell_path(c, 0, hy0, rx, rx); src(c, INK); c.set_line_width(lw); c.stroke()
    elif st == "turban":
        for k in range(3):
            c.new_sub_path(); c.arc(0, hy0, rx * (.85 - .25 * k), 0, TAU); src(c, darker(hair, .8)); c.set_line_width(3)
            c.stroke()
    if "cap" in acc:
        col = acc["cap"] or "d63a3a"
        ell_path(c, 0, hy0 - rx * .1, rx * .95, rx * .9); fill_ink(c, col, lw)
        ell_path(c, 0, hy0 + rx * .85, rx * .6, rx * .3); fill_ink(c, darker(col, .8), lw)
    if C.get("glasses"):
        for sx in (-1, 1):
            line(c, [(sx * rx * .55, hy0 + rx * .78), (sx * rx * .15, hy0 + rx * .95)], INK, 3)
    _marks(c, mood, t, rx, hy0)


def _marks(c, mood, t, rx, hy0):
    """Comic marks readable from above."""
    if mood in ("shocked", "scared"):
        for k in range(5):
            a = -math.pi / 2 + (k - 2) * .45
            r0, r1 = rx * 1.25, rx * 1.55 + 4 * math.sin(t * 20 + k)
            line(c, [(r0 * math.cos(a), hy0 + r0 * math.sin(a)), (r1 * math.cos(a), hy0 + r1 * math.sin(a))], INK, 4)
    elif mood == "angry":
        x0, y0 = rx * .7, hy0 - rx * .9
        for a in (0, math.pi / 2, math.pi, 3 * math.pi / 2):
            curve(c, (x0 + 6 * math.cos(a), y0 + 6 * math.sin(a)), (x0 + 16 * math.cos(a + .6), y0 + 16 * math.sin(a + .6)),
                  (x0 + 16 * math.cos(a), y0 + 16 * math.sin(a)), "d8322a", 4)
    elif mood in ("embarrassed", "nervous", "sad"):
        ell_path(c, rx * 1.05, hy0 - rx * .3, 8, 12); fill_ink(c, "8fd3f5", 2.5)


def _item_top(c, item, x, y, lw):
    if item in ("phone", "phone-ear"):
        rrect_path(c, x - 14, y - 22, 28, 44, 5); fill_ink(c, "1e1f26", lw * .8)
        rrect_path(c, x - 10, y - 18, 20, 34, 3); src(c, "79c6f0"); c.fill()
    elif item in ("report-card", "paper"):
        c.save(); c.translate(x, y); c.rotate(-.1)
        rrect_path(c, -26, -32, 52, 64, 3); fill_ink(c, "f7f3e8", lw * .8)
        c.new_sub_path(); c.arc(10, -14, 9, 0, TAU); c.set_source_rgb(.82, .12, .12); c.set_line_width(3); c.stroke()
        c.restore()
    elif item == "tiffin":
        ell_path(c, x, y, 26, 26); fill_ink(c, "d3d7dd", lw * .8)
        ell_path(c, x, y, 16, 16); src(c, "e9ecef"); c.fill()
        line(c, [(x - 26, y), (x + 26, y)], "8d939c", 4)


def _dog_top(c, C, mood, t, lw):
    col = C.get("fur", "c08850")
    wag = math.sin(t * 14) * (.6 if mood == "happy" else .2)
    c.save(); c.translate(0, -70); c.rotate(wag)
    line(c, [(0, 0), (0, -60)], INK, 22); line(c, [(0, 0), (0, -60)], col, 14)
    c.restore()
    ell_path(c, 0, -10, 52, 82); fill_ink(c, col, lw)
    ell_path(c, 14, -30, 18, 24); src(c, darker(col, .8)); c.fill()
    for sx in (-1, 1):
        ell_path(c, sx * 30, 74, 18, 12, sx * .5); fill_ink(c, C.get("ear_col", darker(col, .75)), lw)
    ell_path(c, 0, 80, 40, 38); fill_ink(c, col, lw)
    ell_path(c, 0, 116, 16, 13); fill_ink(c, darker(col, .9), lw)
    ell_path(c, 0, 124, 8, 6); src(c, INK); c.fill()


def _ghost_top(c, C, t, lw):
    col = C.get("ghost", "eef3ff")
    c.move_to(-70, 0)
    for k in range(9):
        a = math.pi + k * math.pi / 8
        c.line_to(80 * math.cos(a) + 6 * math.sin(t * 8 + k), 80 * math.sin(a) * 1.5 - 20)
    c.curve_to(70, 40, 40, 70, 0, 70); c.curve_to(-40, 70, -70, 40, -70, 0); c.close_path()
    fill_ink(c, col, lw)
    for sx in (-1, 1):
        ell_path(c, sx * 18, 50, 8, 10); src(c, INK); c.fill()


# ------------------------------------------------------------------ camera, layers, telemetry
def solve(R, shot, view, d, vp, bgname, bgp, sp, owner=None):
    """Plan camera: wide (and any size not tighter than full) shows the room; tighter sizes zoom on the subject's
    head (close-up: head 30 % of the width; medium: 20 %; full: 12 %). Every visible head stays in the safe box."""
    from . import framing
    stand = stage2.stand_line(bgname, bgp)
    cast = framing._stage(R, shot, view, min(.35, d * .5), d, 0.0, bgname, bgp)
    pts = {}
    for st in cast:
        pts[st["i"]] = (plan_pos(st, stand), st)
    sz = sp["size"]
    who, part, detail = framing._focus(view, [st["who"] for st in cast], shot.get("speaker"), sz)
    vx, vy, vw, vh = vp
    S = S0 = framing._safe_region(vp)
    heads = []
    for i, ((px, py), st) in pts.items():
        r = st["C"].get("head_rx", 72) * PLAN_K * 1.0
        heads.append((st["who"], (px - r, py - r, px + r, py + r)))
    foc = [b for w, b in heads if w in who] or [b for _, b in heads]
    frac = {"close-up": .40, "ecu": .55, "insert": .55, "medium": .30, "ots": .28, "pov": .28, "two-shot": .22,
            "full": .18}.get(sz)
    if frac is None or not foc:
        Mag = 1.0                       # the whole room: board wall at the top, the cast on the open floor
        anchor = (W / 2, H / 2 - 48)    # drop the plan a little so the board wall clears the top edge
        target = (vx + vw / 2, vy + vh / 2)
    else:
        b = foc[0]
        Mag = frac * vw / (b[2] - b[0])
        anchor = ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        target = ((S[0] + S[2]) / 2, S[1] + (S[3] - S[1]) * .45)
    move = framing._move_spec(shot)
    roll = math.radians(float(sp["roll"])) if sp.get("roll") is not None else 0.0
    zr, pdx, pdy = framing._move_reach(move)
    off = [0.0, 0.0]
    for _ in range(30):
        O = (target[0] + off[0] - Mag * anchor[0], target[1] + off[1] - Mag * anchor[1])
        plan = framing.M_(Mag, 0, 0, Mag, O[0], O[1])
        # the camera move (zoom / pan about the target) must keep the heads safe too
        S = framing.move_region(S0, (target[0] + off[0], target[1] + off[1]), zr, pdx, pdy)
        lo, hi = [-1e9, -1e9], [1e9, 1e9]
        for w, b in heads:
            if frac is not None and w not in who:
                continue
            sb = framing.box_through(plan, b)
            for ax in (0, 1):
                lo[ax] = max(lo[ax], S[ax] - sb[ax])
                hi[ax] = min(hi[ax], S[ax + 2] - sb[ax + 2])
        if lo[0] > hi[0] or lo[1] > hi[1]:
            Mag *= .94                  # the heads do not fit the safe box together: pull back
            continue
        sh = [0.0 if lo[a] <= 0 <= hi[a] else (lo[a] if lo[a] > 0 else hi[a]) for a in (0, 1)]
        if abs(sh[0]) < .01 and abs(sh[1]) < .01:
            break
        off[0] += sh[0]; off[1] += sh[1]
    O = (target[0] + off[0] - Mag * anchor[0], target[1] + off[1] - Mag * anchor[1])
    plan = framing.M_(Mag, 0, 0, Mag, O[0], O[1])
    tx, ty = target[0] + off[0], target[1] + off[1]
    cam = framing.Cam(size=sz, angle="top", view="top", vp=vp, plan=plan, O=(tx, ty), F=Mag, dolly=0.0, Rh=1.0,
                      lam_s=1.0, lam_w=1.0, shift_w=0.0, stand=stand, g_s=0.0, A=(0.0, 0.0), roll=roll, rc=(tx, ty),
                      Q=(tx, ty), move=move, punch=None, keystone=None, fg={}, cull=set(), cull_why={}, focus=list(who),
                      part=None,
                      detail=None, mask=None, owner=owner, ext=None, mag=Mag, bg=bgname, yh=None, S=S0,
                      floor_fill=None, horizon=None)
    # hide characters whose head the frame edge would cut (outside the frame entirely is fine)
    frame = (vx, vy, vx + vw, vy + vh)
    for i, ((px, py), st) in pts.items():
        if st["who"] in who or st["who"] == owner:
            if st["who"] == owner:
                cam.cull.add(i)
                cam.cull_why[i] = "pov-owner"
            continue
        r = st["C"].get("head_rx", 72) * PLAN_K * 1.0
        sb = framing.box_through(plan, (px - r, py - r, px + r, py + r))
        if not (framing._inside(sb, S) or framing._outside(sb, frame)):
            cam.cull.add(i)
            cam.cull_why[i] = "framed-out"
    return cam


def layers(R, si, t, d, m, shot, view, vp, j, cam, bgname, bgp, style):
    from . import framing
    dyn, _ = cam.dyn(t, d, m, si)
    M = framing.then(cam.plan, dyn)
    clip = (vp[0], vp[1], vp[2], vp[3]) if (vp[2] < W - .5 or vp[3] < H - .5) else None
    out = [("bg", bgname + ":plan", framing._wrap(lambda cc: draw_plan(cc, bgname, t, R), M, clip))]
    cast = framing._stage(R, shot, view, t, d, m, bgname, bgp, style)
    stand = cam.stand
    shown, absent = [], []
    for st in cast:
        if st["i"] in cam.cull:
            absent.append(framing._absent_rec(st, cam.cull_why.get(st["i"], "framed-out"), j))
            continue
        sh, hd = st["show"]
        if not active(sh, hd, t, d):
            absent.append(framing._absent_rec(st, "not-on-stage", j))
            continue
        st["pane"] = j
        st["_M"] = M
        st["plan"] = plan_pos(st, stand)
        st["heading"] = _heading(st, cast, stand)
        shown.append(st)
    shown.sort(key=lambda s: s["plan"][1])

    def draw_shadows(cc, sts=tuple(shown)):
        for st in sts:
            px, py = st["plan"]
            ell_path(cc, px + 10, py + 12, st["C"].get("sw", 60) * PLAN_K * 1.6, st["C"].get("sw", 60) * PLAN_K * 1.2)
            src(cc, "000000", .14); cc.fill()
    out.append(("shadow", "floor" if j == 0 else f"floor{j}", framing._wrap(draw_shadows, M, clip)))
    for st in shown:
        def draw(cc, st=st):
            px, py = st["plan"]
            pose, _ = stage2.posed(st)
            cc.save(); cc.translate(px, py); cc.rotate(st["heading"]); cc.scale(PLAN_K, PLAN_K)
            op = st["opacity"]
            if op < 1:
                cc.push_group()
            draw_top_char(cc, st["C"], pose.get("gesture", "none"), st["mood"], st["t"],
                          (pose.get("held") or {}) and list(pose["held"].values())[0], st["mouth"])
            if op < 1:
                cc.pop_group_to_source(); cc.paint_with_alpha(max(0.0, op))
            cc.restore()
        out.append(("char", f"{st['who']}#{st['i']}" + (f"@{j}" if j else ""), framing._wrap(draw, M, clip)))
    return out, shown, {"dyn": dyn, "subj": M, "absent": absent}


def char_record(st, cam, base, k, prec):
    from . import framing
    Mo = framing.then(st["_M"], base)
    px, py = st["plan"]
    C = st["C"]
    r = C.get("head_rx", 72) * PLAN_K * 1.0
    sw = (C.get("sw", 60) + 70) * PLAN_K
    face = tel_mod.matrix_box(Mo, (px - r, py - r, px + r, py + r))
    body = tel_mod.matrix_box(Mo, (px - sw * 1.4, py - sw * 1.4, px + sw * 1.4, py + sw * 1.4))
    vx, vy, vw, vh = cam.vp
    frame_px = (vx * k, vy * k, (vx + vw) * k, (vy + vh) * k)
    rec = {"id": st["who"], "i": st["i"], "face": tel_mod.box_r(face), "face_layout": tel_mod.box_r(face),
           "body": tel_mod.box_r(body), "hands": [], "feet": [], "mood": st["mood"], "gesture": st["gesture"],
           "look": [0.0, 0.0], "mouth": round(float(st["mouth"]), 3), "talk": bool(st["talking"]),
           "enter": bool(st.get("entering")), "opacity": round(float(st["opacity"]), 3),
           "facing": round(float(st["heading"]), 3), "height": C.get("height"), "view": "top", "floor": None,
           "ground": None, "pane": st.get("pane", 0)}
    if st["who"] in cam.focus:
        rec["focus"] = True
    if framing._outside(face, frame_px):
        rec["offscreen"] = True
    return rec
