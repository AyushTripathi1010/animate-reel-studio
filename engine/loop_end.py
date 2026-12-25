"""IMPROVEMENTS.md S7: loop endings (research section 5: every replay of a Short counts as a view).

Episode key `loop:` (format 2):
- `true`: a visual loop: the last frame leads into frame 1 (check_ending: SSIM of the two frames >= loop_ssim).
- `sentence`: the same visual loop, plus a sentence loop: the last line flows into the first line
  ("...aur isliye" -> line 1), so it must not end on a full stop (check_ending `loop_join`).
- `false`: no loop.
- absent: no loop, except with `craft_version: 2`, where the genre preset's `loop` is the default (on for comedy,
  facts and kids). The default never applies to a cliffhanger (`cliffhanger:` or a last shot with
  `beat: cliffhanger`: a part that asks for the next one does not loop) or to an episode that ends on black
  (`end: fade-black`): an explicit ending wins over the genre default.

Render (only format 2 with `craft_version: 2`; every other episode is drawn exactly as before, whatever its `loop`):
with a loop on, the last shot reuses shot 1's set-up so the cut back to frame 1 is seamless:
- set-up: shot 1's location state (`bg`), shot size (`size` / `type`) and `angle`, when both shots are in the same
  location (a last shot somewhere else keeps its own place: the engine never moves the story);
- colour: shot 1's `grade`, `light`, `rim` and colour effects (tint, dark-overlay, ...; sound effects stay);
- card room: when shot 1 carries a data card (`insert:`), the last shot is framed around the room that card took
  (the card itself is not drawn again), so the same figure lands where frame 1 shows it;
- camera: the last shot ends on shot 1's opening framing. A move that ends off the rest framing (a push, punch-in or
  pan) becomes a `pull-out` (by shot 1's push amount when shot 1 pushes, so the reel's last move undoes its first);
  when shot 1 opens zoomed in (pull-out, snap-zoom-out), the last shot pushes in by that amount.
Split, POV, OTS and insert-size shots, and shots with phases, are left as they are (their opening or closing framing is
not one set-up). The changes are made on the render's own copy of the episode, never on the file.
"""
import re

from . import presets as presets_mod

MODES = ("frame", "sentence")
SETUP_KEYS = ("size", "type", "_type_auto", "angle", "bg")
COLOUR_KEYS = ("grade", "light", "rim")
SKIP_SIZES = ("ots", "pov", "split", "insert")
# moves whose last frame is not the size's rest framing (zoomed in or panned): a loop's last shot cannot end on them
OFF_REST_END = ("push-in", "slow-push", "slow-zoom", "punch-in", "pan-left", "pan-right", "pan")
# moves whose first frame is zoomed in by `amount`
ZOOMED_START = ("pull-out", "snap-zoom-out")
PUSHES = ("push-in", "slow-push", "slow-zoom")
DEFAULT_RETURN = 0.06            # the pull-out amount when neither shot gives one (camera.VARY's gentle pull-out)
# a line that ends on one of these closes the sentence (Latin and Devanagari full stops, ! and ?)
_CLOSED = re.compile(r"(?<![.…])[.!?।॥]$")
_TRAIL = " \t\"'“”‘’)]*_"


def mode(ep, preset=None):
    """-> "frame" | "sentence" | None: the episode's loop. An explicit `loop:` wins (true, "sentence", false); without
    one, craft_version 2 takes the preset's `loop` unless the episode is a cliffhanger or ends on black."""
    if not isinstance(ep, dict):
        return None
    v = ep.get("loop")
    if v is True:
        return "frame"
    if v == "sentence":
        return "sentence"
    if v is not None:
        return None
    if not presets_mod.craft_on(ep) or not isinstance(preset, dict):
        return None
    if not presets_mod.craft_settings(preset, ep).get("loop"):
        return None
    shots = ep.get("shots") or []
    if ep.get("cliffhanger") or (shots and isinstance(shots[-1], dict) and shots[-1].get("beat") == "cliffhanger"):
        return None
    end = ep.get("end")
    if end == "fade-black" or (isinstance(end, dict) and end.get("type") == "fade-black"):
        return None
    return "frame"


def _move(cam):
    from . import camera as camera_mod
    return camera_mod.parse(cam)


def _special(s):
    return bool(s.get("split") or s.get("pov") or s.get("phases")) or \
        s.get("size") in SKIP_SIZES


def _return_camera(first, last):
    """The last shot's camera for a loop, or None to keep its own (it already ends on shot 1's opening framing)."""
    f, l_ = _move(first.get("camera")), _move(last.get("camera"))
    if f["move"] in ZOOMED_START:
        a = float(f.get("amount") or DEFAULT_RETURN)
        if l_["move"] in PUSHES and abs(float(l_.get("amount") or 0) - a) < 1e-6:
            return None
        return {"move": "push-in", "amount": a}
    if l_["move"] not in OFF_REST_END:
        return None                     # static, pull-out, shake, snap-zoom-out, zoom-punch, track: end at rest
    if f["move"] in PUSHES and f.get("amount"):
        a = float(f["amount"])
    elif l_["move"] in PUSHES + ("punch-in",) and l_.get("amount"):
        a = float(l_["amount"])
    else:
        a = DEFAULT_RETURN
    return {"move": "pull-out", "amount": round(min(a, .25), 4)}


