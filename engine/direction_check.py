"""Direction checker (video-direction skill §17): automatic checks on an episode, its telemetry and its video.

    report = check(episode, video=None, telemetry=None, root=ROOT)
    python tools/direction_check.py EPISODE [--video V] [--telemetry T] [--json OUT]

Telemetry comes from the render's sidecar (`<video>.direction.json`). Without one, a dry run builds it from the
episode (the same scene code, nothing drawn): layout, camera and character boxes, but no prop boxes. Without a
video, the pixel, format and loudness checks report "not-checked". The skill's last checklist line says to state
what could not be checked, so every item of §17 is listed, with the stage that will automate it.

Status values: pass | warn | fail | info | manual | not-checked.
Thresholds come from DEFAULT_DIRECTION (the skill's own numbers) merged with presets/<genre>.yaml `direction:`.
"""
import re
import subprocess
from pathlib import Path

import cairo
import numpy as np

from . import ROOT, W, H
from . import output as output_mod, telemetry as tel_mod, metrics

DEFAULT_DIRECTION = {
    "punch_share": 0.30,            # §5: punch-ins on at most this share of shots
    "safe_zone_frames": 3,          # a face may leave the zone for at most this many frames
    "frame1_motion": 1.5,           # §2: mean abs diff (0-255) frame 0 -> 2 at 270x480 grey
    "still_window_s": 1.0,          # §3: something visible changes at least every second
    "still_diff": 0.25,             # mean abs diff below which two frames count as identical
    "lufs": -14.0, "lufs_tol": 1.0, "true_peak": -1.5,
}

# §17 items that later stages automate (id, question, stage)
PENDING = [
    ("neighbour_shots", "Every shot different from the one before (size/angle, SSIM across the cut)", "S5"),
    ("eyelines", "Characters look at each other and keep their sides (180-degree rule)", "S7"),
    ("layers", "Location, background life and foreground present", "S12"),
    ("contact", "Hands and objects actually touch; feet do not slide", "S6/S8/S9"),
    ("emotion", "Emotion shows without dialogue (acting channels change together)", "S10"),
    ("punchline", "Punchline or scare preceded by a pause and followed by a reaction", "S13/S16"),
    ("ending", "Ending makes the viewer want the next part (cliffhanger beat, ends <= 1 s after last event)", "S17"),
    ("voice_loudest", "Voice at least 6 LU above music and effects", "S16"),
]
MANUAL = [("watched", "Watch the full video with sound, then check the frame strip (a person must tick this)")]


def _item(cid, title, status, value=None, detail="", items=None):
    return {"id": cid, "title": title, "status": status, "value": value, "detail": detail, "items": items or []}


def direction_settings(preset):
    d = dict(DEFAULT_DIRECTION)
    if isinstance(preset, dict) and isinstance(preset.get("direction"), dict):
        d.update(preset["direction"])
    return d


# ------------------------------------------------------------------ telemetry without rendering
def dry_telemetry(episode, root=ROOT, durs=None, fps=None, resolution=None):
    """Telemetry from the scene code without drawing pixels. durs: shot lengths (s); default = preview lengths
    (dialogue length estimate), as used for previews before any audio exists."""
    from . import render, shots as shots_mod
    R = render.prepare(episode, root, fps, resolution)
    spec = R["out"]
    durs = list(durs) if durs is not None else render.preview_lengths(R)
    data = tel_mod.header(R, spec, durs)
    data["renderer_version"] = render.RENDERER_VERSION
    data["dry_run"] = True
    surf = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
    n = 0
    for i, d in enumerate(durs):
        for f in range(int(round(d * spec.fps))):
            t = f / spec.fps
            c = cairo.Context(surf)
            c.scale(spec.scale, spec.scale)
            rec = {"_scale": spec.scale, "_size": (spec.width, spec.height)}
            m = .5 if R["shots"][i].get("speaker") else 0.0
            shots_mod.build_scene(c, R, i, t, d, m, rec)
            data["frames"].append(render._clean_record(rec, i, t, n))
            n += 1
    return data


