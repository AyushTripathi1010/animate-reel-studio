"""Dead-air trim (IMPROVEMENTS.md S2): close unmarked silence between lines and after the last line.

Only for episodes with `craft_version: 2` (engine/presets.craft_settings); every other episode keeps its shot
lengths exactly. The numbers come from the genre preset's `rhythm` block:

- `max_gap`: the longest *unmarked* silence between two spoken lines. Unmarked silence is the hold after a line's
  last sound (padding up to `min_seconds` plus the per-shot tail) and the next line's default lead-in. It is closed by
  shortening the speaking shot before the gap, never below its floor.
- `tail`: the longest time after the last line, or after a later hit (an sfx at a fixed time, a climax hit). The
  last speaking shot's hold goes first, then trailing silent shots (a reaction) from the last one back, each only
  down to its floor.

Marked silence is never trimmed and does not count as dead air:
- silent shots between lines (a reaction, a reveal, a silent beat: the author put them there);
- a line's own pause beyond the genre's default lead-in (`pause_before`, the punchline / scare pause);
- an explicit shot `tail:` (the hold the author asked for after that line);
- smash-cut quiets, climax silences and sound leads (added after this trim by transitions.retime / sound.retime);
- the time an absolute-timed action, react, fx or sfx of the shot still plays (it is the shot's floor, below).

Floors: a speaking shot keeps its lead-in, its voice and POST_MIN (or its own `tail:`) after it; every shot keeps
its content (the latest action, react, fx, sfx, phase or walk given in absolute seconds) plus CONTENT_PAD, and
everything the engine times itself plays out (model_ends: a handshake's own length, a give / hug / sit / stand
without `dur`, a camera move's or an accent's default length, a mood change's or a react wave's whole take, a walk's
arrival and turn; timed_floor); a trailing
silent shot keeps SILENT_MIN (SILENT_MIN_WIDE for wide / full / two-shot) and its incoming transition.
"""
from __future__ import annotations

import math

POST_MIN = 0.12          # s kept after a line's last sound (about 4 frames at 30 fps)
CONTENT_PAD = 0.1        # s kept after the latest absolute-timed event in a shot
SILENT_MIN = 0.6         # a trimmed silent shot (a reaction) never gets shorter: a take needs time to read
SILENT_MIN_WIDE = 1.0    # ... nor a wide, full or two-shot one
WIDE_SIZES = ("wide", "full", "two-shot")
TIME_KEYS = ("at", "t", "start")


