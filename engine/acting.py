"""S10 acting (format 2): the acting layer between the episode's mood keys and the rig (video-direction skill §9).

Everything here is a pure function of (shot, cast entry, t), so frames can be drawn in any order by any worker.

* **Anticipate, act, overshoot, settle.** A mood change (a mood keyframe, a `react:` beat) is not a pop: the rig
  blends the old pose into the new one with a weight w(tau) that first moves a little the other way
  (anticipation, 3 frames at 30 fps), then moves fast past the target (act 4-6 frames + overshoot 2-3), then
  settles back onto it (4-6 frames). Hands, body lean, head pitch / roll, knees and the numeric face parameters
  (lids, brows, smile, pupils) all ride the same curve; categorical things (mouth shape, hand shapes, held items,
  comic marks) switch at w = 0.5. `shocked` freezes first (no anticipation, the idle motion stops), then jolts
  with a bigger overshoot; `sad` and `suspicious` are slow.
* **Emotion bodies.** Each skill emotion has eyes + brows + mouth (rig.EXPR), hands (rig.MOOD_GESTURE) and a body
  (BODY here): happy bounces, angry leans in, scared shrinks back, shocked leans back with the chin up, sad slumps
  with the head down and moves slowly, smug leans back chin up, confused tilts the head, suspicious leans in slowly,
  embarrassed drops the head and tilts it away.
* **Never frozen.** Every character always has an idle layer (a slow lean sway, a head roll drift, a weight shift)
  on top of the rig's breathing and the seeded 2-4 s blinks (rig.auto_blink). A legacy `still: true` becomes a
  hold in format 2: gestures stop, breathing, blinks and a smaller idle keep going.
* **Listeners react, mouth closed.** In a shot with a speaker, every other human who is not talking gets listener
  beats every 1.0-1.7 s (nods, brow raises, head tilts, small closed smiles, squints, small lean-ins; the pool
  depends on the mood) and keeps the mouth closed (rig.LISTEN_MOUTH: a grin becomes a closed smile, a dropped jaw a
  pursed mouth). Cast `listen: false` turns the beats off.
* **Group reactions in a wave.** Mood keys of two or more characters at the same moment (or a shot `react:` beat)
  start one after the other, leader first, then outwards in cast order, 3-6 frames apart (seeded per shot).
"""
import math
import random

from .anim import tsec
from . import compat

REF_FPS = 30.0

# (anticipation, act, overshoot, settle) in frames at 30 fps, anticipation depth a and overshoot o (shares of the
# move), freeze: the anticipation is a held freeze (shocked: freeze, then jolt)
PROFILES = {
    "default": dict(antic=3, act=5, over=3, settle=5, a=.12, o=.14, freeze=False),
    "happy": dict(antic=3, act=4, over=3, settle=6, a=.12, o=.2, freeze=False),
    "laugh": dict(antic=3, act=4, over=3, settle=6, a=.12, o=.2, freeze=False),
    "angry": dict(antic=3, act=4, over=2, settle=5, a=.16, o=.16, freeze=False),
    "scared": dict(antic=2, act=4, over=3, settle=6, a=.14, o=.18, freeze=False),
    "shocked": dict(antic=4, act=3, over=3, settle=6, a=0.0, o=.26, freeze=True),
    "sad": dict(antic=4, act=9, over=3, settle=8, a=.06, o=.07, freeze=False),
    "cry": dict(antic=4, act=9, over=3, settle=8, a=.06, o=.07, freeze=False),
    "smug": dict(antic=3, act=6, over=3, settle=6, a=.1, o=.1, freeze=False),
    "confused": dict(antic=3, act=6, over=3, settle=6, a=.1, o=.12, freeze=False),
    "suspicious": dict(antic=3, act=8, over=3, settle=8, a=.1, o=.08, freeze=False),
    "embarrassed": dict(antic=3, act=5, over=3, settle=6, a=.12, o=.12, freeze=False),
}
BEAT_PROF = dict(antic=2, act=4, over=2, settle=3, a=.15, o=.22, freeze=False)

