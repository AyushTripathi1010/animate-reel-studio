"""v2 staging (format-2 episodes): full-body flat characters in safe-zone layout slots.

S3 of docs/SKILL_GAP_ANALYSIS.md. Every shot type has fixed slots: (face x, face y of a reference young adult,
scale, tilt, z). A slot's scale stands for its distance from the camera, and the layouts obey perspective: a nearer
slot (higher z) is at least as large and stands at least as low on screen as a farther one, and slots with the same
scale are at the same distance (tests/test_engine_v2_look.py checks every layout). All characters in one slot row
use the slot scale, so their real heights show (shorter characters' faces sit lower). Explicit cast `x`/`y` keep the
legacy meaning (centre of the face, design pixels).

Floor contact: every location with a floor has a stand line (bg2.STAND, design y of the back edge of the floor where
feet can stand; `bg: {floor: y|false}` overrides it per shot). A character whose feet would end above that line, on
the wall or the furniture, is planted on it; when that pushes the face below the safe box the character is scaled up
about the feet (nearer the camera) rather than lifted off the floor. `floor: false` on a cast entry opts out (someone
on a bed, a wall, a branch).

Safe framing: after placing a character, its face box is kept inside the platform safe box (docs/PLATFORM_SPECS.md,
x 65-950, y 269-1248 at 1080x1920) for the largest camera zoom the shot will use (preset zoom punch, push-in,
pans, shake), so the face stays safe through the whole shot. A cast entry can opt out with `safe: false`;
characters entering or leaving the frame are not clamped while they move.
"""
import math

from . import W, H, rig, flat, bg2
from .anim import val, tsec
from .shots import LOOKS

K0 = 1.3                          # design px per rig unit at slot scale 1.0 (a head is ~210 px tall)
SAFE = (65 / 1080 * W, 269 / 1920 * H, 950 / 1080 * W, 1248 / 1920 * H)   # design-space safe box
MARGIN = 6.0
ZOOM_C = (W / 2, H * .45)
_REF = None

# default body pose per shot type when the cast entry gives no gesture
TYPE_GESTURE = {"phone-screen": "texting"}

# slot = (face x, face y for a height-1.0 adult, scale, tilt, z)
LAYOUTS = {
    "close-up": [(330, 570, 1.4, 0, 0), (548, 720, .64, 0, -1)],
    "reaction": [(330, 560, 1.7, 0, 0)],
    "two-shot": [(180, 610, .86, 0, 0), (480, 610, .86, 0, 0)],
    # face-off: two facing each other at the back, the third in the foreground between them (nearer = bigger)
    "face-off": [(160, 480, .78, .08, 0), (500, 480, .78, -.08, 0), (330, 740, .82, 0, 1)],
    # group: speaker in front, two flanking a step behind, the fourth farthest back between the speaker and the
    # left one, so the speaker's head never hides the face
    "group": [(330, 670, .92, 0, 1), (125, 560, .68, 0, 0), (540, 560, .68, 0, 0), (225, 440, .62, 0, -1)],
    "doorway": [(330, 560, 1.1, 0, 0)],
    "phone-screen": [(330, 380, 1.0, 0, 0)],
}
WIDE = {1: [(330, 560, .75)], 2: [(215, 560, .72), (445, 560, .72)],
        3: [(135, 590, .58), (330, 580, .58), (525, 590, .58)],
        4: [(110, 600, .55), (255, 590, .55), (400, 590, .55), (545, 600, .55)]}


def ref_head_height():
    global _REF
    if _REF is None:
        _REF = rig.head_centre_height(rig.build({"id": "ref"}))
    return _REF


def slot_v2(shot_type, i, n):
    if shot_type == "wide" or shot_type not in LAYOUTS:
        row = WIDE.get(min(max(n, 1), 4))
        if i < len(row):
            x, y, s = row[i]
            return (x, y, s, 0, 0)
    sl = LAYOUTS.get(shot_type, LAYOUTS["close-up"])
    if i < len(sl):
        return sl[i]
    k = i - len(sl)
    return (110 + (k * 160) % 480, 430, .45, 0, -1)


