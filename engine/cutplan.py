"""Cut planner (IMPROVEMENTS.md B1): split shots longer than the genre's `rhythm.max_shot` after the audio is timed.

Only for format-2 episodes with `craft_version: 2` (engine/presets.craft_settings) whose genre sets
`rhythm.max_shot`; every other episode never reaches this module's changes, so older reels render exactly as before.

How a long shot is cut (`plan`, run by render.render_episode right after build_audio):
- Cut points are word boundaries of the shot's line, read from the lip-sync analysis of the recording
  (engine/lipsync.py: the pauses inside the line, then the closed-mouth runs between words) plus the moment the line
  ends (a reaction cut). When no boundary fits, the word starts of the dialogue text spread over the voiced span are
  used (a picture cut never cuts the sound: the line plays on). A scroll shot's line reveals (`reveal: line`) are the
  best cut points of all: one cut per revealed line where the lengths allow.
- The planner takes the fewest pieces that keep every piece within max_shot and at least SEG_MIN long, choosing
  the best-scoring boundaries (pauses > line end > closed mouth > text estimate; a boundary on the music's beat
  scores higher when the sound settings snap cuts to the beat) and the lengths nearest the genre's avg_shot.
- The pieces alternate the shot's own set-up with an alternate one:
  * `listener`: a close-up of the person the line is said to: the character the line names (`named`: id or a word
    of the sheet's name, in the shot or as seen in the nearest shot of the same place), else the scene's addressee
    or another member of the shot's cast, else the addressee as seen in the nearest shot of the same place. The voice
    runs on off screen; the listener looks towards the speaker (engine/eyeline.py) and acts as a listener
    (engine/acting.py). Under a data card the listener is a full figure; on a still-camera shot that piece (1 s or
    longer) pulls out 6 % so the held wide is never a still second;
  * `punch`: the same set-up one size tighter on the speaker (wide/full -> medium, two-shot -> medium on the
    speaker, medium -> close-up, close-up -> ECU except in mythology), a static camera with the genre's drift;
  * `page` / `reader`: a scroll shot cuts between the page insert and its reader.
  The shot's own set-up keeps its camera move: the pieces share the original shot's clock (acting, lip sync, mood
  keys, gestures and the camera move run on as one take), as when an editor cuts between cameras of one take.
  The last piece of a looping episode's last shot is always the shot's own set-up (the loop frame).
- Text a line at a time: a data card (`insert:`) is cut on every item it reveals where the pieces fit (`choose`
  prefer), its alternate the punch-in on the speaker, the card on screen in every piece; a long scroll shot without
  `reveal:` reveals its lines one by one (`scroll_reveal`, recorded in the plan as `reveal_every`); a line revealing
  page insert pushes in a step per line (engine/camera.line_steps).
- Never split (reported with the reason): silent shots, phased / split / POV / OTS / insert / ECU shots (a scroll page
  insert excepted), physics / fx shots, walks, entrances, contact actions, a tracking camera, a
  `beat: scare` shot, top views, and shots next to a match cut or an object wipe.

`apply(R, plan)` rewrites R["shots"] (the render's own copy) with the pieces; the render workers and the gates
apply the same plan (stored in the telemetry header under `cuts`) to their own preparation. Each piece carries
`_seg` = {of, k, n, t0, d, D, kind, i0}: `scene_time` maps a piece's own time onto the shot's clock.
"""
from __future__ import annotations

import copy
import math
import re

SEG_MIN = 0.9            # s: no piece is shorter (a cut needs time to read)
CARD_LISTEN_MOVE = 0.06  # a listener piece under a data card pulls out this much (camera slow-move range 5-12 %)
CARD_LISTEN_MOVE_S = 1.0  # s: ... when it lasts at least this long (a shorter hold is never a still second)
EDGE = 0.25              # s: no cut in the first 0.25 s of a line (the first word lands on its own set-up)
LINE_END_PAD = 0.12      # s: the reaction cut comes this long after the line's last sound
BEAT_WIN = 0.08          # s: a boundary this close to a beat counts as on the beat
SCORE = {"reveal": 4.0, "read": 4.0, "pause": 3.0, "line_end": 2.5, "closed": 1.0, "text": 0.3, "beat": 1.0,
         "item": 4.0, "phase": 3.0}
CLIP_PAD = 0.25          # s: a cast `do:` clip is shown whole by one piece of the speaker's own set-up, this margin
                         # included (a loop clip: its first cycle)
READ_S = 1.2             # s: a revealed scroll line stays on the page this long before a cut to the reader
ITEM_BONUS = 10.0        # a data card's item reveal: every reveal that fits is a cut (one item, one cut) ...
OTHER_MALUS = 6.0        # ... and a word boundary is a cut there only when a piece would be too long without it
REVEAL_EVERY = (.6, 1.5)  # s: a long scroll shot without `reveal:` reveals its lines this far apart (B1)
NAME_MIN = 3             # a name token shorter than this is not matched in the dialogue (B1 listener)
TIGHTER = {"wide": "medium", "full": "medium", "two-shot": "medium", "medium": "close-up", "close-up": "ecu"}
CARD_TIGHTER = {"wide": "full", "two-shot": "full"}   # a data card's punch-in: the card leaves the frame's lower
CARD_SIZE = "full"       # half to the people, where a medium or a close-up cannot meet its size band (face share)
NO_ECU_GENRES = ("mythology",)
NO_SPLIT_SIZES = ("pov", "ots", "split", "ecu", "insert")
LISTENER_KEYS = ("who", "held", "seated", "chair", "pose", "lotus", "scale", "crouch", "floor", "ground", "position",
                 "mood", "_held_sides", "_held_params", "wear", "_worn")     # (engine/items.resolve_episode: per-hand
                                                                             # held items and worn items)
