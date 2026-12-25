"""Render an episode: audio timing -> shot lengths -> frames piped to ffmpeg.

    render_episode(episode, audio_dir, out_mp4, censor=True, progress=None, root=ROOT, levels=True,
                   fps=None, resolution=None, telemetry=None, matte_every=0, workers=None) -> dict
    render_shot_preview(episode, shot_index, out_png, t=None, root=ROOT) -> str
    beep_ranges(episode, line_id, audio_len_s) -> [(start, end)]
    python -m engine.render EPISODE.yaml AUDIO_DIR OUT.mp4 [--no-censor] [--no-levels]

Audio levels (levels=True, the default): every line is trimmed and peak-normalised to 0.8 as before, then scaled
by its style (preset `styles`: whisper quieter, loud soft-limited) and the finished mix is normalised to the preset
`mix` loudness (-14 LUFS integrated, true peak <= -1.5 dBTP). levels=False skips both and gives the exact audio of
the earlier engine (the video frames are the same either way).

Output format (engine/output.py): format-1 episodes render 720x1280 at 24 fps with the earlier encoder settings,
frame for frame as before. `format: 2` (or `renderer: v2`) renders 1080x1920 at 30 fps (24/30/60 per episode) with
the docs/PLATFORM_SPECS.md encoder and AAC 48 kHz stereo, draws in parallel worker processes and writes a
per-frame telemetry sidecar `<video>.direction.json` (engine/telemetry.py) for tools/direction_check.py.
matte_every=n adds a quarter-size matte pass (one flat id per character/prop) every n frames:
`<video>.matte.npz`.
"""
import argparse
import bisect
import copy
import math
from multiprocessing import context as mp_context, spawn as mp_spawn
import os
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import cairo
import numpy as np

from . import ROOT, W, H, FPS, SR
from . import schema, presets as presets_mod, characters as chars_mod, audio, shots as shots_mod
from . import output as output_mod, telemetry as tel_mod
from .anim import tsec

# Bump when the same inputs render differently (the app re-renders videos made by an older version).
# 2: per-style levels, -14 LUFS loudness, whisper look. 3: quiet lines trimmed relative to their own peak.
RENDERER_VERSION = "3"


class MissingAudioError(audio.AudioError):
    def __init__(self, missing, audio_dir):
        self.missing = list(missing)
        super().__init__(f"missing audio for {len(self.missing)} line(s): {', '.join(self.missing)} "
                         f"(expected {audio_dir}/<line_id>.wav)")


# ------------------------------------------------------------------ preparation
def _episode(episode, root):
    if isinstance(episode, (str, Path)):
        return schema.load_episode(episode, root)
    errs = schema.validate_episode(episode, root)
    if errs:
        raise schema.EpisodeError(errs)
    return schema.normalize_episode(episode, root)


def prepare(episode, root=ROOT, fps=None, resolution=None):
    root = Path(root)
    from . import locations
    locations.use(root, Path(episode).parent if isinstance(episode, (str, Path)) else
                  (episode.get("_dir") if isinstance(episode, dict) else None))
    ep = _episode(episode, root)
    spec = output_mod.output_spec(ep, fps, resolution)
    preset = presets_mod.load_preset(ep["genre"], root)
    locations.use(root, ep.get("_dir"), preset)
    m = ep.get("music")
    if m is False:
        preset["music"] = {"instrument": "none"}
    elif isinstance(m, str):
        preset["music"] = dict(preset["music"], file=m)
    elif isinstance(m, dict):
        preset["music"] = presets_mod.deep_merge(preset["music"], m)
    search = [Path(ep["_dir"]) / "characters"] if ep.get("_dir") else []
    figs, chars = {}, {}
    for cid in ep["characters"]:
        cd = (ep.get("character_defs") or {}).get(cid)
        d = dict(cd, id=cid) if isinstance(cd, dict) else chars_mod.load_character(cid, root, search)
        chars[cid] = d
        figs[cid] = chars_mod.build_figure(d)
    bases = [root / "assets" / "user" / ep["id"]]
    if ep.get("_dir"):
        bases.append(Path(ep["_dir"]))
    R = {"ep": ep, "preset": preset, "figs": figs, "chars": chars, "shots": ep["shots"], "root": root,
         "bases": bases, "out": spec}
    if spec.v2:
        from . import rig
        R["v2"] = True
        from . import compat
        R["rev"] = compat.rev(ep)           # older reels keep the framing / holding rules they were made with
        compat.use(R)
        from . import scroll as scroll_mod
        from . import items as items_mod
        items_mod.resolve_episode(ep, compat.modern(R))       # Stage 0a: per-hand held items, `wear:` (ids by alias / nearest match)
        from . import clips as clips_mod
        clips_mod.resolve_episode(ep, spec.fps)       # Stage 0b: `do:` clip names, verb clips, clip fx / thrown items
        scroll_mod.resolve_episode(ep)      # G15: scroll text for the episode language
        from . import hook
        hook.prepare(R)             # B2 (craft_version 2): cold open, shot-1 hook defaults, the hook card
        from . import loop_end
        R["loop"] = loop_end.apply(ep, preset)  # S7 (craft_version 2): a loop's last shot takes shot 1's set-up
        R["loc_warnings"] = resolve_locations(ep, preset, compat.modern(R))
        R["rigs"] = {cid: rig.build(d) for cid, d in chars.items()}
        from . import cutplan
        cutplan.mark_reveals(R)     # B1 (craft_version 2, cut planner on): scrolls reveal whole written lines
        from . import eyeline
        eyeline.annotate(R)         # S7: scene geography (180-degree rule, off-screen eyelines, cut turns)
    return R