# ------------------------------------------------------------------ camera reach (for safe framing)
def max_zoom(shot, preset, d):
    """Largest zoom and horizontal/vertical drift the camera will apply during the shot."""
    z, dx, dy = 1.0, 0.0, 0.0
    zp = preset.get("zoom_punch", {}) or {}
    if shot.get("zoom_punch", True):
        z *= 1 + float(zp.get("strength", 0)) + max(0.0, float(zp.get("drift", 0)) * d)
    cams = [shot.get("camera", "static")] + [ph.get("camera") for ph in shot.get("phases") or [] if ph.get("camera")]
    zc = 1.0
    for cam in cams:
        move, amount = (cam.get("move", "static"), cam.get("amount")) if isinstance(cam, dict) else (cam or "static", None)
        if move in ("push-in", "pull-out"):
            zc = max(zc, 1 + (amount or .1))
        elif move == "slow-zoom":
            zc = max(zc, 1 + (amount or .04))
        elif move in ("pan-left", "pan-right"):
            zc = max(zc, 1.12)
            dx = max(dx, float(amount or 50))
        elif move == "zoom-punch":
            zc = max(zc, 1 + (amount or .2))
        elif move == "shake":
            a = 10 if amount is None else float(amount)
            dx, dy = max(dx, a * 1.3), max(dy, a * .8)
    return z * zc, dx, dy


def allowed_box(zoom, dx, dy):
    """Design-space box a face may occupy before the camera so it stays in SAFE after the camera."""
    cx, cy = ZOOM_C
    x0, y0, x1, y1 = SAFE
    return (cx + (x0 - cx) / zoom + dx / zoom + MARGIN, cy + (y0 - cy) / zoom + dy / zoom + MARGIN,
            cx + (x1 - cx) / zoom - dx / zoom - MARGIN, cy + (y1 - cy) / zoom - dy / zoom - MARGIN)


def fit(box, allowed):
    """-> (shift x, shift y, scale factor) that puts box inside allowed (shrinks only if it cannot fit)."""
    bw, bh = box[2] - box[0], box[3] - box[1]
    aw, ah = allowed[2] - allowed[0], allowed[3] - allowed[1]
    k = min(1.0, aw / bw if bw > 0 else 1.0, ah / bh if bh > 0 else 1.0)
    sx = sy = 0.0
    if k < 1.0:
        return 0.0, 0.0, k
    if box[0] < allowed[0]:
        sx = allowed[0] - box[0]
    elif box[2] > allowed[2]:
        sx = allowed[2] - box[2]
    if box[1] < allowed[1]:
        sy = allowed[1] - box[1]
    elif box[3] > allowed[3]:
        sy = allowed[3] - box[3]
    return sx, sy, 1.0


# ------------------------------------------------------------------ placement
def _facing(st, target):
    """(f, ht) from where the character looks. target: design point or None (camera)."""
    if target is None:
        f = .08 if st["x"] < W / 2 - 20 else (-.08 if st["x"] > W / 2 + 20 else 0.0)
        return f, f
    dx = target[0] - st["face"][0]
    if abs(dx) < 30:
        return 0.0, 0.0
    sg = 1.0 if dx > 0 else -1.0
    return .3 * sg, .5 * sg


def _look_target(spec, st, others, speaker):
    """Design point the pupils aim at (None = the camera)."""
    if spec in ("center", "camera"):
        return None
    if isinstance(spec, list) and spec and all(isinstance(k, dict) and "look" in k for k in spec):
        spec = spec[0].get("look")
    if isinstance(spec, dict) and "at" in spec:
        spec = "at:" + str(spec["at"])
    if isinstance(spec, str) and spec.startswith("at:"):
        o = others.get(spec[3:].strip())
        return o["face"] if o else None
    if isinstance(spec, str) and spec in LOOKS:
        v = LOOKS[spec]
        return (st["face"][0] + v[0] * 400, st["face"][1] + v[1] * 400)
    if isinstance(spec, (list, tuple)) and len(spec) == 2:
        try:
            return (st["face"][0] + float(spec[0]) * 400, st["face"][1] + float(spec[1]) * 400)
        except (TypeError, ValueError):
            return None
    # auto: listeners look at the speaker, the speaker at the nearest other character
    cands = [o for k, o in others.items()]
    if not cands:
        return None
    if st["who"] != speaker and speaker in others:
        return others[speaker]["face"]
    return min(cands, key=lambda o: abs(o["x"] - st["x"]))["face"]


