"""S6: walk cycle (format-2 episodes; docs/SKILL_GAP_ANALYSIS.md 8.7, skill: "Walking together").

A cast entry walks with `walk:`

    walk: {from: off-left, to: 300, start: "0.2s", end: "2.4s"}   # walk to a mark, then a settle step
    walk: {from: -150}                                            # to the cast's own place (its mark), at a pace
    walk: {dir: right, pace: 1.0}                                 # walk through the whole shot (walk-and-talk)

`from` / `to` are design x on the character's row (numbers), `off-left` / `off-right` (just outside the frame), or
missing (`to` defaults to the cast entry's place, `from` to `to`). `start` / `end` are time specs; without `end` the
walk takes as long as its steps at `pace` (1.0 = a normal walk, 0.7 a stroll, 1.4 a hurry). Optional: `facing`
(0..1, how far the body turns into the walk, default 0.8), `phase` (0..1 of a step: shifts the footfalls), `lead`
(R or L: the first foot), `steps` (a fixed number of steps).

No foot sliding, by construction: every footfall lands on a fixed design point and stays there until that foot
lifts again; the body (root) only moves between planted feet:

* a step = one footfall; the swing foot leaves its plant after a double-support share of the step, travels with
  zero speed at both ends (smoothstep) and an arc lift, and lands on the next plant;
* the plants of a walk to a mark: a half step from standing, whole steps, the arriving foot exactly on the mark
  (the step length is solved so an integer number of steps lands there), then a shorter settle step that brings
  the other foot alongside. The body follows the midpoints between the planted feet through a monotone cubic, so
  it eases in over the first step and out over the last; it arrives with a little speed left, which runs out as a
  pelvis overshoot over the planted feet and settles back (`sway`, a damped half wave);
* body bob: the hips are lowest just after each footfall (contact, down) and highest after the passing position,
  about 2 % of the standing height peak to peak (the leg IK adds the double-support drop);
* arms swing opposite to the legs; the torso leans into the walk;
* several walkers in one shot are put out of step (a share `GAP` of a step apart) unless a `phase` is given.

The walk's displacement is applied like an enter/exit offset (`eoff`): layout and camera framing see the character
at its mark (the end of a walk to a mark, or the middle of the shot for a walk through), and a `track` camera
(engine/framing.py) follows that offset, so the walker stays put on screen while the set scrolls past (parallax).
Every footfall is an event (`events()`): the telemetry records them per frame (S16 puts sounds on them).
"""
import math

from .anim import tsec
from . import rig

STEP_T = .5            # seconds per step at pace 1 (15 frames at 30 fps: a brisk cartoon walk)
STRIDE = .56           # step length as a share of the leg length at pace 1
STRIDE_RANGE = (.18, .8)
STEP_T_RANGE = (.3, .85)
FACING = .8            # body facing while walking (3/4 view: the face reads and the legs show the step)
LIFT = .11             # swing foot lift, share of the leg
DOUBLE = .2            # double support: share of a step both feet are down (the swing foot leaves after it)
BOB = .02              # body bob, share of the standing height, peak to peak (skill gate 1-3 %)
LEAN = .06             # radians into the walk
SETTLE = .85           # the settle step's length in step times
PRE_ROLL = 2           # a walk in from off the frame: steps walked out of sight before `start` (enters at speed)
SETTLE_T = .4          # pelvis overshoot over the planted feet after arriving (seconds)
END_SPEED = .32        # share of the walking speed the body still has when the settle foot lands
SHUFFLE_T = .2         # turning on the spot after arriving: each foot lifts in place for this long (seconds)
SHUFFLE_LIFT = .3      # its lift, as a share of a walking step's lift
TURN_T = .25           # turning into / out of the walk (seconds); the head leads by HEAD_LEAD
HEAD_LEAD = .15         # S7: >= 4 frames at 30 fps (the eyeline gate needs the head to lead by >= 2)
GAP = .3               # walkers walking together: footfalls this share of a step apart (skill: out of step)
STAND_F = 0.0          # the stance (feet apart) before and after a walk: the frontal one (reads for any facing)
ARRIVE_BEFORE_END = .45   # a walk to a mark without `end` speeds up to arrive this long before the shot ends
OFF_HALF = .2           # half a walking figure's width, as a share of its height (arms swinging)
OFF_MARGIN = 30.0      # off-left / off-right: this far (design units) past the frame edge, plus half the body


