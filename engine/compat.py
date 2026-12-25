"""Engine revisions: older reels render exactly as they did when they were made.

Format-2 reels written before Stage 0 (main at 0b1c3a6) are framed and posed by the rules of that time. The Stage 0
framing and holding rules (a close-up making room for a held item, the framing measuring a mood change's
anticipation and overshoot, a set's edge keeping a pair's size, ...) apply only to a reel that

  * says so: the episode key `engine_rev: 2` (New reel and the pack importer write it for every new reel), or
  * uses syntax that did not exist then (anything below: such a reel was made for the new engine).

`engine_rev: 1` keeps the old rules even with new syntax (its new things still draw; only the generic framing /
holding rules stay as they were). render.prepare stores the result as R["rev"]; modern(R) reads it.

The vocabulary below is FROZEN as it was at 0b1c3a6: it must not grow with the registries.
"""
from __future__ import annotations

KEY = "engine_rev"
CURRENT = 2
REVS = (1, 2)

# 0b1c3a6 vocabulary (frozen)
OLD_HELD = {"phone", "report-card", "paper", "tiffin", "note", "key", "cup", "scroll"}
OLD_CAST_KEYS = {"who", "mood", "gesture", "gesture_side", "look", "position", "x", "y", "scale", "tilt", "flip",
                 "move", "enter", "exit", "talking", "time_offset", "still", "opacity", "show", "hide", "z", "safe",
                 "facing", "held", "floor", "ground", "crouch", "weight", "shadow", "walk", "seated", "chair",
                 "listen", "scroll", "pose", "lotus"}
OLD_GESTURES = {"none", "point", "point-up", "hands-up", "wave", "facepalm", "fist", "shrug", "thumbs-up", "phone",
                "texting", "namaste", "pray", "clap", "snatch", "chin", "akimbo", "salute", "cower", "belly",
                "arms-crossed", "scratch-head", "hand-on-neck", "open-arms", "hold", "hands-low", "hold-rail",
                "hand-on-hip", "abhaya", "gyan", "dhyana", "scroll-read", "explain"}
OLD_HELD_MAP_KEYS = {"item", "text", "at", "dur", "close", "reveal", "every", "hold", "open"}
OLD_ACTIONS = ("give", "handshake", "hug", "sit", "stand")
OLD_PHYSICS = {"phone", "paper", "note", "tiffin", "key", "cup", "report-card", "book", "ball", "chalk", "slipper",
               "box", "brick", "debris"}
NEW_EPISODE_KEYS = {"contacts"}
NEW_POV_KEYS = {"screen", "style"}
NEW_BG_KEYS = {"tv", "photo", "place"}


def _casts(s):
    yield s.get("cast")
    for ph in s.get("phases") or []:
        if isinstance(ph, dict):
            yield ph.get("cast")
    sp = s.get("split")
    for pn in (sp.get("panes") if isinstance(sp, dict) else None) or []:
        if isinstance(pn, dict):
            yield pn.get("cast")


def _holders(s):
    """The shot and every phase / pane (the places a bg, props or pov can be given)."""
    yield s
    for ph in s.get("phases") or []:
        if isinstance(ph, dict):
            yield ph
    sp = s.get("split")
    for pn in (sp.get("panes") if isinstance(sp, dict) else None) or []:
        if isinstance(pn, dict):
            yield pn


def _gesture_names(g):
    if isinstance(g, str):
        return [g]
    if isinstance(g, list):          # an animated gesture: [{t, gesture}] or [[t, gesture]]
        out = []
        for k in g:
            if isinstance(k, dict) and isinstance(k.get("gesture"), str):
                out.append(k["gesture"])
            elif isinstance(k, (list, tuple)) and len(k) >= 2 and isinstance(k[1], str):
                out.append(k[1])
        return out
    return []


def _new_held(h):
    if h is None or h is False:
        return False
    if isinstance(h, dict):
        # old: the G15 mapping {item: scroll, text: ...} (or {item: <old item>}); new: hand maps, per-use params
        if {"right", "left", "R", "L", "r", "l"} & set(map(str, h)):
            return True
        return str(h.get("item", "scroll")) not in OLD_HELD or not set(map(str, h)) <= OLD_HELD_MAP_KEYS
    if isinstance(h, str):
        if h in OLD_HELD:
            return False
        from . import items as items_mod
        try:
            return items_mod.get(h) is not None          # a registry item that is not an old one (exact id only:
        except Exception:                                # an owner's custom prop with held_like stays old)
            return False
    return False


