"""G12 extras in the format-2 scene: FX accents (engine/fx.py), physics bodies (engine/physics.py) and data inserts
(engine/inserts.py). shots.build_scene calls `scene_layers` once the shot's own layers exist; the inserts are
drawn after the colour grade by render.draw_full_frame (`draw_post`), and appear in the matte through a layer.

Spaces: the "rest frame" is the shot's frame without its camera move (720 x 1280 design px). Physics and world-space
FX live there and are drawn through the frame's dynamic camera matrix `dyn`; screen-space FX and inserts are drawn
frame anchored. Characters are mapped into the rest frame through their own matrix (framed shots) or directly
(staged shots, whose cast is already in world = rest coordinates).
"""
import math

import cairo

from . import W, H
from . import fx as fx_mod, physics as phys_mod, inserts as ins_mod
from . import items as items_mod

PROBE_KEY = "_extras_probe"


def has_any(shot):
    return bool(shot.get("fx")) or isinstance(shot.get("physics"), dict) or isinstance(shot.get("insert"), dict)


def fx_list(shot):
    out = []
    for p in shot.get("fx") or []:
        if isinstance(p, str):
            p = {"id": p}
        if isinstance(p, dict) and p.get("id") in fx_mod.LIFE:
            out.append(p)
    return out


# ------------------------------------------------------------------ anchors
def _inv(M):
    Mi = cairo.Matrix(*M)
    try:
        Mi.invert()
    except cairo.Error:
        return cairo.Matrix()
    return Mi


def anchors(cast, dyn):
    """-> {who: {"face", "body", "hands", "feet", "held", "scale"}} boxes in rest-frame design px."""
    from . import stage2
    out = {}
    dinv = _inv(dyn)
    for st in cast or []:
        if "C" not in st or st["who"] in out:
            continue
        if st.get("_M") is not None and "pane" not in st:
            continue          # framed out of this camera (framing culls it), or not on stage yet
        try:
            a = stage2.anchors_for(st)
        except Exception:      # noqa: BLE001 - an anchor never breaks a frame
            continue
        M = st.get("_M")

        def tb(b, M=M):
            pts = [(b[0], b[1]), (b[2], b[1]), (b[0], b[3]), (b[2], b[3])]
            if M is not None:
                pts = [dinv.transform_point(*M.transform_point(*p)) for p in pts]
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            return (min(xs), min(ys), max(xs), max(ys))
        face = tb(a["face"])
        hc = a["rig"]["head"]
        if M is not None:
            hc = dinv.transform_point(*M.transform_point(*hc))
        cheeks = []
        if st["C"].get("kind", "human") == "human":
            # Stage 0c: the two cheek points (engine/clips.py anchor `cheek`, the point a slap's hand lands on)
            try:
                from . import clips as clips_mod
                _, J = stage2.posed(st)
                x0, g0 = st["root"]
                for sg_ in (1, -1):
                    p_ = clips_mod.anchor(st["C"], J, "cheek", "R", sg_)
                    p_ = (x0 + p_[0] * st["k"], g0 + p_[1] * st["k"])
                    if M is not None:
                        p_ = dinv.transform_point(*M.transform_point(*p_))
                    cheeks.append((float(p_[0]), float(p_[1])))
            except Exception:  # noqa: BLE001 - an anchor never breaks a frame
                cheeks = []
        out[st["who"]] = {"face": face, "cheeks": cheeks, "head": (float(hc[0]), float(hc[1])), "body": tb(a["body"]), "hands": [tb(h) for h in a["hands"]],
                          "feet": [tb(f) for f in a["feet"]], "held": [(n, tb(b)) for n, b in a["held"]],
                          "scale": max(.45, min(2.6, (face[3] - face[1]) / 110.0)), "k": st["k"],
                          "hand_r": st["C"].get("hand_r", 8.0)}
    return out


