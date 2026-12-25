"""IMPROVEMENTS.md B1: the cut planner (engine/cutplan.py). With craft_version 2, after the audio is timed, a shot
longer than the genre's rhythm.max_shot is cut at word boundaries of its line into its own set-up and an alternate
one (the listener, a punch-in one size tighter, or a scroll's page / reader); the pieces share the original shot's
clock. The `rhythm` check measures the average and the longest shot as cut. Without the key nothing changes."""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import cutplan as C, direction_check as dc, render  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "v2" / "comedy_test_scene.yaml"
FPS = 30


def _ep(craft=True):
    e = yaml.safe_load(SAMPLE.read_text(encoding="utf-8"))
    if craft:
        e["craft_version"] = 2
    return e


def _lip(dur, pauses=(), closed=()):
    """A fake lip-sync analysis of a line `dur` s long: voiced everywhere except the pauses and closed runs."""
    n = int(round(dur * FPS))
    op = [.5] * n
    for a, b in list(pauses) + list(closed):
        for f in range(int(a * FPS), int(b * FPS)):
            op[f] = 0.0
    return {"fps": FPS, "dur": dur, "frames": n, "open": op, "pauses": [list(p) for p in pauses],
            "vis": "W" * n}


def _audio(R, long_i=3, long_d=3.8):
    """A fake build_audio result: every shot 2 s, shot long_i long_d s with a pause in its line."""
    durs, clips, lip = [], [], {}
    for i, s in enumerate(R["shots"]):
        d = long_d if i == long_i else 2.0
        durs.append(d)
        clips.append(np.zeros(10, np.float32))
        if s.get("speaker"):
            lip[i] = _lip(d - .5, pauses=[(2.0, 2.25)] if i == long_i else [])
    starts = list(np.cumsum([0.0] + durs[:-1]))
    return {"durs": durs, "clips": clips, "lipsync": lip, "starts": starts, "shifts": [0.0] * len(durs),
            "events": [{"kind": "line", "shot": i, "at": starts[i] + .2} for i in lip], "sound": {}}


# ------------------------------------------------------------------ choosing the cuts
def test_choose_takes_the_fewest_pieces_within_the_cap():
    cands = [(1.0, 1.0, "closed"), (1.6, 3.0, "pause"), (2.4, 1.0, "closed")]
    cuts = C.choose(cands, 3.4, 3.0, 2.2, FPS)
    assert cuts == [(1.6, "pause")]                     # two pieces, on the pause
    assert C.choose([(0.3, 3.0, "pause")], 3.4, 3.0, 2.2, FPS) is None    # a piece under SEG_MIN: no choice


def test_choose_odd_count_for_a_loop_shot():
    cands = [(1.0, 1.0, "closed"), (1.7, 3.0, "pause"), (2.5, 1.0, "closed")]
    cuts = C.choose(cands, 3.6, 3.0, 2.2, FPS, odd=True)
    assert cuts is not None and (len(cuts) + 1) % 2 == 1


def test_candidates_prefer_pauses_and_the_line_end():
    R = render.prepare(_ep(), ROOT)
    A = _audio(R)
    cands = C.candidates(R, A, 3, A["durs"][3], FPS)
    kinds = {k for _t, _s, k in cands}
    assert {"pause", "line_end", "text"} <= kinds
    best = max(cands, key=lambda c: c[1])
    assert best[2] == "pause"
    lead = float(R["shots"][3].get("lead_in", 0))
    assert abs(best[0] - (lead + 2.125)) <= 1.0 / FPS + 1e-6
    assert all(abs(t * FPS - round(t * FPS)) < 1e-6 for t, _s, _k in cands)     # on frames


# ------------------------------------------------------------------ the plan
def test_no_plan_without_the_key():
    R = render.prepare(_ep(craft=False), ROOT)
    assert C.settings(R) is None
    assert C.plan(R, _audio(R), FPS) is None


