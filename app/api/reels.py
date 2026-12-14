"""Reels: sidecars (domain, extras, direction notes), domain briefs, the cast of a reel and the reel index.

Files (docs/CAST_SPEC.md 2):
    episodes/<ep>.reel.yaml        {version, domain, extras, created}       (tracked, like .publish.yaml)
    episodes/<ep>.direction.md     the reel's direction notes (markdown)
    directions/<domain>.md         one direction brief per domain, YAML front matter (label, genre, languages)

The cast of a reel is derived, never stored (D3): speakers in order of their first line, then characters placed in
shots, then extras added by hand. The episode's own `characters:` list is not used for the cast (the engine merges
speakers into it and the API writes the merged list back, so it cannot tell extras apart).
"""
from __future__ import annotations

import io
import re
import threading
import time
import zipfile
from pathlib import Path

import yaml

from . import store
from .config import settings
from .safety import SLUG_RE, UnsafeError, check_slug, safe_join, slugify

_lock = threading.RLock()
MAX_NOTES = 32 * 1024
MAX_BRIEF = 64 * 1024
MAX_EXTRAS = 20
GENRE_DOMAIN_GUESS = {"comedy": "school_comedy", "horror": "horror"}   # legacy reels, display only
PRECEDENCE = ["reel direction notes", "domain brief", "genre preset", "video-direction skill defaults"]
PRECEDENCE_LINE = ("Precedence: reel direction notes > domain brief > genre preset > video-direction skill "
                   "defaults. The skill's hard rules always hold.")
HARD_RULES = ("2D flat, full-body staging, 9:16 1080x1920, faces and key action within 12-75% of the height, "
              "right edge clear, no captions unless asked")
ID_BASE_MAX = 56   # the engine's slug allows 61 characters: room for a _2 / _hi suffix
LANG_SUFFIX = {"hindi": "hi", "english": "en", "hinglish": "hg"}


class TooLarge(UnsafeError):
    pass


# ------------------------------------------------------------------ paths
def sidecar_path(ep: str) -> Path:
    return safe_join(settings.episodes, check_slug(ep, "episode id") + ".reel.yaml")


def direction_path(ep: str) -> Path:
    return safe_join(settings.episodes, check_slug(ep, "episode id") + ".direction.md")


def brief_path(domain: str) -> Path:
    return safe_join(settings.directions, check_slug(domain, "domain") + ".md")


def _atomic_write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(p)


# ------------------------------------------------------------------ sidecar
def load_sidecar(ep: str) -> dict:
    """{version, domain, extras, created, saved}. Never raises for a broken file (treated as empty)."""
    p = sidecar_path(ep)
    d: dict = {}
    if p.exists():
        try:
            d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            d = {}
    d = d if isinstance(d, dict) else {}
    dom = d.get("domain")
    extras = [x for x in d.get("extras") or [] if isinstance(x, str) and SLUG_RE.match(x)]
    return {"version": 1, "domain": dom if isinstance(dom, str) and SLUG_RE.match(dom) else None,
            "extras": list(dict.fromkeys(extras))[:MAX_EXTRAS], "created": d.get("created"), "saved": p.exists()}


def save_sidecar(ep: str, **changes) -> dict:
    with _lock:
        cur = load_sidecar(ep)
        if not cur.get("saved") and "domain" not in changes:
            # a legacy reel's first sidecar (e.g. an extra added) keeps the domain guessed from its genre: without
            # this the reel lost its domain, its label and its brief the moment anything was saved
            try:
                p = store.episode_file(ep)
                dom, guessed = reel_domain(ep, store.read_raw_file(p) if p else None, cur)
            except Exception:  # noqa: BLE001
                dom, guessed = None, False
            if guessed:
                cur["domain"] = dom
        cur.update(changes)
        out = {"version": 1, "domain": cur.get("domain"), "extras": list(dict.fromkeys(cur.get("extras") or [])),
               "created": cur.get("created") or time.strftime("%Y-%m-%dT%H:%M:%S")}
        _atomic_write(sidecar_path(ep), yaml.safe_dump(out, sort_keys=False, allow_unicode=True))
        return load_sidecar(ep)