def resolve_locations(ep, preset, modern=True):
    """G9 (format 2): every shot / phase / pane background is a legacy background or a YAML location; an unknown
    id is replaced by the preset's default location (else `plain`) and a pack prop held item by its `held_like`
    catalog item. -> warnings (telemetry header `locations.warnings`, direction check `locations`)."""
    from . import backgrounds, locations
    warns = []
    dflt = (preset.get("backgrounds") or {}).get("default") or "plain"
    if dflt not in backgrounds.NAMES and not locations.has(dflt):
        dflt = "plain"

    def fix(where, holder):
        bg = holder.get("background")
        if bg is None or bg in backgrounds.NAMES or locations.has(bg):
            return
        warns.append(f"{where}: unknown location '{bg}' -> '{dflt}' (fallback)")
        holder["background"] = dflt

    def fix_cast(where, cast):
        for e in cast or []:
            h = e.get("held") if isinstance(e, dict) else None
            # engine_rev 1 (engine/compat.py): only the old held items are drawn (a held scroll was dropped then)
            if isinstance(h, str) and h not in schema.HELD_ITEMS and (h not in schema.V2_HELD_ITEMS or not modern):
                pd = locations.prop_def(h)
                if pd is not None and pd.get("held_like") in schema.HELD_ITEMS:
                    e["held"] = pd["held_like"]
                else:
                    warns.append(f"{where}: unknown held item '{h}' (dropped)")
                    e.pop("held", None)
    for s in ep["shots"]:
        w = f"shot {s.get('id')}"
        fix(w, s)
        fix_cast(w, s.get("cast"))
        bp = s.get("background_people", ep.get("background_people"))
        if bp not in (None, False):
            if locations.people_spec(bp) is None:
                warns.append(f"{w}: background_people '{bp}' not understood (none drawn)")
            elif not isinstance(s.get("bg"), dict) or "people" not in s["bg"]:
                s["bg"] = dict(s.get("bg") or {}, people=bp)       # drawn by locations.draw_set (bg layer)
        if s.get("grade") is not None and not locations.grade_known(s.get("grade")):
            warns.append(f"{w}: grade '{s.get('grade')}' unknown (no grade)")
            s.pop("grade", None)
        for ph in s.get("phases") or []:
            fix(w + " phase", ph)
            fix_cast(w + " phase", ph.get("cast"))
        sp = s.get("split")
        for pn in (sp.get("panes") or []) if isinstance(sp, dict) else []:
            fix(w + " pane", pn)
            fix_cast(w + " pane", pn.get("cast"))
    used = sorted({s.get("background") for s in ep["shots"] if s.get("background")})
    for lid in used:
        if locations.has(lid):
            warns += [f"location {lid}: {x}" for x in locations.warnings_for(lid)]
    return warns


def _frames(d, fps=FPS):
    return round(d * fps) / fps


def shot_length(shot, preset, voiced=None, fps=FPS):
    pc = preset["pacing"]
    mn = float(shot.get("min_seconds", pc["min_seconds"]))
    if shot.get("speaker") and voiced is not None:
        d = max(mn, float(shot.get("lead_in", pc["lead_in"])) + voiced + float(shot.get("tail", pc.get("tail", .25))))
    else:
        d = min(mn, float(pc.get("max_seconds", mn))) if not shot.get("speaker") else mn
    return _frames(d, fps)


def estimate_voiced(dialogue):
    """Rough speech length for previews (no audio yet)."""
    return max(.5, len(dialogue.strip()) * .065)


# ------------------------------------------------------------------ beeps
def _find_shot(ep, line_id):
    for s in ep["shots"]:
        if s["id"] == line_id:
            return s
    raise KeyError(f"no line '{line_id}' in episode")


def shot_beep_ranges(shot, dur):
    """Beep ranges in seconds from the first voiced sample of the (trimmed) line audio.

    {start, end} are exact. {word: x} is APPROXIMATE: the word's character position in the dialogue is
    mapped proportionally over the voiced span (padded by 60 ms)."""
    out = []
    text = shot.get("dialogue", "")
    low = text.lower()
    for b in shot.get("beep") or []:
        if "start" in b and "end" in b:
            s, e = float(b["start"]), float(b["end"])
        elif b.get("word"):
            w = str(b["word"]).lower()
            occ = int(b.get("occurrence", 1))
            i = -1
            for _ in range(max(1, occ)):
                i = low.find(w, i + 1)
                if i < 0:
                    break
            if i < 0 or not text:
                continue
            n = len(text)
            s, e = i / n * dur - .06, (i + len(w)) / n * dur + .06
        else:
            continue
        s, e = max(0.0, s), min(dur, e)
        if e > s:
            out.append((round(s, 3), round(e, 3)))
    return out


def beep_ranges(episode, line_id, audio_len_s, root=ROOT):
    """Beep ranges (seconds from the first voiced sample) for one line, given its trimmed audio length."""
    if isinstance(episode, (str, Path)):
        shots = schema.load_episode(episode, root)["shots"]
    else:
        shots = schema.normalize_shots(episode)
    return shot_beep_ranges(_find_shot({"shots": shots}, line_id), float(audio_len_s))


