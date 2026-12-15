"""Engine v2 S6 (G4) walk gate: walk cycle with a settle step, turn on the spot, walkers out of step, the track
camera with per-layer parallax, footstep events. Proof episode: samples/v2_walk.yaml.

Gates (engine/walk_gate.py):
- planted-foot slide <= 0.5 px/frame (telemetry: world ankle x px per unit; pixels: the drawn sole's centroid)
- body bob 1-3 % of the standing height, peak to peak per step
- background scroll = walker speed x layer depth factor +-2 % (pixels, phase correlation of the set layer)
- walkers together 0.1-0.4 of a step apart; the tracked walker held within 2 % of the width
"""
import time

import numpy as np
import pytest

from engine import ROOT, direction_check as dc, render, rig, rig_gate, schema, walk, walk_gate as wg
from engine.characters import load_character

SAMPLE = "samples/v2_walk.yaml"
WALK_IN, TRACK, TRACK_LOW, HOME = 0, 2, 3, 4


@pytest.fixture(scope="module")
def tel():
    return dc.dry_telemetry(ROOT / SAMPLE)


@pytest.fixture(scope="module")
def R():
    return render.prepare(ROOT / SAMPLE)


def _walker_frames(tel, si, who):
    return [(fr, ch) for fr in tel["frames"] if fr["s"] == si for ch in fr["chars"] if ch["id"] == who]


def test_sample_is_valid_format2():
    ep = schema.load_episode(ROOT / SAMPLE)
    assert ep["format"] == 2 and schema.episode_warnings(ep) == []


@pytest.mark.parametrize("si,who", [(WALK_IN, "bunty"), (HOME, "mummy")])
def test_walk_in_lands_exactly_on_the_mark_then_turns_on_the_spot(tel, si, who):
    seq = _walker_frames(tel, si, who)
    w0 = seq[0][1]["walk"]
    assert w0["mode"] == "to" and abs(w0["dx"]) > 300          # starts off the frame
    assert any(ch["walk"]["walking"] for _, ch in seq)
    after = [ch for _, ch in seq if not ch["walk"]["walking"] and _ is not seq[0][0]][-12:]
    for ch in after:
        assert ch["walk"]["dx"] == 0.0                             # standing on its mark, exactly
    # after arriving the feet stay where they landed: a turn lifts them in place, it never slides them
    arrived = [ch for _, ch in seq if ch["walk"]["walking"] is False and ch["walk"]["x"] == seq[-1][1]["walk"]["x"]]
    xs = {tuple(ch["walk"]["foot_x"]) for ch in arrived}
    assert len(xs) == 1, xs


def test_planted_feet_do_not_slide_telemetry(tel):
    r = wg.foot_slide(tel)
    assert r["contacts"] > 1000
    assert r["max_px"] <= wg.SLIDE_MAX, r["over"][:5]
    assert r["max_floor_px"] <= wg.SLIDE_MAX


def test_body_bob_is_1_to_3_percent(tel):
    b = wg.bob(tel)
    whos = {(w["shot"], w["who"]) for w in b["walkers"]}
    assert {(WALK_IN, "bunty"), (TRACK, "bunty"), (TRACK, "pappu"), (HOME, "mummy")} <= whos
    for w in b["walkers"]:
        assert wg.BOB_RANGE[0] <= w["bob"] <= wg.BOB_RANGE[1], w
        assert w["steps"] >= 3


def test_walkers_together_are_out_of_step(tel):
    ph = wg.phase(tel)
    assert {p["shot"] for p in ph["pairs"]} == {TRACK, TRACK_LOW}
    for p in ph["pairs"]:
        assert wg.PHASE_RANGE[0] <= p["min"] and p["max"] <= wg.PHASE_RANGE[1], p


def test_track_camera_holds_the_walker(tel):
    th = wg.track_hold(tel)
    assert {r["shot"] for r in th["shots"]} == {TRACK, TRACK_LOW}
    for r in th["shots"]:
        assert r["screen_range"] <= wg.TRACK_HOLD and r["world_range_units"] > 500, r


def test_parallax_layers_follow_depth(tel):
    px = wg.parallax(tel)
    assert px["order_ok"]
    names = {r["layer"] for r in px["layers"]}
    assert names == {"far", "wall", "fan"}
    for r in px["layers"]:
        assert abs(r["ratio"] / r["factor"] - 1) <= .01, r


def test_footsteps_are_events_on_planted_feet(tel):
    ev = wg.footsteps(tel)
    assert ev["events"] >= 30 and ev["ok"], ev["bad"]
    assert all({"t", "who", "foot", "f"} <= set(e) for e in tel["events"])


