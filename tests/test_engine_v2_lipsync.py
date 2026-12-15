"""S11 (G8) lip sync: mouth shapes from audio (closed, small, wide, round), pauses, stressed syllables -> brows."""
import math
import pickle
import wave
from pathlib import Path

import numpy as np
import pytest

from engine import ROOT, SR, audio, lipsync, lipsync_gate, rig, render, telemetry, acting
from engine.characters import load_character
from test_engine_render import short_ep
from test_engine_v2_facefit import _face_pixels
from engine import flat

REAL = sorted((ROOT / "converted" / "part1").glob("*.wav"))


def _write(path, a, sr=44100):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes((np.clip(a, -1, 1) * 32000).astype(np.int16).tobytes())


# ------------------------------------------------------------------ analysis
def test_synthetic_vowel_test_passes():
    """a / i / e -> wide, o / u -> round, s -> small, silence and an m murmur -> closed, for a man's, a woman's and
    a child's voice (pitch 120 / 230 / 300 Hz, formants x1 / x1.2 / x1.3)."""
    r = lipsync.vowel_test()
    assert r["pass"], [x for x in r["rows"] if not x["ok"]]
    assert len(r["rows"]) == 33 and min(x["share"] for x in r["rows"]) >= .8


def test_vowel_test_more_voices():
    r = lipsync.vowel_test(voices=((100.0, 1.0), (160.0, 1.1), (260.0, 1.25)))
    assert r["pass"], [x for x in r["rows"] if not x["ok"]]


def test_silence_is_closed_and_pauses_close_the_mouth():
    a, marks = lipsync.synth_line([("-", .2), ("a", .4), ("-", .3), ("o", .4), ("-", .2)])
    L = lipsync.analyze(a, 44100, 30)
    assert L["frames"] == math.ceil(len(a) / 44100 * 30) and len(L["vis"]) == len(L["open"]) == L["frames"]
    assert len(L["pauses"]) == 1
    s, e = L["pauses"][0]
    assert abs(s - .6) < .06 and abs(e - .9) < .06           # the 0.3 s gap between the vowels; not the ends
    for f in range(L["frames"]):
        tl = f / 30
        vis, op, _ = lipsync.at(L, tl, 30)
        if lipsync.in_pause(L, tl + lipsync.LEAD_FRAMES / 30, edge=1 / 30):
            assert vis == "closed" and op == 0.0
    # outside the line the mouth keeps its rest shape
    assert lipsync.at(L, -.5, 30)[0] is None and lipsync.at(L, L["dur"] + .2, 30)[0] is None
    assert lipsync.at(L, (L["frames"] - lipsync.LEAD_FRAMES) / 30, 30)[0] == "closed"     # lips close before the rest shape
    # a frame before the line already shows the first shape (the mouth leads the sound)
    assert lipsync.at(L, -1 / 30, 30)[0] is not None
    # all-silent and too-short audio give a closed track
    Z = lipsync.analyze(np.zeros(4410), 44100, 30)
    assert set(Z["vis"]) == {"C"} and Z["pauses"] == [] and Z["stress"] == []


def test_every_shape_is_held_two_frames():
    a, _ = lipsync.synth_line([("a", .1), ("u", .07), ("i", .1), ("-", .04), ("o", .2), ("s", .05), ("e", .2)])
    L = lipsync.analyze(a, 44100, 30)
    runs, k = [], 0
    v = L["vis"]
    while k < len(v):
        j = k
        while j < len(v) and v[j] == v[k]:
            j += 1
        runs.append(j - k); k = j
    assert min(runs) >= lipsync.MIN_HOLD


def test_openness_follows_loudness():
    loud, _ = lipsync.synth_line([("a", .4)])
    a = np.concatenate([loud * .1, loud])           # the same vowel 20 dB quieter, then full
    L = lipsync.analyze(a, 44100, 30)
    q = L["open"][3:9]; f = L["open"][15:21]
    assert np.mean(f) > np.mean(q) + .2 and max(L["open"]) <= 1.0 and min(L["open"]) >= 0.0


