"""Card 5: Video. Progress while rendering; then the player in a phone frame, download, beep words."""
from __future__ import annotations

import streamlit as st

from . import api, flow
from .sec_record import lines_of

# the two versions of a video. The file is called "clean" inside the app; the owner sees "Beeped" (step 4
# "Clean & voice" means removing room noise, a different thing)
VARIANTS = {"Uncensored": "uncensored", "Beeped": "clean"}
WORD = {"uncensored": "uncensored", "clean": "beeped"}
DOWNLOAD = {"uncensored": "Download uncensored video (MP4)", "clean": "Download beeped video (MP4)"}


def download_label(variant: str, have: list[str]) -> str:
    """One name per file, the same on the Video and Post cards. With only one version made it is just 'video'."""
    return DOWNLOAD.get(variant, "Download video (MP4)") if len(have) > 1 or variant == "clean" else \
        "Download video (MP4)"


def exists(v) -> bool:
    if isinstance(v, dict):
        return bool(v.get("exists", v.get("mtime") is not None or bool(v.get("size"))))
    return bool(v)


def _dur(v) -> str:
    if not isinstance(v, (int, float)) or v <= 0:
        return ""
    return f"{int(v) // 60}:{int(v) % 60:02d}"


def summary(rd: dict) -> str:
    """'Up to date · 0:42', and the versions only when there are two ('uncensored + beeped'). Always built here
    from the videos that exist (the API's own summary named the version even when there was only one)."""
    vids = rd.get("videos") or {}
    have = [k for k in ("uncensored", "clean") if exists(vids.get(k))]
    bits = []
    if rd.get("state") == "done":
        bits.append("Up to date")
    u = vids.get("uncensored") if isinstance(vids.get("uncensored"), dict) else {}
    d = _dur(rd.get("duration") or u.get("duration"))
    if d:
        bits.append(d)
    if have and have != ["uncensored"]:      # one plain version: no need to call it "uncensored"
        bits.append(" + ".join(WORD.get(k, k) for k in have))
    return " · ".join(bits)


def _ago(ts) -> str:
    import time
    try:
        s = max(0, time.time() - float(ts))
    except (TypeError, ValueError):
        return ""
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return f"{int(s // 3600)} h ago"
    return time.strftime("%d %b", time.localtime(float(ts)))


def beep_count(P: dict, ep: str) -> int | None:
    rd = flow.sec(P, "render")
    if isinstance(rd.get("beeps"), int):
        return rd["beeps"]
    try:
        from .sec_record import episode_data
        shots = (episode_data(ep) or {}).get("episode", {}).get("shots") or []
    except api.ApiError:
        return None
    return sum(len([b for b in s.get("beep") or [] if "word" in b]) for s in shots if isinstance(s, dict))


def _set_auto(ep: str):
    flow.act("PUT", f"/api/episodes/{ep}/autopilot", json={"render": bool(st.session_state.get("auto_render"))})


def _save_beep(ep: str, lid: str, words: list[dict], ranges: list[dict]):
    picked = st.session_state.get(f"beep_{ep}_{lid}") or []
    marks = []
    for lab in picked:
        try:
            w = words[int(str(lab).split(":", 1)[0])]
        except (ValueError, IndexError):
            continue
        word = w.get("clean") or w.get("word")
        if word and {"word": word} not in marks:
            marks.append({"word": word})
    marks += ranges
    if flow.act("PUT", f"/api/episodes/{ep}/beep/{lid}", json={"beep": marks}, ok="Beeps saved") is not None:
        api.invalidate(f"beep:{ep}:{lid}")


def beep_popover(P: dict, ep: str):
    lines = [l for l in lines_of(P, ep) if l.get("dialogue")]
    if not lines:
        return
    with st.popover("Beep out words", icon=":material/volume_off:", width="stretch",
                    help="Pick swear words to cover with a beep in the beeped version of the video"):
        flow.muted("Pick a line, then click the words to beep. Saved as you click; the video updates next time it "
                   "is made.")
        ids = [l["id"] for l in lines]
        text = {l["id"]: l["dialogue"] for l in lines}
        lid = st.selectbox("Line", ids, key=f"beep_line_{ep}", format_func=lambda i: f"{i} · {text[i][:42]}",
                           label_visibility="collapsed")
        with flow.guard("Beep"):
            b = api.cached(f"beep:{ep}:{lid}", 30.0, lambda: api.get(f"/api/episodes/{ep}/beep/{lid}"))
            words = b.get("words") or []
            marked = {str(m.get("word", "")).lower() for m in b.get("beep") or [] if "word" in m}
            ranges = [{"start": m["start"], "end": m["end"]} for m in b.get("beep") or [] if "start" in m]
            labels = [f"{w['index']}:{w['word']}" for w in words]
            default = [lab for lab, w in zip(labels, words) if str(w.get("clean", w.get("word"))).lower() in marked]
            st.pills("Words", labels, selection_mode="multi", default=default, key=f"beep_{ep}_{lid}",
                     format_func=lambda x: x.split(":", 1)[1], label_visibility="collapsed",
                     on_change=_save_beep, args=(ep, lid, words, ranges))
            if ranges:
                flow.muted(f"+ {len(ranges)} time range{'s' if len(ranges) != 1 else ''}")


