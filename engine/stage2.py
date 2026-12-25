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

from . import W, H, rig, flat, bg2, walk as walk_mod, eyeline, contact, acting
from . import items as items_mod
from . import marks as _marks
from . import compat as _compat
from .anim import val, tsec, is_anim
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
ACTION_GESTURES = {"point", "point-up", "thumbs-up", "wave", "phone", "snatch", "texting", "hold", "hold-up"}
_ACT_CACHE = {}


ACT_MARGIN = 10.0     # S10: rig units of room left around a key-action hand for the idle sway / lean-ins


def action_ext(st, type_gesture=None):
    """-> (x0, x1) in rig units relative to the feet: horizontal reach of the gesture hands (and anything held) in
    the shot's pose, or None when the pose has no key-action hand. Evaluated at t=0 so the fit does not jitter."""
    C = st["C"]
    if C["kind"] != "human":
        return None
    entry = st.get("entry") or {}
    item = entry.get("held")
    # S10: the emotion's body at rest (no idle sway, listener beats or blend in progress); ACT_MARGIN then keeps
    # room for the idle sway and lean-ins
    emo = st.get("emo_rest")
    kw = _pose_kw(dict(st, look=None, mouth=0.0, t=0.0, type_gesture=type_gesture,
                       held_item=str(item) if item else None, reach=None, emo=emo, act_from=None, face_add=None,
                       gt=None))
    key = (C["id"], round(kw["f"], 3), round(kw["ht"], 3), kw["mood"], kw["gesture"], kw["side"], kw["item"],
           round(kw["tilt"], 3), kw.get("crouch"), kw.get("weight"),
           None if emo is None else tuple(round(float(v), 4) for _, v in sorted(emo.items())))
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
            m = 4.0 + (ACT_MARGIN if emo is not None else 0.0)
            out = (min(xs) - m, max(xs) + m)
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


def place_cast(cast, shot, view, R, t, d, bgname=None, bgp=None, allowed=None, walk_off=None):
    """Turn resolve_cast() entries (legacy face-centre x/y and scale s) into rig placements. Adds to each entry:
    C, k, root (x, ground), f, ht, look (rig units), face_box / face_rest (design), floor (stand line or None), and
    fixes x/y/s for props. allowed: design box the faces are fitted into (default: the platform safe box shrunk for
    the shot's camera moves); S5 camera framing stages in the world and passes an unbounded box (the framing camera
    keeps faces safe instead). walk_off(st) -> (x left, x right): design x just off the frame on the character's
    layer, for `walk: {from: off-left}` (default: the 720-wide design frame)."""
    rigs = R["rigs"]
    preset = R["preset"]
    href = ref_head_height()
    if allowed is None:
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
        if "crouch" in entry and is_anim(entry["crouch"]) and not isinstance(entry["crouch"], (int, float)):
            # an animated crouch: the stance is set once from its deepest value, so the planted feet stay put while
            # the knees bend (G2 known issue: a widening stance slid both feet outwards)
            st["stance_crouch"] = max(float(val(entry["crouch"], d * j / 24, d)) for j in range(25))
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
    inf = eyeline.info(R, shot)
    for st in out:
        others = {k_: v for k_, v in by.items() if v is not st}
        # S7: the look target over time (look keys, a cut turn): the eyes switch on the change frame, the head turns
        # at once, the body BODY_LEAD later (heads turn before bodies)
        segs = eyeline.segments(R, shot, st, d)
        st["look_changes"] = [t0 for t0, _ in segs[1:]]          # S10: the acting lean steps aside for turns
        j = max(q for q, (t0, _) in enumerate(segs) if t0 <= t + 1e-9)
        res = _resolve_look(segs[j][1], st, others, speaker, inf, R, shot)
        f, ht = _facing(st, res[0])
        st["turn"] = None
        st["look_t"] = None
        if j > 0:
            r0 = _resolve_look(segs[j - 1][1], st, others, speaker, inf, R, shot)
            f0, ht0 = _facing(st, r0[0])
            tc = segs[j][0]
            f1 = f
            f, ht, wh, wb = eyeline.blend(t, tc, f0, ht0, f, ht)
            st["look_t"] = t - tc
            tau = t - tc - eyeline.BODY_LEAD
            if tau > 0 and abs(f1 - f0) > 1e-6:
                st["turn"] = (f0, f1, tau)
        if st.get("flip"):
            f, ht = -f, -ht
            if st["turn"]:
                st["turn"] = (-st["turn"][0], -st["turn"][1], st["turn"][2])
        entry = st.get("entry") or {}
        if "facing" in entry:
            # an animated facing: the head follows it at once, the body BODY_LEAD later
            ht = max(-1.0, min(1.0, float(val(entry["facing"], t, d))))
            f = max(-1.0, min(1.0, float(val(entry["facing"], max(0.0, t - eyeline.BODY_LEAD), d))))
            st["turn"] = None
        if entry.get("back") is True and st["C"]["kind"] == "human":
            # Stage 0c: a back view on any shot (cast `back: true`): drawn from behind (rig.draw_back), no face, the
            # body square to the camera unless `facing:` turns it
            st["back"] = st["back_cast"] = True
            if "facing" not in entry:
                f, ht = 0.0, 0.0
                st["turn"] = None
        if entry.get("marks") is not None:
            st["marks_on"] = _marks.at(entry["marks"], t, d)     # Stage 0c face-mark switch (engine/marks.py)
        st["f"], st["ht"] = f, ht
        if "gesture_side" not in entry and res[1] and st.get("gesture") in AIM_GESTURES:
            # a gesture aimed at someone (a point, a wave) is made with the arm on the side the body faces: towards
            # the one looked at, not always the screen-right arm (other one-handed gestures keep the default side,
            # away from a neighbour in a tight row)
            st["side"] = "right" if f >= 0 else "left"
        st["target"] = res[0]
        st["look_key"] = segs[j][1]
        st["look_who"], st["look_virtual"] = res[1], res[2]
        # who that point belongs to (None: a direction or the camera): a walk compares live positions, not this
        # pre-framing, pre-walk point (G4 check: a stale target flipped a walker's head mid-walk)
        st["target_st"] = others.get(res[1]) if res[1] and not res[2] else None
    # safe framing on the resting layout position (enter/exit offsets removed), the same shift moves the actual
    # position, so a character slides in to a safe spot. Characters standing in one row (same slot scale and z, or
    # the same explicit `ground`) are framed together: one scale and one vertical shift for the whole row, so their
    # real heights still show (S4: face-height ratio = height ratio for everyone at one depth).
    if R.get("v2"):
        acting.apply(out, shot, t, d, R)     # S10: mood keys (waves), act blends, emotion body, idle, listeners
    tg = TYPE_GESTURE.get(view.get("type") or shot.get("type"))
    groups = {}
    for st in out:
        key = ("row", round(st["s"], 4), st["z"]) if st.get("row") else ("solo", id(st))
        groups.setdefault(key, []).append(st)
    for members in groups.values():
        _frame_row(members, allowed, floor, tg)
    contact.space(out, shot, d)          # S8/S9: contact pairs stand within reach (cheated for the whole shot)
    _walks(out, shot, R, t, d, walk_off)
    for st in out:
        C, k = st["C"], st["k"]
        hc = rig.head_centre_height(C)
        st["face_rest"] = rest_face_box(C, st["root"][0] - st["eoff"][0], st["root"][1] - st["eoff"][1], k,
                                        st["f"], st["ht"])
        st["x"], st["y"] = st["root"][0], st["root"][1] - hc * k
        st["face"] = (st["x"], st["y"])
        st["s"] = 80 * k / 175          # legacy-equivalent scale for props anchored to a character (`of:`)
    hold_up = bool(R.get("v2")) and shot.get("size") == "medium"
    tight = bool(R.get("v2")) and shot.get("size") == "close-up" and _compat.modern(R)   # Stage 0 (engine_rev 2)
    for st in out:
        st["type_gesture"] = tg
        if hold_up:
            st["hold_up"] = True
        if tight:
            st["tight"] = True               # a close-up: a held item beside the chin, a raised one at the ear
    # reach clearance first on the plain poses: the contact verbs build their before / after poses (where a hand
    # comes from and goes back to) from cleared poses, so an action never starts from a hand on the partner
    _reach_clearance(out)
    contact.apply(out, shot, t, d, R)    # S8/S9: give, handshake, hug, sit / stand (and cast `held:` items)
    _turn_steps(out)
    # aim the pupils at the (framed) faces they look at; S5 camera framing aims again on screen (aim(M_of))
    for st in out:
        st["_ctx"] = (speaker, inf, R, shot)
    aim(out)
    _reach_clearance(out)
    return out


