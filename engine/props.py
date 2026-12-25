"""Props: reusable animated objects placed in a shot.

Every prop is a mapping {name: <prop>, ...params}. Numeric params accept anims (see engine/anim.py).
`layer: back` draws behind the cast, `front` (default for most) in front of it.
`start` / `end` (time specs) limit when the prop is visible.
`of: <character id>` attaches a prop to a cast member (glint, sweat-drops, question-marks ...).
"""
import math
import random

import cairo

from . import W, H
from .anim import val, tsec, active
from .draw import TAU, INK, rgb, rgba, ell, rrect, stroke, poly, hand, heart, parse_color, shade
from . import figures

DEFAULT_LAYER = {"doorway-light": "back", "souls-leaving": "back", "speaker": "back", "sun-rays": "back",
                 "speed-lines": "back", "chalkboard": "back", "door": "back", "eyes-in-dark": "back",
                 "shadow-figure": "back", "fog": "front"}


def V(p, k, t, d, default):
    return val(p.get(k, default), t, d, default)


def phone(c, t, d, p, ctx):
    w, h = V(p, "w", t, d, 130), V(p, "h", t, d, 220)
    x, y = V(p, "x", t, d, 565), V(p, "y", t, d, 1010)
    x0, y0 = x - w / 2, y - h / 2
    bx = 0
    buzz = p.get("buzz")
    # G11: in a format-2 (flat) shot a small phone (on a counter) keeps its proportions: inset, shake and buzz lines
    # scale with its height. Format 1 draws exactly as before (k = 1).
    k_ = min(1.0, h / 220) if (ctx or {}).get("flat") else 1.0
    if buzz is not None and t < tsec(buzz, d):
        bx = 8 * k_ * math.sin(t * 60)
    rrect(c, x0 + bx, y0, w, h, V(p, "r", t, d, 24 * k_), p.get("color", "121218"), V(p, "line", t, d, 8 * max(.5, k_)))
    if p.get("screen"):
        rrect(c, x0 + 16 * k_ + bx, y0 + 22 * k_, w - 32 * k_, h - 44 * k_, 10 * k_, p["screen"], 0)
    if buzz is not None and t < tsec(buzz, d) + .1:
        for k in range(3): stroke(c, [(x0 + w + (30 + k * 18) * k_, y0 + (40 - k * 20) * k_),
                                      (x0 + w + (30 + k * 18) * k_, y0 + (170 + k * 20) * k_)], "ffffff", 9 * max(.5, k_))
    st = p.get("streaks")
    if st is not None and t > tsec(st, d):
        for k in range(3): stroke(c, [(x0 + 20 + k * 40, y0 + 240), (x0 + 20 + k * 40, y0 + 370)], "ffffff", 12)


def phone_recorder(c, t, d, p, ctx):
    """Big phone screen recording a voice note; waveform follows the voice."""
    m = ctx["mouth"]
    c.save(); c.translate(V(p, "x", t, d, 360), V(p, "y", t, d, 870)); c.rotate(.03 * math.sin(t * 7))
    rrect(c, -200, -270, 400, 620, 46, "121218", 10); rrect(c, -176, -238, 352, 560, 22, p.get("screen", "e8f2ea"), 0)
    for k in (-1, 0, 1): ell(c, k * 62, -150 - (14 if k == 0 else 0), 34, 34, "7f8c99", 4)
    for k in range(17):
        h = 8 + abs(math.sin(t * 17 + k * 1.7)) * 120 * min(1, m * 2 + .1)
        stroke(c, [(-144 + k * 18, -h / 2), (-144 + k * 18, h / 2)], p.get("wave", "1f9d61"), 10)
    ell(c, 0, 190, 62 + 8 * math.sin(t * 8), 62 + 8 * math.sin(t * 8), p.get("button", "e53935"), 7)
    c.restore()
    who = p.get("of") or ctx.get("speaker")
    if p.get("hand", True) and who in ctx["figs"]:
        hand(c, V(p, "hand_x", t, d, 130), V(p, "hand_y", t, d, 1170), ctx["figs"][who]["skin"], "point", -.7)


