"""Engine revisions (engine/compat.py): reels made before Stage 0 render exactly as on main (0b1c3a6).

The exact gate is tools/golden_vs.py (every sample, the old-syntax probes in tests/fixtures/rev1/ and the owner's
reels rendered by both engines, every frame compared byte for byte). Here: the revision a reel renders with, the
schema / importer / New reel side of `engine_rev`, and a fast frame-hash golden: the middle frame of every shot of
every sample and probe at 720x1280, hashed by the 0b1c3a6 engine (tests/golden/rev1_frames.json, written by
`tools/golden_vs.py --write-golden`), must come out byte-identical from this engine.
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "tools"), str(ROOT / "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from engine import compat, render, schema  # noqa: E402
import golden_vs  # noqa: E402

OLD = sorted(ROOT.glob("samples/*.yaml")) + sorted(ROOT.glob("samples/v2/*.yaml")) + \
    sorted(ROOT.glob("episodes/*.yaml")) + sorted((ROOT / "tests" / "fixtures" / "rev1").glob("*.yaml"))
GOLDEN = ROOT / "tests" / "golden" / "rev1_frames.json"


def _raw(p):
    return yaml.safe_load(Path(p).read_text(encoding="utf-8"))


def _v2(shots, **kw):
    return dict({"format": 2, "id": "t", "title": "t", "genre": "comedy", "language": "hinglish",
                 "characters": ["bunty", "pappu"], "shots": shots}, **kw)


def _shot(**kw):
    return dict({"id": "01_bunty", "speaker": "bunty", "dialogue": "Arre bhai!", "background": "classroom",
                 "size": "close-up", "cast": [{"who": "bunty", "mood": "happy"}]}, **kw)


# ------------------------------------------------------------------ which revision
@pytest.mark.parametrize("path", OLD, ids=lambda p: f"{p.parent.name}/{p.stem}")
def test_every_pre_existing_episode_renders_at_rev1(path):
    ep = _raw(path)
    assert compat.new_syntax(ep) == [], compat.new_syntax(ep)
    assert compat.rev(ep) == 1


@pytest.mark.parametrize("cast_or_shot", [
    {"cast": [{"who": "bunty", "held": {"right": "phone", "left": "cup"}}]},
    {"cast": [{"who": "bunty", "held": "umbrella"}]},
    {"cast": [{"who": "bunty", "held": {"item": "book", "state": "open"}}]},
    {"cast": [{"who": "bunty", "held": {"item": "phone", "screen": {"screen": "chat"}}}]},
    {"cast": [{"who": "bunty", "wear": "headphones"}]},
    {"cast": [{"who": "bunty", "do": "jump"}]},
    {"cast": [{"who": "bunty", "marks": {"blush": False}}]},
    {"cast": [{"who": "bunty", "back": True}]},
    {"cast": [{"who": "bunty", "gesture": "raise"}]},
    {"action": [{"clip": "push", "who": "bunty", "with": "pappu"}]},
    {"action": [{"slap": ["bunty", "pappu"]}]},
    {"bg": {"tv": ["pappu"]}},
    {"bg": {"photo": ["pappu"]}},
    {"pov": {"mask": "phone", "screen": {"screen": "chat"}}},
    {"props": [{"name": "kettle", "surface": "desk"}]},
    {"physics": {"bodies": [{"item": "dumbbell", "x": 100, "y": 0}]}},
])
def test_stage0_syntax_renders_at_rev2(cast_or_shot):
    s = _shot()
    for k, v in cast_or_shot.items():
        s[k] = copy.deepcopy(v)
    ep = _v2([s])
    assert compat.new_syntax(ep), ep
    assert compat.rev(ep) == 2


def test_explicit_engine_rev_wins_and_is_checked():
    old = _v2([_shot()])
    assert compat.rev(old) == 1 and compat.rev(dict(old, engine_rev=2)) == 2
    new = _v2([_shot(cast=[{"who": "bunty", "held": "umbrella"}])])
    assert compat.rev(dict(new, engine_rev=1)) == 1
    for bad in (3, "2", True, 0):
        e, _ = schema.check_episode(dict(old, engine_rev=bad), ROOT)
        assert any("engine_rev must be one of 1, 2" in x for x in e), (bad, e)
    e, w = schema.check_episode(dict(old, engine_rev=2), ROOT)
    assert not e and not any("engine_rev" in x for x in w), (e, w)
    _, w = schema.check_episode(dict(old, engin_rev=2), ROOT)
    assert any("unknown key 'engin_rev'" in x and "did you mean 'engine_rev'" in x for x in w), w


def test_prepare_sets_the_revision_and_the_drawing_context():
    R1 = render.prepare(_v2([_shot()]), ROOT)
    assert R1["rev"] == 1 and not compat.modern(R1) and not compat.modern()
    R2 = render.prepare(_v2([_shot()], engine_rev=2), ROOT)
    assert R2["rev"] == 2 and compat.modern(R2) and compat.modern()
    assert compat.modern({"v2": True})                  # a hand-built R: the current rules


def test_tiffin_keeps_its_old_drawing_at_rev1():
    from engine import items
    e = items.get("tiffin")
    compat.use({"rev": 1})
    try:
        assert items.code_of("tiffin") == "tiffin" and items.drawing(e) == {"code": "tiffin"}
    finally:
        compat.use({"rev": 2})
    assert items.code_of("tiffin") is None and "shapes" in items.drawing(e)


def test_rev2_changes_an_old_close_up_with_a_held_item():
    """The switch is real: the same old-syntax shot frames differently at engine_rev 2 (the Stage 0 close-up hold)."""
    shot = _shot(cast=[{"who": "bunty", "held": "phone", "mood": [{"t": 0, "mood": "happy"},
                                                                  {"t": "40%", "mood": "angry"}]}])
    hs = []
    for rev in (1, 2):
        R = render.prepare(_v2([shot], engine_rev=rev), ROOT, resolution=golden_vs.RES)
        hs.append([r[4] for r in golden_vs.frame_hashes(render, R, step=20)])
    assert hs[0] != hs[1]


# ------------------------------------------------------------------ bit-identical to 0b1c3a6
def _golden():
    return json.loads(GOLDEN.read_text())


def test_golden_covers_every_pre_existing_episode():
    g = _golden()
    assert g["ref"].startswith("0b1c3a6")
    have = set(g["episodes"])
    want = {str(p.relative_to(ROOT)) for p in OLD}
    assert want <= have, sorted(want - have)


@pytest.mark.parametrize("rel", sorted(_golden()["episodes"]) if GOLDEN.exists() else [], ids=lambda r: r)
def test_frames_are_bit_identical_to_main(rel):
    want = {int(k): v for k, v in _golden()["episodes"][rel].items()}
    R = render.prepare(ROOT / rel, ROOT, resolution=golden_vs.RES)
    rows = golden_vs.frame_hashes(render, R, want=set(want))
    got = {r[0]: r[4] for r in rows}
    bad = [(n, r[2]) for n, r in ((r[0], r) for r in rows) if got[n] != want[n]]
    assert set(got) == set(want), "frame plan changed"
    assert not bad, f"{len(bad)} of {len(want)} frames differ from 0b1c3a6: {bad[:8]}"


# ------------------------------------------------------------------ New reel and the pack importer write rev 2
def test_pack_import_writes_engine_rev_2_and_reads_a_misspelt_key(real_root):
    from test_pack_v3 import LINES, episodes, mini
    from app.api import pack_v3
    rep = pack_v3.submit_text(mini(LINES))
    assert rep["status"] == "ok", rep["items"]
    assert episodes(rep)["hinglish"]["engine_rev"] == 2
    rep = pack_v3.submit_text(mini("engin_rev: 1\n" + LINES))
    assert episodes(rep)["hinglish"]["engine_rev"] == 1
    assert any("'engin_rev' read as 'engine_rev'" in i["msg"] for i in rep["items"]), rep["items"]
    rep = pack_v3.submit_text(mini("engine_rev: 7\n" + LINES))
    assert episodes(rep)["hinglish"]["engine_rev"] == 2
    assert any("engine_rev '7'" in i["msg"] for i in rep["items"]), rep["items"]


def test_new_reel_writes_engine_rev_2(client):
    from test_app_reels import briefs
    briefs(client.root)
    r = client.post("/api/reels", json={"title": "Rev Two", "domain": "office_friends", "characters": []})
    assert r.status_code == 200, r.text
    d = yaml.safe_load((client.root / "episodes" / "rev_two.yaml").read_text())
    assert d["engine_rev"] == 2 and r.json()["warnings"] == []
    r = client.post("/api/episodes", json={"title": "Rev Plain", "genre": "comedy", "language": "hinglish",
                                           "characters": []})
    assert r.status_code == 200, r.text
    assert yaml.safe_load((client.root / "episodes" / "rev_plain.yaml").read_text())["engine_rev"] == 2


from app_fixtures import client, data_root, fake_workers  # noqa: E402,F401
from pack_fixtures import real_root  # noqa: E402,F401