AIM_GESTURES = ("point", "wave", "thumbs-up")


def _resolve_look(spec, st, others, speaker, inf, R, shot):
    """-> (design point or None, who or None, virtual) for a look spec of a placed character (S7). A character
    target not in the shot (a listener whose speaker is off screen, a speaker alone in a close-up) becomes a
    virtual target on the side where that character stands in the scene (eyeline.virtual_face)."""
    if spec in ("center", "camera"):
        return None, None, False
    if isinstance(spec, dict) and "at" in spec:
        spec = "at:" + str(spec["at"])
    who = None
    if isinstance(spec, str) and spec.startswith("at:"):
        who = spec[3:].strip()
    elif isinstance(spec, str) and spec in LOOKS:
        v = LOOKS[spec]
        return (st["face"][0] + v[0] * 400, st["face"][1] + v[1] * 400), None, False
    elif isinstance(spec, (list, tuple)) and len(spec) == 2 and not isinstance(spec[0], dict):
        try:
            return (st["face"][0] + float(spec[0]) * 400, st["face"][1] + float(spec[1]) * 400), None, False
        except (TypeError, ValueError):
            return None, None, False
    else:
        # auto: a listener looks at the speaker; the speaker at the one they answer, else the nearest character
        if speaker and st["who"] != speaker:
            who = speaker
        else:
            a = (inf or {}).get("addressee")
            if a and a != st["who"] and (a in others or not others):
                who = a
            elif others:
                o = min(others.values(), key=lambda o: abs(o["x"] - st["x"]))
                return o["face"], o["who"], False
    if not who or who == st["who"]:
        return None, None, False
    if who in others:
        return others[who]["face"], who, False
    oc = R.get("rigs", {}).get(who) if R else None
    side = eyeline.side_of(R, shot, st["who"], who) if oc is not None else 0
    if side:
        return eyeline.virtual_face(st, oc, side, st["k"]), who, True
    if others and spec in (None, "auto"):
        o = min(others.values(), key=lambda o: abs(o["x"] - st["x"]))
        return o["face"], o["who"], False
    return None, None, False


