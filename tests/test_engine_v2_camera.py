"""Engine v2 G10 (S13 camera moves + S14 transitions): the skill's move timings, one main move per shot, whip pan
smear + whoosh, object wipe coverage, sound lead, smash cut, match cut, fade to black (engine/camera.py,
engine/transitions.py, engine/camera_gate.py)."""
import copy
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from engine import camera, transitions as trn, camera_gate, schema, render, telemetry, direction_check  # noqa: E402

FPS = 30


# ------------------------------------------------------------------ S13 move curves
def _zs(sp, d, fps=FPS):
    return [camera.state(sp, f / fps, d, fps)[0] for f in range(int(round(d * fps)))]


@pytest.mark.parametrize("frames", [3, 4, 5])
def test_punch_in_reaches_its_target_in_its_frames_and_holds(frames):
    sp = camera.parse({"move": "punch-in", "amount": .2, "at": "0.5s", "frames": frames})
    z = _zs(sp, 2.0)
    f0 = 15                                        # 0.5 s
    assert all(v == 1.0 for v in z[:f0 + 1])
    assert z[f0 + frames] == pytest.approx(1.2) and z[f0 + frames - 1] < 1.2
    assert all(v == pytest.approx(1.2) for v in z[f0 + frames:])          # held to the end
    assert all(b >= a for a, b in zip(z, z[1:]))                          # never relaxes (not a punch out)


def test_snap_zoom_out_falls_in_its_frames():
    sp = camera.parse({"move": "snap-zoom-out", "amount": .5, "at": .4, "frames": 5})
    z = _zs(sp, 2.0)
    f0 = 12
    assert z[0] == pytest.approx(1.5) and z[f0] == pytest.approx(1.5)
    assert z[f0 + 5] == pytest.approx(1.0) and z[f0 + 4] > 1.0
    assert camera.reach(sp)[0] == 1.0             # the solver frames only the rest frame


@pytest.mark.parametrize("mv,amount", [("slow-push", None), ("push-in", .1), ("slow-zoom", None)])
def test_slow_push_spreads_over_the_whole_shot(mv, amount):
    sp = camera.parse({"move": mv, "amount": amount} if amount else mv)
    z = _zs(sp, 3.0)
    dz = np.diff(z)
    assert (dz > 0).mean() >= .9
    assert .05 <= z[-1] / z[0] - 1 <= .12


def test_v2_slow_zoom_default_is_in_the_skill_band():
    assert camera.DEFAULTS["slow-zoom"]["amount"] == pytest.approx(.06)
    assert camera.DEFAULTS["slow-push"]["amount"] == pytest.approx(.08)


@pytest.mark.parametrize("mv", ["pan-left", "pan-right", "pan"])
def test_pan_moves_for_its_duration_then_holds(mv):
    sp = camera.parse({"move": mv, "amount": 40, "dur": .6, "at": "1s"})
    dx = [camera.state(sp, f / FPS, 3.0, FPS)[1] for f in range(90)]
    moving = [f for f in range(1, 90) if abs(dx[f] - dx[f - 1]) > 1e-6]
    assert moving[0] == 31 and moving[-1] == 48             # 0.6 s = 18 frames
    assert abs(dx[0] - dx[-1]) == pytest.approx(80)
    left = 1 if camera.parse(mv)["dir"] == "left" else -1
    assert (dx[-1] - dx[0]) * left > 0


def test_shake_stays_inside_its_window_and_decays():
    sp = camera.parse({"move": "static", "shake": {"at": "0.5s", "dur": .3, "amount": 8}})
    st = [camera.state(sp, f / FPS, 2.0, FPS, 0.0, 3) for f in range(60)]
    e = np.array([s[3] ** 2 + s[4] ** 2 for s in st])
    assert e[:15].sum() == 0 and e[25:].sum() == 0 and e[15:25].sum() > 0
    assert e[15:18].mean() > e[21:24].mean()                # impact first, then it dies away
    assert all(s[0] == 1.0 and s[1] == 0.0 for s in st)     # an accent: no zoom or pan