def stand_line(bgname, bgp=None):
    """Design y of the back edge of the floor where feet can stand, or None (no floor: sky, abstract, phone)."""
    if isinstance(bgp, dict) and "floor" in bgp:
        v = bgp["floor"]
        if v is None or v is False:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            pass
    return bg2.stand_line(bgname)


# gestures whose hand IS the key action (skill: key action inside the safe box): a thumbs-up, a point, a wave,
# something held up. Their hands join the face in the horizontal safe fit. Whole-body reactions (hands-up, shrug,
# open arms, cower) are body language, not key action: their hands may reach past the safe edge, as before.
ACTION_GESTURES = {"point", "point-up", "thumbs-up", "wave", "phone", "snatch", "texting", "hold"}
_ACT_CACHE = {}


def action_ext(st, type_gesture=None):
    """-> (x0, x1) in rig units relative to the feet: horizontal reach of the gesture hands (and anything held) in
    the shot's pose, or None when the pose has no key-action hand. Evaluated at t=0 so the fit does not jitter."""
    C = st["C"]
    if C["kind"] != "human":
        return None
    entry = st.get("entry") or {}
    item = entry.get("held")
    kw = _pose_kw(dict(st, look=None, mouth=0.0, t=0.0, type_gesture=type_gesture,
                       held_item=str(item) if item else None, reach=None))
    key = (C["id"], round(kw["f"], 3), round(kw["ht"], 3), kw["mood"], kw["gesture"], kw["side"], kw["item"],
           round(kw["tilt"], 3), kw.get("crouch"), kw.get("weight"))
    if key in _ACT_CACHE:
        return _ACT_CACHE[key]
    pose = rig.make_pose(C, **kw)
    out = None
    if pose.get("gesture") in ACTION_GESTURES:
        J = rig.solve(C, pose)
        a = rig.anchors(C, J, pose)
        xs = []
        for i, s_ in enumerate("RL"):
            if pose["hand_kind"].get(s_, "relax") != "relax":
                xs += [a["hands"][i][0], a["hands"][i][2]]
        for _, b in a["held"]:
            xs += [b[0], b[2]]
        if xs:
            out = (min(xs) - 4.0, max(xs) + 4.0)
    if len(_ACT_CACHE) > 4096:
        _ACT_CACHE.clear()
    _ACT_CACHE[key] = out
    return out


def fit_box(C, x, ground, k, f, ht, ext=None):
    """Face box (rest_face_box) widened to the key-action hands' horizontal reach."""
    b = rest_face_box(C, x, ground, k, f, ht)
    if ext is None:
        return b
    return (min(b[0], x + ext[0] * k), b[1], max(b[2], x + ext[1] * k), b[3])


def plant(C, x, ground, k, f, ht, floor, allowed, ext=None):
    """Feet on the floor: -> (x, ground, k). A character standing above the stand line is moved down onto it; if
    its face would then leave the safe box at the bottom, it grows about the feet (comes nearer the camera) instead
    of being lifted back off the floor. If the face cannot fit at all the safe box wins (the caller flags it)."""
    if floor is None or ground >= floor - .01:
        return x, ground, k, False
    a = rest_face_box(C, 0.0, 0.0, 1.0, f, ht)          # face box relative to the feet, per unit of k
    ground = floor
    kmin = (floor - allowed[3]) / -a[3] if a[3] < 0 else k     # face bottom inside the box
    kmax = (floor - allowed[1]) / -a[1] if a[1] < 0 else k     # face top inside the box
    conflict = kmin > kmax
    if k < kmin:
        k = min(kmin * 1.002, kmax) if not conflict else kmin
    elif k > kmax and not conflict:
        k = kmax
    box = fit_box(C, x, ground, k, f, ht, ext)
    sx, _, _ = fit(box, (allowed[0], -1e9, allowed[2], 1e9))
    return x + sx, ground, k, conflict


def _kband(C, f, ht, ground, allowed):
    """Scales k for which a figure standing at `ground` keeps its face box inside `allowed` vertically."""
    a = rest_face_box(C, 0.0, 0.0, 1.0, f, ht)            # relative to the feet, per unit of k
    kmin = (ground - allowed[3]) / -a[3] if a[3] < 0 else 0.0
    kmax = (ground - allowed[1]) / -a[1] if a[1] < 0 else 1e9
    return kmin, kmax