def eye_mid(st):
    """Design point between a placed character's eyes (its head centre when no eye is drawn)."""
    pose, J = posed(st)
    C, k = st["C"], st["k"]
    x, g = st["root"]
    pts = [e["c"] for e in rig.eye_points(C, J, pose)]
    if not pts:
        a = anchors_for(st)
        return a["rig"]["head"]
    return (x + k * sum(p[0] for p in pts) / len(pts), g + k * sum(p[1] for p in pts) / len(pts))


HP_GAIN = 1.5      # head pitch per sine of the eyeline's elevation, saturating softly (tanh): a steep look nears the
                   # full pitch, a level one barely tips the head (the features' shift is then fitted: rig.face_fit)


def aim(out, M_of=None, passes=3):
    """S7: aim every placed character's pupils and head pitch at its look target (see _aim_once). A target's eyes
    move a little with its own head pitch, so the aim is repeated until it settles (3 passes: < 0.1 deg)."""
    for _ in range(max(1, passes)):
        _aim_once(out, M_of)


def _aim_once(out, M_of=None):
    """S7: aim every placed character's pupils (and head pitch) at its look target. M_of(st) -> the character's
    design -> screen matrix (S5 camera framing: characters at different depths have different matrices, so the
    target's eyes are taken to the screen through the target's matrix and back into the looker's design space);
    None = one shared design space (staged shots)."""
    import cairo
    by = {}
    for st in out:
        by.setdefault(st["who"], st)
    for st in out:
        ctx = st.get("_ctx")
        tg = None
        if st.get("look_at") is not None:
            tg = st["look_at"]
        elif ctx is not None and st.get("look_key", "x") != "x":
            speaker, inf, R, shot = ctx
            others = {k_: v for k_, v in by.items() if v is not st}
            pt, who, virt = _resolve_look(st["look_key"], st, others, speaker, inf, R, shot)
            st["look_who"], st["look_virtual"] = who, virt
            if who and not virt and who in by:
                o = by[who]
                tg = eye_mid(o)
                # an over-the-shoulder foreground (drawn from behind, placed near the lens) is looked at where it
                # stands in the world: up at a taller mother, not down at the back of her head in the corner
                if M_of is not None and M_of(o) is not None and M_of(st) is not None and not o.get("back"):
                    sx, sy = M_of(o).transform_point(*tg)
                    inv = cairo.Matrix(*M_of(st))
                    inv.invert()
                    tg = inv.transform_point(sx, sy)
            else:
                tg = pt
        rx, ry = st["root"]
        if tg is None:
            st["look"] = None
            st["hp"] = 0.0
            st["look_pt"] = None
            continue
        st["look"] = ((tg[0] - rx) / st["k"], (tg[1] - ry) / st["k"])
        st["look_pt"] = tg
        # vertical eyeline: the head pitches towards a face above or below (sign and size from the elevation)
        e = eye_mid(st)
        dx, dy = tg[0] - e[0], tg[1] - e[1]
        n = math.hypot(dx, dy)
        st["hp"] = math.tanh(-dy / n * HP_GAIN) if n > 1e-6 and st["C"]["kind"] == "human" and \
            not st.get("back") else 0.0
        if st.get("look_at") is not None:
            st["look_who"], st["look_virtual"] = "item", False


def _turn_steps(out):
    """S7: a standing character whose body turns to the other side steps each foot in place (eyeline.turn_feet)."""
    for st in out:
        st.pop("turn_feet", None)
        tr = st.get("turn")
        if not tr or st.get("walk") or st["C"]["kind"] != "human":
            continue
        f0, f1, tau = tr
        if tau > eyeline.turn_window(f0, f1) + eyeline.body_dur(f0, f1):
            # long after the turn: the stance of the new facing (what stance_feet gives), nothing to override
            continue
        st["turn_feet"] = (f0, f1, tau)


CLEAR_GAP = 1.0       # hand radii of air left between a held-out hand and the neighbour it points at


def _reach_clearance(out):
    """S8 reach clearance: for every human, the nearest neighbour on each side whose head and torso are at the
    height of this character's arms on screen (and who is about as big: not someone far behind) sets a clearance
    line: the neighbour's near edge as posed this frame (face, shoulder or elbow with the arm's thickness) less a
    gap of CLEAR_GAP hand radii (every such neighbour, nearest first). rig.make_pose(clear=) pulls a pointing or
    spread hand back to the first line it can clear (one inside its own shoulder is someone overlapping it, staged
    in front or behind: the arm passes them), so a point at
    someone stops short of their face instead of poking it (G4 check: Sir's fingertip landed on Bunty's ear after
    his walk-in) and open arms do not reach across a walking partner's shoulder. The line follows the neighbour
    every frame (a walker arriving makes the pointer draw the finger back smoothly). G6: the same lines keep every
    free elbow out of the neighbour (rig._clear_elbows), and a hand with no room for an arm that reads folds down
    (a point becomes the raised finger). Run before the contact verbs (their before / after poses are cleared)
    and again after them."""
    hum = [st for st in out if st.get("C") is not None and st["C"]["kind"] == "human"]
    for st in hum:
        st.pop("clear", None)
    if len(hum) < 2:
        return
    # S10: the lines come from every neighbour's PLAIN pose (its gesture, not yet cleared), so no line depends on
    # another line: two neighbours throwing their arms out at once (a group reaction in a wave) share the space
    # between them in proportion to their reach instead of each folding at the other's already-folded arm (the
    # G6 two-pass lines flickered from frame to frame while both arms moved)
    lines = _clearance_lines(hum)
    for st in hum:
        if id(st) in lines:
            st["clear"] = lines[id(st)]


