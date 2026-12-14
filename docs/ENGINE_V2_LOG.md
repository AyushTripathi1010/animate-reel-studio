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

## G3: shot sizes and angles as camera framing (S5)

A format-2 shot with `size:` or `angle:` is now framed by a 2.5D camera instead of the G1/G2 slot layouts. Shots
with only `type:` keep the staged slots unchanged (all G1/G2 tests and proofs still pass), and format-1 episodes
use the legacy path untouched (SSIM 1.0).

### What was built

- **`engine/framing.py` (new): the S5 camera.**
  - Sizes: `wide`, `full`, `medium`, `close-up`, `ecu`, `insert`, `two-shot`, `ots`, `pov`, `split`.
  - Angles: `eye`, `low`, `high`, `dutch`, `top`.
  - Keys: `focus` (a cast id, a list of ids, `{who, part}` with part face / eyes / mouth / hand / item, or a
    location detail such as `clock`), `over`, `pov: {mask, of}`, and `split: {layout, panes}`.
  - The cast stands in one row on the location floor. The camera is a multiplane rig with layer depth
    λ = k/K0:
    - **Dolly by default.** Each layer is magnified by 1/(1 - λ·dolly), so the room grows less than the subject.
      A "zoom" lens is used for inserts on wall details.
    - **Camera height per angle** (eye 1.0, low 0.35, high 1.65 × the subject's eye height). It is applied as a
      per-layer vertical shift, with a floor layer fitted through the stand line and the subject's feet.
    - **Low and high angles** add a keystone pixel warp (7 %). If the horizon misses its band, the camera keeps
      going lower or higher until it is inside (`framing.solve`).
    - **Dutch** is a roll of 8-15° (default 11°, signed per shot). `{type: dutch, roll: -12}` sets it.
    - Camera moves (push-in, pull-out, slow-zoom, pans, shake, an opt-in zoom punch) run on top of the solved
      framing.
  - The solver picks magnification and position per size from the bands below. It keeps the subject inside the
    platform safe box for the whole camera move and keeps the frame on the drawn set. It never trades the
    subject's safety for the set edge.
  - Other characters are either fully inside the safe box or fully off the frame. The solver first tries a small
    pan, then culls. Nothing is ever cut by the edge of the frame.
  - **OTS**: the foreground figure is drawn from behind (new `rig.draw_back`: back of the head with hair per
    style, back seam or hood) and cut by the frame edge.
  - **POV masks**: phone (bezel, thumbs, status bar), peephole, doorway, binoculars, keyhole. All are original
    flat art.
  - **Split**: two viewports (`rows` or `cols`), each with its own background, cast, size and angle. Faces look
    inward by default.
- **`engine/topview.py` (new): `angle: top`, a plan view of the room.**
  - Classroom plan: planks, window light, board wall, door, teacher's desk with chai, six desks of students (one
    asleep, two whispering), and the turning fan's shadow. Home plan: tiles, sofa, tulsi, rug, fan shadow.
  - Every character has a top-down drawing (hair style, cap, dupatta, held item, gesture arms, mood marks). Dog
    and ghost have their own.
  - Sizes zoom on the subject's head. Heads stay in the safe box through the camera move.
- **Old shot types map onto sizes** (`framing.TYPE_ALIAS`; table in EPISODE_FORMAT.md):
  - close-up and reaction → close-up
  - two-shot and face-off → two-shot
  - phone-screen → pov (phone)
  - doorway → full
  - group and wide → wide

  The telemetry header reports `size`, `angle`, `framing` (camera / staged / legacy) and `focus` for every shot.
- **Schema**:
  - New shot keys are validated for format 2; format 1 gets a warning.
  - Split-pane casts are normalised, and their characters join the episode's character list.
  - A shot with `size:` and no `type:` gets the type of its size for type-based defaults. This is marked
    `_type_auto` so `dump_episode` drops it again.
- **Direction checks** (`engine/direction_check.py`):
  - `shot_sizes`, `angles` and `neighbour_shots` are new. `neighbour_shots` checks that size or angle changes,
    or that the face height changes by at least 1.3×, and that SSIM across the cut stays below 0.7. A
    same-size reverse shot is a warning. It is no longer listed as pending.
  - Safe-zone checks skip faces the camera framed off the frame on purpose (`offscreen`) and the OTS foreground
    (`back`). For ECU and insert shots they check the framed feature box (`key`) instead of the face.
  - The rig gate now handles split panes (it measures inside the viewport). Feet-on-ground compares each sole
    with the ground line at its own x under a dutch roll (`sole_ground`); the pixel sole column test skips
    rolled frames.
- **Sample** `samples/v2_sizes.yaml`, "Aloo Paratha Ka Rahasya": 14 shots, about 38 s. It uses every size and
  every angle, and no two neighbouring shots share both.
- **Docs**: EPISODE_FORMAT.md has new shot rows and a "Shot sizes and angles" section with the alias table.
  `gen_format_doc --check` is clean.
- **Tests**: `tests/test_engine_v2_framing.py` has 45 tests.

### Size bands (recalibrated for 9:16 and big-head cartoon proportions; head ≈ 1/3.6 of height)

| size | band (1080x1920) | v2_sizes measured |
|---|---|---|
| wide | tallest figure ≤ 45 % H | 0.41 |
| full | face 10-25 % H, ankles in frame, head top ≥ 5 % H | face 0.19, feet 0.96, top 0.16 |
| medium | face 24-38 % H, frame bottom between hips and knees | 0.32 (pelvis 0.87 H, knees 1.13 H) |
| close-up | face 38-58 % H (or ≥ 72 % W for wide faces) | 0.42, 0.44 |
| ecu | feature ≥ 40 % W | 0.62 (mouth) |
| insert | object ≥ 30 % of the frame, faces < 10 % H | 0.40 / faces 0.08 |
| two-shot | two faces, each 8-30 % H | 0.16 / 0.16 (dutch) |
| ots | foreground 18-42 % W, subject face 18-40 % H | 0.38 / 0.30 |
| pov | mask present | phone, doorway |
| split | 2 viewports, face ≥ 40 % of the pane's safe area (shorter side), facing inward | 0.68 / 0.91, inward |

