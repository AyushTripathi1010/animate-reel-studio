"""Background jobs: one worker thread per queue.

Queues: "gpu" (Svara voice + Seed-VC convert: never run two models at once), "render", "setup".
Each job writes jobs/<id>.json (status, progress, message, timestamps, result) and jobs/<id>.log.
On restart, old jobs are loaded read-only; ones that were queued/running are marked failed.
"""
from __future__ import annotations

import json
import os
import queue
import re
import signal
import subprocess
import threading
import time
import traceback
import uuid
from pathlib import Path
from typing import Callable

QUEUES = ("gpu", "render", "setup")
FINAL = {"done", "failed", "cancelled"}
TQDM_RE = re.compile(r"^\s*\d{1,3}%\|")  # tqdm progress-bar updates: kept out of the log except 100%


class Cancelled(Exception):
    pass


class JobError(Exception):
    """Expected failure with a user readable message (no traceback in the log)."""


class Job:
    def __init__(self, mgr: "JobManager", data: dict):
        self.mgr = mgr
        self.data = data
        self.cancel_event = threading.Event()
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    @property
    def id(self) -> str:
        return self.data["id"]

    @property
    def log_path(self) -> Path:
        return self.mgr.dir / f"{self.id}.log"

    # --- used by job functions
    def log(self, *parts):
        line = " ".join(str(p) for p in parts)
        with self._lock, open(self.log_path, "a", encoding="utf-8") as f:
            f.write(line.rstrip("\n") + "\n")

    def progress(self, p: float | None = None, message: str | None = None):
        if p is not None:
            self.data["progress"] = max(0.0, min(1.0, float(p)))
        if message is not None:
            self.data["message"] = str(message)[:300]
        self.save()
        self.check_cancel()

    def check_cancel(self):
        if self.cancel_event.is_set():
            raise Cancelled()

    def set_result(self, **kw):
        self.data.setdefault("result", {}).update(kw)
        self.save()

    def run(self, cmd: list[str], cwd: Path | None = None, env: dict | None = None,
            on_line: Callable[[str], None] | None = None, timeout: float | None = None) -> int:
        """Run a subprocess, stream its output to the log, honour cancel. Returns exit code."""
        self.log("$", " ".join(str(c) for c in cmd))
        self.proc = subprocess.Popen([str(c) for c in cmd], cwd=str(cwd) if cwd else None,
                                     env={**os.environ, **(env or {})}, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1,
                                     start_new_session=True)
        start = time.time()

        def watchdog():
            while self.proc and self.proc.poll() is None:
                if self.cancel_event.is_set() or (timeout and time.time() - start > timeout):
                    try:
                        os.killpg(self.proc.pid, signal.SIGTERM)
                    except Exception:  # noqa: BLE001
                        pass
                    return
                time.sleep(0.3)

        threading.Thread(target=watchdog, daemon=True).start()
        assert self.proc.stdout is not None
        for raw in self.proc.stdout:
            # tqdm progress bars use \r: keep only the last segment to avoid giant logs
            line = raw.rstrip("\n").split("\r")[-1]
            if line.strip():
                if not TQDM_RE.match(line) or line.lstrip().startswith("100%"):
                    self.log(line)
                if on_line:
                    try:
                        on_line(line)
                    except Cancelled:
                        raise
                    except Exception:  # noqa: BLE001
                        pass
        code = self.proc.wait()
        self.proc = None
        if self.cancel_event.is_set():
            raise Cancelled()
        if timeout and time.time() - start > timeout:
            raise JobError(f"Timed out after {timeout:.0f}s")
        return code

    def save(self):
        self.data["updated"] = time.time()
        self.mgr._write(self.data)


