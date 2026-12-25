"""S8 + S9 gate: hands and objects actually touch (docs/SKILL_GAP_ANALYSIS.md section 3, "Hands and objects
actually touch?").

Telemetry (the sidecar's per-frame `contacts`, engine/contact.py telemetry):
* handshake: during contact the two clasping hand centres (from the solved rig, through each character's own
  camera matrix) are <= HS_TOL px apart on every frame; the shared hands bounce 2-3 times; the one offered the
  hand looks at it before the contact (when the offer is in the shot).
* give (and every object carried at the chest): the hand-to-grip distance is <= GRIP_TOL px on every frame; the
  object's holders run A -> both -> B with no frame where nobody holds it, and both hold it for >= BOTH_MIN frames.
* hug: while the embrace is closed (hold), each hugger's near hand lies on the other's body (inside its box,
  + HUG_TOL px).
* stand: the hips move forward (towards the facing) before they rise; sit: the chair squashes on landing.
* limbs (every frame, every pair of people side by side at one depth: same pane, scale and ground line, bodies
  not overlapping on screen): no elbow or hand joint inside another character's
  face box, and none inside the other's torso (shoulders to hips); the hands making a give or a handshake with
  that partner (while the action runs) and both huggers (while the hug runs) are the intended contact and are
  left out. A free arm (a hand held at the chest, a supporting hand, a gesture) never lands on a partner.
* mouth: no held item covers its holder's talking mouth (the mouth centre or the lower lip inside the item's box)
  for MOUTH_RUN frames in a row.

Pixels (render each layer alone at the output size, the same layers the picture uses):
* handshake: both characters draw ink at the shared point (within 1 px), and the two hand masks touch;
* give: the object's mask touches every holding hand's mask after a 2 px dilation;
* hug: the near arm is drawn after (over) the other's body and its hand pixels touch that body's mask.
"""
import json
import math
from pathlib import Path

import cairo
import numpy as np

from . import ROOT

HS_TOL = 1.0
GRIP_TOL = 2.0
BOTH_MIN = 3
HUG_TOL = 2.0
LIFT_PX = 2.0
LIMB_DEPTH = .7        # people whose rig scales differ more than this (one far behind) are not checked as a pair
GROUND_TOL = .05       # ... nor people whose ground lines differ by more than this share of the shorter one's height


def _frames(tel):
    return tel.get("frames") or []


def _runs(seq):
    out = []
    for v in seq:
        if out and out[-1][0] == v:
            out[-1][1] += 1
        else:
            out.append([v, 1])
    return out


def _peaks(ys):
    """Count downward bounces: local maxima of screen y (down) separated by a dip, on a short series."""
    n = 0
    for i in range(1, len(ys) - 1):
        if ys[i] > ys[i - 1] and ys[i] >= ys[i + 1] and ys[i] - min(ys) > .5:
            n += 1
    return n


def check(tel):
    """Telemetry gate -> report dict."""
    frames = _frames(tel)
    acts = {}
    held_n, held_bad, held_max = 0, [], 0.0
    for fr in frames:
        chars = {(c["id"]): c for c in fr.get("chars", [])}
        for c in fr.get("contacts") or ():
            if c["type"] == "held":
                for g in c.get("grips", ()):
                    held_n += 1
                    held_max = max(held_max, g["d"])
                    if g["d"] > GRIP_TOL:
                        held_bad.append({"f": fr["f"], "who": g["who"], "item": c.get("item"), "d": g["d"]})
                continue
            key = (fr["s"], c["type"], c["n"])
            acts.setdefault(key, []).append((fr, c, chars))
    hs, gv, hg, ss = [], [], [], []
    for (s, kind, n), rows in sorted(acts.items()):
        if kind == "handshake":
            hs.append(_handshake(s, n, rows))
        elif kind == "give":
            gv.append(_give(s, n, rows))
        elif kind == "hug":
            hg.append(_hug(s, n, rows))
        else:
            ss.append(_sit(s, kind, n, rows))
    mo = mouth_cover(frames)
    if tel.get("engine_rev") == 1 and mo["fail"]:
        # an older reel (engine/compat.py engine_rev 1) holds items where it always did: the mouth rule came with
        # Stage 0 (its hold keeps items under the mouth), so here it is advisory, not a failure
        mo = dict(mo, advisory=True)
        mo["pass"] = True
    rep = {"handshake": hs, "give": gv, "hug": hg, "sit_stand": ss,
           "held": {"grips": held_n, "max_d": round(held_max, 3), "fail": held_bad[:20], "pass": not held_bad},
           "limbs": limbs(frames), "mouth": mo}
    rep["pass"] = all(x["pass"] for x in hs + gv + hg + ss) and rep["held"]["pass"] and rep["limbs"]["pass"] and \
        rep["mouth"]["pass"]
    rep["summary"] = {
        "handshake_max_dist": max([x["max_dist"] for x in hs if x["contact_frames"]] or [None], key=lambda v: v or 0),
        "handshake_contact_frames": sum(x["contact_frames"] for x in hs),
        "grip_max_d": max([x["grip_max"] for x in gv] + [held_max] or [0.0]),
        "grip_checks": sum(x["grip_checks"] for x in gv) + held_n,
        "both_frames": [x["both_frames"] for x in gv],
    }
    return rep


