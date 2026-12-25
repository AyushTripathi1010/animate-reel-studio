"""Sounds dialog (My sounds, docs/SOUND_LIBRARY_SPEC.md section 7): browse the library (built-ins + mine), add
sounds (upload any file / video / zip, or record), edit a draft (trim, fades, volume, noise reduction, origin) and
save it, and add sounds to the shots of the open reel.

Opened with dialogs.open_dialog("sounds", ep=..., view="library" | "reel" | "add", shot=...) and re-opened by
dialogs.show_pending. State lives in st.session_state["snd"]; widget keys start with "snd_".
"""
from __future__ import annotations

import base64
import time
from urllib.parse import quote, urlencode

import streamlit as st

from . import api, flow

DIALOGS = ("sounds", "sound_delete", "cues")
VIEWS = {"reel": "This reel", "library": "Library", "add": "Add sounds"}
ORIGIN_FILTER = {"": "All origins", "own": "My recordings", "free-library": "Free library", "copied": "Copied",
                 "builtin": "Built-in"}
SORTS = {"new": "Newest first", "name": "By name", "used": "Most used first"}
ORIGIN_KINDS = ["own", "free-library", "copied"]
PAGE = 15
COPIED_NOTE = ("Kept out of your videos. When you use it, the render lists the exact time so you can add it in "
               "Instagram or YouTube.")


def show(name: str, d: dict, P: dict, ep: str | None):
    from .dialogs import _dismiss
    if name == "sounds":
        sounds_dialog(d.get("ep") or ep, d)
    elif name == "sound_delete" and d.get("sid"):
        delete_dialog(d["sid"], d.get("back") or {})
    elif name == "cues" and d.get("ep"):
        cues_dialog(d["ep"], d.get("variant") or "uncensored", d.get("bust") or "")
    else:
        _dismiss()


def _close():
    from .dialogs import _dismiss
    _dismiss()
    st.session_state.pop("snd", None)
    for k in [k for k in st.session_state if str(k).startswith("snd_")]:
        st.session_state.pop(k, None)


def _state(ep: str | None, d: dict) -> dict:
    s = st.session_state.get("snd")
    if not isinstance(s, dict) or s.get("_open") is not d:
        view = d.get("view") or ("reel" if ep else "library")
        if view == "reel" and not ep:
            view = "library"
        s = st.session_state["snd"] = {"_open": d, "goto": view, "shot": d.get("shot"), "page": 0}
    return s


def _goto(view: str, **kw):
    s = st.session_state.setdefault("snd", {})
    s["goto"] = view
    s.update(kw)


def _k(sid: str) -> str:
    """A widget-key-safe form of a sound id (no '.' or '-')."""
    return "".join(c if c.isalnum() or c == "_" else "_" for c in str(sid))


def _invalidate():
    api.invalidate("sounds:")


def meta() -> dict:
    try:
        return api.cached("sounds:meta", 60.0, lambda: api.get("/api/sounds/meta") or {})
    except api.ApiDown:
        raise
    except api.ApiError:
        return {"categories": [], "licences": [], "sources": [], "origins": [], "limits": {},
                "speech_cleanup": {"available": False}, "denoise": ["off", "light", "strong"]}


def _cats() -> dict[str, str]:
    return {c["id"]: c.get("label") or c["id"] for c in meta().get("categories") or []} or {"other": "Other"}


def _genres() -> list[str]:
    from .dialogs_cast import presets
    return presets()


def fmt_dur(x) -> str:
    try:
        x = float(x)
    except (TypeError, ValueError):
        return ""
    return f"{x:.1f} s" if x < 60 else f"{int(x // 60)}:{int(x % 60):02d}"


CUE_BADGE = ('<span class="snd-b cue" title="Not inside the video: the Cue sheet says when to add it in the '
             'Instagram or YouTube editor">Cue only</span>')


def _badges(s: dict) -> str:
    b = []
    if s.get("builtin"):
        b.append('<span class="snd-b">Built-in</span>')
    elif s.get("origin_kind") == "own":
        b.append('<span class="snd-b mine">Mine</span>')
    if s.get("licence"):
        lic = {"cc0": "CC0", "cc-by": "CC BY: credit", "zapsplat": "ZapSplat: credit"}.get(s["licence"], s["licence"])
        b.append(f'<span class="snd-b">{flow.esc(lic)}</span>')
    if s.get("origin_kind") == "copied":
        b.append('<span class="snd-b">Copied</span>')
    if s.get("bake") == "never":
        b.append(CUE_BADGE)
    if s.get("rights_override"):
        b.append('<span class="snd-b ok">Rights noted</span>')
    return "".join(b)


# ------------------------------------------------------------------ data
def _list(params: dict) -> dict:
    qs = urlencode({k: v for k, v in params.items() if v not in (None, "", [])}, doseq=True)
    return api.cached(f"sounds:list:{qs}", 10.0, lambda: api.get(f"/api/sounds?{qs}") or {})


def reel_sfx(ep: str) -> dict:
    return api.cached(f"sounds:sfx:{ep}", 10.0, lambda: api.get(f"/api/episodes/{ep}/sfx") or {})


def char_name(cid) -> str:
    """A character id as the owner knows it ('sir' -> 'Sharma Sir'): the name every other screen shows."""
    if not cid:
        return ""
    from .dialogs_cast import roster
    for c in roster().get("characters") or []:
        if isinstance(c, dict) and c.get("id") == cid and c.get("name"):
            return str(c["name"])
    return str(cid).replace("_", " ").title()


def shot_label(sh: dict, short: bool = False) -> str:
    """'Shot 2 · Bunty: "Arre yaar!"' (never the internal id). short=True cuts a long line for a dropdown."""
    line = str(sh.get("dialogue") or "").strip()
    who = str(sh.get("speaker_name") or "").strip() or char_name(sh.get("speaker"))
    if short and len(line) > 60:
        line = line[:59] + "…"
    n = sh.get("n")
    head = f"Shot {n}" if n else "Shot"
    if who and line:
        return f'{head} · {who}: "{line}"'
    return f"{head} · {line}" if line else f"{head} · no line (picture only)"


def _after_reel_write(ep: str):
    _invalidate()
    api.invalidate(f"epdata:{ep}")
    api.invalidate("pipe:")


# ------------------------------------------------------------------ dialog
@st.dialog("Sounds", width="large", on_dismiss=_close)
def sounds_dialog(ep: str | None, d: dict):
    s = _state(ep, d)
    goto = s.pop("goto", None)
    if goto:
        st.session_state["snd_view"] = VIEWS.get(goto, "Library")
    if s.get("draft"):
        edit_view(ep, s)
        return
    opts = [v for k, v in VIEWS.items() if k != "reel" or ep]
    if st.session_state.get("snd_view") not in opts:
        st.session_state["snd_view"] = "Library"
    # required: pressing the view that is already open keeps it open (it used to unselect it and show the Library)
    view = st.segmented_control("View", opts, key="snd_view", label_visibility="collapsed",
                                required=True) or "Library"
    flow.flash_errors()
    for m in s.pop("toast", []) or []:
        st.toast(m)
    with flow.guard("Sounds"):
        if view == "This reel" and ep:
            reel_view(ep, s)
        elif view == "Add sounds":
            add_view(ep, s)
        else:
            library_view(ep, s)


