"""MossFormer2-SE speech enhancement (48 kHz) for workers/clean_audio.py.

Runs inside svara-env (mlx-audio), NOT app-env:
    svara-env/bin/python workers/mossformer2_enhance.py ITEMS.json
ITEMS.json = [{"id": "01_bunty", "src": "/abs/in48k.wav", "dest": "/abs/out48k.wav"}, ...]
Output lines: LOADING | LOADED <s> | OK <id> <s> | ITEM_ERROR <id> <msg> | ERROR <msg>.
Exit 0 all ok, 1 some failed, 2 model could not load.
"""
import json
import os
import sys
import time
import traceback
from pathlib import Path

MODEL_ID = os.environ.get("REEL_MOSSFORMER2_MODEL", "starkdmi/MossFormer2-SE-fp16")


def say(*parts):
    print(*parts, flush=True)


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 1:
        say("ERROR usage: mossformer2_enhance.py ITEMS.json")
        return 2
    items = json.loads(Path(argv[0]).read_text())
    say("LOADING")
    t0 = time.time()
    try:
        import numpy as np
        import soundfile as sf
        from mlx_audio.sts.models.mossformer2_se import MossFormer2SEModel
        model = MossFormer2SEModel.from_pretrained(MODEL_ID)
        sr = int(model.config.sample_rate)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        say(f"ERROR could not load MossFormer2: {e}")
        return 2
    say(f"LOADED {time.time() - t0:.1f}")
    failed = 0
    for it in items:
        t1 = time.time()
        try:
            out = np.asarray(model.enhance(str(it["src"])), dtype=np.float32).reshape(-1)
            dest = Path(it["dest"])
            part = dest.with_name(dest.stem + ".part.wav")
            sf.write(str(part), out, sr, subtype="FLOAT")
            os.replace(part, dest)
            say(f"OK {it['id']} {time.time() - t1:.2f}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            say(f"ITEM_ERROR {it['id']} {str(e).replace(chr(10), ' ')[:300]}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
