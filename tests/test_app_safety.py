import os
import sys
import zipfile

import pytest

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import make_zip, ROOT  # noqa: E402,F401

from app.api import config  # noqa: E402
from app.api.safety import (UnsafeError, check_line_id, check_slug, check_zip, extract_zip, safe_join,  # noqa: E402
                            slugify)


@pytest.mark.parametrize("good", ["part1", "a", "my-episode_2", "0abc"])
def test_slug_ok(good):
    assert check_slug(good) == good


@pytest.mark.parametrize("bad", ["", "../x", "A", "a/b", "a b", "-x", "_x", "x" * 65, "a.yaml", "..", "a\x00b",
                                 None, "é"])
def test_slug_bad(bad):
    with pytest.raises(UnsafeError):
        check_slug(bad)


def test_line_ids():
    assert check_line_id("01_bunty") == "01_bunty"
    assert check_line_id("123_sir_2") == "123_sir_2"
    for bad in ["1_bunty", "01-bunty", "01_", "../01_x", "01_Bunty", "01_bunty.wav"]:
        with pytest.raises(UnsafeError):
            check_line_id(bad)


def test_slugify():
    assert slugify("Class Group Disaster!") == "class_group_disaster"
    assert slugify("!!!", "fallback") == "fallback"


def test_safe_join(tmp_path):
    assert safe_join(tmp_path, "a", "b.wav") == (tmp_path / "a" / "b.wav").resolve()
    with pytest.raises(UnsafeError):
        safe_join(tmp_path, "..", "etc")
    with pytest.raises(UnsafeError):
        safe_join(tmp_path, "/etc/passwd")
    (tmp_path / "out").mkdir()
    os.symlink("/tmp", tmp_path / "link")
    with pytest.raises(UnsafeError):
        safe_join(tmp_path, "link", "x")


def test_zip_ok_and_junk_skipped(tmp_path):
    z = make_zip(tmp_path / "a.zip", {"01_bunty.wav": b"RIFF", "__MACOSX/._01_bunty.wav": b"x",
                                      "notes.txt": b"hello", "sub/": b""})
    keep = check_zip(z, {".wav"}, ignored_exts={".txt"})
    assert [i.filename for i in keep] == ["01_bunty.wav"]
    out = extract_zip(z, tmp_path / "x", {".wav"}, ignored_exts={".txt"})
    assert out == [(tmp_path / "x" / "01_bunty.wav").resolve()]


@pytest.mark.parametrize("name", ["../evil.wav", "a/../../evil.wav", "/abs/evil.wav", "C:/evil.wav",
                                  "a\\..\\evil.wav"])
def test_zip_traversal_rejected(tmp_path, name):
    z = tmp_path / "t.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr(zipfile.ZipInfo(name), b"RIFF")
    with pytest.raises(UnsafeError):
        extract_zip(z, tmp_path / "x", {".wav"})
    assert not (tmp_path / "evil.wav").exists()


def test_zip_symlink_rejected(tmp_path):
    z = make_zip(tmp_path / "s.zip", {}, symlinks={"01_bunty.wav": "/etc/passwd"})
    with pytest.raises(UnsafeError, match="Symlink"):
        check_zip(z, {".wav"})


def test_zip_bad_extension(tmp_path):
    z = make_zip(tmp_path / "e.zip", {"run.sh": b"rm -rf /", "01_bunty.wav": b"x"})
    with pytest.raises(UnsafeError, match="not allowed"):
        check_zip(z, {".wav"})


def test_zip_too_many_entries(tmp_path):
    z = make_zip(tmp_path / "m.zip", {f"{i:03d}_a.wav": b"x" for i in range(30)})
    with pytest.raises(UnsafeError, match="too many"):
        check_zip(z, {".wav"}, max_entries=10)


def test_zip_bomb_total_size(tmp_path):
    z = make_zip(tmp_path / "b.zip", {"01_a.wav": b"\0" * (3 * config.MB), "02_a.wav": b"\0" * (3 * config.MB)})
    assert os.path.getsize(z) < 100_000  # compresses to almost nothing
    with pytest.raises(UnsafeError, match="too big"):
        check_zip(z, {".wav"}, max_total=4 * config.MB)


def test_not_a_zip(tmp_path):
    p = tmp_path / "x.zip"
    p.write_bytes(b"not a zip")
    with pytest.raises(UnsafeError, match="valid zip"):
        check_zip(p, {".wav"})