# ------------------------------------------------------------------ Library
def library_view(ep: str | None, s: dict):
    cats = _cats()
    c1, c2, c3 = st.columns([3, 1.4, 1.2])
    q = c1.text_input("Search", key="snd_q", placeholder="Search name, tag, description", label_visibility="collapsed")
    origin = c2.selectbox("Origin", list(ORIGIN_FILTER), key="snd_origin", format_func=ORIGIN_FILTER.get,
                          label_visibility="collapsed", help="Where the sound came from")
    sort = c3.selectbox("Sort", list(SORTS), key="snd_sort", format_func=SORTS.get, label_visibility="collapsed",
                        help="Order of the list")
    pick = st.pills("Category", list(cats), key="snd_cats", selection_mode="multi", format_func=cats.get,
                    label_visibility="collapsed") or []
    key = (q, origin, sort, tuple(pick), tuple(st.session_state.get("snd_tags") or []))
    if s.get("_lkey") != key:
        s["_lkey"], s["page"] = key, 0
    params = {"q": q.strip(), "category": list(pick), "tag": list(st.session_state.get("snd_tags") or []),
              "origin": origin, "sort": sort, "limit": PAGE, "offset": s.get("page", 0) * PAGE}
    data = _list(params)
    tags = list(((data.get("facets") or {}).get("tags") or {}).keys())
    chosen = list(st.session_state.get("snd_tags") or [])
    if tags or chosen:
        st.multiselect("Tags", sorted(set(tags) | set(chosen)), key="snd_tags", placeholder="Tags",
                       label_visibility="collapsed")
    rows = data.get("sounds") or []
    total = int(data.get("total") or 0)
    if s.get("shot") and ep:
        try:
            sh = next((x for x in reel_sfx(ep).get("shots") or [] if x.get("id") == s["shot"]), None)
        except api.ApiError:
            sh = None
        st.html('<div class="rs-okl">&#10140;&nbsp;Adding to ' + flow.esc(shot_label(sh, short=True) if sh else
                                                                   "the chosen shot")
                + ': press Add to this shot on a sound, then Add sound to shot.</div>')
    if not rows:
        flow.muted("No sounds match. Add your own in Add sounds.")
    with st.container(key="snd_list", gap="small"):
        for r in rows:
            sound_row(ep, r, s)
    if total > PAGE:
        p = s.get("page", 0)
        a, b, c = st.columns([1, 2, 1])
        if a.button("Previous page", key="snd_prev", disabled=p == 0):
            s["page"] = p - 1
            st.rerun()
        b.html(f'<div class="snd-page">{p * PAGE + 1}-{min(total, (p + 1) * PAGE)} of {total}</div>')
        if c.button("Next page", key="snd_next", disabled=(p + 1) * PAGE >= total):
            s["page"] = p + 1
            st.rerun()
    deleted_sounds()


def trash_rows() -> list[dict]:
    """GET /api/sounds/trash: deleted sounds that can still be restored (30 days)."""
    try:
        return api.cached("sounds:trash", 10.0, lambda: api.get("/api/sounds/trash") or {}).get("trash") or []
    except api.ApiDown:
        raise
    except api.ApiError:
        return []


def restore_button(sid: str, name: str, key: str, disabled: bool = False, primary: bool = False):
    if st.button("Restore sound", key=key, icon=":material/restore_from_trash:", disabled=disabled,
                 type="primary" if primary and not disabled else "secondary",
                 help="A sound with this id exists again: rename or delete that one first" if disabled else
                 f"Puts {name} back in My sounds, with its name, tags and edits; reels that use it work again"):
        if flow.act("POST", f"/api/sounds/{quote(sid)}/restore", ok=f"Restored {name}") is not None:
            _invalidate()
            api.invalidate("sounds:trash")
            api.invalidate("sounds:sfx:")
            api.invalidate("pipe:")
            st.rerun()


def deleted_sounds():
    """The bottom of the Library: deleted sounds, kept 30 days, each with Restore sound."""
    rows = trash_rows()
    if not rows:
        return
    with st.expander(f"Deleted sounds · {len(rows)} (kept for 30 days)", icon=":material/delete:",
                     key="snd_trash"):
        flow.muted("Sounds you deleted stay here for 30 days, then they are gone for good. Restore one to use it "
                   "again; reels that still use it work again.")
        for r in rows:
            used = r.get("used_in") or []
            bits = [f"{r.get('days_left', 0)} day{'s' if r.get('days_left') != 1 else ''} left"]
            if used:
                bits.append("still in " + ", ".join(str(u.get("title") or u.get("ep")) for u in used[:3]))
            with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"snd_tr_{_k(r['id'])}"):
                st.html(f'<div class="vl"><div class="nm">{flow.esc(r.get("name") or r["id"])}</div>'
                        f'<div class="rs-muted">{flow.esc(" · ".join(bits))}</div></div>')
                st.space("stretch")
                restore_button(r["id"], r.get("name") or r["id"], f"snd_tr_rs_{_k(r['id'])}",
                               disabled=not r.get("can_restore"))


def sound_row(ep: str | None, r: dict, s: dict):
    sid = r["id"]
    k = _k(sid)
    with st.container(key=f"snd_row_{k}", border=True):
        a, b = st.columns([3.2, 2])
        used = int(r.get("used") or 0)
        sub = [fmt_dur(r.get("duration")), _cats().get(r.get("category"), r.get("category") or "")]
        if used:
            sub.append(f"used in {used} reel{'s' if used != 1 else ''}")
        if r.get("origin_kind") == "copied" and r.get("copied_from"):
            sub.append(f"from {r['copied_from']}")
        a.html(f'<div class="snd-name"><b>{flow.esc(r.get("name") or sid)}</b> <code>{flow.esc(sid)}</code></div>'
               f'<div class="snd-sub">{_badges(r)}<span>{flow.esc(" · ".join(x for x in sub if x))}</span></div>')
        with b:
            st.audio(api.media_url(r["audio"]))
        acts = st.container(horizontal=True, gap="small")
        if ep and not r.get("audition_only"):
            with acts.popover("Add to this shot" if s.get("shot") else "Add to reel", icon=":material/add:",
                              help="Pick the shot and the moment this sound plays"):
                add_form(ep, r, s)
        if not r.get("builtin"):
            with acts.popover("Name and tags", icon=":material/edit_note:", help="Change the name, category and tags"):
                details_form(r)
            if acts.button("Edit sound", key=f"snd_reedit_{k}", icon=":material/content_cut:"):
                out = flow.act("POST", f"/api/sounds/{quote(sid)}/reedit")
                if out and out.get("draft"):
                    s["draft"] = out["draft"]["draft_id"]
                    st.rerun()
            if acts.button("Delete sound", key=f"snd_del_{k}", icon=":material/delete:", help="Asks first"):
                from .dialogs import open_dialog
                back = st.session_state.get("dialog") or {}
                open_dialog("sound_delete", sid=sid, label=r.get("name"),
                            back={k2: v for k2, v in back.items() if k2 in ("ep", "view", "shot")})
                st.session_state.pop("snd", None)
                st.rerun()
        elif r.get("hint"):
            acts.html(f'<span class="snd-sub">{flow.esc(r["hint"])}</span>')


