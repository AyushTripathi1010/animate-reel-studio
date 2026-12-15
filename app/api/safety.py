"""Safe file handling: slugs, path containment, upload limits, zip extraction, audio normalisation."""
from __future__ import annotations

import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
import zipfile
from pathlib import Path, PurePosixPath

from . import config

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
LINE_ID_RE = re.compile(r"^\d{2,3}_[a-z0-9_]+$")
JUNK_PARTS = {"__MACOSX", ".DS_Store", "Thumbs.db"}


class UnsafeError(ValueError):
    """Raised for anything that looks unsafe or invalid; message is user readable."""


def check_slug(value: str, what: str = "id") -> str:
    if not isinstance(value, str) or not SLUG_RE.match(value):
        raise UnsafeError(f"Invalid {what} '{value}'. Use lowercase letters, digits, '_' or '-' (max 64), "
                          "starting with a letter or digit.")
    return value


def check_line_id(value: str) -> str:
    if not isinstance(value, str) or not LINE_ID_RE.match(value) or len(value) > 80:
        raise UnsafeError(f"Invalid line id '{value}'. Expected like 01_bunty.")
    return value


def slugify(text: str, fallback: str = "item") -> str:
    s = re.sub(r"[^a-z0-9_-]+", "_", (text or "").lower()).strip("_-")[:64]
    return s if s and SLUG_RE.match(s) else fallback


def safe_join(base: Path, *parts: str) -> Path:
    """Join and make sure the result stays inside base (after resolving symlinks and '..')."""
    base_r = Path(base).resolve()
    p = base_r.joinpath(*parts).resolve()
    if p != base_r and base_r not in p.parents:
        raise UnsafeError("Path escapes its folder")
    return p


def is_inside(base: Path, p: Path) -> bool:
    try:
        Path(p).resolve().relative_to(Path(base).resolve())
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------- uploads
class TooLarge(UnsafeError):
    pass


async def save_upload(upload, dest: Path, limit: int) -> Path:
    """Stream a Starlette UploadFile to dest, aborting once it exceeds limit bytes."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    total = 0
    try:
        with open(dest, "wb") as f:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > limit:
                    raise TooLarge(f"File is too large (limit {limit // config.MB} MB)")
                f.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    if total == 0:
        dest.unlink(missing_ok=True)
        raise UnsafeError("Uploaded file is empty")
    return dest


def upload_ext(filename: str | None, allowed: set[str]) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext not in allowed:
        raise UnsafeError(f"File type '{ext or '?'}' not allowed. Use: {', '.join(sorted(allowed))}")
    return ext


def tmpdir(prefix: str = "up_") -> Path:
    config.settings.tmp.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=config.settings.tmp))


# ---------------------------------------------------------------- zips
def check_zip(zpath: Path, allowed_exts: set[str], *, ignored_exts: set[str] = frozenset(),
              max_entries: int | None = None, max_total: int | None = None, ignore_unknown: bool = False,
              unique_names: bool = False) -> list[zipfile.ZipInfo]:
    """Validate every entry. Returns the file entries worth extracting (junk/ignored dropped).

    Rejects: absolute paths, drive letters, '..', backslash tricks, symlinks, too many entries,
    total uncompressed size over the limit, suspicious compression ratio, disallowed extensions.
    ignore_unknown: a disallowed extension is skipped instead of refusing the zip (reel pack v3; the path,
    symlink and size checks still run on every entry). unique_names: two entries whose names are equal after
    Unicode NFC + casefold refuse the zip (they would overwrite each other on a case-insensitive disk).
    """
    max_entries = max_entries or config.MAX_ZIP_ENTRIES
    max_total = max_total or config.MAX_ZIP_TOTAL
    try:
        zf = zipfile.ZipFile(zpath)
    except zipfile.BadZipFile:
        raise UnsafeError("Not a valid zip file")
    with zf:
        infos = zf.infolist()
        if len(infos) > max_entries:
            raise UnsafeError(f"Zip has too many entries ({len(infos)} > {max_entries})")
        total = 0
        keep = []
        folded: dict[str, str] = {}
        for info in infos:
            name = info.filename
            if "\\" in name or name.startswith("/") or re.match(r"^[A-Za-z]:", name) or "\x00" in name:
                raise UnsafeError(f"Unsafe path in zip: {name!r}")
            parts = PurePosixPath(name).parts
            if any(p == ".." for p in parts):
                raise UnsafeError(f"Unsafe path in zip: {name!r}")
            mode = (info.external_attr >> 16) & 0xFFFF
            if stat.S_ISLNK(mode):
                raise UnsafeError(f"Symlinks are not allowed in zip: {name!r}")
            if info.flag_bits & 0x1:
                raise UnsafeError("Encrypted zips are not supported")
            total += info.file_size
            if total > max_total:
                raise UnsafeError(f"Zip is too big when unpacked (limit {max_total // config.MB} MB)")
            if info.compress_size and info.file_size / max(info.compress_size, 1) > config.MAX_ZIP_RATIO \
                    and info.file_size > 10 * config.MB:
                raise UnsafeError(f"Suspicious compression ratio for {name!r}")
            if unique_names:
                key = unicodedata.normalize("NFC", name.rstrip("/")).casefold()
                if key in folded and folded[key] != name:
                    raise UnsafeError(f"Two files in the zip differ only in upper/lower case: {folded[key]!r}, "
                                      f"{name!r}")
                folded[key] = name
            if info.is_dir():
                continue
            if any(p in JUNK_PARTS or p.startswith("._") for p in parts):
                continue
            ext = PurePosixPath(name).suffix.lower()
            if ext in ignored_exts:
                continue
            if ext not in allowed_exts and ignore_unknown:
                continue
            if ext not in allowed_exts:
                raise UnsafeError(f"File type not allowed in zip: {name!r} (allowed: {', '.join(sorted(allowed_exts))})")
            keep.append(info)
        return keep


def extract_zip(zpath: Path, dest: Path, allowed_exts: set[str], **kw) -> list[Path]:
    """check_zip then extract entries one by one (never zf.extractall), with a hard size cap while copying."""
    keep = check_zip(zpath, allowed_exts, **kw)
    dest = Path(dest).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    budget = kw.get("max_total") or config.MAX_ZIP_TOTAL
    with zipfile.ZipFile(zpath) as zf:
        for info in keep:
            target = safe_join(dest, *PurePosixPath(info.filename).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(info) as src, open(target, "wb") as dst:
                written = 0
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    budget -= len(chunk)
                    if written > info.file_size or budget < 0:  # header lied
                        raise UnsafeError("Zip entry is larger than declared")
                    dst.write(chunk)
            out.append(target)
    return out


# ---------------------------------------------------------------- audio
AUDIO_MAGIC = ((b"RIFF", 0, "wav"), (b"ID3", 0, "mp3"), (b"OggS", 0, "ogg"), (b"fLaC", 0, "flac"),
               (b"ftyp", 4, "mov"))


def sniff_audio(src: Path) -> str | None:
    """The ffmpeg demuxer for an audio file, from its first bytes (wav, mp3, ogg, flac, mov for m4a/mp4)."""
    try:
        with open(src, "rb") as f:
            head = f.read(16)
    except OSError:
        return None
    for magic, off, fmt in AUDIO_MAGIC:
        if head[off:off + len(magic)] == magic:
            if fmt == "wav" and head[8:12] != b"WAVE":
                return None
            return fmt
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0:
        return "mp3"
    return None


def normalise_audio(src: Path, dest: Path, sr: int = 44100, strict: bool = False) -> Path:
    """Any audio -> 44.1 kHz mono 16-bit WAV via ffmpeg. Raises UnsafeError if it cannot be decoded.
    strict (reel pack audio, R33): the demuxer is forced from the file's magic bytes (no format probing, no
    playlists / concat / image demuxers)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.stem + ".part.wav")
    fmt = []
    if strict:
        demux = sniff_audio(src)
        if demux is None:
            raise UnsafeError("Not an audio file this Studio reads (wav, mp3, m4a, ogg, flac)")
        fmt = ["-f", demux]
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", *fmt, "-i", str(src), "-vn", "-ac", "1", "-ar", str(sr),
           "-c:a", "pcm_s16le", "-f", "wav", str(part)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    except FileNotFoundError:
        raise UnsafeError("ffmpeg is not installed (see Setup page)")
    if r.returncode != 0 or not part.exists() or part.stat().st_size < 100:
        part.unlink(missing_ok=True)
        raise UnsafeError(f"Could not read this audio file: {(r.stderr or '').strip()[-300:]}")
    part.replace(dest)
    return dest


