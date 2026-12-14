"""Make a whispered reference voice from a normal one (LPC whisperisation: the voiced excitation is
replaced by noise, the character's formants are kept).

Runs inside seed-vc/.venv (needs librosa + scipy), NOT app-env:
    seed-vc/.venv/bin/python workers/whisperize.py voices/bunty.wav voices/bunty__whisper.wav
Writes 22.05 kHz mono 16-bit, peak -3 dBFS. Prints "OK <out>" or "ERROR <msg>"; exit 0 / 1.
"""
import os
import sys
from pathlib import Path


def whisperize(src: str, dest: str, sr: int = 22050, frame: int = 1024, hop: int = 256, order: int = 24):
    import librosa
    import numpy as np
    import scipy.signal as ss
    import soundfile as sf
    y, sr = librosa.load(src, sr=sr)
    win = np.hanning(frame)
    out = np.zeros(len(y) + frame)
    norm = np.zeros(len(y) + frame)
    rng = np.random.default_rng(0)
    for i in range(0, len(y) - frame, hop):
        seg = y[i:i + frame] * win
        norm[i:i + frame] += win ** 2  # silent frames count too: else the first frame after a gap is
        if np.max(np.abs(seg)) < 1e-4:  # divided by ~0 and becomes a loud noise burst
            continue
        a = librosa.lpc(seg, order=order)
        res = ss.lfilter(a, [1], seg)              # residual (excitation)
        g = np.sqrt(np.mean(res ** 2))
        noise = rng.standard_normal(frame) * g     # replace the excitation with noise
        synth = ss.lfilter([1], a, noise) * win
        out[i:i + frame] += synth
    # the file's first/last samples are covered by one window edge only: floor the overlap sum at half its
    # steady value so the edges are not boosted either
    steady = float(np.median(norm[norm > 0])) if np.any(norm > 0) else 1.0
    out = out[:len(y)] / np.maximum(norm[:len(y)], 0.5 * steady)
    peak = float(np.max(np.abs(out))) if len(out) else 0.0
    if peak < 1e-6:
        raise RuntimeError("the source voice is silent")
    out = out / peak * 0.708  # -3 dBFS
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.stem + ".part.wav")
    sf.write(str(part), out, sr, subtype="PCM_16")
    os.replace(part, dest)


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    if len(argv) != 2:
        print("ERROR usage: whisperize.py in.wav out.wav", flush=True)
        return 2
    try:
        whisperize(argv[0], argv[1])
    except Exception as e:  # noqa: BLE001
        print(f"ERROR {e}", flush=True)
        return 1
    print(f"OK {argv[1]}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
