"""Fast checks of what is installed. No network, no slow brew calls."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from . import engine_bridge as eng
from . import store
from .config import settings

BREW_DIRS = [Path("/opt/homebrew"), Path("/usr/local")]


def _which(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for d in BREW_DIRS:
        p = d / "bin" / name
        if p.exists():
            return str(p)
    if name == "uv":
        p = Path.home() / ".local" / "bin" / "uv"
        if p.exists():
            return str(p)
    return None


def _brew_pkg(name: str) -> bool:
    return any((d / "opt" / name).exists() for d in BREW_DIRS)


def hf_hub_dir() -> Path:
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    return home / "hub"


def _hf_cached(hub: Path, repo: str) -> bool:
    snaps = hub / ("models--" + repo.replace("/", "--")) / "snapshots"
    return snaps.exists() and any(any(s.iterdir()) for s in snaps.iterdir() if s.is_dir())


def item(key, label, ok, detail="", fix=None, group="tools"):
    return {"key": key, "label": label, "ok": bool(ok), "detail": detail, "fix": fix, "group": group}


def status() -> dict:
    items = []
    for tool in ("ffmpeg", "git"):
        p = _which(tool)
        items.append(item(tool, tool, p, p or "not found", "brew"))
    items.append(item("cairo", "cairo (drawing library)", _brew_pkg("cairo"), "", "brew"))
    items.append(item("pkg-config", "pkg-config", _which("pkg-config"), "", "brew"))
    uv = _which("uv")
    items.append(item("uv", "uv (Python installer)", uv, uv or "not found", "uv"))

    c = settings
    items.append(item("app-env", "App environment", c.app_python.exists(), str(c.app_python.parent.parent.name),
                      "app", "environments"))
    items.append(item("svara-env", "Svara voice environment", c.svara_python.exists(), "", "svara", "environments"))
    items.append(item("seed-vc", "Seed-VC code", (c.seedvc_dir / "inference.py").exists(), "", "seedvc",
                      "environments"))
    items.append(item("seed-vc-env", "Seed-VC environment", c.seedvc_python.exists(), "", "seedvc", "environments"))

    hub = hf_hub_dir()
    items.append(item("svara-model", "Svara model (mlx-community/svara-tts-v1)",
                      _hf_cached(hub, "mlx-community/svara-tts-v1"), str(hub), "svara-model", "models"))
    ck = c.seedvc_dir / "checkpoints"
    seed_ok = all([_hf_cached(ck, "Plachta/Seed-VC"), _hf_cached(ck, "funasr/campplus"),
                   _hf_cached(ck / "hf_cache", "nvidia/bigvgan_v2_22khz_80band_256x"),
                   _hf_cached(ck / "hf_cache", "openai/whisper-small")])
    items.append(item("seed-vc-models", "Seed-VC models (Seed-VC, CAM++, BigVGAN, Whisper)", seed_ok, str(ck),
                      "seedvc-models", "models"))

    items.append(item("iso", "Apple voice cleaner (optional)", c.iso_bin.exists(),
                      "" if c.iso_bin.exists() else "using the ffmpeg cleaner", "iso", "optional"))
    try:  # status only (no fix step): svara-env + mlx-audio + the model in the HF cache; checked once per start
        from . import pipeline
        ml = pipeline.ml_cleaners()
        for name, label in (("dfn", "Noise cleaner (DeepFilterNet)"), ("mossformer2", "Whisper cleaner (MossFormer2)")):
            fb = pipeline.clean_cfg("whisper" if name == "mossformer2" else "normal")["engine"]
            items.append(item(f"clean:{name}", f"{label} (optional)", name in ml,
                              "" if name in ml else f"using {fb} · restart after installing", None, "optional"))
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import vc_engines
        used = set()
        for cid in store.list_characters():
            try:
                used.add(store.voice_meta(cid).get("engine") or vc_engines.DEFAULT)
            except Exception:  # noqa: BLE001
                pass
        for name in sorted(used - {vc_engines.DEFAULT}):
            e = vc_engines.ENGINES.get(name)
            if e:
                items.append(item(f"vc:{name}", f"Voice engine: {e['label']}", vc_engines.installed(name),
                                  "used by a character", None, "environments"))
    except Exception:  # noqa: BLE001
        pass

    est = eng.status()
    eng_ok = all(v == "ok" for v in est.values())
    items.append(item("engine", "Render engine", eng_ok,
                      "" if eng_ok else "; ".join(f"{k}: {v}" for k, v in est.items() if v != "ok"), None,
                      "engine"))

    voices = []
    try:
        chars = store.list_characters()
    except Exception:  # noqa: BLE001
        chars = sorted(p.stem for p in c.voices.glob("*.wav") if "__" not in p.stem) if c.voices.exists() else []
    for cid in chars:
        try:
            m = store.voice_meta(cid)
        except Exception:  # noqa: BLE001
            continue
        voices.append({"id": cid, "ok": m["exists"], "locked": m.get("locked", False), "source": m.get("source")})
        items.append(item(f"voice:{cid}", f"Voice: {cid}", m["exists"],
                          "locked" if m.get("locked") else "", None, "voices"))
    ready = all(i["ok"] for i in items if i["group"] not in ("voices", "optional"))
    return {"ready": ready, "items": items, "voices": voices}
