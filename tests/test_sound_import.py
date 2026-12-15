"""My sounds import (app/api/sound_import.py + POST /api/sounds/drafts): any audio / video format ffmpeg can read
(generated here with ffmpeg: no audio file is committed), and the safety rules (format / decoder whitelists, no
network protocols, limits, timeouts, path traversal, zips)."""
import io
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(__file__))
from app_fixtures import make_zip  # noqa: E402
from pack_fixtures import real_client, real_root  # noqa: E402,F401
from sound_fixtures import FFMPEG, FORMATS, have_encoder, make_media  # noqa: E402

from app.api import config, sound_import as si  # noqa: E402
from engine import soundlib  # noqa: E402

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg") and not os.path.exists(FFMPEG), reason="ffmpeg missing")


def _import(path, tmp, name=None, **kw):
    import tempfile
    w = Path(tempfile.mkdtemp(prefix=f"w_{path.stem}_", dir=tmp))
    shutil.copy(path, w / "in.bin")
    return si.import_file(w / "in.bin", w, name or path.name, **kw)


# ------------------------------------------------------------------ formats
@pytest.mark.parametrize("kind", list(FORMATS))
def test_every_format_decodes_to_48k_mono(tmp_path, kind):
    enc = FORMATS[kind][2]
    if not have_encoder(enc):
        pytest.skip(f"this ffmpeg has no {enc} encoder (decoding {kind} is still allowed)")
    p = make_media(tmp_path, kind)
    r = _import(p, tmp_path)
    a = r["audio"]
    assert r["duration"] == pytest.approx(len(a) / 48000, abs=1e-3)
    tol = 0.06 if kind == "wma" else 0.02            # wma adds encoder delay / drops the padding
    assert abs(r["duration"] - 0.6) <= tol, r
    s, e = soundlib.suggest_trim(a, 48000, "hit")
    lo, hi = (0.05, 0.6) if kind == "wma" else (0.12, 0.6)
    assert lo <= s <= 0.16 and 0.44 <= e <= hi, (s, e)
    assert len(r["content_sha"]) == 64
    if FORMATS[kind][3]:
        assert "video_audio" in r["warnings"]


def test_stereo_is_mixed_to_mono_and_rates_are_converted(tmp_path):
    for sr in (8000, 96000):
        p = make_media(tmp_path / str(sr), "wav_s16", sr=sr, stereo=True)
        r = _import(p, tmp_path)
        assert r["sample_rate_in"] == sr and r["channels_in"] == 2
        assert abs(r["duration"] - 0.6) < 0.01
        on = r["audio"][int(.2 * 48000):int(.4 * 48000)]
        assert 0.3 < float(np.abs(on).max()) < 0.5          # (0.5 + 0.3) / 2 at most: both channels are in it


# ------------------------------------------------------------------ refusals
def test_png_renamed_mp3_is_refused(tmp_path):
    p = tmp_path / "pic.mp3"
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=8x8:d=0.1", "-frames:v", "1",
                    "-f", "image2", "-c:v", "png", "-y", str(p)], check=True)
    with pytest.raises(si.SoundImportError, match="cannot read this file"):
        _import(p, tmp_path)


def test_text_file_and_empty_file_are_refused(tmp_path):
    t = tmp_path / "notes.wav"
    t.write_text("hello, this is not audio\n" * 20)
    with pytest.raises(si.SoundImportError, match="cannot read this file as sound or video"):
        _import(t, tmp_path)
    e = tmp_path / "empty.wav"
    e.write_bytes(b"")
    w = tmp_path / "we"
    w.mkdir()
    with pytest.raises(si.SoundImportError, match="empty"):
        si.import_file(e, w, "empty.wav")


def test_video_without_audio_has_no_sound(tmp_path):
    p = tmp_path / "mute.mp4"
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=64x64:d=0.5:r=10", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-y", str(p)], check=True)
    with pytest.raises(si.SoundImportError, match="no sound in it"):
        _import(p, tmp_path)


def test_concat_list_and_m3u8_are_refused(tmp_path):
    target = make_media(tmp_path, "wav_s16")
    c = tmp_path / "list.wav"
    c.write_text(f"ffconcat version 1.0\nfile '{target}'\n")
    with pytest.raises(si.SoundImportError, match="cannot read"):
        _import(c, tmp_path)
    m = tmp_path / "play.wav"
    m.write_text(f"#EXTM3U\n#EXTINF:1,\nfile://{target}\n#EXTINF:1,\nhttp://127.0.0.1:9/x.wav\n")
    with pytest.raises(si.SoundImportError, match="cannot read"):
        _import(m, tmp_path)