def add_form(ep: str, r: dict, s: dict):
    sid = r["id"]
    k = _k(sid)
    try:
        shots = reel_sfx(ep).get("shots") or []
    except api.ApiDown:
        raise
    except api.ApiError as e:
        flow.err(f"Shots: {e}")
        return
    if not shots:
        flow.muted("This reel has no shots yet")
        return
    ids = [sh.get("id") for sh in shots]
    labels = {sh.get("id"): shot_label(sh, short=True) for sh in shots}
    pre = s.get("shot") if s.get("shot") in ids else ids[0]
    shot = st.selectbox("Shot", ids, index=ids.index(pre), key=f"snd_add_shot_{k}", format_func=labels.get)
    at = st.number_input("At (s)", value=0.0, step=0.1, key=f"snd_add_at_{k}",
                         help="Seconds from the start of the shot; negative = from the end")
    vol = st.slider("Volume (dB)", -24.0, 12.0, float(r.get("gain_db") or 0.0), 0.5, key=f"snd_add_vol_{k}")
    if r.get("bake") == "never":
        flow.warn_line("Copied sound: it stays out of your video. After Make video, the Cue sheet (step 6) says "
                       "when to add it in the Instagram or YouTube editor.")
    if st.button("Add sound to shot", key=f"snd_add_go_{k}", type="primary", icon=":material/add:"):
        n = next((sh.get("n") for sh in shots if sh.get("id") == shot), None)
        out = flow.act("POST", f"/api/episodes/{ep}/shots/{quote(str(shot))}/sfx",
                       json={"sound": sid, "at": round(float(at), 2), "gain_db": round(float(vol), 1)},
                       ok=f"Added {r.get('name') or sid} to shot {n or shot}")
        if out is not None:
            _after_reel_write(ep)
            s.setdefault("toast", []).extend(str(w) for w in out.get("warnings") or [])
            s.pop("shot", None)
            st.rerun()


def details_form(r: dict):
    sid = r["id"]
    k = _k(sid)
    cats = _cats()
    with st.form(f"snd_det_{k}", border=False):
        name = st.text_input("Name", r.get("name") or "", max_chars=60)
        cat = st.selectbox("Category", list(cats), index=list(cats).index(r["category"]) if r.get("category") in cats
                           else 0, format_func=cats.get)
        tags = st.multiselect("Tags", sorted(set(r.get("tags") or [])), default=r.get("tags") or [],
                              accept_new_options=True)
        gl = _genres()
        genres = st.multiselect("Genres (empty = all)", gl, default=[g for g in r.get("genres") or [] if g in gl])
        desc = st.text_input("Description", r.get("description") or "", max_chars=120)
        voice = st.checkbox("Has a voice in it", bool(r.get("has_voice")))
        vol = st.slider("Default volume (dB)", -24.0, 12.0, float(r.get("gain_db") or 0.0), 0.5)
        ai = st.checkbox("Show in AI catalog", bool(r.get("ai_catalog")), disabled=r.get("bake") == "never",
                         help="Packs written by an AI can use it by id (only sounds that go into the video)")
        if st.form_submit_button("Save details", type="primary"):
            body = {"name": name, "category": cat, "tags": tags, "genres": genres, "description": desc,
                    "has_voice": voice, "gain_db": vol, "ai_catalog": ai}
            if flow.act("PATCH", f"/api/sounds/{quote(sid)}", json=body, ok="Saved") is not None:
                _invalidate()
                st.rerun()


# ------------------------------------------------------------------ Delete
@st.dialog("Delete sound", on_dismiss=_close)
def delete_dialog(sid: str, back: dict):
    from .dialogs import open_dialog
    with flow.guard("Delete"):
        e = api.get(f"/api/sounds/{quote(sid)}")
        used = e.get("used_in") or []
        st.html(f'<div class="snd-name"><b>{flow.esc(e.get("name") or sid)}</b> <code>{flow.esc(sid)}</code></div>')
        if used:
            parts = []
            for u in used:
                nums = [int(x) for x in u.get("shot_n") or [] if str(x).isdigit()] or \
                    [int(m) for x in u.get("shots") or [] if (m := str(x).split("_", 1)[0]).isdigit()]
                where = (f"shot {nums[0]}" if len(nums) == 1 else
                         "shots " + ", ".join(str(n) for n in nums)) if nums else ""
                parts.append(f"{u.get('title') or u.get('ep')}" + (f" ({where})" if where else ""))
            flow.warn_line("Used in: " + "; ".join(parts) + ". If you delete it, those reels stop working (their "
                           "video cannot be made) until you restore it: each of them then shows a Restore sound "
                           "button.")
        flow.muted("It goes to Deleted sounds (at the bottom of Sounds > Library) for 30 days: press Restore sound "
                   "there to bring it back.")
        flow.flash_errors()
        a, b = st.columns(2)
        if a.button("Delete anyway" if used else "Move to trash", key="snd_del_go", type="primary",
                    width="stretch"):
            path = f"/api/sounds/{quote(sid)}" + ("?force=true" if used else "")
            if flow.act("DELETE", path, ok=f"Deleted {e.get('name') or sid}") is not None:
                _invalidate()
                open_dialog("sounds", **{**back, "view": back.get("view") or "library"})
                st.session_state.pop("snd", None)
                st.rerun()
        if b.button("Keep the sound", key="snd_del_no", width="stretch"):
            open_dialog("sounds", **{**back, "view": back.get("view") or "library"})
            st.session_state.pop("snd", None)
            st.rerun()


# ------------------------------------------------------------------ Add sounds
def parse_start(txt: str) -> float | None:
    txt = (txt or "").strip()
    if not txt:
        return 0.0
    try:
        if ":" in txt:
            parts = [float(p) for p in txt.split(":")]
            v = 0.0
            for p in parts:
                v = v * 60 + p
            return v
        return float(txt)
    except ValueError:
        return None


def _errs(rows) -> list[dict]:
    """The API's per-file errors ({file, message}) -> [{name, error}]."""
    return [{"name": x.get("file") or x.get("name") or "", "error": x.get("message") or x.get("error") or ""}
            for x in rows or [] if isinstance(x, dict)]


def _post_files(files: list, how: str, offset: float = 0.0) -> dict | None:
    try:
        out = api.post("/api/sounds/drafts", files=files, data={"how": how, "offset": str(offset)}, timeout=600)
        return {"drafts": out.get("drafts") or [], "errors": _errs(out.get("errors"))}
    except api.ApiDown:
        raise
    except api.ApiError as e:
        return {"drafts": [], "errors": _errs(e.data.get("errors")) or [{"name": "", "error": str(e)}]}


