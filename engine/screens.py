"""Stage 0d: screens and portraits (architecture.md section 7, props_and_screens.md sections 2-3).

A screen is a small scene drawn from data (engine/library/screens/<id>.yaml) into a rectangle of any host:

    pov    `size: pov, pov: {mask: phone, screen: {...}}`  the full-screen phone the owner looks at: a generic modern
           smartphone (thin even bezel, centred punch-hole camera, no home button, no logo); the readable host
    held   `held: {item: phone, screen: {...}}`            the phone in a hand, in front (texting / hold / hold-up) or
           at the ear (`gesture: phone`: a lit screen edge); text smaller than 56 px on screen becomes grey bars
    tv     the `tv` piece (`bg: {tv: {screen: portrait, of: [anchor]}}` or the piece param `screen`)
    frame  the `frame` piece (`bg: {photo: [mummy, papa]}` or the piece param `photo`): a family photo

The widget canvas is 360 units wide (its height follows the host: 664.6 in the POV phone); text sizes are canvas
units, so 26 units is 56 px in the POV phone (scroll.MIN_TEXT_PX). Slots:
    text      literal, `param:<name>` or a template with {name} fields; fitted (size .. min), wrapped (lines)
    portrait  a cast member drawn by the rig (its own face, eyes to camera, no blink), or initials in a disc
    list      repeated rows: chat bubbles (incl. group mode), call rows, notification cards
    faces     1-4 cast members side by side (head and shoulders): the family photo / TV portrait
plus shapes (rect, rrect, circle, line), glyphs (handset, mute, ...), rings, a status bar, a tick that draws on.

Text is shaped with HarfBuzz (engine/scroll.py, key `ui`: Kohinoor, Latin + Devanagari + the rupee sign in one
face), so Hindi names come out right. Names come from the reel: an episode `contacts:` map (per language, per owner
with `_by`), else the character's yaml `name`. Every text drawn readable is logged for the S17 text gates
(engine/textlog.py, src "screen").
"""
from __future__ import annotations

import math
import re
from collections import OrderedDict

import cairo

from . import library
from .flat import INK, src, rrect_path, ell_path, mix, darker, lighter

FAMILY = "screens"
CANVAS_W = 360.0
HOSTS = ("pov", "held", "insert", "tv", "frame")
PARAM_TYPES = ("text", "name", "portrait", "time", "color", "number", "list", "cast", "choice", "bool")
KEYS = {"id", "aliases", "summary", "needs", "fallback", "sort", "hosts", "params", "draw", "states", "sound",
        "background", "phone", "example"}
ELEMENTS = ("rect", "rrect", "circle", "line", "text", "glyph", "portrait", "list", "faces", "rings", "statusbar",
            "tick", "note")
GLYPHS = ("handset", "handset-down", "missed", "mute", "speaker", "keypad", "video", "check", "cross", "lock",
          "chat", "pay", "mail", "alarm", "bell", "camera", "group", "back", "mic", "plus", "dots", "signal",
          "battery", "person", "rupee", "send")
# an element's kind is its first key in this order (a portrait also has a `circle:` key, a text a `box:`)
KIND_ORDER = ("portrait", "faces", "list", "note", "tick", "rings", "glyph", "text", "statusbar", "rect", "rrect",
              "circle", "line")
NOTIFY_APPS = ("chat", "pay", "mail", "alarm", "call", "news", "bell")
MIN_UNITS_POV = 26.0          # 26 canvas units = 56 px in the POV phone (520 du screen, 1.5 px per du)
BARS_PX = 56.0                # held / small hosts: text below this many output px is drawn as grey bars
LINE_GAP = 1.22
SWITCH_FLASH = .14            # s: the white flash when a screen changes state (answer, decline)
PRESS = .28                   # s: a button pressed before its state change
_PC = OrderedDict()           # portrait surfaces (LRU)
_PC_MAX = 64
_F = {"R": None, "si": -1, "t": 0.0, "d": 1.0}      # the frame being drawn (render.draw_full_frame sets it)
_RES = {}                                           # resolved specs (per frame context key)
DEBUG = False                                       # True: print a failing element's traceback (tests, proofs)
_POP = [1.0]        # a transient scale (a chat bubble popping in): text is judged at its settled size, not logged

# ------------------------------------------------------------------ registry
def _check(raw, e, warns):
    fid = e["id"]
    for k in raw:
        if k not in KEYS:
            warns.append(f"screens/{fid}: unknown key '{k}' (ignored)")
    hosts = raw.get("hosts") or ["pov", "held"]
    e["hosts"] = [h for h in hosts if h in HOSTS]
    prm = {}
    for k, v in (raw.get("params") or {}).items():
        v = v if isinstance(v, dict) else {"default": v}
        ty = str(v.get("type", "text"))
        if ty not in PARAM_TYPES:
            warns.append(f"screens/{fid}: param '{k}' type '{ty}' unknown (text used)")
            ty = "text"
        p = {"type": ty, "default": v.get("default"), "required": bool(v.get("required"))}
        for kk in ("max", "of", "from", "choices", "summary"):
            if kk in v:
                p[kk] = v[kk]
        prm[str(k)] = p
    e["params"] = prm
    e["draw"] = [x for x in (raw.get("draw") or []) if isinstance(x, dict)]
    for j, el in enumerate(e["draw"]):
        if not any(k in el for k in ELEMENTS):
            warns.append(f"screens/{fid}: draw #{j + 1} has no element key ({', '.join(ELEMENTS)}; skipped)")
    e["states"] = [x for x in (raw.get("states") or []) if isinstance(x, dict) and x.get("to")]
    e["sound"] = [x for x in (raw.get("sound") or []) if isinstance(x, dict) and x.get("tag")]
    e["background"] = str(raw.get("background") or "1c2340")
    e["phone"] = raw.get("phone", True) is not False
    e["example"] = dict(raw["example"]) if isinstance(raw.get("example"), dict) else {}   # the library picture's values
    e["_catalog"] = ("hosts", "params_doc")
    e["params_doc"] = {k: (p["type"] + (" (required)" if p["required"] else "")) for k, p in prm.items()}
    return e


library.register(FAMILY, _check)


def load():
    return library.load(FAMILY)


def ids():
    return library.ids(FAMILY)


def get(sid):
    return library.get(FAMILY, sid)


def resolve_id(name):
    """A screen name -> (id, how): exact, alias or nearest (a typo reads as the closest screen), or (None, None)."""
    return library.nearest(FAMILY, name)


def spec_id(spec):
    """The screen name written in a spec ({screen: x} | {app: x} | {widget: x} | 'x')."""
    if isinstance(spec, str):
        return spec
    if isinstance(spec, dict):
        for k in ("screen", "app", "widget", "id"):
            if isinstance(spec.get(k), str):
                return spec[k]
    return None


# ------------------------------------------------------------------ frame context
def frame(R, si, t, d):
    """Called by the renderer before a frame is drawn: the screens of this frame read their clock and cast here."""
    _F.update(R=R, si=si, t=float(t), d=float(d or 1.0))


def clock():
    return _F["t"], _F["d"]


def rigs():
    R = _F.get("R")
    return (R or {}).get("rigs") or {}


# ------------------------------------------------------------------ names and languages
LANG_ORDER = {"hindi": ("hindi", "hi", "hinglish", "english", "en"),
              "hinglish": ("hinglish", "english", "en", "hindi", "hi"),
              "english": ("english", "en", "hinglish", "hindi", "hi")}


def pick_lang(v, language="hinglish"):
    """A text or a per-language map ({hinglish, hindi, english}) -> the text for the reel's language (Hinglish reels
    read hinglish, then english (Latin), then hindi; Hindi reels read hindi first). Contacts of a character fall back
    to its yaml name before Devanagari in a Latin reel (contact_name)."""
    if isinstance(v, dict):
        for k in LANG_ORDER.get(str(language or "hinglish"), LANG_ORDER["hinglish"]):
            if v.get(k) not in (None, ""):
                return pick_lang(v[k], language)
        for x in v.values():
            return pick_lang(x, language)
        return ""
    if isinstance(v, list):
        return " ".join(str(x) for x in v)
    return "" if v is None else str(v)


