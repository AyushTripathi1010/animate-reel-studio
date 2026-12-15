"""S10 acting gate (video-direction skill §9 + §8 group / listener rules), measured on telemetry (the `act` record
engine/acting.record writes for every format-2 character, every frame):

* blinks: per character and shot, the gaps between blink onsets are 2-4 s (one frame of tolerance), and no visible
  stretch of 4 s or more passes without a blink;
* alive: in every 1 s window of a character's time on screen something visible changes: a tracked point (head,
  neck, shoulders, elbows, hands, pelvis, knees, pupils; feet-relative, so camera moves do not count) moves at
  least ALIVE_PX output px, or a blink / mouth change on a face at least FACE_MIN_PX tall, or a face parameter
  change of at least .1 on a face at least FACE_PARAM_PX tall;
* listener: while someone speaks (a shot with a speaker), every other visible human that is not talking has the
  mouth closed (no lip-sync level and a closed mouth shape) on every frame;
* overshoot: every mood change whose largest moving channel travels >= MIN_TRAVEL_PX shows an overshoot of at
  least OVERSHOOT_MIN of the move before it settles (and the anticipation dip is reported);
* waves: group reactions start 3-6 frames apart, leader first (onset frames as drawn);
* emotion: every mood change moves at least two acting channels (eyes, brows, mouth, body, hands) that start
  within 4 frames of each other (skill §9: act with eyes, brows, mouth and hands together; SKILL_GAP_ANALYSIS
  9.1: >= 2 channels change within 4 frames). The report keeps every channel's start and the full spread.
"""
import math

import numpy as np

ALIVE_PX = 2.0
FACE_MIN_PX = 24.0
FACE_PARAM_PX = 60.0
BLINK_MIN, BLINK_MAX = 2.0, 4.0
MIN_TRAVEL_PX = 4.0
OVERSHOOT_MIN = .03
BIG_MOVE_PX = 40.0            # a channel moving this far always counts (the overshoot is looked for on it)
WAVE_GAP = (3, 6)
CHANNEL_START_FRAMES = 4


def _visible(ch, w, h):
    if ch.get("opacity", 1.0) <= .05 or ch.get("offscreen") or "act" not in ch:
        return False
    f = ch["face"]
    b = ch.get("body") or f
    x0, y0 = min(f[0], b[0]), min(f[1], b[1])
    x1, y1 = max(f[2], b[2]), max(f[3], b[3])
    return x1 > 0 and y1 > 0 and x0 < w and y0 < h


def tracks(tel):
    """-> {(shot, id, i): [(frame, t, ch)]} visible characters, in frame order."""
    w, h = tel["width"], tel["height"]
    out = {}
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            if not _visible(ch, w, h):
                continue
            out.setdefault((fr["s"], ch["id"], ch.get("i", 0)), []).append((fr["f"], fr["t"], ch))
    return out


def _kq(ch):
    r = ch.get("rig") or {}
    return float(r.get("k") or 1.0)


def _face_h(ch):
    f = ch["face"]
    return f[3] - f[1]


def _pts(ch):
    q = ch["act"].get("q") or []
    return np.asarray(q, float).reshape(-1, 2) * _kq(ch) if q else np.zeros((0, 2))


def _change(a, b):
    """Visible change between two frames of one character (output px, or a flag value)."""
    pa, pb = _pts(a), _pts(b)
    d = 0.0
    if len(pa) and len(pa) == len(pb):
        d = float(np.max(np.hypot(*(pa - pb).T)))
    fh = min(_face_h(a), _face_h(b))
    A, B = a["act"], b["act"]
    if fh >= FACE_MIN_PX:
        if abs(A["blink"] - B["blink"]) >= .5:
            d = max(d, 99.0)
        if A["mouth_shape"] != B["mouth_shape"] or abs(a.get("mouth", 0) - b.get("mouth", 0)) >= .15:
            d = max(d, 99.0)
    if fh >= FACE_PARAM_PX and max(abs(x - y) for x, y in zip(A["face"], B["face"])) >= .1:
        d = max(d, 99.0)
    return d