def reel_domain(ep: str, data: dict | None = None, side: dict | None = None) -> tuple[str | None, bool]:
    """(domain, guessed). A legacy reel without a sidecar gets a guess from its genre (never written)."""
    side = side if side is not None else load_sidecar(ep)
    if side.get("saved"):
        return side.get("domain"), False
    genre = (data or {}).get("genre")
    g = GENRE_DOMAIN_GUESS.get(genre)
    return (g, True) if g else (None, False)


# ------------------------------------------------------------------ direction notes
def check_text(text: str, limit: int, what: str) -> str:
    if not isinstance(text, str):
        raise UnsafeError(f"{what} must be text")
    if "\x00" in text:
        raise UnsafeError(f"{what}: NUL bytes are not allowed")
    if len(text.encode("utf-8")) > limit:
        raise TooLarge(f"{what} is too long (limit {limit // 1024} KB)")
    return text


def load_notes(ep: str) -> dict:
    p = direction_path(ep)
    if not p.exists():
        return {"notes": "", "updated": None}
    try:
        return {"notes": p.read_text(encoding="utf-8"), "updated": p.stat().st_mtime}
    except (OSError, UnicodeDecodeError):
        return {"notes": "", "updated": None}


def save_notes(ep: str, notes: str) -> dict:
    check_text(notes, MAX_NOTES, "Direction notes")
    p = direction_path(ep)
    with _lock:
        if not notes.strip():
            p.unlink(missing_ok=True)
        else:
            _atomic_write(p, notes.rstrip() + "\n")
    return load_notes(ep)


# ------------------------------------------------------------------ domain briefs
FRONT_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?", re.S)


def parse_brief(text: str) -> tuple[dict, str]:
    """(front matter, body). Bad front matter counts as none."""
    m = FRONT_RE.match(text or "")
    if not m:
        return {}, text or ""
    try:
        fm = yaml.safe_load(m.group(1)) or {}
    except yaml.YAMLError:
        fm = {}
    return (fm if isinstance(fm, dict) else {}), text[m.end():]


def _brief_meta(domain: str, fm: dict) -> dict:
    langs = [str(x) for x in fm.get("languages") or [] if isinstance(x, str)] if isinstance(
        fm.get("languages"), list) else []
    genre = fm.get("genre") if isinstance(fm.get("genre"), str) else None
    return {"id": domain, "label": str(fm.get("label") or domain.replace("_", " ").title())[:60],
            "genre": genre, "languages": langs or ["hinglish"]}


def list_briefs() -> list[dict]:
    out = []
    d = settings.directions
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.md")):
        if p.name.startswith("_") or not SLUG_RE.match(p.stem) or not p.is_file():
            continue
        try:
            text = p.read_text(encoding="utf-8")[:MAX_BRIEF]
        except (OSError, UnicodeDecodeError):
            continue
        fm, _ = parse_brief(text)
        st = p.stat()
        out.append({**_brief_meta(p.stem, fm), "size": st.st_size, "mtime": st.st_mtime})
    return out


def load_brief(domain: str) -> dict:
    p = brief_path(domain)
    if not p.is_file():
        raise store.NotFound(f"No direction brief '{domain}'")
    text = p.read_text(encoding="utf-8")[:MAX_BRIEF]
    fm, _ = parse_brief(text)
    return {**_brief_meta(domain, fm), "text": text}


def domains() -> list[dict]:
    """Every brief, plus every roster tag without a brief ({brief: false, genre: None})."""
    from . import cast
    out = [{**b, "brief": True} for b in list_briefs()]
    seen = {b["id"] for b in out}
    for tag in cast.roster_tags():
        if tag not in seen:
            out.append({"id": tag, "label": tag.replace("_", " ").title(), "genre": None, "languages": ["hinglish"],
                        "brief": False})
            seen.add(tag)
    return out


def domain_info(domain: str | None) -> dict:
    """{label, brief: bool} for one domain (reads only that brief's front matter)."""
    if not domain:
        return {"label": None, "brief": False}
    try:
        p = brief_path(domain)
        if p.is_file():
            fm, _ = parse_brief(p.read_text(encoding="utf-8")[:4096])
            return {"label": _brief_meta(domain, fm)["label"], "brief": True}
    except (OSError, UnicodeDecodeError, UnsafeError):
        pass
    return {"label": domain.replace("_", " ").title(), "brief": False}


