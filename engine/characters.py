"""Characters: characters/<id>.yaml is the single source of truth for a character's look and voice.

A parametric builder turns the YAML into a *figure* dict for engine.figures.draw_figure.
Any randomness uses a stable seed derived from the id, so a character always draws the same.
"""
import hashlib
import random
import re
from pathlib import Path

import yaml

from . import ROOT
from .draw import shade, valid_color, parse_color, to_hex
from . import figures

KINDS = ["human", "animal", "creature"]
ANIMALS = ["dog", "cat", "monkey", "cow", "parrot"]
CREATURES = ["ghost", "robot", "alien", "demon", "bhoot"]
AGES = ["kid", "teen", "young", "adult", "old"]
GENDERS = ["male", "female", "neutral"]
SKIN_TONES = {   # name: (base, shade, highlight) — Indian range
    "fair": ("f6c49a", "c98a62", "ffe0c0"),
    "light": ("f0bb8e", "c4875c", "ffdcbc"),
    "wheatish": ("e8ab78", "b0734a", "ffd7b0"),
    "honey": ("e0a47a", "a86f4e", "f8c9a0"),
    "medium": ("d4935f", "a0623a", "f0bb8a"),
    "tan": ("c68352", "935a32", "e5a978"),
    "dusky": ("b0703f", "7f4c28", "d49360"),
    "brown": ("94592f", "683c1c", "bb7d4f"),
    "deep": ("6e4024", "4a2814", "94603c"),
}
ACCESSORIES = {   # name: default colour
    "glasses": "2b2030", "round-glasses": "2b2030", "sunglasses": "15151c", "moustache": None, "beard": None,
    "bindi": "d01c2c", "earrings": "e8b830", "nose-ring": "e8b830", "cap": "d63a3a", "tie": "8a1f2b",
    "necklace": "e8b830", "dupatta": "e84a8a", "tilak": "e0502a", "lanyard": "2b5fd9", "collar": "d63a3a",
    # G15 costume parts (engine/hd.py; any character may wear them)
    "tripundra": "f2e8d0", "hoops": "d9a23a", "rudraksha": "5c2a14", "armbands": "5c2a14", "bracelets": "5c2a14",
    "janeu": "f4efe2",
}
HEAD_SIZES = {"oval": (150, 175), "round": (165, 165), "square": (165, 172), "long": (145, 192), "heart": (158, 172)}
AGE_SIZE = {"kid": .78, "teen": .92, "young": 1.0, "adult": 1.0, "old": .97}
CLOTHES_COLORS = ["3f7fd6", "e0483a", "2f9e6e", "8a4fd1", "f0a030", "d6457a", "3a8fa0", "6b6f7a", "c9b26a"]
ANIMAL_DEFAULTS = {
    "dog": dict(fur="c68a4e", fur2="f3dcc0", ear="7a4a28", hw=150, hh=140, eye_tf=(0, -18, .85), mouth_tf=(-4, .72), nose="none"),
    "cat": dict(fur="9a9aa6", fur2="f2f2f2", hw=150, hh=135, eye_tf=(0, -20, .85), mouth_tf=(-6, .6), nose="none"),
    "monkey": dict(fur="8a5a3a", fur2="f0c9a0", hw=145, hh=150, eye_tf=(0, -10, .85), mouth_tf=(-6, .8), nose="dots"),
    "cow": dict(fur="fafafa", fur2="f2e6e6", hw=150, hh=160, eye_tf=(0, -38, .8), mouth_tf=(30, .6), nose="none"),
    "parrot": dict(fur="3fbf5f", fur2="bff0a0", accent="f2a23a", crest="f5c542", hw=135, hh=140,
                   eye_tf=(0, -40, .75), nose="none", mouth="beak"),
}
SVARA_LANGS = ["Hindi", "Bengali", "Marathi", "Telugu", "Kannada", "Tamil", "Malayalam", "Gujarati", "Punjabi",
               "Assamese", "Bhojpuri", "Magahi", "Maithili", "Chhattisgarhi", "Bodo", "Dogri", "Nepali", "Sanskrit"]
