"""Card 2: Cast & voices. One row per cast member (speakers, in shots, added): voice picker, Voice options,
Lock voice; then Add character and Lock all voices."""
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


def speakers(chars: list[dict]) -> list[dict]:
    return [c for c in chars if c.get("speaks", True)]


def summary(chars: list[dict], cast: dict | None = None) -> str:
    if cast and cast.get("summary"):
        return str(cast["summary"])
    sp = speakers(chars)
    names = ", ".join(c.get("name") or c["id"] for c in sp)
    locked = sum(1 for c in sp if c.get("locked"))
    if sp and locked == len(sp):
        return f"{locked} voices locked · {names}"
    return names


def lock_all(ep: str):
    """Lock every speaker voice of the reel, then turn Autopilot on."""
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


def missing_style_tip(style: str, locked: bool) -> str:
    """What a 'no loud' / 'no whisper' pill means and the real way to add that voice (a locked row has no Voice
    options button, so it says Unlock voice first)."""
    how = ("Generate (or Upload) with style loud" if style == "loud" else
           "Whisper from normal (or Generate / Upload with style whisper)")
    pre = "press Unlock voice, then Voice options > " if locked else "Voice options > "
    return (f"This reel has {style} lines but no {style} voice yet, so the normal voice says them (fine to keep). "
            f"To add one: {pre}{how}.")


def missing_styles(c: dict) -> list[str]:
    have = styles_of(c)
    return [x for x in needed_styles(c) if x != "normal" and not have.get(x)] if c.get("has_voice") else []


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
            spans.append(f'<span class="miss" title="{flow.esc(missing_style_tip(s, bool(c.get("locked"))))}">'
                         f'no {s}</span>')
    return f'<div class="vs">{"".join(spans)}</div>'


def source_chip(c: dict) -> str:
    src = c.get("source") or "speaks"
    if src == "speaks" or c.get("speaks"):
        n = c.get("lines")
        return f"speaks {n}" if n else "speaks"
    return {"in_shots": "in shots", "added": "added"}.get(src, str(src))


# ------------------------------------------------------------------ the voice picker on a row
BROWSE = "__browse"
NONE = "__none"


def voice_options(c: dict, lib: dict) -> tuple[list[str], dict[str, str]]:
    """[current, My voices..., Browse library]; labels say who already has a voice ("used by X")."""
    cid = c["id"]
    v = c.get("voice") or {}
    voices = {x["id"]: x for x in lib.get("voices") or [] if isinstance(x, dict) and x.get("id")}
    status = ((lib.get("status") or {}).get(cid) or {})
    cur = v.get("library_id") if v.get("library_id") in voices else None
    from .dialogs import voice_label
    opts, labels = [], {}
    if cur:
        opts.append(cur)
        labels[cur] = voices[cur].get("name") or cur
    else:
        opts.append(NONE)
        labels[NONE] = (v.get("name") or "Own voice") if c.get("has_voice") else "No voice"
    for lid in lib.get("my_voices") or []:
        if lid in voices and lid != cur:
            opts.append(lid)
            labels[lid] = voice_label(voices[lid], status.get(lid))
    opts.append(BROWSE)
    labels[BROWSE] = "Browse library"
    return opts, labels


def _pick(ep: str, c: dict, opts: list[str]):
    """on_change of a row's voice selectbox: block taken voices without an API call, dry-run the rest, ask
    before re-converting other reels, else apply."""
    cid = c["id"]
    key = f"cast_v_{cid}"
    lid = st.session_state.get(key)
    st.session_state[key] = opts[0]          # the row shows the real voice until the change lands
    st.session_state["_cast_rerun"] = True   # a callback cannot rerun the page; the card does it after
    if lid in (None, opts[0], NONE):
        return
    if lid == BROWSE:
        dialogs.open_dialog("voice", ep=ep, cid=cid)
        return
    from .dialogs import invalidate_voices, library_for
    stt = ((library_for([cid]).get("status") or {}).get(cid) or {}).get(lid) or {}
    if stt.get("blocked_by"):
        b = stt["blocked_by"][0]
        st.session_state.setdefault("_flash_err", []).append(f"Already {b['name']}'s voice ({b['reel_title']})")
        return
    chk = flow.act("POST", f"/api/characters/{cid}/voice/from-library",
                   json={"library_id": lid, "episode": ep, "dry_run": True})
    if not chk:
        return
    if not chk.get("ok"):
        st.session_state.setdefault("_flash_err", []).append(chk.get("message") or "Pick another voice")
        return
    if chk.get("affected"):
        dialogs.open_dialog("voice_confirm", ep=ep, cid=cid, lid=lid, affected=chk["affected"])
        return
    if flow.act("POST", f"/api/characters/{cid}/voice/from-library", json={"library_id": lid, "episode": ep},
                ok="Voice changed") is not None:
        invalidate_voices()


