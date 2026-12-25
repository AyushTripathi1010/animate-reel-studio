"""S5: shot sizes and camera angles as framing (format-2 episodes; docs/SKILL_GAP_ANALYSIS.md section 4).

A format-2 shot with `size:` or `angle:` is framed by a camera instead of fixed layout slots:

1. **Stage in the world.** The cast stands on the location's floor in one row (the wide layout row, or explicit
   `x` / `ground`), at real heights and with perspective-consistent scales: a character's scale is its distance from
   the camera. Nothing is fitted to the screen at this step.
2. **Frame with a camera.** A 2.5D multiplane camera is solved once per shot from the rest pose (three sample times,
   so gestures are included): every layer has a depth (the wall behind the cast, each character, the floor between
   them), and the camera can dolly (move closer: near layers grow faster than the wall), zoom (focal length), shift
   (pan the frame), change its height (angle) and roll (dutch). The solver picks the magnification and position that
   put the subject in the size's band and every visible face inside the platform safe box (docs/PLATFORM_SPECS.md),
   with room for the shot's camera move (inside the safe box at rest AND at the move's full reach). A wide keeps
   the whole cast: it pulls back until every face fits, it never leaves anyone out. In tighter sizes a neighbour is
   fully in (face in the safe box) or fully out (body, hands and held items off the frame, so no stray limb at the
   edge); anything in between is pushed off by a small pan or left out of the shot. Everyone left out is recorded
   in the telemetry with a reason (cam.absent / cam.cull), and direction_check.cast_visibility compares that with
   the episode's cast.
3. **Angles.** The camera height is a ratio of the subject's eye height: eye level 1.0, low 0.35 (below the knees),
   high 1.65 (above the head). Changing it moves every layer relative to the horizon by its depth: the cast rises
   over the wall in a low angle and sinks below it in a high angle, and the floor squashes or stretches towards the
   horizon, so feet stay on the floor. Low and high angles add a keystone (verticals converge upwards / downwards,
   a pixel warp of the finished frame), dutch rolls the camera 8-15 degrees about the subject, top is a plan view
   (engine/topview.py).

Shot sizes (calibrated for 9:16 and our big-head cartoon proportions, where the head is about 1/3.6 of the
standing height; face = head box including hair, as a share of the frame height H):

    wide       the place and the whole cast; every figure <= 45 % H
    full       head to feet in frame (crown and soles), face 10-25 % H
    medium     frame bottom between the hips and the knees, face 24-38 % H
    close-up   frame bottom between the chest and the hips, face 38-58 % H
    ecu        one feature (eyes, mouth, hand, held item) >= 40 % of the frame width
    insert     an object (held item or a location detail: clock, board, ...) >= 30 % of the frame, faces < 10 % H
    two-shot   two faces in frame and in the safe box, each 8-30 % H
    ots        over the shoulder: a back view of A in the foreground, cut by the frame edge, 18-42 % of the width;
               B's face 18-40 % H, looking at A
    pov        what a character sees: its owner is not drawn, the others look into the lens; mask phone, peephole,
               doorway, binoculars or keyhole
    split      two viewports, each with its own location, cast and camera (phone calls); faces turned inward

Format-2 shots with only `type:` keep the G1/G2 slot staging ("staged" framing); their size is the alias in
TYPE_ALIAS, used by the telemetry and the direction checker. Format 1 is not touched.
"""
import math
import random
import zlib

import cairo
import numpy as np

from . import W, H, rig, flat, bg2, stage2, camera, compat
from . import items as items_mod
from .anim import val, active
from . import telemetry as tel_mod

SIZES = ["wide", "full", "medium", "close-up", "ecu", "insert", "two-shot", "ots", "pov", "split"]
ANGLES = ["eye", "low", "high", "dutch", "top"]
PARTS = ["face", "eyes", "mouth", "hand", "item"]
POV_MASKS = ["phone", "peephole", "doorway", "binoculars", "keyhole", "none"]
SPLIT_LAYOUTS = ["rows", "cols"]
LENSES = ["dolly", "zoom"]

# old shot types -> sizes (docs/SKILL_GAP_ANALYSIS.md section 2, alias table)
TYPE_ALIAS = {
    "close-up": {"size": "close-up"},
    "reaction": {"size": "close-up", "beat": "reaction"},
    "two-shot": {"size": "two-shot"},
    "face-off": {"size": "two-shot", "layout": "face-off"},
    "phone-screen": {"size": "pov", "pov": "phone"},
    "doorway": {"size": "full", "piece": "doorway"},
    "group": {"size": "wide"},
    "wide": {"size": "wide"},
}
# size -> the old type a camera-framed shot reports for type-based defaults (background by type, shadows)
SIZE_TYPE = {"wide": "wide", "full": "wide", "medium": "two-shot", "close-up": "close-up", "ecu": "close-up",
             "insert": "close-up", "two-shot": "two-shot", "ots": "two-shot", "pov": "close-up", "split": "close-up"}

# size bands (shares of the frame or viewport): checked by direction_check.check_shot_sizes
BANDS = {
    "wide": {"fig_max": .45},
    "full": {"face": (.10, .25)},
    "medium": {"face": (.24, .38)},
    "close-up": {"face": (.38, .58)},
    "ecu": {"feature_w": .40},
    "insert": {"obj": .30, "face_max": .10},
    "two-shot": {"face": (.08, .30)},
    "ots": {"fg_w": (.18, .42), "face": (.18, .40)},
    "pov": {},
    "split": {"face_safe": .40},
}
BAND_SCALED = ("full", "medium", "two-shot")      # G15: face bands that scale with the head share (rig.face_band_k)


def face_band(sz, C=None, cu_k=1.0):
    """(lo, hi) face band of a size for a character (the full / medium / two-shot bands scale by
    rig.face_band_k: a realistic, smaller-headed figure keeps the same body framing). cu_k: a close-up's scale
    (measure()["cu_k"]: a realistic figure showing a held item keeps the cartoon close-up's body framing, so the
    item has room beside its small head; rig_record band_k_cu)."""
    lo, hi = BANDS[sz]["face"]
    if C is not None and sz in BAND_SCALED:
        k = rig.face_band_k(C)
        return lo * k, hi * k
    if sz == "close-up" and cu_k < 1.0:
        return lo * cu_k, hi * cu_k
    return lo, hi


# composition targets (inside the bands)
TARGET = {"close-up": .45, "medium-cut": .5, "ecu": {"eyes": .62, "mouth": .66, "hand": .55, "item": .55,
                                                     "face": .80},
          "insert": .52, "insert-page": 1.0, "ots": .30, "pov": .30, "two-shot-w": .80, "wide-fig": .40}

# camera height as a ratio of the subject's eye height, and the horizon bands (screen y as a share of H, from the
# top): eye level puts the horizon through the subject's eyes; low below 65 % H (or under the frame); high above
# 35 % H (or over the frame). Equivalently, measured up from the bottom edge: low < 35 %, high > 65 %.
ANGLE_HEIGHT = {"eye": 1.0, "dutch": 1.0, "low": .35, "high": 1.65}
HORIZON_EYE_TOL = .06
HORIZON_LOW_MIN = .65
HORIZON_HIGH_MAX = .35
DUTCH_RANGE = (8.0, 15.0)
DUTCH_DEFAULT = 11.0
KEYSTONE = .07
CULL_NEAR = .5                    # a layer nearer than half the subject distance is behind the lens / too big
FRAME_INSET = .02                 # medium: gesture hands stay this share of the width inside the frame edge
MEDIUM_HANDS_FACE = .255          # ... unless the face would drop below this share of H (band .24-.38)
MEDIUM_KNEE_MARGIN = 1.02         # ... or the knees would come within 2 % of the frame bottom
MEDIUM_KNEE_HELD = .008           # engine_rev 2: a medium pulled back for a held item keeps the knees this share of H
#                                   under the frame (measured through the camera, focus_shift)
WIDE_FIG_REACH = .44              # wide: tallest figure's screen bounds at the move's full reach (band <= .45)
INSERT_PAGE_ASPECT = .7           # G15: an insert item at least this wide for its height is framed as a page
INSERT_SCREEN_FILL = .96          # Stage 0d: a phone held screen-out in an insert fills this share of the safe box
INSERT_PAGE_FRAME_W = .98        # G15: a page insert's page (rollers included) spans this share of the frame width
INSERT_FACE_CLEAR = .02           # G15: a page insert keeps the reader's chin this share of H above the frame top
KEY_GESTURES = ("point-up", "abhaya", "explain")   # G15: teaching gestures whose raised hand is key action
BAND_MARGIN = .005                # the solver aims this far inside a size band (shares of H / W)
CLOSE_HELD_BAND = .008           # engine_rev 2: a close-up's held-item pull-back stops this far inside the band
CLOSE_HELD_PAD = .03             # a close-up keeps a held item this share of the face width inside the safe box
MEDIUM_HELD_PAD = .03            # engine_rev 2: ... and a medium (its pull-back for a held item)
SET_PULL = .9                     # Stage 0c: a set's edge pulls a medium / two-shot / close-up back at most this share
HELD_PULL = .88                   # G14: a wide / full pulls back at most to this share to keep held objects safe
ACTION_LEAN_U = (.3, .4, .5)      # sit / stand: where in the action the head dips lowest (extra framing samples)
CLIP_STEP = .1                    # Stage 0c: an action clip's span is measured every this many seconds ...
CLIP_SAMPLES = 24                 # ... at most this many times per clip use
REACH_STEPS = 6                   # bisection steps when a camera move is fitted to the size band (solve)
OTS_FG_W = .30                    # over the shoulder: the foreground's visible share of the width (band .18-.42)
OTS_FG_Y = .70                    # ... its head centre at this share of the height
OTS_MIN_HEIGHT = .8               # default `over`: a human at least this share of the subject's height
TWO_SHOT_HEADROOM = .45           # loose two-shot (full figures fit): share of the spare height above the heads
# camera move defaults (the skill's moves): zoom amount (share) or pan / shake amplitude (design units)
MOVE_DEFAULTS = {k: v["amount"] for k, v in camera.DEFAULTS.items() if "amount" in v}     # S13: engine/camera.py
WORLD = (-1e5, -1e5, 1e5, 1e5)
FAR_DEPTH = .3                    # S6: the view through a window is this share of the wall's depth (scrolls slower)
SAFE = stage2.SAFE
MARGIN = 6.0
SET_FACE_PAD = .06                # a thin set piece (fan) stays this share of the face's height clear of it
SET_PAD_MIN = 4.0                 # ... and at least this many design units (a figure piece: this gap)
SET_ACT_PAD = .03          # S10: extra side air around a figure for a floor piece (acting moves it between samples)
SET_CHEAT_STEP = 6.0              # cheat search step (wall design units)
SET_SLIVER = .5                   # a fan less than this share visible past the figures is a sliver: cheated / left out
LINE_FACE_MIN = .1                # a face at least this share of the frame height keeps strong set lines off its
LINE_PAD = .08                    # ... crown (from this share of the face's height above it
LINE_CROWN = .1                   # ... to this share below the top: a shelf the head sits on) and off its
LINE_CHIN = .3                    # ... mouth, jaw, chin and neck (from this share above the chin
LINE_NECK = .3                    # ... to this share below it: a cut through the neck); through the eyes is fine
LINE_SOLVE_PAD = .03              # the solver clears the band by this much more (the check's tolerance: acting)
LINE_CHEAT = .25                  # the set may be cheated up / down by at most this share of the frame height
LINE_RETRY_PAD = .07              # G14: the margin (share of the face height) a feet-visible tangent is cleared by
LINE_WIDE_PULLS = (.95, .9, .85)  # G14: a wide's looser frames tried when no camera height clears a tangent
LINE_HEIGHT_STEPS = (.96, 1.04, .92, 1.08, .88, 1.12, .84, 1.16)   # G14: camera height tries (x the eye height)
LINE_ZOOM_SIZES = ("close-up", "ecu", "medium", "ots")   # G14: sizes re-solved on a long lens when no cheat fits
LINE_FEET_MARGIN = .04            # ... only while every figure's feet are this share of the height below the frame
FRAME = (0.0, 0.0, float(W), float(H))
SPLIT_GAP = 8.0
SPLIT_ROW_Y = 516.0               # rows layout: the divider sits between the two halves of the safe box


# ------------------------------------------------------------------ shot spec
def angle_of(shot):
    a = shot.get("angle")
    if isinstance(a, dict):
        return str(a.get("type", "eye")), a
    return (str(a) if a else "eye"), {}


def is_camera(shot):
    """True when a format-2 shot is framed by the S5 camera (it has `size:` or `angle:`, or a `track` camera)."""
    return bool(shot.get("size") or shot.get("angle")) or is_track(shot)


def is_track(shot):
    """S6: the camera follows a walker (`camera: {move: track, who: id}`)."""
    cam = shot.get("camera")
    return (cam.get("move") if isinstance(cam, dict) else cam) == "track"


def track_who(shot, view=None):
    """The walker a track camera follows: camera.who, else the first walking cast member, else the speaker."""
    cam = shot.get("camera") if isinstance(shot.get("camera"), dict) else {}
    if cam.get("who"):
        return str(cam["who"])
    for e in (view or shot).get("cast") or []:
        if isinstance(e, dict) and e.get("walk") not in (None, False):
            return e.get("who")
    return shot.get("speaker")


def spec(shot):
    """-> {size, angle, framing: camera|staged, alias, roll (deg or None), keystone, lens} for any shot (format 1 and
    staged format-2 shots get their size from the old type through TYPE_ALIAS)."""
    size = shot.get("size")
    ang, aopt = angle_of(shot)
    alias = {}
    if not size:
        alias = TYPE_ALIAS.get(shot.get("type") or "close-up", {"size": "close-up"})
        size = alias["size"]
    if size == "medium" and isinstance(shot.get("action"), list) and clip_partner(shot):
        # a two-person clip (a push, a slap, a ruler: a hand landing on a partner an arm away; a hug) on the framed
        # character: a medium frames one figure, so the doer would hit empty air or the partner's face would be cut
        # by the frame edge. Framed as the pair's two-shot (the partner stays in)
        size = "two-shot"
    cam = shot.get("camera") if isinstance(shot.get("camera"), dict) else {}
    return {"size": size, "angle": ang, "framing": "camera" if is_camera(shot) else "staged", "alias": alias,
            "roll": aopt.get("roll", cam.get("roll")), "keystone": aopt.get("keystone"),
            "lens": cam.get("lens"), "height": aopt.get("height")}


def _focus_one(shot):
    """The one character a shot is framed on: its focus when that names one person, else its speaker, else its first
    cast member (as _focus picks)."""
    f = shot.get("focus")
    if isinstance(f, dict):
        f = f.get("who")
    if isinstance(f, list):
        f = f[0] if len(f) == 1 else None
    if isinstance(f, str):
        return f
    if shot.get("speaker"):
        return shot["speaker"]
    first = next((e for e in shot.get("cast") or [] if isinstance(e, dict) and e.get("who")), None)
    return first["who"] if first else None


def clip_partner(shot, who=None):
    """The partner of the shot's framed character in a two-person clip (clip syntax), when both are in the cast."""
    who = who or _focus_one(shot)
    if not who:
        return None
    try:
        from . import clips as clips_mod
        p = clips_mod.verb_partner(shot, who)
    except Exception:
        return None
    cast = {e.get("who") for e in shot.get("cast") or [] if isinstance(e, dict)}
    return p if p and who in cast and p in cast else None


def _focus(view, ids, speaker, size):
    """-> (who list, part, detail)."""
    f = view.get("focus")
    who, part, detail = [], None, None
    if isinstance(f, dict):
        if f.get("who"):
            who = [f["who"]] if isinstance(f["who"], str) else list(f["who"])
        part, detail = f.get("part"), f.get("detail")
    elif isinstance(f, list):
        who = [str(x) for x in f]
    elif isinstance(f, str):
        if f in ids:
            who = [f]
        elif f in PARTS:
            part = f
        else:
            detail = f
    who = [w for w in who if w in ids]
    if not who and detail is None:
        if speaker in ids:
            who = [speaker]
        elif ids:
            who = [ids[0]]
    if size == "two-shot" and len(who) < 2 and detail is None:
        rest = [i for i in ids if i not in who]
        who = (who + rest)[:2]
    return who, part, detail


def _explicit_pair(view):
    """True when the shot names both people of its focus (focus: [a, b] or {who: [a, b]})."""
    f = view.get("focus")
    if isinstance(f, dict):
        f = f.get("who")
    return isinstance(f, list) and len(f) >= 2


# ------------------------------------------------------------------ affine helpers (cairo.Matrix)
def M_(xx=1.0, yx=0.0, xy=0.0, yy=1.0, x0=0.0, y0=0.0):
    return cairo.Matrix(xx, yx, xy, yy, x0, y0)


def then(a, b):
    """a first, then b."""
    return a.multiply(b)


def box_through(m, box):
    return tel_mod.matrix_box(m, box)


def _union(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _inside(b, a, tol=.5):
    return b[0] >= a[0] - tol and b[1] >= a[1] - tol and b[2] <= a[2] + tol and b[3] <= a[3] + tol


def _outside(b, a):
    return b[2] <= a[0] or b[0] >= a[2] or b[3] <= a[1] or b[1] >= a[3]


def _isect(a, b):
    return (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))


def _meets(a, b):
    """Do boxes a and b overlap (more than touch)?"""
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


# ------------------------------------------------------------------ keystone (low / high angle)
def keystone_x(x, y, a, mode, w=W, h=H):
    """Forward keystone map of a point (design or output units, w x h frame): rows are scaled about the frame's
    centre line; low angle: the bottom of the frame widens (verticals converge upwards), high: the top widens."""
    s = _ks_scale(y / h, a, mode)
    return w / 2 + (x - w / 2) / s


def _ks_scale(u, a, mode):
    u = min(1.0, max(0.0, u))
    return 1 - a * (u if mode == "low" else 1 - u)


def keystone_box(b, a, mode, w=W, h=H):
    xs = [keystone_x(b[0], b[1], a, mode, w, h), keystone_x(b[2], b[1], a, mode, w, h),
          keystone_x(b[0], b[3], a, mode, w, h), keystone_x(b[2], b[3], a, mode, w, h)]
    return (min(xs), b[1], max(xs), b[3])


_KS_CACHE = {}


def _ks_index(h, w, a, mode):
    key = (h, w, round(a, 5), mode)
    hit = _KS_CACHE.get(key)
    if hit is None:
        u = (np.arange(h, dtype=np.float32) + .5) / h
        s = 1 - a * (u if mode == "low" else 1 - u)
        xs = w / 2 + (np.arange(w, dtype=np.float32)[None, :] + .5 - w / 2) * s[:, None] - .5
        x0 = np.clip(np.floor(xs), 0, w - 2).astype(np.int64)
        fx = np.clip(xs - x0, 0.0, 1.0)
        base = (np.arange(h, dtype=np.int64) * w)[:, None]
        idx = (base + x0).ravel()
        wt = (fx * 256).astype(np.uint16).ravel()[:, None]
        near = (base + np.clip(np.rint(xs), 0, w - 1).astype(np.int64)).ravel()
        hit = (idx, wt, near)
        if len(_KS_CACHE) > 8:
            _KS_CACHE.clear()
        _KS_CACHE[key] = hit
    return hit


def keystone_pixels(buf, a, mode):
    """In-place keystone warp of an (h, w, 4) uint8 frame (bilinear along rows; source never leaves the frame)."""
    h, w = buf.shape[:2]
    idx, wt, _ = _ks_index(h, w, a, mode)
    flat_ = np.ascontiguousarray(buf).reshape(h * w, 4)
    a0 = flat_[idx].astype(np.uint16)
    a1 = flat_[idx + 1].astype(np.uint16)
    out = ((a0 * (256 - wt) + a1 * wt) >> 8).astype(np.uint8)
    buf[...] = out.reshape(h, w, 4)


def keystone_labels(lab, a, mode):
    h, w = lab.shape
    _, _, near = _ks_index(h, w, a, mode)
    return lab.reshape(-1)[near].reshape(h, w)


# ------------------------------------------------------------------ the camera
class Cam:
    """A solved shot camera. Design-space layer -> screen (design units of the full frame) transforms:

        layer(lam, shift) : screen = O + m(lam) * (p + (0, shift) - A),   m(lam) = F / (1 - lam * dolly)
        floor             : x like the subject layer, y through the stand line and the subject's ground
        dyn(t)            : camera move (zoom/pan about Q), then roll about rc

    lam = depth (1 / distance) of the layer relative to the reference subject plane (slot scale 1.0); shift = the
    layer's move relative to the horizon when the camera height changes (angle)."""

    def __init__(self, **kw):
        self.__dict__.update(kw)

    def m(self, lam):
        return self.F / max(1e-3, 1 - lam * self.dolly)

    def layer(self, lam, shift=0.0):
        m = self.m(lam)
        return M_(m, 0, 0, m, self.O[0] - m * self.A[0], self.O[1] + m * (shift - self.A[1]))

    def floor_layer(self):
        """Floor: x follows the subject layer, y is the affine through the stand line (wall depth) and the subject's
        ground line (subject depth), so the floor meets the wall and lies under the subject's feet."""
        ms = self.m(self.lam_s)
        mw = self.m(self.lam_w)
        s, g, yh, Rh = self.stand, self.g_s, self.A[1], self.Rh
        if s is None:
            return self.layer(self.lam_w, self.shift_w)
        y1 = self.O[1] + mw * (s - yh) * Rh
        if abs(g - s) < 1.0:
            al = mw * Rh
        else:
            y2 = self.O[1] + ms * (g - yh) * Rh
            al = (y2 - y1) / (g - s)
        be = y1 - al * s + mw * getattr(self, "set_dy", 0.0)     # the set's vertical cheat (clear_lines)
        return M_(ms, 0, 0, al, self.O[0] - ms * self.A[0], be)

    def char_static(self, st):
        lam = st["k"] / stage2.K0
        g = st["root"][1] - st["eoff"][1]
        fg = self.fg.get(st["i"]) if self.fg else None
        if fg is not None:
            # over-the-shoulder foreground: placed on screen directly (nearer than the subject, cut by the edge)
            sx, sy, sg = fg
            x, y = st["root"][0] - st["eoff"][0], g
            return M_(sg, 0, 0, sg, sx - sg * x, sy - sg * y)
        return self.layer(lam, (g - self.A[1]) * (self.Rh - 1))

    def dyn(self, t, d, mvol=0.0, si=0):
        """Camera move (S13: engine/camera.py curves, applied about the zoom centre) then roll."""
        z, dx, dy, sx, sy = self.move_state(t, d, mvol, si)
        if self.punch:
            st, du, dr = self.punch
            z *= 1 + st * max(0.0, 1 - t / max(du, 1e-3)) + dr * t
        qx, qy = self.zoom_centre()
        mm = M_(z, 0, 0, z, qx * (1 - z) + dx + sx, qy * (1 - z) + dy + sy)
        if self.roll:
            c_, s_ = math.cos(self.roll), math.sin(self.roll)
            rx, ry = self.rc
            mm = then(mm, M_(c_, s_, -s_, c_, rx - c_ * rx + s_ * ry, ry - s_ * rx - c_ * ry))
        return mm, z

    def move_state(self, t, d, mvol=0.0, si=0):
        """-> (z, dx, dy, sx, sy) of the shot's move at t (engine/camera.state)."""
        return camera.state(self.move, t, d, getattr(self, "fps", 30), mvol, si)

    def zoom_centre(self):
        """The zoom's fixed point: Q (the solver's), or the subject's face for a snap zoom out (it starts tight on
        the face and opens up around it)."""
        qz = getattr(self, "Qz", None)
        return qz if qz is not None else self.Q

    def zoom_at(self, t, d):
        return self.dyn(t, d)[1]

    # ---- S6: a track camera follows a walker; every layer moves by its depth (parallax)
    def tracking(self):
        return getattr(self, "track", None)

    def truck(self, lam, dx):
        """Design-space pre-shift of a layer at depth lam while the camera trucks sideways to follow a walker that
        is dx (design units on its own layer) from its mark: a real camera move of dx / lam_t moves a layer at depth
        lam by dx * lam / lam_t on the reference view, so the walker stays put and nearer layers pass faster."""
        tr = self.tracking()
        if not tr or not dx:
            return M_()
        return M_(1, 0, 0, 1, -dx * lam / tr["lam"], 0)

    def floor_truck(self, dx):
        """The floor's pre-shift: a shear, because floor depth grows towards the camera. Exact at the stand line
        (the wall's depth) and at the walker's ground line (its feet keep their place on the floor)."""
        tr = self.tracking()
        if not tr or not dx:
            return M_()
        ms, mw, mt = self.m(self.lam_s), self.m(self.lam_w), self.m(tr["lam"])
        s_g = -dx * mt / ms
        if self.stand is None or abs(tr["g"] - self.stand) < 2.0:
            return M_(1, 0, 0, 1, s_g, 0)
        s_st = -dx * mw * self.lam_w / (tr["lam"] * ms)
        s1 = (s_g - s_st) / (tr["g"] - self.stand)
        return M_(1, 0, s1, 1, s_st - s1 * self.stand, 0)

    def depth_offset(self, lam, dx):
        """Extra design offset (wall-layer coordinates) for a set piece drawn inside the wall layer but at depth lam
        (the view through the window, the ceiling fan)."""
        tr = self.tracking()
        if not tr or not dx:
            return 0.0
        mw, ml = self.m(self.lam_w), self.m(lam)
        return -dx / tr["lam"] * (ml * lam - mw * self.lam_w) / mw

    def layer_depths(self):
        """Parallax depths of the set's pieces (lam): the view outside the window far behind the wall, the wall
        (board, clock, back row), the ceiling fan half way to the walker."""
        tr = self.tracking()
        lt = tr["lam"] if tr else self.lam_s
        return {"far": self.lam_w * FAR_DEPTH, "wall": self.lam_w, "fan": (self.lam_w + lt) / 2}