@pytest.mark.parametrize("si,f0,f1", [(TRACK, 30, 34), (TRACK, 45, 46), (TRACK_LOW, 20, 26)])
def test_pixel_background_scroll_is_speed_times_depth(R, si, f0, f1):
    d = render.preview_lengths(R)[si]
    r = wg.pixel_scroll(R, si, d, f0, f1)
    assert abs(r["walker_px"]) > 15
    assert r["ratio_err"] <= wg.SCROLL_TOL, r


@pytest.mark.parametrize("si,frames", [(WALK_IN, range(0, 100)), (TRACK, range(5, 60)), (HOME, range(0, 95))])
def test_pixel_planted_shoes_do_not_slide(R, si, frames):
    d = render.preview_lengths(R)[si]
    r = wg.pixel_slide(R, si, d, frames)
    assert r["n"] >= 20, r
    assert r["max_px"] <= wg.SLIDE_MAX, r["over"]


def test_crouch_keeps_the_stance_feet_planted():
    """G2 known issue: an animated crouch moved the stance feet; now the stance uses the shot's deepest crouch."""
    t = dc.dry_telemetry(ROOT / "samples/v2_rig.yaml")
    r = wg.foot_slide(t)
    assert r["max_px"] <= wg.SLIDE_MAX, r["over"][:5]


def test_direction_checker_runs_the_walk_checks(tel):
    rep = dc.check(ROOT / SAMPLE, telemetry=tel)
    by = {c["id"]: c for c in rep["checks"]}
    for cid in ("foot_slide", "walk", "track", "feet_on_ground", "cast_visibility", "safe_zone_skill"):
        assert by[cid]["status"] == "pass", (cid, by[cid]["detail"], by[cid]["items"][:3])
    assert by["contact"]["status"] == "info"          # S8/S9 (G6): automated; this sample has no contact


def test_walker_swing_foot_is_not_a_ground_contact(tel):
    worst, bad = rig_gate.feet_on_ground(tel)
    assert not bad and worst <= 1.0


def test_format1_has_no_walk_data():
    t = dc.dry_telemetry(ROOT / "episodes/part1.yaml")
    assert not t.get("events")
    assert not any(ch.get("walk") for fr in t["frames"] for ch in fr["chars"])
    rep = {c["id"]: c for c in dc.check(ROOT / "episodes/part1.yaml", telemetry=t)["checks"]}
    assert rep["foot_slide"]["status"] == "not-checked"


def _ep(shot_cast, camera=None, fmt=2):
    sh = {"id": "01_bunty", "speaker": "bunty", "dialogue": "Chalo.", "background": "classroom", "cast": shot_cast}
    if fmt == 2:
        sh["size"] = "two-shot"
    if camera:
        sh["camera"] = camera
    return {"format": fmt, "id": "t", "title": "t", "genre": "comedy", "language": "hinglish",
            "characters": ["bunty", "pappu"], "shots": [sh]}


def test_schema_walk_and_track():
    ok = _ep([{"who": "bunty", "walk": {"dir": "right"}}, {"who": "pappu", "walk": {"dir": "right"}}],
             {"move": "track", "who": "bunty"})
    assert schema.check_episode(ok)[0] == []
    unknown = _ep([{"who": "bunty", "walk": {"dir": "right", "speed": 3}}])
    assert any("speed" in w for w in schema.check_episode(unknown)[1])
    for bad in ({"dir": "up"}, {"from": "door"}, {"pace": 9}, {"start": "soon"}, {"lead": "X"}):
        assert any("walk" in e for e in schema.check_episode(_ep([{"who": "bunty", "walk": bad}]))[0]), bad
    bad_who = _ep([{"who": "bunty", "walk": {"dir": "right"}}], {"move": "track", "who": "pappu"})
    assert schema.check_episode(bad_who)[0]
    v1 = _ep([{"who": "bunty", "walk": {"dir": "right"}}], {"move": "track", "who": "bunty"}, fmt=1)
    errs, warns = schema.check_episode(v1)
    assert any("track" in e for e in errs) and any("walk" in w for w in warns)


@pytest.mark.parametrize("who,dist,d,pace", [("pappu", 400, 2.5, 1.0), ("bunty", 900, 3.0, 1.0),
                                               ("mummy", 150, 1.5, .7), ("sir", 600, 4.0, 1.4)])
def test_walk_plan_lands_on_the_mark_with_natural_steps(who, dist, d, pace):
    """A walk to a mark: whole steps of a natural length (each foot travels 2 x the step, the first a half), the
    two final feet centred exactly on the mark after the settle step, all inside the shot."""
    C = rig.build(load_character(who))
    mark = 360.0
    P = walk.plan(C, 1.0, mark, {"from": mark - dist, "pace": pace}, d)
    assert P is not None and P["mode"] == "to" and P["te"] <= d
    falls = P["falls"]
    assert falls[-1]["settle"] and not any(f["settle"] for f in falls[:-1])
    last = {f["side"]: f["x"] for f in falls}
    assert abs((last["R"] + last["L"]) / 2 - mark) < 1e-6
    lo, hi = walk.STRIDE_RANGE[0] * C["leg"], walk.STRIDE_RANGE[1] * C["leg"]
    for f in falls[1:-1]:
        assert lo <= abs(f["x"] - f["from"]) / 2 <= hi * 1.001, f
    # footfalls alternate feet, in time order
    assert all(a["side"] != b["side"] and a["t"] < b["t"] for a, b in zip(falls, falls[1:]))


