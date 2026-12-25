"""Cast across reels: My voices, voice identity / persona, roster, uniqueness and locks (docs/CAST_SPEC.md)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import (client, data_root, fake_workers, have_ffmpeg, installed_envs, lock_voices, record,  # noqa: E402,F401
                          wait_idle, write_wav)

from app.api import cast, store, tasks  # noqa: E402

LIB = [{"id": "abhay_young", "name": "Abhay · young", "gender": "male", "age": "young", "style": "casual"},
       {"id": "abhay_young_polished", "name": "Abhay · polished", "gender": "male", "age": "young", "style": "casual"},
       {"id": "shaunak_young", "name": "Shaunak · young", "gender": "male", "age": "young", "style": "casual"},
       {"id": "vasant_sage", "name": "Vasant · sage", "gender": "male", "age": "mature", "style": "sage"},
       {"id": "svara_sir_original", "name": "Svara · Maithili", "persona": "svara_maithili_m", "gender": "male"}]


def library(root: Path, entries=LIB) -> Path:
    lib = root / "voices" / "library"
    lib.mkdir(parents=True, exist_ok=True)
    for i, e in enumerate(entries):
        write_wav(lib / f"{e['id']}.wav", freq=150 + 37 * i)
    (lib / "library.json").write_text(json.dumps({"version": 1, "voices": entries}))
    return lib


def episode(root: Path, ep: str, shots: list[dict], title: str | None = None, **kw) -> None:
    chars = list(dict.fromkeys(s["speaker"] for s in shots if s.get("speaker")))
    data = {"format": 1, "id": ep, "title": title or ep.title(), "genre": "comedy", "language": "hinglish",
            "characters": chars, "shots": shots, **kw}
    (root / "episodes" / f"{ep}.yaml").write_text(yaml.safe_dump(data, sort_keys=False))


def char(c, cid, name=None):
    c.fakes["engine.characters"].save_character({"id": cid, "name": name or cid.title(), "kind": "human"})


def use(c, cid, lid, **kw):
    return c.post(f"/api/characters/{cid}/voice/from-library", json={"library_id": lid, **kw})


def chars_bytes(root: Path) -> dict:
    return {p.name: p.read_bytes() for p in sorted((root / "characters").glob("*"))}


# ------------------------------------------------------------------ library + My voices
def test_library_persona_default_and_override(client):
    library(client.root)
    v = {e["id"]: e for e in client.get("/api/voice-library").json()["voices"]}
    assert v["abhay_young"]["persona"] == v["abhay_young_polished"]["persona"] == "abhay"
    assert v["svara_sir_original"]["persona"] == "svara_maithili_m"      # explicit field wins
    assert v["shaunak_young"]["starred"] is False and v["shaunak_young"]["used_by"] == []


def test_star_unstar_order_missing(client):
    lib = library(client.root)
    r = client.put("/api/voice-library/shaunak_young/star", json={"starred": True})
    assert r.status_code == 200 and r.json()["my_voices"] == ["shaunak_young"]
    client.put("/api/voice-library/abhay_young/star", json={"starred": True})
    assert client.get("/api/voice-library").json()["my_voices"] == ["shaunak_young", "abhay_young"]
    assert client.put("/api/voice-library/nope/star", json={"starred": True}).status_code == 404
    assert client.put("/api/voice-library/Bad..x/star", json={"starred": True}).status_code == 400
    assert client.put("/api/voice-library/nope/star", json={"starred": False}).status_code == 200
    (lib / "shaunak_young.wav").unlink()                                 # starred, but the file is gone
    d = client.get("/api/voice-library").json()
    assert d["my_voices"] == ["abhay_young"] and d["missing"] == ["shaunak_young"]
    assert client.put("/api/voice-library/shaunak_young/star", json={"starred": False}).json()["missing"] == []
    assert json.loads((client.root / "voices" / "_my_voices.json").read_text())["starred"] == ["abhay_young"]


def test_star_never_touches_a_characters_voice(client):
    library(client.root)
    assert use(client, "bunty", "abhay_young").status_code == 200
    before = (client.root / "voices" / "bunty.wav").read_bytes()
    client.put("/api/voice-library/abhay_young/star", json={"starred": True})
    client.put("/api/voice-library/abhay_young/star", json={"starred": False})
    assert (client.root / "voices" / "bunty.wav").read_bytes() == before
    assert client.get("/api/voice-library").json()["voices"][0]["used_by"] == ["bunty"]


# ------------------------------------------------------------------ voice identity
def test_voice_key_lib_by_meta_and_by_sha(client):
    lib = library(client.root)
    use(client, "bunty", "abhay_young")
    assert cast.voice_info("bunty")["key"] == "lib:abhay_young"
    (client.root / "voices" / "pappu.wav").write_bytes((lib / "vasant_sage.wav").read_bytes())  # copied by hand
    vi = cast.voice_info("pappu")
    assert vi["key"] == "lib:vasant_sage" and vi["persona"] == "vasant" and vi["in_library"]
    assert cast.voice_info("bunty")["name"] == "Abhay · young"


def test_voice_key_file_for_upload_and_missing(client):
    library(client.root)
    assert cast.voice_info("bunty")["key"] is None
    write_wav(client.root / "voices" / "bunty.wav", freq=999)
    vi = cast.voice_info("bunty")
    assert vi["key"].startswith("file:") and len(vi["key"]) == 5 + 16 and vi["persona"] is None


def test_tweaked_voice_keeps_persona(client):
    pytest.importorskip("parselmouth")
    library(client.root)
    use(client, "bunty", "abhay_young")
    r = client.post("/api/characters/bunty/voice/fx-apply", json={"preset": "deeper", "style": "normal"})
    assert r.status_code == 200, r.text
    vi = cast.voice_info("bunty")
    assert vi["key"].startswith("file:") and vi["persona"] == "abhay"


def test_library_voice_removed_keeps_working(client):
    lib = library(client.root)
    use(client, "bunty", "abhay_young")
    (lib / "abhay_young.wav").unlink()
    vi = cast.voice_info("bunty")
    assert vi["key"].startswith("file:") and vi["name"] == "Abhay · young" and vi["persona"] == "abhay"


# ------------------------------------------------------------------ roster
def test_roster_get_defaults_untagged_orphans(client):
    (client.root / "roster").mkdir()
    (client.root / "roster" / "roster.yaml").write_text(yaml.safe_dump({"version": 1, "characters": {
        "bunty": {"role": "Student", "tags": ["school_comedy", "office_friends"]},
        "ghost": {"role": "Nobody", "tags": ["horror"]}}}))
    d = client.get("/api/roster").json()
    rows = {r["id"]: r for r in d["characters"]}
    assert rows["bunty"]["role"] == "Student" and rows["bunty"]["tags"] == ["school_comedy", "office_friends"]
    assert rows["pappu"]["tags"] == [] and rows["pappu"]["role"] is None          # untagged
    assert d["orphans"] == ["ghost"] and "ghost" not in rows
    assert rows["bunty"]["reels"] == ["ep1"] and rows["bunty"]["voice"]["key"] is None
    assert {"school_comedy", "office_friends", "horror"} <= {x["id"] for x in d["domains"]}
    assert all(x["brief"] is False for x in d["domains"])                          # no directions/ here


def test_roster_put_tags_role_validation(client):
    r = client.put("/api/roster/pappu", json={"tags": ["School Comedy", "office_friends"], "role": "Student\x07"})
    assert r.status_code == 200 and r.json()["tags"] == ["school_comedy", "office_friends"]
    assert r.json()["role"] == "Student"
    assert client.put("/api/roster/pappu", json={"tags": ["bad/tag"]}).status_code == 400
    assert client.put("/api/roster/pappu", json={"tags": [f"t{i}" for i in range(13)]}).status_code == 400
    assert client.put("/api/roster/pappu", json={"role": "x" * 41}).status_code == 400
    assert client.put("/api/roster/pappu", json={}).status_code == 400
    assert client.put("/api/roster/pappu", json={"role": None}).json()["role"] is None
    assert client.get("/api/roster").json()["characters"][1]["tags"] == ["school_comedy", "office_friends"]


def test_roster_put_unknown_character_404(client):
    assert client.put("/api/roster/meera", json={"tags": []}).status_code == 404
    assert client.put("/api/roster/..%2Fx", json={"tags": []}).status_code in (400, 404)


def test_cast_routes_never_write_characters_dir(client):
    library(client.root)
    before = chars_bytes(client.root)
    client.put("/api/roster/bunty", json={"tags": ["horror"], "role": "Hero"})
    client.put("/api/voice-library/abhay_young/star", json={"starred": True})
    use(client, "bunty", "abhay_young")
    use(client, "pappu", "shaunak_young")
    client.post("/api/characters/bunty/voice/lock", json={"locked": True})
    client.post("/api/characters/bunty/voice/lock", json={"locked": False})
    client.post("/api/episodes/ep1/voices/lock", json={"autopilot": False})
    client.post("/api/reels", json={"title": "Uno Night", "characters": ["bunty"]})
    client.put("/api/reels/ep1/extras", json={"add": ["pappu"]})
    client.put("/api/reels/ep1/direction", json={"notes": "x"})
    assert chars_bytes(client.root) == before


# ------------------------------------------------------------------ uniqueness
def test_from_library_blocks_same_voice_in_shared_reel(client):
    library(client.root)
    assert use(client, "bunty", "abhay_young").status_code == 200
    r = use(client, "pappu", "abhay_young")
    assert r.status_code == 409
    d = r.json()["detail"]
    assert d["message"] == "Already Bunty's voice (Test)" and d["conflict"]["with"] == "bunty"
    assert d["conflict"]["reel"] == "ep1"
    st = client.get("/api/voice-library?for=pappu").json()["status"]["pappu"]
    assert st["abhay_young"]["blocked_by"][0]["id"] == "bunty"                  # the picker shows the same rule


def test_same_persona_warns(client):
    library(client.root)
    use(client, "bunty", "abhay_young")
    r = use(client, "pappu", "abhay_young_polished")
    assert r.status_code == 200 and r.json()["warnings"] == ["Same speaker as Bunty"]
    rows = {c["id"]: c for c in client.get("/api/episodes/ep1/pipeline").json()["sections"]["cast"]["chars"]}
    assert rows["bunty"]["conflict"] == {"kind": "same_persona", "with": ["pappu"]}


def test_cross_reel_share_warns_not_blocks(client):
    library(client.root)
    char(client, "sir", "Sharma Sir")
    episode(client.root, "ep2", [{"id": "01_sir", "speaker": "sir", "dialogue": "x"}], title="Other")
    use(client, "bunty", "vasant_sage")
    r = use(client, "sir", "vasant_sage")                                       # never in a reel with Bunty
    assert r.status_code == 200 and r.json()["warnings"] == ["Also Bunty's voice in other reels"]
    st = client.get("/api/voice-library?for=sir,pappu").json()["status"]
    assert st["sir"]["vasant_sage"]["current"] and st["pappu"]["vasant_sage"]["blocked_by"]
    # the same pair later meets in a reel: now it blocks the other one's lock and shows the conflict
    client.put("/api/reels/ep2/extras", json={"add": ["bunty"]})
    r = client.post("/api/characters/sir/voice/lock", json={"locked": True})
    assert r.status_code == 409 and "Same voice as Bunty" in r.json()["detail"]["message"]


def test_reselect_same_voice_noop(client):
    library(client.root)
    use(client, "bunty", "abhay_young")
    n = len(list((client.root / "voices" / ".backup").glob("bunty_*.wav")))
    r = use(client, "bunty", "abhay_young")
    assert r.status_code == 200 and r.json()["unchanged"] is True
    assert len(list((client.root / "voices" / ".backup").glob("bunty_*.wav"))) == n


def test_from_library_dry_run_changes_nothing_and_lists_affected(client):
    library(client.root)
    char(client, "sir")
    use(client, "bunty", "abhay_young")
    episode(client.root, "ep2", [{"id": "01_bunty", "speaker": "bunty", "dialogue": "x"}], title="Part 2")
    record(client.root, "01_bunty", ep="ep2")
    conv = client.root / "converted" / "ep2" / "01_bunty.wav"
    write_wav(conv)
    before = (client.root / "voices" / "bunty.wav").read_bytes()
    r = use(client, "bunty", "shaunak_young", dry_run=True, episode="ep1").json()
    assert r["ok"] and r["conflict"] is None
    assert r["affected"] == [{"id": "ep2", "title": "Part 2", "source": "speaks", "lines": 1, "converted": 1}]
    assert (client.root / "voices" / "bunty.wav").read_bytes() == before
    r = use(client, "pappu", "abhay_young", dry_run=True).json()
    assert not r["ok"] and r["conflict"]["with"] == "bunty" and r["message"].startswith("Already Bunty")
    lock_voices(client, "bunty", make=False)
    r = use(client, "bunty", "shaunak_young", dry_run=True).json()
    assert r["ok"] is False and r["locked"] and "Unlock" in r["message"]
    assert use(client, "bunty", "shaunak_young").status_code == 409


def test_usage_lists_reels_and_converted(client):
    char(client, "riya")
    client.put("/api/reels/ep1/extras", json={"add": ["riya"]})
    write_wav(client.root / "converted" / "ep1" / "01_bunty.wav")
    u = client.get("/api/characters/bunty/usage").json()
    assert u == {"locked": False, "reels": [{"id": "ep1", "title": "Test", "source": "speaks", "lines": 1,
                                             "converted": 1, "autopilot": False}]}
    from app.api import records                                   # the Unlock confirm names only these reels
    records.update_state(lambda st: st.setdefault("autopilot", {}).__setitem__("ep1", {"on": True}))
    assert client.get("/api/characters/bunty/usage").json()["reels"][0]["autopilot"] is True
    assert client.get("/api/characters/riya/usage").json()["reels"][0]["source"] == "added"


def test_lock_refused_on_collision(client):
    write_wav(client.root / "voices" / "bunty.wav", freq=300)
    write_wav(client.root / "voices" / "pappu.wav", freq=300)
    r = client.post("/api/characters/pappu/voice/lock", json={"locked": True})
    assert r.status_code == 409 and r.json()["detail"]["conflict"]["with"] == "bunty"
    r = client.post("/api/episodes/ep1/voices/lock", json={"autopilot": False})
    assert r.status_code == 409 and "share a voice" in r.json()["detail"]
    assert not client.get("/api/characters/bunty/voice").json()["locked"]       # nothing was locked


def test_unlock_turns_autopilot_off_in_all_reels_using(client):
    from app.api import records as R
    for cid in ("riya", "sir"):
        char(client, cid)
    episode(client.root, "ep2", [{"id": "01_pappu", "speaker": "pappu", "dialogue": "x",
                                  "cast": [{"who": "pappu"}, {"who": "riya"}]}])
    episode(client.root, "ep3", [{"id": "01_pappu", "speaker": "pappu", "dialogue": "x"}])
    client.put("/api/reels/ep3/extras", json={"add": ["sir"]})
    episode(client.root, "ep4", [{"id": "01_pappu", "speaker": "pappu", "dialogue": "x"}])
    R.update_state(lambda st: st.__setitem__("autopilot", {e: {"on": True, "process": True, "render": True}
                                                           for e in ("ep1", "ep2", "ep3", "ep4")}))
    lock_voices(client, "riya", "sir")
    assert client.post("/api/characters/riya/voice/lock", json={"locked": False}).json()["autopilot_off"] == ["ep2"]
    assert client.post("/api/characters/sir/voice/lock", json={"locked": False}).json()["autopilot_off"] == ["ep3"]
    a = R.load_state()["autopilot"]
    assert not a["ep2"]["on"] and not a["ep3"]["on"] and a["ep1"]["on"] and a["ep4"]["on"]


def test_lock_json_wins_over_yaml_and_yaml_untouched(client):
    cf = client.root / "characters" / "bunty.yaml"
    cf.write_text(yaml.safe_dump({"id": "bunty", "name": "Bunty", "kind": "human",
                                  "voice": {"speaker": "Hindi (Male)", "locked": True}}) + "# keep me\n")
    before = cf.read_bytes()
    write_wav(client.root / "voices" / "bunty.wav", freq=301)
    assert client.get("/api/characters/bunty/voice").json()["locked"] is True       # yaml default
    assert client.post("/api/characters/bunty/voice/lock", json={"locked": False}).json()["locked"] is False
    assert client.get("/api/characters/bunty/voice").json()["locked"] is False      # json wins: unlock works
    assert json.loads((client.root / "voices" / "bunty.json").read_text())["locked"] is False
    assert cf.read_bytes() == before                                                # comment and all kept


def test_library_install_follows_styles(client, monkeypatch, installed_envs):
    library(client.root)
    root = client.root
    write_wav(root / "voices" / "bunty.wav", freq=500)
    write_wav(root / "voices" / "bunty__whisper.wav", freq=900)                     # an old Svara whisper
    store.save_voice_meta("bunty", style="whisper", source="svara", speaker="Hindi (Male)", text="x", seed=None)
    made = []
    monkeypatch.setattr(tasks, "whisperize_job", lambda cid: (lambda job: made.append(cid) or {"message": "ok"}))
    r = use(client, "bunty", "abhay_young")
    assert r.status_code == 200 and r.json()["remade"] == ["whisper"]
    assert not (root / "voices" / "bunty__whisper.wav").exists()
    assert list((root / "voices" / ".backup").glob("bunty__whisper_*.wav"))
    # a whisper picked for the new voice records made_for and stays when the same voice is picked again
    assert use(client, "bunty", "vasant_sage", style="whisper").status_code == 200
    assert store.voice_meta("bunty")["styles"]["whisper"]["made_for"] == "lib:abhay_young"
    wait_idle()
    assert made == ["bunty"]


def test_upload_same_file_as_other_character_blocked(client, tmp_path):
    if not have_ffmpeg():
        pytest.skip("ffmpeg missing")
    src = write_wav(tmp_path / "v.wav", freq=444)
    with open(src, "rb") as f:
        blob = f.read()
    r = client.post("/api/characters/bunty/voice/upload", files={"file": ("v.wav", blob)}, data={"permission": "true"})
    assert r.status_code == 200, r.text
    r = client.post("/api/characters/pappu/voice/upload", files={"file": ("v.wav", blob)}, data={"permission": "true"})
    assert r.status_code == 409 and r.json()["detail"]["conflict"]["with"] == "bunty"
    assert not (client.root / "voices" / "pappu.wav").exists()


def test_generate_returns_affected(client, monkeypatch):
    monkeypatch.setattr(tasks, "make_voice_job", lambda *a, **k: (lambda job: {"message": "ok"}))
    write_wav(client.root / "converted" / "ep1" / "01_bunty.wav")
    r = client.post("/api/characters/bunty/voice/generate", json={"speaker": "Hindi (Male)", "text": "namaste"})
    assert r.status_code == 200 and r.json()["affected"][0]["id"] == "ep1"
    wait_idle()


def test_delete_character_refused_while_an_extra(client):
    char(client, "riya")
    client.put("/api/reels/ep1/extras", json={"add": ["riya"]})
    assert client.delete("/api/characters/riya").status_code == 409
    client.put("/api/reels/ep1/extras", json={"remove": ["riya"]})
    assert client.delete("/api/characters/riya").status_code == 200


def test_pipeline_cast_rows_fields_and_speakers_only_gate(client, fake_workers):
    library(client.root)
    char(client, "riya")
    client.put("/api/voice-library/abhay_young/star", json={"starred": True})
    use(client, "bunty", "abhay_young")
    use(client, "pappu", "shaunak_young")
    client.put("/api/reels/ep1/extras", json={"add": ["riya"]})
    (client.root / "roster").mkdir()
    (client.root / "roster" / "roster.yaml").write_text(yaml.safe_dump(
        {"characters": {"bunty": {"role": "Student", "tags": ["school_comedy"]}}}))
    lock_voices(client, "bunty", "pappu", make=False)
    P = client.get("/api/episodes/ep1/pipeline").json()
    rows = {c["id"]: c for c in P["sections"]["cast"]["chars"]}
    assert list(rows) == ["bunty", "pappu", "riya"]
    b = rows["bunty"]
    assert b["source"] == "speaks" and b["speaks"] and b["lines"] == 1 and b["role"] == "Student"
    assert b["tags"] == ["school_comedy"]
    assert b["voice"] == {"key": "lib:abhay_young", "library_id": "abhay_young", "name": "Abhay · young",
                          "persona": "abhay", "in_library": True, "starred": True}
    assert rows["riya"]["source"] == "added" and not rows["riya"]["speaks"] and not rows["riya"]["has_voice"]
    # a silent extra without a voice neither blocks nor counts
    assert P["sections"]["cast"]["state"] == "done" and P["autopilot"]["allowed"]
    assert P["sections"]["cast"]["summary"].startswith("2 voices locked")
