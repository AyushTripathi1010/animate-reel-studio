"""Voice-conversion engine registry, convert grouping per engine, and per-style reference voices."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import (ROOT, client, data_root, fake_workers, have_ffmpeg, lock_voices,  # noqa: E402,F401
                          record, wait_idle, write_wav)

from app.api import vc_engines  # noqa: E402
from app.api.config import settings  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg missing")


@pytest.fixture
def fake_seedvc(tmp_path, monkeypatch):
    d = tmp_path / "seedvc"
    (d / ".venv" / "bin").mkdir(parents=True)
    (d / ".venv" / "bin" / "python").write_text("")
    (d / "inference.py").write_text("")
    ck = tmp_path / "indic"
    monkeypatch.setattr(type(settings), "seedvc_dir", property(lambda s: d))
    monkeypatch.setattr(type(settings), "seedvc_python", property(lambda s: d / ".venv" / "bin" / "python"))
    monkeypatch.setattr(type(settings), "indic_ckpt_dir", property(lambda s: ck))
    return d, ck


def test_registry_installed_flags(fake_seedvc):
    d, ck = fake_seedvc
    flags = {e["id"]: e["installed"] for e in vc_engines.listing()}
    assert flags == {"seedvc_v1": True, "seedvc_v1_indic": False, "seedvc_v2": False}
    assert [e["id"] for e in vc_engines.listing() if e["default"]] == ["seedvc_v1"]
    (d / "inference_v2.py").write_text("")
    ck.mkdir()
    (ck / "Indic.pth").write_text("")
    assert not vc_engines.installed("seedvc_v1_indic")      # needs the config too
    (ck / "config.yml").write_text("")
    assert vc_engines.installed("seedvc_v1_indic") and vc_engines.installed("seedvc_v2")
    assert not vc_engines.installed("nope")
    (d / "inference.py").unlink()
    assert not any(vc_engines.installed(n) for n in vc_engines.names())


def test_commands_per_engine(fake_seedvc, tmp_path):
    d, ck = fake_seedvc
    ck.mkdir()
    (ck / "a.pth").write_text("")
    (ck / "a.yml").write_text("")
    f = tmp_path / "items.json"
    cmd, cwd, env = vc_engines.command("seedvc_v1", f, {"steps": 25})
    s = list(map(str, cmd))
    assert cwd == d and env["PYTORCH_ENABLE_MPS_FALLBACK"] == "1"
    assert s[1].endswith("workers/convert_batch.py") and s[2] == str(f)
    assert s[s.index("--diffusion-steps") + 1] == "25" and "--inference-cfg-rate" in s and "--checkpoint" not in s
    s = list(map(str, vc_engines.command("seedvc_v1_indic", f, {})[0]))
    assert s[s.index("--checkpoint") + 1] == str(ck / "a.pth") and s[s.index("--config") + 1] == str(ck / "a.yml")
    s = list(map(str, vc_engines.command("seedvc_v2", f, {"cfg": 0.5})[0]))
    assert s[s.index("--model") + 1] == "v2" and s[s.index("--similarity-cfg-rate") + 1] == "0.5"
    assert "--compile" not in s


def test_opts_are_clamped_and_hashed():
    assert vc_engines.clean_opts({"steps": 1000, "cfg": -3, "junk": 1}) == {"steps": 100, "cfg": 0.0}
    h = vc_engines.opts_hash
    assert h("seedvc_v1", {}) == h("seedvc_v1", {"steps": 30, "cfg": 0.7})
    assert h("seedvc_v1", {}) != h("seedvc_v2", {}) != h("seedvc_v1", {"steps": 10})


def test_convert_batch_argument_checks(tmp_path):
    items = tmp_path / "i.json"
    items.write_text("[]")
    w = str(ROOT / "workers" / "convert_batch.py")
    r = subprocess.run([sys.executable, w, str(items)], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 2 and "cwd = seed-vc" in r.stdout
    (tmp_path / "inference.py").write_text("")
    r = subprocess.run([sys.executable, w, str(items), "--checkpoint", "x.pth"], cwd=tmp_path,
                       capture_output=True, text=True)
    assert r.returncode == 2 and "go together" in r.stdout
    r = subprocess.run([sys.executable, w, str(items), "--model", "v2"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 2 and "inference_v2.py" in r.stdout


def test_engine_endpoint(client, fake_workers):
    c = client
    assert c.put("/api/characters/bunty/voice/engine", json={"engine": "bogus"}).status_code == 400
    r = c.put("/api/characters/bunty/voice/engine", json={"engine": "seedvc_v1_indic"})
    assert r.status_code == 400 and "not installed" in r.json()["detail"]
    r = c.put("/api/characters/bunty/voice/engine", json={"engine": "seedvc_v2", "opts": {"steps": "x"}})
    assert r.status_code == 400
    r = c.put("/api/characters/bunty/voice/engine", json={"engine": "seedvc_v2", "opts": {"steps": 12}})
    assert r.status_code == 200 and r.json()["engine_opts"] == {"steps": 12, "cfg": 0.7}
    meta = json.loads((c.root / "voices" / "bunty.json").read_text())
    assert meta["engine"] == "seedvc_v2"
    assert "engine" not in (c.root / "characters" / "bunty.yaml").read_text().split("voice")[0]
    assert {e["id"] for e in c.get("/api/vc/engines").json()} == set(vc_engines.names())
    lock_voices(c, "bunty")
    assert c.put("/api/characters/bunty/voice/engine", json={"engine": "seedvc_v1"}).status_code == 409


def test_convert_job_groups_by_engine_with_per_item_target(client, fake_workers):
    c, fw = client, fake_workers
    write_wav(c.root / "voices" / "bunty.wav")
    write_wav(c.root / "voices" / "pappu.wav")
    write_wav(c.root / "voices" / "pappu__loud.wav", freq=500)
    import yaml
    ep = yaml.safe_load((c.root / "episodes" / "ep1.yaml").read_text())
    ep["shots"][1]["direction"] = "shouting"
    (c.root / "episodes" / "ep1.yaml").write_text(yaml.safe_dump(ep))
    c.put("/api/characters/pappu/voice/engine", json={"engine": "seedvc_v2"})
    record(c.root, "01_bunty")
    record(c.root, "02_pappu")
    r = c.post("/api/episodes/ep1/convert", json={})
    assert r.status_code == 200
    d = c.get(f"/api/jobs/{r.json()['job']['id']}").json()
    wait_idle()
    d = c.get(f"/api/jobs/{d['id']}").json()
    assert d["status"] == "done" and sorted(d["result"]["converted"]) == ["01_bunty", "02_pappu"], d
    calls = fw.calls("convert")
    assert len(calls) == 2
    by = {cl["items"][0]["id"]: cl for cl in calls}
    assert "--model" not in by["01_bunty"]["argv"] and "v2" in by["02_pappu"]["argv"]
    assert by["02_pappu"]["items"][0]["target"].endswith("pappu__loud.wav")
    assert by["01_bunty"]["items"][0]["target"].endswith("bunty.wav")
    rec = json.loads((c.root / "converted" / "ep1" / "02_pappu.json").read_text())
    assert rec["engine"] == "seedvc_v2" and rec["voice_style"] == "loud" and rec["src_kind"] == "raw"


def test_convert_job_refuses_uninstalled_engine(client, fake_workers):
    c = client
    write_wav(c.root / "voices" / "bunty.wav")
    record(c.root, "01_bunty")
    (fake_workers.seedvc / "inference_v2.py").write_text("")
    c.put("/api/characters/bunty/voice/engine", json={"engine": "seedvc_v2"})
    (fake_workers.seedvc / "inference_v2.py").unlink()
    r = c.post("/api/episodes/ep1/convert", json={})
    wait_idle()
    d = c.get(f"/api/jobs/{r.json()['job']['id']}").json()
    assert d["status"] == "failed" and "Seed-VC v2 is not installed" in d["message"]


# ------------------------------------------------------------------ per-style voices
@needs_ffmpeg
def test_style_voice_upload_get_delete_and_lock(client, tmp_path):
    c = client
    wav = write_wav(tmp_path / "v.wav").read_bytes()
    r = c.post("/api/characters/bunty/voice/upload?style=whisper", files={"file": ("v.wav", wav)},
               data={"permission": "true"})
    assert r.status_code == 200 and r.json()["style"] == "whisper"
    assert (c.root / "voices" / "bunty__whisper.wav").exists() and not (c.root / "voices" / "bunty.wav").exists()
    assert c.get("/api/characters/bunty/voice.wav?style=whisper").status_code == 200
    assert c.get("/api/characters/bunty/voice.wav").status_code == 404
    assert c.get("/api/characters/bunty/voice.wav?style=bogus").status_code == 400
    meta = c.get("/api/characters/bunty/voice").json()
    assert meta["styles"]["whisper"]["exists"] and meta["styles"]["whisper"]["source"] == "upload"
    assert not meta["exists"]                                     # the normal voice is still missing
    assert c.post("/api/characters/bunty/voice/lock", json={"locked": True}).status_code == 400
    c.post("/api/characters/bunty/voice/upload", files={"file": ("v.wav", wav)}, data={"permission": "true"})
    assert c.post("/api/characters/bunty/voice/lock", json={"locked": True}).status_code == 200
    for style in ("whisper", "loud", "normal"):                   # the lock covers every style
        r = c.post(f"/api/characters/bunty/voice/upload?style={style}", files={"file": ("v.wav", wav)},
                   data={"permission": "true"})
        assert r.status_code == 409
    assert c.post("/api/characters/bunty/voice/whisperize").status_code == 409
    assert c.delete("/api/characters/bunty/voice?style=whisper").status_code == 409
    c.post("/api/characters/bunty/voice/lock", json={"locked": False})
    assert c.delete("/api/characters/bunty/voice?style=normal").status_code == 400
    assert c.delete("/api/characters/bunty/voice?style=whisper").status_code == 200
    assert not (c.root / "voices" / "bunty__whisper.wav").exists()
    assert list((c.root / "voices" / ".backup").glob("bunty__whisper_*.wav"))


def test_style_voice_generate_with_fake_svara(client, tmp_path, monkeypatch):
    c = client
    py = tmp_path / "svara_python"
    py.write_text(f"""#!{sys.executable}
