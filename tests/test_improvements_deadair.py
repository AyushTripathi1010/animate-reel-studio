"""IMPROVEMENTS.md S2: dead-air trim (engine/deadair.py) and the `rhythm` check.

With `craft_version: 2` the unmarked silence between lines closes to the genre's rhythm.max_gap and the tail after the
last line or hit to rhythm.tail; marked silence (silent shots, a pause beyond the default lead-in, an explicit shot
`tail:`, smash / climax quiets) stays. Without the key every shot length is exactly what it was."""
from __future__ import annotations

import json
import math

import pytest

from engine import deadair as D
from engine import direction_check as dc
from engine import presets as P
from engine import render

FPS = 30
COMEDY = P.load_preset("comedy", P.ROOT)       # rhythm max_gap 0.4, tail 0.8; pacing lead_in 0.15, tail 0.25


def spk(i, **kw):
    s = {"id": f"{i:02d}_bunty", "speaker": "bunty", "lead_in": .15, "min_seconds": 2.0}
    s.update(kw)
    return s


def sil(sid, **kw):
    s = {"id": sid, "min_seconds": 1.3, "lead_in": 0.0, "size": "close-up"}
    s.update(kw)
    return s


def R_of(shots, craft=True, preset=COMEDY, **ep):
    e = dict(ep, shots=shots)
    if craft:
        e["craft_version"] = 2
    return {"ep": e, "preset": preset, "shots": shots}


def natural(R, voiced):
    return [render.shot_length(s, R["preset"], v, FPS) for s, v in zip(R["shots"], voiced)]


# ------------------------------------------------------------------ content floor
def test_content_end_reads_absolute_times_only():
    shot = {"action": [{"stand": "arjun", "at": "0.5s", "dur": "0.9s"}],
            "fx": [{"id": "sweat", "at": "1.1s"}],
            "react": [{"t": "80%", "mood": "shocked"}],
            "cast": [{"who": "a", "mood": [{"t": 0, "mood": "sad"}, {"t": "50%", "mood": "happy"}]}],
            "sfx": [{"name": "ding", "at": 0.3, "repeat": 3, "every": 0.5}]}
    assert D.content_end(shot) == pytest.approx(1.4)
    assert D.content_end({"sfx": [{"name": "boing", "at": 1.6}]}) == pytest.approx(1.6)
    assert D.content_end({"react": [{"t": "-0.5s"}], "phases": [{"start": "40%"}]}) == 0.0


# ------------------------------------------------------------------ gate
def test_without_the_key_nothing_changes():
    shots = [spk(1), spk(2), sil("s03"), spk(4)]
    voiced = [.8, 1.0, None, .9]
    R = R_of(shots, craft=False)
    d0 = natural(R, voiced)
    d1, rep = D.trim(R, d0, voiced, FPS)
    assert d1 == d0 and rep is None
    bare = P.deep_merge(P.DEFAULT_PRESET, {})          # a preset without rhythm numbers: also untouched
    d2, rep2 = D.trim(R_of(shots, preset=bare), d0, voiced, FPS)
    assert d2 == d0 and rep2 is None


def test_preview_lengths_old_episode_untouched_and_new_episode_trimmed(tmp_path):
    ep = {"format": 2, "id": "x_dead", "genre": "comedy", "characters": ["bunty", "pappu"],
          "shots": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "Arre", "cast": [{"who": "bunty"}],
                     "min_seconds": 2.5},
                    {"id": "02_pappu", "speaker": "pappu", "dialogue": "Kya hua", "cast": [{"who": "pappu"}],
                     "min_seconds": 2.5}]}
    old = render.preview_lengths(render.prepare(dict(ep)))
    assert old[0] == pytest.approx(2.5)
    new = render.preview_lengths(render.prepare(dict(ep, craft_version=2)))
    assert new[0] < old[0] and new[1] <= old[1]


