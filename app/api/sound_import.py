"""Safe decoding of uploaded sounds (docs/SOUND_LIBRARY_SPEC.md section 3).

Any audio or video format ffmpeg can read goes in; only 48 kHz mono 16-bit PCM decoded by ffmpeg comes out. Nothing
from the file is executed or kept: the upload is streamed to jobs/tmp/sndimp_<rand>/in.bin, probed with ffprobe and
decoded with ffmpeg (argv lists, never a shell), both with `-protocol_whitelist file,pipe` (no network), a demuxer
whitelist (no playlists, concat lists, image or device demuxers), a decoder whitelist, timeouts, a CPU and file-size
rlimit, and `-nostdin`. The original file name is text only, never a path.
"""
from __future__ import annotations

import hashlib
import json
import os
import resource
import shutil
import subprocess
import unicodedata
from pathlib import Path, PurePosixPath

from . import config
from .safety import UnsafeError

FFMPEG = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"
ENV = {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin", "LC_ALL": "C"}
SR = 48000
WL = ",".join(config.SOUND_DEMUXERS)
DECODERS = ",".join(config.SOUND_DECODERS)


class SoundImportError(UnsafeError):
    """A plain-English reason why one file could not be imported."""


def clean_name(name: str | None) -> str:
    """The original file name as text: the last path part, control characters removed, at most 120 chars."""
    s = str(name or "").replace("\\", "/")
    s = PurePosixPath(s).name if s else ""
    s = "".join(ch for ch in unicodedata.normalize("NFC", s) if unicodedata.category(ch)[0] != "C")
    s = s.strip().strip(".") or "sound"
    return s[:120]


def _limits(cpu_s: int, fsize: int):
    def fn():
        os.setsid()
        try:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 5))
        except (ValueError, OSError):
            pass
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (fsize, fsize))
        except (ValueError, OSError):
            pass
    return fn


def run(cmd: list[str], cwd: Path, timeout: float) -> subprocess.CompletedProcess:
    """Run ffmpeg / ffprobe safely: argv list, no shell, no stdin, minimal env, rlimits, timeout (kills the group)."""
    assert isinstance(cmd, list) and "-protocol_whitelist" in cmd and "-format_whitelist" in cmd
    p = subprocess.Popen(cmd, cwd=str(cwd), env=dict(ENV), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, preexec_fn=_limits(config.SOUND_DECODE_CPU_S,
                                                                   config.SOUND_DECODE_FSIZE))
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, 9)
        except OSError:
            p.kill()
        p.communicate()
        raise SoundImportError("The sound in this file could not be decoded (it took too long).")
    return subprocess.CompletedProcess(cmd, p.returncode, out.decode(errors="replace"), err.decode(errors="replace"))


def _last_line(err: str) -> str:
    lines = [ln.strip() for ln in (err or "").splitlines() if ln.strip()]
    return (lines[-1] if lines else "unknown error")[:200]


