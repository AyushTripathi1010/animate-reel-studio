"""Animated values and time specs used by episode data.

Time specs
    number     -> fraction of the shot length (0.5 = middle). Negative counts back from the end.
    "0.8s"     -> seconds from the shot start. "-0.7s" = 0.7 s before the end.
    "40%"      -> fraction of the shot length.

Animated number ("anim") — any numeric cast/prop field accepts:
    1.3                                   constant
    {from: 1.5, to: 1.75, start: 0, end: 0.55, ease: out}   tween (end may be replaced by dur: seconds;
                                                            `by: 0.25` may replace `to`)
    {value: 1.7, rate: 0.06, start: "0.8s"}                 linear growth per second after start
    {value: 360, amp: 90, freq: 12.57, phase: 0, until: "0.5s", decay: 1.0}   wobble a*sin(f*t+p)
    [{t: 0, v: 0}, {t: 0.5, v: 1}, ...]                     keyframes (linear; ease: step on a key holds)
Keys can be combined (tween + rate + wobble are added).
"""
import math

EASES = ["linear", "in", "out", "inout", "step", "back"]


def clamp(x, lo=0.0, hi=1.0):
    return lo if x < lo else hi if x > hi else x


def ease(k, name="linear"):
    if name in (None, "linear"):
        return k
    if name == "in":
        return k * k
    if name == "out":
        return 1 - (1 - k) * (1 - k)
    if name == "inout":
        return k * k * (3 - 2 * k)
    if name == "step":
        return 1.0 if k >= 1 else 0.0
    if name == "back":
        s = 1.70158
        k1 = k - 1
        return 1 + (s + 1) * k1 ** 3 + s * k1 ** 2
    return k


def tsec(v, d, unit="frac"):
    """Convert a time spec to seconds within a shot of length d."""
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip().lower()
        if s.endswith("%"):
            return float(s[:-1]) / 100.0 * d
        if s.endswith("s"):
            x = float(s[:-1])
            return d + x if x < 0 else x
        x = float(s)
    else:
        x = float(v)
    if unit == "sec":
        return d + x if x < 0 else x
    return d + x * d if x < 0 else x * d


def valid_tspec(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return True
    if isinstance(v, str):
        s = v.strip().lower().rstrip("%").rstrip("s")
        try:
            float(s)
            return True
        except ValueError:
            return False
    return False


def is_anim(v):
    if isinstance(v, bool):
        return False
    if isinstance(v, (int, float)):
        return True
    if isinstance(v, dict):
        return all(isinstance(v.get(k, 0), (int, float, str)) for k in v) and any(
            k in v for k in ("value", "from", "to", "by", "rate", "amp"))
    if isinstance(v, list):
        return all(isinstance(k, dict) and "t" in k and "v" in k for k in v) and len(v) > 0
    return False


def val(spec, t, d, default=0.0):
    """Evaluate an animated number at time t (seconds) of a shot lasting d seconds."""
    if spec is None:
        return default
    if isinstance(spec, bool):
        return float(spec)
    if isinstance(spec, (int, float)):
        return float(spec)
    if isinstance(spec, str):
        return float(spec)
    if isinstance(spec, list):
        keys = sorted(((tsec(k["t"], d), k) for k in spec), key=lambda p: p[0])
        if t <= keys[0][0]:
            return float(keys[0][1]["v"])
        for (t0, k0), (t1, k1) in zip(keys, keys[1:]):
            if t < t1:
                if k0.get("ease") == "step" or t1 <= t0:
                    return float(k0["v"])
                kk = ease((t - t0) / (t1 - t0), k0.get("ease", "linear"))
                return float(k0["v"]) + (float(k1["v"]) - float(k0["v"])) * kk
        return float(keys[-1][1]["v"])
    out = float(spec.get("value", spec.get("from", default)))
    start = tsec(spec.get("start", 0), d)
    if "to" in spec or "by" in spec:
        if "end" in spec:
            e = tsec(spec["end"], d)
        elif "dur" in spec:
            e = start + float(spec["dur"])
        else:
            e = d
        k = clamp((t - start) / (e - start)) if e > start else (1.0 if t >= start else 0.0)
        f0 = float(spec.get("from", out))
        delta = float(spec["by"]) if "by" in spec else float(spec["to"]) - f0
        out = f0 + delta * ease(k, spec.get("ease", "linear"))
    if "rate" in spec:
        out += float(spec["rate"]) * max(0.0, t - start)
    if "amp" in spec:
        tw = t
        if "until" in spec:
            tw = min(t, tsec(spec["until"], d))
        w = float(spec["amp"]) * math.sin(float(spec.get("freq", 1.0)) * tw + float(spec.get("phase", 0.0)))
        if "decay" in spec:
            w *= max(0.0, 1 - t / float(spec["decay"]))
        out += w
    return out


def step(keys, t, d, field):
    """Step-wise keyframes: [{t: 0, mood: grin}, {t: 0.4, mood: idle}] -> the active entry (dict)."""
    best = None
    for k in sorted(keys, key=lambda k: tsec(k.get("t", 0), d)):
        if tsec(k.get("t", 0), d) <= t + 1e-9 or best is None:
            best = k
    return best


def active(spec_start, spec_end, t, d):
    """Visibility window. start/end are time specs (None = open)."""
    if spec_start is not None:
        s0 = tsec(spec_start, d)
        if s0 > 0 and t <= s0:
            return False
    if spec_end is not None and t > tsec(spec_end, d):
        return False
    return True
