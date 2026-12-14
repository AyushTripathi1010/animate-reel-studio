"""Engine v2 S7 (G5) eyelines: pupils and head on the other face (vertical eyeline from the height difference),
heads turning before bodies, the 180-degree rule across the cuts of a scene, listeners looking at the speaker.
Proof episode: samples/v2_eyeline.yaml (a four-shot dialogue, then turns to a new speaker and on a look key).

Gates (engine/eyeline_gate.py):
- eyeline angle error <= 10 deg (telemetry: every aimed open eye; pixels: the drawn pupil in the layer alone)
- head leads body >= 2 frames on every body turn that comes with a head turn
- sides consistent across the cuts of a scene (and every look points to its target's side)
"""
import copy
import math
import random

import pytest

from engine import ROOT, bg2, direction_check as dc, eyeline, eyeline_gate as eg, render, rig, schema, walk_gate as wg
from engine.characters import load_character

SAMPLE = "samples/v2_eyeline.yaml"
TWO, OTS, REVERSE, LONE, THREE, KEYTURN = range(6)


@pytest.fixture(scope="module")
def tel():
    return dc.dry_telemetry(ROOT / SAMPLE)


@pytest.fixture(scope="module")
def R():
    return render.prepare(ROOT / SAMPLE)


def _frames(tel, si, who):
    return [(fr, ch) for fr in tel["frames"] if fr["s"] == si for ch in fr["chars"] if ch["id"] == who]


def _eye_mid(ch):
    cs = [e["c"] for e in ch["eye_pts"]]
    return sum(c[0] for c in cs) / len(cs), sum(c[1] for c in cs) / len(cs)


def test_sample_is_valid_format2():
    ep = schema.load_episode(ROOT / SAMPLE)
    assert ep["format"] == 2 and schema.episode_warnings(ep) == []


# ------------------------------------------------------------------ rig: aimed pupils
def test_aim_pupil_keeps_the_direction():
    for a, b in ((6, 9), (3, 8), (10, 4)):
        for k in range(36):
            u = (math.cos(k * math.pi / 18), math.sin(k * math.pi / 18))
            px, py = rig.aim_pupil(0.0, 0.0, a, b, u)
            assert abs(math.atan2(py, px) - math.atan2(u[1], u[0])) % (2 * math.pi) < 1e-9 or \
                abs(abs(math.atan2(py, px) - math.atan2(u[1], u[0])) - 2 * math.pi) < 1e-9
            assert (px / a) ** 2 + (py / b) ** 2 == pytest.approx(1.0)


@pytest.mark.parametrize("cid", ["bunty", "sir", "chintu", "mummy", "dadi", "chudail", "tommy"])
def test_pupils_point_exactly_at_the_look_point(cid):
    C = rig.build(load_character(cid, ROOT))
    rnd = random.Random(7)
    worst = 0.0
    for _ in range(60):
        f = rnd.uniform(-.6, .6)
        look = (rnd.uniform(-900, 900), rnd.uniform(-1200, 200))
        mood = rnd.choice(["idle", "angry", "scared", "shocked", "sad", "determined"])
        pose = rig.make_pose(C, f=f, ht=f * 1.5, mood=mood, look=look, t=rnd.uniform(0, 3), blink=0.0,
                             hp=rnd.uniform(-1, 1))
        J = rig.solve(C, pose) if C["kind"] == "human" else None
        for e in rig.eye_points(C, J, pose):
            if not e["aimed"]:
                continue
            vp = (e["p"][0] - e["c"][0], e["p"][1] - e["c"][1])
            vt = (look[0] - e["c"][0], look[1] - e["c"][1])
            worst = max(worst, eg._diff(eg._ang(vp), eg._ang(vt)))
    assert worst < .5, worst


def test_no_look_keeps_the_old_pupils():
    """look=None (model sheets, the camera) draws the pupils exactly as before S7."""
    C = rig.build(load_character("bunty", ROOT))
    pose = rig.make_pose(C, f=.3, mood="idle", blink=0.0)
    J = rig.solve(C, pose)
    vx, vy = rig._eye_target(C, J, pose)
    for q in rig.eye_state(C, J, pose):
        assert not q["aimed"]
        assert q["px"] == pytest.approx(q["ex"] + vx * max(0.0, q["erx"] - q["pr"] * .95))
        assert q["py"] == pytest.approx(q["ey"] + vy * max(0.0, q["ery2"] - q["pr"] * 1.15))