def new_syntax(ep):
    """-> [reason] for every piece of Stage 0 syntax the episode uses (empty: an older reel)."""
    why = []
    if not isinstance(ep, dict):
        return why
    for k in NEW_EPISODE_KEYS:
        if ep.get(k) is not None:
            why.append(f"episode {k}")
    for s in ep.get("shots") or []:
        if not isinstance(s, dict):
            continue
        sid = s.get("id", "?")
        for cs in _casts(s):
            for e in cs or []:
                if not isinstance(e, dict):
                    continue
                for k in e:
                    if k not in OLD_CAST_KEYS and not str(k).startswith("_"):
                        why.append(f"shot {sid}: cast {k}")
                if _new_held(e.get("held")):
                    why.append(f"shot {sid}: held {e.get('held')!r}")
                for g in _gesture_names(e.get("gesture")):
                    if g not in OLD_GESTURES:
                        why.append(f"shot {sid}: gesture {g}")
                for k in e.get("mood") if isinstance(e.get("mood"), list) else []:
                    if isinstance(k, dict) and k.get("gesture") is not None:
                        for g in _gesture_names(k.get("gesture")):
                            if g not in OLD_GESTURES:
                                why.append(f"shot {sid}: gesture {g}")
        for r in s.get("react") or [] if isinstance(s.get("react"), list) else []:
            if isinstance(r, dict):
                for g in _gesture_names(r.get("gesture")):
                    if g not in OLD_GESTURES:
                        why.append(f"shot {sid}: react gesture {g}")
        acts = s.get("action")
        for a in acts if isinstance(acts, list) else []:
            if isinstance(a, dict) and ("clip" in a or "_clip" in a or not any(k in a for k in OLD_ACTIONS)):
                why.append(f"shot {sid}: action {next(iter(a), '?')}")
        for hd in _holders(s):
            bg = hd.get("bg")
            if isinstance(bg, dict):
                for k in NEW_BG_KEYS & set(bg):
                    why.append(f"shot {sid}: bg {k}")
            pv = hd.get("pov")
            if isinstance(pv, dict):
                for k in NEW_POV_KEYS & set(pv):
                    why.append(f"shot {sid}: pov {k}")
            for p in hd.get("props") or [] if isinstance(hd.get("props"), list) else []:
                if isinstance(p, dict) and p.get("surface"):
                    why.append(f"shot {sid}: props surface")
        ph = s.get("physics")
        if isinstance(ph, dict):
            for b in ph.get("bodies") or []:
                if isinstance(b, dict) and b.get("item", "box") not in OLD_PHYSICS:
                    why.append(f"shot {sid}: physics item {b.get('item')}")
    return why


def rev(ep):
    """-> the engine revision an episode renders with: its `engine_rev`, else CURRENT when it uses Stage 0 syntax,
    else 1."""
    if not isinstance(ep, dict):
        return 1
    v = ep.get(KEY)
    if isinstance(v, int) and not isinstance(v, bool) and v in REVS:
        return v
    return CURRENT if new_syntax(ep) else 1


_CUR = [CURRENT]


def use(R):
    """Make R's revision the one the drawing code below the framing reads (rig, items, acting: they get no R).
    render.prepare and every frame drawn (render.draw_full_frame) set it."""
    _CUR[0] = (R or {}).get("rev", CURRENT) if isinstance(R, dict) else CURRENT
    return _CUR[0]


def modern(R=None):
    """True when the reel being rendered uses the Stage 0 framing / holding rules (R["rev"] from render.prepare; a
    hand-built R without it: the current rules). Without R: the revision of the reel being drawn (use)."""
    if R is None:
        return _CUR[0] >= 2
    return (R or {}).get("rev", CURRENT) >= 2


def check(ep, errs, warns):
    """Schema check of the episode key."""
    if KEY in ep:
        v = ep[KEY]
        if isinstance(v, bool) or v not in REVS:
            errs.append(f"episode: {KEY} must be one of {', '.join(map(str, REVS))} (got {v!r})")
