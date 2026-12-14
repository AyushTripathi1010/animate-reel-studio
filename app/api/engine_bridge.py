"""Lazy access to the render engine (engine/). The API starts even if the engine is missing or broken;
calls that need it raise EngineUnavailable with a friendly message."""
from __future__ import annotations

import functools
import importlib
import inspect
import sys
import traceback

from .config import PROJECT_DIR


class EngineUnavailable(RuntimeError):
    pass


def get(module: str):
    """module in {"schema", "render", "characters", "presets"}"""
    if str(PROJECT_DIR) not in sys.path:
        sys.path.insert(0, str(PROJECT_DIR))
    try:
        return importlib.import_module(f"engine.{module}")
    except Exception as e:  # noqa: BLE001
        tb = traceback.format_exc(limit=3)
        raise EngineUnavailable(
            f"The render engine could not be loaded (engine.{module}): {type(e).__name__}: {e}. "
            "Check that the engine/ folder is complete.\n" + tb) from e


def rooted(module: str, name: str):
    """engine.<module>.<name> bound to the DATA root (settings.root = REEL_STUDIO_ROOT): the engine defaults to
    the code folder, so without this characters / presets would be read from and written to the checkout even
    when the API serves another data folder."""
    from .config import settings
    fn = getattr(get(module), name)
    try:
        takes_root = "root" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        takes_root = False
    return functools.partial(fn, root=settings.root) if takes_root else fn


def status() -> dict:
    out = {}
    for m in ("schema", "render", "characters", "presets"):
        try:
            get(m)
            out[m] = "ok"
        except EngineUnavailable as e:
            out[m] = str(e).splitlines()[0]
    return out


def options() -> dict:
    return dict(getattr(get("schema"), "OPTIONS", {}) or {})