def test_shake_is_deterministic_per_frame():
    sp = camera.parse({"move": "shake", "amount": 10})
    assert camera.state(sp, .1, 2.0, FPS, 0, 2) == camera.state(sp, .1, 2.0, FPS, 0, 2)


def test_main_moves_counts_a_global_punch_plus_a_push_as_two():
    # synthetic telemetry: a legacy global punch that relaxes over 0.18 s, then a push-in
    frames = []
    for f in range(60):
        t = f / FPS
        punch = 1 + .12 * max(0.0, 1 - t / .18)
        z = (1 + .1 * t / 2) * punch
        frames.append({"f": f, "s": 0, "t": t, "cam": {"zoom": z, "mv": [1 + .1 * t / 2, 0, 0, 0, 0]}})
    tel = {"fps": FPS, "shots": [{"id": "a", "index": 0, "start_frame": 0, "frames": 60, "camera": "push-in"}],
           "frames": frames}
    assert camera_gate.main_moves(tel)["a"]["n"] == 2
    for fr in frames:
        fr["cam"]["zoom"] = fr["cam"]["mv"][0]
    assert camera_gate.main_moves(tel)["a"]["n"] == 1


# ------------------------------------------------------------------ schema
def _ep(fmt=2, **shot):
    s = {"id": "01_bunty", "speaker": "bunty", "dialogue": "Haan", "type": "close-up",
         "cast": [{"who": "bunty"}]}
    s.update(shot)
    return {"format": fmt, "id": "g10", "genre": "comedy", "characters": ["bunty", "pappu"],
            "shots": [{"id": "00_open", "type": "close-up", "cast": [{"who": "pappu"}], "min_seconds": 1}, s]}


@pytest.mark.parametrize("key,val", [("camera", "punch-in"), ("camera", "snap-zoom-out"), ("transition", "whip-pan"),
                                     ("transition", "sound-lead"), ("transition", "object-wipe")])
def test_format1_rejects_v2_names(key, val):
    errs, _ = schema.check_episode(_ep(1, **{key: val}))
    assert any("needs format: 2" in e for e in errs), errs


def test_v2_warnings_for_off_skill_values():
    _, w = schema.check_episode(_ep(camera={"move": "punch-in", "frames": 9, "amount": .3}))
    assert any("frames 9" in x for x in w) and any("amount 0.3" in x for x in w)
    _, w = schema.check_episode(_ep(transition={"type": "whip-pan", "frames": 8}))
    assert any("4-6" in x for x in w)
    _, w = schema.check_episode(_ep(transition="glitch"))
    assert any("avoid" in x for x in w)
    _, w = schema.check_episode(_ep(camera="push-in", zoom_punch=True))
    assert any("two main moves" in x for x in w)
    errs, _ = schema.check_episode(_ep(transition={"type": "object-wipe", "object": "elephant"}))
    assert errs


def test_v2_default_is_a_hard_cut_and_no_global_punch():
    ep = schema.normalize_episode(_ep())
    assert [s["transition"] for s in ep["shots"]] == ["cut", "cut"]           # comedy's v1 default is whoosh-cut
    ep1 = schema.normalize_episode(_ep(1))
    assert ep1["shots"][1]["transition"] == "whoosh-cut"
    tel = direction_check.dry_telemetry(_ep())
    assert not direction_check.punch_shots(tel)
    assert all(fr["cam"].get("punch", 1) == 1 for fr in tel["frames"])


def test_camera_whip_pan_is_a_whip_transition_in():
    sp = trn.shot_spec({"camera": {"move": "whip-pan", "dir": "right", "frames": 4}, "transition": "cut"})
    assert sp["type"] == "whip-pan" and sp["dir"] == "right" and sp["frames"] == 4


