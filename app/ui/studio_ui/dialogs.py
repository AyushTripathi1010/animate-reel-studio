"""Dialogs: edit lines, paste script, import pack, change voice, fix one line (cast dialogs: dialogs_cast).

A dialog is opened by `open_dialog(name, **args)`; `show_pending()` (end of every full run) re-opens it,
so background page reruns never close a dialog the user is working in.
"""
from __future__ import annotations

import copy
import re

import streamlit as st

from . import api, dialogs_cast, dialogs_library, dialogs_pack, dialogs_sound, flow

STYLES = ["normal", "whisper", "loud"]
SILENT = "(silent)"  # speaker cell of a shot without a line
LINE_RE = re.compile(r"^\d{2,3}_[a-z0-9_]+$")
QUALITY = {"Fast": 15, "Normal": 30, "Best": 50}


def open_dialog(name: str, **kw):
    st.session_state["dialog"] = {"name": name, **kw}


def _dismiss():
    st.session_state.pop("dialog", None)
    st.session_state.pop("_vjob", None)
    for k in [k for k in st.session_state if str(k).startswith("vt_")]:  # Tweak tab: start fresh next time
        st.session_state.pop(k, None)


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
    elif name == "paste" and d.get("ep"):
        paste_dialog(d["ep"], bool(d.get("has_lines")))
    elif name == "pack" and d.get("ep"):
        pack_dialog(d["ep"], bool(d.get("has_lines")))
    elif name in dialogs_cast.DIALOGS:
        dialogs_cast.show(name, d, P, ep)
    elif name in dialogs_pack.DIALOGS:
        dialogs_pack.show(name, d, P, ep)
    elif name in dialogs_sound.DIALOGS:
        dialogs_sound.show(name, d, P, ep)
    elif name in dialogs_library.DIALOGS:
        dialogs_library.show(name, d, P, ep)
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


def speaker_labels(ids: list[str], chars: list[dict]) -> dict[str, str]:
    """Character id -> the name the owner sees in the Speaker column ('Sharma Sir', never 'sir'). Two
    characters with the same name get their id in brackets so the choice is never ambiguous."""
    names = {c.get("id"): str(c.get("name") or "").strip() for c in chars if isinstance(c, dict) and c.get("id")}
    base = {i: names.get(i) or str(i).replace("_", " ").title() for i in ids}
    seen: dict[str, int] = {}
    for v in base.values():
        seen[v.lower()] = seen.get(v.lower(), 0) + 1
    out = {i: (f"{v} ({i})" if seen[v.lower()] > 1 or v == SILENT else v) for i, v in base.items()}
    return out


def rows_to_ids(rows: list[dict], label_to_id: dict[str, str]) -> list[dict]:
    """Speaker names from the table back to character ids (anything unknown is kept as it is)."""
    out = []
    for r in rows:
        if isinstance(r, dict):
            spk = r.get("speaker")
            out.append({**r, "speaker": label_to_id.get(spk, spk) if isinstance(spk, str) else spk})
    return out