# ------------------------------------------------------------------ audio plan
def _recipe(entry, preset):
    r = {}
    name = entry.get("name")
    if entry.get("file"):
        r = {"type": "file", "path": entry["file"]}
    elif name in (preset.get("sfx") or {}):
        r = copy.deepcopy(preset["sfx"][name])
        if isinstance(r, str):
            r = {"type": "file", "path": r}
    else:
        r = {"type": entry.get("type", name)}
    for k, v in entry.items():
        if k not in ("name", "at", "repeat", "every", "gain", "file", "sound", "gain_db"):
            r[k] = v
    return r


def _sfx_audio(e, R):
    """One shot sfx entry -> (clip | None, info) (engine/soundlib.py sfx_audio): `name:` / `file:` as before,
    `sound: <My sounds id>` and `sound: builtin.<genre>.<name>`; info["g"] is the linear level (gain x gain_db);
    a clip of None is a cue (a copied / not cleared sound that is kept out of the video)."""
    from . import soundlib
    return soundlib.sfx_audio(e, R)


def _near_line(shots, i, words=6):
    """'<speaker>: <first words of the line>' of shot i, else of the nearest spoken shot before it."""
    for j in range(i, -1, -1):
        s = shots[j]
        if s.get("speaker"):
            d = s.get("dialogue")
            if isinstance(d, dict):
                d = next((v for v in d.values() if isinstance(v, str)), "")
            w = str(d or "").split()
            txt = " ".join(w[:words]) + ("..." if len(w) > words else "")
            return f'{str(s["speaker"]).title()}: "{txt}"'
    return None


def cue_record(R, i, tk, e, info):
    c = dict(info["cue"])
    s = R["shots"][i]
    return {"t0": round(tk, 3), "t1": round(tk + float(c.get("duration") or .5), 3), "shot": i + 1,
            "shot_id": s.get("id"), "sound": c["sound"], "name": c.get("name"), "category": c.get("category"),
            "origin": c.get("origin"), "copied_from": c.get("copied_from"), "gain_db": c.get("gain_db") or 0.0,
            "near": _near_line(R["shots"], i)}


def mix_settings(preset):
    """-> (lufs, true_peak) from the preset `mix` block, or None when loudness normalisation is off."""
    m = preset.get("mix")
    if not isinstance(m, dict) or m.get("enabled", True) is False or m.get("lufs") is None:
        return None
    return float(m["lufs"]), float(m.get("true_peak", -1.5))


