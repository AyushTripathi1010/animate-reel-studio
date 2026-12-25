"""IMPROVEMENTS.md S3: the craft camera (craft_version 2 on format 2 only): eased slow moves, idle drift on static
shots (off on a scare and the shot before it), pushes aimed at the focus face with the eye line kept 30-40 % from the
top, and the auto-shotter's no-repeated-move rule. Without the key every curve is today's (old reels render
bit-identically: tests/test_engine_v2_samples.py and the golden check)."""
from __future__ import annotations

import math
import os
import sys

import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from pack_fixtures import real_client, real_root  # noqa: E402,F401

from engine import W, camera as C, framing as F, presets as P  # noqa: E402


def _R(craft=True, v2=True, genre="comedy", shots=None):
    ep = {"format": 2, "genre": genre, "shots": shots or [{"id": "a"}, {"id": "b"}, {"id": "c"}]}
    if craft:
        ep["craft_version"] = 2
    return {"ep": ep, "preset": P.load_preset(genre), "shots": ep["shots"], "v2": v2}


def test_no_craft_means_todays_curves():
    for R in (_R(craft=False), _R(v2=False)):
        assert C.craft(R, 0) == {}
    sp = C.parse({"move": "slow-push", "amount": .08})
    assert C.with_craft(sp, {}) is sp
    for t in (0.0, .5, 1.0, 1.7, 2.0):
        assert C.state(sp, t, 2.0)[0] == pytest.approx(1 + .08 * t / 2.0)
    assert C.state(C.parse("static"), 1.0, 2.0) == (1.0, 0.0, 0.0, 0.0, 0.0)


def test_slow_moves_settle_instead_of_a_linear_creep():
    cr = C.craft(_R(), 0)
    assert cr["ease"] and cr["aim"]
    push = C.with_craft(C.parse({"move": "slow-push", "amount": .08}), cr)
    assert push["ease"] == "settle" and push["aim"]
    z = [C.state(push, t, 3.0)[0] for t in [i / 30 for i in range(91)]]
    v = [b - a for a, b in zip(z, z[1:])]
    lin = .08 / 90
    assert v[0] == pytest.approx(lin * math.pi / 2, rel=.02)    # already moving on the cut (frame 1 of a hook)
    assert v[-1] < .03 * lin                                   # lands at rest
    assert all(b <= a + 1e-12 for a, b in zip(v, v[1:]))       # only slows down
    assert z[0] == pytest.approx(1.0) and z[-1] == pytest.approx(1.08)
    pull = C.with_craft(C.parse("pull-out"), cr)
    assert pull["ease"] == "settle"
    zp = [C.state(pull, t, 3.0)[0] for t in [i / 30 for i in range(91)]]
    vp = [a - b for a, b in zip(zp, zp[1:])]
    assert vp[0] > 1.5 * (.1 / 90) and vp[-1] < .03 * (.1 / 90)
    assert zp[0] == pytest.approx(1.1) and zp[-1] == pytest.approx(1.0)
    # timed moves keep their own curves
    pin = C.with_craft(C.parse("punch-in"), cr)
    assert "ease" not in pin and pin["aim"]
    assert C.state(pin, 1.0, 2.0) == C.state(C.parse("punch-in"), 1.0, 2.0)


def test_static_drift_is_small_slow_and_on_the_accent_channel():
    cr = C.craft(_R(genre="comedy"), 0)
    amp = 3 * W / 1080.0                                    # comedy drift_px 3
    assert cr["drift"] == pytest.approx(amp, abs=1e-4)
    sp = C.with_craft(C.parse("static"), cr)
    xs, ys, prev = [], [], None
    for i in range(150):
        z, dx, dy, sx, sy = C.state(sp, i / 30, 5.0)
        assert (z, dx, dy) == (1.0, 0.0, 0.0)               # never a main move (camera gate: n <= 1)
        xs.append(sx)
        ys.append(sy)
        if prev:
            assert math.hypot(sx - prev[0], sy - prev[1]) < .15     # slow: well under 0.2 px a frame at 1080
        prev = (sx, sy)
    assert max(map(abs, xs)) <= amp + 1e-9 and max(map(abs, ys)) <= .6 * amp + 1e-9
    assert max(xs) - min(xs) > .5 * amp                    # it does move
    assert C.state(sp, 1.234, 5.0) == C.state(sp, 1.234, 5.0)   # deterministic (render workers agree)
    assert C.reach(sp) == (1.0, pytest.approx(amp), pytest.approx(.6 * amp))
    assert C.reach(sp, with_drift=False) == (1.0, 0.0, 0.0)
    # moving cameras do not drift
    assert "drift" not in C.with_craft(C.parse("slow-push"), cr)


