"""The item registry: every held, worn, thrown and placed object (architecture.md section 4).

One YAML file per item in engine/library/items/ (loaded by engine/library.py). The tables other modules used to
keep by hand are views of it:

    rig.HOLD_OFF            hold_off()             where the drawing sits from the gripping hand
    rig.draw_item           draw_item()            draw.code -> the built-in drawer, draw.shapes -> engine/shapes.py
    contact.ITEMS           contact_geom()         box + the two hand-off grips (items that can be given)
    schema.HELD_ITEMS       held_legacy()          the 7 items format 1 (legacy art) can hold
    schema.V2_HELD_ITEMS    held_v2()              items only the v2 rig draws (the scroll and every new item)
    physics.ITEMS / SHAPES  phys_ids(), phys()     thrown / dropped rigid bodies
    props/<id>.yaml         get() falls back to locations.prop_def (family: prop; held_like -> grip_like)

Attach points (`attach:` of a worn item, or how a held item is carried):
    hand (either hand, one item per hand), two-hand (both hands on the item's grips), mouth, head, ears, face
    (glasses), neck, chest, back, waist, wrist; and placed (on the floor or on a surface piece).
Item states (`states: [closed, open]`): a per-use `state` ({item: book, state: open} in held / wear / place) picks
shapes with `when: {state: ..}`; in a hand with none given the first state is drawn, placed or thrown the `default`
look. An item with draw.code and draw.shapes keeps its code drawing for the default and first state.
`carry: side` (suitcase, umbrella): held with no gesture or a chest gesture (hold, texting), the arm hangs down;
`hold_up: false`: never raised to the upper chest in a medium shot. `strike: true` (slipper, ruler, belan, lathi,
spatula, frying pan): `gesture: fist` raises the item in its own hand beside the head, ready to hit. Long things hang below the grip (`hold` with a positive y) so they never cross the face.
Worn items are drawn in a body-part frame that follows the rig (head turn, torso turn, arm), so they fit every
pose, view (front, 3/4, side, back) and body type (normal, saree, kid, old, heavy, the detail tier).
`rev1: {draw: {...}}`: the drawing an item had before it was upgraded, used by reels at engine_rev 1 (engine/
compat.py: reels made before Stage 0 render exactly as they did); `drawing(e)` picks the one in use.
"""
from __future__ import annotations

import difflib
import math

from . import library, shapes
from .flat import INK

FAMILIES = ("held", "worn", "thrown", "placed")
ATTACH = ("hand", "two-hand", "mouth", "head", "ears", "face", "neck", "chest", "back", "waist", "wrist")
FRAME_OF = {"head": "head", "ears": "head", "face": "face", "mouth": "mouth", "neck": "torso", "chest": "torso",
            "back": "torso", "waist": "torso", "wrist": "wrist"}
FRAME_VARS = {"hand": ("r", "w", "h", "hu", "hx", "hb", "hf", "ha"), "head": ("rx", "ry", "ex", "fx", "s"), "face": ("rx", "ex", "er", "ry"),
              "mouth": ("rx", "mw", "ry", "s"), "torso": ("tw", "T", "tb", "bx", "bk", "sw", "s"),
              "wrist": ("ww", "r")}
PHYS_MATERIALS = ("plastic", "soft", "metal", "clay", "wood", "rubber", "chalk", "stone", "glass", "cloth")
KEYS = {"id", "aliases", "family", "summary", "needs", "fallback", "sort", "legacy", "holdable", "v2_only", "hold",
        "box", "grips2", "hold_up", "two_hand", "physics", "params", "states", "draw", "attach", "views", "place",
        "sound", "text_slots", "units", "hide_talking", "carry", "strike", "lift", "state_hold", "state_box", "rev1"}
ATTACH_ORDER = {"back": 0, "waist": 1, "chest": 2, "neck": 3, "wrist": 4, "ears": 5, "head": 6, "face": 7,
                "mouth": 8}
PLACE_R = 11.0          # design px per drawing unit of a placed item (about an adult's hand radius)


def _pair(v, default):
    try:
        return (float(v[0]), float(v[1]))
    except (TypeError, ValueError, IndexError):
        return default