def _clearance_lines(hum):
    """{id(st): clear dict} from each neighbour's plain pose (stage2._reach_clearance): its body edge (face,
    shoulders with the arm's thickness) and how far its elbows / hands reach out beyond that edge on each side. When
    two neighbours' reaches overlap, the gap between their bodies is split in proportion to the reaches (continuous
    with the no-overlap case, where the line is the neighbour's arm)."""
    res = {}
    body, reach, reach_v, shx = {}, {}, {}, {}
    for o in hum:
        af = o.get("act_from")
        if af and not 0.0 <= af["w"] <= 1.0:
            # an acting move's anticipation / overshoot does not move the line (it would wobble the neighbour's
            # cleared arms back and forth): the reach is measured with the move's weight held inside [0, 1]
            o_ = dict(o, act_from=dict(af, w=max(0.0, min(1.0, af["w"]))))
            o_.pop("_posed", None)
            pose, J = posed(o_)
        else:
            pose, J = posed(o)          # no clear set yet: the plain pose
        a = rig.anchors(o["C"], J, pose)["face"]
        w = o["C"]["upper_w"] * .6
        x, ko = o["root"][0], o["k"]
        sx = [J["sh"][s_][0] for s_ in "RL"]
        b0 = min(a[0], min(sx) - w)
        b1 = max(a[2], max(sx) + w)
        ax = [p_[0] for s_ in "RL" for p_ in (J["elbow"][s_], J["hand"][s_])]
        body[id(o)] = (x + b0 * ko, x + b1 * ko)
        shx[id(o)] = (min(sx), max(sx))
        reach[id(o)] = (max(0.0, b0 - (min(ax) - w)) * ko, max(0.0, (max(ax) + w) - b1) * ko)
        ck = o.get("clip_kw") or {}
        if o.get("_verb_with") and ck.get("arms"):
            # G15: towards a two-person clip's partner the reach is the arms' own (the clip's arms left out,
            # continuous at the clip's ends): a slap's fast wind-up does not sweep the partner's clearance line
            # over its elbow in one frame (the elbow tucked in and out while the hand stood still)
            o2 = dict(o, clip_kw={k_: v_ for k_, v_ in ck.items() if k_ not in ("arms", "own", "item_w", "item_lift")})
            o2.pop("_posed", None)
            pose2, J2 = posed(o2)
            ax2 = [p_[0] for s_ in "RL" for p_ in (J2["elbow"][s_], J2["hand"][s_])]
            reach_v[id(o)] = (max(0.0, b0 - (min(ax2) - w)) * ko, max(0.0, (max(ax2) + w) - b1) * ko)
    for st in hum:
        k = st["k"]
        x0, g0 = st["root"]
        C = st["C"]
        arm = (g0 - rig.head_centre_height(C) * k, g0 - C["leg"] * k)          # head centre to hips (design y)
        clear = {}
        for o in hum:
            if o is st:
                continue
            Co, ko = o["C"], o["k"]
            if not .7 <= ko / k <= 1 / .7:
                continue
            go = o["root"][1]
            bd = (go - (rig.head_centre_height(Co) + Co["head_ry"]) * ko, go - Co["leg"] * ko)   # crown to hips
            if bd[0] > arm[1] or bd[1] < arm[0]:
                continue
            dx = o["root"][0] - x0
            if abs(dx) < 1e-6:
                continue
            sg = 1 if dx > 0 else -1
            mine = body[id(st)][1 if sg > 0 else 0]                 # my body edge towards them
            theirs = body[id(o)][0 if sg > 0 else 1]                # their body edge towards me
            pair = o["who"] in (st.get("_verb_with") or ())
            ex_m = (reach_v if pair and id(st) in reach_v else reach)[id(st)][1 if sg > 0 else 0]
            ex_t = (reach_v if pair and id(o) in reach_v else reach)[id(o)][0 if sg > 0 else 1]
            gap = sg * (theirs - mine)
            if ex_m + ex_t <= gap or ex_m + ex_t < 1e-6:
                near = theirs - sg * ex_t                           # their arm (or body) edge
            else:
                near = mine + sg * max(0.0, gap) * ex_m / (ex_m + ex_t)    # the overlap split by reach
            v = (near - x0) / k - sg * CLEAR_GAP * C["hand_r"]
            if pair:
                # G15: a two-person clip's partner reaches into this character's space on purpose (a slap's hand on
                # the cheek): the line towards it is never passed as an overlap (rig._clear_elbows passes a line
                # inside the shoulder): it stops at the shoulder, so the near elbow stays tucked at the side while
                # the partner's arm or a turn moves the line across it (no elbow out-tucked-out flip)
                edge = shx[id(st)][1 if sg > 0 else 0]
                v = edge + sg * max(sg * (v - edge), 1e-3)
            clear.setdefault(sg, []).append(v)
        if clear:
            # nearest first; the rig skips a line it cannot clear (someone overlapping) and stops at the next
            res[id(st)] = {s_: tuple(round(v, 3) for v in sorted(vs, key=lambda v: s_ * v))
                           for s_, vs in clear.items()}
    return res


