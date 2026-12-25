"""IMPROVEMENTS.md B2: the hook block. Only for format-2 episodes with `craft_version: 2`; every other episode never
reaches a change here, so older reels render exactly as before.

Episode key (format 2):

    hook:
      text: "POV: tum proxy lagwa ke canteen gaye"    # the big text card (90 characters at most)
      style: pov            # pov | question | stat | warning | none (none = a plain card); default: the genre
                            # preset's hook.text_style
      cold_open: 05_sir     # optional: this shot plays first (a cold open), the story then runs from the top
      hold: 2.0             # optional: seconds the card stays (0.5-2.5, default 2.5; never past shot 1)

`hook: "some text"` is short for `hook: {text: "some text"}`.

What it does (render.prepare, on the render's own copy of the episode, never on the file):
- **Cold open.** `cold_open` moves the named shot to the front (`reorder`); the direction check orders its episode
  the same way.
- **Shot-1 defaults** from the genre preset's `hook` block, each only where shot 1 leaves it unset:
  - `size: close-up` (when the shot has no size of its own);
  - camera: `hook.camera` on a close-up, medium, two-shot or OTS (`CAMERA_SIZES`: a punch-in on a full shot would cut
    the feet off, an insert / ECU / POV / split frames its detail as it is); a punch-in lands at 0.15 s (`PUNCH_AT`)
    instead of 0.3 s;
  - mood: a focus character (the speaker, else the first in the cast) with no mood or a neutral one gets
    `hook.mood`. A revered character (`reverence: deity` or `revered` in its character file) is never given a mood:
    calm is right for a deity on frame 1 (sensitivity rules F9), and `min_mood: any` gives no mood either;
  - mid-move on frame 0: the focus character's opening mood (and the gesture that comes with it) starts before the
    shot, so frame 0 lands in the middle of the move (`engine/acting.py`, cast `_preroll`).
- **Count-up hook mode.** A `count_up` card on shot 1 lands on its final value in `LAND_FRAMES` frames (insert
  `land:`; any count-up may set `land` itself).
- **Text card.** `text` is drawn as a big card in the top of the platform safe box from frame 0 for `hold` seconds
  (at most 2.5 s and never past shot 1); shot 1 (any size but a wide) is framed with the faces clear of the card
  (framing `_hook_room`). When shot 1 has its own data card, that card is the hook's text and no second card is drawn
  (schema warns). In a looping reel the card fades in over 4 frames (the cut from the last
  frame back to frame 1 stays seamless).
- **Check.** `direction_check.check_hook` measures shot 1: length within `hook.max_len`, the focus mood against
  `hook.min_mood`, a face at least 25 % of the frame height (or a data card), readable text or speech by 0.5 s, and a
  count-up's final value by 0.5 s. It replaces the frame-1 pixel-difference test for these episodes.
"""
import copy
import math
from pathlib import Path

from . import W, H

STYLES = ("pov", "question", "stat", "warning", "none")
KEYS = ("text", "style", "cold_open", "hold")
TEXT_MAX = 90
HOLD_MAX = 2.5
HOLD_MIN = 0.5
PUNCH_AT = 0.15          # s: a hook's punch-in lands this early (camera.DEFAULTS has 0.3 s)
LAND_FRAMES = 9          # frames at 30 fps a hook count-up takes to reach its final value (8-10)
BY_S = 0.5               # check: hook text or speech, and a count-up's final value, by this time
ARM_OVER_RAD = 0.12      # rad (~7 degrees): the most a hook preroll's rising arm swings past its gesture (and back)
FACE_MIN = 0.25          # check: shot 1's biggest face at least this share of the frame height
# moods: neutral (needs replacing on a hook), strong (min_mood: strong), and what a revered character may show
NEUTRAL = ("idle", "neutral", "calm", "gentle", "meditative", "")
STRONG = ("angry", "scared", "shocked", "shock", "cry", "laugh", "determined", "evil", "happy", "grin")
REVERED_OK = ("idle", "neutral", "calm", "gentle", "smile", "meditative", "serene", "blessing", "knowing", "stern",
              "determined", "happy", "love", "sad", "raudra", "prasanna")