def test_head_pitch_lifts_the_features_and_the_chin():
    C = rig.build(load_character("chintu", ROOT))
    lo = rig.make_pose(C, f=.3, ht=.5, hp=0.0, blink=0.0, look=(400, -900))
    hi = rig.make_pose(C, f=.3, ht=.5, hp=.8, blink=0.0, look=(400, -900))
    Jl, Jh = rig.solve(C, lo), rig.solve(C, hi)
    assert Jh["head_rot"] < Jl["head_rot"]                     # facing right, looking up: chin up (counter-clockwise)
    el = rig.eye_points(C, Jl, lo)
    eh = rig.eye_points(C, Jh, hi)
    assert sum(e["c"][1] for e in eh) < sum(e["c"][1] for e in el)   # the eyes moved up the face


# ------------------------------------------------------------------ the proof episode
def test_eyeline_angle_within_10_degrees(tel):
    r = eg.eyeline(tel)
    assert r["n"] > 1500
    assert r["max"] <= eg.EYELINE_MAX, r["over"][:5]
    assert r["vertical"]["n"] > 500 and r["vertical"]["n_bad"] == 0, r["vertical"]["bad"]
    assert r["head"]["n"] > 300 and r["head"]["n_bad_yaw"] == 0 and r["head"]["n_bad_pitch"] == 0, r["head"]


def test_drawn_pupils_match_the_eyeline_in_pixels(R):
    durs = render.preview_lengths(R)
    errs, offs = [], []
    for si in (TWO, LONE, THREE, KEYTURN):
        n = int(round(durs[si] * 30))
        r = eg.pixel_eyeline(R, si, durs[si], range(2, n, 10))
        errs.append(r["max"])
        offs.append(r["max_off_px"])
        assert r["n"] >= 4
    assert max(errs) <= eg.EYELINE_MAX, errs
    assert max(offs) <= 1.5, offs                             # the drawn pupil is where the telemetry says


def test_short_kid_looks_up_and_mother_looks_down(tel):
    for fr, ch in _frames(tel, TWO, "chintu")[::10]:
        assert ch["look_who"] == "mummy" and ch["hp"] > .2
        assert all(e["p"][1] < e["c"][1] for e in ch["eye_pts"])          # pupils up
    for fr, ch in _frames(tel, TWO, "mummy")[::10]:
        assert ch["look_who"] == "chintu" and ch["hp"] < -.2
        assert all(e["p"][1] > e["c"][1] for e in ch["eye_pts"])          # pupils down


def test_lone_close_up_looks_off_screen_to_the_partners_side(tel):
    """04: Chintu alone in the frame looks right and up, where Mummy stands in the scene, not at the camera."""
    seq = _frames(tel, LONE, "chintu")
    assert seq
    for fr, ch in seq[::8]:
        assert ch["look_who"] == "mummy" and ch["look_virtual"]
        ex, ey = _eye_mid(ch)
        assert ch["look_pt"][0] > ex and ch["look_pt"][1] < ey
        for e in ch["eye_pts"]:
            assert e["p"][0] > e["c"][0] and e["p"][1] < e["c"][1]
    # 03: the reverse close-up of Mummy looks left and down to where Chintu stands (framed out, still in the world)
    for fr, ch in _frames(tel, REVERSE, "mummy")[::8]:
        assert ch["look_who"] == "chintu" and not ch["look_virtual"]
        ex, ey = _eye_mid(ch)
        assert ch["look_pt"][0] < ex and ch["look_pt"][1] > ey


def test_over_the_shoulder_subject_looks_at_the_foreground_in_the_world(tel):
    for fr, ch in _frames(tel, OTS, "chintu")[::10]:
        back = next(o for o in fr["chars"] if o["id"] == "mummy")
        assert back.get("back")
        ex, ey = _eye_mid(ch)
        assert ch["look_pt"][0] > ex                               # towards her side
        assert ch["look_pt"][1] < ey and ch["hp"] > 0              # up at the taller mother


def test_head_leads_body_by_at_least_two_frames(tel):
    r = eg.head_lead(tel)
    assert r["n"] >= 2                                             # the cut turn (05) and the look-key turn (06)
    assert r["min_lead"] >= eg.HEAD_LEAD_MIN, r["bad"]
    shots = {t["shot"] for t in r["turns"]}
    assert {THREE, KEYTURN} <= shots


