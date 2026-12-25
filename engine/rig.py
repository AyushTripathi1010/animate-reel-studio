"""Full-body flat character rig for engine v2 (format-2 episodes).

    C = build(character_yaml_dict)            # look + proportions from characters/<id>.yaml (`v2:` block)
    pose = make_pose(C, f=.4, mood="happy", gesture="wave", look=(x, y), t=1.2, talk=.5)
    J = solve(C, pose)                         # joints: pelvis, chest, shoulders, elbows, hands, hips, knees, ankles, head
    draw(c, C, J, pose, light=flat.light_vec("upper-left"))
    anchors(C, J, pose)                        # face / body / hand / foot boxes for telemetry and safe framing

Units: character units, y down, ground at pose["ground"] (default 0), root x at pose["x"] (default 0). A young
adult (height 1.0) stands about 677 units tall; the caller scales units to design pixels.

Style ("best of both", docs/ENGINE_V2_LOG.md G1):
* faces from the pycairo prototype (lab/renderer_proto/cairo/rig.py): outlined white eyes with pupils and a
  highlight, thick ink brows, flat nose shape, flat cel-shaded head, ink outline;
* body proportions, tapered limbs, forearms and fingers from the Remotion prototype (Character.tsx, rig.ts);
* flat fills only (engine/flat.py): one light direction, flat shadow bands, optional rim light.

Facing: f in [-1, 1] (0 = front, +1 = profile looking to screen right). Head turn `ht` is separate so heads can
lead bodies. Arms and legs are 2-bone IK chains: a hand or ankle lands exactly on its target when reachable.
"""
import math
import random

import cairo

from . import flat
from . import items as _items
from . import clips as _clips
from . import marks as _marks
from . import compat as _compat
from .flat import (INK, TAU, src, ell_path, rrect_path, poly_path, smooth_path, capsule_path, fill_ink, cel, rim,
                   line, curve, limb, mix, shade)

VERSION = 1

# ------------------------------------------------------------------ proportions (young adult, height 1.0)
BASE = dict(head_rx=72.0, head_ry=80.0, neck=16.0, torso=200.0, thigh=150.0, shin=146.0, ankle_h=18.0,
            upper=114.0, fore=104.0, upper_w=34.0, fore_w=27.0, wrist_w=21.0, thigh_w=50.0, knee_w=42.0,
            ankle_w=34.0, hand_r=19.0, foot=36.0, sw=62.0, hipw=40.0)
STAND_HEIGHT = 677.0          # units, young adult male at height 1.0 (ankle + legs + torso + neck + head)

FACE_SHAPES = {"oval": (72, 80), "round": (77, 76), "square": (75, 78), "long": (66, 86), "heart": (74, 80),
               "egg": (78, 84)}
HAIR_STYLES = ["short", "spiky", "puff", "messy", "bald", "bald-sides", "long", "bun", "ponytail", "braid", "curly",
               "turban", "hijab", "side-part", "buzz", "none", "shikha"]
TOPS = ["tshirt", "shirt-tie", "shirt", "kurta", "saree", "hoodie", "blazer", "uniform", "dress", "suit", "sheet",
        "angavastram"]
BOTTOMS = ["jeans", "trousers", "shorts", "pyjama", "track", "skirt", "saree", "none", "dhoti"]
SHOES = ["sneakers", "formal", "sandals", "running", "school", "none", "toe-ring"]
HD_POINT_UP_FS = .5             # G15 detail tier: the point-up upper arm's foreshortening (it points at the camera)
HD_SHOULDER_DROP = .45          # G15 detail tier: shoulder joint below the torso top (share of the head half height)
DETAIL = ("normal", "high")     # G15: `detail: high` draws the figure with engine/hd.py (realistic, flat shapes)
BUILDS = {"slim": (.94, .92, 0.0), "average": (1.0, 1.0, 0.0), "broad": (1.12, 1.06, 0.0),
          "heavy": (1.12, 1.18, .55), "kid": (1.0, 1.0, 0.0)}
MOUSTACHES = ["thin", "bushy", "walrus"]
HAIR_TOP = {"spiky": .30, "puff": .34, "messy": .26, "bun": .42, "curly": .22, "turban": .45, "side-part": .14,
            "short": .10, "ponytail": .10, "braid": .10, "long": .10, "hijab": .16, "buzz": .05}

MOUTHS = ("closed", "small", "wide", "round")

# ------------------------------------------------------------------ expressions (pycairo-prototype face params)
# eye: open (1 = normal), pupil scale, brow raise (+ up), brow tilt (+ worried: inner end up, - angry: inner down),
# asym: extra raise of the far brow (smug / confused), mouth: rest shape, smile (+ up / - down), eyes: special,
# marks: comic marks drawn around the head.
EXPR = {
    "idle": dict(open=1.0, pupil=1.0, brow=0.0, tilt=0.0, mouth="closed", smile=.18),
    "happy": dict(open=1.0, pupil=1.0, brow=.55, tilt=.15, mouth="grin", smile=.8, eyes="smile", marks=("blush",)),
    "angry": dict(open=.85, pupil=.8, brow=-.35, tilt=-1.0, mouth="teeth", smile=-.4, eyes="angry",
                  marks=("vein",)),
    "scared": dict(open=1.3, pupil=.55, brow=.95, tilt=1.0, mouth="wavy", smile=-.2, marks=("sweat",), shake=1.0),
    "shocked": dict(open=1.45, pupil=.5, brow=1.25, tilt=.35, mouth="shock", smile=0.0, marks=("lines",)),
    "smug": dict(open=.58, pupil=1.0, brow=-.05, tilt=-.2, asym=.75, mouth="smirk", smile=.6, chin=-.05),
    "sad": dict(open=.72, pupil=1.0, brow=.35, tilt=1.0, mouth="closed", smile=-.75),
    "cry": dict(open=.62, pupil=1.0, brow=.45, tilt=1.1, mouth="wavy", smile=-.8, marks=("tears",)),
    "love": dict(open=1.05, pupil=1.0, brow=.5, tilt=.3, mouth="closed", smile=.8, eyes="heart", marks=("blush",)),
    "determined": dict(open=.82, pupil=.95, brow=-.15, tilt=-.55, mouth="flat", smile=-.05, eyes="angry"),
    "confused": dict(open=1.0, pupil=.78, brow=.2, tilt=0.0, asym=.8, mouth="crooked", smile=0.0, marks=("question",)),
    "suspicious": dict(open=.45, pupil=1.0, brow=-.1, tilt=-.3, asym=-.35, mouth="flat", smile=-.1, glance=.85),
    "evil": dict(open=.62, pupil=.75, brow=-.4, tilt=-1.2, mouth="grin", smile=.9, eyes="angry"),
    "laugh": dict(open=1.0, pupil=1.0, brow=.6, tilt=.25, mouth="grin", smile=1.0, eyes="smile", marks=("blush",),
                  bounce=1.0),
    "embarrassed": dict(open=.9, pupil=.9, brow=.3, tilt=.7, mouth="forced", smile=.35, glance=.9,
                        marks=("blush", "sweat")),
    "secretive": dict(open=.62, pupil=1.0, brow=-.05, tilt=0.0, mouth="small-side", smile=.1, glance=.75),
    "dead": dict(open=1.0, pupil=1.0, brow=.5, tilt=.8, mouth="tongue", smile=-.3, eyes="x"),
    # G15 (detail tier first, any character may use them): calm teaching face, a closed gentle smile, a fuller
    # smile, the knowing smirk, stern, and meditative (eyes closed, faint serene smile)
    "calm": dict(open=.95, pupil=1.0, brow=0.0, tilt=-.1, mouth="closed", smile=.1),
    "gentle": dict(open=.9, pupil=1.0, brow=.15, tilt=.1, mouth="closed", smile=.5),
    "smile": dict(open=.9, pupil=1.0, brow=.3, tilt=.1, mouth="grin", smile=.8, eyes="smile"),
    "knowing": dict(open=.62, pupil=1.0, brow=-.05, tilt=-.2, asym=.6, mouth="smirk", smile=.55),
    "stern": dict(open=.85, pupil=.95, brow=-.25, tilt=-.8, mouth="flat", smile=-.15),
    "meditative": dict(open=1.0, pupil=1.0, brow=.05, tilt=.05, mouth="closed", smile=.25, eyes="closed"),
}
MOOD_ALIAS = {"grin": "happy", "shock": "shocked", "thinking": "confused", "shy": "embarrassed"}
SHEET_EXPRESSIONS = ["idle", "happy", "angry", "scared", "shocked", "smug"]
# default body pose for a mood when the shot gives no gesture (acting with hands, skill §9)
MOOD_GESTURE = {"scared": "cower", "shocked": "hands-up", "angry": "fist", "laugh": "belly", "smug": "arms-crossed",
                "confused": "scratch-head", "embarrassed": "hand-on-neck", "sad": "hands-low", "happy": "open-arms",
                "suspicious": "chin"}
# S10: a listener keeps the mouth closed while someone else speaks (skill §8: the listener reacts, it does not talk)
LISTEN_MOUTH = {"grin": "closed", "teeth": "flat", "shock": "pursed", "small-side": "flat", "tongue": "closed",
                "forced": "closed", "shout": "flat", "wide": "closed", "small": "closed", "round": "pursed"}
# S10 acting blend: numeric face parameters that ride the anticipate / overshoot curve (engine/acting.py)
BLEND_EXPR = ("open", "pupil", "brow", "tilt", "asym", "smile", "chin", "shake", "bounce")
BLEND_POSE = ("sway", "lean", "tilt", "bob", "hipk", "crouch", "hp", "weight")
# knee bend that belongs to a body pose (feet stay planted, the hips drop): cowering shrinks the whole figure
CROUCH = {"cower": .25, "belly": .12}
GESTURES = ["none", "point", "point-up", "hands-up", "wave", "facepalm", "fist", "shrug", "thumbs-up", "phone",
            "texting", "namaste", "pray", "clap", "snatch", "chin", "akimbo", "salute", "cower", "belly",
            "arms-crossed", "scratch-head", "hand-on-neck", "open-arms", "hold", "hands-low", "hold-rail",
            "hand-on-hip", "abhaya", "gyan", "dhyana", "scroll-read", "explain"]
# Stage 0b: gestures drawn from data (engine/library/clips, kind gesture) that are not in the list above
GESTURES += [g for g in sorted(_clips.data_gestures()) if g not in GESTURES]


def expr(mood):
    m = MOOD_ALIAS.get(mood, mood)
    e = dict(EXPR["idle"])
    e.update(EXPR.get(m, {}))
    e["name"] = m if m in EXPR else "idle"
    return e


# ------------------------------------------------------------------ small vector helpers
def add(a, b, k=1.0):
    return (a[0] + b[0] * k, a[1] + b[1] * k)


def lerp(a, b, k):
    return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k)


def dist(a, b):
    return math.hypot(b[0] - a[0], b[1] - a[1])


KNEE_TURN = (.05, .55)        # G15: |facing| over which a bent knee turns from "out" (frontal) to "forward" (turned):
                              # wide enough that a turn of ~.1 facing a frame swivels it over 4-5 frames (no knee pop)
KNEE_BAND = .25               # G15: knee swivel band (share of the knee's swing between its two solutions)


def _ik_pair(root, target, l1, l2):
    """Both planar two-bone solutions -> (jp, jn, end, miss): jp left of the root -> target line (_side > 0)."""
    dx, dy = target[0] - root[0], target[1] - root[1]
    d = math.hypot(dx, dy)
    dd = max(abs(l1 - l2) + 1e-3, min(d, (l1 + l2) * .9995))
    base = math.atan2(dy, dx)
    a = math.acos(max(-1.0, min(1.0, (l1 * l1 + dd * dd - l2 * l2) / (2 * l1 * dd))))
    end = (root[0] + dd * math.cos(base), root[1] + dd * math.sin(base))
    jp = (root[0] + l1 * math.cos(base + a), root[1] + l1 * math.sin(base + a))
    jn = (root[0] + l1 * math.cos(base - a), root[1] + l1 * math.sin(base - a))
    return jp, jn, end, max(0.0, d - dd)


def leg_ik(hip, ankle, l1, l2, px, dirx, wf):
    """G15: two-bone IK of a leg -> (knee, ankle, miss). The knee goes out from the pelvis centre px (frontal) or
    forward along dirx (turned), weight wf for the forward rule; it swivels continuously between the two planar
    solutions (a knee this close to either rule's tie turns through the hip -> ankle line, towards the camera),
    so it never flips from one side to the other between frames."""
    jp, jn, end, miss = _ik_pair(hip, ankle, l1, l2)
    sw = dist(jp, jn)
    if sw <= 1e-6:
        return jp, end, miss
    c_out = _clamp1((abs(jp[0] - px) - abs(jn[0] - px)) / (KNEE_BAND * sw))
    c_fwd = _clamp1((jp[0] - jn[0]) * dirx / (KNEE_BAND * sw))
    c = (1 - wf) * c_out + wf * c_fwd
    k = (1 + c) * .5
    return (jn[0] + (jp[0] - jn[0]) * k, jn[1] + (jp[1] - jn[1]) * k), end, miss


def ik2(root, target, l1, l2, prefer):
    """Two-bone IK -> (joint, end, miss). prefer(j1, j2) picks the bend; end == target when reachable."""
    dx, dy = target[0] - root[0], target[1] - root[1]
    d = math.hypot(dx, dy)
    dd = max(abs(l1 - l2) + 1e-3, min(d, (l1 + l2) * .9995))
    base = math.atan2(dy, dx)
    cosa = (l1 * l1 + dd * dd - l2 * l2) / (2 * l1 * dd)
    a = math.acos(max(-1.0, min(1.0, cosa)))
    j1 = (root[0] + l1 * math.cos(base + a), root[1] + l1 * math.sin(base + a))
    j2 = (root[0] + l1 * math.cos(base - a), root[1] + l1 * math.sin(base - a))
    end = (root[0] + dd * math.cos(base), root[1] + dd * math.sin(base))
    return prefer(j1, j2), end, max(0.0, d - dd)


# ------------------------------------------------------------------ build: YAML -> C
SKIN_BY_NAME = None


def _skin_base(spec):
    global SKIN_BY_NAME
    if SKIN_BY_NAME is None:
        from .characters import SKIN_TONES
        SKIN_BY_NAME = {k: v[0] for k, v in SKIN_TONES.items()}
    if isinstance(spec, dict):
        return str(spec.get("base", "e8ab78"))
    if isinstance(spec, str) and spec in SKIN_BY_NAME:
        return SKIN_BY_NAME[spec]
    if isinstance(spec, str):
        try:
            return flat.to_hex(flat.hx(spec)) if hasattr(flat, "to_hex") else _hex(spec)
        except Exception:
            pass
    return "e8ab78"


def _hex(spec):
    from .draw import parse_color, to_hex
    return to_hex(parse_color(spec))


def _norm_list(acc):
    out = {}
    for a in acc or []:
        if isinstance(a, str):
            out[a] = None
        elif isinstance(a, dict):
            if "name" in a:
                out[a["name"]] = a.get("color")
            else:
                out.update(a)
    return out


DEFAULT_HEIGHT = {("kid", "male"): .66, ("kid", "female"): .64, ("teen", "male"): .92, ("teen", "female"): .88,
                  ("young", "male"): 1.0, ("young", "female"): .95, ("adult", "male"): 1.0, ("adult", "female"): .93,
                  ("old", "male"): .93, ("old", "female"): .87}
DEFAULT_BOTTOM = {"tshirt": ("jeans", "2b3452"), "shirt-tie": ("trousers", "4a4038"), "shirt": ("trousers", "3a3a48"),
                  "kurta": ("pyjama", "f2ede0"), "saree": ("saree", None), "hoodie": ("jeans", "2b3452"),
                  "blazer": ("trousers", None), "uniform": ("shorts", "2b3a6a"), "dress": ("skirt", None),
                  "suit": ("trousers", None), "sheet": ("none", None)}
DEFAULT_SHOES = {"jeans": ("sneakers", "f2f0ea"), "trousers": ("formal", "2a2027"), "shorts": ("school", "1e1a20"),
                 "pyjama": ("sandals", "6b4a2b"), "track": ("running", "e8483a"), "skirt": ("sandals", "8a3a4a"),
                 "saree": ("sandals", "8a5a2a"), "none": ("none", None)}


def build(d):
    """Character YAML dict -> C (look, colours and proportions in character units).

    Everything comes from characters/<id>.yaml: the `v2:` block (canonical v2 look) over the legacy keys (skin,
    hair, clothes, accessories, age, gender, face_shape), so a new character without a `v2:` block still gets a
    full-body figure."""
    v2 = d.get("v2") if isinstance(d.get("v2"), dict) else {}
    cid = str(d.get("id", "x"))
    kind = v2.get("kind", d.get("kind", "human"))
    species = v2.get("species", d.get("species"))
    age = v2.get("age", d.get("age", "young"))
    gender = v2.get("gender", d.get("gender", "male"))
    C = dict(id=cid, name=d.get("name", cid), kind=kind, species=species, age=age, gender=gender,
             seed=int(sum(ord(ch) * (i + 1) for i, ch in enumerate(cid))) % 100000,
             age_given="age" in v2 or "age" in d, gender_given="gender" in v2 or "gender" in d)
    C["height"] = float(v2.get("height", DEFAULT_HEIGHT.get((age, gender), 1.0)))
    bname = v2.get("build", "kid" if age == "kid" else ("slim" if gender == "female" else "average"))
    if isinstance(bname, dict):
        bs = (float(bname.get("shoulders", 1.0)), float(bname.get("hips", 1.0)), float(bname.get("belly", 0.0)))
    else:
        bs = BUILDS.get(bname, BUILDS["average"])
    C["build"] = bs
    # skin
    sk = v2.get("skin", d.get("skin"))
    C["skin"] = _skin_base(sk)
    C["skin_d"] = flat.darker(C["skin"], .8)
    C["skin_l"] = flat.lighter(C["skin"], .3)
    # face
    face = v2.get("face") if isinstance(v2.get("face"), dict) else {}
    shape = face.get("shape", d.get("face_shape", "oval"))
    C["face_shape"] = shape if shape in FACE_SHAPES else "oval"
    acc = _norm_list(d.get("accessories"))
    acc.update(_norm_list(v2.get("accessories")))
    for a in list(acc):
        if acc[a] is None:
            acc[a] = None
    C["acc"] = acc
    hair = v2.get("hair", d.get("hair") or {})
    if isinstance(hair, str):
        hair = {"style": hair}
    st = hair.get("style", "short")
    C["hair"] = st if st in HAIR_STYLES else "short"
    C["hair_col"] = _hex(hair.get("color", "d8d5d0" if age == "old" else "1b1214"))
    C["hair_d"] = flat.darker(C["hair_col"], .72)
    C["hair_top"] = HAIR_TOP.get(C["hair"], 0.0)
    br = d.get("brows") if isinstance(d.get("brows"), dict) else {}
    br = dict(br, **(face.get("brows") or {})) if isinstance(face.get("brows"), dict) else br
    C["brow_col"] = _hex(br.get("color", INK if C["hair"] not in ("bald-sides",) or age != "old" else C["hair_col"]))
    C["brow_w"] = float(face.get("brow_width", 8.5 if gender != "female" else 6.2))
    C["lashes"] = bool(face.get("lashes", gender == "female"))
    C["lip"] = _hex(face.get("lips", d.get("lips") or ("a3344d" if gender == "female" else INK)))
    C["eye_scale"] = float(face.get("eye_scale", 1.12 if age == "kid" else 1.0))
    C["moustache"] = face.get("moustache") or (("bushy" if age in ("adult", "old") else "thin")
                                               if "moustache" in acc else None)
    C["moustache_col"] = _hex(acc.get("moustache") or face.get("moustache_color") or C["hair_col"])
    C["beard"] = _hex(acc["beard"] or C["hair_col"]) if "beard" in acc else None
    C["wrinkles"] = bool(face.get("wrinkles", age == "old"))
    C["cheeks"] = face.get("cheeks")
    C["gap_tooth"] = bool(face.get("gap_tooth", False))
    # clothes
    cl = d.get("clothes") or {}
    if isinstance(cl, str):
        cl = {"style": cl}
    top = v2.get("top") if isinstance(v2.get("top"), dict) else {}
    tst = top.get("style", cl.get("style", "tshirt"))
    C["top"] = tst if tst in TOPS else "tshirt"
    C["top_col"] = _hex(top.get("color", cl.get("color", "3f7fd6")))
    C["top_d"] = flat.darker(C["top_col"], .78)
    C["accent"] = _hex(top.get("accent", cl.get("accent", "e8b830")))
    C["border"] = _hex(top.get("border", cl.get("border", "e8b830")))
    C["collar"] = _hex(top.get("collar", cl.get("collar", flat.darker(C["top_col"], .7))))
    C["print"] = top.get("print")
    bt = v2.get("bottom") if isinstance(v2.get("bottom"), dict) else {}
    dstyle, dcol = DEFAULT_BOTTOM.get(C["top"], ("jeans", "2b3452"))
    C["bottom"] = bt.get("style", dstyle)
    C["bottom_col"] = _hex(bt.get("color", dcol or flat.darker(C["top_col"], .85)))
    C["bottom_d"] = flat.darker(C["bottom_col"], .75)
    sh = v2.get("shoes") if isinstance(v2.get("shoes"), dict) else {}
    sst, scol = DEFAULT_SHOES.get(C["bottom"], ("sneakers", "f2f0ea"))
    C["shoes"] = sh.get("style", sst)
    C["shoes_col"] = _hex(sh.get("color", scol or "2a2027"))
    C["sole_col"] = _hex(sh.get("sole", "f7f4ec" if C["shoes"] in ("sneakers", "running") else
                                flat.darker(C["shoes_col"], .7)))
    C["sock_col"] = _hex(sh.get("socks", "f4f4f0"))
    C["tie_col"] = _hex(acc.get("tie") or "8a1f2b") if ("tie" in acc or C["top"] == "shirt-tie") else None
    # animal / creature colours
    cols = d.get("colors") if isinstance(d.get("colors"), dict) else {}
    cols = dict(cols, **(v2.get("colors") or {}))
    C["fur"] = _hex(cols.get("fur", "c68a4e"))
    C["fur2"] = _hex(cols.get("fur2", "f3dcc0"))
    C["ear_col"] = _hex(cols.get("ear", flat.darker(C["fur"], .62)))
    if kind == "creature":
        C["ghost"] = _hex(cols.get("skin", "eef3ff"))
        C["ghost_d"] = _hex(cols.get("shade", "b9c4de"))
        C["skin"], C["skin_d"] = C["ghost"], C["ghost_d"]
        C["brow_col"] = _hex(cols.get("brow", "6a7090"))
    if kind == "animal":
        C["skin"], C["skin_d"] = C["fur"], flat.darker(C["fur"], .78)
    C["personality"] = v2.get("personality") or {}
    C["idle"] = v2.get("idle", {})
    C["detail"] = v2.get("detail", "normal") if v2.get("detail") in DETAIL else "normal"
    # dimensions
    _dims(C)
    if C["detail"] == "high":
        from . import hd
        hd.build(C, d, v2)
    return C


HIPK = .985                  # standing hip height as a share of the leg length (knees very slightly soft)
HOP_TUCK = .25               # Stage 0b clip hop: the feet tuck up this share of the hop under the risen body
SQUAT_K = .38                # Stage 0b: a full clip squat drops the hips this share of the leg below the stance


def _body_unit(kid):
    """Head-centre height contributed by the body (ankle, legs, torso, neck) per unit of body scale `bs`."""
    leg = (BASE["thigh"] + BASE["shin"]) * (.94 if kid else 1.0)
    return BASE["ankle_h"] + leg * HIPK + BASE["torso"] * (.98 if kid else 1.0) + BASE["neck"]


# head centre (eye line) height above the ground of the reference young adult at height 1.0, in units
HEAD_CENTRE_REF = _body_unit(False) + BASE["head_ry"] * .9


def _dims(C):
    """Proportions from the character's `height` (S4: heights from character data).

    `height` fixes the head-centre (eye-line) height exactly: head_centre_height(C) == height * HEAD_CENTRE_REF.
    Heads grow slower than bodies (kids keep big cartoon heads), so the body scale `bs` is solved from the head
    size, and two characters standing on one ground line at one scale show their faces at heights whose ratio is
    their height ratio (tests/test_engine_v2_rig.py)."""
    h = C["height"]
    kid = C["age"] == "kid"
    old = C["age"] == "old"
    hs = .9 if kid else (.96 if h < .95 else 1.0)
    sw_k, hip_k, belly = C["build"]
    C["hs"] = hs
    fx, fy = FACE_SHAPES[C["face_shape"]]
    C["head_rx"] = fx * hs * (1.04 if kid else 1.0)
    C["head_ry"] = fy * hs * (.97 if kid else 1.0)
    bs = (h * HEAD_CENTRE_REF - C["head_ry"] * .9) / _body_unit(kid)
    C["bs"] = bs
    for k in ("neck", "torso", "thigh", "shin", "ankle_h", "upper", "fore", "foot"):
        C[k] = BASE[k] * bs
    if kid:
        C["torso"] *= .98
        C["thigh"] *= .94
        C["shin"] *= .94
    wk = bs ** .6 * (1.0 if C["gender"] != "female" else .9)
    for k in ("upper_w", "fore_w", "wrist_w", "thigh_w", "knee_w", "ankle_w"):
        C[k] = BASE[k] * wk
    if C["gender"] == "female":
        C["thigh_w"] *= 1.04
    C["hand_r"] = BASE["hand_r"] * (bs ** .5) * (.92 if C["gender"] == "female" else 1.0)
    C["sw"] = BASE["sw"] * sw_k * bs ** .8 * (.86 if C["gender"] == "female" else 1.0)
    C["hipw"] = BASE["hipw"] * hip_k * bs ** .8 * (1.06 if C["gender"] == "female" else 1.0)
    C["belly"] = belly
    C["hunch"] = .07 if old else 0.0
    C["leg"] = C["thigh"] + C["shin"]
    C["head_centre"] = C["ankle_h"] + C["leg"] * HIPK + C["torso"] + C["neck"] + C["head_ry"] * .9
    C["stand_height"] = C["head_centre"] + C["head_ry"]          # ground to the top of the skull
    if C.get("detail") == "high":
        from . import hd
        hd.dims(C, HEAD_CENTRE_REF, _body_unit(False))


# ------------------------------------------------------------------ pose
def _gesture_of(C, mood, gesture):
    if gesture is None or gesture == "auto":
        return MOOD_GESTURE.get(expr(mood)["name"], "none") if C["kind"] == "human" else "none"
    return gesture


def _crouch_of(C, kw):
    if kw.get("crouch") is not None:
        c_ = float(kw["crouch"])
    else:
        c_ = CROUCH.get(_gesture_of(C, kw.get("mood", "idle"), kw.get("gesture")), 0.0)
    return max(0.0, min(1.0, c_ + float((kw.get("emo") or {}).get("crouch", 0.0))))


def make_pose(C, act=None, **kw):
    """High-level pose -> pose dict (see _make_pose for the arguments).

    S10 acting (engine/acting.py): act = {mood, gesture, emo, w} blends the pose a change comes from (that mood,
    gesture and emotion body) into this one with weight w, which runs 0 -> -a (anticipation) -> 1 + o (overshoot) ->
    1 (settle): hands, body lean, head pitch / roll, knees and the numeric face parameters follow w; mouth shape,
    hand shapes, held items and comic marks switch at w = 0.5. Both poses stand on one stance (the deeper crouch of
    the two), so planted feet never move."""
    ck_ = kw.get("clip")
    if ck_ and C["kind"] == "human" and kw.get("reach") is None and "_own" not in ck_ and _clip_hands_off(ck_):
        kw = dict(kw, clip=dict(ck_, _own=_own_arms(C, act, kw)))
    hto_ = kw.get("hand_to") or {}
    exact_ = [s_ for s_, v in hto_.items() if s_ in ("R", "L") and v is not None
              and not (len(v) > 4 and v[4]) and not (len(v) > 5 and v[5] is not None)]
    if kw.get("own_to") is True:
        # Stage 0b: asked for by a contact verb written as a clip (contact.actions `handoff`): the arms this
        # character draws without its contact hands are the hand-off reference. Without the request (the verb
        # syntax, `give:`) the contact hands keep their own elbow rule, as they always had
        kw = dict(kw, own_to=None)
        if exact_ and C["kind"] == "human":
            kw0 = dict(kw, hand_to={s_: v for s_, v in hto_.items() if s_ not in exact_} or None)
            kw = dict(kw, own_to=_own_arms(C, act, kw0, clip_arms=False))
    if not act or act.get("w") is None:
        return _make_pose(C, **kw)
    w = float(act["w"])
    kwA = dict(kw, mood=act.get("mood", "idle"), gesture=act.get("gesture"), emo=act.get("emo"))
    kwB = dict(kw)
    if C["kind"] == "human" and kw.get("stance_crouch") is None:
        sc_ = max(_crouch_of(C, kwA), _crouch_of(C, kwB))
        kwA["stance_crouch"] = kwB["stance_crouch"] = sc_
    pA = _make_pose(C, **kwA)
    pB = _make_pose(C, **kwB)
    p = blend_pose(pA, pB, w)
    if C["kind"] == "human":
        if act.get("keep_arms"):
            _keep_arms(C, pB, p)        # B2 hook preroll: the arms already hold this pose, the body blends in
        else:
            _blend_elbows(C, pA, pB, p, w, act.get("arm_cap"))
        _clip_arms_over(pB, p)
        clear = kw.get("clear")
        if clear and p.get("gesture") not in NO_CLEAR:
            # the arcing arms keep clear of the neighbours on the way too (each end pose was already cleared)
            skip = set((kw.get("hand_to") or {}).keys()) | set((p.get("ext_grip") or {}).keys())
            skip |= set((kw.get("clip") or {}).get("own") or ())        # Stage 0b clip arms: exact targets
            if pB.get("grip_at") and abs(w - 1.0) < 1e-6:
                skip |= set(pB["grip_at"])          # settled on the strap: the fist stays on it
            if kw.get("reach") is not None:
                skip |= {"R", "L"}
            J0 = solve(C, p)
            free_ = {s_: h for s_, h in p["hands"].items() if s_ not in skip}
            # a hand on its way to (or from) a held-out gesture is cleared as that gesture's hand
            kinds = {}
            for s_ in "RL":
                ks = [(pX.get("hand_kind") or {}).get(s_, "relax") for pX in ((pA, pB) if w < .5 else (pB, pA))]
                kinds[s_] = next((k_ for k_ in ks if k_ not in ("relax", "grip")), ks[0])
            down = _clear_hands(C, J0, free_, kinds, p.get("held") or {}, clear,
                                float(kw.get("t", 0.0)))
            p["hands"] = dict(p["hands"], **free_)
            if down:
                p["elbow_down"] = sorted(set(p.get("elbow_down") or ()) | down)
                p["elbow_at"] = {s_: v for s_, v in p["elbow_at"].items() if s_ not in down}
            fk = dict(p.get("elbow_at") or {})
            q = dict(p, hands=dict(p["hands"]))
            _clear_elbows(C, J0, q, skip, clear)
            p["hands"] = q["hands"]
            p["elbow_at"] = dict(fk, **{s_: v for s_, v in (q.get("elbow_at") or {}).items()})
    return p


def _clip_hands_off(ck):
    """Stage 0b: True when a clip arm (or a two-hand item a clip hands over) is part-way between the character's
    own arm and the clip's target on this frame (a hand-off: rig_targets' weight below 1)."""
    if float(ck.get("item_w", 1.0)) < 1.0:
        return True
    for v in (ck.get("arms") or {}).values():
        if v[0] is None or v[1] is None or "pt" in v[0] and v[0]["pt"] is None \
                or "pt" in v[1] and v[1]["pt"] is None or "mix" in v[1]:
            return True
    return False


def _own_arms(C, act, kw, clip_arms=True):
    """G15 clip hand-off: the arms this character draws on this frame without the clip's arms (its own gesture,
    rest arm, acting blend and clearing, all of it): {side: (hand - shoulder, elbow - shoulder, fs, fu)}. A clip arm
    leaving or coming back to the character's own arm starts from exactly this arm (rig._make_pose), so the elbow
    never flips at either end of a clip (an old body's straight hanging arm bent out by its own rules, while a
    plain IK of the same hand bends it in)."""
    kw0 = dict(kw, own_to=False)
    if clip_arms:
        ck = {k_: v_ for k_, v_ in kw["clip"].items() if k_ not in ("arms", "own", "item_w", "item_lift")}
        kw0["clip"] = ck or None
        if "item_w" in kw["clip"]:
            kw0["item"] = None           # the two-hand item the clip hands over is not in the hands yet
    p0 = make_pose(C, act, **kw0)
    J = solve(C, p0)
    out = {}
    for s_ in "RL":
        S, H, E = J["sh"][s_], J["hand"][s_], J["elbow"][s_]
        out[s_] = ((H[0] - S[0], H[1] - S[1]), (E[0] - S[0], E[1] - S[1]),
                   float((p0.get("arm_fs") or {}).get(s_, 1.0)), float((p0.get("arm_fs_u") or {}).get(s_, 1.0)))
    return out


def _own_handoff(C, J, pose, own, s_, hb, k, el, fu, fs):
    """A clip arm at hand-off weight k (smoothstep of the clip weight): the hand at hb, the elbow blended from the
    character's own arm (own: _own_arms, the elbow carried along with the hand on the own arm's swivel, so it stays
    on its own side) to the clip's elbow el; the drawn bone lengths blend from the own arm's to the clip's.
    -> (elbow, fu, fs)."""
    rh, re, fs0, fu0 = own[s_]
    S = J["sh"][s_]
    q = dict(pose, elbow_at={s_: (S[0] + re[0], S[1] + re[1])}, hint_band=1.0,
             bend={b_: v_ for b_, v_ in (pose.get("bend") or {}).items() if b_ != s_},
             to_c={b_: v_ for b_, v_ in (pose.get("to_c") or {}).items() if b_ != s_},
             arm_fs=dict(pose.get("arm_fs") or {}, **{s_: fs0}), arm_fs_u=dict(pose.get("arm_fs_u") or {}, **{s_: fu0}))
    en = arm_ik(C, J, q, s_, hb)[0]
    el = (en[0] + (el[0] - en[0]) * k, en[1] + (el[1] - en[1]) * k)
    fsu = fs0 * fu0 + (fs * fu - fs0 * fu0) * k          # the drawn bone lengths blend (upper: fs x fu)
    fs_ = fs0 + (fs - fs0) * k
    return el, fsu / fs_, fs_


def _clip_arm(C, J, s_, key, arm0):
    """(elbow, hand) of a clip arm on skeleton J between two keys (clips.arm_keys): each key a whole arm
    (clips.elbow_for at its target and rule; None: arm0, the character's own (elbow, hand)), blended by rotation."""
    pA, rA, pB, rB, s = key

    def whole(p, rule):
        if p is None:
            return arm0() if callable(arm0) else arm0
        if isinstance(p, tuple) and len(p) == 5:
            return _clip_arm(C, J, s_, p, arm0)
        h, e = _clips.elbow_for(C, J, s_, p, rule)[:2]
        return e, h
    if s <= 0.0:
        return whole(pA, rA)
    if s >= 1.0:
        return whole(pB, rB)
    a, b = whole(pA, rA), whole(pB, rB)
    S = J["sh"][s_]
    JA = {"sh": {s_: S}, "elbow": {s_: a[0]}, "hand": {s_: a[1]}, "P": J["P"]}
    JB = {"sh": {s_: S}, "elbow": {s_: b[0]}, "hand": {s_: b[1]}, "P": J["P"]}
    h, e = arm_arc(JA, JB, s_, max(0.0, min(1.0, s)))
    return e, h


def arm_arc(JA, JB, side, w):
    """G15: (hand, elbow) in rig units of an arm turning from its place in solve JA to its place in solve JB by
    weight w (forward kinematics, as rig._blend_elbows): the upper arm turns about the shoulder and the forearm
    about the elbow, so a hand changing place travels on an arc round the shoulder and its elbow moves
    continuously (a straight hand path from the head to the chest passes through the shoulder, where every IK bend
    rule jumps from one side to the other). A swing of more than ~140 degrees turns outward, never across the chest.
    (contact._arc: a supporting hand changing place; clip arms between their keys: _clip_arm.)"""
    sA, eA, hA = JA["sh"][side], JA["elbow"][side], JA["hand"][side]
    sB, eB, hB = JB["sh"][side], JB["elbow"][side], JB["hand"][side]
    a1 = math.atan2(eA[1] - sA[1], eA[0] - sA[0])
    b1 = math.atan2(eB[1] - sB[1], eB[0] - sB[0])
    a2 = _wrap(math.atan2(hA[1] - eA[1], hA[0] - eA[0]) - a1)
    b2 = _wrap(math.atan2(hB[1] - eB[1], hB[0] - eB[0]) - b1)
    d1 = _wrap(b1 - a1)
    if abs(d1) > 2.4:
        out = -1.0 if sA[0] <= JA["P"][0] else 1.0
        alt = d1 - math.copysign(2 * math.pi, d1)
        if out * math.cos(a1 + alt / 2) > out * math.cos(a1 + d1 / 2):
            d1 = alt
    lu = dist(sA, eA) + (dist(sB, eB) - dist(sA, eA)) * w
    lf = dist(eA, hA) + (dist(eB, hB) - dist(eA, hA)) * w
    sh = (sA[0] + (sB[0] - sA[0]) * w, sA[1] + (sB[1] - sA[1]) * w)
    u1 = a1 + d1 * w
    E = (sh[0] + lu * math.cos(u1), sh[1] + lu * math.sin(u1))
    if a2 * b2 < 0 and abs(a2) > .05 and abs(b2) > .05:
        # G15 retry 2: the elbow bends to the other side at the end (the bend sides of the two poses differ): the
        # forearm swivels about the upper arm through the camera (its part along the upper arm and its part across
        # it blend straight; the forearm is drawn shorter on the way, rig.arm_ik's swivel), never sweeping through
        # straight in the picture plane (a fist punched out at arm's length mid-move, into a neighbour's face)
        fA, fB = dist(eA, hA), dist(eB, hB)
        al = fA * math.cos(a2) + (fB * math.cos(b2) - fA * math.cos(a2)) * w
        pe = fA * math.sin(a2) + (fB * math.sin(b2) - fA * math.sin(a2)) * w
        ca, sa = math.cos(u1), math.sin(u1)
        return (E[0] + al * ca - pe * sa, E[1] + al * sa + pe * ca), E
    u2 = a2 + (b2 - a2) * w
    return (E[0] + lf * math.cos(u1 + u2), E[1] + lf * math.sin(u1 + u2)), E


def _clip_arms_over(pB, p):
    """Stage 0b: an arm a clip moves (exact hand target, elbow from clips.elbow_for) is the clip's in an acting blend
    too (a mood change during the clip): it is taken from the current pose by the clip's own weight, never swung
    round its joints between two moods' versions of it (their elbows can lie on opposite sides)."""
    cw = pB.get("_clip_w") or {}
    for s_, w_ in cw.items():
        k = w_ * w_ * (3 - 2 * w_)
        if k <= 0:
            continue
        hA, hB = p["hands"][s_], pB["hands"][s_]
        p["hands"] = dict(p["hands"], **{s_: (hA[0] + (hB[0] - hA[0]) * k, hA[1] + (hB[1] - hA[1]) * k)})
        eB = (pB.get("elbow_at") or {}).get(s_)
        eA = (p.get("elbow_at") or {}).get(s_)
        if eB is not None:
            e = eB if eA is None else (eA[0] + (eB[0] - eA[0]) * k, eA[1] + (eB[1] - eA[1]) * k)
            p["elbow_at"] = dict(p.get("elbow_at") or {}, **{s_: e})
        for key in ("arm_fs", "arm_fs_u"):
            a_ = float((p.get(key) or {}).get(s_, 1.0))
            b_ = float((pB.get(key) or {}).get(s_, 1.0))
            if abs(a_ - b_) > 1e-9:
                p[key] = dict(p.get(key) or {}, **{s_: a_ + (b_ - a_) * k})
        if k >= .5:
            p["hand_kind"] = dict(p.get("hand_kind") or {}, **{s_: (pB.get("hand_kind") or {}).get(s_, "relax")})


def _wrap(a):
    return (a + math.pi) % (2 * math.pi) - math.pi


def _lead_w(w, lead):
    """(upper arm weight, forearm weight) of a move at weight w: lead 1 = the upper arm leads, -1 = the forearm
    leads, 0 = together. Outside [0, 1] (anticipation, overshoot) both follow w."""
    if lead == 0 or not 0.0 < w < 1.0:
        return w, w
    a, b = w * (2 - w), w * w
    return (a, b) if lead > 0 else (b, a)


def _keep_arms(C, pB, p):
    """B2 hook preroll (act `keep_arms`, craft_version 2 only): the arms hold pose B's upper-arm and forearm exactly
    (their world angles and drawn lengths) on the blended body's shoulders; only the body, head and face blend."""
    JB, J = solve(C, pB), solve(C, p)
    hands, hint = dict(p["hands"]), {}
    for s_ in "RL":
        sh = J["sh"][s_]
        E = (sh[0] + JB["elbow"][s_][0] - JB["sh"][s_][0], sh[1] + JB["elbow"][s_][1] - JB["sh"][s_][1])
        hands[s_] = (E[0] + JB["hand"][s_][0] - JB["elbow"][s_][0], E[1] + JB["hand"][s_][1] - JB["elbow"][s_][1])
        hint[s_] = E
    p["hands"] = hands
    p["elbow_at"] = hint
    p["bend"] = {}


def _blend_elbows(C, pA, pB, p, w, cap=None):
    """S10: the arms of an acting blend move by rotation (forward kinematics), not by a straight hand path: the
    upper arm turns from its angle in pose A to its angle in pose B and the forearm bends from A's elbow angle to
    B's, both with the same weight w (anticipation and overshoot included). The hand travels on an arc, an arm
    that changes bend side passes through straight on the way, and the elbow never jumps. A swing of more than
    ~140 degrees turns outward (away from the body), never across the chest.

    cap (B2 hook preroll, craft_version 2 only) = (radians, anticipation depth a, overshoot o): the arm's
    anticipation and overshoot are scaled so the biggest joint swings at most that angle past either end (a big
    rise keeps the profile's timing but not its 20 % overshoot of 150 degrees)."""
    JA, JB, J = solve(C, pA), solve(C, pB), solve(C, p)
    up, fo = C["upper"], C["fore"]
    hint, hands = {}, dict(p["hands"])
    for s_ in "RL":
        a1, b1 = (math.atan2(JX["elbow"][s_][1] - JX["sh"][s_][1], JX["elbow"][s_][0] - JX["sh"][s_][0])
                  for JX in (JA, JB))
        a2, b2 = (_wrap(math.atan2(JX["hand"][s_][1] - JX["elbow"][s_][1],
                                   JX["hand"][s_][0] - JX["elbow"][s_][0]) - x1)
                  for JX, x1 in ((JA, a1), (JB, b1)))
        d1 = _wrap(b1 - a1)
        if abs(d1) > 2.4:
            out = -1.0 if J["sh"][s_][0] <= J["P"][0] else 1.0
            alt = d1 - math.copysign(2 * math.pi, d1)
            if out * math.cos(a1 + alt / 2) > out * math.cos(a1 + d1 / 2):
                d1 = alt
        sh = J["sh"][s_]
        # the forearm's bend takes the shorter way: through straight between two bend sides (the usual case), but
        # through folded between two nearly folded arms (a close-up's mic at the chin, the elbow down: its bend
        # reads +178 in one mood and -165 in the next, and the long way swings the forearm out past the frame edge)
        d2 = _wrap(b2 - a2) if _compat.modern() else b2 - a2      # engine_rev 1: the old (long-way) blend
        # successive breaking of joints: of three timings (together, the upper arm leading, the forearm leading)
        # the arm takes the one with the shortest hand path (an unfolding point lifts the elbow first instead of
        # dropping the hand to the waist on the way); fixed per move, so the path is continuous
        def hand_at(v1, v2):
            return (up * math.cos(a1 + d1 * v1) + fo * math.cos(a1 + d1 * v1 + a2 + d2 * v2),
                    up * math.sin(a1 + d1 * v1) + fo * math.sin(a1 + d1 * v1 + a2 + d2 * v2))

        best, lead = None, 0
        for ld in (0, 1, -1):
            pts = [hand_at(*_lead_w(i / 8, ld)) for i in range(9)]
            ln = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
            if best is None or ln < best * .9:
                best, lead = (ln if best is None else min(best, ln)), ld
        v1, v2 = _lead_w(w, lead)
        if cap and not 0.0 <= w <= 1.0:
            peak = cap[2] if w > 1.0 else cap[1]
            big = max(abs(d1), abs(d2))
            if peak > 0 and big * peak > cap[0]:
                k_ = cap[0] / (big * peak)
                v1 = v2 = 1.0 + (w - 1.0) * k_ if w > 1.0 else w * k_
        u1 = a1 + d1 * v1
        u2 = a2 + d2 * v2
        # G15: the drawn bone lengths of the two ends (a swivelled or foreshortened arm draws them shorter), so the
        # blend starts and ends exactly on the two poses' elbows and hands
        uA, uB = dist(JA["sh"][s_], JA["elbow"][s_]), dist(JB["sh"][s_], JB["elbow"][s_])
        fA, fB = dist(JA["elbow"][s_], JA["hand"][s_]), dist(JB["elbow"][s_], JB["hand"][s_])
        lu, lf = uA + (uB - uA) * v1, fA + (fB - fA) * v2
        E = (sh[0] + lu * math.cos(u1), sh[1] + lu * math.sin(u1))
        hands[s_] = (E[0] + lf * math.cos(u1 + u2), E[1] + lf * math.sin(u1 + u2))
        hint[s_] = E
        # an arm foreshortened at one end only (a close-up's hold folds the upper arm towards the camera in one mood
        # and not the next): the bone lengths solve() uses go from one end's to the other's with the same weights,
        # so the solved elbow lands on the hint (solve() with one end's lengths cannot reach it and swings it out)
        fsA, fsB = (float((pX.get("arm_fs") or {}).get(s_, 1.0)) for pX in (pA, pB))
        fuA, fuB = (float((pX.get("arm_fs_u") or {}).get(s_, 1.0)) for pX in (pA, pB))
        if (abs(fsA - fsB) > 1e-6 or abs(fuA - fuB) > 1e-6) and _compat.modern():
            # (an overshoot past either end never draws a bone longer than it is)
            fs_ = min(max(fsA, fsB), max(.05, fsA + (fsB - fsA) * v2))
            nu = min(max(fsA * fuA, fsB * fuB), max(.05, fsA * fuA + (fsB * fuB - fsA * fuA) * v1))
            p["arm_fs"] = dict(p.get("arm_fs") or {}, **{s_: fs_})
            p["arm_fs_u"] = dict(p.get("arm_fs_u") or {}, **{s_: nu / fs_})
    p["hands"] = hands
    p["elbow_at"] = hint
    p["bend"] = {}              # the blended elbows are placed exactly (forward kinematics): no bend-side rule


def blend_pose(pA, pB, w):
    """Pose pA -> pB at weight w (may leave [0, 1]: anticipation / overshoot)."""
    p = dict(pB if w >= .5 else pA)
    for k in BLEND_POSE:
        if k in pA and k in pB:
            p[k] = pA[k] + (pB[k] - pA[k]) * w
    if "hands" in pA and "hands" in pB:
        p["hands"] = {s_: (pA["hands"][s_][0] + (pB["hands"][s_][0] - pA["hands"][s_][0]) * w,
                           pA["hands"][s_][1] + (pB["hands"][s_][1] - pA["hands"][s_][1]) * w)
                      for s_ in pB["hands"] if s_ in pA["hands"]}
    eA, eB = pA["expr"], pB["expr"]
    e = dict(eB if w >= .5 else eA)
    for k in BLEND_EXPR:
        a_, b_ = float(eA.get(k, 0.0)), float(eB.get(k, 0.0))
        if a_ != b_:
            e[k] = a_ + (b_ - a_) * w
    e["open"] = max(.12, e["open"])
    e["pupil"] = max(.3, e["pupil"])
    p["expr"] = e
    p["mood"] = pB["mood"]
    p["act_w"] = w
    if "hp" in p:
        p["hp"] = max(-1.0, min(1.0, p["hp"]))
    return p


def _make_pose(C, f=0.0, ht=None, mood="idle", gesture=None, side="right", t=0.0, look=None, talk=0.0, blink=None,
               lean=0.0, tilt=0.0, x=0.0, ground=0.0, held=None, stance=1.0, bob=0.0, reach=None,
               item=None, crouch=None, lift=None, feet=None, weight=0.0, swing=0.0, stance_crouch=None,
               walk_hip=None, feet_f=None, clear=None, hp=0.0, turn=None, hand_to=None, ext_grip=None, sit=None,
               emo=None, face_add=None, listen=False, gt=None, vis=None, grips=None, fine=None, scroll=None,
               lotus=False, jaw=None, worn=None, item_params=None, carry_up=False, tight=False, clip=None,
               own_to=None, marks=None):
    """High-level pose -> pose dict (feet, hands and face parameters filled in; solve() + draw() use it).

    Ground contact (S4): both feet are planted on the ground line (the sole's outer ink edge is exactly at
    `ground`) unless `lift` raises one. Acting motion never slides or lifts a planted foot: a scared shake moves the
    pelvis (`sway`), a laugh bounce dips the knees, `crouch` (0..1) bends the knees with the feet planted, `weight`
    (-1..1) shifts the hips over one foot. lift: {"R"|"L": units} raises an ankle off the ground (a step, a tap).
    feet: {"R"|"L": (x, y)} explicit ankle targets (walk cycles, stairs), overriding the stance.
    swing: arm swing of a walk, -1..1 (+1: the right arm fully forward, the left back; relaxed arms only).
    stance_crouch: the crouch the stance width is set from (default: crouch). An animated crouch passes its largest
    value here, so the feet stay planted while the knees bend (the stance does not widen frame by frame).
    walk_hip: (top, amp, dip) a walk's hip height (engine/walk.py): the hips ride at min(standing height, top) less
    amp x dip (dip 0..1), so the body bob is exactly amp peak to peak and never asks a planted leg to stretch.

    reach: (x, y, w, kind, item) moves the near arm's hand towards world point (x, y) by weight
    w (0..1), with hand shape `kind`; item (or None) is held in that hand (hand-offs: both hands meet at one point)

    clear: {+1: [x, ...], -1: [x, ...]} reach clearance (rig x, this character's frame; nearest first): a gesturing
    hand held out to that side (a point, open arms, a wave) stops with its fingertips short of the first x it can
    clear, the elbow bending, so it never pokes the neighbour standing there (engine/stage2.py sets each x from a
    neighbour's near face, shoulder or elbow, less a gap)

    look: world point (x, y) the pupils aim at, or None (straight ahead / along the facing); each pupil is aimed
    along its own eye's line to that point (S7 eyelines)
    turn: (f0, f1, tau) a standing body turn from facing f0 to f1, tau s after the body started (S7,
    engine/eyeline.turn_feet): each foot steps in place to the new stance, so no planted foot slides
    hp: head pitch -1..1 (+1 = looking up; S7 vertical eyeline): the features move up and the chin lifts
    talk: voice level 0..1 (mouth shape), blink: None = automatic blinks from t, gesture None = mood default.

    S8/S9 contact (engine/contact.py):
    hand_to: {"R"|"L": (x, y, w, kind)} moves that hand from its gesture place towards world point (x, y) by weight
    w (0..1) and gives it hand shape `kind`; at w == 1 the IK puts the hand centre exactly on the point (a handshake
    or a hand-off point both hands share), so the caller keeps the point inside the arm's reach. A 5th item True
    marks a free move (a supporting hand changing place, a busy hand dropping): still cleared like a gesture. A 6th
    item (x, y) gives a free move's elbow (engine/contact._arc: the arm turns round the shoulder, G15).
    clear also keeps every free elbow behind the line (G6, _clear_elbows): only the exact contact hands and a
    reach are left alone.
    ext_grip: {"R"|"L": item} the hand grips an object that is drawn OUTSIDE the figure (the contact layer draws the
    object and then this hand's fingers over it): the figure draws only the palm.
    sit: {"w": 0..1 (0 standing, 1 seated), "px": pelvis x offset (units), "hip": hip height above the ankle line}
    the feet stay planted on the standing stance while the pelvis moves back and down onto a seat; relaxed hands
    rest on the thighs.

    S10 acting (engine/acting.py): emo = {lean, lean_x, hp, tilt, crouch, bob, weight} adds the emotion body, the
    idle layer and listener beats (lean: forward along the facing, faded out for a frontal body; lean_x: sideways;
    tilt: head roll in radians; an emotion's head pitch never turns the head against a clear eyeline pitch); face_add = {open, brow, smile, ...} adds to the face parameters (listener beats);
    listen: a listener while someone else speaks (mouth closed, rig.LISTEN_MOUTH); gt: the gestures' own clock
    (None = t; a hold freezes the gestures while breathing and blinks go on).

    S11 lip sync: vis = the frame's mouth shape from the audio (engine/lipsync.py: closed / small / wide / round),
    or None (no analysis: the talk level alone picks the shape, as before). mouth_shape() turns it into the drawn
    shape for the expression (a happy wide is a grin, an angry wide a shout, a closed mouth keeps the mood's
    closed line)."""
    e = expr(mood)
    if gt is None:
        gt = t
    if face_add:
        e = dict(e)
        for k_, v_ in face_add.items():
            e[k_] = float(e.get(k_, 0.0)) + float(v_)
        e["open"] = max(.15, e["open"])
    if listen:
        e = dict(e)
        e["mouth"] = LISTEN_MOUTH.get(e["mouth"], e["mouth"])
        talk = 0.0
        vis = None
    cf = (clip or {}).get("face") if C["kind"] == "human" else None
    if cf:
        # Stage 0b clip face (engine/clips.py): a mouth shape, the eyes, comic marks and small numeric adds
        e = dict(e)
        for k_, v_ in (cf.get("add") or {}).items():
            e[k_] = float(e.get(k_, 0.0)) + float(v_)
        if cf.get("mouth"):
            e["mouth"] = cf["mouth"]
            talk = 0.0 if cf["mouth"] in ("closed", "round", "pursed") else talk
            vis = None
        if cf.get("eyes"):
            if cf["eyes"] == "open":
                e.pop("eyes", None)
            else:
                e["eyes"] = cf["eyes"]
        if cf.get("marks"):
            e["marks"] = tuple(sorted(set(e.get("marks", ())) | set(cf["marks"])))
            # (the side a slap mark goes on: towards the slapper)
    cast_marks = ()
    if marks:
        # Stage 0c face-mark switch (cast `marks:`, engine/marks.py): any mark on any mood, or the mood's own off
        e = dict(e)
        e["marks"], cast_marks = _marks.apply(e.get("marks", ()), marks)
    if ht is None:
        ht = f
    if blink is None:
        blink = auto_blink(C, t)
    if e.get("eyes") == "closed":
        blink = 1.0                          # G15 meditative: the eyes stay shut (no blink cycle)
    shake = e.get("shake", 0.0)
    jit = 2.2 * math.sin(gt * 47.0) * shake
    bounce = e.get("bounce", 0.0) * 6 * abs(math.sin(gt * 11))
    mood_g = gesture is None or gesture == "auto"         # the mood's default gesture (not asked for)
    if mood_g:
        gesture = MOOD_GESTURE.get(e["name"], "none") if C["kind"] == "human" else "none"
    if gesture in PHONE_SLOT and C["kind"] == "human" and reach is None and not ext_grip:
        hv = [str(v) for s_, v in (held or {}).items() if s_ in ("R", "L") and v] or ([str(item)] if item else [])
        if hv and all(_items.carry_side(v) for v in hv):
            gesture = "none"                 # a side-carried item (an open umbrella, a suitcase) never comes up to
            # the chest: its arm stays down, the umbrella's shaft beside the face (held_hidden says so)
    if crouch is None:
        crouch = CROUCH.get(gesture, 0.0)
    sgn_f = 1 if f >= 0 else -1
    if emo:
        crouch = float(crouch) + float(emo.get("crouch", 0.0))
        # a forward lean shows side-on only: it fades out towards a frontal body (continuous through f = 0, so a
        # near-frontal character never swings from one side to the other); lean_x is a sideways sway as it is
        lean = lean + float(emo.get("lean", 0.0)) * max(-1.0, min(1.0, f / .35)) + float(emo.get("lean_x", 0.0))
        tilt = tilt + float(emo.get("tilt", 0.0))
        bob = bob + float(emo.get("bob", 0.0))
        weight = float(weight) + float(emo.get("weight", 0.0))
        eh = float(emo.get("hp", 0.0))
        hp_eye = float(hp or 0.0)
        if eh * hp_eye < 0:
            # an emotion's pitch against a clear eyeline pitch (looking up at someone while sad): the eyeline keeps
            # its sign, the emotion only flattens it (continuous in both)
            s_ = min(1.0, abs(hp_eye) / .15)
            eh = math.copysign(min(abs(eh), abs(hp_eye) * .7 * s_ + (1 - s_) * abs(eh)), eh)
        hp = hp_eye + eh
    crouch = max(0.0, min(1.0, float(crouch)))
    pose = dict(x=x, sway=jit + float(weight) * 8.0, ground=ground, f=max(-1.0, min(1.0, f)),
                ht=max(-1.0, min(1.0, ht)), mood=e["name"], expr=e, t=t, look=look, talk=float(talk or 0.0),
                blink=blink,
                lean=lean + C.get("hunch", 0.0) * (1 if f >= 0 else -1) + ((.05 if e["name"] == "angry" else 0.0)
                * (1 if f >= 0 else -1) - (.04 if e["name"] == "scared" else 0.0) * (1 if f >= 0 else -1)
                if not emo else 0.0),          # S10: with the acting layer, its emotion body owns the lean
                tilt=tilt + e.get("chin", 0.0) * (1 if f >= 0 else -1), bob=bob - bounce,
                breathe=math.sin(t * 2.2 + C["seed"] % 7), held=dict(held or {}), hand_kind={"R": "relax", "L": "relax"},
                hipk=HIPK - .16 * crouch, crouch=crouch, weight=float(weight),
                hp=max(-1.0, min(1.0, float(hp or 0.0))), listen=bool(listen), vis=vis)
    if cast_marks:
        pose["cast_marks"] = cast_marks
    if cf and cf.get("side") is not None:
        pose["mark_side"] = float(cf["side"])
    if fine is not None and not listen:
        pose["fine"] = fine                  # G15: fine viseme (engine/hd.py mouth set)
    if jaw is not None and not listen:
        pose["jaw"] = float(jaw)             # G15: jaw opening from the audio envelope
    if scroll is not None:
        pose["scroll"] = dict(scroll)
    if worn:
        pose["worn"] = [(str(w[0]), dict(w[1] or {})) for w in worn]      # worn items (engine/items.py)
    if item_params:
        pose["item_params"] = {str(k): dict(v) for k, v in item_params.items() if isinstance(v, dict)}
    if lotus and C["kind"] == "human":
        pose["lotus"] = True
    if walk_hip is not None and C["kind"] == "human":
        top, amp, dip = walk_hip
        h_hi = min(C["leg"] * pose["hipk"], float(top))
        pose["hipk"] = (h_hi - float(amp) * max(0.0, min(1.0, float(dip)))) / C["leg"]
    if clip and C["kind"] == "human":
        if clip.get("squat"):
            # Stage 0b deep knee bend (a squat): the hips drop below the shallow crouch, the feet stay planted
            pose["hipk"] = pose["hipk"] - SQUAT_K * max(0.0, min(1.0, float(clip["squat"])))
            pose["squat"] = float(clip["squat"])
        if clip.get("lift"):
            lift = dict(lift or {}, **clip["lift"])
    if C["kind"] != "human":
        pose["gesture"] = gesture or "none"
        return pose
    sc_ = crouch if stance_crouch is None else stance_crouch
    pose["feet"] = stance_feet(C, pose["f"], stance, sc_, x, ground)
    if sit:
        # seated / rising (S8 sit-stand): the feet keep the standing stance, the pelvis moves back onto the seat
        sw_ = max(0.0, min(1.0, float(sit.get("w", 1.0))))
        pose["x"] = x + float(sit.get("px", 0.0))
        if sit.get("hip") is not None:
            pose["hipk"] = min(pose["hipk"], float(sit["hip"]) / C["leg"])
        pose["sit_w"] = sw_
        # how far from a plain standing pose a sit / stand in progress is (the lean before rising included):
        # telemetry reports it as a deliberate crouch, so the standing-height checks leave it out
        pose["sit_act"] = max(sw_, max(0.0, min(1.0, float(sit.get("act", 0.0)))))
        pose["feet_fixed"] = True
    if pose.get("lotus"):
        from . import hd
        hd.lotus_pose(C, pose, x, ground)    # G15 padmasana: seated cross-legged on the ground
    if turn is not None and not feet and not pose.get("lotus"):
        from .eyeline import turn_feet
        r = turn_feet(C, turn[0], turn[1], turn[2], sc_, stance, x, ground)
        if r is not None:
            pose["feet"], feet_f = r[0], r[1]
            pose["feet_fixed"] = True
            pose["step_lift"] = sorted(r[2])          # feet in the air this frame (telemetry: not contacts)
    for s_, v in (feet or {}).items():
        if s_ in pose["feet"] and v is not None:
            pose["feet"][s_] = (float(v[0]), float(v[1]))
            pose["feet_fixed"] = True
    if feet_f:
        pose["feet_f"] = {s_: float(v) for s_, v in feet_f.items()}
    pose["lift"] = {}
    for s_, v in (lift or {}).items():
        if s_ in pose["feet"] and v:
            fx_, fy_ = pose["feet"][s_]
            pose["feet"][s_] = (fx_, fy_ - max(0.0, float(v)))
            pose["lift"][s_] = max(0.0, float(v))
    hop_ = float((clip or {}).get("hop") or 0.0) if C["kind"] == "human" else 0.0
    if hop_ > 0:
        # Stage 0b: a clip actor hops (a short slapper reaching a tall partner's cheek, engine/clips.py): the whole
        # body rises hop_ units, the feet tucked a little under it; the ground line stays (shadow, telemetry: air)
        pose["rise"] = hop_
        for s_ in list(pose["feet"]):
            fx_, fy_ = pose["feet"][s_]
            pose["feet"][s_] = (fx_, fy_ - hop_ * (1.0 + HOP_TUCK))
    pose["gesture"] = gesture
    pose["side"] = side
    if grips is not None:
        pose["grips"] = grips
    # hands need the shoulders: solve once with resting hands, then place the gesture
    pose["hands"] = {"R": (0.0, 0.0), "L": (0.0, 0.0)}
    J0 = solve(C, pose)
    hs_ = {s_: str(v) for s_, v in (held or {}).items() if s_ in ("R", "L") and v}
    if hs_ and reach is None and not ext_grip and C["kind"] == "human":
        # one item per hand (cast `held: {right: .., left: ..}`): the gesture's hand is chosen and the items it
        # cannot show are hidden, the same rules as a single `held: x` (held_hand_plan)
        two = [v for v in hs_.values() if _items.is_two_hand(v)]
        if two and not item:
            item, hs_ = two[0], {}           # a two-hand item takes both hands (a broom, a bat)
        else:
            sd_, shown = held_hand_plan(C, J0, pose, gesture, side, gt, hs_)
            if mood_g and len(shown) < len(hs_):
                gesture = "none"             # the mood's own gesture never hides an item asked for: arms down
                pose["gesture"] = gesture
            else:
                side, hs_ = sd_, shown
        held = hs_
        pose["held"] = dict(hs_)
        pose["side"] = side
    hands, kinds, held2 = gesture_targets(C, J0, pose, gesture, side, gt)
    gm = (clip or {}).get("gesture")
    if gm and gm[1] > 1e-6 and gm[0] != gesture:
        # Stage 0b: a gesture played for a while (cast `do:`) blends over the current one by its weight (the acting
        # curve: anticipation, overshoot, settle); hand shapes and items switch half-way
        q_ = dict(pose)
        h2, k2, held2b = gesture_targets(C, J0, q_, gm[0], gm[2], gm[3])
        w_ = float(gm[1])
        for s_ in "RL":
            if k2.get(s_, "relax") == "relax" and kinds.get(s_, "relax") == "relax":
                continue
            if k2.get(s_, "relax") == "relax":
                continue
            v_ = (q_.get("_via") or {}).get(s_)
            if v_ is not None:
                # a via point (clips: hold-ears under the chin): the hand travels a curve through it, not across
                # the face; at w 0 and 1 the ends are exact (no anticipation or overshoot off the curve: either
                # would leave it towards the face)
                wq_ = max(0.0, min(1.0, w_))
                a_, b_ = (1 - wq_) * (1 - wq_), 2 * wq_ * (1 - wq_)
                c_ = wq_ * wq_
                hands[s_] = (a_ * hands[s_][0] + b_ * v_[0] + c_ * h2[s_][0], a_ * hands[s_][1] + b_ * v_[1] + c_ * h2[s_][1])
            else:
                hands[s_] = (hands[s_][0] + (h2[s_][0] - hands[s_][0]) * w_,
                             hands[s_][1] + (h2[s_][1] - hands[s_][1]) * w_)
            if w_ >= .5:
                kinds[s_] = k2[s_]
                held2.pop(s_, None)
                if s_ in held2b:
                    held2[s_] = held2b[s_]
        if w_ >= .5:
            for k_ in ("elbow_at", "arm_fs_u", "grip_at", "strap", "grip_strap"):
                if q_.get(k_) is not None and q_.get(k_) is not pose.get(k_):
                    pose[k_] = q_[k_]
    if gesture in PHONE_SLOT and C["kind"] == "human" and reach is None and not ext_grip:
        _state_grip(C, pose, hands, held2, item, item_params)
        if gesture == "hold-up" and _compat.modern():        # engine_rev 1: the item where it was held
            _hold_up_cap(C, J0, pose, hands, held2, item, item_params)
        elif gesture == "hold" and carry_up and _compat.modern():
            _hold_lift(C, J0, pose, hands, held2, item, item_params)
    pose["bend"] = _bend_sides(C, J0, pose, gesture, side)
    if gm and gm[1] > 1e-6 and gm[0] != gesture:
        # the played gesture's arms keep that gesture's elbow sides all through the blend (no flip half-way)
        b2 = _bend_sides(C, J0, dict(pose, bend={}), gm[0], gm[2])
        g2_sides = [s_ for s_ in "RL" if gesture_targets(C, J0, dict(pose), gm[0], gm[2], 0.0)[1].get(s_, "relax")
                    != "relax"]
        pose["bend"] = dict(pose["bend"], **{s_: b2[s_] for s_ in g2_sides if s_ in b2})
    if gesture == STRIKE_GESTURE and C["kind"] == "human" and reach is None and not ext_grip:
        _raise_strike(C, J0, pose, hands, kinds, item, gt, tight)
    if tight and gesture in ("hold", "hold-up") and C["kind"] == "human" and reach is None and not ext_grip:
        _hold_show(C, J0, pose, hands, kinds, held2, gt, item)
    if (tight or carry_up) and held and not item and C["kind"] == "human" and reach is None and not ext_grip \
            and _compat.modern():
        held = _pair_carry(C, J0, pose, hands, kinds, held, tight, gt, item_params)
    if gesture in PHONE_SLOT and C["kind"] == "human":
        for s_, v in list((pose.get("held") or {}).items()):
            if s_ in hands and _items.carry_side(v):
                hands[s_] = rest_hand(C, J0, s_, gt)       # texting under an open umbrella: its arm stays down
                kinds[s_] = "grip"
                held2.pop(s_, None)
    if pose.get("sit_w"):
        _sit_hands(C, J0, hands, kinds, held2, pose["sit_w"])
    hto = {s_: v for s_, v in (hand_to or {}).items() if s_ in ("R", "L") and v is not None}
    if item and reach is None and not ext_grip and _items.is_two_hand(item):
        # a two-hand item (a broom, a bat, a thali): carried in front of the body, each hand exactly on its grip
        # the carry breathes: both hands and the item bob slowly together (a laptop, a newspaper or a tray ties both
        # hands, so no gesture moves the arms; a wide's small figures stood still for over a second)
        dy_ = C["torso"] * CARRY_BOB[0] * math.sin(TAU * gt / CARRY_BOB[1])
        lift_ = float((clip or {}).get("item_lift") or 0.0) if C["kind"] == "human" else 0.0
        if lift_:
            # Stage 0b: a clip lifts the item on the body's own marks (a barbell press): 0 the carry, 1 the front
            # rack (the grips at the collarbone, the bar under the chin), 2 overhead at the arms' full reach
            gy0 = sum(q_[1] for q_ in _items.two_hand_geom(C, J0, item)["grips"].values()) / 2
            shy_ = (J0["sh"]["R"][1] + J0["sh"]["L"][1]) / 2
            # (the rack stays under the chin on a short-necked body too: the bar never rests across the mouth)
            rack_ = max(shy_ + C["torso"] * ITEM_RACK, J0["head"][1] + C["head_ry"] + C["hand_r"] * 1.4)
            over_ = shy_ - (C["upper"] + C["fore"]) * ITEM_OVER
            k_ = max(0.0, lift_)
            ty_ = gy0 + (rack_ - gy0) * min(1.0, k_) + (over_ - rack_) * max(0.0, k_ - 1.0)
            dy_ = dy_ * max(0.0, 1.0 - k_) + (ty_ - gy0)
        carried_ = False                     # engine_rev 2: lifted to a medium's carry (_carry_lift)
        if not lift_ and _compat.modern():
            rl_ = _read_lift(C, J0, pose, item, _items.two_hand_geom(C, J0, item))
            if rl_:
                dy_ += rl_                   # a newspaper read at reading height (its top under the lower lip)
            elif carry_up and C["kind"] == "human":
                # engine_rev 2, a medium: the grips no lower than a single item's carry (FREE_CARRY_UP under the
                # chest point): a tray, a laptop or a bat carried at the belly was under the safe box
                # ... and never over the mouth: its top no higher than a page read in both hands (_read_lift)
                cl_ = _carry_lift(C, J0, pose, item)
                dy_ += cl_
                carried_ = cl_ < -1e-6
        g2 = _items.two_hand_geom(C, dict(J0, C=(J0["C"][0], J0["C"][1] + dy_)) if dy_ else J0, item)
        pose["two_hand"] = {"item": item, "origin": g2["origin"], "angle": g2["angle"], "dir": g2["dir"],
                            "r": g2["r"], "grips": g2["grips"]}
        if (item_params or {}).get(item):
            pose["two_hand"]["params"] = dict(item_params[item])
        gw_ = float((clip or {}).get("item_w", 1.0)) if C["kind"] == "human" else 1.0
        # engine_rev 2: a page read in both hands (two_hand `read`) is held by its side edges with the elbows down
        # at the sides (the free IK swung them out level with the shoulders, like wings)
        read_ = bool(not lift_ and _compat.modern() and C["kind"] == "human" and
                     ((_items.get(item) or {}).get("two_hand") or {}).get("read"))
        for s_, p_ in g2["grips"].items():
            if (lift_ or gw_ < 1.0 or read_ or carried_) and s_ not in hto:
                # a lifted bar: the elbows stay under the bar, front rack (never crossed in front of the chest); an
                # item a clip hands over: the hands reach it from their own places by the clip's weight
                h0 = hands[s_] if gw_ >= 1.0 else rest_hand(C, J0, s_, gt)    # (a held item's own gesture aside)
                own_ = (clip or {}).get("_own") if gw_ < 1.0 else None
                if own_:
                    h0 = (J0["sh"][s_][0] + own_[s_][0][0], J0["sh"][s_][1] + own_[s_][0][1])
                hb_ = (h0[0] + (p_[0] - h0[0]) * gw_, h0[1] + (p_[1] - h0[1]) * gw_)
                hp_, el_, fu_, fs_ = _clips.elbow_for(C, J0, s_, hb_, "down")
                if own_:
                    el_, fu_, fs_ = _own_handoff(C, J0, pose, own_, s_, hp_, gw_ * gw_ * (3 - 2 * gw_), el_,
                                                 fu_, fs_)
                elif gw_ < 1.0:
                    en_ = arm_ik(C, _still(C, pose), dict(pose, elbow_at={}), s_, hb_)[0]
                    k2_ = gw_ * gw_ * (3 - 2 * gw_)
                    el_ = (en_[0] + (el_[0] - en_[0]) * k2_, en_[1] + (el_[1] - en_[1]) * k2_)
                    fsu_ = 1.0 + (fs_ * fu_ - 1.0) * k2_
                    fs_ = 1.0 + (fs_ - 1.0) * k2_
                    fu_ = fsu_ / fs_
                hto[s_] = (hp_[0], hp_[1], 1.0, "grip" if gw_ > .05 else None, False, el_)
                if fu_ != 1.0:
                    pose["arm_fs_u"] = dict(pose.get("arm_fs_u") or {}, **{s_: fu_})
                if fs_ != 1.0:
                    pose["arm_fs"] = dict(pose.get("arm_fs") or {}, **{s_: fs_})
            hto.setdefault(s_, (p_[0], p_[1], 1.0, "grip"))
        held2.clear()
        item = None
    if clip and clip.get("arms") and C["kind"] == "human" and reach is None:
        # Stage 0b clip arms (engine/clips.py): exact hand targets on this frame's own skeleton (a contact verb's
        # hands win: they are in hand_to already)
        ct_, rots_ = _clips.rig_targets(C, J0, clip, gt)
        keys_ = _clips.arm_keys(C, J0, clip, gt)
        for s_, v in ct_.items():
            if s_ in hto or v[2] <= 1e-4:
                continue
            w_ = v[2]
            # G15: the arm moves by rotation between its keys (each key a whole arm: the hand on its target, the
            # elbow from the key's rule, clips.elbow_for), and between the character's own arm and its first or
            # last key (own: the arm drawn without the clip): the elbow never sweeps across a straight hand path
            own_ = clip.get("_own")
            if own_:
                S_ = J0["sh"][s_]
                o_ = own_[s_]
                arm0 = ((S_[0] + o_[1][0], S_[1] + o_[1][1]), (S_[0] + o_[0][0], S_[1] + o_[0][1]))
            else:
                def arm0(s_=s_):
                    # (no own arm given: the elbow the rig gives the gesture's hand on the still body)
                    q_ = dict(pose, elbow_at={k_: e_ for k_, e_ in (pose.get("elbow_at") or {}).items() if k_ != s_})
                    return arm_ik(C, _still(C, pose), q_, s_, hands[s_])[0], hands[s_]
            el_, hp_ = _clip_arm(C, J0, s_, keys_[s_], arm0)
            S_ = J0["sh"][s_]
            fs_ = max(.05, min(1.0, dist(el_, hp_) / C["fore"]))
            fu_ = max(.05, dist(S_, el_) / (C["upper"] * fs_))
            hto[s_] = (hp_[0], hp_[1], 1.0, v[3] if w_ > .05 else None, False, el_)
            pose["_clip_w"] = dict(pose.get("_clip_w") or {}, **{s_: max(0.0, min(1.0, w_))})
            if abs(fu_ - 1.0) > 1e-9:
                pose["arm_fs_u"] = dict(pose.get("arm_fs_u") or {}, **{s_: fu_})
            if fs_ < 1.0 - 1e-9:
                pose["arm_fs"] = dict(pose.get("arm_fs") or {}, **{s_: fs_})
        if rots_:
            pose["item_rot"] = rots_
    # a contact point (a grip, a clasp, a hug) is kept exactly; a "free" move (5th item true: a supporting hand
    # changing place, a busy hand dropping for the action) is still cleared from the neighbours like a gesture
    exact = {s_: v for s_, v in hto.items() if not (len(v) > 4 and v[4])}
    if swing:
        _swing_arms(C, J0, hands, kinds, held2, float(swing))

    def _hand_to(s_, v):
        tx, ty, w, kind = v[:4]
        # S8 contact: this hand goes to a world point (weight w from its gesture place)
        w = max(0.0, min(1.0, float(w)))
        h0 = hands[s_]
        hands[s_] = (h0[0] + (float(tx) - h0[0]) * w, h0[1] + (float(ty) - h0[1]) * w)
        if w > .05 and kind:
            kinds[s_] = kind
        held2.pop(s_, None)
        # a hand reaching to a contact point bends its elbow down (a forward reach, not a chicken wing). G15: by
        # how far the hand has travelled from its gesture place (down_w), so a hand that is already at its contact
        # place keeps its gesture's bend side and a reaching arm turns its elbow down on the way (no flip)
        travel = math.hypot(float(tx) - h0[0], float(ty) - h0[1]) * w
        u_ = max(0.0, min(1.0, travel / (C["upper"] * TO_C_TRAVEL)))
        free_ = len(v) > 4 and v[4]
        if len(v) > 5 and v[5] is not None:
            # a free move along an arc (engine/contact.py): its elbow is given exactly
            pose["elbow_at"] = dict(pose.get("elbow_at") or {}, **{s_: (float(v[5][0]), float(v[5][1]))})
            pose["bend"] = {k_: b_ for k_, b_ in (pose.get("bend") or {}).items() if k_ != s_}
        else:
            Jr = _still(C, pose)
            q = dict(pose, bend={}, elbow_at={}, to_c={}, elbow_down=() if free_ else (s_,))
            c_t = arm_ik(C, Jr, q, s_, hands[s_], want_c=True)[3]
            k_ = u_ * u_ * (3 - 2 * u_)
            pose["to_c"] = dict(pose.get("to_c") or {}, **{s_: (k_, c_t)})
            if own_to and s_ in own_to and k_ < 1.0:
                # G15: a contact hand near its own place (a hug's first frame, a handshake letting go) keeps the
                # elbow of the arm the character draws without the contact (its own bend, an elbow tucked clear
                # of a neighbour), carried along with the hand, blended to the contact's elbow by the same
                # travel weight: the elbow never flips at either end of a contact
                pose["elbow_down"] = sorted(set(pose.get("elbow_down") or ()) | {s_})
                ec = arm_ik(C, J0, pose, s_, hands[s_])[0]
                el, fu_, fs_ = _own_handoff(C, J0, pose, own_to, s_, hands[s_], k_, ec, 1.0, 1.0)
                pose["elbow_at"] = dict(pose.get("elbow_at") or {}, **{s_: el})
                pose["_own_el"] = sorted(set(pose.get("_own_el") or ()) | {s_})
                pose["bend"] = {k2: b_ for k2, b_ in (pose.get("bend") or {}).items() if k2 != s_}
                pose["to_c"] = {k2: b_ for k2, b_ in pose["to_c"].items() if k2 != s_}
                for key, val in (("arm_fs_u", fu_), ("arm_fs", fs_)):
                    if abs(val - 1.0) > 1e-9:
                        pose[key] = dict(pose.get(key) or {}, **{s_: val})
        pose["elbow_down"] = sorted(set(pose.get("elbow_down") or ()) | {s_})
    for s_, v in hto.items():
        if s_ not in exact:
            _hand_to(s_, v)
    gripped = set(pose.get("grip_at") or {}) - set(hto)          # G9 hold-rail: the fist stays on its strap
    if clear and gesture not in NO_CLEAR:
        free_ = {s_: h for s_, h in hands.items() if s_ not in exact and s_ not in gripped}    # contact hands kept
        down = _clear_hands(C, J0, free_, kinds, held2, clear, t)
        hands.update(free_)
        if down:
            pose["elbow_down"] = sorted(set(pose.get("elbow_down") or ()) | down)
    for s_, v in exact.items():
        _hand_to(s_, v)
    if ext_grip:
        pose["ext_grip"] = {s_: v for s_, v in ext_grip.items() if s_ in ("R", "L")}
        for s_ in pose["ext_grip"]:
            held2.pop(s_, None)
            kinds[s_] = "grip"
    pose["hands"] = hands
    pose["hand_kind"] = kinds
    for s_ in (held or {}):
        if s_ in ("R", "L") and s_ not in (pose.get("ext_grip") or {}):
            kinds[s_] = "grip"                 # one item per hand (cast `held: {right: .., left: ..}`)
    for k, v in held2.items():
        pose["held"].setdefault(k, item if (item and v == "phone") else v)
    if item and not pose["held"] and reach is None:
        # holding something while the gesture uses the hands otherwise (a point, a fist): the object stays in a
        # free hand, hanging at the side, instead of vanishing
        free = [s_ for s_ in "RL" if kinds.get(s_, "relax") == "relax"]
        if free:
            fk = min(free, key=lambda s_: J0["depth"][s_])
            pose["held"][fk] = item
            kinds[fk] = "grip"
            if C["kind"] == "human" and not _items.carry_side(item) and fk not in hto and _compat.modern():
                # carried at the waist, the elbow bent (not hanging by the hip): a medium shot keeps it (key
                # action) in its safe box and a long belan or ruler does not reach below the knees
                h0, ch_ = hands[fk], J0["C"]
                cy_ = FREE_CARRY_UP if carry_up else FREE_CARRY[1]       # a medium: up to the chest (safe box)
                hands[fk] = (h0[0] + (ch_[0] - h0[0]) * FREE_CARRY[0], ch_[1] + C["torso"] * cy_)
                pose["elbow_down"] = sorted(set(pose.get("elbow_down") or ()) | {fk})
                if J0["depth"][fk] > .15:
                    pose["front_carry"] = [fk]   # a turned body's far hand: drawn in front of the torso (draw)
    if C["kind"] == "human" and reach is None:
        for s_, v in list((pose.get("held") or {}).items()):
            if s_ in ("R", "L") and s_ not in hto and isinstance(v, str) \
                    and _items.lifted(v, (item_params or {}).get(v)) \
                    and hands[s_][1] > J0["C"][1] + C["torso"] * .45:
                # an open umbrella: the elbow bent, the hand at the chest out at its side (not hanging by the hip),
                # so the shaft rises from the chest clear of the head (items.hand_vars hb)
                sh = J0["sh"][s_]
                out = -1 if sh[0] <= J0["P"][0] else 1
                U = C["upper"] + C["fore"]
                # at least beside the head (a kid's head is wider than its shoulders): the shaft then rises
                # upright and the canopy is over the head, not off to its side
                hx_ = J0["head"][0]
                x_ = sh[0] + out * U * LIFT_HAND[0]
                x_ = hx_ + out * max(out * (x_ - hx_), C["head_rx"] * LIFT_HAND[2] + .7 * C["hand_r"])
                hands[s_] = (x_, sh[1] + U * LIFT_HAND[1])
                kinds[s_] = "grip"
                pose["elbow_down"] = sorted(set(pose.get("elbow_down") or ()) | {s_})   # the elbow low at its side
    if clip and "item" in clip and C["kind"] == "human" and reach is None:
        # Stage 0b: the clip's item in its main hand (a cup to drink from, a dumbbell); None: let go (thrown)
        ci, mk = clip["item"], clip.get("main")
        if mk in ("R", "L"):
            for s_ in list(pose["held"]):
                if s_ != mk and ci is not None and pose["held"][s_] == ci:
                    del pose["held"][s_]                 # the item moves to the clip's hand
                    if kinds.get(s_) == "grip" and s_ not in hto:
                        kinds[s_] = "relax"
            if ci is None:
                pose["held"].pop(mk, None)
            else:
                pose["held"][mk] = ci
                if kinds.get(mk, "relax") in ("relax", "open", "palm", "open-up"):
                    kinds[mk] = "grip"
    if reach is not None:
        rx_, ry_, w, kind, item = reach
        gk = "R" if J0["depth"]["R"] <= J0["depth"]["L"] else "L"        # the near arm reaches (drawn on top)
        U = (C["upper"] + C["fore"]) * .97
        sh = J0["sh"][gk]
        dx, dy = rx_ - sh[0], ry_ - sh[1]
        dl = math.hypot(dx, dy)
        if dl > U:                                   # out of reach: stretch towards it
            rx_, ry_ = sh[0] + dx * U / dl, sh[1] + dy * U / dl
        h0 = hands[gk]
        w = max(0.0, min(1.0, w))
        hands[gk] = (h0[0] + (rx_ - h0[0]) * w, h0[1] + (ry_ - h0[1]) * w)
        if w > .05 and kind:
            kinds[gk] = kind
        for k_ in list(pose["held"]):
            if pose["held"][k_] in ("phone", "phone-ear") and item:
                del pose["held"][k_]
        if item:
            pose["held"][gk] = item
            kinds[gk] = "grip"
    if clear and gesture not in NO_CLEAR:
        # no free arm's elbow pokes a neighbour: the contact hands (exact points, a reach) are left alone
        keep_ = {s_: e_ for s_, e_ in (pose.get("elbow_at") or {}).items()
                 if s_ in (pose.get("_clip_w") or {}) or s_ in (pose.get("_own_el") or ())}
        _clear_elbows(C, J0, pose, set(exact) | gripped | ({gk} if reach is not None else set()), clear)
        if keep_:
            # Stage 0b: a clip arm's elbow (clips.elbow_for) is exact like its hand, and so is a contact hand's
            # hand-off elbow (_hand_to): clearing never drops it
            pose["elbow_at"] = dict(pose.get("elbow_at") or {}, **keep_)
            pose["bend"] = {k_: b_ for k_, b_ in (pose.get("bend") or {}).items() if k_ not in keep_}
    return pose


def raise_fits(C, item):
    """True: a close-up has room for this body raising this strike item (`gesture: fist`) beside its face inside
    the safe box (_raise_strike's fit; engine/schema.py warns when not: a lathi, a realistic figure's ruler)."""
    if C.get("kind") != "human" or not _items.strikes(item):
        return True
    return bool(make_pose(C, item=item, gesture=STRIKE_GESTURE, tight=True).get("raise_fit", True))


def raise_clear(C, item):
    """engine_rev 2: True: a close-up has room for this body to raise this strike item off the side of its head
    (raised to hit). False: a wide head fills the close-up's safe width, so the item is held up at the ear, over
    the side of the head (engine/schema.py warns: a medium shows the raise)."""
    if C.get("kind") != "human" or not _items.strikes(item):
        return True
    prev = _compat._CUR[0]
    _compat._CUR[0] = _compat.CURRENT
    try:
        p = make_pose(C, item=item, gesture=STRIKE_GESTURE, tight=True)
    finally:
        _compat._CUR[0] = prev
    return bool(p.get("raise_clear", True))


def raised_box(item, h, r, rz, tight=False, lean=None):
    """The box of an item raised to hit (draw_held: turned about the fist h, leaning out by RAISE_LEAN, or by
    lean: a close-up's fitted lean, pose["raised_lean"])."""
    off = HOLD_OFF[item]
    e = _items.get(item)
    bx = (e or {}).get("box") or (-1.0, -1.0, 1.0, 1.0)
    a = (math.pi if off[1] > 0 else 0.0) + (raise_lean(item, tight) if lean is None else lean) * rz
    ca, sa = math.cos(a), math.sin(a)
    pts = [((off[0] + x) * r, (off[1] + y) * r) for x in (bx[0], bx[2]) for y in (bx[1], bx[3])]
    pts = [(h[0] + x * ca - y * sa, h[1] + x * sa + y * ca) for x, y in pts]
    return (min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts))


def raise_lean(item, tight=False):
    """How far a raised item leans out from upright (radians): RAISE_LEAN, less for a long one (a ruler, a lathi:
    the same sideways reach of its tip as a chappal's, so it stays over the shoulder, not out past the frame)."""
    if tight:
        return RAISE_LEAN[1]
    e = _items.get(item)
    bx = (e or {}).get("box") or (-1.0, -1.0, 1.0, 1.0)
    half = max(1.0, (bx[3] - bx[1]) / 2)
    return RAISE_LEAN[0] * min(1.0, RAISE_LEAN[2] / half)


def shown_box(item, h, r, params=None):
    """The box of an item held up beside the chin in a close-up (_hold_show): its own box about the grip h, cut
    half a hand radius under the grip when the object stands above the fist (a mic's handle, the fist)."""
    off = _items.hold_of(item, params) or HOLD_OFF[item]
    bx = _items.box_of(item, params) or (-1.0, -1.0, 1.0, 1.0)
    b = (h[0] + (off[0] + bx[0]) * r, h[1] + (off[1] + bx[1]) * r, h[0] + (off[0] + bx[2]) * r,
         h[1] + (off[1] + bx[3]) * r)
    if b[1] < h[1] - r and (not _compat.modern() or h[1] - b[1] >= b[3] - h[1]):
        # (engine_rev 2: only an item standing above the fist; one hanging under it, a tiffin's tins under its
        # grip, keeps its whole box: the box sat on the lid and the grip, the tins out of it)
        b = (b[0], b[1], b[2], min(b[3], h[1] + .5 * r))
    return b


def item_held_box(item, h, r, params=None, rot=None):
    """The box of a held item as draw_held draws it in a plain hold (engine_rev 2): its registry box about its grip
    offset from the fist h, turned by rot (a clip's tip), with the fist itself. None: the item has no registered
    box or its drawing is placed by the holder's body (items.body_placed: an open umbrella's canopy, a trolley):
    the caller keeps its generic hand box."""
    if not isinstance(item, str) or HOLD_OFF.get(item) is None or _items.body_placed(item, params):
        return None
    off = _items.hold_of(item, params) or HOLD_OFF[item]
    bx = _items.box_of(item, params)
    if bx is None:
        return None
    pts = [((off[0] + x) * r, (off[1] + y) * r) for x in (bx[0], bx[2]) for y in (bx[1], bx[3])]
    if rot:
        ca, sa = math.cos(rot), math.sin(rot)
        pts = [(x * ca - y * sa, x * sa + y * ca) for x, y in pts]
    pts += [(-r * HELD_FIST, -r * HELD_FIST), (r * HELD_FIST, r * HELD_FIST)]
    return (h[0] + min(p[0] for p in pts), h[1] + min(p[1] for p in pts), h[0] + max(p[0] for p in pts),
            h[1] + max(p[1] for p in pts))


HELD_FIST = 1.2              # hand radii: the fist round the grip, part of a held item's box (item_held_box)
KEY_UP, KEY_DOWN = 2.8, 1.4  # hand radii: a held item's key action (anchors held_key) from over to under the fist


def _union_box(a, b):
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _state_grip(C, pose, hands, held2, item, item_params):
    """A state gripped at another point (items `state_hold`: an open book at its lower edge): the hands move to
    that point and the object stays where the plain grip holds it (at the chest)."""
    nk = next((s_ for s_, v in held2.items() if v == "phone"), None)
    it = (pose.get("held") or {}).get(nk) or item if nk else None
    e = _items.get(it) if isinstance(it, str) else None
    if e is None:
        return
    st = e["state_hold"].get(_items.look(e, (item_params or {}).get(it), True) or "")
    if not st:
        return
    r = C["hand_r"]
    dx, dy = (e["hold"][0] - st[0]) * r, (e["hold"][1] - st[1]) * r
    for s_ in ("R", "L"):
        if s_ in hands and (s_ == nk or held2.get(s_) is None):
            hands[s_] = (hands[s_][0] + dx, hands[s_][1] + dy)


def _hold_up_lim(C, J, pose):
    """The highest an item held up in front of the body may reach (y): a realistic figure's under its chin and its
    shoulders, a cartoon body's under its lower lip (its big head overlaps its shoulders: a closed notebook, a
    remote at the chin covered the mouth while the character talked)."""
    ry = C["head_ry"]
    if C.get("detail") == "high":
        return max(J["head"][1] + ry * ((1.12 if C.get("beard") else 1.0) + HOLD_UP_CHIN),
                   min(J["sh"]["R"][1], J["sh"]["L"][1]))
    try:
        my = _items.mouth_anchor(C, J, pose)[0][1]
    except Exception:
        my = J["head"][1] + ry * .58
    return my + ry * HOLD_UP_MOUTH


def _read_lift(C, J, pose, item, g2):
    """A two-hand item read in front of the body (items two_hand `read`: a newspaper): held up at reading height,
    its top under the chin / lower lip (_hold_up_lim) at the top of the carry bob, so it never covers the mouth and
    a medium (frame cut above the knees) keeps the whole page in the safe box. -> the lift (y, negative up)."""
    e = _items.get(item)
    th = (e or {}).get("two_hand") or {}
    if not th.get("read") or C.get("kind") != "human" or J.get("head") is None:
        return 0.0
    bx = e.get("box") or (-2.0, -2.0, 2.0, 2.0)
    ca, sa = math.cos(g2["angle"]), math.sin(g2["angle"])
    r = g2["r"]
    top = min(g2["origin"][1] + (x * g2["dir"] * sa + y * ca) * r for x in (bx[0], bx[2]) for y in (bx[1], bx[3]))
    return _hold_up_lim(C, J, pose) + C["torso"] * CARRY_BOB[0] - top


def _carry_lift(C, J, pose, item):
    """engine_rev 2, a medium: a two-hand item carried in front (a tray, a laptop, a bat) comes up until its grips
    are no lower than a single item's medium carry (FREE_CARRY_UP torso lengths under the chest point), its top
    never over the chin / lower lip (_hold_up_lim, as a page read in both hands). -> the lift (y, <= 0)."""
    if C.get("kind") != "human" or J.get("head") is None:
        return 0.0
    e = _items.get(item) or {}
    g2 = _items.two_hand_geom(C, J, item)
    gy = sum(q_[1] for q_ in g2["grips"].values()) / max(1, len(g2["grips"]))
    want = J["C"][1] + C["torso"] * FREE_CARRY_UP - gy
    if want >= 0:
        return 0.0
    bx = e.get("box") or (-2.0, -2.0, 2.0, 2.0)
    ca, sa = math.cos(g2["angle"]), math.sin(g2["angle"])
    r = g2["r"]
    top = min(g2["origin"][1] + (x * g2["dir"] * sa + y * ca) * r for x in (bx[0], bx[2]) for y in (bx[1], bx[3]))
    room = _hold_up_lim(C, J, pose) + C["torso"] * CARRY_BOB[0] + C["head_ry"] * CARRY_CHIN - top
    return min(0.0, max(want, room))


def _hold_up_cap(C, J, pose, hands, held2, item, item_params):
    """A realistic figure's medium "hold-up" (the item at the upper chest): its big hand and item (an open book)
    covered the chin, the neck and the shoulders. The item's top stays HOLD_UP_CHIN head ry under the chin and
    under the shoulders; both hands come down together, at most to HOLD_UP_LOW torso lengths under the chest
    point. A cartoon body's head overlaps its shoulders: its item's top stays HOLD_UP_MOUTH head ry under the
    mouth instead (a closed notebook covered the lower lip while the character talked)."""
    nk = next((s_ for s_, v in held2.items() if v == "phone"), None)
    it = (pose.get("held") or {}).get(nk) or item if nk else None
    if not isinstance(it, str) or J.get("head") is None:
        return
    prm = (item_params or {}).get(it)
    off = _items.hold_of(it, prm)
    bx = _items.box_of(it, prm) or (-1.0, -1.0, 1.0, 1.0)
    if off is None:
        return
    r = C["hand_r"]
    top = hands[nk][1] + (off[1] + bx[1]) * r
    lim = _hold_up_lim(C, J, pose)
    low = J["C"][1] + C["torso"] * HOLD_UP_LOW - hands[nk][1]
    d = min(lim - top, low)
    if d > 0:
        for s_ in ("R", "L"):
            if s_ in hands and (s_ == nk or held2.get(s_) is None):
                hands[s_] = (hands[s_][0], hands[s_][1] + d)


def _hold_lift(C, J, pose, hands, held2, item, item_params):
    """engine_rev 2, a medium's plain "hold" of a tall item (a report card, a paper, a tiffin: not raised to the
    upper chest, hold_up_ok): it comes up until its top is under the lower lip / chin (_hold_up_lim), at most to
    the "hold-up" grip height, so a short body's item (a kid's big head over short legs) is not cut by the frame
    bottom. Both hands move together (the supporting one too)."""
    nk = next((s_ for s_, v in held2.items() if v == "phone"), None)
    it = ((pose.get("held") or {}).get(nk) or item) if nk else None
    if not isinstance(it, str) or J.get("head") is None or C.get("kind") != "human":
        return
    prm = (item_params or {}).get(it)
    off = _items.hold_of(it, prm)
    bx = _items.box_of(it, prm)
    if off is None or bx is None:
        return
    r = C["hand_r"]
    top = hands[nk][1] + (off[1] + bx[1]) * r
    d = max(_hold_up_lim(C, J, pose) - top, J["C"][1] + C["torso"] * HOLD_UP - hands[nk][1])
    if d < 0:
        for s_ in ("R", "L"):
            if s_ in hands and (s_ == nk or held2.get(s_) is None):
                hands[s_] = (hands[s_][0], hands[s_][1] + d)


def _fold_arm(C, J, pose, s_, hand, out):
    """A realistic figure's hand brought up near its own shoulder (a close-up's shown or raised item): its long arm
    cannot fold flat there, the IK's elbow would cross the chest. The elbow goes out by `out` (screen units, signed)
    from the shoulder and under the hand, the forearm reaching the hand, and the upper arm points at the camera
    (drawn foreshortened, pose arm_fs_u, as HD point-up)."""
    sh = J["sh"][s_]
    ex = sh[0] + out
    dx = ex - hand[0]
    fo = C["fore"]
    ey = hand[1] + math.sqrt(max(0.0, fo * fo - dx * dx))
    du = math.hypot(ex - sh[0], ey - sh[1])
    if du > C["upper"] or abs(dx) >= fo:
        return
    pose["arm_fs_u"] = dict(pose.get("arm_fs_u") or {}, **{s_: max(.3, du / C["upper"])})
    pose["elbow_at"] = dict(pose.get("elbow_at") or {}, **{s_: (ex, ey)})
    pose["bend"] = {k: v for k, v in (pose.get("bend") or {}).items() if k != s_}
    pose["elbow_down"] = sorted(set(pose.get("elbow_down") or ()) - {s_})


def _hold_show(C, J, pose, hands, kinds, held2, t, item=None):
    """A close-up (`tight`, engine/stage2.py): the held item comes up beside the chin on the near hand's side (a mic
    at the mouth, a cup at the lips, a phone shown): below the chin a close-up has no room inside the safe box.
    The supporting far hand lets go and hangs (under the frame)."""
    nk = next((s_ for s_, v in held2.items() if v == "phone"), None)
    if nk is None:
        return
    sh, head, ry = J["sh"][nk], J["head"], C["head_ry"]
    ns = 1 if sh[0] >= J["C"][0] else -1                   # the hand's own side of the body (not across the face)
    # the upper arm hangs at the side, the forearm folds up and a little in: the hand at about the chin beside the
    # mouth on its own side (a cartoon body's shoulders are at its jaw), never across the face; elbow_at fixes the
    # elbow, so a turned body folds the same way
    el = (sh[0] + ns * C["upper"] * HOLD_SHOW[0], sh[1] + C["upper"] * .97)
    hand = (el[0] - ns * C["fore"] * math.sin(HOLD_SHOW[1]), el[1] - C["fore"] * math.cos(HOLD_SHOW[1]))
    if hand[1] > head[1] + ry * HOLD_SHOW[2]:
        # a realistic figure (small head, shoulders well under the chin): the elbow comes forward and the hand up
        # beside the jaw (the arm still folds down at the side). Its hands and items are big for its small head:
        # the item is placed by its own box, its top no higher than the mouth and its inner edge out past the
        # mouth corner (HOLD_SHOW_R), so it never covers the eyes or the mouth
        it = (pose.get("held") or {}).get(nk) or item
        if isinstance(it, str) and HOLD_OFF.get(it) is not None:
            b = shown_box(it, (0.0, 0.0), C["hand_r"], (pose.get("item_params") or {}).get(it))
            inner = -b[0] if ns > 0 else b[2]
            hand = (head[0] + ns * (C["head_rx"] * HOLD_SHOW_R[0] + inner), head[1] + ry * HOLD_SHOW_R[1] - b[1])
        else:
            hand = (head[0] + ns * C["head_rx"] * HOLD_SHOW[3][0], head[1] + ry * HOLD_SHOW[3][1])
        el = (sh[0] + ns * C["upper"] * .1, sh[1] + C["upper"] * .6)
        pose["elbow_at"] = dict(pose.get("elbow_at") or {}, **{nk: el})
        _fold_arm(C, J, pose, nk, hand, ns * C["upper"] * HOLD_SHOW_R[2])
    else:
        if _compat.modern():
            # engine_rev 2: the fist's key-action bottom (KEY_DOWN) at most HOLD_SHOW_FIT face heights under the
            # face top: a close-up at its band's lower edge keeps it in the safe box (a long-armed body's fist at its
            # low shoulder was under it, whatever it held). The forearm comes up with the hand
            fh = ry * (2.0 + C["hair_top"])
            lo = head[1] - ry * (1.0 + C["hair_top"]) + fh * HOLD_SHOW_FIT - KEY_DOWN * C["hand_r"]
            if hand[1] > lo:
                el = (el[0], el[1] - (hand[1] - lo))
                hand = (hand[0], lo)
                du = math.hypot(el[0] - sh[0], el[1] - sh[1])
                if du < C["upper"]:      # the upper arm comes forward (drawn foreshortened, as _fold_arm)
                    pose["arm_fs_u"] = dict(pose.get("arm_fs_u") or {}, **{nk: max(.3, du / C["upper"])})
        pose["elbow_at"] = dict(pose.get("elbow_at") or {}, **{nk: el})
    hands[nk] = hand
    pose["shown"] = [nk]
    pose["bend"] = {k: v for k, v in (pose.get("bend") or {}).items() if k != nk}
    fk = "L" if nk == "R" else "R"
    hands[fk] = rest_hand(C, J, fk, t)
    kinds[fk] = "relax"


def _pair_carry(C, J, pose, hands, kinds, held, tight, t, item_params=None):
    """engine_rev 2, one item per hand (cast `held: {right: .., left: ..}`) at the hands' rest (no gesture moves
    them): a medium (`carry_up`) carries each item at the chest, the elbows bent, as it carries a single item in a
    free hand (FREE_CARRY_UP: hanging at the hips both were under the safe box); a close-up (`tight`) shows the
    near hand's item beside the chin (_hold_show, as a single held item) and the other hand, under the frame,
    lets its item go (not drawn; engine/schema.py warns: a medium shows both). An item carried at the side (a
    suitcase, an open umbrella) keeps its own carry. -> the hand mapping still held."""
    ip = item_params or {}
    ph = pose.get("held") or {}
    low = J["C"][1] + C["torso"] * FREE_CARRY[1]
    sides = [s_ for s_, v in held.items() if s_ in ("R", "L") and isinstance(v, str) and v and ph.get(s_) == v
             and not _items.carry_side(v) and not _items.lifted(v, ip.get(v)) and not _items.is_two_hand(v)
             and hands[s_][1] >= low - 1e-6]
    if not sides:
        return held
    if tight:
        nk = min(sides, key=lambda s_: J["depth"][s_])
        _hold_show(C, J, pose, hands, kinds, {nk: "phone"}, t, held[nk])
        fk = "L" if nk == "R" else "R"
        if fk in sides:
            held = {k: v for k, v in held.items() if k != fk}
            pose["held"] = {k: v for k, v in ph.items() if k != fk}
            pose["pair_dropped"] = [fk]
        return held
    ch_ = J["C"]
    for s_ in sides:
        h0 = hands[s_]
        hands[s_] = (h0[0] + (ch_[0] - h0[0]) * FREE_CARRY[0], ch_[1] + C["torso"] * FREE_CARRY_UP)
        kinds[s_] = "grip"
        pose["elbow_down"] = sorted(set(pose.get("elbow_down") or ()) | {s_})
        if J["depth"][s_] > .15:
            pose["front_carry"] = sorted(set(pose.get("front_carry") or ()) | {s_})
    return held


def _raise_strike(C, J, pose, hands, kinds, item, t, tight=False):
    """`gesture: fist` with a `strike: true` item (a chappal, a ruler, a belan): the fist hand takes the item and
    rises beside the head on its own side, a small threatening shake; draw_held turns the item to point up and
    out (pose["raised"]). One item per hand: the plan already made the item's hand the fist one. In a close-up
    (`tight`) the fist is at the ear, the item upright against the side of the head (a close-up has no room
    beside the head inside the safe box)."""
    fk = next((s_ for s_ in "RL" if kinds.get(s_) == "fist"), None)
    if fk is None:
        return
    hv = pose.get("held") or {}
    it = hv.get(fk) if hv else item
    if not it or not _items.strikes(it):
        return
    ok = "L" if fk == "R" else "R"
    if tight and J.get("head") is not None and J["depth"][fk] > J["depth"][ok] + RAISE_NEAR:
        # a close-up of a turned body: the near hand raises it (the far hand at the ear is behind the head, the
        # item hidden). The items trade hands; the far hand rests
        hv = pose.setdefault("held", {})
        other = hv.pop(ok, None)
        if other:
            hv[fk] = other
        else:
            hv.pop(fk, None)
        hands[fk], kinds[fk] = rest_hand(C, J, fk, t), "relax"
        pose["bend"] = {k: v for k, v in (pose.get("bend") or {}).items() if k not in (fk, ok)}
        fk, ok = ok, fk
    sh = J["sh"][fk]
    d = J["sh"][fk][0] - J["sh"][ok][0]
    gs = (1 if d > 0 else -1) if abs(d) > 1e-6 else (1 if sh[0] >= J["C"][0] else -1)
    U = C["upper"] + C["fore"]
    if tight and J.get("head") is not None:
        head = J["head"]
        rx, ry, r = C["head_rx"], C["head_ry"], C["hand_r"]
        tries = [(RAISE_CLEAR_OUT, RAISE_TIGHT_LEAN), ((RAISE_CLEAR_OUT + RAISE_CLEAR) / 2, RAISE_TIGHT_LEAN),
                 (RAISE_CLEAR, 0.0)] if _compat.modern() and HOLD_OFF.get(it) is not None else [(RAISE_CLEAR, 0.0)]
        for ti_, (clear_, lean0_) in enumerate(tries):
            # engine_rev 2: first off the side of the head and up over the ear, raised to hit (the chappal pressed
            # flat on the temple read as held to the ear at phone size), then, with no room for that, at the ear
            # as before
            hand = (head[0] + gs * rx * RAISE_TIGHT[0], head[1] + ry * RAISE_TIGHT[1])
            lean = lean0_
            if HOLD_OFF.get(it) is not None:
                # clear of the face: the item's inner edge at least clear_ head half-widths out (a realistic
                # figure's big hand and item would cover its small face)
                rb = raised_box(it, hand, r, gs, True, lean)
                inner = rb[0] - head[0] if gs > 0 else head[0] - rb[2]
                if inner < rx * clear_:
                    hand = (hand[0] + gs * (rx * clear_ - inner), hand[1])
                # inside a close-up's safe box with the face: the face and the raised item span at most RAISE_ROOM
                # face heights (more for a realistic figure: its close-up is looser, rig_record band_k_cu). A long
                # item (a ruler, a belan) is held lower, the fist down to the chin, then leans out over the shoulder
                ft = head[1] - ry * (1.0 + C["hair_top"])
                fb = head[1] + ry * (1.12 if C.get("beard") else 1.0)
                room = RAISE_ROOM / face_band_k(C) * (fb - ft)
                # ... and leaning out never widens it past the safe box's width at that face size (9:16, less the same
                # margin; a wide head may fill that width by itself: then no wider than upright)
                room_w = room * RAISE_SAFE_W
                pad = .03 * 2.24 * rx                   # framing CLOSE_HELD_PAD of the face width
                hand0 = hand
                fit_ = True
                for _ in range(40):
                    # the held box anchors() reports: the fist's box with the raised item (its shake margin)
                    rb = raised_box(it, hand, r, gs, True, lean)
                    top_, low_ = min(hand[1] - r * 2.8, rb[1] - r * .3) - pad, max(hand[1] + r * 1.4, rb[3]) + pad
                    over = (max(fb, low_) - min(ft, top_)) - room
                    wide = (max(head[0] + rx * 1.12, hand[0] + r * 1.2, rb[2]) + pad) - \
                        (min(head[0] - rx * 1.12, hand[0] - r * 1.2, rb[0]) - pad)
                    if lean == 0.0 and ti_ == len(tries) - 1:
                        room_w = max(room_w, wide)       # (at the ear, as before: never past the safe width)
                    if over <= 0 and wide <= room_w:
                        if ti_ == 0 and len(tries) > 1:
                            # raised to hit: up by the room left (over the ear, by the temple), at most
                            # RAISE_TIGHT_UP head ry
                            hand = (hand[0], hand[1] - min(-over, ry * RAISE_TIGHT_UP))
                        break
                    if wide > room_w:
                        over = 1e9                       # leaning out past the safe width: it cannot fit
                    slack = fb - low_
                    if top_ < ft and slack > .5:
                        hand = (hand[0], hand[1] + min(over, slack))
                    elif lean < RAISE_LEAN_MAX and over < 1e9:
                        lean = min(RAISE_LEAN_MAX, lean + .05)
                    else:
                        # too long for this body's close-up (a lathi; a realistic figure's ruler): it stays upright at
                        # the ear and the frame cuts its top (engine/schema.py warns: use a medium)
                        hand, lean = hand0, 0.0
                        fit_ = False
                        if ti_ == len(tries) - 1:
                            pose["raise_fit"] = False
                        break
                if fit_:
                    break
        if len(tries) > 1:
            pose["raise_clear"] = bool(fit_ and ti_ == 0)    # raised off the side of the head (raise_clear)
        hands[fk] = (hand[0], hand[1] - 3 * abs(math.sin(t * 8)))
        pose["raised_tight"] = True
        pose["raised_lean"] = lean
        # the elbow out at its side (the fist at the ear is about straight over the shoulder: "elbow down" has no
        # side there, and a mood's small lean swung the elbow from inside to outside through the camera)
        pose["bend"] = {k: v for k, v in (pose.get("bend") or {}).items() if k != fk}
        pose["elbow_at"] = dict(pose.get("elbow_at") or {},
                                **{fk: (sh[0] + gs * C["upper"], sh[1] + C["upper"] * .25)})
        pose["elbow_down"] = sorted(set(pose.get("elbow_down") or ()) - {fk})
        # ... and under the fist: the upper arm folds towards the camera (every body; a realistic figure's long arm
        # cannot fold flat there at all), the same place in every mood
        _fold_arm(C, J, pose, fk, hand, gs * C["upper"] * RAISE_FOLD)
    else:
        hands[fk] = (sh[0] + gs * U * RAISE_OUT, sh[1] - U * .5 - 5 * abs(math.sin(t * 8)))
        if J.get("head") is not None and HOLD_OFF.get(it) is not None:
            # a long item (a ruler, a lathi) is raised lower: its tip at most RAISE_TOP head heights over the
            # crown (a medium keeps the face and the raised item in its safe box), the fist no lower than the
            # shoulder
            crown = J["head"][1] - C["head_ry"] * 1.15
            top = raised_box(it, hands[fk], C["hand_r"], gs)[1]
            over = (crown - RAISE_TOP * 2.2 * C["head_ry"]) - top
            if over > 0:
                hands[fk] = (hands[fk][0], min(hands[fk][1] + over, sh[1] - U * .05))
    kinds[fk] = "grip"
    pose["held"][fk] = it
    pose["raised"] = {fk: gs}


PHONE_SLOT = ("texting", "hold", "hold-up")      # gestures made to hold an item in the near hand at the chest
STRIKE_GESTURE = "fist"     # with a `strike: true` item (chappal, ruler, belan...) the hand holding it makes the
                            # gesture: raised beside the head, the item pointing up, ready to hit
# how many hands each gesture uses (tests/test_items_registry.py checks it against gesture_targets on every body)
GESTURE_HANDS = {"none": 0, "point": 1, "point-up": 1, "wave": 1, "facepalm": 1, "fist": 1, "thumbs-up": 1,
                 "phone": 1, "chin": 1, "salute": 1, "scratch-head": 1, "hand-on-neck": 1, "hold-rail": 1,
                 "hand-on-hip": 1, "abhaya": 1, "explain": 1,
                 "hands-up": 2, "shrug": 2, "texting": 2, "namaste": 2, "pray": 2, "clap": 2, "snatch": 2,
                 "akimbo": 2, "cower": 2, "belly": 2, "arms-crossed": 2, "open-arms": 2, "hold": 2, "hands-low": 2,
                 "gyan": 2, "dhyana": 2, "scroll-read": 2}
for _g in sorted(_clips.data_gestures()):          # Stage 0b data gestures: hands from their data
    GESTURE_HANDS.setdefault(_g, len(_clips.get(_g)["hands"]))
# two-hand gestures that leave no hand for a held item: it is not drawn while they play (texting / hold show it)
HIDE_HELD = sorted(g for g, n in GESTURE_HANDS.items() if n == 2 and g not in PHONE_SLOT)


def held_hidden(gesture, held):
    """What a gesture does NOT show of the held items (engine/schema.py and the pack importer warn with it;
    held_hand_plan draws it). held: a single id or {R|L: id}. -> a warning sentence, or "" when every item shows."""
    sides = {k: str(v) for k, v in held.items() if v} if isinstance(held, dict) else ({"R": str(held)} if held else {})
    vals = list(sides.values())
    q = lambda xs: " and ".join(f"'{x}'" for x in xs)
    two = [v for v in vals if _items.is_two_hand(v)]
    if two and len(vals) == 2:
        return (f"'{two[0]}' is carried in both hands, so {q([v for v in vals if v != two[0]])} is not drawn "
                f"(give the other item to another character, or hold one item)")
    if not vals or two or gesture in (None, "none", "", "auto"):
        return ""                            # a two-hand carry (held: broom) replaces the gesture
    side_ = [v for v in vals if _items.carry_side(v)]
    if gesture in PHONE_SLOT and side_ and len(side_) == len(vals):
        return (f"{q(side_)} {'is' if len(side_) < 2 else 'are'} carried at the side (the arm down, an open "
                f"umbrella's shaft beside the face), so gesture '{gesture}' is not used (use `gesture: none`)")
    if gesture in PHONE_SLOT:
        if len(vals) - len(side_) < 2:
            return ""                        # a side-carried item stays down in the other hand
        return (f"gesture '{gesture}' holds ONE item at the chest, so only "
                + ("'phone'" if gesture == "texting" and "phone" in vals else "one of " + q(vals))
                + " is drawn while it plays")
    if gesture in HIDE_HELD:
        return (f"gesture '{gesture}' uses both hands, so the held {q(vals)} {'is' if len(vals) < 2 else 'are'} "
                f"not drawn while it plays (use a one-hand gesture or `gesture: none`)")
    if gesture == STRIKE_GESTURE and any(_items.strikes(v) for v in vals):
        return ""                            # the hand holding the chappal / ruler raises it (the other item stays)
    if GESTURE_HANDS.get(gesture) == 1 and len(vals) == 2 and not (gesture == "phone" and "phone" in vals):
        return (f"both hands hold an item and gesture '{gesture}' needs a free hand, so the item in the hand that "
                f"makes it (the screen side set by `gesture_side`) is not drawn while it plays (hold one item, or use "
                f"`gesture: none`)")
    return ""


def held_hand_plan(C, J0, pose, gesture, side, t, hs):
    """One item per hand (cast `held: {right: cup, left: phone}`) with a gesture -> (side, items shown {R|L: id}).

    The same rules as a single `held: x`, which always puts the item in the hand the gesture leaves free:
    - a one-hand gesture (facepalm, chin, point, phone, salute...) is made by an EMPTY hand: if the hand it would
      use holds an item and the other hand is empty, the gesture switches to the other hand (side flips);
    - the `phone` gesture is made by the hand holding a phone (it goes to the ear);
    - with both hands full, the gesture hand's item is not drawn while the gesture plays (a gesture never carries
      an item onto the face);
    - a two-hand gesture (HIDE_HELD: namaste, clap, pray, arms-crossed...) hides both items, as it hides a single
      held item; texting / hold / hold-up show ONE item in the near hand (a phone first for texting).
    engine/schema.py warns about every item hidden this way (held_hidden)."""
    if gesture in (None, "none", "", "auto"):
        return side, dict(hs)
    other = {"R": "L", "L": "R"}
    flip = "left" if side != "left" else "right"

    def dry(sd):
        _h, k_, own = gesture_targets(C, J0, dict(pose), gesture, sd, t)
        return [s_ for s_ in "RL" if k_.get(s_, "relax") != "relax"], own

    busy, own = dry(side)
    if not busy:
        return side, dict(hs)
    if gesture in PHONE_SLOT:
        nk = next((s_ for s_, v in own.items() if v == "phone"), busy[0])
        pick = [s_ for s_ in (nk, other[nk]) if s_ in hs and not _items.carry_side(hs[s_])]
        if gesture == "texting":
            pick.sort(key=lambda s_: hs[s_] != "phone")
        out = {nk: hs[pick[0]]} if pick else {}
        side_ = [v for v in hs.values() if _items.carry_side(v)]
        if out and side_:
            out[other[nk]] = side_[0]        # an open umbrella stays in the other hand, the arm down (_make_pose)
        return side, out
    if len(busy) == 2:
        return side, {}                                           # a two-hand gesture: both hands are busy

    strike = gesture == STRIKE_GESTURE and any(_items.strikes(v) for v in hs.values())

    def cost(b, own_):
        g = b[0]
        if strike:                                                # the hand holding the chappal raises it
            return 0 if g in hs and _items.strikes(hs[g]) else 2
        c_ = 0 if g not in hs else (0 if own_.get(g) == "phone-ear" and hs[g] == "phone" else 2)
        if own_.get(g) == "phone-ear" and g not in hs and "phone" in hs.values():
            c_ += 1                                               # the phone gesture: use the user's phone
        return c_

    c0 = cost(busy, own)
    if c0:
        busy2, own2 = dry(flip)
        if len(busy2) == 1 and cost(busy2, own2) < c0:
            side, busy, own = flip, busy2, own2
    g = busy[0]
    out = dict(hs)
    if g in out:
        if own.get(g) == "phone-ear" and out[g] == "phone":
            out[g] = "phone-ear"                                  # the phone goes to the ear
        elif strike and _items.strikes(out[g]):
            pass                                                  # raised to hit (_make_pose, raise_strike)
        else:
            del out[g]                                            # both hands full: this item waits
    return side, out


def stance_feet(C, f, stance=1.0, crouch=0.0, x=0.0, ground=0.0):
    """Ankle targets of the standing stance (rig units): {R: (x, y), L: (x, y)}. The right foot is the screen-left
    one. f: body facing; crouch widens the stance (knees out)."""
    ct = math.cos(max(-1.0, min(1.0, f)) * 1.3)
    stw = (C["hipw"] * .62 + 6) * stance * (1 + .35 * max(0.0, min(1.0, float(crouch))))
    if C["bottom"] == "saree" or C["top"] == "saree":
        stw *= .7
    ay = ground - C["ankle_h"]
    return {"R": (x - stw * max(.35, ct) - 4 * (1 - ct), ay), "L": (x + stw * max(.35, ct) + 4 * (1 - ct), ay)}


HOLD_UP = .1                  # G14: "hold-up" grip height below the chest point (torso lengths; "hold": .32)
FREE_CARRY = (.3, .55)        # an item in the hand a one-hand gesture leaves free: share of the way from the rest
                              # hand to the chest point, height below the chest point (torso lengths)
FREE_CARRY_UP = .3            # the same in a medium shot (engine/stage2.py carry_up, as "hold-up" for `hold`): at
                              # the chest, so the held object (key action) stays above the lower UI band
HOLD_SHOW = (.12, .38, 1.45, (.9, 1.15))  # a close-up's held item: the elbow out from the shoulder (upper-arm
                              # lengths), the forearm's fold in from upright (radians); a hand more than this far under
                              # the head's centre (head ry; a realistic figure) goes to the jaw instead (head rx, ry)
HOLD_SHOW_FIT = 1.27          # engine_rev 2: ... the fist's key bottom at most this many face heights under the face
#                               top (the safe box is 1.31 face heights at the close-up band's lower edge)
HOLD_SHOW_R = (.62, .45, .12) # ... a realistic figure's: the item's inner edge this many head rx out from the head's
                              # centre (past the mouth corner), its top this many head ry under it (the mouth); the
                              # elbow out from the shoulder (upper-arm lengths; _fold_arm)
RAISE_FOLD = .45              # a realistic figure's close-up raise: the elbow out from the shoulder (upper-arm lengths)
RAISE_TIGHT = (.86, .15)      # a close-up's raised strike item: the fist at the ear (head rx out, head ry down)
RAISE_TIGHT_LEAN = .0         # engine_rev 2: ... first try: leaning this far (radians; a close-up's safe width has no
#                               room to lean a raised item out beside a cartoon head: upright)
RAISE_CLEAR_OUT = .9          # ... its inner edge this many head rx out from the head's centre (off the temple)
RAISE_TIGHT_UP = .3           # ... and up by the room left, at most this many head ry (over the ear)
RAISE_NEAR = .2               # ... a turned body's near hand raises it (depth difference of the shoulders)
RAISE_CLEAR = .6              # ... its inner edge at least this many head rx out from the head's centre
RAISE_ROOM = 1.24             # ... the face and the raised item's held box span at most this many face heights (a
                              # cartoon body; / rig.face_band_k): the close-up's safe box height at its band minimum
                              # (1.32), less margins for the body's sway
RAISE_SAFE_W = (885 / 1080) * (1080 / 1920) / (979 / 1920)   # the safe box's width over its height (a 9:16 frame)
RAISE_LEAN_MAX = .35          # ... a long item leans out at most this far (radians) to fit that span
RAISE_OUT = .24               # a raised fist out from its shoulder (arm lengths; a medium or wider)
RAISE_TOP = .08               # a raised item's tip at most this many head heights over the crown (a medium)
RAISE_LEAN = (.38, .0, 2.3)   # how far a raised item leans out from upright (radians): a medium | a close-up; a
                              # longer item than this half-length (drawing units: the chappal's) leans less
LIFT_HAND = (.14, .3, 1.2)     # a lifted side carry (items `lift:`, the open umbrella): the hand out from the shoulder
                              # and down from it (arm lengths): at the chest, the elbow bent; and at least this
                              # many head half-widths (+ .7 hand radius) out from the head's centre
HOLD_UP_CHIN = .15            # a realistic figure's "hold-up" item's top at least this many head ry under the chin
CARRY_CHIN = .2               # engine_rev 2: a medium's lifted two-hand carry stops this many head ry lower still (a
#                               laptop's lid at a low angle touched the chin)
CARRY_BOB = (.035, 1.6)       # a two-hand item's carry bob: torso lengths, period (s; the gesture clock)
MOUTH_LIP = .12               # the lower lip this many head ry under the mouth centre (rig_record, contact_gate)
HOLD_UP_MOUTH = .22           # a cartoon body's "hold-up" item's top at least this many head ry under its mouth centre
HOLD_UP_LOW = .6              # ... its grip lowered at most this many torso lengths under the chest point
HOLD_UP_MAX = 1.2            # G14: only items reaching at most this far above the grip (HOLD_OFF, hand radii) rise
SWING_RAD = .42               # walk: the largest arm swing about the shoulder (radians)


def _swing_arms(C, J, hands, kinds, held, swing):
    """Walk arm swing: each relaxed, empty hand turns about its shoulder, forward (the facing direction) or back,
    opposite to its leg. swing > 0 sends the right arm forward and the left arm back. The elbow bends a little
    as the arm comes forward (a hanging arm swings, it does not stay rigid)."""
    for s_, sg in (("R", 1.0), ("L", -1.0)):
        if kinds.get(s_, "relax") != "relax" or s_ in held:
            continue
        sh = J["sh"][s_]
        h = hands[s_]
        vx, vy = h[0] - sh[0], h[1] - sh[1]
        ln = math.hypot(vx, vy) or 1.0
        a = sg * swing * SWING_RAD * J["dirx"]
        ang = math.atan2(vx, vy) + a
        ln *= 1 - .05 * max(0.0, sg * swing)
        hands[s_] = (sh[0] + ln * math.sin(ang), sh[1] + ln * math.cos(ang))


def _sit_hands(C, J, hands, kinds, held, w):
    """Seated: each relaxed, empty hand rests on its thigh (weight w: 0 standing .. 1 seated)."""
    for s_ in "RL":
        if kinds.get(s_, "relax") != "relax" or s_ in held:
            continue
        hp, kn = J["hip"][s_], J["knee"][s_]
        rest = lerp(hp, kn, .62)
        rest = (rest[0], rest[1] - C["thigh_w"] * .55)
        h = hands[s_]
        hands[s_] = (h[0] + (rest[0] - h[0]) * w, h[1] + (rest[1] - h[1]) * w)


NO_CLEAR = {"snatch"}          # gestures that mean to touch the other character
HAND_EXT = {"point": 2.4}      # how far the drawn hand reaches past its centre, in hand radii (fingers / finger)
CLEAR_MIN = .38                # a cleared hand stays at least this share of the arm out from its shoulder
HELD_BAND = .25                # S10: share of that reach over which a hand moving out fades into being cleared
PASS_BAND = 1.5                # S10: hand radii inside the shoulder over which an entering line fades to "passed"


def _clear_hands(C, J, hands, kinds, held, clear, t=0.0):
    """Pull each held-out gesture hand back (same height) so its fingertips stop at the clearance line on its
    side; the arm IK then bends the elbow. Relaxed or holding hands are left alone. Each side may list several
    lines, nearest first; a line inside the shoulder (a neighbour overlapping this character, staged in front of
    or behind it) is passed (draw order decides) and the next one is used.
    A point keeps its forearm level, the elbow bending down. A line too close for the shortest arm that still
    reads (a forearm for a point, CLEAR_MIN of the arm otherwise) folds the arm down towards the relaxed hang as
    the line comes closer (continuous: a partner stepping in lowers the arm smoothly), so a spread or pointing hand
    never lands on someone standing at touching distance (G6 check: Sir's open arm on Bunty's belly, Dadi's on
    Chintu's cheek).
    S10: both switches are continuous, so arms that move (acting blends of neighbours in a row) never flicker: a
    hand moving out fades into being cleared over HELD_BAND of the shortest reach, and a line entering the shoulder
    fades from "fold at the shoulder" to "passed" over PASS_BAND hand radii.
    -> the sides whose elbow must bend down (a cleared point)."""
    down = set()
    U = C["upper"] + C["fore"]
    r = C["hand_r"]
    up, fo = C["upper"], C["fore"]
    for s_, h in list(hands.items()):
        kind = kinds.get(s_, "relax")
        if kind in ("relax", "grip") or s_ in held:
            continue
        sh = J["sh"][s_]
        sg = 1.0 if h[0] >= sh[0] else -1.0
        lims = clear.get(1 if sg > 0 else -1)
        if lims is None:
            continue
        if not isinstance(lims, (list, tuple)):
            lims = [lims]
        ext = r * HAND_EXT.get(kind, 1.3)
        point = kind == "point"
        reach_min = fo * .96 if point else U * CLEAR_MIN               # the shortest arm that still reads
        if not point and sg * (h[0] - sh[0]) <= reach_min * (1 - HELD_BAND):
            continue                                   # a hand kept by the body (at the head, the chest): not held out
        # a hand moving out (an acting blend) becomes "held out" over a band below reach_min
        qh = 1.0 if point else max(0.0, min(1.0, (sg * (h[0] - sh[0]) - reach_min * (1 - HELD_BAND)) /
                                            (reach_min * HELD_BAND)))
        qh = qh * qh * (3 - 2 * qh)
        band = PASS_BAND * r
        # only a line inside the shoulder is passed: that neighbour overlaps this character (staged in front or
        # behind); anyone else is cleared, however close. A line just entering the shoulder blends the two
        lim = next((float(v) for v in lims if sg * (float(v) - sh[0]) >= 0), None)
        ent = next((float(v) for v in lims if -band < sg * (float(v) - sh[0]) < 0), None)
        res = _clear_one(C, J, s_, h, kind, sg, lim, ext, point, reach_min, t)
        if ent is not None:
            q2 = 1.0 - (sg * (sh[0] - ent)) / band
            q2 = q2 * q2 * (3 - 2 * q2)
            at = _clear_one(C, J, s_, h, kind, sg, sh[0], ext, point, reach_min, t)
            res = (res[0] + (at[0] - res[0]) * q2, res[1] + (at[1] - res[1]) * q2,
                   at[2] if q2 > .5 else res[2], at[3] if q2 > .5 else res[3])
        hc, wv, dn = res[:2], res[2], res[3]
        hands[s_] = (h[0] + (hc[0] - h[0]) * qh, h[1] + (hc[1] - h[1]) * qh)
        if dn:
            down.add(s_)
        if point:
            if wv > .5:
                kinds[s_] = "point-up"
        elif wv * qh > .5:
            kinds[s_] = "relax"
    return down


def _clear_one(C, J, s_, h, kind, sg, lim, ext, point, reach_min, t):
    """One hand against one clearance line (None: no line) -> (x, y, fold weight, elbow down)."""
    sh = J["sh"][s_]
    up, fo = C["upper"], C["fore"]
    if lim is None or sg * (h[0] + sg * ext - lim) <= 0:
        return (h[0], h[1], 0.0, False)
    dx_c = sg * (lim - sh[0]) - ext               # the hand centre with the fingertips on the line
    if dx_c >= reach_min:
        if not point:
            return (sh[0] + sg * dx_c, h[1], 0.0, False)
        # a pointing hand keeps its forearm level (the finger still points AT them, not up): the upper arm
        # drops and the elbow bends down, the forearm stays horizontal: dx = upper cos(a) + fore, the hand
        # upper sin(a) below the shoulder (as low as the elbow hanging straight down when they stand close)
        dx = min(dx_c, sg * (h[0] - sh[0]))
        ca = max(0.0, min(1.0, (dx - fo) / up))
        hy = max(h[1], sh[1] + up * math.sqrt(1 - ca * ca) * .97)
        return (sh[0] + sg * dx, hy, 0.0, True)
    # too close for the shortest arm that reads: the arm folds in as the line comes closer (continuous), the
    # fingertips still short of the line. A spread hand drops towards the relaxed hang; a point turns into
    # the raised finger at the chest (a scolding "tu!" at someone standing right there)
    if point:
        h = (h[0], max(h[1], sh[1] + up * .97))          # from the level-forearm point with the elbow hanging
        rest = (sh[0] + sg * fo * .3, sh[1] + up * .5)
    else:
        rest = rest_hand(C, J, s_, t)
    dx_r = sg * (rest[0] - sh[0])
    wv = max(0.0, min(1.0, (reach_min - dx_c) / max(1e-6, reach_min - dx_r)))
    wv = wv * wv * (3 - 2 * wv)
    dx = dx_c + (dx_r - dx_c) * wv if dx_c > dx_r else dx_r
    return (sh[0] + sg * dx, h[1] + (rest[1] - h[1]) * wv, wv, point)


ELBOW_W = .6                   # half the drawn upper arm (sleeve included), share of upper_w
ELBOW_BAND = .75               # hand radii of crossing over which an elbow swings from free to tucked


def _clear_elbows(C, J, pose, skip, clear):
    """Elbow clearance (G6): no free arm's elbow (a hand held at the chest, a supporting hand, a relaxed or a
    gesturing arm) crosses the clearance line on its side, so an elbow never pokes into the face or the chest of
    someone standing at touching distance (a kid's face is at a grown-up's elbow height). An elbow that would
    cross swings down round its shoulder until its outer edge is on the line (below the shoulder: the elbow tucks
    in to the side), and the forearm points from there at the hand's place (the hand as close to it as the forearm
    lets it be). Closed form, continuous in the line's place: a partner stepping closer tucks the elbow in a
    pixel at a time. A line inside the shoulder (someone overlapping, staged in front or behind) is passed.
    Sets pose["elbow_at"] (solve() takes the bend nearest it) and moves pose["hands"]."""
    up, fo = C["upper"], C["fore"]
    w = C["upper_w"] * ELBOW_W
    hint = {}
    for s_ in "RL":
        if s_ in skip:
            continue
        sh = J["sh"][s_]
        H = pose["hands"][s_]
        el, _, _ = arm_ik(C, J, pose, s_, H)
        sg = 1.0 if el[0] >= sh[0] else -1.0
        lims = clear.get(1 if sg > 0 else -1)
        if lims is None:
            continue
        if not isinstance(lims, (list, tuple)):
            lims = [lims]
        lim = next((float(v) for v in lims if sg * (float(v) - sh[0]) >= 0), None)
        over = sg * (el[0] - lim) + w if lim is not None else 0.0
        if over <= 0:
            continue
        dx = max(0.0, min(up, sg * (lim - sh[0]) - w))
        # the elbow tucks down to the side; a hand raised well above the shoulder (at the head: a scratch, a
        # salute) keeps its elbow up, raised close in front of the face instead
        # (a smooth band, so a hand moving past that height never flips the elbow from one frame to the next)
        ey = max(-1.0, min(1.0, (H[1] - (sh[1] - up * .25)) / (up * .2)))
        E = (sh[0] + sg * dx, sh[1] + ey * math.sqrt(max(0.0, up * up - dx * dx)))
        # the first ELBOW_BAND of crossing blends from the free elbow to the tucked one (an elbow held out at
        # shoulder height swings down over a few frames, not in one), then back onto the upper arm's circle
        b_ = max(0.0, min(1.0, over / (C["hand_r"] * ELBOW_BAND)))
        b_ = b_ * b_ * (3 - 2 * b_)
        if b_ < 1.0:
            ex, ey = el[0] + (E[0] - el[0]) * b_, el[1] + (E[1] - el[1]) * b_
            d_ = math.hypot(ex - sh[0], ey - sh[1]) or 1.0
            E = (sh[0] + (ex - sh[0]) * up / d_, sh[1] + (ey - sh[1]) * up / d_)
        vx, vy = H[0] - E[0], H[1] - E[1]
        ln = math.hypot(vx, vy)
        if ln < 1e-6:
            vx, vy, ln = 0.0, 1.0, 1.0
        pose["hands"][s_] = (E[0] + vx * fo / ln, E[1] + vy * fo / ln)
        hint[s_] = E
    if hint:
        pose["elbow_at"] = hint
        # a cleared elbow is placed exactly: the hint wins over the gesture's bend side
        pose["bend"] = {k: v for k, v in (pose.get("bend") or {}).items() if k not in hint}


def auto_blink(C, t):
    """Blink every 2-4 s (seeded per character), 4 frames at 30 fps: half, closed, closed, half."""
    rng = random.Random(C["seed"])
    b = rng.uniform(.4, 1.8)
    while b < t - .2:
        b += rng.uniform(2.0, 3.8)
    d = (t - b) * 30
    if 0 <= d < 4:
        return (.5, 1.0, 1.0, .5)[int(d)]
    return 0.0


def rest_hand(C, J, s_, t):
    """Where a relaxed arm's hand hangs (by the hip, a small sway): rig point."""
    sh = J["sh"][s_]
    out = -1 if sh[0] <= J["P"][0] else 1
    sw = 3.5 * math.sin(t * 1.7 + (s_ == "L") * 1.3)
    return (sh[0] + out * (C["sw"] * .1 + 10) + sw + J["dirx"] * 6 * abs(J["st"]),
            sh[1] + (C["upper"] + C["fore"]) * .975)


GRIP_REACH = .96           # a grip point within this share of the arm (shoulder to hand centre) is in reach
GRIP_PREF = {"strap": 0.0, "bar": .18, "pole": .3}    # extra cost (x arm length): a strap ring is the natural grip
STRAP_PULL = .5           # a hand may pull a hanging strap this far (radians) from its sway towards itself
STRAP_GAP = 2.6           # an own strap (nothing in reach) hangs at least this many hand radii from the set's straps


def _seg_point(f, q):
    """Nearest point to q on a grip segment (bar / pole)."""
    x0, y0, x1, y1 = f[1:5]
    vx, vy = x1 - x0, y1 - y0
    L2 = vx * vx + vy * vy
    u = 0.0 if L2 < 1e-9 else max(0.0, min(1.0, ((q[0] - x0) * vx + (q[1] - y0) * vy) / L2))
    return (x0 + vx * u, y0 + vy * u)


def _strap_ring(f, q):
    """(ring centre, angle) of a hanging strap ("strap", px, py, L, a0, id, ...) pulled towards q, at most
    STRAP_PULL from its sway angle a0 (angle 0 = hanging straight down; positive swings the ring to -x)."""
    px, py, L, a0 = f[1], f[2], f[3], f[4]
    aq = math.atan2(-(q[0] - px), max(1e-6, q[1] - py))
    a = max(a0 - STRAP_PULL, min(a0 + STRAP_PULL, aq))
    return (px - L * math.sin(a), py + L * math.cos(a)), a


def hold_rail_grip(C, J, grips, gk, ok, gs, t):
    """G9 hold-rail: -> (arm side, hand centre (rig units), own strap or None, grabbed strap or None).
    grips = {"feats": [...], "top": y, "strap_col": hex} in this character's rig units (engine/framing.grip_points
    converts the location's fixtures), or None (no camera / location: the plain raised fist).

    Every feature is tried with both arms: a hanging strap's ring, pulled at most STRAP_PULL towards the arm's
    natural overhead reach; the point of a rail or pole nearest that reach. In reach (<= GRIP_REACH of the arm
    from the shoulder, not below the chest, not on the head or hair) the cheapest wins: the distance from the
    natural reach plus GRIP_PREF (straps first) plus the pull. The grabbed strap -> (id, angle): the set draws it
    pulled to the fist. With nothing in reach the gesture arm keeps its natural place and holds an own, longer
    strap hanging from the rail straight above (or from above the frame): it replaces the set's strap nearest the
    hand (grabbed -> (id, None): the set leaves that one out), so no strap is doubled and no fist floats."""
    U = C["upper"] + C["fore"]
    sw_ = 2 * math.sin(t * 1.7)

    def natural(k):
        sh = J["sh"][k]
        sg = 1 if J["sh"][k][0] >= J["sh"]["L" if k == "R" else "R"][0] else -1
        return (sh[0] + sg * U * .12 + sw_, sh[1] - U * .95)
    feats = (grips or {}).get("feats") or []
    hr = C["hand_r"]
    hx_, hy_ = J["head"]
    hrx = C["head_rx"] * 1.1 + hr
    hry = C["head_ry"] * (1.0 + C.get("hair_top", .2)) + hr * .5

    def on_head(pt):
        # a fist there would sit on the head or the hair (reads as scratching it, not holding a strap)
        return ((pt[0] - hx_) / hrx) ** 2 + ((pt[1] - hy_) / hry) ** 2 < 1.0
    best = None
    for k in (gk, ok):
        sh = J["sh"][k]
        q = natural(k)
        for f in feats:
            grab, pull = None, 0.0
            if f[0] == "strap":
                pt, a = _strap_ring(f, q)
                grab, pull = (f[5], a - (f[6] if len(f) > 6 else 0.0)), abs(a - f[4])
            else:
                pt = _seg_point(f, q)
            dl = math.hypot(pt[0] - sh[0], pt[1] - sh[1])
            if dl > U * GRIP_REACH or pt[1] > sh[1] + C["upper"] * .1 or on_head(pt):
                continue
            cost = (math.hypot(pt[0] - q[0], pt[1] - q[1]) + U * GRIP_PREF.get(f[0], .5) + U * .4 * pull
                    + (0.0 if k == gk else U * .05))
            if best is None or cost < best[0]:
                best = (cost, k, pt, grab)
    if best is not None:
        return best[1], best[2], None, best[3]
    pt = natural(gk)
    if grips is None:
        return gk, pt, None, None
    # nothing in reach: an own strap at the fist, replacing the set's strap nearest it (if one hangs near)
    straps = [f for f in feats if f[0] == "strap"]
    grab = None
    near = min(straps, key=lambda f: abs(f[1] - pt[0])) if straps else None
    if near is not None and abs(near[1] - pt[0]) <= U * .8:
        grab = (near[5], None)
        straps = [f for f in straps if f is not near]
    if straps:
        # keep clear of the other set straps hanging next to it (two straps side by side read as one doubled)
        rx_ = min((f[1] for f in straps), key=lambda x: abs(x - pt[0]))
        gap = hr * STRAP_GAP
        if abs(pt[0] - rx_) < gap:
            pt = (rx_ + (1.0 if pt[0] >= rx_ else -1.0) * gap, pt[1])
    top = None
    for f in feats:
        if f[0] == "bar" and min(f[1], f[3]) <= pt[0] <= max(f[1], f[3]):
            y = _seg_point(f, (pt[0], pt[1] - U))[1]
            if y < pt[1] and (top is None or y > top):
                top = y
    if top is None:
        top = grips.get("top")
    if top is None or top >= pt[1]:
        return gk, pt, None, None
    return gk, pt, {"top": float(top), "col": grips.get("strap_col") or "f2f2ee"}, grab


def gesture_targets(C, J, pose, gesture, side, t):
    """-> (hands {R: (x, y), L: (x, y)}, hand kinds, held items) for a gesture. side: 'right'/'left' = which
    screen side's arm makes a one-handed gesture."""
    U = C["upper"] + C["fore"]
    shR, shL = J["sh"]["R"], J["sh"]["L"]
    dirx = J["dirx"]
    head = J["head"]
    rx, ry = C["head_rx"], C["head_ry"]
    s = math.sin
    # rest: hands hang by the hips with a small sway
    rest = {k: rest_hand(C, J, k, t) for k in "RL"}
    hands = dict(rest)
    kinds = {"R": "relax", "L": "relax"}
    held = {}
    # the gesture arm: screen side
    gk = "L" if shL[0] >= shR[0] else "R"
    if side == "left":
        gk = "R" if gk == "L" else "L"
    ok = "R" if gk == "L" else "L"
    gs = 1 if J["sh"][gk][0] >= J["sh"][ok][0] else -1          # +1: the gesture arm is the screen-right one
    sh = J["sh"][gk]
    chest = J["C"]
    if gesture in (None, "none", ""):
        pass
    elif gesture in _clips.data_gestures():
        # Stage 0b: a gesture from data (engine/library/clips: clap, wave, scratch-head, fist and the new ones)
        _clips.gesture_into(C, J, pose, gesture, gk, ok, gs, t, hands, kinds, held)
    elif gesture == "point":
        hands[gk] = (sh[0] + gs * U * .93, sh[1] + U * .12 + 4 * s(t * 9))
        kinds[gk] = "point"
    elif gesture == "point-up":
        if C.get("detail") == "high":
            # G15: the raised index finger beside the face. The upper arm points forwards at the camera (drawn
            # foreshortened, pose arm_fs_u), the elbow in front of the chest under the hand and the forearm upright:
            # a compact gesture that stays inside the body's width (a medium keeps it in the frame), never an arm
            # flung out to the side
            hands[gk] = (sh[0] - gs * rx * .25 + dirx * rx * .3 * abs(J["st"]), sh[1] - C["fore"] * .62 + 2 * s(t * 2))
            pose["arm_fs_u"] = dict(pose.get("arm_fs_u") or {}, **{gk: HD_POINT_UP_FS})
            pose["elbow_at"] = dict(pose.get("elbow_at") or {}, **{gk: (sh[0] - gs * rx * .2, sh[1] + C["upper"])})
        else:
            hands[gk] = (sh[0] + gs * U * .32, sh[1] - U * .78)
        kinds[gk] = "point-up"
    elif gesture == "hold-rail":
        # G9: a commuter holding the overhead rail / strap: the arm up, the hand gripping. With the location's
        # fixtures (pose["grips"], rig units, engine/framing) the fist closes on the nearest strap ring it can reach
        # (else on the rail, else on a pole) and follows its sway; with nothing in reach the hand holds a strap of
        # its own hanging from the rail (or from above the frame), so a gripping hand never floats in the air
        k_, pt, strap, grab = hold_rail_grip(C, J, pose.get("grips"), gk, ok, gs, t)
        hands[k_] = pt
        kinds[k_] = "grip"
        pose["grip_at"] = {k_: pt}
        if grab is not None:
            pose["grip_strap"] = grab
            if grab[1] is not None:
                # a set strap: its ring (drawn by the set, behind) shows round the fist, between palm and fingers
                strap = {"top": None, "col": (pose.get("grips") or {}).get("strap_col") or "f2f2ee"}
        if strap is not None:
            held[k_] = "strap"
            pose["strap"] = strap
    elif gesture == "hands-up":
        for k, sgn in ((gk, gs), (ok, -gs)):
            hands[k] = (J["sh"][k][0] + sgn * U * .42, J["sh"][k][1] - U * .7 + 5 * s(t * 13 + (k == gk)))
            kinds[k] = "open-up"
    elif gesture == "facepalm":
        hands[gk] = (head[0] + gs * rx * .05, head[1] + ry * .05)
        kinds[gk] = "palm-face"
    elif gesture == "shrug":
        for k, sgn in ((gk, gs), (ok, -gs)):
            hands[k] = (J["sh"][k][0] + sgn * U * .7, J["sh"][k][1] + U * .3)
            kinds[k] = "open-up"
    elif gesture == "thumbs-up":
        hands[gk] = (sh[0] + gs * U * .5, sh[1] + U * .3)
        kinds[gk] = "thumb"
    elif gesture == "phone":
        hands[gk] = (head[0] + gs * rx * 1.05, head[1] + ry * .2)
        kinds[gk] = "grip"
        held[gk] = "phone-ear"
    elif gesture in ("texting", "hold", "hold-up"):
        # the item sits in the NEAR hand (drawn over the body), the far hand supports it from behind. "hold-up"
        # (G14, set by engine/stage2.py for a held item in a medium shot): the same grip raised to the upper chest,
        # so the object (key action) shows inside the platform safe box above the frame's lower UI band
        nk = "R" if J["depth"]["R"] <= J["depth"]["L"] else "L"
        fk = "L" if nk == "R" else "R"
        ns = 1 if J["sh"][nk][0] >= J["sh"][fk][0] else -1
        cy = chest[1] + C["torso"] * (HOLD_UP if gesture == "hold-up" else .32)
        hands[nk] = (chest[0] + ns * 16 + dirx * 26 * abs(J["st"]), cy)
        hands[fk] = (chest[0] - ns * 22 + dirx * 26 * abs(J["st"]), cy + 6)
        kinds[nk], kinds[fk] = "grip", "grip"
        held[nk] = "phone"
    elif gesture in ("namaste", "pray"):
        cy = chest[1] + C["torso"] * .22
        hands[gk] = (chest[0] + gs * 4 + dirx * 20 * abs(J["st"]), cy)
        hands[ok] = (chest[0] - gs * 4 + dirx * 20 * abs(J["st"]), cy)
        kinds[gk], kinds[ok] = "palm", "palm"
    elif gesture == "snatch":
        for k, sgn in ((gk, gs), (ok, -gs)):
            hands[k] = (J["sh"][k][0] + dirx * U * .55 + sgn * 10, J["sh"][k][1] + U * .25)
            kinds[k] = "open"
    elif gesture == "chin":
        hands[gk] = (head[0] + gs * rx * .2, head[1] + ry * 1.02)
        kinds[gk] = "fist"
    elif gesture == "akimbo":
        for k, sgn in ((gk, gs), (ok, -gs)):
            hands[k] = (J["P"][0] + sgn * (C["hipw"] + 14), J["P"][1] - C["torso"] * .12)
            kinds[k] = "fist"
    elif gesture == "salute":
        hands[gk] = (head[0] + gs * rx * .55, head[1] - ry * .55)
        kinds[gk] = "open-flat"
    elif gesture == "cower":
        cy = chest[1] + C["torso"] * .12
        for k, sgn in ((gk, gs), (ok, -gs)):
            hands[k] = (chest[0] + sgn * 26 + 3 * s(t * 40), cy + 3 * s(t * 37 + (k == gk)))
            kinds[k] = "fist"
    elif gesture == "belly":
        cy = J["P"][1] - C["torso"] * .3
        for k, sgn in ((gk, gs), (ok, -gs)):
            hands[k] = (chest[0] + sgn * (C["sw"] * .55), cy)
            kinds[k] = "open"
    elif gesture == "arms-crossed":
        cy = chest[1] + C["torso"] * .33
        hands[gk] = (chest[0] - gs * C["sw"] * .62, cy)
        hands[ok] = (chest[0] + gs * C["sw"] * .62, cy + 8)
        kinds[gk], kinds[ok] = "fist", "fist"
    elif gesture == "hand-on-neck":
        hands[gk] = (head[0] + gs * rx * .25 - dirx * rx * .3, head[1] + ry * 1.15)
        kinds[gk] = "open-flat"
    elif gesture == "hands-low":
        # S10 sad: the arms hang in front, the hands held together low at the belt (a dejected, closed body)
        cy = J["P"][1] + C["torso"] * .06
        hands[gk] = (J["P"][0] + gs * C["hand_r"] * .7, cy)
        hands[ok] = (J["P"][0] - gs * C["hand_r"] * .7, cy + C["hand_r"] * .35)
        kinds[gk], kinds[ok] = "fist", "fist"
    elif gesture == "open-arms":
        for k, sgn in ((gk, gs), (ok, -gs)):
            hands[k] = (J["sh"][k][0] + sgn * U * .6, J["sh"][k][1] + U * .45 + 4 * s(t * 5))
            kinds[k] = "open-up"
    elif gesture == "hand-on-hip":
        # G15 (reference pose): one hand on the hip, elbow out; the other arm relaxed
        hands[gk] = (J["P"][0] + gs * (C["hipw"] * (.6 + .5 * abs(J["ct"])) + C["hand_r"] * .6),
                     J["P"][1] - C["torso"] * .1)
        kinds[gk] = "hip"
    elif gesture == "abhaya":
        # G15 blessing / teaching: the palm raised at shoulder height, facing out, fingers up
        hands[gk] = (sh[0] + gs * U * .2 + dirx * U * .22 * abs(J["st"]), sh[1] + U * .06 + 2 * s(t * 2))
        kinds[gk] = "abhaya"
    elif gesture == "explain":
        # G15 teaching: the NEAR hand open in front of the chest, palm up, a slow beat. In a turned body the
        # screen-side arm is the far one (drawn behind the torso, so its forearm would hide and the hand float
        # beside the chest): the arm nearer the camera makes the gesture, its forearm across the body
        if abs(J["st"]) > .15 and J["depth"][gk] > .15 >= J["depth"][ok]:
            gk, ok = ok, gk
            gs = -gs
        hands[gk] = (chest[0] + gs * C["sw"] * .35 + dirx * U * .22 * abs(J["st"]),
                     chest[1] + C["torso"] * .42 + 6 * s(t * 2.2))
        kinds[gk] = "open-up"
        if C.get("detail") == "high":
            # realistic arm lengths: the elbow hangs by the side under the shoulder and the forearm rises forwards
            # and inwards to the open hand in front of the body (never a flared wing with a hand floating at the chest)
            sh_ = J["sh"][gk]
            o_ = -1 if sh_[0] <= J["P"][0] else 1
            el_ = (sh_[0] + o_ * C["upper"] * .04 + dirx * C["upper"] * .12 * abs(J["st"]), sh_[1] + C["upper"] * .97)
            a_ = .72 + .05 * s(t * 2.2)
            hands[gk] = (el_[0] - o_ * C["fore"] * math.cos(a_), el_[1] - C["fore"] * math.sin(a_))
            pose["elbow_at"] = dict(pose.get("elbow_at") or {}, **{gk: el_})
    elif gesture == "gyan":
        # G15 seated: the hands rest on the knees, thumb and index finger touching (gyan mudra)
        for k in (gk, ok):
            kn = (pose.get("lotus_knees") or J["knee"])[k]
            hands[k] = (kn[0] + (-1 if kn[0] < J["P"][0] else 1) * -C["hand_r"] * .4, kn[1] - C["knee_w"] * .75)
            kinds[k] = "gyan"
        _hang_elbows(C, J, pose, (gk, ok), .22)
    elif gesture == "dhyana":
        # G15 meditation: both hands in the lap, palms up, one over the other (dhyana mudra)
        cy = J["P"][1] - C["thigh_w"] * .35
        hands[gk] = (J["P"][0] + gs * C["hand_r"] * .35, cy)
        hands[ok] = (J["P"][0] - gs * C["hand_r"] * .35, cy + C["hand_r"] * .2)
        kinds[gk], kinds[ok] = "dhyana", "dhyana"
        _hang_elbows(C, J, pose, (gk, ok), .3)
    elif gesture == "scroll-read":
        # G15: both hands hold the rollers of an open scroll in front of the chest (engine/scroll.py)
        from . import scroll as _sc
        g_ = _sc.hold_geom(C, J, pose)
        hands[g_["kR"]] = g_["gR"]
        hands[g_["kL"]] = g_["gL"]
        kinds[g_["kR"]] = kinds[g_["kL"]] = "roller"
        pose["scroll_geom"] = g_
        # the scroll is held out towards the camera: each arm is foreshortened to a little more than its reach
        # (rig_record reports it), so it stays nearly straight with the elbow low (no flared wings)
        U_ = C["upper"] + C["fore"]
        fs_ = {}
        for k, gp in ((g_["kR"], g_["gR"]), (g_["kL"], g_["gL"])):
            sh_ = J["sh"][k]
            fs_[k] = round(max(.4, min(1.0, math.hypot(gp[0] - sh_[0], gp[1] - sh_[1]) * 1.06 / U_)), 4)
        pose["arm_fs"] = fs_
        _hang_elbows(C, J, pose, (g_["kR"], g_["kL"]), .12)
        # the elbows bend outwards (the outer side of each shoulder -> roller line) all through the unroll and the
        # reading: the hands start together at the chest (elbows out and down) and part to the rollers' places a
        # little outside the shoulders, where the hang hint lies on that line and would pick either side
        bd = dict(pose.get("bend") or {})
        for k in (g_["kR"], g_["kL"]):
            sh_ = J["sh"][k]
            o_ = -1 if sh_[0] <= J["P"][0] else 1
            gp = hands[k]
            # the outer side: the point straight out from the shoulder at the hand's height
            bd[k] = 1 if _side(sh_, gp, (sh_[0] + o_ * C["upper"], gp[1])) > 0 else -1
        pose["bend"] = bd
    return hands, kinds, held


def _side(root, end, p):
    """Which side of the root -> end line point p lies on (cross product; > 0: left of the line, screen y down)."""
    return (end[0] - root[0]) * (p[1] - root[1]) - (end[1] - root[1]) * (p[0] - root[0])


def _bend_sides(C, J, pose, gesture, side):
    """G15: the bend side of each arm for this gesture: the swivel c of arm_ik (+1 / -1: the elbow left / right of
    the shoulder -> hand line, between: turned through the camera axis), from the gesture's REFERENCE hand places
    (its targets at gesture time 0: no idle wiggle, pump, sway or tremble), taken with the usual elbow rule
    (outwards and down, the gesture's own elbow hints). The live arm keeps that swivel while the hand moves
    (solve -> arm_ik), so an arm whose hand passes the place where the two IK solutions score alike (a fist pump,
    open arms, a scroll opening) never flips its elbow between frames. A gesture may set its sides itself (pose
    bend).
    The reference body is the pose without its breathing, sway, bob, weight shift and lean (those move every frame:
    a gesture whose hand lies where the two solutions score alike would otherwise pick a side per frame), so the
    side depends only on the gesture, the facing and the stance."""
    out = dict(pose.get("bend") or {})
    sides = [s_ for s_ in "RL" if s_ not in out]
    if not sides:
        return out
    f0 = float(pose.get("f", 0.0))
    memo = {}

    def at(df):
        # the reference swivels at facing f0 + df
        if df not in memo:
            ref = dict(pose, bend={}, elbow_down=(), to_c={}, sway=0.0, bob=0.0, breathe=0.0, weight=0.0, lean=0.0,
                       swivel_band=SWIVEL_REF, hint_band=SWIVEL_HINT, ref_down=REF_DOWN,
                       f=max(-1.0, min(1.0, f0 + df)))
            J_ = solve(C, ref)
            hands = gesture_targets(C, J_, ref, gesture, side, 0.0)[0]
            memo[df] = {s_: arm_ik(C, J_, ref, s_, hands[s_], want_c=True)[3] for s_ in sides}
        return memo[df]

    # the side is smoothed over a facing window (BEND_TURN either way): a turn sweeps the facing by up to ~.1 a
    # frame, and a gesture whose reference hand crosses the two solutions' tie during the turn (a held prop as a
    # profile turns to 3/4) then swivels its elbow through the camera over a few frames instead of flipping in one.
    # Facings well away from any tie keep their crisp side (every sample agrees).
    ws = BEND_TURN_W
    n = len(ws) - 1
    cs = [at(BEND_TURN * (2.0 * i / n - 1.0)) for i in range(n + 1)]
    for s_ in sides:
        out[s_] = round(sum(w * c_[s_] for w, c_ in zip(ws, cs)) / sum(ws), 4)
    return out


def _still(C, pose):
    """G15: the pose's body without its breathing, sway, bob, weight shift and lean (the bend-side reference)."""
    return solve(C, dict(pose, sway=0.0, bob=0.0, breathe=0.0, weight=0.0, lean=0.0))


def _hang_elbows(C, J, pose, sides, out_k):
    """G15: elbows that hang down beside the body (mudras on the knees, a scroll held in front): the bend nearest a
    point below each shoulder, out_k x the upper arm to its outer side."""
    hint = dict(pose.get("elbow_at") or {})
    for k in sides:
        sh_ = J["sh"][k]
        o = -1 if sh_[0] <= J["P"][0] else 1
        hint[k] = (sh_[0] + o * C["upper"] * out_k, sh_[1] + C["upper"] * .95)
    pose["elbow_at"] = hint


# ------------------------------------------------------------------ solve
def solve(C, pose):
    f = max(-1.0, min(1.0, pose["f"]))
    th = f * 1.3
    ct, st = math.cos(th), math.sin(th)
    dirx = 1 if f >= 0 else -1
    ang = pose.get("lean", 0.0)
    up = (math.sin(ang), -math.cos(ang))
    rt = (math.cos(ang), math.sin(ang))
    ground = pose.get("ground", 0.0)
    ankle_y = ground - C["ankle_h"]
    if pose.get("rise"):
        ankle_y -= pose["rise"]          # Stage 0b clip hop: the body off the ground line (the feet set with it)
    hip_h = C["leg"] * pose.get("hipk", HIPK) - pose.get("bob", 0.0)
    px = pose.get("x", 0.0) + pose.get("sway", 0.0)
    feet = pose.get("feet") or {"R": (px - 20, ankle_y), "L": (px + 20, ankle_y)}
    # planted feet win over the pelvis: a bob, sway or wide stance that would stretch a leg past its length lowers
    # the hips instead (bent knees), so the IK always lands both ankles on their targets (no lifted, floating feet)
    py = ankle_y - hip_h
    reach = (C["thigh"] + C["shin"]) * .999
    hoff = C["hipw"] * ct * .72
    for s_, hx_ in (("R", px - hoff), ("L", px + hoff)):
        fx_, fy_ = feet[s_]
        dx = fx_ - hx_
        if abs(dx) < reach:
            py = max(py, fy_ - math.sqrt(reach * reach - dx * dx))
    P = (px, py)
    torso = C["torso"] * (1 + .01 * pose.get("breathe", 0.0))
    Ch = add(P, up, torso)
    J = dict(P=P, C=Ch, up=up, rt=rt, th=th, ct=ct, st=st, dirx=dirx, ang=ang, err=0.0,
             feet_fixed=bool(pose.get("feet_fixed")), feet_f=pose.get("feet_f"))
    shy = 8 + (6 if pose.get("mood") == "scared" else 0)
    if C.get("detail") == "high":
        # G15 detail tier: the shoulder joint sits inside the deltoid, under the trapezius line (a realistic
        # shoulder), not on top of the torso like a puppet's ball joint
        shy = C["head_ry"] * HD_SHOULDER_DROP + (6 if pose.get("mood") == "scared" else 0)
    J["sh"] = {"R": add(add(Ch, rt, -C["sw"] * ct + st * 4), up, -shy),
               "L": add(add(Ch, rt, C["sw"] * ct + st * 4), up, -shy)}
    J["hip"] = {"R": (P[0] - hoff, P[1]), "L": (P[0] + hoff, P[1])}
    J["depth"] = {"R": -st, "L": st}
    J["knee"], J["ankle"] = {}, {}
    # G15: the knee swivels continuously between its two solutions (leg_ik): knees out for a frontal body, forward
    # along the facing for a turned one, blended over the facing (a body turning past |f| = 0.2 used to flip a bent
    # knee from out to forward in one frame)
    wf = max(0.0, min(1.0, (abs(f) - KNEE_TURN[0]) / (KNEE_TURN[1] - KNEE_TURN[0])))
    wf = wf * wf * (3 - 2 * wf)
    for s_ in "RL":
        k, e, err = leg_ik(J["hip"][s_], feet[s_], C["thigh"], C["shin"], P[0], dirx, wf)
        J["knee"][s_], J["ankle"][s_] = k, e
        J["err"] = max(J["err"], err)
    J["elbow"], J["hand"], J["hand_err"] = {}, {}, {}
    hands = pose.get("hands") or {}
    for s_ in "RL":
        sh = J["sh"][s_]
        tgt = hands.get(s_) or (sh[0], sh[1] + C["upper"] + C["fore"])
        k, e, err = arm_ik(C, J, pose, s_, tgt)
        J["elbow"][s_], J["hand"][s_], J["hand_err"][s_] = k, e, err
    head_rot = ang * .5 + pose.get("tilt", 0.0)
    hp = pose.get("hp", 0.0) or 0.0
    if hp:      # S7: looking up lifts the chin towards the side the head faces (rolls back to level when frontal)
        head_rot -= hp * PITCH_ROLL * max(-1.0, min(1.0, 2.5 * pose.get("ht", f)))
    J["head_rot"] = head_rot
    neck_top = add(Ch, up, C["neck"])
    hu = (math.sin(head_rot), -math.cos(head_rot))
    J["neck_top"] = neck_top
    J["head"] = add(neck_top, hu, C["head_ry"] * .9)
    ht = max(-1.0, min(1.0, pose.get("ht", f)))
    J["ht"] = math.copysign(abs(ht) * 1.1 + max(0.0, abs(ht) - .8) * 1.5, ht)
    J["sit_w"] = float(pose.get("sit_w", 0.0) or 0.0)
    return J


TO_C_TRAVEL = 2.0              # G15: upper-arm lengths of hand travel over which a contact arm turns to its contact bend
SWIVEL_HINT = .2               # G15 arm swivel bands (share of the elbow's swing between its two solutions): a hint
ITEM_RACK = .12                # Stage 0b item_lift 1: the grips this many torsos under the shoulder line (front rack)
ITEM_OVER = .93                # item_lift 2: the grips this share of the arm's reach over the shoulders
SWIVEL_DOWN = .35              # this close to the shoulder -> hand line, a bend-down arm this close to vertical and a
SWIVEL_REF = .3                # the same band for a gesture's reference bend (crisp: a static gesture keeps a clean
                               # elbow side; a turn is smoothed over the facing instead, BEND_TURN)
BEND_TURN = .3                 # the facing window (either way) a gesture's reference bend is smoothed over
BEND_TURN_W = (1, 2, 3, 4, 3, 2, 1)   # its weights (a tent over 7 facings: a turn of .1 / frame -> c steps <= .4)
REF_DOWN = .3                  # G15: a gesture's reference bend weighs "elbow down" this much more than the plain rule:
                               # the rule's tie (hand 37 deg below the shoulder, outwards) is where open arms, a fist pump,
                               # a thumbs-up and a shrug hold their hands; these now hang their elbows (tie at ~48 deg)
SWIVEL_SCORE = .4              # default score this close to a tie swivel the elbow through the line (see arm_ik)


def _clamp1(v):
    return max(-1.0, min(1.0, v))


def arm_ik(C, J, pose, s_, tgt, want_c=False):
    """Two-bone IK of one arm (shoulder from J) to hand target tgt -> (elbow, hand, miss) (+ the swivel c with
    want_c).

    G15: the elbow is placed by a swivel c in [-1, 1] between the two planar solutions (c = +1: the elbow left of the
    shoulder -> hand line, -1: right of it, screen y down; in between: the elbow turned towards or away from the
    camera, its projection on the segment between them, the bones drawn foreshortened). c is a continuous function
    of the pose, so the elbow never jumps between the two solutions from one frame to the next: where a rule's two
    choices score alike, the arm turns through the camera axis over a narrow band instead of flipping."""
    sh = J["sh"][s_]
    out = -1 if sh[0] <= J["P"][0] else 1           # this arm's outer side on screen
    dirx, st = J["dirx"], J["st"]
    hint = (pose.get("elbow_at") or {}).get(s_)
    down = s_ in (pose.get("elbow_down") or ())
    bend = (pose.get("bend") or {}).get(s_)
    fs = float((pose.get("arm_fs") or {}).get(s_, 1.0))      # G15: an arm reaching towards the camera (foreshortened)
    fu = float((pose.get("arm_fs_u") or {}).get(s_, 1.0))    # G15: the upper arm alone pointing at the camera
    l1, l2 = C["upper"] * fs * fu, C["fore"] * fs
    dx, dy = tgt[0] - sh[0], tgt[1] - sh[1]
    d = math.hypot(dx, dy)
    dd = max(abs(l1 - l2) + 1e-3, min(d, (l1 + l2) * .9995))
    base = math.atan2(dy, dx)
    a = math.acos(max(-1.0, min(1.0, (l1 * l1 + dd * dd - l2 * l2) / (2 * l1 * dd))))
    end = (sh[0] + dd * math.cos(base), sh[1] + dd * math.sin(base))
    # jp: the solution with _side > 0 (the line turned by +a, screen y down), jn: the other one
    jp = (sh[0] + l1 * math.cos(base + a), sh[1] + l1 * math.sin(base + a))
    jn = (sh[0] + l1 * math.cos(base - a), sh[1] + l1 * math.sin(base - a))
    sw = dist(jp, jn)

    def c_down():
        # the lower elbow; an arm close to vertical turns through the line (both elbows at about one height)
        return _clamp1((jp[1] - jn[1]) / (SWIVEL_DOWN * sw)) if sw > 1e-6 else 0.0

    to_c = (pose.get("to_c") or {}).get(s_)
    if sw <= 1e-6:
        c = 1.0
    elif bend is not None:
        # an arm with a bend side (pose bend, set per gesture by _bend_sides) keeps its elbow on that side of the
        # shoulder -> hand line however the hand moves
        c = float(bend)
        if down and to_c is None:
            c = c_down()
    elif hint is not None:
        # an elbow cleared from a neighbour, placed by an acting blend or a free move's arc (pose elbow_at): the
        # swivel that puts the elbow at the hint's place along the swing between the two solutions (exact for an
        # elbow placed between them, a swivelled one); a gesture's own hint (a direction for the elbow, used for
        # the reference bend: pose hint_band) picks the side it lies on
        pr = ((hint[0] - jn[0]) * (jp[0] - jn[0]) + (hint[1] - jn[1]) * (jp[1] - jn[1])) / (sw * sw)
        c = _clamp1((2 * pr - 1) / float(pose.get("hint_band", 1.0)))
    elif down:
        # a cleared point bends straight down, so the forearm stays level and the finger points ahead
        c = c_down()
    else:
        # elbows bend down and outwards; for hands above the shoulder, outwards wins. A hand below the shoulder
        # of a body turned well side-on (a profile, not a 3/4 look): "outwards" is towards the facing, so the
        # outward pull fades out and the elbow hangs down and back (a cup held at the chest by someone in profile,
        # not a wing poking forward). Both fades are continuous (no flicker)
        # G15: the fade starts at a 3/4 look (ct .95) and the backward pull is .5 (was .85 / .25): a hand held
        # low in front of a profile's shoulder lies where both solutions hang alike, and a gesture's reference
        # bend (smoothed over a facing window, _bend_sides) must find "down and back" there, not a forward wing
        side = max(0.0, min(1.0, (.95 - J["ct"]) / .35))
        low = max(0.0, min(1.0, (tgt[1] - sh[1]) / (C["upper"] * .2)))
        wo = .8 * (1.0 - .9 * side * low)
        wb = .25 + .25 * low

        gy = .6 + float(pose.get("ref_down", 0.0))

        def score(q):
            return q[1] * gy + out * (q[0] - sh[0]) * wo - dirx * (q[0] - sh[0]) * wb * abs(st)
        c = _clamp1((score(jp) - score(jn)) / (float(pose.get("swivel_band", SWIVEL_SCORE)) * sw))
    if to_c is not None and hint is None:
        # a contact hand (pose to_c = (k, c at the contact point)): from its gesture's bend at its gesture place to
        # the contact's bend (decided on the still body, so a fixed contact point never flickers) by how far the
        # hand has travelled (k), so a contact that starts with the hand already in place does not swing the elbow
        c = (1 - to_c[0]) * c + to_c[0] * to_c[1]
    k = (1 + c) * .5
    el = (jn[0] + (jp[0] - jn[0]) * k, jn[1] + (jp[1] - jn[1]) * k)
    if want_c:
        return el, end, max(0.0, d - dd), c
    return el, end, max(0.0, d - dd)


# ------------------------------------------------------------------ hands
def _hand_angle(J, s_):
    e, h = J["elbow"][s_], J["hand"][s_]
    return math.atan2(h[1] - e[1], h[0] - e[0])


def draw_hand(c, C, J, pose, s_, lw, light, layer="all"):
    """layer: 'all', 'back' (palm only, before a held object) or 'front' (fingers over a held object)."""
    kind = pose.get("hand_kind", {}).get(s_, "relax")
    if C.get("detail") == "high" or kind in ("hip", "abhaya", "gyan", "dhyana", "roller"):
        from . import hd
        if hd.draw_hand(c, C, J, pose, s_, lw, light, layer):
            return
    r = C["hand_r"]
    skin = C["skin"] if C["kind"] != "creature" else C["ghost"]
    sd = C["skin_d"]
    ang = _hand_angle(J, s_)
    h = J["hand"][s_]
    # thumb side: towards the facing direction (3/4, profile) or towards the body centre (front)
    nrm = (-math.sin(ang), math.cos(ang))
    inward = 1 if h[0] < J["P"][0] else -1
    pref = (J["dirx"] if abs(J["st"]) > .3 else inward, -.4)
    flip = 1 if nrm[0] * pref[0] + nrm[1] * pref[1] >= 0 else -1
    c.save(); c.translate(*h)
    if kind in ("open-up", "point-up", "palm", "open-flat"):
        # palm turned up / fingers up: keep the hand upright-ish
        up_ang = -math.pi / 2 + (.35 if h[0] > J["P"][0] else -.35) * (kind == "open-up")
        if kind == "palm":
            up_ang = -math.pi / 2 + (.12 if h[0] > J["C"][0] else -.12)
        if kind == "open-flat":
            up_ang = ang - .3 * flip
        c.rotate(up_ang)
        flip = 1 if h[0] < J["C"][0] else -1
        if kind == "open-flat":
            flip = 1
    else:
        c.rotate(ang)

    def fingers_fan(n, spread, length, wf):
        for i in range(n):
            a = (i - (n - 1) / 2) * spread
            tip = (r * .55 + length * math.cos(a), length * math.sin(a) * 1.15)
            capsule_path(c, (r * .45, tip[1] * .4), tip, r * wf, r * wf * .9)
            fill_ink(c, skin, lw * .85)

    if kind in ("open", "open-up", "open-flat"):
        fingers_fan(4, .3, r * 1.35, .26)
        capsule_path(c, (0, flip * r * .2), (r * .45, flip * r * 1.15), r * .3, r * .26); fill_ink(c, skin, lw * .85)
        ell_path(c, r * .2, 0, r * .95, r * .85); fill_ink(c, skin, lw)
        ell_path(c, r * .3, -flip * r * .1, r * .45, r * .32); src(c, sd); c.fill()
    elif kind == "palm-face":
        fingers_fan(4, .22, r * 1.4, .27)
        ell_path(c, r * .2, 0, r * 1.0, r * .9); fill_ink(c, skin, lw)
    elif kind in ("point", "point-up"):
        if kind == "point-up":
            pass
        capsule_path(c, (r * .3, -flip * r * .25), (r * 2.05, -flip * r * .3), r * .3, r * .26)
        fill_ink(c, skin, lw * .9)
        ell_path(c, r * .15, 0, r * .9, r * .82); fill_ink(c, skin, lw)
        for k in (0, 1):
            line(c, [(r * .55, flip * (r * .05 + k * r * .3)), (r * .82, flip * (r * .05 + k * r * .3))], INK, lw * .7)
        capsule_path(c, (-r * .1, -flip * r * .55), (r * .55, -flip * r * .75), r * .26, r * .22)
        fill_ink(c, skin, lw * .85)
    elif kind == "thumb":
        # unmistakable thumbs-up: upright fist, four curled fingers stacked towards the outside, a short thick
        # thumb from the top inner corner, tilted outwards
        c.restore(); c.save(); c.translate(*h)
        io = -1 if h[0] < J["P"][0] else 1          # +1: the hand is on the screen-right of the body
        capsule_path(c, (-io * r * .2, -r * .55), (-io * r * .05, -r * 1.75), r * .38, r * .33)
        fill_ink(c, skin, lw * .9)
        rrect_path(c, -r * .85, -r * .75, r * 1.7, r * 1.75, r * .55); fill_ink(c, skin, lw)
        for k in range(4):
            yy = -r * .48 + k * r * .42
            ell_path(c, io * r * .45, yy, r * .4, r * .2); fill_ink(c, skin, lw * .7)
        line(c, [(-io * r * .45, -r * .55), (-io * r * .2, -r * .35)], sd, lw * .8)
    elif kind == "fist":
        ell_path(c, r * .1, 0, r * .95, r * .88); fill_ink(c, skin, lw)
        for k in (-1, 0, 1):
            line(c, [(r * .5, k * r * .32), (r * .85, k * r * .32)], INK, lw * .7)
        capsule_path(c, (-r * .2, -flip * r * .5), (r * .45, -flip * r * .55), r * .26, r * .24)
        fill_ink(c, skin, lw * .8)
    elif kind == "palm":
        c.save(); c.scale(1, 1)
        rrect_path(c, -r * .2, -r * .55, r * 2.1, r * 1.1, r * .5); fill_ink(c, skin, lw)
        for k in (-1, 0, 1):
            line(c, [(r * 1.1, k * r * .27), (r * 1.7, k * r * .27)], INK, lw * .6)
        c.restore()
    elif kind == "grip":
        if layer in ("all", "back"):
            ell_path(c, r * .15, 0, r * .95, r * .85); fill_ink(c, skin, lw)
        if layer in ("all", "front"):
            # curled fingers wrap over whatever is held (Remotion prototype: fingers over the object)
            for k in range(3):
                ell_path(c, r * .62, flip * (-r * .42 + k * r * .42), r * .34, r * .24); fill_ink(c, skin, lw * .8)
            capsule_path(c, (-r * .05, -flip * r * .62), (r * .55, -flip * r * .78), r * .27, r * .23)
            fill_ink(c, skin, lw * .8)
    elif kind == "shake":
        # handshake (S8): the hand seen from the side, its centre ON the shared contact point, palm vertical, thumb
        # on top, the fingers curling round the other hand at the front. Thumb up whichever way the arm points.
        if math.cos(ang) < 0:
            c.scale(1, -1)
        rrect_path(c, -r * .55, -r * .62, r * 1.6, r * 1.24, r * .55); fill_ink(c, skin, lw)
        for k in range(3):
            ell_path(c, r * .98, -r * .2 + k * r * .36, r * .3, r * .2, .25); fill_ink(c, skin, lw * .75)
        line(c, [(r * .5, -r * .38), (r * .62, r * .5)], sd, lw * .8)
        capsule_path(c, (-r * .15, -r * .58), (r * .92, -r * .86), r * .27, r * .22); fill_ink(c, skin, lw * .85)
    else:   # relax: soft mitten, thumb on the inner side, two finger lines
        ell_path(c, r * .2, 0, r * 1.0, r * .82); fill_ink(c, skin, lw)
        line(c, [(r * .85, -r * .18), (r * 1.12, -r * .16)], INK, lw * .65)
        line(c, [(r * .85, r * .2), (r * 1.1, r * .22)], INK, lw * .65)
        capsule_path(c, (-r * .15, flip * r * .45), (r * .5, flip * r * .7), r * .26, r * .22)
        fill_ink(c, skin, lw * .8)
    c.restore()


# ------------------------------------------------------------------ held objects
# where the drawing sits from the gripping hand (hand radii): a view of the item registry (engine/items.py)
HOLD_OFF = _items.hold_off()


def hold_up_ok(item, params=None):
    """G14: may a medium shot raise this held item to the upper chest ("hold-up")? Only a small one: a tall item (a
    report card, a paper; an open book, gripped at its lower edge: its state's `state_hold`) reaching more than
    HOLD_UP_MAX hand radii above the grip would cover the mouth."""
    e = _items.get(item) if item else None
    if e is not None and (e.get("hold_up") is False or e.get("carry") == "side"):
        return False                       # the item says so (a suitcase, an open umbrella's long shaft)
    off = (_items.hold_of(item, params) if e is not None else None) or HOLD_OFF.get(item or "phone", (0.0, 0.0))
    return -off[1] <= HOLD_UP_MAX


def screen_up(pose, item):
    """Stage 0d: a phone held with its screen to the camera (a screen spec in its params) is cradled from behind:
    the palm and fingers under it, no thumb across the screen (the caller's face and name stay readable)."""
    return item == "phone" and isinstance(pose.get("item_params"), dict) and \
        ((pose["item_params"].get("phone") or {}).get("screen") is not None)


def draw_held(c, C, J, pose, s_, item, lw):
    h = J["hand"][s_]
    r = C["hand_r"]
    if item == "strap":
        # G9 hold-rail with no fixture in reach: a strap hanging from the rail (or from above the frame) down to a
        # ring the fist closes round (drawn between the back of the hand and the fingers)
        sp = pose.get("strap") or {}
        ry_ = h[1] - r * .3
        rr_ = r * 1.0
        if sp.get("top") is not None:           # an own strap: from the rail (or above the frame) to the ring
            line(c, [(h[0], float(sp["top"])), (h[0], ry_ - rr_)], sp.get("col", "e8b0a8"), max(1.5, r * .34))
        c.new_sub_path(); c.arc(h[0], ry_, rr_, 0, 2 * math.pi); src(c, "f2f2ee"); c.set_line_width(max(1.5, r * .34))
        c.stroke()
        return
    if item == "phone-ear":
        a = _hand_angle(J, s_)
        c.save(); c.translate(h[0], h[1]); c.rotate(a * .2)
        c.rotate(-a * .2 + (.25 if J["hand"][s_][0] > J["head"][0] else -.25))
        rrect_path(c, -r * .55, -r * 1.7, r * 1.1, r * 2.3, r * .25); fill_ink(c, "1e1f26", lw)
        if ((pose.get("item_params") or {}).get("phone") or {}).get("screen") is not None:
            from . import screens as _scr       # Stage 0d: a live call at the ear: the lit screen edge shows
            _scr.screen_glow(c, r, lw)
        c.restore()
        return
    off = HOLD_OFF.get(item)
    if off is None:
        return
    rz = (pose.get("raised") or {}).get(s_)
    if rz:
        # raised to hit (`gesture: fist`): a hanging item turns to point up from the fist, leaning out (away from
        # the head); an item already above the grip (the chappal, sole out) only leans
        lean = pose.get("raised_lean")
        lean = raise_lean(item, pose.get("raised_tight")) if lean is None else lean
        c.save(); c.translate(h[0], h[1]); c.rotate((math.pi if off[1] > 0 else 0.0) + lean * rz)
        c.translate(off[0] * r, off[1] * r)
        draw_item(c, item, r, lw, (pose.get("item_params") or {}).get(item), None)
        c.restore()
        return
    off = _items.hold_of(item, (pose.get("item_params") or {}).get(item)) or off    # the state's own grip point
    rot = (pose.get("item_rot") or {}).get(s_)
    if rot:
        # Stage 0b: a clip tips the item about the grip (a cup to the lips)
        c.save(); c.translate(h[0], h[1]); c.rotate(rot)
        c.translate(off[0] * r, off[1] * r)
        draw_item(c, item, r, lw, (pose.get("item_params") or {}).get(item), None)
        c.restore()
        return
    ox, oy = h[0] + off[0] * r, h[1] + off[1] * r
    c.save(); c.translate(ox, oy)
    head = None
    if C.get("kind") == "human" and J.get("head"):
        floor = max(J["ankle"]["R"][1], J["ankle"]["L"][1]) + C["hand_r"] * .9    # the soles under the ankles
        head = (oy - (J["head"][1] - C["head_ry"]), J["head"][0] - ox, C["head_rx"], floor - oy)
    draw_item(c, item, r, lw, (pose.get("item_params") or {}).get(item), head)
    c.restore()


def draw_item(c, item, r, lw, params=None, head=None):
    """A hand-held object drawn about its local origin (the context already placed there), r = hand radius.
    The contact layer (engine/contact.py) draws the same objects while they change hands. Registry items
    (engine/library/items) with `draw: {code: <name>}` use the built-in drawer below; `draw: {shapes}` items are
    drawn from data (engine/shapes.py). params: per-use params ({state: open, color: ..}); an item with both
    draw.code and draw.shapes draws its other states from the shapes."""
    code = _items.code_of(item)
    if code is None or (params and not _items.by_code(_items.get(item), _items.look(_items.get(item), params, True))):
        _items.draw_item(c, item, r, lw, params, head=head)
        return
    item = code
    if item == "scroll":
        from . import scroll as _sc
        _sc.draw_closed(c, r, lw)
    elif item == "phone" and params and params.get("screen") is not None:
        from . import screens as _scr           # Stage 0d: the modern phone with a live screen (engine/screens.py)
        _scr.draw_held_phone(c, r, lw, params["screen"], params.get("_owner"))
    elif item == "phone":
        rrect_path(c, -r * .95, -r * 1.8, r * 1.9, r * 3.0, r * .3); fill_ink(c, "1e1f26", lw)
        rrect_path(c, -r * .75, -r * 1.58, r * 1.5, r * 2.5, r * .15); src(c, "79c6f0"); c.fill()
        rrect_path(c, -r * .75, -r * 1.58, r * 1.5, r * .6, r * .15); src(c, "a9ddf7"); c.fill()
    elif item in ("report-card", "paper"):
        # exam copy with a big red score: the most feared object in a desi house
        c.save(); c.rotate(-.08)
        rrect_path(c, -r * 1.7, -r * 2.2, r * 3.4, r * 4.2, r * .15); fill_ink(c, "f7f3e8", lw)
        for i in range(4):
            yy = -r * 1.35 + i * r * .62
            line(c, [(-r * 1.25, yy), (r * (.9 if i % 2 else 1.25), yy)], "9aa3b5", lw * .55)
        c.save(); c.translate(r * .55, -r * 1.55)
        c.arc(0, 0, r * .62, 0, 2 * math.pi); c.set_source_rgb(.82, .12, .12); c.set_line_width(lw * .8); c.stroke()
        c.restore()
        if item == "report-card":
            line(c, [(r * .25, -r * 1.75), (r * .85, -r * 1.3)], "d11f1f", lw * .7)
            line(c, [(r * .25, -r * 1.3), (r * .85, -r * 1.75)], "d11f1f", lw * .7)
        c.restore()
    elif item == "tiffin":
        # engine_rev 1 (tiffin.yaml rev1): the steel tiffin carrier drawn before the Props stage, three stacked tins
        # on two side clips carried by a handle loop (older reels render exactly as they did)
        u = r * 1.25
        c.move_to(-u * .8, 0); c.curve_to(-u * .8, -u * 1.2, u * .8, -u * 1.2, u * .8, 0)
        src(c, INK); c.set_line_width(lw * 3.2); c.stroke()
        c.move_to(-u * .8, 0); c.curve_to(-u * .8, -u * 1.2, u * .8, -u * 1.2, u * .8, 0)
        src(c, "aeb3bb"); c.set_line_width(lw * 1.4); c.stroke()
        for i in range(3):
            yy = u * .15 + i * u * .9
            rrect_path(c, -u * 1.2, yy, u * 2.4, u * .86, u * .22); fill_ink(c, ("e3e6ea", "d3d7dd", "c4c9d0")[i], lw)
            line(c, [(-u * .95, yy + u * .26), (u * .95, yy + u * .26)], "f7f8fa", lw * .7)
        for sx in (-1, 1):
            line(c, [(sx * u * 1.2, u * .1), (sx * u * 1.2, u * 2.85)], "8d939c", lw * 1.1)
    elif item == "note":
        # a folded chit passed under the desk: lined paper, a fold, a pencil heart and two scribbled lines
        c.save(); c.rotate(.06)
        rrect_path(c, -r * 1.15, -r * .8, r * 2.3, r * 1.6, r * .1); fill_ink(c, "fbf6df", lw)
        poly_path(c, [(r * .55, -r * .8), (r * 1.15, -r * .8), (r * 1.15, -r * .2)]); fill_ink(c, "e8dfbd", lw * .8)
        line(c, [(-r * .02, -r * .78), (-r * .02, r * .78)], "d9cfa8", lw * .6)
        for i in range(2):
            yy = -r * .3 + i * r * .42
            line(c, [(-r * .85, yy), (-r * .3, yy - r * .06), (-r * .2, yy)], "5a6b8c", lw * .55)
        c.save(); c.translate(r * .5, r * .3); c.scale(r * .26, r * .26)
        c.move_to(0, .7); c.curve_to(-1.4, -.3, -.6, -1.3, 0, -.4); c.curve_to(.6, -1.3, 1.4, -.3, 0, .7)
        c.restore()
        c.set_source_rgb(.85, .2, .32); c.set_line_width(lw * .6); c.stroke()
        c.restore()
    elif item == "key":
        # a brass house key on a ring with a little red tag
        c.arc(0, -r * .85, r * .52, 0, 2 * math.pi); src(c, INK); c.set_line_width(lw * 2.6); c.stroke()
        c.arc(0, -r * .85, r * .52, 0, 2 * math.pi); src(c, "b9bec7"); c.set_line_width(lw * 1.1); c.stroke()
        rrect_path(c, -r * .42, -r * .5, r * .84, r * .62, r * .25); fill_ink(c, "e2b34a", lw)
        rrect_path(c, -r * .13, r * .05, r * .26, r * 1.5, r * .08); fill_ink(c, "e2b34a", lw)
        poly_path(c, [(r * .13, r * .75), (r * .42, r * .82), (r * .42, r * 1.05), (r * .13, r * 1.1)])
        fill_ink(c, "e2b34a", lw * .8)
        ell_path(c, 0, -r * .2, r * .13, r * .13); src(c, "8a6a22"); c.fill()
        rrect_path(c, r * .25, -r * 1.45, r * .5, r * .34, r * .08); fill_ink(c, "d64541", lw * .8)
    elif item == "cup":
        # a kulhad (clay cup) of cutting chai with a curl of steam
        c.move_to(-r * .85, -r * .7); c.line_to(r * .85, -r * .7)
        c.curve_to(r * .8, r * .1, r * .6, r * .9, r * .35, r * .95)
        c.line_to(-r * .35, r * .95)
        c.curve_to(-r * .6, r * .9, -r * .8, r * .1, -r * .85, -r * .7)
        c.close_path(); fill_ink(c, "c06a3e", lw)
        ell_path(c, 0, -r * .7, r * .85, r * .2); fill_ink(c, "a0522d", lw * .8)
        ell_path(c, 0, -r * .67, r * .68, r * .13); src(c, "c88f5a"); c.fill()
        line(c, [(-r * .55, -r * .25), (r * .55, -r * .25)], "a65a33", lw * .6)
        for k in (-1, 1):
            c.move_to(k * r * .25, -r * .95)
            c.curve_to(k * r * .25 + r * .25, -r * 1.2, k * r * .25 - r * .2, -r * 1.35, k * r * .25 + r * .05, -r * 1.6)
            src(c, "ffffff", .7); c.set_line_width(lw * .6); c.stroke()


# ------------------------------------------------------------------ arms and legs
SLEEVE = {"tshirt": "short", "shirt-tie": "long", "shirt": "long", "kurta": "long", "saree": "short",
          "hoodie": "long", "blazer": "long", "uniform": "short", "dress": "short", "suit": "long", "sheet": "none",
          "angavastram": "none"}


def draw_arm(c, C, J, pose, s_, lw, light, hand=True):
    sh, el, ha = J["sh"][s_], J["elbow"][s_], J["hand"][s_]
    far = J["depth"][s_] > .15
    skin = C["skin"]
    sd = C["skin_d"]
    top, topd = C["top_col"], C["top_d"]
    if far:
        skin, sd = flat.darker(skin, .92), flat.darker(sd, .92)
        top, topd = flat.darker(top, .9), flat.darker(topd, .9)
    sl = SLEEVE.get(C["top"], "short")
    # forearm ends at the wrist, a little before the hand centre
    wv = (ha[0] - el[0], ha[1] - el[1])
    wl = math.hypot(*wv) or 1.0
    wrist = (ha[0] - wv[0] / wl * C["hand_r"] * .55, ha[1] - wv[1] / wl * C["hand_r"] * .55)
    if sl == "long":
        limb(c, [sh, el, wrist], [C["upper_w"] * 1.12, C["fore_w"] * 1.1, C["wrist_w"] * 1.12], top, lw, topd, light)
        cuff_col = "f4f1ea" if C["top"] in ("blazer", "suit") else flat.darker(top, .85)
        if C["top"] == "kurta":
            cuff_col = C["accent"]
        cv = (wrist[0] - el[0], wrist[1] - el[1])
        cl_ = math.hypot(*cv) or 1.0
        cs = (wrist[0] - cv[0] / cl_ * C["wrist_w"] * .35, wrist[1] - cv[1] / cl_ * C["wrist_w"] * .35)
        limb(c, [cs, wrist], [C["wrist_w"] * 1.2, C["wrist_w"] * 1.2], cuff_col, lw)
    elif C.get("detail") == "high":
        from . import hd
        hd.draw_arm_shape(c, C, J, pose, s_, lw, light, far, wrist)    # G15: a muscled arm, one outline
    else:
        limb(c, [sh, el, wrist], [C["upper_w"], C["fore_w"], C["wrist_w"]], skin, lw, sd, light)
        if sl == "short":
            mid = lerp(sh, el, .5)
            if C["top"] == "saree":
                mid = lerp(sh, el, .32)
            limb(c, [sh, mid], [C["upper_w"] * 1.3, C["upper_w"] * 1.24], top, lw, topd, light)
            if C["top"] == "tshirt" and C.get("collar") and C["collar"] != flat.darker(C["top_col"], .7):
                cv = (mid[0] - sh[0], mid[1] - sh[1])
                n = math.hypot(*cv) or 1.0
                ux, uy = cv[0] / n, cv[1] / n
                hw_ = C["upper_w"] * .6
                b0 = (mid[0] - ux * 5, mid[1] - uy * 5)
                line(c, [(b0[0] - uy * hw_, b0[1] + ux * hw_), (b0[0] + uy * hw_, b0[1] - ux * hw_)], C["collar"], 6,
                     cap=cairo.LINE_CAP_BUTT)
    if C["acc"].get("armbands", 0) != 0 or "bracelets" in C["acc"]:
        from . import hd
        hd.arm_extras(c, C, J, s_, lw, far)
    if pose.get("worn"):
        _items.draw_worn(c, C, J, pose, lw, "wrist", s_)     # a watch on this wrist
    if hand:
        item = pose.get("held", {}).get(s_)
        if s_ in (pose.get("ext_grip") or {}):
            # the object and the fingers over it are drawn by the contact layer (engine/contact.py)
            draw_hand(c, C, J, pose, s_, lw, light, "back")
        elif item:
            draw_hand(c, C, J, pose, s_, lw, light, "back")
            draw_held(c, C, J, pose, s_, item, lw)
            if not screen_up(pose, item):
                draw_hand(c, C, J, pose, s_, lw, light, "front")
        else:
            draw_hand(c, C, J, pose, s_, lw, light)


def sole_y(C, J, s_):
    """World y of the bottom of a foot (the sole's outer ink edge). A planted foot: exactly the ground line."""
    return J["ankle"][s_][1] + C["ankle_h"]


def draw_shoe(c, C, J, s_, lw):
    """Shoe (or bare foot) under the ankle. Its lowest ink edge is exactly sole_y(): every style below computes
    its centre line from that, so a planted foot touches the ground line to the pixel (S4 gate)."""
    an = J["ankle"][s_]
    d = J["dirx"]
    k = abs(J["st"])
    ff = (J.get("feet_f") or {}).get(s_)
    if ff is not None:                         # walk feet: the shoe keeps the facing it was planted with
        ff = max(-1.0, min(1.0, ff))
        d, k = (1 if ff >= 0 else -1), abs(math.sin(ff * 1.3))
    far = J["depth"][s_] > .15
    base = sole_y(C, J, s_) - lw / 2           # path bottom: the outline's outer edge lands on the sole line
    ln = C["foot"] * (.72 + .8 * k)
    hgt = C["foot"] * .42
    col = C["shoes_col"] if not far else flat.darker(C["shoes_col"], .9)
    sole = C["sole_col"] if not far else flat.darker(C["sole_col"], .92)
    if J.get("feet_fixed"):
        out = (-1 if s_ == "R" else 1) * (1 - k)   # explicit (walk) feet: a planted shoe never moves on its ankle
    else:
        out = (-1 if an[0] < J["P"][0] else 1) * (1 - k)
    fx = an[0] + d * ln * .42 * k + out * C["foot"] * .12
    if C["shoes"] == "none":                   # bare foot: skin, toes towards the facing
        skin = C["skin"] if not far else flat.darker(C["skin"], .92)
        fy = base - hgt * .5
        c.save(); c.translate(fx, fy)
        if d < 0:
            c.scale(-1, 1)
        c.move_to(-ln * .8, hgt * .5)
        c.curve_to(-ln * .95, -hgt * .1, -ln * .5, -hgt * .9, -ln * .05, -hgt * .8)
        c.curve_to(ln * .45, -hgt * .7, ln * .95, -hgt * .1, ln * .95, hgt * .3)
        c.curve_to(ln * .95, hgt * .5, ln * .8, hgt * .5, ln * .6, hgt * .5)
        c.close_path()
        fill_ink(c, skin, lw)
        c.restore()
        return
    if C["shoes"] == "sandals":
        fy = base + lw / 2 - hgt * .87 - lw * .4
        ell_path(c, fx, fy + hgt * .2, ln * .95, hgt * .55); fill_ink(c, C["skin"], lw)
        ell_path(c, fx, fy + hgt * .62, ln * 1.02, hgt * .25); fill_ink(c, col, lw * .8)
        line(c, [(fx - ln * .3, fy + hgt * .1), (fx + ln * .3 * (1 if d > 0 else -1), fy - hgt * .05)], col,
             hgt * .3)
        return
    fy = base - hgt * .62
    if C["shoes"] == "school":
        # sock above the shoe; its round end stays inside the shoe
        sy1 = min(an[1] - C["ankle_h"] * .05, base - hgt * .4 - C["ankle_w"] * .5 - lw)
        limb(c, [(an[0], min(an[1] - C["ankle_h"] * .5, sy1 - 1)), (an[0], sy1)],
             [C["ankle_w"] * 1.02, C["ankle_w"]], C["sock_col"], lw)
    c.save(); c.translate(fx, fy)
    if d < 0:
        c.scale(-1, 1)
    # toe at +x
    c.move_to(-ln * .85, hgt * .55)
    c.curve_to(-ln * 1.0, -hgt * .2, -ln * .55, -hgt * 1.0, -ln * .1, -hgt * .95)
    c.curve_to(ln * .35, -hgt * .9, ln * .95, -hgt * .3, ln * 1.0, hgt * .25)
    c.curve_to(ln * 1.02, hgt * .62, ln * .9, hgt * .62, ln * .7, hgt * .62)
    c.line_to(-ln * .7, hgt * .62)
    c.close_path()
    fill_ink(c, col, lw)
    if C["shoes"] in ("sneakers", "running"):
        c.move_to(-ln * .9, hgt * .3); c.line_to(ln * 1.0, hgt * .3); c.line_to(ln * .95, hgt * .62)
        c.line_to(-ln * .8, hgt * .62); c.close_path(); fill_ink(c, sole, lw * .8)
        if C["shoes"] == "running":
            line(c, [(-ln * .3, -hgt * .3), (ln * .3, -hgt * .05)], "f7f4ec", lw * 1.2)
    else:
        line(c, [(-ln * .7, hgt * .52), (ln * .7, hgt * .52)], sole, lw)
    c.restore()


def draw_leg(c, C, J, s_, lw, light):
    hp, kn, an = J["hip"][s_], J["knee"][s_], J["ankle"][s_]
    # the drawn shin stops a little above the ankle joint along the shin, so its round end stays inside the shoe
    # and never pokes below the sole line
    if C["shoes"] != "none":
        sv = (an[0] - kn[0], an[1] - kn[1])
        sl_ = math.hypot(*sv) or 1.0
        cut = C["ankle_w"] * .3
        an = (an[0] - sv[0] / sl_ * cut, an[1] - sv[1] / sl_ * cut)
    far = J["depth"][s_] > .15
    pc, pd = C["bottom_col"], C["bottom_d"]
    skin, sd = C["skin"], C["skin_d"]
    if far:
        pc, pd, skin, sd = (flat.darker(x, .9) for x in (pc, pd, skin, sd))
    w = [C["thigh_w"], C["knee_w"], C["ankle_w"]]
    b = C["bottom"]
    if b in ("shorts",):
        limb(c, [hp, kn, an], w, skin, lw, sd, light)
        if C["shoes"] == "school":
            sock_top = lerp(kn, an, .55)
            limb(c, [sock_top, an], [w[1] * .98, w[2] * 1.0], C["sock_col"], lw)
        mid = lerp(hp, kn, .62)
        limb(c, [hp, mid], [w[0] * 1.24, w[0] * 1.18], pc, lw, pd, light)
    elif b in ("saree", "skirt", "none"):
        if b == "skirt":
            limb(c, [lerp(hp, kn, .6), kn, an], [w[1] * .9, w[1] * .85, w[2] * .85], skin, lw, sd, light)
    else:
        if b == "pyjama":
            w = [w[0] * 1.08, w[1] * 1.08, w[2] * 1.15]
        limb(c, [hp, kn, an], w, pc, lw, pd, light)
        if b == "track":
            line(c, [lerp(hp, kn, .05), kn, lerp(kn, an, .9)], "f4f1ea", lw * 1.3)
    draw_shoe(c, C, J, s_, lw)


# ------------------------------------------------------------------ torso
def _T(J, u, v):
    """Torso frame -> world: u along the shoulders (screen right), v up from the pelvis."""
    P, up, rt = J["P"], J["up"], J["rt"]
    return (P[0] + rt[0] * u + up[0] * v, P[1] + rt[1] * u + up[1] * v)


def torso_geom(C, J):
    act = abs(J["ct"])
    st = J["st"]
    tw = C["sw"] * (.62 + .38 * act) + 10
    tb = C["hipw"] * (.85 + .3 * act) + 16
    T = C["torso"]
    bx = st * 12                                   # chest/belly push towards the facing side in 3/4
    belly = C["belly"] * C["sw"] * .45
    hem = -22
    if C["top"] == "kurta":
        hem = -C["thigh"] * .62
    elif C["top"] in ("shirt-tie", "suit"):
        hem = 2
    elif C["top"] == "blazer":
        hem = -C["thigh"] * .2
    elif C["top"] == "hoodie":
        hem = -30
    elif C["top"] == "saree":
        hem = T * .32                              # blouse ends above the waist; the skirt covers the rest
    elif C["top"] == "dress":
        hem = -C["thigh"] * .7
    elif C["top"] == "uniform":
        hem = -12
    return dict(tw=tw, tb=tb, T=T, bx=bx, belly=belly, hem=hem)


def torso_path(c, C, J, g=None):
    g = g or torso_geom(C, J)
    tw, tb, T, bx, belly, hem = g["tw"], g["tb"], g["T"], g["bx"], g["belly"], g["hem"]
    st = J["st"]
    d = J["dirx"]
    front_b = belly * 1.1 * abs(st)
    hem_w = tb + (C["thigh"] * .25 if C["top"] in ("kurta", "dress") else 0) + belly * .4
    if C["top"] == "dress":
        hem_w += 18
    # right (screen) side, bottom to top
    pts_r = [(hem_w + (bx * .5 if d > 0 else 0) + (front_b * .6 if d > 0 else 0), hem), (tb + belly * .45 + (front_b if d > 0 else 0), T * .3),
             (tw * .97 + bx * .6, T * .78), (tw * .98 + bx * .6, T - 26)]
    pts_l = [(-hem_w + (bx * .5 if d < 0 else 0) - (front_b * .6 if d < 0 else 0), hem),
             (-tb - belly * .45 - (front_b if d < 0 else 0), T * .3),
             (-tw * .97 + bx * .6, T * .78), (-tw * .98 + bx * .6, T - 26)]
    # turned away from the camera the back of the hem tucks in towards the hips, so its corner never sticks out
    # behind the body in side views
    tuck = (1 - abs(J["ct"])) * tb * .22
    if d > 0:
        pts_l[0] = (pts_l[0][0] + tuck, pts_l[0][1])
    else:
        pts_r[0] = (pts_r[0][0] - tuck, pts_r[0][1])
    W = lambda p: _T(J, p[0], p[1])
    rr = 12.0                                      # rounded hem corners (no hard rectangle corner)

    def toward(p, q, dist):
        L = math.hypot(q[0] - p[0], q[1] - p[1]) or 1.0
        return (p[0] + (q[0] - p[0]) * dist / L, p[1] + (q[1] - p[1]) * dist / L)
    ar, al = pts_r[0], pts_l[0]
    ar_up, al_up = toward(ar, pts_r[1], rr), toward(al, pts_l[1], rr)
    c.move_to(*W((al[0] + rr, hem)))
    c.line_to(*W((ar[0] - rr, hem)))
    c.curve_to(*W(ar), *W(ar), *W(ar_up))
    a, b_, e, f_ = pts_r
    a = ar_up
    c.curve_to(*W((a[0] + (b_[0] - a[0]) * .3, (a[1] + b_[1]) / 2)), *W((b_[0], b_[1] - T * .12)), *W(b_))
    c.curve_to(*W((b_[0], b_[1] + T * .18)), *W((e[0], e[1] - T * .15)), *W(e))
    c.line_to(*W(f_))
    c.curve_to(*W((f_[0], T + 2)), *W((tw * .7 + bx, T + 12)), *W((tw * .45 + bx, T + 12)))
    c.line_to(*W((-tw * .45 + bx, T + 12)))
    a, b_, e, f_ = pts_l
    c.curve_to(*W((-tw * .7 + bx, T + 12)), *W((f_[0], T + 2)), *W(f_))
    c.line_to(*W(e))
    c.curve_to(*W((e[0], e[1] - T * .15)), *W((b_[0], b_[1] + T * .18)), *W(b_))
    a = al_up
    c.curve_to(*W((b_[0], b_[1] - T * .12)), *W((a[0] + (b_[0] - a[0]) * .3, (a[1] + b_[1]) / 2)), *W(a))
    c.curve_to(*W(al), *W(al), *W((al[0] + rr, hem)))
    c.close_path()
    return g


def draw_torso(c, C, J, pose, lw, light, rim_col=None):
    g = torso_geom(C, J)
    T, tw, bx = g["T"], g["tw"], g["bx"]
    W = lambda u, v: _T(J, u, v)
    top, topd = C["top_col"], C["top_d"]
    st_ = C["top"]
    # things behind the torso
    if st_ == "hoodie":
        ell_path(c, *W(bx * .3 - J["dirx"] * 10 * abs(J["st"]), T + 6), tw * .72, 28); fill_ink(c, topd, lw)
    if st_ == "saree":
        # pallu hanging behind the left (screen-right) shoulder
        p0 = W(tw * .7 + bx * .5, T - 4)
        poly_path(c, [p0, W(tw * 1.05, T - 30), W(tw * 1.15, T * .1), W(tw * .55, T * .15)])
        fill_ink(c, flat.darker(C["accent"], .85), lw)
    path = lambda: torso_path(c, C, J, g)
    cel(c, path, top, topd, lw, light, C["sw"] * .3)
    if rim_col:
        rim(c, path, rim_col, light, 5)
    c.save(); path(); c.clip()
    if st_ in ("shirt-tie", "shirt", "suit"):
        line(c, [W(bx * .8, T), W(bx * .8, g["hem"] + 4)], flat.darker(top, .72), lw * .8)
        for k in range(4):
            ell_path(c, *W(bx * .8 + 5, T - 40 - k * T * .2), 3.2, 3.2); src(c, flat.darker(top, .65)); c.fill()
        if C.get("tie_col"):
            tx = bx * .8
            poly_path(c, [W(tx - 9, T - 4), W(tx + 9, T - 4), W(tx + 14, T * .32), W(tx, T * .22),
                          W(tx - 14, T * .32)])
            fill_ink(c, C["tie_col"], lw * .8)
            poly_path(c, [W(tx - 10, T + 4), W(tx + 10, T + 4), W(tx + 6, T - 12), W(tx - 6, T - 12)])
            fill_ink(c, flat.darker(C["tie_col"], .85), lw * .8)
        # tucked in: belt
        rrect_path(c, *W(-tw * 1.3, 16), tw * 2.6, 0, 0)
        poly_path(c, [W(-tw * 1.4, 14), W(tw * 1.4, 14), W(tw * 1.4, -2), W(-tw * 1.4, -2)])
        fill_ink(c, "3a2a22", lw * .8)
        rrect_path(c, *W(bx * .8 - 10, 14), 20, 15, 3); fill_ink(c, "d8b84a", lw * .6)
    elif st_ == "kurta":
        line(c, [W(bx * .8, T), W(bx * .8, T * .45)], flat.darker(top, .7), lw)
        for k in range(3):
            ell_path(c, *W(bx * .8 + 4, T - 26 - k * 26), 4, 4); fill_ink(c, C["accent"], lw * .5)
        line(c, [W(-g["tb"] - 30, g["hem"] + 16), W(g["tb"] + 30, g["hem"] + 16)], C["accent"], 6)
    elif st_ == "hoodie":
        for sx in (-1, 1):
            line(c, [W(bx + sx * 14, T - 8), W(bx + sx * 16, T * .6)], "f4f1ea", lw * 1.1)
        rrect_path(c, *W(-tw * .62 + bx, T * .36), tw * 1.24, T * .3, 14)
        fill_ink(c, flat.darker(top, .9), lw * .9)
    elif st_ in ("blazer", "suit"):
        shirt = "f4f1ea"
        poly_path(c, [W(bx - 26, T + 14), W(bx + 26, T + 14), W(bx, T * .42)]); fill_ink(c, shirt, lw * .8)
        if C.get("tie_col"):
            poly_path(c, [W(bx - 7, T), W(bx + 7, T), W(bx + 10, T * .55), W(bx, T * .47), W(bx - 10, T * .55)])
            fill_ink(c, C["tie_col"], lw * .7)
        for sx in (-1, 1):
            poly_path(c, [W(bx + sx * 28, T + 10), W(bx + sx * 6, T * .4), W(bx + sx * 32, T * .68),
                          W(bx + sx * 50, T - 10)])
            fill_ink(c, flat.darker(top, .82), lw * .8)
        for k in range(2):
            ell_path(c, *W(bx + 10, T * .3 - k * 34), 4.5, 4.5); fill_ink(c, flat.darker(top, .6), 0)
    elif st_ == "uniform":
        rrect_path(c, *W(bx + tw * .2, T * .74), tw * .5, T * .25, 5); fill_ink(c, flat.darker(top, .93), lw * .8)
        ell_path(c, *W(bx + tw * .45, T * .63), 8, 8); fill_ink(c, C["accent"], lw * .7)
        line(c, [W(bx, T), W(bx, g["hem"])], flat.darker(top, .8), lw * .7)
    elif st_ == "saree":
        # pallu across the chest from the right hip to the left shoulder, with its border
        poly_path(c, [W(-tw * 1.2, T * .45), W(-tw * .45, T * .2), W(tw * .85, T + 14), W(tw * .2, T + 14)])
        fill_ink(c, C["accent"], lw * .8)
        line(c, [W(-tw * .45, T * .2), W(tw * .85, T + 14)], C["border"], 7)
    elif st_ == "tshirt" and C.get("print"):
        ell_path(c, *W(bx, T * .55), tw * .28, tw * .28); fill_ink(c, C["accent"], lw * .7)
    elif st_ == "dress":
        line(c, [W(-g["tb"] - 40, g["hem"] + 14), W(g["tb"] + 40, g["hem"] + 14)], C["accent"], 6)
    c.restore()
    # collar / neckline (over the torso outline)
    col = W(bx * .9, T + 6)
    c.save(); c.translate(*col); c.rotate(J["ang"])
    nw = 21 + C["sw"] * .05
    if st_ in ("shirt-tie", "shirt", "suit"):
        for sx in (-1, 1):
            poly_path(c, [(sx * 3, 8), (sx * nw * 1.1, -6), (sx * nw * .9, 16)]); fill_ink(c, "f8f5ee" if
                                                                                         st_ != "shirt" else
                                                                                         flat.lighter(top, .2), lw * .8)
    elif st_ in ("tshirt", "uniform", "dress", "hoodie"):
        c.move_to(-nw, -4); c.curve_to(-nw * .6, 18, nw * .6, 18, nw, -4); c.close_path()
        fill_ink(c, C["skin_d"], lw * .8)
        if st_ == "tshirt" or st_ == "uniform":
            c.move_to(-nw, -4); c.curve_to(-nw * .6, 18, nw * .6, 18, nw, -4)
            src(c, C["collar"]); c.set_line_width(5); c.stroke()
        if st_ == "uniform":
            for sx in (-1, 1):
                poly_path(c, [(sx * nw * .3, 10), (sx * nw * 1.25, -4), (sx * nw * 1.05, 18)])
                fill_ink(c, flat.lighter(top, .25), lw * .7)
    elif st_ in ("kurta",):
        c.move_to(-nw * .8, -4); c.curve_to(-nw * .5, 10, nw * .5, 10, nw * .8, -4); c.close_path()
        fill_ink(c, C["skin_d"], lw * .7)
    elif st_ == "saree":
        c.move_to(-nw * 1.1, -6); c.curve_to(-nw * .7, 22, nw * .7, 22, nw * 1.1, -6); c.close_path()
        fill_ink(c, C["skin_d"], lw * .7)
    c.restore()
    # accessories on the body
    acc = C["acc"]
    if "necklace" in acc:
        for k in range(7):
            q = (k - 3) / 3
            ell_path(c, *W(bx * .9 + q * 22, T - 2 - 18 * (1 - q * q)), 4.2, 4.2)
            fill_ink(c, acc["necklace"] or "e8b830", lw * .5)
    if "lanyard" in acc:
        line(c, [W(bx - 16, T + 4), W(bx, T * .45), W(bx + 16, T + 4)], acc["lanyard"] or "2b5fd9", 4)
        rrect_path(c, *W(bx - 14, T * .47), 28, 36, 4); fill_ink(c, "ffffff", lw * .6)
    if "dupatta" in acc:
        line(c, [W(-tw * .9, T - 10), W(bx, T * .55), W(tw * .9, T - 10)], acc["dupatta"] or "e84a8a", 16)
    return g


def draw_pelvis(c, C, J, lw):
    b = C["bottom"]
    if b in ("saree", "none"):
        return
    P, rt = J["P"], J["rt"]
    w = C["hipw"] * abs(J["ct"]) * .72 + C["thigh_w"] * .55
    col = C["bottom_col"] if b not in ("skirt",) else C["bottom_col"]
    top = 34 if C["top"] in ("shirt-tie", "suit") else 26
    poly_path(c, [_T(J, -w, top), _T(J, w, top), _T(J, w * .85, -16), _T(J, -w * .85, -16)])
    fill_ink(c, col, 0)


def draw_skirt(c, C, J, lw, light):
    """Saree / skirt drape from the waist to the ankles (legs hidden; only the feet show)."""
    b = C["bottom"]
    if b not in ("saree", "skirt"):
        return
    P = J["P"]
    xs = [J["ankle"][s][0] for s in "RL"]
    ay = max(J["ankle"][s][1] for s in "RL")
    wl = C["hipw"] * (.9 + .25 * abs(J["ct"])) + 14 + C["belly"] * 10
    if b == "saree":
        hem_y = ay + C["ankle_h"] * .2
        x0, x1 = min(xs) - 24, max(xs) + 24
    else:
        hem_y = lerp(J["knee"]["R"], J["ankle"]["R"], .15)[1]
        x0, x1 = min(xs) - 40, max(xs) + 40
    col = C["top_col"] if b == "saree" else C["bottom_col"]
    dark = flat.darker(col, .8)
    waist = _T(J, 0, C["torso"] * .36)
    if J.get("sit_w", 0.0) > .35:
        return _draw_skirt_seated(c, C, J, lw, light, col, dark, waist, wl, hem_y)

    def path():
        c.move_to(waist[0] - wl, waist[1])
        c.line_to(waist[0] + wl, waist[1])
        c.curve_to(waist[0] + wl + 6, (waist[1] + hem_y) / 2, x1 + 4, hem_y - 60, x1 + 6, hem_y)
        c.line_to(x0 - 6, hem_y)
        c.curve_to(x0 - 4, hem_y - 60, waist[0] - wl - 6, (waist[1] + hem_y) / 2, waist[0] - wl, waist[1])
        c.close_path()
    cel(c, path, col, dark, lw, light, C["hipw"] * .4)
    if b == "saree":
        c.save(); path(); c.clip()
        # pleats and border
        for k in range(3):
            xk = waist[0] + J["dirx"] * 10 + (k - 1) * 12
            line(c, [(xk, waist[1] + (hem_y - waist[1]) * .45), (xk + (k - 1) * 8, hem_y)], dark, lw * .8)
        c.rectangle(x0 - 20, hem_y - 16, x1 - x0 + 40, 16); src(c, C["border"]); c.fill()
        c.restore()


def _draw_skirt_seated(c, C, J, lw, light, col, dark, waist, wl, hem_y):
    """A saree / skirt on a seated figure: it drapes from the waist over the lap and the knees, then falls to the
    hem in front of the shins (S8 sit)."""
    d = J["dirx"]
    kn = max((J["knee"][s_] for s_ in "RL"), key=lambda p: p[0] * d)
    an = [J["ankle"][s_] for s_ in "RL"]
    ax_f = max(a[0] * d for a in an) * d
    ax_b = min(a[0] * d for a in an) * d
    tw = C["thigh_w"]
    seat = (J["P"][0] - d * tw * .9, J["P"][1] + tw * .55)
    b = C["bottom"]
    hem = hem_y if b == "saree" else kn[1] + (hem_y - kn[1]) * .2

    def path():
        c.move_to(waist[0] - d * wl, waist[1])
        c.line_to(waist[0] + d * wl * .7, waist[1])
        c.curve_to(kn[0] - d * tw * .4, kn[1] - tw * .9, kn[0] + d * tw * .2, kn[1] - tw * .75,
                   kn[0] + d * tw * .62, kn[1] - tw * .1)
        c.curve_to(kn[0] + d * tw * .75, kn[1] + tw * .6, ax_f + d * 22, hem - 50, ax_f + d * 26, hem)
        c.line_to(ax_b - d * 18, hem)
        c.curve_to(ax_b - d * 14, hem - 40, kn[0] - d * tw * .3, kn[1] + tw * .9, kn[0] - d * tw * .8, kn[1] + tw * .55)
        c.line_to(seat[0], seat[1])
        c.curve_to(seat[0] - d * tw * .3, seat[1] - tw * .4, waist[0] - d * wl * 1.1, waist[1] + tw,
                   waist[0] - d * wl, waist[1])
        c.close_path()
    cel(c, path, col, dark, lw, light, C["hipw"] * .4)
    if b == "saree":
        c.save(); path(); c.clip()
        for k in range(3):
            xk = ax_f - d * (10 + k * 14)
            line(c, [(kn[0] + d * tw * .3 - d * k * 10, kn[1] + tw * .3), (xk, hem)], dark, lw * .8)
        c.rectangle(min(ax_b, ax_f) - 40, hem - 16, abs(ax_f - ax_b) + 80, 16); src(c, C["border"]); c.fill()
        c.restore()


# ------------------------------------------------------------------ head, hair, face
def _hairline(C, J, low=0.0):
    rx, ry = C["head_rx"], C["head_ry"]
    sn = math.sin(J["ht"])
    pts = []
    for i in range(15):
        u = -1.15 + 2.3 * i / 14
        x = u * rx
        face = 1 - min(1.0, abs(u - sn) / 1.1)
        y = ry * (-.34 - .5 * face + low * face) + ry * .36 * max(0.0, -u * sn) * (1 - face)
        pts.append((x, y))
    return pts


def _cap(c, C, J, lw, col, low=0.0, grow=1.06, lift=0.0):
    rx, ry = C["head_rx"], C["head_ry"]
    pts = _hairline(C, J, low)

    def cap():
        c.move_to(*pts[0])
        for p in pts[1:]:
            c.line_to(*p)
        c.line_to(rx * 1.4, -ry * 1.6); c.line_to(-rx * 1.4, -ry * 1.6); c.close_path()

    def dome():
        ell_path(c, 0, -lift, rx * grow, ry * grow)
    c.save(); dome(); c.clip()
    cap(); src(c, col); c.fill()
    c.restore()
    c.save(); cap(); c.clip()
    dome(); src(c, INK); c.set_line_width(lw); c.stroke()
    c.restore()
    c.save(); ell_path(c, 0, 0, rx * .985, ry * .985); c.clip()
    poly_path(c, pts, close=False); src(c, INK); c.set_line_width(lw); c.set_line_join(1); c.stroke()
    c.restore()


def _hair_back(c, C, J, lw):
    st, col = C["hair"], C["hair_d"]
    rx, ry = C["head_rx"], C["head_ry"]
    sn = math.sin(J["ht"])
    back = -1 if sn > 0 else 1
    if st == "puff":
        ell_path(c, -sn * rx * .22, -ry * .42, rx * 1.16, ry * .78); fill_ink(c, C["hair_col"], lw)
    elif st == "long":
        c.move_to(-rx * 1.05, -ry * .3)
        c.curve_to(-rx * 1.25, ry * .7, -rx * 1.25, ry * 1.4, -rx * 1.0 + sn * 20, ry * 1.75)
        c.line_to(rx * 1.0 + sn * 20, ry * 1.75)
        c.curve_to(rx * 1.25, ry * 1.4, rx * 1.25, ry * .7, rx * 1.05, -ry * .3)
        c.curve_to(rx, -ry * 1.3, -rx, -ry * 1.3, -rx * 1.05, -ry * .3)
        c.close_path(); fill_ink(c, col, lw)
    elif st == "bun":
        bx = back * rx * .55 * abs(sn) - sn * 0
        ell_path(c, bx, -ry * (1.0 - .25 * abs(sn)), rx * .42, ry * .34); fill_ink(c, C["hair_col"], lw)
        line(c, [(bx - rx * .25, -ry * (1.0 - .25 * abs(sn)) + 6), (bx + rx * .2, -ry * (1.0 - .25 * abs(sn)) - 8)],
             col, lw)
    elif st == "ponytail":
        side = back if abs(sn) > .15 else 1
        px = side * rx * (.75 + .25 * abs(sn))
        c.move_to(px - side * 8, -ry * .55)
        c.curve_to(px + side * rx * .55, -ry * .3, px + side * rx * .5, ry * .8, px + side * rx * .1, ry * 1.25)
        c.curve_to(px - side * rx * .05, ry * .7, px - side * rx * .15, ry * .1, px - side * 8, -ry * .55)
        c.close_path(); fill_ink(c, C["hair_col"], lw)
        ell_path(c, px + side * 4, -ry * .5, 12, 9, .5); fill_ink(c, "e0485a", lw * .8)
    elif st == "braid":
        side = back if abs(sn) > .15 else 1
        for k in range(6):
            ell_path(c, side * rx * (.88 + .03 * k), -ry * .15 + k * ry * .3, rx * .2, ry * .19, .3 * (-1) ** k)
            fill_ink(c, C["hair_col"], lw)
    elif st == "hijab":
        c.move_to(-rx * 1.2, -ry * .1)
        c.curve_to(-rx * 1.3, ry * .9, -rx * 1.5, ry * 1.4, -rx * 1.45, ry * 1.8)
        c.line_to(rx * 1.45, ry * 1.8)
        c.curve_to(rx * 1.5, ry * 1.4, rx * 1.3, ry * .9, rx * 1.2, -ry * .1)
        c.curve_to(rx * 1.12, -ry * 1.4, -rx * 1.12, -ry * 1.4, -rx * 1.2, -ry * .1)
        c.close_path(); fill_ink(c, C.get("accent", col), lw)


def _hair_front(c, C, J, lw):
    st, col = C["hair"], C["hair_col"]
    rx, ry = C["head_rx"], C["head_ry"]
    sn = math.sin(J["ht"])
    if st in ("none", "bald", "hijab"):
        if st == "bald":
            ell_path(c, -rx * .3 - sn * rx * .2, -ry * .72, rx * .3, ry * .1, -.4); src(c, C["skin_l"]); c.fill()
        return
    if st == "bald-sides":
        for side in (-1, 1):
            a = J["ht"] + side * math.pi / 2
            x, dep = rx * math.sin(a), math.cos(a)
            if dep < -.3:
                continue
            for k in range(3):
                ell_path(c, x * .94, -ry * .32 + k * ry * .2, rx * .2, ry * .16)
                fill_ink(c, col, 0)
            c.save(); ell_path(c, 0, 0, rx, ry); c.clip()
            ell_path(c, x * .94, -ry * .14, rx * .22, ry * .38); src(c, col); c.fill()
            c.restore()
        ell_path(c, -rx * .35 - sn * rx * .2, -ry * .7, rx * .32, ry * .1, -.45); src(c, C["skin_l"]); c.fill()
        return
    if st == "buzz":
        _cap(c, C, J, lw * .6, mix(col, C["skin"], .35), low=.1, grow=1.0)
        return
    if st == "turban":
        ell_path(c, 0, -ry * .62, rx * 1.12, ry * .62); fill_ink(c, C.get("accent", "e8483a"), lw)
        for k in range(3):
            c.move_to(-rx * 1.0, -ry * (.4 + k * .22)); c.curve_to(0, -ry * (.75 + k * .22), rx * .5, -ry * (.9 + k * .1),
                                                                  rx * 1.0, -ry * (.55 + k * .25))
            src(c, flat.darker(C.get("accent", "e8483a"), .8)); c.set_line_width(lw); c.stroke()
        return
    low = {"short": .16, "messy": .06, "curly": .14, "side-part": .06, "spiky": 0.0, "puff": .04}.get(st, 0.0)
    _cap(c, C, J, lw, col, low=low, grow=1.07 if st != "short" else 1.09, lift=ry * .04 if st == "short" else 0)
    if st == "spiky":
        pts = []
        n = 13
        for i in range(n + 1):
            a = math.pi * 1.04 + math.pi * .92 * i / n
            spike = i % 2 == 1
            r = 1.2 + .06 * math.sin(i * 2.3) if spike else .99
            x = math.cos(a) * rx * r - (sn * rx * .24 if spike else 0)
            pts.append((x, math.sin(a) * ry * r))
        hl = _hairline(C, J, low)
        c.save(); ell_path(c, 0, 0, rx * 1.3, ry * 1.3); c.clip()
        poly_path(c, pts + [p for p in reversed(hl) if abs(p[0]) <= rx * 1.0], close=True); src(c, col); c.fill()
        c.restore()
        poly_path(c, pts, close=False); src(c, INK); c.set_line_width(lw); c.set_line_join(0); c.stroke()
        # front flick over the forehead
        fx = sn * rx * .55
        poly_path(c, [(fx - rx * .35, -ry * .62), (fx + rx * .1, -ry * .42), (fx + rx * .05, -ry * .7)])
        fill_ink(c, col, lw)
    elif st == "puff":
        # top wave of the puff, swept back
        c.move_to(-rx * .9 - sn * 8, -ry * .55)
        c.curve_to(-rx * .7, -ry * 1.25, rx * .6, -ry * 1.32, rx * .95 - sn * 8, -ry * .62)
        c.curve_to(rx * .5, -ry * .95, -rx * .3, -ry * .9, -rx * .9 - sn * 8, -ry * .55)
        c.close_path(); fill_ink(c, col, lw)
        line(c, [(-rx * .3 + sn * 20, -ry * 1.02), (rx * .35 + sn * 20, -ry * 1.08)], C["hair_d"], lw * 1.2)
    elif st == "messy":
        rng = random.Random(C["seed"])
        pts = []
        n = 11
        for i in range(n + 1):
            a = math.pi * 1.02 + math.pi * .96 * i / n
            r = (1.18 + rng.uniform(-.04, .06)) if i % 2 else 1.0
            pts.append((math.cos(a) * rx * r - sn * rx * .15 * (i % 2), math.sin(a) * ry * r))
        hl = [p for p in reversed(_hairline(C, J, low)) if abs(p[0]) <= rx * 1.0]
        c.save(); ell_path(c, 0, 0, rx * 1.3, ry * 1.3); c.clip()
        smooth_path(c, pts, close=False)
        for p in hl:
            c.line_to(*p)
        c.close_path(); src(c, col); c.fill()
        c.restore()
        smooth_path(c, pts, close=False); src(c, INK); c.set_line_width(lw); c.stroke()
        for k in range(2):
            x0 = sn * rx * .5 + (k - .5) * rx * .5
            poly_path(c, [(x0 - 12, -ry * .66), (x0 + 6, -ry * .42), (x0 + 10, -ry * .7)]); fill_ink(c, col, lw * .9)
    elif st == "curly":
        rng = random.Random(C["seed"])
        for k in range(13):
            a = math.pi * (.95 + 1.1 * k / 12)
            ell_path(c, math.cos(a) * rx * 1.02 - sn * 6, math.sin(a) * ry * 1.0 + ry * .06, rx * .26, ry * .22)
            fill_ink(c, col, lw)
    elif st == "side-part":
        px = rx * (.35 - sn * .4)
        c.move_to(px, -ry * .98)
        c.curve_to(px - rx * .9, -ry * 1.12, -rx * 1.1, -ry * .7, -rx * 1.02, -ry * .25)
        c.curve_to(-rx * .7, -ry * .62, px - rx * .3, -ry * .55, px + rx * .2, -ry * .62)
        c.close_path(); fill_ink(c, col, lw)
        line(c, [(px, -ry * .98), (px + rx * .1, -ry * .7)], C["hair_d"], lw)
    elif st in ("bun", "ponytail", "braid", "long"):
        # centre parting: runs down the head's centre line, which moves round the skull as the head turns (it
        # stays on the hair cap, never above the outline, and stops short of the hairline: it never reaches the
        # forehead)
        c.save(); ell_path(c, 0, 0, rx * .98, ry * .98); c.clip()
        hl = _hairline(C, J, 0.0)
        c.move_to(hl[0][0], hl[0][1] - lw * 2.2)
        for x_, y_ in hl[1:]:
            c.line_to(x_, y_ - lw * 2.2)
        c.line_to(rx * 1.4, -ry * 1.6); c.line_to(-rx * 1.4, -ry * 1.6); c.close_path(); c.clip()
        line(c, [(sn * rx * .2, -ry * .97), (sn * rx * .62, -ry * .72)], C["hair_d"], lw)
        c.restore()
        if st == "long":
            for sx in (-1, 1):
                a = J["ht"] + sx * math.pi / 2
                if math.cos(a) > -.2:
                    x = rx * math.sin(a)
                    c.move_to(x * .92, -ry * .5)
                    c.curve_to(x * 1.12, ry * .2, x * 1.08, ry * .6, x * .98, ry * .9)
                    c.line_to(x * .86, ry * .4); c.close_path(); fill_ink(c, col, lw)


def _ears(c, C, J, lw, front):
    rx, ry = C["head_rx"], C["head_ry"]
    ht = J["ht"]
    s = C["hs"]
    if C["hair"] in ("hijab", "long") and not front:
        return
    for side in (-1, 1):
        a = ht + side * math.pi / 2
        x, dep = rx * math.sin(a), math.cos(a)
        if dep < -.25:
            continue
        inner = abs(x) <= rx * .8
        if front != inner:
            continue
        if inner:
            ell_path(c, x, 8 * s, 10 * s, 17 * s); fill_ink(c, C["skin"], lw)
            ell_path(c, x, 9 * s, 4 * s, 8 * s); src(c, C["skin_d"]); c.fill()
        else:
            ell_path(c, x * 1.0, 8 * s, 13 * s, 19 * s); fill_ink(c, C["skin"], lw)
            ell_path(c, x * 1.02, 9 * s, 5.5 * s, 10 * s); src(c, C["skin_d"]); c.fill()
        if "earrings" in C["acc"] and C["hair"] != "hijab":
            col = C["acc"]["earrings"] or "e8b830"
            ell_path(c, x * (1.0 if not inner else 1.0), 26 * s, 5 * s, 5 * s); fill_ink(c, col, lw * .6)
            ell_path(c, x, 37 * s, 6 * s, 8 * s); fill_ink(c, col, lw * .6)


def head_path_fn(c, C):
    from .figures import head_path
    shape = C["face_shape"]
    rx, ry = C["head_rx"], C["head_ry"]
    return lambda: head_path(c, "oval" if shape == "round" else shape, rx, ry)


def draw_head(c, C, J, pose, lw, light, features=True, rim_col=None):
    if C.get("detail") == "high" and features:
        from . import hd
        return hd.draw_head(c, C, J, pose, lw, light, rim_col=rim_col)
    rx, ry = C["head_rx"], C["head_ry"]
    ht = J["ht"]
    sn = math.sin(ht)
    c.save(); c.translate(*J["head"]); c.rotate(J["head_rot"])
    # light in head space (the head is only slightly rotated)
    lv = light
    if features:
        _hair_back(c, C, J, lw)
    _ears(c, C, J, lw, front=False)
    # profile nose bump (drawn before the head so the head covers its inner half)
    if features and abs(sn) > .55 and C["kind"] == "human":
        nx = rx * .98 * sn
        ell_path(c, nx + sn * 6, 12 * C["hs"], 11 * C["hs"], 12 * C["hs"]); fill_ink(c, C["skin"], lw)
    hp = head_path_fn(c, C)
    cel(c, hp, C["skin"], C["skin_d"], lw, lv, rx * .2)
    if rim_col:
        rim(c, hp, rim_col, lv, 4.5)
    if C["wrinkles"] and features:
        for k in range(2):
            curve(c, (-rx * .35 + sn * rx * .4, -ry * .52 + k * 11), (sn * rx * .4, -ry * .58 + k * 11),
                  (rx * .35 + sn * rx * .4, -ry * .52 + k * 11), C["skin_d"], lw * .8)
    _ears(c, C, J, lw, front=True)
    if features:
        _hair_front(c, C, J, lw)
        _face(c, C, J, pose, lw)
        if "cap" in C["acc"]:
            col = C["acc"]["cap"] or "d63a3a"
            c.move_to(-rx * 1.05, -ry * .38); c.curve_to(-rx * 1.05, -ry * 1.3, rx * 1.05, -ry * 1.3, rx * 1.05, -ry * .38)
            c.close_path(); fill_ink(c, col, lw)
            ell_path(c, sn * rx * .6 + rx * .2, -ry * .42, rx * .8, ry * .12); fill_ink(c, flat.darker(col, .8), lw)
    c.restore()


def _eye_target(C, J, pose):
    """Unit vector (head space) the pupils point to."""
    e = pose["expr"]
    look = pose.get("look")
    ht = J["ht"]
    if look is None:
        v = (math.sin(ht) * .85, .05)
    else:
        ew = (J["head"][0] + C["head_rx"] * .6 * math.sin(ht), J["head"][1] - 6)
        v = (look[0] - ew[0], look[1] - ew[1])
    if e.get("glance"):
        g = e["glance"] * (1 if (math.sin(ht) if abs(math.sin(ht)) > .1 else 1) > 0 else -1)
        v = (v[0] * .3 + g * 3, v[1] * .3)
    n = math.hypot(*v)
    if n < 1e-6:
        return (0.0, 0.0)
    k = 1.0 if look is not None or abs(v[0]) > .2 else n
    return (v[0] / n * k, v[1] / n * k)


PITCH_SHIFT = .09      # S7 head pitch hp (+1 = looking up): the features move up by this share of the head's ry
PITCH_ROLL = .12       # and the head rolls chin-up by this much (radians) towards the side it faces
PUPIL_MIN_X = .5       # S7: an aimed pupil travels at least this share of the eye white's half width (it may
PUPIL_MIN_Y = .4       # tuck into the corner, clipped by the white) and of its half height, so the direction holds


FIT_PAD = 4.5          # the mouth line keeps this many units inside the head outline (both inks: lw <= 4, k >= .55)
FIT_QMIN = .7          # a turned mouth may narrow to this share of its width (its outer half foreshortened)
FIT_SLIDE = .3         # ... and slide in by this share of its offset from the face's centre line
FIT_VMIN = .72         # a mouth too tall for the jaw (a kid's shocked O) may squash to this share of its height
FIT_PITCH_Q = .08      # the head pitch's feature shift may narrow the mouth by this much more than the level head
FIT_PITCH_V = .05      # ... squash it by this much more
FIT_PITCH_SLIDE = .1   # ... and slide it in by this much more (share of the offset); past that the shift stops


def face_shift(C, pose, J=None):
    """Vertical offset (head space) of the facial features for the head pitch. With J (the head turn) the shift is
    the largest share of the asked one that keeps the mouth inside the head outline (face_fit)."""
    if J is not None and C["kind"] == "human":
        return face_fit(C, J, pose)["sh"]
    return -float(pose.get("hp", 0.0) or 0.0) * C["head_ry"] * PITCH_SHIFT


# ---- S7 face fit: the features ride on the head; the mouth never leaves the jaw
_SPANS = {}
_FITS = {}


def head_spans(C):
    """(ys, xl, xr): the head outline's left / right x per row (head space, 0.5-unit rows, numpy; nan outside the
    head), from the path the head is drawn with (head_path_fn). Cached per shape and size."""
    import numpy as np
    key = (C["face_shape"], round(C["head_rx"], 4), round(C["head_ry"], 4))
    sp = _SPANS.get(key)
    if sp is not None:
        return sp
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    c = cairo.Context(surf)
    c.set_tolerance(.02)
    head_path_fn(c, C)()
    segs, cur, start = [], None, None
    for kind, pts in c.copy_path_flat():
        if kind == cairo.PATH_MOVE_TO:
            cur = start = pts
        elif kind == cairo.PATH_LINE_TO:
            segs.append((cur, pts))
            cur = pts
        elif kind == cairo.PATH_CLOSE_PATH and cur is not None and start is not None:
            segs.append((cur, start))
            cur = start
    S = np.array([(p0[0], p0[1], p1[0], p1[1]) for p0, p1 in segs], float)
    top = math.ceil(max(abs(S[:, 1]).max(), abs(S[:, 3]).max())) + 2
    ys = np.arange(-top, top + .25, .5)
    xl = np.full(len(ys), np.nan)
    xr = np.full(len(ys), np.nan)
    ay, by_ = S[:, 1][None, :], S[:, 3][None, :]
    Y = ys[:, None]
    hit = ((ay <= Y) & (Y < by_)) | ((by_ <= Y) & (Y < ay))
    with np.errstate(divide="ignore", invalid="ignore"):
        X = S[:, 0][None, :] + (Y - ay) * (S[:, 2] - S[:, 0])[None, :] / (by_ - ay)
    X = np.where(hit, X, np.nan)
    n = hit.sum(axis=1)
    ok = n >= 2
    xl[ok] = np.nanmin(X[ok], axis=1)
    xr[ok] = np.nanmax(X[ok], axis=1)
    sp = (ys, xl, xr)
    _SPANS[key] = sp
    return sp


def head_span_np(C, y, pad=0.0):
    """Left / right x arrays of the head outline at rows y (numpy array, head space), inset by pad (the rows pad above
    and below must hold the point too); nan outside the head."""
    import numpy as np
    ys, xl, xr = head_spans(C)
    y = np.asarray(y, float)
    lo = hi = None
    for d in ((-pad, 0.0, pad) if pad else (0.0,)):
        l_ = np.interp(y + d, ys, xl, left=np.nan, right=np.nan)
        r_ = np.interp(y + d, ys, xr, left=np.nan, right=np.nan)
        lo = l_ if lo is None else np.maximum(lo, l_)          # nan (outside the head) propagates
        hi = r_ if hi is None else np.minimum(hi, r_)
    return lo + pad, hi - pad


def head_span(C, y, pad=0.0):
    """(left, right) x of the head outline at row y (head space), inset by pad; None outside the head."""
    lo, hi = head_span_np(C, [y], pad)
    lo, hi = float(lo[0]), float(hi[0])
    if math.isnan(lo) or math.isnan(hi) or lo > hi:
        return None
    return lo, hi


def _bez(p0, p1, p2, p3, n=8):
    out = []
    for k in range(n + 1):
        u = k / n
        a, b, c_, d = (1 - u) ** 3, 3 * u * (1 - u) ** 2, 3 * u * u * (1 - u), u ** 3
        out.append((a * p0[0] + b * p1[0] + c_ * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c_ * p2[1] + d * p3[1]))
    return out


def _ell(x, y, a, b, n=20):
    return [(x + a * math.cos(TAU * k / n), y + b * math.sin(TAU * k / n)) for k in range(n)]


# S11 lip sync: the drawn shape for an audio mouth shape (engine/lipsync.py), per expression group
VIS_SHAPES = ("closed", "small", "wide", "round")
VIS_WIDE = {"happy": "grin", "laugh": "grin", "evil": "grin", "angry": "shout"}
VIS_SMALL = {"angry": "teeth"}


def mouth_shape(e, m, vis=None):
    """The mouth shape _mouth draws for expression e at talk level m. vis: the lip-sync shape (closed, small, wide,
    round) or None (the talk level alone decides, as before S11)."""
    if vis is not None:
        if vis == "closed" or m <= .02:
            return LISTEN_MOUTH.get(e["mouth"], e["mouth"])       # lips together, the mood's closed line
        if vis == "wide":
            return VIS_WIDE.get(e["name"], "wide")
        if vis == "small":
            return VIS_SMALL.get(e["name"], "small")
        return "round"
    shape = e["mouth"]
    if m > .08:
        if e["name"] in ("shocked", "scared"):
            shape = "round"
        elif e["name"] in ("happy", "laugh", "evil"):
            shape = "grin"
        elif e["name"] == "angry":
            shape = "shout"
        else:
            shape = "wide" if m > .5 else "small"
    return shape


def mouth_outline(C, pose, x, y, w, m, v=1.0):
    """Points on the outline of the mouth _mouth draws at (x, y) with width factor w, height factor v and talk level
    m (head space, the ink's width not included): the face fit keeps them inside the head."""
    e = pose["expr"]
    s = C["hs"] * v
    shape = mouth_shape(e, m, pose.get("vis"))
    smile = e["smile"]
    if shape in ("closed", "flat"):
        k = smile * 10 * s if shape == "closed" else 0
        return _bez((x - 17 * w, y - k * .4), (x - 6 * w, y + k), (x + 6 * w, y + k), (x + 17 * w, y - k * .4))
    if shape == "smirk":
        sd = 1 if math.sin(pose.get("ht", 0) * 1.1) >= 0 else -1
        return _bez((x - sd * 16 * w, y + 2 * s), (x - sd * 4 * w, y + 6 * s), (x + sd * 8 * w, y + 4 * s),
                    (x + sd * 19 * w, y - 8 * s))
    if shape == "crooked":
        return [(x - 14 * w, y + 2 * s), (x - 2 * w, y + 4 * s), (x + 14 * w, y - 3 * s)]
    if shape == "pursed":
        return _bez((x - 9 * w, y + 1 * s), (x - 3 * w, y + 3.5 * s), (x + 3 * w, y + 3.5 * s), (x + 9 * w, y + 1 * s))
    if shape == "forced":
        return [(x - 20 * w, y - 8 * s), (x + 20 * w, y - 8 * s), (x - 20 * w, y + 6 * s), (x + 20 * w, y + 6 * s)]
    if shape == "wavy":
        return [(x - 18 * w, y - 3.2 * s), (x + 18 * w, y - 3.2 * s), (x - 18 * w, y + 4.2 * s),
                (x + 18 * w, y + 4.2 * s)]
    if shape == "small-side":
        return _ell(x + 6 * w, y + 2, 7 * w, 5 * s)
    if shape == "teeth":
        return [(x - 16 * w, y - 6 * s), (x + 16 * w, y - 6 * s), (x - 16 * w, y + 7 * s), (x + 16 * w, y + 7 * s)]
    if shape == "tongue":
        return _bez((x - 14 * w, y), (x, y + 6 * s), (x, y + 6 * s), (x + 14 * w, y)) + \
            _ell(x + 4 * w, y + 9 * s, 7 * w, 9 * s)
    if shape == "grin":
        op = .6 + .6 * max(m, .3) if m > .08 else .8
        rx_, ry_ = 21 * w, 15 * s * op
        return _bez((x - rx_, y - 4 * s), (x - rx_ * .5, y - 7 * s), (x + rx_ * .5, y - 7 * s), (x + rx_, y - 4 * s)) + \
            _bez((x + rx_, y - 4 * s), (x + rx_ * .9, y + ry_ * 1.3), (x - rx_ * .9, y + ry_ * 1.3), (x - rx_, y - 4 * s))
    if shape == "shock":
        rx_, ry_, yy = 13 * w, 22 * s, y + 8 * s
    elif shape == "small":
        rx_, ry_, yy = _small_dims(pose.get("vis"), w, m, s, y)
    elif shape == "round":
        rx_, ry_, yy = _round_dims(pose.get("vis"), w, m, s, y)
    elif shape == "shout":
        rx_, ry_, yy = 22 * w, (10 + 10 * m) * s, y + 5 * s
    else:
        rx_, ry_, yy = 21 * w, (9 + 9 * m) * s, y + 4 * s
    return _ell(x, yy, rx_, ry_)


# the lip-sync round O: narrower than small and wide, never lower or taller than the wide mouth (the face fit then
# keeps the same room for it); before S11 talk-level rounds (shocked, scared) used 11 x (11 + 8m) at +6
ROUND_RX, ROUND_RY0, ROUND_RY1, ROUND_DY = 9.5, 9.0, 8.0, 5.0


SMALL_RX, SMALL_RY0, SMALL_RY1 = 12.0, 4.0, 4.0     # the lip-sync small mouth: a flat slit-oval (never an O)


def _small_dims(vis, w, m, s, y):
    """(rx, ry, centre y) of the small mouth: flatter for a lip-sync viseme (S11: it must read apart from the round
    O at any openness), else the older talk-level small."""
    if vis is not None:
        return SMALL_RX * w, (SMALL_RY0 + SMALL_RY1 * m) * s, y + 3 * s
    return 11 * w, (5 + 6 * m) * s, y + 3 * s


def _round_dims(vis, w, m, s, y):
    """(rx, ry, centre y) of the round mouth: the lip-sync O (S11) for a viseme, else the older talk-level round."""
    if vis is not None:
        return ROUND_RX * w, (ROUND_RY0 + ROUND_RY1 * m) * s, y + ROUND_DY * s
    return 11 * w, (11 + 8 * m) * s, y + 6 * s


def mouth_place(C, J):
    """Unfitted mouth centre and width factor (head space): on the face's centre line, turned with the head."""
    ht = J["ht"]
    s = C["hs"]
    return C["head_rx"] * .9 * math.sin(ht), 44 * s, (.55 + .45 * math.cos(ht)) * s


def face_fit(C, J, pose):
    """S7 face fit -> {sh, mx, my, mw, mv, q}: the head pitch's feature shift, the mouth's place, width factor mw and
    height factor mv, so that the mouth (at every talk level of the current expression, so it never jitters with
    the speech) stays FIT_PAD inside the head outline. In order of preference:
    * the mouth keeps its place (on the face's centre line), its width and its height;
    * on a turned head, where the jaw narrows, the mouth's outer half is foreshortened: it narrows about its inner
      corner (q down to FIT_QMIN), then slides in towards the centre line by up to FIT_SLIDE of its turn offset (the
      face wraps round the head); a mouth too tall for the jaw squashes (down to FIT_VMIN);
    * looking down moves the features down only as far as the jaw then allows (a little more narrowing / squash /
      slide than the level head needs: FIT_PITCH_*); the rest of the pitch is carried by the head's roll and the
      aimed eyes.
    If the mouth cannot fit at all within those limits, it takes the narrowest, flattest shape and slides in as far
    as needed (never past the centre line)."""
    e = pose["expr"]
    hp = float(pose.get("hp", 0.0) or 0.0)
    sh_req = round(-hp * C["head_ry"] * PITCH_SHIFT, 2)
    ht_k = round(J["ht"], 3)
    sd = math.sin(pose.get("ht", 0) * 1.1) >= 0
    key = (C["face_shape"], round(C["head_rx"], 3), round(C["head_ry"], 3), C["hs"], e["name"], e["mouth"],
           e["smile"], ht_k, sh_req, sd)
    r = _FITS.get(key)
    if r is None:
        r = _face_fit(C, dict(pose, ht=(.5 if sd else -.5)), ht_k, sh_req)
        if len(_FITS) > 20000:
            _FITS.clear()
        _FITS[key] = r
    mx0, my, mw = mouth_place(C, J)
    a, slide, q, xin, v = r
    # the fit was made at the rounded turn and pitch; the shift and the slide are applied as shares of the exact ones
    return {"sh": -hp * C["head_ry"] * PITCH_SHIFT * a, "mx": mx0 * (1 - slide) + (1 - q) * xin, "my": my, "mw": mw * q, "mv": v, "q": q}


def _face_fit(C, pose, ht, sh_req):
    """-> (a, slide, q, xin, v): the fit for head turn ht (see face_fit). a: the share of the asked feature shift
    sh_req the mouth allows; slide: the inward slide as a share of the
    mouth's offset from the centre line; xin: the inner corner relative to the mouth centre (the narrowing keeps it:
    mx = mx0 * (1 - slide) + (1 - q) * xin); v: the height factor."""
    import numpy as np
    mx0, my, mw = mouth_place(C, {"ht": ht})
    side = -1.0 if mx0 < -1e-6 else (1.0 if mx0 > 1e-6 else 0.0)        # the jaw side the mouth is turned to
    off = abs(mx0)
    P = {}

    def pts(v):
        if v not in P:
            # every shape the mouth can take with this expression: the talk level's shapes and the lip-sync shapes
            # (S11), each fully closed and fully open, so the fit never changes while the character speaks
            o = []
            for vs in (None,) + VIS_SHAPES:
                pv = dict(pose, vis=vs)
                o += mouth_outline(C, pv, 0.0, 0.0, mw, 0.0, v) + mouth_outline(C, pv, 0.0, 0.0, mw, 1.0, v)
            a = np.array(o)
            xin_ = (a[:, 0].max() if side < 0 else a[:, 0].min()) if side else 0.0
            P[v] = (a[:, 0], a[:, 1], xin_)
        return P[v]

    def need(shv, q, v):
        """The inward slide (head units, >= 0) the mouth (q, v) needs at shift shv; None: no slide fits."""
        px, py, xin_ = pts(v)
        lo_, hi_ = head_span_np(C, my + py + shv, FIT_PAD)
        if np.isnan(lo_).any() or np.isnan(hi_).any():
            return None
        x = mx0 + xin_ + (px - xin_) * q
        lo, hi = float((lo_ - x).max()), float((hi_ - x).min())
        if lo > hi:
            return None
        if lo <= 0.0 <= hi:
            return 0.0
        if side == 0:
            return None
        d = lo if side < 0 else -hi                 # the inward move that just clears the outline
        return d if d > 0 else None

    def solve_q(shv, smax, qmin, v):
        """Widest q (>= qmin) whose needed slide is within smax -> (q, slide) or None."""
        s0 = need(shv, 1.0, v)
        if s0 is not None and s0 <= smax:
            return 1.0, s0
        sq = need(shv, qmin, v)
        if sq is None or sq > smax:
            return None
        lo, hi = qmin, 1.0
        for _ in range(6):
            mid = (lo + hi) / 2
            t_ = need(shv, mid, v)
            if t_ is not None and t_ <= smax:
                lo = mid
            else:
                hi = mid
        return lo, need(shv, lo, v)

    def solve(shv, smax, qmin, vmin):
        """Tallest v (>= vmin), then widest q -> (v, q, slide) or None."""
        g = solve_q(shv, smax, qmin, 1.0)
        if g is not None:
            return (1.0,) + g
        if solve_q(shv, smax, qmin, vmin) is None:
            return None
        lo, hi = vmin, 1.0
        for _ in range(6):
            mid = round((lo + hi) / 2, 4)
            if solve_q(shv, smax, qmin, mid) is not None:
                lo = mid
            else:
                hi = mid
        return (lo,) + solve_q(shv, smax, qmin, lo)
    lim = FIT_SLIDE * off + .5
    level = solve(0.0, lim, FIT_QMIN, FIT_VMIN)          # the level head's fit (the turn alone)
    if level is None:
        sl = need(0.0, FIT_QMIN, FIT_VMIN)
        sl = off if sl is None else min(sl, off)
        return (0.0, sl / off if off > 1e-9 else 0.0, FIT_QMIN, pts(FIT_VMIN)[2], FIT_VMIN)
    v0, q0, s0 = level
    qmin = max(FIT_QMIN, q0 - FIT_PITCH_Q)
    vmin = max(FIT_VMIN, v0 - FIT_PITCH_V)
    smax = min(lim, s0 + FIT_PITCH_SLIDE * off + .5)
    a, got = 1.0, None
    if sh_req:
        got = solve(sh_req, smax, qmin, vmin)
        if got is None:
            a, b, got = 0.0, 1.0, level
            for _ in range(7):
                mid = (a + b) / 2
                t_ = solve(sh_req * mid, smax, qmin, vmin)
                if t_ is not None:
                    a, got = mid, t_
                else:
                    b = mid
    v, q, slide = got or level
    return (a, slide / off if off > 1e-9 else 0.0, q, pts(v)[2], v)


def _rot(v, a):
    ca, sa = math.cos(a), math.sin(a)
    return (v[0] * ca - v[1] * sa, v[0] * sa + v[1] * ca)


def aim_pupil(ex, ey, a, b, u):
    """Pupil centre aimed along unit direction u from the eye centre (ex, ey): the farthest point along u inside the
    travel ellipse (half axes a, b). The offset keeps u's direction exactly (S7: eyeline angle)."""
    n = math.hypot(u[0], u[1])
    if n < 1e-9 or a <= 0 or b <= 0:
        return ex, ey
    ux, uy = u[0] / n, u[1] / n
    r = 1.0 / math.sqrt((ux / a) ** 2 + (uy / b) ** 2)
    return ex + ux * r, ey + uy * r


def eye_state(C, J, pose):
    """Every visible eye of a face drawn by _face (head space, y down, before the pitch shift `shift`): side, centre
    (ex, ey), white half axes (erx, ery, ery2: drawn height), pupil radius pr and centre (px, py), how it is drawn
    (`mode`: open | heart | closed | smile | x), whether the pupil was aimed at a look point (`aimed`) and the
    centre and pupil in world units (`wc`, `wp`). The drawing and the telemetry (S7 eyeline gate) both use this."""
    rx = C["head_rx"]
    ht = J["ht"]
    s = C["hs"]
    e = pose["expr"]
    t = pose.get("t", 0.0)
    blink = pose.get("blink", 0.0)
    eo = e["open"] * (1 - blink)
    eyes = e.get("eyes")
    es = 1.15 if C["kind"] == "creature" else C["eye_scale"]
    look = pose.get("look")
    vx, vy = _eye_target(C, J, pose)
    sh = face_shift(C, pose, J)
    hx_, hy_ = J["head"]
    hr_ = J.get("head_rot", 0.0)
    out = []
    for side in (-1, 1):
        a = ht + side * .42
        dep = math.cos(a)
        if dep < .15:
            continue
        ex = rx * .98 * math.sin(a)
        ey = -1 * s
        wf = .45 + .55 * dep
        erx, ery = 13.5 * s * wf * es, 17 * s * es
        ery2 = ery * min(1.45, max(eo, .2) if eo > 1 else 1.0)
        pr = 7.5 * s * e["pupil"] * min(1.0, es)
        mode = "smile" if eyes == "smile" else "x" if eyes == "x" else "closed" if eo < .15 else \
            "heart" if eyes == "heart" else "open"
        aimed = look is not None and not e.get("glance")
        prx, pry = pr * min(1, wf + .2), pr
        if aimed:
            # S7: this eye's own line to the look point, in head space (the face is drawn rotated by head_rot). The
            # pupil travels at least PUPIL_MIN of the white; on a narrow (far, turned) eye it gets narrower instead of
            # being cut by the white, so the visible pupil sits exactly on the eyeline
            wc = _rot((ex, ey + sh), hr_)
            v = _rot((look[0] - (hx_ + wc[0]), look[1] - (hy_ + wc[1])), -hr_)
            ta = max(erx - pr * .95, erx * PUPIL_MIN_X)
            tb = max(ery2 - pr * 1.15, ery2 * PUPIL_MIN_Y)
            prx = min(prx, (erx - ta) * .97)
            pry = min(pry, (ery2 - tb) * .97)
            px, py = aim_pupil(ex, ey, ta, tb, v)
            if e["name"] == "scared":           # the scared tremor runs along the eyeline (keeps its direction)
                q = 1.0 - .1 * (.5 + .5 * math.sin(t * 31))
                px, py = ex + (px - ex) * q, ey + (py - ey) * q
        else:
            px = ex + vx * max(0.0, erx - pr * .95)
            py = ey + vy * max(0.0, ery2 - pr * 1.15)
            if e["name"] == "scared":
                px += 1.2 * math.sin(t * 31)
        wc = _rot((ex, ey + sh), hr_)
        wp = _rot((px, py + sh), hr_)
        out.append(dict(side=side, a=a, dep=dep, ex=ex, ey=ey, wf=wf, erx=erx, ery=ery, ery2=ery2, pr=pr, prx=prx,
                        pry=pry, px=px,
                        py=py, mode=mode, aimed=aimed, eo=eo, wc=(hx_ + wc[0], hy_ + wc[1]),
                        wp=(hx_ + wp[0], hy_ + wp[1])))
    return out


def eye_points(C, J, pose):
    """World (rig units) eye centres and pupil centres of a character for telemetry: [{c, p, mode, aimed, lid}]
    (lid: share of the eye white a lid covers). Humans and the ghost; the dog via dog_eye_points."""
    if C["kind"] == "animal":
        return dog_eye_points(C, pose)
    if C["kind"] == "creature":
        C2, J2 = _ghost_face(C, pose)
        st_ = eye_state(C2, J2, pose)
    elif C.get("detail") == "high":
        from . import hd
        st_ = hd.eye_state(C, J, pose)      # G15: the detail-tier head's own eyes
    else:
        st_ = eye_state(C, J, pose)
    ang = pose["expr"].get("eyes") == "angry"      # the angry slant lid covers the white's top
    return [{"c": q["wc"], "p": q["wp"], "mode": q["mode"], "aimed": q["aimed"], "r": (q["erx"], q["ery2"]),
             "lid": max(.45 if ang else 0.0, round((1 - q["eo"] / .8) * .95, 3) if q["eo"] < .8 else 0.0)}
            for q in st_]


def _face(c, C, J, pose, lw):
    rx, ry = C["head_rx"], C["head_ry"]
    ht = J["ht"]
    sn = math.sin(ht)
    s = C["hs"]
    e = pose["expr"]
    t = pose.get("t", 0.0)
    acc = C["acc"]
    blink = pose.get("blink", 0.0)
    eo = e["open"] * (1 - blink)
    eyes = e.get("eyes")
    if C["kind"] == "creature":
        es = 1.15
    else:
        es = C["eye_scale"]
    face_c = rx * math.sin(ht)
    fit = face_fit(C, J, pose) if C["kind"] == "human" else None
    sh = fit["sh"] if fit else face_shift(C, pose)
    if sh:
        c.save(); c.translate(0, sh)
    for q in eye_state(C, J, pose):
        side, a, dep, ex, ey, wf = q["side"], q["a"], q["dep"], q["ex"], q["ey"], q["wf"]
        erx, ery = q["erx"], q["ery"]
        inner_left = ex > face_c       # this eye's inner corner is on its left (screen)
        if eyes == "smile" or (eyes is None and False):
            curve(c, (ex - erx, ey + 4 * s), (ex, ey - ery * 1.05), (ex + erx, ey + 4 * s), INK, lw * 1.25)
        elif eyes == "x":
            for d_ in (-1, 1):
                line(c, [(ex - erx * .8, ey - ery * .6 * d_), (ex + erx * .8, ey + ery * .6 * d_)], INK, lw * 1.2)
        elif eo < .15:
            curve(c, (ex - erx, ey + 2), (ex, ey + 7 * s), (ex + erx, ey + 2), INK, lw * 1.1)
        else:
            ery2 = q["ery2"]
            ell_path(c, ex, ey, erx * (1.06 if eo > 1.2 else 1.0), ery2); fill_ink(c, "ffffff", lw * .9)
            pr, px, py = q["pr"], q["px"], q["py"]
            if q["aimed"]:              # an aimed pupil may tuck into the corner: the white clips it
                c.save(); ell_path(c, ex, ey, erx * (1.06 if eo > 1.2 else 1.0), ery2); c.clip()
            if eyes == "heart":
                c.save(); c.translate(px, py); c.scale(pr * .11, pr * .11)
                c.move_to(0, 12); c.curve_to(-22, -2, -14, -22, 0, -10); c.curve_to(14, -22, 22, -2, 0, 12)
                c.restore(); src(c, "e53950"); c.fill()
            else:
                ell_path(c, px, py, q["prx"], q["pry"]); src(c, "1a0f12"); c.fill()
                hk = min(1.0, q["pry"] / pr) if pr > 0 else 1.0       # a narrowed pupil keeps its highlight inside
                ell_path(c, px - 2.4 * s * hk, py - 3 * s * hk, 2.2 * s * max(.6, e["pupil"]) * hk,
                         2.2 * s * max(.6, e["pupil"]) * hk)
                src(c, "ffffff"); c.fill()
            if q["aimed"]:
                c.restore()
            # lids: half-closed (smug, sad, suspicious) and angry slant
            lid = 0.0
            if eo < .8:
                lid = (1 - eo / .8) * .95
            c.save(); ell_path(c, ex, ey, erx, ery2); c.clip()
            if lid > 0:
                yl = ey - ery2 + ery2 * 2 * lid
                c.rectangle(ex - erx - 2, ey - ery2 - 2, erx * 2 + 4, yl - (ey - ery2) + 2)
                src(c, C["skin_d"]); c.fill()
                line(c, [(ex - erx - 2, yl), (ex + erx + 2, yl)], INK, lw * .9)
            if eyes == "angry":
                hi = ey - ery2 * .1
                lo = ey - ery2 - 2
                pin = (ex - erx - 2, hi) if inner_left else (ex + erx + 2, hi)
                pout = (ex + erx + 2, lo) if inner_left else (ex - erx - 2, lo)
                poly_path(c, [pin, pout, (pout[0], ey - ery2 - 20), (pin[0], ey - ery2 - 20)])
                src(c, C["skin_d"]); c.fill()
                line(c, [pin, pout], INK, lw * .9)
            c.restore()
            if C["lashes"] and lid < .3:
                outer = -1 if inner_left else 1
                for k in range(2):
                    bx = ex + outer * erx * (.7 + .2 * k)
                    by = ey - ery2 * (.72 - .3 * k)
                    line(c, [(bx, by), (bx + outer * 6 * s, by - 5 * s)], INK, lw * .8)
        # brows
        if C.get("brow_w", 8) > 0 and C["kind"] != "animal":
            raise_ = e["brow"] + (e.get("asym", 0.0) if side == (1 if sn >= 0 else -1) else 0.0)
            by = ey - 23 * s * es - raise_ * 9 * s - (ery * .3 if eo > 1.2 else 0)
            bt = e["tilt"]
            bx0, bx1 = ex - erx * 1.15, ex + erx * 1.15
            y_in, y_out = by - bt * 7 * s, by + bt * 3 * s
            if inner_left:
                pts = [(bx0, y_in), (bx1, y_out)]
            else:
                pts = [(bx0, y_out), (bx1, y_in)]
            human = C["kind"] == "human"
            if human:
                # a brow over a turned head's far eye wraps round the head: its ends stay inside the outline
                bp = C["brow_w"] * s * .5 + lw
                pts = [(min(max(x_, sp_[0]), sp_[1]) if sp_ else x_, y_)
                       for (x_, y_), sp_ in ((q_, head_span(C, q_[1] + sh, bp)) for q_ in pts)]
            mxp, myp = (pts[0][0] + pts[1][0]) / 2, min(pts[0][1], pts[1][1]) - 5 * s
            c.set_line_cap(1)
            # skin-coloured halo: brows stay readable where they cross dark hair (shocked, scared); the halo is
            # skin, so it never shows outside the head (clipped to the head outline)
            if human:
                c.save(); c.translate(0, -sh); head_path_fn(c, C)(); c.restore()
                c.save(); c.clip()
            c.move_to(*pts[0]); c.curve_to(mxp, myp, mxp, myp, *pts[1])
            src(c, C["skin"]); c.set_line_width(C["brow_w"] * s + lw * 1.6); c.stroke()
            if human:
                c.restore()
            c.move_to(*pts[0]); c.curve_to(mxp, myp, mxp, myp, *pts[1])
            src(c, C["brow_col"]); c.set_line_width(C["brow_w"] * s); c.stroke()
    # glasses
    for gname in ("round-glasses", "glasses", "sunglasses"):
        if gname not in acc:
            continue
        col = acc[gname] or "2b2030"
        centres = []
        for side in (-1, 1):
            a = ht + side * .42
            dep = math.cos(a)
            if dep < .08:
                continue
            ex = rx * .98 * math.sin(a)
            wf = .45 + .55 * dep
            centres.append((ex, wf))
            if gname == "round-glasses":
                ell_path(c, ex, -1 * s, 21 * s * wf, 21 * s); src(c, col); c.set_line_width(lw * 1.3); c.stroke()
                line(c, [(ex - 10 * s * wf, -11 * s), (ex - 4 * s * wf, -16 * s)], "ffffff", lw * .9)
            elif gname == "glasses":
                rrect_path(c, ex - 21 * s * wf, -19 * s, 42 * s * wf, 32 * s, 9 * s)
                src(c, col); c.set_line_width(lw * 1.3); c.stroke()
            else:
                rrect_path(c, ex - 22 * s * wf, -17 * s, 44 * s * wf, 28 * s, 11 * s); fill_ink(c, col, lw)
                line(c, [(ex - 12 * s * wf, -9 * s), (ex - 4 * s * wf, -13 * s)], "ffffff", lw * .8)
        if len(centres) == 2:
            (a, wa), (b, wb) = centres
            line(c, [(a + 21 * s * wa * (1 if b > a else -1), -3 * s), (b - 21 * s * wb * (1 if b > a else -1), -3 * s)],
                 col, lw * 1.2)
        # temple arm towards the visible ear
        if abs(sn) > .25 and centres:
            ex, wf = centres[0] if sn > 0 else centres[-1]    # the lens on the ear's side (-sn): the arm never crosses a lens
            far = ex - (21 * s * wf if sn > 0 else -21 * s * wf)
            line(c, [(far, -3 * s), (-sn * rx * .7, 1 * s)], col, lw * 1.1)
    # nose
    if C["kind"] == "human":
        nx = rx * 1.0 * math.sin(ht)
        ell_path(c, nx + 3 * math.sin(ht) * s, 20 * s, 8 * s, 10 * s); src(c, C["skin_d"]); c.fill()
    # cheeks / blush
    marks = e.get("marks", ())
    if "blush" in marks or C.get("cheeks"):
        for side in (-1, 1):
            a = ht + side * .5
            if math.cos(a) < .15:
                continue
            ell_path(c, rx * .95 * math.sin(a), 24 * s, 11 * s * (.5 + .5 * math.cos(a)), 6.5 * s)
            src(c, mix(C["skin"], "ff5a7a", .45)); c.fill()
    # beard (under the mouth)
    if fit:
        mx, my, mw = fit["mx"], fit["my"], fit["mw"]
    else:
        mx, my, mw = mouth_place(C, J)
    if C.get("beard"):
        c.save(); head_path_fn(c, C)(); c.clip()
        c.move_to(-rx * 1.05, ry * .22)
        c.curve_to(-rx * .9, ry * 1.25, rx * .9, ry * 1.25, rx * 1.05, ry * .22)
        c.curve_to(rx * .7, ry * .5, mx + 24 * mw, my - 4 * s, mx, my - 8 * s)
        c.curve_to(mx - 24 * mw, my - 4 * s, -rx * .7, ry * .5, -rx * 1.05, ry * .22)
        c.close_path(); src(c, C["beard"]); c.fill()
        c.restore()
        c.save(); ell_path(c, mx, my + 5 * s, 24 * mw, 13 * s); src(c, C["skin"]); c.fill(); c.restore()
    _mouth(c, C, pose, mx, my, mw, lw, fit["mv"] if fit else 1.0)
    if C.get("moustache"):
        col = C["moustache_col"]
        kind = C["moustache"]
        tw = 2.5 * math.sin(t * 30) if e["name"] == "angry" else 0
        for side in (-1, 1):
            if kind == "thin":
                ell_path(c, mx + side * 13 * mw, my - 13 * s, 15 * mw, 6.5 * s, side * .25)
                src(c, col); c.fill()
            elif kind == "walrus":
                ell_path(c, mx + side * 15 * mw, my - 9 * s + tw, 19 * mw, 11 * s, side * .3); fill_ink(c, col, lw * .8)
            else:
                ell_path(c, mx + side * 14 * mw, my - 12 * s + side * tw * .5, 17 * mw, 8 * s, side * .2)
                fill_ink(c, col, lw * .8)
    if "bindi" in acc:
        ell_path(c, sn * rx * .85, -30 * s, 4.2 * s, 4.2 * s); src(c, acc["bindi"] or "d01c2c"); c.fill()
    if "tilak" in acc:
        line(c, [(sn * rx * .85, -48 * s), (sn * rx * .85, -30 * s)], acc["tilak"] or "e0502a", 5 * s)
    if "nose-ring" in acc:
        c.new_sub_path(); c.arc(rx * math.sin(ht) + 7 * s, 22 * s, 4.5 * s, -1.0, 4.0)
        src(c, acc["nose-ring"] or "e8b830"); c.set_line_width(2.5 * s); c.stroke()
    # comic marks (funny, flat)
    comic_marks(c, C, J, pose, lw, rx, ry, s)
    if sh:
        c.restore()


def comic_marks(c, C, J, pose, lw, rx, ry, s, blush=False):
    """The comic marks of pose["expr"]["marks"] about the head centre (head space): rx, ry head radii, s the head
    scale. blush: also the pink cheeks (the flat face draws them earlier, under the beard and mouth). Stage 0c: the
    marks no mood carries (stars, zzz) come from the cast `marks:` switch (engine/marks.py)."""
    e = pose["expr"]
    marks = e.get("marks", ())
    if not marks:
        return
    ht = J["ht"]
    sn = math.sin(ht)
    t = pose.get("t", 0.0)
    if blush and "blush" in marks:
        for side in (-1, 1):
            a = ht + side * .5
            if math.cos(a) < .15:
                continue
            ell_path(c, rx * .95 * math.sin(a), 24 * s, 11 * s * (.5 + .5 * math.cos(a)), 6.5 * s)
            src(c, mix(C["skin"], "ff5a7a", .45)); c.fill()
    if "sweat" in marks:
        sx = -rx * .92 if sn >= 0 else rx * .92
        yy = -ry * .55 + ((t * 40) % 30)
        c.move_to(sx, yy - 14 * s); c.curve_to(sx + 9 * s, yy, sx + 6 * s, yy + 8 * s, sx, yy + 8 * s)
        c.curve_to(sx - 6 * s, yy + 8 * s, sx - 9 * s, yy, sx, yy - 14 * s)
        fill_ink(c, "9be0ff", lw * .8)
    if "vein" in marks:
        vx0, vy0 = (rx * .55 if sn <= .3 else -rx * .1), -ry * .62
        for a in range(4):
            ang = a * math.pi / 2 + .785
            cx_, cy_ = vx0 + math.cos(ang) * 7 * s, vy0 + math.sin(ang) * 7 * s
            c.new_sub_path(); c.arc(cx_, cy_, 5.5 * s, ang + math.pi * .55, ang + math.pi * 1.45)
            src(c, "d62f3a"); c.set_line_width(lw * 1.1); c.stroke()
    if "lines" in marks:
        for k in range(5):
            a = -math.pi * (.15 + .7 * k / 4)
            r0, r1 = 1.32, 1.55
            line(c, [(math.cos(a) * rx * r0, math.sin(a) * ry * r0 - ry * .1),
                     (math.cos(a) * rx * r1, math.sin(a) * ry * r1 - ry * .1)], INK, lw * 1.1)
    if "tears" in marks:
        for side in (-1, 1):
            a = ht + side * .42
            if math.cos(a) < .1:
                continue
            ex = rx * .98 * math.sin(a)
            yy = 12 * s + ((t * 60 + side * 9) % 40) * s
            ell_path(c, ex + side * 4, yy, 4 * s, 6 * s); fill_ink(c, "9be0ff", lw * .6)
    if "tear-stream" in marks:
        # Stage 0b crying hard: a wavy stream of tears from each visible eye down the cheek to the jaw
        for side in (-1, 1):
            a = ht + side * .42
            if math.cos(a) < .1:
                continue
            ex = rx * .98 * math.sin(a) + side * 3 * s
            y0, y1 = 10 * s, ry * .98
            n_ = 7
            pts_l, pts_r = [], []
            for k in range(n_ + 1):
                q = k / n_
                yy = y0 + (y1 - y0) * q
                wv = 3.2 * s * math.sin(q * 7.0 - t * 14 + side)
                hw = (3.2 + 3.6 * q) * s
                pts_l.append((ex + wv - hw, yy))
                pts_r.append((ex + wv + hw, yy))
            poly_path(c, pts_l + pts_r[::-1]); fill_ink(c, "8fd8ff", lw * .6)
            yy = y1 + ((t * 70 + side * 13) % 26) * s
            ell_path(c, ex, yy, 4.5 * s, 6.5 * s); fill_ink(c, "8fd8ff", lw * .6)
    if "slap-mark" in marks:
        # Stage 0b: a red hand print on the slapped cheek (the side towards the slapper: pose mark_side)
        sd_ = 1 if pose.get("mark_side", 1) >= 0 else -1
        a = ht + sd_ * .55
        if math.cos(a) > -.2:
            cx_, cy_ = rx * .9 * math.sin(a), ry * .34
            col_ = mix(C["skin"], "e0303c", .55)
            ell_path(c, cx_, cy_, 13 * s, 11 * s); src(c, col_); c.fill()
            for k in range(4):
                ang_ = -1.15 + k * .3
                fx_, fy_ = cx_ + math.cos(ang_) * 13 * s * sd_ * -1, cy_ + math.sin(ang_) * 15 * s
                c.save(); c.translate(fx_, fy_); c.rotate(ang_ * -sd_ * .4)
                ell_path(c, 0, -7 * s, 3.6 * s, 9 * s); src(c, col_); c.fill(); c.restore()
    if "question" in marks:
        c.save(); c.translate(rx * 1.25 * (1 if sn >= 0 else -1), -ry * 1.05); c.scale(s, s)
        c.move_to(-9, -8); c.curve_to(-9, -22, 11, -22, 11, -8); c.curve_to(11, 2, 1, 2, 1, 12)
        src(c, INK); c.set_line_width(5); c.set_line_cap(1); c.stroke()
        ell_path(c, 1, 22, 3.2, 3.2); src(c, INK); c.fill()
        c.restore()
    if "stars" in marks or "zzz" in marks:
        _marks.draw_new(c, marks, rx, ry, s, sn, t, lw)


def _mouth(c, C, pose, x, y, w, lw, v=1.0):
    """The mouth at (x, y): w scales its width, v its height (face_fit)."""
    e = pose["expr"]
    m = pose.get("talk", 0.0)
    shape = mouth_shape(e, m, pose.get("vis"))
    smile = e["smile"]
    s = C["hs"] * v
    dark, tongue = "4a1420", "e2707c"
    lip = C["lip"]
    if shape in ("closed", "flat"):
        k = smile * 10 * s if shape == "closed" else 0
        c.set_line_cap(1)
        c.move_to(x - 17 * w, y - k * .4); c.curve_to(x - 6 * w, y + k, x + 6 * w, y + k, x + 17 * w, y - k * .4)
        src(c, lip); c.set_line_width(lw * (1.25 if lip != INK else 1.1)); c.stroke()
        return
    if shape == "smirk":
        sd = 1 if math.sin(pose.get("ht", 0) * 1.1) >= 0 else -1
        c.set_line_cap(1)
        c.move_to(x - sd * 16 * w, y + 2 * s)
        c.curve_to(x - sd * 4 * w, y + 6 * s, x + sd * 8 * w, y + 4 * s, x + sd * 19 * w, y - 8 * s)
        src(c, lip); c.set_line_width(lw * 1.2); c.stroke()
        return
    if shape == "crooked":
        line(c, [(x - 14 * w, y + 2 * s), (x - 2 * w, y + 4 * s), (x + 14 * w, y - 3 * s)], lip, lw * 1.1)
        return
    if shape == "pursed":
        # S10: a tight, pressed mouth (a shocked or scared listener: the jaw stays shut)
        c.set_line_cap(1)
        c.move_to(x - 9 * w, y + 1 * s); c.curve_to(x - 3 * w, y + 3.5 * s, x + 3 * w, y + 3.5 * s, x + 9 * w, y + 1 * s)
        src(c, lip); c.set_line_width(lw * 1.3); c.stroke()
        return
    if shape == "forced":
        # S10 embarrassed: a forced grin, clenched teeth with the corners pulled up and out
        def fpath():
            c.move_to(x - 20 * w, y - 8 * s)
            c.curve_to(x - 10 * w, y - 3 * s, x + 10 * w, y - 3 * s, x + 20 * w, y - 8 * s)
            c.curve_to(x + 16 * w, y + 5 * s, x - 16 * w, y + 5 * s, x - 20 * w, y - 8 * s)
            c.close_path()
        fpath(); src(c, "ffffff"); c.fill()
        c.save(); fpath(); c.clip()
        line(c, [(x - 19 * w, y - 2.2 * s), (x + 19 * w, y - 2.2 * s)], INK, lw * .5)
        for k in (-2, -1, 0, 1, 2):
            line(c, [(x + k * 7 * w, y - 8 * s), (x + k * 7 * w, y + 4 * s)], INK, lw * .4)
        c.restore()
        fpath(); src(c, INK); c.set_line_width(lw); c.stroke()
        return
    if shape == "wavy":
        pts = []
        for i in range(7):
            pts.append((x - 18 * w + i * 6 * w, y + (3 * s if i % 2 else -2 * s) + 1.2 * math.sin(pose["t"] * 40)))
        line(c, pts, lip, lw * 1.05)
        return
    if shape == "small-side":
        ell_path(c, x + 6 * w, y + 2, 7 * w, 5 * s); fill_ink(c, dark, lw * .8)
        return
    if shape == "teeth":
        rrect_path(c, x - 16 * w, y - 6 * s, 32 * w, 13 * s, 5 * s); fill_ink(c, "ffffff", lw)
        line(c, [(x - 15 * w, y + .5 * s), (x + 15 * w, y + .5 * s)], INK, lw * .6)
        for k in (-1, 0, 1):
            line(c, [(x + k * 8 * w, y - 5 * s), (x + k * 8 * w, y + 6 * s)], INK, lw * .5)
        return
    if shape == "tongue":
        curve(c, (x - 14 * w, y), (x, y + 6 * s), (x + 14 * w, y), lip, lw * 1.1)
        ell_path(c, x + 4 * w, y + 9 * s, 7 * w, 9 * s); fill_ink(c, tongue, lw * .8)
        return
    # open shapes
    if shape == "grin":
        op = .6 + .6 * max(m, .3) if m > .08 else .8
        rx_, ry_ = 21 * w, 15 * s * op
        c.move_to(x - rx_, y - 4 * s)
        c.curve_to(x - rx_ * .5, y - 7 * s, x + rx_ * .5, y - 7 * s, x + rx_, y - 4 * s)
        c.curve_to(x + rx_ * .9, y + ry_ * 1.3, x - rx_ * .9, y + ry_ * 1.3, x - rx_, y - 4 * s)
        c.close_path()
        c.save(); fill_ink(c, dark, 0); c.restore()
        c.save()
        c.move_to(x - rx_, y - 4 * s)
        c.curve_to(x - rx_ * .5, y - 7 * s, x + rx_ * .5, y - 7 * s, x + rx_, y - 4 * s)
        c.curve_to(x + rx_ * .9, y + ry_ * 1.3, x - rx_ * .9, y + ry_ * 1.3, x - rx_, y - 4 * s)
        c.close_path(); c.clip()
        c.rectangle(x - rx_, y - 8 * s, rx_ * 2, 8 * s); src(c, "ffffff"); c.fill()
        if C.get("gap_tooth"):
            c.rectangle(x - 3 * w, y - 8 * s, 6 * w, 8 * s); src(c, dark); c.fill()
        ell_path(c, x, y + ry_ * .95, rx_ * .55, ry_ * .45); src(c, tongue); c.fill()
        c.restore()
        c.move_to(x - rx_, y - 4 * s)
        c.curve_to(x - rx_ * .5, y - 7 * s, x + rx_ * .5, y - 7 * s, x + rx_, y - 4 * s)
        c.curve_to(x + rx_ * .9, y + ry_ * 1.3, x - rx_ * .9, y + ry_ * 1.3, x - rx_, y - 4 * s)
        c.close_path(); src(c, INK); c.set_line_width(lw); c.stroke()
        return
    if shape == "shock":
        rx_, ry_ = 13 * w, 22 * s
        yy = y + 8 * s
    elif shape == "small":
        rx_, ry_, yy = _small_dims(pose.get("vis"), w, m, s, y)
    elif shape == "round":
        rx_, ry_, yy = _round_dims(pose.get("vis"), w, m, s, y)
    elif shape == "shout":
        rx_, ry_ = 22 * w, (10 + 10 * m) * s
        yy = y + 5 * s
    else:   # wide
        rx_, ry_ = 21 * w, (9 + 9 * m) * s
        yy = y + 4 * s
    ell_path(c, x, yy, rx_, ry_); fill_ink(c, dark, 0)
    c.save(); ell_path(c, x, yy, rx_, ry_); c.clip()
    ell_path(c, x, yy + ry_ * .78, rx_ * .7, ry_ * .5); src(c, tongue); c.fill()
    if shape in ("wide", "shout"):
        c.rectangle(x - rx_, yy - ry_, rx_ * 2, ry_ * .42); src(c, "ffffff"); c.fill()
        if shape == "shout":
            c.rectangle(x - rx_, yy + ry_ * .72, rx_ * 2, ry_ * .3); src(c, "ffffff"); c.fill()
    c.restore()
    ell_path(c, x, yy, rx_, ry_); src(c, INK); c.set_line_width(lw); c.stroke(); c.new_path()


def _shadow_src(c, shadow):
    if isinstance(shadow, (tuple, list)):
        src(c, shadow[0], shadow[1])
    else:
        src(c, shadow)


# ------------------------------------------------------------------ ground contact shadows
def _alpha_of(shadow):
    return (shadow[0], float(shadow[1])) if isinstance(shadow, (tuple, list)) else (shadow, 1.0)


def draw_shadow(c, C, J, pose, light, shadow):
    """Flat ground shadows on the ground line (S4), drawn on the floor before any character of the shot:
    * a cast shadow: one flat ellipse under the figure, pushed away from the light, as wide as its footprint;
    * contact shadows: a smaller, darker patch under each foot (paw) that touches the ground; it shrinks and fades
      as the foot lifts, so a planted foot always reads as touching the floor.
    shadow: colour or (colour, alpha). Flat fills only (two alphas stacked, no gradient)."""
    col, a = _alpha_of(shadow)
    g = pose.get("ground", 0.0)
    lx = light[0] if light else -.6
    if C["kind"] == "animal":
        G = _dog_geom(C, pose)
        k = G["k"]
        ell_path(c, G["x"] - lx * 20, g, 80 * k + G["body_len"] * .6, 12 * k); src(c, col, a); c.fill()
        ell_path(c, G["bx"], g, G["body_len"] * .55 + 40 * k, 6 * k); src(c, col, a); c.fill()
        return
    if C["kind"] == "creature":
        G = _ghost_geom(C, pose)
        hov = max(0.0, G["hover"])
        sc = max(.45, 1 - hov / 300)                 # higher hover: smaller, fainter shadow
        ell_path(c, G["hx"] - lx * 20, g, 120 * C["height"] * sc, 14 * C["height"] * sc)
        src(c, col, a * sc); c.fill()
        return
    lift = pose.get("lift") or {}
    xs = [J["ankle"][s_][0] for s_ in "RL"]
    gx = sum(xs) / 2
    span = abs(xs[1] - xs[0])
    ell_path(c, gx - lx * 26, g, C["foot"] * 2.2 + C["hipw"] * .6 + span * .25, C["foot"] * .42)
    src(c, col, a); c.fill()
    k = abs(J["st"])
    for s_ in "RL":
        up = max(0.0, g - sole_y(C, J, s_))
        f = max(0.0, 1 - up / (C["ankle_h"] * 4 + 1e-6))
        if f <= 0:
            continue
        ln = C["foot"] * (.72 + .8 * k)
        fx = J["ankle"][s_][0] + J["dirx"] * ln * .42 * k
        ell_path(c, fx, g, ln * 1.1 * (.6 + .4 * f), C["foot"] * .2 * (.6 + .4 * f))
        src(c, col, a * f); c.fill()


def rig_record(C, J, pose):
    """Joints and ground contact in world units, for telemetry and the S4 rig gate: ground line, each foot's sole
    y and lift, head centre and crown, every joint, and the bone lengths the IK keeps (a hand is attached to its
    forearm when |elbow - hand| == fore)."""
    g = pose.get("ground", 0.0)
    if C["kind"] == "animal":
        G = _dog_geom(C, pose)
        return {"ground": g, "sole": [g], "air": False, "head": (G["hx"], G["hy"]),
                "crown": G["hy"] - G["head_r"], "joints": {}, "bones": {}}
    if C["kind"] == "creature":
        G = _ghost_geom(C, pose)
        return {"ground": g, "sole": [], "air": True, "head": (G["hx"], G["hy"]), "crown": G["hy"] - G["hr"],
                "joints": {}, "bones": {}}
    soles = [sole_y(C, J, s_) for s_ in "RL"]
    jn = {"pelvis": [J["P"]], "chest": [J["C"]], "neck": [J["neck_top"]]}
    for name, key in (("shoulder", "sh"), ("elbow", "elbow"), ("hand", "hand"), ("hip", "hip"), ("knee", "knee"),
                      ("ankle", "ankle")):
        jn[name] = [J[key]["R"], J[key]["L"]]
    try:
        # the mouth centre and the lower lip (contact_gate.mouth_cover: a held item over a talking mouth)
        mc = _items.mouth_anchor(C, J, pose)[0]
        a_ = J.get("head_rot", 0.0)
        lo = C["head_ry"] * MOUTH_LIP
        jn["mouth"] = [mc, (mc[0] - lo * math.sin(a_), mc[1] + lo * math.cos(a_))]
    except Exception:
        pass
    out_fs = {}
    fs_ = [float((pose.get("arm_fs") or {}).get(s_, 1.0)) for s_ in "RL"]
    fu_ = [float((pose.get("arm_fs_u") or {}).get(s_, 1.0)) for s_ in "RL"]
    # G15: an elbow swivelled towards the camera (arm_ik) draws both bones shorter: report the drawn factors
    # (a stretched arm too: its hand stops short of an unreachable target, its bones are drawn as they are)
    for i, s_ in enumerate("RL"):
        kf = dist(J["elbow"][s_], J["hand"][s_]) / C["fore"]
        ku = dist(J["sh"][s_], J["elbow"][s_]) / C["upper"]
        if abs(kf - fs_[i]) > 1e-4 or abs(ku - fs_[i] * fu_[i]) > 1e-4:
            fs_[i], fu_[i] = kf, ku / max(kf, 1e-6)
    # G15: a knee swivelled through the camera axis (leg_ik: between its two solutions, a turn or a stride) draws
    # the thigh and shin shorter too
    lk = [[dist(J["hip"][s_], J["knee"][s_]) / C["thigh"], dist(J["knee"][s_], J["ankle"][s_]) / C["shin"]]
          for s_ in "RL"]
    if any(abs(v - 1.0) > 1e-4 for pr in lk for v in pr):
        out_fs["leg_fs"] = [[round(v, 4) for v in pr] for pr in lk]
    if pose.get("arm_fs") or any(abs(v - 1.0) > 1e-4 for v in fs_):
        out_fs["arm_fs"] = [round(v, 4) for v in fs_]
    if pose.get("arm_fs_u") or any(abs(v - 1.0) > 1e-4 for v in fu_):
        out_fs["arm_fs_u"] = [round(v, 4) for v in fu_]
    if pose.get("scroll") is not None and pose.get("gesture") == "scroll-read":
        from . import scroll as _sc
        out_fs["scroll"] = _sc.metrics(C, J, pose)      # G15: unroll, text size, grip distance
    bk = face_band_k(C)
    if bk < 1.0:
        out_fs["band_k"] = bk                           # G15: a realistic figure's face-band scale
        if pose.get("shown") or pose.get("raised_tight"):
            # a close-up's held item beside a realistic figure's small head (_hold_show, _raise_strike): the
            # close-up keeps the cartoon close-up's body framing (framing.face_band cu_k), or the item has no room
            out_fs["band_k_cu"] = bk
    return {**out_fs, "ground": g, "sole": soles, "air": max(soles) < g - .5, "head": J["head"],
            "crouch": max(pose.get("crouch", 0.0), pose.get("sit_w", 0.0), pose.get("sit_act", 0.0)),
            "crown": J["head"][1] - C["head_ry"], "joints": jn,
            "bones": {"upper": C["upper"], "fore": C["fore"], "thigh": C["thigh"], "shin": C["shin"]}}


# ------------------------------------------------------------------ whole figure
def draw(c, C, J, pose, lw=None, light=None, rim_col=None, parts=("far", "body", "near"), shadow=None):
    """Draw a solved figure. parts lets two characters interleave (far arm, body, near arm).
    shadow: flat floor-shadow colour (drawn under the feet), or None."""
    light = light or flat.light_vec()
    if lw is None:
        lw = flat.ink_width(1.0)
    kind = C["kind"]
    if kind == "animal":
        if shadow:
            draw_shadow(c, C, J, pose, light, shadow)
        return draw_dog(c, C, pose, lw, light, rim_col, None)
    if kind == "creature":
        if shadow:
            draw_shadow(c, C, J, pose, light, shadow)
        return draw_ghost(c, C, pose, lw, light, rim_col, None)
    if C.get("detail") == "high":
        from . import hd
        return hd.draw(c, C, J, pose, lw, light, rim_col, parts, shadow)
    if pose.get("back"):
        return draw_back(c, C, J, pose, lw, light, rim_col, shadow)
    back = [s for s in "RL" if J["depth"][s] > .15]
    front = [s for s in "RL" if J["depth"][s] <= .15]
    worn = pose.get("worn")
    if "far" in parts:
        if worn:
            _items.draw_worn(c, C, J, pose, lw, "back")          # a bag behind the body
        for s_ in back:
            draw_arm(c, C, J, pose, s_, lw, light)
    if "body" in parts or "torso" in parts:          # "torso": the body without the head (a hug's layering)
        if shadow:
            draw_shadow(c, C, J, pose, light, shadow)
        if C["bottom"] == "saree":
            for s_ in sorted("RL", key=lambda s: -J["depth"][s]):
                draw_shoe(c, C, J, s_, lw)
            draw_skirt(c, C, J, lw, light)
        else:
            for s_ in sorted("RL", key=lambda s: -J["depth"][s]):
                draw_leg(c, C, J, s_, lw, light)
            draw_pelvis(c, C, J, lw)
            if C["bottom"] == "skirt":
                draw_skirt(c, C, J, lw, light)
        # neck: flat shadow colour (reads as the shadow under the chin)
        limb(c, [add(J["C"], J["up"], -12), add(J["neck_top"], J["up"], 16)], [30 * C["hs"] * C["bs"] ** .3] * 2,
             C["skin_d"], lw)
        draw_torso(c, C, J, pose, lw, light, rim_col)
        if worn:
            _items.draw_worn(c, C, J, pose, lw, "torso")         # garland, stethoscope, bag straps
    if "body" in parts or "head" in parts:
        if worn:
            _items.draw_worn(c, C, J, pose, lw, "head-far")      # a far ear cup behind the head
        draw_head(c, C, J, pose, lw, light, rim_col=rim_col)
        if worn:
            _items.draw_worn(c, C, J, pose, lw, "head")          # caps, headphones, glasses, mouth items
    if "near" in parts:
        draw_far_items(c, C, J, pose, lw, light, back)
        for s_ in front:
            draw_arm(c, C, J, pose, s_, lw, light)


def draw_far_items(c, C, J, pose, lw, light, back):
    """What a turned body's far hand holds in front of the torso. The far arm is drawn behind the torso, so its
    hand would be hidden and the item lost or read as held in one hand: a two-hand item (broom, bat, laptop) is
    drawn between the far hand and the near hand, the far gripping hand drawn again in front of the torso (palm,
    the item, then the fingers over it); an item the far hand carries at the waist (pose["front_carry"]: the near
    hand makes a one-hand gesture) the same way."""
    th = pose.get("two_hand")
    if th:
        far = [s_ for s_ in back if s_ in (th.get("grips") or {})]
        for s_ in far:
            draw_hand(c, C, J, pose, s_, lw, light, "back")
        _items.draw_two_hand(c, C, J, pose, lw)
        for s_ in far:
            draw_hand(c, C, J, pose, s_, lw, light, "front")
    for s_ in pose.get("front_carry") or ():
        item = (pose.get("held") or {}).get(s_)
        if s_ in back and item:
            draw_hand(c, C, J, pose, s_, lw, light, "back")
            draw_held(c, C, J, pose, s_, item, lw)
            if not screen_up(pose, item):
                draw_hand(c, C, J, pose, s_, lw, light, "front")


BACK_TAILS = ("long", "bun", "ponytail", "braid", "puff")


def draw_back(c, C, J, pose, lw, light, rim_col=None, shadow=None):
    """The figure seen from behind (S5 over-the-shoulder foreground, `pose["back"]`): legs, both arms at the
    sides, the plain back of the top (no buttons, tie or print), the nape and the back of the head covered by the
    hair. No face. Uses the front skeleton (the flat silhouette is symmetric), so contact and bones are unchanged."""
    if shadow:
        draw_shadow(c, C, J, pose, light, shadow)
    if pose.get("two_hand"):
        _items.draw_two_hand(c, C, J, pose, lw)          # in front of the body: hidden behind it
    if C["bottom"] == "saree":
        for s_ in "RL":
            draw_shoe(c, C, J, s_, lw)
        draw_skirt(c, C, J, lw, light)
    else:
        for s_ in "RL":
            draw_leg(c, C, J, s_, lw, light)
        draw_pelvis(c, C, J, lw)
        if C["bottom"] == "skirt":
            draw_skirt(c, C, J, lw, light)
    for s_ in "RL":
        draw_arm(c, C, J, pose, s_, lw, light)
    limb(c, [add(J["C"], J["up"], -12), add(J["neck_top"], J["up"], 16)], [30 * C["hs"] * C["bs"] ** .3] * 2,
         C["skin_d"], lw)
    g = torso_geom(C, J)
    path = lambda: torso_path(c, C, J, g)
    cel(c, path, C["top_col"], C["top_d"], lw, light, C["sw"] * .3)
    if rim_col:
        rim(c, path, rim_col, light, 5)
    T = g["T"]
    if C["top"] in ("shirt-tie", "shirt", "suit", "blazer", "kurta", "uniform", "hoodie"):
        # back yoke seam (or the hood) so the back reads as cloth, not a blank shape
        c.save(); path(); c.clip()
        if C["top"] == "hoodie":
            ell_path(c, *_T(J, 0, T - 22), g["tw"] * .62, 40); fill_ink(c, C["top_d"], lw)
        else:
            line(c, [_T(J, -g["tw"] * .8, T * .8), _T(J, 0, T * .72), _T(J, g["tw"] * .8, T * .8)],
                 flat.darker(C["top_col"], .8), lw * .8)
        c.restore()
    if pose.get("worn"):
        _items.draw_worn(c, C, J, pose, lw, "torso")     # a bag on the back
    _draw_head_back(c, C, J, lw, light, rim_col)
    if pose.get("worn"):
        _items.draw_worn(c, C, J, pose, lw, "head")      # caps, headphones (no face items from behind)


def _draw_head_back(c, C, J, lw, light, rim_col=None):
    rx, ry = C["head_rx"], C["head_ry"]
    st = C["hair"]
    c.save(); c.translate(*J["head"]); c.rotate(-J["head_rot"])
    for side in (-1, 1):                       # both ears stick out at the sides
        ell_path(c, side * rx * .98, 8 * C["hs"], 13 * C["hs"], 19 * C["hs"]); fill_ink(c, C["skin"], lw)
    hp = head_path_fn(c, C)
    cel(c, hp, C["skin"], C["skin_d"], lw, light, rx * .2)
    if rim_col:
        rim(c, hp, rim_col, light, 4.5)
    if st == "hijab":
        c.save(); hp(); c.clip()
        ell_path(c, 0, 0, rx * 1.3, ry * 1.4); src(c, C.get("accent", C["hair_col"])); c.fill()
        c.restore()
        hp(); src(c, INK); c.set_line_width(lw); c.stroke()
    elif st in ("bald", "bald-sides", "none"):
        if st == "bald-sides":                 # a horseshoe of hair round the back, skin on top
            c.save(); hp(); c.clip()
            c.move_to(-rx * 1.2, -ry * .05)
            c.curve_to(-rx * .6, ry * .25, rx * .6, ry * .25, rx * 1.2, -ry * .05)
            c.line_to(rx * 1.2, ry * .72); c.curve_to(rx * .5, ry * .95, -rx * .5, ry * .95, -rx * 1.2, ry * .72)
            c.close_path(); src(c, C["hair_col"]); c.fill()
            c.restore()
            hp(); src(c, INK); c.set_line_width(lw); c.stroke()
        ell_path(c, -rx * .25, -ry * .55, rx * .32, ry * .12, -.3); src(c, C["skin_l"]); c.fill()
    else:
        # hair covers the head down to the nape (a soft curve), the neck skin shows below it
        top = 1.0 + C["hair_top"] * .6
        c.move_to(-rx * 1.06, ry * .2)
        c.curve_to(-rx * 1.12, -ry * top * 1.25, rx * 1.12, -ry * top * 1.25, rx * 1.06, ry * .2)
        c.curve_to(rx * .95, ry * .62, rx * .45, ry * .72, 0, ry * .66)
        c.curve_to(-rx * .45, ry * .72, -rx * .95, ry * .62, -rx * 1.06, ry * .2)
        c.close_path(); fill_ink(c, C["hair_col"], lw)
        # a few strands so the back of the head has a direction
        dk = flat.darker(C["hair_col"], .78)
        for u in (-.45, 0.0, .45):
            curve(c, (rx * u * .4, -ry * .85), (rx * u * .9, -ry * .2), (rx * u * 1.0, ry * .45), dk, lw * .7)
        if st == "turban":
            for k in range(3):
                curve(c, (-rx * 1.0, -ry * (.1 + .28 * k)), (0, -ry * (.45 + .28 * k)), (rx * 1.0, -ry * (.1 + .28 * k)),
                      flat.darker(C["hair_col"], .75), lw)
    c.restore()
    if st in BACK_TAILS:
        # buns, ponytails, braids and long hair are on top of the head and the back when seen from behind
        c.save(); c.translate(*J["head"]); c.rotate(-J["head_rot"])
        if st in ("long", "ponytail", "braid"):
            c.save()
            if st == "long":
                c.move_to(-C["head_rx"] * 1.02, -ry * .2)
                c.curve_to(-rx * 1.1, ry * .8, -rx * 1.05, ry * 1.5, -rx * .85, ry * 1.8)
                c.line_to(rx * .85, ry * 1.8)
                c.curve_to(rx * 1.05, ry * 1.5, rx * 1.1, ry * .8, rx * 1.02, -ry * .2)
                c.close_path(); fill_ink(c, C["hair_col"], lw)
            elif st == "ponytail":
                c.move_to(-rx * .22, ry * .1)
                c.curve_to(-rx * .4, ry * .9, -rx * .2, ry * 1.4, 0, ry * 1.6)
                c.curve_to(rx * .2, ry * 1.4, rx * .4, ry * .9, rx * .22, ry * .1); c.close_path()
                fill_ink(c, C["hair_col"], lw)
                ell_path(c, 0, ry * .12, 14, 10); fill_ink(c, "e0485a", lw * .8)
            else:
                for k in range(6):
                    ell_path(c, 0, ry * .2 + k * ry * .3, rx * .2, ry * .19, .3 * (-1) ** k)
                    fill_ink(c, C["hair_col"], lw)
            c.restore()
        elif st == "bun":
            ell_path(c, 0, -ry * .55, rx * .42, ry * .36); fill_ink(c, C["hair_col"], lw)
        elif st == "puff":
            ell_path(c, 0, -ry * .42, rx * 1.16, ry * .78); fill_ink(c, C["hair_col"], lw)
        c.restore()


def anchors(C, J, pose):
    """Boxes in world units: face (head incl. hair), body (whole figure), hands, feet, held items."""
    if C["kind"] == "animal":
        return dog_anchors(C, pose)
    if C["kind"] == "creature":
        return ghost_anchors(C, pose)
    hx_, hy_ = J["head"]
    rx, ry = C["head_rx"], C["head_ry"]
    top = ry * (1.0 + C["hair_top"])
    face = (hx_ - rx * 1.12, hy_ - top, hx_ + rx * 1.12, hy_ + ry * (1.12 if C.get("beard") else 1.0))
    pts = [face[:2], face[2:]]
    hands = []
    for s_ in "RL":
        h = J["hand"][s_]
        r = C["hand_r"] * 1.6
        hands.append((h[0] - r, h[1] - r, h[0] + r, h[1] + r))
        pts += [h, J["elbow"][s_], J["sh"][s_]]
    feet = []
    g = pose.get("ground", 0.0)
    for s_ in "RL":
        a = J["ankle"][s_]
        L = C["foot"] * 1.3
        feet.append((a[0] - L, a[1] - C["ankle_h"], a[0] + L, g + 2))
        pts += [(a[0] - L, a[1]), (a[0] + L, g)]
    tw = C["sw"] + 14 + C["belly"] * 20
    pts += [(J["C"][0] - tw, J["C"][1]), (J["C"][0] + tw, J["C"][1])]
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    held = []
    held_key = {}                     # index in held -> its key-action box, where that is only part of the item
    phone = None
    for s_, item in list((pose.get("held") or {}).items()) + list((pose.get("ext_grip") or {}).items()):
        h = J["hand"][s_]
        r = C["hand_r"]
        hb_ = (h[0] - r * 1.2, h[1] - r * 2.8, h[0] + r * 1.2, h[1] + r * 1.4)
        rz = (pose.get("raised") or {}).get(s_)
        prm_ = (pose.get("item_params") or {}).get(item)
        kb_ = None
        if _compat.modern() and not rz:
            # engine_rev 2: the item as drawn (its registered box about its grip), not a fixed box round the fist
            # (a tiffin hanging under the hand had its box over the holder's mouth, the tins under it outside)
            ib_ = item_held_box(item, h, r, prm_, (pose.get("item_rot") or {}).get(s_))
            if ib_ is not None:
                # its key action (the safe box, framing) stays the grip end as before: the item from KEY_UP hand
                # radii over the fist to KEY_DOWN under it (a tiffin's handle and top tin, a suitcase's handle,
                # a broom's grip; the rest of a long or hanging item may reach past the frame)
                kb_ = (ib_[0], max(ib_[1], h[1] - r * KEY_UP), ib_[2], min(ib_[3], h[1] + r * KEY_DOWN))
                hb_ = ib_
                if kb_ == hb_:
                    kb_ = None
        e_ = _items.get(item) if isinstance(item, str) else None
        if e_ and e_["state_hold"].get(_items.look(e_, prm_, True) or "") and HOLD_OFF.get(item) is not None:
            # a state gripped at its edge (an open book held at its lower edge): the object itself, over the fist
            kb_ = None
            hb_ = shown_box(item, h, r, prm_)
        if s_ in (pose.get("shown") or ()) and HOLD_OFF.get(item) is not None:
            # a close-up's item shown at the chin: the object itself is the key action (what shows above the fist;
            # the handle and the fist under it may meet the frame's lower band)
            kb_ = None
            hb_ = shown_box(item, h, r, (pose.get("item_params") or {}).get(item))
        if rz and HOLD_OFF.get(item) is not None:
            rb = raised_box(item, h, r, rz, pose.get("raised_tight"), pose.get("raised_lean"))  # the raised item, a little
            m_ = r * .2                                             # margin for its shake
            hb_ = _union_box(hb_, (rb[0] - m_, rb[1] - r * .3, rb[2] + m_, rb[3]))
        if screen_up(pose, item) and not rz and phone is None:
            # Stage 0d: the phone's screen to the camera: its body (screens.draw_held_phone about the grip point,
            # bezel included) is what an insert reads (framing makes it big; the safe box holds it)
            off = _items.hold_of(item, prm_) or HOLD_OFF["phone"]
            ox_, oy_ = h[0] + off[0] * r, h[1] + off[1] * r
            phone = (ox_ - r * .92, oy_ - r * 1.76, ox_ + r * .92, oy_ + r * 1.16)
            hb_ = _union_box(hb_, phone)
            kb_ = _union_box(kb_, phone) if kb_ is not None else None
        held.append((item, hb_))
        if kb_ is not None:
            held_key[len(held) - 1] = kb_
    th = pose.get("two_hand")
    if th:
        # a two-hand item: its box (item registry) turned and placed like the drawing (framing keeps it in)
        e = _items.get(th["item"])
        bx = (e or {}).get("box") or (-2.0, -2.0, 2.0, 2.0)
        ca, sa = math.cos(th["angle"]), math.sin(th["angle"])
        pts_ = [(th["origin"][0] + (x * th["dir"] * ca - y * sa) * th["r"],
                 th["origin"][1] + (x * th["dir"] * sa + y * ca) * th["r"])
                for x in (bx[0], bx[2]) for y in (bx[1], bx[3])]
        tb_ = (min(p[0] for p in pts_), min(p[1] for p in pts_), max(p[0] for p in pts_), max(p[1] for p in pts_))
        held.append((th["item"], tb_))
        gys = [g[1] for g in (th.get("grips") or {}).values()]
        if _compat.modern() and gys and not ((e or {}).get("two_hand") or {}).get("read"):
            # engine_rev 2: its key action is the part between and round the two grips (a broom's or a bat's
            # handle, a tray: the whole); a page read in both hands (`read`) is all key action
            kb_ = (tb_[0], max(tb_[1], min(gys) - th["r"] * KEY_UP), tb_[2], min(tb_[3], max(gys) + th["r"] * KEY_DOWN))
            if kb_ != tb_:
                held_key[len(held) - 1] = kb_
    page = None
    if pose.get("scroll") is not None and pose.get("gesture") == "scroll-read":
        # G15: the open scroll's box at full width (framing and the safe box hold the whole page as it unrolls)
        from . import scroll as _sc
        g = _sc.hold_geom(C, J, dict(pose, scroll=dict(pose["scroll"], u=1.0)))
        held.insert(0, ("scroll", (g["cx"] - g["hw_open"] - g["rr"] * 2, g["cy"] - g["hh"] - g["rr"] * 2.5,
                                   g["cx"] + g["hw_open"] + g["rr"] * 2, g["cy"] + g["hh"] + g["rr"] * 2.5)))
        page = _sc.writing_box(g)          # the written area: the page's key action (the safe box holds it)
    out = {"face": face, "body": (min(xs), min(ys), max(xs), max(ys)), "hands": hands, "feet": feet, "held": held,
           "head_centre": (hx_, hy_)}
    if page is not None:
        out["page_text"] = page
    if phone is not None:
        out["phone_screen"] = phone
    if held_key:
        # (scroll-read inserts its page first: the indices follow it)
        sh_ = 1 if page is not None else 0
        out["held_key"] = {i + sh_: b for i, b in held_key.items()}
    return out


# ------------------------------------------------------------------ dog (Tommy)
def _dog_geom(C, pose):
    f = pose["f"]
    th = f * 1.3
    st, ct = math.sin(th), math.cos(th)
    side = abs(st)
    dirx = 1 if f >= 0 else -1
    h = C["height"]
    k = 1.0 * h
    g = pose.get("ground", 0.0)
    x = pose.get("x", 0.0)
    bob = pose.get("bob", 0.0)
    body_len = (70 + 95 * side) * k
    body_h = 72 * k
    leg = 70 * k
    by = g - leg - body_h * .35 - bob
    head_r = 62 * k
    bx = x - dirx * body_len * .25 * side
    hx_ = x + dirx * body_len * .55 * side
    hy_ = by - body_h * .55 - head_r * .75
    return dict(st=st, ct=ct, side=side, dirx=dirx, k=k, g=g, x=x, body_len=body_len, body_h=body_h, leg=leg, by=by,
                bx=bx, head_r=head_r, hx=hx_, hy=hy_)


def draw_dog(c, C, pose, lw, light, rim_col=None, shadow=None):
    G = _dog_geom(C, pose)
    fur, fur2, ear = C["fur"], C["fur2"], C["ear_col"]
    furd = flat.darker(fur, .78)
    t = pose.get("t", 0.0)
    e = pose["expr"]
    d, side, k = G["dirx"], G["side"], G["k"]
    if shadow:
        ell_path(c, G["x"] - light[0] * 20, G["g"] + 2, 80 * k + G["body_len"] * .6, 12 * k); _shadow_src(c, shadow); c.fill()
    # tail (behind), wagging
    wag = math.sin(t * 14) * (.9 if e["name"] in ("happy", "laugh", "love") else .35)
    tb = (G["bx"] - d * G["body_len"] * .85 * max(side, .25), G["by"] - G["body_h"] * .2)
    if side < .3:
        tb = (G["bx"] + 40 * k * wag, G["by"] - G["body_h"] * .6)
    tip = (tb[0] - d * 30 * k + 26 * k * wag, tb[1] - 62 * k)
    c.move_to(*tb); c.curve_to(tb[0] - d * 34 * k, tb[1] - 10 * k, tip[0] - d * 10 * k, tip[1] + 30 * k, *tip)
    src(c, INK); c.set_line_width(20 * k + 2 * lw); c.set_line_cap(1); c.stroke()
    c.move_to(*tb); c.curve_to(tb[0] - d * 34 * k, tb[1] - 10 * k, tip[0] - d * 10 * k, tip[1] + 30 * k, *tip)
    src(c, fur); c.set_line_width(20 * k); c.stroke()
    # legs: far pair (darker) then body then near pair
    legs = []
    span = G["body_len"] * .62 * max(side, .0)
    for fb in (1, -1):                        # front, back
        for nf in (-1, 1):                    # far, near
            lx = G["bx"] + d * fb * span * .5 + (nf * 16 * k * (1 - side) * 2.2 if side < .9 else nf * 8 * k)
            if side < .5:
                # facing the camera: both front legs stand in front of the chest, the back legs show either
                # side of the body behind them (symmetric, not bunched on one side)
                if fb > 0:
                    legs.append((fb, 1, G["bx"] + nf * 22 * k + d * span * .5))
                else:
                    legs.append((fb, -1, G["bx"] + nf * 40 * k - d * span * .5))
                continue
            legs.append((fb, nf, lx))
    step = math.sin(t * 6) * 0
    for fb, nf, lx in legs:
        if nf > 0:
            continue
        col = flat.darker(fur, .86)
        limb(c, [(lx, G["by"] - 4), (lx + d * 4 * k * fb, G["g"] - 18 * k)], [30 * k, 26 * k], col, lw)
        ell_path(c, lx + d * 8 * k * side, G["g"] - 8 * k - lw / 2, 15 * k * (1 + side * .3), 8 * k)
        fill_ink(c, col, lw)
    # body
    def body():
        ell_path(c, G["bx"], G["by"], G["body_len"] * .62 + 28 * k, G["body_h"] * .78)
    cel(c, body, fur, furd, lw, light, 14 * k)
    c.save(); body(); c.clip()
    ell_path(c, G["bx"] + d * G["body_len"] * .3 * side, G["by"] + G["body_h"] * .35, G["body_len"] * .35 + 18 * k,
             G["body_h"] * .45); src(c, fur2); c.fill()
    c.restore()
    for fb, nf, lx in legs:
        if nf < 0:
            continue
        limb(c, [(lx, G["by"] + 4), (lx + d * 4 * k * fb, G["g"] - 18 * k)], [32 * k, 28 * k], fur, lw, furd, light)
        ell_path(c, lx + d * 8 * k * side, G["g"] - 9 * k - lw / 2, 16 * k * (1 + side * .3), 9 * k)
        fill_ink(c, fur2, lw)
    # head
    J = dict(head=(G["hx"], G["hy"]), ht=pose.get("ht", pose["f"]) * 1.1, head_rot=pose.get("tilt", 0.0))
    hr = G["head_r"]
    sn = math.sin(J["ht"])
    c.save(); c.translate(G["hx"], G["hy"]); c.rotate(J["head_rot"])
    # ears (floppy, flap a little)
    flap = 4 * math.sin(t * 5)
    for sd in (-1, 1):
        a = J["ht"] + sd * math.pi / 2.4
        dep = math.cos(a)
        ex = hr * .82 * math.sin(a)
        if dep < -.4:
            continue
        # ears act too: pinned back and low when scared or sad, pricked up when angry or shocked
        er, ey_ = {"scared": (1.05, .15), "sad": (.95, .12), "cry": (.95, .12), "angry": (.2, -.28),
                   "shocked": (.15, -.35)}.get(e["name"], (.45, -.15))
        ell_path(c, ex + sd * 6 * k, hr * ey_ + flap * sd, 20 * k, 40 * k, sd * er); fill_ink(c, ear, lw)
    hp = lambda: ell_path(c, 0, 0, hr * 1.02, hr * .92)
    cel(c, hp, fur, furd, lw, light, hr * .18)
    # muzzle towards the facing side
    mzx = sn * hr * .55
    ell_path(c, mzx, hr * .35, hr * (.55 - .1 * abs(sn)), hr * .4); fill_ink(c, fur2, lw)
    ell_path(c, mzx + sn * hr * .25, hr * .12, 13 * k, 9 * k); fill_ink(c, INK, 0)
    ell_path(c, mzx + sn * hr * .25 - 4 * k, hr * .09, 4 * k, 2.5 * k); src(c, "ffffff"); c.fill()
    # mouth
    my = hr * .42
    talk = pose.get("talk", 0.0)
    shape = e.get("mouth", "closed")
    mx = mzx + sn * hr * .2
    if shape == "shock" or (talk > .1 and e["name"] in ("scared", "shocked")):
        # jaw dropped: a tall round O
        ell_path(c, mx, my + 12 * k, 13 * k, (19 + 6 * talk) * k); fill_ink(c, "4a1420", lw * .8)
        ell_path(c, mx, my + 22 * k, 7 * k, 6 * k); src(c, "e2707c"); c.fill()
    elif shape == "teeth":
        # snarl: lips pulled back over a row of teeth
        c.move_to(mx - 22 * k, my + 4 * k); c.curve_to(mx - 8 * k, my - 6 * k, mx + 8 * k, my - 6 * k, mx + 22 * k, my + 4 * k)
        c.curve_to(mx + 10 * k, my + 20 * k, mx - 10 * k, my + 20 * k, mx - 22 * k, my + 4 * k); c.close_path()
        fill_ink(c, "4a1420", lw * .8)
        pts = [(mx - 17 * k + i * 34 * k / 6, my + (1 if i % 2 == 0 else 9) * k) for i in range(7)]
        c.move_to(mx - 18 * k, my - 1 * k)
        for q in pts:
            c.line_to(*q)
        c.line_to(mx + 18 * k, my - 1 * k); c.close_path(); fill_ink(c, "ffffff", lw * .5)
    elif e["name"] in ("happy", "laugh", "love", "evil") or talk > .1:
        op = 10 + 18 * max(talk, .45)
        ell_path(c, mx, my + op * .3 * k, 16 * k, op * .5 * k); fill_ink(c, "4a1420", lw * .8)
        ell_path(c, mx + 2 * k, my + op * .6 * k + 6 * k, 9 * k, 13 * k); fill_ink(c, "e2707c", lw * .7)
    elif shape == "wavy":
        pts = [(mzx - 18 * k + i * 6 * k, my + 6 * k + (3 * k if i % 2 else -3 * k)) for i in range(7)]
        line(c, pts, INK, lw)
    elif shape == "smirk":
        sd = 1 if sn >= 0 else -1
        c.move_to(mzx - sd * 14 * k, my + 4 * k)
        c.curve_to(mzx, my + 9 * k, mzx + sd * 10 * k, my + 6 * k, mzx + sd * 20 * k, my - 6 * k)
        src(c, INK); c.set_line_width(lw); c.stroke()
    elif e.get("smile", 0.0) < -.3:
        curve(c, (mzx - 16 * k, my + 8 * k), (mzx, my - 2 * k), (mzx + 16 * k, my + 8 * k), INK, lw)
    else:
        curve(c, (mzx - 16 * k, my), (mzx, my + 8 * k), (mzx + 16 * k, my), INK, lw)
    # eyes + brows (pycairo eyes, smaller)
    for q in _dog_eyes(C, pose, J, k):
        ex, ey, erx, ery, eo = q["ex"], q["ey"], q["erx"], q["ery"], q["eo"]
        if q["mode"] == "smile":
            curve(c, (ex - erx, ey + 3), (ex, ey - ery), (ex + erx, ey + 3), INK, lw * 1.2)
        elif q["mode"] == "closed":
            curve(c, (ex - erx, ey), (ex, ey + 5 * k), (ex + erx, ey), INK, lw)
        else:
            ell_path(c, ex, ey, erx, ery); fill_ink(c, "ffffff", lw * .8)
            pr, px, py = q["pr"], q["px"], q["py"]
            if q["aimed"]:
                c.save(); ell_path(c, ex, ey, erx, ery); c.clip()
            ell_path(c, px, py, pr, pr); src(c, "1a0f12"); c.fill()
            ell_path(c, px - 2 * k, py - 2.5 * k, 2 * k, 2 * k)
            src(c, "ffffff"); c.fill()
            if q["aimed"]:
                c.restore()
        sd = q["side"]
        by = ey - 22 * k - e["brow"] * 7 * k
        bt = e["tilt"]
        inner_left = ex > hr * math.sin(J["ht"])
        y_in, y_out = by - bt * 5 * k, by + bt * 2 * k
        pts = [(ex - erx, y_in), (ex + erx, y_out)] if inner_left else [(ex - erx, y_out), (ex + erx, y_in)]
        line(c, pts, flat.darker(fur, .5), 6 * k)
    marks = e.get("marks", ())
    if "sweat" in marks:
        sx = -hr * .95
        ell_path(c, sx, -hr * .3 + (t * 30) % 20, 5 * k, 8 * k); fill_ink(c, "9be0ff", lw * .7)
    if "lines" in marks:                         # shock lines fanning out above the head
        for q in range(5):
            a = -math.pi * (.15 + .7 * q / 4)
            line(c, [(math.cos(a) * hr * 1.3, math.sin(a) * hr * 1.22), (math.cos(a) * hr * 1.55, math.sin(a) * hr * 1.45)],
                 INK, lw * 1.1)
    if "vein" in marks:                          # anger mark
        vx0, vy0 = (hr * .5 if sn <= .3 else -hr * .15), -hr * .62
        for q in range(4):
            ang = q * math.pi / 2 + .785
            c.new_sub_path(); c.arc(vx0 + math.cos(ang) * 6 * k, vy0 + math.sin(ang) * 6 * k, 5 * k,
                                    ang + math.pi * .55, ang + math.pi * 1.45)
            src(c, "d62f3a"); c.set_line_width(lw * 1.1); c.stroke()
    on_ = pose.get("cast_marks") or ()
    if "tears" in on_ or "tear-stream" in on_:       # Stage 0c: a drop under each eye (cast `marks:` only)
        for q in range(2):
            ex_ = d * hr * (.25 + .4 * q)
            yy = -hr * .05 + ((t * 55 + q * 11) % 30) * k
            ell_path(c, ex_, yy, 4 * k, 6 * k); fill_ink(c, "9be0ff", lw * .6)
    if "stars" in marks or "zzz" in marks:
        _marks.draw_new(c, marks, hr, hr, k * 1.1, sn, t, lw)
    c.restore()
    # collar with tag
    if "collar" in C["acc"]:
        col = C["acc"]["collar"] or "d63a3a"
        cx_, cy_ = G["hx"] - d * 6 * k * side, G["hy"] + hr * .82
        ell_path(c, cx_, cy_, hr * .62, 9 * k); fill_ink(c, col, lw)
        ell_path(c, cx_ + d * 10 * k * side, cy_ + 12 * k, 8 * k, 8 * k); fill_ink(c, "f5c542", lw * .8)


def _dog_eyes(C, pose, J, k):
    """The dog's visible eyes (head space, like eye_state): centre, white, pupil, mode, aimed, world points."""
    e = pose["expr"]
    G = _dog_geom(C, pose)
    hr = G["head_r"]
    look = pose.get("look")
    vx, vy = _eye_target({"head_rx": hr}, J, pose)
    hx_, hy_ = J["head"]
    hr_ = J.get("head_rot", 0.0)
    out = []
    for sd in (-1, 1):
        a = J["ht"] + sd * .45
        dep = math.cos(a)
        if dep < .1:
            continue
        ex = hr * .82 * math.sin(a)
        ey = -hr * .2
        wf = .5 + .5 * dep
        eo = e["open"] * (1 - pose.get("blink", 0.0))
        erx, ery = 12 * k * wf, 14 * k * min(1.35, max(eo, .4))
        pr = 7 * k * e["pupil"]
        mode = "smile" if e.get("eyes") == "smile" else "closed" if eo < .15 else "open"
        aimed = look is not None and not e.get("glance")
        if aimed:
            wc = _rot((ex, ey), hr_)
            v = _rot((look[0] - (hx_ + wc[0]), look[1] - (hy_ + wc[1])), -hr_)
            px, py = aim_pupil(ex, ey, max(erx - pr, erx * PUPIL_MIN_X), max(ery - pr, ery * PUPIL_MIN_Y), v)
        else:
            px, py = ex + vx * (erx - pr), ey + vy * (ery - pr)
        wc = _rot((ex, ey), hr_)
        wp = _rot((px, py), hr_)
        out.append(dict(side=sd, ex=ex, ey=ey, erx=erx, ery=ery, eo=eo, pr=pr, px=px, py=py, mode=mode, aimed=aimed,
                        wc=(hx_ + wc[0], hy_ + wc[1]), wp=(hx_ + wp[0], hy_ + wp[1])))
    return out


def dog_eye_points(C, pose):
    G = _dog_geom(C, pose)
    J = dict(head=(G["hx"], G["hy"]), ht=pose.get("ht", pose["f"]) * 1.1, head_rot=pose.get("tilt", 0.0))
    k = C["height"]
    return [{"c": q["wc"], "p": q["wp"], "mode": q["mode"], "aimed": q["aimed"], "r": (q["erx"], q["ery"]),
             "lid": round((1 - q["eo"] / .8) * .95, 3) if q["eo"] < .8 else 0.0} for q in _dog_eyes(C, pose, J, k)]


def dog_anchors(C, pose):
    G = _dog_geom(C, pose)
    hr = G["head_r"]
    face = (G["hx"] - hr * 1.4, G["hy"] - hr * 1.15, G["hx"] + hr * 1.4, G["hy"] + hr * 1.05)
    body = (min(face[0], G["bx"] - G["body_len"] - 40), face[1], max(face[2], G["bx"] + G["body_len"] + 40), G["g"])
    return {"face": face, "body": body, "hands": [], "feet": [(G["bx"] - G["body_len"], G["g"] - 20,
                                                              G["bx"] + G["body_len"], G["g"])], "held": [],
            "head_centre": (G["hx"], G["hy"])}


# ------------------------------------------------------------------ ghost (Saaya)
def _ghost_geom(C, pose):
    h = C["height"]
    g = pose.get("ground", 0.0)
    t = pose.get("t", 0.0)
    hover = 40 * h + 12 * math.sin(t * 2.4)
    hr = 80 * h
    hx_ = pose.get("x", 0.0)
    hy_ = g - hover - 470 * h
    return dict(h=h, g=g, hover=hover, hr=hr, hx=hx_, hy=hy_, hem=g - hover)


def draw_ghost(c, C, pose, lw, light, rim_col=None, shadow=None):
    G = _ghost_geom(C, pose)
    t = pose.get("t", 0.0)
    h, hr = G["h"], G["hr"]
    sn = math.sin(pose.get("ht", pose["f"]) * 1.1)
    base, dark = C["ghost"], C["ghost_d"]
    if shadow:
        ell_path(c, G["hx"], G["g"] + 2, 120 * h, 14 * h); _shadow_src(c, shadow); c.fill()
    hx_, hy_, hem = G["hx"], G["hy"], G["hem"]
    wl = hr * 1.75
    sway = 14 * h * math.sin(t * 2.0)

    def body():
        c.move_to(hx_ - hr, hy_)
        c.curve_to(hx_ - hr, hy_ - hr * 1.38, hx_ + hr, hy_ - hr * 1.38, hx_ + hr, hy_)
        c.curve_to(hx_ + hr * 1.15, hy_ + 180 * h, hx_ + wl + sway, hem - 120 * h, hx_ + wl + sway, hem)
        n = 7
        for i in range(n + 1):
            x = hx_ + wl + sway - i * (2 * wl) / n
            y = hem + (22 * h if i % 2 else -8 * h) + 8 * h * math.sin(t * 6 + i)
            c.line_to(x + sway * .5 * (i / n), y)
        c.curve_to(hx_ - wl, hem - 120 * h, hx_ - hr * 1.15, hy_ + 180 * h, hx_ - hr, hy_)
        c.close_path()
    # arms (sleeve flaps)
    g = pose.get("gesture", "none")
    for sd in (-1, 1):
        sh = (hx_ + sd * hr * .95, hy_ + 120 * h)
        if g in ("hands-up", "wave", "cower") or pose["expr"]["name"] in ("angry", "scared"):
            tip = (hx_ + sd * hr * 1.9, hy_ - 10 * h + 10 * h * math.sin(t * 5 + sd))
        else:
            tip = (hx_ + sd * hr * 1.6, hy_ + 260 * h + 10 * h * math.sin(t * 3 + sd))
        limb(c, [sh, lerp(sh, tip, .5), tip], [44 * h, 38 * h, 26 * h], base, lw, dark, light)
    cel(c, body, base, dark, lw, light, hr * .3)
    if rim_col:
        rim(c, body, rim_col, light, 5)
    # face
    C2, J = _ghost_face(C, pose)
    c.save(); c.translate(*J["head"])
    # hollow eye rings (spooky but cute)
    for sd in (-1, 1):
        a = J["ht"] + sd * .42
        if math.cos(a) < .08:
            continue
        ell_path(c, hr * .9 * .98 * math.sin(a), 0, 27 * h * (.5 + .5 * math.cos(a)), 30 * h)
        src(c, mix(dark, "6a7090", .35)); c.fill()
    _face(c, C2, J, pose, lw)
    c.restore()


def _ghost_face(C, pose):
    """(C2, J) the ghost's face is drawn with (_face, eye_state)."""
    G = _ghost_geom(C, pose)
    h, hr = G["h"], G["hr"]
    J = dict(head=(G["hx"], G["hy"] - 10 * h), ht=pose.get("ht", pose["f"]) * 1.1, head_rot=0.0)
    C2 = dict(C, head_rx=hr * .9, head_ry=hr, hs=h * 1.05, eye_scale=1.25, lashes=False, moustache=None, beard=None,
              kind="creature", acc={}, lip="2a1f3a")
    return C2, J


def ghost_anchors(C, pose):
    G = _ghost_geom(C, pose)
    hr = G["hr"]
    face = (G["hx"] - hr * 1.05, G["hy"] - hr * 1.1, G["hx"] + hr * 1.05, G["hy"] + hr * .95)
    body = (G["hx"] - hr * 2.0, face[1], G["hx"] + hr * 2.0, G["hem"] + 30)
    return {"face": face, "body": body, "hands": [], "feet": [], "held": [], "head_centre": (G["hx"], G["hy"])}


# ------------------------------------------------------------------ convenience
def figure_height(C):
    """Standing height in units (ground to the top of the hair)."""
    if C["kind"] == "animal":
        G = _dog_geom(C, dict(f=.9, ground=0.0))
        return -(G["hy"] - G["head_r"] * 1.1)
    if C["kind"] == "creature":
        G = _ghost_geom(C, dict(f=0.0, ground=0.0, t=0.0))
        return -(G["hy"] - G["hr"] * 1.4)
    return C["stand_height"] + C["head_ry"] * C["hair_top"]


# G15: the face bands of full / medium / two-shot framing (engine/framing.py BANDS) were tuned on the cartoon
# proportions (the face box is 22-33 % of the standing figure). A realistic figure (detail: high, ~7.5 heads) has a
# smaller head: a medium still cuts between the hips and the knees, so its face is a smaller share of the frame.
BAND_REF_SHARE = .22


def head_share(C):
    """Face box height (anchors' face: hair top to chin) as a share of the standing figure height."""
    if C["kind"] != "human":
        return 1.0
    ry = C["head_ry"]
    fh = ry * (1.0 + C["hair_top"]) + ry * (1.12 if C.get("beard") else 1.0)
    return fh / max(1.0, figure_height(C))


def face_band_k(C):
    """Scale of the full / medium / two-shot face bands for a character: 1.0 for the cartoon proportions, the
    head share over BAND_REF_SHARE for a smaller-headed (realistic) figure."""
    return round(min(1.0, head_share(C) / BAND_REF_SHARE), 4)


def head_centre_height(C):
    """Height of the head centre above the ground in a neutral standing pose (units)."""
    if C["kind"] == "animal":
        return -_dog_geom(C, dict(f=.9, ground=0.0))["hy"]
    if C["kind"] == "creature":
        return -_ghost_geom(C, dict(f=0.0, ground=0.0, t=0.0))["hy"]
    return C["head_centre"]


def render(c, C, x, ground, k, lw_px=None, light=None, rim_col=None, shadow=None, **pose_kw):
    """Place and draw a character: root at design (x, ground), k design px per unit. -> (pose, J, anchors in design
    coordinates)."""
    c.save(); c.translate(x, ground); c.scale(k, k)
    pose = make_pose(C, **pose_kw)
    J = solve(C, pose) if C["kind"] == "human" else None
    lw = (lw_px / k) if lw_px else flat.ink_width(k)
    draw(c, C, J, pose, lw, light, rim_col, shadow=shadow)
    c.restore()
    a = anchors(C, J, pose)

    def tr(b):
        return (x + b[0] * k, ground + b[1] * k, x + b[2] * k, ground + b[3] * k)
    out = {"face": tr(a["face"]), "body": tr(a["body"]), "hands": [tr(b) for b in a["hands"]],
           "feet": [tr(b) for b in a["feet"]], "held": [(n, tr(b)) for n, b in a["held"]]}
    return pose, J, out
