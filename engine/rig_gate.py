"""S4 rig gate: measures ground contact, heights and hand attachment of format-2 (v2 rig) characters.

    rep = measure_episode(episode, every=3)        # pixels: renders each character layer alone at output size
    feet_on_ground(tel) / limbs_attached(tel) / height_ratio(tel)   # telemetry only (direction checker)
    python tools/rig_gate.py EPISODE [--every N] [--json OUT]

Gates (docs/SKILL_GAP_ANALYSIS.md S4, docs/ENGINE_V2_LOG.md G2):
* feet on the ground line +-1 px: for every standing character, the lowest drawn pixel row under each foot ends
  within 1 px of the ground line in the telemetry (the pixel measure renders the character layer alone, through the
  frame's camera, at output resolution; shadows are a separate floor layer and are not part of it);
* face-height ratio = height ratio +-5 %: for two characters drawn at one scale (one depth), the height of the head
  centre above each one's own ground line, in output pixels, has the ratio of their YAML heights;
* no floating hands: each forearm keeps its length (|elbow - hand| = forearm, |shoulder - elbow| = upper arm) and,
  in pixels, each hand belongs to the same connected blob as the body (comic marks such as a sweat drop may float).
"""
import math

import cairo
import numpy as np

from . import ROOT
from .metrics import label

FEET_TOL = 1.0              # px
HEIGHT_TOL = .05            # relative
BONE_TOL = 1.0              # px


# ------------------------------------------------------------------ telemetry checks (no pixels)
def _standing(ch):
    r = ch.get("rig")
    return r is not None and r.get("sole") and not r.get("air") and ch.get("opacity", 1) > .99


def feet_on_ground(tel, tol=FEET_TOL):
    """Every planted sole on its character's ground line. -> (max deviation px, bad items)."""
    worst, bad = 0.0, []
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            if not _standing(ch):
                continue
            r = ch["rig"]
            gl = r.get("sole_ground") or [r["ground"]] * len(r["sole"])
            wk = ch.get("walk") or {}
            pl = wk.get("planted") or ch.get("planted")
            for side, (v, g) in enumerate(zip(r["sole"], gl)):
                dv = v - g
                if dv < -tol * 3:          # a deliberately lifted foot (a step): not a contact
                    continue
                if pl and not pl[side]:
                    continue               # S6: a walker's swinging foot coming down; S7: a turning step
                worst = max(worst, abs(dv))
                if abs(dv) > tol:
                    bad.append({"f": fr["f"], "who": ch["id"], "dev_px": round(dv, 2)})
    return worst, bad


def limbs_attached(tel, tol=BONE_TOL):
    """Bone lengths kept every frame (the hand at the end of its forearm, the foot at the end of its shin)."""
    worst, bad = 0.0, []
    pairs = (("shoulder", "elbow", "upper"), ("elbow", "hand", "fore"), ("hip", "knee", "thigh"),
             ("knee", "ankle", "shin"))
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            r = ch.get("rig")
            if not r or not r.get("j"):
                continue
            j, b = r["j"], r["bones"]
            for a, c, bone in pairs:
                for i in range(2):
                    p, q = j[a][i], j[c][i]
                    dv = math.hypot(q[0] - p[0], q[1] - p[1]) - b[bone]
                    # telemetry rounds coordinates to 0.1 px: allow that on top of the tolerance
                    worst = max(worst, abs(dv))
                    if abs(dv) > tol + .15:
                        bad.append({"f": fr["f"], "who": ch["id"], "bone": bone, "side": "RL"[i],
                                    "dev_px": round(dv, 2)})
    return worst, bad


CROUCH_SKIP = .3            # a deliberate crouch (ducking, squatting) lowers the face on purpose


