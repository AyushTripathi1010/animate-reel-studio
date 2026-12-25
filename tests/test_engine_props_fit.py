"""Props gate 8: held items are measured as drawn and framed to fit.

* every registered item box (and state box) bounds its drawing (the telemetry, the mouth check and the framing read
  it: a tiffin's box sat over its holder's mouth, the tins under it outside);
* a plain hold reports the drawn item; its key action (safe box, framing) is the grip end (KEY_UP / KEY_DOWN);
  engine_rev 1 keeps the old fixed box;
* a newspaper is read at reading height (two_hand `read`), its fists at the page edges, the elbows down;
* a close-up with a held item stays inside its size band (the smallest sampled face, not the union);
* a medium / close-up that has no room for a held item is warned by the episode check and the pack importer;
* items.draw_fitted fills a catalog cell by the item's ink (worn items included).
"""
from __future__ import annotations

import math
import os
import sys

import cairo
import numpy as np
import pytest
import yaml

sys.path.insert(0, os.path.dirname(__file__))
from pack_fixtures import real_root  # noqa: E402,F401

from engine import ROOT, compat, framing, items, rig, schema  # noqa: E402
from engine import direction_check as dc  # noqa: E402
from engine.characters import load_character  # noqa: E402

# the cup's box is frozen for engine_rev 1 hand-offs (its steam rises over it; the clay cup is the object)
FROZEN_BOX = {"cup"}


def _ink(item, params, r=20.0, lw=2.0):
    rs = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
    rig.draw_item(cairo.Context(rs), item, r, lw, params, None)
    x, y, w, h = rs.ink_extents()
    return (x / r, y / r, (x + w) / r, (y + h) / r)


def test_registered_boxes_bound_the_drawing():
    bad = []
    for i in items.ids(holdable=True):
        if i in FROZEN_BOX:
            continue
        for st in items.get(i).get("states") or [None]:
            p = {"state": st} if st else None
            if items.body_placed(i, p):
                continue                     # drawn by the holder's body (an open umbrella, a trolley)
            b, ink = items.box_of(i, p), _ink(i, p)
            if b is None:
                continue
            d = max(abs(u - v) for u, v in zip(b, ink))
            if d > .35:
                bad.append((i, st, b, tuple(round(v, 2) for v in ink)))
    assert not bad, bad


def _held(C, item, gesture="hold", **kw):
    pose = rig.make_pose(C, item=item, gesture=gesture, **kw)
    J = rig.solve(C, pose)
    return pose, J, rig.anchors(C, J, pose)


def test_plain_hold_reports_the_drawn_item_and_its_grip_end():
    C = rig.build(load_character("chintu"))
    pose, J, a = _held(C, "tiffin")
    s_ = next(iter(pose["held"]))
    h, r = J["hand"][s_], C["hand_r"]
    (name, hb), = a["held"]
    off, bx = items.hold_of("tiffin"), items.box_of("tiffin")
    assert name == "tiffin"
    assert hb[1] == pytest.approx(h[1] + (off[1] + bx[1]) * r)       # the lid's grip, not 2.8 r over the fist
    assert hb[3] == pytest.approx(h[1] + (off[1] + bx[3]) * r)       # the bottom tin
    kb = a["held_key"][0]
    assert kb[1] == hb[1] and kb[3] == pytest.approx(h[1] + rig.KEY_DOWN * r)
    # engine_rev 1 reels: the fixed box round the fist, as they were made
    compat._CUR[0] = 1
    try:
        pose1, J1, a1 = _held(C, "tiffin")
    finally:
        compat._CUR[0] = compat.CURRENT
    h1 = J1["hand"][next(iter(pose1["held"]))]
    assert a1["held"][0][1] == pytest.approx((h1[0] - 1.2 * r, h1[1] - 2.8 * r, h1[0] + 1.2 * r, h1[1] + 1.4 * r))
    assert "held_key" not in a1


def test_newspaper_is_read_under_the_mouth_with_the_elbows_down():
    for cid in ("bunty", "pappu", "dadi"):
        C = rig.build(load_character(cid))
        pose, J, a = _held(C, "newspaper", gesture=None)
        (_, nb), = a["held"]
        mouth = items.mouth_anchor(C, J, pose)[0]
        lip = mouth[1] + C["head_ry"] * rig.MOUTH_LIP
        assert lip < nb[1] < lip + C["head_ry"] * .5, (cid, lip, nb)       # under the lower lip, not at the belly
        th = pose["two_hand"]
        for s_ in "RL":
            # the fists at the page's side edges (over its blank margin), the elbows under them
            gx = abs(J["hand"][s_][0] - th["origin"][0]) / th["r"]
            assert 3.5 <= gx <= 4.2, (cid, s_, gx)
            assert J["elbow"][s_][1] > J["hand"][s_][1], (cid, s_)
    assert "newspaper" not in items.ids() or items.get("newspaper")["two_hand"].get("read")


def _shot(sid, who, size, cast, **kw):
    s = {"id": sid, "beat": "setup", "speaker": who, "dialogue": "Ye dekho, ye mera hai, sab dekho!",
         "location": kw.pop("location", "home"), "size": size, "cast": cast, "min_seconds": 1.6}
    s.update(kw)
    return s


