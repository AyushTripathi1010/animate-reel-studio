"""S13/S14 gate: camera move timings, one main move per shot, and the transitions (G10).

Telemetry measures (the sidecar `<video>.direction.json`; no pixels):
    main_moves(tel)      per shot, the camera's main moves counted from its per-frame curves: zoom runs (the zoom
                         read from the drawing matrix changes by > 0.02 % per frame; a change of direction starts a
                         new run), pan runs (the move's pan offset changes by > 0.05 design units per frame) and a
                         track. The impact shake is an accent, not a main move. Gate <= 1 per shot.
    zoom_timing(tel)     the zoom curve of every timed move against the skill (§5): punch in reaches 100-125 % in
                         3-5 frames and holds >= 6 frames; snap zoom out falls in 4-6 frames; a slow push / push in
                         grows 5-12 % and moves on >= 90 % of the shot's frames; a pan moves for 0.3-0.8 s; a shake
                         keeps >= 95 % of its energy inside its 0.2-0.4 s window.
    match_cuts(tel)      the match cut's anchors on the last outgoing and first incoming frame: centre distance
                         <= 2 % of the width, size ratio 0.8-1.25.
    transition_sfx(tel)  transition whooshes <= whip pans + explicit whoosh-cuts (skill §6/§11: whoosh only on whips).

Pixel and audio measures (the decoded MP4):
    whips(video, tel)       horizontal smear per frame (horizontal / vertical gradient energy, against the shot's
                            own frames away from the cut): the smeared frames (4-6) and their midpoint (energy
                            weighted); the whoosh located in the decoded audio by cross-correlation with its
                            recipe, its onset (10 % of its loudest 5 ms) within +-2 frames of the midpoint.
    wipes(R, tel)           the matte pass at the two frames around each object-wipe cut: the wipe layer's share of
                            the frame >= 95 %.
    sound_leads(video, ...) the picture cut (largest frame difference near the planned cut) and the incoming line's
                            onset (cross-correlation of its clip with the decoded mix, plus the clip's own onset):
                            lead = cut - onset, within +-1 frame of the asked lead.
    smash_cuts(video, tel)  K-weighted loudness of the 2 frames before vs after the cut: jump >= 12 LU.
    fades(video, tel)       mean luma <= 3/255 at the fade's midpoint (the cut frame), and the end fade's last frame.
    pixel_zoom(video, tel)  punch in / snap zoom out: frame-to-frame scale from the pixels (scale search + phase
                            correlation); the frames that change scale and the total change against the telemetry.
"""
import math
import subprocess
from pathlib import Path

import numpy as np

from . import ROOT, W, SR
from . import metrics, camera as cam_mod, transitions as trn

ZOOM_STEP = 2e-4          # |d ln zoom| per frame that counts as moving
PAN_STEP = .05            # design units per frame
PUNCH_FRAMES = (3, 5)
PUNCH_MAX = .25
PUNCH_HOLD = 6
SNAP_FRAMES = (4, 6)
PUSH_RANGE = (.05, .12)
PUSH_SPREAD = .9
PAN_DUR = (.3, .8)
SHAKE_DUR = (.2, .4)
SHAKE_INSIDE = .95
WHIP_FRAMES = (4, 6)
WHOOSH_TOL = 2            # frames
WIPE_COVER = .95
LEAD_TOL = 1              # frames
SMASH_JUMP = 12.0         # LU
FADE_LUMA = 3.0
MATCH_DIST = .02
MATCH_RATIO = (.8, 1.25)


def _by_shot(tel):
    out = {}
    for fr in tel.get("frames", []):
        out.setdefault(fr["s"], []).append(fr)
    return out


