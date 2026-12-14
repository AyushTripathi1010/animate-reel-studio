"""Character drawing.

`draw_figure(c, F, ...)` draws one character from a *figure* dict built by
characters.build_figure(). The human path is the legacy part1.py `char()` code,
generalised: the four Part 1 characters reproduce the old drawing exactly.
Coordinates are in "character units": head centre = (0, 0), body to y = 640.
"""
import math
import cairo

from .draw import TAU, INK, rgb, rgba, ell, rrect, stroke, poly, fill_path, hand, heart, shade, mix, parse_color

# ---------------------------------------------------------------- moods
MOODS = ["idle", "grin", "smug", "angry", "scared", "shock", "dead", "sad", "cry", "love",
         "determined", "thinking", "evil", "laugh", "shy", "secretive"]
WIDE = {"scared": 1.3, "dead": 1.4, "shock": 1.35, "smug": .8, "angry": .85,
        "sad": .95, "cry": .9, "determined": .78, "evil": .72, "shy": .92, "secretive": .9}
BROWS = {"angry": (30, -16), "scared": (-30, 8), "dead": (-28, 8), "shock": (-14, -14), "grin": (-8, -8),
         "sad": (-28, 10), "cry": (-32, 12), "love": (-10, -10), "determined": (24, -4), "evil": (36, -26),
         "laugh": (-12, -12), "shy": (-18, 4), "secretive": (-6, 0)}
MIN_OPEN = {"scared": .18, "dead": .55, "shock": .75, "laugh": .7, "cry": .3}
MOUTH_W = {"grin": 80, "smug": 72, "angry": 68, "shock": 42, "dead": 50, "laugh": 78, "evil": 82, "cry": 60,
           "love": 70, "determined": 56, "secretive": 34}
JITTER = ("scared", "dead")

# ---------------------------------------------------------------- gestures
GESTURES = ["none", "point", "point-up", "hands-up", "wave", "facepalm", "fist", "shrug", "thumbs-up",
            "phone", "texting", "namaste", "pray", "clap", "snatch", "chin", "akimbo", "salute"]


def gesture_hands(name, t):
    """-> (hands, held). hands: [(x, y, kind, angle)] in character units; held: list of item dicts."""
    s = math.sin
    if name in (None, "none", ""):
        return [], []
    if name == "point":
        return [(245, 130 + 14 * s(t * 14), "point", 1.45)], []
    if name == "point-up":
        return [(150 + 50 * min(1, t), 70, "point", .9)], []
    if name == "hands-up":
        return [(-175, 250, "open", -.4), (175, 250, "open", .4)], []
    if name == "snatch":
        return [(-120, 300, "open", .9), (130, 280, "open", -.9)], []
    if name == "phone":
        w = s(t * 9)
        k = 1 / 1.35   # proportions of part1 shot 2
        return [(235, 40 + 20 * w, "open", w * .25)], [
            {"item": "phone", "x": 300 * k, "y": -60 * k + 20 * k * w, "w": 70 * k, "h": 130 * k, "r": 14 * k,
             "line": 6 * k}]
    if name == "texting":
        return [(110, 330, "open", -.2)], [{"item": "phone", "x": 50, "y": 200, "w": 100, "h": 170, "r": 16,
                                            "line": 6, "screen": "9fd8ff"}]
    if name == "wave":
        return [(235, -30, "open", .35 * s(t * 8))], []
    if name == "facepalm":
        return [(-30, -5, "open", .25)], []
    if name == "fist":
        return [(205, 150 + 18 * abs(s(t * 7)), "fist", 0)], []
    if name == "shrug":
        return [(-255, 215, "open", -1.25), (255, 215, "open", 1.25)], []
    if name == "thumbs-up":
        return [(215, 200, "thumb", 0)], []
    if name in ("namaste", "pray"):
        return [(-16, 230, "palm", .12), (16, 230, "palm", -.12)], []
    if name == "clap":
        x = 22 + 40 * abs(s(t * 9))
        return [(-x, 240, "palm", .15), (x, 240, "palm", -.15)], []
    if name == "chin":
        return [(70, 160, "fist", -.4)], []
    if name == "akimbo":
        return [(-235, 470, "fist", 0), (235, 470, "fist", 0)], []
    if name == "salute":
        return [(120, -120, "open", -1.0)], []
    return [], []


def mirror_hands(hands, held):
    return ([(-x, y, k, -a) for (x, y, k, a) in hands],
            [dict(h, x=-h["x"] - h["w"]) for h in held])


# ---------------------------------------------------------------- hair
HAIR_STYLES = ["short", "spiky", "messy", "bald", "bald-sides", "long", "bun", "ponytail", "braid", "curly",
               "turban", "hijab", "side-part", "buzz", "none"]
BACK_HAIR = ("long", "bun", "ponytail", "braid", "curly", "hijab")


def _cap(c, hw, hh, part=0.0, low=.05):
    """Generic hair cap with a fringe; part = x offset of the parting (fraction of hw)."""
    px = part * hw
    c.move_to(-hw * 1.04, -hh * low)
    c.curve_to(-hw * 1.12, -hh * 1.0, -hw * .42, -hh * 1.2, 0, -hh * 1.09)
    c.curve_to(hw * .42, -hh * 1.2, hw * 1.12, -hh * 1.0, hw * 1.04, -hh * low)
    c.curve_to(hw * .9, -hh * .42, hw * .45, -hh * .58, px, -hh * .7)
    c.curve_to(-hw * .45, -hh * .56, -hw * .9, -hh * .42, -hw * 1.04, -hh * low)
    c.close_path()