DROP_ALT = ("action", "pass", "insert", "pov", "over", "split", "phases", "zoom_punch", "angle", "focus", "camera",
            "transition")


def settings(R):
    """-> {max_shot, avg_shot} when the planner runs for this render, else None."""
    if not R.get("v2"):
        return None
    from . import presets as presets_mod
    ep = R["ep"]
    if not presets_mod.craft_on(ep):
        return None
    rh = presets_mod.craft_settings(R["preset"], ep)["rhythm"]
    if rh.get("max_shot") is None:
        return None
    mx = float(rh["max_shot"])
    avg = float(rh["avg_shot"]) if rh.get("avg_shot") is not None else mx * .75
    return {"max_shot": mx, "avg_shot": min(avg, mx)}


# ------------------------------------------------------------------ eligibility
def _moving_cast(shot):
    for e in shot.get("cast") or []:
        if isinstance(e, dict) and any(e.get(k) for k in ("walk", "enter", "exit", "move")):
            return True
    return False


def held_items(e):
    """-> {item} the cast entry e has in hand: `held` and the per-hand items (e['_held_sides'], engine/items.py)."""
    out = set()
    if not isinstance(e, dict):
        return out
    if e.get("held"):
        out.add(str(e["held"]))
    hs = e.get("_held_sides")
    if isinstance(hs, dict):
        out |= {str(v) for v in hs.values() if v}
    return out


def _drop_held(out, here, all_=False):
    """Take out of cast entry `out` every held item in `here` (all of them when all_), per hand included."""
    if out.get("held") is not None and (all_ or str(out["held"]) in here):
        out.pop("held")
    hs = out.get("_held_sides")
    if isinstance(hs, dict):
        keep = {k: v for k, v in hs.items() if not all_ and str(v) not in here}
        if keep:
            out["_held_sides"] = keep
        else:
            out.pop("_held_sides")
    hp = out.get("_held_params")
    if isinstance(hp, dict):
        left = held_items(out)
        keep = {k: v for k, v in hp.items() if k in left}
        if keep:
            out["_held_params"] = keep
        else:
            out.pop("_held_params")


def clip_spans(shot, d, fps=None):
    """-> [(t0, t1)] shot-clock spans (s) the cast's `do:` clips play in, CLIP_PAD added (a loop clip: its first
    cycle). The cut planner shows each one whole in one piece of the shot's own set-up."""
    if not any(isinstance(e, dict) and e.get("do") for e in shot.get("cast") or []):
        return []
    from . import clips
    out = []
    for inst in clips.instances(dict(shot), d, fps):   # (a copy: the shot's own clip cache stays as it was)
        if inst["n"] >= 100:
            continue                    # a shot's `action:` verb (why_not leaves those shots whole)
        a = float(inst["at"])
        b = a + (min(inst["dur"], inst["cycle"]) if inst["kind"] == "loop" else inst["dur"])
        a, b = max(0.0, a - CLIP_PAD), min(float(d), b + CLIP_PAD)
        if b > a:
            out.append((a, b))
    return out


def scroll_entry(shot):
    """(cast index, entry) of the shot's open scroll with text, else (None, None)."""
    for j, e in enumerate(shot.get("cast") or []):
        if isinstance(e, dict) and isinstance(e.get("scroll"), dict) and e["scroll"].get("text"):
            return j, e
    return None, None


def is_page(shot):
    """A scroll page insert: size insert, focus on the reader's item, with a scroll in the cast."""
    f = shot.get("focus")
    return (shot.get("size") == "insert" and isinstance(f, dict) and f.get("part") == "item"
            and scroll_entry(shot)[1] is not None)


def _static(shot):
    """True when the shot's own camera holds still (a piece then adds no second move to the take)."""
    from . import camera
    try:
        return camera.parse(shot.get("camera") or "static")["move"] == "static" and not shot.get("zoom_punch")
    except Exception:       # noqa: BLE001 - an unreadable camera is left as it is
        return False


def data_card(shot):
    """The shot's data insert (engine/inserts.py: count_up, timeline, ...) when it has one, else None."""
    from . import inserts
    ins = shot.get("insert")
    return ins if isinstance(ins, dict) and ins.get("kind") in inserts.KINDS else None