def audio_quality(path: Path) -> dict:
    """Quality report for a WAV: duration, peak, warnings list (silent / clipped / too short / too long)."""
    import numpy as np
    import soundfile as sf
    data, sr = sf.read(str(path), dtype="float32", always_2d=True)
    mono = data.mean(axis=1) if data.shape[1] > 1 else data[:, 0]
    n = len(mono)
    dur = n / sr if sr else 0.0
    peak = float(np.abs(mono).max()) if n else 0.0
    clip_frac = float((np.abs(mono) >= config.CLIP_LEVEL).sum() / n) if n else 0.0
    rms = float(np.sqrt((mono ** 2).mean())) if n else 0.0
    warnings = []
    if peak < config.SILENT_PEAK:
        warnings.append("silent")
    elif n and _mostly_noise(mono, sr):
        warnings.append("noisy")
    if clip_frac > config.CLIP_FRACTION:
        warnings.append("clipped")
    if dur < config.MIN_SECONDS:
        warnings.append("too_short")
    if dur > config.MAX_SECONDS:
        warnings.append("too_long")
    return {"duration": round(dur, 3), "peak": round(peak, 4), "rms": round(rms, 4),
            "clipped_fraction": round(clip_frac, 5), "sample_rate": sr, "warnings": warnings}


def _mostly_noise(mono, sr: int) -> bool:
    """True when the take is steady broadband noise with no speech in it: the level hardly changes over
    30 ms windows (speech always has pauses) and the spectrum is flat (a hiss / fan, not a voice or tone)."""
    import numpy as np
    win = max(1, int(sr * 0.03))
    nf = len(mono) // win
    if nf < 10:
        return False
    frames = mono[: nf * win].reshape(nf, win).astype("float64")
    db = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-12)
    if np.percentile(db, 90) - np.percentile(db, 10) >= config.NOISE_RANGE_DB:
        return False
    spec = np.abs(np.fft.rfft(frames * np.hanning(win), axis=1)) ** 2 + 1e-20
    flat = np.exp(np.log(spec).mean(axis=1)) / spec.mean(axis=1)
    return float(np.median(flat)) > config.NOISE_FLATNESS


WARNING_TEXT = {
    "silent": "Almost silent: this take has almost no sound. Record it again (if you used the mic, check that "
              "the browser may use it) or upload another file.",
    "clipped": "Too loud (clipped). Move back from the mic or speak softer.",
    "too_short": "Very short. Did the recording stop too early?",
    "too_long": "Very long for one line. Trim it or split the line.",
    "noisy": "Mostly noise. Record closer to the mic in a quieter room.",
}


def rmtree_quiet(p: Path):
    shutil.rmtree(p, ignore_errors=True)
