"""Flat vector FX accents for format-2 shots (G12, docs/REPO_EVAL.md plan 6).

Shot key `fx:` is a list of accents placed by time and position:

    fx:
      - {id: pow, at: 1.2s, of: pappu, part: face, text: "DHISHUM!"}
      - {id: dust-cloud, at: 0.8s, x: 300, y: 1150}
      - {id: rain}                      # ambient accents last the whole shot by default

Ids (FX): pow, impact-star, dust-cloud, sweat, rain, fog, fireflies, sparkles, hearts, stink-cloud, spray (`dir`).
Every accent is drawn here in the engine's own flat style (one ink colour, flat fills, a darker flat band for
shade, no gradients, 12 fps line boil on the comic hits). Nothing is copied from any effect pack.

Coordinates are design px of the frame at rest (720 x 1280, the camera move is applied on top: `space: world`)
or of the screen (`space: screen`, the default of the weather accents rain / fog / fireflies / sparkles).
`of: <character id>` (+ `part: face | head | hand | body | feet`) anchors an accent to a character on that frame;
`dx` / `dy` shift it. Time: `at` (start; a time spec as for props: 0.5 = half the shot, "0.5s" = seconds) and
`dur` (seconds; default per id, or the rest of the shot for ambient ones). Pure drawing: never reads files.
"""
import math
import random

import cairo

from . import W, H
from .anim import tsec
from .flat import INK, TAU, src, darker, lighter, smooth_path, poly_path, ell_path, fill_ink, line

# id -> default life (s); None = until the end of the shot (ambient)
LIFE = {"pow": .5, "impact-star": .36, "dust-cloud": .8, "sweat": None, "rain": None, "fog": None,
        "fireflies": None, "sparkles": None, "hearts": 1.6, "stink-cloud": 1.6, "spray": .45}
FX = list(LIFE)
SCREEN_DEFAULT = {"rain", "fog", "fireflies", "sparkles"}
PARTS = ("face", "head", "hand", "body", "feet", "cheek")      # cheek: Stage 0c, the cheek towards `_toward`
FX_KEYS = {"id", "at", "dur", "end", "x", "y", "of", "part", "dx", "dy", "scale", "color", "colors", "text",
           "count", "seed", "space", "layer", "sound", "area", "ground", "wind", "intensity", "alpha", "dir",
           "body", "hit", "hand"}
# accents that get an automatic foley sound (engine/sound.py) unless `sound: false`
SOUND = {"pow": "hit", "impact-star": "hit", "dust-cloud": "poof"}
BOIL_FPS = 12            # comic hits wobble on twos (a 3-drawing line boil)


def _num(p, k, default):
    v = p.get(k, default)
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def window(p, d):
    """-> (t0, t1) seconds of an accent inside a shot of length d."""
    try:
        t0 = tsec(p.get("at", 0), d) or 0.0
        if p.get("_fps"):                    # a clip's fx: its start on the frame grid, as the clip's own (clips._start)
            t0 = math.ceil(t0 * float(p["_fps"]) - 1e-6) / float(p["_fps"])
        t0 += float(p.get("_plus", 0.0) or 0.0)            # _plus: a clip's cue offset
    except (TypeError, ValueError):
        t0 = 0.0
    t0 = max(0.0, min(d, t0))
    if p.get("end") is not None:
        try:
            return t0, max(t0, min(d, tsec(p["end"], d)))
        except (TypeError, ValueError):
            pass
    life = p.get("dur", LIFE.get(p.get("id")))
    if life is None:
        return t0, d
    try:
        return t0, min(d, t0 + max(.05, float(life)))
    except (TypeError, ValueError):
        return t0, d


def space_of(p):
    sp = p.get("space")
    if sp in ("screen", "world"):
        return sp
    return "screen" if p.get("id") in SCREEN_DEFAULT and not p.get("of") else "world"


def layer_of(p):
    return "back" if p.get("layer") == "back" else "front"


def _ease_out(u):
    u = max(0.0, min(1.0, u))
    return 1 - (1 - u) ** 3


