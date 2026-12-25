"""Per-frame telemetry: what is where on screen, written next to the MP4 as `<video>.direction.json`.

The format is renderer-independent (pixels of the output frame), so the direction checker can read telemetry
from this engine or from any other renderer that writes the same file.

File layout (version 1):
    {"version": 1, "renderer": "...", "renderer_version": "3", "format": 1|2, "episode": id, "genre": ...,
     "width": 1080, "height": 1920, "fps": 30, "design": [720, 1280], "scale": 1.5, "frames_total": N,
     "duration": s, "safe_box": [x0, y0, x1, y1] (output px, docs/PLATFORM_SPECS.md),
     "shots": [{"id", "index", "start_frame", "frames", "type", "camera", "transition", "speaker",
                "zoom_punch", "size", "angle", "framing": camera|staged|legacy, "focus"}],
     "frames": [ per-frame record ],
     "matte": {"file", "scale", "every", "legend": {"1": "char:bunty#0", ...}}  (only with the matte pass)}

Per-frame record (boxes are [x0, y0, x1, y1] in output pixels, rounded to 0.1 px):
    {"f": frame, "s": shot index, "t": seconds into the shot,
     "cam": {"zoom": z, "punch": z_punch, "cx": x, "cy": y, "roll": rad, "move": name},
            (cx, cy) = the design-space point at the centre of the frame; zoom includes the punch
     "chars": [{"id", "i" (cast index), "face", "face_layout", "body", "hands": [...], "feet": [...],
                "mood", "gesture", "look": [dx, dy], "mouth", "talk", "enter": bool (enter/exit running),
                format 2 also: "ground": y of the feet line, "floor": y of the location's stand line under the
                character or null (no floor / opted out), "facing" (body turn f, -1..1), "ht" (head turn,
                -1..1: the head leads or looks away from the body; walk_gate.head_turn checks its rate),
                "height" (YAML), and "rig" (S4, see rig_out):
                {"k": output px per rig unit, "ground": y, "sole": [y right foot, y left foot] (the sole's lowest
                ink edge; [] for a hovering ghost), "air": both feet off the ground, "crouch": knee bend 0..1,
                "head": [x, y] head centre,
                "crown": y top of the skull, "j": {joint: [[x, y] right, [x, y] left] or [[x, y]]} for pelvis,
                chest, neck, shoulder, elbow, hand, hip, knee, ankle, "bones": {upper, fore, thigh, shin: px},
                "aw": [[x, y] right ankle, [x, y] left] in the character's world (design units, before the camera),
                "wpx": output px per design unit},
                S6 walkers also "walk": {x, dx, speed (design units/s), phase, moving, walking, mode, T (s per step),
                L (design units per step), planted: [R, L], foot_x: [R, L] design x of the ankles, wpx, and in a
                track shot floor_gap: [R, L] screen x of each ankle's ground point through the character's layer
                minus through the floor layer (constant while the foot is planted: it keeps its place on the floor)}}],
     "objs": [{"id", "kind": "prop"|"held"|"placed", "box", "holder": who|null}],
             (Props stage: "placed" = an item the shot set on the location, also "on" (its surface piece or null),
             "seen" (share of its box in the frame, clear of the fg layer and the faces) and "why" (framing
             .frame_placed: clear / cheated / partial / feet-visible / off-side / no-room)),
     "set": [{"id", "kind": "fan"|"lota", "avoid": "face"|"figure", "pane", "box" (screen px), "cheat" (design units
             the camera moved it sideways for this shot), "hidden": true + "why" (left out of the shot)}]
             (format-2 camera shots on a redrawn location, S7: set pieces the camera keeps clear of faces / figures),
     "set_lines": [{"id": "cornice"|"dado"|"skirting", "pane", "e0" / "e1": [x0, y0, x1, y1] screen px along the
             top / bottom edge of the drawn line, "cheat_y" (design units the set was moved up / down for this
             close shot), "why": "cheated"|"feet-visible"|"no-room"}] (S7: strong lines kept off big faces),
     "layers": ["bg", "props-back", "mg", "props-front"], "fx": [effect names], "caption": bool,
     "tr": [transition in or null, transition out or null],
     "events": [{"type": "footstep", "who", "i", "foot": "R"|"L", "t" (exact shot time), "settle", "x", "y"}]
               (S6: footfalls of walkers in this frame; the file header repeats all of them with their frame "f"),
     format-2 track shots: cam.track = {"who", "i", "dx" (walker's design offset from its mark), "lam",
               "px_per_unit", "layers": {far|wall|fan: {"shift": px since the mark, "factor": depth factor}}}}

`face_layout` is the face box at the character's place in the layout: head ellipse x scale at the cast position,
without the camera (zoom punch, moves, shake) and without acting jitter/bob. The skill-gap baseline numbers
(docs/SKILL_GAP_ANALYSIS.md) were measured this way.
"""
import json
import math
from pathlib import Path

