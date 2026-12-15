"""My sounds: the owner's sound library (docs/SOUND_LIBRARY_SPEC.md, docs/SOUNDS.md).

Pure engine code (numpy, scipy, soundfile, json): no app imports. The library lives under the DATA root:

    sounds/index.json          {"version": 1, "sounds": {id: entry}} (atomic writes, .bak kept, fcntl lock)
    sounds/files/<id>.wav      the sound as reels use it: 48 kHz mono 24-bit, edited and normalised
    sounds/source/<id>.wav     the decoded input before editing (48 kHz mono 16-bit), for re-editing
    sounds/trash/<id>-<unix>/  deleted sounds

It is user data (gitignored, never in packs). Episodes name a library sound with `sfx: [{sound: <id>, at, gain_db}]`.
Sounds copied from other people's media are kept out of videos (`bake: never`): the render lists them as timed cues
to add in the Instagram / YouTube editor, unless the owner noted that they have the rights.

Built-in engine sounds get virtual ids (never stored): `builtin.<genre>.<name>` (preset sfx recipes),
`builtin.synth.<type>` (synth types) and `builtin.ambience.<id>` (ambience beds, audition only).
"""
from __future__ import annotations

import contextlib
import copy
import difflib
import hashlib
import json
import math
import os
import re
import threading
import time
from pathlib import Path

import numpy as np

from . import ROOT, SR

LIB = "sounds"
INDEX_VERSION = 1
LIB_SR = 48000
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
TAG_RE = re.compile(r"^[a-z0-9][a-z0-9 -]{0,23}$")
RESERVED_WORDS = {"none", "auto", "off"}
BUILTIN_PREFIX = "builtin"
MAX_TAGS = 12

# Category profiles (spec 2.7). kind: one-shot (measured as the loudest 400 ms K-weighted block, "LUFS-M max") or
# bed (integrated LUFS). nature is a one-shot up to 8 s and a bed beyond.
# Calibration (S1, 2026-12-15): the built-in recipes measured with this meter (lufs_m_max at 48 kHz, before the
# master), LUFS-M max:
#   comedy: boom -15.4, slam -14.4, thud -17.5, boing -19.3, deflate -20.2, sad-trombone -18.7, swoosh-up -18.8,
#           whoosh -25.3, phone-ping -17.4, ring -25.6, ding -27.7
#   horror: boom -9.4, slam -12.8, thud -15.6, sting -18.5, heartbeat -21.8, whisper -20.3, creak -25.7, whoosh -27.8
#   drama:  slam -15.4, thud -18.9, sting -20.9
# The targets below put a library sound at 0 dB within 3 LU of the built-in sound of the same role (hit -14 vs
# slam / boom / thud, whoosh -22 vs swoosh-up / whoosh, comedy -19 vs boing / trombone, horror -19 vs sting /
# whisper, phone-ui -22 vs phone-ping / ring). The spec's first guesses (-12 / -16 / -14 ...) were 3-9 LU hotter
# than the engine's own sounds.
CATEGORIES = {
    "hit": {"label": "Hit / impact", "kind": "one-shot", "target": -14.0, "pre_ms": 3, "fade_out": 15,
            "max_s": 60, "has_voice": False},
    "whoosh": {"label": "Whoosh / swish", "kind": "one-shot", "target": -22.0, "pre_ms": 20, "fade_out": 30,
               "max_s": 60, "has_voice": False},
    "comedy": {"label": "Comedy", "kind": "one-shot", "target": -19.0, "pre_ms": 5, "fade_out": 30,
               "max_s": 60, "has_voice": False},
    "meme": {"label": "Meme", "kind": "one-shot", "target": -16.0, "pre_ms": 5, "fade_out": 30,
             "max_s": 60, "has_voice": True},
    "horror": {"label": "Horror", "kind": "one-shot", "target": -19.0, "pre_ms": 20, "fade_out": 200,
               "max_s": 60, "has_voice": False},
    "human": {"label": "Human (laugh, gasp ...)", "kind": "one-shot", "target": -18.0, "pre_ms": 30, "fade_out": 60,
              "max_s": 60, "has_voice": True},
    "ambience": {"label": "Ambience bed", "kind": "bed", "target": -30.0, "pre_ms": 50, "fade_out": 300,
                 "max_s": 600, "has_voice": False},
    "music": {"label": "Music", "kind": "bed", "target": -24.0, "pre_ms": 50, "fade_out": 300,
              "max_s": 600, "has_voice": False},
    "phone-ui": {"label": "Phone / UI", "kind": "one-shot", "target": -22.0, "pre_ms": 3, "fade_out": 15,
                 "max_s": 60, "has_voice": False},
    "nature": {"label": "Nature", "kind": "one-shot", "target": -22.0, "bed_target": -28.0, "pre_ms": 20,
               "fade_out": 100, "max_s": 600, "has_voice": False},
    "vehicle": {"label": "Vehicle", "kind": "one-shot", "target": -20.0, "pre_ms": 20, "fade_out": 100,
                "max_s": 60, "has_voice": False},
    "other": {"label": "Other", "kind": "one-shot", "target": -18.0, "pre_ms": 10, "fade_out": 30,
              "max_s": 60, "has_voice": False},
}
BED_OVER_S = 8.0          # any sound longer than this is measured as a bed (integrated loudness)