def test_stress_on_the_loud_syllable():
    segs = [("-", .15), ("a", .18), ("-", .08), ("e", .18), ("-", .08), ("a", .22), ("-", .08), ("o", .18), ("-", .15)]
    parts, t, loud_t = [], 0.0, None
    for i, (k, d) in enumerate(segs):
        x = lipsync.synth_segment(k, d, 44100, 130.0, 1.0, seed=i, level=.5 if i == 5 else .18)
        if i == 5:
            loud_t = (t, t + d)
        parts.append(x); t += d
    L = lipsync.analyze(np.concatenate(parts), 44100, 30)
    assert len(L["nuclei"]) >= 3 and len(L["stress"]) >= 1
    t0, s = L["stress"][0]
    assert loud_t[0] - .05 <= t0 <= loud_t[1] + .05 and s == pytest.approx(1.0)
    # the brow pulse: full at the nucleus, rising just before, gone well after
    assert lipsync.stress_pulse(L, t0) == pytest.approx(1.0)
    assert 0 < lipsync.stress_pulse(L, t0 - lipsync.STRESS_RISE / 2) < 1
    assert lipsync.stress_pulse(L, t0 - .3) == 0.0
    assert lipsync.stress_pulse(L, t0 + lipsync.STRESS_HOLD + lipsync.STRESS_FALL + .01) == 0.0


def test_one_profile_per_speaker():
    a1, _ = lipsync.synth_line([("a", .4), ("u", .4)])
    a2, _ = lipsync.synth_line([("i", .4), ("o", .4)], f0=230, scale=1.2)
    R = lipsync.analyze_lines([("x1", a1, 44100, "sir"), ("x2", a1, 44100, "sir"), ("y", a2, 44100, "riya")])
    assert R["x1"]["profile"] == R["x2"]["profile"] != R["y"]["profile"]
    assert R["y"]["profile"]["k"] > R["x1"]["profile"]["k"]       # a higher voice: formants scaled down


@pytest.mark.skipif(not REAL, reason="no converted Part 1 lines on this machine (user data)")
def test_real_lines_use_three_shapes():
    """Every converted Part 1 line (read only) uses >= 3 of the four shapes while it is spoken."""
    r = lipsync_gate.lines_check(REAL)
    assert r["pass"], [(x["line"], x["counts"]) for x in r["rows"] if not x["ok"]]
    assert r["min_shapes"] >= 3 and len(r["rows"]) == len(REAL)
    assert sum(1 for x in r["rows"] if x["stress"]) == len(REAL)            # every line has a stressed syllable


# ------------------------------------------------------------------ the rig
def test_mouth_shape_for_visemes():
    e = rig.expr("idle")
    assert [rig.mouth_shape(e, .6, v) for v in rig.VIS_SHAPES] == ["closed", "small", "wide", "round"]
    assert rig.mouth_shape(rig.expr("happy"), .6, "wide") == "grin"
    assert rig.mouth_shape(rig.expr("angry"), .6, "wide") == "shout"
    assert rig.mouth_shape(rig.expr("angry"), .6, "small") == "teeth"
    for mood in rig.EXPR:
        shp = rig.mouth_shape(rig.expr(mood), .0, "closed")
        assert shp not in acting.OPEN_SHAPES, (mood, shp)
        assert rig.mouth_shape(rig.expr(mood), .7, "closed") not in acting.OPEN_SHAPES
    # without lip sync the talk level decides, as before
    assert rig.mouth_shape(e, .6) == "wide" and rig.mouth_shape(e, .3) == "small"


def test_listener_ignores_visemes():
    C = rig.build(load_character("pappu", ROOT))
    p = rig.make_pose(C, mood="happy", talk=.8, vis="wide", listen=True, blink=0.0)
    assert p["vis"] is None and rig.mouth_shape(p["expr"], p["talk"], p["vis"]) not in acting.OPEN_SHAPES


@pytest.mark.parametrize("cid,mood", [("bunty", "scared"), ("pappu", "happy"), ("sir", "angry"), ("riya", "idle"),
                                      ("chintu", "shocked"), ("dadi", "sad")])
def test_every_viseme_stays_on_the_face(cid, mood):
    """The face fit covers the lip-sync shapes: fully open, on a turned head, every mouth stays inside the head."""
    C = rig.build(load_character(cid, ROOT))
    for ht in (-.5, 0.0, .5):
        for vis in rig.VIS_SHAPES:
            pose = rig.make_pose(C, f=ht, ht=ht, mood=mood, talk=1.0, vis=vis, blink=0.0)
            inside, mouth, _ = _face_pixels(C, pose, flat.ink_width(3.0))
            if rig.mouth_shape(pose["expr"], 1.0, vis) in acting.OPEN_SHAPES:
                assert mouth.sum() > 30
            assert not (mouth & ~inside).any(), (cid, mood, ht, vis)


