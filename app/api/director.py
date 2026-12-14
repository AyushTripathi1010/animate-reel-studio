"""Autopilot: starts clean / convert / render jobs by itself when their inputs are ready.

One daemon thread (started by the API lifespan; REEL_DIRECTOR=0 disables it; tests call tick(now)).
It wakes every second or when kick(ep) is called (API changes, job finished).
Rules (docs/STUDIO_SPEC.md 4.3 + decisions): clean a take once it is 1 s old; convert after 15 s with no new
take, at once when every line is recorded, or on "Start now"; render when every line is fresh and the
inputs settled for 3 s. Never two jobs of a kind per episode (coalesced, never a 409). Failures are
remembered per input fingerprint (no automatic retry); a new take, /retry or /run clears that.
"""
from __future__ import annotations

import os
import threading
import time
import traceback

from . import pipeline, records, store, tasks
from .pipeline import REQ_LOCK, RUN_REQUESTS
from .runtime import add_job_listener, jobs

_event = threading.Event()
_tick_lock = threading.RLock()
_thread: threading.Thread | None = None
_stop = threading.Event()
_dirty: set[str] = set()
log: list[str] = []  # last few director errors (for debugging)


def enabled() -> bool:
    return os.environ.get("REEL_DIRECTOR", "1") != "0"


def kick(ep: str | None = None) -> None:
    """Something changed: re-check (soon) the episode."""
    if ep:
        _dirty.add(ep)
    _event.set()


def request(ep: str, stage: str, lines: list[str] | None = None) -> None:
    """Manual start of a stage (POST /pipeline/run): the Director runs it once, as if Autopilot were on."""
    with REQ_LOCK:
        r = RUN_REQUESTS.setdefault(ep, {})
        if stage == "process":
            prev = r.get("process")
            if prev is not None and prev.get("lines") is not None and lines is not None:
                lines = sorted(set(prev["lines"]) | set(lines))
            elif prev is not None and prev.get("lines") is None:
                lines = None
            r["process"] = {"lines": lines}
            r["now"] = True
        elif stage == "render":
            r["render"] = {}


def cancel_requests(ep: str, stages: tuple[str, ...] = ("process", "render")) -> None:
    with REQ_LOCK:
        r = RUN_REQUESTS.get(ep)
        if r:
            for s in stages:
                r.pop(s, None)
            if "process" in stages:
                r.pop("now", None)


def episodes_to_check() -> list[str]:
    st = records.load_state()
    on = {ep for ep, a in (st.get("autopilot") or {}).items() if isinstance(a, dict) and a.get("on")}
    with REQ_LOCK:
        req = {ep for ep, r in RUN_REQUESTS.items() if r.get("process") is not None or r.get("render") is not None}
    return sorted(on | req)


def tick(now: float | None = None) -> list[dict]:
    """One pass over every episode with Autopilot on or a manual start pending. Returns submitted jobs."""
    now = time.time() if now is None else now
    out = []
    for ep in episodes_to_check():
        try:
            out += tick_episode(ep, now)
        except store.NotFound:
            records.update_state(lambda st: (st.get("autopilot") or {}).pop(ep, None))
            cancel_requests(ep)
        except Exception:  # noqa: BLE001
            log.append(traceback.format_exc(limit=5))
            del log[:-20]
    return out


def tick_episode(ep: str, now: float | None = None) -> list[dict]:
    now = time.time() if now is None else now
    submitted = []
    with _tick_lock:
        A = pipeline.analyse(ep, now)
        D = A["decide"]
        data = A["data"]
        if data is None:
            raise store.NotFound(ep)
        mgr = jobs()
        if D["clean"]:
            items = tasks.plan_clean(ep, data, D["clean"])
            if items:
                j = mgr.submit("clean", tasks.clean_job(ep, items), queue_name=tasks.clean_queue(items),
                               title=f"Clean {len(items)} take(s) of {ep}", episode=ep, unique=True,
                               params={"lines": [i["id"] for i in items],
                                       "fp": {i["id"]: f"{i['fp']['src_sha1']}:{i['fp']['cfg_hash']}"
                                              for i in items}})
                if not j.get("existing"):
                    submitted.append(j)
        if D["convert"]:
            plan = tasks.plan_convert(ep, data, D["convert"], force=False, only_usable=True)
            items = plan["todo"]
            if items:
                j = mgr.submit("convert", tasks.convert_job(ep, items), queue_name="gpu",
                               title=f"Convert {len(items)} line(s) of {ep}", episode=ep, unique=True,
                               params={"lines": [i["id"] for i in items],
                                       "fp": {i["id"]: i["fp_hash"] for i in items},
                                       "speakers": sorted({i["speaker"] for i in items}),
                                       "engines": sorted({i["engine"] for i in items})})
                if not j.get("existing"):
                    submitted.append(j)
            with REQ_LOCK:
                (RUN_REQUESTS.get(ep) or {}).pop("now", None)
        if D["render"]:
            j = mgr.submit("render", tasks.render_job(ep, D["render"]), queue_name="render",
                           title=f"Render {ep} ({', '.join(D['render'])})", episode=ep, unique=True,
                           params={"variants": D["render"], "audio": "converted", "fp": A["render_fp"]})
            if not j.get("existing"):
                submitted.append(j)
            with REQ_LOCK:
                (RUN_REQUESTS.get(ep) or {}).pop("render", None)
        # a manual start is finished once its stage has nothing left to do
        with REQ_LOCK:
            r = RUN_REQUESTS.get(ep)
            if r is not None:
                if "process" in r and not D["process_left"] and not submitted:
                    r.pop("process", None)
                    r.pop("now", None)
                if "render" in r and not D["render_left"]:
                    r.pop("render", None)
                if not r:
                    RUN_REQUESTS.pop(ep, None)
    return submitted


