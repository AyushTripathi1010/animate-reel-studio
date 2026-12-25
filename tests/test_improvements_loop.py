"""IMPROVEMENTS.md S7: loop endings (engine/loop_end.py). `loop: true | sentence | false`; with craft_version 2 the
genre preset's `loop` is the default (not for a cliffhanger or an ending on black); a looping craft episode's last
shot reuses shot 1's set-up, size, colour and opening framing on the render's copy; `loop: sentence` checks that the
last line runs on into the first. Without the key nothing is drawn differently (old reels render bit-identically)."""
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

from engine import direction_check as dc, loop_end as L, presets as P, render, schema  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "v2" / "comedy_test_scene.yaml"


def _ep(craft=True, **top):
    e = yaml.safe_load(SAMPLE.read_text(encoding="utf-8"))
    if craft:
        e["craft_version"] = 2
    e.update(top)
    return e


def _norm(e):
    ep = schema.normalize_episode(e)
    return ep, P.load_preset(ep["genre"])


# ------------------------------------------------------------------ the loop mode
@pytest.mark.parametrize("top,craft,want", [
    ({}, False, None),                                   # an old reel: no loop, whatever the preset says
    ({}, True, "frame"),                                 # craft 2 comedy: the genre default
    ({"loop": False}, True, None),                       # an explicit false wins
    ({"loop": True}, False, "frame"),                    # an explicit true is a loop on any reel (checked)
    ({"loop": "sentence"}, False, "sentence"),
    ({"loop": "Sentence"}, True, None),                  # schema warns and ignores it
    ({"cliffhanger": "Ab kya hoga?"}, True, None),       # a cliffhanger part never loops by default
    ({"end": "fade-black"}, True, None),                 # an ending on black wins over the default
    ({"end": {"type": "fade-black", "out": .5}}, True, None),
    ({"genre": "horror"}, True, None),                   # horror's default is off
])
def test_mode(top, craft, want):
    ep, pre = _norm(_ep(craft, **top))
    assert L.mode(ep, pre) == want


def test_a_last_shot_cliffhanger_beat_turns_the_default_off():
    e = _ep()
    e["shots"][-1]["beat"] = "cliffhanger"
    ep, pre = _norm(e)
    assert L.mode(ep, pre) is None and L.apply(ep, pre) is None


def test_mode_without_preset_is_only_the_explicit_key():
    assert L.mode({"craft_version": 2, "shots": [{}, {}]}) is None
    assert L.mode({"loop": True}) == "frame"


# ------------------------------------------------------------------ the last shot's set-up
def test_last_shot_takes_shot_ones_setup_size_and_colour():
    e = _ep()
    e["shots"][0]["grade"] = "warm"
    e["shots"][-1]["camera"] = {"move": "slow-push", "amount": 0.1}
    e["shots"][-1]["effects"] = ["tint", "reverb"]
    ep, pre = _norm(e)
    first = copy.deepcopy(ep["shots"][0])
    rep = L.apply(ep, pre)
    last = ep["shots"][-1]
    assert rep["mode"] == "frame" and rep["why"] is None
    assert last["size"] == first["size"] == "medium" and last.get("angle") is None
    assert last["type"] == first["type"] and last["grade"] == "warm"
    assert {"size", "angle", "grade", "effects"} <= set(rep["changed"])
    assert [x["name"] for x in last["effects"]] == ["reverb"]          # colour effects follow shot 1, sound stays
    # shot 1 pushes in by 0.08 -> the last shot pulls out by the same amount and lands on the rest framing
    assert last["camera"] == {"move": "pull-out", "amount": 0.08}
    assert rep["camera"]["was"] == {"move": "slow-push", "amount": 0.1}
    # cast, lines and timing are never touched; shot 1 is unchanged
    assert last["cast"] == schema.normalize_episode(e)["shots"][-1]["cast"]
    assert ep["shots"][0] == first
    # idempotent
    assert L.apply(ep, pre) is rep and ep["shots"][-1]["camera"] == {"move": "pull-out", "amount": 0.08}


def test_a_last_shot_in_another_place_keeps_its_place():
    e = _ep()
    e["shots"][-1]["location"] = "kids_room"
    ep, pre = _norm(e)
    before = copy.deepcopy(ep["shots"][-1])
    rep = L.apply(ep, pre)
    assert "kids_room" in rep["why"] and not rep["changed"] and rep["camera"] is None
    assert {k: v for k, v in ep["shots"][-1].items() if k != "_loop"} == before


@pytest.mark.parametrize("key,val", [("split", {"panes": [{}, {}]}), ("size", "ots"), ("size", "insert"),
                                     ("phases", [{"start": "1s", "cast": []}])])
def test_special_shots_are_left_as_written(key, val):
    e = _ep()
    e["shots"][-1][key] = val
    ep, pre = _norm(e)
    before = copy.deepcopy(ep["shots"][-1])
    rep = L.apply(ep, pre)
    assert rep["why"] and {k: v for k, v in ep["shots"][-1].items() if k != "_loop"} == before


@pytest.mark.parametrize("first,last,want", [
    ({"move": "push-in", "amount": .08}, "static", None),                    # ends at rest already
    ({"move": "push-in", "amount": .08}, "pan-left", {"move": "pull-out", "amount": .08}),
    ("static", {"move": "punch-in", "amount": .2}, {"move": "pull-out", "amount": .2}),
    ("static", "push-in", {"move": "pull-out", "amount": .1}),              # its own (default) push amount
    ("static", "pan-right", {"move": "pull-out", "amount": .06}),           # no push anywhere: the gentle default
    ({"move": "pull-out", "amount": .1}, "static", {"move": "push-in", "amount": .1}),   # shot 1 opens zoomed in
    ({"move": "pull-out", "amount": .1}, {"move": "push-in", "amount": .1}, None),
    ("static", "pull-out", None),
])
def test_return_camera(first, last, want):
    assert L._return_camera({"camera": first}, {"camera": last}) == want