- Animals and creatures (no human hips) pass "full" with the whole figure in frame at 30-80 % H.
- The gap analysis's 22-40 % close-up band was written for adult proportions. With these heads, 22 % is a medium.

### Gate numbers

- **Size bands**: 14/14 camera shots in v2_sizes pass on ≥ 90 % of frames (actually 100 %). The robustness
  matrix also passes: bunty, sir, dadi, principal and riya × 2 locations × every size, plus tommy and chudail
  across wide to ECU (`test_size_bands_*`).
- **Horizon and roll per angle**: 14/14 pass.
  - Eye: horizon within 6 % H of the subject's eye line. Measured offsets -0.02 to +0.03.
  - Low: horizon ≥ 65 % H (measured 0.71 and 1.30). High: horizon ≤ 35 % H (measured -0.35).
  - Dutch: 11.0°. Non-dutch roll is 0.
  - Wide, ECU and insert are checked by camera height instead, because their eyes or horizon are often out of
    frame.
  - The angle matrix (4 people × 5 sizes × 4 angles) passes.
- **Neighbouring shots**: 13/13 cuts change size or angle. The highest SSIM across a cut is 0.59 (gate < 0.7).
  Synthetic tests cover the repeat (fail), reverse (warn), face ratio, SSIM fail, and a real encoded video.
- **Safe box**: 0 faces out (platform box and skill zone), 0 of 14 shots. ECU and insert feature boxes are in
  the box; culled neighbours are inside or fully off.
- **Direction report on the proof clip**:
  - 13 pass, 0 fail, 0 warn, 1 manual, 7 not-checked (later stages).
  - Frame-1 motion 1.92; no still second; -14.0 LUFS; feet on ground 0.00 px.
- **Rig pixel gate** (every 2nd frame): feet max 0.6 px, 0 floating hands, bones 0.15 px, height ratio max error
  1.47 %.
- **Legacy SSIM gate** (`tools/golden.py check`): part1, horror and motivational all at SSIM min 1.0 (gate 0.99).
- **pytest**: 577 passed, 1 skipped. The baseline was 532 + 1; there are 45 new tests. One G0 harness assertion
  changed, because `neighbour_shots` is no longer "not-checked".

### Timings (load about 3 to 4, voice bake-off running)

- **Single-frame preview, warm, 1080x1920**: the target is under 0.3 s.
  - The 14 sample shots take 0.04-0.09 s.
  - The 40 contact-sheet frames (every size × angle, every POV mask, split) take mean 0.015 s and max 0.047 s.
- **Full render**: v2_sizes (38.2 s, 1145 frames, 6 workers) took 10.0 s, which is **0.26 s per second of
  video**. This matches G2 (0.23-0.26).
- The dry-run direction telemetry for the 348-shot matrix takes about 0.5 s.

Proofs in `videos/v2_proofs/G3/`:

| file | contents |
|---|---|
| `v2_sizes_1080x1920_30fps.mp4` | proof clip, with its `.direction.json` sidecar and `.matte.npz` matte file |
| `v2_sizes_strip_4fps.png`, `v2_sizes_shots.png` | frame strip with overlay; shot sheet |
| `keys_v2_sizes/` | full-size key frames |
| `sizes_x_angles_sheet.png` | wide / full / medium / close-up / two-shot × eye / low / high / dutch / top |
| `special_sizes_sheet.png` | ECU eyes and mouth; inserts (item, clock, home photo); OTS and its reverse; the five POV masks; split rows and cols; old type phone-screen (staged) |
| `v2_sizes.direction_report.{txt,json}`, `v2_sizes.rig_gate.{txt,json}` | reports |
| `v2_sizes.timing.json`, `preview_timing.json`, `legacy_ssim_gate.json` | timings, legacy gate |

### Known issues

- **Inserts on a held item work for people only.** Dog and ghost rigs don't draw held items. The schema warns
  when `focus: {part: item}` names someone who holds nothing.
- **A low wide can't go very low.** The horizon loop can push the camera to about 4 % of eye height, which
  flattens the floor to a thin band. That reads correctly as "looking up", but the floor texture is lost.
- **Keystone is a post warp (7 %).** It doesn't re-solve perspective per layer, so in a high-angle medium the
  desks in the background lean slightly more than a real lens would show.