# body of an emotion (skill §9 table, "Body and hands" column; hands come from rig.MOOD_GESTURE):
# lean (radians, + = forward along the facing), hp (head pitch, + = chin up), tilt (head roll, radians, towards the
# facing), crouch (knee bend), bounce (units of knee dip) with its rate, slow (idle speed), ramp (s to lean in fully)
BODY = {
    "happy": dict(hp=.1, bounce=4.0, rate=6.5),
    "laugh": dict(hp=.15, lean=-.03),
    "love": dict(hp=.08, tilt=.07),
    "angry": dict(lean=.08, hp=-.14),
    "determined": dict(lean=.04, hp=-.08),
    "evil": dict(lean=.04, hp=-.12),
    "scared": dict(lean=-.07, hp=-.1),
    "shocked": dict(lean=-.07, hp=.16),
    "sad": dict(lean=.06, hp=-.5, crouch=.06, slow=.7),
    "cry": dict(lean=.06, hp=-.45, crouch=.06, slow=.7),
    "smug": dict(lean=-.05, hp=.35, tilt=.05),
    "confused": dict(hp=.05, tilt=.16),
    "suspicious": dict(lean=.07, hp=-.16, tilt=-.05, ramp=1.4),
    "embarrassed": dict(lean=.02, hp=-.28, tilt=.09, crouch=.04),
    "secretive": dict(lean=.05, hp=-.1),
}

# listener beats: kind -> (duration s, channel, amount)
BEATS = {
    "nod": (.55, "hp", -.38),
    "brow": (.75, "brow", .42),
    "tilt": (.9, "tilt", .09),
    "smile": (1.0, "smile", .32),
    "squint": (.8, "open", -.22),
    "lean": (1.1, "lean", .04),
}
POSITIVE = ("nod", "smile", "brow", "tilt", "nod")
POOLS = {
    "idle": POSITIVE, "happy": POSITIVE, "laugh": POSITIVE, "love": POSITIVE, "smug": ("nod", "tilt", "smile", "brow"),
    "angry": ("squint", "lean", "nod"), "determined": ("squint", "nod", "lean"), "evil": ("squint", "smile", "lean"),
    "scared": ("brow", "nod", "lean"), "shocked": ("brow", "lean", "brow"),
    "sad": ("nod", "tilt", "brow"), "cry": ("nod", "tilt"),
    "confused": ("tilt", "brow", "squint"), "suspicious": ("squint", "lean", "tilt"),
    "embarrassed": ("nod", "smile", "tilt"), "secretive": ("nod", "squint"),
}
SIZE_LEAN = {"close-up": .3, "ecu": .2, "medium": .6, "ots": .6}   # forward lean per shot size (play it small)
HELD_CU_TILT = .5             # the head roll in a close-up that shows a held / raised item beside the face
# S11 lip sync: a stressed syllable raises the speaker's brows by this much (brow units; happy is .55, shocked 1.25)
# times the stress pulse (engine/lipsync.stress_pulse, 0..1). Brows only: the eyes keep their size, so eyelines and
# lids are the same with or without audio
STRESS_BROW = .38
TURN_OUT, TURN_HOLD, TURN_IN = .3, .45, .45   # s: forward lean out before a turn, held off during it, back in
LISTEN_GAP = (1.0, 1.7)      # s between listener beats (an expression change at least every 3 s, motion every 1 s)


def smooth(x):
    x = 0.0 if x <= 0 else 1.0 if x >= 1 else x
    return x * x * x * (x * (6 * x - 15) + 10)


def profile(mood):
    from . import rig
    m = rig.MOOD_ALIAS.get(mood, mood)
    return PROFILES.get(m, PROFILES["default"])


def curve_len(prof):
    """Seconds from the onset until the pose has settled."""
    return (prof["antic"] + prof["act"] + prof["over"] + prof["settle"]) / REF_FPS


def curve(tau, prof):
    """Blend weight of a pose change tau seconds after its onset: 0 -> -a (anticipation) -> 1 + o (act through the
    target to the overshoot peak) -> 1 (settle). C1-smooth between the keys (zero speed at each extreme)."""
    x = tau * REF_FPS
    if x <= 0:
        return 0.0
    A, B, O, S = prof["antic"], prof["act"], prof["over"], prof["settle"]
    a, o = prof["a"], prof["o"]
    if x < A:
        return 0.0 if prof.get("freeze") else -a * smooth(x / A)
    x -= A
    lo = 0.0 if prof.get("freeze") else -a
    if x < B + O:
        return lo + (1 + o - lo) * smooth(x / (B + O))
    x -= B + O
    if x < S:
        return 1 + o - o * smooth(x / S)
    return 1.0


