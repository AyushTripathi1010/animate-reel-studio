"""Clean step: workers/clean_audio.py (real worker, ffmpeg engines; iso when it is built) and clean_job."""
import json
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import ROOT, client, data_root, have_ffmpeg, lock_voices, record, wait_idle  # noqa: E402,F401

sys.path.insert(0, str(ROOT / "workers"))
import clean_audio  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg missing")
ISO = ROOT / "tools" / "iso" / "iso"
SR = 48000


def take(seconds_silence=0.5, seconds_voice=1.0, amp=0.1, noise=0.002, sr=SR, seed=0):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds_voice * sr)) / sr
    voice = amp * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
    pad = np.zeros(int(seconds_silence * sr))
    x = np.concatenate([pad, voice, pad]).astype(np.float32)
    return x + noise * rng.standard_normal(len(x)).astype(np.float32)


def cfg(engine="afftdn", **kw):
    from app.api.config import CLEAN_DEFAULTS as D
    c = {"engine": engine, "highpass_hz": D["highpass_hz"], "peak_dbfs": D["peak_dbfs"],
         "max_gain_db": D["max_gain_db"], "sample_rate": D["sample_rate"], "trim": dict(D["trim"]),
         "afftdn_nr": 10, "afftdn_nf": -50, "iso_mix": 100}
    c.update(kw)
    return c


# ------------------------------------------------------------------ pure steps
def test_trim_keeps_pre_and_post_roll():
    x = take()
    y, a, b = clean_audio.trim(x, SR, cfg()["trim"])
    assert 0.3 < a < 0.45 and 0.25 < b < 0.4             # 0.5 s silence minus 120 ms / 200 ms (+ window)
    assert abs(len(y) / SR - (len(x) / SR - a - b)) < 1e-6


def test_trim_leaves_all_noise_alone():
    x = (0.001 * np.random.default_rng(1).standard_normal(SR)).astype(np.float32)
    y, a, b = clean_audio.trim(x, SR, cfg()["trim"])
    assert a == 0 and len(y) >= len(x) * 0.5


def test_peak_normalise_caps_gain():
    x = take(amp=0.5)
    y, g = clean_audio.normalise_peak(x, -3.0, 12.0)
    assert abs(20 * np.log10(np.abs(y).max()) + 3.0) < 0.01
    quiet = take(amp=0.01, noise=0)
    y, g = clean_audio.normalise_peak(quiet, -3.0, 12.0)
    assert g == 12.0 and np.abs(y).max() < 0.05          # whispers are not blown up past +12 dB
    assert clean_audio.normalise_peak(np.zeros(10, np.float32), -3, 12)[1] == 0.0


