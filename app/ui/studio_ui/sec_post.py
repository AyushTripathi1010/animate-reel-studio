"""Step 7: Post. Download the video, caption + hashtags (saved as you type), one Copy button."""
from __future__ import annotations

import streamlit as st

from . import api, flow

COPY_HTML = '<button class="rs-copy" type="button">Copy caption + hashtags</button>'  # click: flow.install_keys


def _kit(P: dict, ep: str) -> dict:
    pub = flow.sec(P, "publish")
    if "caption" in pub:
        return {"caption": pub.get("caption") or "", "hashtags": pub.get("hashtags") or ""}
    return api.cached(f"publish:{ep}", 30.0, lambda: api.get(f"/api/episodes/{ep}/publish"))


def _save(ep: str, ver: int):
    cap = st.session_state.get(f"cap_{ep}_{ver}", "")
    tags = st.session_state.get(f"tags_{ep}_{ver}", "")
    if flow.act("PUT", f"/api/episodes/{ep}/publish", json={"caption": cap, "hashtags": tags}) is not None:
        api.invalidate(f"publish:{ep}")
        st.toast("Saved", icon=":material/check:")


def _reset(ep: str):
    if flow.act("DELETE", f"/api/episodes/{ep}/publish") is not None:
        st.session_state[f"pub_ver_{ep}"] = st.session_state.get(f"pub_ver_{ep}", 0) + 1
        api.invalidate(f"publish:{ep}")


def downloads(P: dict, ep: str):
    """The finished video, right where the Next strip says 'Download and post'. Same button names as the
    Video card (sec_render.download_label)."""
    from .sec_render import download_label, exists
    vids = flow.sec(P, "render").get("videos") or {}
    have = [k for k in ("uncensored", "clean") if exists(vids.get(k))]
    if not have:
        return
    with st.container(key="rs_pub_dl", horizontal=True, gap="small", vertical_alignment="center"):
        for k in have:
            meta = vids.get(k) if isinstance(vids.get(k), dict) else {}
            bust = meta.get("mtime") or meta.get("sha") or ""
            st.link_button(download_label(k, have),
                           api.media_url(f"/api/episodes/{ep}/video/{k}?download=true", bust),
                           type="primary" if k == have[0] else "secondary", icon=":material/download:",
                           help="Saves the video file to Downloads: " + (
                               "the words you beeped are covered" if k == "clean" else "every word as recorded"))
    copied_sounds(ep, have, vids)


def copied_sounds(ep: str, have: list[str], vids: dict):
    """Copied (cue-only) sounds are not inside the video: say so before posting, with the Cue sheet."""
    from .dialogs_sound import cue_count
    k = have[0]
    meta = vids.get(k) if isinstance(vids.get(k), dict) else {}
    bust = meta.get("mtime") or meta.get("sha") or ""
    n = cue_count(ep, k, bust)
    if not n:
        return
    with st.container(key="rs_pub_cues", horizontal=True, gap="small", vertical_alignment="center"):
        st.html(f'<div class="rs-warnl">&#9888;&nbsp;Before you post: add {n} copied sound{"s" if n != 1 else ""} '
                'in the Instagram or YouTube editor. They are not inside the video; the Cue sheet says when.</div>')
        if st.button("Open cue sheet", key="pub_cues", icon=":material/list_alt:",
                     help="The exact time to add each copied sound in the Instagram or YouTube editor"):
            from .dialogs import open_dialog
            open_dialog("cues", ep=ep, variant=k, bust=str(bust))
            st.rerun(scope="app")


def render(P: dict, ep, state: str, nxt, prev):
    if state == "locked":
        flow.locked_row("publish", P=P)
        return
    kit = _kit(P, ep) or {}
    ver = st.session_state.get(f"pub_ver_{ep}", 0)
    with flow.card("publish", state, nxt):
        row = flow.head("publish", state, "Caption + hashtags", nxt, pill="Your turn" if nxt == "publish" else "")
        with row:
            with st.popover("Reset caption", icon=":material/restart_alt:", type="tertiary",
                            help="Go back to the suggested caption and hashtags. Asks first."):
                st.html('<div class="rs-warnl">Replace your caption and hashtags with the suggested ones?</div>')
                st.button("Yes, reset caption", key="pub_reset", type="primary", on_click=_reset, args=(ep,))
        flow.hint("publish")   # the copied-sounds warning (if any) sits right under the Download buttons
        downloads(P, ep)
        with st.container(key="rs_cap"):
            cap = st.text_area("Caption", kit.get("caption", ""), height=140, key=f"cap_{ep}_{ver}",
                               on_change=_save, args=(ep, ver), help="Saved by itself when you click outside the box")
        with st.container(key="rs_tags"):
            tags = st.text_area("Hashtags", kit.get("hashtags", ""), height=76, key=f"tags_{ep}_{ver}",
                                on_change=_save, args=(ep, ver), help="Saved by itself when you click outside the box")
        n_tags = len([w for w in (tags or "").split() if w.startswith("#")])
        st.html(f'<div class="rs-count">{len(cap or "")} of 2200 letters · {n_tags} hashtag'
                f'{"s" if n_tags != 1 else ""}</div>')
        st.html(COPY_HTML)
        flow.flash_errors()