def _check(raw, e, warns):
    fid = e["id"]
    for k in raw:
        if k not in KEYS:
            warns.append(f"items/{fid}: unknown key '{k}' (ignored)")
    fam = raw.get("family", "held")
    if fam not in FAMILIES:
        warns.append(f"items/{fid}: family '{fam}' is not one of {', '.join(FAMILIES)} (held used)")
        fam = "held"
    e["family"] = fam
    e["sort"] = int(raw.get("sort", 1000) or 1000)
    e["legacy"] = bool(raw.get("legacy"))
    e["holdable"] = bool(raw.get("holdable", fam in ("held", "thrown")))
    e["v2_only"] = not e["legacy"]
    e["hold"] = _pair(raw.get("hold"), (0.0, -1.0))
    box = raw.get("box")
    e["box"] = tuple(float(x) for x in box[:4]) if isinstance(box, list) and len(box) >= 4 else None
    # state_hold / state_box: {state: ...}: a state held at another point or with another size (an open book is
    # gripped at its lower edge, under the pages, and is wider than the closed one)
    sh_, sb_ = raw.get("state_hold"), raw.get("state_box")
    e["state_hold"] = {str(k): _pair(v, e["hold"]) for k, v in sh_.items()} if isinstance(sh_, dict) else {}
    e["state_box"] = {str(k): tuple(float(x) for x in v[:4]) for k, v in sb_.items()
                      if isinstance(v, list) and len(v) >= 4} if isinstance(sb_, dict) else {}
    g2 = raw.get("grips2")
    e["grips2"] = ((_pair(g2[0], (-1.0, 0.0)), _pair(g2[1], (1.0, 0.0)))
                   if isinstance(g2, list) and len(g2) == 2 else None)
    e["hold_up"] = raw.get("hold_up", "auto")        # false: never raised to the upper chest in a medium shot
    e["carry"] = "side" if str(raw.get("carry", "chest")) == "side" else "chest"   # side: hangs from a lowered arm
    e["strike"] = bool(raw.get("strike"))           # true: `gesture: fist` raises it beside the head, ready to hit
    # lift: [states]: a side-carried item in one of these states is held with the elbow bent, the hand at the chest
    # out at the side (an open umbrella: the shaft starts at the chest, not the hip, and rises clear of the head)
    e["lift"] = [str(x) for x in (raw.get("lift") or [])] if isinstance(raw.get("lift"), list) else []
    th = raw.get("two_hand")
    if isinstance(th, dict):
        gr = th.get("grips") if isinstance(th.get("grips"), list) and len(th.get("grips")) == 2 else [[-1.4, 0], [1.4, 0]]
        e["two_hand"] = {"at": _pair(th.get("at"), (.2, .3)), "angle": float(th.get("angle", 0.0) or 0.0),
                         "grips": (_pair(gr[0], (-1.4, 0.0)), _pair(gr[1], (1.4, 0.0)))}
        if th.get("read"):
            e["two_hand"]["read"] = True      # held up at reading height, its top under the mouth (rig._read_lift)
    else:
        e["two_hand"] = None
    ph = raw.get("physics")
    if isinstance(ph, dict):
        shp = ph.get("shape", "box")
        if shp not in ("box", "circle", "poly"):
            warns.append(f"items/{fid}: physics shape '{shp}' (box used)")
            shp = "box"
        mat = ph.get("material", "plastic")
        e["physics"] = {"shape": shp, "w": float(ph.get("w", 2.0)), "h": float(ph.get("h", 2.0)),
                        "density": float(ph.get("density", 1.0)), "bounce": float(ph.get("bounce", .2)),
                        "friction": float(ph.get("friction", .7)), "material": str(mat),
                        "order": int(ph.get("order", 1000))}
    else:
        e["physics"] = None
    e["params"] = dict(raw.get("params") or {})
    e["states"] = [str(s) for s in raw.get("states") or []]
    def draw_spec(d):
        out = {}
        if d.get("code"):
            out["code"] = str(d["code"])
        if isinstance(d.get("shapes"), list):
            # with draw.code too: the code draws the default look (and the first state), the shapes the other states
            out["shapes"] = d["shapes"]
        return out
    e["draw"] = draw_spec(raw.get("draw") if isinstance(raw.get("draw"), dict) else {})
    if not e["draw"]:
        warns.append(f"items/{fid}: no draw (needs draw.code or draw.shapes; skipped)")
        return None
    r1 = raw.get("rev1")
    e["draw_rev1"] = draw_spec(r1["draw"]) if isinstance(r1, dict) and isinstance(r1.get("draw"), dict) else None
    if r1 is not None and not e["draw_rev1"]:
        warns.append(f"items/{fid}: rev1 needs draw.code or draw.shapes (ignored)")
    at = raw.get("attach")
    if fam == "worn":
        if at not in FRAME_OF:
            warns.append(f"items/{fid}: a worn item needs attach: one of {', '.join(FRAME_OF)} (skipped)")
            return None
        e["attach"] = at
    elif e["two_hand"]:
        e["attach"] = "two-hand"
    elif e["holdable"]:
        e["attach"] = "hand"
    else:
        e["attach"] = None
    e["views"] = [str(v) for v in (raw.get("views") or ["front", "side", "back"])]
    pl = raw.get("place") if isinstance(raw.get("place"), dict) else {}
    e["place"] = {"r": float(pl.get("r", PLACE_R)), "base": float(pl.get("base", 0.0))}
    e["hide_talking"] = bool(raw.get("hide_talking", False))
    e["sound"] = dict(raw.get("sound") or {})
    e["text_slots"] = dict(raw.get("text_slots") or {})
    if "shapes" in e["draw"]:
        fr = FRAME_OF.get(e["attach"] or "", "hand")
        for p in shapes.check(e["draw"]["shapes"], FRAME_VARS[fr], f"items/{fid}"):
            warns.append(p)
    e["_catalog"] = ("family", "attach", "holdable", "two_hand_ok", "give", "physics_ok", "params", "states",
                     "strike", "v2_only")
    e["two_hand_ok"] = bool(e["two_hand"])
    e["give"] = bool(e["holdable"] and e["box"] and e["grips2"])
    e["physics_ok"] = bool(e["physics"])
    return e


library.register("items", _check)


# ------------------------------------------------------------------ registry views
def load():
    return library.load("items")


def get(item):
    """The entry of an item id or alias (or a pack prop as {family: prop, grip_like}); None if unknown."""
    if not item:
        return None
    ent = load()
    e = ent.get(item)
    if e is not None:
        return e
    m = library.alias_map("items").get(library.canon(item))
    if m:
        return ent[m]
    return None


def prop_item(name):
    """A pack prop (props/<id>.yaml) read as an item: {id, family: prop, grip_like, ...} or None."""
    from . import locations
    try:
        pd = locations.prop_def(name)
    except Exception:          # noqa: BLE001
        pd = None
    if pd is None:
        return None
    return {"id": pd["id"], "family": "prop", "grip_like": pd.get("held_like"), "fallback": pd.get("fallback"),
            "size": pd.get("size"), "pieces": pd.get("pieces"), "text": pd.get("text"), "status": "ready"}


def ids(**flags):
    return library.ids("items", **flags)


def held_legacy():
    """Items format 1 can hold (legacy art in engine/figures.py), in their catalog order."""
    return ids(holdable=True, legacy=True)


def held_v2():
    """Holdable items only the v2 rig draws (format 2)."""
    return ids(holdable=True, legacy=False)


def held_all():
    return held_legacy() + held_v2()


def worn_ids():
    return ids(family="worn")


def placed_ids():
    return [k for k in ids() if load()[k]["family"] == "placed" or load()[k]["holdable"]]


def two_hand_ids():
    return [k for k in ids() if load()[k]["two_hand"]]


def contact_geom():
    """{id: {hold, box, grips}} of every item that can change hands (contact.ITEMS)."""
    out = {}
    for k in ids(holdable=True):
        e = load()[k]
        if e["box"] and e["grips2"]:
            out[k] = {"hold": e["hold"], "box": e["box"], "grips": e["grips2"]}
    return out