def apply(ep, preset):
    """S7: make the last shot of a looping craft_version 2 episode reuse shot 1's set-up, size, colour and opening
    framing. ep is a NORMALISED format-2 episode (the render's own copy: it is changed in place). -> a report dict
    {mode, changed: [keys], camera, why} or None when the episode does not loop or is not craft 2. Idempotent."""
    if not isinstance(ep, dict) or not presets_mod.craft_on(ep):
        return None
    m = mode(ep, preset)
    shots = ep.get("shots") or []
    if m is None or len(shots) < 2:
        return None
    first, last = shots[0], shots[-1]
    if last.get("_loop") is not None:
        return last["_loop"]
    rep = {"mode": m, "changed": [], "camera": None, "why": None}
    if _special(first) or _special(last):
        rep["why"] = "shot 1 or the last shot is a split, POV, OTS, insert-size or phased shot (left as written)"
    elif (first.get("background") or None) != (last.get("background") or None):
        rep["why"] = (f"the last shot is in {last.get('background')}, shot 1 in {first.get('background')} "
                      "(the place is the story: left as written)")
    else:
        for k in SETUP_KEYS + COLOUR_KEYS:
            if first.get(k) != last.get(k):
                rep["changed"].append(k.lstrip("_"))
                if k in first:
                    last[k] = first[k]
                else:
                    last.pop(k, None)
        rep["changed"] = [k for k in dict.fromkeys(rep["changed"]) if k != "type_auto"]
        from .shots import VISUAL_EFFECTS
        fx_first = [e for e in first.get("effects") or [] if _fx_name(e) in VISUAL_EFFECTS]
        fx_last = [e for e in last.get("effects") or [] if _fx_name(e) in VISUAL_EFFECTS]
        if fx_first != fx_last:
            last["effects"] = [e for e in last.get("effects") or [] if _fx_name(e) not in VISUAL_EFFECTS] + \
                [dict(e) if isinstance(e, dict) else e for e in fx_first]
            rep["changed"].append("effects")
        if isinstance(first.get("insert"), dict) and not isinstance(last.get("insert"), dict):
            last["_loop_room"] = first["insert"]      # framing.py: frame around shot 1's card room (no card drawn)
            rep["changed"].append("card room")
        if first.get("_hook_room") and not last.get("_hook_room"):
            last["_hook_room"] = list(first["_hook_room"])   # B2: the room shot 1's hook card took (no card drawn)
            rep["changed"].append("hook card room")
        cam = _return_camera(first, last)
        if cam is not None:
            rep["camera"] = {"was": last.get("camera"), "now": cam}
            last["camera"] = cam
    who = [_who(s) for s in (first, last)]
    if who[0] != who[1]:
        rep["note"] = (f"shot 1 shows {', '.join(who[0]) or 'nobody'}, the last shot {', '.join(who[1]) or 'nobody'}: "
                       "end on shot 1's character for a frame that matches")
    last["_loop"] = rep
    return rep


def _who(s):
    return sorted({c.get("who") for c in s.get("cast") or [] if isinstance(c, dict) and c.get("who")})


def _fx_name(e):
    return e.get("name") if isinstance(e, dict) else e


def _text(s):
    """The caption a shot shows or speaks: its dialogue, else its caption text."""
    for k in ("dialogue", "caption"):
        v = s.get(k)
        if isinstance(v, dict):
            v = v.get("text")
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def sentence_join(ep):
    """`loop: sentence`: does the last line run on into the first? -> {ok, first, last, why}. The last line must not
    close its sentence (it ends on a word, a comma, a dash or an ellipsis, not on . ! ? or a danda), and the two
    lines must differ."""
    texts = [t for t in (_text(s) for s in ep.get("shots") or [] if isinstance(s, dict)) if t]
    if len(texts) < 2:
        return {"ok": False, "first": texts[0] if texts else None, "last": None,
                "why": "a sentence loop needs at least two lines"}
    first, last = texts[0], texts[-1]
    tail = last.rstrip(_TRAIL)
    if first.strip().lower() == last.strip().lower():
        return {"ok": False, "first": first, "last": last, "why": "the last line repeats the first"}
    if _CLOSED.search(tail):
        return {"ok": False, "first": first, "last": last,
                "why": f"the last line ends the sentence ('{tail[-1]}'): end it open (a word, ',' or '...') so it "
                       "runs into line 1"}
    return {"ok": True, "first": first, "last": last, "why": None}
