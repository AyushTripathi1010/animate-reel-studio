"""The single Studio page: header, next strip, then the cards joined by arrows."""
from __future__ import annotations

import time  # noqa: F401

import streamlit as st

from . import api, dialogs, flow
from . import sec_episode, sec_post, sec_process, sec_record, sec_render, sec_setup, sec_voices

CARDS = {"setup": sec_setup.render, "episode": sec_episode.render, "cast": sec_voices.render,
         "record": sec_record.render, "process": sec_process.render, "render": sec_render.render,
         "publish": sec_post.render}


def episodes() -> list[dict]:
    return api.cached("episodes", 5.0, lambda: [e for e in api.get("/api/episodes") if isinstance(e, dict)])


def last_episode() -> str | None:
    def _get():
        try:
            return (api.get("/api/studio/state") or {}).get("last_episode")
        except api.ApiDown:
            raise
        except api.ApiError:
            return None
    return api.cached("studio_state", 30.0, _get)


def _remember(ep: str | None):
    if ep and st.session_state.get("_remembered") != ep:
        st.session_state["_remembered"] = ep
        try:
            api.put("/api/studio/state", json={"last_episode": ep})
        except api.ApiDown:
            raise
        except api.ApiError:
            pass


def reel_label(e: dict) -> str:
    """Switcher label: "Title · Domain label"."""
    t = e.get("title") or e["id"]
    return f"{t} · {e['domain_label']}" if e.get("domain_label") else str(t)


def reel_labels(eps: list[dict]) -> dict[str, str]:
    """{id: label}, every label unique: two reels with the same title get their id appended. The selectbox
    maps a label back to the first option that has it, so a shared label switched the page to the other reel."""
    base = {e["id"]: reel_label(e) for e in eps}
    seen: dict[str, int] = {}
    for lab in base.values():
        seen[lab] = seen.get(lab, 0) + 1

    def with_id(e: dict) -> str:   # the id right after the title, so a narrow switcher still tells them apart
        t = e.get("title") or e["id"]
        return f"{t} · {e['id']}" + (f" · {e['domain_label']}" if e.get("domain_label") else "")
    out = {e["id"]: (with_id(e) if seen[base[e["id"]]] > 1 else base[e["id"]]) for e in eps}
    if len(set(out.values())) < len(out):   # a title that already contains another reel's id: ids are unique
        out = {e["id"]: f"{e['id']} · {base[e['id']]}" for e in eps}
    return out


def pick_episode(eps: list[dict]) -> str | None:
    """Reel switcher (newest first). ?ep= in the URL wins, then the last used reel, then the newest."""
    eps = sorted(eps, key=lambda e: -float(e.get("mtime") or 0))
    ids = [e["id"] for e in eps]
    want = st.session_state.pop("_select_ep", None)
    if want in ids:
        st.session_state["ep_pick"] = want
    if not ids:
        st.session_state.pop("ep_pick", None)
        return None
    cur = st.session_state.get("ep_pick")
    if cur not in ids:
        q = st.query_params.get("ep")
        cur = q if q in ids else last_episode()
        if cur not in ids:
            cur = ids[0]
        st.session_state["ep_pick"] = cur
    labels = reel_labels(eps)
    with st.container(key="rs_picker", width=270):
        st.selectbox("Reel", ids, key="ep_pick", format_func=lambda i: labels.get(i, i),
                     label_visibility="collapsed")
    ep = st.session_state["ep_pick"]
    if st.query_params.get("ep") != ep:
        st.query_params["ep"] = ep
    return ep


def new_reel_button():
    if st.button("New reel", key="rs_new", icon=":material/add:", type="secondary"):
        dialogs.open_dialog("new_reel")


def _toggle_autopilot(ep: str):
    on = bool(st.session_state.get("rs_autopilot"))
    flow.act("PUT", f"/api/episodes/{ep}/autopilot", json={"on": on},
             ok="Autopilot on" if on else "Autopilot off")