def hold_off():
    """{id: (x, y)}: the drawing's offset from the gripping hand, in hand radii (rig.HOLD_OFF)."""
    return {k: load()[k]["hold"] for k in ids(holdable=True)}


def hold_of(item, params=None):
    """The drawing's offset from the gripping hand for this use (the state's own `state_hold`, else `hold`), or
    None for an item no hand holds."""
    e = get(item)
    if e is None or not e["holdable"]:
        return None
    return e["state_hold"].get(look(e, params, True) or "", e["hold"])


def box_of(item, params=None):
    """The item's box (hand radii, about its drawing origin) for this use: the state's own `state_box`, else
    `box` (None: not declared)."""
    e = get(item)
    if e is None:
        return None
    return e["state_box"].get(look(e, params, True) or "", e["box"])


def phys_ids():
    ent = load()
    ks = [k for k in ids() if ent[k]["physics"]]
    return sorted(ks, key=lambda k: (ent[k]["physics"]["order"], ent[k]["sort"], k))


def phys_table():
    """{id: (shape, w, h, density, elasticity, friction, material)} (physics.SHAPES)."""
    out = {}
    for k in phys_ids():
        p = load()[k]["physics"]
        out[k] = (p["shape"], p["w"], p["h"], p["density"], p["bounce"], p["friction"], p["material"])
    return out


def drawing(e):
    """The draw spec in use for an item entry: its `rev1:` drawing for a reel at engine_rev 1 (engine/compat.py),
    else its `draw:`."""
    if e.get("draw_rev1"):
        from . import compat
        if not compat.modern():
            return e["draw_rev1"]
    return e["draw"]


def code_of(item):
    e = get(item)
    if e is None:
        return item
    return drawing(e).get("code")


def look(e, params=None, hand=False):
    """The state an item is drawn in: a per-use `state` (held / wear / place mapping), else in a hand its first
    declared state (a book is closed, a slipper shows its sole), else None (the default look: lying, flying)."""
    st = (params or {}).get("state") if isinstance(params, dict) else None
    if st:
        return str(st)
    if hand and e and e.get("states"):
        return e["states"][0]
    return None


def by_code(e, state):
    """True: the built-in drawer (draw.code) draws this look. An item with draw.code and draw.shapes draws its
    default look and first state with the code and its other states (when: {state: ...}) with the shapes."""
    if e is None or "code" not in drawing(e):
        return False
    if "shapes" not in drawing(e):
        return True
    return state in (None, "default") or bool(e["states"] and state == e["states"][0])


def state_problem(item, params):
    """A warning text if a per-use `state` is not one of the item's states (with the nearest one), else None."""
    e = get(item)
    st = (params or {}).get("state") if isinstance(params, dict) else None
    if e is None or st is None:
        return None
    if str(st) in e["states"]:
        return None
    if not e["states"]:
        return f"'{e['id']}' has no states (state '{st}' ignored)"
    import difflib
    near = difflib.get_close_matches(str(st).lower(), e["states"], n=1, cutoff=.5)
    hint = f" (did you mean '{near[0]}'?)" if near else ""
    return f"'{e['id']}' has no state '{st}'{hint} (states: {', '.join(e['states'])})"


def fix_state(item, params):
    """Per-use params with a mistyped `state` read as the item's nearest state (the pack importer and the
    renderer read typos the same way); an unknown state is dropped (the default look)."""
    e = get(item)
    if e is None or not isinstance(params, dict) or params.get("state") is None:
        return params
    st = str(params["state"])
    if st in e["states"]:
        return params
    import difflib
    near = difflib.get_close_matches(st.lower(), e["states"], n=1, cutoff=.5)
    out = {k: v for k, v in params.items() if k != "state"}
    if near:
        out["state"] = near[0]
    return out


def strikes(item):
    """True: a held item raised to hit with `gesture: fist` (a chappal, a ruler, a belan): the hand holding it
    makes the gesture, up beside the head, the item pointing up (engine/rig.py STRIKE_GESTURE)."""
    e = get(item)
    return bool(e and e.get("strike") and e.get("holdable") and not e.get("two_hand"))


def carry_side(item):
    """True: the item hangs from a lowered arm (a suitcase): a held one with no gesture keeps the arm down."""
    e = get(item)
    return bool(e and e.get("carry") == "side")


def lifted(item, params=None):
    """True: a side-carried item held up at the chest in this use (`lift: [open]` and the use's state)."""
    e = get(item)
    return bool(e and e.get("carry") == "side" and e.get("lift") and look(e, params, True) in e["lift"])


def _state_uses(e, st, keys):
    """True: a shape drawn in state st places itself by one of the hand-frame body variables in keys (hand_vars)."""
    def uses(v):
        if isinstance(v, dict):
            return any(k in v for k in keys) or any(uses(x) for x in v.values())
        if isinstance(v, (list, tuple)):
            return any(uses(x) for x in v)
        return False

    for sh in e["draw"]["shapes"]:
        w = sh.get("when") if isinstance(sh, dict) else None
        if isinstance(w, dict) and "state" in w:
            want = w["state"] if isinstance(w["state"], (list, tuple)) else [w["state"]]
            if st not in want:
                continue
        if uses({k: v for k, v in sh.items() if k != "when"}):
            return True
    return False


def reaches_floor(item, params=None):
    """True: in this use the held item stands on the floor (a shape of its state is placed by the hand frame's
    `hf`, the hand-to-floor distance: a trolley suitcase on its wheels). A medium or a close-up cuts the frame
    between the hips and the knees, so only the hand's end of it shows: it needs `size: full` or `wide`."""
    e = get(item)
    if e is None or not e["holdable"] or "shapes" not in e["draw"]:
        return False
    return _state_uses(e, look(e, params, True) or "default", ("hf",))


BODY_VARS = ("hu", "hx", "hb", "hf", "ha")


def body_placed(item, params=None):
    """True: in this use the held item is drawn by the holder's body (a shape placed by hand_vars' head or floor
    distances: an open umbrella's canopy over the head, a trolley on the floor), so its `box` does not bound it."""
    e = get(item)
    if e is None or "shapes" not in e["draw"]:
        return False
    return _state_uses(e, look(e, params, True) or "default", BODY_VARS)