CHK_MARK = {"pass": "✓", "fail": "✕", "warn": "!", "manual": "○", "not-checked": "–", "info": "·"}
# plain-English name and what to do, per checklist item (the engine's labels are short jargon)
CHK_PLAIN = {
    "frame1": ("The first second grabs attention", "The opening frame is still or has no clear subject. Ask the AI "
               "to open on an action or a face."),
    "shots_differ": ("Each shot looks different", "Two shots in a row look alike. Ask the AI for a new angle or "
                     "place in one of them."),
    "always_moving": ("Something always moves", "The picture stands still for over a second somewhere. Ask the AI "
                      "for a small action there (a nod, a prop, a camera move)."),
    "eyelines": ("Characters look at each other", "Someone looks the wrong way or swaps sides between shots."),
    "world": ("The place looks lived in", "A shot has an empty background. Ask the AI for a location with more "
              "detail."),
    "contact": ("Hands really touch things", "A hand and an object do not quite meet. Usually small: check it in "
                "the video."),
    "emotion": ("Faces show the feeling", "A face stays blank where the line has a feeling. Add a direction like "
                "(angry) to that line."),
    "punchline": ("A pause before the punchline", "Give the punchline a beat of silence before it and a reaction "
                  "after it."),
    "ending": ("The ending makes people want more", "Ask the AI for a twist or a hook in the last shot."),
    "safe_box": ("Nothing hides under the app's buttons", "A face or text is close to the edges where the phone "
                 "app puts its buttons. Watch the start and the end."),
    "text_size": ("Text is big enough to read", "Some text on screen is small. Shorten it."),
    "sound": ("Voices are the loudest sound", "A sound covers a voice, or an action has no sound."),
    "format": ("Right video size and format", "Press Make video again in Options."),
    "watched": ("You watched it with sound", "Tick the box below after watching."),
}


def chk_plain(g: dict) -> tuple[str, str]:
    return CHK_PLAIN.get(g.get("id"), (g.get("label") or g.get("id") or "", g.get("title") or ""))


def _checklist_data(ep: str, variant: str) -> dict:
    return api.cached(f"chk:{ep}:{variant}", 10.0,
                      lambda: api.get(f"/api/episodes/{ep}/checklist", params={"variant": variant}))


def _run_checklist(ep: str, variant: str):
    if flow.act("POST", f"/api/episodes/{ep}/checklist", json={"variant": variant, "wait": True},
                timeout=300) is not None:
        api.invalidate(f"chk:{ep}:")


def _set_watched(ep: str, variant: str):
    on = bool(st.session_state.get(f"chk_watched_{ep}_{variant}"))
    if flow.act("PUT", f"/api/episodes/{ep}/checklist/watched", json={"variant": variant, "watched": on}) is not None:
        api.invalidate(f"chk:{ep}:")