@st.dialog("Edit lines", width="large", on_dismiss=_dismiss)
def lines_dialog(ep: str):
    with flow.guard("Episode"):
        try:
            data = episode_snapshot(ep)
        except api.ApiDown:
            raise
        except api.ApiError as e:   # a reel that names a deleted sound cannot be opened: the same way back
            from .dialogs_sound import deleted_in_reel
            if deleted_in_reel(ep, str(e), "dl"):
                flow.muted("The lines can be edited again once the sound is restored or removed.")
                return
            raise
        shots = data.get("shots") or []
        flow.muted("One row per shot. Click a cell to change it; the last row adds a shot. A shot with speaker "
                   f"{SILENT} has no line. Style: whisper or loud uses that voice of the character.")
        title = st.text_input("Title", data.get("title") or "", key=f"dl_title_{ep}")
        # a row of its own above the table: the table's tool icons (add row, search, download) sit at its right
        st.html('<div class="rs-tblh">Lines</div>')
        try:
            chars = all_characters()
        except api.ApiError:
            chars = []
        known = [c["id"] for c in chars if c.get("id")]
        speakers = list(dict.fromkeys([*(data.get("characters") or []), *known,
                                       *[s.get("speaker") for s in shots if s.get("speaker")]]))
        label = speaker_labels(speakers, chars)          # the table shows names; ids go back on save
        to_id = {v: k for k, v in label.items()}
        rows = [{"id": s.get("id"), "speaker": label.get(s.get("speaker"), s.get("speaker")) if s.get("speaker")
                 else SILENT, "dialogue": s.get("dialogue") or "",
                 "direction": s.get("direction") or "",
                 "style": (s.get("style") if s.get("style") in STYLES else "normal") if s.get("speaker") else "–"}
                for s in shots if isinstance(s, dict)]
        ver = st.session_state.get(f"dl_ver_{ep}", 0)
        edited = st.data_editor(
            rows, num_rows="dynamic", hide_index=True, key=f"dl_editor_{ep}_{ver}", width="stretch",
            column_order=("speaker", "dialogue", "direction", "style"),
            column_config={
                "speaker": st.column_config.SelectboxColumn("Speaker", options=[label[i] for i in speakers] + [SILENT],
                                                            width="small"),
                "dialogue": st.column_config.TextColumn("Line", width="large"),
                "direction": st.column_config.TextColumn("Direction", width="medium"),
                "style": st.column_config.SelectboxColumn("Style", options=STYLES, width="small"),
            })
        _errors_box("dl_err")
        with st.container(horizontal=True, vertical_alignment="center"):
            if st.button("Save lines", type="primary", icon=":material/save:", key="dl_save"):
                try:
                    cur = latest_episode(ep)  # edits go onto the latest copy: beeps etc. saved meanwhile stay
                    new = build_shots(cur.get("shots") or [], rows_to_ids(list(edited or []), to_id))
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
            with st.popover("Delete this reel", icon=":material/delete:", type="tertiary",
                            help="Removes the reel and its lines. Asks once more first."):
                st.html('<div class="rs-warnl">Delete this reel for good? This cannot be undone.</div>')
                if st.button("Yes, delete this reel", key="dl_delete", type="primary"):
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


@st.dialog("Paste a script", width="large", on_dismiss=_dismiss)
def paste_dialog(ep: str, has_lines: bool = False):
    """Fill this reel: only its lines change (POST /api/episodes/{ep}/script)."""
    with flow.guard("Script"):
        text = st.text_area("Script", key="ps_text", height=300, label_visibility="collapsed",
                            placeholder="Bunty: Delete kar usko! (panicked)\nPappu: Arre chill. (lazy)")
        flow.muted("One line per row:  Name: what they say (how they say it). Names must be characters of the reel "
                   "or the library.")
        replace = st.checkbox("Replace the lines this reel already has", key="ps_replace",
                              help="This reel already has lines. Tick to swap them for the pasted script.") \
            if has_lines else False
        if has_lines and not replace:
            flow.muted("This reel already has lines: tick the box above to replace them.")
        _errors_box("ps_err")
        if st.button("Use this script", type="primary", icon=":material/add:", key="ps_go",
                     disabled=not (text or "").strip() or (has_lines and not replace)):
            body = text.strip()
            if body.startswith("{"):
                fname, payload = "script.json", body
            elif body.startswith("format:") or "\nshots:" in body or body.startswith("shots:"):
                fname, payload = "script.yaml", body
            else:
                payload, errs = parse_script(body, all_characters())
                if errs:
                    st.session_state["ps_err"] = errs[:10]
                    st.rerun(scope="fragment")
                fname = "script.txt"
            try:
                api.post(f"/api/episodes/{ep}/script", files={"file": (fname, payload.encode())},
                         data={"replace": str(bool(replace)).lower()})
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("ps_err", e)
                st.rerun(scope="fragment")
            for k in ("ps_text", "ps_replace"):
                st.session_state.pop(k, None)
            close()