SVARA_SPEAKERS = [f"{l} ({g})" for l in SVARA_LANGS for g in ("Male", "Female")] + [
    "English (Indian) (Male)", "English (Indian) (Female)"]
ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
KNOWN_KEYS = {"id", "name", "kind", "species", "age", "gender", "face_shape", "head", "skin", "hair", "brows",
              "clothes", "accessories", "build", "size", "blink_offset", "voice", "colors", "eyes", "lips",
              "description", "notes", "v2"}

V2_KEYS = {"height", "build", "skin", "face", "hair", "top", "bottom", "shoes", "accessories", "personality", "kind",
           "species", "age", "gender", "colors", "idle", "detail", "expressions"}


class CharacterError(ValueError):
    pass


class CharacterNotFound(CharacterError, FileNotFoundError):
    pass


def stable_seed(cid):
    return int(hashlib.md5(str(cid).encode()).hexdigest()[:8], 16)


def char_dirs(root=ROOT, extra=None):
    dirs = []
    for d in (extra or []):
        if d:
            dirs.append(Path(d))
    dirs.append(Path(root) / "characters")
    return dirs


def list_characters(root=ROOT):
    d = Path(root) / "characters"
    return sorted(p.stem for p in d.glob("*.yaml")) if d.exists() else []


def load_character(cid, root=ROOT, search=None):
    if not ID_RE.match(str(cid)):
        raise CharacterError(f"bad character id {cid!r} (use a-z, 0-9, _ or -)")
    for d in char_dirs(root, search):
        for ext in (".yaml", ".yml", ".json"):
            p = d / f"{cid}{ext}"
            if p.exists():
                data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                if not isinstance(data, dict):
                    raise CharacterError(f"{p.name}: must be a mapping")
                data.setdefault("id", cid)
                return data
    raise CharacterNotFound(f"character '{cid}' not found (looked for characters/{cid}.yaml)")