def hangs(item, params=None):
    """True: in this use the held item hangs from the lowered hand at the side (`carry: side`, not lifted, not on
    the floor: a suitcase by its handle, a furled umbrella): it hangs past the hips, so a frame ending above the
    knees cuts it."""
    return carry_side(item) and not lifted(item, params) and not reaches_floor(item, params)


FLOOR_SIZES = ("wide", "full")      # the shot sizes that show a held item standing on the floor


def is_two_hand(item):
    e = get(item)
    return bool(e and e["two_hand"])


def resolve(word, pool=None):
    """Nearest item id for a name (exact, alias, then the closest one) -> (id, how) or (None, None)."""
    return library.nearest("items", word, pool)


def _closeness(word, iid):
    """How close a name is to an item's id or nearest alias (difflib ratio, hyphens ignored)."""
    w = library.canon(word).replace("-", "")
    names = [iid] + [a for a, v in library.alias_map("items").items() if v == iid]
    return max(difflib.SequenceMatcher(None, w, library.canon(n).replace("-", "")).ratio() for n in names)


def resolve_use(word, pool):
    """THE reading of a held / worn name (engine, schema and pack importer alike) -> (id, how) or (None, None).

    The whole registry is read first: a name that is exactly an item or one of its aliases means THAT item, even
    when the item is not of this use (`held: bell` is the reception bell, which no hand holds: nothing, never the
    belan that merely shares letters). A misspelling goes to the closer of the registry's nearest item and the
    nearest item of this use (`held: mic-stnd` is the mic stand, not the mic; `wear: polis-cap` the police cap)."""
    pool = set(pool)
    j, how = resolve(word)
    if j is not None and how in ("exact", "alias"):
        return (j, how) if j in pool else (None, None)
    i, how_i = resolve(word, pool)
    if i is None or j is None or j == i:
        return i, how_i
    return (i, how_i) if _closeness(word, i) >= _closeness(word, j) else (None, None)


def other_use(word, pool):
    """The registry item a name means when it is not one of this use (for a hint) -> id or None."""
    if resolve_use(word, pool)[0] is not None:
        return None
    j, _how = resolve(word)
    return j if j is not None and j not in set(pool) else None


def suggest(word, pool=None):
    i, how = resolve(word, pool) if pool is None else resolve_use(word, pool)
    if i is None and pool is not None:
        j = other_use(word, pool)
        if j:
            return f" ('{j}' is a {use_of(j)} item)"
    return f" (did you mean '{i}'?)" if i and how == "nearest" else ""


def use_of(iid):
    """'held', 'worn' or 'placed': how an item is used in an episode."""
    e = get(iid)
    if not e:
        return "unknown"
    if e["family"] == "worn":
        return "worn"
    if iid in held_all():
        return "held"
    return "placed"


# ------------------------------------------------------------------ drawing
def roles_of(C=None, pal=None):
    r = {"ink": INK, "white": "ffffff"}
    if C:
        r.update(skin=C.get("skin"), skin_d=C.get("skin_d"), hair=C.get("hair_col"), top=C.get("top_col"),
                 top_d=C.get("top_d"), accent=C.get("accent"), bottom=C.get("bottom_col") or C.get("top_d"))
    if pal:
        r.update({k: v for k, v in pal.items() if isinstance(v, str)})
    return {k: v for k, v in r.items() if v}


def draw_shapes(c, e, vars_, unit, lw, params=None, t=0.0, roles=None, pass_="near", view="front", ears=None,
                state=None, turn=0.0):
    p = dict(e.get("params") or {})
    for k, v in (params or {}).items():
        if v is not None:
            p[k] = v
    if state is None and p.get("state") is not None:
        state = str(p["state"])
    env = shapes.Env(vars_, unit, p, roles or {}, t, state, pass_, view, lw, ears, turn)
    shapes.draw(c, drawing(e)["shapes"], env)


HAND_TOP = 2.9       # the open umbrella's shaft ends this many hand radii above the head (umbrella.yaml {hu: -1, r: -2.9})


def hand_vars(r, head=None):
    """Hand-frame variables: r (hand radius), and from the drawing origin to the holder's body: hu (up to the top
    of the head), hx (across to the head's centre), hb (across to just beside the head on the hand's side) and hf
    (down to the floor the feet stand on), in px. With no body (a catalog sheet, a hand-off, a physics body): a
    head 10 r above the origin and the floor 12 r below."""
    if head is None:
        return {"hu": 10 * r, "hx": 0.0, "hb": -5.0 * r, "hf": 12 * r, "ha": 0.0}
    hu, hx, rx = head[:3]
    hf = head[3] if len(head) > 3 else 12 * r
    sg = 1 if hx >= 0 else -1
    hb = hx - sg * (rx + .8 * r)
    # the shaft from the hand to just above the head (y = top) passes outside the head (centre cy, radius R, with
    # the hair): from a hand held at the chest, the tangent on the hand's side, never through the head in a turn
    top, cy, R = -hu - HAND_TOP * r, -(hu - rx), rx * 1.2 + .7 * r
    d = math.hypot(hx, cy)
    if d > R * 1.02:
        a = math.atan2(cy, hx) - sg * math.asin(R / d)
        if math.sin(a) < -1e-6:
            xt = top * math.cos(a) / math.sin(a)
            hb = min(hb, xt) if sg > 0 else max(hb, xt)
    # ha: the shaft's lean from upright (radians, + to the right on screen): the canopy tilts with it
    return {"hu": hu, "hx": hx, "hb": hb, "hf": hf, "ha": math.atan2(hb, -top)}


def draw_item(c, item, r, lw, params=None, t=0.0, head=None):
    """A shapes-drawn item about its hand origin (r = hand radius). -> False if the item has no shapes.
    head: (up, across, head_rx) from the origin to the holder's head top / centre (hand_vars)."""
    e = get(item)
    if e is None or "shapes" not in drawing(e):
        return False
    ph = e["physics"]
    w, h = (ph["w"] * r, ph["h"] * r) if ph else (2 * r, 2 * r)
    draw_shapes(c, e, dict(hand_vars(r, head), r=r, w=w, h=h), "r", lw, params, t, state=look(e, params, hand=True))
    return True


