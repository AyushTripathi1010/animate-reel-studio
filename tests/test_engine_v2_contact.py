"""Engine v2 S8 + S9 (G6) contact: handshake, give (object hand-off, Remotion phone-pass staging), hug, sit / stand.
Proof episode: samples/v2_contact.yaml ("Topper Ka Phone").

Gates (engine/contact_gate.py):
- handshake: both hands on one pixel (<= 1 px) on every contact frame; 2-3 shared bounces; the receiver looks at
  the offered hand first
- give: every gripping hand on its grip point (<= 2 px) on every frame; ownership A -> both (>= 3 frames) -> B
- hug: near hands on the other's body while the embrace is closed; near arm drawn over the other's body (pixels)
- stand: hips forward before the rise; sit: the chair squashes on landing
"""
import copy

import pytest
import yaml

from engine import ROOT, contact, contact_gate as cg, direction_check as dc, eyeline, render, schema

SAMPLE = "samples/v2_contact.yaml"
GIVE_PHONE, SHAKE, INSERT, SIT, GIVE_NOTE, HUG, DADI = range(7)


@pytest.fixture(scope="module")
def tel():
    return dc.dry_telemetry(ROOT / SAMPLE)


@pytest.fixture(scope="module")
def rep(tel):
    return cg.check(tel)


@pytest.fixture(scope="module")
def R():
    return render.prepare(ROOT / SAMPLE)


def _contacts(tel, si, kind):
    return [(fr, c) for fr in tel["frames"] if fr["s"] == si for c in fr.get("contacts") or () if c["type"] == kind]


# ------------------------------------------------------------------ the gate on the proof episode
def test_contact_gate_passes_on_the_proof(rep):
    assert rep["pass"], cg.format_report(rep)
    assert len(rep["handshake"]) == 2 and len(rep["give"]) == 3 and len(rep["hug"]) == 1
    assert {x["kind"] for x in rep["sit_stand"]} == {"sit", "stand"}


def test_handshake_hands_on_one_pixel(tel, rep):
    con = [c for _, c in _contacts(tel, SHAKE, "handshake") if c["contact"]]
    assert len(con) >= 18
    assert max(c["dist"] for c in con) <= cg.HS_TOL
    whole = [x for x in rep["handshake"] if x["shot"] == SHAKE][0]
    assert 2 <= whole["bounces"] <= 3
    assert whole["look_frames"] > 0                       # the receiver stares at the offered hand


def test_handshake_hold_is_still_and_in_contact(tel):
    hold = [c for _, c in _contacts(tel, SHAKE, "handshake") if c["phase"] == "hold"]
    assert hold and all(c["contact"] and c["bounce"] == 0.0 for c in hold)
    assert max(c["dist"] for c in hold) <= cg.HS_TOL


def test_give_grips_and_ownership(rep):
    for g in rep["give"]:
        assert g["grip_max"] <= cg.GRIP_TOL, g
        A, B = g["who"]
        assert [o for o, _ in g["ownership"]] == [[A], [A, B], [B]], g["ownership"]
        assert g["both_frames"] >= cg.BOTH_MIN


def test_give_both_frames_at_24_fps():
    t24 = dc.dry_telemetry(ROOT / SAMPLE, fps=24)
    r = cg.check(t24)
    assert r["pass"], cg.format_report(r)
    assert min(r["summary"]["both_frames"]) >= cg.BOTH_MIN


def test_give_object_follows_the_hands(tel):
    rows = _contacts(tel, GIVE_PHONE, "give")
    starts = [c["centre"] for _, c in rows if c["holders"] == ["pappu"]]
    ends = [c["centre"] for _, c in rows if c["holders"] == ["bunty"]]
    assert starts and ends and abs(starts[0][0] - ends[-1][0]) > 40     # it travels from one to the other


def test_hug_hands_on_the_other_body(rep):
    h = rep["hug"][0]
    assert h["pass"] and h["checks"] > 40 and h["max_off"] <= cg.HUG_TOL


def test_stand_hips_forward_before_rise_and_sit_squash(rep):
    stands = [x for x in rep["sit_stand"] if x["kind"] == "stand"]
    assert len(stands) == 2
    for s in stands:
        assert s["hips_forward_f"] < s["rise_f"], s
    sit = [x for x in rep["sit_stand"] if x["kind"] == "sit"][0]
    assert sit["squash_max"] > 0


