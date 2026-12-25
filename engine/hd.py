"""Detail tier `detail: high` (G15): realistic, dignified figures drawn in flat shapes.

A character whose `v2:` block says `detail: high` (characters/chanakya.yaml) keeps the whole v2 rig (engine/rig.py:
pose, IK, contact, acting, eyelines, lip sync) but is drawn by this module:

* realistic adult proportions (about 7.4 heads tall, a longer neck, broader shoulders, bigger hands);
* a head modelled as a simple 3D form (skull ellipsoid + a flattened face cross-section + a nose prism) and
  projected for every head turn, so the outline, features, ears and earrings turn round continuously from front to
  profile (no cartoon "slide the features across an ellipse");
* a detailed face: brow ridge and eye-socket shadows, upper lid with crease, iris + pupil + catch light, lower lid
  line, a straight nose with alae and nostrils, cheekbone hollows, nasolabial folds, chin shadow, real ears;
* a detailed mouth set of ten visemes (rest, m/b/p, aa, ee, eh, oh, oo, f/v, th/l, s) with lips, teeth and tongue,
  driven by the G8 audio track (`lipsync.fine`), plus expression mouths (calm, gentle smile, smile, smirk, stern);
* reusable costume parts: shaved head with a swaying shikha, tripundra tilak + urdhva mark, rudraksha mala, arm
  bands and bracelets, gold hoops, janeu, angavastram drape (with a hanging free end), dhoti with front pleats and a
  border, toe-ring sandals;
* special poses: padmasana (seated cross-legged on the ground) and mudra hands (gyan, dhyana, abhaya).

Style rule (skill): 2D flat. Every shape is a flat fill; shading is 2-3 flat tone bands (cel shapes), never a
gradient. Line weight: the rig's ink width, thinner lines for inner detail.
"""
import math

import cairo

from . import flat
from .flat import INK, src, ell_path, poly_path, smooth_path, capsule_path, fill_ink, line, limb, mix

# ------------------------------------------------------------------ proportions
HD_RY = 46.0             # head half height (crown to chin / 2) in units at height 1.0: ~7.4 heads tall
HD_RX_K = .73            # head half width / half height (reference image: 252 / 347 px)
HD_NECK = .42            # extra visible neck, share of the head half height
HD_SHOULDERS = 1.28      # shoulder width factor on top of the build
HD_HAND = 1.32           # hand size factor (realistic hands are larger than cartoon mittens)

DHOTI_HEM = .9           # the dhoti's hem along the shin (knee 0 .. ankle 1): ankle length (reference)
TOPS = ("angavastram",)
BOTTOMS = ("dhoti",)
SHOES = ("toe-ring",)
HAIR = ("shikha",)


def is_hd(C):
    return C.get("detail") == "high"


def dims(C, head_centre_ref, body_unit):
    """Detail-tier proportions. Keeps the rig's invariant head_centre == height * HEAD_CENTRE_REF (eye lines of
    characters on one ground line compare by height), with a small realistic head and a longer neck."""
    from . import rig
    h = C["height"]
    ry = HD_RY * (h ** .35)
    rx = ry * HD_RX_K
    C["hs"] = ry / 80.0
    C["head_rx"], C["head_ry"] = rx, ry
    extra = ry * HD_NECK
    bs = (h * head_centre_ref - ry * .9 - extra) / body_unit
    C["bs"] = bs
    for k in ("neck", "torso", "thigh", "shin", "ankle_h", "upper", "fore", "foot"):
        C[k] = rig.BASE[k] * bs
    C["neck"] += extra
    C["upper"] *= 1.04
    C["fore"] *= 1.04
    sw_k, hip_k, belly = C["build"]
    wk = bs ** .6
    for k in ("upper_w", "fore_w", "wrist_w", "thigh_w", "knee_w", "ankle_w"):
        C[k] = rig.BASE[k] * wk
    C["upper_w"] *= 1.02
    C["fore_w"] *= .96
    C["wrist_w"] *= .9
    C["hand_r"] = rig.BASE["hand_r"] * (bs ** .5) * HD_HAND
    C["sw"] = rig.BASE["sw"] * sw_k * bs ** .8 * HD_SHOULDERS
    C["hipw"] = rig.BASE["hipw"] * hip_k * bs ** .8
    C["belly"] = belly
    C["hunch"] = 0.0
    C["leg"] = C["thigh"] + C["shin"]
    C["head_centre"] = C["ankle_h"] + C["leg"] * rig.HIPK + C["torso"] + C["neck"] + ry * .9
    C["stand_height"] = C["head_centre"] + ry
    C["foot"] *= 1.12


def build(C, d, v2):
    """Detail-tier look keys from the YAML (`v2.detail: high` plus the costume colours)."""
    face = v2.get("face") if isinstance(v2.get("face"), dict) else {}
    C["iris"] = flat.hx(face.get("iris", "4a2a17")) if False else str(face.get("iris", "4a2a17"))
    C["lip"] = str(face.get("lips", "b86a50"))
    C["brow_col"] = str((face.get("brows") or {}).get("color", "2a1a14")) if isinstance(face.get("brows"), dict) \
        else str(face.get("brow_color", "2a1a14"))
    top = v2.get("top") if isinstance(v2.get("top"), dict) else {}
    C["drape_border"] = str(top.get("border", "ae2c19"))
    bt = v2.get("bottom") if isinstance(v2.get("bottom"), dict) else {}
    C["dhoti_border"] = str(bt.get("border", "ae2c19"))
    C["skin_dd"] = flat.darker(C["skin"], .66)
    C["skin_l"] = flat.lighter(C["skin"], .18)
    C["expressions"] = list(v2.get("expressions") or ["calm", "gentle", "smile", "knowing", "stern", "meditative"])


# ------------------------------------------------------------------ head model (head space: origin at the head
# centre, y down, crown at -ry, chin at +ry; turn angle a > 0 turns the face to screen right)
# tables over y / ry: half width (share of rx), front depth and back depth (share of ry)
_Y = (-1.0, -.97, -.9, -.8, -.65, -.45, -.25, -.05, .1, .25, .4, .55, .65, .75, .85, .93, .98, 1.0)
# (a slight temple hollow at y -.25, the cheekbone at .1-.25 and the cheek hollow at .4 shape a turned head's far
# contour like a real face, not a straight edge from the brow to the jaw)
_W = (0.0, .24, .42, .6, .78, .92, .955, 1.0, 1.0, .975, .91, .88, .84, .77, .64, .48, .32, 0.0)
_ZF = (0.0, .2, .36, .5, .64, .74, .82, .78, .81, .81, .76, .84, .82, .78, .8, .74, .6, .45)
_ZB = (0.0, .24, .46, .64, .8, .88, .9, .86, .8, .7, .58, .46, .4, .34, .3, .26, .2, .1)
JAW_Y = .56              # jaw angle height (share of ry)
SUPER = 3.0              # face cross-section superellipse exponent (flat front, round sides)
NOSE_Y0, NOSE_Y1 = -.12, .40     # nose bridge top, nose tip (share of ry)
NOSE_OUT = .27           # tip protrusion beyond the face front (share of ry)


def _interp(y, tab):
    if y <= _Y[0]:
        return tab[0]
    for i in range(1, len(_Y)):
        if y <= _Y[i]:
            u = (y - _Y[i - 1]) / (_Y[i] - _Y[i - 1])
            u = u * u * (3 - 2 * u) * .5 + u * .5
            return tab[i - 1] + (tab[i] - tab[i - 1]) * u
    return tab[-1]


class Head:
    """Projection of the detail-tier head for one head turn `a` (radians, J["ht"])."""

    def __init__(self, C, a):
        self.C = C
        self.rx, self.ry = C["head_rx"], C["head_ry"]
        a = max(-1.5, min(1.5, a))
        self.a = a
        self.s = 1 if a >= 0 else -1          # facing side on screen
        self.ca, self.sa = math.cos(a), math.sin(a)
        self.aa = abs(a)

    def w(self, y):
        return _interp(y / self.ry, _W) * self.rx

    def zf(self, y):
        return _interp(y / self.ry, _ZF) * self.ry

    def zb(self, y):
        return _interp(y / self.ry, _ZB) * self.ry

    def nose_z(self, y):
        """Nose ridge depth at y (0 outside the nose)."""
        u = (y / self.ry - NOSE_Y0) / (NOSE_Y1 - NOSE_Y0)
        if u <= 0 or u > 1.16:
            return 0.0
        if u <= 1.0:
            out = NOSE_OUT * (.25 + .75 * u ** 1.3)
        else:
            out = NOSE_OUT * (1 - (u - 1) / .16)
        return (self.zf(y) / self.ry + out) * self.ry

    def nose_w(self, y):
        u = (y / self.ry - NOSE_Y0) / (NOSE_Y1 - NOSE_Y0)
        return self.rx * (.07 + .14 * max(0.0, min(1.0, u)) ** 2)

    def surf_z(self, x0, y, front=True):
        """Depth of the face / skull surface at (x0, y) (superellipse cross-section)."""
        w = max(self.w(y), 1e-6)
        q = min(1.0, abs(x0) / w)
        d = self.zf(y) if front else self.zb(y)
        return d * max(0.0, 1 - q ** SUPER) ** (1 / SUPER) * (1 if front else -1)

    def proj(self, x0, y, z=None, out=0.0):
        """(X, Y) on screen of the surface point at (x0, y) (z: explicit depth), pushed `out` along the depth."""
        if z is None:
            z = self.surf_z(x0, y)
        z += out
        return (x0 * self.ca + z * self.sa, y)

    def depth(self, x0, z):
        """Towards the viewer (> 0: in front of the head's centre plane)."""
        return -x0 * self.sa + z * self.ca

    def facing(self, x0, y):
        """Cosine between the face surface normal at (x0, y) and the view direction (foreshortening, visibility)."""
        w = max(self.w(y), 1e-6)
        d = max(self.zf(y), 1e-6)
        q = min(.999, abs(x0) / w)
        z = d * (1 - q ** SUPER) ** (1 / SUPER)
        nx = math.copysign(SUPER * q ** (SUPER - 1) / w, x0) if x0 else 0.0
        nz = SUPER * (z / d) ** (SUPER - 1) / d
        n = math.hypot(nx, nz) or 1.0
        return (-nx * self.sa + nz * self.ca) / n

    def bounds(self, y):
        """(left X, right X) of the head outline at height y. Below the jaw angle the back edge is the jaw's
        underside (the neck shows behind it in turned views)."""
        w, f, b = self.w(y), self.zf(y), self.zb(y)
        # the silhouette of a superellipse cross-section |x/w|^p + |z/d|^p = 1 seen along the turn is its support
        # function: the dual norm (|w ca|^q + |d sa|^q)^(1/q), q = p / (p - 1). (An ellipse's sqrt(...) would cut
        # the flat-fronted face's far cheek, eye and brow with a straight edge in 3/4 views.)
        q = SUPER / (SUPER - 1.0)
        wc = abs(w * self.ca) ** q
        fr = (wc + abs(f * self.sa) ** q) ** (1.0 / q)
        bk = (wc + abs(b * self.sa) ** q) ** (1.0 / q)
        yr = y / self.ry
        if yr > JAW_Y - .12:
            jaw = w * self.ca + self.ry * .06 * self.aa
            u = min(1.0, (yr - JAW_Y + .12) / .14)
            bk = bk + (min(bk, jaw) - bk) * u
        nz = self.nose_z(y)
        if self.s > 0:
            r, l_ = fr, -bk
            if nz:
                r = max(r, nz * self.sa, self.nose_w(y) * self.ca + self.zf(y) * self.sa)
        else:
            r, l_ = bk, -fr
            if nz:
                l_ = min(l_, nz * self.sa, -self.nose_w(y) * self.ca + self.zf(y) * self.sa)
        return l_, r

    def outline(self, n=64):
        ys = [-self.ry * math.cos(math.pi * .5 * k / (n * .5)) for k in range(int(n * .5) + 1)]
        ys += [self.ry * (k / (n * .5)) for k in range(1, int(n * .5) + 1)]
        L, R = [], []
        for y in ys:
            l_, r = self.bounds(y)
            L.append((l_, y)); R.append((r, y))
        return R + list(reversed(L))[1:-1]


def _path_pts(c, pts):
    c.move_to(*pts[0])
    for p in pts[1:]:
        c.line_to(*p)
    c.close_path()


# ------------------------------------------------------------------ expressions (detail tier)
# open: lid openness; brow: raise; tilt: inner end up (+) / down (-); smile: mouth corners; asym: far brow raise;
# mouth: rest mouth (calm, gentle, smile, smirk, stern, serene, open); lift: lower-lid lift (smiling eyes)
HD_EXPR = {
    # calm: level brows, steady open eyes, a straight closed mouth (the neutral teaching face)
    "calm": dict(open=.94, brow=0.0, tilt=-.08, smile=0.0, mouth="calm"),
    # gentle: soft raised inner brows, smiling eyes (the lower lids lift), a warm closed-mouth smile
    "gentle": dict(open=.72, brow=.16, tilt=.5, smile=.62, mouth="gentle", lift=.85),
    "smile": dict(open=.8, brow=.12, tilt=.1, smile=.85, mouth="smile", lift=.6),
    # knowing: narrowed eyes, one brow cocked high, the other low, a one-sided smirk
    "knowing": dict(open=.6, brow=-.12, tilt=-.35, asym=.95, smile=.15, mouth="smirk", lift=.35),
    "stern": dict(open=.86, brow=-.22, tilt=-.75, smile=-.15, mouth="stern"),
    "meditative": dict(open=0.0, brow=.05, tilt=.05, smile=.22, mouth="serene", closed=True),
    "angry": dict(open=.9, brow=-.35, tilt=-1.0, smile=-.35, mouth="stern"),
    "happy": dict(open=.8, brow=.15, tilt=.1, smile=.9, mouth="smile", lift=.6),
    "sad": dict(open=.7, brow=.2, tilt=.8, smile=-.4, mouth="calm"),
    "shocked": dict(open=1.25, brow=.6, tilt=.2, smile=0.0, mouth="open"),
    "scared": dict(open=1.2, brow=.5, tilt=.8, smile=-.2, mouth="open"),
    "smug": dict(open=.6, brow=-.12, tilt=-.35, asym=.95, smile=.15, mouth="smirk", lift=.35),
    "determined": dict(open=.85, brow=-.2, tilt=-.6, smile=-.05, mouth="stern"),
    "idle": dict(open=.9, brow=0.0, tilt=-.2, smile=0.0, mouth="calm"),
}
HD_ALIAS = {"laugh": "smile", "love": "gentle", "evil": "knowing", "suspicious": "stern", "secretive": "knowing",
            "confused": "calm", "embarrassed": "gentle", "cry": "sad", "dead": "calm", "serene": "meditative"}


def hd_expr(e):
    """Face parameters of the detail tier for rig expression e (its name; the numeric acting offsets on brow /
    smile / open ride on top)."""
    name = e.get("name", "idle")
    base = dict(HD_EXPR.get(HD_ALIAS.get(name, name), HD_EXPR["idle"]))
    from . import rig
    ref = rig.expr(name)
    for k in ("brow", "smile", "open"):
        # acting blends / listener beats move the rig's numbers: carry the offset from the mood's own value
        base[k] = base[k] + (float(e.get(k, ref.get(k, 0.0))) - float(ref.get(k, 0.0))) * (.5 if k != "open" else .6)
    base["name"] = name
    return base