def _inside(p, b):
    return b[0] <= p[0] <= b[2] and b[1] <= p[1] <= b[3]


def _core(c):
    """Screen x span of a character's face box and shoulders (the body without its arms)."""
    sh = c["rig"]["j"]["shoulder"]
    f = c["face"]
    return min(f[0], min(p[0] for p in sh)), max(f[2], max(p[0] for p in sh))


def _staged_apart(a, b):
    """True when two people are not side by side at one depth, so a limb over the other is depth staging and not a
    touch: other panes, rig scales apart (one far behind), feet on other ground lines (one in front), or the
    bodies themselves overlapping on screen (one staged in front of the other; the rig's clearance passes them
    too, engine/rig.py _clear_hands)."""
    if a.get("pane") != b.get("pane"):
        return True
    ka, kb = a["rig"].get("k", 1.0), b["rig"].get("k", 1.0)
    if not (LIMB_DEPTH <= ka / max(kb, 1e-9) <= 1 / LIMB_DEPTH):
        return True
    ha = a["body"][3] - a["body"][1]
    hb = b["body"][3] - b["body"][1]
    if abs(a.get("ground", a["body"][3]) - b.get("ground", b["body"][3])) > GROUND_TOL * min(ha, hb):
        return True
    ca, cb = _core(a), _core(b)
    return min(ca[1], cb[1]) > max(ca[0], cb[0])


def limbs(frames):
    """Limb gate (G6): elbow and hand joints of each character against every other's face box and torso box
    (shoulder span x, top shoulder to the lower hip). -> {checks, pairs, fail: [...], hits: {key: frames}, pass}."""
    n = 0
    bad = []
    runs = {}
    for fr in frames:
        chars = [c for c in fr.get("chars", ()) if (c.get("rig") or {}).get("j", {}).get("elbow")]
        if len(chars) < 2:
            continue
        hug, touch = set(), {}
        for c in fr.get("contacts") or ():
            if c["type"] == "hug":
                hug.add(frozenset(c["who"]))
            elif c["type"] in ("give", "handshake") and len(c.get("who", ())) == 2:
                for w_, hp in (c.get("hands") or {}).items():
                    other = [x for x in c["who"] if x != w_][0]
                    touch.setdefault((w_, other), []).append(hp)
        for a in chars:
            ja = a["rig"]["j"]
            for b in chars:
                if b is a or b["id"] == a["id"] or frozenset((a["id"], b["id"])) in hug:
                    continue
                if _staged_apart(a, b):
                    continue
                jb = b["rig"]["j"]
                sh, hp = jb["shoulder"], jb["hip"]
                torso = (min(p[0] for p in sh), min(p[1] for p in sh), max(p[0] for p in sh), max(p[1] for p in hp))
                face = b["face"]
                ok_hands = touch.get((a["id"], b["id"]), [])
                for part in ("elbow", "hand"):
                    for i, p in enumerate(ja[part]):
                        if part == "hand" and any(math.hypot(p[0] - q[0], p[1] - q[1]) <= 2.0 for q in ok_hands):
                            continue
                        n += 1
                        for where, box in (("face", face), ("torso", torso)):
                            if _inside(p, box):
                                key = f"shot {fr['s']} {a['id']} {part} {'RL'[i]} in {b['id']} {where}"
                                runs.setdefault(key, []).append(fr["f"])
                                if len(bad) < 40:
                                    bad.append({"f": fr["f"], "s": fr["s"], "who": a["id"], "part": part,
                                                "side": "RL"[i], "into": b["id"], "where": where,
                                                "pt": [round(p[0], 1), round(p[1], 1)]})
    hits = {k: {"frames": len(v), "first": v[0], "last": v[-1]} for k, v in runs.items()}
    return {"checks": n, "fail": bad, "hits": hits, "pass": not bad}