# ------------------------------------------------------------------ checks
def _zone_px(frac, w, h):
    return (frac[0] * w, frac[1] * h, frac[2] * w, frac[3] * h)


def _outside(b, z):
    return b[0] < z[0] - .5 or b[1] < z[1] - .5 or b[2] > z[2] + .5 or b[3] > z[3] + .5


def faces_out_of_zone(tel, zone_frac, key="face", max_frames=3, skip_entering=False):
    """-> {(shot_index, who): frames_out} for faces whose box leaves the zone for more than max_frames frames."""
    w, h = tel["width"], tel["height"]
    z = _zone_px(zone_frac, w, h)
    counts = {}
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            if skip_entering and ch.get("enter"):
                continue
            if ch.get("opacity", 1) <= 0.05:
                continue
            if _outside(ch[key], z):
                counts.setdefault((fr["s"], ch["id"]), set()).add(fr["f"])
    return {k: len(v) for k, v in counts.items() if len(v) > max_frames}


def check_safe_zone_skill(tel, ds):
    """Baseline measure of the gap analysis: skill zone (face top >= 12 % H, bottom <= 75 % H, right <= 88 % W)
    on layout boxes (camera removed), faces out for more than 3 frames."""
    bad = faces_out_of_zone(tel, tel_mod.SKILL_ZONE_FRAC, "face_layout", int(ds["safe_zone_frames"]))
    shots = sorted({s for s, _ in bad})
    items = [{"shot": tel["shots"][s]["id"], "who": who, "frames": n} for (s, who), n in sorted(bad.items())]
    st = "pass" if not bad else "fail"
    return _item("safe_zone_skill", "Faces inside 12-75 % of the height, right edge <= 88 % (layout, skill §1)", st,
                 {"faces": len(bad), "shots": len(shots), "of_shots": len(tel["shots"])},
                 f"{len(bad)} face(s) out of the zone in {len(shots)} of {len(tel['shots'])} shots", items)


def check_safe_zone_platform(tel, ds):
    """PLATFORM_SPECS safe box (x 65-950, y 269-1248 at 1080x1920) on screen boxes (camera applied), except
    while an enter/exit move is running."""
    bad = faces_out_of_zone(tel, tel_mod.SAFE_BOX_FRAC, "face", int(ds["safe_zone_frames"]), skip_entering=True)
    shots = sorted({s for s, _ in bad})
    items = [{"shot": tel["shots"][s]["id"], "who": who, "frames": n} for (s, who), n in sorted(bad.items())]
    return _item("safe_zone_platform", "Faces inside the platform safe box (screen, PLATFORM_SPECS)",
                 "pass" if not bad else "fail", {"faces": len(bad), "shots": len(shots)},
                 f"{len(bad)} face(s) out of the safe box in {len(shots)} of {len(tel['shots'])} shots", items)


def check_feet_on_floor(tel, ds):
    """Format 2: every standing character's feet on or below the location's stand line (nobody floats on the
    wall or the furniture), except while an enter/exit move runs. Telemetry without floor data: not checked."""
    have = any("floor" in ch for fr in tel["frames"] for ch in fr.get("chars", []))
    title = "Feet on the floor (no character floating above the location's floor line)"
    if not have:
        return _item("feet_on_floor", title, "not-checked", detail="telemetry has no floor lines (format 1)")
    tol = 2.0
    counts = {}
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            if ch.get("enter") or ch.get("floor") is None or ch.get("opacity", 1) <= .05:
                continue
            if ch["ground"] < ch["floor"] - tol:
                counts.setdefault((fr["s"], ch["id"]), []).append(round(ch["floor"] - ch["ground"], 1))
    bad = {k: v for k, v in counts.items() if len(v) > int(ds["safe_zone_frames"])}
    items = [{"shot": tel["shots"][s]["id"], "who": who, "frames": len(v), "max_px_above": max(v)}
             for (s, who), v in sorted(bad.items())]
    return _item("feet_on_floor", title, "pass" if not bad else "fail", {"floating": len(bad)},
                 f"{len(bad)} character(s) floating above the floor line", items)


