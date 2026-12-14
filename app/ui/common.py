"""Compatibility shim: the old multipage helpers now live in studio_ui.api."""
from studio_ui.api import API, ApiError, call, delete, get, media_url, post, put  # noqa: F401


def options() -> dict:
    try:
        return get("/api/options") or {}
    except ApiError:
        return {}