# what a deity or revered face shows for a mood outside REVERED_OK (the mythology track's reverence.MOOD_MAP for
# both levels; drawn_mood uses that module when it is present, this copy only names the face in the hook check)
REVERED_DRAWN = {"angry": "raudra", "evil": "raudra", "laugh": "prasanna", "cry": "sad", "smug": "knowing",
                 "secretive": "knowing", "love": "gentle", "embarrassed": "gentle", "shocked": "stern",
                 "scared": "stern", "suspicious": "stern", "confused": "calm", "dead": "meditative"}
FALLBACK_MOOD = {"non-neutral": "happy", "strong": "determined", "reverent": "determined"}
REVERED_KEYS = ("revered", "deity", "sacred")
REVERENCE_LEVELS = ("deity", "revered")     # the `reverence:` levels that count as revered
CAMERA_SIZES = ("close-up", "medium", "two-shot", "ots")     # sizes that take the genre's hook camera

# card layout (design px of 720x1280)
FONT = "Kohinoor Devanagari"
FS = 52.0                # em of the card text: 78 output px at 1080 wide
FS_MIN = 40.0            # smallest em (60 px: still over the 56 px readable floor)
LINES_MAX = 3
PAD_X, PAD_Y = 24.0, 18.0
TOP_GAP = 10.0           # from the safe box top to the card
ROOM_GAP = 14.0          # framing: faces start this far below the card
INK = "16161d"
RED = "c81d25"
HAZARD = "ffd23f"


# ------------------------------------------------------------------ settings
def on(ep):
    from . import presets as presets_mod
    return isinstance(ep, dict) and int(ep.get("format", 1) or 1) == 2 and presets_mod.craft_on(ep)


def block(ep):
    """-> the episode's hook block {text, style, cold_open, hold} (None values when not given), or None. Only for
    format 2 with craft_version 2."""
    if not on(ep):
        return None
    h = ep.get("hook")
    if isinstance(h, str):
        h = {"text": h}
    if not isinstance(h, dict):
        return None
    out = {k: h.get(k) for k in KEYS}
    if not isinstance(out["text"], str) or not out["text"].strip():
        out["text"] = None
    else:
        out["text"] = " ".join(out["text"].split())[:TEXT_MAX]
    if out["style"] not in STYLES:
        out["style"] = None
    hold = out["hold"]
    out["hold"] = float(hold) if isinstance(hold, (int, float)) and not isinstance(hold, bool) else HOLD_MAX
    out["hold"] = max(HOLD_MIN, min(HOLD_MAX, out["hold"]))
    return out


def settings(ep, preset):
    """-> the genre's hook numbers {max_len, min_mood, camera, text_style, mood} for a craft episode, else None."""
    if not on(ep):
        return None
    from . import presets as presets_mod
    return presets_mod.craft_settings(preset or {}, ep)["hook"]