def _centre(b):
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def anchor_point(A, part, hand=None, toward_x=None):
    """Rest-frame point + box of a character part. cheek: the cheek nearer toward_x (a slap's partner; default the
    one on the screen-right side), the face centre on a figure without cheeks."""
    if part == "cheek":
        cs = A.get("cheeks") or []
        if not cs:
            return _centre(A["face"]), A["face"]
        p = min(cs, key=lambda q: abs(q[0] - toward_x)) if toward_x is not None else max(cs, key=lambda q: q[0])
        return p, A["face"]
    if part == "head":
        f = A["face"]
        return ((f[0] + f[2]) / 2, f[1] - (f[3] - f[1]) * .12), f
    if part == "hand":
        hs = A["hands"]
        if not hs:
            return _centre(A["body"]), A["body"]
        k = hand if isinstance(hand, int) and 0 <= hand < len(hs) else 0
        return _centre(hs[k]), hs[k]
    if part == "body":
        return _centre(A["body"]), A["body"]
    if part == "feet":
        fs = A["feet"]
        if fs:
            ys = max(f[3] for f in fs)
            xs = sum((f[0] + f[2]) / 2 for f in fs) / len(fs)
            return (xs, ys), (min(f[0] for f in fs), min(f[1] for f in fs), max(f[2] for f in fs), ys)
        b = A["body"]
        return ((b[0] + b[2]) / 2, b[3]), b
    return _centre(A["face"]), A["face"]


DEFAULT_PART = {"sweat": "face", "hearts": "head", "dust-cloud": "feet", "pow": "face", "impact-star": "face",
                "sparkles": "body"}


# ------------------------------------------------------------------ physics bake per shot
def probe(R, si, t, d):
    """Build shot si at time t on a 1x1 surface -> {"dyn": Matrix, "cast": [...]} (extras switched off)."""
    from . import shots
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    c = cairo.Context(surf)
    info = {}
    R[PROBE_KEY] = R.get(PROBE_KEY, 0) + 1
    try:
        shots.build_scene(c, R, si, t, d, 0.0, None, info=info)
    finally:
        R[PROBE_KEY] -= 1
    return info


def ground_of(A):
    ys = []
    for a in A.values():
        if a["feet"]:
            ys.append(max(f[3] for f in a["feet"]))
    return max(ys) if ys else None


def physics_bake(R, si, d):
    """The shot's baked physics (cached on R per (shot, duration)) or None."""
    shot = R["shots"][si]
    spec = shot.get("physics")
    if not R.get("v2") or not isinstance(spec, dict) or not spec.get("bodies"):
        return None
    cache = R.setdefault("_phys", {})
    key = (si, round(float(d), 6))
    if key in cache:
        return cache[key]
    fps = R["out"].fps if R.get("out") else 30
    inf0 = probe(R, si, 0.0, d)
    A0 = anchors(inf0.get("cast"), inf0.get("dyn", cairo.Matrix()))
    fl = spec.get("floor", "ground")
    if isinstance(fl, (int, float)) and not isinstance(fl, bool):
        floor = float(fl)
    else:
        g = ground_of(A0)
        floor = round(float(g), 1) if g is not None else round(H * .9, 1)
    heads = []
    for who in spec.get("heads") or []:
        a = A0.get(who)
        if a is None:
            continue
        f = a["face"]
        r = .49 * (f[2] - f[0])          # the skull: round about the rig's head centre, as wide as the face box
        heads.append((round(a["head"][0], 2), round(a["head"][1], 2), round(r, 2), who))
    # bodies without `size` keep the shot's scale: the hand size of the first character on screen
    r_def = None
    for st in inf0.get("cast") or []:
        if "C" in st and st["C"].get("kind") == "human" and st["who"] in A0:
            r_def = round(_hand_px(inf0, st["who"], A0[st["who"]]), 3)
            break
    spawns = {}
    for j, b in enumerate(spec.get("bodies") or []):
        if not isinstance(b, dict):
            continue
        who, hand = phys_mod.from_who(b)
        if not who:
            continue
        ts = phys_mod.spawn_time(b, d)
        inf = probe(R, si, max(0.0, ts - 1e-3), d)
        A = anchors(inf.get("cast"), inf.get("dyn", cairo.Matrix())).get(who)
        if A is None:
            continue
        item = b.get("item", "box")
        rid = items_mod.resolve(str(item))[0]
        held = [hb for n, hb in A["held"] if n == item or (rid and n == rid)] or [hb for _, hb in A["held"]]
        side = phys_mod.hand_side(hand)
        if held and side is None:
            pt = _centre(held[0])
        else:
            pt, _ = anchor_point(A, "hand", 1 if side == "L" else 0)
        # the body keeps the character's on-screen hand size: hand radius (rig units) * k * the matrix scale
        spawns[j] = {"pt": pt, "r": _hand_px(inf, who, A)}
    bk = phys_mod.bake(dict(spec, _heads=heads, _r=r_def), d, fps, floor, spawns)
    bk["heads"] = heads
    cache[key] = bk
    return bk