# ------------------------------------------------------------------ visemes (mouth set)
# o: jaw / lip opening (share of the mouth width), w: width factor, round: lip rounding, ut / lt: upper / lower teeth
# showing, tongue: 0 none, 1 low (in the floor of the mouth), 2 tip up behind the teeth, press: lips pressed, fv:
# lower lip under the upper teeth
VISEMES = {
    "rest": dict(o=0.0, w=1.0, round=0.0, ut=0.0, lt=0.0, tongue=0, press=0.0),
    "mbp": dict(o=0.0, w=.94, round=.1, ut=0.0, lt=0.0, tongue=0, press=1.0),
    "aa": dict(o=.62, w=1.04, round=0.0, ut=.8, lt=.0, tongue=1, press=0.0),
    "ee": dict(o=.2, w=1.2, round=0.0, ut=1.0, lt=.85, tongue=0, press=0.0),
    "eh": dict(o=.36, w=1.06, round=0.0, ut=.85, lt=.2, tongue=1, press=0.0),
    "oh": dict(o=.48, w=.7, round=.8, ut=.3, lt=0.0, tongue=1, press=0.0),
    "oo": dict(o=.18, w=.5, round=1.0, ut=0.0, lt=0.0, tongue=0, press=0.0),
    "fv": dict(o=.1, w=1.0, round=0.0, ut=1.0, lt=0.0, tongue=0, press=0.0, fv=1.0),
    "th": dict(o=.28, w=1.0, round=0.0, ut=.9, lt=.4, tongue=2, press=0.0),
    "s": dict(o=.1, w=1.12, round=0.0, ut=1.0, lt=1.0, tongue=0, press=0.0),
}
VISEME_ORDER = ("rest", "mbp", "aa", "ee", "eh", "oh", "oo", "fv", "th", "s")
VIS_OPEN_FLOOR = .55     # a viseme's opening: at least this share of the widest (aa), the jaw envelope does the rest
JAW_BASE = .06           # opening at a zero jaw level while a viseme is held (share of the full opening)
VIS_W_K = .6             # how much of a viseme's width change (oo narrow, ee wide) the mouth shows
# the G8 four-shape track -> the default fine viseme when no fine track is given
FROM_VIS = {"closed": "rest", "small": "eh", "wide": "aa", "round": "oh"}
LIP_IN = "5a1f1c"        # mouth interior
TONGUE = "b9525a"
TEETH = "f3ede2"


def viseme_of(pose):
    """-> (viseme name, openness 0..1) of the frame: the fine lip-sync viseme when the track gives one, else the G8
    shape mapped to the default of its family; (None, 0) when the mouth is at rest (not speaking)."""
    vis = pose.get("vis")
    m = float(pose.get("talk", 0.0) or 0.0)
    if pose.get("listen"):
        return None, 0.0
    fine = pose.get("fine")
    if vis is None and not fine:
        if m > .08:                           # talk level only (no analysis): eh / aa by level
            return ("aa" if m > .5 else "eh"), m
        return None, 0.0
    if vis == "closed" or m <= .02 and vis is not None:
        return (fine if fine in ("mbp", "rest") else "rest"), 0.0
    v = fine if fine in VISEMES else FROM_VIS.get(vis, "eh")
    if pose.get("jaw") is not None:
        return v, max(.08, float(pose["jaw"]))
    return v, max(.12, m)


def mouth_params(pose, ex):
    """Blend of the viseme with the expression's rest mouth -> dict(o, w, round, ut, lt, tongue, press, fv, smile)."""
    v, m = viseme_of(pose)
    smile = ex["smile"]
    if v is None:
        mp = dict(VISEMES["rest"])
        rest = ex.get("mouth", "calm")
        if rest == "smile":
            mp.update(o=.22, ut=1.0, w=1.14)
        elif rest == "open":
            mp.update(o=.5, w=.8, round=.5, ut=.3, tongue=1)
        mp["name"] = "rest:" + rest
    else:
        mp = dict(VISEMES[v])
        # the jaw follows the loudness (the analysis' jaw envelope) syllable by syllable; the viseme shapes the lips
        # (rounding, teeth, tongue, width) and only modulates the opening, so a mis-timed viseme from a text-driven
        # track cannot fight the voice: the opening area tracks the audio envelope (G15 lip-sync gate)
        if mp["press"] < 1.0 and mp["o"] > 0:
            mp["o"] = (VIS_OPEN_FLOOR + (1 - VIS_OPEN_FLOOR) * mp["o"] / VISEMES["aa"]["o"]) * VISEMES["aa"]["o"] * \
                (JAW_BASE + (1 - JAW_BASE) * max(0.0, min(1.0, m)))
            mp["w"] = 1.0 + (mp["w"] - 1.0) * VIS_W_K
        mp["name"] = v
    mp.setdefault("fv", 0.0)
    mp["smile"] = smile
    mp["smirk"] = ex.get("mouth") == "smirk"
    return mp


def mouth_open_area(C, pose, a=0.0):
    """Area (head units^2) of the visible mouth opening of the frame (the dark interior + teeth + tongue): the lip-
    sync gate correlates it with the audio envelope."""
    ex = hd_expr(pose["expr"])
    mp = mouth_params(pose, ex)
    H = Head(C, a)
    mw = H.rx * .34 * mp["w"] * max(.35, H.facing(0.0, H.ry * .62))
    oh = mp["o"] * H.rx * .34
    return math.pi * mw * oh * .5 * (1 - .4 * mp["round"]) + math.pi * (mw * .5) * oh * .5 * mp["round"] * 1.2


# ------------------------------------------------------------------ head drawing
def draw_head(c, C, J, pose, lw, light, rim_col=None):
    """The detail-tier head at J["head"] (rotated by J["head_rot"]): skull, ears, face, tilak, shikha root,
    earrings."""
    a = J["ht"]
    H = Head(C, a)
    c.save(); c.translate(*J["head"]); c.rotate(J["head_rot"])
    ex = hd_expr(pose["expr"])
    # head pitch: features shift (looking up / down)
    hp = float(pose.get("hp", 0.0) or 0.0)
    sh = -hp * H.ry * .07
    ol = H.outline()
    # far ear (behind the skull)
    _ear(c, C, H, J, -1, lw, front=False)
    path = lambda: _path_pts(c, ol)
    skin, sd = C["skin"], C["skin_d"]
    # flat cel: one shadow band on the side away from the light
    c.save(); path(); c.clip()
    src(c, sd); c.paint()
    c.translate(light[0] * H.rx * .16, light[1] * H.rx * .12)
    path(); src(c, skin); c.fill()
    c.restore()
    c.save(); path(); c.clip()
    _skull_shading(c, C, H, light)
    if sh:
        c.translate(0, sh)
    _face_shadows(c, C, H, ex, light)
    _tilak(c, C, H)
    _eyes(c, C, H, J, pose, ex, lw)
    _nose(c, C, H, lw, light)
    _mouth(c, C, H, pose, ex, lw)
    c.restore()
    if rim_col:
        flat.rim(c, path, rim_col, light, 3.5)
    path(); src(c, INK); c.set_line_width(lw); c.set_line_join(cairo.LINE_JOIN_ROUND); c.stroke()
    _jaw_line(c, C, H, lw)
    _ear(c, C, H, J, 1, lw, front=True)
    if pose.get("cast_marks"):
        from . import marks as _mk          # Stage 0c: switched-on comic marks (the moods' own stay off here)
        _mk.draw_detail(c, C, J, pose, H.rx, H.ry, lw)
    c.restore()


def _skull_shading(c, C, H, light):
    """Shaved head: a flat light patch on the crown (towards the light) and a faint flat stubble tone at the back."""
    rx, ry = H.rx, H.ry
    lx = light[0]
    # stubble: the shaved scalp is a touch cooler / darker than the face above the temples, back of the skull
    sc = mix(C["skin"], "6a4a3a", .12)
    c.save()
    pts = []
    for k in range(25):
        y = -ry + k * ry * .9 / 24
        l_, r = H.bounds(y)
        pts.append((l_ if H.s > 0 else r, y))
    back_x = [p[0] for p in pts]
    # band from the back outline inwards (wider in profile)
    inner = []
    for (x, y) in reversed(pts):
        dx = (H.rx * (.15 + .45 * H.aa)) * (1 if H.s > 0 else -1)
        inner.append((x + dx, y))
    poly = pts + inner
    if H.aa > .25:
        poly_path(c, poly); src(c, sc, .3); c.fill()
    c.restore()
    del back_x
    # crown highlight towards the light
    hx = -H.s * rx * .1 * H.aa + lx * rx * .25
    ell_path(c, hx, -ry * .74, rx * .36, ry * .1, -.25 * (1 if lx < 0 else -1)); src(c, C["skin_l"]); c.fill()


def _face_shadows(c, C, H, ex, light):
    """Flat cel shapes that model a realistic face: eye sockets under the brow ridge, cheekbone hollows, the
    nasolabial area, under the lower lip and the chin."""
    rx, ry = H.rx, H.ry
    sd = C["skin_d"]
    sdl = mix(C["skin"], sd, .55)
    lx = light[0]
    for side in (-1, 1):
        x0 = side * rx * .41
        fc = H.facing(x0, 0.0)
        if fc < .05 or (side == -H.s and H.aa > 1.05):
            continue
        # eye socket: under the brow ridge, deeper towards the nose
        pts = []
        for k in range(9):
            u = k / 8
            xx = side * rx * (.16 + .5 * u)
            yy = -ry * (.13 - .02 * math.sin(u * math.pi))
            pts.append(H.proj(xx, yy))
        for k in range(9):
            u = 1 - k / 8
            xx = side * rx * (.18 + .46 * u)
            yy = -ry * (.06 + .02 * math.sin(u * math.pi))
            pts.append(H.proj(xx, yy))
        smooth_path(c, pts); src(c, sdl, .7); c.fill()
        # cheekbone hollow: a diagonal flat band below the cheekbone towards the mouth corner
        pts = [H.proj(side * rx * .95, ry * .2), H.proj(side * rx * .78, ry * .3), H.proj(side * rx * .6, ry * .46),
               H.proj(side * rx * .56, ry * .54), H.proj(side * rx * .66, ry * .5), H.proj(side * rx * .84, ry * .4),
               H.proj(side * rx * .99, ry * .3)]
        shadow_side = (side < 0) == (lx > 0)
        smooth_path(c, pts); src(c, sdl, .55 if shadow_side else .35); c.fill()
    # under the lower lip and the chin
    pts = [H.proj(-rx * .14, ry * .75), H.proj(0, ry * .73), H.proj(rx * .14, ry * .75), H.proj(rx * .08, ry * .79),
           H.proj(-rx * .08, ry * .79)]
    smooth_path(c, pts); src(c, sdl, .5); c.fill()
    # chin underside / jaw shadow band
    pts = []
    for k in range(13):
        u = -1 + 2 * k / 12
        pts.append(H.proj(u * rx * .62, ry * (.9 + .06 * (1 - u * u)) + ry * .02))
    for k in range(13):
        u = 1 - 2 * k / 12
        pts.append(H.proj(u * rx * .8, ry * (1.12 - .1 * u * u)))
    smooth_path(c, pts); src(c, sd); c.fill()
    # forehead: brow ridge light, a flat band just above the brows (lighter)
    pts = [H.proj(-rx * .7, -ry * .3), H.proj(0, -ry * .34), H.proj(rx * .7, -ry * .3), H.proj(rx * .6, -ry * .22),
           H.proj(0, -ry * .24), H.proj(-rx * .6, -ry * .22)]
    smooth_path(c, pts); src(c, C["skin_l"], .35); c.fill()


def _tilak(c, C, H):
    """Tripundra: three cream lines across the forehead, and the red urdhva flame over the centre (reference)."""
    acc = C["acc"]
    if "tripundra" not in acc and "tilak" not in acc:
        return
    rx, ry = H.rx, H.ry
    cream = acc.get("tripundra") or "f2e8d0"
    for k, y in enumerate((-.57, -.46, -.35)):
        pts = []
        half = .48 - .02 * k
        for i in range(15):
            x0 = rx * half * (-1 + 2 * i / 14)
            if H.facing(x0, y * ry) < .08:
                continue
            pts.append(H.proj(x0, y * ry))
        if len(pts) >= 2:
            line(c, pts, cream, ry * .055)
    # red urdhva: a flame pointed at the top, round at the bottom (between the brows)
    red = acc.get("tilak") or "d41a16"
    if H.facing(0, -ry * .3) > .1:
        top = H.proj(0, -ry * .6)
        bot = H.proj(0, -ry * .2)
        wv = rx * .075 * max(.3, H.facing(0, -ry * .3))
        c.move_to(*top)
        c.curve_to(top[0] + wv * .4, top[1] + ry * .12, bot[0] + wv * 1.2, bot[1] - ry * .08, bot[0], bot[1])
        c.curve_to(bot[0] - wv * 1.2, bot[1] - ry * .08, top[0] - wv * .4, top[1] + ry * .12, top[0], top[1])
        c.close_path(); src(c, red); c.fill()


def eye_geom(C, H, pose, ex, side):
    """One eye of the detail tier (head space): centre, half width / height (foreshortened), lid openness, pupil
    offset. None when hidden by the turn."""
    rx, ry = H.rx, H.ry
    x0 = side * rx * .41
    y0 = 0.0
    fc = H.facing(x0, y0)
    if fc < .12 or (side == -H.s and H.aa > 1.02):
        return None
    cx, cy = H.proj(x0, y0, out=-ry * .03)
    hw = rx * .23 * (.25 + .75 * fc)
    hh = ry * .085
    blink = float(pose.get("blink", 0.0) or 0.0)
    op = 0.0 if ex.get("closed") else max(0.0, ex["open"] * (1 - blink))
    return dict(cx=cx, cy=cy, hw=hw, hh=hh, op=op, fc=fc, x0=x0, side=side)


def _look_vec(C, J, pose):
    """Pupil direction (-1..1, -1..1) in head space: towards the look point, else along the head turn."""
    look = pose.get("look")
    if look is not None:
        hx_, hy_ = J["head"]
        dx, dy = look[0] - hx_, look[1] - hy_
        n = math.hypot(dx, dy) or 1.0
        hr = J.get("head_rot", 0.0)
        cs, sn = math.cos(-hr), math.sin(-hr)
        dx, dy = dx * cs - dy * sn, dx * sn + dy * cs
        return max(-1.0, min(1.0, dx / n * 1.2)), max(-1.0, min(1.0, dy / n * 1.2))
    return 0.0, 0.0


def eye_state(C, J, pose):
    """Telemetry for the eyeline gate (same record shape as rig.eye_state's world fields)."""
    H = Head(C, J["ht"])
    ex = hd_expr(pose["expr"])
    vx, vy = _look_vec(C, J, pose)
    hr = J.get("head_rot", 0.0)
    hx_, hy_ = J["head"]
    out = []
    for side in (-1, 1):
        g = eye_geom(C, H, pose, ex, side)
        if g is None:
            continue
        ir = H.ry * .062
        px = g["cx"] + vx * max(0.0, g["hw"] - ir * 1.1)
        py = g["cy"] + vy * g["hh"] * .35
        rot = lambda p: (hx_ + p[0] * math.cos(hr) - p[1] * math.sin(hr), hy_ + p[0] * math.sin(hr) + p[1] * math.cos(hr))
        mode = "closed" if g["op"] < .15 else "open"
        out.append(dict(side=side, wc=rot((g["cx"], g["cy"])), wp=rot((px, py)), mode=mode,
                        aimed=pose.get("look") is not None, erx=g["hw"], ery2=g["hh"] * max(.2, g["op"]),
                        eo=g["op"]))
    return out


