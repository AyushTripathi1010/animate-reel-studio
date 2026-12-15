"""S11 lip-sync gate (G8) on a format-2 render's telemetry (`<video>.direction.json` with its `lipsync` block):

* shapes: every spoken line uses >= MIN_SHAPES of the four mouth shapes (closed, small, wide, round) while it is
  spoken (from the first to the last open frame; each shape held >= lipsync.MIN_HOLD frames in all), both in the
  audio's shape track and in the shapes drawn on the speaker;
* gaps: in every pause inside a line (>= lipsync.PAUSE_MIN s of silence) the speaker's drawn mouth is closed on
  every frame whose (lead-shifted) audio lies wholly inside the pause;
* stress: on every stressed syllable the speaker's brows rise >= BROW_MIN (brow units) above their level just
  before the pulse (same mood), and no brow pulse runs without a stressed syllable;
* hold: no drawn mouth shape on a speaker lasts a single frame while the mood stays the same (a flicker).

The synthetic vowel test (lipsync.vowel_test) and the per-line shape count on a folder of real lines
(`lines_check`) run without a render.
"""
import math
from collections import defaultdict
from pathlib import Path

from . import lipsync
from .acting_gate import _visible

MIN_SHAPES = 3
BROW_MIN = .2
CLOSED_DRAWN = {"closed", "flat", "smirk", "crooked", "pursed", "wavy"}
# the drawn mouths of one audio shape in different moods (engine/rig.py VIS_WIDE / VIS_SMALL): one family each
DRAWN_FAMILY = {"grin": "wide", "shout": "wide", "teeth": "small"}


def _speaker_frames(tel):
    """-> {shot index: [(frame record, speaker char record or None)]} for the spoken shots."""
    blk = (tel.get("lipsync") or {}).get("shots") or {}
    out = defaultdict(list)
    for fr in tel["frames"]:
        key = str(fr["s"])
        if key not in blk:
            continue
        sp = blk[key]["speaker"]
        ch = next((c for c in fr.get("chars") or () if c["id"] == sp and c.get("talk")), None)
        out[fr["s"]].append((fr, ch))
    return out


def _span(vis):
    """Index range [a, b) of a track from its first to its last non-closed frame."""
    idx = [i for i, c in enumerate(vis) if c != "C"]
    return (idx[0], idx[-1] + 1) if idx else (0, 0)


def _shape_count(names):
    c = defaultdict(int)
    for n in names:
        c[n] += 1
    return {k: v for k, v in c.items() if v >= lipsync.MIN_HOLD}


