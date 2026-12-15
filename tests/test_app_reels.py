"""Reels: New reel, sidecars, the derived cast, extras, direction notes, briefs, script into a reel, export / import
(docs/CAST_SPEC.md 2, 4.3, 4.4, 6)."""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import ROOT, client, data_root, fake_workers, installed_envs, lock_voices, make_zip, write_wav  # noqa: E402,F401

from app.api import reels, store  # noqa: E402


def briefs(root: Path) -> None:
    shutil.copytree(ROOT / "directions", root / "directions")
    (root / "roster").mkdir(exist_ok=True)
    shutil.copy(ROOT / "roster" / "roster.yaml", root / "roster" / "roster.yaml")


def char(c, *cids):
    for cid in cids:
        c.fakes["engine.characters"].save_character({"id": cid, "name": cid.title(), "kind": "human"})


def tree(root: Path) -> dict:
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file() and "jobs" not in p.parts:
            out[str(p.relative_to(root))] = p.read_bytes()
    return out


def episode(root, ep, shots, **kw):
    chars = list(dict.fromkeys(s["speaker"] for s in shots if s.get("speaker")))
    d = {"format": 1, "id": ep, "title": ep.title(), "genre": "comedy", "language": "hinglish",
         "characters": chars, "shots": shots, **kw}
    (root / "episodes" / f"{ep}.yaml").write_text(yaml.safe_dump(d, sort_keys=False))


# ------------------------------------------------------------------ new reel
def test_new_reel_creates_only_its_files(client):
    briefs(client.root)
    char(client, "riya")
    write_wav(client.root / "voices" / "bunty.wav")
    before = tree(client.root)
    r = client.post("/api/reels", json={"title": "Uno Night", "domain": "office_friends",
                                        "characters": ["bunty", "riya"], "notes": "Bunty loses every round."})
    assert r.status_code == 200, r.text
    assert r.json()["id"] == "uno_night" and r.json()["warnings"] == []
    after = tree(client.root)
    new = sorted(set(after) - set(before))
    assert new == ["episodes/uno_night.direction.md", "episodes/uno_night.reel.yaml", "episodes/uno_night.yaml",
                   "state/studio.json"]
    assert all(after[k] == v for k, v in before.items())                           # nothing else changed
    d = yaml.safe_load(after["episodes/uno_night.yaml"])
    assert d["characters"] == [] and d["shots"] == [] and d["genre"] == "comedy" and d["language"] == "hinglish"
    side = yaml.safe_load(after["episodes/uno_night.reel.yaml"])
    assert side["domain"] == "office_friends" and side["extras"] == ["bunty", "riya"]
    assert json.loads(after["state/studio.json"])["last_episode"] == "uno_night"
    rows = {e["id"]: e for e in client.get("/api/episodes").json()}
    assert rows["uno_night"]["domain_label"] == "Office friends" and rows["uno_night"]["mtime"]
    assert rows["ep1"]["domain"] == "school_comedy"                                # legacy: guessed from comedy
    assert not (client.root / "episodes" / "ep1.reel.yaml").exists()               # the guess is never written


def test_new_reel_id_suffix_and_explicit_id_409(client):
    a = client.post("/api/reels", json={"title": "Test!"}).json()["id"]
    b = client.post("/api/reels", json={"title": "Test!"}).json()["id"]
    assert (a, b) == ("test", "test_2")
    assert client.post("/api/reels", json={"title": "x", "id": "ep1"}).status_code == 409
    long = client.post("/api/reels", json={"title": "word " * 30}).json()["id"]
    assert len(long) <= 56
    assert client.post("/api/reels", json={"title": "x", "id": "Bad Id"}).status_code == 400


