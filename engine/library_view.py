"""The owner's view of the registries: the "Props & screens" library of the Studio (docs/UI_GUIDE.md).

    entries()                    every item, phone screen and action clip as one card row: what it is, how to use it
                                 in plain words, the exact name for a script or an AI pack, the YAML to write
    entry(kind, id)              one row (kind: item | screen | clip), or None
    render(kind, id, what, dir)  -> Path of a picture drawn by the engine itself, cached in dir:
                                 what = thumb (PNG: an item in a hand / worn / on the floor, a phone screen, a key
                                 frame of a clip), anim (GIF: the clip played once), strip (PNG: 5 frames of a clip)

Nothing here reads an upload or a pack file: the rows come from the registries (engine/library/, library/_user/ and the
pack roots the loader already knows, all read with yaml.safe_load), and the pictures are ordinary engine renders of a
one-shot episode built in code. A cached picture is named by a hash of the entry's file, THUMB_REV and the engine's
code stamp, so a changed entry or drawing code draws it again by itself.
"""
from __future__ import annotations

import hashlib
import io
import re
import threading
from pathlib import Path

import cairo

from . import ROOT

THUMB_REV = 3
WHO = "bunty"                 # the person who holds, wears or acts in a picture (any body draws every entry)
PARTNER = "pappu"             # the second person of a two-person action
KINDS = ("item", "screen", "clip")
WHATS = ("thumb", "anim", "strip")
FAMILY = {"item": "items", "screen": "screens", "clip": "clips"}
IW, IH = 320, 240             # an item picture: a 4:3 crop round the item
FW, FH = 180, 320             # the 9:16 frame a screen / clip is drawn in (at twice this size)
CW, CH = 240, 320             # a clip picture: a 3:4 crop round the people
CLIP_ASPECT = CW / CH
SW, SH = 216, 380             # a screen picture: the phone
SCREEN_CROP = (.06, .1, .94, .93)   # the POV phone's share of the frame
STRIP_N = 5
ANIM_N = 12
_LOCK = threading.RLock()     # the renderer keeps per-frame module state: one picture at a time

# what a group is called on the cards (and the filter chips)
GROUPS = {"hand": "Hold", "two-hand": "Hold (both hands)", "worn": "Wear", "placed": "In the set",
          "thrown": "Throw", "move": "Action", "gesture": "Action", "loop": "Loop", "verb": "Two people",
          "screen": "Phone screen"}


def _words(i):
    return str(i).replace("-", " ")


def _an(w):
    return "an" if w[:1] in "aeiou" else "a"


# ------------------------------------------------------------------ rows
def _item_row(e):
    from . import items
    i = e["id"]
    w = _words(i)
    if e["holdable"]:
        two = i in set(items.two_hand_ids())
        grp = "two-hand" if two else "hand"
        how = ("Someone carries it in both hands." if two else "Someone holds it in one hand (one item per hand).")
        write = f"held: {i}"
        say = f"Pappu holds {_an(w)} {w}"
        adds = "held"
    elif e["family"] == "worn":
        grp = "worn"
        where = {"head": "on the head", "ears": "on the ears", "face": "on the face", "mouth": "in the mouth",
                 "neck": "round the neck", "chest": "on the chest", "back": "on the back", "waist": "at the waist",
                 "wrist": "on the wrist"}.get(e.get("attach") or "", "on the body")
        how = f"Someone wears it {where}."
        write = f"wear: [{{item: {i}, hand: right}}]" if e.get("attach") == "wrist" else f"wear: [{i}]"
        say = f"Bunty wears {_an(w)} {w}"
        adds = "wear"
    elif e["family"] == "placed":
        grp = "placed"
        how = "It stands in the set: on a table, a desk, a counter or the floor."
        write = f"props: [{{name: {i}, surface: table}}]"
        say = f"{_an(w).title()} {w} on the table"
        adds = "props"
    else:
        grp = "thrown"
        how = ("It flies, falls and bounces: a physics body of the shot, starting at x, y (or from: someone's hand)"
               " with a speed v.")
        write = f"physics: {{bodies: [{{item: {i}, x: 200, y: 300, v: [500, -600]}}]}}"
        # the summary's own words when it names one thing ("a stick of chalk"), else the name (debris)
        head = re.split(r"[(;,]", str(e.get("summary") or ""))[0].strip()
        say = (head[:1].upper() + head[1:] if head.lower().startswith(("a ", "an ")) else w.capitalize()) \
            + " flies across the room"
        adds = None
    if e["holdable"] and i in items.placed_ids() and e["family"] == "placed":
        how += " It can also stand in the set."
    return {"kind": "item", "id": i, "group": grp, "group_label": GROUPS[grp], "summary": e["summary"],
            "aliases": list(e.get("aliases") or []), "states": list(e.get("states") or []), "how": how,
            "write": write, "say": say, "adds": adds, "status": e.get("status", "ready")}


