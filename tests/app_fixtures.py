"""Shared fixtures for the app tests: a temporary data root and a fake engine package.

Import with:  from app_fixtures import *  (after putting tests/ on sys.path)
"""
from __future__ import annotations

import json
import os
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
os.environ["REEL_DIRECTOR"] = "0"  # no background Director thread in tests: they call director.tick(now)
os.environ.setdefault("REEL_ALLOWED_HOSTS", "testserver")  # TestClient's Host header (the API is local-only)
# no MLX cleaners (DeepFilterNet / MossFormer2) in tests, whatever this machine has: clean_cfg falls back to
# iso / afftdn. Tests of the dfn branch monkeypatch pipeline.ml_cleaners.
os.environ["REEL_ML_CLEANERS"] = ""
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

LINE_RE = re.compile(r"^\d{2,3}_[a-z0-9_]+$")

from engine.schema import infer_style as REAL_INFER_STYLE  # noqa: E402  (the fake engine shares the real style rule)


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
                         dump_episode=dump_episode, from_txt=from_txt, infer_style=REAL_INFER_STYLE).items():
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
    presets.CRAFT_VERSION = 2               # IMPROVEMENTS.md S1: what New reel writes (the real engine's value)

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


@pytest.fixture
def installed_envs(tmp_path, monkeypatch):
    """The model environments (app-env, Svara, Seed-VC) read as installed, wherever the code is checked out: a
    git worktree or a fresh clone has none of them (they are local installs, never committed)."""
    from app.api import config
    envs = tmp_path / "_envs"
    for name in ("app_python", "svara_python", "seedvc_python"):
        p = envs / name / "bin" / "python"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("")
        monkeypatch.setattr(config.Settings, name, property(lambda self, p=p: p))
    (envs / "seed-vc").mkdir()
    (envs / "seed-vc" / "inference.py").write_text("")
    monkeypatch.setattr(config.Settings, "seedvc_dir", property(lambda self: envs / "seed-vc"))
    ck = envs / "seed-vc" / "checkpoints"
    for hub, repo in ((envs / "hub", "mlx-community/svara-tts-v1"), (ck, "Plachta/Seed-VC"), (ck, "funasr/campplus"),
                      (ck / "hf_cache", "nvidia/bigvgan_v2_22khz_80band_256x"),
                      (ck / "hf_cache", "openai/whisper-small")):
        snap = hub / ("models--" + repo.replace("/", "--")) / "snapshots" / "x"
        snap.mkdir(parents=True)
        (snap / "model").write_text("")
    monkeypatch.setenv("HF_HUB_CACHE", str(envs / "hub"))
    from app.api import pipeline
    pipeline.clear_setup_cache()
    return envs


def have_ffmpeg() -> bool:
    try:
        subprocess.run(["ffmpeg", "-version"], capture_output=True, check=True)
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------------ studio pipeline / director helpers
FAKE_CONVERT = r'''#!{py}
import json, os, shutil, sys, time
from pathlib import Path
CTL = Path(r"{ctl}")
items = json.load(open(sys.argv[2]))
with open(CTL / "convert_calls.jsonl", "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "items": items}}) + "\n")
print("LOADING", flush=True)
print("LOADED 0.0", flush=True)
bad = 0
for i, it in enumerate(items):
    print(f"PROGRESS {{i}}/{{len(items)}} {{it['id']}}", flush=True)
    while (CTL / "hold_convert").exists():
        time.sleep(0.02)
    if (CTL / "fail_convert").exists():
        print(f"ITEM_ERROR {{it['id']}} MPS backend out of memory", flush=True)
        bad += 1
        continue
    os.makedirs(os.path.dirname(it["dest"]), exist_ok=True)
    shutil.copy(it["source"], it["dest"])
    print(f"OK {{it['id']}} 0.0", flush=True)
    if (CTL / "die_after_one").exists():
        os.kill(os.getpid(), 9)
print("SUMMARY", flush=True)
sys.exit(1 if bad else 0)
'''

FAKE_CLEAN = r'''import json, os, shutil, signal, sys, time
from pathlib import Path
CTL = Path(r"{ctl}")
items = json.load(open(sys.argv[1]))
with open(CTL / "clean_calls.jsonl", "a") as f:
    f.write(json.dumps(items) + "\n")
term = []
if (CTL / "finish_on_term").exists():   # like a real worker caught mid-item: it still finishes that item
    signal.signal(signal.SIGTERM, lambda *a: term.append(1))
bad = 0
for i, it in enumerate(items):
    if term:
        sys.exit(143)
    print(f"PROGRESS {{i}}/{{len(items)}} {{it['id']}}", flush=True)
    while (CTL / "hold_clean").exists() and not term:
        time.sleep(0.02)
    if (CTL / "fail_clean").exists():
        print(f"ITEM_ERROR {{it['id']}} cannot clean", flush=True)
        bad += 1
        continue
    os.makedirs(os.path.dirname(it["dest"]), exist_ok=True)
    shutil.copy(it["src"], it["dest"])
    print(f"OK {{it['id']}} 0.0", flush=True)
sys.exit(1 if bad else 0)
'''


