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

---

## G1: look and permanent characters (S2 + S3 + art pass)

User verdict this stage follows: from the Remotion prototype take the phone hand-off staging, the detailed board
writing, the positioning and composition, and forearms with fingers. From the pycairo prototype take the
background life (more students, a sleeping kid, whisperers) and the faces. Keep the humour and the desi flavour.
Everything here applies only to `format: 2` / `renderer: v2`. Format-1 episodes draw exactly as before.

### What was built

- **Flat style kit** (`engine/flat.py`). One ink colour and line weight. Cel shading is a dark fill plus the same
  shape moved towards the light in the base colour, clipped to the shape. The rim light is an even-odd band.
  Limbs are tapered capsules with one merged outline. There are no gradients anywhere in v2 art. The light
  direction is named (`upper-left` default, `left`, `right`, `upper-right`, `top`, `front`).
- **Full-body rig** (`engine/rig.py`). It has a two-bone IK for arms and legs, a body turn (front / 3/4 / side)
  separate from the head turn, and a draw order of far arm, body, near arm.
  - **Faces.** The pycairo faces were kept and improved: brows on a skin halo so they read over dark hair, and
    lids, lashes and a gap tooth. Moustaches come in thin, bushy and walrus styles. Also bindi, tilak, nose-ring,
    glasses, beard and wrinkles, plus comic marks: sweat, anger vein, shock lines, tears and a question mark.
  - **Moods and gestures.** There are 17 moods, with aliases for the legacy names. Each mood has a default
    body pose: scared cowers, laugh holds the belly, smug crosses the arms. New gestures: `cower`, `belly`,
    `arms-crossed`, `scratch-head`, `hand-on-neck`, `open-arms` and `hold`.
  - **Hands, clothes and figures.** Hands have fingers: relax, open, point, fist, grip and shake. A
    thumbs-up is an upright fist with the thumb on top, so it cannot be misread. Clothes include saree pleats
    and border, dupatta, collars, tie, lanyard, necklace and school socks. Dog and ghost bodies are drawn in the
    same style.
- **Held objects and the hand-off** (Remotion staging):
  - `cast[].held: phone | report-card | paper | tiffin` holds the object at the chest. The object goes in the
    near hand, drawn over the body, with fingers over it.
  - A shot-level `pass: {item, from, to, at, dur}` makes both near hands reach to one point between the two
    characters. The object is attached to the holder's actual hand every frame and changes hands at that
    point, and both characters look at it. The receiver then pulls it back to the chest.
  - `phone-screen` shots default to the texting pose (`stage2.TYPE_GESTURE`).
- **Permanent characters.**
  - **Single source.** `characters/<id>.yaml` stays the single source. All 12 now have a `v2:` block (height,
    build, skin, face, hair, top, bottom, shoes, accessories, personality) that keeps each identity.
    `characters.validate_v2` checks every style and colour.
  - **Bunty's file.** The Studio app's uncommitted edits to `characters/bunty.yaml` (voice speaker and sample
    line) are untouched. The `v2:` block was only appended.
  - **Model sheets.** `characters/sheets/<id>.png` is 2400x1560 and shows front, 3/4 and side views on one
    ground line with a height ruler, the six expressions (idle, happy, angry, scared, shocked, smug), the
    description and colour swatches. `python -m engine.sheets` redraws them, and
    `python -m engine.sheets --golden` re-blesses the goldens after an intended change.
- **Best-of-both classroom** (`engine/bg2.py`, flat):
  - From Remotion: a detailed board with "E = mc²", "x² + y² = ?", a graph, a triangle, a smiley and
    "Kal TEST hai!!".
  - From pycairo: background life, with hazed students in desks (one asleep with Zzz, two whispering).
  - Also a ceiling fan, a window with sun and a swaying branch, a clock, a poster, floor planks with a window
    light patch, and the teacher's desk with a cup of chai.
  - Other backgrounds are drawn in flat mode (`backgrounds.draw_background(..., flat=True)`): gradients become
    5 flat bands and glows become 3 flat discs.
  - The preset vignette and the candle glow become stepped rings.