def pulse(tau, dur, prof=BEAT_PROF):
    """A listener beat: rises with the acting curve (small anticipation, overshoot), holds, falls back to 0."""
    if tau <= 0 or tau >= dur:
        return 0.0
    rel = .38 * dur
    w = curve(tau, prof)
    if tau > dur - rel:
        w *= 1.0 - smooth((tau - (dur - rel)) / rel)
    return w


def _key_t(t, fps):
    """Snap a key time onto the frame grid (a wave's gaps are whole frames)."""
    return math.ceil(t * fps - 1e-6) / fps


# ------------------------------------------------------------------ schedules
def _cast_keys(e, d, fps):
    ms = e.get("mood")
    if not isinstance(ms, list):
        return None
    ks = []
    for k in ms:
        if not isinstance(k, dict):
            continue
        t0 = max(0.0, tsec(k.get("t", 0), d))
        ks.append([_key_t(t0, fps), k.get("mood", "idle"), k.get("gesture"), None])
    ks.sort(key=lambda k: k[0])
    if ks:
        ks[0][0] = 0.0          # anim.step: the first key holds from the start of the shot
    return ks


PREROLL_T = -1e3          # B2: the time of the preroll's idle key (long before the shot)


def _preroll(e, ks):
    """B2 hook (cast `_preroll`, engine/hook.py): the opening mood starts before frame 0, blending in from idle, so
    frame 0 is caught in the middle of the move. The opening gesture is the one the author wrote (the first key's
    own, else the cast entry's `gesture:`), written into the first key so no later lookback can lose it; when there
    is one, the arms rise into it from no gesture with the same blend. Without an authored gesture the preroll key
    carries none either: the mood's own body pose (and any held item or shot-type pose) is left alone."""
    if ks is None:
        m = e.get("mood")
        ks = [[0.0, m if isinstance(m, str) and m else "idle", None, None]]
    if len(ks) > 1 and ks[1][0] <= 1e-9:
        return ks
    from . import hook
    ks[0][0] = -hook.preroll_s(ks[0][1])
    g = ks[0][2] or (e.get("gesture") if isinstance(e.get("gesture"), str) and e.get("gesture") else None)
    ks[0][2] = g
    return [[PREROLL_T, "idle", "none" if g and g != "none" else None, None]] + ks


def _who_list(r, cast):
    who = r.get("who", "all")
    ids = [c.get("who") for c in cast]
    if who in (None, "all"):
        sel = list(ids)
    elif isinstance(who, str):
        sel = [who]
    else:
        sel = list(who)
    ex = r.get("except") or []
    ex = [ex] if isinstance(ex, str) else ex
    return [w for w in sel if w in ids and w not in ex]