def blinks(tel):
    fps = tel["fps"]
    rows, bad = [], []
    tol = 1.0 / fps + 1e-6
    for key, tr in tracks(tel).items():
        if tr[0][2]["act"].get("q") is None:
            continue
        on, prev = [], 0.0
        for f, t, ch in tr:
            b = ch["act"]["blink"]
            if b > 0 and prev <= 0:
                on.append(t)
            prev = b
        span = (tr[0][1], tr[-1][1] + 1.0 / fps)
        iv = [round(b - a, 3) for a, b in zip(on, on[1:])]
        lead = round((on[0] if on else span[1]) - span[0], 3)
        trail = round(span[1] - (on[-1] if on else span[0]), 3)
        ok = all(BLINK_MIN - tol <= x <= BLINK_MAX + tol for x in iv) and lead <= BLINK_MAX + tol and \
            trail <= BLINK_MAX + tol
        row = {"shot": key[0], "who": key[1], "i": key[2], "blinks": len(on), "intervals": iv, "lead": lead,
               "trail": trail, "pass": ok}
        rows.append(row)
        if not ok:
            bad.append(row)
    allv = [x for r in rows for x in r["intervals"]]
    return {"n": len(rows), "intervals": len(allv), "min": min(allv) if allv else None,
            "max": max(allv) if allv else None, "bad": bad, "rows": rows, "pass": not bad}


def alive(tel, win_s=1.0, thr=ALIVE_PX):
    fps = tel["fps"]
    n = max(2, int(round(win_s * fps)))
    rows, bad = [], []
    worst = None
    for key, tr in tracks(tel).items():
        # split into runs of consecutive frames
        runs, cur = [], [tr[0]]
        for a, b in zip(tr, tr[1:]):
            if b[0] == a[0] + 1:
                cur.append(b)
            else:
                runs.append(cur); cur = [b]
        runs.append(cur)
        frozen, low = [], None
        for run in runs:
            if len(run) < n:
                continue
            for j in range(len(run) - n + 1):
                a = run[j][2]
                m = max(_change(a, run[g][2]) for g in range(j + 1, j + n))
                low = m if low is None else min(low, m)
                if m < thr:
                    frozen.append(run[j][0])
        row = {"shot": key[0], "who": key[1], "i": key[2], "frames": len(tr),
               "min_change_px": None if low is None else round(low, 2), "frozen_windows": len(frozen),
               "first_frozen": frozen[:3], "pass": not frozen}
        rows.append(row)
        if frozen:
            bad.append(row)
        if low is not None and low < 99:
            worst = low if worst is None else min(worst, low)
    return {"n": len(rows), "windows_frozen": sum(r["frozen_windows"] for r in rows),
            "min_change_px": None if worst is None else round(worst, 2), "bad": bad, "rows": rows, "pass": not bad}


def listener(tel):
    spk = {s["index"]: s.get("speaker") for s in tel.get("shots", [])}
    n, bad = 0, []
    w, h = tel["width"], tel["height"]
    for fr in tel["frames"]:
        sp = spk.get(fr["s"])
        if not sp:
            continue
        for ch in fr.get("chars", []):
            if ch["id"] == sp or ch.get("talk") or not _visible(ch, w, h) or not ch["act"].get("q") or \
                    len(ch["act"]["q"]) < 10:          # humans only (the rig record of a dog / ghost is 2 points)
                continue
            n += 1
            a = ch["act"]
            if a["mouth_open"] or ch.get("mouth", 0) > 0:
                bad.append({"f": fr["f"], "who": ch["id"], "shape": a["mouth_shape"], "mouth": ch.get("mouth", 0)})
    return {"n": n, "open": len(bad), "bad": bad[:20], "pass": not bad}