def _frame_row(members, allowed, floor, tg):
    """Safe framing and floor planting for one row of characters (one member: a single character).

    1. If any face (with its key-action hands) is too big for the safe box, the whole row shrinks by the same
       factor about one common line, so equal grounds stay equal.
    2. Each member then shifts on its own to keep its face in the box.
    3. A row standing above the location's stand line is planted on it; if that pushes a face below the safe box
       the row grows about its feet (comes nearer the camera) by one shared factor. Nobody is lifted off the floor.
    Writes root, k, floor and floor_conflict to each member."""
    P = []
    for st in members:
        entry = st.get("entry") or {}
        ox, oy = st["eoff"]
        safe = entry.get("safe", True) is not False
        P.append(dict(st=st, C=st["C"], bx=st["root"][0] - ox, by=st["root"][1] - oy, safe=safe,
                      ext=action_ext(st, tg) if safe else None,
                      planted=entry.get("floor", True) is not False and floor is not None))
    k = min(p["st"]["k"] for p in P)

    def fb(p, k_):
        return fit_box(p["C"], p["bx"], p["by"], k_, p["st"]["f"], p["st"]["ht"], p["ext"])
    # 1. one scale for the row
    sk = 1.0
    for p in P:
        if p["safe"]:
            sk = min(sk, fit(fb(p, k), allowed)[2])
    if sk < 1.0:
        sk *= .995                          # float slack: the re-fit below must only shift
        boxes = [fb(p, k) for p in P]
        cy = sum((b[1] + b[3]) / 2 for b in boxes) / len(boxes)
        for p, b in zip(P, boxes):
            fx = (b[0] + b[2]) / 2
            p["bx"], p["by"] = fx + (p["bx"] - fx) * sk, cy + (p["by"] - cy) * sk
        k *= sk
    # 2. shifts per member (a short member, a dog, may have to step back to keep its face in the box; the row keeps
    #    its one scale, so every face height above its own feet still follows the character's height)
    for p in P:
        if p["safe"]:
            sx, sy, _ = fit(fb(p, k), allowed)
            p["bx"] += sx
            p["by"] += sy
    # 3. floor contact for the row
    conflict = False
    pl = [p for p in P if p["planted"]]
    if pl and any(p["by"] < floor - .01 for p in pl):
        kmin, kmax = 0.0, 1e9
        for p in pl:
            p["by"] = max(p["by"], floor)
            if p["safe"]:
                a, b = _kband(p["C"], p["st"]["f"], p["st"]["ht"], p["by"], allowed)
                kmin, kmax = max(kmin, a), min(kmax, b)
        conflict = kmin > kmax
        if k < kmin:
            k = min(kmin * 1.002, kmax) if not conflict else kmin
        elif k > kmax and not conflict:
            k = kmax
        for p in P:
            if p["safe"]:
                sx, _, _ = fit(fb(p, k), (allowed[0], -1e9, allowed[2], 1e9))
                p["bx"] += sx
    for p in P:
        st = p["st"]
        st["k"] = k
        st["root"] = [p["bx"] + st["eoff"][0], p["by"] + st["eoff"][1]]
        st["floor"] = floor if p["planted"] else None
        if p["planted"]:
            st["floor_conflict"] = conflict