class JobManager:
    def __init__(self, jobs_dir: Path):
        self.dir = Path(jobs_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, Job] = {}
        self.queues = {q: queue.Queue() for q in QUEUES}
        self.lock = threading.Lock()
        self._load_history()
        self.threads = []
        for q in QUEUES:
            t = threading.Thread(target=self._worker, args=(q,), daemon=True, name=f"jobs-{q}")
            t.start()
            self.threads.append(t)

    # --- persistence
    def _write(self, data: dict):
        p = self.dir / f"{data['id']}.json"
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=1, default=str))
        os.replace(tmp, p)

    def _load_history(self):
        for p in sorted(self.dir.glob("*.json")):
            try:
                data = json.loads(p.read_text())
            except Exception:  # noqa: BLE001
                continue
            if "id" not in data:
                continue
            if data.get("status") not in FINAL:
                data["status"] = "failed"
                data["message"] = "Interrupted (the app was restarted). Run it again."
                self._write(data)
            self.jobs[data["id"]] = Job(self, data)

    # --- API
    def submit(self, kind: str, fn: Callable[[Job], dict | None], *, queue_name: str = "render",
               title: str = "", episode: str | None = None, params: dict | None = None) -> dict:
        if queue_name not in self.queues:
            raise ValueError(f"unknown queue {queue_name}")
        jid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        now = time.time()
        data = {"id": jid, "kind": kind, "queue": queue_name, "title": title or kind, "episode": episode,
                "params": params or {}, "status": "queued", "progress": 0.0, "message": "Waiting in line",
                "created": now, "updated": now, "started": None, "finished": None, "result": {}}
        job = Job(self, data)
        with self.lock:
            self.jobs[jid] = job
        job.save()
        job.log(f"[{time.strftime('%H:%M:%S')}] queued {kind}: {title}")
        self.queues[queue_name].put((job, fn))
        return dict(data)

    def get(self, jid: str) -> Job | None:
        return self.jobs.get(jid)

    def list(self, episode: str | None = None, kind: str | None = None, limit: int = 50,
             active_only: bool = False) -> list[dict]:
        items = [j.data for j in self.jobs.values()]
        if episode:
            items = [d for d in items if d.get("episode") == episode]
        if kind:
            items = [d for d in items if d.get("kind") == kind]
        if active_only:
            items = [d for d in items if d.get("status") not in FINAL]
        items.sort(key=lambda d: d.get("created", 0), reverse=True)
        return [dict(d) for d in items[:limit]]

    def cancel(self, jid: str) -> dict | None:
        job = self.jobs.get(jid)
        if not job:
            return None
        if job.data["status"] in FINAL:
            return dict(job.data)
        job.cancel_event.set()
        if job.data["status"] == "queued":
            job.data.update(status="cancelled", message="Cancelled before it started", finished=time.time())
            job.save()
        return dict(job.data)

    def log_tail(self, jid: str, lines: int = 40) -> str:
        p = self.dir / f"{jid}.log"
        if not p.exists():
            return ""
        with open(p, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 200_000))
            text = f.read().decode("utf-8", "replace")
        return "\n".join(text.splitlines()[-lines:])

    def wait(self, jid: str, timeout: float = 30) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            d = self.jobs[jid].data
            if d["status"] in FINAL:
                return dict(d)
            time.sleep(0.05)
        return dict(self.jobs[jid].data)

    # --- worker
    def _worker(self, qname: str):
        q = self.queues[qname]
        while True:
            job, fn = q.get()
            if job.data["status"] != "queued":
                continue
            job.data.update(status="running", started=time.time(), message="Starting")
            job.save()
            job.log(f"[{time.strftime('%H:%M:%S')}] started")
            try:
                result = fn(job)
                if result:
                    job.data.setdefault("result", {}).update(result)
                job.data.update(status="done", progress=1.0,
                                message=job.data.get("result", {}).get("message") or "Finished")
                job.log(f"[{time.strftime('%H:%M:%S')}] done")
            except Cancelled:
                job.data.update(status="cancelled", message="Cancelled")
                job.log("cancelled by user")
            except JobError as e:
                job.data.update(status="failed", message=str(e)[:500])
                job.log("ERROR:", e)
            except Exception as e:  # noqa: BLE001
                job.data.update(status="failed", message=f"{type(e).__name__}: {e}"[:500])
                job.log(traceback.format_exc())
            job.data["finished"] = time.time()
            job.save()