def scroll_reveal(R, shot, d):
    """-> the `every` (s) at which a long scroll shot without `reveal:` shows its lines one by one, or None (the
    shot has no scroll of two or more lines, or its author set `reveal:`). B1: text is revealed a line at a time,
    paced so the last line has been read (READ_S) within max_shot when REVEAL_EVERY allows."""
    _j, e = scroll_entry(shot)
    if e is None or e["scroll"].get("reveal") is not None:
        return None
    from . import scroll as scroll_mod
    n = len(scroll_mod.lines_for(e["scroll"], R["ep"].get("language")) or [])
    if n < 2:
        return None
    sc = dict(e["scroll"], reveal="line", every=1.0)
    lt = scroll_mod.line_time(sc, 0.0, d)
    first = -lt[0] if lt else 0.0
    S = settings(R)
    room = min(d, S["max_shot"]) if S else d       # every line revealed and read inside one piece where it fits
    ev = (room - max(0.0, first) - READ_S - .3) / (n - 1)
    return round(min(REVEAL_EVERY[1], max(REVEAL_EVERY[0], ev)), 3)


def with_reveal(shot, every):
    """A copy of shot whose scroll reveals its lines every `every` s (the shot's other keys shared)."""
    j, e = scroll_entry(shot)
    s = dict(shot)
    cast = list(s["cast"])
    cast[j] = dict(e, scroll=dict(e["scroll"], reveal="line", every=every, _by="source"))
    s["cast"] = cast
    return s


def mark_reveals(R):
    """render.prepare (planner on): every `reveal: line` scroll reveals whole written lines (`_by: source`, see
    engine/scroll.shown_lines), so a line's cut or push lands on the reveal of that line even when it wraps."""
    if settings(R) is None:
        return
    for shot in R["shots"]:
        cast = shot.get("cast")
        if not isinstance(cast, list):
            continue
        for j, e in enumerate(cast):
            sc = e.get("scroll") if isinstance(e, dict) else None
            if isinstance(sc, dict) and str(sc.get("reveal", "")) == "line" and not sc.get("_by"):
                cast[j] = dict(e, scroll=dict(sc, _by="source"))


def why_not(R, i, d, mx):
    """-> None when shot i (d seconds) may be split, else the reason it is left whole."""
    from . import framing, transitions as trn, extras
    shot = R["shots"][i]
    if d <= mx + 1e-6:
        return None
    if shot.get("_seg"):
        return "already cut"
    page = is_page(shot)
    has_scroll = scroll_entry(shot)[1] is not None
    if not shot.get("speaker") and not has_scroll:
        return "silent shot (no words to cut on)"
    if not framing.is_camera(shot):
        return "staged shot (no size: the cut planner needs a camera-framed shot)"
    sz = framing.spec(shot)["size"]
    if sz in NO_SPLIT_SIZES and not page:
        return f"{sz} shot"
    if shot.get("phases"):
        return "phased shot"
    if shot.get("split") or shot.get("pov"):
        return "split or POV shot"
    if shot.get("fx") or isinstance(shot.get("physics"), dict):
        return "physics or fx shot"
    if extras.has_any(shot) and not data_card(shot):
        return "data card of an unknown kind"
    if _moving_cast(shot):
        return "a walk, entrance or move plays in the shot"
    if shot.get("action") or shot.get("pass"):
        return "a contact action plays in the shot"
    if framing.is_track(shot):
        return "tracking camera"
    if shot.get("beat") == "scare":
        return "scare beat (one held take)"
    if framing.angle_of(shot)[0] == "top":
        return "top view"
    for j in (i, i + 1):
        if 0 < j < len(R["shots"]):
            sp = trn.into(R, j) or {}
            if sp.get("type") in ("match-cut", "object-wipe"):
                return f"next to a {sp['type']}"
    return None


# ------------------------------------------------------------------ the set-ups
def _addressee(R, i):
    from . import eyeline
    inf = eyeline.info(R, R["shots"][i]) if R.get("eyeline") else None
    return inf.get("addressee") if inf else None


def _words(text):
    return re.findall(r"\w+", str(text or "").lower().replace("_", " "))


def named(R, i):
    """-> the character the line of shot i names (the first name said that belongs to one character of the
    episode and is not the speaker's own), else None. A name is the character's id or a word of its sheet's `name`
    (at least NAME_MIN letters; a word that two characters share, a title like "sir", names neither)."""
    shot = R["shots"][i]
    words = _words(shot.get("dialogue"))
    if not words:
        return None
    owners = {}
    for cid in R["ep"].get("characters") or []:
        ch = (R.get("chars") or {}).get(cid) or {}
        toks = set(_words(cid)) | set(_words(ch.get("name")))
        for t in toks:
            if len(t) >= NAME_MIN:
                owners.setdefault(t, set()).add(cid)
    for w in words:
        ids = owners.get(w)
        if ids and len(ids) == 1:
            (c,) = ids
            if c != shot.get("speaker"):
                return c
    return None


def _listener(R, i):
    """-> (who, cast entry for the listener piece) or (None, None). The listener is the character the line names
    (in the shot, else as last seen in the same place), else the scene's addressee in the shot, else another member
    of the shot's cast, else the addressee as seen in the nearest shot of the same place."""
    shot = R["shots"][i]
    sp = shot.get("speaker")
    if not sp:
        return None, None
    own = [e for e in shot.get("cast") or [] if isinstance(e, dict) and e.get("who") and e["who"] != sp
           and not e.get("hide") and float(e.get("opacity", 1) or 0) >= 1]
    nm = named(R, i)
    pick = next((e for e in own if e["who"] == nm), None) if nm else None
    if pick is None and nm:
        got = _seen(R, i, nm)
        if got[0]:
            return got
    a = _addressee(R, i)
    if pick is None:
        pick = next((e for e in own if e["who"] == a), own[0] if own else None)
    if pick is not None:
        e = {k: copy.deepcopy(v) for k, v in pick.items() if k in LISTENER_KEYS or k in ("gesture", "look")}
        e.pop("position", None)
        e.pop("look", None)
        return pick["who"], e
    if not a:
        return None, None
    return _seen(R, i, a)