def test_drift_is_off_on_a_scare_and_the_shot_before_it():
    shots = [{"id": "a"}, {"id": "b"}, {"id": "c", "beat": "scare"}, {"id": "d"}]
    R = _R(genre="horror", shots=shots)
    assert [C.craft(R, i)["drift"] > 0 for i in range(4)] == [True, False, False, True]


def test_genre_drift_follows_the_preset():
    R = _R(genre="mythology")
    assert C.craft(R, 0)["drift"] == pytest.approx(2 * W / 1080.0, abs=1e-4)


@pytest.mark.parametrize("d", [1.0, 1.27, 2.1, 3.0, 5.0, 9.0])
def test_a_short_static_shot_still_drifts_the_whole_amplitude(d):
    amp = 2 * W / 1080.0                                    # 2 px at 1080 (mythology, horror)
    for seed in range(40):
        sp = C.with_craft(C.parse("static"), {"drift": amp, "seed": seed})
        st = [C.state(sp, i / 30, d) for i in range(int(round(d * 30)) + 1)]
        xs, ys = [x[3] for x in st], [x[4] for x in st]
        assert max(xs) - min(xs) >= .97 * amp               # drift_px sideways inside the shot, however short
        assert max(map(abs, xs)) <= amp + 1e-9 and max(map(abs, ys)) <= .6 * amp + 1e-9
        assert all(math.hypot(b[3] - a[3], b[4] - a[4]) < .15 for a, b in zip(st, st[1:]))   # still slow
        if C._drift_sweep(seed, d) is None:                 # long enough: the slow sines, as before
            assert C.state(sp, .5, d)[3] == pytest.approx(amp * C._drift_sines(seed, .5)[0])


def _aimed_ends(stem):
    """Key-on preview render of a v2 sample: for every aimed move, the drawn frame at the zoomed end of the move
    (a push's last frame, a pull-out's first): the subject's eye line (share of H) and whether every focus face
    is inside the safe box on that frame and on the rest frame."""
    import cairo
    from engine import render, telemetry as T
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "samples" / "v2" / f"{stem}.yaml"
    ep = yaml.safe_load(src.read_text(encoding="utf-8"))
    ep["craft_version"] = 2
    ep["_dir"] = str(src.parent)
    R = render.prepare(ep)
    durs = render.preview_lengths(R)
    spec = R["out"]
    sb = [v * k for v, k in zip(T.SAFE_BOX_FRAC, (spec.width, spec.height) * 2)]
    out = []
    for si, d in enumerate(durs):
        last = d - 1.0 / spec.fps
        recs = {}
        for t in (0.0, last):
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, spec.width, spec.height)
            tel = {}
            render.draw_full_frame(surf, R, si, t, d, .3, int(t * spec.fps), tel)
            recs[t] = tel
        cam = recs[0.0].get("cam") or {}
        if not cam.get("aim"):
            continue
        foc = cam["focus"]
        zoomed = 0.0 if cam.get("move") == "pull-out" else last
        eye, safe = None, True
        for t, tel in recs.items():
            for c in tel.get("chars") or []:
                if c["id"] in foc:
                    f = c["face"]
                    safe &= f[0] >= sb[0] - 1 and f[1] >= sb[1] - 1 and f[2] <= sb[2] + 1 and f[3] <= sb[3] + 1
                    if t == zoomed and c["id"] == foc[0]:
                        eye = (c["eyes"][1] + c["eyes"][3]) / 2 / spec.height
        out.append((R["shots"][si]["id"], cam["size"], eye, safe, cam["aim"]))
    return out