def check_block(data, shots, errs, warns, v2, craft):
    """Schema check of the episode's `hook:` (engine/schema.py check_episode)."""
    if "hook" not in data:
        return
    h = data["hook"]
    if isinstance(h, str):
        h = {"text": h}
    if not isinstance(h, dict):
        errs.append("episode: hook must be a mapping {text, style, cold_open, hold} or a text")
        return
    if not v2:
        warns.append("episode: hook needs format: 2 (ignored)")
        return
    if not craft:
        warns.append("episode: hook needs craft_version: 2 (ignored)")
    for k in h:
        if k not in KEYS:
            warns.append(f"episode: hook.{k}: unknown key (ignored). Allowed: {', '.join(KEYS)}")
    t = h.get("text")
    if t is not None and not isinstance(t, str):
        errs.append("episode: hook.text must be text")
    elif isinstance(t, str) and len(" ".join(t.split())) > TEXT_MAX:
        warns.append(f"episode: hook.text is longer than {TEXT_MAX} characters (cut)")
    if h.get("style") is not None and h["style"] not in STYLES:
        errs.append(f"episode: hook.style '{h['style']}'. Allowed: {', '.join(STYLES)}")
    hd = h.get("hold")
    if hd is not None and (isinstance(hd, bool) or not isinstance(hd, (int, float)) or not
                           HOLD_MIN <= hd <= HOLD_MAX):
        errs.append(f"episode: hook.hold must be {HOLD_MIN}-{HOLD_MAX} seconds")
    co = h.get("cold_open")
    first = None
    if isinstance(shots, list) and shots:
        ci = cold_index(shots, co) if co is not None else None
        first = shots[ci if ci is not None else 0]
    if craft and isinstance(t, str) and t.strip() and isinstance(first, dict) and top_card(first):
        warns.append("episode: hook.text is not drawn: shot 1 has a data card (insert), which is the hook's text; "
                     "move the card to a later shot to have the text card")
    if co is not None and cold_index(shots, co) is None:
        ids = [str(s.get("id")) for s in shots if isinstance(s, dict) and s.get("id")]
        errs.append(f"episode: hook.cold_open '{co}' names no shot (a shot id, or its number 1-{len(shots)})"
                    + (f". Shot ids: {', '.join(ids[:12])}" if ids else ""))


def cold_index(shots, co):
    """The index of the shot `cold_open` names (its id, or its 1-based number), else None."""
    if not isinstance(shots, list) or co is None or isinstance(co, bool):
        return None
    if isinstance(co, int):
        return co - 1 if 1 <= co <= len(shots) else None
    for i, s in enumerate(shots):
        if isinstance(s, dict) and str(s.get("id")) == str(co):
            return i
    return None


# ------------------------------------------------------------------ cold open
def reorder(ep):
    """Cold open: move the shot `hook.cold_open` names to the front of ep["shots"] (in place; the render's or the
    checker's own copy). -> {"id", "from"} or None. Idempotent: the shot already first is left there."""
    b = block(ep)
    if not b or b.get("cold_open") is None:
        return None
    shots = ep.get("shots")
    i = cold_index(shots, b["cold_open"])
    if isinstance(b["cold_open"], int) and ep.get("_cold_open"):
        return ep["_cold_open"]         # a number counts in the file's order: already moved
    if i is None:
        return None
    if i > 0:
        s = shots.pop(i)
        shots.insert(0, s)
        ep["_cold_open"] = {"id": s.get("id"), "from": i}
    return ep.get("_cold_open")


# ------------------------------------------------------------------ characters
def revered(cid, chars=None, ep=None, root=None):
    """A deity or revered character, never given a mood by the hook. The project's one flag is
    `reverence: deity | revered | antagonist | none` (lab sensitivity rules 1.1; mythology bases such as devi carry it):
    `deity` and `revered` count, `antagonist` and `none` do not. A character that `extends:` a parent without its own
    flag inherits the parent's (looked up in characters/ and characters/bases/, a few levels deep). The older spellings
    `revered: true`, `deity: true`, `sacred: true` or one of those words in `tags` also count."""
    d = None
    if isinstance(chars, dict):
        d = chars.get(cid)
    if d is None and isinstance(ep, dict):
        d = (ep.get("character_defs") or {}).get(cid)
    seen = set()
    while isinstance(d, dict) and len(seen) < 6:
        lv = d.get("reverence")
        if isinstance(lv, str) and lv.strip():
            return lv.strip().lower() in REVERENCE_LEVELS
        if any(d.get(k) is True for k in REVERED_KEYS):
            return True
        tags = d.get("tags") or []
        if isinstance(tags, list) and any(str(t).lower() in REVERED_KEYS for t in tags):
            return True
        par = d.get("extends")
        if not isinstance(par, str) or not par or par in seen:
            return False
        seen.add(par)
        d = _parent(par, root)
    return False


