"""Routes of the Props & screens library (docs/UI_GUIDE.md): every item, phone screen and action the engine draws,
its picture (drawn by the engine, cached under <root>/.cache/library), and "Add to shot" for format-2 reels.

    GET  /api/library                                  the cards (engine/library_view.entries) + warm-up status
    GET  /api/library/{kind}/{id}/{what}               thumb (PNG), anim (GIF, clips), strip (PNG, clips)
    GET  /api/episodes/{ep}/library-shots              the reel's shots with who is in each and where things can stand
    POST /api/episodes/{ep}/shots/{shot_id}/library    add an item / screen / action to one shot

Nothing here runs anything from a pack or an upload: the entries are the engine's registries (safe YAML), the pictures
are engine renders of a one-shot episode built in code, and an edit writes plain keys into the reel's YAML (checked by
the engine's own validation before it is saved; a change that would add an error is refused and nothing is written).
"""
from __future__ import annotations

import copy
import re
import threading

from fastapi import APIRouter, HTTPException
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import engine_bridge as eng
from . import store
from .config import settings

router = APIRouter()
ID_RE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_WARM = {"thread": None, "stop": threading.Event()}
MEDIA = {"png": "image/png", "gif": "image/gif"}
OLD_LAYOUT = ("This reel uses the first layout (a blank reel made here): things, screens and actions go into reels "
              "made from an AI pack. Use the name on the card in your pack.")


def cache_dir():
    return settings.root / ".cache" / "library"


def _lv():
    return eng.get("library_view")


def warming() -> bool:
    t = _WARM["thread"]
    return bool(t and t.is_alive())


def start_warm() -> None:
    """Draw every missing picture in the background, once per API process (a few seconds)."""
    if _WARM["thread"] is not None:
        return
    lv = _lv()
    t = threading.Thread(target=lv.warm, args=(cache_dir(), _WARM["stop"]), name="library-warm", daemon=True)
    _WARM["thread"] = t
    t.start()


@router.get("/api/library")
def library_list():
    lv = _lv()
    rows = lv.entries()
    for r in rows:
        r["v"] = lv.stamp(r["kind"], r["id"])      # the picture's version: a changed entry is fetched again
    try:
        start_warm()
    except Exception:  # noqa: BLE001 - the list works without pictures
        pass
    return {"entries": rows, "warming": warming(), "count": len(rows)}


def _picture(kind: str, eid: str, what: str):
    lv = _lv()
    if kind not in lv.KINDS or what not in lv.WHATS or not ID_RE.match(eid or ""):
        raise HTTPException(404, "No such picture")
    if not lv.available(kind, what):
        raise HTTPException(404, f"A {kind} has no {what} picture")
    try:
        return lv.render(kind, eid, what, cache_dir())
    except KeyError as e:
        raise HTTPException(404, str(e).strip("'\""))


@router.get("/api/library/{kind}/{eid}/{what}")
async def library_picture(kind: str, eid: str, what: str):
    p = await run_in_threadpool(_picture, kind, eid, what)
    return FileResponse(p, media_type=MEDIA[p.suffix.lstrip(".")],
                        headers={"Cache-Control": "max-age=3600"})


# ------------------------------------------------------------------ shots of a reel
def _name(cid) -> str:
    from .sounds import _char_name
    return _char_name(cid)


def _who(entry) -> str | None:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict) and isinstance(entry.get("who"), str):
        return entry["who"]
    return None


def _dialogue(s: dict) -> str:
    d = s.get("dialogue")
    if isinstance(d, dict):
        return str(next(iter(d.values()), "") or "")
    return str(d or "")


def _surfaces(loc_id) -> list[str]:
    try:
        L = eng.get("locations")
        loc = L.get(loc_id) if loc_id else None
        return [n for n, _k, x in L.surfaces_of(loc) if L.FRAME_X[0] <= x <= L.FRAME_X[1]] if loc else []
    except Exception:  # noqa: BLE001
        return []


def _loc_of(s: dict, raw: dict):
    """The place of a (normalised) shot: its location, else its background, else the reel's."""
    return s.get("location") or s.get("background") or raw.get("location")


def is_v2(raw: dict) -> bool:
    try:
        return int(raw.get("format") or 1) >= 2
    except (TypeError, ValueError):
        return False


@router.get("/api/episodes/{ep}/library-shots")
def library_shots(ep: str):
    p = store.episode_file(ep)
    if not p:
        raise store.NotFound(f"Episode '{ep}' not found")
    raw = store.read_raw_file(p)
    if not is_v2(raw):
        return {"supported": False, "why": OLD_LAYOUT, "shots": []}
    norm = store.load_episode(ep).get("shots") or []
    rows = []
    for n, s in enumerate(norm):
        cast = [w for w in (_who(c) for c in s.get("cast") or []) if w]
        loc = _loc_of(s, raw)
        rows.append({"id": s.get("id"), "n": n + 1, "speaker": s.get("speaker"),
                     "speaker_name": _name(s["speaker"]) if s.get("speaker") else None, "dialogue": _dialogue(s),
                     "cast": [{"id": c, "name": _name(c)} for c in dict.fromkeys(cast)],
                     "location": loc, "surfaces": _surfaces(loc) if isinstance(loc, str) else []})
    return {"supported": True, "why": "", "shots": rows}


