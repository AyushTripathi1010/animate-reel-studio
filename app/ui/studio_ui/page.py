"""The single Studio page.

Top bar: brand + the four libraries (Characters, Voices, Sounds, Props & screens), always in the same place.
Reel bar: which reel is open + New reel. Then the reel's title, Autopilot, the 7-step progress bar, the
"Next" strip and the step cards joined by arrows (docs/UI_GUIDE.md)."""
from __future__ import annotations

import time  # noqa: F401

import streamlit as st

from . import api, dialogs, flow
from . import sec_episode, sec_post, sec_process, sec_record, sec_render, sec_setup, sec_sounds, sec_voices

CARDS = {"setup": sec_setup.render, "episode": sec_episode.render, "cast": sec_voices.render,
         "record": sec_record.render, "process": sec_process.render, "sounds": sec_sounds.render,
         "render": sec_render.render, "publish": sec_post.render}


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
    """{id: label}, every label unique: two reels with the same title are told apart by a number, in the order
    of their ids ('Uno Night', 'Uno Night (2)'), never by their id. The selectbox maps a label back to the
    first option that has it, so a shared label switched the page to the other reel."""
    base = {e["id"]: reel_label(e) for e in eps}
    groups: dict[str, list[dict]] = {}
    for e in eps:
        groups.setdefault(base[e["id"]], []).append(e)
    out = {}
    for lab, grp in groups.items():
        grp = sorted(grp, key=lambda e: (len(e["id"]), e["id"]))   # uno_night, then uno_night_2
        for k, e in enumerate(grp, 1):
            t = e.get("title") or e["id"]
            out[e["id"]] = lab if k == 1 else (f"{t} ({k})" + (f" · {e['domain_label']}" if e.get("domain_label")
                                                                else ""))
    if len(set(out.values())) < len(out):   # a title that already looks like 'X (2)': ids are unique
        out = {e["id"]: f"{base[e['id']]} · {e['id']}" for e in eps}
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
    with st.container(key="rs_picker", width="stretch"):
        st.selectbox("Open reel", ids, key="ep_pick", format_func=lambda i: labels.get(i, i),
                     label_visibility="collapsed", help="Switch to another reel. Your work is saved as you go.")
    ep = st.session_state["ep_pick"]
    if st.query_params.get("ep") != ep:
        st.query_params["ep"] = ep
    return ep


def new_reel_button():
    if st.button("New reel", key="rs_new", icon=":material/add:", type="secondary",
                 help="Start a new reel: blank, or from a pack made by an AI chat"):
        dialogs.open_dialog("new_reel")


LIBRARIES = [  # key, label, icon, help, dialog
    ("rs_chars", "Characters", ":material/groups:", "Every character: role, tags, and add one to the open reel",
     "roster"),
    ("rs_voices", "Voices", ":material/record_voice_over:", "Every voice in the library: listen, star, see who "
     "uses it", "voices_library"),
    ("rs_sounds", "Sounds", ":material/library_music:", "My sounds: upload, record and add sounds to any reel",
     "sounds"),
    ("rs_props", "Props & screens", ":material/category:", "Everything the video can draw: things, phone screens "
     "and actions, with the name to use and Add to shot", "library"),
]


def top_bar(ep: str | None):
    """Brand on the left, the four libraries on the right: the same place on every screen."""
    with st.container(key="rs_top", horizontal=True, vertical_alignment="center", gap="small"):
        st.html('<div class="rs-brand"><span class="rs-logo">&#9654;</span>Reel Studio</div>')
        st.space("stretch")
        st.html('<div class="rs-libl">Libraries</div>', width="content")
        for key, label, icon, help_, name in LIBRARIES:
            if st.button(label, key=key, icon=icon, type="secondary", help=help_):
                if name == "sounds":
                    dialogs.open_dialog("sounds", ep=ep, view="library")
                elif name == "roster":
                    dialogs.open_dialog("roster", ep=ep, tag=None)
                else:
                    dialogs.open_dialog(name, ep=ep)


def _toggle_autopilot(ep: str):
    on = bool(st.session_state.get("rs_autopilot"))
    flow.act("PUT", f"/api/episodes/{ep}/autopilot", json={"on": on},
             ok="Autopilot on" if on else "Autopilot off")


AUTOPILOT_HELP = ("On: after you record, cleaning, the character voices and the video all run by themselves. "
                  "Off: each of those steps waits for you to press its button.")


def header(P: dict, ep: str | None, eps: list[dict]):
    epsec = flow.sec(P, "episode")
    info = next((e for e in eps if e["id"] == ep), {})
    title = epsec.get("title") or info.get("title") or ("Start your first reel" if not ep else ep)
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
    genre = str(epsec.get("genre") or info.get("genre") or "").strip()
    if genre and genre.lower() not in str(dom or "").lower():   # 'Horror · 4 lines', not '... · horror' again
        bits.append(genre[:1].upper() + genre[1:])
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
                          help=AUTOPILOT_HELP if allowed else
                          ("Turns on when the voices are locked. " + (str(blockers[0]) if blockers else
                                                                      "Press Lock all voices first (step 2).")),
                          on_change=_toggle_autopilot, args=(ep,))


def next_strip(ep: str | None):
    P0 = st.session_state.get("_P_run") or {}
    busy = flow.activity(P0)[1] or flow.polls(P0, "process") or flow.polls(P0, "render")

    @st.fragment(run_every=1.5 if busy and ep else None)
    def _strip():
        P, again = flow.live(P0, ep, "strip")
        if again:
            flow.maybe_full_rerun(P)
        with st.container(key="rs_progress", gap=None):   # sticky: stays at the top while you scroll
            if ep:
                st.html(flow.stepper_html(P))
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
    try:
        eps = episodes()
    except api.ApiDown:
        raise
    except api.ApiError as e:
        eps = []
        flow.err(f"Reels: {e}")
    # the switcher decides the reel; the top bar (drawn first) needs it for the library dialogs
    with st.container(key="rs_shell", gap="small"):
        top = st.container()
        with st.container(key="rs_reelbar", horizontal=True, vertical_alignment="center", gap="small"):
            st.html('<div class="rs-libl">Reel</div>', width="content")
            ep = pick_episode(eps)
            if not eps:
                st.html('<div class="rs-muted">No reels yet: press New reel to start one.</div>', width="stretch")
            new_reel_button()
        with top:
            top_bar(ep)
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
    st.session_state["_snd_now"] = sec_sounds.remember(ep)["count"] if ep else 0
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