def spec_of(entry):
    """The cast entry's walk spec as a dict, or None."""
    w = (entry or {}).get("walk") if isinstance(entry, dict) else None
    if w is None or w is False:
        return None
    if w is True:
        return {}
    if isinstance(w, str):
        return {"dir": w}
    return dict(w) if isinstance(w, dict) else None


def _hermite(ts, xs, m0=0.0, m1=0.0):
    """Monotone cubic (Fritsch-Carlson) through (ts, xs) with end slopes m0, m1 -> list of slopes."""
    n = len(ts)
    if n < 2:
        return [0.0] * n
    d = [(xs[i + 1] - xs[i]) / max(1e-9, ts[i + 1] - ts[i]) for i in range(n - 1)]
    m = [0.0] * n
    m[0], m[-1] = m0, m1
    for i in range(1, n - 1):
        m[i] = 0.0 if d[i - 1] * d[i] <= 0 else (d[i - 1] + d[i]) / 2
    for i in range(n - 1):
        if abs(d[i]) < 1e-12:
            m[i] = m[i + 1] = 0.0
            continue
        a, b = m[i] / d[i], m[i + 1] / d[i]
        s = a * a + b * b
        if s > 9:
            tau = 3 / math.sqrt(s)
            m[i], m[i + 1] = tau * a * d[i], tau * b * d[i]
    return m


def _herm_eval(ts, xs, ms, t):
    """(value, slope) of the cubic at t (held flat outside)."""
    if t <= ts[0]:
        return xs[0], 0.0
    if t >= ts[-1]:
        return xs[-1], 0.0
    lo, hi = 0, len(ts) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if ts[mid] <= t:
            lo = mid
        else:
            hi = mid
    h = ts[hi] - ts[lo]
    u = (t - ts[lo]) / h
    h00, h10, h01, h11 = 2 * u ** 3 - 3 * u ** 2 + 1, u ** 3 - 2 * u ** 2 + u, -2 * u ** 3 + 3 * u ** 2, u ** 3 - u ** 2
    v = h00 * xs[lo] + h10 * h * ms[lo] + h01 * xs[hi] + h11 * h * ms[hi]
    du = ((6 * u * u - 6 * u) * xs[lo] + (3 * u * u - 4 * u + 1) * h * ms[lo] + (-6 * u * u + 6 * u) * xs[hi]
          + (3 * u * u - 2 * u) * h * ms[hi]) / h
    return v, du


def _smooth(u):
    u = max(0.0, min(1.0, u))
    return u * u * (3 - 2 * u)


def _resolve_x(v, mark, off, default):
    if v is None:
        return default
    if isinstance(v, str):
        s = v.strip().lower()
        if s in ("off-left", "off-right"):
            return off[0] if s == "off-left" else off[1]
        if s in ("mark", "here"):
            return mark
        try:
            return float(s)
        except ValueError:
            return default
    return float(v)


def stance_x(C, f, k):
    """Design x offsets of the two ankles of the standing stance at facing f: {R: dx, L: dx}."""
    st = rig.stance_feet(C, f)
    return {s_: st[s_][0] * k for s_ in "RL"}


