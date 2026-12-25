"""Stage 0a: the item registry (engine/library/items), the shape language (engine/shapes.py), attach points and
the episode / pack syntax for held, worn, thrown and placed items."""
from __future__ import annotations

import math
import os
import sys

import cairo
import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(__file__))
from pack_fixtures import real_root  # noqa: E402,F401

from engine import (ROOT, characters, contact, flat, items, library, locations, physics, pieces, rig,  # noqa: E402
                    schema, shapes)

# the tables as they were before the registry (HEAD of Stage G15): the views must give exactly these
OLD_CONTACT = {
    "phone": {"hold": (0.0, -.9), "box": (-.95, -1.8, .95, 1.2), "grips": ((-1.25, -.2), (1.25, -.2))},
    "report-card": {"hold": (0.0, -1.6), "box": (-1.75, -2.25, 1.75, 2.05), "grips": ((-1.72, -.1), (1.72, -.1))},
    "paper": {"hold": (0.0, -1.6), "box": (-1.75, -2.25, 1.75, 2.05), "grips": ((-1.72, -.1), (1.72, -.1))},
    "tiffin": {"hold": (0.0, -.2), "box": (-1.55, -1.55, 1.55, 3.6), "grips": ((-.42, -1.05), (.42, -1.05))},
    "note": {"hold": (0.0, -1.0), "box": (-1.2, -.85, 1.2, .85), "grips": ((-1.4, .1), (1.4, .1))},
    "key": {"hold": (0.0, -1.05), "box": (-.75, -1.45, .75, 1.65), "grips": ((-.55, -.85), (.55, -.85))},
    "cup": {"hold": (0.0, -1.0), "box": (-1.0, -1.1, 1.0, 1.0), "grips": ((-1.12, .05), (1.12, .05))},
}
OLD_HOLD = {"phone": (0.0, -.9), "report-card": (0.0, -1.6), "paper": (0.0, -1.6), "tiffin": (0.0, -.2),
            "scroll": (0.0, -.35), "note": (0.0, -1.0), "key": (0.0, -1.05), "cup": (0.0, -1.0)}
OLD_PHYS = ["phone", "paper", "note", "tiffin", "key", "cup", "report-card", "book", "ball", "chalk", "slipper", "box",
            "brick", "debris"]
OLD_SHAPES = {
    "phone": ("box", 1.9, 3.0, 1.4, .28, .6, "plastic"), "paper": ("box", 3.4, 4.2, .25, .05, .9, "soft"),
    "report-card": ("box", 3.4, 4.2, .25, .05, .9, "soft"), "note": ("box", 2.3, 1.6, .25, .05, .9, "soft"),
    "tiffin": ("box", 3.0, 3.6, 1.8, .2, .6, "metal"), "key": ("box", 1.1, 2.6, 2.5, .3, .5, "metal"),
    "cup": ("box", 1.8, 1.7, 1.0, .15, .7, "clay"), "book": ("box", 4.0, 2.8, 1.0, .18, .8, "wood"),
    "ball": ("circle", 2.6, 2.6, .6, .72, .5, "rubber"), "chalk": ("box", 2.2, .6, 1.2, .25, .5, "chalk"),
    "slipper": ("box", 4.4, 1.5, .7, .3, .8, "soft"), "box": ("box", 4.4, 3.6, .8, .15, .8, "wood"),
    "brick": ("box", 3.6, 1.8, 2.2, .1, .9, "stone"), "debris": ("poly", 1.2, 1.2, 1.5, .25, .8, "stone")}
LEGACY = ["phone", "report-card", "paper", "tiffin", "note", "key", "cup"]
BODIES = ["pappu", "riya", "mummy", "chintu", "dadi", "principal", "chanakya"]   # normal, saree, kid, old, heavy, hd