def _channels(ch):
    """Named acting channels of one frame -> {name: vector (px-equivalent)}."""
    a = ch["act"]
    fh = _face_h(ch)
    p = _pts(ch)
    face = np.asarray(a["face"], float) * fh * .25
    out = {"eyes": face[[0, 5]], "brows": face[[1, 2, 4]], "mouth": np.array([face[3]]),
           "body": np.array([a["lean"], a["hp"], a["tilt"]]) * fh}
    if len(p) >= 13:
        out["hands"] = p[[3, 4, 6, 7]].ravel()
        out["head"] = p[[0, 1]].ravel()
        for j, x in enumerate(p.ravel()):
            out[f"q{j}"] = np.array([x])
        for j in range(len(p)):
            out[f"p{j}"] = p[j]
    return out


def transitions(tel):
    """-> list of mood changes: {shot, who, i, onset, frames [(f, ch)], pre (f, ch) the frame before, post (f, ch) the
    first settled frame}. Changes cut by the shot end are left out."""
    from . import acting
    busy = {}           # frame -> characters in a contact action's moving phase (its own curves own the body)
    for fr in tel["frames"]:
        for c in fr.get("contacts", []) or []:
            if c.get("phase") not in (None, "before", "after"):
                busy.setdefault(fr["f"], set()).update(c.get("who") or [])
    out = []
    for key, tr in tracks(tel).items():
        by_on = {}
        for idx, (f, t, ch) in enumerate(tr):
            on = ch["act"].get("onset")
            if on is not None:
                by_on.setdefault(on, []).append(idx)
        for on, idxs in sorted(by_on.items()):
            i0 = idxs[0]
            if i0 == 0 or tr[i0 - 1][0] != tr[i0][0] - 1:
                continue
            mood = tr[i0][2]["mood"]
            L = acting.curve_len(acting.profile(mood))
            post = next((j for j in idxs if tr[j][2]["act"].get("w") is None and
                         (tr[j][2]["act"].get("tau") or 0) >= L - 1e-6), None)
            if post is None:
                continue
            frames = [(tr[j][0], tr[j][2]) for j in range(i0, post + 1)]
            if len(frames) != tr[post][0] - tr[i0][0] + 1:
                continue
            out.append({"shot": key[0], "who": key[1], "i": key[2], "onset": on, "mood": mood,
                        "from": tr[i0][2]["act"].get("from"), "wave": tr[i0][2]["act"].get("wave"),
                        "onset_f": tr[i0][0], "pre": (tr[i0 - 1][0], tr[i0 - 1][2]), "post": (tr[post][0], tr[post][2]),
                        "frames": frames,
                        "in_action": any(key[1] in busy.get(f, ()) for f, _ in frames)})
    return out


