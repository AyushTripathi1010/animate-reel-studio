"""My sounds API (app/api/sounds_api.py): drafts -> preview -> save, duplicates, edit / re-edit, delete with usage,
restore, filters and facets, built-in previews, peaks, per-shot sound edits with `expect`, cues, speech cleanup on
the gpu queue."""
import json
import os
import sys
import time

import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from pack_fixtures import real_client, real_root  # noqa: E402,F401
from sound_fixtures import make_media, tone_wav  # noqa: E402

from app.api import config  # noqa: E402

EP = {"id": "snd_ep", "title": "Sound test", "genre": "comedy", "language": "hinglish", "characters": ["bunty"],
      "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "Arre yaar main toh bas so raha tha",
                 "background": "classroom"},
                {"id": "s02", "background": "classroom", "min_seconds": 1.5, "sfx": ["boing"]}]}


def upload(c, path, name=None, how="upload"):
    r = c.post("/api/sounds/drafts", files=[("files", (name or path.name, path.read_bytes()))], data={"how": how})
    assert r.status_code == 200, r.text
    return r.json()["drafts"][0]


def save(c, did, **kw):
    body = {"name": "Chappal hit", "category": "hit", "tags": ["chappal", "slap"], "genres": ["comedy"],
            "description": "Leather slipper on a pillow", "origin": {"kind": "own"},
            "edit": {"start": 0.1, "end": 0.55}}
    body.update(kw)
    return c.post(f"/api/sounds/drafts/{did}/save", json=body)


@pytest.fixture
def lib(real_client, tmp_path):
    (real_client.root / "episodes" / "snd_ep.yaml").write_text(yaml.safe_dump(EP, sort_keys=False))
    d = upload(real_client, tone_wav(tmp_path / "chappal_slap.wav", noise=0.002))
    r = save(real_client, d["draft_id"])
    assert r.status_code == 201, r.text
    real_client.sound = r.json()["sound"]
    return real_client


def test_api_version_and_meta(real_client):
    assert config.API_VERSION >= 4 and real_client.get("/api/health").json()["api_version"] == config.API_VERSION
    m = real_client.get("/api/sounds/meta").json()
    assert {c["id"] for c in m["categories"]} == {"hit", "whoosh", "comedy", "meme", "horror", "human", "ambience",
                                                  "music", "phone-ui", "nature", "vehicle", "other"}
    assert any(x["id"] == "cc-by" and x["credit"] for x in m["licences"])
    assert m["speech_cleanup"]["available"] is False and "Svara" in m["speech_cleanup"]["why"]


def test_draft_suggestions_preview_and_save(real_client, tmp_path):
    d = upload(real_client, tone_wav(tmp_path / "chappal_slap.wav"))
    assert d["suggest"]["category"] == "hit" and d["suggest"]["tags"] == ["chappal", "slap"]
    s, e = d["suggest"]["trim"]
    assert 0.12 <= s <= 0.15 and 0.45 <= e <= 0.53
    assert real_client.get(d["audio"]).status_code == 200
    pk = real_client.get(d["peaks_url"] + "?bins=200").json()
    assert len(pk["peaks"]) == 200 and pk["duration"] == pytest.approx(0.6, abs=0.01)
    body = {"category": "hit", "edit": {"start": s, "end": e, "fade_out_ms": 20}}
    p1 = real_client.post(f"/api/sounds/drafts/{d['draft_id']}/preview", json=body).json()
    p2 = real_client.post(f"/api/sounds/drafts/{d['draft_id']}/preview", json=body).json()
    assert p1["hash"] == p2["hash"] and abs(p1["lufs_m_max"] + 14) <= 0.5
    assert real_client.get(p1["audio"]).status_code == 200
    bad = real_client.post(f"/api/sounds/drafts/{d['draft_id']}/preview", json={"category": "hit",
                                                                                   "edit": {"start": 0.5, "end": .51}})
    assert bad.status_code == 400
    r = save(real_client, d["draft_id"], edit={"start": s, "end": e})
    assert r.status_code == 201, r.text
    snd = r.json()["sound"]
    assert snd["id"] == "chappal-hit" and snd["bake"] == "yes" and snd["origin"]["how"] == "upload"
    root = real_client.root
    assert (root / "sounds" / "files" / "chappal-hit.wav").exists()
    assert (root / "sounds" / "source" / "chappal-hit.wav").exists()
    assert snd["sample_rate"] == 48000 and abs(snd["lufs_m_max"] + 14) <= 0.5
    import soundfile as sf
    info = sf.info(str(root / "sounds" / "files" / "chappal-hit.wav"))
    assert info.samplerate == 48000 and info.channels == 1 and info.subtype == "PCM_24"
    assert real_client.get(f"/api/sounds/drafts/{d['draft_id']}").status_code == 404     # the draft is gone