def check(tel):
    blk = tel.get("lipsync") or {}
    shots = blk.get("shots") or {}
    fps = float(tel["fps"])
    w, h = tel["width"], tel["height"]
    lead_frames = int(blk.get("lead_frames", lipsync.LEAD_FRAMES))
    per = _speaker_frames(tel)
    shapes_rows, gap_bad, gap_n, stress_rows, flick = [], [], 0, [], []
    invisible = 0
    for key, L in sorted(shots.items(), key=lambda kv: int(kv[0])):
        si = int(key)
        rows = per.get(si, [])
        lead = float(L["lead"])
        a, b = _span(L["vis"])
        track = _shape_count(lipsync.DECODE[c] for c in L["vis"][a:b])
        drawn = []
        seq = []
        for fr, ch in rows:
            if ch is None or not _visible(ch, w, h):
                if ch is None:
                    invisible += 1
                seq.append(None)
                continue
            act = ch["act"]
            # the shot time from the frame number (telemetry rounds t to 1 ms: t - lead could land a hair under a
            # frame boundary the renderer, with the exact time, put on the other side)
            tl = round(fr["t"] * fps) / fps - lead
            j = int(math.floor(tl * fps + 1e-6)) + lead_frames       # the analysis frame shown (lipsync.at)
            if a <= j < b and act.get("vis") is not None:
                drawn.append(act["mouth_shape"])
            # the hold check compares shape families: the closed-lip drawings (closed, pursed, flat, ...) are one
            # shape, and so are a mood's drawings of one open shape (wide / grin / shout): a mood blend may switch
            # the drawing of a held shape from one frame to the next
            fam = "closed" if act["mouth_shape"] in CLOSED_DRAWN else DRAWN_FAMILY.get(act["mouth_shape"],
                                                                                        act["mouth_shape"])
            seq.append((fam, ch.get("mood"), act.get("vis") is not None))
            # gaps: the frame's audio (shifted by the lead) lies wholly inside a pause
            for s0, e0 in L["pauses"]:
                if s0 - 1e-6 <= j / fps and (j + 1) / fps <= e0 + 1e-6:
                    gap_n += 1
                    if act["mouth_open"] or act["mouth_shape"] not in CLOSED_DRAWN:
                        gap_bad.append({"f": fr["f"], "shot": L["id"], "shape": act["mouth_shape"],
                                        "pause": [s0, e0]})
                    break
        dshapes = _shape_count(drawn)
        row = {"shot": L["id"], "speaker": L["speaker"], "track": track, "drawn": dshapes,
               "ok": len(track) >= MIN_SHAPES and len(dshapes) >= MIN_SHAPES}
        if not drawn:
            # a voice-over (a loudspeaker, an off-screen voice): nobody's mouth moves to it; the track is judged alone
            row.update(drawn=None, ok=len(track) >= MIN_SHAPES, skipped="speaker not talking on screen")
        shapes_rows.append(row)
        # hold: single-frame drawn shapes with the mood unchanged, while the lip sync drives the mouth
        for k in range(1, len(seq) - 1):
            p, c, n = seq[k - 1], seq[k], seq[k + 1]
            if None in (p, c, n) or not c[2]:
                continue
            if c[0] != p[0] and c[0] != n[0] and p[1] == c[1] == n[1]:
                flick.append({"f": rows[k][0]["f"], "shot": L["id"], "shape": c[0], "around": [p[0], n[0]]})
        # stress: brow at the nucleus vs just before the pulse
        by_f = {int(round(fr["t"] * fps)): (fr, ch) for fr, ch in rows}
        for t0, strength in L["stress"]:
            fk = int(round((lead + t0) * fps))
            if fk not in by_f or by_f[fk][1] is None or not _visible(by_f[fk][1], w, h):
                stress_rows.append({"shot": L["id"], "t": t0, "skipped": "speaker not visible / not in the shot"})
                continue
            fr, ch = by_f[fk]
            peak = max((by_f[q][1]["act"]["face"][1] for q in range(fk - 1, fk + 3)
                        if q in by_f and by_f[q][1] is not None and "act" in by_f[q][1]), default=None)
            base = None
            for q in range(fk - 1, fk - 30, -1):
                if q not in by_f or by_f[q][1] is None or "act" not in by_f[q][1]:
                    break
                c = by_f[q][1]
                if c["act"].get("stress", 0.0) < .02 and c.get("mood") == ch.get("mood") and "w" not in c["act"]:
                    base = c["act"]["face"][1]
                    break
            if base is None:
                # no unstressed frame before it (a stress at the very start): the brow without the pulse
                from .acting import STRESS_BROW
                base = ch["act"]["face"][1] - STRESS_BROW * ch["act"].get("stress", 0.0)
            rise = round(float(peak - base), 3) if peak is not None else None
            stress_rows.append({"shot": L["id"], "t": t0, "f": fr["f"], "strength": strength, "rise": rise,
                                "ok": rise is not None and rise >= BROW_MIN})
    # no pulse without a stressed syllable: every frame with a stress value lies within a pulse of a stressed t
    stray = 0
    for si, rows in per.items():
        L = shots[str(si)]
        for fr, ch in rows:
            if ch is None or "act" not in ch:
                continue
            if ch["act"].get("stress", 0.0) > .02:
                tl = fr["t"] - float(L["lead"])
                if not any(-lipsync.STRESS_RISE - .05 <= tl - t0 <= lipsync.STRESS_HOLD + lipsync.STRESS_FALL + .05
                           for t0, _ in L["stress"]):
                    stray += 1
    judged = [r for r in stress_rows if "ok" in r]
    rep = {
        "shapes": {"pass": bool(shapes_rows) and all(r["ok"] for r in shapes_rows), "rows": shapes_rows,
                   "min_track": min((len(r["track"]) for r in shapes_rows), default=0),
                   "min_drawn": min((len(r["drawn"]) for r in shapes_rows if r["drawn"] is not None), default=0),
                   "voice_over": sum(1 for r in shapes_rows if r["drawn"] is None)},
        "gaps": {"pass": not gap_bad, "frames": gap_n, "open": len(gap_bad), "bad": gap_bad[:20],
                 "pauses": sum(len(L["pauses"]) for L in shots.values())},
        "stress": {"pass": bool(judged) and all(r["ok"] for r in judged) and stray == 0, "rows": stress_rows,
                   "n": len(judged), "skipped": len(stress_rows) - len(judged), "stray_frames": stray,
                   "min_rise": min((r["rise"] for r in judged if r["rise"] is not None), default=None)},
        "hold": {"pass": not flick, "flickers": len(flick), "bad": flick[:20]},
        "lines": len(shots), "speaker_absent_frames": invisible,
    }
    rep["pass"] = all(rep[k]["pass"] for k in ("shapes", "gaps", "stress", "hold"))
    return rep


