"""Engine v2 G2 (S4): full-body rig gates.

* feet on the ground line +-1 px (pixels: the lowest drawn row of a figure rendered alone);
* face-height ratio = height ratio +-5 % (heights from characters/*.yaml);
* no floating hands: bones keep their length and every hand is part of the body's pixel blob;
* planted feet never slide or lift under acting motion; ground shadows are a floor layer;
* staging keeps one scale per row, so real heights show on screen.
"""
import math
from pathlib import Path

import cairo
import numpy as np
import pytest
import yaml

from engine import rig, flat, render, shots, stage2, rig_gate, metrics
from engine import direction_check as dc
from engine.characters import load_character

ROOT = Path(__file__).resolve().parent.parent
PERMANENT = ["bunty", "pappu", "sir", "principal", "riya", "mummy", "narrator", "dadi", "chintu", "arjun", "tommy",
             "chudail"]
HUMANS = [c for c in PERMANENT if c not in ("tommy", "chudail")]
RIG_SAMPLE = "samples/v2_rig.yaml"
SHOWCASE = "samples/v2_showcase.yaml"
LEGACY = ["episodes/part1.yaml", "samples/horror_sample.yaml", "samples/motivational_sample.yaml"]

_C = {}


def C_of(cid):
    if cid not in _C:
        _C[cid] = rig.build(load_character(cid))
    return _C[cid]


def render_alpha(C, k=1.95, W=760, H=1500, ground=1400.0, x=380.0, nomarks=True, **pose_kw):
    """Draw one figure alone (no shadow) -> (alpha uint8 (H, W), pose, J, ground px, x px, k)."""
    s = cairo.ImageSurface(cairo.FORMAT_A8, W, H)
    c = cairo.Context(s)
    c.translate(x, ground); c.scale(k, k)
    pose = rig.make_pose(C, **pose_kw)
    if nomarks:
        pose["expr"] = dict(pose["expr"], marks=())      # comic marks float on purpose
    J = rig.solve(C, pose) if C["kind"] == "human" else None
    rig.draw(c, C, J, pose, flat.ink_width(k), flat.light_vec("upper-left"), None, shadow=None)
    s.flush()
    st = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_A8, W)
    return np.ndarray((H, st), np.uint8, s.get_data())[:, :W].copy(), pose, J


def lowest_edge(a, x0=0, x1=None):
    rows = np.flatnonzero((a[:, x0:x1] > 127).any(axis=1))
    return float(rows.max() + 1)


# ------------------------------------------------------------------ feet on the ground line
@pytest.mark.parametrize("cid", [c for c in PERMANENT if c != "chudail"])
def test_feet_on_ground_line_pixels(cid):
    """The figure's lowest drawn pixel row ends exactly on the ground line (+-1 px) in every facing, acting mood
    (shake, laugh bounce, angry lean, cower crouch), at a close-up and a background scale."""
    C = C_of(cid)
    worst = 0.0
    for k in (1.95, .7):
        for f in (0.0, .45, .95, -.45):
            for mood in ("idle", "laugh", "scared", "angry", "shocked", "sad"):
                for t in (0.0, .13, .29, .51):
                    a, _, _ = render_alpha(C, k=k, f=f, mood=mood, t=t)
                    worst = max(worst, abs(lowest_edge(a) - 1400.0))
    assert worst <= 1.0, f"{cid}: sole {worst:.1f} px off the ground line"


@pytest.mark.parametrize("cid", HUMANS)
def test_each_foot_touches_ground(cid):
    """Per foot (columns around each ankle), with a wide stance, a crouch and a weight shift."""
    C = C_of(cid)
    k, x = 1.95, 380.0
    for kw in (dict(f=.0), dict(f=.0, crouch=.8), dict(f=.5, weight=1.0), dict(f=-.5, weight=-1.0, stance=1.6)):
        a, pose, J = render_alpha(C, k=k, x=x, **kw)
        for s_ in "RL":
            ax = x + J["ankle"][s_][0] * k
            y = lowest_edge(a, int(ax - 12), int(ax + 12))
            assert abs(y - 1400.0) <= 1.0, (cid, kw, s_, y)
            assert abs(rig.sole_y(C, J, s_)) < 1e-6


