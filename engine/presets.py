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
                 "outline_width": 8, "position": "bottom", "box": None, "uppercase": False},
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
    d = dict(data)
    d["name"] = name
    p = preset_dir(root) / f"{name}.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(yaml.safe_dump(d, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return p