def _pop(tl, life, grow=.09, over=1.22, settle=.07, out=.1):
    """Scale of a comic pop: 0 -> over (ease out) -> 1 (settle) ... 1 -> 0 over the last `out` s."""
    if tl < grow:
        return over * _ease_out(tl / grow)
    if tl < grow + settle:
        return over + (1 - over) * ((tl - grow) / settle)
    if life is not None and tl > life - out:
        return max(0.0, (life - tl) / out)
    return 1.0


# ------------------------------------------------------------------ shapes
def star_pts(n, r_out, r_in, rng=None, jitter=0.0, rot=0.0):
    pts = []
    for k in range(2 * n):
        a = rot + k * math.pi / n - math.pi / 2
        r = r_out if k % 2 == 0 else r_in
        if rng is not None and jitter:
            r *= 1 + rng.uniform(-jitter, jitter)
        pts.append((math.cos(a) * r, math.sin(a) * r))
    return pts


def heart_path(c, x, y, s):
    c.save(); c.translate(x, y); c.scale(s, s)
    c.move_to(0, .95)
    c.curve_to(-.55, .55, -1.12, .12, -1.0, -.38)
    c.curve_to(-.9, -.92, -.18, -1.02, 0, -.5)
    c.curve_to(.18, -1.02, .9, -.92, 1.0, -.38)
    c.curve_to(1.12, .12, .55, .55, 0, .95)
    c.close_path(); c.restore()


def drop_path(c, x, y, s):
    """Teardrop, point up, centred on its round part."""
    c.save(); c.translate(x, y); c.scale(s, s)
    c.move_to(0, -1.7)
    c.curve_to(.35, -1.0, 1.0, -.45, 1.0, .2)
    c.curve_to(1.0, .78, .55, 1.0, 0, 1.0)
    c.curve_to(-.55, 1.0, -1.0, .78, -1.0, .2)
    c.curve_to(-1.0, -.45, -.35, -1.0, 0, -1.7)
    c.close_path(); c.restore()


