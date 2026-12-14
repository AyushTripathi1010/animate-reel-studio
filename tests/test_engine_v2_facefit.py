"""Engine v2 S7 (G5 fix) face fit and set-line tangents.

* The mouth never leaves the head: rig.face_fit limits the head pitch's feature shift, foreshortens a turned mouth
  (narrows it about its inner corner, slides it in a little) and squashes a mouth too tall for the jaw. Guarded in
  pixels over a grid of head pitch, head turn, talk level and mood for every shipped human (v2) character.
* A turned head's far brow stays inside the head and its skin-coloured halo never shows outside it.
* In a close shot no strong set line (cornice, dado, skirting) runs through a big face or along its chin / neck:
  framing.clear_lines cheats the set up or down (no feet in the frame), telemetry `set_lines`, direction item
  set_lines. A fan mostly hidden by a figure (a blade tip by a shoulder) is cheated or left out.
"""
import copy
import itertools

import cairo
import numpy as np
import pytest

from engine import ROOT, bg2, direction_check as dc, flat, framing, rig
from engine.characters import load_character

SAMPLE = "samples/v2_eyeline.yaml"
REVERSE = 2                       # 03_mummy: the low-angle close-up the G5 check failed on
HUMANS = ["bunty", "pappu", "sir", "principal", "riya", "mummy", "narrator", "dadi", "chintu", "arjun"]
SC = 2.5                          # px per rig unit for the pixel checks


@pytest.fixture(scope="module")
def tel():
    return dc.dry_telemetry(ROOT / SAMPLE)


def _a8(s):
    s.flush()
    return np.ndarray((s.get_height(), s.get_stride()), np.uint8, s.get_data())[:, :s.get_width()].copy()


def _face_pixels(C, pose, lw):
    """(head interior mask, mouth mask, J): the mouth exactly as _face draws it (its call recorded and replayed alone)
    and the inside of the head outline's ink, both on one canvas."""
    J = rig.solve(C, pose)
    rec = []
    orig = rig._mouth

    def spy(c, C_, pose_, x, y, w, lw_, v=1.0):
        rec.append((c.get_matrix(), (x, y, w, lw_, v)))
        return orig(c, C_, pose_, x, y, w, lw_, v)
    hx, hy = J["head"]
    N = int(C["head_ry"] * 2 * SC * 1.5)
    base = cairo.Matrix(SC, 0, 0, SC, N / 2 - hx * SC, N / 2 - hy * SC)
    s0 = cairo.ImageSurface(cairo.FORMAT_ARGB32, N, N)
    c0 = cairo.Context(s0)
    c0.set_matrix(base)
    c0.translate(hx, hy)
    c0.rotate(J["head_rot"])
    rig._mouth = spy
    try:
        rig._face(c0, C, J, pose, lw)
    finally:
        rig._mouth = orig
    assert len(rec) == 1
    M, (x, y, w, lw_, v) = rec[0]
    sh_ = cairo.ImageSurface(cairo.FORMAT_A8, N, N)
    ch = cairo.Context(sh_)
    ch.set_matrix(base)
    ch.translate(hx, hy)
    ch.rotate(J["head_rot"])
    rig.head_path_fn(ch, C)()
    ch.fill_preserve()
    ch.set_operator(cairo.OPERATOR_CLEAR)
    ch.set_line_width(lw)
    ch.stroke()
    sm = cairo.ImageSurface(cairo.FORMAT_A8, N, N)
    cm = cairo.Context(sm)
    cm.set_matrix(M)
    orig(cm, C, pose, x, y, w, lw_, v)
    return _a8(sh_) > 128, _a8(sm) > 128, J


@pytest.mark.parametrize("cid", HUMANS)
def test_mouth_stays_inside_the_head(cid):
    """Every talk level, mood, head pitch in [-1, 1] and head turn in [-0.6, 0.6]: no pixel of the drawn mouth (with
    its ink) leaves the inside of the head outline's ink. Thick ink (a small figure in a wide, k = .6) is the
    hardest case."""
    C = rig.build(load_character(cid, ROOT))
    assert C["kind"] == "human"
    lw = flat.ink_width(.6)
    bad = []
    for ht, hp, mood, talk in itertools.product((-.6, -.3, 0.0, .3, .6), (-1.0, -.5, 0.0, .5, 1.0), list(rig.EXPR),
                                                (0.0, .5, 1.0)):
        pose = rig.make_pose(C, f=ht, ht=ht, mood=mood, hp=hp, talk=talk, blink=0.0)
        inside, mouth, _ = _face_pixels(C, pose, lw)
        n = int((mouth & ~inside).sum())
        if n:
            bad.append((n, ht, hp, mood, talk))
    assert not bad, sorted(bad, reverse=True)[:5]


def test_the_g5_close_up_mouth_is_inside_mummys_jaw():
    # G5 check: 03_mummy, low-angle close-up, Mummy turned (ht -0.5) and looking down at Chintu (hp clamped at -1):
    # the open mouth hung past her chin over the wall
    C = rig.build(load_character("mummy", ROOT))
    for talk in (0.0, .4, 1.0):
        pose = rig.make_pose(C, f=-.5, ht=-.5, mood="determined", hp=-1.0, talk=talk, blink=0.0)
        inside, mouth, _ = _face_pixels(C, pose, flat.ink_width(3.0))
        assert mouth.sum() > 50 and not (mouth & ~inside).any()