def header(P: dict, ep: str | None, eps: list[dict]):
    epsec = flow.sec(P, "episode")
    info = next((e for e in eps if e["id"] == ep), {})
    title = epsec.get("title") or info.get("title") or ("New reel" if not ep else ep)
    bits = []
    dom = epsec.get("domain_label") or info.get("domain_label")
    if ep and dom:
        bits.append(str(dom))
    if info.get("series"):
        bits.append(str(info["series"]))
    if info.get("part"):
        bits.append(f"Part {info['part']}")
    n = epsec.get("lines", info.get("lines"))
    if ep and n is not None:
        bits.append(f"{n} lines")
    if epsec.get("genre") or info.get("genre"):
        bits.append(str(epsec.get("genre") or info.get("genre")))
    with st.container(key="rs_title", horizontal=True, vertical_alignment="bottom"):
        st.html(f'<div><div class="rs-title">{flow.esc(title)}</div>'
                f'<div class="rs-sub">{flow.esc(" · ".join(bits))}</div></div>')
        if ep:
            ap = P.get("autopilot") or {}
            allowed = bool(ap.get("allowed", True)) or bool(ap.get("on"))
            blockers = ap.get("blockers") or []
            st.session_state["rs_autopilot"] = bool(ap.get("on"))
            with st.container(key="rs_auto", width="content"):
                st.toggle("Autopilot", key="rs_autopilot", disabled=not allowed,
                          help=None if allowed else (str(blockers[0]) if blockers else "Lock voices first"),
                          on_change=_toggle_autopilot, args=(ep,))


def next_strip(ep: str | None):
    P0 = st.session_state.get("_P_run") or {}
    busy = flow.activity(P0)[1] or flow.polls(P0, "process") or flow.polls(P0, "render")

    @st.fragment(run_every=1.5 if busy and ep else None)
    def _strip():
        P, again = flow.live(P0, ep, "strip")
        if again:
            flow.maybe_full_rerun(P)
        st.html(flow.next_html(P))
    _strip()


def run():
    st.set_page_config(page_title="Reel Studio", page_icon=":material/movie:", layout="centered",
                       initial_sidebar_state="collapsed")
    flow.inject_css()
    try:
        _run()
    except api.ApiDown:
        st.html('<div class="rs-brand"><span class="rs-logo">&#9654;</span>Reel Studio</div>')
        st.html('<div class="rs-banner" style="margin-top:1rem">Engine room not running · restart run.sh</div>')
        if st.button("Try again", icon=":material/refresh:"):
            api.invalidate()
            st.rerun()


def _run():
    with st.container(key="rs_top", horizontal=True, vertical_alignment="center"):
        st.html('<div class="rs-brand"><span class="rs-logo">&#9654;</span>Reel Studio</div>')
        try:
            eps = episodes()
        except api.ApiDown:
            raise
        except api.ApiError as e:
            eps = []
            flow.err(f"Episodes: {e}")
        ep = pick_episode(eps)
        new_reel_button()
        if st.button("Sounds", key="rs_sounds", icon=":material/library_music:", type="secondary",
                     help="My sounds: upload, record and add sounds to any reel"):
            dialogs.open_dialog("sounds", ep=ep, view="library")
    if not api.api_version_ok():
        st.html('<div class="rs-banner">Engine room updated · restart run.sh</div>')
    try:
        P = api.pipeline(ep)
    except api.ApiDown:
        raise
    except api.ApiError as e:
        P = api.no_episode_pipeline()
        flow.err(f"Pipeline: {e}")
    st.session_state["_P_run"] = P
    st.session_state["_run_id"] = st.session_state.get("_run_id", 0) + 1
    st.session_state["_P_run_t"] = time.monotonic()
    if ep:
        _remember(ep)
    header(P, ep, eps)
    next_strip(ep)
    flow.flash_errors()

    nxt = flow.next_section(P)
    prev_state = None
    for name, _title in flow.SECTIONS:
        state = flow.state_of(P, name)
        if name == "setup" and state == "hidden":
            continue
        if prev_state is not None and name not in ("process", "render"):  # those draw their own arrow
            flow.arrow(prev_state, state, name == nxt)
        with flow.guard(flow.TITLES[name]):
            CARDS[name](P, ep, state, nxt, prev_state)
        prev_state = state

    dialogs.show_pending(P, ep)
    flow.scroll_to(nxt, str(ep))
    flow.install_keys()
