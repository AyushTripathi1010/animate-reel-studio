"""Engine v2 G1: the flat look, safe-zone layout slots, hand-offs and preview speed.

Flat style (docs/ENGINE_V2_LOG.md G1): no gradients; cel shadows from one light direction; optional rim light.
- head mask: at most 4 colours each covering >= 0.3 % of the head skin area, together >= 98 % of it
- no ramps: the share of neighbouring pixel pairs that differ by 1-3 levels (the signature of a gradient) stays
  tiny on v2 backgrounds and frames, while the legacy gradient look scores far higher (so the metric works)
- the shadow side follows the light; rim light appears only when asked for
- format-2 episodes (the v2 showcase and Part 1 / samples migrated in memory) have zero safe-zone failures
"""
import time

import cairo
import numpy as np
import pytest
import yaml

from engine import ROOT, bg2, backgrounds, characters as chars, direction_check as dc, flat, render, rig, schema

HUMANS = [c for c in chars.list_characters() if chars.load_character(c).get("kind", "human") == "human"]
SHOWCASE = "samples/v2_showcase.yaml"


def _arr(s):
    s.flush()
    w, h, st = s.get_width(), s.get_height(), s.get_stride()
    return np.frombuffer(s.get_data(), np.uint8).reshape(h, st // 4, 4)[:, :w]


def _head(cid, light="upper-left", f=.3, rim_col=None):
    """-> (C, BGRA array, eroded head-skin mask) of the head drawn alone (no face features)."""
    C = rig.build(chars.load_character(cid))
    pose = rig.make_pose(C, f=f, mood="idle", t=.4, blink=0.0)
    J = rig.solve(C, pose)
    S = cairo.ImageSurface(cairo.FORMAT_ARGB32, 500, 500)
    M = cairo.ImageSurface(cairo.FORMAT_A8, 500, 500)
    c, m = cairo.Context(S), cairo.Context(M)
    k = 1.6
    for cc in (c, m):
        cc.translate(250, 260); cc.scale(k, k); cc.translate(-J["head"][0], -J["head"][1])
    rig.draw_head(c, C, J, pose, flat.ink_width(k), flat.light_vec(light), features=False, rim_col=rim_col)
    m.translate(*J["head"]); m.rotate(J["head_rot"]); rig.head_path_fn(m, C)(); m.fill()
    M.flush()
    mask = np.frombuffer(M.get_data(), np.uint8).reshape(500, M.get_stride())[:, :500] == 255
    er = mask.copy()
    for dy in range(-3, 4):                      # erode: drop the ink outline and anti-aliased rim
        for dx in range(-3, 4):
            er &= np.roll(np.roll(mask, dy, 0), dx, 1)
    return C, _arr(S), er


def _rgb(h):
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)])


def ramp_share(a):
    """Share of neighbouring pixel pairs whose colours differ by 1..3 levels (gradient steps)."""
    a = a[..., :3].astype(int)
    dh = np.abs(np.diff(a, axis=1)).max(-1)
    dv = np.abs(np.diff(a, axis=0)).max(-1)
    return float(((dh > 0) & (dh <= 3)).mean() + ((dv > 0) & (dv <= 3)).mean()) / 2


@pytest.mark.parametrize("cid", HUMANS)
def test_head_mask_has_at_most_four_flat_colours(cid):
    C, a, er = _head(cid)
    px = a[er][:, :3]
    cols, counts = np.unique(px, axis=0, return_counts=True)
    share = counts / er.sum()
    big = share >= .003
    assert big.sum() <= 4, f"{cid}: {big.sum()} colours in the head mask"
    assert share[big].sum() >= .98, f"{cid}: head mask is not flat ({share[big].sum():.3f} covered)"


