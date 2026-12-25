"""Director / Autopilot (docs/STUDIO_SPEC.md 4.3-4.4, 9). tick(now) is driven by a fake clock; the clean and
Seed-VC workers are fakes that speak the real protocol (see app_fixtures.FakeWorkers)."""
import json
import os
import sys
import threading
import time

import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import (client, data_root, fake_workers, lock_voices, make_fresh, record,  # noqa: E402,F401
                          wait_idle, write_wav)

from app.api import director, pipeline, records, runtime  # noqa: E402


def kinds(jobs):
    return [j["kind"] for j in jobs]


def autopilot_on(c):
    r = c.put("/api/episodes/ep1/autopilot", json={"on": True})
    assert r.status_code == 200 and r.json()["on"], r.text


def take(c, lid, **kw):
    """Record a take and return its mtime (the fake clock is relative to it)."""
    p = record(c.root, lid, **kw)
    return p.stat().st_mtime


def tick_wait(now):
    out = director.tick(now)
    wait_idle()
    return out


def lines(ep="ep1"):
    return {l["id"]: l for l in pipeline.analyse(ep)["lines"]}


@pytest.fixture
def ready(client, fake_workers):
    lock_voices(client, "bunty", "pappu")
    autopilot_on(client)
    return client, fake_workers


# ------------------------------------------------------------------ 1-3: timing
def test_clean_waits_for_take_to_settle(ready):
    c, fw = ready
    t = take(c, "01_bunty")
    assert director.tick(t + 0.3) == []
    out = tick_wait(t + 1.2)
    assert kinds(out) == ["clean"] and out[0]["queue"] == "audio"
    L = lines()
    assert L["01_bunty"]["clean"] == "fresh" and L["02_pappu"]["clean"] == "missing"
    rec = records.read_record(c.root / "clean" / "ep1" / "01_bunty.wav")
    assert rec["src_sha1"] == L["01_bunty"]["raw_sha1"] and rec["engine"] == "afftdn" and rec["style"] == "normal"


def test_convert_waits_for_quiet_or_all_recorded_or_now(ready):
    c, fw = ready
    t = take(c, "01_bunty")
    tick_wait(t + 2)                                   # clean
    assert director.tick(t + 5) == []                  # 1 of 2 recorded, quiet only 5 s
    p = c.get("/api/episodes/ep1/pipeline").json()
    assert p["sections"]["process"]["state"] == "waiting"
    out = tick_wait(t + 15.5)                          # 15 s with no new take
    assert kinds(out) == ["convert"]
    assert lines()["01_bunty"]["voice"] == "fresh"
    # "Start now" (the button posts /pipeline/run): no quiet time
    p = c.root / "episodes" / "ep1.yaml"
    d = yaml.safe_load(p.read_text())
    d["shots"].insert(2, {"id": "03_bunty", "speaker": "bunty", "dialogue": "Teen", "direction": ""})
    p.write_text(yaml.safe_dump(d))
    t2 = take(c, "02_pappu", freq=333)
    tick_wait(t2 + 2)                                  # clean 02; 03 not recorded: convert would wait 15 s
    assert director.tick(t2 + 3) == []
    r = c.post("/api/episodes/ep1/pipeline/run", json={"stage": "process"})
    assert r.status_code == 200 and len(r.json()["started"]) == 1
    wait_idle()
    assert lines()["02_pappu"]["voice"] == "fresh"


def test_convert_waits_for_takes_still_being_cleaned(ready):
    """Takes that arrive a few seconds apart still go to Seed-VC in ONE batch (models load once per job)."""
    c, fw = ready
    t1 = take(c, "01_bunty")
    assert kinds(tick_wait(t1 + 1.2)) == ["clean"]      # 01 cleaned; 02 not recorded yet
    t2 = take(c, "02_pappu", freq=333)                  # now every line is recorded ...
    assert director.tick(t2 + 0.3) == []                # ... but 02 is not cleaned yet: no convert of 01 alone
    assert kinds(tick_wait(t2 + 1.2)) == ["clean"]
    assert kinds(tick_wait(t2 + 1.5)) == ["convert"]
    assert [len(cl["items"]) for cl in fw.calls("convert")] == [2]


