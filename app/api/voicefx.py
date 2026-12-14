"""Voice tweak FX glue: loads workers/voice_fx.py (pure DSP, runs in this process) and the voice library.

Per-character line effect: voices/<cid>.json  fx: {preset, params} | null  (store.voice_meta normalises it and
adds fx_hash). The hash is part of each converted line's fingerprint (pipeline.conv_expect), so changing the effect
redoes only that character's lines, and only the effect step when the dry Seed-VC output is still there
(converted/<ep>/.dry/<lid>.wav).

Voice library (read-only): voices/library/library.json + voices/library/<id>.wav. Both: docs/VOICE_FX.md.
"""
from __future__ import annotations

import importlib.util
import json
import re
import threading
from pathlib import Path

from .config import settings
from .safety import UnsafeError, check_slug, safe_join

_mod = None
_mod_lock = threading.Lock()


def lib():
    """workers/voice_fx.py as a module (loaded once)."""
    global _mod
    with _mod_lock:
        if _mod is None:
            p = settings.workers / "voice_fx.py"
            spec = importlib.util.spec_from_file_location("reel_voice_fx", p)
            m = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(m)  # type: ignore[union-attr]
            _mod = m
        return _mod


def normalise(spec) -> dict | None:
    """A stored or requested effect -> {preset, params} | None. Raises UnsafeError (400) when invalid."""
    try:
        return lib().normalise_spec(spec)
    except lib().FxError as e:
        raise UnsafeError(str(e))


def fx_hash(spec) -> str | None:
    try:
        return lib().fx_hash(spec)
    except Exception:  # noqa: BLE001  (a broken stored effect counts as none)
        return None


def stored(meta_fx) -> tuple[dict | None, str | None]:
    """(spec, hash) for the fx field of voices/<cid>.json; invalid or no-op effects are None."""
    try:
        spec = lib().normalise_spec(meta_fx)
    except Exception:  # noqa: BLE001
        return None, None
    h = fx_hash(spec)
    return (spec, h) if h else (None, None)


def presets() -> dict:
    m = lib()
    return {"presets": m.listing(),
            "params": {k: {"default": v[0], "min": v[1], "max": v[2]} for k, v in m.PARAMS.items()},
            "spaces": list(m.SPACES), "colors": list(m.COLORS), "version": m.FX_VERSION}


def line_only(spec) -> bool:
    """Reverb or a colour: an effect for lines, refused for a reference voice."""
    return bool(spec) and lib().has_space(lib().resolve(spec))


def apply(src: Path, dest: Path, spec, max_seconds: float | None = None) -> dict:
    try:
        return lib().apply(src, dest, spec, max_seconds)
    except lib().FxError as e:
        raise UnsafeError(str(e))


# ------------------------------------------------------------------ voice library
LIB_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
LIB_FIELDS = ("name", "description", "gender", "age", "style", "language", "licence", "source", "persona")


def library_dir() -> Path:
    return settings.voices / "library"


def check_lib_id(lid: str) -> str:
    if not isinstance(lid, str) or not LIB_ID_RE.match(lid):
        raise UnsafeError("library id: use lowercase letters, digits, _ or -")
    return lid


def library_wav(lid: str) -> Path:
    return safe_join(library_dir(), check_lib_id(lid) + ".wav")


def library() -> list[dict]:
    """Entries of voices/library/library.json whose audio file exists."""
    try:
        data = json.loads((library_dir() / "library.json").read_text())
    except (OSError, ValueError):
        return []
    rows = data.get("voices") if isinstance(data, dict) else data
    out = []
    seen = set()
    for v in rows if isinstance(rows, list) else []:
        if not isinstance(v, dict) or not isinstance(v.get("id"), str) or not LIB_ID_RE.match(v["id"]):
            continue
        if v["id"] in seen:
            continue
        try:
            p = library_wav(v["id"])
        except UnsafeError:
            continue
        if not p.is_file():
            continue
        seen.add(v["id"])
        e = {"id": v["id"], **{k: (str(v.get(k)) if v.get(k) is not None else None) for k in LIB_FIELDS}}
        e["name"] = e["name"] or v["id"]
        e["persona"] = e["persona"] or v["id"].split("_")[0]   # variants of one speaker share it (abhay_young*)
        e["tags"] = [str(t) for t in v.get("tags") or [] if isinstance(t, (str, int))][:12]
        e["credit"] = str(v["credit"]) if v.get("credit") else None
        e["seconds"] = v.get("seconds") if isinstance(v.get("seconds"), (int, float)) else None
        e["mtime"] = p.stat().st_mtime
        out.append(e)
    return out


def library_entry(lid: str) -> dict:
    check_lib_id(lid)
    e = next((v for v in library() if v["id"] == lid), None)
    if e is None:
        from .store import NotFound
        raise NotFound(f"Library voice '{lid}' not found")
    return e


def check_cid(cid: str) -> str:
    return check_slug(cid, "character id")
