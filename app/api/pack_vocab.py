"""Reel pack v3 vocabulary: what the engine and the user's data can do today (docs/PACK_V3_SPEC.md 10, 11.4).

Every list is read from the LIVE engine when it is importable (so values added by later engine stages are valid at
once) and falls back to a snapshot otherwise. Values the engine does not have yet but a stage will add are in the
PLANNED table with a fallback; a value becomes `ready` the moment the engine lists it.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path

import yaml

from .config import settings

# ------------------------------------------------------------------ snapshot (engine at G6, 2026-12-15)
SNAP = {
    "sizes": ["wide", "full", "medium", "close-up", "ecu", "insert", "two-shot", "ots", "pov", "split"],
    "angles": ["eye", "low", "high", "dutch", "top"],
    "cameras": ["static", "push-in", "pull-out", "pan-left", "pan-right", "shake", "zoom-punch", "slow-zoom", "track"],
    "transitions": ["cut", "whoosh-cut", "flash", "fade-black", "glitch", "iris"],
    "emotions": ["idle", "happy", "angry", "scared", "shocked", "smug", "sad", "cry", "love", "determined", "confused",
                 "suspicious", "evil", "laugh", "embarrassed", "secretive", "dead"],
    "emotion_alias": {"grin": "happy", "shock": "shocked", "thinking": "confused", "shy": "embarrassed"},
    "gestures": ["none", "point", "point-up", "hands-up", "wave", "facepalm", "fist", "shrug", "thumbs-up", "phone",
                 "texting", "namaste", "pray", "clap", "snatch", "chin", "akimbo", "salute", "cower", "belly",
                 "arms-crossed", "scratch-head", "hand-on-neck", "open-arms", "hold"],
    "two_handed": ["akimbo", "arms-crossed", "belly", "clap", "cower", "dhyana", "gyan", "hands-low", "hands-up",
                   "namaste", "open-arms", "pray", "scroll-read", "shrug", "snatch"],
    "held": ["phone", "report-card", "paper", "tiffin", "note", "key", "cup"],
    "worn": [],
    "items": [],
    "chairs": ["plastic", "stool", "wooden"],
    "actions": ["give", "handshake", "hug", "sit", "stand"],
    "positions": ["center", "left", "right", "far-left", "far-right", "front", "back", "back-left", "back-right"],
    "looks": ["center", "camera", "left", "right", "up", "down", "up-left", "up-right", "down-left", "down-right"],
    "props": ["phone", "phone-recorder", "voice-note", "speaker", "cable", "doorway-light", "door", "glint",
              "souls-leaving", "sweat-drops", "question-marks", "speed-lines", "hearts", "rain", "lightning", "candle",
              "fog", "sparkles", "sun-rays", "chalkboard", "eyes-in-dark", "shadow-figure", "confetti", "trophy"],
    "effects": ["dark-overlay", "tint", "vignette", "flash-pulse", "desaturate", "grain", "red-pulse",
                "speaker-echo", "phone-voice", "reverb", "robot-voice"],
    "backgrounds": ["classroom", "burst", "plain", "gradient", "phone-bg", "street", "home", "office", "night-room",
                    "forest", "temple", "stage", "dark-corridor", "abandoned-house", "rooftop-sunrise", "track", "gym",
                    "mountains", "sky"],
    "details": {"classroom": ["clock", "board", "window", "fan", "poster", "chai", "teacher-desk"],
                "home": ["clock", "photo", "calendar", "window", "sofa", "plant"]},
    "sfx_types": ["tone", "slide", "thud", "whoosh", "noise", "riser", "chord", "heartbeat", "beep", "bell", "glitch",
                  "wind", "sub-drop", "hit"],
    "instruments": ["pluck", "piano", "pad", "drone", "pulse", "none"],
    "languages": ["hindi", "hinglish", "english"],
    "styles": ["normal", "whisper", "loud"],
    "focus_parts": ["face", "eyes", "mouth", "hand", "item"],
    "pov_masks": ["phone", "peephole", "doorway", "binoculars", "keyhole", "none"],
    "shot_keys": ["action", "angle", "background", "beep", "bg", "camera", "caption", "captions", "cast", "cross",
                  "dialogue", "direction", "effects", "focus", "id", "lead_in", "light", "min_seconds", "music",
                  "notes", "over", "pass", "phases", "pov", "props", "rim", "sfx", "size", "speaker", "split",
                  "style", "tail", "transition", "type", "zoom_punch"],
    "cast_keys": ["chair", "crouch", "enter", "exit", "facing", "flip", "floor", "gesture", "gesture_side", "ground",
                  "held", "hide", "look", "mood", "move", "opacity", "position", "safe", "scale", "seated", "shadow",
                  "show", "still", "talking", "tilt", "time_offset", "walk", "weight", "who", "x", "y", "z"],
    "walk_keys": ["at", "dir", "end", "facing", "from", "lead", "pace", "phase", "start", "steps", "to"],
    "hair": ["short", "spiky", "puff", "messy", "bald", "bald-sides", "long", "bun", "ponytail", "braid", "curly",
             "turban", "hijab", "side-part", "buzz", "none"],
    "tops": ["tshirt", "shirt-tie", "shirt", "kurta", "saree", "hoodie", "blazer", "uniform", "dress", "suit", "sheet"],
    "bottoms": ["jeans", "trousers", "shorts", "pyjama", "track", "skirt", "saree", "none"],
    "shoes": ["sneakers", "formal", "sandals", "running", "school", "none"],
    "builds": ["slim", "average", "broad", "heavy", "kid"],
    "face_shapes": ["oval", "round", "square", "long", "heart", "egg"],
    "moustaches": ["thin", "bushy", "walrus"],
    "accessories": {"glasses": "2b2030", "round-glasses": "2b2030", "sunglasses": "15151c", "moustache": None,
                    "beard": None, "bindi": "d01c2c", "earrings": "e8b830", "nose-ring": "e8b830", "cap": "d63a3a",
                    "tie": "8a1f2b", "necklace": "e8b830", "dupatta": "e84a8a", "tilak": "e0502a",
                    "lanyard": "2b5fd9", "collar": "d63a3a"},
    "skin_tones": {"fair": "f6c49a", "light": "f0bb8e", "wheatish": "e8ab78", "honey": "e0a47a", "medium": "d4935f",
                   "tan": "c68352", "dusky": "b0703f", "brown": "94592f", "deep": "6e4024"},
    "kinds": ["human", "animal", "creature"],
    "ages": ["kid", "teen", "young", "adult", "old"],
    "genders": ["male", "female", "neutral"],
    "animals_engine": ["dog", "cat", "monkey", "cow", "parrot"],
    "creatures_engine": ["ghost", "robot", "alien", "demon", "bhoot"],
    "v2_keys": ["accessories", "age", "bottom", "build", "colors", "face", "gender", "hair", "height", "idle", "kind",
                "personality", "shoes", "skin", "species", "top"],
}
TOP_EXTRAS = {"accent": ["tshirt", "shirt", "kurta", "hoodie", "blazer", "uniform", "dress", "suit"],
              "border": ["kurta", "saree"], "collar": ["shirt", "shirt-tie", "uniform", "blazer", "suit"],
              "print": ["tshirt"]}
# drawn today (rig.py draws one animal body and one creature body, docs/PACK_V3_SPEC.md 5.2)
SPECIES_DRAWN = {"animal": "dog", "creature": "ghost"}

# ------------------------------------------------------------------ planned values (10.4) and reserved ids
PLANNED = [
    # (section, value, stage, fallback, note)
    ("shot_key", "location", "G9", "background", "shot `location:`; until then `background:` = the fallback"),
    ("shot_key", "react", "G7", None, "group reaction wave; until then each listener gets the mood"),
    ("emotions", "calm", "G15", "idle", "neutral teaching face"),
    ("emotions", "gentle-smile", "G15", "happy", "small closed-mouth smile"),
    ("emotions", "smile", "G15", "happy", "fuller smile, teeth just visible"),
    ("emotions", "knowing-smirk", "G15", "smug", "one mouth corner up, one brow raised"),
    ("emotions", "stern", "G15", "determined", "brows down, firm mouth"),
    ("emotions", "meditative", "G15", "idle", "eyes closed, serene, faint smile"),
    ("poses", "standing-scroll", "G15", "held: paper", "standing, holds a scroll (Chanakya's default)"),
    ("poses", "reading-scroll", "G15", "held: paper", "both hands on an open scroll, reading"),
    ("poses", "seated-stone", "G15", "seated on a stool", "seated on a stone"),
    ("poses", "padmasana", "G15", "seated on a stool, gesture pray", "lotus pose with mudras"),
    ("held", "scroll", "G15", "paper", "a scroll; may carry per-reel text and open"),
    ("held", "cards", "G9", "note", "a hand of generic colour cards"),
    ("chairs", "seat", "G9", "stool", "sit on a seat piece of the location"),
    ("chairs", "stone", "G15", "stool", "sit on a flat rock"),
    ("gestures", "hold-rail", "G9", "none", "one hand up gripping a rail or strap"),
    ("cameras", "whip-pan", "G10", "push-in", "fast pan (transition whoosh-cut until then)"),
    ("cameras", "snap-zoom-out", "G10", "pull-out", "fast zoom out"),
    ("transitions", "match-cut", "G10", "cut", ""),
    ("transitions", "object-wipe", "G10", "cut", ""),
    ("transitions", "smash-cut", "G10", "cut", ""),
    ("transitions", "sound-lead", "G10", "cut", ""),
    ("hair", "shikha", "G15", "bald", "shaved head with a long tuft at the crown"),
    ("bottoms", "dhoti", "G15", "pyjama", "ankle-length dhoti"),
    ("tops", "angavastram", "G15", "kurta", "draped upper cloth"),
    ("shoes", "khadau", "G15", "sandals", "wooden sandals"),
    ("accessories", "tripundra", "G15", "tilak", "three-line forehead mark"),
    ("accessories", "rudraksha", "G15", "necklace", "rudraksha mala (colour 6b3a1f)"),
    ("accessories", "janeu", "G15", None, "sacred thread (dropped until then)"),
    ("species_animal", "cat", "later", "dog", "drawn as a dog for now"),
    ("species_animal", "monkey", "later", "dog", "drawn as a dog for now"),
    ("species_animal", "cow", "later", "dog", "drawn as a dog for now"),
    ("species_animal", "parrot", "later", "dog", "drawn as a dog for now"),
    ("species_creature", "robot", "later", "ghost", "drawn as a ghost for now"),
    ("species_creature", "alien", "later", "ghost", "drawn as a ghost for now"),
    ("species_creature", "demon", "later", "ghost", "drawn as a ghost for now"),
    ("focus", "<piece name>", "G9", "size wide", "focus on a named piece of a pack location"),
    ("prop_text", "text on held items, props and pieces", "G9/G15", "shown as that shot's caption", ""),
    ("background_people", "crowd / passerby", "G9", None, "faceless background people (dropped until then)"),
    ("locations", "pack locations (pieces / images)", "G9", "the location's fallback", ""),
    ("characters", "chanakya", "G15", "inline stand-in look (kurta, pyjama, sandals, bald, tilak)", ""),
]
# G11: the engine's generated ambience beds (engine/sound.py AMBIENCE; read live, this is the snapshot)
AMBIENCE = ["classroom", "office", "home", "street", "metro", "train", "station", "market", "forest", "jungle",
            "temple", "ashram", "river", "rain", "night", "wind", "crowd", "cafe", "hospital", "rooftop", "drone"]
RESERVED = {
    "characters": {"chanakya": "G15"},
    "locations": {"metro_platform": ("G9", "street"), "hospital": ("G9", "office"),
                  "building_entrance": ("G9", "street"), "chai_tapri": ("G9", "street"), "park": ("G9", "mountains"),
                  "kids_room": ("G9", "home"), "temple_courtyard": ("G9", "temple"),
                  "ashram": ("G15", "temple"), "jungle_clearing": ("G15", "forest"),
                  "riverside_ghat": ("G15", "temple")},
    "props": {"scroll": "G15", "cards": "G9"},
}
# Chanakya until G15: an inline character_defs look that the engine validates and draws today (R1)
CHANAKYA_STANDIN = {
    "name": "Chanakya", "kind": "human", "age": "old", "gender": "male",
    "description": "Temporary look until engine stage G15 (design: characters/design/chanakya.md)",
    "v2": {"height": 0.95, "build": "slim", "skin": "b0703f", "face": {"shape": "long"},
           "hair": {"style": "bald", "color": "472214"}, "top": {"style": "kurta", "color": "e3731e"},
           "bottom": {"style": "pyjama", "color": "fdaf30"}, "shoes": {"style": "sandals", "color": "6b3a1f"},
           "accessories": ["tilak", {"necklace": "6b3a1f"}, "earrings"],
           "personality": "Calm, stern teacher; slow deliberate gestures."},
}
CHANAKYA_EMOTIONS = ["calm", "gentle-smile", "smile", "knowing-smirk", "stern", "meditative"]
CHANAKYA_POSES = ["standing-scroll", "reading-scroll", "seated-stone", "padmasana"]

# ------------------------------------------------------------------ pieces and life (contract for G9, 6.4/6.5)
PIECES = {
    "sky": {"family": "nature", "full_width": True, "params": {"time": ["day", "dawn", "dusk", "night"],
                                                               "clouds": [0, 6], "stars": "bool"}},
    "sun": {"family": "nature", "params": {"glow": "bool"}},
    "moon": {"family": "nature", "params": {"phase": ["full", "half", "crescent"]}},
    "cloud": {"family": "nature", "params": {"puffs": [2, 5]}},
    "mountains": {"family": "nature", "full_width": True, "params": {"ridges": [1, 4], "snow": "bool"}},
    "hills": {"family": "nature", "full_width": True, "params": {"ridges": [1, 4]}},
    "ground": {"family": "nature", "full_width": True,
               "params": {"surface": ["grass", "dirt", "sand", "stone", "mud", "road"]}},
    "water": {"family": "nature", "full_width": True,
              "params": {"kind": ["river", "lake", "pond", "sea"], "flow": "bool"}},
    "tree": {"family": "nature", "params": {"kind": ["neem", "peepal", "banyan", "palm", "pine", "mango", "bare"],
                                            "sway": "bool"}},
    "bush": {"family": "nature", "params": {"count": [1, 12]}},
    "grass": {"family": "nature", "params": {"count": [1, 12]}},
    "flowers": {"family": "nature", "params": {"count": [1, 12]}},
    "rock": {"family": "nature", "seat": True, "params": {"shape": ["round", "flat", "boulder"]}},
    "path": {"family": "nature", "params": {"surface": ["dirt", "stone", "brick"]}},
    "fire": {"family": "nature", "params": {"kind": ["campfire", "yajna_kund", "diya", "torch"], "size": [0.5, 2]}},
    "wall": {"family": "built", "full_width": True,
             "params": {"pattern": ["plain", "tiles", "bricks", "panels", "stone", "cracked"], "skirting": "bool"}},
    "floor": {"family": "built", "full_width": True,
              "params": {"surface": ["tiles", "wood", "stone", "carpet", "mud", "metal", "marble"], "lines": "bool"}},
    "ceiling": {"family": "built", "full_width": True, "params": {"lights": ["tube", "panel", "bulb", "none"]}},
    "window": {"family": "built", "params": {"panes": [1, 6], "view": ["sky", "city", "trees", "night", "tunnel", "none"],
                                             "curtains": ["none", "plain", "pattern"], "bars": "bool",
                                             "broken": "bool"}},
    "door": {"family": "built", "params": {"style": ["wood", "metal", "glass", "sliding", "gate", "curtain"],
                                           "open": [0, 1]}},
    "arch": {"family": "built", "params": {}},
    "pillar": {"family": "built", "params": {"style": ["round", "square", "carved"]}},
    "stairs": {"family": "built", "params": {"steps": [3, 20]}},
    "railing": {"family": "built", "params": {}},
    "fence": {"family": "built", "params": {"style": ["wood", "bamboo", "iron", "wire"]}},
    "roof": {"family": "built", "params": {"style": ["tile", "tin", "thatch"]}},
    "hut": {"family": "built", "params": {"style": ["tile", "tin", "thatch"]}},
    "building": {"family": "built", "params": {"floors": [1, 12], "lit": [0, 1],
                                               "style": ["house", "shop", "office", "haveli", "tower"]}},
    "stall": {"family": "built", "params": {"kind": ["chai", "fruit", "paan", "snacks", "generic"], "steam": "bool"}},
    "shrine": {"family": "built", "params": {}},
    "well": {"family": "built", "params": {}},
    "sign": {"family": "built", "params": {"text": "text24", "shape": ["rect", "round", "arrow"]}},
    "poster": {"family": "built", "params": {"text": "text24", "shape": ["rect", "round", "arrow"]}},
    "board": {"family": "built", "params": {"kind": ["black", "white", "notice"], "text": "text60",
                                            "scribbles": "bool"}},
    "display": {"family": "built", "params": {"text": "text40", "scroll": "bool"}},
    "map": {"family": "built", "params": {"kind": ["route", "city", "world"]}},
    "bench": {"family": "furniture", "seat": True, "params": {}},
    "sofa": {"family": "furniture", "seat": True, "params": {}},
    "chair": {"family": "furniture", "seat": True, "params": {"style": ["plastic", "wooden", "stool", "office"]}},
    "seat_row": {"family": "furniture", "seat": True, "params": {"count": [2, 8],
                                                                 "style": ["metro", "bus", "waiting"]}},
    "table": {"family": "furniture", "params": {"kind": ["office", "dining", "card", "tea", "chowki"],
                                                "cloth": "bool"}},
    "desk": {"family": "furniture", "params": {"monitor": "bool"}},
    "counter": {"family": "furniture", "params": {}},
    "shelf": {"family": "furniture", "params": {"items": ["books", "bottles", "files", "pots"]}},
    "cabinet": {"family": "furniture", "params": {}},
    "cupboard": {"family": "furniture", "params": {}},
    "bed": {"family": "furniture", "params": {}},
    "mat": {"family": "furniture", "seat": True, "params": {"kind": ["dari", "chatai", "rug"]}},
    "pole": {"family": "fixtures", "params": {}},
    "handrail": {"family": "fixtures", "params": {"straps": [0, 10]}},
    "lamp": {"family": "fixtures", "params": {"kind": ["street", "ceiling", "table", "lantern", "tube", "bulb"],
                                              "on": "bool"}},
    "fan": {"family": "fixtures", "params": {"kind": ["ceiling", "table", "wall"]}},
    **{k: {"family": "fixtures", "params": {}} for k in ("clock", "frame", "calendar", "plant", "tulsi", "cooler",
                                                         "printer", "curtain", "wires")},
    "monitor": {"family": "fixtures", "params": {"on": "bool"}},
    "tv": {"family": "fixtures", "params": {"on": "bool"}},
    "vehicle": {"family": "transport", "params": {"kind": ["scooter", "bike", "car", "auto", "bus", "metro", "cycle",
                                                           "cart"]}},
    "crowd": {"family": "people", "params": {"count": [1, 20], "pose": ["standing", "seated", "walking"]}},
    "cobweb": {"family": "horror", "params": {}},
    "debris": {"family": "horror", "params": {}},
}
LIFE = {
    **{k: {"params": {"target": "piece"}} for k in ("fan_spin", "clock_tick", "flicker", "blink", "sway", "steam",
                                                     "smoke", "flame", "water_flow", "crowd_bob")},
    "window_scroll": {"params": {"target": "piece", "speed": [0.2, 3], "dir": ["left", "right"]}},
    "shake": {"params": {"amount": [0, 1]}},
    "passerby": {"params": {"layer": ["bg", "mg"], "kind": ["person", "scooter", "car", "auto", "cow", "dog", "cycle"],
                            "every": "time", "dir": ["left", "right"]}},
    **{k: {"params": {"count": [1, 30]}} for k in ("birds", "leaves", "fireflies", "dust", "rain")},
    "students": {"params": {"act": ["whisper", "sleep", "paper_plane"]}},
}
ZONES = ["back-wall", "floor", "ceiling", "left", "right", "center", "far-left", "far-right", "foreground-left",
         "foreground-right", "foreground-bottom"]
ZONE_SIZES = ["small", "medium", "large", "full"]

# ------------------------------------------------------------------ synonyms (11.4; build may add, never remove)
SYN = {
    "emotions": {
        **dict.fromkeys(["joy", "joyful", "excited", "cheerful", "glad", "delighted", "smiling", "grin", "grinning",
                         "pleased", "elated", "thrilled"], "happy"),
        **dict.fromkeys(["laughing", "hysterical", "giggling", "giggle"], "laugh"),
        **dict.fromkeys(["mad", "furious", "annoyed", "irritated", "rage", "frustrated", "angry_shout"], "angry"),
        **dict.fromkeys(["afraid", "fear", "fearful", "terrified", "panicked", "panic", "nervous", "anxious", "tense",
                         "panicky", "frightened"], "scared"),
        **dict.fromkeys(["surprised", "shock", "stunned", "astonished", "amazed", "gasp", "disbelief", "startled"],
                        "shocked"),
        **dict.fromkeys(["upset", "unhappy", "hurt", "disappointed", "gloomy", "worried", "sorrow", "sorrowful",
                         "melancholy"], "sad"),
        **dict.fromkeys(["crying", "sobbing", "tearful", "weeping"], "cry"),
        **dict.fromkeys(["proud", "cocky", "arrogant", "sly", "mischievous", "teasing", "sarcastic", "smirk",
                         "smirking"], "smug"),
        **dict.fromkeys(["puzzled", "thinking", "thoughtful", "unsure", "curious", "pensive"], "confused"),
        **dict.fromkeys(["skeptical", "sceptical", "wary", "doubtful", "side-eye"], "suspicious"),
        **dict.fromkeys(["shy", "awkward", "sheepish", "blushing"], "embarrassed"),
        **dict.fromkeys(["sneaky", "conspiratorial", "whispering"], "secretive"),
        **dict.fromkeys(["focused", "serious", "resolute", "firm", "motivated", "confident", "intense"], "determined"),
        **dict.fromkeys(["loving", "romantic", "adoring", "affectionate"], "love"),
        **dict.fromkeys(["sinister", "menacing", "wicked", "creepy"], "evil"),
        **dict.fromkeys(["fainted", "defeated", "dead inside", "exhausted"], "dead"),
        **dict.fromkeys(["neutral", "normal", "relaxed", "plain", "deadpan", "bored", "default"], "idle"),
        **dict.fromkeys(["serene", "peaceful", "wise", "composed", "tranquil"], "calm"),
        **dict.fromkeys(["eyes-closed", "eyes closed", "meditating", "meditation", "dhyan", "dhyana"], "meditative"),
        **dict.fromkeys(["warm smile", "soft smile", "gentle"], "gentle-smile"),
        **dict.fromkeys(["knowing", "wry", "wry smile"], "knowing-smirk"),
        **dict.fromkeys(["strict", "severe", "grave"], "stern"),
    },
    "gestures": {
        "pointing": "point", "finger up": "point-up", "raise finger": "point-up", "index up": "point-up",
        "surrender": "hands-up", "waving": "wave", "clenched fist": "fist", "shaking fist": "fist",
        "raise": "fist", "raised": "fist", "raise to hit": "fist", "about to hit": "fist", "threaten": "fist",
        "like": "thumbs-up", "on phone": "phone", "calling": "phone", "holding phone": "phone", "typing": "texting",
        "folded hands": "namaste", "greeting": "namaste", "pranam": "namaste", "praying": "pray",
        "clapping": "clap", "grab": "snatch", "hand on chin": "chin", "hands on hips": "akimbo",
        "cowering": "cower", "shrinking": "cower", "holding belly": "belly", "folded arms": "arms-crossed",
        "arms folded": "arms-crossed", "crossed arms": "arms-crossed", "scratching head": "scratch-head",
        "rubbing neck": "hand-on-neck", "welcome": "open-arms", "arms wide": "open-arms",
        "holding rail": "hold-rail", "holding strap": "hold-rail", "hold rail": "hold-rail", "shrugging": "shrug",
        "salute": "salute", "face palm": "facepalm", "blessing": "namaste", "mudra": "pray",
    },
    "sizes": {"ecu": "ecu", "xcu": "ecu", "extreme close up": "ecu", "extreme close-up": "ecu", "cu": "close-up",
              "close up": "close-up", "closeup": "close-up", "ms": "medium", "mid shot": "medium",
              "medium shot": "medium", "mid": "medium", "waist": "medium", "ws": "wide", "ls": "wide",
              "long shot": "wide", "establishing": "wide", "establishing shot": "wide", "wide shot": "wide",
              "fs": "full", "full shot": "full", "head to toe": "full", "full body": "full",
              "over the shoulder": "ots", "over-shoulder": "ots", "over shoulder": "ots", "two shot": "two-shot",
              "twoshot": "two-shot", "detail": "insert", "cutaway": "insert", "point of view": "pov",
              "split screen": "split", "reaction": "close-up", "group": "wide"},
    "angles": {"eye level": "eye", "eye-level": "eye", "straight": "eye", "low angle": "low", "worm's eye": "low",
               "worms eye": "low", "high angle": "high", "tilted": "dutch", "canted": "dutch", "dutch angle": "dutch",
               "bird's eye": "top", "birds eye": "top", "overhead": "top", "top down": "top"},
    "cameras": {"push": "push-in", "dolly in": "push-in", "zoom in": "push-in", "pull back": "pull-out",
                "dolly out": "pull-out", "zoom out": "pull-out", "punch in": "punch-in", "snap zoom": "punch-in",
                "crash zoom": "punch-in", "snap zoom out": "snap-zoom-out", "snap out": "snap-zoom-out",
                "handheld": "shake", "follow": "track", "tracking": "track", "still": "static", "locked": "static",
                "slow push": "slow-zoom", "slow-push": "slow-zoom", "slow zoom": "slow-zoom", "whip pan": "whip-pan",
                "pan left": "pan-left", "pan right": "pan-right", "none": "static"},
    "transitions": {"hard cut": "cut", "whip": "whip-pan", "swish": "whip-pan", "whip pan": "whip-pan",
                    "wipe": "object-wipe", "object wipe": "object-wipe", "j cut": "sound-lead", "j-cut": "sound-lead",
                    "sound bridge": "sound-lead", "smash": "smash-cut", "fade": "fade-black",
                    "fade out": "fade-black", "fade to black": "fade-black", "dissolve": "fade-black",
                    "crossfade": "fade-black", "white flash": "flash", "iris out": "iris", "match cut": "match-cut",
                    "smash cut": "smash-cut", "jump cut": "cut", "none": "cut"},
    "tops": {"t-shirt": "tshirt", "tee": "tshirt", "polo": "tshirt", "formal shirt": "shirt", "button shirt": "shirt",
             "shirt and tie": "shirt-tie", "jacket": "blazer", "coat": "blazer", "sherwani": "blazer",
             "salwar kameez": "kurta", "kurti": "kurta", "frock": "dress", "gown": "dress", "school uniform": "uniform",
             "sweatshirt": "hoodie", "dhoti-kurta": "kurta", "shawl": "angavastram", "uttariya": "angavastram"},
    "bottoms": {"pants": "trousers", "formal pants": "trousers", "denim": "jeans", "salwar": "pyjama",
                "lungi": "pyjama", "tracksuit": "track", "joggers": "track", "lehenga": "skirt", "veshti": "dhoti"},
    "shoes": {"chappal": "sandals", "slippers": "sandals", "kolhapuri": "sandals", "shoes": "formal",
              "boots": "formal", "loafers": "formal", "sports shoes": "sneakers", "trainers": "sneakers",
              "paduka": "khadau", "barefoot": "none"},
    "hair": {"plait": "braid", "afro": "curly", "crew cut": "buzz", "pagdi": "turban", "pagri": "turban",
             "bald head": "bald", "shaved": "bald", "choti": "shikha", "tuft": "shikha", "shikha": "shikha",
             "spikes": "spiky", "ponytails": "ponytail"},
    "accessories": {"specs": "glasses", "spectacles": "glasses", "chain": "necklace", "mangalsutra": "necklace",
                    "scarf": "dupatta", "chunni": "dupatta", "stole": "dupatta", "id card": "lanyard",
                    "badge": "lanyard", "mustache": "moustache", "tika": "tilak", "sindoor": "bindi",
                    "mala": "rudraksha", "beads": "rudraksha", "sacred thread": "janeu", "earring": "earrings",
                    "hat": "cap"},
    "held": {"mobile": "phone", "cellphone": "phone", "cell phone": "phone", "smartphone": "phone", "letter": "note",
             "chit": "note", "card": "note", "book": "paper", "notebook": "paper", "file": "paper",
             "document": "paper", "marksheet": "report-card", "result": "report-card", "lunchbox": "tiffin",
             "dabba": "tiffin", "chai": "cup", "glass": "cup", "kulhad": "cup", "mug": "cup", "keys": "key",
             "uno": "cards", "uno cards": "cards", "playing cards": "cards", "colour cards": "cards",
             "color cards": "cards", "palm leaf": "scroll", "manuscript": "scroll"},
    "chairs": {"plastic chair": "plastic", "wooden chair": "wooden", "bench": "seat", "seat": "seat",
               "metro seat": "seat", "rock": "stone", "boulder": "stone"},
    "poses": {"lotus": "padmasana", "lotus pose": "padmasana", "meditating": "padmasana", "sukhasana": "padmasana",
              "reading": "reading-scroll", "reading scroll": "reading-scroll", "sitting on stone": "seated-stone",
              "seated on stone": "seated-stone", "on a rock": "seated-stone", "holding scroll": "standing-scroll"},
    "locations": {"school": "classroom", "college": "classroom", "class": "classroom", "house": "home",
                  "living room": "home", "ghar": "home", "cubicle": "office", "workplace": "office", "road": "street",
                  "market": "street", "bazaar": "street", "tapri": "street", "gali": "street", "bedroom": "night-room",
                  "jungle": "forest", "woods": "forest", "mandir": "temple", "haveli": "abandoned-house",
                  "ruins": "abandoned-house", "hallway": "dark-corridor", "corridor": "dark-corridor",
                  "terrace": "rooftop-sunrise", "roof": "rooftop-sunrise", "stadium": "track", "race": "track",
                  "hills": "mountains", "himalaya": "mountains", "metro": "street", "station": "street",
                  "train": "street", "bus": "street", "ashram": "temple", "ghat": "temple",
                  "hotel": "hotel_reception", "lobby": "hotel_reception", "reception": "hotel_reception",
                  "front-desk": "hotel_reception"},
    "actions": {"pass": "give", "hand over": "give", "hands": "give", "shake hands": "handshake",
                "embrace": "hug", "sit down": "sit", "sits": "sit", "stand up": "stand", "stands": "stand",
                "get up": "stand", "rise": "stand"},
}
PACE_WORDS = {"slow": 0.7, "slowly": 0.7, "stroll": 0.7, "normal": 1.0, "walk": 1.0, "brisk": 1.2, "fast": 1.4,
              "quick": 1.4, "hurry": 1.6, "run": 2.0, "running": 2.0, "sprint": 2.4}
COLOURS = {  # flat-style colour names (catalog `colours`)
    "red": "e0483a", "dark-red": "8a1f2b", "maroon": "6b1f2a", "orange": "f0a030", "saffron": "e3731e",
    "yellow": "f2c14e", "gold": "e8b830", "mustard": "c9b26a", "green": "2f9e6e", "dark-green": "1f5e3e",
    "olive": "6b7a3a", "teal": "2f9e8f", "cyan": "3a8fa0", "sky-blue": "7fb8e8", "blue": "3f7fd6",
    "navy": "2c3e66", "purple": "8a4fd1", "lavender": "b9a6e8", "pink": "e84a8a", "magenta": "d6457a",
    "brown": "7a4a28", "tan": "c68352", "beige": "f2e6c8", "cream": "f6efe0", "white": "f2f0ea", "grey": "6b6f7a",
    "light-grey": "b9c2c7", "dark-grey": "3a3a48", "charcoal": "2a2027", "black": "1b1214"}
WARDROBE = ["3f7fd6", "e0483a", "2f9e6e", "8a4fd1", "f0a030", "d6457a", "3a8fa0", "6b6f7a", "c9b26a", "2c3e66",
            "e3731e", "2f9e8f"]
PALETTES = {
    "comedy": {"sky": "bfe3f2", "wall": "f2e6c8", "floor": "c9a06a", "trim": "e0483a", "accent": "f2c14e",
               "dark": "3a3a48"},
    "horror": {"sky": "1c2433", "wall": "2a3240", "floor": "141a24", "trim": "3a4a5e", "accent": "b3202a",
               "dark": "0e1118"},
    "motivational": {"sky": "ffe29a", "wall": "f6d7a7", "floor": "b07a4a", "trim": "e3731e", "accent": "ffb300",
                     "dark": "4a2a1a"},
    "drama": {"sky": "c9d6e8", "wall": "e8dcc8", "floor": "9a7a5a", "trim": "6b4a3a", "accent": "d6457a",
              "dark": "2a2027"},
    "romance": {"sky": "f8c9d8", "wall": "f6e0e6", "floor": "c99a8a", "trim": "d6457a", "accent": "f2c14e",
                "dark": "4a2a3a"},
    "thriller": {"sky": "3a4a5e", "wall": "4a5462", "floor": "2a3038", "trim": "8a9aa8", "accent": "e0483a",
                 "dark": "14181e"},
    "kids": {"sky": "a6e0f8", "wall": "fff2c8", "floor": "f2b880", "trim": "3f7fd6", "accent": "e84a8a",
             "dark": "3a3a48"},
    "facts": {"sky": "1fa3a3", "wall": "10243e", "floor": "0a1a2e", "trim": "1fa3a3", "accent": "ffd23f",
              "dark": "081422"},
    "mythology": {"sky": "f6c77a", "wall": "f3d9a4", "floor": "c99a5a", "trim": "b5542a", "accent": "e8b83a",
                  "dark": "4a2410"},
}
LANG_SYN = {"hi": "hindi", "hin": "hindi", "hindi": "hindi", "en": "english", "eng": "english",
            "english": "english", "hg": "hinglish", "hinglish": "hinglish", "sa": "sanskrit",
            "sanskrit": "sanskrit", "text_hi": "hindi", "text_en": "english", "text_hg": "hinglish",
            "devanagari": "hindi"}
GENRE_SECONDS = {"comedy": 35, "horror": 40, "motivational": 30, "drama": 45, "romance": 40, "thriller": 40,
                 "kids": 30, "facts": 35, "mythology": 45}


def norm_word(v) -> str:
    return re.sub(r"\s+", " ", str(v).strip().lower().replace("_", " ").replace("-", " "))


def canon_hex(v) -> str | None:
    """'#E8483A', 'e8483a', '#fff', 0xe8483a -> 'e8483a'; None when not a colour."""
    if isinstance(v, bool) or v is None:
        return None
    s = str(v).strip().lower().lstrip("#")
    if re.fullmatch(r"[0-9a-f]{3}", s):
        s = "".join(c * 2 for c in s)
    return s if re.fullmatch(r"[0-9a-f]{6}", s) else None


# ------------------------------------------------------------------ live vocabulary
@dataclass
class Match:
    value: object          # what to use (None = unusable)
    how: str               # exact | normalised | synonym | fuzzy | contains | planned | default | none
    wanted: object = None  # the catalog value the author meant (planned: the planned value)
    stage: str | None = None


def _list_locations(mod) -> list[str]:
    try:
        return list(mod.list_locations(settings.root))
    except TypeError:          # an engine whose list_locations takes no root
        return list(mod.list_locations())


def _engine(name):
    from . import engine_bridge as eng
    try:
        return eng.get(name)
    except Exception:  # noqa: BLE001
        return None


def craft_version() -> int:
    """The craft version a NEW reel gets (engine presets.CRAFT_VERSION, IMPROVEMENTS.md S1): the single key that turns
    every improvement on. 2 when the engine cannot be read (the version this importer was written for)."""
    pm = _engine("presets")
    try:
        return int(getattr(pm, "CRAFT_VERSION", 2))
    except (TypeError, ValueError):
        return 2


class Vocab:
    """One snapshot of everything a pack may name. Built by live() (cached by the mtimes of the inputs)."""

    def __init__(self):
        v = {k: (list(x) if isinstance(x, (list, tuple)) else dict(x) if isinstance(x, dict) else x)
             for k, x in SNAP.items()}
        rig, framing, contact = _engine("rig"), _engine("framing"), _engine("contact")
        shots, schema, chars = _engine("shots"), _engine("schema"), _engine("characters")
        props, bgs, bg2, audio = _engine("props"), _engine("backgrounds"), _engine("bg2"), _engine("audio")

        def take(mod, attr, key, conv=list):
            try:
                x = getattr(mod, attr)
                if x:
                    v[key] = conv(x)
            except Exception:  # noqa: BLE001
                pass
        take(framing, "SIZES", "sizes")
        take(framing, "ANGLES", "angles")
        take(framing, "PARTS", "focus_parts")
        take(framing, "POV_MASKS", "pov_masks")
        if shots is not None:
            take(shots, "CAMERAS", "cameras")
            if "track" not in v["cameras"]:
                v["cameras"].append("track")
            take(shots, "TRANSITIONS", "transitions")
            take(shots, "POSITIONS", "positions")
            take(shots, "LOOKS", "looks")
            take(shots, "EFFECTS", "effects")
        if rig is not None:
            take(rig, "EXPR", "emotions")
            take(rig, "MOOD_ALIAS", "emotion_alias", dict)
            take(rig, "GESTURES", "gestures")
            take(rig, "HAIR_STYLES", "hair")
            take(rig, "TOPS", "tops")
            take(rig, "BOTTOMS", "bottoms")
            take(rig, "SHOES", "shoes")
            take(rig, "BUILDS", "builds")
            take(rig, "FACE_SHAPES", "face_shapes")
            take(rig, "MOUSTACHES", "moustaches")
        self.extra_syn: dict[str, dict[str, str]] = {}
        items_mod = _engine("items")
        if items_mod is not None:
            # Stage 0a item registry (engine/library/items): worn items, every item (placing), and each entry's
            # aliases as synonyms (jhaadu -> broom, specs -> glasses)
            try:
                v["worn"] = list(items_mod.worn_ids())
                v["items"] = list(items_mod.ids())
                # every item a cast `held:` draws (the scroll too; `held` stays the contact actions' items: a give
                # or throw cannot pass a scroll)
                v["held_all"] = list(items_mod.held_all())
                for fam, pool in (("held", set(items_mod.held_all())), ("worn", set(v["worn"])),
                                  ("items", set(v["items"]))):
                    self.extra_syn[fam] = {a: i for a, i in items_mod.library.alias_map("items").items()
                                           if i in pool and a != i}
            except Exception:  # noqa: BLE001
                pass
        marks_mod = _engine("marks")
        if marks_mod is not None:
            # Stage 0c face-mark switch (engine/marks.py): cast `marks:` names, their aliases as synonyms
            try:
                v["marks"] = list(marks_mod.MARKS)
                self.extra_syn["marks"] = {a: i for a, i in marks_mod.ALIASES.items() if i in v["marks"]}
            except Exception:  # noqa: BLE001
                pass
        clips_mod = _engine("clips")
        if clips_mod is not None:
            # Stage 0b action clips (engine/library/clips): one-person clips for a cast `do:` list, two-person verbs
            # for a shot `action: {clip: ..}`; each clip's aliases are synonyms (paani-peena -> drink)
            try:
                v["clips"] = [i for i in clips_mod.ids() if clips_mod.get(i)["kind"] != "verb"]
                v["clip_verbs"] = list(clips_mod.ids("verb"))
                amap = clips_mod.library.alias_map("clips")
                for fam, pool in (("clips", set(v["clips"])), ("clip_verbs", set(v["clip_verbs"]))):
                    self.extra_syn[fam] = {a: i for a, i in amap.items() if i in pool and a != i}
            except Exception:  # noqa: BLE001
                pass
        if contact is not None:
            take(contact, "ITEM_NAMES", "held")
            take(contact, "CHAIRS", "chairs")
            take(contact, "KINDS", "actions")
            take(contact, "TWO_HANDED", "two_handed", sorted)
        if rig is not None:
            take(rig, "HIDE_HELD", "two_handed", sorted)        # the gestures that leave no hand for a held item
        if schema is not None:
            take(schema, "SHOT_KEYS", "shot_keys", sorted)
            take(schema, "CAST_KEYS", "cast_keys", sorted)
            take(schema, "WALK_KEYS", "walk_keys", sorted)
            take(schema, "LANGUAGES", "languages")
            take(schema, "STYLES", "styles")
            if contact is None:
                take(schema, "HELD_ITEMS", "held")
        if chars is not None:
            take(chars, "ACCESSORIES", "accessories", dict)
            take(chars, "KINDS", "kinds")
            take(chars, "AGES", "ages")
            take(chars, "GENDERS", "genders")
            take(chars, "ANIMALS", "animals_engine")
            take(chars, "CREATURES", "creatures_engine")
            take(chars, "V2_KEYS", "v2_keys", sorted)
            try:
                v["skin_tones"] = {k: t[0] for k, t in chars.SKIN_TONES.items()}
            except Exception:  # noqa: BLE001
                pass
        take(props, "NAMES", "props")
        take(bgs, "NAMES", "backgrounds")
        v["ambience"] = list(AMBIENCE)
        take(_engine("sound"), "AMBIENCE", "ambience")
        try:
            v["details"] = {k: sorted(d) for k, d in bg2.DETAILS.items()}
        except Exception:  # noqa: BLE001
            pass
        take(audio, "SFX_TYPES", "sfx_types", lambda x: [t for t in x if t != "file"])
        take(audio, "INSTRUMENTS", "instruments")
        self.v = v
        self.engine_ok = schema is not None and hasattr(schema, "check_episode")
        pieces_mod = _engine("pieces")
        self.pieces = dict(PIECES)
        self.pieces_ready = False
        self.life = dict(LIFE)
        try:
            if pieces_mod is not None and getattr(pieces_mod, "PIECES", None):
                self.pieces = {k: dict(m) for k, m in pieces_mod.PIECES.items()}
                self.pieces_ready = True
                if getattr(pieces_mod, "LIFE", None):
                    self.life = {k: dict(m) for k, m in pieces_mod.LIFE.items()}
        except Exception:  # noqa: BLE001
            pass
        self._presets()
        self._data()
        self.planned = self._planned_table()

    # ---- presets / genres / sfx
    def _presets(self):
        self.presets: dict[str, dict] = {}
        d = settings.presets
        for p in sorted(d.glob("*.yaml")) if d.is_dir() else []:
            try:
                y = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
            except Exception:  # noqa: BLE001
                continue
            if isinstance(y, dict):
                self.presets[p.stem] = y
        if not self.presets:
            self.presets = {"comedy": {}}
        self.genres = sorted(self.presets)

    def preset_default_bg(self, genre: str) -> str:
        p = self.presets.get(genre) or {}
        bg = ((p.get("backgrounds") or {}).get("default")) if isinstance(p.get("backgrounds"), dict) else None
        if bg in self.v["backgrounds"]:
            return bg
        loc = (getattr(self, "locations", None) or {}).get(bg)
        return bg if loc and loc.get("status") == "ready" else "plain"

    def pacing(self, genre: str) -> dict:
        p = (self.presets.get(genre) or {}).get("pacing") or {}
        return {"min_seconds": p.get("min_seconds", 2.0), "lead_in": p.get("lead_in", 0.15),
                "tail": p.get("tail", 0.25)}

    def sfx(self, genre: str) -> dict:
        return dict((self.presets.get(genre) or {}).get("sfx") or {})

    def sfx_any(self) -> dict[str, tuple[str, dict]]:
        """{name: (genre, recipe)} over every preset (first genre wins)."""
        out = {}
        for g in self.genres:
            for n, r in self.sfx(g).items():
                out.setdefault(n, (g, r))
        return out

    # ---- data: characters, roster, domains, voices, locations, props
    def _data(self):
        from . import cast, reels, store
        try:
            ids = store.list_characters()
        except Exception:  # noqa: BLE001
            ids = []
        self.roster = cast.load_roster()
        self.characters: dict[str, dict] = {}
        for cid in ids:
            try:
                c = store.load_character(cid)
            except Exception:  # noqa: BLE001
                c = {"id": cid}
            self.characters[cid] = c if isinstance(c, dict) else {"id": cid}
        try:
            self.domains = reels.domains()
        except Exception:  # noqa: BLE001
            self.domains = []
        self.guests = _read_guests()
        self._sounds()
        self.voices = cast.library()
        self.my_voices = cast.load_my_voices()
        self.locations: dict[str, dict] = {}
        for name in self.v["backgrounds"]:
            self.locations[name] = {"id": name, "kind": "legacy", "status": "ready",
                                    "details": self.v["details"].get(name, [])}
        for sub, origin in (("", "engine"), ("_user", "pack")):
            d = settings.root / "locations" / sub if sub else settings.root / "locations"
            for p in sorted(d.glob("*.yaml")) if d.is_dir() else []:
                try:
                    y = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                except Exception:  # noqa: BLE001
                    continue
                if not isinstance(y, dict) or p.stem in self.locations:
                    continue
                kind = "images" if any(isinstance((y.get("layers") or {}).get(l), dict)
                                       and (y["layers"][l] or {}).get("image") for l in ("bg", "mg", "fg")) \
                    else "pieces"
                self.locations[p.stem] = {
                    "id": p.stem, "kind": kind, "origin": y.get("origin") or origin, "name": y.get("name"),
                    "path": str(p),
                    "tags": y.get("tags") or [], "fallback": y.get("fallback") or "plain",
                    "status": "ready" if self.location_engine_ready(p.stem) else "planned:G9",
                    "details": [pc.get("name") for l in (y.get("layers") or {}).values() if isinstance(l, dict)
                                for pc in l.get("pieces") or [] if isinstance(pc, dict) and pc.get("detail")
                                and pc.get("name")]}
        self.pack_props: dict[str, dict] = {}
        for sub in ("", "_user"):
            d = settings.root / "props" / sub if sub else settings.root / "props"
            for p in sorted(d.glob("*.yaml")) if d.is_dir() else []:
                try:
                    y = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
                except Exception:  # noqa: BLE001
                    continue
                if isinstance(y, dict) and p.stem not in self.pack_props:
                    self.pack_props[p.stem] = {"id": p.stem, "fallback": y.get("fallback") or "none",
                                               "held_like": y.get("held_like"), "status": "planned:G9",
                                               "origin": y.get("origin") or ("pack" if sub else "engine"),
                                               "path": str(p)}

    def _sounds(self):
        """My sounds (sounds/index.json under the data root) and the built-in sound ids (spec 6.1)."""
        S = _engine("soundlib")
        self.my_sounds: dict[str, dict] = {}
        self.builtin_sounds: list[str] = []
        if S is None:
            return
        try:
            for sid, e in sorted(S.index(settings.root).items()):
                self.my_sounds[sid] = {"name": e.get("name") or sid, "category": e.get("category"),
                                       "tags": list(e.get("tags") or []), "bake": S.bake_of(e),
                                       "ai_catalog": bool(e.get("ai_catalog")),
                                       "description": e.get("description") or ""}
            self.builtin_sounds = [b["id"] for b in S.builtins(settings.root) if not b.get("audition_only")]
        except Exception:  # noqa: BLE001
            pass

    def location_engine_ready(self, lid: str) -> bool:
        if lid in self.v["backgrounds"]:
            return True
        mod = _engine("locations")
        try:
            # the data root's own locations (pack locations live in locations/_user): never the engine's last
            # render context, which may not be set yet in this process
            names = getattr(mod, "NAMES", None) or (_list_locations(mod) if hasattr(mod, "list_locations") else [])
            return lid in names and "location" in self.v["shot_keys"]
        except Exception:  # noqa: BLE001
            return False

    # ---- planned values
    def _planned_table(self) -> list[dict]:
        ready_sets = {"emotions": set(self.v["emotions"]) | set(self.v["emotion_alias"]),
                      "gestures": set(self.v["gestures"]),
                      "held": set(self.v["held"]) | set(self.v.get("held_all") or ()),
                      "chairs": set(self.v["chairs"]), "cameras": set(self.v["cameras"]),
                      "transitions": set(self.v["transitions"]), "hair": set(self.v["hair"]),
                      "tops": set(self.v["tops"]), "bottoms": set(self.v["bottoms"]), "shoes": set(self.v["shoes"]),
                      "accessories": set(self.v["accessories"]), "shot_key": set(self.v["shot_keys"])}
        out = []
        for sec, val, stage, fb, note in PLANNED:
            if val in ready_sets.get(sec, set()):
                continue
            if sec == "characters" and val in self.characters:
                continue
            if sec in ("locations", "prop_text") and self.pieces_ready and "location" in self.v["shot_keys"]:
                continue
            if sec in ("focus", "background_people") and sec in self.v["shot_keys"] and "location" in self.v["shot_keys"]:
                continue
            out.append({"section": sec, "value": val, "stage": stage, "fallback": fb, "note": note})
        for lid, (stage, fb) in RESERVED["locations"].items():
            if lid not in self.locations or self.locations[lid]["status"] != "ready":
                out.append({"section": "reserved_locations", "value": lid, "stage": stage, "fallback": fb,
                            "note": "reserved: reference it, never define it"})
        return out

    def planned_value(self, section: str, value: str) -> dict | None:
        for p in self.planned:
            if p["section"] == section and p["value"] == value:
                return p
        return None

    def reserved_character(self, cid: str) -> str | None:
        st = RESERVED["characters"].get(cid)
        return st if st and cid not in self.characters else None

    def reserved_location(self, lid: str):
        r = RESERVED["locations"].get(lid)
        if r and not (lid in self.locations and self.locations[lid]["status"] == "ready"):
            return r
        return None

    # ---- lists by field
    def allowed(self, field: str) -> list[str]:
        v = self.v
        return {
            "emotions": list(dict.fromkeys(v["emotions"] + list(v["emotion_alias"]))),
            "gestures": v["gestures"], "sizes": v["sizes"], "angles": v["angles"], "cameras": v["cameras"],
            "transitions": v["transitions"], "held": v["held"], "chairs": v["chairs"], "actions": v["actions"],
            "worn": v.get("worn", []), "items": v.get("items", []),
            "clips": v.get("clips", []), "clip_verbs": v.get("clip_verbs", []), "marks": v.get("marks", []),
            "positions": list(v["positions"]), "hair": v["hair"], "tops": v["tops"], "bottoms": v["bottoms"],
            "shoes": v["shoes"], "builds": list(v["builds"]), "face_shapes": list(v["face_shapes"]),
            "moustaches": v["moustaches"], "accessories": list(v["accessories"]), "props": v["props"],
            "effects": v["effects"], "styles": v["styles"], "languages": v["languages"], "genres": self.genres,
            "kinds": v["kinds"], "ages": v["ages"], "genders": v["genders"], "instruments": v["instruments"],
            "poses": [], "backgrounds": v["backgrounds"], "skin_tones": list(v["skin_tones"]), "pieces": list(self.pieces), "life": list(self.life),
            "zones": ZONES, "zone_sizes": ZONE_SIZES, "ambience": v.get("ambience", AMBIENCE),
        }.get(field, [])

    def match(self, field: str, value, default=None, planned_section: str | None = None) -> Match:
        """exact -> normalised -> synonym -> planned -> fuzzy (>= 0.85, unique) -> word containment -> default."""
        allowed = self.allowed(field)
        psec = planned_section or field
        if value is None or isinstance(value, bool) or (isinstance(value, str) and not value.strip()):
            return Match(default, "default")
        s = str(value).strip()
        if s in allowed:
            return Match(s, "exact")
        low = s.lower()
        nw = norm_word(s)
        by_norm = {norm_word(a): a for a in allowed}
        if low in allowed:
            return Match(low, "normalised")
        if nw in by_norm:
            return Match(by_norm[nw], "normalised")
        syn = {norm_word(k): t for k, t in SYN.get(field, {}).items()}
        for k, t in (getattr(self, "extra_syn", {}) or {}).get(field, {}).items():
            syn.setdefault(norm_word(k), t)
        planned = {norm_word(p["value"]): p for p in self.planned if p["section"] == psec}
        cand = syn.get(nw)
        if cand is not None:
            if cand in allowed:
                return Match(cand, "synonym")
            p = planned.get(norm_word(cand))
            if p:
                return Match(p["fallback"], "planned", wanted=p["value"], stage=p["stage"])
        if nw in planned:
            p = planned[nw]
            return Match(p["fallback"], "planned", wanted=p["value"], stage=p["stage"])
        keys = list(by_norm) + list(syn)
        scores = sorted(((difflib.SequenceMatcher(None, nw, k).ratio(), k) for k in keys), reverse=True)
        if scores and scores[0][0] >= 0.85 and (len(scores) == 1 or scores[0][0] - scores[1][0] >= 0.05):
            k = scores[0][1]
            t = by_norm.get(k) or syn.get(k)
            if t in allowed:
                return Match(t, "fuzzy")
            p = planned.get(norm_word(t)) if t else None
            if p:
                return Match(p["fallback"], "planned", wanted=p["value"], stage=p["stage"])
        words = [w for w in re.split(r"[\s_\-/]+", low) if w]
        hits = set()
        for i in range(len(words)):
            for j in (i + 1, i + 2):
                if j <= len(words):
                    w = " ".join(words[i:j])
                    if w in by_norm:
                        hits.add(by_norm[w])
                    elif w in syn and syn[w] in allowed:
                        hits.add(syn[w])
                    elif w in planned:
                        hits.add(("planned", w))
                    elif w in syn and norm_word(syn[w]) in planned:
                        hits.add(("planned", norm_word(syn[w])))
        if len(hits) == 1:
            h = hits.pop()
            if isinstance(h, tuple):
                p = planned[h[1]]
                return Match(p["fallback"], "planned", wanted=p["value"], stage=p["stage"])
            return Match(h, "contains")
        return Match(default, "none")

    def item_nearest(self, value) -> tuple[str | None, str | None]:
        """Any registry item (engine/library/items) for a name, read exactly the way the engine reads a `props:`
        name (engine/items.resolve: id, alias, then the nearest id or alias) -> (id, "exact" | "alias" |
        "nearest") or (None, None)."""
        word = str(value).strip() if value is not None else ""
        if not word or not self.v.get("items"):
            return None, None
        items_mod = _engine("items")
        if items_mod is not None:
            try:
                return items_mod.resolve(word)
            except Exception:  # noqa: BLE001 - the vocabulary match below still answers
                pass
        m = self.match("items", word, None)
        if m.value is None or m.how in ("planned", "default", "none", "contains"):
            return None, None
        return m.value, ("exact" if m.how == "exact" else "alias" if m.how in ("normalised", "synonym")
                         else "nearest")

    def item_match(self, field: str, value) -> tuple[Match, str]:
        """A held / worn item name read the way the engine reads it (engine/items.resolve: ids, aliases, then the
        nearest id or alias) -> (Match, hint). A name the engine would not draw gets Match(None, "none") and a hint
        for the report: the item under another use ("'lolipop' is a worn item: wear: [lollipop]") or the nearest
        catalog names ("did you mean 'bottle'?")."""
        allowed = list(self.allowed(field))
        if field == "held" and self.v.get("held_all"):
            allowed = list(self.v["held_all"])        # the engine's held pool (items.held_all: the scroll too)
        word = str(value).strip() if value is not None else ""
        if not word:
            return Match(None, "none"), ""
        items_mod = _engine("items")
        other = {"held": "worn", "worn": "held"}.get(field)
        if items_mod is not None:
            # the engine's own reading first (engine/items.resolve_use): an exact name or alias of ANY item means
            # that item, a misspelling the closer of the nearest item and the nearest one of this use, so the
            # importer never picks what the engine would not draw (held: bell is not the belan)
            try:
                i, how = items_mod.resolve_use(word, allowed)
                if i:
                    return Match(i, "exact" if how == "exact" else "synonym" if how == "alias" else "fuzzy"), ""
                j = items_mod.other_use(word, allowed)
                if j and other and j in (self.v.get("held_all") or self.allowed(other) if other == "held"
                                         else self.allowed(other)):
                    use = f"wear: [{j}]" if other == "worn" else f"held: {j}"
                    return Match(None, "none"), f"'{j}' is a {other} item, not a {field} one: use {use}"
                if j:
                    return Match(None, "none"), (f"'{j}' is a placed item, not a {field} one: put it in the shot's "
                                                 f"props (props: [{{name: {j}}}], on a piece: add surface: counter)")
            except Exception:  # noqa: BLE001 - the vocabulary match below still answers
                items_mod = None
        if items_mod is None:
            m = self.match(field, value, None)
            if m.value is not None and m.how not in ("planned", "default", "none"):
                return m, ""
            by_norm = {norm_word(a): a for a in allowed}
            got = difflib.get_close_matches(norm_word(word), list(by_norm), n=1, cutoff=.72)
            if got:
                return Match(by_norm[got[0]], "fuzzy"), ""
        # a looser look at the catalog ids only (an alias that merely shares letters would mislead)
        by_norm = {norm_word(a): a for a in allowed}
        near = [by_norm[k] for k in difflib.get_close_matches(norm_word(word), list(by_norm), n=2, cutoff=.6)]
        if near:
            return Match(None, "none"), "did you mean " + " or ".join(f"'{x}'" for x in near) + "?"
        return Match(None, "none"), f"{field} items: {', '.join(allowed)}"

    # ---- characters
    def character_ids(self) -> list[str]:
        return sorted(self.characters)

    def char_name(self, cid: str) -> str:
        return str((self.characters.get(cid) or {}).get("name") or cid.title())

    def char_role(self, cid: str) -> str | None:
        return (self.roster.get(cid) or {}).get("role")

    def char_tags(self, cid: str) -> list[str]:
        return list((self.roster.get(cid) or {}).get("tags") or [])

    def domain(self, did: str | None) -> dict | None:
        return next((d for d in self.domains if d["id"] == did), None) if did else None

    def version(self) -> str:
        blob = json.dumps({"v": self.v, "genres": self.genres, "chars": sorted(self.characters),
                           "locs": sorted(self.locations), "planned": self.planned,
                           "voices": [e["id"] for e in self.voices], "pieces": sorted(self.pieces),
                           **({"sounds": sorted(self.my_sounds)} if getattr(self, "my_sounds", None) else {})},
                          sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:6]


def _read_guests() -> dict:
    p = settings.roster / "guests.yaml"
    try:
        d = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    except Exception:  # noqa: BLE001
        return {}
    g = d.get("guests") if isinstance(d, dict) else None
    return g if isinstance(g, dict) else {}


_cache: dict = {"sig": None, "v": None}
_lock = threading.RLock()


def _sig() -> tuple:
    root = settings.root
    parts = [str(root)]
    for sub in ("presets", "directions", "roster", "characters", "locations", "locations/_user", "props",
                "props/_user", "voices/library"):
        d = root / sub
        if d.is_dir():
            for p in sorted(d.iterdir()):
                if p.is_file():
                    try:
                        st = p.stat()
                        parts.append((sub, p.name, st.st_mtime_ns, st.st_size))
                    except OSError:
                        pass
    si = root / "sounds" / "index.json"
    if si.exists():
        st = si.stat()
        parts.append(("sounds", st.st_mtime_ns, st.st_size))
    mv = root / "voices" / "_my_voices.json"
    if mv.exists():
        parts.append(("mv", mv.stat().st_mtime_ns))
    eng_dir = settings.code / "engine"
    if eng_dir.is_dir():
        parts.append(tuple(sorted((p.name, p.stat().st_mtime_ns) for p in eng_dir.glob("*.py"))))
    import sys
    parts.append(id(sys.modules.get("engine.schema")))
    return tuple(parts)


def live() -> Vocab:
    sig = _sig()
    with _lock:
        if _cache["sig"] == sig and _cache["v"] is not None:
            return _cache["v"]
    v = Vocab()
    with _lock:
        _cache.update(sig=sig, v=v)
    return v


def clear() -> None:
    with _lock:
        _cache.update(sig=None, v=None)
