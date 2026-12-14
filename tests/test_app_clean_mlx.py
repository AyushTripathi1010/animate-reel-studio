"""Clean step, MLX engines (dfn, mossformer2): the svara-env protocol through workers/clean_audio.py with a fake
svara python, mlx_enhance.fit, and (REEL_TEST_MLX=1) a real DeepFilterNet run under lab/tools/gpu_lock.py."""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import ROOT, have_ffmpeg  # noqa: E402

sys.path.insert(0, str(ROOT / "workers"))
import mlx_enhance  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg missing")
SR = 48000

FAKE = r'''import json, shutil, sys
from pathlib import Path
worker, engine, items = sys.argv[1:4]
assert Path(worker).name == "mlx_enhance.py", worker
log = Path(r"{log}")
log.write_text(log.read_text() + engine + "\n" if log.exists() else engine + "\n")
print("LOADING", flush=True)
if engine == "{fail_load}":
    print("ERROR could not load " + engine, flush=True)
    sys.exit(2)
print("LOADED 0.1", flush=True)
bad = 0
for it in json.loads(Path(items).read_text()):
    if "bad" in it["id"]:
        bad += 1
        print("ITEM_ERROR " + it["id"] + " model said no", flush=True)
        continue
    shutil.copyfile(it["src"], it["dest"])
    print("OK " + it["id"] + " 0.01", flush=True)
sys.exit(1 if bad else 0)
'''


def fake_svara(tmp_path: Path, fail_load: str = "") -> tuple[Path, Path]:
    log = tmp_path / "engines.log"
    py = tmp_path / "fake_svara.py"
    py.write_text(FAKE.replace("{log}", str(log)).replace("{fail_load}", fail_load))
    sh = tmp_path / "svara_python"
    sh.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{py}' \"$@\"\n")
    sh.chmod(sh.stat().st_mode | stat.S_IEXEC)
    return sh, log


