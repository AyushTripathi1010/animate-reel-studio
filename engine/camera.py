"""S13 camera moves for format-2 shots, with the video-direction skill's timings (skill §5).

    camera: push-in | {move: punch-in, amount: .2, at: "1.2s", frames: 4, shake: {at: "1.4s", dur: .3, amount: 8}}

| move           | curve                                                                       | skill timing          |
|----------------|-----------------------------------------------------------------------------|-----------------------|
| push-in        | zoom 1 -> 1 + amount, linear over the whole shot (default 10 %)             | slow push 5-12 %      |
| slow-push      | the same, default 8 %                                                       | slow push 5-12 %      |
| slow-zoom      | the same, default 6 % (format 1 keeps 4 %)                                  |                       |
| pull-out       | zoom 1 + amount -> 1 over the whole shot                                    |                       |
| punch-in       | holds 1, at `at` jumps to 1 + amount in `frames` frames (ease out), holds   | 100-125 %, 3-5 frames |
| snap-zoom-out  | starts at 1 + amount on the subject's face, at `at` snaps to 1 in `frames`  | 4-6 frames            |
| pan-left/right | holds, at `at` eases across +-amount (design units) in `dur` seconds, holds | 0.3-0.8 s             |
| pan            | the same with `dir: left|right`                                             | 0.3-0.8 s             |
| shake          | an impact shake of `dur` seconds from `at` (decays)                         | 0.2-0.4 s             |
| track          | follows a walker (engine/framing.py, S6)                                    |                       |
| whip-pan       | no move inside the shot: the shot opens with a whip-pan transition          | 4-6 frames + smear    |
| zoom-punch     | legacy: starts zoomed and relaxes over 0.25 s                               |                       |

`at` takes seconds ("1.2s", 1.2) or a share of the shot ("40%"); negative seconds count from the shot's end.
One main move per shot: a camera has exactly one `move`. The only extra is `shake:` (an impact accent, not a main
move). The legacy global zoom punch is off by default in format 2 (`zoom_punch: true` turns it on, and the
direction check then counts it as a second move when the shot also has one).

`state(spec, t, d, fps)` -> (zoom, pan dx, pan dy, shake dx, shake dy) is the single definition of every curve: the
framing solver (engine/framing.py Cam.dyn), the staged path (engine/shots.py) and the gate (engine/camera_gate.py)
all read it.

S3 craft camera (IMPROVEMENTS.md S3), only for format-2 episodes with `craft_version: 2` (`craft(R, si)` is empty
otherwise, and `with_craft` then returns the spec untouched, so every older reel keeps today's curves):
- slow moves settle: push-in / slow-push / slow-zoom / pull-out run on a sine ease-out instead of a linear creep:
  already moving on the cut (frame 1 of a hook moves), slowing down to land on the frame;
- idle drift: a "static" camera breathes by the genre preset's `craft.drift_px` (1080-wide pixels) on two slow
  sines per axis (0.11-0.29 Hz); a shot too short for the sines to travel drift_px sideways gets one eased sweep
  of drift_px across the shot instead. It rides on the accent offset (sx, sy), so the camera gate never counts it
  as a main move. It is off on a `beat: scare` shot and on the shot before one (a true lock-off before the scare);
- aimed pushes: `aim` asks the framing solver (engine/framing.py) to zoom about the focus face, with the subject's
  eye line ending the move at 30-40 % of the frame from the top (EYE_BAND; the solver widens the rest frame or
  shortens the move when the safe box leaves no room). Not on a wide, full, POV, ECU or insert (framing.AIM_SKIP):
  their pushes keep the framing's centre and rest frame.
"""
import math
import random
import zlib

from .anim import tsec

