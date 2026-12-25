"""Exact frame diff of every pre-existing episode against another git ref ("old reels render exactly as on main").

    app-env/bin/python tools/golden_vs.py [REF] [--episodes GLOB ...] [--extra PATH ...] [--data-root DIR]
                                          [--no-probes] [--step N] [--workers N] [--out DIR] [--proofs K]

    e.g. tools/golden_vs.py 0b1c3a6 --extra ~/reel_studio/episodes/*.yaml --data-root ~/reel_studio

REF (default `main`) is exported with `git archive` to $TMPDIR/reel_studio_golden_vs_trees/<sha>/ (a cache
outside the repo; no git worktree is made). The episode set is the REF tree's own pre-existing episodes (samples/*.yaml, samples/v2/*.yaml,
episodes/*.yaml), this tree's old-syntax probes (tests/fixtures/rev1/*.yaml, unless --no-probes) and any --extra
paths (e.g. the owner's episodes in the main checkout, read-only; --data-root: their characters / locations); each file is
rendered by BOTH engines, the REF engine and this tree's engine, at 720x1280 with the deterministic preview clock
(engine/render.py preview_lengths: every frame of every shot at the episode fps, fake mouth level), and every
frame is compared byte for byte (sha1 of the cairo surface). For shots with differing frames, up to K frames are
re-rendered as PNG on both sides with a side-by-side proof (ref | this tree | diff x4) and the largest level
difference. Results: <out>/<ref>/report.json and report.txt; exit 1 when any frame differs.

Rendering always runs in a separate process per (tree, episode) whose sys.path starts at that tree, so the two
engines never mix. Nothing is written into either tree.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import tarfile
import tempfile
import io
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "videos" / "golden_vs"
# exported REF trees live outside the repo (pytest would collect their tests/ under videos/)
TREES = Path(tempfile.gettempdir()) / "reel_studio_golden_vs_trees"
RES = "720x1280"
EPISODE_GLOBS = ("samples/*.yaml", "samples/v2/*.yaml", "episodes/*.yaml")
# old-syntax coverage episodes (0b1c3a6 vocabulary: every old held item in every size, gesture blends, physics,
# contact, every set) kept in THIS tree and rendered by both engines (engine/compat.py engine_rev 1)
PROBES = ROOT / "tests" / "fixtures" / "rev1"


# ------------------------------------------------------------------ worker side (runs inside one tree)
def _worker_setup(tree):
    tree = str(Path(tree).resolve())
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != ROOT and Path(p or ".").resolve() != ROOT / "tools"]
    sys.path.insert(0, tree)
    os.chdir(tree)
    from engine import render
    assert Path(render.__file__).resolve().is_relative_to(Path(tree)), render.__file__
    return render


def _frames(render, R, step=1):
    """-> [(shot index, t, d, mouth, frame_no)] of the preview clock (same as render.preview_frame's mouth)."""
    fps = R["out"].fps
    out, n = [], 0
    for i, d in enumerate(render.preview_lengths(R)):
        s = R["shots"][i]
        for f in range(int(round(d * fps))):
            t = f / fps
            if n % step == 0:
                m = (.45 + .4 * math.sin(t * 19)) if s.get("speaker") else 0.0
                out.append((i, t, d, m, n))
            n += 1
    return out


def frame_hashes(render, R, step=1, want=None):
    """-> [[frame no, shot index, shot id, t, sha1 of the 720x1280 frame]] of the preview clock (every `step`th
    frame, or only the frame numbers in `want`). Also used in-process by tests/test_engine_compat.py."""
    import cairo
    spec = R["out"]
    rows = []
    for i, t, d, m, n in _frames(render, R, 1 if want is not None else step):
        if want is not None and n not in want:
            continue
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, spec.width, spec.height)
        render.draw_full_frame(surf, R, i, t, d, m, n)
        surf.flush()
        rows.append([n, i, R["shots"][i].get("id"), round(t, 5), hashlib.sha1(bytes(surf.get_data())).hexdigest()])
    return rows


def worker_hash(tree, episode, out_json, step=1, data_root=None):
    render = _worker_setup(tree)
    R = render.prepare(Path(episode), Path(data_root or tree), resolution=RES)
    rows = frame_hashes(render, R, step)
    Path(out_json).write_text(json.dumps({"episode": str(episode), "id": R["ep"]["id"], "fps": R["out"].fps,
                                          "frames": rows}))