# Licences (spec 2.6, lab/sound_research/sources.md): bake yes = may go into monetized reels on both platforms.
LICENCES = {
    "cc0": {"label": "CC0 / public domain", "bake": "yes", "credit": False},
    "cc-by": {"label": "CC BY 3.0 / 4.0 (credit the author)", "bake": "yes", "credit": True},
    "pixabay": {"label": "Pixabay Content License", "bake": "yes", "credit": False},
    "mixkit": {"label": "Mixkit Free License", "bake": "yes", "credit": False},
    "sonniss-gdc": {"label": "Sonniss GDC bundle", "bake": "yes", "credit": False},
    "kenney": {"label": "Kenney (CC0)", "bake": "yes", "credit": False},
    "bigsoundbank": {"label": "BigSoundBank free", "bake": "yes", "credit": False},
    "zapsplat": {"label": "ZapSplat basic (credit ZapSplat)", "bake": "yes", "credit": True},
    "cc-by-nc": {"label": "CC BY-NC (non-commercial)", "bake": "never", "credit": False},
    "cc-by-sa": {"label": "CC BY-SA (share-alike)", "bake": "never", "credit": False},
    "sampling-plus": {"label": "Sampling+", "bake": "never", "credit": False},
    "bbc": {"label": "BBC Sound Effects (RemArc)", "bake": "never", "credit": False},
    "youtube-audio-library": {"label": "YouTube Audio Library", "bake": "never", "credit": False},
    "meta-sound-collection": {"label": "Meta Sound Collection", "bake": "never", "credit": False},
    "unknown": {"label": "I don't know", "bake": "never", "credit": False},
}
SOURCES = ["Freesound", "Pixabay", "Mixkit", "Sonniss GDC", "Kenney", "BigSoundBank", "ZapSplat", "Other"]
SOURCE_HOSTS = {"Freesound": "freesound.org", "Pixabay": "pixabay.com", "Mixkit": "mixkit.co",
                "Sonniss GDC": "sonniss.com", "Kenney": "kenney.nl", "BigSoundBank": "bigsoundbank.com",
                "ZapSplat": "zapsplat.com"}
COPIED_HOSTS = ("myinstants.com", "youtube.com", "youtu.be", "instagram.com", "bbcrewind.co.uk")
ORIGINS = {"own": "My own recording", "free-library": "Free sound library",
           "copied": "Copied from a video, film or someone's reel", "builtin": "Built-in (Reel Studio)"}
DENOISE = ("off", "light", "strong")
EDIT_DEFAULTS = {"start": 0.0, "end": None, "auto_trim": False, "fade_in_ms": None, "fade_out_ms": None,
                 "gain_db": 0.0, "denoise": "off", "use_cleaned": False, "normalise": True}


class SoundLibError(ValueError):
    pass


# ------------------------------------------------------------------ paths, index
def lib_dir(root=None) -> Path:
    return Path(root or ROOT) / LIB


def index_path(root=None) -> Path:
    return lib_dir(root) / "index.json"


_cache: dict = {}
_cache_lock = threading.RLock()


def _sig(p: Path):
    try:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def load_index(root=None) -> dict:
    """The whole index document {"version", "sounds"} (a fresh copy, safe to change and write back)."""
    return copy.deepcopy(_read(root))


def _read(root=None) -> dict:
    p = index_path(root)
    sig = _sig(p)
    key = str(p)
    with _cache_lock:
        hit = _cache.get(key)
        if hit and hit[0] == sig:
            return hit[1]
    doc = {"version": INDEX_VERSION, "sounds": {}}
    if sig is not None:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            d = None
        if d is None:                       # a torn / broken index: fall back to the last good copy
            try:
                d = json.loads(p.with_name("index.json.bak").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                d = None
        if isinstance(d, dict) and isinstance(d.get("sounds"), dict):
            good = {}
            for sid, e in d["sounds"].items():
                if isinstance(e, dict) and isinstance(sid, str) and ID_RE.match(sid) and not validate_entry(e):
                    good[sid] = e
            doc = {"version": int(d.get("version") or INDEX_VERSION), "sounds": good}
            for k, v in d.items():
                if k not in doc:
                    doc[k] = v
    with _cache_lock:
        _cache[key] = (sig, doc)
    return doc


def index(root=None) -> dict:
    """{id: entry} of My sounds (cached by the index file's mtime and size; treat as read-only)."""
    return _read(root)["sounds"]


def get(sid, root=None) -> dict | None:
    if not isinstance(sid, str):
        return None
    return index(root).get(sid)


@contextlib.contextmanager
def locked(root=None):
    """Exclusive lock over the library (API and CLI may both write)."""
    d = lib_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    import fcntl
    with open(d / ".lock", "a+") as f:
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)


