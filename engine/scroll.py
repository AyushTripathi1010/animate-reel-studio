"""G15 scroll prop: a paper scroll that unrolls between two hands and shows text (Devanagari or English).

Episode data (format 2, characters/design/chanakya.md):

    cast:
      - who: chanakya
        scroll: {at: "0.4s", dur: "1.2s", text: {hindi: ["..."], english: ["..."]}}   # unroll with both hands
      - who: chanakya
        held: scroll                       # a closed scroll in one hand (the default teaching prop)

`text` is a list of lines (the same in every language) or a mapping {hindi: [...], english: [...]} picked by the
episode's `language` (english -> english, anything else -> hindi; `hi` / `en` keys work too). The text belongs to
the reel, not to the character: every episode brings its own shloka / quote.

Text is shaped with HarfBuzz (uharfbuzz: conjuncts, reordered matras, reph, nukta) and drawn as glyph OUTLINES
(font.draw_glyph_with_pen -> cairo path), so the result does not depend on cairo's toy text API (which cannot shape
Indic scripts) or on the system's font matching. Fonts: ITF Devanagari Demi (Devanagari) and Palatino Bold (Latin),
both macOS system fonts, with Kohinoor / Times fallbacks.

Geometry (`hold_geom`): the open scroll is held in front of the chest, facing the viewer (a proclamation shown to
the camera); the two rollers are vertical and each hand's centre is ON its roller's centre (the IK lands the hand
exactly when reachable: the G15 gate measures the grip distance). Unrolling (u 0 -> 1) moves the rollers apart
symmetrically, and the text is revealed by the paper between them (it never slides: it is laid out once for the
fully open scroll and clipped to the paper shown).
"""
import math
import os

from . import flat
from .flat import INK, src

FONTS = {
    "deva": [("/System/Library/Fonts/Supplemental/ITFDevanagari.ttc", 2),
             ("/System/Library/Fonts/Kohinoor.ttc", 3),
             ("/Library/Fonts/NotoSansDevanagari-Bold.ttf", 0)],
    "latin": [("/System/Library/Fonts/Palatino.ttc", 2),
              ("/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf", 0),
              ("/System/Library/Fonts/Kohinoor.ttc", 3)],
    # Stage 0d phone / TV UI text: one sans face with Latin, digits, the rupee sign and Devanagari (no Apple UI font)
    "ui": [("/System/Library/Fonts/Kohinoor.ttc", 2), ("/Library/Fonts/NotoSansDevanagari-Bold.ttf", 0)],
    "ui-bold": [("/System/Library/Fonts/Kohinoor.ttc", 3), ("/Library/Fonts/NotoSansDevanagari-Bold.ttf", 0)],
}
PAPER = "f1e2b6"
PAPER_D = "dcc58e"
PAPER_EDGE = "b98a4a"
INK_TEXT = "3a1c10"
ACCENT = "9c2a18"
WOOD = "6b3a1e"
WOOD_D = "4a2612"
KNOB = "c9962e"
LINE_GAP = 1.42          # baseline-to-baseline / font size
HOLD_WAIST = 2.4        # `hold: waist`: the page this many head half-heights lower (an insert of the page frames
                        # the page with the reader's face wholly above the frame)
MIN_TEXT_PX = 56.0       # legibility at reel size (skill text rule, output px at 1080 wide)

_FONT = {}
_GLYPH = {}


def is_deva(text):
    return any("ऀ" <= ch <= "ॿ" or "꣠" <= ch <= "ꣿ" for ch in str(text))


def font(key):
    """-> (uharfbuzz Font, upem, path, index) for 'deva' or 'latin', or None when no font file is available."""
    if key in _FONT:
        return _FONT[key]
    _FONT[key] = None
    try:
        import uharfbuzz as hb
    except Exception:
        return None
    for path, idx in FONTS[key]:
        if os.path.exists(path):
            face = hb.Face(hb.Blob.from_file_path(path), idx)
            _FONT[key] = (hb.Font(face), face.upem, path, idx)
            break
    return _FONT[key]