def schedule(shot, d, fps):
    """-> {cast index: [[t_on, mood, gesture or None, wave (id, rank) or None], ...]} for the cast entries with
    timed moods (mood keyframes, `react:` beats). Simultaneous keys of two or more characters become a wave."""
    cast = [c for c in (shot.get("cast") or []) if isinstance(c, dict)]
    keys = {}
    for i, e in enumerate(cast):
        ks = _cast_keys(e, d, fps)
        if e.get("_preroll"):
            ks = _preroll(e, ks)
        if ks:
            keys[i] = ks
    react = shot.get("react") or []
    if isinstance(react, dict):
        react = [react]
    groups = []           # (t, [cast indices], leader index or None, gap spec)
    for r in react:
        if not isinstance(r, dict) or not r.get("mood"):
            continue
        t0 = _key_t(max(0.0, tsec(r.get("at", .5), d)), fps)
        members = []
        for w in _who_list(r, cast):
            i = next(j for j, c in enumerate(cast) if c.get("who") == w)
            ks = keys.setdefault(i, [[0.0, cast[i].get("mood", "idle") if not isinstance(cast[i].get("mood"), list)
                                      else "idle", None, None]])
            ks.append([t0, r["mood"], r.get("gesture"), None])
            ks.sort(key=lambda k: k[0])
            members.append(i)
        lead = r.get("leader")
        li = next((j for j, c in enumerate(cast) if c.get("who") == lead), None) if lead else None
        groups.append((t0, members, li, r.get("gap")))
    # simultaneous mood keys of two or more characters (not in a react group): a wave led by the speaker
    seen = {(round(t * fps), i) for t, ms, _, _ in groups for i in ms}
    by_t = {}
    for i, ks in keys.items():
        for k in ks[1:]:
            fr = round(k[0] * fps)
            if (fr, i) not in seen:
                by_t.setdefault(fr, []).append(i)
    spk = shot.get("speaker")
    for fr, ms in sorted(by_t.items()):
        if len(set(ms)) >= 2:
            li = next((j for j in ms if cast[j].get("who") == spk), None)
            groups.append((fr / fps, sorted(set(ms)), li, None))
    for gi, (t0, ms, li, gap) in enumerate(sorted(groups, key=lambda g: g[0])):
        if len(ms) < 2:
            continue
        lead = li if li in ms else ms[0]
        order = [lead] + sorted([j for j in ms if j != lead], key=lambda j: (abs(j - lead), j))
        rng = random.Random(f"wave|{shot.get('id')}|{round(t0 * fps)}")
        off = 0
        for rank, j in enumerate(order):
            if rank:
                if isinstance(gap, (int, float)) and not isinstance(gap, bool):
                    g = int(gap)
                elif isinstance(gap, (list, tuple)) and len(gap) == 2:
                    g = rng.randint(int(gap[0]), int(gap[1]))
                else:
                    g = rng.randint(3, 6)
                off += max(1, g)
            for k in keys[j]:
                if abs(k[0] - t0) < .5 / fps and k[3] is None:
                    k[0] = t0 + off / fps
                    k[3] = (gi, rank)
                    break
        for j in order:
            keys[j].sort(key=lambda k: k[0])
    return keys


def beats(shot, who, i, d, mood_at, busy=()):
    """Listener beats of one cast entry: [(t0, kind, dur, sign)]. busy: [(t0, t1)] windows of this character's own
    mood changes (a reaction owns the face and body: no beat overlaps it)."""
    rng = random.Random(f"listen|{shot.get('id')}|{who}|{i}")
    out = []
    t = .3 + rng.uniform(0.0, .45)
    while t < d - .2:
        pool = POOLS.get(mood_at(t), POSITIVE)
        kind = pool[rng.randrange(len(pool))]
        if out and out[-1][1] == kind and len(set(pool)) > 1:
            kind = pool[(pool.index(kind) + 1) % len(pool)]
        dur = BEATS[kind][0]
        hit = next((b1 for b0, b1 in busy if t < b1 and t + dur > b0), None)
        if hit is not None:
            t = hit + .1
            continue
        out.append((t, kind, dur, 1 if rng.random() < .5 else -1))
        t += rng.uniform(*LISTEN_GAP)
    return out


def _cached(R, shot, si, d, fps):
    cache = R.setdefault("_acting", {})
    key = (si, round(d, 5), fps)
    hit = cache.get(key)
    if hit is None:
        hit = {"keys": schedule(shot, d, fps), "beats": {}}
        cache[key] = hit
    return hit


def peak_times(shot, d, R):
    """Shot times of the overshoot peaks of every mood change (the camera frames these extremes as well)."""
    fps = float(R["out"].fps) if R.get("out") is not None else REF_FPS
    out = set()
    for ks in schedule(shot, d, fps).values():
        for k in ks[1:]:
            p = profile(k[1])
            tp = k[0] + (p["antic"] + p["act"] + p["over"]) / REF_FPS
            if tp < d:
                out.add(round(tp, 4))
    return sorted(out)


def extreme_times(shot, d, R):
    """Shot times of the anticipation dips and the overshoot peaks of every mood change (engine/framing.py measures
    the poses there as well as at its fixed sample times)."""
    fps = float(R["out"].fps) if R.get("out") is not None else REF_FPS
    out = set(peak_times(shot, d, R))
    for ks in schedule(shot, d, fps).values():
        for k in ks[1:]:
            p = profile(k[1])
            ta = k[0] + p["antic"] / REF_FPS
            if 0.0 <= ta < d and not p.get("freeze"):
                out.add(round(ta, 4))
    return sorted(out)


