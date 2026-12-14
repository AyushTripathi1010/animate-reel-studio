"""Background jobs: one worker thread per queue.

Queues: "gpu" (Svara voice + Seed-VC convert + MossFormer2: never run two models at once), "audio"
(cleaning takes, light CPU work), "render", "setup".
Each job writes jobs/<id>.json (status, progress, message, timestamps, result) and jobs/<id>.log.
On restart, old jobs are loaded read-only; ones that were queued/running are marked failed with
"interrupted": true, and a worker process they left behind (pid recorded in "pgid") is killed, so two model
jobs never run at once after a crash. shutdown() (API exit) kills every running worker process group.
History is pruned at load (config.JOB_KEEP newest, nothing older than JOB_KEEP_DAYS).
Listeners added with add_listener(fn) are called with a copy of the job data after every job finishes.
"""
from __future__ import annotations

import collections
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

QUEUES = ("gpu", "audio", "render", "setup")
FINAL = {"done", "failed", "cancelled"}
TQDM_RE = re.compile(r"^\s*\d{1,3}%\|")  # tqdm progress-bar updates: kept out of the log except 100%


def is_active(d: dict) -> bool:
    """Queued or running, or finished but its finish listeners have not run yet."""
    return d.get("status") not in FINAL or d.get("notified") is False


class Cancelled(Exception):
    pass


def _killpg(pid: int, sig: int = signal.SIGTERM) -> bool:
    try:
        os.killpg(pid, sig)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        return False


def _cmd_tag(cmd: list) -> str:
    """The worker script of a command (identifies a left-behind process after a restart)."""
    for c in cmd:
        name = Path(str(c)).name
        if name.endswith(".py") or name in ("iso", "setup.sh"):
            return name
    return Path(str(cmd[-1])).name if cmd else ""


def _same_process(pid: int, tag: str) -> bool:
    """True when process `pid` still runs the command tagged `tag` (guards against pid reuse)."""
    if not pid or not tag:
        return False
    try:
        out = subprocess.run(["ps", "-o", "command=", "-p", str(int(pid))], capture_output=True, text=True,
                             timeout=5).stdout
    except Exception:  # noqa: BLE001
        return False
    return tag in out


class JobError(Exception):
    """Expected failure with a user readable message (no traceback in the log)."""


class Job:
    def __init__(self, mgr: "JobManager", data: dict):
        self.mgr = mgr
        self.data = data
        self.cancel_event = threading.Event()
        self.proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.tail: collections.deque[str] = collections.deque(maxlen=40)  # last output lines (error mapping)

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
        """Run a subprocess, stream its output to the log, honour cancel. Returns exit code.
        On the gpu queue the command is wrapped in config.GPU_LOCK_CMD (when set)."""
        from . import config
        waiting_msg = None
        if self.data.get("queue") == "gpu" and config.GPU_LOCK_CMD:
            cmd = [*config.GPU_LOCK_CMD, *cmd]
            prev_msg, waiting_msg = self.data.get("message"), "Waiting for the GPU"
            self.progress(message=waiting_msg)  # until the command prints its first line
        self.log("$", " ".join(str(c) for c in cmd))
        self.proc = subprocess.Popen([str(c) for c in cmd], cwd=str(cwd) if cwd else None,
                                     env={**os.environ, **(env or {})}, stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, text=True, bufsize=1,
                                     start_new_session=True)
        proc = self.proc
        # remembered so a restart can kill a worker this process left behind (see _load_history)
        self.data["pgid"] = proc.pid
        self.data["pg_cmd"] = _cmd_tag(cmd)
        self.save()
        # the timeout counts from when the command really starts: time spent waiting for the GPU lock
        # (another model job holds it) does not count, up to config.GPU_LOCK_MAX_WAIT_S
        clock = {"start": time.time(), "waiting": bool(waiting_msg)}

        def timed_out() -> bool:
            if clock["waiting"]:
                return time.time() - clock["start"] > config.GPU_LOCK_MAX_WAIT_S
            return bool(timeout) and time.time() - clock["start"] > timeout

        def watchdog():
            while proc.poll() is None:
                if self.cancel_event.is_set() or timed_out():
                    _killpg(proc.pid)
                    return
                time.sleep(0.3)

        threading.Thread(target=watchdog, daemon=True).start()
        assert proc.stdout is not None
        try:
            for raw in proc.stdout:
                # tqdm progress bars use \r: keep only the last segment to avoid giant logs
                line = raw.rstrip("\n").split("\r")[-1]
                if waiting_msg and not line.startswith("[gpu_lock]"):
                    if self.data.get("message") == waiting_msg:
                        self.data["message"] = prev_msg
                    waiting_msg = None
                    clock.update(start=time.time(), waiting=False)
                if line.strip():
                    self.tail.append(line)
                    if not TQDM_RE.match(line) or line.lstrip().startswith("100%"):
                        self.log(line)
                    if on_line:
                        try:
                            on_line(line)
                        except Cancelled:
                            raise
                        except Exception:  # noqa: BLE001
                            pass
            code = proc.wait()
        except BaseException:
            _killpg(proc.pid)  # never leave the worker running when the job ends early
            proc.wait()
            raise
        finally:
            self.proc = None
            self.data.pop("pgid", None)
            self.data.pop("pg_cmd", None)
        if code < 0:
            self.log(f"process ended by signal {-code} (exit {code})")
        if self.cancel_event.is_set():
            raise Cancelled()
        if timed_out():
            raise JobError("Timed out waiting for the GPU" if clock["waiting"] else f"Timed out after {timeout:.0f}s")
        return code

    def save(self):
        self.data["updated"] = time.time()
        self.mgr._write(self.data)