def back_hair(c, F, t):
    st, col, hw, hh = F["hair"], F["hair_color"], F["hw"], F["hh"]
    dark = shade(col, .82)
    if st == "long":
        c.move_to(-hw * 1.08, -hh * .2)
        c.curve_to(-hw * 1.25, hh * .6, -hw * 1.32, hh * 1.3, -hw * 1.05, hh * 1.75)
        c.line_to(hw * 1.05, hh * 1.75)
        c.curve_to(hw * 1.32, hh * 1.3, hw * 1.25, hh * .6, hw * 1.08, -hh * .2)
        c.curve_to(hw * 1.0, -hh * 1.3, -hw * 1.0, -hh * 1.3, -hw * 1.08, -hh * .2)
        c.close_path(); fill_path(c, dark, 6)
    elif st == "bun":
        ell(c, 0, -hh * 1.08, hw * .42, hh * .32, dark, 6)
    elif st == "ponytail":
        ell(c, hw * 1.02, hh * .35, hw * .28, hh * .8, dark, 6, -.25)
        ell(c, hw * .82, -hh * .45, 16, 16, F.get("accent", "e0485a"), 4)
    elif st == "braid":
        for k in range(6):
            ell(c, hw * (.85 + .03 * k), -hh * .1 + k * hh * .3, hw * .2, hh * .2, dark, 5, .3 * (-1) ** k)
        ell(c, hw * 1.03, hh * 1.75, 14, 12, F.get("accent", "e0485a"), 4)
    elif st == "curly":
        rng = F["rng"]
        for k in range(14):
            a = math.pi * (0.9 + 1.2 * k / 13)
            ell(c, math.cos(a) * hw * 1.05, math.sin(a) * hh * 1.0 + hh * .05, hw * .3, hh * .26, dark, 5)
    elif st == "hijab":
        c.move_to(-hw * 1.18, -hh * .1)
        c.curve_to(-hw * 1.3, hh * .9, -hw * 1.6, hh * 1.4, -hw * 1.55, hh * 1.8)
        c.line_to(hw * 1.55, hh * 1.8)
        c.curve_to(hw * 1.6, hh * 1.4, hw * 1.3, hh * .9, hw * 1.18, -hh * .1)
        c.curve_to(hw * 1.1, -hh * 1.35, -hw * 1.1, -hh * 1.35, -hw * 1.18, -hh * .1)
        c.close_path(); fill_path(c, dark, 6)


def front_hair(c, F, t):
    st, col, hw, hh = F["hair"], F["hair_color"], F["hw"], F["hh"]
    if st == "short":   # legacy bunty
        c.save(); c.scale(hw / 150, hh / 175)
        c.move_to(-152, -40); c.curve_to(-175, -200, -60, -225, 0, -200); c.curve_to(40, -250, 120, -215, 95, -195)
        c.curve_to(165, -190, 170, -100, 150, -45); c.curve_to(110, -140, 20, -105, -30, -135); c.curve_to(-70, -100, -120, -120, -152, -40)
        c.restore(); rgb(c, col); c.fill()
    elif st == "spiky":   # legacy pappu
        c.save(); c.scale(hw / 160, hh / 170)
        c.move_to(-160, -30); c.curve_to(-200, -240, 10, -300, 150, -235); c.curve_to(95, -225, 90, -215, 175, -150)
        c.curve_to(185, -100, 165, -50, 155, -30); c.curve_to(130, -150, -90, -100, -160, -30)
        c.restore(); rgb(c, col); c.fill()
    elif st == "bald-sides":   # legacy sir / principal
        for side in (-1, 1):
            for k in range(3): ell(c, side * (hw - 12), -55 + k * 30, 27, 25, col, 0)
        ell(c, -55, -135, 50, 20, "fff4e2", 0, -.45)
    elif st == "bald":
        ell(c, -hw * .36, -hh * .75, hw * .33, hh * .11, "fff4e2", 0, -.45)
    elif st == "messy":
        n = 11
        c.move_to(-hw * 1.02, -hh * .15)
        for k in range(n + 1):
            a = math.pi * (1.0 + k / n)
            r = 1.2 if k % 2 else 1.02
            r += .05 * math.sin(k * 2.1 + F["seed"] % 7)
            c.line_to(math.cos(a) * hw * r, math.sin(a) * hh * r - hh * .08)
        c.line_to(hw * 1.02, -hh * .15)
        c.curve_to(hw * .7, -hh * .7, hw * .35, -hh * .45, hw * .15, -hh * .68)
        c.curve_to(-hw * .1, -hh * .45, -hw * .4, -hh * .62, -hw * .55, -hh * .5)
        c.curve_to(-hw * .8, -hh * .6, -hw * .95, -hh * .35, -hw * 1.02, -hh * .15)
        c.close_path(); rgb(c, col); c.fill()
    elif st in ("long", "ponytail", "braid", "bun"):
        _cap(c, hw, hh, part=0.0 if st == "long" else -.25); rgb(c, col); c.fill()
    elif st == "side-part":
        _cap(c, hw, hh, part=-.45, low=.25); rgb(c, col); c.fill()
    elif st == "buzz":
        _cap(c, hw, hh, part=0, low=.3); rgba(c, col, .55); c.fill()
    elif st == "curly":
        _cap(c, hw, hh, part=0, low=.2); rgb(c, col); c.fill()
        for k in range(9):
            a = math.pi * (1.08 + .84 * k / 8)
            ell(c, math.cos(a) * hw * .95, math.sin(a) * hh * .78 - hh * .05, hw * .17, hh * .15, col, 0)
    elif st == "turban":
        c.move_to(-hw * 1.1, -hh * .3)
        c.curve_to(-hw * 1.25, -hh * 1.35, hw * 1.25, -hh * 1.35, hw * 1.1, -hh * .3)
        c.curve_to(hw * .6, -hh * .55, -hw * .6, -hh * .55, -hw * 1.1, -hh * .3)
        c.close_path(); fill_path(c, col, 6)
        for k in range(3):
            stroke(c, [(-hw * .95, -hh * (.55 + k * .18)), (0, -hh * (.95 + k * .12)), (hw * .95, -hh * (.55 + k * .18))],
                   shade(col, .78), 6)
        poly(c, [(0, -hh * .5), (-hw * .22, -hh * 1.05), (hw * .22, -hh * 1.05)], shade(col, .9), 5)
    elif st == "hijab":
        c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        c.move_to(-hw * 1.14, hh * .3)
        c.curve_to(-hw * 1.2, -hh * 1.3, hw * 1.2, -hh * 1.3, hw * 1.14, hh * .3)
        c.curve_to(hw * 1.1, hh * 1.0, hw * .5, hh * 1.25, 0, hh * 1.25)
        c.curve_to(-hw * .5, hh * 1.25, -hw * 1.1, hh * 1.0, -hw * 1.14, hh * .3)
        c.close_path()
        c.new_sub_path(); c.save(); c.translate(0, hh * .08); c.scale(hw * .86, hh * .9); c.arc(0, 0, 1, 0, TAU); c.restore()
        rgb(c, col); c.fill_preserve(); rgb(c, INK); c.set_line_width(6); c.stroke()
        c.set_fill_rule(cairo.FILL_RULE_WINDING)


