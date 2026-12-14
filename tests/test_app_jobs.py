import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import ROOT  # noqa: E402,F401

from app.api.jobs import JobError, JobManager  # noqa: E402


def test_success_lifecycle(tmp_path):
    m = JobManager(tmp_path)

    def fn(job):
        job.log("hello from job")
        job.progress(0.5, "half")
        return {"message": "all good", "value": 42}

    d = m.submit("test", fn, queue_name="render", title="T", episode="ep1")
    assert d["status"] == "queued"
    d = m.wait(d["id"], 5)
    assert d["status"] == "done" and d["progress"] == 1.0 and d["result"]["value"] == 42
    assert d["message"] == "all good"
    on_disk = json.loads((tmp_path / f"{d['id']}.json").read_text())
    assert on_disk["status"] == "done"
    assert "hello from job" in m.log_tail(d["id"])
    assert m.list(episode="ep1")[0]["id"] == d["id"]


def test_failure_has_readable_error_and_traceback(tmp_path):
    m = JobManager(tmp_path)
    d1 = m.wait(m.submit("t", lambda j: (_ for _ in ()).throw(JobError("Voice missing for bunty")))["id"], 5)
    assert d1["status"] == "failed" and d1["message"] == "Voice missing for bunty"

    def boom(job):
        raise ValueError("kaboom")
    d2 = m.wait(m.submit("t", boom)["id"], 5)
    assert d2["status"] == "failed" and "kaboom" in d2["message"]
    assert "Traceback" in m.log_tail(d2["id"])


def test_subprocess_output_logged_and_exit_code(tmp_path):
    m = JobManager(tmp_path)
    seen = []

    def fn(job):
        code = job.run([sys.executable, "-c", "print('PROGRESS 1/2 a'); print('line two')"], on_line=seen.append)
        if code:
            raise JobError("bad")
    d = m.wait(m.submit("t", fn, queue_name="gpu")["id"], 10)
    assert d["status"] == "done"
    assert seen == ["PROGRESS 1/2 a", "line two"]
    assert "line two" in m.log_tail(d["id"])


def test_cancel_running_subprocess(tmp_path):
    m = JobManager(tmp_path)

    def fn(job):
        job.run([sys.executable, "-c", "import time; time.sleep(30)"])
    d = m.submit("t", fn, queue_name="gpu")
    for _ in range(100):
        if m.get(d["id"]).data["status"] == "running":
            break
        time.sleep(0.05)
    m.cancel(d["id"])
    d = m.wait(d["id"], 10)
    assert d["status"] == "cancelled"


def test_queue_runs_one_at_a_time_and_cancel_queued(tmp_path):
    m = JobManager(tmp_path)
    order = []

    def slow(job):
        order.append("a-start")
        time.sleep(0.3)
        order.append("a-end")
    a = m.submit("t", slow, queue_name="gpu")
    b = m.submit("t", lambda j: order.append("b"), queue_name="gpu")
    c = m.submit("t", lambda j: order.append("c"), queue_name="gpu")
    m.cancel(c["id"])
    m.wait(a["id"], 5)
    m.wait(b["id"], 5)
    assert order == ["a-start", "a-end", "b"]
    assert m.get(c["id"]).data["status"] == "cancelled"


def test_restart_marks_unfinished_as_failed(tmp_path):
    (tmp_path / "old.json").write_text(json.dumps({"id": "old", "status": "running", "kind": "convert",
                                                   "created": 1, "progress": 0.3}))
    m = JobManager(tmp_path)
    d = m.get("old").data
    assert d["status"] == "failed" and "restarted" in d["message"]


def test_gpu_lock_cmd_wraps_only_gpu_queue(tmp_path, monkeypatch):
    """config.GPU_LOCK_CMD is put in front of gpu-queue subprocesses (e.g. lab/tools/gpu_lock.py)."""
    from app.api import config
    wrapper = tmp_path / "wrap.py"
    wrapper.write_text("import subprocess, sys\nprint('WRAPPED', flush=True)\nsys.exit(subprocess.call(sys.argv[1:]))\n")
    monkeypatch.setattr(config, "GPU_LOCK_CMD", [sys.executable, str(wrapper)])
    m = JobManager(tmp_path / "jobs")
    out = {}

    def fn(job, q):
        seen = []
        code = job.run([sys.executable, "-c", "print('inner')"], on_line=seen.append)
        out[q] = (code, seen)
    for q in ("gpu", "audio"):
        m.wait(m.submit("t", lambda j, q=q: fn(j, q), queue_name=q)["id"], 10)
    assert out["gpu"] == (0, ["WRAPPED", "inner"])
    assert out["audio"] == (0, ["inner"])


def test_gpu_lock_wait_is_shown_until_first_output(tmp_path, monkeypatch):
    from app.api import config
    wrapper = tmp_path / "wrap.py"
    wrapper.write_text("import subprocess, sys, time\ntime.sleep(0.6)\nsys.exit(subprocess.call(sys.argv[1:]))\n")
    monkeypatch.setattr(config, "GPU_LOCK_CMD", [sys.executable, str(wrapper)])
    m = JobManager(tmp_path / "jobs")
    seen = {}

    def fn(job):
        job.progress(message="Converting")
        import threading
        t = threading.Timer(0.3, lambda: seen.setdefault("during", job.data["message"]))
        t.start()
        job.run([sys.executable, "-c", "print('loading')"])
        seen["after"] = job.data["message"]
    m.wait(m.submit("t", fn, queue_name="gpu")["id"], 10)
    assert seen == {"during": "Waiting for the GPU", "after": "Converting"}
