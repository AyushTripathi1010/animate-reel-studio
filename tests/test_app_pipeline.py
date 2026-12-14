"""Freshness records, card states and next_step() (docs/STUDIO_SPEC.md 4.1-4.2, 9)."""
import os
import sys
import time
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import (client, data_root, fake_workers, lock_voices, make_fresh, record,  # noqa: E402,F401
                          render_now, write_wav)

from app.api import pipeline, records, store  # noqa: E402

LIDS = ["01_bunty", "02_pappu"]


def P(c, ep="ep1"):
    r = c.get(f"/api/episodes/{ep}/pipeline")
    assert r.status_code == 200, r.text
    p = r.json()
    states = {k: v["state"] for k, v in p["sections"].items()}
    # exactly one next: a single known section, and it is the first actionable (else first busy) card
    nxt = p["next"]["section"]
    assert nxt in p["order"]
    action = [n for n in p["order"] if states[n] in pipeline.ACTION_STATES]
    busy = [n for n in p["order"] if states[n] in pipeline.BUSY_STATES]
    assert nxt == (action[0] if action else busy[0] if busy else "publish")
    assert p["next"]["text"]
    return p, states


def all_fresh_and_rendered(c):
    record(c.root, "01_bunty")
    record(c.root, "02_pappu")
    lock_voices(c, "bunty", "pappu")
    make_fresh("ep1")
    d = render_now("ep1", ["uncensored"])
    assert d["status"] == "done", d


# ------------------------------------------------------------------ pure next_step table
def _P(**states):
    S = {n: {"state": "locked"} for n in pipeline.ORDER}
    for k, v in states.items():
        S[k] = {"state": v}
    S["setup"] = S["setup"] if "setup" in states else {"state": "done"}
    return {"sections": S}


@pytest.mark.parametrize("states,expect", [
    (dict(episode="ready"), "episode"),
    (dict(setup="error", episode="ready"), "setup"),
    (dict(episode="done", cast="ready"), "cast"),
    (dict(episode="done", cast="done", record="ready", process="running"), "record"),
    (dict(episode="done", cast="done", record="done", process="running"), "process"),
    (dict(episode="done", cast="done", record="done", process="waiting"), "process"),
    (dict(episode="done", cast="done", record="done", process="done", render="running"), "render"),
    (dict(episode="done", cast="done", record="done", process="error", render="locked"), "process"),
    (dict(episode="done", cast="done", record="done", process="done", render="stale"), "render"),
    (dict(episode="done", cast="done", record="done", process="paused"), "process"),
    (dict(episode="done", cast="done", record="done", process="done", render="done", publish="ready"), "publish"),
    (dict(episode="error"), "episode"),
])
def test_next_step_table(states, expect):
    n = pipeline.next_step(_P(**states))
    assert n["section"] == expect and n["text"]


# ------------------------------------------------------------------ scenarios through the API
def test_no_episode(client, fake_workers):
    p = client.get("/api/pipeline").json()
    assert p["episode"] is None and p["next"]["section"] == "episode" and p["next"]["text"] == "New reel"
    assert p["autopilot"]["allowed"] is False


def test_setup_broken(client, monkeypatch):
    monkeypatch.setattr(pipeline, "setup_state", lambda: {"ready": False, "items": [
        {"key": "ffmpeg", "label": "ffmpeg", "ok": False, "fix": "brew", "group": "tools"}]})
    p, s = P(client)
    assert s["setup"] == "error" and p["next"]["section"] == "setup" and "ffmpeg" in p["next"]["text"]
    assert "Setup is not finished" in p["autopilot"]["blockers"]


