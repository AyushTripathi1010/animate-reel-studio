"""Audio: voice loading, voice effects, beep censoring, synthesized sfx and music beds, mixing.

Everything is generated in code (numpy), loaded from user-uploaded files, or taken from My sounds
(engine/soundlib.py: `sound: <id>`); sounds marked copied are never mixed in (they become cues). No copied music.
"""
import math
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np

from . import SR

TAU = 2 * math.pi
FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
INSTRUMENTS = ["pluck", "piano", "pad", "drone", "pulse", "none"]
SFX_TYPES = ["tone", "slide", "thud", "whoosh", "noise", "riser", "chord", "heartbeat", "beep", "bell", "glitch",
             "wind", "sub-drop", "hit", "buzz", "file"]
AUDIO_EXTS = (".wav", ".m4a", ".mp3", ".aac", ".flac", ".ogg")


class AudioError(ValueError):
    pass


# ------------------------------------------------------------------ legacy synth building blocks
def env(n, k=6): return np.exp(-np.linspace(0, k, n))


def tone(f, d, k=6, v=.3):
    n = int(d * SR); return (np.sin(TAU * f * np.arange(n) / SR) * env(n, k) * v).astype(np.float32)


def whoosh(d=.35, v=.35):
    n = int(d * SR); a = np.random.default_rng(1).standard_normal(n).astype(np.float32)
    a = np.convolve(a, np.ones(25) / 25, "same"); return (a * np.sin(np.linspace(0, math.pi, n)) * v * 3).astype(np.float32)


def thud(v=.7, f0=140, f1=40, d=.4, k=5):
    n = int(d * SR); f = np.linspace(f0, f1, n)
    return (np.sin(TAU * np.cumsum(f) / SR) * env(n, k) * v).astype(np.float32)


def slide(f0, f1, d, v=.22):
    n = int(d * SR); f = np.linspace(f0, f1, n)
    return (np.sin(TAU * np.cumsum(f) / SR) * v).astype(np.float32)


def buzz(f0, f1, d, v=.4, flutter=26.0, seed=3):
    """Stage 0b (comic body sounds: a burp, a fart): a soft-clipped saw sweep with a flutter, faded in and out."""
    n = int(d * SR)
    f = np.linspace(f0, f1, n)
    ph = np.cumsum(f) / SR
    saw = 2.0 * (ph % 1.0) - 1.0
    k = np.arange(n) / SR
    fl = .62 + .38 * np.sin(TAU * flutter * k + seed) * (1 + .3 * np.sin(TAU * 3.1 * k))
    a = np.tanh(saw * 2.2) * fl * v
    return _fade(a.astype(np.float32), min(.04, d / 4))


def _noise(d, seed=2, smooth=25):
    n = int(d * SR)
    a = np.random.default_rng(seed).standard_normal(n).astype(np.float32)
    if smooth > 1:
        a = np.convolve(a, np.ones(int(smooth)) / int(smooth), "same").astype(np.float32)
    return a


