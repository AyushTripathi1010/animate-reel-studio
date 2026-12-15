"""G9 gate: layered locations as data (S12) and colour (S15).

- every library location loads without warnings, renders, and passes the location gate (layers, fg blur and
  coverage, bg contrast below the mg, background life every second, must-show pieces, <= 5 hue families)
- a metro coach built ONLY from catalog pieces and a location built ONLY from three image layers both pass
- unknown location / piece / param / life / prop ids never crash: a neutral fallback is drawn and a warning given
- a new character defined only in YAML renders with no code change
- presets carry the skill section 10 mood palettes (facts and mythology included); per-beat grade; image safety caps
"""
import shutil
from pathlib import Path

import cairo
import numpy as np
import pytest
import yaml

from engine import ROOT, locations as L, location_gate as G, pieces as P, render, schema, presets, bg2
from engine import direction_check as dc
from loc_fixtures import make_image_location

LIBRARY = ["classroom", "home", "office", "street", "chai_tapri", "building_entrance", "hospital", "metro_platform",
           "metro_coach", "dark_corridor", "abandoned_house", "rooftop_sunrise", "track", "mountains",
           "temple_courtyard", "park", "kids_room", "hotel_reception"]


@pytest.fixture(autouse=True)
def _library_ctx():
    L.use(ROOT)
    yield
    L.use(ROOT)
    L.clear_caches()


def test_library_is_complete_and_clean():
    have = set(L.list_locations(ROOT))
    assert set(LIBRARY) <= have
    for lid in LIBRARY:
        loc = L.get(lid)
        assert loc and not loc["error"], lid
        assert L.warnings_for(lid) == [], (lid, L.warnings_for(lid))
        assert {"bg", "mg", "fg"} <= set(loc["layers"]), lid
        assert 1 <= len(loc["life"]) <= 3, lid
        assert loc["must_show"], lid
        assert 2 <= len(loc["details"]) <= 4, (lid, loc["details"])          # 2-4 story details (S12)


@pytest.mark.parametrize("lid", LIBRARY)
def test_location_gate(lid):
    r = G.measure(lid)
    bad = {k: c["value"] for k, c in r["checks"].items() if not c["ok"]}
    assert r["ok"], (lid, bad)
    assert r["checks"]["colours"]["value"]["families"] <= 5


def test_metro_coach_is_pieces_only_and_passes():
    loc = L.get("metro_coach")
    assert loc["kind"] == "pieces"
    assert all(not (Lr.get("image")) for Lr in loc["layers"].values())
    assert all(pc["piece"] in P.PIECES for Lr in loc["layers"].values() for pc in Lr["pieces"])
    r = G.measure("metro_coach")
    for k in ("layers", "contrast", "life", "fg"):
        assert r["checks"][k]["ok"], (k, r["checks"][k])
    types = {lf["type"] for lf in loc["life"]}
    assert {"window_scroll", "shake"} <= types


def test_image_only_location_passes(tmp_path):
    make_image_location(tmp_path)
    L.use(ROOT, tmp_path)
    L.clear_caches()
    loc = L.get("lake_dusk")
    assert loc["kind"] == "images" and loc["warnings"] == []
    r = G.measure("lake_dusk")
    for k in ("layers", "contrast", "life", "fg", "colours"):
        assert r["checks"][k]["ok"], (k, r["checks"][k])
    # palette snap: the processed bg plate is flat (few colours), the fg's chroma green is keyed out
    surf = L.image_surface(loc, "bg", L.palette(loc))
    a = np.frombuffer(surf.get_data(), np.uint8).reshape(surf.get_height(), -1, 4)[:, :surf.get_width()]
    assert len(np.unique(a.reshape(-1, 4), axis=0)) <= 8
    fg = L.image_surface(loc, "fg", L.palette(loc))
    f = np.frombuffer(fg.get_data(), np.uint8).reshape(fg.get_height(), -1, 4)[:, :fg.get_width()]
    green = (f[..., 1] > 200) & (f[..., 0] < 60) & (f[..., 2] < 60) & (f[..., 3] > 0)
    assert green.mean() < .001 and (f[..., 3] == 0).mean() > .5


def test_image_stand_in_when_an_image_is_bad(tmp_path):
    make_image_location(tmp_path)
    (tmp_path / "assets" / "locations" / "lake_dusk" / "mg.png").write_bytes(b"not a png at all")
    L.use(ROOT, tmp_path)
    L.clear_caches()
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 180, 320)
    c = cairo.Context(s); c.scale(.25, .25)
    assert L.draw_set(c, "lake_dusk", 1.0, 3.0)
    assert any("image lake_dusk/mg" in w for w in L.warnings_for("lake_dusk"))


