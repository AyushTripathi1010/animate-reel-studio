"""Genre presets: presets/<name>.yaml. Everything genre-specific lives in these files.

A preset is merged over DEFAULT_PRESET (deep merge), so a user preset only needs the keys it changes.
"""
import copy
import re
from pathlib import Path

import yaml

from . import ROOT

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")

DEFAULT_PRESET = {
    "name": "default",
    "description": "",
    "palette": {"accent": "ffcc33", "burst": [["2b4a8f", "34589f"]]},
    "lighting": {"tint": None, "tint_alpha": 0.0, "tint_mode": "soft-light", "vignette": 0.0, "contrast": 1.0,
                 "saturation": 1.0, "darkness": 0.0, "grain": 0.0},
    "backgrounds": {"default": "gradient", "by_type": {}, "colors": {}},
    "music": {"instrument": "pluck", "step": 0.5, "notes": [196, 247, 294, 247, 220, 262, 330, 262],
              "note_seconds": 0.3, "decay": 7, "volume": 0.09, "file": None},
    "sfx": {},
    "pacing": {"min_seconds": 2.0, "max_seconds": 3.0, "lead_in": 0.15, "tail": 0.25},
    "shot_defaults": {"type": "close-up", "camera": "static"},
    "transitions": {"default": "cut", "sfx": {"whoosh-cut": "whoosh"}, "sfx_offset": -0.1},
    "zoom_punch": {"strength": 0.12, "duration": 0.18, "drift": 0.012},
    "voice_hints": [],
    "captions": {"font": "Kohinoor Devanagari", "font_size": 52, "color": "ffffff", "outline": "1b1020",
                 "outline_width": 8, "position": "bottom", "box": None, "uppercase": False,
                 # craft (S1): `line` = one caption per line (today); `words` = 1-3 word groups (B3; until B3 is
                 # built a `words` preset draws `line`). Read only through craft_settings().
                 "mode": "line"},
    "master": {"drive": 1.1},
    # How each line style (episode shot `style:`) sounds and looks. gain: linear factor on the line after the
    # 0.8 peak normalisation; limit: soft-limiter drive (0 = off) that makes loud lines denser at the same peak;
    # mood / mouth: speaker's default mood and mouth-opening factor when the cast entry has no explicit mood.
    "styles": {"normal": {"gain": 1.0},
               "whisper": {"gain": 0.55, "mood": "secretive", "mouth": 0.4},
               "loud": {"gain": 1.0, "limit": 1.6}},
    # Final mix loudness: integrated LUFS target and true-peak ceiling (dBTP). `mix: false` or lufs: null = off.
    "mix": {"lufs": -14.0, "true_peak": -1.5},
}

# ------------------------------------------------------------------ craft (IMPROVEMENTS.md S1)
# The single opt-in key for every improvement: an episode with `craft_version: 2` (New reel and the reel-pack
# importer write it for NEW reels) gets the genre preset's craft numbers below; an episode without it (or with
# craft_version: 1) gets CRAFT_DEFAULTS, which are exactly today's behaviour, whatever the preset holds. So old
# reels stay bit-identical and a new genre is still one YAML file. Engine code must read these numbers only through
# craft_settings(preset, episode), never from the preset directly.
CRAFT_VERSION = 2            # newest craft version: what New reel and the pack importer write
CRAFT_VERSIONS = (1, 2)
# reverent (mythology, sensitivity_rules F9): a deity or revered character's shot-1 face counts when it is calm,
# serene, meditative or blessing (never a shocked or meme face); any other character needs a non-neutral face.
HOOK_MOODS = ("any", "non-neutral", "strong", "reverent")
HOOK_TEXT_STYLES = ("none", "pov", "question", "stat", "warning")
CAPTION_MODES = ("line", "words")
# Today's behaviour: null = no limit / the engine's built-in amount; 0 / false = off.
CRAFT_DEFAULTS = {
    # whole-reel cutting rhythm (seconds). avg_shot / max_shot: target and cap of a shot's length (B1 cut planner);
    # max_gap: longest silence between two lines (S2); tail: longest time after the last line or hit (S2). Not the
    # same as pacing.tail, which is the per-shot hold after a line.
    "rhythm": {"avg_shot": None, "max_shot": None, "max_gap": None, "tail": None},
    # shot 1 (B2): max_len seconds, min_mood (any / non-neutral / strong / reverent), camera (a camera move for shot 1, e.g.
    # punch-in), text_style (none / pov / question / stat / warning: the default hook card style), mood (the face
    # a shot-1 focus character with no mood or a neutral one gets; engine/hook.py)
    "hook": {"max_len": None, "min_mood": "any", "camera": None, "text_style": "none", "mood": None},
    # meme edit-grammar budget (S6): zoom punches per second of reel, freeze frames per reel, meme sound effects
    # per reel (null = no cap; 0 = none allowed)
    "edit_budget": {"zoom_punch_per_s": None, "freeze_max": None, "meme_sfx": None},
    # S7: the episode's loop default when the episode has no `loop:`
    "loop": False,
    # B6/S3/S9 craft amounts: overshoot / squash as fractions (null = the engine's built-in amount), on_twos: body
    # drawn on twos (camera stays on ones), drift_px: idle camera drift on static shots in 1080-wide pixels
    "craft": {"overshoot": None, "squash": None, "on_twos": False, "drift_px": 0.0},
}
CRAFT_BLOCKS = ("rhythm", "hook", "edit_budget", "craft")
DEFAULT_PRESET.update(copy.deepcopy(CRAFT_DEFAULTS))   # a loaded preset always shows every craft key