def write_index(root, data: dict) -> None:
    """Atomic write (tmp + os.replace); the previous index is kept as index.json.bak. Unknown keys are kept.
    Call inside locked(root) when reading-then-writing."""
    d = lib_dir(root)
    d.mkdir(parents=True, exist_ok=True)
    p = d / "index.json"
    doc = {"version": INDEX_VERSION, "sounds": {}}
    doc.update({k: v for k, v in data.items() if k not in ("sounds", "version")})
    for sid, e in sorted((data.get("sounds") or {}).items()):
        e = dict(e)
        e["id"] = sid
        e["bake"] = bake_of(e)
        e["credit_required"] = credit_required(e)
        if e["bake"] == "never":
            e["ai_catalog"] = False
        doc["sounds"][sid] = e
    tmp = d / f".index.{os.getpid()}.{threading.get_ident()}.tmp"
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    if p.exists():
        try:
            bak = d / "index.json.bak"
            bak_tmp = d / f".bak.{os.getpid()}.tmp"
            bak_tmp.write_bytes(p.read_bytes())
            os.replace(bak_tmp, bak)
        except OSError:
            pass
    os.replace(tmp, p)
    with _cache_lock:
        _cache.pop(str(p), None)


def validate_entry(e: dict) -> list[str]:
    """Type checks of a stored entry (the reserved auto-pick fields only when present)."""
    errs = []
    if not isinstance(e.get("name"), str) or not e["name"].strip():
        errs.append("name")
    if e.get("category") not in CATEGORIES:
        errs.append("category")
    if not isinstance(e.get("file"), str):
        errs.append("file")
    if not isinstance(e.get("tags", []), list):
        errs.append("tags")
    if not isinstance(e.get("origin", {}), dict):
        errs.append("origin")
    for k, t in (("triggers", list), ("group", str), ("intensity", (int, float)), ("mood", (str, list)),
                 ("not_genres", list), ("loop", bool), ("tail_ms", (int, float))):
        if k in e and e[k] is not None and not isinstance(e[k], t):
            errs.append(k)
    return errs


def file_of(entry: dict, root=None) -> Path:
    p = (lib_dir(root) / str(entry.get("file") or "")).resolve()
    base = lib_dir(root).resolve()
    if base not in p.parents:
        raise SoundLibError(f"sound '{entry.get('id')}': bad file path")
    return p


# ------------------------------------------------------------------ origin / licence / bake
def bake_of(e: dict) -> str:
    """'yes' (may be mixed into videos) or 'never' (a cue for the phone editor). Derived, never taken from input."""
    o = e.get("origin") if isinstance(e.get("origin"), dict) else {}
    kind = o.get("kind") or ("builtin" if str(e.get("id", "")).startswith(BUILTIN_PREFIX) else "own")
    over = bool((o.get("rights") or {}).get("override")) and len(str((o.get("rights") or {}).get("note") or "")
                                                                  .strip()) >= 5
    if kind in ("builtin", "own"):
        return "yes"
    if kind == "free-library":
        lic = LICENCES.get(o.get("licence") or "unknown") or LICENCES["unknown"]
        return "yes" if lic["bake"] == "yes" or over else "never"
    return "yes" if over else "never"


def credit_required(e: dict) -> bool:
    o = e.get("origin") if isinstance(e.get("origin"), dict) else {}
    return o.get("kind") == "free-library" and bool((LICENCES.get(o.get("licence")) or {}).get("credit"))


def make_credit(name, author, url, licence) -> str | None:
    if licence == "cc-by":
        return f'"{name}" by {author or "unknown"} ({url or "no link"}), CC BY 4.0, edited'
    if licence == "zapsplat":
        return "Sound effects from zapsplat.com"
    return None


def credit_of(e: dict) -> str | None:
    if not credit_required(e):
        return None
    o = e.get("origin") or {}
    return (o.get("credit") or "").strip() or make_credit(e.get("name"), o.get("author"), o.get("url"),
                                                           o.get("licence"))


def url_warning(source_name, url) -> str | None:
    """Soft warning when a free-library URL looks copied or does not match the source (the app never fetches it)."""
    u = str(url or "").lower()
    if not u:
        return None
    if any(h in u for h in COPIED_HOSTS):
        return "This looks copied, not free-library. Mark it as copied?"
    host = SOURCE_HOSTS.get(source_name or "")
    if host and host not in u:
        return f"The link is not on {host}. Check the source."
    return None


