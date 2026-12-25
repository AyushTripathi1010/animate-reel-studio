"""Episode schema: load (YAML/JSON/txt), normalise, fill defaults from the genre preset, validate.

Data is only ever parsed with yaml.safe_load / json.loads. Nothing from data is evaluated or executed.
"""
import copy
import difflib
import json
import re
from pathlib import Path

import yaml

from . import ROOT
from . import presets as presets_mod
from . import characters as chars_mod
from . import figures, backgrounds, props as props_mod, shots as shots_mod, audio as audio_mod
from . import output as output_mod
from . import items as items_mod
from . import camera as camera_mod, transitions as transitions_mod
from . import camera as camera_mod, transitions as transitions_mod
from .anim import is_anim, valid_tspec, EASES
from .draw import valid_color

LINE_RE = re.compile(r"^\d{2,3}_[a-z0-9_]+$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,60}$")
LANGUAGES = ["hindi", "hinglish", "english"]
STYLES = ["normal", "whisper", "loud"]
# How a line is spoken. Explicit `style:` wins; otherwise the direction text decides (whole words, any case).
_WHISPER_RE = re.compile(r"\b(whisper(s|ed|ing)?|fusfus\w*)\b", re.I)
_LOUD_RE = re.compile(r"\b(shout(s|ed|ing)?|scream(s|ed|ing)?|yell(s|ed|ing)?|loud(ly|er|est)?|chilla\w*)\b", re.I)

EPISODE_KEYS = {"format", "id", "title", "series", "part", "genre", "language", "target_seconds", "captions",
                "characters", "character_defs", "shots", "music", "description", "notes", "publish", "created",
                "updated", "tags", "cliffhanger", "next", "fps", "resolution", "renderer", "background_people",
                "end", "sound", "loop", "contacts", "engine_rev", "craft_version", "hook"}
SHOT_KEYS = {"id", "speaker", "dialogue", "direction", "type", "background", "bg", "cast", "camera", "transition",
             "min_seconds", "lead_in", "tail", "sfx", "beep", "props", "effects", "music", "phases", "captions",
             "zoom_punch", "notes", "caption", "style", "pass", "light", "rim",
             "size", "angle", "focus", "pov", "split", "over", "cross", "action", "react",
             "location", "grade", "background_people", "sound", "insert", "physics", "fx",
             "beat", "time", "cut", "shotlist"}
# S17 (format 2): story beat of a shot (skill §1 beats + the checklist's punchline / ending items). Metadata for the
# direction check and the shot-list text; `punchline` / `scare` also default the shot's lead_in to the pause
BEATS = ["hook", "setup", "trouble", "escalation", "turn", "climax", "cliffhanger", "recap", "punchline", "scare",
         "reaction", "fact", "clue", "gag"]
# S5 (format 2): shot grammar keys framed by the camera (engine/framing.py)
V2_SHOT_KEYS = {"size", "angle", "focus", "pov", "split", "over"}
# Stage 0d: the POV mapping (screen: a phone screen spec, engine/screens.py; style: the phone's look)
POV_KEYS = {"mask", "of", "screen", "style"}
POV_STYLES = ["classic", "modern"]
PANE_KEYS = {"cast", "background", "bg", "props", "focus", "angle", "size", "over", "location"}
CAST_KEYS = {"who", "mood", "gesture", "gesture_side", "look", "position", "x", "y", "scale", "tilt", "flip", "move",
             "enter", "exit", "talking", "time_offset", "still", "opacity", "show", "hide", "z", "safe", "facing",
             "held", "floor", "ground", "crouch", "weight", "shadow", "walk", "seated", "chair", "listen",
             "scroll", "pose", "lotus", "wear", "do", "marks", "back"}
# G15 (format 2): held items drawn only by the v2 rig (not passable, no legacy art); a `held:` mapping
# {item: scroll, text: ...} carries the scroll's text
V2_HELD_ITEMS = items_mod.held_v2()      # the scroll and every newer registry item (engine/library/items)
# G15 (format 2): cast `scroll:` keys (engine/scroll.py) and body poses
SCROLL_KEYS = {"text", "at", "dur", "close", "reveal", "every", "hold", "open"}
CAST_POSES = ["stand", "padmasana"]
# S10 (format 2): shot `react:` beats (engine/acting.py: group reactions in a wave)
REACT_KEYS = {"at", "mood", "gesture", "who", "except", "leader", "gap"}
# S6 (format 2): cast `walk:` keys (engine/walk.py)
WALK_KEYS = {"from", "to", "start", "end", "pace", "dir", "facing", "phase", "lead", "steps", "at"}
HELD_ITEMS = items_mod.held_legacy()     # items format 1 (legacy art) can hold: a view of the item registry
PHASE_KEYS = {"start", "background", "bg", "cast", "props", "effects", "camera", "type", "location"}
SFX_KEYS = {"name", "at", "file", "repeat", "every", "gain", "vol", "type", "freq", "dur", "decay", "f0", "f1",
            "freqs", "parts", "seed", "smooth", "snap", "sound", "gain_db"}
BEEP_KEYS = {"word", "start", "end", "occurrence"}


class EpisodeError(ValueError):
    def __init__(self, errors):
        self.errors = list(errors) if isinstance(errors, (list, tuple)) else [str(errors)]
        super().__init__("\n".join(self.errors))


def _sfx_names(root=ROOT):
    names = set()
    for p in presets_mod.list_presets(root):
        try:
            names.update((presets_mod.load_preset(p, root).get("sfx") or {}).keys())
        except Exception:
            pass
    return sorted(names)


def build_options(root=ROOT):
    return {
        "shot_types": list(shots_mod.SHOT_TYPES),
        "backgrounds": list(backgrounds.NAMES),
        "moods": list(figures.MOODS),
        "gestures": list(figures.GESTURES),
        "gesture_sides": list(shots_mod.GESTURE_SIDES),
        "looks": list(shots_mod.LOOKS) + ["auto", "at:<character id>"],
        "positions": list(shots_mod.POSITIONS),
        "cameras": list(shots_mod.CAMERAS),
        "transitions": list(shots_mod.TRANSITIONS),
        "props": list(props_mod.NAMES),
        "effects": list(shots_mod.EFFECTS),
        "visual_effects": list(shots_mod.VISUAL_EFFECTS),
        "audio_effects": list(shots_mod.AUDIO_EFFECTS),
        "sfx": _sfx_names(root),
        "sfx_types": list(audio_mod.SFX_TYPES),
        "instruments": list(audio_mod.INSTRUMENTS),
        "genres": presets_mod.list_presets(root),
        "languages": list(LANGUAGES),
        "styles": list(STYLES),
        "kinds": list(chars_mod.KINDS),
        "animals": list(chars_mod.ANIMALS),
        "creatures": list(chars_mod.CREATURES),
        "ages": list(chars_mod.AGES),
        "genders": list(chars_mod.GENDERS),
        "face_shapes": list(figures.FACE_SHAPES),
        "skin_tones": list(chars_mod.SKIN_TONES),
        "hair_styles": list(figures.HAIR_STYLES),
        "clothes": list(figures.CLOTHES),
        "accessories": list(chars_mod.ACCESSORIES),
        "svara_speakers": list(chars_mod.SVARA_SPEAKERS),
        "eases": list(EASES),
        "caption_positions": ["top", "middle", "bottom"],
        "fx_accents": _g12("fx", "FX"),
        "insert_kinds": _g12("inserts", "KINDS"),
        "physics_items": _g12("physics", "ITEMS"),
        "beats": list(BEATS),
    }


def _g12(mod, name):
    import importlib
    return list(getattr(importlib.import_module(f"engine.{mod}"), name))


OPTIONS = build_options()


def refresh_options(root=ROOT):
    """Re-scan presets (e.g. after a user adds presets/<name>.yaml)."""
    OPTIONS.clear(); OPTIONS.update(build_options(root))
    return OPTIONS


# ------------------------------------------------------------------ loading / dumping
def _read_data(path):
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    if path.suffix.lower() == ".txt":
        return from_txt(text, id=_slug(path.stem))
    try:
        if path.suffix.lower() == ".json":
            return json.loads(text)
        return yaml.safe_load(text)
    except (yaml.YAMLError, json.JSONDecodeError) as e:
        raise EpisodeError([f"{path.name}: cannot parse file: {e}"])


def load_episode(path, root=ROOT):
    """YAML, JSON (or legacy .txt) -> normalised episode dict with defaults filled. Raises EpisodeError."""
    path = Path(path)
    if not path.exists():
        raise EpisodeError([f"episode file not found: {path}"])
    data = _read_data(path)
    if not isinstance(data, dict):
        raise EpisodeError([f"{path.name}: the file must contain a mapping (id, title, shots ...)"])
    data["_dir"] = str(path.parent.resolve())
    errors, warnings = check_episode(data, root, probe=False)
    if errors:
        raise EpisodeError(errors)
    out = normalize_episode(data, root)
    out["_warnings"] = warnings
    return out


def _clean_shot(s):
    """Drop private `_` keys, and a `style` that normalisation inferred from the direction (so it is inferred
    again on the next load and follows later direction edits)."""
    if not isinstance(s, dict):
        return s
    out = {k: v for k, v in s.items() if not str(k).startswith("_")}
    if "_style_auto" in s and s.get("style") == s["_style_auto"]:
        out.pop("style", None)
    if "_type_auto" in s and s.get("type") == s["_type_auto"]:
        out.pop("type", None)
    return out


def dump_episode(data, path):
    path = Path(path)
    clean = {k: v for k, v in data.items() if not str(k).startswith("_")}
    if isinstance(clean.get("shots"), list):
        clean["shots"] = [_clean_shot(s) for s in clean["shots"]]
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".json":
        path.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
    else:
        path.write_text(yaml.safe_dump(clean, sort_keys=False, allow_unicode=True, width=110), encoding="utf-8")
    return path


def line_ids(data):
    """Ids of spoken shots (those that need an audio file), in order."""
    return [s["id"] for s in normalize_shots(data) if s.get("speaker")]


def infer_style(shot):
    """normal | whisper | loud for one shot (raw or normalised).

    An explicit valid `style` wins. Otherwise the `direction` text decides: whisper / whispering / fusfusa
    -> whisper; shout / scream / yell / loud / chilla -> loud (whisper is checked first); else normal.
    A `style` that normalisation filled in itself (marked by `_style_auto`) is not explicit."""
    if not isinstance(shot, dict):
        return "normal"
    st = shot.get("style")
    st = st.strip().lower() if isinstance(st, str) else st
    if st in STYLES and shot.get("_style_auto") != st:
        return st
    d = str(shot.get("direction") or "")
    if _WHISPER_RE.search(d):
        return "whisper"
    if _LOUD_RE.search(d):
        return "loud"
    return "normal"


def line_styles(data):
    """{line_id: style} for every spoken line, in order (style is normal | whisper | loud)."""
    return {s["id"]: s["style"] for s in normalize_shots(data) if s.get("speaker")}


# ------------------------------------------------------------------ normalisation
def _slug(s):
    s = re.sub(r"[^a-z0-9_-]+", "_", str(s).lower()).strip("_-")
    return s or "episode"