# ------------------------------------------------------------------ import pack
@st.dialog("Import pack file", on_dismiss=_dismiss)
def pack_dialog(ep: str, has_lines: bool = False):
    """Fill this reel from a pack (new_id = this reel; a v3 pack is checked into this reel too)."""
    with flow.guard("Pack"):
        st.html('<div class="rs-okl">&#10140;&nbsp;The pack fills this reel</div>')
        flow.muted("To make a NEW reel from a pack, close this and press New reel > From AI.")
        f = st.file_uploader("Reel pack (.zip)", type=["zip"], key="pk_file",
                             help="A pack .zip from an AI chat or from Export for AI")
        replace = st.checkbox("Replace the lines this reel already has", key="pk_over",
                              help="This reel already has lines. Tick to load the pack's lines instead.") \
            if has_lines else True
        if not replace:
            flow.muted("This reel already has lines: tick the box above to import.")
        if f is None:
            return
        blob = f.getvalue()
        key = f"pk_preview:{ep}:{f.name}:{len(blob)}"
        try:
            prev = api.cached(key, 3600.0, lambda: api.post(
                "/api/episodes/import-pack", files={"file": (f.name, blob)},
                data={"dry_run": "true", "overwrite": "true", "new_id": ep}, timeout=600))
        except api.ApiDown:
            raise
        except api.ApiError as e:
            flow.err(str(e), e.errors)
            return
        if prev.get("v3"):  # a reel pack v3 zip: checked into this reel (import-pack with new_id)
            done = dialogs_pack.result_panel("pk3", prev, ep, "" if replace else
                                             "This reel already has lines: tick Replace the lines above.")
            if done:
                st.session_state["_select_ep"] = done[0]
                for k in ("pk_file", "pk_over", "pk_chars"):
                    st.session_state.pop(k, None)
                close()
            return
        bits = [f"{len(prev.get('characters') or [])} characters", f"{len(prev.get('audio') or [])} takes",
                f"{len(prev.get('media') or [])} media"] + (["direction"] if prev.get("direction") else [])
        st.html(f'<div class="rs-okl">&#10003; {flow.esc(prev.get("title") or ep)}</div>'
                f'<div class="rs-muted">{flow.esc(" · ".join(bits))}</div>')
        chars_over = st.checkbox("Replace characters with the pack's", key="pk_chars", value=False) \
            if prev.get("characters") else False
        _errors_box("pk_err")
        if st.button("Import pack", type="primary", icon=":material/download:", key="pk_go", disabled=not replace):
            try:
                api.post("/api/episodes/import-pack", files={"file": (f.name, blob)},
                         data={"overwrite": "true", "new_id": ep,
                               "overwrite_characters": str(chars_over).lower()}, timeout=600)
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("pk_err", e)
                st.rerun(scope="fragment")
            for k in ("pk_file", "pk_over", "pk_chars"):
                st.session_state.pop(k, None)
            close()


# ------------------------------------------------------------------ fix one line
@st.dialog("Edit this line", on_dismiss=_dismiss)
def line_dialog(ep: str, lid: str):
    with flow.guard("Line"):
        data = episode_snapshot(ep)
        shot = next((s for s in data.get("shots") or [] if s.get("id") == lid), None)
        if shot is None:
            flow.err("This line is not in the reel any more (it was changed or deleted)")
            return
        # 'Line 1 · Pappu', never the file id 01_pappu
        lab = flow.line_label(st.session_state.get("_P_run") or {}, lid)
        if lab == lid:
            spoken = [s.get("id") for s in data.get("shots") or [] if s.get("speaker") and s.get("dialogue")]
            from .dialogs_sound import char_name
            lab = " · ".join(x for x in (f"Line {spoken.index(lid) + 1}" if lid in spoken else "",
                                         char_name(shot.get("speaker"))) if x) or "This line"
        st.html(f'<div class="rs-label">{flow.esc(lab)}</div>')
        text = st.text_area("Line", shot.get("dialogue") or "", key=f"fl_text_{lid}", height=90)
        direction = st.text_input("Direction", shot.get("direction") or "", key=f"fl_dir_{lid}")
        cur_style = shot.get("style") if shot.get("style") in STYLES else "normal"
        style = st.segmented_control("Style", STYLES, default=cur_style, key=f"fl_style_{lid}", required=True)
        _errors_box("fl_err")
        if st.button("Save line", type="primary", icon=":material/save:", key="fl_save"):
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


# ------------------------------------------------------------------ voice library + tweak
TWEAK = {  # slider key: (label, min, max, step, param, scale)  value shown = param value * scale
    "pitch": ("Pitch", -4.0, 4.0, 0.5, "pitch", 1.0),
    "size": ("Voice size", -15, 15, 1, "size", 1.0),
    "warmth": ("Warmth", -6.0, 6.0, 0.5, "warmth", 1.0),
    "reverb": ("Reverb", 0, 60, 5, "reverb", 100.0),
}