# format-2 only camera names (format 1 rejects them)
V2_CAMERAS = ["slow-push", "punch-in", "snap-zoom-out", "pan", "whip-pan"]
ZOOM_MOVES = ("push-in", "slow-push", "slow-zoom", "pull-out", "punch-in", "snap-zoom-out", "zoom-punch")
SLOW_ZOOMS = ("push-in", "slow-push", "slow-zoom", "pull-out")
PAN_MOVES = ("pan", "pan-left", "pan-right")
MAIN_MOVES = ZOOM_MOVES + PAN_MOVES + ("track",)

DEFAULTS = {
    "push-in": {"amount": .1},
    "slow-push": {"amount": .08},
    "slow-zoom": {"amount": .06},
    "pull-out": {"amount": .1},
    "punch-in": {"amount": .2, "frames": 4, "at": .3},
    "snap-zoom-out": {"amount": .4, "frames": 5, "at": .3},
    "pan": {"amount": 50.0, "dur": .6, "dir": "left"},
    "pan-left": {"amount": 50.0, "dur": .6},
    "pan-right": {"amount": 50.0, "dur": .6},
    "shake": {"amount": 10.0, "dur": .3, "at": 0.0},
    "zoom-punch": {"amount": .2},
}
# the skill's ranges (schema warnings, gate)
RANGES = {
    "punch-in": {"amount": (0.0, .25), "frames": (3, 5)},
    "snap-zoom-out": {"frames": (4, 6), "amount": (.1, 1.5)},
    "slow-push": {"amount": (.05, .12)},
    "push-in": {"amount": (.05, .12)},
    "pan": {"dur": (.3, .8)},
    "pan-left": {"dur": (.3, .8)},
    "pan-right": {"dur": (.3, .8)},
    "shake": {"dur": (.2, .4)},
}
KEYS = {"move", "amount", "at", "frames", "dur", "dir", "who", "follow_voice", "lens", "shake"}
SHAKE_HZ = 13.0
# S3 craft camera
AIM_MOVES = ("push-in", "slow-push", "slow-zoom", "pull-out", "punch-in")
EYE_BAND = (.30, .40)            # eye line, share of the frame height from the top, through an aimed push
DRIFT_X = ((.7, .13), (.3, .29))  # (share of the amplitude, Hz) per sine
DRIFT_Y = ((.4, .11), (.2, .23))  # vertical drift is 60 % of the horizontal
DRIFT_SAMPLES = 64               # the sines' sideways travel inside a shot is checked on this many samples
SCARE_BEATS = ("scare",)
STEP_S = .45                     # s: B1 push per line: one eased step of the push on each revealed line ...
STEP_CREEP = .2                  # ... over a creep of this share of the push across the whole shot ...
STEP_AMOUNT = .12                # ... and a push of at least this much (the skill's slow push range tops at 12 %)
STEP_AMOUNT_CHEST = .08          # ... a page held at the chest (the face just above it): the default slow push, so
#                                  the wider start of the push keeps the reader's face out of the page insert


def parse(cam):
    """camera value (name or dict) -> spec dict with every default filled: move, amount, at, frames, dur, dir,
    follow, shake (None or {amount, at, dur})."""
    if isinstance(cam, dict):
        mv = cam.get("move", "static") or "static"
        raw = cam
    else:
        mv = cam or "static"
        raw = {}
    d = dict(DEFAULTS.get(mv, {}))
    for k in ("amount", "at", "frames", "dur", "dir"):
        if raw.get(k) is not None:
            d[k] = raw[k]
    sp = {"move": mv, "amount": d.get("amount"), "at": d.get("at"), "frames": d.get("frames"), "dur": d.get("dur"),
          "dir": d.get("dir") or ("left" if mv != "pan-right" else "right"),
          "follow": bool(raw.get("follow_voice", False)), "shake": None}
    if mv == "pan-left":
        sp["dir"] = "left"
    elif mv == "pan-right":
        sp["dir"] = "right"
    sk = raw.get("shake")
    if sk:
        sd = dict(DEFAULTS["shake"])
        if isinstance(sk, dict):
            sd.update({k: v for k, v in sk.items() if v is not None})
        elif isinstance(sk, (int, float)) and not isinstance(sk, bool):
            sd["amount"] = float(sk)
        sp["shake"] = sd
    return sp


