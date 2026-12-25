"""IMPROVEMENTS.md B2: the hook block (text card, style, cold open), shot-1 hook defaults, count-up hook mode and the
hook check. Everything is off without `craft_version: 2` (format 2)."""
from __future__ import annotations

import copy
import os
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pack_fixtures import real_client, real_root  # noqa: E402,F401

from engine import acting, cutplan, direction_check as dc, hook as HK, inserts, presets as P, render, schema  # noqa: E402,E501
from engine.shots import SAFE_DESIGN  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "v2" / "comedy_test_scene.yaml"
FACTS = ROOT / "samples" / "v2" / "facts_short.yaml"


def _ep(craft=True, src=SAMPLE, **top):
    e = yaml.safe_load(src.read_text(encoding="utf-8"))
    if craft:
        e["craft_version"] = 2
    e.update(top)
    return e


# ------------------------------------------------------------------ gate and schema
def test_block_needs_format_2_and_craft():
    assert HK.block(_ep(craft=False, hook={"text": "x"})) is None
    assert HK.block(dict(_ep(hook={"text": "x"}), format=1)) is None
    b = HK.block(_ep(hook="  POV:   a  b "))
    assert b == {"text": "POV: a b", "style": None, "cold_open": None, "hold": HK.HOLD_MAX}
    assert HK.block(_ep(hook={"text": "x", "hold": 9}))["hold"] == HK.HOLD_MAX


def test_schema_checks_the_hook_block():
    errs, warns = schema.check_episode(_ep(hook={"text": "Kya?", "style": "pov", "cold_open": "04_bunty"}))
    assert not errs and not [w for w in warns if "hook" in w]
    errs, warns = schema.check_episode(_ep(hook={"style": "meme", "cold_open": "zz", "hold": 4, "size": 2}))
    assert any("hook.style" in e for e in errs) and any("hook.cold_open 'zz'" in e for e in errs)
    assert any("hook.hold" in e for e in errs) and any("hook.size" in w for w in warns)
    _e, warns = schema.check_episode(_ep(craft=False, hook={"text": "x"}))
    assert any("needs craft_version: 2" in w for w in warns)
    errs, _w = schema.check_episode(_ep(hook=5))
    assert any("hook must be" in e for e in errs)


def test_old_reel_with_a_hook_block_renders_as_before():
    R0 = render.prepare(_ep(craft=False))
    R1 = render.prepare(_ep(craft=False, hook={"text": "x", "cold_open": 4}))
    assert R1["hook"] is None
    assert [s["id"] for s in R1["shots"]] == [s["id"] for s in R0["shots"]]
    assert R1["shots"][0] == R0["shots"][0]
    assert "_camera_auto" not in schema.normalize_episode(_ep(craft=False))["shots"][1]


# ------------------------------------------------------------------ cold open
@pytest.mark.parametrize("co", ["04_bunty", 4])
def test_cold_open_moves_the_shot_first_once(co):
    ep = schema.normalize_episode(_ep(hook={"cold_open": co}))
    want = ["04_bunty", "01_pappu", "02_bunty", "03_pappu", "05_pappu", "s06_bunty"]
    assert HK.reorder(ep)["id"] == "04_bunty"
    assert [s["id"] for s in ep["shots"]] == want
    HK.reorder(ep)                                   # idempotent (the checker may order a rendered copy again)
    assert [s["id"] for s in ep["shots"]] == want
    R = render.prepare(_ep(hook={"cold_open": co}))
    assert [s["id"] for s in R["shots"]] == want and R["hook"]["cold_open"]["from"] == 3


