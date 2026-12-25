"""Card 0: Fix setup. Only on the page while something is broken."""
from __future__ import annotations

import streamlit as st

from . import api, flow


def _failing(P: dict) -> list[dict]:
    s = api.cached("setup_status", 3.0, lambda: api.get("/api/setup/status"))
    # like the pipeline: optional items (the Apple voice cleaner) are neither counted nor "fixed" here
    return [i for i in s.get("items", []) if not i.get("ok") and i.get("group") not in ("voices", "optional")]


def _active_jobs() -> list[dict]:
    try:
        return api.get("/api/jobs?kind=setup&active=true&limit=10") or []
    except api.ApiError:
        return []


def _fix(items: list[dict]):
    steps = list(dict.fromkeys(i.get("fix") for i in items if i.get("fix")))
    if not steps:
        st.session_state.setdefault("_flash_err", []).append("No automatic fix · run setup.sh")
        return
    for s in steps:
        if flow.act("POST", f"/api/setup/fix/{s}") is None:
            break
    api.invalidate("setup_status")


def render(P: dict, ep, state: str, nxt, prev):
    running = state == "running" or bool(_active_jobs())

    @st.fragment(run_every=2.0 if running else None)
    def _card():
        jobs = _active_jobs()
        st_ = "running" if jobs else state
        if not jobs and running:
            api.invalidate()
            if not flow.record_active():  # never remount the recorder mid-take
                st.rerun(scope="app")
        try:
            items = _failing(P)
        except api.ApiError as e:
            items = []
            flow.err(f"Setup status: {e}")
        if not items and not jobs:
            items = [{"label": str(m) if not isinstance(m, dict) else m.get("label", "?"),
                      **(m if isinstance(m, dict) else {})} for m in flow.sec(P, "setup").get("missing") or []]
        first = items[0]["label"] if items else "Setup"
        more = f" +{len(items) - 1}" if len(items) > 1 else ""
        with flow.card("setup", st_, nxt):
            row = flow.head("setup", st_, f"{first} missing{more}" if items else "", nxt,
                            pill="Installing" if jobs else "Fix needed")
            with row:
                with st.popover("Setup details", type="tertiary", icon=":material/info:",
                                help="What is missing, and the install log while it runs"):
                    for i in items:
                        st.markdown(f"**{i.get('label')}**  \n`{i.get('detail') or i.get('key') or ''}`")
                    for j in jobs:
                        tail = (api.safe("GET", f"/api/jobs/{j['id']}?tail=25", {})[0] or {}).get("log_tail")
                        if tail:
                            st.code(tail, language=None)
            if jobs:
                j = jobs[0]
                p = float(j.get("progress") or 0)
                st.html(f'<div class="rs-prog"><span>{flow.esc(j.get("title") or "Installing")}</span>'
                        f'<small>{flow.esc(j.get("message") or "")}</small></div>'
                        f'<div class="rs-bar"><span style="width:{max(3, int(p * 100))}%"></span></div>')
            else:
                flow.hint("setup", "Something the studio needs is missing on this Mac. Fix setup installs it by "
                                   "itself (it can take a few minutes). Details shows what is missing.")
                if st.button("Fix setup", type="primary", icon=":material/build:", key="setup_fix",
                             help="Install what is missing. You can keep working while it runs."):
                    _fix(items)
                    st.rerun(scope="app")
                flow.flash_errors()
    _card()
