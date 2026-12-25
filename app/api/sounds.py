"""My sounds: library, drafts (import / record), usage and per-shot sound edits (docs/SOUND_LIBRARY_SPEC.md 4).

The engine side (index, DSP, bake rule, built-ins) is engine/soundlib.py. Everything here is under the data root
(settings.root): sounds/ (the library, user data, gitignored) and jobs/sound_drafts/, jobs/sound_cache/.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

import yaml

from . import config, store
from . import engine_bridge as eng
from .config import settings
from .safety import UnsafeError, safe_join

SOUND_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
BUILTIN_RE = re.compile(r"^builtin\.[a-z0-9_-]{1,40}\.[a-z0-9_-]{1,40}$")
DRAFT_RE = re.compile(r"^[0-9a-f]{16}$")
HASH_RE = re.compile(r"^[0-9a-f]{12}$")
LIB_SR = 48000

WARNING_TEXT = {
    "clipped": "Too loud (clipped): turn the phone down a little or move it back from the mic.",
    "quiet": "Very quiet: hold the phone closer or turn it up.",
    "long_input": "Only 10 min were loaded. Set 'Start at' to load another part.",
    "too_short": "Very short sound (the loud part is under 30 ms): nothing was trimmed.",
    "steady": "Steady sound (no quiet start or end to cut): nothing was trimmed.",
    "duplicate_in_batch": "The same sound was in this upload twice: it was imported once.",
    "denoise_no_profile": "Noise reduction skipped: there is no quiet part to learn the noise from.",
    "gain_capped": "Volume capped so the sound does not clip.",
    "video_audio": "Sound taken from a video file.",
}
INFO_CODES = ("steady", "video_audio")   # information, not a problem: the Studio shows them without a warning sign


def info_messages(warnings) -> list[str]:
    """The messages of `warnings` that only inform (a steady sound kept whole, sound taken from a video)."""
    return [WARNING_TEXT[w] for w in warnings or [] if w in INFO_CODES]
STOP_WORDS = {"the", "a", "an", "and", "of", "sound", "sfx", "effect", "fx", "audio", "final", "copy", "new",
              "recording", "voice", "memo", "img", "vid", "wa", "ptt", "mp3", "wav", "free", "hd", "hq"}
CATEGORY_WORDS = [
    (r"chappal|slap|punch|thud|hit|smack|impact|kick", "hit"),
    (r"whoosh|swish|swoosh|swipe", "whoosh"),
    (r"laugh|cry|gasp|burp|snore|scream|sneeze|cough|clap", "human"),
    (r"rain|bird|wind|water|thunder|river|cricket", "nature"),
    (r"horn|auto|car|bike|train|bus|truck|engine", "vehicle"),
    (r"ring|notification|ping|typing|click|beep|ding|keyboard", "phone-ui"),
    (r"ghost|horror|creak|scary|haunt", "horror"),
    (r"crowd|street|room|traffic|market|cafe|ambience|ambient", "ambience"),
    (r"bruh|meme|fahh|sus|vine|bonk|moye", "meme"),
    (r"boing|cartoon|trombone|fart|squeak|pop", "comedy"),
    (r"music|song|beat|loop|bgm", "music"),
]
GENERIC_NAME = re.compile(r"^(img|vid|dsc|mov|pxl|recording|new recording|voice|audio|whatsapp audio|ptt|aud|rec|"
                          r"sound|track|untitled)[\s_-]*\d*", re.I)


class SoundError(Exception):
    """An API error with a status, a plain message and extra JSON fields (errors, duplicate_of, used_in)."""

    def __init__(self, status: int, detail: str, **extra):
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.extra = extra


def sl():
    return eng.get("soundlib")


STEADY_MIN_S = 1.0          # a sound this long with no quiet start or end is a bed / hum / drone, not a hit
STEADY_SPREAD_DB = 12.0     # its loudest 0.1 s is at most this far above its median 0.1 s level
STEADY_EDGE_DB = 6.0        # and its first and last 0.3 s are within this of its median level (not quiet)


def is_steady(a) -> bool:
    """True for a hum, a drone or an ambience bed: nothing at the start or end is quieter than the rest.

    The engine's trim cuts everything below max(-60 dBFS, loudest - 45 dB, quietest 10 % + 8 dB), judged on
    10 ms windows. On a level noise bed (pink, brown, rain, crowd) a few random 10 ms peaks poke above that line,
    so the engine either keeps the whole bed and calls it "too short" (one peak) or silently cuts it down to the
    stretch between two peaks. Both are wrong: such a sound has no quiet head or tail. Rules (either is enough):
    - longer than 0.3 s and no 10 ms window above the trim line at all (a pure hum), or
    - at least 1 s long and, measured in 0.1 s blocks (so single noise peaks average out), the loudest block is
      within 12 dB of the median block (no hit standing out of a quiet room) and the first and last 0.3 s are
      within 6 dB of the median (no quiet start or end)."""
    import numpy as np
    a = np.asarray(a, np.float32)
    if len(a) < int(.3 * LIB_SR):          # under 0.3 s it really is a short sound
        return False
    db, _n = sl()._rms_windows(a, LIB_SR)
    if len(db) < 2:
        return False
    thr = max(-60.0, float(db.max()) - 45.0, float(np.percentile(db, 10)) + 8.0)
    if not bool((db > thr).any()):
        return True
    if len(a) < int(STEADY_MIN_S * LIB_SR):
        return False
    m = len(db) // 10
    blk = 10 * np.log10((10 ** (db[:m * 10] / 10)).reshape(m, 10).mean(axis=1) + 1e-24)
    med = float(np.median(blk))
    if med <= -60.0 or float(blk.max()) - med > STEADY_SPREAD_DB:
        return False
    head, tail = float(np.median(blk[:3])), float(np.median(blk[-3:]))
    return head >= med - STEADY_EDGE_DB and tail >= med - STEADY_EDGE_DB


def relabel_trim(warns: list, a) -> list:
    """Replace the engine's "too_short" by "steady" when the sound is long and level (what really happened)."""
    if "too_short" in (warns or []) and a is not None and is_steady(a):
        return ["steady" if w == "too_short" else w for w in warns]
    return list(warns or [])


def steady_trim(a, category: str, warns: list) -> tuple[float, float, list]:
    """The trim the app suggests for a new upload -> (start, end, warnings). A steady sound keeps its whole
    length and says so ("steady"); anything else gets the engine's suggestion."""
    w = list(warns or [])
    if a is not None and is_steady(a):
        w = [x for x in w if x != "too_short"]
        return 0.0, round(len(a) / LIB_SR, 3), list(dict.fromkeys(w + ["steady"]))
    s, e = sl().suggest_trim(a, LIB_SR, category, w)
    return float(s), float(e), w


def process_edit(a, c, e: dict, category: str):
    """The engine's process(), except that Auto trim never cuts a steady sound (a bed has no quiet start or end:
    the engine would keep only the stretch between two random noise peaks). The edit keeps Auto trim on; the
    report says "steady" instead."""
    S = sl()
    part = _edit_slice(a, c, e)
    if e.get("auto_trim") and is_steady(part):
        out, rep = S.process(a, {**e, "auto_trim": False}, category, LIB_SR, cleaned=c)
        rep["edit"] = dict(rep.get("edit") or {}, auto_trim=True)
        w = [x for x in (rep.get("warnings") or []) if x != "too_short"]
        rep["warnings"] = list(dict.fromkeys(w + ["steady"]))
        return out, rep
    out, rep = S.process(a, e, category, LIB_SR, cleaned=c)
    rep["warnings"] = relabel_trim(rep.get("warnings") or [], part)
    return out, rep


def root() -> Path:
    return settings.root


def drafts_dir() -> Path:
    return settings.jobs / "sound_drafts"


def cache_dir(kind: str) -> Path:
    d = settings.jobs / "sound_cache" / kind
    d.mkdir(parents=True, exist_ok=True)
    return d


def check_sid(sid: str, builtin_ok: bool = True) -> str:
    if isinstance(sid, str) and (SOUND_ID_RE.match(sid) or (builtin_ok and BUILTIN_RE.match(sid))):
        return sid
    raise SoundError(400, f"Invalid sound id '{sid}'")