# ------------------------------------------------------------------ add to a shot
class AddThing(BaseModel):
    kind: str
    id: str
    who: str | None = None          # the person (held / wear / do / screen / an action's doer)
    partner: str | None = None      # an action's second person
    hand: str | None = None         # right | left (a one-hand item)
    state: str | None = None        # an item state
    surface: str | None = None      # a placed item: the piece it stands on
    at: float | None = None         # seconds from the start of the shot (an action)
    where: str | None = None        # a screen: hand | full
    fields: dict = {}               # a screen's required values (caller, title, amount...)


def _err(msg: str, code: int = 400):
    raise HTTPException(code, msg)


def _cast_entry(shot: dict, who: str) -> dict:
    cast = shot.get("cast")
    if not isinstance(cast, list):
        _err("This shot has nobody in it")
    for j, c in enumerate(cast):
        if _who(c) == who:
            if isinstance(c, str):
                cast[j] = {"who": c}
            return cast[j]
    _err(f"{_name(who)} is not in this shot")


def _item_val(iid: str, state: str | None):
    return {"item": iid, "state": state} if state else iid


def _put_held(entry: dict, iid: str, hand: str, state: str | None, two: bool):
    val = _item_val(iid, state)
    if two:
        entry["held"] = val
        return
    hand = hand if hand in ("right", "left") else "right"
    h = entry.get("held")
    if isinstance(h, dict) and ("right" in h or "left" in h) and "item" not in h:
        h[hand] = val
        return
    if h in (None, "", []):
        entry["held"] = {hand: val}
        return
    items = eng.get("items")
    old_id = h.get("item") if isinstance(h, dict) else h
    old_hand = h.get("hand", "right") if isinstance(h, dict) else "right"
    if not isinstance(old_id, str) or items.is_two_hand(old_id) or old_hand == hand:
        entry["held"] = {hand: val}
        return
    old = {k: v for k, v in h.items() if k != "hand"} if isinstance(h, dict) else h
    if isinstance(old, dict) and set(old) == {"item"}:
        old = old["item"]
    entry["held"] = {old_hand: old, hand: val}


def _at(v) -> str | None:
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        _err("at must be a number of seconds")
    if not 0 <= x <= 60:
        _err("at must be between 0 and 60 s")
    return f"{round(x, 2)}s"


def _screen_faces(raw: dict, spec) -> None:
    """Characters a screen names (a caller, a chat's sender) join the reel's `characters` so their faces are drawn
    (as the pack importer does; they are not on stage, so they do not count towards the 4 on screen)."""
    found = []

    def walk(v):
        if isinstance(v, str):
            try:
                if ID_RE.match(v.replace("_", "-")) and store.character_file(v).exists():
                    found.append(v)
            except Exception:  # noqa: BLE001 - not an id
                pass
        elif isinstance(v, list):
            for x in v:
                walk(x)
        elif isinstance(v, dict):
            for x in v.values():
                walk(x)
    walk({k: v for k, v in spec.items() if k != "screen"})
    chars = raw.get("characters") if isinstance(raw.get("characters"), list) else []
    for c in found:
        if c not in chars:
            chars.append(c)
    if found:
        raw["characters"] = chars