def _screen_row(e):
    i = e["id"]
    req = [k for k, p in e["params"].items() if p["required"]]
    ex = _screen_example(e)
    first = {k: ex[k] for k in req if k in ex and not isinstance(ex[k], (list, dict))}
    inner = ", ".join([f"screen: {i}"] + [f"{k}: {v}" for k, v in first.items()])
    write = f"held: {{item: phone, screen: {{{inner}}}}}"
    hosts = [h for h in e["hosts"] if h in ("pov", "held", "tv", "frame")]
    where = {"pov": "full screen (what the person sees)", "held": "on the phone in a hand", "tv": "on a TV",
             "frame": "in a photo frame on the wall"}
    how = "A phone screen: " + ", ".join(where[h] for h in hosts) + "." if hosts else "A screen."
    if req:
        how += " Needs: " + ", ".join(req) + "."
    say = {"incoming-call": "His phone rings: Mummy calling", "chat": "Riya's chat on his phone",
           "missed-calls": "27 missed calls from Mummy"}.get(
        i, f"His phone shows the {_words(i)}" + ("" if _words(i).endswith("screen") else " screen"))
    return {"kind": "screen", "id": i, "group": "screen", "group_label": GROUPS["screen"], "summary": e["summary"],
            "aliases": list(e.get("aliases") or []), "states": [], "how": how, "write": write, "say": say,
            "adds": "screen" if ("held" in hosts or "pov" in hosts) else None, "status": e.get("status", "ready"),
            "required": req, "params": {k: p["type"] for k, p in e["params"].items()}, "example": ex,
            "hosts": hosts}


def _clip_row(r):
    i = r["id"]
    k = r["kind"]
    w = _words(i)
    if k == "verb":
        how = "Two people: the first one does it to the second; both stay in the picture."
        write = f"action: [{{clip: {i}, who: [mummy, pappu]}}]"
        say = f"Mummy gives Pappu {_an(w)} {w}"
        adds = "action"
    elif k == "loop":
        how = "One person does it over and over (as long as you ask)."
        write = f"do: [{{clip: {i}, dur: 2s}}]"
        say = f"Bunty keeps on: {w}"
        adds = "do"
    else:
        how = "One person does it once."
        write = f"do: [{i}]"
        say = f"Bunty: {w}"
        adds = "do"
    if r.get("item"):
        how += f" Uses the {_words(r['item'])} (drawn by itself)."
    return {"kind": "clip", "id": i, "group": k, "group_label": GROUPS.get(k, "Action"), "summary": r["summary"],
            "aliases": list(r.get("aliases") or []), "states": [], "how": how, "write": write, "say": say,
            "adds": adds, "status": r.get("status", "ready"), "item": r.get("item"),
            "seconds": r.get("dur") or r.get("cycle")}


def entries():
    """Every item, screen and clip the engine has, in registry order (items, then screens, then clips)."""
    from . import clips, items, screens
    out = []
    ent = items.load()
    for i in items.ids():
        out.append(_item_row(ent[i]))
    for s in screens.ids():
        out.append(_screen_row(screens.get(s)))
    for r in clips.catalog():
        out.append(_clip_row(r))
    return out