def _seen(R, i, a):
    """-> (a, cast entry) of character a as seen in the nearest shot of shot i's place, else (None, None)."""
    shot = R["shots"][i]
    held_here = set().union(*[held_items(e) for e in shot.get("cast") or []])
    bg = shot.get("background")
    shots = R["shots"]
    order = [j for k in range(1, len(shots)) for j in (i - k, i + k) if 0 <= j < len(shots)]
    for j in order:
        if shots[j].get("background") != bg:
            continue
        for e in shots[j].get("cast") or []:
            if isinstance(e, dict) and e.get("who") == a and not e.get("hide"):
                out = {k: copy.deepcopy(v) for k, v in e.items() if k in LISTENER_KEYS}
                out.pop("position", None)
                # an item in someone else's hand here (or that changes hands there) stays out of the listener's
                _drop_held(out, held_here, all_=bool(shots[j].get("action") or shots[j].get("pass")))
                m = out.get("mood")
                if isinstance(m, list):         # keyframes of another shot: its last mood
                    last = m[-1] if m else None
                    out["mood"] = last.get("mood") if isinstance(last, dict) else last
                if not isinstance(out.get("mood"), (str, type(None))):
                    out.pop("mood", None)
                return a, out
    return None, None


def _punch_size(R, shot):
    from . import framing
    sz = framing.spec(shot)["size"]
    if data_card(shot) is not None:
        return CARD_TIGHTER.get(sz)
    nxt = TIGHTER.get(sz)
    if nxt == "ecu" and (R["ep"].get("genre") in NO_ECU_GENRES or not shot.get("speaker")):
        return None
    return nxt


def alternates(R, i):
    """-> list of alternate set-up kinds available for shot i, best first."""
    shot = R["shots"][i]
    if is_page(shot):
        return ["reader"]
    out = []
    if scroll_entry(shot)[1] is not None:
        out.append("page")              # an open scroll: its page is the alternate (cut on its line reveals)
    if data_card(shot) is not None and _punch_size(R, shot):
        out.append("punch")             # a data card: the cut per item stays on the speaker who explains it
    if _listener(R, i)[0]:
        out.append("listener")
    if not out and _punch_size(R, shot):
        out.append("punch")
    return out


# ------------------------------------------------------------------ cut points
def _line_lead(R, A, i):
    s = R["shots"][i]
    return float(s.get("lead_in", 0) or 0) - float((A.get("shifts") or [0.0] * len(R["shots"]))[i])


def voiced_span(R, A, i):
    """(first, last) voiced moment of shot i's line in shot time, or None."""
    L = (A.get("lipsync") or {}).get(i)
    if not R["shots"][i].get("speaker") or L is None:
        return None
    op = L.get("open") or []
    lfps = float(L.get("fps") or 30)
    voiced = [f for f, v in enumerate(op) if v > 0]
    if not voiced:
        return None
    lead = _line_lead(R, A, i)
    return lead + voiced[0] / lfps, lead + (voiced[-1] + 1) / lfps