def scaled(sp, reach):
    """The spec with its amount (and its shake accent) scaled by reach (0..1): the framing solver's fit."""
    if reach >= 1.0:
        return sp
    out = dict(sp)
    if out.get("amount") is not None:
        out["amount"] = round(float(out["amount"]) * reach, 5)
    if out.get("shake"):
        out["shake"] = dict(out["shake"], amount=round(float(out["shake"]["amount"]) * reach, 5))
    return out


def _at(v, d, default=0.0):
    if v is None:
        return default
    try:
        x = tsec(v, d, unit="sec")
    except (TypeError, ValueError):
        return default
    return max(0.0, min(float(x), d))


def ease_out(p):
    return 1 - (1 - p) ** 3


def ease_in_out(p):
    return p * p * (3 - 2 * p)


def settle(p):
    """S3 sine ease-out: starts at pi/2 x the linear speed, lands at rest."""
    return math.sin(math.pi * p / 2)


def _slow(sp, k):
    """The share of a slow zoom done at k (0..1 of the shot): linear (today), or the S3 settle curve."""
    return settle(k) if sp.get("ease") == "settle" else k


def family(move):
    """S3: the move's kind for the no-repeat rule: the slow zoom-ins (push-in, slow-push, slow-zoom) are one creep,
    the pans are one pan; any other move is its own kind."""
    mv = move if isinstance(move, str) else parse(move)["move"]
    if mv in ("push-in", "slow-push", "slow-zoom"):
        return "push"
    if mv in PAN_MOVES:
        return "pan"
    return mv


# S3: the move a default takes instead of repeating the previous shot's kind: a second slow push pulls out (a gentle
# reveal, still a move: a static wide after a push reads as a still second), a second shake punches in, anything
# else holds still (static drifts)
VARY = {"push": {"move": "pull-out", "amount": .06}, "shake": {"move": "punch-in"}}


def vary(kind):
    """S3: the camera value that replaces a default move repeating the previous shot's kind (see VARY)."""
    return dict(VARY[kind]) if kind in VARY else "static"


def craft(R, si):
    """S3: the craft camera settings of shot si -> {} (today's camera) unless the episode is format 2 with
    `craft_version: 2`; else {"ease": True, "aim": True, "drift": amplitude in design units, "seed": int}."""
    from . import presets, W
    ep = R.get("ep") or {}
    if not R.get("v2") or not presets.craft_on(ep):
        return {}
    px = presets.craft_settings(R.get("preset") or {}, ep)["craft"].get("drift_px") or 0.0
    shots = R.get("shots") or []
    shot = shots[si] if 0 <= si < len(shots) else {}
    nxt = shots[si + 1] if 0 <= si + 1 < len(shots) else {}
    if shot.get("beat") in SCARE_BEATS or nxt.get("beat") in SCARE_BEATS:
        px = 0.0                 # a true lock-off before the scare (contrast)
    out = {"ease": True, "aim": True, "drift": round(float(px) * W / 1080.0, 5),
           "seed": zlib.crc32(str(shot.get("id", si)).encode())}
    st = line_steps(R, shot)
    if st is not None:
        out["steps"] = st
    return out


def line_steps(R, shot):
    """B1 (cut planner on): a page insert whose scroll reveals its lines one by one pushes in a step per line ->
    the reveal timing {at, open, dur, every, n} (engine/scroll.line_time), else None."""
    from . import cutplan
    if cutplan.settings(R) is None or not cutplan.is_page(shot):
        return None
    _j, e = cutplan.scroll_entry(shot)
    sc = e["scroll"]
    if str(sc.get("reveal", "")) != "line":
        return None
    from . import scroll
    n = len(scroll.lines_for(sc, (R.get("ep") or {}).get("language")) or [])
    if n < 2:
        return None
    out = {k: sc.get(k) for k in ("at", "open", "dur", "every") if sc.get(k) is not None}
    out["n"] = n
    out["push"] = STEP_AMOUNT if sc.get("hold") == "waist" else STEP_AMOUNT_CHEST
    return out