# ------------------------------------------------------------------ gaps
def test_gap_between_lines_closes_to_max_gap_and_never_cuts_the_voice():
    shots = [spk(1), spk(2)]
    voiced = [.8, 1.0]                     # shot 1: 0.15 + 0.8 = 0.95 voice end, min_seconds pads it to 2.0
    R = R_of(shots)
    d0 = natural(R, voiced)
    d1, rep = D.trim(R, d0, voiced, FPS)
    gap = (d1[0] - .95) + .15
    assert gap <= .4 + 1 / FPS and d1[0] >= .95 + D.POST_MIN - 1e-9
    assert rep["gaps_before"][0] > 1.0 and rep["changes"][0]["why"] == "gap"
    assert abs(d1[0] * FPS - round(d1[0] * FPS)) < 1e-6           # whole frames


def test_marked_silence_is_kept():
    # a silent shot between lines, a long pause_before (beyond the default lead-in) and an explicit tail
    shots = [spk(1, tail=1.2), sil("s02"), spk(3, lead_in=.9), spk(4)]
    voiced = [.8, None, .9, .7]
    R = R_of(shots)
    d0 = natural(R, voiced)
    d1, _rep = D.trim(R, d0, voiced, FPS)
    assert d1[1] == d0[1]                                         # silent shot between lines: never trimmed
    assert d1[0] == d0[0]                                         # explicit tail: the author's hold
    assert d1[2] - (.9 + .9) + .15 <= .4 + 1 / FPS                 # gap 3->4 counts only the default lead-in


def test_content_floor_holds_a_shot_open():
    shots = [spk(1, action=[{"stand": "bunty", "at": "1.2s", "dur": "0.5s"}]), spk(2)]
    voiced = [.6, .6]
    R = R_of(shots)
    d1, _ = D.trim(R, natural(R, voiced), voiced, FPS)
    assert d1[0] >= 1.7 + D.CONTENT_PAD - 1e-9 and d1[0] < 2.0


# ------------------------------------------------------------------ tail
def test_tail_trims_the_hold_first_then_the_reaction_to_its_floor():
    shots = [spk(1), spk(2, min_seconds=3.0), sil("s03", min_seconds=1.5)]
    voiced = [.9, 1.0, None]
    R = R_of(shots)
    d0 = natural(R, voiced)
    d1, rep = D.trim(R, d0, voiced, FPS)
    tail = (d1[1] - 1.15) + d1[2]
    assert tail <= .8 + 1 / FPS
    assert d1[1] == pytest.approx(round((1.15 + D.POST_MIN) * FPS + .4999) / FPS, abs=1 / FPS)   # hold went first
    assert d1[2] >= D.SILENT_MIN - 1e-9
    assert rep["tail_before"] > rep["tail_after"]


def test_tail_counts_from_a_later_hit_and_wide_floor():
    shots = [spk(1), sil("s02", min_seconds=2.0, size="wide", sfx=[{"name": "ding", "at": "0.8s"}])]
    voiced = [1.0, None]
    R = R_of(shots)
    d1, rep = D.trim(R, natural(R, voiced), voiced, FPS)
    assert d1[1] >= 0.8 + D.POST_MIN - 1e-9 and d1[1] >= D.SILENT_MIN_WIDE - 1e-9
    assert d1[1] - 0.8 <= .8 + 1 / FPS


def test_fade_out_end_adds_to_the_tail_allowance():
    shots = [spk(1, min_seconds=3.0)]
    voiced = [1.0]
    a, _ = D.trim(R_of(shots), natural(R_of(shots), voiced), voiced, FPS)
    b, _ = D.trim(R_of(shots, end={"type": "fade-black", "out": .5}), natural(R_of(shots), voiced), voiced, FPS)
    assert b[0] == pytest.approx(a[0] + .5, abs=1 / FPS)


# ------------------------------------------------------------------ measure + check
def test_measure_excludes_marked_silence():
    shots = [spk(1), sil("s02"), spk(3, lead_in=.6)]
    lines = [(.15, 1.0, 0), (3.6, 4.4, 2)]
    spans = [(0, 1.5), (1.5, 3.0), (3.0, 5.0)]
    m = D.measure(lines, spans, shots, COMEDY, quiet=[(2.9, 3.0)], hits=[4.6], total=5.0)
    g = m["gaps"][0]
    # 1.0 -> 1.5 dead (0.5), 1.5 -> 3.0 silent shot, 3.0 -> 3.15 default lead (dead), 3.15 -> 3.6 author pause
    assert g["gap"] == pytest.approx(2.6) and g["dead"] == pytest.approx(.65, abs=1e-3)
    assert m["anchor"] == pytest.approx(4.6) and m["tail"] == pytest.approx(.4)