def add_view(ep: str | None, s: dict):
    m = meta()
    lim = m.get("limits") or {}
    left, right = st.columns(2, gap="medium")
    with left:
        st.html('<div class="snd-h">Upload</div>')
        up = st.file_uploader("Sound files, videos or a zip", type=None, accept_multiple_files=True,
                              key=f"snd_up_{s.get('upn', 0)}",
                              help=f"Any audio or video format · up to {lim.get('max_files', 50)} files · "
                                   f"{lim.get('max_upload_mb', 500)} MB each")
        start = st.text_input("Start at (mm:ss)", key="snd_start", placeholder="0:00",
                              help="For long videos: where the part you want begins (10 minutes are read from "
                                   "there)")
        off = parse_start(start)
        if off is None:
            flow.err("Start at: write mm:ss or seconds")
        why = ("Import sounds turns on when files are chosen: press Upload above (or drag files onto it)."
               if not up else "Fix Start at first." if off is None else "")
        if why:
            flow.muted(why)
        if st.button("Import sounds", key="snd_import", type="primary", icon=":material/upload:",
                     disabled=bool(why), help=why or "Read the chosen files; each one becomes a draft to edit below"):
            files = [("files", (f.name, f.getvalue())) for f in up or []]
            with st.spinner("Reading the files…"):
                res = _post_files(files, "upload", off or 0.0)
            s["import"] = res
            s["upn"] = s.get("upn", 0) + 1
            _invalidate()
            st.rerun()
        res = s.get("import") or {}
        for e in res.get("errors") or []:
            flow.err(f"{e.get('name') or 'File'}: {e.get('error')}")
        if res.get("drafts"):
            st.html(f'<div class="snd-ok">{len(res["drafts"])} sound{"s" if len(res["drafts"]) != 1 else ""} '
                    'ready to edit below</div>')
    with right:
        st.html('<div class="snd-h">Record</div>')
        from . import recorder
        take = recorder.recorder("snd_rec", max_s=min(30, int(lim.get("max_recording_s") or 120)))
        if take is not None:
            blob, nonce = take
            if nonce != s.get("last_take"):
                with st.spinner("Saving the take…"):
                    res = _post_files([("files", ("recording.wav", blob))], "recording")
                if res and res.get("drafts"):
                    s["last_take"] = nonce
                    s["draft"] = res["drafts"][0]["draft_id"]
                    s.pop("take_err", None)
                    _invalidate()
                    st.rerun()
                s["take_err"] = "; ".join(str(e.get("error")) for e in (res or {}).get("errors") or []) or \
                    "The take could not be saved"
                s["take_blob"] = base64.b64encode(blob).decode()
        if s.get("take_err"):
            flow.err(f"Recording: {s['take_err']}")
            if s.get("take_blob") and st.button("Save again", key="snd_take_again"):
                res = _post_files([("files", ("recording.wav", base64.b64decode(s["take_blob"])))], "recording")
                if res and res.get("drafts"):
                    s.pop("take_err", None)
                    s.pop("take_blob", None)
                    s["draft"] = res["drafts"][0]["draft_id"]
                    st.rerun()
        st.html('<div class="snd-tip">Tip: phone 20-30 cm from the Mac, volume high but not distorted, a quiet '
                'room. On a Mac set Control Center &gt; Mic Mode to Standard.</div>')
    drafts_list(s)


def drafts_list(s: dict):
    try:
        ds = api.cached("sounds:drafts", 5.0, lambda: (api.get("/api/sounds/drafts") or {}).get("drafts") or [])
    except api.ApiDown:
        raise
    except api.ApiError as e:
        flow.err(f"Drafts: {e}")
        return
    if not ds:
        return
    st.html(f'<div class="snd-h">Drafts ({len(ds)})</div>')
    keep = s.setdefault("keep_both", [])
    for dv in ds:
        did = dv["draft_id"]
        with st.container(key=f"snd_draft_{did}", border=True):
            a, b = st.columns([3, 2])
            name = (dv.get("suggest") or {}).get("name") or dv.get("original_name") or "Sound"
            sub = [fmt_dur(dv.get("duration")), str(dv.get("original_format") or ""),
                   {"recording": "recorded"}.get(dv.get("how"), "")]
            edit_of = dv.get("replace")   # a re-edit of a sound already in My sounds (saving overwrites it)
            a.html(f'<div class="snd-name"><b>{flow.esc(name)}</b> '
                   f'<span class="snd-sub">{flow.esc(dv.get("original_name") or "")}</span></div>'
                   f'<div class="snd-sub">{flow.esc(" · ".join(x for x in sub if x))}</div>'
                   + (f'<div class="rs-warnl">&#9998;&nbsp;Unfinished edit of {flow.esc(name)} (already in My '
                      'sounds). Finishing saves over it; discarding keeps the saved sound as it is.</div>'
                      if edit_of else ""))
            info = set(dv.get("info") or [])
            for msg in dv.get("messages") or []:
                a.html(f'<div class="rs-infol"><span class="rs-i">i</span>{flow.esc(msg)}</div>' if msg in info
                       else f'<div class="rs-warnl">&#9888;&nbsp;{flow.esc(msg)}</div>')
            with b:
                st.audio(api.media_url(dv["audio"]))
            dup = dv.get("duplicate_of")
            row = st.container(horizontal=True, gap="small")
            if dup and did not in keep:
                row.html(f'<span class="rs-warnl">Already in My sounds as \'{flow.esc(dup.get("name"))}\'</span>')
                if row.button("Skip this file", key=f"snd_skip_{did}"):
                    if flow.act("DELETE", f"/api/sounds/drafts/{did}") is not None:
                        api.invalidate("sounds:drafts")
                        st.rerun()
                if row.button("Keep both sounds", key=f"snd_keep_{did}"):
                    keep.append(did)
                    st.rerun()
                continue
            if row.button("Finish editing" if edit_of else "Edit & save", key=f"snd_edit_{did}", type="primary",
                          icon=":material/content_cut:",
                          help=f"Opens the editor; Save there replaces {name} in My sounds" if edit_of else
                          "Opens the editor: trim, name and tag it, then save it to My sounds"):
                s["draft"] = did
                st.rerun()
            if row.button("Discard changes" if edit_of else "Discard this draft", key=f"snd_discard_{did}",
                          help=f"{name} in My sounds stays as it is" if edit_of else "Throws this file away"):
                if flow.act("DELETE", f"/api/sounds/drafts/{did}") is not None:
                    api.invalidate("sounds:drafts")
                    st.rerun()


# ------------------------------------------------------------------ Edit (a draft)
def waveform_html(peaks: list, dur: float, a: float, b: float, h: int = 86) -> str:
    """The draft's waveform as plain divs (st.html sanitises SVG away): one bar per peak, the kept part in pink.
    Scaled to the loudest peak, so quiet recordings are still readable."""
    n = max(1, len(peaks))
    vals = []
    for p in peaks:
        try:
            hi = max(0.0, min(1.0, float(p[1] if isinstance(p, (list, tuple)) else p)))
            lo = max(0.0, min(1.0, -float(p[0]))) if isinstance(p, (list, tuple)) else hi
        except (TypeError, ValueError, IndexError):
            hi = lo = 0.0
        vals.append((hi, lo))
    top_peak = max([max(v) for v in vals] + [1e-3])
    bars = []
    for i, (hi, lo) in enumerate(vals):
        hi, lo = hi / top_peak, lo / top_peak
        t = (i + .5) / n * dur
        cls = "in" if a <= t <= b else "out"
        top = 50 - hi * 48
        hh = max(1.0, (hi + lo) * 48)
        bars.append(f'<i class="{cls}"><u style="top:{top:.1f}%;height:{hh:.1f}%"></u></i>')
    xa = 100 * a / dur if dur else 0
    xb = 100 * b / dur if dur else 100
    return (f'<div class="snd-wave" style="height:{h}px"><b class="keep" style="left:{xa:.2f}%;'
            f'width:{max(0.0, xb - xa):.2f}%"></b>' + "".join(bars) + "</div>")