- **Culled neighbours can leave a sliver.** A face framed off the frame on purpose can still leave an arm or a
  belly at the edge (13_riya: Pappu's arm). This is allowed by the rule (the face is fully off), but it can look
  untidy. A body-aware cull or nudge belongs with S12 layering.
- **The top view is a schematic plan.** Furniture other than desks, sofa and plant isn't drawn top-down. Top-view
  characters have no rig records, so the rig gate skips them. The wide plan shows the board wall as a thin strip
  only.
- **The OTS foreground is always relaxed.** Its gesture and held item are dropped so the back reads cleanly. Its
  hair is drawn from the character's hair style, but caps and dupattas from behind are simplified.
- **Wide and ECU/insert "eye" angles are measured by camera height, not by the horizon line.** In a wide the
  camera sits at adult eye height, not the speaker's (a dog speaking in a wide is still filmed from adult height).
- **The shot sheet shows the inferred type.** `frame_strip` labels a camera shot with its inferred `type` (for
  example "two-shot" for medium), not its size. The sidecar has the right size.

## G3 fixes after the checker's review (cast dropped from wides)

The checker failed G3 because the camera silently left people out. In 01_sir (wide, push-in 0.06) Riya, who holds
the tiffin, was not drawn. A probe of 30 wides dropped someone in 12 of them, and nothing reported it.

### Root causes and what changed

- **The move's safe region was wrong when the zoom centre is outside the safe box** (`engine/framing.py`).
  - A wide zooms about the cast's feet, which sit below the safe box. Shrinking the safe box about that point
    moved its bottom edge *down*, so a face could sit below the box at zoom 1.
  - `_cull` then saw the face outside the box at t=0 and removed the character.
  - The new `move_region()` is the safe box at rest intersected with the safe box at the move's full reach. The
    zoom is linear about a fixed point, so these two ends bound every frame in between.
  - All framing constraints are now set on the camera at rest (`rest_dyn`: roll only) plus that region. Before,
    they used `dyn(t=0)`, which double-counted a pan and took a pull-out at its zoomed end.
  - Pans under a dutch roll now count both screen components.
- **Each face in the solver uses its own depth.** The subject boxes carry their layer (`(box, lam)`), so figures
  at different depths are mapped correctly.
- **A wide never leaves anyone out.** If any cast member would be culled (other than the POV owner), `_solve`
  re-solves with the camera pulled back (`wide_pull` × 0.92 per step). In practice the corrected region already
  fits everyone.
  - The wide's magnification also caps the tallest figure's screen bounds at 44 % H at the move's full reach,
    including the dutch roll's bigger bounds (`WIDE_FIG_REACH`).
- **Body-aware cull** (13_riya stray arm). A non-focus figure is either fully in (face inside the safe region
  for the whole move) or fully out. Fully out means its face, body, hands and held items are all off the frame
  in every extreme move state.
  - Anything in between is pushed off by a small pan or left out with a reason.
  - 13_riya is now a **two-shot** in the sample, because Pappu's laugh is part of the beat. A medium would frame
    him out, and the new check warns about exactly that.
- **Reasons recorded in the sidecar.** Each frame's `cam` record now carries:
  - `absent`: `[{id, i, why, mood, held?, gesture?, pane}]`, where `why` is one of `pov-owner`, `too-near`,
    `framed-out` or `not-on-stage`;
  - `cull`: the ids the camera left out.

  The top view records reasons too.
- **New direction check `cast_visibility`** (`engine/direction_check.py`). It compares the episode's shot cast
  (split panes included) with who the telemetry draws.
  - **fail**: a cast member missing with no reason; anyone left out of a wide (culled, too near, or framed off
    the frame); a focus character left out.
  - **warn**: a tighter size frames out someone who carries the beat (holds an item, or has a non-idle mood or
    gesture).
  - **pass**: the POV owner, the OTS foreground (drawn from behind), and anyone before their entrance or after
    their exit.
- **Medium keeps gesture hands in the frame** (04_bunty).
  - A medium now pulls back, inside its band, until the gesture hands fit the frame (2 % inset). The floor is a
    face of 25.5 % H, with the knees at least 2 % below the frame bottom.
  - A point is excluded, because it may aim off screen. Hands are kept per side of the head.
  - When the hands cannot fit inside the band (hands-up on 9:16), the span of face and hands is centred, so both
    hands are cut evenly.
  - 04_bunty: the hands went from -142..82 / 958..1182 (cut 142 and 102 px) to -40..157 / 927..1124 (cut 40 and
    44 px). A wave or thumbs-up now fits entirely.
- **Full size keeps the soles in the frame through the move.** A push-in pulls back first.
- **Eye level is measured on the staged figure.** Camera height = the figure's eye height over its ground's
  depth below the horizon. Before, it came from the character's YAML height, which is wrong in a crowded row that
  shares a smaller scale. A medium on Bunty in a cast of 4 had its horizon 7-10 % off his eyes; it is now 0.2 %.
- **The low/high horizon loop uses the worst frame of the move** (`cam.horizon_span`), not t=0. A zoom-punch's
  zoomed first frame had let rest frames miss the band.
- **The dutch side flickered between render workers (found while re-checking).** The default roll sign came
  from Python's `hash(shot id)`, which is salted per process. The spawned workers disagreed: the attempt-1
  sidecar has 07_pappu at both +11 and -11 degrees. It now uses `zlib.crc32`, and the new render has a single
  roll in every shot. A regression test runs three hash seeds.
- **Riya's hair parting** (also mummy and dadi: bun, ponytail, braid, long). The parting is clipped to the hair
  cap, 2.2 line widths above the hairline, so it never reaches the forehead. Sheets and goldens for riya, mummy
  and dadi were re-blessed after a visual check.

### Gate numbers

- **The checker's probe** (30 wides: classroom and home; casts of 3 and 4; static, push-in 0.04 and 0.08,
  pan-left, slow-zoom 0.08): **0/30 drop anyone** (before: 10/30 with my reproduction, 12/30 by the checker).
- **Stress probe** (`videos/v2_proofs/G3/cast_probe.py`, results in `cast_probe_before_after.txt`):
  - 400 wides: classroom and home; casts of 3, 4 and 5, one with the dog, one with the ghost; 10 moves (static,
    push-in 0.04/0.08/0.1, pull-out, pan-left, pan-right 80, slow-zoom 0.08, shake 6, zoom-punch); eye, low,
    high and dutch.

  | check (400 wides) | before | after |
  |---|---|---|
  | cast_visibility fail items | 258 | **0** |
  | faces out of the safe box | 204 | **0** |
  | size band | 394/400 | **400/400** |
  | angle | 394/400 | **400/400** |
- **The same stress probe for the other sizes.** Faces out of the safe box: full 50→0, medium 72→0,
  close-up 120→0, two-shot 100→0, OTS 44→0.

  | size | size band, before → after | angle, before → after |
  |---|---|---|
  | full | 216 → 390 | 316 → 400 |
  | medium | 364 → 358 | 206 → 394 |
  | close-up | 259 → 292 | 199 → 394 |
  | two-shot | 316 → 322 | 263 → 301 |
  | OTS | 244 → 244 | 210 → 398 |
