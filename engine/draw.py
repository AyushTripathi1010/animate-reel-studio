"""Drawing primitives (kept identical to the legacy renderer's helpers)."""
import math
import cairo

TAU = 2 * math.pi
INK = "1b1020"


def parse_color(spec, default=(0, 0, 0)):
    """hex 'rrggbb' / '#rrggbb' / 'rrggbbaa', or [r,g,b(,a)] floats 0..1 (or ints 0..255). -> tuple floats"""
    if spec is None:
        return tuple(default)
    if isinstance(spec, str):
        h = spec.strip().lstrip("#")
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        if len(h) not in (6, 8):
            raise ValueError(f"bad colour {spec!r}")
        return tuple(int(h[i:i + 2], 16) / 255 for i in range(0, len(h), 2))
    vals = [float(v) for v in spec]
    if any(v > 1 for v in vals):
        vals = [v / 255 for v in vals]
    return tuple(vals)


def valid_color(spec):
    try:
        parse_color(spec)
        return True
    except Exception:
        return False


def rgb(c, h):
    if isinstance(h, str) and len(h) == 6:
        c.set_source_rgb(*[int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)])
        return
    col = parse_color(h)
    if len(col) == 4:
        c.set_source_rgba(*col)
    else:
        c.set_source_rgb(*col[:3])


def rgba(c, h, a):
    col = parse_color(h)
    c.set_source_rgba(col[0], col[1], col[2], a)


def to_hex(col):
    return "".join(f"{int(round(clamp01(v) * 255)):02x}" for v in col[:3])


def clamp01(v):
    return 0.0 if v < 0 else 1.0 if v > 1 else v


def mix(a, b, k):
    """Blend two colours; returns hex."""
    ca, cb = parse_color(a), parse_color(b)
    return to_hex([ca[i] + (cb[i] - ca[i]) * k for i in range(3)])


def shade(h, k):
    """k<1 darker, k>1 lighter (towards white)."""
    if k <= 1:
        return to_hex([v * k for v in parse_color(h)[:3]])
    return mix(h, "ffffff", min(1.0, k - 1))


def ell(c, x, y, rx, ry, fill=None, line=6, rot=0):
    c.save(); c.translate(x, y); c.rotate(rot); c.scale(max(rx, .1), max(ry, .1)); c.arc(0, 0, 1, 0, TAU); c.restore()
    if fill: rgb(c, fill); c.fill_preserve()
    if line: rgb(c, INK); c.set_line_width(line); c.stroke()
    c.new_path()


def rrect(c, x, y, w, h, r, fill, line=6):
    c.new_sub_path()
    for cx, cy, a in ((x + w - r, y + r, -90), (x + w - r, y + h - r, 0), (x + r, y + h - r, 90), (x + r, y + r, 180)):
        c.arc(cx, cy, r, math.radians(a), math.radians(a + 90))
    c.close_path()
    if fill: rgb(c, fill); c.fill_preserve()
    if line: rgb(c, INK); c.set_line_width(line); c.stroke()
    c.new_path()


def stroke(c, pts, col, w):
    c.set_line_cap(cairo.LINE_CAP_ROUND); c.set_line_join(cairo.LINE_JOIN_ROUND)
    c.move_to(*pts[0])
    if len(pts) == 3: c.curve_to(*pts[1], *pts[1], *pts[2])
    else:
        for p in pts[1:]: c.line_to(*p)
    rgb(c, col); c.set_line_width(w); c.stroke()


def poly(c, pts, fill, line=6, close=True):
    c.move_to(*pts[0])
    for p in pts[1:]:
        c.line_to(*p)
    if close:
        c.close_path()
    if fill: rgb(c, fill); c.fill_preserve()
    if line: rgb(c, INK); c.set_line_width(line); c.stroke()
    c.new_path()


def fill_path(c, fill, line=6, alpha=None):
    if fill:
        if alpha is None: rgb(c, fill)
        else: rgba(c, fill, alpha)
        c.fill_preserve()
    if line: rgb(c, INK); c.set_line_width(line); c.stroke()
    c.new_path()


def heart(c, x, y, s, fill="e53950", line=4):
    c.save(); c.translate(x, y); c.scale(s, s)
    c.move_to(0, 12)
    c.curve_to(-22, -2, -14, -22, 0, -10)
    c.curve_to(14, -22, 22, -2, 0, 12)
    c.close_path(); c.restore()
    fill_path(c, fill, line)


def hand(c, x, y, skin, kind="open", ang=0):
    c.save(); c.translate(x, y); c.rotate(ang)
    if kind == "point":
        rrect(c, -12, -105, 28, 85, 14, skin, 5)
        ell(c, 0, 0, 40, 38, skin, 5)
    elif kind == "fist":
        ell(c, 0, 0, 42, 38, skin, 5)
        for k in (-1, 0, 1):
            stroke(c, [(k * 16 - 6, -30), (k * 16 - 6, -14)], INK, 4)
    elif kind == "thumb":
        rrect(c, -14, -88, 28, 70, 14, skin, 5)
        ell(c, 0, 0, 42, 38, skin, 5)
        for k in (0, 1):
            stroke(c, [(10, -6 + k * 16), (30, -6 + k * 16)], INK, 4)
    elif kind == "palm":
        rrect(c, -22, -95, 44, 120, 22, skin, 5)
    elif kind == "paw":
        ell(c, 0, 0, 40, 36, skin, 5)
        for dx in (-16, 0, 16):
            stroke(c, [(dx, -30), (dx, -18)], INK, 4)
    else:
        for k, dx in enumerate((-33, -11, 11, 33)):
            rrect(c, dx - 11, -72 + abs(k - 1.5) * 8, 22, 60, 11, skin, 5)
        ell(c, 0, 0, 44, 40, skin, 5)
        ell(c, -46, -4, 13, 27, skin, 5, -.7)
    c.restore()


HAND_KINDS = ["open", "point", "fist", "thumb", "palm", "paw"]