def craft_version(episode) -> int:
    """The episode's craft version: 1 (absent, bad or unknown: today's behaviour) or 2 (improvements on).
    The same rule as schema's check: only a whole number (not true/false, not "2", not 2.0) in CRAFT_VERSIONS counts,
    so an episode that schema rejects never turns improvements on."""
    v = episode.get("craft_version", 1) if isinstance(episode, dict) else 1
    if isinstance(v, bool) or not isinstance(v, int):
        return 1
    return v if v in CRAFT_VERSIONS else 1


def craft_on(episode, version=2) -> bool:
    """True when the episode opted into improvements of `version` (the gate every improvement item checks)."""
    return craft_version(episode) >= version


CRAFT_PRESET_KEYS = CRAFT_BLOCKS + ("loop",)     # top-level preset keys S1 added (plus captions.mode)
# Craft engine level: bump it whenever an improvement item changes how a craft_version 2 episode renders (S2 dead-air
# trim = 2, S3 craft camera = 3, S7 loop set-up = 4, B1 cut planner = 5, B1 named listener and text a line at a
# time = 6, B2 hook block = 7). It is part of a craft episode's render fingerprint (render_view), so its videos are marked out of date
# and re-rendered with the improvement; episodes without the key never see it.
CRAFT_ENGINE = 7


def render_view(preset, episode):
    """The part of a loaded preset that can change this episode's render, for render fingerprints (the app's
    preset_sha). Without craft_version 2 the craft keys (rhythm, hook, edit_budget, loop, craft, captions.mode) are
    never read, so they are left out: old reels keep the preset fingerprint they had before S1, and tuning a craft
    number later does not mark their videos out of date. With the key on, the whole preset counts, plus
    CRAFT_ENGINE (a new improvement item re-stales craft videos only)."""
    if not isinstance(preset, dict):
        return preset
    if craft_on(episode):
        return dict(preset, _craft_engine=CRAFT_ENGINE)
    out = {k: v for k, v in preset.items() if k not in CRAFT_PRESET_KEYS}
    caps = out.get("captions")
    if isinstance(caps, dict) and "mode" in caps:
        out["captions"] = {k: v for k, v in caps.items() if k != "mode"}
    return out


def craft_settings(preset, episode) -> dict:
    """-> {version, rhythm, hook, edit_budget, loop, craft, captions_mode}: the improvement numbers for this episode.
    craft_version 1 (every old reel): CRAFT_DEFAULTS (today's behaviour). craft_version 2: the preset's blocks over
    the defaults (bad values in the preset fall back to the default, check_craft reports them)."""
    v = craft_version(episode)
    out = copy.deepcopy(CRAFT_DEFAULTS)
    out["captions_mode"] = "line"
    out["version"] = v
    if v < 2 or not isinstance(preset, dict):
        return out
    bad = {e.split(":", 1)[0] for e in check_craft(preset)}
    for blk in CRAFT_BLOCKS:
        src = preset.get(blk)
        if isinstance(src, dict):
            for k in out[blk]:
                if k in src and f"{blk}.{k}" not in bad:
                    out[blk][k] = copy.deepcopy(src[k])
    if isinstance(preset.get("loop"), bool):
        out["loop"] = preset["loop"]
    mode = (preset.get("captions") or {}).get("mode") if isinstance(preset.get("captions"), dict) else None
    if mode in CAPTION_MODES:
        out["captions_mode"] = mode
    return out


def _num(v, lo, hi, allow_none=True):
    if v is None:
        return allow_none
    return isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi


def _face_moods():
    from . import figures, rig
    return set(figures.MOODS) | set(rig.EXPR) | set(rig.MOOD_ALIAS)


