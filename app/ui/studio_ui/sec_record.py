"""Card 3: Record. Teleprompter + one big mic; auto-advances to the next missing line."""
from __future__ import annotations

import hashlib

import streamlit as st

from . import api, dialogs, flow

RECORDED = ("ok", "warn", "accepted")
STYLES = ("normal", "whisper", "loud")
DOT_WORD = {"ok": "recorded", "warn": "recorded, check it", "cur": "showing now", "todo": "not recorded yet"}


def shot_lines(shots: list[dict]) -> list[dict]:
    """Spoken lines of a (normalised) episode; the API fills in each line's style."""
    return [{"id": s.get("id"), "speaker": s.get("speaker"), "dialogue": s.get("dialogue") or "",
             "direction": s.get("direction") or "", "style": s.get("style") if s.get("style") in STYLES else "normal"}
            for s in shots or [] if isinstance(s, dict) and s.get("speaker")]


def episode_data(ep: str) -> dict:
    return api.cached(f"epdata:{ep}", 20.0, lambda: api.get(f"/api/episodes/{ep}"))


def lines_of(P: dict, ep: str) -> list[dict]:
    rl = flow.sec(P, "record").get("lines")
    if isinstance(rl, list) and rl and isinstance(rl[0], dict) and "dialogue" in rl[0]:
        return rl
    return shot_lines((episode_data(ep) or {}).get("episode", {}).get("shots"))


def raw_status(P: dict) -> dict[str, str]:
    pl = flow.sec(P, "process").get("lines") or {}
    out = {lid: (v.get("raw") if isinstance(v, dict) else None) or "missing" for lid, v in pl.items()}
    for lid in (flow.sec(P, "record").get("warnings") or {}):
        if out.get(lid) not in ("accepted",):
            out[lid] = "warn"
    return out


def _cur_map() -> dict:
    return st.session_state.setdefault("cur_line", {})


def next_missing(ids: list[str], status: dict, after: str | None, done: str | None = None) -> str | None:
    s = dict(status)
    if done:
        s[done] = "ok"
    start = ids.index(after) + 1 if after in ids else 0
    for lid in ids[start:] + ids[:start]:
        if s.get(lid, "missing") not in RECORDED:
            return lid
    return None


def _go(ep: str, lid: str):
    _cur_map()[ep] = lid
    st.session_state.pop("rec_warn", None)


def _step(ep: str, ids: list[str], cur: str, d: int):
    i = ids.index(cur) if cur in ids else 0
    _go(ep, ids[max(0, min(len(ids) - 1, i + d))])


def save_take(ep: str, lid: str, blob: bytes, name: str, ids: list[str], status: dict, retry: bool = False):
    """Upload a take once. On an API error the recording stays in the recorder (not thrown away) and
    "Save again" retries it; it is not re-sent by itself on every rerun."""
    digest = hashlib.sha1(blob).hexdigest()
    key = (ep, lid, digest)
    if st.session_state.get("_saved_take") == key or (st.session_state.get("_take_err") == key and not retry):
        return
    try:
        r = api.post(f"/api/episodes/{ep}/recordings/{lid}", files={"file": (name, blob)}) or {}
    except api.ApiDown:
        raise
    except api.ApiError as e:
        st.session_state["_take_err"] = key
        st.session_state["_take_err_msg"] = f"Not saved: {e}"
        return
    st.session_state.pop("_take_err", None)
    st.session_state["_saved_take"] = key
    st.session_state["take_no"] = st.session_state.get("take_no", 0) + 1
    api.invalidate("pipe:")
    warns = r.get("warnings") or []
    if warns:
        msgs = r.get("messages") or warns
        st.session_state["rec_warn"] = {"ep": ep, "lid": lid, "msgs": [str(m) for m in msgs]}
    else:
        st.session_state.pop("rec_warn", None)
        st.session_state["rec_last"] = {"ep": ep, "lid": lid}
        nxt = next_missing(ids, status, lid, done=lid)
        if nxt:
            _cur_map()[ep] = nxt
    st.rerun()


def _keep(ep: str, lid: str, ids: list[str], status: dict):
    try:
        api.post(f"/api/episodes/{ep}/recordings/{lid}/keep")
    except api.ApiDown:
        raise
    except api.ApiError as e:
        st.session_state.setdefault("_flash_err", []).append(str(e))
        return
    api.invalidate("pipe:")
    st.session_state.pop("rec_warn", None)
    st.session_state["rec_last"] = {"ep": ep, "lid": lid}
    nxt = next_missing(ids, status, lid, done=lid)
    if nxt:
        _cur_map()[ep] = nxt