def speaker_from_id(sid):
    if isinstance(sid, str) and LINE_RE.match(sid):
        return sid.split("_", 1)[1]
    return None


def _fix_keys(x):
    """YAML 1.1 reads a bare `on:` key as True; treat it as `of:` (the character a prop is attached to)."""
    if True in x:
        x["of"] = x.pop(True)
    return x


def _norm_list(v, key="name"):
    out = []
    for x in v or []:
        if isinstance(x, str):
            out.append({key: x})
        elif isinstance(x, dict):
            out.append(_fix_keys(dict(x)))
    return out


def _norm_cast(cast, speaker):
    out = []
    if cast is None or cast == []:
        return [{"who": speaker}] if speaker else []
    if isinstance(cast, (str, dict)):
        cast = [cast]
    for e in cast:
        if isinstance(e, str):
            out.append({"who": e})
        elif isinstance(e, dict):
            out.append(dict(e))
    return out


def normalize_shots(data, preset=None):
    shots = []
    raw = data.get("shots") or []
    if not isinstance(raw, list):
        return []
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            continue
        s = copy.deepcopy(s)
        if "speaker" in s:
            spk = s.get("speaker") or None
        elif s.get("dialogue") and speaker_from_id(s.get("id")):
            spk = speaker_from_id(s.get("id"))
        else:
            spk = None
        s["speaker"] = spk
        if not s.get("id"):
            s["id"] = f"{i + 1:02d}_{spk}" if spk else f"s{i + 1:02d}"
        s["id"] = str(s["id"])
        s["dialogue"] = str(s.get("dialogue") or "")
        s["direction"] = str(s.get("direction") or "")
        # style: explicit wins; a value we inferred earlier (_style_auto, e.g. after an app save) is re-inferred
        if isinstance(s.get("style"), str):
            s["style"] = s["style"].strip().lower()
        auto = s.pop("_style_auto", None)
        if s.get("style") in (None, "") or s.get("style") == auto:
            s.pop("style", None)
        if spk and "style" not in s:
            s["style"] = infer_style({"direction": s["direction"]})
            s["_style_auto"] = s["style"]          # inferred, not explicit: dump_episode drops it again
        if s.get("location") is not None and _is_v2(data):
            # G9: `location:` (a locations/<id>.yaml id or a legacy background) is the format-2 name of `background:`
            lv = s.pop("location")
            s["background"] = lv.get("name") if isinstance(lv, dict) else lv
            if isinstance(lv, dict):
                s["bg"] = {**{k: v for k, v in lv.items() if k != "name"}, **(s.get("bg") or {})}
        bgv = s.get("background")
        if isinstance(bgv, dict):
            bgd = dict(bgv)
            s["background"] = bgd.pop("name", None)
            s["bg"] = {**bgd, **(s.get("bg") or {})}
        s["cast"] = _norm_cast(s.get("cast"), spk)
        for k in ("props", "effects"):
            s[k] = _norm_list(s.get(k))
        sfx = []
        for x in s.get("sfx") or []:
            if isinstance(x, str):
                sfx.append({"name": x, "at": 0})
            elif isinstance(x, dict):
                sfx.append(dict(x))
        s["sfx"] = sfx
        s["beep"] = [dict(b) if isinstance(b, dict) else {"word": str(b)} for b in (s.get("beep") or [])]
        phases = []
        for ph in s.get("phases") or []:
            if isinstance(ph, dict):
                ph = dict(ph)
                if ph.get("location") is not None:
                    ph["background"] = ph.pop("location")
                if "cast" in ph:
                    ph["cast"] = _norm_cast(ph["cast"], None)
                for k in ("props", "effects"):
                    if k in ph:
                        ph[k] = _norm_list(ph[k])
                if isinstance(ph.get("background"), dict):
                    bgd = dict(ph["background"]); ph["background"] = bgd.pop("name", None); ph["bg"] = {**bgd, **(ph.get("bg") or {})}
                phases.append(ph)
        s["phases"] = phases
        sp = s.get("split")
        if isinstance(sp, dict) and isinstance(sp.get("panes"), list):
            panes = []
            for pn in sp["panes"]:
                if isinstance(pn, dict):
                    pn = dict(pn)
                    if pn.get("location") is not None:
                        pn["background"] = pn.pop("location")
                    pn["cast"] = _norm_cast(pn.get("cast"), None)
                    if "props" in pn:
                        pn["props"] = _norm_list(pn["props"])
                    if isinstance(pn.get("background"), dict):
                        bgd = dict(pn["background"]); pn["background"] = bgd.pop("name", None)
                        pn["bg"] = {**bgd, **(pn.get("bg") or {})}
                    panes.append(pn)
            s["split"] = dict(sp, panes=panes)
        tauto = s.pop("_type_auto", None)
        if tauto is not None and s.get("type") == tauto:
            s.pop("type", None)
        if s.get("size") and "type" not in s and _is_v2(data):
            # S5: a camera-framed shot reports the old type of its size for type-based defaults (background by type);
            # marked like _style_auto so dump_episode drops it again
            from . import framing as _framing
            s["type"] = _framing.SIZE_TYPE.get(s["size"], "close-up")
            s["_type_auto"] = s["type"]
        if preset is not None:
            sd = preset.get("shot_defaults", {})
            pc = preset.get("pacing", {})
            s.setdefault("type", sd.get("type", "close-up"))
            if not s.get("background"):
                s["background"] = (preset["backgrounds"].get("by_type") or {}).get(s["type"]) or preset["backgrounds"].get("default", "gradient")
            if "camera" not in s and shots and _is_v2(data) and presets_mod.craft_on(data):
                # S3 (craft_version 2): the preset's default move never repeats the previous shot's kind of move (a run
                # of default slow zooms reads as one long creep): camera.VARY gives the other move
                dmv = camera_mod.family(camera_mod.parse(sd.get("camera", "static"))["move"])
                if dmv != "static" and camera_mod.family(shots[-1].get("camera")) == dmv:
                    s["camera"] = camera_mod.vary(dmv)
            cam_auto = "camera" not in s and _is_v2(data) and presets_mod.craft_on(data)
            s.setdefault("camera", sd.get("camera", "static"))
            if cam_auto:
                # B2 (craft_version 2): the camera was not given, so a hook's shot 1 may take the genre's hook move
                # (engine/hook.py); private, dump_episode drops it
                s["_camera_auto"] = copy.deepcopy(s["camera"])
            if _is_v2(data):
                # S14: a hard cut is the format-2 default (skill §6); a preset may set direction: {transition: ...}
                dr = preset.get("direction") if isinstance(preset.get("direction"), dict) else {}
                s.setdefault("transition", dr.get("transition", "cut"))
            else:
                s.setdefault("transition", preset.get("transitions", {}).get("default", "cut"))
            s.setdefault("min_seconds", pc.get("min_seconds", 2.0))
            if _is_v2(data) and spk and s.get("beat") in ("punchline", "scare") and "lead_in" not in s:
                # S17: skill §3 "pause before the punchline: 0.4 to 1 s of stillness, then hit"
                dr = preset.get("direction") if isinstance(preset.get("direction"), dict) else {}
                s["lead_in"] = max(float(pc.get("lead_in", .15)), float(dr.get("punch_pause", .5)))
            s.setdefault("lead_in", pc.get("lead_in", .15) if spk else 0.0)
            s.setdefault("music", True)
        shots.append(s)
    return shots


def normalize_episode(data, root=ROOT):
    d = copy.deepcopy(data)
    d.setdefault("format", 1)
    d["id"] = str(d.get("id") or _slug(d.get("title", "episode")))
    d.setdefault("title", d["id"])
    d.setdefault("genre", "comedy")
    d.setdefault("language", "hinglish")
    d.setdefault("captions", False)
    try:
        preset = presets_mod.load_preset(d["genre"], root)
    except presets_mod.PresetError:
        preset = presets_mod.deep_merge(presets_mod.DEFAULT_PRESET, {})
    d["shots"] = normalize_shots(d, preset)
    chars = list(d.get("characters") or [])
    for s in d["shots"]:
        panes = (s.get("split") or {}).get("panes") or [] if isinstance(s.get("split"), dict) else []
        for who in [s.get("speaker")] + [c.get("who") for c in s["cast"]] + \
                   [c.get("who") for ph in s["phases"] for c in ph.get("cast", [])] + \
                   [c.get("who") for pn in panes for c in pn.get("cast", [])]:
            if who and who not in chars:
                chars.append(who)
    d["characters"] = chars
    return d


# ------------------------------------------------------------------ validation
def _allowed(v, allowed):
    return f"'{v}'. Allowed: {', '.join(allowed)}"


def _char_exists(cid, data, root):
    if cid in (data.get("character_defs") or {}):
        return True
    try:
        chars_mod.load_character(cid, root, search=_char_search(data))
        return True
    except chars_mod.CharacterError:
        return False


def _char_search(data):
    d = data.get("_dir")
    return [Path(d) / "characters"] if d else []


def _is_v2(data):
    try:
        fmt = int(data.get("format", 1) or 1)
    except (TypeError, ValueError):
        fmt = 1
    return fmt >= 2 or str(data.get("renderer", "")).lower() == "v2"


def _held_gesture_warns(e, cw, warns):
    """Format 2: say which held items a cast entry's gesture does not show (rig.held_hidden; the same rules the
    rig draws by), and how a hand map with a two-hand item is read."""
    from . import rig
    h = e.get("held")
    sides = items_mod.held_sides(h)
    if sides is not None:
        res = {}
        for hk, hv in sides.items():
            ni, _how = items_mod.resolve_use(hv, items_mod.held_all())
            if ni:
                res[hk] = ni
        if len(res) == 1 and items_mod.is_two_hand(next(iter(res.values()))):
            warns.append(f"{cw}: '{next(iter(res.values()))}' is a two-hand item: it is carried in both hands "
                         f"(the hand named is not used; write `held: {next(iter(res.values()))}`)")
            return
        held = res
    elif isinstance(h, str) and h:
        held = items_mod.resolve_use(h, items_mod.held_all())[0] or h
    else:
        return
    g = e.get("gesture")
    msg = rig.held_hidden(g if isinstance(g, str) else "none", held)
    if msg:
        warns.append(f"{cw}: {msg}")


def _vocab(data):
    """-> (moods, gestures) allowed for this episode: format 2 adds the v2 rig's expressions and body poses."""
    if not _is_v2(data):
        return figures.MOODS, figures.GESTURES
    from . import rig
    moods = list(figures.MOODS) + [m for m in list(rig.EXPR) + list(rig.MOOD_ALIAS) if m not in figures.MOODS]
    gestures = list(figures.GESTURES) + [g for g in rig.GESTURES if g not in figures.GESTURES]
    return moods, gestures


