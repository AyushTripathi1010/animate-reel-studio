"""Characters and their voices across reels: My voices (starred library voices), voice identity and persona,
the roster (role + domain tags) and the uniqueness rule. docs/CAST_SPEC.md 2 and 5.

One global voice per character: voices/<cid>.wav (D1). Nothing here writes characters/*.yaml.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

import yaml

from . import records, reels, store, voicefx
from .config import settings
from .safety import SLUG_RE, UnsafeError, check_slug, safe_join

_lock = threading.RLock()
MAX_TAGS = 12
MAX_ROLE = 40


# ------------------------------------------------------------------ library + My voices
def library() -> list[dict]:
    """voicefx.library(): every entry has `persona` (entry field, else the first token of the id)."""
    return voicefx.library()


def my_voices_path() -> Path:
    return safe_join(settings.voices, "_my_voices.json")


def load_my_voices() -> list[str]:
    p = my_voices_path()
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        return []
    ids = d.get("starred") if isinstance(d, dict) else None
    return list(dict.fromkeys(i for i in ids or [] if isinstance(i, str) and voicefx.LIB_ID_RE.match(i)))


def save_my_voices(ids: list[str]) -> None:
    p = my_voices_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(".my_voices.tmp")
    tmp.write_text(json.dumps({"version": 1, "starred": list(dict.fromkeys(ids)), "updated": time.time()}, indent=1))
    tmp.replace(p)


def my_voices_state(lib: list[dict] | None = None) -> dict:
    """{my_voices: [id present], missing: [id starred but no entry / file]} in starred order."""
    lib = lib if lib is not None else library()
    have = {v["id"] for v in lib}
    starred = load_my_voices()
    return {"my_voices": [i for i in starred if i in have], "missing": [i for i in starred if i not in have]}


def set_star(lid: str, starred: bool) -> dict:
    voicefx.check_lib_id(lid)
    with _lock:
        ids = load_my_voices()
        if starred:
            voicefx.library_entry(lid)  # 404 when there is no such voice (unstarring always works)
            if lid not in ids:
                ids.append(lid)
        else:
            ids = [i for i in ids if i != lid]
        save_my_voices(ids)
    return my_voices_state()


# ------------------------------------------------------------------ voice identity
def lib_sha_index(lib: list[dict] | None = None) -> dict[str, str]:
    """{sha1 of the library wav: id} (sha1 cached by path + mtime + size)."""
    out = {}
    for e in lib if lib is not None else library():
        try:
            sha = records.sha1_cached(voicefx.library_wav(e["id"]))
        except UnsafeError:
            continue
        if sha and sha not in out:
            out[sha] = e["id"]
    return out


class Lib:
    """The library, its sha index and personas, loaded once per request."""

    def __init__(self):
        self.entries = library()
        self.by_id = {e["id"]: e for e in self.entries}
        self.sha = lib_sha_index(self.entries)

    def persona(self, lid: str | None) -> str | None:
        if not lid:
            return None
        e = self.by_id.get(lid)
        return e["persona"] if e else lid.split("_")[0]


def voice_key_for(sha: str | None, meta: dict, lib: Lib) -> str | None:
    if not sha:
        return None
    lid = meta.get("library_id")
    if lid and lid in lib.by_id and lib.sha.get(sha) == lid:
        return f"lib:{lid}"
    if sha in lib.sha:
        return f"lib:{lib.sha[sha]}"
    return f"file:{sha[:16]}"


def persona_for(key: str | None, meta: dict, lib: Lib) -> str | None:
    if not key:
        return None
    if key.startswith("lib:"):
        return lib.persona(key[4:])
    # a tweaked / edited library voice keeps the library voice's speaker
    return lib.persona(meta.get("library_id") or meta.get("persona_of"))


SOURCE_NAMES = {"svara": "Svara", "upload": "Uploaded voice", "fx": "Tweaked voice", "library": "Library voice"}


def voice_name(key: str | None, meta: dict, lib: Lib) -> str | None:
    if not key:
        return None
    if key.startswith("lib:"):
        return (lib.by_id.get(key[4:]) or {}).get("name") or key[4:]
    if meta.get("library_name"):
        return str(meta["library_name"]) + (" · tweaked" if meta.get("source") == "fx" else "")
    if meta.get("source") == "svara" and meta.get("speaker"):
        return f"Svara · {meta['speaker']}"
    return SOURCE_NAMES.get(meta.get("source") or "", "Own voice")


def voice_info(cid: str, lib: Lib | None = None, meta: dict | None = None) -> dict:
    """{key, persona, library_id, name, in_library, locked, exists, mtime}."""
    lib = lib or Lib()
    meta = meta if meta is not None else store.voice_meta(cid)
    sha = records.sha1_cached(store.voice_wav(cid)) if meta.get("exists") else None
    key = voice_key_for(sha, meta, lib)
    lid = key[4:] if key and key.startswith("lib:") else meta.get("library_id")
    return {"key": key, "persona": persona_for(key, meta, lib), "library_id": lid,
            "name": voice_name(key, meta, lib), "in_library": bool(key and key.startswith("lib:")),
            "locked": bool(meta.get("locked")), "exists": bool(meta.get("exists")), "mtime": meta.get("mtime")}


def voice_index(lib: Lib | None = None) -> dict[str, dict]:
    """voice_info for every character."""
    lib = lib or Lib()
    out = {}
    try:
        cids = store.list_characters()
    except Exception:  # noqa: BLE001
        cids = []
    for cid in cids:
        try:
            out[cid] = voice_info(cid, lib)
        except Exception:  # noqa: BLE001
            continue
    return out


def char_name(cid: str) -> str:
    try:
        return store.load_character(cid).get("name") or cid.title()
    except Exception:  # noqa: BLE001
        return cid.title()


# ------------------------------------------------------------------ uniqueness (D4, spec 5.1)
def voice_status(cid: str, key: str | None, persona: str | None, vidx: dict[str, dict],
                 idx: dict[str, dict] | None = None) -> dict:
    """What giving character `cid` the voice `key` (persona `persona`) would mean:
        blocked_by       [{id, name, reel, reel_title}]  another cast member of a reel cid is in has this voice (409)
        same_persona_as  [{id, name, reel, reel_title}]  ... has a variant of the same speaker (warning)
        also_voice_of    [{id, name}]                    a character outside cid's reels has this voice (warning)
        current          the character already has this voice
    One function for the picker labels and the API check, so they never disagree."""
    idx = idx if idx is not None else reels.reel_index()
    blocked, same, near = [], [], set()
    for ep, r in idx.items():
        ids = [c["id"] for c in r["cast"]]
        if cid not in ids:
            continue
        for d in ids:
            if d == cid:
                continue
            near.add(d)
            v = vidx.get(d) or {}
            hit = {"id": d, "name": char_name(d), "reel": ep, "reel_title": r["title"]}
            if key and v.get("key") == key:
                if all(b["id"] != d for b in blocked):
                    blocked.append(hit)
            elif persona and v.get("persona") == persona and all(s["id"] != d for s in same):
                same.append(hit)
    also = [{"id": e, "name": char_name(e)} for e, v in vidx.items()
            if e != cid and e not in near and key and v.get("key") == key]
    cur = (vidx.get(cid) or {}).get("key")
    return {"blocked_by": blocked, "same_persona_as": same, "also_voice_of": also,
            "current": bool(key) and cur == key}


def status_warnings(st: dict) -> list[str]:
    w = [f"Same speaker as {s['name']}" for s in st.get("same_persona_as") or []]
    if st.get("also_voice_of"):
        w.append("Also " + ", ".join(f"{a['name']}'s" for a in st["also_voice_of"]) + " voice in other reels")
    return w


def conflict_message(st: dict) -> str:
    b = st["blocked_by"][0]
    return f"Already {b['name']}'s voice ({b['reel_title']})"


def library_status(cids: list[str], lib: Lib | None = None, vidx: dict | None = None) -> dict[str, dict[str, dict]]:
    """{cid: {library id: voice_status}} for GET /api/voice-library?for=..."""
    lib = lib or Lib()
    vidx = vidx if vidx is not None else voice_index(lib)
    idx = reels.reel_index()
    return {cid: {e["id"]: voice_status(cid, f"lib:{e['id']}", e["persona"], vidx, idx) for e in lib.entries}
            for cid in cids}


# ------------------------------------------------------------------ roster (roster/roster.yaml)
_roster_cache: dict = {"key": None, "v": None}


def roster_path() -> Path:
    return safe_join(settings.roster, "roster.yaml")


def load_roster() -> dict[str, dict]:
    """{cid: {role, tags}} (cached by mtime). Entries are cleaned; a broken file reads as empty."""
    p = roster_path()
    try:
        st = p.stat()
        key = (str(p), st.st_mtime_ns, st.st_size)
    except OSError:
        return {}
    with _lock:
        if _roster_cache["key"] == key:
            return _roster_cache["v"]
    try:
        d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        d = {}
    chars = d.get("characters") if isinstance(d, dict) else None
    out = {}
    for cid, e in (chars or {}).items():
        if not isinstance(cid, str) or not SLUG_RE.match(cid) or not isinstance(e, dict):
            continue
        tags = [t for t in e.get("tags") or [] if isinstance(t, str) and SLUG_RE.match(t)][:MAX_TAGS]
        role = e.get("role")
        out[cid] = {"role": str(role)[:MAX_ROLE] if role else None, "tags": list(dict.fromkeys(tags))}
    with _lock:
        _roster_cache.update(key=key, v=out)
    return out


def _write_roster(entries: dict[str, dict]) -> None:
    p = roster_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    body = {"version": 1, "characters": {cid: {"role": e.get("role"), "tags": e.get("tags") or []}
                                          for cid, e in entries.items()}}
    tmp = p.with_name(".roster.tmp")
    tmp.write_text("# Characters: role + domain tags (edited in the Studio's Characters dialog).\n"
                   + yaml.safe_dump(body, sort_keys=False, allow_unicode=True), encoding="utf-8")
    tmp.replace(p)


def clean_role(role) -> str | None:
    if role is None:
        return None
    if not isinstance(role, str):
        raise UnsafeError("role must be text")
    role = "".join(ch for ch in role if ch.isprintable()).strip()
    if len(role) > MAX_ROLE:
        raise UnsafeError(f"role is too long (max {MAX_ROLE} characters)")
    return role or None


def clean_tags(tags) -> list[str]:
    if not isinstance(tags, list):
        raise UnsafeError("tags must be a list")
    out = []
    for t in tags:
        if not isinstance(t, str):
            raise UnsafeError("tags must be text")
        t = t.strip().lower().replace(" ", "_")
        check_slug(t, "tag")
        out.append(t)
    out = list(dict.fromkeys(out))
    if len(out) > MAX_TAGS:
        raise UnsafeError(f"at most {MAX_TAGS} tags")
    return out


def update_roster(cid: str, *, tags=None, role=None, set_role: bool = False) -> dict:
    check_slug(cid, "character id")
    if not store.character_file(cid).exists():
        raise store.NotFound(f"Character '{cid}' not found")
    new_tags = clean_tags(tags) if tags is not None else None
    new_role = clean_role(role) if set_role else None
    with _lock:
        entries = {k: dict(v) for k, v in load_roster().items()}
        e = entries.setdefault(cid, {"role": None, "tags": []})
        if new_tags is not None:
            e["tags"] = new_tags
        if set_role:
            e["role"] = new_role
        _write_roster(entries)
        _roster_cache.update(key=None, v=None)
    return roster_row(cid)


def drop_roster_entry(cid: str) -> None:
    with _lock:
        entries = load_roster()
        if cid in entries:
            _write_roster({k: v for k, v in entries.items() if k != cid})
            _roster_cache.update(key=None, v=None)


def roster_tags() -> list[str]:
    tags: list[str] = []
    for e in load_roster().values():
        tags += e["tags"]
    return list(dict.fromkeys(tags))


def character_card(cid: str) -> dict:
    """Name, description (v2.personality), kind and look hash from characters/<cid>.yaml (read-only)."""
    from .records import hash_obj
    try:
        c = store.load_character(cid)
    except Exception:  # noqa: BLE001
        return {"name": cid.title(), "description": None, "kind": None, "look": None}
    v2 = c.get("v2") if isinstance(c.get("v2"), dict) else {}
    desc = v2.get("personality") or c.get("description")
    return {"name": c.get("name") or cid.title(), "description": str(desc)[:200] if desc else None,
            "kind": c.get("kind"), "look": hash_obj({k: v for k, v in c.items() if k != "voice"})[:10]}


def roster_row(cid: str, lib: Lib | None = None, reels_of: dict[str, list[str]] | None = None,
               ros: dict | None = None) -> dict:
    lib = lib or Lib()
    ros = ros if ros is not None else load_roster()
    e = ros.get(cid) or {"role": None, "tags": []}
    if reels_of is None:
        reels_of = {cid: reels.reels_using(cid)}
    return {"id": cid, **character_card(cid), "role": e["role"], "tags": e["tags"],
            "voice": voice_info(cid, lib), "reels": reels_of.get(cid, [])}


def roster() -> dict:
    lib = Lib()
    ros = load_roster()
    try:
        cids = store.list_characters()
    except Exception:  # noqa: BLE001
        cids = []
    idx = reels.reel_index()
    reels_of: dict[str, list[str]] = {}
    for ep, r in idx.items():
        for c in r["cast"]:
            reels_of.setdefault(c["id"], []).append(ep)
    return {"domains": [{k: d[k] for k in ("id", "label", "genre", "languages", "brief")} for d in reels.domains()],
            "tags": roster_tags(),
            "characters": [roster_row(c, lib, reels_of, ros) for c in cids],
            "orphans": [c for c in ros if c not in cids]}