def test_voice_missing_then_unlocked_then_record(client, fake_workers):
    p, s = P(client)
    assert s["setup"] == "done" and s["episode"] == "done" and s["cast"] == "ready"
    assert p["next"]["text"] == "Make a voice for Bunty"
    assert s["record"] == "ready" and s["process"] == "locked"
    write_wav(client.root / "voices" / "bunty.wav")
    write_wav(client.root / "voices" / "pappu.wav")              # the same file: two speakers share a voice
    p, s = P(client)
    assert s["cast"] == "error" and p["next"]["text"] == "Pick another voice for Bunty or Pappu"
    assert "Bunty and Pappu share a voice" in p["autopilot"]["blockers"]
    write_wav(client.root / "voices" / "pappu.wav", freq=330)
    p, s = P(client)
    assert p["next"]["text"] == "Lock the voices" and "Bunty's voice is not locked" in p["autopilot"]["blockers"]
    lock_voices(client, "bunty", "pappu")
    p, s = P(client)
    assert s["cast"] == "done" and p["next"]["section"] == "record" and p["next"]["text"] == "Record line 1 of 2"
    assert p["autopilot"]["allowed"] is True


def test_part_recorded_and_warned_take(client, fake_workers):
    lock_voices(client, "bunty", "pappu")
    record(client.root, "01_bunty")
    p, s = P(client)
    assert p["next"]["text"] == "Record line 2 of 2" and p["sections"]["record"]["recorded"] == 1
    assert s["process"] == "ready"  # manual mode: line 1 can be cleaned + converted already
    record(client.root, "02_pappu", clip=True)
    p, s = P(client)
    assert p["sections"]["record"]["warnings"] == {"02_pappu": ["clipped"]}
    assert p["next"]["text"] == "Check line 2: too loud"
    assert client.post("/api/episodes/ep1/recordings/02_pappu/keep").status_code == 200
    p, s = P(client)
    assert s["record"] == "done" and p["sections"]["process"]["lines"]["02_pappu"]["raw"] == "accepted"
    assert p["next"]["section"] == "process" and p["next"]["text"] == "Clean + convert 2 lines"


def test_all_fresh_then_render_then_publish(client, fake_workers):
    record(client.root, "01_bunty")
    record(client.root, "02_pappu")
    lock_voices(client, "bunty", "pappu")
    make_fresh("ep1")
    p, s = P(client)
    assert s["process"] == "done" and s["render"] == "ready" and p["next"]["text"] == "Make the video"
    assert render_now("ep1", ["uncensored"])["status"] == "done"
    p, s = P(client)
    assert s["render"] == "done" and s["publish"] == "ready" and p["next"]["section"] == "publish"
    assert p["sections"]["render"]["videos"]["uncensored"]["fresh"] is True
    assert p["sections"]["publish"]["caption"]


def test_retake_makes_line_stale(client, fake_workers):
    all_fresh_and_rendered(client)
    record(client.root, "01_bunty", freq=555)
    p, s = P(client)
    ln = p["sections"]["process"]["lines"]["01_bunty"]
    assert ln["clean"] == "stale" and ln["voice"] == "stale"
    assert p["sections"]["process"]["lines"]["02_pappu"]["voice"] == "fresh"
    assert s["process"] == "stale" and s["render"] == "locked" and p["next"]["text"] == "Redo 1 changed line"


def test_voice_regenerated_makes_its_lines_stale(client, fake_workers):
    all_fresh_and_rendered(client)
    client.post("/api/characters/pappu/voice/lock", json={"locked": False})
    write_wav(client.root / "voices" / "pappu.wav", freq=999)
    p, s = P(client)
    L = p["sections"]["process"]["lines"]
    assert L["01_bunty"]["voice"] == "fresh" and L["02_pappu"]["voice"] == "stale"
    assert L["02_pappu"]["clean"] == "fresh"


def test_style_voice_used_and_fingerprinted(client, fake_workers):
    ep = yaml.safe_load((client.root / "episodes" / "ep1.yaml").read_text())
    ep["shots"][0]["direction"] = "whispering, scared"
    (client.root / "episodes" / "ep1.yaml").write_text(yaml.safe_dump(ep))
    all_fresh_and_rendered(client)
    p, _ = P(client)
    L = p["sections"]["process"]["lines"]
    assert L["01_bunty"]["style"] == "whisper" and L["01_bunty"]["voice_style"] == "normal"  # falls back
    assert p["sections"]["cast"]["chars"][0]["needs"] == ["whisper"]
    client.post("/api/characters/bunty/voice/lock", json={"locked": False})
    write_wav(client.root / "voices" / "bunty__whisper.wav", freq=444)
    p, _ = P(client)
    L = p["sections"]["process"]["lines"]
    assert L["01_bunty"]["voice"] == "stale" and L["01_bunty"]["voice_style"] == "whisper"
    data = store.load_episode("ep1")
    plan = __import__("app.api.tasks", fromlist=["x"]).plan_convert("ep1", data, None, False)
    assert [i["id"] for i in plan["todo"]] == ["01_bunty"]
    assert plan["todo"][0]["target"].endswith("bunty__whisper.wav")
    assert plan["todo"][0]["fp"]["voice_style"] == "whisper"


