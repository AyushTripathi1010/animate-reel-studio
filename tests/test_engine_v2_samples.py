"""Engine v2 G14 (S18) integration: the format-2 sample episodes (samples/v2/*.yaml), the synthetic test voice
(engine/synthvoice.py) and the G14 engine fixes the samples drove (held items in medium shots, framing through a
sit / stand, location grades, the lipsync drawing families, the direction checker's library-location info lines).

Rendering: three short samples render and must pass every automated checklist line by default (about 35 s);
REEL_TEST_V2_SAMPLES=all renders all seven (about 2 minutes; the proofs in videos/v2_proofs/G14 come from
`tools/v2_samples.py --out videos/v2_proofs/G14 --keys`).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from engine import (schema, shotlist, synthvoice, lipsync, lipsync_gate, locations, rig, framing,  # noqa: E402
                    direction_check as dc)
from engine.characters import load_character  # noqa: E402
import v2_samples  # noqa: E402

SAMPLES = sorted((ROOT / "samples" / "v2").glob("*.yaml"))
GENRES = {"comedy", "horror", "facts", "romance", "motivational", "kids"}
PERMANENT = {"bunty", "pappu", "sir", "principal", "riya", "mummy", "narrator", "dadi", "chintu", "arjun", "tommy",
             "chudail", "chanakya"}
DEFAULT_RENDER = ["classroom_hook", "comedy_test_scene", "motivation_short"]
RENDER = [p.stem for p in SAMPLES] if os.environ.get("REEL_TEST_V2_SAMPLES") == "all" else DEFAULT_RENDER


def _raw(p):
    return yaml.safe_load(p.read_text(encoding="utf-8"))


# ------------------------------------------------------------------ the sample set
def test_sample_set_covers_the_brief():
    stems = {p.stem for p in SAMPLES}
    assert {"comedy_test_scene", "classroom_hook", "horror_short", "facts_short", "romance_short",
            "motivation_short", "kids_short"} <= stems
    genres = {_raw(p).get("genre") for p in SAMPLES}
    assert GENRES <= genres, f"missing genres: {GENRES - genres}"


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_sample_is_schema_clean_format2_and_uses_permanent_cast(path):
    ep = _raw(path)
    assert ep["format"] == 2
    assert ep["id"].startswith("v2_")
    errs, warns = schema.check_episode(dict(ep))
    assert not errs, errs
    assert not warns, warns
    assert set(ep["characters"]) <= PERMANENT, "samples use the permanent cast only"
    # every reel marks its climax (skill: a beat of silence before the hit) and has at least 5 shots
    assert any((s.get("sound") or {}).get("climax") for s in ep["shots"])
    assert len(ep["shots"]) >= 5


@pytest.mark.parametrize("path", SAMPLES, ids=lambda p: p.stem)
def test_sample_shotlist_roundtrip(path):
    raw = _raw(path)
    text = shotlist.to_text(raw)
    ep, _ = shotlist.from_text(text)
    assert shotlist.to_text(ep) == text
    assert shotlist.semantic(ep) == shotlist.semantic(raw)


# ------------------------------------------------------------------ synthetic voice
def test_synthvoice_is_deterministic():
    a = synthvoice.line("Bunty... yeh meme mera hai?", "sir")
    b = synthvoice.line("Bunty... yeh meme mera hai?", "sir")
    assert a.dtype == np.float32 and len(a) > synthvoice.SR
    assert np.array_equal(a, b)
    assert float(np.abs(a).max()) <= .98


def test_synthvoice_pauses_and_voices():
    segs = synthvoice.segments("Haan, toh... chalo!")
    pauses = [d for k, d, _ in segs if k == "-"]
    assert any(abs(d - .18) < .02 for d in pauses), "comma pause"
    assert any(d >= .4 for d in pauses), "ellipsis pause"
    # different characters get different voices (age / gender / kind)
    assert synthvoice.voice_of("sir") != synthvoice.voice_of("chintu")
    assert synthvoice.voice_of("tommy") != synthvoice.voice_of("bunty")


@pytest.mark.parametrize("text,who", [("Kisko gaya?!", "bunty"), ("Aaj main nahi rukunga!", "arjun"),
                                      ("Arre beta... yeh sau nahi, das hai!", "dadi"),
                                      ("Matlab hum hamesha purana aasmaan dekhte hain?!", "chintu")])
def test_synthvoice_gives_at_least_three_mouth_shapes(text, who):
    a = synthvoice.line(text, who)
    L = lipsync.analyze(a, synthvoice.SR)
    s = lipsync.summary(L)
    assert s["shapes"] >= lipsync_gate.MIN_SHAPES, s


def test_synthvoice_write_episode(tmp_path):
    out = synthvoice.write_episode(ROOT / "samples" / "v2" / "classroom_hook.yaml", tmp_path)
    ep = _raw(ROOT / "samples" / "v2" / "classroom_hook.yaml")
    spoken = [s["id"] for s in ep["shots"] if s.get("speaker") and s.get("dialogue")]
    assert sorted(out) == sorted(spoken)
    assert all(Path(p).exists() and Path(p).stat().st_size > 1000 for p in out.values())


# ------------------------------------------------------------------ G14 engine fixes
def test_hold_up_only_for_small_items():
    assert rig.hold_up_ok("phone") and rig.hold_up_ok("cup") and rig.hold_up_ok(None)
    assert not rig.hold_up_ok("report-card") and not rig.hold_up_ok("paper")
    assert "hold-up" not in rig.GESTURES, "hold-up is engine-internal (medium shots), not an episode gesture"


def test_hold_up_raises_the_grip():
    C = rig.build(load_character("bunty"))
    p0 = rig.make_pose(C, gesture="hold", item="phone")
    p1 = rig.make_pose(C, gesture="hold-up", item="phone")
    y0 = max(h[1] for h in p0["hands"].values())
    y1 = max(h[1] for h in p1["hands"].values())
    assert y1 < y0 - 10, (y0, y1)


@pytest.mark.parametrize("g", ["dawn", "dusk", "golden", "cool"])
def test_documented_grades_are_known(g):
    assert locations.grade_known(g) and locations.grade_spec(g) is not None


def test_day_grade_means_no_grade():
    assert locations.grade_known("day") and locations.grade_spec("day") is None


def test_lipsync_drawing_families_cover_the_mood_mouths():
    fam = lipsync_gate.DRAWN_FAMILY
    for shape in rig.VIS_WIDE.values():
        assert fam.get(shape) == "wide"
    for shape in rig.VIS_SMALL.values():
        assert fam.get(shape) == "small"


def test_framing_samples_the_lean_of_a_sit_or_stand():
    assert all(0 < u < 1 for u in framing.ACTION_LEAN_U)
    assert framing.LINE_ZOOM_SIZES and "wide" not in framing.LINE_ZOOM_SIZES


def test_redrawn_locations_only_for_format2_library_locations():
    tel = {"format": 2, "locations": {"used": {"classroom": {"kind": "library"}, "old": {"kind": "legacy"}}}}
    assert dc._redrawn_locations(tel) == ["classroom"]
    assert dc._redrawn_locations(dict(tel, format=1)) == []


# ------------------------------------------------------------------ render + direction checklist
@pytest.fixture(scope="module")
def rendered(tmp_path_factory):
    out = tmp_path_factory.mktemp("v2_samples")
    return {stem: v2_samples.render_sample(ROOT / "samples" / "v2" / f"{stem}.yaml", out, strip=False)
            for stem in RENDER}


@pytest.mark.parametrize("stem", RENDER)
def test_sample_renders_and_passes_every_automated_checklist_line(rendered, stem):
    row = rendered[stem]
    assert not row["failures"], row["failures"]
    ck = row["checklist"]
    assert ck.pop("Watched") == "manual"
    assert set(ck.values()) == {"pass"}, ck
    assert 7.0 <= row["duration"] <= 25.0