def test_held_items_in_mediums_and_close_ups_pass_the_checklist(tmp_path):
    """The gate's failures, dry run: a kid's medium tiffin (low angle), a close-up mic through a mood change, a
    medium newspaper, a full shot's suitcase: contact (mouth), shot sizes and the safe box pass."""
    mood = [{"t": 0, "mood": "scared"}, {"t": "45%", "mood": "happy"}]
    shots = [
        _shot("01_pappu", "pappu", "close-up", [{"who": "pappu", "mood": mood, "held": "mic", "gesture": "hold",
                                                  "wear": ["police-cap"], "look": "camera"}],
              location="hotel_reception"),
        _shot("02_chintu", "chintu", "medium", [{"who": "chintu", "mood": mood, "held": "tiffin",
                                                  "wear": ["backpack"]}], angle="low"),
        _shot("03_bunty", "bunty", "medium", [{"who": "bunty", "mood": mood, "held": "newspaper",
                                                "wear": ["glasses"]}], location="office"),
        _shot("04_principal", "principal", "full", [{"who": "principal", "mood": mood, "held": "suitcase",
                                                      "wear": ["stethoscope"]}], location="hospital"),
    ]
    ep = {"format": 2, "engine_rev": 2, "id": "fit", "title": "t", "genre": "comedy", "language": "hinglish",
          "characters": ["pappu", "chintu", "bunty", "principal"], "shots": shots}
    p = tmp_path / "fit.yaml"
    p.write_text(yaml.safe_dump(ep, sort_keys=False))
    e, w = schema.check_episode(ep, ROOT)
    assert not e and not [x for x in w if "use `size:" in x], w
    rep = dc.check(str(p))
    by = {c["id"]: c for c in rep["checks"]}
    for cid in ("contact", "shot_sizes", "key_action_safe"):
        assert by[cid]["status"] == "pass", (cid, by[cid]["detail"], by[cid].get("items"))


@pytest.mark.parametrize("who,item,size,warned", [
    ("pappu", "suitcase", "medium", "hangs from the lowered hand"),
    ("chintu", "newspaper", "medium", "no room for the newspaper"),
    ("pappu", "broom", "close-up", "no room for the broom"),
    ("pappu", "ruler", "close-up", "use `size: medium`"),
    ("bunty", "newspaper", "medium", None),
    ("chintu", "tiffin", "medium", None),
    ("pappu", "mic", "close-up", None),
    ("pappu", "suitcase", "full", None),
])
def test_sizes_without_room_for_a_held_item_are_warned(who, item, size, warned):
    ep = {"format": 2, "engine_rev": 2, "id": "t", "title": "t", "genre": "comedy", "language": "hinglish",
          "characters": [who], "shots": [_shot(f"01_{who}", who, size, [{"who": who, "held": item}])]}
    e, w = schema.check_episode(ep, ROOT)
    hit = [x for x in w if "use `size:" in x]
    assert not e
    if warned:
        assert hit and warned in hit[0], w
    else:
        assert not hit, w


def test_fit_predictions_follow_the_body():
    kid, adult = rig.build(load_character("chintu")), rig.build(load_character("bunty"))
    assert framing.medium_held_fits(adult, "newspaper") and not framing.medium_held_fits(kid, "newspaper")
    assert framing.medium_held_fits(kid, "tiffin") and framing.medium_held_fits(kid, "mic")
    assert not framing.medium_held_fits(adult, "suitcase")
    assert framing.closeup_held_fits(adult, "mic") and not framing.closeup_held_fits(adult, "tray")


def test_pack_import_warns_a_hanging_suitcase_in_a_medium(real_root):
    from test_pack_v3 import mini
    from app.api import pack_v3
    reel = ("locations: [office]\nlines:\n"
            "  - {speaker: pappu, text: \"Room chahiye!\", emotion: happy, size: medium, held: suitcase}\n"
            "  - {speaker: pappu, text: \"Jaldi!\", emotion: happy, size: full, held: sootcase}\n")
    rep = pack_v3.submit_text(mini(reel))
    s12 = [i for i in rep["items"] if i["code"] == "S12"]
    assert len(s12) == 1 and "hangs from the lowered hand" in s12[0]["msg"], rep["items"]
    assert "01_pappu" in s12[0]["msg"]


def test_close_up_raise_is_off_the_temple_where_there_is_room():
    for cid in ("dadi", "mummy", "bunty"):
        C = rig.build(load_character(cid))
        pose, J, a = _held(C, "slipper", gesture=rig.STRIKE_GESTURE, tight=True)
        fk = next(s_ for s_ in "RL" if (pose.get("raised") or {}).get(s_))
        rb = rig.raised_box("slipper", J["hand"][fk], C["hand_r"], (pose["raised"][fk]), True, pose["raised_lean"])
        hx = J["head"][0]
        inner = rb[0] - hx if J["hand"][fk][0] > hx else hx - rb[2]
        assert inner >= C["head_rx"] * (rig.RAISE_CLEAR_OUT - .02), (cid, inner / C["head_rx"])
        assert pose.get("raise_fit", True)


def test_draw_fitted_fills_the_cell_for_worn_items_too():
    for i in ("earphones", "whistle", "watch", "garland", "nurse-cap", "glasses", "suitcase"):
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 200, 200)
        c = cairo.Context(s)
        assert items.draw_fitted(c, i, (10, 10, 190, 190)) is not None, i
        s.flush()

        a = np.ndarray((200, 200, 4), np.uint8, s.get_data())[..., 3] > 0
        ys, xs = a.any(1).nonzero()[0], a.any(0).nonzero()[0]
        span = max(ys[-1] - ys[0], xs[-1] - xs[0])
        assert 100 <= span <= 190, (i, span)              # most of the cell (.8 by its ink), never outside
        assert xs[0] >= 5 and ys[0] >= 5 and xs[-1] <= 195 and ys[-1] <= 195, i
