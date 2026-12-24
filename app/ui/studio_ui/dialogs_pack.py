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
    elif not into and not rep.get("pack_id_clash"):   # a new reel: say so when the reel list has that title
        for r in rep.get("reels") or []:
            if r.get("status") == "ok":
                clash = flow.same_title_note(r.get("title") or rep.get("title") or "")
                if clash:
                    flow.warn_line(clash)
    chips = []
    news = [c for c in rep.get("characters_new") or [] if isinstance(c, dict) and c.get("name")]
    for c in news:
        v = c.get("voice_name")
        chips.append(f"New character: {c['name']} (voice: {v})" if v else
                     f"New character: {c['name']} (no voice yet)")
    for loc in rep.get("locations_new") or []:
        chips.append(f"New place · {loc.get('name') or nice(loc.get('id'))}")
    empty = [s["slot"] for s in rep.get("slots") or [] if s.get("status") == "empty"]
    if empty:
        chips.append(f"Pictures to add · {len(empty)}")
    # (the pack's "upgrades" count is not shown: the parts the app can draw are used when the reel is made, and a
    # new place switches on by itself once its pictures are added, see pack_apply.settle_upgrades)
    if chips:
        st.html("".join(f'<span class="chip">{flow.esc(x)}</span>' for x in chips))
    if news:
        flow.muted(f"{'A new character is' if len(news) == 1 else 'New characters are'} added to Characters with "
                   "the voice in brackets, picked by the app. You can pick another voice in step 2 Cast & voices "
                   "before you lock it.")
    if empty:
        flow.muted(f"The pack asks for {len(empty)} picture{'s' if len(empty) != 1 else ''} made with an image AI. "
                   "After you create the reel, add them from its Story card (Add pack pictures). Until then a "
                   "stand-in is drawn, so the reel works either way.")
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


# ------------------------------------------------------------------ Reel card: pack strip (pictures, pack changes)
def reel_pack(ep: str) -> dict:
    try:
        return api.cached(f"reelpack:{ep}", 30.0, lambda: api.get(f"/api/reels/{ep}/pack") or {})
    except api.ApiDown:
        raise
    except api.ApiError:
        return {}


# what a pack change touches, in the owner's words (the pack's section names are internal)
UPGRADE_WHAT = {"location": "place", "emotions": "face", "expressions": "face", "poses": "pose", "props": "object",
                "held": "object in the hand", "cameras": "camera move", "transitions": "cut to the next shot",
                "focus": "close-up", "prop_text": "text on the object", "actions": "action", "character": "look"}
LAYER_NAME = {"bg": ("Back picture", "the whole background behind the characters"),
              "mg": ("Middle picture", "things between the background and the characters"),
              "fg": ("Front picture", "things close to the camera, in front of the characters"),
              "prop": ("Object picture", "an object a character holds or that stands in the shot")}


def nice(x) -> str:
    """'abandoned-house' / 'railway_waiting_room' -> 'Abandoned house' (never a bare id in front of the owner)."""
    t = str(x or "").replace("_", " ").replace("-", " ").strip()
    return t[:1].upper() + t[1:] if t else ""


def shots_text(nums: list[int]) -> str:
    """[1, 2, 3, 5] -> 'shots 1-3 and 5'."""
    nums = sorted({int(n) for n in nums if n})
    if not nums:
        return ""
    runs, a = [], nums[0]
    for p, n in zip(nums, nums[1:] + [None]):
        if n != p + 1:
            runs.append(f"{a}-{p}" if p > a else str(a))
            a = n
    body = runs[0] if len(runs) == 1 else ", ".join(runs[:-1]) + " and " + runs[-1]
    return ("shots " if len(nums) > 1 else "shot ") + body