# ------------------------------------------------------------------ ids
def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower().replace("_", "-")).strip("-")
    return s[:48].strip("-")


def reserved_ids(root=None) -> set[str]:
    from . import audio, presets
    out = set(RESERVED_WORDS) | set(audio.SFX_TYPES)
    for g in presets.list_presets(root or ROOT):
        try:
            out |= set((presets.load_preset(g, root or ROOT).get("sfx") or {}).keys())
        except Exception:  # noqa: BLE001
            pass
    return out


def id_problem(sid: str, root=None) -> str | None:
    if not isinstance(sid, str) or not ID_RE.match(sid):
        return "an id is 2-48 characters: a-z, 0-9 and '-'"
    if sid.startswith(BUILTIN_PREFIX) or sid in reserved_ids(root):
        return f"'{sid}' is the name of a built-in sound"
    return None


def make_id(name: str, root=None, taken=None) -> str:
    """A new kebab-case id from the name; -2, -3 ... on a clash; never a reserved name."""
    taken = set(taken if taken is not None else index(root))
    base = slug(name) or "sound"
    if len(base) < 2:
        base = f"sound-{base}"
    if base.startswith(BUILTIN_PREFIX) or base in reserved_ids(root):
        base = f"my-{base}"[:48]
    sid, k = base, 2
    while sid in taken:
        suf = f"-{k}"
        sid = base[:48 - len(suf)].rstrip("-") + suf
        k += 1
    return sid


# ------------------------------------------------------------------ built-in sounds
def is_builtin(sid) -> bool:
    return isinstance(sid, str) and (sid == BUILTIN_PREFIX or sid.startswith(BUILTIN_PREFIX + "."))


def _guess_builtin_category(name: str) -> str:
    n = name.lower()
    if n.startswith(("whoosh", "swoosh", "swish")) or "whoosh" in n:
        return "whoosh"
    if any(k in n for k in ("thud", "hit", "slam", "punch", "boom", "impact")):
        return "hit"
    if any(k in n for k in ("boing", "pop", "honk", "trombone", "deflate", "slide-down")):
        return "comedy"
    if any(k in n for k in ("heartbeat", "sting", "drone", "creak", "whisper", "thunder", "glitch")):
        return "horror"
    if any(k in n for k in ("beep", "ding", "ping", "ring", "click", "tick")):
        return "phone-ui"
    if any(k in n for k in ("wind", "rain")):
        return "nature"
    return "other"


_builtin_cache: dict = {}


def builtins(root=None) -> list[dict]:
    """Virtual entries for every built-in engine sound (read-only, always bake yes)."""
    from . import audio, presets, sound
    root = Path(root or ROOT)
    pdir = presets.preset_dir(root)
    sig = (str(root), tuple(sorted((p.name, p.stat().st_mtime_ns) for p in pdir.glob("*.yaml"))) if pdir.exists()
           else ())
    hit = _builtin_cache.get(str(root))
    if hit and hit[0] == sig:
        return hit[1]
    out = []
    for g in presets.list_presets(root):
        try:
            sfx = presets.load_preset(g, root).get("sfx") or {}
        except Exception:  # noqa: BLE001
            continue
        for name in sorted(sfx):
            out.append(_virtual(f"builtin.{g}.{name}", f"{name.replace('-', ' ').capitalize()} ({g})",
                                _guess_builtin_category(name), [g], [name, g]))
    for t in audio.SFX_TYPES:
        if t == "file":
            continue
        out.append(_virtual(f"builtin.synth.{t}", f"Synth {t}", _guess_builtin_category(t), [], [t, "synth"]))
    for a in sound.AMBIENCE:
        e = _virtual(f"builtin.ambience.{a}", f"Ambience: {a}", "ambience", [], [a, "ambience"])
        e["audition_only"] = True
        e["hint"] = f"used automatically by locations; per shot: sound: {{ambience: {a}}}"
        out.append(e)
    _builtin_cache[str(root)] = (sig, out)
    return out


def _virtual(sid, name, cat, genres, tags):
    return {"id": sid, "name": name, "category": cat, "tags": tags, "genres": genres, "description": "",
            "has_voice": False, "duration": None, "origin": {"kind": "builtin"}, "bake": "yes",
            "credit_required": False, "ai_catalog": False, "gain_db": 0.0, "builtin": True}