def test_no_craft_means_no_change_even_with_loop_true():
    for e in (_ep(craft=False, loop=True), _ep(craft=False, loop="sentence")):
        ep, pre = _norm(e)
        before = copy.deepcopy(ep)
        assert L.apply(ep, pre) is None and ep == before


def test_render_prepare_changes_only_its_own_copy():
    e = _ep()
    raw = copy.deepcopy(e)
    R = render.prepare(e, ROOT)
    assert R["loop"]["mode"] == "frame" and R["shots"][-1]["size"] == "medium"
    assert e == raw                                     # the episode the caller holds (the file) is untouched
    R0 = render.prepare(_ep(craft=False, loop=True), ROOT)
    assert R0["loop"] is None and R0["shots"][-1]["size"] == "close-up" and "_loop" not in R0["shots"][-1]


def test_old_samples_have_no_loop_set_up():
    """The golden samples (no craft_version) never reach the loop code."""
    for f in sorted((ROOT / "samples").glob("v2*.yaml")) + sorted((ROOT / "samples" / "v2").glob("*.yaml")):
        R = render.prepare(f, ROOT)
        assert R.get("loop") is None, f.name
        assert all("_loop" not in s for s in R["shots"]), f.name


# ------------------------------------------------------------------ sentence loop
@pytest.mark.parametrize("last,ok", [
    ("Toh yaad rakhna, aur isliye...", True),
    ("Aur isliye main kehta hoon", True),
    ("Aur phir —", True),
    ("Isliye, dosto…", True),
    ("Bas itna hi.", False),
    ("Samjhe?", False),
    ("Yahi satya hai।", False),
    ("\"Chalo!\"", False),
])
def test_sentence_join(last, ok):
    ep = {"shots": [{"dialogue": "Pehli line yeh hai."}, {"caption": "beech"}, {"dialogue": last}]}
    assert L.sentence_join(ep)["ok"] is ok


def test_sentence_join_needs_two_different_lines():
    assert not L.sentence_join({"shots": [{"dialogue": "Ek"}]})["ok"]
    assert not L.sentence_join({"shots": [{"dialogue": "Ek do"}, {"dialogue": "ek do"}]})["ok"]


def test_check_ending_reports_the_sentence_loop_and_the_set_up():
    e = _ep(loop="sentence")
    rep = dc.check(e, root=ROOT)
    it = next(c for c in rep["checks"] if c["id"] == "ending")
    assert it["value"]["loop"] == "sentence" and it["value"]["loop_join"] is False
    assert it["status"] == "fail" and "sentence loop" in it["detail"] and "loop set-up" in it["detail"]
    e["shots"][-1]["dialogue"] = "Library? Shabaash! Aur isliye..."
    it = next(c for c in dc.check(e, root=ROOT)["checks"] if c["id"] == "ending")
    assert it["value"]["loop_join"] is True and "runs into line 1" in it["detail"]


def test_check_ending_old_reel_unchanged():
    it = next(c for c in dc.check(_ep(craft=False), root=ROOT)["checks"] if c["id"] == "ending")
    assert "loop" not in it["value"] and "loop_join" not in it["value"]


# ------------------------------------------------------------------ schema
def test_schema_loop_values():
    def warns(**top):
        e = _ep(**top)
        return [w for w in schema.check_episode(e, ROOT)[1] if "loop" in w]
    assert warns(loop="sentence") == [] and warns(loop=True) == []
    assert any("true, false or sentence" in w for w in warns(loop="sometimes"))
    assert any("fade-black" in w for w in warns(loop=True, end="fade-black"))


# ------------------------------------------------------------------ the reel-pack importer
LINES = ("lines:\n  - {speaker: bunty, text: \"Pappu, phone de!\", emotion: shocked}\n"
         "  - {speaker: pappu, text: \"Kya bakwas hai yeh, dikha mujhe abhi!\", emotion: shocked}\n")


def _mini(reel_id, ending):
    return ("%% REELPACK BEGIN v3 %%\n%% FILE: pack.yaml %%\nreelpack: 3\npack_id: loop_pack_" + reel_id +
            "\ntitle: \"Mini\"\ngenre: comedy\nlanguage: hinglish\nreels: [main]\n%% FILE: reels/main.yaml %%\n"
            f"key: main\nid: {reel_id}\nending: {ending}\n" + LINES + "\n%% REELPACK END %%\n")


@pytest.mark.parametrize("ending,want", [("loop", True), ("sentence-loop", "sentence"), ("resolve", None),
                                         ("cliffhanger", None)])
def test_pack_ending_writes_loop(real_root, ending, want):
    from app.api import pack_apply, pack_v3
    rid = "loop_" + ending.replace("-", "_")
    rep = pack_v3.submit_text(_mini(rid, ending))
    assert not [i for i in rep["items"] if i["code"] == "S04" and "ending" in i["message"]]
    ep = pack_apply.apply(rep["pending_id"])["episodes"][0]
    d = yaml.safe_load((real_root / "episodes" / f"{ep}.yaml").read_text())
    assert d.get("loop") == want
    assert d.get("cliffhanger") is (True if ending == "cliffhanger" else None)