def nearest_sound(q: str, genre: str | None = None, names: list[str] | None = None) -> dict | None:
    """The closest My sounds / built-in sound to an unknown id or name -> {id, name} (or a built-in name of the
    reel's genre: {name}). For "did you mean" in errors; None when nothing is close."""
    import difflib
    q = str(q or "").strip().lower()
    if not q:
        return None
    S = sl()
    cands: dict[str, dict] = {}
    for n in names or []:
        cands.setdefault(str(n).lower(), {"name": str(n)})
    try:
        for sid, e in S.index(root()).items():
            nm = str(e.get("name") or sid)
            for k in (sid, nm.lower(), re.sub(r"[^a-z0-9]+", "-", nm.lower()).strip("-")):
                cands.setdefault(k, {"id": sid, "name": nm})
        for b in S.builtins(root()):
            if b["id"].split(".")[1] == "ambience":
                continue
            for k in (b["id"], b["id"].split(".")[-1], str(b.get("name") or "").lower()):
                if k:
                    cands.setdefault(k, {"id": b["id"], "name": str(b.get("name") or b["id"])})
    except Exception:  # noqa: BLE001  (a hint must never turn a 404 into a 500)
        pass
    m = difflib.get_close_matches(q, list(cands), 1, 0.6)
    return cands[m[0]] if m else None


def unknown_sound(q: str, what: str = "Sound", genre: str | None = None, names: list[str] | None = None,
                  status: int = 404) -> "SoundError":
    """404 with "Did you mean ...?" (and a did_you_mean field) for an unknown sound id or name."""
    near = nearest_sound(q, genre, names)
    msg = f"{what} '{q}' not found"
    if near:
        label = f"'{near['id']}' ({near['name']})" if near.get("id") else f"'{near['name']}'"
        msg += f". Did you mean {label}?"
    return SoundError(status, msg, did_you_mean=near)


def check_did(did: str) -> str:
    if isinstance(did, str) and DRAFT_RE.match(did):
        return did
    raise SoundError(404, "Draft not found")


# ------------------------------------------------------------------ meta
def meta() -> dict:
    S = sl()
    from . import pipeline
    avail = pipeline.dfn_available()
    return {"categories": [{"id": k, "label": c["label"], "kind": c["kind"], "target": c["target"],
                            "has_voice": c["has_voice"]} for k, c in S.CATEGORIES.items()],
            "licences": [{"id": k, **v} for k, v in S.LICENCES.items()],
            "sources": list(S.SOURCES), "origins": [{"id": k, "label": v} for k, v in S.ORIGINS.items()],
            "limits": {"max_upload_mb": config.SOUND_MAX_UPLOAD // config.MB, "max_files": config.SOUND_MAX_FILES,
                       "zip_entries": config.SOUND_ZIP_MAX_ENTRIES, "decode_window_s": config.SOUND_DECODE_WINDOW_S,
                       "max_input_s": config.SOUND_MAX_INPUT_S, "max_recording_s": config.SOUND_MAX_RECORDING_S,
                       "library_max": config.SOUND_LIBRARY_MAX},
            "speech_cleanup": {"available": avail, "why": "" if avail else
                               "Speech cleanup needs the voice cleaner (Setup: Svara environment)"},
            "denoise": list(S.DENOISE), "edit_defaults": dict(S.EDIT_DEFAULTS)}


# ------------------------------------------------------------------ suggestions
def taken_names() -> set[str]:
    """Lower-case names already used in My sounds or suggested for a draft still waiting to be saved: a batch of
    uploads must not all be called "Sound 5"."""
    out = {str(e.get("name") or "").strip().lower() for e in sl().index(root()).values()}
    d = drafts_dir()
    if d.is_dir():
        for mp in d.glob("*/meta.json"):
            try:
                m = json.loads(mp.read_text())
            except (OSError, ValueError):
                continue
            out.add(str((m.get("suggest") or {}).get("name") or "").strip().lower())
    out.discard("")
    return out


def unique_name(name: str, taken: set[str]) -> str:
    """"Fahh shout" -> "Fahh shout 2" when the name is taken."""
    if name.lower() not in taken:
        return name
    n = 2
    while f"{name} {n}".lower() in taken:
        n += 1
    return f"{name} {n}"


def suggest(original_name: str, duration: float) -> dict:
    S = sl()
    stem = Path(original_name or "sound").stem
    words = [w for w in re.split(r"[^a-zA-Z0-9]+", stem) if w]
    low = " ".join(words).lower()
    taken = taken_names()
    if GENERIC_NAME.match(stem.strip()) or not re.search(r"[a-zA-Z]{3}", stem):
        n = sum(1 for _ in S.index(root())) + 1
        while f"sound {n}" in taken:
            n += 1
        name = f"Sound {n}"
    else:
        name = unique_name(" ".join(words)[:60].strip().capitalize() or "Sound", taken)
    cat = "other"
    for pat, c in CATEGORY_WORDS:
        if re.search(pat, low):
            cat = c
            break
    if cat == "other" and duration > 20:
        cat = "ambience"
    tags = []
    for w in words:
        w = w.lower()
        if len(w) >= 3 and not w.isdigit() and w not in STOP_WORDS and w not in tags and S.TAG_RE.match(w):
            tags.append(w)
    if GENERIC_NAME.match(stem.strip()):
        tags = []
    return {"name": name, "category": cat, "tags": tags[:6], "has_voice": S.CATEGORIES[cat]["has_voice"]}


# ------------------------------------------------------------------ drafts
def _draft_path(did: str) -> Path:
    return safe_join(drafts_dir(), check_did(did))


def draft_meta(did: str) -> dict:
    d = _draft_path(did)
    try:
        m = json.loads((d / "meta.json").read_text())
    except (OSError, ValueError):
        raise SoundError(404, "Draft not found (it may have expired)")
    return m


def _write_meta(did: str, m: dict) -> None:
    d = _draft_path(did)
    tmp = d / ".meta.tmp"
    tmp.write_text(json.dumps(m, indent=1))
    tmp.replace(d / "meta.json")


def draft_view(m: dict) -> dict:
    did = m["draft_id"]
    out = {k: m.get(k) for k in ("draft_id", "created", "how", "original_name", "original_format", "duration",
                                 "sample_rate_in", "channels_in", "peak_dbfs", "clipped_fraction", "duplicate_of",
                                 "replace", "suggest", "content_sha", "edit", "sound")}
    out["warnings"] = list(m.get("warnings") or [])
    out["messages"] = [WARNING_TEXT.get(w, w) for w in out["warnings"]]
    out["info"] = info_messages(out["warnings"])
    out["has_cleaned"] = (_draft_path(did) / "cleaned.wav").exists()
    out["audio"] = f"/api/sounds/drafts/{did}/audio?variant=source"
    out["peaks_url"] = f"/api/sounds/drafts/{did}/peaks"
    return out


def _dup_of(content_sha: str, exclude: str | None = None) -> dict | None:
    for sid, e in sl().index(root()).items():
        if e.get("content_sha") == content_sha and sid != exclude:
            return {"id": sid, "name": e.get("name") or sid}
    return None


def new_draft(res: dict, how: str, replace: str | None = None, edit: dict | None = None,
              suggest_over: dict | None = None) -> dict:
    """Store one decoded sound as a draft -> draft view."""
    import numpy as np
    import soundfile as sf
    S = sl()
    sweep_drafts()
    did = secrets.token_hex(8)
    d = drafts_dir() / did
    d.mkdir(parents=True, exist_ok=True)
    a = np.asarray(res["audio"], np.float32)
    sf.write(str(d / "source.wav"), np.clip(a, -1, 32767 / 32768), LIB_SR, subtype="PCM_16")
    sug = suggest(res.get("original_name") or "sound", res.get("duration") or len(a) / LIB_SR)
    if suggest_over:
        sug.update(suggest_over)
    warns = list(res.get("warnings") or [])
    s, e, warns = steady_trim(a, sug["category"], warns)
    sug["trim"] = [float(s), float(e)]
    m = {"draft_id": did, "created": time.time(), "how": how, "original_name": res.get("original_name"),
         "original_format": res.get("original_format"), "duration": res.get("duration"),
         "sample_rate_in": res.get("sample_rate_in"), "channels_in": res.get("channels_in"),
         "peak_dbfs": res.get("peak_dbfs"), "clipped_fraction": res.get("clipped_fraction"),
         "content_sha": res["content_sha"], "suggest": sug, "warnings": list(dict.fromkeys(warns)),
         "duplicate_of": None if replace else _dup_of(res["content_sha"]), "replace": replace, "edit": edit}
    _write_meta(did, m)
    return draft_view(m)


