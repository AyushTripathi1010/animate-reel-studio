"""Engine v2 G12 extras: data inserts (Manim, optional; built-in cairo templates otherwise), a deterministic physics
bake (pymunk, optional; built-in integrator otherwise) and flat FX accents in the engine's own style.
Gate: a facts insert renders inside the safe box with the right frame count; the physics bake is deterministic;
every FX accent renders; the app works without Manim."""
import copy
import sys
from pathlib import Path

import cairo
import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from engine import SR, W, H, extras, extras_gate, fx, inserts, physics, render, schema  # noqa: E402
from engine import contact, stage2  # noqa: E402

FPS = 30


def _ep(shots, fmt=2):
    return {"format": fmt, "id": "g12_test", "title": "t", "genre": "comedy", "language": "hinglish",
            "captions": False, "characters": ["bunty", "pappu"], "shots": shots}


def _check(shots, fmt=2):
    return schema.check_episode(_ep(shots, fmt))


# ------------------------------------------------------------------ schema
def test_schema_accepts_the_samples():
    import yaml
    for name in ("v2_extras.yaml", "v2_facts_inserts.yaml"):
        errs, _ = schema.check_episode(yaml.safe_load((ROOT / "samples" / name).read_text()))
        assert errs == [], (name, errs)


def test_schema_rejects_bad_extras():
    shot = {"id": "01_bunty", "speaker": "bunty", "dialogue": "x", "cast": [{"who": "bunty"}]}
    assert _check([shot])[0] == []
    assert _check([dict(shot, fx=[{"id": "sweat", "of": "bunty"}], insert={"kind": "count_up", "to": 3},
                        physics={"bodies": [{"item": "phone", "from": "bunty", "release": True}]})])[0] == []
    bad = [
        dict(shot, fx=[{"id": "lens-flare"}]),
        dict(shot, fx=[{"id": "sweat", "of": "nobody"}]),
        dict(shot, physics={"bodies": [{"item": "piano"}]}),
        dict(shot, physics={"heads": ["nobody"], "bodies": [{"item": "book", "x": 300, "y": 0}]}),
        dict(shot, insert={"kind": "pie_chart"}),
        dict(shot, insert={"kind": "bar_chart", "bars": [{"label": "a", "value": "lots"}]}),
        dict(shot, insert={"kind": "count_up", "to": 5, "box": "sideways"}),
    ]
    for s in bad:
        errs, _ = _check([s])
        assert errs, s
    errs, warns = _check([dict(shot, physics={"bodies": [{"item": "phone", "x": 300, "y": 0, "bogus": 1}]})])
    assert not errs and any("unknown key 'bogus'" in w for w in warns)     # unknown keys warn, like elsewhere


def test_schema_format1_warns_and_ignores():
    shot = {"id": "01_bunty", "speaker": "bunty", "dialogue": "x", "fx": [{"id": "rain"}],
            "physics": {"bodies": [{"item": "ball", "x": 300, "y": 100}]}, "insert": {"kind": "count_up", "to": 3}}
    errs, warns = _check([shot], fmt=1)
    assert not errs
    assert sum(("needs format: 2" in w) for w in warns) == 3


def test_option_lists_are_the_engine_lists():
    opts = schema.build_options()
    assert opts["fx_accents"] == fx.FX and opts["insert_kinds"] == inserts.KINDS
    assert opts["physics_items"] == physics.ITEMS
    assert {"insert", "physics", "fx"} <= set(schema.SHOT_KEYS)


