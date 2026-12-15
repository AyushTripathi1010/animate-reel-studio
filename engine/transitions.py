"""S14 transitions for format-2 episodes (video-direction skill §6). A shot's `transition:` is the cut INTO it.

    transition: cut | whip-pan | {type: whip-pan, frames: 5, dir: left}
                | {type: object-wipe, object: person|pillar|dark, frames: 8, dir: right}
                | {type: match-cut, from: bunty, to: pappu, part: face}
                | {type: sound-lead, lead: 0.5}
                | {type: smash-cut, quiet: 0.6}
                | fade-black

| type         | picture                                                                 | sound                          |
|--------------|-------------------------------------------------------------------------|--------------------------------|
| cut          | hard cut (the format-2 default)                                         |                                |
| whoosh-cut   | hard cut                                                                | whoosh at the cut              |
| whip-pan     | `frames` (4-6) frames across the cut: the outgoing shot whips away, the | whoosh: its onset on the whip  |
|              | incoming one whips in, with a horizontal smear (motion blur)            | midpoint                       |
| object-wipe  | a foreground object (a passer-by, a pillar) crosses the lens over      |                                |
|              | `frames` frames; it covers the whole frame at the cut                   |                                |
| match-cut    | the incoming shot is reframed (scale >= 1, constant) so the `to` anchor |                                |
|              | lands where the `from` anchor was in the last frame (or the outgoing    |                                |
|              | shot is reframed when the incoming anchor is the bigger one)            |                                |
| sound-lead   | hard cut, the outgoing shot holds `lead` s longer                        | the incoming shot's sound      |
|              |                                                                         | starts `lead` s before the cut |
| smash-cut    | hard cut, the outgoing shot holds `quiet` s longer in near silence      | silence, then a hit at the cut |
| fade-black   | fade out over 0.3 s to black, fade in over 0.3 s                        |                                |

`camera: whip-pan` on a shot is the same as `transition: whip-pan` into it. The episode key `end: fade-black` fades
the last shot out. `lead:` works on cut, match-cut, object-wipe and fade-black too (a J-cut under that picture).
"""
import math
import zlib

import cairo
import numpy as np

from . import W, H

V2_TRANSITIONS = ["whip-pan", "match-cut", "object-wipe", "smash-cut", "sound-lead"]
AVOID = ("flash", "glitch", "iris")          # skill §6: no star wipes, spins or random effects
DEFAULTS = {
    "whip-pan": {"frames": 5, "dir": "left", "dist": .5},
    "object-wipe": {"frames": 8, "dir": "right", "object": "person"},
    "sound-lead": {"lead": .5},
    "smash-cut": {"quiet": .6},
    "match-cut": {"from": None, "to": None, "part": "face"},
    "fade-black": {"out": .3, "in": .3},
}
KEYS = {"type", "frames", "dir", "dist", "object", "lead", "quiet", "from", "to", "part", "sfx", "colour"}
LEAD_TYPES = ("cut", "sound-lead", "match-cut", "object-wipe", "fade-black")
WIPE_OBJECTS = ("person", "pillar", "dark")
MATCH_PARTS = ("face", "body")
WIPE_W = 1.5                 # the wipe object's width, share of the frame width (it covers the frame at the cut)
MATCH_MAX = 1.6              # largest reframing zoom of a match cut
# transition -> sfx name (format 2); a preset overrides with direction: {transition_sfx: {...}}. A name missing
# from the preset's sfx uses the built-in recipe below.
SFX_V2 = {"whip-pan": "whoosh", "whoosh-cut": "whoosh", "smash-cut": "smash"}
BUILTIN_SFX = {"whoosh": {"type": "whoosh", "dur": .22, "vol": .2}, "smash": {"type": "thud", "vol": 1.0}}
QUIET_GAIN = 10 ** (-40 / 20)    # smash cut: the quiet before the hit (-40 dB)


# ------------------------------------------------------------------ specs
def parse(v):
    """transition value -> spec dict (type + defaults), or None for no value."""
    if v is None:
        return None
    if isinstance(v, dict):
        ty = v.get("type", "cut") or "cut"
        out = dict(DEFAULTS.get(ty, {}))
        out.update({k: x for k, x in v.items() if x is not None or k == "sfx"})     # sfx: null = silent
        out["type"] = ty
        return out
    return dict(DEFAULTS.get(str(v), {}), type=str(v))