def overshoot(tel, trans=None):
    """Every mood change shows an overshoot: on the channels that move at least MIN_TRAVEL_PX (and at least 15 % of
    the biggest move or BIG_MOVE_PX, so an arm swinging on a long arc does not hide the face and the body), the
    trajectory projected on its own move (0 = before, 1 = settled) peaks at >= 1 +
    OVERSHOOT_MIN on at least one of them. A channel stopped at its target (a hand that reaches the neck) shows no
    overshoot itself; the report keeps both the biggest move and the best channel."""
    trans = transitions(tel) if trans is None else trans
    rows, bad, small, busy = [], [], 0, 0
    for tr in trans:
        if tr["in_action"]:
            busy += 1
            continue
        c0 = _channels(tr["pre"][1])
        c1 = _channels(tr["post"][1])
        trav = {k: float(np.linalg.norm(c1[k] - c0[k])) for k in OVER_CH if k in c0 and k in c1}
        big = max(trav.values()) if trav else 0.0
        if big < MIN_TRAVEL_PX:
            small += 1
            continue
        chans = {}
        for k, tv in trav.items():
            if tv < max(MIN_TRAVEL_PX, min(.15 * big, BIG_MOVE_PX)):
                continue
            dv = c1[k] - c0[k]
            sv = [float(np.dot(_channels(ch)[k] - c0[k], dv) / (tv * tv)) for _, ch in tr["frames"]]
            jp = int(np.argmax(sv))
            chans[k] = (max(sv) - 1.0, -min([0.0] + sv[:jp]), jp, tv, abs(sv[-1] - 1.0))
        best = max(chans, key=lambda k: chans[k][0])
        top = max(chans, key=lambda k: chans[k][3])
        ov, an, jp, tv, se = chans[best]
        row = {"shot": tr["shot"], "who": tr["who"], "from": tr["from"], "to": tr["mood"], "onset_f": tr["onset_f"],
               "channel": best, "travel_px": round(tv, 1), "overshoot": round(ov, 3), "anticipation": round(an, 3),
               "peak_frame": tr["frames"][jp][0], "settled": round(se, 3),
               "biggest": {"channel": top, "travel_px": round(chans[top][3], 1),
                           "overshoot": round(chans[top][0], 3)},
               "channels_over": sorted(k for k, v in chans.items() if v[0] >= OVERSHOOT_MIN),
               "pass": ov >= OVERSHOOT_MIN}
        rows.append(row)
        if not row["pass"]:
            bad.append(row)
    ov = [r["overshoot"] for r in rows]
    return {"n": len(rows), "small": small, "in_action": busy, "min": min(ov) if ov else None,
            "max": max(ov) if ov else None,
            "with_anticipation": sum(1 for r in rows if r["anticipation"] >= .01), "bad": bad, "rows": rows,
            "pass": not bad}


def waves(tel, trans=None):
    trans = transitions(tel) if trans is None else trans
    first = {}
    for fr in tel["frames"]:
        for ch in fr.get("chars", []):
            a = ch.get("act") or {}
            if a.get("wave") is not None and a.get("onset") is not None:
                k = (fr["s"], a["wave"][0])
                first.setdefault(k, {})
                key = (a["wave"][1], ch["id"])
                if key not in first[k]:
                    first[k][key] = fr["f"]
    rows, bad = [], []
    for (s, g), m in sorted(first.items()):
        order = sorted(m.items())
        fs = [f for _, f in order]
        gaps = [b - a for a, b in zip(fs, fs[1:])]
        ok = len(fs) >= 2 and all(WAVE_GAP[0] <= x <= WAVE_GAP[1] for x in gaps)
        row = {"shot": s, "wave": g, "order": [w for (_, w), _ in order], "onset_frames": fs, "gaps": gaps, "pass": ok}
        rows.append(row)
        if not ok:
            bad.append(row)
    return {"n": len(rows), "bad": bad, "rows": rows, "pass": not bad}


EMO_CH = ("eyes", "brows", "mouth", "body", "hands")
# channels the overshoot is measured on: driven directly by the acting curve (head, hands, pupils, face, body angles;
# elbows and knees are IK results and bend non-linearly)
OVER_CH = ("p0", "p4", "p7", "p11", "p12", "eyes", "brows", "mouth", "body")