def test_image_safety_caps(tmp_path):
    from PIL import Image
    big = tmp_path / "big.png"
    Image.new("RGB", (4097, 10)).save(big)
    with pytest.raises(ValueError):
        L.load_image_safe(big)
    gif = tmp_path / "a.gif"
    Image.new("RGB", (10, 10)).save(gif)
    with pytest.raises(ValueError):
        L.load_image_safe(gif)
    ok = tmp_path / "ok.png"
    im = Image.new("RGB", (10, 10), (1, 2, 3))
    im.save(ok, pnginfo=__import__("PIL.PngImagePlugin", fromlist=["PngInfo"]).PngInfo())
    arr = L.load_image_safe(ok)
    assert arr.shape == (10, 10, 4) and arr.dtype == np.uint8


def test_unknown_ids_fall_back_with_warnings(tmp_path):
    (tmp_path / "locations").mkdir()
    (tmp_path / "locations" / "weird_place.yaml").write_text(yaml.safe_dump({
        "location": 1, "id": "weird_place", "tags": ["indoor"],
        "layers": {"bg": {"pieces": [{"piece": "wall", "y": 820, "h": 760},
                                     {"piece": "spaceship_console", "name": "console", "x": 360, "y": 800, "w": 200, "h": 150},
                                     {"piece": "window", "params": {"view": "mars", "frobnicate": 3}}]}},
        "life": [{"type": "fan_spin", "target": "nothing_here"}, {"type": "lava_lamp"}]}))
    L.use(ROOT, tmp_path)
    L.clear_caches()
    w = " | ".join(L.warnings_for("weird_place"))
    for frag in ("spaceship_console", "mars", "frobnicate", "lava_lamp", "nothing_here"):
        assert frag in w, (frag, w)
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 180, 320)
    c = cairo.Context(s); c.scale(.25, .25)
    assert L.draw_set(c, "weird_place", 1.0, 3.0)                 # the unknown piece is a neutral block
    # a location without any bg layer draws its fallback; a missing id is None (callers fall back)
    (tmp_path / "locations" / "empty_place.yaml").write_text("location: 1\nid: empty_place\nfallback: home\n")
    L.clear_caches()
    assert L.draw_set(c, "empty_place", 1.0, 3.0)
    assert not L.draw_set(c, "no_such_place", 1.0, 3.0)
    # an unknown prop draws nothing and never raises; a pack prop yaml with held_like resolves
    from engine import props
    props.draw_prop(c, {"name": "flux_capacitor"}, 1.0, 3.0, {"flat": True, "cast": {}, "figs": {}})


def _ep(shots, **kw):
    ep = {"format": 2, "id": "g9_t", "title": "t", "genre": "comedy", "characters": ["bunty", "riya"],
          "captions": False, "shots": shots}
    ep.update(kw)
    return ep


def test_unknown_location_in_episode_is_a_warning_and_renders():
    ep = _ep([{"id": "01_bunty", "speaker": "bunty", "dialogue": "Yeh kahan aa gaye?", "location": "moon_base",
               "size": "wide", "cast": [{"who": "bunty", "mood": "shock"}]}])
    errs, warns = schema.check_episode(schema.normalize_episode(ep, ROOT))
    assert errs == [] and any("moon_base" in w for w in warns)
    R = render.prepare(ep)
    assert any("moon_base" in w for w in R["loc_warnings"])
    s, _ = render.preview_frame(R, 0)
    assert s.get_width() == 1080


def test_v1_still_rejects_unknown_backgrounds():
    ep = _ep([{"id": "01_bunty", "speaker": "bunty", "dialogue": "x", "background": "moon_base", "type": "close-up",
               "cast": [{"who": "bunty"}]}], format=1)
    errs, _ = schema.check_episode(schema.normalize_episode(ep, ROOT))
    assert any("moon_base" in e for e in errs)