def _hand_px(inf, who, A):
    """Hand radius in rest-frame design px of character `who` (rig hand_r through its own scale and matrix)."""
    for st in inf.get("cast") or []:
        if st.get("who") != who or "C" not in st:
            continue
        r = st["C"].get("hand_r", 8.0) * st["k"]
        M = st.get("_M")
        if M is not None:
            dyn = inf.get("dyn", cairo.Matrix())
            mag = math.sqrt(abs(M.xx * M.yy - M.xy * M.yx)) / max(1e-6, math.sqrt(abs(dyn.xx * dyn.yy - dyn.xy * dyn.yx)))
            r *= mag
        return float(r)
    return phys_mod.DEFAULT_R


def physics_frame(bk, t):
    """-> [(body, x, y, angle)] visible at shot time t."""
    if bk is None:
        return []
    f = int(round(t * bk["fps"]))
    fr = bk["frames"]
    if fr.shape[1] == 0:
        return []
    f = max(0, min(fr.shape[0] - 1, f))
    out = []
    for j, bb in enumerate(bk["bodies"]):
        x, y, a, vis = fr[f, j]
        if vis > .5:
            out.append((bb, float(x), float(y), float(a)))
    return out


def resolve_fx(R, si, d, p):
    """An accent with `at: impact` (+ `body: <physics body id>`, `hit: n`) -> a copy placed at that impact (time
    and rest-frame point where the body touched), or None when there is no such impact."""
    if str(p.get("at", "")).strip().lower() != "impact":
        return p
    bk = physics_bake(R, si, d)
    if bk is None:
        return None
    want = p.get("body")
    rows = []
    for im in bk["impacts"]:
        bb = bk["bodies"][im["body"]]
        if want is None or bb["id"] == str(want) or bb["id"].startswith(f"{want}.") or \
                (bb["item"] == want and not any(b2["id"] == want for b2 in bk["bodies"])):
            rows.append((im, bb))
    k = int(p.get("hit", 1)) - 1
    if not rows or k >= len(rows) or k < 0:
        return None
    im, bb = rows[k]
    fps = bk["fps"]
    f = min(bk["frames"].shape[0] - 1, int(math.ceil(im["t"] * fps - 1e-9)))
    x, y = float(bk["frames"][f, im["body"], 0]), float(bk["frames"][f, im["body"], 1])
    w, h = phys_mod.dims(bb)
    if im["with"] == "static":
        y = min(bk["floor"], y + max(w, h) / 2) if abs(y - bk["floor"]) < max(w, h) * 1.5 else y
    elif im["with"].startswith("head:"):
        for hx, hy, hr, who in bk.get("heads") or []:
            if f"head:{who}" == im["with"]:
                ang = math.atan2(y - hy, x - hx)          # the contact point on the skull
                x, y = hx + hr * math.cos(ang), hy + hr * math.sin(ang)
    q = dict(p, at=f"{f / fps:.6f}s", x=round(x, 2), y=round(y, 2), _impact={"t": im["t"], "with": im["with"],
                                                                         "body": bb["id"]})
    if "scale" not in p:                 # sized like the object that landed (a phone: 1, a big box: more)
        q["scale"] = round(max(.4, min(3.0, bb["r"] / phys_mod.DEFAULT_R * (.7 if p["id"] == "dust-cloud" else .9))), 3)
    q.pop("of", None)
    return q


