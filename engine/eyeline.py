"""S7 eyelines (format 2): who looks at whom, the 180-degree rule across shots, heads that turn before bodies.

Scene geography (annotate(R), run by render.prepare for format 2). Consecutive shots on one background form a scene.
The left-to-right order of its characters is set by the first shot that shows them together and is kept for the rest
of the scene (180-degree rule, skill §8): a later slot-staged shot that lists the same people in another order is
re-slotted, so nobody swaps sides across a cut. `cross: true` on a shot lets its staging set a new order (a
deliberate crossing the audience sees). Explicit positions that contradict the order are reported
(side_warnings(), the direction check's `eyelines` item).

Who looks at whom (an `auto` look): a listener looks at the speaker; the speaker looks at the one they answer (the
scene's previous speaker), else at the next speaker, else at the nearest character. When that person is not in the
shot, the character looks towards the side where they stand in the scene, at their eye height (a virtual target
off the frame), not at the camera, so a close-up of Bunty looks screen-right and up when Sir stands to his right.

Turns (segments()): when a character's look target changes inside a shot (`look:` keys, or a listener turning to a
new speaker just after a cut), the eyes go first (a saccade on the change frame), the head turns at once and the body
follows BODY_LEAD later. A body turn that swaps the facing side steps each foot in place (turn_feet()), so no shoe
slides or flips on the floor.
"""
import math

from . import rig
from .anim import tsec

HEAD_T = .22          # shortest head turn (s); a big turn takes longer so the head never exceeds walk.HEAD_RATE
HEAD_RATE = 3.6       # rig ht units per second (= walk.HEAD_RATE, 0.12 per frame at 30 fps)
BODY_LEAD = .14       # the body starts turning this long after the head (4 frames at 30 fps; the gate needs >= 2)
BODY_T = .36          # shortest body turn (s)
BODY_RATE = 2.4       # rig f units per second, peak
CUT_TURN = .12        # after a cut, a listener whose speaker changed turns to the new one this late (reaction time)
STEP_T = .2           # a body turn that swaps sides: each foot lifts in place for this long, the second one later
STEP_GAP = .14        # ... starting this long after the first
STEP_LIFT = .035      # lift of a turning step, share of the leg
VIRTUAL_DX = .9       # a virtual (off-screen) look target stands this many figure heights to the side


def _bg(shot):
    return shot.get("background") or ""


def _slot_x(shot, i, n, camera):
    from . import stage2
    if camera:
        return stage2.slot_v2("wide", i, n)[0]
    return stage2.slot_v2(shot.get("type", "close-up"), i, n)[0]


def _entry_x(shot, e, i, n, camera):
    """(x at the end of the shot, movable by re-slotting) of a cast entry, design units (ordering only)."""
    from .shots import POSITIONS
    w = e.get("walk") if isinstance(e.get("walk"), dict) else None
    pos = e.get("position")
    fixed = "x" in e or "y" in e or pos is not None or (w is not None and "dir" not in w)
    x = _slot_x(shot, i, n, camera)
    if isinstance(pos, str) and pos in POSITIONS:
        x = POSITIONS[pos][0]
    elif isinstance(pos, (list, tuple)) and len(pos) == 2:
        x = float(pos[0])
    if "x" in e:
        try:
            v = e["x"]
            x = float(v if isinstance(v, (int, float)) else (v.get("to", v.get("from", x)) if isinstance(v, dict)
                                                             else v[-1]["v"] if isinstance(v, list) else v))
        except (TypeError, ValueError, KeyError, IndexError):
            pass
    if w is not None and isinstance(w.get("to"), (int, float)):
        x = float(w["to"])
    return x, not fixed


def _merge(seq, order, cross):
    """New scene order (left to right) after a shot whose members stand in `order` (left to right)."""
    if cross:
        known = [w for w in seq if w in order]
        if not known:
            return seq + [w for w in order if w not in seq]
        at = seq.index(known[0])
        rest = [w for w in seq if w not in order]
        at = min(at, len(rest))
        return rest[:at] + list(order) + rest[at:]
    out = list(seq)
    for j, w in enumerate(order):
        if w in out:
            continue
        left = next((order[q] for q in range(j - 1, -1, -1) if order[q] in out), None)
        if left is not None:
            out.insert(out.index(left) + 1, w)
            continue
        right = next((order[q] for q in range(j + 1, len(order)) if order[q] in out), None)
        if right is not None:
            out.insert(out.index(right), w)
        elif not out:
            out.append(w)
        else:
            out.append(w)       # nobody it stood with is known yet: to the right (only used for side questions)
    return out


