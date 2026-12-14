"""Voice tweak / FX: reshape a voice and colour it. Pure DSP on the CPU (no model loads), deterministic.

Two uses (docs/VOICE_FX.md):
  A. make a new reference voice from an existing one (pitch, voice size, pitch range, breath, tone);
  B. a character's effect on every converted line (tone, compression, reverb, phone / radio / megaphone / ghost).

Chain:  load (mono, 48 kHz)  ->  reshape  ->  ffmpeg tone / polish / compression / colour  ->  reverb  ->
        ffmpeg colour tail  ->  peak -3 dBFS, 48 kHz mono PCM16.
  reshape: Praat "Change gender" (PSOLA: pitch with formants kept, formant shift, pitch range); WORLD (pyworld)
           only when breath > 0 (Praat cannot add breath).
  reverb:  synthetic impulse response (seeded noise tail + early reflections), calibrated so `reverb` is the
           wet/dry RMS ratio on speech; convolved with scipy (same result as ffmpeg afir).

Spec = {"preset": name | None, "params": {name: value}}: the preset's values, then `params` on top.
Numbers are clamped to PARAMS ranges; unknown names are refused.

CLI:  python workers/voice_fx.py IN.wav OUT.wav [--preset calm_sage] [--params '{"pitch": -1}'] [--seconds 20]
      python workers/voice_fx.py --list
Licences: praat-parselmouth GPL-3, pyworld MIT (WORLD modified BSD), scipy BSD, ffmpeg (GPL build). Only the
tools are GPL; the audio they make is not covered.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np

FX_VERSION = 1
SR = 48000
PEAK_DBFS = -3.0

# name: (default, low, high)
PARAMS: dict[str, tuple[float, float, float]] = {
    "pitch": (0.0, -5.0, 5.0),        # semitones, formants kept
    "size": (0.0, -18.0, 18.0),       # voice size in %: + bigger / older (formants down), - smaller / younger
    "range": (1.0, 0.6, 1.4),         # pitch range factor: < 1 calmer and flatter, > 1 livelier
    "breath": (0.0, 0.0, 0.4),        # airiness (WORLD aperiodicity above ~1 kHz)
    "warmth": (0.0, -6.0, 6.0),       # dB: low shelf at 180 Hz (+ a small dip at 3 kHz)
    "brightness": (0.0, -6.0, 6.0),   # dB: presence at 4 kHz + air at 9 kHz
    "compress": (0.0, 0.0, 1.0),      # 0 off .. 1 strong
    "reverb": (0.0, 0.0, 0.7),        # wet/dry RMS ratio (0.25 = -12 dB)
}
SPACES = ("room", "hall", "temple", "cave")
COLORS = ("phone", "radio", "megaphone", "ghost", "inner")
ENUMS: dict[str, tuple] = {"space": SPACES, "color": COLORS, "polish": (False, True)}
DEFAULTS = {**{k: v[0] for k, v in PARAMS.items()}, "space": "room", "color": None, "polish": False}

HP = "highpass=f=70"
POLISH = ("equalizer=f=4500:t=q:w=1.2:g=1.5,deesser=i=0.3,"
          "acompressor=threshold=-20dB:ratio=2.5:attack=8:release=150:makeup=1.5")

# Fixed tone curves of the voice presets (from the lab FX study, lab/voice_casting/fx_tests/presets.py).
TONES = {
    "older": "equalizer=f=2500:t=q:w=1:g=-1.5",
    "younger": "equalizer=f=5000:t=q:w=1:g=1.5",
    "warm_narrator": "bass=g=2.5:f=180:w=0.7,equalizer=f=3200:t=q:w=1.2:g=-1.5,treble=g=-1.5:f=8000",
    "bright_young": "equalizer=f=250:t=q:w=1:g=-1.5,equalizer=f=4000:t=q:w=1:g=3,treble=g=2:f=9000",
    "calm_sage": "bass=g=2:f=160:w=0.7,equalizer=f=3000:t=q:w=1.5:g=-1",
    "polished_urban": "equalizer=f=200:t=q:w=1:g=-2,equalizer=f=3500:t=q:w=1:g=2,treble=g=1.5:f=10000",
}

# colour: (chain before the reverb, chain after it)
COLOR_CHAINS = {
    "phone": ("highpass=f=300,lowpass=f=3400,aresample=8000,aresample=48000,equalizer=f=1500:t=q:w=1:g=4,"
              "acompressor=threshold=-24dB:ratio=4:attack=5:release=80:makeup=4,asoftclip=type=atan:threshold=0.8",
              None),
    "radio": ("highpass=f=400,lowpass=f=4500,equalizer=f=1800:t=q:w=0.8:g=5,"
              "acompressor=threshold=-26dB:ratio=6:attack=3:release=60:makeup=6,asoftclip=type=tanh:threshold=0.6",
              None),
    "megaphone": ("highpass=f=600,lowpass=f=3800,equalizer=f=1600:t=q:w=0.7:g=8,volume=6dB,"
                  "asoftclip=type=hard:threshold=0.35,lowpass=f=5000", None),
    "ghost": ("highpass=f=120,lowpass=f=7000,chorus=0.7:0.9:45|65:0.4|0.35:0.3|0.45:2|2.7", "tremolo=f=4:d=0.15"),
    "inner": ("highpass=f=120,lowpass=f=7000,equalizer=f=3000:t=q:w=1:g=-2", None),
}

# Impulse responses: reverb time low / high band (s), pre-delay (ms), early reflections [(ms, gain)], low-pass (Hz),
# tail kept after the line (s; faded out), chain after the reverb.
IR_SPECS = {
    "room": dict(rt_lo=0.45, rt_hi=0.25, pre=4, er=[(7, .5), (11, .35), (17, .3), (23, .2)], lp=9000, tail=0.3,
                 post=None),
    "hall": dict(rt_lo=2.1, rt_hi=1.1, pre=24, er=[(19, .45), (31, .35), (47, .3), (63, .25), (79, .2)], lp=7000,
                 tail=0.8, post=None),
    "temple": dict(rt_lo=3.6, rt_hi=2.6, pre=38, er=[(41, .55), (73, .45), (109, .5), (151, .35), (223, .3)],
                   lp=11000, tail=1.2, post=None),
    "cave": dict(rt_lo=3.0, rt_hi=1.2, pre=60, er=[(90, .6), (180, .45), (270, .3), (360, .2)], lp=4500, tail=1.2,
                 post="lowpass=f=6500"),
}

# id: (kind, label, description, values)   kind "voice" = reshape a reference, "effect" = per-line colour
PRESETS: dict[str, tuple[str, str, str, dict]] = {
    "deeper": ("voice", "Deeper", "Bigger, lower; same person feel", dict(pitch=-2.5, size=7)),
    "lighter": ("voice", "Lighter", "Smaller, higher, softer", dict(pitch=2.0, size=-5)),
    "older": ("voice", "Older", "50-65: lower, a little breathy, calmer", dict(pitch=-1.5, size=4, breath=0.25,
                                                                               range=0.8)),
    "younger": ("voice", "Younger", "Teen / early 20s: higher, smaller", dict(pitch=3.0, size=-10)),
    "warm_narrator": ("voice", "Warm narrator", "Storyteller: lower, warm, soft top", dict(pitch=-1.5, size=4)),
    "bright_young": ("voice", "Bright young", "Urban, energetic, crisp", dict(pitch=1.5, size=-5)),
    "calm_sage": ("voice", "Calm sage", "Deep, unhurried, slightly airy, warm", dict(pitch=-2.0, size=6, breath=0.15,
                                                                                    range=0.8)),
    "polished_urban": ("voice", "Polished urban", "Clean metro studio tone, no pitch change", {}),
    "studio": ("effect", "Studio", "Reel polish, dry", dict(polish=True)),
    "room": ("effect", "Room", "Small room", dict(space="room", reverb=0.2)),
    "hall": ("effect", "Hall", "Hall / auditorium", dict(space="hall", reverb=0.25)),
    "temple": ("effect", "Temple", "Stone temple, long tail", dict(space="temple", reverb=0.35)),
    "cave": ("effect", "Cave", "Dark, distant echoes", dict(space="cave", reverb=0.4)),
    "phone": ("effect", "Phone", "Phone call", dict(color="phone")),
    "radio": ("effect", "Radio", "Old radio / walkie", dict(color="radio")),
    "megaphone": ("effect", "Megaphone", "Loudspeaker", dict(color="megaphone", space="room", reverb=0.3)),
    "ghost": ("effect", "Ghost", "Spirit / dream", dict(color="ghost", pitch=-1.5, space="cave", reverb=0.6)),
    "inner_voice": ("effect", "Inner voice", "Thought / mann ki awaaz", dict(color="inner", space="room", reverb=0.3)),
}


class FxError(ValueError):
    pass


_PRAAT_LOCK = threading.Lock()


# ------------------------------------------------------------------ spec
def _num(name: str, v) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise FxError(f"{name} must be a number")
    try:
        f = float(v)
    except ValueError:
        raise FxError(f"{name} must be a number")
    if not math.isfinite(f):
        raise FxError(f"{name} must be a finite number")
    lo, hi = PARAMS[name][1], PARAMS[name][2]
    return round(min(hi, max(lo, f)), 4)


def clean_params(params: dict | None) -> dict:
    """Validated params (numbers clamped to PARAMS ranges). Unknown names or bad values raise FxError."""
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise FxError("params must be a mapping")
    out = {}
    for k, v in params.items():
        if k in PARAMS:
            out[k] = _num(k, v)
        elif k == "polish":
            if not isinstance(v, bool):
                raise FxError("polish must be true or false")
            out[k] = v
        elif k in ENUMS:
            if v in ("", "none"):
                v = None
            if v is not None and v not in ENUMS[k]:
                raise FxError(f"{k} must be one of {', '.join(map(str, ENUMS[k]))}")
            if k == "space" and v is None:
                v = DEFAULTS["space"]
            out[k] = v
        else:
            raise FxError(f"unknown setting '{k}'")
    return out


def normalise_spec(spec: dict | None) -> dict | None:
    """{"preset": str | None, "params": {...}} with clean params; None = no effect."""
    if spec is None:
        return None
    if not isinstance(spec, dict):
        raise FxError("fx must be a mapping with preset and / or params")
    extra = set(spec) - {"preset", "params"}
    if extra:
        raise FxError(f"unknown fx field(s): {', '.join(sorted(extra))}")
    preset = spec.get("preset") or None
    if preset is not None and preset not in PRESETS:
        raise FxError(f"unknown preset '{preset}'")
    params = clean_params(spec.get("params"))
    if preset is None and not params:
        return None
    return {"preset": preset, "params": params}


def resolve(spec: dict | None) -> dict:
    """Every setting with its final value (preset values, then params). Also 'tone': the preset's tone curve."""
    s = normalise_spec(spec) or {"preset": None, "params": {}}
    out = dict(DEFAULTS)
    if s["preset"]:
        out.update(clean_params(PRESETS[s["preset"]][3]))
    out.update(s["params"])
    out["tone"] = s["preset"] if s["preset"] in TONES else None
    return out


