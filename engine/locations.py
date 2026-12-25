"""G9 (S12 + S15): locations as data. `locations/<id>.yaml` (engine library), `locations/_user/<id>.yaml` (reel
packs) and `<episode dir>/locations/<id>.yaml`; images in `assets/locations/<id>/<layer>.png`. The format is
docs/PACK_V3_SPEC.md section 6 (deltas in docs/ENGINE_V2_LOG.md G9).

A location has three layers drawn by the camera (engine/framing.py) or the slot staging (engine/shots.py):

    bg   the place: walls, sky, windows, story details. Drawn on the wall plane and hazed towards the palette
         `wall` (indoor) or `sky` (outdoor) colour, so it has lower contrast than the cast (skill §7).
    mg   at the characters' depth: the floor / ground, furniture, background people. Drawn behind the cast.
    fg   partly in frame, softly blurred, in front of the cast: a desk edge, a pole, a branch. Screen anchored
         (design frame 720 x 1280 at rest) with its own parallax on camera moves; never inside the face safe box.

Each layer is pieces (engine/pieces.py) and/or one image. Images are decoded with Pillow (pixel caps, single
frame, metadata dropped), palette-snapped to the flat style (median filter + k-means to <= 8 colours pulled
towards the location palette) and cached by content hash. Life actors (`life:`) animate pieces or add passers-by
and particles; their state goes into the frame telemetry so the checker can see the background move every second.

Unknown ids never crash: an unknown location draws its fallback (or the preset default), an unknown piece draws a
neutral placeholder block, an unknown life type is dropped; each records a warning that reaches the telemetry
header and engine/direction_check.py (`locations` item).
"""
import copy
import hashlib
import math
import os
import random
import re
from pathlib import Path

import cairo
import numpy as np
import yaml

from . import ROOT, W, H
from . import pieces as P
from .flat import INK, src, mix, darker, ell_path, rrect_path
from .anim import val

ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}$")
LAYERS = ("bg", "mg", "fg")
LAYER_DEFAULTS = {"bg": {"depth": .3, "haze": .25, "blur": 0.0}, "mg": {"depth": 1.0, "haze": 0.0, "blur": 0.0},
                  "fg": {"depth": 1.35, "haze": 0.0, "blur": 9.0}}
ROLES = ("sky", "wall", "floor", "trim", "wood", "metal", "foliage", "accent", "dark", "light", "main")
# skill §10 mood palettes (background, main, accent); presets/<genre>.yaml direction.mood_palette is the live value
MOODS = {"comedy": ("f9c86b", "2f7fd6", "e8483a"), "horror": ("0e1424", "3a4a5e", "b3202a"),
         "thriller": ("101820", "2f6f7e", "f2a93b"), "romance": ("ffd6c9", "c85c7a", "ffb347"),
         "drama": ("3b3a4f", "8c7a6b", "e2b77a"), "facts": ("10243e", "1fa3a3", "ffd23f"),
         "motivational": ("1b1f3b", "f26b38", "ffe08a"), "motivation": ("1b1f3b", "f26b38", "ffe08a"),
         "kids": ("bdebff", "6ccb5f", "ff8a3d"), "mythology": ("f3d9a4", "b5542a", "e8b83a")}
EXT = (-1400.0, -1100.0, 2200.0, 2600.0)       # every set is drawn at least over this design box (camera room)
SAFE_DU = (65 / 1.5, 269 / 1.5, 950 / 1.5, 1248 / 1.5)     # platform safe box in design units
FG_SKIP_SIZES = {"insert", "ecu", "pov", "ots", "split"}
IMG_MAX_PIXELS = 16_777_216
IMG_MAX_SIDE = 4096
IMG_MAX_BYTES = 20 * 1024 * 1024
LIGHT_TIMES = ("day", "dawn", "dusk", "night", "indoor-day", "indoor-night")
LIGHT_DIRS = ("upper-left", "left", "right", "upper-right", "top")

_CTX = {"root": Path(ROOT), "extra": [], "mood": None, "preset_colors": {}}
_CACHE = {}
_IMG = {}
_FG = {}


# ------------------------------------------------------------------ search paths and registry
def use(root=ROOT, ep_dir=None, preset=None):
    """Set the search context for this process (render.prepare calls it): engine library, pack locations, the
    episode's own folder; the genre preset's mood palette for palette-derived roles."""
    _CTX["root"] = Path(root)
    _CTX["extra"] = [Path(ep_dir)] if ep_dir else []
    dr = (preset or {}).get("direction") if isinstance((preset or {}).get("direction"), dict) else {}
    pal = dr.get("mood_palette") if isinstance(dr.get("mood_palette"), dict) else \
        dr.get("palette") if isinstance(dr.get("palette"), dict) else None
    _CTX["mood"] = pal if pal and {"background", "main", "accent"} <= set(pal) else None
    _CTX["mood_blend"] = float(dr.get("location_mood", 0.0) or 0.0)
    bgs = (preset or {}).get("backgrounds") if isinstance((preset or {}).get("backgrounds"), dict) else {}
    _CTX["preset_colors"] = bgs.get("colors") if isinstance(bgs.get("colors"), dict) else {}


def episode_dir(ep_dir):
    """Search an episode folder's own locations/ and assets/ too (schema checks before a render's use())."""
    if ep_dir and Path(ep_dir) not in _CTX["extra"]:
        _CTX["extra"] = [Path(ep_dir)]


def _dirs():
    r = _CTX["root"]
    out = [r / "locations", r / "locations" / "_user"]
    out += [d / "locations" for d in _CTX["extra"]]
    return out


def _asset_dirs(lid):
    r = _CTX["root"]
    out = [r / "assets" / "locations" / lid]
    out += [d / "assets" / "locations" / lid for d in _CTX["extra"]]
    return out


def canon(name):
    return str(name or "").strip().lower().replace("-", "_").replace(" ", "_")


def _file_for(name):
    n = canon(name)
    if not ID_RE.match(n):
        return None
    for d in _dirs():
        p = d / f"{n}.yaml"
        if p.is_file():
            return p
    return None


def list_locations(root=None):
    """Every location id the engine can draw (library, pack, episode)."""
    if root is not None:
        dirs = [Path(root) / "locations", Path(root) / "locations" / "_user"]
    else:
        dirs = _dirs()
    out = set()
    for d in dirs:
        if d.is_dir():
            out.update(p.stem for p in d.glob("*.yaml") if ID_RE.match(p.stem))
    return sorted(out)


def has(name):
    return name is not None and _file_for(name) is not None


def get(name):
    """-> parsed location dict (cached by file mtime) or None."""
    p = _file_for(name)
    if p is None:
        return None
    key = str(p)
    mt = p.stat().st_mtime_ns
    hit = _CACHE.get(key)
    if hit and hit[0] == mt:
        return hit[1]
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception as e:      # noqa: BLE001 - a broken file never crashes a render
        raw = {"_error": f"{p.name}: {e}"}
    loc = parse(raw, p.stem, p)
    _CACHE[key] = (mt, loc)
    return loc