def test_save_validation(real_client, tmp_path):
    d = upload(real_client, tone_wav(tmp_path / "a.wav"))
    r = save(real_client, d["draft_id"], name="", category="nope", tags=["Bad Tag!"],
             origin={"kind": "free-library", "licence": "cc-by", "source_name": "Freesound"})
    assert r.status_code == 400
    fields = {e["field"] for e in r.json()["errors"]}
    assert {"name", "category", "tags", "origin.author", "origin.url"} <= fields
    r = save(real_client, d["draft_id"], origin={"kind": "copied", "copied_from": "Instagram reel @x",
                                                 "rights": {"override": True, "note": ""}})
    assert r.status_code == 400 and r.json()["errors"][0]["field"] == "origin.rights.note"
    r = save(real_client, d["draft_id"], name="Fahh", category="meme",
             origin={"kind": "copied", "copied_from": "Instagram reel @x"}, ai_catalog=True)
    assert r.status_code == 201
    s = r.json()["sound"]
    assert s["bake"] == "never" and s["ai_catalog"] is False and s["has_voice"] is True


def test_free_library_credit(real_client, tmp_path):
    d = upload(real_client, tone_wav(tmp_path / "door.wav"))
    r = save(real_client, d["draft_id"], name="Door creak", category="horror",
             origin={"kind": "free-library", "source_name": "Freesound", "licence": "cc-by", "author": "ann",
                     "url": "https://freesound.org/s/1/"})
    s = r.json()["sound"]
    assert s["credit_required"] and s["origin"]["credit"].startswith('"Door creak" by ann')


def test_duplicates(lib, tmp_path):
    d = upload(lib, tone_wav(tmp_path / "again.wav", noise=0.002))
    assert d["duplicate_of"] == {"id": "chappal-hit", "name": "Chappal hit"}
    r = save(lib, d["draft_id"])
    assert r.status_code == 409 and r.json()["duplicate_of"]["id"] == "chappal-hit"
    r = save(lib, d["draft_id"], allow_duplicate=True)
    assert r.status_code == 201 and r.json()["sound"]["id"] == "chappal-hit-2"


def test_list_filters_facets_and_builtins(lib, tmp_path):
    d = upload(lib, tone_wav(tmp_path / "whoosh_fast.wav", freq=900))
    save(lib, d["draft_id"], name="Fast whoosh", category="whoosh", tags=["fast"], description="air")
    r = lib.get("/api/sounds?origin=own").json()
    assert r["total"] == 2 and [s["id"] for s in r["sounds"]] == ["fast-whoosh", "chappal-hit"]
    assert r["facets"]["categories"] == {"whoosh": 1, "hit": 1} and r["facets"]["tags"]["chappal"] == 1
    assert lib.get("/api/sounds?q=slipper").json()["sounds"][0]["id"] == "chappal-hit"
    assert lib.get("/api/sounds?category=whoosh&origin=own").json()["total"] == 1
    assert lib.get("/api/sounds?tag=fast").json()["total"] == 1
    allr = lib.get("/api/sounds?limit=100").json()
    assert allr["total"] > 50 and allr["sounds"][0]["builtin"] is False
    b = lib.get("/api/sounds?origin=builtin&q=boing").json()["sounds"]
    assert b and all(s["builtin"] for s in b)
    assert lib.get("/api/sounds?category=nope").status_code == 400
    a = lib.get("/api/sounds/builtin.comedy.boing/audio")
    assert a.status_code == 200 and a.content[:4] == b"RIFF"
    assert len(list((lib.root / "jobs" / "sound_cache" / "builtin").glob("*.wav"))) == 1
    assert lib.get("/api/sounds/builtin.comedy.boing/peaks").json()["peaks"]
    amb = lib.get("/api/sounds/builtin.ambience.rain").json()
    assert amb["audition_only"]


def test_patch_category_reprocesses_and_builtin_is_read_only(lib):
    s0 = lib.get("/api/sounds/chappal-hit").json()
    r = lib.patch("/api/sounds/chappal-hit", json={"category": "whoosh", "name": "Slipper", "tags": ["x"]})
    assert r.status_code == 200, r.text
    s1 = r.json()
    assert s1["sha256"] != s0["sha256"] and abs(s1["lufs_m_max"] + 22) <= 0.5 and s1["id"] == "chappal-hit"
    assert s1["edit"]["fade_out_ms"] == 30                 # the new category's default fade
    r = lib.patch("/api/sounds/chappal-hit", json={"origin": {"kind": "copied", "copied_from": "a film"}})
    assert r.json()["bake"] == "never" and r.json()["ai_catalog"] is False
    r = lib.patch("/api/sounds/chappal-hit", json={"origin": {"kind": "copied", "copied_from": "a film",
                                                              "rights": {"override": True,
                                                                         "note": "Bought on a stock site"}}})
    assert r.json()["bake"] == "yes" and r.json()["origin"]["rights"]["date"]
    assert lib.patch("/api/sounds/builtin.comedy.boing", json={"name": "x"}).status_code == 400
    assert lib.patch("/api/sounds/nope-nope", json={"name": "x"}).status_code == 404
    assert lib.patch("/api/sounds/chappal-hit", json={"gain_db": 40}).status_code == 400