def list_drafts() -> list[dict]:
    sweep_drafts()
    out = []
    d = drafts_dir()
    for p in d.iterdir() if d.is_dir() else []:
        if p.is_dir() and DRAFT_RE.match(p.name):
            try:
                out.append(draft_view(draft_meta(p.name)))
            except SoundError:
                continue
    return sorted(out, key=lambda x: -float(x.get("created") or 0))


def delete_draft(did: str) -> None:
    d = _draft_path(did)
    if not d.is_dir():
        raise SoundError(404, "Draft not found")
    shutil.rmtree(d, ignore_errors=True)


def sweep_drafts() -> list[str]:
    """Expire drafts older than 48 h; keep at most SOUND_MAX_DRAFTS and SOUND_DRAFTS_MAX_BYTES (oldest go)."""
    d = drafts_dir()
    if not d.is_dir():
        return []
    now = time.time()
    gone, rows = [], []
    for p in d.iterdir():
        if not p.is_dir():
            continue
        try:
            st = (p / "meta.json").stat()
        except OSError:
            if now - p.stat().st_mtime > 3600:          # a half-made draft
                shutil.rmtree(p, ignore_errors=True)
                gone.append(p.name)
            continue
        if now - st.st_mtime > config.SOUND_DRAFT_TTL_S:
            shutil.rmtree(p, ignore_errors=True)
            gone.append(p.name)
            continue
        size = sum(f.stat().st_size for f in p.iterdir() if f.is_file())
        rows.append((st.st_mtime, p, size))
    rows.sort()
    total = sum(r[2] for r in rows)
    while rows and (len(rows) > config.SOUND_MAX_DRAFTS or total > config.SOUND_DRAFTS_MAX_BYTES):
        _, p, size = rows.pop(0)
        shutil.rmtree(p, ignore_errors=True)
        total -= size
        gone.append(p.name)
    return gone


def draft_file(did: str, variant: str = "source", h: str | None = None) -> Path:
    d = _draft_path(did)
    if variant == "source":
        p = d / "source.wav"
    elif variant == "cleaned":
        p = d / "cleaned.wav"
    elif variant == "preview" and isinstance(h, str) and HASH_RE.match(h):
        p = d / f"preview-{h}.wav"
    else:
        raise SoundError(404, "No such audio")
    if not p.exists():
        raise SoundError(404, "No such audio")
    return p


def _edit_from(body: dict | None, src_dur: float) -> dict:
    S = sl()
    e = dict(S.EDIT_DEFAULTS)
    e.update({k: v for k, v in (body or {}).items() if k in S.EDIT_DEFAULTS})
    errs = []
    try:
        e["start"] = round(float(e.get("start") or 0.0), 4)
        e["end"] = None if e.get("end") is None else round(float(e["end"]), 4)
    except (TypeError, ValueError):
        errs.append({"field": "edit.start", "message": "start / end must be numbers (seconds)"})
        raise SoundError(400, "Check the edit", errors=errs)
    end = src_dur if e["end"] is None else e["end"]
    if e["start"] < 0 or e["start"] > src_dur:
        errs.append({"field": "edit.start", "message": "start is outside the sound"})
    if end > src_dur + 0.01:
        errs.append({"field": "edit.end", "message": "end is after the end of the sound"})
    if end <= e["start"] + 0.03:
        errs.append({"field": "edit.end", "message": "the kept part must be longer than 0.03 s"})
    for k, lo, hi in (("fade_in_ms", 0, 2000), ("fade_out_ms", 0, 5000), ("gain_db", -24, 12)):
        if e.get(k) is None:
            continue
        try:
            e[k] = float(e[k])
        except (TypeError, ValueError):
            errs.append({"field": f"edit.{k}", "message": f"{k} must be a number"})
            continue
        if not lo <= e[k] <= hi:
            errs.append({"field": f"edit.{k}", "message": f"{k} must be {lo}..{hi}"})
    if e.get("denoise") not in S.DENOISE:
        errs.append({"field": "edit.denoise", "message": "noise reduction must be off, light or strong"})
    for k in ("auto_trim", "use_cleaned", "normalise"):
        e[k] = bool(e.get(k))
    if errs:
        raise SoundError(400, errs[0]["message"], errors=errs)
    return e


def _load_draft_audio(did: str):
    S = sl()
    d = _draft_path(did)
    a, sr = S.read_wav(d / "source.wav")
    c = None
    if (d / "cleaned.wav").exists():
        c, csr = S.read_wav(d / "cleaned.wav")
        if csr != LIB_SR or len(c) < 16:
            c = None
    return a, c


def _check_category(cat) -> str:
    if cat not in sl().CATEGORIES:
        raise SoundError(400, f"Unknown category '{cat}'", errors=[{"field": "category",
                                                                    "message": "pick a category from the list"}])
    return cat


def preview(did: str, category: str, edit: dict | None) -> dict:
    S = sl()
    m = draft_meta(did)
    _check_category(category)
    a, c = _load_draft_audio(did)
    e = _edit_from(edit, len(a) / LIB_SR)
    if e["use_cleaned"] and c is None:
        raise SoundError(400, "There is no cleaned version yet", errors=[{"field": "edit.use_cleaned",
                                                                          "message": "run Speech cleanup first"}])
    full = S.full_edit(e, category)
    h = hashlib.sha256(json.dumps({"c": category, "e": full}, sort_keys=True).encode()).hexdigest()[:12]
    d = _draft_path(did)
    p = d / f"preview-{h}.wav"
    rp = d / f"preview-{h}.json"
    if p.exists() and rp.exists():
        rep = json.loads(rp.read_text())
    else:
        out, rep = process_edit(a, c, e, category)
        S.write_wav24(p, out)
        rep = {k: v for k, v in rep.items() if k != "edit"}
        rp.write_text(json.dumps(rep))
        olds = sorted(d.glob("preview-*.wav"), key=lambda q: q.stat().st_mtime, reverse=True)
        for q in olds[5:]:
            q.unlink(missing_ok=True)
            q.with_suffix(".json").unlink(missing_ok=True)
    m["edit"] = e
    m["category"] = category
    _write_meta(did, m)
    return {"hash": h, "audio": f"/api/sounds/drafts/{did}/audio?variant=preview&h={h}", **rep,
            "messages": [WARNING_TEXT.get(w, w) for w in rep.get("warnings") or []],
            "info": info_messages(rep.get("warnings"))}


def _edit_slice(a, c, e: dict):
    """The part of the draft an edit keeps (before processing): what the engine's auto trim looked at."""
    src = c if (e.get("use_cleaned") and c is not None) else a
    st_ = int(round(max(0.0, float(e.get("start") or 0.0)) * LIB_SR))
    en = e.get("end")
    return src[st_:] if en is None else src[st_:int(round(float(en) * LIB_SR))]


# ------------------------------------------------------------------ save / validation
def _clean_text(v, n) -> str:
    s = "".join(ch for ch in str(v or "") if ch == " " or ch.isprintable()).strip()
    return s[:n]


def _norm_tags(tags) -> tuple[list[str], list[dict]]:
    S = sl()
    out, errs = [], []
    for t in tags or []:
        t = re.sub(r"\s+", " ", str(t).strip().lower())
        if not t:
            continue
        if not S.TAG_RE.match(t):
            errs.append({"field": "tags", "message": f"tag '{t}': use a-z, 0-9, spaces or '-' (max 24)"})
            continue
        if t not in out:
            out.append(t)
    if len(out) > S.MAX_TAGS:
        errs.append({"field": "tags", "message": f"at most {S.MAX_TAGS} tags"})
    return out[:S.MAX_TAGS], errs


def _genres() -> list[str]:
    try:
        return list(eng.rooted("presets", "list_presets")())
    except Exception:  # noqa: BLE001
        return []