def entry(kind, eid):
    if kind not in KINDS:
        return None
    return next((r for r in entries() if r["kind"] == kind and r["id"] == eid), None)


# ------------------------------------------------------------------ screen examples
def _screen_example(e):
    """The example values a screen is drawn with (the entry's own `example:`; else a value per required param)."""
    ex = dict(e.get("example") or {})
    for k, p in e["params"].items():
        if p["required"] and k not in ex:
            ex[k] = {"name": "Mummy", "cast": "mummy", "number": 500, "text": "Hello",
                     "list": []}.get(p["type"], "Mummy")
    return ex


def _cast_ids(v, out):
    from . import ROOT as R0
    if isinstance(v, str):
        if (R0 / "characters" / f"{v}.yaml").exists():
            out.append(v)
    elif isinstance(v, list):
        for x in v:
            _cast_ids(x, out)
    elif isinstance(v, dict):
        for x in v.values():
            _cast_ids(x, out)
    return out


# ------------------------------------------------------------------ cache key
_STAMP = {"t": -1e9, "v": ""}


def _code_stamp():
    import time
    now = time.monotonic()
    if now - _STAMP["t"] < 5.0:
        return _STAMP["v"]
    h = hashlib.sha1()
    for p in sorted((ROOT / "engine").glob("*.py")):
        st = p.stat()
        h.update(f"{p.name}:{st.st_size}:{st.st_mtime_ns};".encode())
    _STAMP.update(t=now, v=h.hexdigest()[:12])
    return _STAMP["v"]


def stamp(kind, eid):
    """A short hash naming the cached picture: the entry's file, THUMB_REV and the engine code."""
    from . import library
    f = library._files(FAMILY[kind]).get(eid)
    h = hashlib.sha1(f"{THUMB_REV}:{kind}:{eid}:{_code_stamp()}:".encode())
    if f is not None:
        h.update(f.read_bytes())
    return h.hexdigest()[:16]


# ------------------------------------------------------------------ rendering
def _surface_png(s, path):
    s.write_to_png(str(path))


def _to_pil(s):
    from PIL import Image
    s.flush()
    w, h = s.get_width(), s.get_height()
    return Image.frombuffer("RGBX", (w, h), bytes(s.get_data()), "raw", "BGRX", s.get_stride(), 1).convert("RGB")


def _crop_square(s, box, side_min):
    """An IW x IH (4:3) picture of surface s cropped round box (x0, y0, x1, y1), at least side_min px of s tall."""
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    k = IW / IH
    hh = max(side_min, (y1 - y0) * 1.5, (x1 - x0) * 1.5 / k)
    hh = min(hh, s.get_height(), s.get_width() / k)
    ww = hh * k
    left = min(max(0.0, cx - ww / 2), s.get_width() - ww)
    top = min(max(0.0, cy - hh / 2), s.get_height() - hh)
    return _crop(s, (left, top, left + ww, top + hh), IW, IH)


def _standalone(iid):
    """A placed or thrown-only item alone on a floor line (the roster check's drawing, at the full design size),
    cropped round its ink."""
    from . import W, flat, items, physics, roster_gate as rg
    H = 1280
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    c = cairo.Context(s)
    c.set_source_rgb(.93, .9, .84)
    c.paint()
    fy = 1050.0
    c.set_source_rgb(.72, .6, .48)
    c.rectangle(0, fy, W, H - fy)
    c.fill()
    ref = cairo.ImageSurface(cairo.FORMAT_RGB24, W, H)
    rc = cairo.Context(ref)
    rc.set_source_surface(s, 0, 0)
    rc.paint()
    if items.get(iid)["family"] == "thrown" and iid not in items.placed_ids():
        for bb in physics.expand({"bodies": [{"item": iid, "x": W / 2, "y": fy - 40, "count": 5}], "seed": 3}, 2.0,
                                 {}):
            physics.draw_body(c, bb, bb["x"], fy - 40 + (bb["y"] - fy + 40) * .2, 0.0, flat.ink_width(1.0))
    else:
        items.draw_placed(c, iid, W / 2, fy, 1.6)
    box = rg._box_mask(rg.ink(s, ref)) or (W * .3, fy - 200, W * .7, fy)
    return _crop_square(s, box, 110)


