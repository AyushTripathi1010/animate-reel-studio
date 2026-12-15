"""Shot-list text (video-direction skill §14) <-> episode YAML, both ways, without loss.

    text = to_text(episode)                      # episode: dict (raw YAML data) or a path
    episode, warnings = from_text(text)          # -> raw episode dict (what episodes/<id>.yaml holds)
    python tools/shotlist.py export EPISODE.yaml [-o OUT.txt] | import SHOTLIST.txt [-o OUT.yaml]

The text is the skill's shot list, one block per shot, plus a reel header:

    REEL part2 | "Bunty ki Galti" | comedy | hinglish | format 2
    Cast: Bunty, Pappu, Sharma Sir

    SHOT 03 | 3.7-5.6s | Classroom | TWO-SHOT on Pappu and Bunty, eye level | punchline
    Frame: FG desk edge | MG Pappu left, Bunty right | BG board, clock, ceiling fan, students
    Action: Pappu points; Bunty cowers; Pappu gives phone to Bunty at 0.4s for 0.8s
    Acting: Pappu smug; Bunty scared then shocked at 60%
    Camera: slow push 8% | Cut: whip pan dir left, on the pointing hand
    Audio: Pappu: "Le, tera phone." [whisper] (Whisper, smug) + whoosh at 0.2s

Rules (every line is optional except the SHOT header):
- Header fields after `SHOT nn [id]` are recognised by their form: a time range (`3.7-5.6s`, the planned `time:`),
  a SIZE (with `on <focus>`, `over <who>`, `of <who> (<mask>)` and `, <angle>`), a story beat, else the location.
- `Frame:` MG lists the cast (`Name position`). FG and BG are read from the location file on export; text that
  differs is kept as written (see memory below).
- `Action:` clauses (`;`): gestures (`Pappu points`), `looks at <who>`, `holds <item>`, `is seated`, `walks ...`,
  `enters from left`, the contact verbs (`gives <item> to`, `shakes hands with`, `hugs`, `sits`, `stands`) and
  group reactions (`Everyone react shocked at 62% led by Bunty`).
- `Acting:` the mood of each cast member (`Bunty scared then shocked at 60%`).
- `Camera:` the one main move; `Cut:` the cut OUT of this shot (= the next shot's `transition:`, or the episode
  `end:` on the last shot) and why it is cut there (the shot's `cut:`).
- `Audio:` `Speaker: "line" [style] (direction)` or `silence`, then `+ sfx at 0.2s`.
- `Extra:` everything else, as one-line flow YAML, so YAML -> text -> YAML keeps every key.

Memory: when a line of imported text is not exactly what the exporter would write for the data it produced (free
phrases like "one student turns to look", other spellings, a different FG/BG description), the original line is
kept in the shot's `shotlist:` key together with the exporter's version. The next export writes the original back
as long as the data still gives the same exporter version; after an edit in the YAML the fresh line wins. So
text -> YAML -> text is identical, and YAML -> text -> YAML keeps the data.
"""
from __future__ import annotations

import copy
import json
import re
from pathlib import Path

import yaml

from . import ROOT

LABELS = ("frame", "action", "acting", "camera", "audio")
LABEL_RE = re.compile(r"^([A-Za-z][A-Za-z ]{0,20}):\s?(.*)$")
SHOT_RE = re.compile(r"^SHOT\s+(\d{1,3})(?:\s+([A-Za-z0-9_-]+))?\s*(?:\|\s*(.*))?$", re.I)
REEL_RE = re.compile(r"^REEL\s+(.*)$", re.I)
TIME_RE = re.compile(r"^\d+(?:\.\d+)?\s*-\s*\d+(?:\.\d+)?\s*s?$")
NUM_RE = re.compile(r"^-?\d+(?:\.\d+)?(?:e-?\d+)?$")

SIZE_WORDS = {"wide": "WIDE", "full": "FULL", "medium": "MEDIUM", "close-up": "CLOSE-UP", "ecu": "ECU",
              "insert": "INSERT", "two-shot": "TWO-SHOT", "ots": "OTS", "pov": "POV", "split": "SPLIT"}
SIZE_SYN = {"ws": "wide", "wide shot": "wide", "establishing": "wide", "fs": "full", "full shot": "full",
            "ms": "medium", "mid": "medium", "mid shot": "medium", "medium shot": "medium", "cu": "close-up",
            "closeup": "close-up", "close up": "close-up", "xcu": "ecu", "extreme close-up": "ecu",
            "extreme close up": "ecu", "two shot": "two-shot", "2-shot": "two-shot", "over the shoulder": "ots",
            "over-the-shoulder": "ots", "point of view": "pov", "split screen": "split", "split-screen": "split"}
ANGLE_WORDS = {"eye": "eye level", "low": "low angle", "high": "high angle", "dutch": "dutch", "top": "top view"}
ANGLE_SYN = {"eye": "eye", "eye level": "eye", "eye-level": "eye", "low": "low", "low angle": "low",
             "high": "high", "high angle": "high", "dutch": "dutch", "dutch angle": "dutch", "tilted": "dutch",
             "top": "top", "top view": "top", "top-down": "top", "overhead": "top"}
TRANS_WORDS = {"cut": "hard cut", "whoosh-cut": "whoosh cut", "fade-black": "fade to black", "whip-pan": "whip pan",
               "match-cut": "match cut", "object-wipe": "object wipe", "smash-cut": "smash cut",
               "sound-lead": "sound lead", "flash": "flash", "glitch": "glitch", "iris": "iris"}
TRANS_SYN = {"cut": "cut", "hard cut": "cut", "fade out": "fade-black", "fade": "fade-black", "j-cut": "sound-lead"}
TRANS_KEYS = ("frames", "dir", "dist", "lead", "quiet", "object", "colour", "from", "to", "part", "out", "in", "sfx")
CAM_KEYS = ("at", "frames", "dur", "dir", "follow_voice")
PCT_MOVES = {"push-in", "slow-push", "slow-zoom", "pull-out", "punch-in", "snap-zoom-out", "zoom-punch"}
GESTURE_VERBS = {
    "point": "points", "point-up": "points up", "hands-up": "throws hands up", "wave": "waves",
    "facepalm": "facepalms", "fist": "makes a fist", "shrug": "shrugs", "thumbs-up": "gives a thumbs-up",
    "phone": "talks on the phone", "texting": "texts", "namaste": "does namaste", "pray": "prays", "clap": "claps",
    "snatch": "snatches", "chin": "strokes the chin", "akimbo": "stands akimbo", "salute": "salutes",
    "cower": "cowers", "belly": "holds the belly", "arms-crossed": "crosses arms", "scratch-head": "scratches head",
    "hand-on-neck": "rubs the neck", "open-arms": "opens arms", "hold": "holds out both hands",
    "hands-low": "drops hands low", "hold-rail": "holds the rail", "none": "drops the gesture"}
GESTURE_SYN = {"shrinks": "cower", "cringes": "cower", "flinches": "cower", "laughs holding belly": "belly",
               "pointing": "point", "waving": "wave", "clapping": "clap", "folds arms": "arms-crossed",
               "crosses his arms": "arms-crossed", "crosses her arms": "arms-crossed", "scratches his head":
               "scratch-head", "scratches her head": "scratch-head", "hands up": "hands-up", "throws up hands":
               "hands-up", "raises hands": "hands-up", "thumbs up": "thumbs-up", "face palms": "facepalm"}
CHAIR_WORDS = {"plastic": "on a plastic chair", "wooden": "on a wooden chair", "stool": "on a stool"}
WALK_KEYS = ("from", "to", "dir", "start", "end", "pace", "facing", "phase", "lead", "steps", "at")
BEAT_SET = None     # filled lazily from engine.schema.BEATS


# ------------------------------------------------------------------ small helpers
def _norm(s) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(s).lower())