MOUTH_RUN = 3          # frames in a row a held item may cover its talking holder's mouth before it fails


def mouth_cover(frames):
    """A held item over its own holder's talking mouth (a closed notebook held up at the chin while the character
    talks): the mouth centre or the lower lip (rig record joint `mouth`) inside the item's box on MOUTH_RUN or more
    frames in a row -> {checks, fail: [...], hits: {key: frames}, pass}."""
    n = 0
    runs, cur = {}, {}
    for fr in frames:
        held = {}
        for o in fr.get("objs") or ():
            if o.get("kind") == "held" and o.get("holder") and o.get("box"):
                held.setdefault(o["holder"], []).append(o)
        now = set()
        for c in fr.get("chars", ()):
            mp = ((c.get("rig") or {}).get("j") or {}).get("mouth")
            if not mp or not c.get("talk") or c.get("opacity", 1) <= .05:
                continue
            for o in held.get(c["id"], ()):
                n += 1
                if any(_inside(p, o["box"]) for p in mp):
                    key = (fr["s"], c["id"], o["id"])
                    now.add(key)
                    run = cur.get(key)
                    if run is not None and run[1] == fr["f"] - 1:
                        run[1] = fr["f"]
                    else:
                        run = cur[key] = [fr["f"], fr["f"]]
                        runs.setdefault(key, []).append(run)
    bad, hits = [], {}
    for (s, who, item), rs in runs.items():
        for f0, f1 in rs:
            if f1 - f0 + 1 >= MOUTH_RUN:
                hits.setdefault(f"shot {s} {who}: {item} over the mouth", 0)
                hits[f"shot {s} {who}: {item} over the mouth"] += f1 - f0 + 1
                if len(bad) < 20:
                    bad.append({"s": s, "who": who, "item": item, "from_f": f0, "to_f": f1, "frames": f1 - f0 + 1})
    return {"checks": n, "fail": bad, "hits": hits, "pass": not bad}


def _handshake(s, n, rows):
    con = [(fr, c) for fr, c, _ in rows if c.get("contact")]
    dist = [c["dist"] for _, c in con]
    bad = [{"f": fr["f"], "dist": c["dist"]} for fr, c in con if c["dist"] > HS_TOL]
    # the bounces: the shaking part of the clasp (a still hold after it is not a bounce)
    ys = [c["hands"][c["who"][0]][1] for _, c in con if c.get("phase") != "hold"]
    bounces = _peaks(ys)
    phases = [c["phase"] for _, c, _ in rows]
    offered_here = "offer" in phases or "hesitate" in phases
    looked = sum(1 for _, c, _ in rows if c["phase"] in ("offer", "hesitate", "antic", "reach") and
                 c.get("look_b") == "item")
    whole = offered_here and bool(con)
    ok_b = (2 <= bounces <= 3) if whole else True
    ok_look = looked > 0 if offered_here else True
    return {"shot": s, "n": n, "who": rows[0][1]["who"], "contact_frames": len(con),
            "max_dist": round(max(dist), 3) if dist else None, "bounces": bounces, "look_frames": looked,
            "offer_in_shot": offered_here, "fail": bad[:20],
            "pass": bool(con) and not bad and ok_b and ok_look and all(c.get("ok", True) for _, c, _ in rows)}