def _item_thumb(iid, path):
    from . import roster_gate as rg
    cases = rg.item_cases(iid)
    if not cases:
        _surface_png(_standalone(iid), path)
        return
    case, keys = cases[0]
    from . import items
    if items.get(iid).get("attach") == "back":
        keys = dict(keys, back=True)             # a bag on the back is seen from behind
    w, h = 540, 960
    R = rg.prepare(rg._ep([dict({"who": WHO}, **keys)], size="full"))
    s, _rec = rg.frame(R, 1.0, tel=False, w=w, h=h)
    with rg.no_items():
        s0, _ = rg.frame(R, 1.0, tel=False, w=w, h=h)
    box = rg._box_mask(rg.ink(s, s0)) or (w * .3, h * .3, w * .7, h * .7)
    _surface_png(_crop_square(s, box, w * .42), path)


def _screen_ep(sid):
    from . import screens
    e = screens.get(sid)
    ex = _screen_example(e)
    spec = dict({"screen": sid}, **ex)
    chars = list(dict.fromkeys([WHO] + _cast_ids(ex, [])))
    return {"format": 2, "id": "library", "title": "library", "genre": "comedy", "language": "hinglish",
            "characters": chars,
            "shots": [{"id": "01_library", "location": "home", "size": "pov", "cast": [{"who": WHO}],
                       "pov": {"mask": "phone", "of": WHO, "screen": spec}, "min_seconds": 3.0}]}


def _screen_thumb(sid, path):
    from . import roster_gate as rg
    R = rg.prepare(_screen_ep(sid))
    s, _ = rg.frame(R, 2.2, tel=False, w=FW * 2, h=FH * 2)
    w, h = s.get_width(), s.get_height()
    _surface_png(_crop(s, (w * SCREEN_CROP[0], h * SCREEN_CROP[1], w * SCREEN_CROP[2], h * SCREEN_CROP[3]),
                       SW, SH), path)


def _crop(s, box, ow, oh):
    """Surface s cropped to box (x0, y0, x1, y1), scaled to ow x oh."""
    x0, y0, x1, y1 = box
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, ow, oh)
    c = cairo.Context(out)
    c.scale(ow / (x1 - x0), oh / (y1 - y0))
    c.set_source_surface(s, -x0, -y0)
    c.get_source().set_filter(cairo.FILTER_GOOD)
    c.paint()
    return out


def _people_box(recs, w, h):
    """A 3:4 box round every person's body, face and hands over all the frames (padded, inside the frame)."""
    xs, ys = [], []
    for rec in recs:
        for ch in (rec or {}).get("chars") or []:
            for b in [ch.get("body"), ch.get("face"), *(ch.get("hands") or [])]:
                if isinstance(b, (list, tuple)) and len(b) == 4:
                    xs += [b[0], b[2]]
                    ys += [b[1], b[3]]
    if not xs:
        return (0.0, 0.0, float(w), float(h))
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    pad = .08 * (y1 - y0)
    x0, x1, y0, y1 = x0 - pad, x1 + pad, y0 - pad, y1 + pad
    bw, bh = x1 - x0, y1 - y0
    if bw / bh < CLIP_ASPECT:                   # too narrow: widen round the centre
        bw = bh * CLIP_ASPECT
    else:
        bh = bw / CLIP_ASPECT
    bw, bh = min(bw, w), min(bh, h)
    if bw / bh > CLIP_ASPECT:
        bw = bh * CLIP_ASPECT
    else:
        bh = bw / CLIP_ASPECT
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    left = min(max(0.0, cx - bw / 2), w - bw)
    top = min(max(0.0, cy - bh / 2), h - bh)
    return (left, top, left + bw, top + bh)