def plan(C, k, mark, spec, d, off=None, gap=0.0, glide=False):
    """Plan one walk. C: rig character, k: design px per rig unit, mark: the cast entry's x (design), spec: walk
    spec, d: shot length (s), off: (x left, x right) design x just off the frame on this character's layer,
    gap: phase offset in steps (walkers out of step). -> plan dict, or None (no movement)."""
    spec = spec or {}
    pace = max(.3, min(2.5, float(spec.get("pace", 1.0) or 1.0)))
    leg = C.get("leg") or 300.0
    T = STEP_T / math.sqrt(pace)
    Ln = STRIDE * leg * k * math.sqrt(pace)                # design units per step at this pace
    off = off or (mark - 640.0, mark + 640.0)
    fac = max(.2, min(1.0, float(spec.get("facing", FACING))))
    lead_spec = spec.get("lead")
    t0 = tsec(spec.get("start", 0), d) or 0.0
    through = "to" not in spec and "from" not in spec and "end" not in spec
    P = {"k": k, "leg": leg, "glide": bool(glide), "pace": pace, "mark": mark}
    if through:
        dr = spec.get("dir", "right")
        sgn = -1.0 if str(dr).lower() in ("left", "-1", "l") else 1.0
        L = Ln
        if spec.get("_v"):
            # walking together: one speed and one cadence for the group (the leader's); a much shorter walker
            # takes two quick steps per step of the leader instead of over-long strides
            T = float(spec["_T"])
            L = abs(float(spec["_v"])) * T
            while L > STRIDE_RANGE[1] * leg * k and T > .2:
                T, L = T / 2, L / 2
        v = sgn * L / T
        tref = tsec(spec.get("at", .5), d) if spec.get("at") is not None else d / 2
        ph = (float(spec.get("phase", 0.0)) + gap) % 1.0
        lead = lead_spec if lead_spec in ("R", "L") else ("R" if sgn > 0 else "L")
        fw = sgn * fac
        P.update(mode="through", dir=sgn, T=T, L=L, v=v, tref=tref, phase=ph, lead=lead, f_walk=fw,
                 off_walk=stance_x(C, fw, k), x_ref=mark,
                 h_ds=ds_height(C, L / k, fw) if C.get("kind") == "human" else 0.0)
        return P
    x1 = _resolve_x(spec.get("to"), mark, off, mark)
    x0 = _resolve_x(spec.get("from"), mark, off, x1)
    D = abs(x1 - x0)
    if D < 1.0:
        return None
    sgn = 1.0 if x1 > x0 else -1.0
    t0 += (gap % 1.0) * T
    te_spec = spec.get("end")
    if te_spec is None:
        n_ = max(1, int(spec["steps"])) if spec.get("steps") else max(1, int(round(D / Ln + .5)))
        if t0 + (n_ + SETTLE) * T > d - ARRIVE_BEFORE_END and d - ARRIVE_BEFORE_END - t0 >= .3:
            te_spec = f"{d - ARRIVE_BEFORE_END:.4f}s"     # arrive (and settle) inside the shot: walk faster
    if spec.get("steps"):
        N = max(1, int(spec["steps"]))
    else:
        N = max(1, int(round(D / Ln + .5)))
    if te_spec is not None:
        te = max(t0 + .3, tsec(te_spec, d))
        dur = te - t0
        if not spec.get("steps"):
            # keep the stride near natural and change the cadence; only when the cadence leaves its range change
            # the number of steps (a long walk in a short time: longer strides, a short one: shorter strides)
            lo, hi = STRIDE_RANGE[0] * leg * k, STRIDE_RANGE[1] * leg * k
            while N > 1 and dur / (N + SETTLE) < STEP_T_RANGE[0] and D / (N - 1.5) <= hi:
                N -= 1
            while dur / (N + SETTLE) > STEP_T_RANGE[1] and D / (N + .5) >= lo:
                N += 1
        T = dur / (N + SETTLE)
    L = D / (N - .5)
    if str(spec.get("from", "")).strip().lower() in ("off-left", "off-right") and not spec.get("steps"):
        # a walk in from off the frame enters already walking: PRE_ROLL more steps of the same length and cadence
        # before `start`, out of sight (the ease-in from standing happens there); the body runs a step behind
        # the feet's plan (it follows the midpoints of the planted feet), so the plan starts one more step early:
        # the walker is at full speed at the frame edge at `start`, and arrives a step sooner
        N += PRE_ROLL
        x0 -= sgn * PRE_ROLL * L
        t0 -= (PRE_ROLL + 1) * T
        D = abs(x1 - x0)
    lead = lead_spec if lead_spec in ("R", "L") else ("R" if sgn > 0 else "L")
    other = "L" if lead == "R" else "R"
    fw = sgn * fac
    fs = sgn * STAND_F
    o_start, o_walk, o_end = stance_x(C, fs, k), stance_x(C, fw, k), stance_x(C, fs, k)
    sides = [lead if j % 2 == 1 else other for j in range(1, N + 2)]
    cen = [x0] + [x0 + sgn * (L / 2 + (j - 1) * L) for j in range(1, N + 1)] + [x1]
    cen[N] = x1
    land = []
    for j in range(1, N + 2):
        s_ = sides[j - 1]
        o = o_end[s_] if j >= N else o_walk[s_]
        land.append(cen[j] + o)
    taus = [t0 + j * T for j in range(1, N + 1)] + [t0 + (N + SETTLE) * T]
    falls = []
    for j in range(1, N + 2):
        s_ = sides[j - 1]
        tp = taus[j - 2] if j >= 2 else t0
        if j == 1:
            lo_t = t0 + .06 * T
        else:
            lo_t = tp + DOUBLE * (taus[j - 1] - tp)
        prev = (x0 + o_start[lead]) if j == 1 else ((x0 + o_start[other]) if j == 2 else land[j - 3])
        falls.append({"j": j, "t": taus[j - 1], "side": s_, "x": land[j - 1], "lift_t": lo_t, "from": prev,
                      "settle": j == N + 1})
    # body knots: the middle between the two planted feet at each footfall (the stance offsets removed)
    kt = [t0] + taus
    kx = [x0] + [(cen[j] + cen[j - 1]) / 2 for j in range(1, N + 2)]
    kx[-1] = x1
    vend = sgn * END_SPEED * L / T
    ms = _hermite(kt, kx, 0.0, vend)
    P.update(h_ds=ds_height(C, L / k, fw) if C.get("kind") == "human" else 0.0)
    P.update(mode="to", dir=sgn, T=T, L=L, v=sgn * L / T, x0=x0, x1=x1, t0=t0, te=taus[-1], N=N, lead=lead,
             other=other, falls=falls, kt=kt, kx=kx, ms=ms, vend=vend, f_walk=fw, init={lead: x0 + o_start[lead],
                                                                                         other: x0 + o_start[other]})
    return P