def contact_name(who, R=None, owner=None, language=None):
    """How the phone names a person in this reel: the episode's `contacts:` (per owner under `_by`), else the
    character's yaml `name`, else the text as written (a name with no character: "Boss", "Unknown"). A Hinglish /
    English reel skips a contacts entry that has only a `hindi` name and shows the yaml name (Latin) instead."""
    R = R if R is not None else _F.get("R") or {}
    ep = R.get("ep") or {}
    language = language or ep.get("language", "hinglish")
    if who is None:
        return ""
    if isinstance(who, dict):
        return pick_lang(who, language)
    w = str(who)
    con = ep.get("contacts") if isinstance(ep.get("contacts"), dict) else {}
    by = con.get("_by") if isinstance(con.get("_by"), dict) else {}
    ch = (R.get("chars") or {}).get(w)
    yaml_name = str(ch["name"]) if isinstance(ch, dict) and ch.get("name") else None
    for m in ((by.get(owner) if owner is not None and isinstance(by.get(owner), dict) else None),
              {k: v for k, v in con.items() if not str(k).startswith("_")}):
        if m and w in m and _in_script(m[w], language, yaml_name):
            return pick_lang(m[w], language)
    return yaml_name if yaml_name is not None else w


LATIN_KEYS = ("hinglish", "english", "en")


def _in_script(v, language, yaml_name):
    """A contacts entry names the person in this reel: a plain text always; a per-language map in a Hinglish or
    English reel only through a Latin key (hinglish / english) when the character has a yaml name to fall back on
    (a Hinglish reel never shows a hindi-only contact in Devanagari: 'Riya', not 'रिया दीदी')."""
    if not isinstance(v, dict) or str(language or "hinglish") == "hindi" or yaml_name is None:
        return True
    return any(v.get(k) not in (None, "") for k in LATIN_KEYS)


def is_cast(who, R=None):
    R = R if R is not None else _F.get("R") or {}
    return isinstance(who, str) and who in (R.get("rigs") or R.get("chars") or {})


# ------------------------------------------------------------------ spec resolution
def resolve(spec, R=None, owner=None):
    """A screen spec -> {id, e, P (params, names resolved), notify: [...]} or None (no such screen)."""
    R = R if R is not None else _F.get("R") or {}
    key = (id(R), id(spec), owner)
    hit = _RES.get(key)
    if hit is not None and hit[0] is spec:
        return hit[1]
    out = _resolve(spec, R, owner)
    if len(_RES) > 512:
        _RES.clear()
    _RES[key] = (spec, out)
    return out


def _resolve(spec, R, owner, sid=None):
    sid = sid or spec_id(spec)
    if sid is None:
        return None
    i, _how = resolve_id(sid)
    e = get(i) if i else None
    if e is None:
        return None
    raw = spec if isinstance(spec, dict) else {}
    lang = (R.get("ep") or {}).get("language", "hinglish")
    P = {}
    for k, p in e["params"].items():
        v = raw.get(k, p["default"])
        if p["type"] == "name":
            P[k + "_id"] = v if is_cast(v, R) else None
            v = contact_name(v, R, owner, lang) if v is not None else ""
        elif p["type"] in ("text", "choice"):
            v = pick_lang(v, lang) if v is not None else ""
            if p["type"] == "choice" and p.get("choices") and v not in p["choices"]:
                import difflib
                near = difflib.get_close_matches(str(v).lower(), [str(x) for x in p["choices"]], n=1, cutoff=.5)
                v = near[0] if near else pick_lang(p["default"], lang)
        P[k] = v
    for k, p in e["params"].items():
        if p["type"] == "portrait" and P.get(k) is None and p.get("from"):
            P[k] = P.get(str(p["from"]) + "_id")
    # unknown keys pass through (list rows, colours a widget template may read)
    for k, v in raw.items():
        if k not in P and k not in ("screen", "app", "widget", "id", "notify"):
            P[k] = v
    P["_lang"] = lang
    P["_owner"] = owner
    nt = raw.get("notify")
    notify = [n for n in (nt if isinstance(nt, list) else [nt]) if isinstance(n, dict)] if nt else []
    return {"id": i, "e": e, "P": P, "notify": notify, "raw": raw}


def tval(v, d):
    from .anim import tsec
    try:
        return tsec(v, d) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def state_at(res, t, d, R=None):
    """Follow the screen's state changes (answer -> on-call, decline -> call-ended) to the one shown at t ->
    (res, switch time or None)."""
    R = R if R is not None else _F.get("R") or {}
    sw = None
    for _ in range(4):
        nxt = None
        for st in res["e"]["states"]:
            at = _val(st.get("at"), res["P"])
            ts = tval(at, d)
            if ts is not None and t >= ts:
                nxt = (st, ts)
                break
        if nxt is None:
            break
        st, ts = nxt
        carry = {}
        for a, b in (st.get("carry") or {}).items():
            carry[a] = _val(b, res["P"]) if isinstance(b, str) and b.startswith("param:") else \
                (res["raw"].get(b) if isinstance(b, str) and b in res["raw"] else
                 (res["P"].get(b) if isinstance(b, str) else b))
        raw2 = dict(carry)
        for a in ("wallpaper", "notify", "clock", "battery"):
            if a in res["raw"]:
                raw2.setdefault(a, res["raw"][a])
        for a, b in (st.get("set") or {}).items():
            raw2[a] = b
        r2 = _resolve(raw2, R, res["P"].get("_owner"), sid=st["to"])
        if r2 is None:
            break
        r2["switched"] = ts
        res, sw = r2, ts
    return res, sw


# ------------------------------------------------------------------ values
def _val(v, P):
    if isinstance(v, str) and v.startswith("param:"):
        return P.get(v[6:])
    return v


def _num(v, P, CH=0.0, default=0.0):
    v = _val(v, P)
    if isinstance(v, str):
        s = v.replace(" ", "")
        if s.startswith("H"):
            try:
                return CH + (float(s[1:]) if len(s) > 1 else 0.0)
            except ValueError:
                return default
        try:
            return float(s)
        except ValueError:
            return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _col(v, P, default="ffffff"):
    v = _val(v, P)
    if v is None:
        return default
    s = str(v).lstrip("#").lower()
    return s if re.fullmatch(r"[0-9a-f]{6}", s) else default


_FIELD = re.compile(r"\{([a-z_][a-z0-9_]*)(\|inr)?\}")


