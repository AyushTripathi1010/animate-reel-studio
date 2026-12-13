"""Create one reference voice with Svara-TTS.

Runs inside svara-env (NOT app-env):
    svara-env/bin/python workers/make_voice.py --speaker "Hindi (Female)" --text "..." --out voices/x.wav [--seed 7]

Writes a 24 kHz mono 16-bit WAV. Trailing/leading silence is trimmed and the
length is capped so a rambling generation cannot produce a huge file.
Prints machine-readable lines: PROGRESS <0..1> <msg>, DONE <path>, ERROR <msg>.
"""
import argparse
import os
import sys
import time
from pathlib import Path

MODEL_ID = "mlx-community/svara-tts-v1"
MAX_SECONDS = 20.0


def log(kind, msg):
    print(f"{kind} {msg}", flush=True)


def trim(audio, sr, thresh=0.01, pad=0.15):
    import numpy as np
    idx = np.where(np.abs(audio) > thresh)[0]
    if len(idx) == 0:
        return audio
    a = max(0, idx[0] - int(pad * sr))
    b = min(len(audio), idx[-1] + int(pad * sr))
    return audio[a:b]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--speaker", required=True, help='e.g. "Hindi (Male)"')
    ap.add_argument("--text", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seed", type=int, default=None)
    ap.add_argument("--temperature", type=float, default=0.75)
    ap.add_argument("--max-tokens", type=int, default=1200)
    args = ap.parse_args(argv)

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        import numpy as np
        import soundfile as sf
        import mlx.core as mx
        from mlx_audio.tts.utils import load_model
    except Exception as e:  # noqa: BLE001
        log("ERROR", f"svara-env is missing packages: {e}")
        return 2

    if args.seed is not None:
        mx.random.seed(args.seed)
        np.random.seed(args.seed)

    t0 = time.time()
    log("PROGRESS", "0.05 loading Svara model")
    model = load_model(MODEL_ID)
    log("PROGRESS", f"0.30 model loaded in {time.time() - t0:.1f}s, generating")
    parts = []
    for r in model.generate(text=args.text, voice=args.speaker, temperature=args.temperature,
                            top_p=0.9, top_k=40, repetition_penalty=1.1, max_tokens=args.max_tokens):
        parts.append(np.asarray(r.audio, dtype=np.float32).reshape(-1))
    if not parts:
        log("ERROR", "Svara produced no audio")
        return 3
    sr = int(model.sample_rate)
    audio = trim(np.concatenate(parts), sr)
    audio = audio[: int(MAX_SECONDS * sr)]
    peak = float(np.abs(audio).max()) if len(audio) else 0.0
    if peak < 0.02:
        log("ERROR", "Svara produced silence")
        return 4
    audio = audio / peak * 0.9
    tmp = out.with_suffix(".tmp.wav")
    sf.write(str(tmp), audio, sr, subtype="PCM_16")
    os.replace(tmp, out)
    log("PROGRESS", f"1.0 done ({len(audio) / sr:.1f}s audio, {time.time() - t0:.1f}s total)")
    log("DONE", str(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
