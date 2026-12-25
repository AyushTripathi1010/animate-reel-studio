"""G11 / S16 sound gate: measured from the render's files, never from the plan alone.

    report = measure(video)          # <video>.stems/*.wav, <video>.sound.json, <video>.direction.json, the MP4
    python tools/sound_gate.py VIDEO [--json OUT]

Gates (docs/SKILL_GAP_ANALYSIS.md S16, skill section 11):
    voice_priority  every line window: voice stem >= (all other stems summed) + 6 LU (K-weighted 400 ms blocks where
                    the voice is within 20 dB of its loudest block)
    footsteps       every foot plant drawn in the picture (telemetry: a walker's `planted` flag turning on) has an
                    onset in the foley stem within +-1 frame, and every footstep sound sits on a plant (+-1 frame)
    climax          the window before each climax cut is quiet in the final MP4 audio (<= -40 LUFS and >= 25 LU
                    under the programme), no voice in it, and the cut lands (>= 12 LU jump)
    loudness        the MP4: integrated -14 +-1 LUFS, true peak <= -1.5 dBTP (ffmpeg ebur128, 4x oversampled)
Reported as well (each with its own ok): impacts (a hit within +-1 frame of each camera shake, door / buzz onsets on
their prop's frame), beats (snapped cuts and sfx within 1 frame of a beat; the beat tracker run on the music stem
finds the grid), ambience floor (the ambience stem between lines in -45..-30 LUFS short-term), stems (their sum is the
MP4's audio: correlation >= 0.99).
"""
import json
import math
import subprocess
from pathlib import Path

import numpy as np

from . import SR, sound, metrics

VOICE_LU = 6.0
CLIMAX_MAX_LUFS = -40.0
CLIMAX_BELOW_LU = 25.0
CLIMAX_JUMP_LU = 12.0
FLOOR = (-45.0, -30.0)
FRAME_TOL = 1.0


def _read_wav(p):
    import soundfile as sf
    a, r = sf.read(str(p), dtype="float32", always_2d=True)
    a = a.mean(axis=1)
    if r != SR:
        a = np.interp(np.arange(int(len(a) * SR / r)) * r / SR, np.arange(len(a)), a).astype(np.float32)
    return a * (32768 / 32000)        # engine.audio.write_wav stores a * 32000: back to the engine's scale


def load(video):
    """-> (sound plan dict, {stem: array}, telemetry dict or None)."""
    sp, sd = sound.sound_path(video)
    plan = json.loads(sp.read_text())
    stems = {k: _read_wav(sd / f"{k}.wav") for k in sound.STEMS if (sd / f"{k}.wav").exists()}
    from . import telemetry as tel_mod
    tp = tel_mod.sidecar_path(video)
    tel = tel_mod.load(tp) if tp.exists() else None
    if tel is not None and tel.get("cuts"):
        from . import cutplan
        tel = cutplan.collapse_tel(tel)     # B1: the sound plan counts the episode's own shots
    return plan, stems, tel