def _old_draw_body(c, item, r, w, h, col, lw):
    """engine/physics.py draw_body before Stage 0a (the six physics-only drawers now in data)."""
    from engine.flat import INK, src, darker, rrect_path, ell_path, fill_ink, line
    if item == "book":
        col = col or "c0392b"
        rrect_path(c, -w / 2, -h / 2, w, h, r * .15); fill_ink(c, col, lw)
        rrect_path(c, -w / 2 + r * .5, -h / 2 + r * .3, w - r * .8, h - r * .6, r * .1); src(c, "f4ecd8"); c.fill()
        rrect_path(c, -w / 2, -h / 2, r * .7, h, r * .1); src(c, darker(col, .8)); c.fill()
        line(c, [(-w * .1, -h * .15), (w * .3, -h * .15)], "b8ad94", lw * .6)
    elif item == "ball":
        col = col or "e8483a"
        ell_path(c, 0, 0, w / 2, w / 2); fill_ink(c, col, lw)
        c.save(); ell_path(c, 0, 0, w / 2, w / 2); c.clip()
        ell_path(c, w * .12, w * .12, w / 2, w / 2); src(c, darker(col, .82)); c.fill()
        ell_path(c, -w * .05, -w * .05, w * .42, w * .42); src(c, col); c.fill()
        c.restore()
        c.arc(0, 0, w * .32, -.6, 1.2); src(c, "ffffff"); c.set_line_width(lw * .8); c.stroke()
    elif item == "chalk":
        rrect_path(c, -w / 2, -h / 2, w, h, h / 2); fill_ink(c, col or "f6f4ee", lw * .8)
    elif item == "slipper":
        col = col or "2f7fd6"
        rrect_path(c, -w / 2, -h / 2, w, h, h * .48); fill_ink(c, "f2f0ea", lw)
        rrect_path(c, -w / 2 + r * .2, -h / 2 + r * .35, w - r * .4, h * .35, h * .2); src(c, col); c.fill()
        line(c, [(-w * .05, -h * .45), (-w * .3, -h * .95), (w * .15, -h * .95)], col, lw * 1.4)
    elif item == "box":
        col = col or "c89b62"
        rrect_path(c, -w / 2, -h / 2, w, h, r * .12); fill_ink(c, col, lw)
        rrect_path(c, -w * .08, -h / 2, w * .16, h, 0); src(c, "e8d6a6"); c.fill()
        rrect_path(c, -w / 2, -h / 2, w, h, r * .12); src(c, INK); c.set_line_width(lw); c.stroke()
    elif item == "brick":
        col = col or "b5543a"
        rrect_path(c, -w / 2, -h / 2, w, h, r * .1); fill_ink(c, col, lw)
        line(c, [(-w / 2 + r * .4, -h * .1), (w / 2 - r * .4, -h * .1)], darker(col, .8), lw * .7)


def _px(fn, w=220, h=220):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(s)
    c.set_source_rgb(.95, .94, .9); c.paint()
    fn(c)
    s.flush()
    return np.ndarray((h, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :w].copy()


# ------------------------------------------------------------------ registry and views
def test_registry_loads_cleanly():
    ent = items.load()
    assert library.warnings("items") == []
    assert len(ent) >= 31
    for i in [x for x in LEGACY if x != "tiffin"] + ["scroll", "debris"]:
        assert "code" in ent[i]["draw"]
    # the tiffin is data since the Props stage (its closed look was the legacy drawing, read as a padlock)
    for i in ("book", "ball", "chalk", "slipper", "box", "brick", "tiffin"):
        assert "shapes" in ent[i]["draw"]                 # moved to data: no per-prop Python


def test_views_equal_the_old_tables():
    assert {k: contact.ITEMS[k] for k in OLD_CONTACT} == OLD_CONTACT
    assert contact.ITEM_NAMES[:7] == LEGACY
    assert {k: rig.HOLD_OFF[k] for k in OLD_HOLD} == OLD_HOLD
    assert physics.ITEMS[:14] == OLD_PHYS
    assert {k: physics.SHAPES[k] for k in OLD_SHAPES} == OLD_SHAPES
    assert schema.HELD_ITEMS == LEGACY                       # format 1 holds only what the legacy art draws
    assert "scroll" in schema.V2_HELD_ITEMS and set(schema.V2_HELD_ITEMS).isdisjoint(LEGACY)


@pytest.mark.parametrize("item", ["book", "ball", "chalk", "slipper", "box", "brick"])
@pytest.mark.parametrize("col", [None, "3a7bd5"])
def test_physics_drawers_moved_to_data_are_pixel_identical(item, col):
    r = 16.0
    w, h = physics.SHAPES[item][1] * r, physics.SHAPES[item][2] * r
    lw = flat.ink_width(1.0)

    def old(c):
        c.translate(110, 110); c.rotate(.6)
        _old_draw_body(c, item, r, w, h, col, lw)

    def new(c):
        physics.draw_body(c, {"item": item, "r": r, "color": col}, 110, 110, .6, lw)
    assert np.array_equal(_px(old), _px(new))


# ------------------------------------------------------------------ shape language
def test_shapes_numbers_paint_and_checks():
    env = shapes.Env({"r": 2.0, "w": 10.0}, "r", {"color": "112233"}, {"skin": "aabbcc"}, t=.25)
    assert shapes.num(1.5, env) == 3.0 and shapes.num("-.5", env) == -1.0
    assert shapes.num({"w": .5, "r": -1}, env) == 3.0
    assert abs(shapes.num({"sin": [1, 1, 0]}, env) - 2.0) < 1e-9          # sin(2 pi * .25) = 1, times r
    assert shapes.paint("param:color", env) == "112233" and shapes.paint("skin", env) == "aabbcc"
    assert shapes.paint({"of": "param:color", "darker": .5}, env) == flat.darker("112233", .5)
    probs = shapes.check([{"rect": [0, 0, 1, 1], "fill": "zzz"}, {"blob": 1}, {"circle": [0, 0, {"q": 1}]}])
    assert len(probs) == 3


def test_bad_shapes_never_crash():
    env = shapes.Env({"r": 5.0}, "r")
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 20, 20)
    shapes.draw(cairo.Context(s), [{"rect": "x"}, {"poly": [[0]]}, {"text": "slot:none"}, None,
                                   {"group": [{"circle": [0, 0, 1], "fill": "nope"}]}], env)