def library_for(cids: list[str]) -> dict:
    """GET /api/voice-library?for=cids: voices (starred, used_by), my_voices and status per character + voice
    ({blocked_by, same_persona_as, also_voice_of, current}), the same check the API uses to refuse a pick."""
    q = ",".join(sorted(set(cids)))
    try:
        d = api.cached(f"vlib:{q}", 30.0, lambda: api.get("/api/voice-library" + (f"?for={q}" if q else "")))
    except api.ApiDown:
        raise
    except api.ApiError:
        return {}
    return d if isinstance(d, dict) else {}


def _library() -> list[dict]:
    return [v for v in library_for([]).get("voices") or [] if isinstance(v, dict) and v.get("id")]


def voice_label(v: dict, status: dict | None) -> str:
    """Picker label: name, then who already has it ("used by Pappu") or a warning."""
    name = str(v.get("name") or v.get("id"))
    s = status or {}
    if s.get("current"):
        return name
    if s.get("blocked_by"):
        return f"{name} · used by {s['blocked_by'][0]['name']}"
    if s.get("same_persona_as"):
        return f"{name} · same speaker as {s['same_persona_as'][0]['name']}"
    if s.get("also_voice_of"):
        return f"{name} · also {s['also_voice_of'][0]['name']}"
    return name


def invalidate_voices():
    for p in ("vlib:", "vmeta:", "pipe:", "roster", "reel:", "usage:"):
        api.invalidate(p)


def _fx_presets() -> list[dict]:
    try:
        d = api.cached("fx_presets", 600.0, lambda: api.get("/api/voice-fx/presets"))
    except api.ApiDown:
        raise
    except api.ApiError:
        return []
    return [p for p in (d or {}).get("presets") or [] if isinstance(p, dict) and p.get("id")]


def filter_library(voices: list[dict], gender=None, age=None, style=None) -> list[dict]:
    return [v for v in voices if (not gender or v.get("gender") == gender) and (not age or v.get("age") == age)
            and (not style or v.get("style") == style)]


def tweak_spec(preset: str | None, values: dict, presets: list[dict] | None = None) -> dict:
    """The effect the Tweak tab describes: the preset, plus the sliders that differ from it (slider units ->
    params), so an untouched preset is stored as just its name."""
    base = next((p.get("values") or {} for p in presets or [] if p["id"] == preset), {})
    params = {}
    for k, (_l, _lo, _hi, _st, param, scale) in TWEAK.items():
        if k in values and values[k] is not None:
            v = round(float(values[k]) / scale, 4)
            if abs(v - float(base.get(param) or 0)) > 1e-6:
                params[param] = v
    return {"preset": preset or None, "params": params}


def line_only(spec: dict, presets: list[dict]) -> bool:
    """Reverb or a colour (phone, radio, ghost, ...) only makes sense on lines, not on a reference voice."""
    vals = next((p.get("values") or {} for p in presets if p["id"] == spec.get("preset")), {})
    reverb = spec["params"].get("reverb", vals.get("reverb", 0)) or 0
    return bool(vals.get("color")) or float(reverb) > 0


def _slider_defaults(values: dict) -> dict:
    out = {}
    for k, (_l, lo, hi, _st, param, scale) in TWEAK.items():
        v = float(values.get(param) or 0) * scale
        v = min(hi, max(lo, v))
        out[k] = int(round(v)) if isinstance(lo, int) else round(v * 2) / 2
    return out


def _on_preset(cid: str, presets: list[dict]):
    pid = st.session_state.get(f"vt_preset_{cid}")
    vals = next((p.get("values") or {} for p in presets if p["id"] == pid), {})
    for k, v in _slider_defaults(vals).items():
        st.session_state[f"vt_{k}_{cid}"] = v


def _fx_label(fx: dict | None, presets: list[dict]) -> str | None:
    if not isinstance(fx, dict):
        return None
    p = next((p for p in presets if p["id"] == fx.get("preset")), None)
    label = p.get("label") if p else None
    if fx.get("params"):
        label = f"{label} · custom" if label else "Custom"
    return label


def _star(lid: str, on: bool):
    try:
        api.put(f"/api/voice-library/{lid}/star", json={"starred": on})
    except api.ApiDown:
        raise
    except api.ApiError as e:
        st.session_state.setdefault("vd_err", []).append(str(e))
    api.invalidate("vlib:")