def test_new_reel_unknown_domain_genre_character_400(client):
    briefs(client.root)
    assert client.post("/api/reels", json={"title": "x", "domain": "space"}).status_code == 400
    assert client.post("/api/reels", json={"title": "x", "genre": "opera"}).status_code == 400
    assert client.post("/api/reels", json={"title": "x", "characters": ["meera"]}).status_code == 400
    assert client.post("/api/reels", json={"title": "x", "language": "klingon"}).status_code == 400
    assert client.post("/api/reels", json={"title": "x", "notes": "a\x00b"}).status_code == 400
    assert client.post("/api/reels", json={"title": "x", "notes": "x" * (33 * 1024)}).status_code == 413
    assert [e["id"] for e in client.get("/api/episodes").json()] == ["ep1"]


def test_genre_defaults_from_domain(client):
    briefs(client.root)
    r = client.post("/api/reels", json={"title": "Haveli", "domain": "horror"}).json()
    assert store.read_raw_file(store.episode_file(r["id"]))["genre"] == "horror"
    r = client.post("/api/reels", json={"title": "Family", "domain": "family"}).json()   # a tag without a brief
    assert store.read_raw_file(store.episode_file(r["id"]))["genre"] == "comedy"


def test_twin_reel_hindi_english(client):
    briefs(client.root)
    r = client.post("/api/reels", json={"title": "Chanakya on patience", "domain": "chanakya_motivation",
                                        "genre": "comedy", "languages": ["hindi", "english"], "notes": "scroll"})
    assert r.status_code == 200, r.text
    assert r.json()["ids"] == ["chanakya_on_patience_hi", "chanakya_on_patience_en"]
    for eid, lang in zip(r.json()["ids"], ("hindi", "english")):
        assert store.read_raw_file(store.episode_file(eid))["language"] == lang
        assert reels.load_sidecar(eid)["domain"] == "chanakya_motivation"
        assert reels.load_notes(eid)["notes"].strip() == "scroll"
    d = client.get("/api/directions").json()
    assert next(x for x in d if x["id"] == "chanakya_motivation")["languages"] == ["hindi", "english"]


# ------------------------------------------------------------------ cast derivation
def test_cast_derivation_order_and_sources(client):
    char(client, "sir", "riya", "dadi", "tommy", "chintu")
    episode(client.root, "mix", [
        {"id": "01_sir", "speaker": "sir", "dialogue": "a", "cast": [{"who": "sir"}, {"who": "riya"}]},
        {"id": "02_bunty", "speaker": "bunty", "dialogue": "b",
         "phases": [{"cast": [{"who": "dadi"}]}], "split": {"panes": [{"cast": ["tommy"]}, {"cast": []}]}},
        {"id": "03_sir", "speaker": "sir", "dialogue": "c", "cast": [{"who": "ghost_x"}]}],
        characters=["sir", "bunty", "pappu"])                                       # stored list is ignored
    reels.save_sidecar("mix", extras=["chintu", "riya", "nobody"])
    rows = client.get("/api/reels/mix").json()["cast"]
    assert [(r["id"], r["source"], r["lines"]) for r in rows] == [
        ("sir", "speaks", 2), ("bunty", "speaks", 1), ("riya", "in_shots", 0), ("dadi", "in_shots", 0),
        ("tommy", "in_shots", 0), ("chintu", "added", 0)]


def test_character_defs_speaker_is_listed(client):
    episode(client.root, "defs", [{"id": "01_chanakya", "speaker": "chanakya", "dialogue": "a"}],
            character_defs={"chanakya": {"name": "Chanakya"}})
    rows = client.get("/api/reels/defs").json()["cast"]
    assert rows[0]["id"] == "chanakya" and rows[0]["speaks"]
    P = client.get("/api/episodes/defs/pipeline").json()
    assert [c["id"] for c in P["sections"]["cast"]["chars"]] == ["chanakya"]       # a row for the blocker
    assert "Chanakya has no voice" in P["autopilot"]["blockers"]


def test_teacher_student_reel_shows_two(client):
    char(client, "sir")
    episode(client.root, "class", [{"id": "01_sir", "speaker": "sir", "dialogue": "a"},
                                   {"id": "02_bunty", "speaker": "bunty", "dialogue": "b"}])
    chars = client.get("/api/episodes/class/pipeline").json()["sections"]["cast"]["chars"]
    assert [c["id"] for c in chars] == ["sir", "bunty"]