def annotate(R):
    """Scene geography for every shot of a format-2 episode -> R["eyeline"] = {"shots": [info...], "by_id": ...}.
    info: scene, seq_in (order before the shot), seq (after), perm {cast index: slot index}, cross, speaker,
    addressee, prev_target {who: who}, warn [str]."""
    from . import framing
    shots = R["shots"]
    infos = []
    seq, scene, prev_bg = [], -1, None
    for si, shot in enumerate(shots):
        bg = _bg(shot)
        if bg != prev_bg or shot.get("split") or shot.get("pov"):
            scene += 1
            seq = []
        prev_bg = None if (shot.get("split") or shot.get("pov")) else bg
        cast = [e for e in (shot.get("cast") or []) if isinstance(e, dict) and e.get("who")]
        n = len(shot.get("cast") or [])
        camera = framing.is_camera(shot)
        cross = bool(shot.get("cross"))
        xs, mov = {}, {}
        for i, e in enumerate(shot.get("cast") or []):
            if not isinstance(e, dict) or not e.get("who"):
                continue
            xs[i], mov[i] = _entry_x(shot, e, i, n, camera)
        first = {}
        for i, e in enumerate(shot.get("cast") or []):
            if isinstance(e, dict) and e.get("who") and e["who"] not in first:
                first[e["who"]] = i
        perm, warn = {}, []
        seq_in = list(seq)
        if not cross and not shot.get("split"):
            known = [i for w, i in first.items() if w in seq and mov.get(i)]
            if len(known) >= 2:
                slots = sorted(known, key=lambda i: (xs[i], i))
                members = sorted(known, key=lambda i: seq.index(cast_who(shot, i)))
                for m_, s_ in zip(members, slots):
                    if m_ != s_:
                        perm[m_] = s_
                xs = dict(xs)
                old = dict(xs)
                for m_, s_ in perm.items():
                    xs[m_] = old[s_]
            # explicit positions that contradict the scene's order
            fixed = [(w, i) for w, i in first.items() if w in seq]
            for a in range(len(fixed)):
                for b in range(a + 1, len(fixed)):
                    (wa, ia), (wb, ib) = fixed[a], fixed[b]
                    if mov.get(ia) and mov.get(ib):
                        continue
                    want = seq.index(wa) < seq.index(wb)
                    if abs(xs[ia] - xs[ib]) > 1e-6 and (xs[ia] < xs[ib]) != want:
                        warn.append(f"shot {si + 1} ({shot.get('id', '?')}): {wa} and {wb} swap sides against the "
                                    f"scene (180-degree rule); add `cross: true` if the crossing is meant")
        order = [w for w, i in sorted(first.items(), key=lambda p: (xs[p[1]], p[1]))]
        alt = isinstance(shot.get("_seg"), dict) and shot["_seg"].get("kind") != "own"
        if not shot.get("split") and not alt:      # B1: a cut planner's alternate piece keeps the scene's order
            seq = _merge(seq, order, cross)
        infos.append({"scene": scene, "seq_in": seq_in, "seq": list(seq), "perm": perm, "cross": cross,
                      "speaker": shot.get("speaker"), "cast": list(first), "warn": warn, "bg": bg})
    # who the speaker answers, and where everyone last looked in the scene before this shot (cut turns)
    for si, inf in enumerate(infos):
        sp = inf["speaker"]
        same = [j for j, q in enumerate(infos) if q["scene"] == inf["scene"]]
        prev = [infos[j]["speaker"] for j in same if j < si and infos[j]["speaker"] not in (None, sp)]
        nxt = [infos[j]["speaker"] for j in same if j > si and infos[j]["speaker"] not in (None, sp)]
        inf["addressee"] = prev[-1] if prev else (nxt[0] if nxt else None)
    last, scene = {}, None
    for si, inf in enumerate(infos):
        if inf["scene"] != scene:
            last, scene = {}, inf["scene"]
        inf["prev_target"] = dict(last)
        done = set()
        for e in shots[si].get("cast") or []:
            if isinstance(e, dict) and e.get("who") and e["who"] not in done:
                done.add(e["who"])
                w = _end_target(e, inf)
                if w is not None:
                    last[e["who"]] = w
    by_id = {id(s): q for s, q in zip(shots, infos)}
    R["eyeline"] = {"shots": infos, "by_id": by_id}
    return R["eyeline"]


def cast_who(shot, i):
    return (shot.get("cast") or [])[i]["who"]