def inr(v):
    """500 -> '500', 125000 -> '1,25,000' (Indian digit grouping)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    neg, f = f < 0, abs(f)
    whole = int(f)
    dec = f"{f - whole:.2f}"[1:] if abs(f - whole) > 1e-9 else ""
    s = str(whole)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return ("-" if neg else "") + s + dec


def _sub(m, P):
    v = P.get(m.group(1))
    if v is None:
        return ""
    return inr(v) if m.group(2) else str(v)


def _fmt(s, P):
    """A text element: literal, `param:x`, or a template with {x} fields."""
    s = _val(s, P)
    if s is None:
        return ""
    if isinstance(s, (dict, list)):
        s = pick_lang(s, P.get("_lang"))
    s = str(s)
    return _FIELD.sub(lambda m: _sub(m, P), s)


def _visible(el, P, t, d):
    sh = el.get("show")
    if sh is None:
        return True
    if isinstance(sh, dict):
        sh = [sh.get("from"), sh.get("until")]
    if not isinstance(sh, list):
        return bool(_val(sh, P))
    a = tval(_val(sh[0], P), d) if len(sh) > 0 else None
    b = tval(_val(sh[1], P), d) if len(sh) > 1 else None
    if a is not None and t < a:
        return False
    if b is not None and t >= b:
        return False
    return True


def _cond(el, P):
    w = el.get("if")
    if not isinstance(w, dict):
        return True
    for k, want in w.items():
        v = P.get(k)
        want = want if isinstance(want, list) else [want]
        if want == [True]:
            if not v:
                return False
        elif want == [False]:
            if v:
                return False
        elif str(v) not in [str(x) for x in want]:
            return False
    return True


# ------------------------------------------------------------------ text
def _out_k(c):
    """Output px (at 1080 wide) per user unit of the current matrix."""
    m = c.get_matrix()
    k = math.sqrt(abs(m.xx * m.yy - m.xy * m.yx))
    try:
        sw = c.get_target().get_width()
    except Exception:      # noqa: BLE001
        sw = 1080
    return k * 1080.0 / max(1, sw or 1080)


def _shape(text, key):
    from . import scroll
    if scroll.font(key) is None:
        key = None
    return scroll.shape(text, key)


def text_width(text, size, bold=False):
    from . import scroll
    key, gl, adv, _ = _shape(text, "ui-bold" if bold else "ui")
    return adv * size / scroll.font(key)[1]


def _text_path(c, text, x, y, size, anchor="l", bold=False):
    from . import scroll
    key, gl, adv, _ = _shape(text, "ui-bold" if bold else "ui")
    k = size / scroll.font(key)[1]
    w = adv * k
    x0 = x - (w / 2 if anchor == "c" else (w if anchor == "r" else 0.0))
    for gid, gx, gy in gl:
        if gid == 0:
            continue                    # a character the face lacks (an emoji): left out, never a box
        ox, oy = x0 + gx * k, y - gy * k
        for op in scroll.glyph_ops(key, gid):
            if op[0] == "M":
                c.move_to(ox + op[1][0] * k, oy - op[1][1] * k)
            elif op[0] == "L":
                c.line_to(ox + op[1][0] * k, oy - op[1][1] * k)
            elif op[0] == "C":
                c.curve_to(ox + op[1][0] * k, oy - op[1][1] * k, ox + op[2][0] * k, oy - op[2][1] * k,
                           ox + op[3][0] * k, oy - op[3][1] * k)
            else:
                c.close_path()
    return w


def wrap(text, size, max_w, bold=False):
    words = str(text).split()
    lines, cur = [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if not cur or text_width(t, size, bold) <= max_w:
            cur = t
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def fit(text, w, size, smin, lines=1, bold=False):
    """-> (size, [lines]): the biggest size in smin..size at which the text fits the width in `lines` lines (the
    last line cut with '...' at smin when it still does not fit)."""
    text = str(text).strip()
    if not text:
        return size, []
    s = size
    while s >= smin - 1e-6:
        if text_width(text, s, bold) <= w:
            return s, [text]
        s = max(smin, s * .94) if s > smin else smin - 1
    s = smin
    out = wrap(text, s, w, bold)
    if len(out) > lines:
        out = out[:lines]
        last = out[-1]
        while last and text_width(last + "...", s, bold) > w:
            last = last[:-1].rstrip()
        out[-1] = last + "..."
    out = [ln if text_width(ln, s, bold) <= w else _cut(ln, s, w, bold) for ln in out]
    return s, out


def _cut(ln, s, w, bold):
    while ln and text_width(ln + "...", s, bold) > w:
        ln = ln[:-1]
    return ln + "..."


def draw_text(c, text, x, y, size, col, anchor="l", bold=False, alpha=1.0, where="screen", mark=False):
    """One line, baseline at y. Readable (>= BARS_PX on screen): glyph outlines, logged for the text gates;
    smaller: a grey bar the length of the text (a phone in a medium shot shows the shape of text, not text).
    mark=True: a monogram (an avatar's initials): a pictogram, always drawn as letters and never logged as text."""
    from . import textlog
    if not text:
        return 0.0
    w = text_width(text, size, bold)
    px = size * _out_k(c) / max(.05, _POP[0])
    if px < BARS_PX - .05 and not mark:
        x0 = x - (w / 2 if anchor == "c" else (w if anchor == "r" else 0.0))
        rrect_path(c, x0, y - size * .62, w, size * .5, size * .25)
        src(c, col, .45 * alpha)
        c.fill()
        return w
    c.new_path()
    _text_path(c, text, x, y, size, anchor, bold)
    if _POP[0] >= .999 and not mark:
        textlog.record(c, where, text, size)     # a bubble mid-pop (a few frames) is not text to read yet
    src(c, col, alpha)
    c.fill()
    return w


def text_block(c, text, box, size, smin, col, align="c", lines=1, bold=False, alpha=1.0, valign="c"):
    x, y, w, h = box
    s, out = fit(text, w, size, smin, lines, bold)
    if not out:
        return []
    tot = len(out) * s * LINE_GAP
    y0 = y + (h - tot) / 2 if valign == "c" else (y if valign == "t" else y + h - tot)
    ax = x + w / 2 if align == "c" else (x + w if align == "r" else x)
    for j, ln in enumerate(out):
        draw_text(c, ln, ax, y0 + s * (j * LINE_GAP + .98), s, col, align, bold, alpha)
    return out


# ------------------------------------------------------------------ glyphs (drawn by the engine: no icon font)
def glyph(c, name, x, y, s, col, alpha=1.0, rot=0.0):
    """A pictogram centred on (x, y), about s units tall."""
    c.save()
    c.translate(x, y)
    if rot:
        c.rotate(rot)
    k = s / 2.0
    lw = max(.8, s * .11)
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.set_line_join(cairo.LINE_JOIN_ROUND)

    def stroke(w=lw):
        src(c, col, alpha); c.set_line_width(w); c.stroke()

    def fill():
        src(c, col, alpha); c.fill()

    if name in ("handset", "handset-down"):
        # a classic receiver: a curved grip with an ear cup and a mouth cup (the generic phone pictogram);
        # handset-down is the same receiver turned down (hang up)
        c.rotate(math.radians(0 if name == "handset-down" else 135))
        c.new_sub_path(); c.arc(0, k * .95, k * 1.05, math.radians(218), math.radians(322))
        src(c, col, alpha); c.set_line_width(k * .42); c.set_line_cap(cairo.LINE_CAP_ROUND); c.stroke()
        for sx in (-1, 1):
            c.save(); c.translate(sx * k * .8, k * .38); c.rotate(sx * math.radians(-28))
            rrect_path(c, -k * .3, -k * .2, k * .6, k * .55, k * .2); fill()
            c.restore()
    elif name == "missed":
        c.move_to(-k * .8, -k * .6); c.line_to(-k * .05, k * .25); c.line_to(k * .8, -k * .55); stroke()
        c.move_to(k * .25, -k * .6); c.line_to(k * .8, -k * .6); c.line_to(k * .8, -k * .05); stroke()
    elif name == "mute":
        rrect_path(c, -k * .28, -k * .85, k * .56, k * 1.1, k * .28); fill()
        c.new_sub_path(); c.arc(0, 0, k * .55, 0, math.pi); stroke()
        c.move_to(0, k * .55); c.line_to(0, k * .85); stroke()
        c.move_to(-k * .85, -k * .85); c.line_to(k * .85, k * .85); stroke(lw * 1.1)
    elif name == "mic":
        rrect_path(c, -k * .28, -k * .85, k * .56, k * 1.1, k * .28); fill()
        c.new_sub_path(); c.arc(0, 0, k * .55, 0, math.pi); stroke()
        c.move_to(0, k * .55); c.line_to(0, k * .85); stroke()
    elif name == "speaker":
        c.move_to(-k * .8, -k * .3); c.line_to(-k * .4, -k * .3); c.line_to(k * .05, -k * .75)
        c.line_to(k * .05, k * .75); c.line_to(-k * .4, k * .3); c.line_to(-k * .8, k * .3); c.close_path(); fill()
        for rr in (.45, .8):
            c.new_sub_path(); c.arc(k * .1, 0, k * rr, -.8, .8); stroke()
    elif name == "keypad":
        for i in range(3):
            for j in range(3):
                ell_path(c, (i - 1) * k * .62, (j - 1) * k * .62, k * .17, k * .17); fill()
    elif name == "video":
        rrect_path(c, -k * .85, -k * .5, k * 1.2, k * 1.0, k * .18); fill()
        c.move_to(k * .4, -k * .05); c.line_to(k * .9, -k * .45); c.line_to(k * .9, k * .45); c.line_to(k * .4, k * .05)
        c.close_path(); fill()
    elif name == "check":
        c.move_to(-k * .7, 0); c.line_to(-k * .2, k * .5); c.line_to(k * .75, -k * .55); stroke(lw * 1.4)
    elif name == "cross":
        c.move_to(-k * .6, -k * .6); c.line_to(k * .6, k * .6); c.move_to(k * .6, -k * .6); c.line_to(-k * .6, k * .6)
        stroke(lw * 1.4)
    elif name == "lock":
        rrect_path(c, -k * .65, -k * .1, k * 1.3, k * .95, k * .15); fill()
        c.new_sub_path(); c.arc(0, -k * .1, k * .42, math.pi, 0); stroke(lw * 1.2)
    elif name == "chat":
        rrect_path(c, -k * .85, -k * .7, k * 1.7, k * 1.15, k * .35); fill()
        c.move_to(-k * .45, k * .4); c.line_to(-k * .65, k * .85); c.line_to(-k * .05, k * .4); c.close_path(); fill()
    elif name in ("pay", "rupee"):
        if name == "pay":
            c.new_sub_path(); c.arc(0, 0, k * .92, 0, 2 * math.pi); fill()
            col2 = "ffffff"
        else:
            col2 = col
        src(c, col2, alpha); c.set_line_width(lw * .9)
        c.move_to(-k * .4, -k * .5); c.line_to(k * .4, -k * .5); c.move_to(-k * .4, -k * .22); c.line_to(k * .4, -k * .22)
        c.move_to(-k * .4, -k * .5); c.curve_to(k * .35, -k * .5, k * .35, k * .06, -k * .4, k * .06)
        c.line_to(k * .3, k * .6); c.stroke()
    elif name == "mail":
        rrect_path(c, -k * .85, -k * .55, k * 1.7, k * 1.1, k * .12); fill()
        c.move_to(-k * .8, -k * .5); c.line_to(0, k * .08); c.line_to(k * .8, -k * .5)
        src(c, "ffffff", alpha * .8); c.set_line_width(lw * .8); c.stroke()
    elif name in ("alarm", "bell"):
        c.move_to(-k * .7, k * .45); c.curve_to(-k * .55, k * .2, -k * .6, -k * .75, 0, -k * .75)
        c.curve_to(k * .6, -k * .75, k * .55, k * .2, k * .7, k * .45); c.close_path(); fill()
        ell_path(c, 0, k * .62, k * .18, k * .14); fill()
    elif name == "camera":
        rrect_path(c, -k * .85, -k * .45, k * 1.7, k * 1.05, k * .18); fill()
        ell_path(c, 0, k * .08, k * .3, k * .3); src(c, "ffffff", alpha * .85); c.fill()
    elif name in ("group", "person"):
        pts = ((0.0, 1.0),) if name == "person" else ((-.5, .8), (.5, .8), (0.0, 1.0))
        for dx, sc in pts:
            ell_path(c, dx * k, -k * .28 * sc, k * .3 * sc, k * .3 * sc); fill()
            c.new_sub_path(); c.arc(dx * k, k * .75, k * .58 * sc, math.pi, 0); c.close_path(); fill()
    elif name == "back":
        c.move_to(k * .3, -k * .7); c.line_to(-k * .4, 0); c.line_to(k * .3, k * .7); stroke(lw * 1.2)
    elif name == "plus":
        c.move_to(-k * .7, 0); c.line_to(k * .7, 0); c.move_to(0, -k * .7); c.line_to(0, k * .7); stroke(lw * 1.2)
    elif name == "dots":
        for i in (-1, 0, 1):
            ell_path(c, i * k * .6, 0, k * .2, k * .2); fill()
    elif name == "signal":
        for i in range(4):
            c.rectangle(-k * .8 + i * k * .45, k * .7 - (i + 1) * k * .35, k * .3, (i + 1) * k * .35)
        fill()
    elif name == "battery":
        rrect_path(c, -k * .9, -k * .42, k * 1.65, k * .84, k * .15); src(c, col, alpha); c.set_line_width(lw * .8)
        c.stroke()
        c.rectangle(k * .78, -k * .18, k * .14, k * .36); fill()
    elif name == "send":
        c.move_to(-k * .8, -k * .7); c.line_to(k * .85, 0); c.line_to(-k * .8, k * .7); c.line_to(-k * .45, 0)
        c.close_path(); fill()
    c.restore()


def _battery(c, x, y, s, level, col):
    glyph(c, "battery", x, y, s, col)
    k = s / 2.0
    lv = max(.04, min(1.0, float(level) / 100.0))
    c.rectangle(x - k * .78, y - k * .3, k * 1.4 * lv, k * .6)
    src(c, "e8483a" if lv <= .15 else col)
    c.fill()


# ------------------------------------------------------------------ portraits (the cast's own faces)
def _face_box(C, mood):
    from . import rig
    pose = rig.make_pose(C, mood=mood, blink=0.0, t=0.0)
    J = rig.solve(C, pose) if C["kind"] == "human" else None
    a = rig.anchors(C, J, pose)
    return a["face"], a["body"]


def portrait(c, cid, box, mood="happy", shape="circle", bg=None, crop="face", R=None):
    """Draw cast member `cid` (its rig: the same face as in the reel, eyes to the camera, no blink) inside box
    (x, y, w, h) clipped to a circle or a rectangle. crop face: the head fills the box (an avatar); bust: head and
    shoulders (a photo). -> True when drawn (False: no such cast member)."""
    R = R if R is not None else _F.get("R") or {}
    C = (R.get("rigs") or {}).get(cid) if isinstance(cid, str) else None
    if C is None:
        return False
    x, y, w, h = box
    kd = _out_k(c) * (c.get_target().get_width() / 1080.0 if hasattr(c.get_target(), "get_width") else 1.0)
    pw, ph = max(8, int(math.ceil(w * kd / 4.0)) * 4), max(8, int(math.ceil(h * kd / 4.0)) * 4)
    key = (cid, id(C), str(mood), crop, pw, ph, bg)
    surf = _PC.get(key)
    if surf is None:
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, pw, ph)
        cc = cairo.Context(surf)
        if bg:
            src(cc, bg); cc.paint()
        fb, bb = _face_box(C, mood)
        fh = max(1e-3, fb[3] - fb[1])
        fw = max(1e-3, fb[2] - fb[0])
        if crop == "bust":
            k = min(ph * .46 / fh, pw * .62 / fw)
            top = ph * .12
        else:
            k = min(ph * .74 / fh, pw * .74 / fw)
            top = ph * .14
        fx = (fb[0] + fb[2]) / 2
        from . import rig
        rig.render(cc, C, pw / 2 - fx * k, top - fb[1] * k, k, mood=mood, blink=0.0, t=0.0)
        _PC[key] = surf
        if len(_PC) > _PC_MAX:
            _PC.popitem(last=False)
    else:
        _PC.move_to_end(key)
    c.save()
    if shape == "circle":
        ell_path(c, x + w / 2, y + h / 2, w / 2, h / 2)
    else:
        c.rectangle(x, y, w, h)
    c.clip()
    c.translate(x, y)
    c.scale(w / pw, h / ph)
    c.set_source_surface(surf, 0, 0)
    c.get_source().set_filter(cairo.FILTER_GOOD)
    c.paint()
    c.restore()
    return True