def test_plan_cuts_a_long_line_to_its_listener():
    R = render.prepare(_ep(), ROOT)
    A = _audio(R)
    cp = C.plan(R, A, FPS)
    assert cp["max_shot"] == 3.0
    row = next(p for p in cp["shots"] if p["shot"] == 3)
    assert row["kinds"] == ["own", "listener"]
    assert row["at"] == ["pause"]
    vs = C.voiced_span(R, A, 3)
    assert row["cuts"][0] >= (vs[0] + vs[1]) / 2 - 1e-6       # the speaker holds the first half of the line
    assert all(r["d"] > 3.0 for r in cp["skipped"])
    imap = C.apply(R, cp, FPS)
    ids = [s["id"] for s in R["shots"]]
    assert ids[3] == "04_bunty" and ids[4] == "04_bunty~2"
    lst = R["shots"][4]
    assert lst["cast"][0]["who"] == "pappu" and lst["size"] == "close-up" and lst["speaker"] == "bunty"
    assert lst["transition"] == "cut" and lst["camera"] == "static"
    assert lst["_seg"]["t0"] == pytest.approx(row["cuts"][0], abs=1e-3) and lst["_seg"]["i0"] == 3
    assert imap == [0, 1, 2, 3, 3, 4, 5]
    assert C.apply(R, cp, FPS) == imap                  # idempotent
    # a piece runs on the original shot's clock
    assert C.scene_time(lst, .5, lst["_seg"]["d"]) == (pytest.approx(lst["_seg"]["t0"] + .5), lst["_seg"]["D"])
    assert C.scene_time({"id": "x"}, .5, 2.0) == (.5, 2.0)


def test_shots_with_contact_actions_or_silence_stay_whole():
    R = render.prepare(_ep(), ROOT)
    A = _audio(R, long_i=4, long_d=3.6)             # 05_pappu: a handshake plays in it
    cp = C.plan(R, A, FPS)
    assert not cp["shots"]
    assert cp["skipped"][0]["why"].startswith("a contact action")


def test_remap_audio_keeps_the_total_and_the_line():
    R = render.prepare(_ep(), ROOT)
    A = _audio(R)
    cp = C.plan(R, A, FPS)
    imap = C.apply(R, cp, FPS)
    B = C.remap_audio(A, imap, R, FPS)
    assert len(B["durs"]) == len(R["shots"]) == len(A["durs"]) + 1
    assert sum(int(round(d * FPS)) for d in B["durs"]) == sum(int(round(d * FPS)) for d in A["durs"])
    assert 3 in B["lipsync"] and 4 not in B["lipsync"]
    assert B["orig_durs"] == A["durs"]
    plan = render.frame_plan(R, B)
    assert len(plan) == sum(int(round(d * FPS)) for d in A["durs"])
    # the listener piece's frames carry their own time (from 0) and the voice of the line
    piece = [p for p in plan if p[0] == 4]
    assert piece[0][1] == 0.0


def test_collapse_tel_merges_the_pieces_back():
    tel = {"fps": 30, "shots": [{"id": "a", "frames": 30}, {"id": "b", "frames": 30}, {"id": "b~2", "frames": 45,
                                                                                      "cut_of": "b", "piece": 1}],
           "frames": [{"f": 0, "s": 2, "t": 0.0}], "cuts": {"map": [0, 1, 1], "shots": [{"shot": 1}]},
           "lipsync": {"shots": {"1": {"id": "b"}}}}
    c = C.collapse_tel(tel)
    assert [s["id"] for s in c["shots"]] == ["a", "b"] and c["shots"][1]["frames"] == 75
    assert c["frames"][0]["s"] == 1 and c["frames"][0]["t"] == 1.0
    assert c["shots"][1]["piece_ids"] == ["b", "b~2"]
    assert C.collapse_tel({"shots": [], "frames": []}) == {"shots": [], "frames": []}


# ------------------------------------------------------------------ the rhythm check
def _tel(lens, cuts=None):
    shots, f0 = [], 0
    for k, d in enumerate(lens):
        n = int(round(d * FPS))
        shots.append({"id": f"s{k}", "start_frame": f0, "frames": n, "speaker": None})
        f0 += n
    return {"fps": FPS, "shots": shots, "frames": [{"f": f, "s": 0} for f in range(f0)], "cuts": cuts or {}}


