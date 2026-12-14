"""Engine: line styles (normal / whisper / loud), per-style level and look, final-mix loudness, Part 1 regression."""
import hashlib
import math
import re
import subprocess
import tempfile
from pathlib import Path

import cairo
import numpy as np
import pytest
import yaml

from engine import ROOT, SR, FPS, W, H, schema, render, audio, presets, shots as shots_mod, figures

from test_engine_render import write_wav

PART1 = ROOT / "episodes" / "part1.yaml"
# Hashes of the Part 1 mix / frames made by the engine BEFORE styles and loudness were added (same fake audio).
# levels=False must reproduce the old audio exactly; the frames must never change.
PART1_OLD_AUDIO_SHA1 = "81d0a50734fe5280c3b88f8a234fa86e79c70b09"
PART1_FRAMES_SHA1 = "8fb68e797b0b88573fa566e2f7804d43cf461f20"


# ------------------------------------------------------------------ schema
def test_styles_option_and_inference():
    assert schema.OPTIONS["styles"] == ["normal", "whisper", "loud"]
    inf = lambda **s: schema.infer_style(s)                                     # noqa: E731
    for d in ("Whisper, scared, slow", "whispering", "Defeated whisper", "whispered", "fusfusa ke", "FUSFUSATE hue"):
        assert inf(direction=d) == "whisper", d
    for d in ("Shout, fired up", "Scream", "screaming", "yells", "Loud and cheerful", "loudly", "chillate hue",
              "Chilla ke"):
        assert inf(direction=d) == "loud", d
    for d in ("", "Calm", "Yellow light, mellow", "Cloudy mood", "Shoutout to the fans?"):
        assert inf(direction=d) == "normal", d
    assert inf(direction="Loud whisper") == "whisper"                       # whisper is checked first
    assert inf(direction="Whisper", style="normal") == "normal"             # explicit style wins
    assert inf(direction="", style="Loud") == "loud"
    assert inf(direction="whisper", style="bogus") == "whisper"             # invalid explicit value is ignored here
    assert inf(direction="Scream", style="loud", _style_auto="loud") == "loud"
    assert inf(direction="Calm", style="loud", _style_auto="loud") == "normal"   # inferred earlier: re-inferred


def test_part1_and_samples_line_styles():
    st = schema.line_styles(schema.load_episode(PART1))
    assert list(st) == schema.line_ids(schema.load_episode(PART1))
    assert st["07_bunty"] == "whisper" and st["09_pappu"] == "loud"
    assert {v for k, v in st.items() if k not in ("07_bunty", "09_pappu")} == {"normal"}
    h = schema.line_styles(schema.load_episode(ROOT / "samples" / "horror_sample.yaml"))
    assert h["01_dadi"] == "whisper" and h["06_riya"] == "loud" and h["02_riya"] == "normal"
    # raw dicts work too (no preset, no file)
    raw = {"shots": [{"id": "01_a", "speaker": "a", "dialogue": "x", "direction": "whispering"},
                     {"id": "s02", "speaker": None},
                     {"id": "03_b", "dialogue": "y", "style": "loud"}]}
    assert schema.line_styles(raw) == {"01_a": "whisper", "03_b": "loud"}
    assert schema.from_txt("01_bunty|Gaye.|Defeated whisper")["shots"][0].get("style") is None
    assert schema.line_styles(schema.from_txt("01_bunty|Gaye.|Defeated whisper")) == {"01_bunty": "whisper"}


def _ep(**shot):
    s = {"id": "01_bunty", "speaker": "bunty", "dialogue": "Gaye.", "direction": "Calm"}
    s.update(shot)
    return {"id": "st", "title": "St", "genre": "comedy", "characters": ["bunty"],
            "shots": [s, {"id": "s02", "speaker": None, "type": "reaction"}]}


def test_style_validation():
    assert schema.validate_episode(_ep(style="whisper")) == []
    errs = schema.validate_episode(_ep(style="shouty"))
    assert any(e.startswith("shot 1 (01_bunty): unknown style 'shouty'. Allowed: normal, whisper, loud") for e in errs)
    ep = _ep(); ep["shots"][1]["style"] = "loud"
    errs, warns = schema.check_episode(ep)
    assert errs == [] and any("style on a silent shot" in w for w in warns)
    assert schema.check_episode(_ep(style="Whisper"))[0] == []                # case-insensitive
    assert schema.normalize_shots(_ep(style="Whisper"))[0]["style"] == "whisper"


