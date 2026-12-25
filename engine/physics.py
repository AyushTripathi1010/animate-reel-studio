"""Physics bake for format-2 shots (G12, docs/REPO_EVAL.md plan 5): thrown phones, falling objects, debris.

A shot's `physics:` block is simulated ONCE before drawing (pymunk, fixed step, no threads) and stored as a
per-frame transform (x, y, angle, visible) per body; the renderer only reads frame N. Same inputs -> bit-identical
output (the gate bakes twice and compares the hashes). Without pymunk a small built-in integrator (gravity,
floor / wall bounces, spin; no body-body contacts) is used, so the app never needs it to render.

    physics:
      floor: ground            # y of the floor in rest-frame design px, or `ground` (the cast's feet; default)
      walls: false             # frame edges as walls
      gravity: 2600            # design px / s^2 (down)
      surfaces: [[x0, y0, x1, y1]]   # extra static ledges (a desk top, a shelf)
      bodies:
        - {item: phone, from: bunty, at: 0.4s, v: [520, -900], spin: 540, release: true}
        - {item: book, x: 200, y: 300, at: 0.2s}
        - {item: debris, x: 360, y: 900, at: 1.0s, count: 10, speed: 700}

Coordinates are design px of the frame at rest (720 x 1280); the camera move is applied on top when drawn.
`from: <who>` (or {who, hand: 0 | 1}) spawns the body at that character's held object (or hand) at `at`;
`release: true` makes the character let go of a held object of the same kind at that moment.
"""
import hashlib
import json
import math
import random

import numpy as np

from . import W, H
from . import items as items_mod
from .anim import tsec

# views of the item registry (engine/library/items/*.yaml, `physics:` block): the physics bodies in their catalog
# order, the ones drawn by rig.draw_item about the hand origin (holdable items), and
# item -> (shape, w, h in hand radii, density, elasticity, friction, material)
ITEMS = items_mod.phys_ids()
# drawn by rig.draw_item (a thrown item that can also be held, the slipper or the book, keeps its physics look)
RIG_ITEMS = {k for k in ITEMS if items_mod.get(k)["holdable"] and items_mod.get(k)["family"] != "thrown"}
SHAPES = items_mod.phys_table()
DEFAULT_R = 10.0          # hand radius in design px of a body not spawned from a character (a full shot's hand)
GRAVITY = 2600.0
SUBSTEPS = 6
PHYS_KEYS = {"floor", "walls", "gravity", "surfaces", "bodies", "seed", "substeps", "sound", "heads"}
BODY_KEYS = {"id", "item", "at", "x", "y", "from", "hand", "v", "spin", "angle", "size", "scale", "mass", "bounce",
             "friction", "color", "count", "speed", "spread", "release", "layer", "sound"}
IMPACT_MIN = 160.0        # px/s normal speed: slower touches are resting contact, not an impact sound
IMPACT_GAP = .09          # s: one body makes at most one impact sound per gap
VERSION = 3


def available():
    try:
        import pymunk  # noqa: F401
        return True
    except Exception:       # noqa: BLE001
        return False


def _f(v, default):
    try:
        return float(v)
    except (TypeError, ValueError):
        return float(default)


def spawn_time(b, d):
    try:
        # _plus: seconds after `at` (a thrown item from an action clip, engine/clips.py)
        t0 = tsec(b.get("at", 0), d) or 0.0
        if b.get("_fps"):                    # on the frame grid, as the clip's own start (clips._start)
            t0 = math.ceil(t0 * float(b["_fps"]) - 1e-6) / float(b["_fps"])
        return max(0.0, min(d, t0 + float(b.get("_plus", 0.0) or 0.0)))
    except (TypeError, ValueError):
        return 0.0


def from_who(b):
    fr = b.get("from")
    if isinstance(fr, dict):
        return fr.get("who"), fr.get("hand")
    return (fr if isinstance(fr, str) else None), b.get("hand")


def releases(shot):
    """-> {who: time spec} of the held objects let go by this shot's physics bodies (read by engine/contact.py)."""
    ph = shot.get("physics")
    out = {}
    if not isinstance(ph, dict):
        return out
    for b in ph.get("bodies") or []:
        if isinstance(b, dict) and b.get("release"):
            who, _ = from_who(b)
            if who:
                out[who] = b.get("at", 0)
    return out