def _give(s, n, rows):
    seq, bad, gmax, nchk = [], [], 0.0, 0
    who = rows[0][1]["who"]
    for fr, c, _ in rows:
        h = tuple(c.get("holders") or ())
        seq.append(h)
        for g in c.get("grips", ()):
            nchk += 1
            gmax = max(gmax, g["d"])
            if g["d"] > GRIP_TOL:
                bad.append({"f": fr["f"], "who": g["who"], "d": g["d"]})
    runs = _runs(seq)
    order = [r[0] for r in runs]
    A, B = who
    want = [(A,), (A, B), (B,)]
    # the action may start or end outside the shot: the observed runs must be a contiguous part of A, both, B
    ok_order = any(order == want[i:j] for i in range(3) for j in range(i + 1, 4))
    both = sum(r[1] for r in runs if len(r[0]) == 2)
    full = order == want
    ok_both = both >= BOTH_MIN if (A, B) in order else not full
    empty = any(len(r[0]) == 0 for r in runs)
    return {"shot": s, "n": n, "who": who, "item": rows[0][1].get("item"), "ownership": [[list(r[0]), r[1]] for r in runs],
            "both_frames": both, "grip_checks": nchk, "grip_max": round(gmax, 3), "fail": bad[:20],
            "pass": ok_order and ok_both and not empty and not bad and all(c.get("ok", True) for _, c, _ in rows)}


def _hug(s, n, rows):
    bad, chk, worst = [], 0, 0.0
    for fr, c, chars in rows:
        if not c.get("hold", c.get("wrap")):         # the embrace is closed (arms travel before and after)
            continue
        for who, hp in c["hands"].items():
            other = [w for w in c["who"] if w != who][0]
            ob = chars.get(other, {}).get("body")
            if not ob:
                continue
            chk += 1
            dx = max(ob[0] - hp[0], 0.0, hp[0] - ob[2])
            dy = max(ob[1] - hp[1], 0.0, hp[1] - ob[3])
            dd = math.hypot(dx, dy)
            worst = max(worst, dd)
            if dd > HUG_TOL:
                bad.append({"f": fr["f"], "who": who, "off_px": round(dd, 2)})
    return {"shot": s, "n": n, "who": rows[0][1]["who"], "checks": chk, "max_off": round(worst, 3),
            "fail": bad[:20], "pass": chk > 0 and not bad}


def _sit(s, kind, n, rows):
    mv = [(fr, c) for fr, c, _ in rows if c.get("phase") == "move"]
    out = {"shot": s, "n": n, "kind": kind, "who": rows[0][1]["who"], "frames": len(mv)}
    if not mv:
        out["pass"] = True
        return out
    p0 = mv[0][1]["pelvis"]
    facing = mv[0][0].get("chars", [])
    ch = next((c for c in facing if c["id"] == rows[0][1]["who"][0]), None)
    d = 1.0 if (ch or {}).get("facing", 1.0) >= 0 else -1.0
    if kind == "stand":
        fwd = next((fr["f"] for fr, c in mv if (c["pelvis"][0] - p0[0]) * d >= LIFT_PX), None)
        up = next((fr["f"] for fr, c in mv if p0[1] - c["pelvis"][1] >= LIFT_PX), None)
        out.update(hips_forward_f=fwd, rise_f=up, pass_=None)
        out["pass"] = fwd is not None and up is not None and fwd < up
    else:
        sq = max((c.get("squash", 0.0) for _, c in mv), default=0.0)
        down = next((fr["f"] for fr, c in mv if c["pelvis"][1] - p0[1] >= LIFT_PX), None)
        out.update(squash_max=round(sq, 3), sink_f=down)
        out["pass"] = sq > 0 and down is not None
    out.pop("pass_", None)
    return out


# ------------------------------------------------------------------ pixels
def _alpha(fns, M, w, h):
    s = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
    c = cairo.Context(s)
    c.set_matrix(M)
    for f in fns:
        f(c)
    s.flush()
    st = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_A8, w)
    return np.ndarray((h, st), np.uint8, s.get_data())[:, :w].copy() > 127


def _dilate(m, r=2):
    out = m.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx * dx + dy * dy > r * r:
                continue
            out |= np.roll(np.roll(m, dy, 0), dx, 1)
    return out


def _disc(shape, p, r):
    h, w = shape
    y, x = np.ogrid[:h, :w]
    return (x - p[0]) ** 2 + (y - p[1]) ** 2 <= r * r


