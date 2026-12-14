"""Engine: audio by line id, beeps, short render to a valid mp4, previews, character PNGs."""
import shutil
import subprocess
import wave

import numpy as np
import pytest

from engine import ROOT, SR, schema, render, audio, characters

FFPROBE = shutil.which("ffprobe") or "/opt/homebrew/bin/ffprobe"


def write_wav(path, secs, sr=22050, amp=.3, pad=.2, f0=150):
    t = np.arange(int(secs * sr)) / sr
    v = sum(np.sin(2 * np.pi * f0 * h * t) / h for h in range(1, 5)) * (np.sin(np.pi * t * 4) ** 2) * amp
    a = np.concatenate([np.zeros(int(pad * sr)), v, np.zeros(int(pad * sr))])
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((np.clip(a, -1, 1) * 32000).astype(np.int16).tobytes())


def short_ep(genre="comedy"):
    return {"id": "short", "title": "Short", "genre": genre, "language": "hinglish", "characters": ["bunty", "pappu"],
            "shots": [
                {"id": "01_bunty", "speaker": "bunty", "dialogue": "Bhenchod delete kar", "min_seconds": .8,
                 "cast": [{"who": "bunty", "mood": "scared", "gesture": "hands-up"}], "sfx": [{"name": "thud", "at": 0}],
                 "beep": [{"word": "Bhenchod"}]},
                {"id": "s02", "speaker": None, "type": "two-shot", "min_seconds": .8, "transition": "flash",
                 "cast": [{"who": "bunty", "mood": "shock"}, {"who": "pappu", "mood": "laugh", "gesture": "point"}]},
                {"id": "03_pappu", "speaker": "pappu", "dialogue": "Chill", "min_seconds": .8, "type": "phone-screen",
                 "transition": "glitch", "effects": [{"name": "speaker-echo"}]}]}


def ffprobe_duration(p):
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height",
                          "-of", "default=nw=1", str(p)], capture_output=True, text=True).stdout
    return out


def test_short_render(tmp_path):
    ad = tmp_path / "audio"; ad.mkdir()
    write_wav(ad / "03_pappu.wav", .7, sr=44100)   # files deliberately created out of order
    write_wav(ad / "01_bunty.wav", .9)
    (ad / "00_zzz_unrelated.wav").write_bytes(b"")  # ignored: not a line id of this episode
    seen = []
    r = render.render_episode(short_ep(), ad, tmp_path / "out.mp4", progress=lambda f, m: seen.append(f))
    info = ffprobe_duration(r["out"])
    assert "codec_type=video" in info and "codec_type=audio" in info and "width=720" in info and "height=1280" in info
    dur = float([l for l in info.splitlines() if l.startswith("duration=")][0].split("=")[1])
    assert abs(dur - r["duration"]) < .15 and 2.0 < r["duration"] < 4.0
    assert len(r["shots"]) == 3 and r["shots"][1] == pytest.approx(.792, abs=.01)
    # spoken shot: lead_in + voiced + tail
    assert r["shots"][0] == pytest.approx(round((.15 + .9 + .25) * 24) / 24, abs=.05)
    assert seen[0] == 0.0 and seen[-1] == 1.0 and seen == sorted(seen)


@pytest.mark.parametrize("genre", ["horror", "motivational"])
def test_short_render_other_genres(tmp_path, genre):
    ad = tmp_path / "a"; ad.mkdir()
    write_wav(ad / "01_bunty.wav", .5); write_wav(ad / "03_pappu.wav", .5)
    r = render.render_episode(short_ep(genre), ad, tmp_path / "o.mp4", censor=False)
    assert (tmp_path / "o.mp4").stat().st_size > 10000


def test_missing_and_silent_audio(tmp_path):
    ad = tmp_path / "a"; ad.mkdir()
    write_wav(ad / "01_bunty.wav", .5)
    with pytest.raises(render.MissingAudioError) as ei:
        render.render_episode(short_ep(), ad, tmp_path / "o.mp4")
    assert ei.value.missing == ["03_pappu"] and "03_pappu" in str(ei.value)
    write_wav(ad / "03_pappu.wav", .5, amp=0.0)
    with pytest.raises(audio.AudioError) as ei:
        render.render_episode(short_ep(), ad, tmp_path / "o.mp4")
    assert "03_pappu" in str(ei.value) and "silent" in str(ei.value)
    (ad / "03_pappu.wav").write_bytes(b"")
    with pytest.raises(audio.AudioError) as ei:
        render.render_episode(short_ep(), ad, tmp_path / "o.mp4")
    assert "03_pappu" in str(ei.value) and "empty" in str(ei.value)


def test_load_line_formats(tmp_path):
    import soundfile as sf
    t = np.arange(SR) / SR
    sig = np.concatenate([np.zeros(4410), np.sin(2 * np.pi * 200 * t) * .5, np.zeros(4410)])
    sf.write(tmp_path / "f.wav", sig.astype(np.float32), 48000, subtype="FLOAT")
    a = audio.load_line(tmp_path / "f.wav", "x")
    assert abs(len(a) / SR - 48000 / 48000 * len(sig) / 48000 + .2) < .05     # silence trimmed
    assert abs(np.abs(a).max() - .8) < .01                                     # normalised
    sf.write(tmp_path / "s.wav", np.stack([sig, sig], 1).astype(np.float32), 22050)
    assert len(audio.load_line(tmp_path / "s.wav", "y")) > 0