def type_of(v):
    return v.get("type", "cut") if isinstance(v, dict) else v


def shot_spec(shot):
    """The spec of the cut into this shot. `camera: whip-pan` makes a plain cut a whip-pan."""
    sp = parse(shot.get("transition")) or {"type": "cut"}
    cam = shot.get("camera")
    mv = cam.get("move") if isinstance(cam, dict) else cam
    if mv == "whip-pan" and sp["type"] in ("cut", "whoosh-cut"):
        w = dict(DEFAULTS["whip-pan"], type="whip-pan")
        if isinstance(cam, dict):
            for k in ("frames", "dir"):
                if cam.get(k) is not None:
                    w[k] = cam[k]
        if "lead" in sp:
            w["lead"] = sp["lead"]
        sp = w
    return sp


def into(R, si):
    """Spec of the transition into shot si (format 2), or None. The first shot has only a whip in or a fade in."""
    if not R.get("v2") or not 0 <= si < len(R["shots"]):
        return None
    sp = shot_spec(R["shots"][si])
    if si == 0 and sp["type"] not in ("whip-pan", "fade-black"):
        return None
    return sp


def out_of(R, si):
    """Spec of the transition out of shot si: the next shot's, or the episode's `end:` after the last shot."""
    if not R.get("v2"):
        return None
    if si + 1 < len(R["shots"]):
        return into(R, si + 1)
    end = R["ep"].get("end")
    return parse(end) if end else None


def split(n):
    """Frames of an n-frame transition before / after the cut."""
    n = max(1, int(n))
    return n // 2, n - n // 2


# ------------------------------------------------------------------ timing (sound lead, smash quiet)
def lead_of(shot):
    """Seconds the shot's sound starts before its picture (sound-lead and `lead:`)."""
    sp = shot_spec(shot)
    if sp["type"] == "sound-lead" or (sp["type"] in LEAD_TYPES and sp.get("lead")):
        return max(0.0, float(sp.get("lead", DEFAULTS["sound-lead"]["lead"]) or 0.0))
    return 0.0


def quiet_of(shot):
    sp = shot_spec(shot)
    return max(0.0, float(sp.get("quiet", 0.0) or 0.0)) if sp["type"] == "smash-cut" else 0.0


def audio_shift(R, si):
    """Seconds shot si's line is moved earlier than its own lead_in: with a sound lead L the line's first sound is
    L s before the picture cut, so the shift is L + lead_in (0 for the first shot and without a lead)."""
    if not R.get("v2") or si <= 0:
        return 0.0
    s = R["shots"][si]
    L = lead_of(s)
    if not L:
        return 0.0
    return L + (float(s.get("lead_in", 0.0) or 0.0) if s.get("speaker") else 0.0)


def sfx_shift(R, si):
    """Seconds shot si's own sfx are heard earlier (a sound lead moves the next scene's sound, not its picture)."""
    if not R.get("v2") or si <= 0:
        return 0.0
    return lead_of(R["shots"][si])


def retime(R, durs, fps):
    """Shot lengths with the sound leads and smash quiets (format 2): the outgoing shot holds the lead / quiet
    longer; a speaking incoming shot is shorter by its line's shift (the line already runs at the cut), so the line
    still ends lead_in + voiced + tail after its own start. -> new list."""
    out = list(durs)
    if not R.get("v2"):
        return out
    for i in range(1, len(out)):
        s = R["shots"][i]
        L = lead_of(s)
        q = quiet_of(s)
        if L:
            out[i - 1] += L
            if s.get("speaker"):
                out[i] = max(.5, out[i] - audio_shift(R, i))
        if q:
            out[i - 1] += q
    return [round(d * fps) / fps for d in out]


def sfx_name(R, ty):
    dr = R["preset"].get("direction") if isinstance(R["preset"].get("direction"), dict) else {}
    m = dict(SFX_V2)
    if isinstance(dr.get("transition_sfx"), dict):
        m.update(dr["transition_sfx"])
    return m.get(ty)


