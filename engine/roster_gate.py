"""Stage 0c roster check: every registry item, action clip, face mark and the back view on every body type.

    rep = run(what=("items", "clips", "marks", "back"), bodies=BODIES, only=None, out_dir=None)
    python tools/roster_check.py [--what items,clips,marks,back] [--bodies normal,kid] [--only drink,phone]
                                 [--out DIR] [--json OUT]

The roster is the registries themselves (engine/library/items, engine/library/clips, engine/marks.py): adding an
entry adds its cases here without writing a test (architecture.md rule 7). Each case is rendered on the body types
of the cast (BODIES: normal, saree, kid, old, heavy and the detail tier) and measured automatically:

* items (held in the right hand, the left hand, both hands for a two-hand item; worn; placed / thrown on the floor):
  the item is drawn (the frame with it minus the same frame with the items switched off), the grip is on it (the
  holding hand's joint within GRIP_R hand radii of the item's ink), it does not cover the face (a held item:
  FACE_COVER of the face box at most), a worn item sits on the body (WORN_OUT of its ink outside the figure's box at
  most), and the frame edge does not cut it;
* clips (every frame of the clip, a verb with PARTNER as its other role): no elbow / knee pops (rig_gate.limb_pops),
  bone lengths kept (rig_gate.limbs_attached), the performer's face and hands inside the frame, a held item on its
  holder's hand every frame, and in a verb the two faces never cover each other. A two-person clip is played in
  every VERB_SETS location with the doer on the LEFT and mirrored on the RIGHT, as a two-shot and as a `medium` on
  the doer (the pack importer's default size: the partner must stay drawn), and also fails on a camera that
  collapses (zoom under ZOOM_MIN, or under ZOOM_REL of the same shot without the clip), on either figure drawn
  smaller than FIG_MIN of the frame height, on a hit star away from the contact (STAR_R hand radii from the
  hand that lands, or from the palm a held item strikes) and on a struck item that misses the palm or runs on
  past it (STRIKE_OVER of the striker's hand radius);
* face marks (every mark on a mood that does not carry it, plus `marks: none`): the mark is drawn and stays round the
  head;
* back view (`back: true` at full, medium and close-up): drawn from behind (telemetry `back`, no foreground flag),
  in the same place and size as the front view, the feet on the ground.

Contact sheets (one PNG per item / clip, one for the marks, one for the back view; a failed tile is framed in red
and names its failures) go to out_dir.
"""
from __future__ import annotations

import contextlib
import json
import math
from pathlib import Path

import cairo
import numpy as np

from . import ROOT, W

BODIES = {"normal": "bunty", "saree": "mummy", "kid": "chintu", "old": "dadi", "heavy": "principal",
          "detail": "chanakya"}
PARTNER = "pappu"
MARK_EXTRA = ("tommy", "chudail")          # the face marks also on an animal and the ghost
ANIMAL_MARKS = ("sweat", "lines", "vein", "tears", "tear-stream", "stars", "zzz")
TW, TH = 240, 427                          # tile size (output px of a 720 x 1280 design frame scaled to 240 wide)
DIFF = 24                                  # an item pixel: some channel differs by more than this
DIFF_MARK = 12                             # a mark pixel (the blush is a soft tint: +24 red on a darker skin)
MIN_INK = 6                                # fewer differing pixels than this: not drawn
GRIP_R = 1.8                               # the holding hand's joint within this many hand radii of the item's ink
FACE_COVER = .35                           # a held item may cover at most this share of the face box
WORN_OUT = .15                             # at most this share of a worn item's ink outside the figure's box
MARK_OUT = .1                              # ... of a mark's ink outside the box round the head
EDGE = 1                                   # px: ink this close to the tile edge is cut by the frame
POP_PX = 40.0 * TW / 1080                  # rig_gate.POP_PX at the tile scale
BACK_IOU = .6                              # the back view's figure box against the front view's
FEET_PX = 2.0
SIZES_BACK = ("full", "medium", "close-up")
FACE_ATTACH = ("head", "ears", "face", "mouth")        # worn items that belong on the face / head
FACE_OK = {"mic", "lollipop", "whistle"}               # held items meant to be near the mouth
HUG_FACES = .75                            # a hug's two heads side by side may share this much of the smaller face box
VERB_SETS = ("home", "office", "street", "gym")        # a two-person clip is checked in each, doer left and right
VERB_SIZES = ("two-shot", "medium")        # ... at each size (medium: the pack importer's default for a line)
SIDES = ("left", "right")
ZOOM_MIN = .5                              # a two-shot camera under this zoom has collapsed (two tiny figures)
ZOOM_REL = .6                              # ... or under this share of the same shot's zoom without the clip
FIG_MIN = .2                               # each figure's height at least this share of the frame height
CHEEK_Y = (.55, .84)                       # a slap's hand lands between these shares of the face box height
STAR_R = 1.5                               # the hit star within this many hand radii (half the hand box) of contact
STRIKE_NEAR = 1.0                          # a struck palm within this many hand radii of the item's ink
STRIKE_OVER = 2.5                          # the item's ink at most this many striker hand radii past the palm


