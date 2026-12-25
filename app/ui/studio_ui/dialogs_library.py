"""The Props & screens library (top bar): every thing, phone screen and action the video can draw.

Each card: a picture drawn by the engine (an action plays), the plain-English way to use it, the exact name for a
script or an AI pack, and Add to shot (reels made from an AI pack; a blank reel made here uses the first layout,
which has none of these). Routes: app/api/library_api.py. Opened with dialogs.open_dialog("library", ep=...)."""
from __future__ import annotations

import difflib
from urllib.parse import quote

import streamlit as st

from . import api, flow

DIALOGS = ("library",)
KINDS = {"all": "All", "item": "Things", "screen": "Phone screens", "clip": "Actions"}
PAGE = 9
COLS = 3


def show(name: str, d: dict, P: dict, ep: str | None):
    library_dialog(ep, d)


def _close():
    from .dialogs import _dismiss
    for k in [k for k in st.session_state if str(k).startswith("lib_")]:
        st.session_state.pop(k, None)
    _dismiss()


def rows() -> list[dict]:
    return list((api.cached("library", 300.0, lambda: api.get("/api/library") or {}) or {}).get("entries") or [])


def shots(ep: str) -> dict:
    return api.cached(f"library:shots:{ep}", 10.0, lambda: api.get(f"/api/episodes/{ep}/library-shots") or {})


def title(r: dict) -> str:
    return str(r["id"]).replace("-", " ").capitalize()


def pic_url(r: dict, what: str = "") -> str:
    what = what or ("anim" if r["kind"] == "clip" else "thumb")
    return api.media_url(f"/api/library/{r['kind']}/{quote(r['id'])}/{what}", r.get("v"))


def matches(r: dict, q: str) -> bool:
    q = q.strip().lower()
    if not q:
        return True
    hay = " ".join([r["id"], r["id"].replace("-", " "), " ".join(r.get("aliases") or []), r.get("summary") or "",
                    r.get("group_label") or "", r.get("say") or ""]).lower()
    return all(w in hay for w in q.split())


def search(all_rows: list[dict], q: str) -> tuple[list[dict], list[str]]:
    """(rows matching every word of q, nearest names when nothing matches: a typo still finds its card)."""
    hit = [r for r in all_rows if matches(r, q)]
    if hit or not q.strip():
        return hit, []
    names = {}
    for r in all_rows:
        for n in [r["id"], *(r.get("aliases") or [])]:
            names.setdefault(n, r["id"])
    near = difflib.get_close_matches(q.strip().lower().replace(" ", "-"), list(names), n=4, cutoff=.6)
    return [], list(dict.fromkeys(names[n] for n in near))


def shot_label(sh: dict) -> str:
    from .dialogs_sound import shot_label as sl
    return sl(sh, short=True)