def test_cut_turn_to_the_new_speaker(tel):
    """05: Mummy was looking at Chintu; Bunty speaks: her eyes switch to him CUT_TURN after the cut, her head turns
    at once and her body follows BODY_LEAD later."""
    seq = _frames(tel, THREE, "mummy")
    assert seq[0][1]["look_who"] == "chintu" and seq[0][1]["facing"] < 0
    sw = next(i for i, (fr, ch) in enumerate(seq) if ch["look_who"] == "bunty")
    assert abs(seq[sw][0]["t"] - eyeline.CUT_TURN) < 1 / 30 + 1e-6
    assert seq[-1][1]["facing"] > 0 and seq[-1][1]["ht"] > 0


def test_turning_feet_step_in_place_and_never_slide(tel):
    r = wg.foot_slide(tel)
    assert r["max_px"] <= wg.SLIDE_MAX, r["over"][:5]
    # Mummy's side-swapping turns lift each foot in turn (a step), then both stand planted again
    lifted = set()
    for si in (THREE, KEYTURN):
        for fr, ch in _frames(tel, si, "mummy"):
            g = ch["rig"]["ground"]
            for k, s in enumerate(ch["rig"]["sole"]):
                if s < g - 1.0:
                    lifted.add((si, k))
    assert {(THREE, 0), (THREE, 1), (KEYTURN, 0), (KEYTURN, 1)} <= lifted


def test_sides_kept_across_the_cuts(tel, R):
    r = eg.sides(tel)
    assert r["pairs_checked"] >= 4 and r["n_flips"] == 0, r["flips"]
    assert r["look_side"]["n"] > 800 and r["look_side"]["n_bad"] == 0, r["look_side"]["bad"]
    # 03 lists Mummy first; the 180-degree rule re-slots it so Chintu keeps the left
    assert R["eyeline"]["shots"][REVERSE]["perm"] == {0: 1, 1: 0}


def test_listeners_look_at_the_speaker(tel):
    r = eg.listener(tel)
    assert r["n"] > 400 and r["n_bad"] == 0, r["bad"]


def test_direction_check_item_passes(tel):
    item = dc.check_eyelines(tel, dc.direction_settings({}))
    assert item["status"] == "pass", item


# ------------------------------------------------------------------ the 180-degree rule on synthetic episodes
def _dialogue(cross=None, explicit=False):
    shots = [
        {"id": "01_sir", "speaker": "sir", "dialogue": "Homework kahan hai?", "background": "classroom",
         "size": "two-shot", "cast": [{"who": "bunty"}, {"who": "sir"}]},
        {"id": "02_bunty", "speaker": "bunty", "dialogue": "Sir, kha gaya.", "background": "classroom",
         "size": "close-up", "cast": [{"who": "bunty"}]},
        {"id": "03_sir", "speaker": "sir", "dialogue": "Kaun kha gaya?", "background": "classroom",
         "size": "two-shot", "cast": [{"who": "sir"}, {"who": "bunty"}]},
        {"id": "04_bunty", "speaker": "bunty", "dialogue": "Tommy, sir.", "background": "classroom",
         "size": "ots", "over": "sir", "focus": "bunty", "cast": [{"who": "sir"}, {"who": "bunty"}]},
    ]
    if explicit:
        shots[2]["cast"] = [{"who": "sir", "position": "left"}, {"who": "bunty", "position": "right"}]
    if cross is not None:
        shots[2]["cross"] = cross
    return {"format": 2, "id": "eyeline_t", "title": "t", "genre": "comedy", "language": "hinglish",
            "characters": ["sir", "bunty"], "captions": False, "shots": shots}


def _face_x(fr, who):
    ch = next(c for c in fr["chars"] if c["id"] == who)
    return _eye_mid(ch)[0] if ch.get("eye_pts") else (ch["face"][0] + ch["face"][2]) / 2


def test_reversed_cast_list_keeps_the_sides():
    tel = dc.dry_telemetry(_dialogue())
    r = eg.sides(tel)
    assert r["n_flips"] == 0 and r["look_side"]["n_bad"] == 0
    first = {fr["s"]: fr for fr in reversed(tel["frames"])}
    assert _face_x(first[0], "bunty") < _face_x(first[0], "sir")
    assert _face_x(first[2], "bunty") < _face_x(first[2], "sir")          # listed [sir, bunty], still Bunty left
    # the lone close-up of Bunty looks right, to Sir's side
    for fr in [f for f in tel["frames"] if f["s"] == 1][::10]:
        ch = fr["chars"][0]
        assert ch["look_who"] == "sir" and ch["look_virtual"] and ch["look_pt"][0] > _eye_mid(ch)[0]