def test_face_fit_prefers_the_level_mouth_and_never_overshoots_the_pitch():
    C = rig.build(load_character("mummy", ROOT))
    for ht in (-.6, -.3, 0.0, .3, .6):
        for hp in (-1.0, -.5, 0.0, .5, 1.0):
            pose = rig.make_pose(C, f=ht, ht=ht, mood="idle", hp=hp, blink=0.0)
            J = rig.solve(C, pose)
            r = rig.face_fit(C, J, pose)
            req = -hp * C["head_ry"] * rig.PITCH_SHIFT
            assert abs(r["sh"]) <= abs(req) + 1e-6 and r["sh"] * req >= 0     # never more, never the other way
            assert rig.FIT_QMIN - 1e-9 <= r["q"] <= 1.0 and rig.FIT_VMIN - 1e-9 <= r["mv"] <= 1.0
            mx0 = rig.mouth_place(C, J)[0]
            assert abs(r["mx"]) <= abs(mx0) + 1e-6 and r["mx"] * mx0 >= 0     # in towards the centre, never past
    # a frontal head looking down keeps (most of) the feature shift: the pitch still reads
    pose = rig.make_pose(C, f=0.0, ht=0.0, mood="idle", hp=-1.0, blink=0.0)
    r = rig.face_fit(C, rig.solve(C, pose), pose)
    assert r["sh"] > .6 * C["head_ry"] * rig.PITCH_SHIFT and r["q"] == 1.0


def test_face_fit_is_continuous_through_a_head_turn():
    # a head turning (one frame = .02 of turn at most) never makes the mouth jump
    C = rig.build(load_character("chintu", ROOT))
    prev = None
    for k in range(-60, 61):
        ht = k * .01
        pose = rig.make_pose(C, f=ht, ht=ht, mood="angry", hp=-.8, talk=.5, blink=0.0)
        r = rig.face_fit(C, rig.solve(C, pose), pose)
        if prev is not None:
            assert abs(r["mx"] - prev["mx"]) < 3.0 and abs(r["sh"] - prev["sh"]) < 2.5, (ht, r, prev)
        prev = r


def test_the_mouth_shape_and_outline_agree_with_the_drawing():
    # mouth_outline (the fit's model) covers what _mouth draws: every drawn mouth pixel lies within the outline's
    # bounds grown by the ink
    C = rig.build(load_character("bunty", ROOT))
    lw = 3.0
    for mood, talk in itertools.product(list(rig.EXPR), (0.0, .3, .7, 1.0)):
        pose = rig.make_pose(C, mood=mood, talk=talk, blink=0.0, t=.37)
        s = cairo.ImageSurface(cairo.FORMAT_A8, 400, 300)
        c = cairo.Context(s)
        c.translate(200, 150)
        c.scale(SC, SC)
        rig._mouth(c, C, pose, 0.0, 0.0, 1.0, lw)
        m = _a8(s) > 64
        pts = np.array(rig.mouth_outline(C, pose, 0.0, 0.0, 1.0, talk))
        ys, xs = np.nonzero(m)
        assert len(xs), mood
        ux, uy = (xs + .5 - 200) / SC, (ys + .5 - 150) / SC
        g = lw / 2 + 1.5
        assert ux.min() >= pts[:, 0].min() - g and ux.max() <= pts[:, 0].max() + g, (mood, talk)
        assert uy.min() >= pts[:, 1].min() - g and uy.max() <= pts[:, 1].max() + g, (mood, talk)


