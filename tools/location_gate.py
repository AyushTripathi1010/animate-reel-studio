"""S12/S15 location gate (G9): layers, fg blur and coverage, bg contrast, background life every second, must-show
pieces and hue families for every library location (or the ones named), plus character contrast on an episode.

    app-env/bin/python tools/location_gate.py [IDS ...] [--episode-dir DIR] [--episode EP.yaml] [--json OUT]

--episode-dir adds an episode folder's own locations/ and assets/ (pack locations, image layers). --episode also
measures every character against the background around it (matte pass) on each shot's middle frame.
Exit code 0 when every gate passes. See engine/location_gate.py for what is measured.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import location_gate as G, locations as L  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/location_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--episode-dir")
    ap.add_argument("--episode")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    if a.episode_dir:
        L.use(ROOT, a.episode_dir)
    ids = a.ids or L.list_locations()
    t0 = time.time()
    rep, ok = {"locations": {}, "characters": {}}, True
    for lid in ids:
        r = G.measure(lid)
        rep["locations"][lid] = r
        ok &= r["ok"]
        bad = [k for k, c in r["checks"].items() if not c["ok"]]
        v = {k: c["value"] for k, c in r["checks"].items()}
        print(f"{lid:20} {'PASS' if r['ok'] else 'FAIL'} {r.get('kind', '?'):7} {r.get('ms', 0):6.1f} ms  "
              f"fg {v['fg']['cover']:.3f} blur {v['fg']['sharp_ratio']:.2f}  bg/mg {v['contrast']['ratio']:.2f}  "
              f"life {v['life']['min_window_change']:.4f}  hues {v['colours']['families']}"
              + (f"  FAILED: {', '.join(bad)}" if bad else ""))
    if a.episode:
        from engine import render
        R = render.prepare(a.episode)
        for i, s in enumerate(R["shots"]):
            cc = G.char_contrast(R, i)
            rep["characters"][s["id"]] = cc
            ok &= all(x["ok"] for x in cc)
            print(f"  {s['id']:22} {s.get('background'):18} " +
                  "  ".join(f"{x['who']} dE {x['de']} L {x['lum_ratio']}{'' if x['ok'] else ' LOW'}" for x in cc))
    print(f"{'PASS' if ok else 'FAIL'} in {time.time() - t0:.1f} s")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1, default=str))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