AVATAR_COLS = ("e07a5f", "3d84a8", "81b29a", "f2a541", "9a6fb0", "d1495b", "2a9d8f", "6c8ead")


def initials(c, name, cx, cy, r, col=None):
    """A contact with no character: a coloured disc with initials (or a person glyph for no name)."""
    name = str(name or "").strip()
    col = col or AVATAR_COLS[sum(ord(ch) for ch in name) % len(AVATAR_COLS)]
    ell_path(c, cx, cy, r, r); src(c, col); c.fill()
    words = [w for w in re.split(r"\s+", name) if w]
    if not words:
        glyph(c, "person", cx, cy, r * 1.1, "ffffff")
        return
    ini = "".join(w[0] for w in words[:2]).upper() if not any("ऀ" <= ch <= "ॿ" for ch in name) else words[0][:1]
    s = r * .8
    draw_text(c, ini, cx, cy + s * .36, s, "ffffff", "c", True, mark=True)


def avatar(c, who, name, cx, cy, r, mood="happy", ring=None):
    """A round contact photo: the character's own face when `who` is in the cast, else initials."""
    if ring:
        ell_path(c, cx, cy, r + r * .06, r + r * .06); src(c, ring); c.fill()
    ok = isinstance(who, str) and portrait(c, who, (cx - r, cy - r, 2 * r, 2 * r), mood, "circle",
                                            bg=mix(AVATAR_COLS[sum(ord(ch) for ch in who) % len(AVATAR_COLS)],
                                                   "ffffff", .55), crop="face")
    if not ok:
        initials(c, name, cx, cy, r)