@pytest.mark.parametrize("cid", ["bunty", "mummy", "sir"])
def test_shadow_side_follows_light(cid):
    side = {}
    for light in ("upper-left", "upper-right"):
        C, a, er = _head(cid, light, f=0.0)
        bgr = a[..., [2, 1, 0]].astype(int)
        shade = er & (np.abs(bgr - _rgb(C["skin_d"])).max(-1) <= 2)
        assert shade.sum() > .03 * er.sum(), f"{cid}: no cel shadow"
        side[light] = np.nonzero(shade)[1].mean() - np.nonzero(er)[1].mean()
    assert side["upper-left"] > 10 and side["upper-right"] < -10, side


def test_rim_light_only_when_asked():
    rim = "fff1d0"
    out = {}
    for col in (None, rim):
        C = rig.build(chars.load_character("bunty"))
        S = cairo.ImageSurface(cairo.FORMAT_ARGB32, 400, 800)
        c = cairo.Context(S)
        c.set_source_rgb(.1, .1, .2); c.paint()
        rig.render(c, C, 200, 760, 1.0, light=flat.light_vec("upper-left"), rim_col=col, f=.3, t=.4)
        bgr = _arr(S)[..., [2, 1, 0]].astype(int)
        out[col] = int((np.abs(bgr - _rgb(rim)).max(-1) <= 3).sum())
    assert out[None] == 0 and out[rim] > 200, out


def _bg(fn):
    S = cairo.ImageSurface(cairo.FORMAT_ARGB32, 720, 1280)
    fn(cairo.Context(S))
    return _arr(S)


def test_v2_classroom_has_no_ramps():
    assert ramp_share(_bg(lambda c: bg2.draw(c, "classroom", 1.0, 3.0, {}, None))) < .006


@pytest.mark.parametrize("name", ["classroom", "night-room", "stage", "abandoned-house", "dark-corridor",
                                  "rooftop-sunrise"])
def test_legacy_backgrounds_flatten_in_v2(name):
    pal = backgrounds.palette_for(name, None, None)
    flat_s = ramp_share(_bg(lambda c: backgrounds.draw_background(c, name, 1.0, 3.0, {}, pal, flat=True)))
    legacy = ramp_share(_bg(lambda c: backgrounds.draw_background(c, name, 1.0, 3.0, {}, pal)))
    assert flat_s < .012, (name, flat_s)
    assert legacy > 2 * flat_s, (name, legacy, flat_s)       # the metric does see the legacy gradients


def test_flat_mode_does_not_leak_into_legacy():
    pal = backgrounds.palette_for("night-room", None, None)
    a = _bg(lambda c: backgrounds.draw_background(c, "night-room", 1.0, 3.0, {}, pal))
    backgrounds.draw_background(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8)), "night-room", 1.0,
                                3.0, {}, pal, flat=True)
    b = _bg(lambda c: backgrounds.draw_background(c, "night-room", 1.0, 3.0, {}, pal))
    assert backgrounds.FLAT is False
    assert np.array_equal(a, b)


@pytest.fixture(scope="module")
def showcase():
    return render.prepare(ROOT / SHOWCASE)


def test_showcase_is_format2_with_all_twelve(showcase):
    assert showcase.get("v2") is True
    used = {c["who"] for s in showcase["shots"] for c in s["cast"]}
    assert set(chars.list_characters()) <= used


def test_v2_frames_have_no_ramps(showcase):
    for i in range(len(showcase["shots"])):
        s, _ = render.preview_frame(showcase, i, None)
        assert ramp_share(_arr(s)) < .015, showcase["shots"][i]["id"]
    r1 = render.prepare(ROOT / "episodes/part1.yaml")
    s, _ = render.preview_frame(r1, 1, None)
    assert ramp_share(_arr(s)) > .03          # the legacy look has gradients: the check would catch them


def _safe(ep):
    tel = dc.dry_telemetry(ep)
    ds = dc.direction_settings({})
    return [dc.check_safe_zone_skill(tel, ds), dc.check_safe_zone_platform(tel, ds)]


