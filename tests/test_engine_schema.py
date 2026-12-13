"""Engine: episode parsing (yaml/json/txt), normalisation, validation messages, line ids."""
import json
from pathlib import Path

import pytest
import yaml

from engine import ROOT, schema, presets, characters

PART1_TXT = (ROOT / "episodes" / "part1.txt").read_text(encoding="utf-8")


def mini(**over):
    ep = {"id": "t1", "title": "T", "genre": "comedy", "language": "hinglish", "characters": ["bunty", "pappu"],
          "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "Delete kar!", "cast": [{"who": "bunty", "mood": "scared"}]},
                    {"id": "s02", "speaker": None, "type": "reaction", "min_seconds": 1.5},
                    {"id": "03_pappu", "dialogue": "Chill.", "cast": ["pappu"]}]}
    ep.update(over)
    return ep


def test_options_lists():
    o = schema.OPTIONS
    for k in ("shot_types", "backgrounds", "moods", "gestures", "cameras", "transitions", "genres", "languages",
              "sfx", "kinds", "props", "effects", "hair_styles", "clothes", "accessories", "svara_speakers"):
        assert o[k], k
    assert {"comedy", "horror", "thriller", "drama", "romance", "motivational", "kids"} <= set(o["genres"])
    assert {"close-up", "two-shot", "phone-screen", "reaction", "doorway", "face-off", "group", "wide"} == set(o["shot_types"])
    for m in ("idle", "grin", "smug", "angry", "scared", "shock", "dead", "sad", "cry", "love", "determined",
              "thinking", "evil", "laugh"):
        assert m in o["moods"]
    for g in ("none", "point", "hands-up", "wave", "facepalm", "fist", "shrug", "thumbs-up", "phone", "namaste", "clap"):
        assert g in o["gestures"]
    assert "Hindi (Male)" in o["svara_speakers"] and "English (Indian) (Female)" in o["svara_speakers"]
    assert "Bhojpuri (Male)" in o["svara_speakers"] and len(o["svara_speakers"]) == 38


def test_part1_yaml_loads_and_line_ids():
    ep = schema.load_episode(ROOT / "episodes" / "part1.yaml")
    assert len(ep["shots"]) == 12
    assert schema.line_ids(ep) == ["01_bunty", "02_pappu", "03_pappu", "04_pappu", "05_bunty", "06_pappu", "07_bunty",
                                   "08_sir", "09_pappu", "10_principal", "11_sir"]
    assert ep["shots"][6]["speaker"] is None
    assert ep["_warnings"] == []


@pytest.mark.parametrize("p", ["samples/horror_sample.yaml", "samples/motivational_sample.yaml"])
def test_samples_valid(p):
    ep = schema.load_episode(ROOT / p)
    assert ep["_warnings"] == []
    assert any(not s["speaker"] for s in ep["shots"])


def test_json_and_yaml_roundtrip(tmp_path):
    ep = mini()
    j = tmp_path / "ep.json"; j.write_text(json.dumps(ep))
    a = schema.load_episode(j)
    y = tmp_path / "ep.yaml"
    schema.dump_episode(a, y)
    assert "_dir" not in yaml.safe_load(y.read_text())
    b = schema.load_episode(y)
    assert schema.line_ids(a) == schema.line_ids(b) == ["01_bunty", "03_pappu"]
    # defaults filled from the comedy preset
    s = b["shots"][0]
    assert s["transition"] == "whoosh-cut" and s["background"] == "classroom" and s["type"] == "close-up"
    assert s["min_seconds"] == 2.0 and s["lead_in"] == 0.15
    assert b["shots"][1]["background"] == "burst"   # comedy: reaction shots default to burst
    assert b["shots"][2]["speaker"] == "pappu"      # speaker from the id suffix


def test_from_txt():
    ep = schema.from_txt(PART1_TXT, genre="comedy", id="part1")
    assert len(ep["shots"]) == 11 and ep["genre"] == "comedy"
    assert ep["shots"][0]["cast"][0]["mood"] == "scared"           # "Panicked"
    assert ep["shots"][9]["speaker"] == "principal"
    assert ep["characters"] == ["bunty", "pappu", "sir", "principal"]
    assert schema.validate_episode(ep) == []
    p = Path(ROOT / "episodes" / "part1.txt")
    assert schema.from_txt(p)["id"] == "part1"
    with pytest.raises(schema.EpisodeError):
        schema.from_txt("no pipes here")


def test_validation_messages():
    ep = mini()
    ep["shots"][2]["cast"] = [{"who": "pappu", "mood": "happyy"}]
    ep["shots"][0]["type"] = "closeup"
    ep["shots"][1]["camera"] = "zoom"
    ep["shots"][0]["sfx"] = [{"name": "kaboom"}]
    errs = schema.validate_episode(ep)
    assert any(e.startswith("shot 3 (03_pappu)") and "unknown mood 'happyy'. Allowed:" in e for e in errs), errs
    assert any(e.startswith("shot 1 (01_bunty): unknown type 'closeup'") for e in errs)
    assert any(e.startswith("shot 2 (s02): unknown camera 'zoom'") for e in errs)
    assert any("unknown sfx 'kaboom'" in e for e in errs)


