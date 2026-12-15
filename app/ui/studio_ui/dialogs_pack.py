"""Reel pack v3 in the UI: From AI (copy prompt -> paste answer -> apply), Paste pack on the Reel card, image slots
and upgrades (docs/PACK_V3_SPEC.md 14). Opened with dialogs.open_dialog(name, ...)."""
from __future__ import annotations

import streamlit as st

from . import api, flow

DIALOGS = ("ai_pack", "pack_images")
STATUS = {"ok": ("&#10003;", "rs-okl", "Ready"), "fixable": ("!", "rs-warnl", "Fixable"),
          "blocked": ("&#10007;", "rs-err", "Blocked")}
LEVEL = {"E": "Error", "W": "Warning", "F": "Fixed", "I": "Note"}


def show(name: str, d: dict, P: dict, ep: str | None):
    from .dialogs import _dismiss
    if name == "ai_pack":
        ai_pack_dialog(d.get("ep"))
    elif name == "pack_images" and d.get("ep"):
        images_dialog(d["ep"])
    else:
        _dismiss()


# ------------------------------------------------------------------ prompt
def kit_text(name: str) -> str:
    try:
        return (api.cached(f"packkit:{name}", 600.0, lambda: api.get(f"/api/pack-kit/{name}")) or {}).get("text", "")
    except api.ApiDown:
        raise
    except api.ApiError:
        return ""


def copy_prompt(prefix: str):
    with st.popover("Copy prompt", icon=":material/content_copy:"):
        size = st.segmented_control("Size", ["Full", "Short"], key=f"{prefix}_psize", default="Full",
                                    label_visibility="collapsed")
        text = kit_text("short" if size == "Short" else "paste")
        if text:
            st.code(text, language=None, height=220)
        else:
            flow.muted("pack_kit is missing")


# ------------------------------------------------------------------ paste / zip -> report
def _check(prefix: str, *, text: str | None = None, zfile=None, into: str | None = None):
    pid = st.session_state.get(f"{prefix}_pid")
    try:
        if zfile is not None:
            rep = api.post("/api/packs/check-zip", files={"file": (zfile.name, zfile.getvalue())},
                           data={"pending_id": pid or ""}, timeout=600)
        else:
            rep = api.post("/api/packs/check", json={"text": text or "", "pending_id": pid, "into": into},
                           timeout=600)
    except api.ApiDown:
        raise
    except api.ApiError as e:
        st.session_state[f"{prefix}_err"] = [str(e)] + e.errors
        return
    st.session_state[f"{prefix}_rep"] = rep
    st.session_state[f"{prefix}_pid"] = rep.get("pending_id")


def pack_input(prefix: str, into: str | None = None):
    """Paste area + zip drop; each paste of the same pending pack is a patch / continuation."""
    rep = st.session_state.get(f"{prefix}_rep")
    text = st.text_area("Paste pack", key=f"{prefix}_text", height=150,
                        placeholder="%% REELPACK BEGIN v3 %% ..." if not rep else "Paste the AI's fix or continuation",
                        label_visibility="collapsed")
    with st.container(horizontal=True, gap="small", vertical_alignment="center"):
        if st.button("Check", icon=":material/fact_check:", key=f"{prefix}_go", type="primary" if not rep else
                     "secondary") and (text or "").strip():
            _check(prefix, text=text, into=into)
            st.session_state.pop(f"{prefix}_text", None)
            st.rerun(scope="fragment")
        z = st.file_uploader("Pack zip", type=["zip"], key=f"{prefix}_zip", label_visibility="collapsed")
        if z is not None and st.session_state.get(f"{prefix}_zseen") != (z.name, z.size):
            st.session_state[f"{prefix}_zseen"] = (z.name, z.size)
            _check(prefix, zfile=z)
            st.rerun(scope="fragment")
        if rep and st.button("New", icon=":material/restart_alt:", key=f"{prefix}_new"):
            reset(prefix)
            st.rerun(scope="fragment")
    for m in st.session_state.pop(f"{prefix}_err", []) or []:
        flow.err(m)


def reset(prefix: str):
    for k in [k for k in st.session_state if str(k).startswith(prefix + "_")]:
        st.session_state.pop(k, None)


