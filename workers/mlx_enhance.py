"""MLX speech enhancement for workers/clean_audio.py: DeepFilterNet3 or MossFormer2-SE (48 kHz).

Runs inside svara-env (mlx-audio), NOT app-env:
    svara-env/bin/python workers/mlx_enhance.py {dfn|mossformer2} ITEMS.json
ITEMS.json = [{"id": "01_bunty", "src": "/abs/in48k.wav", "dest": "/abs/out48k.wav"}, ...]  (48 kHz mono input)
The output is padded or cropped to the input length, so the clean step can line it up with its input.
Output lines: LOADING | LOADED <s> | OK <id> <s> | ITEM_ERROR <id> <msg> | ERROR <msg>.
Exit 0 all ok, 1 some failed, 2 bad usage or the model could not load.
"""
import json
import os
import sys
import time
import traceback
from pathlib import Path

MODELS = {"dfn": os.environ.get("REEL_DFN_MODEL", "mlx-community/DeepFilterNet-mlx"),
          "mossformer2": os.environ.get("REEL_MOSSFORMER2_MODEL", "starkdmi/MossFormer2-SE-fp16")}


def say(*parts):
    print(*parts, flush=True)


def fit(y, n: int):
    """Pad with zeros or crop to n samples."""
    import numpy as np
    y = np.asarray(y, dtype=np.float32).reshape(-1)
    return y[:n] if len(y) >= n else np.pad(y, (0, n - len(y)))


def load(which: str):
    """-> (enhance(path, x) -> array, sample_rate)."""
    if which == "dfn":
        os.environ.setdefault("HF_HUB_OFFLINE", "1")  # the model is in the cache (setup); never download here
        from mlx_audio.sts.models.deepfilternet import DeepFilterNetModel
        m = DeepFilterNetModel.from_pretrained(MODELS["dfn"]) if MODELS["dfn"] else DeepFilterNetModel.from_pretrained()
        return (lambda path, x: m.enhance_array(x)), int(m.config.sample_rate)
    from mlx_audio.sts.models.mossformer2_se import MossFormer2SEModel
    m = MossFormer2SEModel.from_pretrained(MODELS["mossformer2"])
    return (lambda path, x: m.enhance(str(path))), int(m.config.sample_rate)


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 2 or argv[0] not in MODELS:
        say("ERROR usage: mlx_enhance.py {dfn|mossformer2} ITEMS.json")
        return 2
    which, items = argv[0], json.loads(Path(argv[1]).read_text())
    say("LOADING")
    t0 = time.time()
    try:
        import numpy as np
        import soundfile as sf
        try:
            import mlx.core as mx
            mx.random.seed(0)
        except Exception:  # noqa: BLE001
            pass
        enhance, sr = load(which)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        say(f"ERROR could not load {which}: {e}")
        return 2
    say(f"LOADED {time.time() - t0:.1f}")
    failed = 0
    for it in items:
        t1 = time.time()
        try:
            x, in_sr = sf.read(str(it["src"]), dtype="float32", always_2d=True)
            x = x.mean(axis=1)
            if in_sr != sr:
                raise ValueError(f"input is {in_sr} Hz, the model needs {sr} Hz")
            out = fit(enhance(it["src"], x), len(x))
            dest = Path(it["dest"])
            part = dest.with_name(dest.stem + ".part.wav")
            sf.write(str(part), np.clip(out, -1, 1), sr, subtype="FLOAT")
            os.replace(part, dest)
            say(f"OK {it['id']} {time.time() - t1:.2f}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            say(f"ITEM_ERROR {it['id']} {str(e).replace(chr(10), ' ')[:300]}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
