"""Card 2: Voices for this episode's speakers. Tiles + Change dialog + Lock all."""
from __future__ import annotations

import base64

import streamlit as st

from . import api, dialogs, flow

STYLES = ("normal", "whisper", "loud")
PALETTE = ["#FFB86B", "#7FD1FF", "#C8A2FF", "#9BE29B", "#FF9EB5", "#F5D76E"]


def avatar_html(cid: str, name: str, look: str = "", i: int = 0) -> str:
    def _png():
        try:
            b = api.get(f"/api/characters/{cid}/preview.png?mood=idle")
            return base64.b64encode(b).decode() if isinstance(b, (bytes, bytearray)) and b[:4] == b"\x89PNG" else ""
        except api.ApiDown:
            raise
        except api.ApiError:
            return ""
    b64 = api.cached(f"avatar:{cid}:{look}", 600.0, _png)
    if b64:
        return f'<img src="data:image/png;base64,{b64}" alt="">'
    return f'<span class="av" style="background:{PALETTE[i % len(PALETTE)]}">{flow.esc((name or cid)[:1].upper())}</span>'


def styles_of(c: dict) -> dict[str, bool]:
    """{style: has a reference voice} from cast.chars[].styles ({style: {exists, mtime}})."""
    s = c.get("styles") if isinstance(c.get("styles"), dict) else {}
    out = {k: bool((s.get(k) or {}).get("exists")) for k in STYLES}
    out["normal"] = out["normal"] or bool(c.get("has_voice"))
    return out


def needed_styles(c: dict) -> list[str]:
    return [x for x in c.get("needs") or [] if x in STYLES]


def voice_jobs() -> dict[str, dict]:
    """Active voice / whisper jobs by character id (live progress while the card polls)."""
    def _get():
        out: dict[str, dict] = {}
        for kind in ("voice", "whisperize"):
            try:
                js = api.get(f"/api/jobs?kind={kind}&active=true&limit=20") or []
            except api.ApiDown:
                raise
            except api.ApiError:
                js = []
            for j in js:
                if isinstance(j, dict):
                    out[(j.get("params") or {}).get("cid")] = j
        return out
    return api.cached("voice_jobs", 1.5, _get)


def summary(chars: list[dict], cast: dict | None = None) -> str:
    if cast and cast.get("summary"):
        return str(cast["summary"])
    names = ", ".join(c.get("name") or c["id"] for c in chars)
    locked = sum(1 for c in chars if c.get("locked"))
    if chars and locked == len(chars):
        return f"{locked} voices locked · {names}"
    return names


def lock_all(ep: str):
    """Lock every speaker voice of the episode, then turn Autopilot on."""
    flow.act("POST", f"/api/episodes/{ep}/voices/lock", json={"autopilot": True}, ok="Voices locked")
    st.session_state["open"] = None
    api.invalidate()


def status_of(c: dict, job: dict | None) -> tuple[str, str]:
    if job or c.get("job"):
        p = (job or {}).get("progress")
        return "busy", "Making" + (f" · {int(float(p) * 100)}%" if isinstance(p, (int, float)) and p > 0 else "")
    if not c.get("has_voice"):
        return "none", "No voice"
    if c.get("locked"):
        return "locked", "Locked"
    return "open", "Unlocked"


def style_marks(c: dict) -> str:
    have, need = styles_of(c), needed_styles(c)
    if not c.get("has_voice"):  # "No voice" says it already
        return ""
    if not (set(need) - {"normal"} or any(have.get(s) for s in ("whisper", "loud"))):
        return ""
    spans = []
    for s in STYLES:
        if have.get(s):
            spans.append(f'<span class="on">{s}</span>')
        elif s in need:
            spans.append(f'<span class="miss" title="Uses the normal voice">{s}?</span>')
    return f'<div class="vs">{"".join(spans)}</div>'


def tile(ep: str, c: dict, i: int, jobs: dict, P: dict):
    cid = c["id"]
    status, label = status_of(c, jobs.get(cid))
    play = ""
    if c.get("has_voice"):
        play = flow.play_button(api.media_url(f"/api/characters/{cid}/voice.wav?style=normal",
                                              c.get("mtime") or P.get("rev") or ""),
                                f"Play {c.get('name') or cid}")
    marks = style_marks(c)  # shown beside the name; under it on narrow screens (CSS)
    eng = " · ".join(x for x in (c.get("engine_label") if c.get("engine") not in (None, "seedvc_v1") else "",
                                 "FX" if c.get("fx") else "") if x)
    with st.container(key=f"tile__{cid}__{status}", horizontal=True, vertical_alignment="center", gap="small"):
        st.html(f'<div class="vt">{avatar_html(cid, c.get("name") or cid, str(c.get("look") or ""), i)}'
                f'<div class="grow"><div class="nm">{flow.esc(c.get("name") or cid)}'
                f'{f" <small>{flow.esc(eng)}</small>" if eng else ""}</div>'
                f'<div class="st {status}"><i></i>{flow.esc(label)}</div>{marks.replace("vs", "vs in", 1)}</div>'
                f'{marks}</div>')
        if play:
            st.html(play, width="content")
        if st.button("Change", key=f"vchange_{cid}", icon=":material/tune:", type="tertiary"):
            dialogs.open_dialog("voice", ep=ep, cid=cid)
            st.rerun(scope="app")  # the tile lives in a fragment; dialogs open at the end of a full run


def render(P: dict, ep, state: str, nxt, prev):
    cast = flow.sec(P, "cast")
    chars = [c for c in cast.get("chars") or [] if isinstance(c, dict) and c.get("id")]
    if state == "locked":
        flow.locked_row("cast", f"{len(chars)} characters" if chars else "")
        return
    if not flow.is_open("cast", state, nxt):
        flow.done_row("cast", summary(chars, cast), nxt)
        return
    busy0 = state == "running" or any(c.get("job") for c in chars) or bool(voice_jobs())

    @st.fragment(run_every=2.0 if busy0 else None)
    def _card():
        js = voice_jobs()
        busy = bool(js) or any(c.get("job") for c in chars)
        if busy0 and not js and st.session_state.get("_cast_polled"):  # a voice finished: refresh everything
            st.session_state.pop("_cast_polled", None)
            api.invalidate()
            if not flow.record_active():  # a full rerun could remount the recorder and drop a take
                st.rerun(scope="app")
        st.session_state["_cast_polled"] = busy0
        with flow.card("cast", state, nxt):
            missing = [c for c in chars if not c.get("has_voice")]
            unlocked = [c for c in chars if c.get("has_voice") and not c.get("locked")]
            sub = (f"{len(missing)} need{'s' if len(missing) == 1 else ''} a voice" if missing else
                   f"{len(unlocked)} to lock" if unlocked else summary(chars, cast))
            row = flow.head("cast", "running" if busy and state != "done" else state, sub, nxt)
            with row:
                flow.close_button("cast")
            if not chars:
                flow.muted("No speakers")
            with st.container(key="rs_tiles", gap="small"):
                for j, c in enumerate(chars):
                    with flow.guard(c.get("name") or c["id"]):
                        tile(ep, c, j, js, P)
            if unlocked:
                if st.button("Lock all voices", type="primary", icon=":material/lock:", key="lock_all",
                             disabled=bool(missing) or not unlocked):
                    lock_all(ep)
                    st.rerun(scope="app")
            flow.flash_errors()
    _card()