def take(sr=SR, seconds=1.0):
    t = np.arange(int(seconds * sr)) / sr
    x = 0.2 * np.sin(2 * np.pi * 220 * t)
    return np.concatenate([np.zeros(sr // 4), x, np.zeros(sr // 4)]).astype(np.float32)


def cfg(engine):
    from app.api.config import CLEAN_DEFAULTS as D
    return {"engine": engine, "highpass_hz": D["highpass_hz"], "peak_dbfs": D["peak_dbfs"],
            "max_gain_db": D["max_gain_db"], "sample_rate": D["sample_rate"], "trim": dict(D["trim"])}


def run(tmp_path, items, *extra):
    f = tmp_path / "items.json"
    f.write_text(json.dumps(items))
    r = subprocess.run([sys.executable, str(ROOT / "workers" / "clean_audio.py"), str(f), *map(str, extra)],
                       capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout


@needs_ffmpeg
def test_dfn_and_mossformer2_one_process_per_model(tmp_path):
    src = tmp_path / "in.wav"
    sf.write(src, take(), SR)
    py, log = fake_svara(tmp_path)
    items = [{"id": "01_a", "src": str(src), "dest": str(tmp_path / "a.wav"), "cfg": cfg("dfn")},
             {"id": "02_b", "src": str(src), "dest": str(tmp_path / "b.wav"), "cfg": cfg("dfn")},
             {"id": "03_w", "src": str(src), "dest": str(tmp_path / "c.wav"), "cfg": cfg("mossformer2")},
             {"id": "04_bad", "src": str(src), "dest": str(tmp_path / "d.wav"), "cfg": cfg("dfn")}]
    code, out = run(tmp_path, items, "--svara-python", py)
    assert code == 1, out
    assert "OK 01_a" in out and "OK 02_b" in out and "OK 03_w" in out and " dfn " in out
    assert "ITEM_ERROR 04_bad model said no" in out and "SUMMARY ok=3 failed=1" in out
    assert log.read_text().split() == ["dfn", "mossformer2"]                       # each model loaded once
    assert sf.info(tmp_path / "a.wav").samplerate == 44100


@needs_ffmpeg
def test_dfn_load_failure_fails_only_its_takes(tmp_path):
    src = tmp_path / "in.wav"
    sf.write(src, take(), SR)
    py, _ = fake_svara(tmp_path, fail_load="dfn")
    items = [{"id": "01_a", "src": str(src), "dest": str(tmp_path / "a.wav"), "cfg": cfg("dfn")},
             {"id": "02_off", "src": str(src), "dest": str(tmp_path / "b.wav"), "cfg": cfg("off")}]
    code, out = run(tmp_path, items, "--svara-python", py)
    assert code == 1 and "OK 02_off" in out
    assert "ITEM_ERROR 01_a DeepFilterNet worker stopped (exit 2)" in out


@needs_ffmpeg
def test_dfn_without_svara_env(tmp_path):
    src = tmp_path / "in.wav"
    sf.write(src, take(), SR)
    code, out = run(tmp_path, [{"id": "01_a", "src": str(src), "dest": str(tmp_path / "a.wav"), "cfg": cfg("dfn")}],
                    "--svara-python", tmp_path / "nope")
    assert code == 1 and "svara-env is not installed (needed for DeepFilterNet)" in out


def test_fit_pads_and_crops():
    assert mlx_enhance.fit(np.ones(5), 8).tolist() == [1, 1, 1, 1, 1, 0, 0, 0]
    assert mlx_enhance.fit(np.ones((1, 10)), 4).shape == (4,)
    assert mlx_enhance.fit(np.ones(3), 3).dtype == np.float32


def test_mlx_enhance_usage():
    assert mlx_enhance.main(["nope", "x.json"]) == 2
    assert mlx_enhance.main(["dfn"]) == 2


def test_mossformer2_wrapper_delegates(monkeypatch):
    import mossformer2_enhance
    seen = []
    monkeypatch.setattr(mossformer2_enhance.mlx_enhance, "main", lambda argv: seen.append(argv) or 0)
    assert mossformer2_enhance.main(["items.json"]) == 0
    assert seen == [["mossformer2", "items.json"]]


SVARA_PY = Path(os.environ.get("REEL_SVARA_PYTHON") or ROOT / "svara-env" / "bin" / "python")
GPU_LOCK = Path(os.environ.get("REEL_TEST_GPU_LOCK") or ROOT / "lab" / "tools" / "gpu_lock.py")


@pytest.mark.skipif(os.environ.get("REEL_TEST_MLX") != "1", reason="real model run: set REEL_TEST_MLX=1")
def test_real_dfn_smoke(tmp_path):
    """One real DeepFilterNet3 pass on a 1.5 s take (svara-env, HF cache), held under the GPU lock."""
    py = SVARA_PY
    if not py.exists() or not GPU_LOCK.exists():
        pytest.skip("svara-env or lab/tools/gpu_lock.py missing")
    rng = np.random.default_rng(0)
    x = take() + 0.02 * rng.standard_normal(len(take())).astype(np.float32)
    src, dest = tmp_path / "in.wav", tmp_path / "out.wav"
    sf.write(src, x, SR)
    items = tmp_path / "items.json"
    items.write_text(json.dumps([{"id": "01_x", "src": str(src), "dest": str(dest)}]))
    r = subprocess.run(["python3", str(GPU_LOCK), str(py), str(ROOT / "workers" / "mlx_enhance.py"), "dfn",
                        str(items)], capture_output=True, text=True, timeout=600)
    assert r.returncode == 0 and "OK 01_x" in r.stdout, r.stdout + r.stderr
    y, sr = sf.read(dest)
    assert sr == SR and len(y) == len(x)
    silence = slice(0, SR // 5)
    assert np.sqrt(np.mean(y[silence] ** 2)) < np.sqrt(np.mean(x[silence] ** 2)) / 2   # the hiss went down
