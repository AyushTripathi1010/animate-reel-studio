"""Audio: voice loading, voice effects, beep censoring, synthesized sfx and music beds, mixing.

Everything is generated in code (numpy) or loaded from user-uploaded files. No copied music.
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
             "wind", "sub-drop", "hit", "file"]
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
    for base in list(bases) + [r, r / "assets"]:
        if base is None:
            continue
        base = Path(base).resolve()
        q = (base / p).resolve()
        try:
            q.relative_to(base)
        except ValueError:
            raise AudioError(f"unsafe asset path {path!r}")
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
    """Load a recorded line: trim silence (threshold .02 like part1) and normalise to 0.8 peak."""
    if Path(path).stat().st_size == 0:
        raise AudioError(f"line {line_id}: audio file {Path(path).name} is empty. Record it again.")
    a = load_any(path, tmpdir)
    idx = np.where(np.abs(a) > threshold)[0]
    if len(idx) == 0:
        raise AudioError(f"line {line_id}: audio file {Path(path).name} is silent. Record it again.")
    a = a[idx[0]:idx[-1] + 1]
    return a / (np.abs(a).max() + 1e-6) * 0.8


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