- **Proof clip `v2_sizes`** (re-rendered):
  - direction report: 16 pass, 0 fail, 0 warn (the new `cast_visibility` passes), 1 manual, 7 not-checked;
  - 01_sir: all four characters and the tiffin are on screen in all frames;
  - size bands: wide figure 0.408 H, close-ups 0.416 and 0.449, medium 0.281 (knee 1.017 H), full 0.188,
    two-shots 0.156/0.161 and 0.116/0.122, OTS 0.295 (foreground 0.375 W);
  - angles 14/14; neighbour shots 13/13, max SSIM across a cut 0.56; safe box: 0 faces out;
  - frame-1 motion 1.97; -14.0 LUFS.
- **Rig gate** (every 2nd frame): feet max 0.6 px, 0 floating hands, bones 0.147 px, height ratio max 1.47 %.
- **Legacy SSIM** (`tools/golden.py check`): part1 732/732, horror_sample 434/434, motivational_sample 464/464;
  SSIM min 1.0 and mean 1.0.
- **pytest**: 587 passed, 1 skipped. 10 new tests:
  - the move region;
  - wides keeping the whole cast through every move (both locations);
  - the sample's Riya and tiffin;
  - cull reasons in the sidecar;
  - the cast_visibility verdicts;
  - the check catching a simulated cull in a wide;
  - offscreen neighbours fully off the frame;
  - medium gesture hands;
  - the dutch side being the same in every process.

### Timings (load about 2.9)

- Full render of v2_sizes: 38.2 s of video, 1145 frames, 6 workers, 10.1 s = **0.265 s per second of video**.
- Warm single-frame preview: 0.005-0.045 s for the 14 sample shots; 40-frame contact sheet mean 0.015 s, max
  0.048 s.

Proofs: `videos/v2_proofs/G3/` (the first attempt is in `_attempt1/`).

### Known issues

- **Hands-up in a medium on 9:16 cannot be fully in frame.** Keeping the medium's knees out puts the face at
  about 28 % H, and the hands then span about 1.1 frame widths. The cut is now even and small (40 px of a 200 px
  hand). A shrug in a medium is cut entirely.
- **Size bands under large moves on tight sizes.** A zoom-punch (default 0.2) or an 80-unit pan on a dutch
  close-up, medium or OTS can push the face out of its band for part of the shot (stress-probe numbers above).
  The solver keeps faces safe first. Fitting the band at both ends of a big move is not attempted.
- **Two-shots with two very different eye heights** (a dog and an adult, five-person rows) meet the eye/low
  angle in 301 of 400 stress cases. The horizon can pass through only one subject's eyes.

## G3 shot sizes: fixes after the second check

The checker found size bands missed with no camera move (OTS 10/40, two-shot 8/40) and with default moves
(close-ups under a default pan or a dutch push-in, some mediums and fulls). It also found that the earlier
"Still open" note was inaccurate: it blamed only big moves. The causes and fixes are below. All changes are in
`engine/framing.py`, plus two small consumers in `engine/direction_check.py`.

### Root causes and fixes

- **OTS foreground placed before the roll and measured on the wrong box.**
  - The foreground was positioned from half its face width, then rolled 11 degrees about the subject. A head
    low in the corner swings sideways, so in 204_sir Bunty's head reached x 454-1551.
  - The dog, the ghost's cast and dadi had bodies wider than their heads, which gave 0.444 W.
  - **Fix:** `_place_ots` now solves the head position on the finished rest frame. A bisection on the head's
    x, through the roll and the keystone, makes the drawn back-view silhouette (face and body of the back pose,
    `back_box`) cover `OTS_FG_W` = 30 % of the width.
- **The OTS width metric was unreliable under a roll.**
  - Telemetry `visible_w` used the axis-aligned bounds of the rolled body box, which inflated it to 1.0.
  - **Fix:** it is now `framing.ots_visible_w`: the silhouette as a polygon, keystoned and clipped to the frame,
    x extent / width. The solver and the telemetry use the same function.
- **The default OTS `over` could be the dog.**
  - **Fix:** `_ots_pick` chooses the nearest human at least 0.8 of the subject's height. It falls back to any
    human, then to anyone.
- **Two-shot partner was the first cast entry.** In a row of four or five, that person can stand at the far
  end, and the pair then cannot fit 9:16 at 8 % H. That caused 6/10 high-angle misses.
  - **Fix:** the default partner is the speaker's nearest neighbour.
    - It must be in the same row (depth within 15 %).
    - It must not cover the speaker's face from in front. The fifth cast member stands in the back row, and
      pairing that person with the one in front hid them.
  - An explicit `focus: [a, b]` is kept.
- **Two-shot gesture hands counted as key action.** This made 13_riya loose (faces 0.116/0.122, about 37 % empty
  floor).
  - **Fix:** hands that hold a prop stay in the safe box. Gesture hands now follow the medium's rule: kept
    inside the frame when a pull-back of up to 15 % allows it, otherwise cut.
  - When the pair is still looser than a medium, the spare height is split 45 % headroom / 55 % floor
    (`TWO_SHOT_HEADROOM`), so the pair no longer hangs at the top.
  - 13_riya is now 0.146/0.155 with the feet at 0.85 H.