def faces(c, who, box, mood="happy", bg="d9cbb0", R=None):
    """1-4 cast members side by side, head and shoulders, on one backdrop (a family photo, a TV portrait)."""
    who = [w for w in (who if isinstance(who, list) else [who]) if isinstance(w, str)][:4]
    x, y, w, h = box
    src(c, bg); c.rectangle(x, y, w, h); c.fill()
    if not who:
        return 0
    n = len(who)
    cw = w / n
    wide = h <= w * 1.2                     # a wall photo or a TV (not a tall phone wallpaper)
    # side by side; with 3-4 people the middle ones stand a little behind (smaller, higher, drawn first), like a
    # posed photo; in a wide photo the group stands closer (shoulders overlap) and fills the height
    order = sorted(range(n), key=lambda j: 0 if (n >= 3 and 0 < j < n - 1) else 1)
    for j in order:
        cid = who[j]
        back = n >= 3 and 0 < j < n - 1
        sc = .9 if back else 1.0
        bw = cw * (1.55 if wide and n >= 2 else 1.35) * sc
        bh = min(h, bw * 1.3) * sc          # head and shoulders: a portrait-shaped box at the bottom of the photo
        if wide and n >= 2:
            bh = min(h, max(bh, h * .86 * sc))
        bx = x + cw * (j + .5) - bw / 2
        by = y + h - bh - (bh * .03 if back else 0.0)
        c.save()
        c.rectangle(x, y, w, h); c.clip()
        mo = mood[j] if isinstance(mood, list) and j < len(mood) else (mood if isinstance(mood, str) else "happy")
        portrait(c, cid, (bx, by, bw, bh), mo, "rect", None, "bust", R)
        c.restore()
    return n


# ------------------------------------------------------------------ the widget renderer
def draw(c, spec, box, host="pov", owner=None, t=None, d=None, radius=0.0):
    """Draw a screen spec into box (x, y, w, h) in the current user space. -> the resolved screen id or None."""
    R = _F.get("R") or {}
    t = _F["t"] if t is None else t
    d = _F["d"] if d is None else d
    res = resolve(spec, R, owner)
    if res is None:
        return None
    res, sw = state_at(res, t, d, R)
    x, y, w, h = box
    s = w / CANVAS_W
    CH = h / s
    c.save()
    if radius:
        rrect_path(c, x, y, w, h, radius)
    else:
        c.rectangle(x, y, w, h)
    c.clip()
    c.translate(x, y)
    c.scale(s, s)
    env = {"P": res["P"], "t": t, "d": d, "CH": CH, "host": host, "e": res["e"], "res": res}
    _POP[0] = 1.0
    src(c, res["e"]["background"]); c.paint()
    for el in res["e"]["draw"]:
        try:
            _element(c, el, env)
        except Exception:        # noqa: BLE001 - a bad element never stops the frame
            if DEBUG:
                import traceback
                traceback.print_exc()
    for j, n in enumerate(res["notify"]):
        _banner(c, n, env, j)
    if sw is not None and 0 <= t - sw < SWITCH_FLASH:
        src(c, "ffffff", .55 * (1 - (t - sw) / SWITCH_FLASH)); c.paint()
    c.restore()
    return res["id"]


def _pulse(el, P, t):
    pu = el.get("pulse")
    if not pu:
        return 1.0
    amp, per = (pu + [1.2])[:2] if isinstance(pu, list) else (float(pu), 1.2)
    return 1.0 + float(amp) * (.5 - .5 * math.cos(2 * math.pi * t / max(.1, float(per))))


def _press(el, P, t, d):
    """A button pressed before its state change: it dips and a ripple goes out."""
    at = tval(_val(el.get("press"), P), d) if el.get("press") is not None else None
    if at is None or not (at - PRESS <= t < at + .05):
        return 1.0, None
    u = (t - (at - PRESS)) / PRESS
    return 1.0 - .16 * math.sin(math.pi * min(1.0, u)), min(1.0, u)


def _element(c, el, env):
    P, t, d, CH = env["P"], env["t"], env["d"], env["CH"]
    hs = el.get("hosts")
    if hs is not None and env["host"] not in (hs if isinstance(hs, list) else [hs]):
        return
    if not _cond(el, P) or not _visible(el, P, t, d):
        return
    a = float(el.get("alpha", 1.0))
    fd = el.get("fade_in")
    if fd is not None:
        t0 = tval(_val(fd if not isinstance(fd, list) else fd[0], P), d) or 0.0
        a *= max(0.0, min(1.0, (t - t0) / .25))
    bob = el.get("bob")
    dy = 0.0
    if bob:
        amp, per = (bob + [1.0])[:2] if isinstance(bob, list) else (float(bob), 1.0)
        dy = float(amp) * math.sin(2 * math.pi * t / max(.1, float(per)))
    N = lambda v, df=0.0: _num(v, P, CH, df)     # noqa: E731
    kind = next((k for k in KIND_ORDER if k in el), None)
    if kind == "statusbar":
        dark = str(el["statusbar"]) == "dark"
        col = "1c1c22" if dark else "ffffff"
        glyph(c, "signal", CANVAS_W - 96, 19, 15, col, .9)
        _battery(c, CANVAS_W - 50, 18, 19, N(P.get("battery"), 80) if P.get("battery") is not None else 80, col)
        return
    if kind in ("rect", "rrect"):
        v = el.get("rect") or el.get("rrect")
        x, y, w, h = (N(q) for q in v[:4])
        r = N(v[4]) if "rrect" in el and len(v) > 4 else 0.0
        if r:
            rrect_path(c, x, y + dy, w, h, r)
        else:
            c.rectangle(x, y + dy, w, h)
        if el.get("fill2"):
            g = cairo.LinearGradient(0, y, 0, y + h)
            for st, cc in ((0, _col(el.get("fill"), P)), (1, _col(el.get("fill2"), P))):
                r_, g_, b_ = (int(cc[i:i + 2], 16) / 255 for i in (0, 2, 4))
                g.add_color_stop_rgba(st, r_, g_, b_, a)
            c.set_source(g); c.fill()
        elif el.get("fill") is not None:
            src(c, _col(el.get("fill"), P), a); c.fill_preserve() if el.get("stroke") else c.fill()
        if el.get("stroke"):
            src(c, _col(el["stroke"], P), a); c.set_line_width(N(el.get("width"), 2)); c.stroke()
        c.new_path()
        return
    if kind == "circle":
        x, y, r = (N(q) for q in el["circle"][:3])
        k, rip = _press(el, P, t, d)
        k *= _pulse(el, P, t)
        if rip is not None:
            ell_path(c, x, y + dy, r * (1 + .8 * rip), r * (1 + .8 * rip)); src(c, "ffffff", .35 * (1 - rip) * a)
            c.fill()
        ell_path(c, x, y + dy, r * k, r * k)
        src(c, _col(el.get("fill"), P), a); c.fill()
        return
    if kind == "line":
        pts = [(N(p[0]), N(p[1]) + dy) for p in el["line"]]
        c.move_to(*pts[0])
        for p in pts[1:]:
            c.line_to(*p)
        src(c, _col(el.get("stroke") or el.get("fill"), P), a); c.set_line_width(N(el.get("width"), 2))
        c.set_line_cap(cairo.LINE_CAP_ROUND); c.stroke()
        return
    if kind == "rings":
        x, y, r = (N(q) for q in el["rings"][:3])
        per = float(el.get("period", 1.2))
        for j in range(2):
            u = ((t / per) + j * .5) % 1.0
            rr = r * (1.0 + .55 * u)
            c.new_sub_path(); c.arc(x, y, rr, 0, 2 * math.pi)
            src(c, _col(el.get("color"), P), (1 - u) * .55 * a); c.set_line_width(4); c.stroke()
        return
    if kind == "glyph":
        x, y = N(el["at"][0]), N(el["at"][1]) + dy
        k, _ = _press(el, P, t, d)
        sz = N(el.get("size"), 24) * k * _pulse(el, P, t)
        rot = math.radians(N(el.get("rotate"), 0))
        wig = el.get("wiggle")
        if wig:
            rot += float(wig) * math.sin(t * 2 * math.pi * 4.5) * (1 if (t % 1.2) < .7 else 0)
        glyph(c, str(_val(el["glyph"], P)), x, y, sz, _col(el.get("color"), P), a, rot)
        return
    if kind == "text":
        txt = _fmt(el["text"], P)
        if el.get("timer") is not None:
            txt = _timer(el, P, t, d)
        if el.get("upper"):
            txt = txt.upper()
        if not txt:
            return
        bx = [N(q) for q in el.get("box", [20, 0, 320, 40])]
        bx[1] += dy
        size = N(el.get("size"), 30)
        smin = max(MIN_UNITS_POV, N(el.get("min"), MIN_UNITS_POV))
        text_block(c, txt, bx, max(size, smin), smin, _col(el.get("color"), P), el.get("align", "c"),
                   int(el.get("lines", 1)), bool(el.get("bold")), a, el.get("valign", "c"))
        return
    if kind == "portrait":
        who = _val(el["portrait"], P)
        nm = _fmt(el.get("name", ""), P)
        x, y, r = (N(q) for q in el["circle"][:3])
        mood = str(_val(el.get("mood", "happy"), P) or "happy")
        if el.get("ring"):
            ell_path(c, x, y + dy, r * 1.07, r * 1.07); src(c, _col(el["ring"], P), a); c.fill()
        c.save()
        if a < 1:
            c.push_group()
        avatar(c, who if is_cast(who) else None, nm, x, y + dy, r, mood)
        if a < 1:
            c.pop_group_to_source(); c.paint_with_alpha(a)
        c.restore()
        return
    if kind == "faces":
        who = _val(el["faces"], P)
        bx = [N(q) for q in el.get("box", [0, 0, CANVAS_W, CH])]
        faces(c, who if isinstance(who, list) else [who], bx, _val(el.get("mood", "happy"), P) or "happy",
              _col(el.get("bg"), P, "d9cbb0"))
        return
    if kind == "tick":
        x, y, r = (N(q) for q in el["tick"][:3])
        ok = str(_val(el.get("ok", True), P)).lower() not in ("fail", "failed", "false", "no", "0")
        at = tval(_val(el.get("at"), P), d) or 0.0
        u = max(0.0, min(1.0, (t - at) / .4))
        k = 1.0 + .12 * math.sin(math.pi * min(1.0, u * 1.4)) if u < 1 else 1.0
        if not ok and u >= 1:
            x += 6 * math.sin(t * 40) * max(0.0, 1 - (t - at - .4) / .3)
        ell_path(c, x, y, r * k, r * k); src(c, "2fb36a" if ok else "e8483a", a); c.fill()
        c.set_line_cap(cairo.LINE_CAP_ROUND); c.set_line_width(r * .17)
        src(c, "ffffff", a)
        if ok:
            p = [(x - r * .45, y + r * .02), (x - r * .1, y + r * .36), (x + r * .5, y - r * .32)]
            L1 = math.dist(p[0], p[1]); L2 = math.dist(p[1], p[2]); L = (L1 + L2) * u
            c.move_to(*p[0])
            if L <= L1:
                c.line_to(p[0][0] + (p[1][0] - p[0][0]) * L / L1, p[0][1] + (p[1][1] - p[0][1]) * L / L1)
            else:
                c.line_to(*p[1]); q = (L - L1) / L2
                c.line_to(p[1][0] + (p[2][0] - p[1][0]) * q, p[1][1] + (p[2][1] - p[1][1]) * q)
            c.stroke()
        else:
            q = r * .36 * u
            c.move_to(x - q, y - q); c.line_to(x + q, y + q); c.move_to(x + q, y - q); c.line_to(x - q, y + q)
            c.stroke()
        return
    if kind == "note":
        n = {k: P.get(k) for k in ("title", "text", "app", "at", "until")}
        n["title"] = P.get("title")
        _banner(c, n, env, 0)
        return
    if kind == "list":
        rows = _val(el["list"], P)
        bx = [N(q) for q in el.get("box", [0, 0, CANVAS_W, CH])]
        kind = str(el.get("kind", "notes"))
        if kind == "chat":
            _chat(c, rows or [], bx, env)
        elif kind == "calls":
            _calls(c, rows or [], bx, env)
        else:
            _notes(c, rows or [], bx, env)
        return