def body_item(name):
    """A body's item name -> its physics item id (exact, alias or nearest match: engine/items.resolve) or None."""
    if name in SHAPES:
        return name
    i, _how = items_mod.resolve(str(name), ITEMS) if name is not None else (None, None)
    return i


def release_list(shot):
    """-> [(who, time spec, item, hand side 'R' | 'L' | None)] of every `release: true` body of this shot (engine/
    contact.py lets go of the matching held object: one per hand with the cast `held: {right: .., left: ..}`)."""
    ph = shot.get("physics")
    out = []
    if not isinstance(ph, dict):
        return out
    for b in ph.get("bodies") or []:
        if isinstance(b, dict) and b.get("release"):
            who, hand = from_who(b)
            if who:
                out.append((who, b.get("at", 0), b.get("item", "box"), hand_side(hand)))
    return out


def hand_side(hand):
    """A body's `hand` (0 | 1 | right | left | R | L) -> 'R' | 'L' | None (0 = right, as extras.anchor_point)."""
    if hand is None or isinstance(hand, bool):
        return None
    if isinstance(hand, (int, float)):
        return "R" if int(hand) == 0 else "L" if int(hand) == 1 else None
    return {"right": "R", "r": "R", "0": "R", "left": "L", "l": "L", "1": "L"}.get(str(hand).strip().lower())


def expand(spec, d, spawns):
    """Bodies of a physics block -> flat list of concrete bodies (debris `count` expanded, seeded).
    spawns: {body index: {"pt": (x, y), "r": hand radius px, "angle": rad} or None} (resolved by the caller)."""
    seed = int(spec.get("seed", 1))
    out = []
    for j, b in enumerate(spec.get("bodies") or []):
        if not isinstance(b, dict):
            continue
        item = body_item(b.get("item", "box")) or "box"
        sp = spawns.get(j) or {}
        r = _f(b.get("size"), sp.get("r", spec.get("_r") or DEFAULT_R)) * _f(b.get("scale"), 1.0)
        x, y = sp.get("pt") or (_f(b.get("x"), W / 2), _f(b.get("y"), H * .3))
        v = b.get("v") or [0, 0]
        try:
            vx, vy = float(v[0]), float(v[1])
        except (TypeError, ValueError, IndexError):
            vx, vy = 0.0, 0.0
        t0 = spawn_time(b, d)
        n = int(b.get("count", 1)) if item == "debris" or b.get("count") is not None else 1
        rng = random.Random(seed * 1009 + j * 31)
        for k in range(max(1, min(n, 60))):
            bb = {"src": j, "k": k, "item": item, "r": r, "x": x, "y": y, "vx": vx, "vy": vy, "t0": t0,
                  "spin": math.radians(_f(b.get("spin"), 0.0)), "angle": math.radians(_f(b.get("angle"), 0.0)) +
                  sp.get("angle", 0.0), "color": b.get("color"), "layer": "back" if b.get("layer") == "back"
                  else "front", "sound": b.get("sound", spec.get("sound", True)) is not False,
                  "id": str(b.get("id") or f"{item}{j}") + (f".{k}" if n > 1 else "")}
            shp = SHAPES[item]
            bb["mass"] = _f(b.get("mass"), 0.0)
            bb["bounce"] = max(0.0, min(.98, _f(b.get("bounce"), shp[4])))
            bb["friction"] = max(0.0, min(2.0, _f(b.get("friction"), shp[5])))
            if n > 1:
                spd = _f(b.get("speed"), 650.0)
                spread = math.radians(_f(b.get("spread"), 120.0))
                a = -math.pi / 2 + (rng.random() - .5) * spread
                s_ = spd * rng.uniform(.5, 1.1)
                bb["vx"] = vx + math.cos(a) * s_
                bb["vy"] = vy + math.sin(a) * s_
                bb["spin"] += math.radians(rng.uniform(-720, 720))
                bb["r"] = r * rng.uniform(.6, 1.3)
                bb["x"] += rng.uniform(-r, r)
                bb["y"] += rng.uniform(-r, r)
            if item == "debris":
                m = rng.randint(5, 7)
                pts = []
                for q in range(m):
                    a = q * 2 * math.pi / m + rng.uniform(-.25, .25)
                    rr = bb["r"] * rng.uniform(.55, 1.0)
                    pts.append((math.cos(a) * rr, math.sin(a) * rr))
                bb["poly"] = pts
                bb["shade"] = rng.random()
            out.append(bb)
    return out