# ------------------------------------------------------------------ rendering
def _ep(cast, size="full", location="home", seconds=2.0, action=None, props=None, chars=None):
    who = chars or list(dict.fromkeys(e["who"] for e in cast))
    s = {"id": "01_roster", "location": location, "size": size, "cast": cast, "min_seconds": seconds}
    if action:
        s["action"] = action
    if props:
        s["props"] = props
    return {"format": 2, "id": "roster", "title": "roster", "genre": "comedy", "language": "hinglish",
            "characters": who, "shots": [s]}


def prepare(ep):
    from . import render
    import copy
    R = render.prepare(copy.deepcopy(ep), ROOT)
    R["_d"] = render.preview_lengths(R)[0]
    return R


def frame(R, t, tel=True, w=TW, h=TH):
    """-> (RGB24 surface, telemetry record or None) of the shot at time t, at w x h."""
    from . import render
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, w, h)
    rec = {} if tel else None
    d = R["_d"]
    fps = R["out"].fps
    t = min(max(0.0, t), d - 1.0 / fps)
    render.draw_full_frame(s, R, 0, t, d, 0.0, int(round(t * fps)), rec)
    return s, rec


def rgb(s):
    s.flush()
    a = np.ndarray((s.get_height(), s.get_stride() // 4), dtype=np.uint32, buffer=s.get_data())[:, :s.get_width()]
    return np.stack([(a >> 16) & 255, (a >> 8) & 255, a & 255], -1).astype(np.int16)


def ink(a, b, diff=DIFF):
    """Pixels that differ between two frames (bool mask)."""
    return (np.abs(rgb(a) - rgb(b)) > diff).any(-1)


@contextlib.contextmanager
def no_items():
    """Draw frames with every item switched off (the figure's pose unchanged): the reference an item's ink is
    measured against."""
    from . import rig, items
    saved = [(rig, "draw_held", rig.draw_held), (rig, "draw_item", rig.draw_item), (items, "draw_item", items.draw_item),
             (items, "draw_worn", items.draw_worn), (items, "draw_two_hand", items.draw_two_hand)]
    noop = lambda *a, **k: None   # noqa: E731
    try:
        for mod, name, _ in saved:
            setattr(mod, name, noop)
        yield
    finally:
        for mod, name, fn in saved:
            setattr(mod, name, fn)


# ------------------------------------------------------------------ measures
def _box_mask(m):
    ys, xs = np.nonzero(m)
    if not len(xs):
        return None
    return (float(xs.min()), float(ys.min()), float(xs.max() + 1), float(ys.max() + 1))


def _near(m, p):
    """Distance (px) from point p to the nearest pixel of mask m."""
    ys, xs = np.nonzero(m)
    if not len(xs):
        return math.inf
    return float(np.min(np.hypot(xs + .5 - p[0], ys + .5 - p[1])))


def _area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def _inter(a, b):
    return _area((max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])))


