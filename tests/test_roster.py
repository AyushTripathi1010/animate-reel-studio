"""Stage 0c: the roster check (every item, clip, face mark and the back view on every body type), the face-mark
switch, the back view on any shot, the catalog export and the pack importer for the new names."""
import copy
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import clips, items, marks, rig, roster_gate as rg, schema  # noqa: E402
from pack_fixtures import real_root  # noqa: E402,F401

# the riskiest bodies for clips in the suite (the full matrix: tools/roster_check.py)
CLIP_BODIES = {k: rg.BODIES[k] for k in ("saree", "kid", "detail")}


# ------------------------------------------------------------------ face marks: names, times, the switch
def test_mark_names_aliases_and_nearest():
    assert marks.resolve("tears") == ("tears", "exact")
    assert marks.resolve("aansu")[0] == "tears"
    assert marks.resolve("dizzy")[0] == "stars"
    assert marks.resolve("neend")[0] == "zzz"
    assert marks.resolve("gussa")[0] == "vein"
    assert marks.resolve("teers") == ("tears", "nearest")
    assert marks.resolve("spacesuit") == (None, None)
    assert set(clips.MARKS) == set(marks.MARKS)          # a clip's face track may use every mark


def test_mark_times_and_switch():
    spec = ["sweat", {"mark": "stars", "start": "1s", "end": "2s"}, "-vein"]
    assert marks.at(spec, .5, 4.0) == ("sweat", "-vein")
    assert marks.at(spec, 1.5, 4.0) == ("sweat", "stars", "-vein")
    assert marks.at("none", .1, 4.0) == ("none",)
    assert marks.apply(("vein",), ("sweat", "-vein")) == (("sweat",), ("sweat",))
    assert marks.apply(("blush", "sweat"), ("none", "zzz")) == (("zzz",), ("zzz",))


def test_marks_on_any_mood_in_the_pose():
    C = rig.build(__import__("engine.characters", fromlist=["x"]).load_character("pappu", ROOT))
    p0 = rig.make_pose(C, mood="angry")
    assert p0["expr"]["marks"] == ("vein",) and "cast_marks" not in p0      # unchanged without the switch
    p1 = rig.make_pose(C, mood="angry", marks=("tears", "stars"))
    assert set(p1["expr"]["marks"]) == {"vein", "tears", "stars"} and p1["cast_marks"] == ("stars", "tears")
    p2 = rig.make_pose(C, mood="angry", marks=("none",))
    assert p2["expr"]["marks"] == ()


def test_schema_marks_and_back(real_root):
    ep = rg._ep([{"who": "pappu", "mood": "angry", "marks": ["tears", {"mark": "dizzy", "start": "1s"}]},
                 {"who": "riya", "back": True}])
    errs, warns = schema.check_episode(ep, real_root)
    assert not errs, errs
    assert not [w for w in warns if "unknown key" in w], warns
    bad = copy.deepcopy(ep)
    bad["shots"][0]["cast"][0]["marks"] = ["spacesuit", {"mark": "teers", "start": "soon"}]
    bad["shots"][0]["cast"][1]["back"] = "yes"
    errs, warns = schema.check_episode(bad, real_root)
    assert any("unknown mark 'spacesuit'" in e for e in errs), errs
    assert any("bad time for 'start'" in e for e in errs), errs
    assert any("'back' must be true or false" in e for e in errs), errs
    assert any("'teers' read as 'tears'" in w for w in warns), warns


# ------------------------------------------------------------------ the roster: data-driven cases
@pytest.mark.parametrize("iid", items.ids())
def test_roster_item_on_every_body(iid):
    """Every registry item in each hand (both for a two-hand item), worn or placed, on every body type: drawn, the
    grip on it, off the face, on the body, inside the frame. A new item file adds its case here."""
    res = rg.run_item(iid, rg.BODIES)
    bad = [(r["body"], r["case"], r["fail"]) for r in res if not r["ok"]]
    assert not bad, bad


@pytest.mark.parametrize("cid", clips.ids())
def test_roster_clip(cid):
    """Every registry clip, every frame, on the saree, kid and detail-tier bodies: no limb jumps or stretched
    bones, face and hands inside the frame, held items on the hand, two faces never covering each other."""
    res = rg.run_clip(cid, CLIP_BODIES, cols=2)
    bad = [(r["body"], r["fail"]) for r in res if not r["ok"]]
    assert not bad, bad


