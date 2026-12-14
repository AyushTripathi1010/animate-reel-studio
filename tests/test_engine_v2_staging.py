"""Engine v2 staging guards (G1 re-check): perspective-consistent layouts, feet on the floor, key-action hands in
the safe box, pointing draw order, and the sheet fixes (dog moods, ghost identity)."""
import itertools

import cairo
import numpy as np
import pytest
import yaml

from engine import ROOT, bg2, direction_check as dc, render, rig, shots, stage2, sheets
from engine.characters import load_character

SHOWCASE = "samples/v2_showcase.yaml"
EPISODES = [SHOWCASE, "episodes/part1.yaml", "samples/horror_sample.yaml", "samples/motivational_sample.yaml"]


def _ground(slot):
    x, y, s = slot[:3]
    return y + stage2.ref_head_height() * stage2.K0 * s


def _layouts():
    out = [(name, sl) for name, sl in stage2.LAYOUTS.items()]
    out += [(f"wide{n}", [(x, y, s, 0, 0) for x, y, s in row]) for n, row in stage2.WIDE.items()]
    return out


@pytest.mark.parametrize("name,slots", _layouts())
def test_layouts_obey_perspective(name, slots):
    """A larger slot is nearer the camera: it stands lower on screen and is never drawn behind a smaller one."""
    for a, b in itertools.permutations(slots, 2):
        if a[2] > b[2] + 1e-9:
            assert _ground(a) > _ground(b), (name, a, b)
            assert a[4] >= b[4], (name, a, b)


@pytest.fixture(scope="module")
def showcase():
    return render.prepare(ROOT / SHOWCASE)


def _placed(R, shot_id, t=None):
    i = [s["id"] for s in R["shots"]].index(shot_id)
    shot = R["shots"][i]
    d = render.preview_lengths(R)[i]
    t = d / 2 if t is None else t
    cast, _ = shots.resolve_cast(shot, shot, t, d, 0, R["rigs"], None, slot_fn=stage2.slot_v2)
    return stage2.place_cast(cast, shot, shot, R, t, d), shot


def test_group_at_home_stands_on_the_floor(showcase):
    cast, shot = _placed(showcase, "07_dadi")
    floor = stage2.stand_line(shot["background"])
    assert floor is not None
    for st in cast:
        assert st["root"][1] >= floor - .01, (st["who"], st["root"], floor)
        assert not st.get("floor_conflict"), st["who"]


def test_face_off_front_figure_is_larger(showcase):
    """The figure in front (z=1) is drawn at least as large per unit of height as the ones behind it."""
    cast, _ = _placed(showcase, "04_sir")
    by = {st["who"]: st for st in cast}
    assert by["bunty"]["z"] > by["sir"]["z"]
    assert by["bunty"]["k"] >= by["sir"]["k"] and by["bunty"]["k"] >= by["principal"]["k"]
    assert by["bunty"]["root"][1] > by["sir"]["root"][1]


@pytest.mark.parametrize("path", EPISODES)
def test_no_one_floats_in_format2(path):
    ep = yaml.safe_load((ROOT / path).read_text())
    ep["format"] = 2                         # in memory only: the files stay format 1
    tel = dc.dry_telemetry(ep)
    r = dc.check_feet_on_floor(tel, dc.direction_settings({}))
    assert r["status"] == "pass", (path, r["detail"], r["items"])


def test_floor_check_catches_floating():
    tel = {"shots": [{"id": "a"}], "frames": [{"f": i, "s": 0, "chars": [{"id": "x", "ground": 900.0,
                                                                         "floor": 1300.0}]} for i in range(10)]}
    r = dc.check_feet_on_floor(tel, dc.direction_settings({}))
    assert r["status"] == "fail" and r["items"][0]["max_px_above"] == 400.0
    assert dc.check_feet_on_floor({"shots": [], "frames": []}, {})["status"] == "not-checked"