def test_inferred_style_is_not_saved_but_explicit_is(tmp_path):
    p = tmp_path / "st.yaml"
    schema.dump_episode(_ep(direction="Whisper, scared"), p)
    ep = schema.load_episode(p)
    assert ep["shots"][0]["style"] == "whisper"                               # inferred on load
    assert schema.check_episode(ep) == ([], [])                               # _style_auto is not an unknown key
    # app-style edit: load (normalised) -> change the direction -> save -> load
    ep["shots"][0]["direction"] = "Shout it"
    schema.dump_episode(ep, p)
    raw = yaml.safe_load(p.read_text())
    assert "style" not in raw["shots"][0] and "_style_auto" not in raw["shots"][0]
    assert schema.load_episode(p)["shots"][0]["style"] == "loud"              # follows the new direction
    # an explicit choice that differs from the direction is kept
    ep = schema.load_episode(p)
    ep["shots"][0]["style"] = "whisper"
    schema.dump_episode(ep, p)
    assert yaml.safe_load(p.read_text())["shots"][0]["style"] == "whisper"
    assert schema.load_episode(p)["shots"][0]["style"] == "whisper"
    # explicit style in the source file survives a load/save round trip even when it equals the inference
    schema.dump_episode(_ep(direction="Whisper", style="whisper"), p)
    schema.dump_episode(schema.load_episode(p), p)
    assert yaml.safe_load(p.read_text())["shots"][0]["style"] == "whisper"
    # JSON export of a normalised episode (keeps _style_auto) re-imports as inferred
    j = tmp_path / "st.json"
    import json
    j.write_text(json.dumps({k: v for k, v in schema.load_episode(tmp_path / "st.yaml").items() if k != "_dir"}))
    assert schema.load_episode(j)["shots"][0]["style"] == "whisper"


# ------------------------------------------------------------------ look
def test_whisper_look_defaults():
    figs = {"bunty": {"size": 1.0}, "pappu": {"size": 1.0}}
    cfg = presets.load_preset("comedy")["styles"]["whisper"]
    assert cfg["mood"] == "secretive" and 0 < cfg["mouth"] < 1 and "secretive" in schema.OPTIONS["moods"]
    shot = {"speaker": "bunty", "style": "whisper"}
    view = {"type": "two-shot", "cast": [{"who": "bunty"}, {"who": "pappu"}]}
    out, by = shots_mod.resolve_cast(shot, view, .5, 2.0, .8, figs, cfg)
    assert by["bunty"]["mood"] == "secretive" and by["bunty"]["mouth"] == pytest.approx(.8 * cfg["mouth"])
    assert by["pappu"]["mood"] == "idle" and by["pappu"]["mouth"] == 0.0       # only the speaker
    view = {"type": "close-up", "cast": [{"who": "bunty", "mood": "dead"}]}  # explicit mood: untouched
    out, by = shots_mod.resolve_cast(shot, view, .5, 2.0, .8, figs, cfg)
    assert by["bunty"]["mood"] == "dead" and by["bunty"]["mouth"] == .8
    out, by = shots_mod.resolve_cast({"speaker": "bunty"}, {"cast": [{"who": "bunty"}]}, .5, 2.0, .8, figs, None)
    assert by["bunty"]["mood"] == "idle" and by["bunty"]["mouth"] == .8      # no style config: as before


def test_whisper_preview_differs(tmp_path):
    base = _ep(direction="Whisper, scared")
    render.render_shot_preview(base, 0, tmp_path / "w.png", t=.6)
    normal = _ep(direction="Whisper, scared", style="normal")
    render.render_shot_preview(normal, 0, tmp_path / "n.png", t=.6)
    moody = _ep(direction="Whisper, scared", cast=[{"who": "bunty", "mood": "idle"}])
    render.render_shot_preview(moody, 0, tmp_path / "m.png", t=.6)
    rd = lambda n: (tmp_path / n).read_bytes()                               # noqa: E731
    assert rd("w.png") != rd("n.png")
    assert rd("m.png") == rd("n.png")                                        # explicit mood: no whisper look
    for m in figures.MOODS:
        assert m in schema.OPTIONS["moods"]


# ------------------------------------------------------------------ per-style level
def test_style_line():
    t = np.arange(SR) / SR
    a = (np.sin(2 * np.pi * 220 * t) * np.linspace(.1, .8, SR)).astype(np.float32)
    assert np.array_equal(audio.style_line(a, None), a)
    assert np.array_equal(audio.style_line(a, {"gain": 1.0}), a)
    w = audio.style_line(a, {"gain": .55})
    assert np.abs(w).max() == pytest.approx(.8 * .55, abs=1e-3)
    ld = audio.style_line(a, {"gain": 1.0, "limit": 1.6})
    assert np.abs(ld).max() == pytest.approx(np.abs(a).max(), abs=1e-4)     # same peak ...
    rms = lambda x: float(np.sqrt(np.mean(x ** 2)))                          # noqa: E731
    assert rms(ld) > rms(a) * 1.2                                            # ... but denser (louder)
    d = presets.DEFAULT_PRESET["styles"]
    assert d["normal"]["gain"] == 1.0 and d["whisper"]["gain"] < 1 and d["loud"]["limit"] > 0


