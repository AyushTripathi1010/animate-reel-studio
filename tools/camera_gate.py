"""S13/S14 camera + transition gate (G10) on a rendered format-2 episode.

    app-env/bin/python tools/camera_gate.py VIDEO.mp4 --episode samples/v2_camera.yaml --audio AUDIO_DIR [--json OUT]
    app-env/bin/python tools/camera_gate.py --voices samples/v2_camera.yaml AUDIO_DIR     # proof voices only

The sidecar `<video>.direction.json` is read from next to the video. Exit code 0 when every gate passes. See
engine/camera_gate.py for what is measured. `--voices` writes deterministic synthetic lines (no models): a pitch per
speaker and a syllable pattern per line, so each line has one clear cross-correlation peak in the mix.
"""
import argparse
import json
import sys
import time
import zlib
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import SR, camera_gate, schema, telemetry as tel_mod  # noqa: E402

PITCH = {"sir": 105.0, "principal": 98.0, "pappu": 150.0, "bunty": 165.0, "riya": 230.0, "mummy": 215.0,
         "dadi": 200.0, "chintu": 260.0, "arjun": 140.0, "narrator": 120.0}


def proof_voice(text, speaker, line_id, style="normal", sr=SR):
    """A voice-like line: voiced syllables (a harmonic buzz with a pitch contour) and noisy consonants, lengths
    and pitches from a hash of the line id. Deterministic, never periodic over the line."""
    rng = np.random.default_rng(zlib.crc32(line_id.encode()))
    f0 = PITCH.get(speaker, 150.0)
    n_syl = max(2, int(len(text.strip()) / 3.2))
    parts = []
    for k in range(n_syl):
        cons = rng.normal(0, 1, int(rng.uniform(.02, .06) * sr)).astype(np.float32) * .12
        dur = rng.uniform(.09, .2)
        t = np.arange(int(dur * sr)) / sr
        f = f0 * (1 + .12 * np.sin(2 * np.pi * rng.uniform(.5, 2) * t + rng.uniform(0, 6)) + rng.uniform(-.08, .08))
        ph = 2 * np.pi * np.cumsum(f) / sr
        v = sum(np.sin(h * ph) / h ** 1.2 for h in range(1, 7))
        env = np.sin(np.pi * t / dur) ** .8
        parts += [cons, (v * env * .35).astype(np.float32)]
        if rng.random() < .15:
            parts.append(np.zeros(int(rng.uniform(.05, .12) * sr), np.float32))
    a = np.concatenate(parts)
    if style == "whisper":
        a = (rng.normal(0, 1, len(a)) * np.abs(a) * .9 + a * .1).astype(np.float32)
    return a


def write_voices(episode, audio_dir):
    import soundfile as sf
    ep = schema.load_episode(Path(episode))
    out = Path(audio_dir)
    out.mkdir(parents=True, exist_ok=True)
    for s in ep["shots"]:
        if s.get("speaker"):
            sf.write(str(out / f"{s['id']}.wav"), proof_voice(s.get("dialogue", ""), s["speaker"], s["id"],
                                                              s.get("style", "normal")), SR)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/camera_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("video", nargs="?")
    ap.add_argument("--episode")
    ap.add_argument("--audio", help="the render's audio dir (sound-lead onsets)")
    ap.add_argument("--json")
    ap.add_argument("--voices", nargs=2, metavar=("EPISODE", "AUDIO_DIR"), help="write proof voices and exit")
    a = ap.parse_args(argv)
    if a.voices:
        print(write_voices(*a.voices))
        return 0
    t0 = time.time()
    tel = tel_mod.load(tel_mod.sidecar_path(Path(a.video)))
    rep = camera_gate.measure(a.video, tel, a.episode, a.audio)
    rep["seconds"] = round(time.time() - t0, 2)
    g = rep["gates"]
    ok = lambda k: "PASS" if g[k] else "FAIL"  # noqa: E731
    print(f"camera + transition gate: {a.video}, {rep['seconds']} s")
    mm = rep["main_moves"]
    print(f"  main moves per shot  : {ok('main_moves')}  max {max(v['n'] for v in mm.values())} "
          "(" + ", ".join(k + "=" + str(v["n"]) for k, v in mm.items()) + ")")
    for x in rep["zoom_timing"]:
        print(f"  {x['move']:<15} {x['shot']:<10}: {'PASS' if x['ok'] else 'FAIL'}  "
              + ", ".join(f"{k} {v}" for k, v in x.items() if k not in ("shot", "move", "ok")))
    for x in rep["pixel_zoom"]:
        print(f"  pixel zoom {x['shot']:<10}: {'PASS' if x['ok'] else 'FAIL'}  moving frames {x['moving_frames']}, "
              f"total {x['pixel_total']} (telemetry {x['telemetry_total']})")
    for x in rep["whips"]:
        print(f"  whip pan {x['shot']:<12}: {'PASS' if x['ok'] else 'FAIL'}  smear frames {x['smear_frames']} "
              f"midpoint {x['midpoint_frame']}, whoosh onset {x.get('whoosh_onset_frame')} "
              f"(offset {x.get('offset_frames')} frames, gate +-{camera_gate.WHOOSH_TOL})")
    for x in rep["wipes"]:
        print(f"  object wipe {x['shot']:<9}: {'PASS' if x['ok'] else 'FAIL'}  cover {x['cover_out']} / "
              f"{x['cover_in']} at the cut (gate {camera_gate.WIPE_COVER})")
    for x in rep["sound_leads"]:
        print(f"  sound lead {x['shot']:<10}: {'PASS' if x['ok'] else 'FAIL'}  asked {x['lead_asked']} s, measured "
              f"{x.get('lead_measured')} s ({x.get('err_frames')} frames)")
    for x in rep["smash_cuts"]:
        print(f"  smash cut {x['shot']:<11}: {'PASS' if x['ok'] else 'FAIL'}  {x['before_lufs']} -> "
              f"{x['after_lufs']} LUFS (jump {x['jump_lu']} LU)")
    for x in rep["match_cuts"]:
        print(f"  match cut {x['shot']:<11}: {'PASS' if x['ok'] else 'FAIL'}  dist {x.get('dist')} W, "
              f"ratio {x.get('ratio')}")
    for x in rep["fades"]:
        print(f"  fade {x['shot']:<16}: {'PASS' if x['ok'] else 'FAIL'}  luma {x['luma']} at frame {x['frame']}")
    ts = rep["transition_sfx"]
    print(f"  transition whooshes  : {ok('transition_sfx')}  {ts['whooshes']} <= {ts['whips_and_whoosh_cuts']}")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1, default=str))
    return 0 if rep["pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
