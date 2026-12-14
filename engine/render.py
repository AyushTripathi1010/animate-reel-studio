"""Render an episode: audio timing -> shot lengths -> frames piped to ffmpeg.

    render_episode(episode, audio_dir, out_mp4, censor=True, progress=None, root=ROOT, levels=True) -> dict
    render_shot_preview(episode, shot_index, out_png, t=None, root=ROOT) -> str
    beep_ranges(episode, line_id, audio_len_s) -> [(start, end)]
    python -m engine.render EPISODE.yaml AUDIO_DIR OUT.mp4 [--no-censor] [--no-levels]

Audio levels (levels=True, the default): every line is trimmed and peak-normalised to 0.8 as before, then scaled
by its style (preset `styles`: whisper quieter, loud soft-limited) and the finished mix is normalised to the preset
`mix` loudness (-14 LUFS integrated, true peak <= -1.5 dBTP). levels=False skips both and gives the exact audio of
the earlier engine (the video frames are the same either way).
"""
import argparse
import bisect
import copy
import math
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import cairo
import numpy as np

from . import ROOT, W, H, FPS, SR
from . import schema, presets as presets_mod, characters as chars_mod, audio, shots as shots_mod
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


def prepare(episode, root=ROOT):
    root = Path(root)
    ep = _episode(episode, root)
    preset = presets_mod.load_preset(ep["genre"], root)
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
    return {"ep": ep, "preset": preset, "figs": figs, "chars": chars, "shots": ep["shots"], "root": root,
            "bases": bases}


def _frames(d):
    return round(d * FPS) / FPS


def shot_length(shot, preset, voiced=None):
    pc = preset["pacing"]
    mn = float(shot.get("min_seconds", pc["min_seconds"]))
    if shot.get("speaker") and voiced is not None:
        d = max(mn, float(shot.get("lead_in", pc["lead_in"])) + voiced + float(shot.get("tail", pc.get("tail", .25))))
    else:
        d = min(mn, float(pc.get("max_seconds", mn))) if not shot.get("speaker") else mn
    return _frames(d)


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
        if k not in ("name", "at", "repeat", "every", "gain", "file"):
            r[k] = v
    return r


def mix_settings(preset):
    """-> (lufs, true_peak) from the preset `mix` block, or None when loudness normalisation is off."""
    m = preset.get("mix")
    if not isinstance(m, dict) or m.get("enabled", True) is False or m.get("lufs") is None:
        return None
    return float(m["lufs"]), float(m.get("true_peak", -1.5))


def build_audio(R, audio_dir, censor, tmp, levels=True):
    preset, shots = R["preset"], R["shots"]
    styles = preset.get("styles") if isinstance(preset.get("styles"), dict) else {}
    lines = [s["id"] for s in shots if s.get("speaker")]
    missing = [lid for lid in lines if audio.find_line_audio(audio_dir, lid) is None]
    if missing:
        raise MissingAudioError(missing, audio_dir)
    clips, mouth_clips, durs = [], [], []
    for s in shots:
        if s.get("speaker"):
            a = audio.load_line(audio.find_line_audio(audio_dir, s["id"]), s["id"], tmpdir=tmp)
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
            durs.append(shot_length(s, preset, len(a) / SR))
        else:
            clips.append(np.zeros(1, np.float32)); mouth_clips.append(clips[-1])
            durs.append(shot_length(s, preset))
    starts, t0 = [], 0.0
    for d in durs:
        starts.append(t0); t0 += d
    total = t0
    mix = audio.Mix(total)
    pc = preset["pacing"]
    for i, s in enumerate(shots):
        if s.get("speaker"):
            mix.put(clips[i], starts[i] + float(s.get("lead_in", pc["lead_in"])))
        if i:
            name = (preset["transitions"].get("sfx") or {}).get(s.get("transition"))
            if name and name in preset["sfx"]:
                mix.put(audio.synth(_recipe({"name": name}, preset), R["bases"]),
                        starts[i] + float(preset["transitions"].get("sfx_offset", -.1)))
    for i, s in enumerate(shots):
        for e in s.get("sfx") or []:
            a = audio.synth(_recipe(e, preset), R["bases"])
            at = tsec(e.get("at", 0), durs[i], unit="sec")
            g = float(e.get("gain", 1.0))
            for k in range(int(e.get("repeat", 1))):
                mix.put(a, starts[i] + at + k * float(e.get("every", .5)), g)

    def muted(t):
        i = bisect.bisect_right(starts, t) - 1
        return i >= 0 and i < len(shots) and shots[i].get("music", True) is False
    bed = audio.music_bed(preset.get("music"), total, muted, R["bases"])
    mix.put(bed[:len(mix.a)], 0)
    out = mix.finish(float(preset.get("master", {}).get("drive", 1.1)))
    loud = None
    ms = mix_settings(preset) if levels else None
    if ms:
        out, loud = audio.normalize_loudness(out, ms[0], ms[1])
    return {"clips": mouth_clips, "durs": durs, "starts": starts, "total": total, "mix": out, "loudness": loud,
            "styles": {s["id"]: s.get("style", "normal") for s in shots if s.get("speaker")}}