# ------------------------------------------------------------------ per-frame layer
def body(mood, tau, t, side=1):
    """Emotion body adds at shot time t, tau s after the mood began: dict(lean, lean_x, hp, tilt, crouch, bob).
    side: the character's own head-tilt side (+1 / -1, seeded: never flips with the facing)."""
    from . import rig
    b = BODY.get(rig.MOOD_ALIAS.get(mood, mood), {})
    ramp = b.get("ramp")
    k = smooth(tau / ramp) if ramp else 1.0
    bob = 0.0
    if b.get("bounce"):
        bob = b["bounce"] * abs(math.sin(t * b.get("rate", 6.0)))
    return dict(lean=b.get("lean", 0.0) * k, lean_x=0.0, hp=b.get("hp", 0.0), tilt=b.get("tilt", 0.0) * side,
                crouch=b.get("crouch", 0.0), bob=bob)


def idle(seed, t, amp=1.0, slow=1.0):
    """The idle layer (never frozen): lean sway, head roll drift and a weight shift, seeded per character."""
    ph = (seed % 997) * .37
    tt = t * slow
    return dict(lean=amp * (.011 * math.sin(1.9 * tt + ph) + .004 * math.sin(4.3 * tt + 2.1 * ph)),
                tilt=amp * (.024 * math.sin(2.6 * tt + 1.7 * ph) + .009 * math.sin(5.7 * tt + ph)),
                weight=amp * .14 * math.sin(.95 * tt + .5 * ph))


def _resolve_mood_keys(st, sched):
    i = st.get("i")
    ks = sched["keys"].get(i)
    return ks