# ------------------------------------------------------------------ S14 picture effects
def test_whip_frames_straddle_the_cut():
    R = {"v2": True, "shots": [{"id": "a"}, {"id": "b", "transition": {"type": "whip-pan", "frames": 5}}],
         "ep": {}}
    d = 1.0
    out = [f for f in range(30) if trn.frame_fx(R, 0, f / FPS, d, FPS)]
    inn = [f for f in range(30) if trn.frame_fx(R, 1, f / FPS, d, FPS)]
    assert out == [28, 29] and inn == [0, 1, 2]
    us = [trn.frame_fx(R, 0, f / FPS, d, FPS)[0]["u"] for f in out] + \
         [trn.frame_fx(R, 1, f / FPS, d, FPS)[0]["u"] for f in inn]
    assert us == pytest.approx([.1, .3, .5, .7, .9])
    assert trn.midpoint(R["shots"][1]["transition"] | {"frames": 5}, FPS) == 0.0
    assert trn.midpoint({"frames": 4}, FPS) == pytest.approx(-.5 / FPS)


def test_apply_whip_smears_horizontally():
    rng = np.random.default_rng(0)
    g = (rng.random((96, 64)) * 255).astype(np.uint8)
    buf = np.stack([g, g, g, np.full_like(g, 255)], axis=-1).copy()
    before = camera_gate.smear_ratio(buf[..., 0])
    trn.apply_whip(buf, 20, 24)
    assert camera_gate.smear_ratio(buf[..., 0]) < .35 * before


def test_fade_is_black_on_the_last_frame_and_the_first():
    R = {"v2": True, "shots": [{"id": "a"}, {"id": "b", "transition": "fade-black"}], "ep": {"end": "fade-black"}}
    assert trn.fade_alpha(R, 0, 1 - 1 / FPS, 1.0, FPS) == pytest.approx(1.0)
    assert trn.fade_alpha(R, 1, 0.0, 1.0, FPS) == pytest.approx(1.0)
    assert trn.fade_alpha(R, 1, 1 - 1 / FPS, 1.0, FPS) == pytest.approx(1.0)     # the episode's end fade
    assert trn.fade_alpha(R, 0, .3, 1.0, FPS) == 0.0


def test_retime_moves_the_cut_for_a_sound_lead_and_a_smash_quiet():
    R = {"v2": True, "ep": {}, "shots": [
        {"id": "a", "speaker": "bunty"},
        {"id": "b", "speaker": "pappu", "lead_in": .15, "transition": {"type": "sound-lead", "lead": .5}},
        {"id": "c", "transition": {"type": "smash-cut", "quiet": .6}}]}
    # b loses its line's shift (0.65 s) and holds the smash quiet (0.6 s) before c; a holds the lead (0.5 s)
    assert trn.retime(R, [2.0, 2.0, 2.0], FPS) == pytest.approx([2.5, 2.0 - .65 + .6, 2.0], abs=1 / FPS)
    assert trn.audio_shift(R, 1) == pytest.approx(.65)        # the line starts 0.5 s before the cut
    assert trn.sfx_shift(R, 1) == pytest.approx(.5)


