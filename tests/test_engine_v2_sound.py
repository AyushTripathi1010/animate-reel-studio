"""Engine v2 G11 (S16) sound: stems, ducking, ambience per location, action sounds, beat grid, silence before the
climax, -14 LUFS / -1.5 dBTP. Gate: voice >= others + 6 LU; footsteps within +-1 frame of the drawn plants; a quiet
window before the climax; -14 +-1 LUFS."""
import copy
import math
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from engine import SR, audio, render, schema, sound, sound_gate, direction_check  # noqa: E402

FPS = 30


# ------------------------------------------------------------------ settings and names
def test_settings_merge_preset_then_episode():
    R = {"preset": {"direction": {"sound": {"duck_db": 8, "snap": "cuts", "ambience_lu": 18}}},
         "ep": {"sound": {"duck_db": 9, "events": False, "bogus": 1}}}
    S = sound.settings(R)
    assert S["duck_db"] == 9 and S["ambience_lu"] == 18 and S["snap"] == ["cuts"] and S["events"] is False
    assert "bogus" not in S
    assert sound.settings({"ep": {"sound": {"snap": True}}})["snap"] == ["cuts", "sfx"]
    assert sound.settings({"ep": {"sound": {"snap": "off", "duck_db": 99}}}) == dict(
        sound.settings({}), duck_db=24.0)          # clamped, snap off


def test_every_location_resolves_to_an_ambience():
    for p in sorted((ROOT / "locations").glob("*.yaml")):
        lid = p.stem
        a = sound.location_ambience(lid)
        assert a in sound.AMBIENCE, (lid, a)
    assert sound.location_ambience("classroom") == "classroom"
    assert sound.location_ambience("metro_coach") == "metro"
    assert sound.location_ambience("burst") is None and sound.location_ambience("plain") is None


@pytest.mark.parametrize("name,want", [("classroom-murmur", "classroom"), ("Street Traffic", "street"),
                                       ("horror_drone", "drone"), ("temple-bells", "temple"), ("none", None),
                                       ("rain", "rain"), ("xyzzy", None)])
def test_resolve_ambience(name, want):
    assert sound.resolve_ambience(name) == want


def test_pack_catalog_ambience_is_the_engine_list():
    from app.api import pack_vocab
    assert list(pack_vocab.AMBIENCE) == list(sound.AMBIENCE)
    assert not [p for p in pack_vocab.PLANNED if p[0] == "ambience"]


def test_shot_ambience_override_and_none():
    R = {}
    assert sound.shot_ambience(R, {"background": "street"}) == "street"
    assert sound.shot_ambience(R, {"background": "street", "sound": {"ambience": "rain"}}) == "rain"
    assert sound.shot_ambience(R, {"background": "street", "sound": {"ambience": "none"}}) is None


# ------------------------------------------------------------------ generated sounds
@pytest.mark.parametrize("aid", sound.AMBIENCE)
def test_every_ambience_is_generated_finite_and_deterministic(aid):
    n = 3 * SR
    a, b = sound.ambience(aid, n, "t"), sound.ambience(aid, n, "t")
    assert a.shape == (n,) and np.isfinite(a).all() and np.array_equal(a, b)
    L = sound.integrated(a)
    assert math.isfinite(L)
    assert not np.array_equal(a, sound.ambience(aid, n, "other"))        # seeded per episode


