import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import streamlit as st  # noqa: E402

from common import get, media_url, need_episode, page, put  # noqa: E402

ep = page("8. Beep", "Mark words or time ranges to beep. The clean version is beeped; the uncensored version is not.",
          ":material/volume_off:")
need_episode(ep)

rec = get(f"/api/episodes/{ep}/recordings")
if rec is None:
    st.stop()
lines = rec["lines"]
if not lines:
    st.info("This episode has no spoken lines yet.")
    st.stop()
marked = {s["id"] for s in (get(f"/api/episodes/{ep}", quiet=True) or {}).get("episode", {}).get("shots", [])
          if s.get("beep")}
lid = st.selectbox("Line", [l["id"] for l in lines],
                   format_func=lambda i: f"{i}{' (beeps marked)' if i in marked else ''}: "
                                         + next(l["dialogue"] for l in lines if l["id"] == i)[:70])
b = get(f"/api/episodes/{ep}/beep/{lid}")
if b is None:
    st.stop()
st.markdown(f"### {b['dialogue']}")
if b["audio"]:
    st.audio(media_url(f"/api/episodes/{ep}/audio/{b['audio']}/{lid}"))

words = b["words"]
existing_words = {m["word"].lower() for m in b["beep"] if "word" in m}
existing_ranges = [{"start": m["start"], "end": m["end"]} for m in b["beep"] if "start" in m]

st.markdown("#### Words to beep")
labels = [f"{w['index']}:{w['word']}" for w in words]
default = [lab for lab, w in zip(labels, words) if w["clean"].lower() in existing_words]
picked = st.pills("Click the words to beep", labels, selection_mode="multi", default=default,
                  format_func=lambda x: x.split(":", 1)[1], key=f"pills_{ep}_{lid}")
st.caption("Approximate timings (" + ("from the audio" if b["estimated_from_audio"] else "guessed, no audio yet")
           + "), seconds from the first spoken sound:")
st.dataframe([{"word": w["word"], "start": w["start"], "end": w["end"]} for w in words], hide_index=True,
             height=min(35 * len(words) + 40, 300))

st.markdown("#### Extra time ranges (seconds)")
ranges = st.data_editor(existing_ranges or [], num_rows="dynamic", key=f"ranges_{ep}_{lid}",
                        column_config={"start": st.column_config.NumberColumn("start", min_value=0.0, step=0.05),
                                       "end": st.column_config.NumberColumn("end", min_value=0.0, step=0.05)})
if st.button("Save beeps", type="primary", icon=":material/save:"):
    marks = []
    for lab in picked or []:
        w = words[int(lab.split(":", 1)[0])]
        if w["clean"] and {"word": w["clean"]} not in marks:
            marks.append({"word": w["clean"]})
    for r in ranges or []:
        if r.get("start") is not None and r.get("end") is not None:
            marks.append({"start": float(r["start"]), "end": float(r["end"])})
    res = put(f"/api/episodes/{ep}/beep/{lid}", json={"beep": marks})
    if res is not None:
        st.success(f"Saved {len(res['beep'])} beep mark(s). Render the clean version on the Render page.")
