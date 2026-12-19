"""G9 (S12): the parametric piece catalog. Every location is pure data (locations/<id>.yaml, engine/locations.py)
built from these drawables; docs/PACK_V3_SPEC.md section 6.4 is the contract.

A piece is anchored at the centre of its bottom edge (x, y) in design units (frame 720 x 1280 at rest) and fills
the box (x - w/2, y - h) .. (x + w/2, y). Full-width pieces (sky, wall, floor, ceiling, ground, water, mountains,
hills) span the whole set and take only y (bottom) and h. Colours are palette roles (locations.ROLES) or hex.
Everything is flat (video-direction skill §10): one solid colour per shape, darker flat shapes for shade, one ink.

    PIECES[id] = {family, params: {name: [enum...] | [lo, hi] | "bool" | "textN"}, defaults: {...}, seat,
                  full_width, color, color2, status}          (the shape app/api/pack_vocab.py reads)
    LIFE[type]  = {params: {...}, status}
    draw(c, p, K)                                              (p: resolved piece, K: draw context)

Unknown piece ids never crash: `draw` paints a neutral placeholder block and the location records a warning.
"""
import math
import random

import cairo

from .flat import INK, TAU, src, mix, ell_path, rrect_path, poly_path, smooth_path, fill_ink, line, curve, darker

PIECES = {}
LIFE = {}
_DRAW = {}
# pieces drawn at a different parallax depth than their layer (track camera, engine/framing.Cam.depth_offset)
FAR_PIECES = {"sky", "sun", "moon", "cloud", "mountains", "hills"}


def piece(pid, family, params=None, defaults=None, seat=False, full_width=False, color="wall", color2=None):
    def deco(fn):
        PIECES[pid] = {"family": family, "params": dict(params or {}), "defaults": dict(defaults or {}),
                       "seat": bool(seat), "full_width": bool(full_width), "color": color,
                       "color2": color2, "status": "ready"}
        _DRAW[pid] = fn
        return fn
    return deco


def life(kind, params=None, note=""):
    LIFE[kind] = {"params": dict(params or {}), "status": "ready", "note": note}


for _k, _n in (("fan_spin", "fans turn"), ("clock_tick", "the second hand ticks"), ("flicker", "a lamp flickers"),
               ("blink", "an LED / sign blinks"),
               ("sway", "a tree, plant, curtain, strap, cobweb or hanging lantern sways; an ajar door creaks"),
               ("steam", "steam rises"), ("smoke", "smoke rises"), ("flame", "flames dance"),
               ("water_flow", "water streaks move"), ("crowd_bob", "background people bob and shift")):
    life(_k, {"target": "piece"}, _n)
life("window_scroll", {"target": "piece", "speed": [0.2, 3], "dir": ["left", "right"]}, "the view in windows moves")
life("shake", {"amount": [0, 1]}, "a subtle rumble of the mg layer (vehicle interiors)")
life("passerby", {"layer": ["bg", "mg"], "y": [200, 1400], "kind": ["person", "scooter", "car", "auto", "cow", "dog", "cycle"],
                  "every": "time", "dir": ["left", "right"]}, "a faceless silhouette crosses")
for _k in ("birds", "leaves", "fireflies", "dust", "rain"):
    life(_k, {"count": [1, 30]}, "particles")
life("students", {"act": ["whisper", "sleep", "paper_plane"]}, "classroom back row: whisper, sleep, a paper plane")


# ------------------------------------------------------------------ helpers
def box(p):
    return p["x"] - p["w"] / 2, p["y"] - p["h"], p["x"] + p["w"] / 2, p["y"]


def rect(c, x0, y0, x1, y1, col):
    c.rectangle(x0, y0, x1 - x0, y1 - y0); src(c, col); c.fill()


def rr(c, x0, y0, x1, y1, r, col, lw):
    rrect_path(c, x0, y0, x1 - x0, y1 - y0, r); fill_ink(c, col, lw)


