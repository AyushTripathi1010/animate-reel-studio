"""Card 1: Episode. Picker lives in the header; here: edit lines, paste script, import pack."""
from __future__ import annotations

import streamlit as st

from . import dialogs, flow


def summary(P: dict) -> str:
    e = flow.sec(P, "episode")
    bits = [e.get("title") or ""]
    if e.get("lines") is not None:
        bits.append(f"{e['lines']} lines")
    if e.get("genre"):
        bits.append(str(e["genre"]))
    return " · ".join(b for b in bits if b)


def render(P: dict, ep, state: str, nxt, prev):
    e = flow.sec(P, "episode")
    errors = [str(x) for x in e.get("errors") or []]
    if not flow.is_open("episode", state, nxt):
        flow.done_row("episode", summary(P), nxt)
        return
    with flow.card("episode", state, nxt):
        if not ep:
            sub = "Paste a script or import a pack"
        elif errors:
            sub = f"{len(errors)} problem{'s' if len(errors) != 1 else ''}"
        elif not e.get("lines"):
            sub = "No lines yet"
        else:
            sub = summary(P)
        row = flow.head("episode", state, sub, nxt)
        with row:
            flow.close_button("episode")
        if errors:
            flow.err(errors[0], errors[1:])
        with st.container(horizontal=True, gap="small"):
            primary_new = not ep
            if ep and st.button("Edit lines", icon=":material/edit_note:", key="ep_edit",
                                type="primary" if (errors or not e.get("lines")) else "secondary"):
                dialogs.open_dialog("lines", ep=ep)
            if st.button("Paste script", icon=":material/content_paste:", key="ep_paste",
                         type="primary" if primary_new else "secondary"):
                dialogs.open_dialog("paste")
            if st.button("Import pack", icon=":material/folder_zip:", key="ep_pack"):
                dialogs.open_dialog("pack")
        flow.flash_errors()
