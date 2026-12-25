"""Action clips: movements as data (architecture.md section 3, ROADMAP Stage 0b).

One YAML file per clip in engine/library/clips/ (loaded by engine/library.py). Four kinds:

    gesture   a held or periodic arm / hand configuration: cast `gesture: <id>` (unchanged), or played for a while
              with cast `do:`. clap, wave, scratch-head and fist (the periodic gestures) are data now.
    move      a timed one-character clip with anticipation, action and settle (drink, sneeze, throw-chappal)
    loop      a cyclic clip repeated until its end (typing, dance, bicep curls); `dur` omitted: to the shot's end
    verb      a two-person clip with roles (slap, push, ruler-hit); handshake and hug are the contact verbs
              (engine/contact.py), listed here as `builtin` entries

Episode syntax (format 2):

    cast:
      - who: pappu
        do:
          - {clip: drink, at: "0.4s"}                       # a move: its own length (dur), or dur: "2s"
          - {clip: typing, at: "2.5s", dur: "3s"}           # a loop for 3 s (times: 4 = four cycles)
          - {clip: point, at: "1s", dur: "1.2s"}            # any gesture, played and blended in and out
    action:
      - {clip: slap, who: [mummy, pappu], at: "0.8s"}       # a verb: roles in order (or roles: {slapper: mummy})

Everything a clip says is in rig units of the character doing it (rule 2): anchors on its own skeleton (shoulder,
mouth, ear, cheek, chest, hip, knee, over-head, ...) plus offsets in body units (U arm length, upper, fore, torso,
sw, hipw, hand_r, rx / ry head radii, leg; px only for the legacy gestures), so one clip fits every human body
(kid, old, heavy, saree, the detail tier). `dx` is signed towards the arm's own side, `fwd` along the facing.
A key's `ease` shapes the move INTO it (inout, in, out, snap, back, linear, hold). Sound cues land on the exact
frame of their key (the clip's start is snapped to the frame grid). Only flying is out of scope.
"""
from __future__ import annotations

import math

from . import library
from . import marks as _marks
from .anim import tsec

KINDS = ("gesture", "move", "loop", "verb")
KEYS = {"id", "aliases", "summary", "needs", "fallback", "sort", "kind", "tags", "dur", "cycle", "blend", "item",
        "hands", "arms", "body", "face", "mood", "marks", "sound", "fx", "release", "wear", "roles", "tracks",
        "space", "hit", "builtin", "applies_to", "hold_item", "speed", "legacy", "loop_sound", "overshoot"}
TRACK_KEYS = {"arms", "body", "face", "mood", "marks", "sound", "fx", "release", "wear", "item", "hold_item"}
ROLES = ("main", "other")
ANCHORS = ("shoulder", "shoulder-other", "head", "mouth", "nose", "eye", "ear", "ear-other", "cheek", "cheek-other",
           "forehead", "chin", "over-head", "behind-head", "neck", "chest", "chest-other", "belly", "pelvis", "hip",
           "hip-other", "knee", "knee-other", "ankle", "ground", "front", "hand", "hand-other", "palm")
UNITS = ("U", "upper", "fore", "torso", "sw", "hipw", "hand_r", "rx", "ry", "leg", "px")
HANDS = ("relax", "grip", "fist", "open", "open-up", "open-flat", "palm", "palm-face", "point", "point-up", "thumb",
         "pinch", "hip", "shake")
EASES = ("inout", "in", "out", "snap", "back", "linear", "hold")
ELBOWS = ("out", "down", "in", "up", "back")
SWIVEL_Z = .3                # the camera-ward share of every elbow preference (a continuous swivel, never a flip)
DOWN_REACH = .6              # rule down: a hand close to the body is held out in front at least this share of the reach
MIN_REACH = .35              # every other rule: a hand this close to its shoulder is out in front (never through it)
BODY_CH = ("crouch", "squat", "lean", "lean_x", "hp", "tilt", "bob", "weight", "lift", "lift_other", "item_lift",
           "turn")
FACE_SET = ("mouth", "eyes")
FACE_ADD = ("open", "brow", "smile", "pupil", "tilt")
MOUTHS = ("closed", "small", "wide", "round", "grin", "teeth", "shock", "wavy", "flat", "pursed", "tongue",
          "forced", "crooked", "smirk", "small-side", "shout")
EYES = ("closed", "smile", "angry", "x", "heart", "open")
MARKS = _marks.MARKS        # Stage 0c: every face mark (engine/marks.py), stars and zzz included
# a gesture played with `do:` comes in on a slower acting curve than a mood change (a wave travels from the hip to
# over the head: about 18 frames of act and overshoot keep the hand under ~40 design px a frame)
PLAY_PROF = dict(antic=3, act=14, over=4, settle=6, a=.08, o=.08, freeze=False)
WEAR_SETTLE = .12           # wear `from`: the carried item settles onto the body over this share of the clip
BLEND = .25                  # s: a loop / a played gesture blends in and out over this long
DEFAULT_DUR = 1.2
SPACE = ("reach", "close", "none")
VOICE_GAIN = 1.0
# a two-person clip's actor whose aimed point on the partner (a tall partner's cheek) is above its reach hops up for
# the hit: HOP_REACH of the arm's length is what the hop brings the point within, HOP_MAX leg lengths the highest it
# goes; it leaves the ground HOP_UP of the clip before the hit, hangs HOP_HOLD and is down HOP_DOWN later
HOP_REACH = .92
HOP_MAX = .8
HOP_UP, HOP_HOLD, HOP_DOWN = .12, .04, .16