def _has_rig(tel):
    return any("rig" in ch for fr in tel["frames"] for ch in fr.get("chars", []))


def check_feet_on_ground(tel, ds):
    """S4: every planted foot's sole exactly on its character's ground line (+-1 px), every frame."""
    from . import rig_gate
    title = "Feet touch the ground line (+-1 px, planted feet)"
    if not _has_rig(tel):
        return _item("feet_on_ground", title, "not-checked", detail="telemetry has no rig records (format 1)")
    worst, bad = rig_gate.feet_on_ground(tel)
    return _item("feet_on_ground", title, "pass" if not bad else "fail", {"max_dev_px": round(worst, 2)},
                 f"max sole deviation {worst:.2f} px, {len(bad)} bad contact(s)", bad[:20])


def check_limbs_attached(tel, ds):
    """S4: no floating hands or feet: every bone keeps its length (the hand sits at the end of its forearm)."""
    from . import rig_gate
    title = "Hands attached (forearm and upper arm keep their length; legs too)"
    if not _has_rig(tel):
        return _item("limbs_attached", title, "not-checked", detail="telemetry has no rig records (format 1)")
    worst, bad = rig_gate.limbs_attached(tel)
    return _item("limbs_attached", title, "pass" if not bad else "fail", {"max_dev_px": round(worst, 2)},
                 f"max bone length error {worst:.2f} px, {len(bad)} bad", bad[:20])


def check_height_ratio(tel, ds):
    """S4: characters at one depth show their real heights: face height above the ground, ratio = YAML height
    ratio +-5 % (acting poses such as a crouch use part of that tolerance)."""
    from . import rig_gate
    title = "Heights from character data (face-height ratio = height ratio +-5 % at one depth)"
    if not _has_rig(tel):
        return _item("height_ratio", title, "not-checked", detail="telemetry has no rig records (format 1)")
    tol = float(ds.get("height_tol", rig_gate.HEIGHT_TOL))
    worst, n, bad = rig_gate.height_ratio(tel, tol)
    if not n:
        return _item("height_ratio", title, "info", {"pairs": 0}, "no two characters at one depth")
    return _item("height_ratio", title, "pass" if not bad else "fail", {"pairs": n, "max_err": round(worst, 4)},
                 f"{n} pair-frames, max error {worst * 100:.1f} %", bad[:20])


def punch_shots(tel):
    """Shots that open with a zoom punch: zoom at the first frame >= 1.02 x the zoom 0.3 s later (starts zoomed,
    then relaxes), or a camera move named zoom-punch / punch-in."""
    fps = tel["fps"]
    frames = tel["frames"]
    out = []
    for sh in tel["shots"]:
        f0, n = sh["start_frame"], sh["frames"]
        if n == 0:
            continue
        a = frames[f0]["cam"]
        b = frames[f0 + min(n - 1, int(round(.3 * fps)))]["cam"]
        if a["move"] in ("zoom-punch", "punch-in") or a["zoom"] >= b["zoom"] * 1.02 or a.get("punch", 1) > 1.01:
            out.append(sh["index"])
    return out


def check_zoom_punch(tel, ds):
    p = punch_shots(tel)
    n = len(tel["shots"])
    share = len(p) / n if n else 0
    st = "pass" if share <= float(ds["punch_share"]) else "fail"
    return _item("zoom_punch", "Zoom punch on at most %d %% of shots (skill §5)" % round(100 * ds["punch_share"]), st,
                 {"punch_shots": len(p), "shots": n, "share": round(share, 3)},
                 f"punch on {len(p)}/{n} shots ({share:.0%})", [tel["shots"][i]["id"] for i in p])