AIM_ALLOW = {}      # (sample, shot id) -> reason: aimed moves allowed to end outside the band (none today)


@pytest.mark.parametrize("stem", ["horror_short", "motivation_short", "comedy_test_scene", "kids_short",
                                  "romance_short", "facts_short", "classroom_hook", "chanakya_twin_hi"])
def test_aimed_moves_end_with_the_eye_line_in_the_band_and_the_face_safe(stem):
    ends = _aimed_ends(stem)
    assert ends, "the sample has aimed moves"
    for sid, size, eye, safe, aim in ends:
        assert size not in F.AIM_SKIP
        assert safe, (stem, sid)                            # the safe box always wins
        assert F.AIM_PULL_MIN <= aim["pull"] <= 1.0, (stem, sid, aim)       # at most 15 % wider than written
        if (stem, sid) in AIM_ALLOW:
            continue
        assert eye is not None and .30 <= eye <= .40, (stem, sid, size, eye, aim)
        assert .30 <= aim["eye"] <= .40, (stem, sid, aim)


def _first_frame_cams(stem):
    """{shot id: camera telemetry of the first frame} of a key-on preview render of a v2 sample."""
    import cairo
    from engine import render
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "samples" / "v2" / f"{stem}.yaml"
    ep = yaml.safe_load(src.read_text(encoding="utf-8"))
    ep["craft_version"] = 2
    ep["_dir"] = str(src.parent)
    R = render.prepare(ep)
    spec = R["out"]
    out = {}
    for si, d in enumerate(render.preview_lengths(R)):
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, spec.width, spec.height)
        tel = {}
        render.draw_full_frame(surf, R, si, 0.0, d, .3, 0, tel)
        out[R["shots"][si]["id"]] = tel.get("cam") or {}
    return out


def test_full_shot_pushes_keep_the_framing_centre_and_rest_frame(monkeypatch):
    """A full shot frames the whole figure: its eyes sit near the top fifth of a 9:16 frame by nature, so its push
    is not aimed (AIM_SKIP) and its rest frame is not pulled back to chase the eye line: it is solved exactly as
    with no aim at all (chanakya_twin_hi 04 and 05 are written full slow-pushes; 02 is a static full shot)."""
    on = _first_frame_cams("chanakya_twin_hi")
    monkeypatch.setattr(F, "AIM_SKIP", tuple(F.SIZES))                  # every aim off
    off = _first_frame_cams("chanakya_twin_hi")
    pushes = [sid for sid, c in on.items() if c.get("size") == "full" and c.get("move") not in (None, "static")]
    assert {"04_chanakya", "05_chanakya"} <= set(pushes)
    for sid in pushes:
        assert "aim" not in on[sid], (sid, on[sid].get("aim"))
        for k in ("mag", "zoom", "mv", "move_fit"):
            assert on[sid].get(k) == off[sid].get(k), (sid, k)
    assert on["01_chanakya"]["aim"]["aimed"] and not off["01_chanakya"].get("aim")    # the close-up still aims


def _cam(Q=(360.0, 700.0)):
    return F.Cam(F=1.0, dolly=0.0, O=(0.0, 0.0), A=(0.0, 0.0), roll=0.0, vp=(0.0, 0.0, 720.0, 1280.0), Q=Q,
                 keystone=None)