# ------------------------------------------------------------------ shot-1 defaults
def test_shot_one_defaults_only_where_unset():
    e = _ep()
    del e["shots"][0]["camera"], e["shots"][0]["size"]
    e["shots"][0]["cast"] = [{"who": "pappu", "held": "phone"}]
    R = render.prepare(e)
    s0 = R["shots"][0]
    assert s0["camera"] == {"move": "punch-in", "at": HK.PUNCH_AT}
    assert s0["size"] == "close-up"
    assert s0["cast"][0]["mood"] == "shocked" and s0["cast"][0]["_preroll"]
    assert R["hook"]["auto"]["mood"] == {"who": "pappu", "mood": "shocked"}
    # written values win: the sample's own camera, size and mood stay
    R = render.prepare(_ep())
    s0 = R["shots"][0]
    assert s0["camera"] == {"move": "push-in", "amount": .08} and s0["size"] == "medium"
    assert s0["cast"][0]["mood"] == "scared" and "mood" not in R["hook"]["auto"]


def test_neutral_mood_is_replaced_but_not_for_a_revered_character_or_min_mood_any():
    e = _ep()
    e["shots"][0]["cast"][0]["mood"] = "idle"
    e["shots"][0].pop("sfx")
    assert render.prepare(e)["shots"][0]["cast"][0]["mood"] == "shocked"
    e["character_defs"] = {"pappu": dict(yaml.safe_load((ROOT / "characters" / "pappu.yaml").read_text()),
                                         revered=True)}
    s = render.prepare(e)["shots"][0]
    assert s["cast"][0]["mood"] == "idle" and "_preroll" not in s["cast"][0]
    h = _ep(genre="horror")
    h["shots"][0]["cast"][0]["mood"] = "idle"
    h["shots"][0].pop("sfx")                         # 'ring' is a comedy sound recipe
    assert render.prepare(h)["shots"][0]["cast"][0]["mood"] == "idle"


def test_mood_classes():
    assert HK.mood_ok("idle", "any") and not HK.mood_ok("idle", "non-neutral")
    assert HK.mood_ok("smug", "non-neutral") and not HK.mood_ok("smug", "strong") and HK.mood_ok("angry", "strong")
    assert HK.mood_ok("calm", "reverent", is_revered=True) and not HK.mood_ok("shocked", "reverent", True)
    assert not HK.mood_ok("calm", "reverent", is_revered=False)


def test_first_action_is_mid_move_on_frame_zero():
    R = render.prepare(_ep())
    s0 = R["shots"][0]
    keys = acting.schedule(s0, 2.0, 30.0)[0]
    assert keys[0][1] == "idle" and keys[1][0] < 0 and keys[1][1] == "scared"
    st = [{"C": {"kind": "human", "seed": 2}, "entry": s0["cast"][0], "i": 0, "who": "pappu", "mood": "scared",
           "t": 0.0}]
    acting.apply(st, s0, 0.0, 2.0, R)
    w = st[0]["act_from"]["w"]
    assert 0.2 < w < 1.2 and st[0]["act_info"]["moving"]
    # without the key nothing starts before the shot
    R0 = render.prepare(_ep(craft=False))
    assert 0 not in acting.schedule(R0["shots"][0], 2.0, 30.0)