# ------------------------------------------------------------------ frames
def mouth_level(a, peak, t, lead):
    j = int((t - lead) * SR)
    n = SR // FPS
    if 0 <= j < len(a):
        return min(1.0, float(np.sqrt(np.mean(a[j:j + n] ** 2))) / peak * 3)
    return 0.0


def draw_full_frame(surf, R, si, t, d, m, frame_no):
    c = cairo.Context(surf)
    shot = R["shots"][si]
    view = shots_mod.draw_shot(c, R, si, t, d, m)
    shots_mod.apply_lighting(surf, cairo.Context(surf), R["preset"]["lighting"], t, frame_no, view.get("effects"), d)
    tr_in = shot.get("transition") if si > 0 else None
    tr_out = R["shots"][si + 1].get("transition") if si + 1 < len(R["shots"]) else None
    shots_mod.transition_overlay(surf, cairo.Context(surf), tr_in, tr_out, t, d, frame_no)
    cap = shot.get("captions", R["ep"].get("captions", False))
    if cap and shot.get("speaker") and t >= float(shot.get("lead_in", 0)) - .05:
        shots_mod.draw_caption(cairo.Context(surf), shot.get("caption") or shot.get("dialogue"), R["preset"]["captions"])


def render_episode(episode, audio_dir, out_mp4, *, censor=True, progress=None, root=ROOT, levels=True):
    t_start = time.time()
    prog = progress or (lambda f, msg: None)
    prog(0.0, "loading episode")
    R = prepare(episode, root)
    out_mp4 = Path(out_mp4)
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="reel_render_") as tmp:
        prog(0.02, "loading audio")
        A = build_audio(R, Path(audio_dir), censor, tmp, levels=levels)
        wav = Path(tmp) / "mix.wav"
        audio.write_wav(wav, A["mix"])
        prog(0.08, "drawing frames")
        ff = subprocess.Popen([audio.FFMPEG, "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}",
                               "-r", str(FPS), "-i", "-", "-i", str(wav), "-c:v", "libx264", "-preset", "veryfast",
                               "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-shortest",
                               "-movflags", "+faststart", str(out_mp4)], stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        nframes = sum(int(round(d * FPS)) for d in A["durs"])
        done = 0
        ok = False
        try:
            for i, s in enumerate(R["shots"]):
                a = A["clips"][i]; peak = np.abs(a).max() + 1e-6
                lead = float(s.get("lead_in", 0))
                d = A["durs"][i]
                for f in range(int(round(d * FPS))):
                    t = f / FPS
                    m = mouth_level(a, peak, t, lead) if s.get("speaker") else 0.0
                    draw_full_frame(surf, R, i, t, d, m, done)
                    surf.flush(); ff.stdin.write(bytes(surf.get_data()))
                    done += 1
                    if done % 24 == 0:
                        prog(0.08 + 0.9 * done / nframes, f"shot {i + 1}/{len(R['shots'])} ({s['id']})")
            ff.stdin.close()
            ok = True
        except BrokenPipeError:
            pass
        finally:
            if not ok:   # cancelled or failed: stop ffmpeg and remove the partial file
                ff.kill(); ff.wait()
                out_mp4.unlink(missing_ok=True)
        err = ff.stderr.read().decode(errors="replace")
        if ff.wait() != 0 or not ok:
            raise RuntimeError(f"ffmpeg failed: {err.strip()[:500]}")
    prog(1.0, "done")
    return {"duration": round(A["total"], 3), "shots": [round(d, 3) for d in A["durs"]], "out": str(out_mp4),
            "starts": [round(x, 3) for x in A["starts"]], "render_seconds": round(time.time() - t_start, 2),
            "styles": A["styles"], "loudness": A["loudness"]}


def preview_lengths(R):
    out = []
    for s in R["shots"]:
        out.append(shot_length(s, R["preset"], estimate_voiced(s.get("dialogue", "")) if s.get("speaker") else None))
    return out


def render_shot_preview(episode, shot_index, out_png, t=None, root=ROOT):
    """One PNG frame of a shot (middle by default). No audio needed: the mouth uses a fake level."""
    R = prepare(episode, root)
    if not 0 <= shot_index < len(R["shots"]):
        raise IndexError(f"shot index {shot_index} out of range (0..{len(R['shots']) - 1})")
    s = R["shots"][shot_index]
    d = preview_lengths(R)[shot_index]
    t = d / 2 if t is None else max(0.0, min(float(t), d))
    m = (.45 + .4 * math.sin(t * 19)) if s.get("speaker") else 0.0
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    draw_full_frame(surf, R, shot_index, t, d, m, int(t * FPS))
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
    a = ap.parse_args(argv)

    def prog(f, msg):
        print(f"\r{f * 100:5.1f}%  {msg:<40}", end="", file=sys.stderr, flush=True)
    try:
        r = render_episode(a.episode, a.audio_dir, a.out, censor=not a.no_censor, progress=prog, root=Path(a.root),
                           levels=not a.no_levels)
    except (schema.EpisodeError, audio.AudioError, chars_mod.CharacterError, presets_mod.PresetError) as e:
        print(f"\nerror: {e}", file=sys.stderr)
        return 1
    print(f"\n{r['out']}  {r['duration']} s  shots={r['shots']}  ({r['render_seconds']} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