- **Moves were not checked against the band.** The solver kept faces in the safe box at the move's full reach
  and only ever shrank, so it never checked the band.
  - A default 50-unit pan on a wide-haired or dutch close-up leaves too little width for a 38 % face.
  - A push-in grows a kid's medium or full face past the band's top.
  - **Fix, two parts:**
    1. `_solve` caps the magnification so the face stays under the band's top at the move's largest zoom.
    2. `solve` checks the band at every extreme state of the move (`band_eval`, which mirrors
       `direction_check.size_metrics`: true height under the roll, the close-up and animal alternatives, the
       medium's hip/knee cut, the full's soles and head top, and the OTS foreground width). If the band fails
       with the move but holds without it, the move's amount is bisected (6 steps) down to the largest share
       that holds. This works like an operator shortening a pan on a tight shot.
  - The fit is recorded as `cam.move_fit` `{move, asked, used, share}` in the telemetry, and shown on the
    shot_sizes item.
  - A band that fails even without the move keeps the asked move, because the move is not the cause.
  - `MOVE_DEFAULTS` now holds the move defaults in one place, shared by `Cam.dyn` and the reach.
- **Lower band edge was checked against the largest face.** The rest measure is the union of three sample
  times, which overstates the face. 19_sir rendered at 0.376 H while the solver saw ≥ 0.38.
  - **Fix:** `measure` keeps `face_min` (the smallest sampled face), and the lower edges are checked on it.
- **The focus order was inconsistent.**
  - The camera height was set on `who[0]` (the speaker), but `foc` was in cast order, so a two-shot sized and
    anchored on the other person.
  - The checker also measured the eye line on the first focus character in cast order. That gave a false
    dutch angle miss of -0.072 on a back-row speaker.
  - **Fix:** `foc` follows the focus order, the telemetry records `cam.focus`, and
    `direction_check._focus_chars` sorts by it.
  - `direction_check._true_h` now calls `framing.true_h`, so the solver and the checker share one measure.

### Gate numbers

- **The checker's probe** (`g3check/p.py` grid: 2 locations × 5 casts × 10 moves × 4 angles = 400 shots per
  size), re-run per size through `g3fix/p4.py`. The probe covers dog and ghost casts, push-in 0.04/0.08/0.1,
  pull-out, pan-left (default), pan-right 80, slow-zoom 0.08, shake 6 and zoom-punch, at eye, low, high and
  dutch.

  | size | band fails (before → now) | safe-box faces out | angle | cast_visibility fails |
  |---|---|---|---|---|
  | OTS | at rest 10/40, total 152/400 → **0/400** | 0 | 398/400 | 0 |
  | two-shot | at rest 8/40, total 78/400 → **0/400** | 0 | 301 → **398/400** | 0 |
  | close-up | 108/400 → **0/400** | 0 | 400/400 | 0 |
  | medium | 42/400 → **0/400** | 0 | 394/400 | 0 |
  | full | 10/400 → **0/400** | 0 | 400/400 | 0 |
  | wide | 0/400 → 0/400 | 0 | 400/400 | 0 |

- **Moves shortened by the fit** (share of the asked amount, mean over 10 casts):
  - Close-up, default pan-left: eye 0.88, low 0.71, high 0.73, dutch 0.41. Pan-right 80: 0.28-0.62.
  - Close-up push-in: dutch 0.77. Eye, low and high need no fit.
  - Close-up zoom-punch: eye 0.86, dutch 0.40.
  - Medium: only dutch pans and the high zoom-punch, at 0.86-0.98.
  - Full: only dutch pan-right 80, at 0.94.
  - Static shots never get a fit.
- **Band probe clip** `videos/v2_proofs/G3/band_probe*` has 24 shots: the checker's 10 OTS and 8 two-shot
  failures plus 6 default-move cases.
  - shot_sizes **24/24**: OTS fg_w 0.291-0.300, two-shots 0.119-0.196, close-ups 0.359-0.409.
  - angles 24/24, safe box 0 faces out, cast_visibility pass.
  - The neighbour_shots and frame1_motion fails are expected for a probe that repeats sizes and opens static.
- **Proof clip `v2_sizes`** (re-rendered):
  - direction report: 16 pass, 0 fail; shot_sizes 14/14; angles 14/14; neighbour 13/13 (max SSIM 0.56);
    safe box 0 faces out; -14.0 LUFS.
  - OTS fg_w 0.295; two-shots 0.156/0.161 and **0.146/0.155**.
  - rig gate: feet max 0.6 px, 0 floating hands, bones 0.161 px, height ratio max 1.47 %.
- **Legacy SSIM** (`tools/golden.py check`): part1 732/732, horror_sample 434/434, motivational_sample 464/464,
  all at SSIM min 1.0.
- **pytest**: 593 passed, 1 skipped. Six new tests:
  - 18 failing probe shots hold their band in every frame;
  - the OTS width is solved through the roll, and the polygon measure is checked against inflated bounds;
  - the default `over` is a human shoulder;
  - the two-shot partner and the focus order;
  - the move fit is recorded, and static shots are untouched;
  - the loose two-shot is no longer hung over the floor.

### Timings (load about 4.5)

- v2_sizes full render: 38.2 s of video in 10.2 s with 6 workers = **0.27 s per second of video**.
- band_probe: 48 s of video in 16.8 s = 0.35 s per second of video.
- Solve per shot including the move fit: 0.8-2.4 ms.
- Warm single-frame preview: max 0.045 s (v2_sizes) and 0.047 s (band_probe). First frame including the
  solve: max 0.056 s.

Proofs: `videos/v2_proofs/G3/`: v2_sizes and band_probe mp4, strips, shot sheets, key frames, reports and the
rig gate. The previous attempt is in `_attempt2/`.

### Known issues

- **Moves are shortened on tight dutch shots.** A dutch close-up keeps only about 40 % of a default pan or
  zoom-punch: the rolled face's bounds use most of the safe width. This is recorded in `move_fit`. A writer who
  wants the full move should use a medium or drop the dutch.