def _stepped(sp, t, d):
    """B1 push per line: the share of a slow push done at t of a shot of d seconds whose page reveals its lines one
    by one: STEP_CREEP of it creeps over the whole shot (the camera never stops), the rest moves in one eased step
    of STEP_S seconds on each line's reveal."""
    ts = step_times(sp["steps"], d)
    k = t / d if d > 0 else 0.0
    done = sum(ease_in_out(min(1.0, max(0.0, (t - tj) / STEP_S))) for tj in ts) / len(ts)
    return STEP_CREEP * settle(min(1.0, max(0.0, k))) + (1 - STEP_CREEP) * done


def step_times(steps, d):
    """B1 push per line: the reveal time of every line (seconds on the shot's clock of d seconds)."""
    from . import scroll
    st = dict(steps)
    n = int(st.pop("n"))
    st.pop("push", None)
    lt = scroll.line_time(dict(st, reveal="line"), 0.0, d)
    return [-lt[0] + j * lt[1] for j in range(n)]


def with_craft(sp, cr):
    """The spec with the S3 craft keys for its move (ease, drift, aim); sp itself when cr is empty. B1: a line
    revealing page insert (cr["steps"]) with a slow push in or a static camera pushes in a step per line."""
    if not cr:
        return sp
    out = dict(sp)
    mv = sp["move"]
    if cr.get("steps") and mv in ("static", "push-in", "slow-push", "slow-zoom"):
        if mv == "static":
            out.update(move="slow-push")
            mv = "slow-push"
        out["amount"] = max(float(out.get("amount") or 0.0), float(cr["steps"].get("push", STEP_AMOUNT)))
        out["steps"] = dict(cr["steps"])
    if cr.get("ease") and mv in SLOW_ZOOMS:
        out["ease"] = "settle"
    if mv == "static" and cr.get("drift"):
        out["drift"] = float(cr["drift"])
        out["drift_seed"] = int(cr.get("seed", 0))
    if cr.get("aim") and mv in AIM_MOVES:
        out["aim"] = True
    return out


def _drift_sines(seed, t):
    rng = random.Random(seed)
    ph = [rng.uniform(0, 2 * math.pi) for _ in range(4)]
    x = sum(w * math.sin(2 * math.pi * f * t + ph[i]) for i, (w, f) in enumerate(DRIFT_X))
    y = sum(w * math.sin(2 * math.pi * f * t + ph[2 + i]) for i, (w, f) in enumerate(DRIFT_Y))
    return x, y


_SWEEP = {}


def _drift_sweep(seed, d):
    """-> None when the sines travel at least the amplitude sideways inside a shot of d seconds, else the sweep's
    signs (x, y): one eased sweep of the whole amplitude across the shot (a short shot still drifts drift_px)."""
    key = (seed, round(float(d), 4))
    if key not in _SWEEP:
        if len(_SWEEP) > 4096:
            _SWEEP.clear()
        xs = [_drift_sines(seed, d * i / (DRIFT_SAMPLES - 1))[0] for i in range(DRIFT_SAMPLES)]
        rng = random.Random(seed ^ 0x5EED)
        _SWEEP[key] = None if max(xs) - min(xs) >= 1.0 else (rng.choice((-1, 1)), rng.choice((-1, 1)))
    return _SWEEP[key]


