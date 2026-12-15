"""Engine v2 S10 (G7) acting: anticipate / act / overshoot / settle curves, blinks every 2-4 s, never frozen (idle
breathing and sway), listener reactions with the mouth closed, the nine skill emotions on eyes, brows, mouth, body and
hands, group reactions in a wave 3-6 frames apart. Proof episode: samples/v2_acting.yaml.

Gates (engine/acting_gate.py, measured on the telemetry of a dry run, the same records the render writes):
- blink intervals 2-4 s (every character-shot long enough to show two blinks)
- at least one visible change per second per character (sliding 1 s windows, >= 2 px)
- a listener's mouth is closed while another character speaks
- every mood change overshoots its target (>= 3 % of its move) before it settles
- group reactions run in a wave, 3-6 frames apart
"""
import math

import cairo
import numpy as np
import pytest

from engine import ROOT, acting, acting_gate as ag, direction_check as dc, flat, rig, schema
from engine.characters import load_character

SAMPLE = "samples/v2_acting.yaml"
NINE = ("happy", "angry", "scared", "shocked", "sad", "smug", "confused", "suspicious", "embarrassed")


@pytest.fixture(scope="module")
def tel():
    return dc.dry_telemetry(ROOT / SAMPLE)


@pytest.fixture(scope="module")
def rep(tel):
    return ag.check(tel)


# ------------------------------------------------------------------ curves
@pytest.mark.parametrize("mood", sorted(set(acting.PROFILES) - {"default"}) + ["idle"])
def test_curve_anticipates_overshoots_and_settles(mood):
    prof = acting.profile(mood)
    n = int(acting.curve_len(prof) * 30) + 3
    w = [acting.curve(i / 30, prof) for i in range(n + 1)]
    assert w[0] == 0.0 and w[-1] == 1.0
    assert max(w) >= 1 + prof["o"] * .97, "overshoot peak"
    peak = int(np.argmax(w))
    if prof.get("freeze"):
        assert all(v == 0.0 for v in w[:prof["antic"] + 1]), "a take freezes before it pops"
    else:
        assert min(w[:peak]) <= -prof["a"] * .97, "anticipation dip"
    assert all(v >= 1.0 - 1e-9 for v in w[peak:]), "settles from above, no second dip"
    # smooth: no step bigger than the act phase allows (C1 keys, no jump)
    steps = np.abs(np.diff(w))
    assert steps.max() <= (1 + prof["o"] + prof["a"]) * 1.9 / (prof["act"] + prof["over"])
    # continuous in time (sub-frame samples)
    fine = [acting.curve(i / 600, prof) for i in range(int(acting.curve_len(prof) * 600) + 20)]
    assert np.abs(np.diff(fine)).max() < .12


def test_listener_pulse_returns_to_rest():
    d = acting.BEATS["nod"][0]
    w = [acting.pulse(i / 30, d) for i in range(int(d * 30) + 4)]
    assert w[0] == 0.0 and w[-1] == 0.0 and max(w) > 1.0


# ------------------------------------------------------------------ blinks / idle
@pytest.mark.parametrize("cid", ["sir", "bunty", "pappu", "riya", "dadi", "mummy", "chintu"])
def test_auto_blink_every_2_to_4_s(cid):
    C = rig.build(load_character(cid, ROOT))
    on = []
    prev = 0.0
    for f in range(60 * 30):
        b = rig.auto_blink(C, f / 30)
        if b > 0 and prev == 0:
            on.append(f / 30)
        prev = b
    gaps = np.diff(on)
    assert len(on) >= 14
    assert gaps.min() >= 2.0 - 1 / 30 and gaps.max() <= 4.0 + 1 / 30, gaps


def test_idle_never_freezes():
    for seed in (1, 77, 4242):
        v = [acting.idle(seed, i / 30) for i in range(90)]
        for k in ("lean", "tilt", "weight"):
            x = np.array([e[k] for e in v])
            for s in range(0, 60, 10):
                assert np.ptp(x[s:s + 30]) > 0, (seed, k, s)


# ------------------------------------------------------------------ schedules / waves
def _shot(react, cast=("a", "b", "c", "d")):
    return {"id": "t", "speaker": "a", "cast": [{"who": w, "mood": "idle"} for w in cast], "react": react}


def test_wave_explicit_gap_and_leader_order():
    keys = acting.schedule(_shot({"at": "1s", "mood": "shocked", "who": ["a", "b", "c", "d"], "leader": "c",
                                  "gap": 4}), 3.0, 30.0)
    on = {i: next(k for k in ks if k[1] == "shocked") for i, ks in keys.items()}
    order = sorted(on, key=lambda i: on[i][3][1])
    assert order[0] == 2                                   # the leader first
    assert order[1:] == [1, 3, 0]                          # then by distance from the leader in the row
    fr = [round(on[i][0] * 30) for i in order]
    assert fr[0] == 30 and np.all(np.diff(fr) == 4)


