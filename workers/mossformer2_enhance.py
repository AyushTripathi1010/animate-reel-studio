"""MossFormer2-SE speech enhancement (kept for old command lines): workers/mlx_enhance.py mossformer2 ITEMS.json.

    svara-env/bin/python workers/mossformer2_enhance.py ITEMS.json
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mlx_enhance  # noqa: E402


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    return mlx_enhance.main(["mossformer2", *argv])


if __name__ == "__main__":
    sys.exit(main())