def _parent(pid, root=None):
    """A parent character's file (characters/<id>.yaml, else characters/bases/<id>.yaml), or None."""
    from . import characters as chars_mod
    base = root or chars_mod.ROOT
    try:
        return chars_mod.load_character(pid, base, [Path(base) / "characters" / "bases"])
    except Exception:       # noqa: BLE001 - a missing or broken parent is not revered
        return None


def mood_ok(mood, min_mood, is_revered=False):
    """Does a shot-1 face mood meet the preset's min_mood?"""
    m = str(mood or "idle")
    if min_mood in (None, "any"):
        return True
    if is_revered:
        return m in REVERED_OK      # calm is right for a deity on frame 1 (sensitivity F9), whatever the genre asks
    if min_mood == "strong":
        return m in STRONG
    return m not in NEUTRAL


def drawn_mood(mood, is_revered=False):
    """The face a shot-1 mood is drawn as: itself, or for a deity / revered character the reverence face for it
    (shocked -> stern, angry -> raudra, cry -> sad; sensitivity rules F9 and B3)."""
    if not is_revered or not isinstance(mood, str):
        return mood
    try:
        from . import reverence
        return reverence.map_mood("revered", mood)
    except ImportError:         # the reverence layer is not on this branch: the same table
        from . import rig
        m = rig.MOOD_ALIAS.get(mood, mood)
        return m if m in REVERED_OK else REVERED_DRAWN.get(m, "calm")


def focus_index(shot):
    cast = [e for e in (shot.get("cast") or []) if isinstance(e, dict)]
    spk = shot.get("speaker")
    for j, e in enumerate(shot.get("cast") or []):
        if isinstance(e, dict) and spk and e.get("who") == spk:
            return j
    for j, e in enumerate(shot.get("cast") or []):
        if isinstance(e, dict) and e.get("who"):
            return j
    return None if not cast else 0


def _first_mood(e):
    m = e.get("mood")
    if isinstance(m, list):
        for k in m:
            if isinstance(k, dict):
                return k.get("mood", "idle")
        return None
    return m


# ------------------------------------------------------------------ render
def prepare(R):
    """render.prepare (format 2): cold open, shot-1 defaults, count-up hook mode and the card layout. Sets R["hook"]
    (None when the episode has no craft hook) and returns it."""
    ep = R.get("ep") or {}
    R["hook"] = None
    if not R.get("v2") or not on(ep) or not R.get("shots"):
        return None
    hs = settings(ep, R.get("preset"))
    b = block(ep) or {}
    co = reorder(ep)
    shots = R["shots"]
    s0 = shots[0]
    auto = {}
    preset = R.get("preset") or {}
    sd = preset.get("shot_defaults") or {}
    # size: a close-up when shot 1 has none of its own
    if "size" not in s0 and s0.get("type", sd.get("type", "close-up")) == sd.get("type", "close-up") and \
            not s0.get("split") and not s0.get("phases"):
        s0["size"] = "close-up"
        auto["size"] = "close-up"
    # camera: the genre's hook move when shot 1 kept the default camera, on a shot whose size band survives the move
    # (a punch-in on a full shot cuts the feet off; an insert, ECU, POV or split frames its detail as it is)
    from . import framing
    try:
        size = framing.spec(s0)["size"]
    except Exception:       # noqa: BLE001 - an unknown size keeps its camera
        size = None
    cam = hs.get("camera")
    if cam and size in CAMERA_SIZES and "_camera_auto" in s0 and s0.get("camera") == s0["_camera_auto"]:
        s0["camera"] = {"move": "punch-in", "at": PUNCH_AT} if cam == "punch-in" else cam
        s0["_camera_auto"] = copy.deepcopy(s0["camera"])
        auto["camera"] = s0["camera"]
    # mood and the mid-move start of the focus character
    fi = focus_index(s0)
    if fi is not None:
        e = s0["cast"][fi]
        who = e.get("who")
        rev = revered(who, R.get("chars"), ep, R.get("root"))
        mm = hs.get("min_mood") or "any"
        m0 = _first_mood(e)
        want = hs.get("mood") or FALLBACK_MOOD.get(mm)
        if mm != "any" and not rev and want and (m0 is None or str(m0) in NEUTRAL):
            if isinstance(e.get("mood"), list) and e["mood"] and isinstance(e["mood"][0], dict):
                e["mood"] = [dict(e["mood"][0], mood=want)] + list(e["mood"][1:])
            else:
                e["mood"] = want
            auto["mood"] = {"who": who, "mood": want}
        if not e.get("walk") and not e.get("enter") and str(_first_mood(e) or "idle") not in NEUTRAL:
            e["_preroll"] = True
            auto["preroll"] = who
    # count-up hook mode
    ins = s0.get("insert")
    if isinstance(ins, dict) and ins.get("kind") == "count_up" and ins.get("land") is None:
        fps = R["out"].fps if R.get("out") else 30
        s0["insert"] = dict(ins, land=max(1, int(round(LAND_FRAMES * fps / 30.0))))
        auto["land"] = s0["insert"]["land"]
    card = None
    if b.get("text"):
        if top_card(s0):
            # shot 1's own data card is the hook's text (title and number from frame 0); a second card would cover
            # it or the face framed beside it (schema warns)
            auto["card"] = "skipped: shot 1 has a data card"
        else:
            style = b.get("style") or hs.get("text_style") or "none"
            card = layout(b["text"], style, preset)
            card["hold"] = b["hold"]
            s0["_hook_room"] = list(card["box"])
    R["hook"] = {"shot": s0.get("id"), "card": card, "auto": auto, "cold_open": co,
                 "max_len": hs.get("max_len"), "min_mood": hs.get("min_mood")}
    return R["hook"]


