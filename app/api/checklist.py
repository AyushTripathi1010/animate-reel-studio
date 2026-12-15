"""S17: the direction checklist (video-direction skill §17) and the shot-list text, for the API and the Video card.

The checker itself is engine/direction_check.py. A run is stored next to the video as
`videos/<ep>/<variant>.checklist.json` (or `videos/<ep>/draft.checklist.json` from the episode alone, before any
video exists) with the video's mtime and the episode file's hash, so the card knows when it is out of date.
The person ticks the one manual item ("watched") here; the tick is kept until the video changes.
"""
from __future__ import annotations

import hashlib
import time
from pathlib import Path

from . import engine_bridge as eng
from . import records, store
from .config import settings
from .safety import check_slug, safe_join

VARIANTS = ("uncensored", "clean")


def report_path(ep: str, variant: str | None) -> Path:
    check_slug(ep, "episode id")
    if variant in VARIANTS:
        return store.video_path(ep, variant).with_suffix(".checklist.json")
    return safe_join(settings.videos, ep, "draft.checklist.json")


def _episode_sha(ep: str) -> str | None:
    p = store.episode_file(ep)
    return hashlib.sha1(p.read_bytes()).hexdigest()[:16] if p else None


def _video_mtime(ep: str, variant: str | None):
    if variant not in VARIANTS:
        return None
    p = store.video_path(ep, variant)
    return p.stat().st_mtime if p.exists() else None


def compact(rep: dict) -> dict:
    """The report without per-frame lists: what the card and the API need."""
    return {"episode": rep.get("episode"), "format": rep.get("format"), "telemetry": rep.get("telemetry"),
            "frames": rep.get("frames"), "summary": rep.get("summary"), "checklist": rep.get("checklist"),
            "checks": [{"id": c["id"], "title": c["title"], "status": c["status"], "detail": c.get("detail") or "",
                        "items": (c.get("items") or [])[:5]} for c in rep.get("checks") or []]}


def run(ep: str, variant: str | None = "uncensored") -> dict:
    """Run the checker on the episode (and its video, when that variant exists). -> stored record."""
    dc = eng.get("direction_check")
    f = store.episode_file(ep)
    if not f:
        raise store.NotFound(f"Episode '{ep}' not found")
    vid = store.video_path(ep, variant) if variant in VARIANTS else None
    if vid is not None and not vid.exists():
        vid, variant = None, None
    t0 = time.time()
    rep = dc.check(f, video=vid, root=settings.root)
    out = compact(rep)
    old = load(ep, variant) or {}
    out.update(variant=variant, video_mtime=_video_mtime(ep, variant), episode_sha=_episode_sha(ep), ran=time.time(),
               seconds=round(time.time() - t0, 2))
    if old.get("watched") and old.get("video_mtime") == out["video_mtime"] and out["video_mtime"] is not None:
        out["watched"] = True
    _apply_watched(out)
    p = report_path(ep, variant)
    p.parent.mkdir(parents=True, exist_ok=True)
    records.write_json(p, out)
    return out


def load(ep: str, variant: str | None) -> dict | None:
    return records.read_json(report_path(ep, variant))


def _apply_watched(rec: dict):
    st = "pass" if rec.get("watched") else "manual"
    for g in rec.get("checklist") or []:
        if g["id"] == "watched":
            g["status"] = st
            for c in g.get("checks") or []:
                c["status"] = st
    for c in rec.get("checks") or []:
        if c["id"] == "watched":
            c["status"] = st


def state(ep: str, variant: str | None = "uncensored") -> dict:
    """-> {"state": missing | fresh | stale, "report": record or None}."""
    v = variant if variant in VARIANTS and _video_mtime(ep, variant) is not None else None
    rec = load(ep, v)
    if rec is None:
        return {"state": "missing", "variant": v, "report": None}
    fresh = rec.get("video_mtime") == _video_mtime(ep, v) and rec.get("episode_sha") == _episode_sha(ep)
    return {"state": "fresh" if fresh else "stale", "variant": v, "report": rec}


def set_watched(ep: str, variant: str, watched: bool) -> dict:
    if variant not in VARIANTS or _video_mtime(ep, variant) is None:
        raise store.NotFound("No video to mark as watched")
    rec = load(ep, variant)
    if rec is None:
        raise store.NotFound("Run the checklist first")
    rec["watched"] = bool(watched)
    _apply_watched(rec)
    records.write_json(report_path(ep, variant), rec)
    return state(ep, variant)


# ------------------------------------------------------------------ shot-list text (skill §14)
def raw_episode(ep: str) -> dict:
    f = store.episode_file(ep)
    if not f:
        raise store.NotFound(f"Episode '{ep}' not found")
    return store.read_raw_file(f)


def export_text(ep: str) -> str:
    return eng.get("shotlist").to_text(raw_episode(ep))


def import_text(ep: str, text: str, save: bool = False) -> dict:
    sl = eng.get("shotlist")
    schema = eng.get("schema")
    base = raw_episode(ep)
    data, warns = sl.from_text(text, base=base, root=settings.root)
    data["id"] = ep
    errs, vwarns = schema.check_episode(dict(data), settings.root)
    saved = False
    if save and not errs:
        store.save_episode(data, ep)
        saved = True
    return {"episode": data, "warnings": warns + vwarns, "errors": errs, "saved": saved,
            "text": sl.to_text(data)}
