import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import streamlit as st  # noqa: E402

from common import get, job_panel, media_url, need_episode, page, post, started  # noqa: E402

ep = page("5. Convert", "Seed-VC turns your recordings into each character's voice, keeping your timing and emotion. "
          "Lines that did not change since the last conversion are skipped.", ":material/record_voice_over:")
need_episode(ep)

rec = get(f"/api/episodes/{ep}/recordings")
if rec is None:
    st.stop()
lines = rec["lines"]
recorded = [l["id"] for l in lines if l["raw"]]
no_voice = sorted({l["speaker"] for l in lines if not l["voice"]})
if no_voice:
    st.error("These characters have no voice yet (Characters page): " + ", ".join(no_voice))
if rec["missing"]:
    st.warning("Not recorded yet (will be skipped): " + ", ".join(rec["missing"]))

st.markdown(f"**{len(rec['not_converted'])}** line(s) need converting.")
c1, c2, c3 = st.columns([3, 1, 1])
sel = c1.multiselect("Lines (empty = all recorded lines)", recorded, key=f"conv_sel_{ep}")
force = c2.toggle("Redo even if unchanged", key="conv_force")
steps = c3.select_slider("Quality", options=[10, 20, 30, 50], value=30,
                         help="Diffusion steps. Higher = slower, sometimes cleaner.")
plan = post(f"/api/episodes/{ep}/convert/plan", json={"lines": sel or None, "force": force,
                                                      "diffusion_steps": steps}, quiet=True)
if plan:
    st.caption(f"Will convert: {', '.join(plan['todo']) or 'nothing'}"
               + (f" | up to date: {len(plan['skipped'])}" if plan["skipped"] else ""))
if st.button("Convert", type="primary", icon=":material/play_arrow:", disabled=not plan or not plan["todo"]):
    started(post(f"/api/episodes/{ep}/convert", json={"lines": sel or None, "force": force,
                                                      "diffusion_steps": steps}), "Conversion")

st.subheader("Progress")
job_panel(kind="convert", episode=ep, key="convert")

st.subheader("Compare")
for l in lines:
    if not l["raw"]:
        continue
    with st.container(border=True):
        c1, c2, c3, c4 = st.columns([2, 3, 3, 1])
        c1.markdown(f"`{l['id']}`\n\n{l['dialogue'][:80]}")
        c2.caption("Your recording")
        c2.audio(media_url(f"/api/episodes/{ep}/audio/raw/{l['id']}", l.get("raw_mtime")))
        c3.caption("Converted" + ("" if l["converted_up_to_date"] else " (out of date)" if l["converted"] else ""))
        if l["converted"]:
            c3.audio(media_url(f"/api/episodes/{ep}/audio/converted/{l['id']}", l.get("raw_mtime")))
        else:
            c3.caption("not converted yet")
        if c4.button("Redo", key=f"redo_{l['id']}", help="Convert this line again"):
            started(post(f"/api/episodes/{ep}/convert", json={"lines": [l["id"]], "force": True,
                                                              "diffusion_steps": steps}), "Conversion")
