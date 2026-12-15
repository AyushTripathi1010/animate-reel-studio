"""Card 1: Reel. The switcher and New reel live in the top bar; here: lines, script, pack, export, direction."""
from __future__ import annotations

import re

import streamlit as st

from . import api, dialogs, dialogs_pack, flow


def summary(P: dict) -> str:
    e = flow.sec(P, "episode")
    bits = [e.get("title") or ""]
    if e.get("lines") is not None:
        bits.append(f"{e['lines']} lines")
    if e.get("domain_label"):
        bits.append(str(e["domain_label"]))
    elif e.get("genre"):
        bits.append(str(e["genre"]))
    return " · ".join(b for b in bits if b)


def reel_info(ep: str) -> dict:
    """GET /api/reels/{ep} (domain, notes, brief), cached until something is saved."""
    return api.cached(f"reel:{ep}", 30.0, lambda: api.get(f"/api/reels/{ep}") or {})


def brief_body(text: str) -> str:
    """The brief without its YAML front matter (label / genre / languages are for the Studio, not the reader)."""
    m = re.match(r"\A---\s*\n.*?\n---\s*\n?", text or "", re.S)
    return (text or "")[m.end():] if m else (text or "")


def domains() -> list[dict]:
    r = api.cached("roster", 30.0, lambda: api.get("/api/roster") or {})
    return [d for d in (r or {}).get("domains") or [] if isinstance(d, dict) and d.get("id")]


def export_popover(ep: str):
    with st.popover("Export", icon=":material/ios_share:", key="ep_export"):
        st.download_button("Pack for Claude (.zip)", key="ep_zip", icon=":material/folder_zip:",
                           data=lambda: api.get(f"/api/episodes/{ep}/export?fmt=zip", timeout=120),
                           file_name=f"{ep}_pack.zip", mime="application/zip", on_click="ignore")


def _save_notes(ep: str):
    flow.act("PUT", f"/api/reels/{ep}/direction", json={"notes": st.session_state.get(f"ep_notes_{ep}") or ""},
             ok="Direction saved")
    api.invalidate(f"reel:{ep}")


def _save_domain(ep: str):
    flow.act("PUT", f"/api/reels/{ep}/meta", json={"domain": st.session_state.get(f"ep_domain_{ep}")})
    api.invalidate(f"reel:{ep}")
    api.invalidate("episodes")


def direction(ep: str, e: dict):
    r = reel_info(ep)
    # GET /api/reels/{ep} returns the brief itself ({id, label, text, ...}); an id alone is fetched
    brief_doc = r.get("brief") if isinstance(r.get("brief"), dict) else None
    brief = (brief_doc or {}).get("id") or (r.get("brief") if isinstance(r.get("brief"), str) else None)
    label = r.get("domain_label") or e.get("domain_label")
    sub = " · ".join(x for x in ("notes" if (r.get("notes") or "").strip() else "", label or "") if x)
    with st.expander("Direction" + (f" · {sub}" if sub else ""), icon=":material/movie_edit:", key="ep_dir"):
        doms = domains()
        ids = [d["id"] for d in doms]
        names = {d["id"]: d.get("label") or d["id"] for d in doms}
        cur = r.get("domain")
        if ids:
            k = f"ep_domain_{ep}"
            if k not in st.session_state or st.session_state[k] not in [*ids, None]:
                st.session_state[k] = cur if cur in ids else None
            st.selectbox("Domain", ids, key=k, format_func=lambda i: names.get(i, i),
                         placeholder="Domain", on_change=_save_domain, args=(ep,))
        nk = f"ep_notes_{ep}"
        if nk not in st.session_state:
            st.session_state[nk] = r.get("notes") or ""
        st.text_area("Notes", key=nk, height=120, placeholder="Direction for this reel",
                     label_visibility="collapsed")
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.button("Save", key="ep_notes_save", type="primary", icon=":material/save:",
                      disabled=(st.session_state.get(nk) or "") == (r.get("notes") or ""),
                      on_click=_save_notes, args=(ep,))
            st.space("stretch")
            if brief:
                with st.popover(f"{label or brief} brief", icon=":material/menu_book:", type="tertiary",
                                key="ep_brief"):
                    try:
                        b = brief_doc if brief_doc and brief_doc.get("text") else api.cached(
                            f"brief:{brief}", 300.0, lambda: api.get(f"/api/directions/{brief}"))
                        st.markdown(brief_body((b or {}).get("text") or ""))
                    except api.ApiDown:
                        raise
                    except api.ApiError as ex:
                        flow.err(str(ex))
            else:
                flow.muted("No brief")


def render(P: dict, ep, state: str, nxt, prev):
    e = flow.sec(P, "episode")
    errors = [str(x) for x in e.get("errors") or []]
    if not flow.is_open("episode", state, nxt):
        flow.done_row("episode", summary(P), nxt)
        return
    with flow.card("episode", state, nxt):
        if not ep:
            sub = ""
        elif errors:
            sub = f"{len(errors)} problem{'s' if len(errors) != 1 else ''}"
        elif not e.get("lines"):
            sub = " · ".join(x for x in (e.get("title"), e.get("domain_label"), "no lines yet") if x)
        else:
            sub = summary(P)
        row = flow.head("episode", state, sub, nxt)
        with row:
            flow.close_button("episode")
        if errors:
            flow.err(errors[0], errors[1:])
        if not ep:
            if st.button("New reel", icon=":material/add:", key="ep_new", type="primary"):
                dialogs.open_dialog("new_reel")
            flow.flash_errors()
            return
        empty = not e.get("lines")
        with st.container(horizontal=True, gap="small"):
            if st.button("Edit lines", icon=":material/edit_note:", key="ep_edit",
                         type="primary" if errors else "secondary"):
                dialogs.open_dialog("lines", ep=ep)
            if st.button("Paste script", icon=":material/content_paste:", key="ep_paste",
                         type="primary" if empty and not errors else "secondary"):
                dialogs.open_dialog("paste", ep=ep, has_lines=not empty)
            if st.button("Paste pack", icon=":material/smart_toy:", key="ep_aipack"):
                dialogs.open_dialog("ai_pack", ep=ep)
            if st.button("Import pack", icon=":material/folder_zip:", key="ep_pack"):
                dialogs.open_dialog("pack", ep=ep, has_lines=not empty)
            if st.button("Sounds", icon=":material/library_music:", key="ep_sounds"):
                dialogs.open_dialog("sounds", ep=ep, view="reel")
            export_popover(ep)
        with flow.guard("Pack"):
            dialogs_pack.pack_strip(ep)
        with flow.guard("Direction"):
            direction(ep, e)
        flow.flash_errors()