def draw_phys(c, item, r, w, h, lw, params=None):
    """A physics-only body drawn about its centre (w, h in px)."""
    e = get(item)
    if e is None or "shapes" not in drawing(e):
        return False
    draw_shapes(c, e, dict(hand_vars(r), r=r, w=w, h=h), "r", lw, params)
    return True


def _draw_local(c, e, r, lw, params=None, t=0.0, roles=None):
    """An item about its own origin at unit r (worn items in their frame with every variable = r)."""
    from . import rig
    if e["family"] == "worn":
        fr = FRAME_OF[e["attach"]]
        vs = {v: r for v in FRAME_VARS[fr]}
        for ps in ("far", "near"):
            draw_shapes(c, e, vs, FRAME_VARS[fr][0], lw, params, t, roles, ps)
    elif "shapes" in drawing(e) and not by_code(e, look(e, params)):
        ph = e["physics"]
        w, h = (ph["w"] * r, ph["h"] * r) if ph else (2 * r, 2 * r)
        draw_shapes(c, e, dict(hand_vars(r), r=r, w=w, h=h), "r", lw, params, t, roles,
                    state=look(e, params) or "default")
    else:
        rig.draw_item(c, e["id"], r, lw, params)


def draw_placed(c, item, x, y, scale=1.0, lw=None, params=None, t=0.0, pal=None, flip=False):
    """A placed item standing on (x, y) (the lowest point of its drawing on that line), PLACE_R px per unit."""
    from . import flat
    e = get(item)
    if e is None:
        return False
    if lw is None:
        lw = flat.ink_width(1.0)
    r = e["place"]["r"] * float(scale or 1.0)
    c.save(); c.translate(x, y)
    if flip:
        c.scale(-1, 1)
    c.translate(0, -(e["place"]["base"] * r if e["place"]["base"] else _base_of(e, r, look(e, params))))
    _draw_local(c, e, r, lw, params, t, roles_of(None, pal))
    c.restore()
    return True


_PBOX = {}


def placed_box(item, x, y, scale=1.0, params=None, flip=False):
    """Design box (x0, y0, x1, y1) of a placed item drawn standing on (x, y): draw_placed's own ink, measured once
    per item / scale / params / flip on a recording surface. None for an unknown item. (engine/locations
    .placed_items: the camera keeps a shot's placed items in the picture; telemetry reports them.)"""
    import json
    key = (item, round(float(scale or 1.0), 4), json.dumps(params, sort_keys=True, default=str) if params else "",
           bool(flip))
    b = _PBOX.get(key)
    if b is None:
        import cairo
        rs = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
        if not draw_placed(cairo.Context(rs), item, 0.0, 0.0, scale, None, params, 0.0, None, flip):
            return None
        x0, y0, w, h = rs.ink_extents()
        b = (x0, y0, x0 + w, y0 + h)
        if len(_PBOX) > 512:
            _PBOX.clear()
        _PBOX[key] = b
    return (b[0] + x, b[1] + y, b[2] + x, b[3] + y)


def draw_fitted(c, item, box, params=None, lw=None, pal=None, fill=.8, max_unit=None):
    """An item drawn on its own, scaled to fill `fill` of box (x0, y0, x1, y1) and centred in it (a catalog sheet,
    a library card): measured by its ink, so a worn item (drawn in a body-part frame a few hand radii across: an
    earphone, a whistle) shows as big as a suitcase. max_unit caps px per unit (a tiny item is not blown up past
    it). -> the unit used, or None if the item draws nothing."""
    import cairo
    from . import flat
    e = get(item)
    if e is None:
        return None
    r0 = 10.0
    roles = roles_of(None, pal)
    if lw is None:
        lw = flat.ink_width(1.0)
    bw, bh = box[2] - box[0], box[3] - box[1]
    k, lw0 = 1.0, 1.0
    for _ in range(2):
        # measured with its strokes (a stroke-only item, glasses' frames, has no ink at line width 0) at the line
        # width it will be drawn with, relative to the unit (two passes: the scale, then the strokes at it)
        rs = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
        _draw_local(cairo.Context(rs), e, r0, lw0, params, 0.0, {k_: "888888" for k_ in shapes.ROLE_KEYS})
        x, y, w, h = rs.ink_extents()
        if w <= 0 or h <= 0:
            if not e["physics"]:
                return None
            w, h = e["physics"]["w"] * r0, e["physics"]["h"] * r0
            x, y = -w / 2, -h / 2
        k = min(bw * fill / w, bh * fill / h)
        if max_unit is not None:
            k = min(k, max_unit / r0)
        lw0 = lw / k
    r = r0 * k
    c.save()
    c.translate((box[0] + box[2]) / 2 - (x + w / 2) * k, (box[1] + box[3]) / 2 - (y + h / 2) * k)
    if not _draw_ink_or_phys(c, e, r, lw, params, roles):
        c.restore()
        return None
    c.restore()
    return r


def _draw_ink_or_phys(c, e, r, lw, params, roles):
    """Draw an item about its origin; a physics-only body (debris: no drawing of its own) as its body."""
    import cairo
    rs = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
    _draw_local(cairo.Context(rs), e, r, lw, params, 0.0, {k: "888888" for k in shapes.ROLE_KEYS})
    if rs.ink_extents()[2] > 0:
        _draw_local(c, e, r, lw, params, 0.0, roles)
        return True
    if e["physics"]:
        ph = e["physics"]
        return draw_phys(c, e["id"], r, ph["w"] * r, ph["h"] * r, lw, params)
    return False


_BASE = {}