# ---------------------------------------------------------------- head shapes
FACE_SHAPES = ["oval", "round", "square", "long", "heart"]


def head_path(c, shape, hw, hh):
    if shape == "square":
        r = hw * .55
        x, y, w, h = -hw, -hh, 2 * hw, 2 * hh
        c.new_sub_path()
        for cx, cy, a in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
            c.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
        c.close_path()
    elif shape == "heart":
        c.move_to(0, hh)
        c.curve_to(-hw * .55, hh * .96, -hw * 1.0, hh * .4, -hw * 1.0, -hh * .15)
        c.curve_to(-hw * 1.0, -hh * .8, -hw * .55, -hh, 0, -hh)
        c.curve_to(hw * .55, -hh, hw * 1.0, -hh * .8, hw * 1.0, -hh * .15)
        c.curve_to(hw * 1.0, hh * .4, hw * .55, hh * .96, 0, hh)
        c.close_path()
    elif shape == "egg":   # wide top (aliens)
        c.move_to(0, hh)
        c.curve_to(-hw * .5, hh, -hw * .8, hh * .4, -hw * 1.0, -hh * .2)
        c.curve_to(-hw * 1.15, -hh * 1.05, hw * 1.15, -hh * 1.05, hw * 1.0, -hh * .2)
        c.curve_to(hw * .8, hh * .4, hw * .5, hh, 0, hh)
        c.close_path()
    elif shape == "box":
        r = 46
        x, y, w, h = -hw, -hh, 2 * hw, 2 * hh
        c.new_sub_path()
        for cx, cy, a in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
            c.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
        c.close_path()
    else:
        c.save(); c.scale(hw, hh); c.arc(0, 0, 1, 0, TAU); c.restore()


def _hexrgb(col):
    return parse_color(col)[:3]


def head_fill(c, F):
    hw, hh = F["hw"], F["hh"]
    g = cairo.RadialGradient(-hw * .35, -hh * .4, 10, 0, 0, hh * 1.25)
    for off, col in ((0, F["light"]), (.35, F["skin"]), (1, F["shade"])):
        g.add_color_stop_rgb(off, *_hexrgb(col))
    head_path(c, F["face_shape"], hw, hh)
    c.set_source(g); c.fill_preserve(); rgb(c, INK); c.set_line_width(7); c.stroke()