def top_card(shot):
    """True when the shot carries a data card (insert): the card is then the hook's text (its title and number show
    from frame 0) and the safe box has no room for a second card with a face framed clear of both."""
    from . import inserts
    ins = shot.get("insert") if isinstance(shot, dict) else None
    return isinstance(ins, dict) and ins.get("kind") in inserts.KINDS


def preroll_s(mood):
    """Seconds the hook's opening mood change starts before frame 0: frame 0 then lands half-way through the move
    (after the anticipation, at the middle of act + overshoot: the blend weight is about 0.5 and fastest)."""
    from . import acting
    p = acting.profile(mood)
    return (p["antic"] + (p["act"] + p["over"]) * .5) / acting.REF_FPS


# ------------------------------------------------------------------ text card
def _accent(preset):
    from . import inserts
    return inserts.palette({}, preset)["accent"]


def _font(c, word, fs):
    from . import shots
    sh = shots._shape(c, word, fs)
    face = shots._hb_font()[3] if (sh and shots._hb_font()) else FONT
    import cairo
    c.select_font_face(face, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    c.set_font_size(fs)
    return sh


def _word_w(c, word, fs):
    sh = _font(c, word, fs)
    return sh[1] if sh else c.text_extents(word).x_advance


def _wrap(c, words, fs, max_w):
    sp = _word_w(c, " ", fs) or fs * .28
    lines, cur, cw = [], [], 0.0
    for w in words:
        ww = _word_w(c, w, fs)
        add = ww if not cur else cw + sp + ww
        if cur and add > max_w:
            lines.append(cur)
            cur, cw = [w], ww
        else:
            cur.append(w)
            cw = add
    if cur:
        lines.append(cur)
    return lines, sp


def layout(text, style, preset=None):
    """-> {text, style, lines [[words]], fs, box (design px), icon, accent}: the card's wrapped text and box, the same
    on every frame (measured once on a scratch surface)."""
    import cairo
    from .shots import SAFE_DESIGN
    sx0, sy0, sx1, _sy1 = SAFE_DESIGN
    x0, x1 = sx0 + 8.0, sx1 - 8.0
    icon = 64.0 if style in ("warning", "question") else 0.0
    words = text.split()
    if style == "pov" and not text.lower().startswith("pov"):
        words = ["POV:"] + words
    c = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 8, 8))
    fs = FS
    while True:
        lines, sp = _wrap(c, words, fs, (x1 - x0) - 2 * PAD_X - icon)
        widest = max(sum(_word_w(c, w, fs) for w in ln) + sp * (len(ln) - 1) for ln in lines)
        if (len(lines) <= LINES_MAX and widest <= (x1 - x0) - 2 * PAD_X - icon + .5) or fs <= FS_MIN:
            break
        fs = max(FS_MIN, fs - 2.0)
    if len(lines) > LINES_MAX:
        lines = lines[:LINES_MAX]
        lines[-1] = lines[-1] + ["…"]
    lh = fs * 1.22
    hh = 2 * PAD_Y + lh * len(lines) + (10.0 if style == "warning" else 0.0)
    y0 = sy0 + TOP_GAP
    y1 = y0 + hh
    return {"text": text, "style": style, "lines": lines, "fs": fs, "lh": lh, "box": (x0, y0, x1, y1),
            "icon": icon, "accent": _accent(preset)}