def test_new_items_have_no_engine_code():
    ent = items.load()
    new = [i for i in ent if i not in OLD_SHAPES and i != "scroll"]
    assert len(new) >= 16
    assert all("shapes" in ent[i]["draw"] for i in new)


# ------------------------------------------------------------------ attach points on every body
def _figure(cid, **kw):
    C = rig.build(characters.load_character(cid, ROOT))
    back = kw.pop("back", False)
    pose = rig.make_pose(C, **kw)
    if back:
        pose["back"] = True
    return C, pose, rig.solve(C, pose)


def _draw_fig(C, pose, J):
    k = 600 / rig.figure_height(C)

    def fn(c):
        c.translate(200, 640); c.scale(k, k)
        rig.draw(c, C, J, pose, flat.ink_width(k), None)
    return _px(fn, 400, 660)


WORN = [w for w in ("headphones", "cap", "glasses", "sunglasses", "whistle", "lollipop", "garland", "stethoscope",
                    "backpack", "watch")]


@pytest.mark.parametrize("cid", BODIES)
@pytest.mark.parametrize("view", [dict(f=0.0, ht=0.0), dict(f=.55, ht=.6), dict(f=1.0, ht=1.2),
                                  dict(f=0.0, ht=0.0, back=True)])
def test_every_worn_item_draws_on_every_body_and_view(cid, view):
    C, p0, J0 = _figure(cid, **view)
    base = _draw_fig(C, p0, J0)
    for w in WORN:
        e = items.get(w)
        C, p, J = _figure(cid, worn=[(w, {})], **view)
        got = _draw_fig(C, p, J)
        v = "back" if view.get("back") else ("side" if abs(math.sin(view["ht"])) > .8 else "front")
        visible = v in e["views"] and not (v == "back" and e["attach"] in ("face", "mouth"))
        changed = not np.array_equal(base, got)
        hidden_by_body = e["attach"] == "back" or (e["attach"] == "wrist" and v == "side")   # far wrist in profile
        if visible and not hidden_by_body:
            assert changed, (cid, w, view)
        if not visible:
            assert not changed, (cid, w, view)


@pytest.mark.parametrize("cid", BODIES)
def test_one_item_per_hand(cid):
    C, pose, J = _figure(cid, held={"R": "bottle", "L": "phone"})
    assert pose["held"] == {"R": "bottle", "L": "phone"}
    assert pose["hand_kind"]["R"] == "grip" and pose["hand_kind"]["L"] == "grip"
    names = [n for n, _ in rig.anchors(C, J, pose)["held"]]
    assert sorted(names) == ["bottle", "phone"]


@pytest.mark.parametrize("cid", BODIES)
def test_gesture_hands_table_matches_the_rig(cid):
    C = rig.build(characters.load_character(cid, ROOT))
    assert set(rig.GESTURE_HANDS) == set(rig.GESTURES)
    for g in rig.GESTURES:
        for sd in ("right", "left"):
            pose = rig.make_pose(C, gesture=g, side=sd, t=.5, gt=.5)
            n = sum(1 for s_ in "RL" if pose["hand_kind"][s_] != "relax")
            assert n == rig.GESTURE_HANDS[g], (cid, g, sd, n)


