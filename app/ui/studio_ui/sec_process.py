"""Card 4: Clean & voice. Progress, one chip per line, A/B listen, Stop / Start now / redo."""
from __future__ import annotations

import streamlit as st

from . import api, flow

KINDS = {"My take": "raw", "Cleaned": "clean", "Character voice": "converted"}


def chip_class(l: dict) -> str:
    v, c, r = l.get("voice"), l.get("clean"), l.get("raw")
    if l.get("error") or v == "failed" or c == "failed":
        return "err"
    if v == "running":
        return "run"
    if c == "running":
        return "clean"
    if v == "fresh":
        return "ok"
    if r in (None, "missing"):
        return "none"
    if v == "stale":
        return "stale"
    if c == "fresh":
        return "cleaned"
    return ""


def counts(lines: dict) -> tuple[int, int]:
    have = [l for l in lines.values() if isinstance(l, dict) and l.get("raw") not in (None, "missing")]
    fresh = sum(1 for l in have if l.get("voice") == "fresh")
    return fresh, len(have)


def eta_txt(s) -> str:
    if not isinstance(s, (int, float)) or s <= 0:
        return ""
    return f"~{int(s)} s left" if s < 90 else f"~{int(round(s / 60))} min left"


def go_label(pr: dict, state: str) -> str:
    """Main button of a manual Clean & voice card (same counts as the Next strip)."""
    todo, conv = int(pr.get("todo") or 0), int(pr.get("todo_voice", pr.get("todo")) or 0)
    if state == "stale" and conv:
        return f"Redo {conv} line{'s' if conv != 1 else ''}"
    if todo and not conv:
        return f"Clean {todo} take{'s' if todo != 1 else ''}"
    return f"Clean & voice {todo} line{'s' if todo != 1 else ''}" if todo else "Clean & voice"


def _run(ep: str, lines: list[str] | None = None, force: bool = False):
    body = {"stage": "process"}
    if lines:
        body["lines"] = lines
    if force:
        body["force"] = True
    flow.act("POST", f"/api/episodes/{ep}/pipeline/run", json=body, ok="Started")


def _set_auto(ep: str):
    flow.act("PUT", f"/api/episodes/{ep}/autopilot", json={"process": bool(st.session_state.get("auto_process"))})


def summary(pr: dict) -> str:
    if pr.get("summary"):
        return str(pr["summary"])
    fresh, total = counts(pr.get("lines") or {})
    return f"{total or fresh} lines in character voice"


def _listen(ep: str, pr: dict, P: dict):
    lines = pr.get("lines") or {}
    have = [lid for lid, l in lines.items() if isinstance(l, dict) and l.get("raw") not in (None, "missing")]
    if not have:
        return
    with st.container(key="rs_listen", horizontal=True, vertical_alignment="center", gap="small"):
        sel = st.session_state.get("ab_line")
        if sel not in have:
            st.session_state["ab_line"] = next((x for x in have if lines[x].get("voice") == "fresh"), have[0])
        st.html('<div class="rs-rowl">Listen</div>', width="content")
        names = flow.line_names(P)
        lid = st.selectbox("Line", have, key="ab_line", label_visibility="collapsed", width=190,
                           format_func=lambda x: names.get(x, x), help="Which line to listen to")
        if st.session_state.get("ab_kind") not in KINDS:
            st.session_state["ab_kind"] = "Character voice"
        kind_label = st.segmented_control("Version", list(KINDS), key="ab_kind", label_visibility="collapsed",
                                          required=True, help="My take: as recorded. Cleaned: room noise removed. "
                                                              "Character voice: what goes in the video.")
        flow.action_button("Redo this line", "ab_redo", "POST", f"/api/episodes/{ep}/pipeline/run",
                           json={"stage": "process", "lines": [lid], "force": True}, type="tertiary",
                           icon=":material/refresh:", ok="Redoing", help="Clean & voice this line again")
    l = lines.get(lid) or {}
    kind = KINDS.get(kind_label or "Character voice", "converted")
    ready = {"raw": l.get("raw") not in (None, "missing"), "clean": l.get("clean") in ("fresh", "stale"),
             "converted": l.get("voice") in ("fresh", "stale")}[kind]
    if ready:
        bust = (l.get("audio") or {}).get(kind) or P.get("rev") or ""
        st.audio(api.media_url(f"/api/episodes/{ep}/audio/{kind}/{lid}", bust))
    else:
        flow.muted("This version is not made yet.")


