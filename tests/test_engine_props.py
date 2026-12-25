"""Stage Props: the ~30 owner props as data (engine/library/items), item states, the holder-aware hand frame
(hu / hx / hb / hf), side carry, and the episode / pack syntax for a state."""
from __future__ import annotations

import math
import os
import re
import sys

import cairo
import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(__file__))
from pack_fixtures import real_root  # noqa: E402,F401

from engine import ROOT, characters, flat, items, library, physics, rig, schema  # noqa: E402

NEW = ["ruler", "belan", "tv-remote", "steel-bottle", "glass", "newspaper", "notebook", "pen", "laptop", "tray",
       "kettle", "lathi", "police-cap", "nurse-cap", "earphones", "dumbbell", "barbell", "umbrella", "bouquet",
       "ring-box", "baby-bottle", "frying-pan", "spatula", "suitcase", "reception-bell", "mic-stand"]
UPGRADED = ["slipper", "book", "tiffin"]          # now holdable / with states
OWNER = NEW + UPGRADED + ["phone", "mic", "headphones", "cup", "plate", "backpack", "whistle", "stethoscope",
                          "glasses", "sunglasses", "cricket-bat", "broom", "bottle"]
BODIES = ["pappu", "mummy", "chintu", "dadi", "principal", "chanakya"]   # normal, saree, kid, old saree, heavy, hd
BRANDS = re.compile(r"\b(apple|macbook|iphone|samsung|nike|adidas|puma|mrf|sony|bisleri|pepsi|coca|dell|hp|lenovo|"
                    r"tupperware|milton|prestige|amul|parle|vip|samsonite|boat|jbl)\b", re.I)


