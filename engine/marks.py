"""Stage 0c face-mark switch: comic marks on any mood (movements.md section 7, foundation F8).

Until now a comic mark came only with its mood (`EXPR[mood]["marks"]` in rig.py: tears with `cry`, the anger vein
with `angry`, blush with `happy` ...) or from an action clip's face track. The cast key `marks:` switches any mark
on (or the mood's own marks off) for any mood, for the whole shot or for a time window:

    marks: tears                                     # one mark, the whole shot
    marks: [tears, sweat]                            # several
    marks: [{mark: stars, start: "1.2s", end: "2.4s"}, zzz]   # timed (time specs as for props: s, %, fraction)
    marks: none                                      # the mood's own marks off (an angry face without the vein)
    marks: [-vein, sweat]                            # one of the mood's marks off, another on

A misspelt or Hinglish name is read as the nearest mark (`aansu` -> tears, `dizzy` -> stars, `neend` -> zzz).
Every human (the flat rig and the detail tier), the ghost and the animals draw the marks; a back view has no face,
so its marks are hidden.
"""
from __future__ import annotations

import difflib
import math

from .anim import active, valid_tspec

# every mark a cast entry (and a clip's face track) may switch on, with a short description for the catalog
SUMMARY = {
    "tears": "tear drops falling from the eyes",
    "tear-stream": "two streams of tears down the cheeks (crying hard)",
    "sweat": "a sweat drop sliding down the temple (nervous, caught)",
    "blush": "pink cheeks (shy, in love, pleased)",
    "vein": "the red anger cross on the temple",
    "lines": "shock lines fanning out above the head",
    "question": "a question mark beside the head (confused)",
    "slap-mark": "a red hand print on the cheek (just slapped)",
    "stars": "small stars circling the head (dizzy after a hit)",
    "zzz": "Z letters rising from the head (asleep, bored)",
}
MARKS = tuple(SUMMARY)
CLIP_MARKS = ("blush", "sweat", "vein", "lines", "tears", "question", "tear-stream", "slap-mark")  # Stage 0b set
NEW = ("stars", "zzz")                  # drawn only when asked for (no mood carries them)
ALIASES = {
    "tear": "tears", "crying": "tears", "cry": "tears", "aansu": "tears", "ansu": "tears", "tears-drop": "tears",
    "tears-stream": "tear-stream", "stream": "tear-stream", "river": "tear-stream", "sobbing": "tear-stream",
    "sweat-drop": "sweat", "sweating": "sweat", "paseena": "sweat", "pasina": "sweat", "nervous": "sweat",
    "blushing": "blush", "shy": "blush", "sharma": "blush", "pink-cheeks": "blush", "cheeks": "blush",
    "anger": "vein", "anger-vein": "vein", "angry-vein": "vein", "gussa": "vein", "angry": "vein", "cross": "vein",
    "shock": "lines", "shock-lines": "lines", "shocked": "lines",
    "?": "question", "confused": "question", "question-mark": "question",
    "slap": "slap-mark", "hand-print": "slap-mark", "thappad": "slap-mark",
    "dizzy": "stars", "dizzy-stars": "stars", "star": "stars", "chakkar": "stars", "stars-orbit": "stars",
    "sleep": "zzz", "sleeping": "zzz", "z": "zzz", "zz": "zzz", "snore": "zzz", "neend": "zzz", "asleep": "zzz",
    "bored": "zzz",
}
NONE = ("none", "off", "no", "clear")
KEYS = {"mark", "start", "end"}


def resolve(word):
    """A mark name as written -> (mark id or None, how it was read: exact|alias|nearest|None)."""
    w = str(word or "").strip().lower().replace("_", "-").replace(" ", "-")
    if w in SUMMARY:
        return w, "exact"
    if w in ALIASES:
        return ALIASES[w], "alias"
    near = difflib.get_close_matches(w, list(SUMMARY) + list(ALIASES), n=1, cutoff=.72)
    if near:
        return ALIASES.get(near[0], near[0]), "nearest"
    return None, None


def _entries(spec):
    """The cast `marks:` value as a list of (name, off, start, end); bad entries are dropped (check() reports)."""
    if spec is None or spec is False:
        return []
    if isinstance(spec, (str, dict)):
        spec = [spec]
    out = []
    if not isinstance(spec, list):
        return out
    for x in spec:
        if isinstance(x, dict):
            nm, s0, s1 = x.get("mark"), x.get("start"), x.get("end")
        else:
            nm, s0, s1 = x, None, None
        if not isinstance(nm, str):
            continue
        nm = nm.strip()
        if nm.lower() in NONE:
            out.append((None, True, s0, s1))
            continue
        off = nm.startswith("-")
        mid, _ = resolve(nm[1:] if off else nm)
        if mid is not None:
            out.append((mid, off, s0, s1))
    return out


