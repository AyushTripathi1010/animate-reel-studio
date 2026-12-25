"""Shot composition: layouts per shot type, cast resolution, camera moves, effects, transitions,
lighting and captions. Pure drawing; timing/audio lives in render.py.
"""
import math
import random

import cairo
import numpy as np

from . import textlog
from . import W, H
from .anim import val, tsec, step, active
from .draw import rgb, rgba, parse_color, INK
from . import backgrounds, props as props_mod, figures
from . import telemetry as tel_mod

SHOT_TYPES = ["close-up", "two-shot", "phone-screen", "reaction", "doorway", "face-off", "group", "wide"]
# S13/S14: the format-2-only names (engine/camera.py V2_CAMERAS, engine/transitions.py V2_TRANSITIONS) come last
CAMERAS = ["static", "push-in", "pull-out", "pan-left", "pan-right", "shake", "zoom-punch", "slow-zoom",
           "slow-push", "punch-in", "snap-zoom-out", "pan", "whip-pan"]
TRANSITIONS = ["cut", "whoosh-cut", "flash", "fade-black", "glitch", "iris",
               "whip-pan", "match-cut", "object-wipe", "smash-cut", "sound-lead"]
VISUAL_EFFECTS = ["dark-overlay", "tint", "vignette", "flash-pulse", "desaturate", "grain", "red-pulse"]
AUDIO_EFFECTS = ["speaker-echo", "phone-voice", "reverb", "robot-voice"]
EFFECTS = VISUAL_EFFECTS + AUDIO_EFFECTS
POSITIONS = {"center": (360, 560), "left": (190, 600), "right": (530, 620), "far-left": (110, 640),
             "far-right": (610, 640), "front": (360, 850), "back": (360, 420), "back-left": (150, 430),
             "back-right": (580, 430)}
LOOKS = {"center": (0, 0), "camera": (0, 0), "left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1),
         "up-left": (-.8, -.7), "up-right": (.8, -.7), "down-left": (-.8, .7), "down-right": (.8, .7)}
GESTURE_SIDES = ["right", "left"]

# slot = (x, y, scale, tilt, z)
LAYOUTS = {
    "close-up": [(360, 560, 1.5, 0, 0), (560, 760, .8, 0, 1)],
    "reaction": [(360, 570, 1.6, 0, 0)],
    "two-shot": [(190, 590, 1.0, 0, 0), (525, 640, .95, 0, 0)],
    "face-off": [(150, 380, 1.0, .18, 0), (570, 390, .95, -.18, 0), (360, 850, .9, 0, 1)],
    "group": [(360, 850, 1.05, 0, 1), (140, 420, .48, 0, 0), (385, 390, .48, 0, 0), (615, 430, .48, 0, 0)],
    "doorway": [(360, 560, 1.05, 0, 0)],
    "phone-screen": [(360, 300, 1.05, 0, 0)],
}
# wide: smaller figures placed low so the body runs off the bottom of the frame
WIDE = {1: [(360, 790, .8)], 2: [(220, 820, .72), (500, 835, .72)], 3: [(140, 880, .64), (360, 860, .64), (580, 880, .64)],
        4: [(110, 930, .55), (270, 910, .55), (450, 910, .55), (610, 930, .55)]}
AUTO_PROPS = {"phone-screen": [{"name": "phone-recorder"}], "doorway": [{"name": "doorway-light"}]}


def base_scale(c):
    """Output pixels per design unit for a context drawing on an image surface (1.0 for 720x1280)."""
    try:
        return c.get_target().get_width() / W
    except Exception:   # recording surfaces have no width
        return 1.0


def to_design_space(c):
    """Like identity_matrix(), but keeps the output scale: device space in 720x1280 design units."""
    k = base_scale(c)
    c.identity_matrix()
    if k != 1.0:
        c.scale(k, k)