# ------------------------------------------------------------------ world staging and measuring
def _world_slot(stype, i, n):
    return stage2.slot_v2("wide", i, n)


def _stage(R, shot, view, t, d, m, bgname, bgp, style=None, cam=None):
    from . import shots as shots_mod
    from . import eyeline
    cast, _ = shots_mod.resolve_cast(shot, view, t, d, m, R["rigs"], style, slot_fn=_world_slot,
                                     slot_perm=eyeline.slot_perm(R, shot, view))
    return stage2.place_cast(cast, shot, view, R, t, d, bgname, bgp, allowed=WORLD,
                             walk_off=(lambda st: walk_off(cam, st)) if cam is not None else None)


CLOSE_FIT = .97                   # closeup_held_fits: the share of the safe box the face and the item may span
MEDIUM_FIT = .975                 # medium_held_fits: the share of the room a held item may use (the sway, a mood change)


def _held_pose_boxes(C, item, params, tight):
    """(face box, [key-action boxes of what the hands hold], knee y, close-up band scale) of this body holding this
    item at rest, by the current rules (engine_rev 2), in a medium (`tight` False: held up at the chest) or a
    close-up (shown). The band scale is measure()["cu_k"]: a realistic figure showing the item keeps the cartoon
    close-up's body framing (rig band_k_cu)."""
    prev = compat._CUR[0]
    compat._CUR[0] = compat.CURRENT
    try:
        two = items_mod.is_two_hand(item)
        if tight:
            gesture = None if two else "hold"
        else:
            gesture = None if two else ("hold-up" if rig.hold_up_ok(item, params) else "hold")
        if not two and items_mod.carry_side(item) and not items_mod.lifted(item, params):
            gesture = "none"
        pose = rig.make_pose(C, item=item, gesture=gesture, carry_up=not tight, tight=tight,
                             item_params={item: dict(params)} if params else None)
        J = rig.solve(C, pose)
        a = rig.anchors(C, J, pose)
    finally:
        compat._CUR[0] = prev
    keys = a.get("held_key") or {}
    bk = rig.face_band_k(C)
    cu_k = bk if bk < 1.0 and (pose.get("shown") or pose.get("raised_tight")) else 1.0
    return a["face"], [keys.get(i, b) for i, (_, b) in enumerate(a["held"])], \
        (J["knee"]["R"][1] + J["knee"]["L"][1]) / 2, cu_k


def closeup_held_fits(C, item, params=None):
    """True: a close-up has room for this body's held item with its face inside the safe box, the face at the
    close-up band's lower edge (the most a close-up pulls back for a held item): the item shown beside the chin
    fits, a broom, a tray or a suitcase held below the frame does not (engine/schema.py warns: use medium / full)."""
    if C.get("kind") != "human" or not item:
        return True
    if items_mod.hangs(item, params):
        return False
    fb, hbs, _k, cu_k = _held_pose_boxes(C, item, params, True)
    if not hbs:
        return True
    U = fb
    for b in hbs:
        U = _union(U, b)
    S = _safe_region((0.0, 0.0, float(W), float(H)))
    mag = (face_band("close-up", C, cu_k)[0] + CLOSE_HELD_BAND) * H / max(1.0, fb[3] - fb[1])
    return (U[3] - U[1]) * mag <= (S[3] - S[1]) * CLOSE_FIT and (U[2] - U[0]) * mag <= (S[2] - S[0]) * CLOSE_FIT


def medium_held_fits(C, item, params=None):
    """True: a medium (frame bottom between the hips and the knees) has room for this body's held item under its
    face inside the safe box (engine_rev 2: the knees measured where the camera puts them, focus_shift). With the
    face top at the safe box's top, the item's lowest key point at its bottom and the knees MEDIUM_KNEE_HELD under
    the frame, the item's reach under the face top must be at most (safe height) / (frame to safe bottom) times the
    knees' reach under it. False for a hanging item (a suitcase: its grip end is at the hip) and for a short body's
    big head over a tall item (a kid's tiffin, a newspaper): engine/schema.py warns (use full or close-up)."""
    if C.get("kind") != "human" or not item:
        return True
    if items_mod.hangs(item, params):
        return False
    fb, hbs, K, _cu = _held_pose_boxes(C, item, params, False)
    if not hbs:
        return True
    F, B = fb[1], max(b[3] for b in hbs)
    S = _safe_region((0.0, 0.0, float(W), float(H)))
    room = (S[3] - S[1]) / (H * (1 + MEDIUM_KNEE_HELD) - S[3])
    if B - F > MEDIUM_FIT * room * max(1e-6, K - B):
        return False
    # ... and across: at the least a medium may magnify (the knees under the frame with the face at the safe box's
    # top, or the band's lower edge) the face and the item fit the safe box's width (a barbell held across)
    mag = max((H * (1 + MEDIUM_KNEE_HELD) - S[1]) / max(1.0, K - F),
              (face_band("medium", C)[0] + BAND_MARGIN) * H / max(1.0, fb[3] - fb[1]))
    U = fb
    for b in hbs:
        U = _union(U, b)
    return (U[2] - U[0]) * mag <= (S[2] - S[0]) * MEDIUM_FIT


def walk_off(cam, st):
    """S6 `walk: {from: off-left}`: design x on the character's layer just past the frame's left and right edges
    (the camera at rest), plus half the figure and a margin, so the walker starts (or ends) fully off screen."""
    from . import walk as walk_mod
    if getattr(cam, "view", "front") == "top":
        return stage2._walk_off_default(st)
    lam = st["k"] / stage2.K0
    g = st["root"][1] - st["eoff"][1]
    Mc = then(cam.layer(lam, (g - cam.A[1]) * (cam.Rh - 1)), rest_dyn(cam))
    inv = cairo.Matrix(*Mc)
    inv.invert()
    vx, vy, vw, vh = cam.vp
    y = vy + vh * .5
    xl = inv.transform_point(vx, y)[0]
    xr = inv.transform_point(vx + vw, y)[0]
    xl, xr = min(xl, xr), max(xl, xr)
    half = rig.figure_height(st["C"]) * walk_mod.OFF_HALF * st["k"]
    pad = walk_mod.OFF_MARGIN / max(.2, math.hypot(Mc.xx, Mc.yx))
    return (xl - half - pad, xr + half + pad)


def measure(st):
    """Rest-pose boxes of a placed character, design space, without enter/exit offsets: face, eyes, mouth, hands
    (key-action hand first), held items, body, crown, ground, chest/pelvis/knee y, head centre."""
    a = stage2.anchors_for(st)
    ox, oy = st["eoff"]

    def mv(b):
        return (b[0] - ox, b[1] - oy, b[2] - ox, b[3] - oy)
    C, k = st["C"], st["k"]
    r = a["rig"]
    hx_, hy_ = r["head"][0] - ox, r["head"][1] - oy
    fa = a["face"]
    out = {"face_min": (fa[2] - fa[0], fa[3] - fa[1]), "face": mv(a["face"]), "body": mv(a["body"]), "hands": [mv(h) for h in a["hands"]],
           "held": [mv((a.get("held_key") or {}).get(i, b)) for i, (_, b) in enumerate(a["held"])], "crown": r["crown"] - oy, "ground": st["root"][1] - oy,
           "page_text": mv(a["page_text"]) if a.get("page_text") else None,
           "phone_screen": mv(a["phone_screen"]) if a.get("phone_screen") else None,
           "head": (hx_, hy_), "k": k, "lam": k / stage2.K0, "who": st["who"], "i": st["i"], "C": C,
           "root_x": st["root"][0] - ox, "cu_k": float(r.get("band_k_cu") or 1.0) if compat.modern() else 1.0}
    rx, ry = C.get("head_rx", 70) * k, C.get("head_ry", 78) * k
    s = C.get("hs", 1.0) * k
    if C["kind"] == "human":
        ew = .4 * rx + 15 * s
        out["eyes"] = (hx_ - ew, hy_ - 20 * s, hx_ + ew, hy_ + 18 * s)
        out["mouth"] = (hx_ - 30 * s, hy_ + 30 * s, hx_ + 30 * s, hy_ + 60 * s)
        j = r["joints"]
        out["chest"] = j["chest"][0][1] - oy
        out["pelvis"] = j["pelvis"][0][1] - oy
        out["knee"] = (j["knee"][0][1] + j["knee"][1][1]) / 2 - oy
        if C.get("detail") == "high" and j.get("elbow"):
            # G15: a realistic figure's arms are body language a medium keeps whole: its elbows stay in the frame
            # with the gesture hands (an arm leaving the frame and re-entering at the hand reads as a broken arm)
            ew = C["upper_w"] * k * .7
            out["arm_boxes"] = [(e[0] - ox - ew, e[1] - oy - ew, e[0] - ox + ew, e[1] - oy + ew) for e in j["elbow"]]
    else:
        fb = out["face"]
        cy = (fb[1] + fb[3]) / 2
        out["eyes"] = (fb[0] + (fb[2] - fb[0]) * .15, fb[1] + (fb[3] - fb[1]) * .25,
                       fb[2] - (fb[2] - fb[0]) * .15, cy + (fb[3] - fb[1]) * .1)
        out["mouth"] = (fb[0] + (fb[2] - fb[0]) * .25, cy, fb[2] - (fb[2] - fb[0]) * .25, fb[3])
        bb = out["body"]
        out["chest"] = fb[3] + (bb[3] - fb[3]) * .2
        out["pelvis"] = fb[3] + (bb[3] - fb[3]) * .55
        out["knee"] = fb[3] + (bb[3] - fb[3]) * .8
    # the key-action hand: a gesture hand (not relaxed) or the one holding something
    pose, _ = stage2.posed(st)
    kinds = pose.get("hand_kind") or {}
    key = [i for i, s_ in enumerate("RL") if kinds.get(s_, "relax") != "relax" or s_ in (pose.get("held") or {})]
    out["key_hands"] = [out["hands"][i] for i in key] if key and out["hands"] else []
    # gesture hands a medium keeps in the frame: key hands except a point (it may aim off screen at someone)
    gk = [i for i in key if kinds.get("RL"[i], "relax") != "point"]
    out["gesture_hands"] = [out["hands"][i] for i in gk] if gk and out["hands"] else []
    # S8/S9: a hand in contact (a handshake's clasp, a hand-off grip) is THE hand an insert / ECU of the hands frames
    live = set()
    for s_ in st.get("_contact") or ():
        if st["who"] in s_["who"] and ((s_["kind"] == "handshake" and s_.get("clasp")) or
                                       (s_["kind"] == "give" and len(s_.get("holders", ())) == 2)):
            live.add(s_["hands"][st["who"]])
    ct = [i for i, s_ in enumerate("RL") if s_ in live]
    out["contact_hands"] = [out["hands"][i] for i in ct] if ct and out["hands"] else []
    out["contact_with"] = sorted({w for s_ in st.get("_contact") or () if s_["kind"] in ("give", "handshake", "hug")
                                  and st["who"] in s_["who"] for w in s_["who"]} - {st["who"]})
    # hands holding something: the prop is key action (a two-shot keeps them in the safe box, gestures in the frame)
    hk = [i for i, s_ in enumerate("RL") if s_ in (pose.get("held") or {})]
    out["held_hands"] = [out["hands"][i] for i in hk] if hk and out["hands"] else []
    # G15: the raised hand of a realistic figure's teaching gesture (KEY_GESTURES) is key action: a medium keeps
    # it in the safe box (direction_check.check_arms_in_frame), not only in the frame
    out["key_raised"] = []
    if C.get("detail") == "high" and st.get("gesture") in KEY_GESTURES and out["gesture_hands"]:
        out["key_raised"] = [min(out["gesture_hands"], key=lambda b: b[1])]
    return out


def as_back(st):
    """The over-the-shoulder foreground pose of a placed character (in place): seen from behind, arms relaxed,
    nothing in the hands."""
    st["back"] = True
    st["gesture"], st["gesture_given"], st["mood"] = "none", True, "idle"
    st.pop("held_item", None); st.pop("reach", None); st.pop("_posed", None)
    pose, _ = stage2.posed(st)
    pose["back"] = True
    return st


def back_box(st):
    """Silhouette box (face and body, rest design space like measure) of the character drawn from behind."""
    b = dict(st)
    b.pop("_posed", None)
    a = stage2.anchors_for(as_back(b))
    ox, oy = st["eoff"]
    u = _union(a["face"], a["body"])
    return (u[0] - ox, u[1] - oy, u[2] - ox, u[3] - oy)


def _merge(a, b):
    """Union of two measures of the same character (sample times)."""
    out = dict(a)
    for k_ in ("face", "body", "eyes", "mouth"):
        out[k_] = _union(a[k_], b[k_])
    # the smallest sampled face (w, h): the size band's lower edge must hold on every frame, the union box only
    # bounds the face from above
    out["face_min"] = (min(a["face_min"][0], b["face_min"][0]), min(a["face_min"][1], b["face_min"][1]))
    out["hands"] = [_union(x, y) for x, y in zip(a["hands"], b["hands"])] if a["hands"] and b["hands"] else a["hands"]
    kh = a["key_hands"] + b["key_hands"]
    u = None
    for h in kh:
        u = _union(u, h)
    out["key_hands"] = [u] if u else []
    u = None
    for h in a.get("contact_hands", []) + b.get("contact_hands", []):
        u = _union(u, h)
    out["contact_hands"] = [u] if u else []
    out["contact_with"] = sorted(set(a.get("contact_with", [])) | set(b.get("contact_with", [])))
    u = None
    for h in a.get("held_hands", []) + b.get("held_hands", []):
        u = _union(u, h)
    out["held_hands"] = [u] if u else []
    if a.get("back_box") and b.get("back_box"):
        out["back_box"] = _union(a["back_box"], b["back_box"])
    hs = a["gesture_hands"] + b["gesture_hands"]
    out["gesture_hands"] = []
    # gesture hands: one union per side of the head, so two raised hands stay two boxes
    for side in (-1, 1):
        u = None
        for h in hs:
            if (1 if (h[0] + h[2]) / 2 >= a["head"][0] else -1) == side:
                u = _union(u, h)
        if u:
            out["gesture_hands"].append(u)
    hb = None
    for h in a["held"] + b["held"]:
        hb = _union(hb, h)
    out["held"] = [hb] if hb else []
    if a.get("page_text") or b.get("page_text"):
        out["page_text"] = _union(a.get("page_text"), b.get("page_text"))
    if a.get("phone_screen") or b.get("phone_screen"):
        out["phone_screen"] = _union(a.get("phone_screen"), b.get("phone_screen"))
    out["crown"] = min(a["crown"], b["crown"])
    return out


def _shift_box(b, dy):
    return None if b is None else (b[0], b[1] + dy, b[2], b[3] + dy)


# ------------------------------------------------------------------ solving
def _safe_region(vp, mask=None):
    S = _isect(SAFE, (vp[0], vp[1], vp[0] + vp[2], vp[1] + vp[3]))
    if mask == "peephole":
        cx, cy, r = MASKS_GEOM["peephole"]
        S = _isect(S, (cx - r * .72, cy - r * .72, cx + r * .72, cy + r * .72))
    elif mask == "binoculars":
        S = _isect(S, (150, 400, 570, 760))
    elif mask == "keyhole":
        S = _isect(S, (220, 330, 500, 760))
    elif mask == "doorway":
        S = _isect(S, (100, S[1], 620, S[3]))
    return (S[0] + MARGIN, S[1] + MARGIN, S[2] - MARGIN, S[3] - MARGIN)


def _shrink(S, Q, z, dx, dy):
    qx, qy = Q
    return (qx + (S[0] - qx) / z + dx, qy + (S[1] - qy) / z + dy, qx + (S[2] - qx) / z - dx, qy + (S[3] - qy) / z - dy)


def move_region(S, Q, z, dx, dy):
    """Where a box must sit at rest (zoom 1, no pan) so it stays inside S through the whole camera move: inside S
    at zoom 1 and inside S at the move's full reach (zoom z about Q, pan +-dx/dy). The zoom is linear in time about
    a fixed point, so the two ends bound every frame in between. (Q may lie outside S, for example a wide zooms
    about the cast's feet: shrinking alone would then let a face sit below the safe box at zoom 1.)"""
    return _isect(S, _shrink(S, Q, z, dx, dy))


def rest_dyn(cam):
    """The shot's camera at rest: no zoom or pan, only the roll (about rc). Framing constraints are set here and
    widened by the move's reach (move_region)."""
    if not cam.roll:
        return M_()
    c_, s_ = math.cos(cam.roll), math.sin(cam.roll)
    rx, ry = cam.rc
    return M_(c_, s_, -s_, c_, rx - c_ * rx + s_ * ry, ry - s_ * rx - c_ * ry)


def _move_states(cam, zr, pdx, pdy):
    """The extreme camera states of the move (rest-relative): [(z, dx, dy)]."""
    out = []
    for z in ({1.0, zr} if abs(zr - 1) > 1e-9 else {1.0}):
        for dx in ({-pdx, 0.0, pdx} if pdx else {0.0}):
            for dy in ({-pdy, 0.0, pdy} if pdy else {0.0}):
                out.append((z, dx, dy))
    return out


def _at_state(cam, b, z, dx, dy):
    qx, qy = cam.Q
    return (qx + (b[0] - qx) * z + dx, qy + (b[1] - qy) * z + dy, qx + (b[2] - qx) * z + dx, qy + (b[3] - qy) * z + dy)


def _move_spec(shot):
    """The shot's camera move as an engine/camera.py spec (every default filled)."""
    return camera.parse(shot.get("camera", "static"))


def move_amount(mv, amount):
    """The move's amount, or its default (MOVE_DEFAULTS); None for a move without one (static)."""
    if amount is not None:
        return float(amount)
    return MOVE_DEFAULTS.get(mv)


def _move_reach(move):
    return camera.reach(move)


def _scaled_move(move, reach):
    """The move with its amount scaled by reach (0..1): the size band's share of the asked move (solve)."""
    return camera.scaled(move, reach)


AIM_SKIP = ("wide", "full", "pov", "ecu", "insert")   # S3: a wide frames the room, a full the whole figure (its
#   eyes sit near the top fifth of a 9:16 frame by nature), a POV its mask, an ECU / insert its detail: their pushes
#   keep the solver's centre and rest frame (no eye line rule, no pull-back)
AIM_BLEND = (1.0, .75, .5, .25)
SEG_SAMPLE = .1                 # B1: a cut planner's piece is framed on its poses this often (s)
AIM_EYE_MARGIN = .01            # S3: the aim lands the eye line this far inside EYE_BAND (a head bob stays in)
AIM_PULL_STEP, AIM_PULL_MIN = .03, .85     # S3: the rest frame pulls back in these steps until the aim fits
#   (at most 15 % wider, and only while the size band holds: a written close-up stays a close-up)
AIM_REACH = (.8, .6, .4)        # S3: ... then (still short, at the size band's floor) the move is shortened


def _aim_centre(cam, foc, sz, zr, pdx, pdy, sub_boxes, S):
    """S3 (IMPROVEMENTS.md, craft_version 2): the zoom centre of a push (push-in, slow-push, slow-zoom, punch-in;
    a pull-out starts there) aimed at the focus face instead of the solver's subject anchor Q. The x centre is the
    focus faces' (a two-shot: both); the eye line is the subject's (focus[0]) and is aimed to end the move inside
    camera.EYE_BAND (30-40 % from the top) less AIM_EYE_MARGIN: resting inside, it stays put; resting outside, it
    moves towards the band. The centre stays inside the frame (a zoom in about an inside point never brings in what
    the rest frame does not show), and it is blended back towards Q (75, 50, 25 %, then Q itself) when it would
    leave a subject box less room inside the safe box than Q leaves it: the safe box wins over the eye line here.
    cam.aim_eye records the planned end-of-move eye line (share of the frame height) of the centre used; when it
    misses the band (a close-up's face top rests at the safe box's top, so the eyes cannot rise), _solve widens the
    rest frame and then shortens the move until it lands (aim_miss). Worked out on screen (after the roll): a zoom
    about q before the roll is the zoom about roll(q) after it, so the returned centre is taken back through the
    roll (Q is the roll's centre).
    -> (qx, qy) before the roll, or None (keep Q)."""
    if abs(zr - 1) < 1e-6:
        return None
    rolled = rest_dyn(cam)
    fs = foc if sz == "two-shot" else foc[:1]
    U = None
    ey = None
    for f in fs:
        M = then(cam.layer(f["lam"]), rolled)
        fb = box_through(M, f["face"])
        U = _union(U, fb)
        if ey is None:                  # the eye line is the subject's (a two-shot's partner may stand taller)
            if f.get("eyes"):
                eb = box_through(M, f["eyes"])
                ey = (eb[1] + eb[3]) / 2
            else:
                ey = fb[1] + .45 * (fb[3] - fb[1])
    vx, vy, vw, vh = cam.vp
    lo, hi = vy + (camera.EYE_BAND[0] + AIM_EYE_MARGIN) * vh, vy + (camera.EYE_BAND[1] - AIM_EYE_MARGIN) * vh
    yt = min(max(ey, lo), hi)
    qx = min(max((U[0] + U[2]) / 2, vx), vx + vw)
    qy = min(max((yt - ey * zr) / (1 - zr), vy), vy + vh)

    def worst(q):
        out = 0.0
        for b, lm in sub_boxes:
            a = move_region(S, q, zr, pdx, pdy)
            sb_ = box_through(then(cam.layer(lm), rolled), b)
            if cam.keystone:
                sb_ = keystone_box(sb_, cam.keystone[0], cam.keystone[1])
            out = max(out, a[0] - sb_[0], a[1] - sb_[1], sb_[2] - a[2], sb_[3] - a[3])
        return out
    base = worst(cam.Q) + .5

    def eye_end(q):
        cam.aim_eye = (q[1] + zr * (ey - q[1]) - vy) / vh
    for w in AIM_BLEND:
        q = (cam.Q[0] + w * (qx - cam.Q[0]), cam.Q[1] + w * (qy - cam.Q[1]))
        if worst(q) <= base:
            eye_end(q)
            if not cam.roll:
                return q
            inv = cairo.Matrix(*rolled)
            inv.invert()
            return inv.transform_point(*q)
    eye_end(cam.Q)
    return None