def _eyes(c, C, H, J, pose, ex, lw):
    rx, ry = H.rx, H.ry
    vx, vy = _look_vec(C, J, pose)
    brow_col = C["brow_col"]
    for side in (-1, 1):
        g = eye_geom(C, H, pose, ex, side)
        far = side == -H.s and H.aa > .15
        # brow (drawn even when the eye is hidden behind the nose bridge in near-profile, if its surface faces us)
        _brow(c, C, H, ex, side, lw, far)
        if g is None:
            continue
        cx, cy, hw, hh, op = g["cx"], g["cy"], g["hw"], g["hh"], g["op"]
        inner = -side             # the inner corner is towards the nose (x0 -> 0)
        # in a turned head the inner corner of the far eye tucks behind the nose bridge: squeeze that side
        lift = ex.get("lift", 0.0) * hh * .75
        up_y = cy - hh * (.35 + .9 * min(1.2, op))
        lo_y = cy + hh * .62 - lift
        ic = (cx + inner * hw, cy + hh * .12)
        oc = (cx - inner * hw, cy - hh * .05)

        def white_path():
            c.move_to(*ic)
            c.curve_to(ic[0] - inner * hw * .25, up_y, oc[0] + inner * hw * .55, up_y, *oc)
            c.curve_to(oc[0] + inner * hw * .4, lo_y + hh * .1, ic[0] - inner * hw * .4, lo_y, *ic)
            c.close_path()
        if op >= .12:
            white_path(); src(c, "efe6da"); c.fill()
            c.save(); white_path(); c.clip()
            ir = ry * .062
            px = cx + vx * max(0.0, hw - ir * 1.1) - inner * hw * .04
            py = cy + vy * hh * .35 + hh * .05
            ell_path(c, px, py, ir * (.45 + .55 * g["fc"]), ir); src(c, C["iris"]); c.fill()
            ell_path(c, px, py, ir * .5 * (.45 + .55 * g["fc"]), ir * .5); src(c, "160c08"); c.fill()
            ell_path(c, px + ir * .32, py - ir * .35, ir * .18, ir * .18); src(c, "fffaf0"); c.fill()
            # upper lid shadow on the white
            c.move_to(ic[0], ic[1] - hh * .2)
            c.curve_to(ic[0] - inner * hw * .25, up_y + hh * .3, oc[0] + inner * hw * .55, up_y + hh * .3, oc[0],
                       oc[1] - hh * .1)
            c.line_to(oc[0], up_y - hh); c.line_to(ic[0], up_y - hh); c.close_path()
            src(c, "000000", .16); c.fill()
            c.restore()
            # upper lid line (lash line, thick), extending past the outer corner
            c.move_to(*ic)
            c.curve_to(ic[0] - inner * hw * .25, up_y, oc[0] + inner * hw * .55, up_y, *oc)
            c.line_to(oc[0] - inner * hw * .12, oc[1] + hh * .08)
            src(c, INK); c.set_line_width(lw * 1.05); c.set_line_cap(cairo.LINE_CAP_ROUND); c.stroke()
            # lower lid (thin)
            c.move_to(oc[0] + inner * hw * .1, oc[1] + hh * .2)
            c.curve_to(oc[0] + inner * hw * .4, lo_y + hh * .15, ic[0] - inner * hw * .4, lo_y + hh * .05, ic[0],
                       ic[1] + hh * .05)
            src(c, C["skin_dd"]); c.set_line_width(lw * .5); c.stroke()
            # lid crease above (eyelid fold), follows the lid
            cy_ = up_y - hh * .55
            c.move_to(ic[0] - inner * hw * .1, ic[1] - hh * .55)
            c.curve_to(ic[0] - inner * hw * .4, cy_ - hh * .2, oc[0] + inner * hw * .45, cy_ - hh * .1,
                       oc[0] - inner * hw * .05, oc[1] - hh * .35)
            src(c, C["skin_dd"]); c.set_line_width(lw * .55); c.stroke()
            # under-eye fold (age 40s)
            c.move_to(ic[0] - inner * hw * .15, ic[1] + hh * .9)
            c.curve_to(cx, lo_y + hh * 1.15, oc[0] + inner * hw * .2, lo_y + hh * .9, oc[0] + inner * hw * .05,
                       oc[1] + hh * .55)
            src(c, mix(C["skin"], C["skin_dd"], .55)); c.set_line_width(lw * .4); c.stroke()
        else:
            # closed: the lid line curves down (relaxed), the crease above, lashes at the lid line
            yl = cy + hh * .25
            c.move_to(*ic)
            c.curve_to(ic[0] - inner * hw * .3, yl + hh * .55, oc[0] + inner * hw * .4, yl + hh * .45, *oc)
            src(c, INK); c.set_line_width(lw * .95); c.set_line_cap(cairo.LINE_CAP_ROUND); c.stroke()
            c.move_to(ic[0] - inner * hw * .1, ic[1] - hh * .45)
            c.curve_to(ic[0] - inner * hw * .4, cy - hh * .85, oc[0] + inner * hw * .45, cy - hh * .75,
                       oc[0] - inner * hw * .05, oc[1] - hh * .25)
            src(c, C["skin_dd"]); c.set_line_width(lw * .55); c.stroke()
            # lid surface: a flat lighter shape (the closed lid catches the light)
            c.move_to(*ic)
            c.curve_to(ic[0] - inner * hw * .3, yl + hh * .5, oc[0] + inner * hw * .4, yl + hh * .4, *oc)
            c.curve_to(oc[0] + inner * hw * .4, cy - hh * .6, ic[0] - inner * hw * .3, cy - hh * .7, *ic)
            c.close_path(); src(c, C["skin_l"], .45); c.fill()


def _brow(c, C, H, ex, side, lw, far):
    """Thick, tapered brow shape (a filled flat shape, not a stroke). Stern: the inner ends angle down to the
    nose."""
    rx, ry = H.rx, H.ry
    x_in, x_out = side * rx * .12, side * rx * .8
    if H.facing(side * rx * .45, -ry * .2) < .05:
        return
    if far and H.aa > 1.15:
        return
    raise_ = ex["brow"] + (ex.get("asym", 0.0) if side == -H.s or (H.aa < .1 and side > 0) else 0.0)
    tilt = ex["tilt"]
    base = -ry * .19 - raise_ * ry * .16
    top, bot = [], []
    n = 10
    for k in range(n + 1):
        u = k / n
        x0 = x_in + (x_out - x_in) * u
        arch = math.sin(min(1.0, u / .7) * math.pi * .5) * ry * .045 - max(0.0, u - .7) / .3 * ry * .05
        inner_drop = -tilt * ry * .1 * (1 - u) ** 1.3
        yc = base - arch + inner_drop
        th = ry * (.085 * (1 - u) ** .8 + .03 * u + .015)
        if H.facing(x0, yc) < .02:
            continue
        top.append(H.proj(x0, yc - th * .55, out=ry * .02))
        bot.append(H.proj(x0, yc + th * .45, out=ry * .02))
    if len(top) < 3:
        return
    smooth_path(c, top + list(reversed(bot))); src(c, C["brow_col"]); c.fill()
    # stern furrow between the brows
    if side == 1 and tilt < -.4 and H.aa < .9:
        for dx in (-.05, .05):
            p0 = H.proj(rx * dx, -ry * .2)
            p1 = H.proj(rx * dx * 1.3, -ry * .08)
            line(c, [p0, p1], C["skin_dd"], lw * .45)


def _nose(c, C, H, lw, light):
    rx, ry = H.rx, H.ry
    s = H.s
    y0, y1 = NOSE_Y0 * ry, NOSE_Y1 * ry
    tip = (H.nose_z(y1) * H.sa, y1)
    sd = C["skin_d"]
    # the nose's flat shadow side (away from the light) and its outline in turned views
    lx = light[0]
    shade_side = 1 if lx < 0 else -1          # screen side of the nose's shadow plane
    pts = []
    n = 8
    for k in range(n + 1):
        y = y0 + (y1 - y0) * k / n
        pts.append((H.nose_z(y) * H.sa, y))
    side_pts = []
    for k in range(n + 1):
        y = y0 + (y1 - y0) * k / n
        x0 = shade_side * H.nose_w(y) * (1.0 if H.aa < .2 else 1.0)
        side_pts.append((x0 * H.ca + H.zf(y) * H.sa, y))
    # shadow plane: between the ridge and the side on the shadow side
    poly = pts + list(reversed(side_pts))
    smooth_path(c, poly); src(c, sd, .9); c.fill()
    # alae (nose wings) and the tip
    wing = rx * .2
    for side in (-1, 1):
        x0 = side * wing
        fc = H.facing(x0, y1)
        if fc < .1:
            continue
        wx, wy = H.proj(x0, y1 - ry * .02, out=ry * .06)
        c.move_to(wx - side * rx * .02, wy - ry * .1)
        c.curve_to(wx + side * rx * .07 * fc, wy - ry * .07, wx + side * rx * .06 * fc, wy + ry * .05,
                   wx - side * rx * .05, wy + ry * .05)
        src(c, INK); c.set_line_width(lw * .6); c.set_line_cap(cairo.LINE_CAP_ROUND); c.stroke()
        # nostril
        nx, ny = H.proj(side * rx * .09, y1 + ry * .04, out=ry * .07)
        ell_path(c, nx, ny, rx * .05 * max(.3, fc), ry * .022, side * .3); src(c, "4a2418"); c.fill()
    # tip: a light flat highlight and the underside line
    ell_path(c, tip[0] - s * rx * .02 * H.aa, tip[1] - ry * .06, rx * .07, ry * .05); src(c, C["skin_l"], .6); c.fill()
    c.move_to(tip[0] - rx * .1 * H.ca, tip[1] + ry * .035)
    c.curve_to(tip[0] - rx * .03, tip[1] + ry * .07, tip[0] + rx * .03, tip[1] + ry * .07, tip[0] + rx * .1 * H.ca,
               tip[1] + ry * .035)
    src(c, C["skin_dd"]); c.set_line_width(lw * .5); c.stroke()
    # bridge: in a turned view the far edge of the nose is an ink line from the brow to the tip
    if H.aa > .18:
        e_pts = []
        for k in range(n + 1):
            y = y0 + (y1 - y0) * k / n
            e_pts.append((H.nose_z(y) * H.sa + s * rx * .01, y))
        line(c, e_pts[2:], INK, lw * .75)
    else:
        # frontal: a soft bridge line on the shadow side
        line(c, side_pts[1:6], C["skin_dd"], lw * .45)
    # nasolabial folds: from the nose wing past the mouth corner
    for side in (-1, 1):
        if H.facing(side * rx * .3, ry * .5) < .15:
            continue
        p = [H.proj(side * rx * .26, ry * .38), H.proj(side * rx * .36, ry * .52), H.proj(side * rx * .42, ry * .68)]
        c.move_to(*p[0]); c.curve_to(*p[0], *p[1], *p[2])
        src(c, C["skin_dd"]); c.set_line_width(lw * .5); c.set_line_cap(cairo.LINE_CAP_ROUND); c.stroke()


def _mouth(c, C, H, pose, ex, lw):
    """Lips, teeth, tongue: the viseme of the frame blended with the expression."""
    rx, ry = H.rx, H.ry
    mp = mouth_params(pose, ex)
    my = ry * .6
    fc = max(.25, H.facing(0.0, my))
    cx, cy = H.proj(0.0, my, out=ry * .02)
    hw = rx * .34 * mp["w"] * (1 - .35 * mp["round"]) * (.3 + .7 * fc)
    hw *= 1 + .08 * max(0.0, mp["smile"])
    o = mp["o"] * rx * .38
    sm = mp["smile"]
    smirk = mp["smirk"]
    # corner heights (smile lifts them; a smirk lifts only one)
    cl = -sm * ry * .085
    cr = -sm * ry * .085
    if smirk:
        cl, cr = ry * .015, -ry * .11
        if H.s < 0:
            cl, cr = cr, cl
    L = (cx - hw, cy + cl)
    R = (cx + hw, cy + cr)
    lip = C["lip"]
    lip_lo = flat.lighter(lip, .12)
    ut_h = ry * .035
    # mouth opening
    if o > .5:
        # upper lip lower edge and lower lip upper edge
        top_y = cy - o * .25
        bot_y = cy + o * .75

        def hole():
            c.move_to(*L)
            c.curve_to(L[0] + hw * .3, top_y - ry * .01, R[0] - hw * .3, top_y - ry * .01, *R)
            c.curve_to(R[0] - hw * .25 * (1 - mp["round"] * .5), bot_y + ry * .01, L[0] + hw * .25 * (1 - mp["round"] * .5),
                       bot_y + ry * .01, *L)
            c.close_path()
        hole(); src(c, LIP_IN); c.fill()
        c.save(); hole(); c.clip()
        if mp["ut"] > 0:
            th = ut_h * mp["ut"]
            c.rectangle(cx - hw * .82, top_y - ry, hw * 1.64, ry + th); src(c, TEETH); c.fill()
        if mp["lt"] > 0:
            th = ut_h * .8 * mp["lt"]
            c.rectangle(cx - hw * .7, bot_y - th, hw * 1.4, ry); src(c, mix(TEETH, "c8b8a8", .2)); c.fill()
        if mp["tongue"] == 1:
            ell_path(c, cx, bot_y - o * .05, hw * .62, o * .32); src(c, TONGUE); c.fill()
        elif mp["tongue"] == 2:
            ell_path(c, cx, top_y + ut_h * .9 + o * .25, hw * .35, o * .3); src(c, TONGUE); c.fill()
        c.restore()
        hole(); src(c, INK); c.set_line_width(lw * .6); c.stroke()
    # upper lip: cupid's bow (flat shape), lower lip below
    ulh = ry * (.05 if not mp["press"] else .035)
    top_edge = cy - (o * .25 if o > .5 else 0.0)
    c.move_to(*L)
    c.curve_to(L[0] + hw * .35, top_edge - ulh * .7, cx - hw * .22, top_edge - ulh * 1.1, cx, top_edge - ulh * .85)
    c.curve_to(cx + hw * .22, top_edge - ulh * 1.1, R[0] - hw * .35, top_edge - ulh * .7, *R)
    c.curve_to(R[0] - hw * .3, top_edge, L[0] + hw * .3, top_edge, *L)
    c.close_path(); src(c, lip); c.fill()
    llh = ry * (.07 if not mp["press"] else .045) * (1 - .3 * mp.get("fv", 0.0))
    bot_edge = cy + (o * .75 if o > .5 else 0.0)
    if mp.get("fv"):
        # f / v: the lower lip tucks up under the upper teeth
        c.rectangle(cx - hw * .7, cy - ut_h * .2, hw * 1.4, ut_h * 1.1); src(c, TEETH); c.fill()
        bot_edge += ut_h * .9
    c.move_to(L[0] + hw * .08, L[1] + ry * .005)
    c.curve_to(L[0] + hw * .3, bot_edge + llh * 1.1, R[0] - hw * .3, bot_edge + llh * 1.1, R[0] - hw * .08,
               R[1] + ry * .005)
    c.curve_to(R[0] - hw * .3, bot_edge, L[0] + hw * .3, bot_edge, L[0] + hw * .08, L[1] + ry * .005)
    c.close_path(); src(c, lip_lo); c.fill()
    # flat highlight on the lower lip
    ell_path(c, cx + hw * .05, bot_edge + llh * .45, hw * .28, llh * .16); src(c, flat.lighter(lip_lo, .25), .8)
    c.fill()
    # the mouth line (closed) or the corners (open)
    if o <= .5:
        c.move_to(L[0] - hw * .04, L[1] + ry * .004)
        c.curve_to(L[0] + hw * .35, cy + ry * .012 + sm * ry * .01, R[0] - hw * .35, cy + ry * .012 + sm * ry * .01,
                   R[0] + hw * .04, R[1] + ry * .004)
        src(c, INK); c.set_line_width(lw * (.7 if not mp["press"] else .85)); c.set_line_cap(cairo.LINE_CAP_ROUND)
        c.stroke()
        if mp["ut"] > 0 and mp["o"] > .05:
            pass
    # mouth corners: small dimple lines (smile) / down-turned (stern)
    for P_, sgn in ((L, -1), (R, 1)):
        if sm > .2 or (smirk and P_[1] < cy - ry * .03):
            c.move_to(P_[0] + sgn * hw * .02, P_[1] - ry * .025)
            c.curve_to(P_[0] + sgn * hw * .12, P_[1], P_[0] + sgn * hw * .1, P_[1] + ry * .035, P_[0] + sgn * hw * .04,
                       P_[1] + ry * .05)
            src(c, C["skin_dd"]); c.set_line_width(lw * .45); c.stroke()
        elif sm < -.08:
            line(c, [P_, (P_[0] + sgn * hw * .1, P_[1] + ry * .04)], C["skin_dd"], lw * .45)


