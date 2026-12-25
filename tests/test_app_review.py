"""Regressions for the review of the single-page Studio (pipeline correctness, workers, API safety).
Fake clean / Seed-VC workers (app_fixtures.FakeWorkers); no model runs."""
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import (client, data_root, fake_workers, installed_envs, lock_voices, record, wait_idle,  # noqa: E402,F401
                          write_wav)

from app.api import config, director, pipeline, records, runtime, store, tasks  # noqa: E402
from app.api.jobs import JobManager  # noqa: E402


def kinds(jobs):
    return [j["kind"] for j in jobs]


def tick_wait(now):
    out = director.tick(now)
    wait_idle()
    return out


def lines(ep="ep1"):
    return {l["id"]: l for l in pipeline.analyse(ep)["lines"]}


@pytest.fixture
def ready(client, fake_workers):
    lock_voices(client, "bunty", "pappu")
    r = client.put("/api/episodes/ep1/autopilot", json={"on": True})
    assert r.status_code == 200 and r.json()["on"]
    return client, fake_workers


def wait_for(cond, timeout=10.0):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    raise AssertionError("condition not met")


# ------------------------------------------------------------------ 1. converted audio always matches its record
def test_retake_during_convert_never_marks_another_takes_audio_fresh(ready):
    """Review repro: convert planned on clean(A); take B is cleaned while Seed-VC loads; Undo brings A back
    and a deterministic re-clean gives clean(A) again. The line must not read fresh with B's audio."""
    c, fw = ready
    root = c.root
    a = record(root, "01_bunty", freq=220)
    raw_a = a.read_bytes()
    t = record(root, "02_pappu").stat().st_mtime
    tick_wait(t + 1.5)                                         # clean both (fake clean = copy)
    fw.set("hold_convert")
    out = director.tick(t + 2)
    assert kinds(out) == ["convert"]
    wait_for(lambda: (fw.ctl / "convert_calls.jsonl").exists())
    # take B through the API (keeps take A for Undo), then clean it while the convert is held
    with open(write_wav(root / "tmp_b.wav", freq=611), "rb") as f:
        assert c.post("/api/episodes/ep1/recordings/01_bunty", files={"file": ("b.wav", f.read())}).status_code == 200
    t2 = (root / "raw" / "ep1" / "01_bunty.wav").stat().st_mtime
    assert kinds(director.tick(t2 + 1.5)) == ["clean"]
    wait_for(lambda: lines()["01_bunty"]["clean"] == "fresh")
    fw.set("hold_convert", False)
    wait_idle()
    assert c.post("/api/episodes/ep1/recordings/01_bunty/undo").status_code == 200
    assert (root / "raw" / "ep1" / "01_bunty.wav").read_bytes() == raw_a
    t3 = time.time()
    tick_wait(t3 + 1.5)                                        # re-clean A: byte-identical clean(A)
    conv = root / "converted" / "ep1" / "01_bunty.wav"
    if lines()["01_bunty"]["voice"] == "fresh":
        assert conv.read_bytes() == raw_a                      # fresh only with A's own audio
    tick_wait(t3 + 60)
    assert lines()["01_bunty"]["voice"] == "fresh" and conv.read_bytes() == raw_a


