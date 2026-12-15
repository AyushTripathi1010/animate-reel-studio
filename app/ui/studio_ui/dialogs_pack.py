"""Reel pack v3 in the UI: From AI (copy prompt -> paste answer -> apply), Paste pack on the Reel card, image slots
and upgrades (docs/PACK_V3_SPEC.md 14). Opened with dialogs.open_dialog(name, ...)."""
from __future__ import annotations

import streamlit as st

from . import api, flow

DIALOGS = ("ai_pack", "pack_images")
STATUS = {"ok": ("&#10003;", "rs-okl", "Ready to use"),
          "fixable": ("!", "rs-warnl", "Usable: small problems were fixed for you (see Details)"),
          "blocked": ("&#10007;", "rs-err", "Cannot be used yet: send the fix request below to the AI")}
LEVEL = {"E": "Error", "W": "Warning", "F": "Fixed", "I": "Note"}


def show(name: str, d: dict, P: dict, ep: str | None):
    from .dialogs import _dismiss
    if name == "ai_pack":
        ai_pack_dialog(d.get("ep"), bool(d.get("has_lines")), str(d.get("title") or ""))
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


SIZES = {"Full": "Full prompt (best): the whole guide with every character, place, prop and sound",
         "Short": "Short prompt: about half the size, for a chat that cuts off or refuses a long message"}


def copy_prompt(prefix: str, expanded: bool = True):
    """Step 1 of From AI: the prompt in a full-width, wrapped box (st.code has a copy icon at its top right)."""
    with st.expander("Step 1 · Copy the prompt into an AI chat", expanded=expanded, icon=":material/content_copy:"):
        size = st.radio("Prompt size", list(SIZES), key=f"{prefix}_psize", index=0, format_func=SIZES.get,
                        help="Both make the same kind of pack. Use Short only when the AI chat will not take Full.")
        text = kit_text("short" if size == "Short" else "paste")
        if text:
            flow.muted("Press the copy icon at the top right of the box, paste it into ChatGPT, Gemini or Claude, "
                       "add your idea or script at the end, and send.")
            st.code(text, language=None, height=220, wrap_lines=True)
            st.download_button("Download the prompt (.md)", data=text.encode("utf-8"), key=f"{prefix}_pdl",
                               file_name="PASTE_SHORT.md" if size == "Short" else "PASTE_INTO_AI.md",
                               mime="text/markdown", icon=":material/download:", type="tertiary", on_click="ignore")
        else:
            flow.err("The prompt files are missing (pack_kit/). Run tools/export_catalog.py once.")


# ------------------------------------------------------------------ paste / zip -> report
def _check(prefix: str, *, text: str | None = None, zfile=None, into: str | None = None) -> bool:
    pid = st.session_state.get(f"{prefix}_pid")
    try:
        if zfile is not None:
            rep = api.post("/api/packs/check-zip", files={"file": (zfile.name, zfile.getvalue())},
                           data={"pending_id": pid or "", "into": into or ""}, timeout=600)
        else:
            rep = api.post("/api/packs/check", json={"text": text or "", "pending_id": pid, "into": into},
                           timeout=600)
    except api.ApiDown:
        raise
    except api.ApiError as e:
        st.session_state[f"{prefix}_err"] = [str(e)] + e.errors
        return False
    st.session_state[f"{prefix}_rep"] = rep
    st.session_state[f"{prefix}_pid"] = rep.get("pending_id")
    return True