def test_silent_and_too_short(tmp_path):
    p = tmp_path / "silent.wav"
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", "1", "-y", str(p)],
                   check=True)
    with pytest.raises(si.SoundImportError, match="silent"):
        _import(p, tmp_path)
    q = tmp_path / "short.wav"
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "sine=f=440:r=48000", "-t", "0.02", "-y", str(q)],
                   check=True)
    with pytest.raises(si.SoundImportError, match="shorter than"):
        _import(q, tmp_path)


def test_too_long_is_refused_and_long_input_is_capped(tmp_path, monkeypatch):
    p = tmp_path / "long.flac"
    subprocess.run([FFMPEG, "-v", "error", "-f", "lavfi", "-i", "sine=f=300:r=8000", "-t", "30", "-c:a", "flac",
                    "-y", str(p)], check=True)
    monkeypatch.setattr(config, "SOUND_MAX_INPUT_S", 20)
    with pytest.raises(si.SoundImportError, match="Cut it to under"):
        _import(p, tmp_path)
    monkeypatch.setattr(config, "SOUND_MAX_INPUT_S", 3 * 3600)
    monkeypatch.setattr(config, "SOUND_DECODE_WINDOW_S", 5)
    r = _import(p, tmp_path)
    assert abs(r["duration"] - 5) < 0.01 and "long_input" in r["warnings"]
    r = _import(p, tmp_path, offset=27.0)                   # Start at: another part of a long file
    assert abs(r["duration"] - 3) < 0.05 and "long_input" not in r["warnings"]


def test_lying_wav_header_is_capped_by_the_window(tmp_path, monkeypatch):
    """A WAV whose header claims hours: probe sees a long duration, the decode stops at the window."""
    import struct
    pcm = (np.sin(np.arange(48000) / 48000 * 2 * np.pi * 440) * 8000).astype("<i2").tobytes()
    big = 4 * 3600 * 48000 * 2
    hdr = b"RIFF" + struct.pack("<I", 36 + big) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 48000, 96000, 2, 16) \
        + b"data" + struct.pack("<I", big)
    p = tmp_path / "liar.wav"
    p.write_bytes(hdr + pcm)
    try:
        r = _import(p, tmp_path)
    except si.SoundImportError as e:            # refused as too long: also fine
        assert "Cut it to under" in str(e)
    else:
        assert r["duration"] <= 1.01


def test_timeout_is_enforced(tmp_path, monkeypatch):
    p = make_media(tmp_path, "flac", d=20.0)
    monkeypatch.setattr(config, "SOUND_DECODE_TIMEOUT_S", 0.001)
    with pytest.raises(si.SoundImportError, match="took too long|could not be decoded"):
        _import(p, tmp_path)


def test_file_size_cap_of_the_decoder(tmp_path, monkeypatch):
    p = make_media(tmp_path, "flac", d=20.0)
    monkeypatch.setattr(config, "SOUND_DECODE_FSIZE", 200_000)      # ~2 s of 48 kHz s16
    try:
        r = _import(p, tmp_path)
    except si.SoundImportError:
        return
    assert r["duration"] <= 2.2


def test_original_name_is_text_only(tmp_path):
    assert si.clean_name("../../evil.wav") == "evil.wav"
    assert si.clean_name("..\\..\\x\x00y.mp3") == "xy.mp3"
    assert si.clean_name("") == "sound"
    p = make_media(tmp_path, "wav_s16")
    r = _import(p, tmp_path, name="../../evil.wav")
    assert r["original_name"] == "evil.wav"


def test_every_command_is_an_argv_with_the_whitelists(tmp_path, monkeypatch):
    src = make_media(tmp_path, "mp3")
    seen = []
    real = si.subprocess.Popen

    def spy(cmd, *a, **kw):
        seen.append((cmd, kw))
        return real(cmd, *a, **kw)
    monkeypatch.setattr(si.subprocess, "Popen", spy)
    _import(src, tmp_path)
    assert len(seen) == 2
    for cmd, kw in seen:
        assert isinstance(cmd, list) and not kw.get("shell")
        i = cmd.index("-protocol_whitelist")
        assert cmd[i + 1] == "file,pipe" and "-format_whitelist" in cmd
        assert kw["stdin"] == subprocess.DEVNULL and kw["env"]["PATH"].startswith("/opt/homebrew/bin")
    dec = seen[1][0]
    assert "-nostdin" in dec and "-codec_whitelist" in dec and dec[dec.index("-f") + 1] == "mp3"
    assert dec[dec.index("-map_metadata") + 1] == "-1" and "-vn" in dec


