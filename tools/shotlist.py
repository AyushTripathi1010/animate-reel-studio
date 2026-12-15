"""Shot-list text (video-direction skill §14) <-> episode YAML. Logic lives in engine/shotlist.py.

    python tools/shotlist.py export EPISODE.yaml [-o OUT.txt]
    python tools/shotlist.py import SHOTLIST.txt [-o OUT.yaml] [--base EPISODE.yaml]

export: prints (or writes) the shot list. import: parses the text, prints the warnings to stderr and writes the
episode YAML (stdout without -o); --base keeps the keys of an existing episode the text does not hold.
Exit code 1 when the imported episode has validation errors.
"""
import argparse
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine import schema, shotlist  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export")
    ex.add_argument("episode")
    ex.add_argument("-o", "--out")
    im = sub.add_parser("import")
    im.add_argument("text")
    im.add_argument("-o", "--out")
    im.add_argument("--base")
    a = ap.parse_args(argv)
    if a.cmd == "export":
        raw = yaml.safe_load(Path(a.episode).read_text(encoding="utf-8"))
        text = shotlist.to_text(raw)
        if a.out:
            Path(a.out).write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        return 0
    base = yaml.safe_load(Path(a.base).read_text(encoding="utf-8")) if a.base else None
    data, warns = shotlist.from_text(Path(a.text).read_text(encoding="utf-8"), base=base)
    errs, vwarns = schema.check_episode(dict(data))
    for w in warns + vwarns:
        print("warning:", w, file=sys.stderr)
    for e in errs:
        print("error:", e, file=sys.stderr)
    out = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)
    if a.out:
        schema.dump_episode(data, Path(a.out))
    else:
        sys.stdout.write(out)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