# ------------------------------------------------------------------ scene layers
def scene_layers(R, si, t, d, base, dyn, cast, tel=None):
    """-> {"back": [...], "front": [...], "top": [...]} layers (kind, key, draw(cc)) for this frame.

    base: the context matrix of the frame (device scale, plus a match cut's reframing); dyn: the camera's dynamic
    matrix in design units (world-space things are drawn through it)."""
    shot = R["shots"][si]
    out = {"back": [], "front": [], "top": []}
    if not R.get("v2") or R.get(PROBE_KEY) or not has_any(shot):
        return out
    fxs = fx_list(shot)
    need_anchor = any(p.get("of") for p in fxs)
    A = anchors(cast, dyn) if need_anchor else {}
    rec_fx, rec_ph = [], []
    for j, p in enumerate(fxs):
        p = resolve_fx(R, si, d, p)
        if p is None:
            continue
        t0, t1 = fx_mod.window(p, d)
        if t < t0 - 1e-9 or t > t1 + 1e-9:
            continue
        anc = None
        if p.get("of"):
            a = A.get(p["of"])
            if a is None:
                continue          # the character is not on screen on this frame
            part = p.get("part") or DEFAULT_PART.get(p["id"], "face")
            hand = p.get("hand")
            if part == "hand" and hand is None and A.get(p.get("_toward")) is not None and len(a["hands"]) > 1:
                # a two-person clip's fx on a hand: the hand held out towards the partner (a ruler on the palm)
                ox_ = _centre(A[p["_toward"]]["body"])[0]
                hand = min(range(len(a["hands"])), key=lambda k_: abs(_centre(a["hands"][k_])[0] - ox_))
            tx_ = _centre(A[p["_toward"]]["body"])[0] if A.get(p.get("_toward")) is not None else None
            pt, box = anchor_point(a, part, hand, tx_)
            anc = {"pt": pt, "box": box, "scale": a["scale"]}
        sp = fx_mod.space_of(p)

        def draw(cc, p=p, anc=anc, sp=sp, j=j):
            cc.save(); cc.set_matrix(base)
            if sp == "world":
                cc.transform(dyn)
            fx_mod.draw(cc, p, t, d, anc, seed=1000 + si * 37 + j)
            cc.restore()
        out[fx_mod.layer_of(p)].append(("fx", f"{p['id']}#{j}", draw))
        if tel is not None:
            rec_fx.append({"id": p["id"], "j": j, "space": sp, "layer": fx_mod.layer_of(p),
                           "of": p.get("of"), "anchor": None if anc is None else [round(v, 2) for v in anc["pt"]]})
    bk = physics_bake(R, si, d)
    if bk is not None:
        bodies = physics_frame(bk, t)
        for layer in ("back", "front"):
            sel = [b for b in bodies if b[0]["layer"] == layer]
            if not sel:
                continue

            def draw_ph(cc, sel=tuple(sel)):
                cc.save(); cc.set_matrix(base); cc.transform(dyn)
                for bb, x, y, a in sel:
                    phys_mod.draw_body(cc, bb, x, y, a, max(1.6, bb["r"] * .32))
                cc.restore()
            out[layer].append(("phys", f"physics@{layer}", draw_ph))
        if tel is not None:
            for bb, x, y, a in bodies:
                w, h = phys_mod.dims(bb)
                rr = math.hypot(w, h) / 2
                pts = [dyn.transform_point(x + dx, y + dy) for dx, dy in ((-rr, -rr), (rr, -rr), (-rr, rr), (rr, rr))]
                rec_ph.append({"id": bb["id"], "item": bb["item"], "x": round(x, 3), "y": round(y, 3),
                               "a": round(a, 4), "box": [round(min(p_[0] for p_ in pts), 2),
                                                        round(min(p_[1] for p_ in pts), 2),
                                                        round(max(p_[0] for p_ in pts), 2),
                                                        round(max(p_[1] for p_ in pts), 2)]})
    st = ins_mod.frame_state(R, si, t, d)
    if st is not None:
        def draw_ins(cc, st=st):
            cc.save(); cc.set_matrix(base)
            ins_mod.draw(cc, R, si, t, d, st)
            cc.restore()
        out["top"].append(("insert", f"insert:{st['spec']['kind']}", draw_ins))
    if tel is not None:
        k = float(tel.get("_scale", 1.0))
        ex = {}
        if rec_fx:
            ex["fx"] = rec_fx
        if bk is not None:
            ex["physics"] = {"bodies": [dict(r, box=[round(v * k, 2) for v in r["box"]]) for r in rec_ph],
                             "hash": bk["hash"], "floor": bk["floor"], "engine": bk["engine"],
                             "dyn": [round(float(v), 5) for v in dyn]}
        if st is not None:
            b = st["box"]
            ex["insert"] = {"kind": st["spec"]["kind"], "fi": st["fi"], "n": st["n"], "src": st["src"],
                            "box": [round(v * k, 2) for v in b],
                            "key": None if st["src"] != "manim" else str(st.get("dir", "")).rsplit("/", 1)[-1]}
        if ex:
            tel["extras"] = ex
    return out


