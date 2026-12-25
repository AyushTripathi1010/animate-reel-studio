"""Stage 0b action clips (engine/clips.py, engine/library/clips/): the registry, validation, the elbow model, cue
frames, contact (slap, ruler on the palm), played gestures blending out, and no elbow / knee pops in a render."""
from __future__ import annotations

import math
import sys
from pathlib import Path

import cairo
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import characters as chars, clips, library, render, rig, rig_gate, stage2  # noqa: E402

RULES = ("down", "in", "up", "back", "out")


# ------------------------------------------------------------------ registry and validation
def test_registry_loads_every_clip_without_warnings():
    ent = clips.load()
    assert len(ent) >= 34
    assert library.warnings("clips") == []
    for k in ("slap", "ruler-hit", "push"):
        assert ent[k]["kind"] == "verb" and len(ent[k]["roles"]) == 2
    for k in ("wave", "scratch-head"):
        assert ent[k]["kind"] == "gesture" and ent[k]["legacy"]


@pytest.mark.parametrize("word,want", [("slap", "slap"), ("thappad", "slap"), ("slpa", "slap"), ("drnik", "drink"),
                                       ("put-on-hedphones", "put-on-headphones"), ("barbel-press", "barbell-press"),
                                       ("ruler", "ruler-hit")])
def test_resolve_by_id_alias_and_nearest(word, want):
    assert clips.resolve(word)[0] == want


def test_resolve_falls_back_to_a_rig_gesture():
    g = next(g for g in rig.GESTURES if g not in clips.ids() and g != "none")
    assert clips.resolve(g) == (g, "gesture")
    assert clips.resolve("zzqx-not-a-clip") == (None, None)


def _warns(raw):
    w = []
    clips._check(raw, {"id": raw.get("id", "t")}, w)
    return w


def test_validation_flags_a_one_person_clip_with_tracks():
    w = _warns({"id": "t", "kind": "move", "dur": 1.0,
                "tracks": {"main": {"arms": {"main": [{"u": 0, "at": "home"}, {"u": 1, "to": "head"}]}}}})
    assert any("'tracks' is only for a two-person clip" in x for x in w)
    assert any("plays nothing" in x for x in w)


def test_validation_flags_verb_mistakes():
    w = _warns({"id": "t", "kind": "verb", "roles": ["a", "b"], "arms": {"main": [{"u": 0, "at": "home"}]},
                "tracks": {"a": {}, "c": {}}})
    assert any("tracks has role 'c'" in x for x in w)
    assert any("top-level 'arms' ignored" in x for x in w)
    assert any("needs two roles" in x for x in _warns({"id": "t", "kind": "verb", "roles": ["a"]}))


def test_validation_accepts_the_new_keys():
    w = _warns({"id": "t", "kind": "gesture", "overshoot": 0,
                "hands": {"main": {"to": "ear-other", "units": "hand_r", "dx": -.8,
                                   "via": {"to": "ear-other", "dy": 4.5, "units": "hand_r"}}}})
    assert w == []


# ------------------------------------------------------------------ the elbow model
@pytest.mark.parametrize("cid", ["pappu", "chanakya", "chintu"])
def test_elbow_is_continuous_in_the_hand_and_across_rule_blends(cid):
    """G15: the elbow never jumps. The hand sweeps circles around the shoulder in half-degree steps (every rule);
    a flip would move the elbow by its whole bend in one step. The rule blend (rule -> rule2 over s) is smooth too."""
    C = rig.build(chars.load_character(cid))
    J = rig.solve(C, rig.make_pose(C))
    L = C["upper"] + C["fore"]
    for side in "RL":
        S = J["sh"][side]
        for rule in RULES:
            for rr in (.3, .6, .9):
                prev = None
                for i in range(721):
                    a = 2 * math.pi * i / 720
                    h = (S[0] + rr * L * math.cos(a), S[1] + rr * L * math.sin(a))
                    E = clips.elbow_for(C, J, side, h, rule)[1]
                    if prev is not None:
                        assert math.dist(E, prev) < .03 * L, (cid, side, rule, rr, i)
                    prev = E
        h = (S[0] + .5 * L, S[1] + .3 * L)
        for r1 in RULES:
            for r2 in RULES:
                Es = [clips.elbow_for(C, J, side, h, r1, r2, k / 200)[1] for k in range(201)]
                assert max(math.dist(p, q) for p, q in zip(Es, Es[1:])) < .03 * L, (cid, side, r1, r2)