FACE_GESTURES = ["facepalm", "chin", "hand-on-neck", "salute", "scratch-head", "point", "wave", "fist"]


@pytest.mark.parametrize("cid", BODIES)
def test_one_hand_gesture_uses_the_free_hand(cid):
    """`held: {left: phone}` + facepalm: the EMPTY hand makes the gesture, the phone stays in its hand at the side
    (the same as a single `held: phone`); never an item carried onto the face."""
    C = rig.build(characters.load_character(cid, ROOT))
    for g in FACE_GESTURES:
        for k in "RL":
            o = "L" if k == "R" else "R"
            for sd in ("right", "left"):
                pose = rig.make_pose(C, gesture=g, side=sd, held={k: "phone"}, t=.5, gt=.5)
                assert pose["held"] == {k: "phone"}, (cid, g, k, sd, pose["held"])
                assert pose["hand_kind"][k] == "grip" and pose["hand_kind"][o] != "relax", (cid, g, k, sd)
                J = rig.solve(C, pose)
                # the item hand hangs below the chest, the gesture hand does the gesture
                assert J["hand"][k][1] > J["C"][1], (cid, g, k, sd)


@pytest.mark.parametrize("cid", ["pappu", "mummy", "chanakya"])
def test_gestures_hide_items_like_the_single_form(cid):
    C = rig.build(characters.load_character(cid, ROOT))
    two = {"R": "bottle", "L": "phone"}
    for g in rig.HIDE_HELD:
        assert rig.make_pose(C, gesture=g, held=two, t=.5, gt=.5)["held"] == {}, (cid, g)
        assert rig.make_pose(C, gesture=g, held={"L": "phone"}, t=.5, gt=.5)["held"] == {}, (cid, g)
        assert rig.make_pose(C, gesture=g, item="bottle", t=.5, gt=.5)["held"] == {}, (cid, g)
        assert rig.held_hidden(g, two) and rig.held_hidden(g, "bottle")
    # both hands full + a one-hand gesture: the gesturing hand's item is not drawn, the other stays
    for g in FACE_GESTURES:
        pose = rig.make_pose(C, gesture=g, held=two, t=.5, gt=.5)
        assert len(pose["held"]) == 1, (cid, g, pose["held"])
        k = next(iter(pose["held"]))
        assert pose["hand_kind"]["R" if k == "L" else "L"] != "grip", (cid, g)
        assert rig.held_hidden(g, two)
    # texting shows the phone; the phone gesture takes the phone hand to the ear and keeps the bottle
    assert list(rig.make_pose(C, gesture="texting", held=two, t=.5)["held"].values()) == ["phone"]
    for sd in ("right", "left"):
        assert rig.make_pose(C, gesture="phone", side=sd, held=two, t=.5)["held"] == {"R": "bottle", "L": "phone-ear"}
        assert rig.make_pose(C, gesture="phone", side=sd, held={"L": "phone"}, t=.5)["held"] == {"L": "phone-ear"}
    assert not rig.held_hidden("phone", two) and not rig.held_hidden("facepalm", {"L": "phone"})
    # the mood's own gesture (none asked for) never hides an item: the arms stay down holding them
    pose = rig.make_pose(C, mood="happy", held=two, t=.5)
    assert pose["held"] == two and pose["gesture"] == "none"


def test_two_hand_item_in_a_hand_map_is_a_two_hand_carry():
    C = rig.build(characters.load_character("pappu", ROOT))
    for held in ({"L": "broom"}, {"R": "cricket-bat", "L": "phone"}):
        pose = rig.make_pose(C, held=held, t=.5)
        assert pose["two_hand"]["item"] in ("broom", "cricket-bat") and not pose["held"], held
    assert "phone" in rig.held_hidden("none", {"R": "cricket-bat", "L": "phone"})