def build_origin(o: dict | None, name: str, old: dict | None = None) -> tuple[dict, list[dict]]:
    """Validate and normalise an origin block -> (origin, errors)."""
    S = sl()
    o = dict(o or {})
    old = dict(old or {})
    errs = []
    kind = o.get("kind") or old.get("kind") or "own"
    if kind not in ("own", "free-library", "copied"):
        errs.append({"field": "origin.kind", "message": "origin must be own, free-library or copied"})
        kind = "own"
    out = {"kind": kind, "how": old.get("how"), "original_name": old.get("original_name"),
           "original_format": old.get("original_format"), "source_name": None, "licence": None, "url": None,
           "author": None, "credit": None, "copied_from": None,
           "rights": {"override": False, "note": None, "date": None}}
    if kind == "free-library":
        out["source_name"] = _clean_text(o.get("source_name"), 40) or None
        out["licence"] = o.get("licence") or None
        out["url"] = _clean_text(o.get("url"), 300) or None
        out["author"] = _clean_text(o.get("author"), 80) or None
        out["credit"] = _clean_text(o.get("credit"), 300) or None
        if out["source_name"] not in S.SOURCES:
            errs.append({"field": "origin.source_name", "message": "pick the library the sound came from"})
        if out["licence"] not in S.LICENCES:
            errs.append({"field": "origin.licence", "message": "pick the licence"})
        elif S.LICENCES[out["licence"]]["credit"]:
            if out["licence"] == "cc-by" and not out["author"]:
                errs.append({"field": "origin.author", "message": "CC BY needs the author's name"})
            if out["licence"] == "cc-by" and not out["url"]:
                errs.append({"field": "origin.url", "message": "CC BY needs the link to the sound's page"})
            if not out["credit"]:
                out["credit"] = S.make_credit(name, out["author"], out["url"], out["licence"])
    elif kind == "copied":
        out["copied_from"] = _clean_text(o.get("copied_from"), 200) or None
        if len(out["copied_from"] or "") < 3:
            errs.append({"field": "origin.copied_from", "message": "say where it was copied from (a reel, a film, "
                                                                   "a link)"})
    r = o.get("rights") if isinstance(o.get("rights"), dict) else {}
    if kind != "own" and r.get("override"):
        note = _clean_text(r.get("note"), 300)
        if len(note) < 5:
            errs.append({"field": "origin.rights.note", "message": "write who gave you the rights (at least 5 "
                                                                   "characters)"})
        else:
            prev = (old.get("rights") or {})
            out["rights"] = {"override": True, "note": note,
                             "date": prev.get("date") if prev.get("override") and prev.get("note") == note
                             else time.strftime("%Y-%m-%d")}
    return out, errs


def _validate_fields(body: dict, partial: bool = False) -> tuple[dict, list[dict]]:
    S = sl()
    out, errs = {}, []
    if not partial or "name" in body:
        name = _clean_text(body.get("name"), 60)
        if not name:
            errs.append({"field": "name", "message": "name: 1-60 characters"})
        out["name"] = name
    if not partial or "category" in body:
        if body.get("category") not in S.CATEGORIES:
            errs.append({"field": "category", "message": "pick a category from the list"})
        out["category"] = body.get("category")
    if not partial or "tags" in body:
        out["tags"], e = _norm_tags(body.get("tags"))
        errs += e
    if not partial or "genres" in body:
        gs = [str(g) for g in body.get("genres") or []]
        known = _genres()
        bad = [g for g in gs if g not in known]
        if bad:
            errs.append({"field": "genres", "message": f"unknown genre(s): {', '.join(bad)}"})
        out["genres"] = [g for g in dict.fromkeys(gs) if g in known]
    if not partial or "description" in body:
        dsc = _clean_text(body.get("description"), 1000)
        if len(dsc) > 120:
            errs.append({"field": "description", "message": "description: one line, at most 120 characters"})
        out["description"] = dsc[:120]
    if "has_voice" in body and body.get("has_voice") is not None:
        out["has_voice"] = bool(body["has_voice"])
    if "gain_db" in body and body.get("gain_db") is not None:
        try:
            g = float(body["gain_db"])
        except (TypeError, ValueError):
            g = 99
        if not -24 <= g <= 12:
            errs.append({"field": "gain_db", "message": "default volume must be -24..+12 dB"})
        out["gain_db"] = round(max(-24.0, min(12.0, g)), 2) if g != 99 else 0.0
    if "ai_catalog" in body and body.get("ai_catalog") is not None:
        out["ai_catalog"] = bool(body["ai_catalog"])
    return out, errs


def save(did: str, body: dict) -> dict:
    """Save a draft into My sounds (spec 4.3) -> {sound, warnings}."""
    import numpy as np  # noqa: F401
    S = sl()
    m = draft_meta(did)
    fields, errs = _validate_fields(body)
    cat = fields.get("category")
    a, c = _load_draft_audio(did)
    try:
        e = _edit_from(body.get("edit"), len(a) / LIB_SR)
    except SoundError as ex:
        errs += ex.extra.get("errors") or [{"field": "edit", "message": ex.detail}]
        e = None
    if e and e["use_cleaned"] and c is None:
        errs.append({"field": "edit.use_cleaned", "message": "there is no cleaned version"})
    if e and cat in S.CATEGORIES:
        end = len(a) / LIB_SR if e["end"] is None else e["end"]
        if end - e["start"] > S.CATEGORIES[cat]["max_s"]:
            errs.append({"field": "edit.end", "message": f"a {cat} sound can be at most "
                                                         f"{S.CATEGORIES[cat]['max_s']} s: trim it"})
    replace = body.get("replace")
    if replace is not None:
        if replace != m.get("replace"):
            errs.append({"field": "replace", "message": "this draft was not made from that sound"})
    origin, oerr = build_origin(body.get("origin"), fields.get("name") or "")
    errs += oerr
    if errs:
        raise SoundError(400, errs[0]["message"], errors=errs)
    rt = root()
    with S.locked(rt):
        doc = S.load_index(rt)
        lib = doc["sounds"]
        old = None
        if replace:
            old = lib.get(replace)
            if old is None:
                raise SoundError(409, f"The sound '{replace}' is not in My sounds any more")
        else:
            dup = next(({"id": k, "name": v.get("name")} for k, v in lib.items()
                        if v.get("content_sha") == m["content_sha"]), None)
            if dup and not body.get("allow_duplicate"):
                raise SoundError(409, f"Already in My sounds as '{dup['name']}'", duplicate_of=dup)
            if len(lib) >= config.SOUND_LIBRARY_MAX:
                raise SoundError(507, f"My sounds is full ({config.SOUND_LIBRARY_MAX} sounds). Delete some first.")
        sid = replace or S.make_id(fields["name"], rt, taken=set(lib))
        out, rep = process_edit(a, c, e, cat)
        ldir = S.lib_dir(rt)
        (ldir / "files").mkdir(parents=True, exist_ok=True)
        (ldir / "source").mkdir(parents=True, exist_ok=True)
        ftmp = ldir / "files" / f".{sid}.tmp.wav"
        stmp = ldir / "source" / f".{sid}.tmp.wav"
        ctmp = ldir / "source" / f".{sid}.cleaned.tmp.wav"
        d = _draft_path(did)
        try:
            S.write_wav24(ftmp, out)
            shutil.copyfile(d / "source.wav", stmp)
            if (d / "cleaned.wav").exists():
                shutil.copyfile(d / "cleaned.wav", ctmp)
            ftmp.replace(ldir / "files" / f"{sid}.wav")
            stmp.replace(ldir / "source" / f"{sid}.wav")
            if ctmp.exists():
                ctmp.replace(ldir / "source" / f"{sid}.cleaned.wav")
            now = S.now_iso()
            how = m.get("how") or "upload"
            if old is not None:
                how = (old.get("origin") or {}).get("how") or how
            elif m.get("replace"):
                how = "reedit"
            origin.update(how=how, original_name=m.get("original_name"), original_format=m.get("original_format"))
            if old is not None:
                origin["original_name"] = (old.get("origin") or {}).get("original_name") or origin["original_name"]
                origin["original_format"] = (old.get("origin") or {}).get("original_format") or \
                    origin["original_format"]
            entry = dict(old or {})
            entry.update(fields)
            entry.setdefault("has_voice", S.CATEGORIES[cat]["has_voice"])
            entry.setdefault("gain_db", 0.0)
            entry.update({"id": sid, "file": f"files/{sid}.wav", "source": f"source/{sid}.wav",
                          "duration": rep["duration"], "sample_rate": LIB_SR, "peak_dbfs": rep["peak_dbfs"],
                          "lufs_m_max": rep["lufs_m_max"], "lufs_i": rep["lufs_i"], "onset_ms": rep["onset_ms"],
                          "sha256": S.file_sha(ldir / "files" / f"{sid}.wav"), "content_sha": m["content_sha"],
                          "created": (old or {}).get("created") or now, "updated": now, "origin": origin,
                          "edit": dict(e, fade_in_ms=rep["edit"]["fade_in_ms"],
                                       fade_out_ms=rep["edit"]["fade_out_ms"])})
            if "has_voice" in fields:
                entry["has_voice"] = fields["has_voice"]
            entry["bake"] = S.bake_of(entry)
            entry["credit_required"] = S.credit_required(entry)
            ai = body.get("ai_catalog")
            entry["ai_catalog"] = (entry["bake"] == "yes") if ai is None else bool(ai) and entry["bake"] == "yes"
            lib[sid] = entry
            S.write_index(rt, doc)
        except Exception:
            for t in (ftmp, stmp, ctmp):
                t.unlink(missing_ok=True)
            raise
    shutil.rmtree(d, ignore_errors=True)
    _usage_cache.clear()
    return {"sound": with_usage(S.get(sid, rt)), "warnings": rep.get("warnings") or [],
            "messages": [WARNING_TEXT.get(w, w) for w in rep.get("warnings") or []],
            "info": info_messages(rep.get("warnings"))}