- **Angle misses that remain** (unchanged from before; not part of this gate's failures):
  - Low angles on Tommy with pans or a zoom-punch (medium 6/400, OTS 2/400). The camera cannot go far enough
    below a dog's eye line.
  - Two two-shots whose pair has different eye heights (back row plus front row).
- **A five-person cast puts the fifth member in a back-row slot** behind the row (`stage2.slot_v2` fallback).
  Two-shots now avoid pairing that person with whoever covers them, but a wide still shows them small at the
  back.
- **13_riya:** Riya's gesture hand still overlaps a back-row desk in 2D. This is a nit, not blocking.

---

## G4: walk cycle, track camera and parallax (S6)

### What was built

- **Walk cycle** (`engine/walk.py`, new). A format-2 cast entry takes `walk:`.
  - Walk to a mark: `{from: off-left, to: 300, start, end, pace, steps, lead, facing}`. Walk through the shot
    (walk-and-talk): `{dir: right, pace}`.
  - No foot sliding, by construction. Every footfall lands on a fixed design point and stays there until that
    foot lifts. The swing foot moves between plants with zero speed at both ends and an arc lift. The body
    follows the midpoints of the planted feet through a monotone cubic.
  - A walk to a mark is a half step, then whole steps. The step length is solved so an integer number of steps
    puts the arriving foot exactly on the mark. A shorter settle step (0.85 of a step) brings the other foot
    alongside, and the pelvis overshoots and settles back (a damped half wave).
  - When the shot is short, the walk arrives 0.45 s before the shot ends. The cadence changes first, and the
    step count changes only when the cadence leaves 0.3-0.85 s per step, so strides stay natural.
  - A walk in from off the frame starts two steps earlier, out of sight, and is at full speed at the frame edge
    at `start`.
- **Bob, arms, lean and facing.**
  - Bob: an explicit hip height (`make_pose(walk_hip=...)`). The top is the double-support height at the worst
    moment (trailing-foot lift-off, `walk.ds_height`). The dip is lowest just after contact and is 2 % of the
    standing height, so every character bobs the same share whatever its legs.
  - Arms swing opposite the legs (relaxed, empty hands only). The torso leans into the walk.
  - The body turns 0.8 into the walk, and the head leads by 0.1 s. A walker talking to someone behind looks back.
- **Turn on the spot.** Each shoe keeps the facing it was planted with (`make_pose(feet_f=...)`, used in
  `rig.draw_shoe`), so a planted shoe never re-points on the ground. After arriving, when the rest facing differs
  from the walk facing, each foot lifts in place in turn and comes down facing the new way. Before this, the
  shoe mirrored on the ground when the body turned past front: a 10-14 px centroid jump in one frame.
- **Walkers together** walk at one speed and cadence (the leader's: the tracked walker, or the first), a third
  of a step out of sync (`GAP` = 0.3). A much shorter walker takes two quick steps per leader step.
- **Track camera** (`camera: {move: track, who: bunty}`, `engine/framing.py`).
  - The walk offset is carried in `eoff`, like an enter move, so layout and the camera solver frame the
    character at its mark. The camera trucks with the walker: every layer is shifted by its depth factor
    `lam·m(lam) / (lam_t·m(lam_t))`.
  - The floor gets a shear that is exact both at the stand line and at the walker's ground.
  - Inside the wall layer, the window's outside view (far, 0.3 of the wall depth) and the ceiling fans (between
    the wall and the walker) get their own offsets. The order is far < wall < fan < walker.
- **Wider sets** (`engine/bg2.py`). The sets now extend past the 720 frame, so a track has something to scroll
  past.
  - Classroom wings: a door to the corridor, a notice board, a steel almirah, more windows, a planets chart, a
    dustbin, more students (a new `eat` mode: tiffin), and three fans.
  - Home wings: a showcase with crockery and a TV under a crocheted cover, a kitchen doorway with a curtain and a
    toran, a shoe rack, a wall plate, and a dining chair.
- **Footstep events.** Every footfall is an event `{t, who, i, foot, x, settle}`. They are recorded per frame in
  the sidecar and in the header `events`, ready for S16 foley.
- **Telemetry.**
  - `rig.aw` (world ankles, design units, before the camera) and `rig.wpx` (output px per unit).
  - `chars[].walk`: x, dx, speed, phase, planted, foot_x, T, L, mode, and `floor_gap` in a track.
  - `cam.track`: who, dx, px_per_unit, and per-layer shift and depth factor.
- **Gate** (`engine/walk_gate.py`, new; CLI `tools/walk_gate.py`, new).
  - Telemetry measures: `foot_slide`, `bob`, `phase`, `track_hold`, `parallax`, `footsteps`.
  - Pixel measures:
    - `pixel_slide`: the planted shoe's sole-band centroid in the character layer drawn alone, against the
      screen move of its floor point.
    - `pixel_scroll`: phase correlation of the set layer between two frames, against the walker's move × the
      wall's depth factor.
- **Direction checker.** New items:
  - `foot_slide` covers every planted foot of every v2 character, not only walkers.
  - `walk` checks bob, out-of-step and footsteps.
  - `track` checks the hold and the parallax.
  - The `contact` item now names only hands and objects (S8/S9). Feet are automated.
  - A walker on its way in or out is exempt from the skill face zone and from the wide's cast-visibility rule.
  - The telemetry and pixel feet-on-ground gates no longer count a walker's swinging foot as a contact.
- **Fixes along the way.**
  - **G2 known issue:** an animated `crouch` moved the stance feet. The stance now uses the shot's deepest
    crouch (`stance_crouch`), so the feet stay planted.
  - **Schema:** `walk` (format 2; format 1 warns that it is ignored) and `camera: track` (format 2 only; `who`
    must be in the cast; a warning when nobody walks). Both are documented in EPISODE_FORMAT.md.
- **Proof episode:** `samples/v2_walk.yaml`, "Late Latif" (original). The shots are:
  1. A late Bunty sneaks in from the door while Sir calls the roll.
  2. A medium alibi.
  3. Two walk-and-talk track two-shots, eye level and low.
  4. Mummy walks in at home.
  5. A close-up reaction.

### Gate numbers (proof render, sidecar telemetry, `tools/walk_gate.py`)

| gate | target | result |
|---|---|---|
| Planted-foot slide, telemetry (world ankle × px per unit, every v2 character, every frame) | ≤ 0.5 px/frame | **0.000** px over 1486 planted-foot frame pairs (also 0.000 on v2_rig, v2_showcase and v2_sizes, crouches included) |
| Planted-foot slide, pixels (drawn sole vs its floor point) | ≤ 0.5 px/frame | **0.083** px max over 598 pairs (walk-in 0.076, track 0.083 and 0.081, home 0.0) |
| Body bob, head height peak to peak per step / standing height | 1-3 % | **1.96-2.56 %**: walkers 2.03/2.09/1.97/1.96/2.10 %. The 2.56 % is Bunty under the walk-in's 8 % push-in, where the camera's growth adds to the bob |
| Background scroll = walker speed × depth (pixels, wall band, 12 frame pairs) | ±2 % | **max error 1.04 %** (eye-level track 0.33-0.47 %, low-angle track 0.14-1.04 %) |
| Layer depth factors (telemetry): far / wall / fan | far < wall < fan < 1 | 0.130 / 0.462 / 0.718 (eye) and 0.134 / 0.472 / 0.726 (low). Ratio error ≤ 0.04 % |
| Tracked walker on screen | ≤ 2 % W | **0.0 %** while it walks 962 and 1341 design units |
| Walkers out of step | 0.1-0.4 step | **0.30** both pairs |
| Footsteps on planted feet | all | 39 of 39 |
| Rig gate (pixels, every 2nd frame) | feet ±1 px | **PASS**: 592 contacts, max 0.5 px; 953 hands, none floating; bones 0.142 px |
| Direction check on the render | | **19 pass, 0 fail** (7 not-checked for later stages, 1 manual) |
| Legacy SSIM vs G0 goldens (part1, horror, motivational) | ≥ 0.99 | **1.0 / 1.0 / 1.0**, same frame counts |
| Tests | | **618 passed, 1 skipped** (25 new in `tests/test_engine_v2_walk.py`) |

### Timings

- Full render of v2_walk: 19.33 s of video in 5.61 s with 6 workers = **0.29 s per second of video**. This
  includes the matte every 6 frames and the sidecar.
- Warm single-frame preview at 1080x1920: 0.006-0.009 s; the low-angle track shot is 0.047 s.
- Walk plan: cached per shot. `walk.state` takes about 0.003 ms per walker per frame.
- `tools/walk_gate.py` with pixels: 3.4 s. Rig gate (every 2nd frame): 4.4 s.

Proofs are in `videos/v2_proofs/G4/`:

- the mp4, sidecar and matte;
- `v2_walk_strip_4fps.png` (overlay), `v2_walk_shots.png` and `keys_v2_walk/`;
- direction report, rig gate, walk gate and timing JSON/TXT;
- `legacy_ssim_gate.json`.

### Known issues

- **Only humans walk.** The dog and the ghost have `glide` walks: the body moves and no feet step. The dog has
  no ankle joints, so the slide gate does not measure it. A trot cycle for four legs is still to do.
- **Sets end.** The classroom and home sets are drawn over design x -1400 to 2200, but the dressing (windows,
  door, almirah, showcase and so on) only spans about -650 to 1450; past that the wall is plain. The wall
  scrolls at about 0.46 of the walker's speed (about 280 design units per second), so a track longer than about
  6 s reaches a plain stretch.
- **Static cast in a track shot** trucks with its layer, so it scrolls past. This is correct, but nobody walks
  past them or reacts.
- **Walk-out to off-left / off-right** still eases out and settles out of sight. It arrives 0.45 s before the
  shot ends; there is no "leave at speed" pre-roll as there is for a walk-in.
- **After a walk the feet stay fixed for the rest of the shot.** A later mood change that would widen the stance
  (cower, crouch) does not move them.
- **Animated `scale:`** (the legacy zoom-by-scale) in a format-2 episode is reported by `foot_slide`. The feet
  really do move over the floor. A scratch v2 copy of Part 1 shows 2-8 px/frame, plus a 357 px jump on a
  snatch. No shipped sample uses it, and format 1 is not checked (no world ankles).
- **Off-frame start points** use the camera at rest. Under a push-in or pan, the frame edge at `start` differs
  slightly. The walk-in in the proof becomes visible about 0.5 s after `start` at pace 0.8.
- **Gesture vs neighbour:** in the tight low-angle track two-shot, Bunty's `open-arms` hand reaches across
  Pappu's shoulder. Hand contact and clearance belong to S8/S9.
- **`pixel_scroll` measures the wall band.** The far window view and the fans are checked through the telemetry
  formula, not separately in pixels.
- **G3 explicit-focus cull** (not this stage): `size: full` with `focus: [a, b]` of two walkers can cut one at
  the frame edge. Use `two-shot` for walk-and-talk.

## G4 fix round (after the checker's FAIL)

The checker failed G4 on head snaps during walk-and-talk, a 3 px touchdown skid that the slide gate could not
see, and a poke staging issue. All are fixed at the root; proofs in `videos/v2_proofs/G4/` were re-rendered.

### What changed

- **Head snaps (`engine/stage2.py` `_walks`).** The look-back test compared the target's pre-framing, pre-walk
  face point with the walker's walked x, so the result flipped mid-walk (ht 0.8 -> -0.15 in one frame at f222,
  f265, f330, f372). Now:
  - `place_cast` records who the look target is (`target_st`), and `_walks` sets facing only after every walker
    has moved, comparing live root positions.
  - The look-back is a smooth weight (`_look_back`): 0 while the other is alongside or ahead, 1 once they are a
    band behind. The band is the distance their relative speed covers in 0.45 s (minimum 60 design units), so
    passing a standing speaker turns the head over about 0.45 s. Walkers walking together keep a constant offset,
    so their heads hold still: the one behind looks ahead (0.8), the one in front looks back (-0.15).
  - Turning into or out of a walk: `walk.head_weight` stretches the head turn so its peak speed is at most
    `HEAD_RATE` = 3.6 ht/s (0.12 per frame at 30 fps), instead of a fixed 0.25 s for any size of turn.
