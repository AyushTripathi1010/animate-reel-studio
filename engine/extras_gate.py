"""G12 extras gate: data inserts, physics bake, FX accents, measured from a format-2 render's files.

Reads <video>.direction.json (telemetry: every frame's insert / physics / fx records), <video>.extras.json (the
bake: insert rows, per-frame physics transforms, impacts, fx windows), <video>.matte.npz (one label per layer),
<video>.sound.json + <video>.stems/foley.wav (impact sounds). With the episode it also bakes the physics again
twice and compares the hashes (determinism).

* inserts: drawn on exactly n frames with frame indexes 0..n-1 in order, the card inside the platform safe box,
  a Manim bake of exactly n PNGs whose content never touches the PNG edge (nothing clipped), faces clear of it;
* physics: drawn transform == baked transform on every frame, the re-bakes identical, every on-screen impact heard
  within +-1 frame, the body touching the floor on its landing frame;
* fx: every accent drawn on every frame of its window, with ink in the matte.
"""
import json
import math
from pathlib import Path

import numpy as np

from . import physics as phys
from . import telemetry as tel_mod

FRAME_TOL = 1.0
FACE_OVERLAP_MAX = .05


def _load(video):
    v = Path(video)
    tel = json.loads(tel_mod.sidecar_path(v).read_text(encoding="utf-8"))
    from .extras import sidecar_path
    ex_p = sidecar_path(v)
    ex = json.loads(ex_p.read_text(encoding="utf-8")) if ex_p.exists() else {}
    return v, tel, ex


def _safe_px(tel):
    w, h = tel["width"], tel["height"]
    f = tel_mod.SAFE_BOX_FRAC
    return (f[0] * w, f[1] * h, f[2] * w, f[3] * h)


def _inside(b, z, tol=.5):
    return b[0] >= z[0] - tol and b[1] >= z[1] - tol and b[2] <= z[2] + tol and b[3] <= z[3] + tol


def _overlap_frac(face, box):
    ix = max(0.0, min(face[2], box[2]) - max(face[0], box[0]))
    iy = max(0.0, min(face[3], box[3]) - max(face[1], box[1]))
    a = max(1e-6, (face[2] - face[0]) * (face[3] - face[1]))
    return ix * iy / a


# ------------------------------------------------------------------ inserts
def check_inserts(tel, ex, root=None):
    from . import cutplan
    imap = ((tel.get("cuts") or {}).get("map")) if isinstance(tel, dict) else None
    tel = cutplan.collapse_tel(tel)     # B1: a card cut over pieces is one card on the shot's clock
    safe = _safe_px(tel)
    shots = {s["index"]: s for s in tel["shots"]}
    by = {}
    for fr in tel["frames"]:
        ins = (fr.get("extras") or {}).get("insert")
        if ins:
            by.setdefault(fr["s"], []).append((fr, ins))
    rows = []
    bake = {(imap[r["shot"]] if imap and r["shot"] < len(imap) else r["shot"]): r for r in ex.get("inserts") or []}
    for si, recs in sorted(by.items()):
        n = recs[0][1]["n"]
        fis = [r[1]["fi"] for r in recs]
        boxes_ok = all(_inside(r[1]["box"], safe) for r in recs)
        worst_face = 0.0
        for fr, ins in recs:
            for ch in fr.get("chars") or []:
                if ch.get("opacity", 1) > .05:
                    worst_face = max(worst_face, _overlap_frac(ch["face"], ins["box"]))
        b = bake.get(si) or {}
        src = sorted({r[1]["src"] for r in recs})
        row = {"shot": shots[si]["id"], "kind": recs[0][1]["kind"], "n": n, "drawn": len(recs),
               "sequence_ok": fis == list(range(n)), "box": recs[0][1]["box"], "in_safe_box": boxes_ok,
               "src": src, "bake": b.get("status"), "face_overlap": round(worst_face, 4)}
        if "manim" in src and b.get("key"):
            row.update(_png_check(b, root))
        row["ok"] = bool(row["sequence_ok"] and row["drawn"] == n and boxes_ok and
                         worst_face <= FACE_OVERLAP_MAX and row.get("png_ok", True))
        rows.append(row)
    return {"shots": rows, "ok": all(r["ok"] for r in rows), "na": not rows}