def test_rhythm_check_measures_shots_as_cut(monkeypatch):
    from engine import presets as P
    preset = P.load_preset("comedy")
    ep = {"id": "x", "genre": "comedy", "craft_version": 2, "shots": []}
    monkeypatch.setattr(dc, "voice_windows", lambda *a, **k: [(0.1, .9, 0)])
    good = _tel([2.0, 2.5, 1.5])
    it = dc.check_rhythm(good, ep, {}, preset)
    assert it["value"]["max_shot_s"] == 2.5 and it["value"]["avg_shot_s"] == 2.0
    assert not any("max_shot" in x for x in it["items"])
    bad = _tel([2.0, 3.6], {"skipped": [{"id": "s1", "why": "silent shot (no words to cut on)"}]})
    it = dc.check_rhythm(bad, ep, {}, preset)
    assert it["status"] == "fail"
    assert any("s1: 3.60 s shot > max_shot 3.0 (not cut: silent shot" in x for x in it["items"])
    old = dict(ep)
    old.pop("craft_version")
    assert dc.check_rhythm(bad, old, {}, preset)["status"] == "info"


def test_a_page_insert_cuts_to_its_reader_after_the_last_line_is_read():
    e = yaml.safe_load((ROOT / "samples" / "v2" / "chanakya_twin_en.yaml").read_text(encoding="utf-8"))
    e["craft_version"] = 2
    R = render.prepare(e, ROOT)
    i = next(k for k, s in enumerate(R["shots"]) if s["id"] == "03_chanakya")
    A = _audio(R, long_i=i, long_d=7.5)
    cp = C.plan(R, A, FPS)
    row = next(p for p in cp["shots"] if p["shot"] == i)
    assert row["kinds"] == ["own", "reader"] and row["at"] == ["read"]
    assert row["cuts"][0] == pytest.approx(3.6 + C.READ_S, abs=1.0 / FPS)     # 5 lines every 0.9 s from 0
    C.apply(R, cp, FPS)
    rd = R["shots"][i + 1]
    assert rd["size"] == "close-up" and rd["focus"] == "chanakya" and rd["camera"] == "static"


# ------------------------------------------------------------------ I5 fix: listener named, text a line at a time
def _sample(rel):
    e = yaml.safe_load((ROOT / "samples" / rel).read_text(encoding="utf-8"))
    e["craft_version"] = 2
    return e


def test_the_listener_is_the_character_the_line_names():
    R = render.prepare(_sample("v2_college_comedy.yaml"), ROOT)
    i = next(k for k, s in enumerate(R["shots"]) if s["id"] == "07_principal")
    assert "Pappu" in R["shots"][i]["dialogue"]
    assert C._addressee(R, i) == "sir"          # the scene's previous speaker: not who the line is said to
    assert C.named(R, i) == "pappu"
    who, e = C._listener(R, i)
    assert who == "pappu" and e["who"] == "pappu"
    # a name word two characters share names neither; the speaker's own name is skipped
    R2 = {"ep": {"characters": ["a", "b", "c"]}, "chars": {"a": {"name": "Sharma Sir"}, "b": {"name": "Verma Sir"},
                                                         "c": {"name": "Chintu"}},
          "shots": [{"speaker": "c", "dialogue": "Sir, Chintu yahan hai, Sharma ji bhi."}]}
    assert C.named(R2, 0) == "a"
    R2["shots"][0]["dialogue"] = "Sir, main Chintu hoon."
    assert C.named(R2, 0) is None