def card_state(R, si, t, d, frame_no):
    """-> (alpha, scale) of the hook card on this frame, or None when it is not shown."""
    hk = R.get("hook") or {}
    card = hk.get("card")
    if not card:
        return None
    shot = R["shots"][si]
    sid = (shot.get("_seg") or {}).get("of") or shot.get("id")
    if sid != hk.get("shot"):
        return None
    fps = R["out"].fps if R.get("out") else 30
    tg = frame_no / float(fps)
    hold = float(card.get("hold", HOLD_MAX))
    if tg >= hold:
        return None
    a = max(0.0, min(1.0, (hold - tg) * fps / 5.0))      # fades out over the last 5 frames of the hold
    lp = R.get("loop")
    if isinstance(lp, dict) and not lp.get("why"):
        # a looping reel: the card fades in over 4 frames, so the cut from the last frame back to frame 1 stays
        # seamless (the last shot draws no card)
        a = min(a, frame_no / 4.0)
    k = min(1.0, frame_no / 4.0)                          # pops from 94 % to full size over 4 frames (moves on f0)
    sc = .94 + .06 * (1 - (1 - k) ** 3)
    return a, sc


def draw(surf, R, si, t, d, frame_no, tel=None):
    """Draw the hook card over the finished frame (design space scaled to the surface width)."""
    st = card_state(R, si, t, d, frame_no)
    if st is None:
        return None
    import cairo
    from .flat import rrect_path, src, fill_ink
    from . import textlog
    a, sc = st
    if a <= 0:
        return None
    card = R["hook"]["card"]
    c = cairo.Context(surf)
    k = surf.get_width() / W
    if k != 1.0:
        c.scale(k, k)
    x0, y0, x1, y1 = card["box"]
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    style, acc, fs, lh = card["style"], card["accent"], card["fs"], card["lh"]
    c.save()
    c.translate(cx, cy); c.scale(sc, sc); c.translate(-cx, -cy)
    c.push_group()
    w, h = x1 - x0, y1 - y0
    rrect_path(c, x0 + 3, y0 + 6, w, h, 22); src(c, "000000", .28); c.fill()
    text_col, num_col, first_col = "ffffff", None, None
    top = y0
    if style == "question":
        rrect_path(c, x0, y0, w, h, 22); fill_ink(c, "fffdf5", 4.0)
        text_col = INK
    elif style == "stat":
        rrect_path(c, x0, y0, w, h, 22); fill_ink(c, HAZARD, 4.0)
        text_col, num_col = INK, RED
    elif style == "warning":
        rrect_path(c, x0, y0, w, h, 22); fill_ink(c, "1b1b24", 4.0, .94)
        c.save(); rrect_path(c, x0, y0, w, 14, 7); c.clip()
        src(c, HAZARD); c.paint()
        for xs in range(int(x0) - 20, int(x1) + 20, 28):
            c.move_to(xs, y0 + 14); c.line_to(xs + 14, y0); c.line_to(xs + 26, y0); c.line_to(xs + 12, y0 + 14)
            c.close_path()
        src(c, INK); c.fill()
        c.restore()
        top = y0 + 10.0
    else:                       # pov / none: a dark card, white text
        rrect_path(c, x0, y0, w, h, 22); fill_ink(c, "1b1b24", 4.0, .9)
        if style == "pov":
            first_col = acc
    tx0 = x0 + PAD_X + card["icon"]
    if card["icon"]:
        icx, icy, r = x0 + PAD_X + card["icon"] * .4, (top + y1) / 2, card["icon"] * .36
        if style == "warning":
            c.move_to(icx, icy - r * 1.05); c.line_to(icx + r * 1.1, icy + r * .85); c.line_to(icx - r * 1.1, icy + r * .85)
            c.close_path(); fill_ink(c, HAZARD, 3.0)
            c.rectangle(icx - 3.2, icy - r * .45, 6.4, r * .78); src(c, INK); c.fill()
            c.arc(icx, icy + r * .55, 3.8, 0, 2 * math.pi); src(c, INK); c.fill()
        else:
            c.arc(icx, icy, r * 1.05, 0, 2 * math.pi); fill_ink(c, HAZARD, 3.0)
            _glyphs(c, "?", icx, icy + r * .52, r * 1.5, INK, center=True)
    n = len(card["lines"])
    for li, ln in enumerate(card["lines"]):
        y = top + PAD_Y + lh * li + fs * .98
        sp = _word_w(c, " ", fs) or fs * .28
        width = sum(_word_w(c, wd, fs) for wd in ln) + sp * (len(ln) - 1)
        x = tx0 + ((x1 - PAD_X - tx0) - width) / 2
        line_text = " ".join(ln)
        c.new_path()
        for wi, wd in enumerate(ln):
            col = text_col
            if first_col and li == 0 and wi == 0:
                col = first_col
            elif num_col and any(ch.isdigit() for ch in wd):
                col = num_col
            x += _glyphs(c, wd, x, y, fs, col) + sp
        # telemetry: the whole line's ink box (one readable text per line)
        _path_line(c, ln, tx0 + ((x1 - PAD_X - tx0) - width) / 2, y, fs, sp)
        textlog.record(c, "hook", line_text, fs)
        c.new_path()
    del n
    c.pop_group_to_source()
    c.paint_with_alpha(a)
    c.restore()
    if tel is not None:
        bx = [round(v * k, 1) for v in card["box"]]
        tel["hook"] = {"box": bx, "alpha": round(a, 3), "style": style}
    return card