def test_convert_drops_items_whose_take_changed_before_it_started(ready):
    """The job snapshots its inputs when it starts: an item whose cleaned take changed since planning is
    dropped (not converted under the old fingerprint) and planned again on the next pass."""
    c, fw = ready
    root = c.root
    record(root, "01_bunty")
    t = record(root, "02_pappu").stat().st_mtime
    tick_wait(t + 1.5)
    gate = threading.Event()
    blocker = runtime.jobs().submit("voice", lambda job: gate.wait(10) and None, queue_name="gpu")
    out = director.tick(t + 2)                                 # planned now, starts after the blocker
    assert kinds(out) == ["convert"]
    record(root, "01_bunty", freq=777)                         # new take, cleaned before the convert starts
    items = tasks.plan_clean("ep1", store.load_episode("ep1"), ["01_bunty"])
    j = runtime.jobs().submit("clean", tasks.clean_job("ep1", items), queue_name="audio", episode="ep1")
    runtime.jobs().wait(j["id"], 10)
    gate.set()
    d = runtime.jobs().wait(out[0]["id"], 10)
    assert d["status"] == "done" and d["result"]["converted"] == ["02_pappu"]
    assert d["result"]["changed"] == ["01_bunty"]
    assert [i["id"] for i in fw.calls("convert")[-1]["items"]] == ["02_pappu"]
    assert lines()["01_bunty"]["voice"] != "fresh"
    out = tick_wait(time.time() + 1)
    assert kinds(out) == ["convert"] and out[0]["params"]["lines"] == ["01_bunty"]
    assert lines()["01_bunty"]["voice"] == "fresh"
    runtime.jobs().wait(blocker["id"], 5)


def test_worker_reads_a_snapshot_not_the_live_file(ready):
    c, fw = ready
    root = c.root
    record(root, "01_bunty")
    t = record(root, "02_pappu").stat().st_mtime
    tick_wait(t + 1.5)
    fw.set("hold_convert")
    director.tick(t + 2)
    wait_for(lambda: (fw.ctl / "convert_calls.jsonl").exists())
    items = fw.calls("convert")[-1]["items"]
    assert all("/jobs/tmp/" in it["source"] and "/jobs/tmp/" in it["target"] for it in items)
    fw.set("hold_convert", False)
    wait_idle()


def test_dest_record_is_invalidated_when_the_worker_starts_the_item(ready):
    """A kill between the worker replacing the file and the app reading OK must not leave new audio under
    the old record: the record is dropped as soon as the worker starts the item."""
    c, fw = ready
    root = c.root
    record(root, "01_bunty")
    t = record(root, "02_pappu").stat().st_mtime
    tick_wait(t + 1.5)
    tick_wait(t + 2)
    assert all(l["voice"] == "fresh" for l in lines().values())
    t2 = record(root, "01_bunty", freq=640).stat().st_mtime
    tick_wait(t2 + 1.5)                                        # clean the new take
    fw.set("hold_convert")
    out = director.tick(t2 + 2)
    conv = root / "converted" / "ep1" / "01_bunty.wav"
    wait_for(lambda: (records.read_record(conv) or {}).get("invalid"))
    c.post("/api/episodes/ep1/pipeline/stop", json={"stage": "process"})
    fw.set("hold_convert", False)
    wait_idle()
    assert runtime.jobs().get(out[0]["id"]).data["status"] == "cancelled"
    assert lines()["01_bunty"]["voice"] == "stale"


# ------------------------------------------------------------------ 2. Stop sticks
def test_stop_while_cleaning_holds_even_if_the_worker_finishes_its_item(ready):
    c, fw = ready
    record(c.root, "01_bunty")
    t = record(c.root, "02_pappu").stat().st_mtime
    fw.set("finish_on_term")
    fw.set("hold_clean")
    out = director.tick(t + 1.5)
    assert kinds(out) == ["clean"]
    wait_for(lambda: (fw.ctl / "clean_calls.jsonl").exists())
    time.sleep(0.1)
    r = c.post("/api/episodes/ep1/pipeline/stop", json={"stage": "process"}).json()
    assert r["cancelled"] == [out[0]["id"]]
    fw.set("hold_clean", False)
    wait_idle()
    assert runtime.jobs().get(out[0]["id"]).data["status"] == "cancelled"
    assert director.tick(time.time() + 100) == []              # still paused: Autopilot does not carry on
    p = c.get("/api/episodes/ep1/pipeline").json()
    assert p["sections"]["process"]["state"] == "paused"
    assert records.read_record(c.root / "clean" / "ep1" / "01_bunty.wav") is None  # late OK ignored


# ------------------------------------------------------------------ 3. no worker outlives the API
LEFTOVER = "import time\ntime.sleep(60)\n"


def _spawn(tmp_path, name="left_worker.py"):
    script = tmp_path / name
    script.write_text(LEFTOVER)
    return subprocess.Popen([sys.executable, str(script)], start_new_session=True)