def _curves(frs):
    """-> (zoom measured, mv rows) for a shot's frames. The measured zoom is the drawing matrix's zoom over the
    shot's rest magnification (zoom / mv zoom, median)."""
    z = np.array([float((fr.get("cam") or {}).get("zoom", 1.0)) for fr in frs])
    mv = np.array([(fr.get("cam") or {}).get("mv") or [1.0, 0.0, 0.0, 0.0, 0.0] for fr in frs], float)
    rest = np.median(z / np.maximum(mv[:, 0], 1e-6)) if len(z) else 1.0
    return z / rest, mv


def _runs(mask, sign=None, gap=2):
    """Runs of True frames (frame-step indices), merged over gaps <= gap; a change of sign starts a new run."""
    runs = []
    cur = None
    for i, m in enumerate(mask):
        if not m:
            continue
        sg = None if sign is None else sign[i]
        if cur and i - cur[1] <= gap + 1 and (sg is None or sg == cur[2]):
            cur[1] = i
        else:
            cur = [i, i, sg]
            runs.append(cur)
    return [(a, b) for a, b, _ in runs]


def main_moves(tel):
    """-> {shot id: {"zoom": runs, "pan": runs, "track": bool, "n": count}}, gate n <= 1."""
    out = {}
    fs = _by_shot(tel)
    for sh in tel["shots"]:
        frs = fs.get(sh["index"], [])
        if len(frs) < 2:
            continue
        z, mv = _curves(frs)
        dz = np.diff(np.log(np.maximum(z, 1e-6)))
        zr = _runs(np.abs(dz) > ZOOM_STEP, np.sign(dz))
        dp = np.hypot(np.diff(mv[:, 1]), np.diff(mv[:, 2]))
        pr = _runs(dp > PAN_STEP)
        trk = sh.get("camera") == "track" and any((fr.get("cam") or {}).get("track") for fr in frs)
        nz = len(zr)
        if (sh.get("camera_spec") or {}).get("steps") and nz > 1 and all(dz[a] > 0 for a, _b in zr):
            nz = 1                  # B1 push per line: one push in, stepping on each revealed line
        n = nz + len(pr) + int(bool(trk))
        out[sh["id"]] = {"zoom": [list(r) for r in zr], "pan": [list(r) for r in pr], "track": bool(trk), "n": n,
                         "camera": sh.get("camera"), "zoom_punch": bool(sh.get("zoom_punch"))}
    return out


def _shake_energy(mv, fps, t0, t1):
    e = mv[:, 3] ** 2 + mv[:, 4] ** 2
    tt = np.arange(len(e)) / fps
    inside = e[(tt >= t0 - .5 / fps) & (tt <= t1 + .5 / fps)].sum()
    tot = e.sum()
    return float(inside / tot) if tot > 0 else 1.0, float(np.sqrt(e.max())) if len(e) else 0.0


