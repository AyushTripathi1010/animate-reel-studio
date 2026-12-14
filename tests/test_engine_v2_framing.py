"""Engine v2 G3 (S5): shot sizes and angles as camera framing.

* per-size face / body size bands are met (framing.BANDS, measured on telemetry boxes at 1080x1920);
* horizon and roll per angle (eye: through the eye line; low: below 65 % H; high: above 35 % H; dutch 8-15 deg);
* the neighbouring-shot difference check works (size/angle, face-height ratio >= 1.3, SSIM across the cut);
* the platform safe box is respected (faces, or the framed feature of an ECU / insert);
* old shot types map onto sizes; schema, top view, POV, split, keystone and the back view work.
"""
import copy
import math
import time
from pathlib import Path

import cairo
import numpy as np
import pytest

from engine import framing, render, schema, rig, flat, telemetry as tel_mod, topview
from engine import direction_check as dc
from engine.characters import load_character

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = "samples/v2_sizes.yaml"
DS = dc.direction_settings({})


def _ep(shots, chars=None):
    ids = set(chars or [])
    for s in shots:
        ids |= {c["who"] for c in s.get("cast", []) if isinstance(c, dict)}
        if s.get("speaker"):
            ids.add(s["speaker"])
        for p in (s.get("split") or {}).get("panes", []):
            ids |= {c["who"] if isinstance(c, dict) else c for c in p.get("cast", [])}
    return {"format": 2, "id": "g3_test", "title": "t", "genre": "comedy", "characters": sorted(ids),
            "shots": shots}


def _shot(n, who, **kw):
    s = {"id": f"{n:02d}_{who}", "speaker": who, "dialogue": "haan ji", "background": "classroom"}
    s.update(kw)
    return s


def _tel(ep, dur=.3):
    E = schema.normalize_episode(ep)
    return dc.dry_telemetry(E, durs=[dur] * len(E["shots"]))


def _all_ok(tel, fn):
    bad = []
    for sh in tel["shots"]:
        for fr in dc._shot_frames(tel, sh):
            ok, m, note = fn(sh, fr)
            if not ok:
                bad.append((sh["id"], sh.get("size"), sh.get("angle"), m, note))
                break
    return bad


@pytest.fixture(scope="module")
def sample_tel():
    E = schema.load_episode(ROOT / SAMPLE)
    return dc.dry_telemetry(E, durs=[.5] * len(E["shots"]))


# ------------------------------------------------------------------ size bands
SUBJECTS = ["bunty", "sir", "dadi", "principal", "riya"]


def _size_matrix(who):
    other = "pappu" if who != "pappu" else "riya"
    shots, n = [], 0
    for bg in ("classroom", "home"):
        for size in ("wide", "full", "medium", "close-up", "two-shot"):
            cast = [{"who": who}] + ([{"who": other}] if size in ("wide", "two-shot") else [])
            n += 1; shots.append(_shot(n, who, size=size, cast=cast, background=bg))
        n += 1; shots.append(_shot(n, who, size="ecu", focus={"who": who, "part": "eyes"}, cast=[{"who": who}],
                                   background=bg))
        n += 1; shots.append(_shot(n, who, size="ecu", focus={"who": who, "part": "mouth"}, cast=[{"who": who}],
                                   background=bg))
        n += 1; shots.append(_shot(n, who, size="insert", focus={"who": who, "part": "item"},
                                   cast=[{"who": who, "held": "phone"}], background=bg))
        n += 1; shots.append(_shot(n, who, size="insert", focus="clock", cast=[{"who": who}], background=bg))
        n += 1; shots.append(_shot(n, who, size="ots", over=other, focus=who, cast=[{"who": other}, {"who": who}],
                                   background=bg))
        n += 1; shots.append(_shot(n, who, size="pov", pov={"mask": "phone", "of": other}, cast=[{"who": who}],
                                   background=bg))
    for layout in ("rows", "cols"):
        n += 1; shots.append(_shot(n, who, size="split", split={"layout": layout, "panes": [
            {"background": "home", "cast": [{"who": who, "gesture": "phone"}]},
            {"background": "classroom", "cast": [{"who": other, "gesture": "phone"}]}]}))
    return _ep(shots)


@pytest.mark.parametrize("who", SUBJECTS)
def test_size_bands_every_size(who):
    tel = _tel(_size_matrix(who))
    bad = _all_ok(tel, lambda sh, fr: dc.size_metrics(tel, sh, fr))
    assert not bad, bad


@pytest.mark.parametrize("who", ["tommy", "chudail"])
def test_size_bands_animals_and_creatures(who):
    shots = [_shot(i + 1, who, size=s, cast=[{"who": who}]) for i, s in
             enumerate(("wide", "full", "medium", "close-up"))]
    shots.append(_shot(9, who, size="ecu", focus={"who": who, "part": "eyes"}, cast=[{"who": who}]))
    tel = _tel(_ep(shots))
    bad = _all_ok(tel, lambda sh, fr: dc.size_metrics(tel, sh, fr))
    assert not bad, bad


def test_sample_sizes_and_angles_pass(sample_tel):
    sz = dc.check_shot_sizes(sample_tel, DS)
    an = dc.check_angles(sample_tel, DS)
    assert sz["status"] == "pass", sz["items"]
    assert an["status"] == "pass", an["items"]
    sizes = {it["size"] for it in sz["items"]}
    assert sizes == set(framing.SIZES), "the sample uses every size"
    assert {it["angle"] for it in an["items"]} == set(framing.ANGLES), "the sample uses every angle"