def surface_array(surf):
    """BGRA uint8 view (H, W, 4) of an ARGB32 image surface, any size."""
    h, w, stride = surf.get_height(), surf.get_width(), surf.get_stride()
    return np.ndarray((h, stride // 4, 4), np.uint8, surf.get_data())[:, :w]


def slot_for(shot_type, i, n):
    if shot_type == "wide" or (shot_type not in LAYOUTS):
        row = WIDE.get(min(max(n, 1), 4))
        if i < len(row):
            x, y, s = row[i]
            return (x, y, s, 0, 0)
    sl = LAYOUTS.get(shot_type, LAYOUTS["close-up"])
    if i < len(sl):
        return sl[i]
    k = i - len(sl)
    return (110 + (k * 170) % 520, 430, .45, 0, -1)


def phase_view(shot, t, d):
    """Merge the active `phases:` entry over the shot."""
    phases = shot.get("phases") or []
    if not phases:
        return shot
    cur = phases[0]
    for ph in phases:
        if t >= tsec(ph.get("start", 0), d) - 1e-9:
            cur = ph
    v = dict(shot)
    for k, x in cur.items():
        if k != "start":
            v[k] = x
    return v


def _resolve_look(spec, me, others, t, d):
    if spec is None or spec == "auto":
        return None
    if isinstance(spec, str):
        if spec.startswith("at:"):
            o = others.get(spec[3:].strip())
            if o:
                return (1.0 if o["x"] > me["x"] else -1.0, 0.0)
            return (0.0, 0.0)
        return LOOKS.get(spec, (0, 0))
    if isinstance(spec, dict) and "at" in spec:
        return _resolve_look("at:" + str(spec["at"]), me, others, t, d)
    if isinstance(spec, list) and spec and all(isinstance(k, dict) and "look" in k for k in spec):
        k = step(spec, t, d, "look")
        return _resolve_look(k.get("look"), me, others, t, d)
    if isinstance(spec, (list, tuple)) and len(spec) == 2:
        return (val(spec[0], t, d), val(spec[1], t, d))
    return (0.0, 0.0)


def resolve_cast(shot, view, t, d, m, figs, style=None, slot_fn=None, slot_perm=None):
    """-> list of dict(who, x, y, s, mood, mouth, t, look, gesture, side, tilt, flip, opacity, z), and by-id map.

    style: the preset's settings for the line's style (preset styles[shot.style]). Its `mood` and `mouth` apply to
    the speaker's cast entries that have no explicit mood (whispered lines: softer mood, smaller mouth).
    slot_perm: {cast index: slot index} (format 2, S7 180-degree rule: engine/eyeline.py re-slots a shot so the
    scene's left-to-right order holds)."""
    cast = view.get("cast") or []
    style = style if isinstance(style, dict) else {}
    st_mood = style.get("mood") if style.get("mood") in figures.MOODS else None
    st_mouth = style.get("mouth")
    st_mouth = float(st_mouth) if isinstance(st_mouth, (int, float)) and not isinstance(st_mouth, bool) else 1.0
    stype = view.get("type", "close-up")
    n = len(cast)
    speaker = shot.get("speaker")
    out = []
    for i, e in enumerate(cast):
        who = e["who"]
        F = figs.get(who)
        if F is None:
            continue
        sx, sy, ss, stilt, sz = (slot_fn or slot_for)(stype, (slot_perm or {}).get(i, i), n)
        pos = e.get("position")
        if isinstance(pos, str) and pos in POSITIONS:
            sx, sy = POSITIONS[pos]
        elif isinstance(pos, (list, tuple)) and len(pos) == 2:
            sx, sy = pos
        x = val(e["x"], t, d) if "x" in e else float(sx)
        y = val(e["y"], t, d) if "y" in e else float(sy)
        mv = e.get("move")
        if isinstance(mv, dict) and "from" in mv and "to" in mv:
            for ax, key in ((0, "x"), (1, "y")):
                spec = {"from": mv["from"][ax], "to": mv["to"][ax], "start": mv.get("start", 0),
                        "ease": mv.get("ease", "inout")}
                if "end" in mv: spec["end"] = mv["end"]
                elif "dur" in mv: spec["dur"] = mv["dur"]
                else: spec["end"] = 1
                if key == "x": x = val(spec, t, d)
                else: y = val(spec, t, d)
        enter = e.get("enter")
        eoff = [0.0, 0.0]
        if enter in ("left", "right", "bottom", "top"):
            k = min(1.0, t / .3)
            k = 1 - (1 - k) ** 3
            off = {"left": (-700, 0), "right": (700, 0), "bottom": (0, 900), "top": (0, -900)}[enter]
            x += off[0] * (1 - k); y += off[1] * (1 - k)
            eoff[0] += off[0] * (1 - k); eoff[1] += off[1] * (1 - k)
        ex = e.get("exit")
        if ex in ("left", "right", "bottom", "top"):
            k = max(0.0, min(1.0, (t - (d - .3)) / .3))
            k = k ** 3
            off = {"left": (-700, 0), "right": (700, 0), "bottom": (0, 900), "top": (0, -900)}[ex]
            x += off[0] * k; y += off[1] * k
            eoff[0] += off[0] * k; eoff[1] += off[1] * k
        s = val(e["scale"], t, d) if "scale" in e else float(ss)
        size = F.get("size", 1.0)
        if size != 1.0:
            y += (1 - size) * 300 * s
            s *= size
        styled = who == speaker and "mood" not in e and bool(style)
        mood_spec = e.get("mood", (st_mood or "idle") if styled else "idle")
        still = bool(e.get("still", False))
        if isinstance(mood_spec, list):
            k = step(mood_spec, t, d, "mood")
            mood = k.get("mood", "idle")
            still = bool(k.get("still", still))
        else:
            mood = mood_spec or "idle"
        talking = e.get("talking")
        if talking is None:
            talking = who == speaker
        ft = t + float(e.get("time_offset", 0))
        if still:
            ft = 0.4
        from_slot = "x" not in e and "y" not in e and "position" not in e
        tilt = val(e["tilt"], t, d) if "tilt" in e else (float(stilt) if from_slot else 0.0)
        z = e.get("z", sz if from_slot else 0)
        mouth = (m * st_mouth if styled else m) if talking else 0.0
        # S11 lip sync (format 2): the frame's mouth shape and stress pulse ride on m (engine/lipsync.Voice)
        vis = getattr(m, "vis", None) if talking else None
        fine = getattr(m, "fine", None) if talking else None          # G15: the detail tier's fine viseme
        jaw = getattr(m, "jaw", None) if talking else None            # ... and its jaw (audio envelope)
        stress = float(getattr(m, "stress", 0.0)) if talking else 0.0
        entering = (enter in ("left", "right", "bottom", "top") and t < .3) or \
            (ex in ("left", "right", "bottom", "top") and t > d - .3)
        out.append(dict(who=who, F=F, x=x, y=y, s=s, mood=mood, mouth=mouth, t=ft, entering=entering,
                        look_spec=e.get("look"), gesture=e.get("gesture", "none"), side=e.get("gesture_side", "right"),
                        tilt=tilt, flip=bool(e.get("flip", False)), opacity=val(e.get("opacity", 1.0), t, d, 1.0),
                        z=z, show=(e.get("show"), e.get("hide")), talking=talking, i=i, from_slot=from_slot,
                        vis=vis, stress=stress, fine=fine, jaw=jaw, d=d,
                        entry=e, gesture_given="gesture" in e, eoff=eoff, still=still,
                        t_raw=t + float(e.get("time_offset", 0))))
    by_id = {}
    for st in out:
        by_id.setdefault(st["who"], st)
    for st in out:
        lk = _resolve_look(st["look_spec"], st, {k: v for k, v in by_id.items() if v is not st}, t, d)
        if lk is None:
            lk = (0.0, 0.0)
            others = [o for o in out if o["who"] != st["who"]]
            if others:
                if st["who"] != speaker and speaker in by_id and by_id[speaker] is not st:
                    tgt = by_id[speaker]
                else:
                    tgt = min(others, key=lambda o: abs(o["x"] - st["x"]))
                lk = (.8 if tgt["x"] > st["x"] else -.8, 0.0)
        st["look"] = lk
    return out, by_id


def camera_transform(c, cam, t, d, m, shot_index):
    if isinstance(cam, dict):
        move, amount, follow = cam.get("move", "static"), cam.get("amount"), cam.get("follow_voice", False)
    else:
        move, amount, follow = (cam or "static"), None, False
    k = t / d if d > 0 else 0
    z, dx, dy = 1.0, 0.0, 0.0
    if move == "push-in":
        z = 1 + (amount or .1) * k
    elif move == "pull-out":
        z = 1 + (amount or .1) * (1 - k)
    elif move == "slow-zoom":
        z = 1 + (amount or .04) * k
    elif move in ("pan-left", "pan-right"):
        a = amount or 50
        z = 1.12
        dx = (-a + 2 * a * k) * (1 if move == "pan-left" else -1)
    elif move == "zoom-punch":
        z = 1 + (amount or .2) * max(0, 1 - t / .25)
    elif move == "shake":
        a = 10 if amount is None else amount
        sh = a * math.sin(t * 40) * (m if follow else 1)
        if follow:
            c.translate(sh, sh * .5)
            return
        rng = random.Random(int(t * 24) + shot_index * 1000)
        dx, dy = sh + rng.uniform(-a, a) * .3, a * .5 * math.sin(t * 33) + rng.uniform(-a, a) * .3
    if z != 1.0:
        c.translate(W / 2, H * .45); c.scale(z, z); c.translate(-W / 2, -H * .45)
    if dx or dy:
        c.translate(dx, dy)


def camera_transform_v2(c, cam, t, d, m, shot_index, fps=30, craft=None):
    """Format-2 staged shots (no size/angle): the S13 move curves of engine/camera.py about the legacy zoom centre
    (W/2, 0.45 H). Pans keep the legacy 1.12 overscan. craft: S3 settings (camera.craft; craft_version 2 only: eased
    slow moves and the idle drift; a staged shot has no face to aim at). -> (z, dx, dy, sx, sy)."""
    from . import camera
    sp = camera.with_craft(camera.parse(cam), craft)
    z, dx, dy, sx, sy = camera.state(sp, t, d, fps, m, shot_index)
    if sp["move"] in camera.PAN_MOVES:
        z *= 1.12
    if z != 1.0:
        c.translate(W / 2, H * .45); c.scale(z, z); c.translate(-W / 2, -H * .45)
    if dx or dy or sx or sy:
        c.translate(dx + sx, dy + sy)
    return z, dx, dy, sx, sy


def draw_visual_effects(c, effects, t, d, m, flat=False):
    for e in effects or []:
        name = e.get("name")
        if name not in VISUAL_EFFECTS or name in ("desaturate", "grain"):
            continue
        if not active(e.get("start"), e.get("end"), t, d):
            continue
        if name == "dark-overlay":
            col = parse_color(e.get("color", [.02, .0, .06]))
            c.set_source_rgba(col[0], col[1], col[2], val(e.get("alpha", .35), t, d)); c.paint()
        elif name == "tint":
            col = parse_color(e.get("color", [.2, .3, .6]))
            c.set_source_rgba(col[0], col[1], col[2], val(e.get("alpha", .25), t, d)); c.paint()
        elif name == "vignette":
            vignette(c, val(e.get("strength", .6), t, d), flat)
        elif name == "flash-pulse":
            a = max(0.0, math.sin(t * val(e.get("freq", 10), t, d))) * val(e.get("alpha", .35), t, d)
            col = parse_color(e.get("color", "ffffff"))
            c.set_source_rgba(col[0], col[1], col[2], a); c.paint()
        elif name == "red-pulse":
            a = (.5 + .5 * math.sin(t * 6)) * val(e.get("alpha", .25), t, d)
            c.set_source_rgba(.8, 0, 0, a); c.paint()


def vignette(c, strength, flat=False):
    if strength <= 0:
        return
    c.save(); to_design_space(c)
    if flat:
        # v2 flat style: three stepped dark rings (even-odd) instead of a smooth radial ramp
        c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        a = min(1.0, strength)
        for r, al in ((H * .66, .22), (H * .74, .3), (H * .82, .42)):
            c.rectangle(-W, -H, W * 3, H * 3)
            c.save(); c.translate(W / 2, H * .45); c.scale(.82, 1.0)
            c.arc(0, 0, r, 0, 2 * math.pi); c.restore()
            c.set_source_rgba(0, 0, 0, a * al); c.fill()
        c.restore()
        return
    g = cairo.RadialGradient(W / 2, H * .45, H * .22, W / 2, H * .45, H * .78)
    g.add_color_stop_rgba(0, 0, 0, 0, 0); g.add_color_stop_rgba(1, 0, 0, 0, min(1.0, strength))
    c.set_source(g); c.paint(); c.restore()


OPS = {"soft-light": cairo.OPERATOR_SOFT_LIGHT, "overlay": cairo.OPERATOR_OVERLAY, "multiply": cairo.OPERATOR_MULTIPLY,
       "screen": cairo.OPERATOR_SCREEN, "normal": cairo.OPERATOR_OVER, "color": cairo.OPERATOR_HSL_COLOR}


def apply_lighting(surf, c, L, t, frame_no, extra_effects=(), d=1.0, flat=False):
    """Preset lighting (+ desaturate / grain effects). Operates in device space."""
    c.save(); c.identity_matrix()
    if L.get("tint") and L.get("tint_alpha", 0) > 0:
        col = parse_color(L["tint"])
        c.set_operator(OPS.get(L.get("tint_mode", "soft-light"), cairo.OPERATOR_SOFT_LIGHT))
        c.set_source_rgba(col[0], col[1], col[2], L["tint_alpha"]); c.paint()
        c.set_operator(cairo.OPERATOR_OVER)
    if L.get("darkness", 0) > 0:
        c.set_source_rgba(0, 0, 0, L["darkness"]); c.paint()
    c.restore()
    if L.get("vignette", 0) > 0:
        vignette(c, L["vignette"], flat)
    sat = float(L.get("saturation", 1.0))
    con = float(L.get("contrast", 1.0))
    grain = float(L.get("grain", 0.0))
    for e in extra_effects or []:
        if e.get("name") == "desaturate" and active(e.get("start"), e.get("end"), t, d):
            sat *= 1 - float(e.get("amount", .7))
        if e.get("name") == "grain" and active(e.get("start"), e.get("end"), t, d):
            grain = max(grain, float(e.get("amount", .08)))
    if sat != 1.0 or con != 1.0 or grain > 0:
        surf.flush()
        buf = surface_array(surf)
        hh, ww = buf.shape[:2]
        a = buf[..., :3].astype(np.float32)
        if sat != 1.0:
            lum = a @ np.array([.114, .587, .299], np.float32)   # BGRA order
            a = lum[..., None] + (a - lum[..., None]) * sat
        if con != 1.0:
            a = (a - 128.0) * con + 128.0
        if grain > 0:
            rng = np.random.default_rng(frame_no // 3)   # grain refreshes every 3 frames (keeps files small)
            a += rng.standard_normal((hh // 2, ww // 2), np.float32).repeat(2, 0).repeat(2, 1)[..., None] * (grain * 255)
        buf[..., :3] = np.clip(a, 0, 255).astype(np.uint8)
        surf.mark_dirty()


def transition_overlay(surf, c, tr_in, tr_out, t, d, frame_no):
    """tr_in = this shot's transition (start), tr_out = next shot's transition (end of this shot)."""
    c.save(); to_design_space(c)
    if tr_in == "flash" and t < .15:
        c.set_source_rgba(1, 1, 1, 1 - t / .15); c.paint()
    if tr_in == "fade-black" and t < .25:
        c.set_source_rgba(0, 0, 0, 1 - t / .25); c.paint()
    if tr_out == "fade-black" and t > d - .2:
        c.set_source_rgba(0, 0, 0, min(1.0, (t - (d - .2)) / .2)); c.paint()
    if tr_in == "iris" and t < .35:
        r = (t / .35) ** 1.5 * 950
        c.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        c.rectangle(-10, -10, W + 20, H + 20); c.arc(W / 2, H * .45, max(r, 1), 0, 2 * math.pi)
        c.set_source_rgb(0, 0, 0); c.fill()
        c.set_fill_rule(cairo.FILL_RULE_WINDING)
    c.restore()
    if tr_in == "glitch" and t < .22:
        surf.flush()
        buf = surface_array(surf)
        q = buf.shape[1] / W       # output pixels per design unit
        rng = np.random.default_rng(frame_no)
        k = int(round((int(18 * (1 - t / .22)) + 4) * q))
        buf[..., 2] = np.roll(buf[..., 2], k, axis=1)
        buf[..., 0] = np.roll(buf[..., 0], -k, axis=1)
        for _ in range(6):
            y0 = int(rng.integers(0, H - 60)); hh = int(rng.integers(10, 60)); dx = int(rng.integers(-60, 60))
            y0, hh, dx = int(round(y0 * q)), int(round(hh * q)), int(round(dx * q))
            buf[y0:y0 + hh] = np.roll(buf[y0:y0 + hh], dx, axis=1)
        surf.mark_dirty()


_HB = {}
HB_FONTS = [("/System/Library/Fonts/Kohinoor.ttc", 3, "Kohinoor Devanagari"),
            ("/Library/Fonts/NotoSansDevanagari-Bold.ttf", 0, "Noto Sans Devanagari")]


def _hb_font():
    """HarfBuzz font for Indic shaping (cairo's toy text API cannot shape Devanagari). None if unavailable."""
    if "font" in _HB:
        return _HB["font"]
    _HB["font"] = None
    try:
        import os
        import uharfbuzz as hb
        for path, idx, family in HB_FONTS:
            if os.path.exists(path):
                face = hb.Face(hb.Blob(open(path, "rb").read()), idx)
                _HB["font"] = (hb, hb.Font(face), face.upem, family)
                break
    except Exception:
        _HB["font"] = None
    return _HB["font"]


def _shape(c, text, fs):
    """-> (glyphs [(id, x, y)], width) or None to fall back to toy text."""
    f = _hb_font()
    if f is None or all(ord(ch) < 128 for ch in text):
        return None
    hb, font, upem, _ = f
    buf = hb.Buffer(); buf.add_str(text); buf.guess_segment_properties()
    hb.shape(font, buf, {})
    k = fs / upem
    x, glyphs = 0.0, []
    for info, pos in zip(buf.glyph_infos, buf.glyph_positions):
        glyphs.append((info.codepoint, x + pos.x_offset * k, -pos.y_offset * k))
        x += pos.x_advance * k
    return glyphs, x


def _text_w(c, text, fs):
    sh = _shape(c, text, fs)
    return sh[1] if sh else c.text_extents(text).x_advance


def wrap_text(c, text, max_w, fs=52):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if _text_w(c, test, fs) <= max_w or not cur:
            cur = test
        else:
            lines.append(cur); cur = w
    if cur:
        lines.append(cur)
    return lines


# S17: format-2 captions stay inside the platform safe box (docs/PLATFORM_SPECS.md, design px of 720x1280)
SAFE_DESIGN = (65 / 1.5, 269 / 1.5, 950 / 1.5, 1248 / 1.5)


def draw_caption(c, text, style, safe=False):
    if not text:
        return
    c.save(); to_design_space(c)
    font = style.get("font", "Kohinoor Devanagari")
    ascii_only = all(ord(ch) < 128 for ch in text)
    if ascii_only and style.get("latin_font"):
        font = style["latin_font"]
    elif not ascii_only and _hb_font():
        font = _hb_font()[3]
    c.select_font_face(font, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    fs = float(style.get("font_size", 52))
    c.set_font_size(fs)
    if style.get("uppercase"):
        text = text.upper()
    sx0, sy0, sx1, sy1 = SAFE_DESIGN if safe else (50, 0, W - 50, H)
    lines = wrap_text(c, text, (sx1 - sx0 - 20) if safe else W - 100, fs)
    lh = fs * 1.3
    total = lh * len(lines)
    pos = style.get("position", "bottom")
    if safe:
        y0 = {"top": sy0 + 12, "middle": (sy0 + sy1) / 2 - total / 2}.get(pos, sy1 - 12 - total)
    else:
        y0 = {"top": 150, "middle": H / 2 - total / 2, "bottom": H - 190 - total}.get(pos, H - 190 - total)
    cx = (sx0 + sx1) / 2 if safe else W / 2
    if style.get("box"):
        bc = parse_color(style["box"])
        c.set_source_rgba(bc[0], bc[1], bc[2], bc[3] if len(bc) > 3 else .55)
        if safe:
            c.rectangle(sx0, y0 - 12, sx1 - sx0, total + 24); c.fill()
        else:
            c.rectangle(30, y0 - 12, W - 60, total + 24); c.fill()
    for i, ln in enumerate(lines):
        sh = _shape(c, ln, fs)
        wdt = sh[1] if sh else c.text_extents(ln).x_advance
        x = cx - wdt / 2
        y = y0 + lh * (i + .8)
        if sh:
            c.glyph_path([cairo.Glyph(g, x + gx, y + gy) for g, gx, gy in sh[0]])
        else:
            c.move_to(x, y); c.text_path(ln)
        textlog.record(c, "caption", ln, fs)
        rgb(c, style.get("outline", INK)); c.set_line_width(float(style.get("outline_width", 8)))
        c.set_line_join(cairo.LINE_JOIN_ROUND); c.stroke_preserve()
        rgb(c, style.get("color", "ffffff")); c.fill()
    c.restore()


FX_PROPS = {"doorway-light", "souls-leaving", "sweat-drops", "question-marks", "speed-lines", "hearts", "rain",
            "lightning", "fog", "sparkles", "sun-rays", "confetti", "glint", "eyes-in-dark"}


def build_scene(c, R, si, t, d, m, tel=None, info=None):
    """Clear the frame, set the camera on `c` and return (view, layers, cast) without drawing the layers.

    layers: ordered [(kind, key, draw(ctx))], kind in bg|prop|char|fg|wipe; every draw function uses only its ctx,
    so the same layers draw the picture, the matte pass (one mask per layer) and telemetry boxes. tel: a dict to fill
    with this frame's camera and character records (see engine/telemetry.py), or None.

    Format 2 (S14): a match cut's constant reframing is set on `c` first, and an object wipe adds its layer last.
    G12: FX accents, physics bodies and the data insert (engine/extras.py) join the layers. info: a dict that
    receives the frame's dynamic camera matrix ("dyn") and the cast ("cast")."""
    shot = R["shots"][si]
    if not R.get("v2"):
        return _build_staged(c, R, si, t, d, m, tel)
    if shot.get("_seg"):            # B1 cut planner (craft_version 2): a piece runs on its original shot's clock
        from . import cutplan
        t, d = cutplan.scene_time(shot, t, d)
    from . import framing, transitions
    mm = transitions.match_matrix(R, si)
    if mm is not None:
        c.transform(cairo.Matrix(*mm))
        if tel is not None:
            tel["_match"] = mm
    base = c.get_matrix()
    inf = {} if info is None else info
    if framing.is_camera(shot):     # S5: format-2 shot sizes and angles are framed by a camera
        view, layers, cast = framing.build_scene(c, R, si, t, d, m, tel, info=inf)
    else:
        view, layers, cast = _build_staged(c, R, si, t, d, m, tel)
        # a staged shot puts its camera on the context: dyn = (context after) * base^-1
        bi = cairo.Matrix(*base)
        bi.invert()
        inf["dyn"] = c.get_matrix().multiply(bi)
    inf["cast"] = cast
    from . import extras
    if extras.has_any(shot):
        layers = extras.merge(layers, extras.scene_layers(R, si, t, d, base, inf["dyn"], cast, tel))
    fps = R["out"].fps if R.get("out") else 30
    layers = list(layers) + transitions.wipe_layers(R, si, t, d, fps, base)
    if tel is not None and mm is not None and isinstance(tel.get("cam"), dict):
        tel["cam"]["match"] = [round(float(v), 4) for v in mm]
    return view, layers, cast


def _build_staged(c, R, si, t, d, m, tel=None):
    shot = R["shots"][si]
    preset = R["preset"]
    c.set_source_rgb(0, 0, 0); c.paint()
    base_M = c.get_matrix()          # G9: the fg layer is anchored to the frame (device scale only)
    zp = preset.get("zoom_punch", {})
    punch = 1.0
    # S13: the global zoom punch is off by default in format 2 (`zoom_punch: true` turns it on)
    if shot.get("zoom_punch", not R.get("v2")):
        z = 1 + zp.get("strength", 0) * max(0, 1 - t / max(zp.get("duration", .18), 1e-3)) + zp.get("drift", 0) * t
        punch = z
        c.translate(W / 2, H * .45); c.scale(z, z); c.translate(-W / 2, -H * .45)
    view = phase_view(shot, t, d)
    cam = view.get("camera", "static")
    mv_state = None
    if R.get("v2"):
        from . import camera as camera_mod
        mv_state = camera_transform_v2(c, cam, t, d, m, si, R["out"].fps if R.get("out") else 30,
                                       camera_mod.craft(R, si))
    else:
        camera_transform(c, cam, t, d, m, si)
    bgname = view.get("background") or preset["backgrounds"].get("default", "gradient")
    bgp = dict(view.get("bg") or {})
    pal = backgrounds.palette_for(bgname, preset["backgrounds"].get("colors"), bgp.get("colors"), si, preset)
    if view.get("type") == "doorway" and "dark" not in bgp:
        bgp["dark"] = .45
    v2 = bool(R.get("v2"))
    if v2:
        from . import stage2, bg2
        light = stage2.scene_light(shot, view, preset, bgname)
        rim_col = stage2.scene_rim(shot, view, preset, bgname, bg2.DARK)
        if bg2.has(bgname):
            pal2 = (preset.get("direction") or {}).get("palette") if isinstance(preset.get("direction"), dict) else None
            layers = [("bg", bgname, lambda cc: bg2.draw(cc, bgname, t, d, bgp, pal2, pal))]
        else:
            layers = [("bg", bgname, lambda cc: backgrounds.draw_background(cc, bgname, t, d, bgp, pal, flat=True))]
    else:
        layers = [("bg", bgname, lambda cc: backgrounds.draw_background(cc, bgname, t, d, bgp, pal))]
    styles = R["preset"].get("styles") or {}
    perm = None
    if v2:
        from . import eyeline
        perm = eyeline.slot_perm(R, shot, view)
    cast, by_id = resolve_cast(shot, view, t, d, m, R["rigs"] if v2 else R["figs"],
                               styles.get(shot.get("style")) if isinstance(styles, dict) else None,
                               slot_fn=stage2.slot_v2 if v2 else None, slot_perm=perm)
    if v2:
        cast = stage2.place_cast(cast, shot, view, R, t, d, bgname, bgp)
        by_id = {}
        for st in cast:
            by_id.setdefault(st["who"], st)
    plist = list(view.get("props") or [])
    names = {p.get("name") for p in plist}
    for ap in AUTO_PROPS.get(view.get("type"), []):
        if ap["name"] not in names and not (ap["name"] == "phone-recorder" and "voice-note" in names):
            plist.append(dict(ap))
    ctx = {"cast": by_id, "figs": R["figs"], "mouth": m, "speaker": shot.get("speaker"), "flat": v2}

    def prop_layers(layer):
        out = []
        for j, p in enumerate(plist):
            if props_mod.prop_layer(p) != layer or not active(p.get("start"), p.get("end"), t, d):
                continue
            out.append(("prop", f"{p.get('name')}#{j}", lambda cc, p=p: props_mod.draw_prop(cc, p, t, d, ctx)))
        return out

    def fig_layer(st):
        if v2:
            def draw2(cc):
                op = st["opacity"]
                if op < 1:
                    cc.save(); cc.push_group()
                stage2.draw_character(cc, st, light, rim_col)
                if op < 1:
                    cc.pop_group_to_source(); cc.paint_with_alpha(max(0.0, op)); cc.restore()
            return draw2

        def draw(cc):
            op = st["opacity"]
            if op < 1:
                cc.save(); cc.push_group()
            figures.draw_figure(cc, st["F"], st["x"], st["y"], st["s"], st["mood"], st["mouth"], st["t"], st["look"],
                                st["gesture"], st["tilt"], st["flip"], gesture_side=st["side"])
            if op < 1:
                cc.pop_group_to_source(); cc.paint_with_alpha(max(0.0, op)); cc.restore()
        return draw

    layers += prop_layers("back")
    shown = []
    if v2:      # depth: explicit z first, then feet lower on screen (nearer the camera) in front
        order = stage2.draw_order(cast)
    else:
        order = sorted(cast, key=lambda s: s["z"])
    for st in order:
        sh, hd = st["show"]
        if not active(sh, hd, t, d):
            continue
        shown.append(st)
    if v2 and shown:            # S4: ground shadows lie on the floor, under every character of the shot
        fl = stage2.stand_line(bgname, bgp)
        layers.append(("shadow", "floor", lambda cc, sh_=tuple(shown): stage2.draw_shadows(cc, sh_, light, view, fl)))
    if v2 and stage2.has_contact_layers(shown):
        # S8/S9: hand-off objects over both hands, hug arms over the other body, chairs under sitters
        from . import contact, flat as flat_mod

        def char_fn(st, parts):
            def draw2(cc, st=st, parts=parts):
                op = st["opacity"]
                if op < 1:
                    cc.save(); cc.push_group()
                stage2.draw_character(cc, st, light, rim_col, parts=parts)
                if op < 1:
                    cc.pop_group_to_source(); cc.paint_with_alpha(max(0.0, op)); cc.restore()
            return draw2
        layers += contact.layers_for(shown, lambda st: flat_mod.ink_width(st["k"]), char_fn)
    else:
        for st in shown:
            layers.append(("char", f"{st['who']}#{st['i']}", fig_layer(st)))
    layers += prop_layers("front")
    if v2:
        from . import locations as locs
        if locs.has(bgname) and locs.has_fg(bgname, None, bgp):
            # G9: the location's blurred foreground, frame anchored; it follows the zoom punch with its depth
            fgd = (locs.get(bgname)["layers"].get("fg") or {}).get("depth", 1.35)
            fgM = locs.fg_matrix(base_M, punch, 0.0, 0.0, 0.0, (W / 2, H / 2), fgd)
            layers.append(("fg", f"{bgname}:fg", lambda cc, M=fgM: locs.draw_fg(cc, bgname, t, d, bgp, M)))
        if tel is not None and locs.has(bgname):
            L_ = locs.get(bgname)
            boxes = {nm: tel_mod.box_r(tel_mod.matrix_box(c.get_matrix(), b))
                     for nm, b in (locs.details(bgname) or {}).items() if nm in L_["must_show"] or nm in L_["details"]}
            tel["loc"] = {"id": L_["id"], "life": locs.life_state(bgname, t), "boxes": boxes,
                          "must_show": list(L_["must_show"])}
    if tel is not None:
        _scene_telemetry(c, tel, cam, punch, shown, view, t, d)
        if mv_state is not None:
            tel["cam"]["mv"] = [round(float(v), 5) for v in mv_state]
            mvn = cam.get("move") if isinstance(cam, dict) else cam
            if mvn == "snap-zoom-out" and mv_state[0] > 1.001:
                tel["cam"]["snap"] = True
        if v2:
            M = c.get_matrix()
            ev = stage2.frame_events(shown, t, R["out"].fps if R.get("out") else 30, lambda st: M)
            if ev:
                tel["events"] = ev
    return view, layers, cast


def _scene_telemetry(c, tel, cam, punch, shown, view, t, d):
    k = float(tel.get("_scale", 1.0))
    M = c.get_matrix()
    L = cairo.Matrix(k, 0, 0, k, 0, 0)
    tw, th = tel.get("_size", (W * k, H * k))
    tel["cam"] = tel_mod.camera_record(M, k, tw, th, punch,
                                       cam if isinstance(cam, str) else (cam or {}).get("move", "static"))
    chars, objs = [], []
    for st in shown:
        if "C" in st:                      # v2 rig
            from . import stage2
            a = stage2.anchors_for(st)
            moving = bool(st.get("entering"))
            chars.append({"id": st["who"], "i": st["i"], "face": tel_mod.box_r(tel_mod.matrix_box(M, a["face"])),
                          "face_layout": tel_mod.box_r(tel_mod.matrix_box(L, st["face_rest"])),
                          "body": tel_mod.box_r(tel_mod.matrix_box(M, a["body"])),
                          "hands": [tel_mod.box_r(tel_mod.matrix_box(M, h)) for h in a["hands"]],
                          "feet": [tel_mod.box_r(tel_mod.matrix_box(M, h)) for h in a["feet"]],
                          "mood": st["mood"], "gesture": a["gesture"],
                          "look": [round(float(v), 3) for v in (st["look"] or (0.0, 0.0))],
                          "mouth": round(float(st["mouth"]), 3), "talk": bool(st["talking"]), "enter": moving,
                          "opacity": round(float(st["opacity"]), 3), "facing": round(float(st["f"]), 3),
                          "ht": round(float(st["ht"]), 3),
                          "height": st["C"]["height"],
                          "rig": tel_mod.rig_out(M, a["rig"]),
                          "ground": tel_mod.r1(M.transform_point(st["root"][0], st["root"][1])[1]),
                          "floor": (None if st.get("floor") is None else
                                    tel_mod.r1(M.transform_point(st["root"][0], st["floor"])[1]))})
            wr = stage2.walk_record(st, M)
            if wr is not None:
                chars[-1]["walk"] = wr
            chars[-1].update(stage2.look_record(st, M))
            for i_, (name, b) in enumerate(a["held"]):
                objs.append({"id": name, "kind": "held", "box": tel_mod.box_r(tel_mod.matrix_box(M, b)),
                             "holder": st["who"]})
                if i_ in (a.get("held_key") or {}):
                    objs[-1]["key_box"] = tel_mod.box_r(tel_mod.matrix_box(M, a["held_key"][i_]))
            continue
        F = st["F"]
        a = figures.figure_anchors(F, st["mood"], st["t"], st["gesture"], st["side"])
        x, y, s, fl = st["x"], st["y"], st["s"], -1.0 if st["flip"] else 1.0

        def user(b):
            xs = (x + fl * s * b[0], x + fl * s * b[2])
            return (min(xs), y + s * b[1], max(xs), y + s * b[3])
        moving = bool(st.get("entering"))
        chars.append({"id": st["who"], "i": st["i"], "face": tel_mod.box_r(tel_mod.matrix_box(M, user(a["face"]))),
                      "face_layout": tel_mod.box_r(tel_mod.matrix_box(L, user(a["face_rest"]))),
                      "body": tel_mod.box_r(tel_mod.matrix_box(M, user(a["body"]))),
                      "hands": [tel_mod.box_r(tel_mod.matrix_box(M, user(h))) for h in a["hands"]],
                      "feet": [], "mood": st["mood"], "gesture": st["gesture"],
                      "look": [round(float(v), 3) for v in st["look"]], "mouth": round(float(st["mouth"]), 3),
                      "talk": bool(st["talking"]), "enter": moving, "opacity": round(float(st["opacity"]), 3)})
        for name, b in a["held"]:
            objs.append({"id": name, "kind": "held", "box": tel_mod.box_r(tel_mod.matrix_box(M, user(b))),
                         "holder": st["who"]})
    tel["chars"] = chars
    tel["objs"] = objs
    if any("C" in st for st in shown):
        from . import contact
        cts = contact.telemetry(shown, M)
        if cts:
            tel["contacts"] = cts
    tel["fx"] = [e.get("name") for e in (view.get("effects") or [])
                 if e.get("name") in VISUAL_EFFECTS and active(e.get("start"), e.get("end"), t, d)]


def draw_shot(c, R, si, t, d, m, tel=None):
    """Draw shot `si` at time t (s) of its duration d with voice level m (0..1). Scene only (no post)."""
    view, layers, _ = build_scene(c, R, si, t, d, m, tel)
    for kind, key, fn in layers:
        if kind == "insert":
            continue                   # G12: drawn over the finished, graded frame (render.draw_full_frame)
        if tel is not None and kind == "prop":
            rs = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
            rc = cairo.Context(rs); rc.set_matrix(c.get_matrix())
            fn(rc)
            x, y, w, h = rs.ink_extents()
            if w > 0 and h > 0:
                name = key.split("#")[0]
                tel.setdefault("objs", []).append({"id": key, "kind": "fx" if name in FX_PROPS else "prop",
                                                   "box": tel_mod.box_r((x, y, x + w, y + h)), "holder": None})
        fn(c)
    if tel is not None:
        tel["layers"] = sorted({k for k, _, _ in layers})
    if R["shots"][si].get("_seg"):      # B1: effects run on the original shot's clock too
        from . import cutplan
        t, d = cutplan.scene_time(R["shots"][si], t, d)
    draw_visual_effects(c, view.get("effects"), t, d, m, flat=bool(R.get("v2")))
    return view


def matte_frame(R, si, t, d, m, w, h, legend):
    """Matte pass: -> uint8 label image (h, w). Each character and prop layer is a flat id (legend maps
    'kind:key' -> id, shared across frames; 0 = background). Later layers cover earlier ones, as in the picture."""
    k = w / W
    probe = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    c = cairo.Context(probe); c.scale(k, k)
    _, layers, _ = build_scene(c, R, si, t, d, m)
    M = c.get_matrix()
    labels = np.zeros((h, w), np.uint8)
    stride = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_A8, w)
    for kind, key, fn in layers:
        if kind in ("bg", "shadow", "overlay"):
            continue
        s2 = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
        c2 = cairo.Context(s2); c2.set_matrix(M); c2.set_antialias(cairo.ANTIALIAS_NONE)
        fn(c2)
        s2.flush()
        a = np.ndarray((h, stride), np.uint8, s2.get_data())[:, :w]
        lid = legend.setdefault(f"{kind}:{key}", len(legend) + 1)
        labels[a > 127] = min(lid, 255)
    if R.get("v2"):
        from . import framing
        labels = framing.post_labels(labels, R, si)
    return labels
