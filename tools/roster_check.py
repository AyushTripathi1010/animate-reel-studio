"""Stage 0c roster check: every item, clip, face mark and the back view on every body type, as contact sheets, with
automatic failure flags (engine/roster_gate.py).

    app-env/bin/python tools/roster_check.py --out DIR                       # everything (a few minutes)
    app-env/bin/python tools/roster_check.py --what items --only phone,broom --out DIR
    app-env/bin/python tools/roster_check.py --what clips --bodies kid,detail --only drink --out DIR --json rep.json

--what: items, clips, marks, back (comma list; default all). --bodies: normal, saree, kid, old, heavy, detail
(default all six). --only: item / clip / mark ids. --every N: clip frames step (1 = every frame; the jump check needs
consecutive frames, so N > 1 skips it). A two-person clip is played in every engine/roster_gate.VERB_SETS location
(home, office, street, gym) with the doer on the left and mirrored on the right, as a two-shot and as a `medium`
on the doer (the pack importer's default size), and fails on a collapsed camera, a partner not drawn, figures drawn
small, a hit star off the contact, a slap off the cheek, a struck item off the palm. Writes
DIR/items/<id>.png, DIR/clips/<id>.png (a two-person clip: DIR/clips/<id>@<location>.png and
DIR/clips/<id>@<location>-medium.png too), DIR/marks.png,
DIR/back.png and DIR/items_overview.png; prints each failure; exit 1 when any case fails. Nothing is executed from data: the
roster is the engine's own registries.
"""
import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import roster_gate  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--what", default="items,clips,marks,back")
    ap.add_argument("--bodies", default=",".join(roster_gate.BODIES))
    ap.add_argument("--only", default="")
    ap.add_argument("--every", type=int, default=1)
    ap.add_argument("--out", default="")
    ap.add_argument("--json", default="")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)
    what = tuple(x.strip() for x in a.what.split(",") if x.strip())
    bad = [w for w in what if w not in ("items", "clips", "marks", "back")]
    if bad:
        ap.error(f"unknown --what {bad} (items, clips, marks, back)")
    names = [x.strip() for x in a.bodies.split(",") if x.strip()]
    unknown = [n for n in names if n not in roster_gate.BODIES]
    if unknown:
        ap.error(f"unknown body {unknown} (bodies: {', '.join(roster_gate.BODIES)})")
    bodies = {n: roster_gate.BODIES[n] for n in names}
    only = {x.strip() for x in a.only.split(",") if x.strip()} or None
    t0 = time.time()
    rep = roster_gate.run(what, bodies, only, a.out or None, every=max(1, a.every),
                          progress=None if a.quiet else (lambda s: print("..", s, flush=True)))
    js = roster_gate.report(rep)
    if a.json:
        roster_gate.write_json(rep, a.json)
    for f in js["failures"]:
        print(f"FAIL {f['kind']} {f['id']} / {f['body']} ({f['who']}"
              + (f", {f['case']}" if f.get("case") else "") + "): " + "; ".join(f["fail"]))
    for k, v in js["by_kind"].items():
        print(f"{k}: {v['cases']} cases, {v['failed']} failed")
    for p in js["sheets"]:
        print("sheet", p)
    print(f"{js['cases']} cases, {js['failed']} failed, {time.time() - t0:.0f} s")
    return 1 if js["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