def _union(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _grow(b, gx, gy_top, gy_bot=None):
    gy_bot = gy_top if gy_bot is None else gy_bot
    return (b[0] - gx, b[1] - gy_top, b[2] + gx, b[3] + gy_bot)


def _outside_share(m, box):
    ys, xs = np.nonzero(m)
    if not len(xs):
        return 0.0
    out = (xs < box[0]) | (xs >= box[2]) | (ys < box[1]) | (ys >= box[3])
    return float(out.mean())


def _edge(m):
    return bool(m[:EDGE].any() or m[-EDGE:].any() or m[:, :EDGE].any() or m[:, -EDGE:].any())


def _char(rec, who):
    return next((c for c in rec.get("chars", []) if c["id"] == who), None)


def _hand(ch, i):
    """(joint point, radius px) of hand i (0 right, 1 left) from the telemetry."""
    j = ((ch.get("rig") or {}).get("j") or {}).get("hand") or []
    hb = ch.get("hands") or []
    r = (hb[i][2] - hb[i][0]) / 2 if i < len(hb) else 6.0
    return (tuple(j[i]) if i < len(j) else None), max(3.0, r)


# ------------------------------------------------------------------ items
def item_cases(iid):
    """The ways a registry item meets a body: [(case name, cast keys)]; [] for an item no body holds or wears."""
    from . import items
    e = items.get(iid)
    if e["holdable"]:
        if e["two_hand"]:
            return [("both", {"held": iid})]
        return [("right", {"held": {"right": iid}}), ("left", {"held": {"left": iid}})]
    if e["family"] == "worn":
        if e.get("attach") == "wrist":
            return [("right", {"wear": [{"item": iid, "hand": "right"}]})]
        return [("worn", {"wear": [iid]})]
    return []


def check_item_tile(iid, case, rec, m, who):
    from . import items
    e = items.get(iid)
    bad = []
    n = int(m.sum())
    if n < MIN_INK:
        return [f"not drawn ({n} px)"]
    ch = _char(rec, who)
    if ch is None:
        return ["figure not in the frame"]
    if _edge(m):
        bad.append("cut by the frame edge")
    face = ch.get("face")
    if case in ("right", "left", "both") and e["holdable"]:
        sides = (0, 1) if case == "both" else ((0,) if case == "right" else (1,))
        for i in sides:
            p, r = _hand(ch, i)
            if p is None:
                bad.append(f"{'RL'[i]} hand not measured")
                continue
            dist = _near(m, p)
            if dist > GRIP_R * r:
                bad.append(f"off the {'right' if i == 0 else 'left'} hand ({dist:.1f} px, hand r {r:.1f})")
        if face and iid not in FACE_OK:
            cov = float(m[int(max(0, face[1])):int(max(0, face[3])), int(max(0, face[0])):int(max(0, face[2]))].sum())
            share = cov / max(1.0, _area(face))
            if share > FACE_COVER:
                bad.append(f"covers the face ({share:.0%})")
    else:
        body = ch.get("body")
        box = _union(body, face) if body and face else (body or face)
        if box:
            if (e.get("attach") or "") in FACE_ATTACH and face:
                fw, fh = face[2] - face[0], face[3] - face[1]
                box = _grow(face, fw * .7, fh * .9, fh * .9)
            else:
                box = _grow(box, (box[2] - box[0]) * .12, (box[3] - box[1]) * .06)
            share = _outside_share(m, box)
            if share > WORN_OUT:
                bad.append(f"off the body ({share:.0%} outside)")
    return bad


def run_item(iid, bodies, size="full", t=1.0):
    """-> list of tile results for one item on every body."""
    from . import items
    out = []
    cases = item_cases(iid)
    if not cases:
        return [_standalone(iid)]
    for body, who in bodies.items():
        for case, keys in cases:
            R = prepare(_ep([dict({"who": who}, **keys)], size=size))
            s, rec = frame(R, t)
            with no_items():
                s0, _ = frame(R, t, tel=False)
            m = ink(s, s0)
            bad = check_item_tile(iid, case, rec, m, who)
            out.append({"kind": "item", "id": iid, "body": body, "who": who, "case": case, "ok": not bad,
                        "fail": bad, "surf": s, "ink": int(m.sum())})
    if iid in items.placed_ids():
        out.append(_standalone(iid))         # a holdable item also stands on a floor or a table
    return out


def _standalone(iid):
    """A placed or thrown-only item (no body holds or wears it): drawn alone, standing on a floor line at the scale
    a placed prop has beside an adult; drawn, standing on the line and inside the frame."""
    from . import items
    k = TW / W
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, TW, TH)
    c = cairo.Context(s)
    c.set_source_rgb(.93, .9, .84)
    c.paint()
    c.scale(k, k)
    fy = 1050.0
    c.set_source_rgb(.72, .6, .48)
    c.rectangle(0, fy, W, 1280 - fy)
    c.fill()
    ref = cairo.ImageSurface(cairo.FORMAT_RGB24, TW, TH)
    ref_c = cairo.Context(ref)
    ref_c.set_source_surface(s, 0, 0)
    ref_c.paint()
    phys_only = items.get(iid)["family"] == "thrown" and iid not in items.placed_ids()
    if phys_only:
        # a physics-only body (debris chips: outline made per body): drawn the way a physics block draws it
        from . import physics, flat
        for bb in physics.expand({"bodies": [{"item": iid, "x": W / 2, "y": fy - 40, "count": 5}], "seed": 3}, 2.0,
                                 {}):
            physics.draw_body(c, bb, bb["x"], fy - 40 + (bb["y"] - fy + 40) * .2, 0.0, flat.ink_width(1.0))
    else:
        items.draw_placed(c, iid, W / 2, fy, 1.6)
    m = ink(s, ref)
    bad = []
    n = int(m.sum())
    if n < MIN_INK:
        bad.append(f"not drawn ({n} px)")
    else:
        if _edge(m):
            bad.append("cut by the frame edge")
        bx = _box_mask(m)
        if not phys_only and abs(bx[3] - fy * k) > 2.5:
            bad.append(f"not standing on the floor ({bx[3] - fy * k:+.1f} px)")
    return {"kind": "item", "id": iid, "body": "floor", "who": "", "case": "placed", "ok": not bad,
            "fail": bad, "surf": s, "ink": n}