# ------------------------------------------------------------------ renders (telemetry)
def _episode(tmp, chars_, shot):
    ep = {"format": 2, "id": "t", "title": "t", "genre": "comedy", "language": "hinglish", "characters": chars_,
          "shots": [dict({"id": "01", "location": "home"}, **shot)]}
    p = tmp / "e.yaml"
    p.write_text(yaml.safe_dump(ep))
    return render.prepare(p)


def _render(R, f0=0, f1=None, orders=None):
    d = render.preview_lengths(R)[0]
    fps = R["out"].fps
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, 720, 1280)
    out = {}
    for fi in range(f0, (f1 if f1 is not None else int(d * fps) - 1) + 1):
        tel = {}
        if orders is not None:
            orders.clear()
        render.draw_full_frame(s, R, 0, fi / fps, d, .5, fi, tel)
        if orders is not None:
            tel["_order"] = list(orders[-1]) if orders else []
        out[fi] = tel
    return out, d, fps


def _pops(frames):
    """rig_gate.limb_pops on the frames, scaled to the 1080 x 1920 output the G15 gate measures."""
    k = 1080 / 720
    fr = []
    for fi, tel in sorted(frames.items()):
        cs = [{"id": c["id"], "rig": {"j": {n: [[v[0] * k, v[1] * k] for v in pts]
                                            for n, pts in c["rig"]["j"].items()}}} for c in tel["chars"]]
        fr.append({"f": fi, "s": 0, "chars": cs})
    return rig_gate.limb_pops({"width": 1080, "height": 1920, "frames": fr})


def _ch(tel, who):
    return next(c for c in tel["chars"] if c["id"] == who)


def _in(p, box, pad=0.0):
    return box[0] - pad <= p[0] <= box[2] + pad and box[1] - pad <= p[1] <= box[3] + pad


@pytest.fixture(scope="module")
def slap(tmp_path_factory, request):
    orders = []
    mp = pytest.MonkeyPatch()
    real = stage2.draw_order

    def spy(cast):
        o = real(cast)
        orders.append([s["who"] for s in o])
        return o
    mp.setattr(stage2, "draw_order", spy)
    try:
        R = _episode(tmp_path_factory.mktemp("slap"), ["sir", "chintu"],
                     {"min_seconds": 2.4, "size": "two-shot", "cast": [{"who": "sir"}, {"who": "chintu"}],
                      "action": [{"clip": "slap", "who": ["sir", "chintu"], "at": "0.4s"}]})
        frames, d, fps = _render(R, orders=orders)
    finally:
        mp.undo()
    return R, frames, d, fps


def test_slap_hit_sound_and_star_share_one_frame(slap):
    R, frames, d, fps = slap
    sh = R["shots"][0]
    inst = clips.instances(sh, d, fps)[0]
    th = inst["at"] + inst["e"]["hit"] * inst["dur"]
    fh = round(th * fps)
    assert abs(th * fps - fh) < 1e-6                         # the hit key lies on the frame grid
    assert [round(t * fps) for t in clips.cue_times(sh, d, fps)["slap"]] == [fh]

    def stars(fi):
        return [x for x in (frames[fi].get("extras") or {}).get("fx", []) if x["id"] == "impact-star"]
    assert stars(fh) and not stars(fh - 1)                   # the star is up ON the hit frame, never one late


def test_slap_hand_lands_on_the_cheek_in_front_of_the_victim(slap):
    R, frames, d, fps = slap
    inst = clips.instances(R["shots"][0], d, fps)[0]
    fh = round((inst["at"] + inst["e"]["hit"] * inst["dur"]) * fps)
    tel = frames[fh]
    v = _ch(tel, "chintu")
    hand = min(_ch(tel, "sir")["rig"]["j"]["hand"], key=lambda p: math.dist(p, v["rig"]["head"]))
    assert _in(hand, v["face"])                              # on the face ...
    assert hand[1] > (v["eyes"][1] + v["eyes"][3]) / 2       # ... below the eyes (the cheek)
    star = next(x for x in tel["extras"]["fx"] if x["id"] == "impact-star")
    fx_ = next(f for f in R["shots"][0]["fx"] if f.get("id") == "impact-star")
    sx, sy = star["anchor"][0] + fx_.get("dx", 0), star["anchor"][1] + fx_.get("dy", 0)
    assert sy > (v["eyes"][1] + v["eyes"][3]) / 2 and sx < v["rig"]["head"][0]    # the star on the slapped cheek
    for fi in (fh - 5, fh, fh + 5):                          # the slapper is drawn over the victim, all shot long
        o = frames[fi]["_order"]
        assert o.index("sir") > o.index("chintu"), (fi, o)


