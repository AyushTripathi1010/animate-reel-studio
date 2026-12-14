"""Dialogs: edit lines, paste script, import pack, change voice, fix one line.

A dialog is opened by `open_dialog(name, **args)`; `show_pending()` (end of every full run) re-opens it,
so background page reruns never close a dialog the user is working in.
"""
from __future__ import annotations

import copy
import re

import streamlit as st

from . import api, flow

STYLES = ["normal", "whisper", "loud"]
SILENT = "(silent)"  # speaker cell of a shot without a line
LINE_RE = re.compile(r"^\d{2,3}_[a-z0-9_]+$")
QUALITY = {"Fast": 15, "Normal": 30, "Best": 50}


def open_dialog(name: str, **kw):
    st.session_state["dialog"] = {"name": name, **kw}


def _dismiss():
    st.session_state.pop("dialog", None)
    st.session_state.pop("_vjob", None)


def close(refresh: bool = True):
    _dismiss()
    if refresh:
        api.invalidate()
    st.rerun()


def episode_snapshot(ep: str) -> dict:
    """The episode as it was when this dialog opened (fetched fresh once per opening, then kept while the
    dialog reruns so the editor rows stay stable). Saving applies the edits onto the latest copy instead
    (latest_episode), so changes made meanwhile (beeps, another tab, the YAML) are kept."""
    d = st.session_state.get("dialog")
    if not isinstance(d, dict):
        d = st.session_state["dialog"] = {}
    if d.get("snap_ep") != ep or not isinstance(d.get("snap"), dict):
        d["snap"] = api.get(f"/api/episodes/{ep}").get("episode") or {}
        d["snap_ep"] = ep
    return copy.deepcopy(d["snap"])


def latest_episode(ep: str) -> dict:
    return copy.deepcopy(api.get(f"/api/episodes/{ep}").get("episode") or {})


def show_pending(P: dict, ep: str | None):
    d = st.session_state.get("dialog")
    if not isinstance(d, dict):
        return
    name = d.get("name")
    if name == "lines" and d.get("ep"):
        lines_dialog(d["ep"])
    elif name == "paste":
        paste_dialog()
    elif name == "pack":
        pack_dialog()
    elif name == "voice" and d.get("cid"):
        char = next((c for c in flow.sec(P, "cast").get("chars") or [] if c.get("id") == d["cid"]), {"id": d["cid"]})
        voice_dialog(d.get("ep"), d["cid"], char)
    elif name == "line" and d.get("ep") and d.get("lid"):
        line_dialog(d["ep"], d["lid"])
    else:
        _dismiss()


def _errors_box(key: str):
    for m in st.session_state.pop(key, []) or []:
        flow.err(m)


def _fail(key: str, e: Exception):
    msgs = [str(e)] + (e.errors if isinstance(e, api.ApiError) else [])
    st.session_state[key] = msgs[:14]


def slugify(text: str, fallback: str = "episode") -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")[:40]
    return s or fallback


def all_characters() -> list[dict]:
    return api.cached("characters", 30.0, lambda: [c for c in api.get("/api/characters") if isinstance(c, dict)])


# ------------------------------------------------------------------ edit lines
def set_style(s: dict, style: str | None) -> None:
    """Apply a style picked in a dialog to a shot from GET /api/episodes/{ep} (normalised: spoken shots carry
    `style`, and `_style_auto` when it was inferred from the direction). A changed style becomes explicit; an
    unchanged inferred one keeps its mark, so the engine drops it on save and it keeps following the
    direction. No style (new row) = inferred."""
    if style not in STYLES:
        s.pop("style", None)
        s.pop("_style_auto", None)
    elif style != s.get("style"):
        s["style"] = style
        s.pop("_style_auto", None)