def place_cast(cast, shot, view, R, t, d, bgname=None, bgp=None):
    """Turn resolve_cast() entries (legacy face-centre x/y and scale s) into rig placements. Adds to each entry:
    C, k, root (x, ground), f, ht, look (rig units), face_box / face_rest (design), floor (stand line or None), and
    fixes x/y/s for props."""
    rigs = R["rigs"]
    preset = R["preset"]
    href = ref_head_height()
    zoom, zdx, zdy = max_zoom(shot, preset, d)
    allowed = allowed_box(zoom, zdx, zdy)
    floor = stand_line(bgname if bgname is not None else (view.get("background") or shot.get("background")),
                       bgp if bgp is not None else (view.get("bg") or shot.get("bg")))
    out = []
    for st in cast:
        C = rigs.get(st["who"])
        if C is None:
            continue
        k = st["s"] * K0
        hc = rig.head_centre_height(C)
        entry = st.get("entry") or {}
        for key in ("crouch", "weight"):
            if key in entry:
                st[key] = float(val(entry[key], t, d))
        st["eoff"] = list(st.get("eoff") or (0.0, 0.0))
        st["row"] = False
        if "ground" in entry:
            # S4: stand on an explicit ground line (design y of the feet); same-scale characters with one ground
            # stand in one row and show their real heights
            ground = float(val(entry["ground"], t, d)) + st["eoff"][1]
            st["row"] = True
        elif "y" not in entry and "position" not in entry:
            # a slot row: every character's feet on the row's ground line (the slot's y is the face of a
            # reference young adult), so shorter characters' faces sit lower
            ground = st["y"] + href * k
            st["row"] = True
        else:
            ground = st["y"] + hc * k
        st.update(C=C, k=k, root=[st["x"], ground], face=(st["x"], ground - hc * k))
        out.append(st)
    by = {}
    for st in out:
        by.setdefault(st["who"], st)
    speaker = shot.get("speaker")
    for st in out:
        others = {k_: v for k_, v in by.items() if v is not st}
        target = _look_target(st.get("look_spec"), st, others, speaker)
        f, ht = _facing(st, target)
        if st.get("flip"):
            f, ht = -f, -ht
        entry = st.get("entry") or {}
        if "facing" in entry:
            f = ht = max(-1.0, min(1.0, float(val(entry["facing"], t, d))))
        st["f"], st["ht"] = f, ht
        st["target"] = target
    # safe framing on the resting layout position (enter/exit offsets removed), the same shift moves the actual
    # position, so a character slides in to a safe spot. Characters standing in one row (same slot scale and z, or
    # the same explicit `ground`) are framed together: one scale and one vertical shift for the whole row, so their
    # real heights still show (S4: face-height ratio = height ratio for everyone at one depth).
    tg = TYPE_GESTURE.get(view.get("type") or shot.get("type"))
    groups = {}
    for st in out:
        key = ("row", round(st["s"], 4), st["z"]) if st.get("row") else ("solo", id(st))
        groups.setdefault(key, []).append(st)
    for members in groups.values():
        _frame_row(members, allowed, floor, tg)
    for st in out:
        C, k = st["C"], st["k"]
        hc = rig.head_centre_height(C)
        st["face_rest"] = rest_face_box(C, st["root"][0] - st["eoff"][0], st["root"][1] - st["eoff"][1], k,
                                        st["f"], st["ht"])
        st["x"], st["y"] = st["root"][0], st["root"][1] - hc * k
        st["face"] = (st["x"], st["y"])
        st["s"] = 80 * k / 175          # legacy-equivalent scale for props anchored to a character (`of:`)
    for st in out:
        st["type_gesture"] = tg
    _hand_off(out, shot, t, d)
    # aim the pupils at the (clamped) faces they look at
    for st in out:
        tg = None
        if st["target"] is not None:
            others = {k_: v for k_, v in by.items() if v is not st}
            tg = _look_target(st.get("look_spec"), st, others, speaker)
        if st.get("look_at") is not None:
            tg = st["look_at"]
        rx, ry = st["root"]
        st["look"] = None if tg is None else ((tg[0] - rx) / st["k"], (tg[1] - ry) / st["k"])
    return out


REACH_GESTURES = {"point", "snatch"}


def draw_order(cast):
    """Back-to-front drawing order: explicit z first, then lower feet (nearer the camera) in front. A character
    pointing or snatching towards someone at the same depth is drawn in front of them, so the arm reads as a point
    instead of vanishing behind the other body (a shoulder touch)."""
    def feet(s):
        return s["root"][1] - (s.get("eoff") or (0.0, 0.0))[1]
    order = sorted(cast, key=lambda s: (s["z"], feet(s)))
    for st in [s for s in order if s.get("C") is not None and s["C"]["kind"] == "human"]:
        g = _pose_kw(st)["gesture"]
        if g not in REACH_GESTURES:
            continue
        tgt = st.get("target")
        sgn = (1 if tgt[0] >= st["root"][0] else -1) if tgt is not None else (1 if st["f"] >= 0 else -1)
        i = order.index(st)
        last = None
        for j in range(i + 1, len(order)):
            o = order[j]
            if o["z"] != st["z"] or abs(feet(o) - feet(st)) > 40 * st["k"]:
                continue
            if (o["root"][0] - st["root"][0]) * sgn > 0:      # standing on the side the arm reaches to
                last = j
        if last is not None:
            order.insert(last, order.pop(i))
    return order


