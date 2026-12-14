"""Flat 2D drawing for engine v2 (format-2 episodes).

Rules of the style (video-direction skill §10, docs/SKILL_GAP_ANALYSIS.md S2):
* no gradients anywhere: every fill is one solid colour;
* shading is a darker flat shape on the side away from ONE light (`light_vec`), never a ramp;
* optional rim light: a thin flat band of light colour on the lit edge (dark scenes);
* clean, consistent ink outlines: one ink colour, widths from `ink_width`, round caps and joins.

Shared by engine/rig.py (characters), engine/bg2.py (flat locations) and tools/model_sheet.py.
"""
import math

import cairo

from .draw import parse_color, to_hex, mix, shade

TAU = 2 * math.pi
INK = "22161f"          # one ink colour for every v2 outline
LW = 4.4                # outline width in output pixels at 1080 wide for a character at scale 1 (see ink_width)

LIGHTS = {"left": (-1.0, -.35), "upper-left": (-.8, -.6), "right": (1.0, -.35), "upper-right": (.8, -.6),
          "top": (0.0, -1.0), "front": (-.3, -.25)}
DEFAULT_LIGHT = "upper-left"


def light_vec(spec=None):
    """Unit vector pointing from a shape TOWARDS the light, in screen coordinates (y down).
    spec: name in LIGHTS, an angle in degrees (0 = from the right, 90 = from above), [x, y], or None."""
    if spec is None:
        spec = DEFAULT_LIGHT
    if isinstance(spec, str):
        v = LIGHTS.get(spec, LIGHTS[DEFAULT_LIGHT])
    elif isinstance(spec, (int, float)) and not isinstance(spec, bool):
        a = math.radians(float(spec))
        v = (math.cos(a), -math.sin(a))
    elif isinstance(spec, dict):
        return light_vec(spec.get("dir"))
    else:
        try:
            v = (float(spec[0]), float(spec[1]))
        except (TypeError, ValueError, IndexError):
            v = LIGHTS[DEFAULT_LIGHT]
    n = math.hypot(*v) or 1.0
    return (v[0] / n, v[1] / n)


def light_side(light):
    """+1 if the light comes from the right of the frame, -1 from the left (0: straight above)."""
    return 0 if abs(light[0]) < 1e-6 else (1 if light[0] > 0 else -1)


def ink_width(k):
    """Outline width in character units for a character drawn at k design-px per unit. Grows with sqrt(k) on
    screen, so every character in one shot (same k) gets the same line and small background figures thinner."""
    return LW / 1.5 / math.sqrt(max(k, 1e-3))


# ------------------------------------------------------------------ colour
def hx(h):
    return parse_color(h)[:3]


def src(c, h, a=None):
    r, g, b = hx(h)
    if a is None:
        c.set_source_rgb(r, g, b)
    else:
        c.set_source_rgba(r, g, b, a)


def darker(h, k=.78):
    """Flat shadow colour: darker and slightly warmer/more saturated (reads better than plain black mixing)."""
    r, g, b = hx(h)
    return to_hex((r * k, g * k * .95, b * k * .97))


def lighter(h, k=.35):
    return mix(h, "ffffff", k)


def haze(h, towards, k):
    """Flat atmospheric haze: blend towards the scene background colour (lower contrast, still one colour)."""
    return mix(h, towards, k)


# ------------------------------------------------------------------ paths
def ell_path(c, x, y, rx, ry, rot=0.0):
    c.save(); c.translate(x, y); c.rotate(rot); c.scale(max(rx, .01), max(ry, .01))
    c.new_sub_path(); c.arc(0, 0, 1, 0, TAU); c.restore()


def rrect_path(c, x, y, w, h, r):
    r = max(0.0, min(r, w / 2, h / 2))
    c.new_sub_path()
    c.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    c.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    c.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    c.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    c.close_path()


def poly_path(c, pts, close=True):
    c.move_to(*pts[0])
    for p in pts[1:]:
        c.line_to(*p)
    if close:
        c.close_path()


def smooth_path(c, pts, close=True):
    """Closed (or open) Catmull-Rom spline through pts, as cubic Béziers."""
    n = len(pts)
    if n < 3:
        poly_path(c, pts, close)
        return
    c.move_to(*pts[0])
    rng = range(n) if close else range(n - 1)
    for i in rng:
        p0 = pts[(i - 1) % n] if (close or i > 0) else pts[i]
        p1, p2 = pts[i], pts[(i + 1) % n]
        p3 = pts[(i + 2) % n] if (close or i + 2 < n) else p2
        c.curve_to(p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6,
                   p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6, p2[0], p2[1])
    if close:
        c.close_path()