def check_craft(preset) -> list:
    """Errors in a preset's craft blocks, each starting with '<block>.<key>:' (empty = fine). Unknown keys inside
    a block are reported too, so a typo never silently does nothing."""
    errs = []
    if not isinstance(preset, dict):
        return errs
    rules = {
        "rhythm": {k: (lambda v: _num(v, 0.2, 60.0), "a number of seconds (0.2-60) or null")
                   for k in ("avg_shot", "max_shot", "max_gap", "tail")},
        "hook": {"max_len": (lambda v: _num(v, 0.3, 30.0), "a number of seconds (0.3-30) or null"),
                 "min_mood": (lambda v: v in HOOK_MOODS, "one of " + ", ".join(HOOK_MOODS)),
                 "camera": (lambda v: v is None or (isinstance(v, str) and 0 < len(v) <= 40),
                            "a camera move name or null"),
                 "text_style": (lambda v: v in HOOK_TEXT_STYLES, "one of " + ", ".join(HOOK_TEXT_STYLES)),
                 "mood": (lambda v: v is None or v in _face_moods(), "a mood name or null")},
        "edit_budget": {"zoom_punch_per_s": (lambda v: _num(v, 0.0, 5.0), "a number 0-5 or null"),
                        "freeze_max": (lambda v: v is None or (isinstance(v, int) and not isinstance(v, bool)
                                                               and 0 <= v <= 50), "a whole number 0-50 or null"),
                        "meme_sfx": (lambda v: v is None or (isinstance(v, int) and not isinstance(v, bool)
                                                             and 0 <= v <= 100), "a whole number 0-100 or null")},
        "craft": {"overshoot": (lambda v: _num(v, 0.0, 0.5), "a fraction 0-0.5 or null"),
                  "squash": (lambda v: _num(v, 0.0, 0.5), "a fraction 0-0.5 or null"),
                  "on_twos": (lambda v: isinstance(v, bool), "true or false"),
                  "drift_px": (lambda v: _num(v, 0.0, 20.0, allow_none=False), "a number of pixels 0-20")},
    }
    for blk, keys in rules.items():
        src = preset.get(blk)
        if src is None:
            continue
        if not isinstance(src, dict):
            errs.append(f"{blk}: must be a mapping of {', '.join(keys)}")
            continue
        for k, v in src.items():
            if k not in keys:
                errs.append(f"{blk}.{k}: unknown key. Allowed: {', '.join(keys)}")
            elif not keys[k][0](v):
                errs.append(f"{blk}.{k}: {v!r} must be {keys[k][1]}")
    rh = preset.get("rhythm") if isinstance(preset.get("rhythm"), dict) else {}
    a, m = rh.get("avg_shot"), rh.get("max_shot")
    if _num(a, 0.2, 60.0, False) and _num(m, 0.2, 60.0, False) and a > m:
        errs.append(f"rhythm.avg_shot: {a} is longer than rhythm.max_shot {m}")
    if "loop" in preset and not isinstance(preset["loop"], bool):
        errs.append(f"loop: {preset['loop']!r} must be true or false")
    cap = preset.get("captions")
    if isinstance(cap, dict) and "mode" in cap and cap["mode"] not in CAPTION_MODES:
        errs.append(f"captions.mode: {cap['mode']!r} must be one of {', '.join(CAPTION_MODES)}")
    return errs


class PresetError(ValueError):
    pass


class PresetNotFound(PresetError, FileNotFoundError):
    pass


def deep_merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def preset_dir(root=ROOT):
    return Path(root) / "presets"


def list_presets(root=ROOT):
    d = preset_dir(root)
    return sorted(p.stem for p in d.glob("*.yaml")) if d.exists() else []


def load_preset(name, root=ROOT):
    if not NAME_RE.match(str(name)):
        raise PresetError(f"bad preset name {name!r}")
    p = preset_dir(root) / f"{name}.yaml"
    if not p.exists():
        raise PresetNotFound(f"unknown genre preset '{name}'. Available: {', '.join(list_presets(root))}")
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise PresetError(f"presets/{name}.yaml must be a mapping")
    out = deep_merge(DEFAULT_PRESET, data)
    out["name"] = name
    return out


def save_preset(name, data, root=ROOT):
    if not NAME_RE.match(str(name)):
        raise PresetError(f"bad preset name {name!r} (use a-z, 0-9, _ or -)")
    if not isinstance(data, dict):
        raise PresetError("preset must be a mapping")
    bad = check_craft(data)
    if bad:
        raise PresetError("; ".join(bad))
    d = dict(data)
    d["name"] = name
    p = preset_dir(root) / f"{name}.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(d, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return p