def test_cup_give_between_a_kid_and_a_grandma_is_reachable(tel):
    rows = _contacts(tel, DADI, "give")
    assert rows and all(c["ok"] for _, c in rows)          # contact.space cheats the pair inside both reaches


# ------------------------------------------------------------------ pixels
def _px(R, si, t):
    d = render.preview_lengths(R)[si]
    return cg.measure_frame(R, si, t, d)


def test_pixels_handshake_clasp(R):
    res = [r for r in _px(R, SHAKE, 1.75) if r["type"] == "handshake"]
    assert res and all(r["pass"] for r in res), res


def test_pixels_insert_of_the_hands(R):
    res = [r for r in _px(R, INSERT, .4) if r["type"] == "handshake"]
    assert res and all(r["pass"] for r in res), res


def test_pixels_give_both_hold(R):
    for si, t in ((GIVE_PHONE, .45 + .6 * 1.25 / 1.2), (GIVE_NOTE, .35 + .6)):
        res = [r for r in _px(R, si, t) if r["type"] == "give"]
        assert res and all(r["pass"] for r in res), (si, res)


def test_pixels_hug_near_arm_over_the_other(R):
    res = [r for r in _px(R, HUG, 1.3) if r["type"] == "hug"]
    assert res and all(r["pass"] for r in res), res
    assert all(res[0]["over"].values()) and all(res[0]["touch"].values())


# ------------------------------------------------------------------ the gate catches defects
def test_gate_fails_on_a_slipping_grip_and_a_short_both(tel):
    bad = copy.deepcopy(tel)
    hit = False
    for fr in bad["frames"]:
        for c in fr.get("contacts") or ():
            if c["type"] == "give" and c["holders"] == ["pappu", "bunty"] and not hit:
                c["grips"][0]["d"] = 3.5
                hit = True
    r = cg.check(bad)
    assert not r["pass"] and not [g for g in r["give"] if g["shot"] == GIVE_PHONE][0]["pass"]
    bad = copy.deepcopy(tel)
    n = 0
    for fr in bad["frames"]:
        for c in fr.get("contacts") or ():
            if c["type"] == "give" and fr["s"] == GIVE_NOTE and len(c["holders"]) == 2:
                n += 1
                if n > 2:
                    c["holders"] = [c["who"][1]]
    r = cg.check(bad)
    assert not [g for g in r["give"] if g["shot"] == GIVE_NOTE][0]["pass"]


def test_gate_fails_on_hands_apart(tel):
    bad = copy.deepcopy(tel)
    for fr in bad["frames"]:
        for c in fr.get("contacts") or ():
            if c["type"] == "handshake" and c["contact"]:
                c["dist"] = 1.6
                break
    assert not cg.check(bad)["pass"]


# ------------------------------------------------------------------ direction check, eyelines, audio
def test_direction_check_contact_item(tel):
    rep_ = dc.check(ROOT / SAMPLE, telemetry=tel)
    by = {c["id"]: c for c in rep_["checks"]}
    assert by["contact"]["status"] == "pass", by["contact"]
    for cid in ("foot_slide", "head_turn", "eyelines", "height_ratio", "safe_zone_skill", "safe_zone_platform",
                "shot_sizes", "angles", "cast_visibility"):
        assert by[cid]["status"] in ("pass", "warn"), (cid, by[cid]["detail"], by[cid]["items"][:3])


def test_contact_partner_is_looked_at_before_the_action(R):
    shot = R["shots"][SHAKE]
    d = render.preview_lengths(R)[SHAKE]
    st = {"who": "bunty", "i": 0, "look_spec": None, "entry": {}}
    segs = eyeline.segments(R, shot, st, d)
    a = contact.actions(shot, d)[0]
    assert any(lk == "at:sir" and t <= max(0.0, a["at"] - contact.LOOK_LEAD) + 1e-6 or
               lk == "at:sir" and t <= eyeline.CUT_TURN + 1e-6 for t, lk in segs), segs


