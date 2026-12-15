"""Shared fixtures for reel pack v3 tests: a temporary data root with the REAL engine (copies of the tracked
characters, presets, directions and roster, plus a tiny generated voice library). Never touches the checkout."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

from app_fixtures import write_wav

CODE = Path(__file__).resolve().parents[1]
EXAMPLES = CODE / "pack_kit" / "examples"

LIBRARY = [
    ("abhay_young", "male", "young", "casual", "hinglish", "abhay"),
    ("shaunak_young", "male", "young", "casual", "hinglish", "shaunak"),
    ("akshat_young", "male", "young", "casual", "hinglish", "akshat"),
    ("siddhant_professional", "male", "adult", "professional", "hinglish", "siddhant"),
    ("anirban_sage_calm", "male", "mature", "sage", "hindi", "anirban"),
    ("nivedita_young", "female", "young", "casual", "hinglish", "nivedita"),
    ("tanushree_young", "female", "young", "casual", "hinglish", "tanushree"),
    ("jahnavi_professional", "female", "adult", "professional", "hindi", "jahnavi"),
    ("vaidehi_narrator", "female", "mature", "narrator", "hindi", "vaidehi"),
]


def example(name: str) -> str:
    return next(EXAMPLES.glob(f"{name}*.txt")).read_text(encoding="utf-8")


def make_root(root: Path) -> Path:
    for sub in ("characters", "presets", "directions", "roster"):
        (root / sub).mkdir(parents=True, exist_ok=True)
        for p in (CODE / sub).glob("*"):
            if p.is_file() and p.suffix in (".yaml", ".md"):
                shutil.copy(p, root / sub / p.name)
    for sub in ("episodes", "voices/library", "raw", "clean", "converted", "jobs/tmp", "state"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    rows = []
    for lid, g, a, s, lang, persona in LIBRARY:
        write_wav(root / "voices" / "library" / f"{lid}.wav", seconds=0.3)
        rows.append({"id": lid, "name": lid.replace("_", " ").title(), "gender": g, "age": a, "style": s,
                     "language": lang, "persona": persona, "tags": [f"{a}_{g}"], "licence": "test"})
    (root / "voices" / "library" / "library.json").write_text(json.dumps({"version": 1, "voices": rows}))
    (root / "voices" / "_my_voices.json").write_text(json.dumps(["abhay_young"]))
    return root


@pytest.fixture
def real_root(tmp_path, monkeypatch):
    """A data root on the real engine (engine modules not faked)."""
    for k in list(sys.modules):
        if (k == "engine" or k.startswith("engine.")) and not hasattr(sys.modules[k], "__file__"):
            monkeypatch.delitem(sys.modules, k, raising=False)
    root = make_root(tmp_path / "root")
    from app.api import main, pack_vocab
    main.reset_for_tests(root)
    pack_vocab.clear()
    yield root
    from app.api.config import PROJECT_DIR
    main.reset_for_tests(PROJECT_DIR)
    pack_vocab.clear()


@pytest.fixture
def real_client(real_root):
    from fastapi.testclient import TestClient
    from app.api import main
    with TestClient(main.app) as c:
        c.root = real_root
        yield c
