"""Reel pack v3: normalise, resolve and expand a parsed pack into engine data (docs/PACK_V3_SPEC.md 3-9, 11).

Input: the pack's data files (already parsed by pack_yaml). Output: a Plan (episodes per reel and language, new
characters, locations, props, voices, slots, upgrades) plus report items. Pure: nothing is written here.
"""
from __future__ import annotations

import copy
import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import pack_vocab as V
from .pack_parse import clean_inline, item

NEW_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,23}$")
PACK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{2,47}$")
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_]{0,23}$")
LOC_ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
LANGS = ("hindi", "english", "hinglish")
LANG_SUFFIX = {"hindi": "hi", "english": "en", "hinglish": "hg"}
TWIN_FIELDS = ("text", "dialogue", "caption", "beep")
GENERIC_PEOPLE = {"students", "student", "colleagues", "colleague", "people", "crowd", "commuters", "commuter",
                  "passengers", "passenger", "devotees", "extras", "background", "others", "classmates", "staff",
                  "audience", "villagers", "office_people", "coworkers", "co_workers", "onlookers", "bystanders",
                  "kids", "children"}
PEOPLE_KIND = {"students": "students", "student": "students", "classmates": "students", "kids": "students",
               "children": "students", "colleagues": "office", "colleague": "office", "coworkers": "office",
               "co_workers": "office", "staff": "office", "office_people": "office", "commuters": "commuters",
               "commuter": "commuters", "passengers": "commuters", "passenger": "commuters",
               "devotees": "devotees", "villagers": "generic", "worshippers": "devotees", "pilgrims": "devotees",
               "employees": "office", "workers": "office", "travellers": "commuters", "travelers": "commuters",
               "crowd": "generic", "people": "generic", "passersby": "generic"}
PEOPLE_KINDS = ("generic", "office", "students", "commuters", "devotees")      # catalog `background_people`
LIMITS = {"reels": 12, "reels_expanded": 24, "lines": 120, "shots": 150, "text": 300, "direction": 200,
          "caption": 120, "on_screen": 6, "new_characters": 12, "new_locations": 8, "new_props": 12, "pieces": 120,
          "life": 6, "images": 40, "notes": 32 * 1024, "design": 16 * 1024, "title": 200, "publish_caption": 2200,
          "hashtags": 30, "with": 5}
MAX_TARGET = 90
SECONDS_RE = re.compile(r"^\s*(-?\d+(?:\.\d+)?)\s*(s|sec|secs|second|seconds|%)?\s*$", re.I)
# engine time fields whose bare numbers are FRACTIONS of the shot (seconds in a v3 pack: R19)
TSPEC_KEYS = {"start", "end", "t", "show", "hide", "at", "dur", "since", "hesitate", "hold"}
NUM_SECONDS_KEYS = {"lead_in", "tail", "min_seconds"}


def slug_id(v, pattern=NEW_ID_RE, maxlen=24) -> str:
    s = re.sub(r"[^a-z0-9_]+", "_", clean_inline(str(v)).lower()).strip("_")[:maxlen].strip("_")
    if s and not s[0].isalpha() and pattern is NEW_ID_RE:
        s = "c_" + s
    return s


def short(text, n=28) -> str:
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    return t if len(t) <= n else t[: n - 1] + "…"


# ------------------------------------------------------------------ context
@dataclass
class Upgrade:
    reel: str
    stage: str
    section: str
    wanted: object
    used: object
    shot: str | None
    ops: list
    note: str = ""

    def as_dict(self):
        return {"reel": self.reel, "stage": self.stage, "section": self.section, "wanted": self.wanted,
                "used": self.used, "shot": self.shot, "ops": self.ops, "note": self.note}


@dataclass
class Ctx:
    voc: V.Vocab
    items: list = field(default_factory=list)
    pack_id: str = ""
    engine_native: bool = False
    new_chars: dict = field(default_factory=dict)      # id -> NewChar dict
    new_locs: dict = field(default_factory=dict)       # id -> location dict
    new_props: dict = field(default_factory=dict)      # id -> prop dict
    auto_guests: dict = field(default_factory=dict)    # id -> source name
    own_chars: set = field(default_factory=set)        # catalog ids created earlier by this pack (may be updated)
    char_alias: dict = field(default_factory=dict)     # spelled id -> resolved id (cache)
    contact_keys: set = field(default_factory=set)     # the current reel's `contacts:` keys (free contacts)
    loc_alias: dict = field(default_factory=dict)
    renamed: dict = field(default_factory=dict)        # ("location" | "prop", pack id) -> id written (12.2 R06)
    domain: str | None = None
    media: dict = field(default_factory=dict)          # canonical path -> stored path

    def add(self, level, code, msg, where="", **kw):
        self.items.append(item(level, code, msg, where, **kw))

    # ids known as characters
    def known_chars(self) -> set:
        return set(self.voc.characters) | set(self.new_chars) | set(self.auto_guests)


# ------------------------------------------------------------------ scalars
def as_text(v, ctx: Ctx, where: str, limit: int | None = None, field_name: str = "text") -> str | None:
    if v is None:
        return None
    if isinstance(v, bool):
        ctx.add("E", "S02", f"{field_name} is a yes/no value; write the text in double quotes", where)
        return None
    if isinstance(v, (int, float)):
        v = str(v)
    if isinstance(v, list) and all(isinstance(x, (str, int, float)) for x in v):
        v = " ".join(str(x) for x in v)
    if not isinstance(v, str):
        ctx.add("E", "S02", f"{field_name} must be text", where)
        return None
    if "\x00" in v:
        ctx.add("E", "X04", f"{field_name} contains a NUL byte", where)
        return None
    s = clean_inline(v)
    if s != v.replace("\r", ""):
        ctx.add("F", "X04", f"{field_name}: control characters removed", where)
    s = s.strip()
    if limit and len(s) > limit:
        ctx.add("F", "S10", f"{field_name} cut to {limit} characters", where)
        s = s[:limit]
    return s


def as_list(v) -> list:
    if v is None:
        return []
    if isinstance(v, list):
        return v
    if isinstance(v, str) and "," in v:
        return [x.strip() for x in v.split(",") if x.strip()]
    return [v]


def as_bool(v, default=False) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "on", "1", "y")
    if isinstance(v, (int, float)):
        return bool(v)
    return default


def as_int(v, lo, hi, default, ctx: Ctx, where: str, name: str):
    if v is None:
        return default
    try:
        x = int(float(str(v).strip().rstrip("s")))
    except (TypeError, ValueError):
        ctx.add("W", "S02", f"{name} must be a whole number: {v!r} (default used)", where)
        return default
    if not lo <= x <= hi:
        ctx.add("F", "S10", f"{name} {x} kept within {lo}-{hi}", where)
        x = max(lo, min(hi, x))
    return x


def time_spec(v, ctx: Ctx, where: str, key: str):
    """A v3 time -> engine time spec string ("0.6s" / "40%"). Bare numbers mean SECONDS in a v3 pack (R19);
    in a pasted engine episode they keep the engine meaning."""
    if v is None:
        return None
    if ctx.engine_native:
        return v
    if isinstance(v, bool):
        ctx.add("W", "S07", f"{key}: {v!r} is not a time (dropped)", where)
        return None
    m = SECONDS_RE.match(str(v))
    if not m:
        ctx.add("W", "S07", f"{key}: {v!r} is not a time; use \"0.8s\" or \"40%\" (dropped)", where)
        return None
    num, unit = m.group(1), (m.group(2) or "").lower()
    if unit == "%":
        return f"{float(num):g}%"
    if not unit:
        ctx.add("W", "S07", f"{key}: {v!r} has no unit: read as {float(num):g} seconds (write \"{float(num):g}s\")",
                where, frm=v, to=f"{float(num):g}s")
    return f"{float(num):g}s"


def seconds(v, ctx: Ctx, where: str, key: str, lo=0.0, hi=30.0):
    """-> float seconds (engine lead_in / tail / min_seconds), or None."""
    if v is None:
        return None
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        m = SECONDS_RE.match(str(v))
        if not m or (m.group(2) or "").lower() == "%":
            ctx.add("W", "S07", f"{key}: {v!r} is not a number of seconds (dropped)", where)
            return None
        x = float(m.group(1))
    if not lo <= x <= hi:
        ctx.add("F", "S10", f"{key} {x:g} kept within {lo:g}-{hi:g} s", where)
        x = max(lo, min(hi, x))
    return round(x, 3)


