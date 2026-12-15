"""Stage Props: the ~30 owner props as data (engine/library/items), item states, the holder-aware hand frame
(hu / hx / hb / hf), side carry, and the episode / pack syntax for a state."""
from __future__ import annotations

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


def test_tiffin_closed_is_still_the_legacy_drawing():
    def code(c):
        c.translate(120, 120)
        rig.draw_item(c, "tiffin", 12.0, 1.0)

    def closed(c):
        c.translate(120, 120)
        rig.draw_item(c, "tiffin", 12.0, 1.0, {"state": "closed"})

    def opened(c):
        c.translate(120, 120)
        rig.draw_item(c, "tiffin", 12.0, 1.0, {"state": "open"})
    assert np.array_equal(_png(code), _png(closed))
    assert not np.array_equal(_png(code), _png(opened))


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
