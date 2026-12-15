"""The shape language: a prop drawn from data (architecture.md section 4.3).

An item's `draw: {shapes: [...]}` is a list of shape records drawn about the item's origin with the same flat
helpers the hand-written drawers use (engine/flat.py: rrect_path, ell_path, poly_path, fill_ink, line), so the
output is pixel-identical to the equivalent code (the physics book, ball, chalk, slipper, box and brick moved here
from engine/physics.py with no visual change).

Shapes (one primitive key each):
    rect: [x, y, w, h]                 rrect: [x, y, w, h, radius]
    circle: [x, y, radius]             ellipse: [x, y, rx, ry, rot?]   (rot in radians)
    poly: [[x, y], ...]                line: [[x, y], ...]           (a stroke, round caps)
    curve: [[x, y], [cx, cy], [x, y]]  (a stroke through a control point)
    arc: [x, y, radius, a0, a1]        (a stroke, angles in radians)
    capsule: [[x, y], [x, y], ra, rb]
    band: [half_width, y_end, y_top, back?]   (a stroke over a head that turns with it: a half ellipse from ear to
                                       ear through y_top, `back` behind the ear line; seen turned, the half on the
                                       far side of the head is drawn behind the head, the near half in front)
    path: [[M, x, y], [L, x, y], [C, x1, y1, x2, y2, x, y], [Z]]
    text: "literal" or "slot:<name>", with box: [x, y, w, h]
    group: [shapes...], with translate: [x, y], rotate: a, scale: [sx, sy], mirror: true, clip: <one shape>

Paint and lines: fill / stroke: a hex colour, a role (skin, skin_d, hair, top, top_d, accent, bottom, ink, white,
or a location palette role: wall, floor, wood, metal, main ...), `param:<name>` (the item's params, overridable
per use), or {of: <paint>, darker: k | lighter: k}. ink: outline width as a share of the ink width (0 = none);
width: a stroke's width as a share of the ink width (width_u: in drawing units); alpha: 0..1; cap: round|butt.

Numbers: a coordinate is a number in the frame's unit (an item's hand radius r, a head's rx ...) or a sum of
frame variables {w: -.5, r: .2} (-0.5 w + 0.2 r). Any number may be animated: {sin: [amp, freq, phase]} or
{key: [[t, v], ...]} on the clock t (seconds).

Frame variables of a held item (the hand frame): r (hand radius), w / h (its physics box) and, from the drawing's
origin to the holder's body, hu (up to the top of the head), hx (across to the head's centre), hb (across to just
beside the head on the hand's side) and hf (down to the floor): an open umbrella's canopy over the head, a trolley's
wheels on the floor, on every body (engine/items.py hand_vars).

Conditions on any shape: side: far|near (worn items: drawn behind / in front of the body part), view: [front,
side, back], when: {state: <name> | [names]} (an item state; `default` is the look with no state: lying, flying,
placed; in a hand an item with states shows its first one), each: true (drawn once per ear in a head frame, once per eye
in a face frame, mirrored for the left one and foreshortened with the turn; a far ear's copy goes behind the head).

Never crashes: an unknown key or a bad value skips that shape (check() lists the problems).
"""
from __future__ import annotations

import math

import cairo

from . import flat
from .flat import INK, src, rrect_path, ell_path, poly_path, fill_ink, capsule_path

PRIMS = ("rect", "rrect", "circle", "ellipse", "poly", "line", "curve", "arc", "capsule", "path", "text", "group",
         "band")
STYLE_KEYS = {"fill", "stroke", "ink", "width", "width_u", "alpha", "cap", "side", "view", "when", "each", "box",
              "translate", "rotate", "scale", "mirror", "clip", "size", "font"}
ROLE_KEYS = ("skin", "skin_d", "hair", "top", "top_d", "accent", "bottom", "ink", "white")
TAU = 2 * math.pi