def upgrade_lines(ready: list[dict], slots: list[dict], names: dict | None = None) -> list[str]:
    """One plain sentence per kind of change: 'Shots 1-5: the place changes from Abandoned house to Abandoned
    railway waiting room, night (its 2 pictures are not added yet ...)'."""
    names = names or {}
    loc_name = {s.get("id"): s.get("name") for s in slots if s.get("kind") == "location" and s.get("name")}
    empty_of = {}
    for s in slots:
        if s.get("status") == "empty":
            empty_of[s.get("id")] = empty_of.get(s.get("id"), 0) + 1
    groups: dict[tuple, list] = {}
    for u in ready:
        groups.setdefault((u.get("section"), str(u.get("wanted")), str(u.get("used"))), []).append(u.get("shot_no"))
    out = []
    for (sec_, wanted, used), nums in groups.items():
        where = shots_text([n for n in nums if n])
        where = (where[:1].upper() + where[1:] + ": ") if where else ""
        if sec_ == "character":
            out.append(f"{where}{names.get(wanted) or nice(wanted)} gets the look the pack asked for "
                       "(instead of the temporary one).")
            continue
        what = UPGRADE_WHAT.get(str(sec_), "part")
        w_name = loc_name.get(wanted) or names.get(wanted) or nice(wanted)
        line = f"{where}the {what} changes from {nice(used) or 'the stand-in'} to {w_name}."
        if sec_ == "location" and empty_of.get(wanted):
            k = empty_of[wanted]
            line += (f" Its {k} picture{'s are' if k != 1 else ' is'} not added yet. The shots switch to it by "
                     f"themselves once you add {'them' if k != 1 else 'it'} (Add pack pictures); apply now and the "
                     "app draws this place from simple shapes until then.")
        out.append(line)
    return out


def pack_strip(ep: str, names: dict | None = None):
    """The pack row of the Story card: pictures the pack asked for, and pack changes the app can now draw. Both
    are secondary: the Story card's main button stays Edit lines."""
    info = reel_pack(ep)
    if not info.get("pack"):
        return
    names = names or {}
    slots = info.get("slots") or []
    empty = [s for s in slots if s.get("status") == "empty"]
    ups = info.get("upgrades") or {}
    ready = ups.get("ready") or []
    with st.container(horizontal=True, gap="small", vertical_alignment="center", key="ep_packx_row"):
        if slots or ready:
            st.html('<div class="rs-rowl">From the pack</div>', width="content")
        if slots:
            lab = (f"Add pack pictures · {len(empty)} missing" if empty else
                   f"Pack pictures · all {len(slots)} added")
            if st.button(lab, icon=":material/image:", key="ep_images",
                         help="The pack asked for its own pictures (a background, things in front, objects). "
                              "Copy each picture's prompt to an image AI, then upload the picture here. Until then "
                              "the app draws a simple version."):
                from .dialogs import open_dialog
                open_dialog("pack_images", ep=ep)
        if ready:
            # (a place or object still waiting for its pictures is not listed here: it switches on by itself with
            # its last picture, see the Pack pictures dialog; the API keeps those apart as "for_pictures")
            lines = upgrade_lines(ready, slots, names)
            n = len(lines)
            many = "s" if n != 1 else ""
            with st.popover(f"Review pack changes · {n}", icon=":material/upgrade:", key="ep_upgrades_pop",
                            help="Parts of your pack the app drew with something close, because it could not "
                                 "draw them before. It can now. See what changes before you apply."):
                st.html('<div class="rs-label">What changes</div>')
                flow.muted("Some parts of your pack were drawn with something close, because the app could not "
                           "draw them yet. It can draw these now:")
                for line in lines:
                    st.html(f'<div class="rs-muted">&bull;&nbsp;{flow.esc(line)}</div>')
                flow.muted("Lines, recordings and voices stay as they are. Only the picture changes, so the video "
                           f"is made again ({again_text(ep)}). Not now? Close this: nothing changes.")
                if st.button(f"Apply {'these changes' if n != 1 else 'this change'}", icon=":material/check:",
                             key="ep_upgrades", type="primary"):
                    out = flow.act("POST", f"/api/reels/{ep}/upgrades/apply",
                                   ok=f"Applied {n} pack change{many}")
                    if out is not None:
                        api.invalidate(f"reelpack:{ep}")
                        api.invalidate(f"reel:{ep}")
                        st.rerun()
        elif ups.get("waiting"):
            k = len(ups["waiting"])
            flow.muted(f"{k} part{'s' if k != 1 else ''} of the pack the app cannot draw yet: a close match is used "
                       "for now (nothing to do).")
    for cid in ups.get("temporary_look") or []:
        flow.muted(f"{names.get(cid) or nice(cid)} has a temporary look until the app can draw the one the pack "
                   "asked for (nothing to do).")


def slot_title(s: dict) -> str:
    """'Abandoned railway waiting room, night · Front picture' (never 'railway_waiting_room/fg')."""
    lay = LAYER_NAME.get(str(s.get("layer")), ("Picture", ""))[0]
    return f"{s.get('name') or nice(s.get('id'))} · {lay}"