def ds_height(C, L_units, f):
    """Hip height above the ankles (rig units) at double support with the feet L_units apart at facing f: the
    highest the hips can ride with both legs reaching their planted feet."""
    ct = math.cos(max(-1.0, min(1.0, f)) * 1.3)
    hoff = C["hipw"] * ct * .72
    st = rig.stance_feet(C, f)
    reach = (C["thigh"] + C["shin"]) * .999
    worst = reach
    # the worst moment is the trailing foot's lift-off: the body has moved on for the double-support share of the
    # step, so that foot is (0.5 + DOUBLE) steps behind the hips, the landed one 0.5 - DOUBLE ahead
    for sgn in (1.0, -1.0):                     # the right foot ahead, then the left foot ahead
        for s_, hx in (("R", -hoff), ("L", hoff)):
            ahead = (sgn if s_ == "R" else -sgn) > 0
            fx = st[s_][0] + (1 if ahead else -1) * L_units * ((.5 - DOUBLE) if ahead else (.5 + DOUBLE))
            dx = fx - hx
            worst = min(worst, math.sqrt(max(0.0, reach * reach - dx * dx)))
    return worst


def natural(C, k, spec):
    """(speed design/s, step time s) of a character's own walk at the spec's pace."""
    pace = max(.3, min(2.5, float((spec or {}).get("pace", 1.0) or 1.0)))
    T = STEP_T / math.sqrt(pace)
    return STRIDE * (C.get("leg") or 300.0) * k * math.sqrt(pace) / T, T