def _raise_fit_warns(e, cw, data, root, warns):
    """Format 2, a close-up: a strike item raised with `gesture: fist` that has no room beside this character's
    face (rig.raise_fits): the frame cuts it, a medium shows it."""
    from . import rig
    h = e.get("held")
    sides = items_mod.held_sides(h)
    names = list(sides.values()) if sides is not None else ([h] if isinstance(h, str) and h else [])
    its = [i for i in (items_mod.resolve_use(n, items_mod.held_all())[0] for n in names) if i and items_mod.strikes(i)]
    if not its or e.get("who") in (data.get("character_defs") or {}):
        return
    try:
        C = rig.build(chars_mod.load_character(e["who"], root, search=_char_search(data)))
    except Exception:
        return
    from . import compat
    for it in its:
        if not rig.raise_fits(C, it):
            warns.append(f"{cw}: a close-up has no room for the raised '{it}' beside {e['who']}'s face (the frame "
                         f"cuts it): use `size: medium` for this shot")
        elif compat.rev(data) >= 2 and not rig.raise_clear(C, it):
            warns.append(f"{cw}: a close-up has no room to raise the '{it}' clear of {e['who']}'s head (a wide head "
                         f"fills the frame's safe width): it is held up at the ear, over the side of the head; use "
                         f"`size: medium` to show the raise")


def _floor_item_warns(e, cw, size, warns):
    """Format 2: a held item that stands on the floor in this use (a trolley suitcase, items.reaches_floor) in a
    shot whose frame ends above the knees: only its handle shows by the hand (the direction check's safe box
    fails on it for the whole shot). A full or a wide shows it."""
    h = e.get("held")
    sides = items_mod.held_sides(h)
    names = list(sides.values()) if sides is not None else (
        [h] if isinstance(h, str) and h else ([h.get("item") or h.get("id")] if isinstance(h, dict) else []))
    prm = items_mod.held_params(h)
    for n in names:
        if not isinstance(n, str) or not n:
            continue
        it = items_mod.resolve_use(n, items_mod.held_all())[0]
        p_ = items_mod.fix_state(it, prm.get(n)) if it else None
        if it and items_mod.reaches_floor(it, p_):
            st = (p_ or {}).get("state")
            warns.append(f"{cw}: the {it}{f' ({st})' if st else ''} stands on the floor, and a `size: {size}` "
                         f"frame ends above the knees (only its handle shows): use `size: full` or `size: wide` "
                         f"for this shot")
        elif it and items_mod.hangs(it, p_) and e.get("gesture") in (None, "none"):
            st = (p_ or {}).get("state")
            warns.append(f"{cw}: the {it}{f' ({st})' if st else ''} hangs from the lowered hand at the hip, and a "
                         f"`size: {size}` frame cuts it under the safe box (only its handle shows, if that): use "
                         f"`size: full` or `size: wide` for this shot")


def _pair_close_warns(e, cw, data, root, warns):
    """Format 2 (engine_rev 2), a close-up of one item per hand (`held: {right: .., left: ..}`) at rest: the near
    hand shows its item beside the chin and the other hand, under the frame, lets its item go (rig._pair_carry).
    Say which item is not drawn (rig.make_pose decides, the same rules the render draws by)."""
    from . import rig, compat
    if e.get("who") in (data.get("character_defs") or {}):
        return
    sides = items_mod.held_sides(e.get("held")) or {}
    res = {k: items_mod.resolve_use(v, items_mod.held_all())[0] for k, v in sides.items()}
    res = {k: v for k, v in res.items() if v}
    if len(res) < 2:
        return
    mood = e.get("mood", "idle")
    if isinstance(mood, list):
        mood = next((k.get("mood") for k in mood if isinstance(k, dict) and k.get("mood")), "idle")
    g = e.get("gesture")
    prm = items_mod.held_params(e.get("held"))
    ip = {}
    for n, p_ in prm.items():
        it = items_mod.resolve_use(n, items_mod.held_all())[0]
        if it and p_:
            ip[it] = items_mod.fix_state(it, p_)
    prev = compat._CUR[0]
    compat._CUR[0] = compat.CURRENT
    try:
        C = rig.build(chars_mod.load_character(e["who"], root, search=_char_search(data)))
        pose = rig.make_pose(C, mood=mood if isinstance(mood, str) else "idle",
                             gesture=g if isinstance(g, str) else None, held=res, tight=True,
                             item_params=ip or None)
    except Exception:          # a check must never break loading
        return
    finally:
        compat._CUR[0] = prev
    for fk in pose.get("pair_dropped") or ():
        if fk in res:
            hand = "right" if fk == "R" else "left"
            warns.append(f"{cw}: a close-up shows one held item, beside the chin: the {res[fk]} in the {hand} hand "
                         f"is not drawn (that hand is under the frame); use `size: medium` to show both")


def _size_fit_warns(e, cw, data, root, size, warns):
    """The analytic fallback of _held_fit_warns (when its dry run cannot run): a single held item with no room
    beside / under this character's face inside the safe box (framing.medium_held_fits / closeup_held_fits)."""
    from . import rig, framing
    if e.get("who") in (data.get("character_defs") or {}) or e.get("gesture") not in (None, "none", "hold"):
        return
    h = e.get("held")
    if items_mod.held_sides(h) is not None:
        return
    names = [h] if isinstance(h, str) and h else ([h.get("item") or h.get("id")] if isinstance(h, dict) else [])
    prm = items_mod.held_params(h)
    its = []
    for n in names:
        it = items_mod.resolve_use(n, items_mod.held_all())[0] if isinstance(n, str) and n else None
        p_ = items_mod.fix_state(it, prm.get(n)) if it else None
        if it and not items_mod.reaches_floor(it, p_) and not items_mod.hangs(it, p_):
            its.append((it, p_))                # (on the floor, hanging: _floor_item_warns)
    if not its:
        return
    try:
        C = rig.build(chars_mod.load_character(e["who"], root, search=_char_search(data)))
    except Exception:
        return
    for it, p_ in its:
        if size == "medium" and not framing.medium_held_fits(C, it, p_):
            warns.append(_fit_msg(cw, e["who"], it, "medium", "`size: full` or `size: wide`"))
        elif size == "close-up" and not framing.closeup_held_fits(C, it, p_):
            alt = "`size: medium`" if framing.medium_held_fits(C, it, p_) else "`size: full` or `size: wide`"
            warns.append(_fit_msg(cw, e["who"], it, "close-up", alt))


def _fit_msg(cw, who, it, size, alt):
    if size == "medium":
        return (f"{cw}: a `size: medium` of {who} has no room for the {it} under the face inside the safe box (the "
                f"frame bottom cuts it): use {alt} for this shot")
    return (f"{cw}: a `size: close-up` of {who} has no room for the {it} beside the face inside the safe box (the "
            f"frame cuts it): use {alt} for this shot")


_PROBE = {"depth": 0, "cache": {}}
_FRAME_WARN = re.compile(r"frame (cuts|ends)|under the safe box|clear of .* head")
PROBE_CACHE_MAX = 64


def _dry_run(sub, root, idx):
    """(telemetry, direction settings) of a dry run of shots idx of episode `sub` (engine/direction_check
    .dry_telemetry), leaving the process's render context as it was."""
    from . import compat, locations, direction_check as dc
    saved = (dict(locations._CTX), compat._CUR[0])       # a check leaves the process's render context as it was
    _PROBE["depth"] += 1
    try:
        tel = dc.dry_telemetry({k: v for k, v in sub.items() if k != "_probe"}, root, only=set(idx))
    finally:
        _PROBE["depth"] -= 1
        locations._CTX.clear()
        locations._CTX.update(saved[0])
        compat._CUR[0] = saved[1]
    try:
        preset = presets_mod.load_preset(sub.get("genre", "comedy"), root)
    except Exception:
        preset = {}
    return tel, dc.direction_settings(preset)


def _placed_shots(raw):
    """Indexes of the shots that set an item on the location (`props: [{name: <item>, surface: ...}]` or
    `bg: {place: [...]}`)."""
    out = []
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            continue
        hs = [s] + [ph for ph in s.get("phases") or [] if isinstance(ph, dict)]
        if any(isinstance(p, dict) and p.get("surface") and p.get("name") not in props_mod.NAMES
               and items_mod.resolve(p.get("name"))[0] is not None
               for h in hs for p in (h.get("props") if isinstance(h.get("props"), list) else [])) or \
                any(isinstance(h.get("bg"), dict) and h["bg"].get("place") for h in hs):
            out.append(i)
    return out


def _placed_warns(data, root, warns):
    """Props stage: an item a shot sets on the location (the bell on the counter) that the framed shot does not
    show (off the frame, behind the blurred foreground or a face, on most of its frames). The camera cheats the set
    to show it (engine/framing.frame_placed), but not under a figure whose feet are in the frame (a full / wide at
    a high or low angle), nor past its limits: the shots are framed in a dry run exactly as the render frames them,
    so the warning comes when, and only when, the direction check's layers item would report the item."""
    if _PROBE["depth"] or not _is_v2(data):
        return
    raw = data.get("shots") or []
    idx = _placed_shots(raw)
    if not idx:
        return
    sub = {k: copy.deepcopy(v) for k, v in data.items() if k != "shots" and not str(k).startswith("_")}
    if data.get("_dir"):
        sub["_dir"] = data["_dir"]
    sub["shots"] = copy.deepcopy(raw)
    sub["_probe"] = ["placed"] + sorted(idx)
    key = json.dumps(sub, sort_keys=True, default=str) + "|" + str(root)
    lost = _PROBE["cache"].get(key)
    if lost is None:
        from . import direction_check as dc
        try:
            tel, _ds = _dry_run(sub, root, idx)
        except Exception:      # a check must never break loading (the render's direction check still reports it)
            return
        seen = {}
        for fr in tel["frames"]:
            for o in fr.get("objs") or ():
                if o.get("kind") == "placed":
                    seen.setdefault((fr["s"], o["id"], o.get("on")), []).append(
                        float(o.get("seen", 1.0)) >= dc.PLACED_SEEN)
        lost = sorted(k_ for k_, v in seen.items() if sum(v) < dc.PLACED_FRAMES * len(v))
        if len(_PROBE["cache"]) >= PROBE_CACHE_MAX:
            _PROBE["cache"].pop(next(iter(_PROBE["cache"])))
        _PROBE["cache"][key] = lost
    for i, it, on in lost:
        s = raw[i]
        sz, ang = s.get("size") or "medium", s.get("angle")
        ang = ang.get("type") if isinstance(ang, dict) else ang
        alt = "`size: medium`" if sz in ("wide", "full") else "`size: full`"
        warns.append(f"shot {i + 1} ({s.get('id')}): the {it}{' on the ' + on if on else ''} is not in the picture "
                     f"(at size {sz}{', angle ' + str(ang) if ang else ''} it falls off the frame or behind the "
                     f"foreground): use {alt}" + (" or `angle: eye`" if ang in ("low", "high") else "") +
                     " for this shot")