# ---------------------------------------------------------------- face (eyes, brows, nose, mouth)
def face(c, F, mood, mouth, t, look):
    acc = F["acc"]
    wide = WIDE.get(mood, 1.0)
    blink = .1 if (t * 1.0 + F["blink"]) % 2.7 < .1 else 1
    etf = F.get("eye_tf")
    if etf:
        c.save(); c.translate(etf[0], etf[1]); c.scale(etf[2], etf[2])
    for side in (-1, 1):
        ex = side * 62
        if F.get("eye_rings"):
            ell(c, ex, -28, 64, 60, None, 0)
            c.save(); c.translate(ex, -28); c.scale(64, 60); c.arc(0, 0, 1, 0, TAU); c.restore()
            rgba(c, "2a1830", .45); c.fill()
        if mood == "laugh" and blink == 1:
            stroke(c, [(ex - 32, -18), (ex, -50), (ex + 32, -18)], INK, 10)
        else:
            ry = 44 * wide * blink * F.get("eye_scale", 1.0)
            if mood == "smug": ry *= .7
            if mood == "secretive": ry *= .58                       # half-lidded
            ell(c, ex, -28, 45 * min(wide, 1.15) * F.get("eye_scale", 1.0), ry, F.get("eye_white", "ffffff"), 5)
            if blink == 1:
                pr = 6 if mood in ("dead", "shock") else (10 if mood == "scared" else 18)
                if mood == "evil": pr = 11
                pr *= F.get("pupil_scale", 1.0)
                dx, dy = look
                if mood == "scared": dx += .25 * math.sin(t * 23)
                if mood == "secretive": dx, dy = max(-1.0, min(1.0, dx * .5 + .6)), dy * .3   # side glance
                if mood == "love":
                    heart(c, ex + dx * 20, -26 + dy * 16, 1.25 + .15 * math.sin(t * 10), "e53950", 3)
                else:
                    ell(c, ex + dx * 20, -28 + dy * 16, pr, pr, F.get("pupil", "15080c"), 0)
                    ell(c, ex + dx * 20 - 5, -34 + dy * 16, pr * .3, pr * .3, "ffffff", 0)
                if mood == "evil":
                    stroke(c, [(ex - side * 44, -52), (ex + side * 46, -36)], INK, 8)
            if F.get("lashes") and blink == 1:
                for k in range(3):
                    a = -.5 - k * .32
                    bx, by = ex + side * 45 * math.cos(a) * .95, -28 + 44 * wide * math.sin(a) * .95
                    stroke(c, [(bx, by), (bx + side * 14 * math.cos(a), by + 14 * math.sin(a))], INK, 5)
        # brows
        if F.get("brow_w", 19) > 0:
            by = -100 - (wide - 1) * 60
            inner, outer = BROWS.get(mood, (0, 0))
            if mood == "smug": inner, outer = (-30, -26) if side == 1 else (10, 0)
            if mood == "thinking": inner, outer = (-26, -30) if side == 1 else (8, 2)
            if mood == "secretive": inner, outer = (-22, -16) if side == 1 else (6, 6)
            stroke(c, [(ex - side * 38, by + inner), (ex, by + (inner + outer) / 2 - 10), (ex + side * 42, by + outer)],
                   F["brow_color"], F.get("brow_w", 19))
        if "round-glasses" in acc:
            c.arc(ex, -28, 60, 0, TAU); rgb(c, acc["round-glasses"]); c.set_line_width(9); c.stroke()
        if "glasses" in acc:
            c.new_sub_path()
            x, y, w, h, r = ex - 58, -74, 116, 92, 26
            for cx, cy, a in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
                c.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
            c.close_path(); rgb(c, acc["glasses"]); c.set_line_width(9); c.stroke()
        if "sunglasses" in acc:
            rrect(c, ex - 60, -70, 120, 80, 30, acc["sunglasses"], 7)
            ell(c, ex - 25, -50, 18, 8, "ffffff", 0, -.3)
    if "round-glasses" in acc: stroke(c, [(-12, -38), (12, -38)], acc["round-glasses"], 9)
    if "glasses" in acc: stroke(c, [(-8, -36), (8, -36)], acc["glasses"], 9)
    if "sunglasses" in acc: stroke(c, [(-4, -40), (4, -40)], acc["sunglasses"], 9)
    if etf:
        c.restore()
    # nose
    nose = F.get("nose", "human")
    if nose == "human":
        ell(c, 0, 25, 26, 30, F["shade"], 0); ell(c, -7, 17, 9, 11, F["skin"], 0)
    elif nose == "dots":
        ell(c, -10, 25, 5, 6, INK, 0); ell(c, 10, 25, 5, 6, INK, 0)
    if "nose-ring" in acc:
        c.arc(20, 38, 9, -1.0, 4.0); rgb(c, acc["nose-ring"]); c.set_line_width(4); c.stroke()
    if "beard" in acc:
        hw, hh = F["hw"], F["hh"]
        c.move_to(-hw * .97, hh * .05)
        c.curve_to(-hw * .92, hh * .85, -hw * .42, hh * 1.16, 0, hh * 1.16)
        c.curve_to(hw * .42, hh * 1.16, hw * .92, hh * .85, hw * .97, hh * .05)
        c.curve_to(hw * .8, hh * .55, hw * .45, hh * .82, 0, hh * .8)
        c.curve_to(-hw * .45, hh * .82, -hw * .8, hh * .55, -hw * .97, hh * .05)
        c.close_path(); rgb(c, acc["beard"]); c.fill()
    # mouth
    if F.get("mouth") == "beak":
        beak(c, F, max(mouth, MIN_OPEN.get(mood, 0)))
    else:
        mtf = F.get("mouth_tf")
        if mtf:
            c.save(); c.translate(0, 88 + mtf[0]); c.scale(mtf[1], mtf[1]); c.translate(0, -88)
        draw_mouth(c, F, mood, mouth, t)
        if mtf:
            c.restore()
    if "moustache" in acc:
        tw = 9 * math.sin(t * 30) if mood == "angry" else 0
        for side in (-1, 1):
            ell(c, side * 42, 62 + side * tw * .4, 52, 19, acc["moustache"], 4, side * .18 - tw * .01)
    if mood in ("scared", "dead"):
        for k, sx in enumerate((-125, 128, 105)):
            yy = -105 + ((t * 130 + k * 55) % 150)
            c.move_to(sx, yy - 30); c.curve_to(sx + 24, yy + 2, sx + 14, yy + 18, sx, yy + 18)
            c.curve_to(sx - 14, yy + 18, sx - 24, yy + 2, sx, yy - 30)
            rgb(c, "9be0ff"); c.fill_preserve(); rgb(c, INK); c.set_line_width(4); c.stroke()
    if mood == "cry":
        for side in (-1, 1):
            stroke(c, [(side * 62, 14), (side * 70, 80), (side * 66, 150)], "9be0ff", 16)
            for k in range(2):
                yy = 20 + ((t * 160 + k * 70 + (side + 1) * 20) % 150)
                ell(c, side * (66 + 6 * k), yy, 10, 15, "9be0ff", 3)
    if mood in ("love", "shy"):
        for side in (-1, 1):
            c.save(); c.translate(side * 100, 45); c.scale(34, 18); c.arc(0, 0, 1, 0, TAU); c.restore()
            rgba(c, "ff5a7a", .45); c.fill()
    if "bindi" in acc:
        ell(c, 0, -88, 10, 10, acc["bindi"], 3)
    if "tilak" in acc:
        stroke(c, [(0, -125), (0, -82)], acc["tilak"], 10)


