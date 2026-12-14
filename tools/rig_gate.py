"""S4 rig gate on a format-2 episode (pixels): feet on the ground line, hands attached, bone lengths, heights.

    app-env/bin/python tools/rig_gate.py samples/v2_rig.yaml [--every 3] [--json OUT] [--format2]

--format2 migrates a format-1 episode to format 2 in memory (the file is not changed).
Exit code 0 when every gate passes. See engine/rig_gate.py for what is measured.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import rig_gate  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/rig_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("episode")
    ap.add_argument("--every", type=int, default=3, help="measure every n-th frame (default 3)")
    ap.add_argument("--json", help="write the full report here")
    ap.add_argument("--format2", action="store_true", help="migrate a format-1 episode to format 2 in memory")
    a = ap.parse_args(argv)
    ep = a.episode
    if a.format2:
        ep = yaml.safe_load(Path(a.episode).read_text())
        ep["format"] = 2
    t0 = time.time()
    rep = rig_gate.measure_episode(ep, every=a.every)
    rep["seconds"] = round(time.time() - t0, 2)
    ok = all(rep[k]["pass"] for k in ("feet", "hands", "bones", "height_ratio"))
    rep["pass"] = ok
    print(f"rig gate: {rep['episode']}, {rep['frames_measured']} frames (every {rep['every']}), {rep['seconds']} s")
    print(f"  feet on ground : {'PASS' if rep['feet']['pass'] else 'FAIL'}  {rep['feet']['contacts']} contacts, "
          f"max {rep['feet']['max_dev_px']} px (gate 1 px)")
    print(f"  hands attached : {'PASS' if rep['hands']['pass'] else 'FAIL'}  {rep['hands']['checked']} hands, "
          f"{rep['hands']['floating']} floating")
    print(f"  bone lengths   : {'PASS' if rep['bones']['pass'] else 'FAIL'}  max {rep['bones']['max_dev_px']} px")
    print(f"  height ratio   : {'PASS' if rep['height_ratio']['pass'] else 'FAIL'}  {rep['height_ratio']['pairs']} "
          f"pairs, max error {rep['height_ratio']['max_err'] * 100:.2f} % (gate 5 %)")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
