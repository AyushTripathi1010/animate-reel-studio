"""Reel Studio UI entry. Start with ./run.sh (it also starts the API)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import streamlit as st  # noqa: E402

from common import get, page  # noqa: E402

ep = page("Reel Studio", "Make animated story reels on your Mac. Follow the steps in the menu on the left.")

st.markdown("""
**How it works**

1. **Setup** - check that tools, models and voices are ready (one click fixes).
2. **Characters** - give every character a permanent voice (Svara or your own reference WAV), then lock it.
3. **Episodes** - create an episode or import an episode pack, edit the lines and shots.
4. **Record** - act out every line yourself in the browser or upload files.
5. **Convert** - your recordings become the characters' voices (keeps your timing and emotion).
6. **Render** - make the video (clean and/or uncensored), preview and download it.
7. **Publish kit** - caption and hashtags ready to copy. Nothing is posted automatically.
8. **Beep** - mark words or time ranges to beep in the clean version.
""")

status = get("/api/setup/status", quiet=True)
if status is None:
    st.error("The API is not running. Start the app with run.sh.")
elif status["ready"]:
    st.success("Everything is installed.", icon=":material/check_circle:")
else:
    missing = [i["label"] for i in status["items"] if not i["ok"] and i["group"] != "voices"]
    st.warning("Not ready yet: " + ", ".join(missing) + ". Open **Setup** to fix.")
if ep:
    st.info(f"Current episode: **{ep}** (change it in the sidebar).")