def _held_probe(data, root, idx, size=None):
    """A dry run (engine/direction_check.dry_telemetry: the scene code, no pixels) of these shots alone, each as
    written (or at `size`) -> {shot index: {(holder, item)}}: the held objects whose key action leaves the safe box
    on more than the direction check allows (check_key_action_safe, the same test). Cached by the shots."""
    from . import direction_check as dc
    # the whole episode is prepared (a shot is framed after its neighbours: a cut between two close-ups of one
    # person, the transitions' timing), only these shots' frames are run
    shots = copy.deepcopy(data["shots"])
    if size:
        for i in idx:
            shots[i]["size"] = size
    sub = {k: copy.deepcopy(v) for k, v in data.items() if k != "shots" and not str(k).startswith("_")}
    if data.get("_dir"):
        sub["_dir"] = data["_dir"]
    sub["shots"] = shots
    sub["_probe"] = sorted(idx)
    key = json.dumps(sub, sort_keys=True, default=str) + "|" + str(root)
    hit = _PROBE["cache"].get(key)
    if hit is not None:
        return hit
    tel, ds = _dry_run(sub, root, idx)
    rep = dc.check_key_action_safe(tel, ds)
    pos = {shots[i]["id"]: i for i in idx}
    out = {}
    for it in rep.get("items") or []:
        who, _, name = str(it.get("what", "")).partition(":")
        if who != "insert" and it.get("shot") in pos:
            out.setdefault(pos[it["shot"]], set()).add((who, name))
    if len(_PROBE["cache"]) >= PROBE_CACHE_MAX:
        _PROBE["cache"].pop(next(iter(_PROBE["cache"])))
    _PROBE["cache"][key] = out
    return out


def _held_fit_warns(data, root, warns):
    """Format 2 (engine_rev 2): a medium or a close-up whose held item the frame cuts (its key action outside the
    safe box: a kid's big head over a tall item, a laptop carried at the belly, a ruler hanging from a close-up's
    fist). The shots are framed in a dry run exactly as the render frames them (_held_probe), so the warning comes
    when, and only when, the direction check's key_action_safe would fail on a held object. It names the closest
    size that shows the item (a close-up is tried as a medium). A floor / hanging item and a raised strike item
    have their own warnings (_floor_item_warns, _raise_fit_warns)."""
    if _PROBE["depth"]:
        return
    raw = data.get("shots") or []
    idx = [i for i, s in enumerate(raw) if isinstance(s, dict) and s.get("size") in ("medium", "close-up")
           and isinstance(s.get("cast"), list)
           and any(isinstance(e, dict) and e.get("held") for e in s["cast"])]
    if not idx:
        return
    try:
        bad = _held_probe(data, root, idx)
        cu = [i for i in bad if raw[i].get("size") == "close-up"]
        med = _held_probe(data, root, cu, "medium") if cu else {}
    except Exception:          # the analytic fallback (a check must never break loading)
        for i in idx:
            s = raw[i]
            for e in s["cast"]:
                if isinstance(e, dict) and e.get("held") and e.get("who") and e.get("gesture") != "fist":
                    _size_fit_warns(e, f"shot {i + 1} ({s.get('id')}), cast '{e['who']}'", data, root,
                                    s["size"], warns)
        return
    for i in sorted(bad):
        s = raw[i]
        for who, it in sorted(bad[i]):
            cw = f"shot {i + 1} ({s.get('id')}), cast '{who}'"
            if any(w.startswith(cw) and re.search(rf"\b{re.escape(it)}\b", w) and _FRAME_WARN.search(w)
                   for w in warns):
                continue                        # (said already: a floor / hanging item, a raised strike item)
            if s["size"] == "medium":
                warns.append(_fit_msg(cw, who, it, "medium", "`size: full` or `size: wide`"))
            else:
                alt = "`size: full` or `size: wide`" if (who, it) in med.get(i, ()) else "`size: medium`"
                warns.append(_fit_msg(cw, who, it, "close-up", alt))

def _check_held_screen(cw, item, spec, data, errs, warns, size):
    """Stage 0d: `held: {item: phone, screen: {...}}` (engine/screens.py)."""
    from . import screens
    if not _is_v2(data):
        errs.append(f"{cw}: a phone screen needs format 2")
        return
    if item != "phone":
        warns.append(f"{cw}: only a phone shows a screen (held '{item}': screen ignored)")
        return
    screens.check_spec(f"{cw}, held screen", spec, set(data.get("characters") or []), errs, warns, "held")
    if size in ("wide", "full", "medium", "two-shot"):
        warns.append(f"{cw}: the phone's text reads as bars at size {size} (symbols only); show it readable with "
                     f"size: insert + focus: {{who, part: item}}, or a POV phone (size: pov, pov: {{mask: phone, "
                     f"screen: ...}})")


def _check_contacts(data, errs, warns):
    """Stage 0d: `contacts:` how phones name people in this reel {id: name | {hinglish, hindi, english}, _by: {owner:
    {id: name}}} (default: the character's yaml name)."""
    con = data.get("contacts")
    if con is None:
        return
    if not isinstance(con, dict):
        errs.append("episode: contacts must be a mapping {id: name | {hinglish, hindi, english}}")
        return
    chars = set(data.get("characters") or [])

    def one(where, v):
        if isinstance(v, dict):
            bad = [k for k in v if k not in ("hinglish", "hindi", "english", "en", "hi")]
            if bad:
                warns.append(f"{where}: language keys are hinglish, hindi, english ('{bad[0]}' ignored)")
        elif not isinstance(v, (str, int, float)):
            errs.append(f"{where}: a contact name is a text or {{hinglish, hindi, english}}")
    for k, v in con.items():
        if k == "_by":
            if not isinstance(v, dict):
                errs.append("episode: contacts _by must be {owner id: {id: name}}")
                continue
            for ow, m in v.items():
                if ow not in chars:
                    warns.append(f"episode: contacts _by '{ow}' is not in the episode's characters")
                if not isinstance(m, dict):
                    errs.append(f"episode: contacts _by {ow} must be {{id: name}}")
                    continue
                for kk, vv in m.items():
                    one(f"episode: contacts _by {ow} {kk}", vv)
            continue
        one(f"episode: contacts {k}", v)


def _check_bg_screens(where, bg, data, errs, warns):
    """Stage 0d: `bg: {photo: [ids]}` (a family photo in the location's frame pieces) and `bg: {tv: <screen>}`."""
    from . import screens
    if not isinstance(bg, dict):
        return
    chars = set(data.get("characters") or [])
    ph = bg.get("photo")
    if ph is not None:
        vals = [ph] if not isinstance(ph, dict) or "of" in ph else list(ph.values())
        for v in vals:
            ids_ = v.get("of") if isinstance(v, dict) else v
            ids_ = [ids_] if isinstance(ids_, str) else ids_
            if not isinstance(ids_, list) or not ids_:
                errs.append(f"{where}: bg photo needs a cast id or a list of 1-4 ids")
                continue
            if len(ids_) > 4:
                warns.append(f"{where}: bg photo shows at most 4 characters (the first 4 are drawn)")
            for x in ids_:
                if x not in chars:
                    warns.append(f"{where}: bg photo '{x}' is not in the episode's characters (no face drawn)"
                                 + screens.did_you_mean(x, chars))
    tv = bg.get("tv")
    if tv is not None:
        if isinstance(tv, (list, str)) and not (isinstance(tv, str) and screens.resolve_id(tv)[1] in ("exact",
                                                                                                       "alias")):
            tv = {"screen": "portrait", "of": tv if isinstance(tv, list) else [tv]}
        specs = [tv] if screens.spec_id(tv) is not None else (list(tv.values()) if isinstance(tv, dict) else [])
        for sp in specs:
            screens.check_spec(f"{where}, bg tv", sp, chars, errs, warns, "tv")