def test_roster_marks_and_back_view():
    res = rg.run_marks(rg.BODIES) + rg.run_back(rg.BODIES)
    bad = [(r["kind"], r["id"], r["body"], r["fail"]) for r in res if not r["ok"]]
    assert not bad, bad
    kinds = {(r["kind"], r["id"]) for r in res}
    assert {("mark", m) for m in marks.MARKS} <= kinds and ("mark", "none") in kinds
    assert {("back", s) for s in rg.SIZES_BACK} <= kinds
    # every body type, the ghost and the dog get the marks they can show
    assert {r["who"] for r in res if r["kind"] == "mark"} == set(rg.BODIES.values()) | set(rg.MARK_EXTRA)


def test_roster_sheets_and_report(tmp_path):
    rep = rg.run(("items", "clips", "marks", "back"), {"kid": "chintu"}, {"cup", "wave"}, tmp_path)
    js = rg.report(rep)
    assert js["failed"] == 0, js["failures"]
    names = {Path(p).name for p in rep["sheets"]}
    assert {"cup.png", "wave.png", "back.png", "items_overview.png"} <= names
    for p in rep["sheets"]:
        assert Path(p).stat().st_size > 5000
    rg.write_json(rep, tmp_path / "r.json")
    assert (tmp_path / "r.json").read_text().startswith("{")


# ------------------------------------------------------------------ the checks catch failures
def test_item_check_flags_off_hand_face_and_edge():
    rec = {"chars": [{"id": "x", "face": [80, 40, 160, 120], "body": [70, 40, 170, 400],
                      "hands": [[60, 200, 80, 220], [160, 200, 180, 220]],
                      "rig": {"j": {"hand": [[70, 210], [170, 210]]}}}]}
    m = np.zeros((rg.TH, rg.TW), bool)
    m[300:330, 100:120] = True                       # far below the right hand
    assert any("off the right hand" in f for f in rg.check_item_tile("bottle", "right", rec, m, "x"))
    m = np.zeros((rg.TH, rg.TW), bool)
    m[195:225, 65:75] = True
    m[40:120, 80:160] = True                         # ... and over the whole face
    assert any("covers the face" in f for f in rg.check_item_tile("bottle", "right", rec, m, "x"))
    m = np.zeros((rg.TH, rg.TW), bool)
    m[200:215, 0:75] = True                          # runs off the left edge
    assert any("frame edge" in f for f in rg.check_item_tile("bottle", "right", rec, m, "x"))
    m = np.zeros((rg.TH, rg.TW), bool)
    m[5:20, 200:230] = True                          # a cap far from the head
    assert any("off the body" in f for f in rg.check_item_tile("cap", "worn", rec, m, "x"))
    assert rg.check_item_tile("cap", "worn", rec, np.zeros((rg.TH, rg.TW), bool), "x")[0].startswith("not drawn")


def _fr(f, elbow, hand=(70, 210), face=(80, 40, 160, 120), objs=()):
    j = {"shoulder": [[90, 150], [150, 150]], "elbow": [list(elbow), [160, 180]], "hand": [list(hand), [170, 210]],
         "hip": [[100, 250], [140, 250]], "knee": [[100, 320], [140, 320]], "ankle": [[100, 390], [140, 390]]}
    return {"f": f, "s": 0, "objs": list(objs),
            "chars": [{"id": "x", "face": list(face), "hands": [[hand[0] - 8, hand[1] - 8, hand[0] + 8, hand[1] + 8],
                                                                [162, 202, 178, 218]],
                       "rig": {"j": j, "bones": {"upper": 1, "fore": 1, "thigh": 1, "shin": 1}}}]}


def test_clip_check_flags_jumps_frame_and_item():
    from engine import rig_gate
    ok = [_fr(0, (70, 180)), _fr(1, (70, 181))]
    stretched = [f for f in rg.check_clip(ok, "x", None) if "stretched" in f]
    assert stretched                                 # the toy bones (1 px) are "stretched": the check runs
    pop = [_fr(0, (60, 180)), _fr(1, (120, 175))]   # the elbow flips across the shoulder-hand line in one frame
    assert rig_gate.limb_pops({"width": rg.TW, "height": rg.TH, "frames": pop}, pop_px=rg.POP_PX)[1]
    assert any("limb jump" in f for f in rg.check_clip(pop, "x", None))
    out = [_fr(0, (70, 180), hand=(-30, 210))]
    assert any("right hand out of frame" in f for f in rg.check_clip(out, "x", None))
    far = [_fr(0, (70, 180), objs=[{"id": "cup", "kind": "held", "holder": "x", "box": [200, 380, 230, 420]}])]
    assert any("cup off x's hand" in f for f in rg.check_clip(far, "x", None))