def _tel(shots, fps=FPS):
    out, f = [], 0
    for s in shots:
        n = int(round(s["_dur"] * fps))
        out.append({"id": s["id"], "speaker": s.get("speaker"), "beat": s.get("beat"), "start_frame": f, "frames": n})
        f += n
    return {"shots": out, "frames": [{}] * f, "fps": fps, "width": 1080, "height": 1920}


def _plan(tmp_path, lines, events, quiet=(), total=5.0):
    mp4 = tmp_path / "x.mp4"
    (tmp_path / "x.sound.json").write_text(json.dumps({"lines": lines, "events": events, "quiet": list(quiet),
                                                       "duration": total}))
    return mp4


def test_rhythm_check_fails_dead_air_only_with_the_key(tmp_path):
    shots = [dict(spk(1), _dur=2.0, beat="setup"), dict(spk(2), _dur=2.5, beat="punchline")]
    tel = _tel(shots)
    mp4 = _plan(tmp_path, [{"shot": 0, "t0": .15, "t1": .9}, {"shot": 1, "t0": 2.15, "t1": 3.2}],
                [{"kind": "ambience", "at": 3.4}])
    ds = dc.direction_settings(COMEDY)
    on = dc.check_rhythm(tel, {"craft_version": 2, "shots": shots}, ds, COMEDY, mp4)
    assert on["status"] == "fail" and on["value"]["max_dead_s"] == pytest.approx(1.25, abs=1e-3)
    assert any("dead air" in x for x in on["items"]) and any("tail" in x for x in on["items"])
    off = dc.check_rhythm(tel, {"shots": shots}, ds, COMEDY, mp4)
    assert off["status"] == "info" and off["items"] == []


def test_ending_measures_the_last_line_or_hit_with_the_key(tmp_path):
    shots = [dict(spk(1), _dur=2.0, beat="setup"), dict(sil("s02"), _dur=2.0, beat="punchline")]
    tel = _tel(shots)
    # a transition whoosh / footstep late in the reel used to hide the tail; with the key only lines and hits count
    mp4 = _plan(tmp_path, [{"shot": 0, "t0": .15, "t1": 1.6}],
                [{"kind": "footstep", "at": 3.8}, {"kind": "transition", "at": 3.5}], total=4.0)
    ds = dc.direction_settings(COMEDY)
    old = dc.check_ending(tel, {"shots": shots}, ds, mp4)
    new = dc.check_ending(tel, {"craft_version": 2, "shots": shots}, ds, mp4)
    assert old["value"]["tail_s"] == pytest.approx(.2) and old["status"] == "pass"
    assert new["value"]["tail_s"] == pytest.approx(2.4) and new["status"] == "fail"
    mp4b = _plan(tmp_path, [{"shot": 0, "t0": .15, "t1": 1.6}], [{"kind": "sfx", "at": 3.5}], total=4.0)
    assert dc.check_ending(tel, {"craft_version": 2, "shots": shots}, ds, mp4b)["status"] == "pass"


def test_rhythm_sits_in_the_ending_checklist_line():
    line = next(c for c in dc.CHECKLIST if c[0] == "ending")
    assert line[3] == ["ending", "rhythm"]


def test_measure_counts_a_playing_action_as_scripted_not_dead():
    shots = [spk(1, action=[{"give": {"from": "a", "to": "b"}, "at": "0.3s", "dur": "1.4s"}]), spk(2)]
    lines = [(.15, .6, 0), (2.0, 3.0, 1)]
    m = D.measure(lines, [(0, 1.85), (1.85, 3.2)], shots, COMEDY)
    assert m["gaps"][0]["gap"] == pytest.approx(1.4) and m["gaps"][0]["dead"] == pytest.approx(.2, abs=1e-3)


# ------------------------------------------------------------------ lengths the engine fills in (verify fix)
def _hs_end(shot, d):
    from engine import contact
    return max(a["at"] + a["dur"] for a in contact.actions(shot, d))