class _Pen:
    def __init__(self):
        self.ops = []
        self.cur = (0.0, 0.0)

    def moveTo(self, p):
        self.ops.append(("M", p)); self.cur = p

    def lineTo(self, p):
        self.ops.append(("L", p)); self.cur = p

    def curveTo(self, a, b, p):
        self.ops.append(("C", a, b, p)); self.cur = p

    def qCurveTo(self, *pts):
        # TrueType quadratic spline with implied on-curve points -> cubic segments
        pts = list(pts)
        cur = self.cur
        offs, end = pts[:-1], pts[-1]
        for i, q in enumerate(offs):
            nxt = end if i == len(offs) - 1 else ((q[0] + offs[i + 1][0]) / 2, (q[1] + offs[i + 1][1]) / 2)
            a = (cur[0] + 2 / 3 * (q[0] - cur[0]), cur[1] + 2 / 3 * (q[1] - cur[1]))
            b = (nxt[0] + 2 / 3 * (q[0] - nxt[0]), nxt[1] + 2 / 3 * (q[1] - nxt[1]))
            self.ops.append(("C", a, b, nxt))
            cur = nxt
        if not offs:
            self.ops.append(("L", end))
        self.cur = end

    def closePath(self):
        self.ops.append(("Z",))

    def endPath(self):
        pass


def glyph_ops(key, gid):
    k = (key, gid)
    if k not in _GLYPH:
        f = font(key)
        pen = _Pen()
        f[0].draw_glyph_with_pen(gid, pen)
        _GLYPH[k] = pen.ops
    return _GLYPH[k]


def shape(text, key=None):
    """-> (key, [(gid, x, y) in font units], advance in font units, glyph infos)."""
    import uharfbuzz as hb
    key = key or ("deva" if is_deva(text) else "latin")
    f = font(key)
    buf = hb.Buffer(); buf.add_str(str(text)); buf.guess_segment_properties()
    hb.shape(f[0], buf, {"kern": True, "liga": True})
    x, out = 0, []
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        out.append((info.codepoint, x + pos.x_offset, pos.y_offset))
        x += pos.x_advance
    return key, out, x, buf.glyph_infos


def text_width(text, size, key=None):
    key, _, adv, _ = shape(text, key)
    return adv * size / font(key)[1]


def text_path(c, text, x, y, size, anchor="c", key=None):
    """Append the outlines of `text` to c's path, baseline at y; anchor c / l / r on x (key: a FONTS key, default
    by script). -> width."""
    key, gl, adv, _ = shape(text, key)
    k = size / font(key)[1]
    w = adv * k
    x0 = x - (w / 2 if anchor == "c" else (w if anchor == "r" else 0.0))
    for gid, gx, gy in gl:
        ox, oy = x0 + gx * k, y - gy * k
        for op in glyph_ops(key, gid):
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


