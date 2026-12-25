"""S6 walk gate: planted feet, body bob, walkers out of step, the track camera and per-layer parallax.

Telemetry measures (direction checker, no pixels):
    foot_slide(tel)    every foot touching the floor (sole on its ground line +-0.6 px, whether or not the walk flags it
                       planted), every character, frame to frame: the change of its ankle's world point
                       (design units, before the camera: telemetry rig.aw) x output px per design unit. A track shot
                       also compares the foot with the floor drawn under it (walk.floor_gap). Gate <= 0.5 px/frame.
    bob(tel)           walkers: the head centre's height over the own ground line, peak to peak per step, as a share
                       of the standing figure height (ground to crown). Gate 1-3 %.
    phase(tel)         walkers walking together (same shot, same cadence): footfall times apart, as a share of a step
                       (folded to 0..0.5). Gate 0.1-0.4 (skill: steps slightly out of sync).
    track_hold(tel)    track shots: the tracked walker's screen x (pelvis) varies <= 2 % of the width while its world
                       x changes.
    parallax(tel)      track shots: each set layer's scroll per frame / the walker's own screen speed = the layer's
                       depth factor (telemetry), and the order far < wall < fan < walker.
    footsteps(tel)     every footfall event lands on a frame where that foot is planted (+-1 frame).
    head_turn(tel)     every character's head turn (chars[].ht) changes <= 0.15 per frame (at 30 fps): no head
                       snaps from one side to the other between two frames.

Pixel measures (engine renders; tools/walk_gate.py, tests/test_engine_v2_walk.py):
    pixel_slide(R, si, ...)    the planted shoe's drawn pixels (the character layer alone, its bottom band,
                               alpha-weighted centroid) frame to frame, against the floor point under it.
    pixel_scroll(R, si, ...)   the background's drawn pixels (set layers only), horizontal shift between two frames by
                               phase correlation, against the walker's speed x the wall's depth factor.
"""
import math

import cairo
import numpy as np

SLIDE_MAX = .5              # px per frame
BOB_RANGE = (.01, .03)      # share of the standing height, peak to peak
PHASE_RANGE = (.1, .4)      # share of a step
TRACK_HOLD = .02            # share of the width
SCROLL_TOL = .02            # relative


def _shot_of(tel):
    return {sh["index"]: sh for sh in tel.get("shots", [])}


def _tracks(tel):
    """{(shot, cast index): [frame records of that character, in order]} (with the frame record kept)."""
    out = {}
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            out.setdefault((fr["s"], ch["i"], ch.get("pane", 0)), []).append((fr, ch))
    return out


GROUND_TOL = .6             # px: a sole this close to its ground line touches the floor


def _planted(ch, side):
    """The foot touches the floor: its sole is on the ground line (+-GROUND_TOL px). Deliberately NOT the walk's
    own `planted` flag: a swing foot whose sole reaches the floor a frame before the walk calls it planted would
    skid unseen (G4 check: 3 px touchdown skids hid behind the flag)."""
    r = ch.get("rig") or {}
    if not r.get("aw") or not r.get("sole"):
        return False
    gl = r.get("sole_ground") or [r["ground"]] * len(r["sole"])
    return abs(r["sole"][side] - gl[side]) <= GROUND_TOL and ch.get("opacity", 1) > .99