from . import W, H

VERSION = 1
# docs/PLATFORM_SPECS.md safe box at 1080x1920 (x 65-950, y 269-1248), as fractions of the frame
SAFE_BOX_FRAC = (65 / 1080, 269 / 1920, 950 / 1080, 1248 / 1920)
# skill §1: faces between 12 % and 75 % of the height, away from the right edge (88 %, gap analysis proposal).
# The skill puts no limit on the left edge.
SKILL_ZONE_FRAC = (-1e6, 0.12, 0.88, 0.75)


def r1(v):
    return round(float(v), 1)


def box_r(b):
    return [r1(b[0]), r1(b[1]), r1(b[2]), r1(b[3])]


def rig_out(m, r):
    """Rig record in design space (stage2.anchors_for "rig") -> output px through the camera matrix m."""
    def p(pt):
        x, y = m.transform_point(*pt)
        return [r1(x), r1(y)]
    sc = math.hypot(m.xx, m.yx)
    jn = r["joints"]
    gx = jn["pelvis"][0][0] if "pelvis" in jn else r["head"][0]
    sx = [a[0] for a in jn["ankle"]] if "ankle" in jn else [gx] * len(r["sole"])
    extra = {}
    if abs(m.yx) > 1e-6:
        # a rolled camera (dutch angle): the ground line is tilted on screen, so each sole is compared with the
        # ground line at its own x
        extra["sole_ground"] = [r1(m.transform_point(x, r["ground"])[1]) for x in sx]
    if "ankle" in jn:
        # S6: the ankles in the character's own world (design units, before any camera), and the output px per
        # design unit: a planted foot keeps its world point, so |change| x wpx is its slide in px per frame
        extra["aw"] = [[round(float(a[0]), 2), round(float(a[1]), 2)] for a in jn["ankle"]]
        extra["wpx"] = round(sc, 5)
    if r.get("arm_fs"):
        extra["arm_fs"] = r["arm_fs"]
    if r.get("arm_fs_u"):
        extra["arm_fs_u"] = r["arm_fs_u"]
    if r.get("leg_fs"):
        extra["leg_fs"] = r["leg_fs"]
    if r.get("band_k"):
        extra["band_k"] = r["band_k"]
    if r.get("band_k_cu"):
        extra["band_k_cu"] = r["band_k_cu"]     # a realistic figure's close-up band showing a held item
    if r.get("scroll"):
        # G15: the open scroll in output px (text em size, hand-to-roller grip distance)
        q = r["scroll"]
        kp = r["k"] * sc
        extra["scroll"] = {"u": q["u"], "lines": q["lines"], "text_px": r1(q["text"] * kp), "grip_px": round(q["grip"] * kp, 2)}
    return {**extra, "k": round(r["k"] * sc, 4), "ground": r1(m.transform_point(gx, r["ground"])[1]),
            "sole": [r1(m.transform_point(x, v)[1]) for x, v in zip(sx, r["sole"])], "air": bool(r["air"]),
            "crouch": round(float(r.get("crouch", 0.0)), 3),
            "head": p(r["head"]), "crown": r1(m.transform_point(gx, r["crown"])[1]),
            "j": {n: [p(q) for q in v] for n, v in r["joints"].items()},
            "bones": {n: r1(v * sc) for n, v in r["bones"].items()}}


