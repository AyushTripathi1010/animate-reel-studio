"""S8 + S9: contact between characters (format-2 episodes; docs/SKILL_GAP_ANALYSIS.md 8.6, 8.8, 8.13, 8.14).

A shot's `action:` list holds verbs that make characters touch each other or an object:

    action:
      - {give: {from: pappu, to: bunty, item: phone}, at: "0.4s", dur: "1.2s"}
      - {handshake: [pappu, bunty], at: "1.8s", bounces: 3}        # the first one offers (or offer: who);
                                                                   # hesitate: "0.5s", hold: "0.8s" (still clasp)
      - {hug: [mummy, chintu], at: "0.3s", dur: "2.2s"}
      - {sit: bunty, at: "0.2s", dur: "0.8s", chair: plastic}      # stand: the reverse; cast `seated: true`
    pass: {item, from, to, at, dur}                                # the G1 key: an alias of give

Contact is exact by construction. Every touch is one point on SCREEN (the shared output frame): a handshake's
clasp, the two grip points of an object being handed over, a hand on a back. Each character's hand target is
that screen point taken back through that character's own design -> screen matrix (S5 camera framing gives every
depth its own matrix) into its rig units, and the arm IK puts the hand centre exactly there. The point is chosen
inside both arms' reach (rest shoulders, REACH of the arm), and the pair is cheated closer together for the whole
shot when they stand too far apart (or apart when too close), as a film crew would.

Staging follows the Remotion prototype (lab/renderer_proto/remotion/src/TestScene.tsx, the user's pick):
* give: the giver's hand (with the object) pulls back a little, then reaches to a hand-off point between them;
  the receiver's open hand reaches to the other side of the object; both hands grip it (>= 3 frames); the giver's
  hand opens and drops; the receiver pulls the object to the chest. The object follows the giver's hand, sits
  between both hands, then follows the receiver's hand, and is drawn by the contact layer above both figures with
  every gripping hand's fingers over it.
* handshake: the offer, the other one looks at the hand (hesitation is comedy), a small lean back, the reach, two
  or three shared bounces (both hands move together, so they stay on one pixel), an optional still hold, the
  release.
* hug: both lean in (feet planted, pelvis forward), arms wrap: each near arm is drawn over the other's body (draw
  order per limb across the two characters), a small squeeze with two back pats, the release.
* sit / stand: lean forward first, the pelvis travels back and down onto the chair (the chair squashes on
  landing); standing up leans forward and slides the hips forward before rising.

Telemetry (frame record `contacts`, engine/contact_gate.py checks it) gives each action's phase, the shared
contact point, the drawn hand centres (from the solved rig), grip distances, the object's holders and box.
"""
import math

import cairo

from . import rig, flat, eyeline
from . import items as items_mod
from .anim import tsec

KINDS = ("give", "handshake", "hug", "sit", "stand")
CHAIRS = ("plastic", "stool", "wooden", "seat", "stone")   # seat: the location's own seat piece (G9), no chair drawn; stone (G15): a flat rock
REACH_OUT = .5              # a one-way reach's aimed point: at least this share of REACH out from the shoulder
REACH = .86                 # the contact point stays inside this share of each arm's length from the rest shoulder
GIVE_DUR = 1.2              # default give length (s); the phases scale with it
HUG_DUR = 2.2
SIT_DUR = .85
HUG_F = .72                 # body turn while hugging (3/4 towards each other)
HUG_SHORT = .85             # height ratio under which the short hugger's head is drawn over the tall one's arm
SIT_F = .8                  # body turn while seated (the thighs show)
FACE_F = .3                 # body turn towards the partner during a give / handshake (the S7 look-at turn)

# handshake phases (seconds): offer, hesitation (default), anticipation, reach, one bounce, release
HS_OFFER, HS_HESITATE, HS_ANTIC, HS_REACH, HS_BOUNCE, HS_RELEASE = .33, .4, .12, .22, .2, .27
HS_Y = .95             # the clasp height: this many upper-arm lengths below the shoulder (elbows bent)
HS_AMP = .055               # bounce amplitude, share of the mean arm length

# objects: local geometry in hand radii (origin = the point the drawing is made around): the hold offset from the
# hand when carried at the chest (rig.draw_held), the box, and the two grip points (left, right) used in a hand-off
# (a view of the item registry, engine/library/items/*.yaml: every holdable item with a box and two grips)
ITEMS = items_mod.contact_geom()
ITEM_NAMES = list(ITEMS)

# generic contact sounds (a preset's sfx block may override them by name)
SFX = {
    "contact-tap": {"type": "tone", "freq": 1150, "dur": .06, "decay": 14, "vol": .16},
    "contact-pat": {"type": "thud", "f0": 260, "f1": 120, "dur": .09, "decay": 9, "vol": .32},
    "contact-plop": {"type": "thud", "f0": 150, "f1": 60, "dur": .18, "decay": 7, "vol": .45},
    "contact-creak": {"type": "slide", "f0": 420, "f1": 300, "dur": .16, "vol": .08},
}