def aim_miss(cam):
    """S3: how far (share of the frame height) the planned end-of-move eye line of an aimed move lies outside the
    aim band (EYE_BAND less AIM_EYE_MARGIN); 0.0 inside it or without an aim."""
    e = getattr(cam, "aim_eye", None)
    if e is None:
        return 0.0
    return max(0.0, camera.EYE_BAND[0] + AIM_EYE_MARGIN - e, e - (camera.EYE_BAND[1] - AIM_EYE_MARGIN))


def _subject_box(sz, meas, part, detail_box):
    """The box the size frames (design, shifted): -> (box, kind)."""
    if detail_box is not None:
        return detail_box, "detail"
    f = meas[0]
    if sz == "ecu":
        p = part or "eyes"
        if p == "eyes":
            return f["eyes"], "eyes"
        if p == "mouth":
            return f["mouth"], "mouth"
        if p == "item" and f["held"]:
            return f["held"][0], "item"
        if p in ("hand", "item"):
            return (f.get("contact_hands") or f["key_hands"] or f["hands"] or [f["face"]])[0], "hand"
        return f["face"], "face"
    if sz == "insert":
        p = part or ("item" if f["held"] else "hand")
        if p == "item" and f["held"]:
            return f["held"][0], "item"
        if p in ("eyes", "mouth"):
            return f[p], p
        return (f.get("contact_hands") or f["key_hands"] or f["hands"] or [f["face"]])[0], "hand"
    return f["face"], "face"


def solve(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask=None, owner=None):
    """Solve the shot camera from rest measures. cast_rest: {cast index: measure}. -> Cam.

    The size band holds through the camera move. The solver keeps every face in the safe box first; when a move's
    reach (a pan's travel, a zoom's growth) would then push the subject out of its size band (a pan on a wide
    face's close-up leaves too little width; a push-in on a medium grows the face past 38 % H), the move is fitted:
    its amount is scaled down (bisection) to the largest share that keeps the band, as a camera operator would
    shorten the move on a tight shot. cam.move_fit records the asked and the used amount (telemetry and the direction
    report show it). A band missed even without the move is not the move's doing: the asked move is kept."""
    cam = _solve_height(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask, owner, 1.0)
    if cam.band_ok is not False or not cam.has_reach:
        return cam
    still = _solve_height(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask, owner, 0.0)
    if not still.band_ok:
        return cam
    lo, hi, best = 0.0, 1.0, still
    for _ in range(REACH_STEPS):
        mid = (lo + hi) / 2
        c_ = _solve_height(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask, owner, mid)
        if c_.band_ok:
            lo, best = mid, c_
        else:
            hi = mid
    return best


def _solve_height(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask, owner, reach):
    """One solve at a move reach (share of the asked move). Low and high angles start at ANGLE_HEIGHT x the
    subject's eye height; when the horizon then misses its band (a wide-ish low shot: the subject is small, so the
    horizon stays near the eyes), the camera goes lower / higher until it is in, as a camera operator would (an
    explicit `angle: {height: ...}` is kept)."""
    cam = _solve(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask, owner, reach=reach)
    ang = sp["angle"]
    if ang == "eye" and sp.get("height") is None and getattr(cam, "line_hit", False):
        # G14: feet in the frame pin the set (no cheat), but a wall line runs along a face's crown or chin: raise or
        # lower the camera a little (the wall and the cast sit at different depths, so their lines part), staying
        # within the eye-level rule (horizon within HORIZON_EYE_TOL of the eyes). Not for dutch: its rolled horizon
        # is measured through the eye line on screen, which a height change moves off
        for k_ in LINE_HEIGHT_STEPS:
            alt = _solve(R, shot, view, d, vp, bgname, bgp, cast_rest, dict(sp, height=cam.Rh * k_), mask, owner,
                         reach=reach)
            if not alt.line_hit and alt.band_ok is not False and _eye_level_ok(alt, vp):
                return alt
        if sp["size"] == "wide":
            for wp in LINE_WIDE_PULLS:
                for k_ in (1.0,) + LINE_HEIGHT_STEPS[:2]:
                    alt = _solve(R, shot, view, d, vp, bgname, bgp, cast_rest, dict(sp, height=cam.Rh * k_), mask,
                                 owner, wide_pull=wp, reach=reach)
                    if not alt.line_hit and alt.band_ok is not False and _eye_level_ok(alt, vp):
                        return alt
        return cam
    if ang not in ("low", "high") or sp.get("height") is not None or cam.horizon is None:
        return cam
    vy, vh = vp[1], vp[3]
    Rh = cam.Rh
    for _ in range(8):
        # the worst frame of the move: a low angle's highest horizon, a high angle's lowest
        span = cam.horizon_span or (cam.horizon, cam.horizon)
        frac = ((span[0] if ang == "low" else span[1]) - vy) / vh
        if (ang == "low" and frac >= HORIZON_LOW_MIN + .02) or (ang == "high" and frac <= HORIZON_HIGH_MAX - .02):
            break
        Rh = max(.04, Rh * .6) if ang == "low" else min(6.0, Rh + .5)
        cam = _solve(R, shot, view, d, vp, bgname, bgp, cast_rest, dict(sp, height=Rh), mask, owner, reach=reach)
        if cam.horizon is None:
            break
    return cam


def _eye_level_ok(cam, vp):
    """The eye-level rule on a solved camera (as engine/direction_check.py angle_metrics measures it): a wide keeps
    the camera within 5 % of adult eye height, an ECU / insert within 0.3-2x; other sizes keep the horizon within
    HORIZON_EYE_TOL (less a margin) of the focus figure's eye line on screen (cam.eye_y, set by _solve)."""
    if cam.size == "wide":
        return abs(cam.Rh - 1.0) <= .045
    if cam.size in ("ecu", "insert"):
        return .3 <= cam.Rh <= 2.0
    if cam.horizon is None or getattr(cam, "eye_y", None) is None:
        return False
    return abs(cam.horizon - cam.eye_y) <= (HORIZON_EYE_TOL - .015) * vp[3]


def _solve(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask=None, owner=None, wide_pull=1.0, reach=1.0):
    """One solve. S3 (an aimed move: craft_version 2 only): when the aim cannot land the subject's eye line in the
    band at the end of the move (aim_miss), the rest frame is pulled back (AIM_PULL_STEP, down to AIM_PULL_MIN,
    while the size band holds) and then, still short, the move is shortened (AIM_REACH, recorded as a move fit like
    the band's own); the first solve in the band wins, otherwise the one nearest to it."""
    cam = _solve_one(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask, owner, wide_pull, reach, 1.0)
    miss = aim_miss(cam)
    if miss <= 1e-4:
        return cam
    best, pull, ok_pull = (miss, cam), 1.0, 1.0
    while pull - AIM_PULL_STEP >= AIM_PULL_MIN - 1e-9:
        pull = round(pull - AIM_PULL_STEP, 4)
        alt = _solve_one(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask, owner, wide_pull, reach, pull)
        if alt.band_ok is False and cam.band_ok is not False:
            break
        ok_pull, m = pull, aim_miss(alt)
        if m <= 1e-4:
            return alt
        if m < best[0] - 1e-4:
            best = (m, alt)
    if cam.has_reach:
        for k in AIM_REACH:
            alt = _solve_one(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask, owner, wide_pull, reach * k,
                             ok_pull)
            if alt.band_ok is False and cam.band_ok is not False:
                continue
            m = aim_miss(alt)
            if m <= 1e-4:
                return alt
            if m < best[0] - 1e-4:
                best = (m, alt)
    return best[1]