# ------------------------------------------------------------------ clips
def clip_episode(cid, who, location="home", side=None, partner=None, size="two-shot"):
    """A one-shot episode playing clip cid by `who` -> (episode, at, dur, partner). A verb: a shot of `size` (a
    two-shot, or the pack importer's default `medium` on the doer, its speaker) with the partner (PARTNER by
    default); side: where the doer stands (left / right, the partner opposite; None: the cast order places it)."""
    from . import clips
    e = clips.get(cid)
    at = .4
    if e["kind"] == "verb":
        dur = e["dur"]
        cast = [{"who": who}, {"who": partner or (PARTNER if who != PARTNER else BODIES["normal"])}]
        if side in SIDES:
            cast[0]["position"] = side
            cast[1]["position"] = "right" if side == "left" else "left"
        action = [{"clip": cid, "who": [cast[0]["who"], cast[1]["who"]], "at": f"{at}s"}]
        ep = _ep(cast, size=size, location=location, seconds=at + dur + .6, action=action)
        if size != "two-shot":
            ep["shots"][0]["focus"] = who           # a medium frames the doer (a pack line's speaker)
        return ep, at, dur, cast[1]["who"]
    dur = e["cycle"] * 2 if e["kind"] in ("loop", "gesture") else e["dur"]
    cast = [{"who": who, "do": [{"clip": cid, "at": f"{at}s", "dur": f"{dur}s"}]}]
    return _ep(cast, size="full", seconds=at + dur + .6), at, dur, None


def check_clip(frames, who, partner, tw=TW, th=TH, face_cover=.5):
    """Telemetry checks over consecutive frames -> list of failure strings (first frame of each kind). face_cover:
    the share of the smaller face box the two faces may share (a hug's heads meet cheek to cheek: HUG_FACES)."""
    from . import rig_gate
    tel = {"width": tw, "height": th, "frames": frames}
    bad = []
    _, pops = rig_gate.limb_pops(tel, pop_px=POP_PX)
    if pops:
        p = pops[0]
        bad.append(f"limb jump: {p['who']} {p['joint']} {p['side']} {p['step_px']} px at frame {p['f']}"
                   + (f" (+{len(pops) - 1} more)" if len(pops) > 1 else ""))
    _, br = rig_gate.limbs_attached(tel, tol=1.5)
    if br:
        b = br[0]
        bad.append(f"limb stretched: {b['who']} {b['bone']} {b['side']} {b['dev_px']} px at frame {b['f']}"
                   + (f" (+{len(br) - 1} more)" if len(br) > 1 else ""))
    seen = set()
    for fr in frames:
        chs = {c["id"]: c for c in fr.get("chars", [])}
        ch = chs.get(who)
        if ch is None:
            continue
        face = ch.get("face")
        if face and "face" not in seen and (face[0] < -EDGE or face[1] < -EDGE or face[2] > tw + EDGE or
                                            face[3] > th + EDGE):
            seen.add("face")
            bad.append(f"face out of frame at frame {fr['f']}")
        for i in (0, 1):
            p, _ = _hand(ch, i)
            if p and f"hand{i}" not in seen and not (-EDGE <= p[0] <= tw + EDGE and -EDGE <= p[1] <= th + EDGE):
                seen.add(f"hand{i}")
                bad.append(f"{'right' if i == 0 else 'left'} hand out of frame at frame {fr['f']}")
        for o in fr.get("objs", []):
            if o.get("kind") != "held" or o.get("holder") not in chs or f"obj{o['id']}" in seen:
                continue
            hc = chs[o["holder"]]
            b = o["box"]
            best = math.inf
            rr = 6.0
            for i in (0, 1):
                p, r = _hand(hc, i)
                if p is None:
                    continue
                dx = max(b[0] - p[0], 0, p[0] - b[2])
                dy = max(b[1] - p[1], 0, p[1] - b[3])
                if math.hypot(dx, dy) < best:
                    best, rr = math.hypot(dx, dy), r
            if best > GRIP_R * rr:
                seen.add(f"obj{o['id']}")
                bad.append(f"{o['id']} off {o['holder']}'s hand at frame {fr['f']} ({best:.1f} px)")
        if partner and partner in chs and "faces" not in seen:
            a, b = face, chs[partner].get("face")
            if a and b and _inter(a, b) > face_cover * min(_area(a), _area(b)):
                seen.add("faces")
                bad.append(f"faces overlap at frame {fr['f']}")
    return bad