def candidates(R, A, i, d, fps, beats=None):
    """-> [(shot time, score, kind)] of the cut points of shot i: scroll line reveals, the line's pauses, the line's
    end, closed-mouth runs between words and (weakest) the dialogue's word starts spread over the voiced span."""
    shot = R["shots"][i]
    out = []
    _j, sc = scroll_entry(shot)
    if sc is not None and str(sc["scroll"].get("reveal", "")) == "line":
        # a line is revealed on the page: the cut INTO the page comes on a reveal, the cut away from it READ_S
        # after one (parity: the page is the even pieces of a page insert, the odd ones of a held scroll's shot)
        from . import scroll as scroll_mod
        n = len(scroll_mod.lines_for(sc["scroll"], R["ep"].get("language")) or [])
        lt = scroll_mod.line_time(sc["scroll"], 0.0, d)
        if lt is not None and n > 1:
            t_first, every = -lt[0], lt[1]
            pg = 0 if is_page(shot) else 1
            for k in range(n):
                if k:
                    out.append((t_first + k * every, SCORE["reveal"], "reveal", pg))
                if k == n - 1 or every >= READ_S:       # never cut away before the next line has been read
                    out.append((t_first + k * every + READ_S, SCORE["read"], "read", 1 - pg))
    ins = data_card(shot)
    if ins is not None:
        # a data card reveals its items one by one (engine/inserts.beats): a cut on every item's first frame
        from . import inserts
        f0, n = inserts.window(ins, d, fps)
        b = inserts.beats(ins, n)
        m = max(1, inserts.n_items(ins))
        st, acc = [], f0
        for nb in b:
            st.append(acc)
            acc += nb
        kind = ins.get("kind")
        items = st[2:2 + m] if kind == "timeline" else st[1:1 + m] if kind == "scale_compare" else st[1:len(b) - 1]
        minor = st[1:2] if kind == "timeline" else []
        out += [(f / fps, SCORE["item"], "item") for f in items] + [(f / fps, SCORE["phase"], "phase") for f in minor]
    L = (A.get("lipsync") or {}).get(i)
    if shot.get("speaker") and L is not None:
        lead = _line_lead(R, A, i)
        dur = float(L.get("dur") or 0)
        op = L.get("open") or []
        lfps = float(L.get("fps") or fps)
        voiced = [f for f, v in enumerate(op) if v > 0]
        v0 = voiced[0] / lfps if voiced else 0.0
        v1 = (voiced[-1] + 1) / lfps if voiced else dur
        for s, e in L.get("pauses") or []:
            out.append((lead + (s + e) / 2, SCORE["pause"] + min(1.0, (e - s) / .3), "pause"))
        if voiced:
            f = voiced[0]
            while f < voiced[-1]:
                if op[f] <= 0:
                    g = f
                    while g < len(op) and op[g] <= 0:
                        g += 1
                    if g - f >= 2:
                        mid = (f + g) / 2 / lfps
                        if not any(s <= mid <= e for s, e in L.get("pauses") or []):
                            out.append((lead + mid, SCORE["closed"] + min(1.0, .1 * (g - f)), "closed"))
                    f = g
                else:
                    f += 1
        out.append((lead + v1 + LINE_END_PAD, SCORE["line_end"], "line_end"))
        words = str(shot.get("dialogue") or "").split()
        if len(words) > 1:
            total = sum(len(w) + 1 for w in words)
            pos = 0
            for w in words[:-1]:
                pos += len(w) + 1
                out.append((lead + v0 + (v1 - v0) * pos / total, SCORE["text"], "text"))
        lo = lead + v0 + EDGE
        out = [c for c in out if c[2] in ("reveal", "read", "line_end", "item", "phase") or c[0] >= lo]
    if any(c[2] == "reveal" for c in out):
        # a scroll that reveals its lines: cut away from the page only once a line has been read, and into the
        # page only on a reveal; a word boundary may only cut back to the shot's own set-up (the even pieces)
        out = [c if len(c) > 3 else c + (0,) for c in out]
    res = []
    for c in out:
        t, s, k = c[:3]
        # a line's reveal: the first frame that shows it (the cut lands on the line's appearance, never before it)
        tf = (math.ceil(t * fps - 1e-6) if k == "reveal" else round(t * fps)) / fps
        if beats and any(abs(tf - b) <= BEAT_WIN for b in beats):
            s += SCORE["beat"]
        res.append((tf, s, k) + tuple(c[3:]))
    best = {}
    for c in res:
        key = (round(c[0] * fps), c[3] if len(c) > 3 else None)
        if key not in best or c[1] > best[key][1]:
            best[key] = c
    return sorted(best.values(), key=lambda c: (c[0], -c[1]))


def choose(cands, d, mx, avg, fps, odd=False, min_first=0.0, prefer=(), keep=()):
    """Fewest pieces of d seconds, each within [SEG_MIN, mx], cutting only at candidate times; among those, the
    highest total score less the pieces' distance from avg. odd: the number of pieces must be odd. min_first: the
    first cut comes no earlier (s). prefer: candidate kinds that are cuts whenever they fit (a data card's item
    reveals: one cut per item); then the piece count is the best-scoring one, not the fewest. keep: (t0, t1) spans
    (s) that one piece of the shot's own set-up (an even piece) shows whole (clip_spans).
    -> [(t, kind)] or None when no choice fits."""
    F = int(round(d * fps))
    pts = [(0, 0.0, "start", None)]
    for c in cands:
        f = int(round(c[0] * fps))
        if SEG_MIN * fps - 1e-6 <= f <= F - SEG_MIN * fps + 1e-6:
            sc = c[1] + (ITEM_BONUS if c[2] in prefer else -OTHER_MALUS) if prefer else c[1]
            pts.append((f, sc, c[2], c[3] if len(c) > 3 else None))
    pts.append((F, 0.0, "end", None))
    lo, hi = SEG_MIN * fps - 1e-6, mx * fps + 1e-6
    kf = [(math.floor(a * fps + 1e-6), math.ceil(b * fps - 1e-6)) for a, b in keep]
    n = len(pts)
    # best[j][m] = (score, prev) reaching point j with m pieces
    INF = -1e18
    best = [dict() for _ in range(n)]
    best[0][0] = (0.0, None)
    for j in range(1, n):
        fj = pts[j][0]
        for p in range(j):
            span = fj - pts[p][0]
            if not lo <= span <= hi:
                continue
            if p == 0 and j != n - 1 and fj < min_first * fps - 1e-6:
                continue
            fp = pts[p][0]
            for m, (sc, _prev) in best[p].items():
                if kf and any(fp < b and fj > a and (fp > a or fj < b or m % 2) for a, b in kf):
                    continue            # a clip would be cut, or would play in the other set-up's piece
                par = pts[j][3]
                if par is not None and j != n - 1 and (m + 1) % 2 != par:
                    continue            # this cut point leads into the other kind of piece
                v = sc + pts[j][1] - abs(span / fps - avg) * .5
                if v > best[j].get(m + 1, (INF,))[0]:
                    best[j][m + 1] = (v, p)
    if not best[-1]:
        return None
    ms = sorted(m for m in best[-1] if m >= 2 and (not odd or m % 2 == 1))
    if not ms:
        return None
    m = max(ms, key=lambda k: (best[-1][k][0], -k)) if prefer else ms[0]
    cuts, j = [], n - 1
    while m > 0:
        sc, p = best[j][m]
        if j != n - 1:
            cuts.append((pts[j][0] / fps, pts[j][2]))
        j, m = p, m - 1
    return sorted(cuts)


