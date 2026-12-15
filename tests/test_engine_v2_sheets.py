"""Engine v2 G1: permanent characters.

characters/<id>.yaml is the single source of truth. Every character has a `v2:` block (full-body look), a model
sheet at characters/sheets/<id>.png (front, 3/4, side and six expressions) and an art-only golden at
tests/golden/sheets/<id>.png. The regression test re-renders each sheet from the YAML and compares it with the
golden, so an accidental change to the rig, the palette or a character file shows up here.
After an intended look change: `python -m engine.sheets` (sheets) and `python -m engine.sheets --golden`.
"""
import numpy as np
import pytest

from engine import ROOT, characters as chars, rig, sheets

IDS = chars.list_characters()
PERMANENT = ["arjun", "bunty", "chintu", "chudail", "dadi", "mummy", "narrator", "pappu", "principal", "riya",
             "sir", "tommy", "chanakya"]


def test_all_twelve_characters_present():
    assert set(PERMANENT) <= set(IDS)


@pytest.mark.parametrize("cid", PERMANENT)
def test_yaml_has_valid_v2_block(cid):
    d = chars.load_character(cid)
    assert isinstance(d.get("v2"), dict), f"{cid}: missing v2 block"
    assert chars.validate_character(d) == []
    assert chars.character_warnings(d) == []
    assert d["v2"].get("personality"), f"{cid}: v2 needs a personality line"


@pytest.mark.parametrize("cid", PERMANENT)
def test_model_sheet_exists(cid):
    from PIL import Image
    p = ROOT / "characters" / "sheets" / f"{cid}.png"
    assert p.exists(), f"run python -m engine.sheets {cid}"
    im = Image.open(p)
    assert im.size == (2400, 1560)


@pytest.mark.parametrize("cid", PERMANENT)
def test_sheet_matches_golden(cid):
    from PIL import Image
    want = np.asarray(Image.open(sheets.GOLDEN_DIR / f"{cid}.png").convert("RGB"))
    got = sheets.sheet_array(cid)
    assert want.shape == got.shape
    s = sheets.sheet_similarity(want, got)
    assert s >= .995, f"{cid}: sheet SSIM {s:.4f} < 0.995 (intended change? python -m engine.sheets --golden {cid})"


def test_sheet_has_views_and_expressions():
    assert [v[0] for v in sheets.VIEWS] == ["front", "3/4", "side"]
    assert list(rig.SHEET_EXPRESSIONS)[:6] == ["idle", "happy", "angry", "scared", "shocked", "smug"]


def _rgb(h):
    h = str(h).lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], float)


def _close(a, b, tol=48):
    return float(np.abs(_rgb(a) - _rgb(b)).max()) <= tol


def test_identity_kept_from_legacy_yaml():
    """The v2 look keeps each character's identity: hair colour, clothes colour (within a small tolerance: v2
    retunes shades for the flat style) and key accessories."""
    for cid in PERMANENT:
        d = chars.load_character(cid)
        C = rig.build(d)
        if d.get("kind", "human") != "human":
            continue
        legacy_hair = d.get("hair") if isinstance(d.get("hair"), dict) else {}
        if legacy_hair.get("color"):
            assert _close(C["hair_col"], legacy_hair["color"]), (cid, C["hair_col"], legacy_hair["color"])
        cl = d.get("clothes") if isinstance(d.get("clothes"), dict) else {}
        if cl.get("color"):
            assert _close(C["top_col"], cl["color"]), (cid, C["top_col"], cl["color"])
            if cl.get("style") in rig.TOPS:
                assert C["top"] == cl["style"], cid
        for a in chars._acc_list(d.get("accessories")):
            if a in ("bindi", "glasses", "moustache", "beard", "tie", "necklace", "earrings"):
                assert a in C["acc"], (cid, a)


def test_unknown_v2_values_are_reported():
    d = chars.load_character("bunty")
    bad = dict(d, v2=dict(d["v2"], hair={"style": "mohawk-x"}, top={"style": "tshirt", "color": "zz"}, wings=1))
    errs = chars.validate_character(bad)
    assert any("hair style" in e for e in errs)
    assert any("bad top color" in e for e in errs)
    assert any("unknown key 'wings'" in e for e in errs)


@pytest.mark.parametrize("change", [{"hair": {"style": "messy", "color": "1d1619"}}, {"face": {"shape": "round"}},
                                    {"accessories": ["glasses"]}, {"top": {"style": "tshirt", "color": "e8483a"}},
                                    {"height": .98}])
def test_sheet_regression_catches_look_changes(change):
    from PIL import Image
    d = chars.load_character("bunty")
    want = np.asarray(Image.open(sheets.GOLDEN_DIR / "bunty.png").convert("RGB"))
    got = sheets.sheet_array("bunty", d=dict(d, v2=dict(d["v2"], **change)))
    assert sheets.sheet_similarity(want, got) < .995, change