def test_check_warns_about_hidden_held_items():
    cases = [({"held": {"right": "bottle", "left": "phone"}, "gesture": "namaste"}, "uses both hands"),
             ({"held": "bottle", "gesture": "clap"}, "uses both hands"),
             ({"held": {"right": "bottle", "left": "phone"}, "gesture": "facepalm"}, "needs a free hand"),
             ({"held": {"left": "broom"}}, "two-hand item"),
             ({"held": {"right": "cricket-bat", "left": "phone"}}, "carried in both hands"),
             ({"held": {"right": "bottle", "left": "phone"}, "gesture": "texting"}, "ONE item")]
    for e, want in cases:
        errs, warns = schema.check_episode(_ep([dict(who="pappu", **e)]))
        assert not errs and any(want in w for w in warns), (e, warns)
    for e in ({"held": {"left": "phone"}, "gesture": "facepalm"}, {"held": "phone", "gesture": "phone"},
              {"held": {"left": "phone"}, "gesture": "phone"}, {"held": {"left": "phone"}, "mood": "happy"}):
        errs, warns = schema.check_episode(_ep([dict(who="pappu", **e)]))
        assert not errs and not [w for w in warns if "drawn" in w or "two-hand" in w], (e, warns)


@pytest.mark.parametrize("cid", BODIES)
@pytest.mark.parametrize("item", ["broom", "cricket-bat", "plate"])
def test_two_hand_grips_are_exact(cid, item):
    C, pose, J = _figure(cid, item=item, gesture="hold")
    th = pose["two_hand"]
    assert th["item"] == item and not pose.get("held")
    for s_ in "RL":
        g = th["grips"][s_]
        assert math.dist(J["hand"][s_], g) < .5, (cid, item, s_, J["hand"][s_], g)
    assert any(n == item for n, _ in rig.anchors(C, J, pose)["held"])


def test_mouth_anchor_is_on_the_mouth():
    for cid in ("pappu", "chanakya"):
        C, pose, J = _figure(cid)
        (x, y), mw = items.mouth_anchor(C, J, pose)
        hx, hy = J["head"]
        assert hy < y < hy + C["head_ry"] and abs(x - hx) < C["head_rx"] * .4 and mw > 0


# ------------------------------------------------------------------ episode syntax
def _ep(cast, props=None, bg=None, fmt=2):
    s = {"id": "01_pappu", "speaker": "pappu", "dialogue": "Haan.", "location": "chai_tapri", "cast": cast}
    if props:
        s["props"] = props
    if bg:
        s["bg"] = bg
    return {"format": fmt, "id": "t", "title": "t", "genre": "comedy", "language": "hinglish",
            "characters": ["pappu"], "shots": [s]}


def test_schema_accepts_and_reads_names():
    e, w = schema.check_episode(_ep([{"who": "pappu", "held": {"right": "botle", "left": "phone"},
                                      "wear": ["hedphones", {"item": "watch", "hand": "right"}]}]), ROOT)
    assert not e
    assert any("read as 'bottle'" in x for x in w) and any("read as 'headphones'" in x for x in w)
    e, w = schema.check_episode(_ep([{"who": "pappu", "wear": ["spacesuit"], "held": "jhaadu"}]), ROOT)
    assert not e and any("unknown worn item 'spacesuit'" in x for x in w)
    assert not any("held" in x for x in w)                  # jhaadu is an alias of broom
    e, w = schema.check_episode(_ep([{"who": "pappu", "wear": ["cap"]}], fmt=1), ROOT)
    assert any("'wear' needs format 2" in x for x in e)


def test_resolve_episode_normalises_hands_wear_and_surface_props():
    ep = _ep([{"who": "pappu", "held": {"right": "botle", "left": "mobile"}, "wear": ["specs", "nothing"]}],
             props=[{"name": "matka", "surface": "stall", "at": -.5}, {"name": "matka", "x": 600, "y": 1000}])
    ep["shots"].append(dict(ep["shots"][0], cast=[{"who": "pappu", "held": {"item": "plate", "hand": "left"}}]))
    items.resolve_episode(ep)
    c = ep["shots"][0]["cast"][0]
    assert "held" not in c and c["_held_sides"] == {"R": "bottle", "L": "phone"}
    assert c["_worn"] == [("glasses", {})]
    assert ep["shots"][0]["props"] == [{"name": "matka", "x": 600, "y": 1000}]
    assert ep["shots"][0]["bg"]["place"] == [{"surface": "stall", "at": -.5, "item": "matka"}]
    assert ep["shots"][1]["cast"][0]["held"] == "plate"      # a two-hand item in one hand: carried in both


