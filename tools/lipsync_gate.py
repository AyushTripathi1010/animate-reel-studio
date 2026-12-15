"""S11 lip-sync gate (G8): synthetic vowel test, shapes per real line, and on a format-2 render's telemetry the
shapes drawn per line, the mouth closed in pauses, brow raises on stressed syllables and no single-frame mouth
shapes (engine/lipsync_gate.py).

    app-env/bin/python tools/lipsync_gate.py --telemetry VIDEO.direction.json [--lines DIR] [--json OUT] [--txt OUT]

--lines DIR analyses every DIR/*.wav (read only; the speaker is the file name after the first '_'). The telemetry
must come from a render with real line audio (the `lipsync` block); a dry run has none. Exit code 0 when every
gate passes.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import lipsync, lipsync_gate, telemetry as tel_mod  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/lipsync_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("--telemetry", help="a format-2 render's sidecar (<video>.direction.json)")
    ap.add_argument("--lines", help="a folder of line audio (*.wav) to count shapes per line")
    ap.add_argument("--no-vowels", action="store_true", help="skip the synthetic vowel test")
    ap.add_argument("--json", help="write the full report here")
    ap.add_argument("--txt", help="write the text report here")
    a = ap.parse_args(argv)
    t0 = time.time()
    vowel = None if a.no_vowels else lipsync.vowel_test()
    lines = lipsync_gate.lines_check(sorted(Path(a.lines).glob("*.wav"))) if a.lines else None
    if a.telemetry:
        tel = tel_mod.load(a.telemetry)
        if not tel.get("lipsync"):
            print("error: the telemetry has no lipsync block (render a format-2 episode with line audio)",
                  file=sys.stderr)
            return 2
        rep = lipsync_gate.check(tel)
    else:
        rep = {"pass": True, "shapes": {"pass": True, "rows": [], "min_track": None, "min_drawn": None},
               "gaps": {"pass": True, "frames": 0, "open": 0, "bad": [], "pauses": 0},
               "stress": {"pass": True, "rows": [], "n": 0, "skipped": 0, "stray_frames": 0, "min_rise": None},
               "hold": {"pass": True, "flickers": 0, "bad": []}, "no_render": True}
    full = {"render": rep, "vowels": vowel, "lines": lines}
    ok = rep["pass"] and (vowel is None or vowel["pass"]) and (lines is None or lines["pass"])
    full["pass"] = ok
    full["seconds"] = round(time.time() - t0, 2)
    txt = lipsync_gate.format_report(rep, vowel, lines) + f"\n({full['seconds']} s)"
    print(txt)
    if a.json:
        Path(a.json).write_text(json.dumps(full, indent=1, default=str))
    if a.txt:
        Path(a.txt).write_text(txt + "\n")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