def test_sfx_events():
    ep = yaml.safe_load((ROOT / SAMPLE).read_text())
    shake = ep["shots"][SHAKE]
    ev = contact.sfx_events(shake, 3.0)
    assert [n for _, n, _, _ in ev].count("contact-pat") == 3
    give = contact.sfx_events(ep["shots"][GIVE_PHONE], 3.2)
    assert [n for _, n, _, _ in give] == ["contact-tap"]
    sit = contact.sfx_events(ep["shots"][SIT], 3.0)
    assert {n for _, n, _, _ in sit} == {"contact-plop", "contact-creak"}
    quiet = dict(shake, action=[dict(shake["action"][0], sfx=False)])
    assert contact.sfx_events(quiet, 3.0) == []


# ------------------------------------------------------------------ schema, aliases, legacy
def test_schema_accepts_the_proof_and_rejects_bad_actions():
    ep = yaml.safe_load((ROOT / SAMPLE).read_text())
    assert schema.validate_episode(ep) == []
    bad = copy.deepcopy(ep)
    bad["shots"][SHAKE]["action"] = [{"handshake": ["sir", "bunty"], "bounces": 5},
                                      {"handshake": ["sir", "pappu"]},
                                      {"give": {"from": "sir", "to": "bunty", "item": "spaceship"}},
                                      {"sit": "bunty", "chair": "throne"}]
    errs = schema.validate_episode(bad)
    assert any("bounces must be 2 or 3" in e for e in errs), errs
    assert any("'pappu' is not in the shot's cast" in e for e in errs), errs
    assert any("unknown item 'spaceship'" in e for e in errs), errs
    assert any("chair must be one of" in e for e in errs), errs
    legacy = dict(copy.deepcopy(ep), format=1)
    assert any("action needs format: 2" in w for w in schema.episode_warnings(legacy))


def test_pass_alias_is_a_give():
    shot = {"id": "x", "pass": {"item": "phone", "from": "pappu", "to": "bunty", "at": "0.5s", "dur": 1.0}}
    acts = contact.actions(shot, 3.0)
    assert len(acts) == 1 and acts[0]["kind"] == "give"
    assert (acts[0]["a"], acts[0]["b"], acts[0]["item"]) == ("pappu", "bunty", "phone")
    assert acts[0]["at"] == pytest.approx(.5)


def test_since_starts_before_the_shot():
    acts = contact.actions({"action": [{"handshake": ["a", "b"], "since": "1.2s"}]}, 2.0)
    assert acts[0]["at"] == pytest.approx(-1.2)


def test_legacy_episodes_have_no_contact():
    for p in ("episodes/part1.yaml", "samples/horror_sample.yaml", "samples/motivational_sample.yaml"):
        ep = yaml.safe_load((ROOT / p).read_text())
        assert all(contact.actions(s, 3.0) == [] for s in ep["shots"]), p


def test_seated_cast_without_action_gets_a_chair(R):
    from engine import shots, stage2
    shot = copy.deepcopy(R["shots"][DADI])
    shot.pop("action")
    shot.pop("_contact_cache", None)
    d = render.preview_lengths(R)[DADI]
    cast, _ = shots.resolve_cast(shot, shot, 1.0, d, 0, R["rigs"], None, slot_fn=stage2.slot_v2)
    cast = stage2.place_cast(cast, shot, shot, R, 1.0, d)
    dadi = [s for s in cast if s["who"] == "dadi"][0]
    assert dadi["act_sit"]["w"] == 1.0 and dadi["chair"]["kind"] == "plastic"


# ------------------------------------------------------------------ G6 fix: free limbs stay off the partner
def test_limb_gate_passes_on_the_proof(rep):
    """No elbow or free hand inside the partner's face or torso (Mummy's elbow in Chintu's cheek after the note,
    Dadi's arm and fist at Chintu's face during the stand and the cup, Sir's open hand on Bunty's belly)."""
    lm = rep["limbs"]
    assert lm["pass"], lm["hits"]
    assert lm["checks"] > 1000


def test_limb_gate_catches_an_elbow_in_a_face(tel):
    bad = copy.deepcopy(tel)
    fr = next(f for f in bad["frames"] if f["s"] == GIVE_NOTE and f["t"] > 2.0)
    by = {c["id"]: c for c in fr["chars"]}
    fb = by["chintu"]["face"]
    by["mummy"]["rig"]["j"]["elbow"][0] = [(fb[0] + fb[2]) / 2, (fb[1] + fb[3]) / 2]
    r = cg.check(bad)
    assert not r["pass"] and not r["limbs"]["pass"]
    assert r["limbs"]["fail"][0]["who"] == "mummy" and r["limbs"]["fail"][0]["into"] == "chintu"
    assert dc.check_contact(bad, None)["status"] == "fail"