def _abs_sec(v, sec_numbers=False):
    """Seconds of an absolute time spec ("0.5s"; a bare number only where numbers mean seconds), else None
    (percentages, fractions and negative from-the-end times scale with the shot, so they never hold it open)."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, str):
        s = v.strip().lower()
        if not s.endswith("s") or s.endswith("%"):
            return None
        try:
            x = float(s[:-1])
        except ValueError:
            return None
        return x if x >= 0 and math.isfinite(x) else None
    if isinstance(v, (int, float)) and sec_numbers:
        x = float(v)
        return x if x >= 0 and math.isfinite(x) else None
    return None


def content_end(shot):
    """The latest absolute time (s from the shot's start) any timed entry of the shot writes out: action / react /
    fx / sfx / cast keyframes / phases / walks (`at`, `t`, `start`, plus `dur`; `end`), sfx repeats. 0 when nothing
    is absolute. Lengths the engine fills in itself (a handshake, a give or hug without `dur`, a camera move's or an
    accent's default length, a mood change's take, a walk's arrival) come from the models: model_ends / timed_floor."""
    best = [0.0]

    def walk(x, sec_numbers):
        if isinstance(x, dict):
            t0 = None
            for k in TIME_KEYS:
                if k in x:
                    v = _abs_sec(x[k], sec_numbers)
                    if v is not None:
                        t0 = v if t0 is None else max(t0, v)
            e_abs = _abs_sec(x.get("end"), sec_numbers)
            if e_abs is not None:           # a walk / fx / tween / prop with an absolute end time
                best[0] = max(best[0], e_abs)
            if t0 is not None:
                end = t0
                d = _abs_sec(x.get("dur"), True)
                if d is not None:
                    end += d
                rep = x.get("repeat")
                if sec_numbers and isinstance(rep, int) and not isinstance(rep, bool) and rep > 1:
                    ev = _abs_sec(x.get("every", .5), True)
                    end += (rep - 1) * (ev if ev is not None else .5)
                best[0] = max(best[0], end)
            for k, v in x.items():
                if isinstance(v, (dict, list)):
                    walk(v, sec_numbers or k == "sfx")
        elif isinstance(x, list):
            for v in x:
                walk(v, sec_numbers)

    for k, v in (shot or {}).items():
        if isinstance(v, (dict, list)) and k not in ("beep",):
            walk(v, k == "sfx")
    return best[0]


def _sec(v, x, unit="frac"):
    from .anim import tsec
    try:
        r = tsec(v, x, unit)
    except (TypeError, ValueError):
        return None
    return None if r is None else float(r)


def take_len(mood):
    """Seconds an acted mood change (a mood keyframe or a `react:` beat, its gesture with it) plays from its onset
    until the pose has settled: engine/acting PROFILES (anticipate + act + overshoot + settle), or the emotion body's
    slower lean-in (acting.BODY `ramp`) when that is longer. None for a mood the engine cannot read."""
    from . import acting, rig
    try:
        m = rig.MOOD_ALIAS.get(mood, mood)
        ramp = (acting.BODY.get(m) or {}).get("ramp") or 0.0
        return max(acting.curve_len(acting.profile(mood)), float(ramp))
    except (TypeError, ValueError, KeyError):
        return None


def model_ends(shot, x, fps, walks=None):
    """{key: end (s from the shot's start)} of everything the engine times itself in a shot of length x, with the
    lengths it fills in by default: contact actions (engine/contact.actions: a handshake's own length, a give /
    hug / sit / stand without `dur`), the camera move and its shake accent (engine/camera DEFAULTS), fx accents
    (engine/fx LIFE), every acted mood change (acting.schedule: cast mood keyframes and `react:` beats at their
    wave-staggered onsets, each plus take_len of its mood) and walks to a mark (walks: {key: (plan at the natural length, plan args)} from
    sound.walk_plans; a walk counts only while re-planning it at x gives the same walk, else its end is inf)."""
    from . import contact, camera as cam_mod, fx as fx_mod
    out = {}
    try:
        acts = contact.actions(shot, x)
    except Exception:          # noqa: BLE001 - a bad action is schema's business
        acts = []
    for a in acts:
        out[("action", a["n"])] = float(a["at"]) + float(a["dur"])
    try:
        sp = cam_mod.parse(shot.get("camera"))
    except Exception:          # noqa: BLE001
        sp = None
    if sp:
        mv = sp["move"]
        try:
            if mv in ("punch-in", "snap-zoom-out"):
                st = _sec(sp["at"], x, "sec") if sp.get("at") is not None else 0.0
                out[("camera",)] = max(0.0, st or 0.0) + max(1, int(round(float(sp["frames"])))) / fps
            elif mv in cam_mod.PAN_MOVES:
                du = max(1.0 / fps, float(sp["dur"]))
                st = _sec(sp["at"], x, "sec") if sp.get("at") is not None else max(0.0, (x - du) / 2)
                out[("camera",)] = max(0.0, st or 0.0) + du
            elif mv == "shake" and not sp.get("follow"):
                st = _sec(sp["at"], x, "sec") if sp.get("at") is not None else 0.0
                out[("camera",)] = max(0.0, st or 0.0) + float(sp["dur"])
            sk = sp.get("shake")
            if sk:
                st = _sec(sk.get("at"), x, "sec") if sk.get("at") is not None else 0.0
                out[("shake",)] = max(0.0, st or 0.0) + float(sk.get("dur", .3))
        except (TypeError, ValueError, KeyError):
            pass
    for j, p in enumerate(shot.get("fx") or []):
        if not isinstance(p, dict):
            continue
        t0 = max(0.0, _sec(p.get("at", 0), x) or 0.0)
        if p.get("end") is not None:
            e = _sec(p["end"], x)
        else:
            life = p.get("dur", fx_mod.LIFE.get(p.get("id")))
            try:
                e = None if life is None else t0 + max(.05, float(life))   # None: an ambient one, the whole shot
            except (TypeError, ValueError):
                e = None
        if e is not None:
            out[("fx", j)] = e
    from . import acting
    try:
        sched = acting.schedule(shot, x, fps)
    except Exception:          # noqa: BLE001 - a bad mood key / react is schema's business
        sched = {}
    for i, ks in sched.items():
        for j, k in enumerate(ks[1:], 1):    # ks[0] holds from the shot's start: no take
            ln = take_len(k[1])
            if ln is not None:
                out[("mood", i, j)] = float(k[0]) + ln
    from . import walk as walk_mod
    for key, (P, args) in (walks or {}).items():
        if P.get("mode") != "to":
            continue            # a walk through the shot (walk-and-talk) has no end of its own
        end = float(P["te"])
        if abs(float(P.get("f_rest", 0.0)) - float(P["f_walk"])) > .15:
            end += .03 + 2 * walk_mod.SHUFFLE_T        # the turn on the spot after arriving (walk.state)
        if abs(x - float(P.get("_d", x))) > 1e-6:
            try:
                Q = walk_mod.plan(*args[:4], x, *args[4:])
            except Exception:  # noqa: BLE001
                Q = None
            same = bool(Q) and Q.get("mode") == "to" and Q["N"] == P["N"] and all(
                abs(float(Q[k]) - float(P[k])) < 1e-6 for k in ("t0", "te", "T"))
            if not same:
                end = math.inf  # a shorter shot would change the walk (it speeds up to arrive in time)
        out[("walk",) + tuple(key)] = end
    return out


def timed_floor(shot, d, fps, walks=None):
    """Shortest whole-frame length (s) at which no model-timed item (model_ends) of a shot of natural length d is
    cut off: each item ends CONTENT_PAD before the cut, or is cut no more than at the natural length (an action
    carried over the cut). 0 when the shot has none."""
    nat = model_ends(shot, d, fps, walks)
    if not nat:
        return 0.0

    def ok(x):
        now = model_ends(shot, x, fps, walks)
        for k, e0 in nat.items():
            e = now.get(k)
            if e is None:
                continue
            if e + CONTENT_PAD <= x + 1e-6 or e - x <= e0 - d + 1e-6:
                continue
            return False
        return True

    n = int(round(d * fps))
    while n > 1 and ok((n - 1) / fps):
        n -= 1
    return n / fps


def _size(shot):
    return shot.get("size") or shot.get("type")


def _fr(d, fps):
    return round(d * fps) / fps


def _ceil_fr(d, fps):
    return math.ceil(d * fps - 1e-6) / fps


def _base_lead(preset):
    return float(((preset or {}).get("pacing") or {}).get("lead_in", .15))


def _lead(shot, preset):
    return float(shot.get("lead_in", _base_lead(preset)) or 0.0)


def _counted_lead(shot, preset):
    """The part of a line's lead-in that counts as dead air: up to the genre's default lead-in (a longer pause is
    the author's: pause_before, the punch pause)."""
    return max(0.0, min(_lead(shot, preset), _base_lead(preset)))


def _transition_s(shot, fps):
    from . import transitions as trn
    try:
        sp = trn.shot_spec(shot)
    except Exception:          # noqa: BLE001 - a bad transition is schema's business
        return 0.0
    fr = sp.get("frames")
    return float(fr) / fps if isinstance(fr, (int, float)) and not isinstance(fr, bool) and sp["type"] != "cut" else 0.0


def floor_of(shot, preset, voiced, fps, d=None, walks=None):
    """Shortest length (s) the trim may give this shot (d: its natural length, for the model-timed content)."""
    ce = content_end(shot)
    f = ce + CONTENT_PAD if ce > 0 else 0.0
    if d is not None:
        f = max(f, timed_floor(shot, d, fps, walks))
    if shot.get("speaker") and voiced is not None:
        hold = float(shot["tail"]) if isinstance(shot.get("tail"), (int, float)) and not isinstance(
            shot.get("tail"), bool) else POST_MIN
        f = max(f, _lead(shot, preset) + voiced + max(0.0, hold))
    else:
        f = max(f, SILENT_MIN_WIDE if _size(shot) in WIDE_SIZES else SILENT_MIN, _transition_s(shot, fps))
    return _ceil_fr(f, fps)


def _end_fade(ep):
    end = (ep or {}).get("end")
    if end == "fade-black" or (isinstance(end, dict) and end.get("type") == "fade-black"):
        return float((end if isinstance(end, dict) else {}).get("out", .3) or .3)
    return 0.0


def _hit_offsets(shot, R):
    """Offsets (s) of the fixed-time hits in a shot: sfx at absolute seconds; a climax hit at the shot start."""
    from . import sound
    out = []
    for e in shot.get("sfx") or []:
        if isinstance(e, dict):
            v = _abs_sec(e.get("at", 0), True)
            if v is not None:
                out.append(v)
    c = sound.shot_sound(shot).get("climax")
    ep_c = ((R.get("ep") or {}).get("sound") or {}).get("climax") if isinstance((R.get("ep") or {}).get("sound"),
                                                                               dict) else None
    if (isinstance(c, dict) and c.get("hit") not in (None, False, "none")) or (c is None and ep_c == shot.get("id")):
        out.append(0.0)
    return out


def _walks(R, si, d):
    """Walk plans of shot si at length d (sound.walk_plans), only for shots with a walk to a mark. If the probe
    scene cannot be built, such a walk keeps the whole natural length: {key: (a plan ending at the cut, None)}."""
    from . import sound, walk as walk_mod
    shot = R["shots"][si]
    if not R.get("v2") or not sound._has_walk(shot):
        return None
    try:
        return sound.walk_plans(R, si, d)
    except Exception:          # noqa: BLE001 - keep the walk whole rather than guess
        return {("probe",): ({"mode": "to", "te": float(d), "f_walk": 0.0, "_d": d}, None)}


def trim(R, durs, voiced, fps):
    """-> (new durs, report or None). durs: natural shot lengths (s, whole frames); voiced: per shot the line's
    voiced seconds (None for silent shots). Nothing changes without craft_version 2 or without rhythm numbers."""
    from . import presets
    ep, preset, shots = R.get("ep") or {}, R.get("preset") or {}, R["shots"]
    if not presets.craft_on(ep):
        return list(durs), None
    rh = presets.craft_settings(preset, ep)["rhythm"]
    max_gap, tail = rh.get("max_gap"), rh.get("tail")
    if max_gap is None and tail is None:
        return list(durs), None
    out = list(durs)
    floors = [floor_of(s, preset, voiced[i], fps, durs[i], _walks(R, i, durs[i])) for i, s in enumerate(shots)]
    spk = [i for i, s in enumerate(shots) if s.get("speaker") and voiced[i] is not None]
    vend = {i: _lead(shots[i], preset) + voiced[i] for i in spk}
    changes = []

    def cut(i, amount, why):
        if amount <= 1e-9:
            return 0.0
        nd = max(floors[i], _fr(out[i] - amount, fps))
        nd = min(nd, out[i])
        if nd < out[i] - 1e-9:
            changes.append({"shot": i, "id": shots[i].get("id"), "from": round(out[i], 4), "to": round(nd, 4),
                            "why": why})
            got = out[i] - nd
            out[i] = nd
            return got
        return 0.0

    def gap(i, j):
        return (out[i] - vend[i]) + _counted_lead(shots[j], preset)

    gaps_before = []
    if max_gap is not None:
        for i, j in zip(spk, spk[1:]):
            g = gap(i, j)
            gaps_before.append(round(g, 3))
            if g > max_gap + 1e-6:
                cut(i, g - max_gap, "gap")
    # tail: after the last line or a later fixed-time hit
    tail_before = None
    if tail is not None and spk:
        L = spk[-1]
        anchor = (L, vend[L])
        for k in range(L, len(shots)):
            for off in _hit_offsets(shots[k], R):
                if off < out[k] and (k, off) > anchor:
                    anchor = (k, off)
        ka, oa = anchor
        floors[ka] = max(floors[ka], _ceil_fr(oa + POST_MIN, fps))

        def tail_now():
            return (out[ka] - oa) + sum(out[k] for k in range(ka + 1, len(out)))
        tail_before = round(tail_now(), 3)
        want = float(tail) + _end_fade(ep)
        if tail_now() > want + 1e-6:
            cut(ka, tail_now() - want, "tail")
        for k in range(len(out) - 1, ka, -1):
            if tail_now() <= want + 1e-6:
                break
            cut(k, tail_now() - want, "tail")
    report = {"max_gap": max_gap, "tail": tail, "changes": changes,
              "gaps_before": gaps_before,
              "gaps_after": [round(gap(i, j), 3) for i, j in zip(spk, spk[1:])] if max_gap is not None else [],
              "tail_before": tail_before,
              "tail_after": round(tail_now(), 3) if tail_before is not None else None,
              "trimmed_s": round(sum(c["from"] - c["to"] for c in changes), 3)}
    return out, report


# ------------------------------------------------------------------ measuring (the rhythm check)
def _measure_minus(a, b, marked):
    """Length of [a, b] not covered by the marked intervals."""
    if b <= a:
        return 0.0
    cov, cur = 0.0, a
    for x, y in sorted((max(a, x), min(b, y)) for x, y in marked if y > a and x < b):
        if y <= cur:
            continue
        cov += y - max(x, cur)
        cur = y
    return max(0.0, (b - a) - cov)


def measure(lines, shot_spans, shots, preset, quiet=(), hits=(), total=None, fade=0.0, fps=30, walks=None):
    """Dead air of a rendered reel. lines: [(t0, t1, shot index)] voice windows; shot_spans: [(t0, t1)] per shot;
    shots: the episode's shot dicts (speaker, lead_in, tail); quiet: marked quiet windows; hits: hit onsets (s).
    -> {gaps: [{from, to, gap, dead}], max_dead, tail, anchor}. A gap's `dead` part excludes silent shots, quiet
    windows, the line's pause beyond the default lead-in, an explicit shot `tail:` and the time a shot's
    timed content (action, react, fx, sfx, camera move, walk: content_end, timed_floor) still plays. walks:
    {shot index: walk plans at the rendered length} (direction_check builds them)."""
    base = _base_lead(preset)
    marked = [tuple(q) for q in quiet]
    for k, (a, b) in enumerate(shot_spans):
        s = shots[k] if k < len(shots) else {}
        if not s.get("speaker"):
            marked.append((a, b))
        ce = content_end(s)
        hold = max(ce + CONTENT_PAD if ce > 0 else 0.0, timed_floor(s, b - a, fps, (walks or {}).get(k)))
        if hold > 0:        # an action / react / fx / walk still playing holds the shot: scripted, not dead air
            marked.append((a, min(b, a + hold)))
    lines = sorted(lines)
    gaps = []
    for (a0, a1, i), (b0, _b1, j) in zip(lines, lines[1:]):
        m = list(marked)
        sj = shots[j] if j < len(shots) else {}
        extra = _lead(sj, preset) - base
        if extra > 0:
            m.append((b0 - extra, b0))
        si = shots[i] if i < len(shots) else {}
        if isinstance(si.get("tail"), (int, float)) and not isinstance(si.get("tail"), bool):
            m.append((a1, a1 + float(si["tail"])))
        gaps.append({"from": i, "to": j, "gap": round(max(0.0, b0 - a1), 3),
                     "dead": round(_measure_minus(a1, b0, m), 3)})
    out = {"gaps": gaps, "max_dead": max([g["dead"] for g in gaps] + [0.0])}
    if total is not None and lines:
        last = max(w[1] for w in lines)
        later = [h for h in hits if last < h <= total]
        anchor = max([last] + later)
        out["anchor"] = round(anchor, 3)
        out["tail"] = round(max(0.0, total - anchor - fade), 3)
    return out