def dims(bb):
    """Collision box (w, h) in design px; rig items use their measured drawing (engine/rig.draw_item)."""
    item = bb["item"]
    if item in ITEM_SIZE:
        w, h = measured(item)[1]
    else:
        w, h = SHAPES[item][1], SHAPES[item][2]
    return w * bb["r"], h * bb["r"]


def _statics(spec, floor, solid=False):
    """Static colliders as segments (x0, y0, x1, y1). solid: the floor and walls are left out (they are built as
    thick boxes, see _solids) and only the thin `surfaces` are returned."""
    segs = [] if solid else [(-4 * W, floor, 5 * W, floor)]
    if spec.get("walls") and not solid:
        segs += [(0, -3 * H, 0, floor), (W, -3 * H, W, floor)]
    for s in spec.get("surfaces") or []:
        try:
            x0, y0, x1, y1 = (float(v) for v in s)
            segs.append((x0, y0, x1, y1))
        except (TypeError, ValueError):
            continue
    return segs


SOLID = 600.0             # design px: thickness of the floor / wall boxes (nothing fast tunnels through them)
STEP_FRAC = .35           # auto substeps: the fastest body moves at most this share of the smallest body per step
MAX_SUBSTEPS = 24


def _solids(spec, floor):
    """The floor (and walls) as thick static boxes (x0, y0, x1, y1)."""
    out = [(-4 * W, floor, 5 * W, floor + SOLID)]
    if spec.get("walls"):
        out += [(-SOLID, -3 * H, 0, floor + SOLID), (W, -3 * H, W + SOLID, floor + SOLID)]
    return out


def substeps(spec, bodies, fps, floor, g):
    """Physics steps per frame: `substeps` when given, else enough that the fastest body (its launch speed plus a
    free fall from its spawn height to the floor) moves less than STEP_FRAC of the smallest body per step (small
    fast debris must not pass through a thin surface or the head colliders)."""
    if spec.get("substeps") is not None:
        return max(1, min(MAX_SUBSTEPS, int(spec["substeps"])))
    if not bodies:
        return SUBSTEPS
    small = max(2.0, min(min(dims(b)) for b in bodies))
    top = min(b["y"] for b in bodies)
    v = max(math.hypot(b["vx"], b["vy"]) for b in bodies) + math.sqrt(2 * max(g, 0.0) * max(0.0, floor - top))
    return max(SUBSTEPS, min(MAX_SUBSTEPS, int(math.ceil(v / (fps * small * STEP_FRAC)))))


def simulate(spec, bodies, d, fps, floor):
    """Run the bake -> {"frames": (n, nb, 4) float64 [x, y, angle, visible], "impacts": [...], "engine": ...,
    "substeps": ...}."""
    n = max(1, int(round(d * fps)))
    nb = len(bodies)
    g = _f(spec.get("gravity"), GRAVITY)
    sub = substeps(spec, bodies, fps, floor, g)
    dt = 1.0 / (fps * sub)
    frames = np.zeros((n, nb, 4), np.float64)
    impacts = []
    if nb == 0:
        return {"frames": frames, "impacts": impacts, "engine": "none", "substeps": sub}
    if available():
        eng = "pymunk"
        _sim_pymunk(bodies, _statics(spec, floor, solid=True), g, dt, sub, n, fps, frames, impacts,
                    spec.get("_heads") or [], _solids(spec, floor))
    else:
        eng = "builtin"
        _sim_builtin(bodies, _statics(spec, floor), g, dt, sub, n, fps, frames, impacts, floor,
                     bool(spec.get("walls")))
    return {"frames": frames, "impacts": impacts, "engine": eng, "substeps": sub}