def draw_mouth(c, F, mood, mouth, t):
    lip = F.get("lip", "47101c")
    my = 88
    o = max(mouth, MIN_OPEN.get(mood, 0))
    if mood == "secretive" and o > .08:            # whispering: small rounded opening at the side, no teeth
        ell(c, 14, my + 6, 20 + 10 * o, 9 + 34 * o, "47101c", 6)
        return
    if o > .08:
        mw = MOUTH_W.get(mood, 58) + 8 * o
        mh = 12 + 58 * o
        ell(c, 0, my + 6, mw, mh, "47101c", 6)
        ell(c, 0, my + 6 + mh * .55, mw * .5, mh * .32, "e86b78", 0)
        if mh > 20: rrect(c, -mw * .6, my + 8 - mh * .88, mw * 1.2, min(18, mh * .35), 6, "ffffff", 0)
        if F.get("fangs"):
            for side in (-1, 1):
                poly(c, [(side * mw * .45 - 9, my + 6 - mh * .8), (side * mw * .45 + 9, my + 6 - mh * .8),
                         (side * mw * .45, my + 6 - mh * .8 + 26)], "ffffff", 3)
        return
    if mood in ("grin", "smug", "love"):
        c.move_to(-75, my - 12); c.curve_to(-35, my + 55, 45, my + 50, 80, my - 25 if mood == "smug" else my - 12)
        c.close_path(); rgb(c, "ffffff"); c.fill_preserve(); rgb(c, INK); c.set_line_width(7); c.stroke()
    elif mood == "evil":
        c.move_to(-85, my - 30); c.curve_to(-40, my + 50, 40, my + 50, 85, my - 30)
        c.curve_to(40, my + 5, -40, my + 5, -85, my - 30)
        c.close_path(); rgb(c, "ffffff"); c.fill_preserve(); rgb(c, INK); c.set_line_width(7); c.stroke()
        for k in (-2, -1, 0, 1, 2):
            stroke(c, [(k * 22, my + 4), (k * 22, my + 22)], INK, 4)
    elif mood == "scared":
        stroke(c, [(-50, my), (-25, my - 12), (0, my + 4), (25, my - 12), (50, my)], lip, 9)
    elif mood == "angry":
        stroke(c, [(-55, my + 18), (0, my - 14), (55, my + 18)], lip, 11)
    elif mood in ("sad", "cry"):
        stroke(c, [(-45, my + 14), (0, my - 4), (45, my + 14)], lip, 9)
    elif mood == "shy":
        stroke(c, [(-30, my), (0, my + 12), (30, my)], lip, 8)
    elif mood == "secretive":                       # small pursed mouth, pulled to one side (whispering)
        ell(c, 16, my + 6, 15, 11, lip, 0)
        stroke(c, [(-14, my + 4), (2, my + 6)], lip, 7)
    elif mood == "determined":
        stroke(c, [(-48, my + 8), (0, my + 2), (48, my + 8)], lip, 11)
    elif mood == "thinking":
        stroke(c, [(-22, my + 8), (14, my + 2), (44, my - 6)], lip, 9)
    else:
        stroke(c, [(-45, my), (0, my + 14), (45, my)], lip, 9)
    if F.get("fangs"):
        for side in (-1, 1):
            poly(c, [(side * 30 - 8, my + 2), (side * 30 + 8, my + 2), (side * 30, my + 26)], "ffffff", 3)


def beak(c, F, o):
    col = F.get("accent", "f2a23a")
    # lower beak opens with the voice
    c.save(); c.translate(0, 40); c.rotate(0)
    c.move_to(-34, 10); c.curve_to(-20, 40 + 40 * o, 20, 40 + 40 * o, 34, 10); c.close_path()
    fill_path(c, shade(col, .8), 5)
    c.restore()
    c.move_to(-42, 22); c.curve_to(-40, -20, 40, -20, 42, 22)
    c.curve_to(30, 62, 6, 80, 0, 88); c.curve_to(-6, 80, -30, 62, -42, 22); c.close_path()
    fill_path(c, col, 6)
    ell(c, -16, 10, 5, 4, INK, 0); ell(c, 16, 10, 5, 4, INK, 0)


# ---------------------------------------------------------------- bodies
CLOTHES = ["tshirt", "shirt-tie", "shirt", "kurta", "saree", "hoodie", "blazer", "uniform", "dress", "sheet",
           "suit"]


def body_path(c, breathe):
    c.move_to(-250, 640); c.curve_to(-240, 250, -150, 190 + breathe, 0, 185 + breathe)
    c.curve_to(150, 190 + breathe, 240, 250, 250, 640); c.close_path()