def check_pair_camera(frames, who, partner, base_zoom, th=TH):
    """A two-person clip's framing -> failures: the camera never collapses (zoom under ZOOM_MIN, or under ZOOM_REL
    of the shot without the clip) and both figures stay drawn at FIG_MIN of the frame height or more."""
    bad, seen = [], set()
    for fr in frames:
        z = float((fr.get("cam") or {}).get("zoom") or 1.0)
        if "zoom" not in seen and (z < ZOOM_MIN or (base_zoom and z < ZOOM_REL * base_zoom)):
            seen.add("zoom")
            bad.append(f"camera collapsed: zoom {z:.2f}" + (f" (without the clip {base_zoom:.2f})" if base_zoom else "")
                       + f" at frame {fr['f']}")
        chs = {c["id"]: c for c in fr.get("chars", []) if not c.get("offscreen")}
        for w in (who, partner):
            if w in seen:
                continue
            ch = chs.get(w)
            if ch is None:
                seen.add(w)
                bad.append(f"{w} not drawn at frame {fr['f']}")
                continue
            b = ch.get("body") or ch.get("face")
            if b and (b[3] - b[1]) < FIG_MIN * th:
                seen.add(w)
                bad.append(f"{w} drawn small ({(b[3] - b[1]) / th:.0%} of the frame height) at frame {fr['f']}")
    return bad


def check_hit(R, rec, who, partner, cid, f):
    """The contact frame of a two-person clip -> failures: the hit star sits on the contact (the hand that lands, or
    the palm a held item strikes), and a struck item crosses the palm without running on past it."""
    from . import clips
    e = clips.get(cid)
    bad = []
    chs = {c["id"]: c for c in rec.get("chars", [])}
    A, B = chs.get(who), chs.get(partner)
    if A is None or B is None:
        return bad
    k = float(rec.get("_scale", TW / W))
    hands = [(_hand(c, i), c["id"]) for c in (A, B) for i in (0, 1)]
    hands = [(p, r, w) for (p, r), w in hands if p is not None]
    star = [x for x in (rec.get("extras") or {}).get("fx") or [] if x["id"] == "impact-star" and x.get("anchor")]
    key = clips._hit_key(e, e["roles"][0])
    # a held item strikes the partner's hand (a ruler on the palm); a bare hand lands on the cheek (a slap)
    strike = key is not None and key["partner"] in ("hand", "palm") and \
        bool((e["tracks"].get(e["roles"][0]) or {}).get("item"))
    if key is not None and key["partner"] in ("cheek", "cheek-other"):
        fb = B.get("face")
        ta = [h for h in (_hand(A, 0), _hand(A, 1)) if h[0] is not None]
        if fb and ta:
            p, r = min(ta, key=lambda h: math.dist(h[0], ((fb[0] + fb[2]) / 2, (fb[1] + fb[3]) / 2)))
            fy = (p[1] - fb[1]) / max(1.0, fb[3] - fb[1])
            if not (fb[0] - r <= p[0] <= fb[2] + r) or not CHEEK_Y[0] <= fy <= CHEEK_Y[1]:
                bad.append(f"hand lands off the cheek (at {fy:.0%} of the face height) at frame {f}")
    for x in star[:1]:
        sp = (x["anchor"][0] * k, x["anchor"][1] * k)
        p, r, w = min(hands, key=lambda h: math.dist(h[0], sp) / h[1])
        if math.dist(p, sp) > STAR_R * r:
            bad.append(f"hit star {math.dist(p, sp):.0f} px from the contact at frame {f}")
    if strike:
        s1, _ = frame(R, f / R["out"].fps)
        with no_items():
            s0, _ = frame(R, f / R["out"].fps)
        m = ink(s1, s0)
        # the palm: the partner's hand nearest the striker's hands
        pa = [(_hand(B, i)) for i in (0, 1)]
        pa = [h for h in pa if h[0] is not None]
        ta = [h for h in (_hand(A, 0), _hand(A, 1)) if h[0] is not None]
        if pa and ta and m.any():
            palm, pr = min(pa, key=lambda h: min(math.dist(h[0], t[0]) for t in ta))
            tr = max(t[1] for t in ta)
            near = _near(m, palm)
            if near > STRIKE_NEAR * pr:
                bad.append(f"struck item misses the palm by {near:.0f} px at frame {f}")
            sg = 1.0 if B["body"][0] + B["body"][2] > A["body"][0] + A["body"][2] else -1.0
            ys, xs = np.nonzero(m)
            over = float(np.max(sg * (xs + .5 - palm[0])))
            if over > STRIKE_OVER * tr:
                bad.append(f"struck item runs {over:.0f} px past the palm at frame {f}")
    return bad