class FakeWorkers:
    """Stand-in clean + Seed-VC workers that speak the real protocol. Control files in .ctl:
    hold_convert / hold_clean (block while present), fail_convert / fail_clean, die_after_one (kill -9),
    finish_on_term (the cleaner finishes the item it is on after SIGTERM, then exits)."""

    def __init__(self, base: Path):
        self.ctl = base / "ctl"
        self.ctl.mkdir(parents=True, exist_ok=True)
        self.seedvc = base / "seedvc"
        (self.seedvc / ".venv" / "bin").mkdir(parents=True, exist_ok=True)
        (self.seedvc / "inference.py").write_text("")
        (self.seedvc / "inference_v2.py").write_text("")
        self.convert_py = self.seedvc / ".venv" / "bin" / "python"
        self.convert_py.write_text(FAKE_CONVERT.format(py=sys.executable, ctl=self.ctl))
        self.convert_py.chmod(0o755)
        self.clean_py = base / "fake_clean.py"
        self.clean_py.write_text(FAKE_CLEAN.format(ctl=self.ctl))

    def set(self, name: str, on: bool = True):
        p = self.ctl / name
        p.touch() if on else p.unlink(missing_ok=True)

    def calls(self, kind: str) -> list:
        p = self.ctl / f"{kind}_calls.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []


@pytest.fixture
def fake_workers(client, tmp_path, monkeypatch):
    from app.api import pipeline, tasks
    from app.api.config import settings
    fw = FakeWorkers(tmp_path / "fakeworkers")
    monkeypatch.setattr(type(settings), "seedvc_dir", property(lambda s: fw.seedvc))
    monkeypatch.setattr(type(settings), "seedvc_python", property(lambda s: fw.convert_py))
    monkeypatch.setattr(type(settings), "iso_bin", property(lambda s: tmp_path / "no_iso"))
    monkeypatch.setattr(type(settings), "indic_ckpt_dir", property(lambda s: tmp_path / "no_indic"))
    monkeypatch.setattr(tasks, "clean_command", lambda items_file: [sys.executable, fw.clean_py, items_file])
    monkeypatch.setattr(pipeline, "setup_state", lambda: {"ready": True, "items": []})
    yield fw
    for f in fw.ctl.glob("*"):  # release anything still held so worker threads finish
        if f.suffix != ".jsonl":
            f.unlink(missing_ok=True)


def wait_idle(timeout: float = 10.0, episode: str | None = None) -> None:
    """Wait until no job is active (finish listeners included)."""
    import time as _t
    from app.api import runtime
    end = _t.time() + timeout
    while _t.time() < end:
        if not runtime.jobs().list(episode=episode, active_only=True, limit=500):
            return
        _t.sleep(0.02)
    raise AssertionError(f"jobs still active: {runtime.jobs().list(episode=episode, active_only=True)}")


def wait_job_done(jid: str, timeout: float = 10.0) -> dict:
    from app.api import runtime
    return runtime.jobs().wait(jid, timeout)


def lock_voices(c, *cids, make=True):
    root = c.root
    for cid in cids:
        if make and not (root / "voices" / f"{cid}.wav").exists():
            # a different tone per character: two characters of one reel can never share a voice (409)
            write_wav(root / "voices" / f"{cid}.wav", freq=300 + 7 * (sum(map(ord, cid)) % 60))
        r = c.post(f"/api/characters/{cid}/voice/lock", json={"locked": True})
        assert r.status_code == 200, r.text


def record(root: Path, lid: str, ep: str = "ep1", **kw) -> Path:
    kw.setdefault("freq", 180 + 7 * (sum(map(ord, lid)) % 50))
    return write_wav(root / "raw" / ep / f"{lid}.wav", **kw)


def make_fresh(ep: str, lids: list[str] | None = None) -> None:
    """Write cleaned + converted audio with the exact records the real jobs would write."""
    import shutil as _sh
    from app.api import records, store, tasks
    data = store.load_episode(ep)
    for it in tasks.plan_clean(ep, data, lids):
        Path(it["dest"]).parent.mkdir(parents=True, exist_ok=True)
        _sh.copy(it["src"], it["dest"])
        records.write_record(Path(it["dest"]), it["fp"])
    plan = tasks.plan_convert(ep, data, lids, force=False, only_usable=True)
    for it in plan["todo"]:
        Path(it["dest"]).parent.mkdir(parents=True, exist_ok=True)
        _sh.copy(it["source"], it["dest"])
        records.write_record(Path(it["dest"]), it["fp"])


def render_now(ep: str, variants=("uncensored", "clean")) -> dict:
    from app.api import runtime, tasks
    j = runtime.jobs().submit("render", tasks.render_job(ep, list(variants)), queue_name="render", episode=ep)
    return runtime.jobs().wait(j["id"], 10)