def apply_add(raw: dict, idx: int, req: dict, loc=None) -> str:
    """Write one library thing into raw['shots'][idx] (loc: the shot's place) -> a sentence saying what was done."""
    lv = _lv()
    kind, iid = req.get("kind"), str(req.get("id") or "")
    row = lv.entry(kind, iid) if ID_RE.match(iid) else None
    if row is None:
        _err(f"Unknown {kind or 'thing'} '{iid}'", 404)
    if not row.get("adds"):
        _err(f"'{iid}' cannot be added to a shot here: use the name in a pack ({row['write']})")
    shot = raw["shots"][idx]
    who = req.get("who")
    state = req.get("state") or None
    if state and state not in (row.get("states") or []):
        _err(f"'{iid}' has no state '{state}' ({', '.join(row.get('states') or []) or 'none'})")
    adds = row["adds"]
    if adds in ("held", "wear", "do", "screen", "action") and not who:
        _err("Pick who in the shot")
    if adds == "held":
        e = _cast_entry(shot, who)
        _put_held(e, iid, req.get("hand") or "right", state, row["group"] == "two-hand")
        return f"{_name(who)} holds the {iid.replace('-', ' ')}"
    if adds == "wear":
        e = _cast_entry(shot, who)
        wear = e.get("wear") if isinstance(e.get("wear"), list) else ([e["wear"]] if e.get("wear") else [])
        wear = [w for w in wear if (w.get("item") if isinstance(w, dict) else w) != iid]
        it = eng.get("items").get(iid) or {}
        val = {"item": iid}
        if it.get("attach") == "wrist":
            val["hand"] = req.get("hand") if req.get("hand") in ("right", "left") else "right"
        if state:
            val["state"] = state
        wear.append(val if len(val) > 1 else iid)
        e["wear"] = wear
        return f"{_name(who)} wears the {iid.replace('-', ' ')}"
    if adds == "props":
        surf = str(req.get("surface") or "").strip()
        if not surf:
            _err("Pick what it stands on")
        have = _surfaces(loc) if isinstance(loc, str) else []
        if surf not in have:         # the renderer draws an item only on a piece of the shot's own place
            _err(f"This shot's place ({loc or 'none'}) has no {surf} to stand it on"
                 + (f": pick {', '.join(have)}" if have else ": it has nothing to stand things on"))
        props = shot.get("props") if isinstance(shot.get("props"), list) else []
        val = {"name": iid, "surface": surf}
        if state:
            val["state"] = state
        props.append(val)
        shot["props"] = props
        return f"The {iid.replace('-', ' ')} stands on the {surf}"
    if adds == "do":
        e = _cast_entry(shot, who)
        do = e.get("do") if isinstance(e.get("do"), list) else ([e["do"]] if e.get("do") else [])
        val = {"clip": iid}
        at = _at(req.get("at"))
        if at:
            val["at"] = at
        if row["group"] == "loop":
            val["dur"] = "2s"
        do.append(val if len(val) > 1 else iid)
        e["do"] = do
        return f"{_name(who)}: {iid.replace('-', ' ')}"
    if adds == "action":
        partner = req.get("partner")
        if not partner or partner == who:
            _err("Pick the second person (an action needs two people in the shot)")
        _cast_entry(shot, who)
        _cast_entry(shot, partner)
        act = shot.get("action") if isinstance(shot.get("action"), list) else ([shot["action"]] if shot.get("action")
                                                                               else [])
        val = {"clip": iid, "who": [who, partner]}
        at = _at(req.get("at"))
        if at:
            val["at"] = at
        act.append(val)
        shot["action"] = act
        w = iid.replace('-', ' ')
        return f"{_name(who)} gives {_name(partner)} {'an' if w[:1] in 'aeiou' else 'a'} {w}"
    # a screen
    spec = {"screen": iid}
    ex = row.get("example") or {}
    fields = req.get("fields") or {}
    for k in row.get("required") or []:
        v = fields.get(k)
        if isinstance(v, str):
            v = v.strip()
        if v in (None, "") or not isinstance(v, (str, int, float)):
            v = ex.get(k)
        if v in (None, ""):
            _err(f"Fill in {k}")
        if row["params"].get(k) == "number":
            try:
                v = float(v)
                v = int(v) if v == int(v) else v
            except (TypeError, ValueError):
                _err(f"{k} must be a number")
        spec[k] = v
    _screen_faces(raw, spec)
    where = req.get("where") or "hand"
    if where == "full":
        if "pov" not in (row.get("hosts") or []):
            _err(f"'{iid}' cannot fill the whole picture")
        _cast_entry(shot, who)
        shot["size"] = "pov"
        shot["pov"] = {"mask": "phone", "of": who, "screen": spec}
        return f"The whole shot shows {_name(who)}'s phone: {iid.replace('-', ' ')}"
    if "held" not in (row.get("hosts") or []):
        _err(f"'{iid}' cannot be shown on a phone in a hand")
    e = _cast_entry(shot, who)
    had = e.get("held") not in (None, "", [], {})
    e["held"] = {"item": "phone", "screen": spec}
    if not e.get("gesture"):
        e["gesture"] = "hold"          # held up in front, so the screen faces the camera
    return (f"{_name(who)} holds the phone showing {iid.replace('-', ' ')}"
            + (" (in place of what they held)" if had else ""))


def add_to_shot(ep: str, shot_id: str, req: dict) -> dict:
    from . import director
    p = store.episode_file(ep)
    if not p:
        raise store.NotFound(f"Episode '{ep}' not found")
    text = p.read_text(encoding="utf-8")
    raw = store.read_raw_file(p)
    if not is_v2(raw):
        _err(OLD_LAYOUT, 409)
    shots = raw.get("shots") if isinstance(raw.get("shots"), list) else []
    norm = store.load_episode(ep).get("shots") or []
    idx = next((i for i, s in enumerate(norm) if str(s.get("id")) == str(shot_id)
                and i < len(shots) and isinstance(shots[i], dict)), None)
    if idx is None:
        _err(f"Shot '{shot_id}' not found in {ep}", 404)
    before = set(store.validate(raw, allow_empty=True))
    new = copy.deepcopy(raw)
    did = apply_add(new, idx, req, _loc_of(norm[idx], raw))
    added = [e for e in store.validate(new, allow_empty=True) if e not in before]
    if added:
        raise HTTPException(422, {"message": "The reel would not draw with this: " + str(added[0]),
                                  "errors": [str(x) for x in added[:8]]})
    warnings = store.save_episode_edit(p, text, raw, new, ep)      # only the changed shot is rewritten
    director.kick(ep)
    return {"shot": shot_id, "n": idx + 1, "done": did, "warnings": warnings}


@router.post("/api/episodes/{ep}/shots/{shot_id}/library")
def library_add(ep: str, shot_id: str, req: AddThing):
    return add_to_shot(ep, shot_id, req.model_dump())
