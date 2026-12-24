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
its content (the latest action, react, fx, sfx or phase given in absolute seconds) plus CONTENT_PAD; a trailing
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
    """The latest absolute time (s from the shot's start) any timed entry of the shot needs: action / react / fx /
    sfx / cast keyframes / phases (`at`, `t`, `start`, plus `dur`), sfx repeats. 0 when nothing is absolute."""
    best = [0.0]

    def walk(x, sec_numbers):
        if isinstance(x, dict):
            t0 = None
            for k in TIME_KEYS:
                if k in x:
                    v = _abs_sec(x[k], sec_numbers)
                    if v is not None:
                        t0 = v if t0 is None else max(t0, v)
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


def floor_of(shot, preset, voiced, fps):
    """Shortest length (s) the trim may give this shot."""
    ce = content_end(shot)
    f = ce + CONTENT_PAD if ce > 0 else 0.0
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
    floors = [floor_of(s, preset, voiced[i], fps) for i, s in enumerate(shots)]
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


def measure(lines, shot_spans, shots, preset, quiet=(), hits=(), total=None, fade=0.0):
    """Dead air of a rendered reel. lines: [(t0, t1, shot index)] voice windows; shot_spans: [(t0, t1)] per shot;
    shots: the episode's shot dicts (speaker, lead_in, tail); quiet: marked quiet windows; hits: hit onsets (s).
    -> {gaps: [{from, to, gap, dead}], max_dead, tail, anchor}. A gap's `dead` part excludes silent shots, quiet
    windows, the line's pause beyond the default lead-in, an explicit shot `tail:` and the time a shot's
    absolute-timed content (action, react, fx, sfx) still plays."""
    base = _base_lead(preset)
    marked = [tuple(q) for q in quiet]
    for k, (a, b) in enumerate(shot_spans):
        s = shots[k] if k < len(shots) else {}
        if not s.get("speaker"):
            marked.append((a, b))
        ce = content_end(s)
        if ce > 0:          # an action / react / fx still playing holds the shot: scripted, not dead air
            marked.append((a, min(b, a + ce + CONTENT_PAD)))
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