# ------------------------------------------------------------------ plan
def hook_cap(R, mx):
    """B2: the longest first piece of shot 1 when the episode's genre caps the hook (`hook.max_len`), else mx. A data
    card's shot keeps the planner's own cuts (one per item it reveals; more cuts there only repeat the card)."""
    from . import hook
    hs = hook.settings(R.get("ep"), R.get("preset"))
    if R.get("shots") and data_card(R["shots"][0]) is not None:
        return mx
    ml = (hs or {}).get("max_len")
    if isinstance(ml, (int, float)) and not isinstance(ml, bool) and ml >= 2 * SEG_MIN:
        return min(mx, float(ml))
    return mx


def plan(R, A, fps):
    """-> {"max_shot", "avg_shot", "shots": [{shot, id, d, cuts: [s], kinds: [..], why: [..]}], "skipped": [...]}
    or None when the planner does not run for this render."""
    S = settings(R)
    if S is None:
        return None
    mx, avg = S["max_shot"], S["avg_shot"]
    snd = A.get("sound") or {}
    beats = None
    st = snd.get("settings") or {}
    if "cuts" in (st.get("snap") or ()) and isinstance(snd.get("beats"), dict):
        beats = [float(b) for b in snd["beats"].get("beats") or []]
    loop_last = bool(R.get("loop")) and not (R.get("loop") or {}).get("why")
    out = {"version": 1, "max_shot": mx, "avg_shot": avg, "shots": [], "skipped": []}
    starts = A.get("starts") or []
    shot_orig = list(R["shots"])
    cap0 = hook_cap(R, mx)
    for i, d in enumerate(A["durs"]):
        mx = cap0 if i == 0 else S["max_shot"]      # B2: a hook's shot 1 is cut within hook.max_len
        avg = min(S["avg_shot"], mx)
        why = why_not(R, i, d, mx)
        if d <= mx + 1e-6:
            continue
        shot0 = R["shots"][i]
        every = scroll_reveal(R, shot0, d) if why is None else None
        if every is not None:               # B1: a long scroll shows its lines one at a time (planned here)
            R["shots"][i] = with_reveal(shot0, every)
        alts = alternates(R, i) if why is None else []
        if why is None and not alts:
            why = "no alternate set-up (no listener, and no tighter size)"
        if why is not None:
            R["shots"][i] = shot0
            out["skipped"].append({"shot": i, "id": R["shots"][i]["id"], "d": round(d, 4), "why": why})
            continue
        t0 = starts[i] if i < len(starts) else 0.0
        local_beats = [b - t0 for b in beats] if beats else None
        cands = candidates(R, A, i, d, fps, local_beats)
        last_loop = loop_last and i == len(A["durs"]) - 1
        cuts = None
        vs = voiced_span(R, A, i)
        card = data_card(R["shots"][i]) is not None
        keep = clip_spans(R["shots"][i], d, fps)     # a cast `do:` clip plays whole in one own piece
        if card:                            # one cut per item the card reveals, wherever the lengths allow
            cuts = choose(cands, d, mx, avg, fps, odd=last_loop, prefer=("item", "phase"), keep=keep)
        if cuts is None and alts[0] == "listener" and vs is not None:
            # the speaker holds the first half of the line on screen before the cut to the listener
            cuts = choose(cands, d, mx, avg, fps, odd=last_loop, min_first=(vs[0] + vs[1]) / 2,
                          keep=keep)
        if cuts is None:
            cuts = choose(cands, d, mx, avg, fps, odd=last_loop, keep=keep)
        if cuts is None:          # no boundary set fits the cap: even cuts
            even = [(round(d * k / n * fps) / fps, 0.0, "even") for n in (math.ceil(d / mx),)
                    for k in range(1, n)]
            even += [(round(t * fps) / fps, 0.0, "clip_edge") for sp in keep for t in sp]   # (cut beside a clip)
            cuts = choose(cands + even, d, mx, avg, fps, odd=last_loop, keep=keep)
        if cuts is None:
            R["shots"][i] = shot0
            out["skipped"].append({"shot": i, "id": R["shots"][i]["id"], "d": round(d, 4),
                                   "why": ("a do: clip plays across every cut that fits max_shot" if keep and
                                           choose(cands + even, d, mx, avg, fps, odd=last_loop) is not None else
                                           "no cut points fit max_shot with pieces of at least "
                                           f"{SEG_MIN} s")})
            continue
        n = len(cuts) + 1
        kinds = ["own"]
        for k in range(1, n):
            kinds.append(alts[0] if k % 2 == 1 else "own")
        rec = {"shot": i, "id": R["shots"][i]["id"], "d": round(d, 4),
               "cuts": [round(t, 4) for t, _k in cuts], "at": [k for _t, k in cuts], "kinds": kinds}
        if every is not None:
            rec["reveal_every"] = every
        out["shots"].append(rec)
    for p in out["shots"]:                  # plan() leaves R's shots as they were: apply() makes the changes
        if p.get("reveal_every") is not None:
            R["shots"][p["shot"]] = shot_orig[p["shot"]]
    return out