def test_speaker_renumbered_goes_stale(client, fake_workers):
    all_fresh_and_rendered(client)
    ep = yaml.safe_load((client.root / "episodes" / "ep1.yaml").read_text())
    ep["shots"][0]["speaker"] = "pappu"  # line 1 is now spoken by pappu, id still 01_bunty
    assert client.put("/api/episodes/ep1", json=ep).status_code == 200
    r = client.post("/api/episodes/ep1/renumber").json()
    assert r["renamed"] == {"01_bunty": "01_pappu"}
    assert (client.root / "converted" / "ep1" / "01_pappu.json").exists()
    assert (client.root / "clean" / "ep1" / "01_pappu.wav").exists()
    p, _ = P(client)
    L = p["sections"]["process"]["lines"]
    assert L["01_pappu"]["voice"] == "stale" and L["01_pappu"]["clean"] == "fresh"


def test_engine_changed_goes_stale(client, fake_workers):
    all_fresh_and_rendered(client)
    client.post("/api/characters/bunty/voice/lock", json={"locked": False})
    r = client.put("/api/characters/bunty/voice/engine", json={"engine": "seedvc_v2", "opts": {"steps": 20}})
    assert r.status_code == 200 and r.json()["engine"] == "seedvc_v2"
    p, _ = P(client)
    assert p["sections"]["process"]["lines"]["01_bunty"]["voice"] == "stale"
    assert p["sections"]["process"]["lines"]["02_pappu"]["voice"] == "fresh"
    client.post("/api/characters/bunty/voice/lock", json={"locked": True})
    assert client.put("/api/characters/bunty/voice/engine", json={"engine": "seedvc_v1"}).status_code == 409


def test_beep_changed_only_clean_variant_stale(client, fake_workers):
    record(client.root, "01_bunty")
    record(client.root, "02_pappu")
    lock_voices(client, "bunty", "pappu")
    make_fresh("ep1")
    client.put("/api/episodes/ep1/beep/01_bunty", json={"beep": [{"word": "bhenchod"}]})
    assert render_now("ep1")["status"] == "done"
    p, s = P(client)
    assert s["render"] == "done" and p["sections"]["render"]["wanted"] == ["uncensored", "clean"]
    client.put("/api/episodes/ep1/beep/01_bunty", json={"beep": [{"word": "Arre"}]})
    p, s = P(client)
    assert p["sections"]["render"]["stale"] == ["clean"] and s["render"] == "stale"
    assert all(v["voice"] == "fresh" for v in p["sections"]["process"]["lines"].values())


def test_dialogue_changed_video_stale_lines_fresh(client, fake_workers):
    all_fresh_and_rendered(client)
    ep = yaml.safe_load((client.root / "episodes" / "ep1.yaml").read_text())
    ep["shots"][1]["dialogue"] = "Chill maar."
    client.put("/api/episodes/ep1", json=ep)
    p, s = P(client)
    assert s["process"] == "done" and s["render"] == "stale" and p["next"]["text"] == "Update the video"


def test_failed_line_is_error(client, fake_workers):
    record(client.root, "01_bunty")
    record(client.root, "02_pappu")
    lock_voices(client, "bunty", "pappu")
    make_fresh("ep1", ["01_bunty"])
    make_fresh("ep1", ["02_pappu"])
    (client.root / "converted" / "ep1" / "02_pappu.wav").unlink()
    p, _ = P(client)
    fp = pipeline.analyse("ep1")["lines"][1]["conv_fp"]
    records.set_failed("ep1", "convert", {"02_pappu": (fp, "Your Mac ran out of graphics memory.")})
    p, s = P(client)
    assert s["process"] == "error" and p["next"]["section"] == "process"
    assert p["sections"]["process"]["lines"]["02_pappu"]["voice"] == "failed"
    assert "graphics memory" in p["sections"]["process"]["error"]


