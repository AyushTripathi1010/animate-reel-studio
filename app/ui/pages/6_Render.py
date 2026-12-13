import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import streamlit as st  # noqa: E402

from common import get, job_panel, media_url, need_episode, page, post, started  # noqa: E402

ep = page("6. Render", "Make the video. Mouth movement and shot lengths follow the audio, so convert first.",
          ":material/videocam:")
need_episode(ep)

info = get(f"/api/episodes/{ep}")
rec = get(f"/api/episodes/{ep}/recordings", quiet=True) or {"lines": []}
if info is None:
    st.stop()
if info["errors"]:
    st.error("Fix these on the Episodes page first:\n" + "\n".join(f"- {e}" for e in info["errors"]))
has_beep = any(s.get("beep") for s in info["episode"].get("shots") or [])

c1, c2 = st.columns(2)
audio = c1.radio("Audio", ["converted", "raw"], horizontal=True,
                 format_func=lambda a: "Converted character voices" if a == "converted" else "My raw recordings",
                 help="Raw is handy for a quick timing check before converting.")
missing = [l["id"] for l in rec["lines"] if not l["converted" if audio == "converted" else "raw"]]
if missing:
    c1.warning(f"Missing {audio} audio: {', '.join(missing)}")
unc = c2.checkbox("Uncensored version", value=True)
clean = c2.checkbox("Clean version (beeped)", value=has_beep)
if not has_beep:
    c2.caption("No beeps marked yet (Beep page). The clean version would be identical.")
variants = [v for v, on in (("uncensored", unc), ("clean", clean)) if on]
if st.button("Render video", type="primary", icon=":material/movie:", disabled=not variants or bool(missing)):
    started(post(f"/api/episodes/{ep}/render", json={"variants": variants, "audio": audio}), "Render")

st.subheader("Progress")
job_panel(kind="render", episode=ep, key="render")

vids = get(f"/api/episodes/{ep}/videos", quiet=True) or {}
if vids:
    st.subheader("Videos")
    cols = st.columns(len(vids))
    for col, (variant, v) in zip(cols, vids.items()):
        with col:
            st.markdown(f"**{variant.title()}** ({v['size'] / 1e6:.1f} MB)")
            st.video(media_url(f"/api/episodes/{ep}/video/{variant}", v["mtime"]))
            st.link_button("Download MP4", media_url(f"/api/episodes/{ep}/video/{variant}") + "?download=true",
                           icon=":material/download:")