def build_audio(R, audio_dir, censor, tmp, levels=True):
    preset, shots = R["preset"], R["shots"]
    fps = R["out"].fps if R.get("out") else FPS
    styles = preset.get("styles") if isinstance(preset.get("styles"), dict) else {}
    lines = [s["id"] for s in shots if s.get("speaker")]
    missing = [lid for lid in lines if audio.find_line_audio(audio_dir, lid) is None]
    if missing:
        raise MissingAudioError(missing, audio_dir)
    clips, mouth_clips, durs, voiced_s = [], [], [], []
    lip_lines = []
    for i, s in enumerate(shots):
        if s.get("speaker"):
            a = audio.load_line(audio.find_line_audio(audio_dir, s["id"]), s["id"], tmpdir=tmp)
            lip_lines.append((i, a, SR, s["speaker"]))      # S11: visemes from the clean line (before voice fx)
            voiced = len(a) / SR
            ranges = shot_beep_ranges(s, voiced) if censor else []
            fxs = [audio.VOICE_FX[e["name"]] for e in (s.get("effects") or []) if e.get("name") in audio.VOICE_FX]
            b = audio.apply_beeps(a, ranges) if ranges else None
            for fx in fxs:
                a = fx(a)
                b = fx(b) if b is not None else None
            b = a if b is None else b
            if levels:
                b = audio.style_line(b, styles.get(s.get("style", "normal")))
            clips.append(b); mouth_clips.append(a)
            durs.append(shot_length(s, preset, len(a) / SR, fps))
            voiced_s.append(len(a) / SR)
        else:
            clips.append(np.zeros(1, np.float32)); mouth_clips.append(clips[-1])
            durs.append(shot_length(s, preset, fps=fps))
            voiced_s.append(None)
    from . import deadair
    durs, dead = deadair.trim(R, durs, voiced_s, fps)    # S2 (craft_version 2 only): unmarked silence closed
    v2 = bool(R.get("v2"))
    from . import transitions as trn
    grid, snapped = None, []
    if v2:        # S14: sound leads and smash-cut quiets move the cuts (engine/transitions.py retime)
        from . import sound
        natural = list(durs)
        durs = trn.retime(R, durs, fps)
        S = sound.settings(R)
        durs = sound.retime(R, durs, fps, S)          # G11: the silence before a climax holds the shot before it
        grid = sound.beat_grid(R, sum(durs) + 2.0)
        durs, snapped = sound.snap_cuts(R, durs, fps, grid, S, natural)    # G11: cuts on the beat (opt-in)
    shifts = [trn.audio_shift(R, i) for i in range(len(shots))]
    starts, t0 = [], 0.0
    for d in durs:
        starts.append(t0); t0 += d
    total = t0
    if v2:        # G11 (engine/sound.py): stems, ducking, ambience, action sounds, climax silence, master
        R["_durs"] = list(durs)
        events = []
        for i, s in enumerate(shots):
            if s.get("speaker"):
                at = starts[i] + float(s.get("lead_in", preset["pacing"]["lead_in"])) - shifts[i]
                events.append({"kind": "line", "shot": i, "name": s["id"], "at": round(at, 4)})
        snd = sound.build(R, clips, starts, durs, total, events, fps, levels, grid, snapped)
        lip = None
        if lip_lines:
            from . import lipsync
            lip = lipsync.analyze_lines(lip_lines, fps)
        return {"clips": mouth_clips, "durs": durs, "starts": starts, "total": total, "mix": snd["mix"],
                "loudness": snd["loudness"], "shifts": shifts, "events": events,
                "quiet": [[round(a, 4), round(b, 4)] for a, b in snd["quiet"]],
                "styles": {s["id"]: s.get("style", "normal") for s in shots if s.get("speaker")}, "lipsync": lip,
                "stems": snd["stems"], "sound": dict(snd["info"], deadair=dead) if dead else snd["info"]}
    mix = audio.Mix(total)
    pc = preset["pacing"]
    events = []
    for i, s in enumerate(shots):
        if s.get("speaker"):
            at = starts[i] + float(s.get("lead_in", pc["lead_in"])) - shifts[i]
            mix.put(clips[i], at)
            events.append({"kind": "line", "shot": i, "name": s["id"], "at": round(at, 4)})
        if i and not v2:
            name = (preset["transitions"].get("sfx") or {}).get(s.get("transition"))
            if name and name in preset["sfx"]:
                mix.put(audio.synth(_recipe({"name": name}, preset), R["bases"]),
                        starts[i] + float(preset["transitions"].get("sfx_offset", -.1)))
    if v2:
        for at, name, rec, ty, i in trn.sound_events(R, starts, durs, fps):
            a = audio.synth(rec, R["bases"])
            mix.put(a, at)
            events.append({"kind": "transition", "type": ty, "shot": i, "name": name, "at": round(at, 4),
                           "onset": round(at + trn.onset(a), 4), "recipe": rec})
    cues, credits = [], []
    for i, s in enumerate(shots):
        for e in s.get("sfx") or []:
            a, inf = _sfx_audio(e, R)
            at = tsec(e.get("at", 0), durs[i], unit="sec") - trn.sfx_shift(R, i)
            g = inf["g"]
            for k in range(int(e.get("repeat", 1))):
                tk = starts[i] + at + k * float(e.get("every", .5))
                if a is None:            # My sounds marked copied / not cleared: a cue, never mixed in
                    cues.append(cue_record(R, i, tk, e, inf))
                    continue
                mix.put(a, tk, g)
                if v2:
                    events.append({"kind": "sfx", "shot": i, "name": e.get("name") or e.get("file"),
                                   "at": round(tk, 4)})
            if inf.get("credit") and inf["credit"] not in credits:
                credits.append(inf["credit"])
    if R.get("v2"):                          # contact actions (engine/contact.py): tap, pats, plop, creak
        from . import contact
        for i, s in enumerate(shots):
            for at, _name, rec, g in contact.sfx_events(s, durs[i], preset, fps):
                mix.put(audio.synth(rec, R["bases"]), starts[i] + at, g)

    def muted(t):
        i = bisect.bisect_right(starts, t) - 1
        return i >= 0 and i < len(shots) and shots[i].get("music", True) is False
    bed = audio.music_bed(preset.get("music"), total, muted, R["bases"])
    mix.put(bed[:len(mix.a)], 0)
    quiet = trn.quiet_windows(R, starts)
    if quiet:            # S14 smash cut: near silence before the cut, the hit on it
        trn.duck(mix.a, quiet, SR)
    out = mix.finish(float(preset.get("master", {}).get("drive", 1.1)))
    loud = None
    ms = mix_settings(preset) if levels else None
    if ms:
        out, loud = audio.normalize_loudness(out, ms[0], ms[1])
    lip = None
    if R.get("v2") and lip_lines:
        from . import lipsync
        lip = lipsync.analyze_lines(lip_lines, fps)       # {shot index: analysis}; a speaker's lines share a profile
    out_A = {"clips": mouth_clips, "durs": durs, "starts": starts, "total": total, "mix": out, "loudness": loud,
             "shifts": shifts, "events": events, "quiet": [[round(a, 4), round(b, 4)] for a, b in quiet],
             "styles": {s["id"]: s.get("style", "normal") for s in shots if s.get("speaker")}, "lipsync": lip}
    if dead:
        out_A["deadair"] = dead
    if cues:
        out_A["cues"] = cues
    if credits:
        out_A["credits"] = credits
    return out_A


# ------------------------------------------------------------------ frames
def mouth_level(a, peak, t, lead, fps=FPS):
    j = int((t - lead) * SR)
    n = SR // fps
    if 0 <= j < len(a):
        return min(1.0, float(np.sqrt(np.mean(a[j:j + n] ** 2))) / peak * 3)
    return 0.0


def draw_full_frame(surf, R, si, t, d, m, frame_no, tel=None):
    """Draw one finished frame on `surf` (any size; the 720x1280 design space is scaled to fit its width).
    tel: dict to fill with the frame's telemetry record, or None (S17: the record also lists the frame's readable
    text, `texts`, engine/textlog.py)."""
    if tel is None:
        return _draw_full_frame(surf, R, si, t, d, m, frame_no, None)
    from . import textlog
    textlog.start()
    try:
        view = _draw_full_frame(surf, R, si, t, d, m, frame_no, tel)
    finally:
        texts = textlog.stop()
    tel["texts"] = texts
    return view


