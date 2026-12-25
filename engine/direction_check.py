"""Direction checker (video-direction skill §17): automatic checks on an episode, its telemetry and its video.

    report = check(episode, video=None, telemetry=None, root=ROOT)
    python tools/direction_check.py EPISODE [--video V] [--telemetry T] [--json OUT]

Telemetry comes from the render's sidecar (`<video>.direction.json`). Without one, a dry run builds it from the
episode (the same scene code, nothing drawn): layout, camera and character boxes, but no prop boxes. Without a
video, the pixel, format and loudness checks report "not-checked". The skill's last checklist line says to state
what could not be checked, so every item of §17 is listed, with the stage that will automate it.

Status values: pass | warn | fail | info | manual | not-checked.
Thresholds come from DEFAULT_DIRECTION (the skill's own numbers) merged with presets/<genre>.yaml `direction:`.
"""
import math
import re
import subprocess
from pathlib import Path

import cairo
import numpy as np

from . import ROOT, W, H
from . import output as output_mod, telemetry as tel_mod, metrics, framing, presets as presets_mod, loop_end

DEFAULT_DIRECTION = {
    "punch_share": 0.30,            # §5: punch-ins on at most this share of shots
    "safe_zone_frames": 3,          # a face may leave the zone for at most this many frames
    "frame1_motion": 1.5,           # §2: mean abs diff (0-255) frame 0 -> 2 at 270x480 grey
    "still_window_s": 1.0,          # §3: something visible changes at least every second
    "still_diff": 0.25,             # mean abs diff below which two frames count as identical
    "lufs": -14.0, "lufs_tol": 1.0, "true_peak": -1.5,
    "neighbour_face_ratio": 1.3,    # §3 / S5: same size and angle across a cut needs this face-height change
    "neighbour_ssim": 0.7,          # S5: SSIM across a cut must stay below this (270x480 grey)
    "flat_roll_deg": 0.5,           # S5: a non-dutch angle keeps the horizon level (except a shake)
    # S17 checklist (skill §3, §13, §17; docs/PLATFORM_SPECS.md; docs/REPO_EVAL.md 4c)
    "punch_pause_min": 0.4,         # §3: 0.4-1 s of stillness (no voice) before the punchline / scare hits
    "punch_still_zoom": 0.004,      # stillness: camera zoom change per frame at most this (relative)
    "punch_still_px": 4.0,          # stillness: camera / face centre move per frame at most this (output px)
    "reaction_window": 1.0,         # §3: a reaction within this many seconds after the punchline
    "end_tail_s": 1.0,              # §13: stop within 1 s after the last event
    "recap_max_s": 2.0,             # §13: part 2+ opens with a recap of at most 2 s
    "loop_ssim": 0.6,               # §13: loop ending: last frame like the first
    "text_min_px": 56.0,            # readable text: font size (em) at least this many output px
    "limb_pop_px": 40.0,            # G15: an elbow / knee moving this much further than its hand / foot in a frame
    "frame1_face": 0.18,            # §2 / gap analysis: frame 1 shows a face >= 18 % of the height ...
    "frame1_object": 0.15,          # ... or an object / insert >= 15 % of the frame area
}
PUNCH_BEATS = ("punchline", "scare")
PEAK_BEATS = ("climax", "cliffhanger", "punchline", "scare", "gag", "fact", "turn")
READABLE_TEXT = ("caption", "insert", "fx", "prop", "hook", "screen")

# §17 items that later stages automate (id, question, stage); S17 automated the last two
PENDING = []
MANUAL = [("watched", "Watch the full video with sound, then check the frame strip (a person must tick this)")]
# The skill's §17 checklist (plus the platform items) as the Studio shows it: (id, short label, question, check ids)
CHECKLIST = [
    ("frame1", "Frame 1", "Does frame 1 stop a scroll with sound off?", ["frame1_motion", "frame1_subject", "hook"]),
    ("shots_differ", "Shots differ", "Is every shot different from the one before?",
     ["neighbour_shots", "shot_sizes", "angles", "zoom_punch", "camera_moves", "transitions"]),
    ("always_moving", "Always moving", "Any frame with nothing happening for more than 1 second?",
     ["no_still_second", "acting"]),
    ("eyelines", "Eyelines", "Do characters look at each other correctly and keep their sides?",
     ["eyelines", "head_turn", "cast_visibility"]),
    ("world", "World", "Are location, background life and foreground present?",
     ["layers", "set_clear", "set_lines", "track", "prop_continuity"]),
    ("contact", "Contact", "Do hands and objects actually touch?",
     ["contact", "feet_on_floor", "feet_on_ground", "foot_slide", "walk", "limbs_attached", "limb_pops",
      "height_ratio"]),
    ("emotion", "Emotion", "Does emotion show without dialogue?", ["emotion", "lipsync"]),
    ("punchline", "Punchline", "Is the punchline or scare preceded by a pause and followed by a reaction?",
     ["punchline", "climax_silence"]),
    ("ending", "Ending", "Does the ending make the viewer want the next part?", ["ending", "rhythm"]),
    ("safe_box", "Safe box", "Faces, key action and text inside the platform safe box?",
     ["safe_zone_skill", "safe_zone_platform", "key_action_safe", "text_safe_box", "insert_faces",
      "arms_in_frame"]),
    ("text_size", "Text size", "Readable text at least 56 px, no captions unless asked?", ["text_size", "captions"]),
    ("sound", "Sound", "Voice loudest, a sound for every action, -14 LUFS?",
     ["loudness", "voice_loudest", "action_sounds", "ambience"]),
    ("format", "Format", "1080x1920, H.264 High + AAC 48 kHz stereo?", ["output_format"]),
    ("watched", "Watched", "Watched in full with sound, frame strip checked?", ["watched"]),
]
STATUS_RANK = {"fail": 5, "warn": 4, "pass": 3, "info": 2, "not-checked": 1, "manual": 0}


def _item(cid, title, status, value=None, detail="", items=None):
    return {"id": cid, "title": title, "status": status, "value": value, "detail": detail, "items": items or []}


def direction_settings(preset):
    d = dict(DEFAULT_DIRECTION)
    if isinstance(preset, dict) and isinstance(preset.get("direction"), dict):
        d.update(preset["direction"])
    return d


# ------------------------------------------------------------------ telemetry without rendering
def dry_telemetry(episode, root=ROOT, durs=None, fps=None, resolution=None, only=None):
    """Telemetry from the scene code without drawing pixels. durs: shot lengths (s); default = preview lengths
    (dialogue length estimate), as used for previews before any audio exists. only: shot indexes to run (the
    others are framed as part of the episode but their frames are skipped; frame numbers stay the episode's)."""
    from . import render, shots as shots_mod
    R = render.prepare(episode, root, fps, resolution)
    spec = R["out"]
    durs = list(durs) if durs is not None else render.preview_lengths(R)
    data = tel_mod.header(R, spec, durs)
    data["renderer_version"] = render.RENDERER_VERSION
    data["dry_run"] = True
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    n = 0
    for i, d in enumerate(durs):
        if only is not None and i not in only:
            n += int(round(d * spec.fps))
            continue
        for f in range(int(round(d * spec.fps))):
            t = f / spec.fps
            c = cairo.Context(surf)
            c.scale(spec.scale, spec.scale)
            rec = {"_scale": spec.scale, "_size": (spec.width, spec.height)}
            m = .5 if R["shots"][i].get("speaker") else 0.0
            shots_mod.build_scene(c, R, i, t, d, m, rec)
            data["frames"].append(render._clean_record(rec, i, t, n))
            n += 1
    data["events"] = [dict(e, f=r["f"]) for r in data["frames"] for e in r.get("events", [])]
    return data


# ------------------------------------------------------------------ checks
def _zone_px(frac, w, h):
    return (frac[0] * w, frac[1] * h, frac[2] * w, frac[3] * h)


def _outside(b, z):
    return b[0] < z[0] - .5 or b[1] < z[1] - .5 or b[2] > z[2] + .5 or b[3] > z[3] + .5


def faces_out_of_zone(tel, zone_frac, key="face", max_frames=3, skip_entering=False, skip_walking=False):
    """-> {(shot_index, who): frames_out} for faces whose box leaves the zone for more than max_frames frames.

    S5 camera framing: a face the camera framed off the frame on purpose (`offscreen`), the back of the
    over-the-shoulder foreground figure (`back`) and the face of an ECU / insert subject are exempt; for the last,
    the framed feature (`key`: eyes, mouth, hand or item) must stay in the zone instead."""
    w, h = tel["width"], tel["height"]
    z = _zone_px(zone_frac, w, h)
    counts = {}
    for fr in tel["frames"]:
        if (fr.get("cam") or {}).get("snap"):
            continue                 # S13: a snap zoom out's tight start crops the frame on purpose
        for ch in fr.get("chars", []):
            if skip_entering and ch.get("enter"):
                continue
            if skip_walking and ch.get("enter") and (ch.get("walk") or {}).get("moving"):
                continue
            if ch.get("opacity", 1) <= 0.05:
                continue
            if ch.get("offscreen") or ch.get("back"):
                continue
            if _outside(ch["key"] if ch.get("key") else ch[key], z):
                counts.setdefault((fr["s"], ch["id"]), set()).add(fr["f"])
    return {k: len(v) for k, v in counts.items() if len(v) > max_frames}


def check_safe_zone_skill(tel, ds):
    """Baseline measure of the gap analysis: skill zone (face top >= 12 % H, bottom <= 75 % H, right <= 88 % W)
    on layout boxes (camera removed), faces out for more than 3 frames, except while a walker (S6) is on its way
    in or out (an enter/exit move keeps the G1 baseline: it counts)."""
    bad = faces_out_of_zone(tel, tel_mod.SKILL_ZONE_FRAC, "face_layout", int(ds["safe_zone_frames"]),
                            skip_walking=True)
    shots = sorted({s for s, _ in bad})
    items = [{"shot": tel["shots"][s]["id"], "who": who, "frames": n} for (s, who), n in sorted(bad.items())]
    st = "pass" if not bad else "fail"
    return _item("safe_zone_skill", "Faces inside 12-75 % of the height, right edge <= 88 % (layout, skill §1)", st,
                 {"faces": len(bad), "shots": len(shots), "of_shots": len(tel["shots"])},
                 f"{len(bad)} face(s) out of the zone in {len(shots)} of {len(tel['shots'])} shots", items)


def check_safe_zone_platform(tel, ds):
    """PLATFORM_SPECS safe box (x 65-950, y 269-1248 at 1080x1920) on screen boxes (camera applied), except
    while an enter/exit move is running."""
    bad = faces_out_of_zone(tel, tel_mod.SAFE_BOX_FRAC, "face", int(ds["safe_zone_frames"]), skip_entering=True)
    shots = sorted({s for s, _ in bad})
    items = [{"shot": tel["shots"][s]["id"], "who": who, "frames": n} for (s, who), n in sorted(bad.items())]
    return _item("safe_zone_platform", "Faces inside the platform safe box (screen, PLATFORM_SPECS)",
                 "pass" if not bad else "fail", {"faces": len(bad), "shots": len(shots)},
                 f"{len(bad)} face(s) out of the safe box in {len(shots)} of {len(tel['shots'])} shots", items)


def check_feet_on_floor(tel, ds):
    """Format 2: every standing character's feet on or below the location's stand line (nobody floats on the
    wall or the furniture), except while an enter/exit move runs. Telemetry without floor data: not checked."""
    have = any("floor" in ch for fr in tel["frames"] for ch in fr.get("chars", []))
    title = "Feet on the floor (no character floating above the location's floor line)"
    if not have:
        return _item("feet_on_floor", title, "not-checked", detail="telemetry has no floor lines (format 1)")
    tol = 2.0
    counts = {}
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            if ch.get("enter") or ch.get("floor") is None or ch.get("opacity", 1) <= .05:
                continue
            if ch["ground"] < ch["floor"] - tol:
                counts.setdefault((fr["s"], ch["id"]), []).append(round(ch["floor"] - ch["ground"], 1))
    bad = {k: v for k, v in counts.items() if len(v) > int(ds["safe_zone_frames"])}
    items = [{"shot": tel["shots"][s]["id"], "who": who, "frames": len(v), "max_px_above": max(v)}
             for (s, who), v in sorted(bad.items())]
    return _item("feet_on_floor", title, "pass" if not bad else "fail", {"floating": len(bad)},
                 f"{len(bad)} character(s) floating above the floor line", items)


def _has_rig(tel):
    return any("rig" in ch for fr in tel["frames"] for ch in fr.get("chars", []))


def check_feet_on_ground(tel, ds):
    """S4: every planted foot's sole exactly on its character's ground line (+-1 px), every frame."""
    from . import rig_gate
    title = "Feet touch the ground line (+-1 px, planted feet)"
    if not _has_rig(tel):
        return _item("feet_on_ground", title, "not-checked", detail="telemetry has no rig records (format 1)")
    worst, bad = rig_gate.feet_on_ground(tel)
    return _item("feet_on_ground", title, "pass" if not bad else "fail", {"max_dev_px": round(worst, 2)},
                 f"max sole deviation {worst:.2f} px, {len(bad)} bad contact(s)", bad[:20])


def check_foot_slide(tel, ds):
    """S6: a planted foot keeps its world point frame to frame (<= 0.5 px/frame), walkers and standing characters;
    in a track shot also against the floor drawn under it."""
    from . import walk_gate
    title = "Planted feet do not slide (<= 0.5 px per frame)"
    if not any((ch.get("rig") or {}).get("aw") for fr in tel["frames"] for ch in fr.get("chars", [])):
        return _item("foot_slide", title, "not-checked", detail="telemetry has no world ankles (format 1)")
    lim = float(ds.get("foot_slide_px", walk_gate.SLIDE_MAX))
    r = walk_gate.foot_slide(tel, lim)
    return _item("foot_slide", title, "pass" if not r["n_over"] else "fail",
                 {"max_px": r["max_px"], "contacts": r["contacts"], "walkers_max_px": r["walkers_max_px"]},
                 f"max {r['max_px']:.3f} px/frame over {r['contacts']} planted-foot frame pairs, "
                 f"{r['n_over']} over {lim}", r["over"][:20])


def check_contact(tel, ds):
    """S8/S9 (skill §8): hands and objects actually touch: a handshake's two hands on one pixel (<= 1 px), every
    gripped object on its hands (<= 2 px), a hand-off owned A -> both (>= 3 frames) -> B, hug hands on the other
    body, hips forward before rising, and no free elbow or hand inside someone else's face or torso
    (engine/contact_gate.py, telemetry; its CLI adds the pixel check)."""
    from . import contact_gate as cg
    title = "Hands and objects actually touch (handshake, hand-off, hug, sit / stand)"
    if not _has_rig(tel):
        return _item("contact", title, "not-checked", detail="telemetry has no rig records (format 1)")
    rep = cg.check(tel)
    n = len(rep["handshake"]) + len(rep["give"]) + len(rep["hug"]) + len(rep["sit_stand"])
    sm = rep["summary"]
    lm = rep["limbs"]
    mo = rep["mouth"]
    lmd = (f"limbs: {lm['checks']} elbow / hand checks, {len(lm['hits'])} intrusion run(s) into a face or torso; "
           f"mouths: {mo['checks']} talking-mouth / held-item checks, {len(mo['fail'])} run(s) of an item over the "
           f"mouth")
    if mo.get("advisory"):
        # engine_rev 1 (engine/compat.py): an older reel keeps its old hold; `engine_rev: 2` keeps items under it
        lmd += " (engine_rev 1 reel: advisory; `engine_rev: 2` holds items under the mouth)"
        mo = dict(mo, fail=[])
    if not n and not rep["held"]["grips"]:
        if not lm["pass"] or not mo["pass"]:
            return _item("contact", title, "fail", {"actions": 0, "limb_hits": len(lm["hits"]),
                                                    "mouth_hits": len(mo["fail"])}, lmd,
                         lm["fail"][:10] + mo["fail"][:5])
        return _item("contact", title, "info", {"actions": 0, "limb_checks": lm["checks"]},
                     "no contact actions; " + lmd)
    items = [x for k in ("handshake", "give", "hug", "sit_stand") for x in rep[k] if not x["pass"]][:10]
    items += rep["held"]["fail"][:5]
    items += lm["fail"][:10]
    items += mo["fail"][:5]
    det = (f"{n} action(s): handshake max {sm['handshake_max_dist']} px over {sm['handshake_contact_frames']} "
           f"contact frames; grips max {sm['grip_max_d']} px over {sm['grip_checks']}; both-hold frames "
           f"{sm['both_frames']}; " + lmd)
    return _item("contact", title, "pass" if rep["pass"] else "fail",
                 value={"actions": n, "handshake_max_px": sm["handshake_max_dist"], "grip_max_px": sm["grip_max_d"],
                        "both_frames": sm["both_frames"], "limb_checks": lm["checks"],
                        "limb_hits": len(lm["hits"]), "mouth_hits": len(mo["fail"])}, detail=det, items=items)


