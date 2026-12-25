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
  * `listener`: a close-up of the person the line is said to (another member of the shot's cast, else the scene's
    addressee taken from the nearest shot of the same place). The voice runs on off screen; the listener looks
    towards the speaker (engine/eyeline.py) and acts as a listener (engine/acting.py);
  * `punch`: the same set-up one size tighter on the speaker (wide/full -> medium, two-shot -> medium on the
    speaker, medium -> close-up, close-up -> ECU except in mythology), a static camera with the genre's drift;
  * `page` / `reader`: a scroll shot cuts between the page insert and its reader.
  The shot's own set-up keeps its camera move: the pieces share the original shot's clock (acting, lip sync, mood
  keys, gestures and the camera move run on as one take), as when an editor cuts between cameras of one take.
  The last piece of a looping episode's last shot is always the shot's own set-up (the loop frame).
- Never split (reported with the reason): silent shots, phased / split / POV / OTS / insert / ECU shots (a scroll page
  insert excepted), data cards, physics / fx shots, walks, entrances, contact actions, a tracking camera, a
  `beat: scare` shot, top views, and shots next to a match cut or an object wipe.

`apply(R, plan)` rewrites R["shots"] (the render's own copy) with the pieces; the render workers and the gates
apply the same plan (stored in the telemetry header under `cuts`) to their own preparation. Each piece carries
`_seg` = {of, k, n, t0, d, D, kind, i0}: `scene_time` maps a piece's own time onto the shot's clock.
"""
from __future__ import annotations

import copy
import math

SEG_MIN = 0.9            # s: no piece is shorter (a cut needs time to read)
EDGE = 0.25              # s: no cut in the first 0.25 s of a line (the first word lands on its own set-up)
LINE_END_PAD = 0.12      # s: the reaction cut comes this long after the line's last sound
BEAT_WIN = 0.08          # s: a boundary this close to a beat counts as on the beat
SCORE = {"reveal": 4.0, "read": 4.0, "pause": 3.0, "line_end": 2.5, "closed": 1.0, "text": 0.3, "beat": 1.0}
READ_S = 1.2             # s: a revealed scroll line stays on the page this long before a cut to the reader
TIGHTER = {"wide": "medium", "full": "medium", "two-shot": "medium", "medium": "close-up", "close-up": "ecu"}
NO_ECU_GENRES = ("mythology",)
NO_SPLIT_SIZES = ("pov", "ots", "split", "ecu", "insert")
LISTENER_KEYS = ("who", "held", "seated", "chair", "pose", "lotus", "scale", "crouch", "floor", "ground", "position",
                 "mood")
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
    if extras.has_any(shot):
        return "data card, physics or fx shot"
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


def _listener(R, i):
    """-> (who, cast entry for the listener piece) or (None, None)."""
    shot = R["shots"][i]
    sp = shot.get("speaker")
    if not sp:
        return None, None
    own = [e for e in shot.get("cast") or [] if isinstance(e, dict) and e.get("who") and e["who"] != sp
           and not e.get("hide") and float(e.get("opacity", 1) or 0) >= 1]
    a = _addressee(R, i)
    pick = next((e for e in own if e["who"] == a), own[0] if own else None)
    if pick is not None:
        e = {k: copy.deepcopy(v) for k, v in pick.items() if k in LISTENER_KEYS or k in ("gesture", "look")}
        e.pop("position", None)
        e.pop("look", None)
        return pick["who"], e
    if not a:
        return None, None
    held_here = {str(e.get("held")) for e in shot.get("cast") or [] if isinstance(e, dict) and e.get("held")}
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
                if out.get("held") is not None and (str(out["held"]) in held_here or shots[j].get("action")
                                                    or shots[j].get("pass")):
                    out.pop("held")             # the item is in someone else's hand here (or changes hands there)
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
        out = [c for c in out if c[2] in ("reveal", "read", "line_end") or c[0] >= lo]
    if any(c[2] == "reveal" for c in out):
        # a scroll that reveals its lines: cut away from the page only once a line has been read, and into the
        # page only on a reveal; a word boundary may only cut back to the shot's own set-up (the even pieces)
        out = [c if len(c) > 3 else c + (0,) for c in out]
    res = []
    for c in out:
        t, s, k = c[:3]
        tf = round(t * fps) / fps
        if beats and any(abs(tf - b) <= BEAT_WIN for b in beats):
            s += SCORE["beat"]
        res.append((tf, s, k) + tuple(c[3:]))
    best = {}
    for c in res:
        key = (round(c[0] * fps), c[3] if len(c) > 3 else None)
        if key not in best or c[1] > best[key][1]:
            best[key] = c
    return sorted(best.values(), key=lambda c: (c[0], -c[1]))


def choose(cands, d, mx, avg, fps, odd=False, min_first=0.0):
    """Fewest pieces of d seconds, each within [SEG_MIN, mx], cutting only at candidate times; among those, the
    highest total score less the pieces' distance from avg. odd: the number of pieces must be odd. min_first: the
    first cut comes no earlier (s). -> [(t, kind)] or None when no choice fits."""
    F = int(round(d * fps))
    pts = [(0, 0.0, "start", None)]
    for c in cands:
        f = int(round(c[0] * fps))
        if SEG_MIN * fps - 1e-6 <= f <= F - SEG_MIN * fps + 1e-6:
            pts.append((f, c[1], c[2], c[3] if len(c) > 3 else None))
    pts.append((F, 0.0, "end", None))
    lo, hi = SEG_MIN * fps - 1e-6, mx * fps + 1e-6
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
            for m, (sc, _prev) in best[p].items():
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
    m = ms[0]
    cuts, j = [], n - 1
    while m > 0:
        sc, p = best[j][m]
        if j != n - 1:
            cuts.append((pts[j][0] / fps, pts[j][2]))
        j, m = p, m - 1
    return sorted(cuts)


# ------------------------------------------------------------------ plan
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
    for i, d in enumerate(A["durs"]):
        why = why_not(R, i, d, mx)
        if d <= mx + 1e-6:
            continue
        alts = alternates(R, i) if why is None else []
        if why is None and not alts:
            why = "no alternate set-up (no listener, and no tighter size)"
        if why is not None:
            out["skipped"].append({"shot": i, "id": R["shots"][i]["id"], "d": round(d, 4), "why": why})
            continue
        t0 = starts[i] if i < len(starts) else 0.0
        local_beats = [b - t0 for b in beats] if beats else None
        cands = candidates(R, A, i, d, fps, local_beats)
        last_loop = loop_last and i == len(A["durs"]) - 1
        cuts = None
        vs = voiced_span(R, A, i)
        if alts[0] == "listener" and vs is not None:
            # the speaker holds the first half of the line on screen before the cut to the listener
            cuts = choose(cands, d, mx, avg, fps, odd=last_loop, min_first=(vs[0] + vs[1]) / 2)
        if cuts is None:
            cuts = choose(cands, d, mx, avg, fps, odd=last_loop)
        if cuts is None:          # no boundary set fits the cap: even cuts
            even = [(round(d * k / n * fps) / fps, 0.0, "even") for n in (math.ceil(d / mx),)
                    for k in range(1, n)]
            cuts = choose(cands + even, d, mx, avg, fps, odd=last_loop)
        if cuts is None:
            out["skipped"].append({"shot": i, "id": R["shots"][i]["id"], "d": round(d, 4),
                                   "why": "no cut points fit max_shot with pieces of at least "
                                          f"{SEG_MIN} s"})
            continue
        n = len(cuts) + 1
        kinds = ["own"]
        for k in range(1, n):
            kinds.append(alts[0] if k % 2 == 1 else "own")
        out["shots"].append({"shot": i, "id": R["shots"][i]["id"], "d": round(d, 4),
                             "cuts": [round(t, 4) for t, _k in cuts], "at": [k for _t, k in cuts],
                             "kinds": kinds})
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
        for key in DROP_ALT:
            s.pop(key, None)
        s["cast"] = [e]
        from . import framing
        own = framing.spec(shot)["size"]
        s["size"] = "medium" if own in ("close-up", "ecu") or e.get("held") else "close-up"
        s["focus"] = who
        s["camera"] = "static"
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
    s["_seg"] = {"of": shot["id"], "k": k, "n": n, "t0": round(t0, 6), "d": round(dk, 6), "D": round(D, 6),
                 "kind": kind}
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
        F = int(round(float(p["d"]) * fps))
        bounds = [0] + [int(round(t * fps)) for t in p["cuts"]] + [F]
        D = F / fps
        i0 = len(new)
        for k, kind in enumerate(p["kinds"]):
            a, b = bounds[k], bounds[k + 1]
            s = _piece(R, i, kind, k, a / fps, (b - a) / fps, D, len(p["kinds"]))
            s["_seg"]["i0"] = i0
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
    """A piece's frame time -> the time on its original shot's clock (t + t0, D); other shots unchanged."""
    sg = shot.get("_seg") if isinstance(shot, dict) else None
    if not sg:
        return t, d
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