def test_preview_with_walkers_is_fast(R):
    render.preview_frame(R, TRACK, 1.0)                 # warm
    best = 1e9
    for _ in range(3):
        t0 = time.perf_counter()
        s, _ = render.preview_frame(R, TRACK, 1.3)
        s.flush()
        best = min(best, time.perf_counter() - t0)
    assert (s.get_width(), s.get_height()) == (1080, 1920)
    assert best < .3, best


# ---------------------------------------------------------------- G4 check fixes: head snaps, touchdown skid, poke
def test_telemetry_records_the_head_turn_and_heads_never_snap(tel):
    """G4 check: a walker's look-back compared a stale (pre-walk) target with its walked x, so the head flipped
    0.8 -> -0.15 between two frames mid-walk. The sidecar now carries ht and the gate checks its rate."""
    assert all("ht" in ch for fr in tel["frames"] for ch in fr["chars"])
    r = wg.head_turn(tel)
    assert r["pairs"] > 900 and r["n_over"] == 0, r["over"][:5]
    rep = {c["id"]: c for c in dc.check(ROOT / SAMPLE, telemetry=tel)["checks"]}
    assert rep["head_turn"]["status"] == "pass", rep["head_turn"]["detail"]


@pytest.mark.parametrize("si", [TRACK, TRACK_LOW])
def test_walk_and_talk_heads_hold_still(tel, si):
    """Walkers walking together keep their offset, so neither head turns during the shot; the one behind looks
    ahead at the one in front (3/4 into the walk), the one in front looks back (nearly frontal)."""
    hts = {}
    for fr in tel["frames"]:
        if fr["s"] == si:
            for ch in fr["chars"]:
                hts.setdefault(ch["id"], set()).add(ch["ht"])
    xs = {ch["id"]: ch["walk"]["x"] for fr in tel["frames"] if fr["s"] == si for ch in fr["chars"]}
    front, back = sorted(xs, key=lambda w: -xs[w])
    assert hts[back] == {.8} and hts[front] == {-.15}, hts


def test_head_turn_gate_catches_a_snap():
    fr = lambda f, ht: {"f": f, "s": 0, "chars": [{"id": "a", "i": 0, "ht": ht, "facing": .8}]}
    t = {"fps": 30, "frames": [fr(0, .8), fr(1, .8), fr(2, -.15), fr(3, -.15)]}
    r = wg.head_turn(t)
    assert r["n_over"] == 1 and r["over"][0]["f"] == 2
    t60 = {"fps": 60, "frames": [fr(0, .8), fr(1, .7)]}
    assert wg.head_turn(t60)["n_over"] == 1               # 0.1 per frame at 60 fps is 0.2 at 30


def test_walker_passing_a_standing_speaker_turns_its_head_smoothly():
    """A walk past whoever it looks at: the head turns back as they fall behind, spread over the time the
    relative speed takes to cover the look-back band (not in one frame at the crossing)."""
    ep = {"format": 2, "id": "t", "title": "t", "genre": "comedy", "language": "hinglish",
          "characters": ["bunty", "pappu"],
          "shots": [{"id": "01_pappu", "speaker": "pappu", "background": "classroom", "size": "wide",
                     "dialogue": "Arre Bunty, ruk na, kahan bhaag raha hai itni jaldi mein?",
                     "cast": [{"who": "bunty", "walk": {"from": "off-left", "to": "off-right", "start": "0.0s"}},
                              {"who": "pappu", "position": "center"}]}]}
    t = dc.dry_telemetry(ep, ROOT, [3.5])
    r = wg.head_turn(t)
    assert r["n_over"] == 0, r["over"][:5]
    hts = [ch["ht"] for fr in t["frames"] for ch in fr["chars"] if ch["id"] == "bunty"]
    assert max(hts) == .8 and min(hts) == -.15
    turning = [h for h in hts if -.14 < h < .79]
    assert len(turning) >= 6                              # the turn back takes several frames


