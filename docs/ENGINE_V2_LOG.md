# Engine v2 progress log

One section per stage of the plan in docs/SKILL_GAP_ANALYSIS.md: what was built, gate numbers, render timings,
known issues. Proof renders live in `videos/v2_proofs/<stage>/` (gitignored).

Engine decision: stay on pycairo (`engine/`) and add the strengths of the Remotion prototype. See
docs/RENDERER_DECISION.md.

---

## G0: harness and output format

### What was built

- **Output format** (`engine/output.py`). `format: 2` or `renderer: v2` gives 1080x1920 at 30 fps (24, 30 or 60
  per episode), H.264 High yuv420p, BT.709 matrix and tags, CRF 18 capped at about 12 Mbps, keyframe every 2 s,
  `+faststart`, and AAC-LC 48 kHz stereo at 256 kbps. Drawing stays in the 720x1280 design space and the cairo
  context is scaled by 1.5, so the art is drawn sharp at 1080 and not upscaled. Format 1 (Part 1 and the
  samples) keeps 720x1280 at 24 fps and the earlier encoder settings. Shot lengths snap to whole frames.
  `schema.py` accepts `format`, `renderer`, `fps` and `resolution`, and EPISODE_FORMAT.md documents them.
- **Telemetry sidecar** (`engine/telemetry.py`, `shots.build_scene`). Each format-2 render writes
  `<video>.direction.json`. Per frame it records the camera (zoom, punch, shake), each character's face, body
  and hand boxes in output pixels, talk/mouth state, object boxes, layers, transitions and captions. The same
  layer list draws the picture, the telemetry boxes and the matte, so the three always agree.
- **Matte pass** (`shots.matte_frame`, `render._matte`). `matte_every=n` writes `<video>.matte.npz`, a
  quarter-size label image every n frames with one flat id per character or prop layer. The legend is in the
  sidecar.
- **Direction checker** (`engine/direction_check.py`, CLI `tools/direction_check.py`). It runs the automatic
  checks of video-direction skill §17: output format, skill face zone, platform safe box, zoom punch share,
  captions, frame-1 motion, still stretches and loudness. Every other §17 item is listed as `not-checked` with
  the stage that will automate it, or as `manual`. Thresholds come from the skill and can be overridden in
  `presets/<genre>.yaml` under `direction:`. Without a video, a dry run builds telemetry from the episode.
- **Review tools**: `tools/frame_strip.py` (4 fps strips, shot sheets with a telemetry overlay, full-size key
  frames), `tools/golden.py` (legacy goldens and the SSIM gate) and `engine/metrics.py` (SSIM, ffprobe summary,
  frame difference).
- **Parallel frame drawing** (`engine/render.py`). Format-2 renders draw frames in spawned worker processes
  (default `min(6, cpus - 2)`). At most two chunks of two frames per worker are in flight, so memory stays
  bounded. Frames are written to ffmpeg in plan order. Telemetry and the matte pass are computed in the workers
  together with the picture. Format 1 stays single-process.
- **Tests**: `tests/test_engine_v2_format.py`, `tests/test_engine_v2_harness.py` and
  `tests/test_engine_v2_legacy.py` (52 quarter-size PNG goldens in `tests/golden/legacy/`).

### Gate numbers

| gate | result |
|---|---|
| Checker reproduces the SKILL_GAP_ANALYSIS baseline | PASS. part1: 7 faces out of the skill zone in 6 of 12 shots. horror: 2 in 2 of 7. motivational: 2 in 2 of 7. Zoom punch on 12/12, 7/7 and 7/7 shots (100 %). The verifier reproduced these numbers independently from the unchanged HEAD engine. |
| ffprobe of a format-2 render (part1, synthetic audio) | PASS. h264 High, 1080x1920, yuv420p, BT.709 primaries/trc/matrix, 30/1 fps, 914 frames. AAC LC, 48000 Hz, 2 channels. moov atom at the start (faststart). Loudness -14.0 LUFS, true peak -5.7 dBTP. |
| Legacy SSIM >= 0.99 vs G0 goldens | PASS. part1 732/732 frames, horror_sample 434/434, motivational_sample 464/464, SSIM min 1.000 and mean 1.000 for all three (`tools/golden.py check`, re-run after the fixes below: `videos/v2_proofs/G0/legacy_ssim_gate_rerun.txt`). The verifier's independent HEAD-vs-working-tree comparison gave identical framemd5 hashes for video and audio. |
| Preview time recorded | See below. |

**Single-frame preview** (`render_shot_preview`, warm, all 12 part1 shots, including prepare and PNG write):

| run | format 2 at 1080x1920 | format 1 at 720x1280 |
|---|---|---|
| verifier, machine load about 8 | median 0.079 s, max 0.092 s | median 0.050 s |
| builder, earlier G0 run | median 0.08 to 0.12 s | |
| builder after the fixes, load 5 rising to 10 (voice bake-off running) | median 0.139 s, max 0.209 s | median 0.069 s, max 0.097 s |