def _png_check(b, root):
    """The Manim bake of one insert: exactly n PNGs, RGBA, content never touching the edge (nothing clipped)."""
    from . import ROOT
    import cairo
    d = Path(root or ROOT) / ".cache" / "inserts" / b["key"]
    pngs = sorted(d.glob("[0-9][0-9][0-9][0-9].png"))
    out = {"pngs": len(pngs), "png_size": [b.get("w"), b.get("h")]}
    edge = 0
    sizes_ok = True
    for p in pngs[::max(1, len(pngs) // 12)] + pngs[-1:]:
        s = cairo.ImageSurface.create_from_png(str(p))
        if (s.get_width(), s.get_height()) != (b.get("w"), b.get("h")):
            sizes_ok = False
        a = np.ndarray((s.get_height(), s.get_stride() // 4, 4), np.uint8, s.get_data())[:, :s.get_width(), 3]
        edge = max(edge, int(a[0].max()), int(a[-1].max()), int(a[:, 0].max()), int(a[:, -1].max()))
    out["edge_alpha_max"] = edge
    out["png_ok"] = bool(len(pngs) == b["n"] and sizes_ok and edge <= 8)
    return out


# ------------------------------------------------------------------ physics
def check_physics(tel, ex, stems=None, plan=None, episode=None, root=None):
    fps = tel["fps"]
    k = tel["width"] / 720.0
    shots = {s["index"]: s for s in tel["shots"]}
    rows = []
    drawn = {}
    for fr in tel["frames"]:
        ph = (fr.get("extras") or {}).get("physics")
        if ph:
            drawn.setdefault(fr["s"], []).append((fr, ph))
    foley_on = None
    if stems is not None and "foley" in stems:
        from .sound_gate import onsets
        foley_on = onsets(stems["foley"])
    heard = {}
    for e in (plan or {}).get("events") or []:
        if e.get("kind") == "foley" and e.get("type") == "impact":
            heard.setdefault(e["shot"], []).append(float(e["t"]))
    rebake = _rebake(episode, tel, root) if episode else {}
    for rec in ex.get("physics") or []:
        si = rec["shot"]
        sh = shots[si]
        F = np.array(rec["frames"], np.float64)              # (n, nb, 4)
        maxd = 0.0
        n_draw = 0
        on_screen = total = 0
        for fr, ph in drawn.get(si, []):
            f = int(round(fr["t"] * fps))
            for b in ph["bodies"]:
                j = next(i for i, bb in enumerate(rec["bodies"]) if bb["id"] == b["id"])
                maxd = max(maxd, abs(b["x"] - F[f, j, 0]), abs(b["y"] - F[f, j, 1]))
                n_draw += 1
                total += 1
                bx = b["box"]
                if bx[2] > 0 and bx[0] < tel["width"] and bx[3] > 0 and bx[1] < tel["height"]:
                    on_screen += 1
        expect = int((F[:, :, 3] > .5).sum())
        # landing contact: the first frame showing each floor impact has the body's lowest point on the floor
        land = []
        for im in rec["impacts"]:
            if im["with"] != "static":
                continue
            j = im["body"]
            f = min(F.shape[0] - 1, int(math.ceil(im["t"] * fps - 1e-9)))
            x, y, a = F[f, j, 0], F[f, j, 1], F[f, j, 2]
            if not (0 <= x <= 720 and 0 <= y <= 1280):
                continue
            bw, bh = rec["bodies"][j]["w"], rec["bodies"][j]["h"]
            poly = rec["bodies"][j].get("poly")
            if poly:                      # debris: its own polygon's lowest rotated vertex
                hh = max(px * math.sin(a) + py * math.cos(a) for px, py in poly)
            else:
                hh = abs(bw / 2 * math.sin(a)) + abs(bh / 2 * math.cos(a))
            gap = rec["floor"] - (y + hh)
            allow = 4.0 + im["speed"] * .6 * (f / fps - im["t"])      # it may already bounce on that frame
            sink = 3.0 + im["speed"] / (fps * (rec.get("substeps") or phys.SUBSTEPS))          # at most one substep of travel into the floor
            land.append({"body": rec["bodies"][j]["id"], "t": im["t"], "frame": f, "gap_px": round(gap, 2),
                         "ok": bool(-sink <= gap <= allow)})
        # sounds: every on-screen impact the plan made has a foley onset within +-1 frame
        snd = []
        for t in heard.get(si, []):
            f_act = sh["start_frame"] + t * fps
            if foley_on is None:
                snd.append({"t": t, "ok": None})
                continue
            from .sound_gate import _nearest
            o = _nearest(foley_on, f_act / fps)
            off = None if o is None else round(o * fps - f_act, 3)
            snd.append({"t": round(t, 4), "offset_frames": off, "ok": bool(off is not None and abs(off) <= FRAME_TOL)})
        rb = rebake.get(si)
        row = {"shot": sh["id"], "engine": rec["engine"], "bodies": len(rec["bodies"]), "hash": rec["hash"],
               "drawn": n_draw, "expected": expect, "max_draw_err_px": round(maxd * k, 4),
               "impacts": len(rec["impacts"]), "landings": land, "sounds": snd,
               "on_screen_frac": round(on_screen / max(1, total), 3)}
        if rb is not None:
            row["rebake_hashes"] = rb
            row["deterministic"] = all(h == rec["hash"] for h in rb)
        row["ok"] = bool(n_draw == expect and maxd * k <= .05 and all(x["ok"] for x in land) and
                         all(x["ok"] is not False for x in snd) and row.get("deterministic", True))
        rows.append(row)
    return {"shots": rows, "ok": all(r["ok"] for r in rows), "na": not rows}


def _rebake(episode, tel, root=None, runs=2):
    """Bake every physics shot again `runs` times from the episode (fresh preparation each run) -> {shot: hashes}."""
    from . import render, extras
    out = {}
    durs = [s["frames"] / tel["fps"] for s in tel["shots"]]
    for _ in range(runs):
        kw = {"fps": tel["fps"], "resolution": f"{tel['width']}x{tel['height']}"}
        if root is not None:
            kw["root"] = root
        R = render.prepare(episode, **kw)
        R["_durs"] = list(durs)
        for i, s in enumerate(R["shots"]):
            bk = extras.physics_bake(R, i, durs[i])
            if bk is not None:
                out.setdefault(i, []).append(bk["hash"])
    return out


# ------------------------------------------------------------------ fx
def check_fx(tel, ex, matte=None):
    fps = tel["fps"]
    shots = {s["index"]: s for s in tel["shots"]}
    seen = {}
    for fr in tel["frames"]:
        for r in (fr.get("extras") or {}).get("fx") or []:
            seen.setdefault((fr["s"], r["j"]), []).append(int(round(fr["t"] * fps)))
    ink = {}
    if matte is not None:
        labels, legend = matte
        counts = np.bincount(labels.reshape(-1), minlength=256)
        for lid, name in legend.items():
            if name.startswith("fx:"):
                ink[name] = int(counts[int(lid)]) if int(lid) < 256 else 0
    rows = []
    for w in ex.get("fx") or []:
        si, j = w["shot"], w["j"]
        nf = shots[si]["frames"]
        if w.get("missing"):
            rows.append({"shot": w["id"], "fx": w["fx"], "j": j, "ok": False, "why": w["missing"]})
            continue
        want = [f for f in range(nf) if w["t0"] - 1e-6 <= f / fps <= w["t1"] + 1e-6]
        got = sorted(seen.get((si, j), []))
        name = f"fx:{w['fx']}#{j}"
        px = ink.get(name)
        row = {"shot": w["id"], "fx": w["fx"], "j": j, "window": [w["t0"], w["t1"]], "frames_expected": len(want),
               "frames_drawn": len(got), "matte_px": px}
        row["ok"] = bool(got == want and len(got) > 0 and (px is None or px > 0))
        rows.append(row)
    kinds = sorted({r["fx"] for r in rows})
    return {"accents": rows, "kinds": kinds, "ok": all(r["ok"] for r in rows), "na": not rows}


# ------------------------------------------------------------------ all
def measure(video, episode=None, root=None):
    v, tel, ex = _load(video)
    stems = plan = None
    from . import sound
    sp, sd = sound.sound_path(v)
    if sp.exists():
        plan = json.loads(sp.read_text(encoding="utf-8"))
        fw = Path(sd) / "foley.wav"
        if fw.exists():
            import soundfile as sf
            a, _ = sf.read(str(fw), dtype="float32", always_2d=False)
            stems = {"foley": a if a.ndim == 1 else a.mean(axis=1)}
    matte = None
    mm = tel.get("matte")
    if mm:
        mp = v.with_name(mm["file"])
        if mp.exists():
            matte = (np.load(mp)["labels"], mm["legend"])
    rep = {"video": str(v), "inserts": check_inserts(tel, ex, root),
           "physics": check_physics(tel, ex, stems, plan, episode, root), "fx": check_fx(tel, ex, matte),
           "bake_seconds": ex.get("seconds")}
    rep["ok"] = rep["inserts"]["ok"] and rep["physics"]["ok"] and rep["fx"]["ok"]
    return rep