def builtin_recipe(sid, root=None) -> dict | None:
    """builtin.<genre>.<name> -> the preset recipe; builtin.synth.<t> -> {"type": t}; else None."""
    from . import audio, presets
    if not is_builtin(sid):
        return None
    parts = sid.split(".")
    if len(parts) != 3:
        return None
    _, g, name = parts
    if g == "synth":
        return {"type": name} if name in audio.SFX_TYPES and name != "file" else None
    if g == "ambience":
        return None
    try:
        r = (presets.load_preset(g, root or ROOT).get("sfx") or {}).get(name)
    except Exception:  # noqa: BLE001
        return None
    if r is None:
        return None
    r = copy.deepcopy(r)
    return {"type": "file", "path": r} if isinstance(r, str) else r


def builtin_exists(sid, root=None) -> bool:
    if not is_builtin(sid):
        return False
    parts = sid.split(".")
    if len(parts) == 3 and parts[1] == "ambience":
        from . import sound
        return parts[2] in sound.AMBIENCE
    return builtin_recipe(sid, root) is not None


def builtin_audio(sid, root=None, base_dir=None) -> np.ndarray:
    """A built-in sound rendered at engine.SR (ambience: 10 s)."""
    from . import audio, sound
    parts = sid.split(".")
    if len(parts) == 3 and parts[1] == "ambience" and parts[2] in sound.AMBIENCE:
        a = sound.ambience(parts[2], 10 * SR, "preview")
        L = sound.integrated(a)
        a = a * (10 ** ((-30 - L) / 20) if math.isfinite(L) else 0.0)
        return audio._fade(np.asarray(a, np.float32), .3)
    rec = builtin_recipe(sid, root)
    if rec is None:
        raise SoundLibError(f"unknown built-in sound '{sid}'")
    return audio.synth(rec, base_dir)


# ------------------------------------------------------------------ lookup helpers
def nearest(sid, root=None, n=3, with_builtins=True) -> list[str]:
    lib = index(root)
    cands = list(lib)
    names = {slug(e.get("name")): k for k, e in lib.items()}
    if with_builtins:
        cands += [b["id"] for b in builtins(root) if not b.get("audition_only")]
    s = str(sid or "").lower()
    out = difflib.get_close_matches(s, cands + list(names), n * 2, 0.5)
    res = []
    for x in out:
        x = names.get(x, x)
        if x not in res:
            res.append(x)
    return res[:n]


_clip_cache: dict = {}
_CLIP_MAX = 16


def clip(sid, root=None) -> np.ndarray:
    """files/<id>.wav at engine.SR (LRU of 16, keyed by the file's mtime and size)."""
    from . import audio
    e = get(sid, root)
    if e is None:
        raise SoundLibError(f"sound '{sid}' is not in My sounds")
    p = file_of(e, root)
    sig = _sig(p)
    if sig is None:
        raise SoundLibError(f"sound '{sid}': its file {e.get('file')} is missing")
    key = (str(p), sig)
    hit = _clip_cache.get(key)
    if hit is not None:
        _clip_cache[key] = _clip_cache.pop(key)
        return hit
    a = audio.load_any(p)
    _clip_cache[key] = a
    while len(_clip_cache) > _CLIP_MAX:
        _clip_cache.pop(next(iter(_clip_cache)))
    return a


def file_sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def episode_sounds(data) -> list[str]:
    """Library sound ids (not built-ins) that an episode's shots name with `sound:` (in order, unique)."""
    out = []
    for s in (data or {}).get("shots") or []:
        if not isinstance(s, dict):
            continue
        for x in s.get("sfx") or []:
            if isinstance(x, dict):
                sid = x.get("sound")
                if isinstance(sid, str) and not is_builtin(sid) and sid not in out:
                    out.append(sid)
    return out


def sounds_sha(episode, root=None) -> str | None:
    """Hash of {id: (sha256, bake)} of the library sounds an episode uses; None when it uses none (so renders of
    reels without library sounds keep their old fingerprint)."""
    ids = episode_sounds(episode)
    if not ids:
        return None
    lib = index(root)
    blob = {sid: [(lib.get(sid) or {}).get("sha256"), bake_of(lib[sid]) if sid in lib else None] for sid in ids}
    return hashlib.sha256(json.dumps(blob, sort_keys=True).encode()).hexdigest()[:16]