- **Gate gap: head turn.** Telemetry `chars[].ht` (v2 records, both framing paths). New
  `walk_gate.head_turn`: |change of ht| <= 0.15 per frame at 30 fps (scaled for other fps; preset override
  `direction.head_turn_max`). It is in `measure_episode` gates, the `tools/walk_gate.py` output, and a new
  direction-check item `head_turn`.
- **Touchdown skid (`engine/walk.py` `_foot`).** The lift reached 0 at 95 % of the swing while x was still
  easing in, so the sole sat on the floor and moved 1.4-2.9 design units for a frame before it was flagged
  planted. The lift is now `sin(pi w)^1.2` and reaches 0 only at w = 1, the frame x stops. Near the ends the lift
  falls off linearly and the x ease falls off quadratically, so when the sole is within contact tolerance the
  remaining travel is under 0.1 design units.
- **Gate gap: contact = sole on the ground.** `walk_gate._planted` (used by `foot_slide` and the direction check)
  now counts every foot whose sole is within 0.6 px of its ground line, and ignores the walk's `planted` flag.
  The slide is the move along the floor (x): a sole just leaving or meeting the floor moves up to 0.6 px
  vertically, which is a lift (`feet_on_ground` checks the vertical). `pixel_slide` also measures unflagged
  contacts. The floor point under a still-moving foot is corrected by its own world move (`wpx * d aw`).