def synth(r, base_dir=None):
    """Synthesize one sfx recipe dict -> float32 mono array at SR."""
    if "parts" in r:
        parts = [(float(p.get("at", 0)), synth(p, base_dir)) for p in r["parts"]]
        n = max((int(at * SR) + len(a) for at, a in parts), default=1)
        out = np.zeros(n, np.float32)
        for at, a in parts:
            i = int(at * SR); out[i:i + len(a)] += a
        return out * float(r.get("gain", 1.0))
    ty = r.get("type", "tone")
    v = r.get("vol")
    if ty == "tone":
        return tone(float(r.get("freq", 880)), float(r.get("dur", .2)), float(r.get("decay", 6)), .3 if v is None else float(v))
    if ty == "beep":
        n = int(float(r.get("dur", .3)) * SR)
        a = np.sin(TAU * float(r.get("freq", 1000)) * np.arange(n) / SR) * (.3 if v is None else float(v))
        return _fade(a.astype(np.float32), .005)
    if ty == "buzz":
        return buzz(float(r.get("f0", 120)), float(r.get("f1", 80)), float(r.get("dur", .4)), .4 if v is None else float(v),
                    float(r.get("flutter", 26.0)), int(r.get("seed", 3)))
    if ty == "slide":
        return slide(float(r.get("f0", 300)), float(r.get("f1", 900)), float(r.get("dur", .25)), .22 if v is None else float(v))
    if ty == "thud":
        return thud(.7 if v is None else float(v), float(r.get("f0", 140)), float(r.get("f1", 40)), float(r.get("dur", .4)), float(r.get("decay", 5)))
    if ty == "whoosh":
        return whoosh(float(r.get("dur", .35)), .35 if v is None else float(v))
    if ty in ("noise", "hit"):
        d = float(r.get("dur", .15 if ty == "hit" else .5))
        a = _noise(d, int(r.get("seed", 2)), int(r.get("smooth", 4 if ty == "hit" else 25)))
        return (a * env(len(a), float(r.get("decay", 12 if ty == "hit" else 4))) * (.5 if v is None else float(v)) * 2).astype(np.float32)
    if ty == "riser":
        d = float(r.get("dur", 1.5)); n = int(d * SR)
        f = np.linspace(float(r.get("f0", 200)), float(r.get("f1", 1200)), n)
        ramp = np.linspace(0, 1, n) ** 2
        a = (np.sin(TAU * np.cumsum(f) / SR) * .6 + _noise(d, 3, 8)[:n] * .8) * ramp
        return (a * (.25 if v is None else float(v))).astype(np.float32)
    if ty == "chord":
        d = float(r.get("dur", 1.0))
        fs = r.get("freqs", [220, 277, 330])
        a = sum(tone(float(f), d, float(r.get("decay", 3)), 1.0) for f in fs) / max(len(fs), 1)
        return (a * (.3 if v is None else float(v))).astype(np.float32)
    if ty == "heartbeat":
        vol = .6 if v is None else float(v)
        a = np.zeros(int(.6 * SR), np.float32)
        b1 = thud(vol, 90, 35, .22, 6); b2 = thud(vol * .7, 80, 30, .2, 6)
        a[:len(b1)] += b1; i = int(.22 * SR); a[i:i + len(b2)] += b2
        return a
    if ty == "bell":
        d = float(r.get("dur", 2.0)); f = float(r.get("freq", 440))
        a = sum(tone(f * m, d, float(r.get("decay", 4)) * (1 + m * .3), w) for m, w in ((1, 1), (2.76, .5), (5.4, .25), (8.9, .12)))
        return (a * (.25 if v is None else float(v))).astype(np.float32)
    if ty == "glitch":
        d = float(r.get("dur", .3)); n = int(d * SR)
        rng = np.random.default_rng(int(r.get("seed", 4)))
        a = np.sign(np.sin(TAU * np.cumsum(rng.choice([200, 400, 800, 1600], n)) / SR)) * (rng.random(n) > .3)
        return (a * (.15 if v is None else float(v)) * env(n, 2)).astype(np.float32)
    if ty == "wind":
        d = float(r.get("dur", 3.0)); a = _noise(d, 6, 200)
        lfo = .6 + .4 * np.sin(np.linspace(0, d * 2, len(a)))
        return _fade((a * lfo * 6 * (.3 if v is None else float(v))).astype(np.float32), .3)
    if ty == "sub-drop":
        return (slide(float(r.get("f0", 110)), float(r.get("f1", 28)), float(r.get("dur", 1.2)), 1.0) *
                env(int(float(r.get("dur", 1.2)) * SR), 2) * (.6 if v is None else float(v))).astype(np.float32)
    if ty == "file":
        a = load_any(resolve_asset(r.get("path"), base_dir))
        return (a * float(r.get("vol", 1.0))).astype(np.float32)
    raise AudioError(f"unknown sfx type '{ty}'")