def colour(v, ctx: Ctx, where: str, palette: dict | None = None, default=None):
    """palette role -> catalog colour name -> hex -> default (O7)."""
    if v is None:
        return default
    s = str(v).strip().lower()
    if palette and s in palette:
        return palette[s]
    if s.replace(" ", "-") in V.COLOURS:
        return V.COLOURS[s.replace(" ", "-")]
    h = V.canon_hex(v)
    if h:
        if h != s:
            ctx.add("F", "S08", f"colour {v!r} -> {h}", where)
        return h
    ctx.add("W", "S08", f"colour {v!r} is not a hex colour or a catalog colour name (default used)", where)
    return default


def lang_key(k) -> str | None:
    return V.LANG_SYN.get(str(k).strip().lower().replace(" ", "_")) if isinstance(k, str) else None


def is_lang_map(v) -> bool:
    return isinstance(v, dict) and bool(v) and all(lang_key(k) for k in v)


def lang_map(v) -> dict:
    return {lang_key(k): x for k, x in v.items()}


def fold_lang_siblings(d: dict, base: str, ctx: Ctx, where: str) -> None:
    """`hindi:` / `english:` / `text_hi:` / `hi:` next to `text` (or `caption_hi` next to caption) -> one map (R21)."""
    prefixes = {"text": ("text_", ""), "caption": ("caption_",), "beep": ("beep_",)}[base]
    found = {}
    for k in list(d):
        if not isinstance(k, str):
            continue
        kl = k.lower()
        for p in prefixes:
            if p and kl.startswith(p) and lang_key(kl[len(p):]):
                found[lang_key(kl[len(p):])] = d.pop(k)
            elif p == "" and base == "text" and kl in ("hindi", "english", "hinglish", "hi", "en", "hg"):
                found[lang_key(kl)] = d.pop(k)
    if found:
        cur = d.get(base)
        m = lang_map(cur) if is_lang_map(cur) else ({} if cur is None else {"_plain": cur})
        m.update(found)
        if "_plain" in m:
            m.pop("_plain")
        d[base] = m
        ctx.add("F", "S06f", f"{base}: per-language keys folded into one {base} map", where)


# ------------------------------------------------------------------ manifest
def norm_manifest(raw: dict, ctx: Ctx) -> dict:
    where = "pack.yaml"
    known = {"reelpack", "pack_id", "title", "catalog", "made_with", "domain", "genre", "language", "languages",
             "series", "platforms", "target_seconds", "credits", "assumptions", "reels", "characters", "locations",
             "props", "captions"}
    for k in raw:
        if k not in known:
            ctx.add("W", "S03", f"unknown key '{k}' (ignored)", where)
    m: dict = {}
    rp = raw.get("reelpack")
    try:
        rpv = int(str(rp).lstrip("vV").split(".")[0]) if rp is not None else None
    except ValueError:
        rpv = None
    if rpv is None:
        ctx.add("F", "S02", "reelpack missing: assumed 3", where, to=3)
        rpv = 3
    if rpv > 3:
        ctx.add("E", "P08", f"This pack needs a newer Reel Studio (reelpack {rpv}; this Studio reads 3)", where)
    m["reelpack"] = 3
    title = as_text(raw.get("title"), ctx, where, LIMITS["title"], "title")
    pid = raw.get("pack_id")
    spid = slug_id(pid, PACK_ID_RE, 48) if pid else ""
    if not spid or not PACK_ID_RE.match(spid):
        spid = slug_id(title or "reel pack", PACK_ID_RE, 48) or "reel_pack"
        if len(spid) < 3:
            spid = (spid + "_pack")[:48]
        ctx.add("F", "S09", f"pack_id {'missing' if not pid else repr(pid)}: using '{spid}'", where, to=spid)
    elif spid != pid:
        ctx.add("F", "S09", f"pack_id {pid!r} -> '{spid}'", where, frm=pid, to=spid)
    m["pack_id"] = spid
    m["title"] = title or spid.replace("_", " ").title()
    if not title:
        ctx.add("W", "S01", f"title missing: using '{m['title']}'", where)
    m["made_with"] = as_text(raw.get("made_with"), ctx, where, 80, "made_with")
    m["catalog"] = str(raw.get("catalog")) if raw.get("catalog") else None
    dom = raw.get("domain")
    m["domain"] = norm_domain(dom, ctx, where)
    m["genre"] = norm_genre(raw.get("genre"), m["domain"], ctx, where)
    m["language"], m["languages"] = norm_languages(raw, m["domain"], ctx, where, default_twin=True)
    s = raw.get("series")
    if isinstance(s, str):
        s = {"name": s}
    m["series"] = None
    if isinstance(s, dict) and s.get("name"):
        m["series"] = {"name": as_text(s.get("name"), ctx, where, 120, "series.name"),
                       "parts": as_int(s.get("parts"), 1, 12, None, ctx, where, "series.parts")}
    m["target_seconds"] = as_int(raw.get("target_seconds"), 10, MAX_TARGET, None, ctx, where, "target_seconds")
    m["captions"] = as_bool(raw.get("captions")) if "captions" in raw else None
    if raw.get("credits") is not None:
        ctx.add("I", "S03", "credits are not stored (put them in the publish caption if you want them shown)", where)
    a = [as_text(x, ctx, where, 200, "assumption") for x in as_list(raw.get("assumptions"))][:10]
    m["assumptions"] = [x for x in a if x]
    return m


def norm_domain(dom, ctx: Ctx, where: str):
    if dom in (None, "", "none", "other"):
        return None
    s = slug_id(dom, KEY_RE, 40) if isinstance(dom, str) else None
    if not s:
        ctx.add("W", "S02", f"domain {dom!r} is not a name (ignored)", where)
        return None
    ids = [d["id"] for d in ctx.voc.domains]
    if s in ids:
        return s
    hit = [i for i in ids if V.norm_word(i) == V.norm_word(s)]
    if hit:
        return hit[0]
    import difflib
    close = difflib.get_close_matches(s, ids, 1, 0.85)
    if close:
        ctx.add("F", "S04", f"domain '{dom}' -> '{close[0]}'", where, frm=dom, to=close[0])
        return close[0]
    ctx.add("I", "S04", f"domain '{s}' is new: used as a tag only (no direction brief)", where)
    return s


def norm_genre(g, domain, ctx: Ctx, where: str):
    voc = ctx.voc
    dgenre = (voc.domain(domain) or {}).get("genre")
    default = dgenre if dgenre in voc.genres else ("comedy" if "comedy" in voc.genres else voc.genres[0])
    if g is None:
        return default
    m = voc.match("genres", g, default)
    if m.how in ("exact", "normalised"):
        return m.value
    if m.how in ("fuzzy", "contains", "synonym"):
        ctx.add("F", "S04", f"genre '{g}' -> '{m.value}'", where, frm=g, to=m.value)
        return m.value
    ctx.add("W", "S04", f"genre '{g}' is not a preset ({', '.join(voc.genres)}): using '{default}'", where,
            frm=g, to=default)
    return default


def norm_languages(raw: dict, domain, ctx: Ctx, where: str, default_twin=False, inherit=None):
    """-> (language, languages or None)."""
    langs = raw.get("languages")
    lang = raw.get("language")
    out_langs = None
    if isinstance(langs, str):
        langs = as_list(langs) if "," in langs else [langs]
    if isinstance(langs, list):
        ls = []
        for x in langs:
            k = lang_key(x)
            if k in LANGS and k not in ls:
                ls.append(k)
            elif k is None:
                ctx.add("W", "S04", f"language {x!r} is not hindi, english or hinglish (ignored)", where)
        if len(ls) >= 2:
            out_langs = ls[:3]
        elif ls:
            lang = ls[0]
    if lang is not None:
        k = lang_key(lang)
        if k not in LANGS:
            ctx.add("W", "S04", f"language {lang!r} is not hindi, english or hinglish", where)
            k = None
        lang = k
    if out_langs is None and lang is None and inherit:
        return inherit
    dl = [x for x in (ctx.voc.domain(domain) or {}).get("languages") or [] if x in LANGS]
    if out_langs is None and lang is None and default_twin and len(dl) >= 2:
        ctx.add("F", "S06t", f"no language given: the {domain} domain makes twins ({' + '.join(dl)})", where)
        return dl[0], dl
    return (lang or (dl[0] if dl else "hinglish")), out_langs