def test_place_list_and_surface():
    w = []
    pl = locations.place_list([{"item": "matak", "surface": "table", "at": .5}, {"item": "zzzz"}, "cup",
                               {"item": "cup", True: "desk"}], w)
    assert [p["item"] for p in pl] == ["matka", "cup", "cup"] and pl[0]["on"] == "table" and pl[2]["on"] == "desk"
    assert any("read as 'matka'" in x for x in w) and any("unknown item 'zzzz'" in x for x in w)
    p = {"piece": "stall", "x": 100, "y": 800, "w": 200, "h": 400, "prm": {}}
    assert pieces.surface_y(p) == 400 + 400 * .55
    assert pieces.surface_y(dict(p, piece="table")) == 400


def test_placed_item_stands_on_its_line():
    for item in ("matka", "cup", "plate", "book", "cap"):
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 200)
        c = cairo.Context(s)
        items.draw_placed(c, item, 100, 150)
        s.flush()
        a = np.ndarray((200, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :200, 3]
        rows = np.nonzero(a.max(axis=1))[0]
        assert rows.size and 148 <= rows.max() <= 152, (item, rows.max())


def test_episode_with_items_renders(tmp_path):
    import yaml
    from engine import render
    ep = _ep([{"who": "pappu", "held": {"right": "bottle", "left": "phone"}, "wear": ["headphones", "watch"]}],
             props=[{"name": "matka", "surface": "stall", "at": -.7}])
    p = tmp_path / "e.yaml"
    p.write_text(yaml.safe_dump(ep), encoding="utf-8")
    R = render.prepare(p)
    d = render.preview_lengths(R)[0]
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, 360, 640)
    tel = {}
    render.draw_full_frame(s, R, 0, d * .5, d, .3, 0, tel)
    st = R["shots"][0]["cast"][0]
    assert st["_held_sides"] == {"R": "bottle", "L": "phone"}