def _solve_one(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask, owner, wide_pull, reach, aim_pull):
    """One solve at a move reach; aim_pull (S3, see _solve) scales the size's magnification down."""
    preset = R["preset"]
    sz, ang = sp["size"], sp["angle"]
    stand = stage2.stand_line(bgname, bgp)
    yh = bg2.horizon(bgname, stand)
    ids = []
    for i in sorted(cast_rest):
        if cast_rest[i]["who"] not in ids:
            ids.append(cast_rest[i]["who"])
    by_who = {}
    for i in sorted(cast_rest):
        by_who.setdefault(cast_rest[i]["who"], cast_rest[i])
    who, part, detail = _focus(view, [w for w in ids if w != owner], shot.get("speaker") if shot.get("speaker") != owner
                               else None, sz)
    vp_ = None
    if sz == "two-shot" and who and not _explicit_pair(view) and isinstance(shot.get("action"), list):
        # a two-person clip's partner is the pair (a push, a slap: the other person is where the hand lands)
        try:
            from . import clips as clips_mod
            vp_ = clips_mod.verb_partner(shot, who[0])
        except Exception:
            vp_ = None
        if vp_ in ids and vp_ != owner and vp_ != who[0]:
            who = [who[0], vp_]
        else:
            vp_ = None
    if sz == "two-shot" and len(who) == 2 and not _explicit_pair(view) and vp_ is None:
        # the default partner is the speaker's nearest neighbour in the same row (not the first cast entry, who may
        # stand at the far end: the pair would not fit the 9:16 width at a two-shot's face size; and not someone in
        # a back row, who would read as a small background figure next to the speaker)
        # a back-row speaker is not paired with the person standing in front of it (its face would be covered)
        a_ = by_who[who[0]]
        others = [w for w in ids if w != who[0] and w != owner]

        def covers(w):
            b, fa = by_who[w], a_["face"]
            ov = min(b["face"][2], fa[2]) - max(b["face"][0], fa[0])
            return b["lam"] > a_["lam"] * 1.15 and ov > .3 * min(fa[2] - fa[0], b["face"][2] - b["face"][0])
        who = [who[0], min(others, key=lambda w: (covers(w),
                                                  abs(math.log(max(1e-3, by_who[w]["lam"]) / max(1e-3, a_["lam"])))
                                                  > .15, abs(by_who[w]["head"][0] - a_["head"][0])))]
    href = stage2.ref_head_height()
    # camera height (angle) relative to the subject's eye height
    f0 = by_who.get(who[0]) if who else None
    eye_ratio = 1.0
    if f0 is not None and sz not in ("wide",):     # a wide frames the room: camera at adult eye height
        # measured on the staged figure: its eye height over its ground's depth below the horizon. (A crowded row
        # shares a smaller scale without moving back, so the character's height alone would put the camera above
        # its eyes.)
        eye_ratio = rig.head_centre_height(f0["C"]) / href
        if f0["ground"] - yh > 1.0:
            eye_ratio = (f0["ground"] - f0["head"][1]) / (f0["ground"] - yh)
    if sp.get("height") is not None:
        Rh = float(sp["height"])
    else:
        Rh = ANGLE_HEIGHT.get(ang, 1.0) * eye_ratio
    lam_w = max(.1, (stand - yh) / (stage2.K0 * href)) if stand is not None else .3
    shift_w = ((stand if stand is not None else yh + lam_w * stage2.K0 * href) - yh) * (Rh - 1)

    def shifted(ms):
        dy = (ms["ground"] - yh) * (Rh - 1)
        out = dict(ms)
        for k_ in ("face", "body", "eyes", "mouth"):
            out[k_] = _shift_box(ms[k_], dy)
        out["hands"] = [_shift_box(b, dy) for b in ms["hands"]]
        out["key_hands"] = [_shift_box(b, dy) for b in ms["key_hands"]]
        out["gesture_hands"] = [_shift_box(b, dy) for b in ms["gesture_hands"]]
        out["arm_boxes"] = [_shift_box(b, dy) for b in ms.get("arm_boxes", [])]
        out["held_hands"] = [_shift_box(b, dy) for b in ms.get("held_hands", [])]
        out["key_raised"] = [_shift_box(b, dy) for b in ms.get("key_raised", [])]
        out["held"] = [_shift_box(b, dy) for b in ms["held"]]
        if ms.get("page_text"):
            out["page_text"] = _shift_box(ms["page_text"], dy)
        if ms.get("phone_screen"):
            out["phone_screen"] = _shift_box(ms["phone_screen"], dy)
        for k_ in ("crown", "ground", "chest", "pelvis", "knee"):
            out[k_] = ms[k_] + dy
        out["head"] = (ms["head"][0], ms["head"][1] + dy)
        out["dy"] = dy
        return out
    SH = {i: shifted(ms) for i, ms in cast_rest.items()}
    # in focus order (the subject first: the camera height above was set on who[0]), one entry per character
    foc = sorted((SH[i] for i in sorted(SH) if SH[i]["who"] in who), key=lambda x: who.index(x["who"]))
    seen = set()
    foc = [f for f in foc if not (f["who"] in seen or seen.add(f["who"]))]
    detail_box = None
    if detail is not None:
        dd = bg2.detail_box(bgname, detail)
        if dd is not None:
            detail_box = _shift_box(dd, shift_w)
    vx, vy, vw, vh = vp
    S = _safe_region(vp, mask)
    # S7 (craft loop): a loop's last shot keeps the room shot 1's card took, so it frames like frame 1
    ins = shot.get("insert") if isinstance(shot.get("insert"), dict) else shot.get("_loop_room")
    if isinstance(ins, dict) and vw >= W - .5 and vh >= H - .5:
        from . import inserts           # G12: faces and key action stay clear of the data insert's card
        S = inserts.free_region(S, ins)
    if isinstance(shot.get("_hook_room"), (list, tuple)) and vw >= W - .5 and vh >= H - .5 and \
            sz != "wide":
        from . import hook              # B2 (craft_version 2): faces start below the hook's text card (a wide or full
        #                                 shot keeps its figure framing: its faces sit lower than the card anyway)
        S = hook.room(S, shot["_hook_room"])
    asked = camera.with_craft(_move_spec(shot), sp.get("_craft"))      # S3 (craft_version 2 only)
    move = _scaled_move(asked, reach)
    zr, pdx, pdy = _move_reach(move)
    punch = None
    if shot.get("zoom_punch") is True:
        zp = preset.get("zoom_punch", {}) or {}
        punch = (float(zp.get("strength", 0)) * reach, float(zp.get("duration", .18)),
                 float(zp.get("drift", 0)) * reach)
        zr *= 1 + punch[0] + max(0.0, punch[2] * d)
    zr_a, pdx_a, pdy_a = camera.reach(asked, with_drift=False)    # S3: the idle drift is not a move to fit
    zp_ = (preset.get("zoom_punch", {}) or {}) if shot.get("zoom_punch") is True else {}
    has_reach = abs(zr_a - 1) > 1e-6 or bool(pdx_a or pdy_a) or bool(float(zp_.get("strength", 0) or 0) or
                                                                      float(zp_.get("drift", 0) or 0))
    roll = 0.0
    if ang == "dutch":
        deg = sp.get("roll")
        # the default side comes from the shot id through a stable hash (Python's str hash changes per process, so
        # render workers could disagree on the roll's sign inside one shot)
        deg = DUTCH_DEFAULT * (1 if (zlib.crc32(str(shot.get("id", "")).encode()) % 2) else -1) if deg is None \
            else float(deg)
        roll = math.radians(deg)
    elif sp.get("roll") is not None:
        roll = math.radians(float(sp["roll"]))
    if roll and (pdx or pdy):
        # the move's pan runs along the rolled frame's axes (dyn: pan, then roll): its reach on screen has both
        # components
        cr, sr = abs(math.cos(roll)), abs(math.sin(roll))
        pdx, pdy = pdx * cr + pdy * sr, pdx * sr + pdy * cr
    ks = None
    if ang in ("low", "high"):
        a = KEYSTONE if sp.get("keystone") is None else float(sp["keystone"])
        if a > 0:
            ks = (a, ang)

    # ---- magnification and anchor per size
    def box_h(b):
        return b[3] - b[1]

    def box_w(b):
        return b[2] - b[0]
    lens = sp.get("lens") or "dolly"
    if detail_box is not None:
        lens = sp.get("lens") or "zoom"
    if not foc and detail_box is None:
        foc = [SH[i] for i in sorted(SH)][:1]
    if not foc and detail_box is None:          # nobody and nothing to frame: the set at eye level
        lam_s = lam_w
        Mag, anchor, target = 1.0, (W / 2, yh), (vx + vw / 2, vy + vh * .45)
        sub_boxes, soft_boxes, frame_boxes, held_boxes = [], [], [], []
        soft_floor = held_floor = None
        held_knee = held_tight = None
        page_clear = False
    else:
        f = foc[0] if foc else None
        lam_s = f["lam"] if f is not None else lam_w
        sub_boxes = []
        soft_boxes = []
        frame_boxes = []
        held_boxes = []                         # G14: held objects (key action) kept in the safe box when that fits
        soft_floor = held_floor = None
        held_knee = None                        # engine_rev 2 medium: (x, knee y, layer, old floor) (focus_shift)
        held_tight = None                       # engine_rev 2 close-up: the held boxes without the sway pad
        page_clear = False                      # G15: a page insert whose reader's face is framed off the top
        if sz == "wide":
            allm = [SH[i] for i in sorted(SH) if SH[i]["who"] != owner]
            U, figmax, figreach = None, 1.0, 1.0
            cr, sr = abs(math.cos(roll)), abs(math.sin(roll))
            for ms in allm:
                U = _union(U, ms["body"])
                U = _union(U, ms["face"])
                figmax = max(figmax, ms["ground"] - ms["crown"])
                # the band is measured on the figure's screen bounds: a dutch roll grows them, the move's zoom too
                bb = _union(ms["body"], ms["face"])
                figreach = max(figreach, (box_h(bb) * cr + box_w(bb) * sr) * zr)
            Mag = min(TARGET["wide-fig"] * vh / figmax, WIDE_FIG_REACH * vh / figreach, .86 * vw / max(1.0, box_w(U)),
                      1.25) * wide_pull
            anchor = ((U[0] + U[2]) / 2, max(ms["ground"] for ms in allm))
            target = ((S[0] + S[2]) / 2, vy + vh * .93)
            lam_s = sum(ms["lam"] for ms in allm) / len(allm)
            # the whole cast, each face through its own layer (characters may stand at different depths)
            sub_boxes = [(ms["face"], ms["lam"]) for ms in allm]
            # G14: what they hold is key action too (PLATFORM_SPECS): the frame moves to keep it in the safe box,
            # pulling back at most HELD_PULL when only that fits
            held_boxes = [(hb, ms["lam"]) for ms in allm for hb in ms["held"]]
            held_floor = Mag * HELD_PULL
        elif sz == "full":
            top = f["face"][1]
            Mag = ((vy + vh * .955) - (S[1] + vh * .012)) / max(1.0, f["ground"] - top)
            Mag_w = .9 * vw / max(1.0, box_w(f["body"]))
            if Mag_w < Mag:
                # a wide figure (a dog, open arms): the width decides, the feet stay low in the frame
                Mag = Mag_w
                anchor = (f["head"][0], f["ground"])
                target = ((S[0] + S[2]) / 2, vy + vh * .9)
            else:
                anchor = (f["head"][0], top)
                target = ((S[0] + S[2]) / 2, S[1] + vh * .012)
            sub_boxes = [(b, f["lam"]) for b in [f["face"]] + f["key_hands"]]
            held_boxes = [(hb, f["lam"]) for hb in f["held"]]
            held_floor = max(Mag * HELD_PULL, (face_band("full", f["C"])[0] + BAND_MARGIN) * vh / max(1.0, box_h(f["face"])))
            # head to feet: the soles stay in the frame through the camera move (a push-in pulls back first)
            bb = f["body"]
            frame_boxes = [((bb[0], f["ground"] - 2.0, bb[2], f["ground"]), f["lam"])]
        elif sz in ("medium", "two-shot"):
            fs = foc if sz == "two-shot" else [f]
            top = min(x["face"][1] for x in fs)
            cut = max(x["pelvis"] + TARGET["medium-cut"] * (x["knee"] - x["pelvis"]) for x in fs)
            Mag = ((vy + vh) - (S[1] + vh * .02)) / max(1.0, cut - top)
            U = None
            for x in fs:
                U = _union(U, x["face"])
                for hb in (x["held_hands"] if sz == "two-shot" else []):
                    U = _union(U, hb)
            anchor = ((U[0] + U[2]) / 2, top)
            target = ((S[0] + S[2]) / 2, S[1] + vh * .02)
            # medium: the face is the key action, gesture hands may leave the frame (a point off-screen at
            # someone); two-shot: both faces and the hands that hold something (the prop is key action) in the
            # safe box, gesture hands inside the frame when that fits (as a medium's)
            sub_boxes = [(x["face"], x["lam"]) for x in fs] + ([(hb, x["lam"]) for x in fs for hb in x["held_hands"]]
                                                               if sz == "two-shot" else [])
            if sz == "two-shot":
                Mag_cut = Mag
                Mag = min(Mag, TARGET["two-shot-w"] * (S[2] - S[0]) / max(1.0, box_w(U)))
                gh = [(hb, x["lam"]) for x in fs for hb in x["gesture_hands"]]
                if gh:
                    Uh = U
                    for hb, _ in gh:
                        Uh = _union(Uh, hb)
                    Mag_h = (1 - 2 * FRAME_INSET) * vw / max(1.0, box_w(Uh))
                    soft_floor = Mag * .85
                    if Mag_h < Mag:
                        Mag = max(Mag_h, soft_floor)
                    soft_boxes = gh
                if Mag < Mag_cut * .98:
                    # looser than a medium two-shot (the pair is wide): the figures do not fill the height. Share
                    # the spare height between headroom and the floor under the feet instead of hanging the heads
                    # at the top over an empty floor
                    span = Mag * (max(x["ground"] for x in fs) - top)
                    slack = (vy + vh * .96) - (S[1] + vh * .02) - span
                    if slack > 0:
                        target = (target[0], target[1] + TWO_SHOT_HEADROOM * slack)
            if sz == "medium" and (f["held"] or f.get("key_raised")):
                # G14: a held object is key action: pull back (inside the medium band) until it is in the safe box
                held_boxes = [(hb, f["lam"]) for hb in f["held"] + f.get("key_raised", [])]
                held_floor = max((face_band("medium", f["C"])[0] + BAND_MARGIN) * vh / max(1.0, box_h(f["face"])),
                                 MEDIUM_KNEE_MARGIN * ((vy + vh) - (S[1] + vh * .02)) / max(1.0, f["knee"] - top))
                if compat.modern(R) and f["C"].get("kind", "human") == "human":
                    # engine_rev 2: the knees are checked where the camera puts them (focus_shift), not by a floor
                    # that assumes the face at its target height: a short body (a kid's big head over short legs)
                    # may lift its face to the safe box's top, the knees still under the frame (a low angle puts
                    # them lower still). Without the held object, the old floor holds
                    held_knee = (f["head"][0], f["knee"], f["lam"], held_floor)
                    held_floor = (face_band("medium", f["C"])[0] + BAND_MARGIN) * vh / max(1.0, box_h(f["face"]))
                    # ... aimed MEDIUM_HELD_PAD of the face width inside (the sampled poses miss a little of a mood
                    # change's sway: a pair of dumbbells at the chest sat 2 px under the safe box's edge)
                    pd_ = MEDIUM_HELD_PAD * box_w(f["face"])
                    held_boxes = [((hb[0] - pd_, hb[1] - pd_, hb[2] + pd_, hb[3] + pd_), lm_)
                                  for hb, lm_ in held_boxes]
            if sz == "medium" and (f["gesture_hands"] or f.get("arm_boxes")):
                # a medium keeps a gesture's hands inside the frame (not the safe box: body language, not key
                # action) when that fits without leaving the size band: pull back down to MEDIUM_HANDS_FACE at
                # most, otherwise the hands may be cut
                Uh = f["face"]
                for hb in f["gesture_hands"] + f.get("arm_boxes", []):
                    Uh = _union(Uh, hb)
                Mag_h = (1 - 2 * FRAME_INSET) * vw / max(1.0, box_w(Uh))
                Mag_floor = MEDIUM_HANDS_FACE * rig.face_band_k(f["C"]) * vh / max(1.0, box_h(f["face"]))
                # ... and the knees stay under the frame bottom (a medium cuts between the hips and the knees)
                Mag_floor = max(Mag_floor, MEDIUM_KNEE_MARGIN * ((vy + vh) - (S[1] + vh * .02)) /
                                max(1.0, f["knee"] - top))
                soft_floor = min(Mag, Mag_floor)
                if Mag_h < Mag:
                    Mag = max(Mag_h, soft_floor)
                soft_boxes = [(hb, f["lam"]) for hb in f["gesture_hands"] + f.get("arm_boxes", [])]
        elif sz in ("close-up", "ots", "pov"):
            fb = f["face"]
            tgt = TARGET["close-up"] if sz == "close-up" else TARGET[sz]
            if sz == "close-up":
                tgt *= f.get("cu_k", 1.0)      # a realistic figure showing a held item (face_band cu_k)
            if sz == "pov" and mask == "phone":
                tgt = .34
            Mag = tgt * vh / max(1.0, box_h(fb))
            anchor = ((fb[0] + fb[2]) / 2, fb[1])
            tx = (S[0] + S[2]) / 2
            if sz == "ots":
                tx = (S[0] + S[2]) / 2 + (.08 * vw) * (1 if _ots_side(SH, f, view, owner) < 0 else -1)
            target = (tx, S[1] + vh * (.02 if sz == "close-up" else .05))
            sub_boxes = [(fb, f["lam"])]
            if sz == "close-up" and f["held"] and compat.modern(R):
                # a held object is key action here too (rig: beside the chin, a raised one at the ear): pull back
                # inside the close-up band and shift until it is in the safe box with the face
                # (the measured poses miss a little of the body's sway: aim CLOSE_HELD_PAD of the face width inside)
                pd_ = CLOSE_HELD_PAD * box_w(fb)
                held_boxes = [((hb[0] - pd_, hb[1] - pd_, hb[2] + pd_, hb[3] + pd_), f["lam"]) for hb in f["held"]]
                if compat.modern(R):
                    held_tight = [(hb, f["lam"]) for hb in f["held"]]     # (the last try: no pad, below)
                held_floor = (face_band("close-up", f["C"], f.get("cu_k", 1.0))[0] + BAND_MARGIN) * vh / \
                    max(1.0, box_h(fb))
                if compat.modern(R) and f.get("face_min"):
                    # engine_rev 2: the band's lower edge holds on every frame: against the smallest sampled face,
                    # not the union of the shot's faces (a mood change moves the head: the union is taller, and
                    # the pull-back for a held mic went past the band's edge), with CLOSE_HELD_BAND to spare
                    held_floor = max(held_floor, (face_band("close-up", f["C"], f.get("cu_k", 1.0))[0] +
                                                  CLOSE_HELD_BAND) * vh / max(1.0, f["face_min"][1]))
        else:                                   # ecu / insert
            sub_boxes_page = None
            sb, kind = _subject_box(sz, [f] if f is not None else [None], part, detail_box) if (f is not None or
                                                                                               detail_box) else (None, None)
            if sz == "ecu":
                tw_ = TARGET["ecu"].get(kind if kind in TARGET["ecu"] else "eyes", .6)
                Mag = tw_ * vw / max(1.0, box_w(sb))
                target = ((S[0] + S[2]) / 2, S[1] + (S[3] - S[1]) * .45)
            else:
                Mag = TARGET["insert"] * min(vw / max(1.0, box_w(sb)), vh / max(1.0, box_h(sb) * 1.25))
                target = ((S[0] + S[2]) / 2, (S[1] + S[3]) / 2)
                phone_ = (f or {}).get("phone_screen") if kind == "item" else None
                if kind == "item" and (phone_ or box_w(sb) >= INSERT_PAGE_ASPECT * box_h(sb)):
                    # G15: a page (an open scroll, a sheet held wide) is the whole shot: the page with its rollers
                    # fills the frame's width (INSERT_PAGE_FRAME_W) and its written area (the key action: the
                    # text) fits the safe box; the move's growth zr included (a push-in ends there).
                    # Stage 0d: a phone held screen-out is read the same way: its body fills INSERT_SCREEN_FILL of
                    # the safe box (the cradling hands may leave the frame)
                    tb = phone_ or (f or {}).get("page_text") or sb
                    if phone_:
                        Mag = max(Mag, INSERT_SCREEN_FILL * min((S[2] - S[0]) / max(1.0, box_w(tb)),
                                                                (S[3] - S[1]) / max(1.0, box_h(tb))) / zr)
                    else:
                        Mag = max(Mag, min(INSERT_PAGE_FRAME_W * vw / max(1.0, box_w(sb)),
                                           (S[2] - S[0]) / max(1.0, box_w(tb)),
                                           (S[3] - S[1]) / max(1.0, box_h(tb))) / zr)
                    if tb is not sb:
                        sub_boxes_page = [(tb, lam_s)]
                        frame_boxes = [] if phone_ else [(sb, lam_s)]
                    if f is not None and f.get("face"):
                        # ... and an insert shows the page, not its reader: raise the page (its writing not above
                        # the safe box) until the reader's face is wholly above the frame's top edge, never cut at
                        # the eyes
                        cy_ = (sb[1] + sb[3]) / 2
                        clear = vy - INSERT_FACE_CLEAR * vh - Mag * (f["face"][3] - cy_)
                        lowest = S[1] + Mag * (cy_ - tb[1])
                        target = (target[0], max(lowest, min(target[1], clear)))
                        # the face is off the frame: the insert's face cap (a face shown small) does not hold the
                        # page back (it kept a page insert at a loose full figure: neck to sandals)
                        page_clear = target[1] <= clear + .5
            anchor = ((sb[0] + sb[2]) / 2, (sb[1] + sb[3]) / 2)
            if kind == "detail":
                lam_s = lam_w
            sub_boxes = sub_boxes_page or [(sb, lam_s)]
    fband = (BANDS.get(sz) or {}).get("face")
    if fband and foc and sz != "pov" and not page_clear:
        fband = face_band(sz, foc[0]["C"], foc[0].get("cu_k", 1.0)) if sz in BAND_SCALED + ("close-up",) \
            else fband
        # the face stays under the band's top through the move (a push-in or a zoom-punch grows it by zr)
        fh = max(box_h(x["face"]) for x in (foc if sz == "two-shot" else foc[:1]))
        Mag_hi = (fband[1] - BAND_MARGIN) * vh / (zr * max(1.0, fh))
        if Mag > Mag_hi:
            Mag = Mag_hi
            if soft_floor is not None:
                soft_floor = min(soft_floor, Mag)
    if aim_pull != 1.0:
        Mag *= aim_pull                         # S3: the rest frame a little wider, so the aimed push fits
    # ---- iterate: dolly/zoom split, placement, safety, set bounds
    floor_fill = _floor_colour(R, bgname, si=None) if bg2.has(bgname) else None
    ext = bg2.extent(bgname)
    if ext is None:
        ext = (0.0, 0.0, float(W), float(H))
    focus_ids = {x["who"] for x in foc}
    fg = {}
    cam = None
    offx = 0.0
    def make(Mag, offx, ty):
        if lens == "zoom":
            F, dl = Mag, 0.0
        else:
            F, dl = 1.0, (1 - 1 / Mag) / max(lam_s, 1e-3)
        tx = target[0] + offx
        return Cam(size=sz, angle=ang, view="front", vp=vp, A=(anchor[0], yh), O=(tx, ty - Mag * (anchor[1] - yh)),
                   F=F, dolly=dl, Rh=Rh, lam_s=lam_s, lam_w=lam_w, shift_w=shift_w, stand=stand,
                   g_s=(foc[0]["ground"] - foc[0]["dy"]) if foc else (stand or yh), roll=roll, rc=(tx, ty), Q=(tx, ty),
                   move=move, punch=punch, keystone=ks, fg=fg, cull=set(), cull_why={}, focus=[x["who"] for x in foc], part=part,
                   detail=detail, mask=mask, owner=owner, ext=ext, mag=Mag, bg=bgname, yh=yh, S=S,
                   floor_fill=floor_fill)

    frame_in = (vx + FRAME_INSET * vw, vy, vx + vw * (1 - FRAME_INSET), vy + vh)
    frame_v = (vx, vy, vx + vw, vy + vh - 1.0)
    use_soft = [bool(soft_boxes)]
    use_held = [bool(held_boxes) and held_floor is not None]
    held_best = [False]     # engine_rev 2 medium: the held item does not fit; it is placed as far in as it can go

    def focus_shift(cam, ranges=False):
        """-> (dx, dy) that brings every subject box into the allowed region (the safe box through the whole
        camera move; soft boxes: the frame), (0, 0) if inside, None if too big. ranges: -> the shifts that keep
        every subject box allowed instead, (lo_x, hi_x, lo_y, hi_y) (None if too big)."""
        rolled = rest_dyn(cam)
        lo_x, hi_x, lo_y, hi_y = -1e9, 1e9, -1e9, 1e9
        boxes = [(b, lm, S) for b, lm in sub_boxes] + [(b, lm, frame_v) for b, lm in frame_boxes] + \
            ([(b, lm, frame_in) for b, lm in soft_boxes] if use_soft[0] else []) + \
            ([(b, lm, S) for b, lm in held_boxes] if use_held[0] else [])
        for b, lm, reg in boxes:
            allowed = move_region(reg, cam.Q, zr, pdx, pdy)
            sb_ = box_through(then(cam.layer(lm), rolled), b)
            if ks:
                sb_ = keystone_box(sb_, ks[0], ks[1])
            if box_w(sb_) > box_w(allowed) + .5 or box_h(sb_) > box_h(allowed) + .5:
                return None
            lo_x, hi_x = max(lo_x, allowed[0] - sb_[0]), min(hi_x, allowed[2] - sb_[2])
            lo_y, hi_y = max(lo_y, allowed[1] - sb_[1]), min(hi_y, allowed[3] - sb_[3])
        if (use_held[0] or held_best[0]) and held_knee is not None:
            # the knees stay MEDIUM_KNEE_HELD of the frame height under its bottom edge wherever the shift puts them
            ky = then(cam.layer(held_knee[2]), rolled).transform_point(held_knee[0], held_knee[1])[1]
            lo_y = max(lo_y, vy + vh * (1 + MEDIUM_KNEE_HELD) - ky)
        if lo_x > hi_x + .5 or lo_y > hi_y + .5:
            return None
        if ranges:
            return lo_x, hi_x, lo_y, hi_y
        dx = 0.0 if lo_x <= 0 <= hi_x else (lo_x if lo_x > 0 else hi_x)
        dy = 0.0 if lo_y <= 0 <= hi_y else (lo_y if lo_y > 0 else hi_y)
        if held_best[0]:
            # the held item as far into the safe box as the faces and the knees let it go (no jump to the faces'
            # own placement: a shot a little longer or shorter framed its item 40 px further out)
            need = 0.0
            for b, lm in held_boxes:
                allowed = move_region(S, cam.Q, zr, pdx, pdy)
                sb_ = box_through(then(cam.layer(lm), rolled), b)
                if sb_[3] > allowed[3]:
                    need = min(need, allowed[3] - sb_[3])
                elif sb_[1] < allowed[1]:
                    need = max(need, allowed[1] - sb_[1])
            if need:
                dy = min(max(need, lo_y), hi_y)
        return dx, dy
    offx, ty = 0.0, target[1]
    modern_ = compat.modern(R)                  # Stage 0 rules (engine/compat.py): older reels keep the old solve
    cam = None
    best = None
    safe_mag = None                             # the first (largest) Mag that framed the subject safely
    for _ in range(60):
        cam = make(Mag, offx, ty)
        fs_ = focus_shift(cam)
        if fs_ is None:
            if held_best[0]:
                held_best[0] = False            # (no shift keeps the faces and the knees: as before)
                continue
            if use_soft[0]:
                if Mag * .97 >= soft_floor:
                    Mag *= .97                  # pull back (inside the band) until the gesture's hands fit
                    continue
                use_soft[0] = False             # they do not fit inside the band: let the frame cut them
                continue
            if use_held[0]:
                if Mag * .97 >= held_floor:
                    Mag *= .97                  # pull back (inside the band) until the held object is safe
                    continue
                if (held_knee is not None or held_tight is not None) and Mag * .99 >= held_floor:
                    Mag *= .99                  # (engine_rev 2: the last steps finer, to the band's edge)
                    continue
                if held_tight is not None:
                    # engine_rev 2 close-up: at the band's edge, the held item without the sway pad (the sampled
                    # poses' union already holds most of a mood change's sway) before the face decides alone
                    held_boxes, held_tight = held_tight, None
                    continue
                use_held[0] = False             # it does not fit: the faces' safety decides alone
                if held_knee is not None:
                    Mag = max(Mag, held_knee[3])    # (the knees under the frame, by the medium's own floor)
                    held_best[0] = True         # ... and the item as far in as they allow
                continue
            Mag *= .96
            continue
        if abs(fs_[0]) > .01 or abs(fs_[1]) > .01:
            offx += fs_[0]
            ty += fs_[1]
            continue
        best = cam                              # subject safe (set bounds may still be violated)
        if safe_mag is None:
            safe_mag = Mag
        rolled, _ = cam.dyn(0.0, 1.0)
        viol = _set_violation(cam, rolled)
        if viol is None:
            break
        trial = make(Mag, offx + viol[0], ty + viol[1])
        fs2 = focus_shift(trial)
        if fs2 is not None and abs(fs2[0]) < .01 and abs(fs2[1]) < .01 and _set_violation(trial, trial.dyn(0.0, 1.0)[0]) is None:
            offx, ty, cam = offx + viol[0], ty + viol[1], trial
            break
        if fs2 is not None and abs(fs2[0]) < .01 and abs(fs2[1]) < .01:
            offx, ty = offx + viol[0], ty + viol[1]
            continue
        if sz not in ("wide", "full") and Mag * .97 < safe_mag * SET_PULL and modern_:
            # Stage 0c roster: a set drawn no wider than the frame (a fallback set, an unknown location) cannot
            # hold a pair spread by a reach clip (a push, a ruler hit) at the subject's size: pulling back only
            # shows more past its edge (the camera collapsed to two tiny figures on an empty floor). The size
            # keeps its framing: the picture moves toward the set as far as the subject's safe box allows, and the
            # rest of the edge shows
            rg = focus_shift(cam, ranges=True)
            if rg is not None:
                offx += min(max(viol[0], min(0.0, rg[0])), max(0.0, rg[1]))
                ty += min(max(viol[1], min(0.0, rg[2])), max(0.0, rg[3]))
                cam = make(Mag, offx, ty)
                best = cam
            break
        Mag *= 1.04 if sz in ("wide", "full") else .97
        if Mag > 40 or Mag < .2:
            break
    if best is not None and (focus_shift(cam) is None or any(abs(v) > .01 for v in focus_shift(cam))):
        cam = best                              # never trade the subject's safety for the set edge
    if soft_boxes and not use_soft[0]:
        # the gesture's hands do not fit: centre the span of face and hands (as far as the face's safe box allows),
        # so the frame cuts two raised hands evenly and a one-sided gesture as little as it can
        U_ = None
        for b, lm in soft_boxes + [(f["face"], f["lam"])]:
            sb_ = box_through(then(cam.layer(lm), rest_dyn(cam)), b)
            U_ = _union(U_, keystone_box(sb_, ks[0], ks[1]) if ks else sb_)
        dx_ = (vx + vw / 2) - (U_[0] + U_[2]) / 2
        for frac_ in (1.0, .75, .5, .25):
            trial = make(cam.mag, cam.rc[0] - target[0] + dx_ * frac_, cam.rc[1])
            fs_ = focus_shift(trial)
            if fs_ is not None and abs(fs_[0]) < .01 and abs(fs_[1]) < .01 and \
                    _set_violation(trial, trial.dyn(0.0, 1.0)[0]) is None:
                cam = trial
                break
    # ---- other characters: inside the safe box, fully off the frame, or not in the shot
    _cull(cam, SH, focus_ids, owner, zr, pdx, pdy)
    if sz == "wide" and any(why != "pov-owner" for why in cam.cull_why.values()) and wide_pull > .3:
        # a wide shows the whole cast: pull the camera back instead of leaving anyone out
        return _solve_one(R, shot, view, d, vp, bgname, bgp, cast_rest, sp, mask, owner, wide_pull * .92, reach,
                          aim_pull)
    if sz == "ots":
        _place_ots(cam, SH, foc, view, owner)
    # horizon on screen (design units): the horizon is the line y = O.y before the roll; at rest, and its range
    # through the camera move (zoom about Q, pan)
    rolled = rest_dyn(cam)
    hx0 = rolled.transform_point(vx + vw / 2 - 100, cam.O[1])
    hx1 = rolled.transform_point(vx + vw / 2 + 100, cam.O[1])
    cxv = vx + vw / 2
    if abs(hx1[0] - hx0[0]) > 1e-6:
        cam.horizon = hx0[1] + (hx1[1] - hx0[1]) * (cxv - hx0[0]) / (hx1[0] - hx0[0])
        slope = (hx1[1] - hx0[1]) / (hx1[0] - hx0[0])
        ys = [cam.Q[1] + z * (cam.horizon - cam.Q[1]) + dy - slope * dx for z, dx, dy in _move_states(cam, zr, pdx, pdy)]
        cam.horizon_span = (min(ys), max(ys))
    else:
        cam.horizon = None
        cam.horizon_span = None
    cam.eye_y = None
    if foc and foc[0].get("eyes"):
        eb_ = box_through(then(cam.layer(foc[0]["lam"]), rolled), foc[0]["eyes"])
        cam.eye_y = (eb_[1] + eb_[3]) / 2
    cam.has_reach = has_reach
    cam.move_fit = None
    if reach < 1.0 and has_reach:
        a0, a1 = asked.get("amount"), move.get("amount")
        cam.move_fit = {"move": asked["move"], "asked": a0, "used": a1, "share": round(reach, 4)}
        if shot.get("zoom_punch") is True:
            cam.move_fit["zoom_punch_share"] = round(reach, 4)
    cam.band_ok, cam.band_worst = band_eval(cam, SH, foc, zr, pdx, pdy)
    cam.Qz = None
    cam.aim_eye = None
    cam.aim_pull = aim_pull
    if move["move"] == "snap-zoom-out" and foc:
        # S13: a snap zoom out starts tight on the subject's face and opens up around it (only the rest frame is
        # solved; the tight start crops the rest of the frame on purpose)
        sb_ = box_through(then(cam.layer(foc[0]["lam"]), rest_dyn(cam)), foc[0]["face"])
        cam.Qz = ((sb_[0] + sb_[2]) / 2, (sb_[1] + sb_[3]) / 2)
    elif move.get("aim") and foc and detail_box is None and sz not in AIM_SKIP:
        cam.Qz = _aim_centre(cam, foc, sz, zr, pdx, pdy, sub_boxes, S)       # S3 (craft_version 2 only)
    clear_lines(cam, SH, owner)
    if cam.line_why == "no-room" and not sp.get("lens") and sz in LINE_ZOOM_SIZES and not is_track(shot):
        # G14: a dolly close-up grows the face faster than the far wall, so the wall's strong lines end up closer
        # together than a face's chin-and-neck band and no set cheat clears them. A long lens (zoom) keeps the
        # wall's proportions to the face, as a film crew shoots a close-up on a longer lens
        alt = _solve_one(R, shot, view, d, vp, bgname, bgp, cast_rest, dict(sp, lens="zoom"), mask, owner,
                         wide_pull, reach, aim_pull)
        if alt.line_why != "no-room" and alt.band_ok:
            return alt
    frame_pictures(cam, SH, owner, bgp, d)
    frame_placed(cam, SH, owner, bgp, zr, pdx, pdy)
    clear_set(cam, SH, owner, bgp, d)
    cam.track = None
    if is_track(shot):
        tw = track_who(shot, view)
        tr = [cast_rest[i] for i in sorted(cast_rest) if cast_rest[i]["who"] == tw]
        if tr:
            cam.track = {"who": tw, "i": tr[0]["i"], "lam": tr[0]["lam"], "g": tr[0]["ground"]}
    return cam


def _ots_pick(SH, f, view, owner):
    """Cast index of the over-the-shoulder foreground: the `over` character, or by default the nearest cast member
    to the subject that reads as a shoulder: a human at least OTS_MIN_HEIGHT of the subject's height (a dog low in
    the corner, or a much shorter child, does not read as over the shoulder). None if nobody qualifies."""
    over = view.get("over")
    cands = [i for i, ms in SH.items() if ms["who"] != f["who"] and ms["who"] != owner and
             (over is None or ms["who"] == over)]
    if not cands:
        return None
    if over is None:
        hf = f["ground"] - f["crown"]

        def human(j):
            return SH[j]["C"].get("kind", "human") == "human"
        cands = [j for j in cands if human(j) and SH[j]["ground"] - SH[j]["crown"] >= OTS_MIN_HEIGHT * hf] or \
            [j for j in cands if human(j)] or cands
    return min(cands, key=lambda j: (abs(SH[j]["head"][0] - f["head"][0]), j))


def _ots_side(SH, f, view, owner):
    """-1 if the over-the-shoulder character stands left of the subject (foreground on the left), else +1."""
    i = _ots_pick(SH, f, view, owner)
    if i is None:
        return -1
    return -1 if SH[i]["head"][0] < f["head"][0] else 1


def _set_violation(cam, rolled):
    """-> (dx, dy): how far to move the picture (screen design units) so the visible frame stays on the drawn set,
    or None when it already does. A frame wider or taller than the set gives the shift that centres it (the caller
    then zooms in)."""
    ext = cam.ext
    vx, vy, vw, vh = cam.vp
    corners = [(vx, vy), (vx + vw, vy), (vx, vy + vh), (vx + vw, vy + vh)]
    layers = [cam.layer(cam.lam_w, cam.shift_w)]
    if cam.stand is not None and abs(cam.Rh - 1) > 1e-6:
        layers.append(cam.floor_layer())
    dx = dy = 0.0
    for L in layers:
        full = then(L, rolled)
        inv = cairo.Matrix(*full)
        try:
            inv.invert()
        except cairo.Error:
            return None
        pts = [inv.transform_point(*p) for p in corners]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        sx = math.hypot(full.xx, full.yx)
        sy = math.hypot(full.xy, full.yy)
        if min(xs) < ext[0]:
            dx = min(dx, -(ext[0] - min(xs)) * sx)
        if max(xs) > ext[2]:
            dx = max(dx, (max(xs) - ext[2]) * sx) if dx >= 0 else dx
        if L is layers[0] and min(ys) < ext[1]:
            dy = min(dy, -(ext[1] - min(ys)) * sy)
        if max(ys) > ext[3] and not (L is not layers[0] and cam.floor_fill):
            dy = max(dy, (max(ys) - ext[3]) * sy) if dy >= 0 else dy
    if abs(dx) < .5 and abs(dy) < .5:
        return None
    return (dx, dy)