def _timer(el, P, t, d):
    """mm:ss counting up from `since` (+ the param `elapsed`), held at `stop`."""
    since = tval(_val(el.get("timer"), P), d)
    off = _num(P.get("elapsed"), P, 0, 0.0)
    stop = tval(_val(el.get("stop"), P), d) if el.get("stop") is not None else None
    if stop is not None:
        t = min(t, stop)
    sec = int(max(0.0, t - (since or 0.0)) + off)
    return f"{sec // 60:02d}:{sec % 60:02d}"


# ------------------------------------------------------------------ list layouts
CHAT_IN, CHAT_OUT = "ffffff", "d7e6ff"
SENDER_COLS = ("c2410c", "1d6fa5", "7b3fb0", "15803d", "b4235a", "0f766e")


def _rows(rows):
    return [r for r in (rows if isinstance(rows, list) else [rows]) if isinstance(r, (dict, str))]


def _row_t(r, d, j):
    if isinstance(r, dict) and r.get("at") is not None:
        return tval(r.get("at"), d) or 0.0
    return 0.0


def _chat(c, rows, box, env):
    """Chat bubbles, newest at the bottom of the box; group mode names each other sender in a colour."""
    P, t, d = env["P"], env["t"], env["d"]
    x, y, w, h = box
    lang = P.get("_lang")
    owner = P.get("_owner")
    msgs = []
    senders = []
    for j, r in enumerate(_rows(rows)):
        r = {"from": "them", "text": r} if isinstance(r, str) else r
        at = _row_t(r, d, j)
        if t < at:
            continue
        fr = r.get("from", "them")
        me = fr in ("me", "self", owner) and fr is not None
        msgs.append((r, at, me, fr))
        if not me and fr not in senders:
            senders.append(fr)
    group = bool(P.get("group")) or len([s for s in senders if s not in ("them",)]) > 1
    size, smin = 28.0, MIN_UNITS_POV
    maxw = w * .74
    items = []
    for r, at, me, fr in msgs:
        txt = pick_lang(r.get("text", ""), lang)
        if r.get("deleted"):
            txt = pick_lang({"hinglish": "This message was deleted", "hindi": "यह मैसेज डिलीट किया गया"}, lang)
        s, lines = fit(txt, maxw - 28, size, smin, 6)
        bw = max(text_width(ln, s) for ln in lines) + 28 if lines else 60
        name = "" if (me or not group) else contact_name(fr, None, owner, lang)
        bh = len(lines) * s * LINE_GAP + 18 + (s * LINE_GAP if name else 0)
        items.append((r, at, me, fr, s, lines, bw, bh, name))
    typing = P.get("typing")
    tw = None
    if isinstance(typing, list) and len(typing) >= 1:
        a0 = tval(typing[0], d)
        a1 = tval(typing[1], d) if len(typing) > 1 else None
        if a0 is not None and t >= a0 and (a1 is None or t < a1):
            tw = True
    gap = 10.0
    yb = y + h - 6
    if tw:
        yb -= 52
        ix = x + 10
        rrect_path(c, ix, yb, 84, 44, 20); src(c, CHAT_IN); c.fill()
        for i in range(3):
            ph = math.sin(t * 7 - i * .9)
            ell_path(c, ix + 22 + i * 20, yb + 22 - 3 * max(0.0, ph), 6, 6); src(c, "8a8fa3"); c.fill()
        yb -= gap
    c.save()
    c.rectangle(x, y, w, h); c.clip()
    for r, at, me, fr, s, lines, bw, bh, name in reversed(items):
        yb -= bh
        if yb + bh < y:
            break
        bx = x + w - bw - 10 if me else x + 10
        pop = min(1.0, (t - at) / .18) if at > 0 else 1.0
        k = .6 + .4 * pop + .08 * math.sin(math.pi * pop) if pop < 1 else 1.0
        c.save()
        cx_, cy_ = (bx + bw, yb + bh) if me else (bx, yb + bh)
        c.translate(cx_, cy_); c.scale(k, k); c.translate(-cx_, -cy_)
        _POP[0] = k
        rrect_path(c, bx, yb, bw, bh, 18)
        src(c, CHAT_OUT if me else CHAT_IN); c.fill()
        ty = yb + 9
        if name:
            col = SENDER_COLS[senders.index(fr) % len(SENDER_COLS)] if fr in senders else SENDER_COLS[0]
            s2, nl = fit(name, maxw - 28, s, smin, 1, True)
            draw_text(c, nl[0] if nl else name, bx + 14, ty + s2 * .98, s2, col, "l", True)
            ty += s * LINE_GAP
        for j, ln in enumerate(lines):
            draw_text(c, ln, bx + 14, ty + s * (j * LINE_GAP + .98), s,
                      "7a7f90" if r.get("deleted") else "1c1c22", "l")
        if me:
            seen = tval(P.get("seen"), d)
            lit = seen is not None and t >= seen
            ell_path(c, bx + bw - 12, yb + bh - 10, 4.5, 4.5); src(c, "2f6fd6" if lit else "a3a9b8"); c.fill()
        _POP[0] = 1.0
        c.restore()
        yb -= gap
    c.restore()


