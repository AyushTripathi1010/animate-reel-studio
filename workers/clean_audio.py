"""Clean recorded takes before voice conversion.

Runs with app-env python (numpy + soundfile + ffmpeg on PATH):
    app-env/bin/python workers/clean_audio.py ITEMS.json [--iso tools/iso/iso] [--svara-python svara-env/bin/python]

ITEMS.json = [{"id": "01_bunty", "src": "/abs/raw.wav", "dest": "/abs/clean.wav", "cfg": {...}}, ...]
cfg (see app/api/config.py CLEAN_DEFAULTS; the API resolves one per line style):
    engine        dfn | mossformer2 | iso | afftdn | off   (dfn, mossformer2: workers/mlx_enhance.py in svara-env)
    highpass_hz   70 (not applied for "off")
    iso_mix       0-100 (Apple AUSoundIsolation wet mix)
    afftdn_nr / afftdn_nf    ffmpeg afftdn strength (dB) / noise floor (dB)
    peak_dbfs     -3      peak normalisation target
    max_gain_db   12      never boost more than this
    sample_rate   44100   output rate (mono, 16-bit)
    trim          {window_ms, floor_dbfs, floor_rel_db, above_noise_db, min_keep, pre_ms, post_ms}

Steps per take: highpass -> denoise (engine) -> line up (iso adds ~56 ms latency: measured by
cross-correlation and removed) -> peak normalise -> trim silence (RMS windows) -> 44.1 kHz mono 16-bit.
Writes <dest stem>.part.wav and os.replace()s it into place.

Output lines: PROGRESS <i>/<n> <id> | OK <id> <seconds> [info] | ITEM_ERROR <id> <message> |
SUMMARY ok=<n> failed=<n>. Exit 0 all ok, 1 some failed, 2 could not start.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

WORK_SR = 48000
MLX_WORKER = Path(__file__).resolve().parent / "mlx_enhance.py"
MLX_ENGINES = {"dfn": "DeepFilterNet", "mossformer2": "MossFormer2"}


def say(*parts):
    print(*parts, flush=True)


def ffmpeg(*args):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except FileNotFoundError:
        raise RuntimeError("ffmpeg is not installed")
    if r.returncode != 0:
        raise RuntimeError("ffmpeg failed: " + (r.stderr or "").strip()[-300:])


def pre_process(src: Path, out: Path, cfg: dict):
    """Any audio -> 48 kHz mono float WAV, high-passed (unless the engine is off)."""
    af = [] if cfg.get("engine") == "off" or not cfg.get("highpass_hz") else ["-af", f"highpass=f={int(cfg['highpass_hz'])}"]
    ffmpeg("-i", src, "-vn", *af, "-ac", 1, "-ar", WORK_SR, "-c:a", "pcm_f32le", out)


def read_mono(p: Path) -> tuple[np.ndarray, int]:
    a, sr = sf.read(str(p), dtype="float32", always_2d=True)
    return a.mean(axis=1), sr


def align(ref: np.ndarray, out: np.ndarray, sr: int, max_lag_s: float = 0.25, fallback: int = 0) -> tuple[np.ndarray, int]:
    """Remove the processing delay of `out` relative to `ref` (cross-correlation over 0..max_lag) and
    cut it to len(ref)."""
    n = len(ref)
    lag = fallback
    if n and len(out):
        size = 1 << int(np.ceil(np.log2(n + len(out))))
        c = np.fft.irfft(np.fft.rfft(out, size) * np.conj(np.fft.rfft(ref, size)), size)
        seg = np.abs(c[: int(max_lag_s * sr)])
        if len(seg) and seg.max() > 8 * (np.median(seg) + 1e-12):
            lag = int(np.argmax(seg))
    res = out[lag: lag + n]
    if len(res) < n:
        res = np.pad(res, (0, n - len(res)))
    return res, lag


def run_iso(binary: str, pre: Path, out: Path, mix: float) -> int:
    """Run the Apple voice-isolation helper; returns the latency (samples) it reported."""
    r = subprocess.run([binary, str(pre), str(out), str(int(mix))], capture_output=True, text=True, timeout=600)
    if r.returncode != 0 or not out.exists():
        raise RuntimeError("voice isolation failed: " + (r.stderr or r.stdout).strip()[-300:])
    lat = 0
    for line in r.stdout.splitlines():
        if line.startswith("LATENCY "):
            try:
                lat = int(round(float(line.split()[1]) * WORK_SR))
            except ValueError:
                pass
    return lat


def normalise_peak(x: np.ndarray, peak_dbfs: float, max_gain_db: float) -> tuple[np.ndarray, float]:
    peak = float(np.abs(x).max()) if len(x) else 0.0
    if peak <= 1e-9:
        return x, 0.0
    gain_db = min(peak_dbfs - 20 * np.log10(peak), max_gain_db)
    return x * (10 ** (gain_db / 20)), float(gain_db)


def trim(x: np.ndarray, sr: int, t: dict) -> tuple[np.ndarray, float, float]:
    """Cut leading/trailing silence on RMS windows. Threshold = max(noise floor + above_noise_db,
    min(floor_dbfs, loudest window - floor_rel_db)): the absolute floor only applies to takes loud enough to
    clear it, so a quiet whisper (which peak normalising cannot lift past +max_gain_db) is kept whole.
    Safety net: when the cut would drop more than (1 - min_keep) of the windows that are clearly above the
    noise, nothing is cut. Returns (audio, seconds cut at start, seconds cut at end)."""
    win = max(1, int(sr * t.get("window_ms", 30) / 1000))
    nf = len(x) // win
    if nf < 3:
        return x, 0.0, 0.0
    frames = x[: nf * win].reshape(nf, win)
    db = 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-12)
    noise = float(np.percentile(db, 10))
    above = noise + float(t.get("above_noise_db", 10.0))
    floor = min(float(t.get("floor_dbfs", -45.0)), float(db.max()) - float(t.get("floor_rel_db", 40.0)))
    thr = max(floor, above)
    voiced = np.where(db > thr)[0]
    if not len(voiced):
        return x, 0.0, 0.0
    a = max(0, voiced[0] * win - int(sr * t.get("pre_ms", 120) / 1000))
    b = min(len(x), (voiced[-1] + 1) * win + int(sr * t.get("post_ms", 200) / 1000))
    active = np.where(db > above)[0]
    if len(active):
        kept = np.count_nonzero((active * win >= a) & ((active + 1) * win <= b))
        if kept < float(t.get("min_keep", 0.6)) * len(active):
            return x, 0.0, 0.0
    y = x[a:b].copy()
    fade = min(len(y) // 4, int(sr * 0.005))
    if fade > 1:
        ramp = np.linspace(0.0, 1.0, fade, dtype=y.dtype)
        y[:fade] *= ramp
        y[-fade:] *= ramp[::-1]
    return y, a / sr, (len(x) - b) / sr


def post_process(pre: Path, den: Path, dest: Path, cfg: dict, latency: int | None, work: Path) -> str:
    x, sr = read_mono(den)
    info = []
    if latency is not None:  # iso: line the output up with its input
        ref, _ = read_mono(pre)
        x, lag = align(ref, x, sr, fallback=latency)
        info.append(f"latency={lag / sr * 1000:.0f}ms")
    x, gain = normalise_peak(x, float(cfg.get("peak_dbfs", -3.0)), float(cfg.get("max_gain_db", 12.0)))
    x, cut_a, cut_b = trim(x, sr, cfg.get("trim") or {})
    info.append(f"gain={gain:+.1f}dB trim={cut_a:.2f}/{cut_b:.2f}s")
    mid = work / (dest.stem + ".post.wav")
    sf.write(str(mid), np.clip(x, -1, 1), sr, subtype="FLOAT")
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.stem + ".part.wav")
    ffmpeg("-i", mid, "-ac", 1, "-ar", int(cfg.get("sample_rate", 44100)), "-c:a", "pcm_s16le", "-f", "wav", part)
    os.replace(part, dest)
    return " ".join(info)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("items")
    ap.add_argument("--iso", default=None, help="path of the compiled tools/iso/iso helper")
    ap.add_argument("--svara-python", default=None, help="svara-env python (for dfn and mossformer2)")
    a = ap.parse_args(argv)
    try:
        items = json.loads(Path(a.items).read_text())
    except Exception as e:  # noqa: BLE001
        say(f"ERROR cannot read items: {e}")
        return 2
    if shutil.which("ffmpeg") is None:
        say("ERROR ffmpeg is not installed")
        return 2
    n = len(items)
    ok = failed = 0
    work = Path(tempfile.mkdtemp(prefix="clean_"))
    try:
        mlx: dict[str, list] = {}
        for i, it in enumerate(items):
            iid, cfg = it["id"], it.get("cfg") or {}
            eng = cfg.get("engine", "afftdn")
            say(f"PROGRESS {i}/{n} {iid}")
            t0 = time.time()
            pre, den = work / f"{iid}.pre.wav", work / f"{iid}.den.wav"
            try:
                if not Path(it["src"]).is_file():
                    raise FileNotFoundError(f"take missing: {it['src']}")
                pre_process(Path(it["src"]), pre, cfg)
                latency = None
                if eng == "iso":
                    if not a.iso or not Path(a.iso).exists():
                        raise RuntimeError("the voice isolation helper is not built (setup step 'iso')")
                    latency = run_iso(a.iso, pre, den, cfg.get("iso_mix", 100))
                elif eng == "afftdn":
                    ffmpeg("-i", pre, "-af", f"afftdn=nr={float(cfg.get('afftdn_nr', 10)):g}:"
                           f"nf={float(cfg.get('afftdn_nf', -50)):g}:tn=1", "-c:a", "pcm_f32le", den)
                elif eng == "off":
                    shutil.copyfile(pre, den)
                elif eng in MLX_ENGINES:
                    mlx.setdefault(eng, []).append((it, pre, den, t0))
                    continue
                else:
                    raise ValueError(f"unknown clean engine '{eng}'")
                info = post_process(pre, den, Path(it["dest"]), cfg, latency, work)
                ok += 1
                say(f"OK {iid} {time.time() - t0:.2f} {eng} {info}")
            except Exception as e:  # noqa: BLE001
                failed += 1
                say(f"ITEM_ERROR {iid} {str(e).replace(chr(10), ' ')[:400]}")
        for eng, group in mlx.items():  # one svara-env process per model (loaded once)
            done = run_mlx(eng, group, a.svara_python, work)
            for it, pre, den, t0 in group:
                iid = it["id"]
                try:
                    if iid not in done:
                        raise RuntimeError(done.get(f"!{iid}") or f"{MLX_ENGINES[eng]} did not process this take")
                    info = post_process(pre, den, Path(it["dest"]), it.get("cfg") or {}, None, work)
                    ok += 1
                    say(f"OK {iid} {time.time() - t0:.2f} {eng} {info}")
                except Exception as e:  # noqa: BLE001
                    failed += 1
                    say(f"ITEM_ERROR {iid} {str(e).replace(chr(10), ' ')[:400]}")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    say(f"PROGRESS {n}/{n} done")
    say(f"SUMMARY ok={ok} failed={failed}")
    return 0 if failed == 0 else 1


def run_mlx(engine: str, group, svara_python, work: Path) -> dict:
    """One svara-env process for all takes of one MLX model. Returns {id: True, '!id': error}."""
    out: dict = {}
    label = MLX_ENGINES[engine]
    if not svara_python or not Path(svara_python).exists():
        for it, *_ in group:
            out[f"!{it['id']}"] = f"svara-env is not installed (needed for {label})"
        return out
    lst = work / f"{engine}_items.json"
    lst.write_text(json.dumps([{"id": it["id"], "src": str(pre), "dest": str(den)} for it, pre, den, _ in group]))
    say(f"{label.upper()} loading")
    p = subprocess.Popen([svara_python, str(MLX_WORKER), engine, str(lst)], stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, text=True, bufsize=1)
    assert p.stdout is not None
    for line in p.stdout:
        line = line.rstrip()
        if line.startswith("OK "):
            out[line.split()[1]] = True
        elif line.startswith("ITEM_ERROR "):
            parts = line.split(" ", 2)
            out[f"!{parts[1]}"] = parts[2] if len(parts) > 2 else "failed"
        elif line.startswith(("ERROR", "LOADED")):
            say(label.upper(), line)
    code = p.wait()
    if code not in (0, 1):
        for it, *_ in group:
            out.setdefault(f"!{it['id']}", f"{label} worker stopped (exit {code})")
    return out


def run_mossformer(moss, svara_python, work: Path) -> dict:  # older name
    return run_mlx("mossformer2", moss, svara_python, work)


if __name__ == "__main__":
    sys.exit(main())