- **Poke (S8 reach clearance; `stage2._reach_clearance`, `rig._clear_hands`).** Every human gets clearance lines
  per side, nearest first, from each neighbour whose head and torso are at its arm height and whose scale is
  within 0.7-1.43x. Each line is the neighbour's posed near edge (face box, shoulder or elbow plus arm
  thickness) less one hand radius. `rig.make_pose(clear=)` pulls a held-out gesture hand back to the first line it
  can clear:
  - A point keeps its forearm level, with the upper arm dropping and the elbow bending down (`pose.elbow_down`),
    so it still points at them.
  - Open arms and waves bend in, to at least 0.38 of the arm.
  - A line inside the character's own shoulder means someone overlaps it, so the arm passes in front of them
    (`draw_order`) to the next line.
  - `snatch` is exempt.
  - Sir now draws his finger back as Bunty arrives, and Bunty's open-arms hand stops short of Pappu's sleeve.

### Gate numbers (re-rendered proof, sidecar)

| gate | target | before | after |
|---|---|---|---|
| Foot slide, telemetry, every sole on the floor | <= 0.5 px/frame | 3.46 px (19 pairs over) | **0.061 px** over 1493 contact pairs |
| Foot slide, pixels (`pixel_slide`, unflagged contacts included) | <= 0.5 px/frame | (contacts skipped) | **0.083 px** over 602 pairs |
| Independent pixel check of the decoded mp4: shoe on the ground row, both sole edges lagging the floor by > 1.5 px | 0 | 12 pairs (Pappu f200-275, Bunty f288-408: 17 px vs 20 px floor) | **0** of 549 track-shot pairs |
| Head-turn step | <= 0.15/frame | 0.95 (4 snaps) | **0.060** max over 996 pairs (body turn max 0.10) |
| Body bob | 1-3 % | 1.96-2.56 % | 1.96-2.56 % (unchanged) |
| Scroll = speed x depth (pixels) | +-2 % | 1.04 % | 1.04 % (unchanged) |
| Track hold / out of step / footsteps | | pass | pass: 0.0 % W, 0.3 step, 39/39 |
| Rig gate (every 2nd frame) | feet +-1 px | pass | pass: 592 contacts max 0.5 px, 953 hands none floating, bones 0.142 px |
| Direction check | | 19 pass | **20 pass, 0 fail** (new `head_turn`), -14.0 LUFS, H.264 High 1080x1920@30 |
| Legacy SSIM (part1 / horror / motivational) | >= 0.99 | 1.0 | **1.0 / 1.0 / 1.0**, 732/434/464 frames |
| Tests | green | 618 passed | **627 passed, 1 skipped** (9 new in `tests/test_engine_v2_walk.py`) |

Timings: full render 19.33 s of video in 5.51 s with 6 workers = **0.285 s per second of video**. Warm preview
at 1080x1920 is 0.007-0.011 s, and 0.047 s for the low-angle track. Walk gate 3.5 s, rig gate 4.4 s.

Proof extras: `keys_v2_walk/fixes/` holds full-size frames at the checker's frames: f25 and f43 (former skids in
the push-in), f74, f90 and f105 (former poke), and f222, f265, f330 and f372 (former head snaps).

### Known issues (new or still open)

- **Face-off points in v2_rig shot 05 still reach Sir.** Principal, Chintu and Sir stand so close that every
  clearance line falls inside the principal's own shoulder, so the arm passes and touches Sir's chest, as before.
  Fixing it needs a staging change (marks) or contact rules (S8/S9).
- **Neighbour's swinging hand.** Clearance uses the neighbour's face, shoulders and elbows, not its swinging
  hands, so a walking partner's back-swinging hand can still meet an open-arms hand for a few frames.
- **Body turn rate.** The body turn into and out of a walk still takes 0.25 s (it is tied to the feet's turn on
  the spot). The head-turn gate reports the body's step as info only: 0.10 per frame max in the proof.
- **Seen in the track proofs, not changed:** at f222-265 the classroom wing shows two identical blackboards side by
  side (set dressing repeats). This is for a later set-dressing pass.