def foot_slide(tel, limit=SLIDE_MAX):
    """-> {max_px, mean_px, contacts, over (list), max_floor_px, walkers_max_px}."""
    worst, wworst, fworst, n, tot, over = 0.0, 0.0, 0.0, 0, 0.0, []
    for (si, i, pane), seq in _tracks(tel).items():
        for (f0, a), (f1, b) in zip(seq, seq[1:]):
            if f1["f"] != f0["f"] + 1:
                continue
            for side in (0, 1):
                if not (_planted(a, side) and _planted(b, side)):
                    continue
                pa, pb = a["rig"]["aw"][side], b["rig"]["aw"][side]
                # the slide is the move ALONG the floor (x): a foot whose sole is just leaving or meeting the
                # floor moves up or down by up to GROUND_TOL, which is a lift, not a slide (the vertical contact
                # is checked by feet_on_ground)
                px = abs(pb[0] - pa[0]) * b["rig"]["wpx"]
                fl = 0.0
                ga = (a.get("walk") or {}).get("floor_gap")
                gb = (b.get("walk") or {}).get("floor_gap")
                if ga and gb:
                    fl = abs(gb[side] - ga[side])
                    fworst = max(fworst, fl)
                v = max(px, fl)
                n += 1
                tot += v
                worst = max(worst, v)
                if b.get("walk"):
                    wworst = max(wworst, v)
                if v > limit:
                    over.append({"f": f1["f"], "shot": si, "who": b["id"], "foot": "RL"[side], "px": round(v, 3)})
    return {"max_px": round(worst, 3), "mean_px": round(tot / n, 4) if n else 0.0, "contacts": n,
            "max_floor_px": round(fworst, 3), "walkers_max_px": round(wworst, 3), "over": over[:50],
            "n_over": len(over)}


HEAD_TURN_MAX = .15         # head turn (ht) change per frame at 30 fps; scaled by 30 / fps


def head_turn(tel, limit=HEAD_TURN_MAX):
    """Head-turn rate: every character, frame to frame inside a shot, |change of ht| (telemetry chars[].ht, the
    head's turn -1..1) <= limit x 30 / fps. A larger step is a snap: the head jumps from one side to the other
    between two frames (G4 check: a walker's look-back flipped 0.8 -> -0.15 in one frame). The body turn
    (chars[].facing) is reported alongside. -> {max, body_max, pairs, over, n_over}."""
    fps = float(tel.get("fps") or 30)
    lim = limit * 30.0 / fps
    worst, bworst, n, over = 0.0, 0.0, 0, []
    for (si, i, pane), seq in _tracks(tel).items():
        for (f0, a), (f1, b) in zip(seq, seq[1:]):
            if f1["f"] != f0["f"] + 1 or a.get("ht") is None or b.get("ht") is None:
                continue
            v = abs(b["ht"] - a["ht"])
            n += 1
            worst = max(worst, v)
            bworst = max(bworst, abs(b.get("facing", 0.0) - a.get("facing", 0.0)))
            if v > lim + 1e-9:
                over.append({"f": f1["f"], "shot": si, "who": b["id"], "ht": [a["ht"], b["ht"]], "step": round(v, 3)})
    return {"max": round(worst, 4), "body_max": round(bworst, 4), "pairs": n, "limit": round(lim, 4),
            "over": over[:50], "n_over": len(over)}


def _walk_runs(tel):
    """Per walker and shot: frames while it walks -> {(shot, i): [(fr, ch)]}."""
    out = {}
    for key, seq in _tracks(tel).items():
        run = [(fr, ch) for fr, ch in seq if (ch.get("walk") or {}).get("walking") and not ch["walk"].get("glide")]
        if run:
            out[key] = run
    return out


def bob(tel):
    """Head bob of every walker -> {walkers: [{shot, who, bob (share), steps}], min, max}."""
    res = []
    evs = tel.get("events") or [e for fr in tel["frames"] for e in [dict(x, f=fr["f"]) for x in fr.get("events", [])]]
    for (si, i, pane), run in _walk_runs(tel).items():
        fs = {fr["f"]: (fr, ch) for fr, ch in run}
        falls = sorted(e["f"] for e in evs if e.get("i") == i and fs.get(e["f"]) is not None and not e.get("settle"))
        hts = []
        for fr, ch in run:
            r = ch["rig"]
            hts.append(r["ground"] - r["crown"])
        H = float(np.median(hts)) if hts else 1.0
        vals = []
        for a, b in zip(falls, falls[1:]):
            if b - a < 4:
                continue
            ys = [fs[f][1]["rig"]["ground"] - fs[f][1]["rig"]["head"][1] for f in range(a, b + 1) if f in fs]
            if len(ys) >= 4:
                vals.append((max(ys) - min(ys)) / H)
        if vals:
            res.append({"shot": si, "who": run[0][1]["id"], "bob": round(float(np.median(vals)), 4),
                        "min": round(min(vals), 4), "max": round(max(vals), 4), "steps": len(vals),
                        "height_px": round(H, 1)})
    if not res:
        return {"walkers": [], "min": None, "max": None}
    return {"walkers": res, "min": min(r["bob"] for r in res), "max": max(r["bob"] for r in res)}