- **Staging and safe-zone slots** (`engine/stage2.py`):
  - **Layout slots.** Each shot type has layout slots: close-up, reaction, two-shot, face-off, group,
    doorway, phone-screen, and wide rows of 1 to 4.
  - **Turning.** Characters turn towards whoever they look at, and the pupils aim at the clamped face
    position.
  - **Safe framing.** Every face, padded for acting motion and a ghost's hover, is fitted into the platform
    safe box. The box is first shrunk by the shot's largest camera zoom, push-in, pan and shake. The fit is
    computed on the resting layout position, without the enter/exit slide, so a character slides in to a
    safe spot.
  - **Opt-outs.** `cast[].safe: false` turns the fitting off and `cast[].facing` overrides the body turn.
  - **Depth order.** Within the same `z`, lower feet draw in front.
  - **Floor shadows.** Characters get flat floor shadows in staged shots.
  - **Genre values.** Light direction and rim colour come from `presets/<genre>.yaml` under `direction:`
    (comedy, horror and romance added). The code holds no genre-specific values.
  - **Souls-leaving.** The souls-leaving prop draws the character's own rig in v2.
- **Schema.** Format 2 accepts the v2 moods and gestures and the `held`, `safe`, `facing`, `pass`, `light` and
  `rim` keys. Format 1 keeps the legacy vocabulary, and a test checks that. EPISODE_FORMAT.md documents all of
  them and the `v2:` character block.
- **Test episode.** `samples/v2_showcase.yaml` ("Report Card Ka Din") has 9 shots, all 12 characters, the
  classroom, home, a dark night room with rim light, and stage backgrounds, and a phone hand-off.
- **Tests:**
  - `tests/test_engine_v2_look.py` (32 tests): flat checks, light, rim, ramps, safe zones, hand-off, schema
    and preview speed.
  - `tests/test_engine_v2_sheets.py` (45 tests): v2 blocks, sheets, golden regression and sensitivity, and
    identity.

### Gate numbers

| gate | result |
|---|---|
| Flat style: at most 4 colours in the head mask | PASS. All 10 human characters have 2 colours of at least 0.3 % each (skin and cel shade), covering more than 99 % of the eroded head-skin mask. |
| Flat style: no ramps | PASS. Ramp share is the share of neighbouring pixel pairs that differ by 1 to 3 levels. Results: v2 classroom 0.0024. Flat legacy backgrounds 0.0001 to 0.010 (legacy versions 0.03 to 0.26). The 9 showcase frames 0.005 to 0.009. Legacy Part 1 frame 0.051, which shows the metric sees gradients. |
| Shadow follows the light | PASS. The cel-shadow centroid is +68 px from the head centre with an upper-left light and -68 px with an upper-right light. Rim pixels appear only when the rim is on. |
| Zero safe-zone failures on a v2 episode | PASS. The real render of v2_showcase has 0 faces outside the skill zone and 0 outside the platform box in 9 shots. Dry runs of Part 1, horror_sample and motivational_sample migrated to format 2 in memory also have 0 and 0 each. The G0 baseline was 7 and 13 on Part 1. |
| Model sheets for all 12 characters | PASS. `characters/sheets/*.png`, checked visually (the contact sheet is `videos/v2_proofs/G1/all_sheets.png`). |
| Sheet regression | PASS. Each sheet is re-rendered from YAML and compared with the RGB golden at 0.35 scale with labels off; the lowest per-channel SSIM is 1.000. Sensitivity: changing hair style, face shape, glasses, top colour (same brightness) or height drops the score below 0.995 (0.90 to 0.989). |
| Legacy SSIM >= 0.99 | PASS. Every frame of part1 (732), horror_sample (434) and motivational_sample (464) has SSIM min 1.000 and mean 1.000 (`tools/golden.py check`, `videos/v2_proofs/G1/legacy_ssim_gate.json`). The 52 PNG goldens in pytest also pass. |
| Full test suite | 445 passed, 1 skipped, up from 368 at G0. |

### Timings (machine load 5 to 8, voice bake-off running)