def test_size_order_close_up_bigger_than_medium_bigger_than_full():
    who = "bunty"
    shots = [_shot(i + 1, who, size=s, cast=[{"who": who}]) for i, s in enumerate(("full", "medium", "close-up"))]
    tel = _tel(_ep(shots))
    fh = []
    for sh in tel["shots"]:
        fr = dc._shot_frames(tel, sh)[0]
        ch = [c for c in fr["chars"] if c.get("focus")][0]
        fh.append(ch["face"][3] - ch["face"][1])
    assert fh[0] * 1.3 < fh[1] and fh[1] * 1.1 < fh[2], fh


def test_insert_on_location_detail_frames_the_detail():
    tel = _tel(_ep([_shot(1, "riya", size="insert", focus="clock", cast=[{"who": "riya"}])]))
    fr = tel["frames"][2]
    det = [o for o in fr["objs"] if o.get("kind") == "detail"]
    assert det and det[0]["id"] == "clock"
    b = det[0]["box"]
    assert max((b[2] - b[0]) / 1080, (b[3] - b[1]) / 1920) >= framing.BANDS["insert"]["obj"]
    # the clock sits in the frame centre area, inside the safe box
    assert dc._outside(b, dc._zone_px(tel_mod.SAFE_BOX_FRAC, 1080, 1920)) is False


# ------------------------------------------------------------------ angles
@pytest.mark.parametrize("who", ["bunty", "sir", "dadi", "principal"])
def test_horizon_and_roll_per_angle(who):
    other = "riya"
    shots, n = [], 0
    for size in ("wide", "full", "medium", "close-up", "two-shot"):
        for ang in ("eye", "low", "high", "dutch"):
            cast = [{"who": who}] + ([{"who": other}] if size in ("wide", "two-shot") else [])
            n += 1; shots.append(_shot(n, who, size=size, angle=ang, cast=cast))
    tel = _tel(_ep(shots))
    bad = _all_ok(tel, lambda sh, fr: dc.angle_metrics(tel, fr, DS))
    assert not bad, bad
    for sh in tel["shots"]:
        cam = dc._shot_frames(tel, sh)[0]["cam"]
        h = cam["horizon"] / 1920
        if sh["angle"] == "low":
            assert h >= framing.HORIZON_LOW_MIN and cam["keystone"][1] == "low"
        elif sh["angle"] == "high":
            assert h <= framing.HORIZON_HIGH_MAX and cam["keystone"][1] == "high"
        elif sh["angle"] == "dutch":
            assert framing.DUTCH_RANGE[0] <= abs(math.degrees(cam["roll"])) <= framing.DUTCH_RANGE[1]
        else:
            assert abs(cam["roll"]) < 1e-6 and cam["keystone"] is None


def test_dutch_roll_is_configurable_and_signed():
    shots = [_shot(1, "bunty", size="medium", angle={"type": "dutch", "roll": -13}, cast=[{"who": "bunty"}]),
             _shot(2, "bunty", size="medium", angle={"type": "dutch", "roll": 9}, cast=[{"who": "bunty"}])]
    tel = _tel(_ep(shots))
    r = [dc._shot_frames(tel, sh)[0]["cam"]["roll"] for sh in tel["shots"]]
    assert math.degrees(r[0]) == pytest.approx(-13, abs=.2)
    assert math.degrees(r[1]) == pytest.approx(9, abs=.2)


def test_low_and_high_angle_camera_heights():
    shots = [_shot(i + 1, "sir", size="full", angle=a, cast=[{"who": "sir"}]) for i, a in
             enumerate(("eye", "low", "high"))]
    tel = _tel(_ep(shots))
    hs = [dc._shot_frames(tel, sh)[0]["cam"]["height"] for sh in tel["shots"]]
    assert hs[1] < hs[0] < hs[2]
    # a low camera sees the subject from below: the face sits higher in the frame relative to the horizon
    hz = [dc._shot_frames(tel, sh)[0]["cam"]["horizon"] for sh in tel["shots"]]
    assert hz[1] > hz[0] > hz[2]


def test_top_view_plan():
    shots = [_shot(1, "sir", size="wide", angle="top", cast=[{"who": "sir"}, {"who": "bunty"}, {"who": "tommy"}]),
             _shot(2, "bunty", size="close-up", angle="top", cast=[{"who": "bunty"}])]
    tel = _tel(_ep(shots))
    z = dc._zone_px(tel_mod.SAFE_BOX_FRAC, 1080, 1920)
    for sh in tel["shots"]:
        fr = dc._shot_frames(tel, sh)[1]
        assert fr["cam"]["view"] == "top" and fr["cam"]["horizon"] is None
        assert all(ch["view"] == "top" for ch in fr["chars"])
        for ch in fr["chars"]:
            assert not dc._outside(ch["face"], z), (sh["id"], ch["id"], ch["face"])
    w = [max(ch["face"][2] - ch["face"][0] for ch in dc._shot_frames(tel, sh)[1]["chars"]) for sh in tel["shots"]]
    assert w[1] > 2 * w[0], "a top close-up is much tighter than the top wide"


# ------------------------------------------------------------------ neighbouring shots
def _fake_tel(specs):
    """specs: [(size, angle, focus ids, face height px)] -> minimal telemetry for the neighbour check."""
    shots, frames = [], []
    for i, (size, ang, foc, fh) in enumerate(specs):
        shots.append({"id": f"s{i}", "index": i, "start_frame": len(frames), "frames": 3, "size": size,
                      "angle": ang, "focus": foc, "framing": "camera"})
        for f in range(3):
            frames.append({"f": len(frames), "s": i, "chars": [
                {"id": foc[0] if foc else "x", "face": [400, 500, 600, 500 + fh], "focus": True}]})
    return {"width": 1080, "height": 1920, "fps": 30, "shots": shots, "frames": frames}