import sys, wave
out = sys.argv[sys.argv.index("--out") + 1]
print("PROGRESS 0.5 generating", flush=True)
with wave.open(out, "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(b"\\x10\\x00" * 24000)
print("DONE " + out, flush=True)
""")
    py.chmod(0o755)
    monkeypatch.setattr(type(settings), "svara_python", property(lambda s: py))
    r = c.post("/api/characters/pappu/voice/generate",
               json={"speaker": "Hindi (Male)", "text": "dheere se bolo", "style": "whisper"})
    assert r.status_code == 200 and r.json()["params"]["style"] == "whisper"
    assert c.post("/api/characters/pappu/voice/generate",
                  json={"speaker": "Hindi (Male)", "text": "x y", "style": "whisper"}).status_code == 409
    wait_idle()
    assert (c.root / "voices" / "pappu__whisper.wav").exists() and not (c.root / "voices" / "pappu.wav").exists()
    st = c.get("/api/characters/pappu/voice").json()["styles"]["whisper"]
    assert st["source"] == "svara" and st["speaker"] == "Hindi (Male)"
    assert c.post("/api/characters/pappu/voice/generate",
                  json={"speaker": "Hindi (Male)", "text": "abc", "style": "shout"}).status_code == 422
    assert c.post("/api/characters/pappu/voice/whisperize").status_code == 400   # no normal voice yet


@pytest.mark.skipif(not (ROOT / "seed-vc" / ".venv" / "bin" / "python").exists(), reason="seed-vc venv missing")
def test_whisperize_endpoint_real_worker(client):
    c = client
    write_wav(c.root / "voices" / "bunty.wav", seconds=1.0, freq=150)
    r = c.post("/api/characters/bunty/voice/whisperize")
    assert r.status_code == 200 and r.json()["queue"] == "audio"
    wait_idle(timeout=120)
    d = c.get(f"/api/jobs/{r.json()['id']}").json()
    assert d["status"] == "done", d.get("log_tail")
    assert (c.root / "voices" / "bunty__whisper.wav").exists()
    assert c.get("/api/characters/bunty/voice").json()["styles"]["whisper"]["source"] == "whisperize"