def domain_label(domain: str | None, doms: list[dict] | None = None) -> str | None:
    if not domain:
        return None
    for d in doms if doms is not None else domains():
        if d["id"] == domain:
            return d["label"]
    return domain.replace("_", " ").title()


# ------------------------------------------------------------------ cast of a reel
def episode_data(ep: str) -> dict:
    """The normalised episode, or the raw file when the engine refuses it (a broken script keeps its cast)."""
    try:
        return store.load_episode(ep)
    except store.NotFound:
        raise
    except Exception:  # noqa: BLE001
        p = store.episode_file(ep)
        if not p:
            raise store.NotFound(f"Episode '{ep}' not found")
        try:
            return store.read_raw_file(p)
        except Exception:  # noqa: BLE001
            return {"id": ep, "shots": []}


def _who(items) -> list[str]:
    out = []
    for c in items if isinstance(items, list) else ([items] if items else []):
        w = c.get("who") if isinstance(c, dict) else c if isinstance(c, str) else None
        if isinstance(w, str) and w:
            out.append(w)
    return out


def placed_characters(data: dict) -> list[str]:
    """Characters placed in shots (shot cast, phase cast, split pane cast): engine.schema.normalize_episode's walk."""
    out: list[str] = []
    for s in data.get("shots") or []:
        if not isinstance(s, dict):
            continue
        whos = _who(s.get("cast"))
        for ph in s.get("phases") or []:
            if isinstance(ph, dict):
                whos += _who(ph.get("cast"))
        sp = s.get("split")
        if isinstance(sp, dict):
            for pn in sp.get("panes") or []:
                if isinstance(pn, dict):
                    whos += _who(pn.get("cast"))
        out += whos
    return list(dict.fromkeys(out))


def speaker_counts(data: dict) -> dict[str, int]:
    """{speaker: lines} in order of the first line."""
    out: dict[str, int] = {}
    try:
        shots = store.spoken_shots(data)
    except Exception:  # noqa: BLE001
        shots = [s for s in data.get("shots") or [] if isinstance(s, dict) and s.get("speaker")]
    for s in shots:
        spk = s.get("speaker")
        if isinstance(spk, str) and spk:
            out[spk] = out.get(spk, 0) + 1
    return out


def known_characters(data: dict | None = None) -> set[str]:
    try:
        known = set(store.list_characters())
    except Exception:  # noqa: BLE001
        known = set()
    defs = (data or {}).get("character_defs")
    if isinstance(defs, dict):
        known |= {k for k in defs if isinstance(k, str)}
    return known


def reel_cast(data: dict, side: dict, known: set[str] | None = None) -> list[dict]:
    """[{id, source: speaks|in_shots|added, lines, speaks}]. Speakers are always listed (a speaker the script
    validation reports as unknown still needs a row: it blocks Process); unknown in-shot characters and extras
    are skipped (character_defs ids count as known)."""
    known = known if known is not None else known_characters(data)
    rows: list[dict] = []
    seen: set[str] = set()
    for cid, n in speaker_counts(data).items():
        rows.append({"id": cid, "source": "speaks", "lines": n, "speaks": True})
        seen.add(cid)
    for cid in placed_characters(data):
        if cid not in seen and cid in known:
            rows.append({"id": cid, "source": "in_shots", "lines": 0, "speaks": False})
            seen.add(cid)
    for cid in side.get("extras") or []:
        if cid not in seen and cid in known:
            rows.append({"id": cid, "source": "added", "lines": 0, "speaks": False})
            seen.add(cid)
    return rows


# ------------------------------------------------------------------ reel index (all reels, cached by mtimes)
_index: dict = {"sig": None, "v": None}


def _signature() -> tuple:
    sig = [str(settings.root)]
    for base in (settings.episodes, settings.characters):
        if base.is_dir():
            for p in sorted(base.iterdir()):
                if p.is_file():
                    try:
                        st = p.stat()
                        sig.append((p.name, st.st_mtime_ns, st.st_size))
                    except OSError:
                        pass
    return tuple(sig)