def test_neighbour_check_verdicts():
    tel = _fake_tel([("close-up", "eye", ["bunty"], 800),
                     ("close-up", "eye", ["bunty"], 820),      # same framing twice: fail
                     ("close-up", "eye", ["sir"], 800),        # reverse shot: warn
                     ("medium", "eye", ["sir"], 560),          # size changes: pass
                     ("medium", "low", ["sir"], 560),          # angle changes: pass
                     ("medium", "low", ["sir"], 300)])         # face x1.87: pass
    pairs = dc.neighbour_pairs(tel, DS)
    assert [p["verdict"] for p in pairs] == ["fail", "warn", "pass", "pass", "pass"]
    item = dc.check_neighbour_shots(tel, DS)
    assert item["status"] == "fail" and item["value"]["fail"] == 1 and item["value"]["warn"] == 1


def test_neighbour_check_ssim_across_the_cut():
    tel = _fake_tel([("close-up", "eye", ["bunty"], 800), ("wide", "eye", ["bunty"], 200)])
    assert dc.neighbour_pairs(tel, DS, {1: .4})[0]["verdict"] == "pass"
    p = dc.neighbour_pairs(tel, DS, {1: .93})[0]
    assert p["verdict"] == "fail" and "SSIM" in p["reason"]


def test_neighbour_check_ssim_on_frames():
    """cut_ssim reads the last frame before and the first frame after each cut from a real video."""
    import subprocess, tempfile
    from engine import metrics
    a = np.zeros((480, 272, 3), np.uint8); a[:, :136] = 200
    b = a.copy()                                   # identical picture after the cut
    c = np.zeros_like(a); c[100:300, 50:200] = 255  # a different picture
    tel = {"width": 272, "height": 480, "fps": 10, "shots": [
        {"id": "a", "index": 0, "start_frame": 0, "frames": 3}, {"id": "b", "index": 1, "start_frame": 3, "frames": 3},
        {"id": "c", "index": 2, "start_frame": 6, "frames": 3}], "frames": []}
    with tempfile.TemporaryDirectory() as td:
        v = Path(td) / "cut.mp4"
        p = subprocess.Popen([metrics.FFMPEG, "-loglevel", "error", "-y",
                              "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "272x480", "-r", "10", "-i", "-",
                              "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv444p", str(v)], stdin=subprocess.PIPE)
        for fr in [a] * 3 + [b] * 3 + [c] * 3:
            p.stdin.write(fr.tobytes())
        p.stdin.close(); p.wait()
        s = dc.cut_ssim(v, tel, size=(136, 240))
    assert s[1] > .95 and s[2] < .7


def test_sample_neighbours_all_differ(sample_tel):
    item = dc.check_neighbour_shots(sample_tel, DS)
    assert item["status"] == "pass", item["items"]
    assert item["value"]["cuts"] == len(sample_tel["shots"]) - 1


def test_neighbour_check_replaces_pending():
    assert "neighbour_shots" not in [p[0] for p in dc.PENDING]


# ------------------------------------------------------------------ safe box
def test_safe_box_respected_sample(sample_tel):
    assert dc.check_safe_zone_platform(sample_tel, DS)["status"] == "pass"
    assert dc.check_safe_zone_skill(sample_tel, DS)["status"] == "pass"
    z = dc._zone_px(tel_mod.SAFE_BOX_FRAC, 1080, 1920)
    n_key = 0
    for fr in sample_tel["frames"]:
        for ch in fr["chars"]:
            if ch.get("offscreen") or ch.get("back") or ch.get("enter"):
                continue
            box = ch.get("key") or ch["face"]
            n_key += bool(ch.get("key"))
            assert not dc._outside(box, z), (fr["f"], ch["id"], box)
    assert n_key > 0, "ECU / insert shots check their feature box"


def test_safe_box_exemptions():
    tel = {"width": 1080, "height": 1920, "shots": [{"id": "a"}], "frames": [
        {"f": i, "s": 0, "chars": [
            {"id": "fg", "face": [-400, 900, 300, 1700], "back": True},
            {"id": "off", "face": [1200, 300, 1500, 600], "offscreen": True},
            {"id": "ecu", "face": [-300, -800, 1400, 1300], "key": [150, 500, 900, 900]},
            {"id": "bad", "face": [10, 300, 300, 600]}]} for i in range(6)]}
    bad = dc.faces_out_of_zone(tel, tel_mod.SAFE_BOX_FRAC, "face", 3)
    assert set(w for _, w in bad) == {"bad"}


def test_culled_neighbours_are_inside_or_off_frame():
    """A non-focus character's face is fully in the safe box or fully off the frame (never cut by the edge)."""
    shots = [_shot(1, "riya", size="medium", cast=[{"who": "riya"}, {"who": "pappu"}, {"who": "bunty"}]),
             _shot(2, "sir", size="close-up", cast=[{"who": "sir"}, {"who": "bunty"}])]
    tel = _tel(_ep(shots))
    z = dc._zone_px(tel_mod.SAFE_BOX_FRAC, 1080, 1920)
    for fr in tel["frames"]:
        for ch in fr["chars"]:
            if ch.get("offscreen"):
                f = ch["face"]
                assert f[2] <= 0 or f[0] >= 1080 or f[3] <= 0 or f[1] >= 1920, ch
            else:
                assert not dc._outside(ch["face"], z), ch