def apply(out, shot, t, d, R):
    """Set the acting fields of every placed cast entry for shot time t (stage2.place_cast, after the facing is
    known): mood / gesture from the (wave-staggered) keys, `act_from` (the pose a change blends from, its weight),
    `emo` (emotion body + idle + listener beats), `face_add`, `listen`, `gt` (the gestures' clock)."""
    fps = float(R["out"].fps) if R.get("out") is not None else REF_FPS
    si = next((j for j, s in enumerate(R["shots"]) if s is shot), None)
    sched = _cached(R, shot, si, d, fps)
    speaker = shot.get("speaker")
    # play it smaller in tight shots: the body's lean moves a close-up face across the frame
    try:
        from . import framing
        size = framing.spec(shot)["size"]
    except Exception:
        size = None
    lean_k = SIZE_LEAN.get(size, 1.0)
    for st in out:
        C = st["C"]
        e = st.get("entry") or {}
        st.pop("act_from", None)
        tr = t                                    # the shot clock (still: the legacy freeze is ignored in v2)
        hold = bool(st.get("still"))
        st["t"] = st.get("t_raw", st["t"])
        ks = _resolve_mood_keys(st, sched)
        tau, prof, onset, wave, prev = 1e9, None, None, None, None
        mood = st["mood"]
        if ks:
            j = max(q for q, k in enumerate(ks) if k[0] <= tr + 1e-9)
            k = ks[j]
            mood = k[1]
            if k[2]:
                st["gesture"], st["gesture_given"] = k[2], True
            elif j > 0:
                g0 = next((kk[2] for kk in reversed(ks[:j]) if kk[2]), None)
                if g0:
                    st["gesture"], st["gesture_given"] = g0, True
            if j > 0:
                onset, wave = k[0], k[3]
                tau = tr - k[0]
                prof = profile(mood)
                prev = ks[j - 1]
        st["mood"] = mood
        human = C["kind"] == "human"
        if human and ks and len(ks) > 1 and st.get("stance_crouch") is None and "crouch" not in e and \
                not e.get("walk"):
            # the feet are set once for the shot from the deepest knee bend of all its moods (a scared cower, a
            # sad slump), so a mood change bends the knees with the feet planted instead of re-spacing them (G14:
            # also for a seated entry: the feet keep the standing stance on the chair, and after a `stand` the
            # mood change must not slide them)
            from . import rig
            g0 = e.get("gesture") if "gesture" in e else None
            cs, g = [], g0
            for k_ in ks:
                g = k_[2] or g
                cs.append(rig._crouch_of(C, {"mood": k_[1], "gesture": g, "emo": body(k_[1], 1e9, 0.0)}))
            st["stance_crouch"] = max(cs)
        slow = BODY.get(mood, {}).get("slow", 1.0)
        # idle: off while walking (the walk moves everything), smaller in a hold, stopped during a shocked freeze
        amp = 0.0 if e.get("walk") else (.9 if hold else 1.0)
        ti = tr
        freeze = prof is not None and prof.get("freeze") and 0 <= tau < prof["antic"] / REF_FPS
        if freeze:
            ti = onset
        idl = idle(C["seed"], ti, amp, slow)
        st["emo_rest"] = dict(body(mood, 1e9, 0.0, 1 if C["seed"] % 2 == 0 else -1), weight=0.0) if human else None
        side = 1 if C["seed"] % 2 == 0 else -1
        zero = dict(lean=0.0, lean_x=0.0, hp=0.0, tilt=0.0, crouch=0.0, bob=0.0)
        emo = body(mood, tau if prof is not None else 1e9, ti, side) if human else dict(zero)
        emo["lean_x"] += idl["lean"] if human else 0.0
        emo["tilt"] += idl["tilt"]
        emo["weight"] = idl["weight"] if human else 0.0
        if C["kind"] == "animal":
            # a dog breathes / pants: the body and head rise and fall (its tail wags in the drawing)
            emo["bob"] += 3.0 * amp * math.sin(3.1 * ti + (C["seed"] % 13))
        st["gt"] = .4 if hold else (onset if freeze else None)
        # listener: a non-talking human in a shot where someone speaks
        listen = bool(speaker) and st["who"] != speaker and not st.get("talking") and human and \
            e.get("listen", True) is not False
        st["listen"] = listen
        face = {}
        beat_kind = None
        if listen:
            bk = (st["who"], st.get("i"))
            bl = sched["beats"].get(bk)
            if bl is None:
                def mood_at(tt, ks=ks, m0=mood):
                    if not ks:
                        return m0
                    return [k for k in ks if k[0] <= tt + 1e-9][-1][1]
                busy = [(k[0] - .15, k[0] + curve_len(profile(k[1])) + .05) for k in (ks or [])[1:]]
                bl = beats(shot, st["who"], st.get("i"), d, mood_at, busy)
                sched["beats"][bk] = bl
            for (b0, kind, dur, sg) in bl:
                p = pulse(tr - b0, dur)
                if p == 0.0:
                    continue
                beat_kind = kind
                _, ch, amt = BEATS[kind]
                if ch in ("hp", "lean"):
                    emo[ch] += amt * p
                elif ch == "tilt":
                    emo["tilt"] += amt * p * sg
                else:
                    face[ch] = face.get(ch, 0.0) + amt * p
        if st.get("talking") and st.get("stress"):
            # S11: the speaker's brows lift on a stressed syllable (engine/lipsync.py)
            face["brow"] = face.get("brow", 0.0) + STRESS_BROW * float(st["stress"])
        emo["lean"] *= lean_k
        # a close-up with a held or raised item beside the face: the head's roll plays smaller too (it swung the
        # face across a frame the face and the item already fill: out of the safe box)
        tilt_k = HELD_CU_TILT if size == "close-up" and human and (e.get("held") or e.get("_held_sides")) \
            and compat.modern(R) else 1.0
        emo["tilt"] *= tilt_k
        st["emo"] = emo
        st["face_add"] = face
        st["beat"] = beat_kind
        if prev is not None and prof is not None and tau < curve_len(prof):
            pm = prev[1]
            pg = prev[2] or next((kk[2] for kk in reversed(ks[:ks.index(prev)]) if kk[2]), None)
            pe = body(pm, 1e9, ti, side) if human else dict(zero)
            bn = body(mood, tau, ti, side) if human else dict(zero)
            sk = {"lean": lean_k, "tilt": tilt_k}
            pe = {k_: (pe[k_] - bn[k_]) * sk.get(k_, 1.0) + emo[k_] for k_ in pe}
            pe["weight"] = emo["weight"]
            st["act_from"] = dict(mood=pm, gesture=pg if pg else (e.get("gesture") if "gesture" in e else None),
                                  given=bool(pg) or ("gesture" in e), emo=pe, w=curve(tau, prof))
            if prev[0] <= PREROLL_T + 1e-6 and not prev[2]:
                # B2 hook preroll with no authored gesture: the arms already hold the opening mood's own pose (a
                # blend from idle's arms swings the far elbow through the body), the face and body are mid-move
                st["act_from"]["keep_gesture"] = True
            elif prev[0] <= PREROLL_T + 1e-6:
                # B2 hook preroll into an authored gesture: the arms rise into it with the move, but their overshoot
                # is an angle, not a share of the swing (a 150-degree rise into point-up overshot by 20 % carries
                # the hand over the crown on frames 2-6 of the reel)
                from . import hook
                st["act_from"]["arm_cap"] = (hook.ARM_OVER_RAD, float(prof["a"]), float(prof["o"]))
        if human and st.get("look_changes"):
            # a turn (a new look target, a cut turn): the emotion's forward lean straightens up before it, waits
            # for the head and body to come round and then settles back in (leaning while the body swings through
            # frontal whips the head across the frame). Continuous in t
            kt = 1.0
            for c in st["look_changes"]:
                if tr < c:
                    kt = min(kt, smooth((c - tr) / TURN_OUT))
                else:
                    kt = min(kt, smooth((tr - c - TURN_HOLD) / TURN_IN))
            emo["lean"] *= kt
            if st.get("act_from"):
                st["act_from"]["emo"]["lean"] *= kt
        st["act_info"] = dict(onset=onset, tau=None if prof is None else round(tau, 4), wave=wave,
                              mood_from=prev[1] if prev is not None else None,
                              moving=bool(st.get("act_from")))
        st["_acting_key"] = (repr(sorted(emo.items())), repr(sorted(face.items())), listen, st["gt"],
                             repr(st.get("act_from")))