def check_eyelines(tel, ds):
    """S7 (skill §8): pupils on the other face (angle <= eyeline_max deg), vertical eyeline and head towards the
    target, heads turning >= head_lead_min frames before bodies, 180-degree sides kept across the cuts of a scene
    (and every look pointing at its target's side), listeners looking at the speaker (engine/eyeline_gate.py)."""
    from . import eyeline_gate as eg
    title = "Characters look at each other and keep their sides (180-degree rule)"
    if not any("look_who" in ch for fr in tel["frames"] for ch in fr.get("chars", [])):
        return _item("eyelines", title, "not-checked", detail="telemetry has no eyelines (format 1)")
    lim = float(ds.get("eyeline_max", eg.EYELINE_MAX))
    el = eg.eyeline(tel, lim)
    hl = eg.head_lead(tel, int(ds.get("head_lead_min", eg.HEAD_LEAD_MIN)))
    sd = eg.sides(tel)
    ls = eg.listener(tel)
    items = []
    items += [f"eyeline {o['err']} deg > {lim}: f{o['f']} {o['who']} -> {o['target']}" for o in el["over"][:5]]
    items += [f"pupil up/down wrong: f{o['f']} {o['who']} (target {o['elev']} deg)" for o in el["vertical"]["bad"][:3]]
    items += [f"head turned away: f{o['f']} {o['who']}" for o in el["head"]["bad_yaw"][:3]]
    items += [f"head pitch wrong: f{o['f']} {o['who']}" for o in el["head"]["bad_pitch"][:3]]
    items += [f"body before head: shot {o['shot']} {o['who']} f{o['body_f']} lead {o['lead']}" for o in hl["bad"][:5]]
    items += [f"sides swapped: shot {o['id']} {o['pair']}" for o in sd["flips"][:5]]
    items += [f"looks to the wrong side: f{o['f']} {o['who']} at {o['at']}" for o in sd["look_side"]["bad"][:3]]
    items += [f"listener not on speaker: f{o['f']} {o['who']} looks at {o['looks_at']}" for o in ls["bad"][:3]]
    bad = el["n_over"] + el["vertical"]["n_bad"] + el["head"]["n_bad_yaw"] + el["head"]["n_bad_pitch"] + \
        hl["n_bad"] + sd["n_flips"] + sd["look_side"]["n_bad"] + ls["n_bad"]
    det = (f"eyeline max {el['max']} deg over {el['n']} eyes (limit {lim}); head lead min {hl['min_lead']} frames "
           f"over {hl['n']} turns; {sd['pairs_checked']} pair-cuts, {sd['n_flips']} side flips; "
           f"{sd['look_side']['n']} looks on side; listeners on speaker {ls['share']}")
    return _item("eyelines", title, "fail" if bad else "pass",
                 value={"eyeline_max": el["max"], "eyeline_p95": el["p95"], "head_lead_min": hl["min_lead"],
                        "side_flips": sd["n_flips"], "listener_share": ls["share"]}, detail=det, items=items)


def _has_act(tel):
    return any("act" in ch for fr in tel["frames"] for ch in fr.get("chars", []))


def check_acting(tel, ds):
    """S10 (skill §9): blinks every 2-4 s, something visible changes on every character every second (never
    frozen), listeners keep the mouth closed while someone speaks, mood changes overshoot before they settle, group
    reactions run in a wave 3-6 frames apart (engine/acting_gate.py, telemetry)."""
    from . import acting_gate as ag
    title = "Acting: blinks 2-4 s, never frozen, listeners' mouths closed, overshoot, waves"
    if not _has_act(tel):
        return _item("acting", title, "not-checked", detail="telemetry has no acting records (format 1)")
    tr = ag.transitions(tel)
    b, a, l = ag.blinks(tel), ag.alive(tel), ag.listener(tel)
    o, w = ag.overshoot(tel, tr), ag.waves(tel, tr)
    ok = b["pass"] and a["pass"] and l["pass"] and o["pass"] and w["pass"]
    items = [f"blinks shot {r['shot']} {r['who']}: intervals {r['intervals']} lead {r['lead']} trail {r['trail']}"
             for r in b["bad"][:4]]
    items += [f"frozen: shot {r['shot']} {r['who']} {r['frozen_windows']} window(s) of 1 s, first f{r['first_frozen']}"
              for r in a["bad"][:4]]
    items += [f"listener mouth open: f{r['f']} {r['who']} ({r['shape']})" for r in l["bad"][:4]]
    items += [f"no overshoot: shot {r['shot']} {r['who']} {r['from']} -> {r['to']} ({r['overshoot']})" for r in o["bad"][:4]]
    items += [f"wave gaps {r['gaps']} frames: shot {r['shot']} {r['order']}" for r in w["bad"][:4]]
    det = (f"blink intervals {b['min']}-{b['max']} s over {b['intervals']}; weakest 1 s window {a['min_change_px']} px, "
           f"{a['windows_frozen']} frozen; {l['n']} listener frames, {l['open']} open; {o['n']} mood changes, "
           f"overshoot {o['min']}-{o['max']}; {w['n']} wave(s)")
    return _item("acting", title, "pass" if ok else "fail",
                 value={"blink_min": b["min"], "blink_max": b["max"], "min_change_px": a["min_change_px"],
                        "frozen_windows": a["windows_frozen"], "listener_open": l["open"], "overshoot_min": o["min"],
                        "waves": w["n"]}, detail=det, items=items)


def check_emotion(tel, ds):
    """S10 (skill §9 / SKILL_GAP_ANALYSIS 9.1): every mood change moves at least two acting channels (eyes, brows,
    mouth, body, hands) starting within 4 frames of each other (engine/acting_gate.py)."""
    from . import acting_gate as ag
    title = "Emotion shows without dialogue (acting channels change together)"
    if not _has_act(tel):
        return _item("emotion", title, "not-checked", detail="telemetry has no acting records (format 1)")
    e = ag.emotion(tel)
    if not e["n"]:
        return _item("emotion", title, "info", {"changes": 0},
                     f"no mood changes to measure ({e['in_action']} inside a contact action)")
    items = [f"shot {r['shot']} {r['who']} {r['from']} -> {r['to']}: together {r['together']} starts {r['starts']}"
             for r in e["bad"][:6]]
    tg = [len(r["together"]) for r in e["rows"]]
    return _item("emotion", title, "pass" if e["pass"] else "fail", {"changes": e["n"], "min_together": min(tg)},
                 f"{e['n']} mood change(s); channels moving together: min {min(tg)}, max {max(tg)} of 5", items)


def check_lipsync(tel, ds):
    """S11 (skill §9 "mouth shapes follow the audio"): every spoken line uses >= 3 of the shapes closed / small /
    wide / round, the mouth is closed in every pause, the brows rise on stressed syllables and no mouth shape
    lasts a single frame (engine/lipsync_gate.py, the telemetry's `lipsync` block)."""
    from . import lipsync_gate as lg
    title = "Mouth shapes follow the audio (closed / small / wide / round, closed in pauses, brows on stress)"
    if not tel.get("lipsync"):
        return _item("lipsync", title, "not-checked",
                     detail="telemetry has no lip-sync analysis (format 1, or a dry run without audio)")
    r = lg.check(tel)
    s, g, st, h = r["shapes"], r["gaps"], r["stress"], r["hold"]
    items = [f"{x['shot']}: shapes track {x['track']} drawn {x['drawn']}" for x in s["rows"] if not x["ok"]][:4]
    items += [f"mouth open in a pause: f{x['f']} {x['shot']} ({x['shape']})" for x in g["bad"][:4]]
    items += [f"no brow raise: {x['shot']} t {x['t']} rise {x.get('rise')}" for x in st["rows"]
              if x.get("ok") is False][:4]
    items += [f"one-frame mouth: f{x['f']} {x['shot']} {x['shape']}" for x in h["bad"][:4]]
    det = (f"{len(s['rows'])} line(s), shapes per line min {s['min_track']} (drawn {s['min_drawn']}); "
           f"{g['frames']} pause frames, {g['open']} open; {st['n']} stressed syllable(s), brow rise min "
           f"{st['min_rise']}; {h['flickers']} one-frame shape(s)")
    return _item("lipsync", title, "pass" if r["pass"] else "fail",
                 value={"min_shapes": s["min_track"], "min_drawn": s["min_drawn"], "pause_open": g["open"],
                        "stress": st["n"], "brow_rise_min": st["min_rise"], "flickers": h["flickers"]},
                 detail=det, items=items)


def check_set_clear(tel, ds):
    """S7: thin set pieces (ceiling fans) never meet a visible face (head incl. hair) and small floor pieces (the
    lota) never meet a figure, inside the frame, on any frame (telemetry `set`, engine/framing.py clear_set). A fan
    blade at a face reads as a stick in the mouth; a small piece cut to a sliver by a leg reads as a blob."""
    title = "Set pieces keep clear of faces and figures (no fan through a head, no sliver props)"
    frs = [fr for fr in tel["frames"] if fr.get("set")]
    if not frs:
        used = _redrawn_locations(tel)
        if used:
            # G14: format 2 on library locations that have no thin / small pieces to keep clear: nothing to check
            return _item("set_clear", title, "info", detail=f"no thin or small set pieces in {', '.join(used)}")
        return _item("set_clear", title, "not-checked", detail="telemetry has no set pieces (format 1, or no redrawn "
                                                               "location)")
    Wp, Hp = float(tel["width"]), float(tel["height"])
    bad, n, cheats, hidden = {}, 0, {}, {}

    def meet(a, b):
        x0, y0, x1, y1 = max(a[0], b[0], 0.0), max(a[1], b[1], 0.0), min(a[2], b[2], Wp), min(a[3], b[3], Hp)
        return x1 > x0 and y1 > y0
    for fr in frs:
        chars = [ch for ch in fr.get("chars", []) if not ch.get("offscreen") and ch.get("opacity", 1.0) > .05]
        for pc in fr["set"]:
            key = (fr["s"], pc["id"])
            if pc.get("hidden"):
                hidden[key] = pc.get("why")
                continue
            if pc.get("cheat"):
                cheats[key] = pc["cheat"]
            if meet(pc["box"], (0.0, 0.0, Wp, Hp)):
                n += 1
            for ch in chars:
                if ch.get("pane", 0) != pc.get("pane", 0):
                    continue
                if pc["avoid"] == "face":
                    hits = meet(pc["box"], ch["face"])
                else:
                    hits = any(meet(pc["box"], b) for b in [ch["face"], ch.get("body") or ch["face"]] +
                               list(ch.get("hands") or []))
                if hits:
                    bad.setdefault((fr["s"], pc["id"], ch["id"]), []).append(fr["f"])
    items = [{"shot": tel["shots"][s_]["id"], "piece": pid, "who": who, "frames": len(v), "first": v[0]}
             for (s_, pid, who), v in sorted(bad.items())]
    det = (f"{n} piece-frames on screen, {sum(len(v) for v in bad.values())} meet a face/figure; cheated "
           f"{len(cheats)} (shot, piece), left out {len(hidden)}")
    return _item("set_clear", title, "fail" if bad else "pass",
                 {"meets": len(items), "cheated": {f"{tel['shots'][s_]['id']}:{pid}": v for (s_, pid), v in cheats.items()},
                  "left_out": {f"{tel['shots'][s_]['id']}:{pid}": w for (s_, pid), w in hidden.items()}}, det, items)


def _redrawn_locations(tel):
    """-> sorted ids of the format-2 library locations the shots use (empty: format 1 / legacy backgrounds only)."""
    used = (tel.get("locations") or {}).get("used") or {}
    if tel.get("format") != 2:
        return []
    return sorted(k for k, d in used.items() if d and d.get("kind") != "legacy")


PLACED_SEEN = .6        # a placed item counts as in the picture when this share of it shows
PLACED_FRAMES = .5      # ... on at least this share of its shot's frames
LAYER_WIDE = {"wide", "extreme-wide", "full", "ews", "ws", "fs", "medium-wide", "mws"}