def _rms_db(x):
    return 20 * math.log10(float(np.sqrt(np.mean(np.asarray(x, np.float64) ** 2))) + 1e-12)


def test_whisper_sits_lower_in_the_mix(tmp_path):
    ad = tmp_path / "a"; ad.mkdir()
    for lid in ("01_bunty", "02_pappu", "03_bunty"):
        write_wav(ad / f"{lid}.wav", .8, sr=44100)                          # identical recordings
    ep = {"id": "lv", "title": "Lv", "genre": "comedy", "characters": ["bunty", "pappu"], "music": False,
          "shots": [{"id": "01_bunty", "dialogue": "a", "direction": "Calm", "transition": "cut"},
                    {"id": "02_pappu", "dialogue": "b", "direction": "whispering", "transition": "cut"},
                    {"id": "03_bunty", "dialogue": "c", "direction": "Shout!", "transition": "cut"}]}
    R = render.prepare(ep)
    A = render.build_audio(R, ad, True, str(tmp_path), levels=True)
    assert A["styles"] == {"01_bunty": "normal", "02_pappu": "whisper", "03_bunty": "loud"}
    seg = []
    for i, s in enumerate(R["shots"]):
        i0 = int((A["starts"][i] + s["lead_in"]) * SR)
        seg.append(A["mix"][i0:i0 + len(A["clips"][i])])
    n, w, l = (_rms_db(x) for x in seg)
    assert -6.5 < w - n < -4.0                       # whisper gain 0.55 = -5.2 dB
    assert l - n > 1.0                               # loud: soft-limited, denser
    off = render.build_audio(R, ad, True, str(tmp_path), levels=False)
    assert off["loudness"] is None
    seg = [off["mix"][int((off["starts"][i] + s["lead_in"]) * SR):][:len(off["clips"][i])] for i, s in enumerate(R["shots"])]
    assert abs(_rms_db(seg[1]) - _rms_db(seg[0])) < .3                       # old engine: flattened


# ------------------------------------------------------------------ final loudness
def test_normalize_loudness_targets():
    t = np.arange(8 * SR) / SR
    quiet = (np.sin(2 * np.pi * 300 * t) * .05 * (1 + .5 * np.sin(t * 3))).astype(np.float32)
    y, info = audio.normalize_loudness(quiet, -14, -1.5)
    m = audio.measure_loudness(y)
    assert abs(m["i"] + 14) <= .3 and info["output_i"] == pytest.approx(m["i"], abs=.2)
    assert 20 * math.log10(audio.true_peak(y)) <= -1.5 + 1e-3 and info["limited_db"] == 0.0
    spiky = quiet.copy()
    spiky[SR * 3:SR * 3 + 300] = .95                                        # one big peak: needs the limiter
    y, info = audio.normalize_loudness(spiky, -14, -1.5)
    assert info["limited_db"] > 3 and abs(audio.measure_loudness(y)["i"] + 14) <= .5
    assert 20 * math.log10(audio.true_peak(y)) <= -1.5 + 1e-3
    far = slice(SR * 6, SR * 7)                                             # far from the peak: plain gain
    ratio = np.abs(y[far]).max() / np.abs(spiky[far]).max()
    assert ratio == pytest.approx(10 ** (info["gain_db"] / 20), rel=.02)
    sil = np.zeros(SR, np.float32)
    y, info = audio.normalize_loudness(sil)
    assert np.array_equal(y, sil) and info["gain_db"] == 0.0
    loud = np.tanh(np.sin(2 * np.pi * 120 * t) * 3).astype(np.float32)      # hot input is turned down
    y, info = audio.normalize_loudness(loud, -14, -1.5)
    assert info["gain_db"] < 0 and abs(audio.measure_loudness(y)["i"] + 14) <= .3


def _mp4_loudness(p):
    err = subprocess.run([audio.FFMPEG, "-hide_banner", "-nostats", "-i", str(p), "-vn", "-af",
                          "ebur128=peak=true:framelog=quiet", "-f", "null", "-"], capture_output=True, text=True).stderr
    summ = err[err.rfind("Summary:"):]
    return float(re.search(r"I:\s+(-?[\d.]+) LUFS", summ).group(1)), float(re.search(r"Peak:\s+(-?[\d.]+) dBFS", summ).group(1))