def test_cross_true_lets_the_staging_swap_sides():
    tel = dc.dry_telemetry(_dialogue(cross=True))
    first = {fr["s"]: fr for fr in reversed(tel["frames"])}
    assert _face_x(first[2], "sir") < _face_x(first[2], "bunty")          # crossed on purpose
    r = eg.sides(tel)
    assert r["n_flips"] == 0 and r["look_side"]["n_bad"] == 0             # a crossing sets the new order


def test_explicit_positions_against_the_scene_warn_and_fail_the_check():
    ep = _dialogue(explicit=True)
    errs, warns = schema.check_episode(copy.deepcopy(ep))
    assert not errs and any("180-degree" in w for w in warns), warns
    tel = dc.dry_telemetry(ep)
    assert eg.sides(tel)["n_flips"] >= 1
    assert dc.check_eyelines(tel, dc.direction_settings({}))["status"] == "fail"
    ep["shots"][2]["cross"] = True
    assert not any("180-degree" in w for w in schema.check_episode(copy.deepcopy(ep))[1])


def test_cross_must_be_a_bool():
    ep = _dialogue(cross="yes")
    errs, _ = schema.check_episode(ep)
    assert any("cross must be true or false" in e for e in errs)


# ------------------------------------------------------------------ every v2 sample and format 1
@pytest.mark.parametrize("sample", ["samples/v2_walk.yaml", "samples/v2_sizes.yaml", "samples/v2_showcase.yaml",
                                    "samples/v2_rig.yaml"])
def test_every_v2_sample_passes_the_eyeline_gate(sample):
    rep = eg.measure(dc.dry_telemetry(ROOT / sample))
    assert rep["pass"], {k: v for k, v in rep["gates"].items() if not v}


def test_format1_has_no_scene_geography_and_is_not_checked():
    R = render.prepare(ROOT / "episodes" / "part1.yaml")
    assert "eyeline" not in R
    tel = {"frames": [{"f": 0, "s": 0, "t": 0.0, "chars": [{"id": "bunty", "face": [0, 0, 1, 1]}]}], "shots": []}
    assert dc.check_eyelines(tel, {})["status"] == "not-checked"


# ------------------------------------------------------------------ set pieces kept clear of faces (G5 review fix)
def _meets(a, b):
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def test_low_angle_close_up_keeps_the_ceiling_fan_off_the_face(tel):
    # the home's fan hangs at the wall/ceiling line, which a low-angle close-up puts right behind the face: before the
    # fix a blade ran into the corner of Mummy's mouth for the whole shot
    frs = [fr for fr in tel["frames"] if fr["s"] == REVERSE]
    assert frs
    for fr in frs:
        faces = [ch["face"] for ch in fr["chars"] if not ch.get("offscreen")]
        for pc in fr["set"]:
            if pc["kind"] == "fan" and not pc.get("hidden"):
                assert not any(_meets(pc["box"], f) for f in faces), (fr["f"], pc)
    fan1 = [pc for pc in frs[0]["set"] if pc["id"] == "fan1"][0]
    assert fan1.get("hidden") or fan1.get("cheat")         # it was in the way: the camera moved or dropped it


def test_set_pieces_left_alone_when_nothing_is_in_the_way(tel):
    # an eye-level wide keeps its fans where the set has them (no cheat)
    fr = [fr for fr in tel["frames"] if fr["s"] == THREE][0]
    fans = [pc for pc in fr["set"] if pc["kind"] == "fan"]
    assert len(fans) == 3 and all(not pc.get("hidden") and not pc.get("cheat") for pc in fans)


def test_small_floor_piece_never_shows_as_a_sliver(tel):
    # the lota beside the tulsi stool: either clear of every figure or left out (it showed as a grey blob between
    # the side table and Mummy's hem in the wides)
    for fr in tel["frames"]:
        for pc in fr.get("set", []):
            if pc["kind"] == "lota" and not pc.get("hidden"):
                for ch in fr["chars"]:
                    if ch.get("offscreen"):
                        continue
                    for b in [ch["face"], ch["body"]] + list(ch.get("hands") or []):
                        assert not _meets(pc["box"], b), (fr["f"], ch["id"])


