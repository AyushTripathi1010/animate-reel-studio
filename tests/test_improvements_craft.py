"""IMPROVEMENTS.md S1: the genre preset craft schema (rhythm, hook, edit_budget, loop, captions.mode, craft) and the
single opt-in key `craft_version: 2` that New reel and the reel-pack importer write for NEW reels. An episode without
the key resolves to CRAFT_DEFAULTS (today's behaviour) whatever the preset holds, so old reels stay bit-identical."""
from __future__ import annotations

import copy
import os
import sys

import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import client, data_root  # noqa: E402,F401
from pack_fixtures import real_client, real_root  # noqa: E402,F401

from engine import presets as P  # noqa: E402
from engine import schema  # noqa: E402

ROOT = P.ROOT


# ------------------------------------------------------------------ version and resolution
@pytest.mark.parametrize("ep,v", [({}, 1), (None, 1), ({"craft_version": 1}, 1), ({"craft_version": 2}, 2),
                                  ({"craft_version": "2"}, 1), ({"craft_version": 2.0}, 1), ({"craft_version": True}, 1),
                                  ({"craft_version": 9}, 1), ({"craft_version": "x"}, 1)])
def test_craft_version_parse(ep, v):
    assert P.craft_version(ep) == v
    assert P.craft_on(ep) == (v >= 2)


def test_old_episodes_get_todays_behaviour_for_every_genre():
    legacy = copy.deepcopy(P.CRAFT_DEFAULTS)
    legacy.update(captions_mode="line", version=1)
    for g in P.list_presets(ROOT):
        pre = P.load_preset(g, ROOT)
        for ep in ({}, {"craft_version": 1}, {"format": 2, "genre": g}):
            assert P.craft_settings(pre, ep) == legacy, g


def test_today_defaults_are_off():
    d = P.CRAFT_DEFAULTS
    assert all(v is None for v in d["rhythm"].values()) and all(v is None for v in d["edit_budget"].values())
    assert d["hook"] == {"max_len": None, "min_mood": "any", "camera": None, "text_style": "none", "mood": None}
    assert d["loop"] is False and d["craft"] == {"overshoot": None, "squash": None, "on_twos": False, "drift_px": 0.0}
    assert P.DEFAULT_PRESET["captions"]["mode"] == "line"
    # a user preset without any craft key: even craft_version 2 gives today's behaviour
    bare = P.deep_merge(P.DEFAULT_PRESET, {})
    on = P.craft_settings(bare, {"craft_version": 2})
    assert {k: v for k, v in on.items() if k != "version"} == \
        {k: v for k, v in P.craft_settings(bare, {}).items() if k != "version"}


def test_every_genre_preset_is_complete_and_valid():
    """A new genre is one YAML file: every shipped preset writes every craft block explicitly, with valid values."""
    for g in P.list_presets(ROOT):
        raw = yaml.safe_load((ROOT / "presets" / f"{g}.yaml").read_text(encoding="utf-8"))
        for blk in P.CRAFT_BLOCKS:
            assert set(raw.get(blk) or {}) == set(P.CRAFT_DEFAULTS[blk]), (g, blk)
        assert isinstance(raw.get("loop"), bool) and raw["captions"].get("mode") in P.CAPTION_MODES, g
        assert P.check_craft(P.load_preset(g, ROOT)) == [], g
        on = P.craft_settings(P.load_preset(g, ROOT), {"craft_version": 2})
        assert on["version"] == 2 and on["rhythm"] == raw["rhythm"] and on["loop"] == raw["loop"]
        assert on["rhythm"]["avg_shot"] <= on["rhythm"]["max_shot"] and on["rhythm"]["tail"] <= 1.0, g


def test_genre_numbers_follow_the_research():
    on = {g: P.craft_settings(P.load_preset(g, ROOT), {"craft_version": 2}) for g in P.list_presets(ROOT)}
    assert on["comedy"]["loop"] and on["facts"]["loop"] and not on["horror"]["loop"]
    assert on["horror"]["edit_budget"]["zoom_punch_per_s"] == 0 and on["mythology"]["edit_budget"]["meme_sfx"] == 0
    assert on["horror"]["craft"]["overshoot"] == 0 and on["horror"]["captions_mode"] == "line"
    assert on["comedy"]["rhythm"]["max_shot"] < on["mythology"]["rhythm"]["max_shot"]