# ------------------------------------------------------------------ characters
def age_bucket(v):
    try:
        a = float(v)
    except (TypeError, ValueError):
        return None
    return "kid" if a < 13 else "teen" if a < 20 else "young" if a < 30 else "adult" if a < 55 else "old"


DEFAULT_LOOK = {  # 5.3
    ("male", "kid"): ("kid", "messy", "uniform", "shorts", "school"),
    ("female", "kid"): ("kid", "braid", "uniform", "skirt", "school"),
    ("male", "teen"): ("average", "short", "tshirt", "jeans", "sneakers"),
    ("male", "young"): ("average", "short", "tshirt", "jeans", "sneakers"),
    ("female", "teen"): ("slim", "ponytail", "kurta", "jeans", "sandals"),
    ("female", "young"): ("slim", "ponytail", "kurta", "jeans", "sandals"),
    ("male", "adult"): ("average", "side-part", "shirt", "trousers", "formal"),
    ("female", "adult"): ("slim", "bun", "saree", "saree", "sandals"),
    ("male", "old"): ("average", "bald-sides", "kurta", "pyjama", "sandals"),
    ("female", "old"): ("slim", "bun", "saree", "saree", "sandals"),
}
ROLE_TOP = [(r"\bboss\b|\bmanager\b|\bceo\b|\bdirector\b", "blazer"),
            (r"office|engineer|developer|\bhr\b|clerk|accountant|analyst", "shirt"),
            (r"teacher|professor|lecturer|principal", "shirt-tie"), (r"student", "tshirt"),
            (r"doctor|nurse", "shirt")]


def wardrobe_colour(cid: str, used: set) -> str:
    k = int(hashlib.sha1(cid.encode()).hexdigest(), 16) % len(V.WARDROBE)
    for i in range(len(V.WARDROBE)):
        c = V.WARDROBE[(k + i) % len(V.WARDROBE)]
        if c not in used:
            return c
    return V.WARDROBE[k]


def resolve_part(ctx: Ctx, section: str, value, where: str, default):
    m = ctx.voc.match(section, value, default)
    if m.how in ("exact", "normalised"):
        return m.value, None
    if m.how == "planned":
        ctx.add("I", "R05", f"{section} '{value}' arrives with engine stage {m.stage}: drawn as '{m.value}' "
                            f"until then", where, frm=value, to=m.value)
        return m.value, (m.wanted, m.stage)
    if m.how in ("synonym", "fuzzy", "contains"):
        ctx.add("F", "S04", f"{section} '{value}' -> '{m.value}'", where, frm=value, to=m.value)
        return m.value, None
    ctx.add("W", "S04", f"{section} '{value}' is not in the catalog: "
                        + (f"using '{default}'" if default is not None else "dropped"), where, frm=value, to=default)
    return default, None


def norm_look(look, gender: str, age: str, role: str, cid: str, kind: str, ctx: Ctx, where: str,
              used_tops: set) -> tuple[dict, list]:
    """The pack's `look` (5.2) -> engine v2 block; [(part, wanted, used, stage)] planned parts."""
    voc = ctx.voc
    look = dict(look) if isinstance(look, dict) else {}
    planned = []
    if "detail" in look:
        look.pop("detail")
        ctx.add("I", "S03", "look.detail is not used (removed)", where)
    v2: dict = {}
    g = gender if gender in ("male", "female") else "male"
    a = age if age in voc.v["ages"] else "young"
    if kind == "human":
        base = DEFAULT_LOOK[(g, a)]
    else:
        base = None
    # height
    h = look.pop("height", None)
    try:
        hv = float(h) if h is not None else None
    except (TypeError, ValueError):
        hv = None
        ctx.add("W", "S02", f"height {h!r} is not a number (default used)", where)
    if hv is not None:
        if not 0.3 <= hv <= 1.4:
            ctx.add("F", "S10", f"height {hv:g} kept within 0.3-1.4", where)
            hv = max(0.3, min(1.4, hv))
        v2["height"] = round(hv, 3)
    elif kind == "human":
        try:
            from engine import rig  # noqa: F401
            v2["height"] = rig.DEFAULT_HEIGHT.get((a, g), 1.0)
        except Exception:  # noqa: BLE001
            v2["height"] = {"kid": 0.66, "teen": 0.9, "old": 0.93}.get(a, 1.0 if g == "male" else 0.94)
    b = look.pop("build", None)
    if isinstance(b, dict):
        v2["build"] = {k: float(x) for k, x in b.items() if k in ("shoulders", "hips", "belly")
                       and isinstance(x, (int, float)) and not isinstance(x, bool)}
    elif b is not None:
        v2["build"], _p = resolve_part(ctx, "builds", b, where, base[0] if base else "average")
    elif base:
        v2["build"] = base[0]
    sk = look.pop("skin", None)
    if sk is not None:
        sm = voc.match("skin_tones", sk)
        if sm.how in ("exact", "normalised", "fuzzy"):
            v2["skin"] = sm.value
        else:
            v2["skin"] = colour(sk, ctx, where, default="wheatish")
    elif kind == "human":
        v2["skin"] = "wheatish"
    f = look.pop("face", None)
    if isinstance(f, dict):
        face = {}
        if f.get("shape") is not None:
            face["shape"], _p = resolve_part(ctx, "face_shapes", f["shape"], where, "oval")
        if f.get("moustache"):
            face["moustache"], _p = resolve_part(ctx, "moustaches", f["moustache"], where, "thin")
        for k in ("wrinkles", "gap_tooth", "lashes"):
            if k in f:
                face[k] = as_bool(f[k])
        if isinstance(f.get("eye_scale"), (int, float)) and not isinstance(f.get("eye_scale"), bool):
            face["eye_scale"] = max(0.8, min(1.3, float(f["eye_scale"])))
        if f.get("lips"):
            c = colour(f["lips"], ctx, where)
            if c:
                face["lips"] = c
        if isinstance(f.get("brows"), dict) and f["brows"].get("color"):
            c = colour(f["brows"]["color"], ctx, where)
            if c:
                face["brows"] = {"color": c}
        v2["face"] = face or {"shape": "oval"}
    elif kind == "human":
        v2["face"] = {"shape": "oval"}
    defaults = {"hair": base[1] if base else None, "top": base[2] if base else None,
                "bottom": base[3] if base else None, "shoes": base[4] if base else None}
    if base:
        r = (role or "").lower()
        for pat, top in ROLE_TOP:
            if re.search(pat, r):
                defaults["top"] = top
                break
    sec_of = {"hair": "hair", "top": "tops", "bottom": "bottoms", "shoes": "shoes"}
    for part in ("hair", "top", "bottom", "shoes"):
        blk = look.pop(part, None)
        if blk is None and defaults[part] is None:
            continue
        if isinstance(blk, str):
            blk = {"style": blk}
        if blk is not None and not isinstance(blk, dict):
            ctx.add("W", "S02", f"look.{part} must be a style name or a mapping (default used)", where)
            blk = None
        blk = dict(blk or {})
        out = {}
        style = blk.pop("style", None)
        if style is None:
            style = defaults[part]
            if style is None:
                continue
        used, plan = resolve_part(ctx, sec_of[part], style, where, defaults[part] or "none")
        out["style"] = used
        if plan:
            planned.append((part, plan[0], used, plan[1]))
        for ck in ("color", "accent", "border", "collar", "sole", "socks"):
            if ck in blk:
                c = colour(blk.pop(ck), ctx, where)
                if c:
                    out[ck] = c
        if "print" in blk:
            out["print"] = as_bool(blk.pop("print"))
        for k in blk:
            ctx.add("W", "S03", f"look.{part}.{k} is not a look key (ignored)", where)
        if part == "top" and "color" not in out:
            out["color"] = wardrobe_colour(cid, used_tops)
        if part == "hair" and "color" not in out:
            out["color"] = "d8d5d0" if a == "old" else "1b1214"
        v2[part] = out
    if "top" in v2:
        used_tops.add(v2["top"].get("color"))
    acc = []
    for x in as_list(look.pop("accessories", None)):
        name, col = (x, None) if isinstance(x, str) else ((x.get("name"), x.get("color")) if isinstance(x, dict)
                                                         and "name" in x else (next(iter(x.items()))
                                                                               if isinstance(x, dict) and x
                                                                               else (None, None)))
        if not name:
            continue
        used, plan = resolve_part(ctx, "accessories", name, where, None)
        if plan:
            planned.append(("accessories", plan[0], used, plan[1]))
            if plan[0] == "rudraksha":
                col = col or "6b3a1f"
        if not used:
            continue
        c = colour(col, ctx, where) if col else None
        acc.append({used: c} if c else used)
    if acc or kind == "human":
        v2["accessories"] = acc
    cols = look.pop("colors", None) or look.pop("colours", None)
    if isinstance(cols, dict):
        allowed = ("fur", "fur2", "ear", "accent", "crest") if kind == "animal" else ("skin", "shade", "brow", "eye")
        out = {}
        for k, x in cols.items():
            if k in allowed:
                c = colour(x, ctx, where)
                if c:
                    out[k] = c
            else:
                ctx.add("W", "S03", f"look.colors.{k} is not used for a {kind} (ignored)", where)
        if out:
            v2["colors"] = out
    for k in look:
        ctx.add("W", "S03", f"look.{k} is not a look key (ignored)", where)
    if kind != "human":
        if kind == "creature" and isinstance(v2.get("skin"), str):     # a ghost's body colour
            sk_hex = voc.v.get("skin_tones", {}).get(v2["skin"], v2["skin"])
            if isinstance(sk_hex, str) and re.fullmatch(r"#?[0-9a-fA-F]{6}", sk_hex):
                v2.setdefault("colors", {}).setdefault("skin", sk_hex.lstrip("#").lower())
        unused = [k for k in ("hair", "top", "bottom", "shoes", "face", "accessories", "build", "skin")
                  if v2.get(k) and not (k == "skin" and kind == "creature")]
        for k in ("top", "bottom", "shoes", "hair", "face", "accessories", "skin", "build"):
            v2.pop(k, None)
        if unused:
            what = ", ".join(f"look.{k}" for k in unused)
            if kind == "creature":
                ctx.add("W", "S03", f"{what} not used: a creature is drawn as the catalog's floating ghost shape "
                                    f"(only height and a skin colour). For a ghost that looks like a person (a "
                                    f"woman in a white saree, long hair), use kind: human with a pale skin hex "
                                    f"such as skin: \"e6ecf2\"", where)
            else:
                ctx.add("W", "S03", f"{what} not used: an animal is drawn from its species (only height and "
                                    f"colors.fur, fur2, ear)", where)
    return v2, planned