def body_clothes(c, F, breathe, t):
    st, col = F["clothes"], F["clothes_color"]
    accent = F["clothes_accent"]
    acc = F["acc"]
    bw, bh = F["build"]
    tf = bw != 1 or bh != 1
    if tf:
        c.save(); c.translate(0, 185); c.scale(bw, bh); c.translate(0, -185)
    if st == "hoodie":
        ell(c, 0, 200, 125, 60, shade(col, .8), 7)
    body_path(c, breathe)
    if st == "sheet":
        rgba(c, col, .92); c.fill_preserve()
    else:
        rgb(c, col); c.fill_preserve()
    rgb(c, INK); c.set_line_width(7); c.stroke()
    c.move_to(95, 215); c.curve_to(190, 250, 225, 350, 232, 640); c.line_to(150, 640); c.close_path()
    c.set_source_rgba(0, 0, 0, .18); c.fill()
    if st == "saree":
        c.move_to(-175, 205); c.line_to(-60, 196); c.line_to(250, 520); c.line_to(250, 640); c.line_to(160, 640)
        c.close_path(); fill_path(c, accent, 6)
        stroke(c, [(-60, 196), (250, 520)], F.get("border", "e8b830"), 10)
    rrect(c, -48, 120, 96, 105, 30, F["shade"], 6)
    if st == "shirt-tie" or ("tie" in acc and st not in ("blazer",)):
        c.move_to(-20, 205); c.line_to(20, 205); c.line_to(34, 370); c.line_to(0, 410); c.line_to(-34, 370); c.close_path()
        rgb(c, acc.get("tie", "8a1f2b")); c.fill()
    if st in ("tshirt", "shirt-tie", "shirt", "sheet", "suit"):
        stroke(c, [(-62, 195), (0, 255), (62, 195)], F.get("collar", "f5eee0"), 16)
    if st == "shirt":
        for k in range(3): ell(c, 0, 300 + k * 60, 7, 7, shade(col, .7), 0)
    elif st == "kurta":
        rrect(c, -50, 186, 100, 28, 12, shade(col, .78), 5)
        stroke(c, [(0, 214), (0, 400)], shade(col, .72), 8)
        for k in range(3): ell(c, 0, 250 + k * 50, 7, 7, accent, 3)
        stroke(c, [(-90, 225), (-30, 400)], accent, 6); stroke(c, [(90, 225), (30, 400)], accent, 6)
    elif st == "saree":
        stroke(c, [(-62, 200), (0, 245), (62, 200)], col, 18)
    elif st == "hoodie":
        stroke(c, [(-28, 215), (-36, 330)], "f2f2f2", 7); stroke(c, [(28, 215), (36, 330)], "f2f2f2", 7)
        rrect(c, -110, 470, 220, 110, 30, shade(col, .85), 6)
    elif st == "blazer":
        poly(c, [(-64, 188), (64, 188), (0, 370)], accent, 0)
        if "tie" in acc:
            c.move_to(-16, 205); c.line_to(16, 205); c.line_to(26, 330); c.line_to(0, 362); c.line_to(-26, 330); c.close_path()
            rgb(c, acc["tie"]); c.fill()
        for side in (-1, 1):
            poly(c, [(side * 64, 188), (side * 8, 372), (side * 72, 300), (side * 100, 228)], shade(col, .8), 5)
        ell(c, 0, 440, 9, 9, INK, 0)
    elif st == "uniform":
        for side in (-1, 1):
            poly(c, [(side * 64, 190), (side * 8, 214), (side * 52, 252)], shade(col, 1.3), 5)
        rrect(c, 70, 300, 80, 90, 10, shade(col, .9), 5)
        ell(c, -110, 280, 18, 18, accent, 4)
    elif st == "dress":
        stroke(c, [(-56, 198), (0, 236), (56, 198)], shade(col, .78), 10)
    if "necklace" in acc:
        for k in range(9):
            q = (k - 4) / 4
            ell(c, -64 + 16 * k, 206 + 42 * (1 - q * q), 7, 7, acc["necklace"], 2)
    if "dupatta" in acc:
        stroke(c, [(-160, 210), (0, 310), (160, 210)], acc["dupatta"], 34)
        stroke(c, [(-150, 220), (-175, 560)], acc["dupatta"], 40)
    if "lanyard" in acc:
        stroke(c, [(-40, 200), (0, 330), (40, 200)], acc["lanyard"], 6)
        rrect(c, -30, 330, 60, 80, 8, "ffffff", 4)
    if tf:
        c.restore()


def body_fur(c, F, breathe, t):
    col = F["fur"]
    bw, bh = F["build"]
    c.save(); c.translate(0, 185); c.scale(.82 * bw, bh); c.translate(0, -185)
    rrect(c, -55, 100, 110, 130, 40, F["shade"], 6)
    body_path(c, breathe)
    rgb(c, col); c.fill_preserve(); rgb(c, INK); c.set_line_width(7); c.stroke()
    ell(c, 0, 470, 120, 170, F["fur2"], 0)
    c.move_to(95, 215); c.curve_to(190, 250, 225, 350, 232, 640); c.line_to(150, 640); c.close_path()
    c.set_source_rgba(0, 0, 0, .15); c.fill()
    if "collar" in F["acc"]:
        stroke(c, [(-95, 205), (0, 235), (95, 205)], F["acc"]["collar"], 22)
        ell(c, 0, 250, 16, 16, "f5c542", 4)
    c.restore()


def body_robot(c, F, breathe, t):
    col = F["skin"]
    rrect(c, -30, 120, 60, 90, 10, shade(col, .7), 6)
    rrect(c, -210, 190 + breathe, 420, 470, 44, col, 7)
    rrect(c, -95, 290 + breathe, 190, 130, 18, "263040", 6)
    for k in range(3):
        on = (int(t * 4) + k) % 3 == 0
        ell(c, -50 + k * 50, 355 + breathe, 16, 16, F.get("accent", "36e0ff") if on else "3a4a5a", 3)


# ---------------------------------------------------------------- heads
def head_human(c, F, mood, mouth, t, look):
    hw, hh = F["hw"], F["hh"]
    if F["hair"] in BACK_HAIR:
        back_hair(c, F, t)
    if F.get("horns"):
        for side in (-1, 1):
            c.move_to(side * hw * .45, -hh * .8)
            c.curve_to(side * hw * .6, -hh * 1.3, side * hw * 1.0, -hh * 1.35, side * hw * 1.1, -hh * 1.55)
            c.curve_to(side * hw * .85, -hh * 1.1, side * hw * .8, -hh * .85, side * hw * .8, -hh * .6)
            c.close_path(); fill_path(c, F.get("horn_color", "3a1418"), 6)
    if F["hair"] != "hijab":
        if F.get("ears") == "pointy":
            for side in (-1, 1):
                poly(c, [(side * hw * .9, -30), (side * hw * 1.35, -70), (side * hw * .95, 40)], F["shade"], 6)
        else:
            for side in (-1, 1): ell(c, side * hw * .98, 5, 30, 42, F["shade"])
    head_fill(c, F)
    if F["age"] == "old":
        for k in range(3):
            stroke(c, [(-hw * .4, -hh * .62 + k * 16), (0, -hh * .66 + k * 16), (hw * .4, -hh * .62 + k * 16)],
                   shade(F["shade"], .92), 5)
        for side in (-1, 1):
            stroke(c, [(side * 70, 55), (side * 82, 85), (side * 74, 115)], shade(F["shade"], .95), 5)
    front_hair(c, F, t)
    if "cap" in F["acc"]:
        col = F["acc"]["cap"]
        c.move_to(-hw * 1.05, -hh * .38)
        c.curve_to(-hw * 1.05, -hh * 1.3, hw * 1.05, -hh * 1.3, hw * 1.05, -hh * .38)
        c.close_path(); fill_path(c, col, 6)
        ell(c, hw * .3, -hh * .42, hw * .85, hh * .12, shade(col, .8), 6)
    face(c, F, mood, mouth, t, look)
    if "earrings" in F["acc"] and F["hair"] != "hijab":
        for side in (-1, 1):
            ell(c, side * hw * .98, 52, 8, 8, F["acc"]["earrings"], 3)
            ell(c, side * hw * .98, 74, 9, 13, F["acc"]["earrings"], 3)