class Env:
    """Drawing environment: frame variables (vars), the default unit name, params, colour roles, the clock, the
    item state, the current pass (far/near) and the view."""

    def __init__(self, vars_, unit="r", params=None, roles=None, t=0.0, state=None, pass_="near", view="front",
                 lw=1.0, ears=None, turn=0.0):
        self.vars = dict(vars_)
        self.unit = unit
        self.params = dict(params or {})
        self.roles = dict(roles or {})
        self.t = float(t or 0.0)
        self.state = state
        self.pass_ = pass_
        self.view = view
        self.lw = float(lw)
        self.ears = ears              # [(side, x, depth, x-scale)] for `each: true` shapes
        self.turn = float(turn or 0.0)  # head turn (radians) of a head frame: `band` shapes follow it


def _anim(v, t):
    if "sin" in v:
        a = v["sin"] if isinstance(v["sin"], (list, tuple)) else [v["sin"]]
        amp = float(a[0]) if a else 0.0
        fr = float(a[1]) if len(a) > 1 else 1.0
        ph = float(a[2]) if len(a) > 2 else 0.0
        return amp * math.sin(TAU * fr * t + ph)
    ks = v.get("key") or []
    pts = sorted((float(k[0]), float(k[1])) for k in ks if isinstance(k, (list, tuple)) and len(k) == 2)
    if not pts:
        return 0.0
    if t <= pts[0][0]:
        return pts[0][1]
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if t <= t1:
            return v0 + (v1 - v0) * ((t - t0) / (t1 - t0) if t1 > t0 else 1.0)
    return pts[-1][1]


def num(v, env):
    """A coordinate / length in drawing units."""
    if isinstance(v, bool):
        raise ValueError("bool")
    if isinstance(v, str):
        v = float(v)              # YAML 1.1 reads "-.5" as a string
    if isinstance(v, (int, float)):
        return float(v) * env.vars[env.unit]
    if isinstance(v, dict):
        if "sin" in v or "key" in v:
            return _anim(v, env.t) * env.vars[env.unit]
        s = 0.0
        for k, coef in v.items():
            if k not in env.vars:
                raise ValueError(f"unknown variable '{k}'")
            s += float(coef) * env.vars[k] if not isinstance(coef, dict) else _anim(coef, env.t) * env.vars[k]
        return s
    raise ValueError(f"bad number {v!r}")


def scal(v, env):
    """A plain number (angle, share): not scaled by the unit."""
    if isinstance(v, bool):
        raise ValueError("bool")
    if isinstance(v, str):
        v = float(v)
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, dict) and ("sin" in v or "key" in v):
        return _anim(v, env.t)
    if isinstance(v, dict) and v and all(k in env.vars for k in v):
        return sum(float(coef) * env.vars[k] for k, coef in v.items())    # an angle variable: {ha: .5}
    raise ValueError(f"bad number {v!r}")


def pt(p, env):
    return (num(p[0], env), num(p[1], env))


def paint(v, env):
    """-> hex colour (6 chars) or None."""
    if v is None or v is False:
        return None
    if isinstance(v, dict):
        base = paint(v.get("of"), env)
        if base is None:
            return None
        if "darker" in v:
            return flat.darker(base, float(v["darker"]))
        if "lighter" in v:
            return flat.lighter(base, float(v["lighter"]))
        if "mix" in v and isinstance(v["mix"], (list, tuple)) and len(v["mix"]) == 2:
            other = paint(v["mix"][0], env)
            return flat.mix(base, other, float(v["mix"][1])) if other else base
        return base
    s = str(v).strip()
    if s.startswith("param:"):
        return paint(env.params.get(s[6:]), env)
    if s == "ink":
        return INK
    if s == "white":
        return "ffffff"
    if s in env.roles:
        return env.roles[s]
    h = s.lstrip("#").lower()
    if len(h) in (6, 8) and all(ch in "0123456789abcdef" for ch in h):
        return h[:6]
    raise ValueError(f"unknown colour {v!r}")