def norm_character(raw: dict, stem: str, ctx: Ctx, src: str, used_tops: set, domain: str | None):
    """-> NewChar dict or None (a reference / refused). Adds items."""
    where = src
    known_keys = {"id", "name", "role", "kind", "species", "gender", "age", "personality", "tags", "scope", "look",
                  "voice", "ref_note", "design", "description", "detail", "notes", "reference_image"}
    rid = raw.get("id") or stem
    cid = slug_id(rid)
    if not cid or not NEW_ID_RE.match(cid):
        ctx.add("E", "S09", f"character id {rid!r} cannot be used (letters, digits, _; start with a letter)", where)
        return None
    if cid != rid:
        ctx.add("F", "S09", f"character id {rid!r} -> '{cid}'", where, frm=rid, to=cid)
    voc = ctx.voc
    if cid in voc.characters and cid not in ctx.own_chars:
        ctx.add("W", "R27", f"{voc.char_name(cid)} already exists; your definition was ignored. Use a new id for a "
                            f"new person.", where, frm=cid)
        return None
    if voc.reserved_character(cid):
        ctx.add("W", "R07", f"'{cid}' is reserved for engine stage {voc.reserved_character(cid)}: your definition "
                            f"was not written (a temporary look is used until then)", where)
        return None
    for k in raw:
        if k not in known_keys:
            ctx.add("W", "S03", f"unknown key '{k}' (ignored)", where)
    name = as_text(raw.get("name"), ctx, where, 40, "name") or cid.replace("_", " ").title()
    role = as_text(raw.get("role"), ctx, where, 40, "role")
    if not role:
        role = "Guest"
        ctx.add("W", "S01", f"{name}: role missing (using 'Guest')", where)
    kind_m = voc.match("kinds", raw.get("kind"), "human")
    kind = kind_m.value or "human"
    species = None
    if kind in ("animal", "creature"):
        sp = str(raw.get("species") or ("dog" if kind == "animal" else "ghost")).strip().lower()
        if sp == "bhoot":
            sp = "ghost"
        eng_list = voc.v["animals_engine" if kind == "animal" else "creatures_engine"]
        drawn = V.SPECIES_DRAWN[kind]
        if sp not in eng_list:
            ctx.add("W", "S04", f"{kind} species '{sp}' is not in the catalog: using '{drawn}'", where)
            sp = drawn
        elif sp != drawn:
            ctx.add("W", "S04p", f"species '{sp}' is drawn as a {drawn} for now (planned)", where)
        species = sp
    gender = str(raw.get("gender") or "").strip().lower()
    if gender in ("m", "man", "boy"):
        gender = "male"
    elif gender in ("f", "woman", "girl", "lady"):
        gender = "female"
    if gender not in voc.v["genders"]:
        if kind == "human":
            ctx.add("W", "S01", f"{name}: gender missing or unknown ({raw.get('gender')!r}): using neutral", where)
        gender = "neutral"
    age_raw = raw.get("age")
    age = None
    if isinstance(age_raw, (int, float)) and not isinstance(age_raw, bool):
        age = age_bucket(age_raw)
        ctx.add("F", "S02", f"age {age_raw} -> '{age}'", where, frm=age_raw, to=age)
    elif isinstance(age_raw, str):
        age = age_bucket(age_raw) if re.fullmatch(r"\s*\d+\s*", age_raw) else None
        if age is None:
            m = voc.match("ages", age_raw.replace("child", "kid").replace("elderly", "old").replace(
                "middle-aged", "adult").replace("middle aged", "adult").replace("senior", "old"))
            age = m.value
    if age not in voc.v["ages"]:
        if kind == "human":
            ctx.add("W", "S01", f"{name}: age missing or unknown ({age_raw!r}): using young", where)
        age = "young"
    personality = as_text(raw.get("personality") or raw.get("description"), ctx, where, 160, "personality")
    if not personality:
        personality = role
        ctx.add("W", "S01", f"{name}: personality missing (using the role)", where)
    tags = []
    for t in as_list(raw.get("tags")):
        s = slug_id(t, KEY_RE, 40)
        if s and s not in tags:
            tags.append(s)
    if not tags and domain:
        tags = [domain]
    scope = str(raw.get("scope") or "reel").strip().lower()
    if scope not in ("reel", "permanent"):
        scope = "reel"
    v2, planned = norm_look(raw.get("look"), gender, age, role, cid, kind, ctx, where, used_tops)
    v2["personality"] = personality
    if species:
        v2["species"] = species
        v2["kind"] = kind
    v2["age"] = age
    v2["gender"] = gender
    for part, wanted, used, stage in planned:
        ctx.add("I", "R05", f"{name}: {part} '{wanted}' is drawn as '{used}' until engine stage {stage}", where)
    voice = norm_voice_req(raw.get("voice"), gender, age, ctx, where)
    design = raw.get("design") if isinstance(raw.get("design"), str) else None
    if design and len(design.encode("utf-8")) > LIMITS["design"]:
        ctx.add("F", "S10", "design notes cut to 16 KB", where)
        design = design.encode("utf-8")[:LIMITS["design"]].decode("utf-8", "ignore")
    ref_note = as_text(raw.get("ref_note"), ctx, where, 300, "ref_note")
    engine_doc = {"id": cid, "name": name, "description": f"{role}. {personality}"[:200], "kind": kind,
                  "age": age, "gender": gender}
    if species:
        engine_doc["species"] = species
    engine_doc["v2"] = v2
    return {"id": cid, "name": name, "role": role, "kind": kind, "gender": gender, "age": age, "tags": tags,
            "scope": scope, "engine": engine_doc, "voice": voice, "design": design, "ref_note": ref_note,
            "planned": planned, "src": src}


