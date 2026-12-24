"""Card 1: Story. The switcher and New reel live in the reel bar; here, in two labelled rows: the lines (edit,
paste a script) and AI packs (paste, import a .zip, export one), then pack images and direction notes."""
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
        g = str(e["genre"])
        bits.append(g[:1].upper() + g[1:])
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
    with st.popover("Export for AI", icon=":material/ios_share:", key="ep_export",
                    help="Download this reel as a .zip to give to an AI chat, so it can improve the story or "
                         "make the next part"):
        flow.muted("A .zip with the story, cast and notes. Attach it in an AI chat, then bring its answer back with "
                   "Paste AI pack.")
        st.download_button("Download reel pack (.zip)", key="ep_zip", icon=":material/folder_zip:",
                           data=lambda: api.get(f"/api/episodes/{ep}/export?fmt=zip", timeout=120),
                           file_name=f"{ep}_pack.zip", mime="application/zip", on_click="ignore")


def row_label(text: str):
    st.html(f'<div class="rs-rowl">{flow.esc(text)}</div>', width="content")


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
    with st.expander("Direction notes and reel type" + (f" · {sub}" if sub else " · optional"),
                     icon=":material/movie_edit:", key="ep_dir"):
        flow.muted("Notes for how this reel should feel (used by the AI pack and the checklist). The type picks "
                   "the brief and the characters offered first.")
        doms = domains()
        ids = [d["id"] for d in doms]
        names = {d["id"]: d.get("label") or d["id"] for d in doms}
        cur = r.get("domain")
        if ids:
            k = f"ep_domain_{ep}"
            if k not in st.session_state or st.session_state[k] not in [*ids, None]:
                st.session_state[k] = cur if cur in ids else None
            st.selectbox("Reel type", ids, key=k, format_func=lambda i: names.get(i, i),
                         placeholder="Pick a type", on_change=_save_domain, args=(ep,),
                         help="Saved as soon as you pick it")
        nk = f"ep_notes_{ep}"
        if nk not in st.session_state:
            st.session_state[nk] = r.get("notes") or ""
        st.text_area("Direction notes", key=nk, height=120,
                     placeholder="e.g. Bunty panics more and more; end on the principal's deadpan look")
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.button("Save notes", key="ep_notes_save", type="primary", icon=":material/save:",
                      disabled=(st.session_state.get(nk) or "") == (r.get("notes") or ""),
                      on_click=_save_notes, args=(ep,))
            st.space("stretch")
            if brief:
                with st.popover(f"Read the {label or brief} brief", icon=":material/menu_book:", type="tertiary",
                                key="ep_brief", help="The house rules for this type of reel"):
                    try:
                        b = brief_doc if brief_doc and brief_doc.get("text") else api.cached(
                            f"brief:{brief}", 300.0, lambda: api.get(f"/api/directions/{brief}"))
                        st.markdown(brief_body((b or {}).get("text") or ""))
                    except api.ApiDown:
                        raise
                    except api.ApiError as ex:
                        flow.err(str(ex))
            else:
                flow.muted("No brief for this type")


DELETED_SOUND_HINT = ("Your lines, takes and voices are all kept. Once the deleted sound is restored (or removed from "
                      "this reel) the next steps carry on where they were.")


def render(P: dict, ep, state: str, nxt, prev):
    e = flow.sec(P, "episode")
    errors = [str(x) for x in e.get("errors") or []]
    if not flow.is_open("episode", state, nxt):
        flow.done_row("episode", summary(P), nxt)
        return
    gone = [g for g in e.get("missing_sounds") or [] if isinstance(g, dict) and g.get("id")]
    with flow.card("episode", state, nxt):
        if not ep:
            sub = ""
        elif gone:
            sub = " · ".join(x for x in (e.get("title"), f"{e.get('lines') or 0} lines",
                                         "uses a deleted sound" if len(gone) == 1 else
                                         f"uses {len(gone)} deleted sounds") if x)
        elif errors:
            sub = f"{len(errors)} problem{'s' if len(errors) != 1 else ''}"
        elif not e.get("lines"):
            sub = " · ".join(x for x in (e.get("title"), e.get("domain_label"), "no lines yet") if x)
        else:
            sub = summary(P)
        row = flow.head("episode", state, sub, nxt)
        with row:
            flow.close_button("episode")
        if gone and ep:   # a deleted sound: one plain sentence and the way back, right here (not the raw error)
            with flow.guard("Sounds"):
                from .dialogs_sound import deleted_in_reel
                deleted_in_reel(ep, " ".join(errors), "ep", rows=gone)
        elif errors:
            flow.err(errors[0], errors[1:])
            if ep and any("not in My sounds" in x for x in errors):
                with flow.guard("Sounds"):
                    from .dialogs_sound import deleted_in_reel
                    deleted_in_reel(ep, " ".join(errors), "ep")
        if not ep:
            flow.hint("episode", "Start a reel: a blank one you write here, or one made from an AI pack.")
            if st.button("New reel", icon=":material/add:", key="ep_new", type="primary"):
                dialogs.open_dialog("new_reel")
            flow.flash_errors()
            return
        flow.hint("episode", DELETED_SOUND_HINT if gone else flow.step_hint("episode", state, False))
        empty = not e.get("lines")
        with st.container(key="ep_lines_row", horizontal=True, gap="small", vertical_alignment="center"):
            row_label("Lines")
            if st.button("Edit lines", icon=":material/edit_note:", key="ep_edit",
                         # the main button only while the story still needs work: on a Done card the one
                         # primary is on the step the Next strip names, never here
                         type="primary" if not gone and (errors or (not empty and state != "done")) else "secondary",
                         help="Change who says what, the direction and the style of every line"):
                dialogs.open_dialog("lines", ep=ep)
            if st.button("Paste a script", icon=":material/content_paste:", key="ep_paste",
                         type="primary" if empty and not errors else "secondary",
                         help="Paste lines like  Bunty: Arre yaar!  and they become the reel's lines"):
                dialogs.open_dialog("paste", ep=ep, has_lines=not empty)
        with st.container(key="ep_pack_row", horizontal=True, gap="small", vertical_alignment="center"):
            row_label("AI pack")
            if st.button("Paste AI pack", icon=":material/smart_toy:", key="ep_aipack",
                         help="Fill THIS reel from the text an AI chat wrote (story, shots, props, sounds). "
                              "For a new reel use New reel > From AI."):
                dialogs.open_dialog("ai_pack", ep=ep, has_lines=not empty, title=e.get("title") or "")
            if st.button("Import pack file", icon=":material/folder_zip:", key="ep_pack",
                         help="Fill THIS reel from a pack saved as a .zip file"):
                dialogs.open_dialog("pack", ep=ep, has_lines=not empty)
            export_popover(ep)
        with flow.guard("Pack"):
            dialogs_pack.pack_strip(ep, {c.get("id"): c.get("name") for c in flow.sec(P, "cast").get("chars") or []
                                         if isinstance(c, dict) and c.get("id")})
        with flow.guard("Direction"):
            direction(ep, e)
        flow.flash_errors()