def test_set_clear_direction_item_passes_and_fails_on_a_fan_in_a_face(tel):
    it = dc.check_set_clear(tel, dc.direction_settings({}))
    assert it["status"] == "pass", it["items"][:3]
    bad = copy.deepcopy(tel)
    fr = [fr for fr in bad["frames"] if fr["s"] == REVERSE][0]
    face = [ch for ch in fr["chars"] if not ch.get("offscreen")][0]["face"]
    fr["set"] = [{"id": "fan1", "kind": "fan", "avoid": "face", "pane": 0,
                  "box": [face[0] - 50, (face[1] + face[3]) / 2, face[0] + 40, (face[1] + face[3]) / 2 + 30]}]
    it = dc.check_set_clear(bad, dc.direction_settings({}))
    assert it["status"] == "fail" and it["items"][0]["piece"] == "fan1"


def test_clear_set_cheats_the_smallest_step_or_leaves_the_piece_out():
    from engine import framing
    cam = framing.Cam(bg="home", detail=None, vp=(0.0, 0.0, 720.0, 1280.0), keystone=None, cull=set(), fg={},
                      F=1.0, dolly=0.0, O=(0.0, 0.0), A=(0.0, 0.0), lam_w=1.0, shift_w=0.0, move=("static", 0, False),
                      punch=None, roll=0.0, rc=(360.0, 640.0), Q=(360.0, 640.0))
    fx, fy = bg2.FANS_X[1], bg2.FAN_Y["home"]

    def ms(face):
        return {"who": "x", "lam": 1.0, "dy": 0.0, "face": face, "body": face, "hands": [], "held": [],
                "root_x": 0.0, "ground": 0.0}
    # a small face just under the right blade tip: a short cheat to the left clears it
    framing.clear_set(cam, {0: ms((fx + 100, fy + 20, fx + 160, fy + 80))}, None, {}, 3.0)
    dx = cam.set_offs["fan1"]
    assert dx is not None and dx < 0 and abs(dx) <= 60
    assert cam.set_offs.get("fan0", 0.0) == 0.0 and "fan2" not in cam.set_offs
    # a face as wide as a close-up: no cheat within FAN_CHEAT clears it, the fan is left out
    framing.clear_set(cam, {0: ms((fx - 300, fy - 40, fx + 300, fy + 600))}, None, {}, 3.0)
    assert cam.set_offs["fan1"] is None and cam.set_why["fan1"] == "meets-face"


def test_left_out_pieces_are_not_drawn():
    import cairo
    import numpy as np

    def img(offs):
        s = cairo.ImageSurface(cairo.FORMAT_RGB24, 720, 1280)
        bg2.draw(cairo.Context(s), "home", 1.0, 3.0, {}, None, None, offs=offs)
        s.flush()
        return np.ndarray((1280, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :720, :3].copy()
    a = img(None)
    b = img({"set": {"fan1": None, "lota": None}})
    ys, xs = np.nonzero(np.abs(a.astype(int) - b.astype(int)).max(-1) > 0)
    fb = bg2.fan_box(bg2.FANS_X[1], bg2.FAN_Y["home"])
    lx, ly = bg2.LOTA_XY
    for x, y in zip(xs, ys):
        assert (fb[0] - 2 <= x <= fb[2] + 2 and y <= fb[3] + 2) or (abs(x - lx) <= 20 and ly - 28 <= y <= ly + 16)
    assert len(xs) > 500


def test_strip_overlay_stays_inside_the_thumbnail():
    import cairo
    import importlib.util
    spec = importlib.util.spec_from_file_location("frame_strip", ROOT / "tools" / "frame_strip.py")
    fs = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fs)
    tel_ = {"width": 1080, "height": 1920, "safe_box": [65, 269, 950, 1248],
            "frames": [{"chars": [{"face": [-1200, 1200, -350, 1900], "hands": [], "feet": [],
                                   "rig": {"j": {"pelvis": [[-800, 2500]], "chest": [[-800, 1900]]}, "ground": 3400,
                                           "sole": [], "head": [-700, 1500]}}], "objs": []}]}
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 200)
    c = cairo.Context(s)
    c.translate(200, 0)                                  # the thumbnail sits right of an empty margin
    fs._overlay(c, tel_, 0, 0.1)
    s.flush()
    import numpy as np
    a = np.ndarray((200, s.get_stride() // 4, 4), np.uint8, s.get_data())
    assert a[:, :200, 3].max() == 0                      # nothing drawn left of the thumbnail
    assert a[:, 200:, 3].max() > 0                       # the safe box is
