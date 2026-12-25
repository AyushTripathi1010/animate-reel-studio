"""Props stage gate 12: an item a shot sets on the location (the reception bell on the counter) stays in the
picture. A low / high angle moves the set against the cast; the camera cheats the set (engine/framing.frame_placed),
telemetry reports the item (objs kind 'placed'), the direction check's layers item fails a lost one and the schema
warns about it from a dry run framed exactly as the render."""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack_fixtures import real_root  # noqa: E402,F401

from engine import ROOT, items, schema  # noqa: E402
from engine import direction_check as dc  # noqa: E402


def _shot(i, who, size, angle, props, location="hotel_reception"):
    return {"id": f"{i:02d}_{who}", "speaker": who, "dialogue": "Bell bajao, room chahiye jaldi!",
            "location": location, "size": size, "angle": angle, "props": props,
            "cast": [{"who": who, "mood": "happy"}], "min_seconds": 1.0}


def _ep(shots, chars=("riya",)):
    return {"format": 2, "id": "placed_t", "title": "t", "series": "t", "part": 1, "genre": "comedy",
            "language": "hinglish", "captions": False, "characters": list(chars), "shots": shots}


BELL = [{"name": "reception-bell", "surface": "counter"}]


def _placed(tel):
    """{shot index: [(seen, why, box)]} of the placed items in a telemetry."""
    out = {}
    for fr in tel["frames"]:
        for o in fr.get("objs") or ():
            if o.get("kind") == "placed":
                out.setdefault(fr["s"], []).append((o["seen"], o.get("why"), o["box"]))
    return out


def test_placed_box_measures_the_drawing():
    b = items.placed_box("reception-bell", 100.0, 500.0)
    assert b is not None and b[3] == pytest.approx(500.0, abs=3.0)          # stands on its line (ink)
    assert 40 < b[2] - b[0] < 90 and 25 < b[3] - b[1] < 60, b
    b2 = items.placed_box("reception-bell", 100.0, 500.0, 2.0)
    assert (b2[2] - b2[0]) == pytest.approx(2 * (b[2] - b[0]), rel=.05)
    assert items.placed_box("no-such-item", 0, 0) is None


def test_bell_on_the_counter_stays_in_the_picture_at_every_angle():
    """The gate's case: a medium high angle lifted the counter off the frame top (no bell anywhere), a medium low
    angle hid it behind the fg plant. Every size x angle now shows it on most frames (the full / wide shots, feet
    in the frame, need no cheat)."""
    shots = []
    for who in ("riya", "bunty"):
        for size in ("wide", "full", "medium", "close-up"):
            for angle in ("eye", "low", "high"):
                shots.append(_shot(len(shots) + 1, who, size, angle, copy.deepcopy(BELL)))
    tel = dc.dry_telemetry(_ep(shots, ("riya", "bunty")), ROOT)
    got = _placed(tel)
    assert sorted(got) == list(range(len(shots)))
    for i, recs in got.items():
        sh = shots[i]
        seen = [s_ for s_, _w, _b in recs]
        assert sum(s_ >= dc.PLACED_SEEN for s_ in seen) >= dc.PLACED_FRAMES * len(seen), (sh["id"], sh["size"],
                                                                                         sh["angle"], recs[0])
        if sh["size"] == "medium" and sh["angle"] in ("low", "high"):
            assert recs[0][1] == "cheated", (sh["id"], sh["angle"], recs[0])
    rep = dc.check_layers(tel, dc.direction_settings({}))
    assert not any("placed item" in (it.get("note") or "") for it in rep["items"]), rep["items"]


def test_lost_placed_item_fails_layers_and_is_warned():
    """A placed item no cheat can bring in (the classroom's front desk under a low-angle close-up) is reported by
    the direction check and warned by the schema, with the same verdict (a dry run framed as the render)."""
    lost = _shot(1, "riya", "close-up", "low", [{"name": "laptop", "surface": "front_desk"}], "classroom")
    fine = _shot(2, "riya", "medium", "high", copy.deepcopy(BELL))
    ep = _ep([lost, fine])
    tel = dc.dry_telemetry(copy.deepcopy(ep), ROOT)
    rep = dc.check_layers(tel, dc.direction_settings({}))
    bad = [it for it in rep["items"] if "placed item" in (it.get("note") or "")]
    assert [it["shot"] for it in bad] == ["01_riya"], rep["items"]
    e, w = schema.check_episode(ep, ROOT)
    assert not e, e
    msg = [x for x in w if "not in the picture" in x]
    assert len(msg) == 1 and msg[0].startswith("shot 1 (01_riya)") and "laptop" in msg[0], w
    assert "use `size:" in msg[0] and "`angle: eye`" in msg[0]               # the importer relays it (W S12)


def test_placed_telemetry_record_and_layers_verdict():
    tel = {"format": 2, "width": 1080, "height": 1920, "fps": 30,
           "locations": {"used": {"hotel_reception": {"kind": "library", "layers": {"bg": {"pieces": 3}},
                                                      "life": ["clock_tick"]}}},
           "shots": [{"id": "01_riya", "index": 0, "size": "medium", "location": "hotel_reception"}],
           "frames": [{"f": k, "s": 0, "loc": {"life": [{"v": k}], "must_show": [], "boxes": {}},
                       "objs": [{"id": "reception-bell", "kind": "placed", "on": "reception", "holder": None,
                                 "box": [900, -150, 1050, -50], "seen": 0.0}]} for k in range(10)]}
    rep = dc.check_layers(tel, dc.direction_settings({}))
    assert rep["status"] == "fail" and "reception-bell on the reception" in rep["items"][0]["note"], rep
    for fr in tel["frames"]:
        fr["objs"][0]["seen"] = 1.0
    assert dc.check_layers(tel, dc.direction_settings({}))["status"] == "pass"


def test_no_placed_items_no_change():
    """A shot without placed items gets no placed record and no set cheat for them (older reels are unchanged)."""
    s = _shot(1, "riya", "medium", "high", [])
    s.pop("props")
    tel = dc.dry_telemetry(_ep([s]), ROOT)
    assert not _placed(tel)
