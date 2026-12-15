"""Lip-sync analysis sidecars (S11, engine/lipsync.py): one `<line>.lipsync.json` per line audio with its mouth
shape per frame (closed / small / wide / round), openness, pauses and stressed syllables.

    app-env/bin/python tools/lipsync.py AUDIO.wav [AUDIO.wav ...] [--out DIR] [--fps 30] [--speaker NAME]
    app-env/bin/python tools/lipsync.py --dir converted/part1 --out /tmp/lip      (every *.wav in DIR)

The lines of one speaker share one vowel-space profile (the speaker is --speaker, else the file name after the
first '_': 03_pappu.wav -> pappu). Without --out the sidecars go next to the audio. The renderer analyses the
lines itself (a few ms each) and writes `<video>.lipsync.json`; these files are for inspection and the app.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import audio, lipsync, SR  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/lipsync.py", description=__doc__.splitlines()[0])
    ap.add_argument("audio", nargs="*")
    ap.add_argument("--dir", help="analyse every *.wav in this folder")
    ap.add_argument("--out", help="folder for the sidecars (default: next to each audio file)")
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--speaker", help="one speaker for every file (default: from the file name)")
    a = ap.parse_args(argv)
    paths = [Path(p) for p in a.audio] + (sorted(Path(a.dir).glob("*.wav")) if a.dir else [])
    if not paths:
        ap.error("no audio given")
    lines = []
    for p in paths:
        sp = a.speaker or (p.stem.split("_", 1)[1] if "_" in p.stem else p.stem)
        lines.append((str(p), audio.load_line(p, p.stem), SR, sp))
    res = lipsync.analyze_lines(lines, a.fps)
    for lid, L in res.items():
        p = Path(lid)
        out = Path(a.out) / (p.stem + ".lipsync.json") if a.out else None
        path = lipsync.sidecar(L, p, out, p.stem)
        s = lipsync.summary(L)
        print(f"{path}  {s['dur']} s  shapes {s['counts']}  pauses {s['pauses']}  stressed {s['stress']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