def _jaw_line(c, C, H, lw):
    """Turned head: a short inner jaw line under the near cheek (the outline itself is the jaw's underside)."""
    if H.aa < .25 or True:
        return
    rx, ry = H.rx, H.ry
    s = H.s
    pts = []
    for k in range(9):
        u = k / 8
        y = ry * (.98 - .42 * u)
        x0 = -s * rx * .86 * u
        z = H.surf_z(x0, y) * (1 - u) + (-.05 * ry) * u
        pts.append((x0 * H.ca + z * H.sa, y))
    line(c, pts, INK, lw * .8)


EAR = [(0.0, -.5), (.32, -.55), (.55, -.35), (.6, 0.0), (.48, .35), (.3, .62), (.08, .75), (-.06, .55), (-.05, .2),
       (-.1, -.2)]


def _ear(c, C, H, J, which, lw, front):
    """Ears with helix / antihelix lines, and the gold hoop earring hanging from the lobe. front=False: ears that
    stick out past the skull outline (drawn first, the skull covers their root); front=True: ears inside the
    outline (a turned head's near ear)."""
    rx, ry = H.rx, H.ry
    yc = ry * .1
    eh, ew = ry * .3, ry * .2
    l_, r_ = H.bounds(yc)
    for side in (-1, 1):
        x0, z0 = side * H.w(yc) * .98, -ry * .1
        dep = H.depth(x0, z0)
        if dep < -ry * .45:
            continue
        X = x0 * H.ca + z0 * H.sa
        inside = l_ + ew * .7 < X < r_ - ew * .7
        if front != inside:
            if not front and inside and dep < 0:
                pass
            if front and not inside:
                if dep > -ry * .15:
                    _earring(c, C, H, X, side, lw, dep)
            continue
        if inside and dep < 0:
            continue
        prof = min(1.0, max(0.0, (H.aa - .25) / .9))
        out = side if not inside else -H.s
        k = .5 + .5 * prof if inside else .62
        if not inside:
            X = X + side * ew * .1
        pts = [(X + out * px * ew * k, yc + py * eh * 1.1) for px, py in EAR]
        col = C["skin"] if dep >= 0 else flat.darker(C["skin"], .92)
        smooth_path(c, pts); fill_ink(c, col, lw * .8)
        inner = [(X + out * (px * .62 + .12) * ew * k, yc + py * eh * .72 + ry * .01) for px, py in EAR[1:7]]
        smooth_path(c, inner, close=False); src(c, C["skin_dd"]); c.set_line_width(lw * .5); c.stroke()
        ell_path(c, X + out * ew * k * .15, yc + eh * .05, max(1.0, ew * k * .2), eh * .22); src(c, C["skin_d"])
        c.fill()
        if front or dep <= -ry * .15:
            _earring(c, C, H, X + out * ew * k * .1, side, lw, dep)


def _earring(c, C, H, X, side, lw, dep):
    if "hoops" not in C["acc"] and "earrings" not in C["acc"]:
        return
    ry = H.ry
    gold = C["acc"].get("hoops") or C["acc"].get("earrings") or "d9a23a"
    yc = ry * .42
    r_ = ry * .14
    k = .55 + .45 * abs(H.sa) if abs(X) < H.rx * .7 else .5
    c.new_path()
    ell_path(c, X, yc + r_, r_ * k, r_)
    src(c, INK); c.set_line_width(ry * .055 + lw * .8); c.stroke()
    ell_path(c, X, yc + r_, r_ * k, r_)
    src(c, gold); c.set_line_width(ry * .055); c.stroke()
    c.new_sub_path(); c.arc(X, yc + r_, r_ * .92, math.pi * .9, math.pi * 1.3)
    src(c, "fbe39a"); c.set_line_width(ry * .022); c.stroke()
    c.new_path()


# ------------------------------------------------------------------ whole figure (detail tier)
def draw(c, C, J, pose, lw, light, rim_col=None, parts=("far", "body", "near"), shadow=None):
    """The detail-tier figure: same parts / layering contract as rig.draw (far arm, body, near arm)."""
    from . import rig
    if pose.get("back"):
        if C["top"] == "angavastram" and C["hair"] == "shikha" and pose.get("back_cast"):
            return draw_back(c, C, J, pose, lw, light, rim_col, shadow)
        return rig.draw_back(c, C, J, pose, lw, light, rim_col, shadow)
    back = [s for s in "RL" if J["depth"][s] > .15]
    front = [s for s in "RL" if J["depth"][s] <= .15]
    lotus = bool(pose.get("lotus"))
    worn = pose.get("worn")
    if "far" in parts:
        if "body" in parts or "torso" in parts:
            draw_shikha(c, C, J, pose, lw)
        if worn:
            rig._items.draw_worn(c, C, J, pose, lw, "back")
        for s_ in back:
            rig.draw_arm(c, C, J, pose, s_, lw, light)
    if "body" in parts or "torso" in parts:
        if shadow:
            rig.draw_shadow(c, C, J, pose, light, shadow)
        if "far" not in parts:
            draw_shikha(c, C, J, pose, lw)
        if lotus:
            draw_lotus_legs(c, C, J, pose, lw, light)
        else:
            draw_end_back(c, C, J, pose, lw, light)
            for s_ in sorted("RL", key=lambda s: -J["depth"][s]):
                draw_leg(c, C, J, s_, lw, light)
            draw_dhoti_front(c, C, J, pose, lw, light)
        draw_torso(c, C, J, pose, lw, light, rim_col)
        if not lotus:
            draw_end_front(c, C, J, pose, lw, light)
        if worn:
            rig._items.draw_worn(c, C, J, pose, lw, "torso")
    if "body" in parts or "head" in parts:
        if worn:
            rig._items.draw_worn(c, C, J, pose, lw, "head-far")
        rig.draw_head(c, C, J, pose, lw, light, rim_col=rim_col)
        if worn:
            rig._items.draw_worn(c, C, J, pose, lw, "head")
    if "near" in parts:
        rig.draw_far_items(c, C, J, pose, lw, light, back)
        if pose.get("gesture") == "scroll-read" and pose.get("scroll") is not None:
            # the scroll is held out in front: the arms go behind the paper, the palms behind the rollers and the
            # fingers wrap round the rollers in front
            from . import scroll as _sc
            for s_ in front:
                rig.draw_arm(c, C, J, pose, s_, lw, light, hand=False)
                drape_cap(c, C, J, s_, lw, light)
            for s_ in "RL":
                rig.draw_hand(c, C, J, pose, s_, lw, light, "back")
            _sc.draw_open(c, C, J, pose, lw)
            for s_ in "RL":
                rig.draw_hand(c, C, J, pose, s_, lw, light, "front")
            return
        for s_ in front:
            rig.draw_arm(c, C, J, pose, s_, lw, light)
            drape_cap(c, C, J, s_, lw, light)


def draw_back(c, C, J, pose, lw, light, rim_col=None, shadow=None):
    """Stage 0c back view of the detail tier (cast `back: true`): the dhoti legs, both arms at the sides, the bare
    back with the angavastram across it, the bald skull with both ears and the shikha falling down the back. No
    face, no mala or tilak (they are in front). Uses the front skeleton, as rig.draw_back does."""
    from . import rig
    if shadow:
        rig.draw_shadow(c, C, J, pose, light, shadow)
    if pose.get("two_hand"):
        rig._items.draw_two_hand(c, C, J, pose, lw)      # in front of the body: hidden behind it
    for s_ in "RL":
        draw_leg(c, C, J, s_, lw, light)
    for s_ in "RL":
        rig.draw_arm(c, C, J, pose, s_, lw, light)
    limb(c, [rig.add(J["C"], J["up"], -12), rig.add(J["neck_top"], J["up"], 16)],
         [40 * C["hs"] * C["bs"] ** .3] * 2, C["skin_d"], lw)
    g = rig.torso_geom(C, J)
    T, tw = g["T"], g["tw"]
    W = _TW(J)
    path = lambda: rig.torso_path(c, C, J, g)
    flat.cel(c, path, C["skin"], C["skin_d"], lw, light, C["sw"] * .22)
    if rim_col:
        flat.rim(c, path, rim_col, light, 4)
    c.save(); path(); c.clip()
    sdl = mix(C["skin"], C["skin_d"], .6)
    line(c, [W(0, T * .92), W(0, T * .2)], sdl, lw * .6)                       # the spine
    for sd in (-1, 1):                                                          # shoulder blades
        line(c, [W(sd * tw * .2, T * .82), W(sd * tw * .5, T * .7), W(sd * tw * .42, T * .56)], sdl, lw * .5)
    # the angavastram from behind: a diagonal band from the left shoulder (screen left from behind) to the right hip
    band = [W(-tw * 1.1, T * 1.05), W(-tw * .45, T * 1.1), W(tw * 1.1, T * .12), W(tw * 1.1, -T * .05),
            W(tw * .55, -T * .05)]
    smooth_path(c, band); fill_ink(c, C["top_col"], lw * .8)
    line(c, [W(-tw * .45, T * 1.1), W(tw * 1.1, T * .12)], C["drape_border"], C["sw"] * .16)
    c.restore()
    # the head from behind: ears out at the sides, the bald skull, the shikha down the back
    H = Head(C, 0.0)
    c.save(); c.translate(*J["head"]); c.rotate(J["head_rot"])
    rx, ry = H.rx, H.ry
    for sd in (-1, 1):
        ell_path(c, sd * rx * .98, ry * .1, ry * .17, ry * .27); fill_ink(c, C["skin"], lw)
    ol = H.outline()
    hp = lambda: _path_pts(c, ol)
    flat.cel(c, hp, C["skin"], C["skin_d"], lw, light, rx * .2)
    if rim_col:
        flat.rim(c, hp, rim_col, light, 3.5)
    ell_path(c, -rx * .25, -ry * .5, rx * .3, ry * .1, -.3); src(c, C.get("skin_l", C["skin"])); c.fill()
    c.restore()
    if pose.get("worn"):
        rig._items.draw_worn(c, C, J, pose, lw, "torso")
    J2 = dict(J, ht=0.0)
    draw_shikha(c, C, J2, pose, lw)
    if pose.get("worn"):
        rig._items.draw_worn(c, C, J, pose, lw, "head")


def _TW(J):
    from . import rig
    return lambda u, v: rig._T(J, u, v)


# ------------------------------------------------------------------ shikha
def draw_shikha(c, C, J, pose, lw):
    """The shikha (reference): a long, wavy lock of dark hair growing from the back of the crown, falling behind the
    head and over the shoulder to the chest. Several locks with wavy, uneven edges and wispy tapering ends, flat
    strand bands in two tones; it sways."""
    if C["hair"] != "shikha":
        return
    H = Head(C, J["ht"])
    rx, ry = H.rx, H.ry
    t = float(pose.get("t", 0.0))
    k_ = rx / ry
    # 3D centre line (x0, y, z) in head units: the crown, behind the ear, over the shoulder, down the chest
    P3 = [(0.0, -.78, -.5), (-.25 * k_, -.3, -.86), (-.85 * k_, .4, -.8), (-1.5 * k_, 1.05, -.6),
          (-2.05 * k_, 1.7, -.42), (-2.4 * k_, 2.4, -.3), (-2.55 * k_, 3.1, -.22), (-2.5 * k_, 3.8, -.18)]
    n = 28
    cl = []
    for i in range(n + 1):
        u = i / n * (len(P3) - 1)
        j = min(len(P3) - 2, int(u))
        f = u - j
        p0, p1 = P3[j], P3[j + 1]
        pm = P3[max(0, j - 1)]; p2 = P3[min(len(P3) - 1, j + 2)]
        # Catmull-Rom between the control points
        q = [0.5 * ((2 * p0[d]) + (-pm[d] + p1[d]) * f + (2 * pm[d] - 5 * p0[d] + 4 * p1[d] - p2[d]) * f * f +
                    (-pm[d] + 3 * p0[d] - 3 * p1[d] + p2[d]) * f ** 3) for d in range(3)]
        k = i / n
        sway = math.sin(t * 1.15 + k * 1.6) * .1 * k * k + math.sin(t * 2.3 + k * 3.0) * .03 * k
        wav = math.sin(k * 11.0 + .5) * .1 * k
        X = (q[0] + sway + wav) * ry * H.ca + q[2] * ry * H.sa
        cl.append((X, q[1] * ry, k))

    def ribbon(off, wscale, k0, k1, phase):
        """One lock along the centre line, offset `off` (share of the main width), with wavy edges."""
        L, R = [], []
        idx = [i for i in range(n + 1) if k0 <= cl[i][2] <= k1 + 1e-9]
        for i in idx:
            x, y, k = cl[i]
            q0 = cl[max(0, i - 1)]; q1 = cl[min(n, i + 1)]
            dx, dy = q1[0] - q0[0], q1[1] - q0[1]
            nn = math.hypot(dx, dy) or 1.0
            nx, ny = -dy / nn, dx / nn
            # main width: grows from the root, full over the shoulder, tapers to a fine tip
            w = ry * (.1 + .2 * min(1.0, k / .25)) * (1 - max(0.0, (k - .55) / .45) ** 1.6)
            w *= wscale
            u = (k - k0) / max(1e-6, k1 - k0)
            taper = 1 - max(0.0, (u - .55) / .45) ** 1.4 if k1 < 1.0 or k0 > 0 else 1.0
            w = max(ry * .006, w * taper)
            cx = x + nx * off * ry * .28 * min(1.0, k / .5)
            cy = y + ny * off * ry * .28 * min(1.0, k / .5)
            wl = w * (1 + .16 * math.sin(k * 23 + phase))
            wr = w * (1 + .16 * math.sin(k * 19 + phase * 1.7 + 1.0))
            L.append((cx + nx * wl, cy + ny * wl)); R.append((cx - nx * wr, cy - ny * wr))
        return L, R

    c.save(); c.translate(*J["head"]); c.rotate(J["head_rot"])
    hair, hd_, hl = C["hair_col"], C["hair_d"], flat.lighter(C["hair_col"], .2)
    locks = [ribbon(0.0, 1.0, 0.0, .78, 0.0), ribbon(-.55, .5, .55, 1.0, 1.3), ribbon(.15, .62, .6, .97, 2.1),
             ribbon(.7, .42, .58, .9, 3.4)]
    for L, R in locks:
        if len(L) < 2:
            continue
        smooth_path(c, L + list(reversed(R))); fill_ink(c, hair, lw * .75)
    # flat strand bands (two tones) along the main lock and the long tail
    for (L, R), bands in ((locks[0], ((.35, hd_), (-.3, hl), (.05, hd_))), (locks[1], ((.1, hl),)),
                          (locks[2], ((-.1, hd_),))):
        for off, col in bands:
            strand = [(a[0] * (.5 + off) + b[0] * (.5 - off), a[1] * (.5 + off) + b[1] * (.5 - off))
                      for a, b in zip(L[1:-1], R[1:-1])]
            if len(strand) >= 2:
                smooth_path(c, strand, close=False)
                src(c, col); c.set_line_width(ry * .028); c.set_line_cap(cairo.LINE_CAP_ROUND); c.stroke()
    c.restore()