def merge(layers, extra):
    """Insert the extra layers: back after the last background layer, front before the location foreground, top
    last."""
    layers = list(layers)
    if extra["back"]:
        k = max([i for i, L in enumerate(layers) if L[0] == "bg"] + [-1]) + 1
        layers[k:k] = extra["back"]
    if extra["front"]:
        fg = [i for i, L in enumerate(layers) if L[0] in ("fg", "wipe", "overlay")]
        k = fg[0] if fg else len(layers)
        layers[k:k] = extra["front"]
    return layers + extra["top"]


# ------------------------------------------------------------------ sound events (engine/sound.py)
def impact_on_screen(bk, im, margin=8.0):
    """Is the body inside the frame (rest coords) on the first frame that shows the impact?"""
    fr = bk["frames"]
    f = min(fr.shape[0] - 1, int(math.ceil(im["t"] * bk["fps"] - 1e-9)))
    x, y = float(fr[f, im["body"], 0]), float(fr[f, im["body"], 1])
    return -margin <= x <= W + margin and -margin <= y <= H + margin


IMPACT_MERGE = .12       # s: impacts closer than this make one sound (a cascade of books / debris is one crash)


def sound_events(R, si, d, fps):
    """-> [(t, kind, info)] of shot si: physics impacts (kind 'impact', info material / speed / body), fx hits and
    poofs (kind 'hit' / 'poof')."""
    shot = R["shots"][si]
    out = []
    if not R.get("v2"):
        return out
    bk = physics_bake(R, si, d)
    if bk is not None and shot["physics"].get("sound", True) is not False:
        rows = []
        for im in bk["impacts"]:
            bb = bk["bodies"][im["body"]]
            if not bb["sound"] or not impact_on_screen(bk, im):
                continue              # a landing outside the frame is not a visible action: no sound
            rows.append((im["t"], im["speed"], bb))
        rows.sort(key=lambda r: r[0])
        merged = []
        for t, spd, bb in rows:
            if merged and t - merged[-1][0] < IMPACT_MERGE:
                if spd > merged[-1][1]:
                    merged[-1] = (merged[-1][0], spd, bb, merged[-1][3] + 1)
                else:
                    merged[-1] = (merged[-1][0], merged[-1][1], merged[-1][2], merged[-1][3] + 1)
                continue
            merged.append((t, spd, bb, 1))
        for t, spd, bb, cnt in merged:
            if t >= d:
                continue
            out.append((t, "impact", {"material": phys_mod.SHAPES[bb["item"]][6], "speed": round(spd, 1),
                                      "body": bb["id"], "pieces": cnt}))
    for j, p in enumerate(fx_list(shot)):
        kind = fx_mod.SOUND.get(p["id"])
        if not kind or p.get("sound") is False:
            continue
        if str(p.get("at", "")).strip().lower() == "impact":
            continue            # the impact itself already makes its sound
        t0, _ = fx_mod.window(p, d)
        if t0 < d:
            out.append((t0, kind, {"fx": p["id"], "j": j}))
    return out


