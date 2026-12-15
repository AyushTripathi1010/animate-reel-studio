"""Cast dialogs: New reel, Characters (roster), Voices library, voice change confirm, unlock confirm.

Opened with dialogs.open_dialog(name, ...) and re-opened by dialogs.show_pending (never from inside another dialog).
"""
from __future__ import annotations

import streamlit as st

from . import api, flow

DIALOGS = ("new_reel", "roster", "voices_library", "voice_confirm", "unlock_confirm")
TWIN = "Hindi + English"
LANG_LABEL = {"hinglish": "Hinglish", "hindi": "Hindi", "english": "English"}


def show(name: str, d: dict, P: dict, ep: str | None):
    from .dialogs import _dismiss
    if name == "new_reel":
        new_reel_dialog()
    elif name == "roster":
        roster_dialog(d.get("ep"), d.get("tag"))
    elif name == "voices_library":
        voices_library_dialog(d.get("ep"))
    elif name == "voice_confirm" and d.get("cid") and d.get("lid"):
        voice_confirm(d.get("ep"), d["cid"], d["lid"], d.get("affected") or [])
    elif name == "unlock_confirm" and d.get("cid"):
        unlock_confirm(d.get("ep"), d["cid"])
    else:
        _dismiss()


def roster() -> dict:
    try:
        r = api.cached("roster", 30.0, lambda: api.get("/api/roster") or {})
    except api.ApiDown:
        raise
    except api.ApiError:
        return {}
    return r if isinstance(r, dict) else {}


def presets() -> list[str]:
    try:
        return list(api.cached("presets", 300.0, lambda: api.get("/api/presets")) or ["comedy"])
    except api.ApiDown:
        raise
    except api.ApiError:
        return ["comedy"]


def _name(cid: str, chars: list[dict]) -> str:
    return next((c.get("name") or cid for c in chars if c.get("id") == cid), cid)


def chips(tags: list[str], n: int = 2) -> str:
    t = [str(x) for x in tags or []]
    out = "".join(f'<span class="chip">{flow.esc(x.replace("_", " "))}</span>' for x in t[:n])
    return out + (f'<span class="chip more">+{len(t) - n}</span>' if len(t) > n else "")


# ------------------------------------------------------------------ New reel
def _on_domain(doms: dict):
    d = doms.get(st.session_state.get("nr_domain")) or {}
    if d.get("genre") in presets():
        st.session_state["nr_genre"] = d["genre"]
    langs = d.get("languages") or []
    st.session_state["nr_lang"] = TWIN if len(langs) > 1 else (langs[0] if langs else "hinglish")
    st.session_state["nr_all"] = False


@st.dialog("New reel", width="large", on_dismiss=lambda: _close_new())
def new_reel_dialog():
    from .dialogs import close
    with flow.guard("New reel"):
        t_blank, t_ai = st.tabs(["Blank", "From AI"])
        with t_ai:
            from . import dialogs_pack
            done = dialogs_pack.from_ai("nrai")
            if done:
                st.session_state["_select_ep"] = done[0]
                _close_new()
                close()
        with t_blank:
            _blank_reel()


def _blank_reel():
    from .dialogs import _errors_box, _fail, close
    r = roster()
    doms = {d["id"]: d for d in r.get("domains") or [] if isinstance(d, dict) and d.get("id")}
    chars = [c for c in r.get("characters") or [] if isinstance(c, dict) and c.get("id")]
    title = st.text_input("Title", key="nr_title", placeholder="Uno Night")
    dom = st.segmented_control("Domain", list(doms), key="nr_domain",
                               format_func=lambda i: doms.get(i, {}).get("label") or i,
                               on_change=_on_domain, args=(doms,)) if doms else None
    picks = list(st.session_state.get("nr_chars") or [])
    st.session_state.setdefault("nr_all", False)
    show_all = st.toggle("All characters", key="nr_all", disabled=not dom)
    shown = [c["id"] for c in chars if show_all or not dom or dom in (c.get("tags") or []) or c["id"] in picks]
    st.pills("Characters", shown, key="nr_chars", selection_mode="multi",
             format_func=lambda i: _name(i, chars))
    notes = st.text_area("Direction", key="nr_notes", height=90, placeholder="Optional")
    genres = presets()
    langs = list(LANG_LABEL)
    if len((doms.get(dom) or {}).get("languages") or []) > 1:
        langs.append(TWIN)
    if st.session_state.get("nr_lang") not in langs:
        st.session_state["nr_lang"] = "hinglish"
    with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
        if st.session_state.get("nr_genre") not in genres:
            st.session_state["nr_genre"] = genres[0] if genres else None
        genre = st.selectbox("Genre", genres, key="nr_genre")
        lang = st.segmented_control("Language", langs, key="nr_lang", required=True,
                                    format_func=lambda x: LANG_LABEL.get(x, x))
    _errors_box("nr_err")
    if st.button("Create reel", type="primary", icon=":material/add:", key="nr_go",
                 disabled=not (title or "").strip()):
        body = {"title": title.strip(), "domain": dom, "genre": genre,
                "characters": list(st.session_state.get("nr_chars") or []), "notes": notes or ""}
        if lang == TWIN:
            body["languages"] = ["hindi", "english"]
        else:
            body["language"] = lang
        try:
            out = api.post("/api/reels", json=body)
        except api.ApiDown:
            raise
        except api.ApiError as e:
            _fail("nr_err", e)
            st.rerun(scope="fragment")
        st.session_state["_select_ep"] = (out or {}).get("id")
        _close_new()
        close()