def test_align_removes_latency():
    rng = np.random.default_rng(3)
    env = np.repeat(rng.uniform(0, 1, 40) > 0.4, SR // 20).astype(np.float32)   # syllable-like bursts
    x = (0.2 * rng.standard_normal(len(env)) * env).astype(np.float32)
    lag = int(0.056 * SR)
    delayed = np.concatenate([np.zeros(lag, np.float32), x * 0.7, np.zeros(SR // 4, np.float32)])
    y, found = clean_audio.align(x, delayed, SR)
    assert found == lag and len(y) == len(x)
    assert np.corrcoef(y, x)[0, 1] > 0.99


def test_align_falls_back_to_reported_latency_when_ambiguous():
    t = np.arange(SR) / SR
    x = np.sin(2 * np.pi * 200 * t).astype(np.float32)       # periodic: every period looks like a match
    y, found = clean_audio.align(x, np.concatenate([np.zeros(100, np.float32), x]), SR, fallback=100)
    assert found == 100 and len(y) == len(x)


# ------------------------------------------------------------------ real worker
def run_worker(tmp_path, items, *extra):
    f = tmp_path / "items.json"
    f.write_text(json.dumps(items))
    r = subprocess.run([sys.executable, str(ROOT / "workers" / "clean_audio.py"), str(f), *map(str, extra)],
                       capture_output=True, text=True, timeout=120)
    return r.returncode, r.stdout


@needs_ffmpeg
@pytest.mark.parametrize("engine", ["afftdn", "off"])
def test_worker_ffmpeg_engines(tmp_path, engine):
    src = tmp_path / "in.wav"
    sf.write(src, take(amp=0.3), SR)
    dest = tmp_path / "out" / "01_x.wav"
    code, out = run_worker(tmp_path, [{"id": "01_x", "src": str(src), "dest": str(dest), "cfg": cfg(engine)}])
    assert code == 0 and f"OK 01_x" in out and "SUMMARY ok=1 failed=0" in out, out
    info = sf.info(dest)
    assert (info.samplerate, info.channels, info.subtype) == (44100, 1, "PCM_16")
    y, _ = sf.read(dest)
    assert abs(20 * np.log10(np.abs(y).max()) + 3.0) < 0.3      # peak -3 dBFS
    assert 1.2 < len(y) / 44100 < 1.6                         # silence trimmed (2 s -> ~1.3 s)
    assert not list(dest.parent.glob("*.part.wav"))


@needs_ffmpeg
def test_worker_reports_item_errors(tmp_path):
    src = tmp_path / "in.wav"
    sf.write(src, take(), SR)
    items = [{"id": "01_ok", "src": str(src), "dest": str(tmp_path / "a.wav"), "cfg": cfg("afftdn")},
             {"id": "02_gone", "src": str(tmp_path / "nope.wav"), "dest": str(tmp_path / "b.wav"), "cfg": cfg()},
             {"id": "03_iso", "src": str(src), "dest": str(tmp_path / "c.wav"), "cfg": cfg("iso")},
             {"id": "04_moss", "src": str(src), "dest": str(tmp_path / "d.wav"), "cfg": cfg("mossformer2")}]
    code, out = run_worker(tmp_path, items, "--iso", tmp_path / "no_iso", "--svara-python", tmp_path / "no_py")
    assert code == 1 and "OK 01_ok" in out
    assert "ITEM_ERROR 02_gone" in out and "ITEM_ERROR 03_iso" in out and "ITEM_ERROR 04_moss" in out
    assert "svara-env is not installed" in out
    assert run_worker(tmp_path, "not a list")[0] != 0


@needs_ffmpeg
@pytest.mark.skipif(not ISO.exists(), reason="tools/iso/iso not built (setup.sh iso)")
def test_worker_iso_latency_is_removed(tmp_path):
    src = tmp_path / "in.wav"
    sf.write(src, take(amp=0.2, noise=0.01), SR)
    dest = tmp_path / "iso.wav"
    code, out = run_worker(tmp_path, [{"id": "01_x", "src": str(src), "dest": str(dest), "cfg": cfg("iso", iso_mix=70)}],
                           "--iso", ISO)
    assert code == 0, out
    line = next(l for l in out.splitlines() if l.startswith("OK 01_x"))
    assert "latency=" in line
    ms = int(line.split("latency=")[1].split("ms")[0])
    assert 0 <= ms < 150
    assert sf.info(dest).samplerate == 44100


# ------------------------------------------------------------------ clean_job through the API plumbing
@needs_ffmpeg
def test_clean_job_writes_records_and_caches(client, monkeypatch, tmp_path):
    from app.api import pipeline, records, runtime, store, tasks
    from app.api.config import settings
    monkeypatch.setattr(type(settings), "iso_bin", property(lambda s: tmp_path / "no_iso"))
    monkeypatch.setattr(type(settings), "app_python", property(lambda s: Path(sys.executable)))
    record(client.root, "01_bunty", amp=0.3)
    data = store.load_episode("ep1")
    items = tasks.plan_clean("ep1", data)
    assert [i["id"] for i in items] == ["01_bunty"] and items[0]["cfg"]["engine"] == "afftdn"
    assert tasks.clean_queue(items) == "audio"
    j = runtime.jobs().submit("clean", tasks.clean_job("ep1", items), queue_name="audio", episode="ep1",
                              params={"lines": ["01_bunty"]})
    d = runtime.jobs().wait(j["id"], 60)
    assert d["status"] == "done" and d["result"]["cleaned"] == ["01_bunty"], d
    rec = records.read_record(store.clean_path("ep1", "01_bunty"))
    assert rec["cfg_hash"] == pipeline.clean_cfg_hash(items[0]["cfg"]) and rec["engine"] == "afftdn"
    assert pipeline.line_state("ep1", data["shots"][0])["clean"] == "fresh"
    assert tasks.plan_clean("ep1", data)[0]["fp"] == items[0]["fp"]       # same input, same fingerprint
    # the audio endpoint serves the cleaned take
    assert client.get("/api/episodes/ep1/audio/clean/01_bunty").status_code == 200
    # mossformer2 goes on the gpu queue
    assert tasks.clean_queue([{"cfg": {"engine": "mossformer2"}}]) == "gpu"


def test_clean_job_failure_lists_lines(client, monkeypatch, tmp_path):
    from app.api import runtime, store, tasks
    record(client.root, "01_bunty")
    script = tmp_path / "boom.py"
    script.write_text("import sys; print('ITEM_ERROR 01_bunty bad audio', flush=True); sys.exit(1)\n")
    monkeypatch.setattr(tasks, "clean_command", lambda f: [sys.executable, script, f])
    items = tasks.plan_clean("ep1", store.load_episode("ep1"))
    j = runtime.jobs().submit("clean", tasks.clean_job("ep1", items), queue_name="audio", episode="ep1")
    d = runtime.jobs().wait(j["id"], 20)
    assert d["status"] == "failed" and "01_bunty" in d["message"] and "bad audio" in d["message"]
    assert d["result"]["failed"] == {"01_bunty": "bad audio"}
    assert not list((client.root / "jobs" / "tmp").glob("clean_*"))       # temp dir removed


# ------------------------------------------------------------------ review regressions: quiet whispers
def whisper_take(level_dbfs=-62.0, noise_dbfs=-80.0, pad=0.6, speech=3.0, sr=SR, seed=1):
    """Breathy noise syllables (4 per second, one stressed in the middle, soft edges) at an RMS of
    `level_dbfs` over a `noise_dbfs` floor."""
    rng = np.random.default_rng(seed)
    n = int(speech * sr)
    t = np.arange(n) / sr
    strength = np.array([0.3, 0.25, 0.4, 0.3, 0.5, 1.0, 0.6, 0.35, 0.25, 0.3, 0.2, 0.25])
    k = np.minimum((t * 4).astype(int), len(strength) - 1)
    env = strength[k] * (0.3 + 0.7 * np.abs(np.sin(np.pi * 4 * t)))
    breath = rng.standard_normal(n) * env
    breath *= 10 ** (level_dbfs / 20) / np.sqrt(np.mean(breath ** 2))
    p = np.zeros(int(pad * sr))
    x = np.concatenate([p, breath, p])
    return (x + 10 ** (noise_dbfs / 20) * rng.standard_normal(len(x))).astype(np.float32)


def test_trim_keeps_a_quiet_whisper_whole():
    """A whisper normalising cannot lift past -45 dBFS (gain capped at +12 dB) used to lose all but its
    loudest syllable: the threshold now follows the take's own level."""
    from app.api.config import CLEAN_DEFAULTS as D
    x = whisper_take()
    y, gain = clean_audio.normalise_peak(x, D["peak_dbfs"], D["max_gain_db"])
    assert gain == pytest.approx(D["max_gain_db"])                # quiet: the gain cap applies
    out, cut_a, cut_b = clean_audio.trim(y, SR, D["trim"])
    assert len(out) / SR >= 3.0                                     # every syllable kept (was 0.5 s)
    assert cut_a <= 0.6 and cut_b <= 0.6


def test_trim_still_cuts_silence_around_a_normal_take():
    from app.api.config import CLEAN_DEFAULTS as D
    x = take(seconds_silence=1.0, seconds_voice=1.0, amp=0.3, noise=0.0005)
    out, cut_a, cut_b = clean_audio.trim(x, SR, D["trim"])
    assert 0.75 <= cut_a <= 1.0 and 0.65 <= cut_b <= 1.0
    assert 1.0 <= len(out) / SR <= 1.45


def test_trim_does_not_cut_when_most_of_the_speech_would_go():
    """Safety net: a lone loud click in a quiet take would set the threshold; nothing is cut instead."""
    x = whisper_take(level_dbfs=-50.0, noise_dbfs=-75.0)
    x[int(0.62 * SR):int(0.62 * SR) + 300] = 0.9                    # a click at the start
    out, cut_a, cut_b = clean_audio.trim(x, SR, {"window_ms": 30, "floor_dbfs": -45.0, "floor_rel_db": 10.0,
                                                 "above_noise_db": 10.0, "min_keep": 0.6, "pre_ms": 120,
                                                 "post_ms": 200})
    assert (cut_a, cut_b) == (0.0, 0.0) and len(out) == len(x)


@needs_ffmpeg
def test_worker_keeps_a_quiet_whisper(tmp_path):
    src = tmp_path / "w.wav"
    sf.write(str(src), whisper_take(level_dbfs=-60.0), SR, subtype="PCM_16")
    items = tmp_path / "items.json"
    items.write_text(json.dumps([{"id": "01_w", "src": str(src), "dest": str(tmp_path / "out.wav"),
                                  "cfg": cfg("afftdn", afftdn_nr=6)}]))
    r = subprocess.run([sys.executable, str(ROOT / "workers" / "clean_audio.py"), str(items)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    info = sf.info(str(tmp_path / "out.wav"))
    assert info.duration >= 3.0


SEEDVC_PY = ROOT / "seed-vc" / ".venv" / "bin" / "python"


@pytest.mark.skipif(not SEEDVC_PY.exists(), reason="seed-vc/.venv (librosa) missing")
def test_whisperize_has_no_burst_after_silence(tmp_path):
    """LPC whisperisation: the first frame after digital silence (and the file start) was divided by ~0 and
    became a noise burst that set the peak, leaving the whisper reference ~14 dB too quiet."""
    sr = 22050
    rng = np.random.default_rng(3)
    t = np.arange(int(0.8 * sr)) / sr
    voiced = (0.3 * np.sign(np.sin(2 * np.pi * 140 * t)) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))).astype(np.float32)
    voiced += 0.01 * rng.standard_normal(len(voiced)).astype(np.float32)
    gap = np.zeros(int(0.3 * sr), np.float32)
    x = np.concatenate([voiced, gap, voiced, gap, voiced])          # starts at sample 0, digital silence gaps
    src, out = tmp_path / "v.wav", tmp_path / "w.wav"
    sf.write(str(src), x, sr, subtype="PCM_16")
    r = subprocess.run([str(SEEDVC_PY), str(ROOT / "workers" / "whisperize.py"), str(src), str(out)],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stdout + r.stderr
    y, _ = sf.read(str(out), dtype="float32")
    rms = float(np.sqrt(np.mean(y[np.abs(y) > 1e-4] ** 2)))
    crest_db = 20 * np.log10(np.abs(y).max() / rms)
    assert crest_db < 22, crest_db                                    # was ~37 dB with the bursts
    assert 20 * np.log10(rms) > -24                                   # loud enough to be a usable reference