def test_lifted_foot_and_airborne_flag():
    C = C_of("bunty")
    pose = rig.make_pose(C, lift={"R": 40})
    J = rig.solve(C, pose)
    assert rig.sole_y(C, J, "R") == pytest.approx(-40, abs=1e-6)
    assert rig.sole_y(C, J, "L") == pytest.approx(0, abs=1e-6)
    r = rig.rig_record(C, J, pose)
    assert r["air"] is False
    pose = rig.make_pose(C, lift={"R": 30, "L": 30})
    r = rig.rig_record(C, rig.solve(C, pose), pose)
    assert r["air"] is True


def test_shake_moves_hips_not_feet():
    """Scared shake jitters the pelvis; the planted feet never slide (skill §8: feet must not slide)."""
    C = C_of("pappu")
    ankles, pelvis = set(), set()
    for i in range(12):
        pose = rig.make_pose(C, mood="scared", t=i / 30)
        J = rig.solve(C, pose)
        ankles.add(tuple(round(J["ankle"][s][0], 6) for s in "RL"))
        pelvis.add(round(J["P"][0], 3))
    assert len(ankles) == 1
    assert len(pelvis) > 3


def test_bounce_and_crouch_bend_the_knees():
    C = C_of("bunty")
    p0 = rig.make_pose(C, mood="idle", t=0.0)
    p1 = rig.make_pose(C, mood="idle", t=0.0, crouch=.8)
    J0, J1 = rig.solve(C, p0), rig.solve(C, p1)
    assert J1["head"][1] > J0["head"][1] + 20                    # head lower
    assert J1["ankle"]["R"][1] == pytest.approx(J0["ankle"]["R"][1])   # feet planted
    assert J1["err"] == 0.0
    # a laugh bounce is a knee dip, never a hop off the floor
    for i in range(20):
        p = rig.make_pose(C, mood="laugh", t=i / 30)
        J = rig.solve(C, p)
        assert max(abs(rig.sole_y(C, J, s)) for s in "RL") < 1e-6
        assert J["err"] == 0.0


def test_pelvis_drops_instead_of_stretching_legs():
    """Feet set far apart (a wide stance target): the hips come down so both ankles land on their targets."""
    C = C_of("sir")
    pose = rig.make_pose(C, feet={"R": (-150, -C["ankle_h"]), "L": (150, -C["ankle_h"])}, bob=30)
    J = rig.solve(C, pose)
    assert J["err"] < 1e-6
    for s_ in "RL":
        assert rig.dist(J["hip"][s_], J["knee"][s_]) == pytest.approx(C["thigh"], abs=1e-6)
        assert rig.dist(J["knee"][s_], J["ankle"][s_]) == pytest.approx(C["shin"], abs=1e-6)


# ------------------------------------------------------------------ heights from character data
@pytest.mark.parametrize("cid", HUMANS)
def test_head_centre_height_from_yaml(cid):
    C = C_of(cid)
    assert rig.head_centre_height(C) == pytest.approx(C["height"] * rig.HEAD_CENTRE_REF, rel=1e-9)
    # the solved rest pose puts the head there (breathing moves it by at most a few tenths of a percent)
    pose = rig.make_pose(C, mood="idle", gesture="none", t=0.0)
    J = rig.solve(C, pose)
    assert -J["head"][1] / rig.HEAD_CENTRE_REF / C["height"] == pytest.approx(1.0, abs=.02)


