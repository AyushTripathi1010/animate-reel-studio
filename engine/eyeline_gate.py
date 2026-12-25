"""S7 gate: eyelines, head-before-body turns, 180-degree sides, listeners looking at the speaker.

Telemetry measures (chars[] look fields written by stage2.look_record, shots[] scene fields by telemetry.header):

    eyeline(tel)      every aimed, open eye of every character looking at a character: the angle between the drawn
                      pupil offset (pupil centre - eye centre, screen px) and the line from that eye to the target's
                      eyes (the target's own eye centres in the same frame; an off-shot target: the point the
                      engine placed on its side of the scene). Also the vertical eyeline (pupil up/down matches a
                      face above/below) and the head (turned towards the target's side, pitched up/down with it).
    head_lead(tel)    every body turn (chars[].facing changes) that comes with a head turn the same way: frames by
                      which the head (chars[].ht) started first.
    sides(tel)        per scene: every pair of characters on screen together keeps its left/right order from shot
                      to shot (unless the shot has `cross: true`), and every look at a character points to the side
                      where that character stands in the scene (close-ups and reverse shots included).
    listener(tel)     every listener with an automatic look looks at the speaker.

Pixels: pixel_eyeline(R, ...) renders sample frames' character layers alone and measures the drawn pupil (dark
pixels inside the eye white, holes filled) against the eye centre and the target.
"""
import math

import numpy as np
import cairo

EYELINE_MAX = 10.0        # degrees (RENDERER_DECISION S7 gate)
HEAD_LEAD_MIN = 2         # frames
VERT_MIN = 5.0            # degrees: a target this far above/below must move the pupil up/down
PITCH_MIN = 8.0           # degrees: ... and pitch the head
HEAD_SETTLE = .6          # s after a look change before the head must point at the new target
MIN_PUPIL_PX = .75        # a pupil offset shorter than this (a tiny far-away face) has no measurable direction


def _ang(v):
    return math.degrees(math.atan2(v[1], v[0]))


def _diff(a, b):
    d = (a - b + 180.0) % 360.0 - 180.0
    return abs(d)


def _frames_by_shot(tel):
    out = {}
    for fr in tel["frames"]:
        out.setdefault(fr["s"], []).append(fr)
    return out


def _target_point(fr, ch):
    """Screen point a character's eyeline should hit: the target's eye centres in this frame (same pane), else the
    engine's look point (an off-shot or framed-out target)."""
    who = ch.get("look_who")
    if not who or who == "item":
        return None
    if not ch.get("look_virtual"):
        for o in fr.get("chars", []):
            if o["id"] == who and o.get("back"):
                break       # an over-the-shoulder foreground: looked at where it stands in the world (look_pt)
            if o["id"] == who and o.get("pane", 0) == ch.get("pane", 0) and o.get("eye_pts"):
                cs = [e["c"] for e in o["eye_pts"]]
                return (sum(c[0] for c in cs) / len(cs), sum(c[1] for c in cs) / len(cs))
    return tuple(ch["look_pt"]) if ch.get("look_pt") else None


def _measurable(ch):
    return (ch.get("eye_pts") and ch.get("look_who") and ch.get("look_who") != "item" and not ch.get("glance") and
            not ch.get("back") and not ch.get("offscreen") and ch.get("opacity", 1.0) >= .5)