# ------------------------------------------------------------------ aliases, schema, docs
@pytest.mark.parametrize("old,size", [("close-up", "close-up"), ("reaction", "close-up"), ("two-shot", "two-shot"),
                                      ("face-off", "two-shot"), ("phone-screen", "pov"), ("doorway", "full"),
                                      ("group", "wide"), ("wide", "wide")])
def test_old_types_map_onto_sizes(old, size):
    sp = framing.spec({"type": old})
    assert sp["size"] == size and sp["framing"] == "staged"
    assert framing.spec({"type": old, "size": "ecu"})["size"] == "ecu"


def test_telemetry_header_reports_size_and_framing(sample_tel):
    assert all(sh["framing"] == "camera" for sh in sample_tel["shots"])
    E = schema.load_episode(ROOT / "samples/v2_showcase.yaml")
    tel = dc.dry_telemetry(E, durs=[.1] * len(E["shots"]))
    assert all(sh["framing"] == "staged" and sh["size"] in framing.SIZES for sh in tel["shots"])
    E = schema.load_episode(ROOT / "samples/horror_sample.yaml")
    tel = dc.dry_telemetry(E, durs=[.1] * len(E["shots"]))
    assert all(sh["framing"] == "legacy" for sh in tel["shots"])


def test_schema_validates_framing_keys():
    good = _ep([_shot(1, "bunty", size="ecu", angle={"type": "dutch", "roll": 10}, focus={"who": "bunty", "part": "eyes"},
                      cast=[{"who": "bunty"}])])
    errs, warns = schema.check_episode(good)
    assert not errs, errs
    bad = _ep([_shot(1, "bunty", size="huge", angle="sideways", focus={"who": "nobody"}, cast=[{"who": "bunty"}]),
               _shot(2, "bunty", size="pov", pov={"mask": "telescope"}, cast=[{"who": "bunty"}]),
               _shot(3, "bunty", size="split", split={"layout": "diagonal", "panes": [{}]}),
               _shot(4, "bunty", size="ots", over="sir", cast=[{"who": "bunty"}])])
    errs, _ = schema.check_episode(bad)
    text = "\n".join(errs)
    for frag in ("unknown size", "unknown angle", "focus who 'nobody'", "pov mask", "two panes", "over 'sir'"):
        assert frag in text, (frag, text)
    v1 = dict(good, format=1)
    errs, warns = schema.check_episode(v1)
    assert any("needs format: 2" in w for w in warns)


def test_schema_infers_type_from_size_and_dumps_clean(tmp_path):
    ep = _ep([_shot(1, "bunty", size="medium", cast=[{"who": "bunty"}]),
              _shot(2, "sir", size="split", split={"layout": "rows", "panes": [
                  {"background": "home", "cast": ["mummy"]}, {"cast": [{"who": "dadi"}]}]})])
    ep.pop("characters")
    E = schema.normalize_episode(ep)
    assert E["shots"][0]["type"] == framing.SIZE_TYPE["medium"]
    assert {"mummy", "dadi"} <= set(E["characters"]), "split-pane cast members are episode characters"
    assert E["shots"][1]["split"]["panes"][0]["cast"] == [{"who": "mummy"}]
    out = schema.dump_episode(E, tmp_path / "e.yaml")
    again = schema.load_episode(out)
    assert "type" not in __import__("yaml").safe_load(out.read_text())["shots"][0]
    assert again["shots"][0]["type"] == framing.SIZE_TYPE["medium"]


def test_format_doc_lists_sizes_and_angles():
    doc = (ROOT / "EPISODE_FORMAT.md").read_text(encoding="utf-8")
    assert "## Shot sizes and angles (format 2)" in doc
    for s in framing.SIZES + framing.ANGLES:
        assert f"`{s}`" in doc, s


# ------------------------------------------------------------------ pixels: POV, split, keystone, back view
def test_pov_and_split_telemetry(sample_tel):
    by = {sh["id"]: sh for sh in sample_tel["shots"]}
    pov = dc._shot_frames(sample_tel, by["09_mummy"])[3]["cam"]
    assert pov["pov"] == "phone" and len(pov["viewports"]) == 1
    sp = dc._shot_frames(sample_tel, by["10_bunty"])[3]
    assert sp["cam"]["split"] == "rows" and len(sp["cam"]["viewports"]) == 2
    assert {ch["pane"] for ch in sp["chars"]} == {0, 1}
    (a, b) = sp["cam"]["viewports"]
    assert a[3] <= b[1], "rows: pane 1 above pane 2, with a gap"


def test_keystone_low_and_high():
    a = framing.KEYSTONE
    # low angle: verticals converge upwards (the top row is narrower than the bottom row)
    top = framing.keystone_x(100.0, 0.0, a, "low") - framing.keystone_x(620.0, 0.0, a, "low")
    bot = framing.keystone_x(100.0, 1280.0, a, "low") - framing.keystone_x(620.0, 1280.0, a, "low")
    assert abs(top) < abs(bot)
    top = framing.keystone_x(100.0, 0.0, a, "high") - framing.keystone_x(620.0, 0.0, a, "high")
    bot = framing.keystone_x(100.0, 1280.0, a, "high") - framing.keystone_x(620.0, 1280.0, a, "high")
    assert abs(top) > abs(bot)
    buf = np.zeros((200, 100, 4), np.uint8)
    buf[:, 10:12] = 255                          # a vertical line near the left edge
    framing.keystone_pixels(buf, .2, "low")
    xs_top = np.flatnonzero(buf[2, :, 0] > 100)
    xs_bot = np.flatnonzero(buf[197, :, 0] > 100)
    assert xs_top.mean() > xs_bot.mean() + 3, (xs_top, xs_bot)


