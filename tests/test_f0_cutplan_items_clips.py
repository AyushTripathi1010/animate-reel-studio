"""F0 (foundation joined with craft_version 2): the cut planner keeps foundation's per-hand held items, worn items
and cast `do:` clips intact. A listener piece carries the listener's items as they hold / wear them; a clip plays
whole in one piece of the speaker's own set-up (never cut in the middle, never played off screen)."""
from __future__ import annotations

import copy
import os
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engine import clips, cutplan as C, render  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
FPS = 30

EP = {
    "format": 2, "engine_rev": 2, "craft_version": 2, "id": "t_f0_items_clips", "title": "t", "genre": "comedy",
    "language": "hinglish", "captions": False, "characters": ["mummy", "pappu"],
    "shots": [
        {"id": "01_mummy", "speaker": "mummy", "location": "home", "size": "medium",
         "dialogue": "Chai thandi ho gayi, aur tu abhi tak phone pe hai? Pehle padhai, phir phone!",
         "cast": [{"who": "mummy", "mood": "angry", "held": {"right": "cup"}},
                  {"who": "pappu", "mood": "idle", "held": {"left": "phone"}, "wear": "backpack",
                   "position": "right"}]},
        {"id": "02_pappu", "speaker": "pappu", "location": "home", "size": "medium",
         "dialogue": "Bas ek minute, main padhai ka video hi dekh raha hoon, sach mein.",
         "cast": [{"who": "pappu", "mood": "embarrassed", "held": {"left": "phone"}}]},
        {"id": "03_mummy", "speaker": "mummy", "location": "home", "size": "medium",
         "dialogue": "Achha? Dikha zara.",
         "cast": [{"who": "mummy", "mood": "angry", "held": {"left": "phone"}}]},
    ],
}


def _audio(durs):
    lip = {}
    for i, d in enumerate(durs):
        n = int(round(d * FPS))
        lip[i] = {"fps": FPS, "dur": d, "frames": n, "open": [0.0] * 3 + [.5] * (n - 6) + [0.0] * 3,
                  "pauses": [], "vis": "W" * n}
    return {"durs": list(durs), "clips": [np.zeros(10, np.float32) for _ in durs], "lipsync": lip,
            "starts": list(np.cumsum([0.0] + list(durs[:-1]))), "shifts": [0.0] * len(durs), "sound": {}}


def _prep(ep):
    return render.prepare(copy.deepcopy(ep), ROOT)


def test_a_listener_piece_keeps_per_hand_held_and_worn_items():
    R = _prep(EP)
    who, e = C._listener(R, 0)                      # Pappu listens to Mummy, in the same shot
    assert who == "pappu"
    assert e["_held_sides"] == {"L": "phone"}
    assert [w[0] for w in e["_worn"]] == ["backpack"]
    who, e = C._listener(R, 1)                      # Mummy as seen in the neighbouring shot: cup in her right hand
    assert who == "mummy" and e["_held_sides"] == {"R": "cup"}
    assert C.held_items(e) == {"cup"}
    # the size rule: a listener with something in hand is a medium (the hand and the item stay in the frame)
    R = _prep(EP)
    A = _audio([4.6, 2.0, 2.0])
    cp = C.plan(R, A, FPS)
    row = next(p for p in cp["shots"] if p["shot"] == 0)
    assert "listener" in row["kinds"]
    C.apply(R, cp, FPS)
    lst = next(s for s in R["shots"] if s.get("_seg", {}).get("kind") == "listener")
    assert lst["cast"][0]["_held_sides"] == {"L": "phone"}
    assert lst["size"] in ("medium", "full")        # never a close-up (the next shot's medium: a full here)


def test_a_listener_seen_elsewhere_drops_an_item_someone_holds_here():
    ep = copy.deepcopy(EP)
    ep["shots"][1]["cast"][0]["held"] = {"left": "cup"}     # Pappu holds the cup in shot 2: Mummy cannot
    R = _prep(ep)
    who, e = C._listener(R, 1)
    assert who == "mummy" and "_held_sides" not in e and "held" not in e
    # an item two shots hold per hand: dropped per hand, the other hand keeps its item
    out = {"who": "x", "_held_sides": {"L": "cup", "R": "phone"}, "_held_params": {"cup": {}, "phone": {"a": 1}}}
    C._drop_held(out, {"cup"})
    assert out["_held_sides"] == {"R": "phone"} and out["_held_params"] == {"phone": {"a": 1}}
    C._drop_held(out, set(), all_=True)             # the item changes hands in that shot: none is carried
    assert "_held_sides" not in out and "_held_params" not in out


def test_choose_keeps_a_clip_span_whole_in_an_own_piece():
    cands = [(1.0, 1.0, "closed"), (2.0, 1.0, "closed"), (2.6, 3.0, "pause"), (3.4, 1.0, "closed")]
    assert C.choose(cands, 4.5, 3.0, 2.2, FPS) == [(2.6, "pause")]          # no clip: the pause
    cuts = C.choose(cands, 4.5, 3.0, 2.2, FPS, keep=[(2.05, 3.95)])
    assert cuts == [(1.0, "closed"), (2.0, "closed")]   # own, listener, then the clip whole in an own piece
    assert C.choose(cands, 4.5, 3.0, 2.2, FPS, keep=[(1.95, 3.95)]) is None    # no own piece can hold it
    assert C.choose(cands, 4.5, 3.0, 2.2, FPS, keep=[(0.3, 0.8)]) == [(2.6, "pause")]   # first piece holds it


def test_the_planner_never_cuts_away_during_a_do_clip():
    ep = copy.deepcopy(EP)
    ep["shots"][1]["cast"][0]["do"] = [{"clip": "scratch-head", "at": "2.2s"}]
    R = _prep(ep)
    d = 4.5
    A = _audio([3.0, d, 2.5])
    spans = C.clip_spans(R["shots"][1], d, FPS)
    inst = [x for x in clips.instances(dict(R["shots"][1]), d, FPS) if x["id"] == "scratch-head"][0]
    assert spans == [(inst["at"] - C.CLIP_PAD, inst["at"] + inst["dur"] + C.CLIP_PAD)]
    cp = C.plan(R, A, FPS)
    row = next((p for p in cp["shots"] if p["shot"] == 1), None)
    if row is not None:                             # cut: the clip plays whole in an own piece
        bounds = [0.0] + row["cuts"] + [d]
        a, b = spans[0]
        k = [k for k in range(len(bounds) - 1) if bounds[k] < b and bounds[k + 1] > a]
        assert len(k) == 1 and row["kinds"][k[0]] == "own"
        assert bounds[k[0]] <= a + 1e-6 and bounds[k[0] + 1] >= b - 1e-6
    else:
        assert any(s["shot"] == 1 for s in cp["skipped"])
    # a clip from the line's start that is longer than max_shot leaves the shot whole, saying why
    ep["shots"][1]["cast"][0]["do"] = [{"clip": "scratch-head", "at": "0s", "dur": "3.6s"}]
    R = _prep(ep)
    cp = C.plan(R, A, FPS)
    assert not any(p["shot"] == 1 for p in cp["shots"])
    assert next(s for s in cp["skipped"] if s["shot"] == 1)["why"].startswith("a do: clip")
    # without a clip the same line is cut (the guard is the clip, not the line)
    R = _prep(EP)
    cp = C.plan(R, A, FPS)
    assert any(p["shot"] == 1 for p in cp["shots"])