# ------------------------------------------------------------------ the API: several files, zips
def _post(c, files, **data):
    return c.post("/api/sounds/drafts", files=[("files", f) for f in files], data=data)


def test_api_several_files_one_bad(real_client, tmp_path):
    good = make_media(tmp_path, "m4a_aac")
    vid = make_media(tmp_path, "mp4_video")
    r = _post(real_client, [(good.name, good.read_bytes()), ("notes.txt", b"not audio at all " * 50),
                            (vid.name, vid.read_bytes())])
    assert r.status_code == 200, r.text
    d = r.json()
    assert len(d["drafts"]) == 2 and len(d["errors"]) == 1 and d["errors"][0]["file"] == "notes.txt"
    assert "cannot read" in d["errors"][0]["message"]
    v = next(x for x in d["drafts"] if x["original_name"] == "IMG_1234.mp4")
    assert "video_audio" in v["warnings"] and v["suggest"]["name"].startswith("Sound")
    assert not list((real_client.root / "jobs" / "tmp").glob("sndimp_*"))        # temp dirs are gone
    r = _post(real_client, [("bad.wav", b"nope" * 10)])
    assert r.status_code == 400 and r.json()["errors"]


def test_api_upload_too_large_is_413(real_client, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "SOUND_MAX_UPLOAD", 1000)
    p = make_media(tmp_path, "wav_s16")
    r = _post(real_client, [(p.name, p.read_bytes())])
    assert r.status_code == 413 and "too large" in r.json()["detail"]


def test_api_zip_of_many_formats(real_client, tmp_path):
    files = {}
    for k in ("wav_s16", "mp3", "flac", "ogg_opus", "m4a_alac"):
        if have_encoder(FORMATS[k][2]):
            p = make_media(tmp_path, k, d=0.6 + 0.01 * len(files))       # different content each
            files[f"pack/{k}{p.suffix}"] = p.read_bytes()
    files["__MACOSX/._junk.wav"] = b"junk"
    files["readme.txt"] = b"hello"
    files["dup/again.wav"] = files["pack/wav_s16.wav"]
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as z:
        z.writestr("x.wav", b"x")
    files["nested.zip"] = inner.getvalue()
    zp = make_zip(tmp_path / "sounds.zip", files)
    r = _post(real_client, [("sounds.zip", zp.read_bytes())])
    assert r.status_code == 200, r.text
    d = r.json()
    n = len([k for k in files if k.startswith("pack/")])
    assert len(d["drafts"]) == n
    assert all(x["how"] == "zip" for x in d["drafts"])
    wav = next(x for x in d["drafts"] if x["original_name"] == "wav_s16.wav")
    assert "duplicate_in_batch" in wav["warnings"]
    assert any(e["file"] == "zip:nested.zip" and "inside a zip" in e["message"] for e in d["errors"])


@pytest.mark.parametrize("entries,symlinks,frag", [
    ({"../x.wav": b"RIFF"}, None, "Unsafe path"),
    ({"ok.wav": b"RIFF"}, {"link.wav": "/etc/passwd"}, "Symlinks"),
])
def test_api_unsafe_zips(real_client, tmp_path, entries, symlinks, frag):
    zp = make_zip(tmp_path / "bad.zip", entries, symlinks)
    r = _post(real_client, [("bad.zip", zp.read_bytes())])
    assert r.status_code == 400 and frag in r.json()["errors"][0]["message"]


def test_api_zip_limits(real_client, tmp_path, monkeypatch):
    zp = make_zip(tmp_path / "many.zip", {f"s{i}.wav": b"x" for i in range(301)})
    r = _post(real_client, [("many.zip", zp.read_bytes())])
    assert r.status_code == 400 and "too many entries" in r.json()["errors"][0]["message"]
    bomb = tmp_path / "bomb.zip"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("big.wav", b"\0" * (12 * 1024 * 1024))
    r = _post(real_client, [("bomb.zip", bomb.read_bytes())])
    assert r.status_code == 400 and "compression ratio" in r.json()["errors"][0]["message"]


def test_api_recording_draft_and_cross_site_post(real_client, tmp_path):
    p = make_media(tmp_path, "wav_s16")
    r = _post(real_client, [("recording.wav", p.read_bytes())], how="recording")
    assert r.status_code == 200 and r.json()["drafts"][0]["how"] == "recording"
    r = real_client.post("/api/sounds/drafts", files=[("files", ("x.wav", p.read_bytes()))],
                         headers={"origin": "https://evil.example"})
    assert r.status_code == 403