@pytest.mark.parametrize("bad,key", [({"rhythm": {"max_shot": -1}}, "rhythm.max_shot"),
                                     ({"rhythm": {"avg_shot": 4, "max_shot": 3}}, "rhythm.avg_shot"),
                                     ({"rhythm": {"maxshot": 3}}, "rhythm.maxshot"),
                                     ({"hook": {"min_mood": "angry"}}, "hook.min_mood"),
                                     ({"hook": {"text_style": "meme"}}, "hook.text_style"),
                                     ({"edit_budget": {"freeze_max": 1.5}}, "edit_budget.freeze_max"),
                                     ({"craft": {"on_twos": "yes"}}, "craft.on_twos"),
                                     ({"craft": {"drift_px": None}}, "craft.drift_px"),
                                     ({"loop": "sometimes"}, "loop"),
                                     ({"captions": {"mode": "karaoke"}}, "captions.mode"),
                                     ({"rhythm": [1, 2]}, "rhythm")])
def test_check_craft_reports_bad_values_and_resolution_falls_back(bad, key):
    errs = P.check_craft(bad)
    assert errs and errs[0].split(":", 1)[0] == key, errs
    pre = P.deep_merge(P.load_preset("comedy", ROOT), bad)
    on = P.craft_settings(pre, {"craft_version": 2})
    blk, _, k = key.partition(".")
    if blk in P.CRAFT_BLOCKS and k in P.CRAFT_DEFAULTS[blk]:
        assert on[blk][k] == P.craft_settings(P.load_preset("comedy", ROOT), {"craft_version": 2})[blk][k] \
            or on[blk][k] == P.CRAFT_DEFAULTS[blk][k]
    if key == "captions.mode":
        assert on["captions_mode"] == "line"


def test_save_preset_refuses_bad_craft(tmp_path):
    with pytest.raises(P.PresetError, match="craft.on_twos"):
        P.save_preset("mine", {"craft": {"on_twos": 2}}, root=tmp_path)
    P.save_preset("mine", {"craft": {"on_twos": True}}, root=tmp_path)
    assert P.craft_settings(P.load_preset("mine", tmp_path), {"craft_version": 2})["craft"]["on_twos"] is True


# ------------------------------------------------------------------ episode schema
def _ep(**kw):
    ep = {"format": 2, "id": "craft_t", "title": "t", "genre": "comedy", "language": "hinglish",
          "characters": ["bunty"], "shots": [{"id": "s1", "cast": [{"who": "bunty"}], "min_seconds": 2.0}]}
    ep.update(kw)
    return ep


def test_schema_accepts_craft_version_and_rejects_bad_values():
    errs, warns = schema.check_episode(_ep(craft_version=2))
    assert not [e for e in errs if "craft" in e] and not [w for w in warns if "craft" in w], (errs, warns)
    for bad in (3, "2", True, 0):
        errs, _ = schema.check_episode(_ep(craft_version=bad))
        assert any("craft_version" in e for e in errs), bad
    assert "craft_version" in schema.EPISODE_KEYS
    # normalisation never adds the key: an old episode stays an old episode
    assert "craft_version" not in schema.normalize_episode(_ep())


# ------------------------------------------------------------------ writers: New reel and the pack importer
def test_new_reel_and_new_episode_write_craft_version(client):
    r = client.post("/api/reels", json={"title": "Craft Night"})
    assert r.status_code == 200, r.text
    d = yaml.safe_load((client.root / "episodes" / "craft_night.yaml").read_text())
    assert d["craft_version"] == P.CRAFT_VERSION == 2
    r = client.post("/api/reels", json={"title": "Twin", "languages": ["hindi", "english"]})
    for eid in r.json()["ids"]:
        assert yaml.safe_load((client.root / "episodes" / f"{eid}.yaml").read_text())["craft_version"] == 2
    r = client.post("/api/episodes", json={"title": "Old Style New Ep"})
    assert r.status_code == 200, r.text
    d = yaml.safe_load((client.root / "episodes" / f"{r.json()['id']}.yaml").read_text())
    assert d["craft_version"] == 2
    # existing episodes are never touched
    assert "craft_version" not in yaml.safe_load((client.root / "episodes" / "ep1.yaml").read_text())


def test_put_preset_with_bad_craft_is_400(real_client):
    assert real_client.put("/api/presets/mine", json={"hook": {"min_mood": "angry"}}).status_code == 400
    assert real_client.put("/api/presets/mine", json={"hook": {"min_mood": "strong"}}).status_code == 200


LINES = ("lines:\n  - {speaker: bunty, text: \"Bhai paper leak ho gaya!\", emotion: scared, with: [pappu]}\n"
         "  - {speaker: pappu, text: \"Kya bakwas hai yeh, dikha mujhe abhi!\", emotion: shocked}\n")


def _mini(reel_id: str) -> str:
    return ("%% REELPACK BEGIN v3 %%\n%% FILE: pack.yaml %%\nreelpack: 3\npack_id: craft_pack\ntitle: \"Mini\"\n"
            "genre: comedy\nlanguage: hinglish\nreels: [main]\n%% FILE: reels/main.yaml %%\nkey: main\n"
            f"id: {reel_id}\n" + LINES + "\n%% REELPACK END %%\n")