def _draw_full_frame(surf, R, si, t, d, m, frame_no, tel=None):
    from . import compat
    compat.use(R)                       # the rig / item drawing follows this reel's engine revision
    c = cairo.Context(surf)
    k = surf.get_width() / W
    if k != 1.0:
        c.scale(k, k)
    if tel is not None:
        tel["_scale"], tel["_size"] = k, (surf.get_width(), surf.get_height())
    shot = R["shots"][si]
    ts, ds = t, d
    if shot.get("_seg"):          # B1 cut planner (craft_version 2): a piece runs on its original shot's clock
        from . import cutplan
        ts, ds = cutplan.scene_time(shot, t, d)
    if R.get("v2"):
        from . import screens
        screens.frame(R, si, ts, ds)        # Stage 0d: phone / TV / photo screens read this frame's (shot) clock and cast
    view = shots_mod.draw_shot(c, R, si, t, d, m, tel)
    if R.get("v2"):
        from . import framing
        framing.post_frame(surf, R, si, ts, ds)      # S5: keystone of low/high-angle shots
    shots_mod.apply_lighting(surf, cairo.Context(surf), R["preset"]["lighting"], ts, frame_no, view.get("effects"), ds,
                             flat=bool(R.get("v2")))
    if R.get("v2") and shot.get("grade"):
        from . import locations
        g = locations.apply_grade(surf, shot.get("grade"))       # S15: the beat's colour grade (mood change)
        if tel is not None:
            tel["grade"] = g
    if R.get("v2") and isinstance(shot.get("insert"), dict):
        from . import inserts         # G12: the data insert is a graphic over the graded frame, frame anchored
        cc = cairo.Context(surf)
        if k != 1.0:
            cc.scale(k, k)
        inserts.draw(cc, R, si, ts, ds)     # B1: a piece of a cut shot shows its card on the shot's clock
    tr_in = shot.get("transition") if si > 0 else None
    tr_out = R["shots"][si + 1].get("transition") if si + 1 < len(R["shots"]) else None
    lead = float(shot.get("lead_in", 0))
    if R.get("v2"):
        # S14 (engine/transitions.py): fade to black, whip-pan smear, the sound lead's caption timing
        from . import transitions as trn
        fps = R["out"].fps
        tr_in, tr_out = trn.type_of(tr_in), trn.type_of(tr_out)
        tr_in = None if tr_in == "fade-black" else tr_in
        tr_out = None if tr_out == "fade-black" else tr_out
        shots_mod.transition_overlay(surf, cairo.Context(surf), tr_in, tr_out, t, d, frame_no)
        fa = trn.fade_alpha(R, si, t, d, fps)
        if fa > 0:
            cc = cairo.Context(surf)
            cc.set_source_rgba(0, 0, 0, fa); cc.paint()
            if tel is not None:
                tel["fade"] = round(fa, 4)
        trn.post_frame(surf, R, si, t, d, fps, tel)
        lead -= trn.audio_shift(R, si)
        tr_in = trn.type_of(trn.into(R, si) or {"type": None}) if si > 0 or trn.into(R, si) else None
        tr_out = trn.type_of(trn.out_of(R, si) or {"type": None})
    else:
        shots_mod.transition_overlay(surf, cairo.Context(surf), tr_in, tr_out, t, d, frame_no)
    cap = shot.get("captions", R["ep"].get("captions", False))
    show_cap = bool(cap and shot.get("speaker") and ts >= lead - .05)
    if show_cap:
        shots_mod.draw_caption(cairo.Context(surf), shot.get("caption") or shot.get("dialogue"), R["preset"]["captions"],
                               safe=bool(R.get("v2")))
    if R.get("hook") and R["hook"].get("card"):
        from . import hook
        hook.draw(surf, R, si, t, d, frame_no, tel)     # B2 (craft_version 2): the hook's text card
    if tel is not None:
        tel["tr"] = [tr_in, tr_out]
        tel["caption"] = show_cap
    return view


def frame_plan(R, A):
    """-> [(shot_index, t, d, mouth, frame_no)] for every frame of the episode. Format 2 with a lip-sync analysis
    (S11, engine/lipsync.py): mouth is a lipsync.Voice, the openness with the frame's mouth shape and brow-raise
    pulse attached (a float everywhere else)."""
    fps = R["out"].fps
    lip = A.get("lipsync") or {}
    plan, done = [], 0
    for i, s in enumerate(R["shots"]):
        a = A["clips"][i]; peak = np.abs(a).max() + 1e-6
        sg = s.get("_seg")          # B1 cut planner: a piece of a cut shot plays its line on the shot's clock
        src = sg["i0"] if sg else i
        lead = float(R["shots"][src].get("lead_in", 0)) - (A.get("shifts") or [0.0] * len(R["shots"]))[src]
        d = A["durs"][i]
        L = lip.get(src) if s.get("speaker") else None
        if L is not None:
            from . import lipsync
        for f in range(int(round(d * fps))):
            t = f / fps
            if sg:
                from . import cutplan
                t = cutplan.scene_time(s, t, d)[0]
            if L is not None:
                vis, op, sp = lipsync.at(L, t - lead, fps)
                m = lipsync.Voice(op if vis is not None else 0.0, vis, sp,
                                  lipsync.fine_at(L, t - lead, fps) if vis is not None else None,
                                  lipsync.jaw_at(L, t - lead, fps) if vis is not None else None)
            else:
                m = mouth_level(a, peak, t, lead, fps) if s.get("speaker") else 0.0
            if sg:
                t = f / fps
            plan.append((i, t, d, m, done))
            done += 1
    return plan


def _clean_record(rec, i, t, frame_no):
    out = {"f": frame_no, "s": i, "t": round(t, 4)}
    out.update({k: v for k, v in rec.items() if not k.startswith("_")})
    return out


_WORKER = {}