def test_new_yaml_only_character_renders(tmp_path):
    (tmp_path / "characters").mkdir()
    (tmp_path / "characters" / "meera_t.yaml").write_text(yaml.safe_dump({
        "id": "meera_t", "name": "Meera", "kind": "human", "age": "young", "gender": "female",
        "voice": {"speaker": "Hindi (Female)", "locked": False},
        "v2": {"height": .94, "build": "slim", "skin": "c98c5e", "face": {"shape": "oval"},
               "hair": {"style": "bun", "color": "1b1214"}, "top": {"style": "saree", "color": "e0782a"},
               "bottom": {"style": "saree"}, "shoes": {"style": "sandals", "color": "7a4a2a"},
               "accessories": ["bindi", "tilak"]}}))
    ep = _ep([{"id": "01_meera_t", "speaker": "meera_t", "dialogue": "Shaanti se suno.", "location": "temple_courtyard",
               "size": "wide", "cast": [{"who": "meera_t", "gesture": "namaste"}]}], characters=["meera_t"])
    p = tmp_path / "ep.yaml"
    p.write_text(yaml.safe_dump(ep, allow_unicode=True))
    errs, _ = schema.check_episode(schema.load_episode(p))
    assert errs == []
    R = render.prepare(p)
    s, _ = render.preview_frame(R, 0)
    legend = {}
    from engine import shots
    lab = shots.matte_frame(R, 0, 1.0, 2.0, 0.0, 270, 480, legend)
    key = next(k for k in legend if k.startswith("char:meera_t"))
    assert (lab == legend[key]).sum() > 500


def test_classroom_and_home_keep_their_set_invariants():
    assert bg2.stand_line("classroom") == 845.0 and bg2.stand_line("home") == 800.0
    ids = {p["id"] for p in bg2.set_pieces("home")}
    assert {"fan0", "fan1", "fan2", "lota"} <= ids
    assert {ln["id"] for ln in bg2.set_lines("classroom")} == {"cornice", "dado", "skirting"}
    for d in ("clock", "board", "window", "teacher-desk", "chai"):
        assert bg2.detail_box("classroom", d) is not None, d
    for d in ("clock", "photo", "calendar", "window", "sofa", "plant"):
        assert bg2.detail_box("home", d) is not None, d


def test_yaml_ports_match_the_hand_drawn_kit():
    from engine.metrics import ssim
    for name in ("classroom", "home"):
        out = []
        for kit in (True, False):
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 270, 480)
            c = cairo.Context(s); c.scale(.375, .375)
            bg2.draw(c, name, 1.3, 3.0, {}, None, None, None, kit=kit)
            s.flush()
            a = np.frombuffer(s.get_data(), np.uint8).reshape(480, -1, 4)[:, :270, :3]
            out.append(a.mean(-1))
        assert ssim(out[0], out[1]) > .8, name


def test_presets_carry_mood_palettes_and_new_genres():
    for g in presets.list_presets():
        mp = (presets.load_preset(g).get("direction") or {}).get("mood_palette")
        assert mp and {"background", "main", "accent"} <= set(mp), g
    assert {"facts", "mythology"} <= set(presets.list_presets())
    assert presets.load_preset("facts")["direction"]["mood_palette"]["background"] == "10243e"
    assert presets.load_preset("mythology")["backgrounds"]["default"] == "temple_courtyard"


def test_mood_palette_recolours_a_location():
    L.use(ROOT, None, presets.load_preset("horror"))
    loc = L.get("office")
    assert L.mood_roles()["wall"] == "0e1424"
    L.use(ROOT, None, presets.load_preset("comedy"))
    assert L.palette(loc)["wall"] == "dfe6ea"            # the location's own palette wins (mood_blend 0)


def test_grade_tints_the_frame_flat():
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 40, 40)
    c = cairo.Context(s); c.set_source_rgb(.5, .5, .5); c.paint()
    sp = L.apply_grade(s, "horror")
    assert sp and sp["color"] == "3a4a5e"
    a = np.frombuffer(s.get_data(), np.uint8).reshape(40, -1, 4)[:, :40]
    assert len(np.unique(a.reshape(-1, 4), axis=0)) == 1          # one flat tint, no gradient
    assert L.grade_spec("none") is None and L.grade_spec({"color": "ff0000", "amount": .9})["amount"] == .6
    assert not L.grade_known("sparkly")


def test_background_life_moves_every_second_in_telemetry():
    ep = _ep([{"id": "01_bunty", "speaker": "bunty", "dialogue": "Fan chal raha hai.", "location": "classroom",
               "size": "wide", "cast": [{"who": "bunty"}], "min_seconds": 2.0}])
    tel = dc.dry_telemetry(ep, durs=[2.0])
    lr = [fr["loc"] for fr in tel["frames"] if fr.get("loc")]
    assert lr and lr[0]["id"] == "classroom"
    assert len({tuple(x["v"] for x in r["life"]) for r in lr[:31]}) > 10
    assert "board" in lr[0]["boxes"]
    item = dc.check_layers(tel, {})
    assert item["status"] == "pass", item