def _back_front(cid):
    C = rig.build(load_character(cid))
    out = []
    for back in (False, True):
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 800)
        c = cairo.Context(s)
        c.translate(200, 760); c.scale(1.0, 1.0)
        pose = rig.make_pose(C, gesture="none", mood="idle")
        if back:
            pose["back"] = True
        J = rig.solve(C, pose)
        rig.draw(c, C, J, pose, flat.ink_width(1.0), flat.light_vec("upper-left"), None, shadow=None)
        s.flush()
        a = np.ndarray((800, s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :400].copy()
        out.append(a)
    return out


@pytest.mark.parametrize("cid", ["sir", "bunty", "riya", "mummy"])
def test_back_view_has_no_face(cid):
    front, back = _back_front(cid)
    for img in (front, back):
        assert (img[..., 3] > 0).sum() > 5000
    rows = np.flatnonzero((back[..., 3] > 0).any(axis=1))
    head = slice(rows.min(), rows.min() + (rows.max() - rows.min()) // 4)

    def whites(img):
        px = img[head]
        return int(((px[..., 0] > 235) & (px[..., 1] > 235) & (px[..., 2] > 235) & (px[..., 3] > 250)).sum())
    assert whites(front) > 50, "the front view shows eye whites"
    assert whites(back) == 0, "the back of the head shows no eyes"


def test_preview_speed_warm():
    E = schema.load_episode(ROOT / SAMPLE)
    R = render.prepare(E)
    worst = 0.0
    for i in range(len(E["shots"])):
        render.preview_frame(R, i, .2)             # warm: solve + caches
        t0 = time.perf_counter()
        render.preview_frame(R, i, .4)
        worst = max(worst, time.perf_counter() - t0)
    assert worst < .3, f"warm preview {worst:.3f} s (target < 0.3 s at 1080x1920)"


def test_sample_validates_cleanly():
    data = schema._read_data(ROOT / SAMPLE)
    data["_dir"] = str((ROOT / SAMPLE).parent)
    errs, warns = schema.check_episode(data)
    assert not errs and not warns, (errs, warns)


# ------------------------------------------------------------------ G3 fix: a wide keeps the whole cast
def test_move_region_stays_inside_the_safe_box():
    """A wide zooms about the cast's feet (Q under the safe box): the rest-pose region must still be inside S."""
    S = (50.0, 185.0, 627.0, 826.0)
    Q = (338.0, 1178.0)
    R = framing.move_region(S, Q, 1.08, 0.0, 0.0)
    assert framing._inside(R, S) and R[3] <= S[3] and R[1] > S[1]
    assert framing._shrink(S, Q, 1.08, 0, 0)[3] > S[3], "shrinking alone lets a face sit below the safe box"


WIDE_CASTS = [["sir", "bunty", "pappu"], ["sir", "bunty", "pappu", "riya"], ["mummy", "bunty", "tommy", "dadi"],
              ["sir", "bunty", "pappu", "riya", "chintu"]]
WIDE_MOVES = [None, {"move": "push-in", "amount": .04}, {"move": "push-in", "amount": .08}, {"move": "pull-out"},
              {"move": "pan-left"}, {"move": "slow-zoom", "amount": .08}, {"move": "zoom-punch"}]


@pytest.mark.parametrize("bg", ["classroom", "home"])
def test_wide_shows_the_whole_cast_through_the_move(bg):
    """Regression (G3 checker): a 4-person wide with a push-in dropped 1-2 people. A wide pulls back instead:
    every cast member is drawn in every frame, face in the safe box, tallest figure <= 45 % H."""
    shots, n = [], 0
    for cast in WIDE_CASTS:
        for mv in WIDE_MOVES:
            for ang in (None, "dutch", "high"):
                n += 1
                sp = cast[n % len(cast)]
                s = _shot(n, sp, size="wide", background=bg, cast=[{"who": w} for w in cast])
                if mv:
                    s["camera"] = mv
                if ang:
                    s["angle"] = ang
                shots.append(s)
    ep = _ep(shots)
    E = schema.normalize_episode(ep)
    tel = dc.dry_telemetry(E, durs=[.4] * len(E["shots"]))
    z = dc._zone_px(tel_mod.SAFE_BOX_FRAC, 1080, 1920)
    for sh, s in zip(tel["shots"], shots):
        want = {c["who"] for c in s["cast"]}
        for fr in dc._shot_frames(tel, sh):
            got = {ch["id"] for ch in fr["chars"] if not ch.get("offscreen")}
            assert got == want, (sh["id"], s.get("camera"), s.get("angle"), sorted(want - got))
            assert fr["cam"]["cull"] == [], (sh["id"], fr["cam"]["cull"])
            for ch in fr["chars"]:
                assert not dc._outside(ch["face"], z) and framing._inside(ch["face"], z, tol=1.5), (sh["id"], ch["id"])
    assert dc.check_cast_visibility(tel, E)["status"] == "pass"
    assert dc.check_shot_sizes(tel, DS)["status"] == "pass"
    assert dc.check_angles(tel, DS)["status"] == "pass"


def test_sample_wide_with_push_in_keeps_riya_and_her_tiffin(sample_tel):
    """01_sir (wide, push-in 0.06): Riya holds the story's key prop; she and the tiffin are on screen."""
    sh = next(s for s in sample_tel["shots"] if s["id"] == "01_sir")
    for fr in dc._shot_frames(sample_tel, sh):
        ids = {ch["id"] for ch in fr["chars"] if not ch.get("offscreen")}
        assert ids == {"sir", "bunty", "pappu", "riya"}, ids
        assert any(o["id"] == "tiffin" and o["holder"] == "riya" for o in fr["objs"])


def test_cull_reasons_are_recorded_in_the_sidecar():
    """Who the camera leaves out is in the telemetry with a reason; the POV owner is 'pov-owner'."""
    shots = [_shot(1, "riya", size="close-up", cast=[{"who": "riya"}, {"who": "pappu"}, {"who": "bunty"}]),
             _shot(2, "mummy", size="pov", pov={"mask": "phone", "of": "bunty"}, background="home",
                   cast=[{"who": "mummy"}, {"who": "bunty"}])]
    tel = _tel(_ep(shots))
    f0 = tel["frames"][0]
    drawn = {ch["id"] for ch in f0["chars"]}
    absent = {a["id"]: a["why"] for a in f0["cam"]["absent"]}
    assert drawn | set(absent) == {"riya", "pappu", "bunty"}
    assert set(f0["cam"]["cull"]) == set(absent) and all(w == "framed-out" for w in absent.values())
    fp = tel["frames"][-1]
    assert {a["id"]: a["why"] for a in fp["cam"]["absent"]} == {"bunty": "pov-owner"}


def _cv_tel(size, chars, absent, cast_ids):
    tel = {"width": 1080, "height": 1920, "shots": [{"id": "01_a", "framing": "camera", "size": size, "start_frame": 0,
                                                     "frames": 2, "focus": None}],
           "frames": [{"f": i, "s": 0, "chars": chars, "cam": {"size": size, "absent": absent}} for i in range(2)]}
    ep = {"shots": [{"id": "01_a", "cast": [{"who": w} for w in cast_ids]}]}
    return tel, ep


def test_cast_visibility_verdicts():
    a = {"id": "a", "face": [100, 400, 300, 600]}
    # a cast member missing with no reason: fail (any size)
    tel, ep = _cv_tel("medium", [a], [], ["a", "b"])
    assert dc.check_cast_visibility(tel, ep)["status"] == "fail"
    # a wide never leaves anyone out, framed off the frame included
    tel, ep = _cv_tel("wide", [a], [{"id": "b", "why": "framed-out", "mood": "idle"}], ["a", "b"])
    assert dc.check_cast_visibility(tel, ep)["status"] == "fail"
    tel, ep = _cv_tel("wide", [a, {"id": "b", "face": [1200, 400, 1400, 600], "offscreen": True}], [], ["a", "b"])
    assert dc.check_cast_visibility(tel, ep)["status"] == "fail"
    # a tight size framing out a quiet neighbour: fine; one carrying the beat (held item / laugh): warn
    tel, ep = _cv_tel("medium", [a], [{"id": "b", "why": "framed-out", "mood": "idle"}], ["a", "b"])
    assert dc.check_cast_visibility(tel, ep)["status"] == "pass"
    tel, ep = _cv_tel("medium", [a], [{"id": "b", "why": "framed-out", "mood": "laugh"}], ["a", "b"])
    assert dc.check_cast_visibility(tel, ep)["status"] == "warn"
    tel, ep = _cv_tel("close-up", [a], [{"id": "b", "why": "framed-out", "mood": "idle", "held": "tiffin"}], ["a", "b"])
    assert dc.check_cast_visibility(tel, ep)["status"] == "warn"
    # the POV owner and figures not yet on stage are fine in any size
    tel, ep = _cv_tel("wide", [a], [{"id": "b", "why": "pov-owner"}, {"id": "c", "why": "not-on-stage"}],
                      ["a", "b", "c"])
    assert dc.check_cast_visibility(tel, ep)["status"] == "pass"


def test_cast_visibility_catches_the_old_wide_bug():
    """The check fails a wide that drops someone (simulated by culling a cast member in the solved camera)."""
    shots = [_shot(1, "sir", size="wide", camera={"move": "push-in", "amount": .08},
                   cast=[{"who": "sir"}, {"who": "bunty"}, {"who": "pappu"}, {"who": "riya"}])]
    E = schema.normalize_episode(_ep(shots))
    R = render.prepare(E, ROOT)
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    from engine import shots as shots_mod
    shots_mod.build_scene(cairo.Context(surf), R, 0, 0.0, .3, .5, {"_scale": 1.0, "_size": (1080, 1920)})
    cam = framing.frame_cam(R, 0)
    i = next(k for k, v in enumerate(E["shots"][0]["cast"]) if v["who"] == "riya")
    cam.cull.add(i); cam.cull_why[i] = "framed-out"
    rec = {"_scale": 1.0, "_size": (1080, 1920)}
    shots_mod.build_scene(cairo.Context(surf), R, 0, .1, .3, .5, rec)
    assert {a["id"] for a in rec["cam"]["absent"]} == {"riya"}
    tel = {"width": 1080, "height": 1920, "shots": [{"id": shots[0]["id"], "framing": "camera", "size": "wide",
                                                     "start_frame": 0, "frames": 1}],
           "frames": [{"f": 0, "s": 0, **{k: v for k, v in rec.items() if not k.startswith("_")}}]}
    assert dc.check_cast_visibility(tel, E)["status"] == "fail"


def test_offscreen_neighbours_are_entirely_off_frame():
    """Regression (13_riya): a neighbour framed off the frame leaves no stray arm or belly at the edge: its body,
    hands and held items are all outside the frame, through the whole move."""
    shots = []
    for n, (who, other, size) in enumerate([("riya", "pappu", "medium"), ("bunty", "sir", "medium"),
                                             ("sir", "riya", "close-up"), ("pappu", "bunty", "full")], 1):
        for mv in (None, {"move": "push-in", "amount": .06}, {"move": "pull-out", "amount": .06}):
            s = _shot(len(shots) + 1, who, size=size, cast=[{"who": who}, {"who": other, "mood": "laugh"}])
            if mv:
                s["camera"] = mv
            shots.append(s)
    tel = _tel(_ep(shots), .4)
    for fr in tel["frames"]:
        for ch in fr["chars"]:
            if ch.get("offscreen"):
                boxes = [ch["face"], ch["body"]] + ch["hands"]
                assert all(dc._outside(b, (0, 0, 1080, 1920)) for b in boxes), (fr["s"], ch["id"], boxes)


def test_medium_keeps_gesture_hands_in_frame_when_the_band_allows():
    """A medium pulls back (inside its band) to keep a gesture's hands in the frame; when the band cannot hold
    them (hands-up on a 9:16 frame), the cut is shared evenly by both hands."""
    shots = [_shot(1, "bunty", size="medium", cast=[{"who": "bunty", "gesture": "wave"}]),
             _shot(2, "riya", size="medium", cast=[{"who": "riya", "gesture": "thumbs-up"}]),
             _shot(3, "bunty", size="medium", angle="high", cast=[{"who": "bunty", "mood": "smug",
                                                                    "gesture": "hands-up"}])]
    tel = _tel(_ep(shots), .4)
    assert dc.check_shot_sizes(tel, DS)["status"] == "pass"
    for fr in tel["frames"]:
        ch = fr["chars"][0]
        hs = ch["hands"]
        if fr["s"] < 2:
            assert all(h[0] >= -1 and h[2] <= 1081 for h in hs), (fr["s"], hs)
        else:
            cut_l, cut_r = max(0.0, -min(h[0] for h in hs)), max(0.0, max(h[2] for h in hs) - 1080)
            assert abs(cut_l - cut_r) < 12 and max(cut_l, cut_r) < 60, (cut_l, cut_r)


def test_dutch_default_side_is_the_same_in_every_process():
    """Regression: the default dutch side came from Python's per-process str hash, so render workers disagreed on
    the roll's sign inside one shot (07_pappu flipped between +11 and -11 degrees across worker chunks)."""
    import os
    import subprocess
    import sys
    code = ("import math; from engine import schema, direction_check as dc; "
            "E = schema.load_episode('samples/v2_sizes.yaml'); E['shots'] = [s for s in E['shots'] "
            "if s['id'] == '07_pappu']; t = dc.dry_telemetry(E, durs=[.1]); print(t['frames'][0]['cam']['roll'])")
    out = set()
    for seed in ("1", "2", "3"):
        env = dict(os.environ, PYTHONHASHSEED=seed)
        r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=True)
        out.add(r.stdout.strip().splitlines()[-1])
    assert len(out) == 1, out


# ------------------------------------------------------------------ G3 fix: bands at rest and through default moves
C4 = ["sir", "bunty", "pappu", "riya"]
C5 = ["sir", "bunty", "pappu", "riya", "chintu"]
HOME4 = ["mummy", "bunty", "tommy", "dadi"]
GHOST4 = ["principal", "sir", "arjun", "chudail"]
BAND_CASES = [
    # (size, cast, speaker, background, angle, camera): the G3 checker's failing probe shots
    ("ots", ["sir", "bunty", "pappu"], "sir", "home", "dutch", None),
    ("ots", C5, "chintu", "home", "dutch", None),
    ("ots", GHOST4, "principal", "home", "dutch", None),
    ("ots", HOME4, "bunty", "classroom", None, None),
    ("ots", HOME4, "dadi", "classroom", "high", None),
    ("ots", GHOST4, "chudail", "classroom", "high", None),
    ("two-shot", C4, "riya", "classroom", "high", None),
    ("two-shot", C5, "riya", "home", "high", None),
    ("two-shot", C5, "chintu", "classroom", "dutch", None),
    ("two-shot", GHOST4, "chudail", "classroom", "high", None),
    ("close-up", C4, "sir", "classroom", "high", {"move": "pan-left"}),
    ("close-up", C4, "riya", "classroom", "dutch", {"move": "pan-left"}),
    ("close-up", C4, "pappu", "classroom", "dutch", {"move": "push-in"}),
    ("close-up", C4, "bunty", "classroom", "low", {"move": "pan-left"}),
    ("medium", C5, "chintu", "classroom", None, {"move": "push-in", "amount": .08}),
    ("medium", HOME4, "dadi", "classroom", "high", {"move": "pull-out"}),
    ("full", C5, "chintu", "classroom", "low", {"move": "push-in"}),
    ("full", C5, "chintu", "classroom", None, {"move": "slow-zoom", "amount": .08}),
]


def _band_tel():
    shots = []
    for n, (size, cast, sp, bg, ang, cam) in enumerate(BAND_CASES, 1):
        s = _shot(n, sp, size=size, background=bg, cast=[{"who": w} for w in cast])
        if ang:
            s["angle"] = ang
        if cam:
            s["camera"] = cam
        shots.append(s)
    ep = _ep(shots)
    E = schema.normalize_episode(ep)
    return dc.dry_telemetry(E, durs=[.6] * len(E["shots"])), shots


@pytest.fixture(scope="module")
def band_tel():
    return _band_tel()


def test_tight_sizes_hold_their_band_at_rest_and_through_default_moves(band_tel):
    """Regression (G3 checker): OTS foregrounds too wide (dutch 1.0 W, dog/ghost casts 0.445 W), high-angle and
    back-row two-shots under 8 % H, close-ups with a default pan or a dutch push-in under 38 % H, mediums and fulls
    past the band's top under a push-in. Every frame of every shot is inside its band now."""
    tel, shots = band_tel
    r = dc.check_shot_sizes(tel, DS)
    bad = [(it["shot"], it["metrics"], it["frames_ok"]) for it in r["items"] if not it["ok"] or it["frames_ok"] < 1]
    assert not bad, bad
    assert dc.check_safe_zone_platform(tel, DS)["status"] == "pass"
    assert dc.check_angles(tel, DS)["status"] == "pass"


def test_ots_foreground_width_is_solved_through_the_roll(band_tel):
    """The over-the-shoulder foreground covers about OTS_FG_W of the width on the finished frame, dutch included,
    and its width measure is the clipped silhouette polygon (not the inflated bounds of a rolled box)."""
    tel, shots = band_tel
    for sh, s in zip(tel["shots"], shots):
        if s["size"] != "ots":
            continue
        for fr in dc._shot_frames(tel, sh):
            fg = [ch for ch in fr["chars"] if ch.get("fg")]
            assert len(fg) == 1, sh["id"]
            assert abs(fg[0]["visible_w"] - framing.OTS_FG_W) < .03, (sh["id"], fg[0]["visible_w"])
    # a box rolled 11 degrees, cut by the frame's left edge: the polygon measure keeps the true reach
    m = then_roll = cairo.Matrix(math.cos(.192), math.sin(.192), -math.sin(.192), math.cos(.192), 0, 0)
    m = cairo.Matrix(1, 0, 0, 1, -600, 1000).multiply(then_roll)
    box = (0.0, 0.0, 900.0, 1200.0)
    vis = framing.ots_visible_w(m, box, (0, 0, 1080, 1920))
    aabb = tel_mod.matrix_box(m, box)
    assert vis < (min(aabb[2], 1080) - max(aabb[0], 0)) / 1080 + 1e-9


def test_ots_default_over_is_a_human_shoulder(band_tel):
    """With no `over`, the foreground is the nearest human at least OTS_MIN_HEIGHT of the subject's height (not the
    dog low in the corner)."""
    tel, shots = band_tel
    for sh, s in zip(tel["shots"], shots):
        if s["size"] != "ots":
            continue
        fr = dc._shot_frames(tel, sh)[0]
        fg = [ch["id"] for ch in fr["chars"] if ch.get("fg")]
        assert fg and fg[0] not in ("tommy", "chudail"), (sh["id"], fg)


def test_two_shot_default_partner_and_focus_order(band_tel):
    """The default two-shot partner is the speaker's nearest same-row neighbour that does not cover it; the camera's
    focus list (telemetry) puts the speaker first, the character the camera height and size are set on."""
    tel, shots = band_tel
    want = {"riya": "pappu", "chintu": "riya", "chudail": "arjun"}
    for sh, s in zip(tel["shots"], shots):
        if s["size"] != "two-shot":
            continue
        fr = dc._shot_frames(tel, sh)[0]
        assert fr["cam"]["focus"][0] == s["speaker"], (sh["id"], fr["cam"]["focus"])
        assert fr["cam"]["focus"][1] == want[s["speaker"]], (sh["id"], fr["cam"]["focus"])
        assert [ch["id"] for ch in dc._focus_chars(fr)][0] == s["speaker"]


def test_move_is_fitted_to_the_band_and_recorded(band_tel):
    """A default pan on a dutch close-up cannot keep the face in the band and the safe box at full travel: the
    solver shortens it (cam.move_fit, in the telemetry and the shot_sizes item); a move that fits is left alone."""
    tel, shots = band_tel
    fits = {}
    for sh, s in zip(tel["shots"], shots):
        fr = dc._shot_frames(tel, sh)[0]
        fits[sh["id"]] = fr["cam"].get("move_fit")
    dutch_pan = next(sh["id"] for sh, s in zip(tel["shots"], shots)
                     if s["size"] == "close-up" and s.get("angle") == "dutch" and s["camera"]["move"] == "pan-left")
    f = fits[dutch_pan]
    assert f and f["move"] == "pan-left" and f["asked"] == 50.0 and 0 < f["used"] < 50.0
    items = {it["shot"]: it for it in dc.check_shot_sizes(tel, DS)["items"]}
    assert items[dutch_pan]["move_fit"]["used"] == f["used"]
    static = [sh["id"] for sh, s in zip(tel["shots"], shots) if not s.get("camera")]
    assert all(fits[i] is None for i in static)


def test_two_shot_loose_pair_is_not_hung_over_an_empty_floor(sample_tel):
    """Nit (G3 checker, 13_riya): a two-shot looser than a medium shares the spare height between headroom and the
    floor, so the feet are not left high over an empty floor; the faces stay in the band."""
    sh = next(s for s in sample_tel["shots"] if s["id"] == "13_riya")
    fr = dc._shot_frames(sample_tel, sh)[len(dc._shot_frames(sample_tel, sh)) // 2]
    feet = max(b[3] for ch in fr["chars"] if ch.get("focus") for b in ch["feet"])
    assert feet > .8 * 1920, feet
    fs = [(ch["face"][3] - ch["face"][1]) / 1920 for ch in fr["chars"] if ch.get("focus")]
    assert all(.13 <= f <= .30 for f in fs), fs
