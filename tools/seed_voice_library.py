"""Seed the read-only voice library (voices/library/) from the voice-casting candidates.

    app-env/bin/python tools/seed_voice_library.py                       # into ./voices/library
    app-env/bin/python tools/seed_voice_library.py --root /tmp/x --dry-run
    app-env/bin/python tools/seed_voice_library.py --manifest lab/voice_casting/cast/cast_manifest.json

Reads lab/voice_casting/cast/cast_manifest.json (role, cand, file, source, persona, how, licence), copies each file
to voices/library/<id>.wav and writes voices/library/library.json (schema: docs/VOICE_FX.md). Existing entries
with other ids (added by hand) are kept; entries this tool made are replaced. Re-running is safe.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = ROOT / "lab" / "voice_casting" / "cast" / "cast_manifest.json"
SEEDED_BY = "seed_voice_library"

# role: (age, gender, style, language, short name, description)
ROLES = {
    "young_male": ("young", "male", "casual", "hinglish", "young",
                   "Young urban guy: college / office Hinglish, relaxed and clear"),
    "young_female": ("young", "female", "casual", "hinglish", "young",
                     "Young urban woman: metro Hinglish, bright and natural"),
    "mature_male": ("adult", "male", "professional", "hinglish", "professional",
                    "30s-40s professional: polished business Hinglish"),
    "mature_female": ("adult", "female", "professional", "hinglish", "professional",
                      "30s-40s professional: polished, warm Hinglish"),
    "chanakya_hi": ("mature", "male", "sage", "hindi", "sage",
                    "Calm, deep sage: measured, shuddh but urban Hindi (Chanakya)"),
    "chanakya_en": ("mature", "male", "sage", "english", "sage EN",
                    "Calm, deep sage: clear Indian English (Chanakya)"),
    "narrator_female": ("adult", "female", "narrator", "hindi", "narrator",
                        "Calm female storyteller / narrator"),
    "anchor_male": ("adult", "male", "anchor", "hindi", "anchor",
                    "News-anchor style: formal, crisp Hindi"),
}
PRESET_LABELS = {"polished_urban": "polished", "deeper": "deeper", "calm_sage": "calm",
                 "warm_narrator": "warm"}
CREDIT = "Voice made with Maya2 (Apache-2.0); Mimi codec by Kyutai (CC-BY-4.0)"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:64]


def entry_for(row: dict) -> dict | None:
    role = row.get("role")
    if role not in ROLES:
        return None
    age, gender, style, language, short, desc = ROLES[role]
    cand = str(row.get("cand") or "")
    persona = str(row.get("persona") or "").split(" (")[0].strip() or cand
    preset = cand.split("+", 1)[1] if "+" in cand else None
    xling = cand.startswith("xling-")
    lid = slug("_".join(x for x in (persona, short.replace(" ", "_"), PRESET_LABELS.get(preset or "", preset),
                                    "xling" if xling else None) if x))
    name = f"{persona} · {short}" + (f" · {PRESET_LABELS.get(preset, preset)}" if preset else "") + \
        (" · cross-lingual" if xling else "")
    tags = [role] + ([f"tweak:{preset}"] if preset else []) + (["cross-lingual"] if xling else [])
    return {"id": lid, "name": name, "description": desc + (f" (tweaked: {preset})" if preset else ""),
            "gender": gender, "age": age, "style": style, "language": language,
            "licence": row.get("licence") or "Apache-2.0 (Maya2); Mimi codec CC-BY-4.0",
            "source": f"{row.get('source') or cand}. {row.get('how') or ''}".strip(),
            "credit": CREDIT, "tags": tags, "seeded_by": SEEDED_BY, "src_file": row.get("file")}


def build_entries(manifest: list[dict]) -> list[dict]:
    out, seen = [], set()
    for row in manifest:
        e = entry_for(row) if isinstance(row, dict) else None
        if not e or e["id"] in seen:
            continue
        seen.add(e["id"])
        out.append(e)
    return out


def _sha1(p: Path) -> str:
    return hashlib.sha1(p.read_bytes()).hexdigest()


def _seconds(p: Path) -> float | None:
    try:
        with wave.open(str(p)) as w:
            return round(w.getnframes() / w.getframerate(), 2)
    except Exception:  # noqa: BLE001
        return None


def seed(manifest_path: Path, root: Path, dry_run: bool = False) -> dict:
    manifest = json.loads(Path(manifest_path).read_text())
    entries = build_entries(manifest if isinstance(manifest, list) else [])
    lib = root / "voices" / "library"
    lib_json = lib / "library.json"
    try:
        old = json.loads(lib_json.read_text()).get("voices") or []
    except (OSError, ValueError, AttributeError):
        old = []
    new_ids = {e["id"] for e in entries}
    kept = [v for v in old if isinstance(v, dict) and v.get("seeded_by") != SEEDED_BY and v.get("id") not in new_ids]
    copied, missing = [], []
    rows = []
    for e in entries:
        src = Path(e.pop("src_file") or "")
        if not src.is_file():
            missing.append(e["id"])
            continue
        dest = lib / f"{e['id']}.wav"
        if not dry_run:
            lib.mkdir(parents=True, exist_ok=True)
            if not dest.exists() or _sha1(dest) != _sha1(src):
                shutil.copyfile(src, dest)
                copied.append(e["id"])
        e["seconds"] = _seconds(src)
        e["file"] = dest.name
        rows.append(e)
    data = {"version": 1, "voices": kept + rows}
    if not dry_run:
        tmp = lib_json.with_name(".library.json.tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
        os.replace(tmp, lib_json)
    return {"library": str(lib), "voices": len(data["voices"]), "seeded": len(rows), "copied": copied,
            "missing": missing, "kept": [v.get("id") for v in kept]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Seed voices/library from the voice-casting candidates")
    ap.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    ap.add_argument("--root", type=Path, default=Path(os.environ.get("REEL_STUDIO_ROOT") or ROOT))
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    if not a.manifest.is_file():
        print(f"no manifest at {a.manifest}", file=sys.stderr)
        return 1
    print(json.dumps(seed(a.manifest, a.root.resolve(), a.dry_run), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