def _draft(did: str) -> dict:
    return api.cached(f"sounds:draft:{did}", 30.0, lambda: api.get(f"/api/sounds/drafts/{did}") or {})


def _origin_block(k: str, o0: dict) -> tuple[dict, bool]:
    """Where is it from? (o0 = the current origin when re-editing) -> (origin body, save allowed)."""
    m = meta()
    lics = {x["id"]: x for x in m.get("licences") or []}
    labels = {"own": "My own recording", "free-library": "Free sound library",
              "copied": "Copied from a video, film or someone's reel"}
    kind = st.radio("Where is it from?", ORIGIN_KINDS, key=f"snd_o_{k}", format_func=labels.get,
                    index=ORIGIN_KINDS.index(o0.get("kind")) if o0.get("kind") in ORIGIN_KINDS else 0)
    o: dict = {"kind": kind}
    ok = True
    if kind == "free-library":
        a, b = st.columns(2)
        src = m.get("sources") or ["Other"]
        o["source_name"] = a.selectbox("Library", src, key=f"snd_os_{k}",
                                       index=src.index(o0["source_name"]) if o0.get("source_name") in src else 0)
        ll = list(lics)
        o["licence"] = b.selectbox("Licence", ll, key=f"snd_ol_{k}",
                                   index=ll.index(o0["licence"]) if o0.get("licence") in ll else 0,
                                   format_func=lambda x: (lics.get(x) or {}).get("label") or x)
        L = lics.get(o["licence"]) or {}
        if L.get("bake") == "never":
            flow.err("Not cleared for monetized reels: it will be kept out of videos")
        o["url"] = st.text_input("Page URL", value=o0.get("url") or "", key=f"snd_ou_{k}", placeholder="https://…")
        o["author"] = st.text_input("Author", value=o0.get("author") or "", key=f"snd_oa_{k}")
        if L.get("credit"):
            o["credit"] = st.text_input("Credit line (blank = made for you)", value=o0.get("credit") or "",
                                        key=f"snd_oc_{k}")
        if o["licence"] == "cc-by" and not (o["url"] and o["author"]):
            flow.muted("CC BY needs the author and the page URL")
            ok = False
    elif kind == "copied":
        o["copied_from"] = st.text_input("Where from?", value=o0.get("copied_from") or "", key=f"snd_ocf_{k}",
                                         placeholder="e.g. the 'Fahhh' meme reel, a film scene, a link")
        st.info(COPIED_NOTE, icon=":material/info:")
        if len((o["copied_from"] or "").strip()) < 3:
            ok = False
    if kind != "own":
        r0 = o0.get("rights") or {}
        own = st.checkbox("I have the rights to use this sound in my videos", value=bool(r0.get("override")),
                          key=f"snd_or_{k}")
        if own:
            note = st.text_input("Who gave permission / where you bought it", value=r0.get("note") or "",
                                 key=f"snd_orn_{k}")
            o["rights"] = {"override": True, "note": note}
            if len((note or "").strip()) < 5:
                flow.muted("Write who gave you the rights (at least 5 characters) to save")
                ok = False
    return o, ok