def build_shots(shots: list[dict], rows: list[dict]) -> list[dict]:
    """Apply data_editor rows (speaker, dialogue, direction, style; hidden id) to the shot list.
    Keeps every other shot field; new rows become simple close-ups (or 2 s silent shots)."""
    orig = {s.get("id"): s for s in shots if isinstance(s, dict)}
    nums = [int(m.group(1)) for s in shots if (m := re.match(r"^(\d+)_", str(s.get("id") or "")))]
    n = max(nums, default=0)
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        sid = row.get("id")
        spk = str(row.get("speaker") or "").strip()
        spk = None if spk in ("", SILENT) else spk
        dialogue = str(row.get("dialogue") or "").strip()
        direction = str(row.get("direction") or "").strip()
        if sid in orig:
            s = copy.deepcopy(orig[sid])
        else:
            if not spk and not dialogue:
                continue  # empty new row
            n += 1
            s = {"id": f"{n:02d}_{spk or 'silent'}"}
            if spk:
                s.update(type="close-up", cast=[{"who": spk, "mood": "idle"}])
            else:
                s.update(type="reaction", min_seconds=2.0)
        old = s.get("speaker")
        if spk:
            s["speaker"] = spk
            s["dialogue"] = dialogue
            s["direction"] = direction
            cast = s.get("cast")
            if old and old != spk and isinstance(cast, list) and len(cast) == 1 and isinstance(cast[0], dict) \
                    and cast[0].get("who") == old:
                cast[0]["who"] = spk
            set_style(s, row.get("style"))
        else:
            for k in ("speaker", "dialogue", "style", "_style_auto"):
                s.pop(k, None)
        out.append(s)
    return out


def needs_renumber(shots: list[dict]) -> bool:
    for s in shots:
        sid, spk = str(s.get("id") or ""), s.get("speaker")
        if not sid or (spk and (not LINE_RE.match(sid) or sid.split("_", 1)[1] != spk)):
            return True
    return False


@st.dialog("Edit lines", width="large", on_dismiss=_dismiss)
def lines_dialog(ep: str):
    with flow.guard("Episode"):
        data = episode_snapshot(ep)
        shots = data.get("shots") or []
        title = st.text_input("Title", data.get("title") or "", key=f"dl_title_{ep}")
        try:
            known = [c["id"] for c in all_characters()]
        except api.ApiError:
            known = []
        speakers = list(dict.fromkeys([*(data.get("characters") or []), *known,
                                       *[s.get("speaker") for s in shots if s.get("speaker")]]))
        rows = [{"id": s.get("id"), "speaker": s.get("speaker") or SILENT, "dialogue": s.get("dialogue") or "",
                 "direction": s.get("direction") or "",
                 "style": (s.get("style") if s.get("style") in STYLES else "normal") if s.get("speaker") else "–"}
                for s in shots if isinstance(s, dict)]
        ver = st.session_state.get(f"dl_ver_{ep}", 0)
        edited = st.data_editor(
            rows, num_rows="dynamic", hide_index=True, key=f"dl_editor_{ep}_{ver}", width="stretch",
            column_order=("speaker", "dialogue", "direction", "style"),
            column_config={
                "speaker": st.column_config.SelectboxColumn("Speaker", options=speakers + [SILENT], width="small"),
                "dialogue": st.column_config.TextColumn("Line", width="large"),
                "direction": st.column_config.TextColumn("Direction", width="medium"),
                "style": st.column_config.SelectboxColumn("Style", options=STYLES, width="small"),
            })
        _errors_box("dl_err")
        with st.container(horizontal=True, vertical_alignment="center"):
            if st.button("Save", type="primary", icon=":material/save:", key="dl_save"):
                try:
                    cur = latest_episode(ep)  # edits go onto the latest copy: beeps etc. saved meanwhile stay
                    new = build_shots(cur.get("shots") or [], list(edited or []))
                    spk = [s["speaker"] for s in new if s.get("speaker")]
                    chars = list(dict.fromkeys([*(cur.get("characters") or []), *spk]))
                    payload = {**cur, "title": title.strip() or cur.get("title") or ep, "shots": new,
                               "characters": chars}
                    # renumbering happens in the same request (nothing is saved when it is refused)
                    q = "?renumber=true" if needs_renumber(new) else ""
                    res = api.put(f"/api/episodes/{ep}{q}", json=payload) or {}
                except api.ApiDown:
                    raise
                except api.ApiError as e:
                    _fail("dl_err", e)
                    st.rerun(scope="fragment")
                warns = res.get("warnings") or []
                api.invalidate()
                if warns:
                    st.session_state["dl_err"] = [str(w) for w in warns[:14]]
                    st.session_state[f"dl_ver_{ep}"] = ver + 1
                    st.rerun(scope="fragment")
                close()
            st.space("stretch")
            with st.popover("Delete episode", icon=":material/delete:", type="tertiary"):
                if st.button("Delete for good", key="dl_delete", type="primary"):
                    try:
                        api.delete(f"/api/episodes/{ep}")
                    except api.ApiDown:
                        raise
                    except api.ApiError as e:
                        _fail("dl_err", e)
                        st.rerun(scope="fragment")
                    st.session_state.pop("ep_pick", None)
                    st.query_params.pop("ep", None)
                    close()