def decode_audio(video, sr=SR):
    r = subprocess.run([metrics.FFMPEG, "-v", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", str(sr),
                        "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.float32)


# ------------------------------------------------------------------ voice priority
def voice_priority(plan, stems, need=VOICE_LU):
    rows = []
    v = stems["voice"]
    other = sum(stems[k].astype(np.float64) for k in stems if k != "voice")
    for w in plan.get("lines") or []:
        i0, i1 = int(w["t0"] * SR), min(len(v), int(w["t1"] * SR))
        if i1 - i0 < int(.05 * SR):
            continue
        Lv, Lo = sound.voiced_compare(v[i0:i1], other[i0:i1])
        diff = Lv - Lo if math.isfinite(Lv) and math.isfinite(Lo) else (99.0 if math.isfinite(Lv) else -99.0)
        rows.append({"line": w["id"], "voice_lufs": round(Lv, 2), "others_lufs": round(Lo, 2) if math.isfinite(Lo)
                     else None, "diff_lu": round(diff, 2), "ok": bool(diff >= need)})
    mn = min((r["diff_lu"] for r in rows), default=None)
    return {"lines": rows, "min_diff_lu": mn, "need_lu": need, "ok": bool(rows) and all(r["ok"] for r in rows)}


# ------------------------------------------------------------------ onsets
def onsets(a, sr=SR, hop=.001, ratio=5.0, floor_db=-50.0, refractory=.03):
    """Onset times (s) of sharp sounds: a 1 ms RMS envelope that jumps >= `ratio` x its mean over the 10 ms before
    and is above floor_db of the stem's loudest millisecond; onsets closer than `refractory` merge into the first."""
    h = max(1, int(hop * sr))
    m = len(a) // h
    if m < 12:
        return []
    e = np.sqrt(np.mean(np.asarray(a[:m * h], np.float64).reshape(m, h) ** 2, axis=1))
    pk = e.max()
    if pk <= 0:
        return []
    fl = pk * 10 ** (floor_db / 20)
    cs = np.concatenate([[0.0], np.cumsum(e)])
    prev = np.empty(m)
    # the first 10 ms compare with what came before them (silence at the very start: a sound on frame 0 of the
    # video, a phone ringing in the hook shot, is an onset too)
    j0 = np.arange(11)
    prev[:11] = np.where(j0 >= 2, (cs[np.maximum(j0 - 1, 0)] - cs[0]) / np.maximum(j0 - 1, 1), 0.0)
    k = np.arange(11, m)
    prev[11:] = (cs[k - 1] - cs[k - 11]) / 10          # mean of the 10 ms ending 1 ms before
    hit = (e > fl) & (e > ratio * (prev + pk * 1e-4))
    out, last = [], -1e9
    for j in np.flatnonzero(hit):
        t = j * h / sr
        if t - last >= refractory:       # a run of rising milliseconds is one onset (its first)
            out.append(t)
        last = t
    return out


def _nearest(ts, t):
    if not ts:
        return None
    k = int(np.searchsorted(ts, t))
    c = [ts[j] for j in (k - 1, k) if 0 <= j < len(ts)]
    return min(c, key=lambda x: abs(x - t))


# ------------------------------------------------------------------ footsteps
def plants(tel):
    """Foot plants drawn in the picture: [{f, i, who, foot}] where a walker's planted flag turns on (same shot)."""
    prev, out = {}, []
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            w = ch.get("walk")
            if not w or w.get("glide") or not w.get("planted"):
                continue
            key = (fr["s"], ch["i"])
            p = prev.get(key)
            for side, on in zip("RL", w["planted"]):
                if p is not None and on and not p[side]:
                    out.append({"f": fr["f"], "i": ch["i"], "who": ch.get("id"), "foot": side, "shot": fr["s"]})
            prev[key] = dict(zip("RL", w["planted"]))
    return out


def footsteps(plan, stems, tel, fps):
    ons = onsets(stems["foley"])
    pl = plants(tel)
    rows, bad = [], []
    for p in pl:
        # the plant happened between frame f-1 and f (the flag is set on the first frame at / after the landing)
        o = _nearest(ons, (p["f"] - .5) / fps)
        off = None if o is None else o * fps - p["f"]
        ok = off is not None and -1.0 - 1e-6 <= off <= FRAME_TOL + 1e-6
        r = dict(p, onset_s=None if o is None else round(o, 4), offset_frames=None if off is None else round(off, 3),
                 ok=bool(ok))
        rows.append(r)
        if not ok:
            bad.append(r)
    # every footstep sound on a plant
    pf = sorted(p["f"] for p in pl)
    stray = []
    steps = [e for e in plan.get("events") or [] if e.get("kind") == "foley" and e.get("type") == "footstep"]
    for e in steps:
        fa = e["at"] * fps
        near = min((abs(fa - f) for f in pf), default=1e9)
        if near > FRAME_TOL + .5 + 1e-6:
            stray.append({"at": e["at"], "who": e.get("who"), "frames_off": round(near, 2)})
    offs = [abs(r["offset_frames"]) for r in rows if r["offset_frames"] is not None]
    return {"plants": len(pl), "sounds": len(steps), "matched": len(pl) - len(bad), "max_offset_frames":
            round(max(offs), 3) if offs else None, "mean_offset_frames": round(float(np.mean(offs)), 3) if offs
            else None, "bad": bad[:20], "stray": stray[:20],
            "na": not pl and not steps, "ok": not bad and not stray}


# ------------------------------------------------------------------ climax silence
def _lufs_seg(kw, i0, i1):
    seg = kw[max(0, i0):max(0, i1)]
    return sound.lu(float(np.mean(seg ** 2))) if len(seg) else float("-inf")


def climax(plan, stems, mix, prog_i, fps):
    kw = sound.k_weight(np.asarray(mix, np.float64))
    rows = []
    for c in plan.get("climax") or []:
        t0, t1 = float(c["t0"]), float(c["t1"])
        i0, i1 = int((t0 + .06) * SR), int((t1 - .01) * SR)
        L = _lufs_seg(kw, i0, i1)
        n = int(2 / fps * SR)
        before = _lufs_seg(kw, int(t1 * SR) - n, int(t1 * SR))
        after = _lufs_seg(kw, int(t1 * SR), int(t1 * SR) + max(n, int(.25 * SR)))
        vseg = stems["voice"][int(t0 * SR):int(t1 * SR)] if "voice" in stems else np.zeros(1)
        vpk = 20 * math.log10(max(float(np.abs(vseg).max()) if len(vseg) else 0.0, 1e-9))
        ok = (L <= CLIMAX_MAX_LUFS and prog_i - L >= CLIMAX_BELOW_LU and vpk <= -50 and t1 - t0 >= .4 - 1e-6
              and after - before >= CLIMAX_JUMP_LU)
        rows.append({"shot": c["id"], "window": [round(t0, 3), round(t1, 3)], "length_s": round(t1 - t0, 3),
                     "window_lufs": round(L, 1) if math.isfinite(L) else None,
                     "below_programme_lu": round(prog_i - L, 1) if math.isfinite(L) else None,
                     "voice_peak_db": round(vpk, 1), "jump_lu": round(after - before, 1), "ok": bool(ok)})
    return {"climaxes": rows, "na": not rows, "ok": all(r["ok"] for r in rows)}


# ------------------------------------------------------------------ loudness
def loudness(video):
    from .direction_check import video_loudness
    i, tp = video_loudness(video)
    ok = i is not None and abs(i + 14.0) <= 1.0 and tp is not None and tp <= -1.5 + .05
    return {"lufs": i, "true_peak_dbtp": tp, "ok": bool(ok)}


# ------------------------------------------------------------------ impacts, beats, ambience, stems
def impacts(plan, stems, tel, fps):
    """Hit / door / buzz / thunder onsets (foley stem) against the frame of the action they belong to."""
    ons = onsets(stems["foley"])
    rows = []
    shots = {s["index"]: s for s in (tel or {}).get("shots", [])}
    for e in plan.get("events") or []:
        if e.get("kind") != "foley" or e.get("type") in ("footstep", "contact"):
            continue
        sh = shots.get(e["shot"])
        if sh is None:
            continue
        # the action's own frame: for a hit, the camera shake's first frame (telemetry camera timing / spec)
        t_act = float(e["t"])
        if e["type"] == "hit":
            sk = (sh.get("camera_spec") or {}).get("shake")
            if isinstance(sk, dict):
                from .camera import _at
                t_act = _at(sk.get("at"), sh["frames"] / fps, 0.0)
            elif sh.get("camera") == "shake":
                t_act = float((sh.get("camera_timing") or {}).get("start", t_act))
        f_act = sh["start_frame"] + t_act * fps
        o = _nearest(ons, f_act / fps)
        off = None if o is None else round(o * fps - f_act, 3)
        rows.append({"type": e["type"], "shot": sh["id"], "action_frame": round(f_act, 2), "offset_frames": off,
                     "ok": bool(off is not None and abs(off) <= FRAME_TOL)})
    return {"events": rows, "ok": all(r["ok"] for r in rows)}


def beats(plan, stems, tel, fps):
    g = plan.get("beats") or {}
    grid = g.get("beats") or []
    out = {"source": g.get("source"), "tempo": g.get("tempo"), "cuts": [], "sfx": []}
    if not grid:
        out["ok"] = True
        return out
    starts = {s["index"]: s["start_frame"] for s in (tel or {}).get("shots", [])}
    for c in plan.get("snapped_cuts") or []:
        f = starts.get(c["shot"])
        if f is None:
            continue
        b = sound.nearest_beat(f / fps, grid, 1.0)
        off = None if b is None else round((f / fps - b) * fps, 3)
        out["cuts"].append({"shot": c["shot"], "cut_frame": f, "beat": b, "offset_frames": off,
                            "ok": bool(off is not None and abs(off) <= FRAME_TOL)})
    so = onsets(stems.get("sfx", np.zeros(1)))
    for c in plan.get("snapped_sfx") or []:
        o = _nearest(so, c["beat"])
        off = None if o is None else round((o - c["beat"]) * fps, 3)
        out["sfx"].append({"name": c["name"], "beat": c["beat"], "onset_s": o, "offset_frames": off,
                           "ok": bool(off is not None and abs(off) <= FRAME_TOL)})
    # the beat tracker on the music stem finds the grid (tempo within 2 %, >= 80 % of beats within 1 frame)
    mus = stems.get("music")
    if mus is not None and float(np.abs(mus).max()) > 0:
        tempo, det, method = sound.detect_beats(mus, SR)
        pk = float(np.abs(mus).max())

        def playing(b):        # a beat where the bed is muted (shot `music: false`, a quiet window) is not judged
            seg = mus[max(0, int((b - .02) * SR)):int((b + .12) * SR)]
            return len(seg) and float(np.abs(seg).max()) > pk * .1
        live = [b for b in grid if b < len(mus) / SR - .5 and playing(b)]
        hit = 0
        for b in live:
            nb = sound.nearest_beat(b, det, 1.0) if det else None
            hit += nb is not None and abs(nb - b) * fps <= FRAME_TOL
        tot = len(live)
        out["detected"] = {"method": method, "tempo": tempo, "share_on_grid": round(hit / max(1, tot), 3),
                           "tempo_ratio": round(tempo / g["tempo"], 4) if g.get("tempo") else None}
    ok = all(r["ok"] for r in out["cuts"] + out["sfx"])
    det = out.get("detected")
    if det and g.get("source") == "synth":
        ok = ok and abs(det["tempo_ratio"] - 1) <= .02 and det["share_on_grid"] >= .8
    out["ok"] = bool(ok)
    return out


def ambience_floor(plan, stems, mix_gain=1.0):
    """The ambience stem's short-term (3 s, or the gap) loudness in gaps between lines and outside quiet windows."""
    a = stems.get("ambience")
    if a is None or not plan.get("ambience"):
        return {"gaps": [], "ok": True}
    busy = [(w["t0"] - .3, w["t1"] + .3) for w in plan.get("lines") or []] + [tuple(q) for q in plan.get("quiet") or []]
    busy.sort()
    total = len(a) / SR
    gaps, t = [], 0.0
    for b0, b1 in busy:
        if b0 - t >= .6:
            gaps.append((t, b0))
        t = max(t, b1)
    if total - t >= .6:
        gaps.append((t, total))
    kw = sound.k_weight(np.asarray(a, np.float64))
    rows = []
    for g0, g1 in gaps:
        L = _lufs_seg(kw, int(g0 * SR), int(min(g1, g0 + 3.0) * SR))
        rows.append({"from": round(g0, 2), "to": round(g1, 2), "lufs_s": round(L, 1) if math.isfinite(L) else None,
                     "ok": bool(math.isfinite(L) and FLOOR[0] <= L <= FLOOR[1])})
    return {"gaps": rows, "range": list(FLOOR), "ok": all(r["ok"] for r in rows)}


def stems_sum(stems, mix):
    s = sum(v.astype(np.float64) for v in stems.values())
    n = min(len(s), len(mix))
    if n < SR // 10:
        return {"corr": None, "ok": False}
    a, b = s[:n], np.asarray(mix[:n], np.float64)
    c = float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-12))
    return {"corr": round(c, 5), "ok": bool(c >= .99)}


def measure(video):
    video = Path(video)
    plan, stems, tel = load(video)
    fps = (tel or {}).get("fps") or 30
    mix = decode_audio(video)
    loud = loudness(video)
    prog = loud["lufs"] if loud["lufs"] is not None else -14.0
    rep = {"video": str(video), "fps": fps,
           "voice_priority": voice_priority(plan, stems),
           "footsteps": footsteps(plan, stems, tel, fps) if tel else {"ok": False, "why": "no telemetry"},
           "climax": climax(plan, stems, mix, prog, fps),
           "loudness": loud,
           "impacts": impacts(plan, stems, tel, fps),
           "beats": beats(plan, stems, tel, fps),
           "ambience_floor": ambience_floor(plan, stems),
           "stems_sum": stems_sum(stems, mix)}
    rep["gate"] = {k: rep[k]["ok"] for k in ("voice_priority", "footsteps", "climax", "loudness")}
    rep["extra"] = {k: rep[k]["ok"] for k in ("impacts", "beats", "ambience_floor", "stems_sum")}
    rep["ok"] = all(rep["gate"].values())
    return rep