def test_background_people_and_hold_rail():
    ep = _ep([{"id": "01_riya", "speaker": "riya", "dialogue": "Pakad ke raho.", "location": "metro_coach",
               "size": "wide", "background_people": {"kind": "commuters", "count": 6},
               "cast": [{"who": "riya", "gesture": "hold-rail"}]}])
    errs, _ = schema.check_episode(schema.normalize_episode(ep, ROOT))
    assert errs == []
    R = render.prepare(ep)
    assert R["shots"][0]["bg"]["people"]["kind"] == "commuters"
    tel = {}
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 270, 480)
    render.draw_full_frame(s, R, 0, 1.0, 2.0, 0.0, 0, tel)
    ch = tel["chars"][0]
    hands = ch["hands"]
    assert min(h[1] for h in hands) < ch["face"][1], hands          # a hand above the head: holding the rail


def test_seat_chair_draws_no_chair():
    from engine import contact
    assert "seat" in contact.CHAIRS
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 20, 20)
    contact.draw_chair(cairo.Context(s), {"chair": {"kind": "seat"}}, 3.0)
    assert not np.frombuffer(s.get_data(), np.uint8).any()


def test_catalog_metadata_for_the_importer():
    assert {"wall", "seat_row", "handrail", "crowd", "window", "vehicle"} <= set(P.PIECES)
    for pid, m in P.PIECES.items():
        assert {"family", "params", "seat", "full_width", "status"} <= set(m), pid
    from app.api import pack_vocab
    voc = pack_vocab.Vocab() if hasattr(pack_vocab, "Vocab") else None
    if voc is not None:
        assert voc.pieces_ready


# ------------------------------------------------------------------ G9 fixes: grips, image plates through a camera
def _set_only(R, si, t, d, w=540, h=960):
    """The set layers (bg + floor) of a frame through the shot's real camera, no cast: BGRA array."""
    from engine import framing
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(s); c.scale(w / 720, w / 720)
    _, layers, _ = framing.build_scene(c, R, si, t, d, 0.0)
    for kind, _k, fn in layers:
        if kind == "bg":
            fn(c)
    s.flush()
    return np.frombuffer(s.get_data(), np.uint8).reshape(h, -1, 4)[:, :w].copy()


def test_hold_rail_fists_close_on_the_coach_straps():
    """Skill checklist 'do hands and objects actually touch?': every hold-rail fist is ON a strap: a set strap's
    ring (pulled towards the hand, drawn there by the set) or an own strap hanging from the rail; never in the air."""
    ep = _ep([{"id": "01_bunty", "speaker": "bunty", "dialogue": "Pakad ke khade raho!", "location": "metro_coach",
               "size": "wide", "cast": [{"who": "bunty", "gesture": "hold-rail"}, {"who": "riya", "gesture": "hold-rail"}],
               "min_seconds": 2.8}])
    R = render.prepare(ep)
    d = render.preview_lengths(R)[0]
    kinds = set()
    for u in (.02, .3, .6, .95):
        tel = {}
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 540, 960)
        render.draw_full_frame(s, R, 0, d * u, d, 0.0, 0, tel)
        grips = [c for c in tel.get("contacts", []) if c["type"] == "held" and c.get("item") in
                 ("strap", "own-strap", "rail")]
        assert {c["who"][0] for c in grips} == {"bunty", "riya"}, grips
        for c in grips:
            kinds.add(c["item"])
            assert c["grips"][0]["d"] <= 1.0, c
        # pixels: a set strap's ring is really drawn where the fist closes (set-only render, no cast)
        a = _set_only(R, 0, d * u, d)
        for c in grips:
            if c["item"] != "strap":
                continue
            x, y = c["grips"][0]["grip"]
            yy, xx = np.mgrid[0:960, 0:540]
            disc = (xx - x) ** 2 + (yy - y) ** 2 <= 14 ** 2
            ring = (a[..., 0] > 225) & (a[..., 1] > 225) & (a[..., 2] > 225)
            assert (ring & disc).sum() >= 20, (u, c)
    assert "strap" in kinds
    # the contact gate counts them like any held object (<= GRIP_TOL px)
    tel = dc.dry_telemetry(ep, durs=[d])
    item = dc.check_contact(tel, {})
    assert item["status"] in ("pass", "info") and item["status"] != "fail", item