def phase(tel):
    """Walkers walking together: their footfalls apart in steps -> {pairs: [{shot, a, b, offset}], min, max}."""
    evs = tel.get("events") or []
    res = []
    runs = _walk_runs(tel)
    by_shot = {}
    for (si, i, pane), run in runs.items():
        w = run[len(run) // 2][1]["walk"]
        by_shot.setdefault(si, []).append((i, run[0][1]["id"], w["T"], set(fr["f"] for fr, _ in run)))
    for si, ws in by_shot.items():
        for x in range(len(ws)):
            for y in range(x + 1, len(ws)):
                ia, na, Ta, fa = ws[x]
                ib, nb, Tb, fb = ws[y]
                if abs(Ta - Tb) > .02 * max(Ta, Tb) or len(fa & fb) < 8:
                    continue
                ta = sorted(e["t"] for e in evs if e.get("i") == ia and e["f"] in fa and not e.get("settle")
                            and _shot_frame(tel, e["f"]) == si)
                tb = sorted(e["t"] for e in evs if e.get("i") == ib and e["f"] in fb and not e.get("settle")
                            and _shot_frame(tel, e["f"]) == si)
                if not ta or not tb:
                    continue
                offs = []
                for t in tb:
                    dt = min(abs(t - u) for u in ta)
                    u = (dt / Ta) % 1.0
                    offs.append(min(u, 1 - u))
                res.append({"shot": si, "a": na, "b": nb, "offset": round(float(np.median(offs)), 3),
                            "min": round(min(offs), 3), "max": round(max(offs), 3)})
    if not res:
        return {"pairs": [], "min": None, "max": None}
    return {"pairs": res, "min": min(r["min"] for r in res), "max": max(r["max"] for r in res)}


_SF = {}


def _shot_frame(tel, f):
    key = id(tel)
    if _SF.get("key") != key:
        _SF.clear()
        _SF["key"] = key
        _SF["m"] = {fr["f"]: fr["s"] for fr in tel["frames"]}
    return _SF["m"].get(f)


def track_hold(tel):
    """Track shots: the tracked walker's screen x (pelvis) range while its world x changes -> {shots: [...]}"""
    res = []
    W = tel["width"]
    per = {}
    for fr in tel["frames"]:
        tr = (fr.get("cam") or {}).get("track")
        if not tr:
            continue
        for ch in fr.get("chars", []):
            if ch["i"] == tr["i"] and ch.get("rig") and ch["rig"].get("j"):
                per.setdefault(fr["s"], []).append((ch["rig"]["j"]["pelvis"][0][0], tr["dx"], ch["id"]))
    for si, v in per.items():
        xs = [a for a, _, _ in v]
        dxs = [b for _, b, _ in v]
        res.append({"shot": si, "who": v[0][2], "screen_range": round((max(xs) - min(xs)) / W, 4),
                    "world_range_units": round(max(dxs) - min(dxs), 1)})
    return {"shots": res, "max": max((r["screen_range"] for r in res), default=None)}


def parallax(tel):
    """Track shots: per layer, scroll per frame / walker screen speed vs the depth factor, and the depth order."""
    res = []
    prev = {}
    for fr in tel["frames"]:
        tr = (fr.get("cam") or {}).get("track")
        if not tr:
            continue
        p = prev.get(fr["s"])
        prev[fr["s"]] = (fr["f"], tr)
        if not p or p[0] != fr["f"] - 1:
            continue
        sp = (tr["dx"] - p[1]["dx"]) * tr["px_per_unit"]
        if abs(sp) < .5:
            continue
        for name, L in tr["layers"].items():
            ds = L["shift"] - p[1]["layers"][name]["shift"]
            res.append((fr["s"], name, -ds / sp, L["factor"]))
    out = {}
    for si, name, r, fac in res:
        o = out.setdefault((si, name), {"shot": si, "layer": name, "factor": fac, "ratios": []})
        o["ratios"].append(r)
    rows = []
    for o in out.values():
        rs = o.pop("ratios")
        o["ratio"] = round(float(np.median(rs)), 4)
        o["err"] = round(max(abs(x / o["factor"] - 1) for x in rs), 4) if o["factor"] else None
        rows.append(o)
    order_ok = True
    for si in {r["shot"] for r in rows}:
        f = {r["layer"]: r["factor"] for r in rows if r["shot"] == si}
        if not (f.get("far", 0) < f.get("wall", 1) < f.get("fan", 2) < 1.0 + 1e-6):
            order_ok = False
    return {"layers": rows, "order_ok": order_ok}


def footsteps(tel):
    """Each footfall event on a frame where that foot is planted (+-1 frame) -> {events, ok, bad}."""
    by = {}
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            if ch.get("walk"):
                by[(fr["f"], ch["i"])] = ch
    bad, n = [], 0
    for e in tel.get("events") or []:
        n += 1
        side = 0 if e["foot"] == "R" else 1
        ok = False
        for df in (0, 1, -1):
            ch = by.get((e["f"] + df, e["i"]))
            if ch and ch["walk"]["planted"][side]:
                ok = True
                break
        if not ok:
            bad.append({"f": e["f"], "who": e["who"], "foot": e["foot"]})
    return {"events": n, "bad": bad[:20], "ok": not bad}


# ------------------------------------------------------------------ pixels
def _frame_layers(R, si, t, d, m):
    from . import shots as shots_mod
    spec = R["out"]
    probe = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    c = cairo.Context(probe)
    c.scale(spec.scale, spec.scale)
    rec = {"_scale": spec.scale, "_size": (spec.width, spec.height)}
    _, layers, _ = shots_mod.build_scene(c, R, si, t, d, m, rec)
    return c.get_matrix(), layers, rec


def _render(layers, M, w, h, kinds, alpha=False, keys=None):
    if alpha:
        s = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
    else:
        s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    c = cairo.Context(s)
    c.set_matrix(M)
    for kind, key, fn in layers:
        if kind in kinds and (keys is None or key in keys):
            fn(c)
    s.flush()
    st = s.get_stride()
    if alpha:
        return np.ndarray((h, st), np.uint8, s.get_data())[:, :w].astype(np.float32) / 255.0
    a = np.ndarray((h, st // 4, 4), np.uint8, s.get_data())[:, :w, :3].astype(np.float32)
    return a.mean(axis=2)


def _phase_shift(a, b):
    """Horizontal shift (px, sub-pixel) that maps image a onto b (b = a shifted by +dx)."""
    h, w = a.shape
    win = np.hanning(w)[None, :] * np.hanning(h)[:, None]
    A = np.fft.fft2((a - a.mean()) * win)
    B = np.fft.fft2((b - b.mean()) * win)
    X = B * np.conj(A)
    X /= np.abs(X) + 1e-9
    r = np.real(np.fft.ifft2(X))
    iy, ix = np.unravel_index(np.argmax(r), r.shape)

    def par(vm, v0, vp):
        den = vm - 2 * v0 + vp
        return 0.0 if abs(den) < 1e-12 else .5 * (vm - vp) / den
    dx = ix + par(r[iy, (ix - 1) % w], r[iy, ix], r[iy, (ix + 1) % w])
    dy = iy + par(r[(iy - 1) % h, ix], r[iy, ix], r[(iy + 1) % h, ix])
    if dx > w / 2:
        dx -= w
    if dy > h / 2:
        dy -= h
    return float(dx), float(dy)


def pixel_scroll(R, si, d, f0, f1, band=None):
    """The set's drawn shift between frames f0 and f1 of a track shot (set layers only, a horizontal band of the
    wall: the board, the windows, the clock) vs the expected wall scroll (walker's world move x the wall's depth
    factor). -> {measured_px, expected_px, walker_px, factor, ratio_err}."""
    spec = R["out"]
    w, h = spec.width, spec.height
    fps = spec.fps
    out = []
    for f in (f0, f1):
        t = f / fps
        M, layers, rec = _frame_layers(R, si, t, d, 0.0)
        out.append((_render(layers, M, w, h, ("bg",), keys=None), rec))
    tr0, tr1 = out[0][1]["cam"]["track"], out[1][1]["cam"]["track"]
    y0, y1 = band or (int(h * .06), int(h * .40))
    a, b = out[0][0][y0:y1], out[1][0][y0:y1]
    dx, _ = _phase_shift(a, b)
    walker = (tr1["dx"] - tr0["dx"]) * tr1["px_per_unit"]
    fac = tr1["layers"]["wall"]["factor"]
    exp = -walker * fac
    return {"frames": [f0, f1], "measured_px": round(dx, 3), "expected_px": round(exp, 3),
            "walker_px": round(walker, 3), "factor": fac, "ratio": round(-dx / walker, 4) if walker else None,
            "ratio_err": round(abs(dx / exp - 1), 4) if abs(exp) > 1e-6 else None}


def _sole_centroids(alpha, rec_ch, band_px=5.0):
    """Alpha-weighted x centroid of each planted foot's sole in a character-only alpha image -> [x R | None,
    x L | None]. The sole is the run of drawn columns, in the bottom band (band_px above the ground line), that
    holds the foot's ankle column. None: lifted, off-frame, or the run also holds the other shoe (they touch)."""
    h, w = alpha.shape
    r = rec_ch["rig"]
    g = r["ground"]
    y1 = int(math.floor(g + 1))
    y0 = int(math.floor(g - band_px))
    if y0 < 0 or y1 > h:
        return [None, None]
    prof = alpha[y0:y1].sum(axis=0)
    on = prof > .02
    ax = [a[0] for a in r["j"]["ankle"]]
    half = r["k"] * 60
    out = []
    for side in (0, 1):
        if abs(r["sole"][side] - g) > .6:
            out.append(None)
            continue
        x0, x1 = int(max(0, ax[side] - half)), int(min(w, ax[side] + half))
        cols = [x for x in range(x0, x1) if on[x]]
        if not cols:
            out.append(None)
            continue
        c = min(cols, key=lambda x: abs(x + .5 - ax[side]))
        a, b = c, c
        while a > 0 and on[a - 1]:
            a -= 1
        while b < w - 1 and on[b + 1]:
            b += 1
        other = ax[1 - side]
        other_in = abs(r["sole"][1 - side] - g) <= band_px + 2
        if a <= 0 or b >= w - 1 or (other_in and a - half * .25 <= other <= b + half * .25):
            out.append(None)            # off-frame, or the shoes touch in the band: not separable
            continue
        seg = prof[a:b + 1]
        xs = np.arange(a, b + 1) + .5
        out.append(float((seg * xs).sum() / seg.sum()))
    return out


def pixel_slide(R, si, d, frames, who=None):
    """Planted shoes in pixels: for consecutive frames, the change of each planted shoe's sole-band centroid (the
    character layer drawn alone) minus the screen move of the floor point under it (its ankle's screen move under
    a camera move or a track, less the change of the telemetry floor_gap). With foot_slide (the world point holds)
    this shows the drawn shoe stays on its floor point. -> {max_px, n, items}."""
    spec = R["out"]
    w, h = spec.width, spec.height
    fps = spec.fps
    prev = {}
    worst, n, items = 0.0, 0, []
    for f in frames:
        t = f / fps
        M, layers, rec = _frame_layers(R, si, t, d, 0.0)
        for ch in rec.get("chars", []):
            if not ch.get("rig") or not ch["rig"].get("j") or (who and ch["id"] != who):
                continue
            key = f"{ch['id']}#{ch['i']}"
            a = _render(layers, M, w, h, ("char",), alpha=True, keys={key})
            cs = _sole_centroids(a, ch)
            wk = ch.get("walk") or {}
            anks = [j[0] for j in ch["rig"]["j"]["ankle"]]
            aw, wpx = ch["rig"].get("aw"), ch["rig"].get("wpx", 0.0)
            gaps = wk.get("floor_gap")
            p = prev.get(key)
            if p is not None and p[0] == f - 1:
                for side in (0, 1):
                    if cs[side] is None or p[1][side] is None:
                        continue
                    # every sole on the floor in both frames (cs is None for a lifted foot), flagged planted or
                    # not. Where last frame's floor point under the ankle is drawn now: the ankle's screen move (a
                    # camera move, a track truck) less the ankle's own move over the world (a foot still
                    # travelling), less the change of its gap to the floor drawn under it (a track shot)
                    floor_move = anks[side] - p[2][side]
                    if aw and p[5]:
                        floor_move -= wpx * (aw[side][0] - p[5][side][0])
                    if gaps and p[3]:
                        floor_move -= gaps[side] - p[3][side]
                    v = abs((cs[side] - p[1][side]) - floor_move)
                    n += 1
                    worst = max(worst, v)
                    if v > SLIDE_MAX:
                        items.append({"f": f, "who": ch["id"], "foot": "RL"[side], "px": round(v, 3)})
            prev[key] = (f, cs, anks, gaps, wk, aw)
    return {"max_px": round(worst, 3), "n": n, "over": items[:30]}


# ------------------------------------------------------------------ whole episode
def measure_episode(episode, root=None, durs=None, telemetry=None, every=1):
    """S6 gate over an episode (format 2): the telemetry measures, plus pixels: the background scroll of every
    track shot (frame pairs 4 apart through the shot) and the planted shoes of every walker (every `every`-th
    frame pair). -> report dict with "pass"."""
    from . import ROOT, render, direction_check as dc
    root = root or ROOT
    R = render.prepare(episode, root)
    if not R.get("v2"):
        raise ValueError("walk gate needs a format-2 episode")
    durs = list(durs) if durs is not None else render.preview_lengths(R)
    tel = telemetry if telemetry is not None else dc.dry_telemetry(episode, root, durs)
    if isinstance(tel, dict) and tel.get("cuts"):
        from . import cutplan
        cutplan.apply_tel(R, tel)               # B1: the render's pieces, shot for shot
    fps = R["out"].fps
    rep = {"episode": R["ep"]["id"], "foot_slide": foot_slide(tel), "bob": bob(tel), "phase": phase(tel),
           "track_hold": track_hold(tel), "parallax": parallax(tel), "footsteps": footsteps(tel),
           "head_turn": head_turn(tel)}
    walking = sorted({fr["s"] for fr in tel["frames"] for ch in fr.get("chars", [])
                      if (ch.get("walk") or {}).get("walking")})
    tracks = sorted({fr["s"] for fr in tel["frames"] if (fr.get("cam") or {}).get("track")})
    scroll, slide = [], []
    for si in tracks:
        n = int(round(durs[si] * fps))
        for f0 in range(2, n - 5, max(4, n // 6)):
            r = pixel_scroll(R, si, durs[si], f0, f0 + 4)
            if r["ratio_err"] is not None and abs(r["walker_px"]) > 4:
                scroll.append(dict(r, shot=si))
    for si in walking:
        n = int(round(durs[si] * fps))
        frames = [f for f in range(n) if f % every in (0, 1)] if every > 1 else range(n)
        r = pixel_slide(R, si, durs[si], frames)
        slide.append(dict(r, shot=si))
    rep["pixel_scroll"] = {"items": scroll, "max_err": max((r["ratio_err"] for r in scroll), default=None)}
    rep["pixel_slide"] = {"items": slide, "max_px": max((r["max_px"] for r in slide), default=None),
                          "n": sum(r["n"] for r in slide)}
    gates = {
        "foot_slide": rep["foot_slide"]["max_px"] <= SLIDE_MAX,
        "pixel_slide": (rep["pixel_slide"]["max_px"] or 0.0) <= SLIDE_MAX,
        "bob": all(BOB_RANGE[0] <= w["bob"] <= BOB_RANGE[1] for w in rep["bob"]["walkers"]),
        "phase": all(PHASE_RANGE[0] <= p["min"] and p["max"] <= PHASE_RANGE[1] for p in rep["phase"]["pairs"]),
        "track_hold": all(r["screen_range"] <= TRACK_HOLD for r in rep["track_hold"]["shots"]),
        "pixel_scroll": all(r["ratio_err"] <= SCROLL_TOL for r in scroll),
        "parallax_order": rep["parallax"]["order_ok"],
        "footsteps": rep["footsteps"]["ok"],
        "head_turn": rep["head_turn"]["n_over"] == 0,
    }
    rep["gates"] = gates
    rep["pass"] = all(gates.values())
    return rep
