"""Test media for My sounds, generated with ffmpeg at test time (no audio file is ever committed).

The signal: 0.15 s of silence, a 0.3 s 660 Hz sine burst, 0.15 s of silence (0.6 s in all).
"""
from __future__ import annotations

import functools
import shutil
import subprocess
from pathlib import Path

import numpy as np

FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
BURST = "aevalsrc='if(between(t,0.15,0.45),0.5*sin(2*PI*660*t),0)':s={sr}:d={d}"
STEREO = "aevalsrc='if(between(t,0.15,0.45),0.5*sin(2*PI*660*t),0)|if(between(t,0.15,0.45),0.3*sin(2*PI*330*t),0)':s={sr}:d={d}"

# kind -> (file name, codec args, needs encoder, video?)
FORMATS = {
    "wav_s16": ("a.wav", ["-c:a", "pcm_s16le"], "pcm_s16le", False),
    "wav_s24": ("a.wav", ["-c:a", "pcm_s24le"], "pcm_s24le", False),
    "wav_f32": ("a.wav", ["-c:a", "pcm_f32le"], "pcm_f32le", False),
    "wav_u8": ("a.wav", ["-c:a", "pcm_u8"], "pcm_u8", False),
    "w64": ("a.w64", ["-c:a", "pcm_s16le"], "pcm_s16le", False),
    "aiff": ("a.aiff", ["-c:a", "pcm_s16be"], "pcm_s16be", False),
    "flac": ("a.flac", ["-c:a", "flac"], "flac", False),
    "mp3": ("a.mp3", ["-c:a", "libmp3lame", "-b:a", "128k"], "libmp3lame", False),
    "m4a_aac": ("a.m4a", ["-c:a", "aac", "-b:a", "128k"], "aac", False),
    "m4a_alac": ("voice_memo.m4a", ["-c:a", "alac"], "alac", False),
    "ogg_opus": ("PTT-20261215-WA0001.opus", ["-c:a", "libopus", "-b:a", "32k", "-f", "ogg"], "libopus", False),
    "webm_opus": ("a.webm", ["-c:a", "libopus"], "libopus", False),
    "ogg_vorbis": ("a.ogg", ["-c:a", "vorbis", "-strict", "-2", "-ac", "2"], "vorbis", False),
    "caf": ("a.caf", ["-c:a", "pcm_s16le"], "pcm_s16le", False),
    "wma": ("a.wma", ["-c:a", "wmav2", "-b:a", "64k"], "wmav2", False),
    "au": ("a.au", ["-c:a", "pcm_mulaw"], "pcm_mulaw", False),
    "3gp": ("a.3gp", ["-c:a", "aac", "-b:a", "32k"], "aac", False),
    "amr": ("a.amr", ["-c:a", "libopencore_amrnb", "-ar", "8000", "-b:a", "12.2k"], "libopencore_amrnb", False),
    "mp4_video": ("IMG_1234.mp4", ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"], "libx264",
                  True),
    "mov_video": ("clip.mov", ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest"], "libx264",
                  True),
    "mkv": ("a.mkv", ["-c:a", "flac"], "flac", False),
}


@functools.lru_cache(maxsize=1)
def encoders() -> str:
    try:
        return subprocess.run([FFMPEG, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    except OSError:
        return ""


def have_encoder(name: str) -> bool:
    return f" {name} " in encoders()


def make_media(tmp: Path, kind: str, sr: int = 44100, d: float = 0.6, stereo: bool = False) -> Path:
    name, args, enc, video = FORMATS[kind]
    out = Path(tmp) / kind / name
    out.parent.mkdir(parents=True, exist_ok=True)
    src = (STEREO if stereo else BURST).format(sr=sr, d=d)
    cmd = [FFMPEG, "-hide_banner", "-v", "error", "-y", "-f", "lavfi", "-i", src]
    if video:
        cmd += ["-f", "lavfi", "-i", f"color=c=blue:s=64x64:d={d}:r=10"]
        cmd += ["-map", "1:v", "-map", "0:a"]
    cmd += args + [str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"cannot make {kind}: {r.stderr[-300:]}")
    return out


def tone_wav(path: Path, seconds=0.6, sr=48000, freq=660.0, amp=0.5, pad=0.15, noise=0.0, seed=1) -> Path:
    """A burst with `pad` s of silence (or noise) around it, written with soundfile (16-bit)."""
    import soundfile as sf
    n = int(seconds * sr)
    t = np.arange(n) / sr
    a = np.zeros(n, np.float32)
    on = (t >= pad) & (t < seconds - pad)
    a[on] = (amp * np.sin(2 * np.pi * freq * t[on])).astype(np.float32)
    if noise:
        a += (np.random.default_rng(seed).standard_normal(n) * noise).astype(np.float32)
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), a, sr, subtype="PCM_16")
    return Path(path)


# ------------------------------------------------------------------ a data root with a library (real engine)
CODE = Path(__file__).resolve().parents[1]


def lib_root(tmp: Path) -> Path:
    """A data root whose characters / presets / locations / directions / roster are the checkout's (symlinked,
    read-only use) and whose sounds/ is empty."""
    root = Path(tmp) / "libroot"
    root.mkdir(parents=True, exist_ok=True)
    for sub in ("characters", "presets", "locations", "directions", "roster", "props"):
        if (CODE / sub).exists() and not (root / sub).exists():
            (root / sub).symlink_to(CODE / sub, target_is_directory=True)
    for sub in ("episodes", "jobs/tmp", "sounds"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    return root


def add_sound(root: Path, sid: str, a=None, category: str = "hit", origin: dict | None = None, sr: int = 48000,
              **extra) -> dict:
    """Put a sound straight into the library (files/<id>.wav + index entry), as a save would."""
    from engine import soundlib as S
    if a is None:
        n = int(0.3 * sr)
        t = np.arange(n) / sr
        a = (0.5 * np.sin(2 * np.pi * 660 * t) * np.exp(-t * 8)).astype(np.float32)
    d = S.lib_dir(root)
    S.write_wav24(d / "files" / f"{sid}.wav", a, sr)
    S.write_wav24(d / "source" / f"{sid}.wav", a, sr)
    m = S.measure(a, sr)
    e = {"id": sid, "name": extra.pop("name", sid.replace("-", " ").capitalize()), "category": category,
         "tags": extra.pop("tags", []), "genres": [], "description": extra.pop("description", ""),
         "has_voice": False, "file": f"files/{sid}.wav", "source": f"source/{sid}.wav", "sample_rate": sr, **m,
         "sha256": S.file_sha(d / "files" / f"{sid}.wav"), "content_sha": f"c-{sid}",
         "created": S.now_iso(), "updated": S.now_iso(),
         "origin": dict({"kind": "own", "how": "upload", "rights": {"override": False, "note": None, "date": None}},
                        **(origin or {})),
         "ai_catalog": True, "gain_db": 0.0, "edit": dict(S.EDIT_DEFAULTS)}
    e.update(extra)
    with S.locked(root):
        doc = S.load_index(root)
        doc["sounds"][sid] = e
        S.write_index(root, doc)
    return S.get(sid, root)
