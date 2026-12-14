"""Direction checker CLI (video-direction skill §17). Logic lives in engine/direction_check.py.

    python tools/direction_check.py EPISODE.yaml [--video OUT.mp4] [--telemetry OUT.direction.json]
                                    [--audio-dir DIR] [--json REPORT.json] [--strict]

Telemetry: the video's sidecar if present, else a dry run of the scene code (shot lengths from --audio-dir, or
estimated from the dialogue). Exit code 1 with --strict when any check fails.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import direction_check as dc  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("episode")
    ap.add_argument("--video")
    ap.add_argument("--telemetry")
    ap.add_argument("--audio-dir")
    ap.add_argument("--json", help="write the full report here")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any check fails")
    a = ap.parse_args(argv)
    rep = dc.check(a.episode, video=a.video, telemetry=a.telemetry, audio_dir=a.audio_dir)
    print(dc.format_report(rep))
    if a.json:
        Path(a.json).write_text(json.dumps(rep, indent=1))
    return 1 if a.strict and rep["summary"].get("fail") else 0


if __name__ == "__main__":
    sys.exit(main())