def test_all_recorded_converts_at_once_then_renders_once(ready):
    c, fw = ready
    take(c, "01_bunty")
    t = take(c, "02_pappu")
    assert kinds(tick_wait(t + 1.5)) == ["clean"]
    assert kinds(tick_wait(t + 2)) == ["convert"]      # every line recorded: no 15 s wait
    assert len(fw.calls("convert")) == 1 and len(fw.calls("convert")[0]["items"]) == 2
    now = time.time()
    assert director.tick(now + 1) == []                 # settle 3 s after the last change
    out = director.tick(now + 4)
    assert kinds(out) == ["render"]
    assert director.tick(now + 4) == []                 # no duplicate while it runs / after
    wait_idle()
    assert director.tick(time.time() + 10) == []
    p = c.get("/api/episodes/ep1/pipeline").json()
    assert p["sections"]["render"]["state"] == "done" and p["next"]["section"] == "publish"
    assert len(c.fakes["engine.render"].calls) == 1


# ------------------------------------------------------------------ 4: race
def test_retake_during_held_convert(ready):
    c, fw = ready
    take(c, "01_bunty")
    t = take(c, "02_pappu")
    tick_wait(t + 1.5)
    fw.set("hold_convert")
    out = director.tick(t + 2)
    assert kinds(out) == ["convert"]
    t2 = take(c, "01_bunty", freq=611)                 # retake while the convert is running
    assert kinds(director.tick(t2 + 1.5)) == ["clean"]  # clean runs on its own queue meanwhile
    fw.set("hold_convert", False)
    wait_idle()
    L = lines()
    assert L["01_bunty"]["voice"] == "stale" and L["02_pappu"]["voice"] == "fresh"
    out = tick_wait(t2 + 3)
    assert kinds(out) == ["convert"] and out[0]["params"]["lines"] == ["01_bunty"]
    assert lines()["01_bunty"]["voice"] == "fresh"


# ------------------------------------------------------------------ 5-6: failures
def test_worker_killed_after_one_ok(ready):
    c, fw = ready
    take(c, "01_bunty")
    t = take(c, "02_pappu")
    tick_wait(t + 1.5)
    fw.set("die_after_one")
    out = tick_wait(t + 2)
    d = runtime.jobs().get(out[0]["id"]).data
    assert d["status"] == "failed" and d["result"]["converted"] == ["01_bunty"]
    assert "stopped unexpectedly" in d["message"] or "02_pappu" in d["message"]
    assert (c.root / "converted" / "ep1" / "01_bunty.json").exists()
    assert not (c.root / "converted" / "ep1" / "02_pappu.json").exists()
    L = lines()
    assert L["01_bunty"]["voice"] == "fresh" and L["02_pappu"]["voice"] == "failed"


def test_failure_memo_blocks_retry_until_retry(ready):
    c, fw = ready
    take(c, "01_bunty")
    t = take(c, "02_pappu")
    tick_wait(t + 1.5)
    fw.set("fail_convert")
    out = tick_wait(t + 2)
    d = runtime.jobs().get(out[0]["id"]).data
    assert d["status"] == "failed" and d["message"].startswith("Your Mac ran out of graphics memory")
    assert director.tick(t + 60) == []                 # no automatic retry
    p = c.get("/api/episodes/ep1/pipeline").json()
    assert p["sections"]["process"]["state"] == "error" and p["next"]["text"] == "Clean & voice failed on some lines: try again"
    fw.set("fail_convert", False)
    r = c.post("/api/episodes/ep1/pipeline/retry", json={"stage": "process"})
    assert r.status_code == 200 and len(r.json()["started"]) == 1
    wait_idle()
    assert all(l["voice"] == "fresh" for l in lines().values())


def test_new_take_clears_failure(ready):
    c, fw = ready
    t = take(c, "01_bunty")
    take(c, "02_pappu")
    fw.set("fail_clean")
    tick_wait(t + 2)
    assert lines()["01_bunty"]["clean"] == "failed"
    assert director.tick(time.time() + 30) == []
    fw.set("fail_clean", False)
    t2 = take(c, "01_bunty", freq=401)
    out = tick_wait(t2 + 1.5)
    assert kinds(out) == ["clean"] and out[0]["params"]["lines"] == ["01_bunty"]


# ------------------------------------------------------------------ 7: stop / resume
def test_stop_pauses_and_resume_works(ready):
    c, fw = ready
    take(c, "01_bunty")
    t = take(c, "02_pappu")
    tick_wait(t + 1.5)
    fw.set("hold_convert")
    out = director.tick(t + 2)
    r = c.post("/api/episodes/ep1/pipeline/stop", json={"stage": "process"}).json()
    assert r["cancelled"] == [out[0]["id"]]
    wait_idle()
    fw.set("hold_convert", False)
    assert runtime.jobs().get(out[0]["id"]).data["status"] == "cancelled"
    assert director.tick(t + 100) == []
    p = c.get("/api/episodes/ep1/pipeline").json()
    assert p["sections"]["process"]["state"] == "paused" and p["next"]["text"].startswith("Paused")
    r = c.post("/api/episodes/ep1/pipeline/resume", json={"stage": "process"})
    assert r.status_code == 200 and len(r.json()["started"]) == 1   # resumes at once
    assert director.tick(time.time() + 1) == []                       # coalesced
    wait_idle()
    assert all(l["voice"] == "fresh" for l in lines().values())


