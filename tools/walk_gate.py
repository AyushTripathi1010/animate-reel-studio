"""S6 walk gate on a format-2 episode: planted feet (telemetry and pixels), body bob, walkers out of step, the
track camera and per-layer parallax (pixels), footstep events.

    app-env/bin/python tools/walk_gate.py samples/v2_walk.yaml [--telemetry SIDECAR] [--every 1] [--json OUT]

Exit code 0 when every gate passes. See engine/walk_gate.py for what is measured.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import walk_gate, telemetry as tel_mod  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/walk_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("episode")
    ap.add_argument("--telemetry", help="a render's sidecar (<video>.direction.json); default: a dry run")
    ap.add_argument("--every", type=int, default=1, help="pixel slide on every n-th frame pair (default 1)")
    ap.add_argument("--json", help="write the full report here")
    a = ap.parse_args(argv)
    t0 = time.time()
    tel = durs = None
    if a.telemetry:
        tel = tel_mod.load(a.telemetry)
        durs = [sh["frames"] / tel["fps"] for sh in tel["shots"]]
    rep = walk_gate.measure_episode(a.episode, durs=durs, telemetry=tel, every=a.every)
    rep["seconds"] = round(time.time() - t0, 2)
    g = rep["gates"]
    ok = lambda k: "PASS" if g[k] else "FAIL"  # noqa: E731
    fs, ps = rep["foot_slide"], rep["pixel_slide"]
    print(f"walk gate: {rep['episode']}, {rep['seconds']} s")
    print(f"  foot slide (telemetry): {ok('foot_slide')}  max {fs['max_px']} px/frame over {fs['contacts']} pairs "
          f"(gate {walk_gate.SLIDE_MAX})")
    print(f"  foot slide (pixels)   : {ok('pixel_slide')}  max {ps['max_px']} px/frame over {ps['n']} pairs")
    b = rep["bob"]
    print(f"  body bob              : {ok('bob')}  {b['min']}-{b['max']} of height (gate 1-3 %), "
          f"{len(b['walkers'])} walker(s)")
    p = rep["phase"]
    print(f"  out of step           : {ok('phase')}  {p['min']}-{p['max']} step, {len(p['pairs'])} pair(s)")
    print(f"  track hold            : {ok('track_hold')}  max {rep['track_hold']['max']} of width")
    sc = rep["pixel_scroll"]
    print(f"  scroll = speed x depth: {ok('pixel_scroll')}  max error {sc['max_err']} over {len(sc['items'])} "
          f"frame pairs (gate {walk_gate.SCROLL_TOL:.0%}); depth order {ok('parallax_order')}")
    print(f"  footsteps             : {ok('footsteps')}  {rep['footsteps']['events']} events on planted feet")
    h = rep["head_turn"]
    print(f"  head turn rate        : {ok('head_turn')}  max {h['max']} per frame over {h['pairs']} pairs "
          f"(gate {h['limit']}); body turn max {h['body_max']}")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1))
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