def test_preroll_keeps_the_authored_gesture():
    """The mid-move start must not drop the gesture the author wrote (I6 verify): the cast entry's `gesture:` is
    the first key's gesture and the arms rise into it from none; without one the preroll adds no gesture."""
    e = _ep()
    c0 = e["shots"][0]["cast"][0]
    c0["gesture"], c0["mood"] = "point", "idle"
    R = render.prepare(e)
    s0 = R["shots"][0]
    keys = acting.schedule(s0, 2.0, 30.0)[0]
    assert keys[0][2] == "none" and keys[1][2] == "point" and keys[1][0] < 0
    for t in (0.0, 0.5, 1.5):
        st = [{"C": {"kind": "human", "seed": 2}, "entry": s0["cast"][0], "i": 0, "who": "pappu",
               "mood": "idle", "gesture": "point", "t": t}]
        acting.apply(st, s0, t, 2.0, R)
        assert st[0]["gesture"] == "point" and st[0]["gesture_given"]
        if t == 0.0:
            assert st[0]["act_from"]["gesture"] == "none" and 0.2 < st[0]["act_from"]["w"] < 1.2
    # a mood list whose first key has no gesture takes the entry's; a later key's own gesture still wins
    e = _ep()
    c0 = e["shots"][0]["cast"][0]
    c0["gesture"] = "hand-on-hip"
    c0["mood"] = [{"t": 0, "mood": "idle"}, {"t": 1.0, "mood": "happy", "gesture": "wave"}]
    s0 = render.prepare(e)["shots"][0]
    keys = acting.schedule(s0, 2.0, 30.0)[0]
    assert [k[2] for k in keys] == ["none", "hand-on-hip", "wave"]
    # no authored gesture: the preroll leaves the mood's own body pose alone
    e = _ep()
    e["shots"][0]["cast"][0].pop("gesture", None)
    R = render.prepare(e)
    s0 = R["shots"][0]
    assert [k[2] for k in acting.schedule(s0, 2.0, 30.0)[0]] == [None, None]
    st = [{"C": {"kind": "human", "seed": 2}, "entry": s0["cast"][0], "i": 0, "who": "pappu", "mood": "scared",
           "t": 0.0}]
    acting.apply(st, s0, 0.0, 2.0, R)
    assert st[0]["act_from"]["keep_gesture"] and 0.2 < st[0]["act_from"]["w"] < 1.2
    # ... the arms hold the opening mood's own pose exactly (the cower's elbows do not swing), the body blends
    from engine import rig
    from engine.characters import load_character
    C = rig.build(load_character("pappu", ROOT))
    kw = dict(f=0.0, ht=0.0, mood="scared", gesture=None, t=.1)
    pB = rig.make_pose(C, **kw)
    p = rig.make_pose(C, act=dict(mood="idle", gesture="cower", emo=None, w=.5, keep_arms=True), **kw)
    JB, J = rig.solve(C, pB), rig.solve(C, p)
    for s_ in "RL":
        for a, b in (("sh", "elbow"), ("elbow", "hand")):
            assert J[b][s_][0] - J[a][s_][0] == pytest.approx(JB[b][s_][0] - JB[a][s_][0], abs=1.0)
            assert J[b][s_][1] - J[a][s_][1] == pytest.approx(JB[b][s_][1] - JB[a][s_][1], abs=1.0)


def test_revered_follows_the_reverence_flag(tmp_path):
    assert HK.revered("x", {"x": {"reverence": "deity"}}) and HK.revered("x", {"x": {"reverence": "revered"}})
    assert not HK.revered("x", {"x": {"reverence": "antagonist"}}) and not HK.revered("x", {"x": {"reverence": "none"}})
    assert HK.revered("x", {"x": {"revered": True}}) and HK.revered("x", {"x": {"tags": ["Deity"]}})
    assert not HK.revered("x", {"x": {}}) and not HK.revered("x", None)
    # a derived character inherits its base's flag (characters/bases/), its own flag wins
    (tmp_path / "characters" / "bases").mkdir(parents=True)
    (tmp_path / "characters" / "bases" / "godbase.yaml").write_text("id: godbase\nreverence: deity\n")
    (tmp_path / "characters" / "mid.yaml").write_text("id: mid\nextends: godbase\n")
    assert HK.revered("x", {"x": {"extends": "mid"}}, root=tmp_path)
    assert not HK.revered("x", {"x": {"extends": "mid", "reverence": "none"}}, root=tmp_path)
    assert not HK.revered("x", {"x": {"extends": "missing"}}, root=tmp_path)
    # the hook never gives a deity a mood, and the check accepts its calm face in any genre
    e = _ep()
    e["shots"][0]["cast"][0]["mood"] = "calm"
    e["shots"][0].pop("sfx")
    e["character_defs"] = {"pappu": dict(yaml.safe_load((ROOT / "characters" / "pappu.yaml").read_text()),
                                         reverence="deity")}
    c = render.prepare(e)["shots"][0]["cast"][0]
    assert c["mood"] == "calm" and "_preroll" not in c
    assert HK.mood_ok("calm", "reverent", True) and HK.mood_ok("calm", "non-neutral", True)
    assert HK.mood_ok("calm", "strong", True) and not HK.mood_ok("shocked", "non-neutral", True)