def _through_falls(P, t_lo, t_hi):
    """Footfalls of a walk-through with times in [t_lo, t_hi]."""
    T, tref, ph = P["T"], P["tref"], P["phase"]
    n0 = math.floor((t_lo - tref) / T - ph) - 2
    n1 = math.ceil((t_hi - tref) / T - ph) + 2
    out = []
    for n in range(n0, n1 + 1):
        tau = tref + (n + ph) * T
        side = P["lead"] if n % 2 == 0 else ("L" if P["lead"] == "R" else "R")
        x = P["x_ref"] + P["v"] * (tau - tref) + P["dir"] * P["L"] / 2 + P["off_walk"][side]
        out.append({"j": n, "t": tau, "side": side, "x": x, "lift_t": tau - (1 - DOUBLE) * T, "settle": False})
    return out


def events(P, d):
    """Footfall events of a plan inside the shot: [{t, side, x (design), settle}]."""
    if P is None or P.get("glide"):
        return []
    if P["mode"] == "to":
        fl = P["falls"]
    else:
        fl = _through_falls(P, 0.0, d)
    return [{"t": f["t"], "side": f["side"], "x": f["x"], "settle": f["settle"]} for f in fl if 0.0 <= f["t"] <= d]


def _foot(P, fl_prev_x, fl, t, lift_h):
    """(x, lift) of a foot whose next footfall is fl and whose current plant is fl_prev_x."""
    if t <= fl["lift_t"]:
        return fl_prev_x, 0.0, True
    if t >= fl["t"]:
        return fl["x"], 0.0, True
    w = (t - fl["lift_t"]) / max(1e-6, fl["t"] - fl["lift_t"])
    x = fl_prev_x + (fl["x"] - fl_prev_x) * _smooth(w)
    # the sole leaves and meets the floor exactly when the foot's x starts and stops moving (w = 0 and 1): the lift
    # falls off linearly-ish (sin^1.2) while the x ease falls off quadratically, so whenever the sole is within a
    # contact tolerance of the floor the foot has (almost) no horizontal speed left: no touchdown skid (G4 check:
    # a lift that reached 0 at w = 0.95 left the shoe sliding 3 px over the floor for a frame before it planted)
    h = lift_h * (.6 if fl.get("settle") else 1.0) * math.sin(math.pi * w) ** 1.2
    return x, h, False