def _redo(ep: str | None = None, lid: str | None = None):
    st.session_state.pop("rec_warn", None)
    st.session_state["rec_again"] = (ep, lid)   # the owner chose Record again: show the mic, not the question
    st.session_state["take_no"] = st.session_state.get("take_no", 0) + 1


def _undo(ep: str, lid: str):
    if flow.act("POST", f"/api/episodes/{ep}/recordings/{lid}/undo") is not None:
        st.session_state.pop("rec_last", None)
        _go(ep, lid)


def summary(rec: dict) -> str:
    n, t = rec.get("recorded", 0), rec.get("total", 0)
    w = len(rec.get("warnings") or {})
    return f"{n}/{t} takes" + (f" · {w} to check" if w else "")


def render(P: dict, ep, state: str, nxt, prev):
    rec = flow.sec(P, "record")
    if state == "locked":
        t = rec.get("total")
        flow.locked_row("record", f"{t} lines" if t else "", P=P)
        return
    if not flow.is_open("record", state, nxt):
        flow.done_row("record", summary(rec), nxt)
        return
    lines = lines_of(P, ep)
    ids = [l["id"] for l in lines]
    status = raw_status(P)
    with flow.card("record", state, nxt):
        recorded = sum(1 for i in ids if status.get(i) in RECORDED)
        warn_n = sum(1 for i in ids if status.get(i) == "warn")
        row = flow.head("record", state, f"{recorded} of {len(ids)} recorded" + (f" · {warn_n} to check" if warn_n else ""),
                        nxt)
        with row:
            flow.close_button("record")
        flow.hint("record", flow.step_hint("record", state, False))
        if not lines:
            flow.muted("No lines to record yet: add them in step 1 Story.")
            return
        cmap = _cur_map()
        cur = cmap.get(ep)
        if cur not in ids:
            cur = rec.get("next_line") if rec.get("next_line") in ids else (next_missing(ids, status, None) or ids[0])
            cmap[ep] = cur
        line = lines[ids.index(cur)]
        pending = st.session_state.get("rec_warn")
        if pending and (pending.get("ep"), pending.get("lid")) != (ep, cur):
            pending = None
        if not pending and status.get(cur) == "warn" and st.session_state.get("rec_again") != (ep, cur):   # a doubtful take saved earlier (or in another tab):
            msgs = [str(m) for m in line.get("messages") or []]   # the same question, after a reload too
            pending = {"ep": ep, "lid": cur, "msgs": msgs or ["This take may have a problem: listen to it."]}

        # ---- dots
        with st.container(key="rs_dots", horizontal=True, gap=None):
            for i, l in enumerate(lines):
                s = status.get(l["id"], "missing")
                tag = "cur" if l["id"] == cur else "warn" if s == "warn" else "ok" if s in ("ok", "accepted") else "todo"
                st.button(str(i + 1), key=f"dot__{i}__{tag}",
                          help=f"Line {i + 1} ({DOT_WORD[tag]}): {l['dialogue'][:80]}",
                          on_click=_go, args=(ep, l["id"]))

        # ---- teleprompter
        sty = line.get("style") or "normal"
        sty_html = f'<span class="tp-sty {sty}">{sty}</span>' if sty != "normal" else ""
        st.html(f'<div class="tp"><div class="tp-who"><span class="tp-spk">{flow.esc(flow.speaker_name(P, line["speaker"]))}</span>{sty_html}'
                f'<span class="tp-num">{ids.index(cur) + 1} / {len(ids)}</span></div>'
                f'<div class="tp-line">{flow.esc(line["dialogue"] or "…")}</div>'
                f'<div class="tp-dir">{flow.esc(line["direction"])}</div></div>')

        take_no = st.session_state.get("take_no", 0)
        bust = ((flow.sec(P, "process").get("lines") or {}).get(cur, {}).get("audio") or {}).get("raw") or P.get("rev") or ""
        if pending:
            with st.container(key="rs_warn", horizontal=True, vertical_alignment="center"):
                st.html(f'<div class="rs-warnl">&#9888;&nbsp;{flow.esc(" · ".join(pending["msgs"][:2]))}</div>')
                st.button("Keep this take", key="rec_keep", icon=":material/check:", on_click=_keep,
                          args=(ep, cur, ids, status), help="Use it anyway and go to the next line")
                st.button("Record again", key="rec_redo", type="primary", icon=":material/mic:", on_click=_redo,
                          args=(ep, cur),
                          help="Throw this take away and record the line again")
            with st.container(key="rs_take"):
                st.audio(api.media_url(f"/api/episodes/{ep}/audio/raw/{cur}", bust))
        else:
            with st.container(key="rs_mic"):
                audio = st.audio_input("Record", sample_rate=48000, key=f"mic_{ep}_{cur}_{take_no}",
                                       label_visibility="collapsed")
            if audio is not None:
                blob = audio.getvalue()
                save_take(ep, cur, blob, "take.wav", ids, status)
                failed = st.session_state.get("_take_err")
                if failed and failed[:2] == (ep, cur):
                    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                        flow.err(st.session_state.get("_take_err_msg") or "Not saved")
                        if st.button("Save again", key="rec_resave", type="primary", icon=":material/refresh:"):
                            save_take(ep, cur, blob, "take.wav", ids, status, retry=True)
                            st.rerun()

        # ---- nav row
        with st.container(key="rs_nav", horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
            st.button("Previous line", key="rec_back", type="tertiary", shortcut="Left", help="Left arrow key",
                      on_click=_step, args=(ep, ids, cur, -1), disabled=ids.index(cur) == 0)
            with st.container(horizontal=True, width="content", gap="small"):
                # no hover tip: it would sit over the popover's last row (the first line inside says the same)
                with st.popover("Upload a take", icon=":material/upload:", type="tertiary"):
                    names = flow.line_names(P)
                    flow.muted(f"Recorded on your phone? One audio file is saved as {names.get(cur, 'this line')}. "
                               "A .zip fills every line its files are named after (list below).")
                    f = st.file_uploader("Take or zip", type=["wav", "m4a", "mp3", "webm", "ogg", "zip"],
                                         key=f"upl_{ep}_{cur}_{take_no}", label_visibility="collapsed")
                    flow.muted("File names for a .zip (any audio type" + ("; scroll for the rest):" if len(ids) > 4
                                                                         else "):"))
                    # at most 4 rows tall (it scrolls): the popover's last row stays on a 1280 x 800 screen
                    st.code("\n".join(f"{lid}.m4a   ->  {names.get(lid, lid)}" for lid in ids[:60]),
                            language=None, wrap_lines=True, height=98 if len(ids) > 4 else "content")
                    if f is not None:
                        if f.name.lower().endswith(".zip"):
                            r = flow.act("POST", f"/api/episodes/{ep}/recordings-zip",
                                         files={"file": (f.name, f.getvalue())}, timeout=600)
                            # sent once either way: a new uploader (the error shows below)
                            st.session_state["take_no"] = take_no + 1
                            if r is not None:
                                st.toast(f"{len(r.get('saved') or [])} takes saved")
                            st.rerun()
                        else:
                            save_take(ep, cur, f.getvalue(), f.name, ids, status)
                            failed = st.session_state.get("_take_err")
                            if failed and failed[:2] == (ep, cur):
                                flow.err(st.session_state.get("_take_err_msg") or "Not saved")
                if st.button("Edit this line", key="rec_fix", icon=":material/edit:", type="tertiary",
                             help="Fix a typo or change the words, direction or style of this line"):
                    dialogs.open_dialog("line", ep=ep, lid=cur)
            st.button("Next line", key="rec_skip", type="tertiary", help="Right arrow key. The take is not needed "
                      "now; you can come back to it.",
                      shortcut="Right", on_click=_step, args=(ep, ids, cur, 1), disabled=ids.index(cur) == len(ids) - 1)

        # ---- the current take (when re-recording) / last saved
        if not pending and status.get(cur) in RECORDED:
            with st.container(key="rs_take"):
                st.audio(api.media_url(f"/api/episodes/{ep}/audio/raw/{cur}", bust))
        last = st.session_state.get("rec_last")
        if last and last.get("ep") == ep and last.get("lid") != cur and last.get("lid") in ids:
            with st.container(key="rs_last", horizontal=True, vertical_alignment="center"):
                st.html(f'<div class="rs-muted">Saved <b>{flow.esc(flow.line_label(P, last["lid"]))}</b> '
                        f'<span class="rs-okl">&#10003;</span></div>')
                prev_take = next((l.get("has_prev") for l in lines if l["id"] == last["lid"]), True)
                if prev_take is not False:  # Undo puts the previous take back
                    st.button("Undo last take", key="rec_undo", icon=":material/undo:", type="tertiary",
                              on_click=_undo, args=(ep, last["lid"]),
                              help="Put the take you had before back for that line")
        flow.flash_errors()