def _use_voice(ep: str | None, cid: str, lid: str, style: str, confirmed: bool = False):
    """Library pick: dry run first; a pick that re-converts lines in other reels asks inline (no nested dialog)."""
    body = {"library_id": lid, "style": style, "episode": ep}
    try:
        if style == "normal" and not confirmed:
            chk = api.post(f"/api/characters/{cid}/voice/from-library", json={**body, "dry_run": True})
            if not chk.get("ok"):
                st.session_state["vd_err"] = [chk.get("message") or "Pick another voice"]
                st.rerun(scope="fragment")
            if chk.get("affected"):
                st.session_state[f"vl_confirm_{cid}"] = {"lid": lid, "style": style, "affected": chk["affected"]}
                st.rerun(scope="fragment")
        api.post(f"/api/characters/{cid}/voice/from-library", json=body)
    except api.ApiDown:
        raise
    except api.ApiError as e:
        _fail("vd_err", e)
        st.rerun(scope="fragment")
    st.session_state.pop(f"vl_confirm_{cid}", None)
    invalidate_voices()
    close()


def _confirm_row(ep: str | None, cid: str):
    c = st.session_state.get(f"vl_confirm_{cid}")
    if not isinstance(c, dict):
        return
    n = sum(int(a.get("converted") or 0) for a in c.get("affected") or [])
    reels_ = ", ".join(str(a.get("title") or a.get("id")) for a in c.get("affected") or [])
    with st.container(key=f"vl_confirm_box_{cid}", horizontal=True, vertical_alignment="center", gap="small"):
        st.html(f'<div class="rs-warnl">&#9888;&nbsp;{flow.esc(reels_)}</div>')
        st.space("stretch")
        label = f"Change the voice · {n} line{'s' if n != 1 else ''} voiced again" if n else "Change the voice"
        if st.button(label, key=f"vl_ok_{cid}", type="primary"):
            _use_voice(ep, cid, c["lid"], c["style"], confirmed=True)
        if st.button("Keep the old voice", key=f"vl_no_{cid}", type="tertiary"):
            st.session_state.pop(f"vl_confirm_{cid}", None)
            st.rerun(scope="fragment")


def used_by_label(v: dict) -> str:
    """Who has this library voice, by character NAME (Sharma Sir, never the id sir)."""
    who = [str(x) for x in v.get("used_by_names") or [] if x]
    if not who:   # an older API without names: still never show a bare id-looking word on its own
        who = [str(x).replace("_", " ").title() for x in v.get("used_by") or []]
    if not who:
        return "Not used by any character yet"
    more = f" and {len(who) - 3} more" if len(who) > 3 else ""
    return "Used by " + ", ".join(who[:3]) + more


def _library_rows(ep: str | None, cid: str, rows: list[dict], status: dict, style: str, key: str):
    tall = 480 if style == "browse" else 260
    with st.container(height=tall if len(rows) > (7 if style == "browse" else 4) else "content", key=key, gap="small"):
        if not rows:
            flow.muted("No match")
        for v in rows:
            s = status.get(v["id"]) or {}
            blocked = style == "normal" and bool(s.get("blocked_by"))
            meta = " · ".join(str(x) for x in (v.get("age"), v.get("gender"), v.get("style"), v.get("language")) if x)
            note = "" if style != "normal" else (
                f"same speaker as {s['same_persona_as'][0]['name']}" if s.get("same_persona_as") else
                f"also {s['also_voice_of'][0]['name']}" if s.get("also_voice_of") else "")
            with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"vl_row_{v['id']}"):
                # Material Symbols draws "star" and "star_outline" alike: a starred voice gets a filled star (CSS)
                st.button("", key=f"vl_star{'red' if v.get('starred') else ''}_{v['id']}", type="tertiary",
                          icon=":material/star:", help="Unstar (remove from My voices)" if v.get("starred") else
                          "Star (keep at the top, in My voices)",
                          on_click=_star, args=(v["id"], not v.get("starred")))
                st.html(f'<div class="vl"><div class="nm">{flow.esc(v.get("name") or v["id"])}</div>'
                        f'<div class="rs-muted">{flow.esc(meta)}'
                        f'{f" · <span class=warnt>{flow.esc(note)}</span>" if note else ""}</div></div>')
                st.html(flow.play_button(api.media_url(f"/api/voice-library/{v['id']}.wav", int(v.get("mtime") or 0)),
                                         f"Play {v.get('name') or v['id']}"), width="content")
                if style == "browse":   # the Voices library (top bar): who uses it, no Use button
                    st.html(f'<div class="rs-muted vl-used">{flow.esc(used_by_label(v))}</div>', width="content")
                elif s.get("current") and style == "normal":
                    st.button("In use now", key=f"vl_use_{cid}_{v['id']}", disabled=True)
                elif blocked:
                    st.button(f"{s['blocked_by'][0]['name']}'s", key=f"vl_use_{cid}_{v['id']}", disabled=True)
                elif st.button("Use this voice", key=f"vl_use_{cid}_{v['id']}", type="secondary"):
                    _use_voice(ep, cid, v["id"], style)