def eyeline(tel, limit=EYELINE_MAX):
    """-> {n, max, p95, mean, over, n_over, vertical: {n, bad}, head: {n, bad_yaw, bad_pitch}, items}."""
    errs, over, vbad, vn, yaw_bad, pitch_bad, hn, tiny = [], [], [], 0, [], [], 0, 0
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            if not _measurable(ch):
                continue
            tp = _target_point(fr, ch)
            if tp is None:
                continue
            for k, e in enumerate(ch["eye_pts"]):
                if e["mode"] not in ("open", "heart") or not e.get("aimed"):
                    continue
                c, p = e["c"], e["p"]
                vp = (p[0] - c[0], p[1] - c[1])
                vt = (tp[0] - c[0], tp[1] - c[1])
                if math.hypot(*vp) < MIN_PUPIL_PX or math.hypot(*vt) < 1.0:
                    tiny += 1
                    continue
                d = _diff(_ang(vp), _ang(vt))
                errs.append(d)
                if d > limit:
                    over.append({"f": fr["f"], "shot": fr["s"], "who": ch["id"], "eye": k, "err": round(d, 2),
                                 "target": ch["look_who"]})
                el = math.degrees(math.atan2(-vt[1], abs(vt[0])))
                if abs(el) > VERT_MIN:
                    vn += 1
                    if (vp[1] < 0) != (vt[1] < 0):
                        vbad.append({"f": fr["f"], "who": ch["id"], "elev": round(el, 1)})
            # the head: turned to the target's side, pitched with a clearly higher/lower face
            cs = [e["c"] for e in ch["eye_pts"]]
            ec = (sum(c[0] for c in cs) / len(cs), sum(c[1] for c in cs) / len(cs))
            vt = (tp[0] - ec[0], tp[1] - ec[1])
            # a head still turning to a new target (look_t: s since the target changed) is not checked yet
            walking = (ch.get("walk") or {}).get("moving") or (ch.get("look_t") is not None and
                                                                ch["look_t"] < HEAD_SETTLE)
            fw = (ch["face"][2] - ch["face"][0]) if ch.get("face") else 0
            if not walking and abs(vt[0]) > fw:
                hn += 1
                if ch.get("ht") is not None and abs(ch["ht"]) > 1e-3 and (ch["ht"] > 0) != (vt[0] > 0):
                    yaw_bad.append({"f": fr["f"], "who": ch["id"], "ht": ch["ht"], "dx": round(vt[0], 1)})
            el = math.degrees(math.atan2(-vt[1], abs(vt[0]) or 1e-6))
            if abs(el) > PITCH_MIN and ch.get("hp") is not None and "rig" in ch and ch["rig"].get("joints"):
                if (ch["hp"] > 0) != (el > 0):
                    pitch_bad.append({"f": fr["f"], "who": ch["id"], "hp": ch["hp"], "elev": round(el, 1)})
    a = np.array(errs) if errs else np.zeros(0)
    return {"n": len(errs), "max": round(float(a.max()), 3) if len(a) else None,
            "p95": round(float(np.percentile(a, 95)), 3) if len(a) else None,
            "mean": round(float(a.mean()), 3) if len(a) else None, "limit": limit, "over": over[:40],
            "n_over": len(over), "tiny": tiny,
            "vertical": {"n": vn, "bad": vbad[:20], "n_bad": len(vbad)},
            "head": {"n": hn, "bad_yaw": yaw_bad[:20], "n_bad_yaw": len(yaw_bad), "bad_pitch": pitch_bad[:20],
                     "n_bad_pitch": len(pitch_bad)}}


def _onsets(vals, eps):
    """Frame indices where a still series starts moving (|step| > eps after a still frame or the start)."""
    out = []
    moving = False
    for n in range(1, len(vals)):
        mv = abs(vals[n] - vals[n - 1]) > eps
        if mv and not moving:
            out.append(n - 1)
        moving = mv
    return out


def head_lead(tel, min_frames=HEAD_LEAD_MIN, eps=.004):
    """Every body turn with a head turn the same way: head onset frames before the body onset.
    -> {turns: [...], n, min_lead, n_bad, body_only}."""
    tracks = {}
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            if ch.get("facing") is None or ch.get("ht") is None:
                continue
            tracks.setdefault((fr["s"], ch["i"], ch.get("pane", 0)), []).append((fr["f"], ch["facing"], ch["ht"],
                                                                                 ch["id"]))
    turns, body_only = [], []
    fps = float(tel.get("fps") or 30)
    win = int(round(.6 * fps))
    for key, seq in tracks.items():
        seq = [q for q in seq]
        # split into runs of consecutive frames
        runs, cur = [], [seq[0]]
        for q in seq[1:]:
            if q[0] == cur[-1][0] + 1:
                cur.append(q)
            else:
                runs.append(cur)
                cur = [q]
        runs.append(cur)
        for run in runs:
            fs = [q[1] for q in run]
            hs = [q[2] for q in run]
            for b0 in _onsets(fs, eps):
                # the body's turn direction over its move
                b1 = b0
                while b1 + 1 < len(fs) and abs(fs[b1 + 1] - fs[b1]) > eps:
                    b1 += 1
                db = fs[b1] - fs[b0]
                if abs(db) < .02:
                    continue
                # the head's move that is under way at the body onset (or starts within the window)
                h0 = None
                for n in range(b0, max(-1, b0 - win), -1):
                    if n + 1 < len(hs) and (hs[n + 1] - hs[n]) * db > 0 and abs(hs[n + 1] - hs[n]) > eps:
                        h0 = n
                    else:
                        if h0 is not None:
                            break
                if h0 is None:
                    # the head moves first only later (or not at all) -> body led or turned alone
                    later = next((n for n in range(b0, min(len(hs) - 1, b0 + win))
                                  if (hs[n + 1] - hs[n]) * db > 0 and abs(hs[n + 1] - hs[n]) > eps), None)
                    if later is None:
                        body_only.append({"shot": key[0], "i": key[1], "who": run[0][3], "f": run[b0][0],
                                          "body": round(db, 3)})
                        continue
                    lead = b0 - later
                else:
                    lead = b0 - h0
                turns.append({"shot": key[0], "i": key[1], "who": run[0][3], "body_f": run[b0][0],
                              "lead": int(lead), "body": round(db, 3)})
    bad = [t for t in turns if t["lead"] < min_frames]
    return {"turns": turns, "n": len(turns), "min_lead": min((t["lead"] for t in turns), default=None),
            "n_bad": len(bad), "bad": bad[:20], "body_only": body_only[:20], "n_body_only": len(body_only),
            "min_frames": min_frames}