def test_lite_has_no_line_texts_and_rev_is_stable(client, fake_workers):
    a = client.get("/api/episodes/ep1/pipeline?lite=1").json()
    b = client.get("/api/episodes/ep1/pipeline?lite=1").json()
    assert a["lite"] and "lines" not in a["sections"]["record"] and "caption" not in a["sections"]["publish"]
    assert a["rev"] == b["rev"]
    record(client.root, "01_bunty")
    assert client.get("/api/episodes/ep1/pipeline?lite=1").json()["rev"] != a["rev"]
    assert client.get("/api/episodes/nope/pipeline").status_code == 404


# ------------------------------------------------------------------ records + caches + migration
def test_legacy_conversion_accepted_only_when_newer(client, fake_workers):
    root = client.root
    old = time.time() - 100
    for p in (record(root, "01_bunty"), write_wav(root / "voices" / "bunty.wav")):
        os.utime(p, (old, old))
    conv = write_wav(root / "converted" / "ep1" / "01_bunty.wav")
    record(root, "02_pappu")
    write_wav(root / "voices" / "pappu.wav")
    conv2 = write_wav(root / "converted" / "ep1" / "02_pappu.wav")
    os.utime(conv2, (old - 50, old - 50))  # older than its take: stale
    L = {l["id"]: l for l in pipeline.analyse("ep1")["lines"]}
    assert L["01_bunty"]["voice"] == "fresh" and L["02_pappu"]["voice"] == "stale"
    rec = records.read_record(conv)
    assert rec["legacy"] is True and rec["speaker"] == "bunty"
    assert records.read_record(conv2) is None
    record(root, "01_bunty", freq=777)  # a new take: the legacy record no longer matches
    assert pipeline.analyse("ep1")["lines"][0]["voice"] == "stale"


def test_sha_cache_invalidates_on_change(tmp_path):
    p = write_wav(tmp_path / "a.wav", freq=100)
    a = records.sha1_cached(p)
    assert records.sha1_cached(p) == a
    write_wav(p, freq=200)
    t = time.time() + 3
    os.utime(p, (t, t))
    assert records.sha1_cached(p) != a
    write_wav(p, seconds=0.5)  # size change
    assert records.sha1_cached(p) not in (a, None)
    assert records.sha1_cached(tmp_path / "missing.wav") is None


def test_video_migration(client):
    from app.api import main
    v = client.root / "videos"
    v.mkdir(exist_ok=True)
    (v / "ep1.mp4").write_bytes(b"u")
    (v / "ep1_clean.mp4").write_bytes(b"c")
    (v / "stranger.mp4").write_bytes(b"s")
    out = main.startup()
    assert sorted(out["moved"]) == ["ep1.mp4 -> ep1/uncensored.mp4", "ep1_clean.mp4 -> ep1/clean.mp4"]
    assert (v / "ep1" / "uncensored.mp4").read_bytes() == b"u" and (v / "ep1" / "clean.mp4").read_bytes() == b"c"
    assert (v / "stranger.mp4").exists()
    assert main.startup()["moved"] == []


def test_startup_sweeps_temp_files(client):
    from app.api import main
    root = client.root
    (root / "jobs" / "tmp" / "conv_x").mkdir(parents=True)
    write_wav(root / "converted" / "ep1" / "01_bunty.part.wav")
    write_wav(root / "clean" / "ep1" / "01_bunty.part.wav")
    (root / "videos" / "ep1").mkdir(parents=True)
    (root / "videos" / "ep1" / "uncensored.part.mp4").write_bytes(b"x")
    swept = main.startup()["swept"]
    assert len(swept) == 4 and not list(root.rglob("*.part.*"))