def height_ratio(tel, tol=HEIGHT_TOL, humans_only=True):
    """Pairs of characters at one depth (same scale k within 0.5 %): face height above the own ground line,
    ratio vs the YAML height ratio. Characters in a deliberate crouch (> CROUCH_SKIP) are left out; standing acting
    (breathing, a lean, a cower) stays in and must fit the tolerance. -> (max relative error, pairs checked, bad)."""
    worst, n, bad = 0.0, 0, []
    for fr in tel["frames"]:
        # a walker mid-stride is shorter by design (legs apart, the body bob: the walk gate measures that), so
        # only figures standing in place are compared
        chs = [ch for ch in fr.get("chars", []) if _standing(ch) and ch.get("height") and not ch.get("walk")
               and (not humans_only or ch["rig"].get("j")) and ch["rig"].get("crouch", 0.0) <= CROUCH_SKIP]
        for i in range(len(chs)):
            for j in range(i + 1, len(chs)):
                a, b = chs[i], chs[j]
                ka, kb = a["rig"]["k"], b["rig"]["k"]
                if abs(ka - kb) > .005 * max(ka, kb):
                    continue
                fa = a["rig"]["ground"] - a["rig"]["head"][1]
                fb = b["rig"]["ground"] - b["rig"]["head"][1]
                if fa <= 0 or fb <= 0:
                    continue
                err = (fa / fb) / (a["height"] / b["height"]) - 1
                n += 1
                worst = max(worst, abs(err))
                if abs(err) > tol:
                    bad.append({"f": fr["f"], "pair": [a["id"], b["id"]], "err": round(err, 4)})
    return worst, n, bad


# ------------------------------------------------------------------ pixel measure
def _layer_alpha(fn, M, w, h):
    s = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
    c = cairo.Context(s)
    c.set_matrix(M)
    fn(c)
    s.flush()
    st = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_A8, w)
    return np.ndarray((h, st), np.uint8, s.get_data())[:, :w].copy()


def measure_frame(R, si, t, d, m):
    """Pixel measurements of every v2 character in one frame -> list of dicts:
    who, sole_px (per foot: lowest drawn row's bottom edge under that foot, or None when off-frame), ground,
    sole_tel, dev (per foot, px), hands_attached (per hand: True/False/None off-frame), blobs (count >= 20 px)."""
    from . import shots as shots_mod
    spec = R["out"]
    w, h = spec.width, spec.height
    probe = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    c = cairo.Context(probe)
    c.scale(spec.scale, spec.scale)
    rec = {"_scale": spec.scale, "_size": (w, h)}
    _, layers, _ = shots_mod.build_scene(c, R, si, t, d, m, rec)
    M = c.get_matrix()
    by = {(ch["id"], ch["i"], ch.get("pane", 0)): ch for ch in rec.get("chars", [])}
    out = []
    # a character may be drawn as several layers with one key (a hug interleaves far arm / body / near arm of two
    # characters, engine/contact.py): measure the union of its layers
    groups = {}
    for kind, key, fn in layers:
        if kind == "char":
            groups.setdefault(key, []).append(fn)

    def union(fns):
        def draw(cc):
            for f_ in fns:
                f_(cc)
        return draw
    for key, fns in groups.items():
        kind, fn = "char", union(fns)
        who, i = key.rsplit("#", 1)
        i, _, pane = i.partition("@")          # split-screen panes: "who#i@pane"
        i, pane = int(i), int(pane or 0)
        ch = by.get((who, i, pane))
        if ch is None or not ch.get("rig") or ch.get("opacity", 1) < .99:
            continue
        r = ch["rig"]
        a = _layer_alpha(fn, M, w, h)
        mask = a > 127
        item = {"who": who, "i": i, "ground": r["ground"], "sole_tel": r["sole"], "air": r["air"],
                "sole_px": [], "dev": [], "hands_attached": [],
                "planted": (ch.get("walk") or {}).get("planted") or ch.get("planted")}   # S6 walk / S7 turning step: a lifted foot is no contact
        # feet: the lowest drawn row in the columns under each foot (humans: around each ankle; animals and
        # creatures: the whole figure)
        cols = []
        if r["j"].get("ankle"):
            half = max(6.0, r["k"] * 40)
            for ax, _ in r["j"]["ankle"]:
                cols.append((int(max(0, ax - half)), int(min(w, ax + half))))
        else:
            cols = [(0, w)] * len(r["sole"])
        rolled = bool(r.get("sole_ground"))     # a dutch angle tilts the sole: the column test needs level ground
        item["rolled"] = rolled
        # a split-screen pane clips its characters: measure inside the pane's viewport only
        vps = (rec.get("cam") or {}).get("viewports")
        vx0, vy0, vx1, vy1 = vps[ch.get("pane", 0)] if vps and ch.get("pane", 0) < len(vps) else (0, 0, w, h)
        for (x0, x1), sv in zip(cols, r["sole"]):
            if rolled or x1 <= x0 or sv >= min(h, vy1) - 2 or sv <= max(0, vy0) + 2:
                item["sole_px"].append(None); item["dev"].append(None)
                continue
            rows = np.flatnonzero(mask[:, x0:x1].any(axis=1))
            if not len(rows) or rows.max() >= h - 1:
                item["sole_px"].append(None); item["dev"].append(None)
                continue
            y = float(rows.max() + 1)
            item["sole_px"].append(y)
            item["dev"].append(round(y - sv, 2))
        # hands: the hand's pixels belong to the body's blob
        lab, sizes = label(mask)
        item["blobs"] = sum(1 for v in sizes.values() if v >= 20)
        if sizes:
            main = max(sizes, key=sizes.get)
            for hx, hy in r["j"].get("hand", []):
                xi, yi = int(round(hx)), int(round(hy))
                if not (max(3, vx0 + 3) <= xi < min(w, vx1) - 3 and max(3, vy0 + 3) <= yi < min(h, vy1) - 3):
                    item["hands_attached"].append(None)
                    continue
                win = lab[yi - 3:yi + 4, xi - 3:xi + 4]
                item["hands_attached"].append(bool((win == main).any()))
        out.append(item)
    return out, rec