# ------------------------------------------------------------------ paste script
SPEAKER_RE = re.compile(r"^\s*([^:：|]{1,40}?)\s*[:：]\s*(.+?)\s*$")


def parse_script(text: str, chars: list[dict]) -> tuple[str, list[str]]:
    """'Name: line (direction)' rows -> 'NN_id|line|direction' rows (the engine's .txt format)."""
    by_name = {}
    for c in chars:
        by_name[str(c.get("id", "")).lower()] = c["id"]
        if c.get("name"):
            by_name[str(c["name"]).lower()] = c["id"]
    out, errors, n = [], [], 0
    for i, raw in enumerate((text or "").splitlines(), 1):
        row = raw.strip()
        if not row or row.startswith("#"):
            continue
        if "|" in row and LINE_RE.match(row.split("|", 1)[0].strip()):
            n += 1
            out.append(row)
            continue
        m = SPEAKER_RE.match(row)
        if not m:
            errors.append(f"Line {i}: use  Name: what they say (how)")
            continue
        name, rest = m.group(1).strip(), m.group(2).strip()
        direction = ""
        dm = re.match(r"^[\[(]([^\])]{1,80})[\])]\s*(.+)$", rest)
        if dm:
            direction, rest = dm.group(1).strip(), dm.group(2).strip()
        dm = re.match(r"^(.+?)\s*[\[(]([^\])]{1,80})[\])]$", rest)
        if dm and not direction:
            rest, direction = dm.group(1).strip(), dm.group(2).strip()
        cid = by_name.get(name.lower()) or slugify(name, "speaker")
        n += 1
        out.append(f"{n:02d}_{cid}|{rest.replace('|', '/')}|{direction.replace('|', '/')}")
    return "\n".join(out) + "\n", errors


@st.dialog("Paste script", width="large", on_dismiss=_dismiss)
def paste_dialog():
    with flow.guard("Script"):
        title = st.text_input("Title", key="ps_title", placeholder="Class Group Disaster")
        try:
            genres = api.cached("presets", 300.0, lambda: api.get("/api/presets")) or ["comedy"]
        except api.ApiError:
            genres = ["comedy"]
        genre = st.segmented_control("Genre", genres, default=genres[0], key="ps_genre", required=True)
        text = st.text_area("Script", key="ps_text", height=280,
                            placeholder="Bunty: Delete kar usko! (panicked)\nPappu: Arre chill. (lazy)")
        _errors_box("ps_err")
        if st.button("Create episode", type="primary", icon=":material/add:", key="ps_go",
                     disabled=not (title or "").strip() or not (text or "").strip()):
            try:
                eps = {e["id"] for e in api.get("/api/episodes")}
                base = slugify(title)
                eid, k = base, 2
                while eid in eps:
                    eid, k = f"{base}_{k}", k + 1
                body = text.strip()
                if body.startswith("{"):
                    fname, payload = f"{eid}.json", body
                elif body.startswith("format:") or "\nshots:" in body:
                    fname, payload = f"{eid}.yaml", body
                else:
                    payload, errs = parse_script(body, all_characters())
                    if errs:
                        st.session_state["ps_err"] = errs[:10]
                        st.rerun(scope="fragment")
                    fname = f"{eid}.txt"
                r = api.post("/api/episodes/import", files={"file": (fname, payload.encode())},
                             data={"new_id": eid})
                eid = (r or {}).get("id") or eid
                d = api.get(f"/api/episodes/{eid}").get("episode") or {}
                d["title"] = title.strip()
                if genre:
                    d["genre"] = genre
                api.put(f"/api/episodes/{eid}", json=d)
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("ps_err", e)
                st.rerun(scope="fragment")
            for k in ("ps_title", "ps_text"):
                st.session_state.pop(k, None)
            st.session_state["_select_ep"] = eid
            close()