@pytest.mark.parametrize("eyes_y,target", [(450.0, 450.0), (300.0, 396.8), (600.0, 499.2)])
def test_aimed_push_keeps_the_face_centre_and_lands_the_eye_line_in_the_band(eyes_y, target):
    face = (300.0, eyes_y - 60, 420.0, eyes_y + 80)
    foc = [{"face": face, "eyes": (320.0, eyes_y - 10, 400.0, eyes_y + 10), "lam": 1.0}]
    S = (36.0, 100.0, 684.0, 1150.0)
    z = 1.08
    cam = _cam()
    q = F._aim_centre(cam, foc, "close-up", z, 0.0, 0.0, [(face, 1.0)], S)
    assert q is not None
    assert q[0] == pytest.approx(360.0)                      # the face's centre x stays put
    end = q[1] + (eyes_y - q[1]) * z
    assert cam.aim_eye == pytest.approx(end / 1280.0)        # the planned end-of-move eye line
    assert F.aim_miss(cam) == pytest.approx(0.0 if 396.8 <= eyes_y <= 499.2 else
                                            abs(end - target) / 1280.0, abs=1e-9)
    if 396.8 <= eyes_y <= 499.2:
        assert end == pytest.approx(eyes_y)                 # resting in the aim band (30-40 % less 1 %): still
    else:
        # an accepted aim moves the eye line towards the band (the centre stays inside the frame)
        assert abs(end - target) < abs(eyes_y - target)
        assert 0.0 <= q[1] <= 1280.0


def test_aimed_push_backs_off_towards_the_solver_centre_when_unsafe():
    face = (560.0, 380.0, 680.0, 520.0)                      # near the safe box's right edge
    foc = [{"face": face, "eyes": (580.0, 440.0, 660.0, 460.0), "lam": 1.0}]
    S = (36.0, 100.0, 684.0, 1150.0)
    Q = (300.0, 450.0)
    q = F._aim_centre(_cam(Q), foc, "close-up", 1.2, 0.0, 0.0, [(face, 1.0)], S)
    # zooming about the face would keep it safe; the result is never less safe than the solver's own centre
    for qq in ([q] if q else []):
        right = qq[0] + (face[2] - qq[0]) * 1.2
        assert right <= S[2] + .5 or right <= Q[0] + (face[2] - Q[0]) * 1.2 + .5


def test_no_aim_for_a_still_camera():
    foc = [{"face": (300, 300, 420, 440), "eyes": (320, 360, 400, 380), "lam": 1.0}]
    assert F._aim_centre(_cam(), foc, "close-up", 1.0, 0.0, 0.0, [], (0, 0, 720, 1280)) is None


# ------------------------------------------------------------------ the auto-shotter's no-repeated-move rule
def test_vary_camera_only_changes_a_repeat():
    from app.api import pack_reel as PR
    prev = {"camera": {"move": "push-in", "amount": .08}}
    p = {"camera": {"move": "push-in", "amount": .06}}
    PR.vary_camera(p, prev)
    assert p["camera"] == {"move": "pull-out", "amount": .06} and p["_cam_was"] == {"move": "push-in", "amount": .06}
    p = {"camera": {"move": "punch-in"}}
    PR.vary_camera(p, {"camera": "punch-in"})
    assert "camera" not in p and p["_cam_was"] == {"move": "punch-in"}
    p = {"camera": "shake"}
    PR.vary_camera(p, {"camera": "shake"})
    assert p["camera"] == {"move": "punch-in"} and p["_cam_was"] == "shake"
    for prev in (None, {}, {"camera": "static"}, {"camera": "shake"}, {"camera": "pull-out"}):
        p = {"camera": {"move": "push-in", "amount": .06}}
        PR.vary_camera(p, prev)
        assert p == {"camera": {"move": "push-in", "amount": .06}}


LONG = ("lines:\n"
        "  - {speaker: arjun, text: \"Raat ke teen baje corridor mein koi mera naam le raha tha, dheere se\"}\n"
        "  - {speaker: arjun, text: \"Maine socha shayad Riya hai, par uska message aaya ki woh ghar pe hai\"}\n"
        "  - {speaker: arjun, text: \"Toh phir corridor ke us andhere kone mein kaun khada tha mere peeche\"}\n")


def _horror(reel_id):
    return ("%% REELPACK BEGIN v3 %%\n%% FILE: pack.yaml %%\nreelpack: 3\npack_id: cam_pack\ntitle: \"Cam\"\n"
            "genre: horror\nlanguage: hinglish\nreels: [main]\n%% FILE: reels/main.yaml %%\nkey: main\n"
            f"id: {reel_id}\n" + LONG + "\n%% REELPACK END %%\n")


