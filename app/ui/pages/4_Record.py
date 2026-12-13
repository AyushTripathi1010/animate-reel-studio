import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import streamlit as st  # noqa: E402

from common import delete, get, media_url, need_episode, page, post  # noqa: E402

ep = page("4. Record", "Act out every line. Record in the browser, or upload a file. Use headphones and a quiet "
          "room; speak 15-30 cm from the mic.", ":material/mic:")
need_episode(ep)

rec = get(f"/api/episodes/{ep}/recordings")
if rec is None:
    st.stop()
epdata = (get(f"/api/episodes/{ep}", quiet=True) or {}).get("episode", {})
preset = get(f"/api/presets/{epdata.get('genre')}", quiet=True) if epdata.get("genre") else None
shots = {s.get("id"): s for s in epdata.get("shots") or []}


def hint_for(shot: dict) -> str:
    """Voice-emotion hint from the genre preset, by the speaker's mood if the preset has a per-mood map."""
    if not isinstance(preset, dict):
        return ""
    voice = preset.get("voice") if isinstance(preset.get("voice"), dict) else {}
    h = preset.get("voice_hints") or preset.get("voice_emotion_hints") or voice.get("hints")
    if not h:
        return ""
    if isinstance(h, str):
        return h
    if isinstance(h, list):
        return " / ".join(map(str, h))
    if isinstance(h, dict):
        mood = next((c.get("mood") for c in shot.get("cast") or [] if c.get("who") == shot.get("speaker")), None)
        return str(h.get(mood) or h.get("default") or "")
    return ""


lines = rec["lines"]
done = sum(1 for l in lines if l["raw"])
st.progress(done / max(len(lines), 1), text=f"{done} of {len(lines)} lines recorded")
if rec["missing"]:
    st.warning("Missing: " + ", ".join(rec["missing"]))
elif lines:
    st.success("All lines recorded. Next: Convert.", icon=":material/check_circle:")
if rec["warnings"]:
    st.error("Check these takes: " + ", ".join(f"{k} ({', '.join(v)})" for k, v in rec["warnings"].items()))

with st.expander("Upload many lines at once (zip)"):
    st.caption("Zip of WAV / M4A / MP3 files named by line id, e.g. 01_bunty.wav (or just 01.wav).")
    with st.form("zip", clear_on_submit=True):
        z = st.file_uploader("Zip file", type=["zip"])
        if st.form_submit_button("Upload zip") and z:
            r = post(f"/api/episodes/{ep}/recordings-zip", files={"file": (z.name, z.getvalue())}, timeout=600)
            if r:
                st.success(f"Saved {len(r['saved'])} line(s)")
                if r["unmatched"]:
                    st.warning("Not matched to any line: " + ", ".join(r["unmatched"]))
                for k, v in r["errors"].items():
                    st.error(f"{k}: {v}")
                st.session_state["_zip_report"] = True

only_missing = st.toggle("Show only lines that still need a recording", value=False)
uploaded = st.session_state.setdefault("_uploaded", {})

for l in lines:
    if only_missing and l["raw"]:
        continue
    lid = l["id"]
    shot = shots.get(lid, {})
    with st.container(border=True):
        c1, c2 = st.columns([3, 2])
        with c1:
            st.markdown(f"`{lid}` **{l['speaker']}**")
            st.markdown(f"### {l['dialogue'] or '(no dialogue)'}")
            if l["direction"]:
                st.markdown(f"*Acting:* {l['direction']}")
            h = hint_for(shot)
            if h:
                st.caption(f"Genre voice hint: {h}")
        with c2:
            if l["raw"]:
                st.audio(media_url(f"/api/episodes/{ep}/audio/raw/{lid}", l.get("raw_mtime")))
                q = l.get("quality") or {}
                if q.get("warnings"):
                    for m in q.get("messages") or q["warnings"]:
                        st.error(m)
                else:
                    st.caption(f"{q.get('duration', 0):.1f} s, peak {q.get('peak', 0):.2f}")
                if st.button("Retake (delete this take)", key=f"del_{lid}", icon=":material/restart_alt:"):
                    delete(f"/api/episodes/{ep}/recordings/{lid}")
                    st.rerun()
            else:
                st.caption("Not recorded yet")
            audio = st.audio_input("Record", key=f"mic_{lid}_{l.get('raw_mtime')}")
            f = st.file_uploader("or upload", type=["wav", "m4a", "mp3"], key=f"file_{lid}",
                                 label_visibility="collapsed")
            for src, name in ((audio, "recording.wav"), (f, getattr(f, "name", "upload.wav"))):
                if src is None:
                    continue
                blob = src.getvalue()
                digest = hashlib.sha1(blob).hexdigest()
                if uploaded.get(lid) == digest:
                    continue
                r = post(f"/api/episodes/{ep}/recordings/{lid}", files={"file": (name, blob)})
                if r:
                    uploaded[lid] = digest
                    if r["warnings"]:
                        st.session_state["_last_warn"] = (lid, r["messages"])
                    st.rerun()

warn = st.session_state.pop("_last_warn", None)
if warn:
    st.toast(f"{warn[0]}: " + " ".join(warn[1]))