def check_layers(tel, ds):
    """S12/S15 (G9): every shot on a library location has a drawn bg layer, its background life visibly changes at
    least once in every second of the shot, its must_show pieces are in the frame in wide / full shots, and every item
    the shot set on the location (telemetry objs kind 'placed') is in the picture on most of its frames. Unknown
    location / piece / life / prop ids and fg pieces over the face safe box are warnings (fallbacks were drawn)."""
    title = "Location, background life and foreground present"
    info = (tel.get("locations") or {})
    used = info.get("used") or {}
    if not used:
        return _item("layers", title, "not-checked", detail="no location data in the telemetry (format 1)")
    items, bad, warn = [], 0, 0
    W_, H_ = float(tel["width"]), float(tel["height"])
    fps = float(tel.get("fps") or 30)
    by_shot = {}
    for fr in tel["frames"]:
        by_shot.setdefault(fr.get("s"), []).append(fr)
    for sh in tel.get("shots", []):
        lid = sh.get("location")
        d = used.get(lid) or {}
        if d.get("kind") == "legacy" or not d:
            items.append({"shot": sh["id"], "location": lid, "status": "info", "note": "legacy flat background"})
            continue
        frs = [fr for fr in by_shot.get(sh["index"], []) if fr.get("loc")]
        st, notes = "ok", []
        bgd = d.get("layers", {}).get("bg") or {}
        if not (bgd.get("pieces") or bgd.get("image")):
            st = "fail"; notes.append("no bg layer (fallback drawn)")
        if not d.get("life"):
            st = "fail"; notes.append("no background life")
        elif frs:
            win = max(1, int(round(fps)))
            seq = [tuple(a["v"] for a in fr["loc"].get("life", [])) for fr in frs]
            still = 0
            for k in range(0, max(1, len(seq) - win), max(1, win // 2)):
                part = seq[k:k + win + 1]           # one full second, both ends included
                if len(part) > win and len(set(part)) == 1:
                    still += 1
            if still:
                st = "fail"; notes.append(f"background life still for a whole second ({still}x)")
        if frs and str(sh.get("size")) in LAYER_WIDE:
            fr = frs[len(frs) // 2]
            miss = []
            for nm in fr["loc"].get("must_show", []):
                b = fr["loc"].get("boxes", {}).get(nm)
                if not b:
                    miss.append(nm); continue
                ix = max(0.0, min(b[2], W_) - max(b[0], 0.0)) * max(0.0, min(b[3], H_) - max(b[1], 0.0))
                area = max(1e-6, (b[2] - b[0]) * (b[3] - b[1]))
                if ix / area < .3 and ix < .02 * W_ * H_:
                    miss.append(nm)
            if miss:
                st = "fail"; notes.append("must_show out of frame: " + ", ".join(miss))
        # Props stage: an item the shot set on the location (the bell on the counter) is in the picture: at least
        # PLACED_SEEN of it inside the frame, clear of the fg layer and of the faces, on most of the shot's frames
        seen = {}
        for fr in by_shot.get(sh["index"], []):
            for o in fr.get("objs") or ():
                if o.get("kind") == "placed":
                    seen.setdefault((o["id"], o.get("on")), []).append(float(o.get("seen", 1.0)) >= PLACED_SEEN)
        lost = [(k_, v) for k_, v in seen.items() if sum(v) < PLACED_FRAMES * len(v)]
        if lost:
            st = "fail"
            notes.append("placed item not in the picture (off the frame or behind the foreground / a face): " +
                         ", ".join(f"{i_}{' on the ' + on if on else ''} (seen on {sum(v)}/{len(v)} frames)"
                                   for (i_, on), v in lost))
        if d.get("warnings") and st == "ok":
            st = "warn"
        notes += [f"warning: {w}" for w in (d.get("warnings") or [])[:3]]
        bad += st == "fail"
        warn += st == "warn"
        items.append({"shot": sh["id"], "location": lid, "status": st, "note": "; ".join(notes)})
    glob = info.get("warnings") or []
    for w in glob:
        items.append({"status": "warn", "note": w})
    status = "fail" if bad else ("warn" if (warn or glob) else "pass")
    det = (f"{len(used)} location(s); {bad} shot(s) fail, {warn + len(glob)} warning(s)" if (bad or warn or glob)
           else f"{len(used)} location(s): layers, background life and must-show details present")
    return _item("layers", title, status, value={"locations": sorted(used), "fail": bad, "warn": warn + len(glob)},
                 detail=det, items=items)


def check_set_lines(tel, ds):
    """S7: in a close shot no strong set line (cornice, dado, skirting: telemetry `set_lines`, engine/framing.py
    clear_lines) runs along a big face's crown or along its chin and neck (framing.line_bands; faces >=
    LINE_FACE_MIN of the frame height). A tangent the camera could not cheat away (feet in
    the frame, no room) is a warning; any other is a failure."""
    from . import framing
    title = "No strong set line along a big face's crown, chin or neck (close shots)"
    frs = [fr for fr in tel["frames"] if fr.get("set_lines") and not (fr.get("cam") or {}).get("snap")]
    if not frs:
        used = _redrawn_locations(tel)
        if used:
            return _item("set_lines", title, "info", detail=f"no strong set lines (cornice, dado, skirting) in "
                                                            f"{', '.join(used)}")
        return _item("set_lines", title, "not-checked", detail="telemetry has no set lines (format 1, or no redrawn "
                                                               "location)")
    Hp = float(tel["height"])
    bad, known, n = {}, {}, 0

    def y_at(e, x):
        x0, y0, x1, y1 = e
        return y0 if abs(x1 - x0) < 1e-9 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    for fr in frs:
        vps = (fr.get("cam") or {}).get("viewports")
        chars = [ch for ch in fr.get("chars", []) if not ch.get("offscreen") and not ch.get("fg")
                 and ch.get("opacity", 1.0) > .05]
        for ln in fr["set_lines"]:
            vp = vps[ln["pane"]] if vps and ln["pane"] < len(vps) else (0.0, 0.0, float(tel["width"]), Hp)
            vh = vp[3] - vp[1]
            for ch in chars:
                if ch.get("pane", 0) != ln["pane"]:
                    continue
                fc = ((ch["face"][0] + ch["face"][2]) / 2, (ch["face"][1] + ch["face"][3]) / 2)
                if not (vp[0] <= fc[0] <= vp[2] and vp[1] <= fc[1] <= vp[3]):
                    continue        # as engine/framing.py clear_lines: a face whose centre is off the frame (an
                                    # insert's owner, the chin at the top edge) is not a face the shot shows
                for b0, b1, fb in framing.line_bands([ch["face"]], vh):
                    xc = (fb[0] + fb[2]) / 2
                    ya, yb = sorted((y_at(ln["e0"], xc), y_at(ln["e1"], xc)))
                    if yb < 0 or ya > Hp:
                        continue
                    n += 1
                    if yb > b0 and ya < b1:
                        key = (fr["s"], ln["id"], ch["id"])
                        (known if ln.get("why") in ("feet-visible", "no-room") else bad).setdefault(key, []).append(
                            fr["f"])
    items = [{"shot": tel["shots"][s_]["id"], "line": lid, "who": who, "frames": len(v), "first": v[0]}
             for (s_, lid, who), v in sorted(bad.items())]
    warn = [{"shot": tel["shots"][s_]["id"], "line": lid, "who": who, "frames": len(v), "first": v[0]}
            for (s_, lid, who), v in sorted(known.items())]
    cheats = sorted({(fr["s"], ln.get("cheat_y")) for fr in frs for ln in fr["set_lines"] if ln.get("cheat_y")})
    det = (f"{n} line-face pairs near big faces, {sum(len(v) for v in bad.values())} in a face band; "
           f"{sum(len(v) for v in known.values())} known tangents (feet in frame / no room); set cheated in "
           f"{len(cheats)} shot(s)")
    st = "fail" if bad else ("warn" if known else "pass")
    return _item("set_lines", title, st, {"bad": len(items), "known": len(warn),
                                          "cheats": {tel["shots"][s_]["id"]: v for s_, v in cheats}}, det,
                 items + warn)


def check_head_turn(tel, ds):
    """S6: no head snaps: a character's head turn (telemetry chars[].ht) changes <= 0.15 per frame at 30 fps
    (`head_turn_max` in a preset's direction block for a style that wants whip turns)."""
    from . import walk_gate
    title = "Heads turn smoothly (head turn <= 0.15 per frame, no snaps)"
    if not any("ht" in ch for fr in tel["frames"] for ch in fr.get("chars", [])):
        return _item("head_turn", title, "not-checked", detail="telemetry has no head turn (format 1)")
    lim = float(ds.get("head_turn_max", walk_gate.HEAD_TURN_MAX))
    r = walk_gate.head_turn(tel, lim)
    return _item("head_turn", title, "pass" if not r["n_over"] else "fail",
                 {"max_step": r["max"], "body_max_step": r["body_max"], "pairs": r["pairs"]},
                 f"max head-turn step {r['max']:.3f} per frame (limit {r['limit']}) over {r['pairs']} frame pairs, "
                 f"{r['n_over']} over; body turn max {r['body_max']:.3f}", r["over"][:20])


def check_walk(tel, ds):
    """S6: walkers bob 1-3 % of their height per step, walkers together are out of step (0.1-0.4 of a step), and
    every footstep event lands on a planted foot."""
    from . import walk_gate
    title = "Walk cycle: body bob 1-3 %, walkers out of step, footsteps on planted feet"
    if not any(ch.get("walk") for fr in tel["frames"] for ch in fr.get("chars", [])):
        return _item("walk", title, "info", detail="nobody walks")
    lo, hi = ds.get("walk_bob", walk_gate.BOB_RANGE)
    plo, phi = ds.get("walk_phase", walk_gate.PHASE_RANGE)
    b, ph, ev = walk_gate.bob(tel), walk_gate.phase(tel), walk_gate.footsteps(tel)
    items = []
    for w in b["walkers"]:
        if not lo <= w["bob"] <= hi:
            items.append({"shot": tel["shots"][w["shot"]]["id"], "who": w["who"], "bob": w["bob"]})
    for p_ in ph["pairs"]:
        if not plo <= p_["offset"] <= phi:
            items.append({"shot": tel["shots"][p_["shot"]]["id"], "pair": [p_["a"], p_["b"]], "offset": p_["offset"]})
    items += ev["bad"]
    val = {"bob_min": b["min"], "bob_max": b["max"], "phase_min": ph["min"], "phase_max": ph["max"],
           "footsteps": ev["events"]}
    det = (f"bob {b['min']}-{b['max']} of height, pair offsets {ph['min']}-{ph['max']} step, "
           f"{ev['events']} footsteps ({len(ev['bad'])} off a planted foot)")
    return _item("walk", title, "pass" if not items else "fail", val, det, items)


def check_track(tel, ds):
    """S6: a track shot holds its walker on screen (<= 2 % of the width) and scrolls each set layer at the walker's
    speed x the layer's depth factor (far < wall < fan < walker)."""
    from . import walk_gate
    title = "Track camera: walker held on screen, layers scroll by depth (parallax)"
    th = walk_gate.track_hold(tel)
    if not th["shots"]:
        return _item("track", title, "info", detail="no track shots")
    px = walk_gate.parallax(tel)
    tol = float(ds.get("parallax_tol", .05))
    items = [{"shot": tel["shots"][r["shot"]]["id"], "who": r["who"], "screen_range": r["screen_range"]}
             for r in th["shots"] if r["screen_range"] > walk_gate.TRACK_HOLD]
    items += [{"shot": tel["shots"][r["shot"]]["id"], "layer": r["layer"], "ratio": r["ratio"], "factor": r["factor"]}
              for r in px["layers"] if r["err"] is not None and abs(r["ratio"] / r["factor"] - 1) > tol]
    if not px["order_ok"]:
        items.append({"order": "far < wall < fan < walker broken"})
    val = {"hold_max": th["max"], "layers": {r["layer"]: [r["ratio"], r["factor"]] for r in px["layers"]}}
    return _item("track", title, "pass" if not items else "fail", val,
                 f"walker screen range max {th['max']} of width; layer scroll/walker = depth factor "
                 + ", ".join(f"{r['layer']} {r['ratio']}/{r['factor']}" for r in px["layers"]), items)


def check_limbs_attached(tel, ds):
    """S4: no floating hands or feet: every bone keeps its length (the hand sits at the end of its forearm)."""
    from . import rig_gate
    title = "Hands attached (forearm and upper arm keep their length; legs too)"
    if not _has_rig(tel):
        return _item("limbs_attached", title, "not-checked", detail="telemetry has no rig records (format 1)")
    worst, bad = rig_gate.limbs_attached(tel)
    return _item("limbs_attached", title, "pass" if not bad else "fail", {"max_dev_px": round(worst, 2)},
                 f"max bone length error {worst:.2f} px, {len(bad)} bad", bad[:20])


def check_limb_pops(tel, ds):
    """G15: no elbow or knee jumps between frames: a joint moving more than limb_pop_px further than its limb's end
    (and over rig_gate.POP_RATIO times as far) in one frame is a bend flip (an arm swung out one frame and tucked
    behind a held scroll the next, the hands still on the rollers)."""
    from . import rig_gate
    title = "Elbows and knees move smoothly (no bend flips between frames)"
    if not _has_rig(tel):
        return _item("limb_pops", title, "not-checked", detail="telemetry has no rig records (format 1)")
    px = float(ds.get("limb_pop_px", rig_gate.POP_PX))
    worst, bad = rig_gate.limb_pops(tel, px)
    return _item("limb_pops", title, "pass" if not bad else "fail", {"max_excess_px": round(worst, 1)},
                 f"largest joint step beyond its limb end {worst:.1f} px (limit {px:.0f}), {len(bad)} pop(s)", bad[:20])


def check_height_ratio(tel, ds):
    """S4: characters at one depth show their real heights: face height above the ground, ratio = YAML height
    ratio +-5 % (acting poses such as a crouch use part of that tolerance)."""
    from . import rig_gate
    title = "Heights from character data (face-height ratio = height ratio +-5 % at one depth)"
    if not _has_rig(tel):
        return _item("height_ratio", title, "not-checked", detail="telemetry has no rig records (format 1)")
    tol = float(ds.get("height_tol", rig_gate.HEIGHT_TOL))
    worst, n, bad = rig_gate.height_ratio(tel, tol)
    if not n:
        return _item("height_ratio", title, "info", {"pairs": 0}, "no two characters at one depth")
    return _item("height_ratio", title, "pass" if not bad else "fail", {"pairs": n, "max_err": round(worst, 4)},
                 f"{n} pair-frames, max error {worst * 100:.1f} %", bad[:20])


# ------------------------------------------------------------------ S5: shot sizes, angles, neighbours
def _shot_frames(tel, sh):
    return tel["frames"][sh["start_frame"]:sh["start_frame"] + sh["frames"]]


def _median(v):
    v = sorted(x for x in v if x is not None)
    return v[len(v) // 2] if v else None


def _clip_h(b, top, bot):
    return max(0.0, min(b[3], bot) - max(b[1], top))


def _focus_chars(fr, pane=None):
    """Focus characters of a frame (of one pane), in the camera's focus order when the telemetry has it (the
    subject first: the solver sets the camera height and the size on it), else in cast order."""
    out = [ch for ch in fr.get("chars", []) if ch.get("focus") and (pane is None or ch.get("pane", 0) == pane)]
    order = (fr.get("cam") or {}).get("focus")
    if order and isinstance(order[0], list):
        order = order[pane] if pane is not None and pane < len(order) else [w for o in order for w in o]
    if order:
        out.sort(key=lambda ch: order.index(ch["id"]) if ch["id"] in order else len(order))
    return out


def _true_h(b, roll):
    """Height of an upright box whose rolled copy has the axis-aligned bounds b (a dutch angle grows the bounds).
    The camera solver uses the same measure (framing.true_h) to keep the size band through the move."""
    from .framing import true_h
    return true_h(b, roll)


def _is_human(ch):
    return bool((ch.get("rig") or {}).get("j", {}).get("pelvis"))


def size_metrics(tel, sh, fr):
    """-> (ok, {metric: value}, note) for one frame of a camera-framed shot against framing.BANDS."""
    from . import framing
    w, h = tel["width"], tel["height"]
    cam = fr["cam"]
    size = cam.get("size")
    B = framing.BANDS.get(size, {})
    foc = _focus_chars(fr)
    vis = [ch for ch in fr.get("chars", []) if not ch.get("offscreen") and ch.get("opacity", 1) > .05]
    sz = (tel_mod.SAFE_BOX_FRAC[0] * w, tel_mod.SAFE_BOX_FRAC[1] * h, tel_mod.SAFE_BOX_FRAC[2] * w,
          tel_mod.SAFE_BOX_FRAC[3] * h)
    if cam.get("view") == "top":
        heads = [ch["face"][2] - ch["face"][0] for ch in (foc or vis)]
        val = max(heads) / w if heads else 0.0
        return True, {"head_w": round(val, 3)}, "top view: plan framing"
    if size == "wide":
        fig = max(((ch["body"][3] - ch["body"][1]) / h for ch in vis), default=0.0)
        return fig <= B["fig_max"] + 1e-3, {"figure_h": round(fig, 3)}, f"tallest figure <= {B['fig_max']:.0%} H"
    roll = cam.get("roll", 0.0) or 0.0
    if size in ("full", "medium", "close-up"):
        if not foc:
            return False, {}, "no focus character"
        ch = foc[0]
        f = _true_h(ch["face"], roll) / h
        lo, hi = B["face"]
        bk = float((ch.get("rig") or {}).get("band_k", 1.0))     # G15: a realistic figure's smaller head
        if size in framing.BAND_SCALED and bk < 1.0:
            lo, hi = lo * bk, hi * bk
        bkc = float((ch.get("rig") or {}).get("band_k_cu", 1.0))  # a realistic figure's held-item close-up
        if size == "close-up" and bkc < 1.0:
            lo, hi = lo * bkc, hi * bkc
        ok = lo - 1e-3 <= f <= hi + 1e-3
        m = {"face_h": round(f, 3)}
        note = f"face {lo:.0%}-{hi:.0%} H"
        if not _is_human(ch):
            # animals and creatures: the head is a bigger share of the figure. Full = the whole figure in frame
            # at 30-80 % H; medium / close-up = the face band, or the face as wide as the safe box allows
            fw = (ch["face"][2] - ch["face"][0]) / w
            m["face_w"] = round(fw, 3)
            if size == "full":
                fig = (ch["body"][3] - ch["body"][1]) / h
                m["figure_h"] = round(fig, 3)
                ok = (ok or .30 <= fig <= .80) and ch["body"][3] <= h + 1 and ch["face"][1] >= .05 * h - 1
                return ok, m, note + " or whole figure at 30-80 % H, all in frame (animal / creature)"
            ok = ok or (f >= lo * .8 and fw >= .7)
            return ok, m, note + " (or face >= 70 % W: animal / creature)"
        if size == "close-up" and not ok:
            fw = (ch["face"][2] - ch["face"][0]) / w
            m["face_w"] = round(fw, 3)
            ok = f >= lo * .85 and fw >= .72         # a wide (or rolled) face fills the safe width first
            note += " (or face >= 72 % W)"
        if size == "full":
            feet = max((b[3] for b in ch.get("feet") or []), default=ch["body"][3])
            head_top = ch["face"][1]
            m.update(feet_bottom=round(feet / h, 3), head_top=round(head_top / h, 3))
            ok = ok and feet <= h + 1 and head_top >= .05 * h - 1
            note += ", ankles in frame, head top >= 5 % H"
        if size == "medium" and ch.get("rig", {}).get("j", {}).get("pelvis"):
            j = ch["rig"]["j"]
            pel = j["pelvis"][0][1]
            kn = (j["knee"][0][1] + j["knee"][1][1]) / 2 if j.get("knee") else None
            m.update(pelvis=round(pel / h, 3), knee=round(kn / h, 3) if kn is not None else None)
            ok = ok and pel <= h + 1 and (kn is None or kn >= h - 1)
            note += ", frame bottom between hips and knees"
        return ok, m, note
    if size == "ecu":
        kb = next((ch["key"] for ch in foc if ch.get("key")), None)
        if kb is None:
            return False, {}, "no key feature box"
        f = (kb[2] - kb[0]) / w
        return f >= B["feature_w"] - 1e-3, {"feature_w": round(f, 3)}, f"feature >= {B['feature_w']:.0%} W"
    if size == "insert":
        boxes = [ch["key"] for ch in foc if ch.get("key")] + \
                [o["box"] for o in fr.get("objs", []) if o.get("focus")]
        if not boxes:
            return False, {}, "no insert object box"
        kb = boxes[0]
        f = max((kb[2] - kb[0]) / w, (kb[3] - kb[1]) / h)
        faces = max((_clip_h(ch["face"], 0, h) / h for ch in fr.get("chars", []) if ch.get("opacity", 1) > .05),
                    default=0.0)
        ok = f >= B["obj"] - 1e-3 and faces < B["face_max"]
        return ok, {"object": round(f, 3), "face_visible_h": round(faces, 3)}, \
            f"object >= {B['obj']:.0%} of the frame, faces < {B['face_max']:.0%} H"
    if size == "two-shot":
        fs = [_true_h(ch["face"], roll) / h for ch in foc]
        lo, hi = B["face"]
        bks = [float((ch.get("rig") or {}).get("band_k", 1.0)) for ch in foc]
        ok = len(fs) >= 2 and all(lo * k - 1e-3 <= f <= hi * k + 1e-3 for f, k in zip(fs, bks))
        return ok, {"faces": len(fs), "face_h": [round(f, 3) for f in fs]}, f"two faces, each {lo:.0%}-{hi:.0%} H"
    if size == "ots":
        fg = [ch for ch in fr.get("chars", []) if ch.get("fg")]
        if not fg or not foc:
            return False, {}, "no foreground shoulder or no subject"
        vw = fg[0].get("visible_w", 0.0)
        f = _true_h(foc[0]["face"], roll) / h
        (a, b), (c, d) = B["fg_w"], B["face"]
        ok = a - 1e-3 <= vw <= b + 1e-3 and c - 1e-3 <= f <= d + 1e-3
        return ok, {"fg_w": vw, "face_h": round(f, 3)}, f"foreground {a:.0%}-{b:.0%} W, subject face {c:.0%}-{d:.0%} H"
    if size == "pov":
        ok = bool(cam.get("pov"))
        return ok, {"mask": cam.get("pov")}, "POV mask present"
    if size == "split":
        vps = cam.get("viewports") or []
        if len(vps) != 2:
            return False, {"viewports": len(vps)}, "two viewports"
        m, ok = {"viewports": 2, "face_safe": [], "facing": []}, True
        for j, vp in enumerate(vps):
            top, bot = max(vp[1], sz[1]), min(vp[3], sz[3])
            lft, rgt = max(vp[0], sz[0]), min(vp[2], sz[2])
            fc = _focus_chars(fr, j)
            if not fc:
                ok = False
                continue
            # the pane's safe area is tall (cols) or wide (rows): the face fills its shorter side
            f = (fc[0]["face"][3] - fc[0]["face"][1]) / max(1.0, min(bot - top, rgt - lft))
            m["face_safe"].append(round(f, 3)); m["facing"].append(fc[0].get("facing"))
            ok = ok and f >= B["face_safe"] - 1e-3
        fa = m["facing"]
        if len(fa) == 2:
            inward = (fa[0] or 0) >= 0 >= (fa[1] or 0)
            m["inward"] = inward
            ok = ok and inward
        return ok, m, f"two viewports, faces >= {B['face_safe']:.0%} of the pane's safe area (shorter side), facing inward"
    return True, {}, "no band"


def check_shot_sizes(tel, ds):
    """S5: every camera-framed shot meets its size band (framing.BANDS) on the median frame; staged and legacy
    shots report their alias size (info)."""
    items, bad, n_cam = [], 0, 0
    for sh in tel["shots"]:
        frs = _shot_frames(tel, sh)
        if not frs:
            continue
        if sh.get("framing") != "camera":
            items.append({"shot": sh["id"], "size": sh.get("size"), "framing": sh.get("framing"), "status": "info"})
            continue
        n_cam += 1
        frs = [fr for fr in frs if not (fr.get("cam") or {}).get("snap")] or frs    # S13: the snap's tight start
        res = [size_metrics(tel, sh, fr) for fr in frs]
        share = sum(1 for r in res if r[0]) / len(res)
        mid = res[len(res) // 2]
        ok = share >= .9
        bad += not ok
        it = {"shot": sh["id"], "size": sh.get("size"), "angle": sh.get("angle"), "ok": ok,
              "frames_ok": round(share, 3), "metrics": mid[1], "band": mid[2]}
        fit = (frs[0].get("cam") or {}).get("move_fit")
        if fit:
            # the solver shortened the camera move to keep the band (framing.solve)
            it["move_fit"] = fit
        aim = (frs[0].get("cam") or {}).get("aim")
        if aim:
            # S3 (craft_version 2): the aimed move's planned end-of-move eye line, the rest frame's pull and whether
            # the zoom centre was aimed at the face (False: the safe box left it no room, the framing's centre kept)
            it["aim"] = aim
        items.append(it)
    if not n_cam:
        return _item("shot_sizes", "Shot sizes meet their bands (S5)", "info", {"camera_shots": 0},
                     "no camera-framed shots (size/angle keys); staged shots use the alias table", items)
    return _item("shot_sizes", "Shot sizes meet their bands (S5)", "pass" if not bad else "fail",
                 {"camera_shots": n_cam, "failed": bad},
                 f"{n_cam - bad}/{n_cam} camera-framed shots inside their size band on >= 90 % of frames", items)


QUIET_MOODS = ("idle", "neutral", "calm", None)


def _shot_cast(shot):
    """Cast ids a shot asks for (split panes included)."""
    ids = []
    for e in shot.get("cast") or []:
        w = e.get("who") if isinstance(e, dict) else e
        if w and w not in ids:
            ids.append(w)
    split = shot.get("split")
    for pv in ((split.get("panes") if isinstance(split, dict) else split) or []) if split else []:
        for e in (pv.get("cast") if isinstance(pv, dict) else None) or []:
            w = e.get("who") if isinstance(e, dict) else e
            if w and w not in ids:
                ids.append(w)
    return ids


def cast_visibility(tel, ep):
    """-> [{shot, size, who, status, why, frames, note}] for camera-framed shots: every cast member of the episode's
    shot is drawn, or the telemetry gives a reason (cam.absent: pov-owner, too-near, framed-out, not-on-stage).

    fail: a cast member missing with no reason; anyone left out of a wide (framed-out, too near, or framed off the
          frame: a wide shows the place and the whole cast); a focus character left out.
    warn: a tighter size frames out someone who carries the beat (holds an item, or a non-idle mood or gesture).
    The POV owner (it is the camera), the over-the-shoulder foreground (drawn from behind) and figures before their
    entrance or after their exit are fine."""
    by_id = {s.get("id"): s for s in ep.get("shots", [])}
    out = []
    for sh in tel["shots"]:
        if sh.get("framing") != "camera":
            continue
        shot = by_id.get(sh["id"])
        if shot is None:
            continue
        want = _shot_cast(shot)
        foc = sh.get("focus")
        foc = set([foc] if isinstance(foc, str) else (foc or []))
        size = sh.get("size")
        res = {}
        for fr in _shot_frames(tel, sh):
            drawn = {ch["id"]: ch for ch in fr.get("chars", [])}
            absent = {a["id"]: a for a in (fr.get("cam") or {}).get("absent", [])}
            for who in want:
                ch = drawn.get(who)
                if ch is not None and (not ch.get("offscreen") or ch.get("enter") or
                                       (ch.get("walk") or {}).get("mode") == "to"):
                    continue                            # drawn; or off the frame while moving in or out, or before
                                                        # a walk in from off the frame starts (S6)
                if ch is not None and ch.get("focus") and size in ("ecu", "insert") and ch.get("key") and \
                        not _outside(ch["key"], (0, 0, tel["width"], tel["height"])):
                    continue                            # an ECU / insert of a feature (a hand in a handshake):
                                                        # the framed feature is in, the face is out on purpose
                if ch is not None:                      # drawn, but framed off the frame on purpose
                    why, a = "offscreen", {"mood": ch.get("mood"), "gesture": ch.get("gesture")}
                elif who in absent:
                    a = absent[who]
                    why = a["why"]
                else:
                    why, a = "missing", {}
                if why in ("pov-owner", "not-on-stage"):
                    continue
                if why == "missing":
                    st, note = "fail", "not drawn and no reason in the telemetry"
                elif size == "wide":
                    st, note = "fail", "a wide shows the whole cast"
                elif who in foc or ch is not None and ch.get("focus"):
                    st, note = "fail", "the shot's focus is not in the frame"
                elif a.get("held") or a.get("mood") not in QUIET_MOODS or \
                        (a.get("gesture") not in (None, "none", "idle")):
                    st, note = "warn", ("holds " + str(a["held"]) if a.get("held") else
                                        f"mood {a.get('mood')}, gesture {a.get('gesture')}") + \
                        " but the size frames them out (use a wider size or a two-shot)"
                else:
                    st, note = "ok", "framed out by the size"
                r = res.setdefault(who, {"shot": sh["id"], "size": size, "who": who, "status": st, "why": why,
                                         "frames": 0, "note": note})
                r["frames"] += 1
                rank = {"ok": 0, "warn": 1, "fail": 2}
                if rank[st] > rank[r["status"]]:
                    r.update(status=st, why=why, note=note)
        out += list(res.values())
    return out


def check_cast_visibility(tel, ep):
    """S5: who the camera leaves out, against the episode's cast (cast_visibility)."""
    if not any(sh.get("framing") == "camera" for sh in tel["shots"]):
        return _item("cast_visibility", "Every cast member is drawn or left out for a reason (S5)", "info",
                     {"camera_shots": 0}, "no camera-framed shots")
    items = cast_visibility(tel, ep)
    nf = sum(1 for i in items if i["status"] == "fail")
    nw = sum(1 for i in items if i["status"] == "warn")
    no = sum(1 for i in items if i["status"] == "ok")
    st = "fail" if nf else "warn" if nw else "pass"
    return _item("cast_visibility", "Every cast member is drawn or left out for a reason (S5)", st,
                 {"fail": nf, "warn": nw, "framed_out_ok": no},
                 f"{nf} cast member(s) missing without reason or dropped from a wide, {nw} beat(s) framed out, "
                 f"{no} framed out by a tight size", [i for i in items if i["status"] != "ok"] +
                 [i for i in items if i["status"] == "ok"])


def angle_metrics(tel, fr, ds):
    """-> (ok, metrics, note) for one frame: horizon per angle, roll."""
    from . import framing
    h = tel["height"]
    cam = fr["cam"]
    ang = cam.get("angle", "eye")
    roll = abs(math.degrees(cam.get("roll", 0.0)))
    m = {"roll_deg": round(roll, 2)}
    if cam.get("view") == "top" or ang == "top":
        ok = cam.get("view") == "top"
        return ok, m, "top view (plan)"
    hz_list = cam.get("horizons") or [cam.get("horizon")]
    m["horizon"] = [None if v is None else round(v / h, 3) for v in hz_list]
    ok = True
    if ang == "dutch":
        lo, hi = framing.DUTCH_RANGE
        ok = lo - .05 <= roll <= hi + .05
        note = f"roll {lo:g}-{hi:g} degrees"
    else:
        ok = roll <= ds["flat_roll_deg"] or cam.get("move") == "shake"
        note = f"roll <= {ds['flat_roll_deg']} degrees"
    size = cam.get("size")
    slope = cam.get("horizon_slope") or 0.0
    vps = cam.get("viewports") or [[0, 0, tel["width"], h]]
    by_height = size in ("wide", "ecu", "insert")
    for j, hz in enumerate(hz_list):
        if hz is None:
            return False, m, note + ", horizon missing"
        if ang in ("eye", "dutch") and by_height:
            # a wide frames the room from adult eye height; an ECU / insert frames a feature, often with the eyes
            # and the horizon out of the frame: the camera height itself is the measure (1.0 = the eye line)
            hgt = cam.get("height")
            m["height"] = hgt
            ok = ok and hgt is not None and (abs(hgt - 1.0) <= .05 if size == "wide" else .3 <= hgt <= 2.0)
        elif ang in ("eye", "dutch"):
            fc = _focus_chars(fr, j if len(hz_list) > 1 else None)
            if fc and fc[0].get("eyes"):
                e = fc[0]["eyes"]
                ey = (e[1] + e[3]) / 2
                vp = vps[j] if j < len(vps) else vps[0]
                hz_e = hz + slope * ((e[0] + e[2]) / 2 - (vp[0] + vp[2]) / 2)   # the rolled horizon at the eyes
                off = (hz_e - ey) / h
                m.setdefault("eye_offset", []).append(round(off, 3))
                ok = ok and abs(off) <= framing.HORIZON_EYE_TOL + 1e-3
        elif ang == "low":
            ok = ok and hz >= framing.HORIZON_LOW_MIN * h - 1
        elif ang == "high":
            ok = ok and hz <= framing.HORIZON_HIGH_MAX * h + 1
    if ang in ("eye", "dutch") and by_height:
        note += ", camera at eye height (" + ("adult eye line, the room" if size == "wide" else
                                              "the feature's eye line") + ")"
    elif ang == "eye":
        note += f", horizon within {framing.HORIZON_EYE_TOL:.0%} H of the eye line"
    elif ang == "dutch":
        note += ", horizon through the eye line"
    elif ang == "low":
        note += f", horizon below {framing.HORIZON_LOW_MIN:.0%} H (< 35 % from the bottom)"
    elif ang == "high":
        note += f", horizon above {framing.HORIZON_HIGH_MAX:.0%} H (> 65 % from the bottom)"
    if ang in ("low", "high"):
        m["keystone"] = cam.get("keystone")
    return ok, m, note


def check_angles(tel, ds):
    """S5: horizon and roll per angle (eye / low / high / dutch / top) on camera-framed shots."""
    items, bad, n = [], 0, 0
    for sh in tel["shots"]:
        frs = _shot_frames(tel, sh)
        if not frs or sh.get("framing") != "camera":
            continue
        n += 1
        res = [angle_metrics(tel, fr, ds) for fr in frs]
        share = sum(1 for r in res if r[0]) / len(res)
        ok = share >= .9
        bad += not ok
        mid = res[len(res) // 2]
        items.append({"shot": sh["id"], "angle": sh.get("angle"), "ok": ok, "frames_ok": round(share, 3),
                      "metrics": mid[1], "rule": mid[2]})
    if not n:
        return _item("angles", "Camera angles: horizon and roll (S5)", "info", {"camera_shots": 0},
                     "no camera-framed shots", items)
    return _item("angles", "Camera angles: horizon and roll (S5)", "pass" if not bad else "fail",
                 {"camera_shots": n, "failed": bad}, f"{n - bad}/{n} camera-framed shots meet their angle", items)


def _focus_face_h(tel, sh):
    frs = _shot_frames(tel, sh)
    v = []
    for fr in frs:
        fc = _focus_chars(fr) or [ch for ch in fr.get("chars", []) if not ch.get("offscreen") and not ch.get("back")]
        if fc:
            v.append(max(ch["face"][3] - ch["face"][1] for ch in fc))
    return _median(v)


def cut_ssim(video, tel, size=(270, 480)):
    """-> {shot_index: SSIM between the last frame of the shot before and the first frame of this shot}."""
    want = {}
    for sh in tel["shots"][1:]:
        f0 = sh["start_frame"]
        want[f0 - 1] = None
        want[f0] = None
    for k, f in enumerate(metrics.iter_video_gray(video, size=size)):
        if k in want:
            want[k] = f.astype(np.float32)
    out = {}
    for sh in tel["shots"][1:]:
        a, b = want.get(sh["start_frame"] - 1), want.get(sh["start_frame"])
        if a is not None and b is not None:
            out[sh["index"]] = float(metrics.ssim(a, b))
    return out


def neighbour_pairs(tel, ds, ssims=None):
    """-> list of {pair, verdict, reason, ...}. Verdict pass: size or angle differs (or the face height changes by
    >= neighbour_face_ratio); warn: same size and angle on a different subject (reverse shot); fail: the same
    framing twice, or SSIM across the cut >= neighbour_ssim."""
    out = []
    shots = tel["shots"]
    for a, b in zip(shots, shots[1:]):
        if not a["frames"] or not b["frames"]:
            continue
        it = {"from": a["id"], "to": b["id"], "size": [a.get("size"), b.get("size")],
              "angle": [a.get("angle"), b.get("angle")]}
        fa, fb = _focus_face_h(tel, a), _focus_face_h(tel, b)
        ratio = (max(fa, fb) / max(1.0, min(fa, fb))) if fa and fb else None
        it["face_ratio"] = round(ratio, 3) if ratio else None
        match = b.get("transition") == "match-cut"
        if match:
            v, why = "pass", "match cut (the frames match on purpose, S14)"
        elif a.get("size") != b.get("size") or a.get("angle") != b.get("angle"):
            v, why = "pass", "size or angle changes"
        elif ratio is not None and ratio >= ds["neighbour_face_ratio"]:
            v, why = "pass", f"face height changes x{ratio:.2f}"
        elif sorted(a.get("focus") or []) != sorted(b.get("focus") or []) and (a.get("focus") or b.get("focus")):
            v, why = "warn", "same size and angle, different subject (reverse shot)"
        else:
            v, why = "fail", "same size, angle and subject"
        # S14: a cut hidden under a wipe object, inside a whip's smear or in black is alike on both sides on purpose
        hidden = b.get("transition") in ("match-cut", "object-wipe", "whip-pan", "fade-black")
        if ssims is not None and b["index"] in ssims:
            it["ssim"] = round(ssims[b["index"]], 3)
            if hidden:
                it["ssim_exempt"] = b.get("transition")
            if ssims[b["index"]] >= ds["neighbour_ssim"] and not hidden:
                v, why = "fail", why + f"; SSIM across the cut {ssims[b['index']]:.2f} >= {ds['neighbour_ssim']}"
        it["verdict"], it["reason"] = v, why
        out.append(it)
    return out


def check_neighbour_shots(tel, ds, video=None):
    """Skill §3 / S5: every shot differs from the one before in size or angle (or face size by >= 1.3x), and the
    picture changes across the cut (SSIM < 0.7, when a video is given)."""
    ssims = cut_ssim(video, tel) if video else None
    pairs = neighbour_pairs(tel, ds, ssims)
    nf = sum(1 for p in pairs if p["verdict"] == "fail")
    nw = sum(1 for p in pairs if p["verdict"] == "warn")
    st = "fail" if nf else ("warn" if nw else "pass")
    mx = max((p["ssim"] for p in pairs if "ssim" in p), default=None)
    det = f"{len(pairs) - nf - nw}/{len(pairs)} cuts change size or angle; {nw} reverse shot(s), {nf} repeat(s)"
    if ssims is not None:
        det += f"; max SSIM across a cut {mx:.2f}" if mx is not None else "; no cut frames"
    else:
        det += "; SSIM not checked (no video)"
    return _item("neighbour_shots", "Every shot different from the one before (size/angle, SSIM across the cut)",
                 st, {"cuts": len(pairs), "fail": nf, "warn": nw, "max_ssim": round(mx, 3) if mx is not None else None},
                 det, [p for p in pairs if p["verdict"] != "pass"] or pairs[:0])


def punch_shots(tel):
    """Shots that open with a zoom punch: zoom at the first frame >= 1.02 x the zoom 0.3 s later (starts zoomed,
    then relaxes), or a camera move named zoom-punch / punch-in."""
    fps = tel["fps"]
    frames = tel["frames"]
    out = []
    for sh in tel["shots"]:
        f0, n = sh["start_frame"], sh["frames"]
        if n == 0:
            continue
        a = frames[f0]["cam"]
        b = frames[f0 + min(n - 1, int(round(.3 * fps)))]["cam"]
        if a["move"] == "snap-zoom-out":        # S13: starts tight on purpose and snaps out (not a punch)
            continue
        if a["move"] in ("zoom-punch", "punch-in") or a["zoom"] >= b["zoom"] * 1.02 or a.get("punch", 1) > 1.01:
            out.append(sh["index"])
    return out


def check_camera_moves(tel, ds):
    """S13 (skill §5): one main camera move per shot, and every timed move on the skill's timing (punch in 3-5
    frames to <= 125 % then held, snap zoom out 4-6 frames, slow push 5-12 % over the whole shot, pan 0.3-0.8 s,
    shake 0.2-0.4 s). engine/camera_gate.py measures the curves."""
    from . import camera_gate
    title = "Camera: one main move per shot, moves on the skill's timing (S13)"
    mm = camera_gate.main_moves(tel)
    zt = camera_gate.zoom_timing(tel)
    over = {k: v for k, v in mm.items() if v["n"] > 1}
    bad_t = [x for x in zt if not x["ok"]]
    if tel.get("format") != 2:
        return _item("camera_moves", title, "info", {"shots_over": len(over)},
                     f"format 1 (legacy moves and the global zoom punch): {len(over)} shot(s) with 2+ moves",
                     [{"shot": k, **v} for k, v in over.items()])
    st = "fail" if over else ("warn" if bad_t else "pass")
    det = (f"max {max((v['n'] for v in mm.values()), default=0)} main move(s) per shot; "
           f"{len(zt) - len(bad_t)}/{len(zt)} timed moves on the skill's timing")
    return _item("camera_moves", title, st, {"shots_over": len(over), "timed": len(zt), "off_timing": len(bad_t)},
                 det, [{"shot": k, **v} for k, v in over.items()] + bad_t)


def check_transitions(tel, ds, video=None):
    """S14 (skill §6): whooshes only on whip pans; match cuts line their anchors up; with the video, the whip's
    smear and whoosh (+-2 frames), smash-cut loudness jump (>= 12 LU) and fade to black (luma <= 3)."""
    from . import camera_gate
    title = "Transitions: whip smear + whoosh, match, smash, fade (S14)"
    if tel.get("format") != 2:
        return _item("transitions", title, "info", None, "format 1 (legacy transitions)")
    items = []
    sfx = camera_gate.transition_sfx(tel)
    if not sfx["ok"]:
        items.append({"check": "transition_sfx", **sfx})
    items += [dict(x, check="match_cut") for x in camera_gate.match_cuts(tel) if not x["ok"]]
    n_pix = 0
    if video:
        frames = camera_gate._gray_frames(video)
        audio = camera_gate.decode_audio(video)
        for name, res in (("whip", camera_gate.whips(video, tel, frames, audio)),
                          ("smash", camera_gate.smash_cuts(video, tel, audio, frames)),
                          ("fade", camera_gate.fades(video, tel, frames))):
            n_pix += len(res)
            items += [dict({k: v for k, v in x.items() if k != "ratios"}, check=name) for x in res if not x["ok"]]
    kinds = sorted({sh.get("transition") for sh in tel["shots"][1:] if sh.get("transition")})
    det = f"transitions used: {', '.join(kinds) or 'cut'}; whooshes {sfx['whooshes']} (whips + whoosh-cuts " \
          f"{sfx['whips_and_whoosh_cuts']})" + (f"; {n_pix} measured on the video" if video else "; no video")
    return _item("transitions", title, "fail" if items else "pass", {"failed": len(items)}, det, items)


def check_zoom_punch(tel, ds):
    p = punch_shots(tel)
    n = len(tel["shots"])
    share = len(p) / n if n else 0
    st = "pass" if share <= float(ds["punch_share"]) else "fail"
    return _item("zoom_punch", "Zoom punch on at most %d %% of shots (skill §5)" % round(100 * ds["punch_share"]), st,
                 {"punch_shots": len(p), "shots": n, "share": round(share, 3)},
                 f"punch on {len(p)}/{n} shots ({share:.0%})", [tel["shots"][i]["id"] for i in p])


def check_captions(tel, ep):
    n = sum(1 for f in tel["frames"] if f.get("caption"))
    want = bool(ep.get("captions", False))
    st = ("pass" if n else "warn") if want else ("pass" if n == 0 else "fail")
    return _item("captions", "No captions unless asked (skill §1)", st, {"caption_frames": n, "asked": want},
                 f"{n} frame(s) with captions; asked: {want}")


def expected_format(ep):
    spec = output_mod.output_spec(ep)
    exp = {"width": spec.width, "height": spec.height, "fps": spec.fps, "vcodec": "h264"}
    if spec.v2:
        exp.update(profile="High", pix_fmt="yuv420p", acodec="aac", sample_rate=48000, channels=2)
    else:
        exp.update(pix_fmt="yuv420p", acodec="aac")
    return exp


def check_output_format(video, ep):
    if not video:
        return _item("output_format", "Output format (PLATFORM_SPECS)", "not-checked", detail="no video given")
    p = metrics.probe(video)
    exp = expected_format(ep)
    bad = {k: (p.get(k), v) for k, v in exp.items()
           if (abs((p.get(k) or 0) - v) > .01 if k == "fps" else p.get(k) != v)}
    return _item("output_format", "Output format (PLATFORM_SPECS)", "pass" if not bad else "fail",
                 {k: p.get(k) for k in ("width", "height", "fps", "vcodec", "profile", "pix_fmt", "color_space",
                                        "acodec", "sample_rate", "channels", "abitrate", "duration")},
                 "ok" if not bad else "; ".join(f"{k}: got {g}, want {w}" for k, (g, w) in bad.items()))


def video_loudness(video):
    r = subprocess.run([metrics.FFMPEG, "-hide_banner", "-nostats", "-i", str(video), "-vn",
                        "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"], capture_output=True)
    err = r.stderr.decode(errors="replace")
    summ = err[err.rfind("Summary:"):]
    mi = re.search(r"\bI:\s+(-?[\d.]+|-?inf)\s+LUFS", summ)
    mp = re.search(r"Peak:\s+(-?[\d.]+|-?inf)\s+dBFS", summ)
    return (float(mi.group(1)) if mi else None), (float(mp.group(1)) if mp else None)


def check_loudness(video, ds):
    if not video:
        return _item("loudness", "Loudness -14 LUFS, true peak <= -1.5 dBTP", "not-checked", detail="no video given")
    i, tp = video_loudness(video)
    ok = i is not None and abs(i - ds["lufs"]) <= ds["lufs_tol"] and tp is not None and tp <= ds["true_peak"] + .05
    return _item("loudness", "Loudness -14 LUFS, true peak <= -1.5 dBTP", "pass" if ok else "warn",
                 {"lufs": i, "true_peak_dbtp": tp}, f"{i} LUFS, true peak {tp} dBTP")


def sound_checks(video):
    """G11 / S16 (engine/sound_gate.py, measured from <video>.stems/, <video>.sound.json and the MP4): voice loudest,
    a sound on every visible action, silence before the climax, ambience per location."""
    T = {"voice_loudest": "Voice at least 6 LU above music, ambience and effects (every line)",
         "action_sounds": "A sound for every visible action (footsteps on plants, hits, door, buzz: +-1 frame)",
         "climax_silence": "Silence before the biggest moment (quiet window before the climax cut)",
         "ambience": "Ambience per location (a bed under every place; floor -45..-30 LUFS-S between lines)"}
    from . import sound as sound_mod
    if not video or not sound_mod.sound_path(video)[0].exists():
        why = "no video given" if not video else "no stems / sound plan (format 1 or an older render)"
        return [_item(k, t, "not-checked", detail=why) for k, t in T.items()]
    from . import sound_gate
    try:
        rep = sound_gate.measure(video)
    except Exception as e:        # noqa: BLE001 - a broken sidecar is reported, never a crash
        return [_item(k, t, "not-checked", detail=f"sound gate failed: {e}") for k, t in T.items()]
    out = []
    vp = rep["voice_priority"]
    out.append(_item("voice_loudest", T["voice_loudest"], "pass" if vp["ok"] else "fail", vp["min_diff_lu"],
                     f"min voice - others {vp['min_diff_lu']} LU over {len(vp['lines'])} line(s) (need >= "
                     f"{vp['need_lu']})", [r for r in vp["lines"] if not r["ok"]]))
    fs, im = rep["footsteps"], rep["impacts"]
    ok = fs.get("ok", False) and im["ok"]
    out.append(_item("action_sounds", T["action_sounds"], "pass" if ok else "fail",
                     {"plants": fs.get("plants"), "max_offset_frames": fs.get("max_offset_frames"),
                      "impacts": len(im["events"])},
                     f"{fs.get('matched')}/{fs.get('plants')} foot plants with a step within 1 frame, "
                     f"{len(fs.get('stray') or [])} stray steps; {sum(r['ok'] for r in im['events'])}/"
                     f"{len(im['events'])} hits / doors / buzzes on their frame",
                     (fs.get("bad") or []) + (fs.get("stray") or []) + [r for r in im["events"] if not r["ok"]]))
    cl = rep["climax"]
    if cl.get("na"):
        out.append(_item("climax_silence", T["climax_silence"], "warn", None,
                         "no climax marked: add sound: {climax: true} to the shot of the biggest moment"))
    else:
        out.append(_item("climax_silence", T["climax_silence"], "pass" if cl["ok"] else "fail",
                         [c["window_lufs"] for c in cl["climaxes"]],
                         "; ".join(f"{c['shot']}: {c['length_s']} s at {c['window_lufs']} LUFS, jump {c['jump_lu']} LU"
                                   for c in cl["climaxes"]), [c for c in cl["climaxes"] if not c["ok"]]))
    af = rep["ambience_floor"]
    plan = sound_mod.load_plan(video)
    amb = plan.get("ambience") or []
    covered = {a["shot"] for a in amb}
    out.append(_item("ambience", T["ambience"], "pass" if af["ok"] and amb else "warn",
                     sorted({a["id"] for a in amb}),
                     f"{len(covered)} shot(s) with ambience ({', '.join(sorted({a['id'] for a in amb})) or 'none'}); "
                     f"floor in {len(af['gaps'])} gap(s)", [g for g in af["gaps"] if not g["ok"]]))
    return out


def _small_frames(video, idx=None):
    return metrics.iter_video_gray(video, size=(270, 480))


def check_frame1_motion(video, ds):
    if not video:
        return _item("frame1_motion", "Movement on frame 1 (skill §2)", "not-checked", detail="no video given")
    fr = []
    for k, f in enumerate(_small_frames(video)):
        fr.append(f.astype(np.float32))
        if k >= 2:
            break
    v = metrics.frame_diff(fr[0], fr[2]) if len(fr) >= 3 else 0.0
    return _item("frame1_motion", "Movement on frame 1 (skill §2)", "pass" if v >= ds["frame1_motion"] else "fail",
                 round(v, 3), f"mean abs diff frame 0 -> 2 = {v:.2f} (need >= {ds['frame1_motion']})")


def check_still_windows(video, fps, ds):
    """Sliding window: is there any window of still_window_s in which no frame changes from the one before?"""
    if not video:
        return _item("no_still_second", "Something changes at least every second (skill §3)", "not-checked",
                     detail="no video given")
    prev, diffs = None, []
    for f in _small_frames(video):
        f = f.astype(np.float32)
        if prev is not None:
            diffs.append(metrics.frame_diff(prev, f))
        prev = f
    win = max(1, int(round(ds["still_window_s"] * fps)))
    moving = np.array(diffs) >= ds["still_diff"]
    bad, run, start = [], 0, 0
    for k, mv in enumerate(moving):
        if mv:
            if run >= win:
                bad.append((start / fps, (start + run) / fps))
            run = 0
        else:
            if run == 0:
                start = k + 1
            run += 1
    if run >= win:
        bad.append((start / fps, (start + run) / fps))
    return _item("no_still_second", "Something changes at least every second (skill §3)",
                 "pass" if not bad else "warn", len(bad), f"{len(bad)} still stretch(es) >= {ds['still_window_s']} s",
                 [{"from": round(a, 2), "to": round(b, 2)} for a, b in bad])


# ------------------------------------------------------------------ S17: frame 1, punchline, ending, text, key action
def _fps(tel):
    return float(tel["fps"])


def _shot_span(tel, i):
    sh = tel["shots"][i]
    return sh["start_frame"] / _fps(tel), (sh["start_frame"] + sh["frames"]) / _fps(tel)


def voice_windows(tel, ep, video=None, preset=None):
    """-> [(t0, t1, shot index)] absolute seconds of every spoken line: the render's sound plan, else lead-in to
    tail of each spoken shot (dry run; a shot's own lead_in / tail, else the preset's pacing ones when given)."""
    if video:
        try:
            from . import sound as sound_mod
            if sound_mod.sound_path(video)[0].exists():
                plan = sound_mod.load_plan(video)
                return [(float(r["t0"]), float(r["t1"]), int(r["shot"])) for r in plan.get("lines") or []]
        except Exception:       # noqa: BLE001 - fall back to the shot layout
            pass
    shots = ep.get("shots") or []
    out = []
    for i, tsh in enumerate(tel["shots"]):
        s = shots[i] if i < len(shots) else {}
        if not tsh.get("speaker"):
            continue
        a, b = _shot_span(tel, i)
        pc = (preset or {}).get("pacing") or {}
        t0 = a + float(s.get("lead_in", pc.get("lead_in", .15)) or 0)
        t1 = max(t0, b - float(s.get("tail", pc.get("tail", .25)) or 0))
        out.append((t0, t1, i))
    return out


def _sound_events(tel, ep, video):
    """Onsets (s) of sfx / foley / transition sounds: the sound plan, else the episode's sfx times."""
    if video:
        try:
            from . import sound as sound_mod
            if sound_mod.sound_path(video)[0].exists():
                plan = sound_mod.load_plan(video)
                return sorted(float(e["at"]) for e in plan.get("events") or [] if e.get("kind") not in ("line", "cue")
                              and e.get("at") is not None)
        except Exception:       # noqa: BLE001
            pass
    out = []
    for i, s in enumerate(ep.get("shots") or []):
        if i >= len(tel["shots"]):
            break
        a, b = _shot_span(tel, i)
        for x in s.get("sfx") or []:
            try:
                at = float(x.get("at", 0) or 0)
            except (TypeError, ValueError):
                continue
            out.append(b + at if at < 0 else a + at)
    return sorted(out)


def _beat_of(tel, ep, i):
    b = tel["shots"][i].get("beat")
    if b is None and i < len(ep.get("shots") or []):
        b = (ep["shots"][i] or {}).get("beat")
    return b


def _climax_shots(tel, ep):
    out = set()
    snd = ep.get("sound") if isinstance(ep.get("sound"), dict) else {}
    ids = [sh["id"] for sh in tel["shots"]]
    if isinstance(snd.get("climax"), str) and snd["climax"] in ids:
        out.add(ids.index(snd["climax"]))
    for i, s in enumerate(ep.get("shots") or []):
        if i < len(ids) and isinstance(s.get("sound"), dict) and s["sound"].get("climax"):
            out.add(i)
    return out


def _still_frames(tel, t0, t1, ds):
    """Max camera / face motion per frame between t0 and t1 (frame pairs across a cut are skipped)."""
    fps = _fps(tel)
    frames = tel["frames"]
    f0, f1 = max(0, int(math.floor(t0 * fps))), min(len(frames) - 1, int(math.ceil(t1 * fps)))
    zmax = pmax = 0.0
    sc = float(tel.get("scale", 1.5))
    for f in range(f0 + 1, f1 + 1):
        a, b = frames[f - 1], frames[f]
        if a["s"] != b["s"]:
            continue
        ca, cb = a.get("cam") or {}, b.get("cam") or {}
        if ca.get("zoom") and cb.get("zoom"):
            zmax = max(zmax, abs(cb["zoom"] / ca["zoom"] - 1))
            pmax = max(pmax, math.hypot(cb.get("cx", 0) - ca.get("cx", 0), cb.get("cy", 0) - ca.get("cy", 0)) * sc
                       * cb["zoom"])
        fa = {c["id"]: c for c in a.get("chars", [])}
        for c in b.get("chars", []):
            o = fa.get(c["id"])
            if o is None or not c.get("face") or not o.get("face"):
                continue
            ax, ay = (o["face"][0] + o["face"][2]) / 2, (o["face"][1] + o["face"][3]) / 2
            bx, by = (c["face"][0] + c["face"][2]) / 2, (c["face"][1] + c["face"][3]) / 2
            pmax = max(pmax, math.hypot(bx - ax, by - ay))
    ok = zmax <= float(ds["punch_still_zoom"]) and pmax <= float(ds["punch_still_px"])
    return ok, round(zmax, 5), round(pmax, 2)


def _moods_at(tel, t, exclude=None):
    fps = _fps(tel)
    f = max(0, min(len(tel["frames"]) - 1, int(round(t * fps))))
    fr = tel["frames"][f]
    return fr["s"], {c["id"]: c.get("mood") for c in fr.get("chars", []) if c["id"] != exclude}


def check_punchline(tel, ep, ds, video=None):
    """§3 / §17: every punchline or scare beat (`beat: punchline|scare`, or the climax shot) has 0.4-1 s of stillness
    without voice before its hit, and a reaction within 1 s after it (a listener's mood changes, or the next shot
    is a reaction: `beat: reaction`, a silent shot or a `react:` wave)."""
    title = "Punchline or scare preceded by a pause and followed by a reaction (skill §3)"
    targets = sorted({i for i in range(len(tel["shots"])) if _beat_of(tel, ep, i) in PUNCH_BEATS}
                     | _climax_shots(tel, ep))
    if not targets:
        genre = str(ep.get("genre", ""))
        st = "warn" if genre in ("comedy", "horror", "thriller", "drama", "romance", "kids") else "info"
        return _item("punchline", title, st, None, "no punchline / scare marked: add beat: punchline (or scare) "
                                                   "to the shot that hits")
    lines = voice_windows(tel, ep, video)
    eshots = ep.get("shots") or []
    items, bad = [], 0
    win = float(ds["reaction_window"])
    for i in targets:
        a, b = _shot_span(tel, i)
        own = [w for w in lines if w[2] == i]
        hit = own[0][0] if own else a
        end = own[-1][1] if own else b
        before = [w[1] for w in lines if w[1] <= hit + 1e-3 and w[2] != i]
        gap = hit - max(before) if before else hit
        pause_ok = gap >= float(ds["punch_pause_min"]) - 1e-3
        still_ok, zmax, pmax = _still_frames(tel, max(0.0, hit - float(ds["punch_pause_min"])), hit, ds)
        spk = tel["shots"][i].get("speaker")
        s0, m0 = _moods_at(tel, end - .05, spk)
        react = None
        fps = _fps(tel)
        f_end = int(round(end * fps))
        for f in range(f_end, min(len(tel["frames"]), int(round((end + win) * fps)) + 1)):
            fr = tel["frames"][f]
            if fr["s"] != s0:
                nxt = eshots[fr["s"]] if fr["s"] < len(eshots) else {}
                if _beat_of(tel, ep, fr["s"]) == "reaction" or not tel["shots"][fr["s"]].get("speaker") or \
                        nxt.get("react") is not None:
                    react = f"shot {tel['shots'][fr['s']]['id']}"
                    break
                s0, m0 = fr["s"], {c["id"]: c.get("mood") for c in fr.get("chars", []) if c["id"] != spk}
                continue
            for c in fr.get("chars", []):
                if c["id"] != spk and c["id"] in m0 and c.get("mood") != m0[c["id"]]:
                    react = f"{c['id']} {m0[c['id']]} -> {c.get('mood')}"
                    break
            if react:
                break
        if react is None and i < len(eshots) and eshots[i].get("react") is not None:
            react = "react wave in the shot"
        ok = pause_ok and still_ok and react is not None
        bad += not ok
        items.append({"shot": tel["shots"][i]["id"], "beat": _beat_of(tel, ep, i) or "climax",
                      "pause_s": round(gap, 2), "still": still_ok, "zoom_step": zmax, "move_px": pmax,
                      "reaction": react, "ok": ok})
    return _item("punchline", title, "pass" if not bad else "fail", {"beats": len(items), "bad": bad},
                 "; ".join(f"{it['shot']}: pause {it['pause_s']} s{'' if it['still'] else ' (moving)'}, "
                           f"reaction {it['reaction'] or 'none'}" for it in items), [it for it in items if not it["ok"]])


def check_ending(tel, ep, ds, video=None, preset=None):
    """§13 / §17: the reel ends on its peak (the last shot, or the last two when the last is the reaction, carries a
    climax / cliffhanger / punchline / scare / gag / fact / turn beat, or the episode marks `cliffhanger:`), stops
    within 1 s after the last event (voice end, sound onset), part 2+ opens with a recap of at most 2 s, and a
    looping ending matches the first frame (SSIM >= 0.6). S7: the loop is `loop: true` / `loop: sentence`, or with
    craft_version 2 the preset's loop default (engine/loop_end.py); `loop: sentence` also needs the last line to
    run on into the first (`loop_join`)."""
    title = "Ending on the peak, stops within 1 s, recap for part 2+, loop (skill §13)"
    n = len(tel["shots"])
    if not n:
        return _item("ending", title, "not-checked", detail="no shots")
    beats = [_beat_of(tel, ep, i) for i in range(n)]
    tail_beats = [beats[-1]] + ([beats[-2]] if n > 1 and beats[-1] == "reaction" else [])
    clim = _climax_shots(tel, ep)
    peak = any(b in PEAK_BEATS for b in tail_beats) or bool(ep.get("cliffhanger")) or \
        bool(clim & {n - 1, n - 2})
    marked = any(beats) or bool(ep.get("cliffhanger")) or bool(clim)
    dur = len(tel["frames"]) / _fps(tel)
    lines = voice_windows(tel, ep, video)
    # S2 (craft_version 2): the tail is measured from the last line or a later hit, not from any sound event
    # (ambience, foley and transition whooshes no longer hide a long tail)
    evs = _marks(tel, ep, video)[1] if presets_mod.craft_on(ep) else _sound_events(tel, ep, video)
    last = max([w[1] for w in lines] + [e for e in evs if e <= dur] + [0.0])
    fade = 0.0
    end = ep.get("end")
    if (end == "fade-black" or (isinstance(end, dict) and end.get("type") == "fade-black")):
        fade = float((end if isinstance(end, dict) else {}).get("out", .3) or .3)
    tail = dur - last
    tail_ok = tail <= float(ds["end_tail_s"]) + fade + 1e-3
    bits, st = [], "pass"
    if not marked:
        st = "warn"
        bits.append("no beats marked (add beat: climax / cliffhanger / punchline to the last shot)")
    elif not peak:
        st = "fail"
        bits.append(f"last beat {beats[-1] or 'none'} is not a peak ({', '.join(PEAK_BEATS)})")
    else:
        bits.append(f"ends on {'/'.join(b for b in tail_beats if b) or 'cliffhanger'}")
    bits.append(f"last event at {last:.2f} s, video {dur:.2f} s (tail {tail:.2f} s)")
    if not tail_ok:
        st = "fail"
    part = ep.get("part")
    recap = None
    if isinstance(part, int) and part > 1:
        a, b = _shot_span(tel, 0)
        recap = beats[0] == "recap" and (b - a) <= float(ds["recap_max_s"]) + .1
        bits.append(f"part {part}: recap {'ok' if recap else 'missing (first shot beat: recap, <= 2 s)'}")
        if not recap and st == "pass":
            st = "warn"
    loop, join = None, None
    lmode = loop_end.mode(ep, preset)
    if lmode == "sentence":
        join = loop_end.sentence_join(ep)
        bits.append("sentence loop: " + ("the last line runs into line 1" if join["ok"] else join["why"]))
        if not join["ok"]:
            st = "fail"
    setup = tel.get("loop") if isinstance(tel.get("loop"), dict) else None
    if lmode and setup:
        if setup.get("why"):
            bits.append(f"loop set-up: {setup['why']}")
        elif setup.get("changed") or setup.get("camera"):
            bits.append("loop set-up: the last shot took shot 1's " +
                        ", ".join(setup.get("changed", []) + (["camera"] if setup.get("camera") else [])))
        if setup.get("note"):
            bits.append(f"loop: {setup['note']}")
    if lmode:
        if video:
            fr = list(metrics.iter_video_gray(video, size=(270, 480)))
            loop = round(float(metrics.ssim(fr[0].astype(np.float32), fr[-1].astype(np.float32))), 3) if fr else None
            bits.append(f"loop SSIM {loop}")
            if loop is None or loop < float(ds["loop_ssim"]):
                st = "fail"
                if setup is not None:      # S7: the engine matched the set-up; the rest is the script's
                    bits.append("the last frame still differs from frame 1: end on shot 1's character, pose and "
                                "framing, or set loop: false")
        else:
            bits.append("loop: not checked (no video)")
    return _item("ending", title, st, {"peak": peak, "tail_s": round(tail, 2), "recap": recap, "loop_ssim": loop,
                                       **({"loop": lmode} if lmode else {}),
                                       **({"loop_join": join["ok"]} if join is not None else {})},
                 "; ".join(bits))


HIT_KINDS = ("sfx", "climax-hit", "hit")


def _marks(tel, ep, video=None):
    """-> (quiet windows [(t0, t1)], hit onsets [s]) of a render: the sound plan, else from the episode (dry run:
    smash-cut quiets and climax silences before their cuts; sfx at their times, climax hits on their cuts)."""
    if video:
        try:
            from . import sound as sound_mod
            if sound_mod.sound_path(video)[0].exists():
                plan = sound_mod.load_plan(video)
                return ([tuple(map(float, q)) for q in plan.get("quiet") or []],
                        sorted(float(e["at"]) for e in plan.get("events") or []
                               if e.get("kind") in HIT_KINDS and e.get("at") is not None))
        except Exception:       # noqa: BLE001 - fall back to the episode
            pass
    from . import transitions as trn
    quiet, hits = [], []
    clim = _climax_shots(tel, ep)
    shots = ep.get("shots") or []
    for i in range(len(tel["shots"])):
        s = shots[i] if i < len(shots) else {}
        a, _b = _shot_span(tel, i)
        q = trn.quiet_of(s)
        if i in clim and i > 0:
            c = (s.get("sound") or {}).get("climax") if isinstance(s.get("sound"), dict) else None
            q = max(q, float(c.get("quiet", .7)) if isinstance(c, dict) and isinstance(c.get("quiet"), (int, float))
                    else .7)
            hits.append(a)
        if q > 0 and i > 0:
            quiet.append((max(0.0, a - q), a))
    hits = sorted(set(hits) | set(_sound_events(tel, ep, None)))
    return quiet, hits


def _walk_plans(source, root, ep, spans):
    """{shot index: walk plans at the rendered length} (deadair._walks) for the shots with a walk, so the measure
    counts a walk's own time (arrival, turn, the hold before the cut) as scripted. {} when there is none or the
    scene cannot be built."""
    from . import deadair, render, sound as sound_mod
    shots = ep.get("shots") or []
    if source is None or not any(sound_mod._has_walk(s) for s in shots):
        return {}
    try:
        import copy
        R = render.prepare(copy.deepcopy(source) if isinstance(source, dict) else source, root)
        out = {}
        for k, (a, b) in enumerate(spans):
            if k < len(R["shots"]):
                w = deadair._walks(R, k, b - a)
                if w:
                    out[k] = w
        return out
    except Exception:          # noqa: BLE001 - measure without them
        return {}


def shot_lengths(tel):
    """B1: the length (s) of every shot as cut (a cut shot's pieces count one by one) -> [(id, seconds)]."""
    fps = _fps(tel)
    return [(sh.get("id"), sh["frames"] / fps) for sh in tel["shots"]]


def check_rhythm(tel, ep, ds, preset, video=None, source=None, root=ROOT, cut_tel=None):
    """S2 (IMPROVEMENTS.md section 5 `rhythm`): with craft_version 2, the unmarked silence between two lines stays
    within the genre's rhythm.max_gap and the reel stops within rhythm.tail after its last line or a later hit.
    Silent shots, quiet windows (smash cut, climax), a line's pause beyond the default lead-in and an explicit shot
    `tail:` are marked silence, not dead air. B1: no shot as cut (cut_tel: the telemetry with the cut planner's
    pieces) is longer than rhythm.max_shot (fail; the planner's reason is named for a shot it left whole), and the
    average shot is within rhythm.avg_shot (warn). Older episodes: the measures only (info)."""
    from . import deadair
    title = "Rhythm: shot lengths, no dead air between lines, short tail (improvements B1, S2)"
    if not tel["shots"]:
        return _item("rhythm", title, "not-checked", detail="no shots")
    fps = _fps(tel)
    total = len(tel["frames"]) / fps
    lines = voice_windows(tel, ep, video, preset)
    if not lines:
        return _item("rhythm", title, "info", detail="no spoken lines")
    quiet, hits = _marks(tel, ep, video)
    spans = [_shot_span(tel, i) for i in range(len(tel["shots"]))]
    fade = 0.0
    end = ep.get("end")
    if end == "fade-black" or (isinstance(end, dict) and end.get("type") == "fade-black"):
        fade = float((end if isinstance(end, dict) else {}).get("out", .3) or .3)
    m = deadair.measure(lines, spans, ep.get("shots") or [], preset, quiet, hits, total, fade, fps,
                        _walk_plans(source, root, ep, spans))
    rh = presets_mod.craft_settings(preset, ep)["rhythm"]
    on = presets_mod.craft_on(ep)
    tol = 1.0 / fps + 1e-3
    ids = [sh.get("id") for sh in tel["shots"]]
    bad = []
    if rh.get("max_gap") is not None:
        bad += [f"{ids[g['from']]} -> {ids[g['to']]}: {g['dead']:.2f} s dead air (gap {g['gap']:.2f} s) > "
                f"max_gap {rh['max_gap']}" for g in m["gaps"] if g["dead"] > rh["max_gap"] + tol]
    if rh.get("tail") is not None and m.get("tail") is not None and m["tail"] > rh["tail"] + tol:
        bad.append(f"tail {m['tail']:.2f} s after the last line or hit > rhythm.tail {rh['tail']}")
    ct = cut_tel if cut_tel is not None else tel
    lens = shot_lengths(ct)
    avg = sum(x for _i, x in lens) / len(lens) if lens else 0.0
    longest = max(lens, key=lambda p: p[1]) if lens else (None, 0.0)
    skipped = {r.get("id"): r.get("why") for r in ((ct.get("cuts") or {}).get("skipped") or [])}
    warn = []
    if rh.get("max_shot") is not None:
        bad += [f"{sid}: {x:.2f} s shot > max_shot {rh['max_shot']}"
                + (f" (not cut: {skipped[sid]})" if skipped.get(sid) else "")
                for sid, x in lens if x > rh["max_shot"] + tol]
    if rh.get("avg_shot") is not None and avg > rh["avg_shot"] + tol:
        warn.append(f"average shot {avg:.2f} s > avg_shot {rh['avg_shot']}")
    ncut = len(((ct.get("cuts") or {}).get("shots")) or [])
    det = (f"shots average {avg:.2f} s, longest {longest[1]:.2f} s ({longest[0]})"
           + (f", {ncut} shot(s) cut by the planner" if ncut else "")
           + f"; longest dead air between lines {m['max_dead']:.2f} s, tail {m.get('tail', 0):.2f} s"
           + (f" (genre max_gap {rh['max_gap']}, tail {rh['tail']}, avg_shot {rh.get('avg_shot')}, "
              f"max_shot {rh.get('max_shot')})" if on else " (craft_version 2 not set: measured only)"))
    rules = any(rh.get(k) is not None for k in ("max_gap", "tail", "max_shot", "avg_shot"))
    st = ("fail" if bad else "warn" if warn else "pass") if on and rules else "info"
    return _item("rhythm", title, st, {"max_dead_s": round(m["max_dead"], 3), "tail_s": m.get("tail"),
                                       "max_gap": rh.get("max_gap"), "tail_max": rh.get("tail"),
                                       "avg_shot_s": round(avg, 3), "max_shot_s": round(longest[1], 3),
                                       "shots_as_cut": len(lens), "avg_shot": rh.get("avg_shot"),
                                       "max_shot": rh.get("max_shot"), "cut_shots": ncut,
                                       "gaps": m["gaps"]}, det, (bad + warn) if on else [])


def _frame1_sizes(fr, W_, H_):
    """(biggest visible face as a share of the height, biggest striking object as a share of the frame) on one
    telemetry frame: an object is a character's ECU / insert key box, a framed or held object, or the data card."""
    face = 0.0
    obj = 0.0
    for c in fr.get("chars", []):
        if c.get("opacity", 1) <= .05 or c.get("offscreen") or c.get("back"):
            continue
        f = c.get("face")
        if f:
            face = max(face, (min(f[3], H_) - max(f[1], 0)) / H_)
        k = c.get("key")
        if k:
            obj = max(obj, max(0, min(k[2], W_) - max(k[0], 0)) * max(0, min(k[3], H_) - max(k[1], 0)) / (W_ * H_))
    for o in fr.get("objs", []):
        b = o["box"]
        obj = max(obj, max(0, min(b[2], W_) - max(b[0], 0)) * max(0, min(b[3], H_) - max(b[1], 0)) / (W_ * H_))
    ins = (fr.get("extras") or {}).get("insert")
    if ins:
        b = ins["box"]
        obj = max(obj, (b[2] - b[0]) * (b[3] - b[1]) / (W_ * H_))
    return face, obj


def check_frame1_subject(tel, ds):
    """§2: frame 1 shows a face at least 18 % of the height, or a framed object / insert card at least 15 % of the
    frame (an ECU / insert key, a held object, the data card)."""
    title = "Frame 1 shows a big face or a striking object (skill §2)"
    if not tel["frames"]:
        return _item("frame1_subject", title, "not-checked", detail="no frames")
    face, obj = _frame1_sizes(tel["frames"][0], float(tel["width"]), float(tel["height"]))
    ok = face >= float(ds["frame1_face"]) or obj >= float(ds["frame1_object"])
    return _item("frame1_subject", title, "pass" if ok else "warn", {"face_h": round(face, 3), "object": round(obj, 3)},
                 f"biggest face {face:.0%} of the height, biggest object {obj:.0%} of the frame (need a face >= "
                 f"{ds['frame1_face']:.0%} or an object >= {ds['frame1_object']:.0%})")


def check_hook(tel, cut_tel, ep, ds, preset, video=None, root=ROOT):
    """B2 (craft_version 2, replaces the frame-1 pixel-difference test): shot 1 as cut within the genre's
    hook.max_len, the focus face's mood meets hook.min_mood, a face at least 25 % of the frame height (or an insert key,
    held object or data card of frame1_object, measured as frame1_subject does), readable text or speech by 0.5 s,
    and a count-up's final value on screen by 0.5 s."""
    from . import hook as hook_mod, inserts
    title = "Hook: shot 1 short, strong face, text or voice and numbers by 0.5 s (B2)"
    if not cut_tel["shots"] or not cut_tel["frames"]:
        return _item("hook", title, "not-checked", detail="no shots")
    hs = hook_mod.settings(ep, preset) or {}
    fps = _fps(cut_tel)
    by = hook_mod.BY_S
    W_, H_ = float(cut_tel["width"]), float(cut_tel["height"])
    len0 = cut_tel["shots"][0]["frames"] / fps
    max_len = hs.get("max_len")
    has_texts = any("texts" in fr for fr in cut_tel["frames"])
    t_text = None
    for fr in cut_tel["frames"]:
        if fr["f"] / fps > by + 1e-6:
            break
        if any(tx.get("src") in READABLE_TEXT for tx in fr.get("texts") or []):
            t_text = fr["f"] / fps
            break
    t_voice = min([w[0] for w in voice_windows(tel, ep, video)], default=None)
    fr0 = cut_tel["frames"][0]
    face, obj = _frame1_sizes(fr0, W_, H_)      # the same face / object measure as frame1_subject (skill §2)
    s0 = (ep.get("shots") or [{}])[0]
    fi = hook_mod.focus_index(s0)
    who = s0["cast"][fi].get("who") if fi is not None else None
    mood = next((c.get("mood") for c in fr0.get("chars", []) if c.get("id") == who), None) if who else None
    rev = False
    if who:
        try:
            from . import characters as chars_mod
            rev = hook_mod.revered(who, {who: (ep.get("character_defs") or {}).get(who) or
                                         chars_mod.load_character(who, root)}, ep, root)
        except Exception:       # noqa: BLE001 - an unknown character is not revered
            rev = False
    min_mood = hs.get("min_mood") or "any"
    drawn = hook_mod.drawn_mood(mood, rev)
    mood_ok = mood is None or hook_mod.mood_ok(drawn, min_mood, rev)
    spec = s0.get("insert") if isinstance(s0.get("insert"), dict) else None
    t_num = final = None
    if spec and spec.get("kind") == "count_up" and "to" in spec:
        final = (str(spec.get("prefix", "")) + inserts.fmt_num(float(spec["to"]), int(spec.get("decimals", 0)),
                                                               spec.get("grouping", "indian"))
                 + str(spec.get("suffix", ""))).strip()
        if has_texts:
            for fr in cut_tel["frames"]:
                if fr["s"] != 0:
                    break
                if any(tx.get("src") == "insert" and str(tx.get("text", "")).strip() == final[:40]
                       for tx in fr.get("texts") or []):
                    t_num = fr["f"] / fps
                    break
        else:               # dry run: the card's own timing (the hook lands a count-up in LAND_FRAMES frames)
            sp = dict(spec)
            sp.setdefault("land", max(1, int(round(hook_mod.LAND_FRAMES * fps / 30.0))))
            f0, n = inserts.window(sp, len0, fps)
            B = inserts.beats(sp, n)
            t_num = (f0 + B[0] + B[1] - 1) / fps
    t_first = min([x for x in (t_text, t_voice) if x is not None], default=None)
    fails, warns = [], []
    if t_first is None or t_first > by + 1e-6:
        fails.append(f"no readable text or voice by {by} s (first voice at "
                     f"{'-' if t_voice is None else f'{t_voice:.2f} s'})")
    if face < hook_mod.FACE_MIN and obj < float(ds["frame1_object"]):
        fails.append(f"frame 1's biggest face is {face:.0%} of the height and its biggest object "
                     f"{obj:.0%} of the frame (need a face of {hook_mod.FACE_MIN:.0%}, or an insert, held object or "
                     f"data card of {float(ds['frame1_object']):.0%})")
    if final is not None and (t_num is None or t_num > by + 1e-6):
        fails.append(f"the count-up shows its final value {final} at "
                     f"{'never in shot 1' if t_num is None else f'{t_num:.2f} s'} (need by {by} s)")
    if isinstance(max_len, (int, float)) and len0 > float(max_len) + .5 / fps:
        warns.append(f"shot 1 is {len0:.2f} s on screen (genre hook.max_len {max_len} s): shorten line 1")
    if rev and mood is not None and drawn != mood:
        warns.append(f"{who} is revered: shot 1 asks for {mood}, which the reverence rules draw as {drawn} "
                     f"(sensitivity F9): write {drawn} in shot 1")
    elif not mood_ok:
        warns.append(f"{who}'s face on frame 1 is {drawn} (genre hook.min_mood {min_mood})")
    st = "fail" if fails else "warn" if warns else "pass"
    val = {"shot1_s": round(len0, 3), "max_len": max_len, "face_h": round(face, 3), "object": round(obj, 3),
           "text_s": None if t_text is None else round(t_text, 3),
           "voice_s": None if t_voice is None else round(t_voice, 3), "mood": mood, "drawn_mood": drawn,
           "min_mood": min_mood,
           "number_s": None if t_num is None else round(t_num, 3), "number": final}
    det = (f"shot 1 {len0:.2f} s (max {max_len}); face {face:.0%} of the height, object {obj:.0%} of the frame; "
           f"first text "
           f"{'-' if t_text is None else f'{t_text:.2f} s'}, voice {'-' if t_voice is None else f'{t_voice:.2f} s'}; "
           f"mood {mood} ({min_mood})" + (f"; count-up final at {'-' if t_num is None else f'{t_num:.2f} s'}"
                                          if final is not None else ""))
    return _item("hook", title, st, val, det, fails + warns)


def _texts(tel):
    if not any("texts" in fr for fr in tel["frames"]):
        return None
    out = {}
    for fr in tel["frames"]:
        for tx in fr.get("texts") or []:
            if tx.get("src") not in READABLE_TEXT:
                continue
            key = (fr["s"], tx["src"], re.sub(r"\d", "#", tx.get("text", "")))    # a counting number is one text
            out.setdefault(key, []).append((fr["f"], tx))
    return out


def _off_frame(b, tel):
    """True when box b (output px) lies wholly outside the frame: not on screen at all (B1: a close-up of a reader
    frames the page out), so it is no on-screen text or key action."""
    return b[2] <= 0 or b[3] <= 0 or b[0] >= tel["width"] or b[1] >= tel["height"]


def check_text_safe_box(tel, ds):
    """PLATFORM_SPECS: every readable on-screen text (captions, insert cards, FX words, prop text) inside the safe
    box (x 65-950, y 269-1248 at 1080x1920) on every frame it shows, beyond safe_zone_frames frames."""
    title = "On-screen text inside the platform safe box"
    tx = _texts(tel)
    if tx is None:
        return _item("text_safe_box", title, "not-checked", detail="telemetry has no text records (older render or "
                                                                   "dry run)")
    sb = tel.get("safe_box") or _zone_px(tel_mod.SAFE_BOX_FRAC, tel["width"], tel["height"])
    bad = []
    for (s, src, text), recs in sorted(tx.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        out = [f for f, r in recs if _outside(r["box"], sb) and not _off_frame(r["box"], tel)]
        if len(out) > int(ds["safe_zone_frames"]):
            bad.append({"shot": tel["shots"][s]["id"], "src": src, "text": text, "frames": len(out),
                        "box": recs[len(recs) // 2][1]["box"]})
    return _item("text_safe_box", title, "pass" if not bad else "fail", {"texts": len(tx), "outside": len(bad)},
                 f"{len(tx)} text item(s), {len(bad)} outside the safe box", bad[:20])


def check_text_size(tel, ds):
    """docs/REPO_EVAL.md 4c: readable text is at least 56 px (font size in output px at 1080x1920, measured on the
    frames it shows, at its settled size: the biggest size it reaches)."""
    lim = float(ds["text_min_px"])
    title = f"Readable text at least {lim:.0f} px"
    tx = _texts(tel)
    if tx is None:
        return _item("text_size", title, "not-checked", detail="telemetry has no text records (older render or "
                                                               "dry run)")
    k = float(tel["width"]) / 1080.0
    small = []
    sizes = []
    for (s, src, text), recs in sorted(tx.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2])):
        px = max(r["px"] for _, r in recs) / k
        sizes.append(px)
        if px < lim - .05:
            small.append({"shot": tel["shots"][s]["id"], "src": src, "text": text, "px": round(px, 1)})
    return _item("text_size", title, "pass" if not small else "fail",
                 {"texts": len(sizes), "min_px": round(min(sizes), 1) if sizes else None},
                 (f"{len(sizes)} text item(s), smallest {min(sizes):.1f} px" if sizes else "no on-screen text")
                 + (f", {len(small)} below {lim:.0f} px" if small else ""), small[:20])


def check_key_action_safe(tel, ds):
    """PLATFORM_SPECS: key action inside the safe box: held objects and the data card (beyond safe_zone_frames
    frames per shot; an object thrown by physics may leave the frame)."""
    title = "Key action (held objects, insert card) inside the platform safe box"
    sb = tel.get("safe_box") or _zone_px(tel_mod.SAFE_BOX_FRAC, tel["width"], tel["height"])
    counts = {}
    n = 0
    for fr in tel["frames"]:
        if (fr.get("cam") or {}).get("snap"):
            continue
        entering = {c["id"] for c in fr.get("chars", []) if c.get("enter")}
        for o in fr.get("objs", []):
            if o.get("kind") != "held" or not o.get("holder"):
                continue
            if o["holder"] in entering:
                continue            # a walker carrying it on its way in or out (as the platform face check)
            n += 1
            if _off_frame(o.get("key_box") or o["box"], tel):
                continue            # B1: wholly off the frame (a close-up frames the item out): nothing to see
            if _outside(o.get("key_box") or o["box"], sb):      # G15: an open page's key action is its writing
                counts.setdefault((fr["s"], f"{o['holder']}:{o['id']}"), []).append(fr["f"])
        ins = (fr.get("extras") or {}).get("insert")
        if ins:
            n += 1
            if _outside(ins["box"], sb):
                counts.setdefault((fr["s"], f"insert:{ins['kind']}"), []).append(fr["f"])
    bad = {k: v for k, v in counts.items() if len(v) > int(ds["safe_zone_frames"])}
    items = [{"shot": tel["shots"][s]["id"], "what": w, "frames": len(v)} for (s, w), v in sorted(bad.items())]
    if not n:
        return _item("key_action_safe", title, "info", 0, "no held objects or insert cards")
    return _item("key_action_safe", title, "pass" if not bad else "fail", {"outside": len(bad)},
                 f"{len(bad)} held object / card run(s) outside the safe box", items)


KEY_GESTURES = framing.KEY_GESTURES                   # G15: a raised teaching hand is key action (the safe box)
ARM_SIZES = ("full", "medium")                       # sizes that frame the arms whole (a close-up may cut them)


def check_insert_faces(tel, ds):
    """G15: an insert frames the object, not a face cut by the frame edge: any face whose eyes are on screen must
    be wholly inside the platform safe box (a chin at the top edge, eyes off screen, is fine; a frame edge across
    the eyes or the brow is not)."""
    title = "Inserts show no face cut at the eyes or brow"
    sb = tel.get("safe_box") or _zone_px(tel_mod.SAFE_BOX_FRAC, tel["width"], tel["height"])
    W, H = tel["width"], tel["height"]
    counts, n = {}, 0
    for sh in tel["shots"]:
        if sh.get("size") != "insert":
            continue
        for fr in _shot_frames(tel, sh):
            for ch in fr.get("chars", []):
                if ch.get("opacity", 1) <= .05 or not ch.get("face"):
                    continue
                n += 1
                e = ch.get("eyes") or ch["face"]
                eyes_on = e[3] > 0 and e[1] < H and e[2] > 0 and e[0] < W
                if eyes_on and _outside(ch["face"], sb):
                    counts.setdefault((sh["id"], ch["id"]), []).append(fr["f"])
    bad = {k: v for k, v in counts.items() if len(v) > int(ds["safe_zone_frames"])}
    items = [{"shot": s_, "who": w, "frames": len(v), "first": v[0]} for (s_, w), v in sorted(bad.items())]
    if not n:
        return _item("insert_faces", title, "info", 0, "no characters in insert shots")
    return _item("insert_faces", title, "pass" if not bad else "fail", {"cut": len(bad)},
                 f"{len(bad)} insert face run(s) with the eyes on screen but the face cut / outside the safe box",
                 items)


def check_arms_in_frame(tel, ds):
    """G15: in full and medium shots a realistic (detail-tier) focus figure's arms stay whole: no elbow out past a
    side edge while its shoulder or hand is on screen (an arm that leaves the frame and re-enters at the hand reads
    as broken), and the raised hand of a teaching gesture (KEY_GESTURES) inside the platform safe box (key action).
    The framing solver guarantees both for detail-tier figures (framing.measure arm_boxes); cartoon figures keep
    the G14 rule (gesture hands inside the frame), so they are not checked here."""
    title = "Arms whole in the frame; raised teaching hands in the safe box"
    sb = tel.get("safe_box") or _zone_px(tel_mod.SAFE_BOX_FRAC, tel["width"], tel["height"])
    W, H = tel["width"], tel["height"]
    counts, n = {}, 0
    for sh in tel["shots"]:
        if sh.get("size") not in ARM_SIZES:
            continue
        for fr in _shot_frames(tel, sh):
            if (fr.get("cam") or {}).get("snap"):
                continue
            for ch in _focus_chars(fr):
                j = (ch.get("rig") or {}).get("j") or {}
                if ch.get("enter") or ch.get("opacity", 1) <= .05 or not j.get("elbow"):
                    continue
                if ch.get("gesture") == "point" or float((ch.get("rig") or {}).get("band_k", 1.0)) >= 1.0:
                    continue                    # a point may aim at someone off screen; cartoon figures: G14 rule
                n += 1
                for i in range(2):
                    s_, e_, h_ = j["shoulder"][i], j["elbow"][i], j["hand"][i]
                    on = lambda p: 0 <= p[0] <= W and 0 <= p[1] <= H
                    if (e_[0] < 0 or e_[0] > W) and (on(s_) or on(h_)):
                        counts.setdefault((sh["id"], ch["id"], "arm cut at the side edge"), []).append(fr["f"])
                if ch.get("gesture") in KEY_GESTURES and ch.get("hands"):
                    hb = min(ch["hands"], key=lambda b: b[1])          # the raised hand
                    if _outside(hb, sb):
                        counts.setdefault((sh["id"], ch["id"], f"{ch['gesture']} hand outside the safe box"),
                                          []).append(fr["f"])
    bad = {k: v for k, v in counts.items() if len(v) > int(ds["safe_zone_frames"])}
    items = [{"shot": s_, "who": w, "what": what, "frames": len(v), "first": v[0]}
             for (s_, w, what), v in sorted(bad.items())]
    if not n:
        return _item("arms_in_frame", title, "info", 0, "no detail-tier focus figures in full / medium shots")
    return _item("arms_in_frame", title, "pass" if not bad else "fail", {"runs": len(bad)},
                 f"{len(bad)} arm run(s) cut by the frame edge or a raised hand outside the safe box", items)


def check_prop_continuity(tel, ds):
    """G15: a prop keeps its state across a cut: a character's open scroll in the last frame of a shot is still
    open in the first frame of the next shot (no closed-half-open-open pop on the cut)."""
    title = "Props keep their state across cuts (an open scroll stays open)"
    bad, n = [], 0
    shots = tel["shots"]
    for a, b in zip(shots, shots[1:]):
        fa, fb = _shot_frames(tel, a), _shot_frames(tel, b)
        if not fa or not fb:
            continue
        last = {ch["id"]: ((ch.get("rig") or {}).get("scroll") or {}).get("u") for ch in fa[-1].get("chars", [])}
        for ch in fb[0].get("chars", []):
            u1 = ((ch.get("rig") or {}).get("scroll") or {}).get("u")
            u0 = last.get(ch["id"])
            if u0 is None or u1 is None:
                continue
            n += 1
            if abs(float(u1) - float(u0)) > .25:
                bad.append({"cut": f"{a['id']} -> {b['id']}", "who": ch["id"], "scroll_u": [u0, u1]})
    if not n:
        return _item("prop_continuity", title, "info", 0, "no prop carried across a cut")
    return _item("prop_continuity", title, "pass" if not bad else "fail", {"jumps": len(bad)},
                 f"{n} prop state(s) across cuts, {len(bad)} jump(s)", bad)


def checklist(checks):
    """Group the checks into the skill's §17 questions (CHECKLIST) -> [{id, label, title, status, checks}]."""
    by = {c["id"]: c for c in checks}
    out = []
    for cid, label, q, ids in CHECKLIST:
        sts = [by[i]["status"] for i in ids if i in by]
        if not sts:
            st = "not-checked"
        elif "manual" in sts:
            st = "manual"
        elif "fail" in sts:
            st = "fail"
        elif "warn" in sts:
            st = "warn"
        elif "not-checked" in sts:
            st = "not-checked"      # say what could not be checked (skill §17, last line)
        elif "pass" in sts:
            st = "pass"
        elif "info" in sts:
            st = "info"
        else:
            st = "not-checked"
        out.append({"id": cid, "label": label, "title": q, "status": st,
                    "checks": [{"id": i, "status": by[i]["status"]} for i in ids if i in by]})
    return out


def check(episode, video=None, telemetry=None, root=ROOT, audio_dir=None):
    """-> report dict. episode: path or dict; video: MP4 path; telemetry: sidecar path, dict, or None (sidecar of
    the video if present, else a dry run)."""
    from . import schema, presets as presets_mod, render
    ep = schema.load_episode(episode, root) if isinstance(episode, (str, Path)) else \
        schema.normalize_episode(episode, root)
    try:
        preset = presets_mod.load_preset(ep["genre"], root)
    except Exception:
        preset = {}
    ds = direction_settings(preset)
    source = "given"
    if telemetry is None and video and tel_mod.sidecar_path(video).exists():
        telemetry = tel_mod.sidecar_path(video)
        source = "sidecar"
    if isinstance(telemetry, (str, Path)):
        tel = tel_mod.load(telemetry)
    elif isinstance(telemetry, dict):
        tel = telemetry
    else:
        durs = None
        if audio_dir:
            import tempfile
            R = render.prepare(episode, root)
            with tempfile.TemporaryDirectory() as tmp:
                durs = render.build_audio(R, Path(audio_dir), False, tmp)["durs"]
        tel = dry_telemetry(episode, root, durs)
        source = "dry-run"
    from . import cutplan, hook as hook_mod
    hook_mod.reorder(ep)                # B2 (craft_version 2): a cold open plays its shot first, as rendered
    hooked = hook_mod.on(ep)
    cut_tel = tel
    tel = cutplan.collapse_tel(tel)     # B1: the episode's own shots (a cut shot's pieces merged) ...
    checks = [
        check_output_format(video, ep),
        check_safe_zone_skill(cut_tel, ds),
        check_safe_zone_platform(cut_tel, ds),
        check_feet_on_floor(cut_tel, ds),
        check_feet_on_ground(cut_tel, ds),
        check_foot_slide(cut_tel, ds),
        check_walk(cut_tel, ds),
        check_head_turn(cut_tel, ds),
        check_eyelines(cut_tel, ds),
        check_contact(cut_tel, ds),
        check_acting(cut_tel, ds),
        check_emotion(cut_tel, ds),
        check_lipsync(tel, ds),
        check_set_clear(cut_tel, ds),
        check_set_lines(cut_tel, ds),
        check_layers(cut_tel, ds),
        check_track(cut_tel, ds),
        check_limbs_attached(cut_tel, ds),
        check_limb_pops(cut_tel, ds),
        check_height_ratio(cut_tel, ds),
        check_shot_sizes(cut_tel, ds),
        check_cast_visibility(cut_tel, ep),
        check_angles(cut_tel, ds),
        check_neighbour_shots(cut_tel, ds, video),
        check_zoom_punch(cut_tel, ds),
        check_camera_moves(cut_tel, ds),
        check_transitions(cut_tel, ds, video),
        check_captions(tel, ep),
        # B2: a craft episode's hook check replaces the frame-1 pixel-difference test
        check_hook(tel, cut_tel, ep, ds, preset, video, root) if hooked else check_frame1_motion(video, ds),
        check_frame1_subject(cut_tel, ds),
        check_still_windows(video, cut_tel["fps"], ds),
        check_punchline(tel, ep, ds, video),
        check_ending(tel, ep, ds, video, preset),
        check_rhythm(tel, ep, ds, preset, video, episode, root, cut_tel),
        check_key_action_safe(cut_tel, ds),
        check_insert_faces(cut_tel, ds),
        check_arms_in_frame(cut_tel, ds),
        check_prop_continuity(cut_tel, ds),
        check_text_safe_box(cut_tel, ds),
        check_text_size(cut_tel, ds),
        check_loudness(video, ds),
        *sound_checks(video),
    ]
    for cid, q, stage in PENDING:
        checks.append(_item(cid, q, "not-checked", detail=f"automated in stage {stage}"))
    for cid, q in MANUAL:
        checks.append(_item(cid, q, "manual"))
    summary = {}
    for c in checks:
        summary[c["status"]] = summary.get(c["status"], 0) + 1
    return {"episode": ep["id"], "format": tel.get("format"), "video": str(video) if video else None,
            "telemetry": source, "width": tel["width"], "height": tel["height"], "fps": tel["fps"],
            "frames": len(tel["frames"]), "direction": ds, "checks": checks, "summary": summary,
            "checklist": checklist(checks)}


def format_report(rep):
    lines = [f"Direction check: {rep['episode']} (format {rep['format']}, {rep['width']}x{rep['height']}@{rep['fps']}, "
             f"{rep['frames']} frames, telemetry: {rep['telemetry']})"]
    for c in rep["checks"]:
        lines.append(f"  [{c['status']:>11}] {c['id']:<20} {c['detail'] or c['title']}")
        for it in c["items"][:12]:
            lines.append(f"                {it}")
    lines.append("  summary: " + ", ".join(f"{k} {v}" for k, v in sorted(rep["summary"].items())))
    if rep.get("checklist"):
        lines.append("  checklist: " + "  ".join(f"{c['label']}={c['status']}" for c in rep["checklist"]))
    return "\n".join(lines)
