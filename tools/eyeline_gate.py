"""S7 eyeline gate on a format-2 episode: pupils on the other face (telemetry and pixels), vertical eyeline, head
towards the target, heads turning before bodies, 180-degree sides across cuts, listeners on the speaker.

    app-env/bin/python tools/eyeline_gate.py samples/v2_eyeline.yaml [--telemetry SIDECAR] [--every 3] [--json OUT]

Exit code 0 when every gate passes. See engine/eyeline_gate.py for what is measured.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import eyeline_gate, telemetry as tel_mod  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/eyeline_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("episode")
    ap.add_argument("--telemetry", help="a render's sidecar (<video>.direction.json); default: a dry run")
    ap.add_argument("--every", type=int, default=3, help="pixel pupil check on every n-th frame (0 = off)")
    ap.add_argument("--json", help="write the full report here")
    a = ap.parse_args(argv)
    t0 = time.time()
    tel = durs = None
    if a.telemetry:
        tel = tel_mod.load(a.telemetry)
        durs = [sh["frames"] / tel["fps"] for sh in tel["shots"]]
    rep = eyeline_gate.measure_episode(a.episode, durs=durs, telemetry=tel, pixel_every=a.every)
    rep["seconds"] = round(time.time() - t0, 2)
    g = rep["gates"]
    ok = lambda k: "PASS" if g.get(k, True) else "FAIL"  # noqa: E731
    el, hl, sd, ls = rep["eyeline"], rep["head_lead"], rep["sides"], rep["listener"]
    print(f"eyeline gate: {rep['episode']}, {rep['seconds']} s")
    print(f"  eyeline (telemetry)   : {ok('eyeline')}  max {el['max']} deg, p95 {el['p95']}, mean {el['mean']} over "
          f"{el['n']} eyes (gate {el['limit']})")
    px = rep.get("pixel_eyeline")
    if px:
        print(f"  eyeline (pixels)      : {ok('pixel_eyeline')}  max {px['max']} deg, mean {px['mean']} over {px['n']} "
              f"drawn pupils; drawn vs telemetry pupil max {px['max_off_px']} px")
    print(f"  vertical eyeline      : {ok('vertical')}  {el['vertical']['n_bad']} wrong of {el['vertical']['n']} eyes "
          f"looking > {eyeline_gate.VERT_MIN} deg up/down")
    print(f"  head towards target   : {ok('head_toward')}  yaw wrong {el['head']['n_bad_yaw']} of {el['head']['n']}, "
          f"pitch wrong {el['head']['n_bad_pitch']}")
    print(f"  head leads body       : {ok('head_lead')}  min {hl['min_lead']} frames over {hl['n']} turns "
          f"(gate >= {hl['min_frames']}); body-only turns {hl['n_body_only']}")
    print(f"  180-degree sides      : {ok('sides')}  {sd['n_flips']} flips over {sd['pairs_checked']} pair-cuts; "
          f"{sd['look_side']['n_bad']} of {sd['look_side']['n']} looks to the wrong side")
    print(f"  listener on speaker   : {ok('listener')}  {ls['ok']}/{ls['n']}")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1))
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