def _base_of(e, r, state=None):
    """Lowest ink point of the drawing (px below its origin) so a placed item stands on its line."""
    import cairo
    key = (e["id"], round(r, 3), state)
    if key not in _BASE:
        rs = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
        cc = cairo.Context(rs)
        _draw_local(cc, e, r, 0.0, {"state": state} if state else None, 0.0, {k: "888888" for k in shapes.ROLE_KEYS})
        _x, y, _w, hh = rs.ink_extents()
        b = y + hh if hh > 0 else 0.0
        # Stage 0c roster fix: a stroke-only part (the mic stand's tripod legs) has no ink at line width 0, so the
        # item stood with its legs below the floor. Measured again at line width 1: a bottom lower by more than a
        # quarter unit is a stroked part (an outline only adds half a line width, which keeps the old base)
        rs = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
        cc = cairo.Context(rs)
        _draw_local(cc, e, r, 1.0, {"state": state} if state else None, 0.0, {k: "888888" for k in shapes.ROLE_KEYS})
        _x, y, _w, hh = rs.ink_extents()
        if hh > 0 and y + hh - 1.0 > b + .25 * r:
            b = y + hh - 1.0
        _BASE[key] = b
    return _BASE[key]


# ------------------------------------------------------------------ body-part frames (worn items)
def view_of(J, pose):
    if pose.get("back"):
        return "back"
    return "side" if abs(math.sin(J.get("ht", 0.0))) > .8 else "front"


def _head_frame(c, C, J):
    rx, ry = C["head_rx"], C["head_ry"]
    ht = J["ht"]
    c.translate(*J["head"]); c.rotate(J["head_rot"])
    ex = rx * math.cos(ht)
    v = {"rx": rx, "ry": ry, "ex": ex, "fx": rx * math.sin(ht), "s": C.get("hs", 1.0)}
    ears = [(s_, s_ * ex, -s_ * math.sin(ht), 1.0) for s_ in (-1, 1)]
    return v, "rx", ears


def _carried_head_frame(c, C, J, k):
    """Stage 0b (a clip putting headphones on): the head frame carried towards the two hands by k (1: the ear cups
    in the hands, spread to them; 0: on the head), so the item is seen in the hands before it settles on the ears."""
    rx, ry = C["head_rx"], C["head_ry"]
    ht = J["ht"]
    hR, hL = J["hand"]["R"], J["hand"]["L"]
    mx, my = (hR[0] + hL[0]) / 2, (hR[1] + hL[1]) / 2
    ex = max(rx * abs(math.cos(ht)), rx * .3)
    sx = max(.75, min(2.0, abs(hR[0] - hL[0]) / 2 / ex))
    ox, oy = mx, my - CARRY_CUP_Y * rx
    hx, hy = J["head"]
    c.translate(hx + (ox - hx) * k, hy + (oy - hy) * k)
    c.rotate(J["head_rot"] * (1 - k))
    c.scale(1 + (sx - 1) * k, 1.0)
    v = {"rx": rx, "ry": ry, "ex": rx * math.cos(ht), "fx": rx * math.sin(ht), "s": C.get("hs", 1.0)}
    ears = [(s_, s_ * v["ex"], -s_ * math.sin(ht), 1.0) for s_ in (-1, 1)]
    return v, "rx", ears


CARRY_CUP_Y = .25          # an ear cup's centre under the head centre (rx): where a carrying hand holds it


def _face_frame(c, C, J, pose):
    from . import rig
    try:
        eyes = rig.eye_points(C, J, pose)
    except Exception:          # noqa: BLE001
        eyes = []
    if not eyes and C.get("detail") == "high":
        eyes = _hd_profile_eye(C, J)        # the detail tier draws no eye in near profile: glasses still sit there
    if not eyes:
        return None
    xs = [q["c"][0] for q in eyes]
    ys = [q["c"][1] for q in eyes]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    rx = C["head_rx"]
    ex = (max(xs) - min(xs)) / 2 if len(eyes) > 1 else 0.0
    # the lens / frame size unit: the eye's own size. The detail tier reports each eye foreshortened by the turn,
    # so its unit is the face-on eye (the turn then narrows each lens through its x-scale, not shrinks it)
    er = C["head_rx"] * .23 if C.get("detail") == "high" else max(q["r"][0] for q in eyes)
    a = J["head_rot"]
    ca, sa = math.cos(a), math.sin(a)
    each = []
    for q in sorted(eyes, key=lambda q: q["c"][0]):
        dx, dy = q["c"][0] - mx, q["c"][1] - my
        each.append((-1 if dx < 0 else 1, dx * ca + dy * sa, 1.0, q["r"][0] / er if er else 1.0))
    c.translate(mx, my); c.rotate(a)
    return {"rx": rx, "ex": ex, "er": er, "ry": C["head_ry"]}, "rx", each


def _hd_profile_eye(C, J):
    """Where the near eye of a detail-tier head sits when the turn hides both (|ht| > ~1): world centre and size."""
    from . import hd
    H = hd.Head(C, J["ht"])
    side = max((-1, 1), key=lambda s_: H.depth(s_ * H.rx * .41, H.surf_z(s_ * H.rx * .41, 0.0)))
    x, y = H.proj(side * H.rx * .41, 0.0, out=-H.ry * .03)
    a = J.get("head_rot", 0.0)
    hx, hy = J["head"]
    wc = (hx + x * math.cos(a) - y * math.sin(a), hy + x * math.sin(a) + y * math.cos(a))
    return [{"c": wc, "r": (H.rx * .23 * .45, H.ry * .085)}]


def mouth_anchor(C, J, pose):
    """World mouth centre and half width (rig units) of a human: the point a mouth item sits at."""
    from . import rig
    ht = J["ht"]
    if C.get("detail") == "high":
        from . import hd
        H = hd.Head(C, ht)
        hp = float(pose.get("hp", 0.0) or 0.0)
        mx, my = H.proj(0.0, H.ry * .6, out=H.ry * .02)
        my += -hp * H.ry * .07
        mw = H.rx * .34 * (.3 + .7 * max(.25, H.facing(0.0, H.ry * .6)))
    else:
        fit = rig.face_fit(C, J, pose)
        mx, my, mw = fit["mx"], fit["my"] + fit["sh"], 24 * fit["mw"]
    a = J["head_rot"]
    ca, sa = math.cos(a), math.sin(a)
    hx, hy = J["head"]
    return (hx + mx * ca - my * sa, hy + mx * sa + my * ca), mw