def test_fresh_only_counts_in_episode_summary(client, fake_workers):
    record(client.root, "01_bunty")
    record(client.root, "02_pappu")
    lock_voices(client, "bunty", "pappu")
    write_wav(client.root / "converted" / "ep1" / "02_pappu.wav")
    os.utime(client.root / "converted" / "ep1" / "02_pappu.wav", (1, 1))  # exists but stale
    make_fresh("ep1", ["01_bunty"])
    s = next(e for e in client.get("/api/episodes").json() if e["id"] == "ep1")
    assert s["recorded"] == 2 and s["converted"] == 1


def test_state_file_never_listed_as_episode(client):
    assert client.put("/api/studio/state", json={"last_episode": "ep1"}).json()["last_episode"] == "ep1"
    assert (client.root / "state" / "studio.json").exists()
    assert [e["id"] for e in client.get("/api/episodes").json()] == ["ep1"]
    assert client.put("/api/studio/state", json={"last_episode": "zz"}).status_code == 404
    client.delete("/api/episodes/ep1")
    assert client.get("/api/studio/state").json()["last_episode"] is None


def test_clean_cfg_by_style_and_default_engine(monkeypatch, tmp_path):
    """No MLX cleaner here (pinned in app_fixtures): the defaults (dfn / mossformer2) fall back to iso, else afftdn."""
    from app.api import config
    from app.api.config import settings
    monkeypatch.setattr(pipeline, "ml_cleaners", lambda: frozenset())
    monkeypatch.setattr(type(settings), "iso_bin", property(lambda s: tmp_path / "iso"))
    assert pipeline.clean_cfg("normal")["engine"] == "afftdn"
    assert pipeline.clean_cfg("whisper")["afftdn_nr"] == 6 and pipeline.clean_cfg("normal")["afftdn_nr"] == 10
    (tmp_path / "iso").write_text("")
    assert pipeline.clean_cfg("normal") == {**pipeline.clean_cfg("normal"), "engine": "iso", "iso_mix": 100}
    assert pipeline.clean_cfg("whisper")["iso_mix"] == 70
    monkeypatch.setattr(pipeline, "ml_cleaners", lambda: frozenset({"mossformer2"}))
    monkeypatch.setitem(config.CLEAN_DEFAULTS["styles"], "whisper", {"engine": "mossformer2"})
    assert pipeline.clean_cfg("whisper")["engine"] == "mossformer2"
    monkeypatch.setitem(config.CLEAN_DEFAULTS["styles"], "normal", {"engine": "iso"})
    assert pipeline.clean_cfg_hash(pipeline.clean_cfg("whisper")) != pipeline.clean_cfg_hash(pipeline.clean_cfg("normal"))


def test_defaults_dfn_normal_loud_moss_whisper(monkeypatch):
    monkeypatch.setattr(pipeline, "ml_cleaners", lambda: frozenset({"dfn", "mossformer2"}))
    monkeypatch.delenv("REEL_CLEAN_ENGINE", raising=False)
    n, l, w = (pipeline.clean_cfg(s) for s in ("normal", "loud", "whisper"))
    assert n["engine"] == l["engine"] == "dfn" and n["model"] == "mlx-community/DeepFilterNet-mlx"
    assert w["engine"] == "mossformer2" and w["model"] == "starkdmi/MossFormer2-SE-fp16"
    assert "iso_mix" not in n and "afftdn_nr" not in w
    assert pipeline.dfn_available()


def test_env_override_all_styles(monkeypatch, tmp_path):
    from app.api.config import settings
    monkeypatch.setattr(pipeline, "ml_cleaners", lambda: frozenset({"dfn", "mossformer2"}))
    monkeypatch.setattr(type(settings), "iso_bin", property(lambda s: tmp_path / "no_iso"))
    monkeypatch.setenv("REEL_CLEAN_ENGINE", "afftdn")
    assert {pipeline.clean_cfg(s)["engine"] for s in ("normal", "loud", "whisper")} == {"afftdn"}
    monkeypatch.setenv("REEL_CLEAN_ENGINE", "off")
    assert pipeline.clean_cfg("whisper")["engine"] == "off"