def device_box(c, box):
    """Character/user-space box -> device box through the context's current matrix (4 corners)."""
    x0, y0, x1, y1 = box
    pts = [c.user_to_device(x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def matrix_box(m, box):
    x0, y0, x1, y1 = box
    pts = [m.transform_point(x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


def camera_record(m, scale, out_w, out_h, punch=1.0, move="static"):
    """Camera from the user->device matrix m (design space -> output px) at the start of the scene."""
    xx, yx = m.xx / scale, m.yx / scale
    zoom = math.hypot(xx, yx)
    roll = math.atan2(yx, xx)
    inv = type(m)(*m)          # copy
    inv.invert()
    cx, cy = inv.transform_point(out_w / 2, out_h / 2)
    return {"zoom": round(zoom, 4), "punch": round(float(punch), 4), "cx": r1(cx), "cy": r1(cy),
            "roll": round(roll, 4), "move": move}


def header(R, spec, durs, starts=None):
    ep = R["ep"]
    fps = spec.fps
    shots, f0 = [], 0
    for i, (s, d) in enumerate(zip(R["shots"], durs)):
        n = int(round(d * fps))
        cam = s.get("camera", "static")
        shots.append({"id": s["id"], "index": i, "start_frame": f0, "frames": n, "type": s.get("type"),
                      "camera": cam if isinstance(cam, str) else (cam or {}).get("move", "static"),
                      "transition": s.get("transition"), "speaker": s.get("speaker"),
                      "zoom_punch": bool(s.get("zoom_punch", True))})
        sg = s.get("_seg")
        if sg:                                 # B1 cut planner: a piece of a cut shot
            shots[-1].update(cut_of=sg["of"], piece=sg["k"], pieces=sg["n"], piece_kind=sg["kind"],
                             piece_t0=round(float(sg["t0"]), 4))
        if s.get("beat") is not None:          # S17: story beat and planned time (checklist punchline / ending)
            shots[-1]["beat"] = s.get("beat")
        if s.get("time") is not None:
            shots[-1]["time"] = str(s.get("time"))
        # S5 shot grammar: size and angle (format 1 and staged format-2 shots: the old type's alias)
        from . import framing
        fs = framing.spec(s)
        v2 = bool(R.get("v2"))
        shots[-1].update(size=fs["size"], angle=fs["angle"],
                         framing=(fs["framing"] if v2 else "legacy"),
                         focus=s.get("focus") if isinstance(s.get("focus"), (str, list)) else
                         (s.get("focus") or {}).get("who") if isinstance(s.get("focus"), dict) else None)
        if v2 and fs["framing"] == "camera":
            shots[-1]["zoom_punch"] = s.get("zoom_punch") is True
        ey = (R.get("eyeline") or {}).get("shots")
        if v2 and ey and i < len(ey):     # S7 scene geography: scene, left-to-right order, deliberate crossing
            shots[-1].update(scene=ey[i]["scene"], sides=list(ey[i]["seq"]), cross=bool(ey[i]["cross"]),
                             addressee=ey[i].get("addressee"))
        if v2:
            # S13/S14: the move's full spec and timing, the transition into the shot, the sound lead
            from . import camera as cam_mod, transitions as trn
            csp = cam_mod.parse(cam)
            st = cam_mod.line_steps(R, s)
            if st is not None:          # B1 (cut planner on): a line revealing page pushes in a step per line
                csp = cam_mod.with_craft(csp, {"steps": st})
            shots[-1]["camera_spec"] = {k: v for k, v in csp.items() if v is not None}
            if sg:      # B1: a piece's move runs on the original shot's clock (times in the piece's own seconds)
                shots[-1]["camera_timing"] = {k: round(float(v) - (float(sg["t0"]) if k in ("start", "end") else 0.0), 4) for k, v in
                                              cam_mod.timing(csp, float(sg["D"]), fps).items()}
            else:
                shots[-1]["camera_timing"] = {k: round(float(v), 4) for k, v in cam_mod.timing(csp, d, fps).items()}
            shots[-1]["zoom_punch"] = s.get("zoom_punch") is True
            tin = trn.into(R, i)
            shots[-1]["transition"] = tin["type"] if tin else ("cut" if i else None)
            shots[-1]["transition_spec"] = tin
            shots[-1]["audio_shift"] = round(trn.audio_shift(R, i), 4)
            shots[-1]["location"] = s.get("background")
            if s.get("grade") is not None:
                shots[-1]["grade"] = s.get("grade")
        f0 += n
    sx0, sy0, sx1, sy1 = SAFE_BOX_FRAC
    extra = {}
    if R.get("v2"):
        # G9: the locations the episode uses (kind, layers, details, life, warnings) and fallbacks applied
        from . import locations
        used = sorted({s.get("background") for s in R["shots"] if s.get("background")})
        extra["locations"] = {"used": {lid: locations.describe(lid) or {"id": lid, "kind": "legacy"} for lid in used},
                              "warnings": list(R.get("loc_warnings") or [])}
    if R.get("v2") and R["ep"].get("end"):
        extra["end"] = R["ep"].get("end")
    if R.get("v2") and R.get("rev") is not None:
        extra["engine_rev"] = R["rev"]          # engine/compat.py: the rules this reel was rendered with
    if R.get("v2") and R.get("loop") is not None:
        extra["loop"] = R["loop"]         # S7: the loop set-up the last shot took from shot 1 (craft_version 2)
    return {**extra, "version": VERSION, "renderer": "reel_studio.engine", "renderer_version": None,
            "format": int(ep.get("format", 1) or 1), "episode": ep["id"], "genre": ep.get("genre"),
            "width": spec.width, "height": spec.height, "fps": fps, "design": [W, H], "scale": spec.scale,
            "frames_total": f0, "duration": round(f0 / fps, 4),
            "safe_box": [sx0 * spec.width, sy0 * spec.height, sx1 * spec.width, sy1 * spec.height],
            "shots": shots, "frames": []}


def sidecar_path(out_mp4):
    """videos/x.mp4 -> videos/x.direction.json ; a temporary x.part.mp4 gets the final name x.direction.json."""
    p = Path(out_mp4)
    stem = p.stem[:-5] if p.stem.endswith(".part") else p.stem
    return p.with_name(stem + ".direction.json")


def write(path, data):
    Path(path).write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    return str(path)


def load(path):
    p = Path(path)
    if p.suffix == ".mp4":
        p = sidecar_path(p)
    return json.loads(p.read_text(encoding="utf-8"))