def test_extras_add_remove_speaker_noop_warning(client):
    char(client, "riya", "sir")
    write_wav(client.root / "voices" / "riya.wav", freq=333)
    write_wav(client.root / "voices" / "sir.wav", freq=333)
    r = client.put("/api/reels/ep1/extras", json={"add": ["riya", "sir"]}).json()
    assert r["extras"] == ["riya", "sir"] and [c["id"] for c in r["cast"]][-2:] == ["riya", "sir"]
    assert "Sir has the same voice as Riya" in r["warnings"]                        # a warning, not a block
    r = client.put("/api/reels/ep1/extras", json={"remove": ["bunty", "sir"]}).json()
    assert r["extras"] == ["riya"] and r["warnings"] == ["Bunty is in the script"]
    assert client.put("/api/reels/ep1/extras", json={"add": ["meera"]}).status_code == 404
    assert client.put("/api/reels/nope/extras", json={"add": ["riya"]}).status_code == 404
    assert client.put("/api/reels/ep1/extras", json={"add": ["../x"]}).status_code == 400


# ------------------------------------------------------------------ direction notes + briefs
def test_direction_put_get_limits(client):
    briefs(client.root)
    reels.save_sidecar("ep1", domain="office_friends")
    r = client.put("/api/reels/ep1/direction", json={"notes": "Uno in the pantry.\nBoss enters at the end."})
    assert r.status_code == 200 and r.json()["notes"].startswith("Uno in the pantry")
    d = client.get("/api/reels/ep1/direction").json()
    assert d["brief"]["id"] == "office_friends" and "Uno" in d["brief"]["text"]
    assert d["precedence"][0] == "reel direction notes"
    assert client.put("/api/reels/ep1/direction", json={"notes": "x" * (32 * 1024 + 1)}).status_code == 413
    assert client.put("/api/reels/ep1/direction", json={"notes": "a\x00"}).status_code == 400
    assert client.put("/api/reels/ep1/direction", json={"notes": "  "}).json()["notes"] == ""
    assert not (client.root / "episodes" / "ep1.direction.md").exists()
    P = client.get("/api/episodes/ep1/pipeline").json()["sections"]["episode"]
    assert P["domain"] == "office_friends" and P["domain_label"] == "Office friends" and P["brief"] == "office_friends"
    assert P["has_notes"] is False


def test_direction_path_traversal_rejected(client):
    for bad in ("..%2Fx", "x.md", "Ep1"):
        assert client.put(f"/api/reels/{bad}/direction", json={"notes": "x"}).status_code in (400, 404)
    assert client.get("/api/directions/..%2Fsecrets").status_code in (400, 404)


def test_directions_list_get(client):
    briefs(client.root)
    lst = client.get("/api/directions").json()
    assert [d["id"] for d in lst] == ["chanakya_motivation", "horror", "office_friends", "school_comedy"]
    assert next(d for d in lst if d["id"] == "horror")["genre"] == "horror"
    g = client.get("/api/directions/chanakya_motivation").json()
    for words in ("holds a scroll", "ashram", "stone in a jungle", "Buddha", "Hindi + English", "video-direction"):
        assert words.lower() in g["text"].lower(), words
    assert client.get("/api/directions/_TEMPLATE").status_code in (400, 404)
    assert client.get("/api/directions/nope").status_code == 404


def test_real_briefs_follow_the_template():
    sections = ["World", "Recurring locations", "Regular cast and acting traits", "Camera and pacing",
                "Signature shots", "Props", "Do / Don't", "Sound", "Hooks that fit", "TODO for the engine"]
    for p in (ROOT / "directions").glob("*.md"):
        text = p.read_text()
        fm, body = reels.parse_brief(text)
        assert fm.get("label") and "video-direction/SKILL.md" in body, p.name
        assert "Never overrides its hard rules" in body and "9:16" in body, p.name
        for s in sections:
            assert f"## {s}" in body, (p.name, s)
    off = (ROOT / "directions" / "office_friends.md").read_text()
    assert "Uno" in off and "No UNO logo" in off and "TODO new characters" in off