def _lock(cid: str):
    st.session_state["_cast_rerun"] = True
    if flow.act("POST", f"/api/characters/{cid}/voice/lock", json={"locked": True}, ok="Locked for all reels"):
        from .dialogs import invalidate_voices
        invalidate_voices()


def _remove(ep: str, cid: str):
    st.session_state["_cast_rerun"] = True
    flow.act("PUT", f"/api/reels/{ep}/extras", json={"remove": [cid]})
    api.invalidate(f"reel:{ep}")


def row(ep: str, c: dict, i: int, jobs: dict, P: dict, lib: dict):
    cid = c["id"]
    name = c.get("name") or cid
    status, label = status_of(c, jobs.get(cid))
    play = ""
    if c.get("has_voice"):
        play = flow.play_button(api.media_url(f"/api/characters/{cid}/voice.wav?style=normal",
                                              c.get("mtime") or P.get("rev") or ""), f"Play {name}")
    marks = style_marks(c)
    role = flow.esc(c.get("role") or "")
    from .dialogs_cast import chips
    with st.container(key=f"tile__{cid}__{status}", gap=None):
        with st.container(horizontal=True, vertical_alignment="center", gap="small"):
            st.html(f'<div class="vt">{avatar_html(cid, name, str(c.get("look") or ""), i)}'
                    f'<div class="grow"><div class="nm">{flow.esc(name)}'
                    f'<span class="src">{flow.esc(source_chip(c))}</span></div>'
                    f'<div class="tags">{role}{chips(c.get("tags") or [])}</div>'
                    f'{marks.replace("vs", "vs in", 1)}</div>{marks}</div>')
            if c.get("source") == "added":
                st.button("", key=f"cast_rm_{cid}", icon=":material/close:", type="tertiary",
                          help="Remove from this reel", on_click=_remove, args=(ep, cid))
        with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"cast_ctl_{cid}"):
            if c.get("locked"):
                v = c.get("voice") or {}
                st.html(f'<div class="vname">{flow.esc(v.get("name") or "Own voice")}</div>', width="stretch")
                if play:
                    st.html(play, width="content")
                st.html(f'<div class="st {status}"><i></i>{flow.esc(label)}</div>', width="content")
                if st.button("Unlock voice", key=f"cast_unlock_{cid}", type="tertiary",
                             help="Change this voice again. Asks first: other reels may need their lines redone."):
                    dialogs.open_dialog("unlock_confirm", ep=ep, cid=cid)
                    st.rerun(scope="app")
            else:
                opts, labels = voice_options(c, lib)
                k = f"cast_v_{cid}"
                if st.session_state.get(k) not in opts:
                    st.session_state[k] = opts[0]
                st.selectbox(f"Voice for {name}", opts, key=k, format_func=lambda o: labels.get(o, o),
                             label_visibility="collapsed", on_change=_pick, args=(ep, c, opts),
                             disabled=status == "busy",
                             help="Pick a starred voice here, or Browse library for all of them")
                if play:
                    st.html(play, width="content")
                if status == "busy":
                    st.html(f'<div class="st busy"><i></i>{flow.esc(label)}</div>', width="content")
                if st.button("Voice options", key=f"vchange_{cid}", icon=":material/tune:", type="tertiary",
                             help="Browse, generate, upload or tweak this voice, make a whisper voice, pick the "
                                  "engine"):
                    dialogs.open_dialog("voice", ep=ep, cid=cid)
                    st.rerun(scope="app")  # the row lives in a fragment; dialogs open at the end of a full run
                if c.get("has_voice"):
                    st.button("Lock voice", key=f"cast_lock_{cid}", icon=":material/lock:",
                              on_click=_lock, args=(cid,), disabled=status == "busy",
                              help=f"Keep this voice for {name} in every reel")