# ------------------------------------------------------------------ schema
def check_shot(where, s, v2, errs, warns):
    ids = {c.get("who") for c in (s.get("cast") or []) if isinstance(c, dict)}
    if s.get("fx") is not None:
        fx_mod.check(where, s.get("fx"), v2, errs, warns, ids)
    if s.get("physics") is not None:
        phys_mod.check(where, s.get("physics"), v2, errs, warns, ids)
        if v2 and isinstance(s.get("physics"), dict):
            held = {c.get("who"): c.get("held") for c in (s.get("cast") or []) if isinstance(c, dict)}
            for j, b in enumerate(s["physics"].get("bodies") or []):
                if isinstance(b, dict) and b.get("release"):
                    who, _ = phys_mod.from_who(b)
                    if who and not held.get(who):
                        warns.append(f"{where}, physics body {j + 1}: release, but '{who}' holds nothing "
                                     f"(give the cast entry held: {b.get('item', 'phone')})")
    if s.get("insert") is not None:
        ins_mod.check(where, s.get("insert"), v2, errs, warns)


# ------------------------------------------------------------------ render hooks
def prebake(R, durs, log=None):
    """Main process, before the frames: Manim inserts (cached PNG sequences the workers pick up) and every
    shot's physics. -> {"inserts": rows, "physics": [...], "seconds": {...}} (written as <video>.extras.json)."""
    import time
    out = {"inserts": [], "physics": [], "fx": [], "seconds": {}}
    if not R.get("v2"):
        return out
    t0 = time.time()
    out["inserts"] = ins_mod.bake(R, durs, log)
    out["seconds"]["inserts"] = round(time.time() - t0, 3)
    t0 = time.time()
    fps = R["out"].fps
    for i, s in enumerate(R["shots"]):
        bk = physics_bake(R, i, durs[i])
        if bk is not None:
            out["physics"].append(physics_record(i, s["id"], bk))
        for j, p in enumerate(fx_list(s)):
            q = resolve_fx(R, i, durs[i], p)
            if q is None:
                out["fx"].append({"shot": i, "id": s["id"], "j": j, "fx": p["id"], "missing": "no impact"})
                continue
            a, b = fx_mod.window(q, durs[i])
            out["fx"].append({"shot": i, "id": s["id"], "j": j, "fx": q["id"], "t0": round(a, 4), "t1": round(b, 4),
                              "space": fx_mod.space_of(q), "of": q.get("of"),
                              "impact": q.get("_impact")})
    out["seconds"]["physics"] = round(time.time() - t0, 3)
    out["fps"] = fps
    return out


def physics_record(i, sid, bk):
    fr = bk["frames"]
    return {"shot": i, "id": sid, "hash": bk["hash"], "engine": bk["engine"], "floor": bk["floor"],
            "substeps": bk.get("substeps"),
            "heads": [list(h) for h in bk.get("heads") or []], "fps": bk["fps"], "d": round(bk["d"], 6),
            "bodies": [{"id": b["id"], "item": b["item"], "r": round(b["r"], 4), "t0": round(b["t0"], 6),
                        "w": round(phys_mod.dims(b)[0], 3), "h": round(phys_mod.dims(b)[1], 3),
                        "poly": [[round(x, 3), round(y, 3)] for x, y in b["poly"]] if b.get("poly") else None}
                       for b in bk["bodies"]],
            "frames": [[[round(float(v), 4) for v in fr[f, j]] for j in range(fr.shape[1])] for f in range(fr.shape[0])],
            "impacts": bk["impacts"]}


def sidecar_path(video):
    from pathlib import Path
    v = Path(video)
    return v.with_name(v.stem + ".extras.json")


def write_sidecar(video, data):
    import json
    p = sidecar_path(video)
    p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return p