def _mouth_frame(c, C, J, pose):
    (x, y), mw = mouth_anchor(C, J, pose)
    c.translate(x, y); c.rotate(J["head_rot"])
    if math.sin(J["ht"]) < -.05:
        c.scale(-1, 1)                 # the item points to the side the head faces
    return {"rx": C["head_rx"], "mw": mw, "ry": C["head_ry"], "s": C.get("hs", 1.0)}, "rx", None


def _torso_frame(c, C, J):
    from . import rig
    g = rig.torso_geom(C, J)
    o = rig._T(J, 0.0, g["T"])
    rt, up = J["rt"], J["up"]
    c.translate(*o)
    import cairo
    c.transform(cairo.Matrix(rt[0], rt[1], -up[0], -up[1], 0, 0))
    dirx = 1 if J.get("dirx", 1) >= 0 else -1
    return {"tw": g["tw"], "T": g["T"], "tb": g["tb"], "bx": g["bx"], "bk": -dirx * abs(J.get("st", 0.0)) * g["tw"],
            "sw": C["sw"], "s": C.get("hs", 1.0)}, "tw", None


def _wrist_frame(c, C, J, s_):
    el, ha = J["elbow"][s_], J["hand"][s_]
    wv = (ha[0] - el[0], ha[1] - el[1])
    wl = math.hypot(*wv) or 1.0
    r = C["hand_r"]
    wx, wy = ha[0] - wv[0] / wl * r * .55, ha[1] - wv[1] / wl * r * .55
    c.translate(wx, wy); c.rotate(math.atan2(wv[1], wv[0]))
    return {"ww": C["wrist_w"], "r": r}, "ww", None


def worn_list(pose):
    return [w for w in pose.get("worn") or () if get(w[0]) is not None]


def draw_worn(c, C, J, pose, lw, layer, s_=None):
    """Draw the worn items of one rig layer:
       'back'   (before the far arm: a bag body behind the torso),
       'torso'  (after the torso: garlands, straps, a stethoscope),
       'head-far' (before the head: a far ear cup), 'head' (after the head: caps, headphones, glasses, mouth items),
       'wrist'  (inside draw_arm, before the hand; s_ = the arm)."""
    if C.get("kind") != "human":
        return
    worn = worn_list(pose)
    if not worn:
        return
    view = view_of(J, pose)
    roles = roles_of(C)
    t = float(pose.get("t", 0.0) or 0.0)
    # within a layer: things on the back and waist first, then the chest, then what hangs round the neck
    worn = sorted(worn, key=lambda w: ATTACH_ORDER.get(get(w[0])["attach"], 5))
    for item, prm in worn:
        e = get(item)
        at = e["attach"]
        fr = FRAME_OF[at]
        if view not in e["views"]:
            continue
        if at == "wrist":
            if layer != "wrist":
                continue
            want = "R" if str((prm or {}).get("hand", "left")).lower() in ("right", "r") else "L"
            if s_ != want:
                continue
        elif layer == "wrist":
            continue
        if fr == "torso":
            if view == "back":
                # seen from behind: a bag is on top of the back; things on the chest are hidden
                if layer != "torso" or at not in ("back", "neck"):
                    continue
                pass_ = "both"
            elif layer == "back":
                pass_ = "far"
            elif layer == "torso":
                pass_ = "near"
            else:
                continue
        elif fr in ("head", "face", "mouth"):
            if fr in ("face", "mouth") and view == "back":
                continue
            if fr == "mouth" and e["hide_talking"] and float(pose.get("talk", 0.0) or 0.0) > .05:
                continue
            if layer == "head-far":
                pass_ = "far"
            elif layer == "head":
                pass_ = "near"
            else:
                continue
        else:
            pass_ = "near"
        c.save()
        k_ = float((prm or {}).get("_carry", 0.0) or 0.0) if fr == "head" else 0.0
        if k_ > 0 and J.get("hand"):
            got = _carried_head_frame(c, C, J, k_)
        elif fr == "head":
            got = _head_frame(c, C, J)
        elif fr == "face":
            got = _face_frame(c, C, J, pose)
        elif fr == "mouth":
            got = _mouth_frame(c, C, J, pose)
        elif fr == "torso":
            got = _torso_frame(c, C, J)
        else:
            got = _wrist_frame(c, C, J, s_)
        if got is not None:
            vs, unit, ears = got
            if fr == "torso" and view == "back":
                vs["bk"] = 0.0
                vs["bx"] = 0.0
            for ps in (("far", "near") if pass_ == "both" else (pass_,)):
                draw_shapes(c, e, vs, unit, lw, prm, t, roles, ps, view, ears,
                            turn=J.get("ht", 0.0) if fr == "head" else 0.0)
        c.restore()


# ------------------------------------------------------------------ two-hand grips
def two_hand_geom(C, J, item):
    """Where a two-hand item is carried (world origin, angle, mirror sign) and the two grip points
    {R: (x, y), L: (x, y)} (rig units)."""
    e = get(item)
    th = e["two_hand"]
    dirx = 1 if J.get("dirx", 1) >= 0 else -1
    r = C["hand_r"]
    u, v = th["at"]
    cx, cy = J["C"]
    ox, oy = cx + u * C["sw"] * dirx, cy + v * C["torso"]
    a = th["angle"] * dirx
    ca, sa = math.cos(a), math.sin(a)
    pts = []
    for gx, gy in th["grips"]:
        gx *= dirx
        pts.append((ox + (gx * ca - gy * sa) * r, oy + (gx * sa + gy * ca) * r))
    pts.sort(key=lambda p: p[0])
    sh = J["sh"]
    left_first = sh["R"][0] <= sh["L"][0]
    g = {"R": pts[0], "L": pts[1]} if left_first else {"R": pts[1], "L": pts[0]}
    return {"origin": (ox, oy), "angle": a, "dir": dirx, "r": r, "grips": g}


def draw_two_hand(c, C, J, pose, lw):
    th = pose.get("two_hand")
    if not th:
        return
    item = th["item"]
    e = get(item)
    if e is None:
        return
    from . import rig
    c.save(); c.translate(*th["origin"]); c.rotate(th["angle"])
    if th["dir"] < 0:
        c.scale(-1, 1)
    r = th["r"]
    if "shapes" in drawing(e) and not by_code(e, look(e, th.get("params"), hand=True)):
        draw_item(c, item, r, lw, th.get("params"), float(pose.get("t", 0.0) or 0.0))
    else:
        rig.draw_item(c, item, r, lw, th.get("params"))
    c.restore()