# ------------------------------------------------------------------ FX accents
def _alpha_ink(p, t=None, d=2.0, anchor=None):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(s)
    t0, t1 = fx.window(p, d)
    tt = (t0 + min(t1, d)) / 2 if t is None else t
    drawn = fx.draw(c, p, tt, d, anchor)
    s.flush()
    a = np.frombuffer(s.get_data(), np.uint8).reshape(H, s.get_stride() // 4, 4)[:, :W, 3]
    return drawn, int((a > 0).sum())


@pytest.mark.parametrize("fid", fx.FX)
def test_every_fx_accent_renders(fid):
    drawn, px = _alpha_ink({"id": fid, "x": 360, "y": 600})
    assert drawn and px > 500, (fid, px)
    # anchored to a character's face box too
    drawn, px = _alpha_ink({"id": fid}, anchor={"pt": (360, 500), "box": (300, 430, 420, 570), "scale": 1.0})
    assert drawn and px > 500, (fid, px)


def test_fx_window_and_determinism():
    p = {"id": "pow", "at": "0.5s"}
    t0, t1 = fx.window(p, 2.0)
    assert t0 == pytest.approx(.5) and t1 == pytest.approx(.5 + fx.LIFE["pow"])
    assert _alpha_ink(p, t=.4)[0] is False and _alpha_ink(p, t=t1 + .1)[0] is False
    assert _alpha_ink({"id": "rain"}, t=.7) == _alpha_ink({"id": "rain"}, t=.7)   # same frame, same pixels
    assert fx.space_of({"id": "rain"}) == "screen" and fx.space_of({"id": "pow"}) == "world"


def test_fx_accent_text_is_shaped_hindi():
    a = _alpha_ink({"id": "pow", "text": "धड़ाम!", "x": 360, "y": 600})
    assert a[0] and a[1] > 500


# ------------------------------------------------------------------ physics
SPEC = {"bodies": [{"id": "phone", "item": "phone", "x": 200, "y": 300, "v": [400, -300], "spin": 600},
                   {"id": "bits", "item": "debris", "x": 420, "y": 200, "count": 6, "speed": 300},
                   {"id": "book", "item": "book", "x": 500, "y": 100, "at": .3}]}


def _bake(spec=SPEC):
    sp = copy.deepcopy(spec)
    return physics.bake(sp, 2.0, FPS, 1100.0, {})


def test_physics_bake_is_deterministic():
    a, b = _bake(), _bake()
    assert a["hash"] == b["hash"]
    assert np.array_equal(a["frames"], b["frames"]) and a["impacts"] == b["impacts"]
    assert a["frames"].shape == (60, 8, 4)                  # 2 s at 30 fps, 1 + 6 debris + 1 bodies
    assert a["engine"] == ("pymunk" if physics.available() else "builtin")


def test_physics_bodies_fall_and_land_on_the_floor():
    bk = _bake()
    F = bk["frames"]
    assert (F[:, -1, 3][:9] == 0).all() and F[-1, -1, 3] == 1        # the book spawns at 0.3 s
    floor_hits = [im for im in bk["impacts"] if im["with"] == "static"]
    assert {im["body"] for im in floor_hits} >= {0, 7}
    for j in range(F.shape[1]):
        if 0 <= F[-1, j, 0] <= W:                                 # on the floor's span: nothing falls through
            assert F[-1, j, 1] < 1100.0 + 2, j


def test_physics_builtin_fallback_is_deterministic(monkeypatch):
    monkeypatch.setattr(physics, "available", lambda: False)
    a, b = _bake(), _bake()
    assert a["engine"] == "builtin" and a["hash"] == b["hash"]
    assert any(im["with"] == "static" for im in a["impacts"])


def test_physics_seed_changes_debris_only_when_asked():
    s2 = copy.deepcopy(SPEC)
    s2["seed"] = 7
    assert _bake(s2)["hash"] != _bake()["hash"]


def test_release_drops_the_held_item():
    shot = {"physics": {"bodies": [{"item": "phone", "from": "bunty", "at": "0.8s", "release": True}]}}
    assert physics.releases(shot) == {"bunty": "0.8s"}
    assert physics.releases({"physics": {"bodies": [{"item": "phone", "from": "bunty"}]}}) == {}


# ------------------------------------------------------------------ inserts
@pytest.mark.parametrize("box", inserts.BOXES)
def test_insert_box_inside_safe(box):
    x0, y0, x1, y1 = inserts.box_of({"kind": "count_up", "to": 3, "box": box})
    sx0, sy0, sx1, sy1 = stage2.SAFE
    assert sx0 <= x0 < x1 <= sx1 and sy0 <= y0 < y1 <= sy1


def test_insert_window_and_beats():
    spec = {"kind": "bar_chart", "bars": [{"label": "a", "value": 1}, {"label": "b", "value": 2}]}
    f0, n = inserts.window(spec, 3.0, FPS)
    assert f0 == 0 and n == 90
    f0, n = inserts.window(dict(spec, start="0.5s", end="-0.5s"), 3.0, FPS)
    assert f0 == 15 and n == 60
    for k in inserts.KINDS:
        assert sum(inserts.beats({"kind": k, "bars": spec["bars"], "events": [{}, {}, {}],
                                  "items": [{}, {}]}, 77)) == 77


def test_free_region_keeps_faces_off_the_card():
    S = (43.3, 179.3, 633.3, 832.0)
    top = inserts.free_region(S, {"kind": "count_up", "box": "top"})
    assert top[1] >= inserts.box_of({"box": "top"})[3] + inserts.GAP - 1e-6 and top[3] == S[3]
    bot = inserts.free_region(S, {"kind": "count_up", "box": "bottom"})
    assert bot[3] <= inserts.box_of({"box": "bottom"})[1] and bot[1] == S[1]


def test_fmt_num_indian_grouping():
    assert inserts.fmt_num(14640000) == "1,46,40,000"
    assert inserts.fmt_num(146.4, 1) == "146.4"


@pytest.mark.parametrize("kind", inserts.KINDS)
def test_native_templates_draw_every_kind(kind):
    spec = {"kind": kind, "title": "परीक्षण", "to": 146, "suffix": " करोड़",
            "bars": [{"label": "1951", "value": 36.1}, {"label": "2025", "value": 146.4}],
            "items": [{"label": "भारत", "value": 146.4}, {"label": "अमेरिका", "value": 34.7}],
            "events": [{"label": "1975", "text": "आर्यभट"}, {"label": "2023", "text": "चंद्रयान-3"}]}
    errs, warns = [], []
    inserts.check("x", spec, True, errs, warns)
    assert not errs, errs
    box = inserts.box_of(spec)
    pal = inserts.palette(spec, {})
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    c = cairo.Context(s)
    inserts.native(c, spec, 60, 90, box, pal)
    s.flush()
    a = np.frombuffer(s.get_data(), np.uint8).reshape(H, s.get_stride() // 4, 4)[:, :W, 3]
    ys, xs = np.nonzero(a)
    assert len(xs) > 2000
    assert xs.min() >= box[0] - 1 and xs.max() <= box[2] + 1 and ys.min() >= box[1] - 1 and ys.max() <= box[3] + 1


def test_manim_can_be_disabled(monkeypatch):
    monkeypatch.setenv("REEL_MANIM", "0")
    assert inserts.manim_python() is None
    monkeypatch.setenv("REEL_MANIM", "1")
    monkeypatch.setenv("REEL_MANIM_PY", "/nonexistent/python")
    assert inserts.manim_python() is None


@pytest.mark.skipif(inserts.manim_python() is None, reason="Manim venv not installed (bash setup.sh manim)")
def test_manim_bake_writes_exact_frames(tmp_path):
    spec = {"kind": "count_up", "title": "G12 परीक्षण", "from": 0, "to": 42, "box": "top"}
    job = inserts.job_for(spec, {}, 20, FPS, 720)
    status, info = inserts.run_manim(tmp_path, job)
    assert status in ("manim", "padded"), info
    pngs = sorted(Path(info["dir"]).glob("*.png"))
    assert len(pngs) == 20
    from PIL import Image
    im = Image.open(pngs[-1])
    assert im.mode == "RGBA" and im.size == (job["w"], job["h"])
    a = np.asarray(im)[:, :, 3]
    assert a.max() > 200 and a[0, :].max() <= 8                 # ink, transparent edge
    assert inserts.cached(tmp_path, job) is not None


# ------------------------------------------------------------------ end to end: render + gate
def _render_episode():
    return _ep([
        {"id": "01_bunty", "speaker": "bunty", "dialogue": "Ginti dekho, kitne log!", "background": "classroom",
         "size": "full", "min_seconds": 2.0,
         "cast": [{"who": "bunty", "mood": "happy", "gesture": "point-up"}],
         "insert": {"kind": "count_up", "title": "G12 टेस्ट गिनती", "from": 0, "to": 99, "box": "top"},
         "fx": [{"id": "sparkles", "of": "bunty", "part": "face", "count": 6}]},
        {"id": "02_pappu", "speaker": "pappu", "dialogue": "Arre, kitaab gir gayi!", "background": "classroom",
         "size": "wide", "min_seconds": 1.8, "cast": [{"who": "pappu", "mood": "shocked"}],
         "physics": {"bodies": [{"id": "book", "item": "book", "x": 260, "y": 520, "v": [120, -200],
                                 "spin": 300}]},
         "fx": [{"id": "impact-star", "at": "impact", "body": "book"}, {"id": "dust-cloud", "at": "impact",
                                                                       "body": "book"}]},
    ])


@pytest.fixture(scope="module")
def g12_render(tmp_path_factory):
    import camera_gate as tool       # tools/camera_gate.py (proof voices)
    import soundfile as sf
    mp = pytest.MonkeyPatch()
    mp.setenv("REEL_MANIM", "0")       # the app without Manim: the built-in templates draw the insert
    try:
        tmp = tmp_path_factory.mktemp("g12")
        ep = _render_episode()
        ad = tmp / "a"
        ad.mkdir()
        for s in ep["shots"]:
            sf.write(str(ad / f"{s['id']}.wav"), tool.proof_voice(s["dialogue"], s["speaker"], s["id"], "normal"), SR)
        out = tmp / "g12.mp4"
        r = render.render_episode(copy.deepcopy(ep), ad, out, workers=2, resolution="720x1280", fps=FPS,
                                  matte_every=3)
        rep = extras_gate.measure(out, episode=copy.deepcopy(ep))
    finally:
        mp.undo()
    return ep, r, out, rep


def test_render_writes_the_extras_sidecar(g12_render):
    _, r, out, _ = g12_render
    assert r["extras"] and Path(r["extras"]).exists() and Path(r["extras"]) == extras.sidecar_path(out)


def test_gate_insert_in_safe_box_with_the_right_frame_count(g12_render):
    ins = g12_render[3]["inserts"]
    assert ins["ok"] and len(ins["shots"]) == 1
    row = ins["shots"][0]
    assert row["drawn"] == row["n"] == round(row["n"])
    assert row["sequence_ok"] and row["in_safe_box"] and row["face_overlap"] <= .05
    assert row["src"] == ["native"]                    # Manim off: the app still renders the insert


def test_gate_physics_drawn_as_baked_and_deterministic(g12_render):
    ph = g12_render[3]["physics"]
    assert ph["ok"] and len(ph["shots"]) == 1
    row = ph["shots"][0]
    assert row["deterministic"] and len(set(row["rebake_hashes"])) == 1
    assert row["max_draw_err_px"] <= .05 and row["drawn"] == row["expected"] > 0
    assert row["landings"] and all(x["ok"] for x in row["landings"])
    assert row["sounds"] and all(x["ok"] is not False for x in row["sounds"])


def test_gate_fx_render(g12_render):
    f = g12_render[3]["fx"]
    assert f["ok"] and f["kinds"] == ["dust-cloud", "impact-star", "sparkles"]
    assert all(x["frames_drawn"] == x["frames_expected"] > 0 and x["matte_px"] > 0 for x in f["accents"])


def test_impact_makes_a_sound_on_its_frame(g12_render):
    from engine import sound
    plan = sound.load_plan(g12_render[2])
    kinds = {e.get("type") for e in plan["events"] if e.get("kind") == "foley"}
    assert "impact" in kinds


def test_format1_episode_has_no_extras(tmp_path):
    ep = _ep([{"id": "01_bunty", "speaker": "bunty", "dialogue": "x", "fx": [{"id": "rain"}]}], fmt=1)
    R = render.prepare(ep)
    assert not R.get("v2")
    assert extras.sound_events(R, 0, 1.0, FPS) == []
    assert inserts.frame_state(R, 0, .5, 1.0) is None
