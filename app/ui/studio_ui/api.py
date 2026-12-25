"""HTTP client for the Reel Studio API. The UI never touches files; everything goes through here.

`transport` is swappable so tests can route calls to a FastAPI TestClient.
"""
from __future__ import annotations

import os
import time
from typing import Any, Callable

import requests
import streamlit as st

API = os.environ.get("REEL_API", "http://127.0.0.1:8765").rstrip("/")
TIMEOUT = 60
API_VERSION = 5   # the engine room this page needs (GET /api/health api_version); older -> restart banner

# counts calls per path prefix (tests assert "one /pipeline call per rerun")
CALLS: list[tuple[str, str]] = []


class ApiError(Exception):
    def __init__(self, msg: str, status: int | None = None, data: dict | None = None):
        super().__init__(msg)
        self.status = status
        self.data = data or {}

    @property
    def errors(self) -> list[str]:
        e = self.data.get("errors")
        return [str(x) for x in e] if isinstance(e, list) else []


class ApiDown(ApiError):
    pass


def _requests_transport(method: str, path: str, *, timeout: float = TIMEOUT, **kw):
    """Returns (status_code, content_type, body_bytes)."""
    try:
        r = requests.request(method, API + path, timeout=timeout, **kw)
    except requests.ConnectionError as e:
        raise ApiDown("Engine room not running · restart run.sh") from e
    except requests.Timeout as e:
        raise ApiError("The engine room took too long to answer") from e
    return r.status_code, r.headers.get("content-type", ""), r.content


transport: Callable[..., tuple[int, str, bytes]] = _requests_transport


def _detail(status: int, ctype: str, body: bytes) -> tuple[str, dict]:
    data: dict = {}
    if "json" in ctype:
        try:
            import json
            data = json.loads(body.decode() or "{}")
            if not isinstance(data, dict):
                data = {"detail": data}
        except ValueError:
            data = {}
    d = data.get("detail")
    if isinstance(d, list):  # FastAPI validation errors
        d = "; ".join(str(x.get("msg", x)) if isinstance(x, dict) else str(x) for x in d[:3])
    elif isinstance(d, dict):
        d = d.get("message") or d.get("detail") or str(d)
    if not d:
        d = "Not available yet" if status == 404 else f"Error {status}"
    return str(d), data


def call(method: str, path: str, *, timeout: float = TIMEOUT, **kw) -> Any:
    """Call the API. Returns parsed JSON (or bytes). Raises ApiError / ApiDown."""
    CALLS.append((method, path))
    status, ctype, body = transport(method, path, timeout=timeout, **kw)
    if status >= 400:
        msg, data = _detail(status, ctype, body)
        raise ApiError(msg, status, data)
    if "json" in ctype:
        import json
        return json.loads(body.decode() or "null")
    return body


def get(path: str, **kw):
    return call("GET", path, **kw)


def post(path: str, **kw):
    return call("POST", path, **kw)


def put(path: str, **kw):
    return call("PUT", path, **kw)


def delete(path: str, **kw):
    return call("DELETE", path, **kw)


def safe(method: str, path: str, default=None, **kw):
    """(data, error_message). Never raises except ApiDown."""
    try:
        return call(method, path, **kw), None
    except ApiDown:
        raise
    except ApiError as e:
        return default, str(e)


def media_url(path: str, bust: Any = None) -> str:
    """URL the browser loads audio/video from (straight from the API)."""
    if bust in (None, "", 0):
        return API + path
    sep = "&" if "?" in path else "?"
    return f"{API}{path}{sep}v={bust}"


# ------------------------------------------------------------------ cached reads
def _cache() -> dict:
    return st.session_state.setdefault("_api_cache", {})


def cached(key: str, ttl: float, fn: Callable[[], Any]) -> Any:
    c = _cache()
    hit = c.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < ttl:
        return hit[1]
    val = fn()
    c[key] = (now, val)
    return val


def invalidate(prefix: str = "") -> None:
    c = _cache()
    for k in [k for k in c if k.startswith(prefix)]:
        c.pop(k, None)


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def pipeline(ep: str | None, lite: bool = False, max_age: float = 1.0) -> dict:
    """GET /api/episodes/{ep}/pipeline, cached `max_age` s in the session.

    lite=True asks for ?lite=1 and merges it over the last full answer (lite has states and
    progress, not the per-line record data); when its `rev` differs, the full answer is fetched. A 404 means the episode is gone: the no-episode page."""
    key = f"pipe:{ep}"
    c = _cache()
    hit = c.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < max_age:
        return hit[1]
    if ep is None:
        P = no_episode_pipeline()
    else:
        try:
            if lite and hit:
                L = get(f"/api/episodes/{ep}/pipeline?lite=1")
                if L.get("rev") != hit[1].get("rev"):  # something besides progress changed: refresh it all
                    P = get(f"/api/episodes/{ep}/pipeline")
                else:
                    P = _merge(hit[1], L)
            else:
                P = get(f"/api/episodes/{ep}/pipeline")
        except ApiDown:
            raise
        except ApiError as e:
            if e.status != 404:
                raise
            P = no_episode_pipeline()  # the episode was deleted elsewhere
    c[key] = (now, P)
    return P


def api_version_ok() -> bool:
    """False when the engine room is older than this page (run.sh was not restarted after an update)."""
    def _get():
        try:
            h = get("/api/health")
        except ApiDown:
            raise
        except ApiError:
            return None
        return h.get("api_version", 1) if isinstance(h, dict) else None
    v = cached("health", 120.0, _get)
    return v is None or (isinstance(v, int) and v >= API_VERSION)


def no_episode_pipeline() -> dict:
    """The page with no episode chosen: GET /api/pipeline."""
    return get("/api/pipeline")