def _spec_who(spec):
    if isinstance(spec, dict) and "at" in spec:
        return str(spec["at"])
    if isinstance(spec, str) and spec.startswith("at:"):
        return spec[3:].strip()
    return None


def _end_target(e, inf):
    """Who a cast entry looks at by the end of its shot (None: a direction, the camera or nobody)."""
    spec = e.get("look")
    if isinstance(spec, list) and spec and all(isinstance(k, dict) and "look" in k for k in spec):
        spec = spec[-1].get("look")
    if spec in (None, "auto"):
        who = e["who"]
        sp = inf["speaker"]
        if who != sp and sp and (sp in inf["cast"] or sp in inf["seq"]):
            return sp
        if who == sp:
            a = inf.get("addressee")
            others = [w for w in inf["cast"] if w != who]
            if a and (a in inf["cast"] or (not others and a in inf["seq"])):
                return a
            if others and who in inf["seq"]:
                return min(others, key=lambda w: abs(inf["seq"].index(w) - inf["seq"].index(who))
                           if w in inf["seq"] else 99)
        return None
    return _spec_who(spec)


def info(R, shot):
    ey = R.get("eyeline")
    if not ey:
        return None
    return ey["by_id"].get(id(shot))


def side_of(R, shot, a, b):
    """+1 if b stands to the right of a in the scene (at this shot, else the nearest shot of the scene that shows
    both), -1 if left, 0 if unknown."""
    ey = R.get("eyeline")
    inf = info(R, shot)
    if not ey or inf is None:
        return 0
    infos = ey["shots"]
    si = infos.index(inf)
    sc = inf["scene"]
    order = [si] + [j for j in range(si + 1, len(infos)) if infos[j]["scene"] == sc] + \
        [j for j in range(si - 1, -1, -1) if infos[j]["scene"] == sc]
    for j in order:
        sq = infos[j]["seq"]
        if a in sq and b in sq:
            return 1 if sq.index(b) > sq.index(a) else -1
    return 0


def slot_perm(R, shot, view):
    """{cast index: slot index} re-slotting of a shot (180-degree rule), or None. Only for the shot's own cast
    (a phase with another cast list keeps its slots)."""
    inf = info(R, shot) if R else None
    if not inf or not inf["perm"] or view.get("cast") is not shot.get("cast"):
        return None
    return inf["perm"]


# ------------------------------------------------------------------ look segments and turns
def _spec_list(spec):
    if isinstance(spec, list) and spec and all(isinstance(k, dict) and "look" in k for k in spec):
        return spec
    return None


def segments(R, shot, st, d):
    """[(t_start, look spec)] of a placed cast entry over its shot (the first starts at 0). Cut turn: a character
    whose look target at the end of the previous shot (same scene) differs from its first target here starts the
    shot still looking at the old one and turns CUT_TURN later."""
    spec = st.get("look_spec")
    # keyed by the spec too: split-screen panes share the shot and cast index but not the look
    key = (id(shot), st["i"], st["who"], repr(spec), round(float(d), 4))
    cache = R.setdefault("_look_segs", {}) if R is not None else {}
    if key in cache:
        return cache[key]
    if len(cache) > 4096:
        cache.clear()
    keys = _spec_list(spec)
    if keys:
        segs = sorted(((max(0.0, tsec(k.get("t", 0), d)), k.get("look")) for k in keys), key=lambda p: p[0])
        segs[0] = (0.0, segs[0][1])
    else:
        segs = [(0.0, spec)]
    inf = info(R, shot) if R is not None else None
    dr = (R or {}).get("preset", {}).get("direction") if R is not None else None
    cut_on = not (isinstance(dr, dict) and dr.get("cut_turn") is False)
    if inf and cut_on and not (st.get("entry") or {}).get("walk"):
        old = inf["prev_target"].get(st["who"])
        new = _first_target(st, segs[0][1], inf)
        if old and new and old != new and old != st["who"] and d > CUT_TURN + BODY_LEAD + BODY_T:
            t1 = segs[1][0] if len(segs) > 1 else d
            if t1 > CUT_TURN + .05:
                segs = [(0.0, "at:" + old), (CUT_TURN, segs[0][1])] + segs[1:]
    if not keys and spec in (None, "auto") and shot is not None:
        # S8/S9 contact: a give, handshake or hug partner is looked at from a little before the action to its end
        # (engine/contact.py look_windows); the head then turns before the body as for any new target
        from . import contact
        t_min = CUT_TURN if len(segs) > 1 and segs[1][0] == CUT_TURN else 0.0
        for t0, t1, who in contact.look_windows(shot, st["who"], d):
            segs = _overlay(segs, max(t0, t_min), t1, "at:" + who)
    cache[key] = segs
    return segs