# ------------------------------------------------------------------ telemetry
OPEN_SHAPES = {"grin", "shock", "small", "round", "shout", "wide", "teeth", "small-side", "tongue", "forced"}


def record(st):
    """-> the frame's acting record of a placed character (telemetry `act`): blink, mouth shape, whether it is
    open, listener flag, face parameters, the drawn head pitch / lean / roll, the change in progress (onset, tau,
    weight, wave rank) and q: rig-unit points relative to the feet (head, neck, shoulders, elbows, hands, pelvis,
    knees, pupils) for the 'visible change' and overshoot measurements (x px per unit: rig.k)."""
    from . import rig, stage2
    pose, J = stage2.posed(st)
    e = pose["expr"]
    shape = rig.mouth_shape(e, pose.get("talk", 0.0), pose.get("vis"))
    rx, gy = float(pose.get("x", 0.0)), float(pose.get("ground", 0.0))
    rec = {"blink": round(float(pose.get("blink") or 0.0), 3), "mouth_shape": shape,
           "mouth_open": shape in OPEN_SHAPES, "listen": bool(pose.get("listen")),
           "vis": pose.get("vis"), "stress": round(float(st.get("stress") or 0.0), 3),
           "face": [round(float(e.get(k, 0.0)), 3) for k in ("open", "brow", "tilt", "smile", "asym", "pupil")],
           "hp": round(float(pose.get("hp") or 0.0), 4), "lean": round(float(pose.get("lean") or 0.0), 4),
           "tilt": round(float(pose.get("tilt") or 0.0), 4), "beat": st.get("beat")}
    ai = st.get("act_info") or {}
    if ai.get("onset") is not None:
        rec["onset"] = round(float(ai["onset"]), 4)
        rec["tau"] = ai["tau"]
        rec["from"] = ai.get("mood_from")
        if ai.get("wave") is not None:
            rec["wave"] = list(ai["wave"])
        if st.get("act_from"):
            rec["w"] = round(float(st["act_from"]["w"]), 4)
    q = []
    if J is not None:
        def P(p):
            q.append([round(p[0] - rx, 2), round(p[1] - gy, 2)])
        P(J["head"]); P(J["neck_top"])
        for s_ in "RL":
            P(J["sh"][s_]); P(J["elbow"][s_]); P(J["hand"][s_])
        P(J["P"])
        for s_ in "RL":
            P(J["knee"][s_])
        try:
            for ep in rig.eye_points(C=st["C"], J=J, pose=pose):
                P(ep["p"])
        except Exception:
            pass
    else:
        a = stage2.anchors_for(st)
        f = a["face"]
        k = st["k"]
        x0, g0 = st["root"]
        q.append([round(((f[0] + f[2]) / 2 - x0) / k, 2), round(((f[1] + f[3]) / 2 - g0) / k, 2)])
        q.append([round((f[2] - f[0]) / k, 2), round((f[3] - f[1]) / k, 2)])
    rec["q"] = q
    return rec
