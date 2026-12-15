"""Engine v2 G0: harness. Telemetry sidecar, matte pass, direction checker (reproduces the SKILL_GAP_ANALYSIS
baseline), frame strips and contact sheets, SSIM metric."""
import json
import subprocess
import sys

import numpy as np
import pytest

from engine import ROOT, render, telemetry, metrics, acting, direction_check as dc
from test_engine_render import write_wav, short_ep

LEGACY = {"episodes/part1.yaml": (7, 6, 12), "samples/horror_sample.yaml": (2, 2, 7),
          "samples/motivational_sample.yaml": (2, 2, 7)}


@pytest.mark.parametrize("ep", sorted(LEGACY))
def test_checker_reproduces_gap_analysis_baseline(ep):
    """docs/SKILL_GAP_ANALYSIS.md: faces out of the skill zone 7 (in 6 of 12 shots) / 2 / 2; zoom punch on 100 %."""
    faces, shots, n = LEGACY[ep]
    tel = dc.dry_telemetry(ROOT / ep)
    z = dc.check_safe_zone_skill(tel, dc.DEFAULT_DIRECTION)
    assert z["value"] == {"faces": faces, "shots": shots, "of_shots": n}, z["items"]
    p = dc.check_zoom_punch(tel, dc.DEFAULT_DIRECTION)
    assert p["value"]["punch_shots"] == n and p["value"]["share"] == 1.0 and p["status"] == "fail"


def test_baseline_examples_named_in_gap_analysis():
    items = {(i["shot"], i["who"]) for i in dc.check_safe_zone_skill(
        dc.dry_telemetry(ROOT / "episodes/part1.yaml"), dc.DEFAULT_DIRECTION)["items"]}
    assert ("03_pappu", "bunty") in items and ("04_pappu", "pappu") in items
    items = {(i["shot"], i["who"]) for i in dc.check_safe_zone_skill(
        dc.dry_telemetry(ROOT / "samples/horror_sample.yaml"), dc.DEFAULT_DIRECTION)["items"]}
    assert ("05_chudail", "chudail") in items