def _ok_cond(sh, env, default_pass="near"):
    side = sh.get("side")
    if side is not None and side != env.pass_:
        return False
    if side is None and env.pass_ != default_pass:
        return False
    vw = sh.get("view")
    if vw is not None:
        vw = vw if isinstance(vw, (list, tuple)) else [vw]
        if env.view not in vw:
            return False
    w = sh.get("when")
    if isinstance(w, dict) and "state" in w:
        want = w["state"]
        if (env.state or "default") not in (want if isinstance(want, (list, tuple)) else [want]):
            return False
    return True


def _finish(c, sh, env, closed=True):
    """Fill / outline / stroke the current path as the shape asks."""
    alpha = sh.get("alpha")
    a = scal(alpha, env) if alpha is not None else None
    if closed and ("fill" in sh or "ink" in sh) and "stroke" not in sh:
        col = paint(sh.get("fill"), env)
        k = scal(sh.get("ink", 0), env)
        fill_ink(c, col, env.lw * k if k else 0, a)
        return
    if "stroke" in sh:
        if closed and "fill" in sh:
            src(c, paint(sh["fill"], env), a); c.fill_preserve()
        col = paint(sh["stroke"], env) or INK
        if "width_u" in sh:
            w = num(sh["width_u"], env)
        else:
            w = env.lw * scal(sh.get("width", 1), env)
        if sh.get("cap") == "butt":
            c.set_line_cap(cairo.LINE_CAP_BUTT)
        elif sh.get("cap") == "round":
            c.set_line_cap(cairo.LINE_CAP_ROUND)
        src(c, col, a); c.set_line_width(w); c.stroke()
        return
    c.new_path()


def _path(c, sh, env):
    """Build the path of a closed primitive; -> True if it is one."""
    if "rect" in sh:
        x, y, w, h = (num(v, env) for v in sh["rect"][:4])
        c.rectangle(x, y, w, h)
    elif "rrect" in sh:
        x, y, w, h, r = (num(v, env) for v in sh["rrect"][:5])
        rrect_path(c, x, y, w, h, r)
    elif "circle" in sh:
        x, y, r = (num(v, env) for v in sh["circle"][:3])
        ell_path(c, x, y, r, r)
    elif "ellipse" in sh:
        e = sh["ellipse"]
        x, y, rx, ry = (num(v, env) for v in e[:4])
        ell_path(c, x, y, rx, ry, scal(e[4], env) if len(e) > 4 else 0.0)
    elif "poly" in sh:
        poly_path(c, [pt(p, env) for p in sh["poly"]])
    elif "capsule" in sh:
        a, b, ra, rb = sh["capsule"][:4]
        capsule_path(c, pt(a, env), pt(b, env), num(ra, env), num(rb, env))
    elif "path" in sh:
        for op in sh["path"]:
            k = str(op[0]).upper()
            if k == "M":
                c.move_to(num(op[1], env), num(op[2], env))
            elif k == "L":
                c.line_to(num(op[1], env), num(op[2], env))
            elif k == "C":
                v = [num(x, env) for x in op[1:7]]
                c.curve_to(*v)
            elif k == "Z":
                c.close_path()
            else:
                raise ValueError(f"unknown path op {op[0]!r}")
    else:
        return False
    return True