def at(spec, t, d):
    """The cast `marks:` spec at shot time t (shot length d) -> tuple of "name" / "-name" / "none" for
    rig.make_pose(marks=...), or None when nothing is asked for at this moment."""
    out = []
    for nm, off, s0, s1 in _entries(spec):
        if not active(s0, s1, t, d):
            continue
        out.append("none" if nm is None else ("-" + nm if off else nm))
    return tuple(out) or None


def apply(e_marks, asked):
    """The mood's (and clip's) marks with the cast switch applied -> (marks tuple, switched-on marks tuple)."""
    cur = set(e_marks or ())
    on = set()
    for m in asked:
        if m == "none":
            cur, on = set(), set()
        elif m.startswith("-"):
            cur.discard(m[1:]); on.discard(m[1:])
        else:
            cur.add(m); on.add(m)
    return tuple(sorted(cur)), tuple(sorted(on))


def check(cw, spec, errs, warns):
    """Schema check of a cast `marks:` value (cw: the cast entry's label)."""
    items = [spec] if isinstance(spec, (str, dict)) else spec
    if not isinstance(items, list):
        errs.append(f"{cw}: 'marks' must be a mark name, a list of them or {{mark, start, end}} mappings")
        return
    for x in items:
        if isinstance(x, dict):
            bad = sorted(set(x) - KEYS)
            if bad:
                warns.append(f"{cw}: marks entry has unknown keys {bad} (allowed: mark, start, end)")
            for k in ("start", "end"):
                if k in x and not valid_tspec(x[k]):
                    errs.append(f"{cw}: marks entry bad time for '{k}': {x[k]!r} (use 0.5 or \"1.2s\")")
            nm = x.get("mark")
        else:
            nm = x
        if not isinstance(nm, str) or not nm.strip():
            errs.append(f"{cw}: marks entry needs a mark name ({', '.join(MARKS)})")
            continue
        w = nm.strip()
        if w.lower() in NONE:
            continue
        w = w[1:] if w.startswith("-") else w
        mid, how = resolve(w)
        if mid is None:
            errs.append(f"{cw}: unknown mark '{w}' (marks: {', '.join(MARKS)})")
        elif how == "nearest":
            warns.append(f"{cw}: mark '{w}' read as '{mid}'")


# ------------------------------------------------------------------ drawing (head space: head centre, unrotated)
def _star(c, x, y, r, ang):
    for k in range(10):
        a = ang + k * math.pi / 5 - math.pi / 2
        rr = r if k % 2 == 0 else r * .45
        (c.move_to if k == 0 else c.line_to)(x + math.cos(a) * rr, y + math.sin(a) * rr)
    c.close_path()


def draw_new(c, marks, rx, ry, s, sn, t, lw):
    """The marks no mood carries (stars, zzz), drawn about the head centre (rx, ry: head radii, s: head scale,
    sn: sin of the head turn, t: shot time)."""
    from .flat import INK, fill_ink, src
    if "stars" in marks:
        for k in range(3):
            a = t * 4.2 + k * 2 * math.pi / 3
            x, y = math.cos(a) * rx * 1.05, -ry * 1.08 + math.sin(a) * ry * .2
            _star(c, x, y, 10 * s * (1.0 + .12 * math.sin(a)), a * .5)
            fill_ink(c, "ffd23f", lw * .7)
    if "zzz" in marks:
        side = -1 if sn > .25 else 1                 # rise on the side the face turns away from
        for k in range(3):
            ph = (t * .55 + k / 3.0) % 1.0
            sz = (7 + 8 * ph) * s
            x = side * rx * (.8 + .45 * ph)
            y = -ry * (.8 + .6 * ph)            # stays near the head (a close-up keeps it in the frame)
            pts = [(x - sz * .5, y - sz * .5), (x + sz * .5, y - sz * .5), (x - sz * .5, y + sz * .5),
                   (x + sz * .5, y + sz * .5)]
            for col, wd in (("ffffff", lw * 2.4 * (.6 + .4 * ph)), ("3b4a8c", lw * 1.3 * (.6 + .4 * ph))):
                c.move_to(*pts[0])
                for p in pts[1:]:
                    c.line_to(*p)
                src(c, col); c.set_line_width(wd); c.set_line_join(1); c.set_line_cap(1); c.stroke()
    return INK


def draw_detail(c, C, J, pose, rx, ry, lw):
    """The switched-on marks on a detail-tier head (Chanakya): the flat rig's drawers scaled to the detail head
    (s from its radius against the flat rig's own head)."""
    on = pose.get("cast_marks") or ()
    if not on:
        return
    from . import rig
    s = C["hs"] * rx / max(1e-6, C["head_rx"])
    e = dict(pose["expr"], marks=on)
    rig.comic_marks(c, C, J, dict(pose, expr=e), lw, rx, ry, s, blush=True)