# ------------------------------------------------------------------ episode syntax
SIDE_WORDS = {"right": "R", "r": "R", "left": "L", "l": "L"}


def parse_wear(v):
    """cast `wear:` -> [(id, params)] (unknown ids kept for the schema to report). Accepts a name, a list of names
    or of {item, <param>: value} mappings."""
    if v is None or v is False:
        return []
    if not isinstance(v, list):
        v = [v]
    out = []
    for x in v:
        if isinstance(x, dict):
            nm = x.get("item") or x.get("id")
            if not nm:
                continue
            out.append((str(nm), {k: y for k, y in x.items() if k not in ("item", "id")}))
        elif isinstance(x, str) and x.strip():
            out.append((x.strip(), {}))
    return out


def held_sides(h):
    """A cast `held:` mapping with hand keys -> {R|L: id}; None if it is not one ({right: cup, left: phone},
    {item: bottle, hand: left})."""
    if not isinstance(h, dict):
        return None
    sides = {}
    for k, v in h.items():
        if str(k).lower() not in SIDE_WORDS:
            continue
        if isinstance(v, dict):                 # {right: {item: book, state: open}}
            v = v.get("item") or v.get("id")
        if isinstance(v, str) and v:
            sides[SIDE_WORDS[str(k).lower()]] = v
    if sides:
        return sides
    hand = str(h.get("hand") or "").lower()
    if hand in SIDE_WORDS and h.get("item"):
        return {SIDE_WORDS[hand]: str(h["item"])}
    return None


USE_SKIP = ("item", "id", "hand")


def held_params(h):
    """Per-use params of a cast `held:` ({item: book, state: open}, {right: {item: book, state: open}, left: pen},
    {item: umbrella, hand: left, state: open}) -> {name as written: {state, colour params ...}}."""
    out = {}
    if not isinstance(h, dict):
        return out
    for k, v in h.items():
        if str(k).lower() in SIDE_WORDS and isinstance(v, dict) and (v.get("item") or v.get("id")):
            prm = {a: b for a, b in v.items() if a not in USE_SKIP}
            if prm:
                out[str(v.get("item") or v.get("id"))] = prm
    nm = h.get("item") or h.get("id")
    if isinstance(nm, str) and nm and nm != "scroll" and not h.get("text"):
        prm = {a: b for a, b in h.items() if a not in USE_SKIP and str(a).lower() not in SIDE_WORDS}
        if prm:
            out[nm] = prm
    return out


def resolve_episode(ep, modern=True):
    """Format 2: normalise cast `held:` hand mappings and `wear:` (ids resolved by alias / nearest match) on every
    cast entry before rendering. A hand mapping becomes e['_held_sides']; `held: {item: x}` (not a scroll) becomes
    `held: x`; `wear:` becomes e['_worn'] = [(id, params)]."""
    def casts(s):
        yield s.get("cast")
        for ph in s.get("phases") or []:
            if isinstance(ph, dict):
                yield ph.get("cast")
        sp = s.get("split")
        for pn in (sp.get("panes") if isinstance(sp, dict) else None) or []:
            if isinstance(pn, dict):
                yield pn.get("cast")
    hold_ok = set(held_all())
    from . import props as props_mod
    for s in ep.get("shots") or []:
        # a registry item in `props:` with `surface: <piece>` is set on that piece (drawn with the location:
        # parallax and camera cheats included): it moves to the shot's `bg: {place: [...]}`
        holders = [s] + [ph for ph in s.get("phases") or [] if isinstance(ph, dict)]
        for hd_ in holders:
            pl = hd_.get("props")
            if not isinstance(pl, list):
                continue
            keep, moved = [], []
            for p in pl:
                if isinstance(p, dict) and p.get("surface") and p.get("name") not in props_mod.FUNCS \
                        and resolve(p.get("name"))[0] is not None:
                    moved.append(dict({k: v for k, v in p.items() if k != "name"}, item=p["name"]))
                else:
                    keep.append(p)
            if moved:
                hd_["props"] = keep
                bg = hd_.get("bg") if isinstance(hd_.get("bg"), dict) else {}
                hd_["bg"] = dict(bg, place=list(bg.get("place") or []) + moved)
        for e in [e for cs in casts(s) for e in (cs or [])]:
            if not isinstance(e, dict):
                continue
            h = e.get("held")
            sides = held_sides(h)
            hp = {}
            for nm, prm in held_params(h).items():
                i, _how = resolve_use(nm, hold_ok)
                if i:
                    hp[i] = fix_state(i, prm)
                    if isinstance(hp[i], dict) and hp[i].get("screen") is not None:
                        hp[i] = dict(hp[i], _owner=e.get("who"))     # Stage 0d: whose phone (contact names)
            if hp:
                e["_held_params"] = hp
            if sides is not None:
                out = {}
                for k, v in sides.items():
                    i, _how = resolve_use(v, hold_ok)
                    if i:
                        out[k] = i
                if len(out) == 1 and is_two_hand(next(iter(out.values()))):
                    e["held"] = next(iter(out.values()))
                    out = {}
                else:
                    e.pop("held", None)
                if out:
                    e["_held_sides"] = out
            elif isinstance(h, dict) and h.get("item") and str(h["item"]) != "scroll" and not h.get("text"):
                e["held"] = str(h["item"])
            if isinstance(e.get("held"), str) and e["held"] not in hold_ok and modern:
                # (engine_rev 1, engine/compat.py: an older reel's misspelt held item stays unknown, as it was)
                i, how = resolve_use(e["held"], hold_ok)
                if i and how in ("alias", "nearest"):
                    e["held"] = i
            w = parse_wear(e.get("wear"))
            if w:
                ok = []
                worn = set(worn_ids())
                for nm, prm in w:
                    i, _how = resolve_use(nm, worn)
                    if i:
                        ok.append((i, fix_state(i, prm)))
                e["_worn"] = ok