def _num(v, default=0.0, lo=None, hi=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def _secs(v, default):
    if v is None:
        return default
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    try:
        s = str(v).strip().lower()
        return float(s[:-1]) if s.endswith("s") else float(s)
    except (TypeError, ValueError):
        return default


# ------------------------------------------------------------------ checking (library family "clips")
def _term(t, axis, fid, warns):
    """A gesture coordinate term: {k, u} (k x unit), {px}, or {amp, f, abs, phase} (a sine of the gesture clock)."""
    if isinstance(t, (int, float)) and not isinstance(t, bool):
        return {"px": float(t), "sided": axis == "x"}
    if not isinstance(t, dict):
        warns.append(f"{fid}: a coordinate term must be a mapping (ignored)")
        return None
    out = {"sided": bool(t.get("sided", axis == "x"))}
    if "amp" in t:
        out.update(amp=float(_num(t["amp"])), f=float(_num(t.get("f", 1.0))), abs=bool(t.get("abs", False)),
                   phase=float(_num(t.get("phase", 0.0))))
        u = t.get("u", "px")
        out["unit"] = u if u in UNITS else "px"
    elif "px" in t:
        out["px"] = _num(t["px"])
    else:
        u = t.get("u", "U")
        if u not in UNITS:
            warns.append(f"{fid}: unknown unit '{u}' (U used)")
            u = "U"
        out.update(k=_num(t.get("k", 0.0)), unit=u)
    return out


def _hand_spec(h, fid, warns):
    """A gesture's hand: {to, dx, dy, units, x: [terms], y: [terms], hand, held, mirror}."""
    if not isinstance(h, dict):
        return None
    a = str(h.get("to", "shoulder"))
    if a not in ANCHORS:
        warns.append(f"{fid}: unknown anchor '{a}' (shoulder used)")
        a = "shoulder"
    u = h.get("units", "U")
    if u not in UNITS:
        warns.append(f"{fid}: unknown unit '{u}' (U used)")
        u = "U"
    xs = [_term(t, "x", fid, warns) for t in (h.get("x") or [])]
    ys = [_term(t, "y", fid, warns) for t in (h.get("y") or [])]
    if "dx" in h:
        xs.insert(0, {"k": _num(h["dx"]), "unit": u, "sided": True})
    if "dy" in h:
        ys.insert(0, {"k": _num(h["dy"]), "unit": u, "sided": False})
    if "fwd" in h:
        xs.append({"k": _num(h["fwd"]), "unit": u, "sided": False, "fwd": True})
    hand = str(h.get("hand", "open"))
    if hand not in HANDS:
        warns.append(f"{fid}: unknown hand shape '{hand}' (open used)")
        hand = "open"
    out = {"to": a, "x": [t for t in xs if t], "y": [t for t in ys if t], "hand": hand,
           "held": str(h["held"]) if h.get("held") else None}
    if isinstance(h.get("via"), dict):
        # played with `do:`, the hand travels through this point on its way in and out (hold-ears: under the chin,
        # never across the eyes)
        out["via"] = _hand_spec(dict(h["via"], hand=hand), fid, warns)
    return out


def _ease_of(v, fid, warns):
    e = str(v or "inout")
    if e not in EASES:
        warns.append(f"{fid}: unknown ease '{e}' (inout used)")
        e = "inout"
    return e


def _arm_keys(keys, fid, warns):
    out = []
    for k in keys or []:
        if not isinstance(k, dict):
            continue
        q = {"u": _num(k.get("u", 0.0), 0.0, 0.0, 1.0), "ease": _ease_of(k.get("ease"), fid, warns)}
        if k.get("at") in ("home", "rest", "hold") or (not k.get("to") and "at" in k):
            q["home"] = True
        else:
            a = str(k.get("to", "shoulder"))
            if a.startswith("partner:"):
                pa = a.split(":", 1)[1]
                if pa not in ANCHORS:
                    warns.append(f"{fid}: unknown partner anchor '{pa}' (head used)")
                    pa = "head"
                q["partner"] = pa
            elif a not in ANCHORS:
                warns.append(f"{fid}: unknown anchor '{a}' (shoulder used)")
                a = "shoulder"
            q["to"] = a
            u = k.get("units", "U")
            if u not in UNITS:
                warns.append(f"{fid}: unknown unit '{u}' (U used)")
                u = "U"
            q.update(dx=_num(k.get("dx")), dy=_num(k.get("dy")), fwd=_num(k.get("fwd")), units=u)
        if k.get("hand") is not None:
            hs = str(k["hand"])
            if hs not in HANDS:
                warns.append(f"{fid}: unknown hand shape '{hs}' (ignored)")
            else:
                q["hand"] = hs
        if "rot" in k:
            q["rot"] = _num(k["rot"])
        if "jitter" in k:
            q["jitter"] = _num(k["jitter"])
        if "strike" in k:
            if q.get("partner") and "rot" in q:
                q["strike"] = _num(k["strike"], .75, 0.0, 1.0)
            else:
                warns.append(f"{fid}: `strike` needs a partner anchor (to: partner:<anchor>) and `rot` (ignored)")
        if k.get("elbow") is not None:
            if str(k["elbow"]) in ELBOWS:
                q["elbow"] = str(k["elbow"])
            else:
                warns.append(f"{fid}: elbow must be one of {', '.join(ELBOWS)} (ignored)")
        out.append(q)
    out.sort(key=lambda q: q["u"])
    return out


def _num_keys(keys, chans, fid, warns):
    out = []
    for k in keys or []:
        if not isinstance(k, dict):
            continue
        q = {"u": _num(k.get("u", 0.0), 0.0, 0.0, 1.0), "ease": _ease_of(k.get("ease"), fid, warns)}
        for c in k:
            if c in ("u", "ease"):
                continue
            if c not in chans:
                warns.append(f"{fid}: unknown channel '{c}' (ignored)")
                continue
            q[c] = _num(k[c])
        out.append(q)
    out.sort(key=lambda q: q["u"])
    return out


def _face(ws, fid, warns):
    out = []
    for w in ws or []:
        if not isinstance(w, dict):
            continue
        q = {"from": _num(w.get("from", w.get("u", 0.0)), 0.0, 0.0, 1.0),
             "to": _num(w.get("to", 1.0), 1.0, 0.0, 1.0)}
        if w.get("mouth") is not None:
            if str(w["mouth"]) in MOUTHS:
                q["mouth"] = str(w["mouth"])
            else:
                warns.append(f"{fid}: unknown mouth '{w['mouth']}' (ignored)")
        if w.get("eyes") is not None:
            if str(w["eyes"]) in EYES:
                q["eyes"] = str(w["eyes"])
            else:
                warns.append(f"{fid}: unknown eyes '{w['eyes']}' (ignored)")
        if w.get("mood") is not None:
            q["mood"] = str(w["mood"])
        mk = [str(m) for m in (w.get("marks") or [])]
        bad = [m for m in mk if m not in MARKS]
        if bad:
            warns.append(f"{fid}: unknown marks {bad} (ignored)")
        if mk:
            q["marks"] = [m for m in mk if m in MARKS]
        for a in FACE_ADD:
            if a in w:
                q.setdefault("add", {})[a] = _num(w[a])
        out.append(q)
    return out


def _cues(cs, fid, warns, what):
    out = []
    for c in cs or []:
        if not isinstance(c, dict):
            continue
        q = dict(c)
        q["u"] = _num(c.get("u", 0.0), 0.0, 0.0, 1.0)
        if what == "sound":
            if not isinstance(c.get("synth"), dict):
                warns.append(f"{fid}: a sound cue needs synth: {{type, ...}} (ignored)")
                continue
            q["synth"] = {k: v for k, v in c["synth"].items() if isinstance(v, (int, float, str, list))}
            q["name"] = str(c.get("name") or f"clip-{fid}")
            q["gain"] = _num(c.get("gain", 1.0), 1.0, 0.0, 2.0)
            if "every" in c:
                q["every"] = _num(c["every"], .2, .04, 5.0)
                q["until"] = _num(c.get("until", 1.0), 1.0, 0.0, 1.0)
        else:
            from . import fx as fx_mod
            if c.get("id") not in fx_mod.LIFE:
                warns.append(f"{fid}: unknown fx '{c.get('id')}' (ignored)")
                continue
        out.append(q)
    return out


def _track(raw, fid, warns):
    tr = {}
    arms = raw.get("arms") or {}
    if isinstance(arms, dict):
        for r, ks in arms.items():
            role = {"gesture": "main"}.get(r, r)
            if role not in ROLES:
                warns.append(f"{fid}: arm role '{r}' must be main or other (ignored)")
                continue
            tr.setdefault("arms", {})[role] = _arm_keys(ks, fid, warns)
    if raw.get("body"):
        tr["body"] = _num_keys(raw["body"], BODY_CH, fid, warns)
    if raw.get("face"):
        tr["face"] = _face(raw["face"], fid, warns)
    if raw.get("mood"):
        tr["mood"] = str(raw["mood"])
    mk = [str(m) for m in (raw.get("marks") or [])]
    if mk:
        tr["marks"] = [m for m in mk if m in MARKS]
    if raw.get("sound"):
        tr["sound"] = _cues(raw["sound"], fid, warns, "sound")
    if raw.get("fx"):
        tr["fx"] = _cues(raw["fx"], fid, warns, "fx")
    if isinstance(raw.get("release"), dict):
        r = raw["release"]
        tr["release"] = {"u": _num(r.get("u", .5), .5, 0.0, 1.0), "v": [_num(x) for x in (r.get("v") or [600, -600])][:2],
                         "spin": _num(r.get("spin", 720))}
    if isinstance(raw.get("wear"), dict):
        w = raw["wear"]
        tr["wear"] = {"u": _num(w.get("u", .5), .5, 0.0, 1.0), "item": str(w.get("item", "")),
                      "keep": bool(w.get("keep", True))}
        if w.get("from") is not None:
            # carried in both hands from this u until it is put on at u (headphones lifted over the head)
            tr["wear"]["from"] = min(tr["wear"]["u"], _num(w["from"], 0.0, 0.0, 1.0))
    it = raw.get("item")
    if isinstance(it, dict):
        acc = [str(a) for a in (it.get("accept") or ([it["default"]] if it.get("default") else []))]
        tr["item"] = {"accept": acc, "default": str(it.get("default") or (acc[0] if acc else "")) or None,
                      "state": str(it["state"]) if it.get("state") else None,
                      "as": str(it["as"]) if it.get("as") else None}
    elif isinstance(it, str):
        tr["item"] = {"accept": [it], "default": it, "state": None, "as": None}
    if raw.get("hold_item") is not None:
        tr["hold_item"] = bool(raw["hold_item"])
    return tr


def _check(raw, e, warns):
    fid = e["id"]
    for k in raw:
        if k not in KEYS:
            warns.append(f"{fid}: unknown key '{k}' (ignored)")
    kind = str(raw.get("kind", "move"))
    if kind not in KINDS:
        warns.append(f"{fid}: unknown kind '{kind}' (move used)")
        kind = "move"
    e["kind"] = kind
    e["tags"] = [str(t) for t in (raw.get("tags") or [])]
    e["sort"] = int(_num(raw.get("sort", 1000), 1000))
    e["legacy"] = bool(raw.get("legacy", False))
    e["dur"] = _num(raw.get("dur", DEFAULT_DUR), DEFAULT_DUR, .2, 30.0)
    e["cycle"] = _num(raw.get("cycle", e["dur"]), e["dur"], .1, 10.0)
    e["blend"] = _num(raw.get("blend", BLEND), BLEND, 0.0, 2.0)
    # a gesture played with do:: its acting overshoot (0: it lands without swinging past, e.g. hands at the ears)
    e["overshoot"] = _num(raw.get("overshoot", PLAY_PROF["o"]), PLAY_PROF["o"], 0.0, .3)
    e["hit"] = _num(raw["hit"], None, 0.0, 1.0) if raw.get("hit") is not None else None
    e["builtin"] = str(raw["builtin"]) if raw.get("builtin") else None
    e["space"] = str(raw.get("space", "reach")) if str(raw.get("space", "reach")) in SPACE else "reach"
    ap = raw.get("applies_to") or {}
    e["applies_to"] = [str(x) for x in (ap.get("kind") if isinstance(ap, dict) else None) or ["human"]]
    if kind == "gesture":
        hs = raw.get("hands") or {}
        out = {}
        for r, h in (hs.items() if isinstance(hs, dict) else ()):
            role = {"gesture": "main"}.get(r, r)
            if role not in ROLES:
                warns.append(f"{fid}: hand role '{r}' must be main or other (ignored)")
                continue
            if isinstance(h, dict) and h.get("mirror"):
                out[role] = "mirror"
                continue
            sp = _hand_spec(h, fid, warns)
            if sp:
                out[role] = sp
        if out.get("main") == "mirror":
            warns.append(f"{fid}: the main hand cannot mirror (dropped)")
            out.pop("main")
        e["hands"] = out
        if not out and not e["builtin"]:
            warns.append(f"{fid}: a gesture needs hands (skipped)")
            return None
    if kind == "verb":
        roles = [str(r) for r in (raw.get("roles") or [])]
        if len(roles) != 2:
            warns.append(f"{fid}: a verb needs two roles (skipped)")
            return None
        e["roles"] = roles
        trs = raw.get("tracks") or {}
        if not isinstance(trs, dict):
            trs = {}
        for r in trs:
            if str(r) not in roles:
                warns.append(f"{fid}: tracks has role '{r}', not one of the verb's roles ({', '.join(roles)}) "
                             f"(ignored)")
        for k in ("arms", "body", "face", "sound", "fx"):
            if raw.get(k):
                warns.append(f"{fid}: a verb puts '{k}' under tracks: {{<role>: ...}} (top-level '{k}' ignored)")
        e["tracks"] = {}
        for r in roles:
            t_ = trs.get(r) or {}
            for k in t_:
                if k not in TRACK_KEYS:
                    warns.append(f"{fid}: unknown track key '{k}' in role {r} (ignored)")
            e["tracks"][r] = _track(t_, fid, warns)
    else:
        for k in ("tracks", "roles"):
            if raw.get(k):
                warns.append(f"{fid}: '{k}' is only for a two-person clip (kind: verb); a {kind} puts arms, body, "
                             f"face, sound and fx at the top level (ignored)")
        e["roles"] = ["self"]
        e["tracks"] = {"self": _track(raw, fid, warns)}
        tr0 = e["tracks"]["self"]
        if kind in ("move", "loop") and not any(tr0.get(k) for k in ("arms", "body", "face", "mood", "marks",
                                                                      "sound", "fx", "release", "wear", "item")):
            warns.append(f"{fid}: the clip moves nothing (no arms, body, face, sound or fx): it plays nothing")
    sp = raw.get("speed")
    e["speed"] = _num(sp, 1.0, .25, 4.0) if sp is not None else 1.0
    e["_catalog"] = ("kind", "dur_s", "roles_c", "item_c", "tags")
    e["dur_s"] = (round(e["cycle"], 3) if kind in ("loop", "gesture") else round(e["dur"], 3))
    e["roles_c"] = e["roles"] if kind == "verb" else None
    its = [t.get("item") for t in e["tracks"].values() if t.get("item")]
    e["item_c"] = its[0]["accept"] if its else None
    return e


library.register("clips", _check)


def load():
    return library.load("clips")


def get(cid):
    return library.get("clips", cid)


def ids(kind=None):
    ent = load()
    return [k for k in library.ids("clips") if kind is None or ent[k]["kind"] == kind]


def resolve(word):
    """A clip name -> (id, how) by id, alias or nearest id / alias; a rig gesture name -> (name, 'gesture')."""
    if word is None:
        return None, None
    i, how = library.nearest("clips", word)
    if i:
        return i, how
    from . import rig
    w = library.canon(word)
    if w in rig.GESTURES:
        return w, "gesture"
    return None, None


def all_names():
    """Every name `do:` accepts: clip ids and every gesture."""
    from . import rig
    return sorted(set(ids()) | set(rig.GESTURES) - {"none"})


# ------------------------------------------------------------------ data gestures (rig.gesture_targets dispatch)
_GCACHE = {"src": None, "ids": frozenset()}


def data_gestures():
    """Ids of the gestures drawn from data (cached per registry load)."""
    ent = load()
    if _GCACHE["src"] is not ent:
        _GCACHE["src"] = ent
        _GCACHE["ids"] = frozenset(k for k, e in ent.items() if e["kind"] == "gesture" and e.get("hands"))
    return _GCACHE["ids"]


def _unit(C, u):
    if u == "U":
        return C["upper"] + C["fore"]
    if u == "rx":
        return C["head_rx"]
    if u == "ry":
        return C["head_ry"]
    if u == "px":
        return 1.0
    return C[u]


def anchor(C, J, name, arm, sg):
    """World (rig) point of a named anchor on skeleton J, for arm `arm` ('R' / 'L') whose own side is sg (+1: screen
    right). '-other' anchors are on the other side of the body."""
    other = "L" if arm == "R" else "R"
    rx, ry = C["head_rx"], C["head_ry"]
    hd = J["head"]
    ht = J.get("ht", 0.0)
    ro = J.get("head_rot", 0.0)

    def head_pt(x, y):
        c, s = math.cos(ro), math.sin(ro)
        return (hd[0] + x * c - y * s, hd[1] + x * s + y * c)
    face_x = rx * .9 * math.sin(ht)
    if name == "shoulder":
        return J["sh"][arm]
    if name == "shoulder-other":
        return J["sh"][other]
    if name == "head":
        return hd
    if name == "mouth":
        return head_pt(face_x, 44 * C.get("hs", 1.0))
    if name == "nose":
        return head_pt(face_x * 1.05, ry * .25)
    if name == "eye":
        return head_pt(face_x * .9, -ry * .02)
    if name == "ear":
        return head_pt(sg * rx * .92, ry * .08)
    if name == "ear-other":
        return head_pt(-sg * rx * .92, ry * .08)
    if name == "cheek":
        return head_pt(face_x * .5 + sg * rx * .62, ry * .32)
    if name == "cheek-other":
        return head_pt(face_x * .5 - sg * rx * .62, ry * .32)
    if name == "forehead":
        return head_pt(face_x * .6, -ry * .5)
    if name == "chin":
        return head_pt(face_x * .7, ry * .92)
    if name == "over-head":
        return head_pt(0.0, -ry * 1.75)
    if name == "behind-head":
        return head_pt(-J["dirx"] * rx * .5, -ry * .3)
    if name == "neck":
        return J.get("neck_top", J["C"])
    if name == "chest":
        return J["C"]
    if name == "chest-other":
        return (J["C"][0] - sg * C["sw"] * .45, J["C"][1] + C["torso"] * .15)
    if name == "belly":
        return (J["P"][0], J["P"][1] - C["torso"] * .3)
    if name == "pelvis":
        return J["P"]
    if name == "hip":
        return (J["P"][0] + sg * C["hipw"], J["P"][1])
    if name == "hip-other":
        return (J["P"][0] - sg * C["hipw"], J["P"][1])
    if name == "knee":
        return J["knee"][arm]
    if name == "knee-other":
        return J["knee"][other]
    if name == "ankle":
        return J["ankle"][arm]
    if name == "ground":
        return (J["P"][0], max(J["ankle"]["R"][1], J["ankle"]["L"][1]) + C["ankle_h"])
    if name == "front":
        U = C["upper"] + C["fore"]
        return (J["C"][0] + J["dirx"] * U * .55 * max(.35, abs(J["st"])), J["C"][1] + C["torso"] * .2)
    if name in ("hand", "palm"):
        return J["hand"][arm]
    if name == "hand-other":
        return J["hand"][other]
    return J["sh"][arm]


def _coord(base, terms, sg, t, C, J):
    """anchor + sg x (sum of the sided terms) + each unsided term in order (the order keeps the legacy gestures'
    floating point sums bit-identical)."""
    v = base
    sided = [tm for tm in terms if tm["sided"]]
    if sided:
        S = 0.0
        for tm in sided:
            S = S + _term_val(tm, t, C, J)
        v = v + sg * S
    for tm in terms:
        if not tm["sided"]:
            x = _term_val(tm, t, C, J)
            if tm.get("fwd"):
                x = J["dirx"] * x * max(.35, abs(J["st"]))
            v = v + x
    return v


def _term_val(tm, t, C, J):
    if "amp" in tm:
        w = math.sin(t * tm["f"] + tm["phase"]) if tm["phase"] else math.sin(t * tm["f"])
        a = tm["amp"] if tm.get("unit", "px") == "px" else tm["amp"] * _unit(C, tm["unit"])
        return a * abs(w) if tm["abs"] else a * w
    if "px" in tm:
        return tm["px"]
    return _unit(C, tm["unit"]) * tm["k"]


def gesture_into(C, J, pose, gesture, gk, ok, gs, t, hands, kinds, held):
    """rig.gesture_targets for a data gesture: fills hands / kinds / held in place."""
    e = get(gesture)
    hs = e["hands"]
    for role, arm, sg in (("main", gk, gs), ("other", ok, -gs)):
        sp = hs.get(role)
        if sp is None:
            continue
        if sp == "mirror":
            sp = hs["main"]
        base = anchor(C, J, sp["to"], arm, sg)
        hands[arm] = (_coord(base[0], sp["x"], sg, t, C, J), _coord(base[1], sp["y"], 1, t, C, J))
        if sp.get("via"):
            v = sp["via"]
            vb = anchor(C, J, v["to"], arm, sg)
            pose.setdefault("_via", {})[arm] = (_coord(vb[0], v["x"], sg, t, C, J), _coord(vb[1], v["y"], 1, t, C, J))
        kinds[arm] = sp["hand"]
        if sp.get("held"):
            held[arm] = sp["held"]


# ------------------------------------------------------------------ easing and key evaluation
def _smooth(x):
    x = 0.0 if x <= 0 else 1.0 if x >= 1 else x
    return x * x * x * (x * (6 * x - 15) + 10)


def ease(kind, s):
    s = 0.0 if s <= 0 else 1.0 if s >= 1 else s
    if kind == "linear":
        return s
    if kind == "in":
        return s * s * s
    if kind == "out":
        return 1 - (1 - s) ** 3
    if kind == "snap":
        return 1 - (1 - s) ** 4
    if kind == "back":
        c1 = 1.70158
        c3 = c1 + 1
        return 1 + c3 * (s - 1) ** 3 + c1 * (s - 1) ** 2
    if kind == "hold":
        return 0.0 if s < 1 else 1.0
    return _smooth(s)


def _seg(keys, u):
    """-> (key a, key b, eased s) of the segment holding u (keys sorted by u)."""
    if u <= keys[0]["u"]:
        return keys[0], keys[0], 1.0
    for a, b in zip(keys, keys[1:]):
        if u <= b["u"]:
            span = b["u"] - a["u"]
            s = 1.0 if span <= 1e-9 else (u - a["u"]) / span
            return a, b, ease(b["ease"], s)
    return keys[-1], keys[-1], 1.0


def num_at(keys, ch, u, ends=True):
    """A numeric channel at u: piecewise eased between the keys that set it; 0 at u = 0 and 1 unless set there."""
    ks = [k for k in keys if ch in k]
    if not ks:
        return 0.0
    if ends:
        if ks[0]["u"] > 0:
            ks = [{"u": 0.0, ch: 0.0, "ease": "inout"}] + ks
        if ks[-1]["u"] < 1:
            ks = ks + [{"u": 1.0, ch: 0.0, "ease": "inout"}]
    a, b, s = _seg(ks, u)
    return a[ch] + (b[ch] - a[ch]) * s


def num_max(keys, ch):
    return max([abs(k[ch]) for k in keys if ch in k] or [0.0])


# ------------------------------------------------------------------ instances (episode -> timed clip uses)
def _entry_do(e):
    d = e.get("do")
    if d is None:
        return []
    if isinstance(d, (str, dict)):
        d = [d]
    out = []
    for x in d if isinstance(d, list) else []:
        if isinstance(x, str):
            x = {"clip": x}
        if isinstance(x, dict) and (x.get("clip") or x.get("id")):
            out.append(x)
    return out


def _start(at, d, fps):
    t = max(0.0, float(tsec(at if at is not None else 0, d) or 0.0))
    if fps:
        t = math.ceil(t * fps - 1e-6) / fps            # on the frame grid (sound cues land on exact frames)
    return t


def instances(shot, d, fps=None):
    """Every clip use of a shot -> [inst]: {id, e (entry or None for a played gesture), gesture, kind, at, dur, cycle,
    roles {role: who}, opts}. Cached on the shot per (d, fps)."""
    key = (round(float(d), 5), fps)
    hit = shot.get("_clip_cache")
    if hit is not None and hit[0] == key:
        return hit[1]
    out = []
    for e in shot.get("cast") or []:
        if not isinstance(e, dict) or not e.get("who"):
            continue
        for n, x in enumerate(_entry_do(e)):
            inst = _inst(x, {"self": e["who"]}, d, fps, n)
            if inst:
                out.append(inst)
    for n, a in enumerate(shot.get("action") or [] if isinstance(shot.get("action"), list) else []):
        if not isinstance(a, dict) or not a.get("clip"):
            continue
        cid, _ = resolve(a["clip"])
        e = get(cid) if cid else None
        if e is None or e["kind"] != "verb" or e.get("builtin"):
            continue
        roles = verb_roles(a, e)
        if roles is None:
            continue
        inst = _inst(a, roles, d, fps, 100 + n)
        if inst:
            out.append(inst)
    shot["_clip_cache"] = (key, out)
    return out


def verb_roles(a, e):
    """{role: who} of a verb action (`roles: {slapper: a, victim: b}` or `who: [a, b]`) or None."""
    rs = e["roles"]
    if isinstance(a.get("roles"), dict):
        m = {str(k): v for k, v in a["roles"].items()}
        if all(isinstance(m.get(r), str) for r in rs):
            return {r: m[r] for r in rs}
        return None
    w = a.get("who") or a.get("with")
    if isinstance(w, (list, tuple)) and len(w) == 2 and all(isinstance(x, str) for x in w) and w[0] != w[1]:
        return {rs[0]: w[0], rs[1]: w[1]}
    return None


def _hit_snap(dur, e, kind, fps):
    """A move's / verb's length stretched a hair so its hit key lies on the frame grid: the contact pose, its sound
    and its fx land on one exact frame."""
    hit = e.get("hit") if e else None
    if fps and hit and kind in ("move", "verb"):
        th = round(hit * dur * fps) / fps
        if th > 0:
            dur = th / hit
    return dur


def _inst(x, roles, d, fps, n):
    cid, how = resolve(x.get("clip") or x.get("id"))
    if cid is None:
        return None
    e = get(cid) if how != "gesture" else None
    if e is not None and e["kind"] == "verb" and list(roles) == ["self"]:
        return None
    if e is not None and e.get("builtin"):
        return None                        # handshake / hug: the contact verbs play them
    gest = None
    if e is None:
        gest = cid
        kind = "gesture"
    else:
        kind = e["kind"]
        if kind == "gesture":
            gest = cid
    speed = _num(x.get("speed", 1.0), 1.0, .25, 4.0) * (e["speed"] if e else 1.0)
    at = _start(x.get("at"), d, fps)
    cycle = (e["cycle"] if e else 1.0) / speed
    if kind == "loop":
        if x.get("times") is not None:
            dur = cycle * max(1, int(_num(x["times"], 1)))
        elif x.get("dur") is not None:
            dur = _secs(x["dur"], cycle)
        else:
            dur = max(cycle, d - at)
    elif kind == "gesture":
        dur = _secs(x.get("dur"), 1.5 if e is None else max(1.5, cycle))
    else:
        dur = _secs(x.get("dur"), e["dur"]) / (speed if x.get("dur") is None else 1.0)
    dur = _hit_snap(max(.2, dur), e, kind, fps)
    return {"id": cid, "e": e, "gesture": gest, "kind": kind, "at": at, "dur": dur, "cycle": cycle,
            "roles": dict(roles), "opts": dict(x), "n": n, "blend": e["blend"] if e else BLEND}


def _u(inst, t):
    """(u, env) of an instance at shot time t: u 0..1 over the clip (a loop: over the current cycle), env the
    blend-in / out weight (loops, played gestures); None outside the instance."""
    tau = t - inst["at"]
    if tau < 0 or tau > inst["dur"]:
        return None
    if inst["kind"] in ("loop", "gesture"):
        b = min(inst["blend"], inst["dur"] / 3)
        env = 1.0 if b <= 0 else _smooth(min(tau / b, (inst["dur"] - tau) / b))
        if inst["kind"] == "loop":
            return (tau % inst["cycle"]) / inst["cycle"], env
        return min(1.0, tau / inst["dur"]), env
    return min(1.0, tau / inst["dur"]), 1.0


# ------------------------------------------------------------------ per frame: write the clip state on the cast
_SAVE = ("emo", "hp", "mood", "worn", "held_item", "held_sides", "stance_crouch", "item_params", "ht", "gesture",
         "gesture_given", "_clip_froze")


def _set_mood(st, m):
    """A clip's mood: the face changes, the body keeps the gesture it had (a clip never flings the arms into the new
    mood's default pose, e.g. shocked hands-up, unless the clip moves the arms itself)."""
    if not m or st.get("mood") == m:
        return
    if st.get("_clip_froze"):
        st["mood"] = m                   # a second mood in the same frame (scared, then cry): the first froze it
        return
    if not st.get("gesture_given") or st.get("gesture") in (None, "none", "auto"):
        from . import rig
        sv = st.get("_clip_saved")
        m0 = sv[1].get("mood") if sv is not None and sv[1].get("mood") is not _MISSING else st.get("mood")
        g0 = st.get("gesture") if st.get("gesture") not in (None, "none", "auto") else \
            rig.MOOD_GESTURE.get(rig.expr(m0 or "idle")["name"], "none")      # the mood before the clip
        st["gesture"], st["gesture_given"] = g0, True
    st["_clip_froze"] = True
    st["mood"] = m


def _restore(st, token):
    sv = st.get("_clip_saved")
    if sv is not None and sv[0] == token:
        for k, v in sv[1].items():
            if v is _MISSING:
                st.pop(k, None)
            else:
                st[k] = v
    else:
        st["_clip_saved"] = (token, {k: st.get(k, _MISSING) for k in _SAVE})
    st.pop("clip_kw", None)
    st.pop("clip_info", None)


_MISSING = object()


def _main_side(st, tr, inst, toward=None):
    """The arm a clip moves as `main`: the hand holding the clip's item, else (verbs) the arm on the partner's side,
    else the gesture arm (cast gesture_side), as rig.gesture_targets picks it."""
    from . import contact
    C = st["C"]
    _, J = contact.rest_J(C, st["f"])
    it = tr.get("item")
    if it:
        hs = st.get("held_sides") or {}
        for s_, v in hs.items():
            if v in it["accept"]:
                return s_
        if st.get("held_item") in it["accept"]:
            return "R" if J["depth"]["R"] <= J["depth"]["L"] else "L"        # the near hand holds it (hold)
    if toward is not None:
        return "R" if (J["sh"]["R"][0] - J["sh"]["L"][0]) * toward > 0 else "L"
    gk = "L" if J["sh"]["L"][0] >= J["sh"]["R"][0] else "R"
    if st.get("side") == "left":
        gk = "R" if gk == "L" else "L"
    return gk


def _arm_state(keys, u):
    """(key a, key b, s) of an arm's keys at u."""
    if not keys:
        return None
    a, b, s = _seg(keys, u)
    return a, b, s


def apply(out, shot, t, d, R=None, framed=False):
    """Set every clip's per-frame state on the placed cast (called at the end of contact.apply, so the S5 framing
    pass gets it too). Idempotent: each pass restores what the previous one changed for this frame."""
    fps = float(R["out"].fps) if R and R.get("out") is not None else None
    token = (id(shot), round(float(t), 6))
    insts = instances(shot, d, fps)
    if not insts:
        return []
    # only the clips' own cast is saved / restored: anyone else (and every shot without clips) keeps exactly the
    # state the other passes gave it (the eyeline aim's head pitch, its look), so older episodes render as before
    involved = {w for inst in insts for w in inst["roles"].values()}
    for st in out:
        if st["who"] in involved:
            _restore(st, token)
    by = {}
    for st in out:
        by.setdefault(st["who"], st)
    states = []
    pending = []
    for inst in insts:
        # a role whose hand lands on the partner is drawn in front of them all shot long (stage2.draw_order)
        if inst["kind"] != "verb":
            continue
        for role, who in inst["roles"].items():
            st = by.get(who)
            if st is not None:
                # the partners of a two-person clip: their clip arms reach into each other's space on purpose, so
                # they do not push each other's clearance lines (stage2._clearance_lines)
                st["_verb_with"] = sorted(set(st.get("_verb_with") or ()) |
                                          {w for r, w in inst["roles"].items() if r != role})
            arms = ((inst["e"] or {}).get("tracks", {}).get(role) or {}).get("arms") or {}
            if st is not None and any(k.get("partner") for ks in arms.values() for k in ks):
                st["_reach_over"] = sorted(set(st.get("_reach_over") or ()) |
                                           {w for r, w in inst["roles"].items() if r != role})
    # the stance of a clip with knee bends is set for the whole shot (planted feet never slide)
    for inst in insts:
        for role, who in inst["roles"].items():
            st = by.get(who)
            if st is None or st["C"]["kind"] != "human":
                continue
            tr = (inst["e"] or {}).get("tracks", {}).get(role) or {}
            bk = tr.get("body") or []
            c_max = num_max(bk, "crouch") + (1.0 if num_max(bk, "squat") > 0 else 0.0)
            if c_max > 0:
                from . import rig
                cur = st.get("stance_crouch")
                if cur is None:
                    cur = rig._crouch_of(st["C"], {"mood": st["mood"], "gesture": st.get("gesture"),
                                                   "emo": st.get("emo")})
                st["stance_crouch"] = min(1.0, max(float(cur), c_max))
    for inst in insts:
        uv = _u(inst, t)
        roles = inst["roles"]
        sts = {r: by.get(w) for r, w in roles.items()}
        if any(s_ is None or s_["C"]["kind"] != "human" for s_ in sts.values()):
            continue
        if inst["kind"] == "verb":
            A, B = sts[inst["e"]["roles"][0]], sts[inst["e"]["roles"][1]]
            from . import contact
            act = inst["at"] - .05 <= t <= inst["at"] + inst["dur"]
            contact._face_partner(A, B, contact.FACE_F, t - inst["at"], inst["dur"], inst["at"])
            contact._face_partner(B, A, contact.FACE_F, t - inst["at"], inst["dur"], inst["at"])
            if not act:
                continue
        if uv is None:
            continue
        u, env = uv
        rec = {"clip": inst["id"], "kind": inst["kind"], "u": round(u, 4), "env": round(env, 4),
               "who": dict(roles), "at": round(inst["at"], 4), "dur": round(inst["dur"], 4)}
        if inst["kind"] == "gesture":
            st = sts["self"]
            w = _gesture_w(inst, t)
            ck = st.setdefault("clip_kw", {})
            ck["gesture"] = (inst["gesture"], w, st.get("side", "right"), t - inst["at"])
            rec["w"] = round(w, 4)
            states.append(rec)
            continue
        e = inst["e"]
        for role, st in sts.items():
            tr = e["tracks"].get(role) or {}
            other = None
            if inst["kind"] == "verb":
                other = sts[e["roles"][1] if role == e["roles"][0] else e["roles"][0]]
            _apply_track(st, tr, inst, u, env, t, other, pending)
        states.append(rec)
    # an actor too short to reach the aimed point on its partner hops up for the hit (rig: clip `hop`)
    for inst in insts:
        if inst["kind"] != "verb" or not inst["e"].get("hit"):
            continue
        uv = _u(inst, t)
        if uv is None:
            continue
        for role, who in inst["roles"].items():
            st = by.get(who)
            other = by.get([w for r, w in inst["roles"].items() if r != role][0])
            if st is None or other is None or st["C"]["kind"] != "human" or other["C"]["kind"] != "human":
                continue
            hu = _hop_u(uv[0], inst["e"]["hit"])
            if hu <= 0:
                continue
            key = _hit_key(inst["e"], role)
            need = _hop_need(st, other, key) if key is not None else 0.0
            if need > 0:
                st.setdefault("clip_kw", {})["hop"] = need * hu
    # partner anchors: resolved on the partner's posed skeleton (after its own clip state), through each
    # character's design -> frame matrix (exact on screen under S5 framing)
    if pending:
        from . import contact, stage2
        for st, side, slot, other, key in pending:
            pose_b, J_b = stage2.posed(other)
            sgB = 1.0 if st["root"][0] > other["root"][0] else -1.0       # the partner's side facing the actor
            Cb = other["C"]
            arm_b = "R" if (J_b["sh"]["R"][0] - J_b["sh"]["L"][0]) * sgB > 0 else "L"
            p = anchor(Cb, J_b, key["partner"], arm_b, sgB)
            U = _unit(Cb, key["units"])
            p = (p[0] + sgB * key["dx"] * U, p[1] + key["dy"] * U)
            q = contact._scr(other, p, contact._M(other))
            pr = contact._rig(st, q, contact._M(st))
            arms = st["clip_kw"]["arms"]
            a, b, s, kind, rot, elb = arms[side]
            spec = {"pt": pr}
            sq = _strike_offset(st, key) if key.get("strike") is not None else None
            if sq is not None:
                # Stage 0c: the held item's striking point (not the hand) lands on the partner point: the hand
                # stays the item's length back along the key's rotation (in the actor's own units: a tall teacher's
                # long ruler and a small student's palm)
                spec["strike"] = (sq[0], sq[1], key["rot"])
            if slot == 0:
                a = spec
            else:
                b = spec
            arms[side] = (a, b, s, kind, rot, elb)
    for st in out:
        if st.get("clip_kw"):
            st["clip_info"] = [r for r in states if st["who"] in r["who"].values()]
            st["_acting_key"] = (st.get("_acting_key"), repr(_sig(st["clip_kw"])), st.get("mood"), st.get("hp"),
                                 repr(st.get("worn")))
    return states


def strike_q(C, name, share, params=None):
    """The striking point of held item `name` (share of its length from the end nearer the grip) as an offset from
    the gripping hand, unrotated, in rig units of character C; None for an item no hand holds."""
    from . import items as items_mod
    if not isinstance(name, str):
        return None
    off = items_mod.hold_of(name, params)
    box = items_mod.box_of(name, params)
    if off is None or box is None:
        return None
    r = C["hand_r"]
    ny, fy = off[1] + box[1], off[1] + box[3]
    if abs(ny) > abs(fy):
        ny, fy = fy, ny
    return off[0] * r, (ny + (fy - ny) * share) * r


def strike_offset(C, name, share, rot, sg, params=None):
    """The gripping hand -> striking point offset of a held item turned as an arm key's `rot` turns it on the arm of
    own side sg (rig_targets: drawn at -sg x rot), rig units; None without an item."""
    q = strike_q(C, name, share, params)
    if q is None:
        return None
    th = -sg * rot
    c_, s_ = math.cos(th), math.sin(th)
    return q[0] * c_ - q[1] * s_, q[0] * s_ + q[1] * c_


def _strike_offset(st, key):
    """strike_q of the actor's held item for an arm key with `strike` (None without an item)."""
    ck = st.get("clip_kw") or {}
    name = ck.get("item") or st.get("held_item")
    return strike_q(st["C"], name, key["strike"], (st.get("item_params") or {}).get(name))


def _hit_key(e, role):
    """The arm key of a verb role aimed at the partner nearest the hit (contact spacing measures it), or None."""
    keys = [k for ks in ((e["tracks"].get(role) or {}).get("arms") or {}).values() for k in ks if k.get("partner")]
    if not keys:
        return None
    hit = e.get("hit") or .5
    return min(keys, key=lambda k_: abs(k_["u"] - hit))


def _hop_u(u, hit):
    """The hop's weight at clip time u: up over HOP_UP before the hit, held HOP_HOLD, down over HOP_DOWN."""
    if u <= hit - HOP_UP or u >= hit + HOP_HOLD + HOP_DOWN:
        return 0.0
    if u < hit:
        return _smooth((u - (hit - HOP_UP)) / HOP_UP)
    if u <= hit + HOP_HOLD:
        return 1.0
    return 1.0 - _smooth((u - hit - HOP_HOLD) / HOP_DOWN)


def _hop_need(A, B, key):
    """Rig units actor A rises so that its aimed point on partner B (key: the hit key) lies within HOP_REACH of the
    arm from its shoulder (both at rest, turned to each other as contact.space stands them; 0: within reach)."""
    from . import contact
    sg = 1.0 if B["root"][0] > A["root"][0] else -1.0          # the partner's side, seen from the actor
    CA, CB, kA, kB = A["C"], B["C"], A["k"], B["k"]
    _, JA = contact.rest_J(CA, contact.FACE_F * sg)
    _, JB = contact.rest_J(CB, -contact.FACE_F * sg)
    shx = (max if sg > 0 else min)(JA["sh"]["R"][0], JA["sh"]["L"][0])
    sx, sy = A["root"][0] + shx * kA, A["root"][1] + JA["sh"]["R"][1] * kA
    armB = "R" if (JB["sh"]["R"][0] - JB["sh"]["L"][0]) * -sg > 0 else "L"
    pB = anchor(CB, JB, key["partner"], armB, -sg)
    UB = _unit(CB, key["units"])
    px = B["root"][0] + (pB[0] - sg * key["dx"] * UB) * kB
    py = B["root"][1] + (pB[1] + key["dy"] * UB) * kB
    up = sy - py                                                # the point's height over the shoulder
    if up <= 0:
        return 0.0
    r = (CA["upper"] + CA["fore"]) * kA * HOP_REACH
    hx = abs(px - sx)
    need = up - math.sqrt(r * r - hx * hx) if hx < r else up
    return max(0.0, min(need, HOP_MAX * CA["leg"] * kA)) / kA


def _sig(ck):
    return sorted((k, v if not isinstance(v, dict) else sorted(v.items(), key=lambda kv: str(kv[0])))
                  for k, v in ck.items())


def _gesture_w(inst, t):
    """A played gesture's weight: in with the acting curve (anticipation, overshoot, settle), out the same way."""
    from . import acting
    prof = PLAY_PROF
    if inst["e"] is not None and inst["e"].get("overshoot", prof["o"]) != prof["o"]:
        prof = dict(prof, o=inst["e"]["overshoot"], a=min(prof["a"], inst["e"]["overshoot"]))
    tau = t - inst["at"]
    w_in = acting.curve(tau, prof)
    # it is back at 0 exactly at its end (a play shorter than two acting curves turns back half-way: the weight never
    # drops to 0 in one frame when the instance ends)
    Lo = min(acting.curve_len(prof), inst["dur"] / 2)
    tau_out = tau - (inst["dur"] - Lo)
    if tau_out > 0:
        return w_in * (1.0 - acting.smooth(tau_out / Lo)) if tau_out < Lo else 0.0     # settles back, no overshoot
    return w_in


def _apply_track(st, tr, inst, u, env, t, other, pending):
    C = st["C"]
    toward = None
    if other is not None:
        toward = 1.0 if other["root"][0] > st["root"][0] else -1.0
    main = _main_side(st, tr, inst, toward)
    oth = "L" if main == "R" else "R"
    ck = st.setdefault("clip_kw", {})
    ck["main"] = main
    # body
    bk = tr.get("body") or []
    if bk:
        emo = dict(st.get("emo") or {})
        for ch in ("lean", "lean_x", "tilt", "bob", "crouch", "weight"):
            v = num_at(bk, ch, u) * env
            if v:
                if ch == "lean_x" and toward is not None:
                    v *= toward
                elif ch == "lean_x":
                    v *= 1.0 if st["f"] >= 0 else -1.0
                emo[ch] = float(emo.get(ch, 0.0)) + v
        if not st.get("emo") and not any(emo.values()):
            emo = None
        st["emo"] = emo
        tn = num_at(bk, "turn", u) * env
        if tn:
            # the head turns away from (-) or towards (+) the partner (a slapped face), else along the facing
            sg_ = toward if toward is not None else (1.0 if st["f"] >= 0 else -1.0)
            st["ht"] = max(-1.0, min(1.0, float(st.get("ht", st["f"])) + tn * sg_))
        hp = num_at(bk, "hp", u) * env
        if hp:
            st["hp"] = max(-1.0, min(1.0, float(st.get("hp") or 0.0) + hp))
        for ch in ("squat", "item_lift"):
            v = num_at(bk, ch, u) * env
            if v:
                ck[ch] = v
        lifts = {}
        for ch, side in (("lift", main), ("lift_other", oth)):
            v = num_at(bk, ch, u) * env
            if v > 0:
                lifts[side] = v * C["leg"] * .25
        if lifts:
            ck["lift"] = lifts
    # face
    if tr.get("mood") and env > .5:
        _set_mood(st, tr["mood"])
    fs = {}
    marks = list(tr.get("marks") or []) if env > .5 else []
    for w in tr.get("face") or []:
        if w["from"] <= u <= w["to"]:
            if w.get("mood") and env > .5:
                _set_mood(st, w["mood"])
            for k in FACE_SET:
                if w.get(k):
                    fs[k] = w[k]
            for k, v in (w.get("add") or {}).items():
                fs.setdefault("add", {})[k] = fs.get("add", {}).get(k, 0.0) + v * env
            marks += w.get("marks") or []
    if marks:
        fs["marks"] = sorted(set(marks))
        if toward is not None:
            fs["side"] = toward
    if fs:
        ck["face"] = fs
    # item
    it = tr.get("item")
    rel = tr.get("release")
    gone = rel is not None and u >= rel["u"] and inst["kind"] != "loop"
    if it and it.get("default"):
        have = None
        for s_, v in (st.get("held_sides") or {}).items():
            if v in it["accept"]:
                have = v
        if st.get("held_item") in it["accept"]:
            have = st["held_item"]
        name = have or it["default"]
        from . import items as items_mod
        if items_mod.is_two_hand(name):
            if gone:
                st.pop("held_item", None)
            else:
                st["held_item"] = name
                st.pop("held_sides", None)
                if have is None and env < 1.0:
                    ck["item_w"] = env          # an item the clip hands over: the hands reach it as it blends in
        else:
            ck["item"] = None if gone else (it.get("as") or name)
            if it.get("state") and not gone:
                ip = dict(st.get("item_params") or {})
                ip.setdefault(name, {"state": it["state"]})
                st["item_params"] = ip
            if gone:
                hs = {k: v for k, v in (st.get("held_sides") or {}).items() if v != name}
                if hs:
                    st["held_sides"] = hs
                else:
                    st.pop("held_sides", None)
                if st.get("held_item") == name:
                    st.pop("held_item", None)
    # worn
    w = tr.get("wear")
    if w and w["item"] and (inst["kind"] != "loop"):
        if u >= w["u"]:
            st["worn"] = list(st.get("worn") or []) + [(w["item"], {})]
        elif w.get("from") is not None and u >= w["from"]:
            # in the hands, settling on the head over the last WEAR_SETTLE of the way
            k = 1.0 - _smooth((u - (w["u"] - WEAR_SETTLE)) / WEAR_SETTLE)
            st["worn"] = list(st.get("worn") or []) + [(w["item"], {"_carry": round(k, 5)})]
    # arms
    arms = {}
    for role, side in (("main", main), ("other", oth)):
        keys = (tr.get("arms") or {}).get(role)
        if not keys:
            continue
        a, b, s = _arm_state(keys, u)
        kind = b.get("hand") or a.get("hand")
        # each key's elbow rule (down unless given; a home key takes its neighbour's): the elbow blends from one
        # key's rule to the next over the segment, never switching sides at a key
        ea = a.get("elbow") or (None if a.get("home") else "down")
        eb = b.get("elbow") or (None if b.get("home") else "down")
        ea = ea or eb or "down"
        elb = (ea, eb or ea, s)
        rot = None
        if "rot" in a or "rot" in b:
            ra, rb = a.get("rot", 0.0), b.get("rot", 0.0)
            rot = (ra + (rb - ra) * s) * env
        A_ = None if a.get("home") else _key_spec(a)
        B_ = None if b.get("home") else _key_spec(b)
        if env < 1.0:
            # a loop blending in / out: the hand travels from its own place by env
            if A_ is not None and B_ is not None:
                arms[side] = (None, {"mix": (A_, B_, s)}, env, kind, rot, elb)
                continue
            if B_ is not None:
                s = s * env
            elif A_ is not None:
                s = 1 - (1 - s) * env
        arms[side] = (A_, B_, s, kind, rot, elb)
        for slot, k_ in ((0, a), (1, b)):
            if k_.get("partner") and other is not None and not k_.get("home"):
                pending.append((st, side, slot, other, k_))
    if arms:
        ck["arms"] = arms
        ck["own"] = sorted(arms)


def _key_spec(k):
    if k.get("partner"):
        return {"pt": None}
    return {"to": k["to"], "dx": k["dx"], "dy": k["dy"], "fwd": k["fwd"], "units": k["units"],
            "jitter": k.get("jitter", 0.0)}


# ------------------------------------------------------------------ rig side (called from rig._make_pose)
def resolve_pt(C, J, spec, arm, sg, t=0.0):
    """A key spec -> rig point on skeleton J for arm `arm` (own side sg)."""
    if spec is None:
        return None
    if "mix" in spec:
        a, b, s = spec["mix"]
        pa, pb = resolve_pt(C, J, a, arm, sg, t), resolve_pt(C, J, b, arm, sg, t)
        if pa is None or pb is None:
            return pa or pb
        return (pa[0] + (pb[0] - pa[0]) * s, pa[1] + (pb[1] - pa[1]) * s)
    if "pt" in spec:
        if spec.get("strike") is not None and spec["pt"] is not None:
            qx, qy, rot = spec["strike"]
            th = -sg * rot                      # the item's drawn rotation (rig_targets)
            c_, s_ = math.cos(th), math.sin(th)
            return (spec["pt"][0] - (qx * c_ - qy * s_), spec["pt"][1] - (qx * s_ + qy * c_))
        return spec["pt"]
    p = anchor(C, J, spec["to"], arm, sg)
    U = _unit(C, spec["units"])
    x = p[0] + sg * spec["dx"] * U
    if spec["fwd"]:
        x += J["dirx"] * spec["fwd"] * U * max(.35, abs(J["st"]))
    y = p[1] + spec["dy"] * U
    if spec.get("jitter"):
        x += spec["jitter"] * C["hand_r"] * math.sin(t * 41.0)
        y += spec["jitter"] * C["hand_r"] * math.sin(t * 37.0 + 1.3)
    return (x, y)


def rig_targets(C, J, ck, t=0.0):
    """-> {side: (x, y, w, kind, (elbow rule, next key's rule, s))} exact hand targets of a clip's arms on skeleton J, and {side: item
    rotation}."""
    out, rots = {}, {}
    for side, (A_, B_, s, kind, rot, elb) in (ck.get("arms") or {}).items():
        other = "L" if side == "R" else "R"
        sg = 1 if J["sh"][side][0] >= J["sh"][other][0] else -1
        pA = resolve_pt(C, J, A_, side, sg, t)
        pB = resolve_pt(C, J, B_, side, sg, t)
        if pA is None and pB is None:
            continue
        if pA is None:
            x, y, w = pB[0], pB[1], s
        elif pB is None:
            x, y, w = pA[0], pA[1], 1.0 - s
        else:
            x, y, w = pA[0] + (pB[0] - pA[0]) * s, pA[1] + (pB[1] - pA[1]) * s, 1.0
        out[side] = (x, y, max(0.0, min(1.0, w)), kind, elb)
        if rot:
            rots[side] = -sg * rot
    return out, rots


def arm_keys(C, J, ck, t=0.0):
    """-> {side: (pA, rule A, pB, rule B, s)} the two keys a clip arm is between on skeleton J: rig points (None: the
    character's own arm, a home key or a partner point not placed), each key's elbow rule and the eased segment
    weight s. A loop blending in or out: pB is itself (pA, rule A, pB, rule B, s) of the loop's own keys, reached
    from the own arm by s (the loop's weight). rig._make_pose turns each key into a whole arm (elbow_for) and moves
    between the two by rotation (rig.arm_arc), never along a straight hand path."""
    out = {}
    for side, (A_, B_, s, kind, rot, elb) in (ck.get("arms") or {}).items():
        other = "L" if side == "R" else "R"
        sg = 1 if J["sh"][side][0] >= J["sh"][other][0] else -1
        ea, eb = elb[0], elb[1]
        if B_ is not None and "mix" in B_:
            a2, b2, s2 = B_["mix"]
            out[side] = (None, ea, (resolve_pt(C, J, a2, side, sg, t), ea, resolve_pt(C, J, b2, side, sg, t), eb, s2),
                         eb, s)
            continue
        out[side] = (resolve_pt(C, J, A_, side, sg, t), ea, resolve_pt(C, J, B_, side, sg, t), eb, s)
    return out


def elbow_for(C, J, side, h, rule="out", rule2=None, s=0.0):
    """(hand, elbow, upper-arm foreshortening, arm foreshortening) of an arm reaching hand point h from its shoulder.

    A small 3D model, so the elbow is a continuous function of the hand (G15: it never jumps from one side of the
    arm to the other between two frames). The hand gets a depth towards the camera (rule `down`: a hand held close
    to the body is out in front, at least DOWN_REACH of the arm's reach, so the elbow hangs under it like a cup at
    the lips; the other rules keep the arm in the picture plane); the elbow lies on the circle of the two-bone
    solutions around the shoulder -> hand axis, at the point furthest along the rule's preferred direction (out:
    away from the body and down, down, in, up, back: behind along the facing; rule2 and s: blended from one rule to
    another, depth and direction both, so a key-to-key change of rule is continuous too). The preference always leans a little
    away from the camera (SWIVEL_Z, square to the arm), so where the rule's two planar elbows would score alike the elbow turns through
    the camera axis (drawn foreshortened) instead of flipping. The two foreshortening factors make the drawn bones
    exactly the projected ones (rig.arm_ik then places the elbow on this point)."""
    S = J["sh"][side]
    a, b = C["upper"], C["fore"]
    dx, dy = h[0] - S[0], h[1] - S[1]
    d = math.hypot(dx, dy)
    lim = (a + b) * .995
    if d > lim:
        h = (S[0] + dx * lim / d, S[1] + dy * lim / d)
        dx, dy, d = h[0] - S[0], h[1] - S[1], lim
    other = "L" if side == "R" else "R"
    sg = 1.0 if J["sh"][side][0] >= J["sh"][other][0] else -1.0
    rule2 = rule if rule2 is None else rule2
    s = max(0.0, min(1.0, float(s)))

    def depth(rl):
        # out in front by (R^2 - d^2) / 2R inside R = DOWN_REACH (rule down) or MIN_REACH (the others) of the
        # reach: smooth where it starts (a hand coming in from further out never makes the elbow jump), half R out
        # for a hand at the shoulder (a hand passing the shoulder turns the arm through the camera axis, not over)
        R_ = (DOWN_REACH if rl == "down" else MIN_REACH) * (a + b)
        return max(0.0, (R_ * R_ - d * d) / (2 * R_))

    def pref(rl):
        px_, py_ = {"down": (.2 * sg, 1.0), "in": (-sg, .3), "up": (.2 * sg, -1.0),
                    "back": (-J["dirx"], .3)}.get(rl, (sg, .5))
        n_ = math.hypot(px_, py_)
        return px_ / n_, py_ / n_
    hz = depth(rule) + (depth(rule2) - depth(rule)) * s
    r = max(math.sqrt(d * d + hz * hz), abs(a - b) + 1e-3, 1e-3)
    if d < 1e-6 and hz < 1e-6:
        hz = r
    n3 = math.sqrt(d * d + hz * hz)
    H = (dx / n3, dy / n3, hz / n3)
    cph = max(-1.0, min(1.0, (a * a + r * r - b * b) / (2 * a * r)))
    sph = math.sqrt(max(0.0, 1.0 - cph * cph))
    (p1x, p1y), (p2x, p2y) = pref(rule), pref(rule2)
    px, py = p1x + (p2x - p1x) * s, p1y + (p2y - p1y) * s
    # the rule's direction square to the arm, plus SWIVEL_Z of the camera axis square to the arm: where the rule's
    # direction lies along the arm (the hand straight out along it, or straight against it) the camera term wins and
    # the elbow turns through the camera axis (on screen: onto the shoulder -> hand line), never flipping over. The
    # camera term points away from the camera for a hand along the rule's direction and towards it for a hand
    # against it (sz: smooth in between, where the rule's own term is large), so it adds to the depth part of the
    # rule's term instead of cancelling it
    k = px * H[0] + py * H[1]
    sz = max(-1.0, min(1.0, -k / .2)) * SWIVEL_Z
    q = (px - k * H[0] - sz * H[2] * H[0], py - k * H[1] - sz * H[2] * H[1],
         -k * H[2] + sz * (1.0 - H[2] * H[2]))
    nq = math.sqrt(q[0] * q[0] + q[1] * q[1] + q[2] * q[2])
    if nq < 1e-9:
        q, nq = (0.0, 1.0, 0.0), 1.0
    ex = a * cph * H[0] + a * sph * q[0] / nq
    ey = a * cph * H[1] + a * sph * q[1] / nq
    E = (S[0] + ex, S[1] + ey)
    if hz <= 1e-9:
        return h, E, 1.0, 1.0           # in the picture plane: arm_ik's swivel puts the elbow on E exactly
    lu = math.hypot(ex, ey)
    lf = math.hypot(dx - ex, dy - ey)
    fs = max(.05, min(1.0, lf / b))
    fu = max(.05, lu / (a * fs))
    return h, E, fu, fs


# ------------------------------------------------------------------ sound and fx
def sfx_events(shot, d, preset=None, fps=None):
    """[(t, name, recipe, gain)] of the shot's clip sound cues, each on the exact frame of its key."""
    ps = (preset or {}).get("sfx") or {}
    out = []
    for inst in instances(shot, d, fps):
        e = inst["e"]
        if e is None or inst["opts"].get("sfx", True) is False:
            continue
        for role in e["roles"]:
            tr = e["tracks"].get(role) or {}
            for c in tr.get("sound") or []:
                rec = ps.get(c["name"], c["synth"])
                rec = {"type": "file", "path": rec} if isinstance(rec, str) else rec
                for tk in _cue_times(inst, c):
                    if fps:
                        tk = round(tk * fps) / fps
                    if 0.0 <= tk < d:
                        out.append((tk, c["name"], rec, c["gain"]))
    out.sort(key=lambda x: x[0])
    return out


def _cue_times(inst, c):
    out = []
    if inst["kind"] in ("loop", "gesture"):
        n = int(math.ceil(inst["dur"] / inst["cycle"] - 1e-9))
        for k in range(n):
            tk = inst["at"] + (k + c["u"]) * inst["cycle"]
            if tk <= inst["at"] + inst["dur"] + 1e-9:
                out.append(tk)
        return out
    t0 = inst["at"] + c["u"] * inst["dur"]
    if c.get("every"):
        t1 = inst["at"] + c["until"] * inst["dur"]
        k = 0
        while t0 + k * c["every"] <= t1 + 1e-9 and k < 64:
            out.append(t0 + k * c["every"])
            k += 1
        return out
    return [t0]


def cue_times(shot, d, fps=None):
    """{clip id: [t, ...]} the sound cue times of each clip (tests, telemetry)."""
    out = {}
    for inst in instances(shot, d, fps):
        e = inst["e"]
        if e is None:
            continue
        for role in e["roles"]:
            for c in (e["tracks"].get(role) or {}).get("sound") or []:
                ts = _cue_times(inst, c)
                out.setdefault(inst["id"], []).extend(round(x * fps) / fps if fps else x for x in ts)
    return out


# ------------------------------------------------------------------ episode normalisation (render.prepare)
def resolve_episode(ep, fps=None):
    """Format 2: resolve `do:` clip names (id, alias, nearest) on every cast entry; a shot `action:` `{clip: ...}` of
    a contact verb (handshake, hug) becomes that verb; a clip's fx cues and thrown items become the shot's fx /
    physics entries (timed from the clip's start with `_plus` seconds)."""
    for s in ep.get("shots") or []:
        if not isinstance(s, dict):
            continue
        acts = s.get("action")
        if isinstance(acts, list):
            for j, a in enumerate(acts):
                if isinstance(a, dict) and a.get("clip"):
                    cid, _ = resolve(a["clip"])
                    e = get(cid) if cid else None
                    if e is not None:
                        a["clip"] = cid
                    if e is not None and e.get("builtin"):
                        roles = verb_roles(a, e) or {}
                        who = [roles.get(r) for r in e["roles"]]
                        na = {k: v for k, v in a.items() if k not in ("clip", "who", "roles", "with")}
                        na[e["builtin"]] = who
                        na["_clip"] = cid        # the clip syntax: its arms hand off from the drawn own arm
                        acts[j] = na
                    elif e is not None and e["kind"] == "verb":
                        roles = verb_roles(a, e)
                        if roles:
                            _extras(s, a, e, roles, fps)
        for e_ in s.get("cast") or []:
            if not isinstance(e_, dict):
                continue
            ds = _entry_do(e_)
            if not ds and e_.get("do") is not None:
                continue
            fixed = []
            for x in ds:
                cid, _ = resolve(x.get("clip") or x.get("id"))
                if cid is None:
                    continue
                x = dict(x, clip=cid)
                x.pop("id", None)
                fixed.append(x)
                e = get(cid)
                if e is not None and e["kind"] in ("move", "loop"):
                    _extras(s, x, e, {"self": e_["who"]}, fps)
            if ds:
                e_["do"] = fixed


def _extras(s, x, e, roles, fps=None):
    """The clip's fx and thrown items as shot fx / physics entries. With fps their times are the instance's own:
    the start on the frame grid (`_fps`), the length hit-snapped, and an fx is fully there ON its cue frame (it
    starts a hair under one frame before it, so a pop is already big on the frame of the sound, never one late)."""
    at = x.get("at", 0)
    speed = _num(x.get("speed", 1.0), 1.0, .25, 4.0) * e["speed"]
    if e["kind"] != "loop":
        dur = _secs(x.get("dur"), e["dur"]) / (speed if x.get("dur") is None else 1.0)
        dur = _hit_snap(max(.2, dur), e, e["kind"], fps)
    else:
        dur = e["cycle"] / speed
    lead = (1.0 / fps - 1e-4) if fps else 0.0
    for role, who in roles.items():
        tr = e["tracks"].get(role) or {}
        for c in tr.get("fx") or []:
            f = {k: v for k, v in c.items() if k not in ("u",)}
            f.setdefault("of", who)
            others = [w for r, w in roles.items() if r != role]
            if f.get("part") in ("hand", "cheek") and "hand" not in f and others:
                f["_toward"] = others[0]                     # the hand held out / the cheek turned towards the partner
            if f.get("id") == "spray" and "dir" not in f:
                f["dir"] = _facing_hint(s, who, roles)       # the spray flies the way the character faces
            if "toward" in f:                                # px towards the partner (a slap's star on the cheek)
                f["dx"] = round(float(f.get("dx", 0) or 0) + float(f.pop("toward") or 0) * _facing_hint(s, who, roles), 2)
            if "back" in f:                                  # px behind the character (against its facing)
                f["dx"] = round(float(f.get("dx", 0) or 0) - float(f.pop("back") or 0) * _facing_hint(s, who, roles), 2)
            f["at"] = at
            f["_plus"] = round(max(0.0, c["u"] * dur - lead), 6)
            if fps:
                f["_fps"] = fps
            s.setdefault("fx", [])
            if isinstance(s["fx"], list):
                s["fx"].append(f)
        rel = tr.get("release")
        it = tr.get("item")
        if rel and it and it.get("default"):
            name = it["default"]
            for c_ in s.get("cast") or []:
                if isinstance(c_, dict) and c_.get("who") == who and isinstance(c_.get("held"), str) \
                        and c_["held"] in it["accept"]:
                    name = c_["held"]
            from . import physics
            if physics.body_item(name) is None:
                continue
            vx, vy = rel["v"]
            face = _facing_hint(s, who, roles)
            ph = s.get("physics")
            if not isinstance(ph, dict):
                ph = {}
                s["physics"] = ph
            ph.setdefault("bodies", []).append({"item": name, "from": who, "at": at,
                                                "_plus": round(rel["u"] * dur, 6), "_fps": fps,
                                                "v": [vx * face, vy], "spin": rel["spin"] * face})


def _facing_hint(s, who, roles):
    """+1 / -1: which way a throw goes (towards the other cast member, else towards the frame centre)."""
    xs = {}
    for i, c in enumerate(s.get("cast") or []):
        if isinstance(c, dict) and c.get("who"):
            xs[c["who"]] = i
    others = [w for w in xs if w != who]
    if who in xs and others:
        return 1.0 if xs[others[0]] > xs[who] else -1.0
    return 1.0


# ------------------------------------------------------------------ validation
def check_cast(cw, e, cast_ids, errs, warns, kind="human"):
    if "do" not in e:
        return
    d = e["do"]
    if not isinstance(d, (list, str, dict)):
        errs.append(f"{cw}: do must be a list of {{clip, at, dur}}")
        return
    for j, x in enumerate(_entry_do(e)):
        w = f"{cw} do {j + 1}"
        nm = x.get("clip") or x.get("id")
        cid, how = resolve(nm)
        if cid is None:
            errs.append(f"{w}: unknown clip '{nm}' (clips: {', '.join(ids())}; any gesture)")
            continue
        if how == "nearest":
            warns.append(f"{w}: clip '{nm}' read as '{cid}'")
        ent = get(cid) if how != "gesture" else None
        if ent is not None and ent["kind"] == "verb":
            errs.append(f"{w}: '{cid}' is a two-person verb: put it in the shot's action list "
                        f"({{clip: {cid}, who: [a, b]}})")
            continue
        if kind != "human":
            warns.append(f"{w}: clips move human bodies only (ignored for this character)")
        for tk in ("at",):
            if tk in x:
                try:
                    tsec(x[tk], 10.0)
                except (TypeError, ValueError):
                    errs.append(f"{w}: bad {tk} {x[tk]!r}")
        if "dur" in x and _secs(x["dur"], None) is None:
            errs.append(f"{w}: bad dur {x['dur']!r}")
        for k in x:
            if k not in ("clip", "id", "at", "dur", "times", "speed", "sfx"):
                warns.append(f"{w}: unknown key '{k}' (ignored)")


def check_action(w, a, cast_ids, errs, warns):
    nm = a.get("clip")
    cid, how = resolve(nm)
    ent = get(cid) if cid and how != "gesture" else None
    if ent is None or ent["kind"] != "verb":
        verbs = ids("verb")
        errs.append(f"{w}: '{nm}' is not a two-person clip (verbs: {', '.join(verbs)}); one-person clips go in the "
                    f"cast entry's do: list")
        return
    if how == "nearest":
        warns.append(f"{w}: clip '{nm}' read as '{cid}'")
    roles = verb_roles(a, ent)
    if roles is None:
        errs.append(f"{w}: {cid} needs two different characters: who: [{', '.join(ent['roles'])}] or roles: "
                    f"{{{ent['roles'][0]}: a, {ent['roles'][1]}: b}}")
        return
    for r, x in roles.items():
        if cast_ids and x not in cast_ids:
            errs.append(f"{w}: {cid} {r} '{x}' is not in the shot's cast")
    for tk in ("at",):
        if tk in a:
            try:
                tsec(a[tk], 10.0)
            except (TypeError, ValueError):
                errs.append(f"{w}: bad {tk} {a[tk]!r}")


def space_acts(shot, d):
    """Contact-spacing records for the clip verbs (contact.space keeps the pair within reach)."""
    out = []
    for a in shot.get("action") or [] if isinstance(shot.get("action"), list) else []:
        if not isinstance(a, dict) or not a.get("clip"):
            continue
        cid, _ = resolve(a["clip"])
        e = get(cid) if cid else None
        if e is None or e["kind"] != "verb" or e.get("builtin") or e["space"] == "none":
            continue
        roles = verb_roles(a, e)
        if not roles:
            continue
        if e["space"] == "reach":
            # a one-way reach (a slap, a ruler, a push): the actor's hand to the point on the partner its hit key
            # aims at, bodies apart (contact.space)
            hit = e.get("hit") or .5
            for role in e["roles"]:
                keys = [k for ks in ((e["tracks"].get(role) or {}).get("arms") or {}).values() for k in ks
                        if k.get("partner")]
                if keys:
                    k = min(keys, key=lambda k_: abs(k_["u"] - hit))
                    other = [r for r in e["roles"] if r != role][0]
                    rec = {"kind": "reach", "a": roles[role], "b": roles[other], "key": k, "clip": cid}
                    it_ = (e["tracks"].get(role) or {}).get("item") or {}
                    if k.get("strike") is not None and it_.get("default"):
                        rec["item"] = it_["default"]          # the hand stays the item's length back (strike)
                    # the partner's own arm at the hit (a palm held out for the ruler): the aimed hand is there,
                    # not hanging at rest (contact.space)
                    pk = ((e["tracks"].get(other) or {}).get("arms") or {}).get("main") or []
                    if k["partner"] in ("hand", "palm") and pk:
                        pa, pb, ps = _arm_state(pk, hit)
                        pkey = pb if ps >= .5 else pa
                        if not pkey.get("home") and not pkey.get("partner"):
                            rec["pkey"] = _key_spec(pkey)
                    out.append(rec)
                    break
            else:
                out.append({"kind": "handshake", "a": roles[e["roles"][0]], "b": roles[e["roles"][1]]})
            continue
        out.append({"kind": "hug" if e["space"] == "close" else "handshake", "a": roles[e["roles"][0]],
                    "b": roles[e["roles"][1]]})
    return out


def verb_partner(shot, who, spaces=None):
    """The partner `who` meets in a two-person clip verb of the shot (`action: [{clip: push, who: [a, b]}]`), or None.
    spaces: only verbs of these contact spaces (("reach",): a push, a slap, a ruler, a handshake, done at arm's
    length). A built-in verb written in the clip syntax counts in its prepared form too ({hug: [a, b], _clip: hug});
    the older contact syntax ({hug: [a, b]} alone) does not. The framing keeps that partner in a shot framed on
    `who` (framing.spec, _solve)."""
    acts = shot.get("action") if isinstance(shot.get("action"), list) else []
    for a in acts:
        if not isinstance(a, dict) or not (a.get("clip") or a.get("_clip")):
            continue
        cid, _ = resolve(a.get("clip") or a.get("_clip"))
        e = get(cid) if cid else None
        if e is None or e["kind"] != "verb" or (spaces and e["space"] not in spaces):
            continue
        if not a.get("clip") and e.get("builtin") and isinstance(a.get(e["builtin"]), list):
            a = {"who": a[e["builtin"]]}
        roles = verb_roles(a, e)
        if roles and who in roles.values():
            return [w for w in roles.values() if w != who][0]
    return None


def look_windows(shot, who, d):
    out = []
    for inst in instances(shot, d):
        if inst["kind"] != "verb" or who not in inst["roles"].values():
            continue
        other = [w for w in inst["roles"].values() if w != who][0]
        t0 = max(0.0, inst["at"] - .55)
        t1 = min(d, inst["at"] + inst["dur"] + .6)
        if t1 > t0:
            out.append((t0, t1, other))
    return out


def catalog():
    rows = []
    for k in ids():
        e = get(k)
        r = {"id": k, "kind": e["kind"], "summary": e["summary"], "status": e["status"]}
        if e["aliases"]:
            r["aliases"] = list(e["aliases"])
        if e["kind"] == "verb":
            r["roles"] = list(e["roles"])
        if e["kind"] in ("loop", "gesture"):
            r["cycle"] = round(e["cycle"], 3)
        else:
            r["dur"] = round(e["dur"], 3)
        its = [t.get("item") for t in e["tracks"].values() if t.get("item")]
        if its:
            r["item"] = its[0]["default"]
        if e.get("builtin"):
            r["builtin"] = e["builtin"]
        rows.append(r)
    return rows