# ------------------------------------------------------------------ genre / language / domain
def test_genre_change_edits_the_raw_file_only(client):
    """The normalised episode has every shot filled from the preset; saving it back would bake the old preset in."""
    briefs(client.root)
    schema = client.fakes["engine.schema"]
    raw_load = schema.load_episode

    def normalising_load(path):
        d = raw_load(path)
        for s in d.get("shots") or []:
            s.setdefault("camera", "static")
            s.setdefault("transition", "cut")
        return d
    schema.load_episode = normalising_load
    try:
        r = client.put("/api/reels/ep1/meta", json={"genre": "horror", "domain": "horror", "language": "english"})
        assert r.status_code == 200, r.text
        saved = yaml.safe_load((client.root / "episodes" / "ep1.yaml").read_text())
        assert saved["genre"] == "horror" and saved["language"] == "english"
        assert all("camera" not in s and "transition" not in s for s in saved["shots"])
        assert r.json()["domain"] == "horror" and not r.json()["domain_guessed"]
    finally:
        schema.load_episode = raw_load
    assert client.put("/api/reels/ep1/meta", json={"genre": "opera"}).status_code == 400
    assert client.put("/api/reels/ep1/meta", json={"domain": "space"}).status_code == 400
    assert client.put("/api/reels/ep1/meta", json={"domain": None}).json()["domain"] is None


# ------------------------------------------------------------------ script into a reel
def test_script_into_reel_keeps_meta_and_sidecars(client):
    briefs(client.root)
    rid = client.post("/api/reels", json={"title": "Uno Night", "domain": "office_friends", "characters": ["pappu"],
                                          "notes": "n"}).json()["id"]
    raw0 = store.read_raw_file(store.episode_file(rid))
    txt = "01_bunty|Arre yaar!|panicked\n02_pappu|Chill.|lazy\n"
    r = client.post(f"/api/episodes/{rid}/script", files={"file": ("s.txt", txt.encode())})
    assert r.status_code == 200, r.text
    assert r.json()["lines"] == 2
    d = store.read_raw_file(store.episode_file(rid))
    assert d["title"] == raw0["title"] == "Uno Night" and d["genre"] == raw0["genre"]
    assert [s["id"] for s in d["shots"]] == ["01_bunty", "02_pappu"]
    assert reels.load_sidecar(rid)["extras"] == ["pappu"] and reels.load_notes(rid)["notes"].strip() == "n"
    y = yaml.safe_dump({"title": "Renamed", "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "x"}],
                        "characters": ["bunty"]}).encode()
    r = client.post(f"/api/episodes/{rid}/script", files={"file": ("s.yaml", y)}, data={"replace": "true"})
    assert r.status_code == 200 and store.read_raw_file(store.episode_file(rid))["title"] == "Renamed"


def test_script_into_reel_409_when_lines_or_busy(client, fake_workers):
    txt = b"01_bunty|x|y\n"
    r = client.post("/api/episodes/ep1/script", files={"file": ("s.txt", txt)})
    assert r.status_code == 409 and "Replace lines" in r.json()["detail"]
    from app.api import runtime
    fake_workers.set("hold_clean")
    j = runtime.jobs().submit("clean", lambda job: __import__("time").sleep(0.5) or {}, queue_name="audio",
                              episode="ep1")
    r = client.post("/api/episodes/ep1/script", files={"file": ("s.txt", txt)}, data={"replace": "true"})
    assert r.status_code == 409
    runtime.jobs().wait(j["id"], 5)
    fake_workers.set("hold_clean", False)
    assert client.post("/api/episodes/ep1/script", files={"file": ("s.exe", txt)},
                       data={"replace": "true"}).status_code == 400