def checklist_block(ep: str, variant: str):
    """S17: the direction checklist (skill §17) as a compact pass / fail list."""
    try:
        d = _checklist_data(ep, variant)
    except api.ApiError:
        return
    rep = d.get("report") or {}
    groups = rep.get("checklist") or []
    with st.container(key=f"rs_chk_{ep}"):
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            st.html('<div class="vchk-h">Quality tips (optional)'
                    + (' <span class="vchk-old">from an older video</span>' if d.get("state") == "stale" else "")
                    + "</div>")
            if st.button("Check again", key=f"chk_run_{ep}_{variant}", icon=":material/refresh:", type="tertiary",
                         help="Run the automatic check on this video again (takes a few seconds)"):
                with st.spinner(""):
                    _run_checklist(ep, variant)
                st.rerun(scope="app")
        if groups:
            items = [g for g in groups if g["id"] != "watched"]
            bad = [g for g in items if g.get("status") in ("fail", "warn")]
            flow.muted(("Your video is ready to post either way. An automatic check found "
                        f"{len(bad)} thing{'s' if len(bad) != 1 else ''} that could look better: tips for this reel "
                        "(change the story or ask the AI for a better pack) or for the next one." if bad else
                        "Your video is ready to post. The automatic check found nothing to improve."))
            if bad:
                st.html('<div class="vchk-tips">' + "".join(
                    f'<div class="vchk-t"><i>!</i>'
                    f'<b>{flow.esc(chk_plain(g)[0])}</b><span>{flow.esc(chk_plain(g)[1])}</span></div>'
                    for g in bad) + "</div>")
            ok = [g for g in items if g not in bad]
            if ok:
                st.html('<div class="vchk">' + "".join(
                    f'<div class="vchk-i s-{flow.esc(g["status"])}" title="{flow.esc(g.get("title", ""))}">'
                    f'<i>{CHK_MARK.get(g["status"], "·")}</i>{flow.esc(chk_plain(g)[0])}</div>'
                    for g in ok) + "</div>")
            if d.get("variant"):
                st.session_state[f"chk_watched_{ep}_{variant}"] = bool(rep.get("watched"))
                st.checkbox("I watched it start to end with sound", key=f"chk_watched_{ep}_{variant}",
                            on_change=_set_watched, args=(ep, variant),
                            help="The last check only you can do. Tick it after watching.")


def player(P: dict, ep: str, rd: dict, s: str, ap: dict):
    vids = rd.get("videos") or {}
    have = [k for k in ("uncensored", "clean") if exists(vids.get(k))]
    left, right = st.columns([1, 1.05], gap="large", vertical_alignment="top")
    with right:
        with st.container(key="rs_vside"):
            choice = "uncensored"
            if len(have) > 1:
                lab = st.segmented_control("Version", list(VARIANTS), default="Uncensored", key=f"vid_variant_{ep}",
                                           label_visibility="collapsed", required=True,
                                           help="Uncensored: every word as recorded. Beeped: the words you "
                                                "picked in Beep out words are covered by a beep.")
                choice = VARIANTS.get(lab or "Uncensored", "uncensored")
            elif have:
                choice = have[0]
            meta = vids.get(choice) if isinstance(vids.get(choice), dict) else {}
            bust = meta.get("mtime") or meta.get("sha") or ""
            if s == "running":
                p = rd.get("progress")
                flow.bar(p if isinstance(p, (int, float)) else 0.05,
                         flow.humanize(P, rd.get("message")) or "Making the video",
                         f"{int(p * 100)}%" if isinstance(p, (int, float)) else "")
            elif s == "stale":
                ch = rd.get("changed") or []
                flow.warn_line(f"Out of date · {len(ch)} line{'s' if len(ch) != 1 else ''} changed" if ch
                               else "Out of date")
            elif s == "error":
                flow.err(str(rd.get("error") or rd.get("message") or "Render failed"))
            voices_ok = flow.state_of(P, "cast") == "done"
            remake = s in ("stale", "ready") and not (ap.get("on") and ap.get("render", True)) and voices_ok
            if s in ("stale", "ready") and not voices_ok:
                flow.warn_line("To update the video, lock the voices again: step 2, Lock all voices")
            if remake:
                flow.action_button("Update video" if have else "Make video", "vid_make", "POST",
                                   f"/api/episodes/{ep}/pipeline/run", json={"stage": "render"}, type="primary",
                                   icon=":material/movie:", width="stretch",
                                   help="Make the video again with the latest voices, sounds and beeps")
            if choice in have:
                st.link_button(download_label(choice, have),
                               api.media_url(f"/api/episodes/{ep}/video/{choice}?download=true", bust),
                               help="Save this version of the video to Downloads, ready to post",
                               type="secondary" if remake or s == "error" else "primary",
                               icon=":material/download:", width="stretch")
            if s == "error":
                flow.action_button("Try again", "vid_retry", "POST", f"/api/episodes/{ep}/pipeline/retry",
                                   json={"stage": "render"}, type="primary", icon=":material/refresh:")
            if s == "paused":
                flow.action_button("Resume", "vid_resume", "POST", f"/api/episodes/{ep}/pipeline/resume",
                                   json={"stage": "render"}, type="primary", icon=":material/play_arrow:")
            beep_popover(P, ep)
            stats = []
            d = _dur(rd.get("duration") or meta.get("duration"))
            if d:
                stats.append(("Length", d))
            if meta.get("size"):
                stats.append(("Size", f"{meta['size'] / 1e6:.1f} MB"))
            nb = beep_count(P, ep)
            if nb is not None:
                stats.append(("Beeps", f"{nb} word{'s' if nb != 1 else ''}"))
            if meta.get("mtime"):
                stats.append(("Made", _ago(meta["mtime"])))
            if stats:
                st.html('<div class="vstats">' + "".join(f"<span>{flow.esc(a)}</span><b>{flow.esc(b)}</b>"
                                                         for a, b in stats) + "</div>")
            if choice in have and s != "running":
                from .dialogs_sound import video_cues
                video_cues(ep, choice, bust)
                checklist_block(ep, choice)
    with left:
        with st.container(key="rs_phone"):
            if choice in have:
                st.video(api.media_url(f"/api/episodes/{ep}/video/{choice}", bust))
            else:
                st.html('<div class="rs-noprev">No video yet: it appears here when it is made</div>')