def test_paused_stage_resumes_when_inputs_change(ready):
    c, fw = ready
    t = take(c, "01_bunty")
    c.post("/api/episodes/ep1/pipeline/stop", json={"stage": "process"})
    assert director.tick(t + 5) == []
    t2 = take(c, "02_pappu")
    assert kinds(director.tick(t2 + 1.5)) == ["clean"]
    wait_idle()


# ------------------------------------------------------------------ 8: restart
def test_restart_interrupted_job_resubmitted_once(ready):
    c, fw = ready
    from app.api import main
    take(c, "01_bunty")
    t = take(c, "02_pappu")
    tick_wait(t + 1.5)
    jdir = c.root / "jobs"
    (jdir / "old-conv.json").write_text(json.dumps({
        "id": "old-conv", "kind": "convert", "episode": "ep1", "status": "running", "created": time.time(),
        "params": {"lines": ["01_bunty", "02_pappu"], "fp": {}}, "progress": 0.4}))
    part = write_wav(c.root / "converted" / "ep1" / "01_bunty.part.wav")
    runtime.reset(c.root)                                 # a new JobManager, as after an app restart
    main.startup()
    assert not part.exists()
    d = runtime.jobs().get("old-conv").data
    assert d["status"] == "failed" and d["interrupted"] and "Interrupted" in d["message"]
    out = director.tick(time.time() + 1)
    assert kinds(out) == ["convert"]                      # no failure memo for an interrupted job
    assert director.tick(time.time() + 1) == []           # and only once
    wait_idle()


# ------------------------------------------------------------------ 9-10: blockers, unlock
@pytest.mark.parametrize("blocker", ["setup", "no_voice", "unlocked", "invalid"])
def test_each_blocker_halts_everything(client, fake_workers, monkeypatch, blocker):
    c = client
    lock_voices(c, "bunty", "pappu")
    records.update_state(lambda st: st.setdefault("autopilot", {}).__setitem__("ep1", {"on": True, "process": True,
                                                                                       "render": True}))
    take(c, "01_bunty")
    t = take(c, "02_pappu")
    if blocker == "setup":
        monkeypatch.setattr(pipeline, "setup_state", lambda: {"ready": False, "items": []})
    elif blocker == "no_voice":
        c.post("/api/characters/pappu/voice/lock", json={"locked": False})
        (c.root / "voices" / "pappu.wav").unlink()
        records.update_state(lambda st: st["autopilot"]["ep1"].__setitem__("on", True))
    elif blocker == "unlocked":
        from app.api import store
        store.save_voice_meta("pappu", locked=False)
    elif blocker == "invalid":
        ep = yaml.safe_load((c.root / "episodes" / "ep1.yaml").read_text())
        ep["genre"] = "nope"
        (c.root / "episodes" / "ep1.yaml").write_text(yaml.safe_dump(ep))
    A = pipeline.analyse("ep1")
    assert A["blockers"], blocker
    assert director.tick(t + 100) == []
    assert c.put("/api/episodes/ep1/autopilot", json={"on": True}).status_code == 409


def test_unlocking_a_voice_turns_autopilot_off(ready):
    c, fw = ready
    assert records.autopilot("ep1")["on"]
    r = c.post("/api/characters/bunty/voice/lock", json={"locked": False}).json()
    assert r["autopilot_off"] == ["ep1"] and records.autopilot("ep1")["on"] is False
    p = c.get("/api/episodes/ep1/pipeline").json()
    assert p["autopilot"]["on"] is False and p["autopilot"]["allowed"] is False


def test_lock_all_voices_turns_autopilot_on(client, fake_workers):
    c = client
    write_wav(c.root / "voices" / "bunty.wav")
    r = c.post("/api/episodes/ep1/voices/lock", json={"autopilot": True}).json()
    assert r["locked"] == ["bunty"] and r["missing"] == ["pappu"] and r["blockers"]
    write_wav(c.root / "voices" / "pappu.wav")                 # the same file as Bunty's: refused
    r = c.post("/api/episodes/ep1/voices/lock", json={"autopilot": True})
    assert r.status_code == 409 and "share a voice" in r.json()["detail"]
    write_wav(c.root / "voices" / "pappu.wav", freq=330)
    r = c.post("/api/episodes/ep1/voices/lock", json={"autopilot": True}).json()
    assert r["locked"] == ["bunty", "pappu"] and r["autopilot"]["on"] is True


