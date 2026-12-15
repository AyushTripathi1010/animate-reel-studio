"""G11 / S16 sound gate on a format-2 render (engine/sound_gate.py).

    app-env/bin/python tools/sound_gate.py VIDEO.mp4 [--json OUT]

Reads <video>.stems/, <video>.sound.json, <video>.direction.json and the MP4. Exit code 0 when every gate passes:
voice >= others + 6 LU in every line window, footsteps within +-1 frame of the drawn foot plants, a quiet window
before each climax, -14 +-1 LUFS and true peak <= -1.5 dBTP.
"""
import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import sound_gate  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tools/sound_gate.py", description=__doc__.splitlines()[0])
    ap.add_argument("video")
    ap.add_argument("--json", help="write the report here")
    a = ap.parse_args(argv)
    t0 = time.time()
    rep = sound_gate.measure(a.video)
    rep["seconds"] = round(time.time() - t0, 2)
    vp, fs, cl, ld = rep["voice_priority"], rep["footsteps"], rep["climax"], rep["loudness"]
    print(f"voice priority  {'PASS' if vp['ok'] else 'FAIL'}  min voice - others = {vp['min_diff_lu']} LU "
          f"(need >= {vp['need_lu']}) over {len(vp['lines'])} lines")
    print(f"footsteps       {'n/a ' if fs.get('na') else 'PASS' if fs['ok'] else 'FAIL'}  {fs.get('matched')}/{fs.get('plants')} plants with an "
          f"onset within 1 frame (max {fs.get('max_offset_frames')} f), {fs.get('sounds')} step sounds, "
          f"{len(fs.get('stray') or [])} stray")
    for c in cl["climaxes"]:
        print(f"climax          {'PASS' if c['ok'] else 'FAIL'}  {c['shot']}: {c['length_s']} s at {c['window_lufs']} LUFS "
              f"({c['below_programme_lu']} LU under the programme), jump {c['jump_lu']} LU")
    if not cl["climaxes"]:
        print("climax          n/a   no climax marked (shot `sound: {climax: true}`)")
    print(f"loudness        {'PASS' if ld['ok'] else 'FAIL'}  {ld['lufs']} LUFS, true peak {ld['true_peak_dbtp']} dBTP")
    for k in ("impacts", "beats", "ambience_floor", "stems_sum"):
        print(f"{k:<15} {'ok' if rep[k]['ok'] else 'WARN'}")
    print(f"ALL {'PASS' if rep['ok'] else 'FAIL'}  ({rep['seconds']} s)")
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1, default=str))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
