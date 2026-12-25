"""Export the reel pack catalog (docs/PACK_V3_SPEC.md 10): what an AI may use when it writes a reel pack.

Writes (deterministic: same inputs -> same bytes):
    pack_kit/catalog.json          machine-readable catalog
    pack_kit/CATALOG.md            human / AI readable lists; characters link to their pages
    pack_kit/characters/<id>.md    one design page per character (merged with characters/design/<id>.md)
    pack_kit/PASTE_INTO_AI.md      PROMPT.md + CATALOG.md + every character page: the one file to paste
    pack_kit/PASTE_SHORT.md        the same in at most 30 KB (for chats with a small paste limit)

    python tools/export_catalog.py [--root DIR] [--voices library.json] [--sounds index.json] [--design-dir DIR]
                                   [--check]

--root         data folder (characters/, presets/, directions/, roster/); default: the code folder
--voices       voices/library/library.json to list (voices are user data, not in git); when it is missing the voice
               list of the existing pack_kit/catalog.json is kept, so the check works in a checkout without voices
--sounds       sounds/index.json (My sounds, user data); only sounds shown in the AI catalog that may go into videos
               are listed. When the file is missing the list of the existing pack_kit/catalog.json is kept
--design-dir   characters/design (hand-written design files); a page whose design file is missing keeps the design
               section it already has
--check        write nothing; exit 1 when a file would change (tests/test_pack_kit.py)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parents[1]
KIT = CODE / "pack_kit"
SHORT_LIMIT = 30 * 1024
SCRIPT_HEAD = "# My script or idea\n\n(write or paste it here)"
DESIGN_BEGIN = "<!-- design notes (from characters/design/{cid}.md) -->"
DESIGN_END = "<!-- end design notes -->"


def _args(argv):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--root", default=None)
    ap.add_argument("--voices", default=None)
    ap.add_argument("--sounds", default=None)
    ap.add_argument("--design-dir", default=None)
    ap.add_argument("--check", action="store_true")
    return ap.parse_args(argv)


def _load_voices(path: Path | None, old: dict | None) -> list[dict]:
    if path and path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        rows = data.get("voices") if isinstance(data, dict) else data
        out = []
        for v in rows if isinstance(rows, list) else []:
            if not isinstance(v, dict) or not isinstance(v.get("id"), str):
                continue
            out.append({"id": v["id"], "name": v.get("name") or v["id"], "gender": v.get("gender"),
                        "age": v.get("age"), "style": v.get("style"), "language": v.get("language"),
                        "tags": [str(t) for t in v.get("tags") or []][:8],
                        "persona": v.get("persona") or v["id"].split("_")[0]})
        return sorted(out, key=lambda e: e["id"])
    return list((old or {}).get("voices") or [])


MY_SOUNDS_MAX_LINES = 120


def _load_sounds(path: Path | None, old: dict | None) -> list[dict]:
    """My sounds for the catalog: ai_catalog and bake yes only (copied / private sounds never), sorted by id."""
    if path and Path(path).is_file():
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = None
        from engine import soundlib
        rows = (data or {}).get("sounds") if isinstance(data, dict) else None
        out = []
        for sid, e in sorted((rows or {}).items()) if isinstance(rows, dict) else []:
            if not isinstance(e, dict) or not soundlib.ID_RE.match(str(sid)):
                continue
            if not e.get("ai_catalog") or soundlib.bake_of(e) != "yes":
                continue
            out.append({"id": sid, "name": str(e.get("name") or sid)[:60], "category": e.get("category"),
                        "tags": [str(t) for t in e.get("tags") or []][:8],
                        "description": str(e.get("description") or "")[:120]})
        return out
    return list((old or {}).get("my_sounds") or [])


def build(root: Path, voices_path: Path | None, design_dir: Path, sounds_path: Path | None = None) -> dict[str, str]:
    os.environ["REEL_STUDIO_ROOT"] = str(root)
    sys.path.insert(0, str(CODE))
    from app.api import pack_vocab as V
    from app.api.config import settings
    settings.root = root.resolve()
    V.clear()
    voc = V.live()
    old_cat = None
    if (KIT / "catalog.json").exists():
        try:
            old_cat = json.loads((KIT / "catalog.json").read_text(encoding="utf-8"))
        except ValueError:
            old_cat = None
    voices = _load_voices(voices_path, old_cat)
    my_sounds = _load_sounds(sounds_path, old_cat)
    vals = {f: voc.allowed(f) for f in ("emotions", "gestures", "sizes", "angles", "cameras", "transitions", "held",
                                        "chairs", "actions", "positions", "hair", "tops", "bottoms", "shoes",
                                        "builds", "face_shapes", "moustaches", "accessories", "skin_tones", "effects",
                                        "styles", "languages", "kinds", "ages", "genders", "instruments", "zones",
                                        "zone_sizes", "ambience")}
    from app.api.pack_model import PEOPLE_KINDS
    vals["two_handed"] = sorted(voc.v.get("two_handed") or [])
    vals["background_people"] = list(PEOPLE_KINDS)
    vals["background_people_poses"] = ["standing", "seated", "walking"]
    planned = [{"section": p["section"], "value": p["value"], "stage": p["stage"], "fallback": p.get("fallback"),
                "note": p.get("note") or ""} for p in voc.planned]
    genres = {}
    for g in voc.genres:
        genres[g] = {"default_location": voc.preset_default_bg(g), "sfx": sorted(voc.sfx(g)),
                     "seconds": V.GENRE_SECONDS.get(g, 35), "palette": V.PALETTES.get(g, {})}
    domains = [{"id": d["id"], "label": d.get("label") or d["id"], "genre": d.get("genre"),
                "languages": d.get("languages") or []} for d in sorted(voc.domains, key=lambda d: d["id"])]
    locations = []
    for lid in sorted(voc.locations):
        L = voc.locations[lid]
        if L.get("origin") == "pack":
            continue
        locations.append({"id": lid, "status": L["status"], "details": L.get("details") or []})
    for lid, r in sorted(V.RESERVED["locations"].items()):
        if not voc.reserved_location(lid):          # the engine draws it now (G9)
            continue
        locations.append({"id": lid, "status": f"planned:{r[0]}", "fallback": r[1], "reserved": True})
    chars = []
    for cid in sorted(voc.characters):
        c = voc.characters[cid]
        chars.append({"id": cid, "name": c.get("name") or cid.title(), "role": voc.char_role(cid),
                      "tags": voc.char_tags(cid), "kind": c.get("kind") or "human", "age": c.get("age"),
                      "gender": c.get("gender"), "page": f"characters/{cid}.md"})
    for cid, stage in sorted(V.RESERVED["characters"].items()):
        if cid not in voc.characters:
            chars.append({"id": cid, "name": cid.title(), "role": "Acharya (teacher)", "tags": ["chanakya_motivation"],
                          "kind": "human", "age": "old", "gender": "male", "page": f"characters/{cid}.md",
                          "status": f"planned:{stage}", "reserved": True})
    catalog = {
        "catalog": 1, "version": "", "reelpack": 3,
        "limits": {"reels": 12, "on_screen": 6, "new_characters": 12, "new_locations": 8, "lines": 120,
                   "text_chars": 300, "target_seconds": [10, 90]},
        "genres": genres, "domains": domains, "characters": chars,
        "voices": voices, "my_sounds": my_sounds, "values": vals, "locations": locations,
        "props": sorted(set(voc.allowed("props"))), "pieces": _pieces(voc.pieces or V.PIECES),
        "life": {k: {"params": dict((voc.life or V.LIFE)[k].get("params") or {})} for k in sorted(voc.life or V.LIFE)}, "colours": V.COLOURS, "planned": planned,
        "chanakya": {"emotions": V.CHANAKYA_EMOTIONS, "poses": V.CHANAKYA_POSES, "default_pose": "standing-scroll",
                     "default_held": "scroll", "stage": "G15"},
        "engine": engine_capabilities(root, voc),
    }
    import hashlib
    catalog["version"] = hashlib.sha256(json.dumps(catalog, ensure_ascii=False, sort_keys=True).encode(
        "utf-8")).hexdigest()[:6]
    files = {"catalog.json": json.dumps(catalog, ensure_ascii=False, indent=1, sort_keys=False) + "\n"}
    pages = {}
    for c in chars:
        pages[c["id"]] = character_page(c, voc, V, design_dir, voices)
    for cid, text in pages.items():
        files[f"characters/{cid}.md"] = text
    files["CATALOG.md"] = catalog_md(catalog)
    prompt = (KIT / "PROMPT.md").read_text(encoding="utf-8") if (KIT / "PROMPT.md").exists() else ""
    files["PASTE_INTO_AI.md"] = paste_full(prompt, files["CATALOG.md"], pages)
    files["PASTE_SHORT.md"] = paste_short(prompt, catalog)
    return files


# S17 (G13): every engine capability an episode can name, read from the live engine (format 2). Shape:
# {format, safe_box, text_min_px, beats, shot{...}, camera{...}, transitions{...}, cast{...}, actions{...},
#  fx_accents{...}, inserts{...}, physics{...}, sound{...}, presets{...}, direction{...}, keys{...}}
SOUND_EVENTS = [
    ("footstep", "every foot plant of a cast `walk:` (surface from the location floor)"),
    ("contact", "contact actions: contact-tap (give), contact-pat (hug), contact-plop (sit), contact-creak (chair)"),
    ("door-open", "a `door` prop whose `open` animates (creak)"),
    ("door-shut", "a `door` prop that closes (thud)"),
    ("phone-buzz", "a `phone` prop with `buzz:` (vibrate until that time)"),
    ("thunder", "a `lightning` prop flash"),
    ("hit", "a camera `shake` (and fx `pow` / `impact-star`)"),
    ("poof", "fx `dust-cloud`"),
    ("impact", "a physics body landing (sound by material)"),
    ("transition", "whip-pan whoosh, smash-cut hit (preset `direction.transition_sfx`)"),
    ("climax-hit", "the optional hit after the climax silence (`sound: {climax: {hit: ...}}`)"),
    ("sfx", "a written `sfx:` entry"),
]


def _pieces(src: dict) -> dict:
    """Every location piece the engine draws (live registry, G13), in the catalog shape of 10.1: family, params, and
    the seat / full_width flags when set."""
    out = {}
    for k in sorted(src):
        m = src[k]
        e = {"family": m.get("family"), "params": dict(m.get("params") or {})}
        for f in ("seat", "full_width"):
            if m.get(f):
                e[f] = True
        out[k] = e
    return out


def _surfaces() -> dict:
    """{location: [surface names]}: where `props: [{name, surface}]` can set an item (on the frame first)."""
    from engine import ROOT as EROOT, locations as L
    out = {}
    for lid in L.list_locations(EROOT):          # the library's own locations (not a pack's)
        loc = L.get(lid)
        sf = L.surfaces_of(loc) if loc else []
        if sf:
            on = [n for n, _k, x in sf if L.FRAME_X[0] <= x <= L.FRAME_X[1]]
            out[lid] = on + [f"{n} (off frame)" for n, _k, x in sf if n not in on]
    return out


def _screens_caps() -> dict:
    """Stage 0d screen registry (engine/library/screens): phone / TV / photo screens and where they go."""
    from engine import screens
    return {"ids": screens.ids(), "rows": screens.catalog_rows(),
            "where": {"pov": "shot `size: pov, pov: {mask: phone, of: <id>, screen: {screen: <id>, ...}}` (readable)",
                      "held": "cast `held: {item: phone, screen: {...}}` (text reads only in `size: insert` + "
                              "`focus: {who, part: item}`; `gesture: phone` holds it at the ear)",
                      "tv": "shot `bg: {tv: {screen: portrait, of: [<id>]}}` or `bg: {tv: [<id>]}`",
                      "frame": "shot `bg: {photo: [<id>, ...]}` (1-4 characters in the location's photo frame)"},
            "contacts": "episode `contacts: {<id>: <name> | {hinglish, hindi, english}, _by: {<owner>: {<id>: "
                        "<name>}}}` (default: the character's name)",
            "sounds": ["ringtone", "vibrate", "connect", "call-end", "msg-in", "msg-out", "ping", "pay-ok", "pay-fail"]}


def _items_caps() -> dict:
    """Stage 0a item registry (engine/library/items): what a cast can hold, wear and a shot can place."""
    from engine import items, library
    ent = items.load()
    return {"held": items.held_all(), "two_hand": items.two_hand_ids(),
            "worn": {i: ent[i]["attach"] for i in items.worn_ids()},
            "placed": [i for i in items.ids() if ent[i]["family"] == "placed"],
            "params": {i: dict(ent[i]["params"]) for i in items.ids() if ent[i]["params"]},
            "aliases": {i: list(ent[i]["aliases"]) for i in items.ids() if ent[i]["aliases"]},
            "summary": {i: ent[i]["summary"] for i in items.ids()},
            "states": {i: list(ent[i]["states"]) for i in items.ids() if ent[i]["states"]},
            "carry_side": [i for i in items.ids() if items.carry_side(i)],
            "strike": [i for i in items.ids() if items.strikes(i)],
            "surfaces": _surfaces(),
            "syntax": {"held": "held: bottle | held: {right: bottle, left: phone} | held: {item: mic, hand: left} | "
                               "held: {item: book, state: open} | held: {right: {item: ring-box, state: open}, "
                               "left: bouquet}",
                       "wear": "wear: [headphones, {item: cap, color: 1f6fd1}, {item: watch, hand: right}]",
                       "place": "props: [{name: matka, surface: table, at: -0.5}] or [{name: matka, x: 600, "
                                "y: 1000, scale: 1.2}]",
                       "piece": "location piece {piece: item, params: {item: matka, scale: 1}}"},
            "status": {i: ent[i]["status"] for i in items.ids()}, "registry": len(library.load("items"))}


def _clips_caps() -> dict:
    """Stage 0b action clips (engine/library/clips): timed one-person moves and loops, played gestures, two-person
    verbs, each with its sound cues on exact frames."""
    from engine import clips, library
    rows = clips.catalog()
    return {"rows": rows, "kinds": list(clips.KINDS), "do_keys": ["clip", "at", "dur", "times", "speed", "sfx"],
            "verb_keys": ["clip", "who", "roles", "at", "dur", "speed", "sfx"],
            "syntax": {"do": "cast `do: [drink, {clip: chew, at: 1.2s, dur: 2s}, {clip: wave, at: 3s}]` (one person; "
                             "any gesture name plays once with anticipation and settle)",
                       "verb": "shot `action: [{clip: slap, who: [pappu, bunty], at: 0.6s}]` (who: [first role, "
                               "second role]) or `roles: {slapper: pappu, victim: bunty}`; both people stay in the picture (a "
                               "line with one is framed as their two-shot, any mood)"},
            "registry": len(library.load("clips"))}


def _marks_caps() -> dict:
    """Stage 0c face-mark switch (engine/marks.py) and the back view on any shot."""
    from engine import marks
    al: dict[str, list] = {}
    for a, i in marks.ALIASES.items():
        al.setdefault(i, []).append(a)
    return {"ids": list(marks.MARKS), "summary": dict(marks.SUMMARY), "aliases": al,
            "syntax": {"marks": "cast `marks: tears` | `marks: [sweat, blush]` | `marks: [{mark: stars, start: 0.4s, "
                                "end: 2s}]` | `marks: none` (the mood's own mark off) | `marks: [-vein, sweat]`",
                       "back": "cast `back: true` (drawn from behind in any shot size; no face)"}}


EXAMPLES = {
    "held": "- {who: pappu, held: {right: bottle, left: phone}}",
    "held_state": "- {who: riya, held: {item: book, state: open}}",
    "wear": "- {who: bunty, wear: [headphones, {item: cap, color: \"1f6fd1\"}, {item: watch, hand: right}]}",
    "place": "props: [{name: matka, surface: table, at: -0.5}]",
    "do": "- {who: chintu, do: [drink, {clip: chew, at: 1.2s, dur: 2s}]}",
    "verb": "action: [{clip: slap, who: [mummy, pappu], at: 0.6s}]",
    "screen": "pov: {mask: phone, screen: {screen: incoming-call, caller: Boss}}",
    "marks": "- {who: pappu, mood: angry, marks: [tears, {mark: stars, start: 1s}]}",
    "back": "- {who: riya, back: true}",
}


def engine_capabilities(root: Path, voc) -> dict:
    from engine import (camera, contact, direction_check as dc, framing, fx, inserts, physics, presets, rig, schema,
                        sound, transitions)
    from engine import locations as L
    D = dc.DEFAULT_DIRECTION
    pre = {}
    for g in presets.list_presets(root):
        p = presets.load_preset(g, root)
        pre[g] = {"description": p.get("description") or "", "pacing": p.get("pacing") or {},
                  "direction": p.get("direction") or {}, "sfx": sorted(p.get("sfx") or {}),
                  "transitions": p.get("transitions"), "zoom_punch": p.get("zoom_punch"),
                  "craft": {k: v for k, v in presets.craft_settings(p, {"craft_version": presets.CRAFT_VERSION})
                            .items() if k != "version"}}
    return {
        "format": 2, "craft_version": presets.CRAFT_VERSION, "resolution": "1080x1920", "fps": [24, 30, 60], "design_space": [720, 1280],
        "safe_box": {"px": [round(v * 1.5) for v in L.SAFE_DU], "du": [round(v, 1) for v in L.SAFE_DU]},
        "text_min_px": D["text_min_px"],
        "beats": list(schema.BEATS),
        "shot": {"sizes": list(framing.SIZES), "angles": list(framing.ANGLES), "focus_parts": list(framing.PARTS),
                 "pov_masks": list(framing.POV_MASKS), "split_layouts": list(framing.SPLIT_LAYOUTS),
                 "lenses": list(framing.LENSES), "light": list(L.LIGHT_DIRS), "light_times": list(L.LIGHT_TIMES),
                 "size_bands": {k: {kk: list(vv) if isinstance(vv, tuple) else vv for kk, vv in b.items()}
                                for k, b in framing.BANDS.items()},
                 "grades": ["day", "dawn", "dusk", "night"]},
        "camera": {"moves": list(dict.fromkeys(["static", *camera.MAIN_MOVES, "shake", "whip-pan"])),
                   "defaults": camera.DEFAULTS, "keys": sorted(camera.KEYS)},
        "transitions": {"names": list(voc.allowed("transitions")), "v2": sorted(transitions.V2_TRANSITIONS),
                        "avoid": sorted(transitions.AVOID), "wipe_objects": list(transitions.WIPE_OBJECTS)},
        "cast": {"emotions": list(rig.EXPR), "emotion_alias": dict(rig.MOOD_ALIAS), "gestures": list(rig.GESTURES),
                 "two_handed": list(rig.HIDE_HELD), "held": list(contact.ITEM_NAMES),
                 "chairs": list(contact.CHAIRS), "looks": [x for x in schema.OPTIONS.get("looks") or [] if not x.startswith("at:")],
                 "positions": list(schema.OPTIONS.get("positions") or []), "walk_keys": sorted(schema.WALK_KEYS),
                 "react_keys": sorted(schema.REACT_KEYS)},
        "actions": {"verbs": list(contact.KINDS),
                    "keys": {"give": ["from", "to", "item", "at", "dur"],
                             "handshake": ["offer", "at", "hesitate", "bounces", "hold"],
                             "hug": ["at", "dur"], "sit": ["at", "dur", "chair"], "stand": ["at", "dur"],
                             "all": ["since", "sfx"]}},
        "fx_accents": {"ids": list(fx.LIFE), "parts": list(fx.PARTS), "sounds": dict(fx.SOUND),
                       "keys": sorted(fx.FX_KEYS)},
        "inserts": {"kinds": list(inserts.KINDS), "boxes": list(inserts.BOXES), "renderers": list(inserts.RENDERERS),
                    "keys": sorted(inserts.INSERT_KEYS)},
        "physics": {"items": list(physics.ITEMS), "keys": sorted(physics.PHYS_KEYS),
                    "body_keys": sorted(physics.BODY_KEYS)},
        "items": _items_caps(),
        "clips": _clips_caps(),
        "screens": _screens_caps(),
        "marks": _marks_caps(),
        "examples": dict(EXAMPLES),
        "sound": {"events": [{"kind": k, "from": d} for k, d in SOUND_EVENTS], "ambience": list(sound.AMBIENCE),
                  "surfaces": list(sound.SURFACES), "impact_materials": list(sound.IMPACT_TONE),
                  "stems": list(sound.STEMS), "snap": list(sound.SNAP_KINDS),
                  "shot_keys": sorted(sound.SHOT_SOUND_KEYS), "episode_keys": sorted(sound.EP_SOUND_KEYS),
                  "synth": list(schema.OPTIONS.get("sfx_types") or []),
                  "sfx_forms": ["{name, at}", "{file: sfx/<file>, at}", "{sound: <my sound id>, at, gain_db}"],
                  "instruments": list(schema.OPTIONS.get("instruments") or [])},
        "presets": pre,
        "direction": {"defaults": dict(D), "checklist": [{"id": c, "label": lab, "question": q, "checks": list(ids)}
                                                         for c, lab, q, ids in dc.CHECKLIST]},
        "keys": {"episode": sorted(schema.EPISODE_KEYS), "shot": sorted(schema.SHOT_KEYS),
                 "cast": sorted(schema.CAST_KEYS), "phase": sorted(schema.PHASE_KEYS),
                 "pane": sorted(schema.PANE_KEYS), "sfx": sorted(schema.SFX_KEYS), "beep": sorted(schema.BEEP_KEYS)},
        "shotlist": {"format": "video-direction skill §14", "lines": ["REEL", "Cast", "SHOT", "Frame", "Action",
                                                                     "Acting", "Camera", "Audio", "Extra"]},
    }


def _fmt_look(v2: dict) -> list[str]:
    out = []
    for k in ("height", "build", "skin"):
        if v2.get(k) is not None:
            out.append(f"- {k}: {v2[k]}")
    face = v2.get("face") or {}
    if face:
        out.append("- face: " + ", ".join(f"{k} {v}" for k, v in sorted(face.items()) if not isinstance(v, dict)))
    for part in ("hair", "top", "bottom", "shoes"):
        p = v2.get(part)
        if isinstance(p, dict):
            bits = [str(p.get("style") or "")] + [f"{k} #{v}" if re.fullmatch(r"[0-9a-fA-F]{6}", str(v)) else
                                                 f"{k} {v}" for k, v in sorted(p.items()) if k != "style"]
            out.append(f"- {part}: " + ", ".join(b for b in bits if b))
    acc = v2.get("accessories") or []
    if acc:
        out.append("- accessories: " + ", ".join(a if isinstance(a, str) else
                                                 ", ".join(f"{k} #{v}" for k, v in a.items()) for a in acc))
    return out


def character_page(c: dict, voc, V, design_dir: Path, voices: list[dict]) -> str:
    cid = c["id"]
    data = voc.characters.get(cid) or {}
    v2 = data.get("v2") or (V.CHANAKYA_STANDIN["v2"] if c.get("reserved") else {})
    lines = [f"# {c['name']} (`{cid}`)", ""]
    if c.get("reserved"):
        lines += [f"Status: planned for engine stage {c['status'].split(':')[1]}. Use the id `{cid}` in reels; do not "
                  f"define this character in a pack. Until then the Studio draws a temporary look.", ""]
    lines += [f"- role: {c.get('role') or '-'}", f"- tags: {', '.join(c.get('tags') or []) or '-'}",
              f"- kind: {c.get('kind') or 'human'}" + (f" ({data.get('species')})" if data.get("species") else ""),
              f"- age: {c.get('age') or '-'}", f"- gender: {c.get('gender') or '-'}"]
    pers = v2.get("personality") or data.get("description")
    if pers:
        lines.append(f"- personality: {pers}")
    if c.get("reserved"):
        planned_parts = [f"{p['value']} ({p['section']})" for p in voc.planned
                         if p["section"] in ("hair", "tops", "bottoms", "shoes", "accessories")]
        lines += ["", "## Look (temporary look until the engine stage; the real design is in the design notes)"]
        lines += _fmt_look(v2) + ["- planned parts: " + ", ".join(planned_parts)]
    else:
        lines += ["", "## Look (parts and colours)"] + (_fmt_look(v2) or ["- (legacy look)"])
    lines += ["", "## Voice"]
    vb = data.get("voice") if isinstance(data.get("voice"), dict) else {}
    if c.get("reserved"):
        lines.append("- picked in the Studio's Voices card (one voice for both twins); never a celebrity or actor voice")
    else:
        lines.append("- the character's own voice in the Studio (packs never change it)"
                     + (" (locked)" if vb.get("locked") else ""))
    lines += ["", "## Emotions and poses"]
    if cid == "chanakya":
        lines.append("- emotions (planned, G15): " + ", ".join(V.CHANAKYA_EMOTIONS)
                     + "; until then: " + ", ".join(f"{p['value']} -> {p['fallback']}" for p in voc.planned
                                                    if p["section"] == "emotions" and p["value"] in
                                                    V.CHANAKYA_EMOTIONS))
        lines.append("- poses (planned, G15): " + ", ".join(V.CHANAKYA_POSES) + " (default: standing-scroll)")
        lines.append("- also allowed today: every catalog emotion and gesture")
        lines.append("- default held prop: scroll (planned, G15; drawn as paper until then). Each reel gives the "
                     "scroll its own text: `held: {item: scroll, text: {hindi: [...], english: [...]}}`")
    else:
        lines.append("- emotions: every catalog emotion")
        lines.append("- poses: standing (default); `seated: true` with a catalog chair")
        lines.append("- default held prop: none")
    ref = design_dir / f"{cid}_ref.png"
    dfile = design_dir / f"{cid}.md"
    old_page = KIT / "characters" / f"{cid}.md"
    if not ref.exists() and not dfile.exists() and old_page.exists() and "## Reference image\n- characters/" in \
            old_page.read_text(encoding="utf-8"):
        lines += ["", "## Reference image", f"- characters/design/{cid}_ref.png"]   # data folder not here: keep
    else:
        lines += ["", "## Reference image", f"- characters/design/{cid}_ref.png" if ref.exists() else "- none"]
    head = "\n".join(lines) + "\n"
    if dfile.exists():
        body = dfile.read_text(encoding="utf-8").strip()
        body = re.sub(r"^# .*\n+", "", body, count=1)
        body = re.sub(r"^(#{1,5}) ", lambda m: "#" + m.group(1) + " ", body, flags=re.M)
        design = f"{DESIGN_BEGIN.format(cid=cid)}\n## Design notes\n\n{body}\n{DESIGN_END}\n"
    else:
        old = KIT / "characters" / f"{cid}.md"
        design = ""
        if old.exists():
            t = old.read_text(encoding="utf-8")
            b = t.find(DESIGN_BEGIN.format(cid=cid))
            e = t.find(DESIGN_END)
            if b >= 0 and e > b:
                design = t[b:e + len(DESIGN_END)] + "\n"
    return head + ("\n" + design if design else "")


def catalog_md(cat: dict) -> str:
    v = cat["values"]
    L = [f"# Reel Studio catalog (version {cat['version']})", "",
         "Use only these values. Anything else is replaced by the nearest value or dropped. Values marked "
         "*planned* are accepted and drawn with a fallback until that engine stage.", "",
         "## Characters (existing: use their ids, never redefine them)", ""]
    for c in cat["characters"]:
        st = " *planned*" if c.get("reserved") else ""
        L.append(f"- [{c['name']}]({c['page']}) `{c['id']}` · {c.get('role') or '-'} · "
                 f"{', '.join(c.get('tags') or []) or '-'}{st}")
    L += ["", "## Genres", ""]
    for g, d in cat["genres"].items():
        L.append(f"- `{g}`: default location `{d['default_location']}`, about {d['seconds']} s, sfx: "
                 + ", ".join(d["sfx"]))
    L += ["", "## Domains", ""]
    for d in cat["domains"]:
        L.append(f"- `{d['id']}` ({d['label']}): genre {d.get('genre') or '-'}, languages "
                 f"{', '.join(d['languages']) or 'any'}")
    L += ["", "## Locations", ""]
    for loc in cat["locations"]:
        extra = f" (planned {loc['status'].split(':')[1]}, drawn as `{loc['fallback']}` until then)" \
            if loc.get("reserved") else (f" details: {', '.join(loc['details'])}" if loc.get("details") else "")
        L.append(f"- `{loc['id']}`{extra}")
    L += ["", "## Values", ""]
    for k in ("emotions", "gestures", "sizes", "angles", "cameras", "transitions", "held", "chairs", "actions",
              "positions", "styles", "languages", "effects", "instruments", "ambience"):
        L.append(f"- {k}: " + ", ".join(f"`{x}`" for x in v[k]))
    L.append("- two-hand gestures (no `held` item is drawn while they play; with `held` use a one-hand gesture, "
             "which the free hand makes; `texting` / `hold` show one item): "
             + ", ".join(f"`{x}`" for x in v["two_handed"]))
    L.append("- background_people kind: " + ", ".join(f"`{x}`" for x in v["background_people"]) + "; pose: "
             + ", ".join(f"`{x}`" for x in v["background_people_poses"]))
    L += ["", "## Looks (for new characters)", ""]
    for k in ("kinds", "ages", "genders", "builds", "face_shapes", "skin_tones", "hair", "tops", "bottoms", "shoes",
              "moustaches", "accessories"):
        L.append(f"- {k}: " + ", ".join(f"`{x}`" for x in v[k]))
    L.append("- colours: hex `rrggbb` or a name: " + ", ".join(f"`{k}`" for k in cat["colours"]))
    L += ["", "## Location pieces (new locations)", ""]
    for k, p in cat["pieces"].items():
        params = ", ".join(f"{n}: {('/'.join(map(str, t)) if isinstance(t, list) else t)}"
                           for n, t in (p.get("params") or {}).items())
        L.append(f"- `{k}` ({p.get('family')}){' full width' if p.get('full_width') else ''}"
                 + (" seat" if p.get("seat") else "") + (f": {params}" if params else ""))
    L.append("- `seat: true` only on pieces marked seat; a line sits there with `seated: true, chair: seat`")
    L.append("- zones: " + ", ".join(f"`{z}`" for z in v["zones"]) + "; sizes: "
             + ", ".join(f"`{z}`" for z in v["zone_sizes"]))
    L.append("- life: " + ", ".join(f"`{k}`" for k in cat["life"]))
    L += engine_md(cat.get("engine") or {})
    L += my_sounds_md(cat.get("my_sounds") or [])
    L += ["", "## Voices (library ids for new characters)", ""]
    for e in cat["voices"]:
        L.append(f"- `{e['id']}`: {e.get('gender') or '-'}, {e.get('age') or '-'}, {e.get('style') or '-'}, "
                 f"{e.get('language') or '-'}")
    if not cat["voices"]:
        L.append("- (ask with `voice: {want: {gender, age, style}}`)")
    L += ["", "## Planned (accepted now, drawn with a fallback until the stage)", ""]
    for p in cat["planned"]:
        L.append(f"- {p['section']} `{p['value']}` ({p['stage']}) -> {p.get('fallback') or 'left out'}")
    return "\n".join(L) + "\n"


def my_sounds_md(rows: list[dict]) -> list[str]:
    L = ["", "## My sounds (the owner's library: write sfx: [{sound: <id>, at: \"1.2s\", gain_db: -3}])", ""]
    if not rows:
        return L + ["- (none yet)"]
    if len(rows) <= MY_SOUNDS_MAX_LINES:
        for e in rows:
            tags = ", ".join(e.get("tags") or [])
            desc = f": {e['description']}" if e.get("description") else ""
            L.append(f"- `{e['id']}` — {e['name']} ({e.get('category')}{'; ' + tags if tags else ''}){desc}")
        return L
    by: dict[str, list[str]] = {}
    for e in rows:
        by.setdefault(str(e.get("category")), []).append(e["id"])
    for c in sorted(by):
        ids = by[c]
        line = f"- {c} ({len(ids)}): "
        shown = []
        for i in ids:
            if len(line) + len(", ".join(shown + [i])) > 1500:
                break
            shown.append(i)
        L.append(line + ", ".join(f"`{i}`" for i in shown) + (" ..." if len(shown) < len(ids) else ""))
    return L


def _screens_md(sc: dict, ls) -> list[str]:
    if not sc:
        return []
    return ["- screens (phone, TV, photo frame; names from the reel, Latin or Devanagari): " + "; ".join(
                f"`{r['id']}` ({', '.join(f'{k}' + ('*' if 'required' in v else '') for k, v in r['params'].items())}"
                f"; aka {', '.join(r['aliases'][:3])})" for r in sc["rows"]) + " (* required)",
            "- where a screen goes: " + "; ".join(f"{k}: {v}" for k, v in sc["where"].items()),
            "- caller names: " + sc["contacts"] + "; phone sounds (automatic): " + ls(sc["sounds"])]


def _items_md(it: dict, ls) -> list[str]:
    if not it:
        return []
    return ["- held items (one per hand: `held: {right: .., left: ..}`): " + ls(it["held"])
            + "; carried in both hands: " + ls(it["two_hand"]),
            "- worn items (`wear: [..]` per shot): " + ", ".join(f"`{i}` ({a})" for i, a in it["worn"].items()),
            "- placed items (shot `props: [{name, surface: <piece>, at}]` or `{name, x, y}`): any item; only placed: "
            + ls(it["placed"]),
            "- item states (`held: {item: book, state: open}`, also in `wear` / `props`; the first is the look in a "
            "hand): " + "; ".join(f"`{i}`: {' / '.join(st)}" for i, st in (it.get("states") or {}).items()),
            "- carried at the side, arm down (no gesture needed; `hold` / `texting` keep it down, an open umbrella's "
            "shaft beside the face): " + ls(it.get("carry_side") or []),
            "- raised to hit with `gesture: fist` (the hand holding it rises beside the head; any other gesture "
            "leaves it at the waist): " + ls(it.get("strike") or []),
            "- surfaces to set an item on (`props: [{name, surface: <one of these>}]`; a missing counter / desk / "
            "table / stall is replaced by another one of these, none at all: not drawn): "
            + "; ".join(f"`{k}`: {', '.join(v)}" for k, v in (it.get("surfaces") or {}).items()),
            "- what each item is: " + "; ".join(f"`{i}`: {sm}" for i, sm in (it.get("summary") or {}).items()
                                                 if sm and i not in ("debris",)),
            "- item aliases: " + "; ".join(f"`{i}`: {', '.join(a)}" for i, a in it["aliases"].items())]


def _clips_md(cl: dict, ls) -> list[str]:
    if not cl:
        return []
    rows = cl["rows"]

    def row(r):
        x = f"`{r['id']}`"
        bits = []
        if r.get("roles"):
            bits.append(" > ".join(r["roles"]))
        if r.get("item"):
            bits.append(f"with {r['item']}")
        if r.get("aliases"):
            bits.append("aka " + ", ".join(r["aliases"][:3]))
        return x + (f" ({'; '.join(bits)})" if bits else "")
    one = [r for r in rows if r["kind"] in ("move", "gesture")]
    loops = [r for r in rows if r["kind"] == "loop"]
    verbs = [r for r in rows if r["kind"] == "verb"]
    return ["- action clips, one person (cast `do:`; " + cl["syntax"]["do"] + "): one-off " + ", ".join(map(row, one))
            + "; loops (repeat to `dur`, `times`, or the shot end): " + ", ".join(map(row, loops)),
            "- two-person clips (" + cl["syntax"]["verb"] + "): " + ", ".join(map(row, verbs)),
            "- what each clip is: " + "; ".join(f"`{r['id']}`: {r['summary']}" for r in rows)]


def _marks_md(mk: dict, ls) -> list[str]:
    if not mk:
        return []
    return ["- face marks on any mood (" + mk["syntax"]["marks"] + "): " + "; ".join(
                f"`{m}`: {mk['summary'][m]}" + (f" (aka {', '.join(mk['aliases'][m][:3])})" if mk["aliases"].get(m)
                                                 else "") for m in mk["ids"]),
            "- back view: " + mk["syntax"]["back"]]


def _examples_md(ex: dict) -> list[str]:
    if not ex:
        return []
    return ["- examples (one line each): " + "; ".join(f"{k}: `{v}`" for k, v in ex.items())]


def engine_md(e: dict) -> list[str]:
    if not e:
        return []

    def ls(xs):
        return ", ".join(f"`{x}`" for x in xs)
    sb = e["safe_box"]
    L = ["", "## Engine (format 2: what an episode can name)", "",
         f"- output {e['resolution']}, design space {e['design_space'][0]}x{e['design_space'][1]} (1 du = 1.5 px); "
         f"safe box x {sb['px'][0]}-{sb['px'][2]}, y {sb['px'][1]}-{sb['px'][3]} px; text at least "
         f"{e['text_min_px']:g} px",
         "- beats: " + ls(e["beats"]),
         "- sizes: " + ls(e["shot"]["sizes"]) + "; angles: " + ls(e["shot"]["angles"]),
         "- focus parts: " + ls(e["shot"]["focus_parts"]) + "; pov masks: " + ls(e["shot"]["pov_masks"])
         + "; split: " + ls(e["shot"]["split_layouts"]) + "; lenses: " + ls(e["shot"]["lenses"]),
         "- light: " + ls(e["shot"]["light"]) + "; grades: " + ls(e["shot"]["grades"]),
         "- camera moves: " + ls(e["camera"]["moves"]),
         "- transitions: " + ls(e["transitions"]["names"]) + " (avoid " + ls(e["transitions"]["avoid"]) + ")",
         "- emotions: " + ls(e["cast"]["emotions"]) + "; aliases: "
         + ", ".join(f"`{k}`->`{v}`" for k, v in e["cast"]["emotion_alias"].items()),
         "- gestures: " + ls(e["cast"]["gestures"]),
         "- held: " + ls(e["cast"]["held"]) + "; chairs: " + ls(e["cast"]["chairs"]),
         "- looks: " + ls(e["cast"]["looks"]) + ", `at:<id>`; positions: " + ls(e["cast"]["positions"]),
         "- actions: " + "; ".join(f"`{v}` ({', '.join(e['actions']['keys'][v])})" for v in e["actions"]["verbs"]),
         "- fx accents: " + ls(e["fx_accents"]["ids"]) + "; insert kinds: " + ls(e["inserts"]["kinds"])
         + "; insert boxes: " + ls(e["inserts"]["boxes"]),
         "- physics items: " + ls(e["physics"]["items"]),
         *_items_md(e.get("items") or {}, ls),
         *_clips_md(e.get("clips") or {}, ls),
         *_screens_md(e.get("screens") or {}, ls),
         *_marks_md(e.get("marks") or {}, ls),
         *_examples_md(e.get("examples") or {}),
         "- sound events (automatic): " + "; ".join(f"`{x['kind']}` ({x['from']})" for x in e["sound"]["events"]),
         "- ambience: " + ls(e["sound"]["ambience"]) + "; surfaces: " + ls(e["sound"]["surfaces"])
         + "; impact materials: " + ls(e["sound"]["impact_materials"]),
         "- synth sfx: " + ls(e["sound"]["synth"]) + "; music instruments: " + ls(e["sound"]["instruments"]),
         f"- craft version {e.get('craft_version', 1)}: the importer writes `craft_version: "
         f"{e.get('craft_version', 1)}` on every NEW reel, which turns on the genre craft numbers (rhythm, hook, edit "
         "budget, loop default, caption mode, craft); a pack never writes it and an existing reel keeps its own",
         "- genre rhythm (avg/max shot, max gap, end tail, s) and loop default: " + "; ".join(
             f"`{g}` ({p['craft']['rhythm']['avg_shot']}/{p['craft']['rhythm']['max_shot']}, "
             f"{p['craft']['rhythm']['max_gap']}, {p['craft']['rhythm']['tail']}, loop {str(p['craft']['loop']).lower()})"
             for g, p in e["presets"].items() if p.get("craft")),
         "- genre presets (direction keys): " + "; ".join(f"`{g}` ({', '.join(sorted(p['direction'])) or '-'})"
                                                        for g, p in e["presets"].items()),
         "- direction checklist: " + "; ".join(f"{c['label']}: {c['question']}" for c in e["direction"]["checklist"])]
    return L


def paste_full(prompt: str, catalog: str, pages: dict) -> str:
    parts = [prompt.strip(), "", "---", "", catalog.strip(), "", "---", "", "# Character pages", ""]
    for cid in sorted(pages):
        parts += [pages[cid].strip().replace("# ", "## ", 1), ""]
    parts += ["---", "", SCRIPT_HEAD]
    return "\n".join(parts) + "\n"


def paste_short(prompt: str, cat: dict) -> str:
    v = cat["values"]
    if "<!-- /long -->" in prompt:      # only the marked part (shots mode) is left out of the short paste
        core = re.sub(r"\n?<!-- long -->.*?<!-- /long -->\n?", "\n", prompt, flags=re.S).strip()
    else:
        core = prompt.split("<!-- long -->")[0].strip()
    L = [core, "", "---", "", f"# Catalog (short, version {cat['version']})", ""]
    L.append("characters: " + "; ".join(f"{c['id']} ({c.get('role') or '-'}{', planned' if c.get('reserved') else ''})"
                                         for c in cat["characters"]))
    L.append("genres: " + "; ".join(f"{g} (sfx {', '.join(d['sfx'])})" for g, d in cat["genres"].items()))
    L.append("domains: " + ", ".join(d["id"] for d in cat["domains"]))
    L.append("locations: " + ", ".join(loc["id"] + ("*" if loc.get("reserved") else "") for loc in cat["locations"]))
    for k in ("emotions", "gestures", "sizes", "angles", "cameras", "transitions", "held", "chairs", "actions",
              "positions", "styles", "kinds", "ages", "genders", "builds", "skin_tones", "face_shapes", "hair",
              "tops", "bottoms", "shoes", "accessories", "ambience", "two_handed", "background_people"):
        L.append(f"{k}: " + ", ".join(v[k]))
    L.append("colours: quoted hex \"rrggbb\" or " + ", ".join(cat["colours"]))
    L.append("life: " + ", ".join(cat["life"]))
    L.append("pieces: " + ", ".join(k + ("(seat)" if p.get("seat") else "") for k, p in cat["pieces"].items()))
    L.append("zones: " + ", ".join(v["zones"]))
    cl = (cat.get("engine") or {}).get("clips") or {}
    if cl:
        L.append("clips (cast do: [<clip>, {clip, at, dur}]): " + ", ".join(r["id"] for r in cl["rows"]
                                                                          if r["kind"] != "verb")
                 + "; two-person (action: [{clip, who: [a, b], at}]): "
                 + ", ".join(r["id"] for r in cl["rows"] if r["kind"] == "verb"))
    scr = (cat.get("engine") or {}).get("screens") or {}
    if scr:
        L.append("screens (pov / held phone, tv, photo): " + ", ".join(scr["ids"]))
    it = (cat.get("engine") or {}).get("items") or {}
    if it:
        L.append("held items (held: x | {right: x, left: y}): " + ", ".join(it["held"]) + "; worn (wear: [..]): "
                 + ", ".join(it["worn"]) + "; placed only (props: [{name, surface}]): " + ", ".join(it["placed"]))
    mk = (cat.get("engine") or {}).get("marks") or {}
    if mk:
        L.append("face marks (marks: [..], any mood; none = mood's own off): " + ", ".join(mk["ids"])
                 + "; back view: back: true")
    L.append("voices: " + ", ".join(e["id"] for e in cat["voices"]))
    ms = cat.get("my_sounds") or []
    if ms:
        counts: dict[str, int] = {}
        for e in ms:
            counts[str(e.get("category"))] = counts.get(str(e.get("category")), 0) + 1
        L.append(f"My sounds: {len(ms)} (" + ", ".join(f"{k} {v}" for k, v in sorted(counts.items(),
                                                                                    key=lambda kv: -kv[1]))
                 + "); write sfx {sound: <id>, at, gain_db}; ids in CATALOG.md")
    else:
        L.append("My sounds: none yet")
    L.append("planned (ok to use, fallback until the stage): " + ", ".join(
        f"{p['value']}" for p in cat["planned"] if not p["value"].startswith(("<", "*")) and " " not in p["value"]))
    L.append("Chanakya (`chanakya`, planned G15): emotions " + ", ".join(cat["chanakya"]["emotions"]) + "; poses "
             + ", ".join(cat["chanakya"]["poses"]) + "; holds a scroll whose text each reel gives per language.")
    L += ["", "---", "", SCRIPT_HEAD]
    text = "\n".join(L) + "\n"
    while len(text.encode("utf-8")) > SHORT_LIMIT and len(L) > 8:
        L.pop(-6)
        text = "\n".join(L) + "\n"
    return text


def main(argv=None) -> int:
    a = _args(argv if argv is not None else sys.argv[1:])
    root = Path(a.root).resolve() if a.root else CODE
    voices = Path(a.voices) if a.voices else root / "voices" / "library" / "library.json"
    design = Path(a.design_dir) if a.design_dir else root / "characters" / "design"
    snds = Path(a.sounds) if a.sounds else root / "sounds" / "index.json"
    files = build(root, voices, design, snds)
    changed = []
    for rel, text in sorted(files.items()):
        p = KIT / rel
        cur = p.read_text(encoding="utf-8") if p.exists() else None
        if cur != text:
            changed.append(rel)
            if not a.check:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
    if a.check:
        if changed:
            print("pack_kit is out of date: " + ", ".join(changed) + " (run python tools/export_catalog.py)")
            return 1
        print("pack_kit is up to date")
        return 0
    print(("updated: " + ", ".join(changed)) if changed else "pack_kit is up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