def test_wave_random_gaps_in_3_to_6_frames():
    for t0 in (.5, 1.1, 1.73, 2.2):
        keys = acting.schedule(_shot({"at": t0, "mood": "happy", "who": "all"}), 4.0, 30.0)
        fr = sorted(round(next(k for k in ks if k[1] == "happy")[0] * 30) for ks in keys.values())
        gaps = np.diff(fr)
        assert len(fr) == 4 and gaps.min() >= 3 and gaps.max() <= 6, gaps


def test_simultaneous_mood_keys_become_a_wave():
    shot = {"id": "t2", "speaker": "b", "cast": [{"who": w, "mood": [{"t": 0, "mood": "idle"},
                                                                     {"t": "50%", "mood": "happy"}]}
                                                 for w in ("a", "b", "c")]}
    keys = acting.schedule(shot, 2.0, 30.0)
    first = {i: ks[1] for i, ks in keys.items()}
    assert first[1][3][1] == 0                             # the speaker leads
    fr = sorted(round(k[0] * 30) for k in first.values())
    assert 3 <= fr[1] - fr[0] <= 6 and 3 <= fr[2] - fr[1] <= 6


# ------------------------------------------------------------------ the nine emotions
def _draw(C, pose):
    J = rig.solve(C, pose)
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 420, 760)
    c = cairo.Context(s)
    c.translate(210, 730)
    rig.draw(c, C, J, pose, lw=flat.ink_width(.9))
    a = np.frombuffer(s.get_data(), np.uint8).reshape(760, s.get_stride() // 4, 4)[:, :420]
    return a.astype(np.int16), J


@pytest.mark.parametrize("mood", NINE)
def test_nine_emotions_use_eyes_brows_mouth_body_and_hands(mood):
    idle, e = rig.expr("idle"), rig.expr(mood)
    # eyes (shape or openness / pupils), brows, mouth
    assert e.get("eyes") != idle.get("eyes") or abs(e["open"] - idle["open"]) >= .15 or \
        abs(e["pupil"] - idle["pupil"]) >= .15 or e.get("glance"), "eyes"
    assert abs(e["brow"] - idle["brow"]) >= .05 or abs(e.get("tilt", 0) - idle.get("tilt", 0)) >= .2, "brows"
    assert e["mouth"] != idle["mouth"] or abs(e["smile"] - idle["smile"]) >= .3, "mouth"
    # body: lean, head pitch, roll, crouch or a bounce
    b = acting.body(mood, 2.0, 1.0)
    assert max(abs(b["lean"]), abs(b["hp"]), abs(b["tilt"]), b["crouch"], b["bob"]) >= .05, "body"
    # hands: a gesture of the mood's own
    C = rig.build(load_character("bunty", ROOT))
    assert rig._gesture_of(C, mood, None) not in ("none", None), "hands"
    # and it shows: drawn pose vs idle differ in the face box and in the arms
    pi = rig.make_pose(C, mood="idle", t=1.0, blink=0.0)
    pm = rig.make_pose(C, mood=mood, t=1.0, blink=0.0, emo=acting.body(mood, 2.0, 1.0))
    a0, J0 = _draw(C, pi)
    a1, J1 = _draw(C, pm)
    diff = (np.abs(a1 - a0).max(axis=2) > 40)
    hy = int(730 + J0["head"][1])
    face = diff[max(0, hy - 90):hy + 90].sum()
    assert face > 300, ("face pixels changed", face)
    hand_moved = max(math.dist(J0["hand"][s_], J1["hand"][s_]) for s_ in "RL")
    assert hand_moved > 15, ("hands", hand_moved)


def test_listener_mouth_is_closed_and_silent():
    C = rig.build(load_character("pappu", ROOT))
    for mood in NINE + ("laugh", "idle"):
        p = rig.make_pose(C, mood=mood, talk=1.0, listen=True, t=.7)
        m = rig.mouth_shape(p["expr"], p.get("talk", 0.0))
        assert m not in acting.OPEN_SHAPES, (mood, m)
        assert p.get("talk", 0.0) == 0.0
    assert rig.LISTEN_MOUTH["shock"] == "pursed" and rig.LISTEN_MOUTH["grin"] == "closed"


def test_acting_blend_keeps_bones_and_never_pops():
    """An arm that changes bend side (chin -> point) turns by rotation: bones keep their length, the elbow and the
    hand move a bounded step per frame, anticipation and overshoot included."""
    C = rig.build(load_character("sir", ROOT))
    prev = None
    worst = 0.0
    for i in range(-10, 75):
        w = acting.curve(i / 30, acting.profile("angry"))
        p = rig.make_pose(C, mood="angry", gesture="point", t=1.0, blink=0.0,
                          act=dict(mood="suspicious", gesture="chin", emo=None, w=w))
        J = rig.solve(C, p)
        for s_ in "RL":
            assert abs(math.dist(J["sh"][s_], J["elbow"][s_]) - C["upper"]) < .5
            assert abs(math.dist(J["elbow"][s_], J["hand"][s_]) - C["fore"]) < .5
        if prev is not None:
            worst = max(worst, max(math.dist(J["elbow"][s_], prev["elbow"][s_]) for s_ in "RL"))
        prev = J
    assert worst < C["upper"] * 1.3, worst


# ------------------------------------------------------------------ the proof (dry telemetry)
def test_proof_gate_passes(rep):
    assert rep["pass"], ag.format_report(rep)


def test_proof_blink_intervals(rep):
    b = rep["blinks"]
    assert b["intervals"] >= 3 and b["min"] >= ag.BLINK_MIN - 1 / 30 and b["max"] <= ag.BLINK_MAX + 1 / 30


def test_proof_every_character_changes_every_second(rep):
    a = rep["alive"]
    assert a["windows_frozen"] == 0 and a["min_change_px"] >= ag.ALIVE_PX


def test_proof_listeners_keep_the_mouth_closed(rep):
    lis = rep["listener"]
    assert lis["n"] > 300 and lis["open"] == 0


def test_proof_mood_changes_overshoot(rep):
    o = rep["overshoot"]
    assert o["n"] >= 9 and o["min"] >= ag.OVERSHOOT_MIN and o["with_anticipation"] >= o["n"] // 2


def test_proof_group_reactions_are_waves(rep):
    w = rep["waves"]
    assert w["n"] >= 2
    for r in w["rows"]:
        assert all(3 <= g <= 6 for g in r["gaps"]), r
    assert any(len(r["order"]) >= 3 for r in w["rows"])


def test_proof_emotions_start_together(rep):
    e = rep["emotion"]
    assert e["pass"] and e["n"] >= 9


def test_proof_has_all_nine_emotions(tel):
    seen = set()
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            seen.add((ch.get("act") or {}).get("mood") or ch.get("mood"))
    assert set(NINE) <= seen, set(NINE) - seen


def test_proof_hold_keeps_breathing_and_blinking(tel):
    """06_class is a hold (still: true): the gestures freeze, the characters still breathe, sway and blink."""
    rows = [(fr["f"], ch) for fr in tel["frames"] if fr["s"] == 5 for ch in fr.get("chars", [])]
    assert rows
    by = {}
    for f, ch in rows:
        by.setdefault(ch["id"], []).append(ch["act"])
    for who, acts in by.items():
        assert any(a["blink"] > 0 for a in acts), who
        q = np.array([a["q"][0] for a in acts])
        assert np.ptp(q[:, 0]) + np.ptp(q[:, 1]) > 1.0, who


def test_direction_check_acting_and_emotion(tel):
    r = dc.check(ROOT / SAMPLE, telemetry=tel)
    items = {c["id"]: c for c in r["checks"]}
    assert items["acting"]["status"] == "pass", items["acting"]
    assert items["emotion"]["status"] == "pass", items["emotion"]


# ------------------------------------------------------------------ schema
def _ep(react=None, listen=None):
    cast = [{"who": "bunty"}, {"who": "pappu"}]
    if listen is not None:
        cast[1]["listen"] = listen
    shot = {"id": "a", "bg": "classroom", "speaker": "bunty", "line": "hello there", "cast": cast}
    if react is not None:
        shot["react"] = react
    return {"id": "t", "format": 2, "genre": "comedy", "shots": [shot]}


@pytest.mark.parametrize("react,ok", [
    ({"at": "50%", "mood": "shocked", "who": ["bunty", "pappu"]}, True),
    ({"at": 1.0, "mood": "happy", "who": "all", "gap": [3, 6], "leader": "pappu"}, True),
    ([{"at": .5, "mood": "sad", "who": "pappu"}], True),
    ({"at": "50%", "who": "all"}, False),                                   # no mood
    ({"at": "50%", "mood": "grumpy-ish", "who": "all"}, False),             # unknown mood
    ({"at": "50%", "mood": "happy", "who": ["nobody"]}, False),             # not in the cast
    ({"at": "50%", "mood": "happy", "who": "all", "gap": 40}, False),       # gap out of range
    ({"at": "50%", "mood": "happy", "who": "all", "leader": "nobody"}, False),
    ("shocked", False),
])
def test_schema_react(react, ok):
    errs, _ = schema.check_episode(_ep(react=react))
    assert (not [e for e in errs if "react" in e]) == ok, errs


def test_schema_listen_must_be_bool():
    errs, _ = schema.check_episode(_ep(listen="yes"))
    assert any("listen" in e for e in errs)
    errs, _ = schema.check_episode(_ep(listen=False))
    assert not any("listen" in e for e in errs)


def test_proof_is_valid_format_2():
    import yaml
    data = yaml.safe_load((ROOT / SAMPLE).read_text())
    errs, _ = schema.check_episode(data)
    assert not errs, errs
    assert data["format"] == 2