def test_slap_has_no_limb_pops(slap):
    worst, bad = _pops(slap[1])
    assert not bad, bad[:3]


@pytest.fixture(scope="module")
def ruler(tmp_path_factory):
    R = _episode(tmp_path_factory.mktemp("ruler"), ["dadi", "mummy"],
                 {"min_seconds": 2.8, "size": "two-shot", "cast": [{"who": "dadi"}, {"who": "mummy"}],
                  "action": [{"clip": "ruler-hit", "who": ["dadi", "mummy"], "at": "0.4s"}]})
    frames, d, fps = _render(R)
    return R, frames, d, fps


def test_ruler_hits_the_held_out_palm(ruler):
    R, frames, d, fps = ruler
    inst = clips.instances(R["shots"][0], d, fps)[0]
    fh = round((inst["at"] + inst["e"]["hit"] * inst["dur"]) * fps)
    tel = frames[fh]
    t_, s_ = _ch(tel, "dadi"), _ch(tel, "mummy")
    palm = min(s_["rig"]["j"]["hand"], key=lambda p: abs(p[0] - t_["rig"]["head"][0]))
    side = s_["rig"]["j"]["hand"].index(palm)
    prev = _ch(frames[fh - 3], "mummy")["rig"]["j"]["hand"][side]
    sh = s_["rig"]["j"]["shoulder"][side]
    reach = math.dist(sh, palm)
    assert math.dist(prev, palm) < .15 * reach               # held out still until the hit (not withdrawn early)
    assert palm[1] > sh[1] and abs(palm[0] - sh[0]) > .5 * reach      # out in front, below the shoulder
    star = next(x for x in tel["extras"]["fx"] if x["id"] == "impact-star")
    assert math.dist(star["anchor"], palm) < .5 * reach      # the star on the palm, not the chest
    hit = min(t_["rig"]["j"]["hand"], key=lambda p: math.dist(p, palm))
    assert math.dist(hit, palm) < reach                      # the teacher's hand comes down on it
    # the ruler is raised first: the teacher's hand above the shoulder before the strike
    fr = round((inst["at"] + .45 * inst["dur"]) * fps)
    tj = _ch(frames[fr], "dadi")["rig"]["j"]
    assert min(h[1] - s[1] for h, s in zip(tj["hand"], tj["shoulder"])) < 0


def test_ruler_has_no_limb_pops(ruler):
    worst, bad = _pops(ruler[1])
    assert not bad, bad[:3]


@pytest.mark.parametrize("who,clip", [("chanakya", "wave"), ("pappu", "scratch-head"), ("chanakya", "hold-ears"),
                                      ("chanakya", "put-on-headphones"), ("pappu", "barbell-press")])
def test_one_person_clips_have_no_limb_pops(tmp_path, who, clip):
    e = clips.get(clip)
    dur = e["cycle"] * 2 if e["kind"] in ("loop", "gesture") else e["dur"]
    R = _episode(tmp_path, [who], {"min_seconds": dur + 1.0, "size": "full",
                                   "cast": [{"who": who, "do": [{"clip": clip, "at": "0.4s", "dur": f"{dur}s"}]}]})
    frames, d, fps = _render(R)
    worst, bad = _pops(frames)
    assert not bad, (who, clip, bad[:3])


def test_a_played_gesture_blends_back_to_zero_at_its_end():
    """`do: wave` rides the acting blend: its weight comes back to 0 exactly at the end (no jump when it stops),
    and a play shorter than two acting curves turns back half-way."""
    for dur in (.6, 1.5, 3.0):
        shot = {"cast": [{"who": "pappu", "do": [{"clip": "wave", "at": 0, "dur": f"{dur}s"}]}]}
        inst = clips.instances(shot, 5.0, 30)[0]
        ws = [clips._gesture_w(inst, inst["at"] + k / 30) for k in range(int(round(inst["dur"] * 30)) + 1)]
        assert ws[0] == pytest.approx(0, abs=1e-6) and ws[-1] == pytest.approx(0, abs=1e-6)
        assert max(abs(a - b) for a, b in zip(ws, ws[1:])) < .35, dur
        assert max(ws) > (.3 if dur < 1 else .9), dur