def _check_cast(where, cast, data, root, errs, warns, char_ok, size=None):
    MOODS, GESTURES = _vocab(data)
    for j, e in enumerate(cast):
        cw = f"{where}, cast {j + 1}"
        if not isinstance(e, dict) or not e.get("who"):
            errs.append(f"{cw}: each cast entry needs 'who' (a character id)")
            continue
        who = e["who"]
        cw = f"{where}, cast '{who}'"
        if not char_ok(who):
            errs.append(f"{cw}: unknown character '{who}'. Add characters/{who}.yaml or pick one of: "
                        f"{', '.join(chars_mod.list_characters(root))}")
        for k in e:
            if k not in CAST_KEYS:
                warns.append(f"{cw}: unknown key '{k}' (ignored)")
        mood = e.get("mood", "idle")
        if isinstance(mood, list):
            for kf in mood:
                if not isinstance(kf, dict) or kf.get("mood") not in MOODS:
                    errs.append(f"{cw}: mood keyframes need {{t, mood}} with mood in: {', '.join(MOODS)}")
                    break
                if not valid_tspec(kf.get("t", 0)):
                    errs.append(f"{cw}: bad keyframe time {kf.get('t')!r}")
                if kf.get("gesture") is not None and kf["gesture"] not in GESTURES:
                    errs.append(f"{cw}: unknown keyframe gesture {_allowed(kf['gesture'], GESTURES)}")
        elif mood not in MOODS:
            errs.append(f"{cw}: unknown mood {_allowed(mood, MOODS)}")
        g = e.get("gesture", "none")
        if g not in GESTURES:
            errs.append(f"{cw}: unknown gesture {_allowed(g, GESTURES)}")
        if "do" in e:
            from . import clips as clips_mod     # Stage 0b action clips: `do: [{clip, at, dur}]`
            clips_mod.check_cast(cw, e, None, errs, warns)
        for k in ("ground", "crouch", "weight"):
            if k in e and not is_anim(e[k]):
                errs.append(f"{cw}: '{k}' must be a number or an animation mapping")
        for k in ("safe", "floor", "shadow", "back"):
            if k in e and not isinstance(e[k], bool):
                errs.append(f"{cw}: '{k}' must be true or false")
        if "marks" in e:
            from . import marks as marks_mod     # Stage 0c face-mark switch: any mark on any mood
            marks_mod.check(cw, e["marks"], errs, warns)
        held = e.get("held")
        sides = items_mod.held_sides(held)
        for hn, hprm in items_mod.held_params(held).items():
            hi = items_mod.resolve_use(hn, items_mod.held_all())[0]
            sp = items_mod.state_problem(hi, hprm) if hi else None
            if sp:
                warns.append(f"{cw}: held {sp}")
            if isinstance(hprm, dict) and hprm.get("screen") is not None:
                _check_held_screen(cw, hi, hprm["screen"], data, errs, warns, None if e.get("gesture") == "phone"
                                   else size)
        if sides is not None:
            # one item per hand: {right: cup, left: phone} or {item: bottle, hand: left} (format 2)
            if not _is_v2(data):
                errs.append(f"{cw}: 'held' with a hand ({{right: .., left: ..}}) needs format 2")
            for hk, hv in sides.items():
                hand_ = "right" if hk == "R" else "left"
                ni, how = items_mod.resolve_use(hv, items_mod.held_all())
                if ni is None:
                    warns.append(f"{cw}: unknown held item '{hv}' in the {hand_} hand (not drawn; held items: "
                                 f"{', '.join(items_mod.held_all())}){items_mod.suggest(hv, items_mod.held_all())}")
                elif how == "nearest":
                    warns.append(f"{cw}: held item '{hv}' in the {hand_} hand read as '{ni}'")
            held = None
        elif isinstance(held, dict):
            held = held.get("item", "scroll")
            if not _is_v2(data):
                errs.append(f"{cw}: a 'held' mapping (scroll text) needs format 2")
        if held in V2_HELD_ITEMS and _is_v2(data):
            held = None
        elif isinstance(held, str) and _is_v2(data) and held not in HELD_ITEMS and items_mod.get(held) is not None \
                and items_mod.get(held)["holdable"]:
            held = None                       # an alias of a registry item (mobile -> phone)
        if _is_v2(data):
            _held_gesture_warns(e, cw, warns)
            if size == "close-up" and e.get("gesture") == "fist":
                _raise_fit_warns(e, cw, data, root, warns)
            if size and size not in items_mod.FLOOR_SIZES:
                _floor_item_warns(e, cw, size, warns)
            if size == "close-up" and items_mod.held_sides(e.get("held")) is not None:
                from . import compat
                if compat.rev(data) >= 2:       # (engine_rev 1 reels keep the old framing)
                    _pair_close_warns(e, cw, data, root, warns)
        if "wear" in e:
            if not _is_v2(data):
                errs.append(f"{cw}: 'wear' needs format 2")
            elif not isinstance(e["wear"], (str, list)):
                errs.append(f"{cw}: 'wear' must be an item name or a list ([headphones, {{item: cap, color: 2255aa}}])")
            else:
                worn_ok = set(items_mod.worn_ids())
                seen_at = {}
                for nm, prm in items_mod.parse_wear(e["wear"]):
                    wi, how = items_mod.resolve_use(nm, worn_ok)
                    if wi is None:
                        warns.append(f"{cw}: unknown worn item '{nm}' (not drawn; worn items: "
                                     f"{', '.join(sorted(worn_ok))}){items_mod.suggest(nm, worn_ok)}")
                        continue
                    if how == "nearest":
                        warns.append(f"{cw}: worn item '{nm}' read as '{wi}'")
                    sp = items_mod.state_problem(wi, prm)
                    if sp:
                        warns.append(f"{cw}: worn {sp}")
                    at = items_mod.get(wi)["attach"]
                    if at == "wrist":
                        at = "wrist-" + str(prm.get("hand", "left")).lower()
                    if at in seen_at and at not in ("neck",):
                        warns.append(f"{cw}: '{wi}' and '{seen_at[at]}' both go on the {at} (both drawn)")
                    seen_at.setdefault(at, wi)
        sc = e.get("scroll")
        if sc is not None:
            if not _is_v2(data):
                errs.append(f"{cw}: 'scroll' needs format 2")
            elif not isinstance(sc, dict):
                errs.append(f"{cw}: 'scroll' must be a mapping {{text, at, dur, reveal, close, every, hold, open}}")
            else:
                for k in sc:
                    if k not in SCROLL_KEYS:
                        warns.append(f"{cw}: unknown scroll key '{k}' (ignored; keys: {', '.join(sorted(SCROLL_KEYS))})")
                tx = sc.get("text")
                if not (isinstance(tx, (str, list)) or (isinstance(tx, dict) and tx)):
                    errs.append(f"{cw}: scroll 'text' must be a line, a list of lines or "
                                f"{{hindi: [...], english: [...]}}")
                for k in ("at", "dur", "close", "every"):
                    if k in sc and not valid_tspec(sc[k]):
                        errs.append(f"{cw}: bad scroll time '{k}': {sc[k]!r}")
                if sc.get("reveal") not in (None, "line", "all"):
                    errs.append(f"{cw}: scroll reveal must be 'line' or 'all'")
                if sc.get("hold") not in (None, "chest", "waist"):
                    errs.append(f"{cw}: scroll hold must be 'chest' or 'waist'")
                if sc.get("open") is not None and not isinstance(sc["open"], bool):
                    errs.append(f"{cw}: scroll open must be true or false (true: already open at the shot start)")
        if e.get("pose") is not None and e["pose"] not in CAST_POSES:
            errs.append(f"{cw}: unknown pose {_allowed(e['pose'], CAST_POSES)}")
        if held is not None and held not in HELD_ITEMS:
            if _is_v2(data):
                from . import locations
                pd = locations.prop_def(held) if isinstance(held, str) else None
                ni, _how = items_mod.resolve_use(held, items_mod.held_all()) if isinstance(held, str) else (None, None)
                if ni is not None and (pd is None or pd.get("held_like") not in HELD_ITEMS):
                    warns.append(f"{cw}: held item '{held}' read as '{ni}'")
                elif pd is None or pd.get("held_like") not in HELD_ITEMS:
                    warns.append(f"{cw}: unknown held item '{held}' (not drawn; held items: "
                                 f"{', '.join(items_mod.held_all())} or a props/<id>.yaml with held_like)"
                                 f"{items_mod.suggest(held, items_mod.held_all())}")
            else:
                errs.append(f"{cw}: unknown held item {_allowed(held, HELD_ITEMS)}")
        if e.get("gesture_side", "right") not in shots_mod.GESTURE_SIDES:
            errs.append(f"{cw}: gesture_side must be left or right")
        lk = e.get("look")
        if lk is not None and not _valid_look(lk):
            errs.append(f"{cw}: bad look {lk!r}. Use one of {', '.join(shots_mod.LOOKS)}, 'auto', 'at:<id>' or [x, y]")
        pos = e.get("position")
        if pos is not None and not (pos in shots_mod.POSITIONS or (isinstance(pos, list) and len(pos) == 2)):
            errs.append(f"{cw}: unknown position {_allowed(pos, list(shots_mod.POSITIONS))}")
        for k in ("x", "y", "scale", "tilt", "opacity"):
            if k in e and not is_anim(e[k]):
                errs.append(f"{cw}: '{k}' must be a number or an animation mapping")
        for k in ("enter", "exit"):
            if k in e and e[k] not in ("left", "right", "top", "bottom"):
                errs.append(f"{cw}: '{k}' must be left, right, top or bottom")
        mv = e.get("move")
        if mv is not None and not (isinstance(mv, dict) and isinstance(mv.get("from"), list) and isinstance(mv.get("to"), list)):
            errs.append(f"{cw}: move needs {{from: [x, y], to: [x, y]}}")
        for k in ("show", "hide"):
            if k in e and not valid_tspec(e[k]):
                errs.append(f"{cw}: bad time for '{k}': {e[k]!r} (use 0.5 for half-way or \"0.8s\")")
        if "walk" in e:
            _check_walk(cw, e["walk"], data, errs, warns)
        if "listen" in e and not isinstance(e["listen"], bool):
            errs.append(f"{cw}: 'listen' must be true or false")


TIME_RANGE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*-\s*(\d+(?:\.\d+)?)\s*s?\s*$")


def parse_time_range(v):
    """Planned shot time `"3.7-5.6"` / `"3.7-5.6s"` -> (3.7, 5.6) or None."""
    m = TIME_RANGE_RE.match(str(v)) if isinstance(v, (str, int, float)) else None
    if not m:
        return None
    a, b = float(m.group(1)), float(m.group(2))
    return (a, b) if b > a else None


def _check_meta(sw, s, warns):
    """S17 metadata keys: beat, time (planned), cut (why the shot is cut), shotlist (the shot-list text memory)."""
    b = s.get("beat")
    if b is not None and b not in BEATS:
        warns.append(f"{sw}: unknown beat {_allowed(b, BEATS)} (ignored)")
    if s.get("time") is not None and parse_time_range(s["time"]) is None:
        warns.append(f"{sw}: time must be a planned range like \"3.7-5.6\" (ignored)")
    if s.get("cut") is not None and not isinstance(s["cut"], str):
        warns.append(f"{sw}: cut must be text (why the shot is cut there; ignored)")
    if s.get("shotlist") is not None and not isinstance(s["shotlist"], dict):
        warns.append(f"{sw}: shotlist must be a mapping (written by the shot-list import; ignored)")


def _check_react(sw, s, data, errs, warns):
    """S10 shot `react:` (format 2): a group reaction, leader first, the others in a wave 3-6 frames apart."""
    rs = s.get("react")
    if isinstance(rs, dict):
        rs = [rs]
    if not isinstance(rs, list):
        errs.append(f"{sw}: react must be a mapping or a list of {{at, mood, who}}")
        return
    if int(data.get("format", 1) or 1) < 2 and data.get("renderer") != "v2":
        warns.append(f"{sw}: react needs format: 2 (ignored by the legacy renderer)")
    MOODS, GESTURES = _vocab(data)
    ids = {c.get("who") for c in (s.get("cast") or []) if isinstance(c, dict)}
    for r in rs:
        if not isinstance(r, dict):
            errs.append(f"{sw}: each react entry must be a mapping {{at, mood, who}}")
            continue
        for k in r:
            if k not in REACT_KEYS:
                warns.append(f"{sw}: react: unknown key '{k}' (ignored)")
        if r.get("mood") not in MOODS:
            errs.append(f"{sw}: react needs a mood: {_allowed(r.get('mood'), MOODS)}")
        if r.get("gesture") is not None and r["gesture"] not in GESTURES:
            errs.append(f"{sw}: react: unknown gesture {_allowed(r['gesture'], GESTURES)}")
        if not valid_tspec(r.get("at", .5)):
            errs.append(f"{sw}: react: bad time {r.get('at')!r}")
        who = r.get("who", "all")
        lst = [] if who in (None, "all") else ([who] if isinstance(who, str) else who)
        if not isinstance(lst, list):
            errs.append(f"{sw}: react who must be 'all', an id or a list of ids")
            lst = []
        ex = r.get("except") or []
        for w in list(lst) + ([ex] if isinstance(ex, str) else list(ex)) + ([r["leader"]] if r.get("leader") else []):
            if w not in ids:
                errs.append(f"{sw}: react: '{w}' is not in the shot's cast")
        gap = r.get("gap")
        if gap is not None:
            ok = (isinstance(gap, int) and not isinstance(gap, bool) and 1 <= gap <= 12) or \
                (isinstance(gap, list) and len(gap) == 2 and all(isinstance(x, int) for x in gap) and
                 1 <= gap[0] <= gap[1] <= 12)
            if not ok:
                errs.append(f"{sw}: react gap must be frames (1-12) or [lo, hi] (the skill's wave: 3-6)")