# ------------------------------------------------------------------ library
def summary(e: dict, used: dict | None = None) -> dict:
    o = e.get("origin") or {}
    builtin = bool(e.get("builtin"))
    v = (e.get("sha256") or "")[:8]
    return {"id": e["id"], "name": e.get("name") or e["id"], "category": e.get("category"),
            "tags": list(e.get("tags") or []), "genres": list(e.get("genres") or []),
            "description": e.get("description") or "", "duration": e.get("duration"),
            "origin_kind": o.get("kind") or ("builtin" if builtin else "own"), "licence": o.get("licence"),
            "source_name": o.get("source_name"), "copied_from": o.get("copied_from"),
            "rights_override": bool((o.get("rights") or {}).get("override")),
            "bake": e.get("bake") or sl().bake_of(e), "credit_required": bool(e.get("credit_required")),
            "has_voice": bool(e.get("has_voice")), "ai_catalog": bool(e.get("ai_catalog")),
            "gain_db": float(e.get("gain_db") or 0.0), "created": e.get("created"),
            "used": len((used or {}).get(e["id"]) or []), "builtin": builtin,
            "audition_only": bool(e.get("audition_only")), "hint": e.get("hint"),
            "audio": f"/api/sounds/{e['id']}/audio" + (f"?v={v}" if v else "")}


def _all_entries(include_builtin: bool = True) -> list[dict]:
    S = sl()
    rows = [dict(e, id=k) for k, e in S.index(root()).items()]
    if include_builtin:
        rows += S.builtins(root())
    return rows


def list_sounds(q: str = "", category=None, tag=None, origin=None, genre=None, bake=None, sort="new",
                limit: int = 30, offset: int = 0) -> dict:
    S = sl()
    cats = [c for c in (category or []) if c]
    tags = [t.lower() for t in (tag or []) if t]
    origins = [o for x in (origin or []) for o in str(x).split(",") if o]
    for c in cats:
        if c not in S.CATEGORIES:
            raise SoundError(400, f"Unknown category '{c}'")
    for o in origins:
        if o not in ("own", "free-library", "copied", "builtin"):
            raise SoundError(400, f"Unknown origin '{o}'")
    if bake not in (None, "", "yes", "never"):
        raise SoundError(400, "bake must be yes or never")
    if sort not in ("new", "name", "used"):
        raise SoundError(400, "sort must be new, name or used")
    limit = max(1, min(100, int(limit)))
    offset = max(0, int(offset))
    used = usage()
    rows = _all_entries(not origins or "builtin" in origins)
    words = [w for w in re.split(r"\s+", (q or "").lower().strip()) if w]

    def hay(e):
        return " ".join([e["id"], str(e.get("name") or ""), " ".join(e.get("tags") or []),
                         str(e.get("description") or ""), str(e.get("category") or ""),
                         str((e.get("origin") or {}).get("copied_from") or "")]).lower()
    base = [e for e in rows if all(w in hay(e) for w in words)]
    if origins:
        base = [e for e in base if ((e.get("origin") or {}).get("kind") or "own") in origins]
    if genre:
        base = [e for e in base if not e.get("genres") or genre in (e.get("genres") or [])]
    if bake:
        base = [e for e in base if (e.get("bake") or S.bake_of(e)) == bake]
    facets = {"categories": {}, "tags": {}, "origins": {}}
    for e in base:
        facets["categories"][e.get("category")] = facets["categories"].get(e.get("category"), 0) + 1
        k = (e.get("origin") or {}).get("kind") or "own"
        facets["origins"][k] = facets["origins"].get(k, 0) + 1
        if not e.get("builtin"):
            for t in e.get("tags") or []:
                facets["tags"][t] = facets["tags"].get(t, 0) + 1
    sel = [e for e in base if (not cats or e.get("category") in cats)
           and (not tags or all(t in (e.get("tags") or []) for t in tags))]
    if sort == "name":
        sel.sort(key=lambda e: (bool(e.get("builtin")), str(e.get("name") or "").lower()))
    elif sort == "used":
        sel.sort(key=lambda e: (-len(used.get(e["id"]) or []), bool(e.get("builtin")),
                                str(e.get("name") or "").lower()))
    else:
        sel.sort(key=lambda e: (bool(e.get("builtin")), "" if e.get("builtin") else str(e.get("created") or "")),
                 reverse=False)
        mine = [e for e in sel if not e.get("builtin")]
        mine.sort(key=lambda e: str(e.get("created") or ""), reverse=True)
        sel = mine + [e for e in sel if e.get("builtin")]
    facets["tags"] = dict(sorted(facets["tags"].items(), key=lambda kv: (-kv[1], kv[0]))[:60])
    return {"total": len(sel), "sounds": [summary(e, used) for e in sel[offset:offset + limit]], "facets": facets}


def get_entry(sid: str) -> dict:
    S = sl()
    check_sid(sid)
    if S.is_builtin(sid):
        b = next((x for x in S.builtins(root()) if x["id"] == sid), None)
        if b is None:
            raise unknown_sound(sid)
        return b
    e = S.get(sid, root())
    if e is None:
        raise unknown_sound(sid)
    return dict(e)


def with_usage(e: dict) -> dict:
    u = usage().get(e["id"]) or []
    return {**e, "used_in": u}


def audio_file(sid: str) -> Path:
    S = sl()
    e = get_entry(sid)
    if e.get("builtin"):
        rec = S.builtin_recipe(sid, root())
        key = hashlib.sha256(json.dumps({"id": sid, "r": rec}, sort_keys=True, default=str).encode()).hexdigest()[:16]
        p = cache_dir("builtin") / f"{key}.wav"
        if not p.exists():
            from engine import audio
            a = S.builtin_audio(sid, root(), [settings.root])
            tmp = p.with_name(f".{key}.{secrets.token_hex(3)}.wav")
            audio.write_wav(tmp, a.clip(-1, 1) if hasattr(a, "clip") else a)
            tmp.replace(p)
        return p
    p = S.file_of(e, root())
    if not p.exists():
        raise SoundError(404, "The sound file is missing")
    return p


def peaks_of(path: Path, bins: int) -> dict:
    S = sl()
    bins = max(100, min(2000, int(bins)))
    st = path.stat()
    key = hashlib.sha256(f"{path}:{st.st_mtime_ns}:{st.st_size}:{bins}".encode()).hexdigest()[:16]
    cp = cache_dir("peaks") / f"{key}.json"
    if cp.exists():
        try:
            return json.loads(cp.read_text())
        except ValueError:
            pass
    a, sr = S.read_wav(path)
    out = {"duration": round(len(a) / sr, 3), "peaks": S.peaks(a, bins)}
    cp.write_text(json.dumps(out))
    return out


