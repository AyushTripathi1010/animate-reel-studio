"""Batch Seed-VC conversion: load the models ONCE, convert many lines.

Runs with seed-vc/.venv python and cwd = seed-vc/ (inference.py uses relative paths):
    cd seed-vc && PYTORCH_ENABLE_MPS_FALLBACK=1 .venv/bin/python ../workers/convert_batch.py ITEMS.json

ITEMS.json = [{"source": "/abs/raw.wav", "target": "/abs/voice.wav", "dest": "/abs/out.wav", "id": "01_bunty"}, ...]
Options: --diffusion-steps 30 --inference-cfg-rate 0.7 --length-adjust 1.0 --per-call (fallback: run
inference.py as a subprocess per item, reloading models each time).

Output lines (machine readable, one per line):
    LOADING / LOADED <seconds>
    PROGRESS <i>/<n> <id>        (before item i starts, 0-based count of finished items)
    OK <id> <seconds>
    ITEM_ERROR <id> <message>     (batch continues)
    SUMMARY ok=<n> failed=<n>
Exit code: 0 if all ok, 1 if any item failed, 2 if models could not load.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from types import SimpleNamespace


def say(*parts):
    print(*parts, flush=True)


def make_args(src, ref, outdir, a):
    return SimpleNamespace(source=str(src), target=str(ref), output=str(outdir),
                           diffusion_steps=a.diffusion_steps, length_adjust=a.length_adjust,
                           inference_cfg_rate=a.inference_cfg_rate, f0_condition=False,
                           auto_f0_adjust=False, semi_tone_shift=0, checkpoint=None, config=None,
                           fp16=False)


def to_pcm16(src, dest):
    """Seed-VC writes 32-bit float WAV; store 16-bit PCM so every reader (wave module, ffmpeg) copes."""
    try:
        import soundfile as sf
        data, sr = sf.read(str(src), dtype="float32")
        peak = float(abs(data).max()) if data.size else 0.0
        if peak > 1.0:
            data = data / peak
        sf.write(str(dest), data, sr, subtype="PCM_16")
    except ImportError:
        shutil.move(str(src), dest)


def run_item_per_call(item, a, outdir):
    cmd = [sys.executable, "inference.py", "--source", item["source"], "--target", item["target"],
           "--output", str(outdir), "--diffusion-steps", str(a.diffusion_steps),
           "--length-adjust", str(a.length_adjust), "--inference-cfg-rate", str(a.inference_cfg_rate),
           "--f0-condition", "False", "--fp16", "False"]
    r = subprocess.run(cmd, capture_output=True, text=True,
                       env={**os.environ, "PYTORCH_ENABLE_MPS_FALLBACK": "1"})
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout)[-800:])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("items")
    ap.add_argument("--diffusion-steps", type=int, default=30)
    ap.add_argument("--length-adjust", type=float, default=1.0)
    ap.add_argument("--inference-cfg-rate", type=float, default=0.7)
    ap.add_argument("--per-call", action="store_true", help="slow fallback: one subprocess per item")
    a = ap.parse_args(argv)

    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    items = json.loads(Path(a.items).read_text())
    n = len(items)
    if not Path("inference.py").exists():
        say("ERROR run me with cwd = seed-vc/")
        return 2

    convert = None
    if not a.per_call:
        say("LOADING")
        t0 = time.time()
        try:
            sys.path.insert(0, os.getcwd())
            import inference  # seed-vc/inference.py (sets HF_HUB_CACHE=./checkpoints/hf_cache)
            models = inference.load_models(make_args("", "", "", a))
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            say(f"ERROR could not load Seed-VC models: {e}")
            return 2
        say(f"LOADED {time.time() - t0:.1f}")
        # inference.main() calls load_models() first; hand it the cached models instead,
        # so each item runs exactly the upstream conversion code.
        inference.load_models = lambda _args: models

        def convert(item, outdir):
            inference.main(make_args(item["source"], item["target"], outdir, a))

    ok = failed = 0
    for i, item in enumerate(items):
        iid = item.get("id") or Path(item["dest"]).stem
        say(f"PROGRESS {i}/{n} {iid}")
        t1 = time.time()
        try:
            for k in ("source", "target"):
                if not Path(item[k]).is_file():
                    raise FileNotFoundError(f"{k} file missing: {item[k]}")
            with tempfile.TemporaryDirectory(prefix="vc_") as tmp:
                if convert is not None:
                    convert(item, tmp)
                else:
                    run_item_per_call(item, a, tmp)
                made = sorted(Path(tmp).glob("*.wav"))
                if not made:
                    raise RuntimeError("Seed-VC wrote no file")
                dest = Path(item["dest"])
                dest.parent.mkdir(parents=True, exist_ok=True)
                part = dest.with_name(dest.stem + ".part.wav")
                to_pcm16(made[0], part)
                os.replace(part, dest)
            ok += 1
            say(f"OK {iid} {time.time() - t1:.1f}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            msg = str(e).replace("\n", " ")[:500]
            say(f"ITEM_ERROR {iid} {msg}")
    say(f"PROGRESS {n}/{n} done")
    say(f"SUMMARY ok={ok} failed={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