def is_identity(r: dict) -> bool:
    return all(r.get(k) == DEFAULTS[k] for k in PARAMS) and not r.get("color") and not r.get("polish") \
        and not r.get("tone")


def has_space(r: dict) -> bool:
    """Reverb or a colour (phone, radio, ...): line effects, not for a reference voice."""
    return bool(r.get("color")) or float(r.get("reverb") or 0) > 0


def fx_hash(spec: dict | None) -> str | None:
    """Fingerprint of what the effect does (None = no effect)."""
    s = normalise_spec(spec)
    if s is None:
        return None
    r = resolve(s)
    if is_identity(r):
        return None
    key = {k: r[k] for k in sorted(r) if not (k == "space" and not r.get("reverb"))}
    return hashlib.sha1(json.dumps({"v": FX_VERSION, **key}, sort_keys=True).encode()).hexdigest()[:16]


def listing() -> list[dict]:
    """Presets for the UI / API."""
    return [{"id": k, "kind": kind, "label": label, "description": desc, "values": resolve({"preset": k})}
            for k, (kind, label, desc, _v) in PRESETS.items()]


# ------------------------------------------------------------------ io
def load(path: str | Path, max_seconds: float | None = None) -> np.ndarray:
    import soundfile as sf
    try:
        y, s = sf.read(str(path), dtype="float32", always_2d=True)
    except Exception:  # noqa: BLE001  (m4a / mp3: decode with ffmpeg)
        y, s = _ffmpeg_decode(path), SR
        y = y[:, None]
    y = y.mean(axis=1)
    if s != SR:
        from math import gcd
        from scipy.signal import resample_poly
        g = gcd(int(s), SR)
        y = resample_poly(y.astype(np.float64), SR // g, int(s) // g).astype(np.float32)
    if max_seconds:
        y = y[: int(max_seconds * SR)]
    return np.ascontiguousarray(y, dtype=np.float32)


def save(path: str | Path, y: np.ndarray, peak_dbfs: float | None = PEAK_DBFS) -> None:
    import soundfile as sf
    y = np.nan_to_num(np.asarray(y, dtype=np.float64))
    p = float(np.max(np.abs(y))) if len(y) else 0.0
    if peak_dbfs is not None and p > 1e-9:
        y = y * (10 ** (peak_dbfs / 20) / p)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.clip(y, -1, 1).astype(np.float32), SR, subtype="PCM_16")