- **Single-frame preview at 1080x1920**, warm (`render_shot_preview`, including prepare and PNG write):
  - v2_showcase: median 0.168 s, max 0.206 s.
  - Part 1 as format 2: median 0.206 s, max 0.238 s.
  - Legacy Part 1 in the same run: median 0.167 s.
  - Drawing alone takes 11 to 18 ms per frame, so the rest is the episode load and the PNG encode. Earlier at
    load about 2: prepare 0.038 s, draw 0.011 s, PNG 0.041 s.
- **Full render** with 6 workers, matte every 6th frame:
  - v2_showcase: 24.7 s of video in 20.2 s, which is **0.82 s per second of video**.
  - Part 1 as format 2: 30.5 s in 24.1 s, which is **0.79 s per s**.
  - G0 measured 0.23 to 0.66 s per s under lighter or similar load. Most of the time is the load from the
    bake-off.

Proofs in `videos/v2_proofs/G1/`:

| file | contents |
|---|---|
| `v2_showcase_1080x1920_30fps.mp4` and `part1_v2_1080x1920_30fps.mp4` | proof clips, each with its `.direction.json` sidecar and `.matte.npz` matte file |
| `*_strip_4fps.png` | frame strips with the telemetry overlay |
| `*_shots.png` | shot sheets |
| `keys_*/` | full-size key frames |
| `*.direction_report.{txt,json}` | direction reports |
| `sheets/` | copies of the 12 model sheets |
| `all_sheets.png` | one contact sheet of all 12 |
| `legacy_ssim_gate.json` | legacy SSIM gate result |

### Known issues

- **Zoom punch still on every shot** (9/9 and 12/12). The direction checker fails this check. It belongs to a
  later stage (the cut and punch rhythm) and was not changed in G1.
- **Wide shots with 3 people are crowded** when someone points, because the arm crosses the next person. The
  wide shot is still readable but the slots could use more room.
- **Gesture hands are not part of the safe fit.** The safe fit covers faces only. In close-ups a gesture hand
  can reach the frame edge: the narrator's thumbs-up sits at the right edge.