def _walk_off_default(st):
    half = rig.figure_height(st["C"]) * walk_mod.OFF_HALF * st["k"]
    return (-walk_mod.OFF_MARGIN - half, W + walk_mod.OFF_MARGIN + half)


def _walks(out, shot, R, t, d, walk_off=None):
    """S6: cast entries with `walk:` (engine/walk.py). Plans each walk from the character's framed place (its
    mark) and scale, moves the root by the walk's offset (kept in eoff, like an enter move, so layout and camera
    framing see the mark), turns the body into the walk and sets the walk pose (planted feet, bob, arm swing,
    lean, settle sway). Walkers walking together are put out of step (walk.GAP of a step apart)."""
    walkers = [st for st in out if walk_mod.spec_of(st.get("entry")) is not None]
    if not walkers:
        return
    cache = R.setdefault("_walk", {})
    # walkers walking through the shot in one direction walk together: the leader's speed and cadence (the one a
    # track camera follows, else the first), each a share walk.GAP of a step out of step with the one before
    specs = {id(st): walk_mod.spec_of(st["entry"]) for st in walkers}
    cam = shot.get("camera") if isinstance(shot.get("camera"), dict) else {}
    groups = {}
    for st in walkers:
        sp = specs[id(st)]
        if not any(k in sp for k in ("from", "to", "end")) and st["C"]["kind"] == "human":
            groups.setdefault(str(sp.get("dir", "right")), []).append(st)
    for g in groups.values():
        if len(g) < 2:
            continue
        lead = next((st for st in g if cam.get("move") == "track" and st["who"] == cam.get("who")), g[0])
        v, T = walk_mod.natural(lead["C"], lead["k"], specs[id(lead)])
        for st in g:
            if st is not lead:
                specs[id(st)] = dict(specs[id(st)], _v=v, _T=T)
    nth = 0
    moved = []
    for st in walkers:
        spec = specs[id(st)]
        C, k = st["C"], st["k"]
        mark = st["root"][0] - st["eoff"][0]
        off = (walk_off or _walk_off_default)(st)
        gap = 0.0
        if "phase" not in spec and "start" not in spec:
            gap = (walk_mod.GAP * nth) % 1.0
        nth += 1
        glide = C["kind"] != "human"
        key = (shot.get("id"), st["i"], round(float(d), 4), round(mark, 3), round(k, 5),
               tuple(round(v, 2) for v in off), round(gap, 4), repr(sorted(spec.items())))
        P = cache.get(key)
        if P is None:
            if len(cache) > 512:
                cache.clear()
            P = walk_mod.plan(C, k, mark, spec, d, off, gap, glide)
            if P is not None:
                P["_d"] = float(d)
            cache[key] = P if P is not None else False
        if not P:
            continue
        P["f_rest"] = st["f"]
        if R.get("_walk_probe") is not None:      # G11: engine/sound.footfalls collects the plans (footstep sounds)
            R["_walk_probe"].append((st["who"], st["i"], P, (C, k, mark, spec, off, gap, glide)))
        S = walk_mod.state(P, t, C)
        dx = S["x"] - mark
        st["root"][0] += dx
        st["x"] += dx
        st["eoff"][0] += dx
        st["face"] = (st["face"][0] + dx, st["face"][1])
        st["walk"] = {"P": P, "S": S, "dx": dx, "mark": mark}
        if S["moving"]:
            st["entering"] = True
        moved.append(st)
    # facing, once every walker has moved (the head looks at where the others are NOW): the body turns into the
    # walk, the head leads; a walker talking to someone behind looks back
    for st in moved:
        P, S = st["walk"]["P"], st["walk"]["S"]
        f_rest, ht_rest = st["f"], st["ht"]
        fw_ = P["f_walk"]
        hw_ = fw_ + (LOOK_BACK_HT * -P["dir"] - fw_) * _look_back(st, P, S)
        st["f"] = f_rest + (fw_ - f_rest) * S["fw"]
        st["ht"] = ht_rest + (hw_ - ht_rest) * walk_mod.head_weight(P, t, abs(hw_ - ht_rest))
        st["wpose"] = walk_mod.pose_kw(P, S, st["root"][0], st["k"], st["C"])


LOOK_BACK_HT = .15     # a walker talking to someone behind: the head turns back to nearly frontal (rig ht)
LOOK_BACK_GAP = 20.0   # design units: someone this far behind (or less) still counts as alongside
LOOK_BACK_T = .45      # seconds the head takes to turn back as someone falls behind (at their relative speed)
LOOK_BACK_MIN = 60.0   # design units: the shortest distance band the turn spreads over


def _look_back(st, P, S):
    """0..1: how far a walker's head turns back towards whom it talks to / looks at. A smooth function of where
    that character is NOW (after every walk this frame) relative to the walker, along the walk direction: 0 while
    they are alongside or ahead, 1 once they are a band behind. The band is the distance their relative speed
    covers in LOOK_BACK_T, so the turn takes about that long whatever the speeds; walkers walking together keep a
    constant offset, so their heads hold still."""
    o = st.get("target_st")
    if o is None:
        return 0.0
    rel = (o["root"][0] - st["root"][0]) * P["dir"]          # > 0: ahead of the walker
    vo = (o.get("walk") or {}).get("S", {}).get("speed", 0.0)
    band = max(LOOK_BACK_MIN, abs(S["speed"] - vo) * LOOK_BACK_T)
    return walk_mod._smooth((-rel - LOOK_BACK_GAP) / band)