# ------------------------------------------------------------------ manual mode
def test_manual_run_is_coalesced(client, fake_workers):
    c = client
    lock_voices(c, "bunty", "pappu")
    take(c, "01_bunty")
    take(c, "02_pappu")
    assert director.tick(time.time() + 100) == []        # Autopilot off: nothing happens by itself
    fake_workers.set("hold_clean")
    r1 = c.post("/api/episodes/ep1/pipeline/run", json={"stage": "process"}).json()
    r2 = c.post("/api/episodes/ep1/pipeline/run", json={"stage": "process"}).json()
    assert len(r1["started"]) == 1 and r2["started"] == []  # coalesced, never a 409
    fake_workers.set("hold_clean", False)
    wait_idle()
    out = tick_wait(time.time())                          # the pending manual request goes on to convert
    assert kinds(out) == ["convert"]
    assert all(l["voice"] == "fresh" for l in lines().values())
    r = c.post("/api/episodes/ep1/pipeline/run", json={"stage": "render"}).json()
    assert len(r["started"]) == 1
    wait_idle()
    assert c.get("/api/episodes/ep1/pipeline").json()["sections"]["render"]["state"] == "done"
    assert director.tick(time.time() + 100) == []
    r = c.post("/api/episodes/ep1/pipeline/run", json={"stage": "process", "lines": ["01_bunty"], "force": True})
    assert len(r.json()["started"]) == 1                  # "Redo this line"
    wait_idle()
    assert len(fake_workers.calls("convert")[-1]["items"]) == 1


def test_renumber_refused_while_converting(ready):
    c, fw = ready
    take(c, "01_bunty")
    t = take(c, "02_pappu")
    tick_wait(t + 1.5)
    fw.set("hold_convert")
    director.tick(t + 2)
    assert c.post("/api/episodes/ep1/renumber").status_code == 409
    assert c.post("/api/characters/bunty/voice/upload?style=whisper",
                  files={"file": ("v.wav", b"RIFF")}, data={"permission": "true"}).status_code == 409
    fw.set("hold_convert", False)
    wait_idle()


# ------------------------------------------------------------------ 11-13: jobs
def test_jobs_list_from_threads_during_submits(tmp_path):
    from app.api.jobs import JobManager
    m = JobManager(tmp_path, keep=1000)
    errors = []
    stop = threading.Event()

    def reader():
        while not stop.is_set():
            try:
                m.list(limit=500)
                m.find_active(kind="t")
            except Exception as e:  # noqa: BLE001
                errors.append(e)

    ts = [threading.Thread(target=reader) for _ in range(4)]
    for t in ts:
        t.start()
    ids = [m.submit("t", lambda j: None, queue_name="audio")["id"] for _ in range(150)]
    m.wait(ids[-1], 20)
    stop.set()
    for t in ts:
        t.join()
    assert not errors and len(m.list(limit=500)) == 150


def test_audio_queue_and_listener_and_pruning(tmp_path):
    from app.api.jobs import JobManager
    seen = []
    m = JobManager(tmp_path)
    m.add_listener(lambda d: seen.append((d["id"], d["status"])))
    d = m.submit("x", lambda j: {"message": "ok"}, queue_name="audio")
    d = m.wait(d["id"], 5)
    assert d["status"] == "done" and d["queue"] == "audio" and seen == [(d["id"], "done")]
    assert m.find_active() is None
    old = time.time() - 30 * 86400
    for i in range(5):
        (tmp_path / f"old{i}.json").write_text(json.dumps({"id": f"old{i}", "status": "done", "created": old}))
    for i in range(5):
        (tmp_path / f"new{i}.json").write_text(json.dumps({"id": f"new{i}", "status": "done", "created": time.time() - i}))
    m2 = JobManager(tmp_path, keep=4)
    kept = sorted(j["id"] for j in m2.list(limit=100))
    assert kept == sorted([d["id"], "new0", "new1", "new2"])        # the 4 newest, nothing older than 14 days
    assert not (tmp_path / "old0.json").exists()


def test_render_skipped_when_unchanged(ready):
    c, fw = ready
    record(c.root, "01_bunty")
    record(c.root, "02_pappu")
    make_fresh("ep1")
    out = director.tick(time.time() + 10)
    assert kinds(out) == ["render"]
    wait_idle()
    assert director.tick(time.time() + 20) == []
    from app.api import runtime as rt, tasks
    j = rt.jobs().submit("render", tasks.render_job("ep1", ["uncensored"]), queue_name="render", episode="ep1")
    d = rt.jobs().wait(j["id"], 10)
    assert d["status"] == "done" and d["message"] == "Video already up to date"
    assert len(c.fakes["engine.render"].calls) == 1