- **Pointing arm can be hidden.** In two-shots the pointing arm is the screen-side arm and can pass behind
  the other character (Riya's point in 05_riya).
- **Classroom only.** Only the classroom has a dedicated v2 background. The others are the legacy designs
  drawn flat: same layout, banded instead of graded.
- **Small object set.** Hand-off and held objects cover phone, report card, paper and tiffin. Other objects
  need a drawing in `rig.draw_held`.
- **Sheet goldens and fonts.** The sheet goldens leave the text out on purpose, because fonts differ between
  machines. A change to label layout is therefore not caught by the test.

## G1 fixes after the checker's review (floating figures, perspective, sheets)

The checker failed G1 on visual defects: Tommy and Mummy floated above the home floor in `07_dadi`, the face-off
drew the nearest figure smallest, plus sheet and drawing glitches. Every item was fixed at its root cause.

### What changed

- **Feet on the floor** (`engine/stage2.py`, `engine/bg2.py`).
  - Root cause: slot placement set `ground = face y + head height × k` and nothing checked that line against the
    location's floor.
  - Every location with a floor now has a stand line (`bg2.STAND`, in design y). `stage2.plant()` moves a figure
    whose feet are above the line down onto it. If that pushes the face out of the safe box, the figure grows about
    its feet (it comes nearer the camera). It is never lifted back off the floor.
  - Opt-outs: `cast[].floor: false` for one figure, and `bg: {floor: y|false}` for one shot. Both are in the schema
    and in EPISODE_FORMAT.md.
  - Telemetry gains `ground` and `floor` per figure. The direction checker has a new check, `feet_on_floor`.
- **Home drawn for v2** (`bg2.home`).
  - The legacy home's floor started at 70 % of the frame height, below the safe box's bottom edge (65 %). A dog
    standing on that floor could only keep its face in the safe box by growing 1.45×.
  - The new home follows the Remotion composition: window light from the left, a family photo with a marigold
    garland, a calendar, the clock, the fan, a sofa, a tulsi plant on a stool, a steel lota and a rug.
  - Its floor line is at y 780, as in the classroom. Genre colours still apply, because it reads the legacy
    `home` palette keys (horror's dark home keeps working).
- **Layouts obey perspective.**
  - Face-off: the front slot was scale .58 and is now .82. The two at the back are at .78 and stand wider apart
    and higher.
  - Group: the speaker is in front, two figures flank a step behind, and the fourth stands farthest back, off-centre
    between the speaker and the left figure.
  - Close-up: the small second slot is now behind the main figure (it was z=1).
  - A test checks every layout: a larger slot stands lower on screen and is never drawn behind a smaller one.
- **Key-action hands in the safe box.** For point, point-up, thumbs-up, wave, phone, snatch, texting and hold, the
  hand (and any object it holds) joins the face in the horizontal safe fit. Whole-body reactions (hands-up, shrug,
  open-arms) are body language and are left free; including them pushed Arjun into Riya.
- **Pointing reads** (`stage2.draw_order`). A figure pointing or snatching towards someone at the same depth is
  drawn in front of them. Riya's point is now in front of Arjun.
- **Sheets.**
  - Tommy:
    - Each mood has its own mouth: a snarl with teeth, a wavy scared mouth, a shocked "O", a smirk and a sad
      curve.
    - The ears act: pinned back when scared, pricked up when angry or shocked.
    - Shock lines and the anger mark are drawn.
    - Eyes narrow for smug and angry.
    - In the front view, both front legs stand in front of the chest and the back legs show symmetrically.
  - Saaya (chudail): `gender: female` is set. For animals and creatures the sheet now prints only the age and gender
    the YAML gives, never a default.
  - The centre parting follows the head's centre line, clipped to the head. It no longer pokes out above the
    hair (Mummy, Dadi, Riya).
  - The torso hem has rounded corners, and in side views its back tucks in towards the hips (Bunty, Riya, Sir,
    Principal, Narrator, Chintu).
  - Expression heads start below the label, so the shock lines no longer cross the "shocked" text (Arjun and
    others).
  - All 12 sheets and their goldens were redrawn and re-blessed.

### Gate numbers

| gate | result |
|---|---|
| Feet on the floor | `feet_on_floor` passes on the showcase render (sidecar) and the Part 1 format-2 render. The dry run also passes for horror_sample and motivational_sample migrated to format 2. In `07_dadi`, Tommy's feet are at y 1336 px and Mummy's at y 1397 px; the home floor line is at y 1170 px and the stand line at y 1200 px. The Part 1 back-row Buntys and Pappu now stand at y 1275 px, in front of the students' desks. |
| Face-off perspective | Bunty k is 1.07 against Sir and Principal at 1.01 (they were .75 and 1.01), and his feet are lower on screen. |
| Safe zone | 0 faces outside the skill zone and 0 outside the platform box: showcase 9 shots, Part 1 as format 2 12 shots, horror 7, motivational 7. The narrator's thumbs-up hand is now inside x 950. |
| No ramps | v2 home background 0.0054. The 9 showcase frames 0.0057 to 0.0093. |
| Legacy SSIM | part1 732/732, horror_sample 434/434, motivational_sample 464/464: min 1.000, mean 1.000 (`videos/v2_proofs/G1/legacy_ssim_gate.json`). |
| Tests | 471 passed, 1 skipped (was 445). New: `tests/test_engine_v2_staging.py`, 26 tests (perspective per layout, floor per episode and the opt-outs, stand line on the drawn floor, thumbs-up hand in the box, pointer draw order, dog moods, dog front legs, no default gender). |

### Timings (load about 3.5 to 4)

- **Warm single-frame preview at 1080x1920**, including episode load and PNG write: showcase median 0.085 s
  (max 0.103 s), Part 1 as format 2 median 0.075 s.
- **Full render** with 6 workers: showcase 24.7 s of video in 10.2 s, which is **0.41 s per second of video**.
  Part 1 v2: 30.5 s in 11.7 s, which is **0.39 s per s**.

Proofs in `videos/v2_proofs/G1/` (the first attempt is kept in `_attempt1/`): the MP4s with sidecars, strips,
shot sheets, `keys_*`, direction reports, `sheets/`, `all_sheets.png` and `legacy_ssim_gate.json`.

### Known issues (still open)

- **Zoom punch on every shot** (fails the direction check). This is the later rhythm stage.
- **Hands outside the safe box.** Whole-body gestures (hands-up, shrug, open-arms) can still reach past the safe
  edge. Arjun's raised hand in `05_riya` reaches about x 1000 px.
- **Point ends at the chest.** Riya's pointing finger now reads, but it ends at Arjun's chest because the point
  reach is fixed and does not stop short of the target.
- **Other locations keep their legacy floors.** Office, night-room and stage keep the legacy floor lines. A short
  figure (a dog or a kid) in a back slot there is planted on the floor and may be scaled up to keep its face safe.
  The fix is a v2 drawing with a higher floor, as was done for home.
- **No feminine cues for Saaya.** She is a plain sheet ghost: gender is now labelled, but nothing drawn says
  female.

---

## G2: full-body rig (S4)

The G1 rig already had hips, a torso, a head, 2-segment arms with hands and fingers, 2-segment legs, shoes and a
2-bone IK, ported from the two prototypes. G2 makes the rig measurable and holds it to the S4 gates: feet exactly on
the ground line, heights taken exactly from the character data, hands that never float, and ground shadows on the
floor. Everything applies only to format 2 (`format: 2` / `renderer: v2`). Format 1 draws exactly as before.

### What was built

- **Ground contact** (`engine/rig.py`).
  - Every foot style computes its lowest ink edge from `sole_y()`. This covers sneakers, formal shoes, sandals,
    school shoes with socks, a new bare foot, and the dog's paws. A planted sole's outer outline lands exactly on
    the ground line.
  - Before G2, soles sank 7 to 13 px below it at 1080x1920.
  - The shin, sock and dog leg stop inside the shoe or paw, so nothing pokes below the sole.
- **Planted feet under acting** (`make_pose`, `solve`).
  - Acting motion never slides or lifts a planted foot:
    - The scared shake now moves the pelvis (`sway`), not the whole figure. Before, both feet slid ±2.2 units.
    - The laugh bounce is a knee dip, not a hop.
    - If a bob, sway or wide stance would over-stretch a leg, `solve()` lowers the hips, so the leg IK always
      lands on its target (`J["err"] == 0`).
  - New pose controls:
    - `crouch` 0..1: knees bend, feet stay planted. `cower` uses 0.25 and `belly` 0.12.
    - `weight` -1..1: hips shift over one foot.
    - `lift {R|L: units}`: raises an ankle (a step).
    - `feet {R|L: (x, y)}`: explicit ankle targets, for the S6 walk cycle.
- **Heights from character data** (`_dims`).
  - `height` in `characters/<id>.yaml` now fixes the head-centre (eye-line) height exactly:
    `head_centre_height = height × HEAD_CENTRE_REF` (597.6 units for the reference young adult).
  - The body scale is solved from the head size, so kids keep big cartoon heads.
  - Before G2, Chintu's face height was 9.4 % off his height ratio and the others 0 to 1.6 %. All are now exact.
- **Ground shadows** (`rig.draw_shadow`, `stage2.draw_shadows`).
  - Each figure gets a flat cast shadow pushed away from the light, plus a darker contact patch under each foot or
    paw. A patch shrinks and fades as its foot lifts. A ghost's shadow shrinks with its hover height.
  - Shadows are now one **floor layer** (`shadow` layer kind), drawn after the background and before every
    character. A shadow never paints over someone standing behind, and the matte pass leaves shadows out.
  - Shadows are on wherever a figure stands on a location floor, and on the full-figure shot types as before.
  - Opt-outs: `cast[].shadow: false`, and `floor: false` (someone on a bed or a wall) casts none.
- **Rows keep real heights on screen** (`stage2._frame_row`).
  - Characters standing in one row share one scale through the safe fit and the floor planting. A row is a slot
    row, or several characters with the same `scale` and the same explicit `ground`.
  - Before, the safe fit could shrink one character alone. Motivational 04: the narrator was at k 0.881 and Arjun
    at 1.118. They now share one scale.
  - Vertical safe-box shifts stay per character. A dog or a kid whose face would sit below the box steps back.
    Sharing that shift lifted Chintu above Mummy, who stands farther back, and broke perspective, so it was
    dropped.
  - Per-frame pose cache: `stage2.posed()` computes each character's pose once per frame and shares it between the
    shadow layer, the drawing and the telemetry.
- **New format-2 cast keys** (schema and EPISODE_FORMAT.md):
  - `ground`: design y of the feet line, in place of the face `y`.
  - `crouch`, `weight`: numbers or animations.
  - `shadow`: true or false.
- **Held objects never vanish** (G1 bugs found while building the proof).
  - An explicit `gesture: none` on a character holding an item, including the giver before a `pass` and the
    receiver after it, dropped the object from the picture. It now becomes the hold pose.
  - A held item plus a non-holding gesture (point, fist) keeps the item in the free hand at the side.
  - The tiffin is now a three-tier steel dabba with side clips and a handle loop.
- **Telemetry** (`telemetry.rig_out`, sidecar field `chars[].rig`):
  - output px per unit, ground line, each sole's y, `air`, `crouch`, head centre and crown;
  - every joint (pelvis, chest, neck, shoulder, elbow, hand, hip, knee, ankle);
  - the bone lengths in px.
  - Sidecars grow from about 0.9 MB to about 1.6 MB per 25 to 30 s clip.
- **Gates and tools.**
  - `engine/rig_gate.py`:
    - telemetry checks `feet_on_ground`, `limbs_attached` and `height_ratio`;
    - a **pixel** measure that renders each character layer alone at 1080x1920 through the frame's camera and
      checks:
      - the lowest drawn row under each foot against the ground line;
      - each hand inside the body's 8-connected pixel blob (comic marks such as a sweat drop may float);
      - bone lengths.
  - `metrics.label()` / `components()` give connected components without scipy.
  - The direction checker gains `feet_on_ground`, `limbs_attached` and `height_ratio`.
  - CLI: `tools/rig_gate.py EPISODE [--every N] [--format2] [--json OUT]`.
  - `tools/frame_strip.py --overlay` draws the rig: skeleton, ground line, sole ticks and head centre.
- **Proof episode** `samples/v2_rig.yaml` ("Class Photo Ka Chakkar", 6 shots, 17.4 s), an original story:
  - Sir orders a height line-up.
  - Five students stand on one ground line at one scale and tiny Chintu can't be seen.
  - Pappu ducks to look shorter (crouch 0 to 0.7) while Bunty laughs.
  - Mummy marches in and hands Chintu his steel tiffin, shifting her weight.
  - The principal points at the tiffin while Chintu cowers.
  - Tommy photobombs from behind the row.
- **Tests**: `tests/test_engine_v2_rig.py`, 61 tests:
  - feet in pixels for 11 figures × 4 facings × 6 moods × 4 times × 2 scales;
  - each foot with stance, crouch and weight;
  - lift and air;
  - shake without sliding, bounce and crouch, hips dropping for a wide stance;
  - exact heights;
  - hands in the body blob for 10 humans × 25 gestures × 4 facings × with and without an item;
  - an unreachable reach, items never vanishing;
  - the shadow layer, the matte and the shadow opt-out;
  - rows and `ground`;
  - checker checks on 5 episodes;
  - the pixel gate on the sample;
  - fault detection (a sunk sole, a detached hand, a wrong height);
  - labelling.
- **Model sheets.** All 12 sheets and their goldens were redrawn and re-blessed. The intended change: feet on the
  floor line, exact body heights (Chintu's legs and torso are now 9 % longer), and contact shadows. Checked
  visually before and after (Chintu, Mummy, Tommy, Bunty). `characters/*.yaml` is unchanged.

### Gate numbers

| gate | result |
|---|---|
| Feet on the ground line ±1 px (pixels, the character layer rendered alone at 1080x1920) | PASS. v2_rig: 1396 foot contacts in 263 frames (every 2nd), max 0.6 px. v2_showcase: 728 contacts, max 0.6 px. Part 1 as format 2: 464 contacts, max 0.6 px. Telemetry sole vs ground: 0.00 px on all three renders. Unit sweep: 0 px for all 11 standing figures in every facing and mood (was 7 to 13 px). |
| Face-height ratio = height ratio ±5 % (same scale, face height above the own ground line) | PASS. v2_rig: 918 pair-frames, max 2.07 %; the line-up includes Chintu, height 0.66. Showcase: 293, max 2.34 %. Part 1 v2: 102, max 0.60 %. Rest pose: exact, error below 1e-9. The remaining error is acting (breathing, lean, cower). Deliberate crouches above 0.3 are left out of the check: Pappu ducks on purpose in 03. |
| No floating hands (forearm always connects) | PASS. Pixels: 1642 / 1536 / 1360 hands checked in v2_rig / showcase / Part 1 v2, 0 outside the body blob. Bone lengths max error 0.15 to 0.17 px, which is the 0.1 px telemetry rounding. Unit sweep: 2000 gesture poses, 0 detached. |
| Legacy SSIM ≥ 0.99 vs G0 goldens | PASS. part1 732/732, horror_sample 434/434, motivational_sample 464/464 frames, SSIM min 1.000 and mean 1.000 (`videos/v2_proofs/G2/legacy_ssim_gate.json`). |
| Direction checker, the three G2 renders | pass: output format, skill zone, platform box (0 faces out), feet_on_floor, feet_on_ground, limbs_attached, height_ratio, frame-1 motion, no still second, loudness −14.0 LUFS. fail: zoom_punch (known, a later stage). |
| Full test suite | 532 passed, 1 skipped (471 + G2's 61). |

### Timings (load about 3.5)

- **Warm single-frame preview at 1080x1920**, including episode load and PNG write:
  - v2_rig: median 0.085 s, max 0.087 s;
  - showcase: median 0.084 s;
  - legacy Part 1: 0.058 s.
- **Drawing one frame**: 7.5 to 9.8 ms.
- **Full render** with 6 workers and the matte on every 6th frame, in seconds of render per second of video:

  | clip | video | render time | s per s |
  |---|---|---|---|
  | v2_rig | 17.4 s | 4.0 s | 0.23 |
  | showcase | 24.7 s | 5.9 s | 0.24 |
  | Part 1 v2 | 30.5 s | 7.8 s | 0.26 |

  At G1, under heavier load, the same clips took 0.39 to 0.41 s per s.
- **Pixel rig gate**: about 6 to 7.5 s per clip at every 2nd frame.

Proofs in `videos/v2_proofs/G2/`:

| file | contents |
|---|---|
| `{v2_rig,v2_showcase,part1_v2}_1080x1920_30fps.mp4` | proof clips, each with its `.direction.json` sidecar and `.matte.npz` matte file |
| `*_strip_4fps.png` | frame strips with the telemetry and rig overlay |
| `*_shots.png` | shot sheets |
| `keys_*/` | full-size key frames |
| `rig_overlay_*/` | full-size key frames with skeleton, ground lines and sole ticks |
| `*.rig_gate.{txt,json}` | pixel gate results |
| `*.direction_report.{txt,json}` | direction reports |
| `*.timing.json` | render timings |
| `legacy_ssim_gate.json` | legacy SSIM gate result |

### Known issues

- **Zoom punch on every shot** (the checker fails it). This belongs to the camera stage, S13.
- **The safe box can still pull a figure off its row.**
  - A short figure, such as a dog or a kid, whose face would sit below the platform safe box steps back up the
    floor at the row's scale. It then stands a little higher than its row.
  - Tommy in a front row ends up looking big for where he stands. In `v2_rig` 06 he was placed behind the row
    instead.
  - The face-height check is per character, so it is unaffected. A real fix is a perspective-aware fit that also
    shrinks the figure when it steps back (S5 framing).
- **Legacy props still float.** Format-1 free props carried into v2 (the phone in Part 1 `s07_sir_phone` and `05_bunty`)
  still hang in the air. Attaching props to hands or surfaces is S9.
- **Point length.** Pointing still uses a fixed reach and stops at the target's chest (S8). In wide shots with
  three people, Sir's pointing arm crosses Bunty.
- **Deep crouch reads as a squat.** At `crouch` above about 0.6 the knees splay outwards, which suits the gag but
  is not a clean kneel. A proper sit or kneel pose needs a chair or floor contact for the hips (S10 / 8.14).
- **Sidecar size.** The rig records grow the sidecar by about 0.7 MB per 30 s clip.
- **Contact checks are static.** Feet don't slide yet because no one walks. Foot-plant drift checks come with the
  walk cycle in S6. `lift` and `feet` are ready for it.