def worker_png(tree, episode, frame_nos, out_dir, data_root=None):
    import cairo
    render = _worker_setup(tree)
    R = render.prepare(Path(episode), Path(data_root or tree), resolution=RES)
    spec = R["out"]
    want = set(int(x) for x in frame_nos)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for i, t, d, m, n in _frames(render, R):
        if n in want:
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, spec.width, spec.height)
            render.draw_full_frame(surf, R, i, t, d, m, n)
            surf.write_to_png(str(out_dir / f"{n:05d}.png"))


# ------------------------------------------------------------------ driver side
def export_ref(ref, trees_dir):
    sha = subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "--verify", f"{ref}^{{commit}}"],
                                  text=True).strip()
    dest = Path(trees_dir) / sha
    if (dest / ".complete").exists():
        return sha, dest
    dest.mkdir(parents=True, exist_ok=True)
    data = subprocess.check_output(["git", "-C", str(ROOT), "archive", "--format=tar", sha])
    with tarfile.open(fileobj=io.BytesIO(data)) as tf:
        tf.extractall(dest, filter="data")
    (dest / ".complete").write_text(sha)
    return sha, dest


def episode_set(ref_tree, globs=EPISODE_GLOBS, extra=()):
    out = []
    for g in globs:
        out += sorted(Path(ref_tree).glob(g))
    out += [Path(x).resolve() for x in extra]
    return out


def _run(args, log):
    r = subprocess.run([sys.executable, str(Path(__file__).resolve())] + [str(a) for a in args],
                       capture_output=True, text=True)
    if r.returncode:
        log.write_text(r.stdout + r.stderr)
        raise RuntimeError(f"worker failed ({' '.join(map(str, args[:3]))}): see {log}\n{r.stderr[-1500:]}")


def _key(ep, ref_tree):
    ep = Path(ep)
    try:
        return str(ep.relative_to(ref_tree)).replace("/", "__").removesuffix(".yaml")
    except ValueError:
        return "extra__" + ep.parent.name + "__" + ep.stem