# ------------------------------------------------------------------ job finished hook
def on_job_finished(d: dict) -> None:
    """Remember failures per input fingerprint (no automatic retry), then re-check the episode."""
    ep = d.get("episode")
    kind = d.get("kind")
    if not ep or kind not in ("clean", "convert", "render"):
        return
    if d.get("status") == "failed" and not d.get("interrupted"):
        params, result = d.get("params") or {}, d.get("result") or {}
        msg = d.get("message") or "Failed"
        if kind in ("clean", "convert"):
            ok = set(result.get("cleaned" if kind == "clean" else "converted") or [])
            per = result.get("failed") or {}
            fps = params.get("fp") or {}
            entries = {lid: (fps.get(lid), _short(per.get(lid)) or msg) for lid in params.get("lines") or []
                       if lid not in ok and fps.get(lid)}
            records.set_failed(ep, kind, entries)
        elif params.get("fp"):
            records.set_failed(ep, "render", {"all": (params["fp"], msg)})
    kick(ep)


def _short(text: str | None) -> str | None:
    if not text:
        return None
    from .errors import friendly
    return friendly(text) or text[:200]


# ------------------------------------------------------------------ stop / resume / autopilot helpers
def stop(ep: str, stages: tuple[str, ...] = ("process", "render"), wait_s: float = 10.0) -> dict:
    """Cancel the episode's jobs for these stages and pause them at their current inputs.
    The pause fingerprint is taken after the cancelled jobs have ended (a worker can still finish an item in
    the moment before it is killed), and no new job can start in between (the Director's tick lock)."""
    kinds = {"process": ("clean", "convert"), "render": ("render",)}
    cancel_requests(ep, stages)
    cancelled = []
    mgr = jobs()
    with _tick_lock:
        for st in stages:
            for k in kinds[st]:
                for d in mgr.list(episode=ep, kind=k, active_only=True, limit=50):
                    mgr.cancel(d["id"])
                    cancelled.append(d["id"])
        for jid in cancelled:
            mgr.wait(jid, wait_s)
        A = pipeline.analyse(ep)

        def fn(state):
            p = state.setdefault("paused", {})
            for st in stages:
                fp = A["process_fp"] if st == "process" else A["render_fp"]
                if fp:
                    p[f"{ep}:{st}"] = fp
        records.update_state(fn)
    return {"cancelled": cancelled, "paused": list(stages)}


def resume(ep: str, stages: tuple[str, ...] = ("process", "render"), lines: list[str] | None = None) -> None:
    def fn(state):
        p = state.setdefault("paused", {})
        for st in stages:
            p.pop(f"{ep}:{st}", None)
    records.update_state(fn)
    for st in stages:
        if st == "process":
            records.clear_failed(ep, "clean", lines)
            records.clear_failed(ep, "convert", lines)
        else:
            records.clear_failed(ep, "render")
    kick(ep)


def autopilot_off_for_character(cid: str) -> list[str]:
    """Unlocking a voice turns Autopilot off for every episode that uses the character."""
    affected = []
    for ep in store.list_episode_ids():
        try:
            data = store.load_episode(ep)
        except Exception:  # noqa: BLE001
            continue
        uses = cid in (data.get("characters") or []) or any(
            s.get("speaker") == cid for s in data.get("shots") or [] if isinstance(s, dict))
        if uses:
            affected.append(ep)
    if affected:
        def fn(state):
            a = state.setdefault("autopilot", {})
            for ep in affected:
                if ep in a and isinstance(a[ep], dict):
                    a[ep]["on"] = False
        records.update_state(fn)
        for ep in affected:
            cancel_requests(ep)
    return affected


# ------------------------------------------------------------------ thread
def _loop():
    while not _stop.is_set():
        _event.wait(1.0)
        _event.clear()
        _dirty.clear()
        try:
            tick()
        except Exception:  # noqa: BLE001
            log.append(traceback.format_exc(limit=5))
            del log[:-20]


def install_listener() -> None:
    add_job_listener(on_job_finished)


def start() -> bool:
    """Start the Director thread (idempotent). Returns False when disabled by REEL_DIRECTOR=0."""
    global _thread
    install_listener()
    if not enabled():
        return False
    if _thread is None or not _thread.is_alive():
        _stop.clear()
        _thread = threading.Thread(target=_loop, daemon=True, name="director")
        _thread.start()
    return True


def shutdown() -> None:
    _stop.set()
    _event.set()