def test_hold_rail_grip_rules():
    """Unit rules of rig.hold_rail_grip: a ring in reach is gripped (pulled at most STRAP_PULL), a ring on the head
    is not, nothing in reach -> an own strap from the rail that replaces the set strap nearest the fist."""
    from engine import rig
    from engine import characters as chars_mod
    C = rig.build(chars_mod.load_character("riya", ROOT))
    pose = rig.make_pose(C, gesture="none")
    J = rig.solve(C, pose)
    U = C["upper"] + C["fore"]
    sh = J["sh"]["L"]
    # a strap whose ring hangs just beside the natural overhead reach
    ring_y = sh[1] - U * .85
    strap = ("strap", sh[0] + U * .15, ring_y - 200.0, 200.0, 0.0, "s0", 0.0)
    bar = ("bar", -2000.0, ring_y - 200.0, 2000.0, ring_y - 200.0)
    k, pt, own, grab = rig.hold_rail_grip(C, J, {"feats": (strap, bar), "top": -5000.0}, "L", "R", 1, 0.0)
    assert own is None and grab[0] == "s0" and abs(grab[1]) <= rig.STRAP_PULL + 1e-9
    ring = (strap[1] - strap[3] * np.sin(grab[1]), strap[2] + strap[3] * np.cos(grab[1]))
    assert np.hypot(pt[0] - ring[0], pt[1] - ring[1]) < 1e-6
    # out of reach (rail far above): an own strap from the rail, the nearest set strap is replaced
    hi = ("strap", sh[0], sh[1] - U * 3, 100.0, 0.0, "s1", 0.0)
    bar2 = ("bar", -2000.0, sh[1] - U * 3, 2000.0, sh[1] - U * 3)
    k, pt, own, grab = rig.hold_rail_grip(C, J, {"feats": (hi, bar2), "top": -5000.0}, "L", "R", 1, 0.0)
    assert own is not None and abs(own["top"] - bar2[2]) < 1e-6 and grab == ("s1", None)
    # a ring right on the head is never gripped
    hx, hy = J["head"]
    onhead = ("strap", hx, hy - C["head_ry"] * .5 - 100.0, 100.0, 0.0, "s2", 0.0)
    k, pt, own, grab = rig.hold_rail_grip(C, J, {"feats": (onhead,), "top": -5000.0}, "L", "R", 1, 0.0)
    assert grab is None or grab[1] is None
    # no fixtures at all (a park): the fist still holds a strap hanging from above the frame
    k, pt, own, grab = rig.hold_rail_grip(C, J, {"feats": (), "top": -5000.0}, "L", "R", 1, 0.0)
    assert own is not None and own["top"] == -5000.0


def test_image_location_through_a_real_shot_camera(tmp_path):
    """The image plates are cover-fitted to what a real wide two-shot camera sees: no stretched edge pixels, no
    plate edge cutting a tree. The gate's camera check measures it, and it catches the old design-frame-only fit."""
    make_image_location(tmp_path)
    L.use(ROOT, tmp_path)
    L.clear_caches()
    r = G.camera_check("lake_dusk")
    assert r["ok"], r
    assert r["value"]["plate_cover"] == {"bg": 1.0, "mg": 1.0} and r["value"]["bg_uncovered"] == 0.0
    assert G.measure("lake_dusk")["checks"]["camera"]["ok"]
    orig = L.image_fit
    try:
        L.image_fit = lambda loc, pal, view=None: orig(loc, pal, None)        # the old fit: design frame only
        bad = G.camera_check("lake_dusk")
    finally:
        L.image_fit = orig
    assert not bad["ok"] and bad["value"]["bg_uncovered"] > .05, bad
    # the fit is one factor per shot for both plates (registered), anchored on the stand line
    loc = L.get("lake_dusk")
    f1, a1, _ = L.image_fit(loc, L.palette(loc), (-100.0, -50.0, 820.0, 1330.0))
    f0, a0, _ = L.image_fit(loc, L.palette(loc), None)
    assert f0 == 1.0 and f1 > 1.0 and a1 == a0 == (360.0, 960.0)


def test_unknown_life_params_warn():
    raw = {"location": 1, "id": "tst_life", "layers": {"bg": {"pieces": [{"piece": "sky"}]}},
           "life": [{"type": "birds", "count": 5, "bogus_param": 3}, {"type": "window_scroll", "dir": "up"},
                    {"type": "shake", "amount": "lots"}]}
    loc = L.parse(raw, "tst_life")
    w = " | ".join(loc["warnings"])
    assert "param 'bogus_param' is not used" in w and "dir 'up'" in w and "amount 'lots' is not a number" in w
    assert loc["life"] == [{"type": "birds", "count": 5}, {"type": "window_scroll"}, {"type": "shake"}]