def check_captions(tel, ep):
    n = sum(1 for f in tel["frames"] if f.get("caption"))
    want = bool(ep.get("captions", False))
    st = ("pass" if n else "warn") if want else ("pass" if n == 0 else "fail")
    return _item("captions", "No captions unless asked (skill §1)", st, {"caption_frames": n, "asked": want},
                 f"{n} frame(s) with captions; asked: {want}")


def expected_format(ep):
    spec = output_mod.output_spec(ep)
    exp = {"width": spec.width, "height": spec.height, "fps": spec.fps, "vcodec": "h264"}
    if spec.v2:
        exp.update(profile="High", pix_fmt="yuv420p", acodec="aac", sample_rate=48000, channels=2)
    else:
        exp.update(pix_fmt="yuv420p", acodec="aac")
    return exp


def check_output_format(video, ep):
    if not video:
        return _item("output_format", "Output format (PLATFORM_SPECS)", "not-checked", detail="no video given")
    p = metrics.probe(video)
    exp = expected_format(ep)
    bad = {k: (p.get(k), v) for k, v in exp.items()
           if (abs((p.get(k) or 0) - v) > .01 if k == "fps" else p.get(k) != v)}
    return _item("output_format", "Output format (PLATFORM_SPECS)", "pass" if not bad else "fail",
                 {k: p.get(k) for k in ("width", "height", "fps", "vcodec", "profile", "pix_fmt", "color_space",
                                        "acodec", "sample_rate", "channels", "abitrate", "duration")},
                 "ok" if not bad else "; ".join(f"{k}: got {g}, want {w}" for k, (g, w) in bad.items()))


def video_loudness(video):
    r = subprocess.run([metrics.FFMPEG, "-hide_banner", "-nostats", "-i", str(video), "-vn",
                        "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"], capture_output=True)
    err = r.stderr.decode(errors="replace")
    summ = err[err.rfind("Summary:"):]
    mi = re.search(r"\bI:\s+(-?[\d.]+|-?inf)\s+LUFS", summ)
    mp = re.search(r"Peak:\s+(-?[\d.]+|-?inf)\s+dBFS", summ)
    return (float(mi.group(1)) if mi else None), (float(mp.group(1)) if mp else None)


def check_loudness(video, ds):
    if not video:
        return _item("loudness", "Loudness -14 LUFS, true peak <= -1.5 dBTP", "not-checked", detail="no video given")
    i, tp = video_loudness(video)
    ok = i is not None and abs(i - ds["lufs"]) <= ds["lufs_tol"] and tp is not None and tp <= ds["true_peak"] + .05
    return _item("loudness", "Loudness -14 LUFS, true peak <= -1.5 dBTP", "pass" if ok else "warn",
                 {"lufs": i, "true_peak_dbtp": tp}, f"{i} LUFS, true peak {tp} dBTP")


def _small_frames(video, idx=None):
    return metrics.iter_video_gray(video, size=(270, 480))


def check_frame1_motion(video, ds):
    if not video:
        return _item("frame1_motion", "Movement on frame 1 (skill §2)", "not-checked", detail="no video given")
    fr = []
    for k, f in enumerate(_small_frames(video)):
        fr.append(f.astype(np.float32))
        if k >= 2:
            break
    v = metrics.frame_diff(fr[0], fr[2]) if len(fr) >= 3 else 0.0
    return _item("frame1_motion", "Movement on frame 1 (skill §2)", "pass" if v >= ds["frame1_motion"] else "fail",
                 round(v, 3), f"mean abs diff frame 0 -> 2 = {v:.2f} (need >= {ds['frame1_motion']})")