def _check_walk(cw, w, data, errs, warns):
    """S6 cast `walk:` (format 2)."""
    if not _is_v2(data):
        warns.append(f"{cw}: 'walk' needs format: 2 (ignored)")
        return
    if w is True or w is False or w is None:
        return
    if isinstance(w, str):
        if w not in ("left", "right"):
            errs.append(f"{cw}: walk must be left, right or a mapping {{from, to, start, end, pace, ...}}")
        return
    if not isinstance(w, dict):
        errs.append(f"{cw}: walk must be left, right or a mapping {{from, to, start, end, pace, ...}}")
        return
    for k in w:
        if k not in WALK_KEYS:
            warns.append(f"{cw}: walk: unknown key '{k}' (ignored). Keys: {', '.join(sorted(WALK_KEYS))}")
    for k in ("from", "to"):
        v = w.get(k)
        if v is None:
            continue
        if isinstance(v, bool) or not (isinstance(v, (int, float)) or v in ("off-left", "off-right", "mark")):
            errs.append(f"{cw}: walk {k} must be a design x (number), off-left, off-right or mark")
    for k in ("start", "end", "at"):
        if k in w and not valid_tspec(w[k]):
            errs.append(f"{cw}: walk {k}: bad time {w[k]!r} (use 0.5 for half-way or \"0.8s\")")
    if "dir" in w and w["dir"] not in ("left", "right"):
        errs.append(f"{cw}: walk dir must be left or right")
    if "dir" in w and ("from" in w or "to" in w):
        warns.append(f"{cw}: walk dir is for a walk through the shot; with from/to it is ignored")
    for k, lo, hi in (("pace", .3, 2.5), ("facing", .2, 1.0), ("phase", 0.0, 1.0)):
        if k in w and (isinstance(w[k], bool) or not isinstance(w[k], (int, float)) or not lo <= w[k] <= hi):
            errs.append(f"{cw}: walk {k} must be a number {lo:g}..{hi:g}")
    if "lead" in w and w["lead"] not in ("R", "L"):
        errs.append(f"{cw}: walk lead must be R or L")
    if "steps" in w and (isinstance(w["steps"], bool) or not isinstance(w["steps"], int) or not 1 <= w["steps"] <= 40):
        errs.append(f"{cw}: walk steps must be a whole number 1..40")


def _check_track(where, s, data, errs, warns):
    """S6 `camera: {move: track, who: id}` (format 2): the camera follows a walker."""
    if not _is_v2(data):
        errs.append(f"{where}: camera track needs format: 2")
        return
    cam = s.get("camera") if isinstance(s.get("camera"), dict) else {}
    walkers = [c.get("who") for c in s.get("cast") or [] if isinstance(c, dict) and c.get("walk") not in (None, False)]
    who = cam.get("who")
    if who is not None and who not in {c.get("who") for c in s.get("cast") or [] if isinstance(c, dict)}:
        errs.append(f"{where}: camera track who '{who}' is not in the shot's cast")
    elif not walkers:
        warns.append(f"{where}: camera track, but nobody in the cast walks (the camera stays still)")
    elif who is not None and who not in walkers:
        warns.append(f"{where}: camera track follows '{who}', who does not walk (the camera stays still)")
    if cam.get("amount") is not None:
        warns.append(f"{where}: camera track has no amount (ignored)")


def _valid_look(lk):
    if isinstance(lk, str):
        return lk in shots_mod.LOOKS or lk == "auto" or lk.startswith("at:")
    if isinstance(lk, dict):
        return "at" in lk
    if isinstance(lk, list):
        if len(lk) == 2 and all(is_anim(v) for v in lk):
            return True
        return all(isinstance(k, dict) and "look" in k and _valid_look(k["look"]) for k in lk)
    return False


def _check_location(where, name, data, errs, warns):
    """G9: format 2 draws locations/<id>.yaml sets; an unknown id is a warning (the fallback is drawn), never an
    error. Format 1 keeps the strict legacy list."""
    if _is_v2(data):
        from . import locations
        locations.episode_dir(data.get("_dir"))
        if locations.has(name):
            return
        warns.append(f"{where}: unknown location '{name}': drawn as the preset's default location "
                     f"(add locations/{locations.canon(name)}.yaml or pick one of: "
                     f"{', '.join(locations.list_locations())})")
        return
    errs.append(f"{where}: unknown background {_allowed(name, backgrounds.NAMES)}")


def _check_place_surface(where, loc, recs, warns, key="surface"):
    """Format 2: an item set on a surface piece the shot's location does not have (or has off the frame) is said,
    never dropped silently (engine/locations.surface_problem; the renderer uses the same choice)."""
    from . import locations
    if not isinstance(loc, str) or not locations.has(loc):
        return
    for r in recs:
        sf = r.get(key) or r.get("on") or r.get(True) if isinstance(r, dict) else None
        nm = (r.get("name") or r.get("item")) if isinstance(r, dict) else None
        if sf and nm:
            pr = locations.surface_problem(loc, sf, str(nm))
            if pr:
                warns.append(f"{where}: {pr}")


def _check_props(where, plist, errs, warns, key="props", v2=False, loc=None):
    allowed = props_mod.NAMES if key == "props" else shots_mod.EFFECTS
    for p in plist:
        n = p.get("name")
        if n not in allowed:
            if v2 and key == "props":
                from . import locations
                ni, how = items_mod.resolve(n) if isinstance(n, str) else (None, None)
                if ni is not None and locations.prop_def(n) is None:
                    if how == "nearest":
                        warns.append(f"{where}: prop '{n}' read as the item '{ni}'")
                    if p.get("surface"):
                        _check_place_surface(where, loc, [dict(p, name=ni)], warns)
                elif locations.prop_def(n) is None:
                    warns.append(f"{where}: unknown prop '{n}' (not drawn; add props/{n}.yaml or pick one of: "
                                 f"{', '.join(allowed)})")
                continue
            errs.append(f"{where}: unknown {key[:-1]} {_allowed(n, allowed)}")
        for k in ("start", "end"):
            if k in p and not valid_tspec(p[k]):
                errs.append(f"{where}: {key[:-1]} '{n}': bad time for '{k}': {p[k]!r}")


def _check_craft(data, preset, genre, errs, warns):
    """S1: `craft_version` (the single opt-in key for every improvement) and the genre preset's craft numbers."""
    if "craft_version" in data:
        v = data["craft_version"]
        if isinstance(v, bool) or not isinstance(v, int) or v not in presets_mod.CRAFT_VERSIONS:
            errs.append(f"episode: craft_version {_allowed(v, [str(x) for x in presets_mod.CRAFT_VERSIONS])} "
                        f"(1 = the look every reel had before the improvements, 2 = improvements on)")
    if preset is None or not presets_mod.craft_on(data):
        return
    for e in presets_mod.check_craft(preset):
        warns.append(f"episode: presets/{genre}.yaml {e} (the default is used)")
    cam = (preset.get("hook") or {}).get("camera") if isinstance(preset.get("hook"), dict) else None
    if cam is not None and cam not in ("static",) + tuple(camera_mod.V2_CAMERAS) + tuple(camera_mod.ZOOM_MOVES):
        warns.append(f"episode: presets/{genre}.yaml hook.camera {_allowed(cam, camera_mod.V2_CAMERAS)}")


