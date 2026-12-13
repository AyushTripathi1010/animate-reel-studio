import os
import sys

import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import EPISODE, client, data_root, have_ffmpeg, make_zip, write_wav  # noqa: E402,F401

needs_ffmpeg = pytest.mark.skipif(not have_ffmpeg(), reason="ffmpeg missing")


def pack(tmp_path, entries, name="p.zip", **kw):
    return make_zip(tmp_path / name, entries, **kw).read_bytes()


def post_pack(client, data, **form):
    return client.post("/api/episodes/import-pack", files={"file": ("pack.zip", data)},
                       data={k: str(v).lower() for k, v in form.items()})


def ep_yaml(**over):
    d = dict(EPISODE, id="packed", characters=["bunty", "neha"])
    d["shots"] = [dict(EPISODE["shots"][0]), {"id": "02_neha", "speaker": "neha", "dialogue": "Kya?"}]
    d.update(over)
    return yaml.safe_dump(d).encode()


@needs_ffmpeg
def test_full_pack_import(client, tmp_path):
    w = write_wav(tmp_path / "w.wav").read_bytes()
    data = pack(tmp_path, {
        "mypack/episode.yaml": ep_yaml(),
        "mypack/characters/neha.yaml": yaml.safe_dump({"id": "neha", "name": "Neha", "kind": "human"}).encode(),
        "mypack/characters/bunty.yaml": yaml.safe_dump({"id": "bunty", "name": "CHANGED"}).encode(),
        "mypack/audio/01_bunty.wav": w,
        "mypack/music/bed.mp3": b"ID3fake",
        "mypack/images/bg.png": b"\x89PNGfake",
        "mypack/README.md": b"notes",
    })
    dry = post_pack(client, data, dry_run=True)
    assert dry.status_code == 200, dry.text
    assert dry.json()["dry_run"] and not (client.root / "episodes" / "packed.yaml").exists()
    r = post_pack(client, data)
    assert r.status_code == 200, r.text
    rep = r.json()
    assert rep["id"] == "packed" and rep["characters"] == ["neha"] and rep["skipped_characters"] == ["bunty"]
    assert rep["audio"] == ["01_bunty"]
    assert (client.root / "raw" / "packed" / "01_bunty.wav").exists()
    assert (client.root / "assets" / "user" / "packed" / "music" / "bed.mp3").exists()
    assert (client.root / "assets" / "user" / "packed" / "images" / "bg.png").exists()
    assert yaml.safe_load((client.root / "characters" / "bunty.yaml").read_text())["name"] == "Bunty"
    # second import: exists
    r = post_pack(client, data)
    assert r.status_code == 422 and "already exists" in r.json()["errors"][0]
    r = post_pack(client, data, overwrite=True, new_id="packed2")
    assert r.status_code == 200 and r.json()["id"] == "packed2"


@pytest.mark.parametrize("entries,expect", [
    ({}, "exactly one episode"),
    ({"a.yaml": b"id: a\nshots: []\n", "b.json": b"{}"}, "exactly one episode"),
    ({"ep.yaml": b"id: [oops"}, "not valid YAML"),
    ({"ep.yaml": b"- just\n- a list\n"}, "mapping"),
    ({"ep.yaml": b"id: Bad Id\nshots: []\n"}, "Invalid episode id"),
    ({"ep.yaml": b"id: ok\ngenre: polka\nshots: []\n"}, "unknown genre"),
    ({"ep.yaml": b"id: ok\nshots: []\n", "audio/05_nobody.wav": b"RIFF"}, "no spoken line"),
    ({"ep.yaml": b"id: ok\nshots: []\n", "scripts/x.yaml": b"a: 1"}, "unexpected places"),
    ({"ep.yaml": b"id: ok\nshots: []\n", "audio/x.py": b"import os"}, "not allowed"),
    ({"ep.yaml": b"id: ok\nshots: []\n", "../../evil.wav": b"RIFF"}, "Unsafe path"),
])
def test_pack_errors(client, tmp_path, entries, expect):
    r = post_pack(client, pack(tmp_path, entries))
    assert r.status_code in (400, 422), r.text
    body = r.json()
    text = " ".join(body.get("errors") or [body["detail"]])
    assert expect in text, text
    assert [e["id"] for e in client.get("/api/episodes").json()] == ["ep1"]  # nothing written


def test_pack_symlink_rejected(client, tmp_path):
    r = post_pack(client, pack(tmp_path, {"ep.yaml": b"id: ok\nshots: []\n"},
                               symlinks={"audio/01_x.wav": "/etc/passwd"}))
    assert r.status_code == 400 and "Symlink" in r.json()["detail"]


def test_pack_bomb_rejected(client, tmp_path, monkeypatch):
    from app.api import config
    monkeypatch.setattr(config, "MAX_ZIP_TOTAL", 2 * config.MB)
    r = post_pack(client, pack(tmp_path, {"ep.yaml": b"id: ok\nshots: []\n",
                                          "music/big.wav": b"\0" * (3 * config.MB)}))
    assert r.status_code == 400 and "too big" in r.json()["detail"]


def test_pack_not_zip(client):
    r = client.post("/api/episodes/import-pack", files={"file": ("pack.zip", b"hello")})
    assert r.status_code == 400
    r = client.post("/api/episodes/import-pack", files={"file": ("pack.tar", b"hello")})
    assert r.status_code == 400