def test_a_data_card_is_cut_on_every_item_it_reveals():
    from engine import inserts
    R = render.prepare(_sample("v2/facts_short.yaml"), ROOT)
    i = next(k for k, s in enumerate(R["shots"]) if s["id"] == "04_narrator")
    d = 6.4333
    cp = C.plan(R, _audio(R, long_i=i, long_d=d), FPS)
    row = next(p for p in cp["shots"] if p["shot"] == i)
    spec = R["shots"][i]["insert"]
    f0, n = inserts.window(spec, d, FPS)
    b = inserts.beats(spec, n)
    items = [(f0 + sum(b[:2 + k])) / FPS for k in range(3)]      # a timeline: title, line, then one phase per event
    assert row["cuts"] == pytest.approx(items, abs=1e-3) and row["at"] == ["item"] * 3
    assert row["kinds"] == ["own", "punch", "own", "punch"]
    C.apply(R, cp, FPS)
    pieces = [s for s in R["shots"] if (s.get("_seg") or {}).get("of") == "04_narrator"]
    assert len(pieces) == 4 and all(p.get("insert") == spec for p in pieces)        # the card stays on screen
    assert pieces[1]["size"] == "full" and pieces[1]["focus"] == "narrator"   # wide -> full: room below the card
    # a full shot with a card has no tighter size that fits under it: the listener, a full figure, keeps the card
    j = next(k for k, s in enumerate(R["shots"]) if s["id"] == "01_narrator")
    assert C._punch_size(R, R["shots"][j]) is None and C.alternates(R, j) == ["listener"]
    s = C._piece(R, j, "listener", 1, 1.0, 1.0, 4.2, 2)
    assert s["insert"] == R["shots"][j]["insert"] and s["size"] == "wide" and s["cast"][0]["who"] == "chintu"


def test_a_listener_under_a_card_is_never_a_held_still_wide():
    """I6 fix: under a data card the listener is a small full figure and the landed card is still, so a piece of 1 s
    or more pulls out gently (a push-in when the next shot pulls out); a short piece, or a shot with its own move,
    keeps the static camera."""
    R = render.prepare(_sample("v2/facts_short.yaml"), ROOT)
    j = next(k for k, s in enumerate(R["shots"]) if s["id"] == "01_narrator")
    s = C._piece(R, j, "listener", 1, 2.2, 2.0, 4.2, 2)
    assert s["camera"] == {"move": "pull-out", "amount": C.CARD_LISTEN_MOVE}
    assert C._piece(R, j, "listener", 1, 3.3, 0.9, 4.2, 2)["camera"] == "static"
    R["shots"][j + 1]["camera"] = {"move": "pull-out", "amount": .06}
    assert C._piece(R, j, "listener", 1, 2.2, 2.0, 4.2, 2)["camera"]["move"] == "push-in"
    R["shots"][j]["camera"] = {"move": "slow-push", "amount": .08}
    assert C._piece(R, j, "listener", 1, 2.2, 2.0, 4.2, 2)["camera"] == "static"
    # without a card the listener piece is a close-up and holds still as before
    R = render.prepare(_ep(), ROOT)
    cp = C.plan(R, _audio(R), FPS)
    C.apply(R, cp, FPS)
    assert all(p["camera"] == "static" for p in R["shots"] if (p.get("_seg") or {}).get("kind") == "listener")


def test_a_piece_frame_maps_to_the_shot_frame_exactly():
    R = render.prepare(_ep(), ROOT)
    cp = C.plan(R, _audio(R), FPS)
    C.apply(R, cp, FPS)
    p = R["shots"][4]
    f0 = p["_seg"]["f0"]
    for k in range(40):
        assert C.scene_time(p, k / FPS, p["_seg"]["d"])[0] == (f0 + k) / FPS     # bit-exact, as an uncut shot