def norm_voice_req(v, gender, age, ctx: Ctx, where):
    """{library: id} | {want: {...}} | a string (library id or words, R28)."""
    lib_ids = {e["id"] for e in ctx.voc.voices}
    want = {}
    lib = None
    if isinstance(v, str):
        s = v.strip()
        if s in lib_ids:
            lib = s
        else:
            want = {"words": s}
            ctx.add("F", "V01", f"voice {s!r} is not a library id: read as a request", where)
    elif isinstance(v, dict):
        if isinstance(v.get("library"), str):
            if v["library"] in lib_ids:
                lib = v["library"]
            else:
                want = {"words": v["library"]}
                ctx.add("F", "V01", f"voice '{v['library']}' is not in the voice library: read as a request", where)
        w = v.get("want") if isinstance(v.get("want"), dict) else {k: x for k, x in v.items() if k != "library"}
        for k in ("gender", "age", "style", "language"):
            if isinstance(w.get(k), str):
                want[k] = w[k].strip().lower()
        if w.get("tags"):
            want["tags"] = [str(t) for t in as_list(w.get("tags"))][:8]
    want.setdefault("gender", gender if gender in ("male", "female") else None)
    want.setdefault("age", {"kid": "young", "teen": "young", "young": "young", "adult": "adult",
                            "old": "mature"}.get(age, "young"))
    if age == "kid":
        ctx.add("W", "V05", "the voice library has no kid voices: the nearest young voice is proposed", where)
    return {"library": lib, "want": want}


def choose_voices(ctx: Ctx, cast_of_reels: list[list[str]], current_voice: dict, reel_lang: dict) -> dict:
    """{new char id: library id or None} (5.5): deterministic, per-reel uniqueness, persona rule."""
    voc = ctx.voc
    lib = voc.voices
    by_id = {e["id"]: e for e in lib}
    starred = voc.my_voices
    used_personas = {by_id[k]["persona"] for k in current_voice.values() if k in by_id}
    chosen: dict[str, str | None] = {}
    for cid, nc in ctx.new_chars.items():
        req = nc["voice"]
        mates = set()
        for cast in cast_of_reels:
            if cid in cast:
                mates |= set(cast) - {cid}
        taken = {current_voice.get(m) or chosen.get(m) for m in mates} - {None}
        taken_personas = {by_id[t]["persona"] for t in taken if t in by_id}
        if req["library"] and req["library"] not in taken:
            chosen[cid] = req["library"]
            continue
        if req["library"]:
            ctx.add("F", "V03", f"{nc['name']}: voice '{req['library']}' is already used in a shared reel: the next "
                                f"best is proposed", nc["src"])
            e = by_id.get(req["library"]) or {}
            req = {"want": {**{k: e.get(k) for k in ("gender", "age", "style", "language")},
                            "tags": e.get("tags") or [], **req["want"]}}
        w = req["want"]
        cands = [e for e in lib if (not w.get("gender") or e.get("gender") == w["gender"]) and e["id"] not in taken]
        soft = [e for e in cands if e["persona"] not in taken_personas]
        if soft:
            cands = soft
        if not cands:
            ctx.add("W", "V02", f"{nc['name']} has no voice: pick one in the Voices card", nc["src"])
            chosen[cid] = None
            continue
        words = set(re.split(r"[\s,_\-]+", str(w.get("words") or "").lower())) - {""}
        langs = [reel_lang.get(cid)] if reel_lang.get(cid) else []

        def score(e):
            s = 0
            tags = set(e.get("tags") or [])
            s += 3 * len(tags & set(w.get("tags") or []))
            s += 2 if w.get("age") and e.get("age") == w["age"] else 0
            s += 2 if w.get("style") and e.get("style") == w["style"] else 0
            lang = w.get("language") or (langs[0] if langs else None)
            s += 1 if lang and e.get("language") == lang else 0
            s += 1 if e["id"] in starred else 0
            s += 1 if e["persona"] not in used_personas else 0
            s += sum(1 for x in words if x in e["id"] or x in (e.get("style") or "") or x in tags)
            if set(e["id"].split("_")) & set(voc.characters):   # made for another character (svara_sir_original)
                s -= 4
            return s
        order = {e["id"]: i for i, e in enumerate(lib)}
        best = sorted(cands, key=lambda e: (-score(e), starred.index(e["id"]) if e["id"] in starred else 999,
                                            order[e["id"]]))[0]
        chosen[cid] = best["id"]
        used_personas.add(best["persona"])
    return chosen


# ------------------------------------------------------------------ locations (6)
FULL_WIDTH_DEFAULTS = {"sky": ("bg", "horizon+40", "horizon+40"), "wall": ("bg", "stand", "stand"),
                       "ceiling": ("bg", 190, 190), "mountains": ("bg", "horizon+20", 260),
                       "hills": ("bg", "horizon+40", 160), "floor": ("mg", 1280, "floor"),
                       "ground": ("mg", 1280, "ground"), "water": ("mg", 1280, 240)}
BG_ONLY = {"sky", "wall", "ceiling", "mountains", "hills", "building", "sun", "moon", "cloud"}
MG_ONLY = {"floor", "ground"}
ZONE_SIZE = {"small": (110, 90), "medium": (200, 170), "large": (340, 300), "full": (720, 560)}
ZONE_X = {"left": 190, "right": 530, "center": 360, "far-left": 90, "far-right": 630, "back-wall": 360,
          "floor": 360, "ceiling": 360, "foreground-left": 40, "foreground-right": 680, "foreground-bottom": 360}


def _zone_geom(zone, size, stand_y, n_same, k):
    w, h = ZONE_SIZE.get(size or "medium", ZONE_SIZE["medium"])
    x = ZONE_X.get(zone, 360)
    if zone == "back-wall":
        y = stand_y - 280
    elif zone == "ceiling":
        y = 230
        h = min(h, 120)
    elif zone.startswith("foreground"):
        y = 1280
        if zone == "foreground-bottom":
            w, h = 720, min(h, 320)
        else:
            w, h = min(w, 200), max(h, 600)
    else:
        y = stand_y
    if n_same > 1 and not zone.startswith("foreground"):
        x = x + (k - (n_same - 1) / 2) * (w + 24)
    return round(x), round(y), round(w), round(h)


def other_origin_clash(kind: str, new_id: str, existing: dict | None, doc: dict, ctx: Ctx, where: str,
                       taken) -> str | None:
    """12.2 for a location / prop id that already exists with another origin (another pack, the engine, the user):
    an equal definition is a reference (I R27, returns ""), a different one is renamed <id>_2, _3, ... (F R06,
    returns the new id; references in the pack follow it). None: no clash (create or update by this pack)."""
    if not existing or existing.get("origin") == f"pack:{ctx.pack_id}" or existing.get("kind") == "legacy":
        return None
    cur = None
    try:
        import yaml
        cur = yaml.safe_load(Path(existing["path"]).read_text(encoding="utf-8")) if existing.get("path") else None
    except Exception:  # noqa: BLE001
        cur = None
    strip = (lambda d: {k: v for k, v in d.items() if k != "origin"} if isinstance(d, dict) else d)
    if cur is not None and strip(cur) == strip(doc):
        ctx.add("I", "R27", f"{kind} '{new_id}' already exists with the same definition: used as it is", where)
        return ""
    k = 2
    while f"{new_id}_{k}"[:40] in taken:
        k += 1
    nid = f"{new_id}_{k}"[:40]
    ctx.add("F", "R06", f"{kind} '{new_id}' already exists ({existing.get('origin') or 'user'}) with a different "
                        f"definition: this pack's one is written as '{nid}' and the pack's references follow it",
            where, frm=new_id, to=nid)
    ctx.renamed[(kind, new_id)] = nid
    return nid