# ------------------------------------------------------------------ the back view in a scene
def test_back_view_stands_in_the_scene():
    R = rg.prepare(rg._ep([{"who": "riya", "back": True}, {"who": "pappu", "marks": "sweat"}], size="two-shot"))
    _s, rec = rg.frame(R, 1.0)
    riya, pappu = rg._char(rec, "riya"), rg._char(rec, "pappu")
    assert riya["back"] and not riya.get("fg") and riya["floor"] is not None
    assert not pappu.get("back")


def test_detail_tier_back_view_is_its_own():
    from engine import hd
    R = rg.prepare(rg._ep([{"who": "chanakya", "back": True}]))
    called = []
    orig = hd.draw_back
    try:
        hd.draw_back = lambda *a, **k: called.append(1) or orig(*a, **k)
        rg.frame(R, 1.0, tel=False)
    finally:
        hd.draw_back = orig
    assert called


# ------------------------------------------------------------------ catalog and docs
def test_catalog_lists_every_new_name():
    import json
    cat = json.loads((ROOT / "pack_kit" / "catalog.json").read_text(encoding="utf-8"))
    eng = cat["engine"]
    assert eng["marks"]["ids"] == list(marks.MARKS)
    assert set(eng["marks"]["summary"]) == set(marks.MARKS)
    assert {"held", "wear", "place", "do", "verb", "screen", "marks", "back"} <= set(eng["examples"])
    assert set(items.ids()) == set(eng["items"]["summary"])
    assert {r["id"] for r in eng["clips"]["rows"]} == set(clips.ids())
    assert "marks" in eng["keys"]["cast"] and "back" in eng["keys"]["cast"]
    short = (ROOT / "pack_kit" / "PASTE_SHORT.md").read_text(encoding="utf-8")
    assert "face marks (marks:" in short and "held items (" in short
    full = (ROOT / "pack_kit" / "PASTE_INTO_AI.md").read_text(encoding="utf-8")
    assert "face marks on any mood" in full and "examples (one line each)" in full


def test_catalog_examples_are_valid_episode_yaml(real_root):
    import yaml
    from tools import export_catalog as ec
    cast = [yaml.safe_load(ec.EXAMPLES[k])[0] for k in ("held", "held_state", "wear", "do")]
    shot = {"id": "01", "location": "home", "size": "full", "cast": cast}
    shot.update(yaml.safe_load(ec.EXAMPLES["place"]))
    ep = {"format": 2, "id": "ex", "title": "ex", "genre": "comedy", "language": "hinglish",
          "characters": ["pappu", "riya", "bunty", "chintu", "mummy"],
          "shots": [shot, {"id": "02", "location": "home", "size": "two-shot",
                           "cast": [{"who": "mummy"}, {"who": "pappu"}], **yaml.safe_load(ec.EXAMPLES["verb"])},
                    {"id": "03", "location": "home", "size": "medium",
                     "cast": [yaml.safe_load(ec.EXAMPLES["marks"])[0], dict(yaml.safe_load(ec.EXAMPLES["back"])[0])]}]}
    errs, _w = schema.check_episode(ep, real_root)
    assert not errs, errs


def test_props_doc_is_current():
    from tools import gen_props_doc
    assert gen_props_doc.main(["--check"]) == 0
    text = (ROOT / "docs" / "PROPS_AND_ACTIONS.md").read_text(encoding="utf-8")
    for name in items.ids() + clips.ids() + list(marks.MARKS):
        if name != "debris":
            assert f"`{name}`" in text, name