# ------------------------------------------------------------------ legs: dhoti, feet, sandals
def draw_leg(c, C, J, s_, lw, light):
    from . import rig
    if C["bottom"] != "dhoti":
        return rig.draw_leg(c, C, J, s_, lw, light)
    hp, kn, an = J["hip"][s_], J["knee"][s_], J["ankle"][s_]
    far = J["depth"][s_] > .15
    pc = C["bottom_col"]
    pd = C["bottom_d"]
    skin = C["skin"]
    if far:
        pc, pd, skin = flat.darker(pc, .92), flat.darker(pd, .92), flat.darker(skin, .92)
    hem = rig.lerp(kn, an, DHOTI_HEM)
    # bare ankle and the foot under the hem
    limb(c, [rig.lerp(kn, an, .78), an], [C["knee_w"] * .56, C["ankle_w"] * .6], skin, lw, C["skin_d"], light)
    draw_foot(c, C, J, s_, lw)
    # the dhoti leg (reference): slim, ankle length, the cloth a little looser than the leg and falling straight
    # (never a balloon wider than the shoulders); flat cel shading, diagonal drape folds, the red border at the hem
    out = -1 if hp[0] < J["P"][0] else 1
    hw = [C["thigh_w"] * .6, C["knee_w"] * .64, C["ankle_w"] * .84]
    pts_c = [hp, kn, hem]
    L_, R_ = [], []
    for i, p in enumerate(pts_c):
        a_ = pts_c[max(0, i - 1)]; b_ = pts_c[min(2, i + 1)]
        L_.append(_offp(p, a_, b_, hw[i]))
        R_.append(_offp(p, a_, b_, -hw[i]))
    top = rig.lerp(hp, kn, -.18)
    poly = [_offp(top, hp, kn, hw[0] * .9), L_[0], L_[1], L_[2], rig.lerp(L_[2], R_[2], .5), R_[2], R_[1], R_[0],
            _offp(top, hp, kn, -hw[0] * .9)]
    path = lambda: smooth_path(c, poly)
    flat.cel(c, path, pc, pd, lw, light, hw[1] * .28)
    c.save(); path(); c.clip()
    # drape folds: shallow U curves across the leg (cloth hanging from the waist knot), and a long fall line
    for k, (u0, u1, dv) in enumerate(((.12, .55, .3), (.45, .85, .18))):
        p0 = _offp(rig.lerp(hp, kn, u0), hp, kn, -out * hw[0] * .85)
        p1 = _offp(rig.lerp(hp, hem, u1), hp, hem, out * hw[1] * .95)
        m = rig.lerp(p0, p1, .5)
        m = (m[0], m[1] + C["knee_w"] * dv)
        line(c, [p0, rig.lerp(p0, m, .6), m, rig.lerp(m, p1, .5), p1], pd, lw * .5)
    line(c, [_offp(rig.lerp(hp, kn, .5), hp, kn, out * hw[0] * .35), _offp(rig.lerp(kn, hem, .9), kn, hem, out * hw[2] * .3)],
         pd, lw * .45)
    c.restore()
    # hem border: a band across the hem
    b_in = rig.lerp(hem, kn, .1)
    band = [_offp(b_in, kn, hem, hw[2] * 1.02), _offp(hem, kn, hem, hw[2]), rig.lerp(L_[2], R_[2], .5),
            _offp(hem, kn, hem, -hw[2]), _offp(b_in, kn, hem, -hw[2] * 1.02)]
    smooth_path(c, band); fill_ink(c, C["dhoti_border"] if not far else flat.darker(C["dhoti_border"], .9), lw * .7)


