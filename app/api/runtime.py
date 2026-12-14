"""Process-wide singletons shared by the API, the pipeline and the Director (no FastAPI imports here)."""
from __future__ import annotations

import threading
from pathlib import Path

from .config import settings
from .jobs import JobManager

_jobs: JobManager | None = None
_lock = threading.Lock()
_listeners: list = []


def jobs() -> JobManager:
    global _jobs
    with _lock:
        if _jobs is None or _jobs.dir != settings.jobs:
            _jobs = JobManager(settings.jobs)
            for fn in _listeners:
                _jobs.add_listener(fn)
        return _jobs


def add_job_listener(fn) -> None:
    """Register fn(job_data) on the current and every future JobManager."""
    with _lock:
        if fn not in _listeners:
            _listeners.append(fn)
        if _jobs is not None:
            _jobs.add_listener(fn)


def reset(root: Path) -> None:
    """Point everything at another data root (tests)."""
    global _jobs
    with _lock:
        settings.root = Path(root).resolve()
        _jobs = None