def test_render_levels_and_mix_settings(tmp_path):
    from test_engine_render import short_ep
    ad = tmp_path / "a"; ad.mkdir()
    write_wav(ad / "01_bunty.wav", .9); write_wav(ad / "03_pappu.wav", .7, sr=44100)
    ep = short_ep()
    ep["shots"][2]["direction"] = "whisper"
    r = render.render_episode(ep, ad, tmp_path / "on.mp4")
    assert r["styles"] == {"01_bunty": "normal", "03_pappu": "whisper"}
    lo = r["loudness"]
    assert lo["target_i"] == -14.0 and lo["target_tp"] == -1.5 and abs(lo["output_i"] + 14) <= .3
    assert lo["output_tp"] <= -1.5 + 1e-3
    i, tp = _mp4_loudness(tmp_path / "on.mp4")
    assert abs(i + 14) < 1.0 and tp < -0.5                                  # after AAC
    r2 = render.render_episode(ep, ad, tmp_path / "off.mp4", levels=False)
    assert r2["loudness"] is None and r2["shots"] == r["shots"]
    # preset mix block: off, or another target
    R = render.prepare(ep)
    for mixcfg, want in ((False, None), ({"lufs": None}, None), ({"enabled": False, "lufs": -14}, None),
                         ({"lufs": -18, "true_peak": -2}, (-18.0, -2.0))):
        R["preset"]["mix"] = mixcfg
        assert render.mix_settings(R["preset"]) == want
    R["preset"]["mix"] = {"lufs": -18, "true_peak": -2}
    A = render.build_audio(R, ad, True, str(tmp_path))
    assert abs(audio.measure_loudness(A["mix"])["i"] + 18) <= .3 and A["loudness"]["output_tp"] <= -2 + 1e-3
    assert render.main([str(PART1), str(tmp_path / "none"), str(tmp_path / "x.mp4"), "--no-levels"]) == 1


# ------------------------------------------------------------------ Part 1 regression
def part1_audio(ad):
    ids = schema.line_ids(schema.load_episode(PART1))
    for k, lid in enumerate(ids):
        write_wav(ad / f"{lid}.wav", .6 + .13 * k, sr=44100 if k % 2 else 22050, amp=.15 + .05 * (k % 4), f0=120 + 17 * k)


def _frames_sha1(R, A, every=6):
    h = hashlib.sha1()
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    done = 0
    for i, s in enumerate(R["shots"]):
        a = A["clips"][i]; peak = np.abs(a).max() + 1e-6; lead = float(s.get("lead_in", 0)); d = A["durs"][i]
        for f in range(int(round(d * FPS))):
            if done % every == 0:
                t = f / FPS
                m = render.mouth_level(a, peak, t, lead) if s.get("speaker") else 0.0
                render.draw_full_frame(surf, R, i, t, d, m, done)
                surf.flush(); h.update(bytes(surf.get_data()))
            done += 1
    return h.hexdigest()


def test_part1_identical_video_and_old_audio_without_levels():
    with tempfile.TemporaryDirectory() as td:
        ad = Path(td); part1_audio(ad)
        R = render.prepare(PART1)
        off = render.build_audio(R, ad, True, td, levels=False)
        assert hashlib.sha1((off["mix"] * 32000).astype(np.int16).tobytes()).hexdigest() == PART1_OLD_AUDIO_SHA1
        on = render.build_audio(R, ad, True, td)                            # levels on (default)
        assert on["durs"] == off["durs"] and len(on["mix"]) == len(off["mix"])
        assert all(np.array_equal(a, b) for a, b in zip(on["clips"], off["clips"]))   # lip sync unchanged
        assert abs(on["loudness"]["output_i"] + 14) <= .3
        assert _frames_sha1(R, on) == PART1_FRAMES_SHA1


def test_secretive_mood_draws_on_every_kind(tmp_path):
    from engine import characters
    for cid in characters.list_characters():
        characters.render_character_png(cid, tmp_path / f"{cid}.png", mood="secretive")
    for kind, sp in [("animal", s) for s in characters.ANIMALS] + [("creature", s) for s in characters.CREATURES]:
        characters.render_character_png({"id": sp, "kind": kind, "species": sp}, tmp_path / f"{sp}.png",
                                        mood="secretive")
    assert (tmp_path / "bunty.png").stat().st_size > 1000