def check_episode(data, root=ROOT, probe=True):
    """-> (errors, warnings). Errors name the shot index/id and field.

    probe: format 2 (engine_rev 2), the held-item fit warnings (_held_fit_warns: the medium and close-up shots
    with a held item are framed in a dry run, as the direction check frames them). Loading an episode to render it
    (load_episode, validate_episode) skips it."""
    errs, warns = [], []
    if not isinstance(data, dict):
        return ["episode must be a mapping"], []
    for k in data:
        if k not in EPISODE_KEYS and not str(k).startswith("_"):
            near = difflib.get_close_matches(str(k), sorted(EPISODE_KEYS), 1, .75)
            warns.append(f"episode: unknown key '{k}' (ignored)" + (f"; did you mean '{near[0]}'?" if near else ""))
    errs += output_mod.validate(data)
    from . import compat
    compat.check(data, errs, warns)          # engine_rev: 1 | 2
    eid = data.get("id")
    if eid is not None and not SLUG_RE.match(str(eid)):
        errs.append(f"episode: id '{eid}' must be a slug (a-z, 0-9, _ or -)")
    genre = data.get("genre", "comedy")
    genres = presets_mod.list_presets(root)
    preset = None
    if genre not in genres:
        errs.append(f"episode: unknown genre {_allowed(genre, genres)}")
    else:
        try:
            preset = presets_mod.load_preset(genre, root)
        except Exception as e:
            errs.append(f"episode: preset '{genre}' cannot be loaded: {e}")
    lang = data.get("language", "hinglish")
    if lang not in LANGUAGES:
        errs.append(f"episode: unknown language {_allowed(lang, LANGUAGES)}")
    _check_contacts(data, errs, warns)
    if "loop" in data and not isinstance(data["loop"], bool) and data["loop"] != "sentence":
        warns.append("episode: loop must be true, false or sentence (ignored)")
    elif data.get("loop") in (True, "sentence"):
        # S7: a loop ends on frame 1's picture; an ending on black never matches it
        end = data.get("end")
        if end == "fade-black" or (isinstance(end, dict) and end.get("type") == "fade-black"):
            warns.append("episode: loop with end: fade-black cannot match frame 1 (drop one of them)")
    _check_craft(data, preset, genre, errs, warns)
    from . import hook as hook_mod          # B2: the episode's hook block (text card, style, cold open)
    hook_mod.check_block(data, data.get("shots") if isinstance(data.get("shots"), list) else [], errs, warns,
                         _is_v2(data), presets_mod.craft_on(data))
    if "captions" in data and not isinstance(data["captions"], bool):
        errs.append("episode: captions must be true or false")
    if data.get("end") is not None:
        if not _is_v2(data):
            errs.append("episode: end needs format: 2")
        elif transitions_mod.type_of(data["end"]) not in ("cut", "fade-black"):
            errs.append("episode: end must be cut or fade-black")
    from . import sound as sound_mod       # G11 episode `sound:` (stems, snap, climax, levels)
    sound_mod.check_episode(data, _is_v2(data), errs, warns)
    m = data.get("music")
    if m is not None and not isinstance(m, (bool, str, dict)):
        errs.append("episode: music must be false, a file path (music/bed.mp3) or a mapping of music settings")
    if isinstance(m, dict) and m.get("instrument", "pluck") not in audio_mod.INSTRUMENTS:
        errs.append(f"episode: music.instrument {_allowed(m.get('instrument'), audio_mod.INSTRUMENTS)}")
    cdefs = data.get("character_defs") or {}
    if not isinstance(cdefs, dict):
        errs.append("episode: character_defs must be a mapping of id -> character")
        cdefs = {}
    for cid, cd in cdefs.items():
        if isinstance(cd, dict):
            errs += chars_mod.validate_character({"id": cid, **cd})
    raw = data.get("shots")
    if not isinstance(raw, list) or not raw:
        errs.append("episode: 'shots' must be a non-empty list")
        return errs, warns
    for i, s in enumerate(raw):
        if not isinstance(s, dict):
            errs.append(f"shot {i + 1}: must be a mapping")
        else:
            for k in s:
                if k not in SHOT_KEYS and not str(k).startswith("_"):
                    warns.append(f"shot {i + 1} ({s.get('id', '?')}): unknown key '{k}' (ignored)")
            ps = s.get("pass")
            if ps is not None:
                sw = f"shot {i + 1} ({s.get('id', '?')})"
                if not isinstance(ps, dict) or not ps.get("from") or not ps.get("to"):
                    errs.append(f"{sw}: pass needs {{item, from, to, at, dur}} (from/to = character ids in the cast)")
                else:
                    ids = {c.get("who") for c in (s.get("cast") or []) if isinstance(c, dict)}
                    for key in ("from", "to"):
                        if ps[key] not in ids:
                            errs.append(f"{sw}: pass {key} '{ps[key]}' is not in the shot's cast")
                    if ps.get("item", "phone") not in HELD_ITEMS:
                        errs.append(f"{sw}: pass item {_allowed(ps.get('item'), HELD_ITEMS)}")
                    if not valid_tspec(ps.get("at", .35)):
                        errs.append(f"{sw}: bad pass time {ps.get('at')!r}")
            if s.get("react") is not None:
                _check_react(f"shot {i + 1} ({s.get('id', '?')})", s, data, errs, warns)
            _check_meta(f"shot {i + 1} ({s.get('id', '?')})", s, warns)
            if s.get("action") is not None:
                # S8/S9 contact verbs (engine/contact.py): give, handshake, hug, sit, stand
                from . import contact
                sw = f"shot {i + 1} ({s.get('id', '?')})"
                ids = {c.get("who") for c in (s.get("cast") or []) if isinstance(c, dict)}
                errs += contact.check_shot(s, ids, sw)
                if int(data.get("format", 1) or 1) < 2 and data.get("renderer") != "v2":
                    warns.append(f"{sw}: action needs format: 2 (ignored by the legacy renderer)")
    sfx_names = set((preset or {}).get("sfx", {}).keys())
    cache = {}

    def char_ok(cid):
        if cid not in cache:
            cache[cid] = _char_exists(cid, data, root)
        return cache[cid]

    seen = set()
    for i, s in enumerate(normalize_shots(data, preset or presets_mod.DEFAULT_PRESET)):
        where = f"shot {i + 1} ({s['id']})"
        sid = s["id"]
        if sid in seen:
            errs.append(f"{where}: duplicate id '{sid}'")
        seen.add(sid)
        spk = s.get("speaker")
        if spk:
            if not LINE_RE.match(sid):
                errs.append(f"{where}: spoken line id must look like 01_{spk} (pattern ^\\d{{2,3}}_[a-z0-9_]+$)")
            elif sid.split("_", 1)[1] != spk:
                errs.append(f"{where}: id suffix '{sid.split('_', 1)[1]}' must equal the speaker id '{spk}' "
                            f"(rename the line to {sid.split('_', 1)[0]}_{spk})")
            if not char_ok(spk):
                errs.append(f"{where}: unknown speaker '{spk}'. Add characters/{spk}.yaml or pick one of: "
                            f"{', '.join(chars_mod.list_characters(root))}")
            if not s["dialogue"].strip():
                warns.append(f"{where}: spoken line has no dialogue text")
            if s.get("style") not in STYLES:
                errs.append(f"{where}: unknown style {_allowed(s.get('style'), STYLES)}")
        elif not re.match(r"^[a-z0-9][a-z0-9_-]{0,60}$", sid):
            errs.append(f"{where}: id must use a-z, 0-9, _ or -")
        if not spk and s.get("style") not in (None, ""):
            warns.append(f"{where}: style on a silent shot (ignored)")
        st = s.get("type")
        if st not in shots_mod.SHOT_TYPES:
            errs.append(f"{where}: unknown type {_allowed(st, shots_mod.SHOT_TYPES)}")
        bgn = s.get("background")
        if bgn not in backgrounds.NAMES:
            _check_location(where, bgn, data, errs, warns)
        cam = s.get("camera")
        mv = cam.get("move") if isinstance(cam, dict) else cam
        if mv == "track":
            _check_track(where, s, data, errs, warns)
        elif mv not in shots_mod.CAMERAS:
            errs.append(f"{where}: unknown camera {_allowed(mv, shots_mod.CAMERAS + ['track (format 2)'])}")
        elif mv in camera_mod.V2_CAMERAS and not _is_v2(data):
            errs.append(f"{where}: camera {mv} needs format: 2")
        if _is_v2(data):
            if isinstance(cam, dict):
                e2, w2 = camera_mod.warnings(where, cam)
                errs += e2; warns += w2
            if s.get("zoom_punch") is True and mv not in (None, "static", "whip-pan", "track"):
                warns.append(f"{where}: zoom_punch: true and camera {mv} are two main moves (skill §5: one main "
                             f"move per shot)")
            tr = transitions_mod.type_of(s.get("transition"))
            if mv == "whip-pan" and tr not in (None, "cut", "whoosh-cut", "whip-pan"):
                warns.append(f"{where}: camera whip-pan is a whip-pan transition into the shot; transition {tr} "
                             f"wins")
        transitions_mod.check(where, s.get("transition"), _is_v2(data), errs, warns)
        for k in ("min_seconds", "lead_in", "tail"):
            if k in s and (isinstance(s[k], bool) or not isinstance(s[k], (int, float)) or s[k] < 0):
                errs.append(f"{where}: {k} must be a number >= 0 (seconds)")
        if isinstance(s.get("min_seconds"), (int, float)) and s["min_seconds"] > 30:
            errs.append(f"{where}: min_seconds {s['min_seconds']} is too long (max 30)")
        _check_cast(where, s["cast"], data, root, errs, warns, char_ok, s.get("size"))
        _check_framing(where, s, data, root, errs, warns, char_ok)
        sloc = s.get("background") or s.get("location")
        _check_props(where, s["props"], errs, warns, "props", v2=_is_v2(data), loc=sloc)
        _check_props(where, s["effects"], errs, warns, "effects")
        if _is_v2(data) and isinstance(s.get("bg"), dict) and isinstance(s["bg"].get("place"), list):
            _check_place_surface(where, sloc, s["bg"]["place"], warns)
        if _is_v2(data) and isinstance(s.get("bg"), dict) and (s["bg"].get("photo") is not None
                                                               or s["bg"].get("tv") is not None):
            _check_bg_screens(where, s["bg"], data, errs, warns)
        for j, ph in enumerate(s["phases"]):
            pw = f"{where}, phase {j + 1}"
            for k in ph:
                if k not in PHASE_KEYS:
                    warns.append(f"{pw}: unknown key '{k}' (ignored)")
            if "start" in ph and not valid_tspec(ph["start"]):
                errs.append(f"{pw}: bad start {ph['start']!r}")
            if "background" in ph and ph["background"] not in backgrounds.NAMES:
                _check_location(pw, ph["background"], data, errs, warns)
            if "cast" in ph:
                _check_cast(pw, ph["cast"], data, root, errs, warns, char_ok)
            if "props" in ph:
                _check_props(pw, ph["props"], errs, warns, "props", v2=_is_v2(data),
                             loc=ph.get("background") or ph.get("location") or sloc)
            if "effects" in ph:
                _check_props(pw, ph["effects"], errs, warns, "effects")
        for x in s["sfx"]:
            n = x.get("name")
            if x.get("sound") is not None:
                n = x.get("sound")
                _check_sfx_sound(where, x, root, errs, warns)
            elif x.get("file"):
                p = Path(str(x["file"]))
                if p.is_absolute() or ".." in p.parts:
                    errs.append(f"{where}: sfx file '{x['file']}' must be a relative path like sfx/boom.wav")
            elif n not in sfx_names and n not in audio_mod.SFX_TYPES and x.get("type") not in audio_mod.SFX_TYPES:
                if isinstance(n, str) and _my_sound(n, root) is not None:
                    warns.append(f"{where}: sfx '{n}' is a My sounds id: write it as `sound: {n}`")
                else:
                    errs.append(f"{where}: unknown sfx {_allowed(n, sorted(sfx_names) + audio_mod.SFX_TYPES)}")
            if "gain_db" in x:
                g = x["gain_db"]
                if isinstance(g, bool) or not isinstance(g, (int, float)) or not -40 <= g <= 20:
                    errs.append(f"{where}: sfx '{n}': gain_db must be a number of dB in -40..20")
                elif not -24 <= g <= 12:
                    warns.append(f"{where}: sfx '{n}': gain_db {g} is outside the usual -24..+12 dB")
            if "at" in x and not valid_tspec(x["at"]):
                errs.append(f"{where}: sfx '{n}': bad time {x['at']!r} (seconds, negative = from the end)")
            for k in x:
                if k not in SFX_KEYS:
                    warns.append(f"{where}: sfx '{n}': unknown key '{k}' (ignored)")
            if x.get("snap") not in (None, False, "beat"):
                errs.append(f"{where}: sfx '{n}': snap must be beat (or false)")
        for b in s["beep"]:
            if "word" in b:
                if not spk:
                    errs.append(f"{where}: beep on a silent shot")
                elif str(b["word"]).lower() not in s["dialogue"].lower():
                    warns.append(f"{where}: beep word '{b['word']}' is not in the dialogue (it will be skipped)")
            elif "start" in b and "end" in b:
                if not all(isinstance(b[k], (int, float)) and not isinstance(b[k], bool) for k in ("start", "end")) \
                        or b["end"] <= b["start"] or b["start"] < 0:
                    errs.append(f"{where}: beep needs 0 <= start < end (seconds from the first voiced sound)")
            else:
                errs.append(f"{where}: beep entries need {{word: ...}} or {{start: s, end: s}}")
        if not isinstance(s.get("music", True), bool):
            errs.append(f"{where}: music must be true or false")
        if any(s.get(k_) is not None for k_ in ("fx", "physics", "insert")):
            from . import extras          # G12: FX accents, physics bake, data inserts (format 2)
            extras.check_shot(where, s, _is_v2(data), errs, warns)
        if s.get("sound") is not None:       # G11 shot `sound:` (ambience, climax, snap, events)
            from . import sound as sound_mod
            sound_mod.check_shot(where, s.get("sound"), _is_v2(data), errs, warns)
        if "cross" in s:
            if not isinstance(s["cross"], bool):
                errs.append(f"{where}: cross must be true or false")
            elif not _is_v2(data):
                warns.append(f"{where}: 'cross' needs format: 2 (ignored)")
    if not errs and _is_v2(data):
        # S7 180-degree rule: explicit positions that swap two characters' sides inside a scene
        try:
            from . import eyeline
            ey = eyeline.annotate({"shots": [s_ for s_ in raw if isinstance(s_, dict)]})
            for inf in ey["shots"]:
                warns.extend(inf["warn"])
        except Exception:       # pragma: no cover - a check must never break loading
            pass
    if probe and not errs and _is_v2(data) and compat.rev(data) >= 2:
        _held_fit_warns(data, root, warns)
    if probe and not errs and _is_v2(data):
        _placed_warns(data, root, warns)
    return errs, warns