def clip_cases(cid):
    """[(location, side, size)] a clip is checked in: a two-person clip in every VERB_SETS location with the doer on
    each side, as a two-shot and as VERB_SIZES' other sizes (the pack importer's default `medium`: the partner must
    stay drawn); a one-person clip at home."""
    from . import clips
    if clips.get(cid)["kind"] == "verb":
        return [(loc, side, sz) for sz in VERB_SIZES for loc in VERB_SETS for side in SIDES]
    return [("home", None, "full")]


def run_clip(cid, bodies, cols=6, every=1, cases=None):
    from . import clips
    out = []
    e = clips.get(cid)
    for case_ in (cases or clip_cases(cid)):
        loc, side = case_[0], case_[1]
        size = case_[2] if len(case_) > 2 else ("two-shot" if e["kind"] == "verb" else "full")
        for body, who in bodies.items():
            ep, at, dur, partner = clip_episode(cid, who, loc, side, size=size)
            R = prepare(ep)
            fps = R["out"].fps
            f0, f1 = int(round(max(0.0, at - .1) * fps)), int(round((at + dur + .1) * fps))
            frames, tiles = [], []
            pick = {int(round(f0 + (f1 - f0) * j / max(1, cols - 1))) for j in range(cols)}
            fh = None
            if e["kind"] == "verb" and e.get("hit") is not None:
                inst = clips.instances(R["shots"][0], R["_d"], fps)[0]
                fh = int(round((inst["at"] + inst["dur"] * e["hit"]) * fps))
                pick = sorted(pick)
                pick[min(range(len(pick)), key=lambda j: abs(pick[j] - fh))] = fh      # the contact frame shown
                pick = set(pick)
            hit_rec = None
            for f in range(f0, f1 + 1, every):
                s, rec = frame(R, f / fps)
                rec["f"], rec["s"] = f, 0
                frames.append(rec)
                if f == fh:
                    hit_rec = rec
                if f in pick or (every > 1 and any(abs(f - q) < every / 2 + .01 for q in pick)):
                    tiles.append((f / fps, s))
            bad = check_clip(frames, who, partner, face_cover=HUG_FACES if e.get("space") == "close" else .5)
            if e["kind"] == "verb":
                # the same pair's two-shot without the clip (a medium of one figure is no measure for a pair)
                ep0 = dict(ep, shots=[{**{k: v for k, v in ep["shots"][0].items() if k != "action"},
                                       "size": "two-shot"}])
                R0 = prepare(ep0)
                _, rec0 = frame(R0, .5)
                bad += check_pair_camera(frames, who, partner, float((rec0.get("cam") or {}).get("zoom") or 0.0))
                if hit_rec is not None:
                    bad += check_hit(R, hit_rec, who, partner, cid, fh)
            case = (f"{loc}, doer {side}" + (f", {size}" if size != "two-shot" else "")) if side else ""
            out.append({"kind": "clip", "id": cid, "body": body, "who": who, "partner": partner, "ok": not bad,
                        "fail": bad, "tiles": tiles[:cols], "frames": len(frames), "case": case,
                        "location": loc, "side": side, "size": size})
    return out


# ------------------------------------------------------------------ face marks
def mark_mood(mark):
    return "angry" if mark in ("blush",) else "happy"


