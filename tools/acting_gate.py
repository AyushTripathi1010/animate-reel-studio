"""S10 acting gate on a format-2 episode: blink intervals 2-4 s, a visible change every second on every character,
listeners' mouths closed while someone speaks, overshoot in every mood change, group reactions 3-6 frames apart,
acting channels moving together (telemetry; see engine/acting_gate.py).

    app-env/bin/python tools/acting_gate.py samples/v2_acting.yaml [--telemetry SIDECAR] [--json OUT] [--txt OUT]

Without --telemetry the episode is dry-run (preview timing, no audio). Exit code 0 when every gate passes.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import acting_gate, telemetry as tel_mod, direction_check  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/acting_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("episode")
    ap.add_argument("--telemetry", help="a render's sidecar (<video>.direction.json); default: a dry run")
    ap.add_argument("--json", help="write the full report here")
    ap.add_argument("--txt", help="write the text report here")
    a = ap.parse_args(argv)
    t0 = time.time()
    tel = tel_mod.load(a.telemetry) if a.telemetry else direction_check.dry_telemetry(a.episode)
    rep = acting_gate.check(tel)
    rep["seconds"] = round(time.time() - t0, 2)
    txt = acting_gate.format_report(rep) + f"\n({rep['seconds']} s)"
    print(txt)
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1, default=str))
    if a.txt:
        Path(a.txt).write_text(txt + "\n")
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