def reel_index() -> dict[str, dict]:
    """{ep: {id, title, genre, domain, cast: [rows], speakers, characters}} for every reel. Each episode is read
    once per change of any episode / sidecar / character file."""
    sig = _signature()
    with _lock:
        if _index["sig"] == sig and _index["v"] is not None:
            return _index["v"]
    known = known_characters()
    out: dict[str, dict] = {}
    for ep in store.list_episode_ids():
        try:
            data = episode_data(ep)
        except Exception:  # noqa: BLE001
            continue
        side = load_sidecar(ep)
        k = known | (set(data.get("character_defs")) if isinstance(data.get("character_defs"), dict) else set())
        rows = reel_cast(data, side, k)
        dom, _g = reel_domain(ep, data, side)
        out[ep] = {"id": ep, "title": data.get("title") or ep, "genre": data.get("genre"), "domain": dom,
                   "cast": rows, "speakers": [r["id"] for r in rows if r["speaks"]],
                   "characters": [c for c in data.get("characters") or [] if isinstance(c, str)]}
    with _lock:
        _index.update(sig=sig, v=out)
    return out


def clear_index() -> None:
    with _lock:
        _index.update(sig=None, v=None)


def reels_using(cid: str) -> list[str]:
    """Reels whose cast (speakers, placed characters, extras) contains cid."""
    return [ep for ep, r in reel_index().items() if any(c["id"] == cid for c in r["cast"])]


def reels_using_safe(cid: str) -> list[str]:
    """reels_using plus reels whose stored `characters:` list names cid: for safety actions (Autopilot off on
    unlock, refusing a delete) the check over-approximates rather than misses one."""
    return [ep for ep, r in reel_index().items()
            if any(c["id"] == cid for c in r["cast"]) or cid in r["characters"]]


def converted_lines(ep: str, cid: str) -> int:
    """Lines of cid in reel ep that have converted audio (they re-convert when the voice changes)."""
    try:
        data = episode_data(ep)
        return sum(1 for s in store.spoken_shots(data) if s.get("speaker") == cid
                   and store.conv_path(ep, s["id"]).exists())
    except Exception:  # noqa: BLE001
        return 0


def usage(cid: str) -> list[dict]:
    idx = reel_index()
    out = []
    for ep in reels_using(cid):
        row = next(c for c in idx[ep]["cast"] if c["id"] == cid)
        out.append({"id": ep, "title": idx[ep]["title"], "source": row["source"], "lines": row["lines"],
                    "converted": converted_lines(ep, cid)})
    return out


def affected(cid: str, episode: str | None = None) -> list[dict]:
    """Reels a change of cid's voice touches: every reel using cid except `episode` (the reel the change is made
    from), which is listed only when it already has converted lines of cid (they re-convert)."""
    return [u for u in usage(cid) if u["id"] != episode or u["converted"]]


# ------------------------------------------------------------------ summaries
def summary_fields(ep: str, p: Path | None) -> dict:
    """Extra fields of GET /api/episodes rows: domain, domain_label, mtime (the reel switcher)."""
    out = {"domain": None, "domain_label": None, "mtime": None}
    try:
        times = [x.stat().st_mtime for x in (p, sidecar_path(ep), direction_path(ep)) if x and x.exists()]
        out["mtime"] = max(times) if times else None
        side = load_sidecar(ep)
        data = None
        if not side.get("saved") and p:
            try:
                data = store.read_raw_file(p)
            except Exception:  # noqa: BLE001
                data = None
        dom, _g = reel_domain(ep, data, side)
        out["domain"] = dom
        out["domain_label"] = domain_info(dom)["label"]
    except Exception:  # noqa: BLE001
        pass
    return out


def brief_for(dom: str | None) -> dict | None:
    if not dom:
        return None
    try:
        return load_brief(dom)
    except (store.NotFound, UnsafeError, OSError, UnicodeDecodeError):
        return None