def sfx_recipe(R, name):
    sfx = R["preset"].get("sfx") or {}
    if name in sfx:
        r = sfx[name]
        return dict(r) if isinstance(r, dict) else {"type": "file", "path": r}
    return dict(BUILTIN_SFX.get(name) or {"type": name})


def onset(a, frac=.1, sr=None):
    """Seconds from the start of a clip to its onset: the first 5 ms window whose RMS reaches frac x the clip's
    loudest window. sr: the clip's rate (default engine.SR)."""
    from . import SR
    SR = sr or SR
    n = max(1, int(.005 * SR))
    m = len(a) // n
    if m == 0:
        return 0.0
    e = np.sqrt(np.mean(np.asarray(a[:m * n], np.float64).reshape(m, n) ** 2, axis=1))
    k = int(np.argmax(e >= frac * e.max())) if e.max() > 0 else 0
    return k * n / SR


def midpoint(sp, fps):
    """Seconds from the cut to the middle of a whip-pan (the centre of its frames)."""
    a, b = split(sp.get("frames", 5))
    return (b - 1 - a) / 2 / fps          # frames -a .. b-1 around the cut frame 0: their centre


def sound_events(R, starts, durs, fps):
    """Transition sounds (format 2) -> [(at, name, recipe, kind, shot index)] in episode seconds. A whip's whoosh is
    placed so its onset lands on the whip's midpoint; a smash hit starts on the cut."""
    from . import audio
    out = []
    for i in range(len(R["shots"])):
        sp = into(R, i)
        if sp is None or i == 0 and sp["type"] != "whip-pan":
            continue
        ty = sp["type"]
        name = sp.get("sfx") if "sfx" in sp else sfx_name(R, ty)
        if not name:
            continue
        rec = sfx_recipe(R, name)
        cut = starts[i]
        if ty == "whip-pan":
            a = audio.synth(rec, R.get("bases"))
            at = cut + midpoint(sp, fps) - onset(a)
        elif ty == "smash-cut":
            a = audio.synth(rec, R.get("bases"))
            at = cut - onset(a)
        else:
            at = cut + float((R["preset"].get("transitions") or {}).get("sfx_offset", -.1))
        out.append((max(0.0, at), name, rec, ty, i))
    return out


def quiet_windows(R, starts):
    """Smash cuts: [(t0, t1)] episode seconds of the near silence before each cut."""
    out = []
    if not R.get("v2"):
        return out
    for i in range(1, len(R["shots"])):
        q = quiet_of(R["shots"][i])
        if q:
            out.append((max(0.0, starts[i] - q), starts[i]))
    return out


def duck(a, windows, sr, ramp=.04):
    """Multiply the mix by QUIET_GAIN inside each window (a short ramp in, none out: the hit is sudden)."""
    for t0, t1 in windows:
        i0, i1 = int(t0 * sr), int(t1 * sr)
        if i1 <= i0:
            continue
        g = np.full(i1 - i0, QUIET_GAIN, np.float32)
        r = min(len(g), int(ramp * sr))
        if r > 0:
            g[:r] = np.linspace(1.0, QUIET_GAIN, r, dtype=np.float32)
        a[i0:i1] *= g[:max(0, min(len(g), len(a) - i0))]
    return a


# ------------------------------------------------------------------ per-frame picture effects
def frame_fx(R, si, t, d, fps):
    """-> [fx] active on this frame: {kind: whip|wipe, side: out|in, u (0..1 across the transition), spec}."""
    out = []
    if not R.get("v2"):
        return out
    o = int(round(t * fps))
    nf = int(round(d * fps))
    for side, sp in (("in", into(R, si)), ("out", out_of(R, si))):
        if not sp or sp["type"] not in ("whip-pan", "object-wipe"):
            continue
        n = max(2, int(sp.get("frames", DEFAULTS[sp["type"]]["frames"])))
        a, b = split(n)
        if side == "in":                       # (the first shot's whip has only its second half: no shot before)
            if o >= b:
                continue
            rel = o
        else:
            k = nf - o
            if k > a or k < 1:
                continue
            rel = -k
        u = (rel + a + .5) / (a + b)
        out.append({"kind": "whip" if sp["type"] == "whip-pan" else "wipe", "side": side, "u": u, "n": a + b,
                    "spec": sp})
    return out


