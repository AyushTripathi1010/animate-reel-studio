"""S8 + S9 contact gate on a format-2 episode: handshake hands on one pixel, objects gripped every frame, ownership
A -> both -> B, hug hands on the other body, hips forward before rising (telemetry), plus pixel checks of the
contact frames.

    app-env/bin/python tools/contact_gate.py samples/v2_contact.yaml [--telemetry SIDECAR] [--every 2] [--json OUT]

Without --telemetry the episode is dry-run (preview timing, no audio). Exit code 0 when every gate passes. See
engine/contact_gate.py for what is measured.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import contact_gate, telemetry as tel_mod, direction_check  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/contact_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("episode")
    ap.add_argument("--telemetry", help="a render's sidecar (<video>.direction.json); default: a dry run")
    ap.add_argument("--every", type=int, default=2, help="pixel check every n-th contact frame (0 = off)")
    ap.add_argument("--json", help="write the full report here")
    ap.add_argument("--txt", help="write the text report here")
    a = ap.parse_args(argv)
    t0 = time.time()
    tel = tel_mod.load(a.telemetry) if a.telemetry else direction_check.dry_telemetry(a.episode)
    rep = contact_gate.check(tel)
    px = contact_gate.measure_episode(a.episode, every=a.every, tel=tel) if a.every else None
    rep["pixels"] = px
    rep["seconds"] = round(time.time() - t0, 2)
    ok = rep["pass"] and (px is None or px["pass"])
    rep["gate_pass"] = ok
    txt = contact_gate.format_report(rep, px) + f"\n({rep['seconds']} s)"
    print(txt)
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1))
    if a.txt:
        Path(a.txt).write_text(txt + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