# ------------------------------------------------------------------ pack import
def test_pack_import_marks_and_back(real_root):
    from test_pack_v3 import codes, episodes, mini
    from app.api import pack_v3
    reel = ("locations: [chai_tapri]\nlines:\n"
            "  - {speaker: pappu, text: \"Bhai yeh kya ho gaya mere saath.\", emotion: angry, with: [bunty],"
            " marks: [aansu, {mark: dizy, start: \"1s\"}, -vein]}\n"
            "  - {speaker: bunty, text: \"Main toh ja raha hoon yaar.\", emotion: sad, back: yes,"
            " marks: [spacesuit]}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok", rep["items"]
    ep = episodes(rep)["hinglish"]
    cast = [c for s in ep["shots"] for c in s.get("cast") or []]
    pap = next(c for c in cast if c["who"] == "pappu" and c.get("marks"))
    assert pap["marks"] == ["tears", {"mark": "stars", "start": "1s"}, "-vein"]
    bun = next(c for c in cast if c["who"] == "bunty" and c.get("back"))
    assert bun["back"] is True and "marks" not in bun
    assert "R03" in codes(rep, "W")                    # spacesuit dropped
    assert "S04" in codes(rep, "F")                    # aansu / dizy read by nearest match
    e, _w = schema.check_episode(ep, real_root)
    assert not e, e


def test_pack_import_mark_typos_read_as_the_engine_reads_them(real_root):
    """The importer reads a mark name the way the renderer does (engine/marks.resolve): one-letter typos keep their
    mark instead of being dropped."""
    from test_pack_v3 import codes, episodes, mini
    from app.api import pack_v3
    for typo, want in (("sweet", "sweat"), ("teers", "tears"), ("vien", "vein"), ("tars", "tears"),
                       ("swet", "sweat"), ("blsh", "blush"), ("strs", "stars"), ("tearz", "tears")):
        assert marks.resolve(typo)[0] == want
        reel = ("locations: [home]\nlines:\n"
                f"  - {{speaker: pappu, text: \"Yeh kya ho gaya yaar.\", emotion: sad, marks: [{typo}, -{typo}]}}\n")
        rep = pack_v3.submit_text(mini(reel))
        assert rep["status"] == "ok" and "R03" not in codes(rep, "W"), (typo, rep["items"])
        cast = [c for s in episodes(rep)["hinglish"]["shots"] for c in s.get("cast") or [] if c.get("marks")]
        assert cast and cast[0]["marks"] == [want, "-" + want], (typo, cast)


@pytest.mark.parametrize("punch", [False, True])
def test_pack_import_angry_slap_line_frames_both(real_root, punch):
    """A lines-mode pack written from PASTE_INTO_AI.md alone: an angry (close-up) line with a two-person clip verb
    `action: {clip: slap, who: [mummy, pappu]}` frames both people (A4 partners), with no `size:` needed."""
    from test_pack_v3 import codes, episodes, mini
    from app.api import pack_v3
    reel = ("locations: [home]\nlines:\n"
            "  - {speaker: pappu, text: \"Bas ek game aur mummy.\", emotion: smug, with: [mummy], held: phone}\n"
            "  - {speaker: mummy, text: \"Ruk tu abhi batati hoon!\", emotion: angry, with: [pappu],"
            + (" punch: true," if punch else "") +
            " marks: [sweet], action: {clip: slap, who: [mummy, pappu], at: \"0.4s\"}}\n"
            "  - {speaker: pappu, text: \"Sorry mummy, galti ho gayi.\", emotion: sad, marks: [stars, slap-mark],"
            " do: [hold-ears]}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok" and rep["counts"]["E"] == 0, rep["items"]
    assert "R03" not in codes(rep, "W"), rep["items"]
    ep = episodes(rep)["hinglish"]
    sl = next(s for s in ep["shots"] if any(a.get("clip") == "slap" for a in s.get("action") or []))
    assert {c["who"] for c in sl["cast"]} >= {"mummy", "pappu"}
    assert sl["size"] == "two-shot"                   # the contact on the partner's face is seen
    mum = next(c for c in sl["cast"] if c["who"] == "mummy")
    assert mum["marks"] == ["sweat"]
    e, _w = schema.check_episode(ep, real_root)
    assert not e, e


def test_pack_import_walk_in_shows_the_people_already_there(real_root):
    """A newcomer walking in to someone already in the scene is a wide (the engine's `full` frames one figure):
    both are drawn through the walk; a walker alone keeps `full`."""
    from test_pack_v3 import episodes, mini
    from app.api import pack_v3
    reel = ("locations: [home]\nlines:\n"
            "  - {speaker: pappu, text: \"Aaj toh chhutti hai, mast.\", emotion: happy}\n"
            "  - {speaker: mummy, text: \"Pappu! Phone kyun nahi utha raha?\", emotion: angry, to: pappu,"
            " with: [pappu], held: belan}\n")
    ep = episodes(pack_v3.submit_text(mini(reel)))["hinglish"]
    si, sh = next((i, s) for i, s in enumerate(ep["shots"]) if any(c.get("walk") for c in s.get("cast") or []))
    assert sh["size"] == "wide" and {c["who"] for c in sh["cast"]} == {"pappu", "mummy"}
    from engine import render
    R = render.prepare(copy.deepcopy(ep), real_root)
    d = render.preview_lengths(R)[si]
    for t in (0.2, d / 2, d - .1):
        s = __import__("cairo").ImageSurface(__import__("cairo").FORMAT_RGB24, 180, 320)
        rec = {}
        render.draw_full_frame(s, R, si, t, d, 0.0, int(t * 30), rec)
        drawn = {c["id"] for c in rec.get("chars", []) if not c.get("offscreen")}
        assert "pappu" in drawn, (t, drawn)


# ------------------------------------------------------------------ Roster gate fixes: two-person clips anywhere
def test_two_person_clips_are_checked_mirrored_in_four_sets():
    """Every two-person clip is played with the doer on the left and on the right in home, office, street and gym
    (the gate's push / ruler bug only showed with the doer on the right outside home)."""
    for cid in clips.ids():
        cases = rg.clip_cases(cid)
        if clips.get(cid)["kind"] == "verb":
            assert {loc for loc, _, _ in cases} >= {"home", "office", "street", "gym"}, cid
            assert {s for _, s, _ in cases} == {"left", "right"}, cid
            # ... as a two-shot and at the pack importer's default size, each location both sides
            assert {sz for _, _, sz in cases} >= {"two-shot", "medium"}, cid
            assert len(cases) == len(set(cases)) == 4 * 2 * len(rg.VERB_SIZES), cid
        else:
            assert cases == [("home", None, "full")], cid


def test_the_roster_check_fails_a_collapsed_camera(monkeypatch):
    """With the old solver (a set no wider than the frame pulled a two-shot back without limit) the roster check
    flags the collapse by itself; with the fix the same case passes."""
    from engine import framing
    ok = rg.run_clip("push", {"normal": "bunty"}, cols=2, cases=[("gym", "right")])
    assert ok[0]["ok"], ok[0]["fail"]
    monkeypatch.setattr(framing, "SET_PULL", 0.0)
    bad = rg.run_clip("push", {"normal": "bunty"}, cols=2, cases=[("gym", "right")])
    assert any("camera collapsed" in f for f in bad[0]["fail"]), bad[0]["fail"]
    assert any("drawn small" in f for f in bad[0]["fail"]), bad[0]["fail"]


@pytest.mark.parametrize("loc", ["office", "street", "gym", "chai_tapri"])
@pytest.mark.parametrize("cid", ["push", "ruler-hit"])
def test_a_reach_clip_two_shot_keeps_its_framing_with_the_doer_on_the_right(cid, loc):
    """The gate pack: a reach clip in a two-shot with the doer on the RIGHT kept a zoom of 0.2 (two tiny figures on
    an empty floor). Any set, either side: the camera stays near the shot without the clip and both are big."""
    for side in ("left", "right"):
        ep, *_ = rg.clip_episode(cid, "riya", loc, side, partner="bunty")
        R = rg.prepare(ep)
        _, rec = rg.frame(R, .9)
        R0 = rg.prepare(dict(ep, shots=[{k: v for k, v in ep["shots"][0].items() if k != "action"}]))
        _, rec0 = rg.frame(R0, .9)
        z, z0 = rec["cam"]["zoom"], rec0["cam"]["zoom"]
        assert z >= rg.ZOOM_MIN and z >= .7 * z0, (side, z, z0)
        for c in rec["chars"]:
            assert c["body"][3] - c["body"][1] > .3 * rg.TH, (side, c["id"], c["body"])


@pytest.mark.parametrize("a,b", [("chanakya", "chintu"), ("sir", "chintu"), ("dadi", "mummy"), ("chintu", "principal")])
def test_ruler_tip_crosses_the_palm_whatever_the_heights(a, b):
    """Clips gate nit: with a tall teacher and a short student the ruler ran past the palm across the student's belly
    (the hand offset was in the student's units, the ruler in the teacher's). With `strike` the ruler's point lands
    on the palm and the tip stops a little past it; the star is on the palm."""
    for side in ("left", "right"):
        ep, at, dur, p = rg.clip_episode("ruler-hit", a, "home", side, partner=b)
        R = rg.prepare(ep)
        fps = R["out"].fps
        inst = clips.instances(R["shots"][0], R["_d"], fps)[0]
        fh = int(round((inst["at"] + inst["dur"] * inst["e"]["hit"]) * fps))
        _, rec = rg.frame(R, fh / fps)
        bad = rg.check_hit(R, rec, a, b, "ruler-hit", fh)
        assert not bad, (side, bad)


@pytest.mark.parametrize("a,b", [("bunty", "pappu"), ("chanakya", "pappu"), ("bunty", "chanakya"),
                                 ("chintu", "principal"), ("chintu", "mummy")])
def test_slap_lands_on_the_cheek_with_the_star_on_the_contact(a, b):
    """Clips gate nit: the hand landed at the jaw (87 % of the face box) with the star 70-100 px higher at the
    eyes. Now the palm is on the cheek and the star (fx part `cheek`) on that same point, both sides."""
    for side in ("left", "right"):
        ep, at, dur, p = rg.clip_episode("slap", a, "home", side, partner=b)
        R = rg.prepare(ep)
        fps = R["out"].fps
        inst = clips.instances(R["shots"][0], R["_d"], fps)[0]
        fh = int(round((inst["at"] + inst["dur"] * inst["e"]["hit"]) * fps))
        _, rec = rg.frame(R, fh / fps)
        assert not rg.check_hit(R, rec, a, b, "slap", fh), side
        star = next(x for x in rec["extras"]["fx"] if x["id"] == "impact-star")
        k = rec["_scale"]
        hand = min((rg._hand(rg._char(rec, a), i)[0] for i in (0, 1)),
                   key=lambda q: abs(q[0] - star["anchor"][0] * k))
        assert abs(hand[0] - star["anchor"][0] * k) < 4 and abs(hand[1] - star["anchor"][1] * k) < 4, (side, hand)


def test_strike_key_needs_a_partner_anchor_and_rot():
    warns = []
    keys = clips._arm_keys([{"u": .5, "to": "shoulder", "strike": .7, "rot": 1.0},
                            {"u": .6, "to": "partner:palm", "strike": .7, "rot": -4.9}], "t", warns)
    assert "strike" not in keys[0] and keys[1]["strike"] == pytest.approx(.7)
    assert any("strike" in w for w in warns)


@pytest.mark.parametrize("cid", ["push", "ruler-hit"])
def test_a_reach_clip_two_shot_in_a_data_root_without_the_location(real_root, cid):
    """The gate's fresh pack root draws office / street from the fallback set, which is no wider than the frame: the
    two-shot with the doer on the right pulled back to zoom 0.2. It now keeps 90 % of its framing at least."""
    from engine import render
    import cairo
    for loc in ("office", "street", "gym"):
        ep, *_ = rg.clip_episode(cid, "riya", loc, "right", partner="bunty")
        R = render.prepare(copy.deepcopy(ep), real_root)
        d = render.preview_lengths(R)[0]
        s = cairo.ImageSurface(cairo.FORMAT_RGB24, 180, 320)
        rec = {}
        render.draw_full_frame(s, R, 0, d / 2, d, 0.0, int(d * 15), rec)
        assert rec["cam"]["zoom"] > .75, (loc, rec["cam"]["zoom"])
        for c in rec["chars"]:
            assert c["body"][3] - c["body"][1] > .3 * 320, (loc, c["id"], c["body"])


# ------------------------------------------------------------------ Roster gate 6: a two-person clip in a medium
def _drawn(R, si, t, d):
    import cairo
    from engine import render
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, 180, 320)
    rec = {}
    render.draw_full_frame(s, R, si, t, d, 0.0, int(t * 30), rec)
    return {c["id"] for c in rec.get("chars", []) if not c.get("offscreen")}, rec


@pytest.mark.parametrize("cid", ["push", "slap", "ruler-hit", "handshake", "hug"])
def test_a_two_person_clip_in_a_medium_keeps_the_partner(cid):
    """Gate: a medium frames one figure, so a push / slap / ruler written at `size: medium` hit empty air (the
    partner off screen). A two-person clip on the framed character makes the medium the pair's two-shot."""
    from engine import framing
    for side in ("left", "right"):
        for loc in ("office", "street"):
            ep, at, dur, p = rg.clip_episode(cid, "riya", loc, side, partner="bunty", size="medium")
            assert framing.spec(ep["shots"][0])["size"] == "two-shot"
            R = rg.prepare(ep)
            for t in (at + .05, at + dur * .5):
                _, rec = rg.frame(R, t)
                drawn = {c["id"] for c in rec["chars"] if not c.get("offscreen")}
                assert drawn == {"riya", "bunty"}, (cid, side, loc, drawn)
                for c in rec["chars"]:
                    assert c["body"][3] - c["body"][1] > rg.FIG_MIN * rg.TH, (cid, side, loc, c["id"])


def test_a_medium_without_a_clip_or_with_the_older_contact_syntax_is_unchanged():
    from engine import framing
    sh = {"size": "medium", "speaker": "riya", "cast": [{"who": "riya"}, {"who": "bunty"}]}
    assert framing.spec(sh)["size"] == "medium"
    assert framing.spec(dict(sh, action=[{"hug": ["riya", "bunty"]}]))["size"] == "medium"
    # a clip between two other people does not move a medium on riya
    sh3 = dict(sh, cast=sh["cast"] + [{"who": "pappu"}], action=[{"clip": "push", "who": ["pappu", "bunty"]}])
    assert framing.spec(sh3)["size"] == "medium"
    assert framing.spec(dict(sh3, action=[{"clip": "push", "who": ["bunty", "riya"]}]))["size"] == "two-shot"


def test_the_roster_check_fails_a_medium_that_loses_the_partner(monkeypatch):
    """The roster plays every two-person clip at the importer's default `medium` too: with the old framing (a
    medium on the doer alone) the partner is not drawn and the case fails by itself."""
    from engine import framing
    ok = rg.run_clip("push", {"normal": "riya"}, cols=2, every=3, cases=[("office", "right", "medium")])
    assert ok[0]["ok"], ok[0]["fail"]
    monkeypatch.setattr(framing, "clip_partner", lambda shot, who=None: None)
    bad = rg.run_clip("push", {"normal": "riya"}, cols=2, every=3, cases=[("office", "right", "medium")])
    assert any("not drawn" in f for f in bad[0]["fail"]), bad[0]["fail"]


@pytest.mark.parametrize("emotion,size", [("happy", None), ("smug", None), ("stern", "medium"), ("calm", None)])
@pytest.mark.parametrize("cid,alias", [("push", "dhakka"), ("slap", "thappad"), ("ruler-hit", "ruler-maar")])
def test_pack_import_clip_line_of_any_mood_shows_both(real_root, cid, alias, emotion, size):
    """Gate: a non-angry line with the speaker's own two-person clip stayed `medium` (only the doer drawn). Any mood
    with no size gives a two-shot; a written `medium` keeps the partner drawn (engine)."""
    from test_pack_v3 import episodes, mini
    from app.api import pack_v3
    from engine import render
    reel = ("locations: [office]\nlines:\n"
            "  - {speaker: bunty, text: \"Aaj toh kaam nahi hoga yaar.\", emotion: idle, with: [riya]}\n"
            "  - {speaker: riya, text: \"Chalo, kaam karo abhi!\", emotion: " + emotion + ", to: bunty,"
            + (f" size: {size}," if size else "") +
            " action: {clip: " + alias + ", who: [riya, bunty], at: \"0.3s\"}}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok" and rep["counts"]["E"] == 0, rep["items"]
    ep = episodes(rep)["hinglish"]
    si, sh = next((i, s) for i, s in enumerate(ep["shots"]) if any(a.get("clip") == cid for a in s.get("action") or []))
    assert {c["who"] for c in sh["cast"]} == {"riya", "bunty"}
    assert sh["size"] == (size or "two-shot")
    R = render.prepare(copy.deepcopy(ep), real_root)
    d = render.preview_lengths(R)[si]
    for t in (.35, d / 2):
        drawn, _ = _drawn(R, si, t, d)
        assert drawn == {"riya", "bunty"}, (t, drawn)