# ------------------------------------------------------------------ a short rendered episode: the gate
def _gate_episode():
    return {"format": 2, "id": "g10_test", "genre": "comedy", "resolution": "720x1280", "fps": 30,
            "characters": ["sir", "bunty", "pappu", "mummy"], "end": "fade-black",
            "shots": [
                {"id": "01_sir", "speaker": "sir", "dialogue": "Kisne kiya?", "background": "classroom", "size": "wide",
                 "camera": {"move": "slow-push", "amount": .08}, "min_seconds": 1.4,
                 "cast": [{"who": "sir", "mood": "angry"}, {"who": "bunty"}, {"who": "pappu"}]},
                {"id": "02_pappu", "speaker": "pappu", "dialogue": "Maine nahi!", "background": "classroom",
                 "size": "medium", "transition": {"type": "whip-pan", "frames": 5}, "min_seconds": 1.2,
                 "camera": {"move": "punch-in", "amount": .15, "at": "0.5s", "frames": 4},
                 "cast": [{"who": "pappu", "mood": "scared"}]},
                {"id": "03_mummy", "speaker": "mummy", "dialogue": "Pappu idhar aa!", "background": "home",
                 "size": "medium", "transition": {"type": "sound-lead", "lead": .5}, "min_seconds": 1.2,
                 "cast": [{"who": "mummy", "mood": "angry"}]},
                {"id": "04_pappu", "speaker": "pappu", "dialogue": "Aaya!", "style": "whisper", "background": "home",
                 "size": "close-up", "transition": {"type": "smash-cut", "quiet": .5}, "min_seconds": 1.0,
                 "cast": [{"who": "pappu", "mood": "scared"}]},
                {"id": "05_bunty", "speaker": "bunty", "dialogue": "Hehe.", "background": "classroom",
                 "size": "medium", "transition": {"type": "object-wipe", "frames": 8}, "min_seconds": 1.2,
                 "cast": [{"who": "bunty", "mood": "smug"}]},
            ]}


@pytest.fixture(scope="module")
def g10_render(tmp_path_factory):
    import camera_gate as tool       # tools/camera_gate.py (proof voices)
    tmp = tmp_path_factory.mktemp("g10")
    ep = _gate_episode()
    ad = tmp / "a"; ad.mkdir()
    import soundfile as sf
    from engine import SR
    for s in ep["shots"]:
        sf.write(str(ad / f"{s['id']}.wav"), tool.proof_voice(s["dialogue"], s["speaker"], s["id"],
                                                               s.get("style", "normal")), SR)
    out = tmp / "g10.mp4"
    r = render.render_episode(copy.deepcopy(ep), ad, out, workers=2)
    rep = camera_gate.measure(out, telemetry.load(telemetry.sidecar_path(out)), copy.deepcopy(ep), ad)
    return ep, r, rep


def test_gate_main_moves_and_zoom_timing(g10_render):
    _, _, rep = g10_render
    assert rep["gates"]["main_moves"], rep["main_moves"]
    assert max(v["n"] for v in rep["main_moves"].values()) == 1
    assert rep["gates"]["zoom_timing"], rep["zoom_timing"]
    moves = {x["move"] for x in rep["zoom_timing"]}
    assert {"slow-push", "punch-in"} <= moves
    assert rep["gates"]["pixel_zoom"], rep["pixel_zoom"]


def test_gate_whip_smear_and_whoosh(g10_render):
    _, _, rep = g10_render
    (w,) = rep["whips"]
    assert 4 <= w["n_smear"] <= 6 and abs(w["offset_frames"]) <= 2, w
    assert rep["gates"]["transition_sfx"]


def test_gate_object_wipe_covers_the_cut(g10_render):
    _, _, rep = g10_render
    (w,) = rep["wipes"]
    assert w["cover_out"] >= .95 and w["cover_in"] >= .95, w
    assert len(w["frames"]) == 8


def test_gate_sound_lead_and_smash(g10_render):
    _, r, rep = g10_render
    (sl,) = rep["sound_leads"]
    assert abs(sl["err_frames"]) <= 1, sl
    (sm,) = rep["smash_cuts"]
    assert sm["jump_lu"] >= 12, sm
    assert rep["fades"] and all(x["ok"] for x in rep["fades"])
    assert rep["pass"], rep["gates"]


def test_gate_match_cut_from_dry_telemetry():
    ep = _gate_episode()
    ep["shots"][3]["transition"] = {"type": "match-cut", "from": "mummy", "to": "pappu"}
    tel = direction_check.dry_telemetry(ep)
    (m,) = camera_gate.match_cuts(tel)
    assert m["ok"], m
    pairs = direction_check.neighbour_pairs(tel, direction_check.DEFAULT_DIRECTION)
    assert next(p for p in pairs if p["to"] == "04_pappu")["verdict"] == "pass"
