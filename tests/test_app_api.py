import io
import os
import sys
import time

import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import client, data_root, have_ffmpeg, make_zip, write_wav  # noqa: E402,F401

needs_ffmpeg = pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg missing")


def wav_bytes(tmp, name="x.wav", **kw):
    return write_wav(tmp / name, **kw).read_bytes()


def wait_job(c, jid, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        d = c.get(f"/api/jobs/{jid}").json()
        if d["status"] in ("done", "failed", "cancelled"):
            return d
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_health_options_setup(client):
    assert client.get("/api/health").json()["ok"]
    assert "shot_types" in client.get("/api/options").json()
    st = client.get("/api/setup/status").json()
    keys = {i["key"] for i in st["items"]}
    assert {"ffmpeg", "svara-env", "seed-vc-models", "engine", "voice:bunty"} <= keys
    assert client.post("/api/setup/fix/nope").status_code == 404


def test_engine_missing_gives_friendly_503(client, monkeypatch):
    import sys as _s
    for k in list(_s.modules):
        if k == "engine" or k.startswith("engine."):
            monkeypatch.setitem(_s.modules, k, None)  # import -> ImportError
    r = client.get("/api/options")
    assert r.status_code == 503 and "engine could not be loaded" in r.json()["detail"]
    assert client.get("/api/health").status_code == 200


def test_episode_crud_duplicate_export(client):
    eps = client.get("/api/episodes").json()
    assert eps[0]["id"] == "ep1" and eps[0]["lines"] == 2
    r = client.post("/api/episodes", json={"title": "Horror One", "genre": "horror", "language": "hindi"})
    assert r.status_code == 200 and r.json()["id"] == "horror_one"
    assert client.post("/api/episodes", json={"title": "Horror One"}).status_code == 409
    assert client.post("/api/episodes", json={"id": "../x", "title": "x"}).status_code == 400
    ep = client.get("/api/episodes/ep1").json()
    assert ep["line_ids"] == ["01_bunty", "02_pappu"] and ep["errors"] == []
    data = ep["episode"]
    data["shots"][1]["dialogue"] = "Chill kar."
    r = client.put("/api/episodes/ep1", json=data)
    assert r.status_code == 200 and r.json()["episode"]["shots"][1]["dialogue"] == "Chill kar."
    bad = dict(data, shots=data["shots"] + [data["shots"][0]])
    assert client.put("/api/episodes/ep1", json=bad).status_code == 400  # duplicate ids
    assert client.post("/api/episodes/ep1/duplicate", json={"new_id": "ep2"}).json()["id"] == "ep2"
    y = client.get("/api/episodes/ep2/export?fmt=yaml")
    assert yaml.safe_load(y.text)["id"] == "ep2"
    assert client.get("/api/episodes/ep2/export?fmt=json").json()["id"] == "ep2"
    assert client.delete("/api/episodes/ep2").status_code == 200
    assert client.get("/api/episodes/ep2").status_code == 404
    assert client.get("/api/episodes/..%2Fetc").status_code in (400, 404)


def test_save_returns_validation_warnings(client):
    data = client.get("/api/episodes/ep1").json()["episode"]
    data["shots"][0]["speaker"] = "ghost"
    r = client.put("/api/episodes/ep1", json=data).json()
    assert any("ghost" in w for w in r["warnings"])


def test_reorder_and_renumber_renames_audio(client, tmp_path):
    root = client.root
    write_wav(root / "raw" / "ep1" / "01_bunty.wav", freq=100)
    write_wav(root / "raw" / "ep1" / "02_pappu.wav", freq=200)
    r = client.post("/api/episodes/ep1/reorder", json={"order": ["02_pappu", "01_bunty", "03_silent"],
                                                       "renumber_ids": True}).json()
    assert r["renamed"] == {"02_pappu": "01_pappu", "01_bunty": "02_bunty"}
    assert sorted(p.name for p in (root / "raw" / "ep1").iterdir()) == ["01_pappu.wav", "02_bunty.wav"]
    assert client.post("/api/episodes/ep1/reorder", json={"order": ["x"]}).status_code == 400


def test_import_script_yaml_txt_and_errors(client):
    y = yaml.safe_dump({"id": "imp1", "title": "I", "genre": "comedy", "characters": ["bunty"],
                        "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "hi"}]})
    r = client.post("/api/episodes/import", files={"file": ("imp1.yaml", y)})
    assert r.status_code == 200 and r.json()["id"] == "imp1"
    r = client.post("/api/episodes/import", files={"file": ("imp1.yaml", y)})
    assert r.status_code == 422 and "already exists" in r.json()["errors"][0]
    txt = "01_bunty|Bhenchod, delete kar usko!|Panicked\n02_pappu|Arre chill.|Lazy\n"
    r = client.post("/api/episodes/import", files={"file": ("part1.txt", txt)}, data={"new_id": "oldtxt"})
    assert r.status_code == 200, r.text
    assert client.get("/api/episodes/oldtxt").json()["line_ids"] == ["01_bunty", "02_pappu"]
    r = client.post("/api/episodes/import", files={"file": ("x.yaml", "genre: [unclosed")})
    assert r.status_code == 422 and "YAML" in r.json()["errors"][0]
    r = client.post("/api/episodes/import", files={"file": ("x.yaml", yaml.safe_dump(
        {"id": "bad", "genre": "nope", "shots": [{"id": "1_x", "speaker": "zed"}]}))})
    errs = r.json()["errors"]
    assert r.status_code == 422 and any("genre" in e for e in errs) and any("zed" in e for e in errs)
    assert client.post("/api/episodes/import", files={"file": ("x.exe", "MZ")}).status_code == 400


@needs_ffmpeg
def test_recording_upload_by_line_id_quality_and_delete(client, tmp_path):
    r = client.post("/api/episodes/ep1/recordings/01_bunty", files={"file": ("take.wav", wav_bytes(tmp_path))})
    assert r.status_code == 200 and r.json()["warnings"] == []
    import soundfile as sf
    info = sf.info(client.root / "raw" / "ep1" / "01_bunty.wav")
    assert (info.samplerate, info.channels) == (44100, 1)
    r = client.post("/api/episodes/ep1/recordings/02_pappu",
                    files={"file": ("q.wav", wav_bytes(tmp_path, "q.wav", amp=0.001))})
    assert r.json()["warnings"] == ["silent"] and r.json()["messages"]
    rec = client.get("/api/episodes/ep1/recordings").json()
    assert rec["missing"] == [] and rec["warnings"] == {"02_pappu": ["silent"]}
    # not a spoken line / bad ids / wrong type
    assert client.post("/api/episodes/ep1/recordings/03_silent",
                       files={"file": ("a.wav", wav_bytes(tmp_path))}).status_code == 404
    assert client.post("/api/episodes/ep1/recordings/..%2F01_bunty",
                       files={"file": ("a.wav", b"x")}).status_code in (400, 404)
    assert client.post("/api/episodes/ep1/recordings/01_bunty",
                       files={"file": ("a.exe", b"x")}).status_code == 400
    assert client.get("/api/episodes/ep1/audio/raw/01_bunty").status_code == 200
    assert client.delete("/api/episodes/ep1/recordings/01_bunty").json()["removed"]
    assert client.get("/api/episodes/ep1/recordings").json()["missing"] == ["01_bunty"]


def test_upload_size_limit(client, monkeypatch):
    from app.api import config
    monkeypatch.setattr(config, "MAX_AUDIO_UPLOAD", 1000)
    r = client.post("/api/episodes/ep1/recordings/01_bunty", files={"file": ("a.wav", b"\0" * 5000)})
    assert r.status_code == 413
    assert not list((client.root / "jobs" / "tmp").glob("*/*"))  # temp cleaned


@needs_ffmpeg
def test_recordings_zip_named_by_line_id(client, tmp_path):
    w = wav_bytes(tmp_path)
    z = make_zip(tmp_path / "r.zip", {"takes/01_bunty.wav": w, "02.wav": w, "99_nobody.wav": w,
                                      "__MACOSX/._02.wav": b"junk"})
    r = client.post("/api/episodes/ep1/recordings-zip", files={"file": ("r.zip", z.read_bytes())}).json()
    assert sorted(s["line_id"] for s in r["saved"]) == ["01_bunty", "02_pappu"]
    assert r["unmatched"] == ["99_nobody.wav"] and r["missing"] == []
    evil = make_zip(tmp_path / "e.zip", {"../../01_bunty.wav": w})
    assert client.post("/api/episodes/ep1/recordings-zip",
                       files={"file": ("e.zip", evil.read_bytes())}).status_code == 400


def test_convert_plan_skips_unchanged(client):
    root = client.root
    write_wav(root / "voices" / "bunty.wav")
    write_wav(root / "raw" / "ep1" / "01_bunty.wav")
    write_wav(root / "raw" / "ep1" / "02_pappu.wav")  # pappu has no voice
    plan = client.post("/api/episodes/ep1/convert/plan", json={}).json()
    assert plan["todo"] == ["01_bunty"] and plan["missing_voice"] == ["02_pappu (voice 'pappu')"]
    write_wav(root / "converted" / "ep1" / "01_bunty.wav")
    future = time.time() + 5
    os.utime(root / "converted" / "ep1" / "01_bunty.wav", (future, future))
    plan = client.post("/api/episodes/ep1/convert/plan", json={}).json()
    assert plan["todo"] == [] and plan["skipped"] == ["01_bunty"]
    plan = client.post("/api/episodes/ep1/convert/plan", json={"force": True}).json()
    assert plan["todo"] == ["01_bunty"]
    assert client.post("/api/episodes/ep1/convert/plan", json={"lines": ["07_x"]}).status_code == 404


def test_convert_job_with_fake_worker(client, monkeypatch, tmp_path):
    """Run the real job plumbing with a stand-in seed-vc python that speaks the worker protocol."""
    from app.api.config import settings
    root = client.root
    write_wav(root / "voices" / "bunty.wav")
    write_wav(root / "raw" / "ep1" / "01_bunty.wav")
    fake = tmp_path / "seedvc"
    (fake / ".venv" / "bin").mkdir(parents=True)
    (fake / "inference.py").write_text("")
    script = fake / ".venv" / "bin" / "python"
    script.write_text(f"""#!{sys.executable}
import json, shutil, sys
items = json.load(open(sys.argv[2]))
print("LOADING"); print("LOADED 0.1")
for i, it in enumerate(items):
    print(f"PROGRESS {{i}}/{{len(items)}} {{it['id']}}")
    shutil.copy(it["source"], it["dest"]) if __import__("os").makedirs(__import__("os").path.dirname(it["dest"]), exist_ok=True) is None else None
    print(f"OK {{it['id']}} 0.1")
print("SUMMARY ok=1 failed=0")
""")
    script.chmod(0o755)
    monkeypatch.setattr(type(settings), "seedvc_dir", property(lambda s: fake))
    monkeypatch.setattr(type(settings), "seedvc_python", property(lambda s: script))
    r = client.post("/api/episodes/ep1/convert", json={})
    assert r.status_code == 200 and r.json()["plan"]["todo"] == ["01_bunty"]
    d = wait_job(client, r.json()["job"]["id"])
    assert d["status"] == "done", d
    assert d["result"]["converted"] == ["01_bunty"]
    assert (root / "converted" / "ep1" / "01_bunty.wav").exists()
    assert "LOADED" in d["log_tail"]


def test_render_job_variants_and_missing_audio(client):
    root = client.root
    r = client.post("/api/episodes/ep1/render", json={"variants": ["clean", "uncensored"]})
    d = wait_job(client, r.json()["job"]["id"])
    assert d["status"] == "failed" and "01_bunty" in d["message"] and "Missing converted audio" in d["message"]
    for lid in ("01_bunty", "02_pappu"):
        write_wav(root / "converted" / "ep1" / f"{lid}.wav")
    # converted files with no take / voice behind them are not fresh: refused (P0-1)
    r = client.post("/api/episodes/ep1/render", json={"variants": ["clean", "uncensored"]})
    d = wait_job(client, r.json()["job"]["id"])
    assert d["status"] == "failed" and "Out of date" in d["message"], d
    # takes + voices older than the converted files: accepted once as legacy conversions
    old = time.time() - 100
    for lid, cid in (("01_bunty", "bunty"), ("02_pappu", "pappu")):
        for p in (write_wav(root / "raw" / "ep1" / f"{lid}.wav"), write_wav(root / "voices" / f"{cid}.wav")):
            os.utime(p, (old, old))
    r = client.post("/api/episodes/ep1/render", json={"variants": ["clean", "uncensored"]})
    d = wait_job(client, r.json()["job"]["id"])
    assert d["status"] == "done", d
    assert [c["censor"] for c in client.fakes["engine.render"].calls] == [True, False]
    vids = client.get("/api/episodes/ep1/videos").json()
    assert set(vids) == {"clean", "uncensored"} and vids["clean"]["file"] == "clean.mp4"
    assert (root / "videos" / "ep1" / "uncensored.mp4").exists() and (root / "videos" / "ep1" / "render.json").exists()
    # unchanged inputs: skipped
    r = client.post("/api/episodes/ep1/render", json={"variants": ["clean", "uncensored"]})
    d = wait_job(client, r.json()["job"]["id"])
    assert d["status"] == "done" and len(client.fakes["engine.render"].calls) == 2, d
    assert client.get("/api/episodes/ep1/video/clean").headers["content-type"] == "video/mp4"
    assert client.post("/api/episodes/ep1/render", json={"variants": ["bogus"]}).status_code == 400


def test_previews(client):
    r = client.post("/api/episodes/ep1/preview-shot", json={"shot_index": 0})
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG"
    assert client.post("/api/episodes/ep1/preview-shot", json={"shot_index": 9}).status_code == 400
    assert client.get("/api/characters/bunty/preview.png").content[:4] == b"\x89PNG"


def test_characters_voice_lock_and_upload(client, tmp_path):
    assert [c["id"] for c in client.get("/api/characters").json()] == ["bunty", "pappu"]
    assert client.post("/api/characters", json={"id": "meera", "name": "Meera"}).status_code == 200
    assert client.post("/api/characters", json={"id": "meera"}).status_code == 409
    assert client.post("/api/characters", json={"id": "Bad Id"}).status_code == 400
    # lock without a voice -> refused
    assert client.post("/api/characters/meera/voice/lock", json={"locked": True}).status_code == 400
    if have_ffmpeg():
        r = client.post("/api/characters/meera/voice/upload", files={"file": ("v.wav", wav_bytes(tmp_path))})
        assert r.status_code == 400  # permission not confirmed
        r = client.post("/api/characters/meera/voice/upload", files={"file": ("v.wav", wav_bytes(tmp_path))},
                        data={"permission": "true"})
        assert r.status_code == 200 and r.json()["permission_confirmed"] and r.json()["source"] == "upload"
    else:
        write_wav(client.root / "voices" / "meera.wav")
    yaml_before = (client.root / "characters" / "meera.yaml").read_bytes()
    assert client.post("/api/characters/meera/voice/lock", json={"locked": True}).json()["locked"]
    # voices/<cid>.json holds the lock; characters/*.yaml are never rewritten by voice actions (CAST_SPEC D6)
    assert (client.root / "characters" / "meera.yaml").read_bytes() == yaml_before
    r = client.post("/api/characters/meera/voice/generate", json={"speaker": "Hindi (Female)", "text": "namaste ji"})
    assert r.status_code == 409
    r = client.post("/api/characters/meera/voice/upload", files={"file": ("v.wav", b"x")}, data={"permission": "true"})
    assert r.status_code == 409
    assert client.delete("/api/characters/meera").status_code == 409  # locked
    client.post("/api/characters/meera/voice/lock", json={"locked": False})
    assert client.get("/api/characters/meera/voice").json()["locked"] is False
    assert (client.root / "characters" / "meera.yaml").read_bytes() == yaml_before
    r = client.post("/api/characters/meera/voice/generate", json={"speaker": "Klingon (Male)", "text": "hi there"})
    assert r.status_code == 400
    assert client.delete("/api/characters/bunty").status_code == 409  # used by ep1
    assert client.delete("/api/characters/meera").status_code == 200


def test_presets(client):
    assert client.get("/api/presets").json() == ["comedy", "horror"]
    assert client.get("/api/presets/comedy").json()["name"] == "comedy"
    assert client.put("/api/presets/mine", json={"name": "mine"}).status_code == 200
    assert client.get("/api/presets/mine").json()["name"] == "mine"
    assert client.get("/api/presets/nope").status_code == 404


def test_publish_kit(client):
    d = client.get("/api/episodes/ep1/publish").json()
    assert d["saved"] is False and "#comedy" in d["hashtags"] and "Test" in d["caption"]
    d = client.put("/api/episodes/ep1/publish", json={"caption": "Hello", "hashtags": "#a #b"}).json()
    assert d == {"caption": "Hello", "hashtags": "#a #b", "saved": True}
    assert (client.root / "episodes" / "ep1.publish.yaml").exists()
    assert [e["id"] for e in client.get("/api/episodes").json()] == ["ep1"]  # publish file is not an episode
    assert client.delete("/api/episodes/ep1/publish").json()["saved"] is False


def test_beep_estimate_and_save(client):
    write_wav(client.root / "raw" / "ep1" / "01_bunty.wav", seconds=2.0)
    b = client.get("/api/episodes/ep1/beep/01_bunty").json()
    assert [w["word"] for w in b["words"]] == ["Arre", "bhenchod", "delete", "kar"]
    assert b["estimated_from_audio"] and abs(b["words"][-1]["end"] - 2.0) < 0.05
    r = client.put("/api/episodes/ep1/beep/01_bunty", json={"beep": [{"word": "bhenchod"}, {"start": 0.1, "end": 0.4}]})
    assert r.status_code == 200
    shot = client.get("/api/episodes/ep1").json()["episode"]["shots"][0]
    assert shot["beep"] == [{"word": "bhenchod"}, {"start": 0.1, "end": 0.4}]
    assert client.put("/api/episodes/ep1/beep/01_bunty", json={"beep": [{"start": 2, "end": 1}]}).status_code == 400
    client.put("/api/episodes/ep1/beep/01_bunty", json={"beep": []})
    assert "beep" not in client.get("/api/episodes/ep1").json()["episode"]["shots"][0]


def test_jobs_endpoints(client):
    assert client.get("/api/jobs").json() == []
    assert client.get("/api/jobs/nope").status_code == 404
    assert client.post("/api/jobs/nope/cancel").status_code == 404


def test_lock_from_character_yaml_is_respected(client):
    client.fakes["engine.characters"].save_character(
        {"id": "dadi", "name": "Dadi", "voice": {"speaker": "Hindi (Female)", "text": "beta", "locked": True}})
    v = client.get("/api/characters/dadi/voice").json()
    assert v["locked"] and v["speaker"] == "Hindi (Female)" and v["text"] == "beta"
    r = client.post("/api/characters/dadi/voice/generate", json={"speaker": "Hindi (Female)", "text": "namaste"})
    assert r.status_code == 409


def test_engine_character_and_preset_io_use_the_data_root(tmp_path, monkeypatch):
    """REEL_STUDIO_ROOT: characters / presets are read and written there, never in the checkout (real engine)."""
    import shutil

    from app.api import store
    from app.api.config import PROJECT_DIR, settings
    (tmp_path / "characters").mkdir()
    (tmp_path / "presets").mkdir()
    shutil.copy(PROJECT_DIR / "characters" / "bunty.yaml", tmp_path / "characters")
    shutil.copy(PROJECT_DIR / "presets" / "comedy.yaml", tmp_path / "presets")
    monkeypatch.setattr(settings, "root", tmp_path)
    before = (PROJECT_DIR / "characters" / "bunty.yaml").read_bytes()
    c = store.load_character("bunty")
    c["name"] = "Bunty Temp"
    store.save_character(c)
    assert store.load_character("bunty")["name"] == "Bunty Temp"
    assert store.list_characters() == ["bunty"]
    assert (PROJECT_DIR / "characters" / "bunty.yaml").read_bytes() == before
    from app.api import engine_bridge as eng
    assert eng.rooted("presets", "list_presets")() == ["comedy"]