def test_pack_importer_writes_craft_version_for_new_reels_only(real_root):
    from app.api import pack_apply, pack_v3
    out = pack_apply.apply(pack_v3.submit_text(_mini("craft_new"))["pending_id"])
    ep = out["episodes"][0]
    path = real_root / "episodes" / f"{ep}.yaml"
    assert yaml.safe_load(path.read_text())["craft_version"] == 2
    # update of the same pack: the reel keeps its own value
    upd = pack_v3.submit_text(_mini("craft_new").replace("abhi!", "abhi, jaldi!"))
    assert pack_apply.apply(upd["pending_id"], mode="update")["episodes"] == [ep]
    assert yaml.safe_load(path.read_text())["craft_version"] == 2
    # a reel imported before S1 (shots, no craft_version) keeps its look when the pack is updated: still absent
    d = yaml.safe_load(path.read_text())
    d.pop("craft_version")
    path.write_text(yaml.safe_dump(d, sort_keys=False, allow_unicode=True), encoding="utf-8")
    upd = pack_v3.submit_text(_mini("craft_new").replace("abhi!", "abhi, turant!"))
    assert pack_apply.apply(upd["pending_id"], mode="update")["episodes"] == [ep]
    d = yaml.safe_load(path.read_text())
    assert "craft_version" not in d and any("turant" in (s.get("dialogue") or "") for s in d["shots"])


# ------------------------------------------------------------------ render fingerprint (old videos stay up to date)
# preset_sha of every shipped genre at main 0b1c3a6, before S1 added the craft keys. An episode without
# craft_version: 2 must keep it, or every existing rendered reel's video shows as out of date (and Autopilot
# re-renders it). Update a value only for a deliberate change to a NON-craft preset number.
BASE_PRESET_SHA = {"comedy": "3d908464ee89299d", "drama": "b1ceeb346a4844dd", "facts": "62394cfa14f21da9",
                   "horror": "6c40b02d3ff304c9", "kids": "5f43acf7ec764ec6", "motivational": "900b0742113d5446",
                   "mythology": "0bc43f4e391b81ba", "romance": "5225ad7a9d462199", "thriller": "8eec915b06be5c61"}


def test_render_fingerprint_unchanged_for_episodes_without_the_key(real_root):
    from app.api import pipeline
    for g, sha in BASE_PRESET_SHA.items():
        for ep in ({"genre": g}, {"genre": g, "craft_version": 1}, {"genre": g, "format": 2},
                   {"genre": g, "craft_version": "2"}):
            assert pipeline.render_expect(ep, {})["uncensored"]["preset_sha"] == sha, (g, ep)
        on = pipeline.render_expect({"genre": g, "craft_version": 2}, {})["uncensored"]["preset_sha"]
        assert on and on != sha, g          # with the key the craft numbers count


def test_tuning_craft_numbers_restales_only_reels_with_the_key(real_root):
    from app.api import pipeline
    p = real_root / "presets" / "comedy.yaml"
    old, new = {"genre": "comedy"}, {"genre": "comedy", "craft_version": 2}
    before = [pipeline.render_expect(e, {})["uncensored"] for e in (old, new)]
    doc = yaml.safe_load(p.read_text(encoding="utf-8"))
    doc["rhythm"]["avg_shot"] = 2.7
    doc.setdefault("captions", {})["mode"] = "line"
    doc["hook"]["min_mood"] = "strong"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    after = [pipeline.render_expect(e, {})["uncensored"] for e in (old, new)]
    assert pipeline.render_matches(before[0], after[0])          # old reel: still up to date
    assert not pipeline.render_matches(before[1], after[1])      # craft reel: out of date


def test_render_view_drops_only_craft_keys():
    pre = P.load_preset("mythology", ROOT)
    view = P.render_view(pre, {})
    assert not set(P.CRAFT_PRESET_KEYS) & set(view) and "mode" not in view["captions"]
    assert {k: v for k, v in pre.items() if k not in P.CRAFT_PRESET_KEYS and k != "captions"} == \
        {k: v for k, v in view.items() if k != "captions"}
    assert P.render_view(pre, {"craft_version": 2}) == dict(pre, _craft_engine=P.CRAFT_ENGINE)


def test_mythology_hook_mood_is_reverent():
    # sensitivity_rules F9: a deity opens calm, serene or blessing, never shocked: B2 must not demand non-neutral
    assert P.load_preset("mythology", ROOT)["hook"]["min_mood"] == "reverent"
    assert "reverent" in P.HOOK_MOODS and not P.check_craft(P.load_preset("mythology", ROOT))