def fmtv(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v or v in (float("inf"), float("-inf")):
            return repr(v)
        return repr(v) if v != int(v) or abs(v) >= 1e15 else f"{v:.1f}"
    return str(v)


def parsev(s: str):
    s = s.strip()
    if s in ("true", "false"):
        return s == "true"
    if NUM_RE.match(s):
        return float(s) if any(ch in s for ch in ".e") else int(s)
    return s


def _flow(d) -> str:
    return yaml.safe_dump(d, default_flow_style=True, allow_unicode=True, width=10 ** 9, sort_keys=False).strip()


def _q(s: str) -> str:
    return json.dumps(s, ensure_ascii=False)


def _scalar_ok(v) -> bool:
    if isinstance(v, bool) or isinstance(v, int):
        return True
    if isinstance(v, float):
        return parsev(fmtv(v)) == v
    return isinstance(v, str) and v != "" and v == v.strip() and not re.search(r"[|;,\[\]{}()\"]|\s", v) \
        and parsev(v) == v


def _beats():
    global BEAT_SET
    if BEAT_SET is None:
        from .schema import BEATS
        BEAT_SET = list(BEATS)
    return BEAT_SET


# ------------------------------------------------------------------ vocabulary (characters, locations, sfx)
class Ctx:
    """Names and allowed values for one episode."""

    def __init__(self, ep: dict | None = None, root=ROOT):
        ep = ep or {}
        self.root = Path(root)
        self.v2 = str(ep.get("format", 1)) == "2" or ep.get("renderer") == "v2"
        from . import characters as chars_mod, schema
        self.names: dict[str, str] = {}
        for cid in chars_mod.list_characters(self.root):
            try:
                self.names[cid] = str(chars_mod.load_character(cid, self.root).get("name") or cid)
            except Exception:       # noqa: BLE001 - a broken character file still has an id
                self.names[cid] = cid
        for cid, cd in (ep.get("character_defs") or {}).items():
            if isinstance(cd, dict):
                self.names[str(cid)] = str(cd.get("name") or cid)
        for cid in ep.get("characters") or []:
            self.names.setdefault(str(cid), str(cid))
        self.by_name: dict[str, str] = {}
        counts: dict[str, int] = {}
        for cid, nm in self.names.items():
            counts[nm.lower()] = counts.get(nm.lower(), 0) + 1
        for cid, nm in sorted(self.names.items()):
            if counts[nm.lower()] == 1:
                self.by_name[nm.lower()] = cid
        for cid in self.names:
            self.by_name[cid.lower()] = cid
        self.moods, self.gestures = schema._vocab({"format": 2 if self.v2 else 1})
        from . import shots as shots_mod, backgrounds, presets
        self.positions = list(shots_mod.POSITIONS)
        self.cameras = list(shots_mod.CAMERAS) + ["track"]
        self.transitions = list(shots_mod.TRANSITIONS)
        try:
            from . import locations
            self.locations = locations.list_locations(self.root)
        except Exception:       # noqa: BLE001
            self.locations = []
        self.backgrounds = list(backgrounds.NAMES)
        genre = ep.get("genre", "comedy")
        try:
            self.sfx = sorted((presets.load_preset(genre, self.root).get("sfx") or {}).keys())
        except Exception:       # noqa: BLE001
            self.sfx = []
        from . import audio as audio_mod
        self.sfx_all = set(self.sfx) | set(audio_mod.SFX_TYPES) | set(schema._sfx_names(self.root))
        self.held = list(schema.HELD_ITEMS)

    # names
    def name(self, cid) -> str:
        cid = str(cid)
        nm = self.names.get(cid)
        if nm and self.by_name.get(nm.lower()) == cid and not re.search(r"[,;|()'\"]", nm):
            return nm
        return cid

    def take_name(self, text: str):
        """Longest known name / id at the start of text -> (id, rest) or (None, text)."""
        low = text.lower()
        best = None
        for key, cid in self.by_name.items():
            if low.startswith(key) and (len(low) == len(key) or not low[len(key)].isalnum()):
                if best is None or len(key) > len(best[0]):
                    best = (key, cid)
        if best is None:
            return None, text
        return best[1], text[len(best[0]):]

    def cid(self, text: str):
        cid, rest = self.take_name(text.strip())
        return cid if cid is not None and not rest.strip() else None

    # locations
    def loc_display(self, lid: str) -> str:
        return " ".join(w.capitalize() for w in re.split(r"[_\-\s]+", str(lid)) if w)

    def loc_id(self, text: str):
        n = _norm(text)
        pools = (self.locations, self.backgrounds) if self.v2 else (self.backgrounds, self.locations)
        for pool in pools:
            for lid in pool:
                if _norm(lid) == n:
                    return lid
        return None


# ------------------------------------------------------------------ header
def size_phrase(sh: dict, ctx: Ctx, keys: set) -> str:
    out = SIZE_WORDS[sh["size"]]
    f = sh.get("focus") if "focus" in keys else None
    if f is not None:
        out += " on " + focus_phrase(f, ctx)
    if "over" in keys:
        out += " over " + ctx.name(sh["over"])
    if "pov" in keys:
        p = sh["pov"]
        out += " of " + ctx.name(p["of"]) + (f" ({p['mask']})" if p.get("mask") else "")
    if "angle" in keys:
        a = sh["angle"]
        if isinstance(a, dict):
            out += f", dutch {fmtv(a['roll'])}°"
        else:
            out += ", " + ANGLE_WORDS[a]
    return out


def focus_phrase(f, ctx: Ctx) -> str:
    if isinstance(f, list):
        return " and ".join(ctx.name(x) for x in f)
    if isinstance(f, dict):
        return f"{ctx.name(f['who'])}'s {f['part']}"
    return ctx.name(f) if f in ctx.names else str(f)


def parse_focus(s: str, ctx: Ctx):
    s = s.strip()
    m = re.match(r"^(.*?)'s\s+([a-z\-]+)$", s)
    if m and ctx.cid(m.group(1)):
        return {"who": ctx.cid(m.group(1)), "part": m.group(2)}
    if " and " in s:
        parts = [ctx.cid(p) for p in s.split(" and ")]
        if all(parts):
            return parts
    return ctx.cid(s) or s


def parse_size(s: str, ctx: Ctx):
    """'TWO-SHOT on A and B, low angle' -> dict of size, focus, over, pov, angle (only the keys given)."""
    out = {}
    head, _, ang = s.partition(",")
    ang = ang.strip()
    if ang:
        m = re.match(r"^dutch\s+(-?\d+(?:\.\d+)?)\s*(?:°|deg|degrees)?$", ang, re.I)
        if m:
            out["angle"] = {"type": "dutch", "roll": parsev(m.group(1))}
        elif ang.lower() in ANGLE_SYN:
            out["angle"] = ANGLE_SYN[ang.lower()]
        else:
            return None
    m = re.match(r"^(.*?)(?:\s+of\s+(.+?)(?:\s+\(([a-z]+)\))?)?$", head.strip(), re.I)
    head, pov_who, mask = m.group(1), m.group(2), m.group(3)
    over = None
    mo = re.match(r"^(.*?)\s+over\s+(.+)$", head, re.I)
    if mo:
        head, over = mo.group(1), mo.group(2)
    foc = None
    mf = re.match(r"^(.*?)\s+on\s+(.+)$", head, re.I)
    if mf:
        head, foc = mf.group(1), mf.group(2)
    w = head.strip().lower()
    size = w if w in SIZE_WORDS else SIZE_SYN.get(w)
    if size is None:
        return None
    out = {"size": size, **({"focus": parse_focus(foc, ctx)} if foc else {}),
           **({"over": ctx.cid(over) or over.strip()} if over else {}), **out}
    if pov_who:
        out["pov"] = {"of": ctx.cid(pov_who) or pov_who.strip(), **({"mask": mask} if mask else {})}
    if "angle" in out:      # keep the angle last (the order the exporter writes)
        out["angle"] = out.pop("angle")
    return out


def header_fields(sh: dict, ctx: Ctx, residual: dict) -> list[str]:
    fields = []
    t = sh.get("time")
    if isinstance(t, str) and TIME_RE.match(t.strip()) and t == t.strip():
        fields.append(t)
        residual.pop("time", None)
    lk = "location" if (ctx.v2 and "location" in sh) else ("background" if "background" in sh else None)
    if lk and isinstance(sh[lk], str):
        disp = ctx.loc_display(sh[lk])
        if ctx.loc_id(disp) == sh[lk] or (_norm(disp) == _norm(sh[lk]) and ctx.loc_id(disp) is None
                                          and re.fullmatch(r"[a-z0-9_]+", sh[lk])):
            fields.append(disp)
            residual.pop(lk, None)
    if sh.get("size") in SIZE_WORDS:
        keys = set()
        for k in ("focus", "over", "pov", "angle"):
            if k not in sh:
                continue
            v = sh[k]
            ok = False
            if k == "focus":
                ok = _focus_ok(v, ctx)
            elif k == "over":
                ok = isinstance(v, str) and ctx.cid(ctx.name(v)) == v
            elif k == "pov":
                ok = isinstance(v, dict) and set(v) <= {"of", "mask"} and "of" in v and \
                    ctx.cid(ctx.name(v["of"])) == v["of"] and (v.get("mask") is None or
                                                               re.fullmatch(r"[a-z]+", str(v["mask"])))
            elif k == "angle":
                ok = v in ANGLE_WORDS or (isinstance(v, dict) and set(v) == {"type", "roll"} and v["type"] == "dutch"
                                          and isinstance(v["roll"], (int, float)) and not isinstance(v["roll"], bool))
            if ok:
                keys.add(k)
        ph = size_phrase(sh, ctx, keys)
        back = parse_size(ph, ctx)
        want = {"size": sh["size"], **{k: sh[k] for k in ("focus", "over", "pov", "angle") if k in keys}}
        if back != want:
            keys = set()
            ph = size_phrase(sh, ctx, keys)
        fields.append(ph)
        residual.pop("size", None)
        for k in keys:
            residual.pop(k, None)
    b = sh.get("beat")
    if b in _beats():
        fields.append(b)
        residual.pop("beat", None)
    return fields


def _focus_ok(v, ctx: Ctx) -> bool:
    if isinstance(v, list):
        return len(v) >= 2 and all(isinstance(x, str) and ctx.cid(ctx.name(x)) == x for x in v)
    if isinstance(v, dict):
        return set(v) == {"who", "part"} and ctx.cid(ctx.name(v["who"])) == v["who"] and \
            re.fullmatch(r"[a-z\-]+", str(v["part"])) is not None
    if isinstance(v, str):
        if v in ctx.names:
            return ctx.cid(ctx.name(v)) == v
        return re.fullmatch(r"[a-z][a-z0-9_\-]*", v) is not None and ctx.cid(v) is None
    return False


# ------------------------------------------------------------------ frame line (FG / MG / BG)
def derived_layers(loc_name, ctx: Ctx):
    """FG and BG descriptions read from the location file (format 2 library), or (None, None)."""
    if not loc_name:
        return None, None
    try:
        from . import locations
        loc = locations.get(loc_name)
    except Exception:       # noqa: BLE001
        loc = None
    if not loc:
        return None, None

    def nice(n):
        return str(n).replace("_", " ").replace("-", " ")
    fg = []
    for pc in (loc.get("layers", {}).get("fg") or {}).get("pieces", []) or []:
        n = nice(pc.get("base") or pc.get("name") or "")
        if n and n not in fg:
            fg.append(n)
    bg = []
    for m in loc.get("must_show") or []:
        if nice(m) not in bg:
            bg.append(nice(m))
    for lf in loc.get("life") or []:
        n = nice(lf.get("type") or "")
        if n and n not in bg:
            bg.append(n)
    return (", ".join(fg) or None), (", ".join(bg) or None)


def cast_entry_text(e: dict, ctx: Ctx):
    who = e["who"]
    t = ctx.name(who)
    if isinstance(e.get("position"), str) and e["position"] in ctx.positions:
        t += " " + e["position"]
    return t


def parse_mg(s: str, ctx: Ctx, warns: list):
    s = s.strip()
    if s.lower() in ("nobody", "no one", "empty"):
        return []
    out = []
    for part in [p.strip() for p in s.split(",") if p.strip()]:
        cid, rest = ctx.take_name(part)
        rest = rest.strip()
        if cid is None:
            warns.append(f"MG: '{part}' is not a known character (left out)")
            continue
        e = {"who": cid}
        if rest:
            pos = rest.lower().replace(" ", "-")
            if pos in ctx.positions:
                e["position"] = pos
            else:
                warns.append(f"MG: '{part}': position '{rest}' is not one of {', '.join(ctx.positions)} (ignored)")
        out.append(e)
    return out


# ------------------------------------------------------------------ action clauses
def _kv_text(d: dict, keys, ctx: Ctx, names=()) -> str | None:
    bits = []
    for k in keys:
        if k in d:
            v = d[k]
            if k in names and isinstance(v, str) and ctx.cid(ctx.name(v)) == v:
                bits.append(f"{k} {ctx.name(v)}")
                continue
            if not _scalar_ok(v):
                return None
            bits.append(f"{k} {fmtv(v)}")
    return " ".join(bits)


def _kv_parse(s: str, keys, ctx: Ctx, names=()):
    """'from off-left to 300 end 2.4s' -> {from: off-left, to: 300, end: '2.4s'} (keys in `names` take a name)."""
    out = {}
    s = s.strip()
    while s:
        k, _, rest = s.partition(" ")
        rest = rest.strip()
        if k not in keys or not rest:
            return None
        if k in names:
            cid, tail = ctx.take_name(rest)
            if cid is not None and (not tail or tail[0] == " "):
                out[k] = cid
                s = tail.strip()
                continue
        v, _, s = rest.partition(" ")
        out[k] = parsev(v)
        s = s.strip()
    return out


def action_clauses(sh: dict, ctx: Ctx, residual: dict, mg_ok: bool = True) -> list[str]:
    out = []
    cast = sh.get("cast") if isinstance(sh.get("cast"), list) and mg_ok else []
    rcast = residual.get("cast") if isinstance(residual.get("cast"), list) else None
    for j, e in enumerate(cast):
        if not isinstance(e, dict) or not isinstance(e.get("who"), str):
            continue
        re_ = rcast[j] if rcast is not None and j < len(rcast) and isinstance(rcast[j], dict) else {}
        nm = ctx.name(e["who"])
        g = e.get("gesture")
        if isinstance(g, str) and g in GESTURE_VERBS and g in ctx.gestures:
            side = e.get("gesture_side")
            if side in (None, "left"):
                out.append(f"{nm} {GESTURE_VERBS[g]}" + (" (left hand)" if side == "left" else ""))
                re_.pop("gesture", None)
                re_.pop("gesture_side", None)
        lk = e.get("look")
        if isinstance(lk, str) and lk.startswith("at:") and ctx.cid(ctx.name(lk[3:])) == lk[3:]:
            out.append(f"{nm} looks at {ctx.name(lk[3:])}")
            re_.pop("look", None)
        elif isinstance(lk, str) and lk in ("center", "camera", "left", "right", "up", "down", "up-left", "up-right",
                                            "down-left", "down-right", "auto"):
            out.append(f"{nm} looks {lk}")
            re_.pop("look", None)
        h = e.get("held")
        if isinstance(h, str) and h in ctx.held:
            out.append(f"{nm} holds {h}")
            re_.pop("held", None)
        if e.get("seated") is True:
            ch = e.get("chair")
            if ch is None or ch in CHAIR_WORDS:
                out.append(f"{nm} is seated" + (f" {CHAIR_WORDS[ch]}" if ch else ""))
                re_.pop("seated", None)
                re_.pop("chair", None)
        for k in ("enter", "exit"):
            v = e.get(k)
            if v in ("left", "right", "top", "bottom"):
                out.append(f"{nm} {'enters from' if k == 'enter' else 'exits'} {v}")
                re_.pop(k, None)
        w = e.get("walk")
        if isinstance(w, dict) and set(w) <= set(WALK_KEYS):
            kv = _kv_text(w, WALK_KEYS, ctx)
            if kv is not None:
                out.append(f"{nm} walks" + (f" {kv}" if kv else ""))
                re_.pop("walk", None)
    acts = sh.get("action")
    if isinstance(acts, list) and acts:
        txt = [action_text(a, ctx) for a in acts]
        if all(t is not None for t in txt) and [parse_action(t, ctx) for t in txt] == acts:
            out += txt
            residual.pop("action", None)
    rx = sh.get("react")
    rxl = rx if isinstance(rx, list) else ([rx] if isinstance(rx, dict) else [])
    if rxl:
        txt = [react_text(r, ctx) for r in rxl]
        back = [parse_react(t, ctx) for t in txt] if all(txt) else None
        if back is not None and (back == rxl if isinstance(rx, list) else back == [rx]) and \
                (isinstance(rx, dict) or len(rxl) > 1):
            out += txt
            residual.pop("react", None)
    return out


def action_text(a, ctx: Ctx):
    if not isinstance(a, dict):
        return None
    verbs = [k for k in ("give", "handshake", "hug", "sit", "stand") if k in a]
    if len(verbs) != 1:
        return None
    v = verbs[0]
    rest = {k: x for k, x in a.items() if k != v}
    nm = lambda c: ctx.name(c) if isinstance(c, str) and ctx.cid(ctx.name(c)) == c else None  # noqa: E731
    if v == "give":
        g = a["give"]
        if not isinstance(g, dict) or set(g) != {"from", "to", "item"} or not nm(g["from"]) or not nm(g["to"]):
            return None
        head = f"{nm(g['from'])} gives {g['item']} to {nm(g['to'])}"
    elif v in ("handshake", "hug"):
        p = a[v]
        if not isinstance(p, list) or len(p) != 2 or not all(nm(x) for x in p):
            return None
        head = f"{nm(p[0])} {'shakes hands with' if v == 'handshake' else 'hugs'} {nm(p[1])}"
    else:
        if not nm(a[v]):
            return None
        head = f"{nm(a[v])} {'sits' if v == 'sit' else 'stands'}"
    order = ("at", "dur", "since", "hesitate", "bounces", "hold", "chair", "sfx")
    if set(rest) - set(order):
        return None
    bits = []
    for k in order:
        if k in rest:
            if not _scalar_ok(rest[k]):
                return None
            bits.append(("for" if k == "dur" else k) + " " + fmtv(rest[k]))
    return head + ("" if not bits else " " + " ".join(bits))


ACTION_RE = [
    ("give", re.compile(r"^(?P<a>.+?) gives (?P<item>[a-z\-]+) to (?P<b>.+?)(?P<kv>(?: (?:at|for|since|sfx) \S+)*)$")),
    ("handshake", re.compile(r"^(?P<a>.+?) shakes hands with (?P<b>.+?)(?P<kv>(?: (?:at|for|since|hesitate|bounces|"
                             r"hold|sfx) \S+)*)$")),
    ("hug", re.compile(r"^(?P<a>.+?) hugs (?P<b>.+?)(?P<kv>(?: (?:at|for|since|sfx) \S+)*)$")),
    ("sit", re.compile(r"^(?P<a>.+?) sits(?P<kv>(?: (?:at|for|since|chair|sfx) \S+)*)$")),
    ("stand", re.compile(r"^(?P<a>.+?) stands(?P<kv>(?: (?:at|for|since|sfx) \S+)*)$")),
]


def parse_action(t: str, ctx: Ctx):
    for v, rx in ACTION_RE:
        m = rx.match(t.strip())
        if not m:
            continue
        a, b = ctx.cid(m.group("a")), ctx.cid(m.group("b")) if "b" in m.groupdict() and m.group("b") else None
        if a is None or ("b" in m.groupdict() and m.group("b") and b is None):
            continue
        if v == "give":
            out = {"give": {"from": a, "to": b, "item": m.group("item")}}
        elif v in ("handshake", "hug"):
            out = {v: [a, b]}
        else:
            out = {v: a}
        toks = m.group("kv").split()
        for k, x in zip(toks[::2], toks[1::2]):
            out["dur" if k == "for" else k] = parsev(x)
        return out
    return None


def react_text(r, ctx: Ctx):
    if not isinstance(r, dict) or not set(r) <= {"at", "mood", "who", "leader", "gap"} or "mood" not in r:
        return None
    who = r.get("who", "all")
    if who == "all":
        w = "Everyone"
    elif isinstance(who, list) and who and all(isinstance(x, str) and ctx.cid(ctx.name(x)) == x for x in who):
        w = ", ".join(ctx.name(x) for x in who)
    else:
        return None
    if "who" not in r:
        w = "All"
    out = f"{w} react {r['mood']}"
    if "at" in r:
        if not _scalar_ok(r["at"]):
            return None
        out += f" at {fmtv(r['at'])}"
    if "leader" in r:
        if not (isinstance(r["leader"], str) and ctx.cid(ctx.name(r["leader"])) == r["leader"]):
            return None
        out += f" led by {ctx.name(r['leader'])}"
    if "gap" in r:
        g = r["gap"]
        if isinstance(g, list) and len(g) == 2 and all(isinstance(x, int) for x in g):
            out += f" gap {g[0]}-{g[1]}"
        elif isinstance(g, int) and not isinstance(g, bool):
            out += f" gap {g}"
        else:
            return None
    return out


REACT_RE = re.compile(r"^(?P<who>.+?) reacts? (?P<mood>[a-z\-]+)(?: at (?P<at>\S+))?(?: led by (?P<leader>.+?))?"
                      r"(?: gap (?P<gap>\d+(?:-\d+)?))?$")


def parse_react(t: str, ctx: Ctx):
    m = REACT_RE.match(t.strip())
    if not m:
        return None
    w = m.group("who").strip()
    out = {}
    if w == "Everyone":
        out["who"] = "all"
    elif w != "All":
        ids = [ctx.cid(x) for x in w.split(",")]
        if not all(ids):
            return None
        out["who"] = ids
    out["mood"] = m.group("mood")
    if m.group("at"):
        out["at"] = parsev(m.group("at"))
    if m.group("leader"):
        ld = ctx.cid(m.group("leader"))
        if not ld:
            return None
        out["leader"] = ld
    if m.group("gap"):
        g = m.group("gap")
        out["gap"] = [int(x) for x in g.split("-")] if "-" in g else int(g)
    order = ("at", "mood", "who", "leader", "gap")
    return {k: out[k] for k in order if k in out}


def parse_cast_clause(t: str, ctx: Ctx):
    """A per-character Action clause -> (cid, {cast keys}) or None."""
    cid, rest = ctx.take_name(t.strip())
    if cid is None:
        return None
    rest = rest.strip()
    low = rest.lower()
    side = None
    if low.endswith("(left hand)"):
        side, low = "left", low[:-len("(left hand)")].strip()
    for g, verb in GESTURE_VERBS.items():
        if low == verb and g in ctx.gestures:
            return cid, {"gesture": g, **({"gesture_side": side} if side else {})}
    if low.startswith("gestures ") and low[9:].strip() in ctx.gestures:
        return cid, {"gesture": low[9:].strip(), **({"gesture_side": side} if side else {})}
    if low in GESTURE_SYN and GESTURE_SYN[low] in ctx.gestures:
        return cid, {"gesture": GESTURE_SYN[low], **({"gesture_side": side} if side else {})}
    if low.startswith("looks at "):
        tgt = ctx.cid(rest[9:])
        if tgt:
            return cid, {"look": f"at:{tgt}"}
    if low.startswith("looks "):
        d = low[6:].strip()
        if d in ("center", "camera", "left", "right", "up", "down", "up-left", "up-right", "down-left", "down-right",
                 "auto"):
            return cid, {"look": d}
    m = re.match(r"^holds (?:the |a |an )?([a-z\-]+)$", low)
    if m and m.group(1) in ctx.held:
        return cid, {"held": m.group(1)}
    if low.startswith("is seated"):
        tail = low[9:].strip()
        if not tail:
            return cid, {"seated": True}
        for ch, words in CHAIR_WORDS.items():
            if tail == words:
                return cid, {"seated": True, "chair": ch}
    m = re.match(r"^(enters from|exits) (left|right|top|bottom)$", low)
    if m:
        return cid, {"enter" if m.group(1) == "enters from" else "exit": m.group(2)}
    if low == "walks" or low.startswith("walks "):
        kv = _kv_parse(rest[5:].strip(), WALK_KEYS, ctx) if low != "walks" else {}
        if kv is not None:
            return cid, {"walk": kv}
    return None


# ------------------------------------------------------------------ acting
def mood_text(m, ctx: Ctx):
    if isinstance(m, str) and m in ctx.moods:
        return m
    if isinstance(m, list) and m and all(isinstance(k, dict) and set(k) == {"t", "mood"} and k["mood"] in ctx.moods
                                         and _scalar_ok(k["t"]) for k in m):
        bits = []
        for j, k in enumerate(m):
            s = k["mood"] if j == 0 else f"then {k['mood']}"
            if not (j == 0 and k["t"] == 0 and isinstance(k["t"], int)):
                s += f" at {fmtv(k['t'])}"
            bits.append(s)
        return " ".join(bits)
    return None


def parse_mood(s: str, ctx: Ctx):
    parts = [p.strip() for p in re.split(r"\bthen\b", s.strip()) if p.strip()]
    if len(parts) == 1 and " at " not in parts[0]:
        m = parts[0].lower()
        return m if m in ctx.moods else None
    out = []
    for j, p in enumerate(parts):
        mm = re.match(r"^([a-z\-]+)(?: at (\S+))?$", p.lower())
        if not mm or mm.group(1) not in ctx.moods:
            return None
        if mm.group(2) is None and j > 0:
            return None
        out.append({"t": parsev(mm.group(2)) if mm.group(2) else 0, "mood": mm.group(1)})
    return out


# ------------------------------------------------------------------ camera and cut
def camera_text(c, ctx: Ctx):
    if isinstance(c, str):
        return c.replace("-", " ") if c in ctx.cameras else None
    if not isinstance(c, dict) or not isinstance(c.get("move"), str) or c["move"] not in ctx.cameras:
        return None
    mv = c["move"]
    out = mv.replace("-", " ")
    rest = {k: v for k, v in c.items() if k != "move"}
    if not rest:
        return None             # {move: x} alone reads back as the plain name: keep it in Extra
    if "amount" in rest:
        a = rest.pop("amount")
        if mv in PCT_MOVES and isinstance(a, (int, float)) and not isinstance(a, bool):
            p = round(a * 100, 6)
            pt = fmtv(int(p)) if p == int(p) else fmtv(p)
            out += f" {pt}%"
        elif _scalar_ok(a):
            out += f" amount {fmtv(a)}"
        else:
            return None
    if "who" in rest:
        w = rest.pop("who")
        if not (isinstance(w, str) and ctx.cid(ctx.name(w)) == w):
            return None
        out += f" on {ctx.name(w)}"
    if set(rest) - set(CAM_KEYS):
        return None
    kv = _kv_text(rest, CAM_KEYS, ctx)
    if kv is None:
        return None
    return out + (f" {kv}" if kv else "")


def parse_camera(s: str, ctx: Ctx):
    s = s.strip()
    words = s.split()
    for n in range(min(4, len(words)), 0, -1):
        mv = "-".join(words[:n]).lower()
        if mv not in ctx.cameras:
            continue
        rest = words[n:]
        if not rest:
            return mv
        out = {"move": mv}
        if rest and re.fullmatch(r"-?\d+(?:\.\d+)?%", rest[0]):
            v = float(rest[0][:-1]) / 100
            out["amount"] = round(v, 10)
            rest = rest[1:]
        if len(rest) >= 2 and rest[0] == "amount":
            out["amount"] = parsev(rest[1])
            rest = rest[2:]
        if len(rest) >= 2 and rest[0] == "on":
            cid, tail = ctx.take_name(" ".join(rest[1:]))
            if cid is None:
                return None
            out["who"] = cid
            rest = tail.split()
        kv = _kv_parse(" ".join(rest), CAM_KEYS, ctx)
        if kv is None:
            return None
        out.update(kv)
        return out
    return None


def transition_text(tr, ctx: Ctx):
    if isinstance(tr, str):
        return TRANS_WORDS.get(tr)
    if not isinstance(tr, dict) or tr.get("type") not in TRANS_WORDS:
        return None
    rest = {k: v for k, v in tr.items() if k != "type"}
    if not rest or set(rest) - set(TRANS_KEYS):
        return None
    kv = _kv_text(rest, TRANS_KEYS, ctx, names=("from", "to"))
    if kv is None:
        return None
    return TRANS_WORDS[tr["type"]] + " " + kv


def parse_transition(s: str, ctx: Ctx):
    s = s.strip()
    low = s.lower()
    for typ, words in sorted(TRANS_WORDS.items(), key=lambda kv: -len(kv[1])):
        if low == words or low.startswith(words + " "):
            rest = s[len(words):].strip()
            if not rest:
                return typ
            kv = _kv_parse(rest, TRANS_KEYS, ctx, names=("from", "to"))
            return {"type": typ, **kv} if kv else None
    if low in TRANS_SYN:
        return TRANS_SYN[low]
    t = low.replace(" ", "-")
    if t in ctx.transitions:
        return t
    return None


# ------------------------------------------------------------------ audio
def audio_text(sh: dict, ctx: Ctx, residual: dict) -> str | None:
    bits = []
    spk = sh.get("speaker")
    if spk is None:
        if sh.get("dialogue") not in (None, ""):
            return None
        bits.append("silence")
        residual.pop("speaker", None)
        residual.pop("dialogue", None)
    elif isinstance(spk, str) and ctx.cid(ctx.name(spk)) == spk and isinstance(sh.get("dialogue"), str):
        s = f"{ctx.name(spk)}: {_q(sh['dialogue'])}"
        residual.pop("speaker", None)
        residual.pop("dialogue", None)
        st = sh.get("style")
        if st in ("normal", "whisper", "loud"):
            s += f" [{st}]"
            residual.pop("style", None)
        d = sh.get("direction")
        if isinstance(d, str) and d and d == d.strip() and not re.search(r"[()\[\]]|\s\+\s|\n", d):
            s += f" ({d})"
            residual.pop("direction", None)
        bits.append(s)
    else:
        return None
    sfx = sh.get("sfx")
    if isinstance(sfx, list) and sfx:
        txt = []
        for x in sfx:
            if isinstance(x, dict) and set(x) <= {"name", "at"} and isinstance(x.get("name"), str) and \
                    re.fullmatch(r"[a-z0-9][a-z0-9_\-]*", x["name"]) and \
                    (x.get("at") is None or (isinstance(x["at"], (int, float)) and not isinstance(x["at"], bool)
                                             and parsev(fmtv(x["at"])) == x["at"])):
                txt.append(x["name"] + (f" at {fmtv(x['at'])}s" if "at" in x else ""))
            else:
                txt = None
                break
        if txt:
            bits += txt
            residual.pop("sfx", None)
    return " + ".join(bits)


AUDIO_LINE_RE = re.compile(r'^(?:(?P<who>[^"]+?):\s*)?(?P<q>"(?:[^"\\]|\\.)*")\s*(?:\[(?P<style>[a-z]+)\])?\s*'
                           r'(?:\((?P<dir>[^()]*)\))?\s*$')


def parse_audio(s: str, ctx: Ctx, warns: list, cast_ids: list):
    parts = [p.strip() for p in re.split(r"\s\+\s", s.strip())]
    out = {}
    first = parts[0]
    if first.lower() in ("silence", "silent", "no line", "-"):
        out["speaker"] = None
    else:
        m = AUDIO_LINE_RE.match(first)
        if not m:
            return None
        who = m.group("who")
        spk = ctx.cid(who) if who else None
        if who and spk is None:
            warns.append(f"Audio: speaker '{who}' is not a known character")
            return None
        if spk is None:
            spk = cast_ids[0] if cast_ids else None
            warns.append("Audio: a line without a speaker name: given to "
                         + (spk or "nobody") + " (write 'Name: \"line\"')")
        out["speaker"] = spk
        out["dialogue"] = json.loads(m.group("q"))
        if m.group("style"):
            out["style"] = m.group("style")
        if m.group("dir") is not None:
            out["direction"] = m.group("dir")
    sfx = []
    for p in parts[1:]:
        mm = re.match(r"^([a-z0-9][a-z0-9_\-]*)(?: at (-?\d+(?:\.\d+)?)s?)?$", p)
        if mm and mm.group(1) in ctx.sfx_all:
            sfx.append({"name": mm.group(1), **({"at": parsev(mm.group(2))} if mm.group(2) else {})})
        else:
            warns.append(f"Audio: sound '{p}' is not a sound of this genre ({', '.join(ctx.sfx)}): not added")
    if sfx:
        out["sfx"] = sfx
    return out


# ------------------------------------------------------------------ export
def _load(ep):
    if isinstance(ep, (str, Path)):
        return yaml.safe_load(Path(ep).read_text(encoding="utf-8")) or {}
    return copy.deepcopy(ep)


def _canon_cast(sh):
    c = sh.get("cast")
    if isinstance(c, list):
        sh["cast"] = [{"who": e} if isinstance(e, str) else e for e in c]
    elif isinstance(c, (str, dict)):
        sh["cast"] = [{"who": c} if isinstance(c, str) else c]


def reel_lines(ep: dict, ctx: Ctx, residual: dict) -> list[str]:
    f = []
    eid = ep.get("id")
    if isinstance(eid, str) and _scalar_ok(eid):
        f.append(eid)
        residual.pop("id", None)
    else:
        f.append("-")
    t = ep.get("title")
    if isinstance(t, str):
        f.append(_q(t))
        residual.pop("title", None)
    for k in ("genre", "language"):
        if isinstance(ep.get(k), str) and _scalar_ok(ep[k]):
            f.append(ep[k])
            residual.pop(k, None)
    fm = ep.get("format")
    if isinstance(fm, int) and not isinstance(fm, bool):
        f.append(f"format {fm}")
        residual.pop("format", None)
    lines = ["REEL " + " | ".join(f)]
    ch = ep.get("characters")
    if isinstance(ch, list) and ch and all(isinstance(c, str) and ctx.cid(ctx.name(c)) == c for c in ch):
        lines.append("Cast: " + ", ".join(ctx.name(c) for c in ch))
        residual.pop("characters", None)
    return lines


def shot_block(shots: list, i: int, ep: dict, ctx: Ctx) -> dict:
    """-> {"header": str, "frame": str|None, ..., "extra": str|None} canonical lines for shot i."""
    sh = shots[i]
    res = copy.deepcopy(sh)
    res.pop("shotlist", None)
    res["_mg"] = False
    nn = f"{i + 1:02d}"
    spk = sh.get("speaker")
    default_id = f"{nn}_{spk}" if isinstance(spk, str) and spk else f"s{nn}"
    head = f"SHOT {nn}"
    sid = str(sh.get("id", ""))
    if sh.get("id") is not None and sid != default_id and re.fullmatch(r"[A-Za-z0-9_\-]+", sid) and \
            sh["id"] == sid:
        head += f" {sid}"
    if sh.get("id") is not None and (sid == default_id or head.endswith(f" {sid}")):
        res.pop("id", None)
    fields = header_fields(sh, ctx, res)
    out = {"header": head + ("" if not fields else " | " + " | ".join(fields))}
    # frame
    cast = sh.get("cast") if isinstance(sh.get("cast"), list) else None
    lk = sh.get("location") if ctx.v2 and "location" in sh else sh.get("background")
    fg, bg = derived_layers(lk, ctx) if isinstance(lk, str) else (None, None)
    parts = []
    if fg:
        parts.append(f"FG {fg}")
    mg_ok = cast is not None and all(isinstance(e, dict) and isinstance(e.get("who"), str) and
                                     ctx.cid(ctx.name(e["who"])) == e["who"] for e in cast) and \
        len({e["who"] for e in cast}) == len(cast)
    if mg_ok:
        parts.append("MG " + (", ".join(cast_entry_text(e, ctx) for e in cast) if cast else "nobody"))
        rc = []
        for e in cast:
            r = dict(e)
            if isinstance(e.get("position"), str) and e["position"] in ctx.positions:
                r.pop("position")
            rc.append(r)
        res["cast"] = rc
        res["_mg"] = True
    if bg:
        parts.append(f"BG {bg}")
    out["frame"] = "Frame: " + " | ".join(parts) if parts else None
    # action + acting (cast keys)
    acts = action_clauses(sh, ctx, res, mg_ok)
    acting = []
    if mg_ok:
        for j, e in enumerate(sh.get("cast") or []):
            if isinstance(e, dict) and "mood" in e and isinstance(e.get("who"), str):
                mt = mood_text(e["mood"], ctx)
                if mt is not None and parse_mood(mt, ctx) == e["mood"]:
                    acting.append(f"{ctx.name(e['who'])} {mt}")
                    res["cast"][j].pop("mood", None)
    out["action"] = "Action: " + "; ".join(acts) if acts else None
    out["acting"] = "Acting: " + "; ".join(acting) if acting else None
    # camera + cut
    cam = None
    if "camera" in sh:
        ct = camera_text(sh["camera"], ctx)
        if ct is not None and parse_camera(ct, ctx) == sh["camera"]:
            cam = ct
            res.pop("camera", None)
    cut = []
    nxt = shots[i + 1] if i + 1 < len(shots) else None
    trv = nxt.get("transition") if nxt is not None else ep.get("end")
    has_tr = (nxt is not None and "transition" in nxt) or (nxt is None and "end" in ep)
    if has_tr:
        tt = transition_text(trv, ctx)
        if tt is not None and parse_transition(tt, ctx) == trv:
            cut.append(tt)
    reason = sh.get("cut")
    if isinstance(reason, str) and reason and reason == reason.strip() and "|" not in reason and \
            "\n" not in reason and (cut or parse_transition(reason.split(",")[0], ctx) is None):
        cut.append(reason)
        res.pop("cut", None)
    line = "Camera: " + (cam or "-")
    if cut:
        line += " | Cut: " + ", ".join(cut)
    out["camera"] = line if (cam or cut) else None
    out["_cut_tr"] = bool(cut) and has_tr and cut[0] == transition_text(trv, ctx)
    # audio
    at = audio_text(sh, ctx, res)
    out["audio"] = "Audio: " + at if at is not None else None
    # incoming transition of this shot is written on the previous shot's Cut (or kept in Extra for shot 1)
    out["_res"] = res
    return out


EXTRA_ORDER = ["id", "speaker", "dialogue", "direction", "style", "type", "background", "location", "bg", "cast",
               "camera", "transition", "min_seconds", "lead_in", "tail"]


def _sorted_keys(d: dict) -> dict:
    """Extra keys in one fixed order (YAML -> text gives the same line whatever order the file had)."""
    rank = {k: j for j, k in enumerate(EXTRA_ORDER)}
    return {k: d[k] for k in sorted(d, key=lambda k: (rank.get(k, len(rank)), str(k)))}


def _finish_residual(res: dict) -> dict:
    """Cast keys the lines did not write go to Extra as {who: {keys}} (MG written) or the whole list (_list)."""
    mg = res.pop("_mg", False)
    c = res.get("cast")
    if "cast" in res and not mg:
        res["cast"] = {"_list": c}
    elif isinstance(c, list):
        rank = {k: j for j, k in enumerate(CAST_ORDER)}
        left = {e["who"]: {k: e[k] for k in sorted(e, key=lambda k: (rank.get(k, len(rank)), str(k))) if k != "who"}
                for e in c if set(e) - {"who"}}
        if left:
            res["cast"] = left
        else:
            res.pop("cast")
    return res


def canonical(ep) -> dict:
    """-> {"reel": [lines], "reel_extra": str|None, "shots": [block dict]} with no memory applied."""
    ep = _load(ep)
    ctx = Ctx(ep)
    shots = ep.get("shots") if isinstance(ep.get("shots"), list) else []
    for sh in shots:
        if isinstance(sh, dict):
            _canon_cast(sh)
    eres = {k: v for k, v in ep.items() if k not in ("shots", "shotlist")}
    reel = reel_lines(ep, ctx, eres)
    blocks = []
    for i, sh in enumerate(shots):
        if not isinstance(sh, dict):
            blocks.append({"header": f"SHOT {i + 1:02d}", "extra": "Extra: " + _flow({"_raw": sh})})
            continue
        b = shot_block(shots, i, ep, ctx)
        blocks.append(b)
    for i, b in enumerate(blocks):
        if "_res" not in b:
            continue
        res = b.pop("_res")
        if i > 0 and blocks[i - 1].get("_cut_tr"):
            res.pop("transition", None)
        res = _finish_residual(res)
        b["extra"] = "Extra: " + _flow(_sorted_keys(res)) if res else None
    if blocks and blocks[-1].get("_cut_tr"):
        eres.pop("end", None)
    for b in blocks:
        b.pop("_cut_tr", None)
    return {"reel": reel, "reel_extra": ("Extra: " + _flow(_sorted_keys(eres))) if eres else None, "shots": blocks,
            "memory": [sh.get("shotlist") if isinstance(sh, dict) else None for sh in shots],
            "reel_memory": ep.get("shotlist")}


ORDER = ("header", "frame", "action", "acting", "camera", "audio", "extra")


def _apply_memory(lines: dict, mem) -> list[str]:
    out = []
    mem = mem if isinstance(mem, dict) else {}
    for k in ORDER:
        cur = lines.get(k)
        m = mem.get(k)
        if isinstance(m, list) and len(m) == 2 and m[0] == cur:
            cur = m[1]
        if cur is not None:
            out.append(cur)
    for k, m in mem.items():     # lines with labels the importer does not know (kept as written)
        if k.startswith("+") and isinstance(m, list) and len(m) == 2 and isinstance(m[1], str):
            out.append(m[1])
    return out


def to_text(ep, memory: bool = True) -> str:
    c = canonical(ep)
    head = {"header": c["reel"][0], "frame": c["reel"][1] if len(c["reel"]) > 1 else None,
            "extra": c["reel_extra"]}
    if memory:
        rl = _apply_memory({"header": head["header"], "action": head["frame"], "extra": head["extra"]},
                           c["reel_memory"])
    else:
        rl = [x for x in (head["header"], head["frame"], head["extra"]) if x is not None]
    blocks = ["\n".join(rl)]
    for b, mem in zip(c["shots"], c["memory"]):
        blocks.append("\n".join(_apply_memory(b, mem if memory else None)))
    return "\n\n".join(blocks) + "\n"


# ------------------------------------------------------------------ import
def _split_blocks(text: str):
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("﻿", "")
    reel, shots, cur = [], [], None
    for raw in text.split("\n"):
        ln = raw.rstrip()
        s = ln.strip()
        if not s or s.startswith("#") or s.startswith("```"):
            continue
        if SHOT_RE.match(s):
            cur = [s]
            shots.append(cur)
        elif cur is None:
            reel.append(s)
        else:
            cur.append(s)
    return reel, shots


def _label(line: str):
    m = LABEL_RE.match(line)
    if not m:
        return None, line
    return m.group(1).strip().lower(), m.group(2)


def parse_extra(s: str, warns: list, where: str):
    try:
        v = yaml.safe_load(s)
    except yaml.YAMLError as e:
        warns.append(f"{where}: Extra is not valid YAML ({str(e).splitlines()[0]}): ignored")
        return {}
    if not isinstance(v, dict):
        warns.append(f"{where}: Extra must be a mapping: ignored")
        return {}
    return v


def _merge_extra(sh: dict, ex: dict):
    ex = dict(ex)
    c = ex.pop("cast", None)
    if isinstance(c, dict) and "_list" in c:
        sh["cast"] = c["_list"]
        sh["_rawcast"] = True
    elif isinstance(c, dict):
        cast = sh.setdefault("cast", [])
        for who, keys in c.items():
            hit = next((e for e in cast if e.get("who") == who), None)
            if hit is None:
                hit = {"who": who}
                cast.append(hit)
            if isinstance(keys, dict):
                hit.update(keys)
    for k, v in ex.items():
        sh[k] = v


def _order_shot(sh: dict, order: list) -> dict:
    out = {}
    for k in order:
        if k in sh:
            out[k] = sh[k]
    for k, v in sh.items():
        if k not in out:
            out[k] = v
    return out


SHOT_ORDER = ["id", "speaker", "dialogue", "direction", "style", "time", "beat", "location", "background", "size",
              "focus", "over", "pov", "angle", "cast", "action", "react", "camera", "transition", "cut", "sfx"]
CAST_ORDER = ["who", "position", "mood", "gesture", "gesture_side", "look", "held", "seated", "chair", "enter",
              "exit", "walk"]


def _parse_reel(lines: list, ctx_ep: dict, warns: list):
    ep = {}
    extra = {}
    for ln in lines:
        m = REEL_RE.match(ln)
        if m:
            fields = [f.strip() for f in m.group(1).split("|")]
            if fields and fields[0] != "-":
                ep["id"] = fields[0]
            for f in fields[1:]:
                if f.startswith('"'):
                    try:
                        ep["title"] = json.loads(f)
                    except ValueError:
                        ep["title"] = f.strip('"')
                elif re.fullmatch(r"format\s+\d+", f):
                    ep["format"] = int(f.split()[1])
                elif f in ("hindi", "hinglish", "english"):
                    ep["language"] = f
                elif f:
                    ep["genre"] = f
            continue
        lab, val = _label(ln)
        if lab == "cast":
            ep["characters"] = [x.strip() for x in val.split(",") if x.strip()]   # resolved after the ctx exists
        elif lab == "extra":
            extra = parse_extra(val, warns, "REEL")
    return ep, extra


def from_text(text: str, base: dict | None = None, root=ROOT):
    """-> (episode dict, warnings). base: an existing episode whose keys the text does not set are kept (the API
    import into an existing reel)."""
    warns: list[str] = []
    reel_lines_, shot_blocks = _split_blocks(text)
    ep, eextra = _parse_reel(reel_lines_, {}, warns)
    ep.update(eextra)
    probe = dict(base or {}, **{k: v for k, v in ep.items() if k != "characters"})
    probe.pop("characters", None)
    ctx = Ctx(probe, root)
    if "characters" in ep:
        ids = []
        for x in ep["characters"]:
            cid = ctx.cid(x)
            if cid is None:
                warns.append(f"Cast: '{x}' is not a known character (kept as an id)")
                cid = re.sub(r"[^a-z0-9_]+", "_", x.lower()).strip("_")
            ids.append(cid)
        ep["characters"] = ids
    shots = []
    pending_tr = {}
    end_tr = None
    for k, block in enumerate(shot_blocks):
        m = SHOT_RE.match(block[0])
        nn, given_id, rest = m.group(1), m.group(2), m.group(3) or ""
        sh: dict = {}
        hdr = {}
        loc_key = "location" if ctx.v2 else "background"
        for f in [x.strip() for x in rest.split("|") if x.strip()]:
            if TIME_RE.match(f):
                hdr["time"] = f
                continue
            sz = parse_size(f, ctx)
            if sz is not None:
                hdr.update(sz)
                continue
            if f.lower() in _beats():
                hdr["beat"] = f.lower()
                continue
            lid = ctx.loc_id(f)
            if lid is None:
                lid = re.sub(r"[^a-z0-9]+", "_", f.lower()).strip("_")
                warns.append(f"SHOT {nn}: location '{f}' is not in the library (written as '{lid}'; the engine "
                             f"draws the genre's default place until locations/{lid}.yaml exists)")
            hdr[loc_key] = lid
        cast = None
        clauses_cast: dict[str, dict] = {}
        actions, reacts = [], []
        moods = {}
        cam = None
        cut_reason = None
        audio = {}
        extra = {}
        for ln in block[1:]:
            lab, val = _label(ln)
            if lab == "frame":
                for part in [p.strip() for p in val.split("|")]:
                    if part[:3].upper() == "MG " or part.upper() == "MG":
                        cast = parse_mg(part[3:], ctx, warns)
            elif lab == "action":
                for cl in [c.strip() for c in val.split(";") if c.strip()]:
                    a = parse_action(cl, ctx)
                    if a is not None:
                        actions.append(a)
                        continue
                    r = parse_react(cl, ctx)
                    if r is not None:
                        reacts.append(r)
                        continue
                    pc = parse_cast_clause(cl, ctx)
                    if pc is not None:
                        clauses_cast.setdefault(pc[0], {}).update(pc[1])
                        continue
                    warns.append(f"SHOT {nn}: action '{cl}' is kept as text only (not a known verb)")
            elif lab == "acting":
                for cl in [c.strip() for c in val.split(";") if c.strip()]:
                    cid, tail = ctx.take_name(cl)
                    tail = tail.strip()
                    mood = parse_mood(tail.split(",")[0], ctx) if cid else None
                    if mood is None:
                        mt = tail.split(",")[0].strip().lower()
                        warns.append(f"SHOT {nn}: acting '{cl}' kept as text only" +
                                     (f" ('{mt}' is not a mood: {', '.join(ctx.moods)})" if cid else ""))
                        continue
                    moods[cid] = mood
            elif lab == "camera":
                cparts = [p.strip() for p in val.split("|")]
                for p in cparts:
                    if p.lower().startswith("cut:"):
                        cv = p[4:].strip()
                        first, _, more = cv.partition(",")
                        tr = parse_transition(first, ctx)
                        if tr is not None:
                            if k + 1 < len(shot_blocks):
                                pending_tr[k + 1] = tr
                            else:
                                end_tr = tr
                            cut_reason = more.strip() or None
                        else:
                            cut_reason = cv or None
                    elif p and p != "-":
                        c = parse_camera(p, ctx)
                        if c is None:
                            warns.append(f"SHOT {nn}: camera '{p}' is not a move ({', '.join(ctx.cameras)}): kept "
                                         f"as text only")
                        else:
                            cam = c
            elif lab == "audio":
                ids = [e["who"] for e in cast] if cast else []
                aw: list[str] = []
                a = parse_audio(val, ctx, aw, ids)
                warns += [f"SHOT {nn}: {x}" for x in aw]
                if a is None:
                    warns.append(f"SHOT {nn}: audio '{val}' is kept as text only (write 'Name: \"line\" + sfx')")
                else:
                    audio = a
            elif lab == "extra":
                extra = parse_extra(val, warns, f"SHOT {nn}")
        spk = audio.get("speaker") if "speaker" in audio else None
        sid = given_id or (f"{nn}_{spk}" if spk else f"s{nn}")
        sh["id"] = sid
        if "speaker" in audio:
            sh["speaker"] = audio["speaker"]
        for kk in ("dialogue", "direction", "style"):
            if kk in audio:
                sh[kk] = audio[kk]
        sh.update(hdr)
        if cast is not None or clauses_cast or moods:
            cl = cast if cast is not None else []
            for who in list(clauses_cast) + list(moods):
                if not any(e["who"] == who for e in cl):
                    cl.append({"who": who})
            for e in cl:
                if e["who"] in moods:
                    e["mood"] = moods[e["who"]]
                e.update(clauses_cast.get(e["who"], {}))
            sh["cast"] = cl
        if actions:
            sh["action"] = actions
        if reacts:
            sh["react"] = reacts if len(reacts) > 1 else reacts[0]
        if cam is not None:
            sh["camera"] = cam
        if cut_reason:
            sh["cut"] = cut_reason
        if "sfx" in audio:
            sh["sfx"] = audio["sfx"]
        _merge_extra(sh, extra)
        shots.append(sh)
    for k, tr in pending_tr.items():
        shots[k]["transition"] = tr
    if end_tr is not None:
        ep["end"] = end_tr
    for sh in shots:
        if isinstance(sh.get("cast"), list) and not sh.pop("_rawcast", False):
            sh["cast"] = [_order_shot(e, CAST_ORDER) if isinstance(e, dict) else e for e in sh["cast"]]
        sh.pop("_rawcast", None)
    shots = [_order_shot(s, SHOT_ORDER) for s in shots]
    out = {}
    if base:
        out.update({k: v for k, v in base.items() if k not in ("shots", "shotlist")})
    out.update(ep)
    if "characters" not in out:
        seen = []
        for s in shots:
            for e in s.get("cast") or []:
                if isinstance(e, dict) and e.get("who") and e["who"] not in seen:
                    seen.append(e["who"])
            if s.get("speaker") and s["speaker"] not in seen:
                seen.append(s["speaker"])
        out["characters"] = seen
    out["shots"] = shots
    _remember(out, text)
    return out, warns


def _remember(ep: dict, text: str):
    """Store each original line that the exporter would write differently (the text memory)."""
    reel_lines_, shot_blocks = _split_blocks(text)
    c = canonical(ep)
    head = {"header": c["reel"][0], "action": c["reel"][1] if len(c["reel"]) > 1 else None,
            "extra": c["reel_extra"]}
    got = {"header": None, "action": None, "extra": None}
    for ln in reel_lines_:
        lab, _ = _label(ln)
        if REEL_RE.match(ln):
            got["header"] = ln
        elif lab == "cast":
            got["action"] = ln
        elif lab == "extra":
            got["extra"] = ln
    mem = {k: [head[k], got[k]] for k in got if head[k] != got[k]}
    if mem:
        ep["shotlist"] = mem
    else:
        ep.pop("shotlist", None)
    for sh, blk, lines in zip(ep["shots"], c["shots"], shot_blocks):
        got = {k: None for k in ORDER}
        unknown = []
        got["header"] = lines[0]
        for ln in lines[1:]:
            lab, _ = _label(ln)
            if lab in got and lab != "header" and got[lab] is None:
                got[lab] = ln
            else:
                unknown.append(ln)
        mem = {k: [blk.get(k), got[k]] for k in ORDER if blk.get(k) != got[k]}
        for j, ln in enumerate(unknown):
            mem[f"+{j + 1}"] = [None, ln]
        if mem:
            sh["shotlist"] = mem
        else:
            sh.pop("shotlist", None)


# ------------------------------------------------------------------ comparison helper (tests, the API report)
def semantic(ep: dict) -> dict:
    """Episode data in the form the round trip keeps: cast strings as {who}, `location` == `background` (format 2),
    no memory, `speaker: null` == no speaker."""
    ep = copy.deepcopy(ep)
    ep.pop("shotlist", None)
    v2 = str(ep.get("format", 1)) == "2" or ep.get("renderer") == "v2"
    for sh in ep.get("shots") or []:
        if not isinstance(sh, dict):
            continue
        sh.pop("shotlist", None)
        _canon_cast(sh)
        if v2 and "background" in sh and "location" not in sh and isinstance(sh["background"], str):
            sh["location"] = sh.pop("background")
        if "speaker" in sh and sh["speaker"] is None:
            sh.pop("speaker")
    return ep