# ------------------------------------------------------------------ pieces
def _piece(R, i, kind, k, t0, dk, D, n):
    shot = R["shots"][i]
    s = copy.deepcopy(shot) if kind != "own" or k else dict(shot)
    if k:
        s["id"] = f"{shot['id']}~{k + 1}"
        s["transition"] = "cut"
        s.pop("sfx", None)
        s.pop("zoom_punch", None)
        s.pop("cut", None)
    if kind == "listener":
        who, e = _listener(R, i)
        card = data_card(shot)
        for key in DROP_ALT:
            s.pop(key, None)
        if card is not None:
            s["insert"] = copy.deepcopy(card)       # the data card stays on screen across the cut
        s["cast"] = [e]
        from . import framing
        own = framing.spec(shot)["size"]
        s["size"] = "medium" if own in ("close-up", "ecu") or held_items(e) else "close-up"
        if card is not None:                # under the card: the listener's full figure (a wide after a full shot:
            s["size"] = "wide" if own == CARD_SIZE else CARD_SIZE      # the next shot differs in size)
        elif k == n - 1 and i + 1 < len(R["shots"]):
            # the piece's cut into the next shot changes size or angle too (skill §3, neighbour_shots)
            nx = R["shots"][i + 1]
            if framing.is_camera(nx) and framing.spec(nx)["size"] == s["size"] and framing.angle_of(nx)[0] == "eye":
                # (a listener with something in hand goes wider, never tighter: the hand and the item stay in)
                s["size"] = "medium" if s["size"] == "close-up" else "full" if held_items(e) else "close-up"
        s["focus"] = who
        s["camera"] = "static"
        if card is not None and dk >= CARD_LISTEN_MOVE_S and _static(shot):
            # under a data card the listener is a small full figure whose listening beats barely show, and the card
            # is still once its number has landed (B2 lands a hook count-up in 9 frames): a held wide reads as a
            # still second (skill §3). The piece drifts back in a gentle pull-out (S3: a slow move keeps a wide
            # alive; a pull-out only shrinks the figure away from the card), or a push-in when the next shot pulls out
            nx = R["shots"][i + 1] if i + 1 < len(R["shots"]) else {}
            from . import camera as camera_mod
            pull = camera_mod.family((nx or {}).get("camera") or "static") != "pull-out"
            s["camera"] = {"move": "pull-out" if pull else "push-in", "amount": CARD_LISTEN_MOVE}
        s["transition"] = "cut"
    elif kind == "punch":
        for key in ("focus", "camera", "zoom_punch"):
            s.pop(key, None)
        s["size"] = _punch_size(R, shot)
        s["focus"] = shot.get("speaker")
        s["camera"] = "static"
    elif kind == "page":
        j, e = scroll_entry(shot)
        s["size"] = "insert"
        s["focus"] = {"who": e["who"], "part": "item"}
        s["camera"] = "static"
        s.pop("angle", None)
    elif kind == "reader":
        j, e = scroll_entry(shot)
        s["size"] = "close-up"
        s["focus"] = e["who"]
        s["camera"] = "static"
    s["_seg"] = {"of": shot["id"], "k": k, "n": n, "t0": t0, "d": dk, "D": D, "kind": kind}
    return s


def apply(R, cp, fps=None):
    """Rewrite R["shots"] (and R["ep"]["shots"]) with the pieces of the plan cp. Idempotent. -> index map
    [original shot index per new shot]."""
    if not cp or not cp.get("shots"):
        return None
    if R.get("_cuts_applied"):
        return R["_cuts_applied"]
    fps = fps or (R["out"].fps if R.get("out") else 30)
    by = {p["shot"]: p for p in cp["shots"]}
    new, imap = [], []
    for i, shot in enumerate(R["shots"]):
        p = by.get(i)
        if p is None:
            new.append(shot)
            imap.append(i)
            continue
        if p.get("reveal_every") is not None:   # a long scroll reveals its lines one at a time
            R["shots"][i] = shot = with_reveal(shot, p["reveal_every"])
        F = int(round(float(p["d"]) * fps))
        bounds = [0] + [int(round(t * fps)) for t in p["cuts"]] + [F]
        D = F / fps
        i0 = len(new)
        for k, kind in enumerate(p["kinds"]):
            a, b = bounds[k], bounds[k + 1]
            s = _piece(R, i, kind, k, a / fps, (b - a) / fps, D, len(p["kinds"]))
            s["_seg"].update(i0=i0, f0=a, fps=fps)   # f0: the piece's first frame on the shot's clock
            new.append(s)
            imap.append(i)
    R["shots"] = new
    R["ep"]["shots"] = new
    R["_cuts_applied"] = imap
    R.pop("_framing", None)
    if R.get("eyeline") is not None:
        from . import eyeline
        eyeline.annotate(R)
    return imap