def test_a_long_scroll_without_reveal_reveals_its_lines_and_the_page_pushes_per_line():
    from engine import camera
    e = _sample("v2/chanakya_twin_en.yaml")
    sh = next(s for s in e["shots"] if s["id"] == "03_chanakya")
    sc = sh["cast"][0]["scroll"]
    sc.pop("reveal")
    sc.pop("every")
    R = render.prepare(e, ROOT)
    i = next(k for k, s in enumerate(R["shots"]) if s["id"] == "03_chanakya")
    cp = C.plan(R, _audio(R, long_i=i, long_d=7.5), FPS)
    row = next(p for p in cp["shots"] if p["shot"] == i)
    ev = row["reveal_every"]
    assert C.REVEAL_EVERY[0] <= ev <= C.REVEAL_EVERY[1]
    assert 4 * ev + C.READ_S <= 5.0 + 1e-6                              # all five lines read within max_shot
    assert "reveal" not in R["shots"][i]["cast"][0]["scroll"]            # plan() leaves the shots as they were
    C.apply(R, cp, FPS)
    page = R["shots"][i]
    assert page["cast"][0]["scroll"]["reveal"] == "line" and page["cast"][0]["scroll"]["every"] == ev
    assert "reveal" not in sc                                            # the episode's own shot is untouched
    # the page pushes in a step on every line: one eased step per reveal, never backwards
    cr = camera.craft(R, i)
    assert cr["steps"]["n"] == 5
    sp = camera.with_craft(camera.parse(page["camera"]), cr)
    D = 7.5
    ts = camera.step_times(sp["steps"], D)
    assert ts == pytest.approx([k * ev for k in range(5)])
    z = [camera.state(sp, k / FPS, D, FPS)[0] for k in range(int(D * FPS) + 1)]
    assert all(b >= a - 1e-12 for a, b in zip(z, z[1:]))
    for t in ts:
        a, b = int(round(t * FPS)), int(round((t + camera.STEP_S) * FPS))
        assert z[b] / z[a] - 1 >= sp["amount"] * (1 - camera.STEP_CREEP) / 5 * .9
    # a static page camera becomes a stepped slow push; without the key there are no steps
    assert camera.with_craft(camera.parse("static"), cr)["move"] == "slow-push"
    R0 = render.prepare(_sample("v2/chanakya_twin_en.yaml") | {"craft_version": 1}, ROOT)
    assert camera.line_steps(R0, R0["shots"][i]) is None


def test_the_camera_gate_times_the_audio_before_the_pieces(monkeypatch):
    from engine import camera_gate
    R = render.prepare(_ep(), ROOT)
    A = _audio(R)
    cp = C.plan(R, A, FPS)
    cp["map"] = C.apply(R, cp, FPS)
    seen = {}

    def fake_build(R2, audio_dir, censor, tmp, levels=True):
        seen["ids"] = [s["id"] for s in R2["shots"]]
        return _audio(R2)
    monkeypatch.setattr(render, "build_audio", fake_build)
    R2, A2 = camera_gate.prepare_cut(_ep(), {"fps": FPS, "cuts": cp}, "/nonexistent", ROOT)
    assert not any("~" in x for x in seen["ids"])            # timed on the episode's own shots
    assert [s["id"] for s in R2["shots"]] == [s["id"] for s in R["shots"]]
    assert len(A2["clips"]) == len(R2["shots"]) and len(A2["durs"]) == len(R2["shots"])


def test_a_wrapped_written_line_is_revealed_whole_with_the_planner_on():
    from engine import scroll
    groups = [1, 1, 1, 2]                                   # the 4th written line wraps over two laid-out lines
    sc = {"line_t": (3 * 1.0 + .01, 1.0)}                   # just after the 4th reveal
    assert scroll.shown_lines(sc, 5, groups) == 4           # old reveal: laid-out lines (the wrap's 2nd half later)
    assert scroll.shown_lines(dict(sc, by="source"), 5, groups) == 5
    assert scroll.shown_lines({"line_t": (-.5, 1.0), "by": "source"}, 5, groups) == 0
    assert scroll.shown_lines({}, 5, groups) == 5
    R = render.prepare(_sample("v2/chanakya_twin_en.yaml"), ROOT)
    i = next(k for k, s in enumerate(R["shots"]) if s["id"] == "03_chanakya")
    assert R["shots"][i]["cast"][0]["scroll"]["_by"] == "source"
    R0 = render.prepare(_sample("v2/chanakya_twin_en.yaml") | {"craft_version": 1}, ROOT)
    assert "_by" not in R0["shots"][i]["cast"][0]["scroll"]
