"""Shared helpers for the Streamlit pages. The UI only talks to the API over HTTP."""
from __future__ import annotations

import os
import time

import requests
import streamlit as st

API = os.environ.get("REEL_API", "http://127.0.0.1:8765")
TIMEOUT = 60


class ApiError(Exception):
    def __init__(self, msg, status=None, data=None):
        super().__init__(msg)
        self.status = status
        self.data = data or {}


def call(method: str, path: str, *, quiet: bool = False, timeout: float = TIMEOUT, **kw):
    """Call the API. Returns parsed JSON (or bytes for binary). On error shows st.error (unless quiet)
    and returns None."""
    try:
        r = requests.request(method, API + path, timeout=timeout, **kw)
    except requests.ConnectionError:
        if not quiet:
            st.error("The Reel Studio engine room (API) is not running. Close this tab and start the app "
                     "again with run.sh.", icon=":material/power_off:")
        return None
    except requests.Timeout:
        if not quiet:
            st.error("The API took too long to answer. Try again in a moment.")
        return None
    if r.status_code >= 400:
        try:
            data = r.json()
        except ValueError:
            data = {"detail": r.text[:500]}
        if not quiet:
            msg = data.get("detail") if isinstance(data.get("detail"), str) else str(data.get("detail"))
            st.error(msg or f"Error {r.status_code}")
            if data.get("errors"):
                st.markdown("\n".join(f"- {e}" for e in data["errors"][:40]))
        return None
    ctype = r.headers.get("content-type", "")
    if "application/json" in ctype:
        return r.json()
    return r.content


def get(path, **kw):
    return call("GET", path, **kw)


def post(path, **kw):
    return call("POST", path, **kw)


def put(path, **kw):
    return call("PUT", path, **kw)


def delete(path, **kw):
    return call("DELETE", path, **kw)


def media_url(path: str, bust: float | None = None) -> str:
    return f"{API}{path}" + (f"?v={int(bust)}" if bust else "")


def page(title: str, intro: str = "", icon: str = ":material/movie:"):
    st.set_page_config(page_title=f"{title} - Reel Studio", page_icon=icon, layout="wide")
    st.title(title)
    if intro:
        st.caption(intro)
    return sidebar()


def sidebar() -> str | None:
    """Episode picker shared by all pages (st.session_state['episode'])."""
    with st.sidebar:
        st.markdown("### Reel Studio")
        eps = get("/api/episodes", quiet=True)
        if eps is None:
            st.warning("API not reachable")
            return st.session_state.get("episode")
        ids = [e["id"] for e in eps]
        if not ids:
            st.info("No episodes yet. Create one on the Episodes page.")
            st.session_state["episode"] = None
            return None
        cur = st.session_state.get("episode")
        if cur not in ids:
            cur = ids[0]
        labels = {e["id"]: f"{e.get('title') or e['id']}  ({e['id']})" for e in eps}
        choice = st.selectbox("Current episode", ids, index=ids.index(cur), format_func=lambda i: labels[i],
                              key="_episode_picker")
        st.session_state["episode"] = choice
        info = next(e for e in eps if e["id"] == choice)
        if info.get("ok"):
            st.caption(f"{info.get('genre')} / {info.get('language')} - {info.get('lines', 0)} lines, "
                       f"{info.get('recorded', 0)} recorded, {info.get('converted', 0)} converted")
        else:
            st.caption(f"Problem: {info.get('error')}")
        active = get("/api/jobs?active=true&limit=5", quiet=True) or []
        if active:
            st.markdown("**Working on:**")
            for j in active:
                st.caption(f"{j['title']}: {int(j['progress'] * 100)}% {j['message']}")
    return choice


def need_episode(ep):
    if not ep:
        st.info("Pick or create an episode first (Episodes page).")
        st.stop()


STATUS_LABEL = {"queued": "Waiting", "running": "Working", "done": "Finished", "failed": "Failed",
                "cancelled": "Cancelled"}


def show_job(job: dict, key: str):
    status = job["status"]
    label = f"**{job['title']}** - {STATUS_LABEL.get(status, status)}"
    if status in ("queued", "running"):
        st.markdown(label)
        st.progress(float(job.get("progress") or 0), text=job.get("message") or "")
        if st.button("Cancel", key=f"cancel_{key}_{job['id']}"):
            post(f"/api/jobs/{job['id']}/cancel")
    elif status == "done":
        st.success(f"{job['title']}: {job.get('message') or 'done'}", icon=":material/check_circle:")
    elif status == "failed":
        st.error(f"{job['title']} failed: {job.get('message')}", icon=":material/error:")
    else:
        st.warning(f"{job['title']}: cancelled")
    if status in ("failed", "running", "done"):
        with st.expander("Details (log)", expanded=status == "failed"):
            full = get(f"/api/jobs/{job['id']}?tail=60", quiet=True) or {}
            st.code(full.get("log_tail") or "(empty)", language="text")


def job_panel(*, kind: str | None = None, episode: str | None = None, key: str = "jobs", limit: int = 1):
    """Shows the latest job(s) of a kind; refreshes every 2 s while something is running and
    reruns the whole page once when a job finishes (so new files show up)."""

    @st.fragment(run_every=2)
    def _panel():
        q = f"/api/jobs?limit={limit}" + (f"&kind={kind}" if kind else "") + (f"&episode={episode}" if episode else "")
        items = get(q, quiet=True) or []
        seen = st.session_state.setdefault("_job_seen", {})
        for j in items:
            show_job(j, key)
            prev = seen.get(j["id"])
            seen[j["id"]] = j["status"]
            if prev in ("queued", "running") and j["status"] in ("done", "failed", "cancelled"):
                st.rerun(scope="app")
        if not items:
            st.caption("No jobs yet.")

    _panel()


def started(resp, what="Job"):
    if resp and "job" in resp:
        st.toast(f"{what} started")
        time.sleep(0.2)
        return resp["job"]
    if resp and "id" in resp and "status" in resp:
        st.toast(f"{what} started")
        return resp
    return None


def options() -> dict:
    if "_options" not in st.session_state or not st.session_state["_options"]:
        st.session_state["_options"] = get("/api/options", quiet=True) or {}
    return st.session_state["_options"]


def opt_index(values: list, current, default=0):
    try:
        return values.index(current)
    except ValueError:
        return default