def _fade(a, secs):
    n = min(len(a) // 2, int(secs * SR))
    if n > 0:
        r = np.linspace(0, 1, n, dtype=np.float32)
        a = a.copy(); a[:n] *= r; a[-n:] *= r[::-1]
    return a


def resolve_asset(path, bases=None, root=None):
    """User-uploaded files only. `path` is relative (e.g. music/bed.mp3, sfx/boom.wav) and is looked up in
    `bases` (assets/user/<episode_id>/, the episode folder) and then the project root / assets/.
    Absolute paths, '..' and anything resolving outside those folders are refused."""
    from . import ROOT
    if not path:
        raise AudioError("file sfx/music without a path")
    p = Path(str(path))
    if p.is_absolute() or ".." in p.parts:
        raise AudioError(f"unsafe asset path {path!r} (use a relative path like music/bed.mp3)")
    if bases is None or isinstance(bases, (str, Path)):
        bases = [bases] if bases else []
    r = Path(root or ROOT)
    import os
    data_roots = {r.resolve()} | ({Path(os.environ["REEL_STUDIO_ROOT"]).resolve()}
                                  if os.environ.get("REEL_STUDIO_ROOT") else set())
    private = [d / sub for d in data_roots for sub in ("sounds", "jobs")]
    for base in list(bases) + [r, r / "assets"]:
        if base is None:
            continue
        base = Path(base).resolve()
        q = (base / p).resolve()
        try:
            q.relative_to(base)
        except ValueError:
            raise AudioError(f"unsafe asset path {path!r}")
        if any((q == d or d in q.parents) and not (base == d or d in base.parents) for d in private):
            raise AudioError(f"asset path {path!r}: My sounds are used with `sound: <id>`, not `file:`")
        if q.is_file():
            return q
    raise AudioError(f"asset file not found: {path}")


# ------------------------------------------------------------------ loading voices
def _ffmpeg_to_wav(src, dst):
    r = subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(src), "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le",
                        str(dst)], capture_output=True, text=True)
    if r.returncode != 0:
        raise AudioError(f"cannot read audio {Path(src).name}: {r.stderr.strip()[:200]}")


def _read_wav16(p):
    with wave.open(str(p)) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        r = w.getframerate()
    return np.interp(np.arange(int(len(a) * SR / r)) * r / SR, np.arange(len(a)), a).astype(np.float32)


def load_any(path, tmpdir=None):
    """Any audio file -> float32 mono at SR (via ffmpeg, falls back to soundfile)."""
    import tempfile
    path = Path(path)
    with tempfile.TemporaryDirectory(prefix="reel_a_", dir=tmpdir) as td:
        dst = Path(td) / "a.wav"
        try:
            _ffmpeg_to_wav(path, dst)
            return _read_wav16(dst)
        except (AudioError, FileNotFoundError, OSError):
            try:
                import soundfile as sf
                a, r = sf.read(str(path), dtype="float32", always_2d=True)
                a = a.mean(axis=1)
                if r != SR:
                    a = np.interp(np.arange(int(len(a) * SR / r)) * r / SR, np.arange(len(a)), a).astype(np.float32)
                return a.astype(np.float32)
            except Exception as e:
                raise AudioError(f"cannot read audio {path.name}: {e}")


def find_line_audio(audio_dir, line_id):
    for ext in AUDIO_EXTS:
        p = Path(audio_dir) / f"{line_id}{ext}"
        if p.exists():
            return p
    return None


def load_line(path, line_id="", threshold=.02, tmpdir=None):
    """Load a recorded line: trim silence and normalise to 0.8 peak. The trim threshold is .02 (like part1)
    for normal takes and 10 % of the peak for quiet ones (a converted whisper), so their soft start and end
    are kept; only a take under SILENT_PEAK (-54 dBFS) counts as silent."""
    if Path(path).stat().st_size == 0:
        raise AudioError(f"line {line_id}: audio file {Path(path).name} is empty. Record it again.")
    a = load_any(path, tmpdir)
    peak = float(np.abs(a).max()) if len(a) else 0.0
    if peak < SILENT_PEAK:
        raise AudioError(f"line {line_id}: audio file {Path(path).name} is silent. Record it again.")
    idx = np.where(np.abs(a) > min(threshold, 0.1 * peak))[0]
    a = a[idx[0]:idx[-1] + 1]
    return a / (np.abs(a).max() + 1e-6) * 0.8


SILENT_PEAK = 0.002


# ------------------------------------------------------------------ voice effects
def speaker_echo(a):
    e = a.copy(); e[int(.12 * SR):] += .5 * a[:-int(.12 * SR)]; return np.clip(e * 1.2, -1, 1)


def phone_voice(a):
    n = len(a)
    spec = np.fft.rfft(a)
    f = np.fft.rfftfreq(n, 1 / SR)
    spec[(f < 300) | (f > 3400)] = 0
    b = np.fft.irfft(spec, n).astype(np.float32)
    b = np.tanh(b * 2.5)
    return (b / (np.abs(b).max() + 1e-6) * .8).astype(np.float32)


def reverb(a):
    out = np.concatenate([a, np.zeros(int(.6 * SR), np.float32)])
    for dl, g in ((.043, .5), (.071, .4), (.113, .3), (.167, .22), (.233, .15), (.311, .1)):
        i = int(dl * SR); out[i:i + len(a)] += a * g
    return (out / (np.abs(out).max() + 1e-6) * .8).astype(np.float32)