def measure_frame(R, si, t, d, m=.4):
    """Pixel checks of one frame -> list of results."""
    from . import shots as shots_mod
    spec = R["out"]
    w, h = spec.width, spec.height
    probe = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    c = cairo.Context(probe)
    c.scale(spec.scale, spec.scale)
    rec = {"_scale": spec.scale, "_size": (w, h)}
    _, layers, _ = shots_mod.build_scene(c, R, si, t, d, m, rec)
    M = c.get_matrix()
    ks = (rec.get("cam") or {}).get("keystone")
    by_key = {}
    order = []
    for i, (kind, key, fn) in enumerate(layers):
        by_key.setdefault((kind, key), []).append(fn)
        order.append((kind, key))
    chars = {c_["id"]: c_ for c_ in rec.get("chars", [])}
    keys = {c_["id"]: f"{c_['id']}#{c_['i']}" for c_ in rec.get("chars", [])}

    def mask(kind, key):
        a = _alpha(by_key.get((kind, key), []), M, w, h)
        if ks:
            from . import framing
            a = framing.keystone_labels(a.astype(np.uint8), ks[0], ks[1]) > 0
        return a
    out = []
    for ct in rec.get("contacts") or ():
        if ct["type"] == "handshake" and ct.get("contact") and not ct.get("offscreen"):
            a, b = ct["who"]
            if a not in keys or b not in keys:
                continue
            ma, mb = mask("char", keys[a]), mask("char", keys[b])
            pt = ct["pt"]
            r = 1.5
            inside = pt[0] >= 0 and pt[1] >= 0 and pt[0] < w and pt[1] < h
            hit_a = bool((ma & _disc(ma.shape, pt, r)).any()) if inside else None
            hit_b = bool((mb & _disc(mb.shape, pt, r)).any()) if inside else None
            hr = max(6.0, chars[a]["rig"]["k"] * 40)
            ha = ma & _disc(ma.shape, ct["hands"][a], hr)
            hb = mb & _disc(mb.shape, ct["hands"][b], hr)
            touch = bool((_dilate(ha) & hb).any())
            out.append({"type": "handshake", "t": t, "s": si, "pt": pt, "ink_a": hit_a, "ink_b": hit_b, "touch": touch,
                        "pass": bool(hit_a) and bool(hit_b) and touch})
        elif ct["type"] == "give":
            key = next((k for (kd, k) in order if kd == "prop" and k.startswith(f"item:{ct['item']}#{ct['n']}")), None)
            if key is None:
                continue
            mi = mask("prop", key)
            res = {"type": "give", "t": t, "s": si, "holders": ct["holders"], "touch": {}}
            for g in ct.get("grips", ()):
                who = g["who"]
                if who not in keys:
                    continue
                mc = mask("char", keys[who])
                hr = max(6.0, chars[who]["rig"]["k"] * 30)
                hm = mc & _disc(mc.shape, g["hand"], hr)
                res["touch"][who] = bool((_dilate(hm) & mi).any())
            res["pass"] = bool(res["touch"]) and all(res["touch"].values())
            out.append(res)
        elif ct["type"] == "hug" and ct.get("hold", ct.get("wrap")):
            res = {"type": "hug", "t": t, "s": si, "over": {}, "touch": {}}
            for who in ct["who"]:
                other = [x for x in ct["who"] if x != who][0]
                if who not in keys or other not in keys:
                    continue
                k1, k2 = keys[who], keys[other]
                idx = [i for i, ok in enumerate(order) if ok == ("char", k1)]
                idx2 = [i for i, ok in enumerate(order) if ok == ("char", k2)]
                # the near arm is this character's last layer; the other's body is drawn before it
                fns1 = by_key[("char", k1)]
                near = _alpha([fns1[-1]], M, w, h) if len(fns1) > 1 else _alpha(fns1, M, w, h)
                body2 = mask("char", k2)
                res["over"][who] = bool(idx and idx2 and idx[-1] > min(idx2) and (near & body2).any())
                hr = max(6.0, chars[who]["rig"]["k"] * 30)
                hm = near & _disc(near.shape, ct["hands"][who], hr)
                res["touch"][who] = bool((_dilate(hm) & body2).any())
            res["pass"] = all(res["over"].values()) and all(res["touch"].values()) and bool(res["over"])
            out.append(res)
    return out


