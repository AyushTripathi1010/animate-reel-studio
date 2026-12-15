"""pack_kit/: generated files are up to date (tools/export_catalog.py), kit invariants, and the UI flow."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
KIT = ROOT / "pack_kit"
for p in (str(ROOT / "app" / "ui"), str(ROOT), os.path.dirname(__file__), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)


def _tracked_root(tmp: Path) -> Path:
    """A data root with only the files git tracks (runtime characters a user imported are not part of the kit)."""
    try:
        out = subprocess.run(["git", "ls-files", "characters", "presets", "directions", "roster", "locations"],
                             cwd=ROOT, capture_output=True, text=True, timeout=30)
        # design reference images (characters/design/<id>_ref.png) are tracked since the G15 Chanakya design commit
        files = [f for f in out.stdout.splitlines() if f.endswith((".yaml", ".md"))
                 or (f.startswith("characters/design/") and f.endswith((".png", ".jpg", ".jpeg", ".webp")))] \
            if out.returncode == 0 else []
        # engine data not committed yet (presets, engine locations); user pack data is gitignored (locations/_user)
        new = subprocess.run(["git", "ls-files", "--others", "--exclude-standard", "presets", "locations"],
                             cwd=ROOT, capture_output=True, text=True, timeout=30)
        if files and new.returncode == 0:
            files += [f for f in new.stdout.splitlines() if f.endswith(".yaml") and f not in files]
    except (OSError, subprocess.TimeoutExpired):
        files = []
    if not files:
        pytest.skip("git ls-files unavailable")
    for f in files:
        dest = tmp / f
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / f, dest)
    return tmp


def test_generated_kit_files_are_up_to_date(tmp_path, monkeypatch):
    import export_catalog
    from app.api import pack_vocab
    from app.api.config import settings
    monkeypatch.setattr(settings, "root", settings.root)
    monkeypatch.setenv("REEL_STUDIO_ROOT", str(settings.root))
    root = _tracked_root(tmp_path / "root")
    try:
        files = export_catalog.build(root, None, root / "characters" / "design")   # voices / design: carried over
    finally:
        pack_vocab.clear()
    stale = [rel for rel, text in files.items() if (KIT / rel).read_text(encoding="utf-8") != text]
    assert not stale, f"pack_kit out of date: {stale} (run python tools/export_catalog.py)"


def test_kit_invariants():
    readme = (KIT / "README.md").read_text().strip().splitlines()
    assert len([ln for ln in readme if ln[:2] in {f"{i}." for i in range(1, 10)}]) == 5
    assert len((KIT / "PASTE_SHORT.md").read_bytes()) <= 30 * 1024
    prompt = (KIT / "PROMPT.md").read_text()
    for must in ("%% REELPACK BEGIN v3 %%", "%% FILE: pack.yaml %%", "%% REELPACK END %%", "at most 3",
                 'If your answer is cut off and I write "continue"', "REEL STUDIO FIX REQUEST",
                 "Never draw characters", "IMAGE <location>/<layer>"):
        assert must.lower() in prompt.lower(), must
    cat = json.loads((KIT / "catalog.json").read_text())
    md = (KIT / "CATALOG.md").read_text()
    for c in cat["characters"]:
        assert (KIT / c["page"]).exists() and f"]({c['page']})" in md
    chan = (KIT / "characters" / "chanakya.md").read_text()
    for v in ("calm", "gentle-smile", "smile", "knowing-smirk", "stern", "meditative", "standing-scroll",
              "reading-scroll", "seated-stone", "padmasana", "scroll"):
        assert v in chan
    assert "## Design notes" in chan
    for f in ("FIX_LOOP.md", "IMAGE_GUIDE.md", "CHANGELOG.md", "PASTE_INTO_AI.md"):
        assert (KIT / f).stat().st_size > 200
    # the canonical Chanakya design (characters/design/chanakya.md + its reference image) is tracked since G15:
    # its page carries the design notes and names the reference image
    if (ROOT / "characters" / "design" / "chanakya_ref.png").exists():
        assert "characters/design/chanakya_ref.png" in chan


# ---------------------------------------------------------------- UI: Paste pack dialog
REPORT = {"pending_id": "0123456789abcdef", "pack_id": "mini", "title": "Mini", "status": "fixable",
          "summary": "2 reels · 1 new character · 0 new locations · 1 fixes · 1 warnings · 1 errors",
          "reels": [{"key": "a", "ids": ["a"], "status": "ok"}, {"key": "b", "ids": ["b"], "status": "error"}],
          "characters_new": [{"id": "golu", "name": "Golu", "voice_name": "Akshat"}], "locations_new": [],
          "slots": [], "upgrades": 2, "items": [{"level": "E", "code": "S01", "where": "reels/b.yaml", "msg": "x"}],
          "fix_request": "REEL STUDIO FIX REQUEST · pack mini · attempt 1", "pack_id_clash": None,
          "already_imported": False, "counts": {"E": 1, "F": 1, "W": 1, "I": 0}}


def test_paste_pack_dialog_checks_and_applies_n_of_m(monkeypatch):
    from streamlit.testing.v1 import AppTest

    from studio_ui import api
    from tests.e2e import fake_api
    from test_ui_studio import _route
    calls = []
    base = _route(fake_api.make_app(fake_api.Fake("record")))

    def transport(method, path, *, timeout=60, **kw):
        calls.append((method, path, kw.get("json")))
        if path == "/api/packs/check":
            return 200, "application/json", json.dumps(REPORT).encode()
        if path == "/api/packs/apply":
            return 200, "application/json", json.dumps({"ok": True, "episodes": ["a"], "warnings": []}).encode()
        if path.startswith("/api/pack-kit/"):
            return 200, "application/json", json.dumps({"text": "PROMPT"}).encode()
        return base(method, path, timeout=timeout, **kw)
    monkeypatch.setattr(api, "transport", transport)
    at = AppTest.from_file(str(ROOT / "app" / "ui" / "Home.py"), default_timeout=30)
    at.run()
    at.session_state["dialog"] = {"name": "ai_pack", "ep": "demo"}
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    at.text_area(key="ap_text").set_value("%% REELPACK BEGIN v3 %%\n...")
    next(b for b in at.button if b.key == "ap_go").click()
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    apply_btn = next(b for b in at.button if b.key == "ap_apply")
    assert apply_btn.label == "Apply 1 of 2"
    apply_btn.click()
    at.run()
    body = next(j for m, p, j in calls if p == "/api/packs/apply")
    assert body == {"pending_id": "0123456789abcdef", "mode": "new", "reels": ["a"]}
    assert "dialog" not in at.session_state