# ------------------------------------------------------------------ pack import
def test_pack_import_items(real_root):
    from test_pack_v3 import codes, episodes, mini
    from app.api import pack_v3
    reel = ("locations: [chai_tapri]\nlines:\n"
            "  - {speaker: pappu, text: \"Bhai ek chai dena.\", emotion: happy, with: [bunty],"
            " held: {right: botle, left: mobile}, wear: [hedphones, {item: cap, color: \"1f6fd1\"}],"
            " props: [{name: matka, surface: stall, at: -0.6}]}\n"
            "  - {speaker: bunty, text: \"Abhi laya, ruk ja zara.\", emotion: smug, held: jhaadu, wear: [spacesuit]}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok", rep["items"]
    ep = episodes(rep)["hinglish"]
    cast = [c for s in ep["shots"] for c in s.get("cast") or []]
    pap = next(c for c in cast if c["who"] == "pappu" and c.get("wear"))
    assert pap["held"] == {"right": "bottle", "left": "phone"}
    assert pap["wear"] == ["headphones", {"item": "cap", "color": "1f6fd1"}]
    assert any(c.get("held") == "broom" for c in cast if c["who"] == "bunty")
    props = [p for s in ep["shots"] for p in s.get("props") or []]
    assert {"name": "matka", "surface": "stall", "at": -0.6} in props
    assert "R03" in codes(rep, "W")                          # spacesuit dropped
    e, _w = schema.check_episode(ep, real_root)
    assert not e


# ------------------------------------------------------------------ throwing / giving with one item per hand
def _prep(tmp_path, ep):
    import yaml
    from engine import render
    p = tmp_path / "e.yaml"
    p.write_text(yaml.safe_dump(ep), encoding="utf-8")
    R = render.prepare(p)
    return R, render.preview_lengths(R)


def _state(R, si, t, d, who):
    from engine import extras
    inf = extras.probe(R, si, t, d)
    st = next(s for s in inf["cast"] if s.get("who") == who)
    A = extras.anchors(inf["cast"], inf.get("dyn", cairo.Matrix()))[who]
    return st, A


@pytest.mark.parametrize("body,left_after,right_after", [
    ({"item": "bottle", "from": "pappu"}, "phone", None),                   # the hand holding the bottle
    ({"item": "phone", "from": {"who": "pappu", "hand": "left"}}, None, "bottle"),
    ({"item": "botle", "from": "pappu", "hand": "right"}, "phone", None),    # a typo still finds the hand
])
def test_throw_from_a_hand_map_empties_that_hand_once(tmp_path, body, left_after, right_after):
    from engine import extras
    ep = _ep([{"who": "pappu", "held": {"right": "bottle", "left": "phone"}, "position": "center"}])
    ep["shots"][0].update(size="full", min_seconds=2.0,
                          physics={"bodies": [dict(body, at="0.3s", v=[720, -820], release=True)]})
    R, ds = _prep(tmp_path, ep)
    d = ds[0]
    st, _ = _state(R, 0, .1, d, "pappu")
    assert st["held_sides"] == {"R": "bottle", "L": "phone"} and not st.get("held_item")
    want = {k: v for k, v in (("R", right_after), ("L", left_after)) if v}
    for t in (.6, 1.2):
        st, A = _state(R, 0, t, d, "pappu")
        assert st.get("held_sides", {}) == want and not st.get("held_item")     # no second copy in the hand
        assert sorted(n for n, _ in A["held"]) == sorted(want.values())
    # the body leaves from the throwing hand
    _, A = _state(R, 0, .3 - 1e-3, d, "pappu")
    side = "L" if body["item"] == "phone" else "R"
    hb = A["hands"][0 if side == "R" else 1]
    bk = extras.physics_bake(R, 0, d)
    f0 = int(round(.3 * bk["fps"]))
    x, y = bk["frames"][f0 + 1][0][:2]
    hx, hy = (hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2
    assert math.hypot(x - hx, y - hy) < 60, ((x, y), (hx, hy))


def test_single_held_throw_is_unchanged():
    assert contact._let_go("bottle", {}, "phone", None) == (None, {})
    assert contact._let_go(None, {"R": "cup", "L": "phone"}, "key", None) == (None, {"R": "cup", "L": "phone"})
    assert contact._let_go(None, {"R": "cup", "L": "phone"}, "key", "L") == (None, {"R": "cup"})
    assert contact._let_go(None, {"L": "phone"}, "key", None) == (None, {})
    assert physics.hand_side(0) == "R" and physics.hand_side("left") == "L" and physics.hand_side(None) is None


def test_give_from_a_hand_map_moves_the_one_item(tmp_path):
    ep = _ep([{"who": "pappu", "held": {"right": "cup", "left": "phone"}, "position": "left"},
              {"who": "bunty", "held": {"left": "bottle"}, "position": "right"}])
    ep["characters"] = ["pappu", "bunty"]
    ep["shots"][0].update(size="full", min_seconds=2.4,
                          action=[{"give": {"from": "pappu", "to": "bunty", "item": "phone"}, "at": "0.3s"}])
    R, ds = _prep(tmp_path, ep)
    d = ds[0]
    a, _ = _state(R, 0, .1, d, "pappu")
    assert a["held_sides"] == {"R": "cup", "L": "phone"} and not a.get("held_item")
    for t in (.7, 1.0):                    # during: the phone is drawn by the hand-off, not also in the hand map
        a, _ = _state(R, 0, t, d, "pappu")
        assert a["held_sides"] == {"R": "cup"} and a.get("held_item") != "phone"
    a, A = _state(R, 0, d - .05, d, "pappu")
    b, B = _state(R, 0, d - .05, d, "bunty")
    assert a["held_sides"] == {"R": "cup"} and not a.get("held_item")
    assert b["held_sides"] == {"L": "bottle", "R": "phone"} and not b.get("held_item")
    assert sorted(n for n, _ in A["held"]) == ["cup"] and sorted(n for n, _ in B["held"]) == ["bottle", "phone"]


# ------------------------------------------------------------------ the headphones band turns with the head
def _band_px(turn, pass_, view="front"):
    env = shapes.Env({"rx": 40.0, "ry": 40.0}, "rx", turn=turn, pass_=pass_, view=view, lw=2.0)

    def fn(c):
        c.translate(110, 120)
        shapes.draw(c, [{"band": [{"rx": 1.02}, {"ry": -.05}, {"ry": -1.0, "rx": -.1}], "stroke": "ink",
                         "width_u": .2}], env)
    return _px(fn)[..., :3].min(axis=2) < 128


def test_band_near_half_only_in_front_of_a_turned_head():
    full = _band_px(0.0, "near")
    assert full.any() and not _band_px(0.0, "far").any()
    cols = np.nonzero(full.any(axis=0))[0]
    assert cols.min() < 110 - 30 and cols.max() > 110 + 30            # ear to ear face-on
    for turn in (.6, .9, 1.2):
        near = _band_px(turn, "near")
        cols = np.nonzero(near.any(axis=0))[0]
        assert cols.size and cols.max() <= 110 + 6, (turn, cols.max())   # turned right: near half on the left
        assert _band_px(turn, "far").sum() > near.sum()                  # the whole band goes behind the head
        near_l = _band_px(-turn, "near")
        assert np.nonzero(near_l.any(axis=0))[0].min() >= 110 - 6
    back = _band_px(.6, "near", view="back")                            # from behind: the whole band, near pass
    cols = np.nonzero(back.any(axis=0))[0]
    assert cols.min() < 110 - 20 and cols.max() > 110 + 20 and not _band_px(.6, "far", view="back").any()


@pytest.mark.parametrize("cid", ["pappu", "riya", "principal", "chintu", "chanakya"])
@pytest.mark.parametrize("ht", [.6, -.6, .9])
def test_headphones_never_cross_the_far_eye(cid, ht):
    C = rig.build(characters.load_character(cid, ROOT))
    k = 600 / rig.figure_height(C)
    out = {}
    for worn in ([], [("headphones", {})]):
        pose = rig.make_pose(C, f=max(-1, min(1, ht)), ht=ht, worn=worn)
        J = rig.solve(C, pose)

        def fn(c, pose=pose, J=J):
            c.translate(200, 640); c.scale(k, k)
            rig.draw(c, C, J, pose, flat.ink_width(k), None)
        out[bool(worn)] = (_px(fn, 400, 660), pose, J)
    diff = np.abs(out[True][0].astype(int) - out[False][0].astype(int)).sum(axis=2) > 30
    _, pose, J = out[False]
    eyes = rig.eye_points(C, J, pose)
    assert eyes
    far = max(eyes, key=lambda q: q["c"][0] * (1 if ht > 0 else -1))    # the eye towards the face's side
    ex, ey = 200 + far["c"][0] * k, 640 + far["c"][1] * k
    r = max(3, int(C["head_rx"] * .12 * k))
    box = diff[int(ey) - r:int(ey) + r, int(ex) - r:int(ex) + r]
    assert not box.any(), (cid, ht)


def test_hd_glasses_keep_their_size_in_profile():
    C = rig.build(characters.load_character("chanakya", ROOT))
    for ht in (0.0, .9, 1.2):
        pose = rig.make_pose(C, f=min(1, ht), ht=ht, worn=[("sunglasses", {})])
        J = rig.solve(C, pose)
        c = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 4, 4))
        vs, _u, each = items._face_frame(c, C, J, pose)
        assert abs(vs["er"] - C["head_rx"] * .23) < 1e-9                # the face-on eye, not a shrunk one
        assert all(.3 <= e[3] <= 1.05 for e in each), (ht, each)        # the turn narrows each lens


