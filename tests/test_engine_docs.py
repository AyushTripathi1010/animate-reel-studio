"""EPISODE_FORMAT.md lists every allowed value and is in sync with the engine."""
import subprocess
import sys

from engine import ROOT, schema

DOC = (ROOT / "EPISODE_FORMAT.md").read_text(encoding="utf-8")


def test_doc_lists_every_option():
    for key, values in schema.refresh_options().items():
        for v in values:
            assert f"`{v}`" in DOC, f"EPISODE_FORMAT.md is missing {key}: {v} (run tools/gen_format_doc.py)"


def test_doc_generated_parts_up_to_date():
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "gen_format_doc.py"), "--check"])
    assert r.returncode == 0, "run: app-env/bin/python tools/gen_format_doc.py"


def test_doc_mentions_rules():
    for s in ("^\\d{2,3}_[a-z0-9_]+$", "captions: false", "cliffhanger", "episode.yaml", "audio/<line_id>.wav"):
        assert s in DOC


def test_doc_explains_line_styles():
    for s in ("style: whisper", "`style`", "say **whisper**", "fusfusa", "chilla", "-14 LUFS"):
        assert s in DOC, s