# ------------------------------------------------------------------ G15 on every body (gate 2)
def _strict_pops(frames, limit=40.0):
    """Design-space steps where an elbow or knee moves more than `limit` px further than its limb's end in one
    frame (relative to the root joint), with no ratio allowance: a sweep across the body on a fast move counts."""
    out = []
    fs = sorted(frames)
    for f0, f1 in zip(fs, fs[1:]):
        for c1 in frames[f1]["chars"]:
            c0 = next((c for c in frames[f0]["chars"] if c["id"] == c1["id"]), None)
            if c0 is None:
                continue
            j0, j1 = c0["rig"]["j"], c1["rig"]["j"]
            for mid, root, end in rig_gate.LIMB_CHAINS:
                for i in range(2):
                    dm = math.dist((j1[mid][i][0] - j1[root][i][0], j1[mid][i][1] - j1[root][i][1]),
                                   (j0[mid][i][0] - j0[root][i][0], j0[mid][i][1] - j0[root][i][1]))
                    de = math.dist((j1[end][i][0] - j1[root][i][0], j1[end][i][1] - j1[root][i][1]),
                                   (j0[end][i][0] - j0[root][i][0], j0[end][i][1] - j0[root][i][1]))
                    if dm - de > limit:
                        out.append((f1, c1["id"], mid, "RL"[i], round(dm, 1), round(de, 1)))
    return out


@pytest.mark.parametrize("who,clip", [("dadi", "drink"), ("dadi", "namaste"), ("dadi", "barbell-press"),
                                      ("dadi", "throw-chappal"), ("riya", "sneeze"), ("principal", "facepalm-slap"),
                                      ("chanakya", "facepalm-slap"), ("chanakya", "dance-disco")])
def test_clip_hand_off_and_return_have_no_pops_on_any_body(tmp_path, who, clip):
    """A clip arm leaves the character's own arm (an old body's straight hanging arm bent out by its own rules) and
    comes back to it without the elbow flipping, and moves between its keys by rotation, so no elbow sweeps across
    the body on a fast return (the facepalm's hand dropping from the forehead)."""
    e = clips.get(clip)
    dur = e["cycle"] * 2 if e["kind"] in ("loop", "gesture") else e["dur"]
    R = _episode(tmp_path, [who], {"min_seconds": dur + 1.0, "size": "full",
                                   "cast": [{"who": who, "do": [{"clip": clip, "at": "0.4s", "dur": f"{dur}s"}]}]})
    frames, d, fps = _render(R)
    worst, bad = _pops(frames)
    assert not bad, (who, clip, bad[:3])
    assert not _strict_pops(frames), (who, clip, _strict_pops(frames)[:3])


@pytest.mark.parametrize("clip,a,b", [("ruler-hit", "chanakya", "riya"), ("ruler-hit", "principal", "chanakya"),
                                      ("ruler-hit", "dadi", "principal"), ("hug", "chanakya", "riya"),
                                      ("handshake", "sir", "chintu"), ("push", "sir", "chintu"),
                                      ("slap", "bunty", "narrator"), ("push", "bunty", "narrator"),
                                      ("slap", "riya", "chanakya"), ("push", "riya", "chanakya"),
                                      ("ruler-hit", "riya", "chanakya")])
def test_two_person_clips_have_no_pops_on_other_pairs(tmp_path, clip, a, b):
    """Contact hands start and end on the arm the character draws without the contact (its elbow tucked clear of
    the partner included), and a partner's clip arm does not sweep the other's clearance line over its elbow."""
    e = clips.get(clip)
    R = _episode(tmp_path, [a, b], {"min_seconds": e["dur"] + 1.2, "size": "two-shot",
                                    "cast": [{"who": a}, {"who": b}],
                                    "action": [{"clip": clip, "who": [a, b], "at": "0.4s"}]})
    frames, d, fps = _render(R)
    worst, bad = _pops(frames)
    assert not bad, (clip, a, b, bad[:3])
    assert not _strict_pops(frames), (clip, a, b, _strict_pops(frames)[:3])