def test_face_height_ratio_on_one_ground():
    """Two figures at one scale on one ground line: the solved head-centre height above the ground (where the head
    is drawn) has the ratio of their YAML heights (+-5 %), the kid included."""
    ref = C_of("arjun")
    for cid in ("chintu", "dadi", "mummy", "riya", "narrator"):
        C = C_of(cid)
        hs = []
        for c_ in (ref, C):
            pose = rig.make_pose(c_, mood="idle", gesture="none", t=0.0)
            J = rig.solve(c_, pose)
            hs.append(-J["head"][1])
        assert (hs[1] / hs[0]) / (C["height"] / ref["height"]) == pytest.approx(1.0, abs=.05), cid


# ------------------------------------------------------------------ hands attached
def _hands_in_main_blob(a, J, k, x, ground):
    lab, sizes = metrics.label(a > 127)
    main = max(sizes, key=sizes.get)
    out = []
    for s_ in "RL":
        hx, hy = x + J["hand"][s_][0] * k, ground + J["hand"][s_][1] * k
        xi, yi = int(round(hx)), int(round(hy))
        out.append(bool((lab[yi - 3:yi + 4, xi - 3:xi + 4] == main).any()))
    return out


@pytest.mark.parametrize("cid", HUMANS)
def test_no_floating_hands_any_gesture(cid):
    """Every gesture, facing and held item: bones keep their lengths and each hand is part of the body's blob."""
    C = C_of(cid)
    k, x, g = 1.2, 380.0, 1400.0
    for gesture in rig.GESTURES:
        for f in (0.0, .5, .95, -.5):
            for item in (None, "tiffin"):
                a, pose, J = render_alpha(C, k=k, x=x, ground=g, f=f, gesture=gesture, t=.2, item=item)
                rec = rig.rig_record(C, J, pose)
                for i, s_ in enumerate("RL"):
                    # G15: an arm reaching towards the camera (a held-out scroll, or an elbow swivelled through the
                    # camera axis between its two IK solutions) is foreshortened: the record reports the drawn
                    # factors, and a swivel only ever shortens a bone (never stretches it)
                    fs = (rec.get("arm_fs") or [1.0, 1.0])[i]
                    fu = (rec.get("arm_fs_u") or [1.0, 1.0])[i]
                    pfs = float((pose.get("arm_fs") or {}).get(s_, 1.0))
                    pfu = float((pose.get("arm_fs_u") or {}).get(s_, 1.0))
                    assert rig.dist(J["sh"][s_], J["elbow"][s_]) == pytest.approx(C["upper"] * fs * fu, abs=.05)   # factors rounded to 4 places
                    assert rig.dist(J["elbow"][s_], J["hand"][s_]) == pytest.approx(C["fore"] * fs, abs=.05)   # factors rounded to 4 places
                    assert rig.dist(J["elbow"][s_], J["hand"][s_]) <= C["fore"] * pfs + 1e-6
                    assert rig.dist(J["sh"][s_], J["elbow"][s_]) <= C["upper"] * pfs * pfu + 1e-6
                assert all(_hands_in_main_blob(a, J, k, x, g)), (cid, gesture, f, item)


def test_unreachable_reach_keeps_hand_on_arm():
    """A hand-off point far out of reach: the arm stretches towards it, the hand stays on the forearm."""
    C = C_of("pappu")
    k, x, g = 1.0, 380.0, 1400.0
    a, pose, J = render_alpha(C, k=k, x=x, ground=g, reach=(2000.0, -900.0, 1.0, "grip", "phone"))
    for s_ in "RL":
        # stretched out straight (a swivel at full reach shortens it by well under 1%)
        assert rig.dist(J["elbow"][s_], J["hand"][s_]) == pytest.approx(C["fore"], rel=1e-2)
        assert rig.dist(J["sh"][s_], J["elbow"][s_]) == pytest.approx(C["upper"], rel=1e-2)
    assert all(_hands_in_main_blob(a, J, k, x, g))