@pytest.mark.parametrize("path", [SHOWCASE, "episodes/part1.yaml", "samples/horror_sample.yaml",
                                  "samples/motivational_sample.yaml"])
def test_zero_safe_zone_failures_in_format2(path):
    ep = yaml.safe_load((ROOT / path).read_text())
    ep["format"] = 2                         # in memory only: the files stay format 1
    for r in _safe(ep):
        assert r["status"] == "pass", (path, r["id"], r.get("detail"), r.get("items"))


def test_hand_off_item_changes_hands(showcase):
    from engine import shots, stage2
    i = [s["id"] for s in showcase["shots"]].index("02_pappu")
    shot = showcase["shots"][i]
    d = render.preview_lengths(showcase)[i]
    seen = []
    for t in (.2, .8, 1.1, 1.7):
        cast, _ = shots.resolve_cast(shot, shot, t, d, 0, showcase["rigs"], None, slot_fn=stage2.slot_v2)
        cast = stage2.place_cast(cast, shot, shot, showcase, t, d)
        by = {st["who"]: st for st in cast}
        holder = None
        for who, st in by.items():
            pose = rig.make_pose(st["C"], **stage2._pose_kw(st))
            if "phone" in pose["held"].values():
                holder = who
        seen.append(holder)
        if .5 < t < 1.5:                      # during the pass both look at the hand-off point
            assert by["pappu"].get("look_at") == by["bunty"].get("look_at") is not None
    assert seen[0] == "pappu" and seen[-1] == "bunty", seen


def test_hand_off_hands_meet():
    """At the middle of a pass both near hands are at the same hand-off point (Remotion staging)."""
    from engine import shots, stage2
    R = render.prepare(ROOT / SHOWCASE)
    i = [s["id"] for s in R["shots"]].index("02_pappu")
    shot = R["shots"][i]
    d = render.preview_lengths(R)[i]
    t = .5 + .48                                 # at + 0.48 * dur: both reaches at full weight
    cast, _ = shots.resolve_cast(shot, shot, t, d, 0, R["rigs"], None, slot_fn=stage2.slot_v2)
    cast = stage2.place_cast(cast, shot, shot, R, t, d)
    pts = []
    for st in cast:
        pose = rig.make_pose(st["C"], **stage2._pose_kw(st))
        J = rig.solve(st["C"], pose)
        nk = "R" if J["depth"]["R"] <= J["depth"]["L"] else "L"
        h = J["hand"][nk]
        pts.append((st["root"][0] + h[0] * st["k"], st["root"][1] + h[1] * st["k"]))
    gap = np.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1])
    # G6: the hands hold opposite ends of the phone (its two grips, ~2.5 hand radii apart) at one height
    assert gap < 60 and abs(pts[0][1] - pts[1][1]) < 2, pts


def test_v2_schema_vocabulary():
    ep = yaml.safe_load((ROOT / SHOWCASE).read_text())
    assert schema.validate_episode(ep) == []                 # v2 moods, gestures, held items and pass
    errs = schema.validate_episode(dict(ep, format=1))       # format 1 keeps the legacy vocabulary
    assert any("unknown mood 'secretive'" in e or "unknown mood 'confused'" in e for e in errs), errs
    assert any("unknown gesture 'cower'" in e for e in errs), errs
    bad = dict(ep, shots=[dict(ep["shots"][1], **{"pass": {"item": "phone", "from": "pappu", "to": "sir"}})])
    assert any("pass to 'sir' is not in the shot's cast" in e for e in schema.validate_episode(bad))
    assert schema.episode_warnings(ep) == []


def test_preview_is_fast(showcase):
    render.preview_frame(showcase, 3, None)           # warm
    best = 1e9
    for _ in range(3):
        t0 = time.perf_counter()
        s, _ = render.preview_frame(showcase, 3, None)
        s.flush()
        best = min(best, time.perf_counter() - t0)
    assert (s.get_width(), s.get_height()) == (1080, 1920)
    assert best < .3, best