# ------------------------------------------------------------------ export / import
def test_export_zip_contents_and_reimport_reads_direction(client, tmp_path):
    briefs(client.root)
    reels.save_sidecar("ep1", domain="school_comedy")
    reels.save_notes("ep1", "Sir turns slowly.")
    r = client.get("/api/episodes/ep1/export?fmt=zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert 'filename="ep1_pack.zip"' in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    names = set(z.namelist())
    assert {"ep1/episode.yaml", "ep1/BRIEF.md", "ep1/direction.md"} <= names
    if (ROOT / "EPISODE_FORMAT.md").exists():
        assert "ep1/EPISODE_FORMAT.md" in names and "ep1/video-direction.md" in names
    brief = z.read("ep1/BRIEF.md").decode()
    assert "Precedence: reel direction notes > domain brief > genre preset" in brief
    assert "| Bunty | `bunty` |" in brief and "Sir turns slowly." in brief and "School comedy" in brief
    # round trip into another reel id: the notes come back, the .md references are ignored
    reels.save_notes("ep1", "")
    p = tmp_path / "back.zip"
    p.write_bytes(r.content)
    rep = client.post("/api/episodes/import-pack", files={"file": ("back.zip", p.read_bytes())},
                      data={"overwrite": "true"}).json()
    assert rep["id"] == "ep1" and rep["direction"] is True
    assert reels.load_notes("ep1")["notes"].strip() == "Sir turns slowly."
    assert not (client.root / "directions" / "EPISODE_FORMAT.md").exists()


def _pack(tmp_path, entries):
    return make_zip(tmp_path / "p.zip", entries).read_bytes()


def test_pack_direction_limits(client, tmp_path):
    ep = yaml.safe_dump({**yaml.safe_load((client.root / "episodes" / "ep1.yaml").read_text()), "id": "packed"})
    post = lambda b: client.post("/api/episodes/import-pack", files={"file": ("p.zip", b)})  # noqa: E731
    r = post(_pack(tmp_path, {"w/packed.yaml": ep, "w/direction.md": "x" * (33 * 1024)}))
    assert r.status_code == 422 and "32 KB" in r.text
    r = post(_pack(tmp_path, {"packed.yaml": ep, "direction.md": b"\xff\xfe bad"}))
    assert r.status_code == 422 and "UTF-8" in r.text
    r = post(_pack(tmp_path, {"packed.yaml": ep, "x/direction.md": "nested", "BRIEF.md": "b",
                              "directions/horror.md": "overwrite?"}))
    assert r.status_code == 200 and r.json()["direction"] is False                  # nested one ignored
    assert not (client.root / "episodes" / "packed.direction.md").exists()
    assert not (client.root / "directions").exists()
    r = post(_pack(tmp_path, {"packed2.yaml": ep.replace("packed", "packed2"), "../direction.md": "x"}))
    assert r.status_code == 400


def test_import_keeps_existing_notes_unless_overwrite(client, tmp_path):
    reels.save_notes("ep1", "mine")
    reels.save_sidecar("ep1", domain="horror", extras=["pappu"])
    ep = (client.root / "episodes" / "ep1.yaml").read_text()
    b = _pack(tmp_path, {"ep1.yaml": ep, "direction.md": "theirs"})
    rep = client.post("/api/episodes/import-pack", files={"file": ("p.zip", b)},
                      data={"overwrite": "true"}).json()
    assert reels.load_notes("ep1")["notes"].strip() == "theirs" and rep["direction"]
    assert reels.load_sidecar("ep1")["extras"] == ["pappu"]                         # the sidecar is kept


# ------------------------------------------------------------------ store: sidecars
def test_list_episode_ids_ignores_sidecars(client):
    reels.save_sidecar("ep1", domain="horror")
    reels.save_notes("ep1", "n")
    (client.root / "episodes" / "x.reel.yaml").write_text("domain: horror\n")
    assert store.list_episode_ids() == ["ep1"]


def test_delete_and_duplicate_handle_sidecars(client):
    reels.save_sidecar("ep1", domain="horror", extras=["pappu"])
    reels.save_notes("ep1", "n")
    assert client.post("/api/episodes/ep1/duplicate", json={"new_id": "ep1b"}).status_code == 200
    assert reels.load_sidecar("ep1b")["extras"] == ["pappu"] and reels.load_notes("ep1b")["notes"].strip() == "n"
    assert client.delete("/api/episodes/ep1b").status_code == 200
    assert not list((client.root / "episodes").glob("ep1b*"))
    assert reels.load_sidecar("ep1")["saved"]


# ------------------------------------------------------------------ pipeline: cast states
def test_zero_lines_cast_ready_reel_card_is_next(client):
    char(client, "riya")
    rid = client.post("/api/reels", json={"title": "Empty", "characters": ["riya"]}).json()["id"]
    P = client.get(f"/api/episodes/{rid}/pipeline").json()
    S = P["sections"]
    assert S["episode"]["state"] == "ready" and S["cast"]["state"] == "ready"
    assert P["next"]["section"] in ("setup", "episode")                            # never the cast
    assert [c["id"] for c in S["cast"]["chars"]] == ["riya"] and S["record"]["state"] == "locked"


def test_speaker_conflict_blocks_and_sets_error(client, fake_workers):
    write_wav(client.root / "voices" / "bunty.wav", freq=300)
    write_wav(client.root / "voices" / "pappu.wav", freq=300)
    P = client.get("/api/episodes/ep1/pipeline").json()
    S = P["sections"]["cast"]
    assert S["state"] == "error" and S["shared"] == [["Bunty", "Pappu"]]
    assert {c["id"]: c["conflict"]["kind"] for c in S["chars"]} == {"bunty": "same_voice", "pappu": "same_voice"}
    assert P["next"] == {"section": "cast", "state": "error", "text": "Pick another voice for Bunty or Pappu"}
    assert client.put("/api/episodes/ep1/autopilot", json={"on": True}).status_code == 409


def test_extra_conflict_only_warns(client, fake_workers):
    char(client, "riya")
    lock_voices(client, "bunty", "pappu")
    (client.root / "voices" / "riya.wav").write_bytes((client.root / "voices" / "bunty.wav").read_bytes())
    client.put("/api/reels/ep1/extras", json={"add": ["riya"]})
    P = client.get("/api/episodes/ep1/pipeline").json()
    rows = {c["id"]: c for c in P["sections"]["cast"]["chars"]}
    assert rows["riya"]["conflict"] == {"kind": "same_voice", "with": ["bunty"]}
    assert P["sections"]["cast"]["state"] == "done" and P["autopilot"]["allowed"]


def test_new_unsafe_routes_refuse_foreign_origin(client):
    h = {"Origin": "https://evil.example"}
    for method, path, body in [("POST", "/api/reels", {"title": "x"}), ("PUT", "/api/reels/ep1/meta", {}),
                               ("PUT", "/api/reels/ep1/extras", {}), ("PUT", "/api/reels/ep1/direction", {}),
                               ("PUT", "/api/roster/bunty", {"tags": []}),
                               ("PUT", "/api/voice-library/x/star", {"starred": True}),
                               ("POST", "/api/episodes/ep1/script", None)]:
        r = client.request(method, path, json=body, headers=h)
        assert r.status_code == 403, (method, path)


def test_health_has_api_version(client):
    from app.api import config
    assert client.get("/api/health").json()["api_version"] == config.API_VERSION >= 2


def _real_empty_rule(c, monkeypatch):
    """Make the fake engine refuse a reel without shots exactly like engine/schema.py does."""
    sch = c.fakes["engine.schema"]
    load0, val0 = sch.load_episode, sch.validate_episode
    msg = "episode: 'shots' must be a non-empty list"

    def load(path):
        d = load0(path)
        if not d.get("shots"):
            raise sch.EpisodeError([msg])
        return d

    def validate(data, root=None):
        errs = list(val0(data, root))
        return errs + [msg] if not data.get("shots") else errs
    monkeypatch.setattr(sch, "load_episode", load)
    monkeypatch.setattr(sch, "validate_episode", validate)
    return msg


def test_new_reel_with_the_real_empty_shots_rule_is_ready_not_error(client, monkeypatch, installed_envs):
    """Regression: the real engine refuses `shots: []`, so a brand-new reel showed 'Fix the script (1 problem)'
    and an empty, locked Voices card. A reel without shots is 'no lines yet': the cast shows the picked
    characters and the next step is Paste the script."""
    msg = _real_empty_rule(client, monkeypatch)
    char(client, "riya")
    rid = client.post("/api/reels", json={"title": "Teacher and student", "characters": ["riya", "bunty"]}).json()["id"]
    P = client.get(f"/api/episodes/{rid}/pipeline").json()
    S = P["sections"]
    assert S["episode"]["state"] == "ready" and S["episode"]["errors"] == []
    assert P["next"] == {"section": "episode", "state": "ready", "text": "Paste the script"}
    assert S["cast"]["state"] == "ready" and [c["id"] for c in S["cast"]["chars"]] == ["riya", "bunty"]
    assert client.get(f"/api/episodes/{rid}").status_code == 200
    row = next(e for e in client.get("/api/episodes").json() if e["id"] == rid)
    assert row["ok"] and row["lines"] == 0 and row["title"] == "Teacher and student"
    assert client.post(f"/api/episodes/{rid}/validate").json()["errors"] == []
    # the engine's rule still holds where shots are required
    assert msg in store.validate({"id": rid, "shots": []})
    bad = client.root / "episodes" / "broken.yaml"
    bad.write_text("format: 1\nid: broken\nshots: []\ngenre: 7\n")
    monkeypatch.setattr(client.fakes["engine.schema"], "load_episode",
                        lambda p: (_ for _ in ()).throw(client.fakes["engine.schema"].EpisodeError(
                            [msg, "episode: genre must be text"])))
    assert client.get("/api/episodes/broken").status_code == 400   # other errors are still reported


def test_brief_cast_table_counts_lines_in_english(client):
    shots = [{"id": "01_sir", "speaker": "sir", "dialogue": "Homework?", "direction": "Tired"},
             {"id": "02_riya", "speaker": "riya", "dialogue": "Sir...", "direction": "Fast"},
             {"id": "03_sir", "speaker": "sir", "dialogue": "Bas.", "direction": "Flat"}]
    char(client, "sir", "riya")
    episode(client.root, "hw", shots)
    text = reels.brief_text("hw")
    assert "| speaks (2 lines) |" in text and "| speaks (1 line) |" in text and "(1 lines)" not in text


def test_first_sidecar_of_a_legacy_reel_keeps_the_guessed_domain(client):
    """Regression: adding an extra to a legacy reel (no sidecar, domain guessed from genre comedy) wrote a sidecar with
    domain null, so the reel lost its domain label and its brief."""
    briefs(client.root)
    char(client, "riya")
    assert client.get("/api/reels/ep1").json()["domain"] == "school_comedy"     # guessed, not saved
    assert client.put("/api/reels/ep1/extras", json={"add": ["riya"]}).status_code == 200
    side = yaml.safe_load((client.root / "episodes" / "ep1.reel.yaml").read_text())
    assert side["domain"] == "school_comedy" and side["extras"] == ["riya"]
    r = client.get("/api/reels/ep1").json()
    assert r["domain"] == "school_comedy" and r["domain_guessed"] is False and r["brief"]["id"] == "school_comedy"
    # an explicit domain change (also to none) still wins
    assert client.put("/api/reels/ep1/meta", json={"domain": None}).json()["domain"] is None
    client.put("/api/reels/ep1/extras", json={"remove": ["riya"]})
    assert client.get("/api/reels/ep1").json()["domain"] is None