def measure_episode(episode, root=ROOT, every=2, tel=None, durs=None):
    """Pixel gate over the contact frames of an episode (format 2). tel: the render's sidecar (its contact frames
    are measured; durations from its header), else a dry preview timing. -> report."""
    from . import render
    R = render.prepare(episode, root)
    if isinstance(tel, dict) and tel.get("cuts"):
        from . import cutplan
        cutplan.apply_tel(R, tel)               # B1: the render's pieces, shot for shot
    if durs is None:
        if tel is not None:
            fps = tel["fps"]
            durs = [sh["frames"] / fps for sh in tel["shots"]]
        else:
            durs = render.preview_lengths(R)
    fps = R["out"].fps
    res = []
    n = 0
    for si, d in enumerate(durs):
        nf = int(round(d * fps))
        for f in range(nf):
            if n % every == 0:
                t = f / fps
                if _has_contact(R, si, t, d):
                    res += measure_frame(R, si, t, d)
            n += 1
    by = {}
    for r in res:
        by.setdefault(r["type"], []).append(r)
    rep = {k: {"frames": len(v), "fail": [x for x in v if not x["pass"]][:20], "pass": all(x["pass"] for x in v)}
           for k, v in by.items()}
    rep["pass"] = all(v["pass"] for v in rep.values() if isinstance(v, dict))     # (nothing to measure: vacuous)
    rep["frames"] = len(res)
    return rep


def _has_contact(R, si, t, d):
    from . import contact
    for a in contact.actions(R["shots"][si], d):
        if a["kind"] in ("give", "handshake", "hug") and a["at"] - .05 <= t <= a["at"] + a["dur"] + .05:
            return True
    return False


def format_report(rep, px=None):
    lines = []
    for x in rep["handshake"]:
        lines.append(f"handshake shot {x['shot']} {x['who']}: contact frames {x['contact_frames']}, max dist "
                     f"{x['max_dist']} px, bounces {x['bounces']}, looked at the hand {x['look_frames']} frames -> "
                     f"{'PASS' if x['pass'] else 'FAIL'}")
    for x in rep["give"]:
        lines.append(f"give shot {x['shot']} {x['item']} {x['who']}: ownership "
                     f"{' -> '.join('+'.join(o) + f' ({k})' for o, k in x['ownership'])}, both {x['both_frames']} frames,"
                     f" grip max {x['grip_max']} px over {x['grip_checks']} -> {'PASS' if x['pass'] else 'FAIL'}")
    for x in rep["hug"]:
        lines.append(f"hug shot {x['shot']} {x['who']}: {x['checks']} hand checks, max off body {x['max_off']} px -> "
                     f"{'PASS' if x['pass'] else 'FAIL'}")
    for x in rep["sit_stand"]:
        extra = (f"hips forward f{x.get('hips_forward_f')} before rise f{x.get('rise_f')}" if x["kind"] == "stand"
                 else f"squash {x.get('squash_max')}, sinks from f{x.get('sink_f')}")
        lines.append(f"{x['kind']} shot {x['shot']} {x['who']}: {x['frames']} frames, {extra} -> "
                     f"{'PASS' if x['pass'] else 'FAIL'}")
    hd = rep["held"]
    lines.append(f"held objects: {hd['grips']} grips, max {hd['max_d']} px -> {'PASS' if hd['pass'] else 'FAIL'}")
    lm = rep.get("limbs")
    if lm is not None:
        lines.append(f"limbs clear of faces and torsos: {lm['checks']} joint checks, "
                     f"{sum(h['frames'] for h in lm['hits'].values())} hits -> {'PASS' if lm['pass'] else 'FAIL'}")
        for k, h in list(lm["hits"].items())[:12]:
            lines.append(f"  {k}: {h['frames']} frames f{h['first']}-f{h['last']}")
    if not (rep["handshake"] or rep["give"] or rep["hug"] or rep["sit_stand"]):
        lines.append("no contact actions in this episode")
    if px is not None:
        if not px.get("frames"):
            lines.append("pixels: no contact frames to measure")
        for k, v in px.items():
            if isinstance(v, dict):
                lines.append(f"pixels {k}: {v['frames']} frames -> {'PASS' if v['pass'] else 'FAIL'}"
                             + (f" ({len(v['fail'])} failing)" if v["fail"] else ""))
    lines.append(f"CONTACT GATE: {'PASS' if rep['pass'] and (px is None or px['pass']) else 'FAIL'}")
    return "\n".join(lines)


def load(path):
    return json.loads(Path(path).read_text())