def _too_near(cam, lam):
    """A layer at less than CULL_NEAR of the subject's distance from the (dollied) camera is behind the lens or
    would fill the frame: the camera does not see it."""
    ds = 1 - cam.lam_s * cam.dolly
    return (1 - lam * cam.dolly) < CULL_NEAR * max(ds, 1e-3) or (1 - lam * cam.dolly) <= 1e-3


def _cull(cam, SH, focus_ids, owner, zr, pdx, pdy):
    """Decide which non-subject characters the camera sees, through the whole camera move. A face inside the safe
    box stays; a figure entirely off the frame (body, hands and held items, not just the face) stays as an
    offscreen figure; anything in between (a face cut by the edge, or a stray arm or belly with the face outside)
    is pushed out by a small pan, or the character is left out. Every left-out character gets a reason in
    cam.cull_why (pov-owner, too-near, framed-out); a wide leaves nobody out (the solver pulls back instead)."""
    vx, vy, vw, vh = cam.vp
    frame = (vx, vy, vx + vw, vy + vh)
    S = cam.S
    rolled = rest_dyn(cam)
    states = _move_states(cam, zr, pdx, pdy)

    def boxes(ms, off):
        m = then(cam.layer(ms["lam"], ms["dy"]), then(rolled, M_(1, 0, 0, 1, off, 0)))

        def through(b):
            sb_ = box_through(m, (b[0], b[1] - ms["dy"], b[2], b[3] - ms["dy"]))
            return keystone_box(sb_, *cam.keystone) if cam.keystone else sb_
        fig = None
        for b in [ms["face"], ms["body"]] + list(ms["hands"]) + list(ms["held"]):
            if b is not None:
                fig = _union(fig, b)
        return through(ms["face"]), through(fig)

    def verdicts(off):
        bad = {}
        for i, ms in SH.items():
            if ms["who"] == owner:
                bad[i] = "pov-owner"
                continue
            if ms["who"] in focus_ids:
                continue
            if any(w in focus_ids for w in ms.get("contact_with", ())) and not _too_near(cam, ms["lam"]):
                continue            # S8/S9: the other half of a handshake / hand-off stays in, cut by the frame
            if _too_near(cam, ms["lam"]):
                bad[i] = "too-near"
                continue
            fb, figb = boxes(ms, off)
            Q = (cam.Q[0] + off, cam.Q[1])
            if _inside(fb, move_region(S, Q, zr, pdx, pdy)):
                continue
            # zoom about Q (in the frame) only pushes an outside figure further out; check every extreme state
            cam_q = cam.Q
            cam.Q = Q
            out = all(_outside(_at_state(cam, figb, *stt), frame) for stt in states)
            cam.Q = cam_q
            if out:
                continue
            bad[i] = "framed-out"
        return bad
    best, best_off = None, 0.0
    if cam.size in ("wide",):
        cands = [0.0]
    else:
        cands = [0.0] + [s_ * k * vw for k in (.04, .08, .12) for s_ in (1, -1)]
    for off in cands:
        bad = verdicts(off)
        # the subject must stay safe after the pan
        if off:
            okf = True
            Q = (cam.Q[0] + off, cam.Q[1])
            for i, ms in SH.items():
                if ms["who"] not in focus_ids:
                    continue
                m = then(cam.layer(ms["lam"], ms["dy"]), then(rolled, M_(1, 0, 0, 1, off, 0)))
                fb = box_through(m, (ms["face"][0], ms["face"][1] - ms["dy"], ms["face"][2], ms["face"][3] - ms["dy"]))
                if cam.keystone:
                    fb = keystone_box(fb, *cam.keystone)
                if cam.size not in ("ecu", "insert") and not _inside(fb, move_region(S, Q, zr, pdx, pdy)):
                    okf = False
            if not okf:
                continue
        nonfocus = [i for i, why in bad.items() if why == "framed-out"]
        if best is None or len(nonfocus) < best[0]:
            best, best_off = (len(nonfocus), bad), off
        if not nonfocus:
            break
    cam.O = (cam.O[0] + best_off, cam.O[1])
    cam.rc = (cam.rc[0] + best_off, cam.rc[1])
    cam.Q = (cam.Q[0] + best_off, cam.Q[1])
    cam.cull_why = dict(best[1]) if best else {}
    cam.cull = set(cam.cull_why)


def _set_figures(cam, SH, owner):
    """-> [(face box, figure box)] on screen (design units of the frame, camera at rest, keystone applied) of every
    character the camera shows: the subject layer for the cast, the placed foreground for an over-the-shoulder."""
    rolled = rest_dyn(cam)
    out = []
    for i, ms in SH.items():
        if ms["who"] == owner or i in cam.cull:
            continue
        dy = ms["dy"]
        fg = cam.fg.get(i) if cam.fg else None
        if fg is not None:
            sx, sy, sg = fg
            m = M_(sg, 0, 0, sg, sx - sg * ms["root_x"], sy - sg * (ms["ground"] - dy))
        else:
            m = cam.layer(ms["lam"], dy)
        full = then(m, rolled)

        def through(b):
            sb_ = box_through(full, (b[0], b[1] - dy, b[2], b[3] - dy))
            return keystone_box(sb_, *cam.keystone) if cam.keystone else sb_
        fig = None
        for b in [ms["face"], ms["body"], ms.get("back_box") if fg is not None else None] + list(ms["hands"]) + \
                list(ms["held"]):
            if b is not None:
                fig = _union(fig, b)
        out.append((through(ms["face"]), through(fig)))
    return out


def line_bands(faces, vh, pad=0.0):
    """Screen y bands (design units) a strong set line keeps out of, for each big face box (height >= LINE_FACE_MIN
    of the frame height vh): the crown tangent (LINE_PAD above the top to LINE_CROWN below it) and the chin / neck
    (LINE_CHIN above the chin to LINE_NECK below it), each grown by pad (shares of the face's height). A line across
    the middle of the head (behind the eyes) is left alone: it reads as the wall behind, not as a tangent."""
    out = []
    for fb in faces:
        fh = fb[3] - fb[1]
        if fh < LINE_FACE_MIN * vh:
            continue
        out.append((fb[1] - (LINE_PAD + pad) * fh, fb[1] + (LINE_CROWN + pad) * fh, fb))
        out.append((fb[3] - (LINE_CHIN + pad) * fh, fb[3] + (LINE_NECK + pad) * fh, fb))
    return out


def _line_y(full, y, x):
    """Screen y at screen x of the wall-layer horizontal line y (through the camera matrix `full`)."""
    a = full.transform_point(-1000.0, y)
    b = full.transform_point(2000.0, y)
    if abs(b[0] - a[0]) < 1e-9:
        return a[1]
    return a[1] + (b[1] - a[1]) * (x - a[0]) / (b[0] - a[0])


def clear_lines(cam, SH, owner):
    """S7 strong-line tangents (bg2.set_lines): in a close shot a full-width architectural line (the cornice under the
    ceiling, the dado, the skirting) never runs along a big face's crown or along its chin / neck (line_bands): it
    reads as a shelf the head sits on, or a cut through the neck. When no visible figure has its feet in the frame,
    the camera cheats the whole set (wall and floor together) up or down by the smallest amount that clears every
    big face (up to LINE_CHEAT of the frame height, while the frame stays on the drawn set), as a crew re-sets the
    camera height for a close-up. cam.set_dy: the cheat (wall design units, added to the wall layer's shift);
    cam.line_why: None, 'cheated', 'feet-visible' or 'no-room' (a tangent left in)."""
    cam.set_dy, cam.line_why, cam.lines, cam.line_hit = 0.0, None, [], False
    lines = bg2.set_lines(cam.bg) if bg2.has(cam.bg) else []
    if not lines or cam.view != "front":
        return
    figs = [(fb, fig) for (fb, fig), i in zip(_set_figures(cam, SH, owner), _set_figure_ids(cam, SH, owner))
            if not (cam.fg and i in cam.fg)]
    vx, vy, vw, vh = cam.vp
    faces = [fb for fb, _ in figs if vx <= (fb[0] + fb[2]) / 2 <= vx + vw and vy <= (fb[1] + fb[3]) / 2 <= vy + vh]
    bands = line_bands(faces, vh, LINE_SOLVE_PAD)
    cam.lines = lines
    if not bands:
        return
    rolled = rest_dyn(cam)

    def screen(dy_s):
        """[(y0, y1, band)] of every line in the frame near a big face, with the set moved dy_s (screen units)."""
        full = then(cam.layer(cam.lam_w, cam.shift_w), rolled)
        out = []
        for b0, b1, fb in bands:
            xc = (fb[0] + fb[2]) / 2
            for ln in lines:
                ya = _line_y(full, ln["y0"], xc) + dy_s
                yb = _line_y(full, ln["y1"], xc) + dy_s
                ya, yb = min(ya, yb), max(ya, yb)
                if yb < vy or ya > vy + vh:
                    continue
                out.append((ya, yb, b0, b1))
        return out
    # a figure with its feet in the frame stands on the floor: the set cannot move under it (the shot's tangents,
    # at rest or from the acting, are then known and reported, not cheated)
    if any(fig[3] < vy + vh * (1 + LINE_FEET_MARGIN) and fig[2] > vx and fig[0] < vx + vw for _, fig in figs):
        cam.line_why = "feet-visible"
        # G14: is there a tangent at rest, with a wider margin for the acting and a walk's bob? (_solve_height then
        # tries a slightly higher / lower camera, a wide also a slightly looser frame)
        full = then(cam.layer(cam.lam_w, cam.shift_w), rolled)
        for b0, b1, fb in line_bands(faces, vh, LINE_RETRY_PAD):
            xc = (fb[0] + fb[2]) / 2
            for ln in lines:
                ya, yb = sorted((_line_y(full, ln["y0"], xc), _line_y(full, ln["y1"], xc)))
                if vy <= yb and ya <= vy + vh and yb > b0 and ya < b1:
                    cam.line_hit = True
        return
    hits = [h for h in screen(0.0) if h[1] > h[2] and h[0] < h[3]]
    if not hits:
        return
    cands = sorted({0.0} | {c_ for ya, yb, b0, b1 in screen(0.0) for c_ in (b0 - yb - .5, b1 - ya + .5)},
                   key=lambda v: (abs(v), v))
    mw = cam.m(cam.lam_w) * math.hypot(rolled.xx, rolled.yx)
    sw0 = cam.shift_w
    for dy_s in cands:
        if abs(dy_s) > LINE_CHEAT * vh:
            break
        if any(yb > b0 and ya < b1 for ya, yb, b0, b1 in screen(dy_s)):
            continue
        dyw = dy_s / max(mw, 1e-6)
        cam.shift_w, cam.set_dy = sw0 + dyw, dyw
        if _set_violation(cam, rolled) is None:
            cam.line_why = "cheated"
            return
        cam.shift_w, cam.set_dy = sw0, 0.0
    cam.line_why = "no-room"


def visible_share(b, frame, covers, n=24):
    """Share of the part of box b inside the frame that no box of `covers` hides (1.0 when b is outside the frame:
    nothing of it shows, so nothing is cut to a sliver). Sampled on an n x n/2 grid."""
    x0, y0, x1, y1 = max(b[0], frame[0]), max(b[1], frame[1]), min(b[2], frame[2]), min(b[3], frame[3])
    if x1 <= x0 or y1 <= y0:
        return 1.0
    cs = [c_ for c_ in covers if _meets((x0, y0, x1, y1), c_)]
    if not cs:
        return 1.0
    m = max(2, n // 2)
    seen = 0
    for i in range(n):
        x = x0 + (i + .5) * (x1 - x0) / n
        for j in range(m):
            y = y0 + (j + .5) * (y1 - y0) / m
            if not any(c_[0] <= x <= c_[2] and c_[1] <= y <= c_[3] for c_ in cs):
                seen += 1
    return seen / (n * m)


def _set_figure_ids(cam, SH, owner):
    """The SH keys of _set_figures' entries (same order)."""
    return [i for i, ms in SH.items() if not (ms["who"] == owner or i in cam.cull)]


PIC_PAD = .04          # a picture (TV screen, family photo) keeps this share of the frame width clear of every figure
PIC_EDGE = .04         # ... and of the frame's side edges
PIC_PAN = 400.0        # a shot's own static `shift` is moved at most this much to clear its picture (shift units)
PIC_SHIFT = (-1600.0, 1600.0)   # the pan range searched when the shot gives no `shift`
PIC_STEP = 10.0


def frame_pictures(cam, SH, owner, bgp, d):
    """Stage 0d: a shot that shows a picture on the set (`bg: {tv: ...}`, `bg: {photo: ...}`: locations
    .picture_pieces) gets it in frame and clear of the cast: the camera pans the whole set (the `shift`, so nothing
    moves against the rest of the room: the TV stays on its cabinet). Nothing changes when every picture is already
    inside the frame and clear. With no `shift` the nearest pan that shows them clear is used (the home TV is off
    frame at rest); a static `shift` is moved at most PIC_PAN; an animated `shift` is kept. When no pan clears them
    the one that hides the least of them (off the frame or behind a figure) is used. cam.pic_shift: the shift to draw with (None: unchanged);
    cam.pic_why: 'clear' | 'panned' | 'covered' | 'off-frame'."""
    cam.pic_shift, cam.pic_why = None, None
    if not isinstance(bgp, dict) or (bgp.get("tv") is None and bgp.get("photo") is None) or cam.detail:
        return
    from . import locations as locs
    if not locs.has(cam.bg):
        return
    pics = locs.picture_pieces(cam.bg, bgp)
    if not pics:
        return
    s0 = bgp.get("shift", 0)
    if not isinstance(s0, (int, float)) or isinstance(s0, bool):
        return
    s0 = float(s0)
    figs = _set_figures(cam, SH, owner)
    full_w = then(cam.layer(cam.lam_w, cam.shift_w), rest_dyn(cam))
    vx, vy, vw, vh = cam.vp
    pad, edge = PIC_PAD * vw, PIC_EDGE * vw
    covers = [(f[0] - pad, f[1] - pad, f[2] + pad, f[3] + pad) for _, f in figs]

    def scr(b, s):
        dx = s * .6                                  # the wall layer moves with 0.6 of the shift (locations._piece_dx)
        sb_ = box_through(full_w, (b[0] + dx, b[1], b[2] + dx, b[3]))
        return keystone_box(sb_, *cam.keystone) if cam.keystone else sb_

    def area(b):
        return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])

    def cost(s):
        """-> (off-frame share, covered share) summed over the pictures."""
        off = hid = 0.0
        for pc in pics:
            sb = scr(pc["box"], s)
            a = area(sb) or 1.0
            inner = (max(sb[0], vx + edge), max(sb[1], vy), min(sb[2], vx + vw - edge), min(sb[3], vy + vh))
            off += 1.0 - area(inner) / a
            for cb in covers:
                hid += area((max(sb[0], cb[0]), max(sb[1], cb[1]), min(sb[2], cb[2]), min(sb[3], cb[3]))) / a
        return off, hid
    off0, hid0 = cost(s0)
    if off0 < 1e-6 and hid0 < 1e-6:
        cam.pic_why = "clear"
        return
    # a picture above or below the frame (a close-up under a high TV) cannot be panned into view: leave the shot
    if all(scr(pc["box"], s0)[3] <= vy or scr(pc["box"], s0)[1] >= vy + vh for pc in pics):
        cam.pic_why = "off-frame"
        return
    lo, hi = (s0 - PIC_PAN, s0 + PIC_PAN) if "shift" in bgp else PIC_SHIFT
    n = int((hi - lo) / PIC_STEP)
    cands = sorted({round(lo + k * PIC_STEP, 3) for k in range(n + 1)}, key=lambda s: (abs(s - s0), s))
    best, best_k = None, None
    for s in cands:
        off, hid = cost(s)
        k_ = (round(off + hid, 3), abs(s - s0))
        if best_k is None or k_ < best_k:
            best, best_k = s, k_
        if off < 1e-6 and hid < 1e-6:
            break
    if best is None or abs(best - s0) < 1e-6:
        cam.pic_why = "covered"
        return
    cam.pic_shift = best
    cam.pic_why = "panned" if best_k[0] < 1e-6 else "covered"
    bgp["shift"] = best                              # the set pieces cleared next (fans) see the same pan


PLACE_EDGE = .02           # a placed item (the bell on the counter) keeps this share of the width inside the side edges
PLACE_PAD = .02            # ... this share of the height inside the safe box's top and bottom (when it cheats)
PLACE_CHEAT = .6           # ... and the set may be cheated up / down by at most this share of the frame height for it
PLACE_STEP = 2.0           # cheat search step (screen design units)
PLACE_FACE_PAD = .04       # a face hides a placed item behind it with this share of the face's height around it
PLACE_SIZES = ("wide", "full", "medium", "two-shot", "close-up")     # sizes that show the set around the cast