def test_limb_gate_leaves_out_the_hug_and_the_contact_hands(tel):
    """The huggers wrap each other and the give / handshake hands meet between the two: not intrusions."""
    frames = [f for f in tel["frames"] if f["s"] in (HUG, GIVE_NOTE, SHAKE)]
    assert cg.limbs(frames)["pass"]
    hugs = [f for f in tel["frames"] if any(c["type"] == "hug" for c in f.get("contacts") or ())]
    assert len(hugs) > 20 and cg.limbs(hugs)["pass"]


def _sir():
    from engine.characters import load_character
    from engine import rig
    return rig, rig.build(load_character("sir"))


def test_free_elbow_is_cleared_from_a_neighbour():
    """A hand held at the chest (hold): the elbow that would flare into a neighbour standing at touching distance
    stays behind the clearance line, the hand close to where it was; the far side is untouched."""
    rig, C = _sir()
    free = rig.make_pose(C, f=-.3, gesture="hold", item="note")
    J0 = rig.solve(C, free)
    s_ = min("RL", key=lambda k: J0["elbow"][k][0])            # the elbow furthest to the screen left
    lim = J0["elbow"][s_][0] + 40.0
    p = rig.make_pose(C, f=-.3, gesture="hold", item="note", clear={-1: (lim,)})
    J = rig.solve(C, p)
    w = C["upper_w"] * rig.ELBOW_W
    assert J["elbow"][s_][0] - w >= lim - 1.0
    assert rig.dist(J["hand"][s_], J0["hand"][s_]) < C["fore"] * .6
    o = "L" if s_ == "R" else "R"
    assert J["elbow"][o] == J0["elbow"][o] and J["hand"][o] == J0["hand"][o]


def test_free_elbow_clearance_is_continuous():
    """A neighbour stepping in a pixel at a time tucks the elbow in a pixel at a time (no popping arm)."""
    rig, C = _sir()
    J0 = rig.solve(C, rig.make_pose(C, f=-.3, gesture="hold", item="note"))
    s_ = min("RL", key=lambda k: J0["elbow"][k][0])
    prev = None
    worst = 0.0
    for i in range(30):
        lim = J0["elbow"][s_][0] + i * 1.0
        J = rig.solve(C, rig.make_pose(C, f=-.3, gesture="hold", item="note", clear={-1: (lim,)}))
        if prev is not None:
            worst = max(worst, rig.dist(J["elbow"][s_], prev[0]), rig.dist(J["hand"][s_], prev[1]))
        prev = (J["elbow"][s_], J["hand"][s_])
    assert worst < 6.0, worst


def test_spread_hand_folds_down_as_a_partner_comes_close():
    """Open arms beside someone at touching distance: the near hand stops short of the line and, once there is
    no room for an arm that reads, folds down to the relaxed hang, smoothly as the line comes in."""
    rig, C = _sir()
    p0 = rig.make_pose(C, f=0.0, gesture="open-arms")
    J0 = rig.solve(C, p0)
    s_ = max("RL", key=lambda k: p0["hands"][k][0])
    sh = J0["sh"][s_]
    ext = C["hand_r"] * 1.3
    prev, worst = None, 0.0
    for i in range(180):
        lim = p0["hands"][s_][0] + ext - i * 1.0
        rest = rig.rest_hand(C, J0, s_, 0.0)
        if lim < rest[0] + ext:                      # closer than the relaxed hang: nothing more to fold
            break
        p = rig.make_pose(C, f=0.0, gesture="open-arms", clear={1: (lim,)})
        h = p["hands"][s_]
        assert h[0] + ext <= lim + .05
        if prev is not None:
            worst = max(worst, rig.dist(h, prev))
        prev = h
    assert worst < 10.0, worst          # per 1-unit step of the line: a fast swing, never a one-frame pop
    assert p["hand_kind"][s_] == "relax"


def test_side_on_hold_elbow_hangs_down():
    """Someone in profile holding a cup at the chest: the elbows hang below the shoulders (no wing poking ahead)."""
    rig, C = _sir()
    J = rig.solve(C, rig.make_pose(C, f=.8, gesture="hold", item="cup"))
    for k in "RL":
        assert J["elbow"][k][1] > J["sh"][k][1] + C["upper"] * .5