def _calls(c, rows, box, env):
    """Missed-call rows: a red missed mark, the name and the count (it ticks up as the row comes in)."""
    P, t, d = env["P"], env["t"], env["d"]
    x, y, w, h = box
    owner, lang = P.get("_owner"), P.get("_lang")
    rh = 76.0
    for j, r in enumerate(_rows(rows)[:int(h // rh) or 1]):
        r = {"from": r} if isinstance(r, str) else r
        at = _row_t(r, d, j)
        if t < at:
            continue
        u = min(1.0, (t - at) / .3) if at > 0 else 1.0
        yy = y + j * rh + (1 - u) * 20
        who = r.get("from")
        nm = contact_name(who, None, owner, lang)
        n = int(r.get("count", 1) or 1)
        if n > 1 and at > 0:
            n = max(1, int(round(n * min(1.0, (t - at) / .8))))
        rrect_path(c, x + 8, yy + 4, w - 16, rh - 8, 16); src(c, "ffffff", .1 * u + .05); c.fill()
        if u < 1:
            c.push_group()
        avatar(c, who if is_cast(who) else None, nm, x + 44, yy + rh / 2, 26)
        if u < 1:
            c.pop_group_to_source(); c.paint_with_alpha(u)
        glyph(c, "missed", x + 90, yy + rh / 2, 20, "ff6b5e", u)
        cnt = f" ({n})" if n > 1 else ""
        s, ln = fit(nm + cnt, w - 128, 30, MIN_UNITS_POV, 1, True)
        draw_text(c, ln[0] if ln else nm, x + 108, yy + rh / 2 + s * .36, s, "ff8a80", "l", True, u)


def _notes(c, rows, box, env):
    """Notification cards stacked from the top of the box (each slides in at its time)."""
    P, t, d = env["P"], env["t"], env["d"]
    x, y, w, h = box
    yy = y
    for j, r in enumerate(_rows(rows)):
        r = {"text": r} if isinstance(r, str) else r
        at = _row_t(r, d, j)
        if t < at:
            continue
        u = min(1.0, (t - at) / .3) if at > 0 else 1.0
        ch = _card(c, r, x + 10, yy - (1 - u) * 30, w - 20, env, u)
        yy += ch + 10
        if yy > y + h:
            break


def _card(c, r, x, y, w, env, a=1.0):
    P = env["P"]
    lang, owner = P.get("_lang"), P.get("_owner")
    title = r.get("title")
    title = contact_name(title, None, owner, lang) if isinstance(title, str) else pick_lang(title, lang)
    text = pick_lang(r.get("text", ""), lang)
    app = str(r.get("app", "chat"))
    s1, l1 = fit(title, w - 84, 28, MIN_UNITS_POV, 1, True) if title else (0, [])
    s2, l2 = fit(text, w - 84, 26, MIN_UNITS_POV, 2) if text else (0, [])
    ch = 18 + len(l1) * s1 * LINE_GAP + len(l2) * s2 * LINE_GAP + 8
    ch = max(ch, 70)
    rrect_path(c, x, y, w, ch, 20); src(c, "f6f4fb", .96 * a); c.fill()
    ell_path(c, x + 34, y + 35, 20, 20)
    src(c, {"pay": "2fb36a", "mail": "3d84a8", "alarm": "f2a541", "call": "2fb36a", "news": "d1495b",
            "bell": "9a6fb0"}.get(app, "6c5ce7"), a); c.fill()
    glyph(c, {"pay": "rupee", "call": "handset", "news": "bell"}.get(app, app if app in GLYPHS else "chat"),
          x + 34, y + 35, 20, "ffffff", a)
    ty = y + 12
    for ln in l1:
        draw_text(c, ln, x + 66, ty + s1 * .98, s1, "1c1c22", "l", True, a)
        ty += s1 * LINE_GAP
    for ln in l2:
        draw_text(c, ln, x + 66, ty + s2 * .98, s2, "3a3d4a", "l", False, a)
        ty += s2 * LINE_GAP
    return ch


def _banner(c, n, env, j):
    """A notification banner over any screen: slides down at `at`, holds, slides back up at `until`."""
    t, d = env["t"], env["d"]
    at = tval(n.get("at"), d) or 0.0
    un = tval(n.get("until"), d)
    if t < at or (un is not None and t >= un + .3):
        return
    u = min(1.0, (t - at) / .28) if at > 0 else 1.0
    if un is not None and t > un:
        u = max(0.0, 1 - (t - un) / .3)
    e = 1 - (1 - u) ** 3
    c.save()
    c.translate(0, -150 * (1 - e) + j * 8)
    _card(c, n, 12, 40 + j * 4, CANVAS_W - 24, env, 1.0)
    c.restore()


# ------------------------------------------------------------------ the phone itself (generic, no brand)
PHONE_BODY = "15161c"


def modern_body(c, x, y, w, h, scale=1.0, back=False, col=None, hollow=False):
    """A generic modern smartphone around a screen rect (x, y, w, h): a thin even bezel, rounded corners, a centred
    punch-hole camera, two side buttons; no home button, no notch, no logo. hollow: the screen is left open (the
    shot shows through it: a POV camera view)."""
    b = 16.0 * scale
    R = 46.0 * scale
    body = col or PHONE_BODY
    # side buttons first (they stick out of the body edge)
    for (bx, by, bh) in ((x + w + b - 2 * scale, y + h * .2, h * .09), (x - b - 4 * scale, y + h * .15, h * .14)):
        rrect_path(c, bx, by, 6 * scale, bh, 3 * scale); src(c, mix(body, "ffffff", .18)); c.fill()
    rrect_path(c, x - b, y - b, w + 2 * b, h + 2 * b, R)
    if hollow:
        c.save()
        c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        rrect_path(c, x, y, w, h, 34.0 * scale)
        src(c, body); c.fill()
        c.restore()
        rrect_path(c, x - b, y - b, w + 2 * b, h + 2 * b, R)
    else:
        src(c, body); c.fill_preserve()
    src(c, INK); c.set_line_width(max(1.0, 3.5 * scale)); c.stroke()
    rrect_path(c, x - b + 3 * scale, y - b + 3 * scale, w + 2 * b - 6 * scale, h + 2 * b - 6 * scale, R - 3 * scale)
    src(c, mix(body, "ffffff", .12)); c.set_line_width(max(.6, 1.5 * scale)); c.stroke()


def punch_hole(c, x, y, w, scale=1.0):
    ell_path(c, x + w / 2, y + 20 * scale, 8.5 * scale, 8.5 * scale); src(c, "07070a"); c.fill()
    ell_path(c, x + w / 2 - 2 * scale, y + 18 * scale, 2.6 * scale, 2.6 * scale); src(c, "2a3550"); c.fill()


def draw_pov_phone(c, spec, owner=None, owner_C=None, wall="1c1a24", t=None):
    """The full-screen POV phone (framing.PHONE_SCREEN): the modern frame and, with a screen spec, the screen."""
    from .framing import PHONE_SCREEN, W, H
    from .flat import fill_ink
    x, y, w, h = PHONE_SCREEN
    dark = mix(wall, "000000", .72)
    c.save()
    c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    c.rectangle(-50, -50, W + 100, H + 100)
    rrect_path(c, x - 16, y - 16, w + 32, h + 32, 46)
    src(c, dark); c.fill()
    c.restore()
    modern_body(c, x, y, w, h, hollow=spec is None)
    if spec is not None:
        draw(c, spec, (x, y, w, h), "pov", owner, t=t, radius=34)
    punch_hole(c, x, y, w)
    skin = (owner_C or {}).get("skin", "c48a62")
    for sx in (-1, 1):
        bx = x - 30 if sx < 0 else x + w + 30
        ell_path(c, bx, y + h * .78, 52, 90, sx * .35); fill_ink(c, skin, 4)
        ell_path(c, bx + sx * -26, y + h * .66, 24, 34, sx * .5); fill_ink(c, skin, 4)


def draw_held_phone(c, r, lw, spec, owner=None):
    """The phone in a hand (drawn about the grip origin, r = hand radius, the legacy slab's size) with its screen:
    a symbolic screen in a medium shot (text as bars), readable when an insert makes it big."""
    x, y, w, h = -r * .8, -r * 1.64, r * 1.6, r * 2.68
    sc = w / 520.0 * 2.0          # the POV phone's proportions, a little heavier (it is seen small)
    modern_body(c, x, y, w, h, sc)
    draw(c, spec, (x, y, w, h), "held", owner, radius=34 * sc)
    punch_hole(c, x, y, w, sc * .8)
    rrect_path(c, x - 16 * sc, y - 16 * sc, w + 32 * sc, h + 32 * sc, 46 * sc)
    src(c, INK); c.set_line_width(lw * .8); c.stroke()


def screen_glow(c, r, lw, col="9fd0ff"):
    """The phone at the ear with a live screen: a thin lit edge on the side the camera sees."""
    rrect_path(c, -r * .55, -r * 1.7, r * 1.1, r * 2.3, r * .25)
    src(c, col, .55); c.set_line_width(lw * 1.2); c.stroke()


# ------------------------------------------------------------------ hosts in the scene: pieces
def photo_of(p):
    """The cast a `frame` piece shows: its param `photo` (a cast id or a list)."""
    v = (p.get("prm") or {}).get("photo")
    if isinstance(v, str):
        v = [v]
    return [x for x in (v or []) if isinstance(x, str)][:4]


def draw_photo(c, ids, box, mood="happy", bg="e9dcc0"):
    """A family photo inside a frame piece's inner rect: the named characters (1-4) side by side."""
    return faces(c, ids, box, mood, bg)


# ------------------------------------------------------------------ sounds
def sound_specs(shot):
    """Every phone screen of a shot -> [(spec, owner)] (the POV phone, held phones)."""
    out = []
    pov = shot.get("pov")
    if isinstance(pov, dict) and pov.get("screen") is not None:
        out.append((pov["screen"], pov.get("of")))
    for e in shot.get("cast") or []:
        if isinstance(e, dict) and isinstance(e.get("held"), dict) and e["held"].get("screen") is not None:
            out.append((e["held"]["screen"], e.get("who")))
        for k, v in ((e.get("_held_params") or {}) if isinstance(e, dict) else {}).items():
            if k == "phone" and isinstance(v, dict) and v.get("screen") is not None \
                    and not (isinstance(e.get("held"), dict) and e["held"].get("screen") is not None):
                out.append((v["screen"], e.get("who")))
    return out


def sound_events(R, shot, d):
    """Phone UI sounds of a shot -> [(t, tag, info)]: ringtone / vibrate while a call rings (until answer or
    decline), a connect beep on answer, the call-end tone, message pops, notification pings, the payment chime.
    Tags are synthesised by engine/sound.py (original sounds; never a brand tone)."""
    out = []
    seen = set()
    for spec, owner in sound_specs(shot):
        res = resolve(spec, R, owner)
        if res is None or id(spec) in seen:
            continue
        seen.add(id(spec))
        out += _sounds_of(res, d, R, 0.0, None)
        for n in res["notify"]:
            at = tval(n.get("at"), d)
            if at is not None and 0 < at < d:
                out.append((at, "ping", {}))
    out = [(max(0.0, min(d, t_)), tag, info) for t_, tag, info in out if t_ is not None and t_ < d]
    return sorted(out, key=lambda x: x[0])


def _sounds_of(res, d, R, t0, t1, depth=0):
    P = res["P"]
    out = []
    end_ = None
    for st in res["e"]["states"]:
        ts = tval(_val(st.get("at"), P), d)
        if ts is not None and (end_ is None or ts < end_[0]):
            end_ = (ts, st)
    stop = end_[0] if end_ else d
    for sd in res["e"]["sound"]:
        if not _cond(sd, P):
            continue
        tag = str(sd["tag"])
        if sd.get("each"):
            for r in _rows(P.get(str(sd["each"])) or []):
                r = r if isinstance(r, dict) else {}
                at = tval(r.get("at"), d)
                if at is None or at <= .02 or at < t0 or at >= stop:
                    continue
                me = r.get("from") in ("me", "self", P.get("_owner"))
                out.append((at, ("msg-out" if me else "msg-in") if tag == "msg" else tag, {}))
            continue
        at = tval(_val(sd.get("at"), P), d) if sd.get("at") is not None else t0
        if at is None or at < t0 or at >= stop + 1e-6:
            continue
        info = {}
        if sd.get("loop"):
            info["until"] = round(stop, 3)
            info["style"] = str(P.get("tone") or P.get("ring") or "tone")
        out.append((at, tag, info))
    if end_ is not None and depth < 3:
        ts, st = end_
        if st.get("sound"):
            out.append((ts, str(st["sound"]), {}))
        r2, _ = state_at(res, ts + 1e-4, d, R)
        if r2 is not res:
            out += _sounds_of(r2, d, R, ts + 1e-4, None, depth + 1)
    return out


# ------------------------------------------------------------------ checks (schema and importer)
def check_spec(where, spec, R_chars, errs, warns, host="pov", fix=False):
    """Validate a screen spec: a known screen (nearest match on a typo, with a warning), known params, 1-4 cast
    members in a photo. fix=True writes the nearest id back (the renderer reads typos the same way)."""
    sid = spec_id(spec)
    if sid is None:
        errs.append(f"{where}: screen needs a name (screen: {' | '.join(ids())})")
        return None
    i, how = resolve_id(sid)
    if i is None:
        errs.append(f"{where}: unknown screen '{sid}' (screens: {', '.join(ids())})")
        return None
    if how == "nearest":
        warns.append(f"{where}: screen '{sid}' read as '{i}'")
    if fix and isinstance(spec, dict) and i != sid:
        for k in ("screen", "app", "widget", "id"):
            if spec.get(k) == sid:
                spec[k] = i
    e = get(i)
    if host not in e["hosts"] and not (host == "held" and "pov" in e["hosts"]):
        warns.append(f"{where}: screen '{i}' is made for {', '.join(e['hosts'])} (drawn anyway)")
    if isinstance(spec, dict):
        known = set(e["params"]) | {"screen", "app", "widget", "id", "notify", "battery", "elapsed", "group"}
        for k in spec:
            if k not in known:
                import difflib
                near = difflib.get_close_matches(str(k), sorted(known), n=1, cutoff=.6)
                warns.append(f"{where}: screen '{i}' has no param '{k}'" + (f" (did you mean '{near[0]}'?)" if near
                                                                              else " (ignored)"))
        for k, p in e["params"].items():
            if p["required"] and spec.get(k) in (None, ""):
                warns.append(f"{where}: screen '{i}' needs '{k}'")
            v = spec.get(k)
            if p["type"] in ("cast", "portrait") and v is not None:
                vs = v if isinstance(v, list) else [v]
                if len(vs) > 4:
                    warns.append(f"{where}: at most 4 characters in one picture (the first 4 are drawn)")
                for x in vs:
                    if R_chars is not None and isinstance(x, str) and x not in R_chars:
                        warns.append(f"{where}: '{x}' is not in the episode's characters (no face drawn)"
                                     + did_you_mean(x, R_chars))
            if p["type"] == "time" and v is not None:
                from .anim import valid_tspec
                if not valid_tspec(v):
                    errs.append(f"{where}: screen '{i}' {k} '{v}' is not a time (\"1.4s\", 0.5 = half the shot)")
    return i


def did_you_mean(x, chars):
    """' (did you mean 'principal'?)' for a misspelt character id, or ''."""
    import difflib
    near = difflib.get_close_matches(str(x).lower(), sorted(str(c) for c in chars or ()), n=1, cutoff=.75)
    return f" (did you mean '{near[0]}'?)" if near else ""


def catalog_rows():
    out = []
    for k in ids():
        e = get(k)
        out.append({"id": k, "summary": e["summary"], "aliases": list(e["aliases"]), "hosts": list(e["hosts"]),
                    "params": {a: p["type"] + (" (required)" if p["required"] else "") for a, p in e["params"].items()}})
    return out