def test_ruler_stays_clear_of_the_students_face(tmp_path):
    """The ruler comes down beside the teacher still upright and only whips out onto the palm on the hit frame: the
    frame before the hit has the teacher's hand above the held-out palm and back on the teacher's side of it (not
    level with the student's face, the ruler swung across it), the teacher's hand is never in the student's face
    box, and the follow-through goes down below the palm (never up past a small student's face)."""
    R = _episode(tmp_path, ["chanakya", "riya"],
                 {"min_seconds": 3.2, "size": "two-shot", "cast": [{"who": "chanakya"}, {"who": "riya"}],
                  "action": [{"clip": "ruler-hit", "who": ["chanakya", "riya"], "at": "0.4s"}]})
    frames, d, fps = _render(R)
    inst = clips.instances(R["shots"][0], d, fps)[0]
    fh = round((inst["at"] + inst["e"]["hit"] * inst["dur"]) * fps)
    for fi, tel in frames.items():
        t_, s_ = _ch(tel, "chanakya"), _ch(tel, "riya")
        for h in t_["rig"]["j"]["hand"]:
            assert not _in(h, s_["face"]), fi
    t0 = _ch(frames[fh], "chanakya")["rig"]["j"]["hand"]
    palm = min(_ch(frames[fh], "riya")["rig"]["j"]["hand"], key=lambda p: min(math.dist(p, q) for q in t0))
    hand = min(_ch(frames[fh - 1], "chanakya")["rig"]["j"]["hand"], key=lambda p: math.dist(p, palm))
    assert hand[1] < palm[1] and hand[0] < palm[0]            # above the palm, on the teacher's (left) side
    hit = min(t0, key=lambda p: math.dist(p, palm))
    prev = hit
    for k in (3, 6, 9):
        hk = min(_ch(frames[fh + k], "chanakya")["rig"]["j"]["hand"], key=lambda p: math.dist(p, hit))
        assert hk[1] > prev[1], k                             # the follow-through goes down, never back up
        prev = hk


# ------------------------------------------------------------------ older episodes unchanged (gate 3)
_V2_GOLD = Path(__file__).resolve().parent / "golden" / "v2_contact_frames.json"


@pytest.mark.parametrize("ep", sorted(__import__("json").loads(_V2_GOLD.read_text())), ids=lambda p: Path(p).stem)
def test_older_v2_episodes_render_bit_identical(ep):
    """The verb syntax (`give:`, `handshake:`, `hug:`, `sit:` / `stand:`) and shots without clips draw exactly as
    before Stage 0b: md5 of every 3rd frame (720 x 1280, mouth 0.3) of the contact shots of the samples, rendered by
    the engine at 0b1c3a6 (main; regenerated in the Golden stage: older reels render as on main, engine/compat.py).
    Clip-only behaviour (own-arm hand-off, verb-partner clearance, hops) must not reach them."""
    import hashlib
    import json
    gold = json.loads(_V2_GOLD.read_text())[ep]
    R = render.prepare(ROOT / ep)
    ds = render.preview_lengths(R)
    s = cairo.ImageSurface(cairo.FORMAT_RGB24, 720, 1280)
    bad = []
    for key, frames in sorted(gold.items()):
        si = int(key.split("|")[0])
        assert R["shots"][si].get("id") == key.split("|")[1]
        for f, h in sorted(frames.items(), key=lambda kv: int(kv[0])):
            render.draw_full_frame(s, R, si, int(f) / R["out"].fps, ds[si], .3, int(f))
            s.flush()
            if hashlib.md5(bytes(s.get_data())).hexdigest() != h:
                bad.append((key, int(f)))
    assert not bad, bad[:10]


@pytest.mark.parametrize("a,b", [("chintu", "mummy"), ("chintu", "dadi"), ("chintu", "principal")])
def test_a_short_slapper_hops_to_reach_a_tall_partners_cheek(tmp_path, a, b):
    """A kid slapping a tall grown-up hops up for the hit (clips._hop_need): the hand lands on the cheek (inside the
    face box, below the eyes), the feet leave the ground only around the hit, and nothing pops."""
    R = _episode(tmp_path, [a, b], {"min_seconds": 2.6, "size": "two-shot", "cast": [{"who": a}, {"who": b}],
                                    "action": [{"clip": "slap", "who": [a, b], "at": "0.4s"}]})
    frames, d, fps = _render(R)
    inst = clips.instances(R["shots"][0], d, fps)[0]
    fh = round((inst["at"] + inst["e"]["hit"] * inst["dur"]) * fps)
    v = _ch(frames[fh], b)
    hand = min(_ch(frames[fh], a)["rig"]["j"]["hand"], key=lambda p: math.dist(p, v["rig"]["head"]))
    assert _in(hand, v["face"]) and hand[1] > (v["eyes"][1] + v["eyes"][3]) / 2, (hand, v["face"])
    assert _ch(frames[fh], a)["rig"]["air"]                              # off the ground at the hit
    assert not _ch(frames[0], a)["rig"]["air"] and not _ch(frames[max(frames)], a)["rig"]["air"]
    worst, bad = _pops(frames)
    assert not bad, bad[:3]
    assert not _strict_pops(frames), _strict_pops(frames)[:3]