def result_panel(prefix: str, rep: dict) -> list[str] | None:
    """Compact result: status, counts, stand-ins, Copy fix request, Apply. Returns the applied episode ids."""
    icon, cls, label = STATUS.get(rep.get("status"), STATUS["blocked"])
    nw = (rep.get("counts") or {}).get("W") or 0
    if rep.get("status") == "ok" and nw:
        icon, cls, label = "!", "rs-warnl", f"Ready · {nw} warning{'s' if nw != 1 else ''} to check"
    st.html(f'<div class="{cls}">{icon}&nbsp;{flow.esc(label)} · {flow.esc(rep.get("title") or "")}</div>'
            f'<div class="rs-muted">{flow.esc(rep.get("summary") or "")}</div>')
    if rep.get("already_imported"):
        flow.muted("Already imported: nothing new")
    chips = []
    for c in rep.get("characters_new") or []:
        chips.append(f"{c['name']} · {c.get('voice_name') or 'no voice'}")
    for loc in rep.get("locations_new") or []:
        chips.append(f"{loc['name']} -> {loc['fallback']}")
    empty = [s["slot"] for s in rep.get("slots") or [] if s.get("status") == "empty"]
    if empty:
        chips.append(f"Images · {len(empty)} empty")
    if rep.get("upgrades"):
        chips.append(f"Upgrades · {rep['upgrades']}")
    if chips:
        st.html("".join(f'<span class="chip">{flow.esc(x)}</span>' for x in chips))
    items = [i for i in rep.get("items") or [] if i.get("level") in ("E", "W", "F")]
    if items:
        with st.expander(f"Details · {len(items)}"):
            for i in items[:80]:
                line = f"{LEVEL[i['level']]} {i['code']} · {i.get('where') or 'pack'}: {i['msg']}"
                (flow.err if i["level"] == "E" else flow.warn_line if i["level"] == "W" else flow.muted)(line)
    if rep.get("fix_request"):
        with st.popover("Copy fix request", icon=":material/content_copy:"):
            st.code(rep["fix_request"], language=None, height=220)
    mode = "new"
    clash = rep.get("pack_id_clash")
    if clash:
        mode = st.segmented_control("Pack id", ["new", "update"], key=f"{prefix}_mode", default="new",
                                    format_func=lambda m: f"New ({clash['suggest']})" if m == "new"
                                    else "Update earlier import", required=True)
    ok = [r for r in rep.get("reels") or [] if r.get("status") == "ok"]
    n = len(rep.get("reels") or [])
    label = "Apply" if len(ok) == n else f"Apply {len(ok)} of {n}"
    if st.button(label, type="primary", icon=":material/download_done:", key=f"{prefix}_apply",
                 disabled=rep.get("status") == "blocked" or not ok):
        try:
            out = api.post("/api/packs/apply", json={"pending_id": rep["pending_id"], "mode": mode,
                                                     "reels": [r["key"] for r in ok]}, timeout=600)
        except api.ApiDown:
            raise
        except api.ApiError as e:
            st.session_state[f"{prefix}_err"] = [str(e)] + e.errors
            st.rerun(scope="fragment")
        for w in (out or {}).get("warnings") or []:
            st.session_state.setdefault("_flash_err", []).append(str(w))
        return list((out or {}).get("episodes") or [])
    return None


def from_ai(prefix: str, into: str | None = None) -> list[str] | None:
    """Copy prompt -> Paste answer -> Apply, in one strip."""
    st.html('<div class="rs-muted">Copy prompt &rarr; paste the AI answer &rarr; Apply</div>')
    copy_prompt(prefix)
    pack_input(prefix, into)
    rep = st.session_state.get(f"{prefix}_rep")
    if rep:
        return result_panel(prefix, rep)
    return None


@st.dialog("Paste AI pack", width="large", on_dismiss=lambda: _close_ai())
def ai_pack_dialog(ep: str | None):
    from .dialogs import close
    with flow.guard("Pack"):
        into = None
        if ep:
            if st.toggle("Into this reel", key="ap_into", value=False,
                         help="Off: the pack becomes a new reel. On: it fills the open reel instead."):
                into = ep
        done = from_ai("ap", into)
        if done:
            st.session_state["_select_ep"] = done[0]
            _close_ai()
            close()


def _close_ai():
    from .dialogs import _dismiss
    reset("ap")
    _dismiss()


