"""My sounds in packs and in the pack kit catalog: export_catalog --sounds (only AI-catalog sounds that may go into
videos; carried over when the index is missing; the CATALOG.md cap; PASTE_SHORT under 30 KB), and the pack
importer's sfx order (library id, built-in, preset, fuzzy incl. library ids, cue-only warning, gain_db)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), os.path.dirname(__file__), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)
from pack_fixtures import real_client, real_root  # noqa: E402,F401
from sound_fixtures import add_sound  # noqa: E402
from test_pack_v3 import episodes, mini  # noqa: E402

from app.api import pack_v3, pack_vocab  # noqa: E402


def _index(tmp: Path, n_extra: int = 0) -> Path:
    from engine import soundlib as S
    doc = {"version": 1, "sounds": {}}

    def e(sid, cat, origin, **kw):
        doc["sounds"][sid] = {"id": sid, "name": sid.replace("-", " ").title(), "category": cat, "file": f"files/{sid}.wav",
                              "tags": ["a", "b"], "description": f"about {sid}", "origin": origin,
                              "ai_catalog": kw.pop("ai", True), **kw}
    e("chappal-hit", "hit", {"kind": "own"})
    e("private-one", "hit", {"kind": "own"}, ai=False)
    e("fahh", "meme", {"kind": "copied", "copied_from": "x"})
    e("fahh-ok", "meme", {"kind": "copied", "copied_from": "x", "rights": {"override": True, "note": "bought it"}})
    e("nc-sound", "other", {"kind": "free-library", "licence": "cc-by-nc"})
    for i in range(n_extra):
        e(f"bulk-{i:04d}", ["hit", "whoosh", "human", "meme"][i % 4], {"kind": "own"})
    p = tmp / "index.json"
    p.write_text(json.dumps(doc))
    assert S.ID_RE.match("chappal-hit")
    return p


def test_catalog_lists_only_ai_catalog_baked_sounds(tmp_path):
    import export_catalog as X
    rows = X._load_sounds(_index(tmp_path), None)
    assert [r["id"] for r in rows] == ["chappal-hit", "fahh-ok"]
    assert rows[0] == {"id": "chappal-hit", "name": "Chappal Hit", "category": "hit", "tags": ["a", "b"],
                       "description": "about chappal-hit"}
    old = {"my_sounds": [{"id": "kept"}]}
    assert X._load_sounds(tmp_path / "missing.json", old) == [{"id": "kept"}]      # carried over
    assert X._load_sounds(None, old) == [{"id": "kept"}]


def test_catalog_md_section_and_cap(tmp_path):
    import export_catalog as X
    few = X._load_sounds(_index(tmp_path), None)
    md = X.my_sounds_md(few)
    assert md[1].startswith("## My sounds") and "- `chappal-hit` — Chappal Hit (hit; a, b): about chappal-hit" in md
    assert X.my_sounds_md([])[-1] == "- (none yet)"
    many = X._load_sounds(_index(tmp_path, 500), None)
    md = X.my_sounds_md(many)
    assert len(md) < 20 and any(x.startswith("- hit (") for x in md)


def test_export_with_sounds_and_paste_short_size(tmp_path, monkeypatch):
    import export_catalog as X
    from app.api.config import settings
    from test_pack_kit import _tracked_root
    monkeypatch.setattr(settings, "root", settings.root)
    monkeypatch.setenv("REEL_STUDIO_ROOT", str(settings.root))
    root = _tracked_root(tmp_path / "root")
    try:
        files = X.build(root, None, root / "characters" / "design", _index(tmp_path, 500))
    finally:
        pack_vocab.clear()
    cat = json.loads(files["catalog.json"])
    assert len(cat["my_sounds"]) == 502 and "{sound: <my sound id>, at, gain_db}" in cat["engine"]["sound"]["sfx_forms"]
    assert "## My sounds" in files["CATALOG.md"] and "fahh`" not in files["CATALOG.md"]
    assert len(files["PASTE_SHORT.md"].encode()) <= 30 * 1024
    assert "My sounds: 502 (" in files["PASTE_SHORT.md"]
    committed = json.loads((ROOT / "pack_kit" / "catalog.json").read_text())
    assert committed["my_sounds"] == []          # the checkout has no library: the kit stays deterministic


# ------------------------------------------------------------------ packs
@pytest.fixture
def lib_pack(real_root):
    add_sound(real_root, "chappal-hit", tags=["slipper"])
    add_sound(real_root, "fahh-shout", category="meme", origin={"kind": "copied", "copied_from": "a reel"})
    pack_vocab.clear()
    return real_root


def _sfx(rep):
    eps = episodes(rep)
    return [x for s in eps["hinglish"]["shots"] for x in (s.get("sfx") or [])]


def test_pack_sfx_resolution_order(lib_pack):
    reel = ("lines:\n"
            "  - {speaker: bunty, text: \"Mummy aa gayi!\", emotion: scared, sfx: [{sound: chappal-hit, at: 0.2s, "
            "gain_db: -3dB}, {sound: boom}, {sound: chappal-hitt}, {sound: fahh-shout, at: 1s}, "
            "{sound: builtin.horror.sting}, {sound: builtin.comedy.pop}, {name: slipper-whack}, "
            "{sound: chappal-hit, gain_db: loud}]}\n")
    rep = pack_v3.submit_text(mini(reel))
    assert rep["status"] == "ok", rep["items"]
    sfx = _sfx(rep)
    assert sfx[0] == {"sound": "chappal-hit", "at": "0.2s", "gain_db": -3.0}
    assert sfx[1] == {"name": "boom", "at": "0s"}                         # old packs: {sound: boom} is the preset
    assert sfx[2]["sound"] == "chappal-hit"                                # fuzzy onto a library id
    assert sfx[3] == {"sound": "fahh-shout", "at": "1s"}
    assert sfx[4] == {"sound": "builtin.horror.sting", "at": "0s"}
    assert sfx[5] == {"name": "pop", "at": "0s"}
    assert sfx[6] == {"sound": "chappal-hit", "at": "0s"}                  # gain_db 'loud' dropped (F)
    assert len(sfx) == 7                                                   # slipper-whack: dropped (W)
    msgs = [i for i in rep["items"] if i["code"] == "R03"]
    assert any(i["level"] == "W" and "fahh-shout" in i["msg"] and "cue" in i["msg"] for i in msgs)
    assert any(i["level"] == "F" and "chappal-hitt" in i["msg"] for i in msgs)
    assert any(i["level"] == "W" and "slipper-whack" in i["msg"] and "chappal-hit" in i["msg"] for i in msgs)
    assert any(i["level"] == "F" and "gain_db" in i["msg"] for i in msgs)


def test_vocab_version_changes_with_the_library(real_root):
    pack_vocab.clear()
    v1 = pack_vocab.live().version()
    add_sound(real_root, "new-sound")
    v2 = pack_vocab.live().version()
    assert v1 != v2 and "new-sound" in pack_vocab.live().my_sounds