def speaker(c, t, d, p, ctx):
    pulse = p.get("pulse", 0)
    if pulse == "voice":
        pp = V(p, "base", t, d, .3) + ctx["mouth"]
    else:
        pp = val(pulse, t, d, 0)
    x, y = V(p, "x", t, d, 600), V(p, "y", t, d, 480)
    rrect(c, x - 75, y - 130, 150, 260, 22, p.get("color", "332a3a"), 8)
    ell(c, x, y - 60, 34 + 8 * pp, 34 + 8 * pp, "8d86a0", 6); ell(c, x, y + 55, 52 + 14 * pp, 52 + 14 * pp, "8d86a0", 6)
    for k in range(3):
        if pp > .1:
            c.arc(x, y, 130 + k * 45 + pp * 20, -.6, .6); rgb(c, "ffffff"); c.set_line_width(12); c.stroke()


def cable(c, t, d, p, ctx):
    pts = [tuple(pt) for pt in p.get("points", [(510, 700), (690, 900), (610, 612)])]
    stroke(c, pts, p.get("color", "1b1020"), p.get("width", 12))


def doorway_light(c, t, d, p, ctx):
    rrect(c, V(p, "x", t, d, 130), V(p, "y", t, d, 170), V(p, "w", t, d, 460), V(p, "h", t, d, 1100), 14,
          p.get("color", "fff0b8"), V(p, "line", t, d, 14))


def door(c, t, d, p, ctx):
    x, y, w, h = V(p, "x", t, d, 160), V(p, "y", t, d, 200), V(p, "w", t, d, 400), V(p, "h", t, d, 900)
    op = max(0.0, min(1.0, V(p, "open", t, d, 0)))
    rrect(c, x - 20, y - 20, w + 40, h + 40, 10, p.get("frame", "5a3a22"), 8)
    rrect(c, x, y, w, h, 4, p.get("inside", "0b0a10"), 0)
    pw = w * (1 - .8 * op)
    rrect(c, x, y, pw, h, 6, p.get("color", "8a5a34"), 7)
    ell(c, x + pw - 30, y + h * .52, 12, 12, "e8b830", 4)


def glint(c, t, d, p, ctx):
    st = ctx["cast"].get(p.get("of"))
    if not st:
        return
    ax, ay = p.get("at", [-55, -135])
    s = st["s"]
    pp = max(0, math.sin(t * V(p, "freq", t, d, 6)))
    n = int(p.get("rays", 8))
    r = V(p, "radius", t, d, 30)
    cx, cy = st["x"] + ax * s, st["y"] + ay * s
    for a in range(n):
        an = a * TAU / n + t
        x, y = cx + math.cos(an) * r * pp, cy + math.sin(an) * r * pp
        stroke(c, [(cx, cy), (x, y)], p.get("color", "ffffff"), p.get("width", 6))


def souls_leaving(c, t, d, p, ctx):
    whos = p.get("who") or list(ctx["cast"].keys())
    if isinstance(whos, str):
        whos = [whos]
    xs = p.get("xs")
    alpha = V(p, "alpha", t, d, .4)
    for i, who in enumerate(whos):
        F = ctx["figs"].get(who)
        if not F:
            continue
        st = ctx["cast"].get(who, {"x": 360, "y": 800, "s": 1})
        x = xs[i] if xs and i < len(xs) else st["x"]
        y0 = p.get("y", st["y"] - 270)
        if "C" in st:                      # v2: the character's own full-body rig floats up, flat and see-through
            from . import rig, stage2
            C = st["C"]
            k = V(p, "scale", t, d, .55) * stage2.K0
            fy = y0 - t * V(p, "rise", t, d, 130)
            c.save(); c.push_group()
            rig.render(c, C, x, fy + rig.head_centre_height(C) * k, k, mood="dead", gesture="open-arms", t=t,
                       blink=0.0, bob=1.0)
            c.pop_group_to_source(); c.paint_with_alpha(alpha); c.restore()
            continue
        c.save(); c.push_group()
        figures.draw_figure(c, F, x, y0 - t * V(p, "rise", t, d, 130), V(p, "scale", t, d, .55), "dead", 0, t)
        c.pop_group_to_source(); c.paint_with_alpha(alpha); c.restore()