def render(P: dict, ep, state: str, nxt, prev):
    poll = flow.polls(P, "render")

    @st.fragment(run_every=1.5 if poll else None)
    def _card():
        P1, again = flow.live(P, ep, "render")
        if again:
            flow.maybe_full_rerun(P1)
        s = flow.state_of(P1, "render")
        n1 = flow.next_section(P1)
        prev1 = flow.state_of(P1, "process")
        flow.arrow(prev1, s, n1 == "render")
        rd = flow.sec(P1, "render")
        if s == "locked":
            flow.locked_row("render", P=P1)
            return
        ap = P1.get("autopilot") or {}
        vids = rd.get("videos") or {}
        with flow.card("render", s, n1):
            if s == "running":
                sub = "Making the video"
            elif s == "waiting":
                sub = "Starts in a moment"
            elif s == "paused":
                sub = "Paused"
            elif s == "ready":
                sub = "Ready to make"
            else:
                sub = summary(rd)
            row = flow.head("render", s, sub, n1)
            with row:
                if s in ("running", "waiting"):
                    flow.action_button("Stop", "vid_stop", "POST", f"/api/episodes/{ep}/pipeline/stop",
                                       json={"stage": "render"}, ok="Stopped", type="tertiary",
                                       icon=":material/stop_circle:", help="Stop making the video")
                with st.popover("Options", icon=":material/settings:", type="tertiary",
                                help="Make the video by itself, or make it again"):
                    st.session_state["auto_render"] = bool(ap.get("render", ap.get("on")))
                    st.toggle("Make the video by itself", key="auto_render", on_change=_set_auto, args=(ep,),
                              disabled=not ap.get("on"),
                              help="Part of Autopilot (top right): turn Autopilot on first" if not ap.get("on") else
                              "Off: the video waits for you to press Make video")
                    flow.action_button("Make video again", "vid_again", "POST", f"/api/episodes/{ep}/pipeline/run",
                                       json={"stage": "render", "force": True}, icon=":material/replay:",
                                       help="Render again even if nothing changed (the old video is replaced)")
            if s in ("stale", "ready") and flow.state_of(P1, "cast") != "done":
                flow.hint("render", "A voice is unlocked, so the video cannot be made again yet. The last video is "
                                    "still here to watch and download. Press Lock all voices in step 2 to update it.")
            else:
                flow.hint("render", flow.step_hint("render", s, bool(ap.get("on") and ap.get("render", True))))
            if any(exists(vids.get(k)) for k in ("uncensored", "clean")) or s in ("done", "stale"):
                player(P1, ep, rd, s, ap)
            else:
                if s == "running":
                    p = rd.get("progress")
                    flow.bar(p if isinstance(p, (int, float)) else 0.05,
                         flow.humanize(P, rd.get("message")) or "Making the video",
                             f"{int(p * 100)}%" if isinstance(p, (int, float)) else "")
                elif s == "error":
                    flow.err(str(rd.get("error") or rd.get("message") or "Render failed"))
                    flow.action_button("Try again", "vid_retry", "POST", f"/api/episodes/{ep}/pipeline/retry",
                                       json={"stage": "render"}, type="primary", icon=":material/refresh:")
                elif s == "paused":
                    flow.action_button("Resume", "vid_resume", "POST", f"/api/episodes/{ep}/pipeline/resume",
                                       json={"stage": "render"}, type="primary", icon=":material/play_arrow:")
                elif s in ("ready", "stale"):
                    with st.container(horizontal=True, gap="small"):
                        flow.action_button("Make video", "vid_make", "POST", f"/api/episodes/{ep}/pipeline/run",
                                           json={"stage": "render"}, type="primary", icon=":material/movie:")
                        beep_popover(P1, ep)
            flow.flash_errors()
    _card()