def _ease(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def _hand_off(out, shot, t, d):
    """Shot `pass: {item: phone, from: a, to: b, at: 1.2s, dur: .8}` (Remotion prototype staging): the giver holds
    the item, both near hands reach to ONE hand-off point between them, the item changes hands there (attached to
    the holder's actual hand every frame), both look at it, then the receiver pulls it back to the chest."""
    for st in out:                         # cast `held: phone` = holds it at the chest (unless a gesture is given)
        item = (st.get("entry") or {}).get("held")
        if item:
            st["held_item"] = str(item)
    spec = shot.get("pass")
    if not isinstance(spec, dict):
        return
    by = {}
    for st in out:
        by.setdefault(st["who"], st)
    a, b = by.get(spec.get("from")), by.get(spec.get("to"))
    if a is None or b is None or a["C"]["kind"] != "human" or b["C"]["kind"] != "human":
        return
    item = str(spec.get("item", "phone"))
    at = tsec(spec.get("at", .35), d) or 0.0
    dur = max(.2, float(spec.get("dur", .9)))
    u = (t - at) / dur
    if u < 0:
        a["held_item"] = item
        b.pop("held_item", None)
        return
    if u >= 1:
        b["held_item"] = item
        a.pop("held_item", None)
        return
    # one hand-off point: midway between them, at the shorter one's chest height
    chest = min(st["root"][1] - st["C"]["height"] * rig.STAND_HEIGHT * .6 * st["k"] for st in (a, b))
    M = ((a["root"][0] + b["root"][0]) / 2, chest)
    wa = _ease(u / .35) if u < .6 else 1 - _ease((u - .6) / .4)
    wb = _ease((u - .1) / .35) if u < .7 else 1 - _ease((u - .7) / .3)
    holder = a if u < .5 else b
    for st, w in ((a, wa), (b, wb)):
        lx, ly = (M[0] - st["root"][0]) / st["k"], (M[1] - st["root"][1]) / st["k"]
        has = st is holder
        st["reach"] = (lx, ly, w, "grip" if has else "open", item if has else None)
        st["look_at"] = M
        st.pop("held_item", None)


_BOX_CACHE = {}


def rest_face_box(C, x, ground, k, f, ht):
    key = (C["id"], round(f, 3), round(ht, 3))
    a = _BOX_CACHE.get(key)
    if a is None:
        pose = rig.make_pose(C, f=f, ht=ht, mood="idle", gesture="none", t=0.0, blink=0.0)
        J = rig.solve(C, pose) if C["kind"] == "human" else None
        a = rig.anchors(C, J, pose)["face"]
        # room for acting motion (breathing, bounce, jitter, a ghost's hover)
        pad = 10.0 + (20.0 if C["kind"] == "creature" else 0.0)
        a = (a[0] - pad, a[1] - pad, a[2] + pad, a[3] + pad)
        if len(_BOX_CACHE) > 4096:
            _BOX_CACHE.clear()
        _BOX_CACHE[key] = a
    return (x + a[0] * k, ground + a[1] * k, x + a[2] * k, ground + a[3] * k)


def scene_light(shot, view, preset):
    dr = preset.get("direction") if isinstance(preset.get("direction"), dict) else {}
    spec = view.get("light") or shot.get("light") or dr.get("light")
    return flat.light_vec(spec)


def scene_rim(shot, view, preset, bgname, dark_bgs):
    dr = preset.get("direction") if isinstance(preset.get("direction"), dict) else {}
    r = view.get("rim", shot.get("rim", dr.get("rim", "auto")))
    col = dr.get("rim_color", "fff1d0")
    if r is True or r == "on":
        return col
    if r == "auto":
        L = preset.get("lighting") or {}
        if bgname in dark_bgs or float(L.get("darkness", 0) or 0) >= .2 or (view.get("bg") or {}).get("dark", 0):
            return col
    if isinstance(r, str) and r not in ("auto", "off", "none") and len(r.lstrip("#")) in (6, 8):
        return r
    return None


def _pose_kw(st):
    gesture = st["gesture"]
    given = st.get("gesture_given", False)
    if gesture == "none" and not given:
        gesture = None                       # v2: no explicit gesture = the mood's default body pose
    if gesture is None and st.get("type_gesture") and st["C"]["kind"] == "human":
        gesture = st["type_gesture"]         # the shot type's natural pose (phone-screen: on the phone)
    item = st.get("held_item")
    if item and (not given or gesture in (None, "none")):
        gesture = "hold"                     # holding something at the chest, fingers over it (an explicit
                                             # `gesture: none` must not drop the object: it would vanish)
    kw = dict(f=st["f"], ht=st["ht"], mood=st["mood"], gesture=gesture, side=st["side"], t=st["t"],
              look=st["look"], talk=st["mouth"], tilt=st.get("tilt", 0.0), reach=st.get("reach"), item=item)
    for k in ("crouch", "weight"):
        if st.get(k) is not None:
            kw[k] = st[k]
    return kw


def posed(st):
    """(pose, J) of a placed cast entry, computed once per frame and shared by the shadow layer, the drawing and
    the telemetry (the three always agree)."""
    key = (st["t"], st["f"], st["ht"], st["mood"], st.get("mouth"), st.get("reach"), st.get("held_item"),
           tuple(st["look"]) if st.get("look") is not None else None, st.get("crouch"), st.get("weight"))
    hit = st.get("_posed")
    if hit is not None and hit[0] == key:
        return hit[1], hit[2]
    C = st["C"]
    pose = rig.make_pose(C, **_pose_kw(st))
    J = rig.solve(C, pose) if C["kind"] == "human" else None
    st["_posed"] = (key, pose, J)
    return pose, J


def anchors_for(st):
    """Design-space boxes of a placed character (same pose as draw_character, nothing drawn), plus its rig record
    (joints, soles, ground, head centre; design space) under "rig"."""
    C, k = st["C"], st["k"]
    x, ground = st["root"]
    pose, J = posed(st)
    a = rig.anchors(C, J, pose)

    def tr(b):
        return (x + b[0] * k, ground + b[1] * k, x + b[2] * k, ground + b[3] * k)

    def tp(p):
        return (x + p[0] * k, ground + p[1] * k)
    r = rig.rig_record(C, J, pose)
    rr = {"k": k, "ground": ground + r["ground"] * k, "sole": [ground + v * k for v in r["sole"]], "air": r["air"],
          "crouch": r.get("crouch", 0.0),
          "head": tp(r["head"]), "crown": ground + r["crown"] * k,
          "joints": {n: [tp(p) for p in v] for n, v in r["joints"].items()},
          "bones": {n: v * k for n, v in r["bones"].items()}}
    return {"face": tr(a["face"]), "body": tr(a["body"]), "hands": [tr(b) for b in a["hands"]],
            "feet": [tr(b) for b in a["feet"]], "held": [(n, tr(b)) for n, b in a["held"]],
            "gesture": pose.get("gesture", "none"), "rig": rr}


SHADOW = ("000000", .16)
SHADOW_TYPES = ("wide", "two-shot", "group", "face-off", "doorway")


def shadow_for(st, view, floor_line):
    """Ground shadow colour for a placed character or None: everyone standing on a location floor gets one; on
    floorless backgrounds only the full-figure shot types do (as before). `floor: false` cast entries (on a bed, a
    wall) cast none."""
    entry = st.get("entry") or {}
    if entry.get("floor", True) is False or entry.get("shadow", True) is False:
        return None
    if st.get("floor") is not None or (floor_line is None and view.get("type") in SHADOW_TYPES):
        op = max(0.0, min(1.0, float(st.get("opacity", 1.0))))
        return (SHADOW[0], SHADOW[1] * op) if op > 0 else None
    return None


def draw_shadows(c, cast, light, view, floor_line):
    """The floor shadow layer: every shown character's ground shadows, drawn before any character, so a shadow
    lies on the floor and never paints over someone standing behind."""
    for st in cast:
        sh = shadow_for(st, view, floor_line)
        if sh is None:
            continue
        C, k = st["C"], st["k"]
        x, ground = st["root"]
        pose, J = posed(st)
        c.save(); c.translate(x, ground); c.scale(k, k)
        rig.draw_shadow(c, C, J, pose, light, sh)
        c.restore()


def draw_character(c, st, light, rim_col, shadow=None):
    """Draw one placed cast entry (st from place_cast) at design coordinates (ground shadows are a separate layer,
    draw_shadows)."""
    C, k = st["C"], st["k"]
    x, ground = st["root"]
    pose, J = posed(st)
    c.save(); c.translate(x, ground); c.scale(k, k)
    rig.draw(c, C, J, pose, flat.ink_width(k), light, rim_col, shadow=shadow)
    c.restore()