def head_animal(c, F, mood, mouth, t, look):
    sp, hw, hh = F["species"], F["hw"], F["hh"]
    fur, fur2 = F["fur"], F["fur2"]
    if sp == "cat":
        for side in (-1, 1):
            poly(c, [(side * hw * .95, -hh * .3), (side * hw * .78, -hh * 1.3), (side * hw * .2, -hh * .85)], fur, 6)
            poly(c, [(side * hw * .8, -hh * .5), (side * hw * .72, -hh * 1.05), (side * hw * .38, -hh * .8)], "f3a6b4", 0)
    elif sp == "monkey":
        for side in (-1, 1):
            ell(c, side * hw * 1.02, 0, 46, 50, fur, 6); ell(c, side * hw * 1.02, 0, 28, 32, fur2, 0)
    elif sp == "cow":
        for side in (-1, 1):
            stroke(c, [(side * hw * .5, -hh * .75), (side * hw * .95, -hh * 1.0), (side * hw * 1.05, -hh * 1.3)], INK, 36)
            stroke(c, [(side * hw * .5, -hh * .75), (side * hw * .95, -hh * 1.0), (side * hw * 1.05, -hh * 1.3)], "f2e6c8", 24)
            ell(c, side * hw * 1.08, -hh * .3, 52, 24, fur, 6, side * .35)
    elif sp == "parrot":
        for k, a in enumerate((-.35, 0, .35)):
            ell(c, math.sin(a) * hw * .5, -hh * 1.05, 18, 50, F.get("crest", "f5c542"), 5, a)
    head_fill(c, F)
    if sp == "cow":
        c.save(); head_path(c, "oval", hw, hh); c.clip()
        rng = F["rng"]
        for k in range(3):
            ell(c, (-.6 + .55 * k) * hw, (-.7 + .5 * ((k * 7) % 3)) * hh, hw * .35, hh * .25, "2a2226", 0, k)
        c.restore()
        head_path(c, "oval", hw, hh); rgb(c, INK); c.set_line_width(7); c.stroke()
    if sp == "monkey":
        for x0 in (-42, 42): ell(c, x0, -22, 62, 58, fur2, 0)
        ell(c, 0, 58, 90, 66, fur2, 0)
    if sp == "dog":
        ell(c, 0, 62, 80, 58, fur2, 6)
    if sp == "cat":
        for side in (-1, 1): ell(c, side * 26, 60, 34, 26, fur2, 0)
    if sp == "cow":
        ell(c, 0, hh * .58, hw * .78, hh * .36, "f2a7b0", 6)
        for side in (-1, 1): ell(c, side * 32, hh * .55, 9, 12, "8a4250", 0)
    face(c, F, mood, mouth, t, look)
    if sp == "dog":
        ell(c, 0, 30, 26, 18, INK, 0); ell(c, -7, 24, 8, 4, "ffffff", 0)
        for side in (-1, 1):
            ell(c, side * hw * .92, -5 + 6 * math.sin(t * 4 + side), 40, 88, F.get("ear", shade(fur, .7)), 6, side * .32)
    if sp == "cat":
        poly(c, [(-12, 30), (12, 30), (0, 44)], "f08aa0", 4)
        for side in (-1, 1):
            for k in (-1, 0, 1):
                stroke(c, [(side * 45, 60 + k * 10), (side * 130, 50 + k * 26)], INK, 3)


def head_ghost(c, F, mood, mouth, t, look):
    hw, hh = F["hw"], F["hh"]
    col = F["skin"]
    c.move_to(-hw, 0)
    c.curve_to(-hw, -hh * 1.38, hw, -hh * 1.38, hw, 0)
    c.curve_to(hw * 1.1, 200, hw * 1.35, 420, hw * 1.45, 560)
    n = 7
    for k in range(n + 1):
        x = hw * 1.45 - k * (2 * hw * 1.45) / n
        y = 560 + (24 if k % 2 else -6) + 10 * math.sin(t * 6 + k)
        c.line_to(x, y)
    c.curve_to(-hw * 1.35, 420, -hw * 1.1, 200, -hw, 0)
    c.close_path()
    g = cairo.LinearGradient(0, -hh, 0, 560)
    cc = parse_color(col)
    g.add_color_stop_rgba(0, cc[0], cc[1], cc[2], .96)
    g.add_color_stop_rgba(1, cc[0], cc[1], cc[2], .55)
    c.set_source(g); c.fill_preserve(); rgb(c, INK); c.set_line_width(6); c.stroke()
    face(c, F, mood, mouth, t, look)