def library_tab(cid: str, ep: str | None = None):
    d = library_for([cid])
    voices = [v for v in d.get("voices") or [] if isinstance(v, dict) and v.get("id")]
    if not voices:
        flow.muted("No library voices")
        return
    status = (d.get("status") or {}).get(cid) or {}
    style = st.segmented_control("Style", STYLES, default="normal", key=f"vl_style_{cid}", required=True)
    _confirm_row(ep, cid)
    by_id = {v["id"]: v for v in voices}
    mine = [by_id[i] for i in d.get("my_voices") or [] if i in by_id]
    if mine:
        st.html('<div class="rs-label">My voices</div>')
        _library_rows(ep, cid, mine, status, style, f"vl_my_{cid}")
        st.html('<div class="rs-label">All library</div>')
    rest = [v for v in voices if not v.get("starred")]
    picks = {}
    with st.container(horizontal=True, gap="small"):
        for field in ("gender", "age", "style"):
            opts = sorted({str(v.get(field)) for v in rest if v.get(field)})
            picks[field] = st.pills(field.title(), opts, key=f"vl_f_{field}_{cid}", label_visibility="collapsed") \
                if len(opts) > 1 else None
    shown = filter_library(rest, picks["gender"], picks["age"], picks["style"])
    _library_rows(ep, cid, shown, status, style, f"vl_list_{cid}")


def tweak_tab(cid: str, char: dict, meta: dict):
    presets = _fx_presets()
    cur_fx = meta.get("fx") if isinstance(meta.get("fx"), dict) else None
    label = _fx_label(cur_fx, presets)
    if label:
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.html(f'<div class="rs-okl">&#10003; Effect · {flow.esc(label)}</div>')
            st.space("stretch")
            if st.button("Remove the tweak", key=f"vt_fxoff_{cid}", type="tertiary", icon=":material/close:"):
                try:
                    api.put(f"/api/characters/{cid}/fx", json=None)
                except api.ApiDown:
                    raise
                except api.ApiError as e:
                    _fail("vd_err", e)
                    st.rerun(scope="fragment")
                close()
    style = st.segmented_control("Style", STYLES, default="normal", key=f"vt_style_{cid}", required=True)
    by_id = {p["id"]: p for p in presets}
    voice_ids = [p["id"] for p in presets if p.get("kind") == "voice"]
    fx_ids = [p["id"] for p in presets if p.get("kind") != "voice"]
    if f"vt_init_{cid}" not in st.session_state:  # start from the character's current effect
        st.session_state[f"vt_init_{cid}"] = True
        start = dict(by_id.get((cur_fx or {}).get("preset"), {}).get("values") or {})
        start.update((cur_fx or {}).get("params") or {})
        if (cur_fx or {}).get("preset") in by_id:
            st.session_state[f"vt_preset_{cid}"] = cur_fx["preset"]
        for k, v in _slider_defaults(start).items():
            st.session_state[f"vt_{k}_{cid}"] = v
    preset = st.pills("Preset", voice_ids + fx_ids, key=f"vt_preset_{cid}", label_visibility="collapsed",
                      format_func=lambda i: by_id.get(i, {}).get("label") or i,
                      on_change=_on_preset, args=(cid, presets))
    values = {}
    c1, c2 = st.columns(2)
    for i, (k, (lbl, lo, hi, step, _p, _s)) in enumerate(TWEAK.items()):
        with (c1 if i % 2 == 0 else c2):
            values[k] = st.slider(lbl, lo, hi, step=step, key=f"vt_{k}_{cid}")
    spec = tweak_spec(preset, values, presets)
    is_line = line_only(spec, presets)
    has_voice = _style_has(char, style)
    pkey = f"vt_prev_{cid}"
    a, b = st.columns(2)
    with a:
        st.html('<div class="rs-label">A</div>')
        _voice_player(cid, style, char)
    with b:
        st.html('<div class="rs-label">B</div>')
        prev = st.session_state.get(pkey)
        if isinstance(prev, dict) and prev.get("style") == style and prev.get("spec") == spec:
            st.audio(prev["audio"], format="audio/wav")
        elif st.button("Preview the tweak", key=f"vt_go_{cid}", icon=":material/play_arrow:", disabled=not has_voice):
            try:
                audio = api.post(f"/api/characters/{cid}/voice/fx-preview", json={**spec, "style": style}, timeout=120)
                st.session_state[pkey] = {"style": style, "spec": spec, "audio": audio}
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("vd_err", e)
            st.rerun(scope="fragment")
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        if st.button("Save as voice", type="primary", icon=":material/save:", key=f"vt_save_{cid}",
                     disabled=not has_voice or is_line, help="Reverb and colours are line effects" if is_line else None):
            try:
                api.post(f"/api/characters/{cid}/voice/fx-apply", json={**spec, "style": style}, timeout=180)
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("vd_err", e)
                st.rerun(scope="fragment")
            st.session_state.pop(pkey, None)
            close()
        if st.button("Apply as effect", icon=":material/graphic_eq:", key=f"vt_fx_{cid}",
                     disabled=not spec["preset"] and not any(spec["params"].values())):
            try:
                api.put(f"/api/characters/{cid}/fx", json=spec)
            except api.ApiDown:
                raise
            except api.ApiError as e:
                _fail("vd_err", e)
                st.rerun(scope="fragment")
            close()
        st.space("stretch")
        with st.popover("Save as new", icon=":material/person_add:", type="tertiary", disabled=not has_voice or is_line):
            to = st.text_input("Character id", key=f"vt_to_{cid}", placeholder="chanakya")
            if st.button("Save as new character", key=f"vt_to_go_{cid}", type="primary", disabled=not (to or "").strip()):
                try:
                    api.post(f"/api/characters/{cid}/voice/fx-apply",
                             json={**spec, "style": style, "to": slugify(to.strip(), "voice"), "new": True},
                             timeout=180)
                except api.ApiDown:
                    raise
                except api.ApiError as e:
                    _fail("vd_err", e)
                    st.rerun(scope="fragment")
                close()