def patch(sid: str, body: dict) -> dict:
    S = sl()
    check_sid(sid)
    if S.is_builtin(sid):
        raise SoundError(400, "Built-in sounds are read-only")
    rt = root()
    fields, errs = _validate_fields(body, partial=True)
    with S.locked(rt):
        doc = S.load_index(rt)
        e = doc["sounds"].get(sid)
        if e is None:
            raise unknown_sound(sid)
        if "origin" in body and body["origin"] is not None:
            origin, oerr = build_origin(body["origin"], fields.get("name") or e.get("name"), e.get("origin"))
            errs += oerr
        else:
            origin = None
        if errs:
            raise SoundError(400, errs[0]["message"], errors=errs)
        old_cat = e.get("category")
        e.update(fields)
        if origin is not None:
            e["origin"] = origin
        if fields.get("category") and fields["category"] != old_cat:
            _reprocess(e, old_cat, rt)
        e["updated"] = S.now_iso()
        e["bake"] = S.bake_of(e)
        e["credit_required"] = S.credit_required(e)
        if e["bake"] == "never":
            e["ai_catalog"] = False
        elif "ai_catalog" not in fields and origin is not None:
            e["ai_catalog"] = bool(e.get("ai_catalog", True))
        doc["sounds"][sid] = e
        S.write_index(rt, doc)
    _usage_cache.clear()
    return with_usage(S.get(sid, rt))


def _reprocess(e: dict, old_cat: str, rt: Path) -> None:
    """A category change re-processes files/<id>.wav from source/ with the stored edit (new target; the fades
    move to the new category's defaults when they were the old defaults)."""
    S = sl()
    ldir = S.lib_dir(rt)
    src = ldir / str(e.get("source") or f"source/{e['id']}.wav")
    if not src.exists():
        return
    a, _ = S.read_wav(src)
    cl = ldir / "source" / f"{e['id']}.cleaned.wav"
    c = S.read_wav(cl)[0] if cl.exists() else None
    edit = dict(e.get("edit") or {})
    ofi, ofo = S.default_fades(old_cat)
    if edit.get("fade_in_ms") in (None, ofi):
        edit["fade_in_ms"] = None
    if edit.get("fade_out_ms") in (None, ofo):
        edit["fade_out_ms"] = None
    if edit.get("use_cleaned") and c is None:
        edit["use_cleaned"] = False
    out, rep = process_edit(a, c, edit, e["category"])
    tmp = ldir / "files" / f".{e['id']}.tmp.wav"
    S.write_wav24(tmp, out)
    tmp.replace(ldir / "files" / f"{e['id']}.wav")
    e.update(duration=rep["duration"], peak_dbfs=rep["peak_dbfs"], lufs_m_max=rep["lufs_m_max"],
             lufs_i=rep["lufs_i"], onset_ms=rep["onset_ms"], sha256=S.file_sha(ldir / "files" / f"{e['id']}.wav"),
             edit=dict(rep["edit"]))


def _reedit_key(e: dict) -> str:
    """What a re-edit draft was made from: the saved sound's file and its edit. When the sound is saved again
    (from this draft or another one) the key changes and an old draft no longer counts as 'the open edit'."""
    return hashlib.sha256(json.dumps([e.get("sha256"), e.get("content_sha"), e.get("edit")], sort_keys=True,
                                     default=str).encode()).hexdigest()[:16]


def _open_reedit(sid: str, e: dict) -> dict | None:
    """The newest unfinished re-edit draft of this sound (made from its current version) -> meta, or None.
    Identical untouched copies left by earlier presses of Edit sound are removed (they add nothing)."""
    d = drafts_dir()
    key = _reedit_key(e)
    found = []
    for p in d.iterdir() if d.is_dir() else []:
        if not (p.is_dir() and DRAFT_RE.match(p.name)):
            continue
        try:
            m = draft_meta(p.name)
        except SoundError:
            continue
        if m.get("how") != "reedit" or m.get("replace") != sid:
            continue
        same = m.get("based_on") == key if m.get("based_on") else (
            m.get("content_sha") == e.get("content_sha") and (m.get("edit") or None) == (e.get("edit") or None))
        if same:
            found.append(m)
    if not found:
        return None
    found.sort(key=lambda x: -float(x.get("created") or 0))
    touched = [m for m in found if (m.get("edit") or None) != (e.get("edit") or None)]
    keep = touched[0] if touched else found[0]      # an edit in progress wins over an untouched copy
    for m in found:
        if m is not keep and (m.get("edit") or None) == (e.get("edit") or None):
            shutil.rmtree(_draft_path(m["draft_id"]), ignore_errors=True)
    if not keep.get("based_on"):
        keep["based_on"] = key
        _write_meta(keep["draft_id"], keep)
    return keep


def reedit(sid: str) -> dict:
    S = sl()
    e = get_entry(sid)
    if e.get("builtin"):
        raise SoundError(400, "Built-in sounds are read-only")
    ldir = S.lib_dir(root())
    src = ldir / str(e.get("source") or "")
    if not e.get("source") or not src.exists():
        raise SoundError(409, "The original of this sound is missing, so it cannot be re-edited")
    open_ = _open_reedit(sid, e)
    if open_ is not None:              # Edit sound pressed again: carry on with the open edit, never stack copies
        return {**draft_view(open_), "sound": open_.get("sound")}
    a, sr = S.read_wav(src)
    import numpy as np
    raw = (np.clip(a, -1, 32767 / 32768) * 32768).astype(np.int16).tobytes()
    res = {"audio": a, "content_sha": e.get("content_sha") or hashlib.sha256(raw).hexdigest(),
           "original_name": (e.get("origin") or {}).get("original_name") or f"{sid}.wav",
           "original_format": (e.get("origin") or {}).get("original_format"), "duration": round(len(a) / sr, 3),
           "sample_rate_in": sr, "channels_in": 1, "peak_dbfs": None, "clipped_fraction": None, "warnings": []}
    sug = {"name": e.get("name"), "category": e.get("category"), "tags": list(e.get("tags") or []),
           "has_voice": bool(e.get("has_voice"))}
    v = new_draft(res, "reedit", replace=sid, edit=e.get("edit"), suggest_over=sug)
    cl = ldir / "source" / f"{sid}.cleaned.wav"
    if cl.exists():
        shutil.copyfile(cl, _draft_path(v["draft_id"]) / "cleaned.wav")
        v["has_cleaned"] = True
    m = draft_meta(v["draft_id"])
    m["sound"] = {k: e.get(k) for k in ("name", "category", "tags", "genres", "description", "has_voice", "gain_db",
                                        "ai_catalog", "origin")}
    m["based_on"] = _reedit_key(e)
    if e.get("edit"):
        # the saved sound's own range: end None means "to the end of the original" (not the trim the app would
        # suggest for a new upload), so Save without touching anything keeps the sound as it is
        m["suggest"]["trim"] = [float(e["edit"].get("start") or 0.0),
                                float(e["edit"]["end"]) if e["edit"].get("end") is not None
                                else float(res["duration"])]
    _write_meta(v["draft_id"], m)
    return {**draft_view(m), "sound": m["sound"]}


def delete(sid: str, force: bool = False) -> dict:
    S = sl()
    check_sid(sid)
    if S.is_builtin(sid):
        raise SoundError(400, "Built-in sounds are read-only")
    rt = root()
    used = usage().get(sid) or []
    if used and not force:
        n = len(used)
        raise SoundError(409, f"Used in {n} reel{'s' if n != 1 else ''}", used_in=used)
    with S.locked(rt):
        doc = S.load_index(rt)
        e = doc["sounds"].pop(sid, None)
        if e is None:
            raise unknown_sound(sid)
        ldir = S.lib_dir(rt)
        t = ldir / "trash" / f"{sid}-{int(time.time())}"
        t.mkdir(parents=True, exist_ok=True)
        (t / "entry.json").write_text(json.dumps(e, indent=1))
        for rel in (e.get("file"), e.get("source"), f"source/{sid}.cleaned.wav"):
            if not rel:
                continue
            p = ldir / rel
            if p.exists():
                # keep the folder: files/<id>.wav and source/<id>.wav share a name, and one must not overwrite
                # the other (that lost the original, so a restored sound could not be edited again)
                dest = t / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(p), str(dest))
        S.write_index(rt, doc)
    _usage_cache.clear()
    return {"deleted": sid, "used_in": used}


def _trash_dirs(sid: str) -> list[Path]:
    d = sl().lib_dir(root()) / "trash"
    if not d.is_dir():
        return []
    out = [p for p in d.iterdir() if p.is_dir() and re.fullmatch(re.escape(sid) + r"-\d+", p.name)]
    return sorted(out, key=lambda p: int(p.name.rsplit("-", 1)[1]), reverse=True)