def render(P: dict, ep, state: str, nxt, prev):
    poll = flow.polls(P, "process")

    @st.fragment(run_every=1.5 if poll else None)
    def _card():
        P1, again = flow.live(P, ep, "process")
        if again:
            flow.maybe_full_rerun(P1)
        s = flow.state_of(P1, "process")
        n1 = flow.next_section(P1)
        flow.arrow(prev, s, n1 == "process")
        pr = flow.sec(P1, "process")
        lines = pr.get("lines") or {}
        fresh, total = counts(lines)
        if s == "locked":
            flow.locked_row("process", P=P1)
            return
        if not flow.is_open("process", s, n1):
            flow.done_row("process", summary(pr), n1)
            return
        ap = P1.get("autopilot") or {}
        with flow.card("process", s, n1):
            if s == "running":
                sub = flow.humanize(P1, pr.get("message")) or "Working"
            elif s == "waiting":
                sec_left = pr.get("starts_in_s")
                sub = (f"Starts in {int(round(sec_left))} s" if isinstance(sec_left, (int, float)) else
                       "Waits for the rest of the takes" if fresh >= total else "Starting soon")
            elif s == "paused":
                sub = "Paused"
            elif s == "error":
                sub = "Stopped on an error"
            elif s == "done":
                sub = summary(pr)
            else:
                todo = int(pr.get("todo") or 0)
                sub = f"{todo} line{'s' if todo != 1 else ''} to do" if todo else ""
            row = flow.head("process", s, sub, n1)
            with row:
                flow.close_button("process")
                if s in ("running", "waiting"):
                    flow.action_button("Stop", "proc_stop", "POST", f"/api/episodes/{ep}/pipeline/stop",
                                       json={"stage": "process"}, ok="Stopped", type="tertiary", icon=":material/stop_circle:",
                                       help="Stop Clean & voice. Finished lines are kept.")
                with st.popover("Options", icon=":material/settings:", type="tertiary",
                                help="Run by itself, or redo every line"):
                    st.session_state["auto_process"] = bool(ap.get("process", ap.get("on")))
                    st.toggle("Run by itself after recording", key="auto_process", on_change=_set_auto, args=(ep,),
                              disabled=not ap.get("on"),
                              help="Part of Autopilot (top right): turn Autopilot on first" if not ap.get("on") else
                              "Off: this step waits for you to press its button")
                    st.html('<div class="rs-warnl">Redo all lines</div>')
                    flow.muted("Cleans and voices every line again. The current character voices of these lines are "
                               "replaced.")
                    sure = st.checkbox("Yes, redo every line", key="proc_redo_sure")
                    if st.button("Redo all lines", key="proc_redo_all", icon=":material/replay:", disabled=not sure):
                        st.session_state.pop("proc_redo_sure", None)
                        _run(ep, None, True)
                        st.rerun(scope="app")
            vids = flow.sec(P1, "render").get("videos") or {}
            made = any(isinstance(v, dict) and v.get("exists") for v in vids.values())
            flow.hint("process", flow.step_hint("process", s, bool(ap.get("on") and ap.get("process", True)),
                                                bool(ap.get("on") and ap.get("render", True)), has_video=made))
            if s in ("running", "waiting", "ready", "stale", "paused", "error") and total:
                prog = pr.get("progress")
                frac = prog if isinstance(prog, (int, float)) else fresh / max(total, 1)
                flow.bar(frac, f"{fresh} of {total}", eta_txt(pr.get("eta_s")) if s == "running" else "")
            if lines:
                chips = []
                names = flow.line_names(P1)
                for lid, l in lines.items():
                    if not isinstance(l, dict):
                        continue
                    cls = chip_class(l)
                    mark = "&#10003; " if cls == "ok" else "! " if cls == "err" else ""
                    chips.append(f'<span class="rs-c {cls}" title="{flow.esc(l.get("error") or "")}">{mark}'
                                 f'{flow.esc(names.get(lid, lid))}</span>')
                st.html(f'<div class="rs-chips">{"".join(chips)}</div>'
                        '<div class="rs-legend"><span class="rs-rowl">Key</span><span class="rs-c ok">&#10003; voiced</span>'
                        '<span class="rs-c cleaned">cleaned</span><span class="rs-c run">working</span>'
                        '<span class="rs-c stale">out of date</span><span class="rs-c err">! failed</span>'
                        '<span class="rs-c none">not recorded</span></div>')
            if s == "error":
                msg = pr.get("error") or pr.get("message") or next(
                    (l.get("error") for l in lines.values() if isinstance(l, dict) and l.get("error")), "Failed")
                flow.err(str(msg))
            if s not in ("running", "done"):
                with st.container(horizontal=True, gap="small", vertical_alignment="center"):
                    run = f"/api/episodes/{ep}/pipeline/run"
                    retry = f"/api/episodes/{ep}/pipeline/retry"
                    if s == "waiting":
                        flow.action_button("Start now", "proc_now", "POST", run, json={"stage": "process"},
                                           type="primary", icon=":material/play_arrow:")
                    if s == "paused":
                        flow.action_button("Resume", "proc_resume", "POST", f"/api/episodes/{ep}/pipeline/resume",
                                           json={"stage": "process"},
                                           type="primary", icon=":material/play_arrow:")
                    if s == "error":
                        flow.action_button("Try again", "proc_retry", "POST", retry, json={"stage": "process"},
                                           type="primary", icon=":material/refresh:")
                    if s in ("ready", "stale"):
                        flow.action_button(go_label(pr, s), "proc_go", "POST", run, json={"stage": "process"},
                                           type="primary", icon=":material/graphic_eq:")
            _listen(ep, pr, P1)
            flow.flash_errors()
    _card()
