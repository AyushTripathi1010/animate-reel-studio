"""Engine v2 G0: output format. format 2 -> 1080x1920, 30 fps (24/30/60), PLATFORM_SPECS encoder and audio;
format 1 keeps 720x1280 at 24 fps with the earlier encoder settings."""
import copy
import json
import time

import pytest

from engine import ROOT, schema, render, output, metrics, telemetry
from test_engine_render import write_wav, short_ep


def v2_ep(**kw):
    ep = short_ep()
    ep["format"] = 2
    ep.update(kw)
    return ep


def audio_dir(tmp_path):
    ad = tmp_path / "audio"; ad.mkdir()
    write_wav(ad / "01_bunty.wav", .6, sr=44100); write_wav(ad / "03_pappu.wav", .5)
    return ad


def test_output_spec_legacy_unchanged():
    s = output.output_spec({"format": 1})
    assert (s.width, s.height, s.fps, s.v2, s.scale) == (720, 1280, 24, False, 1.0)
    assert s.video_args == ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]
    assert s.audio_args == ["-c:a", "aac", "-b:a", "160k"]
    assert output.output_spec({}).size == "720x1280"
    # a format-1 episode may still ask for another frame rate or size explicitly
    assert output.output_spec({"fps": 30}).fps == 30
    assert output.output_spec({"resolution": "1080x1920"}).scale == 1.5


@pytest.mark.parametrize("ep,fps", [({"format": 2}, 30), ({"renderer": "v2"}, 30), ({"format": 2, "fps": 24}, 24),
                                    ({"format": 2, "fps": 60}, 60)])
def test_output_spec_v2(ep, fps):
    s = output.output_spec(ep)
    assert (s.width, s.height, s.fps, s.v2, s.scale) == (1080, 1920, fps, True, 1.5)
    a = " ".join(s.video_args)
    for want in ("-profile:v high", "-crf 18", "-maxrate 12M", "-pix_fmt yuv420p", "-colorspace bt709",
                 "out_color_matrix=bt709", f"-g {fps * 2}"):
        assert want in a, want
    assert s.audio_args == ["-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2"]


@pytest.mark.parametrize("bad,msg", [({"format": 3}, "format"), ({"fps": 25}, "fps"), ({"fps": True}, "fps"),
                                     ({"resolution": "1920x1080"}, "resolution"), ({"renderer": "remotion"}, "renderer")])
def test_schema_rejects_bad_output_keys(bad, msg):
    ep = short_ep(); ep.update(bad)
    errs = schema.validate_episode(ep)
    assert any(msg in e for e in errs), errs


def test_schema_accepts_v2_keys_without_warnings():
    ep = v2_ep(fps=30, resolution="1080x1920", renderer="v2")
    errs, warns = schema.check_episode(ep)
    assert not errs and not any("unknown key" in w for w in warns)


def test_shot_lengths_snap_to_the_frame_rate():
    R = render.prepare(v2_ep(fps=30))
    for d in render.preview_lengths(R):
        assert abs(d * 30 - round(d * 30)) < 1e-9
    assert render.shot_length({"min_seconds": .81}, R["preset"], fps=30) == pytest.approx(24 / 30)
    assert render.shot_length({"min_seconds": .81}, R["preset"]) == pytest.approx(19 / 24)   # legacy 24 fps


def test_v2_render_ffprobe(tmp_path):
    ad = audio_dir(tmp_path)
    out = tmp_path / "v2.mp4"
    r = render.render_episode(v2_ep(), ad, out, workers=1)
    p = metrics.probe(out)
    assert (p["width"], p["height"]) == (1080, 1920)
    assert p["fps"] == pytest.approx(30.0)
    assert p["vcodec"] == "h264" and p["profile"] == "High" and p["pix_fmt"] == "yuv420p"
    assert p["color_space"] == "bt709" and p["color_primaries"] == "bt709"
    assert p["acodec"] == "aac" and p["sample_rate"] == 48000 and p["channels"] == 2
    assert r["fps"] == 30 and r["width"] == 1080 and r["format"] == 2
    assert p["nb_frames"] == r["frames"] == sum(int(round(d * 30)) for d in r["shots"])
    assert abs(p["duration"] - r["duration"]) < .1
    # telemetry sidecar on by default for format 2
    tel = telemetry.load(out)
    assert r["telemetry"] == str(telemetry.sidecar_path(out))
    assert tel["width"] == 1080 and tel["fps"] == 30 and len(tel["frames"]) == r["frames"]


def test_v2_render_60fps_and_24fps(tmp_path):
    ad = audio_dir(tmp_path)
    for fps in (24, 60):
        out = tmp_path / f"v{fps}.mp4"
        r = render.render_episode(v2_ep(fps=fps), ad, out, workers=1, telemetry=False)
        p = metrics.probe(out)
        assert p["fps"] == pytest.approx(fps) and p["nb_frames"] == r["frames"] and r["telemetry"] is None