def robot_voice(a):
    t = np.arange(len(a)) / SR
    b = a * (.5 + .5 * np.sin(TAU * 55 * t))
    b = np.round(b * 24) / 24
    return (b / (np.abs(b).max() + 1e-6) * .8).astype(np.float32)


VOICE_FX = {"speaker-echo": speaker_echo, "phone-voice": phone_voice, "reverb": reverb, "robot-voice": robot_voice}


def apply_beeps(a, ranges, freq=1000.0, vol=.5, fade=.005):
    """Replace [start, end) second ranges of `a` with a 1 kHz beep (tiny fades). Returns a copy."""
    out = a.copy()
    nf = int(fade * SR)
    for s, e in ranges:
        i0, i1 = max(0, int(s * SR)), min(len(out), int(e * SR))
        if i1 - i0 < 2:
            continue
        n = i1 - i0
        w = np.ones(n, np.float32)
        k = min(nf, n // 2)
        if k > 0:
            r = np.linspace(0, 1, k, dtype=np.float32); w[:k] = r; w[-k:] = r[::-1]
        b = (np.sin(TAU * freq * np.arange(n) / SR) * vol).astype(np.float32)
        out[i0:i1] = out[i0:i1] * (1 - w) + b * w
    return out


# ------------------------------------------------------------------ music beds
def music_bed(cfg, total, muted, base_dir=None):
    """cfg: preset music block. muted(t)->bool says if music is off at time t. Returns float32 array."""
    n = int(total * SR) + SR
    out = np.zeros(n, np.float32)
    if not cfg or cfg.get("instrument", "pluck") == "none" and not cfg.get("file"):
        return out

    def put(a, t):
        i = int(t * SR); m = min(len(a), n - i)
        if m > 0: out[i:i + m] += a[:m]

    vol = float(cfg.get("volume", .09))
    if cfg.get("file"):
        a = load_any(resolve_asset(cfg["file"], base_dir))
        if len(a):
            reps = int(math.ceil(n / len(a)))
            out[:] = np.tile(a, reps)[:n] * vol
        return out * _mask(muted, n)
    inst = cfg.get("instrument", "pluck")
    step = float(cfg.get("step", .5))
    notes = [float(f) for f in cfg.get("notes", [220])] or [220.0]
    nd = float(cfg.get("note_seconds", .3))
    dec = float(cfg.get("decay", 7))
    if inst == "pluck":
        for k in range(int(total / step)):
            if not muted(k * step):
                put(tone(notes[k % len(notes)], nd, dec, vol), k * step)
        return out
    if inst == "piano":
        for k in range(int(total / step)):
            if not muted(k * step):
                f = notes[k % len(notes)]
                a = tone(f, nd, dec, vol) + tone(2 * f, nd, dec * 1.5, vol * .35) + tone(3 * f, nd, dec * 2, vol * .15)
                put(a, k * step)
        return out
    if inst == "pulse":
        for k in range(int(total / step)):
            if not muted(k * step):
                f = notes[k % len(notes)]
                put(tone(f, min(nd, step), dec * 2, vol), k * step)
                if k % 2 == 0:
                    put(thud(vol * 2.2, 90, 40, .18, 7), k * step)
        return out
    t = np.arange(n) / SR
    if inst == "pad":
        bar = step * 4
        for b in range(int(total / bar) + 1):
            chord = [notes[(b * 2 + j * 2) % len(notes)] for j in range(3)]
            m = int(bar * 1.3 * SR)
            tt = np.arange(m) / SR
            e = np.minimum(1, tt / (bar * .4)) * np.minimum(1, (bar * 1.3 - tt) / (bar * .4))
            a = sum(np.sin(TAU * f * tt) + .5 * np.sin(TAU * f * 1.004 * tt) for f in chord) / 4.5
            put((a * e * vol).astype(np.float32), b * bar)
    elif inst == "drone":
        root = notes[0] / 2
        lfo = .7 + .3 * np.sin(TAU * .15 * t)
        out += ((np.sin(TAU * root * t) + .6 * np.sin(TAU * root * 1.5 * t) + .3 * np.sin(TAU * root * 2.01 * t))
                * lfo * vol / 1.9).astype(np.float32)
    return out * _mask(muted, n)


def _mask(muted, n):
    hop = int(.05 * SR)
    pts = np.array([0.0 if muted(i / SR) else 1.0 for i in range(0, n, hop)], np.float32)
    m = np.interp(np.arange(n), np.arange(len(pts)) * hop, pts).astype(np.float32)
    return m


# ------------------------------------------------------------------ mixing
class Mix:
    def __init__(self, total):
        self.total = total
        self.a = np.zeros(int(total * SR) + SR, np.float32)

    def put(self, a, t, g=1.0):
        i = int(t * SR)
        if i < 0:
            a = a[-i:]; i = 0
        n = min(len(a), len(self.a) - i)
        if n > 0:
            self.a[i:i + n] += a[:n] * g

    def finish(self, drive=1.1):
        return np.tanh(self.a[:int(self.total * SR)] * drive)


def write_wav(path, a):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((a * 32000).astype(np.int16).tobytes())


# ------------------------------------------------------------------ line styles and final loudness
WAV_SCALE = 32000 / 32768          # write_wav stores a * 32000: full scale of the file is a = 32768 / 32000


def style_line(a, cfg):
    """Per-style level of one (0.8-peak normalised) line. cfg = preset styles[<style>]:
    gain: linear factor (whisper ~0.55 keeps whispers quieter than normal lines);
    limit: soft-limiter drive (0 = off). The peak stays where it is but quieter parts come up, so loud lines
    sound denser and louder without clipping."""
    cfg = cfg if isinstance(cfg, dict) else {}
    out = np.asarray(a, np.float32)
    drive = float(cfg.get("limit") or 0)
    if drive > 0 and len(out):
        c = float(np.abs(out).max())
        if c > 1e-6:
            out = (c * np.tanh(drive * out / c) / math.tanh(drive)).astype(np.float32)
    g = float(cfg.get("gain", 1.0))
    if g != 1.0:
        out = (out * g).astype(np.float32)
    return out


def measure_loudness(a):
    """-> {"i": integrated loudness LUFS (0.1 LU steps), "lra": loudness range LU} of float audio `a` as write_wav
    will store it (ffmpeg ebur128, EBU R128 / ITU BS.1770). Silence gives i = -inf (or about -70)."""
    import re as _re
    x = (np.asarray(a, np.float32) * WAV_SCALE).astype("<f4")
    if len(x) < SR // 2:                      # gating needs >= 400 ms; pad short clips with silence
        x = np.concatenate([x, np.zeros(SR // 2 - len(x) + 1, "<f4")])
    r = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "-",
                        "-af", "ebur128=framelog=quiet", "-f", "null", "-"], input=x.tobytes(), capture_output=True)
    err = r.stderr.decode(errors="replace")
    summ = err[err.rfind("Summary:"):] if "Summary:" in err else ""
    mi = _re.search(r"\bI:\s+(-?[\d.]+|-?inf)\s+LUFS", summ)
    if r.returncode != 0 or not mi:
        raise AudioError(f"loudness analysis failed: {err.strip()[-300:]}")
    ml = _re.search(r"\bLRA:\s+(-?[\d.]+)\s+LU", summ)
    return {"i": float(mi.group(1)), "lra": float(ml.group(1)) if ml else 0.0}


def true_peak(a, over=4):
    """True peak (linear, file scale) of `a` by `over`-times FFT oversampling (BS.1770 style estimate)."""
    x = np.asarray(a, np.float64) * WAV_SCALE
    if not len(x):
        return 0.0
    return float(np.abs(_oversample(x, over)).max())


def _fft_size(n):
    """Smallest 2^a * 3^b * 5^c >= n (fast FFT length)."""
    best = 1 << max(0, int(n - 1).bit_length())
    p5 = 1
    while p5 < best:
        p35 = p5
        while p35 < best:
            v = p35
            while v < n:
                v *= 2
            best = min(best, v)
            p35 *= 3
        p5 *= 5
    return best


def _oversample(x, over):
    """Band-limited (FFT) `over`-times upsampling; zero padding at the end avoids wrap-around ringing."""
    n = len(x)
    m = _fft_size(n + min(n, 1024))
    X = np.fft.rfft(x, m)
    return np.fft.irfft(X, m * over)[:n * over] * over


def _tp_limit(x, ceiling, attack=.005, release=.08, over=4, want_gain=False):
    """Look-ahead true-peak limiter: gain <= ceiling / oversampled peak around every sample, smooth attack,
    exponential release. x is in file scale. Returns (limited x, min gain), plus the per-sample gain curve
    when want_gain (G11: the same curve is applied to every stem so the stems still sum to the mix)."""
    n = len(x)
    env = np.abs(_oversample(x, over)).reshape(n, over).max(axis=1)
    need = np.minimum(1.0, ceiling / np.maximum(env, 1e-12))
    if need.min() >= 1.0:
        return (x, 1.0, np.ones(n)) if want_gain else (x, 1.0)
    w = max(1, int(attack * SR))
    # min over +-w, then a moving average of width w: every peak sample keeps gain <= need
    pad = np.concatenate([np.ones(w), need, np.ones(w)])
    from numpy.lib.stride_tricks import sliding_window_view
    gmin = sliding_window_view(pad, 2 * w + 1).min(axis=1)
    cs = np.concatenate([[0.0], np.cumsum(np.concatenate([np.ones(w // 2), gmin, np.ones(w - w // 2)]))])
    g = (cs[w:w + n] - cs[:n]) / w
    g = np.minimum(g, gmin)
    # release: gain may rise only slowly (per 64-sample block), never above what the peaks need
    blk = 64
    nb = (n + blk - 1) // blk
    bmin = np.concatenate([g, np.ones(nb * blk - n)]).reshape(nb, blk).min(axis=1)
    alpha = 1 - math.exp(-blk / (release * SR))
    rel = np.empty(nb)
    cur = 1.0
    for k in range(nb):
        cur = min(bmin[k], cur + (1 - cur) * alpha)
        rel[k] = cur
    g = np.minimum(g, np.interp(np.arange(n), np.arange(nb) * blk + blk / 2, rel))
    if want_gain:
        return x * g, float(g.min()), g
    return x * g, float(g.min())


def normalize_loudness(a, lufs=-14.0, true_peak_db=-1.5, max_gain_db=20.0, want_gain=False):
    """Final-mix loudness: one linear gain to `lufs` integrated (EBU R128), then a look-ahead true-peak limiter so
    the peak stays <= `true_peak_db` dBTP. Dynamics between lines (whisper vs shout) are kept: it is one gain for the
    whole mix, plus limiting of the few peaks that would go over. Returns (audio, info). want_gain: info["_gain"] is
    the per-sample linear gain that was applied (float32), for stems (G11)."""
    a = np.asarray(a, np.float32)
    m = measure_loudness(a)
    tp_in = true_peak(a)
    info = {"input_i": m["i"], "input_tp": round(20 * math.log10(max(tp_in, 1e-12)), 2), "target_i": float(lufs),
            "target_tp": float(true_peak_db), "gain_db": 0.0, "limited_db": 0.0}
    if not np.isfinite(m["i"]) or m["i"] <= -70:
        info.update(output_i=m["i"], output_tp=info["input_tp"])
        if want_gain:
            info["_gain"] = np.ones(len(a), np.float32)
        return a, info
    ceiling = 10 ** (float(true_peak_db) / 20)
    x0 = a.astype(np.float64) * WAV_SCALE
    gain_db = min(float(lufs) - m["i"], float(max_gain_db))
    out, gmin, got = x0, 1.0, m["i"]
    gc = None                                   # the limiter's gain curve (want_gain)
    for _ in range(3):                          # limiting lowers the loudness a little: correct and redo
        g = 10 ** (gain_db / 20)
        if tp_in * g <= ceiling:                # no peak goes over: plain linear gain
            out, gmin, got = x0 * g, 1.0, m["i"] + gain_db
            gc = None
            break
        if want_gain:
            out, gmin, gc = _tp_limit(x0 * g, ceiling, want_gain=True)
        else:
            out, gmin = _tp_limit(x0 * g, ceiling)
        got = measure_loudness(out / WAV_SCALE)["i"]
        if not np.isfinite(got) or abs(got - float(lufs)) < .15 or gain_db >= max_gain_db:
            break
        gain_db = min(gain_db + (float(lufs) - got), float(max_gain_db))
    tp = float(np.abs(_oversample(out, 4)).max())
    safety = 1.0
    if tp > ceiling:                            # safety: never over the ceiling
        safety = ceiling / tp
        out = out * safety
        got += 20 * math.log10(ceiling / tp)
        tp = ceiling
    y = (out / WAV_SCALE).astype(np.float32)
    if want_gain:
        g = 10 ** (gain_db / 20) * safety
        info["_gain"] = (np.full(len(a), g) if gc is None else gc * g).astype(np.float32)
    info.update(gain_db=round(gain_db, 2), limited_db=round(-20 * math.log10(max(gmin, 1e-9)), 2),
                output_i=round(got, 1), output_tp=round(20 * math.log10(max(tp, 1e-12)), 2))
    return y, info
