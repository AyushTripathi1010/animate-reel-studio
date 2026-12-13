import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import streamlit as st  # noqa: E402

from common import get, job_panel, page, post  # noqa: E402

page("1. Setup", "What is installed. Click a Fix button for anything that is missing; it runs in the background.",
     ":material/build:")

status = get("/api/setup/status")
if status is None:
    st.stop()
steps = get("/api/setup/steps", quiet=True) or {}

GROUPS = [("tools", "Tools"), ("environments", "Python environments"), ("models", "AI models"),
          ("engine", "Render engine"), ("voices", "Character voices")]
fixes_shown = set()
for g, title in GROUPS:
    rows = [i for i in status["items"] if i["group"] == g]
    if not rows:
        continue
    st.subheader(title)
    for it in rows:
        c1, c2, c3 = st.columns([3, 4, 2])
        c1.markdown((":green[:material/check_circle:] " if it["ok"] else ":red[:material/cancel:] ") + it["label"])
        c2.caption(it["detail"] or ("ready" if it["ok"] else "missing"))
        if not it["ok"] and it.get("fix") and it["fix"] not in fixes_shown:
            fixes_shown.add(it["fix"])
            if c3.button("Fix", key=f"fix_{it['fix']}", help=steps.get(it["fix"], "")):
                if post(f"/api/setup/fix/{it['fix']}"):
                    st.toast(f"Started: {steps.get(it['fix'], it['fix'])}")
        elif g == "voices" and not it["ok"]:
            c3.caption("Make it on the Characters page")

if status["ready"]:
    st.success("All tools and models are ready.")
else:
    st.info("Model downloads are large (Svara about 6.6 GB). Keep the Mac plugged in and online.")

st.subheader("Setup jobs")
job_panel(kind="setup", key="setup", limit=3)