def run_marks(bodies, marks=None, extra=MARK_EXTRA, t=1.0):
    from . import marks as marks_mod
    names = list(marks or marks_mod.MARKS) + ["none"]
    who_list = list(bodies.items()) + [(w, w) for w in extra]
    out = []
    for mk in names:
        for body, who in who_list:
            animal = who == "tommy"
            if animal and mk not in ANIMAL_MARKS:
                continue
            mood = "angry" if mk == "none" else mark_mood(mk)
            base = {"who": who, "mood": mood}
            R1 = prepare(_ep([dict(base, marks=mk)], size="medium"))
            R0 = prepare(_ep([base], size="medium"))
            s, rec = frame(R1, t)
            s0, _ = frame(R0, t, tel=False)
            m = ink(s, s0, DIFF_MARK)
            bad = []
            n = int(m.sum())
            ch = _char(rec, who)
            if mk == "none":
                if who in BODIES.values() and who != BODIES["detail"] and n < 3:
                    bad.append("the mood's own mark stayed on")
            elif n < 3:
                bad.append(f"not drawn ({n} px)")
            elif ch and ch.get("face"):
                f = ch["face"]
                fw, fh = f[2] - f[0], f[3] - f[1]
                share = _outside_share(m, _grow(f, fw * 1.0, fh * 1.3, fh * .6))
                if share > MARK_OUT:
                    bad.append(f"away from the head ({share:.0%} outside)")
            out.append({"kind": "mark", "id": mk, "body": body, "who": who, "mood": mood, "ok": not bad,
                        "fail": bad, "surf": s, "ink": n})
    return out


# ------------------------------------------------------------------ back view
def run_back(bodies, sizes=SIZES_BACK, t=1.0):
    out = []
    for body, who in bodies.items():
        for size in sizes:
            R1 = prepare(_ep([{"who": who, "back": True}], size=size))
            R0 = prepare(_ep([{"who": who}], size=size))
            s, rec = frame(R1, t)
            s0, rec0 = frame(R0, t)
            bad = []
            ch, ch0 = _char(rec, who), _char(rec0, who)
            if ch is None:
                bad.append("figure not in the frame")
            else:
                if not ch.get("back"):
                    bad.append("not drawn from behind (telemetry)")
                if ch.get("fg"):
                    bad.append("treated as an over-the-shoulder foreground")
                if int(ink(s, s0).sum()) < MIN_INK:
                    bad.append("looks the same as the front view")
                if ch0 and ch.get("body") and ch0.get("body"):
                    a, b = _union(ch["body"], ch["face"]), _union(ch0["body"], ch0["face"])
                    iou = _inter(a, b) / max(1.0, _area(a) + _area(b) - _inter(a, b))
                    if iou < BACK_IOU:
                        bad.append(f"moved against the front view (box overlap {iou:.0%})")
                r = ch.get("rig") or {}
                if size == "full" and r.get("sole") and not r.get("air"):
                    dv = max(abs(v - r["ground"]) for v in r["sole"])
                    if dv > FEET_PX:
                        bad.append(f"feet off the ground ({dv:.1f} px)")
            out.append({"kind": "back", "id": size, "body": body, "who": who, "ok": not bad, "fail": bad,
                        "surf": s, "front": s0})
    return out


# ------------------------------------------------------------------ contact sheets
LABEL_H = 34


def _label(c, x, y, text, col=(1, 1, 1), size=12):
    c.set_source_rgb(*col)
    c.select_font_face("Sans")
    c.set_font_size(size)
    c.move_to(x, y)
    c.show_text(text)


def _sheet(rows, title, path, tw=TW, th=TH):
    """rows: [(row label, [(tile label, surface, failures)])] -> PNG."""
    cols = max((len(r[1]) for r in rows), default=1)
    head = 30
    Wd = max(tw * cols, 600)
    Hd = head + (th + LABEL_H) * len(rows)
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, Wd, Hd)
    c = cairo.Context(out)
    c.set_source_rgb(.12, .12, .14)
    c.paint()
    _label(c, 8, 20, title, size=15)
    for r, (rl, tiles) in enumerate(rows):
        y = head + r * (th + LABEL_H)
        for j, (tl, s, fail) in enumerate(tiles):
            x = j * tw
            c.set_source_surface(s, x, y + LABEL_H)
            c.paint()
            if fail:
                c.set_source_rgb(.9, .1, .1)
                c.set_line_width(4)
                c.rectangle(x + 2, y + LABEL_H + 2, tw - 4, th - 4)
                c.stroke()
            _label(c, x + 5, y + 14, (rl + " / " if j == 0 else "") + tl)
            if fail:
                _label(c, x + 5, y + 29, "; ".join(fail)[:46], col=(1, .45, .45), size=10)
    path.parent.mkdir(parents=True, exist_ok=True)
    out.write_to_png(str(path))
    return path