def slot_help(s: dict) -> str:
    """What the picture is and how to make it, in plain words (the colour advice matches the prompt: the app
    cuts out a flat pure green OR pink background by itself, or takes a see-through PNG)."""
    lay, what = LAYER_NAME.get(str(s.get("layer")), ("Picture", "a picture for this reel"))
    size = "x".join(str(x) for x in s.get("size") or []) or "1152x2048"
    if s.get("layer") == "bg":
        return f"{what.capitalize()}. Tall picture, {size} pixels or bigger."
    p = str(s.get("prompt") or "").lower()
    col = ("pure green (#00FF00)" if "00ff00" in p or "green" in p else
           "pure pink (#FF00FF)" if "ff00ff" in p or "magenta" in p or "pink" in p else
           "pure green (#00FF00) or pure pink (#FF00FF)")
    return (f"{what.capitalize()}. Everything else in the picture must be {col}, or see-through (PNG): "
            "the app cuts that part out by itself.")


def waiting_places(info: dict) -> dict[str, dict]:
    """{place / object id: {"shots": [1, 2], "used": "abandoned-house"}} for the pack's places and objects the
    reel's shots do not use yet (they use a stand-in until the pictures are added)."""
    ups = info.get("upgrades") or {}
    out: dict[str, dict] = {}
    ready = [dict(u, _ready=True) for u in ups.get("ready") or []]
    pics = [dict(u, _pictures=True) for u in ups.get("for_pictures") or []]
    for u in ready + pics + (ups.get("waiting") or []):
        w = u.get("wanted")
        w = (w.get("item") or w.get("value")) if isinstance(w, dict) else w
        if not isinstance(w, str):
            continue
        row = out.setdefault(w, {"shots": [], "used": u.get("used"), "ready": bool(u.get("_ready")),
                                 "for_pictures": bool(u.get("_pictures"))})
        if u.get("shot_no"):
            row["shots"].append(u["shot_no"])
    return out


def video_mode(ep: str | None) -> str:
    """How a changed picture reaches the video: 'auto' (Autopilot makes it again by itself), 'update' (a video
    exists: press Update video) or 'make' (no video yet: the first one shows it)."""
    if not ep:
        return "make"
    try:
        P = api.pipeline(ep, lite=True, max_age=5.0) or {}
    except api.ApiDown:
        raise
    except api.ApiError:
        return "make"
    ap = P.get("autopilot") or {}
    if ap.get("on") and ap.get("render", True):
        return "auto"
    vids = flow.sec(P, "render").get("videos") or {}
    return "update" if any(isinstance(v, dict) and v.get("exists") for v in vids.values()) else "make"


VIDEO_AFTER = {"auto": "the video is made again by itself (Autopilot is on)",
               "update": "press Update video in step 6 to see it in the video",
               "make": "the video you make in step 6 shows it"}


def again_text(ep: str | None) -> str:
    """'by itself with Autopilot' or 'press Update video in step 6': the words for 'the video is made again'."""
    return {"auto": "by itself: Autopilot is on", "update": "press Update video in step 6",
            "make": "the video you make in step 6 has it"}[video_mode(ep)]


def where_text(nums: list[int], n_shots: int = 0) -> str:
    """'All shots of this reel' when the list covers the whole reel (a reel of 4 lines can have 5 shots: saying
    'shots 1-5' there puzzles), else 'Shots 1-3 and 5'."""
    got = sorted({int(n) for n in nums or [] if n})
    if n_shots and got == list(range(1, n_shots + 1)):
        return "All shots of this reel"
    t = shots_text(got) or "Its shots"
    return t[:1].upper() + t[1:]


def shot_count_note(shots: list[dict]) -> str:
    """One sentence when the reel has shots without a line, so 'shot 5' in a reel of '4 lines' makes sense."""
    shots = [x for x in shots or [] if isinstance(x, dict)]
    silent = sum(1 for x in shots if not x.get("speaker"))
    if not silent:
        return ""
    spoken = len(shots) - silent
    return (f"Shots are counted with the pictures that have no line too: this reel has {len(shots)} shots, "
            f"{spoken} with a line and {silent} without.")