def zoom_timing(tel):
    """-> [{shot, move, ok, ...}] for every shot with a timed move (and every shake accent)."""
    fps = tel["fps"]
    fs = _by_shot(tel)
    out = []
    for sh in tel["shots"]:
        sp = sh.get("camera_spec")
        frs = fs.get(sh["index"], [])
        if not sp or len(frs) < 2:
            continue
        mvn = sp.get("move")
        z, mv = _curves(frs)
        n = len(z)
        it = {"shot": sh["id"], "move": mvn}
        if sp.get("steps"):
            # B1 push per line: a step of the push on each line the page reveals (inside this shot or piece)
            t0 = float(sh.get("piece_t0") or 0.0)
            D = float(sh.get("camera_timing", {}).get("end", n / fps)) + t0 if sh.get("cut_of") is not None \
                else n / fps
            want = float(sp.get("amount") or 0.0) * (1 - cam_mod.STEP_CREEP) / max(1, int(sp["steps"]["n"]))
            lz = np.log(z)
            steps = []
            for tj in cam_mod.step_times(sp["steps"], D):
                a_, b_ = int(round((tj - t0) * fps)), int(round((tj - t0 + cam_mod.STEP_S) * fps))
                if a_ < 0 or b_ > n - 1:
                    continue            # the line is revealed outside this piece
                steps.append({"t": round(tj, 3), "rise": round(float(lz[b_] - lz[a_]), 5)})
            back = float(np.diff(lz).min()) if n > 1 else 0.0
            it.update(amount=round(float(z.max() / z.min() - 1), 4), steps=steps, step_want=round(want * .5, 5),
                      ok=bool(all(x["rise"] >= want * .5 for x in steps) and back > -1e-4),
                      piece=sh.get("cut_of") is not None)
            out.append(it)
            continue
        if sh.get("cut_of") is not None and mvn not in (None, "static"):
            # B1 cut planner: this piece shows part of its shot's move (the move runs on the shot's clock). A slow
            # move must still be moving through the piece; a timed move is judged in the piece that plays it whole
            tm = sh.get("camera_timing") or {}
            plen = n / fps
            if mvn in cam_mod.SLOW_ZOOMS:
                dz = np.abs(np.diff(np.log(z)))
                spread = float((dz > 1e-7).mean()) if len(dz) else 0.0
                it.update(amount=round(float(z.max() / z.min() - 1), 4), spread=round(spread, 3),
                          ok=bool(spread >= PUSH_SPREAD), piece=True)
                out.append(it)
                continue
            if tm and not (tm.get("start", 0) >= -1e-6 and tm.get("end", 0) <= plen + 1e-6):
                continue                # the timed move plays (partly) outside this piece
        if mvn in ("punch-in", "snap-zoom-out"):
            hi, lo = float(z.max()), float(z.min())
            a = hi / lo - 1
            if mvn == "punch-in":
                f0 = max([i for i in range(n) if z[i] <= lo * (1 + .01 * a)] or [0])
                f1 = next((i for i in range(n) if z[i] >= lo * (1 + .99 * a)), n - 1)
                hold = sum(1 for i in range(f1, n) if z[i] >= lo * (1 + .99 * a)) - 1
                frames = f1 - f0
                ok = PUNCH_FRAMES[0] <= frames <= PUNCH_FRAMES[1] and a <= PUNCH_MAX + 1e-3 and \
                    (hold >= PUNCH_HOLD or f1 + hold == n - 1 and hold >= min(PUNCH_HOLD, n - 1 - f1))
                it.update(amount=round(a, 4), frames=frames, hold=hold, at_frame=f0)
            else:
                f0 = max([i for i in range(n) if z[i] >= lo * (1 + .99 * a)] or [0])
                f1 = next((i for i in range(n) if i > f0 and z[i] <= lo * (1 + .01 * a)), n - 1)
                frames = f1 - f0
                ok = SNAP_FRAMES[0] <= frames <= SNAP_FRAMES[1]
                it.update(amount=round(a, 4), frames=frames, at_frame=f0)
            it["ok"] = bool(ok)
        elif mvn in cam_mod.SLOW_ZOOMS:
            a = float(z.max() / z.min() - 1)
            dz = np.abs(np.diff(np.log(z)))
            spread = float((dz > 1e-7).mean()) if len(dz) else 0.0
            ok = spread >= PUSH_SPREAD
            if mvn in ("push-in", "slow-push"):
                ok = ok and PUSH_RANGE[0] - 1e-3 <= a <= PUSH_RANGE[1] + 1e-3
            it.update(amount=round(a, 4), spread=round(spread, 3), ok=bool(ok))
        elif mvn in cam_mod.PAN_MOVES:
            dp = np.hypot(np.diff(mv[:, 1]), np.diff(mv[:, 2]))
            moving = np.where(dp > 1e-6)[0]
            du = (moving[-1] - moving[0] + 1) / fps if len(moving) else 0.0
            it.update(dur=round(du, 3), travel=round(float(np.hypot(mv[-1, 1] - mv[0, 1], mv[-1, 2] - mv[0, 2])), 2),
                      ok=bool(PAN_DUR[0] - 1.0 / fps <= du <= PAN_DUR[1] + 1.0 / fps))
        elif mvn == "shake" and not sp.get("follow"):
            tm = sh.get("camera_timing") or {}
            share, peak = _shake_energy(mv, fps, tm.get("start", 0), tm.get("end", 0))
            du = tm.get("end", 0) - tm.get("start", 0)
            it.update(inside=round(share, 4), dur=round(du, 3), peak=round(peak, 2),
                      ok=bool(share >= SHAKE_INSIDE and SHAKE_DUR[0] - 1e-6 <= float(sp.get("dur", .3)) <= SHAKE_DUR[1] + 1e-6))
        else:
            it = None
        if it is not None:
            out.append(it)
        sk = sp.get("shake")
        if sk:
            s0 = cam_mod._at(sk.get("at"), n / fps, 0.0)
            share, peak = _shake_energy(mv, fps, s0, s0 + float(sk.get("dur", .3)))
            out.append({"shot": sh["id"], "move": "shake (accent)", "inside": round(share, 4), "peak": round(peak, 2),
                        "dur": float(sk.get("dur", .3)),
                        "ok": bool(share >= SHAKE_INSIDE and SHAKE_DUR[0] - 1e-6 <= float(sk.get("dur", .3)) <= SHAKE_DUR[1] + 1e-6)})
    return out