def _close_new():
    from .dialogs import _dismiss
    for k in [k for k in st.session_state if str(k).startswith(("nr_", "nrai_"))]:
        st.session_state.pop(k, None)
    _dismiss()


# ------------------------------------------------------------------ Characters (roster)
def _add(ep: str, cid: str):
    out = flow.act("PUT", f"/api/reels/{ep}/extras", json={"add": [cid]})
    for w in (out or {}).get("warnings") or []:
        st.session_state.setdefault("ro_warn", []).append(str(w))
    api.invalidate("roster")
    api.invalidate(f"reel:{ep}")


def _save_entry(cid: str):
    role = (st.session_state.get(f"ro_role_{cid}") or "").strip() or None
    tags = list(st.session_state.get(f"ro_tags_{cid}") or [])
    flow.act("PUT", f"/api/roster/{cid}", json={"role": role, "tags": tags})
    api.invalidate("roster")


@st.dialog("Characters", width="large", on_dismiss=lambda: _close_roster())
def roster_dialog(ep: str | None, tag: str | None = None):
    from .sec_voices import avatar_html
    with flow.guard("Characters"):
        flow.muted("Every character you can use. Add one to the open reel, or change its role and tags "
                   "(the pencil). Voices are picked in step 2." if ep else
                   "Every character you can use. Open or make a reel to add characters to it.")
        r = roster()
        chars = [c for c in r.get("characters") or [] if isinstance(c, dict) and c.get("id")]
        tags = list(r.get("tags") or [])
        labels = {d["id"]: d.get("label") or d["id"] for d in r.get("domains") or [] if isinstance(d, dict)}
        opts = ["all", *tags, "untagged"]
        if "ro_tag" not in st.session_state:
            st.session_state["ro_tag"] = tag if tag in tags else "all"
        pick = st.pills("Tag", opts, key="ro_tag", label_visibility="collapsed",
                        format_func=lambda t: {"all": "All", "untagged": "Untagged"}.get(t, labels.get(t) or
                                                                                         t.replace("_", " ").title()))
        try:
            in_reel = {c["id"] for c in api.cached(f"reel:{ep}", 30.0, lambda: api.get(f"/api/reels/{ep}") or {})
                       .get("cast") or []} if ep else set()
        except api.ApiDown:
            raise
        except api.ApiError:
            in_reel = set()
        rows = [c for c in chars if pick in (None, "all") or (pick == "untagged" and not c.get("tags"))
                or pick in (c.get("tags") or [])]
        for m in st.session_state.pop("ro_warn", []) or []:
            flow.warn_line(m)
        flow.flash_errors()
        with st.container(height=420 if len(rows) > 5 else "content", key="ro_list", gap="small"):
            if not rows:
                flow.muted("No match")
            for i, c in enumerate(rows):
                cid = c["id"]
                v = c.get("voice") or {}
                with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"ro_row_{cid}"):
                    st.html(f'<div class="vt">{avatar_html(cid, c.get("name") or cid, str(c.get("look") or ""), i)}'
                            f'<div class="grow"><div class="nm">{flow.esc(c.get("name") or cid)}</div>'
                            f'<div class="rs-muted">{flow.esc(c.get("role") or "")} {chips(c.get("tags") or [], 3)}'
                            f'</div></div></div>')
                    st.html(f'<div class="rs-muted">{flow.esc(v.get("name") or "no voice")}</div>', width="content")
                    with st.popover("", icon=":material/edit:", type="tertiary", key=f"ro_edit_{cid}",
                                    help=f"Change {c.get('name') or cid}'s role and tags"):
                        st.text_input("Role", value=c.get("role") or "", key=f"ro_role_{cid}", max_chars=40)
                        st.multiselect("Tags", sorted(set(tags) | set(c.get("tags") or [])),
                                       default=c.get("tags") or [], key=f"ro_tags_{cid}", accept_new_options=True)
                        st.button("Save", key=f"ro_save_{cid}", type="primary", on_click=_save_entry, args=(cid,))
                    if not ep:
                        pass
                    elif cid in in_reel:
                        st.button("In this reel", key=f"ro_add_{cid}", disabled=True)
                    else:
                        st.button("Add to reel", key=f"ro_add_{cid}", type="secondary", icon=":material/add:",
                                  on_click=_add, args=(ep, cid), help="Put this character in the open reel")
        if ep:
            flow.muted("A character you add appears in the shots where the story places them. It only needs a "
                       "voice if it speaks.")