def drift(sp, t, d=None):
    """S3 idle drift offset (design units) at t of a shot of d seconds: two slow sines per axis with phases from
    the shot's seed; when they would travel less than the amplitude sideways inside the shot (a short shot), one
    eased (half-cosine) sweep instead: the amplitude sideways, 60 % of it vertically, centred on the rest frame."""
    a = float(sp.get("drift") or 0.0)
    if a <= 0:
        return 0.0, 0.0
    seed = int(sp.get("drift_seed", 0))
    sw = _drift_sweep(seed, d) if d else None
    if sw is not None:
        u = min(1.0, max(0.0, t / d))
        k = -.5 * math.cos(math.pi * u)
        return a * sw[0] * k, .6 * a * sw[1] * k
    x, y = _drift_sines(seed, t)
    return a * x, a * y


def timing(sp, d, fps):
    """-> dict of the move's resolved timing in seconds: start, end (the moving span), for the gate and telemetry."""
    mv = sp["move"]
    if mv in ("punch-in", "snap-zoom-out"):
        n = max(1, int(round(float(sp["frames"]))))
        s = _at(sp["at"], d, DEFAULTS[mv]["at"])
        return {"start": s, "end": min(d, s + n / fps), "frames": n}
    if mv in PAN_MOVES:
        du = max(1.0 / fps, float(sp["dur"]))
        s = _at(sp["at"], d, max(0.0, (d - du) / 2))
        return {"start": s, "end": min(d, s + du), "dur": du}
    if mv == "shake":
        du = float(sp["dur"])
        s = _at(sp["at"], d, 0.0)
        return {"start": s, "end": min(d, s + du), "dur": du}
    if mv in SLOW_ZOOMS:
        return {"start": 0.0, "end": d}
    return {}


def _shake(a, du, s, t, si, fps, salt=0):
    """Impact shake: amplitude a (design units) decaying over du seconds from s; deterministic per frame."""
    if a <= 0 or t < s or t > s + du:
        return 0.0, 0.0
    u = (t - s) / max(du, 1e-6)
    env = max(0.0, 1 - u) ** 1.5         # (t - s) / du can round to 1 + 2e-16 on the last frame
    rng = random.Random(int(round(t * fps)) * 7919 + si * 104729 + salt)
    ph = 2 * math.pi * SHAKE_HZ * (t - s)
    sx = a * env * (math.sin(ph) * .75 + rng.uniform(-1, 1) * .25)
    sy = a * env * .5 * (math.sin(ph * 1.31 + 1.0) * .75 + rng.uniform(-1, 1) * .25)
    return sx, sy


def state(sp, t, d, fps=30, mvol=0.0, si=0):
    """-> (z, dx, dy, sx, sy): zoom about the camera's zoom centre, the main move's pan (design units) and the shake
    offset (design units) at time t of a shot of length d."""
    mv = sp["move"]
    a = sp.get("amount")
    a = 0.0 if a is None else float(a)
    k = t / d if d > 0 else 0.0
    z, dx, dy, sx, sy = 1.0, 0.0, 0.0, 0.0, 0.0
    if mv in ("push-in", "slow-push", "slow-zoom"):
        z = 1 + a * (_stepped(sp, t, d) if sp.get("steps") else _slow(sp, k))
    elif mv == "pull-out":
        z = 1 + a * (1 - _slow(sp, k))
    elif mv in ("punch-in", "snap-zoom-out"):
        tm = timing(sp, d, fps)
        n = tm["frames"]
        p = min(1.0, max(0.0, (t - tm["start"]) * fps / n))
        if mv == "punch-in":
            z = 1 + a * ease_out(p)
        else:
            z = 1 + a * (1 - ease_in_out(p))
    elif mv in PAN_MOVES:
        tm = timing(sp, d, fps)
        p = min(1.0, max(0.0, (t - tm["start"]) / tm["dur"]))
        sgn = 1.0 if sp.get("dir", "left") == "left" else -1.0
        dx = (-a + 2 * a * ease_in_out(p)) * sgn
    elif mv == "zoom-punch":
        z = 1 + a * max(0.0, 1 - t / .25)
    elif mv == "shake":
        if sp.get("follow"):
            sh = a * math.sin(t * 40) * mvol
            sx, sy = sh, sh * .5
        else:
            tm = timing(sp, d, fps)
            sx, sy = _shake(a, tm["dur"], tm["start"], t, si, fps)
    sk = sp.get("shake")
    if sk:
        s0 = _at(sk.get("at"), d, 0.0)
        ex, ey = _shake(float(sk.get("amount", 10.0)), float(sk.get("dur", .3)), s0, t, si, fps, salt=1)
        sx += ex
        sy += ey
    if sp.get("drift"):
        ex, ey = drift(sp, t, d)
        sx += ex
        sy += ey
    return z, dx, dy, sx, sy