def _offp(p, a, b, d):
    """p moved d along the normal of the direction a -> b."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy) or 1.0
    return (p[0] - dy / n * d, p[1] + dx / n * d)


def _off(a, b, d):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy) or 1.0
    return (a[0] - dy / n * d, a[1] + dx / n * d)


def draw_foot(c, C, J, s_, lw):
    """Bare foot on a toe-ring sandal: flat brown sole, the toe ring and the strap; the sole's outer ink edge is
    exactly the ground line (rig.sole_y), like every rig shoe."""
    from . import rig
    if C["shoes"] != "toe-ring":
        return rig.draw_shoe(c, C, J, s_, lw)
    an = J["ankle"][s_]
    d = J["dirx"]
    k = abs(J["st"])
    ff = (J.get("feet_f") or {}).get(s_)
    if ff is not None:
        ff = max(-1.0, min(1.0, ff))
        d, k = (1 if ff >= 0 else -1), abs(math.sin(ff * 1.3))
    far = J["depth"][s_] > .15
    base = rig.sole_y(C, J, s_) - lw / 2
    ln = C["foot"] * (.62 + .8 * k)
    out = (-1 if s_ == "R" else 1) * (1 - k)
    fx = an[0] + d * ln * .42 * k + out * C["foot"] * .16
    hgt = C["foot"] * .36
    skin = C["skin"] if not far else flat.darker(C["skin"], .92)
    sole_col = C["shoes_col"] if not far else flat.darker(C["shoes_col"], .9)
    th = hgt * .28
    c.save(); c.translate(fx, base)
    if d < 0 or (k < .3 and out < 0):
        c.scale(-1 if (d < 0 if k >= .3 else out < 0) else 1, 1)
    # sole
    rr = th * .9
    flat.rrect_path(c, -ln * .95, -th, ln * 2.0, th, rr); fill_ink(c, sole_col, lw * .8)
    # the foot on it (front view: toes spread outwards; profile: toes forward)
    c.move_to(-ln * .85, -th)
    c.curve_to(-ln * .95, -th - hgt * .9, -ln * .4, -th - hgt * 1.3, -ln * .05, -th - hgt * 1.15)
    c.curve_to(ln * .45, -th - hgt * .85, ln * .95, -th - hgt * .45, ln * .98, -th - hgt * .12)
    c.curve_to(ln * 1.0, -th, ln * .9, -th, ln * .8, -th)
    c.close_path(); fill_ink(c, skin, lw * .85)
    # toes
    for i in range(4):
        tx = ln * (.9 - i * .14)
        line(c, [(tx, -th - hgt * (.08 + .04 * i)), (tx - ln * .02, -th - hgt * .01)], C["skin_dd"], lw * .4)
    # toe ring (big toe) and strap over the instep
    ell_path(c, ln * .78, -th - hgt * .28, hgt * .16, hgt * .14); fill_ink(c, sole_col, lw * .5)
    c.move_to(-ln * .3, -th - hgt * .95); c.curve_to(ln * .05, -th - hgt * 1.25, ln * .4, -th - hgt * .85,
                                                     ln * .55, -th - hgt * .55)
    src(c, INK); c.set_line_width(hgt * .3 + lw * .8); c.stroke()
    c.move_to(-ln * .3, -th - hgt * .95); c.curve_to(ln * .05, -th - hgt * 1.25, ln * .4, -th - hgt * .85,
                                                     ln * .55, -th - hgt * .55)
    src(c, sole_col); c.set_line_width(hgt * .3); c.stroke()
    c.restore()


def draw_dhoti_front(c, C, J, pose, lw, light):
    """The dhoti's front: the hip wrap, the pleated front panel (kachha pleats) falling from the waist knot to the
    ankles between the legs, its red border, and the drape folds sweeping from the knot towards the thighs."""
    from . import rig
    if C["bottom"] != "dhoti":
        return rig.draw_pelvis(c, C, J, lw)
    P = J["P"]
    W = _TW(J)
    ct = abs(J["ct"])
    sit = J.get("sit_w", 0.0) > .5
    kn_mid = rig.lerp(J["knee"]["R"], J["knee"]["L"], .5)
    an_mid = rig.lerp(J["ankle"]["R"], J["ankle"]["L"], .5)
    bot = rig.lerp(kn_mid, an_mid, .55 if sit else DHOTI_HEM - .04)
    tw = C["hipw"] * (.32 + .22 * ct) + 4
    bw = C["knee_w"] * (.42 + .3 * ct)
    sway = J["st"] * 10 + math.sin(float(pose.get("t", 0.0)) * 1.1) * 1.5
    pc, pd = C["bottom_col"], C["bottom_d"]
    # hip wrap (covers the leg roots): waist to the top of the thighs, no wider than the hips
    g = rig.torso_geom(C, J)
    hb = [W(-g["tb"] * .98, 10), W(g["tb"] * .98, 10), W(g["tb"] * 1.0, -C["thigh"] * .16),
          W(0, -C["thigh"] * .26), W(-g["tb"] * 1.0, -C["thigh"] * .16)]
    flat.cel(c, lambda: smooth_path(c, hb), pc, pd, lw, light, C["hipw"] * .3)
    # the pleated front panel, a little wider at the bottom, the pleat ends stepped at the hem
    top_y = 6
    tl, tr = W(-tw + J["st"] * 6, top_y), W(tw + J["st"] * 6, top_y)
    if sit:
        # seated: the pleats lie on the lap to the knees, then hang straight down between the shins
        bot = (kn_mid[0], kn_mid[1] + C["shin"] * .45)
    bl = (bot[0] - bw + sway, bot[1])
    br = (bot[0] + bw + sway, bot[1] - 4)
    n = 6
    hem = []
    for i in range(n + 1):
        u = i / n
        x = br[0] + (bl[0] - br[0]) * u
        y = br[1] + (bl[1] - br[1]) * u + (3 if i % 2 else -1) + 5 * math.sin(u * math.pi)
        hem.append((x, y))
    pts = [tl, tr] + hem
    if sit:
        kl = (kn_mid[0] - bw * .9, kn_mid[1] - C["knee_w"] * .3)
        kr = (kn_mid[0] + bw * .9, kn_mid[1] - C["knee_w"] * .3)
        pts = [tl, tr] + ([kr] if kr[0] > tr[0] else [kl]) + hem + ([kl] if kr[0] > tr[0] else [kr])
    path = lambda: poly_path(c, pts)
    flat.cel(c, path, pc, pd, lw, light, C["hipw"] * .2)
    c.save(); path(); c.clip()
    for i in range(1, n):
        u = i / n
        a_ = rig.lerp(tl, tr, u)
        b_ = hem[n - i]
        line(c, [a_, rig.lerp(a_, b_, .3), b_], pd if i % 2 else flat.darker(pd, .9), lw * .5)
        if i % 2 == 0:
            # a flat light band on every other pleat (the pleat faces towards the light)
            poly_path(c, [a_, rig.lerp(tl, tr, u + .5 / n), hem[n - i - 1] if n - i - 1 >= 0 else b_, b_])
            src(c, flat.lighter(pc, .12), .55); c.fill()
    # border stripe down the panel's outer edge and along the stepped hem
    line(c, [rig.lerp(tl, tr, .86), rig.lerp(hem[0], hem[1], .2)], C["dhoti_border"], C["hipw"] * .14)
    line(c, [(p[0], p[1] - C["hipw"] * .06) for p in hem], C["dhoti_border"], C["hipw"] * .12)
    c.restore()


# ------------------------------------------------------------------ torso: bare skin, anatomy, drape, mala
def draw_torso(c, C, J, pose, lw, light, rim_col=None):
    from . import rig
    if C["top"] != "angavastram":
        return rig.draw_torso(c, C, J, pose, lw, light, rim_col)
    g = rig.torso_geom(C, J)
    T, tw, tb, bx = g["T"], g["tw"], g["tb"], g["bx"]
    W = _TW(J)
    skin, sd = C["skin"], C["skin_d"]
    path = lambda: rig.torso_path(c, C, J, g)
    flat.cel(c, path, skin, sd, lw, light, C["sw"] * .22)
    if rim_col:
        flat.rim(c, path, rim_col, light, 4)
    _neck(c, C, J, g, lw, light)
    # anatomy on the bare side (character's right = screen left in a front view)
    c.save(); path(); c.clip()
    ct = J["ct"]
    sdl = mix(skin, sd, .6)
    # pectoral: flat shadow under the muscle + a line
    pts = [W(bx * .9 - 4, T * .74), W(-tw * .35 + bx * .6, T * .6), W(-tw * .8 + bx * .5, T * .66),
           W(-tw * .82 + bx * .5, T * .6), W(-tw * .35 + bx * .6, T * .54), W(bx * .9 - 4, T * .66)]
    smooth_path(c, pts); src(c, sdl); c.fill()
    line(c, [W(bx * .9, T * .72), W(-tw * .3 + bx * .6, T * .6), W(-tw * .78 + bx * .5, T * .67)], C["skin_dd"], lw * .5)
    # collar bone
    line(c, [W(bx * .9 - 10, T + 2), W(-tw * .4 + bx * .7, T - 6), W(-tw * .78 + bx * .6, T - 4)], C["skin_dd"], lw * .45)
    # areola (subtle)
    ell_path(c, *W(-tw * .45 + bx * .6, T * .64), 3.2, 2.6); src(c, mix(sd, C["skin_dd"], .4)); c.fill()
    # sternum and a hint of the upper abdomen
    line(c, [W(bx * .9, T * .9), W(bx * .9, T * .62)], sdl, lw * .5)
    for k in range(2):
        line(c, [W(bx * .9 - 18, T * (.44 - k * .14)), W(bx * .9 - 4, T * (.46 - k * .14))], sdl, lw * .45)
    # ribs / side shadow on the far edge
    c.restore()
    if "janeu" in C["acc"]:
        line(c, [W(tw * .45 + bx * .5, T + 6), W(-tw * .2, T * .45), W(-tb * 1.05, -4)], C["acc"]["janeu"] or "f4efe2",
             lw * .8)
    draw_drape(c, C, J, g, lw, light, pose)
    draw_mala(c, C, J, g, lw)


def _neck(c, C, J, g, lw, light):
    """Neck column and the trapezius slope to the shoulders (over the torso's top edge), skin, cel shaded; the
    sternocleidomastoid lines and the shadow under the jaw."""
    from . import rig
    T, tw, bx = g["T"], g["tw"], g["bx"]
    W = _TW(J)
    H = Head(C, J["ht"])
    rx, ry = H.rx, H.ry
    hx_, hy_ = J["head"]
    hr = J.get("head_rot", 0.0)

    def hw(p):
        return (hx_ + p[0] * math.cos(hr) - p[1] * math.sin(hr), hy_ + p[0] * math.sin(hr) + p[1] * math.cos(hr))
    # top of the neck inside the head: under the jaw (front) to the nape (back), turned with the head
    yn = ry * .55
    l_, r_ = H.bounds(yn)
    ntw = rx * .62
    cxn = (l_ + r_) / 2 * .7
    top_l = hw((cxn - ntw * (.75 + .35 * H.aa), yn))
    top_r = hw((cxn + ntw * (.75 + .35 * H.aa), yn))
    nb = C["neck"] * .35
    base_l = W(-rx * .78 + bx * .8, T + nb)
    base_r = W(rx * .78 + bx * .8, T + nb)
    sh_l = W(-tw * .97 + bx * .6, T - 22)
    sh_r = W(tw * .97 + bx * .6, T - 22)
    skin, sd = C["skin"], C["skin_d"]
    # trapezius: shoulder - neck base - neck base - shoulder, closed under the torso top
    # the fill follows exactly the ink curves below (a spline through these corners would bulge out past the
    # shoulder as an un-inked blob)
    ml, mr = rig.lerp(sh_l, base_l, .5), rig.lerp(sh_r, base_r, .5)
    c.move_to(*sh_l); c.curve_to(ml[0], ml[1] - 6, *rig.lerp(ml, base_l, .5), *base_l)
    c.line_to(*base_r); c.curve_to(*rig.lerp(mr, base_r, .5), mr[0], mr[1] - 6, *sh_r)
    c.line_to(*W(tw * .9 + bx * .6, T - 40)); c.line_to(*W(-tw * .9 + bx * .6, T - 40)); c.close_path()
    src(c, skin); c.fill()
    for a_, b_ in ((sh_l, base_l), (sh_r, base_r)):
        m = rig.lerp(a_, b_, .5)
        c.move_to(*a_); c.curve_to(m[0], m[1] - 6, *rig.lerp(m, b_, .5), *b_)
        src(c, INK); c.set_line_width(lw); c.set_line_cap(cairo.LINE_CAP_ROUND); c.stroke()
    neck = [base_l, top_l, top_r, base_r]
    path = lambda: poly_path(c, neck)
    flat.cel(c, path, skin, sd, 0, light, rx * .2)
    line(c, [base_l, top_l], INK, lw)
    line(c, [base_r, top_r], INK, lw)
    # shadow under the jaw and the neck muscles
    jl, jr = hw((cxn - ntw, ry * .82)), hw((cxn + ntw, ry * .82))
    poly_path(c, [top_l, top_r, rig.lerp(top_r, base_r, .35), rig.lerp(top_l, base_l, .3)]); src(c, sd); c.fill()
    del jl, jr
    for sx in (-1, 1):
        a_ = rig.lerp(top_l if sx < 0 else top_r, hw((cxn, yn)), .3)
        b_ = W(sx * rx * .12 + bx * .8, T + 2)
        line(c, [a_, b_], C["skin_dd"], lw * .45)
    # the pit of the throat
    ell_path(c, *W(bx * .85, T + 4), rx * .1, 3); src(c, sd); c.fill()


def _drape_pts(C, J, g):
    T, tw, tb, bx = g["T"], g["tw"], g["tb"], g["bx"]
    W = _TW(J)
    top = [W(tw * .22 + bx * .7, T + 12), W(tw * .62 + bx * .6, T + 4), W(tw * 1.04 + bx * .5, T - 20),
           W(tw * 1.08 + bx * .4, T * .62)]
    side = [W(tb * 1.12, T * .22), W(tb * 1.16, -T * .08)]
    hem = [W(tb * .55, -T * .3), W(-tb * .4, -T * .42), W(-tb * 1.06, -T * .3)]
    if J.get("sit_w", 0) > .5:
        hem = [W(tb * .9, -T * .06), W(-tb * .3, -T * .14), W(-tb * 1.15, -T * .1)]   # seated: rests on the lap
    edge = [W(-tw * 1.02 + bx * .3, T * .02), W(-tw * .5 + bx * .5, T * .4), W(tw * .02 + bx * .6, T * .78)]
    return top, side, hem, edge


def draw_drape(c, C, J, g, lw, light, pose):
    """Angavastram across the chest from the left shoulder (screen right in a front view) to the right hip, the
    bare right shoulder and chest showing; flat fold bands and the dark red border."""
    T, tw, tb, bx = g["T"], g["tw"], g["tb"], g["bx"]
    W = _TW(J)
    top, side, hem, edge = _drape_pts(C, J, g)
    col, dk = C["top_col"], C["top_d"]
    poly = top + side + hem + edge
    path = lambda: smooth_path(c, poly)
    flat.cel(c, path, col, dk, lw, light, C["sw"] * .2)
    c.save(); path(); c.clip()
    # fold bands: flat darker strips parallel to the diagonal upper edge (from the left shoulder to the right hip)
    for k, (a0, a1) in enumerate(((.16, .2), (.34, .37), (.55, .59))):
        p0 = rig_lerp(top[1], side[1], a0); p1 = rig_lerp(top[1], side[1], a1)
        q0 = rig_lerp(edge[0], hem[2], a0 * 1.6); q1 = rig_lerp(edge[0], hem[2], a1 * 1.6)
        poly_path(c, [p0, p1, q1, q0]); src(c, dk, .7); c.fill()
        line(c, [p1, q1], flat.darker(dk, .85), lw * .45)
    # the dark red border along the upper edge (with a thin light line) and the hem
    line(c, [edge[0], edge[1], edge[2], top[0]], C["drape_border"], C["sw"] * .2)
    line(c, [hem[0], hem[1], hem[2]], C["drape_border"], C["sw"] * .16)
    c.restore()
    line(c, [rig_lerp(edge[0], edge[1], .05), edge[1], edge[2], top[0]], INK, lw * .9)


def rig_lerp(a, b, k):
    return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)


def draw_end_back(c, C, J, pose, lw, light):
    """Part of the angavastram falling behind the left shoulder (seen past the hip in a turned view)."""
    return


def draw_end_front(c, C, J, pose, lw, light):
    """The angavastram's free end (reference): gathered at the left hip, it falls in soft folds to about the knee,
    flaring a little, the pleat ends stepped and the red border along its outer edge and hem; it sways. Seated, it
    lies along the near thigh on the lap and drops a short way over the thigh's side (never down through the seat)."""
    if C["top"] != "angavastram":
        return
    from . import rig
    g = rig.torso_geom(C, J)
    tb = g["tb"]
    W = _TW(J)
    t = float(pose.get("t", 0.0))
    ct = abs(J["ct"])
    if J["dirx"] < 0 and abs(J["st"]) > .5:
        return                       # turned left: the free end is on the far side
    col, dk = C["top_col"], C["top_d"]
    bd = C["drape_border"]
    sw_ = math.sin(t * 1.3 + 1.0) * 4
    if J.get("sit_w", 0.0) > .5:
        # seated: the end falls from the left hip over the side of the thigh to the seat (a short drop), and is
        # hidden behind the body when that hip is the far one
        side = "L"
        if J["depth"][side] > .15:
            return
        hp = J["hip"][side]
        out = 1 if hp[0] >= J["P"][0] else -1
        w_ = C["thigh_w"] * .75
        x0 = hp[0] + out * C["thigh_w"] * .35
        y0 = hp[1] - C["thigh_w"] * .45
        drop = C["thigh_w"] * 1.25
        pts = [(x0 - out * w_ * .2, y0), (x0 + out * w_ * .8, y0 + 2), (x0 + out * w_ * .95 + sw_ * .5, y0 + drop * .9),
               (x0 + out * w_ * .55 + sw_ * .5, y0 + drop * 1.02), (x0 + out * w_ * .2 + sw_ * .4, y0 + drop * .94),
               (x0 - out * w_ * .1 + sw_ * .3, y0 + drop)]
        path = lambda: smooth_path(c, pts)
        flat.cel(c, path, col, dk, lw, light, w_ * .25)
        c.save(); path(); c.clip()
        line(c, [(p[0], p[1] - drop * .12) for p in pts[2:]], bd, w_ * .14)
        line(c, [rig.lerp(pts[0], pts[1], .5), rig.lerp(pts[3], pts[4], .5)], dk, lw * .5)
        c.restore()
        return
    L_ = C["thigh"] * 1.0
    top_l = W(tb * .4, 4)
    top_r = W(tb * 1.06 + 4, -2)
    wid = (top_r[0] - top_l[0]) * (.75 + .25 * ct)
    top_l = (top_r[0] - wid, top_l[1])
    y0 = max(top_l[1], top_r[1])
    flare = wid * .28
    # the hem: stepped pleat ends, longer on the outer side
    n = 6
    hem = []
    for i in range(n + 1):
        u = i / n
        x = top_l[0] - flare * .4 + (wid + flare * 1.4) * u + sw_ * (1.0 + .5 * u)
        y = y0 + L_ * (.9 + .14 * u) + (5 if i % 2 else -2)
        hem.append((x, y))
    right = [(top_r[0] + flare * .3 + sw_ * .4, y0 + L_ * .35), (top_r[0] + flare * .8 + sw_ * .8, y0 + L_ * .7)]
    left = [(top_l[0] - flare * .3 + sw_ * .6, y0 + L_ * .66), (top_l[0] - flare * .05 + sw_ * .2, y0 + L_ * .3)]
    pts = [top_l, top_r] + right + list(reversed(hem)) + left
    path = lambda: smooth_path(c, pts)
    flat.cel(c, path, col, dk, lw, light, wid * .22)
    c.save(); path(); c.clip()
    # soft folds: flat dark bands that fan out from the gathered top towards the hem
    for k in range(3):
        u0, u1 = .18 + k * .27, .3 + k * .27
        a0 = rig.lerp(top_l, top_r, .25 + k * .25)
        b0, b1 = hem[min(n, int(u0 * n))], hem[min(n, int(u1 * n) + 1)]
        poly_path(c, [a0, b1, b0]); src(c, dk, .55); c.fill()
        line(c, [a0, rig.lerp(b0, b1, .5)], flat.darker(dk, .85), lw * .45)
    # border: along the outer edge and above the hem
    line(c, [top_r] + right + [hem[-1]], bd, wid * .1)
    line(c, [(p[0], p[1] - L_ * .1) for p in hem], bd, wid * .12)
    c.restore()


def T_(g):
    return g["T"]


def drape_cap(c, C, J, s_, lw, light):
    """Front arm on the drape side: the angavastram lies flat over the shoulder (reference), following the
    deltoid's own contour down to the top of the upper arm, its lower edge bordered; it joins the cloth on the chest
    (no ink along that seam) and never puffs out beyond the arm like a cap sleeve."""
    if C["top"] != "angavastram" or s_ != "L":
        return
    from . import rig
    sh, el, ha = J["sh"][s_], J["elbow"][s_], J["hand"][s_]
    if ha[1] < el[1] - C["fore"] * .3 and rig.dist(sh, el) < C["upper"] * .8:
        return           # the forearm raised in front of the shoulder (point-up): the arm covers the shoulder cloth
    wv = (ha[0] - el[0], ha[1] - el[1])
    wl = math.hypot(*wv) or 1.0
    wrist = (ha[0] - wv[0] / wl * C["hand_r"] * .55, ha[1] - wv[1] / wl * C["hand_r"] * .55)
    pts, joint, info = arm_outline(C, J, s_, wrist)
    so, nu = info["so"], info["nu"]
    ux, uy = info["u"]
    L1 = info["L1"]
    hu = C["upper_w"] * .5
    g = rig.torso_geom(C, J)
    W = _TW(J)

    def at_u(t, w):
        return (sh[0] + ux * L1 * t + nu[0] * w, sh[1] + uy * L1 * t + nu[1] * w)
    o_end = .27
    i_end = .2
    outer = [at_u(t, so * (_prof(ARM_UPPER["o"], t) * hu + .8)) for t in (0.0, .1, .19, o_end)]
    inner = at_u(i_end, -so * (_prof(ARM_UPPER["i"], i_end) * hu + .8))
    # the hem hangs in a soft curve across the arm (the cloth's weight), not a straight cut with a corner
    mid = at_u((o_end + i_end) * .5 + .05, so * hu * .1)
    neck_side = W(g["tw"] * .55 + g["bx"] * .6, g["T"] + 2)
    trap = pts[0]
    edge = [neck_side, rig.lerp(neck_side, trap, .55), trap] + outer + [mid, inner]
    fill = edge + [W(g["tw"] * .5 + g["bx"] * .6, g["T"] * .8)]
    col, dk = C["top_col"], C["top_d"]

    def path():
        smooth_path(c, edge, close=False)
        c.line_to(*fill[-1]); c.close_path()
    flat.cel(c, path, col, dk, 0, light, C["upper_w"] * .18)
    c.save(); path(); c.clip()
    smooth_path(c, [rig.lerp(outer[-2], outer[-1], .4), outer[-1], mid, inner, rig.lerp(inner, fill[-1], .15)],
                close=False)
    src(c, C["drape_border"]); c.set_line_width(C["upper_w"] * .2); c.stroke()
    line(c, [rig.lerp(neck_side, trap, .5), at_u(.16, so * hu * .2)], dk, lw * .5)
    c.restore()
    smooth_path(c, edge, close=False)
    src(c, INK); c.set_line_width(lw * .9); c.set_line_join(cairo.LINE_JOIN_ROUND); c.stroke()


def draw_mala(c, C, J, g, lw):
    """Rudraksha mala: big brown beads round the neck, hanging to mid chest (front half only)."""
    if "rudraksha" not in C["acc"]:
        return
    T, tw, bx = g["T"], g["tw"], g["bx"]
    W = _TW(J)
    col = C["acc"]["rudraksha"] or "5c2a14"
    ct = abs(J["ct"])
    n = 25
    r = C["head_ry"] * .085
    pts = []
    for i in range(n):
        s = -1 + 2 * i / (n - 1)
        u = s * C["head_rx"] * 1.0 * (.4 + .6 * ct) + bx * .8 + J["st"] * 6 * (1 - s * s)
        v = T + 10 - (1 - s * s) ** 1.1 * T * .42 - abs(s) * 4
        pts.append(W(u, v))
    for p in pts:
        ell_path(c, p[0], p[1], r, r); fill_ink(c, col, lw * .45)
        ell_path(c, p[0] - r * .3, p[1] - r * .3, r * .3, r * .25); src(c, flat.lighter(col, .35)); c.fill()


def arm_extras(c, C, J, s_, lw, far):
    """Rudraksha band on the upper arm and bracelet at the wrist (drawn over the arm, before the hand)."""
    from . import rig
    sh, el, ha = J["sh"][s_], J["elbow"][s_], J["hand"][s_]
    acc = C["acc"]
    col = acc.get("armbands") or acc.get("rudraksha") or "5c2a14"
    if far:
        col = flat.darker(col, .9)

    def band(a, b, at, width, nb, r):
        p = rig.lerp(a, b, at)
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / n, dx / n
        for i in range(nb):
            q = -1 + 2 * i / (nb - 1)
            ell_path(c, p[0] + nx * q * width * .5, p[1] + ny * q * width * .5, r, r * 1.05)
            fill_ink(c, col, lw * .4)
    if "armbands" in acc:
        band(sh, el, .38, C["upper_w"] * 1.02, 5, C["upper_w"] * .14)
    if "bracelets" in acc:
        wv = (ha[0] - el[0], ha[1] - el[1])
        wl = math.hypot(*wv) or 1.0
        wrist = (ha[0] - wv[0] / wl * C["hand_r"] * .75, ha[1] - wv[1] / wl * C["hand_r"] * .75)
        band(el, wrist, .9, C["wrist_w"] * 1.2, 5, C["wrist_w"] * .17)


def draw_lotus_legs(c, C, J, pose, lw, light):
    """Placeholder until padmasana is drawn (filled in below)."""
    return


# ------------------------------------------------------------------ hands (detail tier + mudras for any tier)
def draw_hand(c, C, J, pose, s_, lw, light, layer="all"):
    """Realistic flat hands: palm, fingers and thumb as flat shapes with fine inner lines. Returns False to let the
    rig draw a kind this tier has no shape for."""
    from . import rig
    kind = pose.get("hand_kind", {}).get(s_, "relax")
    hd_tier = is_hd(C)
    if hd_tier:
        return draw_hand_hd(c, C, J, pose, s_, lw, light, layer)
    if kind not in ("hip", "abhaya", "gyan", "dhyana", "roller"):
        return False
    r = C["hand_r"]
    far = J["depth"][s_] > .15
    skin = C["skin"] if not far else flat.darker(C["skin"], .92)
    sd = C["skin_d"]
    sdd = C.get("skin_dd", flat.darker(C["skin"], .66))
    ang = rig._hand_angle(J, s_)
    h = J["hand"][s_]
    nrm = (-math.sin(ang), math.cos(ang))
    inward = 1 if h[0] < J["P"][0] else -1
    pref = (J["dirx"] if abs(J["st"]) > .3 else inward, -.4)
    flip = 1 if nrm[0] * pref[0] + nrm[1] * pref[1] >= 0 else -1
    lwi = lw * .85
    c.save(); c.translate(*h)
    if kind in ("abhaya", "open-up", "point-up"):
        c.rotate(-math.pi / 2 + (.18 if h[0] > J["P"][0] else -.18))
        flip = 1 if h[0] < J["C"][0] else -1
    elif kind == "dhyana":
        c.rotate(0.0 if h[0] < J["P"][0] else math.pi)
        flip = 1
    elif kind == "roller":
        c.rotate(math.pi / 2 if True else 0)
        flip = 1 if h[0] < J["C"][0] else -1
    else:
        c.rotate(ang)

    def palm(x0=-.6, x1=.55, hw0=.36, hw1=.42):
        pts = [(x0 * r, -hw0 * r), (x1 * r, -hw1 * r), (x1 * r + .05 * r, hw1 * r * .9), (x0 * r, hw0 * r)]
        smooth_path(c, pts); fill_ink(c, skin, lw)

    def finger(a, b, w, col=None):
        capsule_path(c, a, b, w * r, w * r * .85); fill_ink(c, col or skin, lwi)

    def thumb(x0, y0, x1, y1):
        capsule_path(c, (x0 * r, flip * y0 * r), (x1 * r, flip * y1 * r), .17 * r, .14 * r); fill_ink(c, skin, lwi)

    if kind in ("relax", "hip"):
        # fingers together, a little curled; the thumb along the side
        thumb(-.25, .32, .45, .5)
        palm()
        pts = [(.42 * r, -.4 * r), (1.15 * r, -.36 * r), (1.55 * r, -.12 * r), (1.5 * r, .2 * r), (1.1 * r, .38 * r),
               (.45 * r, .4 * r)]
        if kind == "hip":
            pts = [(.42 * r, -.4 * r), (1.05 * r, -.42 * r), (1.45 * r, -.25 * r), (1.5 * r, .1 * r),
                   (1.15 * r, .38 * r), (.45 * r, .4 * r)]
        smooth_path(c, pts); fill_ink(c, skin, lwi)
        for k in (-.14, .1):
            line(c, [(.75 * r, k * r), (1.32 * r, k * r + .04 * r)], sdd, lw * .4)
        line(c, [(.42 * r, -.32 * r), (.47 * r, .32 * r)], sd, lw * .45)
    elif kind in ("fist", "grip", "roller"):
        if layer in ("all", "back"):
            palm(-.6, .45, .36, .44)
        if layer in ("all", "front"):
            for i in range(4):
                y = (-.36 + i * .25) * r
                ell_path(c, .58 * r, y, .2 * r, .14 * r); fill_ink(c, skin, lwi)
            capsule_path(c, (-.05 * r, -flip * .5 * r), (.55 * r, -flip * .62 * r), .15 * r, .13 * r)
            fill_ink(c, skin, lwi)
    elif kind in ("point", "point-up") and kind != "point-up" or kind == "point-up":
        palm(-.6, .45, .36, .42)
        finger((.4 * r, -flip * .3 * r), (1.75 * r, -flip * .32 * r), .12)
        for i in range(3):
            y = flip * (-.06 + i * .19) * r
            ell_path(c, .56 * r, y, .17 * r, .1 * r); fill_ink(c, skin, lwi)
        thumb(-.05, .48, .45, .45)
    elif kind in ("open", "open-up", "open-flat", "abhaya"):
        spread = .16 if kind != "abhaya" else .06
        thumb(-.2, .4, .5, .78 if kind != "abhaya" else .62)
        palm()
        for i in range(4):
            yy = (-.3 + i * .2) * r
            a_ = (i - 1.5) * spread
            ln_ = (1.0 + (.12 if i in (1, 2) else 0) - (.12 if i == 3 else 0)) * r
            tip = (.5 * r + ln_ * math.cos(a_), yy + ln_ * math.sin(a_))
            finger((.48 * r, yy), tip, .1)
        if kind == "abhaya":
            line(c, [(-.3 * r, -.1 * r), (.3 * r, .05 * r)], sd, lw * .4)
    elif kind == "gyan":
        # thumb and index finger touch in a ring; the other three fingers stay straight
        palm()
        for i in range(3):
            yy = (-.1 + i * .2) * flip * r
            finger((.48 * r, yy), (1.4 * r - i * .08 * r, yy + flip * .05 * r), .1)
        c.new_sub_path(); c.arc(.72 * r, -flip * .38 * r, .2 * r, 0, 2 * math.pi)
        src(c, INK); c.set_line_width(.13 * r + lwi); c.stroke()
        c.new_sub_path(); c.arc(.72 * r, -flip * .38 * r, .2 * r, 0, 2 * math.pi)
        src(c, skin); c.set_line_width(.13 * r); c.stroke()
    elif kind == "dhyana":
        # palm up, seen nearly edge-on: a flat hand pointing towards the body's centre, the thumb tip raised
        flat.rrect_path(c, -.7 * r, -.2 * r, 1.9 * r, .4 * r, .2 * r); fill_ink(c, skin, lw)
        line(c, [(.3 * r, -.02 * r), (1.1 * r, -.02 * r)], sdd, lw * .4)
        capsule_path(c, (.1 * r, -.2 * r), (.75 * r, -.45 * r), .13 * r, .11 * r); fill_ink(c, skin, lwi)
    else:
        c.restore()
        return False
    c.restore()
    return True


# ------------------------------------------------------------------ padmasana (seated cross-legged)
def lotus_pose(C, pose, x, ground):
    """Seated cross-legged on the ground: the pelvis just above the ground, the knees out to the sides resting on
    it (the rig's ankle targets are the knee rests, so the ground-contact telemetry sees the figure supported),
    the feet up on the opposite thighs (drawn by draw_lotus_legs)."""
    spread = C["thigh"] * .92
    ay = ground - C["ankle_h"]
    pose["feet"] = {"R": (x - spread, ay), "L": (x + spread, ay)}
    pose["feet_fixed"] = True
    hip_h = max(4.0, C["thigh_w"] * .7 - C["ankle_h"])
    pose["hipk"] = hip_h / C["leg"]
    pose["sit_w"] = 1.0
    pose["sit_act"] = 1.0
    pose["lotus"] = True
    pose["x"] = x
    pose["lotus_knees"] = {"R": (x - spread, ground - C["knee_w"] * .55), "L": (x + spread, ground - C["knee_w"] * .55)}


def draw_lotus_legs(c, C, J, pose, lw, light):
    """Padmasana: the crossed legs in the dhoti as flat shapes on the ground, both feet sole-up on the thighs."""
    g = pose.get("ground", 0.0)
    P = J["P"]
    x = P[0]
    kn = pose.get("lotus_knees") or {"R": J["knee"]["R"], "L": J["knee"]["L"]}
    kR, kL = kn["R"], kn["L"]
    if kR[0] > kL[0]:
        kR, kL = kL, kR
    kw = C["knee_w"]
    pc, pd = C["bottom_col"], C["bottom_d"]
    ct = abs(J["ct"])
    # back block: thighs and seat
    top = P[1] - C["thigh_w"] * .2
    pts = [(kR[0] - kw * .7, g), (kR[0] - kw * .9, g - kw * .9), (kR[0] - kw * .2, g - kw * 1.5),
           (x - C["hipw"] * 1.3, top), (x, top - 4), (x + C["hipw"] * 1.3, top), (kL[0] + kw * .2, g - kw * 1.5),
           (kL[0] + kw * .9, g - kw * .9), (kL[0] + kw * .7, g)]
    flat.cel(c, lambda: smooth_path(c, pts), pc, pd, lw, light, kw * .4)
    # the shins crossing in front (far one first), each ending in a sole-up foot on the other thigh
    skin = C["skin"]
    for k, (a_, b_) in enumerate(((kL, (x - C["thigh"] * .32, g - kw * 1.25)), (kR, (x + C["thigh"] * .32, g - kw * .95)))):
        shin = [a_, rig_lerp(a_, b_, .55), b_]
        limb(c, [shin[0], shin[2]], [kw * 1.5, kw * 1.25], pc if k else flat.darker(pc, .94), lw, pd, light)
        # hem border near the ankle and the foot, sole up
        hb = rig_lerp(a_, b_, .82)
        line(c, [_offp(hb, a_, b_, kw * .62), _offp(hb, a_, b_, -kw * .62)], C["dhoti_border"], kw * .28)
        fx, fy = b_
        dirx = 1 if b_[0] > a_[0] else -1
        c.save(); c.translate(fx + dirx * kw * .55, fy - kw * .05)
        c.rotate(-dirx * .5)
        ln = C["foot"] * 1.05
        c.move_to(-ln * .5, kw * .3)
        c.curve_to(-ln * .6, -kw * .4, ln * .3, -kw * .55, ln * .7, -kw * .2)
        c.curve_to(ln * .9, kw * .05, ln * .6, kw * .45, -ln * .5, kw * .3)
        c.close_path(); fill_ink(c, skin, lw * .85)
        ell_path(c, ln * .1, -kw * .05, ln * .45, kw * .2); src(c, C.get("skin_l", skin), .8); c.fill()
        for i in range(4):
            ell_path(c, ln * (.62 + .02 * i) * dirx * 0 + ln * .68, -kw * (.28 - i * .14), kw * .09, kw * .07)
            fill_ink(c, skin, lw * .4)
        c.restore()
    # the pleats falling between the knees onto the ground
    pl = [(x - kw * .5, top + kw * .4), (x + kw * .5, top + kw * .4), (x + kw * .9, g), (x - kw * .9, g)]
    poly_path(c, pl); fill_ink(c, pc, lw * .8)
    line(c, [(x + kw * .3, top + kw * .5), (x + kw * .6, g - 2)], C["dhoti_border"], kw * .2)
    del ct


# ------------------------------------------------------------------ arms (detail tier)
# half-width profiles along a bone (t: 0 at the proximal joint, 1 at the distal one), shares of the bone's base
# half width: "o" = the outer (lateral) contour, "i" = the inner (medial) one. Deltoid cap and biceps on the upper
# arm, the brachioradialis swell below the elbow tapering to a slim wrist on the forearm (reference image).
ARM_UPPER = {"o": ((0.0, .95), (.14, 1.14), (.3, 1.1), (.5, .97), (.75, .9), (1.0, .86)),
             "i": ((.2, .92), (.36, 1.0), (.56, 1.06), (.8, .94), (1.0, .86))}
ARM_FORE = {"o": ((0.0, 1.0), (.18, 1.1), (.4, 1.0), (.7, .82), (1.0, .7)),
            "i": ((0.0, 1.0), (.22, 1.04), (.5, .9), (.8, .78), (1.0, .7))}


def _prof(tab, t):
    if t <= tab[0][0]:
        return tab[0][1]
    for (t0, v0), (t1, v1) in zip(tab, tab[1:]):
        if t <= t1:
            u = (t - t0) / max(1e-9, t1 - t0)
            u = u * u * (3 - 2 * u)
            return v0 + (v1 - v0) * u
    return tab[-1][1]


def _seg_x(p1, p2, q1, q2):
    """Intersection point of segments p1-p2 and q1-q2, or None."""
    d1 = (p2[0] - p1[0], p2[1] - p1[1])
    d2 = (q2[0] - q1[0], q2[1] - q1[1])
    den = d1[0] * d2[1] - d1[1] * d2[0]
    if abs(den) < 1e-9:
        return None
    w = (q1[0] - p1[0], q1[1] - p1[1])
    a = (w[0] * d2[1] - w[1] * d2[0]) / den
    b = (w[0] * d1[1] - w[1] * d1[0]) / den
    if 0 <= a <= 1 and 0 <= b <= 1:
        return (p1[0] + d1[0] * a, p1[1] + d1[1] * a)
    return None


CREASE_BEND = .6             # G15: an elbow bent more than this (rad) shows a crease; less: a smooth inner contour
SHOULDER_ROUND = .35         # G15: how fast the shoulder line past the trapezius point curves down round the deltoid
SHOULDER_SLOPE = .3          # G15: the shoulder line's fall outwards past the trapezius point (dy per dx)


def arm_outline(C, J, s_, wrist):
    """Outline of a bare detail-tier arm as ONE contour (no ball joints): -> (points from the shoulder top round the
    deltoid, down the outer side, round the wrist and back up the inner side to the armpit; the joint point that
    closes the fill inside the torso; info for the inner detail lines). The concave side of a bent elbow is cut at
    the crossing of its two contours (a crease, never a loop); the convex side rounds the elbow."""
    from . import rig
    sh, el = J["sh"][s_], J["elbow"][s_]
    hu, hf = C["upper_w"] * .5, C["fore_w"] * .5
    out = -1 if sh[0] <= J["P"][0] else 1

    def unit(a, b):
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = math.hypot(dx, dy) or 1.0
        return dx / n, dy / n, n
    ux, uy, L1 = unit(sh, el)
    fx, fy, L2 = unit(el, wrist)
    nu, nf = (-uy, ux), (-fy, fx)
    # the outer contour's side (+1: along +normal): lateral for a hanging arm, the top for a raised one
    so = 1 if nu[0] * out - nu[1] * .5 >= 0 else -1
    N = 7

    # shoulder top: the outer contour starts on the torso's trapezius line (engine/hd._neck), so the deltoid grows
    # out of the shoulder slope; where the torso's shoulder corner lies further out than the deltoid (a turned body)
    # the deltoid swells to meet it (no notch between the torso's edge and the arm)
    g = rig.torso_geom(C, J)
    W = _TW(J)
    trap = W(out * g["tw"] * .97 + g["bx"] * .6, g["T"] - 22)
    reach = (trap[0] - sh[0]) * nu[0] * so + (trap[1] - sh[1]) * nu[1] * so
    extra = max(0.0, reach - _prof(ARM_UPPER["o"], 0.0) * hu)

    def side(sign, tab_u, tab_f, t0):
        up_ = []
        for k in range(N + 1):
            t = t0 + (1 - t0) * k / N
            w = _prof(tab_u, t) * hu
            if sign == so and t < .4:
                w += extra * (1 - t / .4) ** 2
            up_.append((sh[0] + ux * L1 * t + nu[0] * w * sign, sh[1] + uy * L1 * t + nu[1] * w * sign))
        fo = []
        for k in range(N + 1):
            t = k / N
            w = _prof(tab_f, t) * hf
            fo.append((el[0] + fx * L2 * t + nf[0] * w * sign, el[1] + fy * L2 * t + nf[1] * w * sign))
        return up_, fo
    cross = ux * fy - uy * fx                      # > 0: the arm turns towards +normal (that side is concave)
    conc = 1 if cross > 0 else -1
    bend = math.acos(max(-1.0, min(1.0, ux * fx + uy * fy)))

    def join(up_, fo, sign):
        if bend < .05:
            return up_ + fo[1:], None
        if sign == conc:
            # concave: cut both contours at their crossing. A slight bend (a hanging arm) keeps no corner there:
            # the cut point is left out and the spline runs smoothly from the upper arm into the forearm (a V cut
            # in a nearly straight contour reads as a notch)
            for i in range(len(up_) - 1, 0, -1):
                for j in range(0, len(fo) - 1):
                    x = _seg_x(up_[i - 1], up_[i], fo[j], fo[j + 1])
                    if x is not None:
                        if bend < CREASE_BEND:
                            return up_[:i] + fo[j + 1:], None
                        return up_[:i] + [x] + fo[j + 1:], x
            # no crossing (the two sides part at the elbow): one point halfway, no hook back up
            m_ = ((up_[-1][0] + fo[0][0]) / 2, (up_[-1][1] + fo[0][1]) / 2)
            return up_[:-1] + [m_] + fo[1:], None
        # convex: an arc round the elbow from the upper arm's normal to the forearm's, its radius running from the
        # upper arm's end width to the forearm's start width (no step where the arc meets either contour)
        r0 = _prof(ARM_UPPER["o" if sign == so else "i"], 1.0) * hu
        r1 = _prof(ARM_FORE["o" if sign == so else "i"], 0.0) * hf
        a0 = math.atan2(nu[1] * sign, nu[0] * sign)
        a1 = math.atan2(nf[1] * sign, nf[0] * sign)
        da = (a1 - a0 + math.pi) % (2 * math.pi) - math.pi
        arc = [(el[0] + math.cos(a0 + da * k / 6) * (r0 + (r1 - r0) * k / 6),
                el[1] + math.sin(a0 + da * k / 6) * (r0 + (r1 - r0) * k / 6)) for k in range(1, 6)]
        return up_ + arc + fo[1:], None
    o_up, o_fo = side(so, ARM_UPPER["o"], ARM_FORE["o"], 0.0)
    i_up, i_fo = side(-so, ARM_UPPER["i"], ARM_FORE["i"], ARM_UPPER["i"][0][0])
    o_line, xo = join(o_up, o_fo, so)
    i_line, xi = join(i_up, i_fo, -so)
    # the deltoid never rises above the shoulder slope run on from the trapezius point (an abducted arm's
    # deltoid apex would stand above it: a notch between the torso's shoulder line and the arm). G15: that slope
    # continues the trapezius curve's own direction at the point (engine/hd._neck draws it from the neck base) and
    # bends down round the deltoid, so the shoulder is one round line from the neck to the arm, not a flat ledge
    # meeting the trapezius at an angle (a coat-hanger shoulder)
    Hh = Head(C, J["ht"])
    base = W(out * Hh.rx * .78 + g["bx"] * .8, g["T"] + C["neck"] * .35)
    ml_ = ((trap[0] + base[0]) / 2, (trap[1] + base[1]) / 2 - 6)
    tx_, ty_ = trap[0] - ml_[0], trap[1] - ml_[1]           # outwards along the trapezius at its end
    slope = max(SHOULDER_SLOPE, ty_ / max(1e-6, abs(tx_)))
    for i_, p_ in enumerate(o_line[:N // 2 + 1]):
        dx_ = (p_[0] - trap[0]) * out
        if dx_ > 0:
            y_min = trap[1] + slope * dx_ + SHOULDER_ROUND * dx_ * dx_ / max(1.0, hu)
            # the rounding belongs to the shoulder cap: it fades out over the next half upper-arm width, so a
            # raised arm's top line further out keeps its own course (no dent pushed into it)
            v_ = max(0.0, min(1.0, (dx_ / max(1.0, hu) - 1.2) / .8))
            w_ = 1.0 - v_ * v_ * (3 - 2 * v_)
            if p_[1] < y_min and w_ > 0:
                o_line[i_] = (p_[0], p_[1] + (y_min - p_[1]) * w_)
    # wrist end: a short flat cut (the hand covers it)
    pts = [trap] + o_line + list(reversed(i_line))
    n_in = 1        # the inner contour's last point at the armpit: filled, not inked (no line end on the chest)
    info = {"so": so, "nu": nu, "nf": nf, "u": (ux, uy), "f": (fx, fy), "L1": L1, "L2": L2, "bend": bend,
            "crease": xo if xo is not None else xi, "conc": conc, "out": out, "ink_n": len(pts) - n_in}
    return pts, sh, info


def _spline_corners(c, pts, corners=()):
    """Open Catmull-Rom spline through pts (as flat.smooth_path) that keeps a sharp corner at the indices in
    corners: the curve's tangent there comes from one side only, so it neither rounds nor overshoots the corner."""
    n = len(pts)
    if n < 3:
        poly_path(c, pts, False)
        return
    c.move_to(*pts[0])
    for i in range(n - 1):
        p1, p2 = pts[i], pts[i + 1]
        p0 = pts[i - 1] if i > 0 and i not in corners else p1
        p3 = pts[i + 2] if i + 2 < n and (i + 1) not in corners else p2
        c.curve_to(p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6,
                   p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6, p2[0], p2[1])


def draw_arm_shape(c, C, J, pose, s_, lw, light, far, wrist):
    """A bare detail-tier arm: one smooth outline with the deltoid, biceps and forearm swell, a flat cel shadow band,
    fine muscle lines; the outline is not inked across the shoulder root (it grows out of the torso)."""
    pts, joint, info = arm_outline(C, J, s_, wrist)
    skin, sd = C["skin"], C["skin_d"]
    if far:
        skin, sd = flat.darker(skin, .92), flat.darker(sd, .92)
    sh, el = J["sh"][s_], J["elbow"][s_]
    corners = {i for i, p_ in enumerate(pts) if p_ is info["crease"]}

    def path():
        # the visible contour as a spline, closed through the joint with straight lines (inside the torso: a spline
        # round that sharp turn would overshoot past the shoulder); the elbow crease is a corner (a spline through
        # it would overshoot past the cut: a stray tail at the inside of the elbow)
        _spline_corners(c, pts, corners)
        c.line_to(*joint); c.close_path()
    flat.cel(c, path, skin, sd, 0, light, C["upper_w"] * .2)
    c.save(); path(); c.clip()
    hu, hf = C["upper_w"] * .5, C["fore_w"] * .5
    so, nu, nf = info["so"], info["nu"], info["nf"]
    ux, uy = info["u"]; fx, fy = info["f"]
    L1, L2 = info["L1"], info["L2"]
    dd = C["skin_dd"] if not far else flat.darker(C["skin_dd"], .92)

    def at_u(t, w):
        return (sh[0] + ux * L1 * t + nu[0] * w, sh[1] + uy * L1 * t + nu[1] * w)

    def at_f(t, w):
        return (el[0] + fx * L2 * t + nf[0] * w, el[1] + fy * L2 * t + nf[1] * w)
    # deltoid / biceps separation and the forearm's brachioradialis line (fine, flat)
    line(c, [at_u(.12, so * hu * .75), at_u(.3, so * hu * .4), at_u(.46, so * hu * .1)], dd, lw * .4)
    line(c, [at_u(.62, -so * hu * .55), at_u(.82, -so * hu * .3)], mix(skin, dd, .6), lw * .35)
    line(c, [at_f(.06, so * hf * .5), at_f(.3, so * hf * .25), at_f(.55, so * hf * .05)], mix(skin, dd, .7), lw * .35)
    # a bent elbow: the crease on the inside, inked INSIDE the arm (clipped to its fill: the smoothed contour
    # rounds the cut corner, so a crease started on the cut point would stick out of the arm as a stray stroke)
    x = info["crease"]
    if info["bend"] > CREASE_BEND and x is not None:
        cs = info["conc"]
        mid = ((nu[0] + nf[0]) * .5 * cs, (nu[1] + nf[1]) * .5 * cs)
        path(); c.clip()
        line(c, [(x[0] - mid[0] * hu * .12, x[1] - mid[1] * hu * .12),
                 (x[0] - mid[0] * hu * .5, x[1] - mid[1] * hu * .5)], mix(INK, sd, .35), lw * .5)
    c.restore()
    _spline_corners(c, pts[:info["ink_n"]], corners)
    src(c, INK); c.set_line_width(lw); c.set_line_join(cairo.LINE_JOIN_ROUND); c.set_line_cap(cairo.LINE_CAP_ROUND)
    c.stroke()


# ------------------------------------------------------------------ hands (detail tier): jointed fingers
def _chain(c, pts, rads, skin, lw, nail=None):
    """One jointed finger (or thumb) through pts with a radius per point: ink under, flat fill over (one outline,
    no seams at the knuckles), an optional flat nail at the tip."""
    segs = list(zip(pts, pts[1:], rads, rads[1:]))
    src(c, INK)
    for a, b, ra, rb in segs:
        capsule_path(c, a, b, ra + lw * .5, rb + lw * .5); c.fill()
    src(c, skin)
    for a, b, ra, rb in segs:
        capsule_path(c, a, b, ra, rb); c.fill()
    if nail is not None:
        a, b = pts[-2], pts[-1]
        dx, dy = b[0] - a[0], b[1] - a[1]
        n = math.hypot(dx, dy) or 1.0
        ell_path(c, b[0] - dx / n * rads[-1] * .55, b[1] - dy / n * rads[-1] * .55, rads[-1] * .62, rads[-1] * .5,
                 math.atan2(dy, dx))
        src(c, nail, .8); c.fill()


def _finger(base, a0, lens, curls):
    """Points of a finger from its knuckle along angle a0 (radians), bending by curls[i] at each joint."""
    pts = [base]
    a = a0
    for ln, cu in zip(lens, curls):
        a += cu
        p = pts[-1]
        pts.append((p[0] + math.cos(a) * ln, p[1] + math.sin(a) * ln))
    return pts


def draw_hand_hd(c, C, J, pose, s_, lw, light, layer="all"):
    """Realistic flat hands for the detail tier: a palm, four jointed fingers of different lengths and a two-joint
    thumb, flat nails and knuckle creases (reference image: defined fingers, never mittens). Hand space: x from the
    wrist to the fingertips, y across the hand (flip puts the thumb on the correct side). Returns False for a kind
    this tier has no shape for (the rig draws it)."""
    from . import rig
    kind = pose.get("hand_kind", {}).get(s_, "relax")
    if kind in ("thumb", "shake", "palm-face"):
        return False
    r = C["hand_r"]
    far = J["depth"][s_] > .15
    skin = C["skin"] if not far else flat.darker(C["skin"], .92)
    sd = C["skin_d"] if not far else flat.darker(C["skin_d"], .92)
    sdd = C.get("skin_dd", flat.darker(C["skin"], .66))
    nail = flat.lighter(skin, .25)
    ang = rig._hand_angle(J, s_)
    h = J["hand"][s_]
    nrm = (-math.sin(ang), math.cos(ang))
    inward = 1 if h[0] < J["P"][0] else -1
    pref = (J["dirx"] if abs(J["st"]) > .3 else inward, -.4)
    flip = 1 if nrm[0] * pref[0] + nrm[1] * pref[1] >= 0 else -1
    lwi = lw * .8
    fr = r * .118                       # finger radius
    c.save(); c.translate(*h)
    if kind in ("abhaya", "open-up", "point-up", "palm", "open-flat"):
        c.rotate(-math.pi / 2 + (.18 if h[0] > J["P"][0] else -.18))
        flip = 1 if h[0] < J["C"][0] else -1
    elif kind == "dhyana":
        c.rotate(0.0 if h[0] < J["P"][0] else math.pi)
        flip = 1
    elif kind == "roller":
        c.rotate(math.pi / 2)
        flip = 1 if h[0] < J["C"][0] else -1
    else:
        c.rotate(ang)
    F = flip

    def P(x, y):
        return (x * r, F * y * r)

    def palm(x0=-.62, x1=.46, w0=.3, w1=.4, back=False):
        pts = [P(x0, -w0), P(x0 * .2 + x1 * .8, -w1 - .02), P(x1, -w1 * .9), P(x1 + .04, 0.0), P(x1, w1 * .95),
               P(x0 * .3 + x1 * .7, w1 + .04), P(x0, w0 + .02)]
        smooth_path(c, pts); fill_ink(c, skin, lw)
        if back:
            # back of the hand: the tendons' faint lines towards the knuckles
            for y in (-.2, .02, .22):
                line(c, [P(-.25, y * .7), P(.36, y)], mix(skin, sd, .55), lw * .35)
        else:
            # palm: the heel's flat shadow and the life line
            ell_path(c, *P(-.3, .18), r * .26, r * .2); src(c, sd, .45); c.fill()
            line(c, [P(.25, -.3), P(0.0, -.05), P(-.32, .2)], sdd, lw * .35)

    def thumb(pts, rr=.15):
        _chain(c, [P(*p) for p in pts], [r * rr, r * rr * .9, r * rr * .78][:len(pts)], skin, lwi, nail)

    # four fingers: index (thumb side, y > 0) .. little (y < 0); lengths: middle longest
    BASES = ((.4, .3), (.44, .1), (.42, -.1), (.36, -.29))     # index, middle, ring, little (x, y)
    LENS = ((.46, .3, .24), (.5, .33, .26), (.47, .31, .24), (.36, .24, .2))

    def fingers(a0s, curls, k=1.0, order=(3, 2, 1, 0), only=None):
        for i in order:
            if only is not None and i not in only:
                continue
            bx, by = BASES[i]
            lens = [x * r * k for x in LENS[i]]
            pts = _finger((bx * r, F * by * r), F * a0s[i], lens, [F * cu for cu in curls[i]])
            rad = fr * (1.0 if i < 3 else .88)
            _chain(c, pts, [rad, rad * .97, rad * .9, rad * .8], skin, lwi, nail)

    if kind == "relax":
        # hanging, slightly curled, the fingers a little apart; the thumb along the index
        palm(back=True)
        fingers((.06, .02, -.03, -.08), ((.0, .22, .28),) * 4)
        thumb([(-.18, .34), (.16, .58), (.44, .6)])
    elif kind == "hip":
        # the hand on the hip: back of the hand to the camera, fingers spread forward over the hip bone
        palm(back=True)
        fingers((.2, .07, -.06, -.2), ((.0, .12, .1),) * 4)
        thumb([(-.3, -.28), (-.02, -.46)], .14)
    elif kind in ("fist", "grip", "roller"):
        if layer in ("all", "back"):
            palm(-.62, .42, .3, .42, back=True)
        if layer in ("all", "front"):
            # curled fingers wrap the grip: each a short two-joint curl seen from the front
            for i in (3, 2, 1, 0):
                bx, by = BASES[i]
                y = F * by * r * 1.05
                pts = [(bx * r - .02 * r, y), (bx * r + .3 * r, y), (bx * r + .34 * r, y - F * .06 * r)]
                rad = fr * 1.12
                _chain(c, pts, [rad, rad, rad * .9], skin, lwi)
                line(c, [(bx * r + .12 * r, y - rad * .6), (bx * r + .12 * r, y + rad * .6)], sd, lw * .3)
            thumb([(-.12, .4), (.22, .52), (.42, .42)], .15)
    elif kind in ("point", "point-up"):
        palm(-.62, .42, .3, .4)
        # middle, ring, little curled into the palm; the index straight
        for i in (3, 2, 1):
            bx, by = BASES[i]
            y = F * by * r
            pts = [(bx * r, y), (bx * r + .26 * r, y), (bx * r + .18 * r, y + F * .02 * r)]
            _chain(c, pts, [fr * 1.05, fr, fr * .9], skin, lwi)
        bx, by = BASES[0]
        idx = _finger((bx * r, F * by * r), F * -.04, [x * r * 1.05 for x in LENS[0]], [0.0, F * .03, F * .02])
        _chain(c, idx, [fr, fr * .96, fr * .9, fr * .8], skin, lwi, nail)
        thumb([(-.05, .42), (.3, .42), (.48, .2)], .14)
    elif kind in ("open", "open-up", "open-flat", "palm", "abhaya"):
        spread = {"abhaya": .05, "palm": .04, "open-flat": .03}.get(kind, .14)
        palm()
        a0 = (1.5 * spread, .5 * spread, -.5 * spread, -1.5 * spread)
        cu = .06 if kind in ("abhaya", "palm", "open-flat") else .14
        fingers(a0, ((.0, cu, cu * .8),) * 4)
        th_a = .75 if kind != "abhaya" else .55
        thumb([(-.22, .36), (-.22 + .34 * math.cos(th_a), .36 + .34 * math.sin(th_a)),
               (-.22 + .62 * math.cos(th_a * .8), .36 + .62 * math.sin(th_a * .8))])
        line(c, [P(.3, -.28), P(.05, -.02), P(-.25, .16)], sdd, lw * .35)
    elif kind == "gyan":
        # thumb and index tips touch in a ring; middle, ring and little stay long and relaxed
        palm()
        fingers((.0, .06, -.04, -.14), ((.0, .05, .04),) * 4, only=(1, 2, 3))
        bx, by = BASES[0]
        idx = _finger((bx * r, F * by * r), F * .35, [.4 * r, .26 * r, .2 * r], [0.0, F * .9, F * .8])
        _chain(c, idx, [fr, fr * .95, fr * .88, fr * .8], skin, lwi, nail)
        tip = idx[-1]
        th0 = P(-.2, .36)
        thm = ((th0[0] + tip[0]) / 2 + r * .02, (th0[1] + tip[1]) / 2 + F * r * .14)
        _chain(c, [th0, thm, tip], [r * .15, r * .13, r * .11], skin, lwi)
    elif kind == "dhyana":
        # palm up, seen nearly edge-on: the fingers along the body's centre, the thumb tip raised
        flat.rrect_path(c, -.7 * r, -.2 * r, 1.25 * r, .4 * r, .2 * r); fill_ink(c, skin, lw)
        for k, y in enumerate((-.1, .02, .14)):
            _chain(c, [(.45 * r, y * r), (.9 * r, y * r), (1.22 * r - k * .06 * r, y * r + .02 * r)],
                   [fr, fr * .95, fr * .85], skin, lwi)
        _chain(c, [(.1 * r, -.18 * r), (.45 * r, -.36 * r), (.7 * r, -.4 * r)], [r * .14, r * .12, r * .1], skin, lwi,
               nail)
    else:
        c.restore()
        return False
    c.restore()
    return True