def test_parallel_workers_match_serial(tmp_path):
    """Workers draw the picture, the telemetry and the matte pass; the result equals a single-process render."""
    import numpy as np
    ad = audio_dir(tmp_path)
    a = render.render_episode(v2_ep(), ad, tmp_path / "serial.mp4", workers=1, matte_every=4)
    b = render.render_episode(v2_ep(), ad, tmp_path / "par.mp4", workers=3, matte_every=4)
    assert b["workers"] == 3 and a["frames"] == b["frames"] and b["serial_fallback"] == 0
    ta, tb = telemetry.load(a["out"]), telemetry.load(b["out"])
    assert ta["frames"] == tb["frames"]
    assert {**ta["matte"], "file": ""} == {**tb["matte"], "file": ""}
    ma, mb = np.load(a["matte"]), np.load(b["matte"])
    assert np.array_equal(ma["frames"], mb["frames"]) and np.array_equal(ma["labels"], mb["labels"])
    assert len(ma["frames"]) == len(range(0, a["frames"], 4)) and ma["labels"].max() >= 2
    v = metrics.video_ssim(a["out"], b["out"], size=(270, 480))
    assert v["frames_a"] == v["frames_b"] and v["min"] > .999


_SPAWN_SCRIPT = """
# deliberately no __main__ guard: render workers must not re-run this file
import sys, threading, time
sys.path[:0] = [{root!r}, {tests!r}]
from pathlib import Path
from test_engine_render import write_wav, short_ep
from engine import render
d = Path({tmp!r})
with open(d / "runs.log", "a") as f:
    f.write("ran\\n")
write_wav(d / "01_bunty.wav", .6, sr=44100); write_wav(d / "03_pappu.wav", .5)
main = sys.modules["__main__"]
want = (main.__file__, main.__spec__)
seen, stop = [], threading.Event()
def watch():                       # another thread (like the app server) reads __main__ while workers start
    while not stop.is_set():
        seen.append((getattr(main, "__file__", None), getattr(main, "__spec__", "missing")) == want)
threading.Thread(target=watch, daemon=True).start()
ep = short_ep(); ep["format"] = 2
r = render.render_episode(ep, d, d / "o.mp4", workers=3, matte_every=6)
stop.set()
print("RESULT", r["workers"], r["serial_fallback"], all(seen), len(seen) > 0)
"""


def test_parallel_workers_do_not_rerun_or_touch_main(tmp_path):
    """Spawned workers load only the engine: a calling script without a __main__ guard runs once, the render stays
    parallel (no serial fallback), and __main__ keeps its __file__/__spec__ for other threads throughout."""
    import subprocess, sys
    script = tmp_path / "unguarded.py"
    script.write_text(_SPAWN_SCRIPT.format(root=str(ROOT), tests=str(ROOT / "tests"), tmp=str(tmp_path)))
    p = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-2000:]
    assert (tmp_path / "runs.log").read_text() == "ran\n"
    assert "RESULT 3 0 True True" in p.stdout, p.stdout + p.stderr[-2000:]


def test_cli_module_run_uses_workers(tmp_path):
    """`python -m engine.render` (this module is __main__) still draws in workers instead of falling back."""
    import subprocess, sys, yaml
    ad = audio_dir(tmp_path)
    ep = tmp_path / "ep.yaml"; ep.write_text(yaml.safe_dump(v2_ep()))
    p = subprocess.run([sys.executable, "-m", "engine.render", str(ep), str(ad), str(tmp_path / "o.mp4"),
                        "--workers", "3"], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-2000:]
    assert "3 worker(s))" in p.stdout and "serially" not in p.stdout, p.stdout


def test_legacy_render_has_no_sidecar_by_default(tmp_path):
    ad = audio_dir(tmp_path)
    r = render.render_episode(short_ep(), ad, tmp_path / "l.mp4")
    assert r["telemetry"] is None and r["fps"] == 24 and r["workers"] == 1
    assert not telemetry.sidecar_path(tmp_path / "l.mp4").exists()


def test_sidecar_name_for_temporary_part_files(tmp_path):
    assert telemetry.sidecar_path(tmp_path / "clean.part.mp4").name == "clean.direction.json"
    assert telemetry.sidecar_path(tmp_path / "clean.mp4").name == "clean.direction.json"


def test_v2_preview_size_and_speed(tmp_path):
    """Single-frame preview at 1080x1920. Target < 0.3 s warm; asserted with headroom for a loaded machine."""
    ep = v2_ep()
    render.render_shot_preview(ep, 1, tmp_path / "warm.png")     # warm-up
    times = []
    for k in range(3):
        t0 = time.perf_counter()
        render.render_shot_preview(ep, k % 3, tmp_path / f"p{k}.png")
        times.append(time.perf_counter() - t0)
    from PIL import Image
    assert Image.open(tmp_path / "p0.png").size == (1080, 1920)
    assert min(times) < .6, times