class JobManager:
    def __init__(self, jobs_dir: Path, keep: int | None = None, keep_days: float | None = None):
        from . import config
        self.dir = Path(jobs_dir)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.jobs: dict[str, Job] = {}
        self.queues = {q: queue.Queue() for q in QUEUES}
        self.lock = threading.RLock()
        self.listeners: list[Callable[[dict], None]] = []
        self.keep = config.JOB_KEEP if keep is None else keep
        self.keep_days = config.JOB_KEEP_DAYS if keep_days is None else keep_days
        self._load_history()
        self.threads = []
        for q in QUEUES:
            t = threading.Thread(target=self._worker, args=(q,), daemon=True, name=f"jobs-{q}")
            t.start()
            self.threads.append(t)

    # --- persistence
    def _write(self, data: dict):
        p = self.dir / f"{data['id']}.json"
        tmp = self.dir / f".{data['id']}.{threading.get_ident()}.tmp"  # one per writer thread
        tmp.write_text(json.dumps(data, indent=1, default=str))
        os.replace(tmp, p)

    def _load_history(self):
        for t in self.dir.glob(".*.tmp"):
            t.unlink(missing_ok=True)
        loaded = []
        for p in sorted(self.dir.glob("*.json")):
            try:
                data = json.loads(p.read_text())
            except Exception:  # noqa: BLE001
                continue
            if not isinstance(data, dict) or "id" not in data or data["id"] != p.stem:
                continue
            loaded.append(data)
        loaded.sort(key=lambda d: d.get("created") or 0, reverse=True)
        cutoff = time.time() - self.keep_days * 86400
        for i, data in enumerate(loaded):
            unfinished = data.get("status") not in FINAL
            data.pop("notified", None)
            if not unfinished and (i >= self.keep or (data.get("created") or 0) < cutoff):
                for ext in (".json", ".log"):
                    (self.dir / f"{data['id']}{ext}").unlink(missing_ok=True)
                continue
            if unfinished:
                pgid = data.pop("pgid", None)
                if pgid and _same_process(pgid, data.pop("pg_cmd", "")):
                    _killpg(int(pgid))  # a worker the previous run left behind
                    data["killed_leftover"] = True
                data["status"] = "failed"
                data["interrupted"] = True
                data["message"] = "Interrupted (the app was restarted). Run it again."
                data["finished"] = time.time()
                self._write(data)
            self.jobs[data["id"]] = Job(self, data)

    def add_listener(self, fn: Callable[[dict], None]) -> None:
        """fn(job_data_copy) is called on the worker thread after each job ends (done / failed / cancelled)."""
        with self.lock:
            if fn not in self.listeners:
                self.listeners.append(fn)

    # --- API
    def submit(self, kind: str, fn: Callable[[Job], dict | None], *, queue_name: str = "render",
               title: str = "", episode: str | None = None, params: dict | None = None,
               unique: bool = False) -> dict:
        """Queue a job. unique=True: if an active job with the same (episode, kind, params.key) exists,
        return a copy of it instead (with "existing": True). The check and the submit are atomic."""
        if queue_name not in self.queues:
            raise ValueError(f"unknown queue {queue_name}")
        with self.lock:
            if unique:
                found = self.find_active(episode=episode, kind=kind, key=(params or {}).get("key"))
                if found:
                    return {**found, "existing": True}
            jid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
            now = time.time()
            data = {"id": jid, "kind": kind, "queue": queue_name, "title": title or kind, "episode": episode,
                    "params": params or {}, "status": "queued", "progress": 0.0, "message": "Waiting in line",
                    "created": now, "updated": now, "started": None, "finished": None, "result": {}}
            job = Job(self, data)
            self.jobs[jid] = job
            job.save()
        job.log(f"[{time.strftime('%H:%M:%S')}] queued {kind}: {title}")
        self.queues[queue_name].put((job, fn))
        return dict(data)

    def find_active(self, episode: str | None = None, kind: str | None = None,
                    key: str | None = None) -> dict | None:
        """Oldest queued/running job matching episode / kind / params.key (None = any), or None."""
        with self.lock:
            hits = [j.data for j in self.jobs.values() if is_active(j.data)
                    and (episode is None or j.data.get("episode") == episode)
                    and (kind is None or j.data.get("kind") == kind)
                    and (key is None or (j.data.get("params") or {}).get("key") == key)]
            hits.sort(key=lambda d: d.get("created", 0))
            return dict(hits[0]) if hits else None

    def get(self, jid: str) -> Job | None:
        with self.lock:
            return self.jobs.get(jid)

    def list(self, episode: str | None = None, kind: str | None = None, limit: int = 50,
             active_only: bool = False) -> list[dict]:
        with self.lock:
            items = [dict(j.data) for j in self.jobs.values()]
        if episode:
            items = [d for d in items if d.get("episode") == episode]
        if kind:
            items = [d for d in items if d.get("kind") == kind]
        if active_only:
            items = [d for d in items if is_active(d)]
        items.sort(key=lambda d: d.get("created", 0), reverse=True)
        return [dict(d) for d in items[:limit]]

    def cancel(self, jid: str) -> dict | None:
        with self.lock:
            job = self.jobs.get(jid)
            if not job:
                return None
            if job.data["status"] in FINAL:
                return dict(job.data)
            job.cancel_event.set()
            cancelled_queued = job.data["status"] == "queued"
            if cancelled_queued:
                job.data.update(status="cancelled", message="Cancelled before it started", finished=time.time())
                job.save()
        if cancelled_queued:
            self._notify(job)
        return dict(job.data)

    def _notify(self, job: Job) -> None:
        with self.lock:
            listeners = list(self.listeners)
        for fn in listeners:
            try:
                fn(dict(job.data))
            except Exception:  # noqa: BLE001
                job.log("listener error:", traceback.format_exc(limit=3))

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
            if d["status"] in FINAL and d.get("notified", True):
                return dict(d)
            time.sleep(0.02)
        return dict(self.jobs[jid].data)

    # --- worker
    def _worker(self, qname: str):
        q = self.queues[qname]
        while True:
            job, fn = q.get()
            with self.lock:  # cancel() takes the same lock: a job is either cancelled or started, never both
                if job.data["status"] != "queued":
                    continue
                job.data.update(status="running", started=time.time(), message="Starting", notified=False)
            try:
                job.save()
                job.log(f"[{time.strftime('%H:%M:%S')}] started")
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
            if job.data["status"] == "failed":
                from .errors import friendly
                plain = friendly(job.data["message"] + "\n" + "\n".join(job.tail))
                if plain and plain != job.data["message"]:
                    job.data["detail"] = job.data["message"]
                    job.data["message"] = plain
            job.data["finished"] = time.time()
            self._save_quiet(job)
            self._notify(job)
            job.data["notified"] = True
            self._save_quiet(job)

    @staticmethod
    def _save_quiet(job: Job) -> None:
        try:
            job.save()
        except Exception:  # noqa: BLE001  (a full disk must not kill the queue thread)
            traceback.print_exc()

    def shutdown(self, timeout: float = 5.0) -> list[str]:
        """API exit: cancel every running job and kill its worker process group. Returns the job ids."""
        with self.lock:
            running = [j for j in self.jobs.values() if j.data.get("status") == "running"]
        for j in running:
            j.cancel_event.set()
            p = j.proc
            if p is not None:
                _killpg(p.pid)
        end = time.time() + timeout
        for j in running:
            p = j.proc
            while p is not None and p.poll() is None and time.time() < end:
                time.sleep(0.05)
            if p is not None and p.poll() is None:
                _killpg(p.pid, signal.SIGKILL)
        return [j.id for j in running]