def pack_input(prefix: str, into: str | None = None):
    """Step 2: paste area + zip upload; each paste of the same pending pack is a patch / continuation."""
    rep = st.session_state.get(f"{prefix}_rep")
    usable = bool(rep) and rep.get("status") != "blocked" and not (rep.get("counts") or {}).get("E")
    if usable:
        # the pack is checked and usable: nothing else to paste. The box stays, folded, for a cut-off answer.
        st.html('<div class="rs-okl">&#10003;&nbsp;Step 2 · Done: the AI\'s answer is pasted and checked</div>')
        box = st.expander("Add the rest of the AI's answer (only if it was cut off)", expanded=False,
                          icon=":material/add_notes:")
    else:
        st.html('<div class="rs-rowl">Step 2 · ' + ("Paste the AI's fixed answer" if rep else
                                                     "Paste the AI's whole answer") + '</div>')
        box = st.container()
    ver = int(st.session_state.get(f"{prefix}_tv", 0))   # a new box after each check: it starts empty again
    with box:
        if rep:
            flow.muted("Whatever you paste here is added to the pack you already checked (Step 3 below shows the "
                       "result). " + ("Only needed when the AI's answer stopped in the middle."
                                      if usable else "Send the fix request (Step 3 below) to the AI first."))
        text = st.text_area("Paste the AI's answer", key=f"{prefix}_text" + (f"_{ver}" if ver else ""), height=150,
                            placeholder="%% REELPACK BEGIN v3 %% ..." if not rep else
                            "Paste the AI's answer to the fix request here",
                            label_visibility="collapsed")
    with box, st.container(horizontal=True, gap="small", vertical_alignment="center"):
        # never greyed out: a pasted text is only sent when the box loses focus, so a grey button would eat the
        # first click; an empty box answers in words instead
        if st.button("Check the pack", icon=":material/fact_check:", key=f"{prefix}_go",
                     type="primary" if not rep else "secondary",
                     help="Reads the pasted answer and lists anything to fix. Nothing is saved yet."):
            if (text or "").strip():
                if _check(prefix, text=text, into=into):   # on an error the pasted text stays in the box
                    st.session_state[f"{prefix}_tv"] = ver + 1
            else:
                st.session_state[f"{prefix}_err"] = ["Paste the AI's answer into the box first, then press Check "
                                                     "the pack."]
            st.rerun(scope="fragment")
    if into is None and not usable:
        z = st.file_uploader("Or upload a pack .zip", type=["zip"], key=f"{prefix}_zip",
                             help="A pack the AI gave you as a .zip file (instead of text)")
        if z is not None and st.session_state.get(f"{prefix}_zseen") != (z.name, z.size):
            st.session_state[f"{prefix}_zseen"] = (z.name, z.size)
            _check(prefix, zfile=z)
            st.rerun(scope="fragment")
    if rep and st.button("Start over with another answer", icon=":material/restart_alt:", key=f"{prefix}_new",
                         type="tertiary", help="Forget this pack and paste a different answer"):
        reset(prefix)
        st.rerun(scope="fragment")
    for m in st.session_state.pop(f"{prefix}_err", []) or []:
        flow.err(m)


def reset(prefix: str):
    for k in [k for k in st.session_state if str(k).startswith(prefix + "_")]:
        st.session_state.pop(k, None)


def apply_label(n_ok: int, n: int, into: str | None) -> str:
    """Verb + object, and where the pack goes."""
    if into:
        return "Fill this reel with the pack"
    if n_ok == n:
        return "Create the reel" if n == 1 else f"Create {n} reels"
    return f"Create {n_ok} of {n} reels"