def test_beep_ranges():
    ep = short_ep()
    rng = render.beep_ranges(ep, "01_bunty", 1.9)
    assert len(rng) == 1 and rng[0][0] == 0.0 and 0.6 < rng[0][1] < 0.9    # first word of 19 chars
    ep["shots"][2]["beep"] = [{"start": .1, "end": .3}, {"start": 1.0, "end": 9.0}]
    assert render.beep_ranges(ep, "03_pappu", 1.5) == [(0.1, 0.3), (1.0, 1.5)]
    p1 = render.beep_ranges(ROOT / "episodes" / "part1.yaml", "03_pappu", 2.0)
    assert len(p1) == 2 and p1[0][1] < p1[1][0]
    a = np.zeros(SR, np.float32)
    b = audio.apply_beeps(a, [(.2, .4)])
    assert np.abs(b[int(.25 * SR):int(.35 * SR)]).max() > .4 and np.abs(b[:int(.19 * SR)]).max() == 0
    spec = np.abs(np.fft.rfft(b[int(.21 * SR):int(.39 * SR)]))
    assert abs(np.argmax(spec) * SR / len(b[int(.21 * SR):int(.39 * SR)]) - 1000) < 10


def test_shot_preview_and_character_png(tmp_path):
    ep = schema.load_episode(ROOT / "samples" / "horror_sample.yaml")
    for i in range(len(ep["shots"])):
        out = render.render_shot_preview(ep, i, tmp_path / f"p{i}.png")
        assert open(out, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
    render.render_shot_preview(ROOT / "episodes" / "part1.yaml", 9, tmp_path / "t.png", t=2.0)
    with pytest.raises(IndexError):
        render.render_shot_preview(ep, 99, tmp_path / "x.png")
    for cid in characters.list_characters():
        for mood in schema.OPTIONS["moods"][::4]:
            characters.render_character_png(cid, tmp_path / f"{cid}_{mood}.png", mood=mood)
    for kind, sp in [("animal", s) for s in characters.ANIMALS] + [("creature", s) for s in characters.CREATURES]:
        characters.render_character_png({"id": sp, "kind": kind, "species": sp}, tmp_path / f"{sp}.png",
                                        mood="laugh", gesture="clap")
    assert (tmp_path / "parrot.png").exists()


def test_asset_paths_are_safe(tmp_path):
    with pytest.raises(audio.AudioError):
        audio.resolve_asset("../secret.wav", [tmp_path])
    with pytest.raises(audio.AudioError):
        audio.resolve_asset("/etc/passwd", [tmp_path])
    (tmp_path / "sfx").mkdir(); write_wav(tmp_path / "sfx" / "boom.wav", .2)
    assert audio.resolve_asset("sfx/boom.wav", [tmp_path]).name == "boom.wav"
    assert len(audio.synth({"type": "file", "path": "sfx/boom.wav"}, [tmp_path])) > 0


def test_cli_errors(tmp_path, capsys):
    p = tmp_path / "e.yaml"
    schema.dump_episode(short_ep(), p)
    assert render.main([str(p), str(tmp_path / "noaudio"), str(tmp_path / "o.mp4")]) == 1
    assert "missing audio" in capsys.readouterr().err


def test_cancel_cleans_up(tmp_path):
    ad = tmp_path / "a"; ad.mkdir()
    write_wav(ad / "01_bunty.wav", .9); write_wav(ad / "03_pappu.wav", .9)

    class Cancelled(Exception):
        pass

    def prog(f, msg):
        if f > .3:
            raise Cancelled()
    with pytest.raises(Cancelled):
        render.render_episode(short_ep(), ad, tmp_path / "o.mp4", progress=prog)
    assert not (tmp_path / "o.mp4").exists()


def test_pack_music_and_sfx_files(tmp_path):
    ad = tmp_path / "a"; ad.mkdir()
    write_wav(ad / "01_bunty.wav", .5); write_wav(ad / "03_pappu.wav", .5)
    (tmp_path / "music").mkdir(); (tmp_path / "sfx").mkdir()
    write_wav(tmp_path / "music" / "bed.wav", 1.0, f0=220)
    write_wav(tmp_path / "sfx" / "boom.wav", .3, f0=60)
    ep = short_ep()
    ep["_dir"] = str(tmp_path)
    ep["music"] = "music/bed.wav"
    ep["shots"][1]["sfx"] = [{"file": "sfx/boom.wav", "at": 0.1}]
    r = render.render_episode(ep, ad, tmp_path / "o.mp4")
    assert (tmp_path / "o.mp4").exists() and r["duration"] > 2
    ep["shots"][1]["sfx"] = [{"file": "../x.wav"}]
    assert any("relative path" in e for e in schema.validate_episode(ep))


def test_load_line_keeps_a_quiet_whisper(tmp_path):
    """A quiet (converted whisper) line: the fixed .02 trim cut its soft start/end or called it silent."""
    import soundfile as sf
    rng = np.random.default_rng(0)
    n = SR
    env = np.concatenate([np.linspace(0.2, 1, n // 2), np.linspace(1, 0.2, n - n // 2)])
    sig = (0.006 * rng.standard_normal(n) * env).astype(np.float32)        # peak ~0.025, edges ~0.005
    sig = np.concatenate([np.zeros(4410, np.float32), sig, np.zeros(4410, np.float32)])
    sf.write(tmp_path / "w.wav", sig, SR, subtype="FLOAT")
    a = audio.load_line(tmp_path / "w.wav", "w")
    assert len(a) / SR > 0.95                                                 # nearly all of the 1 s kept
    sf.write(tmp_path / "q.wav", (sig * 0.5).astype(np.float32), SR, subtype="FLOAT")
    assert len(audio.load_line(tmp_path / "q.wav", "q")) / SR > 0.95          # peak < .02: not "silent"
    sf.write(tmp_path / "z.wav", (sig * 0.01).astype(np.float32), SR, subtype="FLOAT")
    with pytest.raises(audio.AudioError, match="silent"):
        audio.load_line(tmp_path / "z.wav", "z")