def save_character(d, root=ROOT):
    errs = validate_character(d)
    if errs:
        raise CharacterError("; ".join(errs))
    out = Path(root) / "characters" / f"{d['id']}.yaml"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(yaml.safe_dump(d, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return out


def _acc_list(acc):
    out = {}
    for a in acc or []:
        if isinstance(a, str):
            out[a] = None
        elif isinstance(a, dict):
            if "name" in a:
                out[a["name"]] = a.get("color")
            else:
                for k, v in a.items():
                    out[k] = v
    return out


def validate_character(d):
    errs = []
    if not isinstance(d, dict):
        return ["character must be a mapping"]
    cid = d.get("id")
    who = f"character '{cid}'"
    if not cid or not ID_RE.match(str(cid)):
        errs.append(f"{who}: id must match [a-z0-9][a-z0-9_-]*")
    kind = d.get("kind", "human")
    if kind not in KINDS:
        errs.append(f"{who}: unknown kind '{kind}'. Allowed: {', '.join(KINDS)}")
    if kind == "animal" and d.get("species", "dog") not in ANIMALS:
        errs.append(f"{who}: unknown animal '{d.get('species')}'. Allowed: {', '.join(ANIMALS)}")
    if kind == "creature" and d.get("species", "ghost") not in CREATURES:
        errs.append(f"{who}: unknown creature '{d.get('species')}'. Allowed: {', '.join(CREATURES)}")
    for key, allowed in (("age", AGES), ("gender", GENDERS), ("face_shape", figures.FACE_SHAPES)):
        if key in d and d[key] not in allowed:
            errs.append(f"{who}: unknown {key} '{d[key]}'. Allowed: {', '.join(allowed)}")
    skin = d.get("skin")
    if isinstance(skin, str) and skin not in SKIN_TONES and not valid_color(skin):
        errs.append(f"{who}: unknown skin '{skin}'. Use one of {', '.join(SKIN_TONES)} or a hex colour")
    hair = d.get("hair")
    if isinstance(hair, dict):
        if hair.get("style", "short") not in figures.HAIR_STYLES:
            errs.append(f"{who}: unknown hair style '{hair.get('style')}'. Allowed: {', '.join(figures.HAIR_STYLES)}")
        if "color" in hair and not valid_color(hair["color"]):
            errs.append(f"{who}: bad hair colour {hair['color']!r}")
    elif isinstance(hair, str) and hair not in figures.HAIR_STYLES:
        errs.append(f"{who}: unknown hair style '{hair}'. Allowed: {', '.join(figures.HAIR_STYLES)}")
    cl = d.get("clothes")
    style = cl.get("style") if isinstance(cl, dict) else cl
    if style is not None and style not in figures.CLOTHES:
        errs.append(f"{who}: unknown clothes '{style}'. Allowed: {', '.join(figures.CLOTHES)}")
    for a, col in _acc_list(d.get("accessories")).items():
        if a not in ACCESSORIES:
            errs.append(f"{who}: unknown accessory '{a}'. Allowed: {', '.join(ACCESSORIES)}")
        elif col is not None and not valid_color(col):
            errs.append(f"{who}: bad colour for {a}: {col!r}")
    errs += validate_v2(d)
    v = d.get("voice")
    if v is not None:
        if not isinstance(v, dict):
            errs.append(f"{who}: voice must be a mapping {{speaker, text, locked}}")
        elif v.get("speaker") and v["speaker"] not in SVARA_SPEAKERS:
            errs.append(f"{who}: unknown voice speaker '{v['speaker']}'. Allowed: {', '.join(SVARA_SPEAKERS)}")
    return errs


def validate_v2(d):
    """Checks the optional `v2:` block (the permanent full-body look used by format-2 episodes)."""
    v2 = d.get("v2")
    if v2 is None:
        return []
    who = f"character '{d.get('id')}' v2"
    if not isinstance(v2, dict):
        return [f"{who}: must be a mapping"]
    from . import rig
    errs = []

    def style(key, allowed):
        blk = v2.get(key)
        if blk is None:
            return
        if isinstance(blk, str):
            blk = {"style": blk}
        if not isinstance(blk, dict):
            errs.append(f"{who}: {key} must be a mapping")
            return
        if "style" in blk and blk["style"] not in allowed:
            errs.append(f"{who}: unknown {key} style '{blk['style']}'. Allowed: {', '.join(allowed)}")
        for ck in ("color", "accent", "border", "collar", "sole", "socks"):
            if ck in blk and not valid_color(blk[ck]):
                errs.append(f"{who}: bad {key} {ck} {blk[ck]!r}")

    style("hair", rig.HAIR_STYLES)
    style("top", rig.TOPS)
    style("bottom", rig.BOTTOMS)
    style("shoes", rig.SHOES)
    h = v2.get("height")
    if h is not None and (not isinstance(h, (int, float)) or not .3 <= float(h) <= 1.4):
        errs.append(f"{who}: height must be a number between 0.3 and 1.4 (1.0 = young adult man)")
    b = v2.get("build")
    if isinstance(b, str) and b not in rig.BUILDS:
        errs.append(f"{who}: unknown build '{b}'. Allowed: {', '.join(rig.BUILDS)}")
    elif isinstance(b, dict):
        for bk, bv in b.items():
            if bk not in ("shoulders", "hips", "belly") or not isinstance(bv, (int, float)):
                errs.append(f"{who}: build.{bk} must be one of shoulders/hips/belly with a number")
    sk = v2.get("skin")
    if isinstance(sk, str) and sk not in SKIN_TONES and not valid_color(sk):
        errs.append(f"{who}: unknown skin '{sk}'")
    f = v2.get("face")
    if f is not None:
        if not isinstance(f, dict):
            errs.append(f"{who}: face must be a mapping")
        else:
            if "shape" in f and f["shape"] not in rig.FACE_SHAPES:
                errs.append(f"{who}: unknown face shape '{f['shape']}'. Allowed: {', '.join(rig.FACE_SHAPES)}")
            if f.get("moustache") and f["moustache"] not in rig.MOUSTACHES:
                errs.append(f"{who}: unknown moustache '{f['moustache']}'. Allowed: {', '.join(rig.MOUSTACHES)}")
    for a, col in _acc_list(v2.get("accessories")).items():
        if a not in ACCESSORIES:
            errs.append(f"{who}: unknown accessory '{a}'. Allowed: {', '.join(ACCESSORIES)}")
        elif col is not None and not valid_color(col):
            errs.append(f"{who}: bad colour for {a}: {col!r}")
    cols = v2.get("colors")
    if isinstance(cols, dict):
        for ck, cv in cols.items():
            if not valid_color(cv):
                errs.append(f"{who}: bad colour {ck}: {cv!r}")
    if v2.get("detail") is not None and v2["detail"] not in rig.DETAIL:
        errs.append(f"{who}: unknown detail '{v2['detail']}'. Allowed: {', '.join(rig.DETAIL)}")
    ex = v2.get("expressions")
    if ex is not None:
        if not isinstance(ex, list):
            errs.append(f"{who}: 'expressions' must be a list of moods")
        else:
            bad = [m for m in ex if m not in rig.EXPR and m not in rig.MOOD_ALIAS]
            if bad:
                errs.append(f"{who}: unknown expressions {', '.join(map(str, bad))}")
    errs += [f"{who}: unknown key '{k}'" for k in v2 if k not in V2_KEYS]
    return errs


def character_warnings(d):
    return [f"character '{d.get('id')}': unknown key '{k}' (ignored)" for k in d if k not in KNOWN_KEYS]


def _skin(spec, default="wheatish"):
    if isinstance(spec, dict):
        base = spec.get("base", SKIN_TONES[default][0])
        return base, spec.get("shade", shade(base, .8)), spec.get("light", shade(base, 1.45))
    if isinstance(spec, str) and spec in SKIN_TONES:
        return SKIN_TONES[spec]
    if isinstance(spec, str) and valid_color(spec):
        h = to_hex(parse_color(spec))
        return h, shade(h, .8), shade(h, 1.45)
    return SKIN_TONES[default]


def build_figure(d):
    """Character YAML dict -> figure dict for figures.draw_figure."""
    cid = d.get("id", "x")
    seed = stable_seed(cid)
    rng = random.Random(seed)
    kind = d.get("kind", "human")
    species = d.get("species")
    age = d.get("age", "young")
    gender = d.get("gender", "male")
    shape = d.get("face_shape", "oval")
    acc = {}
    hair = d.get("hair") or {}
    if isinstance(hair, str):
        hair = {"style": hair}
    hair_default = "d8d5d0" if age == "old" else "1b1214"
    hair_color = hair.get("color", hair_default)
    for a, col in _acc_list(d.get("accessories")).items():
        acc[a] = col or ACCESSORIES.get(a) or hair_color
    cl = d.get("clothes") or {}
    if isinstance(cl, str):
        cl = {"style": cl}
    F = dict(id=cid, seed=seed, rng=rng, kind=kind, species=species, age=age, gender=gender, acc=acc,
             face_shape=shape if shape in figures.FACE_SHAPES else "oval",
             head="human", body="clothes", hair=hair.get("style", "short"), hair_color=hair_color,
             clothes=cl.get("style", "tshirt"),
             clothes_color=cl.get("color", CLOTHES_COLORS[seed % len(CLOTHES_COLORS)]),
             clothes_accent=cl.get("accent", "e8b830"), blink=float(d.get("blink_offset", (seed % 270) / 100)),
             brow_color=None, brow_w=19, size=float(d.get("size", AGE_SIZE.get(age, 1.0))))
    if "collar" in cl:
        F["collar"] = cl["collar"]
    if "border" in cl:
        F["border"] = cl["border"]
    hw, hh = HEAD_SIZES.get(F["face_shape"], (150, 175))
    if age == "kid":
        hw, hh = hw * 1.04, hh * .94
    bw, bh = (.9, 1.0) if gender == "female" else (1.0, 1.0)
    if age == "kid":
        bw, bh = bw * .85, bh * .9
    b = d.get("build") or {}
    if isinstance(b, dict):
        bw, bh = float(b.get("w", bw)), float(b.get("h", bh))
    F["build"] = (bw, bh)
    F["skin"], F["shade"], F["light"] = _skin(d.get("skin"))
    if gender == "female":
        F["lashes"] = True
        F["brow_w"] = 13
        F["lip"] = "a3344d"
    if kind == "animal":
        sp = species if species in ANIMAL_DEFAULTS else "dog"
        F["species"] = sp
        ad = dict(ANIMAL_DEFAULTS[sp])
        cols = d.get("colors") or {}
        F.update(ad)
        for k in ("fur", "fur2", "ear", "accent", "crest"):
            if k in cols:
                F[k] = cols[k]
        F["skin"], F["shade"], F["light"] = F["fur"], shade(F["fur"], .78), shade(F["fur"], 1.4)
        if sp == "cow":
            F["light"] = "ffffff"
        hw, hh = ad["hw"], ad["hh"]
        F.update(head="animal", body="fur", hand_kind="paw", hand_color=F["fur"], sleeve=F["fur"], brow_w=12,
                 lashes=False, clothes_color=F["fur"])
        if sp == "parrot":
            F["mouth"] = "beak"
    elif kind == "creature":
        sp = species if species in CREATURES else "ghost"
        F["species"] = sp
        cols = d.get("colors") or {}
        if sp == "ghost":
            F.update(skin="eef3ff", shade="b9c4de", light="ffffff", head="ghost", body="none", nose="none",
                     hand_kind="paw", brow_w=14, brow_color="6a7090")
            hw, hh = 150, 160
        elif sp == "robot":
            F.update(skin="aab4c3", shade="6f7a8a", light="e8eef5", head="robot", face_shape="box", body="robot",
                     nose="none", eye_white="bff6ff", pupil="0a2a3a", sleeve="8792a3", hand_kind="fist",
                     brow_w=12, brow_color="394150", accent="36e0ff")
            hw, hh = 165, 150
        elif sp == "alien":
            F.update(skin="7bd389", shade="3e9a5a", light="c8f5d0", head="alien", face_shape="egg", eye_scale=1.2,
                     pupil_scale=1.5, nose="dots", brow_w=10, clothes="suit", clothes_color="c0c8d8", accent="f5e663")
            hw, hh = 170, 190
        elif sp == "demon":
            F.update(skin="c0392b", shade="7f1d14", light="f08070", horns=True, ears="pointy", fangs=True,
                     eye_white="ffe14d", hair="messy", hair_color="1b1214", clothes="suit", clothes_color="2a1a2e")
        elif sp == "bhoot":
            F.update(skin="b8c4b0", shade="7c8a74", light="e8f0e0", eye_rings=True, hair="long",
                     hair_color="15121a", clothes="sheet", clothes_color="f0ece0", eye_white="fffbe0", pupil="8a0000")
        if sp in ("ghost", "robot"):
            F["hand_color"] = F["skin"]
            F.setdefault("sleeve", F["skin"])
        for k in ("skin", "shade", "light", "accent", "eye_white", "pupil"):
            if k in cols:
                F[k] = cols[k]
        if "skin" in d:
            F["skin"], F["shade"], F["light"] = _skin(d["skin"])
        if isinstance(d.get("hair"), (dict, str)):
            F["hair"] = hair.get("style", F["hair"])
            F["hair_color"] = hair.get("color", F["hair_color"])
        if "clothes" in d:
            F["clothes"] = cl.get("style", F["clothes"])
            F["clothes_color"] = cl.get("color", F["clothes_color"])
    head = d.get("head")
    if isinstance(head, (list, tuple)) and len(head) == 2:
        hw, hh = float(head[0]), float(head[1])
    F["hw"], F["hh"] = hw, hh
    br = d.get("brows") or {}
    if isinstance(br, dict):
        F["brow_color"] = br.get("color", F["brow_color"])
        F["brow_w"] = br.get("width", F["brow_w"])
    if F["brow_color"] is None:
        F["brow_color"] = "1b1020" if kind != "human" or age != "old" else shade(hair_color, .8)
    eyes = d.get("eyes") or {}
    if isinstance(eyes, dict):
        if "scale" in eyes: F["eye_scale"] = float(eyes["scale"])
        if "pupil" in eyes: F["pupil"] = eyes["pupil"]
        if "lashes" in eyes: F["lashes"] = bool(eyes["lashes"])
    if d.get("lips"):
        F["lip"] = d["lips"]
    return F


def char_info(d):
    """Small summary used by the renderer (voice + figure)."""
    return {"id": d.get("id"), "name": d.get("name", d.get("id")), "voice": d.get("voice") or {}}


def render_character_png(char, out_png, mood="idle", gesture="none", size=(480, 640), bg="f3efe6", root=ROOT,
                         mouth=0.0, t=0.4):
    """Draw a character on a plain background and save a PNG. `char` = dict or character id."""
    import cairo
    from .draw import rgb
    if isinstance(char, str):
        char = load_character(char, root)
    F = build_figure(char)
    w, h = size
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(surf)
    rgb(c, bg); c.paint()
    s = h / 1280 * 1.25 * F["size"]
    figures.draw_figure(c, F, w / 2, h * .36 + (1 - F["size"]) * h * .25, s, mood, mouth, t, (0, 0), gesture)
    surf.write_to_png(str(out_png))
    return str(out_png)