def _face_x(ch):
    if ch.get("eye_pts"):
        return sum(e["c"][0] for e in ch["eye_pts"]) / len(ch["eye_pts"])
    f = ch["face"]
    return (f[0] + f[2]) / 2


def sides(tel):
    """180-degree rule per scene. -> {scenes, pairs_checked, cuts, flips: [...], n_flips, look_side: {n, bad}}."""
    shots = {sh["index"]: sh for sh in tel.get("shots", [])}
    by = _frames_by_shot(tel)
    est = {}            # (scene, a, b) -> +1 if a left of b
    flips, checked, cuts = [], 0, 0
    look_n, look_bad = 0, []
    for si in sorted(by):
        sh = shots.get(si, {})
        sc = sh.get("scene")
        if sc is None:
            continue
        frs = by[si]
        seq = sh.get("sides") or []

        def order(fr):
            xs = {}
            for ch in fr.get("chars", []):
                if ch.get("pane", 0) or ch.get("offscreen") or ch["id"] in xs:
                    continue
                xs[ch["id"]] = _face_x(ch)
            return xs
        first, last = order(frs[0]), order(frs[-1])
        ids = sorted(first)
        for x in range(len(ids)):
            for y in range(x + 1, len(ids)):
                a, b = ids[x], ids[y]
                if abs(first[a] - first[b]) < 1.0:
                    continue
                s = 1 if first[a] < first[b] else -1
                key = (sc, a, b)
                if key in est and not sh.get("cross"):
                    checked += 1
                    if est[key] != s:
                        flips.append({"shot": si, "id": sh.get("id"), "pair": [a, b], "was": est[key], "now": s})
        cuts += 1
        for a in last:
            for b in last:
                if a < b and abs(last[a] - last[b]) >= 1.0:
                    est[(sc, a, b)] = 1 if last[a] < last[b] else -1
        # every look at a character points to that character's side of the scene
        for fr in frs:
            for ch in fr.get("chars", []):
                who = ch.get("look_who")
                if not _measurable(ch) or who in (None, "item") or ch["id"] not in seq or who not in seq:
                    continue
                tp = _target_point(fr, ch)
                if tp is None:
                    continue
                look_n += 1
                want = 1 if seq.index(who) > seq.index(ch["id"]) else -1
                got = 1 if tp[0] > _face_x(ch) else -1
                if want != got:
                    look_bad.append({"f": fr["f"], "shot": si, "who": ch["id"], "at": who})
    return {"pairs_checked": checked, "shots": cuts, "flips": flips[:20], "n_flips": len(flips),
            "look_side": {"n": look_n, "bad": look_bad[:20], "n_bad": len(look_bad)}}