def probe(path: Path, work: Path) -> dict:
    """-> {demux, format_name, duration, audio: stream dict, has_video}. Raises SoundImportError."""
    cmd = [FFPROBE, "-hide_banner", "-v", "error", "-protocol_whitelist", "file,pipe", "-format_whitelist", WL,
           "-show_entries", "format=format_name,duration,size:stream=index,codec_type,codec_name,sample_rate,"
           "channels,duration", "-of", "json", path.name]
    try:
        r = run(cmd, work, config.SOUND_PROBE_TIMEOUT_S)
    except FileNotFoundError:
        raise SoundImportError("ffprobe is not installed (see the Setup card).")
    try:
        d = json.loads(r.stdout or "{}")
    except ValueError:
        d = {}
    fmt = (d.get("format") or {}).get("format_name") if isinstance(d, dict) else None
    if r.returncode != 0 or not fmt:
        guess = _guess_kind(path)
        raise SoundImportError(f"Reel Studio cannot read this file as sound or video (it looks like {guess}).")
    demux = fmt.split(",")[0]
    if demux not in config.SOUND_DEMUXERS:
        raise SoundImportError(f"Reel Studio cannot read this file as sound or video (it looks like {fmt}).")
    streams = [s for s in d.get("streams") or [] if isinstance(s, dict)]
    aud = [s for s in streams if s.get("codec_type") == "audio"]
    if not aud:
        raise SoundImportError("This file has no sound in it (a video without an audio track?).")
    a = aud[0]
    dur = _f((d.get("format") or {}).get("duration")) or _f(a.get("duration"))
    if dur is None:
        raise SoundImportError("Reel Studio cannot tell how long this file is, so it cannot read it safely.")
    if dur > config.SOUND_MAX_INPUT_S:
        h, m = int(dur // 3600), int(dur % 3600 // 60)
        raise SoundImportError(f"This file is {h} h {m} min long. Cut it to under "
                               f"{config.SOUND_MAX_INPUT_S // 3600} hours first.")
    if a.get("codec_name") and a["codec_name"] not in config.SOUND_DECODERS:
        raise SoundImportError(f"The sound in this file could not be decoded (codec {a['codec_name']} is not "
                               "allowed).")
    return {"demux": demux, "format_name": fmt, "duration": float(dur), "audio": a,
            "has_video": any(s.get("codec_type") == "video" for s in streams)}


def _f(v):
    try:
        x = float(v)
        return x if x == x and x >= 0 else None
    except (TypeError, ValueError):
        return None


def _guess_kind(path: Path) -> str:
    try:
        head = path.read_bytes()[:16]
    except OSError:
        return "unknown"
    for magic, kind in ((b"\x89PNG", "a PNG image"), (b"\xff\xd8\xff", "a JPEG image"), (b"%PDF", "a PDF"),
                        (b"PK\x03\x04", "a zip"), (b"GIF8", "a GIF image"), (b"#EXTM3U", "a playlist"),
                        (b"ffconcat", "a concat list")):
        if head.startswith(magic):
            return kind
    try:
        head.decode("utf-8")
        return "text"
    except UnicodeDecodeError:
        return "unknown"


def fmt_time(x: float) -> str:
    """12.0 -> "12.0 s", 72.5 -> "1:12.5" (how the owner types Start at). Two decimals when one would round a
    value the owner typed (8.38 -> "8.38 s", so it never looks equal to an 8.4 s sound)."""
    x = max(0.0, float(x))
    nd = 1 if abs(round(x, 1) - x) < 0.005 else 2
    if x < 60:
        return f"{x:.{nd}f} s"
    m, sec = divmod(x, 60)
    return f"{int(m)}:{sec:0{3 + nd}.{nd}f}"


def decode(path: Path, info: dict, work: Path, offset: float = 0.0) -> Path:
    """Decode the first audio stream to work/out.part.wav (48 kHz mono s16), at most SOUND_DECODE_WINDOW_S."""
    out = work / "out.part.wav"
    ss = ["-ss", f"{max(0.0, float(offset)):.3f}"] if offset and offset > 0 else []
    cmd = [FFMPEG, "-nostdin", "-hide_banner", "-v", "error", "-protocol_whitelist", "file,pipe",
           "-format_whitelist", WL, "-codec_whitelist", DECODERS, "-max_streams", "32",
           *ss, "-t", str(config.SOUND_DECODE_WINDOW_S), "-f", info["demux"], "-i", path.name,
           "-map", f"0:{int(info['audio']['index'])}", "-vn", "-sn", "-dn", "-map_metadata", "-1",
           "-map_chapters", "-1", "-ac", "1", "-ar", str(SR), "-c:a", "pcm_s16le",
           "-fs", str(config.SOUND_DECODE_FSIZE), "-f", "wav", "-y", out.name]
    try:
        r = run(cmd, work, config.SOUND_DECODE_TIMEOUT_S)
    except FileNotFoundError:
        raise SoundImportError("ffmpeg is not installed (see the Setup card).")
    if r.returncode != 0 or not out.exists() or out.stat().st_size < 100:
        out.unlink(missing_ok=True)
        raise SoundImportError(f"The sound in this file could not be decoded ({_last_line(r.stderr)}).")
    return out


def read_decoded(path: Path):
    """The decoded WAV -> (float32 mono, sr, int16 bytes for the content hash)."""
    import numpy as np
    import soundfile as sf
    data, sr = sf.read(str(path), dtype="int16", always_2d=True)
    pcm = data[:, 0].copy()
    return (pcm.astype(np.float32) / 32768.0), sr, pcm.tobytes()


def import_file(src: Path, work: Path, original_name: str, offset: float = 0.0) -> dict:
    """Probe + decode one file that already sits in `work` (as in.bin or an extracted zip entry).
    -> {audio (float32 48 kHz), content_sha, original_name, original_format, duration, sample_rate_in, channels_in,
        peak_dbfs, clipped_fraction, warnings}. Raises SoundImportError."""
    import numpy as np
    from engine import soundlib
    src = Path(src)
    if not src.exists() or src.stat().st_size == 0:
        raise SoundImportError("This file is empty.")
    w = Path(work)
    if src.parent.resolve() != w.resolve():         # probe / decode always run inside the work dir on a fixed name
        tmp = w / "in.bin"
        shutil.copyfile(src, tmp)
        src = tmp
    info = probe(src, w)
    off = max(0.0, float(offset or 0))
    if off > 0 and info.get("duration") and off >= float(info["duration"]) - 0.01:
        raise SoundImportError(f"Start at {fmt_time(off)} is after the end of this sound "
                               f"({fmt_time(float(info['duration']))}). Set Start at to an earlier time, or 0:00.")
    out = decode(src, info, w, offset)
    try:
        a, sr, raw = read_decoded(out)
    finally:
        out.unlink(missing_ok=True)
    if sr != SR:
        raise SoundImportError("The sound in this file could not be decoded (wrong output rate).")
    dur = len(a) / SR
    if dur < config.SOUND_MIN_S:
        if off > 0:
            raise SoundImportError(f"Only {dur:.2f} s of sound is left after Start at {fmt_time(off)} (the sound is "
                                   f"{fmt_time(float(info.get('duration') or 0))} long). Set Start at earlier.")
        raise SoundImportError(f"The sound is shorter than {config.SOUND_MIN_S:g} s.")
    peak = float(np.abs(a).max()) if len(a) else 0.0
    if peak < 10 ** (-54 / 20):
        raise SoundImportError("The sound is silent. Check the volume or the microphone.")
    warns = []
    clipped = float((np.abs(a) >= 32767 / 32768).mean()) if len(a) else 0.0
    if clipped > 0.001:
        warns.append("clipped")
    if peak < 10 ** (-30 / 20):
        warns.append("quiet")
    if info["duration"] - float(offset or 0) > config.SOUND_DECODE_WINDOW_S + 0.5:
        warns.append("long_input")
    if info["has_video"]:
        warns.append("video_audio")
    au = info["audio"]
    fmt = f"{info['format_name'].split(',')[0]} ({au.get('codec_name')}, {au.get('sample_rate')} Hz, " \
          f"{au.get('channels')} ch)"
    return {"audio": a, "content_sha": hashlib.sha256(raw).hexdigest(), "original_name": clean_name(original_name),
            "original_format": fmt, "duration": round(dur, 3), "input_duration": round(info["duration"], 3),
            "sample_rate_in": int(_f(au.get("sample_rate")) or 0), "channels_in": int(au.get("channels") or 0),
            "peak_dbfs": round(soundlib._db(peak), 2), "clipped_fraction": round(clipped, 5),
            "warnings": warns}