def test_floor_opt_outs(showcase):
    cast, shot = _placed(showcase, "07_dadi")
    shot2 = dict(shot, cast=[dict(e, floor=False) if e["who"] == "tommy" else e for e in shot["cast"]])
    R = dict(showcase, shots=[shot2 if s is shot else s for s in showcase["shots"]])
    by = {st["who"]: st for st in _placed(R, "07_dadi")[0]}
    assert by["tommy"]["floor"] is None
    shot3 = dict(shot, bg={"floor": False})
    R = dict(showcase, shots=[shot3 if s is shot else s for s in showcase["shots"]])
    assert all(st["floor"] is None for st in _placed(R, "07_dadi")[0])


@pytest.mark.parametrize("name", ["classroom", "home"])
def test_stand_line_is_on_the_drawn_floor(name):
    """The stand line sits on the floor the location actually draws: pixels just below it are floor, not wall."""
    S = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    bg2.draw(cairo.Context(S), name, 1.0, 3.0, {"students": False}, None, None)
    a = np.frombuffer(S.get_data(), np.uint8).reshape(1280, S.get_stride() // 4, 4)[:, :720, 2::-1].astype(int)
    floor_hex = (bg2.CLASSROOM if name == "classroom" else bg2.HOME)["floor"]
    fc = np.array([int(floor_hex[i:i + 2], 16) for i in (0, 2, 4)])
    y = int(stage2.stand_line(name)) + 6
    row = a[y, 20:700]
    assert (np.abs(row - fc).max(-1) <= 30).mean() > .5, name


def test_key_action_hand_inside_safe_box(showcase):
    cast, shot = _placed(showcase, "09_narrator")
    st = cast[0]
    a = stage2.anchors_for(st)
    pose = rig.make_pose(st["C"], **stage2._pose_kw(st))
    zoom, dx, dy = stage2.max_zoom(shot, showcase["preset"], render.preview_lengths(showcase)[8])
    allowed = stage2.allowed_box(zoom, dx, dy)
    for i, s_ in enumerate("RL"):
        if pose["hand_kind"][s_] == "thumb":
            assert allowed[0] - 1 <= a["hands"][i][0] and a["hands"][i][2] <= allowed[2] + 1, a["hands"][i]
            break
    else:
        raise AssertionError("no thumbs-up hand")


def test_pointer_is_drawn_in_front_of_target(showcase):
    cast, _ = _placed(showcase, "05_riya")
    order = [st["who"] for st in stage2.draw_order(cast)]
    assert order.index("riya") > order.index("arjun"), order


def _dog_face(mood):
    C = rig.build(load_character("tommy"))
    S = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 400)
    rig.render(cairo.Context(S), C, 200, 380, 1.2, light=(-.6, -.8), f=.3, ht=.3, mood=mood, gesture="none",
               t=.4, look=None, blink=0.0)
    return np.frombuffer(S.get_data(), np.uint8).reshape(400, S.get_stride() // 4, 4)[:, :400, :3].astype(int)


def test_dog_moods_read():
    """Every sheet mood changes the dog's face clearly (mouth, ears, marks), not just the brows."""
    base = _dog_face("idle")
    for mood in ("angry", "scared", "shocked", "smug", "happy"):
        diff = (np.abs(_dog_face(mood) - base).max(-1) > 40).sum()
        assert diff > 900, (mood, diff)


def test_sheet_prints_no_default_gender_for_non_humans():
    C = rig.build(load_character("chudail"))
    assert C["gender"] == "female" and C["gender_given"]
    C = rig.build(load_character("tommy"))
    assert not C["gender_given"]


def test_dog_front_view_legs_symmetric():
    C = rig.build(load_character("tommy"))
    pose = rig.make_pose(C, f=0.0, ht=0.0, mood="idle", gesture="none", t=0.0)
    S = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 400)
    rig.render(cairo.Context(S), C, 200, 380, 1.0, light=(-.6, -.8), **{k: pose[k] for k in ("f", "ht")},
               mood="idle", gesture="none", t=0.0, look=None, blink=0.0)
    a = np.frombuffer(S.get_data(), np.uint8).reshape(400, S.get_stride() // 4, 4)[:, :400, 3]
    legs = a[340:370] > 0
    cols = np.where(legs.any(0))[0]
    assert abs((cols.min() + cols.max()) / 2 - 200) < 8, (cols.min(), cols.max())