def trash() -> list[dict]:
    """Deleted sounds that can still be restored (newest first, one row per id: the newest copy is the one
    restore() brings back): [{id, name, deleted_at, days_left, used_in, can_restore}]. can_restore is False when a
    sound with the same id exists again."""
    S = sl()
    rt = root()
    d = S.lib_dir(rt) / "trash"
    if not d.is_dir():
        return []
    live = set((S.load_index(rt).get("sounds") or {}).keys())
    use = usage()
    seen: dict[str, dict] = {}
    for p in d.iterdir():
        if not p.is_dir():
            continue
        sid, _, ts = p.name.rpartition("-")
        if not sid or not ts.isdigit():
            continue
        try:
            e = json.loads((p / "entry.json").read_text())
        except (OSError, ValueError):
            continue
        t = int(ts)
        if sid in seen and seen[sid]["deleted_at"] >= t:
            continue
        left = config.SOUND_TRASH_DAYS - (time.time() - t) / 86400
        seen[sid] = {"id": sid, "name": e.get("name") or sid, "deleted_at": t, "days_left": max(0, int(left + .999)),
                     "used_in": use.get(sid) or [], "can_restore": sid not in live}
    return sorted(seen.values(), key=lambda r: -r["deleted_at"])


def restore(sid: str) -> dict:
    S = sl()
    check_sid(sid, builtin_ok=False)
    rt = root()
    with S.locked(rt):
        doc = S.load_index(rt)
        if sid in doc["sounds"]:
            raise SoundError(409, f"A sound with the id '{sid}' already exists")
        dirs = _trash_dirs(sid)
        if not dirs:
            raise SoundError(404, f"No deleted sound '{sid}'")
        t = dirs[0]
        e = json.loads((t / "entry.json").read_text())
        ldir = S.lib_dir(rt)
        for rel in (e.get("file"), e.get("source"), f"source/{sid}.cleaned.wav"):
            if not rel:
                continue
            got = t / rel if (t / rel).exists() else t / Path(rel).name     # (older trash: flat names)
            if got.exists():
                (ldir / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(got), str(ldir / rel))
        doc["sounds"][sid] = e
        S.write_index(rt, doc)
        shutil.rmtree(t, ignore_errors=True)
    _usage_cache.clear()
    return with_usage(S.get(sid, rt))


def sweep_trash() -> list[str]:
    d = sl().lib_dir(root()) / "trash"
    gone = []
    if not d.is_dir():
        return gone
    cutoff = time.time() - config.SOUND_TRASH_DAYS * 86400
    for p in d.iterdir():
        try:
            ts = int(p.name.rsplit("-", 1)[1])
        except (IndexError, ValueError):
            continue
        if ts < cutoff:
            shutil.rmtree(p, ignore_errors=True)
            gone.append(p.name)
    return gone


def startup() -> dict:
    out = {}
    try:
        out["drafts"] = sweep_drafts()
    except Exception:  # noqa: BLE001
        pass
    try:
        out["trash"] = sweep_trash()
    except Exception:  # noqa: BLE001
        pass
    return out


# ------------------------------------------------------------------ usage
_usage_cache: dict = {}
_usage_lock = threading.RLock()


def usage() -> dict[str, list[dict]]:
    """{sound id: [{ep, title, shots: [shot ids]}]} over episodes/ (cached by the files' names, mtimes, sizes)."""
    d = settings.episodes
    if not d.is_dir():
        return {}
    sig = [str(settings.root)]
    files = []
    for p in sorted(d.iterdir()):
        if p.suffix in store.EP_EXTS and not p.name.endswith(store.SIDECAR_SUFFIXES) and p.is_file():
            try:
                st = p.stat()
            except OSError:
                continue
            sig.append((p.name, st.st_mtime_ns, st.st_size))
            files.append(p)
    lib = sl().index(root())
    sig.append(tuple(sorted(lib)))
    key = tuple(sig)
    with _usage_lock:
        if _usage_cache.get("sig") == key:
            return _usage_cache["v"]
    out: dict[str, list[dict]] = {}
    for p in files:
        try:
            data = store.read_raw_file(p)
        except Exception:  # noqa: BLE001
            continue
        per: dict[str, list[str]] = {}
        nums: dict[str, list[int]] = {}   # the same shots as numbers (Shot 4), for the owner
        for i, s in enumerate(data.get("shots") or []):
            if not isinstance(s, dict):
                continue
            for x in s.get("sfx") or []:
                if not isinstance(x, dict):
                    continue
                sid = x.get("sound")
                if sid is None and x.get("name") in lib:
                    sid = x.get("name")
                if isinstance(sid, str):
                    per.setdefault(sid, [])
                    shot = str(s.get("id") or f"{i + 1:02d}")
                    if shot not in per[sid]:
                        per[sid].append(shot)
                        nums.setdefault(sid, []).append(i + 1)
        for sid, shots in per.items():
            out.setdefault(sid, []).append({"ep": p.stem, "title": data.get("title") or p.stem, "shots": shots,
                                            "shot_n": nums.get(sid) or []})
    with _usage_lock:
        _usage_cache.update(sig=key, v=out)
    return out


# ------------------------------------------------------------------ episode sfx edits (spec 4.4)
def _shot_index(ep: str, shot_id: str) -> tuple[Path, dict, int, dict]:
    p = store.episode_file(ep)
    if not p:
        raise store.NotFound(f"Episode '{ep}' not found")
    raw = store.read_raw_file(p)
    shots = raw.get("shots") if isinstance(raw.get("shots"), list) else []
    norm = store.load_episode(ep).get("shots") or []
    for i, s in enumerate(norm):
        if str(s.get("id")) == str(shot_id) and i < len(shots) and isinstance(shots[i], dict):
            return p, raw, i, s
    raise SoundError(404, f"Shot '{shot_id}' not found in {ep}")


def _norm_sfx_list(v) -> list[dict]:
    out = []
    for x in v or []:
        if isinstance(x, str):
            out.append({"name": x, "at": 0})
        elif isinstance(x, dict):
            out.append(dict(x))
    return out


def _builtin_label(bid: str) -> str | None:
    """The Library's name of a built-in sound ('Heartbeat (horror)'), so This reel and Library use one name."""
    S = sl()
    return next((str(b.get("name")) for b in S.builtins(root()) if b.get("id") == bid and b.get("name")), None)


def _sfx_row(i: int, x: dict, genre: str) -> dict:
    S = sl()
    sid = x.get("sound")
    lib = S.index(root())
    if x.get("file"):
        kind, label, bake, url = "file", str(x["file"]), "yes", None
    elif sid is not None:
        if S.is_builtin(sid):
            kind, label, bake = "sound", _builtin_label(sid) or str(sid), "yes"
            url = f"/api/sounds/{sid}/audio" if S.builtin_exists(sid, root()) else None
        else:
            e = lib.get(sid)
            kind = "sound"
            label = (e or {}).get("name") or str(sid)
            bake = S.bake_of(e) if e else "missing"
            url = f"/api/sounds/{sid}/audio?v={(e.get('sha256') or '')[:8]}" if e else None
    elif x.get("name") in lib:
        e = lib[x["name"]]
        kind, label, bake = "sound", e.get("name") or x["name"], S.bake_of(e)
        url = f"/api/sounds/{x['name']}/audio"
    else:
        n = x.get("name") or x.get("type")
        kind = "name" if x.get("name") else "recipe"
        label = str(n)
        bake = "yes"
        bid = f"builtin.{genre}.{n}"
        url = f"/api/sounds/{bid}/audio" if S.builtin_exists(bid, root()) else (
            f"/api/sounds/builtin.synth.{n}/audio" if S.builtin_exists(f"builtin.synth.{n}", root()) else None)
        if kind == "name":
            label = _builtin_label(bid) or _builtin_label(f"builtin.synth.{n}") or label
    return {"i": i, "kind": kind, "sound": sid, "name": x.get("name"), "file": x.get("file"), "label": label,
            "at": x.get("at", 0), "gain_db": x.get("gain_db"), "gain": x.get("gain"), "repeat": x.get("repeat"),
            "bake": bake, "playable_url": url}


def _char_name(cid) -> str:
    """The character's name as every other screen shows it ('Sharma Sir' for id 'sir')."""
    try:
        c = store.load_character(str(cid))
        return str((c or {}).get("name") or "").strip() or str(cid).replace("_", " ").title()
    except Exception:  # noqa: BLE001
        return str(cid).replace("_", " ").title()