def test_line_id_rules():
    ep = mini()
    ep["shots"][0]["id"] = "01_pappu"          # suffix != speaker
    errs = schema.validate_episode(ep)
    assert any("must equal the speaker id 'bunty'" in e for e in errs)
    ep = mini(); ep["shots"][0]["id"] = "1_bunty"
    assert any("pattern" in e for e in schema.validate_episode(ep))
    ep = mini(); ep["shots"][2]["id"] = "01_bunty"; ep["shots"][2]["speaker"] = "bunty"
    assert any("duplicate id" in e for e in schema.validate_episode(ep))
    ep = mini(); ep["shots"][0]["speaker"] = "nobody"; ep["shots"][0]["id"] = "01_nobody"
    assert any("unknown speaker 'nobody'" in e for e in schema.validate_episode(ep))


def test_unknown_keys_are_warnings():
    ep = mini(foo=1)
    ep["shots"][0]["colour"] = "red"
    ep["shots"][0]["cast"][0]["hat"] = True
    errs, warns = schema.check_episode(ep)
    assert errs == []
    assert any("unknown key 'foo'" in w for w in warns)
    assert any("shot 1 (01_bunty): unknown key 'colour'" in w for w in warns)
    assert any("unknown key 'hat'" in w for w in warns)


def test_bad_genre_and_file_errors(tmp_path):
    assert any("unknown genre 'sitcom'" in e for e in schema.validate_episode(mini(genre="sitcom")))
    bad = tmp_path / "bad.yaml"; bad.write_text("shots: [unclosed")
    with pytest.raises(schema.EpisodeError) as ei:
        schema.load_episode(bad)
    assert "cannot parse" in str(ei.value)
    p = tmp_path / "ep.yaml"; p.write_text(yaml.safe_dump(mini(language="french")))
    with pytest.raises(schema.EpisodeError) as ei:
        schema.load_episode(p)
    assert any("language" in e for e in ei.value.errors)


def test_yaml_on_key_is_attached_prop(tmp_path):
    ep = mini()
    ep["shots"][0]["props"] = [{"name": "glint", True: "bunty"}]   # what YAML makes of `on: bunty`
    s = schema.normalize_shots(ep)[0]
    assert s["props"][0]["of"] == "bunty"


def test_pack_characters_folder(tmp_path):
    (tmp_path / "characters").mkdir()
    (tmp_path / "characters" / "zoya.yaml").write_text(yaml.safe_dump(
        {"id": "zoya", "kind": "human", "gender": "female", "hair": {"style": "hijab", "color": "2a6f97"}}))
    ep = mini(characters=["zoya"])
    ep["shots"] = [{"id": "01_zoya", "speaker": "zoya", "dialogue": "Salaam!"}]
    p = tmp_path / "episode.yaml"; p.write_text(yaml.safe_dump(ep))
    assert schema.load_episode(p)["characters"] == ["zoya"]
    ep["character_defs"] = {"zoya2": {"kind": "creature", "species": "robot"}}
    ep["shots"].append({"id": "02_zoya2", "speaker": "zoya2", "dialogue": "Beep."})
    assert schema.validate_episode(ep) != []          # no _dir -> zoya unknown
    ep["_dir"] = str(tmp_path)
    assert schema.validate_episode(ep) == []


def test_presets_and_characters_api(tmp_path):
    assert "comedy" in presets.list_presets()
    p = presets.load_preset("horror")
    assert p["lighting"]["darkness"] > 0 and p["voice_hints"] and p["publish"]["hashtags"]
    for g in presets.list_presets():
        assert presets.load_preset(g)["publish"]["caption_template"]
    presets.save_preset("mygenre", {"description": "x", "music": {"instrument": "drone"}}, root=tmp_path)
    assert presets.list_presets(tmp_path) == ["mygenre"]
    assert presets.load_preset("mygenre", tmp_path)["pacing"]["min_seconds"] == 2.0   # defaults merged
    with pytest.raises(presets.PresetError):
        presets.save_preset("../evil", {})
    ids = characters.list_characters()
    for cid in ("bunty", "pappu", "sir", "principal", "riya", "mummy", "narrator", "dadi", "chintu", "tommy", "chudail"):
        assert cid in ids
        d = characters.load_character(cid)
        assert characters.validate_character(d) == [], cid
        assert d["voice"]["speaker"] in schema.OPTIONS["svara_speakers"]
    assert characters.load_character("pappu")["voice"]["speaker"] == "Bhojpuri (Male)"
    assert characters.load_character("sir")["voice"]["speaker"] == "Maithili (Male)"
    assert characters.load_character("principal")["voice"]["speaker"] == "Marathi (Male)"
    d = {"id": "neo", "kind": "human", "hair": "spiky", "voice": {"speaker": "Hindi (Male)", "locked": True,
                                                                     "file": "voices/neo.wav", "source": "upload",
                                                                     "permission_confirmed": True}}
    characters.save_character(d, root=tmp_path)
    assert characters.load_character("neo", tmp_path)["voice"]["locked"] is True
    assert characters.validate_character({"id": "x", "hair": {"style": "mohawk"}})
    assert characters.validate_character({"id": "x", "voice": {"speaker": "Klingon (Male)"}})
    # stable: same id -> same figure
    a = characters.build_figure({"id": "zed"}); b = characters.build_figure({"id": "zed"})
    assert a["clothes_color"] == b["clothes_color"] and a["blink"] == b["blink"]