def whip_motion(fx, width):
    """-> (shift px, smear px) of a whip frame at output width: the outgoing picture accelerates away, the
    incoming one decelerates in from the other side. Smear = the distance travelled in one frame."""
    sp, u, n = fx["spec"], fx["u"], fx["n"]
    D = float(sp.get("dist", DEFAULTS["whip-pan"]["dist"])) * width
    sgn = 1.0 if sp.get("dir", "left") == "left" else -1.0
    if u < .5:
        x = sgn * D * (2 * u) ** 2
        v = 8 * D * u
    else:
        x = -sgn * D * (2 * (1 - u)) ** 2
        v = 8 * D * (1 - u)
    return x, v / n


def apply_whip(buf, shift, smear):
    """In place on a (h, w, 4) uint8 BGRA frame: shift it by `shift` px (mirrored at the edges) and smear it
    horizontally with a box of `smear` px (a 360-degree shutter on a fast pan)."""
    h, w = buf.shape[:2]
    L = max(1, int(round(smear)))
    s = int(round(shift))
    pad = min(abs(s) + L // 2 + 2, 4 * w)
    a = buf[..., :3].astype(np.float32)
    reps = 0
    ap = a
    while ap.shape[1] < w + 2 * pad:            # np.pad 'symmetric' needs pad <= width per step
        p_ = min(ap.shape[1], (w + 2 * pad - ap.shape[1] + 1) // 2 + 1)
        ap = np.pad(ap, ((0, 0), (p_, p_), (0, 0)), mode="symmetric")
        reps += p_
    off = reps - pad
    cs = np.zeros((h, ap.shape[1] + 1, 3), np.float32)
    np.cumsum(ap, axis=1, out=cs[:, 1:])
    x = np.arange(w) + reps - s - L // 2
    x = np.clip(x, 0, ap.shape[1] - L)
    out = (cs[:, x + L] - cs[:, x]) / L
    del off
    buf[..., :3] = np.clip(out + .5, 0, 255).astype(np.uint8)
    buf[..., 3] = 255


def post_frame(surf, R, si, t, d, fps, tel=None):
    """Whip-pan pixels on the finished scene (before captions). Records the transition state in tel["trfx"]."""
    fxs = frame_fx(R, si, t, d, fps)
    recs = []
    for fx in fxs:
        if fx["kind"] == "whip":
            from .shots import surface_array
            sh, sm = whip_motion(fx, surf.get_width())
            surf.flush()
            apply_whip(surface_array(surf), sh, sm)
            surf.mark_dirty()
            recs.append({"kind": "whip", "side": fx["side"], "u": round(fx["u"], 4), "shift": round(sh, 1),
                         "smear": round(sm, 1), "dir": fx["spec"].get("dir", "left"), "n": fx["n"]})
        else:
            recs.append({"kind": "wipe", "side": fx["side"], "u": round(fx["u"], 4), "n": fx["n"],
                         "object": fx["spec"].get("object", "person"),
                         "cover": round(wipe_cover(fx, R, si), 4)})
    if tel is not None and recs:
        tel["trfx"] = recs


# ------------------------------------------------------------------ object wipe
WIPE_COLOURS = {"person": ["3b4a6b", "6b3b3b", "2f5d50", "5a4a3a", "44415a", "7a5a2e"],
                "pillar": ["8a8478", "9a8f7f", "7d7468"], "dark": ["1c1a22"]}


def _wipe_geom(fx):
    """-> (centre x, width, speed per frame) of the wipe object in design units."""
    sp, u, n = fx["spec"], fx["u"], fx["n"]
    wo = WIPE_W * W
    travel = W + wo
    x = -wo / 2 + u * travel
    if sp.get("dir", "right") == "left":
        x = W - x
    return x, wo, travel / n


def _wipe_colour(fx, R, si):
    sp = fx["spec"]
    if sp.get("colour"):
        return str(sp["colour"]).lstrip("#")
    ob = sp.get("object", "person")
    pal = WIPE_COLOURS.get(ob, WIPE_COLOURS["person"])
    cut = si if fx["side"] == "in" else si + 1
    sid = R["shots"][min(cut, len(R["shots"]) - 1)]["id"]
    return pal[zlib.crc32(str(sid).encode()) % len(pal)]


def _wipe_shape(c, ob, x0, x1):
    """The object's outline in design units (x0..x1 wide, the full frame height and more)."""
    if ob == "person":
        r = 210.0
        top, bot = -90.0, H + 90.0
        c.new_sub_path()
        c.arc(x0 + r, top + r, r, math.pi, 1.5 * math.pi)
        c.arc(x1 - r, top + r, r, 1.5 * math.pi, 2 * math.pi)
        c.line_to(x1, bot); c.line_to(x0, bot); c.close_path()
    else:
        c.rectangle(x0, -90.0, x1 - x0, H + 180.0)


def draw_wipe(c, fx, R, si):
    """Draw the wipe object (design space): a near-lens passer-by's back / a pillar, flat colours, its edges
    smeared along the motion (several offset copies)."""
    ob = fx["spec"].get("object", "person")
    x, wo, v = _wipe_geom(fx)
    col = _wipe_colour(fx, R, si)
    base = _rgb(col)
    dark = tuple(max(0.0, ch * .72) for ch in base)
    deep = tuple(max(0.0, ch * .55) for ch in base)
    lead = 1.0 if fx["spec"].get("dir", "right") == "right" else -1.0
    K = 5
    spread = .35 * v
    for k in range(K):
        off = (k / (K - 1) - .5) * spread
        x0, x1 = x - wo / 2 + off, x + wo / 2 + off
        alpha = .62
        c.save()
        c.push_group()
        _wipe_shape(c, ob, x0, x1)
        c.set_source_rgb(*base); c.fill_preserve()
        c.clip()
        if ob == "person":
            # a passer-by's back right at the lens: a checked shirt (the shadow side away from the light), the yoke
            # seam, the collar and the back of the neck at the top, the arm hanging at the leading side
            for k2, xx in enumerate(np.arange(x0 + 40, x1, 96.0)):
                c.rectangle(xx, -100, 26 if k2 % 2 else 12, H + 200)
                c.set_source_rgba(*deep, .35); c.fill()
            for k2, yy in enumerate(np.arange(60.0, H + 100, 112.0)):
                c.rectangle(x0, yy, wo, 22 if k2 % 2 else 10)
                c.set_source_rgba(*deep, .28); c.fill()
            sx = x if lead > 0 else x - wo * .5
            c.rectangle(sx, -100, wo * .5, H + 200)
            c.set_source_rgba(*deep, .35); c.fill()
            ax = x1 - wo * .2 if lead > 0 else x0
            c.rectangle(ax, 170.0, wo * .2, H)
            c.set_source_rgb(*dark); c.fill()
            c.set_line_width(9.0); c.set_source_rgb(*deep)
            c.move_to(ax + (0 if lead > 0 else wo * .2), 170.0); c.line_to(ax + (0 if lead > 0 else wo * .2), H + 90)
            c.stroke()
            c.move_to(x0 + 60, 250.0); c.curve_to(x - 200, 300.0, x + 200, 300.0, x1 - 60, 250.0)   # yoke
            c.stroke()
            nx = x - lead * wo * .08
            c.save(); c.translate(nx, -40.0); c.scale(1.0, .55)
            c.arc(0, 0, 230, 0, math.pi); c.restore()
            c.set_source_rgb(*_rgb("8a5a3c")); c.fill()                                       # the neck
            c.save(); c.translate(nx, -130.0); c.scale(1.0, .5)
            c.arc(0, 0, 250, 0, math.pi); c.restore()
            c.set_source_rgb(*_rgb("1b1512")); c.fill()                                       # hair line
            c.save(); c.translate(nx, -10.0); c.scale(1.0, .42)
            c.arc(0, 0, 300, 0, math.pi); c.restore()
            c.set_line_width(46.0); c.set_source_rgb(*dark); c.stroke()                       # collar
        elif ob == "pillar":
            c.set_line_width(14.0); c.set_source_rgb(*dark)
            for fxp in (.18, .5, .82):
                xx = x0 + wo * fxp
                c.move_to(xx, -100); c.line_to(xx, H + 100); c.stroke()
            c.rectangle(x0, H * .86, wo, H * .2); c.set_source_rgb(*deep); c.fill()
        c.pop_group_to_source()
        c.paint_with_alpha(alpha)
        c.restore()


def _rgb(hx):
    hx = hx.lstrip("#")
    return tuple(int(hx[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def wipe_cover(fx, R, si, w=90, h=160):
    """Share of the frame the wipe object covers (alpha > 0.5), rasterised small."""
    s = cairo.ImageSurface(cairo.FORMAT_A8, w, h)
    c = cairo.Context(s)
    c.scale(w / W, h / H)
    draw_wipe(c, fx, R, si)
    s.flush()
    stride = s.get_stride()
    a = np.ndarray((h, stride), np.uint8, s.get_data())[:, :w]
    return float((a > 127).mean())


def wipe_layers(R, si, t, d, fps, base_M):
    """Scene layers (kind 'wipe') for an object wipe on this frame, drawn frame-anchored with base_M (the context's
    device scale, plus a match cut's reframing). They go in the matte pass (the coverage gate)."""
    out = []
    for fx in frame_fx(R, si, t, d, fps):
        if fx["kind"] != "wipe":
            continue

        def draw(cc, fx=fx, M=base_M):
            cc.save(); cc.set_matrix(M)
            draw_wipe(cc, fx, R, si)
            cc.restore()
        out.append(("wipe", f"{fx['spec'].get('object', 'person')}", draw))
    return out


# ------------------------------------------------------------------ fade to black
def fade_alpha(R, si, t, d, fps):
    """Format-2 fade-black: black's alpha on this frame (a fade in at the start, a fade out at the end that is
    fully black on the last frame)."""
    a = 0.0
    sp = into(R, si)
    if sp and sp["type"] == "fade-black":
        du = float(sp.get("in", .3))
        if t < du:
            a = max(a, 1 - t / du)
    sp = out_of(R, si)
    if sp and sp["type"] == "fade-black":
        du = float(sp.get("out", .3))
        last = d - 1.0 / fps
        if t > last - du:
            a = max(a, min(1.0, (t - (last - du)) / max(du, 1e-6)))
    return a


# ------------------------------------------------------------------ match cut
def _anchor_box(R, j, t, d, who, part):
    from . import shots as shots_mod
    probe = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    c = cairo.Context(probe)
    tel = {"_scale": 1.0, "_size": (W, H)}
    shots_mod.build_scene(c, R, j, t, d, 0.0, tel)
    chars = tel.get("chars") or []
    if who is None:
        foc = (tel.get("cam") or {}).get("focus") or []
        if foc and isinstance(foc[0], str):
            who = foc[0]
        else:
            who = R["shots"][j].get("speaker") or (chars[0]["id"] if chars else None)
    for ch in chars:
        if ch["id"] == who and not ch.get("absent"):
            b = ch.get("body" if part == "body" else "face")
            if b:
                return who, b
    return who, None


MATCH_SAMPLES = 16          # frames of the reframed shot probed for the faces the reframing must keep safe


def _safe_box():
    from .telemetry import SAFE_BOX_FRAC
    return (SAFE_BOX_FRAC[0] * W, SAFE_BOX_FRAC[1] * H, SAFE_BOX_FRAC[2] * W, SAFE_BOX_FRAC[3] * H)


def _face_extent(R, j, d, fps):
    """Union of the screen face boxes (design px) that sit inside the platform safe box in shot j, over
    MATCH_SAMPLES frames spread across the shot, or None. Faces already outside (framed off on purpose, a back,
    an entrance) are not the reframing's to keep."""
    from . import shots as shots_mod
    sb = _safe_box()
    n = max(1, int(round(d * fps)))
    ext = None
    for k in range(MATCH_SAMPLES):
        f = min(n - 1, int(round(k * (n - 1) / max(1, MATCH_SAMPLES - 1))))
        probe = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
        tel = {"_scale": 1.0, "_size": (W, H)}
        shots_mod.build_scene(cairo.Context(probe), R, j, f / fps, d, 0.0, tel)
        for ch in tel.get("chars") or []:
            b = ch.get("face")
            if not b or ch.get("absent") or ch.get("offscreen") or ch.get("back") or ch.get("enter"):
                continue
            if ch.get("opacity", 1) <= 0.05:
                continue
            if b[0] < sb[0] or b[1] < sb[1] or b[2] > sb[2] or b[3] > sb[3]:
                continue
            ext = list(b) if ext is None else [min(ext[0], b[0]), min(ext[1], b[1]),
                                               max(ext[2], b[2]), max(ext[3], b[3])]
    if ext is not None:              # the cower / shake jitter between the probed frames
        m = .01 * W
        ext = [max(sb[0], ext[0] - m), max(sb[1], ext[1] - m), min(sb[2], ext[2] + m), min(sb[3], ext[3] + m)]
    return ext


def _shot_durs(R):
    if R.get("_durs"):
        return R["_durs"]
    from . import render
    return render.preview_lengths(R)


def match(R, si):
    """-> {"A": matrix or None, "B": matrix or None, info} for a match cut into shot si (cached); None otherwise.
    The incoming shot (B) is reframed with a constant zoom >= 1 about its anchor so the anchor lands on the
    outgoing anchor's centre and size; when B's anchor is the bigger one the outgoing shot (A) is zoomed instead,
    and the other side is used when it lines up clearly better (faces must stay in the platform safe box).
    The zoom stays <= MATCH_MAX and the reframed picture still covers the frame (the anchor may then miss by a
    little: the gate measures it)."""
    if not R.get("v2") or si <= 0 or si >= len(R["shots"]):
        return None
    cache = R.setdefault("_match", {})
    if si in cache:
        return cache[si]
    sp = into(R, si)
    if not sp or sp["type"] != "match-cut":
        cache[si] = None
        return None
    cache[si] = None                 # no recursion while the anchors are measured
    durs = _shot_durs(R)
    fps = R["out"].fps if R.get("out") else 30
    part = sp.get("part", "face")
    dA, dB = durs[si - 1], durs[si]
    R["_match_off"] = True
    try:
        wa, ba = _anchor_box(R, si - 1, max(0.0, dA - 1.0 / fps), dA, sp.get("from"), part)
        wb, bb = _anchor_box(R, si, 0.0, dB, sp.get("to"), part)
    finally:
        R.pop("_match_off", None)
    if ba is None or bb is None:
        res = {"A": None, "B": None, "from": wa, "to": wb, "error": "anchor not on screen"}
        cache[si] = res
        return res
    ca = ((ba[0] + ba[2]) / 2, (ba[1] + ba[3]) / 2)
    cb = ((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2)
    ha, hb = max(1.0, ba[3] - ba[1]), max(1.0, bb[3] - bb[1])
    res = {"A": None, "B": None, "from": wa, "to": wb}
    R["_match_off"] = True
    try:
        mb, missb = _reframe(cb, ca, ha / hb, _face_extent(R, si, dB, fps))
        ma, missa = _reframe(ca, cb, hb / ha, _face_extent(R, si - 1, dA, fps))
    finally:
        R.pop("_match_off", None)
    # the side with the smaller anchor is zoomed by default; the other side wins when it lines up clearly better
    first, other = (("B", mb, missb), ("A", ma, missa)) if ha >= hb else (("A", ma, missa), ("B", mb, missb))
    pick = other if other[2] < first[2] - 1.0 else first
    if pick[1] != (1.0, 0.0, 0.0, 1.0, 0.0, 0.0):
        res[pick[0]] = pick[1]
    res["miss_px"] = round(pick[2], 1)
    cache[si] = res
    return res


def _reframe(src, dst, s, keep=None):
    """-> (matrix, miss px): zoom z and shift (tx, ty) that move src to dst, as the matrix (z, 0, 0, z, tx, ty).
    Hard limits first: the frame stays covered and the faces in `keep` (their union box, design px) stay inside
    the platform safe box. Within them the anchors line up as well as they can: z starts at s (clamped to
    1..MATCH_MAX) and may grow up to 15 % (the gate's size ratio) when a bigger zoom lets the shift fit; when no
    zoom keeps the faces safe the reframing falls back to the identity."""
    s0 = max(1.0, min(MATCH_MAX, s))
    sb = _safe_box()

    def solve(z):
        lo = [W - z * W, H - z * H]
        hi = [0.0, 0.0]
        if keep is not None:
            for a in (0, 1):
                lo[a] = max(lo[a], sb[a] - z * keep[a])
                hi[a] = min(hi[a], sb[a + 2] - z * keep[a + 2])
        if lo[0] > hi[0] + 1e-9 or lo[1] > hi[1] + 1e-9:
            return None
        t = [min(hi[a], max(lo[a], dst[a] - z * src[a])) for a in (0, 1)]
        miss = math.hypot(z * src[0] + t[0] - dst[0], z * src[1] + t[1] - dst[1])
        return miss, t
    best = None
    top = min(MATCH_MAX, s0 * 1.15)
    z = s0
    while True:
        r = solve(z)
        if r is not None and (best is None or r[0] < best[0] - .5):
            best = (r[0], z, r[1])
        if (r is not None and r[0] <= .5) or z >= top - 1e-9:
            break
        z = min(top, z + .005)
    if best is None:                  # even s0 pushes a face out: shrink toward no reframing
        z = s0
        while z > 1.0 and best is None:
            z = max(1.0, z - .005)
            r = solve(z)
            if r is not None:
                best = (r[0], z, r[1])
    if best is None:
        return (1.0, 0.0, 0.0, 1.0, 0.0, 0.0), math.hypot(src[0] - dst[0], src[1] - dst[1])
    miss, z, (tx, ty) = best
    return (z, 0.0, 0.0, z, tx, ty), miss


def match_matrix(R, si):
    """The constant reframing of shot si (design space) from the match cuts into and out of it, or None."""
    if not R.get("v2") or R.get("_match_off"):
        return None
    m = match(R, si)
    if m and m.get("B"):
        return m["B"]
    m2 = match(R, si + 1) if si + 1 < len(R["shots"]) else None
    if m2 and m2.get("A"):
        return m2["A"]
    return None


# ------------------------------------------------------------------ schema
def check(where, v, fmt2, errs, warns):
    """Validate a transition value."""
    from . import shots as shots_mod
    ty = type_of(v)
    if isinstance(v, dict) and not fmt2:
        errs.append(f"{where}: transition {{type: ...}} needs format: 2")
        return
    if ty not in shots_mod.TRANSITIONS:
        errs.append(f"{where}: unknown transition '{ty}' (allowed: {', '.join(shots_mod.TRANSITIONS)})")
        return
    if ty in V2_TRANSITIONS and not fmt2:
        errs.append(f"{where}: transition {ty} needs format: 2")
        return
    if fmt2 and ty in AVOID:
        warns.append(f"{where}: transition {ty}: the skill says avoid star wipes, spins and random effects "
                     f"(use cut, whip-pan, match-cut, object-wipe, sound-lead, smash-cut or fade-black)")
    if not isinstance(v, dict):
        return
    for k in v:
        if k not in KEYS:
            warns.append(f"{where}: transition: unknown key '{k}' (ignored)")
    fr = v.get("frames")
    if fr is not None:
        if isinstance(fr, bool) or not isinstance(fr, int) or fr < 2 or fr > 30:
            errs.append(f"{where}: transition frames must be a whole number 2-30")
        elif ty == "whip-pan" and not 4 <= fr <= 6:
            warns.append(f"{where}: whip-pan frames {fr} is outside the skill's 4-6")
    if v.get("dir") is not None and v["dir"] not in ("left", "right"):
        errs.append(f"{where}: transition dir must be left or right")
    if v.get("object") is not None and v["object"] not in WIPE_OBJECTS:
        errs.append(f"{where}: object-wipe object must be one of {', '.join(WIPE_OBJECTS)}")
    if v.get("part") is not None and v["part"] not in MATCH_PARTS:
        errs.append(f"{where}: match-cut part must be one of {', '.join(MATCH_PARTS)}")
    for k, hi in (("lead", 1.5), ("quiet", 2.0), ("dist", 2.0)):
        x = v.get(k)
        if x is not None and (isinstance(x, bool) or not isinstance(x, (int, float)) or not 0 <= x <= hi):
            errs.append(f"{where}: transition {k} must be a number 0-{hi:g}")
    if v.get("lead") and ty not in LEAD_TYPES:
        warns.append(f"{where}: transition {ty} ignores lead (use sound-lead, cut, match-cut, object-wipe or "
                     f"fade-black)")
    if ty == "smash-cut" and isinstance(v.get("quiet"), (int, float)) and not .4 <= v["quiet"] <= 1.0:
        warns.append(f"{where}: smash-cut quiet {v['quiet']} s is outside the skill's 0.4-1 s pause")