def _matte(R, i, t, d, m, spec):
    """Quarter-size matte for one frame -> (labels uint8 (h, w), names in local id order). Ids are local to the
    frame (1..n in layer order); the caller maps them onto the episode-wide legend with `_remap_matte`."""
    local = {}
    labels = shots_mod.matte_frame(R, i, t, d, m, spec.width // 4, spec.height // 4, local)
    return labels, list(local)


def _remap_matte(labels, names, legend):
    """Map a frame's local matte ids onto the shared legend ('kind:key' -> id, first appearance order)."""
    lut = np.zeros(256, np.uint8)
    for lid, name in enumerate(names, 1):
        lut[min(lid, 255)] = min(legend.setdefault(name, len(legend) + 1), 255)
    return lut[labels]


def _draw_task(surf, R, task, want_tel, matte_every):
    """Draw one planned frame -> (bgra bytes, telemetry record or None, (labels, names) or None)."""
    i, t, d, m, n = task
    rec = {} if want_tel else None
    draw_full_frame(surf, R, i, t, d, m, n, rec)
    surf.flush()
    mat = _matte(R, i, t, d, m, R["out"]) if matte_every and n % int(matte_every) == 0 else None
    return bytes(surf.get_data()), (_clean_record(rec, i, t, n) if rec is not None else None), mat


def _worker_init(episode, root, fps, resolution, want_tel, matte_every=0, durs=None, cuts=None):
    R = prepare(episode, root, fps, resolution)
    if cuts:
        from . import cutplan
        cutplan.apply(R, cuts, R["out"].fps)       # B1: the same pieces as the main process
    if durs is not None:
        R["_durs"] = list(durs)         # S14: the match cut measures its anchors at the real cut frames
    spec = R["out"]
    _WORKER.update(R=R, surf=cairo.ImageSurface(cairo.FORMAT_ARGB32, spec.width, spec.height), tel=want_tel,
                   matte_every=matte_every)


def _worker_chunk(tasks):
    W_ = _WORKER
    return [_draw_task(W_["surf"], W_["R"], task, W_["tel"], W_["matte_every"]) for task in tasks]


CHUNK = 2          # frames per task sent to a worker

# Spawned render workers need only the engine modules, never the caller's __main__ script: re-running it in every
# worker is slow and, for a script without an `if __name__ == "__main__":` guard, would start its work again.
# _RenderProcess marks its own launch in a thread-local flag and the preparation data of that launch alone drops
# the main-module keys. __main__ itself is never touched, so other threads (the app server) see it unchanged, and
# every other process start in the program gets the unmodified stdlib preparation data.
def _prep_filter_flag():
    """Install (once per interpreter) the filter around multiprocessing.spawn.get_preparation_data -> its
    thread-local flag. The flag lives on the filter, so every copy of this module shares it."""
    cur = mp_spawn.get_preparation_data
    if getattr(cur, "_reel_tls", None) is not None:
        return cur._reel_tls
    tls = threading.local()

    def get_preparation_data(name):
        d = cur(name)
        if getattr(tls, "no_main", False):
            d.pop("init_main_from_name", None)
            d.pop("init_main_from_path", None)
        return d
    get_preparation_data._reel_tls = tls
    mp_spawn.get_preparation_data = get_preparation_data
    return tls


class _RenderProcess(mp_context.SpawnProcess):
    @staticmethod
    def _Popen(process_obj):
        tls = _prep_filter_flag()
        tls.no_main = True
        try:
            return mp_context.SpawnProcess._Popen(process_obj)
        finally:
            tls.no_main = False


class _RenderContext(mp_context.SpawnContext):
    Process = _RenderProcess


def _worker_entry_points():
    """-> (context, initializer, chunk function), all by their importable name: a worker does not load __main__, so
    when this module runs as `python -m engine.render` (it is then __main__) the engine.render copies are used."""
    if __name__ != "__main__":
        return _RenderContext(), _worker_init, _worker_chunk
    from engine import render as mod
    return mod._RenderContext(), mod._worker_init, mod._worker_chunk


def _parallel_frames(plan, nw, initargs, serial, stats):
    """Yield (bgra bytes, telemetry record, matte) in plan order from `nw` spawn workers. At most 2 chunks per
    worker are in flight (bounded memory: ~8 MB per 1080x1920 frame). If the workers cannot start or die, the
    remaining frames are drawn serially (stats["serial_fallback"] = frames drawn that way)."""
    chunks = [plan[k:k + CHUNK] for k in range(0, len(plan), CHUNK)]
    ctx, init, chunk_fn = _worker_entry_points()
    ex = ProcessPoolExecutor(nw, mp_context=ctx, initializer=init, initargs=initargs)
    pending, nxt, done = deque(), 0, 0
    try:
        while nxt < len(chunks) and len(pending) < 2 * nw:
            pending.append(ex.submit(chunk_fn, chunks[nxt])); nxt += 1
        while pending:
            res = pending.popleft().result()
            if nxt < len(chunks):
                pending.append(ex.submit(chunk_fn, chunks[nxt])); nxt += 1
            for item in res:
                yield item
            done += 1
    except BrokenProcessPool:
        stats["serial_fallback"] = len(plan) - done * CHUNK
        for item in serial(plan[done * CHUNK:]):
            yield item
    finally:
        for f in pending:
            f.cancel()
        ex.shutdown(wait=True, cancel_futures=True)


def default_workers(spec, nframes):
    """Parallel frame drawing for v2 renders (1080x1920 costs 2.25x the pixels); legacy stays single-process."""
    if not spec.v2 or nframes < 48:
        return 1
    return max(1, min(6, (os.cpu_count() or 4) - 2))


def render_episode(episode, audio_dir, out_mp4, *, censor=True, progress=None, root=ROOT, levels=True,
                   fps=None, resolution=None, telemetry=None, matte_every=0, workers=None):
    t_start = time.time()
    prog = progress or (lambda f, msg: None)
    prog(0.0, "loading episode")
    R = prepare(episode, root, fps, resolution)
    spec = R["out"]
    want_tel = spec.v2 if telemetry is None else bool(telemetry)
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tel_data = None
    legend = {}
    mattes, matte_frames = [], []
    mw, mh = spec.width // 4, spec.height // 4
    with tempfile.TemporaryDirectory(prefix="reel_render_") as tmp:
        prog(0.02, "loading audio")
        A = build_audio(R, Path(audio_dir), censor, tmp, levels=levels)
        cuts = None
        if R.get("v2"):
            from . import cutplan
            cuts = cutplan.plan(R, A, spec.fps)     # B1 (craft_version 2): long shots cut at word boundaries
            if cuts and cuts["shots"]:
                cuts["map"] = cutplan.apply(R, cuts, spec.fps)
                A = cutplan.remap_audio(A, cuts["map"], R, spec.fps)
                if isinstance(A.get("sound"), dict):
                    A["sound"] = dict(A["sound"], planned_cuts=cutplan.sound_record(cuts, A))
        R["_durs"] = list(A["durs"])
        extras_data = None
        if R.get("v2"):
            from . import extras
            if any(extras.has_any(s) for s in R["shots"]):
                prog(0.06, "baking inserts and physics")      # G12: Manim inserts, physics bake (main process)
                extras_data = extras.prebake(R, A["durs"], lambda msg: prog(0.06, msg))
        wav = Path(tmp) / "mix.wav"
        audio.write_wav(wav, A["mix"])
        prog(0.08, "drawing frames")
        if want_tel:
            tel_data = tel_mod.header(R, spec, A["durs"])
            tel_data["renderer_version"] = RENDERER_VERSION
            if cuts is not None:
                tel_data["cuts"] = cuts
            if R.get("v2"):
                tel_data["audio_events"] = A.get("events_cut", A.get("events")) or []
                tel_data["audio_quiet"] = A.get("quiet") or []
                if A.get("sound"):
                    from . import sound as sound_mod
                    tel_data["sound"] = sound_mod._jsonable({k: v for k, v in A["sound"].items()
                                                             if k not in ("settings",)})
            if A.get("lipsync"):
                from . import lipsync
                tel_data["lipsync"] = lipsync.tel_block(R, A)
        ff = subprocess.Popen([audio.FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra",
                               "-s", spec.size, "-r", str(spec.fps), "-i", "-", "-i", str(wav),
                               *spec.video_args, *spec.audio_args, "-shortest",
                               "-movflags", "+faststart", str(out_mp4)], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        plan = frame_plan(R, A)
        nframes = len(plan)
        nw = default_workers(spec, nframes) if workers is None else max(1, int(workers))
        done = 0
        ok = False
        stats = {"serial_fallback": 0}
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, spec.width, spec.height)

        def serial(tasks):
            for task in tasks:
                yield _draw_task(surf, R, task, want_tel, matte_every)
        if nw > 1:   # the matte pass runs in the workers too (it is drawn per frame like the picture)
            frames = _parallel_frames(plan, nw, (copy.deepcopy(episode) if isinstance(episode, dict) else episode,
                                                 root, fps, resolution, want_tel, matte_every, list(A["durs"]))
                                         + ((cuts,) if cuts and cuts.get("shots") else ()),
                                         serial, stats)
        else:
            frames = serial(plan)
        try:
            for (i, t, d, m, n), (data, rec, mat) in zip(plan, frames):
                ff.stdin.write(data)
                if rec is not None:
                    tel_data["frames"].append(rec)
                if mat is not None:
                    mattes.append(_remap_matte(mat[0], mat[1], legend))
                    matte_frames.append(n)
                done += 1
                if done % 24 == 0:
                    prog(0.08 + 0.9 * done / nframes, f"shot {i + 1}/{len(R['shots'])} ({R['shots'][i]['id']})")
            ff.stdin.close()
            ok = True
        except BrokenPipeError:
            pass
        finally:
            if hasattr(frames, "close"):
                frames.close()       # stops the worker processes when cancelled or failed
            if not ok:   # cancelled or failed: stop ffmpeg and remove the partial file
                ff.kill(); ff.wait()
                out_mp4.unlink(missing_ok=True)
        err = ff.stderr.read().decode(errors="replace")
        if ff.wait() != 0 or not ok:
            raise RuntimeError(f"ffmpeg failed: {err.strip()[:500]}")
    tel_path = matte_path = None
    if tel_data is not None:
        tel_data["events"] = [dict(e, f=r["f"]) for r in tel_data["frames"] for e in r.get("events", [])]
        if mattes:
            matte_path = tel_mod.sidecar_path(out_mp4).with_name(
                tel_mod.sidecar_path(out_mp4).name.replace(".direction.json", ".matte.npz"))
            np.savez_compressed(matte_path, labels=np.stack(mattes), frames=np.array(matte_frames, np.int32))
            tel_data["matte"] = {"file": matte_path.name, "scale": .25, "every": int(matte_every),
                                 "size": [mw, mh], "legend": {str(v): k for k, v in legend.items()}}
        tel_path = tel_mod.write(tel_mod.sidecar_path(out_mp4), tel_data)
    lip_path = None
    if A.get("lipsync"):
        from . import lipsync
        lip_path = lipsync.write_episode(out_mp4, R, A)
    extras_path = None
    if extras_data is not None:
        from . import extras
        extras_path = extras.write_sidecar(out_mp4, extras_data)
    stems_dir = sound_json = None
    if A.get("stems") is not None:
        from . import sound as sound_mod
        if sound_mod.settings(R)["stems"]:
            stems_dir, sound_json = sound_mod.write_stems(out_mp4, A, R)
    from . import sound as sound_mod
    snd = A.get("sound") or {}
    cues = snd.get("cues") if A.get("sound") is not None else A.get("cues")
    credits = snd.get("credits") if A.get("sound") is not None else A.get("credits")
    cue_path, credit_path = sound_mod.write_cues(out_mp4, cues or [], credits or [], R["ep"].get("id") or "reel",
                                                 "clean" if censor else "uncensored", A["total"])
    prog(1.0, "done")
    return {"duration": round(A["total"], 3), "shots": [round(d, 3) for d in A.get("orig_durs", A["durs"])],
            "out": str(out_mp4), "starts": [round(x, 3) for x in A.get("orig_starts", A["starts"])],
            "render_seconds": round(time.time() - t_start, 2),
            "styles": A["styles"], "loudness": A["loudness"], "width": spec.width, "height": spec.height,
            "fps": spec.fps, "format": 2 if spec.v2 else 1, "frames": nframes, "workers": nw,
            "serial_fallback": stats["serial_fallback"],
            "telemetry": tel_path, "matte": str(matte_path) if matte_path else None,
            "lipsync": str(lip_path) if lip_path else None,
            "stems": str(stems_dir) if stems_dir else None, "sound": str(sound_json) if sound_json else None,
            "extras": str(extras_path) if extras_path else None,
            "cues": str(cue_path) if cue_path else None, "credits": str(credit_path) if credit_path else None,
            "cue_count": len(cues or []),
            **({"cut_shots": [round(d, 3) for d in A["durs"]]} if A.get("orig_durs") else {})}


def preview_lengths(R):
    fps = R["out"].fps if R.get("out") else FPS
    out, voiced = [], []
    for s in R["shots"]:
        v = estimate_voiced(s.get("dialogue", "")) if s.get("speaker") else None
        out.append(shot_length(s, R["preset"], v, fps))
        voiced.append(v)
    from . import deadair
    out = deadair.trim(R, out, voiced, fps)[0]        # S2 (craft_version 2 only)
    if R.get("v2"):
        from . import transitions
        out = transitions.retime(R, out, fps)
    return out


def preview_frame(R, shot_index, t=None):
    """-> (cairo surface at the output size, t) for one frame of a shot. No audio: the mouth uses a fake level."""
    if not 0 <= shot_index < len(R["shots"]):
        raise IndexError(f"shot index {shot_index} out of range (0..{len(R['shots']) - 1})")
    s = R["shots"][shot_index]
    d = preview_lengths(R)[shot_index]
    t = d / 2 if t is None else max(0.0, min(float(t), d))
    m = (.45 + .4 * math.sin(t * 19)) if s.get("speaker") else 0.0
    spec = R["out"]
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, spec.width, spec.height)
    draw_full_frame(surf, R, shot_index, t, d, m, int(t * spec.fps))
    return surf, t