def test_dfn_fallback_chain(monkeypatch, tmp_path):
    from app.api.config import settings
    monkeypatch.delenv("REEL_CLEAN_ENGINE", raising=False)
    iso = tmp_path / "iso"
    monkeypatch.setattr(type(settings), "iso_bin", property(lambda s: iso))
    monkeypatch.setattr(pipeline, "ml_cleaners", lambda: frozenset({"mossformer2"}))
    assert pipeline.clean_cfg("normal")["engine"] == "mossformer2"          # dfn missing -> mossformer2
    monkeypatch.setattr(pipeline, "ml_cleaners", lambda: frozenset())
    assert pipeline.clean_cfg("normal")["engine"] == "afftdn"               # ... -> iso (not built) -> afftdn
    assert pipeline.clean_cfg("whisper")["engine"] == "afftdn" and pipeline.clean_cfg("whisper")["afftdn_nr"] == 6
    iso.write_text("")
    assert pipeline.clean_cfg("normal")["engine"] == "iso"
    assert pipeline.clean_cfg("whisper") == {**pipeline.clean_cfg("whisper"), "engine": "iso", "iso_mix": 70}


def test_ml_cleaners_cached_for_the_process(monkeypatch):
    calls = []
    monkeypatch.setattr(pipeline, "_ML", {"v": None})
    monkeypatch.setattr(pipeline, "_probe_ml_cleaners", lambda: calls.append(1) or frozenset({"dfn"}))
    assert pipeline.ml_cleaners() == {"dfn"} and pipeline.ml_cleaners() == {"dfn"}
    assert calls == [1]                                                     # probed once, no TTL


def test_ml_cleaners_probe_env_pin(monkeypatch):
    monkeypatch.setenv("REEL_ML_CLEANERS", "dfn, mossformer2")
    assert pipeline._probe_ml_cleaners() == {"dfn", "mossformer2"}
    monkeypatch.setenv("REEL_ML_CLEANERS", "")
    assert pipeline._probe_ml_cleaners() == frozenset()


def test_dfn_change_marks_clean_and_voice_stale_once(client, fake_workers, monkeypatch):
    """Lines cleaned with the fallback go stale once when DeepFilterNet becomes available (its fingerprint
    differs); after a re-clean they are fresh and the convert fingerprint follows the new cleaned take."""
    from app.api import records, store, tasks
    lock_voices(client, "bunty", "pappu")
    record(client.root, "01_bunty")
    make_fresh("ep1", ["01_bunty"])
    shot = store.shot_by_id(store.load_episode("ep1"), "01_bunty")
    assert pipeline.line_state("ep1", shot)["clean"] == "fresh" and pipeline.line_state("ep1", shot)["voice"] == "fresh"
    monkeypatch.setattr(pipeline, "ml_cleaners", lambda: frozenset({"dfn", "mossformer2"}))
    ls = pipeline.line_state("ep1", shot)
    assert ls["clean_cfg"]["engine"] == "dfn" and ls["clean"] == "stale"
    items = tasks.plan_clean("ep1", store.load_episode("ep1"), ["01_bunty"])
    assert tasks.clean_queue(items) == "gpu"
    for it in items:   # what the clean job writes (a different cleaned take)
        write_wav(Path(it["dest"]), freq=777)
        records.write_record(Path(it["dest"]), it["fp"])
    ls = pipeline.line_state("ep1", shot)
    assert ls["clean"] == "fresh" and ls["voice"] == "stale"                # converted from the old cleaned take
    make_fresh("ep1", ["01_bunty"])
    assert pipeline.line_state("ep1", shot)["voice"] == "fresh"


@pytest.mark.parametrize("shot,style", [
    ({"direction": "whispering"}, "whisper"), ({"direction": "Fusfusa ke"}, "whisper"),
    ({"direction": "SHOUTS at him"}, "loud"), ({"direction": "chillaate hue"}, "loud"),
    ({"direction": "yelling"}, "loud"), ({"direction": "calm"}, "normal"), ({}, "normal"),
    ({"direction": "whisper then shout"}, "whisper"), ({"direction": "shouting", "style": "normal"}, "normal"),
    ({"direction": "calm", "style": "LOUD"}, "loud"), ({"direction": "x", "style": "bogus"}, "normal"),
])
def test_infer_style(shot, style):
    from app.api.styles import infer_style  # delegates to engine.schema.infer_style (one rule for app + renderer)
    assert infer_style(shot) == style