# ------------------------------------------------------------------ the engine side: one shot sfx entry
def sfx_audio(e: dict, R: dict):
    """Audio of one shot sfx entry -> (clip | None, info). info: {"g": linear gain, "label", "sound"?, "cue"?,
    "credit"?, "sha256"?}. clip None means the sound is a cue (bake: never) and is not mixed in."""
    from . import audio
    from .render import _recipe
    preset = R["preset"]
    root = R.get("root") or ROOT
    g = float(e.get("gain", 1.0))
    try:
        gdb = float(e.get("gain_db") or 0.0)
    except (TypeError, ValueError):
        gdb = 0.0
    g *= 10 ** (gdb / 20)
    sid = e.get("sound")
    name = e.get("name")
    if sid is None and name and not e.get("file") and e.get("type") is None \
            and name not in (preset.get("sfx") or {}) and name not in audio.SFX_TYPES and get(name, root):
        sid = name                          # `name: <library id>` (the schema warns: write `sound:`)
    if sid is None:
        return audio.synth(_recipe(e, preset), R["bases"]), {"g": g, "label": name or e.get("file")}
    sid = str(sid)
    if is_builtin(sid):
        rec = builtin_recipe(sid, root)
        if rec is None:
            raise audio.AudioError(f"sfx sound '{sid}' is not a built-in sound (nearest: "
                                   f"{', '.join(nearest(sid, root)) or '-'})")
        for k, v in e.items():
            if k not in ("sound", "name", "at", "repeat", "every", "gain", "gain_db", "file", "snap"):
                rec[k] = v
        return audio.synth(rec, R["bases"]), {"g": g, "label": sid, "sound": sid}
    ent = get(sid, root)
    if ent is None:
        raise audio.AudioError(f"sound '{sid}' is not in My sounds (nearest: {', '.join(nearest(sid, root)) or '-'})")
    info = {"g": g, "label": ent.get("name") or sid, "sound": sid, "sha256": ent.get("sha256"),
            "bake": bake_of(ent), "category": ent.get("category"), "duration": ent.get("duration")}
    if info["bake"] == "never":
        o = ent.get("origin") or {}
        info["cue"] = {"sound": sid, "name": ent.get("name") or sid, "category": ent.get("category"),
                       "origin": o.get("kind"), "copied_from": o.get("copied_from") or o.get("source_name"),
                       "duration": float(ent.get("duration") or 0.5), "gain_db": round(gdb, 2)}
        return None, info
    try:
        a = clip(sid, root)
    except SoundLibError as ex:
        raise audio.AudioError(str(ex))
    p = file_of(ent, root)
    try:
        real = file_sha(p)
    except OSError:
        real = None
    if real and ent.get("sha256") and real != ent.get("sha256"):
        info["warning"] = f"sound '{sid}': its file changed outside the Studio"
        info["sha256"] = real
    c = credit_of(ent)
    if c:
        info["credit"] = c
    return a, info


