import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import streamlit as st  # noqa: E402
import yaml  # noqa: E402

from common import call, delete, get, job_panel, media_url, options, page, post, put, started  # noqa: E402

page("2. Characters", "Create characters, give each a permanent voice, preview their look. Lock a voice once you "
     "like it so it never changes by accident.", ":material/groups:")

chars = get("/api/characters")
if chars is None:
    st.stop()
ids = [c["id"] for c in chars]

left, right = st.columns([1, 3])
with left:
    st.markdown("**Characters**")
    if ids:
        cur = st.session_state.get("char_sel")
        cur = cur if cur in ids else ids[0]
        sel = st.radio("Character", ids, index=ids.index(cur), label_visibility="collapsed",
                       format_func=lambda i: next((f"{c.get('name') or i}" + (" (locked)" if c["voice"].get("locked")
                                                   else "" if c["voice"].get("exists") else " (no voice)"))
                                                  for c in chars if c["id"] == i))
        st.session_state["char_sel"] = sel
    else:
        sel = None
        st.caption("No characters yet.")

    with st.popover("New character", icon=":material/person_add:"):
        opts = options()
        with st.form("new_char"):
            nid = st.text_input("Short id (lowercase, e.g. meera)")
            nname = st.text_input("Display name")
            kinds = opts.get("kinds") or ["human"]
            nkind = st.selectbox("Kind", kinds)
            if st.form_submit_button("Create"):
                res = post("/api/characters", json={"id": nid.strip().lower(), "name": nname or nid, "kind": nkind})
                if res:
                    st.session_state["char_sel"] = res["id"]
                    st.rerun()

if not sel:
    st.stop()
c = next(x for x in chars if x["id"] == sel)
voice = c["voice"]

with right:
    st.subheader(c.get("name") or sel)
    if c.get("error"):
        st.error(c["error"])
    tab_voice, tab_look = st.tabs(["Voice", "Look"])

    with tab_voice:
        if voice.get("exists"):
            st.audio(media_url(f"/api/characters/{sel}/voice.wav", voice.get("mtime")))
            src = voice.get("source") or "unknown"
            st.caption(f"Source: {src}" + (f" - {voice.get('speaker')}" if voice.get("speaker") else "")
                       + (" - permission confirmed" if voice.get("permission_confirmed") else ""))
        else:
            st.warning("No voice yet. Generate one with Svara or upload your own reference recording.")

        locked = bool(voice.get("locked"))
        new_lock = st.toggle("Lock this voice (prevents regenerating or replacing it)", value=locked,
                             disabled=not voice.get("exists"), key=f"lock_{sel}")
        if new_lock != locked:
            post(f"/api/characters/{sel}/voice/lock", json={"locked": new_lock})
            st.rerun()

        if locked:
            st.info("Voice is locked. Unlock it above to make changes.")
        else:
            sp = get("/api/speakers", quiet=True) or {"speakers": [], "default_text": {}}
            st.markdown("##### Generate with Svara (about 1 minute)")
            with st.form(f"gen_{sel}"):
                speakers = sp["speakers"]
                cdata = c.get("data") or {}
                cv = cdata.get("voice") if isinstance(cdata.get("voice"), dict) else {}
                default_sp = voice.get("speaker") or cv.get("speaker") or cv.get("svara_speaker")
                idx = speakers.index(default_sp) if default_sp in speakers else 0
                speaker = st.selectbox("Svara speaker", speakers, index=idx)
                lang = "english" if speaker.startswith("English") else "hindi"
                text = st.text_area("Sample text it speaks (10-15 seconds is ideal)",
                                    value=voice.get("text") or sp["default_text"].get(lang, ""), height=90)
                seed = st.number_input("Seed (change it to get a different take)", value=int(voice.get("seed") or 0),
                                       step=1)
                if st.form_submit_button("Generate voice" if not voice.get("exists") else "Regenerate voice",
                                         type="primary"):
                    started(post(f"/api/characters/{sel}/voice/generate",
                                 json={"speaker": speaker, "text": text, "seed": int(seed)}), "Voice generation")
            st.markdown("##### Or upload your own reference recording")
            with st.form(f"up_{sel}", clear_on_submit=True):
                f = st.file_uploader("WAV, M4A or MP3, 5 to 20 seconds of clean speech", type=["wav", "m4a", "mp3"])
                perm = st.checkbox("I own this voice or have permission from the speaker to use it")
                if st.form_submit_button("Use this recording"):
                    if not f:
                        st.error("Choose a file first")
                    elif not perm:
                        st.error("Please confirm you have permission to use this voice.")
                    else:
                        r = post(f"/api/characters/{sel}/voice/upload", files={"file": (f.name, f.getvalue())},
                                 data={"permission": "true"})
                        if r:
                            st.success("Voice saved")
                            st.rerun()
        st.markdown("##### Voice jobs")
        job_panel(kind="voice", key=f"voice_{sel}", limit=2)

    with tab_look:
        moods = options().get("moods") or ["idle"]
        mood = st.selectbox("Mood for preview", moods, key=f"mood_{sel}")
        data = dict(c.get("data") or {"id": sel})
        text = st.text_area("Character definition (YAML). See EPISODE_FORMAT.md for the allowed values.",
                            value=yaml.safe_dump(data, allow_unicode=True, sort_keys=False), height=320,
                            key=f"yaml_{sel}")
        b1, b2, b3 = st.columns(3)
        try:
            edited = yaml.safe_load(text) or {}
            yaml_ok = isinstance(edited, dict)
        except yaml.YAMLError as e:
            yaml_ok = False
            st.error(f"YAML error: {e}")
        if b1.button("Preview", disabled=not yaml_ok, key=f"prev_{sel}"):
            png = call("POST", f"/api/characters/preview.png?mood={mood}", json={**edited, "id": sel})
            if isinstance(png, bytes):
                st.image(png, width=320)
        if b2.button("Save look", type="primary", disabled=not yaml_ok, key=f"save_{sel}"):
            if put(f"/api/characters/{sel}", json=edited):
                st.success("Saved")
        if b3.button("Delete character", key=f"del_{sel}"):
            if delete(f"/api/characters/{sel}"):
                st.session_state.pop("char_sel", None)
                st.rerun()
        if not st.session_state.get(f"prev_{sel}"):
            png = get(f"/api/characters/{sel}/preview.png?mood={mood}", quiet=True)
            if isinstance(png, bytes):
                st.image(png, width=320, caption="Saved look")