def edit_view(ep: str | None, s: dict):
    did = s["draft"]
    m = meta()
    cats = _cats()
    k = did[:10]
    try:
        dv = _draft(did)
    except api.ApiDown:
        raise
    except api.ApiError as e:
        flow.err(f"Draft: {e}")
        if st.button("Back to the list", key="snd_back_err"):
            s.pop("draft", None)
            st.rerun()
        return
    top = st.container(horizontal=True, vertical_alignment="center")
    if top.button("Back to the list", key="snd_back", icon=":material/arrow_back:"):
        s.pop("draft", None)
        s.pop("preview", None)
        st.rerun()
    replace = dv.get("replace")
    title = f"Edit '{(dv.get('sound') or {}).get('name') or replace}'" if replace else \
        (dv.get("original_name") or "New sound")
    top.html(f'<div class="snd-h">{flow.esc(title)}</div>')
    flow.flash_errors()
    sug = dv.get("suggest") or {}
    dur = float(dv.get("duration") or 0.0) or 0.05
    edit0 = dv.get("edit") or {}
    tr = sug.get("trim") or [0.0, dur]
    s0 = float(edit0.get("start", tr[0]) or 0.0)
    # editing a saved sound: its end None means the whole original (never the trim suggested for a new upload)
    e0 = float(edit0.get("end") if edit0.get("end") is not None else (dur if replace and edit0 else tr[1]))
    s0, e0 = max(0.0, min(s0, dur)), max(0.0, min(e0, dur))
    flow.note_lines(dv.get("messages"), dv.get("info"))
    try:
        pk = api.cached(f"sounds:peaks:{did}", 300.0, lambda: api.get(f"{dv['peaks_url']}?bins=300") or {})
    except api.ApiDown:
        raise
    except api.ApiError:
        pk = {}
    trim = st.slider("Trim (s)", 0.0, round(dur, 2), (round(s0, 2), round(e0, 2)), 0.01, key=f"snd_trim_{k}")
    st.html(waveform_html(pk.get("peaks") or [], dur, trim[0], trim[1]))
    st.audio(api.media_url(dv["audio"]))
    c1, c2, c3 = st.columns(3)
    auto = c1.toggle("Auto trim", key=f"snd_auto_{k}", value=bool(edit0.get("auto_trim")),
                     help="Cut silence at both ends again after noise reduction")
    fi = c2.number_input("Fade in (ms)", 0, 2000, value=edit0.get("fade_in_ms"), step=5, key=f"snd_fi_{k}",
                         placeholder="auto")
    fo = c3.number_input("Fade out (ms)", 0, 5000, value=edit0.get("fade_out_ms"), step=10, key=f"snd_fo_{k}",
                         placeholder="auto")
    vol = st.slider("Volume (dB)", -24.0, 12.0, float(edit0.get("gain_db") or 0.0), 0.5, key=f"snd_vol_{k}",
                    help="On top of the automatic level for the category")
    dn = st.segmented_control("Noise reduction", ["off", "light", "strong"], key=f"snd_dn_{k}", required=True,
                              default=edit0.get("denoise") or "off", format_func=str.title,
                              help="For sounds recorded from a phone speaker") or "off"
    use_cleaned = False
    sc = m.get("speech_cleanup") or {}
    if sc.get("available"):
        job = s.get("job")
        if job:
            j = api.safe("GET", f"/api/jobs/{job}", {})[0] or {}
            if j.get("status") in ("queued", "running"):
                flow.bar(float(j.get("progress") or 0), j.get("message") or "Cleaning…")
                time.sleep(1.0)
                st.rerun()
            elif j.get("status") == "failed":
                flow.err(f"Speech cleanup: {j.get('error') or j.get('message') or 'failed'}")
                s.pop("job", None)
            else:
                s.pop("job", None)
                api.invalidate(f"sounds:draft:{did}")
                st.rerun()
        if dv.get("has_cleaned"):
            use_cleaned = st.toggle("Use cleaned version", key=f"snd_uc_{k}", value=bool(edit0.get("use_cleaned")))
        elif not job and st.button("Speech cleanup (AI)", key=f"snd_clean_{k}", icon=":material/auto_fix_high:",
                                   help="Only for spoken meme lines: it removes non-speech sounds"):
            out = flow.act("POST", f"/api/sounds/drafts/{did}/cleanup", json={"mode": "speech"})
            if out and out.get("job"):
                s["job"] = out["job"].get("id")
                st.rerun()
    edit = {"start": round(trim[0], 3), "end": round(trim[1], 3), "auto_trim": bool(auto), "fade_in_ms": fi,
            "fade_out_ms": fo, "gain_db": float(vol), "denoise": dn, "use_cleaned": bool(use_cleaned)}
    st.divider()
    a, b = st.columns(2)
    name = a.text_input("Name", value=sug.get("name") or "Sound", max_chars=60, key=f"snd_name_{k}")
    cl = list(cats)
    cat = b.selectbox("Category", cl, index=cl.index(sug["category"]) if sug.get("category") in cl else 0,
                      key=f"snd_cat_{k}", format_func=cats.get)
    if st.button("Preview the edit", key=f"snd_prev_{k}", icon=":material/play_arrow:"):
        out = flow.act("POST", f"/api/sounds/drafts/{did}/preview", json={"category": cat, "edit": edit})
        if out:
            s["preview"] = {"did": did, **out}
            st.rerun()
    pv = s.get("preview") or {}
    if pv.get("did") == did and pv.get("audio"):
        st.audio(api.media_url(pv["audio"]))
        st.html(f'<div class="snd-sub">{fmt_dur(pv.get("duration"))} · peak {pv.get("peak_dbfs")} dBFS · loudness '
                f'{pv.get("lufs_m_max")} LUFS</div>')
        flow.note_lines(pv.get("messages"), pv.get("info"))
    try:
        all_tags = sorted(((api.cached("sounds:tags", 30.0, lambda: api.get("/api/sounds?limit=100&origin=own,"
                                                                            "free-library,copied") or {})
                            .get("facets") or {}).get("tags") or {}).keys())
    except api.ApiError:
        all_tags = []
    tags = st.multiselect("Tags", sorted(set(all_tags) | set(sug.get("tags") or [])), default=sug.get("tags") or [],
                          accept_new_options=True, key=f"snd_tags_{k}", max_selections=12)
    gl = _genres()
    a, b = st.columns([2, 1])
    old = dv.get("sound") or {}
    genres = a.multiselect("Genres (empty = all)", gl, default=[g for g in old.get("genres") or [] if g in gl],
                           key=f"snd_gen_{k}")
    voice = b.checkbox("Has a voice in it", value=bool(sug.get("has_voice")), key=f"snd_voice_{k}")
    desc = st.text_input("One-line description", value=old.get("description") or "", key=f"snd_desc_{k}",
                         max_chars=120)
    origin, ok = _origin_block(k, old.get("origin") or {"kind": "own"})
    body = {"name": name, "category": cat, "tags": tags, "genres": genres, "description": desc, "has_voice": voice,
            "origin": origin, "edit": edit, "replace": replace,
            "allow_duplicate": did in (s.get("keep_both") or []) or bool(s.get("dup_ok") == did)}
    if s.get("dup") and s["dup"].get("did") == did:
        flow.warn_line(f"Already in My sounds as '{s['dup'].get('name')}'")
    row = st.container(horizontal=True, gap="small")
    go = row.button("Save sound", key=f"snd_save_{k}", type="primary", disabled=not ok, icon=":material/save:")
    go_add = bool(ep) and not replace and row.button("Save and add to reel", key=f"snd_saveadd_{k}", disabled=not ok)
    if s.get("dup") and s["dup"].get("did") == did and row.button("Keep both sounds", key=f"snd_keep2_{k}"):
        s["dup_ok"] = did
        body["allow_duplicate"] = True
        go = True
    if go or go_add:
        try:
            out = api.post(f"/api/sounds/drafts/{did}/save", json=body)
        except api.ApiDown:
            raise
        except api.ApiError as e:
            if e.status == 409 and e.data.get("duplicate_of"):
                s["dup"] = {"did": did, **e.data["duplicate_of"]}
            else:
                st.session_state.setdefault("_flash_err", []).extend(
                    [str(e)] + [x.get("message") if isinstance(x, dict) else str(x)
                                for x in (e.data.get("errors") or [])[1:]])
            st.rerun()
            return
        snd = out.get("sound") or {}
        _invalidate()
        for key in [x for x in st.session_state if str(x).endswith(f"_{k}") and str(x).startswith("snd_")]:
            st.session_state.pop(key, None)
        for x in ("draft", "preview", "dup", "dup_ok"):
            s.pop(x, None)
        msgs = [f"Saved '{snd.get('name') or name}'"] + list(out.get("messages") or [])
        s["toast"] = msgs
        s["goto"] = "library"
        if go_add:
            st.session_state["snd_q"] = snd.get("id") or ""
        st.rerun()


# ------------------------------------------------------------------ This reel
def missing_rows(ep: str, err: str) -> list[dict]:
    """The deleted sounds a reel still uses, as the pipeline gives them ({id, name, shots, can_restore, in_trash,
    days_left}): from the trash, plus ids the error names that are past their 30 days."""
    import re
    named = []
    for sid in re.findall(r"sfx sound '([^']+)' is not in My sounds", err or ""):
        if sid not in named:
            named.append(sid)
    out = []
    for r in trash_rows():
        if any(u.get("ep") == ep for u in r.get("used_in") or []) or r["id"] in named:
            out.append({"id": r["id"], "name": r.get("name") or r["id"], "in_trash": True,
                        "can_restore": bool(r.get("can_restore")), "days_left": r.get("days_left"),
                        "shots": [n for u in r.get("used_in") or [] if u.get("ep") == ep
                                  for n in u.get("shot_n") or []]})
    have = {r["id"] for r in out}
    out += [{"id": sid, "name": sid, "in_trash": False, "can_restore": False, "shots": []}
            for sid in named if sid not in have]
    return out


def remove_missing_button(ep: str, r: dict, key: str, primary: bool = False):
    name = r.get("name") or r["id"]
    if st.button("Remove it from this reel", key=key, icon=":material/playlist_remove:",
                 type="primary" if primary else "secondary",
                 help=f"Takes {name} out of every shot of this reel; everything else in the reel stays"):
        if flow.act("POST", f"/api/episodes/{ep}/sounds/{quote(r['id'])}/remove",
                    ok=f"Removed {name} from this reel") is not None:
            _invalidate()
            api.invalidate("sounds:sfx:")
            api.invalidate("pipe:")
            st.rerun()