Every run is under the 0.3 s target. The spread comes from machine load, not from the code.

**Full render, format 2, part1 (30.5 s of video, 914 frames, 6 workers)**, in seconds of wall time per second of
video:

| run | s per s of video |
|---|---|
| builder after the fixes, load about 3, matte every 6th frame | 0.23 (7.0 s in total; 7.7 ms per frame) |
| same render with 1 worker | 0.34 (10.4 s in total) |
| verifier before the fixes, load about 8, matte every 6th frame | 0.54 |
| builder after the fixes, load 9 to 12, alternating matte off / matte every 6th | 0.32 to 0.66, with no consistent difference between matte on and off |

CPU cost per frame, measured single-process on part1 shots: 11.0 ms to draw a 1080x1920 frame, 1.5 ms for one
quarter-size matte. With the matte on every 6th frame, that adds about 2 % to the frame work, and since the fix
the workers do that work, not the main process.

Proofs: `videos/v2_proofs/G0/`. The folder holds `part1_v2_1080x1920_30fps.mp4` with its `.direction.json` and
`.matte.npz`, `part1_v2_strip_4fps.png`, `part1_v2_shots.png` (shot sheet with telemetry overlay),
`part1_v2_matte_samples.png` (regenerated from the new matte file), `keys/` (full-size middle frame of every
shot) and the `part1_v2.direction_report.{txt,json}` report.

### Fixes after the first G0 check

- **The log was missing.** This file now records the preview and render times.
- **Worker start no longer touches `__main__`.** Before, `_NoMainReimport` deleted `__main__.__file__` and set
  `__main__.__spec__` to None while workers spawned. Any other thread, such as the app server on port 8765, could
  see them missing during that window. Now the render pool uses its own spawn context (`_RenderContext` and
  `_RenderProcess`). A thread-local flag marks the start of a render worker. A filter around
  `multiprocessing.spawn.get_preparation_data` drops the main-module keys only for that start. Workers still
  never re-run the caller's script, and every other process start in the program gets the unchanged stdlib data.
  Tests: `test_parallel_workers_do_not_rerun_or_touch_main` runs a script that has no `__main__` guard. While it
  renders with 3 workers, a watcher thread reads `__main__` the whole time. The test checks that the script ran
  once, that no frames fell back to serial drawing, and that `__main__` was never seen changed.
- **`python -m engine.render --workers N` was falling back to serial.** Found with the new test. When the module
  runs as `__main__`, its worker functions and Process class pickled as `__main__.*`, which workers cannot
  import. The CLI caught BrokenProcessPool and drew every frame serially without saying so. It now hands workers
  the `engine.render` copies (`_worker_entry_points`). Render results gain `serial_fallback`, the number of
  frames drawn serially after a worker failure, and the CLI prints it. Test: `test_cli_module_run_uses_workers`.
- **The matte pass ran serially in the main process.** It now runs in the workers next to the picture
  (`_draw_task`). Each frame's matte uses local ids, and the main process maps them onto the episode legend in
  first-appearance order (`_remap_matte`). The legend and ids are therefore the same as in a single-process
  render. Test: `test_parallel_workers_match_serial` checks that serial and 3-worker runs give identical telemetry,
  matte labels, matte frames and legend, with SSIM above 0.999.
- Tests: 368 passed, 1 skipped (`app-env/bin/python -m pytest tests -q -p no:cacheprovider`).

### Known issues

- **AAC bitrate measures about 197 kb/s, not 256 kb/s.** The encoder is asked for 256k
  (`output.V2_AUDIO`). The test mix is mono copied to both channels, and the native AAC encoder codes identical
  channels with mid/side stereo, so it uses fewer bits. Real mixes of mono voice lines will measure the same way.
  This is not a quality loss. If a measured 256k is ever required, the fix is a true stereo mix (ambience or
  music), not encoder flags.
- **The format-2 art and layout are still the legacy ones**, as expected at G0. The art is still the legacy
  busts. The checker reports 7 faces outside the skill zone and 13 outside the platform safe box, and a zoom
  punch on 100 % of shots. In 03_pappu Pappu's finger is on his own mouth. Busts are cut off above the bottom
  edge with a floor strip. In 11_sir, Sir starts off-screen at frame 0. Stages S1 and later fix these.
- **Worker start:** the preparation-data filter is installed once per interpreter. It does nothing unless a
  render worker is being started from the same thread. Each worker starts a fresh interpreter, imports the engine and
  loads the episode again (`prepare` alone takes about 0.02 s warm). Short renders (under 48 frames) stay single-process.
- **Timing noise:** while the voice bake-off runs, machine load is 5 to 12, and wall times vary by up to 2x
  between identical runs. Compare timings only within the same run.
- `characters/bunty.yaml` has uncommitted edits (speaker and sample line) made by the running Studio app. They
  are not G0 work and must not be part of the G0 commit.