def test_voice_value():
    v = lipsync.Voice(.6, "round", .5)
    assert v == .6 and v * .5 == pytest.approx(.3) and type(v * .5) is float
    w = pickle.loads(pickle.dumps(v))
    assert isinstance(w, lipsync.Voice) and (float(w), w.vis, w.stress) == (.6, "round", .5)


# ------------------------------------------------------------------ render
@pytest.fixture(scope="module")
def lip_render(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("lip")
    ad = tmp / "a"; ad.mkdir()
    a, _ = lipsync.synth_line([("a", .3), ("-", .25), ("o", .3), ("s", .12), ("i", .3), ("m", .12), ("u", .3)])
    _write(ad / "01_bunty.wav", np.concatenate([np.zeros(4410), a, np.zeros(4410)]))
    b, _ = lipsync.synth_line([("e", .3), ("-", .2), ("a", .35), ("u", .3)], f0=200, scale=1.15)
    _write(ad / "03_pappu.wav", b)
    ep = short_ep(); ep["format"] = 2
    ep["shots"][2] = {"id": "03_pappu", "speaker": "pappu", "dialogue": "Chill yaar", "min_seconds": .8,
                      "type": "close-up", "cast": [{"who": "pappu", "mood": "happy"}]}
    out = tmp / "lip.mp4"
    r = render.render_episode(ep, ad, out, workers=1)
    return ep, r, telemetry.load(out), out


def test_render_drives_the_mouth_from_the_audio(lip_render):
    ep, r, tel, out = lip_render
    blk = tel["lipsync"]
    assert set(blk["shots"]) == {"0", "2"} and blk["lead_frames"] == lipsync.LEAD_FRAMES
    assert r["lipsync"] and Path(r["lipsync"]).exists()
    side = __import__("json").loads(Path(r["lipsync"]).read_text())
    assert set(side["lines"]) == {"01_bunty", "03_pappu"} and side["lines"]["01_bunty"]["summary"]["shapes"] >= 3
    rep = lipsync_gate.check(tel)
    assert rep["pass"], lipsync_gate.format_report(rep)
    assert rep["gaps"]["frames"] >= 4 and rep["gaps"]["open"] == 0
    assert rep["stress"]["n"] >= 1 and rep["stress"]["min_rise"] >= lipsync_gate.BROW_MIN
    shapes = {c["act"]["vis"] for fr in tel["frames"] for c in fr["chars"] if c.get("talk")}
    assert {"closed", "small", "wide", "round"} <= shapes
    # Pappu is happy: his wide mouth is a grin
    drawn = {c["act"]["mouth_shape"] for fr in tel["frames"] if fr["s"] == 2 for c in fr["chars"]
             if c["id"] == "pappu" and c["act"].get("vis") == "wide"}
    assert drawn == {"grin"}
    # listeners and the non-speaking shot carry no lip sync
    assert all(c["act"].get("vis") is None for fr in tel["frames"] for c in fr["chars"] if not c.get("talk"))


def test_legacy_plan_has_plain_floats(tmp_path):
    ad = tmp_path / "a"; ad.mkdir()
    a, _ = lipsync.synth_line([("a", .4)])
    _write(ad / "01_bunty.wav", a); _write(ad / "03_pappu.wav", a)
    R = render.prepare(short_ep())
    A = render.build_audio(R, ad, True, str(tmp_path))
    assert A["lipsync"] is None
    assert not any(isinstance(m, lipsync.Voice) for _, _, _, m, _ in render.frame_plan(R, A))


def test_direction_check_item(lip_render):
    from engine import direction_check as dc
    ep, r, tel, out = lip_render
    by = {c["id"]: c for c in dc.check(ep, video=out)["checks"]}
    assert by["lipsync"]["status"] == "pass", by["lipsync"]
    assert by["lipsync"]["value"]["pause_open"] == 0 and by["lipsync"]["value"]["min_shapes"] >= 3
    # a dry run (no audio) and a format-1 episode are not checked
    assert dc.check_lipsync(dc.dry_telemetry(ep, durs=r["shots"]), {})["status"] == "not-checked"