def test_reedit_keeps_the_id(lib):
    r = lib.post("/api/sounds/chappal-hit/reedit")
    assert r.status_code == 200
    dr = r.json()["draft"]
    assert dr["replace"] == "chappal-hit" and dr["sound"]["name"] == "Chappal hit"
    sha0 = lib.get("/api/sounds/chappal-hit").json()["sha256"]
    r = save(lib, dr["draft_id"], replace="chappal-hit", edit={"start": 0.1, "end": 0.5, "gain_db": -6})
    assert r.status_code == 201, r.text
    s = r.json()["sound"]
    assert s["id"] == "chappal-hit" and s["sha256"] != sha0 and s["origin"]["how"] == "upload"
    assert lib.get("/api/sounds?origin=own").json()["total"] == 1
    dr2 = lib.post("/api/sounds/chappal-hit/reedit").json()["draft"]
    assert save(lib, dr2["draft_id"], replace="other-id").status_code == 400


def test_shot_sfx_edits_usage_delete_restore(lib):
    c = lib
    r = c.post("/api/episodes/snd_ep/shots/s02/sfx", json={"sound": "chappal-hit", "at": 0.4, "gain_db": -3})
    assert r.status_code == 200, r.text
    rows = r.json()["sfx"]
    assert rows[0]["name"] == "boing" and rows[1]["sound"] == "chappal-hit" and rows[1]["gain_db"] == -3
    raw = yaml.safe_load((c.root / "episodes" / "snd_ep.yaml").read_text())
    assert raw["shots"][1]["sfx"] == [{"name": "boing", "at": 0}, {"sound": "chappal-hit", "at": 0.4, "gain_db": -3.0}]
    assert raw["shots"][0]["dialogue"] == EP["shots"][0]["dialogue"]              # other keys untouched
    # a built-in of the reel's own genre is written as name:, another genre's as sound:
    c.post("/api/episodes/snd_ep/shots/s02/sfx", json={"sound": "builtin.comedy.pop", "at": 1})
    c.post("/api/episodes/snd_ep/shots/s02/sfx", json={"sound": "builtin.horror.sting", "at": 1})
    raw = yaml.safe_load((c.root / "episodes" / "snd_ep.yaml").read_text())
    assert raw["shots"][1]["sfx"][2] == {"name": "pop", "at": 1.0}
    assert raw["shots"][1]["sfx"][3] == {"sound": "builtin.horror.sting", "at": 1.0}
    g = c.get("/api/episodes/snd_ep/sfx").json()
    s2 = next(s for s in g["shots"] if s["id"] == "s02")
    assert [x["kind"] for x in s2["sfx"]] == ["name", "sound", "name", "sound"] and s2["sfx"][1]["playable_url"]
    assert c.get("/api/episodes/snd_ep").json()["errors"] == []
    # expect guards
    assert c.patch("/api/episodes/snd_ep/shots/s02/sfx/1", json={"expect": {"sound": "other"}, "at": 2}).status_code \
        == 409
    r = c.patch("/api/episodes/snd_ep/shots/s02/sfx/1", json={"expect": {"sound": "chappal-hit"}, "at": 2,
                                                              "gain_db": 0})
    assert r.status_code == 200 and r.json()["sfx"][1]["at"] == 2 and r.json()["sfx"][1]["gain_db"] is None
    assert c.post("/api/episodes/snd_ep/shots/nope/sfx", json={"sound": "chappal-hit"}).status_code == 404
    assert c.post("/api/episodes/snd_ep/shots/s02/sfx", json={"sound": "chappal-hit", "at": 99}).status_code == 400
    # usage + delete
    u = c.get("/api/sounds/chappal-hit/usage").json()["used_in"]
    assert u == [{"ep": "snd_ep", "title": "Sound test", "shots": ["s02"], "shot_n": [2]}]
    assert c.get("/api/sounds?origin=own").json()["sounds"][0]["used"] == 1
    r = c.delete("/api/sounds/chappal-hit")
    assert r.status_code == 409 and r.json()["used_in"][0]["ep"] == "snd_ep"
    r = c.delete("/api/sounds/chappal-hit?force=true")
    assert r.status_code == 200 and not (c.root / "sounds" / "files" / "chappal-hit.wav").exists()
    r = c.get("/api/episodes/snd_ep")             # the reel now names a missing sound: a validation error
    assert r.status_code == 400 and "chappal-hit" in r.json()["detail"] and "My sounds" in r.json()["detail"]
    r = c.post("/api/sounds/chappal-hit/restore")
    assert r.status_code == 200 and (c.root / "sounds" / "files" / "chappal-hit.wav").exists()
    assert c.get("/api/episodes/snd_ep").json()["errors"] == []
    assert c.post("/api/sounds/chappal-hit/restore").status_code in (404, 409)
    # remove with expect
    assert c.delete("/api/episodes/snd_ep/shots/s02/sfx/1?expect_sound=wrong").status_code == 409
    r = c.delete("/api/episodes/snd_ep/shots/s02/sfx/1?expect_sound=chappal-hit")
    assert r.status_code == 200 and all(x["sound"] != "chappal-hit" for x in r.json()["sfx"])
    r = c.delete("/api/sounds/chappal-hit")
    assert r.status_code == 200 and list((c.root / "sounds" / "trash").iterdir())


