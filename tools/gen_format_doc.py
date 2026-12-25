"""Regenerate the auto-generated parts of EPISODE_FORMAT.md from the engine (schema, framing, rig, contact, sound,
direction_check, shotlist), the presets and the example episode.

    app-env/bin/python tools/gen_format_doc.py          # rewrite in place
    app-env/bin/python tools/gen_format_doc.py --check  # exit 1 if the doc is out of date

Generated blocks (between `<!-- NAME:BEGIN ... -->` and `<!-- NAME:END -->`):
    RULES     the video-direction skill rules as the engine measures them (numbers from direction_check)
    SAFEBOX   the platform safe box and readable text size
    CHECKLIST the direction checklist (skill §17) the Studio shows
    SCHEMA    every key the engine reads, set by set
    OPTIONS   every allowed value (format 1 and format 2)
    SHOTLIST  the example episode as shot-list text (skill §14)
    CLIPS     the action clips (engine/library/clips: one-person moves and loops, two-person verbs)
    EXAMPLE   the complete example episode (samples/v2_college_comedy.yaml)
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

from engine import (camera, contact, direction_check, framing, fx, inserts, physics, presets, rig,  # noqa: E402
                    schema, shotlist, sound)
from engine import locations as locations_mod  # noqa: E402
from engine import items as items_mod  # noqa: E402
from engine import screens as screens_mod  # noqa: E402
from engine import clips as clips_mod  # noqa: E402
from engine import marks as marks_mod  # noqa: E402

DOC = ROOT / "EPISODE_FORMAT.md"
EXAMPLE = ROOT / "samples" / "v2_college_comedy.yaml"
LABELS = [
    ("genres", "Genres (`genre:`; one per presets/<name>.yaml)"),
    ("languages", "Languages (`language:`)"),
    ("styles", "Line styles (`style:` on spoken shots)"),
    ("shot_types", "Shot types (`type:`)"),
    ("backgrounds", "Backgrounds (`background:`; format 1 names, format 2 maps them onto locations)"),
    ("moods", "Moods (`cast[].mood`, format 1)"),
    ("gestures", "Gestures (`cast[].gesture`, format 1)"),
    ("gesture_sides", "Gesture side (`cast[].gesture_side`)"),
    ("looks", "Look directions (`cast[].look`; or [x, y] with x,y in -1..1)"),
    ("positions", "Named positions (`cast[].position`)"),
    ("cameras", "Camera moves (`camera:`)"),
    ("transitions", "Transitions (`transition:`)"),
    ("props", "Props (`props[].name`)"),
    ("visual_effects", "Visual effects (`effects[].name`)"),
    ("audio_effects", "Voice effects (`effects[].name`, change the line's audio)"),
    ("sfx_types", "Synth sfx types (usable directly as `sfx[].name` with params)"),
    ("instruments", "Music instruments (`music.instrument`)"),
    ("eases", "Eases (animations)"),
    ("kinds", "Character kinds (`kind:`)"),
    ("animals", "Animals (`species:` when kind: animal)"),
    ("creatures", "Creatures (`species:` when kind: creature)"),
    ("ages", "Ages (`age:`)"),
    ("genders", "Genders (`gender:`)"),
    ("face_shapes", "Face shapes (`face_shape:`)"),
    ("skin_tones", "Skin tones (`skin:`; or any hex colour, or {base, shade, light})"),
    ("hair_styles", "Hair styles (`hair.style`)"),
    ("clothes", "Clothes (`clothes.style`)"),
    ("accessories", "Accessories (`accessories:`; name or {name, color})"),
    ("svara_speakers", "Svara voice speakers (`voice.speaker`)"),
    ("caption_positions", "Caption positions (preset `captions.position`)"),
    ("fx_accents", "FX accents (`fx[].id`, format 2)"),
    ("insert_kinds", "Data insert kinds (`insert.kind`, format 2)"),
    ("physics_items", "Physics items (`physics.bodies[].item`, format 2)"),
    ("beats", "Story beats (`beat:`, format 2)"),
]


def v2_options():
    """Format-2 value lists that are not in schema.OPTIONS: (label, values)."""
    return [
        ("Moods (`cast[].mood`, format 2; `grin`, `shock`, `thinking`, `shy` are aliases)",
         list(rig.EXPR) + list(rig.MOOD_ALIAS)),
        ("Gestures (`cast[].gesture`, format 2)", list(rig.GESTURES)),
        ("Two-hand gestures (no `held` item is drawn while they play; `texting` and `hold` show one item)",
         list(rig.HIDE_HELD)),
        ("Shot sizes (`size:`, format 2)", framing.SIZES),
        ("Camera angles (`angle:`, format 2)", framing.ANGLES),
        ("Focus parts (`focus: {who, part}`)", framing.PARTS),
        ("POV masks (`pov.mask`)", framing.POV_MASKS),
        ("Split layouts (`split.layout`)", framing.SPLIT_LAYOUTS),
        ("Camera lenses (`camera.lens`)", framing.LENSES),
        ("Camera main moves (format 2, one per shot)", list(camera.MAIN_MOVES) + ["static", "shake", "whip-pan"]),
        ("Locations (`location:` / `background:`, format 2; locations/<id>.yaml)",
         list(locations_mod.list_locations(ROOT))),
        ("Key light (`light:`)", list(locations_mod.LIGHT_DIRS)),
        ("Held items (`cast[].held`: a name, `{right: <item>, left: <item>}` for one item per hand, or "
         "`{item, hand}`; `scroll` takes a mapping {item: scroll, text: ...}; items carried in both hands: "
         + ", ".join(items_mod.two_hand_ids()) + ")",
         list(dict.fromkeys(list(contact.ITEM_NAMES) + list(schema.V2_HELD_ITEMS)))),
        ("Worn items (`cast[].wear`, format 2: a list of names or {item, <param>: value}; `watch` takes "
         "`hand: right`)", [f"{i} ({items_mod.get(i)['attach']})" for i in items_mod.worn_ids()]),
        ("Item states (`state:` in a held / wear / place mapping, `held: {item: book, state: open}`; the first "
         "one is the look in a hand when none is given)",
         [f"{i}: {' | '.join(items_mod.get(i)['states'])}" for i in items_mod.ids() if items_mod.get(i)["states"]]),
        ("Items carried at the side (`carry: side`: held with no gesture or with `hold` / `texting`, the arm "
         "hangs down; a state under `lift:` is held at the chest beside the head instead)",
         [i + (f" (lift: {', '.join(items_mod.get(i)['lift'])})" if items_mod.get(i).get("lift") else "")
          for i in items_mod.ids() if items_mod.carry_side(i)]),
        ("Items raised to hit (`strike: true`: `gesture: fist` raises it in its own hand beside the head)",
         [i for i in items_mod.ids() if items_mod.strikes(i)]),
        ("Surfaces per location (`props: [{name, surface: <name>}]`; a piece name, or its kind)",
         [f"{lid}: {', '.join(n for n, _k, _x in locations_mod.surfaces_of(locations_mod.get(lid)))}"
          for lid in locations_mod.list_locations(ROOT)
          if locations_mod.get(lid) and locations_mod.surfaces_of(locations_mod.get(lid))]),
        ("Placed items (`props: [{name, surface: <piece name>, at: -1..1}]`, `{name, x, y, scale}`, shot "
         "`bg: {place: [...]}`, location `place:` or the `item` piece; any registry item)", list(items_mod.ids())),
        ("Screens (`pov: {mask: phone, screen: {screen: <id>, ...}}`, `held: {item: phone, screen: ...}`, "
         "`bg: {tv: ...}`, `bg: {photo: [ids]}`; params, * = required)",
         [f"{r['id']} ({', '.join(k + ('*' if 'required' in v else '') for k, v in r['params'].items())})"
          for r in screens_mod.catalog_rows()]),
        ("Face marks (`cast[].marks`, format 2: any mark on any mood, `none` / `-<mark>` turn the mood's own off, "
         "`{mark, start, end}` for a time window; aliases such as aansu, dizzy, neend are read as the nearest mark)",
         [f"{m} ({marks_mod.SUMMARY[m]})" for m in marks_mod.MARKS]),
        ("Scroll keys (`cast[].scroll`: an open scroll in both hands; text: a line, a list or "
         "{hindi: [...], english: [...]})", sorted(schema.SCROLL_KEYS)),
        ("Body poses (`cast[].pose`, format 2)", list(schema.CAST_POSES)),
        ("Detail tiers (`v2.detail`; `high` = realistic proportions and a detailed face, engine/hd.py)",
         list(rig.DETAIL)),
        ("Chairs (`cast[].chair`, `sit` action)", list(contact.CHAIRS)),
        ("Contact actions (`action:` verbs)", list(contact.KINDS)),
        ("Walk keys (`cast[].walk`)", sorted(schema.WALK_KEYS)),
        ("Ambience beds (`sound: {ambience: ...}`)", list(sound.AMBIENCE) + ["none"]),
        ("Footstep surfaces (from the location's floor)", list(sound.SURFACES)),
        ("Physics impact materials", list(sound.IMPACT_TONE)),
        ("Sound snap kinds (`sound: {snap: [...]}`)", list(sound.SNAP_KINDS)),
        ("Insert boxes (`insert.box`)", list(inserts.BOXES)),
        ("Insert renderers (`insert.renderer`)", list(inserts.RENDERERS)),
        ("FX anchor parts (`fx[].part`)", list(fx.PARTS)),
        ("Look parts: v2 hair (`v2.hair.style`)", list(rig.HAIR_STYLES)),
        ("Look parts: v2 tops (`v2.top.style`)", list(rig.TOPS)),
        ("Look parts: v2 bottoms (`v2.bottom.style`)", list(rig.BOTTOMS)),
        ("Look parts: v2 shoes (`v2.shoes.style`)", list(rig.SHOES)),
        ("Look parts: v2 builds (`v2.build`)", list(rig.BUILDS)),
        ("Look parts: v2 moustaches (`v2.face.moustache`)", list(rig.MOUSTACHES)),
    ]


def options_block():
    opts = schema.refresh_options(ROOT)
    out = []
    for key, label in LABELS:
        out.append(f"**{label}:** " + ", ".join(f"`{v}`" for v in opts[key]))
        out.append("")
    for label, vals in v2_options():
        out.append(f"**{label}:** " + ", ".join(f"`{v}`" for v in dict.fromkeys(vals)))
        out.append("")
    out.append("**Named sound effects per genre preset (`sfx[].name`):**")
    out.append("")
    for g in presets.list_presets(ROOT):
        p = presets.load_preset(g, ROOT)
        out.append(f"- `{g}`: " + ", ".join(f"`{n}`" for n in sorted(p.get("sfx", {}))))
    out.append("")
    out.append("**Library sounds (`sfx[].sound`):** `builtin.<genre>.<name>` (a named sound of any genre preset "
               "above, e.g. `builtin.horror.creak` in a comedy reel), `builtin.synth.<type>` (a synth type), or a My "
               "sounds id (the owner's own library: the Sounds button in the Studio, `docs/SOUNDS.md`; ids are "
               "listed in pack_kit/CATALOG.md under My sounds). This document never lists the owner's library.")
    out.append("")
    out.append("**Genre direction blocks (`presets/<genre>.yaml` `direction:`; genre values live only there):**")
    out.append("")
    for g in presets.list_presets(ROOT):
        d = presets.load_preset(g, ROOT).get("direction") or {}
        out.append(f"- `{g}`: " + (", ".join(f"`{k}`" for k in sorted(d)) or "(engine defaults)"))
    out.append("")
    out.append("**Genre craft numbers (`presets/<genre>.yaml`; used only with `craft_version: 2`):**")
    out.append("")
    for g in presets.list_presets(ROOT):
        c = presets.craft_settings(presets.load_preset(g, ROOT), {"craft_version": presets.CRAFT_VERSION})

        def fm(d):
            return ", ".join(f"{k} {'null' if v is None else str(v).lower() if isinstance(v, bool) else v}"
                             for k, v in d.items())
        out.append(f"- `{g}`: rhythm {{{fm(c['rhythm'])}}}; hook {{{fm(c['hook'])}}}; edit_budget "
                   f"{{{fm(c['edit_budget'])}}}; loop {str(c['loop']).lower()}; captions.mode {c['captions_mode']}; "
                   f"craft {{{fm(c['craft'])}}}")
    out.append("")
    out.append("**Characters shipped in characters/:** " + ", ".join(
        f"`{c}`" for c in __import__("engine.characters", fromlist=["x"]).list_characters(ROOT)))
    return "\n".join(out)


KEY_SETS = [
    ("EPISODE_KEYS", "Episode (top level)"),
    ("SHOT_KEYS", "Shot (`shots[]`)"),
    ("CAST_KEYS", "Cast entry (`shots[].cast[]`)"),
    ("REACT_KEYS", "Group reaction (`react:`)"),
    ("WALK_KEYS", "Walk (`cast[].walk`)"),
    ("PHASE_KEYS", "Phase (`phases[]`)"),
    ("PANE_KEYS", "Split pane (`split.panes[]`)"),
    ("SFX_KEYS", "Sound effect (`sfx[]`)"),
    ("BEEP_KEYS", "Beep (`beep[]`)"),
]


def schema_block():
    out = ["Every key the engine reads, set by set (any other key is reported as unknown):", ""]
    for name, label in KEY_SETS:
        out.append(f"- **{label}:** " + ", ".join(f"`{k}`" for k in sorted(getattr(schema, name))))
    extra = [("Camera (`camera:` mapping)", sorted(camera.KEYS)),
             ("Shot sound (`sound:` on a shot)", sorted(sound.SHOT_SOUND_KEYS)),
             ("Episode sound (`sound:` on the episode)", sorted(sound.EP_SOUND_KEYS)),
             ("Climax (`sound: {climax: {...}}`)", sorted(sound.CLIMAX_KEYS)),
             ("Insert (`insert:`)", sorted(inserts.INSERT_KEYS)),
             ("Physics block (`physics:`)", sorted(physics.PHYS_KEYS)),
             ("Physics body (`physics.bodies[]`)", sorted(physics.BODY_KEYS)),
             ("FX accent (`fx[]`)", sorted(fx.FX_KEYS))]
    for label, keys in extra:
        out.append(f"- **{label}:** " + ", ".join(f"`{k}`" for k in keys))
    return "\n".join(out)


def _pct(v):
    return f"{v * 100:g} %"


def rules_block():
    D = direction_check.DEFAULT_DIRECTION
    b = framing.BANDS
    return "\n".join([
        "Rules of the video-direction skill, with the numbers the direction checker (`engine/direction_check.py`) "
        "measures. A genre can change a number in `presets/<genre>.yaml` under `direction:`.",
        "",
        "1. **Story in beats.** Write the core in one line (who wants what, what goes wrong, the twist), design the "
        "hook and the last shot first, then mark each shot's `beat:` (" + ", ".join(f"`{x}`" for x in schema.BEATS)
        + "). One spoken line = one shot; one action or emotion per shot.",
        f"2. **Hook (0-3 s).** Start in the middle of trouble: movement on frame 1, a face at least "
        f"{_pct(D['frame1_face'])} of the height (or an object / insert card at least {_pct(D['frame1_object'])} of "
        "the frame) and an unanswered question. No title card, greeting or slow establishing shot.",
        "3. **Rhythm.** Argument, chase and punchlines 0.6-1.8 s a shot; normal dialogue 1.5-2.5 s; establishing "
        "1-2 s; a suspense hold up to 4 s with something moving. Something visible changes at least every "
        f"{D['still_window_s']:g} s. Cut on an action, a speaker change, a key word, a sound, a reaction or a reveal.",
        f"4. **Neighbouring shots differ** in size or angle (or the face size by at least {D['neighbour_face_ratio']}x);"
        " never cut between two near-identical frames.",
        f"5. **Punchline / scare:** {D['punch_pause_min']:g}-1 s of stillness (no voice, the camera still) before it "
        f"hits, and a reaction within {D['reaction_window']:g} s after it (a listener's mood changes, a silent "
        "reaction shot, `beat: reaction` or a `react:` wave). A `beat: punchline` or `scare` shot gets the pause as "
        "its `lead_in` automatically (preset `direction.punch_pause`, default 0.5 s).",
        "6. **Camera:** one main move per shot (a `shake:` accent may be added); push-ins 5-12 %; punch-ins on at "
        f"most {_pct(D['punch_share'])} of the shots. Sizes are framed to bands: full face "
        f"{_pct(b['full']['face'][0])}-{_pct(b['full']['face'][1])} of the height, medium "
        f"{_pct(b['medium']['face'][0])}-{_pct(b['medium']['face'][1])}, close-up "
        f"{_pct(b['close-up']['face'][0])}-{_pct(b['close-up']['face'][1])}.",
        "7. **World:** a location with background life and a foreground layer; characters look at each other and "
        "keep their sides (the 180-degree rule; `cross: true` for a deliberate cross).",
        "8. **Contact:** hands and objects touch exactly (`action:` verbs, `held:`); feet stay on the floor.",
        "9. **Acting:** every mood change is acted (anticipate, act, overshoot, settle); emotion shows without "
        "dialogue; listeners react with the mouth closed; nobody is ever frozen.",
        "10. **Sound:** the voice is loudest (others at least 6 LU under it), ambience per location, a sound for every "
        f"visible action, silence before the biggest moment (`sound: {{climax: true}}`), master at {D['lufs']:g} LUFS "
        f"(true peak <= {D['true_peak']:g} dBTP).",
        f"11. **Ending:** end on the peak (`cliffhanger`, `climax`, `punchline`, ...), then stop within "
        f"{D['end_tail_s']:g} s of the last voice or sound. Part 2+ opens with a recap of at most {D['recap_max_s']:g}"
        f" s (`beat: recap`). A looping ending (`loop: true` or `sentence`) must match frame 1 (SSIM >= "
        f"{D['loop_ssim']:g}); a sentence loop's last line also runs on into line 1.",
        f"12. **Text:** captions are off by default (`captions: false`); any text on screen (a caption, an insert "
        f"card, a `pow` word) is at least {D['text_min_px']:g} px at 1080x1920 and inside the safe box.",
        "13. **Genre:** tone, swearing, colours, music, sfx and genre numbers come from the genre preset; never "
        "assume comedy. Original characters, music and art only; recorded sounds only from My sounds (copied "
        "ones become cues, never part of the video).",
    ])


def safebox_block():
    x0, y0, x1, y1 = (round(v * 1.5) for v in locations_mod.SAFE_DU)
    dx0, dy0, dx1, dy1 = (round(v) for v in locations_mod.SAFE_DU)
    D = direction_check.DEFAULT_DIRECTION
    return "\n".join([
        "| | output px (1080x1920) | design units (720x1280) |",
        "|---|---|---|",
        f"| platform safe box (Instagram Reels and YouTube Shorts UI kept clear) | x {x0}-{x1}, y {y0}-{y1} | "
        f"x {dx0}-{dx1}, y {dy0}-{dy1} |",
        f"| readable text (font size, em box) | at least {D['text_min_px']:g} px | at least "
        f"{D['text_min_px'] / 1.5:.1f} |",
        "",
        "Faces, the hand of a key-action gesture, held objects, insert cards, captions and `pow` words stay inside "
        "the box (`safe: false` on a cast entry lets a face leave it on purpose). The bottom 672 px hold the caption "
        "and buttons of the apps, the right 130 px the like / share column.",
    ])


def checklist_block():
    out = ["| item | question | checks |", "|---|---|---|"]
    for cid, label, q, ids in direction_check.CHECKLIST:
        out.append(f"| {label} | {q} | " + ", ".join(f"`{i}`" for i in ids) + " |")
    return "\n".join(out)


def shotlist_block():
    raw = yaml.safe_load(EXAMPLE.read_text(encoding="utf-8"))
    return "```\n" + shotlist.to_text(raw).rstrip() + "\n```"


def example_block():
    text = EXAMPLE.read_text(encoding="utf-8").strip()
    return "```yaml\n" + text + "\n```"


def clips_block():
    rows = clips_mod.catalog()
    kind_txt = {"move": "one-off", "gesture": "played gesture", "loop": "loop", "verb": "two-person"}
    out = ["| clip | kind | what it shows | item / roles | aliases |", "|---|---|---|---|---|"]
    for r in sorted(rows, key=lambda r_: (["move", "gesture", "loop", "verb"].index(r_["kind"]), r_["id"])):
        extra = " > ".join(r["roles"]) if r.get("roles") else (r.get("item") or "")
        t = f"{r['dur']:g} s" if "dur" in r else f"cycle {r['cycle']:g} s"
        out.append(f"| `{r['id']}` | {kind_txt[r['kind']]} ({t}) | {r['summary']} | {extra} | "
                   f"{', '.join(r.get('aliases') or [])} |")
    return "\n".join(out)


BLOCKS = (("RULES", rules_block), ("SAFEBOX", safebox_block), ("CHECKLIST", checklist_block),
          ("SCHEMA", schema_block), ("OPTIONS", options_block), ("SHOTLIST", shotlist_block),
          ("EXAMPLE", example_block), ("CLIPS", clips_block))


def render(doc):
    for name, fn in BLOCKS:
        a, b = f"<!-- {name}:BEGIN (generated by tools/gen_format_doc.py) -->", f"<!-- {name}:END -->"
        i, j = doc.index(a) + len(a), doc.index(b)
        doc = doc[:i] + "\n" + fn() + "\n" + doc[j:]
    return doc


if __name__ == "__main__":
    cur = DOC.read_text(encoding="utf-8")
    new = render(cur)
    if "--check" in sys.argv:
        sys.exit(0 if new == cur else 1)
    DOC.write_text(new, encoding="utf-8")
    print("updated", DOC)