def conflicts(chars: list[dict]) -> list[tuple[str, str]]:
    """[(kind, text)]: err for two speakers on one voice, warn for the rest."""
    names = {c["id"]: c.get("name") or c["id"] for c in chars}
    by = {c["id"]: c for c in chars}
    out, seen = [], set()
    for c in chars:
        k = c.get("conflict") or {}
        for d in k.get("with") or []:
            pair = tuple(sorted((c["id"], d)))
            if pair in seen:
                continue
            seen.add(pair)
            both = c.get("speaks") and (by.get(d) or {}).get("speaks")
            if k.get("kind") == "same_voice":
                out.append(("err" if both else "warn", f"{names[c['id']]} and {names.get(d, d)} share a voice"))
            else:
                out.append(("warn", f"{names[c['id']]}: same speaker as {names.get(d, d)}"))
    return out


def render(P: dict, ep, state: str, nxt, prev):
    cast = flow.sec(P, "cast")
    chars = [c for c in cast.get("chars") or [] if isinstance(c, dict) and c.get("id")]
    if state == "locked":
        flow.locked_row("cast", f"{len(chars)} characters" if chars else "", P=P)
        return
    if not flow.is_open("cast", state, nxt):
        flow.done_row("cast", summary(chars, cast), nxt)
        return
    busy0 = state == "running" or any(c.get("job") for c in chars) or bool(voice_jobs())

    @st.fragment(run_every=2.0 if busy0 else None)
    def _card():
        if st.session_state.pop("_cast_rerun", False) and not st.session_state.get("_flash_err"):
            api.invalidate("pipe:")
            st.rerun(scope="app")   # a pick / lock / remove changed the flow (or opened a dialog)
        js = voice_jobs()
        busy = bool(js) or any(c.get("job") for c in chars)
        if busy0 and not js and st.session_state.get("_cast_polled"):  # a voice finished: refresh everything
            st.session_state.pop("_cast_polled", None)
            api.invalidate()
            if not flow.record_active():  # a full rerun could remount the recorder and drop a take
                st.rerun(scope="app")
        st.session_state["_cast_polled"] = busy0
        from .dialogs import library_for
        lib = library_for([c["id"] for c in chars if not c.get("locked")]) if any(
            not c.get("locked") for c in chars) else {}
        with flow.card("cast", state, nxt):
            sp = speakers(chars)
            missing = [c for c in sp if not c.get("has_voice")]
            unlocked = [c for c in sp if c.get("has_voice") and not c.get("locked")]
            probs = conflicts(chars)
            shared = any(k == "err" for k, _ in probs)
            sub = (f"{len(missing)} need{'s' if len(missing) == 1 else ''} a voice" if missing else
                   "Shared voice" if shared else
                   f"{len(unlocked)} to lock" if unlocked else summary(chars, cast))
            row_ = flow.head("cast", "running" if busy and state != "done" else state, sub, nxt)
            with row_:
                flow.close_button("cast")
            flow.hint("cast", flow.step_hint("cast", state, False))
            if not chars:
                flow.muted("No characters yet: add one below, or write lines in step 1.")
            with st.container(key="rs_tiles", gap="small"):
                for j, c in enumerate(chars):
                    with flow.guard(c.get("name") or c["id"]):
                        row(ep, c, j, js, P, lib)
            for c in chars:
                for sty in missing_styles(c):
                    flow.muted(f"{c.get('name') or c['id']} · no {sty}: " + missing_style_tip(sty, bool(c.get("locked"))))
            for kind, text in probs:
                flow.err(text) if kind == "err" else flow.warn_line(text)
            with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                if st.button("Add character", key="cast_add", icon=":material/person_add:", type="tertiary",
                             help="Put another character from the library into this reel"):
                    dom = flow.sec(P, "episode").get("domain")
                    dialogs.open_dialog("roster", ep=ep, tag=dom)
                    st.rerun(scope="app")
                st.space("stretch")
                if unlocked or missing:   # the button stays visible (disabled) and says what is missing
                    why = (f"{', '.join(c.get('name') or c['id'] for c in missing)} still need"
                           f"{'s' if len(missing) == 1 else ''} a voice: pick one on "
                           f"{'its' if len(missing) == 1 else 'their'} row" if missing else
                           "Two speakers share one voice: pick another voice for one of them" if shared else
                           "Lock every voice of this reel and turn Autopilot on")
                    if missing or shared:
                        flow.muted(why)
                    if st.button("Lock all voices", type="primary", help=why,
                                 icon=":material/lock:", key="lock_all", disabled=bool(missing) or shared):
                        lock_all(ep)
                        st.rerun(scope="app")
            flow.flash_errors()
    _card()
