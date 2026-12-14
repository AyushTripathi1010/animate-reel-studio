"""Speaking style of a line: normal | whisper | loud.

One source of truth: engine.schema.infer_style (the renderer uses the same rule).
Episodes from store.load_episode are already normalised, so every spoken shot carries `style`.
If the engine cannot be loaded, an explicit valid style is used, else "normal".
"""
from __future__ import annotations

from . import engine_bridge as eng

STYLES = ("normal", "whisper", "loud")


def infer_style(shot: dict) -> str:
    try:
        st = eng.get("schema").infer_style(shot)
    except Exception:  # noqa: BLE001  (engine missing or broken: the API still answers)
        st = (shot.get("style") or "").strip().lower() if isinstance(shot, dict) and isinstance(
            shot.get("style"), str) else None
    return st if st in STYLES else "normal"