# ------------------------------------------------------------------ count-up hook mode
def test_count_up_lands_in_nine_frames():
    spec = {"kind": "count_up", "to": 8.3, "title": "t", "land": 9}
    B = inserts.beats(spec, 90)
    assert sum(B) == 90 and B[0] + B[1] - 1 == 9
    old = inserts.beats({"kind": "count_up", "to": 8.3, "title": "t"}, 90)
    assert old[0] + old[1] > 50                     # the old pacing: the count fills half the shot
    R = render.prepare(_ep(src=FACTS))
    assert R["shots"][0]["insert"]["land"] == 9
    assert R["shots"][0]["camera"] == "static"          # a full shot keeps its camera (a punch-in cuts the feet)
    R0 = render.prepare(_ep(craft=False, src=FACTS))
    assert "land" not in R0["shots"][0]["insert"]
    errs = []
    inserts.check("s", {"kind": "count_up", "to": 3, "land": 2}, True, errs, [])
    assert any("land" in e for e in errs)
    errs = []
    inserts.check("s", {"kind": "count_up", "to": 3, "land": 9}, True, errs, [])
    assert not errs


# ------------------------------------------------------------------ the text card
def test_card_layout_stays_in_the_safe_box_and_is_readable():
    for style in HK.STYLES:
        c = HK.layout("POV: tumhara dost hi tumhari proxy hai aur woh bhi bina bataye class mein", style)
        x0, y0, x1, y1 = c["box"]
        assert SAFE_DESIGN[0] <= x0 < x1 <= SAFE_DESIGN[2] and SAFE_DESIGN[1] <= y0 < y1 <= SAFE_DESIGN[3]
        assert len(c["lines"]) <= HK.LINES_MAX and c["fs"] * 1.5 * .8 >= 46     # >= 56 px font size at 1080


def test_card_shows_on_shot_one_only_for_its_hold():
    R = render.prepare(_ep(hook={"text": "Papa ka call!", "hold": 1.0}, loop=False))
    assert R["shots"][0]["_hook_room"] == list(R["hook"]["card"]["box"])
    assert HK.card_state(R, 0, 0.0, 2.0, 0)[0] == 1.0
    assert HK.card_state(R, 0, 0.9, 2.0, 27)[0] < 1.0
    assert HK.card_state(R, 0, 1.2, 2.0, 36) is None
    assert HK.card_state(R, 1, 0.0, 2.0, 1) is None
    # a looping reel (comedy's default): the card fades in, so the loop's cut back to frame 1 stays seamless, and
    # the last shot keeps the room the card took
    R = render.prepare(_ep(hook={"text": "Papa ka call!"}))
    assert R["loop"] and not R["loop"]["why"]
    assert HK.card_state(R, 0, 0.0, 2.0, 0)[0] == 0.0 and HK.card_state(R, 0, 0.1, 2.0, 3)[0] == .75
    assert R["shots"][-1]["_hook_room"] == R["shots"][0]["_hook_room"]
    # a data card on shot 1 is the hook's text: no second card (schema warns)
    e = _ep(src=FACTS, hook={"text": "8.3 minute"})
    R = render.prepare(e)
    assert R["hook"]["card"] is None and "skipped" in R["hook"]["auto"]["card"]
    assert any("hook.text is not drawn" in w for w in schema.check_episode(e)[1])
    del e["shots"][0]["insert"]
    R = render.prepare(e)
    assert R["hook"]["card"]["style"] == "stat" and not any("not drawn" in w for w in schema.check_episode(e)[1])


def test_card_draws_and_logs_readable_text():
    import cairo
    from engine import textlog
    R = render.prepare(_ep(hook={"text": "Papa ka call!", "style": "warning"}, loop=False))
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 1080, 1920)
    tel = {}
    textlog.start()
    HK.draw(surf, R, 0, 0.0, 2.0, 0, tel)
    texts = textlog.stop()
    assert tel["hook"]["style"] == "warning" and texts and texts[0]["src"] == "hook" and texts[0]["px"] >= 56