def place_note(s: dict, n_empty: int, wait: dict | None, mode: str = "make", n_shots: int = 0) -> str:
    """What happens after the pictures of one place / object are added, in one sentence. mode: video_mode()."""
    what = "place" if s.get("kind") == "location" else "object"
    after = VIDEO_AFTER.get(mode, VIDEO_AFTER["make"])
    if wait:
        where = where_text(wait.get("shots") or [], n_shots)
        if n_empty:
            return (f"{where} use a stand-in {what} ({nice(wait.get('used')) or 'a simple one'}) for now. They switch "
                    f"to this {what} by themselves when its last picture is added "
                    f"({n_empty} still missing); then {after}.")
        if wait.get("ready"):
            return (f"{where} still use a stand-in {what}: open Review pack changes on the Story card and apply "
                    "it to use these pictures.")
        return (f"{where} use a stand-in {what} until the app can draw this one; nothing to do, it is kept for "
                "later.")
    if n_empty:
        return (f"Until its pictures are added the app draws this {what} from simple shapes. When you add a "
                f"picture, {after}.")
    return f"The reel uses this {what} and its pictures: when you replace one, {after}."


@st.dialog("Pack pictures", width="large", on_dismiss=lambda: _close_img())
def images_dialog(ep: str):
    with flow.guard("Images"):
        info = reel_pack(ep) or {}
        slots = info.get("slots") or []
        empty = [s for s in slots if s.get("status") == "empty"]
        waits = waiting_places(info)
        mode = video_mode(ep)
        from .sec_record import episode_data
        try:
            shots = ((episode_data(ep) or {}).get("episode") or {}).get("shots") or []
        except api.ApiError:          # the notes then name shot numbers without the count
            shots = []
        flow.muted("Your pack asked for its own pictures for this reel. For each one: press Copy image prompt, "
                   "give that text to an image AI (any free one), save the picture it makes, and upload it on the "
                   "same row. Each picture is checked, resized to fit and saved.")
        if waits and shot_count_note(shots):
            flow.muted(shot_count_note(shots))
        if empty:
            st.html(f'<div class="rs-warnl">{len(empty)} of {len(slots)} picture{"s" if len(slots) != 1 else ""} '
                    'still missing</div>')
        else:
            st.html('<div class="rs-okl">&#10003;&nbsp;Every picture is added. Upload again on a row to replace '
                    'it (the old one is kept as a backup).</div>')
        if len(empty) > 1:
            drop = st.file_uploader("Several pictures at once? Drop them here: they fill the missing rows in order",
                                    type=["png", "jpg", "jpeg", "webp"], accept_multiple_files=True, key="im_drop")
            if drop:
                sig = tuple((f.name, f.size) for f in drop)
                if st.session_state.get("im_seen") != sig:
                    st.session_state["im_seen"] = sig
                    _upload(ep, [(f.name, f.getvalue()) for f in drop], None)
        groups: dict[str, list[dict]] = {}
        for s in slots:
            groups.setdefault(str(s.get("id")), []).append(s)
        for gid, rows in groups.items():
            with st.container(border=True, key=f"im_place_{gid}"):
                n_empty = sum(1 for s in rows if s.get("status") == "empty")
                st.html(f'<div class="rs-slot"><b>{flow.esc(rows[0].get("name") or nice(gid))}</b></div>')
                wait = waits.get(gid)
                flow.muted(place_note(rows[0], n_empty, wait, mode, len(shots)))
                if wait and n_empty and wait.get("for_pictures"):
                    # the other way, for an owner without an image AI: switch now, drawn from simple shapes
                    what = "place" if rows[0].get("kind") == "location" else "object"
                    with st.popover(f"No image AI? Use this {what} now", icon=":material/help:",
                                    key=f"im_now_{gid}"):
                        flow.muted("Better: add the pictures below, the shots then switch by themselves. If you "
                                   f"cannot make them, switch now: the app draws this {what} from simple shapes, "
                                   "and any picture you add later is used from then on.")
                        if st.button("Switch the shots now", key=f"im_now_go_{gid}", icon=":material/check:"):
                            out = flow.act("POST", f"/api/reels/{ep}/upgrades/apply", json={"only": [gid]},
                                           ok=f"Switched: the shots now use this {what}")
                            if out is not None:
                                api.invalidate(f"reelpack:{ep}")
                                api.invalidate(f"reel:{ep}")
                                api.invalidate("pipe:")
                                st.rerun(scope="fragment")
                for s in rows:
                    done = s.get("status") == "filled"
                    mark = ('<span class="ok">&#10003; Added</span>' if done else
                            '<span class="warnt">&#9675; Missing</span>')
                    lay = LAYER_NAME.get(str(s.get("layer")), ("Picture", ""))[0]
                    st.html(f'<div class="rs-slot">{flow.esc(lay)} &nbsp;{mark}</div>'
                            f'<div class="rs-muted">{flow.esc(slot_help(s))}</div>')
                    with st.container(horizontal=True, gap="small", vertical_alignment="center"):
                        if s.get("prompt"):
                            with st.popover("Copy image prompt", icon=":material/content_copy:",
                                            help="The text to give an image AI for this picture (copy icon on the "
                                                 "right)"):
                                st.code(s["prompt"], language=None, wrap_lines=True)
                        f = st.file_uploader(f"Upload the {slot_title(s)}" + (" (replaces it)" if done else ""),
                                             type=["png", "jpg", "jpeg", "webp"], key=f"im_{s['slot']}",
                                             label_visibility="collapsed")
                        if f is not None and st.session_state.get(f"im_seen_{s['slot']}") != (f.name, f.size):
                            st.session_state[f"im_seen_{s['slot']}"] = (f.name, f.size)
                            _upload(ep, [(f.name, f.getvalue())], s["slot"])
        for m in st.session_state.pop("im_ok", []) or []:
            st.html(f'<div class="rs-okl">&#10003;&nbsp;{flow.esc(m)}</div>')
        for m in st.session_state.pop("im_err", []) or []:
            flow.err(m)


