"""G12 extras gate on a format-2 render (engine/extras_gate.py): data inserts, physics bake, FX accents.

    app-env/bin/python tools/extras_gate.py VIDEO.mp4 [--episode EPISODE.yaml] [--json OUT]

Reads <video>.direction.json, <video>.extras.json, <video>.matte.npz, <video>.sound.json and the foley stem.
With --episode the physics is baked twice more and the hashes compared (determinism). Exit 0 when all pass.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import extras_gate  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/extras_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("video")
    ap.add_argument("--episode")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    t0 = time.time()
    rep = extras_gate.measure(a.video, a.episode)
    rep["seconds"] = round(time.time() - t0, 2)
    ins, ph, fx = rep["inserts"], rep["physics"], rep["fx"]
    for r in ins["shots"]:
        print(f"insert   {'PASS' if r['ok'] else 'FAIL'}  {r['shot']} {r['kind']}: {r['drawn']}/{r['n']} frames, "
              f"sequence {'ok' if r['sequence_ok'] else 'BAD'}, in safe box {r['in_safe_box']}, src {r['src']}, "
              f"bake {r['bake']}, pngs {r.get('pngs', '-')}, face overlap {r['face_overlap']}")
    for r in ph["shots"]:
        print(f"physics  {'PASS' if r['ok'] else 'FAIL'}  {r['shot']} ({r['engine']}): {r['bodies']} bodies, drawn "
              f"{r['drawn']}/{r['expected']}, max draw err {r['max_draw_err_px']} px, deterministic "
              f"{r.get('deterministic', 'n/a')}, landings {sum(x['ok'] for x in r['landings'])}/{len(r['landings'])}, "
              f"impact sounds {sum(bool(x['ok']) for x in r['sounds'])}/{len(r['sounds'])}")
    for r in fx["accents"]:
        print(f"fx       {'PASS' if r['ok'] else 'FAIL'}  {r['shot']} {r['fx']}#{r['j']}: "
              f"{r.get('frames_drawn')}/{r.get('frames_expected')} frames, matte px {r.get('matte_px')}")
    print(("ALL PASS" if rep["ok"] else "FAIL") + f"  ({rep['seconds']} s)")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