def episode_sfx(ep: str) -> dict:
    data = store.load_episode(ep)
    S = sl()
    genre = data.get("genre") or "comedy"
    lib = S.index(root())
    shots, missing = [], []
    for n, s in enumerate(data.get("shots") or []):
        rows = [_sfx_row(i, x, genre) for i, x in enumerate(_norm_sfx_list(s.get("sfx")))]
        for r in rows:
            if r["sound"] and not S.is_builtin(r["sound"]) and r["sound"] not in lib and r["sound"] not in missing:
                missing.append(r["sound"])
        shots.append({"id": s.get("id"), "n": n + 1, "speaker": s.get("speaker"),
                      "speaker_name": _char_name(s.get("speaker")) if s.get("speaker") else None,
                      "dialogue": s.get("dialogue") if isinstance(s.get("dialogue"), str) else
                      (next(iter(s["dialogue"].values()), "") if isinstance(s.get("dialogue"), dict) else ""),
                      "sfx": rows})
    return {"genre": genre, "shots": shots, "sounds_missing": missing}


def _at_value(v) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise SoundError(400, "at must be a number of seconds (negative = from the end)")
    if not -60 <= x <= 60:
        raise SoundError(400, "at must be between -60 and 60 s")
    return round(x, 3)


def _gain_value(v) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise SoundError(400, "gain_db must be a number")
    if not -24 <= x <= 12:
        raise SoundError(400, "volume must be -24..+12 dB")
    return round(x, 2)


def _save_shot(ep: str, raw: dict, idx: int, sfx: list[dict]) -> dict:
    from . import director
    raw["shots"][idx]["sfx"] = sfx
    if not sfx:
        raw["shots"][idx].pop("sfx", None)
    warnings = store.save_episode(raw, ep)
    director.kick(ep)
    _usage_cache.clear()
    return {"warnings": warnings}


def add_sfx(ep: str, shot_id: str, body: dict) -> dict:
    S = sl()
    p, raw, idx, norm = _shot_index(ep, shot_id)
    genre = raw.get("genre") or "comedy"
    at = _at_value(body.get("at", 0))
    sid = body.get("sound")
    name = body.get("name")
    if bool(sid) == bool(name):
        raise SoundError(400, "Give a sound id or a built-in name")
    if sid:
        try:
            check_sid(str(sid))
        except SoundError:
            raise unknown_sound(str(sid), status=400)
        if S.is_builtin(sid):
            if not S.builtin_exists(sid, root()):
                raise unknown_sound(sid, "Built-in sound")
            if sid.split(".")[1] == "ambience":
                raise SoundError(404, f"Built-in sound '{sid}' cannot be added to a shot")
            g, n = sid.split(".")[1:]
            entry = {"name": n} if g in (genre, "synth") else {"sound": sid}
            dflt = 0.0
        else:
            e = S.get(sid, root())
            if e is None:
                raise unknown_sound(sid)
            entry = {"sound": sid}
            dflt = float(e.get("gain_db") or 0.0)
    else:
        n = str(name)
        known = set((eng.rooted("presets", "load_preset")(genre).get("sfx") or {})) | set(eng.get("audio").SFX_TYPES)
        if n not in known:
            near = nearest_sound(n, genre, sorted(known))
            raise SoundError(404, f"'{n}' is not a built-in sound of {genre}" + (
                f". Did you mean '{near.get('id') or near['name']}'?" if near else ""), did_you_mean=near)
        entry = {"name": n}
        dflt = 0.0
    entry["at"] = at
    g = _gain_value(body["gain_db"]) if body.get("gain_db") is not None else dflt
    if g:
        entry["gain_db"] = g
    sfx = _norm_sfx_list(raw["shots"][idx].get("sfx"))
    sfx.append(entry)
    out = _save_shot(ep, raw, idx, sfx)
    return {"shot": shot_id, "sfx": [_sfx_row(i, x, genre) for i, x in enumerate(sfx)], **out}


def _check_expect(x: dict, expect: dict | None) -> None:
    for k in ("sound", "name", "file"):
        if expect and expect.get(k) is not None and x.get(k) != expect.get(k):
            raise SoundError(409, "The reel changed meanwhile: reload and try again")


def edit_sfx(ep: str, shot_id: str, i: int, body: dict) -> dict:
    p, raw, idx, norm = _shot_index(ep, shot_id)
    genre = raw.get("genre") or "comedy"
    sfx = _norm_sfx_list(raw["shots"][idx].get("sfx"))
    if not 0 <= i < len(sfx):
        raise SoundError(404, "No such sound in this shot")
    _check_expect(sfx[i], body.get("expect") or {})
    if not body.get("expect"):
        raise SoundError(409, "Missing expect: reload and try again")
    if body.get("at") is not None:
        sfx[i]["at"] = _at_value(body["at"])
    if "gain_db" in body and body["gain_db"] is not None:
        g = _gain_value(body["gain_db"])
        if g:
            sfx[i]["gain_db"] = g
        else:
            sfx[i].pop("gain_db", None)
    out = _save_shot(ep, raw, idx, sfx)
    return {"shot": shot_id, "sfx": [_sfx_row(j, x, genre) for j, x in enumerate(sfx)], **out}


def remove_sfx(ep: str, shot_id: str, i: int, expect: dict) -> dict:
    p, raw, idx, norm = _shot_index(ep, shot_id)
    genre = raw.get("genre") or "comedy"
    sfx = _norm_sfx_list(raw["shots"][idx].get("sfx"))
    if not 0 <= i < len(sfx):
        raise SoundError(404, "No such sound in this shot")
    if not any(v for v in expect.values()):
        raise SoundError(409, "Missing expect: reload and try again")
    _check_expect(sfx[i], expect)
    sfx.pop(i)
    out = _save_shot(ep, raw, idx, sfx)
    return {"shot": shot_id, "sfx": [_sfx_row(j, x, genre) for j, x in enumerate(sfx)], **out}


def drop_missing_sound(ep: str, sid: str) -> dict:
    """Take a sound that is NOT in My sounds any more (deleted, maybe past its 30 days) out of every shot of a
    reel: the other way back besides Restore sound. Works on the raw file, because the reel cannot be loaded while
    it names a missing sound. A sound that exists is refused (remove it per shot in Sounds > This reel)."""
    store.check_slug(ep, "episode id")
    check_sid(sid, builtin_ok=False)
    if sid in (sl().load_index(root()).get("sounds") or {}):
        raise SoundError(409, "This sound is in My sounds: remove it from its shots in Sounds > This reel")
    p = store.episode_file(ep)
    if not p:
        raise store.NotFound(f"Episode '{ep}' not found")
    raw = store.read_raw_file(p)
    n = 0
    for s in raw.get("shots") or []:
        if isinstance(s, dict) and isinstance(s.get("sfx"), list):
            keep = [x for x in s["sfx"] if not (isinstance(x, dict) and x.get("sound") == sid)]
            n += len(s["sfx"]) - len(keep)
            if keep:
                s["sfx"] = keep
            else:
                s.pop("sfx")
    if not n:
        raise SoundError(404, f"This reel does not use the sound '{sid}'")
    from . import director
    warnings = store.save_episode(raw, ep)
    director.kick(ep)
    _usage_cache.clear()
    return {"episode": ep, "sound": sid, "removed": n, "warnings": warnings}


def cues(ep: str, variant: str = "uncensored") -> dict:
    store.check_slug(ep, "episode id")
    v = store.video_path(ep, variant)
    plan = v.with_name(v.stem + ".sound.json")
    ct = v.with_name(v.stem + ".cues.txt")
    cr = v.with_name(v.stem + ".credits.txt")
    if not (plan.exists() or ct.exists() or cr.exists() or v.exists()):
        raise SoundError(404, "Not rendered yet")
    info = {}
    if plan.exists():
        try:
            info = json.loads(plan.read_text())
        except ValueError:
            info = {}
    return {"cues": info.get("cues") or [], "credits": info.get("credits") or [],
            "cues_text": ct.read_text() if ct.exists() else "", "credits_text": cr.read_text() if cr.exists() else ""}


def to_dict(x) -> dict:
    return x if isinstance(x, dict) else {}


__all__ = ["SoundError", "UnsafeError", "yaml"]