def text(c, s, cx, cy, maxw, maxh, col, font="Arial Rounded MT Bold", bold=True, size=None):
    s = str(s or "")
    if not s:
        return
    c.select_font_face(font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    fs = size or maxh * .72
    c.set_font_size(max(4.0, fs))
    e = c.text_extents(s)
    if e.width > maxw > 0:
        fs = fs * maxw / e.width
        c.set_font_size(max(4.0, fs))
        e = c.text_extents(s)
    c.move_to(cx - e.width / 2 - e.x_bearing, cy - e.height / 2 - e.y_bearing)
    src(c, col); c.show_text(s)


def lines_of(v):
    """A text param -> list of lines: a list, or a string split on newlines / ' | '."""
    if isinstance(v, dict):                 # per-language map: the importer resolves it; take the first value
        v = next(iter(v.values()), "")
    if isinstance(v, (list, tuple)):
        return [str(x) for x in v]
    s = str(v or "")
    return [x.strip() for x in s.replace(" | ", "\n").split("\n")] if s else []


def rng_for(p, K, salt=0):
    return random.Random((p.get("idx", 0) + 1) * 7919 + salt * 104729 + int(K.seed))


def has_life(p, kind):
    return kind in (p.get("life") or {})


def sway(p, K, amp=1.0, speed=1.3):
    return math.sin(K.t * speed + p["x"] * .013) * amp if has_life(p, "sway") else 0.0


def fw(K):
    return K.ext[0], K.ext[1]


# ------------------------------------------------------------------ sky and nature
@piece("sky", "nature", {"time": ["day", "dawn", "dusk", "night"], "clouds": [0, 6], "stars": "bool"},
       {"time": "day", "clouds": 2, "stars": False}, full_width=True, color="sky", color2="light")
def _sky(c, p, K):
    x0, x1 = fw(K)
    top, bot = p["y"] - p["h"], p["y"]
    col = p["c1"]
    tm = p["prm"]["time"]
    rect(c, x0, top, x1, bot, col)
    # flat bands towards the horizon (dawn / dusk: warm bands; day: a lighter band) - no ramps
    band = {"dawn": "ffb37a", "dusk": "f2875a", "night": mix(col, "3a4a7a", .5)}.get(tm, mix(col, "ffffff", .3))
    for k, a in ((0, .35), (1, .6)):
        hh = (bot - top) * (.22 - k * .1)
        rect(c, x0, bot - hh, x1, bot, mix(col, band, a))
    if p["prm"]["stars"] or tm == "night":
        r = rng_for(p, K, 3)
        for _ in range(int((x1 - x0) / 9)):
            sx, sy = r.uniform(x0, x1), r.uniform(top, top + (bot - top) * .75)
            tw = .6 + .4 * math.sin(K.t * 3 + sx) if has_life(p, "blink") else 1.0
            ell_path(c, sx, sy, 1.6 * tw, 1.6 * tw); src(c, mix("fffbe8", col, .2)); c.fill()
    n = int(p["prm"]["clouds"])
    r = rng_for(p, K, 5)
    drift = K.t * 6.0 if has_life(p, "sway") else 0.0
    for i in range(n):
        cx = r.uniform(x0 + 200, x1 - 200) + drift
        cy = r.uniform(top + 60, top + (bot - top) * .5)
        _cloud_at(c, cx, cy, r.uniform(70, 130), mix(p["c2"], col, .25 if tm == "night" else .05), 3 + i % 3, r)


def _cloud_at(c, cx, cy, s, col, puffs, r):
    for k in range(puffs):
        u = k / max(1, puffs - 1) - .5
        ell_path(c, cx + u * s * 1.4, cy - (1 - abs(u) * 2) * s * .25, s * .42, s * .32)
        src(c, col); c.fill()
    rrect_path(c, cx - s * .9, cy - s * .12, s * 1.8, s * .3, s * .15); src(c, col); c.fill()


@piece("sun", "nature", {"glow": "bool"}, {"glow": True}, color="light", color2="accent")
def _sun(c, p, K):
    x0, y0, x1, y1 = box(p)
    cx, cy, r = p["x"], (y0 + y1) / 2, min(p["w"], p["h"]) / 2
    if p["prm"]["glow"]:
        for k, a in ((1.9, .18), (1.45, .3)):
            ell_path(c, cx, cy, r * k, r * k); src(c, mix(K.pal["sky"], p["c1"], a)); c.fill()
    ell_path(c, cx, cy, r, r); src(c, p["c1"]); c.fill()


@piece("moon", "nature", {"phase": ["full", "half", "crescent"]}, {"phase": "full"}, color="light", color2="sky")
def _moon(c, p, K):
    x0, y0, x1, y1 = box(p)
    cx, cy, r = p["x"], (y0 + y1) / 2, min(p["w"], p["h"]) / 2
    ell_path(c, cx, cy, r * 1.5, r * 1.5); src(c, mix(K.pal["sky"], p["c1"], .15)); c.fill()
    ell_path(c, cx, cy, r, r); src(c, p["c1"]); c.fill()
    ph = p["prm"]["phase"]
    if ph != "full":
        off = r * (.55 if ph == "crescent" else 1.0)
        c.save(); ell_path(c, cx, cy, r + .5, r + .5); c.clip()
        if ph == "half":
            c.rectangle(cx, cy - r - 2, r + 4, 2 * r + 4)
        else:
            ell_path(c, cx + off, cy - r * .15, r, r)
        src(c, p["c2"]); c.fill(); c.restore()
    ell_path(c, cx - r * .3, cy + r * .2, r * .16, r * .16); src(c, darker(p["c1"], .9)); c.fill()


@piece("cloud", "nature", {"puffs": [2, 5]}, {"puffs": 3}, color="light")
def _cloud(c, p, K):
    x0, y0, x1, y1 = box(p)
    dx = (K.t * 5.0) % 60 - 30 if has_life(p, "sway") else 0.0
    _cloud_at(c, p["x"] + dx, (y0 + y1) / 2, p["w"] / 1.8, p["c1"], int(p["prm"]["puffs"]), None)


@piece("mountains", "nature", {"ridges": [1, 4], "snow": "bool"}, {"ridges": 3, "snow": True}, full_width=True,
       color="foliage", color2="light")
def _mountains(c, p, K):
    x0, x1 = fw(K)
    n = int(p["prm"]["ridges"])
    top, bot = p["y"] - p["h"], p["y"]
    for k in range(n):
        r = rng_for(p, K, k + 11)
        far = (n - 1 - k) / max(1, n)
        col = mix(p["c1"], K.pal["sky"], .55 * far)
        base = bot
        peak_h = (bot - top) * (1 - .25 * far)
        pts = [(x0, base)]
        x = x0
        while x < x1:
            w_ = r.uniform(220, 420) * (1 + far * .4)
            px_ = x + w_ / 2
            py = base - peak_h * r.uniform(.55, 1.0) * (1 - .15 * k / max(1, n))
            pts += [(px_, py), (x + w_, base - peak_h * r.uniform(.15, .4))]
            x += w_
        pts.append((x1, base))
        poly_path(c, pts); src(c, col); c.fill()
        if p["prm"]["snow"] and k < max(1, n - 1):
            for j in range(1, len(pts) - 2, 2):
                (ax, ay), (bx, by), (cx_, cy_) = pts[j - 1], pts[j], pts[j + 1]
                u = .22
                poly_path(c, [(bx, by), (bx + (cx_ - bx) * u, by + (cy_ - by) * u),
                              (bx + (cx_ - bx) * u * .5, by + (cy_ - by) * u * 1.25),
                              (bx + (ax - bx) * u * .5, by + (ay - by) * u * 1.2),
                              (bx + (ax - bx) * u, by + (ay - by) * u)])
                src(c, mix(p["c2"], col, .12 * far)); c.fill()


@piece("hills", "nature", {"ridges": [1, 4]}, {"ridges": 2}, full_width=True, color="foliage")
def _hills(c, p, K):
    x0, x1 = fw(K)
    n = int(p["prm"]["ridges"])
    top, bot = p["y"] - p["h"], p["y"]
    for k in range(n):
        far = (n - 1 - k) / max(1, n)
        col = mix(p["c1"], K.pal["sky"], .45 * far)
        r = rng_for(p, K, 20 + k)
        pts = [(x0, bot + 2)]
        x = x0
        while x <= x1 + 300:
            pts.append((x, bot - (bot - top) * (.45 + .55 * r.random()) * (1 - .2 * k)))
            x += r.uniform(260, 420)
        pts.append((x1 + 300, bot + 2))
        c.move_to(*pts[0])
        smooth_path(c, pts[1:-1], close=False)
        c.line_to(*pts[-1]); c.close_path(); src(c, col); c.fill()


GROUND = {"grass": "7daa4e", "dirt": "a5784c", "sand": "e5c98f", "stone": "a9a39a", "mud": "7a5a3c", "road": "5b5d63"}


@piece("ground", "nature", {"surface": ["grass", "dirt", "sand", "stone", "mud", "road", "track"]}, {"surface": "grass"},
       full_width=True, color="floor")
def _ground(c, p, K):
    x0, x1 = fw(K)
    top, bot = p["y"] - p["h"], p["y"]
    col = p["c1"]
    rect(c, x0, top, x1, bot, col)
    s = p["prm"]["surface"]
    r = rng_for(p, K, 31)
    dk = darker(col, .86)
    if s == "track":            # running track: lane lines spreading towards the camera (flat bands)
        y, gap = top + 26, 34.0
        while y < bot:
            rect(c, x0, y, x1, y + 2 + gap * .06, mix(col, "f6f2ea", .85))
            y += gap
            gap *= 1.35
        rect(c, x0, top, x1, top + 10, mix(col, "f6f2ea", .85))
        return
    if s == "road":
        for k in range(int((x1 - x0) / 160) + 1):
            xx = x0 + k * 160 - ((K.t * 0 + 0) % 160)
            rect(c, xx, (top + bot) / 2 - 4, xx + 80, (top + bot) / 2 + 4, mix(col, "f2f0e6", .75))
        rect(c, x0, top, x1, top + 8, darker(col, .8))
        return
    for _ in range(int((x1 - x0) * (bot - top) / 9000)):
        gx, gy = r.uniform(x0, x1), r.uniform(top + 8, bot)
        if s == "grass":
            line(c, [(gx - 5, gy), (gx, gy - 12), (gx + 4, gy - 2)], dk, 2.2)
        elif s in ("dirt", "mud", "sand"):
            ell_path(c, gx, gy, 3 + r.random() * 4, 1.5 + r.random() * 2); src(c, dk); c.fill()
        else:
            line(c, [(gx - 20, gy), (gx + 20, gy)], dk, 2)


@piece("water", "nature", {"kind": ["river", "lake", "pond", "sea"], "flow": "bool"}, {"kind": "river", "flow": True},
       full_width=True, color="sky", color2="light")
def _water(c, p, K):
    x0, x1 = fw(K)
    top, bot = p["y"] - p["h"], p["y"]
    col = mix(p["c1"], "2f6f9e", .45)
    rect(c, x0, top, x1, bot, col)
    rect(c, x0, top, x1, top + 6, darker(col, .85))
    flow = p["prm"]["flow"] or has_life(p, "water_flow")
    r = rng_for(p, K, 41)
    sp = 22.0 if flow else 0.0
    for _ in range(int((x1 - x0) * (bot - top) / 7000)):
        wx, wy = r.uniform(x0, x1), r.uniform(top + 10, bot - 4)
        L = r.uniform(18, 46)
        xx = x0 + ((wx - x0 + K.t * sp) % (x1 - x0))
        line(c, [(xx, wy), (xx + L, wy)], mix(col, p["c2"], .55), 2.4)


TREE = {"neem": "5f9a45", "peepal": "4f8f3f", "banyan": "4a7f3a", "palm": "6aa54a", "pine": "2f6b4a", "mango": "3f8a3a",
        "bare": "6b4a32"}


@piece("tree", "nature", {"kind": ["neem", "peepal", "banyan", "palm", "pine", "mango", "bare"], "sway": "bool"},
       {"kind": "neem", "sway": True}, color="foliage", color2="wood")
def _tree(c, p, K):
    x0, y0, x1, y1 = box(p)
    kind = p["prm"]["kind"]
    w, h = p["w"], p["h"]
    trunk = p["c2"]
    leaf = p["c1"]
    sw = (math.sin(K.t * 1.1 + p["x"] * .01) * .025) if (p["prm"]["sway"] or has_life(p, "sway")) else 0.0
    lw = K.lw
    if kind == "palm":
        c.move_to(p["x"] - w * .05, y1)
        c.curve_to(p["x"] - w * .02, y1 - h * .4, p["x"] + w * .1, y1 - h * .7, p["x"] + w * .06, y0 + h * .12)
        c.line_to(p["x"] + w * .1, y0 + h * .12)
        c.curve_to(p["x"] + w * .14, y1 - h * .7, p["x"] + w * .04, y1 - h * .4, p["x"] + w * .05, y1)
        c.close_path(); fill_ink(c, trunk, lw)
        cx, cy = p["x"] + w * .08, y0 + h * .12
        c.save(); c.translate(cx, cy); c.rotate(sw * 2)
        for k in range(7):
            a = math.pi + k * math.pi / 6 + .1
            ex, ey = math.cos(a) * w * .5, math.sin(a) * h * .18 + h * .1 * abs(math.cos(a))
            c.move_to(0, 0); c.curve_to(ex * .4, ey - h * .12, ex * .8, ey - h * .05, ex, ey)
            c.curve_to(ex * .7, ey + h * .02, ex * .4, ey * .4, 0, 0); fill_ink(c, leaf, lw * .7)
        c.restore()
        return
    # trunk
    tw = w * (.14 if kind != "banyan" else .2)
    poly_path(c, [(p["x"] - tw * .6, y1), (p["x"] - tw * .4, y0 + h * .45), (p["x"] + tw * .4, y0 + h * .45),
                  (p["x"] + tw * .6, y1)]); fill_ink(c, trunk, lw)
    c.save(); c.translate(p["x"], y0 + h * .5); c.rotate(sw); c.translate(-p["x"], -(y0 + h * .5))
    if kind == "pine":
        for k in range(3):
            yy = y0 + h * (.1 + k * .2)
            poly_path(c, [(p["x"], yy - h * .1), (p["x"] - w * (.25 + k * .1), yy + h * .25),
                          (p["x"] + w * (.25 + k * .1), yy + h * .25)]); fill_ink(c, mix(leaf, "ffffff", .05 * k), lw)
    elif kind == "bare":
        r = rng_for(p, K, 51)
        for k in range(5):
            a = -math.pi / 2 + r.uniform(-.9, .9)
            sx_, sy_ = p["x"], y0 + h * (.45 - .08 * k)
            ex, ey = sx_ + math.cos(a) * w * .45, sy_ + math.sin(a) * h * .4
            line(c, [(sx_, sy_), ((sx_ + ex) / 2 + 8, (sy_ + ey) / 2), (ex, ey)], trunk, 6 - k * .6)
    else:
        r = rng_for(p, K, 52)
        blobs = 7 if kind in ("banyan", "mango") else 6
        cw = w * (.62 if kind == "banyan" else .5)
        for k in range(blobs):
            a = k / blobs * TAU
            bx = p["x"] + math.cos(a) * cw * .55
            by = y0 + h * .3 + math.sin(a) * h * .16
            ell_path(c, bx, by, cw * .42, h * .2); fill_ink(c, leaf if k % 2 else mix(leaf, "ffffff", .1), lw)
        ell_path(c, p["x"], y0 + h * .3, cw * .62, h * .22); src(c, mix(leaf, "ffffff", .06)); c.fill()
        if kind == "peepal":
            for k in range(9):
                lx, ly = p["x"] + r.uniform(-cw * .7, cw * .7), y0 + h * r.uniform(.15, .45)
                poly_path(c, [(lx, ly - 7), (lx + 6, ly + 2), (lx, ly + 10), (lx - 6, ly + 2)])
                src(c, darker(leaf, .85)); c.fill()
        if kind == "banyan":
            for k in range(6):
                lx = p["x"] + (k - 2.5) * cw * .3
                line(c, [(lx, y0 + h * .45), (lx + 3, y1 - h * .1)], darker(trunk, .9), 2.5)
        if kind == "mango":
            for k in range(5):
                ell_path(c, p["x"] + r.uniform(-cw * .6, cw * .6), y0 + h * r.uniform(.2, .45), 7, 9)
                fill_ink(c, "f2b33a", lw * .5)
    c.restore()


@piece("bush", "nature", {"count": [1, 12]}, {"count": 3}, color="foliage")
def _bush(c, p, K):
    x0, y0, x1, y1 = box(p)
    n = int(p["prm"]["count"])
    r = rng_for(p, K, 61)
    for k in range(n):
        bx = x0 + (k + .5) * (x1 - x0) / n
        s = (x1 - x0) / n * .62
        dy = sway(p, K, 2.0)
        for j in range(3):
            ell_path(c, bx + (j - 1) * s * .5 + dy, y1 - s * .4 - (j == 1) * s * .25, s * .55, s * .45)
            fill_ink(c, mix(p["c1"], "ffffff", .08 * j), K.lw)
        _ = r


@piece("grass", "nature", {"count": [1, 12]}, {"count": 6}, color="foliage")
def _grass(c, p, K):
    x0, y0, x1, y1 = box(p)
    n = int(p["prm"]["count"])
    for k in range(n):
        gx = x0 + (k + .5) * (x1 - x0) / n
        s = sway(p, K, 4.0, 2.0)
        for j in range(-2, 3):
            line(c, [(gx + j * 4, y1), (gx + j * 9 + s, y1 - p["h"] * (.6 + .4 * (j % 2 == 0)))], p["c1"], 3)


@piece("flowers", "nature", {"count": [1, 12]}, {"count": 5}, color="foliage", color2="accent")
def _flowers(c, p, K):
    x0, y0, x1, y1 = box(p)
    n = int(p["prm"]["count"])
    r = rng_for(p, K, 71)
    for k in range(n):
        fx = x0 + (k + .5) * (x1 - x0) / n + r.uniform(-6, 6)
        top = y1 - p["h"] * r.uniform(.6, 1.0)
        s = sway(p, K, 3.0, 2.2)
        line(c, [(fx, y1), (fx + s, top)], p["c1"], 2.5)
        for j in range(5):
            a = j / 5 * TAU
            ell_path(c, fx + s + math.cos(a) * 5, top + math.sin(a) * 5, 4, 4); src(c, p["c2"]); c.fill()
        ell_path(c, fx + s, top, 3, 3); src(c, "ffd23f"); c.fill()


@piece("rock", "nature", {"shape": ["round", "flat", "boulder"]}, {"shape": "round"}, seat=True, color="metal")
def _rock(c, p, K):
    x0, y0, x1, y1 = box(p)
    sh = p["prm"]["shape"]
    col = p["c1"]
    if sh == "flat":
        smooth_path(c, [(x0, y1), (x0 + p["w"] * .05, y0 + p["h"] * .35), (p["x"], y0), (x1 - p["w"] * .04, y0 + p["h"] * .3),
                        (x1, y1)])
    elif sh == "boulder":
        smooth_path(c, [(x0, y1), (x0 + p["w"] * .1, y0 + p["h"] * .3), (p["x"] - p["w"] * .1, y0), (x1 - p["w"] * .15, y0 + p["h"] * .15),
                        (x1, y1)])
    else:
        smooth_path(c, [(x0, y1), (x0 + p["w"] * .12, y0 + p["h"] * .2), (p["x"], y0), (x1 - p["w"] * .12, y0 + p["h"] * .2),
                        (x1, y1)])
    fill_ink(c, col, K.lw)
    poly_path(c, [(p["x"], y1), (x1 - p["w"] * .08, y0 + p["h"] * .45), (x1, y1)]); src(c, darker(col, .85)); c.fill()


@piece("path", "nature", {"surface": ["dirt", "stone", "brick"]}, {"surface": "dirt"}, color="floor")
def _path(c, p, K):
    x0, y0, x1, y1 = box(p)
    col = p["c1"]
    poly_path(c, [(x0, y1), (p["x"] - p["w"] * .12, y0), (p["x"] + p["w"] * .12, y0), (x1, y1)]); src(c, col); c.fill()
    if p["prm"]["surface"] in ("stone", "brick"):
        for k in range(1, 8):
            u = k / 8
            yy = y0 + (y1 - y0) * u * u
            half = p["w"] * (.12 + .38 * u * u)
            line(c, [(p["x"] - half, yy), (p["x"] + half, yy)], darker(col, .85), 2)


@piece("fire", "nature", {"kind": ["campfire", "yajna_kund", "diya", "torch"], "size": [0.5, 2]},
       {"kind": "campfire", "size": 1.0}, color="accent", color2="wood")
def _fire(c, p, K):
    x0, y0, x1, y1 = box(p)
    kind = p["prm"]["kind"]
    s = float(p["prm"]["size"])
    fl = 1 + .12 * math.sin(K.t * 17 + p["x"]) + .08 * math.sin(K.t * 29)
    fx, fy = p["x"], y1
    if kind == "campfire":
        for a in (-.35, .35):
            c.save(); c.translate(fx, y1 - 6); c.rotate(a)
            rr(c, -p["w"] * .45, -6, p["w"] * .45, 6, 5, p["c2"], K.lw); c.restore()
        fy = y1 - 10
    elif kind == "yajna_kund":
        rr(c, x0, y1 - p["h"] * .3, x1, y1, 2, mix("b5543a", p["c2"], .3), K.lw)
        for k in range(1, 4):
            line(c, [(x0 + 4, y1 - p["h"] * .1 * k), (x1 - 4, y1 - p["h"] * .1 * k)], darker("b5543a", .8), 2)
        fy = y1 - p["h"] * .3
    elif kind == "diya":
        c.move_to(x0, y1 - p["h"] * .4); c.curve_to(x0 + p["w"] * .2, y1 + 2, x1 - p["w"] * .2, y1 + 2, x1, y1 - p["h"] * .4)
        c.close_path(); fill_ink(c, "c0703a", K.lw * .8)
        fy = y1 - p["h"] * .4
        s *= .35
    elif kind == "torch":
        line(c, [(fx, y1), (fx, y0 + p["h"] * .3)], p["c2"], 8)
        fy = y0 + p["h"] * .3
        s *= .6
    hh = min(p["h"], 120) * s * fl
    ww = min(p["w"], 90) * .35 * s
    for col, k in ((p["c1"], 1.0), ("ffb33a", .7), ("fff1a8", .4)):
        c.move_to(fx - ww * k, fy)
        c.curve_to(fx - ww * k, fy - hh * k * .5, fx - ww * .2 * k + math.sin(K.t * 9) * 3, fy - hh * k * .7,
                   fx + math.sin(K.t * 7) * 4 * k, fy - hh * k)
        c.curve_to(fx + ww * .2 * k, fy - hh * k * .7, fx + ww * k, fy - hh * k * .5, fx + ww * k, fy)
        c.close_path(); src(c, col); c.fill()


# ------------------------------------------------------------------ built
@piece("wall", "built", {"pattern": ["plain", "tiles", "bricks", "panels", "stone", "cracked", "stripes"],
                         "skirting": "bool", "dado": [0, 1280], "cornice": "bool"},
       {"pattern": "plain", "skirting": True, "dado": 0, "cornice": False}, full_width=True, color="wall",
       color2="trim")
def _wall(c, p, K):
    x0, x1 = fw(K)
    top, bot = p["y"] - p["h"], p["y"]
    col = p["c1"]
    rect(c, x0, top, x1, bot, col)
    pat = p["prm"]["pattern"]
    dk = darker(col, .9)
    if pat == "stripes":
        k0 = int(math.floor(x0 / 70)) - 1
        for k in range(k0, int(x1 / 70) + 2):
            rect(c, k * 70, top, k * 70 + 30, bot, p["c2"])
    elif pat == "tiles":
        for yy in range(int(top), int(bot), 60):
            rect(c, x0, yy, x1, yy + 2, dk)
        for xx in range(int(x0) - int(x0) % 60, int(x1), 60):
            rect(c, xx, top, xx + 2, bot, dk)
    elif pat == "bricks":
        for j, yy in enumerate(range(int(top), int(bot), 34)):
            rect(c, x0, yy, x1, yy + 3, dk)
            off = 0 if j % 2 else 40
            for xx in range(int(x0) - int(x0) % 80 + off, int(x1), 80):
                rect(c, xx, yy, xx + 3, yy + 34, dk)
    elif pat == "panels":
        for xx in range(int(x0) - int(x0) % 170, int(x1), 170):
            rect(c, xx, top, xx + 4, bot, dk)
            rect(c, xx + 4, top, xx + 10, bot, mix(col, "ffffff", .25))
    elif pat == "stone":
        r = rng_for(p, K, 81)
        for yy in range(int(top), int(bot), 48):
            rect(c, x0, yy, x1, yy + 3, dk)
            xx = x0 + r.uniform(0, 60)
            while xx < x1:
                rect(c, xx, yy, xx + 3, yy + 48, dk)
                xx += r.uniform(60, 130)
    elif pat == "cracked":
        r = rng_for(p, K, 82)
        for _ in range(int((x1 - x0) / 260) + 1):
            cx, cy = r.uniform(x0, x1), r.uniform(top, bot)
            pts = [(cx, cy)]
            for _j in range(4):
                pts.append((pts[-1][0] + r.uniform(-30, 30), pts[-1][1] + r.uniform(15, 40)))
            line(c, pts, darker(col, .7), 2.5)
            ell_path(c, cx + r.uniform(-60, 60), cy + r.uniform(-40, 40), r.uniform(20, 50), r.uniform(12, 30))
            src(c, darker(col, .86)); c.fill()
    dado = float(p["prm"].get("dado") or 0)
    if top < dado < bot:
        rect(c, x0, dado, x1, dado + 12, darker(col, .93))
        rect(c, x0, dado + 12, x1, bot, p["c2"] if pat != "stripes" else mix(col, p["c2"], .5))
    if p["prm"].get("cornice"):
        rect(c, x0, top, x1, top + 8, darker(col, .8))
    if p["prm"]["skirting"]:
        rect(c, x0, bot - 10, x1, bot + 2, darker(col, .71))


@piece("floor", "built", {"surface": ["tiles", "wood", "stone", "carpet", "mud", "metal", "marble"], "lines": "bool"},
       {"surface": "tiles", "lines": True}, full_width=True, color="floor")
def _floor(c, p, K):
    x0, x1 = fw(K)
    top, bot = p["y"] - p["h"], p["y"]
    col = p["c1"]
    rect(c, x0, top, x1, bot, col)
    s = p["prm"]["surface"]
    dk = darker(col, .9 if s != "wood" else .92)
    # perspective bands: geometric spacing away from the back edge (flat bands, no ramps)
    ys, gap, y = [], 30.0, top
    while y < bot + 2000:
        y += gap
        ys.append(y)
        gap *= 1.32
    for yy in ys:
        rect(c, x0, yy, x1, yy + 3, dk)
    vx, vy = 360.0, K.horizon - 120.0
    if p["prm"]["lines"] and s in ("tiles", "stone", "marble", "metal"):
        step = 60.0 if s != "metal" else 40.0
        k0, k1 = int((x0 - 360) / step) - 6, int((x1 - 360) / step) + 6
        for k in range(k0, k1):
            xa = vx + k * step
            u = (bot + 2000 - vy) / max(1.0, top - vy)
            line(c, [(xa, top), (vx + (xa - vx) * u, bot + 2000)], dk, 3)
    if s == "carpet":
        rect(c, x0, top + 14, x1, top + 20, mix(col, K.pal["accent"], .35))
    if s == "metal":
        rect(c, x0, top, x1, top + 6, mix(col, "ffffff", .3))


@piece("ceiling", "built", {"lights": ["tube", "panel", "bulb", "none"], "cornice": "bool"},
       {"lights": "none", "cornice": True}, full_width=True, color="light", color2="wall")
def _ceiling(c, p, K):
    x0, x1 = fw(K)
    top, bot = p["y"] - p["h"], p["y"]
    col = p["c1"]
    rect(c, x0, top, x1, bot, col)
    if p["prm"]["cornice"]:
        rect(c, x0, bot, x1, bot + 8, darker(p["c2"], .8))
    li = p["prm"]["lights"]
    on = 1.0
    if has_life(p, "flicker"):
        on = flicker_level(K.t, p["x"])
    if li == "tube":
        for xx in range(int(x0) - int(x0) % 340 + 80, int(x1), 340):
            rr(c, xx, bot - 26, xx + 180, bot - 14, 6, mix("f4f7f2", col, .2 + .6 * (1 - on)), K.lw * .7)
    elif li == "panel":
        for xx in range(int(x0) - int(x0) % 300 + 60, int(x1), 300):
            rr(c, xx, bot - 22, xx + 120, bot - 8, 3, mix("fbfbf4", col, .2 + .6 * (1 - on)), K.lw * .7)
    elif li == "bulb":
        for xx in range(int(x0) - int(x0) % 400 + 200, int(x1), 400):
            line(c, [(xx, bot), (xx, bot + 50)], INK, 2)
            ell_path(c, xx, bot + 62, 12, 14); fill_ink(c, mix("fff3b0", col, .6 * (1 - on)), K.lw * .7)


def flicker_level(t, seed=0.0):
    """Tube-light flicker: mostly on, with short irregular dips (deterministic in t)."""
    k = int(t * 12) + int(seed)
    r = random.Random(k * 2654435761 % 4294967296)
    return 0.15 if r.random() < .14 else 1.0


VIEWS = {"sky": "a9d8f2", "city": "a9d8f2", "trees": "a9d8f2", "night": "1d2a4a", "tunnel": "1b2028", "none": "cfe3ee"}


@piece("window", "built", {"panes": [1, 6], "view": ["sky", "city", "trees", "night", "tunnel", "none"],
                           "curtains": ["none", "plain", "pattern"], "bars": "bool", "broken": "bool"},
       {"panes": 2, "view": "sky", "curtains": "none", "bars": False, "broken": False}, color="light", color2="trim")
def _window(c, p, K):
    x0, y0, x1, y1 = box(p)
    lw = K.lw
    frame = p["c1"]
    view = p["prm"]["view"]
    rr(c, x0, y0, x1, y1, 6, frame, lw)
    ix0, iy0, ix1, iy1 = x0 + 10, y0 + 10, x1 - 10, y1 - 10
    glass = mix(VIEWS.get(view, "cfe3ee"), K.pal["sky"] if view in ("sky", "city", "trees") else VIEWS[view], .25)
    rect(c, ix0, iy0, ix1, iy1, glass)
    c.save(); c.rectangle(ix0, iy0, ix1 - ix0, iy1 - iy0); c.clip()
    c.translate(K.offs.get("far", 0.0), 0)
    scroll = K.scroll.get(p.get("name") or "", 0.0) + K.scroll.get("*", 0.0)
    ww, hh = ix1 - ix0, iy1 - iy0
    if view == "sky":
        ell_path(c, ix0 + ww * .68, iy0 + hh * .2, ww * .14, ww * .14); src(c, "fff1c2"); c.fill()
        sw = math.sin(K.t * 1.7 + p["x"]) * .05
        c.save(); c.translate(ix1, iy0 + hh * .55); c.rotate(sw)
        line(c, [(0, 0), (-ww * .45, -8), (-ww * .8, 20)], "5c7a3a", 6)
        for i in range(4):
            ell_path(c, -ww * .15 - i * ww * .19, -8 + (i % 2) * 14, 18, 10)
            src(c, K.pal["foliage"] if i % 2 else mix(K.pal["foliage"], "ffffff", .15)); c.fill()
        c.restore()
    elif view == "city":
        for j in range(-2, 8):
            bx = ix0 + j * ww * .28 + (scroll % (ww * .28 * 4)) * 0
            bh = hh * (.25 + .35 * ((j * 37) % 7) / 7)
            rect(c, bx, iy1 - bh, bx + ww * .22, iy1, mix("9fb2c4", glass, .3))
    elif view == "trees":
        for j in range(4):
            ell_path(c, ix0 + ww * (.15 + j * .25), iy1 - hh * .25, ww * .2, hh * .22)
            src(c, mix(K.pal["foliage"], glass, .2)); c.fill()
    elif view == "night":
        ell_path(c, ix0 + ww * .7, iy0 + hh * .22, ww * .12, ww * .12); src(c, "e8eef8"); c.fill()
        r = rng_for(p, K, 91)
        for _ in range(8):
            ell_path(c, ix0 + r.random() * ww, iy0 + r.random() * hh * .7, 1.5, 1.5); src(c, "e8eef8"); c.fill()
    elif view == "tunnel":
        per = 260.0
        off = (scroll % per)
        for j in range(-2, int(ww / per) + 3):
            lx = ix0 + j * per - off
            rect(c, lx, iy0 + hh * .45, lx + 70, iy0 + hh * .5, "e8c45a")
            rect(c, lx + 120, iy0, lx + 132, iy1, mix("2c333d", glass, .3))
    c.restore()
    n = int(p["prm"]["panes"])
    if n >= 2:
        cols = 2 if n in (2, 4, 6) else 1 if n == 1 else 3
        rows = max(1, n // cols)
        for k in range(1, cols):
            xx = ix0 + ww * k / cols
            rect(c, xx - 4, iy0, xx + 4, iy1, frame)
        for k in range(1, rows):
            yy = iy0 + hh * k / rows
            rect(c, ix0, yy - 4, ix1, yy + 4, frame)
    if p["prm"]["bars"]:
        for k in range(1, 6):
            xx = ix0 + ww * k / 6
            line(c, [(xx, iy0), (xx, iy1)], darker(p["c2"], .6), 4)
    if p["prm"]["broken"]:
        line(c, [(ix0 + ww * .3, iy0), (ix0 + ww * .45, iy0 + hh * .3), (ix0 + ww * .35, iy0 + hh * .55),
                 (ix0 + ww * .55, iy1)], INK, 2)
        poly_path(c, [(ix0 + ww * .55, iy0), (ix1, iy0), (ix1, iy0 + hh * .25)]); src(c, darker(glass, .6)); c.fill()
    cur = p["prm"]["curtains"]
    if cur != "none":
        s = sway(p, K, 5.0)
        ccol = K.pal["accent"]
        for side in (-1, 1):
            xc = p["x"] + side * (p["w"] / 2 + 6)
            poly_path(c, [(xc - 24, y0 - 16), (xc + 24, y0 - 16), (xc + 18 + side * 8 + s, y1 + 24),
                          (xc - 18 + side * 8 + s, y1 + 24)]); fill_ink(c, ccol, lw)
            line(c, [(xc - 4, y0 - 8), (xc - 2 + side * 6 + s * .7, y1 + 14)], darker(ccol, .82), 3)
            if cur == "pattern":
                for q in range(5):
                    ell_path(c, xc + side * 4, y0 + 20 + q * (y1 - y0) / 5, 4, 4); src(c, mix("fff1d6", ccol, .2)); c.fill()
        rr(c, x0 - 36, y0 - 24, x1 + 36, y0 - 14, 4, p["c2"], lw)


@piece("door", "built", {"style": ["wood", "metal", "glass", "sliding", "gate", "curtain"], "open": [0, 1],
                         "garland": "bool"},
       {"style": "wood", "open": 0.0, "garland": False}, color="wood", color2="trim")
def _door(c, p, K):
    x0, y0, x1, y1 = box(p)
    lw = K.lw
    st = p["prm"]["style"]
    op = float(p["prm"]["open"])
    if has_life(p, "sway") and st != "sliding":
        # an ajar door creaks in the draught (a shut door stays shut): it swings open a little and back
        op = min(1.0, op * (1.0 + .9 * (.5 + .5 * math.sin(K.t * 1.7 + p["x"] * .01))))
    col = p["c1"]
    rr(c, x0 - 10, y0 - 10, x1 + 10, y1 + 1, 4, darker(col, .9) if st != "sliding" else p["c2"], lw)
    inside = "2a2630"
    rect(c, x0, y0, x1, y1, inside)
    rect(c, x0, y1 - (y1 - y0) * .13, x1, y1, "3a3540")
    w = x1 - x0
    if st == "sliding":
        g = w * .5 * op
        for side in (-1, 1):
            a, b = (x0, p["x"] - g) if side < 0 else (p["x"] + g, x1)
            if b - a > 2:
                rr(c, a, y0, b, y1, 3, col, lw)
                rect(c, a + (b - a) * .18, y0 + (y1 - y0) * .1, b - (b - a) * .18, y0 + (y1 - y0) * .45, mix(K.pal["sky"], "1b2028", .5))
        return
    if st == "gate":
        for k in range(9):
            xx = x0 + w * (k + .5) / 9
            line(c, [(xx, y1), (xx, y0)], col, 5)
            poly_path(c, [(xx - 5, y0), (xx, y0 - 12), (xx + 5, y0)]); src(c, col); c.fill()
        line(c, [(x0, y0 + 20), (x1, y0 + 20)], col, 6)
        line(c, [(x0, y1 - 40), (x1, y1 - 40)], col, 6)
        return
    if st == "curtain":
        s = sway(p, K, 4.0, 1.1)
        cw_ = w * (.4 + .5 * (1 - op))
        poly_path(c, [(x0, y0), (x0 + cw_, y0), (x0 + cw_ * .75 + s, y1), (x0, y1)]); fill_ink(c, K.pal["accent"], lw)
        for q in range(5):
            ell_path(c, x0 + 12 + q * 2, y0 + 40 + q * (y1 - y0) / 5.5, 4, 4); src(c, mix("fff1d6", K.pal["accent"], .2)); c.fill()
    else:
        leaf = w * (1 - op * .7)
        fcol = mix(K.pal["sky"], "ffffff", .3) if st == "glass" else col
        if op > .02:
            poly_path(c, [(x1, y0), (x1 + 46 * op, y0 - 18 * op), (x1 + 46 * op, y1 + 8 * op), (x1, y1)])
            fill_ink(c, fcol, lw)
        else:
            rr(c, x0, y0, x0 + leaf, y1, 3, fcol, lw)
            if st == "wood":
                for yy in (y0 + (y1 - y0) * .1, y0 + (y1 - y0) * .55):
                    rr(c, x0 + w * .15, yy, x1 - w * .15, yy + (y1 - y0) * .33, 3, darker(col, .9), lw * .6)
            if st == "metal":
                for k in range(6):
                    ell_path(c, x0 + 10, y0 + 30 + k * (y1 - y0) / 6, 2.5, 2.5); src(c, INK); c.fill()
            ell_path(c, x0 + leaf - 18, y0 + (y1 - y0) * .52, 5, 5); fill_ink(c, "d8c06a", lw * .6)
    if p["prm"].get("garland"):
        for q in range(11):
            u = q / 10
            ell_path(c, x0 - 6 + (w + 12) * u, y0 - 4 + 16 * math.sin(math.pi * u), 7, 7)
            src(c, "f39a1e" if q % 2 else mix("f39a1e", "e24a2a", .35)); c.fill()


@piece("arch", "built", {}, {}, color="trim", color2="wall")
def _arch(c, p, K):
    x0, y0, x1, y1 = box(p)
    w = x1 - x0
    t = w * .14
    c.move_to(x0, y1); c.line_to(x0, y0 + w / 2); c.arc(p["x"], y0 + w / 2, w / 2, math.pi, 2 * math.pi)
    c.line_to(x1, y1); c.line_to(x1 - t, y1); c.line_to(x1 - t, y0 + w / 2)
    c.arc_negative(p["x"], y0 + w / 2, w / 2 - t, 2 * math.pi, math.pi); c.line_to(x0 + t, y1); c.close_path()
    fill_ink(c, p["c1"], K.lw)


@piece("pillar", "built", {"style": ["round", "square", "carved"]}, {"style": "round"}, color="trim")
def _pillar(c, p, K):
    x0, y0, x1, y1 = box(p)
    col = p["c1"]
    w = x1 - x0
    rr(c, x0 + w * .1, y0 + 14, x1 - w * .1, y1 - 14, 2 if p["prm"]["style"] != "round" else w * .1, col, K.lw)
    rr(c, x0, y0, x1, y0 + 16, 3, darker(col, .92), K.lw)
    rr(c, x0, y1 - 16, x1, y1, 3, darker(col, .92), K.lw)
    if p["prm"]["style"] == "round":
        rect(c, x1 - w * .32, y0 + 18, x1 - w * .2, y1 - 18, darker(col, .88))
    if p["prm"]["style"] == "carved":
        for k in range(1, 5):
            yy = y0 + (y1 - y0) * k / 5
            rr(c, x0 + w * .05, yy - 6, x1 - w * .05, yy + 6, 3, darker(col, .9), K.lw * .7)


@piece("stairs", "built", {"steps": [3, 20]}, {"steps": 6}, color="trim")
def _stairs(c, p, K):
    x0, y0, x1, y1 = box(p)
    n = int(p["prm"]["steps"])
    hh = (y1 - y0) / n
    for k in range(n):
        inset = (x1 - x0) * .04 * k
        rr(c, x0 + inset, y1 - (k + 1) * hh, x1 - inset, y1 - k * hh, 2, mix(p["c1"], "ffffff", .04 * (k % 2)), K.lw * .8)


@piece("railing", "built", {}, {}, color="metal")
def _railing(c, p, K):
    x0, y0, x1, y1 = box(p)
    line(c, [(x0, y0 + 4), (x1, y0 + 4)], p["c1"], 8)
    for xx in range(int(x0), int(x1) + 1, 26):
        line(c, [(xx, y0 + 4), (xx, y1)], p["c1"], 4)
    line(c, [(x0, y1 - 6), (x1, y1 - 6)], p["c1"], 5)


@piece("fence", "built", {"style": ["wood", "bamboo", "iron", "wire"]}, {"style": "wood"}, color="wood")
def _fence(c, p, K):
    x0, y0, x1, y1 = box(p)
    st = p["prm"]["style"]
    col = p["c1"]
    if st == "wire":
        for xx in range(int(x0), int(x1) + 1, 120):
            line(c, [(xx, y1), (xx, y0)], darker(col, .8), 6)
        for k in range(4):
            yy = y0 + 10 + k * (y1 - y0 - 20) / 3
            line(c, [(x0, yy), (x1, yy + 4)], "6b6f77", 2)
        return
    step = 30 if st != "iron" else 22
    for xx in range(int(x0), int(x1) + 1, step):
        if st == "wood":
            poly_path(c, [(xx - 10, y1), (xx - 10, y0 + 10), (xx, y0), (xx + 10, y0 + 10), (xx + 10, y1)])
            fill_ink(c, col, K.lw * .8)
        elif st == "bamboo":
            rr(c, xx - 7, y0, xx + 7, y1, 6, mix(col, "c9b25a", .6), K.lw * .7)
            line(c, [(xx - 6, (y0 + y1) / 2), (xx + 6, (y0 + y1) / 2)], darker(mix(col, "c9b25a", .6), .8), 2)
        else:
            line(c, [(xx, y1), (xx, y0 + 8)], "3a3d44", 4)
            poly_path(c, [(xx - 5, y0 + 10), (xx, y0), (xx + 5, y0 + 10)]); src(c, "3a3d44"); c.fill()
    if st != "iron":
        for yy in (y0 + (y1 - y0) * .3, y0 + (y1 - y0) * .72):
            rr(c, x0, yy - 5, x1, yy + 5, 3, darker(col, .9), K.lw * .7)
    else:
        line(c, [(x0, y0 + 14), (x1, y0 + 14)], "3a3d44", 4)


def _roof_shape(c, x0, y0, x1, y1, style, col, lw):
    poly_path(c, [(x0 - 12, y1), ((x0 + x1) / 2, y0), (x1 + 12, y1)])
    fill_ink(c, col, lw)
    if style == "tile":
        for k in range(1, 5):
            u = k / 5
            line(c, [(x0 - 12 + ((x0 + x1) / 2 - x0 + 12) * (1 - u), y0 + (y1 - y0) * u),
                     (x1 + 12 - (x1 + 12 - (x0 + x1) / 2) * (1 - u), y0 + (y1 - y0) * u)], darker(col, .8), 2)
    elif style == "tin":
        for xx in range(int(x0), int(x1), 16):
            line(c, [((x0 + x1) / 2 + (xx - (x0 + x1) / 2) * .1, y0 + 4), (xx, y1)], darker(col, .85), 2)
    else:
        for xx in range(int(x0), int(x1), 9):
            line(c, [((x0 + x1) / 2, y0 + 6), (xx, y1 + 6)], darker(col, .8), 1.5)


@piece("roof", "built", {"style": ["tile", "tin", "thatch"]}, {"style": "tile"}, color="accent")
def _roof(c, p, K):
    x0, y0, x1, y1 = box(p)
    col = {"tin": mix(p["c1"], "9aa3ad", .6), "thatch": mix(p["c1"], "c9a25a", .7)}.get(p["prm"]["style"], p["c1"])
    _roof_shape(c, x0, y0, x1, y1, p["prm"]["style"], col, K.lw)


@piece("hut", "built", {"style": ["tile", "tin", "thatch"]}, {"style": "thatch"}, color="wall", color2="wood")
def _hut(c, p, K):
    x0, y0, x1, y1 = box(p)
    h = y1 - y0
    rr(c, x0 + 10, y0 + h * .42, x1 - 10, y1, 3, mix(p["c1"], "d7b98a", .4), K.lw)
    rr(c, p["x"] - (x1 - x0) * .12, y0 + h * .62, p["x"] + (x1 - x0) * .12, y1, 3, "3a2c26", K.lw)
    col = {"tin": "9aa3ad", "tile": K.pal["accent"]}.get(p["prm"]["style"], "c9a25a")
    _roof_shape(c, x0, y0, x1, y0 + h * .45, p["prm"]["style"], col, K.lw)


@piece("building", "built", {"floors": [1, 12], "lit": [0, 1], "style": ["house", "shop", "office", "haveli", "tower"]},
       {"floors": 3, "lit": 0.3, "style": "house"}, color="wall", color2="trim")
def _building(c, p, K):
    x0, y0, x1, y1 = box(p)
    st = p["prm"]["style"]
    n = max(1, int(p["prm"]["floors"]))
    col = p["c1"]
    rr(c, x0, y0, x1, y1, 2, col, K.lw)
    fh = (y1 - y0) / n
    r = rng_for(p, K, 101)
    lit = float(p["prm"]["lit"])
    cols = max(1, int((x1 - x0) / (70 if st != "office" else 46)))
    for f in range(n):
        fy0 = y0 + f * fh
        if st == "shop" and f == n - 1:
            rr(c, x0 + 8, fy0 + fh * .22, x1 - 8, y1 - 2, 2, mix("9aa3ad", col, .3), K.lw * .7)
            for k in range(1, 8):
                line(c, [(x0 + 10, fy0 + fh * .22 + k * fh * .1), (x1 - 10, fy0 + fh * .22 + k * fh * .1)], darker("9aa3ad", .85), 1.5)
            rr(c, x0 + 4, fy0 + 4, x1 - 4, fy0 + fh * .2, 2, K.pal["accent"], K.lw * .7)
            continue
        if st == "haveli" and f == 0:
            for k in range(cols):
                cx = x0 + (k + .5) * (x1 - x0) / cols
                c.move_to(cx - 18, fy0 + fh * .85); c.line_to(cx - 18, fy0 + fh * .45); c.arc(cx, fy0 + fh * .45, 18, math.pi, 0)
                c.line_to(cx + 18, fy0 + fh * .85); c.close_path(); fill_ink(c, darker(col, .7), K.lw * .7)
            continue
        for k in range(cols):
            wx = x0 + (k + .5) * (x1 - x0) / cols
            on = r.random() < lit
            if has_life(p, "blink") and on and r.random() < .3:
                on = int(K.t * 1.3 + k + f) % 3 != 0
            wcol = "ffe08a" if on else mix(darker(col, .6), K.pal["sky"], .2)
            ww_ = (x1 - x0) / cols * (.55 if st != "office" else .8)
            rect(c, wx - ww_ / 2, fy0 + fh * .25, wx + ww_ / 2, fy0 + fh * .78, wcol)
        if st in ("house", "haveli") and f < n - 1:
            rect(c, x0, fy0 + fh - 4, x1, fy0 + fh + 2, darker(col, .85))
    if st == "house":
        rect(c, x0 - 6, y0 - 10, x1 + 6, y0, darker(col, .85))


@piece("stall", "built", {"kind": ["chai", "fruit", "paan", "snacks", "generic"], "steam": "bool"},
       {"kind": "chai", "steam": True}, color="wood", color2="accent")
def _stall(c, p, K):
    x0, y0, x1, y1 = box(p)
    w, h = x1 - x0, y1 - y0
    lw = K.lw
    # posts and the striped awning
    for xx in (x0 + 8, x1 - 8):
        line(c, [(xx, y1), (xx, y0 + h * .12)], darker(p["c1"], .8), 7)
    poly_path(c, [(x0 - 16, y0 + h * .22), (x0, y0), (x1, y0), (x1 + 16, y0 + h * .22)]); fill_ink(c, p["c2"], lw)
    for k in range(6):
        u0, u1 = k / 6, (k + .5) / 6
        poly_path(c, [(x0 - 16 + (w + 32) * u0, y0 + h * .22), (x0 + w * u0, y0), (x0 + w * u1, y0),
                      (x0 - 16 + (w + 32) * u1, y0 + h * .22)]); src(c, mix(p["c2"], "ffffff", .65)); c.fill()
    for k in range(7):
        cx = x0 - 16 + (w + 32) * (k + .5) / 7
        c.arc(cx, y0 + h * .22, (w + 32) / 14, 0, math.pi); src(c, p["c2"]); c.fill()
    # counter
    rr(c, x0, y0 + h * .58, x1, y1, 3, p["c1"], lw)
    rr(c, x0 - 6, y0 + h * .55, x1 + 6, y0 + h * .6, 2, darker(p["c1"], .85), lw)
    kind = p["prm"]["kind"]
    ty = y0 + h * .55
    if kind == "chai":
        sx = x0 + w * .25
        rr(c, sx - 26, ty - 14, sx + 26, ty, 3, "4a4d55", lw * .8)                                   # stove
        c.move_to(sx - 22, ty - 14); c.curve_to(sx - 26, ty - 50, sx + 26, ty - 50, sx + 22, ty - 14); c.close_path()
        fill_ink(c, "c9ccd2", lw * .8)                                                                # kettle
        line(c, [(sx + 18, ty - 30), (sx + 40, ty - 44)], "c9ccd2", 6)
        for k in range(5):
            gx = x0 + w * .55 + k * 16
            rr(c, gx - 5, ty - 18, gx + 5, ty, 2, mix("f4e2c0", "c8843c", .5 if k % 2 else .2), lw * .5)
        if p["prm"]["steam"] or has_life(p, "steam"):
            _steam(c, sx + 40, ty - 48, K.t, 3, mix("ffffff", K.pal["wall"], .2))
    elif kind == "fruit":
        r = rng_for(p, K, 111)
        for k in range(14):
            fx = x0 + 20 + r.random() * (w - 40)
            ell_path(c, fx, ty - 8 - r.random() * 10, 9, 8)
            fill_ink(c, ("f2b33a", "e8483a", "7daa4e", "f28c28")[k % 4], lw * .5)
    elif kind == "paan":
        for k in range(4):
            ell_path(c, x0 + w * (.2 + k * .2), ty - 8, 16, 8, .3); fill_ink(c, "5f9a45", lw * .6)
    else:
        for k in range(4):
            jx = x0 + w * (.18 + k * .21)
            rr(c, jx - 12, ty - 34, jx + 12, ty, 5, mix("e6f2f5", ("f2b33a", "e8483a", "7daa4e", "f28c28")[k], .45), lw * .7)


def _steam(c, x, y, t, n, col):
    for k in range(n):
        ph = (t * .6 + k / n) % 1.0
        yy = y - ph * 70
        xx = x + math.sin(ph * 6 + k) * 8
        ell_path(c, xx, yy, 8 + ph * 10, 6 + ph * 8); src(c, col, (1 - ph) * .85); c.fill()


@piece("shrine", "built", {}, {}, color="light", color2="accent")
def _shrine(c, p, K):
    x0, y0, x1, y1 = box(p)
    w, h = x1 - x0, y1 - y0
    rr(c, x0, y0 + h * .55, x1, y1, 2, p["c1"], K.lw)
    rr(c, x0 + w * .12, y0 + h * .3, x1 - w * .12, y0 + h * .58, 2, p["c1"], K.lw)
    smooth_path(c, [(x0 + w * .2, y0 + h * .32), (p["x"] - w * .1, y0 + h * .1), (p["x"], y0), (p["x"] + w * .1, y0 + h * .1),
                    (x1 - w * .2, y0 + h * .32)])
    fill_ink(c, mix(p["c1"], p["c2"], .3), K.lw)
    c.move_to(p["x"] - w * .12, y1); c.line_to(p["x"] - w * .12, y0 + h * .72); c.arc(p["x"], y0 + h * .72, w * .12, math.pi, 0)
    c.line_to(p["x"] + w * .12, y1); c.close_path(); fill_ink(c, "3a2630", K.lw)
    line(c, [(p["x"], y0), (p["x"], y0 - h * .16)], INK, 2)
    s = math.sin(K.t * 3) * 3 if has_life(p, "sway") else 0
    poly_path(c, [(p["x"], y0 - h * .16), (p["x"] + 22 + s, y0 - h * .13), (p["x"], y0 - h * .09)]); src(c, p["c2"]); c.fill()


@piece("well", "built", {}, {}, color="metal", color2="wood")
def _well(c, p, K):
    x0, y0, x1, y1 = box(p)
    h = y1 - y0
    rr(c, x0, y0 + h * .5, x1, y1, 6, p["c1"], K.lw)
    ell_path(c, p["x"], y0 + h * .5, (x1 - x0) / 2, h * .08); fill_ink(c, darker(p["c1"], .6), K.lw)
    for xx in (x0 + 8, x1 - 8):
        line(c, [(xx, y0 + h * .5), (xx, y0)], p["c2"], 7)
    line(c, [(x0 + 4, y0 + 4), (x1 - 4, y0 + 4)], p["c2"], 7)
    line(c, [(p["x"], y0 + 6), (p["x"], y0 + h * .35)], INK, 1.5)
    rr(c, p["x"] - 9, y0 + h * .35, p["x"] + 9, y0 + h * .45, 3, "c9a23a", K.lw * .6)


def _board_text_lines(p):
    return lines_of(p["prm"].get("text"))


@piece("sign", "built", {"text": "text24", "shape": ["rect", "round", "arrow"]}, {"text": "", "shape": "rect"},
       color="accent", color2="light")
def _sign(c, p, K):
    _signlike(c, p, K, post=False)


@piece("poster", "built", {"text": "text24", "shape": ["rect", "round", "arrow"],
                           "art": ["none", "picture", "planets", "abstract"]},
       {"text": "", "shape": "rect", "art": "picture"}, color="main", color2="light")
def _poster(c, p, K):
    x0, y0, x1, y1 = box(p)
    lw = K.lw
    art = p["prm"].get("art", "picture")
    if art == "planets":
        rr(c, x0, y0, x1, y1, 4, mix("23305a", K.pal["wall"], .1), lw)
        h = y1 - y0
        ell_path(c, x0 + 14, y0 + h / 2, 30, 60); src(c, "ffcf4a"); c.fill()
        for j, (r_, col) in enumerate(((6, "c9c3b8"), (9, "e8b067"), (10, "5aa0e0"), (7, "d0684a"), (16, "e2b98a"),
                                       (14, "e8d39a"))):
            px_ = x0 + 56 + j * (x1 - x0 - 70) / 6
            ell_path(c, px_, y0 + h / 2 + (j % 2) * 14 - 7, r_, r_); src(c, col); c.fill()
        return
    _signlike(c, p, K, post=False, poster=True)


def _signlike(c, p, K, post=False, poster=False):
    x0, y0, x1, y1 = box(p)
    lw = K.lw
    shape = p["prm"].get("shape", "rect")
    col, tcol = p["c1"], p["c2"]
    txt = " ".join(lines_of(p["prm"].get("text")))
    if has_life(p, "blink") and int(K.t * 2) % 2:
        col = darker(col, .7)
    if shape == "round":
        ell_path(c, p["x"], (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2); fill_ink(c, col, lw)
    elif shape == "arrow":
        poly_path(c, [(x0, y0), (x1 - (y1 - y0) * .5, y0), (x1, (y0 + y1) / 2), (x1 - (y1 - y0) * .5, y1), (x0, y1)])
        fill_ink(c, col, lw)
    else:
        rr(c, x0, y0, x1, y1, 4, col, lw)
    if poster:
        ih = (y1 - y0) * (.55 if txt else .8)
        rr(c, x0 + 8, y0 + 8, x1 - 8, y0 + 8 + ih, 3, mix(tcol, col, .3), 0)
        ell_path(c, (x0 + x1) / 2, y0 + 8 + ih * .5, min(x1 - x0, ih) * .22, min(x1 - x0, ih) * .22)
        src(c, mix(K.pal["accent"], tcol, .3)); c.fill()
        if txt:
            text(c, txt, (x0 + x1) / 2, (y0 + 8 + ih + y1) / 2, (x1 - x0) * .86, (y1 - y0 - ih - 8) * .8, tcol)
        return
    if txt:
        text(c, txt, (x0 + x1) / 2 - (8 if shape == "arrow" else 0), (y0 + y1) / 2, (x1 - x0) * .82, (y1 - y0) * .7, tcol)


@piece("board", "built", {"kind": ["black", "white", "notice"], "text": "text60", "scribbles": "bool"},
       {"kind": "black", "text": "", "scribbles": True}, color="dark", color2="wood")
def _board(c, p, K):
    x0, y0, x1, y1 = box(p)
    lw = K.lw
    kind = p["prm"]["kind"]
    bw, bh = x1 - x0, y1 - y0
    if kind == "notice":
        rr(c, x0 - 8, y0 - 8, x1 + 8, y1 + 8, 6, p["c2"], lw)
        rect(c, x0, y0, x1, y1, "d9b27c")
        chits = [(.06, .08, .32, .39, "fff4c8", -.05), (.43, .06, .47, .36, "ffffff", .03),
                 (.09, .53, .37, .37, "cfe8ff", .04), (.53, .48, .38, .44, "ffd6d6", -.04)]
        for u, v, cw_, ch_, col, rot in chits:
            cw_, ch_ = cw_ * bw, ch_ * bh
            c.save(); c.translate(x0 + u * bw + cw_ / 2, y0 + v * bh + ch_ / 2); c.rotate(rot)
            c.rectangle(-cw_ / 2, -ch_ / 2, cw_, ch_); fill_ink(c, col, lw * .6)
            for r_ in range(3):
                line(c, [(-cw_ / 2 + 8, -ch_ / 2 + 16 + r_ * 14), (cw_ / 2 - 10 - (r_ % 2) * 12, -ch_ / 2 + 16 + r_ * 14)],
                     mix("6c6a70", col, .3), 2)
            ell_path(c, 0, -ch_ / 2 + 4, 4, 4); src(c, K.pal["accent"]); c.fill()
            c.restore()
        txt = _board_text_lines(p)
        if txt:
            text(c, txt[0], (x0 + x1) / 2, y0 - 22, bw, 26, INK, size=20)
        return
    board = p["c1"] if kind == "black" else "f4f6f2"
    chalk_c = "efebdc" if kind == "black" else "2a3a6a"
    rr(c, x0 - 12, y0 - 12, x1 + 12, y1 + 12, 8, p["c2"], lw)
    rect(c, x0, y0, x1, y1, board)
    chalk = mix(chalk_c, board, .12)
    faint = mix(chalk_c, board, .45)
    lines_ = _board_text_lines(p) + [""] * 3
    font = "Chalkboard SE" if kind == "black" else "Marker Felt"
    sx, sy = bw / 470.0, bh / 300.0
    k = min(sx, sy)

    def _t(s, x, y, size, col):
        if not s:
            return
        c.select_font_face(font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL)
        c.set_font_size(size * k)
        e = c.text_extents(s)
        if x + e.width > x1 - 8:
            c.set_font_size(size * k * max(.3, (x1 - 8 - x) / max(1.0, e.width)))
        c.move_to(x, y); src(c, col); c.show_text(s)
    _t(lines_[0], x0 + 26 * sx, y0 + 58 * sy, 40, chalk)
    _t(lines_[1], x0 + 255 * sx, y0 + 118 * sy, 26, faint)
    if p["prm"]["scribbles"]:
        gx, gy = x0 + 30 * sx, y0 + 260 * sy
        line(c, [(gx, gy - 140 * sy), (gx, gy), (gx + 200 * sx, gy)], chalk, 3.5)
        pts = [(gx + (8 + i * 9.5) * sx, gy - (30 + 70 * (.5 + .5 * math.sin(i * .33 - .8))) * sy) for i in range(20)]
        line(c, pts, chalk, 3.5)
        line(c, [(gx + 40 * sx, y0 + 86 * sy), (gx + 170 * sx, y0 + 86 * sy)], faint, 3)
        line(c, [(x0 + 270 * sx, y0 + 250 * sy), (x0 + 330 * sx, y0 + 150 * sy), (x0 + 390 * sx, y0 + 250 * sy),
                 (x0 + 270 * sx, y0 + 250 * sy)], faint, 3)
        cx, cy = x0 + 425 * sx, y0 + 190 * sy
        c.new_sub_path(); c.arc(cx, cy, 24 * k, 0, TAU); src(c, chalk); c.set_line_width(3); c.stroke()
        line(c, [(cx - 11 * k, cy - 6 * k), (cx - 5 * k, cy - 6 * k)], chalk, 3)
        line(c, [(cx + 5 * k, cy - 6 * k), (cx + 11 * k, cy - 6 * k)], chalk, 3)
        curve(c, (cx - 12 * k, cy + 7 * k), (cx, cy + 17 * k), (cx + 12 * k, cy + 7 * k), chalk, 3)
    if lines_[2]:
        warn = mix("ffd9d0" if kind == "black" else "c8343a", board, .1)
        _t(lines_[2], x0 + 290 * sx, y0 + 285 * sy, 22, warn)
        line(c, [(x0 + 290 * sx, y0 + 291 * sy), (x0 + 450 * sx, y0 + 293 * sy)], mix(warn, board, .25), 2.5)
    rr(c, x0 - 4, y1, x1 + 4, y1 + 12, 3, darker(p["c2"], .85), lw)
    rect(c, x0 + 60 * sx, y1 - 6, x0 + 60 * sx + 26, y1 + 1, "efebdc")


@piece("display", "built", {"text": "text40", "scroll": "bool"}, {"text": "", "scroll": True}, color="dark",
       color2="accent")
def _display(c, p, K):
    x0, y0, x1, y1 = box(p)
    rr(c, x0, y0, x1, y1, 4, p["c1"], K.lw)
    txt = " ".join(lines_of(p["prm"]["text"])) or "..."
    c.save(); c.rectangle(x0 + 6, y0 + 4, x1 - x0 - 12, y1 - y0 - 8); c.clip()
    c.select_font_face("Menlo", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    fs = (y1 - y0) * .62
    c.set_font_size(fs)
    e = c.text_extents(txt)
    col = mix(p["c2"], "ffb02e", .5)
    fits = e.x_advance <= (x1 - x0) - 16
    if p["prm"]["scroll"] and not fits:
        # a marquee only when the text is longer than the board; a text that fits stays readable in the middle
        span = e.width + (x1 - x0)
        xx = x1 - ((K.t * 60.0) % span)
    else:
        xx = (x0 + x1) / 2 - e.x_advance / 2
    if has_life(p, "blink") and fits and int(K.t * 2.5) % 3 == 2:
        col = mix(col, p["c1"], .7)              # blink: the LEDs dim every 1.2 s (the text stays where it is)
    c.move_to(xx, (y0 + y1) / 2 + fs * .36); src(c, col); c.show_text(txt)
    c.restore()


@piece("map", "built", {"kind": ["route", "city", "world"]}, {"kind": "route"}, color="light", color2="accent")
def _map(c, p, K):
    x0, y0, x1, y1 = box(p)
    rr(c, x0, y0, x1, y1, 4, p["c1"], K.lw)
    kind = p["prm"]["kind"]
    if kind == "route":
        yy = (y0 + y1) / 2
        cols = ("e8483a", "f2b33a", "2f7fd6")
        for j, col in enumerate(cols):
            ly = yy + (j - 1) * (y1 - y0) * .22
            line(c, [(x0 + 12, ly), (x1 - 12, ly + (j - 1) * 6)], col, 4)
            for k in range(5):
                ell_path(c, x0 + 16 + k * (x1 - x0 - 32) / 4, ly + (j - 1) * 6 * k / 4, 4, 4); fill_ink(c, "ffffff", 1.5)
    elif kind == "city":
        for k in range(1, 5):
            line(c, [(x0 + (x1 - x0) * k / 5, y0 + 4), (x0 + (x1 - x0) * k / 5, y1 - 4)], darker(p["c1"], .8), 2)
            line(c, [(x0 + 4, y0 + (y1 - y0) * k / 5), (x1 - 4, y0 + (y1 - y0) * k / 5)], darker(p["c1"], .8), 2)
        ell_path(c, x0 + (x1 - x0) * .6, y0 + (y1 - y0) * .4, 6, 6); src(c, p["c2"]); c.fill()
    else:
        for (u, v, a, b) in ((.25, .4, .14, .16), (.55, .35, .12, .2), (.75, .55, .1, .1), (.35, .7, .08, .12)):
            ell_path(c, x0 + (x1 - x0) * u, y0 + (y1 - y0) * v, (x1 - x0) * a, (y1 - y0) * b); src(c, "7daa4e"); c.fill()


# ------------------------------------------------------------------ furniture
@piece("bench", "furniture", {"back": "bool"}, {"back": True}, seat=True, color="wood")
def _bench(c, p, K):
    x0, y0, x1, y1 = box(p)
    h = y1 - y0
    col = p["c1"]
    sy = y0 + h * (.45 if p["prm"].get("back") else .0)
    if p["prm"].get("back"):
        for k in range(2):
            rr(c, x0 + 6, y0 + k * h * .16, x1 - 6, y0 + k * h * .16 + h * .1, 3, col, K.lw)
    rr(c, x0, sy, x1, sy + h * .12, 3, col, K.lw)
    for xx in (x0 + 14, x1 - 24):
        rr(c, xx, sy + h * .12, xx + 10, y1, 2, darker(col, .8), K.lw * .8)


@piece("sofa", "furniture", {}, {}, seat=True, color="main", color2="accent")
def _sofa(c, p, K):
    x0, y0, x1, y1 = box(p)
    w, h = x1 - x0, y1 - y0
    col = p["c1"]
    lw = K.lw
    rr(c, x0 + 18, y0, x1 - 18, y0 + h * .52, 28, darker(col, .86), lw)
    rr(c, x0, y0 + h * .38, x1, y1 - 4, 22, col, lw)
    hw = (w - 86) / 2
    rr(c, x0 + 36, y0 + h * .33, x0 + 36 + hw, y0 + h * .55, 14, mix(col, "ffffff", .12), lw)
    rr(c, x0 + 50 + hw, y0 + h * .33, x0 + 50 + 2 * hw, y0 + h * .55, 14, mix(col, "ffffff", .12), lw)
    rr(c, x0 + 58, y0 + h * .12, x0 + 128, y0 + h * .44, 16, mix(p["c2"], "f0b44a", .6), lw)
    rr(c, x1 - 128, y0 + h * .14, x1 - 62, y0 + h * .44, 16, p["c2"], lw)
    for lx in (x0 + 24, x1 - 36):
        rect(c, lx, y1 - 4, lx + 12, y1 + 4, INK)


@piece("chair", "furniture", {"style": ["plastic", "wooden", "stool", "office"]}, {"style": "wooden"}, seat=True,
       color="wood")
def _chair(c, p, K):
    x0, y0, x1, y1 = box(p)
    w, h = x1 - x0, y1 - y0
    st = p["prm"]["style"]
    col = {"plastic": "d8473f", "office": "3a3d44"}.get(st, p["c1"])
    lw = K.lw
    seat_y = y0 + h * (.0 if st == "stool" else .5)
    if st == "office":
        rr(c, x0 + w * .15, y0, x1 - w * .15, y0 + h * .48, 10, col, lw)
        rr(c, x0, seat_y, x1, seat_y + h * .1, 6, col, lw)
        line(c, [(p["x"], seat_y + h * .1), (p["x"], y1 - h * .1)], "6b6f77", 6)
        line(c, [(x0 + 6, y1 - 4), (x1 - 6, y1 - 4)], "6b6f77", 5)
        return
    if st != "stool":
        rr(c, x1 - w * .2, y0, x1 - w * .05, seat_y, 4, darker(col, .9), lw)
        rr(c, x0 + w * .1, y0 + 4, x1 - w * .05, y0 + h * .18, 6, col, lw)
    rr(c, x0, seat_y, x1, seat_y + h * .1, 5, col, lw)
    for lx in (x0 + 6, x1 - 16):
        rr(c, lx, seat_y + h * .1, lx + 10, y1, 3, darker(col, .82), lw * .8)


@piece("seat_row", "furniture", {"count": [2, 8], "style": ["metro", "bus", "waiting"]},
       {"count": 4, "style": "metro"}, seat=True, color="trim", color2="metal")
def _seat_row(c, p, K):
    x0, y0, x1, y1 = box(p)
    n = int(p["prm"]["count"])
    st = p["prm"]["style"]
    w, h = x1 - x0, y1 - y0
    col, metal = p["c1"], p["c2"]
    lw = K.lw
    sh = K.shake_dy
    y0 += sh; y1 += sh
    if st == "metro":
        rr(c, x0, y0, x1, y0 + h * .42, 8, mix(metal, "ffffff", .1), lw)                 # steel backrest
        for k in range(n):
            sx = x0 + k * w / n
            rr(c, sx + 4, y0 + h * .42, sx + w / n - 4, y0 + h * .62, 6, col, lw)
        rr(c, x0 - 4, y0 + h * .62, x1 + 4, y0 + h * .7, 3, metal, lw)
        rect(c, x0 + 10, y0 + h * .7, x1 - 10, y1, darker(metal, .7))
        return
    for k in range(n):
        sx = x0 + k * w / n
        if st == "bus":
            rr(c, sx + 6, y0, sx + w / n - 6, y0 + h * .55, 10, col, lw)
            rr(c, sx + 4, y0 + h * .5, sx + w / n - 4, y0 + h * .66, 6, mix(col, "ffffff", .1), lw)
        else:
            rr(c, sx + 6, y0 + h * .1, sx + w / n - 6, y0 + h * .5, 8, col, lw)
            rr(c, sx + 4, y0 + h * .5, sx + w / n - 4, y0 + h * .62, 5, col, lw)
    line(c, [(x0, y0 + h * .7), (x1, y0 + h * .7)], metal, 6)
    for xx in (x0 + 16, x1 - 16):
        line(c, [(xx, y0 + h * .7), (xx, y1)], metal, 6)


@piece("table", "furniture", {"kind": ["office", "dining", "card", "tea", "chowki"], "cloth": "bool"},
       {"kind": "dining", "cloth": False}, color="wood", color2="accent")
def _table(c, p, K):
    x0, y0, x1, y1 = box(p)
    w, h = x1 - x0, y1 - y0
    col = p["c1"]
    lw = K.lw
    kind = p["prm"]["kind"]
    if kind == "chowki":
        rr(c, x0, y0, x1, y0 + h * .35, 3, col, lw)
        for lx in (x0 + 8, x1 - 22):
            rr(c, lx, y0 + h * .35, lx + 14, y1, 2, darker(col, .82), lw)
        return
    rr(c, x0, y0, x1, y0 + 14, 4, mix(col, "ffffff", .1), lw)
    if p["prm"]["cloth"] or kind == "card":
        poly_path(c, [(x0, y0 + 14), (x1, y0 + 14), (x1 - 8, y0 + h * .45), (x0 + 8, y0 + h * .45)])
        fill_ink(c, p["c2"] if kind != "card" else "3f8f5a", lw)
    for lx in (x0 + 10, x1 - 22):
        rr(c, lx, y0 + 14, lx + 12, y1, 2, darker(col, .82), lw * .8)
    if kind == "tea":
        for k in range(2):
            rr(c, p["x"] - 20 + k * 28, y0 - 16, p["x"] - 8 + k * 28, y0, 2, "f4e2c0", lw * .5)
    if kind == "card":
        for k in range(4):
            c.save(); c.translate(p["x"] - 30 + k * 16, y0 - 2); c.rotate(-.2 + k * .13)
            rr(c, -7, -10, 7, 0, 2, ("e8483a", "2f7fd6", "f2b33a", "6cbf5a")[k], lw * .4); c.restore()


@piece("item", "object", {"item": "item", "scale": [0.2, 6]}, {"item": "matka", "scale": 1.0},
       color="trim")
def _item(c, p, K):
    """Stage 0a: any item of the registry (engine/library/items) standing on the piece's base line (y)."""
    from . import items as items_mod
    prm = p["prm"]
    items_mod.draw_placed(c, str(prm.get("item") or "matka"), p["x"], p["y"], float(prm.get("scale", 1.0)),
                          K.lw, None, K.t, K.pal)


@piece("desk", "furniture", {"monitor": "bool", "kind": ["office", "teacher", "student"]},
       {"monitor": True, "kind": "office"}, color="wood", color2="dark")
def _desk(c, p, K):
    x0, y0, x1, y1 = box(p)
    w, h = x1 - x0, y1 - y0
    lw = K.lw
    kind = p["prm"].get("kind", "office")
    col = p["c1"]
    if kind == "teacher":           # bg2 teacher desk: books, register, a chai cup
        top = y0 + 38
        tdc = mix(darker(col, .85), K.pal["wall"], .25)
        rr(c, x0, top, x1, top + 16, 4, mix(tdc, "ffffff", .12), lw)
        rr(c, x0 + 10, top + 16, x1 - 10, y1, 4, tdc, lw)
        rr(c, x0 + 30, top - 22, x0 + 84, top, 3, mix(K.pal["main"], K.pal["wall"], .3), lw)
        rr(c, x0 + 36, top - 38, x0 + 78, top - 22, 3, mix(K.pal["accent"], K.pal["wall"], .3), lw)
        ell_path(c, x1 - 40, top - 14, 12, 14); fill_ink(c, mix("f2efe6", K.pal["wall"], .2), lw)
        c.new_sub_path(); c.arc(x1 - 27, top - 14, 6, -1.4, 1.4); src(c, INK); c.set_line_width(lw); c.stroke()
        return
    if kind == "student":           # a school bench-desk: slanted top with a pen groove, a book, an iron frame
        top = y0 + h * .12
        poly_path(c, [(x0, top + 18), (x1, top), (x1, top + 22), (x0, top + 40)]); fill_ink(c, mix(col, "ffffff", .12), lw)
        rr(c, x0 + 6, top + 40, x1 - 6, top + 40 + h * .22, 3, col, lw)
        line(c, [(x0 + 30, top + 26), (x0 + w * .45, top + 19)], darker(col, .7), 3)
        bx = x0 + w * .55
        poly_path(c, [(bx, top + 10), (bx + w * .22, top + 6), (bx + w * .22, top - 4), (bx, top)])
        fill_ink(c, mix(K.pal["main"], "ffffff", .15), lw)
        for fx in (x0 + 24, x1 - 24):
            line(c, [(fx, top + 40 + h * .22), (fx, y1)], "3a3d44", 10)
        line(c, [(x0 + 24, y1 - 30), (x1 - 24, y1 - 30)], "3a3d44", 6)
        return
    rr(c, x0, y0 + h * .3, x1, y0 + h * .3 + 14, 3, mix(col, "ffffff", .1), lw)
    rr(c, x0 + 8, y0 + h * .3 + 14, x0 + w * .35, y1, 3, col, lw)
    rr(c, x1 - 18, y0 + h * .3 + 14, x1 - 8, y1, 2, darker(col, .8), lw)
    if p["prm"]["monitor"]:
        mx0, mx1 = p["x"] - w * .18, p["x"] + w * .18
        rr(c, mx0, y0, mx1, y0 + h * .22, 4, "2c2f36", lw)
        rect(c, mx0 + 5, y0 + 5, mx1 - 5, y0 + h * .22 - 5, mix("6fb3d8", p["c2"], .2) if True else "1b1d22")
        line(c, [(p["x"], y0 + h * .22), (p["x"], y0 + h * .3)], "2c2f36", 6)
        rr(c, p["x"] - w * .14, y0 + h * .3 - 6, p["x"] + w * .1, y0 + h * .3, 2, "d6d9de", lw * .5)


@piece("counter", "furniture", {"kind": ["plain", "reception"]}, {"kind": "plain"}, color="wood", color2="light")
def _counter(c, p, K):
    x0, y0, x1, y1 = box(p)
    if p["prm"].get("kind") == "reception":
        # a hotel / office reception counter: a thick light top (a bell, a register stand on it), a front of
        # raised panels between a dark accent band and a dark kickplate
        lw = K.lw
        rr(c, x0, y0 + 18, x1, y1, 3, p["c1"], lw)
        rect(c, x0 + 2, y0 + 18, x1 - 2, y0 + 30, darker(p["c1"], .72))
        n = max(2, int(round((x1 - x0) / 120)))
        pw = (x1 - x0 - 24) / n
        for k in range(n):
            px0 = x0 + 12 + k * pw
            rr(c, px0 + 6, y0 + 44, px0 + pw - 6, y1 - 34, 4, mix(p["c1"], "ffffff", .14), lw * .6)
        rect(c, x0 + 2, y1 - 20, x1 - 2, y1 - 2, darker(p["c1"], .55))
        rr(c, x0 - 12, y0, x1 + 12, y0 + 20, 5, p["c2"], lw)
        line(c, [(x0 - 4, y0 + 6), (x1 + 4, y0 + 6)], mix(p["c2"], "ffffff", .5), 2)
        return
    rr(c, x0 - 6, y0, x1 + 6, y0 + 16, 3, p["c2"], K.lw)
    rr(c, x0, y0 + 16, x1, y1, 3, p["c1"], K.lw)
    for xx in range(int(x0 + 40), int(x1 - 20), 120):
        line(c, [(xx, y0 + 26), (xx, y1 - 10)], darker(p["c1"], .85), 2)


SHELF_ITEMS = ("books", "bottles", "files", "pots", "shoes")


@piece("shelf", "furniture", {"items": ["books", "bottles", "files", "pots", "shoes"]}, {"items": "books"}, color="wood")
def _shelf(c, p, K):
    x0, y0, x1, y1 = box(p)
    col = p["c1"]
    lw = K.lw
    rr(c, x0, y0, x1, y1, 4, col, lw)
    items = p["prm"]["items"]
    rows = max(1, int((y1 - y0) / 70))
    r = rng_for(p, K, 121)
    for k in range(rows):
        sy = y0 + (k + 1) * (y1 - y0) / rows
        rect(c, x0 + 6, sy - 6, x1 - 6, sy - 2, darker(col, .8))
        xx = x0 + 10
        while xx < x1 - 16:
            ww_ = r.uniform(8, 16) if items in ("books", "files") else r.uniform(16, 24)
            hh = (y1 - y0) / rows * r.uniform(.45, .7)
            ccol = ("c0483e", "3f7fbf", "e0a030", "5f9a45", "8a5aa8")[int(r.random() * 5)]
            if items in ("books", "files"):
                rect(c, xx, sy - 6 - hh, xx + ww_, sy - 6, ccol if items == "books" else mix("f2e6c8", ccol, .2))
            elif items == "bottles":
                rr(c, xx, sy - 6 - hh, xx + ww_ * .6, sy - 6, 3, mix(ccol, "ffffff", .3), lw * .4)
            elif items == "shoes":
                ell_path(c, xx + 12, sy - 10, 14, 5); fill_ink(c, ccol, lw * .5)
                ww_ = 32
            else:
                ell_path(c, xx + ww_ / 2, sy - 6 - hh * .4, ww_ * .5, hh * .4); fill_ink(c, mix("c0703a", ccol, .2), lw * .4)
            xx += ww_ + 3


@piece("cabinet", "furniture", {"style": ["almirah", "showcase", "filing"]}, {"style": "almirah"}, color="metal")
def _cabinet(c, p, K):
    x0, y0, x1, y1 = box(p)
    w, h = x1 - x0, y1 - y0
    st = p["prm"]["style"]
    lw = K.lw
    col = p["c1"]
    rr(c, x0, y0, x1, y1, 6, col, lw)
    if st == "showcase":
        for j in range(2):
            gx = x0 + 14 + j * (w - 28) / 2
            rect(c, gx, y0 + 16, gx + (w - 40) / 2, y1 - 54, mix("cfe6ee", col, .35))
            for q in range(3):
                ell_path(c, gx + 22 + q * (w - 40) / 6.5, y0 + 60, 14, 14); fill_ink(c, "f6efe2", lw * .5)
        rect(c, x0 + 10, y1 - 46, x1 - 10, y1 - 16, darker(col, .85))
        return
    if st == "filing":
        for k in range(4):
            yy = y0 + k * h / 4
            rr(c, x0 + 6, yy + 6, x1 - 6, yy + h / 4 - 4, 3, mix(col, "ffffff", .06), lw * .6)
            rr(c, p["x"] - 14, yy + h / 8 - 3, p["x"] + 14, yy + h / 8 + 3, 2, "d8dce2", lw * .5)
        return
    line(c, [(p["x"], y0 + 8), (p["x"], y1 - 8)], darker(col, .75), 2.5)
    for hx_ in (p["x"] - 12, p["x"] + 12):
        rr(c, hx_ - 3, y0 + h * .4, hx_ + 3, y0 + h * .4 + 44, 2, "d8dce2", lw * .6)
    ell_path(c, p["x"] + 24, y0 + h * .4 + 60, 5, 7); fill_ink(c, "c9a23a", lw * .5)


@piece("cupboard", "furniture", {}, {}, color="wood")
def _cupboard(c, p, K):
    x0, y0, x1, y1 = box(p)
    rr(c, x0, y0, x1, y1, 4, p["c1"], K.lw)
    line(c, [(p["x"], y0 + 6), (p["x"], y1 - 6)], darker(p["c1"], .75), 2.5)
    for side in (-1, 1):
        rr(c, p["x"] + side * 14 - 3, (y0 + y1) / 2 - 14, p["x"] + side * 14 + 3, (y0 + y1) / 2 + 14, 2, "e0c070", K.lw * .5)
        rr(c, (p["x"] + (x0 if side < 0 else x1)) / 2 - (x1 - x0) * .17, y0 + 16,
           (p["x"] + (x0 if side < 0 else x1)) / 2 + (x1 - x0) * .17, y0 + (y1 - y0) * .42, 3, darker(p["c1"], .9), K.lw * .6)


@piece("bed", "furniture", {}, {}, color="wood", color2="accent")
def _bed(c, p, K):
    x0, y0, x1, y1 = box(p)
    h = y1 - y0
    rr(c, x0, y0, x0 + 24, y1, 4, p["c1"], K.lw)
    rr(c, x0 + 10, y0 + h * .45, x1, y0 + h * .75, 8, mix("f4efe4", p["c2"], .15), K.lw)
    rr(c, x0 + 30, y0 + h * .3, x0 + 120, y0 + h * .5, 14, "fbf7ee", K.lw)
    rr(c, x0 + 140, y0 + h * .5, x1 - 6, y0 + h * .78, 8, p["c2"], K.lw)
    rr(c, x0 + 10, y0 + h * .75, x1, y1 - h * .1, 3, darker(p["c1"], .9), K.lw)
    for lx in (x0 + 12, x1 - 22):
        rect(c, lx, y1 - h * .1, lx + 10, y1, INK)


@piece("mat", "furniture", {"kind": ["dari", "chatai", "rug"]}, {"kind": "rug"}, seat=True, color="accent",
       color2="light")
def _mat(c, p, K):
    x0, y0, x1, y1 = box(p)
    kind = p["prm"]["kind"]
    rr(c, x0, y0, x1, y1, 20 if kind == "rug" else 4, p["c1"], K.lw)
    if kind == "rug":
        rrect_path(c, x0 + 20, y0 + 16, x1 - x0 - 40, y1 - y0 - 32, 14); src(c, p["c2"]); c.set_line_width(5); c.stroke()
    elif kind == "dari":
        for k in range(1, 6):
            yy = y0 + (y1 - y0) * k / 6
            rect(c, x0 + 4, yy - 3, x1 - 4, yy + 3, p["c2"] if k % 2 else darker(p["c1"], .85))
    else:
        for xx in range(int(x0 + 8), int(x1 - 4), 14):
            line(c, [(xx, y0 + 4), (xx, y1 - 4)], darker(p["c1"], .85), 2)


# ------------------------------------------------------------------ fixtures
@piece("pole", "fixtures", {}, {}, color="metal")
def _pole(c, p, K):
    x0, y0, x1, y1 = box(p)
    w = max(6.0, x1 - x0)
    rr(c, p["x"] - w / 2, y0, p["x"] + w / 2, y1, w / 2, p["c1"], K.lw * .8)
    rect(c, p["x"] - w * .25, y0 + w, p["x"] - w * .05, y1 - w, mix(p["c1"], "ffffff", .5))


STRAP_RING_R = 13.0          # handrail strap ring radius (design units); the ring centre hangs RING_DROP below the strap
STRAP_RING_DROP = 14.0


def strap_id(p, k):
    """Stable id of strap k of a handrail piece (G9 hold-rail: the camera's `grab` offsets name straps by it)."""
    return f"{p.get('name') or p['piece']}@{int(round(p['x']))},{int(round(p['y']))}:{k}"


def handrail_straps(p, K):
    """-> (rail y, [(strap x, angle, strap length, strap id, grabbed)]) of a handrail piece at K.t, in unflipped
    piece coordinates. The angle is the sway, or the angle a holder's hand pulled the strap to (K.offs["grab"],
    engine/framing.grip_points); a strap replaced by a holder's own longer strap has angle None. Shared by the
    drawing and grip_features, so a hand closing on a ring is exactly where the ring is drawn."""
    x0, y0, x1, y1 = box(p)
    ry = y0 + 4
    sl = max(30.0, (y1 - y0) - 74.0)          # the box height sets how far the straps hang (ring at the bottom)
    n = int(p["prm"]["straps"])
    swing = has_life(p, "sway") or bool(K.shake_dy)
    grab = (K.offs or {}).get("grab") or {}
    flip = -1.0 if p.get("flip") and not PIECES.get(p["piece"], {}).get("full_width") else 1.0
    out = []
    for k in range(n):
        sx = x0 + (k + .5) * (x1 - x0) / max(1, n)
        sid = strap_id(p, k)
        if sid in grab:
            g = grab[sid]
            out.append((sx, None if g is None else flip * float(g), sl, sid, True))
        else:
            out.append((sx, math.sin(K.t * 2.4 + k * .9) * .09 if swing else 0.0, sl, sid, False))
    return ry, out


@piece("handrail", "fixtures", {"straps": [0, 10]}, {"straps": 6}, color="metal")
def _handrail(c, p, K):
    x0, y0, x1, y1 = box(p)
    ry, straps = handrail_straps(p, K)
    line(c, [(x0, ry), (x1, ry)], p["c1"], 9)
    for sx, a, sl, _, _ in straps:
        if a is None:
            continue                          # a holder's own (longer) strap hangs here instead
        c.save(); c.translate(sx, ry); c.rotate(a)
        line(c, [(0, 0), (0, sl)], strap_colour(K.pal), 5)
        c.new_sub_path(); c.arc(0, sl + STRAP_RING_DROP, STRAP_RING_R, 0, TAU); src(c, "f2f2ee"); c.set_line_width(5)
        c.stroke()
        c.restore()


def strap_colour(pal):
    return mix(pal["accent"], "e8e8e8", .3)


def grip_features(p, K):
    """Places a hand can grip on a fixture piece (G9 hold-rail), in design coordinates (flip applied):
    ("strap", pivot x, pivot y, length to the ring centre, sway angle, strap id) a strap whose ring a hand can pull
    a little towards itself, ("bar", x0, y, x1, y) the rail itself, ("pole", x, y0, x, y1) a pole."""
    pid = p["piece"]
    out = []
    flip = bool(p.get("flip")) and not PIECES.get(pid, {}).get("full_width")
    fx = (lambda x: 2 * p["x"] - x) if flip else (lambda x: x)
    if pid == "handrail":
        x0, y0, x1, y1 = box(p)
        ry, straps = handrail_straps(p, K)
        out.append(("bar", fx(x0), ry, fx(x1), ry))
        for sx, a, sl, sid, grabbed in straps:
            if not grabbed:
                out.append(("strap", fx(sx), ry, sl + STRAP_RING_DROP, -a if flip else a, sid))
    elif pid == "pole":
        x0, y0, x1, y1 = box(p)
        w = max(6.0, x1 - x0)
        out.append(("pole", p["x"], y0 + w, p["x"], y1 - w))
    return out


@piece("lamp", "fixtures", {"kind": ["street", "ceiling", "table", "lantern", "tube", "bulb"], "on": "bool"},
       {"kind": "street", "on": True}, color="metal", color2="light")
def _lamp(c, p, K):
    x0, y0, x1, y1 = box(p)
    kind = p["prm"]["kind"]
    on = 1.0 if p["prm"]["on"] else 0.0
    if has_life(p, "flicker") and on:
        on = flicker_level(K.t, p["x"])
    glow = mix(p["c2"], "fff3b0", .5)
    lit = mix(glow, darker(p["c1"], .8), 1 - on)
    lw = K.lw
    if kind == "tube":
        if on > .5:
            rr(c, x0 - 10, y0 - 10, x1 + 10, y1 + 10, 10, mix(K.pal["wall"], glow, .35), 0)
        rr(c, x0, y0, x1, y1, (y1 - y0) / 2, lit, lw * .7)
        return
    if kind == "street":
        line(c, [(p["x"], y1), (p["x"], y0 + 20)], p["c1"], 8)
        line(c, [(p["x"], y0 + 20), (p["x"] + 40, y0 + 6)], p["c1"], 6)
        if on > .5:
            poly_path(c, [(p["x"] + 30, y0 + 14), (p["x"] + 52, y0 + 14), (p["x"] + 110, y1), (p["x"] - 30, y1)])
            src(c, glow, .14); c.fill()
        rr(c, p["x"] + 26, y0, p["x"] + 58, y0 + 16, 5, lit, lw * .7)
        return
    if kind == "lantern":
        # sway: the lantern swings on its hook
        a = .14 * math.sin(K.t * 2.1 + p["x"] * .01) if has_life(p, "sway") else 0.0
        c.save(); c.translate(p["x"], y0); c.rotate(a); c.translate(-p["x"], -y0)
        line(c, [(p["x"], y0), (p["x"], y0 + 12)], INK, 2)
        rr(c, x0 + 4, y0 + 12, x1 - 4, y1, 6, lit, lw * .8)
        for xx in (x0 + 8, x1 - 8):
            line(c, [(xx, y0 + 12), (xx, y1)], p["c1"], 3)
        c.restore()
        return
    if kind in ("ceiling", "bulb"):
        line(c, [(p["x"], y0), (p["x"], y1 - (y1 - y0) * .35)], INK, 2)
        if kind == "ceiling":
            poly_path(c, [(p["x"] - (x1 - x0) * .35, y1 - (y1 - y0) * .1), (p["x"] - 10, y1 - (y1 - y0) * .35),
                          (p["x"] + 10, y1 - (y1 - y0) * .35), (p["x"] + (x1 - x0) * .35, y1 - (y1 - y0) * .1)])
            fill_ink(c, p["c1"], lw * .8)
        ell_path(c, p["x"], y1 - (y1 - y0) * .08, 10, 11); fill_ink(c, lit, lw * .7)
        if on > .5:
            ell_path(c, p["x"], y1 - (y1 - y0) * .08, 26, 26); src(c, glow, .2); c.fill()
        return
    rr(c, p["x"] - 6, y0 + (y1 - y0) * .4, p["x"] + 6, y1 - 6, 3, p["c1"], lw * .7)        # table lamp
    rr(c, x0 + 10, y1 - 8, x1 - 10, y1, 3, p["c1"], lw * .7)
    poly_path(c, [(x0 + 6, y0 + (y1 - y0) * .42), (p["x"] - 12, y0), (p["x"] + 12, y0), (x1 - 6, y0 + (y1 - y0) * .42)])
    fill_ink(c, lit, lw * .8)


@piece("fan", "fixtures", {"kind": ["ceiling", "table", "wall"]}, {"kind": "ceiling"}, color="metal")
def _fan(c, p, K):
    kind = p["prm"]["kind"]
    lw = K.lw
    spin = 7.5 if (has_life(p, "fan_spin") or p["prm"].get("on", True)) else 0.0
    if kind == "ceiling":
        # bg2 fan: rod from the ceiling, three blades seen from below, a hub (x, y = the hub)
        x, y = p["x"], p["y"]
        body = mix("5d6470", K.pal["wall"], .3)
        c.rectangle(x - 3, -10, 6, y + 4); src(c, body); c.fill()
        t = K.t + (x - 360) * .0007
        a0 = t * spin
        R = p["w"] / 2 - 16
        for i in sorted(range(3), key=lambda i: math.sin(a0 + i * TAU / 3)):
            a = a0 + i * TAU / 3
            tip = (x + R * math.cos(a), y + R * math.sin(a) * .2)
            nrm = (-math.sin(a) * 13, math.cos(a) * 13 * .2)
            poly_path(c, [(x + nrm[0] * .4, y + nrm[1] * .4), (tip[0] + nrm[0], tip[1] + nrm[1]),
                          (tip[0] - nrm[0], tip[1] - nrm[1]), (x - nrm[0] * .4, y - nrm[1] * .4)])
            fill_ink(c, mix("7d8590", K.pal["wall"], .25), lw * .7)
        ell_path(c, x, y - 2, 20, 9); fill_ink(c, body, lw)
        return
    x0, y0, x1, y1 = box(p)
    r = min(x1 - x0, y1 - y0) * .42
    cx, cy = p["x"], y0 + r + 4
    if kind == "table":
        rr(c, cx - 5, cy, cx + 5, y1 - 8, 2, p["c1"], lw * .7)
        rr(c, cx - r * .6, y1 - 10, cx + r * .6, y1, 4, p["c1"], lw * .7)
    else:
        rr(c, cx - 8, cy - 6, cx + 8, cy + r + 12, 3, p["c1"], lw * .7)
    ell_path(c, cx, cy, r, r); fill_ink(c, mix("e6eaee", K.pal["wall"], .3), lw * .8)
    a0 = K.t * spin * 2
    for i in range(3):
        a = a0 + i * TAU / 3
        ell_path(c, cx + math.cos(a) * r * .45, cy + math.sin(a) * r * .45, r * .42, r * .16, a)
        src(c, mix(p["c1"], K.pal["wall"], .2)); c.fill()
    for k in range(4):
        a = k * math.pi / 4
        line(c, [(cx - math.cos(a) * r, cy - math.sin(a) * r), (cx + math.cos(a) * r, cy + math.sin(a) * r)], INK, 1.2)


@piece("clock", "fixtures", {}, {}, color="light", color2="accent")
def _clock(c, p, K):
    x0, y0, x1, y1 = box(p)
    r = min(x1 - x0, y1 - y0) / 2
    x, y = p["x"], (y0 + y1) / 2
    lw = K.lw
    ell_path(c, x, y, r, r); fill_ink(c, mix("ffffff", K.pal["wall"], .12) if p["c1"] == K.pal["light"] else p["c1"], lw * 1.3)
    for i in range(12):
        a = i / 12 * TAU
        line(c, [(x + r * .78 * math.cos(a), y + r * .78 * math.sin(a)), (x + r * .9 * math.cos(a), y + r * .9 * math.sin(a))],
             INK, 2)
    line(c, [(x, y), (x + r * .45 * math.cos(-1.1), y + r * .45 * math.sin(-1.1))], INK, 4)
    line(c, [(x, y), (x + r * .72 * math.cos(1.9 + K.t * .01), y + r * .72 * math.sin(1.9 + K.t * .01))], INK, 3)
    if p["prm"].get("dead"):
        return
    sa = -math.pi / 2 + math.floor(K.t) * TAU / 60
    line(c, [(x, y), (x + r * .82 * math.cos(sa), y + r * .82 * math.sin(sa))], p["c2"], 1.8)
    ell_path(c, x, y, 3, 3); src(c, p["c2"]); c.fill()


PIECES["clock"]["params"]["dead"] = "bool"


@piece("frame", "fixtures", {"kind": ["photo", "plate", "mirror", "painting"], "garland": "bool", "photo": "cast",
                             "mood": "text"},
       {"kind": "photo", "garland": False}, color="wood", color2="accent")
def _frame(c, p, K):
    x0, y0, x1, y1 = box(p)
    kind = p["prm"]["kind"]
    lw = K.lw
    wall = K.pal["wall"]
    if kind == "plate":
        r = min(x1 - x0, y1 - y0) / 2
        cx, cy = p["x"], (y0 + y1) / 2
        ell_path(c, cx, cy, r, r); fill_ink(c, mix("f4efe4", wall, .1), lw)
        for q in range(8):
            a = q / 8 * TAU
            ell_path(c, cx + r * .65 * math.cos(a), cy + r * .65 * math.sin(a), r * .13, r * .13); src(c, mix(p["c2"], wall, .2)); c.fill()
        ell_path(c, cx, cy, r * .3, r * .3); src(c, mix("f39a1e", wall, .2)); c.fill()
        return
    rr(c, x0, y0, x1, y1, 6, p["c1"], lw)
    ix0, iy0, ix1, iy1 = x0 + 12, y0 + 12, x1 - 12, y1 - 12
    if kind == "mirror":
        rect(c, ix0, iy0, ix1, iy1, mix("cfe6ee", wall, .2))
        line(c, [(ix0 + 10, iy1 - 20), (ix0 + 30, iy0 + 10)], "ffffff", 3)
    elif kind == "painting":
        rect(c, ix0, iy0, ix1, iy1, mix(K.pal["sky"], wall, .2))
        poly_path(c, [(ix0, iy1), ((ix0 + ix1) / 2, iy0 + (iy1 - iy0) * .3), (ix1, iy1)]); src(c, mix(K.pal["foliage"], wall, .2)); c.fill()
    elif _photo_cast(p):
        # Stage 0d: a photo of named cast members (their own faces, engine/screens.py), not generic silhouettes
        from . import screens
        screens.draw_photo(c, _photo_cast(p), (ix0, iy0, ix1 - ix0, iy1 - iy0), p["prm"].get("mood") or "happy",
                           mix("e9dcc0", wall, .1))
        c.rectangle(ix0, iy0, ix1 - ix0, iy1 - iy0); src(c, "ffffff", .06); c.fill()
    else:
        rect(c, ix0, iy0, ix1, iy1, mix("f6ead2", wall, .15))
        fw_ = ix1 - ix0
        for i, (u, hr) in enumerate(((.28, .12), (.5, .14), (.72, .11))):
            hx_ = ix0 + fw_ * u
            r_ = fw_ * hr
            ell_path(c, hx_, iy0 + (iy1 - iy0) * .45, r_, r_); src(c, mix("8a6a55", wall, .3)); c.fill()
            rrect_path(c, hx_ - r_ - 3, iy0 + (iy1 - iy0) * .62, (r_ + 3) * 2, (iy1 - iy0) * .4, 8)
            src(c, mix(("c0483e", "3f7fbf", "e0a030")[i], wall, .3)); c.fill()
    if p["prm"]["garland"]:
        w = x1 - x0
        for i in range(13):
            u = i / 12
            ell_path(c, x0 + 6 + (w - 12) * u, y1 - 4 + 26 * math.sin(math.pi * u), 7, 7)
            src(c, "f39a1e" if i % 2 else mix("f39a1e", "e24a2a", .35)); c.fill()


def _photo_cast(p):
    v = p["prm"].get("photo")
    if isinstance(v, str):
        v = [v]
    return [x for x in (v or []) if isinstance(x, str)][:4] if isinstance(v, list) else []


@piece("calendar", "fixtures", {}, {}, color="light", color2="accent")
def _calendar(c, p, K):
    x0, y0, x1, y1 = box(p)
    wall = K.pal["wall"]
    w, h = x1 - x0, y1 - y0
    rr(c, x0, y0, x1, y1, 3, mix("ffffff", wall, .1), K.lw)
    rect(c, x0 + 8, y0 + 8, x1 - 8, y0 + h * .36, mix(p["c2"], wall, .25))
    for r_ in range(4):
        for q in range(5):
            cx = x0 + 10 + q * (w - 20) / 5
            cy = y0 + h * .46 + r_ * h * .12
            rect(c, cx, cy, cx + (w - 20) / 5 * .6, cy + h * .06, mix("e24a2a" if (r_, q) == (2, 3) else "8d8a86", wall, .2))


@piece("plant", "fixtures", {}, {}, color="foliage", color2="accent")
def _plant(c, p, K):
    x0, y0, x1, y1 = box(p)
    w, h = x1 - x0, y1 - y0
    rr(c, p["x"] - w * .28, y1 - h * .32, p["x"] + w * .28, y1, 6, mix(p["c2"], "c0703a", .5), K.lw)
    for i in range(7):
        a = -2.6 + i * .37 + (.05 * math.sin(K.t * 2 + i) if has_life(p, "sway") else 0)
        ell_path(c, p["x"] + w * .35 * math.cos(a), y1 - h * .32 + h * .45 * math.sin(a), w * .2, h * .09, a)
        fill_ink(c, p["c1"] if i % 2 else mix(p["c1"], "ffffff", .12), K.lw * .6)


@piece("tulsi", "fixtures", {}, {}, color="foliage", color2="accent")
def _tulsi(c, p, K):
    x0, y0, x1, y1 = box(p)
    w, h = x1 - x0, y1 - y0
    wall = K.pal["wall"]
    rr(c, x0, y1 - h * .45, x1, y1, 4, mix(K.pal["wood"], wall, .2), K.lw)
    rr(c, x0 + w * .14, y1 - h * .45 - h * .3, x1 - w * .14, y1 - h * .45, 6, mix(p["c2"], wall, .2), K.lw)
    for i in range(5):
        a = -2.4 + i * .45 + .04 * math.sin(K.t * 2 + i)
        ell_path(c, p["x"] + w * .37 * math.cos(a), y1 - h * .8 + h * .17 * math.sin(a), 14, 8, a); src(c, p["c1"]); c.fill()


@piece("pot", "fixtures", {"kind": ["lota", "matka", "kalash", "flowerpot"]}, {"kind": "lota"}, color="metal")
def _pot(c, p, K):
    x0, y0, x1, y1 = box(p)
    kind = p["prm"]["kind"]
    x, y = p["x"], y1 - (y1 - y0) * .3
    s = (x1 - x0) / 30.0
    lw = K.lw
    if kind == "lota":            # bg2 lota: belly, neck, flared rim, highlight
        steel = p["c1"]
        ell_path(c, x, y - 2 * s, 15 * s, 12 * s); fill_ink(c, steel, lw * .8)
        poly_path(c, [(x - 7 * s, y - 12 * s), (x + 7 * s, y - 12 * s), (x + 10 * s, y - 20 * s), (x - 10 * s, y - 20 * s)])
        fill_ink(c, steel, lw * .8)
        ell_path(c, x, y - 21 * s, 12 * s, 3.5 * s); fill_ink(c, mix(steel, "ffffff", .25), lw * .8)
        ell_path(c, x - 6 * s, y - 5 * s, 3.5 * s, 5 * s); src(c, mix(steel, "ffffff", .6)); c.fill()
        return
    col = {"matka": "b5643a", "kalash": "d8a23a", "flowerpot": "c0703a"}[kind]
    ell_path(c, x, (y0 + y1) / 2 + (y1 - y0) * .1, (x1 - x0) / 2, (y1 - y0) * .38); fill_ink(c, col, lw * .8)
    rr(c, x - (x1 - x0) * .22, y0, x + (x1 - x0) * .22, y0 + (y1 - y0) * .25, 3, darker(col, .9), lw * .8)
    if kind == "kalash":
        for k in range(5):
            ell_path(c, x - 16 + k * 8, y0 - 4, 6, 12, (k - 2) * .3); src(c, "5f9a45"); c.fill()
        ell_path(c, x, y0 - 10, 9, 10); fill_ink(c, "a8743a", lw * .5)


@piece("bin", "fixtures", {}, {}, color="foliage")
def _bin(c, p, K):
    x0, y0, x1, y1 = box(p)
    rr(c, x0, y0 + (y1 - y0) * .1, x1, y1, 6, mix("3f8f5a", p["c1"], .3), K.lw)
    ell_path(c, p["x"], y0 + (y1 - y0) * .08, (x1 - x0) * .28, (y1 - y0) * .16); fill_ink(c, "f4f1e6", K.lw * .6)


@piece("cooler", "fixtures", {}, {}, color="light", color2="main")
def _cooler(c, p, K):
    x0, y0, x1, y1 = box(p)
    w, h = x1 - x0, y1 - y0
    rr(c, x0, y0 + h * .35, x1, y1, 4, p["c1"], K.lw)
    rr(c, p["x"] - w * .3, y0, p["x"] + w * .3, y0 + h * .36, w * .2, mix(p["c2"], "bfe6f5", .6), K.lw)
    rect(c, p["x"] - w * .3 + 3, y0 + h * .2, p["x"] + w * .3 - 3, y0 + h * .34, mix(p["c2"], "8fc8e8", .4))
    for k in (-1, 1):
        rr(c, p["x"] + k * w * .18 - 5, y0 + h * .48, p["x"] + k * w * .18 + 5, y0 + h * .56, 2, ("e8483a" if k < 0 else "2f7fd6"), K.lw * .5)


@piece("printer", "fixtures", {}, {}, color="light", color2="accent")
def _printer(c, p, K):
    x0, y0, x1, y1 = box(p)
    h = y1 - y0
    rr(c, x0 + 10, y0, x1 - 10, y0 + h * .3, 3, "f6f6f2", K.lw * .7)
    rr(c, x0, y0 + h * .25, x1, y1, 5, p["c1"], K.lw)
    rect(c, x0 + 12, y0 + h * .55, x1 - 12, y0 + h * .62, darker(p["c1"], .75))
    on = (int(K.t * 2) % 2 == 0) if has_life(p, "blink") else True
    ell_path(c, x1 - 16, y0 + h * .4, 4, 4); src(c, "4ad66a" if on else "2a4a30"); c.fill()


@piece("monitor", "fixtures", {"on": "bool"}, {"on": True}, color="dark", color2="sky")
def _monitor(c, p, K):
    x0, y0, x1, y1 = box(p)
    h = y1 - y0
    rr(c, x0, y0, x1, y0 + h * .72, 4, "2c2f36", K.lw)
    on = p["prm"]["on"] and (not has_life(p, "blink") or int(K.t * 1.5) % 4 != 0)
    rect(c, x0 + 5, y0 + 5, x1 - 5, y0 + h * .72 - 5, mix(p["c2"], "6fb3d8", .5) if on else "1b1d22")
    if on:
        for k in range(3):
            rect(c, x0 + 10, y0 + 12 + k * 10, x0 + 10 + (x1 - x0) * (.6 - k * .15), y0 + 16 + k * 10, mix("ffffff", p["c2"], .4))
    line(c, [(p["x"], y0 + h * .72), (p["x"], y1 - 4)], "2c2f36", 6)
    rr(c, p["x"] - (x1 - x0) * .25, y1 - 5, p["x"] + (x1 - x0) * .25, y1, 2, "2c2f36", K.lw * .6)


@piece("tv", "fixtures", {"on": "bool", "cover": "bool", "screen": "screen"}, {"on": False, "cover": True},
       color="dark", color2="sky")
def _tv(c, p, K):
    x0, y0, x1, y1 = box(p)
    tw, th = x1 - x0, y1 - y0 - 10
    rr(c, x0, y0, x1, y0 + th, 8, "2c2c34", K.lw)
    on = p["prm"]["on"]
    scr = p["prm"].get("screen")
    rr(c, x0 + 12, y0 + 12, x1 - 12, y0 + th - 22, 4, mix(p["c2"], "6fb3d8", .5) if on else mix("3d4b5c", K.pal["wall"], .05), 0)
    if scr is not None:
        # Stage 0d: a screen on the TV (a portrait of cast members, ...: engine/screens.py)
        from . import screens
        screens.draw(c, scr, (x0 + 12, y0 + 12, tw - 24, th - 34), "tv", radius=4)
    if p["prm"]["cover"]:
        # the lace cover hangs over the top of the screen; with a picture on the screen it is folded back onto the
        # top bezel (a short band with small scallops that ends above the screen), so no head in it is cut
        n, hang = (9, 30.0) if scr is None else (18, 2.0)
        c.move_to(x0 - 6, y0 - 4); c.line_to(x1 + 6, y0 - 4); c.line_to(x1 + 6, y0 + hang)
        for q in range(n - 1, -1, -1):
            c.arc(x0 - 6 + (q + .5) * (tw + 12) / n, y0 + hang, (tw + 12) / (2 * n), 0, math.pi)
        c.close_path(); fill_ink(c, "fbf7ee", K.lw * .6)
    rr(c, p["x"] - 24, y0 + th, p["x"] + 24, y1, 2, "2c2c34", K.lw * .6)


@piece("curtain", "fixtures", {}, {}, color="accent")
def _curtain(c, p, K):
    x0, y0, x1, y1 = box(p)
    s = sway(p, K, 6.0, 1.2)
    poly_path(c, [(x0, y0), (x1, y0), (x1 - 6 + s, y1), (x0 + 6 + s, y1)]); fill_ink(c, p["c1"], K.lw)
    for k in range(1, 4):
        xx = x0 + (x1 - x0) * k / 4
        line(c, [(xx, y0 + 6), (xx + s * .8, y1 - 6)], darker(p["c1"], .82), 3)


@piece("wires", "fixtures", {}, {}, color="dark")
def _wires(c, p, K):
    x0, y0, x1, y1 = box(p)
    for k in range(4):
        sag = (y1 - y0) * (.4 + .15 * k)
        c.move_to(x0, y0 + k * 8)
        c.curve_to(x0 + (x1 - x0) / 3, y0 + k * 8 + sag, x0 + 2 * (x1 - x0) / 3, y0 + k * 8 + sag, x1, y0 + k * 8 + 4)
        src(c, p["c1"]); c.set_line_width(2.2); c.stroke()


# ------------------------------------------------------------------ transport
VEH = {"scooter": (1.0, "e8483a"), "bike": (1.0, "2f3a4a"), "car": (1.0, "2f7fd6"), "auto": (1.0, "3f8f5a"),
       "bus": (1.0, "e0a030"), "metro": (1.0, "d8dce2"), "cycle": (1.0, "2f3a4a"), "cart": (1.0, "8a5a2e")}


@piece("vehicle", "transport", {"kind": ["scooter", "bike", "car", "auto", "bus", "metro", "cycle", "cart"]},
       {"kind": "scooter"}, color="accent", color2="dark")
def _vehicle(c, p, K):
    draw_vehicle(c, p["prm"]["kind"], p["x"], p["y"], p["w"], p["h"], p["c1"], K.lw, K.t)


def draw_vehicle(c, kind, x, y, w, h, col, lw, t=0.0, faceless_rider=False):
    x0, x1, y0, y1 = x - w / 2, x + w / 2, y - h, y
    wr = h * (.2 if kind not in ("bus", "metro", "car") else .14)

    def wheel(cx):
        ell_path(c, cx, y1 - wr, wr, wr); fill_ink(c, "2a2a30", lw)
        ell_path(c, cx, y1 - wr, wr * .45, wr * .45); src(c, "b9c2c7"); c.fill()
    if kind in ("cycle", "bike"):
        wheel(x0 + wr); wheel(x1 - wr)
        line(c, [(x0 + wr, y1 - wr), (x, y1 - wr * 2.4), (x1 - wr, y1 - wr), (x - w * .05, y1 - wr * 1.1), (x0 + wr, y1 - wr)], col, 5)
        if kind == "bike":
            rr(c, x - w * .25, y1 - wr * 2.9, x + w * .2, y1 - wr * 1.9, 8, col, lw)
        line(c, [(x1 - wr * 1.2, y1 - wr * 2.4), (x1 - wr * .9, y1 - wr * 3.1)], "2a2a30", 4)
        return
    if kind == "scooter":
        wheel(x0 + wr * 1.1); wheel(x1 - wr * 1.1)
        c.move_to(x0 + wr * .2, y1 - wr * 1.6); c.curve_to(x0, y1 - h * .55, x - w * .1, y1 - h * .62, x + w * .05, y1 - h * .5)
        c.line_to(x1 - wr * 1.4, y1 - wr * 1.3); c.line_to(x0 + wr * .2, y1 - wr * 1.2); c.close_path(); fill_ink(c, col, lw)
        poly_path(c, [(x1 - wr * 1.6, y1 - wr * 1.2), (x1 - wr * .8, y1 - h * .9), (x1 - wr * .5, y1 - h * .9),
                      (x1 - wr * .9, y1 - wr * 1.2)]); fill_ink(c, col, lw)
        rr(c, x - w * .32, y1 - h * .6, x + w * .05, y1 - h * .5, 5, "2a2a30", lw * .7)
        return
    if kind == "cart":
        rr(c, x0, y1 - h * .55, x1 - w * .15, y1 - h * .35, 3, col, lw)
        wheel(x - w * .2); wheel(x + w * .15)
        line(c, [(x1 - w * .15, y1 - h * .45), (x1, y1 - h * .65)], col, 5)
        for k in range(5):
            ell_path(c, x0 + 20 + k * (w * .7) / 5, y1 - h * .6, 10, 9); fill_ink(c, ("f2b33a", "7daa4e", "e8483a")[k % 3], lw * .5)
        return
    if kind == "auto":
        wheel(x0 + w * .22); wheel(x1 - w * .18)
        c.move_to(x0, y1 - wr * 1.2); c.line_to(x0, y0 + h * .3); c.curve_to(x0 + w * .1, y0, x1 - w * .3, y0, x1 - w * .2, y0 + h * .12)
        c.line_to(x1, y1 - h * .5); c.line_to(x1, y1 - wr * 1.2); c.close_path(); fill_ink(c, "e8c13a", lw)
        rect(c, x0, y1 - h * .52, x1, y1 - wr * 1.2, col)
        poly_path(c, [(x0 + w * .12, y0 + h * .2), (x1 - w * .3, y0 + h * .2), (x1 - w * .2, y1 - h * .55), (x0 + w * .12, y1 - h * .55)])
        src(c, "2a2a30"); c.fill()
        return
    # car / bus / metro: a box body with windows
    rr(c, x0, y0 + h * (.0 if kind != "car" else .35), x1, y1 - wr * .9, 10 if kind != "metro" else 6, col, lw)
    if kind == "car":
        poly_path(c, [(x0 + w * .2, y0 + h * .36), (x0 + w * .3, y0), (x1 - w * .28, y0), (x1 - w * .15, y0 + h * .36)])
        fill_ink(c, col, lw)
        rect(c, x0 + w * .3, y0 + h * .06, x1 - w * .3, y0 + h * .32, mix("bfe6f5", col, .3))
        wheel(x0 + w * .2); wheel(x1 - w * .2)
        return
    n = max(3, int(w / 90))
    for k in range(n):
        wx = x0 + (k + .5) * w / n
        rect(c, wx - w / n * .34, y0 + h * .15, wx + w / n * .34, y0 + h * .45, mix("bfe6f5", col, .25))
    if kind == "metro":
        rect(c, x0, y0 + h * .55, x1, y0 + h * .62, "e8483a")
    wheel(x0 + w * .15); wheel(x1 - w * .15)


# ------------------------------------------------------------------ people (faceless) and horror
PEOPLE_KINDS = ("generic", "office", "students", "commuters", "devotees")
PEOPLE_COLS = {"generic": ("c0483e", "3f7fbf", "e0a030", "5f9a45", "8a5aa8", "d98a7a"),
               "office": ("f2f2ee", "9fc7e8", "d8d4c8", "c9d6e8", "f0d27a"),
               "students": ("f3efe4", "6fa89a", "d98a7a", "8c8fc4", "e2a7a1"),
               "commuters": ("3f7fbf", "c0483e", "6b6f77", "e0a030", "5f9a45"),
               "devotees": ("f28c28", "fbf7ee", "e8c13a", "d8473f", "f4efe4")}
SKINS = ("b98058", "c58f66", "9d6a49", "c48a62", "b27c55", "a8714c")


@piece("crowd", "people", {"count": [1, 20], "pose": ["standing", "seated", "walking"],
                           "kind": ["generic", "office", "students", "commuters", "devotees"],
                           "acts": "list", "xs": "list", "desks": "bool"},
       {"count": 3, "pose": "standing", "kind": "generic", "desks": True}, color="dark")
def _crowd(c, p, K):
    x0, y0, x1, y1 = box(p)
    n = int(p["prm"]["count"])
    pose = p["prm"]["pose"]
    kind = p["prm"].get("kind", "generic")
    if kind == "students" and pose == "seated" and p["prm"].get("desks", True):
        return _students(c, p, K)
    r = rng_for(p, K, 131)
    cols = PEOPLE_COLS.get(kind, PEOPLE_COLS["generic"])
    tone = p["c1"]
    bob_on = has_life(p, "crowd_bob") or K.shake_dy
    for k in range(n):
        u = (k + .5) / n
        px_ = x0 + u * (x1 - x0) + r.uniform(-8, 8)
        hh = (y1 - y0) * r.uniform(.82, 1.0) * (.62 if pose == "seated" else 1.0)
        shirt = mix(cols[k % len(cols)], tone, .28)
        skin = mix(SKINS[k % len(SKINS)], tone, .28)
        bob = (math.sin(K.t * 2.2 + k * 1.7) * 3 if bob_on else 0.0) + K.shake_dy
        walk = (math.sin(K.t * 6 + k) * .12) if pose == "walking" else 0.0
        _person(c, px_, y1, hh, shirt, skin, mix("2a1d19", tone, .25), bob, walk, pose, K.lw, kind, k)


def _person(c, x, ground, hh, shirt, skin, hair, bob=0.0, walk=0.0, pose="standing", lw=3.0, kind="generic", k=0):
    """A faceless flat silhouette person standing on `ground`, hh tall (no eyes, no mouth: background only)."""
    head_r = hh * .11
    top = ground - hh + bob
    hy = top + head_r
    body_t, body_b = hy + head_r * .9, ground - (hh * .42 if pose != "seated" else hh * .12)
    bw = hh * .2
    if pose != "seated":
        for s_ in (-1, 1):
            a = walk * s_
            line(c, [(x + s_ * bw * .25, body_b - 4), (x + s_ * bw * .25 + math.sin(a) * hh * .3, ground)], mix(shirt, "2a2a36", .55), hh * .07)
    rrect_path(c, x - bw / 2, body_t, bw, body_b - body_t, bw * .35); fill_ink(c, shirt, lw * .8)
    if kind == "office" and k % 2 == 0:
        poly_path(c, [(x, body_t + 2), (x - 3, body_t + (body_b - body_t) * .3), (x, body_t + (body_b - body_t) * .5),
                      (x + 3, body_t + (body_b - body_t) * .3)]); src(c, "c0483e"); c.fill()
    if kind == "commuters" and k % 3 == 0:
        rrect_path(c, x + bw * .35, body_t + 6, bw * .45, (body_b - body_t) * .45, 4); fill_ink(c, "4a4d55", lw * .5)
    if kind == "students" and k % 2:
        rrect_path(c, x - bw * .8, body_t + 6, bw * .4, (body_b - body_t) * .5, 4); fill_ink(c, "3f7fbf", lw * .5)
    ell_path(c, x, hy, head_r, head_r * 1.08); fill_ink(c, skin, lw * .8)
    if kind == "devotees" and k % 2 == 0:
        c.move_to(x - head_r * 1.15, hy + head_r * .6); c.curve_to(x - head_r * 1.2, hy - head_r * 1.5, x + head_r * 1.2,
                                                                    hy - head_r * 1.5, x + head_r * 1.15, hy + head_r * .6)
        c.close_path(); fill_ink(c, shirt, lw * .7)
    else:
        c.move_to(x - head_r * 1.05, hy); c.curve_to(x - head_r * 1.1, hy - head_r * 1.35, x + head_r * 1.1, hy - head_r * 1.35,
                                                     x + head_r * 1.05, hy)
        c.curve_to(x + head_r * .5, hy - head_r * .55, x - head_r * .5, hy - head_r * .55, x - head_r * 1.05, hy)
        fill_ink(c, hair, lw * .7)


STUDENT_MODES = ("sleep", "whisper", "listen", "listen", "whisper", "eat", "listen", "sleep", "whisper", "whisper",
                 "listen", "eat", "sleep")
HAZE_STUDENTS = .32


def _students(c, p, K):
    """bg2's classroom back row (pycairo prototype's background life): seated students behind their desks, one
    asleep with a rising Zzz, whisperers leaning together, listeners nodding, one secretly eating; hazed towards the
    wall so they never compete with faces. x, y = the row's span and desk line."""
    from .bg2 import whisper_env, _fi
    x0, y0, x1, y1 = box(p)
    n = int(p["prm"]["count"])
    acts = set(p["prm"].get("acts") or ("whisper", "sleep", "listen", "eat"))
    life_acts = {str(v.get("act")) for v in [(p.get("life") or {}).get("students") or {}] if isinstance(v, dict)}
    wall = K.pal["wall"]
    desk = mix(K.pal["wood"] if "desk" not in K.pal else K.pal["desk"], wall, .25)
    floor = K.pal["floor"]
    lw = K.lw
    xs = p["prm"].get("xs")
    if not isinstance(xs, (list, tuple)) or not xs:
        xs = [x0 + (k + .5) * (x1 - x0) / n for k in range(n)]
    plane = None
    for i, x in enumerate(xs):
        mode = STUDENT_MODES[i % len(STUDENT_MODES)]
        if mode not in acts:
            mode = "listen"
        cols = PEOPLE_COLS["students"]
        skin, shirt, hair = (mix(col, wall, HAZE_STUDENTS) for col in (SKINS[i % len(SKINS)], cols[i % len(cols)], "221a16"))
        ink = mix(INK, wall, HAZE_STUDENTS)
        c.save(); c.translate(x, y1)
        t = K.t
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
            k_ = ((t + i * .9) % 3.2) / 3.2
            bite = max(0.0, min(1.0, (k_ - .55) / .12)) * max(0.0, min(1.0, (.95 - k_) / .12))
            rrect_path(c, -28, -76, 56, 92, 20); _fi(c, shirt, ink, lw)
            c.save(); c.translate(0, -98); c.rotate(-.06 * bite)
            ell_path(c, 0, 0, 24, 27); _fi(c, skin, ink, lw)
            c.move_to(-26, -3); c.curve_to(-28, -34, 28, -34, 26, -3); c.curve_to(13, -16, -13, -16, -26, -3)
            _fi(c, hair, ink, lw)
            for ex in (-8, 8):
                ell_path(c, ex - 3, 2, 2.6, 3.4); src(c, ink); c.fill()
            ell_path(c, 0, 14, 5 if bite > .5 else 4, 4 if bite > .5 else 2); src(c, ink); c.fill()
            c.restore()
            hx, hy = 18 - 14 * bite, -40 - 50 * bite
            line(c, [(20, -60), (hx, hy)], shirt, 12)
            ell_path(c, hx, hy, 8, 8); _fi(c, skin, ink, lw)
            rrect_path(c, -30, -22, 30, 22, 4); _fi(c, mix("c9ccd2", wall, HAZE_STUDENTS), ink, lw * .8)
        else:
            env = whisper_env(t, i * .7)
            mid = (x0 + x1) / 2 if x0 < 400 < x1 else 400
            lean = (.24 if x < mid else -.24) * env if mode == "whisper" else 0.0
            nod = .1 * math.sin(t * 15 + i) * env if mode == "listen" else .05 * math.sin(t * 9) * env
            look = (1 if x < mid else -1) if mode == "whisper" else (-1 if x < mid else 1)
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
        c.rectangle(-36, 80, 110, 14); src(c, darker(floor, .82)); c.fill()
        rrect_path(c, -52, 0, 104, 13, 3); _fi(c, mix(desk, "ffffff", .1), ink, lw)
        rrect_path(c, -46, 13, 92, 66, 2); _fi(c, desk, ink, lw)
        c.restore()
        if plane is None and mode == "whisper":
            plane = x
    if "paper_plane" in life_acts or "paper_plane" in acts and has_life(p, "students"):
        per = 3.4
        u = (K.t % per) / per
        if u < .7:
            v = u / .7
            sx = (plane if plane is not None else x0) + v * (x1 - x0) * .6
            sy = y1 - 120 - math.sin(v * math.pi) * 90
            c.save(); c.translate(sx, sy); c.rotate(-.25 + .5 * v)
            poly_path(c, [(18, 0), (-14, -9), (-6, 0), (-14, 8)]); fill_ink(c, mix("ffffff", wall, .1), lw * .6)
            c.restore()


@piece("light_patch", "fixtures", {"strength": [0, 1]}, {"strength": .14}, color="floor")
def _light_patch(c, p, K):
    """The window's sunlight on the floor (a flat lighter quad slanting away from the light)."""
    x0, y0, x1, y1 = box(p)
    w = x1 - x0
    poly_path(c, [(x0, y0), (x0 + w * .62, y0), (x1, y1), (x0 + w * .28, y1)])
    src(c, mix(p["c1"], "ffffff", float(p["prm"]["strength"]))); c.fill()


@piece("marker", "meta", {}, {}, color="trim")
def _marker(c, p, K):
    """Draws nothing: a named box for `focus` / must_show on part of a bigger piece (the chai cup on a desk)."""
    return


@piece("cobweb", "horror", {}, {}, color="light")
def _cobweb(c, p, K):
    x0, y0, x1, y1 = box(p)
    col = mix(p["c1"], K.pal["wall"], .35)
    cx, cy = (x0, y0) if not p.get("flip") else (x1, y0)
    sgn = 1 if not p.get("flip") else -1
    R = max(x1 - x0, y1 - y0)
    # sway: the web breathes in the draught (the spokes swing a little about the corner, the outer ring most)
    sw_ = .06 * math.sin(K.t * 1.9 + p["x"] * .02) if has_life(p, "sway") else 0.0
    for k in range(5):
        a = k / 4 * math.pi / 2 + sw_ * k / 4
        line(c, [(cx, cy), (cx + sgn * R * math.cos(a), cy + R * math.sin(a))], col, 1.4)
    for j in range(1, 5):
        rr_ = R * j / 5
        pts = [(cx + sgn * rr_ * math.cos(k / 8 * math.pi / 2 + sw_ * k / 8),
                cy + rr_ * math.sin(k / 8 * math.pi / 2 + sw_ * k / 8) + (2 if k % 2 else 0) + 3 * sw_ * j)
               for k in range(9)]
        line(c, pts, col, 1.2)


@piece("debris", "horror", {}, {}, color="wood")
def _debris(c, p, K):
    x0, y0, x1, y1 = box(p)
    r = rng_for(p, K, 141)
    for k in range(9):
        dx, dy = r.uniform(x0, x1), r.uniform(y0 + (y1 - y0) * .4, y1)
        if k % 3 == 0:
            c.save(); c.translate(dx, dy); c.rotate(r.uniform(-.6, .6))
            rr(c, -30, -5, 30, 5, 2, p["c1"], K.lw * .7); c.restore()
        elif k % 3 == 1:
            poly_path(c, [(dx, dy), (dx + 14, dy - 4), (dx + 10, dy + 6)]); fill_ink(c, "f2efe6", K.lw * .5)
        else:
            rr(c, dx - 9, dy - 6, dx + 9, dy, 2, "a5603e", K.lw * .6)


# ------------------------------------------------------------------ entry points
def draw(c, p, K):
    """Draw one resolved piece; an unknown id draws a neutral placeholder block (never a crash)."""
    fn = _DRAW.get(p["piece"])
    flip = bool(p.get("flip"))
    c.save()
    if flip and not PIECES.get(p["piece"], {}).get("full_width"):
        c.translate(p["x"], 0); c.scale(-1, 1); c.translate(-p["x"], 0)
    try:
        if fn is None:
            x0, y0, x1, y1 = box(p)
            rr(c, x0, y0, x1, y1, 6, mix(K.pal["trim"], K.pal["wall"], .5), K.lw * .7)
        else:
            fn(c, p, K)
    finally:
        c.restore()


# Stage 0a: where an item placed on a piece stands (share of the piece height below its box top); others: the top
SURFACE = {"stall": .55, "counter": .0, "table": .0, "desk": .0}


def surface_y(p):
    """Design y of the top surface a placed item stands on (engine/items.py, a `place:` record)."""
    y0 = p["y"] - p["h"]
    if p["piece"] == "bench":
        return y0 + p["h"] * (.45 if p.get("prm", {}).get("back") else 0.0)
    if p["piece"] == "desk":
        # the desk top as _desk draws it (an office desk's box includes its monitor above the top)
        kind = p.get("prm", {}).get("kind", "office")
        if kind == "teacher":
            return y0 + 38.0
        if kind == "student":
            return y0 + p["h"] * .12 + 10.0
        return y0 + p["h"] * .3
    return y0 + p["h"] * SURFACE.get(p["piece"], 0.0)


def piece_box(p, ext=None):
    """Design box of a resolved piece (full-width pieces span ext)."""
    if PIECES.get(p["piece"], {}).get("full_width"):
        x0, x1 = ext if ext else (-1400.0, 2200.0)
        return (x0, p["y"] - p["h"], x1, p["y"])
    if p["piece"] == "fan" and p.get("prm", {}).get("kind", "ceiling") == "ceiling":
        R = p["w"] / 2
        return (p["x"] - R, -10.0, p["x"] + R, p["y"] + 26.0)
    return box(p)


def catalog():
    """-> (PIECES, LIFE) metadata for tools/export_catalog.py (no draw functions)."""
    return PIECES, LIFE