def test_drafts_expire_and_list(real_client, tmp_path, monkeypatch):
    d = upload(real_client, tone_wav(tmp_path / "x.wav"))
    assert [x["draft_id"] for x in real_client.get("/api/sounds/drafts").json()["drafts"]] == [d["draft_id"]]
    meta = real_client.root / "jobs" / "sound_drafts" / d["draft_id"] / "meta.json"
    old = time.time() - config.SOUND_DRAFT_TTL_S - 10
    os.utime(meta, (old, old))
    assert real_client.get("/api/sounds/drafts").json()["drafts"] == []
    assert real_client.get("/api/sounds/drafts/../../etc").status_code == 404
    assert real_client.get("/api/sounds/drafts/zzzz/audio").status_code == 404


def test_cleanup_unavailable_then_runs_on_the_gpu_queue(real_client, tmp_path, monkeypatch):
    from app.api import pipeline, tasks
    d = upload(real_client, tone_wav(tmp_path / "speech.wav"))
    r = real_client.post(f"/api/sounds/drafts/{d['draft_id']}/cleanup", json={"mode": "speech"})
    assert r.status_code == 409 and "voice cleaner" in r.json()["detail"]
    monkeypatch.setattr(pipeline, "dfn_available", lambda: True)
    fake = tmp_path / "fake_clean.py"
    fake.write_text("import json,sys,shutil\nit=json.load(open(sys.argv[1]))[0]\n"
                    "assert it['cfg']['engine']=='dfn' and it['cfg']['sample_rate']==48000\n"
                    "shutil.copy(it['src'], it['dest'])\nprint('OK sound', flush=True)\n")
    lock = tmp_path / "lock.py"
    lock.write_text("import subprocess,sys\nopen(sys.argv[1],'w').write('locked')\n"
                    "sys.exit(subprocess.call(sys.argv[2:]))\n")
    marker = tmp_path / "lock_used"
    monkeypatch.setattr(config, "GPU_LOCK_CMD", [sys.executable, str(lock), str(marker)])
    monkeypatch.setattr(tasks, "clean_command", lambda f: [sys.executable, str(fake), str(f)])
    r = real_client.post(f"/api/sounds/drafts/{d['draft_id']}/cleanup", json={"mode": "speech"})
    assert r.status_code == 200 and r.json()["job"]["queue"] == "gpu"
    jid = r.json()["job"]["id"]
    end = time.time() + 20
    while time.time() < end:
        j = real_client.get(f"/api/jobs/{jid}").json()
        if j["status"] in ("done", "failed"):
            break
        time.sleep(0.05)
    assert j["status"] == "done", j
    assert marker.read_text() == "locked"
    assert real_client.get(f"/api/sounds/drafts/{d['draft_id']}").json()["has_cleaned"]
    p = real_client.post(f"/api/sounds/drafts/{d['draft_id']}/preview",
                         json={"category": "human", "edit": {"use_cleaned": True}})
    assert p.status_code == 200


def test_cues_endpoint_reads_the_render_outputs(lib):
    root = lib.root
    v = root / "videos" / "snd_ep"
    v.mkdir(parents=True)
    assert lib.get("/api/episodes/snd_ep/cues").status_code == 404
    (v / "uncensored.mp4").write_bytes(b"x")
    (v / "uncensored.cues.txt").write_text("Sounds to add in the app: snd_ep\n")
    (v / "uncensored.sound.json").write_text(json.dumps({"cues": [{"t0": 1.0, "sound": "x"}], "credits": ["c"]}))
    r = lib.get("/api/episodes/snd_ep/cues").json()
    assert r["cues"][0]["sound"] == "x" and r["credits"] == ["c"] and r["cues_text"].startswith("Sounds to add")
