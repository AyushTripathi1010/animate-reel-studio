"""Render the format-2 sample episodes (samples/v2/*.yaml) with synthetic voices and run the direction checklist.

    app-env/bin/python tools/v2_samples.py [IDS...] [--out DIR] [--keys] [--no-render] [--workers N]

For each sample: synthetic text-driven voices (engine/synthvoice.py) -> <out>/<id>.audio/, the render
<out>/<id>.mp4 (+ telemetry sidecar and sound plan), the direction report <out>/<id>.direction_report.json, a
frame strip <out>/<id>.strip.png (4 frames per second, the skill's minimum), a per-shot sheet <out>/<id>.shots.png
and, with --keys, the middle frame of every shot as <out>/keys_<id>/. A summary goes to <out>/samples.json and the
console. Exit 1 when any automated checklist line is not `pass` (the manual "Watched" line is not automated).

IDS are sample file stems (`horror_short`) or episode ids (`v2_horror_short`); default: all.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from engine import render, schema, synthvoice, direction_check as dc  # noqa: E402

SAMPLE_DIR = ROOT / "samples" / "v2"
DEFAULT_OUT = ROOT / "videos" / "v2_samples"
MANUAL = {"watched"}


def samples(ids=None):
    """-> [Path] of the v2 samples (all, or those named by file stem / episode id)."""
    out = sorted(SAMPLE_DIR.glob("*.yaml"))
    if ids:
        want = set(ids)
        out = [p for p in out if p.stem in want or f"v2_{p.stem}" in want]
    return out


def checklist_failures(rep):
    """-> [(label, status, [(check id, status)])] for every automated checklist line that is not `pass`."""
    bad = []
    for c in rep["checklist"]:
        if c["id"] in MANUAL:
            continue
        if c["status"] != "pass":
            bad.append((c["label"], c["status"], [(x["id"], x["status"]) for x in c["checks"]
                                                  if x["status"] not in ("pass", "info")]))
    return bad


def render_sample(path, out_dir, workers=None, keys=False, strip=True):
    """Synthesise the voices, render, check -> summary dict."""
    path = Path(path)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    ep = schema.load_episode(path)
    eid = ep["id"]
    aud = out_dir / f"{eid}.audio"
    synthvoice.write_episode(path, aud)
    mp4 = out_dir / f"{eid}.mp4"
    t0 = time.time()
    r = render.render_episode(path, aud, mp4, workers=workers, progress=lambda f, m: None)
    wall = time.time() - t0
    t1 = time.time()
    rep = dc.check(path, video=mp4)
    check_s = time.time() - t1
    (out_dir / f"{eid}.direction_report.json").write_text(json.dumps(rep, indent=1, default=str))
    (out_dir / f"{eid}.direction_report.txt").write_text(dc.format_report(rep))
    if strip:
        import frame_strip
        from engine import telemetry as tel_mod
        tel = tel_mod.load(tel_mod.sidecar_path(mp4))
        frame_strip.strip(mp4, out_dir / f"{eid}.strip.png", fps=4.0, cols=8, tel=tel)
        frame_strip.shot_sheet(mp4, tel, out_dir / f"{eid}.shots.png", overlay=False)
        if keys:
            frame_strip.key_frames(mp4, out_dir / f"keys_{eid}", tel=tel)
    return {"id": eid, "file": str(path.relative_to(ROOT)), "video": str(mp4), "duration": r["duration"],
            "frames": r["frames"], "workers": r.get("workers"), "render_s": round(wall, 2),
            "s_per_video_s": round(wall / max(r["duration"], 1e-6), 3), "check_s": round(check_s, 2),
            "checklist": {c["label"]: c["status"] for c in rep["checklist"]},
            "summary": rep["summary"], "failures": checklist_failures(rep)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--keys", action="store_true")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--no-strip", action="store_true")
    a = ap.parse_args(argv)
    rows = []
    for p in samples(a.ids):
        row = render_sample(p, a.out, a.workers, a.keys, not a.no_strip)
        rows.append(row)
        flag = "PASS" if not row["failures"] else "FAIL"
        print(f"{flag} {row['id']}: {row['duration']:.1f} s video, render {row['render_s']} s "
              f"({row['s_per_video_s']} s per s), check {row['check_s']} s")
        for label, st, ids in row["failures"]:
            print(f"     {label}: {st} {ids}")
    out = Path(a.out)
    prev = {}
    if (out / "samples.json").exists():
        try:
            prev = {r["id"]: r for r in json.loads((out / "samples.json").read_text())}
        except Exception:       # noqa: BLE001
            prev = {}
    prev.update({r["id"]: r for r in rows})
    (out / "samples.json").write_text(json.dumps(list(prev.values()), indent=1))
    return 1 if any(r["failures"] for r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