# ------------------------------------------------------------------ cut planner and check
def test_cut_planner_caps_shot_one_at_the_hook_length():
    R = render.prepare(_ep())
    assert cutplan.hook_cap(R, 3.0) == 2.0
    assert cutplan.hook_cap(render.prepare(_ep(craft=False)), 3.0) == 3.0
    assert cutplan.hook_cap(render.prepare(_ep(src=FACTS)), 3.5) == 3.5     # a data card keeps its cut per item


def test_hook_check_replaces_frame1_motion_only_with_craft():
    rep = dc.check(_ep(hook={"text": "Papa ka call!"}))
    ids = [c["id"] for c in rep["checks"]]
    assert "hook" in ids and "frame1_motion" not in ids
    h = next(c for c in rep["checks"] if c["id"] == "hook")
    assert h["value"]["voice_s"] is not None and h["value"]["min_mood"] == "non-neutral"
    old = dc.check(_ep(craft=False))
    ids = [c["id"] for c in old["checks"]]
    assert "frame1_motion" in ids and "hook" not in ids


def test_hook_check_measures_the_count_up_on_a_dry_run():
    rep = dc.check(_ep(src=FACTS))
    h = next(c for c in rep["checks"] if c["id"] == "hook")
    assert h["value"]["number"] == "8.3 मिनट" or h["value"]["number"].startswith("8.3")
    assert h["value"]["number_s"] <= HK.BY_S


def test_hook_check_counts_an_insert_object_as_frame1_does():
    """I6 verify 2: an ECU / insert opener (skill §15: the thumb on SEND) is a striking object on frame 1. The hook
    check measures face and object exactly as frame1_subject does, so it fails only on the late voice."""
    rep = dc.check(_ep(src=ROOT / "samples" / "v2" / "classroom_hook.yaml"))
    h = next(c for c in rep["checks"] if c["id"] == "hook")
    f1 = next(c for c in rep["checks"] if c["id"] == "frame1_subject")
    assert h["value"]["object"] == f1["value"]["object"] >= 0.15
    assert h["value"]["face_h"] == f1["value"]["face_h"] < HK.FACE_MIN
    assert h["status"] == "fail" and len(h["items"]) == 1 and "voice" in h["items"][0]
    # the shared measure: a key box, a held object and the data card all count, clipped to the frame
    fr = {"chars": [{"face": [0, 100, 50, 200], "key": [-100, 0, 360, 640]}],
          "objs": [{"box": [0, 0, 100, 100]}], "extras": {}}
    face, obj = dc._frame1_sizes(fr, 720.0, 1280.0)
    assert face == pytest.approx(100 / 1280) and obj == pytest.approx(360 * 640 / (720 * 1280))
    assert dc._frame1_sizes({"chars": [{"back": True, "face": [0, 0, 9, 900]}]}, 720.0, 1280.0) == (0.0, 0.0)


def test_revered_hook_mood_warning_names_the_drawn_face(monkeypatch):
    """A revered focus face asked for shocked / angry / cry is drawn as stern / raudra / sad (reverence rules): the
    warning names both and the mood class is judged on the drawn face."""
    assert [HK.drawn_mood(m, True) for m in ("shocked", "angry", "cry", "calm", "shock")] == \
        ["stern", "raudra", "sad", "calm", "stern"]
    assert HK.drawn_mood("shocked", False) == "shocked"
    monkeypatch.setattr(HK, "revered", lambda *a, **k: True)
    e = _ep(hook={"text": "Papa ka call!"})
    c0 = e["shots"][0]["cast"][0]
    c0["mood"] = "shocked"
    h = next(c for c in dc.check(e)["checks"] if c["id"] == "hook")
    assert h["value"]["mood"] == "shocked" and h["value"]["drawn_mood"] == "stern"
    assert any("draw as stern" in it and "revered" in it for it in h["items"])