# ------------------------------------------------------------------ cue sheet text (render outputs)
def fmt_t(t: float) -> str:
    t = max(0.0, float(t))
    m = int(t // 60)
    s = t - 60 * m
    return f"{m:02d}:{s:04.1f}"


def cues_text(cues: list[dict], title: str = "", variant: str = "", duration: float | None = None) -> str:
    head = f"Sounds to add in the app: {title}" + (f" ({variant}" if variant else "") + \
        (f", {duration:.1f} s)" if duration is not None and variant else (")" if variant else ""))
    L = [head,
         "These sounds are NOT in the video (copied or not cleared). Add them in Instagram (Edits / Reels editor:",
         '"Import audio" takes the sound of any phone video of 5 s or more) or in YouTube Shorts.',
         "Keep the Short under 60 s if you add any in-app music.", ""]
    for c in cues:
        near = f" (after {c['near']})" if c.get("near") else ""
        frm = f"  from: {c['copied_from']}" if c.get("copied_from") else ""
        vol = f"  volume {c['gain_db']:+g} dB" if c.get("gain_db") else ""
        L.append(f"{fmt_t(c['t0'])} - {fmt_t(c['t1'])}  shot {c.get('shot_id') or c.get('shot')}{near}  "
                 f"\"{c.get('name')}\"{frm}{vol}")
    return "\n".join(L) + "\n"


def credits_text(credits: list[str], title: str = "") -> str:
    L = [f"Sound credits: {title}".rstrip(": ") if title else "Sound credits",
         "Put these in the caption or description (the licence asks for it):", ""]
    L += [f"- {c}" for c in credits]
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ DSP (48 kHz floats)
def _db(x) -> float:
    return 20 * math.log10(max(float(x), 1e-12))


def is_bed(category: str, duration: float) -> bool:
    c = CATEGORIES.get(category) or CATEGORIES["other"]
    return c["kind"] == "bed" or duration > BED_OVER_S


def target_of(category: str, duration: float) -> float:
    c = CATEGORIES.get(category) or CATEGORIES["other"]
    if c["kind"] != "bed" and duration > BED_OVER_S:
        return c.get("bed_target", -28.0 if category == "nature" else c["target"] - 10.0)
    return c["target"]


def lufs_m_max(a, sr=LIB_SR) -> float | None:
    from . import sound
    a = np.asarray(a, np.float64)
    if not len(a):
        return None
    n = int(.4 * sr)
    if len(a) < n:
        a = np.concatenate([a, np.zeros(n - len(a))])
    p = sound.block_powers(sound.k_weight(a, sr), sr)
    m = float(p.max()) if len(p) else 0.0
    L = sound.lu(m)
    return round(L, 2) if L > -70 else None


def lufs_i(a, sr=LIB_SR) -> float | None:
    from . import sound
    if len(a) < int(.4 * sr):
        return None
    L = sound.integrated(np.asarray(a, np.float64), sr)
    return round(L, 2) if math.isfinite(L) else None


def measure(a, sr=LIB_SR) -> dict:
    from . import transitions as trn
    a = np.asarray(a, np.float32)
    peak = float(np.abs(a).max()) if len(a) else 0.0
    return {"duration": round(len(a) / sr, 3), "peak_dbfs": round(_db(peak), 2), "lufs_m_max": lufs_m_max(a, sr),
            "lufs_i": lufs_i(a, sr), "onset_ms": round(trn.onset(a, sr=sr) * 1000, 1) if len(a) else 0.0}


def _highpass(a, sr, f):
    from scipy.signal import butter, sosfilt
    if len(a) < 16:
        return a
    sos = butter(2, f / (sr / 2), "highpass", output="sos")
    return sosfilt(sos, np.asarray(a, np.float64)).astype(np.float32)


def _rms_windows(a, sr, win=.01):
    n = max(1, int(win * sr))
    m = len(a) // n
    if m == 0:
        return np.array([_db(np.sqrt(np.mean(np.square(a, dtype=np.float64))) if len(a) else 0)]), n
    x = np.asarray(a[:m * n], np.float64).reshape(m, n)
    return 20 * np.log10(np.sqrt((x ** 2).mean(axis=1)) + 1e-12), n


def suggest_trim(a, sr=LIB_SR, category="other", warnings=None) -> tuple[float, float]:
    """(start, end) seconds that keep the sound: 10 ms RMS windows above max(-60 dBFS, loudest - 45 dB,
    noise floor + 8 dB), minus the category pre-roll, plus 80 ms (300 ms for beds). Under 30 ms: not trimmed."""
    a = np.asarray(a, np.float32)
    dur = len(a) / sr
    if dur <= 0:
        return 0.0, 0.0
    db, n = _rms_windows(a, sr)
    thr = max(-60.0, float(db.max()) - 45.0, float(np.percentile(db, 10)) + 8.0)
    above = np.where(db > thr)[0]
    if not len(above):
        if warnings is not None:
            warnings.append("too_short")
        return 0.0, round(dur, 3)
    c = CATEGORIES.get(category) or CATEGORIES["other"]
    if (above[-1] + 1 - above[0]) * n / sr < .03:          # the sound itself is under 30 ms: keep it all
        if warnings is not None:
            warnings.append("too_short")
        return 0.0, round(dur, 3)
    s = max(0.0, above[0] * n / sr - c["pre_ms"] / 1000)
    e = min(dur, (above[-1] + 1) * n / sr + (.3 if is_bed(category, dur) else .08))
    return round(float(s), 3), round(float(e), 3)


def denoise(a, sr=LIB_SR, level="light", profile_from=None) -> tuple[np.ndarray, list[str]]:
    """Spectral gating for any kind of sound (not speech-only). The noise profile is the mean magnitude of the
    quietest 10 % of STFT frames of `profile_from` (the whole source) or of `a`."""
    from scipy.ndimage import uniform_filter
    from scipy.signal import istft, stft
    if level not in ("light", "strong"):
        return np.asarray(a, np.float32), []
    a = np.asarray(a, np.float32)
    ref = np.asarray(profile_from if profile_from is not None else a, np.float32)
    nfft, hop = 2048, 512
    if len(ref) < nfft * 2 or len(a) < 64:
        return a, ["denoise_no_profile"]
    kw = dict(fs=sr, window="hann", nperseg=nfft, noverlap=nfft - hop, boundary="zeros", padded=True)
    _, _, R = stft(ref, **kw)
    mag_r = np.abs(R)
    fe = (mag_r ** 2).mean(axis=0)
    fdb = 10 * np.log10(fe + 1e-20)
    k = max(1, int(round(.1 * len(fe))))
    quiet = np.argsort(fe)[:k]
    # spec 2.7 said "within 6 dB of the median frame"; a speaker capture is mostly room tone around a short sound,
    # so its median frame IS the noise: compare with the loud frames (90th percentile) instead
    if float(np.percentile(fdb, 90)) - float(10 * np.log10(fe[quiet].mean() + 1e-20)) < 6.0:
        return a, ["denoise_no_profile"]
    N = mag_r[:, quiet].mean(axis=1, keepdims=True)
    alpha, floor = (1.5, 10 ** (-12 / 20)) if level == "light" else (2.5, 10 ** (-20 / 20))
    _, _, X = stft(a, **kw)
    mag = np.abs(X)
    G = np.maximum(1 - alpha * N / np.maximum(mag, 1e-12), floor)
    G = uniform_filter(G, size=(3, 3), mode="nearest")
    G = np.maximum(G, floor)
    _, y = istft(X * G, fs=sr, window="hann", nperseg=nfft, noverlap=nfft - hop, boundary=True)
    y = np.asarray(y[:len(a)], np.float32)
    if len(y) < len(a):
        y = np.concatenate([y, np.zeros(len(a) - len(y), np.float32)])
    return y, []


def _fade(a, sr, fin_ms, fout_ms):
    a = np.asarray(a, np.float32).copy()
    n = len(a)
    k = min(n // 2, int(sr * fin_ms / 1000))
    if k > 1:
        a[:k] *= np.sin(np.linspace(0, np.pi / 2, k)).astype(np.float32)
    k = min(n // 2, int(sr * fout_ms / 1000))
    if k > 1:
        a[-k:] *= np.cos(np.linspace(0, np.pi / 2, k)).astype(np.float32)
    return a


def default_fades(category: str) -> tuple[int, int]:
    c = CATEGORIES.get(category) or CATEGORIES["other"]
    fin = 300 if category in ("ambience", "music") else 2
    return fin, int(c["fade_out"])


def full_edit(edit: dict | None, category: str) -> dict:
    e = dict(EDIT_DEFAULTS)
    e.update({k: v for k, v in (edit or {}).items() if k in EDIT_DEFAULTS})
    fin, fout = default_fades(category)
    if e.get("fade_in_ms") is None:
        e["fade_in_ms"] = fin
    if e.get("fade_out_ms") is None:
        e["fade_out_ms"] = fout
    return e


def process(source, edit: dict | None, category: str, sr=LIB_SR, cleaned=None) -> tuple[np.ndarray, dict]:
    """The edit + normalise pipeline (spec 2.7) -> (float32 at sr, report {measure..., warnings, gain_db})."""
    warns = []
    e = full_edit(edit, category)
    src = np.asarray(cleaned if (e.get("use_cleaned") and cleaned is not None) else source, np.float32)
    dur = len(src) / sr
    s = max(0.0, float(e.get("start") or 0.0))
    end = e.get("end")
    end = dur if end is None else min(dur, float(end))
    a = src[int(round(s * sr)):int(round(end * sr))]
    hp = {"off": 30.0, "light": 60.0, "strong": 80.0}.get(e.get("denoise") or "off", 30.0)
    a = _highpass(a, sr, hp)
    if e.get("denoise") in ("light", "strong"):
        a, w = denoise(a, sr, e["denoise"], profile_from=_highpass(src, sr, hp))
        warns += w
    if e.get("auto_trim"):
        ts, te = suggest_trim(a, sr, category, warns)
        a = a[int(ts * sr):int(te * sr)]
    a = _fade(a, sr, float(e["fade_in_ms"]), float(e["fade_out_ms"]))
    applied = 0.0
    if e.get("normalise", True) and len(a):
        d = len(a) / sr
        m = lufs_i(a, sr) if is_bed(category, d) else lufs_m_max(a, sr)
        if m is not None:
            g = target_of(category, d) - m
            pk = float(np.abs(a).max())
            if pk > 0:
                g = min(g, -1.0 - _db(pk))
            a = (a * 10 ** (g / 20)).astype(np.float32)
            applied += g
    og = float(e.get("gain_db") or 0.0)
    if og and len(a):
        pk = float(np.abs(a).max()) * 10 ** (og / 20)
        if pk > 10 ** (-.3 / 20):
            og = -0.3 - _db(float(np.abs(a).max()))
            warns.append("gain_capped")
        a = (a * 10 ** (og / 20)).astype(np.float32)
        applied += og
    rep = measure(a, sr)
    rep["gain_db"] = round(applied, 2)
    rep["warnings"] = list(dict.fromkeys(warns))
    rep["edit"] = e
    return np.asarray(a, np.float32), rep


def write_wav24(path, a, sr=LIB_SR) -> None:
    import soundfile as sf
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.clip(np.asarray(a, np.float32), -1, 1), sr, subtype="PCM_24", format="WAV")


def read_wav(path) -> tuple[np.ndarray, int]:
    import soundfile as sf
    a, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return a.mean(axis=1).astype(np.float32), sr


def peaks(a, bins=600) -> list[list[float]]:
    a = np.asarray(a, np.float32)
    bins = max(1, int(bins))
    if not len(a):
        return []
    edges = np.linspace(0, len(a), bins + 1).astype(int)
    out = []
    for i in range(bins):
        seg = a[edges[i]:max(edges[i + 1], edges[i] + 1)]
        out.append([round(float(seg.min()), 4), round(float(seg.max()), 4)])
    return out


def now_iso() -> str:
    import datetime
    return datetime.datetime.now().astimezone().isoformat(timespec="milliseconds")