def _glyphs(c, s, x, y, fs, col, center=False):
    """Fill text s with its baseline at y, starting at x (or centred on x). -> advance width."""
    import cairo
    from .flat import src
    sh = _font(c, s, fs)
    wd = sh[1] if sh else c.text_extents(s).x_advance
    xx = x - wd / 2 if center else x
    c.new_path()
    if sh:
        c.glyph_path([cairo.Glyph(g, xx + gx, y + gy) for g, gx, gy in sh[0]])
    else:
        c.move_to(xx, y); c.text_path(s)
    src(c, col); c.fill()
    return wd


def _path_line(c, words, x, y, fs, sp):
    import cairo
    c.new_path()
    for wd in words:
        sh = _font(c, wd, fs)
        if sh:
            c.glyph_path([cairo.Glyph(g, x + gx, y + gy) for g, gx, gy in sh[0]])
            x += sh[1] + sp
        else:
            c.move_to(x, y); c.text_path(wd)
            x += c.text_extents(wd).x_advance + sp


def room(S, box):
    """Framing (engine/framing.py): the safe region S (x0, y0, x1, y1) with the faces kept clear of the hook card
    (below a card at the top, above one at the bottom)."""
    x0, y0, x1, y1 = S
    if box[1] - y0 <= (y1 - y0) * .25:
        top = box[3] + ROOM_GAP
        if top > y0 and (y1 - top) >= (y1 - y0) * .45:
            return (x0, top, x1, y1)
        return S
    bot = box[1] - ROOM_GAP
    if bot < y1 and (bot - y0) >= (y1 - y0) * .45:
        return (x0, y0, x1, bot)
    return S