def state(P, t, C=None):
    """Walk state at shot time t -> dict:
        x        body (root) design x
        feet     {R: (x design, lift design)}  ankle x and lift above the ground
        planted  {R: bool}
        hip      (top, amp, dip) the hip height for make_pose(walk_hip=...): sway (rig units: pelvis ahead of the
                 root), lean (radians)
        swing    arm swing -1..1 (+ = right arm forward)
        fw       weight of the walk facing (0..1) for the body, fh for the head (leads the body)
        moving   the body is moving (between start and the settle)
        speed    body speed (design units per second, signed)
        phase    0..1 within the current step"""
    k, leg = P["k"], P["leg"]
    sh = (C or {}).get("stand_height", 700.0)
    lift_h = LIFT * leg * k
    A = BOB * sh
    top = P.get("h_ds", 0.0) + A          # the hips at their lowest (top - A) just reach the double-support feet
    out = {"glide": P["glide"]}
    if P["mode"] == "through":
        T = P["T"]
        x = P["x_ref"] + P["v"] * (t - P["tref"])
        fl = _through_falls(P, t - 2 * T, t + 2 * T)
        nxt = [f for f in fl if f["t"] >= t]
        nxt.sort(key=lambda f: f["t"])
        n1 = nxt[0]                                  # the next footfall (its foot may be swinging)
        prv = [f for f in fl if f["t"] < t]
        prv.sort(key=lambda f: f["t"])
        p1 = prv[-1]                                 # the last footfall (that foot is planted)
        p2 = [f for f in prv if f["side"] == n1["side"]][-1]   # where the swinging foot was planted
        fx, fh, pl = _foot(P, p2["x"], n1, t, lift_h)
        feet = {n1["side"]: (fx, fh), p1["side"]: (p1["x"], 0.0)}
        planted = {n1["side"]: pl, p1["side"]: True}
        u = (t - p1["t"]) / T
        dip = .5 + .5 * math.cos(2 * math.pi * (u - .15))
        sw = math.cos(math.pi * u) * (1 if p1["side"] == "L" else -1)
        out.update(x=x, feet=feet, planted=planted, hip=(top, A, dip), sway=0.0, lean=P["dir"] * LEAN, swing=sw,
                   feet_f={"R": P["f_walk"], "L": P["f_walk"]}, fw=1.0, fh=1.0, moving=True, speed=P["v"], phase=u % 1.0, walking=True)
        return out
    t0, te = P["t0"], P["te"]
    if t < te:
        x, vx = _herm_eval(P["kt"], P["kx"], P["ms"], t)
    else:
        x, vx = P["x1"], 0.0
    # pelvis overshoot after arriving: continues the body's last speed, then settles back (damped half wave)
    sway_d = 0.0
    if t >= te:
        tau = t - te
        if tau < SETTLE_T * 2.5:
            ws = math.pi / SETTLE_T
            sway_d = P["vend"] / ws * math.sin(ws * tau) * math.exp(-tau / (SETTLE_T * .6))
    feet, planted = {}, {}
    cur = dict(P["init"])
    fall = None
    for f in P["falls"]:
        if t >= f["t"]:
            cur[f["side"]] = f["x"]
            continue
        if fall is None:
            fall = f
    if fall is not None:
        prev_x = cur[fall["side"]]
        fx, fh, pl = _foot(P, prev_x, fall, t, lift_h)
        feet[fall["side"]] = (fx, fh)
        planted[fall["side"]] = pl
    for s_ in "RL":
        if s_ not in feet:
            feet[s_] = (cur[s_], 0.0)
            planted[s_] = True
    # each shoe points the way the body faced when that foot last lifted (a planted shoe never turns on the ground):
    # the rest facing until its first step, the walk facing after it; after arriving, when the rest facing differs,
    # the walker turns on the spot: each foot lifts in place in turn (the trailing one first) and comes down facing
    # the new way
    f_rest, f_walk = float(P.get("f_rest", 0.0)), P["f_walk"]
    ffac = {}
    for s_ in "RL":
        first = next((f for f in P["falls"] if f["side"] == s_), None)
        ffac[s_] = f_walk if first is not None and t >= (first["lift_t"] + first["t"]) / 2 else f_rest
    if t >= te and abs(f_rest - f_walk) > .15:
        last = P["falls"][-1]["side"]
        for n_, s_ in enumerate((("L" if last == "R" else "R"), last)):
            a = te + .03 + n_ * SHUFFLE_T
            if t >= a + SHUFFLE_T / 2:
                ffac[s_] = f_rest
            if a <= t < a + SHUFFLE_T:
                w = (t - a) / SHUFFLE_T
                feet[s_] = (feet[s_][0], lift_h * SHUFFLE_LIFT * math.sin(math.pi * w))
                planted[s_] = False
    # bob, arm swing and lean scale with the step's share of the walking speed
    vn = abs(P["v"]) or 1.0
    spd = min(1.0, abs(vx) / vn)
    if t0 <= t < te:
        fls = P["falls"]
        tp = t0
        cur_f = None
        for f in fls:
            if f["t"] > t:
                cur_f = f
                break
            tp = f["t"]
        span = (cur_f["t"] - tp) if cur_f else P["T"]
        u = (t - tp) / max(1e-6, span)
        dip = (.5 + .5 * math.cos(2 * math.pi * (u - .15))) * (.55 + .45 * spd)
        last = [f for f in fls if f["t"] <= t]
        side_last = last[-1]["side"] if last else P["other"]
        amp = min(1.0, .35 + .65 * spd)
        sw = math.cos(math.pi * u) * (1 if side_last == "L" else -1) * amp
        phase = u
    else:
        dip, sw, phase = 0.0, 0.0, 0.0
        if t >= te:
            tau = t - te
            dip = .8 * math.sin(math.pi * min(1.0, tau / SETTLE_T)) if tau < SETTLE_T else 0.0
            # the arms swing back to rest after the stop
            sw = -.35 * math.exp(-tau / .18) * math.cos(math.pi * min(1.0, tau / .3)) * \
                (1 if P["falls"][-1]["side"] == "L" else -1) if tau < .6 else 0.0
    # walk facing: turn into the walk over TURN_T before the start (if there is time), out of it after arriving;
    # the head leads by HEAD_LEAD
    def into(tt):
        if t0 <= 1e-6:
            return 1.0
        return _smooth((tt - (t0 - TURN_T)) / TURN_T)

    def outof(tt):
        return 1.0 - _smooth((tt - te) / TURN_T)
    fw = min(into(t), outof(t))
    fh = min(into(t + HEAD_LEAD), outof(t + HEAD_LEAD))
    walking = t0 <= t < te
    # standing before and after the walk: the hips rise back to the standing height (the walk's top only binds
    # while walking)
    if t < te:
        ramp = _smooth((t - t0) / (P["T"] * .5))
    else:
        ramp = 1.0 - _smooth((t - te) / SETTLE_T)
    top_t = top + (1.0 - ramp) * .2 * leg
    out.update(x=x, feet=feet, planted=planted, hip=(top_t, A, dip), sway=sway_d / k, lean=P["dir"] * LEAN * spd,
               swing=sw, fw=fw, fh=fh, feet_f=ffac, moving=walking or abs(sway_d) > .05, speed=vx, phase=phase % 1.0,
               walking=walking)
    return out