# ------------------------------------------------------------------ dialog
@st.dialog("Props & screens", width="large", on_dismiss=_close)
def library_dialog(ep: str | None, d: dict):
    with flow.guard("Props & screens"):
        all_rows = rows()
        sh = shots(ep) if ep else {}
        can_add = bool(ep and sh.get("supported"))
        flow.muted("Everything the video can draw: things to hold, wear or set down, phone screens and actions. "
                   "Each card says how to use it and the exact name to write in a script or an AI pack."
                   + (" Add to shot puts it in a shot of this reel." if can_add else ""))
        if ep and not can_add and sh.get("why"):
            flow.muted(str(sh["why"]))
        adding = st.session_state.get("lib_adding")
        if adding and can_add:
            r = next((x for x in all_rows if f"{x['kind']}:{x['id']}" == adding), None)
            if r:
                add_panel(ep, r, sh.get("shots") or [])
                return
        flow.flash_errors()
        with st.container(horizontal=True, gap="small", vertical_alignment="center", key="lib_bar"):
            q = st.text_input("Search", key="lib_q", placeholder="Search: bottle, chai, slap, call...",
                              label_visibility="collapsed")
            kind = st.segmented_control("Kind", list(KINDS), key="lib_kind", format_func=KINDS.get,
                                        label_visibility="collapsed", required=True, default="all") or "all"
        pool = [r for r in all_rows if kind == "all" or r["kind"] == kind]
        groups = list(dict.fromkeys(r["group_label"] for r in pool))
        if len(groups) > 1:
            pick = st.pills("Group", groups, key=f"lib_grp_{kind}", selection_mode="multi",
                            label_visibility="collapsed") or []
            if pick:
                pool = [r for r in pool if r["group_label"] in pick]
        shown, near = search(pool, q)
        if near:
            by_id = {r["id"]: r for r in all_rows}
            flow.muted("Nothing called that. Did you mean: " + ", ".join(title(by_id[n]) + f" ({n})" for n in near
                                                                         if n in by_id) + "?")
            shown = [by_id[n] for n in near if n in by_id]
        elif not shown:
            flow.muted("Nothing matches. Try another word, or All.")
        key = (q, kind, tuple(st.session_state.get(f"lib_grp_{kind}") or []))
        if st.session_state.get("lib_key") != key:
            st.session_state["lib_key"], st.session_state["lib_page"] = key, 0
        page = int(st.session_state.get("lib_page") or 0)
        page = min(page, max(0, (len(shown) - 1) // PAGE))
        part = shown[page * PAGE:(page + 1) * PAGE]
        with st.container(key="lib_grid", gap="small"):
            for i in range(0, len(part), COLS):
                cols = st.columns(COLS, gap="small")
                for c, r in zip(cols, part[i:i + COLS]):
                    with c:
                        card(r, can_add)
        if len(shown) > PAGE:
            a, b, c = st.columns([1, 2, 1])
            if a.button("Previous page", key="lib_prev", disabled=page == 0, icon=":material/chevron_left:"):
                st.session_state["lib_page"] = page - 1
                st.rerun(scope="fragment")
            b.html(f'<div class="snd-page">{page * PAGE + 1}-{min(len(shown), (page + 1) * PAGE)} of '
                   f'{len(shown)}</div>')
            if c.button("Next page", key="lib_next", disabled=(page + 1) * PAGE >= len(shown),
                        icon=":material/chevron_right:"):
                st.session_state["lib_page"] = page + 1
                st.rerun(scope="fragment")


def card(r: dict, can_add: bool):
    k = f"{r['kind']}_{r['id']}"
    with st.container(key=f"lib_card_{k}", border=True, gap="small"):
        alt = f"{title(r)}: picture drawn by the video engine"
        st.html(f'<div class="lib-pic lib-{r["kind"]}"><img src="{flow.esc(pic_url(r))}" alt="{flow.esc(alt)}" '
                f'loading="lazy"></div>'
                f'<div class="lib-name"><b>{flow.esc(title(r))}</b><span class="chip">'
                f'{flow.esc(r.get("group_label") or "")}</span></div>'
                f'<div class="lib-how">{flow.esc(r.get("how") or "")}</div>'
                f'<div class="lib-use">Name to use: <code>{flow.esc(r["id"])}</code></div>')
        with st.container(horizontal=True, gap="small"):
            with st.popover("How to use", icon=":material/info:", type="tertiary"):
                details(r)
            if can_add and r.get("adds"):
                st.button("Add to shot", key=f"lib_add_{k}", icon=":material/add:", type="secondary",
                          on_click=_start_add, args=(r,), help="Put it in one shot of this reel")


def details(r: dict):
    st.html(f'<div class="lib-name"><b>{flow.esc(title(r))}</b></div>'
            f'<div class="rs-muted">{flow.esc(r.get("summary") or "")}</div>')
    if r["kind"] == "clip":
        st.html(f'<div class="lib-strip"><img src="{flow.esc(pic_url(r, "strip"))}" alt="{flow.esc(title(r))}: '
                'five moments of the action" loading="lazy"></div>')
    flow.muted("Name to use in a script or an AI pack:")
    st.code(r["id"], language=None)
    flow.muted("In a script (the shot's YAML):")
    st.code(r.get("write") or "", language="yaml", wrap_lines=True)
    flow.muted(f'In an AI chat, ask in words: "{r.get("say") or ""}"')
    if r.get("aliases"):
        flow.muted("Also understood: " + ", ".join(r["aliases"][:8]) + ". A small typo is read as the nearest name.")
    if r.get("states"):
        flow.muted("Looks: " + " / ".join(r["states"]) + f" (write {{item: {r['id']}, state: {r['states'][-1]}}})")
    if r.get("required"):
        flow.muted("Needs: " + ", ".join(r["required"]) + ".")
    if not r.get("adds"):
        flow.muted("Add it with its name in a script or an AI pack.")


def _start_add(r: dict):
    st.session_state["lib_adding"] = f"{r['kind']}:{r['id']}"


def _stop_add():
    st.session_state.pop("lib_adding", None)
    for k in [k for k in st.session_state if str(k).startswith("lib_f_")]:
        st.session_state.pop(k, None)


# ------------------------------------------------------------------ Add to shot
ADD_WHAT = {"held": "holds it", "wear": "wears it", "do": "does it", "screen": "has the phone"}


def add_panel(ep: str, r: dict, shot_rows: list[dict]):
    """One form: which shot, who, and the few choices this kind of thing has."""
    st.html(f'<div class="lib-addhead"><div class="lib-pic lib-{r["kind"]} lib-small"><img src="'
            f'{flow.esc(pic_url(r))}" alt=""></div><div><div class="lib-name"><b>Add {flow.esc(title(r))} to a shot'
            f'</b></div><div class="lib-how">{flow.esc(r.get("how") or "")}</div></div></div>')
    flow.flash_errors()
    if not shot_rows:
        flow.muted("This reel has no shots yet.")
        st.button("Back to the library", key="lib_back", on_click=_stop_add, icon=":material/arrow_back:")
        return
    ids = [s["id"] for s in shot_rows]
    by = {s["id"]: s for s in shot_rows}
    sid = st.selectbox("Shot", ids, key="lib_f_shot", format_func=lambda i: shot_label(by[i]))
    sh = by[sid]
    people = {c["id"]: c["name"] for c in sh.get("cast") or []}
    body = {"kind": r["kind"], "id": r["id"]}
    ready, why = True, ""
    adds = r.get("adds")
    if adds in ("held", "wear", "do", "screen", "action"):
        if not people:
            ready, why = False, "Nobody is in this shot: pick another shot."
        else:
            label = "Who does it" if adds == "action" else "Who " + ADD_WHAT.get(adds, "")
            pre = sh.get("speaker") if sh.get("speaker") in people else None
            body["who"] = st.selectbox(label.strip(), list(people), key=f"lib_f_who_{sid}", format_func=people.get,
                                       index=list(people).index(pre) if pre else 0)
    if adds == "held" and r.get("group") == "hand":
        body["hand"] = st.segmented_control("Hand", ["right", "left"], key="lib_f_hand", default="right",
                                            format_func=lambda h: f"{h.title()} hand", required=True)
    if adds == "action" and people:
        others = [p for p in people if p != body.get("who")]
        if not others:
            ready, why = False, "This shot has one person: an action needs two. Pick another shot."
        else:
            body["partner"] = st.selectbox("To whom", others, key=f"lib_f_partner_{sid}", format_func=people.get)
    if adds == "props":
        surf = sh.get("surfaces") or []
        if not surf:
            ready, why = False, ("Nothing in this place to set it on (no table, desk or counter): pick another shot"
                                 + (" or let someone hold it." if r.get("group") in ("hand", "two-hand") else "."))
        else:
            body["surface"] = st.selectbox("Stands on", surf, key=f"lib_f_surf_{sid}")
    if r.get("states") and adds in ("held", "wear", "props"):
        body["state"] = st.segmented_control("Look", r["states"], key="lib_f_state", default=r["states"][0],
                                             required=True)
    if adds in ("do", "action"):
        body["at"] = st.number_input("Starts at (s)", 0.0, 60.0, 0.4, 0.1, key="lib_f_at",
                                     help="Seconds from the start of the shot")
    if adds == "screen":
        hosts = r.get("hosts") or []
        opts = [h for h in ("hand", "full") if (h == "hand" and "held" in hosts) or (h == "full" and "pov" in hosts)]
        body["where"] = st.segmented_control(
            "Where", opts, key="lib_f_where", default=opts[0], required=True,
            format_func={"hand": "Phone in the hand", "full": "Whole picture is the phone"}.get)
        if body["where"] == "full":
            flow.muted("The shot becomes the phone the viewer reads (the person is not seen).")
        else:
            flow.muted("Text on a phone in the hand is too small to read in a wide shot: for words the viewer must "
                       "read, pick Whole picture is the phone.")
        ex = r.get("example") or {}
        fields = {}
        for f in r.get("required") or []:
            v = ex.get(f)
            if isinstance(v, (list, dict)):
                flow.muted(f"{f.title()}: the card's example is used ({_short(v)}). Change it in a pack.")
                continue
            fields[f] = st.text_input(f.title(), value=str(people.get(v, v) if isinstance(v, str) else v or ""),
                                      key=f"lib_f_field_{f}")
            if r.get("params", {}).get(f) in ("name", "cast"):
                inv = {n: i for i, n in people.items()}
                fields[f] = inv.get(fields[f].strip(), fields[f])
        body["fields"] = fields
    if not ready:
        flow.warn_line(why)
    with st.container(horizontal=True, gap="small", key="lib_addbtns"):
        if st.button("Add to shot", key="lib_go", type="primary", icon=":material/add:", disabled=not ready):
            n = sh.get("n")
            out = flow.act("POST", f"/api/episodes/{ep}/shots/{quote(str(sid))}/library", json=body)
            if out is not None:
                st.toast(f"Shot {n}: {out.get('done') or 'added'}")
                api.invalidate(f"library:shots:{ep}")
                api.invalidate(f"epdata:{ep}")
                api.invalidate("pipe:")
                _stop_add()
                st.rerun()
            else:
                st.rerun(scope="fragment")
        st.button("Back to the library", key="lib_back", on_click=_stop_add, icon=":material/arrow_back:",
                  type="tertiary")
    flow.muted("The video is made again with it (by itself with Autopilot, otherwise press Update video in step 6).")


def _short(v) -> str:
    if isinstance(v, list):
        bits = []
        for x in v[:3]:
            if isinstance(x, dict):
                bits.append(str(x.get("text") or x.get("from") or x.get("title") or "")[:24])
        return "; ".join(b for b in bits if b) or f"{len(v)} rows"
    return str(v)[:40]