def test_held_item_never_vanishes():
    C = C_of("principal")
    # explicit `gesture: none` with something held: the hold pose keeps it
    st = {"C": C, "gesture": "none", "gesture_given": True, "held_item": "tiffin", "f": 0.0, "ht": 0.0,
          "mood": "idle", "side": "right", "t": 0.0, "look": None, "mouth": 0.0}
    kw = stage2._pose_kw(st)
    assert kw["gesture"] == "hold"
    pose = rig.make_pose(C, **kw)
    assert "tiffin" in pose["held"].values()
    # pointing while holding: the item moves to the free hand
    pose = rig.make_pose(C, gesture="point", item="tiffin")
    assert list(pose["held"].values()) == ["tiffin"]
    k_ = list(pose["held"])[0]
    assert pose["hand_kind"][k_] == "grip"


# ------------------------------------------------------------------ ground shadows
def test_shadow_is_a_floor_layer_under_feet():
    R = render.prepare(ROOT / RIG_SAMPLE)
    i = [s["id"] for s in R["shots"]].index("02_chintu")
    d = render.preview_lengths(R)[i]
    probe = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    c = cairo.Context(probe); c.scale(1.5, 1.5)
    rec = {"_scale": 1.5, "_size": (1080, 1920)}
    _, layers, _ = shots.build_scene(c, R, i, d / 2, d, 0.0, rec)
    kinds = [k for k, _, _ in layers]
    assert "shadow" in kinds and kinds.index("shadow") < kinds.index("char")
    fn = [f for k, _, f in layers if k == "shadow"][0]
    a = rig_gate._layer_alpha(fn, c.get_matrix(), 1080, 1920)
    for ch in rec["chars"]:
        g = int(ch["rig"]["ground"])
        xs = [int(p[0]) for p in ch["rig"]["j"]["ankle"]]
        assert a[g - 2:g + 3, min(xs) - 5:max(xs) + 6].max() > 0, ch["id"]        # contact shadow at the feet
    # the matte pass leaves shadows out (they belong to the floor, not to a character)
    legend = {}
    lab = shots.matte_frame(R, i, d / 2, d, 0.0, 270, 480, legend)
    assert not any(n.startswith("shadow:") for n in legend)
    assert lab.max() > 0


def test_shadow_opt_out():
    st = {"entry": {"shadow": False}, "floor": 780.0, "opacity": 1.0}
    assert stage2.shadow_for(st, {"type": "wide"}, 780.0) is None
    st = {"entry": {}, "floor": 780.0, "opacity": .5}
    assert stage2.shadow_for(st, {"type": "close-up"}, 780.0)[1] == pytest.approx(stage2.SHADOW[1] * .5)


# ------------------------------------------------------------------ staging: rows and the ground key
def _placed(R, shot_id):
    i = [s["id"] for s in R["shots"]].index(shot_id)
    shot = R["shots"][i]
    d = render.preview_lengths(R)[i]
    t = d / 2
    cast, _ = shots.resolve_cast(shot, shot, t, d, 0, R["rigs"], None, slot_fn=stage2.slot_v2)
    return stage2.place_cast(cast, shot, shot, R, t, d), shot


def test_explicit_ground_row():
    R = render.prepare(ROOT / RIG_SAMPLE)
    cast, _ = _placed(R, "02_chintu")
    ks = {round(st["k"], 6) for st in cast}
    assert len(ks) == 1                                   # one row, one scale
    assert all(st["root"][1] == pytest.approx(950.0) for st in cast)        # the kid too


def test_row_shrinks_together():
    """motivational 04 (two-shot) as format 2: the safe fit shrinks the narrator, and Arjun in the same slot row
    shrinks with him (before G2 only one of them shrank)."""
    ep = yaml.safe_load((ROOT / "samples/motivational_sample.yaml").read_text())
    ep["format"] = 2
    R = render.prepare(ep)
    cast, _ = _placed(R, "04_narrator")
    assert len({round(st["k"], 6) for st in cast}) == 1