def sweat_drops(c, t, d, p, ctx):
    st = ctx["cast"].get(p.get("of")) or {"x": 360, "y": 560, "s": 1.3}
    c.save(); c.translate(st["x"], st["y"]); c.scale(st["s"], st["s"])
    for k, sx in enumerate((-125, 128, 105, -150)):
        yy = -105 + ((t * 130 + k * 55) % 150)
        c.move_to(sx, yy - 30); c.curve_to(sx + 24, yy + 2, sx + 14, yy + 18, sx, yy + 18)
        c.curve_to(sx - 14, yy + 18, sx - 24, yy + 2, sx, yy - 30)
        rgb(c, "9be0ff"); c.fill_preserve(); rgb(c, INK); c.set_line_width(4); c.stroke()
    c.restore()


def question_marks(c, t, d, p, ctx):
    st = ctx["cast"].get(p.get("of")) or {"x": 360, "y": 560, "s": 1.3}
    c.select_font_face("Arial Rounded MT Bold", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    for k in range(3):
        x = st["x"] + (-140 + k * 140) * st["s"]
        y = st["y"] - 260 * st["s"] - 20 * math.sin(t * 5 + k)
        c.set_font_size(90 * st["s"] * (1 + .1 * math.sin(t * 7 + k)))
        c.move_to(x, y); c.text_path("?")
        rgb(c, p.get("color", "ffcc33")); c.fill_preserve(); rgb(c, INK); c.set_line_width(5); c.stroke()


def speed_lines(c, t, d, p, ctx):
    rng = random.Random(int(t * 24) % 6)
    cx, cy = V(p, "x", t, d, 360), V(p, "y", t, d, 560)
    col = parse_color(p.get("color", "ffffff"))
    for k in range(int(p.get("count", 28))):
        a = rng.uniform(0, TAU)
        r0 = rng.uniform(380, 520)
        c.move_to(cx + math.cos(a) * r0, cy + math.sin(a) * r0)
        c.line_to(cx + math.cos(a) * 1500, cy + math.sin(a) * 1500)
        c.set_source_rgba(col[0], col[1], col[2], .5); c.set_line_width(rng.uniform(4, 12)); c.stroke()


def hearts(c, t, d, p, ctx):
    rng = random.Random(7)
    for k in range(int(p.get("count", 10))):
        x = rng.uniform(40, 680) + 20 * math.sin(t * 2 + k)
        y = 1300 - ((t * rng.uniform(150, 260) + rng.uniform(0, 1300)) % 1400)
        heart(c, x, y, rng.uniform(1.2, 2.4), p.get("color", "e53950"), 4)


def rain(c, t, d, p, ctx):
    rng = random.Random(13)
    col = parse_color(p.get("color", "aac8ff"))
    n = int(80 * V(p, "intensity", t, d, 1.0))
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    for k in range(n):
        x = rng.uniform(-100, 820); sp = rng.uniform(1300, 1900); y0 = rng.uniform(0, 1400)
        y = (y0 + t * sp) % 1400 - 60
        c.move_to(x, y); c.line_to(x - 10, y + 50)
        c.set_source_rgba(col[0], col[1], col[2], .55); c.set_line_width(3); c.stroke()


def lightning(c, t, d, p, ctx):
    times = p.get("at", [0.1])
    if not isinstance(times, list):
        times = [times]
    for at in times:
        t0 = tsec(at, d)
        k = t - t0
        if 0 <= k < .35:
            a = max(0.0, 1 - k / .35) * (1 if int(k * 20) % 2 == 0 else .5)
            rng = random.Random(int(t0 * 100))
            x = rng.uniform(150, 570); y = -20
            c.move_to(x, y)
            pts = []
            while y < 700:
                x += rng.uniform(-60, 60); y += rng.uniform(50, 110); pts.append((x, y))
            for pt in pts: c.line_to(*pt)
            c.set_source_rgba(1, 1, 1, a); c.set_line_width(9); c.stroke()
            c.set_source_rgba(.85, .9, 1, .65 * a); c.paint()


def candle(c, t, d, p, ctx):
    x, y, s = V(p, "x", t, d, 600), V(p, "y", t, d, 1060), V(p, "scale", t, d, 1.0)
    c.save(); c.translate(x, y); c.scale(s, s)
    fl = 1 + .12 * math.sin(t * 17) + .08 * math.sin(t * 31)
    if ctx.get("flat"):                    # v2 flat style: stepped glow discs
        for rr, al in ((260, .07), (175, .09), (100, .12)):
            c.set_source_rgba(1, .72, .32, al); c.arc(0, -120, rr * fl, 0, TAU); c.fill()
    else:
        g = cairo.RadialGradient(0, -120, 5, 0, -120, 260 * fl)
        g.add_color_stop_rgba(0, 1, .8, .4, .45); g.add_color_stop_rgba(1, 1, .6, .2, 0)
        c.set_source(g); c.arc(0, -120, 260 * fl, 0, TAU); c.fill()
    rrect(c, -30, -90, 60, 170, 10, p.get("color", "f2ead8"), 6)
    stroke(c, [(0, -90), (0, -108)], INK, 4)
    c.save(); c.translate(0, -125); c.scale(14 * fl, 30 * fl)
    c.move_to(0, -1); c.curve_to(.9, -.2, .7, .9, 0, 1); c.curve_to(-.7, .9, -.9, -.2, 0, -1); c.restore()
    rgb(c, "ffb627"); c.fill()
    ell(c, 0, -118, 5, 10, "fff3b0", 0)
    c.restore()


def fog_prop(c, t, d, p, ctx):
    from .backgrounds import fog
    fog(c, t, p.get("color", "c8d6e0"), V(p, "alpha", t, d, .25), V(p, "y", t, d, 950), V(p, "speed", t, d, 1.0))


def sparkles(c, t, d, p, ctx):
    rng = random.Random(17)
    col = p.get("color", "fff6b0")
    for k in range(int(p.get("count", 14))):
        x, y = rng.uniform(30, 690), rng.uniform(80, 1100)
        a = abs(math.sin(t * rng.uniform(2, 5) + k))
        r = 6 + 16 * a
        c.save(); c.translate(x, y)
        c.move_to(0, -r); c.line_to(r * .25, -r * .25); c.line_to(r, 0); c.line_to(r * .25, r * .25)
        c.line_to(0, r); c.line_to(-r * .25, r * .25); c.line_to(-r, 0); c.line_to(-r * .25, -r * .25); c.close_path()
        rgba(c, col, .4 + .6 * a); c.fill(); c.restore()


def sun_rays(c, t, d, p, ctx):
    x, y = V(p, "x", t, d, 360), V(p, "y", t, d, 400)
    col = parse_color(p.get("color", "fff2b0"))
    n = int(p.get("rays", 16))
    for k in range(n):
        a = k * TAU / n + t * V(p, "spin", t, d, .2)
        c.move_to(x, y); c.arc(x, y, 1500, a, a + TAU / (n * 2.2)); c.close_path()
        c.set_source_rgba(col[0], col[1], col[2], V(p, "alpha", t, d, .16)); c.fill()


def chalkboard(c, t, d, p, ctx):
    x, y, w, h = V(p, "x", t, d, 60), V(p, "y", t, d, 150), V(p, "w", t, d, 600), V(p, "h", t, d, 340)
    rrect(c, x, y, w, h, 14, p.get("frame", "8a5a34"), 6)
    rrect(c, x + 20, y + 20, w - 40, h - 40, 6, p.get("color", "24584a"), 0)
    for k in range(int((h - 80) / 52) + 1):
        stroke(c, [(x + 60, y + 65 + k * 52), (x + 60 + 180 + (k * 97) % 250, y + 65 + k * 52)], "9fc4b4", 6)


def eyes_in_dark(c, t, d, p, ctx):
    rng = random.Random(23)
    col = p.get("color", "ff3b30")
    for k in range(int(p.get("count", 3))):
        x, y = rng.uniform(80, 640), rng.uniform(250, 800)
        blink = 1 if (t + k * .7) % 3.1 > .12 else .1
        for side in (-1, 1):
            c.save(); c.translate(x + side * 22, y); c.scale(14, 7 * blink); c.arc(0, 0, 1, 0, TAU); c.restore()
            rgba(c, col, .9); c.fill()


def shadow_figure(c, t, d, p, ctx):
    x, y, s = V(p, "x", t, d, 560), V(p, "y", t, d, 520), V(p, "scale", t, d, 1.0)
    a = V(p, "alpha", t, d, .85)
    c.save(); c.translate(x, y); c.scale(s, s)
    c.save(); c.scale(110, 130); c.arc(0, 0, 1, 0, TAU); c.restore()
    c.move_to(-230, 700); c.curve_to(-220, 260, -140, 150, 0, 140); c.curve_to(140, 150, 220, 260, 230, 700); c.close_path()
    col = parse_color(p.get("color", "050308"))
    c.set_source_rgba(col[0], col[1], col[2], a); c.fill()
    for side in (-1, 1):
        ell(c, side * 40, -10, 14, 6, None, 0)
        c.save(); c.translate(side * 40, -10); c.scale(16, 6); c.arc(0, 0, 1, 0, TAU); c.restore()
        rgba(c, p.get("eyes", "ff3030"), a * (.6 + .4 * math.sin(t * 3))); c.fill()
    c.restore()


def confetti(c, t, d, p, ctx):
    rng = random.Random(29)
    cols = p.get("colors", ["ff5252", "ffd740", "40c4ff", "69f0ae", "e040fb"])
    for k in range(int(p.get("count", 40))):
        x = rng.uniform(0, 720) + 30 * math.sin(t * 3 + k)
        y = (rng.uniform(-1300, 0) + t * rng.uniform(300, 500)) % 1400 - 60
        c.save(); c.translate(x, y); c.rotate(t * rng.uniform(2, 6) + k)
        c.rectangle(-9, -5, 18, 10); rgb(c, cols[k % len(cols)]); c.fill(); c.restore()


def trophy(c, t, d, p, ctx):
    x, y, s = V(p, "x", t, d, 560), V(p, "y", t, d, 900), V(p, "scale", t, d, 1.0)
    col = p.get("color", "f5c542")
    c.save(); c.translate(x, y); c.scale(s, s)
    for side in (-1, 1):
        c.arc(side * 70, -60, 34, 0, TAU); rgb(c, INK); c.set_line_width(20); c.stroke()
        c.arc(side * 70, -60, 34, 0, TAU); rgb(c, col); c.set_line_width(10); c.stroke()
    c.move_to(-80, -120); c.line_to(80, -120); c.curve_to(80, 0, 30, 20, 0, 20); c.curve_to(-30, 20, -80, 0, -80, -120)
    c.close_path(); rgb(c, col); c.fill_preserve(); rgb(c, INK); c.set_line_width(6); c.stroke()
    rrect(c, -16, 20, 32, 50, 4, col, 5); rrect(c, -55, 70, 110, 34, 6, shade(col, .7), 6)
    c.restore()


FUNCS = {"phone": phone, "phone-recorder": phone_recorder, "voice-note": phone_recorder, "speaker": speaker,
         "cable": cable, "doorway-light": doorway_light, "door": door, "glint": glint,
         "souls-leaving": souls_leaving, "sweat-drops": sweat_drops, "question-marks": question_marks,
         "speed-lines": speed_lines, "hearts": hearts, "rain": rain, "lightning": lightning, "candle": candle,
         "fog": fog_prop, "sparkles": sparkles, "sun-rays": sun_rays, "chalkboard": chalkboard,
         "eyes-in-dark": eyes_in_dark, "shadow-figure": shadow_figure, "confetti": confetti, "trophy": trophy}
NAMES = list(FUNCS.keys())


def prop_layer(p):
    return p.get("layer") or DEFAULT_LAYER.get(p.get("name"), "front")


def draw_prop(c, p, t, d, ctx):
    fn = FUNCS.get(p.get("name"))
    if fn:
        fn(c, t, d, p, ctx)
    elif (ctx or {}).get("flat"):
        # G9: a pack prop (props/<id>.yaml) in a format-2 shot; Stage 0a: else an item of the registry
        # (engine/library/items) standing on (x, y); an unknown name draws nothing (schema warned)
        from . import locations
        if not locations.draw_prop(c, p, t, d, ctx):
            from . import items as items_mod
            iid, _how = items_mod.resolve(p.get("name"))
            if iid is not None:
                prm = {k: v for k, v in p.items() if k not in ("name", "x", "y", "scale", "flip", "start", "end",
                                                                "layer", "surface", "at", "of")}
                items_mod.draw_placed(c, iid, float(p.get("x", 360)), float(p.get("y", 900)),
                                      float(p.get("scale", 1.0) or 1.0), None, prm, t, None, bool(p.get("flip")))


def draw_props(c, props, layer, t, d, ctx):
    for p in props or []:
        name = p.get("name")
        if (p.get("layer") or DEFAULT_LAYER.get(name, "front")) != layer:
            continue
        if not active(p.get("start"), p.get("end"), t, d):
            continue
        fn = FUNCS.get(name)
        if fn:
            fn(c, t, d, p, ctx)