def norm_location(raw: dict, stem: str, ctx: Ctx, src: str, genre: str, _renamed: bool = False):
    where = src
    voc = ctx.voc
    n_items = len(ctx.items)
    rid = raw.get("id") or stem
    lid = slug_id(rid, LOC_ID_RE, 40)
    if lid and not lid[0].isalpha():
        lid = "l_" + lid
    if not lid or not LOC_ID_RE.match(lid):
        ctx.add("E", "S09", f"location id {rid!r} cannot be used", where)
        return None
    if lid != rid:
        ctx.add("F", "S09", f"location id {rid!r} -> '{lid}'", where, frm=rid, to=lid)
    if voc.reserved_location(lid):
        st, fb = voc.reserved_location(lid)
        ctx.add("W", "R07", f"'{lid}' is reserved for engine stage {st}: your definition was not written; "
                            f"it renders as '{fb}' until then", where)
        return None
    existing = voc.locations.get(lid)
    if existing and existing.get("origin") not in (f"pack:{ctx.pack_id}",) and existing["kind"] == "legacy":
        ctx.add("W", "R27", f"'{lid}' is already a catalog location; your definition was ignored (use a new id)",
                where)
        return None
    known = {"location", "id", "name", "tags", "fallback", "light", "palette", "set", "layers", "life", "ambience",
             "must_show", "notes", "description"}
    for k in raw:
        if k not in known:
            ctx.add("W", "S03", f"unknown key '{k}' (ignored)", where)
    name = as_text(raw.get("name"), ctx, where, 80, "name") or lid.replace("_", " ").title()
    tags = [slug_id(t, KEY_RE, 24) for t in as_list(raw.get("tags"))][:12]
    tags = [t for t in tags if t]
    fb = raw.get("fallback")
    fbv = None
    if fb is not None:
        hit = [b for b in voc.v["backgrounds"] if V.norm_word(b) == V.norm_word(fb)]
        fbv = hit[0] if hit else None
        if not fbv:
            ctx.add("W", "S04", f"fallback '{fb}' is not a ready location", where)
    if not fbv:
        fbv = fallback_for(tags + [lid] + re.split(r"\W+", name.lower()), voc)
        ctx.add("F", "S01", f"fallback: '{fbv}' (from the location's tags and name)", where, to=fbv)
    light = raw.get("light") if isinstance(raw.get("light"), dict) else {}
    light_out = {"time": light.get("time") if light.get("time") in ("day", "dawn", "dusk", "night", "indoor-day",
                                                                     "indoor-night") else "day",
                 "dir": light.get("dir") if light.get("dir") in ("upper-left", "left", "right", "upper-right", "top")
                 else "upper-left"}
    rim = light.get("rim", "auto")
    light_out["rim"] = rim if rim in ("auto", False) else (colour(rim, ctx, where) or "auto")
    pal_raw = raw.get("palette") if isinstance(raw.get("palette"), dict) else {}
    palette = {}
    for k, x in pal_raw.items():
        role = slug_id(k, KEY_RE, 16)
        h = V.canon_hex(x) or V.COLOURS.get(str(x).lower())
        if role and h:
            palette[role] = h
    if len(palette) < 3:
        base = V.PALETTES.get(genre, V.PALETTES["comedy"])
        for k, x in base.items():
            palette.setdefault(k, x)
    st = raw.get("set") if isinstance(raw.get("set"), dict) else {}
    stand_y = as_int(st.get("stand_y"), 600, 1150, 860, ctx, where, "set.stand_y")
    horizon = as_int(st.get("horizon_y"), 300, 900, 560, ctx, where, "set.horizon_y")
    ext = st.get("extent") if isinstance(st.get("extent"), list) and len(st.get("extent")) == 2 else [-360, 1080]
    try:
        ext = [min(0, int(ext[0])), max(720, int(ext[1]))]
        if ext[1] - ext[0] > 2880:
            ext = [-360, 1080]
    except (TypeError, ValueError):
        ext = [-360, 1080]
    layers_raw = raw.get("layers") if isinstance(raw.get("layers"), dict) else {}
    if not layers_raw:
        ctx.add("W", "S01", f"{name}: no layers: it renders as '{fbv}'", where)
    layers = {}
    pieces_total = 0
    names_seen = set()
    details = []
    slots = []
    moves = []
    for lname in ("bg", "mg", "fg"):
        lr = layers_raw.get(lname)
        if lr is None:
            continue
        if isinstance(lr, list):
            lr = {"pieces": lr}
        if not isinstance(lr, dict):
            continue
        out = {"depth": float(lr.get("depth", {"bg": 0.3, "mg": 1.0, "fg": 1.35}[lname]))
               if isinstance(lr.get("depth", 0), (int, float)) else {"bg": 0.3, "mg": 1.0, "fg": 1.35}[lname]}
        if lname == "bg":
            out["haze"] = max(0.0, min(0.6, float(lr.get("haze", 0.25)) if isinstance(lr.get("haze", 0.25),
                                                                                     (int, float)) else 0.25))
        if lname == "fg":
            out["blur"] = max(0, min(12, int(lr.get("blur", 6)) if isinstance(lr.get("blur", 6), (int, float))
                                 else 6))
        img = lr.get("image")
        if isinstance(img, str):
            img = {"prompt": img}
        if isinstance(img, dict):
            out["image"] = norm_image(img, lname, lid, ctx, f"{where} > layers.{lname}.image")
            slots.append(f"{lid}/{lname}")
        pcs = []
        zone_count: dict = {}
        plist = [p for p in as_list(lr.get("pieces")) if isinstance(p, dict)]
        for p in plist:
            z = p.get("at")
            if isinstance(z, str):
                zone_count[(z, p.get("size"))] = zone_count.get((z, p.get("size")), 0) + 1
        zone_k: dict = {}
        for j, p in enumerate(plist):
            pw = f"{where} > layers.{lname}.pieces {j + 1}"
            pc = norm_piece(p, ctx, pw, palette, stand_y, horizon, zone_count, zone_k)
            if pc is None:
                continue
            target = pc.pop("_layer", None)
            if target and target != lname:
                moves.append((target, pc))
                ctx.add("F", "S04", f"piece '{pc['piece']}' moved to the {target} layer "
                                    f"({'floors stand in mg' if target == 'mg' else 'far things are bg' if target == 'bg' else 'foreground'})",
                        pw)
                continue
            pcs.append(pc)
        out["pieces"] = pcs
        layers[lname] = out
    for target, pc in moves:
        layers.setdefault(target, {"depth": {"bg": 0.3, "mg": 1.0, "fg": 1.35}[target], "pieces": []})
        layers[target].setdefault("pieces", []).append(pc)
    for lname, lay in layers.items():
        for pc in lay.get("pieces") or []:
            pieces_total += 1
            n = pc.get("name")
            if n:
                if n in names_seen:
                    ctx.add("W", "S09", f"piece name '{n}' used twice", where)
                names_seen.add(n)
                if pc.get("detail"):
                    details.append(n)
    if pieces_total > LIMITS["pieces"]:
        ctx.add("E", "S10", f"{name}: more than {LIMITS['pieces']} pieces", where)
    if layers and not (layers.get("bg", {}).get("pieces") or layers.get("bg", {}).get("image")):
        ctx.add("W", "A01", f"{name}: the bg layer has no pieces and no image: the fallback '{fbv}' is drawn", where)
    if pieces_total and not 2 <= len(details) <= 4:
        ctx.add("W", "S11", f"{name}: {len(details)} detail pieces (the skill asks for 2-4 story details)", where)
    life = []
    for j, lf in enumerate(as_list(raw.get("life"))[:LIMITS["life"]]):
        if isinstance(lf, str):
            lf = {"type": lf}
        if not isinstance(lf, dict):
            continue
        t = str(lf.get("type") or "").strip().lower().replace(" ", "_").replace("-", "_")
        if t not in voc.life:
            ctx.add("W", "S04", f"life '{lf.get('type')}' is not in the catalog (dropped)", f"{where} > life {j + 1}")
            continue
        e = {"type": t}
        for k, x in lf.items():
            if k == "type":
                continue
            if k in ("every",):
                e[k] = time_spec(x, ctx, where, "life.every")
            elif isinstance(x, (str, int, float, bool)):
                e[k] = x
        life.append(e)
    if len(life) > 2:
        ctx.add("W", "S11", f"{name}: {len(life)} life actors (the skill asks for 1-2)", where)
    amb = raw.get("ambience")
    if amb not in (None, "none"):
        a = str(amb).strip().lower()
        if a not in ctx.voc.allowed("ambience"):
            snd = V._engine("sound")            # G11: location-file names and spellings (horror-drone -> drone)
            try:
                a = (snd.resolve_ambience(a) if snd is not None else None) or a
            except Exception:  # noqa: BLE001
                pass
        if a not in ctx.voc.allowed("ambience"):
            ctx.add("W", "S04", f"ambience '{amb}' is not in the catalog (dropped)", where)
            amb = None
        else:
            amb = a
    loc = {"location": 1, "id": lid, "name": name, "origin": f"pack:{ctx.pack_id}", "tags": tags, "fallback": fbv,
           "light": light_out, "palette": palette, "set": {"extent": ext, "stand_y": stand_y, "horizon_y": horizon},
           "layers": layers, "life": life}
    if amb:
        loc["ambience"] = amb
    ms = [m for m in as_list(raw.get("must_show")) if isinstance(m, str) and m in names_seen]
    if ms:
        loc["must_show"] = ms
    if raw.get("notes"):
        loc["notes"] = as_text(raw.get("notes"), ctx, where, 300, "notes")
    if not _renamed:
        nid = other_origin_clash("location", lid, existing, loc, ctx, where,
                                 set(voc.locations) | set(ctx.new_locs))
        if nid == "":
            return None
        if nid:
            keep = ctx.items[-1]
            del ctx.items[n_items:]                 # build again under the new id (slots, notes) without duplicates
            ctx.items.append(keep)
            return norm_location(dict(raw, id=nid), nid, ctx, src, genre, _renamed=True)
    ctx.add("I", "R05", f"location '{lid}' is drawn as '{fbv}' until engine stage G9 (pieces and images)", where)
    return {"id": lid, "doc": loc, "fallback": fbv, "slots": slots, "details": details, "src": src}