def plain_image_error(msg: str) -> str:
    """The image checker's words for people ('chroma', 'key out' are jargon)."""
    import re
    t = str(msg or "")
    m = re.search(r"no transparency and no flat chroma background to key out \(use pure #(\w{6})", t)
    if m:
        col = "pure green (#00FF00)" if m.group(1).lower() == "00ff00" else f"pure #{m.group(1).upper()}"
        return ("This picture's empty parts are not one flat colour and not see-through, so the app cannot cut "
                f"them out. Ask the image AI for a {col} background, or upload a see-through PNG.")
    return t.replace("Image refused: ", "Picture not used: ")


def _upload(ep: str, files: list[tuple[str, bytes]], slot: str | None):
    try:
        out = api.post(f"/api/reels/{ep}/slots/drop", files=[("files", (n, b)) for n, b in files],
                       data={"slot": slot or ""}, timeout=300)
    except api.ApiDown:
        raise
    except api.ApiError as e:
        st.session_state["im_err"] = [plain_image_error(str(e))]
        st.rerun(scope="fragment")
    for r in (out or {}).get("refused") or []:
        st.session_state.setdefault("im_err", []).append(f"{r['file']}: {plain_image_error(r['error'])}")
    st.session_state.setdefault("im_ok", []).extend(upload_messages(reel_pack(ep) or {}, out or {},
                                                                    video_mode(ep)))
    api.invalidate(f"reelpack:{ep}")
    api.invalidate("pipe:")
    st.rerun(scope="fragment")


def upload_messages(before: dict, out: dict, mode: str = "make") -> list[str]:
    """What an upload did, in one line per picture: 'Added the ... Front picture.' and what happens next
    (the place switched on, it waits for its other picture, or the next video shows it)."""
    slots = before.get("slots") or []
    by_slot = {s.get("slot"): s for s in slots}
    waits = waiting_places(before)
    switched = {}
    for c in out.get("switched") or []:
        w = c.get("wanted")
        w = (w.get("item") or w.get("value")) if isinstance(w, dict) else w
        switched.setdefault(w, []).append(c.get("shot_no"))
    filled_now = {r.get("slot") for r in out.get("filled") or []}
    msgs = []
    for r in out.get("filled") or []:
        s = by_slot.get(r.get("slot")) or {"id": r.get("slot")}
        gid = s.get("id")
        left = [x for x in slots if x.get("id") == gid and x.get("status") == "empty"
                and x.get("slot") not in filled_now]
        m = f"Added the {slot_title(s)}."
        if gid in switched:
            where = shots_text([n for n in switched[gid] if n]) or "its shots"
            m += (f" {where[:1].upper() + where[1:]} now use {s.get('name') or nice(gid)}: "
                  f"{VIDEO_AFTER.get(mode, VIDEO_AFTER['make'])}.")
        elif gid in waits and left:
            m += (f" Add the {', '.join(LAYER_NAME.get(str(x.get('layer')), ('picture',))[0].lower() for x in left)}"
                  f" too: then the shots switch to this {'place' if s.get('kind') == 'location' else 'object'}.")
        else:
            m += f" {VIDEO_AFTER.get(mode, VIDEO_AFTER['make'])[:1].upper()}{VIDEO_AFTER.get(mode, VIDEO_AFTER['make'])[1:]}."
        msgs.append(m)
    return msgs


def _close_img():
    from .dialogs import _dismiss
    for k in [k for k in st.session_state if str(k).startswith("im_")]:
        st.session_state.pop(k, None)
    _dismiss()