def look_record(st, M, ks=None):
    """S7 telemetry of a placed character's eyeline: look_who (character id, "item", or None = camera/direction),
    look_virtual (the target is off the shot, on its side of the scene), look_t (s since the look target last
    changed in this shot, None if it has not), hp (head pitch), look_pt (screen px the pupils aim at) and eyes:
    eye_pts [{c, p, r, mode, aimed, lid}] each eye's centre and pupil centre in screen px. M: design -> output px matrix;
    ks(x, y) -> (x, y) an optional extra pixel mapping (a keystone)."""
    def P(pt):
        x, y = M.transform_point(*pt)
        if ks is not None:
            x, y = ks(x, y)
        return [round(float(x), 2), round(float(y), 2)]
    C, k = st["C"], st["k"]
    x, g = st["root"]
    pose, J = posed(st)
    eyes = []
    sc = k * math.sqrt(abs(M.xx * M.yy - M.xy * M.yx))
    for e in rig.eye_points(C, J, pose):
        eyes.append({"c": P((x + k * e["c"][0], g + k * e["c"][1])), "p": P((x + k * e["p"][0], g + k * e["p"][1])),
                     "r": [round(float(e["r"][0] * sc), 2), round(float(e["r"][1] * sc), 2)],
                     "mode": "hidden" if st.get("back") or pose.get("back") else e["mode"], "aimed": e["aimed"],
                     "lid": e["lid"]})
    lt = st.get("look_t")
    extra = {}
    if pose.get("step_lift"):           # a turning step: the lifted foot is not a ground contact this frame
        extra["planted"] = [s_ not in pose["step_lift"] for s_ in "RL"]
    return {**extra, "look_who": st.get("look_who"), "look_virtual": bool(st.get("look_virtual")),
            "look_t": None if lt is None else round(float(lt), 4), "hp": round(float(pose.get("hp") or 0.0), 4),
            "look_pt": P(st["look_pt"]) if st.get("look_pt") is not None else None, "eye_pts": eyes,
            "glance": bool(pose["expr"].get("glance")),
            "look_auto": st.get("look_key") in (None, "auto") and st.get("look_at") is None,
            "act": acting.record(st)}


def walk_record(st, M=None, out_scale=1.0):
    """Telemetry of a walker (sidecar chars[].walk): body design x, speed, phase, planted feet, whether it is
    moving. M: the character's design -> output px matrix (for px per design unit)."""
    w = st.get("walk")
    if not w:
        return None
    S, P = w["S"], w["P"]
    rec = {"x": round(float(S["x"]), 3), "dx": round(float(w["dx"]), 3), "speed": round(float(S["speed"]), 3),
           "phase": round(float(S["phase"]), 4), "moving": bool(S["moving"]), "walking": bool(S.get("walking")),
           "mode": P["mode"], "T": round(float(P["T"]), 5), "L": round(float(P["L"]), 3),
           "planted": [bool(S["planted"].get(s_, True)) for s_ in "RL"],
           "foot_x": [round(float(S["feet"][s_][0]), 3) for s_ in "RL"] if not P.get("glide") else [],
           "glide": bool(P.get("glide"))}
    if M is not None:
        rec["wpx"] = round(math.hypot(M.xx, M.yx), 5)
    return rec


def frame_events(cast, t, fps, M_of):
    """Footstep events of this frame (the footfalls whose time rounds to it): [{type: footstep, who, i, foot, t
    (exact shot time), settle, x, y (output px of the foot's ground point)}]. M_of(st): the character's design ->
    output px matrix."""
    out = []
    fno = int(math.floor(t * fps + .5))
    for st in cast:
        w = st.get("walk")
        if not w or w["P"].get("glide"):
            continue
        P = w["P"]
        evs = P.get("_events")
        if evs is None:
            evs = P["_events"] = walk_mod.events(P, P.get("_d", 1e9))
        for e in evs:
            if int(math.floor(e["t"] * fps + .5)) == fno:
                M = M_of(st)
                x, y = M.transform_point(e["x"] + (st["root"][0] - w["S"]["x"]), st["root"][1])
                out.append({"type": "footstep", "who": st["who"], "i": st["i"], "foot": e["side"],
                            "t": round(float(e["t"]), 4), "settle": bool(e["settle"]), "x": round(float(x), 1),
                            "y": round(float(y), 1)})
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
        over = st.get("_reach_over")
        if over:
            # Stage 0b: a two-person clip whose hand lands on the partner (a slap, a ruler on the palm, a push) is
            # drawn in front of that partner for the whole shot, so the contact is seen (no order swap mid-shot)
            i = order.index(st)
            js = [j for j in range(i + 1, len(order)) if order[j]["who"] in over and order[j]["z"] == st["z"]]
            if js:
                order.insert(max(js), order.pop(i))
            continue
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


def scene_light(shot, view, preset, bgname=None):
    dr = preset.get("direction") if isinstance(preset.get("direction"), dict) else {}
    spec = view.get("light") or shot.get("light")
    if not spec and bgname:
        from . import locations                  # G9: a location's light.dir (window side) beats the preset's
        spec = locations.light_dir(bgname)
    return flat.light_vec(spec or dr.get("light"))