# ------------------------------------------------------------------ small helpers
def _ease(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def _ramp(t, a, b):
    if b <= a:
        return 1.0 if t >= b else 0.0
    return _ease((t - a) / (b - a))


def _lerp(p, q, w):
    return (p[0] + (q[0] - p[0]) * w, p[1] + (q[1] - p[1]) * w)


def _dist(p, q):
    return math.hypot(q[0] - p[0], q[1] - p[1])


def _secs(v, d, default):
    if v is None:
        return default
    if isinstance(v, (int, float)):
        return float(v)
    return tsec(v, d)


# ------------------------------------------------------------------ parsing
def actions(shot, d):
    """Normalised contact actions of a shot (shot `action:` list plus the `pass:` alias), each a dict:
    kind, a (first / giver / offerer / sitter), b (partner or None), at, dur (s), and the verb's options."""
    out = []
    raw = list(shot.get("action") or []) if isinstance(shot.get("action"), list) else []
    ps = shot.get("pass")
    if isinstance(ps, dict):
        raw.append({"give": {"from": ps.get("from"), "to": ps.get("to"), "item": ps.get("item", "phone")},
                    "at": ps.get("at", .35), "dur": ps.get("dur", .9), "_alias": True})
    for n, a in enumerate(raw):
        if not isinstance(a, dict):
            continue
        kind = next((k for k in KINDS if k in a), None)
        if kind is None:
            continue
        v = a[kind]
        if a.get("since") is not None:
            # the action started before this shot (a handshake carried over a cut to the insert of the hands)
            at = -float(_secs(a["since"], d, 0.0))
        else:
            at = max(0.0, float(tsec(a.get("at", 0.0), d) or 0.0))
        rec = {"kind": kind, "n": n, "at": at, "sfx": a.get("sfx", True) is not False}
        if a.get("_clip"):
            # Stage 0b: a contact verb written as a clip (`{clip: hug, who: [a, b]}`): its contact hands hand off
            # from the arm the character draws without them (rig._own_arms). The verb syntax (`hug: [a, b]`,
            # `give:`) keeps the hand-off it always had, so older episodes render exactly as before
            rec["handoff"] = True
        if kind == "give":
            v = v if isinstance(v, dict) else {}
            rec.update(a=v.get("from"), b=v.get("to"), item=str(v.get("item", a.get("item", "phone"))))
            rec["dur"] = max(.6, _secs(a.get("dur"), d, GIVE_DUR))
        elif kind == "handshake":
            who = list(v) if isinstance(v, (list, tuple)) else [v, a.get("with")]
            offer = a.get("offer", who[0] if who else None)
            if len(who) >= 2 and offer == who[1]:
                who = [who[1], who[0]]
            rec.update(a=who[0] if who else None, b=who[1] if len(who) > 1 else None)
            nb = int(a.get("bounces", 3))
            rec["bounces"] = max(2, min(3, nb))
            rec["hesitate"] = max(.1, _secs(a.get("hesitate"), d, HS_HESITATE))
            rec["hold"] = max(0.0, _secs(a.get("hold"), d, 0.0))
            base = (HS_OFFER + rec["hesitate"] + HS_ANTIC + HS_REACH + rec["bounces"] * HS_BOUNCE + rec["hold"] +
                    HS_RELEASE)
            rec["dur"] = base
        elif kind == "hug":
            who = list(v) if isinstance(v, (list, tuple)) else [v, a.get("with")]
            rec.update(a=who[0] if who else None, b=who[1] if len(who) > 1 else None)
            rec["dur"] = max(1.0, _secs(a.get("dur"), d, HUG_DUR))
        else:   # sit / stand
            rec.update(a=v if isinstance(v, str) else (v or {}).get("who"), b=None)
            rec["dur"] = max(.4, _secs(a.get("dur"), d, SIT_DUR))
            prev = next((x for x in reversed(out) if x["kind"] in ("sit", "stand") and x["a"] == rec["a"]), None)
            cast_chair = next((c.get("chair") for c in shot.get("cast") or [] if isinstance(c, dict) and
                               c.get("who") == rec["a"] and c.get("chair")), None)
            rec["chair"] = str(a.get("chair") or (prev or {}).get("chair") or cast_chair or "plastic")
        out.append(rec)
    return out


def _acts(shot, d):
    key = ("_contact_acts", round(float(d), 4))
    hit = shot.get("_contact_cache")
    if hit is not None and hit[0] == key:
        return hit[1]
    acts = actions(shot, d)
    shot["_contact_cache"] = (key, acts)
    return acts


# ------------------------------------------------------------------ geometry helpers
_REST = {}


def rest_J(C, f):
    """Rest-pose skeleton (no gesture) of a character at body turn f (cached): shoulders and torso for staging."""
    key = (C["id"], round(float(f), 3))
    hit = _REST.get(key)
    if hit is None:
        pose = rig.make_pose(C, f=f, ht=f, mood="idle", gesture="none", t=0.0, blink=0.0)
        hit = (pose, rig.solve(C, pose))
        if len(_REST) > 2048:
            _REST.clear()
        _REST[key] = hit
    return hit


def torso_edge(C, J, y, side):
    """World x of the torso outline's edge on row y (rig units), on screen side `side` (+1 right, -1 left)."""
    s = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    c = cairo.Context(s)
    rig.torso_path(c, C, J)
    x0 = J["C"][0]
    y = max(min(y, J["P"][1] + 10), J["C"][1] - C["torso"] * .9)
    if not c.in_fill(x0, y):
        x0 = J["P"][0]
    lo, hi = 0.0, C["sw"] * 3 + 80
    for _ in range(18):
        mid = (lo + hi) / 2
        if c.in_fill(x0 + side * mid, y):
            lo = mid
        else:
            hi = mid
    return x0 + side * lo


def _scr(st, p, M):
    """Rig point -> M-space (the frame coordinates of the shot: design space when M is None)."""
    x = st["root"][0] + st["k"] * p[0]
    y = st["root"][1] + st["k"] * p[1]
    if M is None:
        return (x, y)
    return M.transform_point(x, y)


def _rig(st, q, M):
    """M-space point -> rig units of the character (inverse of _scr)."""
    if M is not None:
        inv = cairo.Matrix(*M)
        inv.invert()
        q = inv.transform_point(*q)
    return ((q[0] - st["root"][0]) / st["k"], (q[1] - st["root"][1]) / st["k"])


def _mag(M):
    if M is None:
        return 1.0
    return math.sqrt(abs(M.xx * M.yy - M.xy * M.yx))


def _rot(M):
    if M is None:
        return 0.0
    return math.atan2(M.yx, M.xx)


def _sgn(st, other):
    return 1.0 if other["root"][0] > st["root"][0] else -1.0


def project_discs(p, discs, iters=40):
    """A point inside every disc (centre, radius), as near p as alternating projections get; -> (point, ok)."""
    q = p
    for _ in range(iters):
        moved = False
        for c, r in discs:
            d = _dist(c, q)
            if d > r:
                q = (c[0] + (q[0] - c[0]) * r / d, c[1] + (q[1] - c[1]) * r / d)
                moved = True
        if not moved:
            break
    ok = all(_dist(c, q) <= r * (1 + 1e-6) + 1e-6 for c, r in discs)
    return q, ok


# ------------------------------------------------------------------ staging: pair spacing (time independent)
def _front(C, f, side):
    """Rig x of the torso's front edge at chest height (rest pose, body turn f) on screen side `side`."""
    _, J = rest_J(C, f)
    return torso_edge(C, J, J["C"][1] + C["torso"] * .18, side) - 0.0


def space(out, shot, d):
    """Cheat each contact pair's distance for the whole shot (before walks, so a walk-in arrives at the cheated
    mark): too far apart to reach -> both step in symmetrically; too close (bodies overlapping) -> apart. The
    character's own resting x is kept for everyone else."""
    acts = [a for a in _acts(shot, d) if a["kind"] in ("give", "handshake", "hug") and a.get("b")]
    from . import clips
    acts += clips.space_acts(shot, d)        # Stage 0b two-person clips (slap, push...): within reach too
    if not acts:
        return
    by = {}
    for st in out:
        by.setdefault(st["who"], st)
    done = set()
    for a in acts:
        A, B = by.get(a["a"]), by.get(a["b"])
        if A is None or B is None or A is B or A["C"]["kind"] != "human" or B["C"]["kind"] != "human":
            continue
        pair = tuple(sorted((id(A), id(B))))
        if pair in done:
            continue
        done.add(pair)
        L, Rt = (A, B) if A["root"][0] <= B["root"][0] else (B, A)
        if abs(L["root"][0] - Rt["root"][0]) < 1e-6:
            Rt["root"][0] += 1.0
        if a.get("clip") and A.get("floor") is not None and B.get("floor") is not None and \
                abs(A["k"] - B["k"]) < 1e-6 and abs(A["root"][1] - B["root"][1]) > 1e-6:
            # Stage 0c: a two-person clip's pair stands on one ground line (the front one): explicit `position:`
            # slots stand a short partner's feet further back (its face at the slot height), and a slap or a ruler
            # aimed across two depths misses (no hop for a kid, the hand short of the cheek)
            gy = max(A["root"][1], B["root"][1])
            for st in (A, B):
                dy_ = gy - st["root"][1]
                if dy_:
                    st["root"][1] = gy
                    if st.get("face") is not None:
                        st["face"] = (st["face"][0], st["face"][1] + dy_)
        fl = HUG_F if a["kind"] == "hug" else FACE_F
        CL, CR = L["C"], Rt["C"]
        kL, kR = L["k"], Rt["k"]
        fL = _front(CL, fl, 1) * kL                     # design units from the root to the chest front
        fR = -_front(CR, -fl, -1) * kR
        if a["kind"] == "reach":
            # Stage 0b one-way reach (clips.space_acts): the actor's hand reaches the partner's aimed point (a
            # cheek, a palm, the chest) inside REACH of its arm, the two bodies never overlapping; where both cannot
            # hold (a tall actor and a small partner), the bodies stay apart and the arm stretches what it can
            from . import clips
            Ac, Bc = (A, B)
            fa = fl if Ac is L else -fl
            _, JA = rest_J(Ac["C"], fa)
            _, JB = rest_J(Bc["C"], -fa)
            sgA = 1.0 if Ac is L else -1.0                       # the partner's side, seen from the actor
            shA = (max if Ac is L else min)(JA["sh"]["R"][0], JA["sh"]["L"][0])
            shAy = JA["sh"]["R"][1]
            key = a["key"]
            armB = "R" if (JB["sh"]["R"][0] - JB["sh"]["L"][0]) * -sgA > 0 else "L"
            pB = clips.anchor(Bc["C"], JB, key["partner"], armB, -sgA)
            if a.get("pkey"):
                pB = clips.resolve_pt(Bc["C"], JB, a["pkey"], armB, -sgA)     # the partner's hand held out
            UB = clips._unit(Bc["C"], key["units"])
            bx, by = pB[0] - sgA * key["dx"] * UB, pB[1] + key["dy"] * UB
            kA, kB = Ac["k"], Bc["k"]
            bxk, byk = bx * kB, by * kB
            if a.get("item") and key.get("strike") is not None:
                # Stage 0c: a held item strikes the point (a ruler on the palm): the hand is aimed the item's
                # length back along the key's rotation (clips.strike_offset), and that is what must be in reach
                so = clips.strike_offset(Ac["C"], a["item"], key["strike"], key["rot"], sgA)
                if so is not None:
                    bxk, byk = bxk - so[0] * kA, byk - so[1] * kA
            r = (Ac["C"]["upper"] + Ac["C"]["fore"]) * kA * REACH
            dy = (Bc["root"][1] + byk) - (Ac["root"][1] + shAy * kA)
            dxr = math.sqrt(max(r * r - dy * dy, 0.0))
            # horizontal shoulder -> point distance = gap - sgA x shA x kA + sgA x bx x kB (gap along sgA)
            gmax = dxr + sgA * shA * kA - sgA * bxk
            gmin = fL + fR + 6 * (kL + kR)
            # G15: the aimed point lies out in front of the actor's shoulder (REACH_OUT of the reach), not on it
            # or behind it: a hit aimed at the shoulder folds the arm across the chest, and a target sliding past
            # the shoulder (a palm snatched back) swings the elbow round (within the reach: gmax still wins)
            gmin = max(gmin, min(gmax, REACH_OUT * r + sgA * shA * kA - sgA * bxk))
        elif a["kind"] == "hug":
            # they stand a short step apart facing each other; leaning in closes the rest (contact.apply)
            gmin = fL + fR + 4 * (kL + kR)
            gmax = fL + fR + 34 * (kL + kR)
        else:
            # hands meet between them: inside both arms' comfortable horizontal reach, bodies apart
            _, JL = rest_J(CL, fl)
            _, JR = rest_J(CR, -fl)
            shL = max(JL["sh"]["R"][0], JL["sh"]["L"][0]) * kL
            shR = min(JR["sh"]["R"][0], JR["sh"]["L"][0]) * kR
            UL = (CL["upper"] + CL["fore"]) * kL * .72
            UR = (CR["upper"] + CR["fore"]) * kR * .72
            gmax = shL - shR + UL + UR
            gmin = fL + fR + (CL["hand_r"] * kL + CR["hand_r"] * kR) * 2.2
            span = 0.0
            if a["kind"] == "give":
                it = ITEMS.get(a.get("item"), ITEMS["phone"])
                gmin += (it["box"][2] - it["box"][0]) * (CL["hand_r"] * kL + CR["hand_r"] * kR) * .5
                span = abs(it["grips"][1][0] - it["grips"][0][0]) * (CL["hand_r"] * kL + CR["hand_r"] * kR) * .5
            # both reach discs (contact.apply) must overlap with room to spare, also when one is much shorter
            # (a kid and a grown-up): the shoulders' height difference eats into the horizontal reach
            rL = (CL["upper"] + CL["fore"]) * kL * REACH
            rR = (CR["upper"] + CR["fore"]) * kR * REACH
            dy = (L["root"][1] + JL["sh"]["R"][1] * kL) - (Rt["root"][1] + JR["sh"]["R"][1] * kR)
            room = (rL + rR) * .9
            dxc = math.sqrt(max(room * room - dy * dy, 0.0))
            # (the hand used may be the far one: its shoulder is the one further from the partner)
            shL_far = min(JL["sh"]["R"][0], JL["sh"]["L"][0]) * kL
            shR_far = max(JR["sh"]["R"][0], JR["sh"]["L"][0]) * kR
            gmax = min(gmax, dxc + span + shL_far - shR_far)
            gmin = min(gmin, gmax * .95)
        gap = Rt["root"][0] - L["root"][0]
        if a["kind"] == "reach":
            want = min(max(gap, gmin), gmax) if gmin <= gmax else gmin
        else:
            want = min(max(gap, gmin), gmax) if gmin <= gmax else (gmin + gmax) / 2
        if abs(want - gap) < 1e-6:
            continue
        mv = (want - gap) / 2
        for st, sg in ((L, -1.0), (Rt, 1.0)):
            st["root"][0] += sg * mv
            st["x"] = st.get("x", st["root"][0]) + sg * mv
            if st.get("face") is not None:
                st["face"] = (st["face"][0] + sg * mv, st["face"][1])
            st["contact_cheat"] = st.get("contact_cheat", 0.0) + sg * mv


# ------------------------------------------------------------------ per-frame state
def _clear(st):
    for k in ("hand_to", "ext_grip", "act_gesture", "act_sit", "lean_add", "contact_layers", "_contact", "_hug",
              "chair", "_handoff"):
        st.pop(k, None)
    if "_cc0" in st:                              # crouch as placed (contact actions bend knees per frame)
        for k, v in zip(("crouch", "stance_crouch"), st["_cc0"]):
            if v is None:
                st.pop(k, None)
            else:
                st[k] = v
    if st.get("_contact_look"):
        st.pop("look_at", None)
        st.pop("_contact_look", None)


def _variant(st, **kw):
    """A shallow copy of a placed cast entry with some staging keys replaced (for base poses)."""
    v = dict(st)
    for k in ("hand_to", "ext_grip", "_posed"):
        v.pop(k, None)
    v.update(kw)
    return v


def _base(st, **kw):
    """(pose, J) of a variant of the character without contact overrides (the pre / post states)."""
    from . import stage2
    v = _variant(st, **kw)
    pose = rig.make_pose(v["C"], **stage2._pose_kw(v))
    return pose, rig.solve(v["C"], pose)


TWO_HANDED = {"hands-low", "hands-up", "shrug", "snatch", "akimbo", "cower", "belly", "arms-crossed", "open-arms", "clap",
              "namaste", "pray", "texting"}
FREE_IN = .25          # s: a busy free hand (open arms, akimbo...) drops to the side as the action starts


def _arc(JA, JB, side, w):
    """G15: (hand, elbow) in rig units of an arm turning from its place in solve JA to its place in solve JB by
    weight w (rig.arm_arc: forward kinematics, a swing of more than ~140 degrees turns outward)."""
    return rig.arm_arc(JA, JB, side, w)


def _free_hand(st, side, pose, J, M, u, dur):
    """The hand NOT making contact: a two-handed gesture's other hand drops to the side for the action (blended
    in and out over FREE_IN), so nobody shakes hands with the other arm still flung open. -> hand_to entry or None."""
    if pose.get("gesture") not in TWO_HANDED or pose["hand_kind"].get(side, "relax") == "relax":
        return None
    w = _ramp(u, 0.0, FREE_IN) * (1 - _ramp(u, dur - FREE_IN, dur))
    if w <= 0:
        return None
    rp, rJ = _base(st, act_gesture="none", held_item=None)
    h, e = _arc(J, rJ, side, w)
    return h + (1.0, "relax" if w > .5 else None, True, e)


def _near(J):
    return "R" if J["depth"]["R"] <= J["depth"]["L"] else "L"


def _set_look(st, pt):
    st["look_at"] = pt
    st["_contact_look"] = True


def apply(out, shot, t, d, R=None, framed=False):
    """Set every contact action's per-frame state on the placed cast. Staged shots work in design space; S5 framing
    calls it again once every character has its own design -> frame matrix st["_M"] (framed=True), so contact
    points are exact on screen. Idempotent: it clears its own keys first."""
    mark_matrices(out, framed)
    rel = []
    if isinstance(shot.get("physics"), dict):
        from . import physics       # G12: a physics body with `release: true` takes the held object at its time
        rel = physics.release_list(shot)
    for st in out:
        _keep_crouch(st)
        _clear(st)
        e_ = st.get("entry") or {}
        item = e_.get("held")
        sides = dict(e_["_held_sides"]) if e_.get("_held_sides") else {}     # one item per hand (engine/items.py)
        for who_, at_, body_item, hand_ in rel:
            if who_ != st["who"]:
                continue
            try:
                gone = t >= (tsec(at_, d) or 0.0) - 1e-9
            except (TypeError, ValueError):
                gone = False
            if gone:
                item, sides = _let_go(item, sides, body_item, hand_)
        st.pop("held_sides", None)
        if item:
            st["held_item"] = str(item)
        if sides:
            st["held_sides"] = sides
        if e_.get("_worn"):
            st["worn"] = list(e_["_worn"])
        if e_.get("_held_params"):
            st["item_params"] = dict(e_["_held_params"])
    acts = _acts(shot, d)
    by = {}
    for st in out:
        by.setdefault(st["who"], st)
    for st in out:
        e = st.get("entry") or {}
        if e.get("seated") and st["C"]["kind"] == "human":
            st["act_sit"] = {"w": 1.0, "chair": str(e.get("chair", "plastic"))}
    states = []
    for a in acts:
        A = by.get(a["a"])
        B = by.get(a["b"]) if a.get("b") else None
        if A is None or A["C"]["kind"] != "human" or (a.get("b") and (B is None or B["C"]["kind"] != "human")):
            continue
        Mf = _M
        if a["kind"] == "give":
            s = _give(a, A, B, t, Mf)
        elif a["kind"] == "handshake":
            s = _handshake(a, A, B, t, Mf)
        elif a["kind"] == "hug":
            s = _hug(a, A, B, t, Mf)
        else:
            s = _sit(a, A, t, d, acts)
        if a.get("handoff"):
            for st_ in (A, B):
                if st_ is not None and st_.get("hand_to"):
                    st_["_handoff"] = True       # (rig.make_pose own_to: the clip syntax's contact hand-off)
        if s is not None:
            states.append(s)
    for st in out:
        st["_contact"] = states
        if st.get("act_sit") and not st.get("chair"):
            seated_chair(st)
    from . import clips
    clips.apply(out, shot, t, d, R, framed)      # Stage 0b action clips (after the contact verbs: they own arms)
    return states


LOOK_LEAD = .55        # s: the look moves to a contact partner this long before the action (head, then body)
LOOK_SETTLE = .7       # s: an extra turn (hug, sit) starts this long after the look moved, once that turn is done
LOOK_OUT = .6          # s: the look stays on the partner this long after the action (the extra turn goes back first)
LOOK_F = (.3, .5)      # (body, head) facing of a look at someone beside you (stage2._facing)


def look_windows(shot, who, d):
    """[(t0, t1, partner)] shot times when `who` looks at a give / handshake / hug partner (eyeline.segments)."""
    out = []
    for a in actions(shot, d):
        if a["kind"] in ("give", "handshake", "hug") and a.get("b") and who in (a["a"], a["b"]):
            other = a["b"] if who == a["a"] else a["a"]
            t0 = max(0.0, a["at"] - LOOK_LEAD)
            t1 = min(d, a["at"] + a["dur"] + LOOK_OUT)
            if t1 > t0:
                out.append((t0, t1, other))
    from . import clips
    out += clips.look_windows(shot, who, d)      # Stage 0b two-person clips
    return out


def _same_item(a, b):
    """Two item names are the same registry item (ids, aliases and typos resolved: engine/items.py)."""
    if a is None or b is None:
        return False
    if str(a) == str(b):
        return True
    ra, rb = items_mod.resolve(str(a))[0], items_mod.resolve(str(b))[0]
    return ra is not None and ra == rb


def _let_go(item, sides, body_item, hand):
    """A physics body with `release: true` takes a held object -> (held item, {side: item}) after it is thrown.
    The single `held: x` form lets go of x (whatever the body is, as before); with one item per hand the hand
    whose item is the body's item lets go (the body's `hand` first), else the body's `hand`, else a lone item."""
    if not sides:
        return None, sides
    sides = dict(sides)
    match = [s_ for s_ in ((hand,) if hand else ()) + ("R", "L") if s_ in sides and _same_item(sides[s_], body_item)]
    if match:
        sides.pop(match[0])
    elif hand in sides:
        sides.pop(hand)
    elif len(sides) == 1:
        sides.clear()
    return item, sides


def _keep_crouch(st):
    if "_cc0" not in st:
        st["_cc0"] = (st.get("crouch"), st.get("stance_crouch"))


def _turn_lead(st, other, f_mag):
    """Seconds before an action that the turn towards the partner starts (the body arrives as the action starts)."""
    f, ht = st.get("_cf0", (st["f"], st["ht"]))
    tf, _ = _turn_goal(st, other, f_mag, f, ht)
    return eyeline.BODY_LEAD + eyeline.body_dur(f, tf)


def _turn_goal(st, other, f_mag, f, ht):
    sg = _sgn(st, other)
    return (sg * max(abs(f) if f * sg > 0 else 0.0, f_mag), sg * max(abs(ht) if ht * sg > 0 else 0.0, f_mag))


def _face_partner(st, other, f_mag, u, dur, T0=None):
    """Turn towards the partner by at least f_mag for an action at u seconds of its dur: the head first, the body
    eyeline.BODY_LEAD later, arriving as the action starts; back to the looked-at facing after it ends. A standing
    body whose stance changes steps each foot in place (eyeline.turn_feet), so no planted foot slides.
    T0: the action's start in the shot (s). The look itself moves to the partner LOOK_LEAD before the action
    (eyeline.segments: the head turns first, then the body); this turn adds what is left to reach f_mag after that,
    so the two never run at once.
    -> True while the turn is under way or held (u inside [-lead, dur + turn-out])."""
    if "_cf0" not in st:
        st["_cf0"] = (st["f"], st["ht"])          # framing applies twice: always start from the looked-at facing
    f, ht = st["_cf0"]
    if st.get("look_who") == other["who"] and not st.get("flip"):
        # looking at the partner: start from where that look settles (stage2._facing), not from a frame of the
        # eyeline's own turn still under way
        sg = _sgn(st, other)
        f, ht = sg * LOOK_F[0], sg * LOOK_F[1]
    tf, th = _turn_goal(st, other, f_mag, f, ht)
    if abs(tf - f) < 1e-6 and abs(th - ht) < 1e-6:
        return False                               # nothing to add: the eyeline's own turn does it all
    tb = eyeline.body_dur(f, tf)
    lead = eyeline.BODY_LEAD + tb
    hd = max(eyeline.HEAD_T, 1.5 * abs(th - ht) / eyeline.HEAD_RATE)
    out_end = max(hd, lead)
    tc = -lead
    if T0 is not None and T0 >= 0.0:
        # after the look has moved to the partner (eyeline.segments, LOOK_LEAD before the action) and the head and
        # body have turned to it
        tc = max(tc, max(0.0, T0 - LOOK_LEAD) + LOOK_SETTLE - T0)
    if u < tc or u >= dur + out_end:
        return False
    if u < dur:
        nf, nh, _, _ = eyeline.blend(u, tc, f, ht, tf, th)
        tau, f0_, f1_ = u - tc - eyeline.BODY_LEAD, f, tf
    else:
        nf, nh, _, _ = eyeline.blend(u, dur, tf, th, f, ht)
        tau, f0_, f1_ = u - dur - eyeline.BODY_LEAD, tf, f
    st["f"], st["ht"] = nf, nh
    st["turn"] = None
    st["turn_feet"] = None
    if 0.0 <= tau <= eyeline.turn_window(f0_, f1_) + eyeline.body_dur(f0_, f1_) and not st.get("wpose"):
        st["turn_feet"] = (f0_, f1_, tau)
    return True


def _crouch_blend(st, c_pre, c_post, w):
    """Knee bend (and stance width) from the pre state's to the post state's over w, so a gesture change at the
    hand-off does not pop the feet."""
    if st["_cc0"][0] is not None or abs(c_pre - c_post) < 1e-6:
        return
    c = c_pre + (c_post - c_pre) * max(0.0, min(1.0, w))
    st["crouch"] = c
    st["stance_crouch"] = c


# ---------------------------------------------------------------- give
def item_hold_point(C, J, s_, item):
    """Rig point of the object's drawing origin when carried at the chest in hand s_ (as rig.draw_held)."""
    r = C["hand_r"]
    h = J["hand"][s_]
    off = ITEMS.get(item, ITEMS["phone"])["hold"]
    return (h[0] + off[0] * r, h[1] + off[1] * r)


def _give(a, A, B, t, Mf):
    T0, dur = a["at"], a["dur"]
    item = a.get("item", "phone")
    geo = ITEMS.get(item, ITEMS["phone"])
    u = (t - T0) / dur * GIVE_DUR          # phase clock on the 1.2 s reference timeline
    _face_partner(A, B, FACE_F, t - T0, dur, T0)
    _face_partner(B, A, FACE_F, t - T0, dur, T0)
    # one item per hand (cast `held: {right: .., left: ..}`): the giver's hand holding the item gives it from where
    # it hangs; a receiver with a hand map takes it in a free hand (never a second copy of the object)
    hsA = dict(A.get("held_sides") or {})
    sideA = next((s_ for s_ in "RL" if _same_item(hsA.get(s_), item)), None)
    hsB = dict(B.get("held_sides") or {})
    freeB = [s_ for s_ in "RL" if s_ not in hsB]
    if u < 0:
        if sideA is None:
            A["held_item"] = item
        B.pop("held_item", None) if B.get("held_item") == item else None
        return None
    if sideA is not None:
        A["held_sides"] = {k: v for k, v in hsA.items() if k != sideA}
        if not A["held_sides"]:
            A.pop("held_sides")

    def _take(st_b, side):
        if hsB and side:
            st_b["held_sides"] = dict(hsB, **{side: item})
        else:
            st_b["held_item"] = item
    if u >= GIVE_DUR:
        _take(B, freeB[0] if freeB else None)
        if A.get("held_item") == item:
            A.pop("held_item", None)
        return None
    A.pop("held_item", None) if A.get("held_item") == item else None
    B.pop("held_item", None) if B.get("held_item") == item else None
    MA, MB = Mf(A), Mf(B)
    # pre / post states: the giver holds at the chest before, the receiver after (a hand map: where the hands hang)
    if sideA is not None:
        preA, JpreA = _base(A, held_item=None, act_gesture=None, held_sides=hsA)
    else:
        preA, JpreA = _base(A, held_item=item, act_gesture=None)
    postA, JpostA = _base(A, held_item=None, act_gesture=None)
    preB, JpreB = _base(B, held_item=None, act_gesture=None)
    if hsB and freeB:
        postB, JpostB = _base(B, held_item=None, act_gesture=None, held_sides=dict(hsB, **{freeB[0]: item}))
    else:
        postB, JpostB = _base(B, held_item=item, act_gesture=None)
    ga = sideA or _near(JpreA)              # the giving hand: the one holding (the near hand of the hold pose)
    gb = (freeB[0] if len(freeB) == 1 else None) if hsB else None
    gb = gb or _near(JpostB)                # the receiving hand: the one that will hold it
    oa = "L" if ga == "R" else "R"
    ob = "L" if gb == "R" else "R"
    # the hand-off point (M-space): between the two hands' shoulders, at the shorter one's mid torso, in reach
    fA, fB = A["f"], B["f"]
    _, JrA = rest_J(A["C"], fA)
    _, JrB = rest_J(B["C"], fB)
    shA = _scr(A, JrA["sh"][ga], MA)
    shB = _scr(B, JrB["sh"][gb], MB)
    yA = _scr(A, (0.0, JrA["C"][1] + A["C"]["torso"] * .42), MA)[1]
    yB = _scr(B, (0.0, JrB["C"][1] + B["C"]["torso"] * .42), MB)[1]
    ylo, yhi = max(yA, yB), min(yA, yB)
    pref = ((shA[0] + shB[0]) / 2, ylo + (yhi - ylo) * .2)
    sA = A["C"]["hand_r"] * A["k"] * _mag(MA)
    sB = B["C"]["hand_r"] * B["k"] * _mag(MB)
    sgA = -1 if shA[0] < shB[0] else 1      # the giver's grip is on its own side of the object
    gA = geo["grips"][0 if sgA < 0 else 1]
    gB = geo["grips"][1 if sgA < 0 else 0]
    RA = (A["C"]["upper"] + A["C"]["fore"]) * A["k"] * _mag(MA) * REACH
    RB = (B["C"]["upper"] + B["C"]["fore"]) * B["k"] * _mag(MB) * REACH
    # the object's centre H: each hand reaches its grip point H + g * scale
    H, ok = project_discs(pref, [((shA[0] - gA[0] * sA, shA[1] - gA[1] * sA), RA),
                                 ((shB[0] - gB[0] * sB, shB[1] - gB[1] * sB), RB)])
    # phases (reference timeline, s): antic, extend, receiver reach, both, giver release, receiver pull
    P = dict(antic=(0.0, .12), extend=(.12, .45), reach=(.25, .52), both=(.52, .74), release=(.74, 1.0),
             pull=(.76, 1.0))
    holders = [a["a"]] if u < P["both"][0] else ([a["a"], a["b"]] if u < P["both"][1] else [a["b"]])
    # scale of the drawn object: the giver's until the hand-off, the receiver's after (blended while both hold)
    vb = _ramp(u, P["both"][0], P["both"][1])
    s_it = sA + (sB - sA) * vb
    rot = _rot(MA) + (_rot(MB) - _rot(MA)) * vb
    cr, sr = math.cos(rot), math.sin(rot)

    def off(g, s):
        return (s * (g[0] * cr - g[1] * sr), s * (g[0] * sr + g[1] * cr))
    # giver hand: chest hold -> antic (pulled in and up) -> grip point -> open and drop to the post pose
    hA_pre = _scr(A, JpreA["hand"][ga], MA)
    dirA = -sgA                              # towards the receiver
    antic = (hA_pre[0] - dirA * .9 * sA, hA_pre[1] - .6 * sA)
    gripA = (H[0] + off(gA, s_it)[0], H[1] + off(gA, s_it)[1])
    hA_post = _scr(A, JpostA["hand"][ga], MA)
    if u < P["extend"][0]:
        pA = _lerp(hA_pre, antic, _ramp(u, *P["antic"]))
    elif u < P["release"][0]:
        pA = _lerp(antic, gripA, _ramp(u, *P["extend"]))
    else:
        pA = _lerp(gripA, hA_post, _ramp(u, *P["release"]))
    kindA = "grip" if u < P["release"][0] + .06 else ("open" if u < P["release"][0] + .16 else
                                                     postA["hand_kind"].get(ga, "relax"))
    # the giver's other hand (supporting the object at the chest): to its post place while the object leaves
    oA, oAe = _arc(JpreA, JpostA, oa, _ramp(u, *P["extend"]))
    # receiver: open hand to its grip point, grips, pulls the object to its chest
    hB_pre = _scr(B, JpreB["hand"][gb], MB)
    gripB = (H[0] + off(gB, s_it)[0], H[1] + off(gB, s_it)[1])
    hB_post = _scr(B, JpostB["hand"][gb], MB)
    if u < P["pull"][0]:
        pB = _lerp(hB_pre, gripB, _ramp(u, *P["reach"]))
    else:
        pB = _lerp(gripB, hB_post, _ramp(u, *P["pull"]))
    kindB = "open" if u < P["both"][0] - .07 else "grip"
    JoB = JpreB
    if preB.get("gesture") in TWO_HANDED and preB["hand_kind"].get(ob, "relax") != "relax":
        _, rJ = _base(B, act_gesture="none", held_item=None)
        h_, e_ = _arc(JpreB, rJ, ob, _ramp(u, 0.0, P["reach"][0]))
        JoB = {"P": JpreB["P"], "sh": {ob: _lerp(JpreB["sh"][ob], rJ["sh"][ob], _ramp(u, 0.0, P["reach"][0]))},
               "elbow": {ob: e_}, "hand": {ob: h_}}
    oB, oBe = _arc(JoB, JpostB, ob, _ramp(u, *P["pull"]))
    A["act_gesture"] = preA.get("gesture") if u < P["release"][0] else postA.get("gesture")
    B["act_gesture"] = preB.get("gesture") if u < P["pull"][0] else postB.get("gesture")
    # a gesture change with another knee bend (a cowering giver, a belly-laughing receiver) moves the stance over
    # the hand-off instead of popping it
    _crouch_blend(A, preA["crouch"], postA["crouch"], _ramp(u, P["both"][0], P["release"][1]))
    _crouch_blend(B, preB["crouch"], postB["crouch"], _ramp(u, P["reach"][0], P["pull"][1]))
    # (the other hands only change place: "free" moves, still cleared from the partner by the rig, so a
    # supporting hand's elbow never swings into the partner's face: rig._clear_elbows)
    A["hand_to"] = {ga: _rig(A, pA, MA) + (1.0, kindA), oa: oA + (1.0, None, True, oAe)}
    B["hand_to"] = {gb: _rig(B, pB, MB) + (1.0, kindB), ob: oB + (1.0, None, True, oBe)}
    if a["a"] in holders:
        A["ext_grip"] = {ga: item}
    if a["b"] in holders:
        B["ext_grip"] = {gb: item}
    # where the object is: with one holder it follows that hand (its grip offset slides from the chest-hold
    # place to the side grip while the arm moves); while both hold it, it sits at the hand-off point
    hold_off = (geo["hold"][0], geo["hold"][1])
    st_ = {"kind": "give", "n": a["n"], "item": item, "who": [a["a"], a["b"]], "holders": holders, "u": u,
           "hands": {a["a"]: ga, a["b"]: gb}, "ok": ok, "pt": H, "scale": s_it, "rot": rot,
           "grip_local": {a["a"]: gA, a["b"]: gB}, "phase": _phase(u, P),
           "_A": A, "_B": B, "_hold": hold_off, "_P": P}
    # eyelines: the giver looks at the object until it is taken, then at the receiver; the receiver looks at the
    # object from the reach until it is at the chest
    if u < P["both"][1]:
        _set_look(A, _rig_design(A, H, MA))
    if P["reach"][0] - .05 <= u < P["pull"][1] - .05:
        _set_look(B, _rig_design(B, H, MB))
    A.setdefault("contact_layers", []).append(st_)
    return st_


def _phase(u, P):
    for name in ("antic", "extend", "both", "release"):
        a, b = P[name]
        if a <= u < b:
            if name == "extend" and u >= P["reach"][0]:
                return "reach"
            return name
    return "pull" if u >= P["release"][0] else "reach"


def _rig_design(st, q, M):
    """M-space point -> the character's design space (look targets are design points of the looker)."""
    if M is None:
        return q
    inv = cairo.Matrix(*M)
    inv.invert()
    return inv.transform_point(*q)


def item_frame(s):
    """(centre (M-space), scale px per hand radius, rotation, per-holder grip points) of a give state's object.
    Uses the SOLVED hands (the drawn ones): one holder -> the object hangs from that hand at its grip offset,
    which slides from the chest-hold offset to the side grip during the reach / pull."""
    from . import stage2
    A, B = s["_A"], s["_B"]
    P = s["_P"]
    u = s["u"]
    cr, sr = math.cos(s["rot"]), math.sin(s["rot"])

    def off(g, sc):
        return (sc * (g[0] * cr - g[1] * sr), sc * (g[0] * sr + g[1] * cr))
    sc = s["scale"]
    hold = s["_hold"]
    if len(s["holders"]) == 2:
        c0 = s["pt"]
    elif s["holders"][0] == s["who"][0]:
        pose, J = stage2.posed(A)
        h = _scr(A, J["hand"][s["hands"][s["who"][0]]], _M(A))
        w = _ramp(u, P["antic"][1], P["extend"][1])
        g = s["grip_local"][s["who"][0]]
        lg = ((-hold[0]) * (1 - w) + g[0] * w, (-hold[1]) * (1 - w) + g[1] * w)
        o = off(lg, sc)
        c0 = (h[0] - o[0], h[1] - o[1])
    else:
        pose, J = stage2.posed(B)
        h = _scr(B, J["hand"][s["hands"][s["who"][1]]], _M(B))
        w = _ramp(u, P["pull"][0], P["pull"][1])
        g = s["grip_local"][s["who"][1]]
        lg = (g[0] * (1 - w) + (-hold[0]) * w, g[1] * (1 - w) + (-hold[1]) * w)
        o = off(lg, sc)
        c0 = (h[0] - o[0], h[1] - o[1])
    grips = {}
    for who in s["holders"]:
        g = s["grip_local"][who]
        if len(s["holders"]) == 1:
            stw = A if who == s["who"][0] else B
            w = (_ramp(u, P["antic"][1], P["extend"][1]) if stw is A else 1 - _ramp(u, P["pull"][0], P["pull"][1]))
            g = ((-hold[0]) * (1 - w) + g[0] * w, (-hold[1]) * (1 - w) + g[1] * w)
        o = off(g, sc)
        grips[who] = (c0[0] + o[0], c0[1] + o[1])
    return c0, sc, s["rot"], grips


def _M(st):
    return st.get("_M") if st.get("_M") is not None and st.get("_contact_M") else None


# ---------------------------------------------------------------- handshake
def _shake_side(st, J):
    """Right hand unless it holds something (then the left)."""
    if st.get("held_item"):
        held = _near(J)
        return "L" if held == "R" else "R"
    return "R"


def _handshake(a, A, B, t, Mf):
    u = t - a["at"]
    _face_partner(A, B, FACE_F, u, a["dur"], a["at"])
    _face_partner(B, A, FACE_F, u, a["dur"], a["at"])
    if u < 0 or u >= a["dur"]:
        return None
    MA, MB = Mf(A), Mf(B)
    baseA, JA = _base(A)
    baseB, JB = _base(B)
    sa, sb = _shake_side(A, JA), _shake_side(B, JB)
    _, JrA = rest_J(A["C"], A["f"])
    _, JrB = rest_J(B["C"], B["f"])
    shA = _scr(A, JrA["sh"][sa], MA)
    shB = _scr(B, JrB["sh"][sb], MB)
    yA = _scr(A, (0.0, JrA["sh"][sa][1] + A["C"]["upper"] * HS_Y), MA)[1]
    yB = _scr(B, (0.0, JrB["sh"][sb][1] + B["C"]["upper"] * HS_Y), MB)[1]
    ylo, yhi = max(yA, yB), min(yA, yB)
    pref = ((shA[0] + shB[0]) / 2, ylo + (yhi - ylo) * .25)
    RA = (A["C"]["upper"] + A["C"]["fore"]) * A["k"] * _mag(MA) * REACH
    RB = (B["C"]["upper"] + B["C"]["fore"]) * B["k"] * _mag(MB) * REACH
    H0, ok = project_discs(pref, [(shA, RA), (shB, RB)])
    # timeline
    t1 = HS_OFFER
    t2 = t1 + a["hesitate"]
    t3 = t2 + HS_ANTIC
    t4 = t3 + HS_REACH
    tb = t4 + a["bounces"] * HS_BOUNCE        # bounces end; the clasp is then held still (hold:) before the release
    t5 = tb + a.get("hold", 0.0)
    t6 = t5 + HS_RELEASE
    amp = HS_AMP * ((A["C"]["upper"] + A["C"]["fore"]) * A["k"] * _mag(MA) +
                    (B["C"]["upper"] + B["C"]["fore"]) * B["k"] * _mag(MB)) / 2
    bounce = 0.0
    if t4 <= u < tb:
        v = (u - t4) / (tb - t4)
        bounce = amp * math.sin(2 * math.pi * a["bounces"] * v) * (1 - .45 * v)
    H = (H0[0], H0[1] + bounce)
    hA0 = _scr(A, JA["hand"][sa], MA)
    hB0 = _scr(B, JB["hand"][sb], MB)
    sgA = _sgn(A, B)
    # offerer: hand out to the point, holds it there (a little short of it until the other arrives), releases
    if u < t1:
        pA = _lerp(hA0, H, _ramp(u, 0.0, t1))
    elif u < t5:
        pA = H
    else:
        pA = _lerp(H, hA0, _ramp(u, t5, t6))
    kindA = "shake" if u < t5 + HS_RELEASE * .5 else baseA["hand_kind"].get(sa, "relax")
    # receiver: looks at the hand, leans back a touch (anticipation), reaches, shakes, lets go
    lean_b = 0.0
    if t2 <= u < t4:
        lean_b = -.06 * math.sin(math.pi * min(1.0, (u - t2) / (t4 - t2)))
    if u < t3:
        pB = hB0
    elif u < t4:
        pB = _lerp(hB0, H, _ramp(u, t3, t4))
    elif u < t5:
        pB = H
    else:
        pB = _lerp(H, hB0, _ramp(u, t5, t6))
    kindB = "shake" if t3 + HS_REACH * .3 <= u < t5 + HS_RELEASE * .5 else baseB["hand_kind"].get(sb, "relax")
    B["lean_add"] = B.get("lean_add", 0.0) + lean_b * _sgn(B, A)
    A["hand_to"] = {sa: _rig(A, pA, MA) + (1.0, kindA)}
    B["hand_to"] = {sb: _rig(B, pB, MB) + (1.0, kindB)}
    for st, side, bp, bJ, M_ in ((A, "L" if sa == "R" else "R", baseA, JA, MA),
                                 (B, "L" if sb == "R" else "R", baseB, JB, MB)):
        fh = _free_hand(st, side, bp, bJ, M_, u, a["dur"])
        if fh is not None:
            st["hand_to"][side] = fh
    if t1 * .5 <= u < t4:
        _set_look(B, _rig_design(B, H, MB))           # B looks at the offered hand (the comedy beat)
    phase = ("offer" if u < t1 else "hesitate" if u < t2 else "antic" if u < t3 else "reach" if u < t4 else
             "contact" if u < tb else "hold" if u < t5 else "release")
    st_ = {"kind": "handshake", "n": a["n"], "who": [a["a"], a["b"]], "hands": {a["a"]: sa, a["b"]: sb},
           "pt": H, "phase": phase, "ok": ok, "u": u, "bounce": bounce, "contact": t4 <= u < t5,
           "clasp": t4 - HS_REACH * .15 <= u < t5 + HS_RELEASE * .3, "_A": A, "_B": B}
    if st_["clasp"]:
        A.setdefault("contact_layers", []).append(st_)
    return st_


# ---------------------------------------------------------------- hug
def _hug(a, A, B, t, Mf):
    u = t - a["at"]
    _face_partner(A, B, HUG_F, u, a["dur"], a["at"])
    _face_partner(B, A, HUG_F, u, a["dur"], a["at"])
    if u < 0 or u >= a["dur"]:
        return None
    MA, MB = Mf(A), Mf(B)
    ap = .38
    rel = .38
    w = _ramp(u, 0.0, ap) * (1 - _ramp(u, a["dur"] - rel, a["dur"]))
    warm = _ramp(u, ap * .35, ap) * (1 - _ramp(u, a["dur"] - rel, a["dur"] - rel * .4))
    hold0, hold1 = ap, a["dur"] - rel
    sq = 0.0
    if hold1 - hold0 > .3:
        mid = (hold0 + hold1) / 2
        sq = max(0.0, math.cos(min(math.pi / 2, abs(u - mid) / .22 * math.pi / 2))) if abs(u - mid) < .22 else 0.0
    # lean in: the gap between the chest fronts is closed half by each (pelvis forward with planted feet + lean)
    _, JrA = rest_J(A["C"], A["f"])
    _, JrB = rest_J(B["C"], B["f"])
    sg = _sgn(A, B)
    fa = _scr(A, (torso_edge(A["C"], JrA, JrA["C"][1] + A["C"]["torso"] * .18, sg), 0), MA)[0]
    fb = _scr(B, (torso_edge(B["C"], JrB, JrB["C"][1] + B["C"]["torso"] * .18, -sg), 0), MB)[0]
    gap = max(0.0, (fb - fa) * sg)
    for st, M_, Jr in ((A, MA, JrA), (B, MB, JrB)):
        sc = st["k"] * _mag(M_)
        need = (gap / 2 + 3 * sc) / sc                  # rig units each one closes (a little squash)
        dx = min(need * .55, 34.0)
        rest_ = max(0.0, need - dx)
        ln = min(.24, math.asin(min(1.0, rest_ / (st["C"]["torso"] * .85))))
        o = B if st is A else A
        s_ = _sgn(st, o)
        st["act_sit"] = {"w": 0.0, "px": s_ * dx * w, "hip": None}
        st["lean_add"] = st.get("lean_add", 0.0) + s_ * (ln * w + .03 * sq)
        # the taller one bends down to a short partner (a mother to her kid): knees bend, feet stay put
        ratio = (o["C"]["height"] * o["k"]) / max(1e-6, st["C"]["height"] * st["k"])
        if ratio < .9:
            c0 = float(st.get("crouch") or 0.0)
            st["stance_crouch"] = st.get("stance_crouch", c0)
            st["crouch"] = c0 + min(.4, (.9 - ratio) * 1.4) * w
            st["lean_add"] += s_ * min(.12, (.9 - ratio) * .4) * w
    # arms: each near arm wraps over the other's back (drawn over the other body), the far arm behind
    from . import stage2
    hands = {}
    for st, o, M_, Mo in ((A, B, MA, MB), (B, A, MB, MA)):
        Co = o["C"]
        _, Jo = rest_J(Co, o["f"])
        s_ = _sgn(st, o)
        _, Js = rest_J(st["C"], st["f"])
        near = _near(Js)
        far = "L" if near == "R" else "R"
        # the back of the other one, on its far side, at the hugger's shoulder height clamped to its torso
        sh = _scr(st, Js["sh"][near], M_)
        y_sh = _rig(o, sh, Mo)[1]
        # (J["C"] is the top of the torso: the hand goes on the upper back, below the other's shoulders and face)
        yb = min(max(y_sh + st["C"]["upper"] * .55 * st["k"] / o["k"], Jo["C"][1] + Co["torso"] * .24),
                 Jo["P"][1] - Co["torso"] * .25)
        xb = torso_edge(Co, Jo, yb, s_) - s_ * Co["hand_r"] * .35
        back_n = _scr(o, (xb, yb), Mo)

        yf = min(yb + Co["torso"] * .3, Jo["P"][1] - Co["torso"] * .05)
        xf = torso_edge(Co, Jo, yf, s_) - s_ * Co["hand_r"] * .6
        back_f = _scr(o, (xf, yf), Mo)
        sqz = sq * 4 * st["k"] * _mag(M_)
        back_n = (back_n[0] - s_ * sqz, back_n[1])
        base, Jb = _base(st)
        hn0 = _scr(st, Jb["hand"][near], M_)
        hf0 = _scr(st, Jb["hand"][far], M_)
        pn = _lerp(hn0, back_n, w)
        pf = _lerp(hf0, back_f, w)
        st["hand_to"] = {near: _rig(st, pn, M_) + (1.0, "open-flat" if w > .3 else None),
                         far: _rig(st, pf, M_) + (1.0, "open-flat" if w > .3 else None)}
        hands[st["who"]] = {"near": near, "far": far, "back": back_n, "w": w}
        if w > .3 and st.get("face") is not None and not (st.get("entry") or {}).get("look"):
            # cheek to cheek, each one looks past the other's shoulder (their faces cross on screen)
            _set_look(st, (st["face"][0] + s_ * 400 * st["k"], st["face"][1]))
    phase = "approach" if u < ap else ("release" if u >= a["dur"] - rel else ("squeeze" if sq > .05 else "hold"))
    st_ = {"kind": "hug", "n": a["n"], "who": [a["a"], a["b"]], "phase": phase, "u": u, "w": w,
           "wrap": warm > .02, "hands": {k: v["near"] for k, v in hands.items()},
           "far": {k: v["far"] for k, v in hands.items()}, "_A": A, "_B": B}
    for st in (A, B):
        st["_hug"] = st_
    return st_


# ---------------------------------------------------------------- sit / stand
def sit_geom(C, dirx):
    """Seated pelvis offset (rig x from the standing root) and hip height above the ankle line, and the chair:
    seat centre x, seat top y (rig units, ground 0), seat half depth, backrest side."""
    px = -dirx * C["thigh"] * .93
    hip = C["shin"] * 1.02
    seat_top = -(C["ankle_h"] + hip) + C["thigh_w"] * .42
    return {"px": px, "hip": hip, "seat_x": px - dirx * C["thigh"] * .08, "seat_y": seat_top,
            "half": C["thigh"] * .52, "back": -dirx}


def _sit(a, A, t, d, acts):
    """Sit (w 0 -> 1) or stand (1 -> 0) over [at, at + dur]; outside the window the state holds. The chair is in
    the shot whenever the character sits in it at some point of the shot."""
    u = (t - a["at"]) / a["dur"]
    cur = A.get("act_sit") or {}
    seated_before = cur.get("w", 0.0) >= 1.0
    # several sit / stand actions of one character: the latest one that has started wins
    mine = sorted((x for x in acts if x["kind"] in ("sit", "stand") and x["a"] == a["a"]), key=lambda x: x["at"])
    started = [x for x in mine if t >= x["at"]]
    if (started[-1] if started else mine[0]) is not a:
        return None
    sitting = a["kind"] == "sit"
    if u < 0:
        w = 0.0 if sitting else 1.0
        if not sitting and not seated_before:
            w = 1.0
    elif u >= 1:
        w = 1.0 if sitting else 0.0
    else:
        w = None
    if "_cf0" not in A:
        A["_cf0"] = (A["f"], A["ht"])
    f0, h0 = A["_cf0"]
    sg = 1.0 if f0 >= 0 else -1.0
    # the body turns side-on to sit (the thighs show): the head first, then the body, as the sit starts; a stand
    # turns back once up. The feet step round in place (eyeline.turn_feet) while the body turns.
    fS, hS = sg * max(abs(f0), SIT_F), sg * max(abs(h0), SIT_F * .8)
    us = t - a["at"]
    if sitting:
        tc, fa, ha, fb, hb = 0.0, f0, h0, fS, hS
    else:
        tc, fa, ha, fb, hb = a["dur"], fS, hS, f0, h0
    A["f"], A["ht"], _, _ = eyeline.blend(us, tc, fa, ha, fb, hb)
    A["turn"] = None
    A["turn_feet"] = None
    tau = us - tc - eyeline.BODY_LEAD
    if 0.0 <= tau <= eyeline.turn_window(fa, fb) + eyeline.body_dur(fa, fb):
        A["turn_feet"] = (fa, fb, tau)
    C = A["C"]
    g = sit_geom(C, sg)
    stand_hip = C["leg"] * rig.HIPK
    lean = 0.0
    squash = 0.0
    if w is None:
        if sitting:
            lean = .3 * _ramp(u, 0.0, .3) * (1 - _ramp(u, .62, 1.0)) + .04
            mv = _ramp(u, .15, .75)
            dn = _ramp(u, .25, .75)
            px = g["px"] * mv
            hip = stand_hip + (g["hip"] - stand_hip) * dn
            if u >= .75:
                squash = math.sin(min(1.0, (u - .75) / .2) * math.pi) * (1 - (u - .75) / .25)
                hip -= 5 * squash
            ww = mv
        else:
            # stand: lean forward and slide the hips forward first, then rise over the feet
            lean = .32 * _ramp(u, 0.0, .35) * (1 - _ramp(u, .6, 1.0))
            fw = _ramp(u, .08, .35)
            up = _ramp(u, .35, .85)
            px = g["px"] * (1 - .16 * fw) * (1 - up)
            hip = g["hip"] + (stand_hip - g["hip"]) * up
            if .3 <= u < .5:
                squash = -math.sin((u - .3) / .2 * math.pi) * .6
            ww = 1 - up
        A["act_sit"] = {"w": ww, "px": px, "hip": hip, "chair": a.get("chair", "plastic"), "squash": squash,
                        "act": max(ww, lean / .3)}
        A["lean_add"] = A.get("lean_add", 0.0) + sg * lean
    else:
        if w > 0:
            A["act_sit"] = {"w": 1.0, "px": g["px"], "hip": g["hip"], "chair": a.get("chair", "plastic"),
                            "squash": 0.0}
        else:
            A["act_sit"] = {"w": 0.0, "px": 0.0, "hip": None, "chair": a.get("chair", "plastic"), "squash": 0.0}
    A["chair"] = {"kind": a.get("chair", "plastic"), "dirx": sg, "squash": A["act_sit"].get("squash", 0.0),
                  "geom": g}
    return {"kind": a["kind"], "n": a["n"], "who": [a["a"]], "u": u, "phase": (
        "before" if u < 0 else "after" if u >= 1 else "move"), "_A": A}


def seated_chair(st):
    """Chair spec of a seated character (`seated: true` cast entries without a sit / stand action)."""
    s = st.get("act_sit")
    if not s or st.get("chair") is not None or s.get("w", 0) < 1:
        return
    sg = 1.0 if st["f"] >= 0 else -1.0
    st["f"] = sg * max(abs(st["f"]), SIT_F)
    st["ht"] = sg * max(abs(st["ht"]), SIT_F * .8)
    g = sit_geom(st["C"], sg)
    s.update(px=g["px"], hip=g["hip"])
    st["chair"] = {"kind": s.get("chair", "plastic"), "dirx": sg, "squash": 0.0, "geom": g}


# ------------------------------------------------------------------ drawing
def draw_chair(c, st, lw):
    """The chair under a sitter, in the sitter's rig units (c already at the character's root and scale)."""
    ch = st.get("chair")
    if not ch:
        return
    if ch["kind"] == "seat":
        return                          # G9: sits on the location's bench / seat row / rock, drawn by the set
    g = ch["geom"]
    sq = ch.get("squash", 0.0)
    kind = ch["kind"]
    sx, sy, half, back = g["seat_x"], g["seat_y"] + 5 * sq, g["half"], g["back"]
    gy = 0.0
    th = 12.0
    if kind == "stone":
        # G15: a flat, weathered rock: a wide flat top at the seat height, sloping sides, flat cel band and cracks
        w0 = half * 1.55
        top_y = sy - 2
        pts = [(sx - w0 * 1.08, gy), (sx - w0 * 1.02, top_y + 22), (sx - w0 * .8, top_y + 2), (sx - w0 * .2, top_y - 3),
               (sx + w0 * .55, top_y - 1), (sx + w0 * .95, top_y + 6), (sx + w0 * 1.1, top_y + 30), (sx + w0 * 1.15, gy)]
        path = lambda: flat.smooth_path(c, pts)
        flat.cel(c, path, "9c958a", "77716a", lw, flat.light_vec(), 18)
        flat.poly_path(c, [(sx - w0 * .75, top_y + 3), (sx + w0 * .85, top_y + 5), (sx + w0 * .8, top_y + 14),
                           (sx - w0 * .7, top_y + 12)])
        flat.src(c, "b3ada2"); c.fill()
        for a_, b_ in (((sx - w0 * .3, top_y + 20), (sx - w0 * .15, gy - 20)), ((sx + w0 * .5, top_y + 26),
                                                                                    (sx + w0 * .62, gy - 30))):
            flat.line(c, [a_, b_], "5f5a54", lw * .6)
        return
    if kind == "stool":
        col, dark = "b07a45", "8a5a2e"
    elif kind == "wooden":
        col, dark = "9c6b3f", "74492a"
    else:                               # a moulded plastic chair: every function hall, every chai stall
        col, dark = "d8473f", "b0352f"
    spread = 1 + .08 * max(0.0, sq)
    # legs
    for lx in (-half * .86 * spread, half * .86 * spread):
        flat.capsule_path(c, (sx + lx * .92, sy + th * .5), (sx + lx, gy - 2), 7.5, 6.5)
        flat.fill_ink(c, dark, lw)
    if kind == "plastic":
        flat.capsule_path(c, (sx - half * .8, sy + th * 2.3), (sx + half * .8, sy + th * 2.3), 4, 4)
        flat.fill_ink(c, dark, lw * .8)
    # backrest (behind the sitter)
    if kind != "stool":
        bx = sx + back * half * .92
        top = sy - (C_back_h(st))
        if kind == "plastic":
            c.move_to(bx, sy)
            c.curve_to(bx + back * 10, sy - 40, bx + back * 16, top + 30, bx + back * 12, top)
            c.line_to(bx - back * 34, top - 4)
            c.curve_to(bx - back * 30, top + 30, bx - back * 22, sy - 40, bx - back * 26, sy)
            c.close_path()
            flat.fill_ink(c, col, lw)
            for k in range(3):
                yy = top + 22 + k * 22
                flat.line(c, [(bx - back * 22, yy), (bx + back * 6, yy)], dark, lw * .8)
        else:
            flat.rrect_path(c, min(bx, bx - back * 16), top, 16, sy - top, 5)
            flat.fill_ink(c, dark, lw)
            flat.rrect_path(c, min(bx, bx - back * 40) - (0 if back > 0 else 0), top + 6, 40, 26, 6)
            flat.fill_ink(c, col, lw)
    # seat
    flat.rrect_path(c, sx - half * spread, sy, 2 * half * spread, th, 6)
    flat.fill_ink(c, col, lw)
    flat.line(c, [(sx - half * .8, sy + 3), (sx + half * .8, sy + 3)], flat.lighter(col, .3), lw * .7)


def C_back_h(st):
    return st["C"]["torso"] * .62


def draw_give(c, s, lw_of):
    """The object of a hand-off and every gripping hand's fingers over it (M-space; see item_frame)."""
    from . import stage2
    c0, sc, rot, grips = item_frame(s)
    c.save(); c.translate(*c0); c.rotate(rot); c.scale(sc, sc)
    A = s["_A"]
    rig.draw_item(c, s["item"], 1.0, lw_of(A) * A["k"] * _mag(_M(A)) / max(sc, 1e-6))
    c.restore()
    for who in s["holders"]:
        # the thumb of every hand holding it lies over the object's edge (Remotion prototype); the palm and the
        # rest of the hand are drawn by the figure, under the object
        st = s["_A"] if who == s["who"][0] else s["_B"]
        side = s["hands"][who]
        pose, J = stage2.posed(st)
        M = _M(st)
        C = st["C"]
        r = C["hand_r"]
        h = J["hand"][side]
        cx, cy = _rig(st, c0, M)
        dx, dy = cx - h[0], cy - h[1]
        n = math.hypot(dx, dy) or 1.0
        ux, uy = dx / n, dy / n
        c.save()
        if M is not None:
            c.transform(M)
        c.translate(*st["root"]); c.scale(st["k"], st["k"])
        lw = lw_of(st)
        tx, ty = h[0] + ux * r * .62, h[1] + uy * r * .62 - r * .28
        flat.capsule_path(c, (h[0] + ux * r * .1, h[1] - r * .45), (tx, ty), r * .3, r * .27)
        flat.fill_ink(c, C["skin"], lw * .85)
        c.restore()


def layers_for(order, lw_of, char_fn):
    """Character layers of a shot with contact: -> [(kind, key, draw)] in drawing order. Normally one layer per
    character (char_fn(st, parts)); a hug splits the two huggers into far arm / body / near arm layers interleaved
    so each near arm is drawn over the other's body (layer keys stay the character's, so the matte and the gates
    see one character); a sitter's chair goes right before the sitter; a hand-off object (with the gripping
    fingers) goes right after the later of its two characters."""
    order = list(order)
    ids = [id(st) for st in order]
    split = {}
    seen = set()
    for st in order:
        h = st.get("_hug")
        if not h or not h.get("wrap") or id(h) in seen:
            continue
        seen.add(id(h))
        A, B = h["_A"], h["_B"]
        if id(A) in ids and id(B) in ids:
            first, second = (A, B) if ids.index(id(A)) < ids.index(id(B)) else (B, A)
            split[id(first)] = (first, second)
            split[id(second)] = None
    gives = []
    for st in order:
        for s in st.get("contact_layers") or ():
            if all(s is not g for g in gives):
                gives.append(s)
    out, drawn = [], set()
    for st in order:
        if id(st) in split and split[id(st)] is None:
            continue
        group = split.get(id(st)) or (st,)
        for x in group:
            if x.get("chair"):
                out.append(("prop", f"chair:{x['who']}#{x['i']}", _chair_layer(x, lw_of)))
        if len(group) == 2:
            first, second = group
            k1, k2 = f"{first['who']}#{first['i']}", f"{second['who']}#{second['i']}"
            ha = first["C"]["height"] * first["k"]
            hb = second["C"]["height"] * second["k"]
            if min(ha, hb) / max(ha, hb) < HUG_SHORT:
                # a short partner (a kid): the tall one's near arm wraps the kid's back but passes BEHIND the kid's
                # head (the head is drawn after it), so it never crosses the face
                T, S = (first, second) if ha >= hb else (second, first)
                kT, kS = f"{T['who']}#{T['i']}", f"{S['who']}#{S['i']}"
                out += [("char", kS, char_fn(S, ("far",))), ("char", kT, char_fn(T, ("far",))),
                        ("char", kT, char_fn(T, ("body",))), ("char", kS, char_fn(S, ("torso",))),
                        ("char", kT, char_fn(T, ("near",))), ("char", kS, char_fn(S, ("head",))),
                        ("char", kS, char_fn(S, ("near",)))]
            else:
                out += [("char", k2, char_fn(second, ("far",))), ("char", k1, char_fn(first, ("far",))),
                        ("char", k1, char_fn(first, ("body",))), ("char", k2, char_fn(second, ("body",))),
                        ("char", k1, char_fn(first, ("near",))), ("char", k2, char_fn(second, ("near",)))]
        else:
            out.append(("char", f"{st['who']}#{st['i']}", char_fn(st, ("far", "body", "near"))))
        for x in group:
            drawn.add(id(x))
        for s in list(gives):
            if id(s["_A"]) in drawn and id(s["_B"]) in drawn:
                out.append(_contact_layer(s, lw_of, ids))
                gives.remove(s)
    for s in gives:              # one of the two is not drawn in this shot (framed out): the object still is
        out.append(_contact_layer(s, lw_of, ids))
    return out


def _contact_layer(s, lw_of, ids):
    if s["kind"] == "handshake":
        A, B = s["_A"], s["_B"]
        ia = ids.index(id(A)) if id(A) in ids else -1
        ib = ids.index(id(B)) if id(B) in ids else -1
        back = A if ia < ib else B
        if min(ia, ib) < 0:
            return ("prop", f"clasp#{s['n']}", lambda cc: None)
        return ("prop", f"clasp#{s['n']}", lambda cc, s=s, back=back: draw_clasp(cc, s, back, lw_of))
    return ("prop", f"item:{s['item']}#{s['n']}", _give_layer(s, lw_of))


def draw_clasp(c, s, back, lw_of):
    """Handshake: the fingers of the hand drawn behind wrap over the front hand (Remotion's clasp), so both hands
    read as holding each other at the shared point."""
    from . import stage2
    side = s["hands"][back["who"]]
    pose, J = stage2.posed(back)
    C = back["C"]
    r = C["hand_r"]
    h, e = J["hand"][side], J["elbow"][side]
    ux, uy = h[0] - e[0], h[1] - e[1]
    n = math.hypot(ux, uy) or 1.0
    ux, uy = ux / n, uy / n
    M = _M(back)
    c.save()
    if M is not None:
        c.transform(M)
    c.translate(*back["root"]); c.scale(back["k"], back["k"])
    lw = lw_of(back)
    sd = flat.darker(C["skin"], .93)
    for i in range(4):
        y0 = -r * .42 + i * r * .3
        a0 = (h[0] + ux * r * .55, h[1] + y0)
        a1 = (h[0] + ux * r * 1.05, h[1] + y0 + r * .12)
        flat.capsule_path(c, a0, a1, r * .17, r * .15)
        flat.fill_ink(c, C["skin"] if i % 2 == 0 else sd, lw * .7)
    c.restore()


def _chair_layer(st, lw_of):
    def draw(cc, st=st):
        M = _M(st)
        cc.save()
        if M is not None:
            cc.transform(M)
        cc.translate(*st["root"]); cc.scale(st["k"], st["k"])
        draw_chair(cc, st, lw_of(st))
        cc.restore()
    return draw


def _give_layer(s, lw_of):
    def draw(cc, s=s):
        draw_give(cc, s, lw_of)
    return draw


def mark_matrices(cast, on=True):
    """S5 framing: tell the contact helpers that each st['_M'] is live (the M-space is the frame, not design)."""
    for st in cast:
        if on:
            st["_contact_M"] = True
        else:
            st.pop("_contact_M", None)


# ------------------------------------------------------------------ telemetry
def telemetry(shown, Mout, ks=None, M_of=None):
    """Frame records of the active contacts (output px): [{type, n, who, phase, pt, hands: {who: [x, y]},
    dist (handshake: px between the two clasping hands), contact, item, holders, grips: [{who, hand, grip, d}],
    box, wrap / back (hug)}]. Mout: M-space -> output px matrix; ks(x, y) an optional keystone."""
    from . import stage2
    states = []
    for st in shown:
        for s in st.get("_contact") or ():
            if s not in states:
                states.append(s)

    def P(q):
        x, y = Mout.transform_point(*q)
        if ks is not None:
            x, y = ks(x, y)
        return (float(x), float(y))

    def Mx(st):
        return M_of(st) if M_of is not None else _M(st)

    def hand_px(st, side):
        pose, J = stage2.posed(st)
        return P(_scr(st, J["hand"][side], Mx(st)))
    out = []
    shown_ids = {id(s) for s in shown}
    for s in states:
        rec = {"type": s["kind"], "n": s["n"], "who": list(s["who"]), "phase": s.get("phase")}
        A = s.get("_A")
        B = s.get("_B")
        if any(x is not None and id(x) not in shown_ids for x in (A, B)):
            rec["offscreen"] = True
        if s["kind"] == "handshake":
            ha, hb = hand_px(A, s["hands"][s["who"][0]]), hand_px(B, s["hands"][s["who"][1]])
            pt = P(s["pt"])
            rec.update(pt=_r(pt), hands={s["who"][0]: _r(ha), s["who"][1]: _r(hb)}, dist=round(_dist(ha, hb), 3),
                       contact=bool(s["contact"]), ok=bool(s["ok"]), bounce=round(float(s["bounce"]), 3),
                       look_b=B.get("look_who"))
        elif s["kind"] == "give":
            c0, sc, rot, grips = item_frame(s)
            g = []
            for who in s["holders"]:
                st = A if who == s["who"][0] else B
                hp = hand_px(st, s["hands"][who])
                gp = P(grips[who])
                g.append({"who": who, "hand": _r(hp), "grip": _r(gp), "d": round(_dist(hp, gp), 3)})
            it = ITEMS.get(s["item"], ITEMS["phone"])["box"]
            cr, sr = math.cos(rot), math.sin(rot)
            pts = [P((c0[0] + sc * (x * cr - y * sr), c0[1] + sc * (x * sr + y * cr)))
                   for x, y in ((it[0], it[1]), (it[2], it[1]), (it[2], it[3]), (it[0], it[3]))]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            # both contact hands (the giver's and the receiver's, holding or not): the limb gate lets them touch
            hands = {w_: _r(hand_px(A if w_ == s["who"][0] else B, s["hands"][w_])) for w_ in s["who"]}
            rec.update(item=s["item"], holders=list(s["holders"]), grips=g, centre=_r(P(c0)), hands=hands,
                       box=[round(min(xs), 1), round(min(ys), 1), round(max(xs), 1), round(max(ys), 1)],
                       ok=bool(s["ok"]), look_a=A.get("look_who"), look_b=B.get("look_who"))
        elif s["kind"] == "hug":
            hs = {}
            for st in (A, B):
                hs[st["who"]] = _r(hand_px(st, s["hands"][st["who"]]))
            rec.update(w=round(float(s["w"]), 3), wrap=bool(s["wrap"]), hold=bool(s["w"] >= .9), hands=hs)
        else:
            pose, J = stage2.posed(A)
            rec.update(pelvis=_r(P(_scr(A, J["P"], Mx(A)))), sit_w=round(float((A.get("act_sit") or {}).get("w", 0)), 3),
                       squash=round(float((A.get("chair") or {}).get("squash", 0.0)), 3), u=round(float(s["u"]), 4))
        out.append(rec)
    # every object carried at the chest by one character (not in a hand-off): attached to that hand
    for st in shown:
        if st.get("C") is None or st["C"]["kind"] != "human":
            continue
        pose, J = stage2.posed(st)
        for side, item in (pose.get("held") or {}).items():
            if item in ("phone-ear",) or item not in ITEMS:
                continue
            hp = P(_scr(st, J["hand"][side], Mx(st)))
            out.append({"type": "held", "who": [st["who"]], "item": item, "holders": [st["who"]],
                        "grips": [{"who": st["who"], "hand": _r(hp), "grip": _r(hp), "d": 0.0}]})
    return out


def _r(p):
    return [round(float(p[0]), 2), round(float(p[1]), 2)]


# ------------------------------------------------------------------ audio
def sfx_events(shot, d, preset=None, fps=None):
    """[(t seconds into the shot, sfx name, recipe, gain)] for the shot's contact actions: a tap when the receiver
    takes the object, a pat on every handshake bounce (the first loudest), two back pats in a hug's squeeze, a plop
    when the chair takes a sitter, a creak as it lets go."""
    ps = (preset or {}).get("sfx") or {}
    out = []

    def add(t, name, g=1.0):
        rec = ps.get(name, SFX[name])
        rec = {"type": "file", "path": rec} if isinstance(rec, str) else rec
        out.append((t, name, rec, g))
    for a in actions(shot, d):
        if not a.get("sfx", True):
            continue
        n0 = len(out)
        if a["kind"] == "give":
            add(a["at"] + .52 / GIVE_DUR * a["dur"], "contact-tap")
        elif a["kind"] == "handshake":
            t4 = a["at"] + HS_OFFER + a["hesitate"] + HS_ANTIC + HS_REACH
            for i in range(a["bounces"]):
                add(t4 + (i + .25) * HS_BOUNCE, "contact-pat", 1.0 if i == 0 else .5)
        elif a["kind"] == "hug":
            mid = a["at"] + (.38 + a["dur"] - .38) / 2
            add(mid - .08, "contact-pat", .7)
            add(mid + .12, "contact-pat", .55)
        elif a["kind"] == "sit":
            add(a["at"] + .75 * a["dur"], "contact-plop")
            add(a["at"] + .8 * a["dur"], "contact-creak", .8)
        elif a["kind"] == "stand":
            add(a["at"] + .38 * a["dur"], "contact-creak")
        out[n0:] = [e for e in out[n0:] if 0.0 <= e[0] < d]
    from . import clips
    out += clips.sfx_events(shot, d, preset, fps)     # Stage 0b clip sound cues, each on its key's frame
    return out


# ------------------------------------------------------------------ validation
def check_shot(s, cast_ids, where):
    """Schema errors for a shot's `action:` list -> [str]."""
    errs = []
    acts = s.get("action")
    if acts is None:
        return errs
    if not isinstance(acts, list):
        return [f"{where}: action must be a list of verbs ({', '.join(KINDS)})"]
    for i, a in enumerate(acts):
        w = f"{where} action {i + 1}"
        if not isinstance(a, dict):
            errs.append(f"{w}: must be a mapping like {{give: {{from, to, item}}, at, dur}}")
            continue
        if a.get("clip") is not None and not any(k in a for k in KINDS):
            from . import clips
            clips.check_action(w, a, cast_ids, errs, [])       # Stage 0b: a two-person clip (slap, push...)
            continue
        kinds = [k for k in KINDS if k in a]
        if len(kinds) != 1:
            errs.append(f"{w}: needs exactly one verb of {', '.join(KINDS)}")
            continue
        k = kinds[0]
        v = a[k]
        for tk in ("at", "dur", "since"):
            if tk in a:
                try:
                    tsec(a[tk], 10.0)
                except (TypeError, ValueError):
                    errs.append(f"{w}: bad {tk} {a[tk]!r}")
        if k == "give":
            if not isinstance(v, dict) or not v.get("from") or not v.get("to"):
                errs.append(f"{w}: give needs {{from, to, item}}")
                continue
            for kk in ("from", "to"):
                if cast_ids and v[kk] not in cast_ids:
                    errs.append(f"{w}: give {kk} '{v[kk]}' is not in the shot's cast")
            if v["from"] == v["to"]:
                errs.append(f"{w}: give from and to are the same character")
            if str(v.get("item", "phone")) not in ITEMS:
                errs.append(f"{w}: unknown item '{v.get('item')}' (allowed: {', '.join(ITEM_NAMES)})")
        elif k in ("handshake", "hug"):
            who = list(v) if isinstance(v, (list, tuple)) else [v, a.get("with")]
            if len(who) != 2 or not all(isinstance(x, str) for x in who) or who[0] == who[1]:
                errs.append(f"{w}: {k} needs two different characters: {k}: [a, b]")
                continue
            for x in who:
                if cast_ids and x not in cast_ids:
                    errs.append(f"{w}: {k} '{x}' is not in the shot's cast")
            if k == "handshake":
                if "bounces" in a and not (isinstance(a["bounces"], int) and 2 <= a["bounces"] <= 3):
                    errs.append(f"{w}: handshake bounces must be 2 or 3")
                if "offer" in a and a["offer"] not in who:
                    errs.append(f"{w}: handshake offer must be one of {who}")
        else:
            who = v if isinstance(v, str) else (v or {}).get("who") if isinstance(v, dict) else None
            if not who:
                errs.append(f"{w}: {k} needs a character: {{{k}: bunty, at, dur}}")
            elif cast_ids and who not in cast_ids:
                errs.append(f"{w}: {k} '{who}' is not in the shot's cast")
            if "chair" in a and a["chair"] not in CHAIRS:
                errs.append(f"{w}: chair must be one of {', '.join(CHAIRS)}")
    return errs