def _clip_frames(cid, n):
    """n frames of the clip, all cropped to the same 3:4 box round the people (CW x CH)."""
    from . import clips, roster_gate as rg
    ep, at, dur, _partner = rg.clip_episode(cid, WHO, partner=PARTNER if clips.get(cid)["kind"] == "verb" else None)
    R = rg.prepare(ep)
    ts = [at + dur * (j + .5) / n for j in range(n)]
    w, h = FW * 2, FH * 2
    got = [rg.frame(R, t, tel=True, w=w, h=h) for t in ts]
    box = _people_box([rec for _s, rec in got], w, h)
    return [_crop(s, box, CW, CH) for s, _rec in got]


def _clip_thumb(cid, path):
    fr = _clip_frames(cid, 5)
    # the key frame: the middle of the move (a verb's hit)
    _surface_png(fr[2], path)


def _clip_strip(cid, path):
    fr = _clip_frames(cid, STRIP_N)
    gap = 4
    out = cairo.ImageSurface(cairo.FORMAT_RGB24, CW * STRIP_N + gap * (STRIP_N - 1), CH)
    c = cairo.Context(out)
    c.set_source_rgb(1, 1, 1)
    c.paint()
    for j, f in enumerate(fr):
        c.set_source_surface(f, j * (CW + gap), 0)
        c.paint()
    _surface_png(out, path)


def _clip_anim(cid, path):
    from . import clips
    e = clips.get(cid)
    fr = [_to_pil(f) for f in _clip_frames(cid, ANIM_N)]
    secs = e["cycle"] * 2 if e["kind"] in ("loop", "gesture") else e["dur"]
    ms = max(60, int(1000 * secs / ANIM_N))
    pal = [f.convert("P", palette=1, colors=128) for f in fr]   # 1 = Image.ADAPTIVE (older Pillow names differ)
    buf = io.BytesIO()
    pal[0].save(buf, format="GIF", save_all=True, append_images=pal[1:], duration=ms, loop=0, optimize=True,
                disposal=1)
    path.write_bytes(buf.getvalue())


DRAW = {("item", "thumb"): _item_thumb, ("screen", "thumb"): _screen_thumb, ("clip", "thumb"): _clip_thumb,
        ("clip", "strip"): _clip_strip, ("clip", "anim"): _clip_anim}
EXT = {"thumb": "png", "strip": "png", "anim": "gif"}


def available(kind, what):
    return (kind, what) in DRAW


def render(kind, eid, what, cache_dir):
    """-> Path of the cached picture (drawn now if missing). Raises KeyError for an unknown kind / id / what."""
    if (kind, what) not in DRAW:
        raise KeyError(f"no {what} picture for a {kind}")
    if entry(kind, eid) is None:
        raise KeyError(f"unknown {kind} '{eid}'")
    d = Path(cache_dir) / kind
    p = d / f"{eid}.{what}.{stamp(kind, eid)}.{EXT[what]}"
    if p.exists() and p.stat().st_size:
        return p
    with _LOCK:
        if p.exists() and p.stat().st_size:
            return p
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob(f"{eid}.{what}.*.{EXT[what]}"):   # an older drawing of the same entry
            old.unlink(missing_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        DRAW[(kind, what)](eid, tmp)
        tmp.replace(p)
    return p


def warm(cache_dir, stop=None):
    """Draw every missing picture (thumbs first, then the clip animations). stop: a threading.Event to end early."""
    rows = entries()
    order = [(r["kind"], r["id"], "thumb") for r in rows] + [(r["kind"], r["id"], "anim") for r in rows
                                                             if r["kind"] == "clip"]
    done = 0
    for kind, eid, what in order:
        if stop is not None and stop.is_set():
            break
        try:
            render(kind, eid, what, cache_dir)
            done += 1
        except Exception:   # noqa: BLE001 - one entry that cannot draw never stops the others
            pass
    return done