# ------------------------------------------------------------------ import pack
@st.dialog("Import pack", on_dismiss=_dismiss)
def pack_dialog():
    with flow.guard("Pack"):
        f = st.file_uploader("Episode pack (.zip)", type=["zip"], key="pk_file", label_visibility="collapsed")
        if f is None:
            return
        blob = f.getvalue()
        key = f"pk_preview:{f.name}:{len(blob)}"
        over = st.session_state.get("pk_over", False)
        try:
            prev = api.cached(key + str(over), 3600.0, lambda: api.post(
                "/api/episodes/import-pack", files={"file": (f.name, blob)},
                data={"dry_run": "true", "overwrite": str(over).lower()}, timeout=600))
        except api.ApiDown:
            raise
        except api.ApiError as e:
            exists = any("already exists" in m for m in [str(e), *e.errors])
            flow.err(str(e), e.errors)
            if exists:
                st.checkbox("Replace the existing episode", key="pk_over")
            return
        bits = [f"{len(prev.get('characters') or [])} characters", f"{len(prev.get('audio') or [])} takes",
                f"{len(prev.get('media') or [])} media"]
        st.html(f'<div class="rs-okl">&#10003; {flow.esc(prev.get("id"))}</div>'
                f'<div class="rs-muted">{flow.esc(" · ".join(bits))}</div>')
        if over:
            st.checkbox("Replace the existing episode", key="pk_over")
        chars_over = st.checkbox("Replace characters with the pack's", key="pk_chars", value=False) \
            if prev.get("characters") else False
        _errors_box("pk_err")
        if st.button("Import", type="primary", icon=":material/download:", key="pk_go"):
            try:
                r = api.post("/api/episodes/import-pack", files={"file": (f.name, blob)},
                             data={"overwrite": str(over).lower(), "overwrite_characters": str(chars_over).lower()},
                             timeout=600)
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("pk_err", e)
                st.rerun(scope="fragment")
            st.session_state["_select_ep"] = (r or {}).get("id") or prev.get("id")
            for k in ("pk_file", "pk_over", "pk_chars"):
                st.session_state.pop(k, None)
            close()


# ------------------------------------------------------------------ fix one line
@st.dialog("Fix line", on_dismiss=_dismiss)
def line_dialog(ep: str, lid: str):
    with flow.guard("Line"):
        data = episode_snapshot(ep)
        shot = next((s for s in data.get("shots") or [] if s.get("id") == lid), None)
        if shot is None:
            flow.err(f"{lid} not found")
            return
        st.html(f'<div class="rs-label">{flow.esc(lid)}</div>')
        text = st.text_area("Line", shot.get("dialogue") or "", key=f"fl_text_{lid}", height=90)
        direction = st.text_input("Direction", shot.get("direction") or "", key=f"fl_dir_{lid}")
        cur_style = shot.get("style") if shot.get("style") in STYLES else "normal"
        style = st.segmented_control("Style", STYLES, default=cur_style, key=f"fl_style_{lid}", required=True)
        _errors_box("fl_err")
        if st.button("Save", type="primary", icon=":material/save:", key="fl_save"):
            try:
                cur = latest_episode(ep)  # only this line's text, direction and style change
                target = next((s for s in cur.get("shots") or [] if s.get("id") == lid), None)
                if target is None:
                    raise api.ApiError(f"{lid} is no longer in the episode")
                target["dialogue"] = text.strip()
                target["direction"] = direction.strip()
                set_style(target, style)
                api.put(f"/api/episodes/{ep}", json=cur)
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("fl_err", e)
                st.rerun(scope="fragment")
            close()


# ------------------------------------------------------------------ change voice
def _speakers() -> dict:
    return api.cached("speakers", 600.0, lambda: api.get("/api/speakers")) or {}