def _png(fn, w=240, h=240):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    fn(cairo.Context(s))
    s.flush()
    return np.ndarray((h, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :w].copy()


def _ink(fn):
    rs = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
    fn(cairo.Context(rs))
    return rs.ink_extents()


# ------------------------------------------------------------------ the registry
def test_owner_props_are_data_with_a_description():
    ent = items.load()
    assert library.warnings("items") == []
    for i in OWNER:
        e = ent[i]
        assert e["summary"] and len(e["summary"]) <= 160, i
        assert e["family"] in items.FAMILIES and (e["attach"] or e["family"] == "placed"), i
    for i in NEW:
        assert "shapes" in ent[i]["draw"] and "code" not in ent[i]["draw"], i     # no engine code per prop
        assert ent[i]["aliases"], i
        if ent[i]["holdable"]:
            assert ent[i]["box"] and ent[i]["grips2"], i                         # can be given (contact)
    assert {"newspaper", "laptop", "tray", "barbell"} <= set(items.two_hand_ids())
    assert {"earphones", "police-cap", "nurse-cap"} <= set(items.worn_ids())


def test_no_brand_words_or_readable_text_in_items():
    d = ROOT / "engine" / "library" / "items"
    for i in NEW + UPGRADED:
        raw = (d / f"{i}.yaml").read_text(encoding="utf-8")
        assert not BRANDS.search(raw), i
        assert "text:" not in raw.replace("text_slots:", ""), i                  # labels are blank shapes


def test_every_state_draws_its_own_look():
    for i in items.ids():
        e = items.get(i)
        if len(e["states"]) < 2:
            continue
        looks = []
        for st in e["states"]:
            looks.append(_png(lambda c, st=st: (c.translate(120, 120), rig.draw_item(c, i, 10.0, 1.0, {"state": st}))))
            assert looks[-1][..., 3].any(), (i, st)
        assert not np.array_equal(looks[0], looks[1]), i


def test_first_state_is_the_look_in_a_hand():
    for i in ("book", "umbrella", "notebook", "laptop", "slipper", "suitcase"):
        e = items.get(i)
        a = _png(lambda c: (c.translate(120, 120), rig.draw_item(c, i, 10.0, 1.0)))
        b = _png(lambda c: (c.translate(120, 120), rig.draw_item(c, i, 10.0, 1.0, {"state": e["states"][0]})))
        assert np.array_equal(a, b), i


def test_tiffin_is_data_and_closed_is_its_hand_look():
    """The closed tiffin is drawn from data (the legacy loop-over-a-block drawing read as a padlock at phone size):
    no item is drawn by code any more; in a hand the closed look is drawn, open differs."""
    assert items.code_of("tiffin") is None
    assert not [i for i in NEW + UPGRADED if items.code_of(i)], "every Props-stage item is data"

    def plain(c):
        c.translate(120, 120)
        rig.draw_item(c, "tiffin", 12.0, 1.0)

    def closed(c):
        c.translate(120, 120)
        rig.draw_item(c, "tiffin", 12.0, 1.0, {"state": "closed"})

    def opened(c):
        c.translate(120, 120)
        rig.draw_item(c, "tiffin", 12.0, 1.0, {"state": "open"})
    assert np.array_equal(_png(plain), _png(closed))
    assert not np.array_equal(_png(plain), _png(opened))


def test_thrown_items_keep_their_physics_look_and_tables():
    assert {"slipper", "book"} <= set(items.held_v2())
    assert "slipper" not in physics.RIG_ITEMS and "book" not in physics.RIG_ITEMS
    assert physics.SHAPES["slipper"] == ("box", 4.4, 1.5, .7, .3, .8, "soft")


def test_state_typos_read_as_the_nearest_state():
    assert items.fix_state("book", {"state": "opne"}) == {"state": "open"}
    assert items.fix_state("umbrella", {"state": "zzz", "color": "aa0000"}) == {"color": "aa0000"}
    assert "did you mean 'open'" in items.state_problem("ring-box", {"state": "opn"})
    assert items.state_problem("ring-box", {"state": "open"}) is None
    assert "has no states" in items.state_problem("pen", {"state": "open"})


# ------------------------------------------------------------------ never across the face
def test_one_hand_items_do_not_reach_the_face():
    """Held at the chest (the default `hold`), an item reaches at most ~4 hand radii above the grip (the bottle,
    the report card): long things (ruler, belan, lathi, pan, spatula, closed umbrella) hang below the hand."""
    for i in items.held_all():
        if items.is_two_hand(i) or i == "scroll":
            continue
        e = items.get(i)
        for st in e["states"] or [None]:
            if items.carry_side(i) and st not in (None, e["states"][0] if e["states"] else None):
                continue                     # an open umbrella is carried at the side, its canopy over the head
            off = rig.HOLD_OFF[i]
            _x, y, _w, _h = _ink(lambda c: (c.translate(off[0] * 10, off[1] * 10),
                                            rig.draw_item(c, i, 10.0, 0.0, {"state": st} if st else None)))
            assert -y / 10 <= 4.3, (i, st, -y / 10)


def _fig(cid, **kw):
    C = rig.build(characters.load_character(cid, ROOT))
    pose = rig.make_pose(C, **kw)
    return C, pose, rig.solve(C, pose)


def _held_ink(C, J, pose, item):
    s_ = next(k for k, v in pose["held"].items() if v == item)
    return _ink(lambda c: rig.draw_held(c, C, J, pose, s_, item, 1.0))


@pytest.mark.parametrize("cid", BODIES)
def test_open_umbrella_is_over_the_head_and_trolley_on_the_floor(cid):
    C, pose, J = _fig(cid, item="umbrella", gesture="none", item_params={"umbrella": {"state": "open"}})
    x, y, w, h = _held_ink(C, J, pose, "umbrella")
    top = J["head"][1] - C["head_ry"]
    assert y < top - C["hand_r"], cid                                  # the canopy is above the head
    hx, rx = J["head"][0], C["head_rx"]
    assert x < hx - rx * .5 and x + w > hx + rx * .5, cid              # and spans across it
    C, pose, J = _fig(cid, item="suitcase", gesture="none", item_params={"suitcase": {"state": "trolley"}})
    x, y, w, h = _held_ink(C, J, pose, "suitcase")
    floor = max(J["ankle"]["R"][1], J["ankle"]["L"][1]) + C["hand_r"] * .9
    assert abs((y + h) - floor) < C["hand_r"] * .4, (cid, y + h, floor)   # wheels on the floor


def test_two_hand_items_are_gripped_on_every_body():
    for cid in BODIES:
        for item in ("newspaper", "laptop", "tray", "barbell"):
            C, pose, J = _fig(cid, item=item, gesture="hold")
            for s_ in "RL":
                assert np.hypot(*np.subtract(J["hand"][s_], pose["two_hand"]["grips"][s_])) < .5, (cid, item)


def test_side_carry_keeps_the_arm_down():
    from engine import stage2
    assert items.carry_side("suitcase") and items.carry_side("umbrella") and not items.carry_side("bottle")
    assert not rig.hold_up_ok("suitcase") and not rig.hold_up_ok("laptop") and rig.hold_up_ok("bottle")
    C = rig.build(characters.load_character("pappu", ROOT))
    st = {"gesture": "none", "gesture_given": False, "held_item": "suitcase", "C": C}
    kw = stage2._pose_kw(dict(st, f=0, ht=0, mood="idle", side="right", t=0, look=None, mouth=0))
    assert kw["gesture"] == "none"
    kw = stage2._pose_kw(dict(st, held_item="bottle", f=0, ht=0, mood="idle", side="right", t=0, look=None,
                              mouth=0))
    assert kw["gesture"] == "hold"


# ------------------------------------------------------------------ episode and pack syntax
def _ep(cast, props=None, location="chai_tapri"):
    s = {"id": "01_pappu", "speaker": "pappu", "dialogue": "Haan.", "location": location, "cast": cast}
    if props:
        s["props"] = props
    return {"format": 2, "id": "t", "title": "t", "genre": "comedy", "language": "hinglish",
            "characters": ["pappu"], "shots": [s]}


def test_schema_and_resolve_read_states():
    ep = _ep([{"who": "pappu", "held": {"right": {"item": "ring-box", "state": "opne"}, "left": "bouqet"},
               "wear": [{"item": "police-cap", "state": "x"}]}])
    e, w = schema.check_episode(ep, ROOT)
    assert not e
    assert any("no state 'opne'" in x and "'open'" in x for x in w), w
    assert any("read as 'bouquet'" in x for x in w) and any("police-cap" in x and "no states" in x for x in w)
    items.resolve_episode(ep)
    c = ep["shots"][0]["cast"][0]
    assert c["_held_sides"] == {"R": "ring-box", "L": "bouquet"}
    assert c["_held_params"] == {"ring-box": {"state": "open"}}
    ep = _ep([{"who": "pappu", "held": {"item": "laptp", "state": "closed"}}])
    items.resolve_episode(ep)
    c = ep["shots"][0]["cast"][0]
    assert c["held"] == "laptop" and c["_held_params"] == {"laptop": {"state": "closed"}}


def test_episode_with_states_renders_them(tmp_path):
    import yaml
    from engine import render

    def frame(cast, props=None, location="chai_tapri"):
        p = tmp_path / "e.yaml"
        p.write_text(yaml.safe_dump(_ep(cast, props, location)), encoding="utf-8")
        R = render.prepare(p)
        d = render.preview_lengths(R)[0]
        s = cairo.ImageSurface(cairo.FORMAT_RGB24, 360, 640)
        render.draw_full_frame(s, R, 0, d * .5, d, .3, 0, {})
        s.flush()
        return np.ndarray((640, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :360].copy(), R
    a, R = frame([{"who": "pappu", "held": {"item": "book", "state": "open"}}])
    b, _ = frame([{"who": "pappu", "held": "book"}])
    assert not np.array_equal(a, b)
    a, _ = frame([{"who": "pappu"}], [{"name": "reception-bell", "surface": "stall", "at": .3},
                                      {"name": "laptop", "surface": "stall", "at": -.4, "state": "closed"}])
    c_, _ = frame([{"who": "pappu"}], [{"name": "reception-bell", "surface": "stall", "at": .3},
                                       {"name": "laptop", "surface": "stall", "at": -.4}])
    assert not np.array_equal(a, c_)                                   # the placed state is drawn


def test_pack_import_reads_states(real_root):
    from test_pack_v3 import episodes, mini
    from app.api import pack_v3
    reel = ("locations: [chai_tapri]\nlines:\n"
            "  - {speaker: pappu, text: \"Will you marry me?\", emotion: happy,"
            " held: {right: {item: ringbox, state: opne}, left: bouquet}, wear: [{item: nurse-cap, state: x}]}\n"
            "  - {speaker: pappu, text: \"Barish aa gayi yaar.\", emotion: sad, held: {item: umbrela, state: open}}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok", rep["items"]
    msgs = [i["msg"] for i in rep["items"]]
    cast = [c for s in episodes(rep)["hinglish"]["shots"] for c in s.get("cast") or [] if c["who"] == "pappu"]
    assert any(c.get("held") == {"right": {"item": "ring-box", "state": "open"}, "left": "bouquet"} for c in cast)
    assert any(c.get("held") == {"item": "umbrella", "state": "open"} for c in cast), cast
    assert any("state 'opne' -> 'open'" in m for m in msgs), msgs
    assert any("nurse-cap' has no state 'x'" in m for m in msgs), msgs


# ------------------------------------------------------------------ gate fixes: typos, side carry, raise, surfaces
def test_short_names_match_only_words_of_their_length():
    assert items.resolve("pan") == ("frying-pan", "alias")
    assert items.resolve("piano") == (None, None)                   # not the frying pan's 'pan'
    for typo, want in (("kettel", "kettle"), ("polis-cap", "police-cap"), ("mik", "mic"), ("glas", "glass"),
                       ("dumbel", "dumbbell"), ("trolly-bag", "suitcase")):
        assert items.resolve(typo)[0] == want, typo


@pytest.mark.parametrize("cid", BODIES)
def test_open_umbrella_stays_at_the_side_under_a_chest_gesture(cid):
    """`gesture: hold` / `texting` never brings a side-carried item to the chest (its shaft would cross the face)."""
    for g in ("hold", "texting", "hold-up"):
        C, pose, J = _fig(cid, item="umbrella", gesture=g, item_params={"umbrella": {"state": "open"}})
        assert pose["gesture"] == "none", (cid, g)
        x, y, w, h = _held_ink(C, J, pose, "umbrella")
        assert y < J["head"][1] - C["head_ry"] - C["hand_r"], (cid, g)          # the canopy over the head
    # one item per hand: the phone at the chest, the umbrella kept down in the other hand
    C, pose, J = _fig(cid, held={"R": "umbrella", "L": "phone"}, gesture="texting",
                      item_params={"umbrella": {"state": "open"}})
    assert sorted(pose["held"].values()) == ["phone", "umbrella"], (cid, pose["held"])
    s_ = next(k for k, v in pose["held"].items() if v == "umbrella")
    assert s_ in pose.get("elbow_down", ()), cid                              # its elbow down at its side (lift)
    assert rig.held_hidden("hold", "umbrella") and "side" in rig.held_hidden("hold", "umbrella")
    assert rig.held_hidden("texting", {"R": "umbrella", "L": "phone"}) == ""


@pytest.mark.parametrize("cid", BODIES)
def test_fist_raises_a_strike_item_in_its_own_hand(cid):
    """`gesture: fist` with a chappal / ruler / belan: the hand holding it rises beside the head, the item up."""
    for item in ("slipper", "ruler", "belan", "lathi", "frying-pan", "spatula"):
        assert items.strikes(item)
        C, pose, J = _fig(cid, item=item, gesture="fist")
        s_ = next(k for k, v in pose["held"].items() if v == item)
        assert pose.get("raised", {}).get(s_), (cid, item)
        assert J["hand"][s_][1] < J["sh"][s_][1], (cid, item)                    # above the shoulder
        x, y, w, h = _held_ink(C, J, pose, item)
        assert y < J["hand"][s_][1] - C["hand_r"], (cid, item)                   # the item points up
    C, pose, J = _fig(cid, held={"R": "phone", "L": "slipper"}, gesture="fist")
    assert pose["held"] == {"R": "phone", "L": "slipper"} and pose["raised"].get("L"), cid
    assert rig.held_hidden("fist", {"R": "phone", "L": "slipper"}) == ""
    assert not items.strikes("phone") and not items.strikes("broom")


@pytest.mark.parametrize("cid", BODIES)
def test_an_item_in_the_free_hand_is_carried_at_the_waist(cid):
    """A one-hand gesture leaves the item in the other hand at the waist (not hanging by the hip): a medium keeps
    it in the safe box; a turned body's far hand draws it in front of the torso."""
    for f in (0.0, .55, -.55):
        C, pose, J = _fig(cid, item="belan", gesture="point", f=f, ht=f)
        s_ = next(k for k, v in pose["held"].items() if v == "belan")
        assert J["hand"][s_][1] < J["C"][1] + C["torso"] * .75, (cid, f)
        if J["depth"][s_] > .15:
            assert pose.get("front_carry") == [s_], (cid, f)


def test_two_hand_far_grip_is_drawn_in_front():
    for cid in ("mummy", "riya", "pappu"):
        C, pose, J = _fig(cid, item="broom", gesture="hold", f=-.3, ht=-.5)
        far = [s_ for s_ in "RL" if J["depth"][s_] > .15]
        assert far and all(s_ in pose["two_hand"]["grips"] for s_ in far)
        drawn = []
        orig = rig.draw_hand
        rig.draw_hand = lambda c, C_, J_, p_, s_, lw, light, layer="all": drawn.append((s_, layer))
        try:
            rig.draw_far_items(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 4, 4)), C, J, pose, 1.0, None,
                               far)
        finally:
            rig.draw_hand = orig
        assert drawn == [(far[0], "back"), (far[0], "front")], (cid, drawn)


def test_one_surface_piece_and_its_warnings():
    from engine import locations as L
    pc, how = L.surface_piece(L.get("office"), "desk")
    assert pc["name"] == "desk" and how == "name"                      # not also every far desk of the row
    assert L.surface_piece(L.get("office"), "counter")[0]["name"] == "desk"     # a stand-in on the frame
    assert L.surface_piece(L.get("chai_tapri"), "counter")[0]["name"] == "stall"
    assert L.surface_piece(L.get("home"), "counter") == (None, None)
    for loc, want in (("home", "is not drawn"), ("building_entrance", "off the frame"), ("office", "instead")):
        e, w = schema.check_episode(_ep([{"who": "pappu"}], [{"name": "reception-bell", "surface": "counter"}],
                                        loc), ROOT)
        assert not e and any(want in x for x in w), (loc, w)
    e, w = schema.check_episode(_ep([{"who": "pappu"}], [{"name": "reception-bell", "surface": "stall"}]), ROOT)
    assert not e and not any("surface" in x or "off the frame" in x for x in w), w


def test_office_desk_draws_the_item_once(tmp_path):
    import yaml
    from engine import render
    calls = []
    orig = items.draw_placed
    items.draw_placed = lambda *a, **k: calls.append(a[1])
    try:
        p = tmp_path / "e.yaml"
        p.write_text(yaml.safe_dump(_ep([{"who": "pappu"}], [{"name": "laptop", "surface": "desk"}], "office")))
        R = render.prepare(p)
        d = render.preview_lengths(R)[0]
        render.draw_full_frame(cairo.ImageSurface(cairo.FORMAT_RGB24, 180, 320), R, 0, d * .5, d, .3, 0, {})
    finally:
        items.draw_placed = orig
    assert calls.count("laptop") == 1, calls


def test_pack_import_reads_placed_props_the_engine_way(real_root):
    from test_pack_v3 import episodes, mini
    from app.api import pack_v3
    reel = ("locations: [home]\nlines:\n"
            "  - {speaker: pappu, text: \"Chai bana do.\", emotion: happy, props: [{name: kettel, x: 300, y: 900},"
            " {name: polis-cap, x: 420, y: 900}, {name: pan, x: 200, y: 900}, {name: reception-bell, surface: counter}]}\n"
            "  - {speaker: pappu, text: \"Barish!\", emotion: sad, held: {item: umbrella, state: open}, gesture: hold}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok", rep["items"]
    msgs = [i["msg"] for i in rep["items"]]
    shots = episodes(rep)["hinglish"]["shots"]
    names = [p["name"] for s in shots for p in s.get("props") or []]
    assert "kettle" in names and "police-cap" in names and "frying-pan" in names, (names, msgs)
    assert not any("kettel" in m and "not available" in m for m in msgs), msgs
    assert any("has no surface 'counter'" in m for m in msgs), msgs
    assert any("carried at the side" in m for m in msgs), msgs


def test_items_stand_on_the_desk_top_not_the_monitor():
    from engine import locations as L, pieces as P
    pc, _ = L.surface_piece(L.get("office"), "desk")
    assert abs(P.surface_y(pc) - (pc["y"] - pc["h"] * .7)) < 1e-6     # the top is drawn at .3 of the box (monitor above)


# ------------------------------------------------------------------ Props gate 2: one reading, close-ups, legibility
def test_held_and_worn_names_read_one_way_in_engine_schema_and_importer():
    """items.resolve_use is THE reading of a held / worn name: an exact name or alias of any item means that item
    (held: bell is the reception bell, which no hand holds: never the belan); a misspelling goes to the closer of
    the registry's nearest item and the nearest one of this use."""
    from app.api import pack_vocab
    held, worn = items.held_all(), items.worn_ids()
    assert items.resolve_use("bell", held) == (None, None)
    assert items.other_use("bell", held) == "reception-bell"
    assert items.resolve_use("mic-stnd", held) == (None, None)
    assert items.other_use("mic-stnd", held) == "mic-stand"
    assert items.resolve_use("polis-cap", worn)[0] == "police-cap"
    for typo, want in (("kettel", "kettle"), ("chapal", "slipper"), ("tifin", "tiffin"), ("ruller", "ruler"),
                       ("mik", "mic"), ("umbrela", "umbrella")):
        assert items.resolve_use(typo, held)[0] == want, typo
    v = pack_vocab.live()
    for field, word, want in (("worn", "polis-cap", "police-cap"), ("held", "bell", None), ("held", "mic-stnd", None),
                              ("held", "chappal", "slipper"), ("worn", "stethoscop", "stethoscope"),
                              ("held", "kulhad", "cup")):
        m, hint = v.item_match(field, word)
        assert m.value == want, (field, word, m, hint)
        assert m.value == (items.resolve_use(word, held if field == "held" else worn)[0]), (field, word)
    assert "placed item" in v.item_match("held", "bell")[1]
    e, w = schema.check_episode(_ep([{"who": "pappu", "held": "bell"}]), ROOT)
    assert any("reception-bell' is a placed item" in x for x in w), w


def test_pack_import_reads_held_and_worn_like_the_engine(real_root):
    from test_pack_v3 import episodes, mini
    from app.api import pack_v3
    reel = ("locations: [office]\nlines:\n"
            "  - {speaker: pappu, text: \"Ghanti bajao yaar.\", emotion: happy, held: bell, wear: [polis-cap]}\n"
            "  - {speaker: mummy, text: \"Mic stand kahan hai?\", emotion: angry, held: mic-stnd}\n")
    rep = pack_v3.submit_text(mini(reel))
    msgs = [i["msg"] for i in rep["items"]]
    cast = [c for s in episodes(rep)["hinglish"]["shots"] for c in s.get("cast") or []]
    assert not any(c.get("held") in ("belan", "mic") for c in cast), cast
    assert any(c.get("wear") == ["police-cap"] for c in cast), cast
    assert any("'reception-bell' is a placed item" in m for m in msgs), msgs
    assert any("'mic-stand' is a placed item" in m for m in msgs), msgs


def test_stethoscope_tubes_are_outlined_and_light():
    """The tubes read on a dark suit (a light colour) and on a white coat (an ink outline under it)."""
    sh = items.get("stethoscope")["draw"]["shapes"]
    paths = [x for x in sh if "path" in x]
    assert [x["stroke"] for x in paths[:2]] == ["ink", "ink"]
    assert all(x["width_u"] > y["width_u"] for x, y in zip(paths[:2], paths[2:4]))
    col = items.get("stethoscope")["params"]["color"]
    assert sum(int(col[i:i + 2], 16) for i in (0, 2, 4)) / 3 > 140        # light, not near-black


@pytest.mark.parametrize("cid", BODIES)
def test_open_umbrella_is_lifted_and_its_shaft_clears_the_head(cid):
    """Open, the umbrella is held at the chest (elbow down) and the shaft from the hand passes beside the head in
    the front view and in both 3/4 turns (it never runs up across the side of the head)."""
    for f in (0.0, .55, -.55):
        C, pose, J = _fig(cid, item="umbrella", gesture="none", f=f, ht=f,
                          item_params={"umbrella": {"state": "open"}})
        s_ = next(k for k, v in pose["held"].items() if v == "umbrella")
        h = J["hand"][s_]
        assert h[1] < J["C"][1] + C["torso"] * .45, (cid, f)                   # lifted, not by the hip
        rx, ry, r = C["head_rx"], C["head_ry"], C["hand_r"]
        hx, hy = J["head"]
        hv = items.hand_vars(r, ((h[1] + rig.HOLD_OFF["umbrella"][1] * r) - (hy - ry), hx - h[0], rx))
        top = (h[0] + hv["hb"], h[1] - hv["hu"] - items.HAND_TOP * r)
        # the distance from the head's centre to the shaft (hand -> top) is beyond the head's half-width
        dx, dy = top[0] - h[0], top[1] - h[1]
        d = abs(dy * (hx - h[0]) - dx * (hy - h[1])) / math.hypot(dx, dy)
        assert d > rx * 1.12, (cid, f, d / rx)


@pytest.mark.parametrize("cid", BODIES)
def test_close_up_brings_a_held_item_to_the_chin(cid):
    """A close-up (`tight`) has no room under the chin inside the safe box: the held item comes up beside the
    chin on its own side (the elbow down, never across the face), the face and item together at most ~1.3 face
    heights (the close-up band's floor fits that in the safe box; a realistic figure's close-up is looser:
    rig_record band_k_cu); the other hand lets go. A realistic figure's big item stays under its mouth and out
    past the mouth corner (never over the eye), its elbow out at its own side (not across the chest)."""
    for f in (0.0, .55, -.55):
        for it in ("mic", "cup", "phone"):
            C, pose, J = _fig(cid, item=it, gesture="hold", tight=True, f=f, ht=f)
            a = rig.anchors(C, J, pose)
            fc, hb = a["face"], dict(a["held"])[it]
            hgt = (max(fc[3], hb[3]) - min(fc[1], hb[1])) / (fc[3] - fc[1])
            k = rig.rig_record(C, J, pose).get("band_k_cu", 1.0)
            assert hgt <= 1.3 / k, (cid, f, it, hgt)
            s_ = next(k for k, v in pose["held"].items() if v == it)
            assert s_ in pose.get("shown", ()), (cid, it)
            assert J["elbow"][s_][1] > J["hand"][s_][1], (cid, f, it)           # the elbow under the hand
            hx, hy = J["head"]
            if k < 1.0:
                assert hb[1] >= hy + C["head_ry"] * .4, (cid, f, it)              # under the mouth line
                inner = hb[0] - hx if J["hand"][s_][0] > hx else hx - hb[2]
                assert inner >= C["head_rx"] * .55, (cid, f, it, inner / C["head_rx"])
                ns = 1 if J["sh"][s_][0] >= J["C"][0] else -1
                assert ns * (J["elbow"][s_][0] - J["sh"][s_][0]) > 0, (cid, f, it)  # out at its own side
    C, pose, J = _fig(cid, item="mic", gesture="hold")
    assert not pose.get("shown")                                               # not outside a close-up


@pytest.mark.parametrize("cid", BODIES)
def test_strike_raise_fits_the_frame(cid):
    """`gesture: fist`: a close-up raises the item at the ear (no room beside the head); a medium raises a long
    one (a ruler, a lathi) lower so its tip is near the crown; the anchor box is the raised item itself."""
    C, pose, J = _fig(cid, item="slipper", gesture="fist", tight=True)
    s_ = next(k for k, v in pose["held"].items() if v == "slipper")
    assert pose.get("raised_tight")
    # at the ear, the item clear of the face (RAISE_CLEAR: a realistic figure's big chappal is pushed out);
    # engine_rev 2 first tries the item off the temple (RAISE_CLEAR_OUT), so the fist may sit that much further out
    from engine import compat
    out_ = (rig.RAISE_CLEAR_OUT - rig.RAISE_CLEAR) if compat.modern() else 0.0
    assert abs(J["hand"][s_][0] - J["head"][0]) < C["head_rx"] * ((1.05 if C.get("detail") != "high" else 1.6)
                                                                   + out_), cid
    rb = rig.raised_box("slipper", J["hand"][s_], C["hand_r"], pose["raised"][s_], True, pose.get("raised_lean"))
    inner = rb[0] - J["head"][0] if J["hand"][s_][0] > J["head"][0] else J["head"][0] - rb[2]
    assert inner >= C["head_rx"] * rig.RAISE_CLEAR - 1e-6, (cid, inner / C["head_rx"])
    for it in ("ruler", "lathi", "belan"):
        C, pose, J = _fig(cid, item=it, gesture="fist")
        s_ = next(k for k, v in pose["held"].items() if v == it)
        hb = dict(rig.anchors(C, J, pose)["held"])[it]
        crown = J["head"][1] - C["head_ry"] * 1.15
        assert hb[1] >= crown - (rig.RAISE_TOP * 2.2 + .25) * C["head_ry"] - C["hand_r"] or \
            J["hand"][s_][1] >= J["sh"][s_][1] - (C["upper"] + C["fore"]) * .06, (cid, it)


def test_hotel_reception_has_a_counter_the_bell_stands_on():
    from engine import locations as L, pieces as P
    loc = L.get("hotel_reception")
    assert loc and not loc["error"] and L.warnings_for("hotel_reception") == []
    pc, how = L.surface_piece(loc, "counter")
    assert pc["name"] == "reception" and pc["prm"]["kind"] == "reception", (pc, how)
    assert 0 <= pc["x"] <= 720                                                  # on the frame
    assert P.PIECES["counter"]["defaults"]["kind"] == "plain"                  # other counters draw as before
    e, w = schema.check_episode(_ep([{"who": "pappu"}], [{"name": "reception-bell", "surface": "counter"}],
                                    "hotel_reception"), ROOT)
    assert not e and not any("surface" in x or "off the frame" in x or "instead" in x for x in w), w
    assert items.get("reception-bell")["place"]["r"] > items.PLACE_R            # reads at phone size


@pytest.mark.parametrize("cid", BODIES)
def test_close_up_raise_uses_the_near_hand_and_fits(cid):
    """A close-up raise (`gesture: fist`) of a turned body uses the NEAR hand (the far one at the ear is behind
    the head, the item hidden), with the item drawn in front of the head on the back-of-head side. A long item
    (a ruler, a belan) is held lower so the face and the raised item fit the close-up's safe box
    (rig.raise_fits: the same span the framing needs); one that cannot fit is reported (schema warns)."""
    for f in (.55, -.55):
        C, pose, J = _fig(cid, item="belan", gesture="fist", tight=True, f=f, ht=f)
        s_ = next(k for k, v in pose["held"].items() if v == "belan")
        o_ = "L" if s_ == "R" else "R"
        assert J["depth"][s_] < J["depth"][o_], (cid, f)                       # the near hand
        assert (pose.get("hand_kind") or {}).get(o_, "relax") in ("relax", None) or o_ not in pose["held"]
    for it in ("ruler", "belan", "slipper"):
        C, pose, J = _fig(cid, item=it, gesture="fist", tight=True)
        if not rig.raise_fits(C, it):
            assert it != "slipper" and cid in ("chanakya", "principal"), (cid, it)  # a realistic or short-faced
            continue                                                              # head's long item (schema warns)
        a = rig.anchors(C, J, pose)
        fc, hb = a["face"], dict(a["held"])[it]
        pad = .03 * (fc[2] - fc[0])
        span = (max(fc[3], hb[3] + pad) - min(fc[1], hb[1] - pad)) / (fc[3] - fc[1])
        k = rig.rig_record(C, J, pose).get("band_k_cu", 1.0)
        assert span <= rig.RAISE_ROOM / k + 1e-6, (cid, it, span)


def test_close_up_ruler_raise_fits_the_teacher():
    """The gate's probe: sir's (and the other cartoon bodies') raised ruler in a close-up fits the safe box."""
    for cid in ("sir", "pappu", "mummy", "chintu", "dadi", "bunty", "riya"):
        C = rig.build(characters.load_character(cid, ROOT))
        assert rig.raise_fits(C, "ruler") and rig.raise_fits(C, "belan"), cid


def test_close_up_raise_that_cannot_fit_is_warned():
    data = {"format": 2, "id": "t", "title": "t", "shots": [
        {"id": "a", "speaker": "sir", "dialogue": "Ruk!", "location": "classroom", "size": "close-up",
         "cast": [{"who": "sir", "held": "ruler", "gesture": "fist"}]},
        {"id": "b", "speaker": "pappu", "dialogue": "Ruk!", "location": "classroom", "size": "close-up",
         "cast": [{"who": "pappu", "held": "lathi", "gesture": "fist"}]},
        {"id": "c", "speaker": "pappu", "dialogue": "Ruk!", "location": "classroom", "size": "medium",
         "cast": [{"who": "pappu", "held": "lathi", "gesture": "fist"}]}]}
    e, w = schema.check_episode(data, ROOT)
    room = [x for x in w if "has no room for the raised" in x]
    assert len(room) == 1 and "'lathi'" in room[0] and "(b)" in room[0], room


@pytest.mark.parametrize("cid", BODIES)
def test_medium_hold_up_keeps_the_item_under_the_chin(cid):
    """An open book is gripped at its lower edge (`state_hold`), not with the fist on its pages: the hands move to
    that edge and the book stays where the closed one is held. A realistic figure's medium "hold-up" keeps the
    item's top under its chin and shoulders (its open book covered its chin, neck and shoulders); a cartoon body's
    hold-up keeps it under the mouth (a closed notebook covered the lower lip while the character talked)."""
    prm = {"book": {"state": "open"}}
    off, bx = items.hold_of("book", prm["book"]), items.box_of("book", prm["book"])
    assert -off[1] >= bx[3] - .1                                                # the fist under the pages
    assert items.hold_of("book") == items.get("book")["hold"]                   # closed: as before
    # a medium raises the closed book to the upper chest, not the open one (it would cover the mouth: G14)
    assert rig.hold_up_ok("book") and not rig.hold_up_ok("book", prm["book"])
    for g in ("hold", "hold-up"):
        Cc, pc, Jc = _fig(cid, item="book", gesture=g)
        C, pose, J = _fig(cid, item="book", gesture=g, item_params=prm)
        nk = "R" if J["depth"]["R"] <= J["depth"]["L"] else "L"
        r = C["hand_r"]
        cen = J["hand"][nk][1] + off[1] * r
        cen_c = Jc["hand"][nk][1] + items.get("book")["hold"][1] * r
        top = cen + bx[1] * r
        if C.get("detail") == "high" and g == "hold-up":
            chin = J["head"][1] + C["head_ry"]
            assert top >= chin + C["head_ry"] * rig.HOLD_UP_CHIN - 1e-6, (cid, top, chin)
            assert top >= min(J["sh"]["R"][1], J["sh"]["L"][1]) - 1e-6, cid
        elif g == "hold-up":
            my = items.mouth_anchor(C, J, pose)[0][1]
            assert top >= my + C["head_ry"] * rig.HOLD_UP_MOUTH - 1.5, (cid, top, my)
        else:
            assert abs(cen - cen_c) < 1.5, (cid, g, cen, cen_c)                 # the book where it was


def test_realistic_held_close_up_keeps_the_cartoon_body_framing():
    """A realistic figure (chanakya: a small head, big hands) showing or raising an item in a close-up: its close-up
    band scales like the medium's (rig.face_band_k), so the item has room beside the face (framing.face_band cu_k,
    the telemetry band_k_cu the checklist reads). Cartoon bodies and an empty-handed close-up are unchanged."""
    from engine import framing
    C, pose, J = _fig("chanakya", item="mic", gesture="hold", tight=True)
    k = rig.rig_record(C, J, pose).get("band_k_cu")
    assert k == rig.face_band_k(C) < 1.0
    lo, hi = framing.face_band("close-up", C, k)
    assert abs(lo - framing.BANDS["close-up"]["face"][0] * k) < 1e-9 and abs(hi - framing.BANDS["close-up"]["face"][1] * k) < 1e-9
    assert framing.face_band("close-up", C) == framing.BANDS["close-up"]["face"]
    C, pose, J = _fig("chanakya", gesture="none", tight=True)
    assert "band_k_cu" not in rig.rig_record(C, J, pose)
    C, pose, J = _fig("pappu", item="mic", gesture="hold", tight=True)
    assert "band_k_cu" not in rig.rig_record(C, J, pose)


# ------------------------------------------------------------------ props gate 6
CARTOON = ["pappu", "mummy", "chintu", "dadi", "principal", "sir", "riya"]


def _blend(C, m0, m1, w, **kw):
    p = rig.make_pose(C, mood=m1, act=dict(mood=m0, gesture=kw.get("gesture"), emo=None, w=w), **kw)
    return p, rig.solve(C, p)


@pytest.mark.parametrize("cid", ["pappu", "chintu", "sir"])
def test_close_up_hold_mood_change_keeps_the_item_at_the_chin(cid):
    """A close-up `held: mic, gesture: hold` through a mood change (scared -> happy): the forearm of the nearly
    folded arm turns the short way (through folded, not a whole turn through straight) and the solved elbow is the
    blend's elbow even when one end's upper arm is foreshortened: the hand moves straight between its two places
    (it swung the mic across the chest and out past the frame edge), no bone drawn longer than it is."""
    C = rig.build(characters.load_character(cid, ROOT))
    kw = dict(gesture="hold", item="mic", tight=True)
    ends = []
    for m in ("scared", "happy"):
        p = rig.make_pose(C, mood=m, **kw)
        ends.append(rig.solve(C, p))
    for s_ in "RL":
        a, b = ends[0]["hand"][s_], ends[1]["hand"][s_]
        span = max(math.dist(a, b), 1e-6)
        prev = None
        for i in range(-3, 15):
            w = i / 12
            p, J = _blend(C, "scared", "happy", w, **kw)
            h = J["hand"][s_]
            # distance from the segment between the two ends' hands
            t = max(0.0, min(1.0, ((h[0] - a[0]) * (b[0] - a[0]) + (h[1] - a[1]) * (b[1] - a[1])) / span ** 2))
            q = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            assert math.dist(h, q) < .35 * C["fore"], (cid, s_, w, h, a, b)
            if prev is not None:
                assert math.dist(J["elbow"][s_], prev) < .25 * C["upper"], (cid, s_, w)
            prev = J["elbow"][s_]
            if p.get("elbow_at") and s_ in p["elbow_at"] and 0.0 <= w <= 1.0:
                assert math.dist(J["elbow"][s_], p["elbow_at"][s_]) < 1.0, (cid, s_, w)
            fs = float((p.get("arm_fs") or {}).get(s_, 1.0))
            fu = float((p.get("arm_fs_u") or {}).get(s_, 1.0))
            assert fs <= 1.0 + 1e-9 and fs * fu <= 1.0 + 1e-9, (cid, s_, w, fs, fu)


@pytest.mark.parametrize("cid", CARTOON)
def test_close_up_raise_elbow_is_out_and_under_the_fist_in_every_mood(cid):
    """A close-up `gesture: fist` with a strike item: the fist at the ear is about straight over the shoulder, so the
    elbow is placed out at its side and under the fist (the upper arm folded towards the camera), the same place in
    every mood. It swung from inside to outside through the camera when a mood's small lean moved the fist across
    the shoulder line (sir's elbow stepped 50 px in a frame)."""
    C = rig.build(characters.load_character(cid, ROOT))
    els = []
    for m in ("idle", "suspicious", "angry", "shocked", "happy"):
        C_, p, J = C, *(lambda p_: (p_, rig.solve(C, p_)))(rig.make_pose(C, mood=m, gesture="fist", item="ruler",
                                                                           tight=True))
        fk = next(iter(p["raised"]))
        gs = p["raised"][fk]
        sh, el, h = J["sh"][fk], J["elbow"][fk], J["hand"][fk]
        assert gs * (el[0] - sh[0]) > .2 * C["upper"], (cid, m, sh, el)      # out at its side
        assert el[1] > h[1], (cid, m)                                         # under the fist
        els.append((el[0] - sh[0], el[1] - sh[1]))
    for a in els:
        for b in els:
            assert math.dist(a, b) < .25 * C["upper"], (cid, els)
    for w in (-.2, .2, .5, .8, 1.16):
        p, J = _blend(C, "suspicious", "angry", w, gesture="fist", item="ruler", tight=True)
        for s_ in "RL":
            assert math.dist(J["sh"][s_], J["elbow"][s_]) <= C["upper"] + 1e-6


def test_trolley_suitcase_stands_on_the_floor_and_needs_a_full_or_wide():
    """A held item placed by the hand frame's `hf` (the trolley on its wheels) stands on the floor: a medium or
    close-up cuts it above the knees (only its handle shows). The episode check and the pack importer say: use
    `size: full` or `size: wide`."""
    assert items.reaches_floor("suitcase", {"state": "trolley"})
    assert not items.reaches_floor("suitcase") and not items.reaches_floor("suitcase", {"state": "carry"})
    assert [i for i in items.held_all() if items.reaches_floor(i)] == []
    cast = [{"who": "pappu", "held": {"item": "suitcase", "state": "trolley"}}]
    for size, warned in (("medium", True), ("close-up", True), ("wide", False), ("full", False)):
        ep = _ep(cast)
        ep["shots"][0]["size"] = size
        e, w = schema.check_episode(ep, ROOT)
        hit = [x for x in w if "stands on the floor" in x]
        assert not e and bool(hit) == warned, (size, w)
        if warned:
            assert "use `size: full` or `size: wide`" in hit[0]
    ep = _ep([{"who": "pappu", "held": {"right": {"item": "suitcase", "state": "trolly"}}}])
    ep["shots"][0]["size"] = "medium"
    assert any("stands on the floor" in x for x in schema.check_episode(ep, ROOT)[1])


def test_pack_import_warns_a_trolley_in_a_medium(real_root):
    from test_pack_v3 import mini
    from app.api import pack_v3
    reel = ("locations: [office]\nlines:\n"
            "  - {speaker: pappu, text: \"Room chahiye!\", emotion: happy, size: medium,"
            " held: {item: suitcase, state: trolley}}\n"
            "  - {speaker: pappu, text: \"Jaldi!\", emotion: happy, size: wide,"
            " held: {item: suitcase, state: trolley}}\n")
    rep = pack_v3.submit_text(mini(reel))
    s12 = [i for i in rep["items"] if i["code"] == "S12"]
    assert len(s12) == 1 and "use `size: full` or `size: wide`" in s12[0]["msg"], rep["items"]
    assert s12[0]["level"] == "W" and "01_pappu" in s12[0]["msg"]


def test_mouth_cover_gate_finds_an_item_over_a_talking_mouth():
    """contact_gate.mouth_cover: a held item whose box holds its talking holder's mouth centre or lower lip (the
    rig record's `mouth` joint) on 3+ frames in a row fails the Contact item; a listener's mouth or a short pass
    does not."""
    from engine import contact_gate as cg

    def fr(f, talk, top):
        return {"f": f, "s": 0, "chars": [{"id": "pappu", "talk": talk, "rig": {"j": {"mouth": [[100, 200], [100, 210]]}}}],
                "objs": [{"id": "notebook", "kind": "held", "holder": "pappu", "box": [60, top, 140, 320]}]}
    ok = cg.mouth_cover([fr(f, True, 230) for f in range(10)])
    assert ok["pass"] and ok["checks"] == 10
    assert cg.mouth_cover([fr(f, False, 205) for f in range(10)])["pass"]
    assert cg.mouth_cover([fr(f, True, 205 if f in (3, 4) else 230) for f in range(10)])["pass"]
    bad = cg.mouth_cover([fr(f, True, 205 if 2 <= f <= 6 else 230) for f in range(10)])
    assert not bad["pass"] and bad["fail"][0]["frames"] == 5 and bad["fail"][0]["item"] == "notebook"
    C, pose, J = _fig("principal", item="notebook", gesture="hold-up")
    mo = rig.rig_record(C, J, pose)["joints"]["mouth"]
    assert len(mo) == 2 and mo[1][1] > mo[0][1]


def test_importer_reads_scroll_like_the_engine(real_root):
    """`held: scroll` (and its aliases palm-leaf, manuscript) is the v2 scroll the engine draws: the importer keeps
    it (it swapped in 'paper' as if the scroll were still planned for G15, and called it a placed item)."""
    from app.api import pack_vocab
    v = pack_vocab.live()
    for word in ("scroll", "palm-leaf", "manuscript", "scrol"):
        m, hint = v.item_match("held", word)
        assert m.value == "scroll" == items.resolve_use(word, items.held_all())[0], (word, m, hint)
    assert "placed item" not in v.item_match("worn", "scroll")[1]
    assert not any(p["section"] == "held" and p["value"] == "scroll" for p in v.planned)