def _moves(path):
    return [C.parse(s.get("camera")).get("move") for s in yaml.safe_load(path.read_text())["shots"]
            if s.get("speaker")]


def test_auto_shotter_never_repeats_a_move_and_an_old_reel_keeps_its_cameras(real_root):
    from app.api import pack_apply, pack_v3
    out = pack_apply.apply(pack_v3.submit_text(_horror("cam_new"))["pending_id"])
    ep = out["episodes"][0]
    path = real_root / "episodes" / f"{ep}.yaml"
    mv = _moves(path)
    assert mv == ["push-in", "pull-out", "push-in"], mv
    shots = yaml.safe_load(path.read_text())["shots"]
    assert all(C.family(a.get("camera")) != C.family(b.get("camera")) or C.family(a.get("camera")) == "static"
               for a, b in zip(shots, shots[1:]))
    # a reel kept on craft 1 (imported before the key): re-importing keeps the planner's cameras as they were
    d = yaml.safe_load(path.read_text())
    d.pop("craft_version")
    path.write_text(yaml.safe_dump(d, sort_keys=False, allow_unicode=True), encoding="utf-8")
    upd = pack_v3.submit_text(_horror("cam_new"))
    assert pack_apply.apply(upd["pending_id"], mode="update")["episodes"] == [ep]
    d = yaml.safe_load(path.read_text())
    assert "craft_version" not in d
    assert _moves(path) == ["push-in", "push-in", "push-in"]


def test_preset_default_move_never_repeats_with_the_key_only():
    from engine import schema
    base = {"format": 2, "id": "x", "genre": "horror", "characters": ["arjun"],
            "shots": [{"id": "s1", "size": "close-up"}, {"id": "s2", "size": "close-up"},
                      {"id": "s3", "size": "close-up", "camera": "punch-in"}, {"id": "s4", "size": "close-up"},
                      {"id": "s5", "size": "close-up", "camera": {"move": "slow-zoom"}},
                      {"id": "s6", "size": "close-up"}]}

    def moves(ep):
        return [C.parse(s["camera"])["move"] for s in schema.normalize_episode(ep)["shots"]]
    assert moves(base) == ["slow-zoom", "slow-zoom", "punch-in", "slow-zoom", "slow-zoom", "slow-zoom"]
    assert moves(dict(base, craft_version=2)) == ["slow-zoom", "pull-out", "punch-in", "slow-zoom", "slow-zoom",
                                                  "pull-out"]
    assert moves(dict(base, format=1, craft_version=2))[:2] == ["slow-zoom", "slow-zoom"]   # format 1: as before
    # the slow zoom-ins are one kind: a default slow zoom after a written slow push becomes the gentle pull-out
    ep = dict(base, craft_version=2, shots=[{"id": "a", "size": "close-up", "camera": "slow-push"},
                                            {"id": "b", "size": "close-up"}])
    assert moves(ep) == ["slow-push", "pull-out"]
    assert C.family("pan-left") == C.family({"move": "pan"}) == "pan" and C.family("punch-in") == "punch-in"


def test_direction_report_lists_the_aim_of_an_aimed_move(monkeypatch):
    """The shot sizes check shows each aimed move's plan (eye line, pull, aimed): a move whose centre fell back to
    the framing's (aimed False) and whose eye line the widening and shortening alone land reads as such."""
    from engine import direction_check as DC
    monkeypatch.setattr(DC, "size_metrics", lambda tel, sh, fr: (True, {}, {}))
    aim = {"eye": .3949, "pull": .88, "aimed": False}
    fit = {"move": "slow-zoom", "asked": .06, "used": .024, "share": .4}
    tel = {"shots": [{"id": "a", "size": "close-up", "framing": "camera", "start_frame": 0, "frames": 2},
                     {"id": "b", "size": "full", "framing": "camera", "start_frame": 2, "frames": 2}],
           "frames": [{"cam": {"aim": aim, "move_fit": fit}}] * 2 + [{"cam": {}}] * 2}
    items = DC.check_shot_sizes(tel, None)["items"]
    assert items[0]["aim"] == aim and items[0]["move_fit"] == fit
    assert "aim" not in items[1]