def _one(c, sh, env):
    if "group" in sh:
        c.save()
        if "translate" in sh:
            c.translate(*pt(sh["translate"], env))
        if "rotate" in sh:
            c.rotate(scal(sh["rotate"], env))
        if "scale" in sh:
            s = sh["scale"]
            s = s if isinstance(s, (list, tuple)) else [s, s]
            c.scale(scal(s[0], env), scal(s[1], env))
        if sh.get("mirror"):
            c.scale(-1, 1)
        if isinstance(sh.get("clip"), dict):
            _path(c, sh["clip"], env)
            c.clip()
        for s2 in sh["group"]:
            draw_one(c, s2, env, inherit=True)
        c.restore()
        return
    if "line" in sh:
        col = paint(sh.get("stroke", "ink"), env)
        w = num(sh["width_u"], env) if "width_u" in sh else env.lw * scal(sh.get("width", 1), env)
        a = scal(sh["alpha"], env) if "alpha" in sh else None
        cap = cairo.LINE_CAP_BUTT if sh.get("cap") == "butt" else cairo.LINE_CAP_ROUND
        flat.line(c, [pt(p, env) for p in sh["line"]], col, w, a, cap)
        return
    if "curve" in sh:
        p0, p1, p2 = (pt(p, env) for p in sh["curve"][:3])
        col = paint(sh.get("stroke", "ink"), env)
        w = num(sh["width_u"], env) if "width_u" in sh else env.lw * scal(sh.get("width", 1), env)
        flat.curve(c, p0, p1, p2, col, w, scal(sh["alpha"], env) if "alpha" in sh else None)
        return
    if "arc" in sh:
        x, y, r = (num(v, env) for v in sh["arc"][:3])
        a0, a1 = scal(sh["arc"][3], env), scal(sh["arc"][4], env)
        c.arc(x, y, r, a0, a1)
        if "stroke" not in sh and "fill" not in sh:
            sh = dict(sh, stroke="ink")
        _finish(c, sh, env, closed="fill" in sh)
        return
    if "band" in sh:
        _band(c, sh, env)
        return
    if "text" in sh:
        s = str(sh["text"])
        if s.startswith("slot:"):
            s = str(env.params.get(s[5:]) or "")
        if not s:
            return
        x, y, w, h = (num(v, env) for v in sh.get("box", [-1, -1, 2, 2])[:4])
        from . import pieces
        pieces.text(c, s[:60], x + w / 2, y + h / 2, w, h, paint(sh.get("fill", "ink"), env))
        return
    if _path(c, sh, env):
        _finish(c, sh, env)
        return
    raise ValueError("no primitive")


BAND_N = 32


def band_points(sh, env):
    """-> [(x, y, depth)] of a `band` shape: a half ellipse over the head in the head's own plane through the
    ears, turned by env.turn (x on screen = x cos(turn) + z sin(turn), as the head frame's ears and face)."""
    b = sh["band"]
    hw, y0, y1 = num(b[0], env), num(b[1], env), num(b[2], env)
    zb = -num(b[3], env) if len(b) > 3 else 0.0
    ct, st = math.cos(env.turn), math.sin(env.turn)
    out = []
    for i in range(BAND_N + 1):
        ph = math.pi * i / BAND_N
        xl, yl = -hw * math.cos(ph), y0 + (y1 - y0) * math.sin(ph)
        out.append((xl * ct + zb * st, yl, -xl * st + zb * ct))
    return out


def _band(c, sh, env):
    """Stroke the part of a band in this pass: from behind (view back) or face-on all of it in the near pass;
    turned, all of it in the far pass (behind the head: only what rises over the head's outline shows, and the
    stroke stays whole over the crown) and the near half (depth >= 0) again in the near pass."""
    pts = band_points(sh, env)
    if env.view == "back" or abs(math.sin(env.turn)) < 1e-3:
        seg = [(x, y) for x, y, _ in pts] if env.pass_ == "near" else []
    elif env.pass_ == "far":
        seg = [(x, y) for x, y, _ in pts]
    else:
        # the depth changes one way along the band (one crossing): split it where it meets the head's outline
        ext = []
        for (xa, ya, da), (xb, yb, db) in zip(pts, pts[1:]):
            ext.append((xa, ya, da))
            if (da < 0) != (db < 0):
                u = da / (da - db)
                ext.append((xa + (xb - xa) * u, ya + (yb - ya) * u, 0.0))
        ext.append(pts[-1])
        seg = [(x, y) for x, y, d in ext if d >= 0.0]
    if len(seg) < 2:
        return
    col = paint(sh.get("stroke", "ink"), env)
    w = num(sh["width_u"], env) if "width_u" in sh else env.lw * scal(sh.get("width", 1), env)
    flat.line(c, seg, col, w, scal(sh["alpha"], env) if "alpha" in sh else None, cairo.LINE_CAP_BUTT)