def also_in(cid: str, ep: str | None) -> list[str]:
    """Titles of the other reels that use this character (a voice is global: one per character)."""
    try:
        u = api.cached(f"usage:{cid}", 30.0, lambda: api.get(f"/api/characters/{cid}/usage"))
    except api.ApiDown:
        raise
    except api.ApiError:
        return []
    rows = [r for r in (u or {}).get("reels") or [] if isinstance(r, dict) and r.get("id") != ep]
    return unique_titles(rows)


def unique_titles(rows: list[dict]) -> list[str]:
    """Reel titles; a title two reels share gets a number, as in the reel list ("Homework", "Homework (2)")."""
    titles = [str(r.get("title") or r.get("id")) for r in rows]
    out = []
    for t, r in zip(titles, rows):
        same = sorted((str(x.get("id") or "") for x, tx in zip(rows, titles) if tx == t), key=lambda i: (len(i), i))
        k = same.index(str(r.get("id") or "")) + 1 if len(same) > 1 else 1
        out.append(t if k == 1 else f"{t} ({k})")
    return out


@st.dialog("Voice options", width="large", on_dismiss=_dismiss)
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
    also = also_in(cid, ep)
    if also:
        flow.muted("Also in: " + ", ".join(also))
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
        flow.muted("This voice is locked, so every reel sounds the same. To change it, close this and press Unlock "
                   "voice on the character's row.")
        return
    flow.muted("Library: pick a ready voice · Generate: make one from a sample sentence · Upload: your own "
               "recording · Tweak: pitch, size, warmth · Whisper from normal: make the whisper voice · Engine: speed or "
               "quality of the voice conversion")
    t_lib, t_gen, t_up, t_tw, t_wh, t_eng = st.tabs(["Library", "Generate", "Upload", "Tweak", "Whisper from normal",
                                                     "Engine"])
    with t_lib:
        with flow.guard("Library"):
            library_tab(cid, ep)
    with t_tw:
        with flow.guard("Tweak"):
            tweak_tab(cid, char, meta)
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
            if st.button("Generate the voice", type="primary", icon=":material/auto_awesome:", key=f"vg_go_{cid}",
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
            if st.button("Save the engine", type="primary", icon=":material/save:", key=f"ve_go_{cid}",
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