def _engines() -> list[dict]:
    return api.cached("vc_engines", 60.0, lambda: [e for e in api.get("/api/vc/engines") or []
                                                   if isinstance(e, dict) and e.get("id")])


def _style_has(char: dict, style: str) -> bool:
    from .sec_voices import styles_of
    return styles_of(char).get(style, False)


def _job_started(cid: str, what: str):
    st.session_state["_vjob"] = {"cid": cid, "what": what}
    api.invalidate("voice_jobs")


def _voice_meta(cid: str) -> dict:
    """GET /api/characters/{cid}/voice (per-style files, engine options). {} on an older API."""
    try:
        m = api.cached(f"vmeta:{cid}", 3.0, lambda: api.get(f"/api/characters/{cid}/voice"))
    except api.ApiDown:
        raise
    except api.ApiError:
        return {}
    return m if isinstance(m, dict) else {}


def _voice_player(cid: str, style: str, char: dict):
    if _style_has(char, style):
        info = (char.get("styles") or {}).get(style)
        bust = (info.get("mtime") if isinstance(info, dict) else None) or char.get("mtime") or ""
        st.audio(api.media_url(f"/api/characters/{cid}/voice.wav?style={style}", bust))
    elif style != "normal" and char.get("has_voice"):
        flow.muted(f"No {style} voice · lines use the normal one")
    else:
        flow.muted(f"No {style} voice yet")