def result_panel(prefix: str, rep: dict, into: str | None = None, blocked_why: str = "",
                 confirm: str | None = None) -> list[str] | None:
    """Step 3: status, counts, stand-ins, Copy fix request, Apply. Returns the applied episode ids."""
    nerr = (rep.get("counts") or {}).get("E") or 0
    n_ok = len([r for r in rep.get("reels") or [] if r.get("status") == "ok"])
    n_all = len(rep.get("reels") or [])
    go = apply_label(n_ok, n_all, into) if not rep.get("already_imported") else (
        "Open the reel it made" if n_all <= 1 else "Open the reels it made")
    if rep.get("already_imported"):
        step3 = f"Nothing else is needed: press {go}"
    elif rep.get("status") == "blocked" or not n_ok:
        step3 = "Fix the errors: send the fix request below to the AI, paste its answer in Step 2, check again"
    elif nerr:
        step3 = f"Read the errors in Details: press {go} now, or fix them first"
    elif confirm:
        step3 = f"Tick the box below (it replaces this reel's lines), then press {go}"
    else:
        step3 = f"Nothing else is needed: press {go}"
    st.html(f'<div class="rs-rowl">Step 3 · {flow.esc(step3)}</div>')
    icon, cls, label = STATUS.get(rep.get("status"), STATUS["blocked"])
    nw = (rep.get("counts") or {}).get("W") or 0
    if rep.get("status") == "ok" and nw:
        icon, cls, label = "!", "rs-warnl", f"Ready to use · {nw} warning{'s' if nw != 1 else ''} to read in Details"
    st.html(f'<div class="{cls}">{icon}&nbsp;{flow.esc(label)} · {flow.esc(rep.get("title") or "")}</div>'
            f'<div class="rs-muted">{flow.esc(rep.get("summary") or "")}</div>')
    if rep.get("already_imported"):
        flow.muted("This exact pack was imported before: nothing new. The button below opens the reel it made.")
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
        with st.expander("Copy the fix request for the AI", icon=":material/content_copy:"):
            flow.muted("Copy this into the same AI chat. Paste its answer into the box above and press Check the pack "
                       "again: the fix is merged into this pack.")
            st.code(rep["fix_request"], language=None, height=220, wrap_lines=True)
    mode = "new"
    clash = rep.get("pack_id_clash")
    if clash:
        mode = st.radio("This pack was imported before", ["new", "update"], key=f"{prefix}_mode", index=0,
                        format_func=lambda m: f"Keep both: import it again as a new pack ({clash['suggest']})"
                        if m == "new" else "Update the earlier import (its reels change)",
                        help="The AI reused the id of a pack you already imported")
    ok = [r for r in rep.get("reels") or [] if r.get("status") == "ok"]
    n = len(rep.get("reels") or [])
    label = apply_label(len(ok), n, into) if not rep.get("already_imported") else (
        "Open the reel it made" if n <= 1 else "Open the reels it made")
    if confirm and not rep.get("already_imported") and not st.checkbox(
            confirm, key=f"{prefix}_replace", help="This reel already has lines. Tick to swap them for the pack's."):
        blocked_why = blocked_why or "This reel already has lines: tick the box above to fill it with the pack."
    why = blocked_why or ("Fix the errors first (Copy the fix request above)" if rep.get("status") == "blocked"
                          or not ok else "")
    if why:
        flow.muted(why)
    if st.button(label, type="primary", icon=":material/download_done:", key=f"{prefix}_apply", disabled=bool(why),
                 help=why or None):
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


def from_ai(prefix: str, into: str | None = None, confirm: str | None = None) -> list[str] | None:
    """Step 1 copy the prompt -> step 2 paste the answer (or a .zip) -> step 3 check and apply."""
    rep = st.session_state.get(f"{prefix}_rep")
    copy_prompt(prefix, expanded=not rep)
    pack_input(prefix, into)
    if rep:
        return result_panel(prefix, rep, into, confirm=confirm)
    return None


@st.dialog("Paste AI pack", width="large", on_dismiss=lambda: _close_ai())
def ai_pack_dialog(ep: str | None, has_lines: bool = False, title: str = ""):
    """On the Story card: the pack always fills THIS reel (New reel > From AI makes a new one)."""
    from .dialogs import close
    with flow.guard("Pack"):
        if ep:
            st.html(f'<div class="rs-okl">&#10140;&nbsp;The pack fills this reel: {flow.esc(title or ep)}</div>')
            flow.muted("It must hold one reel. To make a NEW reel from a pack, close this and press New reel > "
                       "From AI. Have a .zip file? Use Import pack file.")
        done = from_ai("ap", ep, "Replace the lines this reel already has" if ep and has_lines else None)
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


@st.dialog("Pack images", width="large", on_dismiss=lambda: _close_img())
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
                    with st.popover("Copy image prompt", icon=":material/content_copy:", help="The text to give an image AI for this picture"):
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