def fallback_for(words, voc) -> str:
    w = {V.norm_word(x) for x in words if x}
    text = " ".join(w)

    def has(*ks):
        return any(k in text for k in ks)
    night = has("night")
    if has("horror", "abandoned", "ruin", "haunted", "ghost"):
        r = "abandoned-house"
    elif has("corridor", "hallway"):
        r = "dark-corridor"
    elif has("office", "work", "cubicle"):
        r = "office"
    elif has("school", "class", "college"):
        r = "classroom"
    elif has("indoor") and night:
        r = "night-room"
    elif has("home", "house", "room", "kitchen"):
        r = "home"
    elif has("sacred", "temple", "ashram", "mandir", "ghat"):
        r = "temple"
    elif has("transport", "metro", "station", "bus", "train", "market", "street", "road", "city"):
        r = "plain"
    elif has("nature", "jungle", "forest", "woods") and night:
        r = "forest"
    elif has("jungle", "forest", "woods"):
        r = "forest"
    elif has("nature", "river", "mountain", "hill", "field", "village"):
        r = "mountains"
    elif has("sport", "track", "race"):
        r = "track"
    elif has("gym"):
        r = "gym"
    elif has("stage", "theatre", "theater"):
        r = "stage"
    elif has("roof", "terrace"):
        r = "rooftop-sunrise"
    else:
        r = "plain"
    return r if r in voc.v["backgrounds"] else "plain"


def norm_image(img: dict, layer: str, lid: str, ctx: Ctx, where: str) -> dict:
    out = {}
    if "file" in img:
        ctx.add("I", "S03", "image.file is not used (the slot is the location and layer)", where)
    if "stand_y" in img:
        ctx.add("I", "S03", "image.stand_y is not used", where)
    size = img.get("size")
    try:
        w, h = (int(size[0]), int(size[1])) if isinstance(size, (list, tuple)) and len(size) == 2 else (1152, 2048)
    except (TypeError, ValueError):
        w, h = 1152, 2048
    if not (720 <= min(w, h) and max(w, h) <= 4096 and 0.5 <= w / h <= 0.8):
        ctx.add("F", "A04", f"image size {w}x{h} -> 1152x2048 (portrait 9:16)", where)
        w, h = 1152, 2048
    out["size"] = [w, h]
    prompt = as_text(img.get("prompt"), ctx, where, 2000, "prompt") or ""
    out["prompt"] = prompt
    if img.get("negative"):
        out["negative"] = as_text(img.get("negative"), ctx, where, 600, "negative")
    if layer == "bg":
        out["alpha"] = False
    else:
        out["alpha"] = True
        # "pure flat #00FF00 green", "#00FF00 green", "green screen": the key colour itself, not green things
        plain = re.sub(r"(?:(?:#?00ff00|pure|flat|plain|solid|chroma|key|screen|background)\W*)+(?:#?00ff00|green)\b"
                       r"|green\W*(screen|background|chroma)", " ", prompt.lower())
        green = re.search(r"\b(foliage|grass|green|leaf|leaves|tree|trees|jungle|forest|bush|bushes|plant|plants|"
                          r"vine|vines|moss|branch|branches)\b", plain)
        ch = V.canon_hex(img.get("chroma")) if img.get("chroma") else None
        default = "ff00ff" if green else "00ff00"
        if ch is None:
            ch = default
        elif ch == "00ff00" and green:
            ctx.add("F", "S08", "chroma -> ff00ff (magenta): the layer shows green things", where)
            ch = "ff00ff"
        out["chroma"] = ch
    out["snap"] = as_bool(img.get("snap"), True) if "snap" in img else True
    return out