def test_swing_foot_meets_the_floor_only_when_it_stops():
    """G4 check: the lift reached 0 at 95 % of the swing while the foot still travelled, a 3 px touchdown skid.
    Now, whenever the sole is within the contact tolerance, the foot's remaining travel is negligible."""
    P = {"k": 1.0}
    fl = {"lift_t": 0.0, "t": 1.0, "x": 400.0}
    lift_h = 34.0
    for i in range(1, 1000):
        t = i / 1000
        x, h, planted = walk._foot(P, 0.0, fl, t, lift_h)
        assert not planted and h > 0
        if h <= .5:                                       # touching (design units: < 0.6 px at 1.2 px/unit)
            assert min(x, 400.0 - x) <= .1, (t, x, h)        # 0.12 px at 1.2 px per unit


def test_foot_slide_counts_every_sole_on_the_floor(tel):
    """The slide gate measures every foot whose sole is on its ground line, not only the ones the walk flags as
    planted (the skid hid behind the flag)."""
    r = wg.foot_slide(tel)
    flagged = sum(1 for fr in tel["frames"] for ch in fr["chars"] if ch.get("walk") and not ch["walk"]["glide"]
                  for s in (0, 1) if not ch["walk"]["planted"][s] and wg._planted(ch, s))
    assert flagged > 0                                    # unflagged contacts exist and are measured
    assert r["max_px"] <= wg.SLIDE_MAX, r["over"][:5]


def test_point_stops_short_of_the_face_it_points_at(tel):
    """G4 check: after his walk-in Bunty's ear sat on Sir's pointing fingertip. Reach clearance: the point stops a
    hand's width short of the neighbour's face and body; open arms do not reach across a walking partner."""
    n = 0
    for fr in tel["frames"]:
        if fr["s"] != WALK_IN:
            continue
        by = {ch["id"]: ch for ch in fr["chars"]}
        sir, bunty = by.get("sir"), by.get("bunty")
        if not sir or not bunty or bunty["walk"]["walking"]:
            continue
        tip = max(h[2] for h in sir["hands"])
        assert tip < bunty["face"][0] - 5, (fr["f"], tip, bunty["face"])
        n += 1
    assert n > 20
    for fr in tel["frames"]:
        if fr["s"] != TRACK_LOW:
            continue
        by = {ch["id"]: ch for ch in fr["chars"]}
        assert max(h[2] for h in by["bunty"]["hands"]) < by["pappu"]["face"][0], fr["f"]


def test_rig_clearance_bends_the_point_and_skips_an_overlapping_neighbour():
    """rig.make_pose(clear=): the pointing fingertip stops at the first clearance line it can clear, forearm level
    (elbow bent down); a line inside the pointer's own shoulder (someone overlapping it) is passed; a line just
    outside it (someone at touching distance, G6) folds the point into the raised finger at the chest."""
    C = rig.build(load_character("sir"))
    free = rig.make_pose(C, f=.3, gesture="point")
    hx = max(h[0] for h in free["hands"].values())
    lim = hx - 25.0                                        # the fingertip (hx + 2.4 r) must come back ~70
    p = rig.make_pose(C, f=.3, gesture="point", clear={1: (lim,)})
    s_ = max(p["hands"], key=lambda k: p["hands"][k][0])
    tip = p["hands"][s_][0] + C["hand_r"] * rig.HAND_EXT["point"]
    assert tip <= lim + 1e-6 and p.get("elbow_down") == [s_]
    J = rig.solve(C, p)
    assert abs(J["elbow"][s_][1] - J["hand"][s_][1]) < C["fore"] * .2          # forearm level
    # S10: a line well inside the shoulder is passed; one just entering it blends continuously from "fold at the
    # shoulder" to "passed" over rig.PASS_BAND hand radii (no frame-to-frame snap while a neighbour's arm moves)
    deep = J["sh"][s_][0] - rig.PASS_BAND * C["hand_r"] - 1.0
    inside = rig.make_pose(C, f=.3, gesture="point", clear={1: (deep, lim)})
    assert abs(max(h[0] for h in inside["hands"].values()) - p["hands"][s_][0]) < 1e-6
    xs = [max(h[0] for h in rig.make_pose(C, f=.3, gesture="point",
                                          clear={1: (J["sh"][s_][0] - u, lim)})["hands"].values())
          for u in np.linspace(-2.0, rig.PASS_BAND * C["hand_r"] + 2.0, 60)]
    assert max(abs(b - a) for a, b in zip(xs, xs[1:])) < 12.0, "an entering line must not snap the hand"
    close = rig.make_pose(C, f=.3, gesture="point", clear={1: (J["sh"][s_][0] + 5.0, lim)})
    assert close["hand_kind"][s_] == "point-up"
    assert close["hands"][s_][0] - J["sh"][s_][0] < C["fore"] * .35                # folded in front of the chest
    assert close["hands"][s_][1] < p["hands"][s_][1] + 1e-6 and close.get("elbow_down") == [s_]
    snatch = rig.make_pose(C, f=.3, gesture="snatch", clear={1: (lim,)})
    assert snatch["hands"] == rig.make_pose(C, f=.3, gesture="snatch")["hands"]
