"""Untrusted images of reel packs: decoded and re-encoded in a separate, time-limited process
(app/api/pack_image_worker.py), metadata dropped, written as PNG. docs/PACK_V3_SPEC.md 6.6, 11.8."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from .safety import UnsafeError

WORKER = Path(__file__).with_name("pack_image_worker.py")
MAX_BYTES = 20 * 1024 * 1024
TIMEOUT = 45


def _run(mode: str, src: Path, dest: Path | None, role: str, chroma: str = "00ff00") -> dict:
    if not src.is_file():
        raise UnsafeError("image file missing")
    if src.stat().st_size > MAX_BYTES:
        return {"ok": False, "error": "larger than 20 MB"}
    if dest is not None:
        dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [sys.executable, "-I", str(WORKER), mode, str(src), str(dest or src.with_suffix(".none.png")), role,
           chroma or "00ff00"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT, cwd=str(WORKER.parent),
                           env={"PATH": "/usr/bin:/bin"})
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "took too long to decode"}
    line = (r.stdout or "").strip().splitlines()[-1:] or [""]
    try:
        d = json.loads(line[0])
    except ValueError:
        return {"ok": False, "error": "cannot decode"}
    return d if isinstance(d, dict) else {"ok": False, "error": "cannot decode"}


def process(src: Path, dest: Path, role: str, chroma: str = "00ff00") -> dict:
    """role: bg | mg | fg | prop | ref. -> {ok, w, h, alpha, fixes, warnings} or {ok: False, error}."""
    if role not in ("bg", "mg", "fg", "prop", "ref"):
        raise UnsafeError("bad image role")
    d = _run("process", src, dest, role, chroma)
    if not d.get("ok"):
        dest.unlink(missing_ok=True)
        dest.with_name(dest.stem + "_preview.png").unlink(missing_ok=True)
    return d


def probe(src: Path) -> dict:
    """{ok, w, h, alpha, chroma_border} without writing anything."""
    return _run("probe", src, None, "bg")


def assign_slots(empty: list[str], probes: list[tuple[str, dict]]) -> dict[str, str]:
    """Multi-file drop (R29): fill empty slots in listed order (bg, mg, fg). Opaque images go to bg slots first,
    images with transparency or a chroma border to mg / fg first. -> {file name: slot}."""
    order = {"bg": 0, "mg": 1, "fg": 2}
    slots = sorted(empty, key=lambda s: (s.split("/")[0], order.get(s.rsplit("/", 1)[-1], 3)))
    alpha_first = [n for n, p in probes if p.get("ok") and (p.get("alpha") or p.get("chroma_border"))]
    opaque = [n for n, p in probes if p.get("ok") and not (p.get("alpha") or p.get("chroma_border"))]
    out: dict[str, str] = {}
    bg = [s for s in slots if s.endswith("/bg")]
    fgmg = [s for s in slots if not s.endswith("/bg")]
    for n in opaque:
        if bg:
            out[n] = bg.pop(0)
        elif fgmg:
            out[n] = fgmg.pop(0)
    for n in alpha_first:
        if fgmg:
            out[n] = fgmg.pop(0)
        elif bg:
            out[n] = bg.pop(0)
    return out