def test_a_handshake_without_dur_is_never_cut():
    # a handshake has no `dur`: it lasts offer + hesitate + antic + reach + bounces + hold + release (2.44 s here)
    hs = {"handshake": ["pappu", "bunty"], "at": "1.6s", "hesitate": "0.5s", "bounces": 3, "hold": "0.4s"}
    shots = [spk(5, min_seconds=4.5, action=[hs]), spk(6)]
    voiced = [1.2, .8]
    R = R_of(shots)
    d0 = natural(R, voiced)
    assert D.content_end(shots[0]) == pytest.approx(1.6)            # what the old floor saw
    assert _hs_end(shots[0], d0[0]) == pytest.approx(4.04)
    d1, rep = D.trim(R, d0, voiced, FPS)
    assert d1[0] < d0[0]                                            # still trimmed, but only down to the clasp's end
    assert _hs_end(shots[0], d1[0]) + D.CONTENT_PAD <= d1[0] + 1e-9
    assert d1[0] == pytest.approx(125 / FPS)                        # ceil((4.04 + 0.1) * 30) frames
    assert D.timed_floor(shots[0], d0[0], FPS) == pytest.approx(125 / FPS)


@pytest.mark.parametrize("act,end", [({"give": {"from": "a", "to": "b"}, "at": "0.4s"}, 1.6),      # GIVE_DUR 1.2
                                     ({"hug": ["a", "b"], "at": "0.3s"}, 2.5),                     # HUG_DUR 2.2
                                     ({"sit": "a", "at": "0.5s"}, 1.35),                          # SIT_DUR 0.85
                                     ({"stand": "a", "at": "1.0s"}, 1.85)])
def test_default_action_lengths_hold_the_shot(act, end):
    shots = [spk(1, min_seconds=3.5, action=[act]), spk(2)]
    voiced = [.5, .8]
    R = R_of(shots)
    d0 = natural(R, voiced)
    d1, _ = D.trim(R, d0, voiced, FPS)
    assert D.model_ends(shots[0], d0[0], FPS)[("action", 0)] == pytest.approx(end)
    assert d1[0] >= end + D.CONTENT_PAD - 1e-9 and d1[0] < d0[0]


def test_a_relative_action_time_is_solved_at_the_trimmed_length():
    # `at: "50%"` moves with the cut: the shot keeps a length where the give (1.2 s) still ends inside it
    shots = [spk(1, min_seconds=4.0, action=[{"give": {"from": "a", "to": "b"}, "at": "50%"}]), spk(2)]
    voiced = [.5, .8]
    R = R_of(shots)
    d1, _ = D.trim(R, natural(R, voiced), voiced, FPS)
    assert d1[0] / 2 + 1.2 + D.CONTENT_PAD <= d1[0] + 1e-9
    assert d1[0] <= (1.2 + D.CONTENT_PAD) * 2 + 1 / FPS + 1e-9


def test_an_action_carried_over_the_cut_is_cut_no_more_than_before():
    # the handshake already overruns its natural shot (it carries over the cut): the trim leaves that shot alone
    hs = {"handshake": ["a", "b"], "at": "1.0s"}
    shots = [spk(1, min_seconds=2.6, action=[hs]), spk(2)]
    voiced = [.4, .8]
    R = R_of(shots)
    d0 = natural(R, voiced)
    assert _hs_end(shots[0], d0[0]) > d0[0]
    assert D.trim(R, d0, voiced, FPS)[0][0] == d0[0]


@pytest.mark.parametrize("extra,end", [({"camera": {"move": "static", "shake": {"at": "1.5s"}}}, 1.8),
                                       ({"camera": {"move": "punch-in", "at": "1.2s"}}, 1.2 + 4 / FPS),
                                       ({"fx": [{"id": "hearts", "at": "1.0s"}]}, 2.6),
                                       ({"fx": [{"id": "pow", "at": "1.5s"}]}, 2.0),
                                       ({"fx": [{"id": "rain"}]}, None)])        # ambient: the whole shot, no hold
def test_default_camera_and_accent_lengths(extra, end):
    shot = spk(1, min_seconds=3.5, **extra)
    ends = D.model_ends(shot, 3.5, FPS)
    if end is None:
        assert ends == {}
    else:
        assert max(ends.values()) == pytest.approx(end)
        assert D.timed_floor(shot, 3.5, FPS) == pytest.approx(math.ceil((end + D.CONTENT_PAD) * FPS - 1e-6) / FPS)