def _ffmpeg() -> str:
    exe = shutil.which("ffmpeg") or next((p for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg")
                                          if os.path.exists(p)), None)
    if not exe:
        raise FxError("ffmpeg is not installed (./setup.sh brew)")
    return exe


def _ffmpeg_decode(path) -> np.ndarray:
    r = subprocess.run([_ffmpeg(), "-v", "error", "-nostdin", "-i", str(path), "-ac", "1", "-ar", str(SR),
                        "-f", "f32le", "-"], capture_output=True, check=False)
    if r.returncode != 0:
        raise FxError(f"cannot read {Path(path).name}: {r.stderr.decode(errors='replace')[-200:]}")
    return np.frombuffer(r.stdout, dtype="<f4").astype(np.float32)


def ffmpeg_chain(y: np.ndarray, chain: str | None) -> np.ndarray:
    """Run raw float samples through an ffmpeg audio filter chain (48 kHz mono in and out, same length or more)."""
    if not chain:
        return y
    r = subprocess.run([_ffmpeg(), "-v", "error", "-nostdin", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "-",
                        "-af", chain, "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
                       input=np.ascontiguousarray(y, dtype="<f4").tobytes(), capture_output=True, check=False)
    if r.returncode != 0:
        raise FxError(f"ffmpeg filter failed: {r.stderr.decode(errors='replace')[-300:]}")
    return np.frombuffer(r.stdout, dtype="<f4").astype(np.float32)


# ------------------------------------------------------------------ reshape
def _warp_freq(env: np.ndarray, ratio: float) -> np.ndarray:
    """Move every spectral-envelope feature at f to f * ratio (linear 0..sr/2 grid)."""
    K = env.shape[1]
    src = np.clip(np.arange(K) / ratio, 0, K - 1)
    lo = np.floor(src).astype(int)
    hi = np.minimum(lo + 1, K - 1)
    fr = (src - lo)[None, :]
    return env[:, lo] * (1 - fr) + env[:, hi] * fr


def world_reshape(y: np.ndarray, pitch_st=0.0, formant=1.0, breath=0.0, range_factor=1.0) -> np.ndarray:
    try:
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            import pyworld as pw
    except ImportError:
        raise FxError("Breath needs pyworld: run ./setup.sh app")
    x = y.astype(np.float64)
    f0, t = pw.harvest(x, SR, f0_floor=60.0, f0_ceil=500.0, frame_period=5.0)
    sp = pw.cheaptrick(x, f0, t, SR)
    ap = pw.d4c(x, f0, t, SR)
    v = f0 > 0
    if range_factor != 1.0 and v.any():
        lf = np.log(f0[v])
        m = lf.mean()
        f0[v] = np.exp(m + range_factor * (lf - m))
    f0 = f0 * (2 ** (pitch_st / 12.0))
    if abs(formant - 1.0) > 1e-6:
        sp = _warp_freq(sp, formant)
    if breath > 0:
        K = ap.shape[1]
        f = np.arange(K) * (SR / 2) / (K - 1)
        w = np.clip((f - 800.0) / 2200.0, 0, 1)[None, :] * breath
        ap = np.clip(ap + w * (1 - ap), 0.0, 1.0)
    out = pw.synthesize(np.ascontiguousarray(f0), np.ascontiguousarray(sp), np.ascontiguousarray(ap), SR,
                        frame_period=5.0)
    out = out[: len(y)]
    if len(out) < len(y):
        out = np.pad(out, (0, len(y) - len(out)))
    return out.astype(np.float32)


def praat_reshape(y: np.ndarray, pitch_st=0.0, formant=1.0, range_factor=1.0) -> np.ndarray:
    """Praat 'Change gender' (PSOLA): pitch median set explicitly, formant ratio independent, duration kept."""
    try:
        import parselmouth
        from parselmouth.praat import call, run
    except ImportError:
        raise FxError("Voice tweaks need praat-parselmouth: run ./setup.sh app")
    snd = parselmouth.Sound(y.astype(np.float64), sampling_frequency=SR)
    new_med = 0.0
    if pitch_st:
        med = call(snd.to_pitch(pitch_floor=60, pitch_ceiling=500), "Get quantile", 0, 0, 0.5, "Hertz")
        if med and math.isfinite(med):
            new_med = med * 2 ** (pitch_st / 12.0)
    with _PRAAT_LOCK:  # PSOLA jitters unvoiced pulses with Praat's random generator: seed it (deterministic)
        run("random_initializeWithSeedUnsafelyButPredictably (20261215)")
        try:
            out = call(snd, "Change gender", 60, 500, formant, new_med, range_factor, 1.0)
        except parselmouth.PraatError as e:
            raise FxError(f"voice reshape failed: {str(e).splitlines()[0]}")
        finally:
            run("random_initializeSafelyAndUnpredictably ()")
    o = np.asarray(out.values[0], dtype=np.float32)[: len(y)]
    if len(o) < len(y):
        o = np.pad(o, (0, len(y) - len(o)))
    return o


MIN_RESHAPE_S = 0.1   # Praat / WORLD need a few pitch periods: shorter clips are passed through unchanged


def reshape(y: np.ndarray, r: dict) -> np.ndarray:
    pitch, size, rng, breath = r["pitch"], r["size"], r["range"], r["breath"]
    if not (pitch or size or rng != 1.0 or breath) or len(y) < int(MIN_RESHAPE_S * SR):
        return y
    formant = 1.0 - size / 100.0   # + size = bigger = formants down
    if breath > 0:
        return world_reshape(y, pitch, formant, breath, rng)
    return praat_reshape(y, pitch, formant, rng)


# ------------------------------------------------------------------ reverb
def make_ir(kind: str, wet: float, seed: int = 0) -> np.ndarray:
    """Direct spike (gain 1) + wet * (early reflections + diffuse tail). The reverberant part is calibrated on a
    speech-shaped probe, so `wet` is the wet/dry RMS ratio on voice (0.25 = -12 dB). Seeded: deterministic."""
    from scipy.signal import butter, fftconvolve, sosfilt
    s = IR_SPECS[kind]
    rng = np.random.default_rng(seed)
    L = int(SR * (max(s["rt_lo"], s["rt_hi"]) * 1.1 + s["pre"] / 1000 + 0.05))
    rev = np.zeros(L)
    for ms, g in s["er"]:
        i = int((s["pre"] + ms) * SR / 1000)
        if i < L:
            rev[i] += g * rng.choice([-1, 1]) * 0.15
    t0 = int(s["pre"] * SR / 1000)
    n = L - t0
    t = np.arange(n) / SR
    noise = rng.standard_normal(n)
    lo = sosfilt(butter(4, 1500, "low", fs=SR, output="sos"), noise)
    hi = sosfilt(butter(4, 1500, "high", fs=SR, output="sos"), noise)
    tail = lo * np.exp(-6.9078 * t / s["rt_lo"]) + hi * np.exp(-6.9078 * t / s["rt_hi"])
    tail *= np.clip(t / 0.02, 0, 1)
    tail = sosfilt(butter(2, s["lp"], "low", fs=SR, output="sos"), tail)
    tail /= np.sqrt(np.sum(tail ** 2)) + 1e-12
    rev[t0:] += tail
    pr = rng.standard_normal(SR * 2)
    Pf = np.fft.rfft(pr)
    fq = np.fft.rfftfreq(len(pr), 1 / SR)
    pr = np.fft.irfft(Pf / (np.maximum(fq, 400.0) / 400.0) * (fq > 80), len(pr))
    wr = fftconvolve(pr, rev)[: len(pr)]
    rev *= np.sqrt(np.mean(pr[SR // 2:] ** 2)) / (np.sqrt(np.mean(wr[SR // 2:] ** 2)) + 1e-12)
    ir = wet * rev
    ir[0] += 1.0
    return ir


def reverb(y: np.ndarray, kind: str, wet: float) -> np.ndarray:
    """Convolve with the IR; the line gets a short tail (IR_SPECS tail), faded out."""
    from scipy.signal import fftconvolve
    s = IR_SPECS[kind]
    tail = int(s["tail"] * SR)
    out = fftconvolve(y.astype(np.float64), make_ir(kind, wet))[: len(y) + tail]
    if tail:
        fade = np.linspace(1.0, 0.0, tail) ** 2
        out[len(y):] *= fade[: len(out) - len(y)]
    return out.astype(np.float32)


# ------------------------------------------------------------------ the chain
def tone_chain(r: dict) -> str:
    parts = [HP]
    if r.get("tone"):
        parts.append(TONES[r["tone"]])
    w = r["warmth"]
    if w:
        parts.append(f"bass=g={w:.2f}:f=180:w=0.7,equalizer=f=3000:t=q:w=1.2:g={-w / 3:.2f}")
    b = r["brightness"]
    if b:
        parts.append(f"equalizer=f=4000:t=q:w=1:g={b:.2f},treble=g={b * 0.6:.2f}:f=9000")
    if r.get("polish"):
        parts.append(POLISH)
    c = r["compress"]
    if c:
        parts.append(f"acompressor=threshold={-14 - 12 * c:.1f}dB:ratio={1.5 + 3.5 * c:.2f}:attack=8:release=150:"
                     f"makeup={1 + 3 * c:.2f}")
    if r.get("color"):
        parts.append(COLOR_CHAINS[r["color"]][0])
    return ",".join(parts)


def process(y: np.ndarray, spec: dict | None) -> np.ndarray:
    """Samples (48 kHz mono float) through the whole chain (not peak-normalised)."""
    r = resolve(spec)
    if is_identity(r) or not len(y):
        return y
    y = reshape(y, r)
    n = len(y)
    y = ffmpeg_chain(y, tone_chain(r))[:n]
    if len(y) < n:  # resampling filters (phone) may drop the last few samples: keep the length exact
        y = np.pad(y, (0, n - len(y)))
    if r["reverb"] > 0:
        y = reverb(y, r["space"], r["reverb"])
    post = ",".join(x for x in ((COLOR_CHAINS[r["color"]][1] if r.get("color") else None),
                                (IR_SPECS[r["space"]]["post"] if r["reverb"] > 0 else None)) if x)
    if post:
        m = len(y)
        y = ffmpeg_chain(y, post)[:m]
    return y


def apply(src: str | Path, dest: str | Path, spec: dict | None, max_seconds: float | None = None) -> dict:
    """src audio -> dest (48 kHz mono PCM16, peak -3 dBFS). Written via a temp file, then renamed."""
    y = load(src, max_seconds)
    out = process(y, spec)
    dest = Path(dest)
    tmp = dest.with_name(f".{dest.stem}.{os.getpid()}.fx.tmp.wav")
    try:
        save(tmp, out)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
    return {"seconds_in": round(len(y) / SR, 3), "seconds_out": round(len(out) / SR, 3), "fx_hash": fx_hash(spec)}


def main(argv=None) -> int:
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("src", nargs="?")
    ap.add_argument("dest", nargs="?")
    ap.add_argument("--preset")
    ap.add_argument("--params", default="{}", help="JSON mapping, e.g. '{\"pitch\": -1.5, \"reverb\": 0.2}'")
    ap.add_argument("--seconds", type=float, default=None, help="only the first N seconds")
    ap.add_argument("--list", action="store_true", help="print the presets and parameter ranges")
    a = ap.parse_args(argv)
    if a.list:
        print(json.dumps({"presets": listing(), "params": PARAMS, "spaces": SPACES, "colors": COLORS}, indent=1))
        return 0
    if not a.src or not a.dest:
        ap.error("src and dest are required")
    try:
        info = apply(a.src, a.dest, {"preset": a.preset, "params": json.loads(a.params)}, a.seconds)
    except (FxError, json.JSONDecodeError) as e:
        print(f"ERROR {e}", file=sys.stderr)
        return 1
    print("OK", json.dumps(info))
    return 0


if __name__ == "__main__":
    sys.exit(main())