# ------------------------------------------------------------------ gates on whole episodes
@pytest.mark.parametrize("path", [RIG_SAMPLE, SHOWCASE] + LEGACY)
def test_direction_checks_rig(path):
    ep = yaml.safe_load((ROOT / path).read_text())
    ep["format"] = 2                           # in memory only: legacy files stay format 1
    tel = dc.dry_telemetry(ep)
    ds = dc.direction_settings({})
    for chk in (dc.check_feet_on_ground, dc.check_limbs_attached):
        r = chk(tel, ds)
        assert r["status"] == "pass", (path, r["id"], r["detail"], r["items"][:3])
    r = dc.check_height_ratio(tel, ds)
    assert r["status"] in ("pass", "info"), (path, r["detail"], r["items"][:3])


def test_rig_sample_height_pairs_include_the_kid():
    tel = dc.dry_telemetry(yaml.safe_load((ROOT / RIG_SAMPLE).read_text()))
    worst, n, bad = rig_gate.height_ratio(tel)
    assert n > 100 and not bad and worst < .05
    kid = [fr for fr in tel["frames"] if any(ch["id"] == "chintu" for ch in fr["chars"])
           and sum(1 for ch in fr["chars"] if ch.get("rig")) >= 5]
    assert kid


def test_pixel_gate_on_rig_sample():
    rep = rig_gate.measure_episode(ROOT / RIG_SAMPLE, every=9)
    assert rep["feet"]["pass"] and rep["feet"]["contacts"] > 50 and rep["feet"]["max_dev_px"] <= 1.0
    assert rep["hands"]["pass"] and rep["hands"]["checked"] > 100
    assert rep["bones"]["pass"]
    assert rep["height_ratio"]["pass"] and rep["height_ratio"]["pairs"] > 20


def test_checker_catches_rig_faults():
    good = {"k": 2.0, "ground": 1500.0, "sole": [1500.0, 1500.3], "air": False, "head": [500.0, 700.0],
            "crown": 600.0, "j": {}, "bones": {}}

    def tel(*chars):
        return {"shots": [{"id": "a"}], "frames": [{"f": 0, "s": 0, "chars": list(chars)}]}
    ds = dc.direction_settings({})
    assert dc.check_feet_on_ground(tel({"id": "a", "rig": good, "height": 1.0}), ds)["status"] == "pass"
    sunk = dict(good, sole=[1504.0, 1500.0])
    assert dc.check_feet_on_ground(tel({"id": "a", "rig": sunk, "height": 1.0}), ds)["status"] == "fail"
    # bone length: a hand 20 px away from the end of its forearm
    j = {"shoulder": [[0, 0], [0, 0]], "elbow": [[0, 100], [0, 100]], "hand": [[0, 200], [0, 220]],
         "hip": [[0, 0], [0, 0]], "knee": [[0, 100], [0, 100]], "ankle": [[0, 200], [0, 200]]}
    bones = {"upper": 100.0, "fore": 100.0, "thigh": 100.0, "shin": 100.0}
    r = dc.check_limbs_attached(tel({"id": "a", "rig": dict(good, j=j, bones=bones)}), ds)
    assert r["status"] == "fail" and r["items"][0]["bone"] == "fore"
    # heights: same scale, the shorter character's face too high
    a = {"id": "a", "height": 1.0, "rig": dict(good, j={"x": 1}, head=[300.0, 300.0])}
    b = {"id": "b", "height": .66, "rig": dict(good, j={"x": 1}, head=[700.0, 1500.0 - 1200.0 * .75])}
    assert dc.check_height_ratio(tel(a, b), ds)["status"] == "fail"
    b["rig"]["head"] = [700.0, 1500.0 - 1200.0 * .66]
    assert dc.check_height_ratio(tel(a, b), ds)["status"] == "pass"


def test_components_label():
    m = np.zeros((10, 12), bool)
    m[1:3, 1:3] = True
    m[3, 3] = True                 # diagonal touch: same blob (8-connected)
    m[6:8, 6:9] = True
    lab, sizes = metrics.label(m)
    assert sorted(sizes.values()) == [5, 6]
    assert lab[1, 1] == lab[3, 3] != lab[6, 6]
    assert metrics.components(m) == [6, 5]