def deleted_in_reel(ep: str, err: str, where: str = "snd", rows: list[dict] | None = None) -> bool:
    """The reel names a sound that was deleted, so it cannot be read: one plain sentence, then each such sound
    with the two ways back: Restore sound (main) or Remove it from this reel. -> True when it showed something."""
    rows = rows if rows is not None else missing_rows(ep, err)
    if not rows:
        return False
    one = len(rows) == 1
    st.html('<div class="rs-warnl">&#9888;&nbsp;This reel uses ' + ("a sound" if one else f"{len(rows)} sounds") +
            ' you deleted, so the next steps wait and no video can be made. Restore the sound (it comes back '
            'with its name and edits), or remove it from this reel.</div>')
    for r in rows:
        nums = r.get("shots") or []
        shots_ = f" (shot{'s' if len(nums) != 1 else ''} {', '.join(str(n) for n in nums)})" if nums else ""
        if r.get("can_restore"):
            sub = f"deleted · {r.get('days_left', 0)} days left to restore it"
        elif r.get("in_trash"):
            sub = "deleted · a new sound has its id, so it cannot be restored: remove it from this reel"
        else:
            sub = "deleted more than 30 days ago, so it cannot be restored: remove it from this reel"
        with st.container(horizontal=True, vertical_alignment="center", gap="small",
                          key=f"{where}_miss_{_k(r['id'])}"):
            st.html(f'<div class="vl"><div class="nm">{flow.esc(r.get("name") or r["id"])}{flow.esc(shots_)}</div>'
                    f'<div class="rs-muted">{flow.esc(sub)}</div></div>')
            st.space("stretch")
            if r.get("can_restore"):
                restore_button(r["id"], r.get("name") or r["id"], f"{where}_miss_rs_{_k(r['id'])}", primary=True)
            remove_missing_button(ep, r, f"{where}_miss_rm_{_k(r['id'])}", primary=not r.get("can_restore"))
    return True


def reel_view(ep: str, s: dict):
    try:
        data = reel_sfx(ep)
    except api.ApiDown:
        raise
    except api.ApiError as e:
        if not deleted_in_reel(ep, str(e)):
            raise
        return
    shots = data.get("shots") or []
    missing = data.get("sounds_missing") or []
    if missing:
        gone = {r["id"]: r for r in trash_rows()}
        for sid in missing:
            t = gone.get(sid)
            with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"snd_miss_{_k(sid)}"):
                if t and t.get("can_restore"):
                    st.html(f'<div class="rs-warnl">&#9888;&nbsp;{flow.esc(t.get("name") or sid)} was deleted from '
                            'My sounds. Restore it, or remove it from its shots below.</div>')
                    restore_button(sid, t.get("name") or sid, f"snd_miss_rs_{_k(sid)}")
                else:
                    st.html(f'<div class="rs-warnl">&#9888;&nbsp;The sound "{flow.esc(sid)}" is not in My sounds '
                            'any more and cannot be restored: remove it from its shots below, or pick another '
                            'sound.</div>')
    if not shots:
        flow.muted("This reel has no shots yet")
    else:
        flow.muted("Every shot of the reel in order (a shot is one camera view; most have one line). Press Add sound "
                   "on a shot to pick a sound for it. Change a sound's time (seconds from the start of the shot) or "
                   "volume, then press the tick to save.")
    with st.container(height=480 if len(shots) > 4 else "content", key="snd_reel", gap="small"):
        for sh in shots:
            with st.container(key=f"snd_shot_{sh.get('id')}", border=True):
                hdr = st.container(horizontal=True, vertical_alignment="center")
                hdr.html(f'<div class="snd-shot">{flow.esc(shot_label(sh))}</div>')
                if hdr.button("Add sound", key=f"snd_addto_{sh.get('id')}", icon=":material/add:",
                              help="Opens the library to pick a sound for this shot"):
                    _goto("library", shot=sh.get("id"))
                    st.rerun()
                if sh.get("sfx"):
                    st.html('<div class="snd-cols"><span>Sound</span><span>At (s)</span><span>Volume (dB)</span>'
                            '<span>Listen</span><span>Save · Remove</span></div>')
                for r in sh.get("sfx") or []:
                    sfx_row(ep, sh, r)
    try:
        cu = api.get(f"/api/episodes/{ep}/cues")
    except api.ApiDown:
        raise
    except api.ApiError:
        cu = {}
    if cu.get("cues_text"):
        st.html('<div class="snd-h">Copied sounds: not inside the last video (add them in the Instagram or YouTube '
                'editor)</div>')
        st.code(human_cues(ep, cu["cues_text"], "uncensored"), language=None, wrap_lines=True)
    if cu.get("credits_text"):
        st.html('<div class="snd-h">Credits (paste into the caption)</div>')
        st.code(cu["credits_text"], language=None, wrap_lines=True)


def sfx_row(ep: str, sh: dict, r: dict):
    shot = str(sh.get("id"))
    k = f"{shot}_{r['i']}"
    cols = st.columns([2.4, 1, 1.6, 1.8, 1.4], vertical_alignment="center")
    badge = {"never": CUE_BADGE, "missing": '<span class="snd-b cue">Missing</span>'
             }.get(r.get("bake"), "")
    cols[0].html(f'<div class="snd-name">{flow.esc(r.get("label") or "")} {badge}</div>')
    try:
        at0 = float(str(r.get("at") or 0).rstrip("s"))
    except ValueError:
        at0 = 0.0
    at = cols[1].number_input("At", value=at0, step=0.1, key=f"snd_at_{k}", label_visibility="collapsed")
    g0 = float(r.get("gain_db") or 0.0)
    vol = cols[2].slider("Volume", -24.0, 12.0, max(-24.0, min(12.0, g0)), 0.5, key=f"snd_g_{k}",
                         label_visibility="collapsed")
    with cols[3]:
        if r.get("playable_url"):
            st.audio(api.media_url(r["playable_url"]))
    expect = {x: r.get(x) for x in ("sound", "name", "file") if r.get(x) is not None}
    b = cols[4].container(horizontal=True, gap="small")
    if b.button("", key=f"snd_save_{k}", icon=":material/check:", help="Save",
                disabled=abs(at - at0) < 1e-6 and abs(vol - g0) < 1e-6):
        if flow.act("PATCH", f"/api/episodes/{ep}/shots/{quote(shot)}/sfx/{r['i']}",
                    json={"expect": expect, "at": round(float(at), 2), "gain_db": round(float(vol), 1)},
                    ok="Saved") is not None:
            _after_reel_write(ep)
        st.rerun()
    if b.button("", key=f"snd_rm_{k}", icon=":material/close:", help="Remove"):
        qs = urlencode({f"expect_{x}": v for x, v in expect.items()})
        if flow.act("DELETE", f"/api/episodes/{ep}/shots/{quote(shot)}/sfx/{r['i']}?{qs}", ok="Removed") is not None:
            _after_reel_write(ep)
        st.rerun()


# ------------------------------------------------------------------ Video card
def _cues(ep: str, variant: str, bust) -> dict:
    return api.cached(f"sounds:cues:{ep}:{variant}:{bust}", 30.0,
                      lambda: api.get(f"/api/episodes/{ep}/cues?variant={variant}") or {})