@pytest.fixture(scope="module")
def v2_render(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("v2h")
    ad = tmp / "a"; ad.mkdir()
    write_wav(ad / "01_bunty.wav", .6, sr=44100); write_wav(ad / "03_pappu.wav", .5)
    ep = short_ep(); ep["format"] = 2
    out = tmp / "v2.mp4"
    r = render.render_episode(ep, ad, out, matte_every=5, workers=1)
    return ep, r, telemetry.load(out), tmp


def test_telemetry_contents(v2_render):
    ep, r, tel, _ = v2_render
    assert tel["version"] == 1 and tel["format"] == 2 and tel["episode"] == "short"
    assert tel["safe_box"] == pytest.approx([65, 269, 950, 1248])
    assert [s["id"] for s in tel["shots"]] == ["01_bunty", "s02", "03_pappu"]
    assert sum(s["frames"] for s in tel["shots"]) == len(tel["frames"]) == r["frames"]
    for k, fr in enumerate(tel["frames"]):
        assert fr["f"] == k and set(fr) >= {"cam", "chars", "objs", "layers", "tr", "caption"}
        assert fr["caption"] is False
    f0 = tel["frames"][0]
    # G10 (S13): the legacy global zoom punch is off by default in format 2 (opt in with zoom_punch: true)
    assert f0["cam"]["punch"] == 1.0 and f0["cam"]["mv"][0] == 1.0
    ch = f0["chars"][0]
    assert ch["id"] == "bunty" and len(ch["face"]) == 4 and ch["talk"] is True
    x0, y0, x1, y1 = ch["face"]
    assert 0 < x0 < x1 < 1080 and 0 < y0 < y1 < 1920
    assert len(ch["hands"]) == 2                                   # hands-up gesture
    # two-shot: both characters, Pappu points (one hand); the phone-screen shot has a phone-recorder prop box
    s2 = tel["frames"][tel["shots"][1]["start_frame"]]
    assert {c["id"] for c in s2["chars"]} == {"bunty", "pappu"}
    s3 = tel["frames"][tel["shots"][2]["start_frame"] + 3]
    assert any(o["id"].startswith("phone-recorder") and o["kind"] == "prop" for o in s3["objs"])
    assert s3["tr"][0] == "glitch"


def test_dry_telemetry_matches_render(v2_render):
    """The dry run uses the same scene code: identical camera and character records for the same shot lengths."""
    ep, r, tel, _ = v2_render
    dry = dc.dry_telemetry(ep, durs=r["shots"])
    assert len(dry["frames"]) == len(tel["frames"])
    for a, b in zip(dry["frames"], tel["frames"]):
        assert a["cam"] == b["cam"]
        # the mouth follows the audio (the dry run has none): the S10 acting record's mouth fields too, and the S11
        # lip sync (mouth shape, stress pulse and the brow raise of a stressed syllable)
        def unstress(v):
            f = [round(x, 2) for x in v["face"]]
            f[1] = round(v["face"][1] - acting.STRESS_BROW * v.get("stress", 0.0), 2)
            return dict({a: b for a, b in v.items() if a not in ("mouth_shape", "mouth_open", "vis", "stress")},
                        face=f)
        strip = lambda cs: [{k: (unstress(v) if k == "act" else v) for k, v in c.items() if k not in ("mouth", "talk")}
                            for c in cs]
        assert strip(a["chars"]) == strip(b["chars"])


def test_matte_pass(v2_render):
    ep, r, tel, _ = v2_render
    m = np.load(r["matte"])
    labels, frames = m["labels"], m["frames"]
    assert labels.shape[1:] == (480, 270) and list(frames) == list(range(0, r["frames"], 5))
    legend = tel["matte"]["legend"]
    ids = {v: int(k) for k, v in legend.items()}
    assert "char:bunty#0" in ids
    # the face centre of Bunty (telemetry, output px) lies on Bunty's matte id (quarter size)
    for k, fno in enumerate(frames[:4]):
        fr = tel["frames"][int(fno)]
        ch = next(c for c in fr["chars"] if c["id"] == "bunty")
        cx, cy = (ch["face"][0] + ch["face"][2]) / 8, (ch["face"][1] + ch["face"][3]) / 8
        assert labels[k, int(cy), int(cx)] == ids[f"char:bunty#{ch['i']}"]
    # background is 0, and every character is a flat id (no blends)
    assert (labels == 0).mean() > .2
    assert set(np.unique(labels)) <= {0, *ids.values()}


def test_direction_check_on_v2_render(v2_render):
    ep, r, tel, tmp = v2_render
    rep = dc.check(ep, video=r["out"])
    by = {c["id"]: c for c in rep["checks"]}
    assert rep["telemetry"] == "sidecar"
    assert by["output_format"]["status"] == "pass", by["output_format"]["detail"]
    assert by["captions"]["status"] == "pass"
    assert by["frame1_motion"]["status"] in ("pass", "fail") and by["frame1_motion"]["value"] is not None
    assert by["loudness"]["value"]["lufs"] is not None
    for cid in ("punchline", "ending"):                     # S17 (G13) automated them; no beats marked here
        assert by[cid]["status"] in ("pass", "warn", "info", "fail") and by[cid]["detail"]
    for cid in ("text_safe_box", "text_size", "key_action_safe", "frame1_subject"):
        assert cid in by
    assert [g["id"] for g in rep["checklist"]] == [c[0] for c in dc.CHECKLIST]
    assert by["layers"]["status"] in ("pass", "warn", "fail")    # S12/S15 (G9) automated the location layers
    assert by["acting"]["status"] in ("pass", "fail")         # S10 (G7) automated acting and emotion
    assert by["emotion"]["status"] in ("pass", "info", "fail")
    assert by["contact"]["status"] in ("pass", "info", "fail")  # S8/S9 (G6) automated contact
    assert by["eyelines"]["status"] in ("pass", "fail")      # S7 (G5) automated the eyelines
    # S5 (G3) automated the neighbouring-shot check: with a video it also measures SSIM across each cut
    assert by["neighbour_shots"]["status"] in ("pass", "warn", "fail")
    assert "SSIM" in by["neighbour_shots"]["detail"]
    assert by["watched"]["status"] == "manual"
    assert "Direction check" in dc.format_report(rep)


def test_direction_check_cli(v2_render, tmp_path):
    ep, r, tel, tmp = v2_render
    ep_path = tmp_path / "ep.json"
    ep_path.write_text(json.dumps(ep))
    out = tmp_path / "rep.json"
    p = subprocess.run([sys.executable, str(ROOT / "tools" / "direction_check.py"), str(ep_path), "--video", r["out"],
                        "--json", str(out)], capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert "safe_zone_platform" in p.stdout and json.loads(out.read_text())["fps"] == 30


def test_legacy_format_check_on_legacy_settings(tmp_path):
    ad = tmp_path / "a"; ad.mkdir()
    write_wav(ad / "01_bunty.wav", .5); write_wav(ad / "03_pappu.wav", .5)
    r = render.render_episode(short_ep(), ad, tmp_path / "l.mp4", telemetry=True)
    rep = dc.check(short_ep(), video=r["out"])
    by = {c["id"]: c for c in rep["checks"]}
    assert by["output_format"]["status"] == "pass" and by["output_format"]["value"]["width"] == 720
    assert rep["fps"] == 24


def test_frame_strip_tool(v2_render, tmp_path):
    ep, r, tel, tmp = v2_render
    sys.path.insert(0, str(ROOT / "tools"))
    import frame_strip
    png, n = frame_strip.strip(r["out"], tmp_path / "s.png", fps=4, overlay=True, tel=tel)
    assert n == len(range(0, r["frames"], 8))         # 30 fps / 4 per second -> every 8th frame (rounded)
    from PIL import Image
    assert Image.open(png).size[0] > 1000
    sheet = frame_strip.shot_sheet(r["out"], tel, tmp_path / "shots.png")
    assert Image.open(sheet).size[1] > 3 * 300
    keys = frame_strip.key_frames(r["out"], tmp_path / "keys", tel)
    assert len(keys) == 3 and Image.open(keys[0]).size == (1080, 1920)


def test_ssim_metric():
    rng = np.random.default_rng(1)
    a = rng.integers(0, 255, (64, 48)).astype(np.float64)
    assert metrics.ssim(a, a) == pytest.approx(1.0)
    assert metrics.ssim(a, a + rng.normal(0, 25, a.shape)) < .97
    with pytest.raises(ValueError):
        metrics.ssim(a, a[:10])
