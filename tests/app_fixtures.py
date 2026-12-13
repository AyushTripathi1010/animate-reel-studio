"""Shared fixtures for the app tests: a temporary data root and a fake engine package.

Import with:  from app_fixtures import *  (after putting tests/ on sys.path)
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import types
import wave
import zipfile
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LINE_RE = re.compile(r"^\d{2,3}_[a-z0-9_]+$")


def make_fake_engine(data_root: Path) -> dict[str, types.ModuleType]:
    pkg = types.ModuleType("engine")
    pkg.__path__ = []  # mark as package

    # ---- schema
    schema = types.ModuleType("engine.schema")

    class EpisodeError(ValueError):
        pass

    schema.EpisodeError = EpisodeError
    schema.OPTIONS = {"shot_types": ["close-up", "two-shot", "reaction"], "backgrounds": ["burst", "classroom"],
                      "moods": ["idle", "scared", "happy"], "gestures": ["none", "hands-up"],
                      "cameras": ["static", "push-in"], "transitions": ["cut", "fade"],
                      "genres": ["comedy", "horror"], "languages": ["hindi", "hinglish", "english"],
                      "kinds": ["human", "animal"]}

    def load_episode(path):
        p = Path(path)
        text = p.read_text()
        data = json.loads(text) if p.suffix == ".json" else yaml.safe_load(text)
        if not isinstance(data, dict):
            raise EpisodeError("not a mapping")
        data.setdefault("shots", [])
        data.setdefault("id", p.stem)
        return data

    def line_ids(data):
        return [s["id"] for s in data.get("shots") or [] if s.get("speaker")]

    def validate_episode(data, root=None):
        errs = []
        if not isinstance(data.get("id"), str) or not re.match(r"^[a-z0-9_-]+$", data.get("id") or ""):
            errs.append("id: must be a slug")
        if data.get("genre") not in (None, "comedy", "horror"):
            errs.append(f"genre: unknown genre '{data.get('genre')}'")
        shots = data.get("shots")
        if not isinstance(shots, list):
            return errs + ["shots: must be a list"]
        chars = set(data.get("characters") or [])
        for i, s in enumerate(shots):
            if not isinstance(s, dict):
                errs.append(f"shots[{i}]: must be a mapping")
                continue
            if s.get("speaker"):
                if not LINE_RE.match(s.get("id", "")):
                    errs.append(f"shots[{i}]: bad line id '{s.get('id')}'")
                if s["speaker"] not in chars:
                    errs.append(f"shots[{i}]: unknown character '{s['speaker']}'")
        return errs

    def dump_episode(data, path):
        Path(path).write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False))

    def from_txt(path):
        rows = [r.split("|") for r in Path(path).read_text().splitlines() if r.strip()]
        chars = []
        shots = []
        for lid, dlg, dirn in rows:
            sp = lid.split("_", 1)[1]
            chars.append(sp) if sp not in chars else None
            shots.append({"id": lid, "speaker": sp, "dialogue": dlg, "direction": dirn})
        return {"format": 1, "id": Path(path).stem, "title": Path(path).stem, "genre": "comedy",
                "language": "hinglish", "characters": chars, "shots": shots}

    for name, fn in dict(load_episode=load_episode, line_ids=line_ids, validate_episode=validate_episode,
                         dump_episode=dump_episode, from_txt=from_txt).items():
        setattr(schema, name, fn)

    # ---- characters (stored under the test data root)
    chars = types.ModuleType("engine.characters")
    cdir = data_root / "characters"

    def list_characters():
        return sorted(p.stem for p in cdir.glob("*.yaml")) if cdir.exists() else []

    def load_character(cid):
        p = cdir / f"{cid}.yaml"
        if not p.exists():
            raise FileNotFoundError(cid)
        return yaml.safe_load(p.read_text())

    def save_character(d):
        cdir.mkdir(parents=True, exist_ok=True)
        (cdir / f"{d['id']}.yaml").write_text(yaml.safe_dump(d))

    def render_character_png(char, out_png, mood="idle"):
        _png(out_png)

    for name, fn in dict(list_characters=list_characters, load_character=load_character,
                         save_character=save_character, render_character_png=render_character_png).items():
        setattr(chars, name, fn)

    # ---- presets
    presets = types.ModuleType("engine.presets")
    store = {"comedy": {"name": "comedy", "voice_hints": {"scared": "fast and high"}},
             "horror": {"name": "horror", "publish": {"hashtags": ["horror", "#bhoot"]}}}
    presets.list_presets = lambda: sorted(store)
    presets.load_preset = lambda n: dict(store[n]) if n in store else (_ for _ in ()).throw(FileNotFoundError(n))
    presets.save_preset = lambda n, d: store.__setitem__(n, d)

    # ---- render
    render = types.ModuleType("engine.render")
    render.calls = []

    def render_episode(episode, audio_dir, out_mp4, *, censor=True, progress=None, root=None):
        ids = line_ids(episode)
        missing = [i for i in ids if not (Path(audio_dir) / f"{i}.wav").exists()]
        if missing:
            raise FileNotFoundError("missing audio: " + ", ".join(missing))
        for k in range(5):
            if progress:
                progress(k / 5, f"frame {k}")
        Path(out_mp4).write_bytes(b"\x00\x00\x00\x18ftypmp42fake")
        render.calls.append({"censor": censor, "out": str(out_mp4)})
        return {"seconds": 1.0, "censor": censor}

    def render_shot_preview(episode, shot_index, out_png, t=None, root=None):
        _png(out_png)

    render.render_episode = render_episode
    render.render_shot_preview = render_shot_preview

    pkg.schema, pkg.characters, pkg.presets, pkg.render = schema, chars, presets, render
    return {"engine": pkg, "engine.schema": schema, "engine.characters": chars, "engine.presets": presets,
            "engine.render": render}


def _png(path):
    import cairo
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, 8, 8)
    s.write_to_png(str(path))


def write_wav(path: Path, seconds=1.0, amp=0.5, sr=44100, clip=False, freq=220.0):
    t = np.arange(int(seconds * sr)) / sr
    a = amp * np.sin(2 * np.pi * freq * t)
    if clip:
        a = np.clip(a * 3, -1, 1)
    pcm = (np.clip(a, -1, 1) * 32767).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return path


def make_zip(path: Path, entries: dict[str, bytes], symlinks: dict[str, str] | None = None):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
        for name, target in (symlinks or {}).items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o120777 << 16)
            zf.writestr(info, target)
    return path


EPISODE = {"format": 1, "id": "ep1", "title": "Test", "genre": "comedy", "language": "hinglish",
           "characters": ["bunty", "pappu"],
           "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "Arre bhenchod delete kar", "direction": "fast"},
                     {"id": "02_pappu", "speaker": "pappu", "dialogue": "Chill.", "direction": "lazy"},
                     {"id": "03_silent", "type": "reaction", "min_seconds": 2}]}


@pytest.fixture
def data_root(tmp_path, monkeypatch):
    """Temporary data root with the fake engine installed. Yields (root, fake_modules)."""
    fakes = make_fake_engine(tmp_path)
    for k in list(sys.modules):
        if k == "engine" or k.startswith("engine."):
            monkeypatch.delitem(sys.modules, k, raising=False)
    for k, m in fakes.items():
        monkeypatch.setitem(sys.modules, k, m)
    from app.api import main
    main.reset_for_tests(tmp_path)
    (tmp_path / "episodes").mkdir()
    (tmp_path / "voices").mkdir()
    yield tmp_path, fakes
    from app.api.config import PROJECT_DIR
    main.reset_for_tests(PROJECT_DIR)


@pytest.fixture
def client(data_root):
    from fastapi.testclient import TestClient
    from app.api import main
    root, fakes = data_root
    for cid in ("bunty", "pappu"):
        fakes["engine.characters"].save_character({"id": cid, "name": cid.title(), "kind": "human"})
    (root / "episodes" / "ep1.yaml").write_text(yaml.safe_dump(EPISODE))
    with TestClient(main.app) as c:
        c.root = root
        c.fakes = fakes
        yield c


def have_ffmpeg() -> bool:
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
        return True
    except Exception:  # noqa: BLE001
        return False