def apply_tel(R, tel):
    """Gates and checks that prepare an episode again: apply the plan the render stored in its telemetry."""
    cp = (tel or {}).get("cuts") if isinstance(tel, dict) else None
    if cp and cp.get("shots"):
        apply(R, cp, tel.get("fps"))
    return R


def scene_time(shot, t, d):
    """A piece's frame time -> the time on its original shot's clock (t + t0, D); other shots unchanged. A time on
    a frame maps to exactly the shot's own frame time ((f0 + k) / fps, as an uncut shot computes it), so a lookup
    that floors the time (lip sync, mouth shapes) lands on the same frame as in the uncut take."""
    sg = shot.get("_seg") if isinstance(shot, dict) else None
    if not sg:
        return t, d
    fps = sg.get("fps")
    if fps:
        k = t * fps
        kr = round(k)
        if abs(k - kr) < 1e-6:
            return (int(sg["f0"]) + kr) / fps, float(sg["D"])
    return t + float(sg["t0"]), float(sg["D"])


def remap_audio(A, imap, R, fps):
    """The audio result's per-shot lists after the split: lengths per piece, the line's clip, shift and lip-sync
    analysis kept on the original shot's first piece (frame_plan reads pieces through their `_seg.i0`)."""
    if not imap:
        return A
    out = dict(A)
    durs, clips, shifts = [], [], []
    old_shifts = A.get("shifts") or [0.0] * len(A["durs"])
    for j, i in enumerate(imap):
        sg = R["shots"][j].get("_seg")
        durs.append(sg["d"] if sg else A["durs"][i])
        clips.append(A["clips"][i])
        shifts.append(old_shifts[i])
    starts, t0 = [], 0.0
    for d in durs:
        starts.append(t0)
        t0 += d
    first = {}
    for j, i in enumerate(imap):
        first.setdefault(i, j)
    out.update(durs=durs, clips=clips, shifts=shifts, starts=starts,
               orig_durs=list(A["durs"]), orig_starts=list(A.get("starts") or []))
    if A.get("lipsync"):
        out["lipsync"] = {first[i]: L for i, L in A["lipsync"].items() if i in first}
    if A.get("events"):
        ev = []
        for e in A["events"]:
            e = dict(e)
            if isinstance(e.get("shot"), int) and e["shot"] in first:
                at = float(e.get("at", 0.0))
                j = first[e["shot"]]
                while j + 1 < len(imap) and imap[j + 1] == imap[j] and starts[j + 1] <= at + 1e-9:
                    j += 1
                e["shot"] = j
            ev.append(e)
        out["events_cut"] = ev          # the telemetry's audio events (pieces); <video>.sound.json keeps the shots
    return out


def collapse_tel(tel):
    """A telemetry dict whose shots are the episode's own again (the pieces of a cut shot merged, frame records'
    `s` mapped back): for the checks that pair telemetry shots with episode shots by index."""
    cp = tel.get("cuts") if isinstance(tel, dict) else None
    imap = (cp or {}).get("map")
    if not imap:
        return tel
    out = dict(tel)
    fps = float(tel.get("fps") or 30)
    shots, off = [], []
    for j, sh in enumerate(tel["shots"]):
        i = imap[j]
        if shots and len(shots) == i + 1:
            off.append(shots[-1]["frames"] / fps)
            shots[-1] = dict(shots[-1], frames=shots[-1]["frames"] + sh["frames"],
                             piece_ids=shots[-1]["piece_ids"] + [sh["id"]])
        else:
            off.append(0.0)
            first = {k: v for k, v in sh.items() if k not in ("cut_of", "piece", "pieces", "piece_kind", "piece_t0")}
            shots.append(dict(first, index=i, piece_ids=[sh["id"]]))
    out["shots"] = shots
    frames = []
    for fr in tel.get("frames") or []:
        j = fr.get("s")
        if isinstance(j, int) and j < len(imap):
            fr = dict(fr, s=imap[j], t=round(float(fr.get("t", 0.0)) + off[j], 4))
        frames.append(fr)
    out["frames"] = frames
    lip = tel.get("lipsync")
    if isinstance(lip, dict) and isinstance(lip.get("shots"), dict):
        out["lipsync"] = dict(lip, shots={str(imap[int(k)]) if int(k) < len(imap) else k: v
                                          for k, v in lip["shots"].items()})
    return out


def sound_record(cp, A):
    """The planned cuts for <video>.sound.json (next to the beat-snapped ones): absolute times and the piece kinds."""
    out = []
    starts = A.get("orig_starts") or A.get("starts") or []
    for p in cp.get("shots") or []:
        t0 = starts[p["shot"]] if p["shot"] < len(starts) else 0.0
        for t, k, kind in zip(p["cuts"], p["at"], p["kinds"][1:]):
            out.append({"shot": p["shot"], "id": p["id"], "at": round(t0 + t, 4), "on": k, "to": kind})
    return out