def wrap(text, size, max_w):
    words = str(text).split()
    lines, cur = [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if not cur or text_width(t, size) <= max_w:
            cur = t
        else:
            lines.append(cur); cur = w
    if cur:
        lines.append(cur)
    return lines


def layout(lines, box_w, box_h, size_max=None, size_min=None):
    """Fit lines into a box -> (size, [line, ...]): the largest size up to size_max at which every line fits the
    width (long lines wrap once the size reaches size_min) and the block fits the height."""
    s, out, _g = layout_groups(lines, box_w, box_h, size_max, size_min)
    return s, out


def layout_groups(lines, box_w, box_h, size_max=None, size_min=None):
    """layout() -> (size, [line, ...], [laid-out lines per written line])."""
    lines = [str(x) for x in (lines or []) if str(x).strip()]
    if not lines:
        return 0.0, [], []
    size_max = size_max or box_h / max(1, len(lines)) / LINE_GAP
    size_min = size_min or size_max * .45
    s = size_max
    while s >= size_min * .6:
        out, groups = [], []
        for ln in lines:
            part = wrap(ln, s, box_w) if (text_width(ln, s) > box_w and s <= size_min) else [ln]
            out += part
            groups.append(len(part))
        fits_w = all(text_width(x, s) <= box_w for x in out)
        fits_h = len(out) * s * LINE_GAP <= box_h
        if fits_w and fits_h:
            return s, out, groups
        s *= .95
    return s, out, groups


def shown_lines(sc, n, groups=None):
    """Laid-out lines shown of n at the pose's reveal time (sc["line_t"]). B1 (`by: source`, set by the cut planner
    with craft_version 2): a written line wrapped over two laid-out lines is revealed whole, so the k-th reveal shows
    exactly the first k written lines (the planner and the page's push per line count written lines)."""
    lt = sc.get("line_t")
    if not lt:
        return n
    k = int(math.floor(lt[0] / max(.05, lt[1]))) + 1
    if sc.get("by") == "source" and groups:
        return max(0, min(n, sum(groups[:max(0, k)])))
    return max(0, min(n, k))


# ------------------------------------------------------------------ episode data
def lines_for(spec, language):
    """Scroll text of a cast entry's scroll / held spec for the episode language -> list of lines."""
    if isinstance(spec, dict) and "text" in spec:
        spec = spec["text"]
    if spec is None:
        return []
    if isinstance(spec, str):
        return [spec]
    if isinstance(spec, list):
        return [str(x) for x in spec]
    if isinstance(spec, dict):
        lang = str(language or "hindi").lower()
        en = lang.startswith("en")
        for k in (("english", "en") if en else ("hindi", "hi", "sanskrit")):
            if k in spec:
                return lines_for(spec[k], language)
        for v in spec.values():
            return lines_for(v, language)
    return []


def resolve_episode(ep):
    """Prepare: every cast entry with `scroll:` (or `held: {item: scroll, text: ...}`) gets `_scroll_lines` for the
    episode's language, and a dict `held` becomes the item name.

    Continuity across cuts: when a shot ends with a character's scroll open (no `close`) and the next shot gives
    the same character a `scroll:` without an explicit `open:`, it starts open (`open: true`): the paper cannot roll
    itself up and open again on the cut."""
    lang = ep.get("language", "hindi")
    prev_open = set()
    for s in ep.get("shots") or []:
        now_open = set()
        for e in s.get("cast") or []:
            if not isinstance(e, dict) or not isinstance(e.get("scroll"), dict):
                continue
            sc = e["scroll"]
            if "open" not in sc and e.get("who") in prev_open:
                sc["open"] = True
            if sc.get("close") is None:
                now_open.add(e.get("who"))
        prev_open = now_open

    def casts(s):
        yield s.get("cast")
        for ph in s.get("phases") or []:
            if isinstance(ph, dict):
                yield ph.get("cast")
        sp = s.get("split")
        for pn in (sp.get("panes") if isinstance(sp, dict) else None) or []:
            if isinstance(pn, dict):
                yield pn.get("cast")
    for s in ep.get("shots") or []:
        for e in [e for cs in casts(s) for e in (cs or [])]:
            if not isinstance(e, dict):
                continue
            h = e.get("held")
            if isinstance(h, dict):
                e["_scroll_lines"] = lines_for(h, lang)
                e["held"] = str(h.get("item", "scroll"))
            sc = e.get("scroll")
            if isinstance(sc, dict):
                e["_scroll_lines"] = lines_for(sc, lang)


def unroll(spec, t, d=10.0):
    """Unroll amount u (0 closed .. 1 open) of a cast entry's scroll spec at shot time t (eased smoothstep). Times:
    seconds (number or "0.5s") or a share of the shot ("40%"). `close` rolls it up again from that time.
    `open: true`: the scroll is already open when the shot starts (continuity across a cut: no unroll)."""
    from .contact import _secs
    at = _secs(spec.get("at"), d, 0.0)
    dur = max(.05, _secs(spec.get("dur"), d, 1.0))
    u = 1.0 if spec.get("open") is True else max(0.0, min(1.0, (t - at) / dur))
    if spec.get("close") is not None:
        ct = _secs(spec["close"], d, d)
        u = min(u, max(0.0, min(1.0, 1 - (t - ct) / dur)))
    return u * u * (3 - 2 * u)


def line_time(spec, t, d=10.0):
    """`reveal: line` shows the lines one by one (every `every` s, default 0.6) from the middle of the unroll:
    -> (seconds since the first line, every) or None (all lines show as the paper opens)."""
    if str(spec.get("reveal", "")) != "line":
        return None
    from .contact import _secs
    at = _secs(spec.get("at"), d, 0.0)
    if spec.get("open") is True:
        return (t - at, _secs(spec.get("every"), d, .6))       # already open: the first line shows at `at`
    dur = max(.05, _secs(spec.get("dur"), d, 1.0))
    return (t - at - dur * .5, _secs(spec.get("every"), d, .6))


# ------------------------------------------------------------------ geometry
def hold_geom(C, J, pose):
    """Open-scroll geometry in rig units for the pose: centre, paper half sizes, the two roller grip points and
    which hand holds which (kA: the screen-left hand, kB: the screen-right hand)."""
    sc = pose.get("scroll") or {}
    u = float(sc.get("u", 1.0))
    ct = abs(J["ct"])
    foreshort = .62 + .38 * ct
    # a tall page (text fills it by height) narrow enough for a medium shot's safe box
    hh = C["head_ry"] * 2.1
    hw_open = C["sw"] * 1.3 * foreshort
    rr = C["hand_r"] * .3
    hw = rr * 2.2 + (hw_open - rr * 2.2) * u
    cx = J["C"][0] + J["dirx"] * abs(J["st"]) * C["upper"] * .55
    # `hold: waist` lowers the page (an insert of the page keeps the face out of the frame)
    cy = J["C"][1] + C["torso"] * .32 + C["head_ry"] * (HOLD_WAIST if sc.get("hold") == "waist" else .6)
    shR, shL = J["sh"]["R"], J["sh"]["L"]
    kA = "R" if shR[0] <= shL[0] else "L"
    kB = "L" if kA == "R" else "R"
    return {"cx": cx, "cy": cy, "hh": hh, "hw": hw, "hw_open": hw_open, "rr": rr, "u": u, "fs": foreshort,
            "gR": (cx - hw, cy), "gL": (cx + hw, cy), "kR": kA, "kL": kB}


def grip_points(C, J, pose):
    """{hand: roller grip point} of a pose with an open scroll (world rig units)."""
    g = pose.get("scroll_geom") or hold_geom(C, J, pose)
    return {g["kR"]: g["gR"], g["kL"]: g["gL"]}


def grip_distance(C, J, pose):
    """Largest distance (rig units) between a hand centre and its roller grip point."""
    gp = grip_points(C, J, pose)
    return max(math.hypot(J["hand"][k][0] - p[0], J["hand"][k][1] - p[1]) for k, p in gp.items())


# ------------------------------------------------------------------ drawing
def draw_open(c, C, J, pose, lw):
    """The open scroll (paper, text, rollers) between the hands, in rig units."""
    g = pose.get("scroll_geom") or hold_geom(C, J, pose)
    sc = pose.get("scroll") or {}
    lines = sc.get("lines") or []
    cx, cy, hh, hw, rr = g["cx"], g["cy"], g["hh"], g["hw"], g["rr"]
    # paper (slightly curled edges: flat shapes, a darker band next to each roller)
    if hw > rr * 1.2:
        def paper():
            c.move_to(cx - hw, cy - hh)
            c.curve_to(cx - hw * .5, cy - hh - 3, cx + hw * .5, cy - hh + 3, cx + hw, cy - hh)
            c.line_to(cx + hw, cy + hh)
            c.curve_to(cx + hw * .5, cy + hh + 3, cx - hw * .5, cy + hh - 3, cx - hw, cy + hh)
            c.close_path()
        paper(); flat.fill_ink(c, PAPER, lw * .8)
        c.save(); paper(); c.clip()
        for sx in (-1, 1):
            c.rectangle(cx + sx * hw - (rr * 2.4 if sx > 0 else 0), cy - hh - 6, rr * 2.4, hh * 2 + 12)
            src(c, PAPER_D); c.fill()
        # border rule inside the margin
        m = hh * .1
        c.rectangle(cx - g["hw_open"] + m * 1.8, cy - hh + m, (g["hw_open"] - m * 1.8) * 2, hh * 2 - m * 2)
        src(c, ACCENT, .85); c.set_line_width(max(1.0, lw * .45)); c.stroke()
        # text: laid out for the fully open scroll, revealed by the paper shown
        if lines:
            size, out, groups = _text_layout(g, lines, True)
            n = len(out)
            shown = shown_lines(sc, n, groups)
            y0 = cy - (n - 1) * size * LINE_GAP / 2 + size * .36
            c.save(); c.translate(cx, 0); c.scale(g["fs"], 1)
            for i, ln in enumerate(out[:shown]):
                text_path(c, ln, 0.0, y0 + i * size * LINE_GAP, size)
            if shown:
                from . import textlog       # readable prop text: the direction check's size and safe-box rules
                textlog.record(c, "prop", out[0], size / math.sqrt(max(1e-6, g["fs"])))
            src(c, INK_TEXT); c.fill()
            c.restore()
            sc["_size"] = size
            sc["_n"] = n
        c.restore()
    # rollers: wooden dowels with gold knobs, the rolled paper thicker while closed
    roll = rr * (1.0 + 1.3 * (1 - g["u"]))
    for sx in (-1, 1):
        x = cx + sx * hw
        flat.rrect_path(c, x - roll, cy - hh - 2, roll * 2, hh * 2 + 4, roll * .6)
        flat.fill_ink(c, PAPER if g["u"] < .98 else PAPER_D, lw * .7)
        flat.rrect_path(c, x - rr * .55, cy - hh - rr * 2.6, rr * 1.1, hh * 2 + rr * 5.2, rr * .5)
        flat.fill_ink(c, WOOD, lw * .6)
        for sy in (-1, 1):
            flat.ell_path(c, x, cy + sy * (hh + rr * 2.7), rr * .9, rr * .7)
            flat.fill_ink(c, KNOB, lw * .5)


def draw_closed(c, r, lw):
    """A rolled scroll held in one hand (local origin at the grip): a paper cylinder with a red tie."""
    L = r * 3.2
    rad = r * .42
    c.save(); c.rotate(-.12)
    flat.rrect_path(c, -rad, -L * .62, rad * 2, L, rad * .9); flat.fill_ink(c, PAPER, lw)
    flat.rrect_path(c, -rad, -L * .62, rad * .7, L, rad * .3); src(c, PAPER_D); c.fill()
    for sy in (-1, 1):
        flat.ell_path(c, 0, sy * L * .5 - L * .12 + (L * .0 if sy < 0 else 0), rad * 1.05, rad * .38)
        flat.fill_ink(c, PAPER_D, lw * .6)
    c.rectangle(-rad * 1.05, -L * .2, rad * 2.1, r * .28); src(c, ACCENT); c.fill()
    c.restore()


def _text_layout(g, lines, groups=False):
    """(size, wrapped lines[, laid-out lines per written line]) of the scroll text, laid out for the fully open
    paper (rig units)."""
    m = g["hh"] * .1
    bw = (g["hw_open"] - m * 3.2) * 2 / g["fs"]
    bh = g["hh"] * 2 - m * 3.0
    return layout_groups(lines, bw, bh) if groups else layout(lines, bw, bh)


def metrics(C, J, pose):
    """Telemetry of a pose with an open scroll: unroll u, text em size (rig units; x the rig record's px per unit
    for output px), lines shown / laid out, and the largest hand-to-roller grip distance (rig units)."""
    g = pose.get("scroll_geom") or hold_geom(C, J, pose)
    sc = pose.get("scroll") or {}
    lines = sc.get("lines") or []
    size, out, groups = _text_layout(g, lines, True) if lines else (0.0, [], [])
    n = len(out)
    shown = shown_lines(sc, n, groups)
    return {"u": round(float(g["u"]), 4), "text": round(float(size), 3), "lines": [shown, n],
            "grip": round(float(grip_distance(C, J, pose)), 3)}


def writing_box(g):
    """Rig-unit box of the written area of the fully open page (inside the border rule): an insert of the page
    keeps this in the platform safe box, while the paper's ends and the rollers may run to the frame's edges."""
    m = g["hh"] * .1
    return (g["cx"] - g["hw_open"] + m * 1.8, g["cy"] - g["hh"] + m, g["cx"] + g["hw_open"] - m * 1.8,
            g["cy"] + g["hh"] - m)


def text_box(C, J, pose):
    """World rig-unit box of the open scroll's paper (for telemetry / key action)."""
    g = pose.get("scroll_geom") or hold_geom(C, J, pose)
    return (g["cx"] - g["hw"] - g["rr"] * 2, g["cy"] - g["hh"] - g["rr"] * 3, g["cx"] + g["hw"] + g["rr"] * 2,
            g["cy"] + g["hh"] + g["rr"] * 3)