def scene_rim(shot, view, preset, bgname, dark_bgs):
    dr = preset.get("direction") if isinstance(preset.get("direction"), dict) else {}
    r = view.get("rim", shot.get("rim", dr.get("rim", "auto")))
    col = dr.get("rim_color", "fff1d0")
    if r is True or r == "on":
        return col
    if r == "auto":
        from . import locations
        lr = locations.rim_colour(bgname) if bgname else None
        if lr is False:
            return None                          # G9: the location turns the rim off (flat noon light)
        if lr:
            return lr                            # G9: the location's own rim colour (sunset gold, tube-light blue)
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
    if item and (not given or gesture in (None, "none")) and items_mod.carry_side(item):
        gesture = "none"                     # a suitcase hangs from the lowered arm (engine/items.py `carry: side`)
    elif item and (not given or gesture in (None, "none")):
        gesture = "hold"                     # holding something at the chest, fingers over it (an explicit
                                             # `gesture: none` must not drop the object: it would vanish)
    if gesture == "hold" and st.get("hold_up") and rig.hold_up_ok(item, (st.get("item_params") or {}).get(item)):
        gesture = "hold-up"                  # G14: a medium shot shows a small held object at the upper chest (a
                                             # tall one, a report card, would cover the mouth: it stays at "hold")
    if st.get("act_gesture") is not None:
        gesture = st["act_gesture"]          # S8/S9 contact: the gesture of the pre / post state of an action
    kw = dict(f=st["f"], ht=st["ht"], mood=st["mood"], gesture=gesture, side=st["side"], t=st["t"],
              look=st["look"], talk=st["mouth"], tilt=st.get("tilt", 0.0), reach=st.get("reach"), item=item,
              clear=st.get("clear"))
    if st.get("hand_to"):
        kw["hand_to"] = st["hand_to"]
        if st.get("_handoff"):
            kw["own_to"] = True              # Stage 0b clip-syntax contact verb: hand off from the drawn own arm
    if st.get("held_sides") and st["C"]["kind"] == "human":
        kw["held"] = dict(st["held_sides"])  # one item per hand: {R: cup, L: phone} (engine/items.py)
    if st.get("worn") and st["C"]["kind"] == "human":
        kw["worn"] = st["worn"]              # per-shot worn items (cast `wear:`)
    if st.get("item_params") and st["C"]["kind"] == "human":
        kw["item_params"] = st["item_params"]
    if st.get("tight") and st["C"]["kind"] == "human" and (item or st.get("held_sides")):
        kw["tight"] = True
    if st.get("hold_up") and (item or st.get("held_sides")) and st["C"]["kind"] == "human":
        kw["carry_up"] = True                # G14 medium: an item in the free hand is carried at the chest  # per-use held item state / colours (`held: {item: book, state: open}`)
    if st.get("ext_grip"):
        kw["ext_grip"] = st["ext_grip"]
    if st.get("act_sit"):
        kw["sit"] = st["act_sit"]
    if st.get("grips") is not None:
        kw["grips"] = st["grips"]            # G9 hold-rail: the location's fixtures in rig units (engine/framing)
    if st.get("lean_add"):
        kw["lean"] = st["lean_add"]
    # S10 acting (engine/acting.py): emotion body + idle + listener beats, face adds, listener mouth, gesture clock
    emo = st.get("emo")
    if emo:
        if st.get("act_sit") or st.get("_hug") or st.get("wpose"):
            emo = dict(emo, lean=0.0, crouch=0.0, bob=0.0, weight=0.0)    # a contact action / a walk owns the body
        kw["emo"] = emo
    if st.get("face_add"):
        kw["face_add"] = st["face_add"]
    if st.get("listen"):
        kw["listen"] = True
    if st.get("marks_on") and not st.get("back"):
        kw["marks"] = st["marks_on"]         # Stage 0c: comic marks switched on / off by the cast entry
    if st.get("vis") is not None:
        kw["vis"] = st["vis"]                # S11 lip sync: the frame's mouth shape from the audio
        if st.get("fine"):
            kw["fine"] = st["fine"]          # G15: the fine viseme (detail-tier mouth set)
        if st.get("jaw") is not None:
            kw["jaw"] = st["jaw"]
    entry = st.get("entry") or {}
    if isinstance(entry.get("scroll"), dict) and st["C"]["kind"] == "human":
        # G15: an open scroll between both hands (engine/scroll.py); unroll by the shot clock
        from . import scroll as _sc
        spec = entry["scroll"]
        d_ = float(st.get("d") or 10.0)
        kw["gesture"] = "scroll-read"
        kw["scroll"] = {"u": _sc.unroll(spec, st["t"], d_), "lines": entry.get("_scroll_lines") or [],
                        "line_t": _sc.line_time(spec, st["t"], d_), "hold": spec.get("hold", "chest")}
        if spec.get("_by"):
            kw["scroll"]["by"] = spec["_by"]     # B1: reveal written lines (cutplan.mark_reveals)
    if entry.get("pose") == "padmasana" or entry.get("lotus"):
        kw["lotus"] = True                   # G15: seated cross-legged on the ground
    if st.get("gt") is not None:
        kw["gt"] = st["gt"]
    if st.get("clip_kw") and st["C"]["kind"] == "human":
        kw["clip"] = st["clip_kw"]           # Stage 0b action clips (engine/clips.py)
    af = st.get("act_from")
    if af:
        ka = _pose_kw(dict(st, mood=af["mood"], gesture=af["gesture"] or "none", gesture_given=af["given"],
                           act_from=None, emo=None))
        kw["act"] = dict(mood=ka["mood"], gesture=ka["gesture"], emo=af["emo"], w=af["w"])
        if af.get("keep_gesture"):          # B2 hook preroll: the arms keep this pose, only the mood blends in
            kw["act"]["gesture"] = rig._gesture_of(st["C"], kw["mood"], kw["gesture"])
            kw["act"]["keep_arms"] = True
        elif af.get("arm_cap"):             # B2 hook preroll into an authored gesture: the arm overshoot is capped
            kw["act"]["arm_cap"] = af["arm_cap"]
    gp = (st.get("clip_kw") or {}).get("gesture") if st["C"]["kind"] == "human" else None
    if gp and not kw.get("act") and gp[0] != kw.get("gesture"):
        # Stage 0b: a gesture played with `do:` rides the acting blend (the arms swing round their joints from the
        # current gesture to it and back: anticipation, overshoot, settle), as a mood key's gesture change does
        kw["act"] = dict(mood=kw["mood"], gesture=kw["gesture"], emo=kw.get("emo"), w=gp[1])
        kw["gesture"] = gp[0]
        kw["clip"] = {k_: v_ for k_, v_ in kw["clip"].items() if k_ != "gesture"}
    for k in ("crouch", "weight", "stance_crouch"):
        if st.get(k) is not None:
            kw[k] = st[k]
    if st.get("hp"):
        kw["hp"] = st["hp"]
    tf = st.get("turn_feet")
    if tf and not st.get("wpose"):
        kw["turn"] = tf
    wp = st.get("wpose")
    if wp:
        kw.update(wp)
    return kw