def _overlay(segs, t0, t1, look):
    """segs with `look` over [t0, t1) (the earlier looks resume at t1)."""
    if t1 <= t0:
        return segs
    def at(t):
        return [lk for ts, lk in segs if ts <= t + 1e-9][-1]
    out = [(ts, lk) for ts, lk in segs if ts < t0 - 1e-9]
    out.append((t0, look))
    after = [(ts, lk) for ts, lk in segs if ts > t1 + 1e-9]
    out.append((t1, at(t1)))
    out += after
    # drop repeats (a segment that does not change the look)
    res = []
    for ts, lk in out:
        if res and res[-1][1] == lk:
            continue
        res.append((ts, lk))
    if res and res[0][0] > 0:
        res[0] = (0.0, res[0][1])
    return res


def _first_target(st, spec, inf):
    w = _spec_who(spec)
    if w:
        return w
    if spec in (None, "auto"):
        sp = inf["speaker"]
        if st["who"] != sp and sp:
            return sp
        if st["who"] == sp:
            return inf.get("addressee") or None
    return None


def _smooth(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def blend(t, tc, f0, ht0, f1, ht1):
    """(f, ht, wh, wb) of a turn that starts at tc from facing (f0, ht0) to (f1, ht1): the head at once, the body
    BODY_LEAD later; each turn lasts long enough to stay under its peak rate."""
    th = max(HEAD_T, 1.5 * abs(ht1 - ht0) / HEAD_RATE)
    tb = body_dur(f0, f1)
    wh = _smooth((t - tc) / th)
    wb = _smooth((t - tc - BODY_LEAD) / tb)
    return f0 + (f1 - f0) * wb, ht0 + (ht1 - ht0) * wh, wh, wb


def body_dur(f0, f1):
    tb = max(BODY_T, 1.5 * abs(f1 - f0) / BODY_RATE)
    if (f0 >= 0) != (f1 >= 0):
        tb = max(tb, STEP_GAP + STEP_T + .04)
    return tb


def turn_feet(C, f0, f1, tau, crouch=0.0, stance=1.0, x=0.0, ground=0.0):
    """Feet of a standing body turn from f0 to f1, tau seconds after the body started turning: (feet, feet_f, lifted)
    for rig.make_pose, or None when the stance does not change. Each foot lifts in place in turn (the one on the side
    the body turns towards first) and comes down at its new stance, facing the new way: planted feet never slide
    and a shoe never flips on the floor."""
    if C.get("kind") != "human":
        return None
    a = rig.stance_feet(C, f0, stance, crouch, x, ground)
    b = rig.stance_feet(C, f1, stance, crouch, x, ground)
    swap = (f0 >= 0) != (f1 >= 0)
    if not swap and max(abs(a[s][0] - b[s][0]) for s in "RL") < .5:
        return None
    first = "L" if f1 > f0 else "R"            # L is the screen-right foot
    order = (first, "R" if first == "L" else "L")
    lift_h = STEP_LIFT * C["leg"]
    feet, ff, lifted = {}, {}, {}
    for n_, s_ in enumerate(order):
        t0 = n_ * STEP_GAP
        w = (tau - t0) / STEP_T
        if w <= 0:
            feet[s_], ff[s_] = a[s_], f0
        elif w >= 1:
            feet[s_], ff[s_] = b[s_], f1
        else:
            x = a[s_][0] + (b[s_][0] - a[s_][0]) * _smooth(w)
            feet[s_] = (x, a[s_][1] - lift_h * math.sin(math.pi * w))
            ff[s_] = f1 if w >= .5 else f0
            lifted[s_] = True
    return feet, ff, lifted


def turn_window(f0, f1):
    """Seconds after the body starts turning that turn_feet still moves a foot."""
    return STEP_GAP + STEP_T


# ------------------------------------------------------------------ virtual targets
def virtual_face(st, other_C, side, k):
    """Design point an off-screen character stands at for st's eyeline: to `side` (+1 right) at their eye height,
    VIRTUAL_DX figure heights away (st at scale k)."""
    hs = rig.head_centre_height(st["C"])
    ho = rig.head_centre_height(other_C)
    dx = VIRTUAL_DX * max(rig.figure_height(st["C"]), rig.figure_height(other_C)) * k
    gx, gy = st["root"]
    return (st["face"][0] + side * dx, gy - ho * k - (hs * k - (gy - st["face"][1])))