def test_lollipop_stick_has_an_outline():
    sh = items.get("lollipop")["draw"]["shapes"]
    assert sh[0].get("stroke") == "ink" and sh[0]["line"] == sh[1]["line"]


def test_pack_import_reads_item_typos_like_the_engine(real_root):
    from test_pack_v3 import episodes, mini
    from app.api import pack_v3
    reel = ("locations: [chai_tapri]\nlines:\n"
            "  - {speaker: pappu, text: \"Bhai ek chai dena.\", emotion: happy,"
            " held: {right: tifinn, left: bottel}, wear: [hedfones, spacesuit]}\n"
            "  - {speaker: pappu, text: \"Abhi laya, ruk ja.\", emotion: smug, held: {left: lolipop},"
            " wear: [bottle]}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok", rep["items"]
    msgs = [i["msg"] for i in rep["items"]]
    ep = episodes(rep)["hinglish"]
    cast = [c for s in ep["shots"] for c in s.get("cast") or [] if c["who"] == "pappu"]
    assert any(c.get("held") == {"right": "tiffin", "left": "bottle"} for c in cast)
    assert any(c.get("wear") == ["headphones"] for c in cast)
    assert items.resolve("bottel")[0] == "bottle" and items.resolve("hedfones")[0] == "headphones"
    assert any("'lollipop' is a worn item" in m and "wear: [lollipop]" in m for m in msgs), msgs
    assert any("'bottle' is a held item" in m for m in msgs), msgs
    assert any("worn item 'spacesuit'" in m and "worn items:" in m for m in msgs), msgs