@st.dialog("Voice", width="large", on_dismiss=_dismiss)
def voice_dialog(ep: str | None, cid: str, char: dict):
    from .sec_voices import avatar_html
    meta = _voice_meta(cid)
    if meta:
        char = {**char, "has_voice": bool(meta.get("exists", char.get("has_voice"))),
                "locked": bool(meta.get("locked", char.get("locked"))),
                "styles": meta.get("styles") or char.get("styles"), "mtime": meta.get("mtime") or char.get("mtime"),
                "engine": meta.get("engine") or char.get("engine"), "engine_opts": meta.get("engine_opts") or {},
                "speaker": meta.get("speaker") or char.get("speaker")}
    name = char.get("name") or cid
    locked = bool(char.get("locked"))
    with st.container(horizontal=True, vertical_alignment="center"):
        st.html(f'<div class="vt">{avatar_html(cid, name, str(char.get("look") or ""))}'
                f'<div><div class="nm" style="font-size:1.15rem">{flow.esc(name)}</div>'
                f'<div class="st {"locked" if locked else "open" if char.get("has_voice") else "none"}">'
                f'{"Locked" if locked else "Unlocked" if char.get("has_voice") else "No voice"}</div></div></div>')
        st.space("stretch")
        new_lock = st.toggle("Lock", value=locked, key=f"vd_lock_{cid}", disabled=not char.get("has_voice"))
        if new_lock != locked:
            st.session_state.pop(f"vd_lock_{cid}", None)  # the toggle shows the real state on the next run
            try:
                api.post(f"/api/characters/{cid}/voice/lock", json={"locked": new_lock})
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("vd_err", e)  # shown here, in this dialog
                api.invalidate(f"vmeta:{cid}")
                st.rerun(scope="fragment")
            close()
    _errors_box("vd_err")
    vj = st.session_state.get("_vjob")
    if vj and vj.get("cid") == cid:
        from .sec_voices import voice_jobs
        if cid in voice_jobs():
            st.html(f'<div class="rs-okl">&#10003; {flow.esc(vj["what"])}</div>')
        else:  # finished (or failed): nothing is being made any more
            st.session_state.pop("_vjob", None)
    if locked:
        _voice_player(cid, "normal", char)
        flow.muted("Unlock to change")
        return
    t_gen, t_up, t_wh, t_eng = st.tabs(["Generate", "Upload", "Whisper from normal", "Engine"])
    with t_gen:
        with flow.guard("Generate"):
            style = st.segmented_control("Style", STYLES, default="normal", key=f"vg_style_{cid}", required=True)
            _voice_player(cid, style, char)
            sp = _speakers()
            speakers = sp.get("speakers") or []
            default = (char.get("speaker") if char.get("speaker") in speakers else
                       next((s for s in speakers if "Hindi" in s), speakers[0] if speakers else None))
            speaker = st.selectbox("Svara speaker", speakers, index=speakers.index(default) if default in speakers else 0,
                                   key=f"vg_spk_{cid}") if speakers else None
            lang = "english" if (speaker or "").startswith("English") else "hindi"
            text = st.text_area("Text", (sp.get("default_text") or {}).get(lang, ""), key=f"vg_text_{cid}", height=90)
            if st.button("Generate", type="primary", icon=":material/auto_awesome:", key=f"vg_go_{cid}",
                         disabled=not speaker or len((text or "").strip()) < 2):
                try:
                    api.post(f"/api/characters/{cid}/voice/generate",
                             json={"speaker": speaker, "text": text.strip(), "style": style})
                    _job_started(cid, f"Making {style} voice · about a minute")
                except api.ApiDown:
                    raise
                except api.ApiError as e:
                    _fail("vd_err", e)
                st.rerun(scope="fragment")
    with t_up:
        with flow.guard("Upload"):
            style_u = st.segmented_control("Style", STYLES, default="normal", key=f"vu_style_{cid}", required=True)
            _voice_player(cid, style_u, char)
            f = st.file_uploader("Voice file", type=["wav", "m4a", "mp3"], key=f"vu_file_{cid}",
                                 label_visibility="collapsed")
            perm = st.checkbox("I own this voice or have permission to use it", key=f"vu_perm_{cid}")
            if st.button("Use this voice", type="primary", icon=":material/upload:", key=f"vu_go_{cid}",
                         disabled=f is None or not perm):
                try:
                    api.post(f"/api/characters/{cid}/voice/upload?style={style_u}",
                             files={"file": (f.name, f.getvalue())}, data={"permission": "true"})
                except api.ApiDown:
                    raise
                except api.ApiError as e:
                    _fail("vd_err", e)
                    st.rerun(scope="fragment")
                st.session_state.pop(f"vu_file_{cid}", None)
                close()
    with t_wh:
        with flow.guard("Whisper"):
            c1, c2 = st.columns(2)
            with c1:
                st.html('<div class="rs-label">Normal</div>')
                _voice_player(cid, "normal", char)
            with c2:
                st.html('<div class="rs-label">Whisper</div>')
                _voice_player(cid, "whisper", char)
            if st.button("Make whisper from normal", type="primary", icon=":material/hearing:", key=f"vw_go_{cid}",
                         disabled=not char.get("has_voice")):
                try:
                    r = api.post(f"/api/characters/{cid}/voice/whisperize")
                    if isinstance(r, dict) and (r.get("job") or r.get("status") in ("queued", "running")):
                        _job_started(cid, "Making whisper voice")
                        st.rerun(scope="fragment")
                except api.ApiDown:
                    raise
                except api.ApiError as e:
                    _fail("vd_err", e)
                    st.rerun(scope="fragment")
                close()
    with t_eng:
        with flow.guard("Engine"):
            engines = _engines()
            ids = [e["id"] for e in engines]
            labels = {e["id"]: (e.get("label") or e["id"]) + ("" if e.get("installed", True) is not False
                                                              else " · not installed") for e in engines}
            cur = char.get("engine") if char.get("engine") in ids else ids[0]
            eng = st.radio("Engine", ids, index=ids.index(cur), format_func=lambda i: labels[i], key=f"ve_eng_{cid}",
                           label_visibility="collapsed")
            opts = char.get("engine_opts") or {}
            cur_q = next((k for k, v in QUALITY.items() if v == opts.get("steps")), "Normal")
            q = st.segmented_control("Quality", list(QUALITY), default=cur_q, key=f"ve_q_{cid}", required=True)
            chosen = next((e for e in engines if e["id"] == eng), {})
            if st.button("Save", type="primary", icon=":material/save:", key=f"ve_go_{cid}",
                         disabled=chosen.get("installed", True) is False):
                try:
                    api.put(f"/api/characters/{cid}/voice/engine",
                            json={"engine": eng, "opts": {"steps": QUALITY[q or "Normal"]}})
                except api.ApiDown:
                    raise
                except api.ApiError as e:
                    _fail("vd_err", e)
                    st.rerun(scope="fragment")
                close()