def cue_count(ep: str, variant: str, bust) -> int:
    """How many copied (cue-only) sounds the owner must add in the Instagram or YouTube editor."""
    try:
        cu = _cues(ep, variant, bust)
    except api.ApiDown:
        raise
    except api.ApiError:
        return 0
    n = len(cu.get("cues") or [])
    if not n and cu.get("cues_text"):
        n = sum(1 for ln in cu["cues_text"].splitlines() if ln[:2].strip().isdigit())
    return n


def human_cues(ep: str, text: str, variant: str = "") -> str:
    """The engine's cue sheet in the owner's words: the reel's title instead of its id, 'Shot 4' instead of
    'shot 04_sir', the character's name instead of its id, and the editor named (not 'the app')."""
    import re
    if not text:
        return text
    P = st.session_state.get("_P_run") or {}
    title = flow.sec(P, "episode").get("title") if flow.sec(P, "episode").get("id") == ep else None
    try:
        shots = reel_sfx(ep).get("shots") or []
    except api.ApiDown:
        raise
    except api.ApiError:
        shots = []
    num = {str(sh.get("id")): sh.get("n") for sh in shots if sh.get("id")}
    spk_of = {str(sh.get("id")): str(sh.get("speaker") or "") for sh in shots if sh.get("id")}
    from .sec_render import exists
    vids = (flow.sec(P, "render").get("videos") or {}) if flow.sec(P, "episode").get("id") == ep else {}
    one_version = bool(vids) and not exists(vids.get("clean"))   # no beeped version: no need to name the version
    spk_ids = {str(sh.get("speaker")) for sh in shots if sh.get("speaker")}

    def k_(x) -> str:   # the engine writes str(id).title() ('Vikram_Boss'): compare ids without case or '_'
        return re.sub(r"[\s_]+", " ", str(x or "")).strip().lower()
    names = {k_(i): (next((sh.get("speaker_name") for sh in shots
                           if sh.get("speaker") == i and sh.get("speaker_name")), None)
                     or char_name(i)) for i in spk_ids}
    word = {"uncensored": "uncensored video", "clean": "beeped video"}
    out = []
    total = None        # the video's length (from the first line): no cue may end after the video does

    def clamp(m) -> str:
        def sec(mm, ss):
            return int(mm) * 60 + float(ss)
        a, b = sec(m.group(2), m.group(3)), sec(m.group(4), m.group(5))
        if total is None or b <= total + 0.05:
            return m.group(0)
        b = max(a, total)
        return f"{m.group(1)}{m.group(2)}:{m.group(3)} - {int(b // 60):02d}:{b % 60:04.1f}"
    for i, ln in enumerate(text.splitlines()):
        if i == 0 and ln.startswith("Sounds to add in the app:"):
            m = re.match(r"Sounds to add in the app: (.*?)(?: \((\w+)(, [\d.]+ s)?\))?$", ln)
            if m and m.group(3):
                total = float(m.group(3).strip(", s"))
            if m:
                vw = word.get(m.group(2), m.group(2)) if m.group(2) else ""
                if one_version and m.group(2) == "uncensored":
                    vw = "video"
                ln = (f"Sounds to add in the Instagram or YouTube editor: {title or m.group(1)}" +
                      (f" ({vw}{m.group(3) or ''})" if m.group(2) else ""))
        # where the sound goes: the engine names the line of the same shot (the sound plays DURING it) or, for a
        # shot nobody speaks in, the line of an earlier shot (the sound comes AFTER it)
        ln = re.sub(r"\bshot (\S+) \(after ([^:()]+): ",
                    lambda m: f"shot {m.group(1)} (" + (
                        "during " if spk_of.get(m.group(1)) and k_(spk_of[m.group(1)]) == k_(m.group(2))
                        else "after ") +
                    f"{names.get(k_(m.group(2))) or char_name(m.group(2).lower())}'s line: ", ln)
        ln = re.sub(r"\bshot (\S+)", lambda m: f"Shot {num[m.group(1)]}" if m.group(1) in num else
                    f"Shot {int(m.group(1).split('_', 1)[0])}" if m.group(1).split("_", 1)[0].isdigit()
                    else m.group(0), ln)
        ln = re.sub(r"^(\s*)(\d+):(\d\d(?:\.\d+)?) - (\d+):(\d\d(?:\.\d+)?)", clamp, ln)
        out.append(ln)
    return "\n".join(out) + ("\n" if text.endswith("\n") else "")


def video_cues(ep: str, variant: str, bust):
    """Under the Video card stats: 'N copied sounds to add in the Instagram or YouTube editor' + the cue sheet,
    and the credits."""
    try:
        cu = _cues(ep, variant, bust)
    except api.ApiDown:
        raise
    except api.ApiError:
        return
    n = cue_count(ep, variant, bust)
    if not (n or cu.get("credits_text")):
        return
    row = st.container(horizontal=True, gap="small", vertical_alignment="center")
    if n:
        row.html(f'<div class="rs-warnl">&#9888;&nbsp;{n} copied sound{"s" if n != 1 else ""} to add in the '
                 'Instagram or YouTube editor</div>')
    if n or cu.get("credits_text"):
        if row.button("Cue sheet" if n else "Sound credits", key="vid_cues", icon=":material/list_alt:",
                      help="The exact times to add the copied sounds in Instagram or YouTube, and the credits to "
                           "paste in the caption"):
            from .dialogs import open_dialog
            open_dialog("cues", ep=ep, variant=variant, bust=str(bust))
            st.rerun(scope="app")


@st.dialog("Cue sheet and credits", width="large", on_dismiss=_close)
def cues_dialog(ep: str, variant: str, bust: str = ""):
    """Every line in full (wrapped, never cut off), with a copy button and a .txt download."""
    try:
        cu = _cues(ep, variant, bust)
    except api.ApiDown:
        raise
    except api.ApiError as e:
        flow.err(str(e))
        return
    text, credits = human_cues(ep, cu.get("cues_text") or "", variant), cu.get("credits_text") or ""
    vname = "beeped" if variant == "clean" else variant
    if text:
        st.html('<div class="snd-h">Copied sounds: not inside your video</div>')
        flow.muted("These sounds were copied from other videos, so they are not inside your video. Open the "
                   "Instagram or YouTube editor and add each one at the time shown. Copy: the icon at the top "
                   "right of the box.")
        st.code(text, language=None, wrap_lines=True)
        st.download_button("Download cue sheet (.txt)", text, file_name=f"{ep}_{vname}_cues.txt",
                           mime="text/plain", key="cue_dl", icon=":material/download:", on_click="ignore")
    if credits:
        st.html('<div class="snd-h">Credits (paste into the caption)</div>')
        st.code(credits, language=None, wrap_lines=True)
        st.download_button("Download credits (.txt)", credits, file_name=f"{ep}_{vname}_credits.txt",
                           mime="text/plain", key="cue_cr_dl", icon=":material/download:", on_click="ignore")
    if not (text or credits):
        flow.muted("Nothing to add: every sound is inside the video.")