def test_shutdown_kills_running_workers(tmp_path):
    mgr = JobManager(tmp_path / "jobs")
    script = tmp_path / "slow_worker.py"
    script.write_text("import time\nprint('LOADING', flush=True)\ntime.sleep(77)\n")
    started = threading.Event()

    def fn(job):
        return {"code": job.run([sys.executable, script], on_line=lambda l: started.set())}
    j = mgr.submit("convert", fn, queue_name="gpu")
    assert started.wait(10)
    pid = mgr.get(j["id"]).proc.pid
    assert json.loads((tmp_path / "jobs" / f"{j['id']}.json").read_text())["pgid"] == pid
    assert mgr.shutdown() == [j["id"]]
    d = mgr.wait(j["id"], 10)
    assert d["status"] == "cancelled"
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)


def test_restart_kills_a_worker_left_behind(tmp_path):
    jobs = tmp_path / "jobs"
    jobs.mkdir()
    p = _spawn(tmp_path)
    other = _spawn(tmp_path, "unrelated.py")
    try:
        for jid, proc, tag in (("old-conv", p, "left_worker.py"), ("old-other", other, "convert_batch.py")):
            (jobs / f"{jid}.json").write_text(json.dumps({
                "id": jid, "kind": "convert", "status": "running", "created": time.time(), "pgid": proc.pid,
                "pg_cmd": tag}))
        mgr = JobManager(jobs)
        assert p.wait(5) is not None                           # the left-behind worker is gone
        assert other.poll() is None                            # a pid now running something else is spared
        d = mgr.get("old-conv").data
        assert d["status"] == "failed" and d["interrupted"] and d["killed_leftover"] and "pgid" not in d
    finally:
        for proc in (p, other):
            if proc.poll() is None:
                proc.kill()