def proof(ref_png, new_png, out_png, label):
    import numpy as np
    from PIL import Image, ImageDraw
    a = np.asarray(Image.open(ref_png).convert("RGB"), np.int16)
    b = np.asarray(Image.open(new_png).convert("RGB"), np.int16)
    diff = np.abs(a - b).max(axis=2)
    lv, px = int(diff.max()), int((diff > 0).sum())
    heat = np.clip(diff * 4, 0, 255).astype(np.uint8)
    h = np.stack([heat, heat // 3, heat // 3], 2)
    w, hh = a.shape[1] // 2, a.shape[0] // 2
    # second row: the changed region (its bounding box, padded) of ref and this tree, enlarged side by side
    ys, xs = np.nonzero(diff)
    crop_h = 0
    crops = []
    if len(xs):
        pad = 24
        x0, x1 = max(0, xs.min() - pad), min(a.shape[1], xs.max() + pad + 1)
        y0, y1 = max(0, ys.min() - pad), min(a.shape[0], ys.max() + pad + 1)
        cw = w * 3 // 2
        sc = min(cw / (x1 - x0), (hh * 1.2) / (y1 - y0), 4.0)
        size = (max(1, int((x1 - x0) * sc)), max(1, int((y1 - y0) * sc)))
        crops = [Image.fromarray(im[y0:y1, x0:x1].astype(np.uint8)).resize(size, Image.NEAREST) for im in (a, b)]
        crop_h = size[1] + 8
    sheet = Image.new("RGB", (w * 3, hh + 28 + crop_h), (20, 20, 20))
    for k, im in enumerate((a.astype(np.uint8), b.astype(np.uint8), h)):
        sheet.paste(Image.fromarray(im).resize((w, hh)), (k * w, 28))
    for k, im in enumerate(crops):
        sheet.paste(im, (k * (w * 3 // 2), hh + 36))
    ImageDraw.Draw(sheet).text((6, 7), f"{label}   ref | this tree | diff x4   max {lv} levels, {px} px",
                               fill=(240, 240, 240))
    sheet.save(out_png)
    return lv, px


def compare(ref="main", out=DEFAULT_OUT, extra=(), globs=EPISODE_GLOBS, step=1, workers=None, proofs=3,
            only=None, data_root=None):
    out = Path(out)
    sha, ref_tree = export_ref(ref, TREES)
    work = out / sha[:10]
    work.mkdir(parents=True, exist_ok=True)
    eps = episode_set(ref_tree, globs, extra)
    if only:
        eps = [e for e in eps if any(o in str(e) for o in only)]
    workers = workers or max(2, (os.cpu_count() or 4) - 1)
    extras = {Path(x).resolve() for x in extra}

    def data(ep):       # --extra episodes read their characters / locations from --data-root (read-only)
        return ["--data-root", data_root] if data_root and ep in extras else []

    jobs = []
    for ep in eps:
        k = _key(ep, ref_tree)
        for side, tree in (("ref", ref_tree), ("new", ROOT)):
            jobs.append((k, side, tree, ep, work / f"{k}.{side}.json"))
    # longest first: v2 samples are the long ones
    jobs.sort(key=lambda j: -j[3].stat().st_size)
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(lambda j: _run(["--hash-worker", j[2], j[3], j[4], "--step", step] + data(j[3]),
                                   j[4].with_suffix(".log")), jobs))
    report = {"ref": ref, "sha": sha, "tree": str(ROOT), "resolution": RES, "step": step, "episodes": {}}
    png_jobs = []
    for ep in eps:
        k = _key(ep, ref_tree)
        A = json.loads((work / f"{k}.ref.json").read_text())
        B = json.loads((work / f"{k}.new.json").read_text())
        fa, fb = A["frames"], B["frames"]
        shots = {}
        diff_frames = []
        for x, y in zip(fa, fb):
            if x[4] != y[4] or x[2] != y[2]:
                diff_frames.append(x[0])
                shots.setdefault(f"{x[1]:02d}_{x[2]}", []).append(x[0])
        rec = {"file": str(ep), "id": A["id"], "frames": len(fa), "frames_new": len(fb),
               "differ": len(diff_frames) + abs(len(fa) - len(fb)),
               "shots": {s: {"frames": len(v), "first": v[0], "last": v[-1]} for s, v in shots.items()}}
        report["episodes"][k] = rec
        if shots and proofs:
            pick = []
            for s, v in shots.items():
                idx = sorted({0, len(v) // 2, len(v) - 1})[:proofs]
                pick += [(s, v[j]) for j in idx]
            png_jobs.append((k, ep, pick))
    # proof frames for the differing shots
    pj = []
    for k, ep, pick in png_jobs:
        nos = ",".join(str(n) for _, n in pick)
        for side, tree in (("ref", ref_tree), ("new", ROOT)):
            pj.append((tree, ep, nos, work / "png" / k / side))
    with ThreadPoolExecutor(workers) as ex:
        list(ex.map(lambda j: _run(["--png-worker", j[0], j[1], j[2], j[3]] + data(j[1]), j[3].with_suffix(".log")),
                    pj))
    for k, ep, pick in png_jobs:
        rec = report["episodes"][k]
        for s, n in pick:
            d = work / "png" / k
            lv, px = proof(d / "ref" / f"{n:05d}.png", d / "new" / f"{n:05d}.png", d / f"{s}__{n:05d}.png",
                           f"{rec['id']} shot {s} frame {n}")
            sh = rec["shots"][s]
            sh["max_level"] = max(sh.get("max_level", 0), lv)
            sh["max_px"] = max(sh.get("max_px", 0), px)
            sh.setdefault("proofs", []).append(str(d / f"{s}__{n:05d}.png"))
    tot = sum(r["frames"] for r in report["episodes"].values())
    bad = sum(r["differ"] for r in report["episodes"].values())
    report["total_frames"], report["differ"] = tot, bad
    (work / "report.json").write_text(json.dumps(report, indent=1))
    (work / "report.txt").write_text(format_report(report))
    return report


def write_golden(rep, ref_tree, work, path):
    """The REF engine's hash of the middle frame of every shot of every episode inside this tree (samples,
    episodes, probes; not --extra files from elsewhere) -> `path` (tests/test_engine_compat.py checks them)."""
    out = {"ref": rep["sha"], "resolution": RES, "note": "middle frame of every shot, preview clock, sha1 of the "
           "cairo ARGB32 surface, rendered by the ref engine (tools/golden_vs.py --write-golden)", "episodes": {}}
    for k, r in rep["episodes"].items():
        ep = Path(r["file"])
        try:
            rel = ep.relative_to(ref_tree)
        except ValueError:
            try:
                rel = ep.relative_to(ROOT)
            except ValueError:
                continue
        if not (ROOT / rel).exists():
            continue
        rows = json.loads((work / f"{k}.ref.json").read_text())["frames"]
        if rep["step"] != 1:
            raise SystemExit("--write-golden needs --step 1")
        by = {}
        for n, i, _sid, _t, h in rows:
            by.setdefault(i, []).append((n, h))
        out["episodes"][str(rel)] = {str(v[len(v) // 2][0]): v[len(v) // 2][1] for _i, v in sorted(by.items())}
    Path(path).write_text(json.dumps(out, indent=1, sort_keys=True) + "\n")
    return out


def format_report(rep):
    lines = [f"golden_vs {rep['ref']} ({rep['sha'][:10]}) vs {rep['tree']} at {rep['resolution']}, step {rep['step']}",
             f"{rep['differ']} of {rep['total_frames']} frames differ"]
    for k, r in rep["episodes"].items():
        lines.append(f"  {'OK  ' if not r['differ'] else 'DIFF'} {k}: {r['differ']}/{r['frames']}"
                     + (f" (frame count {r['frames']} -> {r['frames_new']})" if r['frames'] != r['frames_new'] else ""))
        for s, v in r["shots"].items():
            lines.append(f"         shot {s}: {v['frames']} frames ({v['first']}..{v['last']})"
                         + (f", max {v.get('max_level')} levels / {v.get('max_px')} px" if "max_level" in v else ""))
    return "\n".join(lines) + "\n"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    dr = argv[argv.index("--data-root") + 1] if "--data-root" in argv else None
    if argv and argv[0] == "--hash-worker":
        step = int(argv[argv.index("--step") + 1]) if "--step" in argv else 1
        return worker_hash(argv[1], argv[2], argv[3], step, dr)
    if argv and argv[0] == "--png-worker":
        return worker_png(argv[1], argv[2], argv[3].split(","), argv[4], dr)
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("ref", nargs="?", default="main")
    ap.add_argument("--episodes", nargs="*", default=list(EPISODE_GLOBS), help="globs inside the REF tree")
    ap.add_argument("--extra", nargs="*", default=[], help="more episode files (rendered read-only)")
    ap.add_argument("--no-probes", action="store_true", help=f"skip the old-syntax probes ({PROBES.relative_to(ROOT)})")
    ap.add_argument("--only", nargs="*", help="substrings: keep only matching episode paths")
    ap.add_argument("--step", type=int, default=1, help="compare every Nth frame (default every frame)")
    ap.add_argument("--workers", type=int)
    ap.add_argument("--proofs", type=int, default=3, help="proof frames per differing shot")
    ap.add_argument("--data-root", help="data root (characters/, locations/, presets/) for the --extra episodes")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--write-golden", metavar="JSON", help="also write the REF engine's middle-frame hashes "
                    "(tests/golden/rev1_frames.json; needs --step 1)")
    a = ap.parse_args(argv)
    extra = list(a.extra) + ([] if a.no_probes else [str(p) for p in sorted(PROBES.glob("*.yaml"))])
    rep = compare(a.ref, a.out, extra, a.episodes, a.step, a.workers, a.proofs, a.only, a.data_root)
    if a.write_golden:
        work = Path(a.out) / rep["sha"][:10]
        g = write_golden(rep, export_ref(a.ref, TREES)[1], work, a.write_golden)
        print(f"golden: {a.write_golden} ({len(g['episodes'])} episodes)")
    print(format_report(rep), end="")
    print(f"report: {Path(a.out) / rep['sha'][:10] / 'report.txt'}")
    return 1 if rep["differ"] else 0


if __name__ == "__main__":
    sys.exit(main())
