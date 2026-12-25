"""One loader for every data registry (architecture.md section 2.2).

A registry is a family of small YAML files, one entry per file:

    engine/library/<family>/<id>.yaml      shipped with the engine (tracked)
    library/_user/<family>/<id>.yaml       user-made entries (same format)
    <pack>/library/<family>/<id>.yaml      written by the pack importer (extra roots, see set_roots)

The first file found for an id wins (engine first, so a pack cannot replace a built-in). Entries are read with
`yaml.safe_load` only (no expressions, no code, no file paths), checked by the family's own checker (registered
with `register`), cached by file mtime, and given a status: an entry whose `needs:` are not all in `features()` is
`planned` (its `fallback:` id is used instead). Loading never crashes: a broken file is skipped with a warning,
an unknown key is ignored with a warning, an unknown id falls back to the nearest one (`nearest`).

Families today: items (engine/items.py). Clips, outfits, screens and recipes plug in the same way later.
"""
from __future__ import annotations

import difflib
import re
import time
from pathlib import Path

import yaml

ENGINE_DIR = Path(__file__).resolve().parent / "library"
ROOT = Path(__file__).resolve().parent.parent
ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")

# features the engine has (an entry's `needs:` are checked against these)
FEATURES = {"shapes", "held", "two-hand", "worn", "mouth", "back", "wrist", "placed", "physics", "give"}

_CHECKERS = {}           # family -> fn(raw dict, id, warns) -> normalised entry dict (or None: rejected)
_CACHE = {}              # family -> (stamp, {id: entry}, [warnings])
_EXTRA = []              # extra roots (packs) searched after the user folder
_SEEN = {}               # family -> monotonic time of the last file scan (rescanned at most every RESCAN s)
RESCAN = 2.0


def features():
    return set(FEATURES)


def register(family, checker):
    """A family module registers its entry checker (called on load, after the common keys are read)."""
    _CHECKERS[family] = checker
    _CACHE.pop(family, None)
    _SEEN.pop(family, None)


def set_roots(extra=()):
    """Extra roots searched after the engine and user folders (pack folders holding library/<family>/)."""
    _EXTRA[:] = [Path(p) for p in extra or ()]
    _CACHE.clear()
    _SEEN.clear()


def dirs(family):
    out = [ENGINE_DIR / family, ROOT / "library" / "_user" / family]
    out += [p / "library" / family for p in _EXTRA]
    return out


def _files(family):
    seen = {}
    for d in dirs(family):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.yaml")):
            if p.stem.startswith("_"):
                continue
            seen.setdefault(p.stem, p)
    return seen


def _stamp(files):
    return tuple(sorted((k, str(p), p.stat().st_mtime_ns) for k, p in files.items()))


def canon(word):
    """A name as an id: lower case, spaces and underscores to hyphens."""
    return re.sub(r"[\s_]+", "-", str(word or "").strip().lower())


def _common(raw, fid, warns):
    eid = canon(raw.get("id") or fid)
    if eid != fid:
        warns.append(f"{fid}: id '{raw.get('id')}' differs from the file name (the file name is used)")
        eid = fid
    al = raw.get("aliases") or []
    if not isinstance(al, list):
        warns.append(f"{fid}: aliases must be a list (ignored)")
        al = []
    needs = raw.get("needs") or []
    if not isinstance(needs, list):
        needs = [needs]
    miss = [str(n) for n in needs if str(n) not in FEATURES]
    return {"id": eid, "aliases": [canon(a) for a in al if isinstance(a, (str, int))],
            "summary": str(raw.get("summary") or ""), "needs": [str(n) for n in needs],
            "status": "planned" if miss else "ready", "missing": miss,
            "fallback": canon(raw["fallback"]) if raw.get("fallback") else None}


def load(family):
    """-> {id: entry} of a family (cached by file mtimes; the folders are rescanned at most every RESCAN s)."""
    hit = _CACHE.get(family)
    now = time.monotonic()
    if hit is not None and now - _SEEN.get(family, -1e9) < RESCAN:
        return hit[1]
    _SEEN[family] = now
    files = _files(family)
    st = _stamp(files)
    if hit is not None and hit[0] == st:
        return hit[1]
    out, warns = {}, []
    chk = _CHECKERS.get(family)
    for fid, p in files.items():
        if not ID_RE.match(fid):
            warns.append(f"{p.name}: file name is not a valid id (a-z, 0-9, '-'; skipped)")
            continue
        try:
            raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception as ex:     # noqa: BLE001
            warns.append(f"{p.name}: not valid YAML ({str(ex).splitlines()[0][:80]}; skipped)")
            continue
        if not isinstance(raw, dict):
            warns.append(f"{p.name}: not a mapping (skipped)")
            continue
        e = _common(raw, fid, warns)
        e["path"] = str(p)
        e["origin"] = "engine" if p.is_relative_to(ENGINE_DIR) else "user"
        if chk is not None:
            e2 = chk(raw, e, warns)
            if e2 is None:
                continue
            e = e2
        out[fid] = e
    _CACHE[family] = (st, out, warns)
    return out


def warnings(family):
    load(family)
    return list(_CACHE[family][2])


def get(family, eid):
    return load(family).get(canon(eid)) if eid is not None else None


def ids(family_, status=None, **flags):
    """Ids of a family in their listing order (entry `sort`, then id); `flags` keep entries whose key is truthy
    (or equal to the given non-bool value)."""
    ent = load(family_)
    out = []
    for k, e in sorted(ent.items(), key=lambda kv: (kv[1].get("sort", 1000), kv[0])):
        if status and e.get("status") != status:
            continue
        ok = True
        for f, want in flags.items():
            v = e.get(f)
            if (bool(v) != want) if isinstance(want, bool) else (v != want):
                ok = False
                break
        if ok:
            out.append(k)
    return out


def alias_map(family):
    """{alias: id} of a family (ids map to themselves)."""
    m = {}
    for k, e in load(family).items():
        m.setdefault(k, k)
        for a in e.get("aliases") or []:
            m.setdefault(a, k)
    return m


def nearest(family, word, pool=None, cutoff=.72):
    """-> (id, how) for a name: exact, alias, or the closest id/alias (difflib >= cutoff); (None, None) if none.
    pool limits the answer to those ids."""
    if word is None:
        return None, None
    w = canon(word)
    m = alias_map(family)
    if pool is not None:
        pool = set(pool)
        m = {k: v for k, v in m.items() if v in pool}
    if w in m:
        return m[w], ("exact" if m[w] == w else "alias")
    w2 = w.replace("-", "")
    for k, v in m.items():
        if k.replace("-", "") == w2:
            return v, "alias"
    for g in difflib.get_close_matches(w, list(m), n=6, cutoff=cutoff):
        # a short name (<= 4 letters) only stands for a word of about its own length: 'pan' is not 'piano'
        if len(g) <= 4 and abs(len(g) - len(w)) > 1:
            continue
        return m[g], "nearest"
    return None, None


def catalog(family):
    """Catalog rows (id, summary, status, aliases and the family's own catalog fields)."""
    out = []
    for k in ids(family):
        e = load(family)[k]
        row = {"id": k, "summary": e.get("summary", ""), "status": e.get("status", "ready")}
        if e.get("aliases"):
            row["aliases"] = list(e["aliases"])
        for f in e.get("_catalog") or ():
            if e.get(f) not in (None, [], {}):
                row[f] = e[f]
        out.append(row)
    return out