def reach(sp, with_drift=True):
    """-> (zoom reach, pan dx, pan dy) for the framing solver: the largest zoom and pan the move reaches about the
    camera's rest. A snap zoom out starts tight on purpose (only its rest frame is solved: zoom 1)."""
    mv = sp["move"]
    a = sp.get("amount")
    a = 0.0 if a is None else float(a)
    z, dx, dy = 1.0, 0.0, 0.0
    if mv in ("push-in", "slow-push", "slow-zoom", "pull-out", "punch-in", "zoom-punch"):
        z = 1 + a
    elif mv in PAN_MOVES:
        dx = a
    elif mv == "shake":
        dx, dy = a * 1.3, a * .8
    sk = sp.get("shake")
    if sk:
        b = float(sk.get("amount", 10.0))
        dx, dy = dx + b * 1.3, dy + b * .8
    dr = float(sp.get("drift") or 0.0)
    if dr and with_drift:            # S3: the drift's largest offset (DRIFT_X / DRIFT_Y weights sum to 1 / 0.6)
        dx, dy = dx + dr, dy + dr * .6
    return z, dx, dy


def warnings(where, cam, fmt2=True):
    """Schema warnings / errors for a camera value (format 2). -> (errs, warns)."""
    errs, warns = [], []
    if not isinstance(cam, dict):
        return errs, warns
    mv = cam.get("move", "static")
    for k in cam:
        if k not in KEYS:
            warns.append(f"{where}: camera: unknown key '{k}' (ignored)")
    for k in ("amount", "frames", "dur"):
        v = cam.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
            errs.append(f"{where}: camera {k} must be a number >= 0")
    if cam.get("at") is not None:
        from .anim import valid_tspec
        if not valid_tspec(cam["at"]):
            errs.append(f"{where}: camera at must be seconds ('1.2s'), a number or a share ('40%')")
    if cam.get("dir") is not None and cam["dir"] not in ("left", "right"):
        errs.append(f"{where}: camera dir must be left or right")
    for k, (lo, hi) in RANGES.get(mv, {}).items():
        v = cam.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and not lo <= v <= hi:
            warns.append(f"{where}: camera {mv} {k} {v} is outside the skill's {lo:g}-{hi:g}")
    if mv == "punch-in" and isinstance(cam.get("amount"), (int, float)) and cam["amount"] > .6:
        errs.append(f"{where}: punch-in amount {cam['amount']} is too big (the skill: 100-125 %)")
    sk = cam.get("shake")
    if sk is not None and (isinstance(sk, bool) or not isinstance(sk, (dict, int, float))):
        errs.append(f"{where}: camera shake must be {{at, dur, amount}} or an amount")
    elif isinstance(sk, dict):
        for k in sk:
            if k not in ("at", "dur", "amount"):
                warns.append(f"{where}: camera shake: unknown key '{k}' (ignored)")
        du = sk.get("dur")
        if isinstance(du, (int, float)) and not .2 <= du <= .4:
            warns.append(f"{where}: camera shake dur {du} is outside the skill's 0.2-0.4 s")
    if mv == "shake" and cam.get("follow_voice"):
        warns.append(f"{where}: camera shake follow_voice shakes for the whole line (skill: an impact shake is "
                     f"0.2-0.4 s)")
    return errs, warns