def test_preroll_rise_caps_the_arm_overshoot():
    """I6 verify 2: a hook preroll rising into an authored point-up overshot 20 % of a ~150-degree swing and put
    the hand over the crown on frames 2-6. With the preroll's arm cap the overshoot is at most ARM_OVER_RAD."""
    import math
    from engine import rig
    from engine.characters import load_character
    C = rig.build(load_character("pappu", ROOT))
    kw = dict(f=0.0, ht=0.0, mood="happy", gesture="point-up", t=.1)
    JB = rig.solve(C, rig.make_pose(C, **kw))
    act = dict(mood="idle", gesture="none", emo=None)
    prof = acting.profile("happy")
    cap = (HK.ARM_OVER_RAD, prof["a"], prof["o"])
    over = {}
    for name, c in (("free", None), ("capped", cap)):
        J = rig.solve(C, rig.make_pose(C, act=dict(act, w=1.0 + prof["o"], arm_cap=c), **kw))
        over[name] = max(abs(math.atan2(J["elbow"][s][1] - J["sh"][s][1], J["elbow"][s][0] - J["sh"][s][0]) -
                             math.atan2(JB["elbow"][s][1] - JB["sh"][s][1], JB["elbow"][s][0] - JB["sh"][s][0]))
                         for s in "RL")
    assert over["free"] > 3 * HK.ARM_OVER_RAD and over["capped"] <= HK.ARM_OVER_RAD + 1e-3
    # the preroll's act carries the cap only when it rises into an authored gesture
    e = _ep()
    c0 = e["shots"][0]["cast"][0]
    c0["gesture"], c0["mood"] = "point-up", "happy"
    R = render.prepare(e)
    s0 = R["shots"][0]
    st = [{"C": {"kind": "human", "seed": 2}, "entry": s0["cast"][0], "i": 0, "who": "pappu", "mood": "happy",
           "gesture": "point-up", "t": 0.0}]
    acting.apply(st, s0, 0.0, 2.0, R)
    assert st[0]["act_from"]["arm_cap"][0] == HK.ARM_OVER_RAD and "keep_gesture" not in st[0]["act_from"]


# ------------------------------------------------------------------ presets and the pack importer
def test_preset_hook_mood_is_checked():
    assert not P.check_craft({"hook": {"mood": "shocked"}})
    assert P.check_craft({"hook": {"mood": "meme-face"}})
    assert P.craft_settings(P.load_preset("comedy"), {"craft_version": 2})["hook"]["mood"] == "shocked"
    assert P.craft_settings(P.load_preset("comedy"), {})["hook"]["mood"] is None


LINES = ("lines:\n  - {speaker: bunty, text: \"Pappu, phone de!\", emotion: shocked}\n"
         "  - {speaker: pappu, text: \"Kya bakwas hai yeh, dikha mujhe abhi!\", emotion: shocked}\n")


def _mini(reel_id, hook):
    return ("%% REELPACK BEGIN v3 %%\n%% FILE: pack.yaml %%\nreelpack: 3\npack_id: hook_pack_" + reel_id +
            "\ntitle: \"Mini\"\ngenre: comedy\nlanguage: hinglish\nreels: [main]\n%% FILE: reels/main.yaml %%\n"
            f"key: main\nid: {reel_id}\nhook: {hook}\n" + LINES + "\n%% REELPACK END %%\n")


@pytest.mark.parametrize("hook,want", [
    ('{note: "Open on the phone", text: "POV: phone gaya", style: pov, cold_open: 2}',
     {"text": "POV: phone gaya", "style": "pov", "cold_open": 1}),
    ('"Open on the phone"', None),
])
def test_pack_hook_writes_the_block(real_root, hook, want):
    from app.api import pack_apply, pack_v3
    rid = "hook_" + ("block" if want else "note")
    rep = pack_v3.submit_text(_mini(rid, hook))
    ep = pack_apply.apply(rep["pending_id"])["episodes"][0]
    d = yaml.safe_load((real_root / "episodes" / f"{ep}.yaml").read_text())
    if want is None:
        assert "hook" not in d
    else:
        assert d["hook"]["text"] == want["text"] and d["hook"]["style"] == want["style"]
        assert d["hook"]["cold_open"] == d["shots"][want["cold_open"]]["id"]
        assert not schema.check_episode(d, real_root)[0]