def posed(st):
    """(pose, J) of a placed cast entry, computed once per frame and shared by the shadow layer, the drawing and
    the telemetry (the three always agree)."""
    wp = st.get("wpose")
    tf = st.get("turn_feet")
    key = (st["t"], st["f"], st["ht"], st["mood"], st.get("mouth"), st.get("vis"), st.get("fine"), st.get("jaw"), st.get("reach"),
           st.get("held_item"),
           tuple(st["look"]) if st.get("look") is not None else None, st.get("hp"),
           tf, st.get("crouch"), st.get("weight"),
           st.get("stance_crouch"), repr(sorted(wp.items())) if wp else None,
           tuple(sorted(st["clear"].items())) if st.get("clear") else None,
           repr((st.get("hand_to"), st.get("ext_grip"), st.get("act_gesture"),
                 sorted((st.get("act_sit") or {}).items()), st.get("lean_add"), st.get("grips"),
                 st.get("held_sides"), st.get("worn"), st.get("_handoff"))),
           st.get("_acting_key"), repr(st.get("clip_kw")) if st.get("clip_kw") else None, st.get("marks_on"))
    hit = st.get("_posed")
    if hit is not None and hit[0] == key:
        return hit[1], hit[2]
    C = st["C"]
    pose = rig.make_pose(C, **_pose_kw(st))
    if st.get("back"):
        pose["back"] = True             # over-the-shoulder foreground (framing.as_back), kept across re-poses
        if st.get("back_cast"):
            pose["back_cast"] = True    # Stage 0c: a cast `back: true` (the detail tier draws its own back view)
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
    for key in ("arm_fs", "arm_fs_u", "leg_fs", "scroll", "band_k", "band_k_cu"):   # G15: foreshortened limbs, the open scroll,
        # face-band scale
        if r.get(key):
            rr[key] = r[key]
    out = {"face": tr(a["face"]), "body": tr(a["body"]), "hands": [tr(b) for b in a["hands"]],
           "feet": [tr(b) for b in a["feet"]], "held": [(n, tr(b)) for n, b in a["held"]],
           "gesture": pose.get("gesture", "none"), "rig": rr}
    if a.get("held_key"):
        out["held_key"] = {i: tr(b) for i, b in a["held_key"].items()}   # a hanging item's grip end (key action)
    if a.get("page_text"):
        out["page_text"] = tr(a["page_text"])       # G15: an open page's written area (key action)
    if a.get("phone_screen"):
        out["phone_screen"] = tr(a["phone_screen"])   # Stage 0d: a phone held screen-out (its body, bezel included)
    return out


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


def draw_character(c, st, light, rim_col, shadow=None, ink_k=None, parts=("far", "body", "near")):
    """Draw one placed cast entry (st from place_cast) at design coordinates (ground shadows are a separate layer,
    draw_shadows). ink_k: the scale the outline width follows (default k; S5 camera framing passes k x the camera
    magnification so line weight on screen follows the on-screen size, as in staged shots). parts: the figure's
    far arm / body / near arm (a hug interleaves two characters' parts, engine/contact.py)."""
    C, k = st["C"], st["k"]
    x, ground = st["root"]
    pose, J = posed(st)
    c.save(); c.translate(x, ground); c.scale(k, k)
    rig.draw(c, C, J, pose, flat.ink_width(k if ink_k is None else ink_k), light, rim_col, parts=parts,
             shadow=shadow)
    c.restore()


def has_contact_layers(cast):
    """True when the frame needs contact layers (a hand-off object, a hug's split arms, a chair)."""
    return any(st.get("contact_layers") or st.get("_hug") or st.get("chair") for st in cast)
