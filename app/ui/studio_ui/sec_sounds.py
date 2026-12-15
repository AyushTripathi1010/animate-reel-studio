"""Card 5: Sounds (optional). How many sounds the reel has, and the two ways in: this reel's shots, or the library.

The full editor is the Sounds dialog (dialogs_sound.py); this card only says what is there and opens it, so the
Story card and the top bar no longer disagree about where sounds live.
"""
from __future__ import annotations

import streamlit as st

from . import api, dialogs, flow


def reel_sounds(ep: str | None) -> dict:
    """{"count", "shots", "copied", "missing"} for the open reel (0s when the API has no sfx route)."""
    out = {"count": 0, "shots": 0, "copied": 0, "missing": 0}
    if not ep:
        return out
    try:
        from .dialogs_sound import reel_sfx
        d = reel_sfx(ep) or {}
    except api.ApiDown:
        raise
    except api.ApiError:
        return out
    shots = [sh for sh in d.get("shots") or [] if isinstance(sh, dict)]
    rows = [r for sh in shots for r in sh.get("sfx") or [] if isinstance(r, dict)]
    out["count"] = len(rows)
    out["shots"] = sum(1 for sh in shots if sh.get("sfx"))
    out["copied"] = sum(1 for r in rows if r.get("bake") == "never")
    out["missing"] = len(d.get("sounds_missing") or [])
    return out


def remember(ep: str | None) -> dict:
    """Store this reel's sound count for the progress bar (flow.step_class) and return it."""
    info = reel_sounds(ep)
    st.session_state.setdefault("_snd_count", {})[str(ep)] = info["count"]
    return info


def summary(info: dict) -> str:
    n, k = info["count"], info["shots"]
    if not n:
        return "No sounds yet"
    bits = [f"{n} sound{'s' if n != 1 else ''} in {k} shot{'s' if k != 1 else ''}"]
    if info["copied"]:
        bits.append(f"{info['copied']} copied (cue only)")
    if info["missing"]:
        bits.append(f"{info['missing']} missing")
    return " · ".join(bits)


def render(P: dict, ep, state: str, nxt, prev):
    if state == "locked" or not ep:
        flow.locked_row("sounds", P=P)
        return
    info = remember(ep)
    shown = "done" if info["count"] else "optional"
    with flow.card("sounds", shown, nxt, folded=True):
        flow.head("sounds", shown, summary(info), nxt, pill="" if info["count"] else "Optional")
        flow.hint("sounds")
        if info["missing"]:
            flow.warn_line(f"{info['missing']} sound{'s are' if info['missing'] != 1 else ' is'} no longer in My "
                           "sounds: open This reel to swap or remove it.")
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            if st.button("Add sounds to this reel", key="ep_sounds", icon=":material/library_add:",
                         help="See every shot of this reel and the sounds on it; add, move or remove sounds"):
                dialogs.open_dialog("sounds", ep=ep, view="reel")
            if st.button("Upload or record a sound", key="snd_card_add", icon=":material/upload:", type="tertiary",
                         help="Put a new sound in My sounds: any audio or video file, a zip, or the recorder"):
                dialogs.open_dialog("sounds", ep=ep, view="add")