def test_measure_marks_a_default_length_give_as_scripted():
    shots = [spk(1, action=[{"give": {"from": "a", "to": "b"}, "at": "0.3s"}]), spk(2)]     # 1.2 s by default
    lines = [(.15, .6, 0), (2.0, 3.0, 1)]
    m = D.measure(lines, [(0, 1.85), (1.85, 3.2)], shots, COMEDY)
    assert m["gaps"][0]["dead"] == pytest.approx(.4, abs=1e-3)       # 1.5 .. 1.6 + pad, then 1.6 .. 2.0 is dead


def test_absolute_end_counts():
    assert D.content_end({"cast": [{"who": "a", "walk": {"from": "off-left", "start": "0.2s", "end": "2.4s"}}]}) \
        == pytest.approx(2.4)
    assert D.content_end({"cast": [{"who": "a", "walk": {"from": "off-left", "end": "80%"}}]}) == 0.0


def test_a_walk_to_a_mark_keeps_its_pace_and_arrival():
    from engine import ROOT, sound, walk
    import yaml
    ep = yaml.safe_load((ROOT / "samples" / "v2_walk.yaml").read_text())
    old = render.preview_lengths(render.prepare(dict(ep)))
    R = render.prepare(dict(ep, craft_version=2))
    new = render.preview_lengths(R)
    for si in (0, 4):                      # walk-ins to a mark without `end` (they would speed up in a short shot)
        (P, args), = sound.walk_plans(R, si, old[si]).values()
        Q = walk.plan(*args[:4], new[si], *args[4:])
        assert (Q["N"], round(Q["te"], 6), round(Q["T"], 6)) == (P["N"], round(P["te"], 6), round(P["T"], 6))
        assert new[si] >= P["te"] + walk.ARRIVE_BEFORE_END - 1e-6
    assert new[0] < old[0]                 # trimmed, but only to where the walk is unchanged
    # the rhythm measure counts the walk's own time as scripted, not dead air
    d4 = new[4]
    w4 = sound.walk_plans(R, 4, d4)
    lines = [(.15, .6, 0), (d4 + .15, d4 + 1.0, 1)]
    spans = [(0.0, d4), (d4, d4 + 1.2)]
    shots = [R["shots"][4], R["shots"][5]]
    bare = D.measure(lines, spans, shots, COMEDY, fps=FPS)["gaps"][0]["dead"]
    held = D.measure(lines, spans, shots, COMEDY, fps=FPS, walks={0: w4})["gaps"][0]["dead"]
    assert held == pytest.approx(max(0.0, d4 - D.timed_floor(shots[0], d4, FPS, w4)) + .15, abs=2e-3)
    assert held < bare


def test_dry_run_voice_windows_use_the_preset_pacing():
    tel = {"shots": [{"speaker": "a", "start_frame": 0, "frames": 60}], "frames": [{}] * 60, "fps": 30}
    pre = {"pacing": {"lead_in": .3, "tail": .5}}
    ep = {"shots": [{"id": "01_a", "speaker": "a"}]}
    w = dc.voice_windows(tel, ep, None, pre)
    span = dc._shot_span(tel, 0)
    assert w == [(pytest.approx(span[0] + .3), pytest.approx(span[1] - .5), 0)]
    assert dc.voice_windows(tel, {"shots": [{"id": "01_a", "speaker": "a", "lead_in": .1}]}, None, pre)[0][0] == \
        pytest.approx(span[0] + .1)


# ------------------------------------------------------------------ acted mood changes (verify round 3)
def _ceil(t):
    return math.ceil(t * FPS - 1e-6) / FPS


def test_take_lengths_come_from_the_acting_profiles():
    from engine import acting
    assert D.take_len("shocked") == pytest.approx(16 / 30)          # freeze 4 + jolt 3 + overshoot 3 + settle 6
    assert D.take_len("sad") == pytest.approx(24 / 30)
    assert D.take_len("cry") == pytest.approx(24 / 30)
    assert D.take_len("serene") == pytest.approx(acting.curve_len(acting.PROFILES["default"]))   # unknown: default
    assert D.take_len("suspicious") == pytest.approx(acting.BODY["suspicious"]["ramp"])        # slow lean-in
    assert D.take_len(["not", "a", "mood"]) is None


