from __future__ import annotations

from pathlib import Path

import streamlit as st
import yaml
from PIL import Image

HERE = Path(__file__).parent
REPO_ROOT = HERE.parent

# When deployed to HF, sync_assets.sh copies the needed subdirs into hf_space/assets.
# When running locally from the GitHub repo, the originals one level up are used.
ASSETS_LOCAL = HERE / "assets"
CHAR_DIR = ASSETS_LOCAL / "characters" if (ASSETS_LOCAL / "characters").exists() else REPO_ROOT / "characters"
PACK_DIR = ASSETS_LOCAL / "pack_kit" if (ASSETS_LOCAL / "pack_kit").exists() else REPO_ROOT / "pack_kit"
SAMPLES_DIR = ASSETS_LOCAL / "samples" if (ASSETS_LOCAL / "samples").exists() else REPO_ROOT / "samples"


st.set_page_config(page_title="Animate Reel Studio", page_icon="🎬", layout="wide")


@st.cache_data(show_spinner=False)
def list_characters() -> list[str]:
    return sorted(p.stem for p in CHAR_DIR.glob("*.yaml"))


@st.cache_data(show_spinner=False)
def load_character_yaml(cid: str) -> dict:
    with (CHAR_DIR / f"{cid}.yaml").open() as f:
        return yaml.safe_load(f) or {}


@st.cache_data(show_spinner=False)
def load_pack_md(cid: str) -> str | None:
    p = PACK_DIR / "characters" / f"{cid}.md"
    return p.read_text() if p.exists() else None


@st.cache_data(show_spinner=False)
def list_samples() -> list[Path]:
    paths = sorted((SAMPLES_DIR / "v2").glob("*.yaml")) if (SAMPLES_DIR / "v2").exists() else []
    return paths + sorted(SAMPLES_DIR.glob("*_sample.yaml"))


def character_sheet(cid: str) -> Path | None:
    for base in (CHAR_DIR / "sheets", REPO_ROOT / "characters" / "sheets"):
        p = base / f"{cid}.png"
        if p.exists():
            return p
    return None


# ---------- UI ----------

st.sidebar.title("🎬 Reel Studio")
page = st.sidebar.radio("Page", ["Cast", "Sample episodes", "About"], label_visibility="collapsed")

if page == "Cast":
    st.title("Permanent cast")
    st.caption("These are the recurring characters the engine can stage. Each has a canonical look, voice, and personality.")

    cast = list_characters()
    if not cast:
        st.error(f"No character YAMLs found. Looked in: `{CHAR_DIR}`")
        st.stop()

    picked = st.selectbox("Character", cast, format_func=str.title)
    data = load_character_yaml(picked)
    pack_md = load_pack_md(picked)

    left, right = st.columns([1, 1], gap="large")
    with left:
        sheet = character_sheet(picked)
        if sheet:
            st.image(Image.open(sheet), caption=f"{data.get('name', picked)} — character sheet", use_container_width=True)
        else:
            st.info("No sheet image for this character.")

    with right:
        st.subheader(data.get("name", picked.title()))
        if desc := data.get("description"):
            st.write(desc)

        meta_cols = st.columns(3)
        meta_cols[0].metric("Kind", str(data.get("kind", "—")))
        meta_cols[1].metric("Age", str(data.get("age", "—")))
        meta_cols[2].metric("Gender", str(data.get("gender", "—")))

        if pack_md:
            with st.expander("Pack-kit brief (what AI chats paste)"):
                st.markdown(pack_md)

        with st.expander("Raw character YAML"):
            st.code(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), language="yaml")

elif page == "Sample episodes":
    st.title("Sample episode scripts")
    st.caption("Format-v2 episodes the engine renders. These are what a 60-second reel looks like as structured data.")

    samples = list_samples()
    if not samples:
        st.error(f"No samples found. Looked in: `{SAMPLES_DIR}`")
        st.stop()

    picked = st.selectbox("Sample", samples, format_func=lambda p: p.relative_to(SAMPLES_DIR).as_posix())
    text = picked.read_text()
    st.code(text, language="yaml")

    size_kb = picked.stat().st_size / 1024
    st.caption(f"{picked.name} · {size_kb:.1f} KB · {text.count(chr(10))} lines")

else:  # About
    st.title("About Animate Reel Studio")
    st.markdown(
        """
Animate Reel Studio turns a short written script into a vertical 60-second reel.
The permanent cast (shown on the **Cast** page) is reused across episodes —
each character has a canonical look so the output stays visually consistent.

**Pipeline (runs locally, not here):**

1. Author an episode as a format-v2 YAML (see **Sample episodes**).
2. Engine stages characters, props, screens, and action clips into frames (pycairo).
3. Voices are rendered or converted (seed-vc), then timed into the cut.
4. Final MP4 is sized for Instagram Reels and YouTube Shorts (9:16).

This Space is a **read-only preview** — browsing the inputs the engine consumes.
The pipeline itself needs 10+ GB of models and is best run on the maintainer's
machine. Source: <https://github.com/AyushTripathi1010/animate-reel-studio>.
        """
    )