def check_still_windows(video, fps, ds):
    """Sliding window: is there any window of still_window_s in which no frame changes from the one before?"""
    if not video:
        return _item("no_still_second", "Something changes at least every second (skill §3)", "not-checked",
                     detail="no video given")
    prev, diffs = None, []
    for f in _small_frames(video):
        f = f.astype(np.float32)
        if prev is not None:
            diffs.append(metrics.frame_diff(prev, f))
        prev = f
    win = max(1, int(round(ds["still_window_s"] * fps)))
    moving = np.array(diffs) >= ds["still_diff"]
    bad, run, start = [], 0, 0
    for k, mv in enumerate(moving):
        if mv:
            if run >= win:
                bad.append((start / fps, (start + run) / fps))
            run = 0
        else:
            if run == 0:
                start = k + 1
            run += 1
    if run >= win:
        bad.append((start / fps, (start + run) / fps))
    return _item("no_still_second", "Something changes at least every second (skill §3)",
                 "pass" if not bad else "warn", len(bad), f"{len(bad)} still stretch(es) >= {ds['still_window_s']} s",
                 [{"from": round(a, 2), "to": round(b, 2)} for a, b in bad])


def check(episode, video=None, telemetry=None, root=ROOT, audio_dir=None):
    """-> report dict. episode: path or dict; video: MP4 path; telemetry: sidecar path, dict, or None (sidecar of
    the video if present, else a dry run)."""
    from . import schema, presets as presets_mod, render
    ep = schema.load_episode(episode, root) if isinstance(episode, (str, Path)) else \
        schema.normalize_episode(episode, root)
    try:
        preset = presets_mod.load_preset(ep["genre"], root)
    except Exception:
        preset = {}
    ds = direction_settings(preset)
    source = "given"
    if telemetry is None and video and tel_mod.sidecar_path(video).exists():
        telemetry = tel_mod.sidecar_path(video)
        source = "sidecar"
    if isinstance(telemetry, (str, Path)):
        tel = tel_mod.load(telemetry)
    elif isinstance(telemetry, dict):
        tel = telemetry
    else:
        durs = None
        if audio_dir:
            import tempfile
            R = render.prepare(episode, root)
            with tempfile.TemporaryDirectory() as tmp:
                durs = render.build_audio(R, Path(audio_dir), False, tmp)["durs"]
        tel = dry_telemetry(episode, root, durs)
        source = "dry-run"
    checks = [
        check_output_format(video, ep),
        check_safe_zone_skill(tel, ds),
        check_safe_zone_platform(tel, ds),
        check_feet_on_floor(tel, ds),
        check_feet_on_ground(tel, ds),
        check_limbs_attached(tel, ds),
        check_height_ratio(tel, ds),
        check_zoom_punch(tel, ds),
        check_captions(tel, ep),
        check_frame1_motion(video, ds),
        check_still_windows(video, tel["fps"], ds),
        check_loudness(video, ds),
    ]
    for cid, q, stage in PENDING:
        checks.append(_item(cid, q, "not-checked", detail=f"automated in stage {stage}"))
    for cid, q in MANUAL:
        checks.append(_item(cid, q, "manual"))
    summary = {}
    for c in checks:
        summary[c["status"]] = summary.get(c["status"], 0) + 1
    return {"episode": ep["id"], "format": tel.get("format"), "video": str(video) if video else None,
            "telemetry": source, "width": tel["width"], "height": tel["height"], "fps": tel["fps"],
            "frames": len(tel["frames"]), "direction": ds, "checks": checks, "summary": summary}


def format_report(rep):
    lines = [f"Direction check: {rep['episode']} (format {rep['format']}, {rep['width']}x{rep['height']}@{rep['fps']}, "
             f"{rep['frames']} frames, telemetry: {rep['telemetry']})"]
    for c in rep["checks"]:
        lines.append(f"  [{c['status']:>11}] {c['id']:<20} {c['detail'] or c['title']}")
        for it in c["items"][:12]:
            lines.append(f"                {it}")
    lines.append("  summary: " + ", ".join(f"{k} {v}" for k, v in sorted(rep["summary"].items())))
    return "\n".join(lines)