def test_a_react_after_the_punchline_plays_its_whole_take():
    # the verifier's repro: the punchline shot's react at 3.4 s used to be cut 0.1 s after its key (floor 3.5)
    react = {"who": ["bunty"], "mood": "shocked", "at": "3.4s"}
    cast = [{"who": "pappu"}, {"who": "bunty", "mood": "confused"}]
    shots = [spk(5, speaker="pappu", min_seconds=4.5, beat="punchline", cast=cast, react=react), spk(6)]
    voiced = [1.2, .8]
    R = R_of(shots)
    d0 = natural(R, voiced)
    assert D.model_ends(shots[0], d0[0], FPS) == {("mood", 1, 1): pytest.approx(3.4 + 16 / 30)}
    d1, _ = D.trim(R, d0, voiced, FPS)
    assert d1[0] < d0[0]
    assert d1[0] == pytest.approx(_ceil(3.4 + 16 / 30 + D.CONTENT_PAD))     # 121 frames, not 105
    # the same for a cast mood keyframe at that time
    key = [{"who": "pappu"}, {"who": "bunty", "mood": [{"t": 0, "mood": "confused"}, {"t": "3.4s", "mood": "shocked"}]}]
    shots2 = [dict(shots[0], cast=key), spk(6)]
    shots2[0].pop("react")
    assert D.timed_floor(shots2[0], d0[0], FPS) == pytest.approx(d1[0])


def test_a_react_with_no_time_moves_with_the_cut():
    # `at` defaults to half the shot: the trimmed shot keeps a length where the take settles inside it
    shot = spk(1, min_seconds=4.0, cast=[{"who": "bunty"}, {"who": "a"}], react={"who": ["a"], "mood": "happy"})
    shots = [shot, spk(2)]
    voiced = [.5, .8]
    R = R_of(shots)
    d1, _ = D.trim(R, natural(R, voiced), voiced, FPS)
    take = D.take_len("happy")
    assert d1[0] / 2 + take + D.CONTENT_PAD <= d1[0] + 1e-9
    assert d1[0] <= (take + D.CONTENT_PAD) * 2 + 2 / FPS


def test_a_three_member_wave_holds_until_the_last_one_settles():
    from engine import acting
    cast = [{"who": "a"}, {"who": "b"}, {"who": "c"}]
    shot = sil("s07", min_seconds=3.0, cast=cast, react={"who": "all", "mood": "sad", "at": "1.2s", "gap": 4})
    ends = D.model_ends(shot, 3.0, FPS)
    onsets = sorted(k[0] for ks in acting.schedule(shot, 3.0, FPS).values() for k in ks[1:])
    assert onsets == pytest.approx([1.2, 1.2 + 4 / FPS, 1.2 + 8 / FPS])       # the wave's stagger counts
    last = 1.2 + 8 / FPS + 24 / 30
    assert max(ends.values()) == pytest.approx(last)
    assert D.timed_floor(shot, 3.0, FPS) == pytest.approx(_ceil(last + D.CONTENT_PAD))
    # a trailing reaction shot is trimmed for the tail only down to the last member's settle
    shots = [spk(1), shot]
    voiced = [.6, None]
    R = R_of(shots)
    d0 = natural(R, voiced)
    assert d0[1] == pytest.approx(3.0)
    d1, rep = D.trim(R, d0, voiced, FPS)
    assert any(c["shot"] == 1 for c in rep["changes"])
    assert d1[1] == pytest.approx(_ceil(last + D.CONTENT_PAD))


def test_measure_counts_a_playing_take_as_scripted():
    react = {"who": ["a"], "mood": "shocked", "at": "1.0s"}
    shots = [spk(1, cast=[{"who": "bunty"}, {"who": "a"}], react=react), spk(2)]
    lines = [(.15, .6, 0), (2.0, 3.0, 1)]
    m = D.measure(lines, [(0, 1.85), (1.85, 3.2)], shots, COMEDY, fps=FPS)
    # scripted until the take settles (1.0 + 16/30) plus the pad, rounded to frames; then dead up to the next line
    held = _ceil(1.0 + 16 / 30 + D.CONTENT_PAD)
    assert m["gaps"][0]["dead"] == pytest.approx(2.0 - held, abs=2e-3)
