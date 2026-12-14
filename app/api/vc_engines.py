"""Voice-conversion engines. A character's choice lives in voices/<cid>.json as engine / engine_opts
(not in characters/*.yaml, which pack imports overwrite).

All engines run workers/convert_batch.py inside seed-vc/.venv (cwd seed-vc/), one process per job,
models loaded once. Items: [{id, source, target, dest}] (per-item target = the line's style reference).
"""
from __future__ import annotations

from pathlib import Path

from .config import settings
from .records import hash_obj

DEFAULT = "seedvc_v1"
DEFAULT_OPTS = {"steps": 30, "cfg": 0.7}


def _indic_files() -> tuple[Path, Path] | None:
    d = settings.indic_ckpt_dir
    if not d.is_dir():
        return None
    pth = sorted(d.glob("*.pth"))
    yml = sorted(list(d.glob("*.yml")) + list(d.glob("*.yaml")))
    return (pth[0], yml[0]) if pth and yml else None


def _seedvc_ok() -> bool:
    return settings.seedvc_python.exists() and (settings.seedvc_dir / "inference.py").exists()


ENGINES: dict[str, dict] = {
    "seedvc_v1": {"label": "Seed-VC", "quality": "Good, fast", "queue": "gpu",
                  "installed": _seedvc_ok},
    "seedvc_v1_indic": {"label": "Seed-VC Indic", "quality": "Tuned for Indian languages", "queue": "gpu",
                        "installed": lambda: _seedvc_ok() and _indic_files() is not None},
    "seedvc_v2": {"label": "Seed-VC v2", "quality": "Hides your own voice more, slower", "queue": "gpu",
                  "installed": lambda: _seedvc_ok() and (settings.seedvc_dir / "inference_v2.py").exists()},
}


def names() -> list[str]:
    return list(ENGINES)


def installed(name: str) -> bool:
    e = ENGINES.get(name)
    if not e:
        return False
    try:
        return bool(e["installed"]())
    except Exception:  # noqa: BLE001
        return False


def listing() -> list[dict]:
    return [{"id": k, "label": v["label"], "quality": v["quality"], "installed": installed(k),
             "default": k == DEFAULT} for k, v in ENGINES.items()]


def clean_opts(opts: dict | None) -> dict:
    o = dict(DEFAULT_OPTS)
    for k, v in (opts or {}).items():
        if k == "steps":
            o["steps"] = max(4, min(100, int(v)))
        elif k == "cfg":
            o["cfg"] = max(0.0, min(1.0, float(v)))
    return o


def opts_hash(name: str, opts: dict | None) -> str:
    extra = {}
    if name == "seedvc_v1_indic":
        f = _indic_files()
        extra["ckpt"] = f[0].name if f else None
    return hash_obj({"engine": name, "opts": clean_opts(opts), **extra})[:16]


def command(name: str, items_file: Path, opts: dict | None) -> tuple[list, Path, dict]:
    """(cmd, cwd, env) for one batch."""
    o = clean_opts(opts)
    cmd = [settings.seedvc_python, settings.workers / "convert_batch.py", items_file,
           "--diffusion-steps", str(o["steps"])]
    if name == "seedvc_v2":
        cmd += ["--model", "v2", "--intelligibility-cfg-rate", str(o["cfg"]), "--similarity-cfg-rate", str(o["cfg"])]
    else:
        cmd += ["--inference-cfg-rate", str(o["cfg"])]
        if name == "seedvc_v1_indic":
            f = _indic_files()
            if f:
                cmd += ["--checkpoint", f[0], "--config", f[1]]
    return cmd, settings.seedvc_dir, {"PYTORCH_ENABLE_MPS_FALLBACK": "1"}
