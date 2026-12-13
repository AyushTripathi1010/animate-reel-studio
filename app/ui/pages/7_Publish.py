import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import streamlit as st  # noqa: E402

from common import delete, get, need_episode, page, put  # noqa: E402

ep = page("7. Publish kit", "Caption and hashtags for Instagram. Copy them and post yourself; nothing is posted "
          "automatically.", ":material/campaign:")
need_episode(ep)

kit = get(f"/api/episodes/{ep}/publish")
if kit is None:
    st.stop()
if not kit.get("saved"):
    st.caption("Suggested from the genre. Edit and save.")
ver = st.session_state.setdefault("_pub_ver", 0)
caption = st.text_area("Caption", kit["caption"], height=180, key=f"cap_{ep}_{ver}")
tags = st.text_area("Hashtags", kit["hashtags"], height=80, key=f"tags_{ep}_{ver}")
c1, c2 = st.columns(2)
if c1.button("Save", type="primary", icon=":material/save:"):
    if put(f"/api/episodes/{ep}/publish", json={"caption": caption, "hashtags": tags}):
        st.success("Saved")
if c2.button("Reset to suggestion", icon=":material/undo:"):
    delete(f"/api/episodes/{ep}/publish")
    st.session_state["_pub_ver"] = ver + 1
    st.rerun()

full = f"{caption.strip()}\n\n{tags.strip()}"
st.markdown("#### Ready to paste")
st.code(full, language=None, wrap_lines=True)
st.caption("Use the copy icon at the top-right of the box above, then paste into Instagram.")
st.caption(f"{len(caption)} / 2200 characters, {len([w for w in tags.split() if w.startswith('#')])} hashtags "
           "(Instagram allows up to 30).")