def _sim_pymunk(bodies, segs, g, dt, sub, n, fps, frames, impacts, heads=(), solids=()):
    import pymunk
    space = pymunk.Space()
    space.gravity = (0.0, g)
    space.iterations = 20
    for (x0, y0, x1, y1) in solids:       # floor / walls: thick boxes, their inner face is the surface
        box = pymunk.Poly(space.static_body, [(x0, y0), (x1, y0), (x1, y1), (x0, y1)])
        box.elasticity = .5
        box.friction = .9
        box.collision_type = 1
        space.add(box)
    for (x0, y0, x1, y1) in segs:
        seg = pymunk.Segment(space.static_body, (x0, y0), (x1, y1), 1.0)
        seg.elasticity = .5
        seg.friction = .9
        seg.collision_type = 1
        space.add(seg)
    for (hx, hy, hr, who) in heads:       # a character's head as a round static collider (the bonk gag)
        hc = pymunk.Circle(space.static_body, hr, (hx, hy))
        hc.elasticity = .55
        hc.friction = .6
        hc.collision_type = 3
        hc._head = who
        space.add(hc)
    live = [None] * len(bodies)
    last_hit = [-1.0] * len(bodies)
    clock = {"t": 0.0}

    def begin(arb, sp, data):
        sa, sb = arb.shapes
        for shp, other in ((sa, sb), (sb, sa)):
            j = getattr(shp, "_bake_j", None)
            if j is None:
                continue
            b = shp.body
            vn = abs(b.velocity.dot(arb.normal))
            ob = other.body
            if ob is not None and ob.body_type == pymunk.Body.DYNAMIC:
                vn = abs((b.velocity - ob.velocity).dot(arb.normal))
            if vn >= IMPACT_MIN and clock["t"] - last_hit[j] >= IMPACT_GAP:
                last_hit[j] = clock["t"]
                impacts.append({"t": round(clock["t"], 6), "body": j, "speed": round(float(vn), 3),
                                "with": "static" if other.collision_type == 1 else
                                f"head:{getattr(other, '_head', '')}" if other.collision_type == 3 else "body"})
    space.on_collision(None, None, begin=begin)
    total = n * sub
    order = sorted(range(len(bodies)), key=lambda j: (bodies[j]["t0"], j))
    nxt = 0
    for step in range(total + 1):
        t = step * dt
        while nxt < len(order) and bodies[order[nxt]]["t0"] <= t + 1e-9:
            j = order[nxt]
            bb = bodies[j]
            w, h = dims(bb)
            kind = SHAPES[bb["item"]][0]
            dens = SHAPES[bb["item"]][3] / 100.0
            body = pymunk.Body()
            if kind == "circle":
                shp = pymunk.Circle(body, w / 2)
            elif kind == "poly":
                shp = pymunk.Poly(body, bb["poly"])
            else:
                rr = min(w, h) * .08            # rounded corners; the radius grows the shape, so shrink first
                shp = pymunk.Poly.create_box(body, (max(1.0, w - 2 * rr), max(1.0, h - 2 * rr)), radius=rr)
            if bb["mass"] > 0:
                shp.mass = bb["mass"]
            else:
                shp.density = dens
            shp.elasticity = bb["bounce"]
            shp.friction = bb["friction"]
            shp.collision_type = 2
            shp.filter = pymunk.ShapeFilter(group=bb["src"] + 1)     # pieces of one burst never hit each other
            shp._bake_j = j
            body.position = (bb["x"], bb["y"])
            body.angle = bb["angle"]
            body.velocity = (bb["vx"], bb["vy"])
            body.angular_velocity = bb["spin"]
            space.add(body, shp)
            live[j] = body
            nxt += 1
        if step % sub == 0:
            f = step // sub
            if f < n:
                for j, body in enumerate(live):
                    if body is not None:
                        frames[f, j] = (body.position.x, body.position.y, body.angle, 1.0)
        if step < total:
            clock["t"] = (step + 1) * dt
            space.step(dt)