def capsule_path(c, a, b, ra, rb):
    """Tapered capsule from circle (a, ra) to circle (b, rb): the outer tangents plus both end arcs."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    d = math.hypot(dx, dy)
    if d < 1e-6 or d <= abs(ra - rb):
        r = max(ra, rb)
        p = a if ra >= rb else b
        c.new_sub_path(); c.arc(p[0], p[1], r, 0, TAU); c.close_path()
        return
    ang = math.atan2(dy, dx)
    k = math.acos(max(-1.0, min(1.0, (ra - rb) / d)))
    c.new_sub_path()
    c.arc(b[0], b[1], rb, ang - k, ang + k)
    c.arc(a[0], a[1], ra, ang + k, ang + TAU - k)
    c.close_path()


# ------------------------------------------------------------------ fills
def fill_ink(c, fill, lw, a=None):
    """Fill the current path with one flat colour, then outline it with ink (lw=0: no outline)."""
    if fill:
        src(c, fill, a); c.fill_preserve()
    if lw:
        src(c, INK); c.set_line_width(lw); c.set_line_join(cairo.LINE_JOIN_ROUND); c.stroke_preserve()
    c.new_path()


def cel(c, path_fn, base, dark, lw, light, amount):
    """Flat cel shading: `dark` over the whole shape, then the same shape moved `amount` towards the light in
    `base`, clipped to the shape. Leaves one flat dark band on the side away from the light."""
    c.save()
    path_fn(); c.clip()
    src(c, dark); c.paint()
    c.translate(light[0] * amount, light[1] * amount)
    path_fn(); src(c, base); c.fill()
    c.restore()
    if lw:
        path_fn(); src(c, INK); c.set_line_width(lw); c.set_line_join(cairo.LINE_JOIN_ROUND); c.stroke()
        c.new_path()


def rim(c, path_fn, col, light, width):
    """Rim light: a flat band of `col` along the edge that faces the light, inside the shape."""
    c.save()
    path_fn(); c.clip()
    path_fn()
    c.save(); c.translate(-light[0] * width, -light[1] * width); path_fn(); c.restore()
    c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
    src(c, col); c.fill()
    c.restore()


def line(c, pts, col, w, a=None, cap=cairo.LINE_CAP_ROUND):
    c.set_line_cap(cap); c.set_line_join(cairo.LINE_JOIN_ROUND)
    c.move_to(*pts[0])
    for p in pts[1:]:
        c.line_to(*p)
    src(c, col, a); c.set_line_width(w); c.stroke()


def curve(c, p0, p1, p2, col, w, a=None):
    """Quadratic-looking curve through control point p1 (drawn as a cubic)."""
    c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.move_to(*p0)
    c.curve_to(p0[0] + (p1[0] - p0[0]) * 2 / 3, p0[1] + (p1[1] - p0[1]) * 2 / 3,
               p2[0] + (p1[0] - p2[0]) * 2 / 3, p2[1] + (p1[1] - p2[1]) * 2 / 3, *p2)
    src(c, col, a); c.set_line_width(w); c.stroke()


def limb(c, pts, widths, col, lw, dark=None, light=None):
    """Tapered limb through joints `pts` with a width per joint, one clean merged outline.

    Pass 1 draws every segment inflated by the ink width in ink, pass 2 fills them flat; with `dark` the fill is
    the dark colour and a narrower base-colour core is shifted towards the light (flat shadow band)."""
    segs = list(zip(pts, pts[1:], widths, widths[1:]))
    if lw:
        src(c, INK)
        for a, b, wa, wb in segs:
            capsule_path(c, a, b, wa / 2 + lw, wb / 2 + lw); c.fill()
    src(c, dark or col)
    for a, b, wa, wb in segs:
        capsule_path(c, a, b, wa / 2, wb / 2); c.fill()
    if dark:
        lv = light or light_vec()
        src(c, col)
        for a, b, wa, wb in segs:
            off = (lv[0] * wa * .14, lv[1] * wa * .14)
            capsule_path(c, (a[0] + off[0], a[1] + off[1]), (b[0] + off[0], b[1] + off[1]), wa * .34, wb * .34)
            c.fill()


def blank_surface(w, h, col=None):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(w), int(h))
    if col:
        c = cairo.Context(s); src(c, col); c.paint()
    return s


__all__ = ["INK", "LW", "TAU", "light_vec", "light_side", "ink_width", "src", "darker", "lighter", "haze", "mix",
           "shade", "ell_path", "rrect_path", "poly_path", "smooth_path", "capsule_path", "fill_ink", "cel", "rim",
           "line", "curve", "limb", "blank_surface"]