HEAD_RATE = 3.6        # the head never turns faster than this (rig ht units per second; 0.12 per frame at 30 fps)


def head_weight(P, t, delta=0.0):
    """0..1 weight of the walk's head turn at shot time t (state()'s fh): the head turns into the walk before the
    start and out of it after arriving, leading the body by HEAD_LEAD. The turn takes TURN_T, or longer for a big
    turn of `delta` (ht units, rest to walk), so its peak speed (smoothstep: 1.5 x the mean) stays <= HEAD_RATE:
    a walker turning from facing the camera's left to a 3/4 right walk does not snap its head round in 8 frames."""
    if P["mode"] == "through":
        return 1.0
    dur = max(TURN_T, 1.5 * abs(float(delta)) / HEAD_RATE)
    t0, te = P["t0"], P["te"]
    tt = t + HEAD_LEAD
    into = 1.0 if t0 <= 1e-6 else _smooth((tt - (t0 - dur)) / dur)
    return min(into, 1.0 - _smooth((tt - te) / dur))


def offset(P, t):
    """Design x displacement of the walker from its mark at time t (the eoff a camera track follows)."""
    if P is None:
        return 0.0
    if P["mode"] == "through":
        return P["v"] * (t - P["tref"])
    if t < P["te"]:
        return _herm_eval(P["kt"], P["kx"], P["ms"], t)[0] - P["x1"]
    return 0.0


def pose_kw(P, S, root_x, k, C):
    """make_pose keyword arguments of a walk state S for a character whose root is at design x root_x."""
    kw = {"swing": S["swing"], "lean": S["lean"], "x": S["sway"]}
    if C.get("kind") == "human":
        kw["walk_hip"] = S["hip"]
    if not P.get("glide") and C.get("kind") == "human":
        ah = C["ankle_h"]
        kw["feet"] = {s_: ((fx - root_x) / k, -ah - fh / k) for s_, (fx, fh) in S["feet"].items()}
        kw["feet_f"] = dict(S.get("feet_f") or {})
    return kw