def norm_piece(p: dict, ctx: Ctx, where: str, palette: dict, stand_y: int, horizon: int, zone_count: dict,
               zone_k: dict):
    voc = ctx.voc
    name_raw = p.get("piece") or p.get("type") or p.get("kind")
    m = voc.match("pieces", name_raw)
    if m.value is None:
        ctx.add("W", "S04", f"piece '{name_raw}' is not in the catalog (dropped)", where)
        return None
    if m.how not in ("exact", "normalised"):
        ctx.add("F", "S04", f"piece '{name_raw}' -> '{m.value}'", where, frm=name_raw, to=m.value)
    pid = m.value
    meta = voc.pieces.get(pid, {})
    out = {"piece": pid}
    if p.get("name"):
        n = slug_id(p["name"], KEY_RE, 24)
        if n and n[0].isalpha():
            out["name"] = n
    full = meta.get("full_width")
    layer_rule = "bg" if pid in BG_ONLY else "mg" if pid in MG_ONLY else None
    zone = p.get("at")
    if isinstance(zone, str):
        zm = voc.match("zones", zone)
        zone = zm.value
    else:
        zone = None
    size = p.get("size") if p.get("size") in V.ZONE_SIZES else "medium"
    if full:
        lay, y, h = FULL_WIDTH_DEFAULTS.get(pid, ("bg", stand_y, stand_y))

        def ev(x):
            if x == "stand":
                return stand_y
            if x == "floor":
                return 1280 - (stand_y - 160)
            if x == "ground":
                return 1280 - horizon + 40
            if isinstance(x, str) and x.startswith("horizon+"):
                return horizon + int(x.split("+")[1])
            return x
        out["y"] = num_or(p.get("y"), ev(y))
        out["h"] = num_or(p.get("h"), ev(h))
    elif all(isinstance(p.get(k), (int, float)) and not isinstance(p.get(k), bool) for k in ("x", "y", "w", "h")):
        for k in ("x", "y", "w", "h"):
            out[k] = round(float(p[k]), 1)
        if zone:
            out["at"] = zone
    else:
        if not zone:
            zone = "floor" if pid not in ("window", "clock", "frame", "calendar", "poster", "board", "map", "display",
                                          "sign", "lamp", "fan", "handrail") else "back-wall"
            if pid in ("fan", "handrail") or (pid == "lamp" and str((p.get("params") or {}).get("kind")) in
                                              ("ceiling", "tube", "bulb")):
                zone = "ceiling"
            ctx.add("F", "S01", f"piece '{pid}' has no position: placed at '{zone}'", where)
        key = (p.get("at"), p.get("size"))
        k = zone_k.get(key, 0)
        zone_k[key] = k + 1
        x, y, w, h = _zone_geom(zone, size, stand_y, zone_count.get(key, 1), k)
        for kk, vv in (("x", x), ("y", y), ("w", w), ("h", h)):
            out[kk] = num_or(p.get(kk), vv)
        out["at"] = zone
        out["size"] = size
        if zone.startswith("foreground"):
            layer_rule = "fg"
    if p.get("color") is not None:
        out["color"] = p["color"] if str(p["color"]).lower() in palette else colour(p["color"], ctx, where, palette)
    if p.get("color2") is not None:
        out["color2"] = p["color2"] if str(p["color2"]).lower() in palette else colour(p["color2"], ctx, where,
                                                                                     palette)
    rep = p.get("repeat")
    if isinstance(rep, dict):
        try:
            out["repeat"] = {"n": max(1, min(20, int(rep.get("n", 1)))), "dx": float(rep.get("dx", 100))}
        except (TypeError, ValueError):
            pass
    if "flip" in p:
        out["flip"] = as_bool(p["flip"])
    params = p.get("params") if isinstance(p.get("params"), dict) else {}
    # YAML 1.1 reads a bare `on:` / `off:` key as a boolean: give the param its name back
    params = {({True: "on", False: "off"}.get(k, k) if isinstance(k, bool) else k): v for k, v in params.items()}
    for k, x in p.items():   # params written at the top level by mistake
        if k in (meta.get("params") or {}) and k not in params and k not in ("x", "y", "w", "h", "size"):
            params[k] = x
    pout = {}
    for k, x in params.items():
        spec = (meta.get("params") or {}).get(k)
        if spec is None:
            ctx.add("W", "S03", f"piece '{pid}': param '{k}' is not used (ignored)", where)
            continue
        if isinstance(spec, list) and spec and isinstance(spec[0], str):
            mm = [s for s in spec if V.norm_word(s) == V.norm_word(x)]
            if mm:
                pout[k] = mm[0]
            else:
                ctx.add("W", "S04", f"piece '{pid}': {k} '{x}' is not one of {', '.join(spec)} (ignored)", where)
        elif isinstance(spec, list):
            try:
                pout[k] = max(spec[0], min(spec[1], float(x)))
            except (TypeError, ValueError):
                ctx.add("W", "S02", f"piece '{pid}': {k} must be a number (ignored)", where)
        elif spec == "bool":
            pout[k] = as_bool(x)
        elif spec == "item":
            mi = ctx.voc.match("items", x, None)
            if mi.value:
                pout[k] = mi.value
                if mi.how in ("synonym", "fuzzy", "contains"):
                    ctx.add("F", "S04", f"piece '{pid}': item '{x}' -> '{mi.value}'", where, frm=x, to=mi.value)
            else:
                ctx.add("W", "S04", f"piece '{pid}': item '{x}' is not in the catalog (ignored)", where)
        elif isinstance(spec, str) and spec.startswith("text"):
            n = int(spec[4:])
            if is_lang_map(x):
                pout[k] = {lk: (as_text(v, ctx, where, n, k) or "") for lk, v in lang_map(x).items()}
            else:
                pout[k] = as_text(x, ctx, where, n, k) or ""
        else:
            pout[k] = x
    if pout:
        out["params"] = pout
    for k in ("detail", "seat", "over_image"):
        if k in p:
            out[k] = as_bool(p[k])
    if out.get("seat") and not meta.get("seat"):
        ctx.add("W", "S04", f"piece '{pid}' cannot be sat on (seat removed)", where)
        out.pop("seat")
    if layer_rule:
        out["_layer"] = layer_rule
    return out


def num_or(v, default):
    return round(float(v), 1) if isinstance(v, (int, float)) and not isinstance(v, bool) else default


# ------------------------------------------------------------------ props (7)
def norm_prop(raw: dict, stem: str, ctx: Ctx, src: str, _renamed: bool = False):
    where = src
    voc = ctx.voc
    n_items = len(ctx.items)
    rid = raw.get("id") or stem
    pid = slug_id(rid)
    if not pid or not NEW_ID_RE.match(pid):
        ctx.add("E", "S09", f"prop id {rid!r} cannot be used", where)
        return None
    if pid in voc.v["props"] or pid in voc.v["held"] or pid in V.RESERVED["props"]:
        ctx.add("W", "R27", f"'{pid}' is already a catalog prop or held item; your definition was ignored", where)
        return None
    name = as_text(raw.get("name"), ctx, where, 40, "name") or pid
    fb = raw.get("fallback")
    fbv = "none"
    if fb not in (None, "none"):
        if fb in voc.v["props"] or fb in voc.v["held"]:
            fbv = fb
        else:
            m = voc.match("held", fb)
            fbv = m.value if m.value in voc.v["held"] else "none"
    held_like = raw.get("held_like")
    hl = None
    if held_like:
        m = voc.match("held", held_like)
        hl = m.value if m.value in voc.v["held"] else None
        if not hl:
            ctx.add("W", "S04", f"held_like '{held_like}' is not a held item (ignored)", where)
    if hl and fbv == "none":
        fbv = hl
    size = raw.get("size") if isinstance(raw.get("size"), list) and len(raw.get("size")) == 2 else [60, 60]
    try:
        size = [max(10, min(400, int(size[0]))), max(10, min(400, int(size[1])))]
    except (TypeError, ValueError):
        size = [60, 60]
    doc = {"prop": 1, "id": pid, "name": name, "origin": f"pack:{ctx.pack_id}", "fallback": fbv, "size": size}
    if hl:
        doc["held_like"] = hl
    slots = []
    if isinstance(raw.get("pieces"), list):
        zc, zk = {}, {}
        doc["pieces"] = [x for x in (norm_piece(p, ctx, where, {}, 0, 0, zc, zk) for p in raw["pieces"]
                                     if isinstance(p, dict)) if x]
        for x in doc["pieces"]:
            x.pop("_layer", None)
    if isinstance(raw.get("image"), (dict, str)):
        img = raw["image"] if isinstance(raw["image"], dict) else {"prompt": raw["image"]}
        doc["image"] = norm_image(img, "fg", pid, ctx, where)
        slots.append(f"props/{pid}")
    if raw.get("text") is not None:
        t = raw["text"]
        doc["text"] = {k: as_text(v, ctx, where, 40, "text") for k, v in lang_map(t).items()} if is_lang_map(t) \
            else as_text(t, ctx, where, 40, "text")
    ctx.add("I", "R05", f"prop '{pid}' is drawn as '{fbv}' until engine stage G9", where)
    if not _renamed:
        nid = other_origin_clash("prop", pid, voc.pack_props.get(pid), doc, ctx, where,
                                 set(voc.pack_props) | set(ctx.new_props))
        if nid == "":
            return None
        if nid:
            keep = ctx.items[-1]
            del ctx.items[n_items:]
            ctx.items.append(keep)
            return norm_prop(dict(raw, id=nid), nid, ctx, src, _renamed=True)
    return {"id": pid, "doc": doc, "fallback": fbv, "held_like": hl, "slots": slots, "src": src}


__all__ = ["Ctx", "Upgrade", "norm_manifest", "norm_character", "norm_location", "norm_prop", "choose_voices",
           "LIMITS", "slug_id", "short", "time_spec", "seconds", "as_text", "as_list", "as_bool", "as_int",
           "is_lang_map", "lang_map", "lang_key", "fold_lang_siblings", "norm_languages", "norm_genre",
           "norm_domain", "colour", "GENERIC_PEOPLE", "PEOPLE_KIND", "NEW_ID_RE", "KEY_RE", "LANGS",
           "LANG_SUFFIX", "TSPEC_KEYS", "NUM_SECONDS_KEYS", "copy"]