def emotion(tel, trans=None, eps=.6):
    """Every mood change moves >= 2 acting channels that start within CHANNEL_START_FRAMES frames of each other
    (a channel starts on the first frame it has covered 5 % of its move, either way: the anticipation counts)."""
    trans = transitions(tel) if trans is None else trans
    rows, bad, busy = [], [], 0
    for tr in trans:
        if tr["in_action"]:
            busy += 1
            continue
        c0 = _channels(tr["pre"][1])
        c1 = _channels(tr["post"][1])
        shape_change = tr["pre"][1]["act"]["mouth_shape"] != tr["post"][1]["act"]["mouth_shape"]
        moved, starts = [], {}
        for k in EMO_CH:
            if k not in c0 or k not in c1:
                continue
            dv = c1[k] - c0[k]
            big = float(np.max(np.abs(dv))) >= eps * (3 if k == "hands" else 1)
            if not big and not (k == "mouth" and shape_change):
                continue
            moved.append(k)
            n2 = float(np.dot(dv, dv))
            if n2 < 1e-9:
                continue
            for f, ch in tr["frames"]:
                if abs(float(np.dot(_channels(ch)[k] - c0[k], dv)) / n2) >= .05:
                    starts[k] = f - tr["onset_f"]
                    break
        sp = (max(starts.values()) - min(starts.values())) if starts else None
        # the largest group of channels starting within CHANNEL_START_FRAMES of each other (G14: a hand nudged a
        # few px by the head turn of a react wave can start a frame or two before a shocked freeze ends; the face
        # and body still act together after it)
        together = []
        for v0 in sorted(set(starts.values())):
            grp = sorted(k for k, v in starts.items() if v0 <= v <= v0 + CHANNEL_START_FRAMES)
            if len(grp) > len(together):
                together = grp
        ok = len(together) >= 2
        row = {"shot": tr["shot"], "who": tr["who"], "from": tr["from"], "to": tr["mood"], "channels": moved,
               "starts": starts, "together": together, "start_spread": sp, "pass": ok}
        rows.append(row)
        if not ok:
            bad.append(row)
    return {"n": len(rows), "in_action": busy, "bad": bad, "rows": rows, "pass": not bad}


def check(tel):
    tr = transitions(tel)
    rep = {"blinks": blinks(tel), "alive": alive(tel), "listener": listener(tel), "overshoot": overshoot(tel, tr),
           "waves": waves(tel, tr), "emotion": emotion(tel, tr)}
    rep["pass"] = all(v["pass"] for v in rep.values())
    return rep


def format_report(rep):
    b, a, l, o, w, e = (rep[k] for k in ("blinks", "alive", "listener", "overshoot", "waves", "emotion"))
    lines = [f"S10 acting gate: {'PASS' if rep['pass'] else 'FAIL'}",
             f"  blinks    {'pass' if b['pass'] else 'FAIL'}: {b['n']} character-shots, {b['intervals']} intervals, "
             f"min {b['min']} s, max {b['max']} s (limit {BLINK_MIN}-{BLINK_MAX} s)"]
    lines += [f"            {r}" for r in b["bad"][:6]]
    lines.append(f"  alive     {'pass' if a['pass'] else 'FAIL'}: {a['n']} character-shots, {a['windows_frozen']} frozen "
                 f"1 s windows, weakest window {a['min_change_px']} px (limit {ALIVE_PX} px)")
    lines += [f"            {r}" for r in a["bad"][:6]]
    lines.append(f"  listener  {'pass' if l['pass'] else 'FAIL'}: {l['n']} listener frames, {l['open']} with the mouth open")
    lines += [f"            {r}" for r in l["bad"][:6]]
    lines.append(f"  overshoot {'pass' if o['pass'] else 'FAIL'}: {o['n']} mood changes measured ({o['small']} too small), "
                 f"overshoot {o['min']}..{o['max']} of the move, {o['with_anticipation']} with an anticipation dip, "
                 f"{o['in_action']} inside a contact action (not judged)")
    lines += [f"            {r}" for r in o["bad"][:6]]
    lines.append(f"  waves     {'pass' if w['pass'] else 'FAIL'}: {w['n']} group reaction(s): " +
                 "; ".join(f"shot {r['shot']} {r['order']} gaps {r['gaps']}" for r in w["rows"][:6]))
    tg = [len(r["together"]) for r in e["rows"]]
    lines.append(f"  emotion   {'pass' if e['pass'] else 'FAIL'}: {e['n']} mood changes move >= 2 channels starting "
                 f"within {CHANNEL_START_FRAMES} frames (together: min {min(tg) if tg else None}, max "
                 f"{max(tg) if tg else None} of 5; {e['in_action']} inside a contact action)")
    lines += [f"            {r}" for r in e["bad"][:6]]
    return "\n".join(lines)