# ------------------------------------------------------------------ parsing (lenient, never raises)
def _num(v, default, lo=None, hi=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def parse(raw, lid, path=None):
    warn = []
    if not isinstance(raw, dict):
        raw = {"_error": "not a mapping"}
    if raw.get("_error"):
        warn.append(f"location '{lid}' could not be read ({raw['_error']}): fallback drawn")
    st = raw.get("set") if isinstance(raw.get("set"), dict) else {}
    ext = st.get("extent") if isinstance(st.get("extent"), (list, tuple)) and len(st.get("extent")) == 2 else [-360, 1080]
    x0, x1 = _num(ext[0], -360.0, -2880, 0), _num(ext[1], 1080.0, 720, 3600)
    light = raw.get("light") if isinstance(raw.get("light"), dict) else {}
    tags = [str(t).lower() for t in (raw.get("tags") or []) if isinstance(t, (str, int))]
    time_ = str(light.get("time") or ("indoor-day" if "indoor" in tags else "day"))
    if time_ not in LIGHT_TIMES:
        warn.append(f"light.time '{time_}' unknown (day used)")
        time_ = "day"
    ldir = str(light.get("dir") or "upper-left")
    if ldir not in LIGHT_DIRS:
        warn.append(f"light.dir '{ldir}' unknown (upper-left used)")
        ldir = "upper-left"
    rim = light.get("rim", "auto")
    loc = {"id": lid, "name": str(raw.get("name") or lid.replace("_", " ").title()), "tags": tags,
           "fallback": canon(raw.get("fallback") or "") or None, "path": str(path) if path else None,
           "light": {"time": time_, "dir": ldir, "rim": rim, "dir_given": bool(light.get("dir"))},
           "palette": {str(k).lower(): _hex(v) for k, v in (raw.get("palette") or {}).items()
                       if isinstance(raw.get("palette"), dict) and _hex(v)},
           "extent": (x0, x1), "stand": _num(st.get("stand_y", 860), 860.0, 400, 1200),
           "horizon": _num(st.get("horizon_y", 560), 560.0, 200, 1000),
           "layers": {}, "life": [], "must_show": [], "warnings": warn, "ambience": raw.get("ambience"),
           "error": bool(raw.get("_error")),
           "legacy_colors": ({str(k): str(v) for k, v in raw["legacy_colors"].items()}
                             if isinstance(raw.get("legacy_colors"), dict) else bool(raw.get("legacy_colors")))}
    if isinstance(raw.get("palette"), dict):
        bad = [k for k, v in raw["palette"].items() if not _hex(v)]
        if bad:
            warn.append(f"palette roles with unreadable colours dropped: {', '.join(map(str, bad))}")
    names = {}
    idx = 0
    layers_raw = raw.get("layers") if isinstance(raw.get("layers"), dict) else {}
    for ln in LAYERS:
        lr = layers_raw.get(ln)
        if isinstance(lr, list):
            lr = {"pieces": lr}
        if not isinstance(lr, dict):
            continue
        dflt = LAYER_DEFAULTS[ln]
        L = {"depth": _num(lr.get("depth"), dflt["depth"], 0, 2), "haze": _num(lr.get("haze"), dflt["haze"], 0, .6),
             "blur": _num(lr.get("blur"), dflt["blur"], 0, 16), "pieces": [], "image": None}
        if ln == "fg":
            L["shade"] = _num(lr.get("shade"), FG_SHADE, 0, .8)
        img = lr.get("image")
        if isinstance(img, dict) or isinstance(img, str):
            L["image"] = img if isinstance(img, dict) else {"file": img}
        for j, pr in enumerate(lr.get("pieces") or []):
            if not isinstance(pr, dict):
                continue
            for pc in _expand(pr, ln, j, warn):
                pc["idx"] = idx
                idx += 1
                L["pieces"].append(pc)
                if pc.get("name"):
                    names.setdefault(pc["name"], pc)
                    if pc.get("base"):
                        names.setdefault(pc["base"], pc)
        loc["layers"][ln] = L
    if "bg" not in loc["layers"]:
        warn.append("no bg layer: the fallback is drawn")
    loc["place"] = place_list(raw.get("place"), warn, "place")
    # life actors
    for j, lf in enumerate(raw.get("life") or []):
        if isinstance(lf, str):
            lf = {"type": lf}
        if not isinstance(lf, dict):
            continue
        t = canon(lf.get("type"))
        if t not in P.LIFE:
            warn.append(f"life '{lf.get('type')}' is not in the catalog (dropped)")
            continue
        e = dict(lf, type=t)
        spec_ = P.LIFE[t]["params"]
        for k in [k for k in e if k != "type"]:
            sp = spec_.get(k)
            if sp is None:
                warn.append(f"life '{t}': param '{k}' is not used (ignored)")
                del e[k]
            elif isinstance(sp, list) and sp and isinstance(sp[0], str) and str(e[k]) not in sp:
                warn.append(f"life '{t}': {k} '{e[k]}' is not one of {', '.join(sp)} (default used)")
                del e[k]
            elif isinstance(sp, list) and len(sp) == 2 and not isinstance(sp[0], str):
                try:
                    if isinstance(e[k], bool):
                        raise TypeError
                    float(e[k])
                except (TypeError, ValueError):
                    warn.append(f"life '{t}': {k} '{e[k]}' is not a number (default used)")
                    del e[k]
        if "every" in e:
            e["every"] = _secs(e["every"], 3.5)
        loc["life"].append(e)
    for lf in loc["life"]:
        tgt = lf.get("target")
        if tgt is None:
            continue
        hit = [pc for L in loc["layers"].values() for pc in L["pieces"]
               if tgt in (pc.get("name"), pc.get("base"), pc["piece"])]
        if not hit:
            warn.append(f"life '{lf['type']}' target '{tgt}' matches no piece")
        for pc in hit:
            pc.setdefault("life", {})[lf["type"]] = lf
    ms = raw.get("must_show")
    loc["must_show"] = [str(m) for m in ms] if isinstance(ms, list) else \
        list(dict.fromkeys(pc.get("base") or pc["name"] for L in loc["layers"].values() for pc in L["pieces"]
                           if pc.get("detail") and pc.get("name")))
    for m in loc["must_show"]:
        if m not in names:
            warn.append(f"must_show '{m}' names no piece")
    loc["names"] = names
    loc["details"] = list(dict.fromkeys(pc.get("base") or pc["name"] for L in loc["layers"].values()
                                        for pc in L["pieces"] if pc.get("detail") and pc.get("name")))
    loc["kind"] = ("images" if any((L.get("image") and not L["pieces"]) for L in loc["layers"].values()) and
                   not any(L["pieces"] for L in loc["layers"].values()) else
                   "mixed" if any(L.get("image") for L in loc["layers"].values()) else "pieces")
    if not loc["fallback"]:
        loc["fallback"] = fallback_by_tags(tags)
    return loc


def fallback_by_tags(tags):
    """docs/PACK_V3_SPEC.md 11.5: the legacy background used when a location cannot be drawn."""
    t = set(tags)
    if {"indoor", "night"} <= t:
        return "night-room"
    for keys, fb in ((("office", "work"), "office"), (("school", "classroom"), "classroom"), (("home",), "home"),
                     (("transport", "metro", "station", "bus", "market"), "street"),
                     (("sacred", "temple", "ashram"), "temple"), (("horror", "abandoned", "ruins"), "abandoned-house"),
                     (("corridor",), "dark-corridor"), (("sports",), "track"), (("gym",), "gym"), (("stage",), "stage")):
        if t & set(keys):
            return fb
    if "nature" in t:
        return "forest" if "night" in t else "mountains"
    return "plain"


def _secs(v, default):
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    m = re.match(r"^\s*([0-9.]+)\s*s?\s*$", str(v or ""))
    return float(m.group(1)) if m else default


def _hex(v):
    if not isinstance(v, (str, int)):
        return None
    s = str(v).strip().lstrip("#").lower()
    if isinstance(v, int):
        s = f"{v:06d}"
    return s if re.match(r"^[0-9a-f]{6}$", s) else None


def _expand(pr, layer, j, warn):
    """One YAML piece -> resolved piece dicts (repeat copies get <name><k>)."""
    pid = canon(pr.get("piece") or pr.get("type") or "")
    if pid not in P.PIECES:
        warn.append(f"piece '{pr.get('piece')}' (layers.{layer} #{j + 1}) is not in the catalog: neutral block drawn")
    meta = P.PIECES.get(pid, {"params": {}, "defaults": {}, "full_width": False, "color": "trim", "color2": None})
    prm = dict(meta.get("defaults") or {})
    given = pr.get("params") if isinstance(pr.get("params"), dict) else {}
    # YAML 1.1 reads a bare `on:` / `off:` / `yes:` key as a boolean: give the param its name back
    given = {({True: "on", False: "off"}.get(k, k) if isinstance(k, bool) else k): v for k, v in given.items()}
    for k, v in given.items():
        spec = (meta.get("params") or {}).get(k)
        if spec is None:
            warn.append(f"piece '{pid}': param '{k}' is not used (ignored)")
            continue
        if isinstance(spec, list) and spec and isinstance(spec[0], str):
            if str(v) not in spec:
                warn.append(f"piece '{pid}': {k} '{v}' is not one of {', '.join(spec)} (default used)")
                continue
            prm[k] = str(v)
        elif isinstance(spec, list):
            prm[k] = _num(v, prm.get(k, spec[0]), spec[0], spec[1])
        elif spec == "bool":
            prm[k] = bool(v) if not isinstance(v, str) else v.lower() in ("true", "yes", "on", "1")
        else:
            prm[k] = v
    full = meta.get("full_width")
    y = _num(pr.get("y"), 860.0)
    h = _num(pr.get("h"), 200.0, 1, 6000)
    base = {"piece": pid, "x": _num(pr.get("x"), 360.0), "y": y, "w": _num(pr.get("w"), 100.0, 1, 8000), "h": h,
            "color": pr.get("color", meta.get("color") or "trim"), "color2": pr.get("color2", meta.get("color2") or "trim"),
            "prm": prm, "flip": bool(pr.get("flip")), "detail": bool(pr.get("detail")), "seat": bool(pr.get("seat")),
            "over_image": bool(pr.get("over_image")), "layer": layer, "full": bool(full)}
    for k in ("avoid", "cheat", "depth"):
        if k in pr:
            base[k] = pr[k]
    if base["seat"] and not meta.get("seat"):
        warn.append(f"piece '{pid}' cannot be sat on (seat ignored)")
        base["seat"] = False
    name = str(pr.get("name") or "")
    rep = pr.get("repeat") if isinstance(pr.get("repeat"), dict) else None
    n = int(_num((rep or {}).get("n"), 1, 1, 40))
    dx = _num((rep or {}).get("dx"), 100.0)
    out = []
    for k in range(n):
        pc = dict(base, x=base["x"] + dx * k, prm=dict(prm))
        if name:
            pc["name"] = f"{name}{k}" if n > 1 else name
            pc["base"] = name
        out.append(pc)
    return out


# ------------------------------------------------------------------ palette (S15)
def mood_roles(mood=None):
    """Palette roles derived from a skill §10 mood palette (background, main, accent)."""
    m = mood or _CTX.get("mood") or {}
    B = _hex(m.get("background")) or MOODS["comedy"][0]
    M = _hex(m.get("main")) or MOODS["comedy"][1]
    A = _hex(m.get("accent")) or MOODS["comedy"][2]
    lum = _lum(B)
    return {"wall": B, "main": M, "accent": A, "sky": mix(M, "ffffff", .55) if lum > .35 else mix(M, B, .55),
            "floor": darker(B, .72) if lum > .25 else mix(B, M, .35), "trim": mix(B, "ffffff", .55) if lum > .35 else mix(B, M, .6),
            "wood": mix("8a5a2e", B, .15), "metal": mix("9aa3ad", M, .15), "foliage": mix("5f9a45", M, .1),
            "dark": mix(darker(M, .45), "1b1f2a", .4), "light": mix(B, "ffffff", .75) if lum > .35 else mix(M, "ffffff", .7)}


def _lum(h):
    c = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    return .2126 * c[0] + .7152 * c[1] + .0722 * c[2]


def palette(loc, overrides=None, mood=None):
    """Location palette roles: mood-derived defaults < location palette (optionally blended towards the mood by
    the preset's direction.location_mood) < shot `bg.colors`."""
    roles = mood_roles(mood)
    own = dict(loc.get("palette") or {})
    lc = loc.get("legacy_colors")
    if lc:
        # the genre preset's backgrounds.colors.<id> (e.g. horror's dark home) recolours matching roles; a map
        # renames the legacy keys to roles ({curtain: accent}), `true` matches same-named roles
        for kk, vv in ((_CTX.get("preset_colors") or {}).get(loc["id"]) or {}).items():
            role = lc.get(kk) if isinstance(lc, dict) else (kk if kk in own else None)
            if _hex(vv) and role:
                own[role] = _hex(vv)
    k = float(_CTX.get("mood_blend") or 0.0)
    for r, v in own.items():
        roles[r] = mix(v, roles[r], k) if (k > 0 and r in roles) else v
    for r, v in (overrides or {}).items():
        h = _hex(v)
        if h:
            roles[str(r)] = h
    for r in ROLES:
        roles.setdefault(r, "888888")
    return roles


def colour(spec, pal, default="trim"):
    if spec is None:
        spec = default
    s = str(spec).lower()
    if s in pal:
        return pal[s]
    h = _hex(spec)
    if h:
        return h
    return pal.get(default, pal["wall"])


def haze_colour(loc, pal):
    outdoor = "outdoor" in loc["tags"] or (loc["light"]["time"] in ("day", "dawn", "dusk", "night") and
                                            "indoor" not in loc["tags"])
    return pal["sky"] if outdoor else pal["wall"]


# ------------------------------------------------------------------ geometry for the camera
def stand(name):
    loc = get(name)
    return None if loc is None else loc["stand"]


def horizon(name):
    loc = get(name)
    return None if loc is None else loc["horizon"]


def extent(name):
    loc = get(name)
    if loc is None:
        return None
    x0, x1 = loc["extent"]
    return (min(EXT[0], x0), EXT[1], max(EXT[2], x1), EXT[3])


def is_dark(name):
    loc = get(name)
    if loc is None:
        return False
    if loc["light"]["time"] in ("night", "indoor-night"):
        return True
    pal = palette(loc)
    return _lum(pal["wall"]) < .2 if "indoor" in loc["tags"] else _lum(pal["sky"]) < .2


def rim_colour(name):
    """-> hex (location's rim colour), False (rim off) or None (preset decides)."""
    loc = get(name)
    if loc is None:
        return None
    r = loc["light"].get("rim")
    if r is False or str(r).lower() in ("false", "off", "none"):
        return False
    return _hex(r)


def light_dir(name):
    """The location's key-light direction when its YAML states one (shot/view light still wins), else None."""
    loc = get(name)
    return loc["light"]["dir"] if loc is not None and loc["light"].get("dir_given") else None


def floor_colour(name, pal=None):
    loc = get(name)
    if loc is None:
        return None
    pal = pal or palette(loc)
    for pc in (loc["layers"].get("mg") or {}).get("pieces", []) + (loc["layers"].get("bg") or {}).get("pieces", []):
        if pc["piece"] in ("floor", "ground"):
            return colour(pc["color"], pal, "floor")
    return pal["floor"]


def wall_colour(name):
    loc = get(name)
    return None if loc is None else palette(loc)["wall"]


def all_pieces(loc, layers=("bg", "mg")):
    return [pc for ln in layers for pc in (loc["layers"].get(ln) or {}).get("pieces", [])]


def details(name):
    """Named pieces as focus targets for inserts / ECUs: {name: design box (wall layer)}. A repeat's base name maps
    to the copy nearest the frame centre."""
    loc = get(name)
    if loc is None:
        return {}
    out, by_base = {}, {}
    for pc in all_pieces(loc):
        if not pc.get("name"):
            continue
        if pc.get("full"):
            if not (pc.get("detail") or pc["name"] in loc["must_show"]):
                continue
            # a full-width band named as a detail (the peaks, the track): its part in the rest frame
            b = (0.0, max(-100.0, pc["y"] - pc["h"]), float(W), min(float(H) + 100.0, pc["y"]))
            out[pc["name"]] = b
            continue
        b = P.piece_box(pc)
        out[pc["name"]] = b
        if pc.get("base"):
            by_base.setdefault(pc["base"], []).append(b)
    for k, bs in by_base.items():
        out.setdefault(k, min(bs, key=lambda b: abs((b[0] + b[2]) / 2 - 360)))
    return out


def set_pieces(name, params=None, d=1.0):
    """Set pieces the camera keeps clear of the cast (engine/framing.clear_set): ceiling fans avoid faces (cheat 150),
    pieces with `avoid:` in the YAML as given."""
    loc = get(name)
    if loc is None:
        return []
    p = params if isinstance(params, dict) else {}
    shifts = sorted({float(val(p.get("shift", 0), tt, d)) for tt in (0.0, d * .5, d)}) if d > 0 else [0.0]

    def over(b, share):
        xs = [v * share for v in shifts]
        return (b[0] + min(xs), b[1], b[2] + max(xs), b[3])
    out = []
    for pc in all_pieces(loc):
        if not pc.get("name"):
            continue
        av = pc.get("avoid")
        if pc["piece"] == "fan" and pc["prm"].get("kind", "ceiling") == "ceiling" and av is None:
            av = "face"
        if av not in ("face", "figure"):
            continue
        layer = "fan" if pc["piece"] == "fan" else "wall"
        out.append({"id": pc["name"], "kind": pc["piece"] if pc["piece"] != "pot" else pc["prm"].get("kind", "pot"),
                    "box": over(P.piece_box(pc), .4 if layer == "fan" else .6), "avoid": av,
                    "cheat": float(pc.get("cheat", 150.0 if av == "face" else 70.0)), "layer": layer})
    return out


def picture_pieces(name, bgp=None):
    """Stage 0d: pieces showing a picture this shot asks for (`bg: {tv: ...}`: the screen of each tv it applies to;
    `bg: {photo: ...}`: each photo frame it fills) -> [{id, kind, box}] (wall-layer design units at shift 0: the
    picture's own area). The camera pans the set so each is in the frame and clear of the cast
    (engine/framing.frame_pictures)."""
    loc = get(name)
    p = bgp if isinstance(bgp, dict) else {}
    if loc is None or (p.get("tv") is None and p.get("photo") is None):
        return []
    hide = set(p.get("hide") or [])
    out = []
    for pc in (loc["layers"].get("bg") or {}).get("pieces", []):
        if pc["piece"] not in ("tv", "frame") or pc.get("name") in hide or pc.get("base") in hide:
            continue
        if not screen_override(pc, p):
            continue
        x0, y0, x1, y1 = P.piece_box(pc)
        if pc["piece"] == "tv":                # the screen inside the bezel (pieces._tv), not the stand
            th = y1 - y0 - 10
            x0, y0, x1, y1 = x0 + 12, y0 + 12, x1 - 12, y0 + th - 22
        out.append({"id": pc.get("name") or pc["piece"], "kind": pc["piece"], "box": (x0, y0, x1, y1)})
    return out


def set_lines(name):
    """Strong full-width horizontal lines of the set (engine/framing.clear_lines): cornice under a ceiling, a dado
    line, the skirting."""
    loc = get(name)
    if loc is None:
        return []
    out = []
    for pc in (loc["layers"].get("bg") or {}).get("pieces", []):
        if pc["piece"] == "ceiling" and pc["prm"].get("cornice", True):
            out.append({"id": "cornice", "y0": pc["y"], "y1": pc["y"] + 8.0})
        if pc["piece"] == "wall":
            dado = float(pc["prm"].get("dado") or 0)
            if pc["y"] - pc["h"] < dado < pc["y"]:
                out.append({"id": "dado", "y0": dado, "y1": dado + 12.0})
            if pc["prm"].get("skirting"):
                out.append({"id": "skirting", "y0": pc["y"] - 10.0, "y1": pc["y"]})
    seen, res = set(), []
    for ln in out:
        if ln["id"] not in seen:
            seen.add(ln["id"]); res.append(ln)
    return res


# ------------------------------------------------------------------ draw context
class Ctx:
    def __init__(self, loc, t, pal, offs=None, layer="bg", lw=3.2, scroll=None, shake_dy=0.0):
        self.t = float(t)
        self.pal = pal
        self.lw = lw
        self.ext = (min(EXT[0], loc["extent"][0]), max(EXT[2], loc["extent"][1]))
        self.horizon = loc["horizon"]
        self.stand = loc["stand"]
        self.offs = offs or {}
        self.layer = layer
        self.seed = int(hashlib.md5(loc["id"].encode()).hexdigest()[:6], 16)
        self.scroll = scroll or {}
        self.shake_dy = shake_dy
        self.shift = 0.0


def _resolve(pc, pal, overrides=None):
    q = dict(pc)
    q["c1"] = colour(pc["color"], pal, P.PIECES.get(pc["piece"], {}).get("color") or "trim")
    q["c2"] = colour(pc["color2"], pal, P.PIECES.get(pc["piece"], {}).get("color2") or "trim")
    if overrides:
        q["prm"] = dict(pc["prm"], **overrides)
    if pc["full"]:
        # the topmost / bottommost full-width bands run on past the frame (camera room for pulls, tilts, rolls)
        pass
    return q


def _life_scroll(loc, t):
    out = {}
    for lf in loc["life"]:
        if lf["type"] == "window_scroll":
            sp = _num(lf.get("speed"), 1.0, .2, 3) * 300.0
            v = t * sp * (1 if str(lf.get("dir", "left")) == "left" else -1)
            out[str(lf.get("target") or "*")] = v
    return out


def _shake(loc, t):
    for lf in loc["life"]:
        if lf["type"] == "shake":
            a = _num(lf.get("amount"), .3, 0, 1)
            return a * (2.2 * math.sin(t * 31.0) + 1.3 * math.sin(t * 17.3 + 1.0))
    return 0.0


def _bands(loc):
    """Full-width pieces that bound the set vertically: the first (top) and the last (bottom) band are extended."""
    fulls = [pc for pc in all_pieces(loc, ("bg", "mg")) if pc["full"]]
    if not fulls:
        return None, None
    top = min(fulls, key=lambda q: q["y"] - q["h"])
    bot = max(fulls, key=lambda q: q["y"])
    return top, bot


PLACE_KEYS = {"item", "surface", "on", True, "at", "dx", "dy", "x", "y", "scale", "flip"}


def place_list(v, warn=None, where="place"):
    """`place:` (a location's, or a shot's `bg: {place: [...]}`) -> [{item, on, at, dx, dy, x, y, scale, flip,
    params}]: registry items (engine/library/items) set on a named surface piece (`surface: table`, `at`: -1..1
    along its top; `on:` is read the same here) or on the floor (x, y). Unknown items are read by nearest match or
    dropped with a warning."""
    from . import items as items_mod
    out = []
    warn = warn if warn is not None else []
    for j, r in enumerate(v if isinstance(v, list) else ([] if v is None else [v])):
        if isinstance(r, str):
            r = {"item": r}
        if not isinstance(r, dict) or not r.get("item"):
            warn.append(f"{where} #{j + 1}: needs an item")
            continue
        iid, how = items_mod.resolve(r["item"])
        if iid is None:
            warn.append(f"{where} #{j + 1}: unknown item '{r['item']}' (dropped)")
            continue
        if how == "nearest":
            warn.append(f"{where} #{j + 1}: item '{r['item']}' read as '{iid}'")
        sf = r.get("surface") or r.get("on") or r.get(True)      # YAML 1.1 reads a bare `on:` key as True
        out.append({"item": iid, "on": str(sf) if sf else None, "at": _num(r.get("at"), 0.0, -1, 1),
                    "dx": _num(r.get("dx"), 0.0, -400, 400), "dy": _num(r.get("dy"), 0.0, -400, 400),
                    "x": _num(r.get("x"), 360.0, -2000, 3000), "y": r.get("y"), "scale": _num(r.get("scale"), 1.0, .2, 6),
                    "flip": bool(r.get("flip")),
                    "params": items_mod.fix_state(iid, {k: x for k, x in r.items() if k not in PLACE_KEYS})})
        sp = items_mod.state_problem(iid, r)
        if sp:
            warn.append(f"{where} #{j + 1}: {sp}")
    return out


SURFACE_KINDS = ("counter", "desk", "table", "stall", "bench", "shelf")   # pieces an item can stand on
STAND_IN = ("counter", "desk", "table", "stall")   # a missing one of these is replaced by another (this order)
FRAME_X = (0.0, 720.0)        # the design frame's width: a surface piece outside it is seen only when the camera pans


def _surface_pieces(loc):
    return [pc for ln in LAYERS for pc in ((loc.get("layers") or {}).get(ln) or {}).get("pieces", [])]


def surface_piece(loc, on):
    """The ONE piece an item `on:` / `surface:` stands on in this location -> (piece, how) or (None, None).
    how: "name" (a piece name, or a repeat's base name: its copy nearest the frame centre), "piece" (a piece kind:
    on the frame first, the acting plane (mg) before the back and the foreground, then nearest the centre), "stand-in" (the location has no such surface: the nearest
    other surface kind, SURFACE_KINDS order). A name and a kind never both match (`desk` in the office is the
    piece named desk, not also the row of far desks)."""
    if not loc or not on:
        return None, None
    on = str(on)
    pcs = _surface_pieces(loc)
    off = lambda pc: not (FRAME_X[0] <= pc["x"] <= FRAME_X[1])  # noqa: E731
    rank = lambda pc: {"mg": 0, "bg": 1}.get(pc["layer"], 2)  # noqa: E731 - the acting plane first, fg last
    centre = lambda pc: (off(pc), rank(pc), abs(pc["x"] - 360.0), pc["idx"])  # noqa: E731
    named = [pc for pc in pcs if pc.get("name") == on] or [pc for pc in pcs if pc.get("base") == on]
    if named:
        return min(named, key=centre), "name"
    kind = canon(on)
    same = [pc for pc in pcs if pc["piece"] == kind]
    if same:
        return min(same, key=centre), "piece"
    if kind in STAND_IN:
        alt = [pc for pc in pcs if pc["piece"] in STAND_IN]
        if alt:
            return min(alt, key=lambda pc: (off(pc), rank(pc), STAND_IN.index(pc["piece"]),
                                            abs(pc["x"] - 360.0), pc["idx"])), "stand-in"
    return None, None


def surfaces_of(loc):
    """Names an item can be set on in this location: [(name or kind, piece kind, x)] (catalog, warnings)."""
    out = []
    for pc in _surface_pieces(loc):
        if pc["piece"] in SURFACE_KINDS:
            nm = pc.get("base") or pc.get("name") or pc["piece"]
            if nm not in [o[0] for o in out]:
                out.append((nm, pc["piece"], pc["x"]))
    return out


def surface_problem(loc_id, on, item=None):
    """A sentence when `surface: <on>` will not show the item as written in this location, else "". The item is
    still drawn on a stand-in surface (a counter's stand-in is a desk or a stall) when the location has one."""
    loc = get(loc_id) if loc_id else None
    if loc is None or not on:
        return ""
    pc, how = surface_piece(loc, on)
    what = f"'{item}' " if item else ""
    have = ", ".join(f"{n} ({k})" if n != k else n for n, k, _x in surfaces_of(loc)) or "none"
    if pc is None:
        return (f"location '{loc_id}' has no surface '{on}': the item {what}is not drawn (surfaces here: {have}; "
                f"or give x, y to stand it on the floor)")
    nm = pc.get("base") or pc.get("name") or pc["piece"]
    if how == "stand-in":
        return (f"location '{loc_id}' has no '{on}': the item {what}is set on the {nm} ({pc['piece']}) instead"
                + ("" if FRAME_X[0] <= pc["x"] <= FRAME_X[1] else ", off the frame (seen only when the camera pans)"))
    if not (FRAME_X[0] <= pc["x"] <= FRAME_X[1]):
        return (f"the {nm} in '{loc_id}' stands off the frame (x {pc['x']:.0f}; the frame is 0-720): the item {what}"
                f"shows only when the camera pans there (surfaces here: {have})")
    return ""


def placed_items(name, bgp=None):
    """The items a shot sets in this location (`bg: {place: [...]}`, and `props: [{name: <item>, surface: <piece>}]`,
    which engine/items.resolve_episode moves there) -> [{id, on (the surface piece's name, None on the floor),
    box (wall-layer design units at shift 0, as draw_set draws it), k (the share of the shot's `shift` the item
    moves with: its piece's parallax)}]. Items the location itself places are its dressing, not listed. An item
    whose surface is missing or hidden by the shot is not drawn and not listed (engine/schema warns). The camera
    keeps the listed items in the picture (engine/framing.frame_placed); telemetry reports them (objs kind
    'placed')."""
    from . import items as items_mod
    loc = get(name)
    p = bgp if isinstance(bgp, dict) else {}
    if loc is None or not p.get("place"):
        return []
    hide = set(p.get("hide") or [])
    out = []
    for r in place_list(p.get("place")):
        if r["on"] is not None:
            pc, _how = surface_piece(loc, r["on"])
            if pc is None or pc.get("name") in hide or pc.get("base") in hide or pc["piece"] in hide:
                continue
            x, y = pc["x"] + r["at"] * pc["w"] / 2 + r["dx"], P.surface_y(pc) + r["dy"]
            k = _piece_dx(dict(pc, name=None), None, 1.0)
            on = pc.get("base") or pc.get("name") or pc["piece"]
        else:
            x = r["x"] + r["dx"]
            y = (_num(r["y"], loc["stand"], -2000, 3000) if r["y"] is not None else loc["stand"]) + r["dy"]
            k, on = .6, None
        b = items_mod.placed_box(r["item"], x, y, r["scale"], r["params"], r["flip"])
        if b is not None:
            out.append({"id": r["item"], "on": on, "box": b, "k": k})
    return out


def _placed_on(c, pc, q, places, K):
    """Items placed on this surface piece, drawn in its own transform (parallax and camera cheats included)."""
    from . import items as items_mod
    for r in places:
        if r["on"] is None or r.get("_idx") != pc.get("idx"):
            continue
        x = q["x"] + r["at"] * q["w"] / 2 + r["dx"]
        y = P.surface_y(q) + r["dy"]
        items_mod.draw_placed(c, r["item"], x, y, r["scale"], K.lw, r["params"], K.t, K.pal, r["flip"])


def _draw_pieces(c, loc, pieces, K, pal, bgp, img_present):
    places = (loc.get("place") or []) + (place_list((bgp or {}).get("place")) if (bgp or {}).get("place") else [])
    # each item on ONE surface piece (surface_piece: a name, a kind, or a stand-in kind), never on every match
    places = [dict(r, _idx=(surface_piece(loc, r["on"])[0] or {}).get("idx")) if r["on"] is not None else r
              for r in places]
    _draw_pieces_(c, loc, pieces, K, pal, bgp, img_present, places)
    if K.layer == "mg" and places:
        from . import items as items_mod
        for r in places:
            if r["on"] is None:
                y = _num(r["y"], loc["stand"], -2000, 3000) if r["y"] is not None else loc["stand"]
                c.save(); c.translate(float(K.shift) * .6, 0)
                items_mod.draw_placed(c, r["item"], r["x"] + r["dx"], y + r["dy"], r["scale"], K.lw, r["params"],
                                      K.t, K.pal, r["flip"])
                c.restore()


def _draw_pieces_(c, loc, pieces, K, pal, bgp, img_present, places=()):
    hide = set((bgp or {}).get("hide") or [])
    texts = (bgp or {}).get("text") if isinstance((bgp or {}).get("text"), dict) else {}
    top, bot = _bands(loc)
    offs = K.offs or {}
    shift = float(K.shift)
    for pc in pieces:
        if _skipped(pc, bgp, offs, hide, img_present):
            continue
        ov = None
        tx = texts.get(pc.get("name")) or texts.get(pc.get("base")) if texts else None
        if tx is not None:
            ov = {"text": tx}
        if pc["piece"] == "board" and pc.get("name") == "board" and isinstance((bgp or {}).get("board"), list):
            ov = {"text": " | ".join(str(x) for x in bgp["board"])}
        if pc["piece"] in ("frame", "tv") and bgp:
            sv = screen_override(pc, bgp)        # Stage 0d: bg photo: [ids] / tv: {screen: ...} for this shot
            if sv:
                ov = dict(ov or {}, **sv)
        q = _resolve(pc, pal, ov)
        if q["full"]:
            y0, y1 = q["y"] - q["h"], q["y"]
            if top is pc and y0 > EXT[1]:
                q["h"] += y0 - EXT[1]
            if bot is pc and y1 < EXT[3]:
                q["h"] += EXT[3] - y1
                q["y"] = EXT[3]
        c.save()
        c.translate(_piece_dx(pc, offs, shift), 0)
        P.draw(c, q, K)
        if places:
            _placed_on(c, pc, q, places, K)
        c.restore()


def screen_override(pc, bgp):
    """A shot's `bg: {photo: ...}` / `bg: {tv: ...}` for one frame / tv piece -> param overrides or None.
    photo: [ids] | id (every photo frame) | {of: [ids], mood} | {<piece name>: [ids] | {of, mood}};
    tv: <screen spec> (every tv) | {<piece name>: <screen spec>}."""
    nm = pc.get("name") or pc.get("base")
    if pc["piece"] == "frame":
        v = bgp.get("photo")
        if v is None or (pc["prm"].get("kind") or "photo") != "photo":
            return None
        if isinstance(v, dict) and "of" not in v:
            v = v.get(nm) if nm in v else v.get(pc.get("base"))
            if v is None:
                return None
        if isinstance(v, dict):
            out = {"photo": v.get("of")}
            if v.get("mood"):
                out["mood"] = str(v["mood"])
            return out
        return {"photo": v}
    v = bgp.get("tv")
    if v is None:
        return None
    from . import screens
    if isinstance(v, dict) and screens.spec_id(v) is None:
        v = v.get(nm) if nm in v else v.get(pc.get("base"))
        if v is None:
            return None
    if isinstance(v, list) or (isinstance(v, str) and screens.resolve_id(v)[1] not in ("exact", "alias")):
        v = {"screen": "portrait", "of": v if isinstance(v, list) else [v]}     # tv: [ids] / tv: <cast id>
    return {"screen": v, "on": True}


def _skipped(pc, bgp, offs, hide, img_present):
    """True when a piece is not drawn: under an image layer, hidden by the shot, cleared by the camera."""
    if img_present and not pc.get("over_image"):
        return True
    if pc.get("name") in hide or pc.get("base") in hide or pc["piece"] in hide:
        return True
    if pc["piece"] == "crowd" and pc["prm"].get("kind") == "students" and (bgp or {}).get("students") is False:
        return True
    so = (offs or {}).get("set") or {}
    # the camera leaves this piece out of the shot (engine/framing.clear_set)
    return pc.get("name") in so and so[pc["name"]] is None


def _piece_dx(pc, offs, shift):
    """Horizontal design offset of a piece: its parallax depth (far / fan / mg on the floor), the set shift and the
    camera's cheat for it."""
    offs = offs or {}
    dep = pc.get("depth")
    if pc["piece"] in P.FAR_PIECES or dep == "far":
        dx = offs.get("far", 0.0) + shift * .3
    elif pc["piece"] == "fan" or dep == "fan":
        dx = offs.get("fan", 0.0) + shift * .4
    elif pc["layer"] == "mg":
        dx = shift * .6
        ml = offs.get("mg_lin")
        if ml and abs(ml[1] - ml[0]) > 1.0:
            u = max(0.0, min(1.25, (pc["y"] - ml[0]) / (ml[1] - ml[0])))
            dx += ml[2] * u
    else:
        dx = shift * .6
    return dx + ((offs.get("set") or {}).get(pc.get("name"), 0.0) or 0.0)


def grips(name, t, d=1.0, bgp=None, offs=None):
    """G9 hold-rail: where a hand can grip the location's fixtures at time t, in wall design coordinates (the same
    space draw_set draws in: parallax, set shift, camera cheats and the coach shake included), so a gripping hand
    lands exactly on the drawn strap ring, rail or pole. -> {"feats": [("strap", pivot x, pivot y, length, angle, id)
    | ("bar", x0, y0, x1, y1) | ("pole", x0, y0, x1, y1)], "strap_col": hex} (engine/pieces.grip_features) or None
    for an unknown location."""
    loc = get(name)
    if loc is None:
        return None
    bgp = bgp or {}
    pal = palette(loc, bgp.get("colors") if isinstance(bgp.get("colors"), dict) else None)
    hide = set(bgp.get("hide") or [])
    shift = val(bgp.get("shift", 0), t, d)
    feats = []
    for layer in ("bg", "mg"):
        L = loc["layers"].get(layer) or {}
        img = bool(L.get("image")) and image_surface(loc, layer, pal) is not None
        K = Ctx(loc, t, pal, offs, layer, scroll=_life_scroll(loc, t))
        K.shake_dy = _shake(loc, t) if layer == "mg" else 0.0
        for pc in L.get("pieces", []):
            if pc["piece"] not in ("handrail", "pole") or _skipped(pc, bgp, offs, hide, img):
                continue
            dx, dy = _piece_dx(pc, offs, shift), K.shake_dy
            for f in P.grip_features(_resolve(pc, pal), K):
                if f[0] == "strap":
                    feats.append(("strap", f[1] + dx, f[2] + dy) + tuple(f[3:]))
                else:
                    feats.append((f[0], f[1] + dx, f[2] + dy, f[3] + dx, f[4] + dy))
    return {"feats": feats, "strap_col": P.strap_colour(pal)}


PASS_SPEED = {"person": 70.0, "dog": 110.0, "cow": 40.0, "cycle": 170.0, "scooter": 280.0, "bike": 300.0,
              "auto": 240.0, "car": 340.0}


def _draw_life_overlays(c, loc, K, pal, layer):
    t = K.t
    for j, lf in enumerate(loc["life"]):
        typ = lf["type"]
        if typ == "passerby" and str(lf.get("layer", "bg")) == layer:
            every = max(1.0, float(lf.get("every", 3.5)))
            kind = str(lf.get("kind", "person"))
            sgn = -1 if str(lf.get("dir", "left")) == "left" else 1
            span = (K.ext[1] - K.ext[0])
            speed = PASS_SPEED.get(kind, 80.0)             # design units per second (a person walks, a car drives)
            gap = max(every * speed, 560.0)
            for k in range(min(8, int(math.ceil(span / gap)))):
                ph = ((t * speed + k * gap + j * 311.0) % span) / span
                x = K.ext[0] + ph * span if sgn > 0 else K.ext[1] - ph * span
                y = _num(lf.get("y"), loc["stand"] - (40 if layer == "bg" else -20), 200, 1400)
                hh = 200 if layer == "bg" else 330
                tone = pal["dark"] if layer == "bg" else pal["main"]
                if kind == "person":
                    P._person(c, x, y, hh, mix(tone, pal["wall"], .35), mix("b98058", pal["wall"], .35),
                              mix("2a1d19", pal["wall"], .3), 0.0, math.sin(t * 6 + k) * .25, "walking", K.lw * .8)
                elif kind in ("cow", "dog"):
                    s = hh * (.45 if kind == "cow" else .25)
                    rrect_path(c, x - s, y - s * .9, 2 * s, s * .6, s * .25); src(c, "e9e4d8" if kind == "cow" else "b07a45"); c.fill()
                    for lx in (x - s * .8, x - s * .3, x + s * .3, x + s * .8):
                        c.rectangle(lx - 3, y - s * .35, 6, s * .35); c.fill()
                    ell_path(c, x + sgn * s * 1.1, y - s * .8, s * .3, s * .25); c.fill()
                else:
                    P.draw_vehicle(c, kind, x, y + 4, hh * (1.3 if kind in ("car", "auto") else .9),
                                   hh * (.55 if kind in ("car", "auto") else .55), mix(pal["accent"], pal["wall"], .2), K.lw, t)
        elif typ in ("birds", "leaves", "fireflies", "dust", "rain"):
            if (typ == "birds" and layer != "bg") or (typ in ("leaves", "fireflies", "dust") and layer != "mg") or \
                    (typ == "rain" and layer != "fg"):
                continue
            n = int(_num(lf.get("count"), 8, 1, 30))
            r = random.Random(j * 977 + 13)
            for k in range(n):
                ox, oy, spd = r.uniform(0, 1), r.uniform(0, 1), r.uniform(.6, 1.4)
                if typ == "birds":
                    x = -200 + ((ox * 1200 + t * 70 * spd) % 1200)
                    y = 120 + oy * 300 + math.sin(t * 2 + k) * 8
                    fl = math.sin(t * 12 + k) * 6
                    c.move_to(x - 12, y - fl); c.curve_to(x - 6, y - 6, x - 2, y - 4, x, y)
                    c.curve_to(x + 2, y - 4, x + 6, y - 6, x + 12, y - fl)
                    src(c, mix(INK, pal["sky"], .3)); c.set_line_width(2.4); c.stroke()
                elif typ == "rain":
                    x = ox * 760 - 20 + (t * 90) % 40
                    y = ((oy * 1400 + t * 1400 * spd) % 1400) - 60
                    c.move_to(x, y); c.line_to(x - 6, y + 34); src(c, mix("cfe3ee", pal["wall"], .2), .7)
                    c.set_line_width(2); c.stroke()
                else:
                    x = ox * 720 + math.sin(t * .7 * spd + k) * 40
                    y = 300 + ((oy * 700 + (t * 40 * spd if typ == "leaves" else -t * 12 * spd)) % 700)
                    if typ == "leaves":
                        ell_path(c, x, y, 7, 3.5, t * 3 + k); src(c, mix(pal["foliage"], "e0a030", .4)); c.fill()
                    elif typ == "fireflies":
                        a = .5 + .5 * math.sin(t * 5 + k * 2)
                        ell_path(c, x, y, 3, 3); src(c, "fff3a0", .3 + .7 * a); c.fill()
                    else:
                        ell_path(c, x, y, 1.6, 1.6); src(c, mix(pal["light"], pal["wall"], .3), .55); c.fill()


PROBE = None               # a list while engine/location_gate probes image plates (their device boxes), else None
PROBE_KEY = "ff00ff"       # probe mode: the set's base colour (what a plate leaves uncovered stays this colour)
IMG_FIT_MARGIN = 1.02      # an image plate covers the camera's view with this much to spare
IMG_FIT_MAX = 3.0          # never blow a plate up more than this (past it the mirrored extension shows)


def image_layers(name):
    """The location's layers that are drawn from an image (bg / mg / fg), [] for none or an unknown id."""
    loc = get(name)
    if loc is None:
        return []
    return [ln for ln in LAYERS if (loc["layers"].get(ln) or {}).get("image") and image_path(loc, ln) is not None]


def image_fit(loc, pal, view=None):
    """-> (f, (ax, ay), {layer: (s0, ox, oy, sw, sh)}): how the bg / mg image plates sit in design space.

    Each plate is first cover-fitted to the 720x1280 design frame (scale s0, centred: offset ox, oy). When the
    camera sees more than that frame (view = its visible design rect for the whole shot: a wide two-shot, a pan;
    engine/framing passes it as offs["view"]), both plates are scaled by the same f about the anchor (frame centre
    x, the stand line: the ground stays under the feet, bg and mg stay registered) until they cover the view, so
    the camera never sees past a plate's edge (no stretched edge pixels, no cut-off tree). f is constant over a shot
    (no breathing during a move)."""
    geo = {}
    for ln in ("bg", "mg"):
        if not (loc["layers"].get(ln) or {}).get("image"):
            continue
        surf = image_surface(loc, ln, pal)
        if surf is None:
            continue
        sw, sh = surf.get_width(), surf.get_height()
        s0 = max(W / sw, H / sh)
        geo[ln] = (s0, (W - sw * s0) / 2, (H - sh * s0) / 2, sw, sh)
    ax, ay = W / 2.0, min(max(float(loc["stand"]), 1.0), H - 1.0)
    f = 1.0
    if view and geo:
        vx0, vy0, vx1, vy1 = view
        mg_ = IMG_FIT_MARGIN
        for s0, ox, oy, sw, sh in geo.values():
            ix0, iy0, ix1, iy1 = ox, oy, ox + sw * s0, oy + sh * s0
            for need, have in ((ax - vx0, ax - ix0), (vx1 - ax, ix1 - ax), (ay - vy0, ay - iy0), (vy1 - ay, iy1 - ay)):
                if have > 1e-6:
                    f = max(f, need * mg_ / have)
        f = min(f, IMG_FIT_MAX)
    return f, (ax, ay), geo


def image_matrix(fit, layer):
    """Image pixels -> design space matrix of a fitted plate (image_fit), or None."""
    f, (ax, ay), geo = fit
    g = geo.get(layer)
    if g is None:
        return None
    s0, ox, oy, _, _ = g
    return cairo.Matrix(f * s0, 0, 0, f * s0, ax + f * (ox - ax), ay + f * (oy - ay))


def _image_layer(c, loc, layer, pal, K, alpha_layer):
    L = loc["layers"].get(layer) or {}
    if not L.get("image"):
        return False
    surf = image_surface(loc, layer, pal)
    if surf is None:
        return False
    sw, sh = surf.get_width(), surf.get_height()
    # parallax per image layer: an outdoor bg plate sits at the far depth, an indoor one on the wall; the mg plate
    # moves with the stand line's depth (the track camera's mg_lin), the fg plate is screen anchored (draw_fg)
    offs = K.offs or {}
    if layer == "bg":
        far = "outdoor" in loc["tags"] or loc["light"]["time"] in ("day", "dawn", "dusk", "night")
        dx = (offs.get("far", 0.0) + K.shift * .3) if far else K.shift * .6
    elif layer == "mg":
        ml = offs.get("mg_lin")
        dx = K.shift * .6 + (ml[2] if ml else 0.0)
    else:
        dx = 0.0
    c.save()
    c.translate(dx, 0)
    pat = cairo.SurfacePattern(surf)
    pat.set_filter(cairo.FILTER_GOOD)
    if layer in ("bg", "mg"):
        # cover-fitted to what the camera sees (image_fit); past that (a long pan, a track) the plate continues
        # mirrored at its edges (EXTEND_REFLECT): never stretched edge pixels or a hard cut
        M = image_matrix(image_fit(loc, pal, offs.get("view")), layer)
        inv = cairo.Matrix(*M)
        inv.invert()
        pat.set_matrix(inv)
        pat.set_extend(cairo.EXTEND_REFLECT)
        x0, y0, x1, y1 = extent(loc["id"]) or EXT
        area = (x0, y0, x1 - x0, y1 - y0)
    else:
        s = max(W / sw, H / sh)
        M = cairo.Matrix(s, 0, 0, s, (W - sw * s) / 2, (H - sh * s) / 2)
        inv = cairo.Matrix(*M)
        inv.invert()
        pat.set_matrix(inv)
        pat.set_extend(cairo.EXTEND_NONE)
        area = (M.x0, M.y0, sw * s, sh * s)
    if PROBE is not None and layer in ("bg", "mg"):
        # gate probe (engine/location_gate.camera_check): the plate's own pixels only, and where they land on the
        # device, so the gate sees exactly what part of the frame the plate itself covers
        pat.set_extend(cairo.EXTEND_NONE)
        c.save(); c.transform(M)
        pts = [c.user_to_device(x_, y_) for x_, y_ in ((0, 0), (sw, 0), (0, sh), (sw, sh))]
        c.restore()
        PROBE.append({"layer": layer, "box": (min(p_[0] for p_ in pts), min(p_[1] for p_ in pts),
                                              max(p_[0] for p_ in pts), max(p_[1] for p_ in pts))})
    c.set_source(pat)
    c.rectangle(*area); c.fill()
    # a flicker / blink life actor whose target is hidden by the image acts on the whole layer
    for lf in loc["life"]:
        if lf["type"] in ("flicker",) and layer == "bg":
            tgt = lf.get("target")
            hit = [pc for pc in L["pieces"] if tgt in (pc.get("name"), pc.get("base"), pc["piece"])]
            if not hit or not any(pc.get("over_image") for pc in hit):
                lv = P.flicker_level(K.t, 7)
                if lv < .5:
                    c.set_source_rgba(0, 0, 0, .35); c.rectangle(*area); c.fill()
    c.restore()
    return True


def draw_set(c, name, t, d=1.0, bgp=None, pal=None, offs=None, layers=("bg", "mg"), mood=None):
    """Draw the location's bg (+ haze) and mg layers in design space (the camera's wall matrix is set on c).
    -> True when drawn, False when the location is missing (the caller draws a fallback)."""
    loc = get(name)
    if loc is None:
        return False
    bgp = bgp or {}
    pal = palette(loc, bgp.get("colors") if isinstance(bgp.get("colors"), dict) else None, mood)
    K = Ctx(loc, t, pal, offs, "bg", scroll=_life_scroll(loc, t))
    K.shift = val(bgp.get("shift", 0), t, d) if isinstance(bgp, dict) else 0.0
    bgL = loc["layers"].get("bg") or {}
    if "bg" in layers:
        src(c, pal["wall"] if PROBE is None else PROBE_KEY); c.paint()
        img = _image_layer(c, loc, "bg", pal, K, False)
        if not img and not bgL.get("pieces"):
            _draw_fallback(c, loc, t, d, bgp)
        _draw_pieces(c, loc, bgL.get("pieces", []), K, pal, bgp, img)
        _draw_people(c, loc, K, pal, bgp)
        _draw_life_overlays(c, loc, K, pal, "bg")
        hz = float(bgL.get("haze", .25)) if PROBE is None else 0.0
        if hz > 0:
            src(c, haze_colour(loc, pal), hz); c.paint()
    if "mg" in layers:
        mgL = loc["layers"].get("mg") or {}
        K.layer = "mg"
        K.shake_dy = _shake(loc, t)
        c.save(); c.translate(0, K.shake_dy)
        img = _image_layer(c, loc, "mg", pal, K, True)
        _draw_pieces(c, loc, mgL.get("pieces", []), K, pal, bgp, img)
        _draw_life_overlays(c, loc, K, pal, "mg")
        c.restore()
    dark = val(bgp.get("dark", 0), t, d) if isinstance(bgp, dict) else 0
    if dark:
        c.set_source_rgba(.05, 0, .1, dark); c.paint()
    return True


POSE_H = {"standing": 230.0, "walking": 230.0, "seated": 150.0}


def people_spec(v):
    """shot / episode `background_people`: a kind name, true, or {kind, pose, count} -> dict or None."""
    if v in (None, False, "none", ""):
        return None
    if v is True:
        v = {}
    if isinstance(v, str):
        v = {"kind": v}
    if not isinstance(v, dict):
        return None
    kind = str(v.get("kind", "generic"))
    pose = str(v.get("pose", "standing"))
    return {"kind": kind if kind in P.PIECES["crowd"]["params"]["kind"] else "generic",
            "pose": pose if pose in POSE_H else "standing", "count": int(_num(v.get("count"), 8, 1, 20))}


def _draw_people(c, loc, K, pal, bgp):
    """G9 background_people: faceless crowd silhouettes behind the cast (bg layer, hazed with it), standing on the
    set's back floor line, spread over the drawn extent."""
    sp = people_spec((bgp or {}).get("people"))
    if sp is None:
        return
    x0, x1 = loc["extent"]
    y = _num(bgp.get("people_y") if isinstance(bgp, dict) else None, loc["stand"] - 50, 200, 1400)
    pc = {"piece": "crowd", "x": (x0 + x1) / 2, "y": y, "w": x1 - x0, "h": POSE_H[sp["pose"]],
          "prm": dict(P.PIECES["crowd"]["defaults"], kind=sp["kind"], pose=sp["pose"],
                      count=int(sp["count"] * (x1 - x0) / 1440) or 1, desks=False),
          "c1": pal["dark"], "c2": pal["wall"], "life": {"crowd_bob": {}}, "name": "background_people", "idx": 999}
    P.draw(c, pc, K)


def _draw_fallback(c, loc, t, d, bgp):
    from . import backgrounds
    fb = loc.get("fallback") or "plain"
    if fb in backgrounds.NAMES:
        pal = backgrounds.palette_for(fb, None, None)
        backgrounds.draw_background(c, fb, t, d, {}, pal, flat=True)
    elif canon(fb) != loc["id"] and has(fb):
        draw_set(c, fb, t, d, {}, None, None)


def has_fg(name, size=None, bgp=None):
    loc = get(name)
    if loc is None or (bgp or {}).get("fg") is False or size in FG_SKIP_SIZES:
        return False
    L = loc["layers"].get("fg")
    return bool(L and (L.get("pieces") or L.get("image"))) or any(lf["type"] == "rain" for lf in loc["life"])


def fg_animated(loc):
    L = loc["layers"].get("fg") or {}
    return any(pc.get("life") for pc in L.get("pieces", [])) or any(lf["type"] == "rain" for lf in loc["life"])


def draw_fg_design(c, loc, t, pal, bgp=None):
    """The fg layer in design frame coordinates (no blur)."""
    L = loc["layers"].get("fg") or {}
    K = Ctx(loc, t, pal, {}, "fg")
    K.shift = 0.0
    img = _image_layer(c, loc, "fg", pal, K, True)
    _draw_pieces(c, loc, L.get("pieces", []), K, pal, bgp or {}, img)
    _draw_life_overlays(c, loc, K, pal, "fg")


def draw_fg(cc, name, t, d, bgp, mat, blur_scale=1.0):
    """Draw the blurred fg layer on cc (any target) through `mat` (design frame -> device). Offscreen + numpy blur;
    static fg layers are cached per matrix."""
    loc = get(name)
    if loc is None:
        return
    bgp = bgp or {}
    pal = palette(loc, bgp.get("colors") if isinstance(bgp.get("colors"), dict) else None)
    tgt = cc.get_target()
    if not isinstance(tgt, cairo.ImageSurface):
        cc.save(); cc.set_matrix(mat); draw_fg_design(cc, loc, t, pal, bgp); cc.restore()
        return
    w, h = tgt.get_width(), tgt.get_height()
    L = loc["layers"].get("fg") or {}
    blur = float(L.get("blur", 6.0))
    k = math.sqrt(abs(mat.xx * mat.yy - mat.xy * mat.yx))
    key = (loc["id"], w, h, tuple(round(v, 3) for v in mat), round(t, 3) if fg_animated(loc) else None,
           repr(sorted(pal.items())), blur)
    surf = _FG.get(key)
    if surf is None:
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        c2 = cairo.Context(surf)
        c2.set_matrix(mat)
        draw_fg_design(c2, loc, t, pal, bgp)
        surf.flush()
        shade = float(L.get("shade", FG_SHADE))
        r = blur * k * blur_scale
        if r >= .8 or shade > 0:
            _blur_surface(surf, max(r, 0.0), shade, pal.get("dark", "1b1f2a"))
        if len(_FG) > 48:
            _FG.clear()
        _FG[key] = surf
    cc.save()
    cc.identity_matrix()
    cc.set_source_surface(surf, 0, 0)
    cc.paint()
    cc.restore()


FG_SHADE = .3               # the fg layer is pulled this much towards the palette's dark role (nearer = darker)


def _blur_surface(surf, r, shade=0.0, dark="1b1f2a"):
    """In-place blur of an ARGB32 (premultiplied) surface: 3 box passes ~ gaussian, on the bbox of each
    ink cluster only;
    shade: pull towards `dark` first (foreground framing reads darker than the lit set)."""
    w, h = surf.get_width(), surf.get_height()
    stride = surf.get_stride()
    a = np.ndarray((h, stride // 4, 4), np.uint8, surf.get_data())[:, :w]
    alpha = a[..., 3]
    if not alpha.any():
        return
    pad = int(math.ceil(r * 3)) + 2
    cols = np.flatnonzero(alpha.any(axis=0))
    cuts = np.flatnonzero(np.diff(cols) > 2 * pad + 1)      # separate ink clusters (fg pieces left and right)
    for c0, c1 in zip(np.r_[0, cuts + 1], np.r_[cuts, len(cols) - 1]):
        x0, x1 = max(0, cols[c0] - pad), min(w, cols[c1] + pad + 1)
        rows = np.flatnonzero(alpha[:, cols[c0]:cols[c1] + 1].any(axis=1))
        y0, y1 = max(0, rows[0] - pad), min(h, rows[-1] + pad + 1)
        _blur_region(a, y0, y1, x0, x1, r, shade, dark)
    surf.mark_dirty()


def _blur_region(a, y0, y1, x0, x1, r, shade, dark):
    reg = a[y0:y1, x0:x1].astype(np.float32)
    if shade > 0:
        dk = np.array([int(dark[4:6], 16), int(dark[2:4], 16), int(dark[0:2], 16)], np.float32)   # BGRA order
        reg[..., :3] = reg[..., :3] * (1 - shade) + dk * (reg[..., 3:4] / 255.0) * shade
    if r >= .8:
        rad = max(1, int(round(r / 1.7)))
        for _ in range(3):
            reg = _box1d(_box1d(reg, rad, 0), rad, 1)
    a[y0:y1, x0:x1] = _posterize(reg)


FG_ALPHA_STEPS = 5          # the blurred fg's soft edge in a few flat bands (no gradient ramps: flat 2D look)
FG_COLOUR_STEP = 10.0       # its colours snapped to this grid (levels), so blurred ink lines melt into flat tones


def _posterize(reg):
    """Premultiplied float BGRA -> uint8: alpha in FG_ALPHA_STEPS flat bands, colour on a coarse grid."""
    al = reg[..., 3]
    aq = np.round(al / 255.0 * FG_ALPHA_STEPS) / FG_ALPHA_STEPS
    un = reg[..., :3] / np.maximum(al, 1.0)[..., None] * 255.0
    un = np.clip(np.round(un / FG_COLOUR_STEP) * FG_COLOUR_STEP, 0, 255)
    out = np.empty(reg.shape, np.uint8)
    out[..., 3] = np.clip(aq * 255.0 + .5, 0, 255).astype(np.uint8)
    out[..., :3] = np.clip(un * aq[..., None] + .5, 0, 255).astype(np.uint8)
    return out


def _box1d(x, r, axis):
    n = x.shape[axis]
    if n < 2:
        return x
    pad = [(0, 0)] * x.ndim
    pad[axis] = (r + 1, r)
    xp = np.pad(x, pad, mode="edge")      # the frame edge continues (fg pieces run off the frame)
    cs = np.cumsum(xp, axis=axis, dtype=np.float32)
    hi = np.take(cs, np.arange(2 * r + 1, 2 * r + 1 + n), axis=axis)
    lo = np.take(cs, np.arange(0, n), axis=axis)
    return (hi - lo) / (2 * r + 1)


def fg_matrix(base, dyn_scale_z, pan_dx, pan_dy, roll, rc, depth, track_px=0.0):
    """Device matrix of the fg layer: the design frame scaled to the device (`base`), then the camera move with
    `depth` x its zoom and pan (nearer layers move faster), the roll, and the track camera's sideways scroll."""
    z = 1 + (dyn_scale_z - 1) * depth
    qx, qy = W / 2, H * .55
    m = cairo.Matrix(z, 0, 0, z, qx * (1 - z) + pan_dx * depth + track_px, qy * (1 - z) + pan_dy * depth)
    if roll:
        cs, sn = math.cos(roll), math.sin(roll)
        rx, ry = rc
        m = m.multiply(cairo.Matrix(cs, sn, -sn, cs, rx - cs * rx + sn * ry, ry - sn * rx - cs * ry))
    return m.multiply(base)


# ------------------------------------------------------------------ images (pack image layers)
def image_path(loc, layer):
    L = loc["layers"].get(layer) or {}
    img = L.get("image") or {}
    names = [f"{layer}.png", f"{layer}.jpg", f"{layer}.webp"]
    f = img.get("file") if isinstance(img, dict) else None
    for d in _asset_dirs(loc["id"]):
        for n in ([f] if f else []) + names:
            if n and "/" not in str(n) and ".." not in str(n):
                p = d / str(n)
                if p.is_file():
                    return p
    if loc.get("path") and f and "/" not in str(f) and ".." not in str(f):
        p = Path(loc["path"]).parent / loc["id"] / str(f)
        if p.is_file():
            return p
    return None


def load_image_safe(path):
    """Pillow decode with the spec's caps -> RGBA uint8 array, or raises ValueError. Single frame, EXIF orientation
    applied, every bit of metadata dropped (only pixels leave this function)."""
    from PIL import Image, ImageOps
    p = Path(path)
    if p.stat().st_size > IMG_MAX_BYTES:
        raise ValueError("image file over 20 MB")
    Image.MAX_IMAGE_PIXELS = IMG_MAX_PIXELS
    with Image.open(p) as im:
        if im.format not in ("PNG", "JPEG", "WEBP"):
            raise ValueError(f"image format {im.format} not allowed (PNG, JPEG, WebP)")
        w, h = im.size
        if w * h > IMG_MAX_PIXELS or max(w, h) > IMG_MAX_SIDE:
            raise ValueError(f"image {w}x{h} is over the size limits")
        if getattr(im, "n_frames", 1) != 1:
            raise ValueError("animated images are not allowed")
        im.verify()
    with Image.open(p) as im:
        im.load()
        im = ImageOps.exif_transpose(im)
        rgba = im.convert("RGBA")
        arr = np.array(rgba, dtype=np.uint8)
    return arr


def snap_image(arr, pal_hexes, layer, chroma=None, k=8, pull=.35, max_h=1920):
    """Flat-style palette snap: (key out the chroma background) -> median filter -> k-means to <= k colours, each
    pulled `pull` of the way towards the nearest palette colour -> every pixel set to its cluster colour."""
    from PIL import Image, ImageFilter
    h, w = arr.shape[:2]
    if h > max_h:
        s = max_h / h
        arr = np.array(Image.fromarray(arr).resize((max(1, int(round(w * s))), max_h), Image.LANCZOS))
        h, w = arr.shape[:2]
    rgb = arr[..., :3].astype(np.int32)
    alpha = arr[..., 3].copy()
    if layer != "bg":
        has_alpha = (alpha < 250).mean() > .01
        if not has_alpha:
            ck = np.array([int((chroma or "00ff00")[i:i + 2], 16) for i in (0, 2, 4)])
            border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
            if chroma is None and np.abs(border - np.array([255, 0, 255])).max(-1).mean() < np.abs(border - ck).max(-1).mean():
                ck = np.array([255, 0, 255])
            dist = np.sqrt(((rgb - ck) ** 2).sum(-1))
            alpha = np.where(dist <= 60, 0, 255).astype(np.uint8)
            # the 1 px anti-aliased rim (half key colour) goes too: no green fringe after the fg blur
            alpha = np.array(Image.fromarray(alpha).filter(ImageFilter.MinFilter(3)), np.uint8)
            near = (dist < 140) & (alpha > 0)
            if ck[1] == 255 and ck[0] == 0:
                g = np.minimum(rgb[..., 1], (rgb[..., 0] + rgb[..., 2]) // 2 + 10)
                rgb[..., 1] = np.where(near, g, rgb[..., 1])
            else:
                rb = np.minimum(rgb[..., [0, 2]], rgb[..., 1:2] + 10)
                rgb[..., 0] = np.where(near, rb[..., 0], rgb[..., 0])
                rgb[..., 2] = np.where(near, rb[..., 1], rgb[..., 2])
    else:
        alpha[:] = 255
    med = np.array(Image.fromarray(rgb.astype(np.uint8)).filter(ImageFilter.MedianFilter(5)), dtype=np.float32)
    opaque = alpha > 127
    pts = med[opaque]
    if len(pts) == 0:
        return np.dstack([med.astype(np.uint8), alpha])
    rng = np.random.default_rng(7)
    sample = pts[rng.choice(len(pts), min(len(pts), 24000), replace=False)]
    lum = sample @ np.array([.299, .587, .114], np.float32)
    order = np.argsort(lum)
    cent = np.array([sample[order[int((i + .5) / k * (len(order) - 1))]] for i in range(k)], np.float32)
    for _ in range(10):
        d2 = ((sample[:, None, :] - cent[None]) ** 2).sum(-1)
        lab = d2.argmin(1)
        for j in range(k):
            m = lab == j
            if m.any():
                cent[j] = sample[m].mean(0)
    palc = np.array([[int(hx[i:i + 2], 16) for i in (0, 2, 4)] for hx in pal_hexes], np.float32) if pal_hexes else None
    if palc is not None and len(palc):
        dn = ((cent[:, None, :] - palc[None]) ** 2).sum(-1).argmin(1)
        cent = cent + (palc[dn] - cent) * pull
    out = np.empty((h, w, 3), np.uint8)
    flatm = med.reshape(-1, 3)
    lab_all = np.empty(len(flatm), np.int32)
    step = 400000
    for i in range(0, len(flatm), step):
        ch = flatm[i:i + step]
        lab_all[i:i + step] = ((ch[:, None, :] - cent[None]) ** 2).sum(-1).argmin(1)
    # majority filter on the cluster labels: no speckled dither where a gradient crossed a cluster border
    lab_img = Image.fromarray(lab_all.reshape(h, w).astype(np.uint8), "L").filter(ImageFilter.ModeFilter(7))
    lab_all = np.array(lab_img, np.int32).reshape(-1)
    out.reshape(-1, 3)[:] = np.clip(cent[lab_all], 0, 255).astype(np.uint8)
    return np.dstack([out, alpha])


def _cache_dir():
    d = _CTX["root"] / ".cache" / "locations"
    try:
        d.mkdir(parents=True, exist_ok=True)
        return d
    except OSError:
        import tempfile
        d = Path(tempfile.gettempdir()) / "reel_studio_locations"
        d.mkdir(parents=True, exist_ok=True)
        return d


def image_surface(loc, layer, pal):
    """Processed (keyed, snapped) layer image as a cairo ARGB32 surface, cached in memory and on disk."""
    p = image_path(loc, layer)
    if p is None:
        return None
    L = loc["layers"].get(layer) or {}
    img = L.get("image") or {}
    snap = img.get("snap", True) if isinstance(img, dict) else True
    chroma = _hex(img.get("chroma")) if isinstance(img, dict) else None
    hexes = sorted(set(pal[r] for r in ROLES if r in pal) | set((loc.get("palette") or {}).values()))
    try:
        data = p.read_bytes()
    except OSError:
        return None
    key = hashlib.sha256(data + repr((layer, bool(snap), chroma, hexes, 4)).encode()).hexdigest()[:24]
    if key in _IMG:
        return _IMG[key]
    cpath = _cache_dir() / f"{key}.png"
    arr = None
    if cpath.is_file():
        try:
            from PIL import Image
            with Image.open(cpath) as im:
                arr = np.array(im.convert("RGBA"), np.uint8)
        except Exception:      # noqa: BLE001
            arr = None
    if arr is None:
        try:
            raw = load_image_safe(p)
        except Exception as e:  # noqa: BLE001 - bad image: the stand-in pieces are drawn
            loc["warnings"].append(f"image {loc['id']}/{layer}: {e} (stand-in drawn)")
            _IMG[key] = None
            return None
        arr = snap_image(raw, hexes, layer, chroma) if snap else raw
        try:
            from PIL import Image
            Image.fromarray(arr, "RGBA").save(cpath, format="PNG")
        except Exception:      # noqa: BLE001
            pass
    surf = _rgba_surface(arr)
    _IMG[key] = surf
    return surf


def _rgba_surface(arr):
    h, w = arr.shape[:2]
    a = arr[..., 3:4].astype(np.uint16)
    pre = (arr[..., :3].astype(np.uint16) * a // 255).astype(np.uint8)
    bgra = np.dstack([pre[..., 2], pre[..., 1], pre[..., 0], arr[..., 3]])
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    stride = surf.get_stride()
    buf = np.ndarray((h, stride // 4, 4), np.uint8, surf.get_data())
    buf[:, :w] = bgra
    surf.mark_dirty()
    return surf


# ------------------------------------------------------------------ life telemetry and checks
def life_state(name, t):
    """-> [{type, target, v}]: a number per life actor that changes whenever the actor visibly moves."""
    loc = get(name)
    if loc is None:
        return []
    out = []
    for lf in loc["life"]:
        typ = lf["type"]
        if typ == "fan_spin":
            v = (t * 7.5) % (2 * math.pi / 3)
        elif typ == "clock_tick":
            v = math.floor(t) % 60
        elif typ == "flicker":
            v = P.flicker_level(t, 0) + (int(t * 12) % 7) * 1e-3
        elif typ == "blink":
            v = int(t * 2) % 2 + (int(t * 1.5) % 4) * .1
        elif typ in ("sway", "crowd_bob"):
            v = math.sin(t * 2.2)
        elif typ in ("steam", "smoke", "flame", "water_flow"):
            v = (t * .6) % 1.0
        elif typ == "window_scroll":
            v = t * _num(lf.get("speed"), 1.0) * 300.0
        elif typ == "shake":
            v = _shake(loc, t)
        elif typ == "passerby":
            v = t * PASS_SPEED.get(str(lf.get("kind", "person")), 80.0)
        elif typ == "students":
            v = (t % 2.6) / 2.6
        else:
            v = t
        out.append({"type": typ, "target": lf.get("target"), "v": round(float(v), 4)})
    return out


def describe(name):
    """Summary for telemetry headers and reports."""
    loc = get(name)
    if loc is None:
        return None
    return {"id": loc["id"], "name": loc["name"], "kind": loc["kind"], "fallback": loc["fallback"],
            "layers": {ln: {"pieces": len(L["pieces"]), "image": bool(L.get("image")) and image_path(loc, ln) is not None,
                            "haze": L["haze"], "blur": L["blur"], "depth": L["depth"]}
                       for ln, L in loc["layers"].items()},
            "details": loc["details"], "must_show": loc["must_show"], "life": [lf["type"] for lf in loc["life"]],
            "warnings": list(loc["warnings"]), "stand_y": loc["stand"], "horizon_y": loc["horizon"]}


def fg_boxes(name):
    """Design boxes of the fg pieces (screen frame coordinates at rest)."""
    loc = get(name)
    if loc is None:
        return []
    return [P.piece_box(pc) for pc in (loc["layers"].get("fg") or {}).get("pieces", [])]


def validate_fg(loc):
    """fg pieces must stay out of the face safe box (they are in front of the cast)."""
    out = []
    sx0, sy0, sx1, sy1 = SAFE_DU
    for pc in (loc["layers"].get("fg") or {}).get("pieces", []):
        b = P.piece_box(pc)
        ix = max(0.0, min(b[2], sx1) - max(b[0], sx0))
        iy = max(0.0, min(b[3], sy1) - max(b[1], sy0))
        if ix * iy > .02 * (sx1 - sx0) * (sy1 - sy0):
            out.append(f"fg piece '{pc.get('name') or pc['piece']}' reaches into the face safe box")
    return out


def warnings_for(name):
    loc = get(name)
    return [] if loc is None else list(loc["warnings"]) + validate_fg(loc)


def clear_caches():
    _CACHE.clear(); _IMG.clear(); _FG.clear()


# ------------------------------------------------------------------ pack props (docs/PACK_V3_SPEC.md section 7)
_PROPS = {}


def _prop_file(name):
    n = canon(name)
    if not re.match(r"^[a-z][a-z0-9_]{1,23}$", n):
        return None
    r = _CTX["root"]
    for d in [r / "props", r / "props" / "_user"] + [x / "props" for x in _CTX["extra"]]:
        p = d / f"{n}.yaml"
        if p.is_file():
            return p
    return None


def prop_def(name):
    """props/<id>.yaml -> {id, name, fallback, held_like, size, pieces (resolved), image, text} or None."""
    p = _prop_file(name)
    if p is None:
        return None
    key = (str(p), p.stat().st_mtime_ns)
    if key in _PROPS:
        return _PROPS[key]
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:          # noqa: BLE001
        raw = {}
    if not isinstance(raw, dict):
        raw = {}
    warn = []
    size = raw.get("size") if isinstance(raw.get("size"), (list, tuple)) and len(raw.get("size")) == 2 else [60, 60]
    pcs = []
    for j, pr in enumerate(raw.get("pieces") or []):
        if isinstance(pr, dict):
            pcs += _expand(pr, "mg", j, warn)
    for k, pc in enumerate(pcs):
        pc["idx"] = k
    d = {"id": p.stem, "name": str(raw.get("name") or p.stem), "fallback": canon(raw.get("fallback") or "none"),
         "held_like": raw.get("held_like"), "size": (_num(size[0], 60, 10, 400), _num(size[1], 60, 10, 400)),
         "pieces": pcs, "image": raw.get("image"), "text": raw.get("text"), "warnings": warn}
    _PROPS[key] = d
    return d


def draw_prop(c, p, t, d, ctx=None):
    """A pack prop in a shot's `props:` list: its pieces (or image, or its fallback catalog prop) at (x, y)."""
    pd = prop_def(p.get("name"))
    if pd is None:
        return False
    x, y = float(p.get("x", 360)), float(p.get("y", 900))
    s = float(p.get("scale", 1.0) or 1.0)
    pal = mood_roles()
    fake = {"id": "prop_" + pd["id"], "extent": (-360, 1080), "horizon": 560, "stand": 860}
    K = Ctx(fake, t, pal, {}, "mg")
    c.save(); c.translate(x, y); c.scale(s, s)
    drawn = False
    img = pd.get("image")
    if img:
        r = _CTX["root"]
        for cand in (r / "assets" / "props" / pd["id"] / "image.png", r / "assets" / "props" / f"{pd['id']}.png"):
            if cand.is_file():
                try:
                    arr = load_image_safe(cand)
                    surf = _rgba_surface(arr)
                    w_, h_ = pd["size"]
                    k = min(w_ / surf.get_width(), h_ / surf.get_height())
                    c.save(); c.translate(-surf.get_width() * k / 2, -surf.get_height() * k); c.scale(k, k)
                    c.set_source_surface(surf, 0, 0); c.paint(); c.restore()
                    drawn = True
                except Exception:      # noqa: BLE001
                    pass
                break
    if not drawn and pd["pieces"]:
        for pc in pd["pieces"]:
            q = _resolve(pc, pal, None)
            P.draw(c, q, K)
        drawn = True
    if pd.get("text"):
        w_, h_ = pd["size"]
        P.text(c, str(pd["text"])[:40], 0, -h_ / 2, w_ * .85, h_ * .3, INK)
    c.restore()
    if not drawn and pd["fallback"] not in ("none", ""):
        from . import props as props_mod
        fn = props_mod.FUNCS.get(pd["fallback"])
        if fn:
            fn(c, t, d, dict(p, name=pd["fallback"]), ctx)
    return True


# ------------------------------------------------------------------ per-beat colour grade (S15)
GRADES = {"warm": "ffb347", "cool": "6fa8dc", "night": "1f3a6a", "sepia": "c08a5a", "golden": "ffd27a",
          "dread": "3a4a5e", "romance": "ff9ec0", "dawn": "ffc48a", "dusk": "f2875a", "day": None, "neutral": None,
          "none": None}


def grade_spec(g):
    """shot `grade:` -> {color, amount, mode} or None. A mood name (skill section 10 palettes: comedy, horror, ...),
    a GRADES name, a hex, or {color, amount (0-0.6), mode (soft-light|multiply|overlay)}."""
    if g in (None, False, "", "none", "neutral", "day"):
        return None
    amount, mode = .28, "soft-light"
    if isinstance(g, dict):
        amount = _num(g.get("amount"), amount, 0, .6)
        mode = g.get("mode") if g.get("mode") in ("soft-light", "multiply", "overlay") else mode
        g = g.get("color") or g.get("mood")
    s = str(g).lower()
    if s in MOODS:
        b, m, _a = MOODS[s]
        col = b if _lum(b) > .35 else m
    elif s in GRADES:
        col = GRADES[s]
    else:
        col = _hex(g)
    if not col:
        return None
    return {"color": col, "amount": round(float(amount), 3), "mode": mode}


def grade_known(g):
    return g in (None, False, "", "none", "neutral", "day") or grade_spec(g) is not None


def apply_grade(surf, g):
    """Tint the finished frame (flat: a single colour blended with a cairo operator, no gradients)."""
    sp = grade_spec(g)
    if sp is None:
        return None
    c = cairo.Context(surf)
    c.set_operator({"soft-light": cairo.OPERATOR_SOFT_LIGHT, "multiply": cairo.OPERATOR_MULTIPLY,
                    "overlay": cairo.OPERATOR_OVERLAY}[sp["mode"]])
    h = sp["color"]
    c.set_source_rgba(int(h[0:2], 16) / 255, int(h[2:4], 16) / 255, int(h[4:6], 16) / 255, sp["amount"])
    c.paint()
    return sp