def _shaped_text(c, text, fs, font):
    """Path of `text` centred on (0, 0) (Devanagari through HarfBuzz when available)."""
    from . import shots
    sh = shots._shape(c, text, fs)
    if sh:
        glyphs, wdt = sh
        hb = shots._hb_font()
        c.select_font_face(hb[3] if hb else font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        c.set_font_size(fs)
        c.glyph_path([cairo.Glyph(g, gx - wdt / 2, gy + fs * .36) for g, gx, gy in glyphs])
        return wdt
    c.select_font_face(font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    c.set_font_size(fs)
    ext = c.text_extents(text)
    c.move_to(-ext.x_advance / 2, ext.height / 2 - (ext.height + ext.y_bearing))
    c.text_path(text)
    return ext.x_advance


# ------------------------------------------------------------------ accents (each draws about its own origin)
def pow_(c, tl, life, p, s, seed, frame_t):
    rng = random.Random(seed)
    boil = int(frame_t * BOIL_FPS) % 3
    brng = random.Random(seed * 7 + boil)
    k = _pop(tl, life) * s
    if k <= 0:
        return
    R = 120.0
    c.save(); c.scale(k, k); c.rotate(math.radians(rng.uniform(-12, 12) + brng.uniform(-2.2, 2.2)))
    cols = p.get("colors") or [p.get("color", "ffd23f"), "ff6b35"]
    lw = 6.0
    poly_path(c, star_pts(13, R, R * .66, brng, .12)); fill_ink(c, cols[0], lw)
    poly_path(c, star_pts(13, R * .74, R * .5, brng, .1, rot=.12)); src(c, cols[1] if len(cols) > 1 else "ff6b35")
    c.fill()
    # three speed ticks out of the burst, like a slap landing
    for a in (-.45, .15, .8):
        a2 = a + math.pi * (1 if rng.random() < .5 else 0)
        r0 = R * 1.08
        line(c, [(math.cos(a2) * r0, math.sin(a2) * r0), (math.cos(a2) * (r0 + 34), math.sin(a2) * (r0 + 34))],
             INK, 6.5)
    text = str(p.get("text", "POW!"))
    c.save(); c.rotate(math.radians(-8))
    fs = 64.0
    wdt = _shaped_text(c, text, fs, "Arial Rounded MT Bold")
    c.new_path()
    if wdt > R * 1.5:
        fs *= R * 1.5 / wdt
    _shaped_text(c, text, fs, "Arial Rounded MT Bold")
    from . import textlog
    textlog.record(c, "fx", text, fs)
    src(c, INK); c.set_line_width(11); c.set_line_join(cairo.LINE_JOIN_ROUND); c.stroke_preserve()
    src(c, "ffffff"); c.fill()
    c.restore()
    c.restore()


def impact_star(c, tl, life, p, s, seed, frame_t):
    rng = random.Random(seed)
    u = tl / max(life, 1e-3)
    if u >= 1:
        return
    R = 70.0 * s
    grow = _ease_out(min(1.0, u / .35))
    shrink = 1.0 if u < .6 else max(0.0, 1 - (u - .6) / .4)
    r = R * (.35 + .75 * grow) * shrink
    if r > .5:
        poly_path(c, star_pts(8, r, r * .45, rng, .15)); fill_ink(c, p.get("color", "fff3a0"), 4.5 * s)
        poly_path(c, star_pts(8, r * .55, r * .25, rng, .1, rot=.2)); src(c, "ffffff"); c.fill()
    # impact ticks racing outwards
    for k in range(8):
        a = k * TAU / 8 + .2
        r0 = R * (.7 + 1.0 * grow)
        ln = R * .45 * (1 - u)
        if ln > 1:
            line(c, [(math.cos(a) * r0, math.sin(a) * r0), (math.cos(a) * (r0 + ln), math.sin(a) * (r0 + ln))],
                 INK, 5 * s)
    # little four-point stars flung out on arcs (the "seeing stars" beat)
    for k in range(3):
        a = -math.pi / 2 + (k - 1) * .9 + rng.uniform(-.2, .2)
        dist = R * (.6 + 1.6 * _ease_out(u))
        x, y = math.cos(a) * dist, math.sin(a) * dist + R * 1.2 * u * u
        rr = 14 * s * (1 - u * .7)
        poly_path(c, [(x + px_, y + py_) for px_, py_ in star_pts(4, rr, rr * .38)])
        fill_ink(c, "ffd23f", 3 * s)


def dust_cloud(c, tl, life, p, s, seed, frame_t):
    rng = random.Random(seed)
    u = tl / max(life, 1e-3)
    if u >= 1:
        return
    base = p.get("color", "e6d8bd")
    dark = darker(base, .84)
    n = int(p.get("count", 7))
    R = 64.0 * s
    puffs = []
    for k in range(n):
        side = -1 if k % 2 == 0 else 1
        spread = (k // 2 + .5) / max(1, (n + 1) // 2)
        ang = side * (.25 + 1.1 * spread) + rng.uniform(-.15, .15)
        dist = R * (.25 + 1.5 * _ease_out(u) * (.6 + .4 * spread))
        x = math.sin(ang) * dist
        y = -abs(math.cos(ang)) * dist * .35 - R * .25 * _ease_out(u) * rng.uniform(.4, 1.0)
        r = R * (.28 + .3 * _ease_out(min(1.0, u * 2.2))) * rng.uniform(.8, 1.15) * (1 - max(0.0, u - .55) / .45)
        puffs.append((x, y, r))
    puffs.sort(key=lambda q: q[1])
    for x, y, r in puffs:
        if r <= .5:
            continue
        ell_path(c, x, y, r, r * .86); fill_ink(c, None, 3.6 * s)
    for x, y, r in puffs:
        if r <= .5:
            continue
        ell_path(c, x, y, r, r * .86); src(c, dark); c.fill()
        ell_path(c, x - r * .12, y - r * .14, r * .8, r * .66); src(c, base); c.fill()
    # grit specks hopping out
    for k in range(6):
        a = rng.uniform(-2.6, -.5)
        dist = R * (.4 + 1.8 * u) * rng.uniform(.7, 1.2)
        x, y = math.cos(a) * dist, math.sin(a) * dist + R * 2.2 * u * u
        rr = 4.5 * s * (1 - u)
        if rr > .5:
            ell_path(c, x, y, rr, rr); src(c, darker(base, .62)); c.fill()


def stink_cloud(c, tl, life, p, s, seed, frame_t):
    """Stage 0b (fart, bad smell): a green cloud of wobbly puffs that swells, drifts up and fades, with three wavy
    smell lines rising from it. Comic and flat: nothing is drawn but the cloud."""
    rng = random.Random(seed)
    u = tl / max(life, 1e-3)
    if u >= 1:
        return
    base = p.get("color", "a6c94a")
    dark = darker(base, .8)
    R = 46.0 * s * (.55 + .6 * _ease_out(min(1.0, u * 1.6)))
    fade = 1.0 - max(0.0, u - .6) / .4
    rise = -36.0 * s * u
    c.push_group()
    puffs = []
    for k in range(6):
        a = k / 6 * TAU + rng.uniform(-.3, .3)
        wob = 1 + .08 * math.sin(frame_t * 9 + k)
        puffs.append((math.cos(a) * R * .62, math.sin(a) * R * .38 + rise, R * .5 * rng.uniform(.8, 1.1) * wob))
    for x, y, r in puffs:
        ell_path(c, x, y, r, r * .85); fill_ink(c, None, 3.2 * s)
    for x, y, r in puffs:
        ell_path(c, x, y, r, r * .85); src(c, dark); c.fill()
        ell_path(c, x - r * .1, y - r * .12, r * .78, r * .62); src(c, base); c.fill()
    for k in (-1, 0, 1):
        x0 = k * R * .45
        pts = [(x0 + 7 * s * math.sin(frame_t * 8 + j * 1.3 + k), rise - R * .5 - j * 10 * s) for j in range(6)]
        smooth_path(c, pts, close=False); c.set_line_width(4.2 * s); src(c, dark); c.set_line_cap(cairo.LINE_CAP_ROUND); c.stroke()
    c.pop_group_to_source()
    c.paint_with_alpha(max(0.0, min(1.0, fade)))


def spray(c, tl, life, p, s, seed, frame_t):
    """Stage 0b (a sneeze): a quick cone of droplets bursting forward (dir: +1 right / -1 left), shrinking away."""
    rng = random.Random(seed)
    u = tl / max(life, 1e-3)
    if u >= 1:
        return
    sd = 1.0 if float(p.get("dir", 1) or 1) >= 0 else -1.0
    col = p.get("color", "cfe9ff")
    for k in range(int(p.get("count", 14))):
        a = rng.uniform(-.5, .5)
        dist = (20 + 150 * _ease_out(u) * rng.uniform(.5, 1.1)) * s
        x, y = sd * math.cos(a) * dist, math.sin(a) * dist + 30 * s * u * u
        r = (5.5 - 4 * u) * s * rng.uniform(.6, 1.2)
        if r > .4:
            ell_path(c, x, y, r, r); fill_ink(c, col, 2.0 * s)


def sweat(c, tl, life, p, s, seed, frame_t, box=None):
    """Drops popping from the sides of a face box (x0, y0, x1, y1, rest coords) and sliding off; loops."""
    rng = random.Random(seed)
    if box is None:
        box = (-60 * s, -70 * s, 60 * s, 70 * s)
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    period = .45
    for k in range(int(p.get("count", 3))):
        side = 1 if k % 2 == 0 else -1
        ph = (tl - k * period) % (period * int(p.get("count", 3)))
        if tl < k * period:
            continue
        u = ph / (period * 2.2)
        if u >= 1:
            continue
        ax = (x1 + w * .04) if side > 0 else (x0 - w * .04)
        ay = y0 + h * (.18 + .1 * rng.random())
        x = ax + side * w * .08 * u
        y = ay + h * .55 * u * u
        sc = min(1.0, u / .12) * (1 - max(0.0, u - .8) / .2) * max(w, 40) * .07
        if sc <= .3:
            continue
        drop_path(c, x, y, sc); fill_ink(c, p.get("color", "a8e0ff"), max(1.6, sc * .28))
        ell_path(c, x - sc * .35, y + sc * .05, sc * .22, sc * .32); src(c, "ffffff"); c.fill()


def rain(c, tl, life, p, s, seed, frame_t):
    rng = random.Random(seed)
    inten = max(.1, _num(p, "intensity", 1.0))
    wind = _num(p, "wind", .18)
    ground = _num(p, "ground", H * .93)
    col = p.get("color", "cfe0f5")
    for depth, n, ln, wd, al, sp in ((0, 70, 34, 2.2, .45, 1500), (1, 40, 58, 3.6, .8, 2200)):
        for k in range(int(n * inten)):
            x0 = rng.uniform(-120, W + 120)
            y0 = rng.uniform(0, H + 200)
            spd = sp * rng.uniform(.85, 1.15)
            y = (y0 + frame_t * spd) % (H + 200) - 100
            x = x0 + wind * (y + 100)
            dx_, dy_ = wind * ln, ln
            if depth == 1:
                line(c, [(x, y), (x - dx_, y - dy_)], INK, wd + 2.4, .35 * al)
            line(c, [(x, y), (x - dx_, y - dy_)], col, wd, al)
    # splashes where drops hit the ground: tiny crowns, each lasting 0.12 s
    for k in range(int(14 * inten)):
        per = rng.uniform(.35, .7)
        off = rng.uniform(0, per)
        ph = (frame_t + off) % per
        if ph > .12:
            continue
        cyc = int((frame_t + off) / per)
        r2 = random.Random(seed * 31 + k * 977 + cyc)
        x = r2.uniform(20, W - 20)
        u = ph / .12
        rr = 6 + 12 * u
        c.save(); c.translate(x, ground); c.scale(1, .35)
        c.new_sub_path(); c.arc(0, 0, rr, math.pi, TAU)
        src(c, col, .85 * (1 - u)); c.set_line_width(2.6); c.stroke(); c.restore()
        for sd in (-1, 1):
            ell_path(c, x + sd * rr * .8, ground - 10 * math.sin(u * math.pi), 2.4, 2.4); src(c, col, 1 - u); c.fill()


def fog(c, tl, life, p, s, seed, frame_t):
    """Three drifting flat fog banks. Each bank is ONE shape (the union of its puffs and the band under them)
    filled once with one alpha, so overlaps never stack into blobs; banks get denser towards the front."""
    rng = random.Random(seed)
    y = _num(p, "y", H * .78)
    col = p.get("color", "cdd7e3")
    a0 = _num(p, "alpha", 1.0)
    c.save()
    c.set_fill_rule(cairo.FILL_RULE_WINDING)
    for band, (dy, al, spd, rx) in enumerate(((-120, .2, 12, 190), (-40, .24, 22, 160), (50, .3, 34, 140))):
        n = 6
        span = W + 2 * rx
        c.new_path()
        for k in range(n):
            x = (k * span / n + frame_t * spd * (1 if band % 2 == 0 else -1) + rng.uniform(0, 50)) % span - rx
            yy = y + dy + 10 * math.sin(frame_t * .5 + k * 1.7 + band)
            ell_path(c, x, yy, rx * rng.uniform(.9, 1.25), rx * .3 * rng.uniform(.85, 1.15))
        c.rectangle(-40, y + dy, W + 80, H + 40)
        src(c, col, al * a0); c.fill()
    c.restore()


def _area(p, default):
    a = p.get("area")
    if isinstance(a, (list, tuple)) and len(a) == 4:
        try:
            return tuple(float(v) for v in a)
        except (TypeError, ValueError):
            pass
    return default


def fireflies(c, tl, life, p, s, seed, frame_t):
    rng = random.Random(seed)
    x0, y0, x1, y1 = _area(p, (40, H * .35, W - 40, H * .9))
    col = p.get("color", "f4f77a")
    for k in range(int(p.get("count", 14))):
        cx, cy = rng.uniform(x0, x1), rng.uniform(y0, y1)
        ax, ay = rng.uniform(20, 60), rng.uniform(15, 45)
        w1, w2, ph = rng.uniform(.3, .8), rng.uniform(.4, 1.0), rng.uniform(0, TAU)
        x = cx + ax * math.sin(w1 * frame_t + ph)
        y = cy + ay * math.sin(w2 * frame_t + ph * 1.3)
        b = max(0.0, math.sin(rng.uniform(1.2, 2.6) * frame_t + ph * 2)) ** 2
        b = round(b * 4) / 4                     # stepped glow (flat style, no ramps)
        if b <= 0:
            continue
        r = .8 + .4 * s
        for rr, al in ((26, .14), (15, .26), (8, .5)):
            ell_path(c, x, y, rr * r, rr * r); src(c, col, al * b); c.fill()
        ell_path(c, x, y, 4.2 * r, 4.2 * r); src(c, "fdffd0", b); c.fill()


def sparkles(c, tl, life, p, s, seed, frame_t, box=None):
    """Twinkling four-point stars: in `area` (or the frame), or in a ring round an anchored box (a face), never
    over its middle."""
    rng = random.Random(seed)
    ring = box is not None and p.get("area") is None
    area = _area(p, box if box is not None else (40, 160, W - 40, H * .8))
    x0, y0, x1, y1 = area
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2
    cols = p.get("colors") or [p.get("color", "fff6b0"), "ffffff"]
    for k in range(int(p.get("count", 12))):
        if ring:
            a = rng.uniform(0, TAU)
            rr = rng.uniform(.95, 1.35)
            x, y = cx + math.cos(a) * rx * rr, cy + math.sin(a) * ry * rr
        else:
            x, y = rng.uniform(x0, x1), rng.uniform(y0, y1)
        per = rng.uniform(.6, 1.2)
        ph = (frame_t + rng.uniform(0, per)) % per / per
        a = math.sin(ph * math.pi)
        r = (8 + 20 * rng.random()) * s * a
        if r < 1:
            continue
        pts = [(x + px_, y + py_) for px_, py_ in star_pts(4, r, r * .3, rot=rng.uniform(-.2, .2))]
        poly_path(c, pts)
        fill_ink(c, cols[k % len(cols)], 2.4 * s if r > 10 * s else 0)


def hearts(c, tl, life, p, s, seed, frame_t):
    rng = random.Random(seed)
    col = p.get("color", "e8485f")
    every = .28
    for k in range(int(p.get("count", 6))):
        t0 = k * every
        if tl < t0:
            continue
        u = (tl - t0) / 1.1
        if u >= 1:
            continue
        side = rng.uniform(-1, 1)
        x = side * 55 * s + 22 * s * math.sin(u * 6 + k)
        y = -u * 190 * s
        sc = 18 * s * min(1.0, u / .15) * (1.12 if u < .2 else 1.0) * (1 - max(0.0, u - .78) / .22)
        if sc <= .5:
            continue
        c.save(); c.translate(x, y); c.rotate(.25 * math.sin(u * 5 + k))
        heart_path(c, 0, 0, sc); fill_ink(c, None, 3.2 * s)
        c.save(); heart_path(c, 0, 0, sc); c.clip()
        src(c, darker(col, .8)); c.paint()
        heart_path(c, -sc * .12, -sc * .12, sc * .92); src(c, col); c.fill()
        c.restore()
        ell_path(c, -sc * .45, -sc * .45, sc * .16, sc * .22, -.6); src(c, lighter(col, .7)); c.fill()
        c.restore()


DRAW = {"pow": pow_, "impact-star": impact_star, "dust-cloud": dust_cloud, "sweat": sweat, "rain": rain, "fog": fog,
        "fireflies": fireflies, "sparkles": sparkles, "hearts": hearts, "stink-cloud": stink_cloud, "spray": spray}
BOXED = {"sweat", "sparkles"}         # these use the anchor's box (sweat round a face, sparkles over a body)


def draw(c, p, t, d, anchor=None, seed=0):
    """Draw accent p at shot time t (the context is already in the accent's space). anchor: {pt, box, scale}
    from the character it is attached to (rest coordinates), or None. -> drawn (bool)."""
    fid = p.get("id")
    fn = DRAW.get(fid)
    if fn is None:
        return False
    t0, t1 = window(p, d)
    if t < t0 - 1e-9 or t > t1 + 1e-9:
        return False
    tl = t - t0
    life = (t1 - t0) if LIFE.get(fid) is not None or p.get("dur") is not None or p.get("end") is not None else None
    s = _num(p, "scale", (anchor or {}).get("scale", 1.0))
    seed = int(p.get("seed", seed))
    if anchor is not None and anchor.get("pt") is not None:
        x, y = anchor["pt"]
    else:
        x, y = _num(p, "x", W / 2), _num(p, "y", H * .45)
    x += _num(p, "dx", 0.0); y += _num(p, "dy", 0.0)
    c.save()
    if fid in ("rain", "fog", "fireflies") or (fid == "sparkles" and anchor is None and p.get("x") is None):
        fn(c, tl, life, p, s, seed, t)
    elif fid in BOXED:
        box = (anchor or {}).get("box")
        if fid == "sweat":
            if box is None:
                box = (x - 60 * s, y - 70 * s, x + 60 * s, y + 70 * s)
            fn(c, tl, life, p, s, seed, t, box)
        else:
            if box is None:
                box = (x - 110 * s, y - 110 * s, x + 110 * s, y + 110 * s)
            fn(c, tl, life, p, s, seed, t, box)
    else:
        c.translate(x, y)
        fn(c, tl, life, p, s, seed, t)
    c.restore()
    return True


def check(where, fx, v2, errs, warns, cast_ids=()):
    """Schema check of a shot's `fx:` list."""
    if fx is None:
        return
    if not v2:
        warns.append(f"{where}: fx needs format: 2 (ignored)")
        return
    if not isinstance(fx, list):
        errs.append(f"{where}: fx must be a list of {{id, at, x, y | of, ...}}")
        return
    for j, p in enumerate(fx):
        fw = f"{where}, fx {j + 1}"
        if isinstance(p, str):
            p = {"id": p}
        if not isinstance(p, dict):
            errs.append(f"{fw}: must be a mapping {{id, at, ...}}")
            continue
        if p.get("id") not in LIFE:
            errs.append(f"{fw}: unknown fx id '{p.get('id')}'. Allowed: {', '.join(FX)}")
            continue
        for k in p:
            if k not in FX_KEYS and not str(k).startswith("_"):
                warns.append(f"{fw}: unknown key '{k}' (ignored)")
        for k in ("at", "end"):
            if k in p:
                from .anim import valid_tspec
                if k == "at" and str(p[k]).strip().lower() == "impact":
                    continue            # placed on a physics impact (`body:`, `hit:`)
                if not valid_tspec(p[k]):
                    errs.append(f"{fw}: bad {k} time {p[k]!r} (a time spec, or at: impact with body: <id>)")
        for k in ("x", "y", "dx", "dy", "scale", "dur", "count", "intensity", "wind", "alpha", "ground"):
            if k in p and (isinstance(p[k], bool) or not isinstance(p[k], (int, float))):
                errs.append(f"{fw}: {k} must be a number")
        if isinstance(p.get("dur"), (int, float)) and not isinstance(p.get("dur"), bool) and p["dur"] <= 0:
            errs.append(f"{fw}: dur must be > 0 seconds")
        if p.get("of") is not None and cast_ids and p["of"] not in cast_ids:
            errs.append(f"{fw}: of '{p['of']}' is not in the shot's cast")
        if p.get("part") is not None and p["part"] not in PARTS:
            errs.append(f"{fw}: part '{p['part']}'. Allowed: {', '.join(PARTS)}")
        if p.get("space") is not None and p["space"] not in ("screen", "world"):
            errs.append(f"{fw}: space must be screen or world")
        if p.get("layer") is not None and p["layer"] not in ("front", "back"):
            errs.append(f"{fw}: layer must be front or back")
