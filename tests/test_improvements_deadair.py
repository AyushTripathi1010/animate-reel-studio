"""IMPROVEMENTS.md S2: dead-air trim (engine/deadair.py) and the `rhythm` check.

With `craft_version: 2` the unmarked silence between lines closes to the genre's rhythm.max_gap and the tail after the
last line or hit to rhythm.tail; marked silence (silent shots, a pause beyond the default lead-in, an explicit shot
`tail:`, smash / climax quiets) stays. Without the key every shot length is exactly what it was."""
from __future__ import annotations

import json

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