def listener(tel):
    """Every listener (not the speaker) with an automatic look looks at the speaker, when the speaker belongs to the
    scene (a cut turn: for the first CUT_TURN s after a cut a listener may still look at the previous speaker).
    -> {n, ok, share, bad}."""
    from .eyeline import CUT_TURN
    shots = {sh["index"]: sh for sh in tel.get("shots", [])}
    n, ok, bad = 0, 0, []
    for fr in tel["frames"]:
        sh = shots.get(fr["s"], {})
        sp = sh.get("speaker")
        if not sp or sp not in (sh.get("sides") or []):
            continue
        for ch in fr.get("chars", []):
            if ch["id"] == sp or not ch.get("look_auto") or ch.get("back") or "look_who" not in ch:
                continue
            n += 1
            if ch.get("look_who") == sp or (fr["t"] < CUT_TURN - 1e-6 and ch.get("look_who")):
                ok += 1
            else:
                bad.append({"f": fr["f"], "shot": fr["s"], "who": ch["id"], "looks_at": ch.get("look_who"),
                            "speaker": sp})
    return {"n": n, "ok": ok, "share": round(ok / n, 4) if n else None, "bad": bad[:20], "n_bad": len(bad)}


# ------------------------------------------------------------------ pixels
def _layers_rgb(R, si, t, d):
    from . import shots as shots_mod
    spec = R["out"]
    probe = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    c = cairo.Context(probe)
    c.scale(spec.scale, spec.scale)
    rec = {"_scale": spec.scale, "_size": (spec.width, spec.height)}
    _, layers, _ = shots_mod.build_scene(c, R, si, t, d, .5 if R["shots"][si].get("speaker") else 0.0, rec)
    return c.get_matrix(), layers, rec