def sheets(results, out_dir):
    out_dir = Path(out_dir)
    paths = []
    by = {}
    for r in results:
        by.setdefault((r["kind"], r["id"] if r["kind"] in ("item", "clip") else ""), []).append(r)
    for (kind, iid), rs in by.items():
        if kind == "item":
            rows = {}
            for r in rs:
                rows.setdefault(r["case"], []).append((r["body"], r["surf"], r["fail"]))
            paths.append(_sheet([(k, v) for k, v in rows.items()], f"item {iid}", out_dir / "items" / f"{iid}.png"))
        elif kind == "clip":
            # one sheet per location (a two-person clip: the doer left and right on every body)
            # (and per size: a medium's sheet is <id>@<location>-medium)
            by_loc = {}
            for r in rs:
                sz = r.get("size") if r.get("size") not in (None, "two-shot", "full") else ""
                by_loc.setdefault((r.get("location") or "home", sz), []).append(r)
            for (loc, sz), rl in by_loc.items():
                rows = [(r["body"] + (f" ({r['who']}, doer {r['side']})" if r.get("side") else ""),
                         [(f"t={t:.2f}", s, r["fail"] if j == 0 else []) for j, (t, s) in enumerate(r["tiles"])])
                        for r in rl]
                name = (iid if loc == "home" else f"{iid}@{loc}") + (f"-{sz}" if sz else "")
                paths.append(_sheet(rows, f"clip {iid}" + (f" in {loc}" if len(by_loc) > 1 else "")
                                    + (f", {sz}" if sz else ""), out_dir / "clips" / f"{name}.png"))
        elif kind == "mark":
            rows = {}
            for r in rs:
                rows.setdefault(r["id"], []).append((f"{r['body']} ({r['mood']})", r["surf"], r["fail"]))
            paths.append(_sheet([(k, v) for k, v in rows.items()], "face marks (cast `marks:` on a mood without them)",
                                out_dir / "marks.png"))
        elif kind == "back":
            rows = {}
            for r in rs:
                rows.setdefault(r["body"], []).append((r["id"], r["surf"], r["fail"]))
                if r["id"] == "full":
                    rows[r["body"]].insert(0, ("front, full", r["front"], []))
            paths.append(_sheet([(k, v) for k, v in rows.items()], "back view (`back: true`)",
                                out_dir / "back.png"))
    items_ = [r for r in results if r["kind"] == "item" and r.get("case") in ("right", "both", "worn", "placed")
              and r["body"] in ("normal", "floor")]
    if items_:
        per = 10
        rows = [(f"{k + 1}", [(r["id"], r["surf"], r["fail"]) for r in items_[k:k + per]])
                for k in range(0, len(items_), per)]
        paths.append(_sheet(rows, "every item (normal body, right hand / worn / placed)", out_dir / "items_overview.png"))
    return paths


# ------------------------------------------------------------------ the run
def run(what=("items", "clips", "marks", "back"), bodies=None, only=None, out_dir=None, every=1, progress=None):
    from . import items, clips, marks as marks_mod
    bodies = dict(bodies or BODIES)
    res = []
    say = progress or (lambda *_: None)
    if "items" in what:
        for iid in items.ids():
            if only and iid not in only:
                continue
            say(f"item {iid}")
            res += run_item(iid, bodies)
    if "clips" in what:
        for cid in clips.ids():
            if only and cid not in only:
                continue
            say(f"clip {cid}")
            res += run_clip(cid, bodies, every=every)
    if "marks" in what:
        mk = [m for m in marks_mod.MARKS if not only or m in only] if only else None
        if not only or mk:
            say("face marks")
            res += run_marks(bodies, mk)
    if "back" in what:
        say("back view")
        res += run_back(bodies)
    paths = sheets(res, out_dir) if out_dir else []
    return {"results": res, "sheets": [str(p) for p in paths], "failed": [r for r in res if not r["ok"]]}


def report(rep):
    """JSON-safe summary of a run."""
    def clean(r):
        return {k: v for k, v in r.items() if k not in ("surf", "front", "tiles")}
    res = rep["results"]
    kinds = {}
    for r in res:
        k = kinds.setdefault(r["kind"], {"cases": 0, "failed": 0})
        k["cases"] += 1
        k["failed"] += 0 if r["ok"] else 1
    return {"cases": len(res), "failed": len(rep["failed"]), "by_kind": kinds,
            "failures": [clean(r) for r in rep["failed"]], "sheets": rep["sheets"],
            "bodies": BODIES, "tile": [TW, TH], "design_width": W}


def write_json(rep, path):
    Path(path).write_text(json.dumps(report(rep), indent=1), encoding="utf-8")