def _check_framing(where, s, data, root, errs, warns, char_ok):
    """S5 shot grammar keys (format 2): size, angle, focus, pov, split, over."""
    from . import framing
    present = [k for k in V2_SHOT_KEYS if k in s and s[k] is not None]
    if not present:
        return
    if not _is_v2(data):
        for k in present:
            warns.append(f"{where}: '{k}' needs format: 2 (ignored)")
        return
    size = s.get("size")
    if size is not None and size not in framing.SIZES:
        errs.append(f"{where}: unknown size {_allowed(size, framing.SIZES)}")
    ang = s.get("angle")
    if ang is not None:
        a = ang.get("type", "eye") if isinstance(ang, dict) else ang
        if a not in framing.ANGLES:
            errs.append(f"{where}: unknown angle {_allowed(a, framing.ANGLES)}")
        if isinstance(ang, dict):
            for k in ("roll", "keystone", "height"):
                if k in ang and (isinstance(ang[k], bool) or not isinstance(ang[k], (int, float))):
                    errs.append(f"{where}: angle {k} must be a number")
            if "roll" in ang and a == "dutch" and isinstance(ang["roll"], (int, float)) and \
                    not framing.DUTCH_RANGE[0] <= abs(ang["roll"]) <= framing.DUTCH_RANGE[1]:
                warns.append(f"{where}: dutch roll {ang['roll']} is outside {framing.DUTCH_RANGE[0]:g}-"
                             f"{framing.DUTCH_RANGE[1]:g} degrees (skill: tilted = something is wrong, keep it subtle)")
            for k in ang:
                if k not in ("type", "roll", "keystone", "height"):
                    warns.append(f"{where}: angle: unknown key '{k}' (ignored)")
        elif not isinstance(ang, str):
            errs.append(f"{where}: angle must be a name or {{type, roll, keystone, height}}")
    cam = s.get("camera")
    if isinstance(cam, dict) and cam.get("lens") is not None and cam["lens"] not in framing.LENSES:
        errs.append(f"{where}: camera lens {_allowed(cam['lens'], framing.LENSES)}")
    ids = {c.get("who") for c in s.get("cast") or [] if isinstance(c, dict)}
    f = s.get("focus")
    if f is not None:
        if isinstance(f, str):
            ok = f in ids or f in framing.PARTS or any(f in v for v in bg2_details().values())
            if not ok and size != "split":
                errs.append(f"{where}: focus '{f}' is not in the cast, a part ({', '.join(framing.PARTS)}) or a "
                            f"location detail ({', '.join(sorted({k for v in bg2_details().values() for k in v}))})")
        elif isinstance(f, list):
            for w in f:
                if w not in ids:
                    errs.append(f"{where}: focus '{w}' is not in the shot's cast")
        elif isinstance(f, dict):
            if f.get("who") is not None and f["who"] not in ids:
                errs.append(f"{where}: focus who '{f['who']}' is not in the shot's cast")
            if f.get("part") is not None and f["part"] not in framing.PARTS:
                errs.append(f"{where}: focus part {_allowed(f['part'], framing.PARTS)}")
            if f.get("part") == "item" and f.get("who") is not None and not any(
                    isinstance(c, dict) and c.get("who") == f["who"] and (c.get("held") or c.get("scroll"))
                    for c in s.get("cast") or []):
                warns.append(f"{where}: focus part item, but '{f['who']}' holds nothing (give the cast entry "
                             f"held: phone / tiffin / ...; people only)")
        else:
            errs.append(f"{where}: focus must be a character id, a list of ids, a detail name or {{who, part}}")
    pov = s.get("pov")
    if pov is not None:
        mk = pov.get("mask", "none") if isinstance(pov, dict) else pov
        if mk not in framing.POV_MASKS:
            errs.append(f"{where}: pov mask {_allowed(mk, framing.POV_MASKS)}")
        if isinstance(pov, dict):
            for k in pov:
                if k not in POV_KEYS:
                    warns.append(f"{where}: pov has no key '{k}' (keys: {', '.join(sorted(POV_KEYS))})")
            if pov.get("style") is not None and str(pov["style"]) not in POV_STYLES:
                warns.append(f"{where}: pov style {_allowed(pov['style'], POV_STYLES)} (classic used)")
            if pov.get("screen") is not None:
                from . import screens
                if mk != "phone":
                    warns.append(f"{where}: a pov screen needs mask: phone (screen ignored)")
                else:
                    screens.check_spec(f"{where}, pov screen", pov["screen"], set(data.get("characters") or []),
                                       errs, warns, "pov")
        if isinstance(pov, dict) and pov.get("of") is not None and not char_ok(pov["of"]):
            errs.append(f"{where}: pov of '{pov['of']}' is not a character")
        if size not in (None, "pov"):
            warns.append(f"{where}: pov is used only with size: pov (ignored)")
    if s.get("over") is not None and s["over"] not in ids:
        errs.append(f"{where}: over '{s['over']}' is not in the shot's cast")
    sp = s.get("split")
    if size == "split" or sp is not None:
        if not isinstance(sp, dict) or not isinstance(sp.get("panes"), list) or len(sp["panes"]) != 2:
            errs.append(f"{where}: size split needs split: {{layout: rows|cols, panes: [pane, pane]}} (two panes)")
        else:
            if sp.get("layout", "rows") not in framing.SPLIT_LAYOUTS:
                errs.append(f"{where}: split layout {_allowed(sp.get('layout'), framing.SPLIT_LAYOUTS)}")
            for j, pn in enumerate(sp["panes"]):
                pw = f"{where}, pane {j + 1}"
                if not isinstance(pn, dict):
                    errs.append(f"{pw}: must be a mapping (cast, background, size, focus, angle)")
                    continue
                for k in pn:
                    if k not in PANE_KEYS:
                        warns.append(f"{pw}: unknown key '{k}' (ignored)")
                if pn.get("background") is not None and pn["background"] not in backgrounds.NAMES:
                    _check_location(pw, pn["background"], data, errs, warns)
                if pn.get("size") is not None and (pn["size"] not in framing.SIZES or pn["size"] == "split"):
                    errs.append(f"{pw}: unknown size {_allowed(pn['size'], [x for x in framing.SIZES if x != 'split'])}")
                if pn.get("angle") is not None and (pn["angle"].get("type") if isinstance(pn["angle"], dict)
                                                    else pn["angle"]) not in framing.ANGLES:
                    errs.append(f"{pw}: unknown angle {_allowed(pn['angle'], framing.ANGLES)}")
                _check_cast(pw, _norm_cast(pn.get("cast"), None), data, root, errs, warns, char_ok)


def bg2_details():
    """Focus targets of every location: the legacy redrawn sets plus every YAML location (both spellings)."""
    from . import bg2, locations
    out = {k: dict(v) for k, v in bg2.DETAILS.items()}
    for lid in locations.list_locations():
        dd = locations.details(lid)
        out[lid] = {**dd, **{k.replace("_", "-"): v for k, v in dd.items()}}
    return out


def _my_sound(sid, root):
    from . import soundlib
    try:
        return soundlib.get(sid, root)
    except Exception:       # noqa: BLE001  (a broken library never breaks validation)
        return None


def _check_sfx_sound(where, x, root, errs, warns):
    """`sfx: [{sound: <My sounds id | builtin.<genre>.<name> | builtin.synth.<type>>, at, gain_db}]`."""
    from . import soundlib
    sid = x.get("sound")
    if any(x.get(k) is not None for k in ("name", "file", "type")):
        errs.append(f"{where}: sfx sound '{sid}': write either `sound:` or `name:` / `file:` / `type:`, not both")
        return
    if not isinstance(sid, str) or not sid.strip():
        errs.append(f"{where}: sfx sound must be a sound id (text)")
        return
    if soundlib.is_builtin(sid):
        if sid.startswith("builtin.ambience."):
            errs.append(f"{where}: sfx sound '{sid}' is an ambience bed: use shot `sound: {{ambience: "
                        f"{sid.split('.')[-1]}}}`")
        elif not soundlib.builtin_exists(sid, root):
            near = soundlib.nearest(sid, root)
            errs.append(f"{where}: sfx sound '{sid}' is not in My sounds or the built-in sounds."
                        + (f" Nearest: {', '.join(near)}" if near else ""))
        return
    e = _my_sound(sid, root)
    if e is None:
        try:
            near = soundlib.nearest(sid, root)
        except Exception:   # noqa: BLE001
            near = []
        errs.append(f"{where}: sfx sound '{sid}' is not in My sounds or the built-in sounds."
                    + (f" Nearest: {', '.join(near)}" if near else " (deleted? restore it in the Sounds window)"))
    elif soundlib.bake_of(e) == "never":
        warns.append(f"{where}: sfx sound '{sid}' is copied / not cleared: it will not be in the video; the render "
                     "lists it as a cue to add in Instagram / YouTube")


def validate_episode(data, root=None):
    """Human-readable errors ([] if OK). Warnings (unknown keys etc.) are available via check_episode."""
    return check_episode(data, root or ROOT, probe=False)[0]


def episode_warnings(data, root=None):
    return check_episode(data, root or ROOT)[1]


# ------------------------------------------------------------------ old txt format
MOOD_HINTS = [("panic", "scared"), ("scared", "scared"), ("fear", "scared"), ("crack", "shock"), ("shock", "shock"),
              ("smil", "grin"), ("cheer", "laugh"), ("laugh", "laugh"), ("happy", "grin"), ("mock", "smug"),
              ("swag", "grin"), ("smug", "smug"), ("evil", "evil"), ("threat", "evil"), ("angry", "angry"),
              ("offend", "angry"), ("shout", "angry"), ("defeat", "sad"), ("dead", "dead"), ("tiny", "dead"),
              ("sad", "sad"), ("cry", "cry"), ("whisper", "sad"), ("love", "love"), ("shy", "shy"),
              ("determin", "determined"), ("confident", "determined"), ("think", "thinking"), ("calm", "smug")]


def mood_from_direction(direction):
    d = (direction or "").lower()
    for k, m in MOOD_HINTS:
        if k in d:
            return m
    return "idle"


def from_txt(text, genre="comedy", **kw):
    """Old `id|dialogue|direction` rows -> episode dict (one close-up per line)."""
    if isinstance(text, Path):
        kw.setdefault("id", _slug(text.stem))
        text = text.read_text(encoding="utf-8")
    shots = []
    for n, row in enumerate(str(text).splitlines(), 1):
        row = row.strip()
        if not row or row.startswith("#"):
            continue
        parts = [p.strip() for p in row.split("|")]
        if len(parts) < 2:
            raise EpisodeError([f"line {n}: expected id|dialogue|direction, got {row!r}"])
        sid = parts[0]
        direction = parts[2] if len(parts) > 2 else ""
        spk = speaker_from_id(sid)
        if not spk:
            raise EpisodeError([f"line {n}: id '{sid}' must look like 01_bunty (number _ speaker)"])
        shots.append({"id": sid, "speaker": spk, "dialogue": parts[1], "direction": direction, "type": "close-up",
                      "cast": [{"who": spk, "mood": mood_from_direction(direction)}]})
    chars = []
    for s in shots:
        if s["speaker"] not in chars:
            chars.append(s["speaker"])
    ep = {"format": 1, "id": kw.get("id", "episode"), "title": kw.get("title", kw.get("id", "Episode")),
          "genre": genre, "language": kw.get("language", "hinglish"), "captions": False, "characters": chars,
          "shots": shots}
    for k in ("series", "part", "target_seconds"):
        if k in kw:
            ep[k] = kw[k]
    return ep