def lines_check(paths, speakers=None, fps=30):
    """Shape count per real line (no render): paths of line audio; speakers: {path: speaker} (default: the part of
    the file name after the first '_', e.g. 03_pappu -> pappu) -> {"pass", "rows"}."""
    from . import audio, SR
    lines = []
    for p in paths:
        p = Path(p)
        sp = (speakers or {}).get(str(p)) or (p.stem.split("_", 1)[1] if "_" in p.stem else p.stem)
        lines.append((p.stem, audio.load_line(p, p.stem), SR, sp))
    res = lipsync.analyze_lines(lines, fps)
    rows = []
    for lid, L in res.items():
        a, b = _span(L["vis"])
        c = _shape_count(lipsync.DECODE[ch] for ch in L["vis"][a:b])
        rows.append({"line": lid, "shapes": len(c), "counts": c, "pauses": L["pauses"], "stress": L["stress"],
                     "dur": L["dur"], "vis": L["vis"], "ok": len(c) >= MIN_SHAPES})
    return {"pass": bool(rows) and all(r["ok"] for r in rows), "rows": rows,
            "min_shapes": min((r["shapes"] for r in rows), default=0)}


def format_report(rep, vowel=None, lines=None):
    s, g, st, ho = rep["shapes"], rep["gaps"], rep["stress"], rep["hold"]
    out = [f"S11 lip-sync gate: {'PASS' if rep['pass'] and (vowel is None or vowel['pass']) and (lines is None or lines['pass']) else 'FAIL'}"]
    if vowel is not None:
        bad = [r for r in vowel["rows"] if not r["ok"]]
        out.append(f"  vowels  {'pass' if vowel['pass'] else 'FAIL'}: {len(vowel['rows'])} synthetic segments "
                   f"(a i e -> wide, o u -> round, s -> small, silence and m -> closed; 3 voices), "
                   f"min share {min(r['share'] for r in vowel['rows'])}" + (f", bad {bad[:4]}" if bad else ""))
    if lines is not None:
        out.append(f"  lines   {'pass' if lines['pass'] else 'FAIL'}: {len(lines['rows'])} real lines, shapes per line "
                   f"min {lines['min_shapes']} (limit {MIN_SHAPES})")
        out += [f"            {r['line']}: {r['shapes']} {r['counts']} pauses {r['pauses']} stress "
                f"{[round(float(t), 2) for t, _ in r['stress']]}" for r in lines["rows"]]
    out.append(f"  shapes  {'pass' if s['pass'] else 'FAIL'}: {len(s['rows'])} spoken shots, track min {s['min_track']}, "
               f"drawn min {s['min_drawn']} (limit {MIN_SHAPES}; {s.get('voice_over', 0)} voice-over line(s) judged "
               f"on the track alone)")
    out += [f"            {r['shot']}: track {r['track']} drawn {r['drawn'] if r['drawn'] is not None else r['skipped']}"
            for r in s["rows"]]
    out.append(f"  gaps    {'pass' if g['pass'] else 'FAIL'}: {g['pauses']} pauses, {g['frames']} speaker frames inside "
               f"them, {g['open']} with the mouth open")
    out += [f"            {r}" for r in g["bad"][:6]]
    out.append(f"  stress  {'pass' if st['pass'] else 'FAIL'}: {st['n']} stressed syllables judged ({st['skipped']} "
               f"skipped: speaker off screen), brow rise min {st['min_rise']} (limit {BROW_MIN}), "
               f"{st['stray_frames']} stray pulse frames")
    out += [f"            {r}" for r in st["rows"] if not r.get("ok", True)][:6]
    out.append(f"  hold    {'pass' if ho['pass'] else 'FAIL'}: {ho['flickers']} single-frame mouth shapes")
    out += [f"            {r}" for r in ho["bad"][:6]]
    return "\n".join(out)