def match_cuts(tel):
    out = []
    fs = _by_shot(tel)
    w = tel["width"]
    for sh in tel["shots"]:
        sp = sh.get("transition_spec") or {}
        if sp.get("type") != "match-cut" or sh["index"] == 0:
            continue
        fa = fs.get(sh["index"] - 1, [])[-1:]
        fb = fs.get(sh["index"], [])[:1]
        part = sp.get("part", "face")

        def anchor(frs, who):
            for ch in (frs[0].get("chars") or []) if frs else []:
                if who is None or ch["id"] == who:
                    return ch.get("body" if part == "body" else "face")
            return None
        ba, bb = anchor(fa, sp.get("from")), anchor(fb, sp.get("to"))
        if ba is None or bb is None:
            out.append({"shot": sh["id"], "ok": False, "why": "anchor not found"})
            continue
        ca = ((ba[0] + ba[2]) / 2, (ba[1] + ba[3]) / 2)
        cb = ((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2)
        dist = math.hypot(ca[0] - cb[0], ca[1] - cb[1]) / w
        ratio = (bb[3] - bb[1]) / max(1e-6, ba[3] - ba[1])
        out.append({"shot": sh["id"], "dist": round(dist, 4), "ratio": round(ratio, 3),
                    "ok": bool(dist <= MATCH_DIST and MATCH_RATIO[0] <= ratio <= MATCH_RATIO[1])})
    return out


def transition_sfx(tel):
    ev = [e for e in tel.get("audio_events", []) if e.get("kind") == "transition"]
    whoosh = [e for e in ev if e.get("name") == "whoosh"]
    allowed = sum(1 for sh in tel["shots"] if sh.get("transition") in ("whip-pan", "whoosh-cut"))
    return {"whooshes": len(whoosh), "whips_and_whoosh_cuts": allowed, "ok": len(whoosh) <= allowed}


# ------------------------------------------------------------------ decoded video / audio
def decode_audio(video, sr=SR):
    r = subprocess.run([metrics.FFMPEG, "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", str(sr),
                        "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.float32)


def _gray_frames(video, size=(270, 480)):
    return metrics.read_video_gray(video, size=size)


def smear_ratio(g):
    """Horizontal over vertical gradient energy of a grey frame (a horizontal smear lowers it)."""
    g = g.astype(np.float32)
    gx = np.abs(np.diff(g, axis=1)).mean()
    gy = np.abs(np.diff(g, axis=0)).mean()
    return float(gx / max(gy, 1e-6))


def locate(mix, clip, at, win=.5, sr=SR):
    """Where `clip` sits in `mix` (seconds), searched within +-win of `at`, by normalised cross-correlation."""
    i0 = max(0, int((at - win) * sr))
    i1 = min(len(mix), int((at + win) * sr) + len(clip))
    seg = np.asarray(mix[i0:i1], np.float64)
    c = np.asarray(clip, np.float64)
    if len(seg) < len(c) or len(c) == 0:
        return None, 0.0
    n = 1 << int(math.ceil(math.log2(len(seg) + len(c))))
    xc = np.fft.irfft(np.fft.rfft(seg, n) * np.conj(np.fft.rfft(c, n)), n)[:len(seg) - len(c) + 1]
    e = np.cumsum(np.concatenate([[0.0], seg ** 2]))
    en = np.sqrt(np.maximum(e[len(c):] - e[:-len(c)], 1e-12) * (c ** 2).sum())
    ncc = xc / en
    k = int(np.argmax(ncc))
    return (i0 + k) / sr, float(ncc[k])


def whips(video, tel, frames=None, audio=None):
    fps = tel["fps"]
    frames = frames if frames is not None else _gray_frames(video)
    audio = audio if audio is not None else decode_audio(video)
    from . import audio as audio_mod
    out = []
    for sh in tel["shots"]:
        sp = sh.get("transition_spec") or {}
        if sp.get("type") != "whip-pan":
            continue
        cut = sh["start_frame"]
        lo, hi = max(0, cut - 10), min(len(frames), cut + 10)
        r = {f: smear_ratio(frames[f]) for f in range(lo, hi)}
        base = np.median([v for f, v in r.items() if abs(f - cut) > 4] or list(r.values()))
        sm = {f: max(0.0, 1 - v / base) for f, v in r.items()}
        smeared = sorted(f for f, v in sm.items() if v >= .35)
        wsum = sum(sm[f] for f in smeared)
        mid = sum(f * sm[f] for f in smeared) / wsum if wsum else None
        ev = next((e for e in tel.get("audio_events", []) if e.get("kind") == "transition" and e.get("shot") == sh["index"]
                   and e.get("type") == "whip-pan"), None)
        it = {"shot": sh["id"], "cut_frame": cut, "smear_frames": smeared, "n_smear": len(smeared),
              "midpoint_frame": None if mid is None else round(mid, 2), "ratio_base": round(float(base), 3),
              "ratios": {str(f): round(v, 3) for f, v in sorted(r.items())}}
        if ev is not None:
            rec = ev.get("recipe") or trn.sfx_recipe({"preset": tel.get("_preset") or {}}, ev["name"])
            clip = audio_mod.synth(rec)
            pos, score = locate(audio, clip, ev["at"])
            if pos is not None:
                on = pos + trn.onset(clip)
                it.update(whoosh_onset_s=round(on, 4), whoosh_onset_frame=round(on * fps, 2), xcorr=round(score, 3))
                if mid is not None:
                    it["offset_frames"] = round(on * fps - mid, 2)
        it["ok"] = bool(WHIP_FRAMES[0] <= len(smeared) <= WHIP_FRAMES[1] and it.get("offset_frames") is not None
                        and abs(it["offset_frames"]) <= WHOOSH_TOL)
        out.append(it)
    return out


def wipes(R, tel):
    """Matte coverage of the wipe layer at the frames either side of each object-wipe cut."""
    from . import shots as shots_mod
    out = []
    fps = tel["fps"]
    durs = [sh["frames"] / fps for sh in tel["shots"]]
    R["_durs"] = durs
    w, h = tel["width"] // 4, tel["height"] // 4
    for sh in tel["shots"]:
        sp = sh.get("transition_spec") or {}
        if sp.get("type") != "object-wipe":
            continue
        i = sh["index"]
        covers = {}
        for side, (si, t) in (("out", (i - 1, (tel["shots"][i - 1]["frames"] - 1) / fps)), ("in", (i, 0.0))):
            legend = {}
            lab = shots_mod.matte_frame(R, si, t, durs[si], 0.0, w, h, legend)
            ids = [v for k, v in legend.items() if k.startswith("wipe:")]
            covers[side] = round(float(np.isin(lab, ids).mean()), 4) if ids else 0.0
        it = {"shot": sh["id"], "cover_out": covers["out"], "cover_in": covers["in"],
              "ok": bool(min(covers.values()) >= WIPE_COVER)}
        # the wipe's frames and their recorded (rasterised) cover
        fs = [fr for fr in tel["frames"] if fr["s"] in (i - 1, i) and any(x.get("kind") == "wipe" for x in fr.get("trfx") or [])]
        it["frames"] = [fr["f"] for fr in fs]
        it["tel_cover"] = [x["cover"] for fr in fs for x in fr["trfx"] if x.get("kind") == "wipe"]
        out.append(it)
    return out


def _cut_from_pixels(frames, planned, span=3):
    lo, hi = max(1, planned - span), min(len(frames) - 1, planned + span)
    d = {f: float(np.abs(frames[f].astype(np.int16) - frames[f - 1].astype(np.int16)).mean()) for f in range(lo, hi + 1)}
    return max(d, key=d.get), d


def sound_leads(video, tel, clips, frames=None, audio=None):
    """clips: {shot index: the incoming line's clip as mixed (or its clean version)}."""
    fps = tel["fps"]
    frames = frames if frames is not None else _gray_frames(video)
    audio = audio if audio is not None else decode_audio(video)
    out = []
    for sh in tel["shots"]:
        i = sh["index"]
        L = trn.lead_of({"transition": sh.get("transition_spec")}) if sh.get("transition_spec") else 0.0
        if not L or i == 0:
            continue
        cut, _ = _cut_from_pixels(frames, sh["start_frame"])
        ev = next((e for e in tel.get("audio_events", []) if e.get("kind") == "line" and e.get("shot") == i), None)
        it = {"shot": sh["id"], "lead_asked": L, "cut_frame": cut, "planned_cut": sh["start_frame"]}
        if ev is not None and i in clips:
            pos, score = locate(audio, clips[i], ev["at"])
            on = pos + trn.onset(clips[i])
            lead = cut / fps - on
            it.update(onset_s=round(on, 4), lead_measured=round(lead, 4), xcorr=round(score, 3),
                      err_frames=round((lead - L) * fps, 2))
            it["ok"] = bool(abs(lead - L) * fps <= LEAD_TOL)
        else:
            it["ok"] = False
        out.append(it)
    return out


def _k_weight(a, sr):
    """BS.1770 K-weighting (two biquads, coefficients derived for any rate)."""
    from scipy.signal import lfilter
    f0, G, Q = 1681.974450955533, 3.999843853973347, .7071752369554196
    K = math.tan(math.pi * f0 / sr)
    Vh = 10 ** (G / 20)
    Vb = Vh ** .4996667741545416
    a0 = 1 + K / Q + K * K
    b1 = [(Vh + Vb * K / Q + K * K) / a0, 2 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0]
    a1 = [1.0, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    f0, Q = 38.13547087602444, .5003270373238773
    K = math.tan(math.pi * f0 / sr)
    b2 = [1.0, -2.0, 1.0]
    a2 = [1.0, 2 * (K * K - 1) / (1 + K / Q + K * K), (1 - K / Q + K * K) / (1 + K / Q + K * K)]
    return lfilter(b2, a2, lfilter(b1, a1, a))


def smash_cuts(video, tel, audio=None, frames=None):
    fps = tel["fps"]
    audio = audio if audio is not None else decode_audio(video)
    frames = frames if frames is not None else _gray_frames(video)
    kw = _k_weight(np.asarray(audio, np.float64), SR)
    out = []
    for sh in tel["shots"]:
        sp = sh.get("transition_spec") or {}
        if sp.get("type") != "smash-cut":
            continue
        cut, _ = _cut_from_pixels(frames, sh["start_frame"])
        tc = cut / fps
        n = int(2 / fps * SR)
        i = int(tc * SR)

        def lu(seg):
            return -0.691 + 10 * math.log10(max(float(np.mean(seg ** 2)), 1e-12))
        before, after = lu(kw[max(0, i - n):i]), lu(kw[i:i + n])
        out.append({"shot": sh["id"], "cut_frame": cut, "before_lufs": round(before, 2), "after_lufs": round(after, 2),
                    "jump_lu": round(after - before, 2), "ok": bool(after - before >= SMASH_JUMP)})
    return out


def fades(video, tel, frames=None):
    frames = frames if frames is not None else _gray_frames(video)
    out = []
    for sh in tel["shots"]:
        sp = sh.get("transition_spec") or {}
        if sp.get("type") == "fade-black" and sh["index"] > 0:
            f = sh["start_frame"]
            v = float(frames[f].mean()) if f < len(frames) else None
            out.append({"shot": sh["id"], "frame": f, "luma": None if v is None else round(v, 2),
                        "ok": v is not None and v <= FADE_LUMA})
    if tel.get("end") and trn.type_of(tel["end"]) == "fade-black" and frames:
        v = float(frames[-1].mean())
        out.append({"shot": "end", "frame": len(frames) - 1, "luma": round(v, 2), "ok": v <= FADE_LUMA})
    return out


def _scale_about(g, s, cx, cy):
    from scipy.ndimage import affine_transform
    m = np.array([[1 / s, 0], [0, 1 / s]])
    off = np.array([cy - cy / s, cx - cx / s])
    return affine_transform(g, m, offset=off, order=1, mode="nearest")


def _phase(a, b):
    F = np.fft.rfft2(a - a.mean()) * np.conj(np.fft.rfft2(b - b.mean()))
    F /= np.abs(F) + 1e-9
    r = np.fft.irfft2(F, a.shape)
    k = np.unravel_index(int(np.argmax(r)), r.shape)
    return float(r[k])


def pixel_scale(a, b, lo=.85, hi=1.3):
    """Scale that maps frame a onto frame b (about the frame centre; the translation is absorbed by the phase
    correlation peak). -> (scale, peak)."""
    a = a.astype(np.float32)
    b = b.astype(np.float32)
    h, w = a.shape
    best = (1.0, -1.0)
    for s in np.arange(lo, hi + 1e-9, .01):
        p = _phase(_scale_about(a, s, w / 2, h / 2), b)
        if p > best[1]:
            best = (float(s), p)
    s0 = best[0]
    for s in np.arange(s0 - .01, s0 + .0101, .001):
        p = _phase(_scale_about(a, s, w / 2, h / 2), b)
        if p > best[1]:
            best = (float(s), p)
    return best


def pixel_zoom(video, tel, frames=None):
    """Punch in / snap zoom out: per-frame pixel scale over the move (from the frame before to 2 after) -> the frames
    whose scale step exceeds 0.5 % and the total scale, against the telemetry's."""
    fps = tel["fps"]
    frames = frames if frames is not None else _gray_frames(video)
    fs = _by_shot(tel)
    out = []
    for sh in tel["shots"]:
        sp = sh.get("camera_spec") or {}
        if sp.get("move") not in ("punch-in", "snap-zoom-out"):
            continue
        tm = sh.get("camera_timing") or {}
        f0 = sh["start_frame"] + int(round(tm.get("start", 0) * fps)) - 1
        n = int(tm.get("frames", 4))
        steps = []
        for f in range(max(sh["start_frame"], f0), min(sh["start_frame"] + sh["frames"] - 1, f0 + n + 3)):
            s, p = pixel_scale(frames[f], frames[f + 1], .7, 1.3)
            steps.append((f + 1, round(s, 4)))
        moving = [f for f, s in steps if abs(s - 1) > .005]
        tot = float(np.prod([s for _, s in steps]))
        z, _ = _curves(fs.get(sh["index"], []))
        tel_tot = float(z[min(len(z) - 1, f0 + n + 3 - sh["start_frame"])] / z[max(0, f0 - sh["start_frame"])])
        out.append({"shot": sh["id"], "move": sp["move"], "steps": steps, "moving_frames": len(moving),
                    "pixel_total": round(tot, 4), "telemetry_total": round(tel_tot, 4),
                    "ok": bool(abs(len(moving) - n) <= 1 and abs(tot / tel_tot - 1) <= .03)})
    return out


# ------------------------------------------------------------------ the whole gate
def prepare_cut(episode, tel, audio_dir=None, root=ROOT):
    """-> (R, A): the episode prepared as the render drew it. The audio (when audio_dir is given) is timed on the
    episode's own shots first, as the render does; then the render's cut plan (telemetry `cuts`, B1) splits the
    shots and the audio's per-shot lists into the pieces. A is None without audio_dir."""
    from . import render, cutplan
    R = render.prepare(episode, root)
    A = None
    if audio_dir is not None:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            A = render.build_audio(R, Path(audio_dir), True, tmp)
    cp = tel.get("cuts") if isinstance(tel, dict) else None
    if cp and cp.get("shots"):
        imap = cutplan.apply(R, cp, tel.get("fps"))       # B1: the render's pieces, shot for shot
        if A is not None and imap:
            A = cutplan.remap_audio(A, imap, R, tel.get("fps") or 30)
    return R, A


def measure(video, telemetry, episode=None, audio_dir=None, root=ROOT):
    """-> report {gates: {...}, pass} for a rendered format-2 video and its sidecar."""
    from . import telemetry as tel_mod
    tel = tel_mod.load(telemetry) if isinstance(telemetry, (str, Path)) else telemetry
    rep = {"video": str(video)}
    mm = main_moves(tel)
    rep["main_moves"] = mm
    zt = zoom_timing(tel)
    rep["zoom_timing"] = zt
    rep["match_cuts"] = match_cuts(tel)
    rep["transition_sfx"] = transition_sfx(tel)
    small = _gray_frames(video)
    audio = decode_audio(video)
    R, A = prepare_cut(episode, tel, audio_dir, root) if episode is not None else (None, None)
    if R is not None:
        tel["_preset"] = R["preset"]
    rep["whips"] = whips(video, tel, small, audio)
    rep["fades"] = fades(video, tel, small)
    rep["smash_cuts"] = smash_cuts(video, tel, audio, small)
    rep["pixel_zoom"] = pixel_zoom(video, tel, small)
    rep["wipes"] = wipes(R, tel) if R is not None else []
    clips = {}
    if A is not None:
        clips = {i: c for i, c in enumerate(A["clips"]) if R["shots"][i].get("speaker")}
    rep["sound_leads"] = sound_leads(video, tel, clips, small, audio)
    tel.pop("_preset", None)
    g = {
        "main_moves": all(v["n"] <= 1 for v in mm.values()),
        "zoom_timing": all(x["ok"] for x in zt),
        "pixel_zoom": all(x["ok"] for x in rep["pixel_zoom"]),
        "whip_smear_whoosh": all(x["ok"] for x in rep["whips"]),
        "object_wipe": all(x["ok"] for x in rep["wipes"]),
        "sound_lead": all(x["ok"] for x in rep["sound_leads"]),
        "smash_cut": all(x["ok"] for x in rep["smash_cuts"]),
        "match_cut": all(x["ok"] for x in rep["match_cuts"]),
        "fade_black": all(x["ok"] for x in rep["fades"]),
        "transition_sfx": rep["transition_sfx"]["ok"],
    }
    rep["gates"] = g
    rep["pass"] = all(g.values())
    return rep