def head_robot(c, F, mood, mouth, t, look):
    hw, hh = F["hw"], F["hh"]
    stroke(c, [(0, -hh), (0, -hh - 60)], INK, 10)
    ell(c, 0, -hh - 70, 16, 16, F.get("accent", "36e0ff") if int(t * 3) % 2 == 0 else "ff4d6d", 5)
    for side in (-1, 1):
        rrect(c, side * hw - 20, -40, 40, 80, 10, shade(F["skin"], .75), 6)
    head_fill(c, F)
    for x, y in ((-hw + 22, -hh + 22), (hw - 22, -hh + 22), (-hw + 22, hh - 22), (hw - 22, hh - 22)):
        ell(c, x, y, 7, 7, shade(F["skin"], .6), 0)
    face(c, F, mood, mouth, t, look)


def head_alien(c, F, mood, mouth, t, look):
    hw, hh = F["hw"], F["hh"]
    for side in (-1, 1):
        stroke(c, [(side * hw * .3, -hh * .8), (side * hw * .55, -hh * 1.25), (side * hw * .45, -hh * 1.45)], INK, 8)
        ell(c, side * hw * .45, -hh * 1.5 + 4 * math.sin(t * 5 + side), 15, 15, F.get("accent", "f5e663"), 5)
    head_fill(c, F)
    face(c, F, mood, mouth, t, look)


HEADS = {"human": head_human, "animal": head_animal, "ghost": head_ghost, "robot": head_robot, "alien": head_alien}
BODIES = {"clothes": body_clothes, "fur": body_fur, "robot": body_robot, "none": None}


# ---------------------------------------------------------------- held items
def draw_held(c, item, t):
    if item.get("item") == "phone":
        rrect(c, item["x"], item["y"], item["w"], item["h"], item["r"], "15151c", item["line"])
        if item.get("screen"):
            rrect(c, item["x"] + item["w"] * .1, item["y"] + item["h"] * .08, item["w"] * .8, item["h"] * .78,
                  item["r"] * .5, item["screen"], 0)


# ---------------------------------------------------------------- main entry
def draw_figure(c, F, x, y, s=1.0, mood="idle", mouth=0.0, t=0.0, look=(0, 0), gesture="none", tilt=0.0,
                flip=False, hands=None, gesture_side="right"):
    """x, y = centre of head (canvas units), s = scale."""
    if hands is None:
        hands, held = gesture_hands(gesture, t)
        if gesture_side == "left":
            hands, held = mirror_hands(hands, held)
    else:
        held = []
    c.save(); c.translate(x, y); c.scale(s, s)
    if flip:
        c.scale(-1, 1)
    breathe = 4 * math.sin(t * 5)
    jitter = 5 * math.sin(t * 55) if mood in JITTER else 0
    bob = 0.0
    if mood == "laugh":
        bob = -8 * abs(math.sin(t * 12))
    if F["head"] == "ghost":
        bob += 12 * math.sin(t * 2.4)
    if bob:
        c.translate(jitter, bob)
    else:
        c.translate(jitter, 0)
    body = BODIES.get(F["body"])
    if body:
        body(c, F, breathe, t)
    c.save(); c.rotate(tilt + .015 * math.sin(t * 3))
    HEADS[F["head"]](c, F, mood, mouth, t, look)
    c.restore()
    sleeve = F.get("sleeve", F.get("clothes_color"))
    hand_col = F.get("hand_color", F["skin"])
    sx = 190 * F["build"][0]
    for (hx, hy, kind, ang) in hands:
        stroke(c, [(math.copysign(sx, hx), 330), (math.copysign(260, hx), max(hy + 150, 260)), (hx, hy + 20)], INK, 76)
        stroke(c, [(math.copysign(sx, hx), 330), (math.copysign(260, hx), max(hy + 150, 260)), (hx, hy + 20)], sleeve, 62)
        hand(c, hx, hy, hand_col, F.get("hand_kind") or kind, ang)
    for item in held:
        draw_held(c, item, t)
    c.restore()


# ---------------------------------------------------------------- telemetry anchors
def figure_anchors(F, mood="idle", t=0.0, gesture="none", gesture_side="right", hands=None):
    """Boxes of one legacy figure in character units (head centre = 0, 0), before draw_figure's
    translate/scale/flip. Mirrors draw_figure's maths; draws nothing.

    -> dict(face=(x0, y0, x1, y1), face_rest=face box without acting jitter/bob, body=(...),
            hands=[(x0, y0, x1, y1)], held=[(name, (x0, y0, x1, y1))], feet=[])   (legacy busts have no feet)"""
    if hands is None:
        hands, held = gesture_hands(gesture, t)
        if gesture_side == "left":
            hands, held = mirror_hands(hands, held)
    else:
        held = []
    jitter = 5 * math.sin(t * 55) if mood in JITTER else 0
    bob = -8 * abs(math.sin(t * 12)) if mood == "laugh" else 0.0
    if F["head"] == "ghost":
        bob += 12 * math.sin(t * 2.4)
    hw, hh = F["hw"], F["hh"]
    face = (jitter - hw, bob - hh, jitter + hw, bob + hh)
    bw = 250 * F["build"][0] if F.get("body") == "clothes" else 250
    body = (min(-bw, face[0]), face[1], max(bw, face[2]), 640.0)
    hb = []
    for (hx, hy, kind, ang) in hands:
        r = 110 if kind in ("point", "thumb", "palm") else 75
        hb.append((hx + jitter - r, hy + bob - r, hx + jitter + r, hy + bob + r))
    hl = [(it.get("item", "item"), (it["x"] + jitter, it["y"] + bob, it["x"] + it["w"] + jitter, it["y"] + it["h"] + bob))
          for it in held]
    xs = [b[0] for b in hb] + [b[2] for b in hb] + [body[0], body[2]]
    ys = [b[1] for b in hb] + [b[3] for b in hb] + [body[1], body[3]]
    return {"face": face, "face_rest": (-hw, -hh, hw, hh), "body": (min(xs), min(ys), max(xs), max(ys)),
            "hands": hb, "held": hl, "feet": []}