def draw_one(c, sh, env, inherit=False):
    """Draw one shape record (conditions checked). Bad records are skipped."""
    if not isinstance(sh, dict):
        return
    if not inherit and not _ok_cond(sh, env):
        return
    if inherit and not _ok_cond(dict(sh, side=env.pass_ if sh.get("side") is None else sh["side"]), env):
        return
    if sh.get("each") and env.ears:
        for s_, ex, dep, xs in env.ears:
            if (dep < -.3) != (env.pass_ == "far"):
                continue
            c.save(); c.translate(ex, 0.0)
            c.scale(max(.05, xs) * (-1 if s_ < 0 else 1), 1)
            try:
                _one(c, {k: v for k, v in sh.items() if k not in ("each", "side")}, env)
            except (ValueError, TypeError, KeyError, IndexError, ZeroDivisionError):
                pass
            c.restore()
        return
    try:
        _one(c, sh, env)
    except (ValueError, TypeError, KeyError, IndexError, ZeroDivisionError):
        c.new_path()


def draw(c, shapes, env):
    """Draw a shape list in the env's pass. Shapes without `side` belong to the near pass, except `each: true`
    shapes, which go to the pass of each ear."""
    for sh in shapes or ():
        if isinstance(sh, dict) and ((sh.get("each") and env.ears) or ("band" in sh and sh.get("side") is None)):
            draw_one(c, dict(sh, side=env.pass_), env)
        else:
            draw_one(c, sh, env)


def passes(shapes):
    """The passes a shape list draws in ({'near'}, {'far', 'near'} ...)."""
    out = set()
    for sh in shapes or ():
        if not isinstance(sh, dict):
            continue
        if sh.get("each") or ("band" in sh and sh.get("side") is None):
            out |= {"far", "near"}
        else:
            out.add(sh.get("side") or "near")
    return out


def check(shapes, vars_=("r",), where="draw.shapes"):
    """Static check of a shape list -> list of problems (unknown primitive, key, variable or colour)."""
    probs = []
    env = Env({v: 1.0 for v in vars_}, unit=vars_[0], roles={k: "888888" for k in ROLE_KEYS + (
        "wall", "floor", "trim", "wood", "metal", "main", "sky", "dark", "light", "foliage")})
    for i, sh in enumerate(shapes or ()):
        w = f"{where}[{i}]"
        if not isinstance(sh, dict):
            probs.append(f"{w}: not a mapping")
            continue
        prim = [k for k in PRIMS if k in sh]
        if len(prim) != 1:
            probs.append(f"{w}: needs exactly one of {', '.join(PRIMS)}")
            continue
        for k in sh:
            if k not in PRIMS and k not in STYLE_KEYS:
                probs.append(f"{w}: unknown key '{k}'")
        if prim[0] == "group":
            probs += check(sh["group"], vars_, w + ".group")
            continue
        for k in ("fill", "stroke"):
            if k in sh and not str(sh[k]).startswith("param:"):
                try:
                    paint(sh[k], env)
                except ValueError as ex:
                    probs.append(f"{w}: {ex}")
        surf = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
        cc = cairo.Context(surf)
        env.params = {}
        try:
            _one(cc, {k: v for k, v in sh.items() if k not in ("fill", "stroke") or not str(v).startswith("param:")},
                 env)
        except (ValueError, TypeError, KeyError, IndexError, ZeroDivisionError) as ex:
            msg = f"{w}: {ex or type(ex).__name__}"
            if msg not in probs:
                probs.append(msg)
    return probs