@pytest.mark.parametrize("surface", sound.SURFACES)
def test_footstep_has_a_sharp_onset_on_sample_zero(surface):
    clip = sound.footstep(np.random.default_rng(1), surface)
    assert np.isfinite(clip).all() and .05 < np.abs(clip).max() <= .4
    pad = np.concatenate([np.zeros(SR // 10, np.float32), clip, np.zeros(SR // 10, np.float32)])
    ons = sound_gate.onsets(pad)
    assert ons and abs(ons[0] - .1) <= .002


def test_action_sounds_have_onsets_at_zero():
    rng = np.random.default_rng(2)
    for clip in (sound.door_sound("open", rng, .6), sound.door_sound("shut", rng), sound.phone_buzz(rng, 1.0),
                 sound.hit_sound(rng), sound.thunder(rng)):
        pad = np.concatenate([np.zeros(SR // 10, np.float32), clip])
        ons = sound_gate.onsets(pad)
        assert ons and abs(ons[0] - .1) <= .003


def test_loudness_meter_matches_ffmpeg_ebur128():
    rng = np.random.default_rng(3)
    a = (np.sin(2 * np.pi * 440 * np.arange(4 * SR) / SR) * .2 + rng.standard_normal(4 * SR) * .03).astype(np.float32)
    a[SR:SR + SR // 2] *= .05
    mine = sound.integrated(a * audio.WAV_SCALE)
    ref = audio.measure_loudness(a)["i"]
    assert abs(mine - ref) <= .3


# ------------------------------------------------------------------ beat grid
def _clicks(bpm, secs=12.0, sr=SR):
    y = np.zeros(int(secs * sr), np.float32)
    k = int(.03 * sr)
    c = (np.sin(2 * np.pi * 900 * np.arange(k) / sr) * np.exp(-np.arange(k) / (.006 * sr))).astype(np.float32)
    t = .25
    while t < secs - .1:
        i = int(t * sr)
        y[i:i + k] += c
        t += 60 / bpm
    return y


@pytest.mark.parametrize("bpm", [100, 128, 150])
def test_detect_beats_finds_the_grid(bpm):
    tempo, beats, method = sound.detect_beats(_clicks(bpm))
    assert abs(tempo / bpm - 1) <= .02, (tempo, method)
    grid = [.25 + k * 60 / bpm for k in range(2, int(10 * bpm / 60))]
    on = sum(1 for g in grid if sound.nearest_beat(g, beats, 1 / FPS) is not None)
    assert on / len(grid) >= .9


def test_half_and_double_tempo_are_folded_into_range():
    t, b = sound._fix_tempo(60.0, [0, 1, 2, 3])
    assert t == 120 and b == [0, .5, 1, 1.5, 2, 2.5, 3]
    t, b = sound._fix_tempo(240.0, [k * .25 for k in range(9)])
    assert t == 120 and b == [0, .5, 1, 1.5, 2]


def test_numpy_beat_fallback():
    tempo, beats = sound._numpy_beats(_clicks(120), SR)
    assert abs(tempo / 120 - 1) <= .03 and len(beats) >= 15


def test_synth_bed_grid_and_cut_snap():
    R = {"preset": {"music": {"instrument": "pluck", "step": .5}},
         "ep": {"sound": {"snap": ["cuts"]}},
         "shots": [{"id": "a"}, {"id": "02_x", "speaker": "x"}, {"id": "c"}, {"id": "d", "sound": {"snap": False}}]}
    g = sound.beat_grid(R, 10)
    assert g["source"] == "synth" and g["tempo"] == 120 and g["beats"][:3] == [0, .5, 1.0]
    S = sound.settings(R)
    durs = [1.4, 2.3, 1.15, 1.0]
    out, moved = sound.snap_cuts(R, durs, FPS, g, S, natural=list(durs))
    starts = np.cumsum([0] + out[:-1])
    assert abs(starts[1] - 1.5) < 1e-9          # silent shot before: lengthened onto the beat
    assert abs(starts[2] - 4.0) < 1e-9          # speaking shot before: lengthened (3.8 -> 4.0)
    assert abs(starts[3] - 5.15) < 1e-9         # shot d opted out (snap: false)
    assert all(abs(o * FPS - round(o * FPS)) < 1e-6 for o in out[:2])     # moved by whole frames
    assert len(moved) == 2
    # a speaking shot is never shortened to reach a beat (its line must finish)
    out2, moved2 = sound.snap_cuts(R, [1.5, 2.1, 1.0, 1.0], FPS, g, S, natural=[1.5, 2.1, 1.0, 1.0])
    assert out2[1] == 2.1 and not [m for m in moved2 if m["shot"] == 2]


# ------------------------------------------------------------------ ducking, priority, climax
def test_duck_gain_is_down_under_the_voice_and_back_up_after():
    n = 4 * SR
    v = np.zeros(n, np.float32)
    v[SR:2 * SR] = .5 * np.sin(2 * np.pi * 200 * np.arange(SR) / SR)
    S = sound.settings({})
    g = sound.duck_gain(v, n, S)
    db = 20 * np.log10(g)
    assert abs(db[int(1.5 * SR)] + S["duck_db"]) < .2
    assert db[SR] <= -S["duck_db"] + .5                 # fully down on the first voiced sample (look-ahead)
    assert db[int(3.5 * SR)] > -.3 and db[int(.5 * SR)] > -.1


def test_priority_pass_puts_the_voice_6lu_over_everything():
    n = 3 * SR
    rng = np.random.default_rng(4)
    st = {k: np.zeros(n, np.float32) for k in sound.STEMS}
    st["voice"][SR // 2:2 * SR] = (.3 * np.sin(2 * np.pi * 180 * np.arange(int(1.5 * SR)) / SR)).astype(np.float32)
    st["music"][:] = (rng.standard_normal(n) * .2).astype(np.float32)
    st["foley"][SR:SR + 4000] = .6
    S = sound.settings({})
    cuts = sound.enforce_priority(st, [{"id": "01_x", "t0": .5, "t1": 2.0}], S)
    assert cuts and cuts[0]["cut_db"] > 0
    o = sum(st[k] for k in sound.STEMS if k != "voice")
    Lv, Lo = sound.voiced_compare(st["voice"][SR // 2:2 * SR], o[SR // 2:2 * SR])
    assert Lv - Lo >= S["voice_lu"] + S["voice_margin"] - .2
    assert np.abs(st["music"][int(2.6 * SR):]).max() > .3          # untouched outside the window


def test_climax_retime_and_window():
    R = {"ep": {"sound": {"climax": "03_b"}},
         "shots": [{"id": "01_a"}, {"id": "s02"}, {"id": "03_b", "speaker": "b"}, {"id": "s04", "sound": {"climax":
                                                                                                    {"quiet": .5}}}]}
    S = sound.settings(R)
    assert [c[:2] for c in sound.climaxes(R, S)] == [(2, .7), (3, .5)]
    durs = sound.retime(R, [1.0, 1.0, 2.0, 1.0], FPS, S)
    assert durs == [1.0, 1.7, 2.5, 1.0]
    starts = list(np.cumsum([0] + durs[:-1]))
    w = sound.climax_windows(R, starts, S)
    assert [(round(x["t0"], 4), round(x["t1"], 4)) for x in w] == [(2.0, 2.7), (4.7, 5.2)]


# ------------------------------------------------------------------ schema
def _ep(**kw):
    e = {"format": 2, "id": "snd", "genre": "comedy", "characters": ["bunty"],
         "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "Haan", "background": "street",
                    "cast": [{"who": "bunty"}]},
                   {"id": "02_bunty", "speaker": "bunty", "dialogue": "Na", "background": "street",
                    "cast": [{"who": "bunty"}]}]}
    e.update(kw)
    return e


def test_schema_accepts_sound_keys():
    e = _ep(sound={"snap": ["cuts", "sfx"], "climax": "02_bunty", "duck_db": 9})
    e["shots"][0]["sound"] = {"ambience": "classroom-murmur", "events": False}
    e["shots"][1]["sound"] = {"climax": {"quiet": .6, "hit": "boom"}, "snap": "beat"}
    e["shots"][1]["sfx"] = [{"name": "boing", "at": .3, "snap": "beat"}]
    errs, warns = schema.check_episode(e)
    assert not errs, errs
    assert not [w for w in warns if "sound" in w], warns


@pytest.mark.parametrize("mut,frag", [
    (lambda e: e.update(sound={"snap": "sometimes"}), "snap"),
    (lambda e: e.update(sound={"climax": "99_nope"}), "not a shot id"),
    (lambda e: e["shots"][0].update(sound={"climax": "yes"}), "climax"),
    (lambda e: e["shots"][0].update(sound={"climax": {"quiet": 5}}), "0.2-2"),
    (lambda e: e["shots"][0].update(sound={"snap": "bar"}), "snap"),
    (lambda e: e["shots"][0].update(sfx=[{"name": "boing", "snap": 2}]), "snap"),
])
def test_schema_rejects_bad_sound(mut, frag):
    e = _ep()
    mut(e)
    errs, _ = schema.check_episode(e)
    assert any(frag in x for x in errs), errs


def test_schema_warns_unknown_ambience_and_format1():
    e = _ep()
    e["shots"][0]["sound"] = {"ambience": "spaceship"}
    _, warns = schema.check_episode(e)
    assert any("ambience 'spaceship'" in w for w in warns)
    e = _ep(format=1, sound={"snap": "cuts"})
    _, warns = schema.check_episode(e)
    assert any("sound needs format: 2" in w for w in warns)


# ------------------------------------------------------------------ a short rendered episode: the gate
def _gate_episode():
    return {"format": 2, "id": "g11_test", "genre": "comedy", "resolution": "720x1280", "fps": 30,
            "characters": ["bunty", "pappu", "sir"], "sound": {"snap": ["sfx"]},
            "shots": [
                {"id": "01_bunty", "speaker": "bunty", "dialogue": "Main aa gaya, sab log suno!",
                 "background": "street", "size": "full", "min_seconds": 2.6,
                 "cast": [{"who": "bunty", "mood": "happy", "walk": {"from": "off-left", "start": "0.1s"}}]},
                {"id": "s02", "background": "classroom", "size": "wide", "min_seconds": 1.2,
                 "camera": {"move": "static", "shake": {"at": "0.4s", "dur": .3, "amount": 8}},
                 "sfx": [{"name": "boing", "at": .8, "snap": "beat"}],
                 "cast": [{"who": "sir", "mood": "angry"}, {"who": "pappu", "mood": "scared"}]},
                {"id": "03_pappu", "speaker": "pappu", "dialogue": "Kya hua?!", "style": "loud",
                 "background": "home", "size": "close-up", "min_seconds": 1.2,
                 "sound": {"climax": {"quiet": .6}}, "cast": [{"who": "pappu", "mood": "shocked"}]},
            ]}


@pytest.fixture(scope="module")
def g11_render(tmp_path_factory):
    import camera_gate as tool       # tools/camera_gate.py (proof voices)
    import soundfile as sf
    tmp = tmp_path_factory.mktemp("g11")
    ep = _gate_episode()
    ad = tmp / "a"
    ad.mkdir()
    for s in ep["shots"]:
        if s.get("speaker"):
            sf.write(str(ad / f"{s['id']}.wav"), tool.proof_voice(s["dialogue"], s["speaker"], s["id"],
                                                                   s.get("style", "normal")), SR)
    out = tmp / "g11.mp4"
    r = render.render_episode(copy.deepcopy(ep), ad, out, workers=2)
    return ep, r, out, sound_gate.measure(out)


def test_render_writes_stems_and_sound_plan(g11_render):
    _, r, out, rep = g11_render
    sp, sd = sound.sound_path(out)
    assert r["sound"] == str(sp) and sp.exists()
    assert sorted(p.stem for p in sd.glob("*.wav")) == sorted(sound.STEMS)
    assert rep["stems_sum"]["ok"] and rep["stems_sum"]["corr"] >= .99
    plan = sound.load_plan(out)
    assert {a["id"] for a in plan["ambience"]} == {"street", "classroom", "home"}


def test_gate_voice_is_6lu_over_everything(g11_render):
    rep = g11_render[3]["voice_priority"]
    assert rep["ok"] and rep["min_diff_lu"] >= 6.0 and len(rep["lines"]) == 2


def test_gate_footsteps_on_the_drawn_plants(g11_render):
    fs = g11_render[3]["footsteps"]
    assert fs["plants"] >= 3 and fs["ok"] and fs["max_offset_frames"] <= 1.0 and not fs["stray"]


def test_gate_quiet_before_the_climax(g11_render):
    cl = g11_render[3]["climax"]
    assert cl["ok"] and len(cl["climaxes"]) == 1
    c = cl["climaxes"][0]
    assert c["window_lufs"] <= -40 and c["jump_lu"] >= 12 and abs(c["length_s"] - .6) < 1e-6


def test_gate_loudness(g11_render):
    ld = g11_render[3]["loudness"]
    assert ld["ok"] and abs(ld["lufs"] + 14) <= 1 and ld["true_peak_dbtp"] <= -1.45


def test_gate_hit_on_the_shake_and_sfx_on_the_beat(g11_render):
    rep = g11_render[3]
    hits = [e for e in rep["impacts"]["events"] if e["type"] == "hit"]
    assert len(hits) == 1 and hits[0]["ok"]
    assert rep["beats"]["sfx"] and all(x["ok"] for x in rep["beats"]["sfx"])
    assert rep["ambience_floor"]["ok"]


def test_direction_check_reports_the_sound_items(g11_render):
    ep, _, out, _ = g11_render
    rep = direction_check.check(copy.deepcopy(ep), video=out)
    by = {c["id"]: c for c in rep["checks"]}
    for k in ("voice_loudest", "action_sounds", "climax_silence", "ambience"):
        assert by[k]["status"] == "pass", (k, by[k])


def test_format1_audio_path_is_untouched(tmp_path):
    """Format 1 keeps the earlier mix exactly: no stems, no ambience, no sound plan."""
    ep = _ep(format=1)
    for s in ep["shots"]:
        s.pop("cast", None)
    import camera_gate as tool
    import soundfile as sf
    ad = tmp_path / "a"
    ad.mkdir()
    for s in ep["shots"]:
        sf.write(str(ad / f"{s['id']}.wav"), tool.proof_voice(s["dialogue"], "bunty", s["id"]), SR)
    R = render.prepare(copy.deepcopy(ep))
    A = render.build_audio(R, ad, True, str(tmp_path))
    assert "stems" not in A and "sound" not in A