def _placed_seen(b, rects, ells, n=16):
    """Share of box b that no rectangle of `rects` and no ellipse (cx, cy, rx, ry) of `ells` hides (n x n/2 grid)."""
    rs = [c_ for c_ in rects if _meets(b, c_)]
    es = [e for e in ells if e[0] + e[2] > b[0] and e[0] - e[2] < b[2] and e[1] + e[3] > b[1] and e[1] - e[3] < b[3]]
    if not rs and not es:
        return 1.0
    m = max(2, n // 2)
    seen = 0
    for i in range(n):
        x = b[0] + (i + .5) * (b[2] - b[0]) / n
        for j in range(m):
            y = b[1] + (j + .5) * (b[3] - b[1]) / m
            if any(c_[0] <= x <= c_[2] and c_[1] <= y <= c_[3] for c_ in rs):
                continue
            if any(((x - e[0]) / max(e[2], 1e-6)) ** 2 + ((y - e[1]) / max(e[3], 1e-6)) ** 2 <= 1.0 for e in es):
                continue
            seen += 1
    return seen / (n * m)


def frame_placed(cam, SH, owner, bgp, zr=1.0, pdx=0.0, pdy=0.0):
    """Props stage: the items a shot sets on the location (`props: [{name: reception-bell, surface: counter}]`:
    locations.placed_items) are asked for, so the shot shows them. A low or high angle moves the set against the
    cast (the counter behind a medium's subject rises off the frame top at a high angle, sinks behind the blurred
    fg plant at a low one). When an item is not wholly in the picture (inside the side edges, between the safe box's
    top and bottom through the camera move, clear of the fg layer and of every face) and no figure has its feet in
    the frame, the camera cheats the whole set (wall and floor together, as clear_lines does) up or down by the
    smallest amount, up to PLACE_CHEAT of the frame height, that shows every item, keeping the frame on the drawn
    set and (when it can) strong set lines off big faces; failing that, the cheat that hides the least. cam.placed:
    the items (telemetry objs kind 'placed'); cam.place_why: None (no items), 'clear', 'cheated', 'partial',
    'feet-visible' or 'no-room' (the direction check's layers item then reports the item not in the picture)."""
    from . import locations as locs
    cam.placed, cam.place_why = [], None
    if not locs.has(cam.bg) or cam.view != "front":
        return
    s0 = bgp.get("shift", 0) if isinstance(bgp, dict) else 0
    if not isinstance(s0, (int, float)) or isinstance(s0, bool):
        s0 = 0.0
    cam.placed = [dict(r, shift=float(s0)) for r in locs.placed_items(cam.bg, bgp)]
    if not cam.placed or cam.size not in PLACE_SIZES or cam.detail:
        return
    vx, vy, vw, vh = cam.vp
    rolled = rest_dyn(cam)
    figs = [(fb, fig) for (fb, fig), i in zip(_set_figures(cam, SH, owner), _set_figure_ids(cam, SH, owner))
            if not (cam.fg and i in cam.fg)]
    S = cam.S
    ex0, ex1 = vx + PLACE_EDGE * vw, vx + vw * (1 - PLACE_EDGE)
    # where an item may stand, in order of preference: inside the safe box with PLACE_PAD to spare, inside it, in
    # the frame (above the safe box: under the platform's top bar, still drawn); through the camera move
    targets = [move_region(T_, cam.Q, zr, pdx, pdy) for T_ in (
        (ex0, S[1] + PLACE_PAD * vh, ex1, S[3] - PLACE_PAD * vh), (ex0, S[1], ex1, S[3]),
        (ex0, vy + PLACE_PAD * vh, ex1, vy + vh * (1 - PLACE_PAD)))]
    ells = [((fb[0] + fb[2]) / 2, (fb[1] + fb[3]) / 2, (fb[2] - fb[0]) / 2 + PLACE_FACE_PAD * (fb[3] - fb[1]),
             (fb[3] - fb[1]) / 2 + PLACE_FACE_PAD * (fb[3] - fb[1])) for fb, _ in figs]
    covers = []
    if locs.has_fg(cam.bg, cam.size, bgp) and vw >= W - .5 and vh >= H - .5:
        for b in locs.fg_boxes(cam.bg):
            covers.append(keystone_box(b, *cam.keystone) if cam.keystone else b)
    full_w = then(cam.layer(cam.lam_w, cam.shift_w), rolled)

    def scr(r, dy_s):
        b = r["box"]
        dx = r["k"] * r["shift"]
        sb_ = box_through(full_w, (b[0] + dx, b[1], b[2] + dx, b[3]))
        sb_ = (sb_[0], sb_[1] + dy_s, sb_[2], sb_[3] + dy_s)
        return keystone_box(sb_, *cam.keystone) if cam.keystone else sb_

    def side_out(s_):
        """Share of the items' widths past the side edges (through the camera move) with the set panned to s_."""
        out = 0.0
        for r in cam.placed:
            sb = scr(dict(r, shift=s_), 0.0)
            out += 1.0 - max(0.0, min(sb[2], targets[1][2]) - max(sb[0], targets[1][0])) / max(1e-6, sb[2] - sb[0])
        return out
    # an item past a side edge (a desk at the set's far end, out of a medium's narrower view): the camera pans the
    # whole set (its `shift`, as frame_pictures does: the item stays on its piece) by the least that brings every
    # item in; a static `shift` the shot gives moves at most PIC_PAN, an animated one or a pan for a picture is kept
    cam.place_pan = None
    if side_out(float(s0)) > 1e-3 and getattr(cam, "pic_shift", None) is None and isinstance(bgp, dict) and \
            isinstance(bgp.get("shift", 0), (int, float)) and not isinstance(bgp.get("shift", 0), bool):
        lo, hi = (s0 - PIC_PAN, s0 + PIC_PAN) if "shift" in bgp else PIC_SHIFT
        cands_s = sorted({round(lo + k_ * PIC_STEP, 3) for k_ in range(int((hi - lo) / PIC_STEP) + 1)},
                         key=lambda v: (abs(v - s0), v))
        best_s, best_o = float(s0), side_out(float(s0))
        for s_ in cands_s:
            o_ = side_out(s_)
            if o_ < best_o - 1e-6:
                best_s, best_o = s_, o_
            if o_ < 1e-3:
                break
        if best_s != s0:
            bgp["shift"] = best_s                    # drawn with this pan (the set pieces cleared next see it too)
            cam.place_pan = best_s
            for r in cam.placed:
                r["shift"] = best_s
    if any(scr(r, 0.0)[2] <= targets[1][0] or scr(r, 0.0)[0] >= targets[1][2] for r in cam.placed):
        cam.place_why = "off-side"                   # no pan brings it in (the direction check and schema say so)
        return
    costs = {}

    def cost(dy_s, ti):
        """Hidden share summed over the items: outside target ti's band, and behind the fg layer or a face (a
        face is its head's ellipse). An item past a side edge is not the cheat's to fix (a set moved up or down
        does not bring it in: engine/locations.surface_problem warns): only its part inside is measured."""
        if (dy_s, ti) in costs:
            return costs[(dy_s, ti)]
        T = targets[ti]
        out = 0.0
        for r in cam.placed:
            sb = scr(r, dy_s)
            h = max(1e-6, sb[3] - sb[1])
            iy = max(0.0, min(sb[3], T[3]) - max(sb[1], T[1])) / h
            x0, x1 = max(sb[0], T[0]), min(sb[2], T[2])
            if x1 <= x0:
                continue
            out += 1.0 - iy * _placed_seen((x0, sb[1], x1, sb[3]), covers, ells)
        costs[(dy_s, ti)] = out
        return out
    if cost(0.0, 1) < 1e-3:
        cam.place_why = "clear"
        return
    if any(fig[3] < vy + vh * (1 + LINE_FEET_MARGIN) and fig[2] > vx and fig[0] < vx + vw for _, fig in figs):
        cam.place_why = "feet-visible"          # the set cannot move under a figure standing on its floor
        return
    faces = [fb for fb, _ in figs if vx <= (fb[0] + fb[2]) / 2 <= vx + vw and vy <= (fb[1] + fb[3]) / 2 <= vy + vh]
    bands = {pad: line_bands(faces, vh, pad) for pad in (LINE_RETRY_PAD, LINE_SOLVE_PAD)}
    lines = getattr(cam, "lines", None) or []

    def line_hit(dy_s, pad=LINE_SOLVE_PAD):
        for b0, b1, fb in bands[pad]:
            xc = (fb[0] + fb[2]) / 2
            for ln in lines:
                ya, yb = sorted((_line_y(full_w, ln["y0"], xc) + dy_s, _line_y(full_w, ln["y1"], xc) + dy_s))
                if vy <= yb and ya <= vy + vh and yb > b0 and ya < b1:
                    return True
        return False
    n = int(PLACE_CHEAT * vh / PLACE_STEP)
    cands = [0.0] + sorted({k_ * PLACE_STEP * sg for k_ in range(1, n + 1) for sg in (1.0, -1.0)},
                           key=lambda v: (abs(v), v))
    mw = cam.m(cam.lam_w) * math.hypot(rolled.xx, rolled.yx)
    sw0, sd0 = cam.shift_w, getattr(cam, "set_dy", 0.0) or 0.0
    hit0 = line_hit(0.0)            # a tangent clear_lines already left in (feet visible, no room)

    def try_(dy_s):
        if not dy_s:
            return True
        dyw = dy_s / max(mw, 1e-6)
        cam.shift_w, cam.set_dy = sw0 + dyw, sd0 + dyw
        if _set_violation(cam, rolled) is None:
            return True
        cam.shift_w, cam.set_dy = sw0, sd0
        return False

    def done(dy, why):
        cam.place_why = why
        if dy and not hit0 and line_hit(dy):
            cam.line_why = "no-room"            # left in for the item, reported as a known tangent
    # the strong set lines stay off big faces (clear_lines, with the wider margin first: the acting moves the face)
    # unless no target can be met without a tangent: the item is asked for, so the line is then left in
    tiers = [(ti, pad) for ti in (0, 1) for pad in (LINE_RETRY_PAD, LINE_SOLVE_PAD, None)] + \
        [(2, pad) for pad in (LINE_RETRY_PAD, LINE_SOLVE_PAD, None)]
    for ti, pad in tiers:
        for dy in cands:
            if cost(dy, ti) < 1e-3 and (pad is None or not line_hit(dy, pad)) and try_(dy):
                done(dy, "clear" if not dy else "cheated")
                return
    c0 = cost(0.0, 2)
    best = min(cands, key=lambda v: (round(cost(v, 2), 2), abs(v)))
    if cost(best, 2) < c0 - .05 and try_(best):
        done(best, "partial")
        return
    cam.place_why = "no-room"


def clear_set(cam, SH, owner, bgp, d):
    """S7 set-piece clearance (bg2.set_pieces): thin pieces keep off every visible face, small floor pieces off every
    figure, for the whole shot. The camera move (zoom, pan, roll) and the keystone apply to every layer alike, so the
    test is made once at rest on screen. A piece that meets what it avoids (a fan: a face with SET_FACE_PAD of the
    face's height around it; the lota: any part of a figure) is cheated sideways by the smallest step that clears
    them all (towards the frame edge on a tie), up to its `cheat`; past that it is left out of the shot. cam.set_offs: {piece: dx or None};
    cam.set_why: {piece: reason}. An insert or ECU that frames the piece itself keeps it. A track camera is tested
    at the walker's mark (the fans' parallax then moves them past heads, as in a real room)."""
    cam.set_offs, cam.set_why = {}, {}
    pieces = bg2.set_pieces(cam.bg, bgp, d) if bg2.has(cam.bg) else []
    cam.set_pieces = pieces
    if not pieces:
        return
    figs = _set_figures(cam, SH, owner)
    if not figs:
        return
    full_w = then(cam.layer(cam.lam_w, cam.shift_w), rest_dyn(cam))

    def scr(b, dx):
        sb_ = box_through(full_w, (b[0] + dx, b[1], b[2] + dx, b[3]))
        return keystone_box(sb_, *cam.keystone) if cam.keystone else sb_
    faces = []
    for fb, _ in figs:
        pad = max(SET_PAD_MIN, SET_FACE_PAD * (fb[3] - fb[1]))
        faces.append((fb[0] - pad, fb[1] - pad, fb[2] + pad, fb[3] + pad))
    # S10: the figures act between the sampled moments (idle sway, listener lean-ins, reactions), so a floor piece
    # keeps SET_ACT_PAD of the figure's height more air on each side
    bodies = [(f[0] - SET_PAD_MIN - SET_ACT_PAD * (f[3] - f[1]), f[1] - SET_PAD_MIN,
               f[2] + SET_PAD_MIN + SET_ACT_PAD * (f[3] - f[1]), f[3] + SET_PAD_MIN) for _, f in figs]
    vx, vy, vw, vh = cam.vp
    mid = vx + vw / 2
    frame = (vx, vy, vx + vw, vy + vh)
    fig_boxes = [f for _, f in figs]

    def clash(pc, sb):
        """The piece's screen box meets what it avoids, or (a face-avoiding piece: the fan) it is mostly hidden by
        the figures: a blade tip poking out beside a shoulder reads as a stray stick (SET_SLIVER)."""
        keep = bodies if pc["avoid"] == "figure" else faces
        if any(_meets(sb, f) for f in keep):
            return True
        return pc["avoid"] == "face" and visible_share(sb, frame, fig_boxes) < SET_SLIVER
    for pc in pieces:
        if cam.detail and cam.detail == pc["kind"]:
            continue
        b = pc["box"]
        if not clash(pc, scr(b, 0.0)):
            continue
        sb0 = scr(b, 0.0)
        away = 1.0 if (sb0[0] + sb0[2]) / 2 >= mid else -1.0
        n = int(pc["cheat"] // SET_CHEAT_STEP)
        found = None
        for k_ in range(1, n + 1):
            for sgn in (away, -away):
                dx = sgn * k_ * SET_CHEAT_STEP
                if not clash(pc, scr(b, dx)):
                    found = dx
                    break
            if found is not None:
                break
        cam.set_offs[pc["id"]] = found
        cam.set_why[pc["id"]] = "cheated" if found is not None else \
            ("covered" if pc["avoid"] != "face" else
             "meets-face" if any(_meets(sb0, f) for f in faces) else "sliver")


def _place_ots(cam, SH, foc, view, owner):
    """Over the shoulder: the foreground character (_ots_pick) is drawn from behind at 1.6x the subject's on-screen
    scale, its head centre at OTS_FG_Y of the height on the side it stands on, cut by the frame edge so that its
    silhouette (back of the head and shoulders, as drawn) covers OTS_FG_W of the width. The placement is solved on
    the finished rest frame: through the dutch roll (which swings a figure low in the corner sideways) and the
    keystone, with the same visible-width measure the telemetry reports (ots_visible_w)."""
    if not foc:
        return
    f = foc[0]
    i = _ots_pick(SH, f, view, owner)
    if i is None:
        return
    A = SH[i]
    side = -1 if A["head"][0] < f["head"][0] else 1
    vx, vy, vw, vh = cam.vp
    frame = (vx, vy, vx + vw, vy + vh)
    sg = cam.m(f["lam"]) * f["k"] * 1.6 / A["k"]      # screen px per design px for the foreground figure
    hx_, hy_ = A["head"][0], A["head"][1] - A["dy"]
    rx_, gy = A["root_x"], A["ground"] - A["dy"]
    box = A.get("back_box") or _shift_box(_union(A["face"], A["body"]), -A["dy"])
    rolled = rest_dyn(cam)
    inv = cairo.Matrix(*rolled)
    inv.invert()
    py = vy + vh * OTS_FG_Y

    def placed(px):
        # (px, py): the head centre on the finished (rolled) frame -> the stored pre-roll placement
        sx, sy = inv.transform_point(px, py)
        return (sx + sg * (rx_ - hx_), sy + sg * (gy - hy_), sg)

    def vis(px):
        sx, sy, _ = placed(px)
        m = then(M_(sg, 0, 0, sg, sx - sg * rx_, sy - sg * gy), rolled)
        return ots_visible_w(m, box, frame, cam.keystone)
    # the visible share grows as the head moves into the frame: bisection on the head's x
    span = (box[2] - box[0]) * sg + vw
    lo_, hi_ = (vx - span, vx + vw) if side < 0 else (vx, vx + vw + span)
    for _ in range(40):
        mid = (lo_ + hi_) / 2
        v = vis(mid)
        if (v < OTS_FG_W) == (side < 0):
            lo_ = mid
        else:
            hi_ = mid
    cam.fg[i] = placed((lo_ + hi_) / 2)
    cam.fg_side = side
    cam.fg_box = box
    cam.cull.discard(i)
    cam.cull_why.pop(i, None)


def _clip_poly(pts, rect):
    """Sutherland-Hodgman: the polygon pts clipped to the axis-aligned rect (x0, y0, x1, y1)."""
    def clip(pts, inside, cross):
        out = []
        for j, p in enumerate(pts):
            q = pts[j - 1]
            if inside(p):
                if not inside(q):
                    out.append(cross(q, p))
                out.append(p)
            elif inside(q):
                out.append(cross(q, p))
        return out

    def at_x(x):
        return lambda a, b: (x, a[1] + (b[1] - a[1]) * (x - a[0]) / ((b[0] - a[0]) or 1e-9))

    def at_y(y):
        return lambda a, b: (a[0] + (b[0] - a[0]) * (y - a[1]) / ((b[1] - a[1]) or 1e-9), y)
    x0, y0, x1, y1 = rect
    for inside, cross in ((lambda p: p[0] >= x0, at_x(x0)), (lambda p: p[0] <= x1, at_x(x1)),
                          (lambda p: p[1] >= y0, at_y(y0)), (lambda p: p[1] <= y1, at_y(y1))):
        if not pts:
            break
        pts = clip(pts, inside, cross)
    return pts


def ots_visible_w(m, box, frame, keystone=None, w=W, h=H):
    """Share of the frame width the over-the-shoulder foreground covers: its silhouette box (design) through m
    (and the keystone) as a polygon, clipped to the frame, x extent / frame width. Unlike the axis-aligned bounds of
    a rolled box, this does not grow under a dutch roll."""
    x0, y0, x1, y1 = box
    pts = [m.transform_point(x, y) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
    if keystone:
        pts = [(keystone_x(x, y, keystone[0], keystone[1], w, h), y) for x, y in pts]
    poly = _clip_poly(pts, frame)
    if len(poly) < 3:
        return 0.0
    xs = [p[0] for p in poly]
    return max(0.0, max(xs) - min(xs)) / max(1.0, frame[2] - frame[0])


def true_h(b, roll):
    """Height of an upright box whose rolled copy has the axis-aligned bounds b (a dutch angle grows the bounds)."""
    c, s_ = abs(math.cos(roll)), abs(math.sin(roll))
    if s_ < 1e-3 or abs(c * c - s_ * s_) < .2:
        return b[3] - b[1]
    return ((b[3] - b[1]) * c - (b[2] - b[0]) * s_) / (c * c - s_ * s_)


def state_dyn(cam, z, dx, dy):
    """The camera's dynamic transform at one state of its move (as Cam.dyn: zoom about Q and pan, then the roll)."""
    qx, qy = cam.Q
    return then(M_(z, 0, 0, z, qx * (1 - z) + dx, qy * (1 - z) + dy), rest_dyn(cam))


def band_eval(cam, SH, foc, zr, pdx, pdy):
    """-> (ok, worst): does the solved camera keep its size band (BANDS, as direction_check.size_metrics measures
    it) at every extreme state of its move? ok None for sizes without a face band (wide, ecu, insert, pov, split:
    their own rules hold them). worst: the metrics of the first failing state (or of the rest state)."""
    sz = cam.size
    if sz not in ("full", "medium", "close-up", "two-shot", "ots") or not foc:
        return None, None
    vx, vy, vw, vh = cam.vp
    lo, hi = BANDS[sz]["face"]
    roll = cam.roll or 0.0
    states = _move_states(cam, zr, pdx, pdy)
    tol = .002                          # a little inside the band: the drawn frames vary around the rest measure

    def through(ms, b, M):
        sb_ = box_through(then(cam.layer(ms["lam"]), M), b)
        return keystone_box(sb_, *cam.keystone) if cam.keystone else sb_

    def pt(ms, x, y, M):
        return then(cam.layer(ms["lam"]), M).transform_point(x, y)
    worst = None
    for z, dx, dy in states:
        M = state_dyn(cam, z, dx, dy)
        met, ok = {"z": round(z, 4), "dx": round(dx, 2)}, True
        for ms in (foc if sz == "two-shot" else foc[:1]):
            fb = through(ms, ms["face"], M)
            fh_ = true_h(fb, roll) / vh
            # the lower edges against the smallest sampled face (the union box is the largest)
            fu = ms["face"]
            mw, mh = ms.get("face_min") or (fu[2] - fu[0], fu[3] - fu[1])
            sh_ = mh / max(1.0, fu[3] - fu[1])
            cx, cy = (fu[0] + fu[2]) / 2, (fu[1] + fu[3]) / 2
            fbm = through(ms, (cx - mw / 2, cy - mh / 2, cx + mw / 2, cy + mh / 2), M)
            fhm = fh_ * sh_
            fw_ = (fbm[2] - fbm[0]) / vw
            human = ms["C"].get("kind", "human") == "human"
            lo, hi = face_band(sz, ms["C"], ms.get("cu_k", 1.0)) if sz in BAND_SCALED + ("close-up",) \
                else BANDS[sz]["face"]
            ok_f = lo + tol <= fhm and fh_ <= hi - tol
            if not human and sz in ("medium", "close-up"):
                ok_f = ok_f or (fhm >= lo * .8 + tol and fw_ >= .7 + tol and fh_ <= hi - tol)
            elif sz == "close-up" and not ok_f:
                ok_f = fhm >= lo * .85 + tol and fw_ >= .72 + tol and fh_ <= hi - tol
            if sz == "full":
                bb = through(ms, ms["body"], M)
                if not human:
                    fig = (bb[3] - bb[1]) / vh
                    ok_f = (ok_f or .30 <= fig <= .80) and bb[3] <= vy + vh + 1 and fb[1] >= vy + .05 * vh - 1
                else:
                    gb = through(ms, (ms["body"][0], ms["ground"] - 2.0, ms["body"][2], ms["ground"]), M)
                    ok_f = ok_f and gb[3] <= vy + vh + 1 and fb[1] >= vy + .05 * vh - 1
            if sz == "medium" and human:
                pel = pt(ms, ms["head"][0], ms["pelvis"], M)[1]
                kn = pt(ms, ms["head"][0], ms["knee"], M)[1]
                ok_f = ok_f and pel <= vy + vh + 1 and kn >= vy + vh - 1
            met.setdefault("face_h", []).append(round(fhm, 4))
            ok = ok and ok_f
        if sz == "ots" and getattr(cam, "fg", None):
            j = next(iter(cam.fg))
            sx, sy, sg = cam.fg[j]
            A = SH[j]
            rx_, gy = A["root_x"], A["ground"] - A["dy"]
            qx, qy = cam.Q
            mz = M_(z, 0, 0, z, qx * (1 - z) + dx, qy * (1 - z) + dy)
            m = then(then(M_(sg, 0, 0, sg, sx - sg * rx_, sy - sg * gy), mz), rest_dyn(cam))
            vwf = ots_visible_w(m, cam.fg_box, (vx, vy, vx + vw, vy + vh), cam.keystone)
            a_, b_ = BANDS["ots"]["fg_w"]
            met["fg_w"] = round(vwf, 4)
            ok = ok and a_ + tol <= vwf <= b_ - tol
        if worst is None or (not ok and worst.get("ok", True)):
            worst = dict(met, ok=ok)
        if not ok:
            return False, worst
    return True, worst

# ------------------------------------------------------------------ POV masks and split viewports
MASKS_GEOM = {"peephole": (360.0, 520.0, 300.0)}
PHONE_SCREEN = (100.0, 190.0, 520.0, 960.0)     # x, y, w, h (design)


def pov_viewport(mask):
    if mask == "phone":
        return PHONE_SCREEN
    return (0.0, 0.0, float(W), float(H))


def split_viewports(layout):
    g = SPLIT_GAP / 2
    if layout == "cols":
        return [(0.0, 0.0, W / 2 - g, float(H)), (W / 2 + g, 0.0, W / 2 - g, float(H))]
    return [(0.0, 0.0, float(W), SPLIT_ROW_Y - g), (0.0, SPLIT_ROW_Y + g, float(W), H - SPLIT_ROW_Y - g)]


def draw_pov_mask(c, mask, t, owner_C=None, wall="1c1a24"):
    """Screen-space overlay for a POV shot (design units)."""
    from .flat import rrect_path, ell_path, poly_path, fill_ink, src, line, INK, mix, darker
    if mask == "phone":
        x, y, w, h = PHONE_SCREEN
        dark = mix(wall, "000000", .72)
        c.save()
        c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        c.rectangle(-50, -50, W + 100, H + 100)
        rrect_path(c, x, y, w, h, 26)
        src(c, dark); c.fill()
        c.restore()
        c.save(); c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        rrect_path(c, x - 22, y - 60, w + 44, h + 130, 58)
        rrect_path(c, x, y, w, h, 26)
        src(c, "1e1f26"); c.fill()
        c.restore()
        rrect_path(c, x - 22, y - 60, w + 44, h + 130, 58); src(c, INK); c.set_line_width(4); c.stroke()
        rrect_path(c, x + w / 2 - 50, y - 36, 100, 14, 7); src(c, "0b0b10"); c.fill()        # earpiece / notch
        ell_path(c, x + w / 2, y + h + 36, 20, 20); src(c, "2c2e38"); c.fill()               # home button
        # status bar: recording dot, signal bars, battery (no text, no brand)
        rec = .5 + .5 * math.sin(t * 6)
        ell_path(c, x + 28, y + 26, 9, 9); src(c, mix("e8483a", "ffffff", .25 * rec)); c.fill()
        for k in range(4):
            c.rectangle(x + w - 120 + k * 9, y + 32 - 5 - k * 4, 6, 5 + k * 4); src(c, "ffffff", .85); c.fill()
        rrect_path(c, x + w - 72, y + 16, 40, 18, 4); src(c, "ffffff", .85); c.set_line_width(2.5); c.stroke()
        c.rectangle(x + w - 69, y + 19, 26, 12); src(c, "7ddc7a"); c.fill()
        # the owner's thumbs on the phone edges
        skin = (owner_C or {}).get("skin", "c48a62")
        for sx in (-1, 1):
            bx = x - 30 if sx < 0 else x + w + 30
            ell_path(c, bx, y + h * .78, 52, 90, sx * .35); fill_ink(c, skin, 4)
            ell_path(c, bx + sx * -26, y + h * .66, 24, 34, sx * .5); fill_ink(c, skin, 4)
    elif mask == "peephole":
        cx, cy, r = MASKS_GEOM["peephole"]
        c.save(); c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        c.rectangle(-50, -50, W + 100, H + 100); c.new_sub_path(); c.arc(cx, cy, r, 0, 2 * math.pi)
        src(c, "3b2418"); c.fill()
        c.restore()
        for rr, a in ((r, .55), (r * .93, .3), (r * .86, .14)):       # stepped lens darkening at the rim
            c.save(); c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            c.new_sub_path(); c.arc(cx, cy, r, 0, 2 * math.pi); c.new_sub_path(); c.arc(cx, cy, rr * .93, 0, 2 * math.pi)
            src(c, "000000", a); c.fill(); c.restore()
        c.new_sub_path(); c.arc(cx, cy, r + 10, 0, 2 * math.pi); src(c, "c9a54a"); c.set_line_width(20); c.stroke()
        c.new_sub_path(); c.arc(cx, cy, r + 21, 0, 2 * math.pi); src(c, INK); c.set_line_width(4); c.stroke()
        # wood grain on the door (outside the lens only)
        c.save(); c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        c.rectangle(-50, -50, W + 100, H + 100); c.new_sub_path(); c.arc(cx, cy, r + 30, 0, 2 * math.pi); c.clip()
        for k in range(9):
            yy = 80 + k * 140
            line(c, [(-20, yy), (240, yy + 30), (480, yy - 10), (740, yy + 25)], "2e1b11", 5)
        c.restore()
    elif mask == "doorway":
        jamb = "4a3424"
        for x0, x1 in ((-10, 96), (624, 730)):
            c.rectangle(x0, -10, x1 - x0, H + 20); src(c, jamb); c.fill()
        c.rectangle(-10, -10, W + 20, 120); src(c, jamb); c.fill()
        c.rectangle(96, 110, 14, H); src(c, darker(jamb, .7)); c.fill()
        c.rectangle(610, 110, 14, H); src(c, darker(jamb, .7)); c.fill()
        c.rectangle(96, 104, 528, 10); src(c, darker(jamb, .7)); c.fill()
        poly_path(c, [(624, 110), (720, 60), (720, H + 10), (624, H)]); src(c, "6b4b32"); c.fill()   # half-open door
        ell_path(c, 650, 700, 10, 10); src(c, "d8b84a"); c.fill()
    elif mask == "binoculars":
        c.save(); c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        c.rectangle(-50, -50, W + 100, H + 100)
        c.new_sub_path(); c.arc(250, 580, 230, 0, 2 * math.pi)
        c.new_sub_path(); c.arc(470, 580, 230, 0, 2 * math.pi)
        c.restore()
        c.save()
        c.rectangle(-50, -50, W + 100, H + 100)
        c.new_sub_path(); c.arc_negative(250, 580, 230, 2 * math.pi, 0)
        c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        c.restore()
        # union of two circles as the opening: draw the dark everywhere, then cut each circle via clipping
        c.save()
        c.new_path(); c.rectangle(-50, -50, W + 100, H + 100)
        c.new_sub_path(); c.arc(250, 580, 230, 0, 2 * math.pi)
        c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD); c.clip()
        c.new_path(); c.rectangle(-50, -50, W + 100, H + 100)
        c.new_sub_path(); c.arc(470, 580, 230, 0, 2 * math.pi)
        c.clip()
        src(c, "0c0c12"); c.paint()
        c.restore()
    elif mask == "keyhole":
        c.save(); c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        c.rectangle(-50, -50, W + 100, H + 100)
        c.new_sub_path(); c.arc(360, 470, 150, math.radians(112), math.radians(68) + 2 * math.pi)
        c.line_to(470, 900); c.line_to(250, 900); c.close_path()
        src(c, "15100d"); c.fill()
        c.restore()


def draw_split_divider(c, layout, col="ffcc33"):
    from .flat import src, INK
    g = SPLIT_GAP
    if layout == "cols":
        c.rectangle(W / 2 - g / 2 - 3, -10, g + 6, H + 20)
    else:
        c.rectangle(-10, SPLIT_ROW_Y - g / 2 - 3, W + 20, g + 6)
    src(c, INK); c.fill()
    if layout == "cols":
        c.rectangle(W / 2 - g / 2, -10, g, H + 20)
    else:
        c.rectangle(-10, SPLIT_ROW_Y - g / 2, W + 20, g)
    src(c, col); c.fill()


# ------------------------------------------------------------------ building a frame
def _pane_views(shot, view):
    """-> [(pane view, viewport, pane index, mask)] for the shot."""
    sp = spec(view)
    if sp["size"] == "split":
        s = view.get("split") or {}
        layout = s.get("layout", "rows") if isinstance(s, dict) else "rows"
        panes = (s.get("panes") if isinstance(s, dict) else s) or []
        vps = split_viewports(layout)
        out = []
        for j, (pv, vp) in enumerate(zip(panes[:2], vps)):
            v = dict(view)
            v.pop("split", None)
            for k_ in ("cast", "background", "bg", "props", "focus", "angle", "over"):
                if k_ in pv:
                    v[k_] = pv[k_]
                elif k_ in ("cast", "props", "focus", "over"):
                    v.pop(k_, None)
            v["size"] = pv.get("size", "close-up")
            if v["size"] == "split":
                v["size"] = "close-up"
            # phone calls face inward: the first pane looks right (and down), the second left (and up)
            inward = [1.0, .25] if j == 0 else [-1.0, -.25]
            cast = []
            for e in v.get("cast") or []:
                e = dict(e) if isinstance(e, dict) else {"who": e}
                e.setdefault("look", inward)
                cast.append(e)
            v["cast"] = cast
            out.append((v, vp, j, None))
        return out, layout
    pov = view.get("pov")
    mask, owner = None, None
    if sp["size"] == "pov":
        if isinstance(pov, dict):
            mask, owner = pov.get("mask", "none"), pov.get("of")
        elif isinstance(pov, str):
            mask = pov
        mask = mask or sp["alias"].get("pov") or "none"
        v = dict(view)
        cast = []
        for e in v.get("cast") or []:
            e = dict(e)
            if e.get("who") != owner:
                e.setdefault("look", "camera")
            cast.append(e)
        v["cast"] = cast
        return [(v, pov_viewport(mask), 0, (mask, owner))], None
    return [(view, (0.0, 0.0, float(W), float(H)), 0, None)], None


def _pane_cam(R, si, d, shot, view, vp, j, maskinfo, bgname, bgp, style):
    key = (si, j, round(float(d), 4))
    cache = R.setdefault("_framing", {})
    if key in cache:
        return cache[key]
    if "rev" in R:
        compat.use(R)               # the poses measured below follow this reel's engine revision (engine/compat.py)
    sp = spec(view)
    mask, owner = maskinfo if maskinfo else (None, None)
    if sp["angle"] == "top":
        from . import topview
        cam = topview.solve(R, shot, view, d, vp, bgname, bgp, sp, owner)
        cam.fps = R["out"].fps if R.get("out") else 30
        cache[key] = cam
        return cam
    rest = {}
    samples = {round(min(.35, d * .5), 4), round(d * .5, 4), round(max(0.0, d - .15), 4)}
    # a mood change overshoots its new pose (the body leans, a raised item swings out further) and dips back before
    # it (anticipation): the framing measures both extremes too (a medium's raised belan left the safe box at the
    # overshoot peak between the sampled times)
    from . import acting
    try:
        if compat.modern(R):
            samples.update(acting.extreme_times(shot, d, R))
    except Exception:
        pass
    # a sit / stand leans the body forward and down mid-action: the framing measures that lean too
    from . import contact
    for a in contact.actions(shot, d):
        if a["kind"] in ("sit", "stand") and 0.0 <= a["at"] < d:
            samples.update(round(min(d, a["at"] + a["dur"] * u), 4) for u in ACTION_LEAN_U)
    cr = camera.craft(R, si)
    if cr:
        # S3 (craft_version 2): an eased move is ahead of a linear one after mid-shot (and the pose keeps moving),
        # so the framing also measures the pose a quarter and three quarters in
        samples.update((round(d * .25, 4), round(d * .75, 4)))
    sg = shot.get("_seg")
    if sg:          # B1 cut planner: a piece is framed on the poses of its own stretch of the shot's clock
        a, dk = float(sg["t0"]), float(sg["d"])
        samples = {round(a + u, 4) for u in (min(.35, dk * .5), dk * .25, dk * .5, dk * .75, max(0.0, dk - .15))}
        # ... densely (every SEG_SAMPLE s): a piece starts mid-take, its acting is already moving at its first frame
        samples.update(round(a + k * SEG_SAMPLE, 4) for k in range(int(dk / SEG_SAMPLE) + 1))
        samples.update(round(a + x["at"] + x["dur"] * u, 4) for x in contact.actions(shot, d)
                       if x["kind"] in ("sit", "stand") for u in ACTION_LEAN_U if a <= x["at"] + x["dur"] * u <= a + dk)
    # Stage 0c roster: an action clip (`do:`, a clip verb) swings the arms out and up between the sampled times (a
    # raised hand left the top of a full shot mid-swing): the framing measures the clip's whole span too
    # (a cut-planner piece measures only the clip span inside its own stretch of the shot's clock)
    w0, w1 = (float(sg["t0"]), min(d, float(sg["t0"]) + float(sg["d"]))) if sg else (0.0, d)
    try:
        from . import clips as clips_mod
        for inst in clips_mod.instances(shot, d, R["out"].fps if R.get("out") else None):
            if inst.get("e") is None:
                continue
            a0, a1 = max(w0, inst["at"]), min(w1, inst["at"] + inst["dur"])
            n_ = int(min(CLIP_SAMPLES, max(2, math.ceil((a1 - a0) / CLIP_STEP))))
            samples.update(round(a0 + (a1 - a0) * j / n_, 4) for j in range(n_ + 1) if a1 > a0)
    except Exception:
        pass
    samples = sorted(samples)
    for ts in samples:
        for st in _stage(R, shot, view, ts, d, .3 if shot.get("speaker") else 0.0, bgname, bgp, style):
            ms = measure(st)
            if sp["size"] == "ots":
                ms["back_box"] = back_box(st)
            rest[st["i"]] = _merge(rest[st["i"]], ms) if st["i"] in rest else ms
    if cr:                              # S3 (craft_version 2 only): eased, drifting and aimed camera moves
        sp = dict(sp, _craft=cr)
    cam = solve(R, shot, view, d, vp, bgname, bgp, rest, sp, mask, owner)
    cam.fps = R["out"].fps if R.get("out") else 30
    cache[key] = cam
    return cam


def build_scene(c, R, si, t, d, m, tel=None, info=None):
    """Camera-framed counterpart of shots.build_scene for format-2 shots with size/angle. The context keeps the
    plain design-space scale; every layer carries its own camera transform (wall, floor, each character).
    info: a dict to receive the first pane's dynamic camera matrix ("dyn", design units; G12 extras)."""
    from . import shots as shots_mod, backgrounds, props as props_mod
    shot = R["shots"][si]
    preset = R["preset"]
    c.set_source_rgb(0, 0, 0); c.paint()
    view = shots_mod.phase_view(shot, t, d)
    panes, layout = _pane_views(shot, view)
    styles = preset.get("styles") or {}
    style = styles.get(shot.get("style")) if isinstance(styles, dict) else None
    layers, all_cast, recs = [], [], []
    for pv, vp, j, maskinfo in panes:
        bgname = pv.get("background") or shot.get("background") or preset["backgrounds"].get("default", "gradient")
        bgp = dict(pv.get("bg") or {})
        cam = _pane_cam(R, si, d, shot, pv, vp, j, maskinfo, bgname, bgp, style)
        if getattr(cam, "pic_shift", None) is not None:
            bgp["shift"] = cam.pic_shift                # Stage 0d: the camera pans the set to show its TV / photo
        L, cast, rec = _pane_layers(R, si, t, d, m, shot, pv, vp, j, cam, bgname, bgp, style)
        layers += L
        all_cast += cast
        recs.append((cam, cast, rec))
    first_cam = recs[0][0]
    if first_cam.mask:
        mask, owner = first_cam.mask, first_cam.owner
        oC = R["rigs"].get(owner) if owner else None
        bgn = view.get("background") or shot.get("background") or "classroom"
        from . import locations as _locs
        wall = _locs.wall_colour(bgn) or (bg2.CLASSROOM["wall"] if bgn == "classroom" else bg2.HOME["wall"]
                                          if bgn == "home" else "1c1a24")
        pv_ = view.get("pov") if isinstance(view.get("pov"), dict) else (shot.get("pov") if isinstance(
            shot.get("pov"), dict) else {})
        scr = pv_.get("screen")
        if mask == "phone" and (scr is not None or str(pv_.get("style", "")).lower() == "modern"):
            # Stage 0d: the generic modern smartphone (no home button, no logo) and its screen (engine/screens.py)
            from . import screens
            layers.append(("overlay", "pov-phone", lambda cc, sp=scr, ow=owner, oc=oC, wl=wall:
                           screens.draw_pov_phone(cc, sp, ow, oc, wl, t)))
        elif mask and mask != "none":
            layers.append(("overlay", f"pov-{mask}", lambda cc, mk=mask, oc=oC, wl=wall:
                           draw_pov_mask(cc, mk, t, oc, wl)))
    if layout:
        acc = ((preset.get("palette") or {}).get("accent") or "ffcc33")
        layers.append(("overlay", "split-divider", lambda cc: draw_split_divider(cc, layout, acc)))
    if tel is not None:
        _telemetry(c, tel, R, shot, view, recs, t, d, layout)
    if info is not None:
        info["dyn"] = cairo.Matrix(*recs[0][2]["dyn"]) if recs and recs[0][2].get("dyn") is not None \
            else cairo.Matrix()
    return view, layers, all_cast


def _wrap(fn, mat, clip):
    def draw(cc):
        cc.save()
        if clip is not None:
            cc.rectangle(*clip); cc.clip()
        cc.transform(mat)
        fn(cc)
        cc.restore()
    return draw


def _wrap_clip_floor(fn, mat, clip, stand, fill=None, bottom=None):
    def draw(cc):
        cc.save()
        if clip is not None:
            cc.rectangle(*clip); cc.clip()
        cc.transform(mat)
        cc.rectangle(-1e4, stand, 2e4, 2e5); cc.clip()
        fn(cc)
        if fill is not None and bottom is not None:     # the floor goes on past the drawn set (squashed views)
            cc.rectangle(-1e4, bottom - 2, 2e4, 2e5); flat.src(cc, fill); cc.fill()
        cc.restore()
    return draw


def _floor_colour(R, bgname, si=None):
    from . import locations as _locs
    if _locs.has(bgname):
        return _locs.floor_colour(bgname)
    P = dict(bg2.CLASSROOM if bgname == "classroom" else bg2.HOME if bgname == "home" else {})
    dr = R["preset"].get("direction") if isinstance(R["preset"].get("direction"), dict) else {}
    if bgname == "classroom" and isinstance(dr.get("palette"), dict):
        P.update(dr["palette"])
    return P.get("floor")


def _pane_layers(R, si, t, d, m, shot, view, vp, j, cam, bgname, bgp, style):
    from . import shots as shots_mod, backgrounds, props as props_mod
    if cam.view == "top":
        from . import topview
        return topview.layers(R, si, t, d, m, shot, view, vp, j, cam, bgname, bgp, style)
    preset = R["preset"]
    light = stage2.scene_light(shot, view, preset, bgname)
    rim_col = stage2.scene_rim(shot, view, preset, bgname, bg2.DARK)
    pal = backgrounds.palette_for(bgname, preset["backgrounds"].get("colors"), bgp.get("colors"), si, preset)
    cast = _stage(R, shot, view, t, d, m, bgname, bgp, style, cam)
    # S6 track camera: the tracked walker's offset from its mark; every layer is pre-shifted by its depth
    tr = cam.tracking()
    tdx = 0.0
    if tr:
        for st in cast:
            if st["i"] == tr["i"] and st.get("walk"):
                tdx = float(st["walk"]["dx"])
                break
    offs = None
    if tdx:
        dep = cam.layer_depths()
        offs = {"far": cam.depth_offset(dep["far"], tdx), "fan": cam.depth_offset(dep["fan"], tdx)}
        if cam.stand is not None:
            # G9: mg pieces stand on the floor: a piece at the stand line moves with the wall, one at the walker's
            # ground line with the walker (linear in between: the floor's own depth)
            offs["mg_lin"] = (float(cam.stand), float(tr["g"]), cam.depth_offset(tr["lam"], tdx))
    if getattr(cam, "set_offs", None):
        offs = dict(offs or {}, set=dict(cam.set_offs))
    from . import locations as locs
    if locs.has(bgname) and locs.image_layers(bgname):
        # G9 image plates are cover-fitted to everything this camera sees over the shot (engine/locations.image_fit)
        offs = dict(offs or {}, view=view_extent(cam, vp, d, 0.0, si))
    if bg2.has(bgname):
        pal2 = (preset.get("direction") or {}).get("palette") if isinstance(preset.get("direction"), dict) else None
        bgfn = lambda cc: bg2.draw(cc, bgname, t, d, bgp, pal2, pal, offs=offs)
    else:
        bgfn = lambda cc: backgrounds.draw_background(cc, bgname, t, d, bgp, pal, flat=True)
    dyn, _ = cam.dyn(t, d, m, si)
    clip = (vp[0], vp[1], vp[2], vp[3]) if (vp[2] < W - .5 or vp[3] < H - .5) else None
    wall_M = then(then(cam.truck(cam.lam_w, tdx), cam.layer(cam.lam_w, cam.shift_w)), dyn)
    out = [("bg", bgname, _wrap(bgfn, wall_M, clip))]
    floor_M = None
    if cam.stand is not None and (abs(cam.Rh - 1) > 1e-6 or tr):
        floor_M = then(then(cam.floor_truck(tdx), cam.floor_layer()), dyn)
        out.append(("bg", bgname + ":floor", _wrap_clip_floor(bgfn, floor_M, clip, cam.stand,
                                                              cam.floor_fill, cam.ext[3])))
    shown, absent = [], []
    for st in cast:
        lam_c = st["k"] / stage2.K0
        st["_M"] = then(then(cam.truck(lam_c, tdx), cam.char_static(st)), dyn)
        if cam.fg and st["i"] in cam.fg and st["i"] not in cam.cull:
            # over-the-shoulder foreground: seen from behind, arms relaxed, nothing in the hands (posed before the
            # eyelines are aimed, so the subject looks at the head as drawn)
            as_back(st)
    # S8/S9: contact points are exact on screen: every hand target goes back through its own character's matrix
    from . import contact
    if any(contact._acts(shot, d)) or any((s_.get("entry") or {}).get("seated") for s_ in cast):
        contact.apply(cast, shot, t, d, R, framed=True)
    # G9 hold-rail: the location's strap rings, rails and poles go to each holder's rig units (through the wall
    # matrix the set is drawn with, then the holder's own matrix), so the fist closes exactly on a drawn ring
    holders = [s_ for s_ in cast if s_["C"]["kind"] == "human" and "hold-rail" in
               (s_.get("gesture"), s_.get("act_gesture"), (s_.get("act_from") or {}).get("gesture"))]
    grip_rec = None
    if holders:
        grab, gfeats = grip_points(holders, bgname, bgp, offs, wall_M, vp, t, d)
        grip_rec = {"grab": grab, "feats": gfeats}
        if grab:
            offs = dict(offs or {}, grab=grab)          # read by bgfn when the set is drawn (late binding)
    # S7: pupils and head pitch aimed on screen (each character has its own depth matrix); framed-out characters
    # keep their place in the world, so a look at them still points where they stand
    stage2.aim(cast, lambda s_: s_.get("_M"))
    for st in cast:
        if st["i"] in cam.cull:
            absent.append(_absent_rec(st, cam.cull_why.get(st["i"], "framed-out"), j))
            continue
        sh, hd = st["show"]
        if not active(sh, hd, t, d):
            absent.append(_absent_rec(st, "not-on-stage", j))
            continue
        lam_c = st["k"] / stage2.K0
        st["pane"] = j
        if tr and st.get("walk"):
            # a walker the camera keeps on screen (the tracked one, a walker beside it) is not "entering"
            rel = float(st["walk"]["dx"]) - tdx * lam_c / tr["lam"]
            if abs(rel) * cam.m(lam_c) < 2.0:
                st["entering"] = False
        shown.append(st)
    # an over-the-shoulder foreground is drawn last; a cast `back: true` figure (Stage 0c) stands in the scene
    fg_ = [s for s in shown if s.get("back") and not s.get("back_cast")]
    order = stage2.draw_order([s for s in shown if s not in fg_]) + fg_
    subj = then(cam.truck(cam.lam_s, tdx), cam.layer(cam.lam_s, (cam.g_s - cam.A[1]) * (cam.Rh - 1)))
    plist = list(view.get("props") or [])
    by_id = {}
    for st in shown:
        by_id.setdefault(st["who"], st)
    ctx = {"cast": by_id, "figs": R["figs"], "mouth": m, "speaker": shot.get("speaker"), "flat": True}
    for k_, p in enumerate(plist):
        if props_mod.prop_layer(p) == "back" and active(p.get("start"), p.get("end"), t, d):
            out.append(("prop", f"{p.get('name')}#{k_}", _wrap(lambda cc, p=p: props_mod.draw_prop(cc, p, t, d, ctx),
                                                              then(subj, dyn), clip)))
    floor_line = cam.stand
    shadowed = [s for s in order if (not s.get("back") or s.get("back_cast"))
                and stage2.shadow_for(s, view, floor_line) is not None]
    if shadowed:
        def draw_sh(cc, sts=tuple(shadowed)):
            for st in sts:
                shc = stage2.shadow_for(st, view, floor_line)
                cc.save(); cc.transform(st["_M"])
                C, k = st["C"], st["k"]
                x, ground = st["root"]
                pose, J = stage2.posed(st)
                cc.translate(x, ground); cc.scale(k, k)
                rig.draw_shadow(cc, C, J, pose, light, shc)
                cc.restore()
        out.append(("shadow", "floor" if j == 0 else f"floor{j}", _wrap(draw_sh, M_(), clip)))
    def char_fn(st, parts=("far", "body", "near")):
        mag = math.sqrt(abs(st["_M"].xx * st["_M"].yy - st["_M"].xy * st["_M"].yx))

        def draw_ch(cc, st=st, mag=mag, parts=parts):
            op = st["opacity"]
            if op < 1:
                cc.save(); cc.push_group()
            stage2.draw_character(cc, st, light, rim_col, ink_k=st["k"] * mag, parts=parts)
            if op < 1:
                cc.pop_group_to_source(); cc.paint_with_alpha(max(0.0, op)); cc.restore()
        return _wrap(draw_ch, st["_M"], clip)
    if stage2.has_contact_layers(order):
        from . import contact

        def lw_of(st):
            return flat.ink_width(st["k"] * math.sqrt(abs(st["_M"].xx * st["_M"].yy - st["_M"].xy * st["_M"].yx)))
        sfx = f"@{j}" if j else ""
        for kind_, key_, fn_ in contact.layers_for(order, lw_of, char_fn):
            out.append((kind_, key_ + sfx, fn_ if kind_ == "char" else _wrap(fn_, M_(), clip)))
    else:
        for st in order:
            out.append(("char", f"{st['who']}#{st['i']}" + (f"@{j}" if j else ""), char_fn(st)))
    for k_, p in enumerate(plist):
        if props_mod.prop_layer(p) == "front" and active(p.get("start"), p.get("end"), t, d):
            out.append(("prop", f"{p.get('name')}#{k_}", _wrap(lambda cc, p=p: props_mod.draw_prop(cc, p, t, d, ctx),
                                                              then(subj, dyn), clip)))
    from . import locations as locs
    loc_rec = None
    fgM = None
    if locs.has(bgname):
        # G9: the location's foreground layer (desk edge, pole, branch): in front of the cast, blurred, screen
        # anchored with depth parallax on camera moves; never in inserts, ECUs, POVs, OTS or split panes
        fgd = (locs.get(bgname)["layers"].get("fg") or {}).get("depth", 1.35)
        if locs.has_fg(bgname, spec(view)["size"], bgp) and not layout_pane(vp):
            z = cam.zoom_at(t, d)
            mv_dx = dyn.x0 - (cam.Q[0] * (1 - z)) if not cam.roll else 0.0
            mv_dy = dyn.y0 - (cam.Q[1] * (1 - z)) if not cam.roll else 0.0
            trk = 0.0
            if tdx and tr:
                trk = -tdx * cam.m(tr["lam"]) * fgd
            fgM = locs.fg_matrix(M_(), z, mv_dx, mv_dy, cam.roll, cam.rc, fgd, trk)
            out.append(("fg", f"{bgname}:fg", _wrap(lambda cc, M=fgM: locs.draw_fg(cc, bgname, t, d, bgp, then(M, cc.get_matrix())), M_(), clip)))
        loc_rec = {"id": locs.get(bgname)["id"], "wall_M": wall_M, "life": locs.life_state(bgname, t)}
    return out, shown, {"dyn": dyn, "subj": then(subj, dyn), "absent": absent, "wall_M": wall_M,
                        "mv": cam.move_state(t, d, m, si),
                        "floor_M": floor_M, "tdx": tdx, "loc": loc_rec, "grip": grip_rec, "fg_M": fgM}


def view_extent(cam, vp, d, m=0.0, si=0, n=9):
    """The wall layer's design rect the camera sees over the whole shot: the viewport corners taken back through the
    wall matrix at n moments of the camera move (zooms, pans, punches, roll). The same for every frame of a shot,
    so what is fitted to it does not breathe. A track camera's truck is left out (it pans past: the plates mirror
    on, engine/locations._image_layer)."""
    vx, vy, vw, vh = vp
    xs, ys = [], []
    for i in range(n):
        tt = d * i / (n - 1) if d > 0 else 0.0
        dyn, _ = cam.dyn(tt, d, m, si)
        M = then(cam.layer(cam.lam_w, cam.shift_w), dyn)
        inv = cairo.Matrix(*M)
        inv.invert()
        for px_, py_ in ((vx, vy), (vx + vw, vy), (vx, vy + vh), (vx + vw, vy + vh)):
            q = inv.transform_point(px_, py_)
            xs.append(q[0]); ys.append(q[1])
    return (round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2))


def grip_points(holders, bgname, bgp, offs, wall_M, vp, t, d):
    """G9 hold-rail: st["grips"] = the location's grip features (engine/locations.grips) in each holder's rig units,
    plus `top` (just above the frame, for an own strap when nothing is in reach). A set with no fixtures (or a legacy
    background) still gets `top`, so the raised fist always holds something. Holders are posed in turn (each one's
    strap is taken); -> {strap id: angle the strap is pulled to, or None when a holder's own strap replaces it}
    for the set's drawing (offs["grab"], engine/pieces.handrail_straps)."""
    from . import locations as locs, contact
    g = locs.grips(bgname, t, d, bgp, offs) if locs.has(bgname) else None
    feats = (g or {}).get("feats") or []
    col = (g or {}).get("strap_col") or "e8b0a8"
    grab = {}
    for st in holders:
        M = st["_M"]

        def rig_pt(x, y, M=M, st=st):
            return contact._rig(st, wall_M.transform_point(x, y), M)
        out = []
        for f in feats:
            if f[0] == "strap":
                if f[5] in grab:
                    continue                     # someone else holds this one
                p0 = rig_pt(f[1], f[2])
                p1 = rig_pt(f[1], f[2] + f[3])
                L = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
                phi = math.atan2(-(p1[0] - p0[0]), p1[1] - p0[1])      # 0 unless the two matrices differ in roll
                out.append(("strap", round(p0[0], 3), round(p0[1], 3), round(L, 3), round(f[4] + phi, 5), f[5],
                            round(phi, 5)))
            else:
                out.append((f[0],) + tuple(round(v, 3) for v in rig_pt(f[1], f[2]) + rig_pt(f[3], f[4])))
        top = contact._rig(st, (M.transform_point(*st["root"])[0], vp[1] - 30.0), M)[1]
        st["grips"] = {"feats": tuple(out), "top": round(top, 3), "strap_col": col}
        pose, _ = stage2.posed(st)
        gs = pose.get("grip_strap")
        if gs is not None:
            grab[gs[0]] = gs[1]
    return grab, feats


def grip_telemetry(shown, grip_rec, WM, base, ks=None):
    """Contact records (type "held", checked like a held object: <= contact_gate.GRIP_TOL px) of every hold-rail
    fist, against the grip point computed independently from the location (wall matrix WM, output px): the drawn
    ring of the strap it pulled, the nearest point of the rail / pole, or for an own strap its top on the rail."""
    out = []
    feats = (grip_rec or {}).get("feats") or []
    grab = (grip_rec or {}).get("grab") or {}

    def px(p):
        q = WM.transform_point(*p)
        return ks(*q) if ks else q

    def seg_d(h, f):
        a, b = px((f[1], f[2])), px((f[3], f[4]))
        vx, vy = b[0] - a[0], b[1] - a[1]
        L2 = vx * vx + vy * vy
        u = 0.0 if L2 < 1e-9 else max(0.0, min(1.0, ((h[0] - a[0]) * vx + (h[1] - a[1]) * vy) / L2))
        q = (a[0] + vx * u, a[1] + vy * u)
        return math.hypot(h[0] - q[0], h[1] - q[1]), q
    for st in shown:
        if st["C"]["kind"] != "human":
            continue
        pose, J = stage2.posed(st)
        ga = pose.get("grip_at")
        if not ga:
            continue
        side = next(iter(ga))
        x, g = st["root"]
        k_ = st["k"]
        Mo = then(st["_M"], base)

        def cpx(p, Mo=Mo, x=x, g=g, k_=k_):
            q = Mo.transform_point(x + p[0] * k_, g + p[1] * k_)
            return ks(*q) if ks else q
        hand = cpx(J["hand"][side])
        rec = {"type": "held", "who": [st["who"]], "holders": [st["who"]], "pane": st.get("pane", 0)}
        gs = pose.get("grip_strap")
        if (pose.get("strap") or {}).get("top") is not None:
            # own strap: its ring is drawn round the fist; the strap's top must be on the rail (or above the frame)
            top = cpx((J["hand"][side][0], pose["strap"]["top"]))
            bars = [f for f in feats if f[0] == "bar"]
            d_, q = min((seg_d(top, f) for f in bars), default=(0.0, top), key=lambda r: r[0])
            rec.update(item="own-strap", grips=[{"who": st["who"], "hand": _r2(top), "grip": _r2(q), "d": round(d_, 3)}])
        elif gs is not None:
            f = next((f for f in feats if f[0] == "strap" and f[5] == gs[0]), None)
            if f is None:
                continue
            a = gs[1]
            ring = px((f[1] - f[3] * math.sin(a), f[2] + f[3] * math.cos(a)))
            rec.update(item="strap", grips=[{"who": st["who"], "hand": _r2(hand), "grip": _r2(ring),
                                             "d": round(math.hypot(hand[0] - ring[0], hand[1] - ring[1]), 3)}])
        else:
            segs = [f for f in feats if f[0] in ("bar", "pole")]
            if not segs:
                continue
            d_, q = min((seg_d(hand, f) for f in segs), key=lambda r: r[0])
            rec.update(item="rail", grips=[{"who": st["who"], "hand": _r2(hand), "grip": _r2(q), "d": round(d_, 3)}])
        out.append(rec)
    return out


def _r2(p):
    return [round(float(p[0]), 2), round(float(p[1]), 2)]


def layout_pane(vp):
    """True for a split-screen pane (a viewport smaller than the frame)."""
    return vp[2] < W - .5 or vp[3] < H - .5


def _absent_rec(st, why, pane):
    """Telemetry record of a cast member the shot does not draw, with the reason (direction check cast_visibility):
    pov-owner (the POV's owner is the camera), too-near (behind the lens), framed-out (the size frames the subject
    and this character could not be fully in or fully out), not-on-stage (before its entrance / after its exit)."""
    r = {"id": st["who"], "i": st["i"], "why": why, "mood": st.get("mood"), "pane": pane}
    if st.get("held_item"):
        r["held"] = st["held_item"] if isinstance(st["held_item"], str) else str(st["held_item"])
    if st.get("gesture") and st.get("gesture") not in ("none",):
        r["gesture"] = st.get("gesture")
    return r


# ------------------------------------------------------------------ telemetry
def _out(tel):
    return float(tel.get("_scale", 1.0)), tel.get("_size", (W, H))


def _ks_px(b, cam, k):
    if not cam.keystone:
        return b
    a, mode = cam.keystone
    return keystone_box(b, a, mode, W * k, H * k)


def _telemetry(c, tel, R, shot, view, recs, t, d, layout):
    k, (tw, th) = _out(tel)
    base = M_(k, 0, 0, k, 0, 0)
    if tel.get("_match") is not None:            # S14: a match cut's constant reframing (design space)
        base = then(M_(*tel["_match"]), base)
    cam0, _, rec0 = recs[0]
    focus_M = then(rec0["subj"], base)
    sp = spec(view)
    rec = tel_mod.camera_record(focus_M, k, tw, th, 1.0, _move_spec(shot)["move"])
    z = cam0.zoom_at(t, d) if cam0.view != "top" else 1.0
    rec["zoom"] = round(float(cam0.mag * z), 4)
    if rec0.get("mv") is not None:
        rec["mv"] = [round(float(v), 5) for v in rec0["mv"]]
        if cam0.move.get("move") == "snap-zoom-out" and rec0["mv"][0] > 1.001:
            rec["snap"] = True          # S13: the snap zoom out's tight start (crops the frame on purpose)
    rec["mag"] = round(float(cam0.mag), 4)
    rec["roll"] = round(float(cam0.roll), 4)
    rec["view"] = cam0.view
    rec["size"] = sp["size"]
    rec["angle"] = sp["angle"]
    rec["framing"] = "camera"
    rec["dolly"] = round(float(cam0.dolly), 4)
    rec["focus"] = [list(cm.focus) for cm, _, _ in recs] if len(recs) > 1 else list(cam0.focus)
    if getattr(cam0, "move_fit", None):
        rec["move_fit"] = dict(cam0.move_fit)
    if getattr(cam0, "aim_eye", None) is not None:      # S3 (craft_version 2 only): the aimed move's plan
        rec["aim"] = {"eye": round(float(cam0.aim_eye), 4), "pull": cam0.aim_pull, "aimed": cam0.Qz is not None}
    rec["height"] = round(float(cam0.Rh), 4) if cam0.view != "top" else None
    def horizon(cm, pr):
        if cm.view == "top" or getattr(cm, "horizon", None) is None:
            return None
        dyn = pr["dyn"]
        # horizon line after the camera move: transform two points of y = O.y through the dynamic part, read it
        # at the viewport's centre column
        p0 = dyn.transform_point(-1000.0, cm.O[1])
        p1 = dyn.transform_point(1000.0, cm.O[1])
        cx = cm.vp[0] + cm.vp[2] / 2
        hy = p0[1] + (p1[1] - p0[1]) * (cx - p0[0]) / ((p1[0] - p0[0]) or 1e-6)
        return tel_mod.r1(hy * k)
    rec["horizon"] = horizon(cam0, rec0)
    if len(recs) > 1:
        rec["horizons"] = [horizon(cm, pr) for cm, _, pr in recs]
    if rec["horizon"] is not None and abs(rec0["dyn"].yx) > 1e-9:
        # a rolled horizon (dutch): its slope on screen, read from the viewport centre column
        dyn = rec0["dyn"]
        rec["horizon_slope"] = round(float(dyn.yx / dyn.xx), 5) if abs(dyn.xx) > 1e-9 else None
    rec["keystone"] = [cam0.keystone[0], cam0.keystone[1]] if cam0.keystone else None
    rec["pov"] = cam0.mask[0] if isinstance(cam0.mask, tuple) else cam0.mask
    if layout or (cam0.mask and cam0.mask == "phone"):
        rec["viewports"] = [[tel_mod.r1(v * k) for v in (cm.vp[0], cm.vp[1], cm.vp[0] + cm.vp[2], cm.vp[1] + cm.vp[3])]
                            for cm, _, _ in recs]
    if layout:
        rec["split"] = layout
    tel["cam"] = rec
    lr = rec0.get("loc")
    if lr:
        # G9: the location's id, background life state and its must_show / detail pieces on screen (px boxes)
        from . import locations as locs
        WM = then(lr["wall_M"], base)
        L_ = locs.get(lr["id"])
        boxes = {}
        for nm, b in (locs.details(lr["id"]) or {}).items():
            if L_ and (nm in L_["must_show"] or nm in L_["details"]):
                boxes[nm] = tel_mod.box_r(tel_mod.matrix_box(WM, b))
        tel["loc"] = {"id": lr["id"], "life": lr["life"], "boxes": boxes, "must_show": list(L_["must_show"]) if L_ else []}
    chars, objs = [], []
    for j_, (cam, shown, prec) in enumerate(recs):
        vx, vy, vw, vh = cam.vp
        frame_px = (vx * k, vy * k, (vx + vw) * k, (vy + vh) * k)
        n_chars = len(chars)
        for st in shown:
            if cam.view == "top":
                from . import topview
                chars.append(topview.char_record(st, cam, base, k, prec))
                continue
            Mo = then(st["_M"], base)
            a = stage2.anchors_for(st)

            def bx(b):
                return _ks_px(tel_mod.matrix_box(Mo, b), cam, k)
            face = bx(a["face"])
            ch = {"id": st["who"], "i": st["i"], "face": tel_mod.box_r(face), "face_layout": tel_mod.box_r(face),
                  "body": tel_mod.box_r(bx(a["body"])), "hands": [tel_mod.box_r(bx(h)) for h in a["hands"]],
                  "feet": [tel_mod.box_r(bx(h)) for h in a["feet"]], "mood": st["mood"], "gesture": a["gesture"],
                  "look": [round(float(v), 3) for v in (st["look"] or (0.0, 0.0))],
                  "mouth": round(float(st["mouth"]), 3), "talk": bool(st["talking"]), "enter": bool(st.get("entering")),
                  "opacity": round(float(st["opacity"]), 3), "facing": round(float(st["f"]), 3),
                  "ht": round(float(st["ht"]), 3),
                  "height": st["C"]["height"], "rig": tel_mod.rig_out(Mo, a["rig"]),
                  "ground": tel_mod.r1(Mo.transform_point(st["root"][0], st["root"][1])[1]), "pane": st.get("pane", 0)}
            if st.get("floor") is not None and (not st.get("back") or st.get("back_cast")):
                fl = then(prec.get("floor_M") or prec.get("wall_M") or
                          then(cam.layer(cam.lam_w, cam.shift_w), prec["dyn"]), base)
                fy_ = fl.transform_point(st["root"][0], st["floor"])[1]
                if getattr(cam, "set_dy", 0.0):
                    # a set cheated up / down for a close shot (clear_lines; no feet in the frame): the floor the
                    # character stands on in the world is the uncheated one
                    W1 = then(then(cam.layer(cam.lam_w, cam.shift_w), prec["dyn"]), base)
                    W0 = then(then(cam.layer(cam.lam_w, cam.shift_w - cam.set_dy), prec["dyn"]), base)
                    fy_ -= W1.transform_point(st["root"][0], st["floor"])[1] - \
                        W0.transform_point(st["root"][0], st["floor"])[1]
                ch["floor"] = tel_mod.r1(fy_)
            else:
                ch["floor"] = None
            ks = None
            if cam.keystone:
                def ks(x_, y_, cam=cam):
                    b_ = _ks_px((x_, y_, x_, y_), cam, k)
                    return (b_[0] + b_[2]) / 2, (b_[1] + b_[3]) / 2
            ch.update(stage2.look_record(st, Mo, ks))
            wr = stage2.walk_record(st, Mo)
            if wr is not None:
                if prec.get("floor_M") is not None and not wr["glide"]:
                    # each planted foot against the floor drawn under it: screen x of the ankle's ground point
                    # through the character's layer minus the same design point through the floor layer (a foot
                    # that keeps its place on the floor keeps this constant)
                    flM = then(prec["floor_M"], base)
                    gy = st["root"][1]
                    wr["floor_gap"] = [tel_mod.r1(Mo.transform_point(x, gy)[0] - flM.transform_point(x, gy)[0])
                                       for x in wr["foot_x"]]
                ch["walk"] = wr
            if st.get("back_cast"):
                ch["back"] = True               # Stage 0c: a back view standing in the scene (not a foreground)
            elif st.get("back"):
                ch["back"] = True
                ch["fg"] = True
                # the silhouette (back of the head and the shoulders) as drawn, clipped to the frame as a polygon
                # (the axis-aligned bounds of a rolled box would overstate it under a dutch roll)
                ch["visible_w"] = round(ots_visible_w(Mo, _union(a["face"], a["body"]), frame_px, cam.keystone,
                                                      W * k, H * k), 4)
            if _outside(face, frame_px):
                ch["offscreen"] = True
            if st["who"] in cam.focus:
                ch["focus"] = True
                ms = measure(st)
                ox, oy = st["eoff"]
                e = ms["eyes"]
                ch["eyes"] = tel_mod.box_r(bx((e[0] + ox, e[1] + oy, e[2] + ox, e[3] + oy)))
                key = _key_box(st, cam, a)
                if key is not None:
                    ch["key"] = tel_mod.box_r(bx(key))
            chars.append(ch)
            for i_, (name, b) in enumerate(a["held"]):
                objs.append({"id": name, "kind": "held", "box": tel_mod.box_r(bx(b)), "holder": st["who"],
                             "pane": st.get("pane", 0)})
                if i_ in (a.get("held_key") or {}):
                    objs[-1]["key_box"] = tel_mod.box_r(bx(a["held_key"][i_]))   # a hanging item's grip end
                if name == "scroll" and a.get("page_text"):
                    # G15: the key action of an open page is its writing (key_action_safe checks this box)
                    objs[-1]["key_box"] = tel_mod.box_r(bx(a["page_text"]))
        if getattr(cam, "placed", None) and cam.view != "top" and prec.get("wall_M") is not None:
            # Props stage: the items the shot set on the location (frame_placed), where they are drawn, and the
            # share of each in the picture: inside the frame, clear of the fg layer and of every face
            Mw = then(prec["wall_M"], base)
            ells = [((f_[0] + f_[2]) / 2, (f_[1] + f_[3]) / 2, (f_[2] - f_[0]) / 2, (f_[3] - f_[1]) / 2)
                    for f_ in (c_.get("face") for c_ in chars[n_chars:]) if f_]
            covers = []
            if prec.get("fg_M") is not None:
                from . import locations as locs
                Mf = then(prec["fg_M"], base)
                covers += [_ks_px(tel_mod.matrix_box(Mf, b), cam, k) for b in locs.fg_boxes(cam.bg)]
            for r in cam.placed:
                b, dx = r["box"], r["k"] * r["shift"]
                pb = _ks_px(tel_mod.matrix_box(Mw, (b[0] + dx, b[1], b[2] + dx, b[3])), cam, k)
                ix = max(0.0, min(pb[2], frame_px[2]) - max(pb[0], frame_px[0]))
                iy = max(0.0, min(pb[3], frame_px[3]) - max(pb[1], frame_px[1]))
                area = max(1e-6, (pb[2] - pb[0]) * (pb[3] - pb[1]))
                seen = ix * iy / area * _placed_seen((max(pb[0], frame_px[0]), max(pb[1], frame_px[1]),
                                                      min(pb[2], frame_px[2]), min(pb[3], frame_px[3])),
                                                     covers, ells) if ix * iy > 0 else 0.0
                objs.append({"id": r["id"], "kind": "placed", "on": r["on"], "box": tel_mod.box_r(pb),
                             "holder": None, "pane": j_, "seen": round(float(seen), 3),
                             "why": getattr(cam, "place_why", None)})
        if cam.detail and cam.view != "top":
            dd = bg2.detail_box(cam.bg, cam.detail)
            if dd is not None:
                Md = then(prec.get("wall_M") or then(cam.layer(cam.lam_w, cam.shift_w), prec["dyn"]), base)
                objs.append({"id": cam.detail, "kind": "detail", "box": tel_mod.box_r(_ks_px(tel_mod.matrix_box(Md, dd),
                                                                                           cam, k)),
                             "holder": None, "focus": True})
    tel["chars"] = chars
    tel["objs"] = objs
    # S8/S9 contacts (handshake clasp, hand-off grips and holders, hug hands, sit / stand pelvis)
    from . import contact
    cts = []
    for cam, shown, prec in recs:
        if cam.view == "top":
            continue
        ks = None
        if cam.keystone:
            def ks(x_, y_, cam=cam):
                b_ = _ks_px((x_, y_, x_, y_), cam, k)
                return (b_[0] + b_[2]) / 2, (b_[1] + b_[3]) / 2
        cts += contact.telemetry(shown, base, ks, M_of=lambda s_: s_.get("_M"))
        if prec.get("grip") and prec.get("wall_M") is not None:
            cts += grip_telemetry(shown, prec["grip"], then(prec["wall_M"], base), base, ks)   # G9 hold-rail
    if cts:
        tel["contacts"] = cts
    # S7 set-piece clearance: every clearance piece on screen (direction check set_clear)
    sets = []
    for j_, (cam, shown, prec) in enumerate(recs):
        if cam.view == "top" or not getattr(cam, "set_pieces", None) or prec.get("wall_M") is None:
            continue
        Mw = then(prec["wall_M"], base)
        tdx = prec.get("tdx") or 0.0
        par = cam.depth_offset(cam.layer_depths()["fan"], tdx) if tdx else 0.0
        offs = cam.set_offs or {}
        for pc in cam.set_pieces:
            dx = offs.get(pc["id"], 0.0)
            r = {"id": pc["id"], "kind": pc["kind"], "avoid": pc["avoid"], "pane": j_}
            if dx is None:
                r["hidden"] = True
                r["why"] = (cam.set_why or {}).get(pc["id"])
            else:
                b = pc["box"]
                dx_ = dx + (par if pc["layer"] == "fan" else 0.0)
                r["box"] = tel_mod.box_r(_ks_px(tel_mod.matrix_box(Mw, (b[0] + dx_, b[1], b[2] + dx_, b[3])), cam, k))
                if dx:
                    r["cheat"] = round(float(dx), 2)
            sets.append(r)
    if sets:
        tel["set"] = sets
    # S7 strong set lines (clear_lines): each line's drawn band on screen (two points along each edge)
    lines = []
    for j_, (cam, shown, prec) in enumerate(recs):
        if cam.view == "top" or not getattr(cam, "lines", None) or prec.get("wall_M") is None:
            continue
        Mw = then(prec["wall_M"], base)
        for ln in cam.lines:
            r = {"id": ln["id"], "pane": j_,
                 "e0": [tel_mod.r1(v) for p_ in (Mw.transform_point(-1400.0, ln["y0"]),
                                                 Mw.transform_point(2200.0, ln["y0"])) for v in p_],
                 "e1": [tel_mod.r1(v) for p_ in (Mw.transform_point(-1400.0, ln["y1"]),
                                                 Mw.transform_point(2200.0, ln["y1"])) for v in p_]}
            if cam.line_why:
                r["why"] = cam.line_why
            if cam.set_dy:
                r["cheat_y"] = round(float(cam.set_dy), 2)
            lines.append(r)
    if lines:
        tel["set_lines"] = lines
    ev = []
    for cam, shown, prec in recs:
        if cam.view != "top":
            ev += stage2.frame_events(shown, t, R["out"].fps if R.get("out") else 30,
                                      lambda st: then(st["_M"], base))
    if ev:
        tel["events"] = ev
    tr = cam0.tracking() if cam0.view != "top" else None
    if tr:
        dx = rec0.get("tdx", 0.0)
        mt = cam0.m(tr["lam"])
        rec["track"] = {"who": tr["who"], "i": tr["i"], "dx": round(float(dx), 3), "lam": round(float(tr["lam"]), 5),
                        "px_per_unit": round(float(mt * k), 5),
                        # screen shift (output px) of each set layer since the walker's mark, and its depth factor:
                        # the layer's scroll / the walker's own screen speed = lam m(lam) / (lam_t m(lam_t))
                        "layers": {n: {"shift": round(float(-dx * lam * cam0.m(lam) / tr["lam"] * k), 3),
                                       "factor": round(float(lam * cam0.m(lam) / (tr["lam"] * mt)), 5)}
                                   for n, lam in cam0.layer_depths().items()}}
    absent = [a for _, _, pr in recs for a in pr.get("absent", [])]
    rec["absent"] = absent
    rec["cull"] = sorted({a["id"] for a in absent if a["why"] != "not-on-stage"})
    tel["fx"] = [e.get("name") for e in (view.get("effects") or [])
                 if e.get("name") and active(e.get("start"), e.get("end"), t, d)]


def _key_box(st, cam, a):
    """Feature box an ECU or insert frames, for the safe-box check and the size band (design space)."""
    if cam.size not in ("ecu", "insert"):
        return None
    ms = measure(st)
    ox, oy = st["eoff"]
    part = cam.part or ("eyes" if cam.size == "ecu" else None)
    sb, kind = _subject_box(cam.size, [ms], part, None)
    if kind == "item" and cam.size == "insert" and ms.get("page_text") and sb == ms["held"][0]:
        sb = ms["page_text"]                # G15: a page's key feature is its writing (the rollers may reach the edges)
    elif kind == "item" and cam.size == "insert" and ms.get("phone_screen") and sb == ms["held"][0]:
        sb = ms["phone_screen"]             # Stage 0d: a phone held screen-out: the phone (the hands may leave the frame)
    return (sb[0] + ox, sb[1] + oy, sb[2] + ox, sb[3] + oy)


# ------------------------------------------------------------------ post-processing (keystone)
def post_frame(surf, R, si, t, d):
    """Keystone warp of the finished scene (low/high angle) on an output surface. No-op for other shots."""
    cam = frame_cam(R, si)
    if cam is None or not cam.keystone:
        return
    from .shots import surface_array
    surf.flush()
    keystone_pixels(surface_array(surf), cam.keystone[0], cam.keystone[1])
    surf.mark_dirty()


def post_labels(labels, R, si):
    cam = frame_cam(R, si)
    if cam is None or not cam.keystone:
        return labels
    return keystone_labels(labels, cam.keystone[0], cam.keystone[1])


def frame_cam(R, si):
    """The solved camera of shot si (first pane), if the shot is camera-framed and already solved."""
    if not R.get("v2") or not is_camera(R["shots"][si]):
        return None
    for (s_, j, _), cam in (R.get("_framing") or {}).items():
        if s_ == si and j == 0:
            return cam
    return None