def test_job_file_writes_from_many_threads(tmp_path):
    mgr = JobManager(tmp_path / "jobs")
    data = {"id": "x1", "status": "queued"}
    errors = []

    def hammer():
        try:
            for _ in range(200):
                mgr._write(dict(data))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    ts = [threading.Thread(target=hammer) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors and json.loads((tmp_path / "jobs" / "x1.json").read_text())["id"] == "x1"
    assert not list((tmp_path / "jobs").glob(".*.tmp"))


def test_cancel_and_start_never_both_happen(tmp_path):
    """cancel() and the queue worker claim a job under the same lock: a cancelled job never runs and the
    queue thread survives."""
    mgr = JobManager(tmp_path / "jobs")
    ran = []
    ids = []
    for i in range(60):
        j = mgr.submit("k", lambda job, i=i: ran.append(i), queue_name="audio")
        mgr.cancel(j["id"])
        ids.append(j["id"])
    last = mgr.submit("k", lambda job: ran.append("last"), queue_name="audio")
    assert mgr.wait(last["id"], 10)["status"] == "done"        # the queue thread is still alive
    states = [mgr.get(i).data["status"] for i in ids]
    assert set(states) <= {"cancelled", "done"}
    assert states.count("done") == len(ran) - 1


# ------------------------------------------------------------------ GPU lock: wait is not job time; paths
def test_gpu_lock_wait_does_not_count_toward_the_timeout(tmp_path, monkeypatch):
    lock = tmp_path / "fake_lock.py"
    lock.write_text("import subprocess, sys, time\ntime.sleep(1.5)\n"
                    "print('[gpu_lock] waited 2s', file=sys.stderr, flush=True)\n"
                    "sys.exit(subprocess.call(sys.argv[1:]))\n")
    monkeypatch.setattr(config, "GPU_LOCK_CMD", [sys.executable, str(lock)])
    mgr = JobManager(tmp_path / "jobs")
    msgs = []

    def fn(job):
        code = job.run([sys.executable, "-c", "import time; print('LOADING', flush=True); time.sleep(0.3)"],
                       timeout=1.0, on_line=msgs.append)
        return {"code": code}
    j = mgr.submit("convert", fn, queue_name="gpu")
    d = mgr.wait(j["id"], 15)
    assert d["status"] == "done" and d["result"]["code"] == 0, d
    assert "LOADING" in msgs


def test_relative_gpu_lock_path_works_from_another_folder(tmp_path, monkeypatch):
    (tmp_path / "lab" / "tools").mkdir(parents=True)          # lab/ is local (never committed): make one
    (tmp_path / "lab" / "tools" / "gpu_lock.py").write_text("")
    monkeypatch.setattr(config, "PROJECT_DIR", tmp_path)
    cmd = config._gpu_lock_cmd("python3 lab/tools/gpu_lock.py")
    assert cmd[0] == "python3" and Path(cmd[1]).is_absolute() and Path(cmd[1]).name == "gpu_lock.py"
    assert config._gpu_lock_cmd("") == []
    assert config._gpu_lock_cmd("/abs/lock --flag") == ["/abs/lock", "--flag"]


# ------------------------------------------------------------------ manual starts respect blockers
def test_manual_run_refused_while_a_voice_is_unlocked(client, fake_workers):
    c = client
    lock_voices(c, "bunty", "pappu")
    record(c.root, "01_bunty")
    record(c.root, "02_pappu")
    assert c.post("/api/characters/bunty/voice/lock", json={"locked": False}).status_code == 200
    r = c.post("/api/episodes/ep1/pipeline/run", json={"stage": "process"})
    assert r.status_code == 409 and "locked" in r.json()["detail"]
    assert c.post("/api/episodes/ep1/pipeline/retry", json={"stage": "process"}).status_code == 409
    director.request("ep1", "process")                       # a request left from before the unlock
    assert director.tick(time.time() + 100) == []
    assert not runtime.jobs().list(episode="ep1", active_only=True)


# ------------------------------------------------------------------ running job visible even when a card above is not done
def test_running_convert_shows_with_stop_after_a_voice_is_unlocked(ready):
    c, fw = ready
    record(c.root, "01_bunty")
    t = record(c.root, "02_pappu").stat().st_mtime
    tick_wait(t + 1.5)
    fw.set("hold_convert")
    director.tick(t + 2)
    c.post("/api/characters/bunty/voice/lock", json={"locked": False})
    p = c.get("/api/episodes/ep1/pipeline").json()
    assert p["sections"]["cast"]["state"] != "done"
    assert p["sections"]["process"]["state"] == "running"
    fw.set("hold_convert", False)
    wait_idle()


# ------------------------------------------------------------------ edit lines: renumber in the same request
def test_put_with_renumber_refused_while_busy_writes_nothing(ready):
    c, fw = ready
    t = record(c.root, "01_bunty").stat().st_mtime
    fw.set("hold_clean")
    director.tick(t + 1.5)
    before = (c.root / "episodes" / "ep1.yaml").read_text()
    ep = c.get("/api/episodes/ep1").json()["episode"]
    ep["shots"][1]["speaker"] = "bunty"                      # 02_pappu is now bunty's: needs renumbering
    r = c.put("/api/episodes/ep1?renumber=true", json=ep)
    assert r.status_code == 409
    assert (c.root / "episodes" / "ep1.yaml").read_text() == before
    fw.set("hold_clean", False)
    wait_idle()
    r = c.put("/api/episodes/ep1?renumber=true", json=ep)
    assert r.status_code == 200 and r.json()["renamed"] == {"02_pappu": "02_bunty"}
    saved = c.get("/api/episodes/ep1").json()
    assert [s["id"] for s in saved["episode"]["shots"] if s.get("speaker")] == ["01_bunty", "02_bunty"]


# ------------------------------------------------------------------ derived whisper follows the normal voice
def test_new_normal_voice_replaces_a_whisper_made_from_the_old_one(client, monkeypatch, installed_envs):
    c = client
    root = c.root
    write_wav(root / "voices" / "bunty.wav", freq=300)
    write_wav(root / "voices" / "bunty__whisper.wav", freq=900)
    store.save_voice_meta("bunty", style="whisper", source="whisperize", speaker=None, text=None, seed=None)
    made = []
    monkeypatch.setattr(tasks, "whisperize_job", lambda cid: (lambda job: made.append(cid) or {"message": "ok"}))
    with open(write_wav(root / "new.wav", freq=500), "rb") as f:
        r = c.post("/api/characters/bunty/voice/upload", files={"file": ("new.wav", f.read())},
                   data={"permission": "true"})
    assert r.status_code == 200 and r.json()["remade"] == ["whisper"]
    assert not (root / "voices" / "bunty__whisper.wav").exists()
    assert list((root / "voices" / ".backup").glob("bunty__whisper_*.wav"))
    assert store.voice_for_line("bunty", "whisper")[1] == "normal"
    wait_idle()
    assert made == ["bunty"]                                   # made again from the new voice


def test_uploaded_whisper_is_kept_when_the_normal_voice_changes(client):
    c = client
    root = c.root
    write_wav(root / "voices" / "bunty.wav", freq=300)
    with open(write_wav(root / "w.wav", freq=900), "rb") as f:
        assert c.post("/api/characters/bunty/voice/upload?style=whisper", files={"file": ("w.wav", f.read())},
                      data={"permission": "true"}).status_code == 200
    with open(write_wav(root / "n.wav", freq=500), "rb") as f:
        r = c.post("/api/characters/bunty/voice/upload", files={"file": ("n.wav", f.read())},
                   data={"permission": "true"})
    assert r.json()["remade"] == [] and (root / "voices" / "bunty__whisper.wav").exists()


# ------------------------------------------------------------------ video migration
def test_migration_prefers_the_exact_episode_name(client):
    root = client.root
    for ep in ("x", "x_clean"):
        (root / "episodes" / f"{ep}.yaml").write_text(yaml.safe_dump({"format": 1, "id": ep, "shots": []}))
    (root / "videos").mkdir(exist_ok=True)
    (root / "videos" / "x_clean.mp4").write_bytes(b"x_clean uncensored")
    (root / "videos" / "x.mp4").write_bytes(b"x uncensored")
    store.migrate_videos()
    assert (root / "videos" / "x_clean" / "uncensored.mp4").read_bytes() == b"x_clean uncensored"
    assert (root / "videos" / "x" / "uncensored.mp4").read_bytes() == b"x uncensored"
    assert not (root / "videos" / "x" / "clean.mp4").exists()


# ------------------------------------------------------------------ local-only API
def test_cross_site_requests_and_foreign_hosts_are_refused(client):
    c = client
    record(c.root, "01_bunty")
    evil = {"Origin": "https://evil.example"}
    with open(write_wav(c.root / "t.wav"), "rb") as f:
        blob = f.read()
    assert c.post("/api/episodes/ep1/recordings/01_bunty", files={"file": ("t.wav", blob)},
                  headers=evil).status_code == 403
    assert c.post("/api/episodes/ep1/renumber", headers=evil).status_code == 403
    assert c.post("/api/episodes/ep1/renumber", headers={"Origin": "null"}).status_code == 403
    assert c.post("/api/episodes/ep1/renumber", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.get("/api/health", headers={"Host": "attacker.rebind.example"}).status_code == 403
    assert c.get("/api/health", headers={"Host": "attacker.example:8765"}).status_code == 403
    # the local UI, server-side calls (no Origin) and plain reads still work
    for origin in ("http://127.0.0.1:8501", "http://localhost:8601", "http://[::1]:8501"):
        assert c.post("/api/episodes/ep1/renumber", headers={"Origin": origin}).status_code == 200, origin
    assert c.post("/api/episodes/ep1/renumber").status_code == 200
    assert c.get("/api/health", headers={"Host": "127.0.0.1:8765"}).status_code == 200
    assert c.get("/api/health", headers={"Host": "localhost"}).status_code == 200
    assert c.get("/api/health", headers={"Host": "[::1]:8765"}).status_code == 200
    assert c.get("/api/health", headers=evil).status_code == 200   # reads: the browser cannot see them (no CORS)