# ------------------------------------------------------------------ new reel
def new_ids(title: str, explicit: str | None, languages: list[str], taken: set[str]) -> list[str]:
    """Ids for a new reel (one per language when it is a twin). Without an explicit id: slugify(title) cut to
    ID_BASE_MAX, then _2, _3, ... until every id is free."""
    if explicit:
        base = check_slug(explicit, "reel id")
        if len(base) > 61 - (3 if len(languages) > 1 else 0):
            raise UnsafeError("Reel id is too long (max 61 characters)")
    else:
        base = slugify(title, "reel")[:ID_BASE_MAX].rstrip("_-") or "reel"

    def ids_for(b: str) -> list[str]:
        if len(languages) > 1:
            return [f"{b}_{LANG_SUFFIX.get(lang, lang[:2])}" for lang in languages]
        return [b]
    if explicit:
        return ids_for(base)
    k = 1
    while True:
        cand = base if k == 1 else f"{base}_{k}"
        ids = ids_for(cand)
        if not any(i in taken for i in ids):
            return ids
        k += 1


# ------------------------------------------------------------------ export: pack for a Claude chat
def brief_text(ep: str) -> str:
    """BRIEF.md of the export: what the reel is, its cast and voices, the notes, the precedence line and the
    domain brief inlined."""
    from . import cast
    data = episode_data(ep)
    side = load_sidecar(ep)
    dom, _g = reel_domain(ep, data, side)
    doms = domains()
    notes = load_notes(ep)["notes"].strip()
    brief = brief_for(dom)
    vidx = cast.voice_index()
    roster = cast.load_roster()
    lines = [f"# {data.get('title') or ep}", "",
             f"- Reel id: `{ep}`",
             f"- Domain: {domain_label(dom, doms) or 'Other (no brief)'}",
             f"- Genre preset: {data.get('genre') or 'comedy'}",
             f"- Language: {data.get('language') or 'hinglish'}", "", "## Cast", "",
             "| Name | Id | Role | Tags | In this reel | Voice |", "|---|---|---|---|---|---|"]
    src_label = {"speaks": "speaks", "in_shots": "in shots", "added": "added"}
    for row in reel_cast(data, side):
        cid = row["id"]
        r = roster.get(cid) or {}
        v = vidx.get(cid) or {}
        n = row["lines"]
        where = src_label[row["source"]] + (f" ({n} line{'s' if n != 1 else ''})" if n else "")
        tags = ", ".join(r.get("tags") or [])
        lines.append(f"| {cast.char_name(cid)} | `{cid}` | {r.get('role') or ''} | {tags} | {where} "
                     f"| {v.get('name') or 'none yet'} |")
    lines += ["", "## Direction notes for this reel", "", notes or "(none)", "",
              "## Precedence", "", PRECEDENCE_LINE, "",
              f"Follow `EPISODE_FORMAT.md` (the episode format) and `video-direction.md` (the video-direction skill), "
              f"both in this pack. Its hard rules always apply: {HARD_RULES}.", ""]
    if brief:
        _fm, body = parse_brief(brief["text"])
        lines += [f"## Domain brief: {brief['label']}", "", body.strip(), ""]
    else:
        lines += ["## Domain brief", "", "None for this reel: the genre preset and the skill defaults apply.", ""]
    lines += ["## Answer with", "",
              "The episode as one YAML file (shots) and, if you want to change the notes, a `direction.md` next to it.",
              ""]
    return "\n".join(lines)


def export_zip(ep: str) -> bytes:
    """<ep>/episode.yaml, <ep>/BRIEF.md, <ep>/direction.md (if any), <ep>/EPISODE_FORMAT.md,
    <ep>/video-direction.md. Every name is generated here; the two reference files are read, never written."""
    p = store.episode_file(ep)
    if not p:
        raise store.NotFound(f"Episode '{ep}' not found")
    raw = store.read_raw_file(p)
    raw.pop("_dir", None)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(f"{ep}/episode.yaml", yaml.safe_dump(raw, sort_keys=False, allow_unicode=True, width=110))
        zf.writestr(f"{ep}/BRIEF.md", brief_text(ep))
        notes = load_notes(ep)["notes"]
        if notes.strip():
            zf.writestr(f"{ep}/direction.md", notes)
        for src, name in ((settings.code / "EPISODE_FORMAT.md", "EPISODE_FORMAT.md"),
                          (settings.code / ".claude" / "skills" / "video-direction" / "SKILL.md",
                           "video-direction.md")):
            if src.is_file():
                zf.writestr(f"{ep}/{name}", src.read_bytes())
    return buf.getvalue()