def _render_layer(layers, M, w, h, key, keystone=None):
    """One character layer drawn alone at output size (BGR), with the frame's keystone warp (low/high angles) as
    the final picture gets it."""
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    c = cairo.Context(s)
    c.set_matrix(M)
    for kind, k, fn in layers:
        if kind == "char" and k == key:
            fn(c)
    s.flush()
    st = s.get_stride()
    buf = np.ndarray((h, st // 4, 4), np.uint8, s.get_data())[:, :w].copy()
    if keystone:
        from .framing import keystone_pixels
        keystone_pixels(buf, float(keystone[0]), keystone[1])
    return buf[..., :3]     # BGR


def _pupil_px(img, c, r):
    """Centroid of the drawn pupil inside the eye white ellipse (centre c, half axes r, px) or None."""
    h, w = img.shape[:2]
    x0, x1 = int(max(0, c[0] - r[0] - 2)), int(min(w, c[0] + r[0] + 3))
    y0, y1 = int(max(0, c[1] - r[1] - 2)), int(min(h, c[1] + r[1] + 3))
    if x1 - x0 < 3 or y1 - y0 < 3:
        return None
    sub = img[y0:y1, x0:x1].astype(np.int32)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    inside = ((xx + .5 - c[0]) / (r[0] + 1.0)) ** 2 + ((yy + .5 - c[1]) / (r[1] + 1.0)) ** 2 <= 1.0
    # the pupil's own colour (rig: 1a0f12; BGR in memory), not the ink outline (22161f) around the white
    dark = inside & (np.abs(sub[..., 0] - 0x12) <= 3) & (np.abs(sub[..., 1] - 0x0f) <= 3) & \
        (np.abs(sub[..., 2] - 0x1a) <= 3)
    if dark.sum() < 3:
        return None
    # the centre of the pupil's extent: the highlight inside it and the anti-aliased rim (lost on every side alike)
    # do not move it, as they would move a centroid
    # stray anti-aliased pixels of the same colour elsewhere in the eye (outline joins): keep pixels with >= 3 of
    # their 8 neighbours in the mask
    pad = np.pad(dark, 1)
    nb = sum(pad[1 + dy:pad.shape[0] - 1 + dy, 1 + dx:pad.shape[1] - 1 + dx].astype(np.int32)
             for dy in (-1, 0, 1) for dx in (-1, 0, 1) if dy or dx)
    dark = dark & (nb >= 3)
    if dark.sum() < 3:
        return None
    ys, xs = np.nonzero(dark)
    cx = (xs.min() + xs.max()) / 2.0
    cy = (ys.min() + ys.max()) / 2.0
    return (float(cx + x0 + .5), float(cy + y0 + .5))


def pixel_eyeline(R, si, d, frames, limit=EYELINE_MAX):
    """Drawn pupils of every aimed, lid-free open eye in the given frames of shot si (each character layer rendered
    alone at output size). -> {n, max, mean, p95, items, over}."""
    spec = R["out"]
    w, h = spec.width, spec.height
    errs, items, offs = [], [], []
    for f in frames:
        t = f / spec.fps
        M, layers, rec = _layers_rgb(R, si, t, d)
        fr = {"chars": rec.get("chars", []), "f": f, "s": si}
        for ch in fr["chars"]:
            if not _measurable(ch):
                continue
            tp = _target_point(fr, ch)
            if tp is None:
                continue
            key = f"{ch['id']}#{ch['i']}" + (f"@{ch['pane']}" if ch.get("pane") else "")
            img = None
            for k, e in enumerate(ch["eye_pts"]):
                if e["mode"] != "open" or not e.get("aimed") or e.get("lid", 0) > 0 or min(e["r"]) < 4:
                    continue
                if img is None:
                    img = _render_layer(layers, M, w, h, key, (rec.get("cam") or {}).get("keystone"))
                p = _pupil_px(img, e["c"], e["r"])
                if p is None:
                    continue
                c = e["c"]
                vp = (p[0] - c[0], p[1] - c[1])
                vt = (tp[0] - c[0], tp[1] - c[1])
                if math.hypot(*vp) < 1.5:
                    continue
                dd = _diff(_ang(vp), _ang(vt))
                errs.append(dd)
                offs.append(math.hypot(p[0] - e["p"][0], p[1] - e["p"][1]))
                items.append({"f": f, "who": ch["id"], "eye": k, "err": round(dd, 2),
                              "pupil_px": [round(p[0], 1), round(p[1], 1)], "pupil_tel": e["p"],
                              "off_px": round(offs[-1], 2)})
    a = np.array(errs) if errs else np.zeros(0)
    return {"n": len(errs), "max": round(float(a.max()), 2) if len(a) else None,
            "mean": round(float(a.mean()), 2) if len(a) else None,
            "p95": round(float(np.percentile(a, 95)), 2) if len(a) else None,
            "max_off_px": round(max(offs), 2) if offs else None,
            "over": [i for i in items if i["err"] > limit][:20], "items": items[:200]}


def measure(tel):
    """All telemetry measures and their gates."""
    el = eyeline(tel)
    hl = head_lead(tel)
    sd = sides(tel)
    ls = listener(tel)
    gates = {
        "eyeline": el["n"] > 0 and el["n_over"] == 0,
        "vertical": el["vertical"]["n_bad"] == 0,
        "head_toward": el["head"]["n_bad_yaw"] == 0 and el["head"]["n_bad_pitch"] == 0,
        "head_lead": hl["n_bad"] == 0,
        "sides": sd["n_flips"] == 0 and sd["look_side"]["n_bad"] == 0,
        "listener": ls["n_bad"] == 0,
    }
    return {"eyeline": el, "head_lead": hl, "sides": sd, "listener": ls, "gates": gates, "pass": all(gates.values())}


def measure_episode(episode, root=None, durs=None, telemetry=None, pixel_every=6):
    """S7 gate over a format-2 episode: telemetry measures plus the pixel pupil check every `pixel_every`-th frame."""
    from . import ROOT, render, direction_check as dc
    root = root or ROOT
    R = render.prepare(episode, root)
    if not R.get("v2"):
        raise ValueError("eyeline gate needs a format-2 episode")
    durs = list(durs) if durs is not None else render.preview_lengths(R)
    tel = telemetry if telemetry is not None else dc.dry_telemetry(episode, root, durs)
    if isinstance(tel, dict) and tel.get("cuts"):
        from . import cutplan
        cutplan.apply_tel(R, tel)               # B1: the render's pieces, shot for shot
    rep = measure(tel)
    rep["episode"] = R["ep"]["id"]
    if pixel_every:
        fps = R["out"].fps
        px = []
        for si, d in enumerate(durs):
            n = int(round(d * fps))
            r = pixel_eyeline(R, si, d, range(1, n, pixel_every))
            if r["n"]:
                px.append(dict(r, shot=si))
        errs = [i["err"] for r in px for i in r["items"]]
        rep["pixel_eyeline"] = {"shots": [{k: v for k, v in r.items() if k != "items"} for r in px],
                                "n": sum(r["n"] for r in px),
                                "max": max((r["max"] for r in px), default=None),
                                "mean": round(float(np.mean(errs)), 2) if errs else None,
                                "max_off_px": max((r["max_off_px"] or 0 for r in px), default=None)}
        rep["gates"]["pixel_eyeline"] = bool(px) and all(r["max"] <= EYELINE_MAX for r in px)
        rep["pass"] = all(rep["gates"].values())
    return rep