@st.dialog("Voices", width="large", on_dismiss=lambda: _close_roster())
def voices_library_dialog(ep: str | None):
    """Every library voice in one list: listen, star, and see who already uses it. Picking a voice for a
    character happens in step 2 (the row's list or Voice options), so there is one way to do it."""
    from .dialogs import _library_rows, filter_library, library_for
    with flow.guard("Voices"):
        d = library_for([])
        voices = [v for v in d.get("voices") or [] if isinstance(v, dict) and v.get("id")]
        flow.muted("Every voice in your library. Press play to listen, the star to keep a voice at the top of "
                   "the lists. To give a character a voice, go to step 2 Cast & voices.")
        if not voices:
            flow.muted("No voices in the library yet.")
            return
        picks = {}
        with st.container(horizontal=True, gap="small"):
            for field in ("gender", "age", "style"):
                opts = sorted({str(v.get(field)) for v in voices if v.get(field)})
                picks[field] = st.pills(field.title(), opts, key=f"ro_vf_{field}", label_visibility="collapsed") \
                    if len(opts) > 1 else None
        shown = filter_library(voices, picks["gender"], picks["age"], picks["style"])
        shown = sorted(shown, key=lambda v: (not v.get("starred"), str(v.get("name") or v["id"]).lower()))
        _library_rows(None, "", shown, {}, "browse", "ro_vlist")


def _close_roster():
    from .dialogs import _dismiss
    for k in [k for k in st.session_state if str(k).startswith("ro_")]:
        st.session_state.pop(k, None)
    api.invalidate("pipe:")
    _dismiss()


# ------------------------------------------------------------------ confirms
@st.dialog("Change voice", on_dismiss=lambda: _close_confirm())
def voice_confirm(ep: str | None, cid: str, lid: str, affected: list[dict]):
    from .dialogs import _errors_box, _fail, close, invalidate_voices
    st.html(f'<div class="nm">{flow.esc(_name(cid, roster().get("characters") or []))}</div>')
    from .dialogs import unique_titles
    for a, title in zip(affected, unique_titles(affected)):
        n = int(a.get("converted") or 0)
        right = f"{n} line{'s' if n != 1 else ''} re-convert" if n else ""
        st.html(f'<div class="rs-prog"><span>{flow.esc(title)}</span>'
                f'<small>{flow.esc(right)}</small></div>')
    _errors_box("vc_err")
    with st.container(horizontal=True, gap="small"):
        if st.button("Change", key="vc_go", type="primary", icon=":material/check:"):
            try:
                api.post(f"/api/characters/{cid}/voice/from-library", json={"library_id": lid, "episode": ep})
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("vc_err", e)
                st.rerun(scope="fragment")
            _close_confirm()
            invalidate_voices()
            close()
        if st.button("Cancel", key="vc_cancel", type="tertiary"):
            _close_confirm()
            close(refresh=False)


def _close_confirm():
    from .dialogs import _dismiss
    st.session_state.pop("cast_reset", None)
    _dismiss()


@st.dialog("Unlock voice", on_dismiss=lambda: _close_confirm())
def unlock_confirm(ep: str | None, cid: str):
    from .dialogs import _errors_box, _fail, also_in, close, invalidate_voices
    reels_ = also_in(cid, None)
    if reels_:
        flow.warn_line("Autopilot turns off in: " + ", ".join(reels_))
    _errors_box("uc_err")
    with st.container(horizontal=True, gap="small"):
        if st.button("Unlock", key="uc_go", type="primary", icon=":material/lock_open:"):
            try:
                api.post(f"/api/characters/{cid}/voice/lock", json={"locked": False})
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("uc_err", e)
                st.rerun(scope="fragment")
            invalidate_voices()
            close()
        if st.button("Cancel", key="uc_cancel", type="tertiary"):
            close(refresh=False)