@pytest.mark.parametrize("cid", ["mummy", "chintu", "bunty", "dadi", "riya"])
def test_far_brow_and_its_halo_stay_inside_the_head(cid):
    """G5 check: on a turned head the far brow's skin-coloured halo poked out of the head as a peach blob. _face drawn
    alone (no ears, no hair) with a unique skin colour: no skin pixel outside the head outline."""
    C = rig.build(load_character(cid, ROOT))
    C = dict(C, skin="00ff00", beard=None)
    lw = flat.ink_width(1.3)
    for ht in (-.7, -.5, .5, .7):
        for mood in ("shocked", "angry", "scared", "idle"):
            pose = rig.make_pose(C, f=ht, ht=ht, mood=mood, hp=0.0, blink=0.0)
            J = rig.solve(C, pose)
            N = int(C["head_ry"] * 2 * SC * 1.6)
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, N, N)
            c = cairo.Context(s)
            c.translate(N / 2, N / 2)
            c.scale(SC, SC)
            rig._face(c, C, J, pose, lw)
            s.flush()
            px = np.ndarray((N, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :N]
            skin = (px[..., 1] > 200) & (px[..., 0] < 40) & (px[..., 2] < 40) & (px[..., 3] > 200)
            hm = cairo.ImageSurface(cairo.FORMAT_A8, N, N)
            ch = cairo.Context(hm)
            ch.translate(N / 2, N / 2)
            ch.scale(SC, SC)
            rig.head_path_fn(ch, C)()
            ch.fill_preserve()
            ch.set_line_width(lw)
            ch.stroke()
            inside = _a8(hm) > 0
            assert not (skin & ~inside).any(), (cid, ht, mood, int((skin & ~inside).sum()))


# ------------------------------------------------------------------ strong set lines
def test_low_angle_close_up_cheats_the_cornice_off_mummys_chin(tel):
    # G5 check: the full-width wall/ceiling line crossed 03_mummy at y ~1115 (1080x1920), right at her mouth and chin
    frs = [fr for fr in tel["frames"] if fr["s"] == REVERSE]
    lines = {ln["id"]: ln for ln in frs[0]["set_lines"]}
    assert lines["cornice"]["why"] == "cheated" and lines["cornice"]["cheat_y"]
    vh = float(tel["height"])
    for fr in frs:
        for ch in fr["chars"]:
            if ch.get("offscreen"):
                continue
            for b0, b1, fb in framing.line_bands([ch["face"]], vh):
                xc = (fb[0] + fb[2]) / 2
                for ln in fr["set_lines"]:
                    e0, e1 = ln["e0"], ln["e1"]
                    ya = e0[1] + (e0[3] - e0[1]) * (xc - e0[0]) / (e0[2] - e0[0])
                    yb = e1[1] + (e1[3] - e1[1]) * (xc - e1[0]) / (e1[2] - e1[0])
                    assert max(ya, yb) <= b0 or min(ya, yb) >= b1, (fr["f"], ln["id"])


def test_set_lines_left_alone_in_a_wide(tel):
    # feet in the frame: the set never moves under the cast (a wide may show its lines anywhere)
    fr = [fr for fr in tel["frames"] if fr["s"] == 0][0]
    assert all(not ln.get("cheat_y") for ln in fr["set_lines"])


def test_set_lines_check_passes_and_fails_on_a_line_through_the_neck(tel):
    it = dc.check_set_lines(tel, dc.direction_settings({}))
    assert it["status"] in ("pass", "warn") and not it["value"]["bad"], it["items"][:3]
    bad = copy.deepcopy(tel)
    fr = [fr for fr in bad["frames"] if fr["s"] == REVERSE][0]
    face = [ch for ch in fr["chars"] if not ch.get("offscreen")][0]["face"]
    y = face[3] + 4
    fr["set_lines"] = [{"id": "cornice", "pane": 0, "e0": [-500, y, 1500, y], "e1": [-500, y + 8, 1500, y + 8],
                        "why": "cheated"}]
    it = dc.check_set_lines(bad, dc.direction_settings({}))
    assert it["status"] == "fail" and it["items"][0]["line"] == "cornice"


def test_cheated_set_keeps_the_floor_under_the_cast_in_telemetry(tel):
    # the floor line reported for a character is the world's, not the cheated drawing's: nobody "floats"
    it = dc.check_feet_on_floor(tel, dc.direction_settings({}))
    assert it["status"] == "pass", it["items"][:3]


def test_fan_mostly_hidden_by_a_figure_is_left_out(tel):
    # after the cheat the home's middle fan hung behind Mummy's shoulder in 03: only a blade tip showed by her arm
    fr = [fr for fr in tel["frames"] if fr["s"] == REVERSE][0]
    fan1 = [pc for pc in fr["set"] if pc["id"] == "fan1"][0]
    assert fan1.get("hidden") and fan1.get("why") in ("sliver", "meets-face")


def test_visible_share():
    fr = (0.0, 0.0, 100.0, 100.0)
    assert framing.visible_share((10, 10, 30, 30), fr, []) == 1.0
    assert framing.visible_share((10, 10, 30, 30), fr, [(0, 0, 100, 100)]) == 0.0
    assert framing.visible_share((0, 0, 40, 20), fr, [(20, -5, 60, 40)]) == pytest.approx(.5, abs=.05)
    assert framing.visible_share((200, 200, 230, 230), fr, [(0, 0, 300, 300)]) == 1.0     # off the frame


def test_set_lines_table_matches_the_drawn_sets():
    # every listed line is a drawn band: the set's pixels change across it
    for name in ("home", "classroom"):
        s = cairo.ImageSurface(cairo.FORMAT_RGB24, 720, 1280)
        c = cairo.Context(s)
        c.scale(.2, 1.0)                  # the whole width of the set (x -1400..2200) on 720 px, rows unchanged
        c.translate(1400, 0)
        bg2.draw(c, name, 1.0, 3.0, {"students": False}, None, None)
        s.flush()
        px = np.ndarray((1280, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :720, :3].astype(int)
        for ln in bg2.set_lines(name):
            y0, y1 = int(ln["y0"]), int(ln["y1"])
            inside = px[(y0 + y1) // 2, 20:700:40]
            above = px[max(0, y0 - 3), 20:700:40]
            assert (np.abs(inside - above).max(-1) > 8).mean() > .4, (name, ln["id"])
