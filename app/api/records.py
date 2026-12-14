"""Fingerprints, freshness records and the studio state file.

Records (JSON next to the audio they describe):
    clean/<ep>/<lid>.json      {src_sha1 (raw), cfg_hash, style, engine, v}
    converted/<ep>/<lid>.json  {src_kind: clean|raw, src_sha1, voice_sha1, voice_style, speaker, engine,
                                opts_hash, legacy?}
    videos/<ep>/render.json    {<variant>: {episode_sha, chars_sha, preset_sha, audio: {lid: sha1},
                                            audio_kind, renderer_v, finished}}
State:
    state/studio.json          {last_episode, autopilot: {ep: {on, process, render}}, paused: {"ep:stage": fp},
                                accepted: {ep: {lid: raw_sha1}}, failed: {"ep:stage:lid": {fp, error, time}}}
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from pathlib import Path

from .config import settings

_cache_lock = threading.Lock()
_sha_cache: dict[str, tuple[int, int, str]] = {}
_q_cache: dict[str, tuple[int, int, dict]] = {}


def _key(path: Path) -> tuple[str, int, int] | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return str(path), st.st_mtime_ns, st.st_size


def sha1_cached(path: Path) -> str | None:
    """sha1 of a file, cached in memory by (path, mtime_ns, size). None when the file is missing."""
    k = _key(path)
    if k is None:
        return None
    with _cache_lock:
        hit = _sha_cache.get(k[0])
        if hit and hit[:2] == k[1:]:
            return hit[2]
    h = hashlib.sha1()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except OSError:
        return None
    digest = h.hexdigest()
    with _cache_lock:
        if len(_sha_cache) > 20000:
            _sha_cache.clear()
        _sha_cache[k[0]] = (k[1], k[2], digest)
    return digest


def quality_cached(path: Path) -> dict | None:
    """safety.audio_quality, cached like sha1_cached."""
    from .safety import WARNING_TEXT, audio_quality
    k = _key(path)
    if k is None:
        return None
    with _cache_lock:
        hit = _q_cache.get(k[0])
        if hit and hit[:2] == k[1:]:
            return dict(hit[2])
    try:
        q = audio_quality(path)
        q["messages"] = [WARNING_TEXT.get(w, w) for w in q["warnings"]]
    except Exception as e:  # noqa: BLE001
        q = {"warnings": ["unreadable"], "messages": [f"Cannot read file: {e}"]}
    with _cache_lock:
        if len(_q_cache) > 20000:
            _q_cache.clear()
        _q_cache[k[0]] = (k[1], k[2], q)
    return dict(q)


def hash_obj(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


# ------------------------------------------------------------------ json files
def read_json(path: Path) -> dict | None:
    try:
        d = json.loads(Path(path).read_text())
        return d if isinstance(d, dict) else None
    except Exception:  # noqa: BLE001
        return None


def write_json(path: Path, data: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True, default=str))
    os.replace(tmp, path)


def record_path(wav: Path) -> Path:
    return Path(wav).with_suffix(".json")


def read_record(wav: Path) -> dict | None:
    return read_json(record_path(wav))


def write_record(wav: Path, rec: dict) -> None:
    write_json(record_path(wav), rec)


def drop_record(wav: Path) -> None:
    record_path(wav).unlink(missing_ok=True)


# ------------------------------------------------------------------ studio state
_state_lock = threading.RLock()
STATE_DEFAULT = {"last_episode": None, "autopilot": {}, "paused": {}, "accepted": {}, "failed": {}}


def state_file() -> Path:
    return settings.state / "studio.json"


def load_state() -> dict:
    with _state_lock:
        d = read_json(state_file()) or {}
        out = {k: (json.loads(json.dumps(v)) if isinstance(v, (dict, list)) else v) for k, v in STATE_DEFAULT.items()}
        for k, v in d.items():
            if k in out and isinstance(out[k], dict) and not isinstance(v, dict):
                continue
            out[k] = v
        if isinstance(out.get("accepted"), dict):  # spec draft stored lists; keep only {lid: sha}
            out["accepted"] = {ep: (v if isinstance(v, dict) else {}) for ep, v in out["accepted"].items()}
        return out


def update_state(fn) -> dict:
    """fn(state) mutates the state in place; written atomically under a lock. Returns the new state."""
    with _state_lock:
        st = load_state()
        fn(st)
        write_json(state_file(), st)
        return st


def autopilot(ep: str, st: dict | None = None) -> dict:
    st = st or load_state()
    a = (st.get("autopilot") or {}).get(ep) or {}
    return {"on": bool(a.get("on", False)), "process": bool(a.get("process", True)),
            "render": bool(a.get("render", True))}


def failed_memo(st: dict, ep: str, stage: str, lid: str) -> dict | None:
    return (st.get("failed") or {}).get(f"{ep}:{stage}:{lid}")


def is_failed(st: dict, ep: str, stage: str, lid: str, fp: str) -> bool:
    m = failed_memo(st, ep, stage, lid)
    return bool(m and m.get("fp") == fp)


def set_failed(ep: str, stage: str, entries: dict[str, tuple[str, str]]) -> None:
    """entries: {lid: (fp, error)}."""
    if not entries:
        return

    def fn(st):
        f = st.setdefault("failed", {})
        for lid, (fp, err) in entries.items():
            f[f"{ep}:{stage}:{lid}"] = {"fp": fp, "error": (err or "")[:400], "time": time.time()}
    update_state(fn)


def clear_failed(ep: str, stage: str | None = None, lines: list[str] | None = None) -> None:
    def fn(st):
        f = st.setdefault("failed", {})
        for k in list(f):
            e, s, lid = (k.split(":", 2) + ["", ""])[:3]
            if e == ep and (stage is None or s == stage) and (lines is None or lid in lines):
                del f[k]
    update_state(fn)