# ------------------------------------------------------------------ Reel card: pack strip (images, upgrades)
def reel_pack(ep: str) -> dict:
    try:
        return api.cached(f"reelpack:{ep}", 30.0, lambda: api.get(f"/api/reels/{ep}/pack") or {})
    except api.ApiDown:
        raise
    except api.ApiError:
        return {}


def pack_strip(ep: str):
    info = reel_pack(ep)
    if not info.get("pack"):
        return
    slots = info.get("slots") or []
    empty = [s for s in slots if s.get("status") == "empty"]
    ups = info.get("upgrades") or {}
    ready = ups.get("ready") or []
    with st.container(horizontal=True, gap="small", vertical_alignment="center"):
        if slots:
            lab = f"Pack images · {len(empty)} to add" if empty else f"Pack images · {len(slots)}"
            if st.button(lab, icon=":material/image:", key="ep_images",
                         help="Pictures the pack asked for (phone screens, photo frames): add or replace them"):
                from .dialogs import open_dialog
                open_dialog("pack_images", ep=ep)
        if ready:
            if st.button(f"Apply {len(ready)} pack upgrade{'s' if len(ready) != 1 else ''}", icon=":material/upgrade:",
                         key="ep_upgrades", type="primary",
                         help="Parts of the pack the engine can now draw: apply them to this reel"):
                out = flow.act("POST", f"/api/reels/{ep}/upgrades/apply", ok="Upgraded")
                if out is not None:
                    api.invalidate(f"reelpack:{ep}")
                    api.invalidate(f"reel:{ep}")
                    st.rerun()
        elif ups.get("waiting"):
            flow.muted(f"{len(ups['waiting'])} pack item{'s' if len(ups['waiting']) != 1 else ''} will be used when "
                       "the engine can draw them (nothing to do now)")
        for cid in ups.get("temporary_look") or []:
            flow.muted(f"{cid}: temporary look")


@st.dialog("Images", width="large", on_dismiss=lambda: _close_img())
def images_dialog(ep: str):
    with flow.guard("Images"):
        slots = (reel_pack(ep) or {}).get("slots") or []
        drop = st.file_uploader("Drop images", type=["png", "jpg", "jpeg", "webp"], accept_multiple_files=True,
                                key="im_drop", label_visibility="collapsed")
        if drop:
            sig = tuple((f.name, f.size) for f in drop)
            if st.session_state.get("im_seen") != sig:
                st.session_state["im_seen"] = sig
                _upload(ep, [(f.name, f.getvalue()) for f in drop], None)
        for s in slots:
            mark = "&#10003;" if s.get("status") == "filled" else "&#9675;"
            size = "x".join(str(x) for x in s.get("size") or []) or "1152x2048"
            extra = f" · key #{s['chroma']}" if s.get("chroma") and s.get("layer") != "bg" else ""
            st.html(f'<div class="rs-muted">{mark} {flow.esc(s["slot"])} · {flow.esc(size)}{flow.esc(extra)}</div>')
            with st.container(horizontal=True, gap="small"):
                if s.get("prompt"):
                    with st.popover("Prompt", icon=":material/content_copy:"):
                        st.code(s["prompt"], language=None)
                f = st.file_uploader(s["slot"], type=["png", "jpg", "jpeg", "webp"], key=f"im_{s['slot']}",
                                     label_visibility="collapsed")
                if f is not None and st.session_state.get(f"im_seen_{s['slot']}") != (f.name, f.size):
                    st.session_state[f"im_seen_{s['slot']}"] = (f.name, f.size)
                    _upload(ep, [(f.name, f.getvalue())], s["slot"])
        for m in st.session_state.pop("im_err", []) or []:
            flow.err(m)


def _upload(ep: str, files: list[tuple[str, bytes]], slot: str | None):
    try:
        out = api.post(f"/api/reels/{ep}/slots/drop", files=[("files", (n, b)) for n, b in files],
                       data={"slot": slot or ""}, timeout=300)
    except api.ApiDown:
        raise
    except api.ApiError as e:
        st.session_state["im_err"] = [str(e)]
        st.rerun(scope="fragment")
    for r in (out or {}).get("refused") or []:
        st.session_state.setdefault("im_err", []).append(f"{r['file']}: {r['error']}")
    api.invalidate(f"reelpack:{ep}")
    st.rerun(scope="fragment")


def _close_img():
    from .dialogs import _dismiss
    for k in [k for k in st.session_state if str(k).startswith("im_")]:
        st.session_state.pop(k, None)
    _dismiss()