def _sim_builtin(bodies, segs, g, dt, sub, n, fps, frames, impacts, floor, walls):
    """Fallback without pymunk: point bodies with a radius, gravity, floor and wall bounces, rolling spin damp."""
    st = [None] * len(bodies)
    last_hit = [-1.0] * len(bodies)
    total = n * sub
    for step in range(total + 1):
        t = step * dt
        for j, bb in enumerate(bodies):
            if st[j] is None and bb["t0"] <= t + 1e-9:
                st[j] = [bb["x"], bb["y"], bb["angle"], bb["vx"], bb["vy"], bb["spin"]]
        if step % sub == 0 and step // sub < n:
            for j, s in enumerate(st):
                if s is not None:
                    frames[step // sub, j] = (s[0], s[1], s[2], 1.0)
        if step == total:
            break
        for j, s in enumerate(st):
            if s is None:
                continue
            bb = bodies[j]
            w, h = dims(bb)
            rad = min(w, h) / 2
            s[4] += g * dt
            s[0] += s[3] * dt
            s[1] += s[4] * dt
            s[2] += s[5] * dt
            if s[1] + rad > floor:
                s[1] = floor - rad
                if s[4] > 0:
                    if s[4] >= IMPACT_MIN and (step + 1) * dt - last_hit[j] >= IMPACT_GAP:
                        last_hit[j] = (step + 1) * dt
                        impacts.append({"t": round((step + 1) * dt, 6), "body": j, "speed": round(s[4], 3),
                                        "with": "static"})
                    s[4] = -s[4] * bb["bounce"]
                    if abs(s[4]) < 60:
                        s[4] = 0.0
                    s[3] *= max(0.0, 1 - bb["friction"] * .35)
                    s[5] = s[3] / max(rad, 1e-3)
            if walls:
                for wx, sg in ((0.0, 1), (float(W), -1)):
                    if (s[0] - wx) * sg < rad:
                        s[0] = wx + sg * rad
                        s[3] = abs(s[3]) * sg * bb["bounce"]


def digest(frames, impacts):
    h = hashlib.sha1(np.ascontiguousarray(frames, np.float64).tobytes())
    h.update(json.dumps(impacts, sort_keys=True).encode())
    return h.hexdigest()


def bake(spec, d, fps, floor, spawns=None):
    """Bake one shot's physics -> dict(bodies, frames (n, nb, 4), impacts, floor, hash, engine). Pure function of
    its inputs (deterministic)."""
    bodies = expand(spec, d, spawns or {})
    sim = simulate(spec, bodies, d, fps, floor)
    return {"bodies": bodies, "frames": sim["frames"], "impacts": sim["impacts"], "floor": floor, "fps": fps,
            "d": d, "engine": sim["engine"], "substeps": sim["substeps"], "hash": digest(sim["frames"], sim["impacts"]),
            "version": VERSION}


# ------------------------------------------------------------------ drawing (flat style)
def draw_body(c, bb, x, y, a, lw):
    from .flat import INK, src, darker, lighter, rrect_path, poly_path, ell_path, fill_ink, line
    item = bb["item"]
    r = bb["r"]
    c.save(); c.translate(x, y); c.rotate(a)
    w, h = dims(bb)
    if item in RIG_ITEMS:
        from . import rig
        ox, oy = measured(item)[0]
        c.translate(-ox * r, -oy * r)
        rig.draw_item(c, item, r, lw)
    elif item == "debris":
        col = bb.get("color") or ("b8a68a" if bb.get("shade", .5) > .4 else "8f7f68")
        poly_path(c, bb["poly"]); fill_ink(c, col, lw * .8)
        poly_path(c, [(px * .45 + r * .15, py * .45 + r * .15) for px, py in bb["poly"]])
        src(c, lighter(col, .2)); c.fill()
    else:
        # drawn from data (engine/shapes.py): book, ball, chalk, slipper, box, brick and any new physics item
        items_mod.draw_phys(c, item, r, w, h, lw, {"color": bb.get("color") or None})
    c.restore()


ITEM_CENTRE = {}        # item -> (x, y) centre of the rig drawing about its origin, in hand radii (measured once)
ITEM_SIZE = {}          # item -> (w, h) of the rig drawing in hand radii (ink excluded)


_MEASURED = {}          # (item, engine revision) -> (centre, size): an item with a `rev1:` drawing measures twice


def _measure(item):
    import cairo
    from . import rig
    rs = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
    cc = cairo.Context(rs)
    rig.draw_item(cc, item, 100.0, 4.0)
    x, y, w, h = rs.ink_extents()
    return ((x + w / 2) / 100.0, (y + h / 2) / 100.0), (max(.3, (w - 4.0) / 100.0), max(.3, (h - 4.0) / 100.0))


def measured(item):
    """(centre, size) in hand radii of a rig item's drawing as the reel being drawn draws it (engine/compat.py: a
    reel at engine_rev 1 keeps an upgraded item's old drawing, and so its old collision box)."""
    from . import compat
    key = (item, 2 if compat.modern() else 1)
    if key not in _MEASURED:
        _MEASURED[key] = _measure(item)
    return _MEASURED[key]


def _measure_items():
    for item in RIG_ITEMS:
        ITEM_CENTRE[item], ITEM_SIZE[item] = _measure(item)
        _MEASURED[(item, 2)] = (ITEM_CENTRE[item], ITEM_SIZE[item])


_measure_items()


# ------------------------------------------------------------------ schema
def check(where, ph, v2, errs, warns, cast_ids=()):
    if ph is None:
        return
    if not v2:
        warns.append(f"{where}: physics needs format: 2 (ignored)")
        return
    if not isinstance(ph, dict):
        errs.append(f"{where}: physics must be a mapping {{bodies: [...], floor, walls, gravity}}")
        return
    for k in ph:
        if k not in PHYS_KEYS:
            warns.append(f"{where}: physics: unknown key '{k}' (ignored)")
    fl = ph.get("floor")
    if fl is not None and fl != "ground" and (isinstance(fl, bool) or not isinstance(fl, (int, float))):
        errs.append(f"{where}: physics floor must be a y in design px (0-1280) or 'ground'")
    for k in ("gravity", "substeps", "seed"):
        if k in ph and (isinstance(ph[k], bool) or not isinstance(ph[k], (int, float))):
            errs.append(f"{where}: physics {k} must be a number")
    hd = ph.get("heads")
    if hd is not None:
        if not isinstance(hd, list) or not all(isinstance(w, str) for w in hd):
            errs.append(f"{where}: physics heads must be a list of character ids (their heads stop falling things)")
        elif cast_ids:
            for w in hd:
                if w not in cast_ids:
                    errs.append(f"{where}: physics heads '{w}' is not in the shot's cast")
    sf = ph.get("surfaces")
    if sf is not None and (not isinstance(sf, list) or not all(isinstance(s, list) and len(s) == 4 for s in sf)):
        errs.append(f"{where}: physics surfaces must be a list of [x0, y0, x1, y1]")
    bodies = ph.get("bodies")
    if not isinstance(bodies, list) or not bodies:
        errs.append(f"{where}: physics needs bodies: [{{item, at, x, y | from, v, spin}}]")
        return
    from .anim import valid_tspec
    for j, b in enumerate(bodies):
        bw = f"{where}, physics body {j + 1}"
        if not isinstance(b, dict):
            errs.append(f"{bw}: must be a mapping")
            continue
        for k in b:
            if k not in BODY_KEYS and not str(k).startswith("_"):
                warns.append(f"{bw}: unknown key '{k}' (ignored)")
        bi = body_item(b.get("item", "box"))
        if bi is None:
            errs.append(f"{bw}: unknown item '{b.get('item')}'. Allowed: {', '.join(ITEMS)}")
        elif bi != b.get("item", "box"):
            warns.append(f"{bw}: item '{b.get('item')}' read as '{bi}'")
        if "at" in b and not valid_tspec(b["at"]):
            errs.append(f"{bw}: bad at time {b['at']!r}")
        v = b.get("v")
        if v is not None and (not isinstance(v, list) or len(v) != 2 or
                              not all(isinstance(q, (int, float)) and not isinstance(q, bool) for q in v)):
            errs.append(f"{bw}: v must be [vx, vy] in design px per second")
        for k in ("x", "y", "spin", "angle", "size", "scale", "mass", "bounce", "friction", "count", "speed",
                  "spread"):
            if k in b and (isinstance(b[k], bool) or not isinstance(b[k], (int, float))):
                errs.append(f"{bw}: {k} must be a number")
        who, _ = from_who(b)
        if b.get("from") is not None and not who:
            errs.append(f"{bw}: from must be a character id or {{who, hand}}")
        elif who and cast_ids and who not in cast_ids:
            errs.append(f"{bw}: from '{who}' is not in the shot's cast")
        if not who and ("x" not in b or "y" not in b):
            warns.append(f"{bw}: no from and no x / y: spawned at the frame centre top")
        if b.get("release") and not who:
            errs.append(f"{bw}: release needs from: <character id>")