def measure_episode(episode, root=ROOT, every=3, durs=None, shots=None):
    """Pixel rig gate over an episode (format 2). every: measure every n-th frame. -> report dict."""
    from . import render
    R = render.prepare(episode, root)
    if not R.get("v2"):
        raise ValueError("rig gate needs a format-2 episode")
    spec = R["out"]
    durs = list(durs) if durs is not None else render.preview_lengths(R)
    feet_dev, feet_n, hand_n, hand_bad, frames = 0.0, 0, 0, [], 0
    feet_bad = []
    tel = {"frames": []}
    n = 0
    for si, d in enumerate(durs):
        nf = int(round(d * spec.fps))
        for f in range(nf):
            if (shots is not None and si not in shots) or (n % every):
                n += 1
                continue
            t = f / spec.fps
            m = .5 if R["shots"][si].get("speaker") else 0.0
            items, rec = measure_frame(R, si, t, d, m)
            tel["frames"].append({"f": n, "s": si, "chars": rec.get("chars", [])})
            frames += 1
            for it in items:
                if it["air"]:
                    continue
                for side, (dv, st) in enumerate(zip(it["dev"], it["sole_tel"])):
                    if dv is None or st < it["ground"] - 3 * FEET_TOL:
                        continue
                    if it.get("planted") and not it["planted"][side]:
                        continue
                    feet_n += 1
                    feet_dev = max(feet_dev, abs(dv))
                    if abs(dv) > FEET_TOL:
                        feet_bad.append({"f": n, "shot": R["shots"][si]["id"], "who": it["who"], "dev_px": dv})
                for ok in it["hands_attached"]:
                    if ok is None:
                        continue
                    hand_n += 1
                    if not ok:
                        hand_bad.append({"f": n, "shot": R["shots"][si]["id"], "who": it["who"]})
            n += 1
    hr_worst, hr_n, hr_bad = height_ratio(tel)
    lb_worst, lb_bad = limbs_attached(tel)
    return {"episode": R["ep"]["id"], "frames_measured": frames, "every": every,
            "feet": {"contacts": feet_n, "max_dev_px": round(feet_dev, 2), "fail": feet_bad[:50],
                     "pass": not feet_bad and feet_n > 0},
            "hands": {"checked": hand_n, "floating": len(hand_bad), "fail": hand_bad[:50], "pass": not hand_bad},
            "bones": {"max_dev_px": round(lb_worst, 3), "fail": lb_bad[:50], "pass": not lb_bad},
            "height_ratio": {"pairs": hr_n, "max_err": round(hr_worst, 4), "fail": hr_bad[:50],
                             "pass": not hr_bad}}