def render_shot_preview(episode, shot_index, out_png, t=None, root=ROOT):
    """One PNG frame of a shot (middle by default), at the episode's output size."""
    R = prepare(episode, root)
    surf, _ = preview_frame(R, shot_index, t)
    out_png = Path(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    surf.write_to_png(str(out_png))
    return str(out_png)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m engine.render", description="Render an episode to MP4")
    ap.add_argument("episode"); ap.add_argument("audio_dir"); ap.add_argument("out")
    ap.add_argument("--no-censor", action="store_true", help="do not apply beep ranges")
    ap.add_argument("--no-levels", action="store_true",
                    help="no per-style line gain and no final loudness normalisation (the earlier engine's audio)")
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--fps", type=int, choices=list(output_mod.FPS_ALLOWED), help="override the episode frame rate")
    ap.add_argument("--resolution", choices=list(output_mod.RESOLUTIONS), help="override the output size")
    ap.add_argument("--telemetry", action="store_true", default=None,
                    help="write <video>.direction.json (default: on for format 2)")
    ap.add_argument("--matte-every", type=int, default=0, help="matte pass every n frames (0 = off)")
    ap.add_argument("--workers", type=int, default=None, help="frame-drawing processes (default: auto)")
    a = ap.parse_args(argv)

    def prog(f, msg):
        print(f"\r{f * 100:5.1f}%  {msg:<40}", end="", file=sys.stderr, flush=True)
    try:
        r = render_episode(a.episode, a.audio_dir, a.out, censor=not a.no_censor, progress=prog, root=Path(a.root),
                           levels=not a.no_levels, fps=a.fps, resolution=a.resolution, telemetry=a.telemetry,
                           matte_every=a.matte_every, workers=a.workers)
    except (schema.EpisodeError, audio.AudioError, chars_mod.CharacterError, presets_mod.PresetError) as e:
        print(f"\nerror: {e}", file=sys.stderr)
        return 1
    print(f"\n{r['out']}  {r['width']}x{r['height']}@{r['fps']}  {r['duration']} s  shots={r['shots']}  "
          f"({r['render_seconds']} s, {r['workers']} worker(s)"
          + (f", {r['serial_fallback']} frame(s) drawn serially after the workers failed" if r["serial_fallback"] else "")
          + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
