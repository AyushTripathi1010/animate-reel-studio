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

## G5: eyelines (S7)

### What was built

- **Pupils aim at the other face** (`engine/rig.py`).
  - `eye_state` works out each eye's own line to the target in world space, then rotates it into head space.
    Before this, both pupils used one shared offset. Now a child looks up at a parent and the parent looks
    down, and both pupils converge.
  - The pupil travels inside the white. On a narrow, foreshortened eye the pupil gets narrower instead of
    being clipped, so the drawn direction stays true.
  - The scared tremor runs along the eyeline.
  - `look: None` (format 1, sheets) keeps the old formula.
- **Head pitch.** `make_pose(hp=...)` moves the face features up or down (`face_shift`) and rolls the chin
  with the yaw. `stage2.aim` sets `hp` from the vertical eyeline (gain 1.8, clamped).
- **Aiming in screen space** (`stage2.aim`, three passes). Camera framing gives each depth its own matrix, so
  the target's eye midpoint is mapped through the target's matrix and back through the looker's.
  - The keystone (low and high angles) is applied the same way in telemetry and in the pixel check.
  - Over-the-shoulder targets (drawn from behind) are aimed in world space, so the subject looks up at the
    taller person, not at the back of a head cut by the frame.
- **Scene geography** (`engine/eyeline.py`, new). `annotate(R)` runs in `render.prepare`, so the render
  workers get the same result.
  - A scene is a run of consecutive shots with the same background. Split and POV shots each get their own.
  - Each scene keeps a left-to-right order of its people. A cast listed in the other order is re-slotted
    (`slot_perm`, through `shots.resolve_cast`), so the 180-degree side is kept without any work in the YAML.
  - `cross: true` on a shot allows a deliberate swap. An explicit `x` or `position` that swaps a pair is
    warned about in `schema.check_episode` and fails the gate.
  - Each shot also gets its addressee: the previous speaker in the scene, else the next one.
- **Look rules** (`stage2._resolve_look`).
  - The listener looks at the speaker; the speaker looks at the addressee.
  - Someone framed alone looks off the frame edge on the side the scene put the other person, at that
    person's eye height (`virtual_face`).
  - `at:<id>` works for a person framed out of the shot.
- **Heads turn before bodies** (`eyeline.segments` / `blend`).
  - A new look target turns the head first (0.22 s). The body follows 0.14 s later (0.36 s).
  - After a cut, a character starts on its previous target and turns to the new one within 0.12 s. Preset
    `direction: {cut_turn: false}` switches this off.
  - An explicit `facing:` keyframe now lags the head the same way.
  - The walk's head lead went from 0.10 to 0.15 s: the walk-in turn measured only 2 frames, now 4.
- **Feet step round in a turn** (`eyeline.turn_feet`). A standing human whose body turns lifts each foot in
  place in turn, and the shoe re-points mid-lift. The lifted foot is reported in telemetry
  (`chars[].planted`) and is not counted as a ground contact by the rig gate.
- **Gesture side.** Only aimed gestures (`point`, `wave`, `thumbs-up`) follow the facing when no
  `gesture_side` is given. Fists and arms-crossed stay as drawn.
- **Telemetry.**
  - `chars[]` gets `look_who`, `look_virtual`, `look_t`, `hp`, `look_pt`, `glance` and `look_auto`.
  - `chars[].eye_pts` holds per-eye `{c, p, r, mode, aimed, lid}` in output px. The old `eyes` box from S5
    is kept.
  - The header `shots[]` gets `scene`, `sides`, `cross` and `addressee`.
- **Gate** (`engine/eyeline_gate.py`, new; CLI `tools/eyeline_gate.py`, new).
  - `eyeline`: the angle between each aimed pupil's line and the line to the target's eye centres. It also
    checks the vertical sign and the head yaw and pitch toward the target. Yaw is exempt while walking and in
    the first 0.6 s after a retarget.
  - `head_lead`: the head's turn onset vs the body's.
  - `sides`: pair order at each cut vs the order the scene established, plus every look on the side of the
    scene the target is on.
  - `listener`: auto looks on the speaker.
  - `pixel_eyeline`: each character layer is rendered alone (with the keystone). The drawn pupil is found by
    its exact colour inside the white, stray pixels are dropped, and the centre of its extent is used. Eyes
    with lids (angry slant, squint) or whites under 4 px are skipped.
- **Direction check.** The `eyelines` item is automated (settings `eyeline_max`, `head_lead_min`).
- **Fixes along the way.**
  - **Glasses temple arm on the wrong lens** (it predates this stage). With the head turned, the arm ran
    from the far lens across the near lens to the ear, through the eye white. It now starts at the lens on
    the ear's side. S7 turns heads much more often, which made it show; Sir's pixel eyeline in v2_rig went
    from 14.6 degrees to 5.8.
  - The segment cache key now includes the pane's look spec. The split-pane facing test caught this.
  - `as_back` (OTS) now poses the foreground person before the aim, not after.
- **Proof episode:** `samples/v2_eyeline.yaml`, "Laddoo Chor" (original). Mummy, Chintu and Bunty at home:
  1. A two-shot with a push-in.
  2. An OTS over Mummy.
  3. A low-angle close-up of Mummy, with the cast listed reversed to test re-slotting.
  4. A lone high-angle close-up of Chintu (off-screen eyeline).
  5. A wide with Bunty speaking.
  6. A low-angle wide where Mummy turns from Bunty to Chintu (head first, feet step).
- **`samples/v2_rig.yaml`**: 06_narrator gets `cross: true`. The photo line-up puts Sir left of the principal,
  which really is a crossing. Since all v2 samples now re-slot for sides, their v2 renders changed where a
  cast was listed in the other order.

### Gate numbers (proof render, sidecar telemetry, `tools/eyeline_gate.py --every 3`)

| gate | target | result |
|---|---|---|
| Eyeline angle error, telemetry (every aimed open eye, every frame) | ≤ 10° | **max 0.73°**, p95 0.67°, mean 0.12° over 2074 eyes |
| Eyeline angle error, drawn pupils (pixels, every 3rd frame) | ≤ 10° | **max 5.31°**, mean 0.99° over 308 pupils; drawn vs telemetry pupil max 0.83 px |
| Vertical eyeline sign (kid up / adult down) | all | 0 wrong of 2074 |
| Head toward target (yaw / pitch) | all | 0 / 0 wrong of 906 |
| Head leads body | ≥ 2 frames | **min 4 frames** over 2 turns; 0 body-only turns |
| 180-degree sides over the dialogue (6 shots, 5 pair-cuts) | 0 flips | **0 flips**; 0 of 1065 looks to the wrong side |
| Listener on speaker | all | 545/545 |
| Rig gate (pixels, every 3rd frame) | feet ±1 px | PASS: 512 contacts max 0.5 px, 664 hands attached, bones 0.146 px, heights 2.69 % |
| Walk gate (planted-foot slide incl. turn steps) | ≤ 0.5 px/frame | 0.000 over 2452 pairs |
| Direction check on the render | | **18 pass, 0 fail**, 1 warn (Chintu framed out of the 03 close-up, which is the intended reverse) |
| Other v2 samples (dry run, pixels every 6th frame) | ≤ 10° | rig 0.63° / px 5.82°, showcase 0.09° / 3.35°, sizes 0.09° / 4.23°, walk 0.12° / 6.29°; all heads lead by ≥ 4 frames; 0 side flips |
| Legacy SSIM vs G0 goldens (part1, horror, motivational) | ≥ 0.99 | **1.0 / 1.0 / 1.0**, same frame counts |
| Tests | | **658 passed, 1 skipped** (31 new in `tests/test_engine_v2_eyeline.py`) |

### Timings

- Full render of v2_eyeline: 19.2 s of video in 7.74 s with 6 workers = **0.40 s per second of video**
  (a second take gave 0.47). This includes the matte every 6 frames and the sidecar.
  - Other tasks loaded the machine (load average up to 16), so wall times vary a lot.
  - The same-frames CPU comparison vs the G4 engine (HEAD, serial preview draws) is the fairer number:
    v2_walk 33.8 → 34.6 ms per frame (+2 %), v2_rig 21.4 → 23.4 ms (+9 %).
  - v2_eyeline costs 58.5 ms per frame: close-ups and two keystoned angles.
- Warm single-frame preview at 1080x1920: max 0.078 s over all v2 samples (v2_eyeline max 0.070, mean 0.038).
- `tools/eyeline_gate.py` with pixels every 3rd frame: 2.2-5.6 s.

Proofs are in `videos/v2_proofs/G5/`:

- the mp4, sidecar and matte;
- `v2_eyeline_shots.png` (overlay), `v2_eyeline_strip_4fps.png` and `keys_v2_eyeline/`;
- eyeline, direction, rig and walk gate reports (JSON/TXT) and the timing JSON;
- the eyeline gate on the other v2 samples;
- `preview_timing.json` and `legacy_ssim_gate.json`.

### Known issues

- **Reach clearance pops when a neighbour's body turns** (S8). A point across a person can jump to their
  neck as their torso turns. The proof avoids it: Bunty has a fist and Mummy is akimbo.
- **Aimed gestures switch arm mid-turn.** `point`, `wave` and `thumbs-up` with no `gesture_side` follow the
  facing, so the arm swaps in one frame when the facing crosses front.
- **Head yaw is a fixed ±0.5 per side.** A retarget to another person on the same side moves only the pupils
  and the pitch, not the head yaw.
- **Dog and ghost pupils are not proven in pixels.** Their eyes are in telemetry (`dog_eye_points`,
  `_ghost_face`) and pass there. The pixel check only finds pupils drawn in the human pupil colour (1a0f12)
  and silently skips any eye where it finds none. No proof render has a dog or ghost eyeline that was
  checked in pixels.
- **OTS eyelines are aimed in world space** by design: at the person, not at the cut-off back of the head on
  screen. The gate measures them against `look_pt`.
- **Eyes with lids (angry slant, squint, half-closed) are left out of the pixel check.** Their pupils are
  still checked in telemetry.
- **Character YAMLs reformatted by another task.** bunty, pappu, principal and sir were rewritten at 01:13 by
  the voice-library work (`voice.locked: true` and a yaml re-dump; the "v2 look ... Permanent" comment line
  was dropped). The values are unchanged and the sheet tests pass. G5 did not touch them.

### G5 review fixes: set pieces kept clear of faces

The verifier failed the first G5 proof on one visual defect. In shot 03 (a low-angle close-up of Mummy at home),
the home's ceiling fan sat behind her face for the whole 2.4 s, and one blade ran into the corner of her mouth
like a stick. The low-angle camera puts the wall/ceiling line, and the fan hanging from it, at face height.
This is an engine framing problem: any low-angle close-up at home or in the classroom would show it.

- **Set-piece clearance (`engine/framing.py clear_set`, `engine/bg2.py set_pieces`).**
  - Each redrawn location lists its thin or small set pieces: the three ceiling fans (`avoid: face`) and, at
    home, the steel lota (`avoid: figure`).
  - When the camera is solved, every visible character's face box and figure box is put on screen, as is each
    piece's box on the wall layer. This happens at rest and includes the keystone. The camera move and roll apply
    to every layer alike, so a single test covers the whole shot.
  - Fans keep a margin of 6 % of the face height (at least 4 units) from every face. The lota keeps 4 units from
    every figure.
  - A piece that is in the way is cheated sideways by the smallest step that clears it (6-unit steps, towards the
    frame edge on a tie), as a film crew would. Fans can move up to 150 units and the lota up to 70. If that is not
    enough, the piece is left out of the shot. The decision holds for the whole shot, so nothing pops.
  - An insert or ECU that frames the fan itself keeps it.
  - Big pieces (photo, calendar, board, sofa) still sit behind heads as before.
- **Telemetry** has a new per-frame `set` list: each piece's screen box, its cheat, or `hidden` with a reason.
- **Direction check `set_clear`** (new, automated) fails when a visible fan box meets a visible face, or a lota
  box meets a figure, inside the frame on any frame.
- **The grey blob in the wides** (about (405,1420), between the tulsi stool and Mummy's hem) was the steel lota.
  Mummy's saree cut it down to a featureless sliver. It is now a recognisable lota (belly, neck, flared rim,
  highlight). The same clearance rule cheats it clear of figures or leaves it out: it is cheated 6 units in 01
  and left out of 02, 05 and 06.
- **Shot-sheet overlay** (`tools/frame_strip.py`): the overlay is clipped to its thumbnail. Framed-out
  characters (Chintu at x −614 in 03) no longer draw skeleton or box lines into the neighbouring rows. The
  overlay also shows the set-piece boxes (lilac).
- **Docs:** EPISODE_FORMAT.md (camera section) and the telemetry docstring.

#### Gate numbers (re-rendered proof, `videos/v2_proofs/G5/`)

| gate | result |
|---|---|
| set_clear (new direction item, sidecar) | **pass**: 290 piece-frames on screen, 0 meet a face/figure; 03_mummy:fan1 left out (meets-face); lota cheated in 01, left out in 02/05/06 |
| Set pieces in pixels (scratch check, every 2nd frame) | 0 visible fan pixels within 4 px of a face outline, 0 lota pixels within 3 px of a figure, over 290 frames. With the clearance switched off, the same check finds 2889 fan px and 6631 lota px, so it does catch the defect. v2_sizes and v2_walk (dry, every 6th frame): 0 / 0. `v2_eyeline.set_pixels.json` |
| Eyeline (telemetry / pixels every 3rd) | max 0.734° / 5.31°, unchanged; drawn vs telemetry pupil 0.83 px |
| Head leads body / sides / listener | min 4 frames / 0 flips, 0 of 1065 wrong side / 545 of 545 |
| Rig gate / walk gate | feet max 0.5 px, 664 hands attached, bones 0.146 px, heights 2.69 % / slide 0.000 |
| Direction check on the render | 19 pass, 0 fail, 1 warn (Chintu framed out of 03, intended) |
| Other v2 samples (eyeline gate, pixels every 6th) | rig 0.63°/5.82°, showcase 0.09°/3.35°, sizes 0.09°/4.23°, walk 0.12°/6.29°, unchanged. set_clear: sizes pass (03_riya fan left out), walk pass |
| Legacy SSIM vs G0 goldens | part1 732/732, horror 434/434, motivational 464/464, SSIM min 1.0 and mean 1.0 |
| Tests | **713 passed, 1 skipped**. 7 new in `tests/test_engine_v2_eyeline.py`: fan off the face in 03, no cheat when clear, lota never a sliver, set_clear pass/fail, smallest cheat or left out, left-out pieces not drawn, overlay clipped |

#### Timings

- Full render: 19.2 s of video in 6.89 s with 6 workers, which is **0.36 s per second of video**. A take at load
  average 9 took 22.5 s. The two renders are frame-identical (framemd5).
- Per-frame CPU (serial preview draws) with and without the clearance: v2_eyeline 42.7 vs 44.4 ms, v2_walk 31.0
  vs 29.9 ms. That is noise, because the clearance runs once per shot camera.
- Warm single-frame preview at 1080x1920: max 0.050 s over all v2 samples.

#### Known issues

- **Track cameras are tested at the walker's mark.** During the move, the fans' parallax can carry a fan past a
  head, as it would in a real room. This is not cheated.
- **03's ceiling line still crosses the frame at chin height** (fixed in the second review fix below). It is a full-width architectural line and no
  longer carries the fan. A tangent rule for strong set lines is not implemented.
- **The lota is often left out** at home, because people usually stand near the stool. Its cheat range is only
  70 units, so it stays beside the stool.

### G5 second review fixes: the mouth stays on the face, no lines along chins

The verifier failed the second G5 proof on a defect G5 introduced. In 03_mummy (the low-angle close-up), Mummy's
open mouth hung off her chin over the wall for all 72 frames. The S7 head pitch (`hp`, gain 1.8, hard-clamped)
sat at ±1 for almost every look and moved all features down by 9 % of the head height, and on a 3/4-turned head
the mouth then left the jaw. Smaller issues: on turned heads the open mouth touched the jaw outline even with no
pitch, the far brow's skin-coloured halo poked out of the head as a peach blob, and the full-width ceiling line
still crossed 03 at mouth height.

- **Face fit** (`engine/rig.py face_fit`, new). The mouth's outline (`mouth_outline`, which follows `_mouth`
  shape by shape) has to stay `FIT_PAD` (4.5 units, both inks) inside the head outline, measured against the
  real head path (`head_spans`: per-row left/right of the flattened `head_path_fn`, cached). It is fitted at
  every talk level of the current expression, so it never jitters with speech. The engine tries these in order:
  1. Keep the mouth in place at full size.
  2. On a turned head, foreshorten the outer half: the mouth narrows about its inner corner (`FIT_QMIN` 0.7),
     then slides in by up to `FIT_SLIDE` (30 %) of its turn offset. It never passes the centre line.
  3. A mouth too tall for the jaw (a kid's shocked O) squashes (`FIT_VMIN` 0.72).
  4. Looking down moves the features down only as far as the jaw then allows. The mouth may be at most
     `FIT_PITCH_*` more distorted than on the level head. The rest of the pitch is carried by the head roll and
     the aimed pupils.
  The fit is cached per rounded turn/pitch and applied as shares of the exact values, so it is continuous and
  the same in every render worker. `eye_state` (telemetry, eyeline aim) uses the same shift as the drawing.
- **Softer pitch** (`engine/stage2.py`): `hp = tanh(1.5 * sin(elevation))` instead of a hard clamp at gain 1.8.
  A steep look nears full pitch, and a level look barely tips the head.
- **Far brow** (`rig._face`): the brow's ends are clamped inside the head outline at their row. Its skin halo
  is clipped to the head, so it can no longer show outside.
- **Strong set lines** (`bg2.SET_LINES`/`set_lines`, `framing.clear_lines`, new). Cornice, dado and skirting
  are listed per location. In a shot with a big face (at least 10 % of the frame height), no line may run along
  the crown (8 % of the face height above the top to 10 % below it) or along the mouth, jaw, chin and neck (30 %
  above the chin to 30 % below it). A line behind the eyes is fine.
  - When no visible figure has its feet within 4 % of the frame bottom, the camera cheats the whole set (the
    wall layer's shift, and the floor layer by the same screen amount) up or down by the smallest amount that
    clears every big face. The limit is 25 % of the frame height, and the frame must stay on the drawn set.
  - With feet in the frame the set never moves, and any tangent is reported as known.
  - Telemetry: new `set_lines` (each line's drawn band on screen, `cheat_y`, `why`). A character's reported
    floor is the uncheated world floor, so `feet_on_floor` stays exact.
  - New direction item `set_lines`. It fails on a tangent the camera claimed to clear, and warns on known ones.
- **Fan slivers** (`framing.clear_set`): a fan less than half visible past the figures (`visible_share` <
  `SET_SLIVER`) is cheated or left out (`why: sliver`). The set cheat had put a blade tip beside Mummy's
  shoulder in 03.
- **Tests:** `tests/test_engine_v2_facefit.py` (26). The main one is a pixel regression for all 10 human
  characters. It covers ht in {±0.6, ±0.3, 0}, hp in {±1, ±0.5, 0}, every mood and talk 0/0.5/1, with thick
  ink (k = 0.6). `_face` is drawn with its `_mouth` call recorded and replayed alone, and no mouth pixel may
  leave the inside of the head outline's ink. Further tests cover the 03 case, fit monotonicity and continuity,
  the outline model vs the drawing, far-brow skin pixels outside the head (5 characters x 4 turns x 4 moods),
  the 03 cornice cheat, no cheat in a wide, set_lines pass/fail, the floor in telemetry, fan sliver,
  `visible_share`, and the SET_LINES table vs the drawn sets.

#### Gate numbers (re-rendered proof, `videos/v2_proofs/G5/`; the failed take is in `_attempt2/`)

| gate | result |
|---|---|
| Mouth inside head (pixel grid, scratch run over 2 ink widths, 36 000 poses) | 0 violations (before: 463 posed faces at k 0.6, worst 322 px) |
| Eyeline angle, telemetry / pixels (every 2nd frame) | max **0.78°** / **5.78°** (mean 1.07° over 466 pupils); drawn vs telemetry pupil 0.92 px |
| Vertical sign, head yaw/pitch toward target | 0 wrong of 2074 / 0 of 906 |
| Head leads body | min **4 frames** over 2 turns |
| Sides over the 4-shot dialogue | **0 flips** over 5 pair-cuts, 0 of 1065 looks to the wrong side, listeners 545/545 |
| Direction check on the render | 19 pass, 0 fail, 2 warn: Chintu framed out of 03 (intended), and set_lines' known skirting tangent at Chintu's chin in the 01 two-shot (feet in frame, so the set may not move) |
| set_clear / set_lines | 290 piece-frames, 0 meet a face or figure; 03 fan1 left out as a sliver. Set cheated in 02 (+89 units: skirting off Chintu's neck) and 03 (−107: the cornice now runs behind Mummy's eyes at y ≈ 885, clear of the mouth that starts at y ≈ 1000) |
| Rig / walk gate | feet max 0.5 px, 664 hands attached, bones 0.135 px, heights 2.66 % / slide 0.000 |
| Other v2 samples (eyeline gate, pixels every 6th) | rig 0.12°/4.27°, showcase 0.09°/2.55°, sizes 0.10°/3.45°, walk 0.13°/5.06°. set_lines dry run: 0 bad; sizes cheats 03/04/05/09, walk 06 |
| Legacy SSIM vs G0 goldens | part1 732/732, horror 434/434, motivational 464/464, SSIM min 1.0 |

#### Timings

- Full render: 19.2 s of video in 7.05 s with 6 workers, **0.37 s per second of video**. The final take ran
  next to the test suite and took 8.17 s (0.43 s/s).
- Warm single-frame preview at 1080x1920 (measured while the suite ran): max 0.10 s, mean 0.04 s for
  v2_eyeline. Other samples max 0.06 s. A face fit that is not cached (a frame mid-turn) costs a few ms.

#### Known issues

- **Small slivers of big set pieces** (a photo-frame corner behind Mummy's shoulder in 03 after the set cheat)
  are not policed. Only fans and the lota are.
- **A known tangent in 01:** the skirting runs along Chintu's chin in the push-in two-shot. Feet are in the
  frame, so only staging (depth) or camera height could fix it. It is reported as a warn.
- **A turned open mouth is drawn in towards the centre line** (up to 30 % of its offset), so on a strong 3/4
  turn it sits a little inside the nose line. That is what the fit trades for keeping it on the jaw.

## G6: contact and give (S8 + S9)

### What was built

- **Contact verbs** (`engine/contact.py`, new). A format-2 shot gets an `action:` list: `give`, `handshake`,
  `hug`, `sit`, `stand`. The G1 `pass:` key is now an alias of `give`. Each verb also takes `since:` (the action
  began before this shot, for the insert of hands after a two-shot) and `sfx: false`.
  - **Exact contact.** Every touch is one point on the screen: the clasp of a handshake, the two grips of an
    object being handed over, a hand on a back. The point is taken back through each character's own design ->
    screen matrix into its rig units, so with S5 camera framing (a matrix per depth) both hands still land on
    the same pixel. The arm IK puts the hand centre exactly there.
  - **Cheating the distance** (`contact.space`). A pair too far apart to reach (or so close their bodies
    overlap) is moved for the whole shot, before walks, as a film crew would. The reach limit also counts the
    shoulder height difference and the far shoulder, so a kid and a grandma can hand over a cup.
- **give** (the Remotion phone-pass staging, `lab/renderer_proto/remotion/src/TestScene.tsx`). The giver pulls
  the object back a little, then reaches to a point between them. The receiver's open hand reaches to the other
  side of the object. Both grip it (6-7 frames at 30 fps). The giver's hand opens and drops, and the receiver
  pulls the object to the chest.
  - The object follows the giver's hand, sits between both hands, then follows the receiver's. It is drawn by
    a contact layer above both figures, with a thumb over its edge for every hand gripping it (forearms and
    fingers holding it, as in Remotion).
  - New items, all drawn in `rig.draw_item`: a folded `note` with a heart, a brass `key` with a red tag, a
    kulhad `cup` with steam. The existing phone, report card, paper and tiffin draw exactly as before.
  - A change of knee bend between the pre and post gestures (a cowering giver) is blended over the hand-off
    rather than popping the stance.
- **handshake.** The offer. The other one stares at the offered hand (`hesitate`, the comedy beat). A small lean
  back, then the reach. Two or three bounces shared by both hands, so they stay on one pixel. An optional still
  `hold`, then the release.
  - The right hand is used unless it is holding something.
  - The back character's fingers are drawn over the front hand, so the clasp reads.
  - The clasp sits about one upper-arm length below the shoulder, with elbows bent.
  - A busy two-handed gesture (Sir's happy open arms) drops its free hand to the side for the action.
- **hug.** Both lean in, with the pelvis forward and the feet planted. Each near arm wraps over the other's upper
  back: hands open and flat at the torso edge, under the shoulders and away from the face. Then a squeeze with
  two pats, and the release.
  - Draw order runs per limb across the two figures: [B far], [A far], [A body], [B body], [A near], [B near].
    With a short partner (Mummy and Chintu), the kid's head is drawn after the tall one's near arm, so her arm
    never crosses his face.
  - The taller one bends knees and back down to a short partner.
  - While embraced, each looks past the other's shoulder.
- **sit / stand.** For a sit, the character leans forward, the pelvis goes back and down onto the chair, and the
  chair squashes on landing. For a stand, the character leans forward and slides the hips forward first, then
  rises over the feet.
  - The body turns side-on to sit: the head first, then the body. The feet step round in place
    (`eyeline.turn_feet`), so nothing slides.
  - A seated saree is drawn as a lap (`rig._draw_skirt_seated`).
  - Hands relax on the thighs.
  - There are three chairs: `plastic` (red), `wooden` and `stool`.
  - A cast entry with `seated: true` (and an optional `chair`) sits for the whole shot. A `stand` gets up from
    it, or from the previous `sit`.
- **Facing and eyelines** (`eyeline.segments` + `contact.look_windows`). Contact partners look at each other
  from 0.55 s before the action until 0.6 s after it, through the S7 machinery: the head turns first, the body
  0.14 s later, and the feet step. A hug or a sit then adds its extra turn (to 0.72 or 0.8) after that look has
  settled, so two turns never run at the same time.
- **Framing.**
  - The insert of a handshake frames the live clasp. Telemetry `contact_hands` and the subject box prefer it.
  - The other half of a handshake or hand-off stays in the frame, cut by the frame edge (`_cull`).
  - Hug and sit layers go through the S5 layer pipeline and the matte legend.
- **Telemetry.** Each frame has a `contacts` list, one record per action:
  - phase, `u`
  - handshake: `pt`, `hands`, `dist`, `contact`, `bounce`, `look_b`
  - give: `item`, `holders`, `grips` (each `{who, hand, grip, d}`), `centre`, `box`, looks
  - hug: `w`, `wrap`, `hold`, `hands`
  - sit / stand: `pelvis`, `sit_w`, `squash`
  - `held` records for every object carried at the chest
- **Sound.** Contact sfx in the v2 mix (`render.build_audio`): a tap when the receiver takes the object, pats on
  the bounces (the first loudest), two back pats in the squeeze, a plop and a creak at the chair. These are
  synthesised recipes, and a preset can override them by name.
- **Gate** (`engine/contact_gate.py`, new; CLI `tools/contact_gate.py`, new; direction check item `contact`, now
  automated).
  - Telemetry checks:
    - handshake hands <= 1 px on every contact frame, 2-3 bounces when the offer is in the shot, and the
      receiver looks at the hand;
    - every grip <= 2 px on every frame (hand-offs and chest-held objects);
    - ownership runs A -> both -> B (a contiguous part of it when the action is cut), with both holding for
      >= 3 frames;
    - hug near hands inside the partner's body box while the embrace is closed;
    - stand: hips forward before the rise; sit: the chair squashes.
  - Pixel checks (each figure rendered alone):
    - both figures' ink at the clasp and their hand masks touching;
    - the object mask touching every holder's hand mask;
    - the hug near arm drawn over the other body and touching it.
  - No contact actions counts as a pass.
- **Schema.** `action` (verbs, characters in the cast, items, chairs, 2-3 bounces, offer), cast `seated` and
  `chair`, and the new held items. An `action` in a format-1 episode is warned about. EPISODE_FORMAT.md has a
  new "Contact actions" section.
- **Fix found by the suite.** The contact-hand filter I added to `rig.make_pose` passed a copy of the hands to
  the reach clearance, so a point's clearance was lost (v2_walk: Sir's finger back on Bunty's face). The
  clearance now writes back. The other gates did not catch this; `test_point_stops_short_of_the_face_it_points_at`
  did.
- **Proof episode:** `samples/v2_contact.yaml`, "Topper Ka Phone" (original). It has 7 shots:
  1. Pappu passes Bunty the phone under Sir's nose (two-shot, push-in).
  2. Sir's handshake that Bunty cannot refuse (low two-shot: offer, stare, three bounces, hold).
  3. The insert of the clasped hands (`since`).
  4. Bunty sits on a wooden chair and stands in panic (wide).
  5. Chintu hands Mummy a folded note (high two-shot).
  6. The hug.
  7. Dadi rises from her plastic chair and hands Chintu a kulhad of chai (wide).

### Gate numbers (proof render, sidecar telemetry; `videos/v2_proofs/G6/`)

| gate | target | result |
|---|---|---|
| Handshake hands apart during contact (telemetry, every frame) | <= 1 px | **0.0 px** max over 93 contact frames (two shots) |
| Handshake bounces / looks at the hand | 2-3 / yes | 3 bounces; receiver on the offered hand for 32 frames |
| Grip distance, every gripping hand, every frame | <= 2 px | **0.0 px** max over 505 grip checks (128 in hand-offs, 377 chest-held) |
| Ownership A -> both -> B | both >= 3 frames | phone pappu 16 -> both **7** -> bunty 14; note chintu 16 -> both **6** -> mummy 14; cup dadi 16 -> both **6** -> chintu 14. At 24 fps (test): both >= 3 |
| Hug hands on the other body (embrace closed) | <= 2 px | 0.0 px over 82 checks |
| Stand: hips forward before rising | yes | Bunty f299 < f305; Dadi f496 < f503. Sit: chair squash 0.62 |
| Pixels, every contact frame | all | give 109 frames, handshake 93, hug 41: **all pass** |
| Rig gate (pixels, every 3rd frame) | | feet max 0.5 px (603 contacts), 666 hands attached, bones 0.163 px, heights 2.95 % |
| Walk gate | <= 0.5 px/frame; head <= 0.15/frame | foot slide 0.459 px/frame; head turn 0.119 |
| Eyeline gate | | telemetry 0.34°, pixels 4.06°, head leads by >= 4 frames, 0 side flips |
| Direction check on the render | | **20 pass, 0 fail**, 2 warn: set_lines (known tangents), and Sir framed out of the hands insert (intended) |
| Other v2 samples (contact gate dry run) | | rig (tiffin) and showcase (phone, via `pass:`) pass; eyeline and walk gates unchanged |
| Legacy SSIM vs G0 goldens | >= 0.99 | part1 732/732, horror 434/434, motivational 464/464, SSIM min 1.0 (re-run after the clearance fix) |
| Tests | green | **762 passed, 1 skipped** (23 new in `tests/test_engine_v2_contact.py`; updated `test_engine_v2_look` hand-off gap, harness and walk `contact` item) |

### Timings

- Full render of v2_contact: 19.0 s of video in 4.8-6.2 s with 6 workers, which is **0.25-0.33 s per second of
  video**. This includes the matte every 6 frames and the sidecar. Other jobs were loading the machine.
- Warm single-frame preview at 1080x1920: v2_contact max 0.095 s, mean 0.028 s. Other v2 samples max 0.11 s
  (`preview_timing.json`).
- `tools/contact_gate.py` with pixels on every contact frame: 3.5-4.9 s.

### Known issues

- **The hand-off in a wide is small.** In 07 the cup is about 30 px on screen. The give reads, but a two-shot
  or an insert would read better (the wide was needed for the seated angle rule).
- **The giver's arm can pass behind the receiver** during the release when the receiver stands in front (05:
  Chintu's arm drops behind Mummy's saree). This is correct depth, but it reads as the hand vanishing for a few
  frames.
- **The stand's forward lean is 0.32 rad.** A deeper lean pushed a seated face in a wide below the platform safe
  box for 4-5 frames.
- **An insert repeats action from the shot before it** if `since:` overlaps it. The proof cuts into the hold, so
  nothing repeats.
- **Hug draw order is per limb, for two people.** A three-person hug, or a hug with a held object, is not
  supported.
- **Contact verbs are human-only.** The dog and ghost rigs are skipped.

### G6 fix: free limbs off the partner (after the checker's fail)

The checker found free limbs entering the contact partner outside the contact itself: Mummy's near elbow in
Chintu's cheek after she takes the note (05, 37 frames); Dadi's elbow and then her free fist at Chintu's face
during the stand and the cup (07, 17 + 35 frames); Sir's open-arms hand on Bunty's belly at the start of the
handshake shot (02, 14 frames). Neither gate looked for it.

**Root causes and fixes**
- **Nothing kept elbows clear** (`engine/rig.py`, new `_clear_elbows`). Every free arm's elbow (a hand at the chest,
  a supporting hand, a relaxed or gesturing arm) stays behind the neighbour's clearance line on its side. An elbow
  that would cross swings down round its shoulder onto the line, and the forearm points from there at the hand's
  place. The form is closed and continuous in the line: the first 0.75 hand radius of crossing blends from the free
  elbow to the tucked one, so the elbow never pops. A hand raised well above the shoulder (a scratch, a salute)
  keeps its elbow up instead. `pose["elbow_at"]` picks the IK bend (`arm_ik`, factored out of `solve`).
- **Spread hands kept their reach even when there was no room** (`_clear_hands`). The old minimum arm length,
  together with the rule "skip a line closer than shoulder + hand", let open arms and points pass through someone
  at touching distance. Now only a line inside the shoulder (a real staged overlap) is passed. A hand with no room
  for an arm that reads folds in continuously: a spread hand drops to the relaxed hang, and a point becomes a raised
  finger at the chest (Sir's "tu!" at Bunty in v2_showcase / v2_sizes, where the finger used to land on Bunty's
  arm). Hands kept by the body (at the head or chest) are left alone, as before.
- **Contact before / after poses were built without clearance** (`engine/stage2.py`). `_reach_clearance` now runs
  before `contact.apply` as well, so the handshake offer starts from Sir's cleared (hanging) hand and the give's
  supporting hand goes to a cleared post pose. The lines are computed in two passes: the second uses the poses the
  first one cleared, so two kids with open arms do not each block the other with an arm that has already moved.
- **Supporting hands were "exact" contact points** (`engine/contact.py`). The give's other hands and the
  handshake's dropped busy hand are now free moves (a 5th `hand_to` item), which the rig clears like a gesture.
- **The profile hold put a wing forward** (`arm_ik`). For a body turned well side-on (cos of the turn below 0.85)
  with the hand below the shoulder, the outward elbow pull fades out, so Dadi holds the kulhad with her elbows
  hanging, not poking at Chintu. 3/4 looks (f = ±0.3) are unchanged. The fades are continuous, which avoids the
  fist-shake flicker that a first version caused.

**Gate** (`engine/contact_gate.py` `limbs`, shown in the contact gate report and the direction check `contact`
item). For every frame and every pair of people side by side at one depth, no elbow or hand joint may sit inside
the other's face box or torso box (shoulder span, top shoulder to lower hip). A pair counts as side by side when it
shares a pane, has scales within 0.7, has grounds within 5 % of the height, and the face + shoulder spans do not
overlap. The hands giving or shaking with that partner (telemetry: give records now carry both `hands`) and both
huggers are left out. Telemetry only.

**New tests** (`tests/test_engine_v2_contact.py`, 7):
- the limb gate passes on the proof;
- the gate catches an elbow planted in a face;
- the gate leaves out the hug and the contact hands;
- a held hand's elbow is cleared and the far arm is untouched;
- the elbow tuck is continuous;
- a spread hand folds down continuously (at most 10 units per 1-unit step of the line);
- a profile hold's elbows hang.

`test_rig_clearance_bends_the_point...` was updated for the new overlap rule: a line inside the shoulder is
passed, and a line just outside it gives the raised finger.

| gate | result |
|---|---|
| Limbs: elbows / hands in a partner's face or torso (proof render sidecar) | **0** over 3030 joint checks (was 3 runs, 68 frames). The checker's own scan only reports the hug wrap (intended) |
| Limbs on the other v2 samples (dry) | rig 11384 checks, walk 2552, eyeline 6112, showcase 4636, sizes 5536: **0** each |
| Handshake hands | 0.0 px over 93 contact frames, 3 bounces, looked at the hand 32 frames |
| Grips / ownership | 0.0 px over 505; phone 16 -> both 7 -> 14, note 16 -> 6 -> 14, cup 16 -> 6 -> 14 |
| Hug / sit / stand | hug 0.0 px over 82 checks; squash 0.62; hips before rise f299 < f305, f496 < f503 |
| Contact gate pixels (every contact frame) | give 109, handshake 93, hug 41: all pass (3.4 s) |
| Rig gate (every 3rd frame) | feet 0.5 px, 666 hands attached, bones 0.163 px, heights 2.95 %; other samples pass |
| Walk / eyeline | head turn 0.119/frame; eyeline 0.34° telemetry, 4.06° pixels, head leads >= 4 frames, 0 flips |
| Direction check on the MP4 | 20 pass, 2 warn (set_lines, cast_visibility: the same as before), 0 fail |
| Legacy SSIM vs G0 | part1 732/732, horror 434/434, motivational 464/464, SSIM min 1.0 |
| Tests | **860 passed, 2 skipped** (the suite also includes other tasks' tests) |

**Timings.** Full render of v2_contact: 19.0 s of video in 6.3 s with 6 workers (0.33 s per second of video, matte
every 6 frames). Warm single-frame preview at 1080x1920: v2_contact max 0.101 s, mean 0.030 s; all v2 samples max
0.113 s (`preview_timing.json`). The extra clearance passes cost about 2-5 ms a frame.

**Known issues**
- **Elbow branch flips are a class of their own** (an elbow jumping to the other IK bend while the hand barely
  moves). They mostly come from walk arm swing and body turns, and they were there before: counts over the samples
  went 32 -> 29 (contact), 143 -> 147 (walk), and are unchanged elsewhere. They need a continuous bend choice, and
  no gate covers them yet.
- **A folded arm is still a strong pose.** In 07 Chintu's open-arms near elbow, folding as Dadi stands, stays out
  at shoulder height for a few frames before it drops. It is clear of her, but it reads busy.
- **The limb gate is telemetry only.** It checks joints, not the drawn sleeve. A forearm can still cross a face
  while both of its joints are outside it.

## G7: acting (S10)

### What was built

- **Acting layer** (`engine/acting.py`, new). Every v2 shot gets an acting schedule. It is seeded per shot and per
  character, so each frame is computed without state and render workers agree.
  - **Mood changes run on an acting curve.** The keys are 0 -> -a (anticipation) -> 1 + o (overshoot) -> 1
  (settle). Each key is a smootherstep in frames at 30 fps. Each emotion has its own profile
  (`PROFILES`): angry is fast and hard, sad is slow and small, and shocked freezes for a beat and then pops with no
  anticipation (a take).
  - **Body per emotion.** `BODY` sets forward lean, head pitch, roll, crouch and a happy bounce. The forward lean
  is scaled down in close shots (`SIZE_LEAN`).
  - **Idle layer.** Lean sway, a head-roll drift and a weight shift are always on. A `still: true` hold freezes the
  gestures, but breathing, sway and blinks go on. The dog gets a panting bob.
  - **Listener beats.** A listener gets a nod, brow raise, head tilt, smile, squint or lean every 1.0-1.7 s, from a
  pool per mood. A listener's mouth always stays closed (`rig.LISTEN_MOUTH`, with new `pursed` and `forced`
  shapes). No beat overlaps the character's own mood changes.
  - **Group reactions in a wave.** A new shot field, `react: {at, mood, who, leader, gap}`, defines one. Mood
  keyframes that land at the same time for two or more characters also become a wave. The leader (or the speaker)
  goes first, and the rest follow by distance in the row, 3-6 frames apart. The gap is seeded, or set with an
  explicit `gap`.
- **Pose blend** (`engine/rig.py`).
  - `make_pose(C, act=...)` builds the pose the change comes from and the target pose on one shared stance, then
  blends them with weight w. Numeric face and body values follow w, including w outside [0, 1]. Categorical values
  (mouth shape, hand shapes, held items, marks) switch at w = 0.5.
  - **Arms move by rotation (forward kinematics).** The upper arm turns and the forearm bends, so the hand moves on
  an arc, bones keep their length, and an arm that changes its bend side passes through straight. Of three joint
  timings (together, upper arm leads, forearm leads), each arm takes the one with the shortest hand path. A swing
  over about 140 degrees turns outward. The blended pose is cleared against neighbours too, and an arm on its way
  to a held-out gesture is cleared as that gesture.
- **The nine emotions** on eyes, brows, mouth, body and hands. Embarrassed gets a `forced` smile; suspicious gets
  the `chin` gesture; sad gets a new `hands-low` gesture (hands together at the belt); confused gets smaller pupils.
- **Clearance fixes for moving arms** (`stage2._clearance_lines`, `rig._clear_hands` / `_clear_elbows`).
  - The lines come from the neighbours' plain poses in one pass. Overlapping reaches split the gap in proportion to
  each reach.
  - A neighbour's anticipation or overshoot does not move the line (w is held in [0, 1]).
  - Three switches are now continuous: hand held-out (`HELD_BAND`), line passed (`PASS_BAND`) and elbow up/down
  tuck.
  - Floor-piece set bodies get 3 % sideways padding (`framing.SET_ACT_PAD`).
- **Gate** (`engine/acting_gate.py`, `tools/acting_gate.py`, direction check items `acting` and `emotion`). It
  reads the telemetry `act` record, which every character gets on every frame: blink, mouth shape, listen flag, face
  parameters, drawn head pitch, lean, roll, change in progress, and 13 rig points.
- **Schema / docs.**
  - `react` and cast `listen` (bool) are validated.
  - Mood keyframes take a `gesture`.
  - EPISODE_FORMAT.md has a new "Acting (format 2)" section.
- **Proof.** `samples/v2_acting.yaml` ("Surprise Test", 7 shots, original story). It covers:
  - the class's shocked wave;
  - smug Bunty, with Pappu happy -> confused;
  - Sir happy -> suspicious -> angry point in a low close-up;
  - Bunty smug -> scared -> embarrassed;
  - Pappu happy -> sad;
  - a silent sad hold;
  - Dadi at home with a happy wave.
  Opening shot pushes in (skill §2).

### Gate numbers (proof render, sidecar; `videos/v2_proofs/G7/`)

| gate | limit | result |
|---|---|---|
| Blink intervals | 2-4 s | **pass**: 17 character-shots, 4 in-shot intervals, all 2.2 s. The shots are 3 s long, so the 60 s unit tests are the stronger check: 7 characters, all intervals 2.0-4.0 s |
| Visible change per second per character | >= 2 px every 1 s window | **pass**: 0 frozen windows, weakest window 2.1 px (the sad hold) |
| Listener mouth closed while another speaks | 0 open | **pass**: 648 listener frames, 0 open |
| Overshoot in trajectories | >= 3 % of the move | **pass**: 11 mood changes, overshoot 0.071-0.316, 8 with an anticipation dip (the shocked take has none by design) |
| Group reactions in a wave | 3-6 frames apart | **pass**: shot 01 bunty -> pappu -> riya gaps [3, 3]; shot 07 chintu -> mummy gap [3]. The dry run with preview lengths had [3, 3] and [6] |
| Emotion: at least 2 channels start within 4 frames | | **pass**: 11 changes, 2-5 of 5 channels together |
| Rig gate (pixels, every 3rd frame) | | feet max 0.6 px, 924 hands attached, bones 0.142 px, heights 1.73 % |
| Walk / eyeline / contact gates | | foot slide 0.0 px/frame, head turn 0.119; eyeline 0.223 deg telemetry / 4.47 deg pixels, 0 side flips, listeners on speaker 730/730; limbs 10224 checks, 0 hits |
| Direction check on the MP4 | | **22 pass, 0 fail**, 1 warn (set_lines known tangents). `acting` and `emotion` are now checked |
| Other v2 samples (dry acting + contact + direction) | | acting gate passes on all 7 samples, limbs 0 hits, direction statuses unchanged from HEAD (showcase/rig `neighbour_shots` and `zoom_punch` fails were there before) |
| Legacy SSIM vs G0 | >= 0.99 | part1, horror, motivational: SSIM min **1.0**, all frames |
| Tests | green | **916 passed, 2 skipped**: 56 new in `tests/test_engine_v2_acting.py`. Updated: harness (dry vs render ignores the audio-driven mouth fields, acting/emotion items), walk (clearance test for `PASS_BAND`) |

### Timings

- Full render of v2_acting: 21.4 s of video in 7.45 s with 6 workers, which is **0.35 s per second of video**.
  This includes the matte every 6 frames and the sidecar.
- Warm single-frame preview at 1080x1920: v2_acting max 0.095 s, mean 0.028 s. All v2 samples max 0.101 s
  (`preview_timing.json`), under the 0.3 s budget. An acting blend costs two extra pose builds and three solves
  per moving character.
- Acting gate on the sidecar: 0.23 s.

### Known issues

- **Big gestures are fast.** Angry's act phase is 4 frames. Sir's chin -> point in the close-up moves the hand
  about 1000 px in one frame at the peak, a snap with no smear frame. The FK arc also drops the hand toward the
  waist on the way: the upper arm turns about 150 degrees through "down", and depth/foreshortening is not modelled
  (the S4 bone-length gate rules it out).
- **Crowded rows mute the reaction hands.** In the 01 wide, Pappu (between Sir and Riya) has no room for hands-up,
  so clearance keeps his hands down. His face, brows and body still react.
- **Blink gate coverage is thin on short shots.** 3 s shots show at most one interval per character. The 2-4 s rule
  is proven by the unit tests over 60 s per character.
- **Elbow branch flips** from G6 remain in walk and contact (walk 8, contact 14 events in my scratch flicker
  counter). Acting proof: 2 small events. The eyeline sample's arm flicker caused by acting overshoot (7 events)
  is fixed: 1 left, at the moment the neighbour's clearance line changes.
- **Overshoot gate on arms.** An arm swinging on an arc has its overshoot in angle, not along the straight move.
  Any channel that moves >= 40 px (`BIG_MOVE_PX`) is judged on its own, so face and body overshoot is not hidden
  by a long arm move.

## G8: visemes (S11)

### What was built

- **Audio analysis per line** (`engine/lipsync.py`, new). numpy + scipy only, no new dependency. I chose not to
  use librosa: numba's ~35 s warm-up would hit every render worker. The features are the same ones librosa
  provides.
  - Analysis runs at 100 Hz: 30 ms windows at 11025 Hz.
  - Per frame it measures RMS, band energies, spectral flatness, LPC formants (order 10; order 12 locked onto the
    harmonics of a 300 Hz child voice) and an autocorrelation pitch track.
- **Four mouth shapes per video frame.** Each frame takes the energy-weighted vote of its 100 Hz frames, then:
  - a 3-frame majority filter;
  - every shape held at least 2 frames;
  - the mouth leads the sound by 1 frame.

  | shape | when |
  |---|---|
  | `closed` | silence (30 dB under the line's loud level) and a lip-closed murmur (m / b: voiced, > 96.5 % of the energy under 900 Hz, 9 dB down) |
  | `small` | fricatives / bursts (2.5-5 kHz share, flat spectrum), weak vowels (18 dB down), mid vowels |
  | `wide` | F1 or F2 high in the speaker's own vowel space (a / aa, e / i) |
  | `round` | F2 low and F1 not high (o / u) |
- **Speaker profile.** Formants are z-scored against the speaker's vowel space, pooled over all of that speaker's
  lines in the episode (`analyze_lines`). Formants are scaled by pitch (children and women: up to x1.22), and the
  profile is shrunk towards a prior worth 0.6 s of loud voiced frames. This was needed because voice conversion
  compresses the vowel space: Pappu's "aa" measured F1 ~520 Hz.
- **Openness** comes from loudness (dB above the gate) plus a jaw term from F1. It is 0 when closed.
- **Pauses** are silences of >= 0.12 s inside a line.
- **Stress.** Peaks of the 250-2500 Hz envelope are syllable nuclei. They are scored by z(loudness) + 0.6 z(pitch).
  - At most about 1 stressed syllable per 1.1 s of speech, at least 0.55 s apart; every line with >= 2 nuclei has
    at least one.
  - Each stressed syllable gets a brow pulse: rise 0.12 s, hold 0.08 s, fall 0.40 s, strength 0.6-1.
- **Render** (`render.build_audio` / `frame_plan`, format 2 only).
  - Lines are analysed from the clean trimmed audio, before voice fx (0.53 s for Part 1's 11 lines, 16.7 s of
    speech).
  - The frame's mouth value is a `lipsync.Voice`: a float (the openness) that also carries the shape and the stress
    pulse, so it pickles to workers and every float use is unchanged.
  - Outside the line the mouth keeps the expression's rest shape. After a line the lips stay closed 2 frames before
    the rest shape comes back.
  - Format 1 still gets plain floats from `mouth_level`, so its output is unchanged.
- **Rig** (`rig.mouth_shape(e, m, vis)`, `_make_pose(vis=)`).
  - `closed` keeps the mood's closed line (smile, smirk, wavy, pursed, flat).
  - `wide` is a grin for happy / laugh / evil and a shout for angry. Angry `small` is clenched teeth.
  - The lip-sync shapes have their own geometry: `small` is a flat slit-oval (12 x (4 + 4m)), so it never reads as an
    O. `round` is a narrow O (9.5 x (9 + 8m)), no lower than the wide mouth.
  - The face fit now covers every lip-sync shape, closed and fully open, so the fit never changes mid-line.
  - Listeners ignore visemes.
  - Without analysis (previews, dry runs) the old talk-level shapes are used.
- **Brows on stress** (`acting.apply`). The speaker's brow gets `STRESS_BROW` (.38) x pulse. Eyes are untouched, so
  eyelines and lids are identical with or without audio.
- **Telemetry and outputs.**
  - Act record: `vis`, `stress`.
  - Header: `lipsync` block, with the shape track, pauses, stressed syllables and nuclei per spoken shot.
  - Sidecar: `<video>.lipsync.json` with every line's full analysis and its speaker profile.
- **Gate.** `engine/lipsync_gate.py` and `tools/lipsync_gate.py` (`--telemetry`, `--lines DIR`), plus a new
  direction-check item `lipsync`. `tools/lipsync.py` writes `<line>.lipsync.json` sidecars (default: next to the
  audio; I used it only with `--out`, never in converted/).
- **Docs.** EPISODE_FORMAT.md has a new "Lip sync (format 2)" section; there are no episode fields to write.

### Gate numbers (`videos/v2_proofs/G8/`, Part 1 as format 2 with the real converted lines, read only)

| gate | limit | result |
|---|---|---|
| Synthetic vowel test | every segment >= 80 % frames right | **pass**: 33 segments, 3 voices (f0 120 / 230 / 300 Hz, formants x1 / 1.2 / 1.3). a / i / e -> wide, o / u -> round, s -> small, silence and m -> closed. Min share 0.833. Also passes at 100 / 160 / 260 Hz |
| >= 3 shapes per real line | 3 | **pass**: all 11 converted/part1 lines have 3-4 shapes (min 3: 07 "Gaye." and 10 "Taklu?"; the other 9 have all 4) |
| Shapes drawn on the speaker | 3 | **pass**: 10 on-screen lines, drawn min 3. 09_pappu is a voice-over from the loudspeaker (no mouth on screen), judged on the track alone |
| Mouth closed in gaps | 0 open | **pass**: 4 pauses, 22 speaker frames inside them, 0 open |
| Brow raise on stress | >= 0.2 brow units | **pass**: 12 stressed syllables judged (1 off screen), rise min 0.269, 0 stray pulse frames |
| No one-frame mouth shapes | 0 | **pass**: 0 |
| Direction check | | `lipsync` pass. foot_slide, eyelines and zoom_punch fail identically at HEAD (`git archive HEAD` render of the same episode): legacy Part 1 staging in format 2 |
| Acting / contact / eyeline gates on the proof | | acting PASS, contact PASS (101 grips), eyeline telemetry 0.021 deg / pixels 1.02 deg PASS |
| Legacy SSIM vs G0 | >= 0.99 | part1, horror, motivational: SSIM min **1.0**, all frames (`legacy_ssim_gate.txt`) |
| Tests | green | **936 passed, 2 skipped**. 20 new in `tests/test_engine_v2_lipsync.py` (6 of them parametrised face-fit cases). The harness dry-vs-render test now ignores `vis` / `stress` and the stress brow |

### Timings

- Full render of Part 1 v2: 30.5 s of video in 9.7-10.5 s with 6 workers, matte every 6th frame, so **0.32-0.34 s
  per second of video**. A test suite was running at the same time; the HEAD render under the same load took 8.5 s.
  Analysis adds about 0.5 s per episode.
- Warm single-frame preview at 1080x1920: max 0.109 s over all v2 samples (`preview_timing.json`). Previews do not
  analyse audio.
- Gate: 1.0 s including the vowel test and the 11-line analysis.

### Proofs

- `part1_v2_lipsync.mp4`, with its `.direction.json`, `.lipsync.json` and `.matte.npz`
- `part1_v2_lipsync_strip_4fps.png`, `part1_v2_lipsync_shots.png`, `keys/`
- `mouth_sheet_01_11_10.png`, `mouth_sheet_02_03_08.png`, `mouth_sheet_04_05_06.png`: 16 consecutive head crops
  per shot, each labelled with the audio shape -> drawn shape, openness, brow and stress pulse
- gate reports `part1_v2.{lipsync,acting,contact,eyeline}_gate.*` and `part1_v2.direction_report.*`

### Known issues

- **An l or a stop closure can read as closed.** The m-murmur rule also catches a quiet l ("Taklu": the k-l stretch
  is closed for 7 frames). Acoustically m and l are close without more features. Rhubarb (MIT) is still the option
  for truer shapes.
- **A Hindi short a (schwa) reads as `small`, not `wide`.** This is correct for the jaw, but long and short a only
  differ by openness.
- **Speakers with one short line** (the principal) lean on the prior profile.
- **The analysis needs real audio.** Previews and dry runs use the old talk-level shapes, so the preview does not
  show visemes.
- **The dog's mouth is not lip-synced** (`draw_dog` uses the talk level only).
- **RENDERER_VERSION was not bumped.** Format-2 renders change, format 1 does not. The app will not re-render old
  format-2 videos by itself.
- **Angry brows lift only a little on stress.** The add is the same, but the start is low (-0.35).
- **Sir's walrus moustache covers most of the closed and small mouths.** This is existing art.

## G9: locations and colour (S12 + S15)

### What was built

- **Location library as data.** 17 locations in `locations/<id>.yaml` (PACK_V3 section 6), with no location code.
  - `classroom`, `home`, `office`, `street`, `chai_tapri`, `building_entrance`, `hospital`, `metro_platform`,
    `metro_coach`.
  - Genre extras: `dark_corridor`, `abandoned_house`, `rooftop_sunrise`, `track`, `mountains`,
    `temple_courtyard`, `park`, `kids_room`.
  - `classroom` and `home` are ports of the bg2 kits at the same coordinates (fans, lota, stand lines). A YAML vs
    kit side-by-side gives SSIM > 0.8 in the test; the art is near-identical by eye.
  - Every location has 2-4 detail pieces (`detail: true`), 1-2 background-life actors and a `must_show` list.
- **Generic piece catalog** (`engine/pieces.py`, new): 71 parametric pieces and 19 life actors.
  - Each piece is anchored at its bottom centre and coloured by palette roles.
  - Each piece has typed params with ranges; the catalog metadata is exported into `pack_kit`.
  - Placement keys: `repeat`, `flip`, `seat`, `avoid` / `cheat` (keep clear of faces), `over_image`.
- **Layer renderer** (`engine/locations.py`, new).
  - **bg** has haze toward the sky/wall tone and lower contrast.
  - **mg** is the playing set, drawn behind the characters.
  - **fg** is screen-anchored and drawn offscreen. It is shaded toward the palette's dark role (0.3), box-blurred
    (3 passes, edge padding), then posterized: 5 alpha bands and a colour step of 10. Without posterizing, the blur
    makes the gradient "ramps" that `test_v2_frames_have_no_ramps` rejects.
  - fg is cached per matrix and skipped for insert / ecu / pov / ots / split sizes and for `bg: {fg: false}`.
  - Background people: a shot or episode `background_people: {count, kind, pose}` draws a faceless crowd behind
    the cast. Passers-by also cross on the location's own life tracks.
- **Image-backed locations.** Per-layer PNG / JPG / WebP files in `assets/locations/<id>/{bg,mg,fg}.*` (or the
  episode's folder).
  - Decoded safely with Pillow: 20 MB, 16.7 MP and 4096 px side caps; format sniffing; single frame; `verify()`;
    EXIF transpose; metadata dropped.
  - A layer with no alpha is chroma-keyed from `00ff00`, with a 1 px alpha erosion and despill.
  - Palette snap: median filter, then k-means (8 colours) pulled 0.35 toward the location palette, then a mode
    filter on the labels.
  - Each layer is cover-fit and gets its own parallax: outdoor bg uses the far offset, indoor bg 0.6 x shift, mg
    adds the camera's linear offset.
  - Results are cached in `.cache/locations` (cache version 4). A broken or oversized file draws the layer's
    stand-in pieces and logs a warning.
- **Colour.**
  - Skill section 10 palettes are preset data: each preset has `direction.mood_palette`. New `presets/facts.yaml`
    and `presets/mythology.yaml` (both original palettes, sfx and default location).
  - Location palette roles sit over the mood palette, then `legacy_colors`, then shot `bg.colors`.
  - Rim light comes from the location's `light.rim` (`auto` / hex / false). Key light direction comes from
    `light.dir` only when the YAML states it.
  - **Per-beat grade**: shot `grade:` is a mood name, a named grade, a hex, or `{color|mood, amount <= .6, mode}`.
    It is applied as a flat tint after lighting.
- **Never crash.** No unknown id raises:
  - an unknown location draws its tag-matched or preset fallback (classroom in the proof);
  - an unknown piece draws a neutral block;
  - an unknown param value is ignored, and an unknown life type or target is dropped;
  - an unknown prop draws nothing;
  - each case adds a warning to the location warnings and the schema warnings. Location fallbacks also reach
    `render.resolve_locations` and `direction_check` `layers`.
  - Format 1 still rejects unknown background names, as before.
- **New YAML-only character** renders with no code change (`meera` in the proof; `meera_t` in the tests).
- **Rig / contact:** gesture `hold-rail` (one hand up gripping a strap) and chair `seat` (sit on a seat piece;
  no chair drawn).
- **direction_check `layers`** (no longer pending), from telemetry `loc` records:
  - bg pieces or image present;
  - the background is not still for a whole second (life state);
  - `must_show` items are on screen in wide sizes;
  - fallbacks are reported as warnings.
- **Gate tool** `tools/location_gate.py` (`engine/location_gate.py`): one frame per location plus 9 life frames. It
  checks:
  - layers: bg opaque, mg present, fg present;
  - fg: touches an edge, covers 3-25 %, Laplacian variance of blurred vs sharp <= 0.3, <= 2 % inside the safe box;
  - bg/mg contrast: mean of the top 1 % edge steps of bg <= 0.9 x mg objects;
  - life: changes in every 1 s window;
  - must_show: each item >= 30 % in frame, or >= 2 % of the frame;
  - <= 5 hue families;
  - character vs background: local edge dE >= 25 or luminance ratio >= 1.8.
- **Pack side.**
  - The catalog lists the YAML locations with their details.
  - Reserved locations the engine now draws are no longer listed as planned. Planned `focus <piece>` and
    `background_people` disappear once the engine has them.
  - `preset_default_bg` accepts ready YAML locations, so mythology now defaults to `temple_courtyard`, not `plain`.
  - `pack_kit/` and `EPISODE_FORMAT.md` were regenerated.

### Deltas vs PACK_V3_SPEC (section 6)

- Extra pieces and params:
  - `light_patch` (a light pool on the floor or wall);
  - `marker` (meta, not drawn);
  - wall stripes / dado / cornice;
  - crowd `kind` / `acts` / `xs` / `desks`;
  - desk `kind`, poster `art`, `pot`, frame `kind`, cabinet `style`, clock `dead`, door garland, tv `cover`,
    bench back;
  - ground surface `track`;
  - handrail strap length.
- Extra keys:
  - piece keys `avoid`, `cheat`, `depth`;
  - layer `shade` (0-0.8, fg default 0.3);
  - life passerby `y`;
  - location `legacy_colors` (bool or a key -> role map);
  - preset `direction.mood_palette`;
  - shot keys `grade` and `background_people` (also episode-level).
- YAML 1.1 reads a key `on:` as `True`. Piece params map it back to `on` / `off`, both in the engine and in
  `pack_model`.
- fg is screen-anchored: it follows the camera zoom with its own `depth`, not the set's world coordinates. mg is
  drawn behind the characters.
- `tests/test_pack_kit.py` builds its root from the tracked files plus not-yet-committed engine data in `presets/`
  and `locations/`. User pack data is gitignored (`locations/_user`).
- `tests/test_pack_v3.py` and `tests/test_pack_field.py` used to expect `chairs: seat` and `hold-rail` upgrades
  "waiting for G9". They now assert that those values are drawn directly.

### Gate results

| Gate | Target | Result |
|---|---|---|
| Location gate, 18 locations (17 YAML + image-only `lake_dusk`) | all pass | **all PASS** in 5.7 s (`location_gate.json`) |
| fg cover / blur ratio | 3-25 % / <= .3 | 3.2-10.8 % / .01-.30 |
| bg / mg edge contrast | <= .9 | .19 (mountains) - .90 (track); classroom .86 |
| Background life, weakest 1 s window | > .0002 changed | min .0003 (dark_corridor, abandoned_house dust / flicker); metro_coach .032 |
| Hue families | <= 5 | 0-2 per location |
| must_show in frame | all | all, 18/18 |
| Character contrast (19 shots, 33 characters) | dE >= 25 or L ratio >= 1.8 | all pass; lowest dE: bunty 26.3 in dark_corridor, dadi 29.0 in temple_courtyard |
| Metro coach from YAML pieces only / location from 3 image layers only | pass | pass / pass (fg .072, blur .28, bg/mg .32) |
| Unknown ids (location / piece / life / prop) | stand-in + warning | pass, also in direction_check (`spaceship_bridge` -> classroom, warning) |
| New YAML-only character | renders | pass (matte key present, contrast measured) |
| Legacy SSIM vs G0 | >= 0.99 | part1, horror, motivational: SSIM min **1.0** (`tools/golden.py check`, 104 s) |
| Tests | green | **1042 passed, 2 skipped**; 35 new tests in `tests/test_engine_v2_locations.py` |

### Timings

- Location draw for the gate (540x960): 15-84 ms per location.
- Warm single-frame preview at 1080x1920 on the 19-shot proof: max **0.039 s**, mean 0.018 s.
- First frame of a location not seen before in the process: max **0.121 s**, mean 0.069 s. This includes the fg
  blur cache fill. Blurring each ink cluster's own bbox (left and right fg pieces separately) took it from 0.34 s
  to 0.12 s with pixel-identical output.
- Image location: one cold decode and snap 1.25 s, then cached on disk; warm 6 ms.
- Full render of the proof: 52.07 s of video in 15.8 s, so **0.30 s per second of video**.

### Proofs (`videos/v2_proofs/G9/`)

- `g9_locations.mp4`: 19 shots, one per location (17 YAML, image-only `lake_dusk`, unknown `spaceship_bridge`).
  It includes grades, background people, `hold-rail` in the metro coach and the YAML-only character `meera`. It
  ships with its `.direction.json`.
- `key_frames_sheet.png` and `key_<shot>.png`: middle frame of every shot.
- `location_gate.json`, `render_report.json`.
- The proof episode, its YAML character, the image fixtures and synthetic audio are in the session scratch
  (`engine_v2/g9/proof_ep/`). The image fixture generator is `tests/loc_fixtures.py`.

### Known issues

- **`chair: seat` does not snap to a seat piece.** The character sits where its cast `x` puts it, with no chair
  drawn. Line it up with the bench or seat row by hand.
- **The gate measures `must_show` on a rest frame.** It uses the static wide framing; direction_check checks it
  per frame only for wide sizes.
- **The schema's `episode_dir` context is sticky.** Episode-local locations stay visible to later `has()` calls
  in the same process until another episode is checked.
- **Duplicate legacy names.** `dark-corridor`, `abandoned-house` and `rooftop-sunrise` still exist as legacy bg2
  names next to the YAML ids `dark_corridor` etc. In format 2 both spellings draw the YAML location; in format 1
  the hyphen names keep the bg2 art. The catalog lists both.
- **`held: cards`** (RESERVED props, G9 in pack_vocab) is still planned. Prop drawing was not part of this step.
- **Proof direction_check fails unrelated to G9:**
  - `lipsync`: synthetic tone audio;
  - `neighbour_shots`: the proof is all wide shots by design;
  - `frame1_motion`.
- **Subtle life.** Dark interiors (dust / flicker) pass the life gate with little margin (.0003 vs .0002).

## G9 fix: gate issues from the verifier (hands on straps, image plates through the camera)

### What was changed

- **`hold-rail` fists close on a strap (BLOCKING).** Before, the gesture only raised the hand above the shoulder.
  It never looked at the coach's straps, so the fists floated 55-80 px beside the rings.
  - `engine/pieces.py`: `handrail_straps()` holds the strap geometry. It is shared by the drawing and the new
    `grip_features()`, which returns straps as (pivot, length, sway, id), the rail as a bar and poles as segments.
    A camera `grab` offset lets the set draw a strap pulled to an angle, or leave it out.
  - `engine/locations.grips(name, t, …)`: the location's grip features in wall design space. They include the
    same parallax, set shift, camera cheats and coach shake that `draw_set` uses (`_skipped` / `_piece_dx` are
    now shared with `_draw_pieces`).
  - `engine/framing.grip_points()`: moves each holder's features into its rig units, through the wall matrix and
    then the holder's own matrix. Holders are posed in turn, and a strap one holder takes is not offered to the
    next. The result goes into `offs["grab"]`, so the set draws the pulled or replaced strap in the same frame.
  - `engine/rig.hold_rail_grip()`, the order of choice:
    1. A strap ring the arm can reach. The fist may pull the strap up to `STRAP_PULL` = 0.5 rad from its sway.
    2. The rail.
    3. A pole.
    - A grip point is in reach at ≤ 0.96 of the arm. It must not be below the chest, and not on the head or hair.
      Before this rule, a ring hanging at head height put Bunty's fist in his hair.
    - With nothing in reach, the fist holds an own, longer strap. It hangs from the rail straight above the fist,
      or from above the frame in a set with no fixtures. It replaces the set strap nearest the fist, so no strap
      is drawn twice.
    - The fist is exact: it is not moved by the neighbour clearance.
    - The strap's ring is drawn round the fist, between the palm and the fingers.
  - Telemetry: every hold-rail fist is a `held` contact (item `strap`, `own-strap` or `rail`). The grip point is
    computed again from the location (the drawn ring, or the own strap's top on the rail), so `contact_gate`
    checks it at ≤ 2 px like any held object.
- **Image plates fit the shot camera (BLOCKING).** Before, `_image_layer` fitted the plates only to the 720x1280
  design frame. A wide two-shot sees more than that, so:
  - the bg's `EXTEND_PAD` stretched edge pixels into streaks;
  - the right mountain ended in a vertical step;
  - the mg (`EXTEND_NONE`) cut the left tree with a hard edge.

  The fix:
  - `framing.view_extent()`: the wall layer's design rect that the camera sees over the whole shot (9 moments of
    the move). It is passed as `offs["view"]` for locations with image layers.
  - `locations.image_fit()`: scales the bg and mg plates by one factor per shot. The anchor is the frame centre
    x on the stand line, so the ground stays under the feet and the two plates stay registered. They grow until
    they cover the view with a 2 % margin, up to 3x. The factor is constant over a shot, so nothing breathes.
  - Past the fit (long pans, track cameras), the plates continue mirrored (`EXTEND_REFLECT`). They are never
    stretched and never cut.
  - The fg plate stays screen-anchored, as before.
- **New gate item `camera`** (`engine/location_gate.camera_check`, part of `measure()`):
  - It stages a real format-2 wide two-shot (bunty + pappu) at the location and draws the set layers through
    `framing.build_scene` at 0 / 50 / 100 % of the shot.
  - In a probe render, the plates are not extended, the base is painted `ff00ff` and haze is off. Two things are
    measured:
    - `plate_cover`: the share of the frame each plate's own pixels cover (device box). Must be ≥ 0.999.
    - `bg_uncovered`: probe-colour pixels left in the frame. Must be ≤ 0.0005.
  - It runs on every library location, so a piece set that leaves the bare base visible would fail too.
  - With the old fit forced back on, lake_dusk fails: plate_cover 0.66, bg_uncovered 0.337.
- **chai_tapri fg (minor):** the front table, kettle and matka moved down into the bottom corners: the table top
  is at y 1080 and nothing crosses the legs. The office's front monitor was lowered the same way.
- **metro_platform display (minor):** `display` scrolls only when its text is longer than the board. A text that
  fits stays centred, and with `blink` life its LEDs dim every 1.2 s. `led_display` moved between the first two
  pillars at 440 wide, so "NEXT TRAIN 2 MIN" is fully readable in frame.
- **Life margins (minor):**
  - `sway` now also works on an ajar door (it creaks open and back; a shut door stays shut), a cobweb and a
    hanging lantern.
  - dark_corridor: `sway` on `door`. abandoned_house: `sway` on `lantern`. Each stays at 3 actors.
  - office: the colleague passer-by the skill lists.
- **Unknown life params warn:** in `locations.parse`, a param that is unknown, not in the enum or not a number is
  dropped with a warning, e.g. `life 'birds': param 'bogus_param' is not used (ignored)`.

### Gate results

| Gate | Result |
|---|---|
| hold-rail contact (shot 09, frames 2/30/60/95 %) | Bunty on a pulled set strap, d 0.000-0.001 px; Riya on an own strap from the rail (ring 1.10 x arm out of her reach), top on the rail d 0.0 px; `contact` item: grips max **0.001 px over 168** frames (`fix/hold_rail_grips.json`) |
| Pixel check (test) | the set's ring pixels are drawn within 14 px of every set-strap grip point (set-only render) |
| Image location through the real camera | lake_dusk `camera`: plate_cover bg **1.0** / mg **1.0**, bg_uncovered **0.0** (old fit: 0.66 / 0.337, FAIL) |
| Location gate, 18 locations | all PASS (`location_gate.json`), camera check on all: bg_uncovered 0.0 |
| Life, weakest 1 s window (gate, 540x960) | dark_corridor .0015 (was .0003), abandoned_house .0021 (was .0003), office .0141 |
| Life, independent 1080x1920, 0.25 s steps, every 1 s window | min track .00078, dark_corridor .00087 (was .00026), rooftop .00095, office .00938 (was .00037), abandoned_house .00171 (was .00030) |
| Character contrast (19 shots) | all pass; lowest bunty / dark_corridor dE 26.3 |
| Legacy SSIM vs G0 | part1, horror, motivational: SSIM min **1.0** |
| Tests | **1046 passed, 2 skipped** (4 new in `tests/test_engine_v2_locations.py`) |

### Timings

- Full render of the proof: 52.07 s of video in 16.0 s, **0.31 s per second of video**.
- Warm single-frame preview at 1080x1920: max **0.032 s**.
- The first frame of each shot (keyframes.py) is 0.118 s max.

### Proofs (`videos/v2_proofs/G9/`)

- `g9_locations.mp4`, `key_*.png`, `key_frames_sheet.png`, `render_report.json` and `location_gate.json` are
  re-rendered.
- `fix/` holds the following:
  - `strip_<shot>.png`: frames at 2/30/60/95 % of shots 09 (crop on the fists), 18, 05, 08, 10, 11 and 03.
  - Full frames of 09 and 18 at the same moments.
  - `hold_rail_grips.json`.

### Known issues

- A hold-rail grip is chosen again on every frame. Two straps that are nearly equally good could swap between
  frames. This was not seen in the proof.
- A track camera's truck is not part of `view_extent`. Past the fit, the plates show mirrored, not stretched.

## G10: camera moves and transitions (S13 + S14)

### What was built

- **`engine/camera.py` (new): one model for every camera move.** `parse` turns a `camera:` value into a spec.
  `state(spec, t, d, fps)` returns zoom, pan and shake, and both the framing path and the staged path use it.
  - `slow-push`: 5-12 % over the whole shot (default 8 %). Linear, so the zoom per frame is constant.
    `push-in`, `slow-zoom` and `pull-out` use the same curve.
  - `punch-in`: 3-5 frames (default 4) to 100-125 % with a cubic ease-out, then holds. `at:` sets the start,
    default 30 % of the shot.
  - `snap-zoom-out`: starts tight on the focus face and snaps out in 4-6 frames (default 5). The framing solver
    validates only the rest frame.
  - `pan` / `pan-left` / `pan-right`: 0.3-0.8 s (default 0.6 s), smoothstep. `amount` is the travel in design px.
  - `shake`: as a move, or as a `shake:` accent on top of another move. It decays, is deterministic per shot,
    and lasts 0.2-0.4 s (or follows the voice).
  - `track` and the G9 foreground parallax are unchanged.
  - `RANGES` holds the skill's limits. Out-of-range values warn; a punch-in above 60 % or a bad shake is an error.
  - **The zoom punch is off by default in v2.** `zoom_punch: true` brings it back, with a "two main moves" warning
    when it is combined with a move. Format 1 keeps it, as before.
- **`engine/transitions.py` (new): S14 types** `whip-pan`, `match-cut`, `object-wipe`, `smash-cut`, `sound-lead`,
  plus `cut` and `fade-black` (episode `end: fade-black`). Each is set per shot with `transition:` (a string or a
  dict), and `camera: whip-pan` on a shot means a whip-pan transition into it.
  - **Whip pan:** N frames (default 5) straddle the cut, with N//2 frames of A and the rest of B. Each frame is
    shifted with an ease-in-out curve and smeared horizontally (a box blur, cumsum). A whoosh is placed so that
    its own onset (10 % of its peak 5 ms RMS) lands on the whip midpoint.
  - **Object wipe:** an original foreground shape (a person's back in a checked shirt, a pillar, or a dark
    shape) crosses the frame in N frames (default 8) with a 5-copy motion blur. It covers the whole frame at the
    cut, and the cut is hidden behind it. Its matte kind is `wipe`.
  - **Sound lead (J-cut):** `retime` lengthens the previous shot by L. The next speaker's line onset and the
    shot's sfx start L before the picture cut. The lip sync and captions shift with the line.
  - **Smash cut:** quiet before the cut (default 0.6 s of the previous shot, ducked by −40 dB; the previous shot
    is lengthened by that time), then a hard hit on the cut. The preset can rename the sfx in
    `direction.transition_sfx`; built-in recipes are used otherwise.
  - **Match cut:** the anchor (`from` / `to`, the face or body) is measured at A's last frame and B's first frame
    with a probe `build_scene`. One side gets a constant reframing matrix so the anchors line up in centre and
    size. The limits are hard: the frame stays covered, the zoom is at most 1.6 and may grow only 15 % past the
    size ratio, and every face that was in the platform safe box stays inside it (union of 16 probe frames plus
    a 1 % margin). The smaller-anchor side is reframed by default; the other side is used when it lines up more
    than 1 px better.
  - **Fade to black:** a fade in at the start or a fade out that is fully black on the last frame.
  - `flash`, `glitch` and `iris` stay available but are listed in `AVOID` for v2 (the skill leaves them out).
  - The v2 default transition is `preset.direction.transition`, or `cut`.
- **Engine plumbing:**
  - `framing.Cam.dyn` and `shots._build_staged` both call `camera.state`.
  - `shots.build_scene` is now a wrapper. It applies the match matrix, builds the scene, then adds the wipe
    layers.
  - `render.build_audio` (v2) retimes the shots and shifts the lines and sfx. It places the transition sfx with
    their recipe and ducks the smash quiet windows.
  - `render.draw_full_frame` paints the fade and runs `post_frame` (the whip) before captions.
  - The telemetry adds `mv`, `trfx`, `fade`, `snap`, `match`, `audio_events` and `audio_quiet`, plus header
    `camera_spec`, `camera_timing`, `transition_spec` and `audio_shift`.
- **Schema / direction check / vocab:**
  - The v2 names are format 2 only.
  - `end:` is a new episode key: `cut` or `fade-black`.
  - `direction_check` gains `check_camera_moves` and `check_transitions`. Hidden cuts (match, wipe, whip, fade)
    are exempt from the across-cut SSIM rule. Snap-zoom frames (`cam.snap`) are exempt from the safe-zone, size
    band and set-line checks.
  - The pack vocab has synonyms: punch in, crash zoom, snap out, whip, swish, wipe, j-cut, sound bridge, smash.
  - `pack_kit/` and `EPISODE_FORMAT.md` are regenerated. The format doc has a new section "Camera moves and
    transitions (format 2)".
- **Gate: `engine/camera_gate.py` + `tools/camera_gate.py`.**
  - It measures from the telemetry, the decoded video frames (270x480 grey), the matte and the decoded mp4
    audio.
  - `--voices` writes deterministic proof voices, which are synthetic and non-periodic, so the onsets can be
    located.
- **Proof episode `samples/v2_camera.yaml`** ("Aloo Paratha Case", comedy, 9 shots): one move or transition per
  shot.

### Gate results (`videos/v2_proofs/G10/camera_gate.json`, ALL PASS)

| Gate | Result |
|---|---|
| Main moves per shot | max **1** (01=1, 03=1, 04=1, 05=1, others 0; the shake on 08 is an accent) |
| Slow push 01_sir | amount **0.0792** (asked 0.08), spread 1.0 (constant zoom per frame) |
| Punch-in 03_sir | **4 frames**, to **1.125**, holds 30 frames (asked 0.2: `move_fit` gave 0.625 of it to keep the close-up band) |
| Snap zoom out 04_bunty | **5 frames**, amount 0.45 |
| Pan 05_pappu | **0.6 s**, travel 80 px |
| Shake accent 08_mummy | 100 % of the energy inside its 0.3 s window, peak 5.4 px |
| Pixel zoom (phase correlation) | 03: 4 moving frames, **1.1237** vs telemetry 1.125; 04: 5 moving frames, 0.6924 vs 0.6897 |
| Whip pan + whoosh 02_pappu | smear frames 97-101 (5), midpoint 98.93, whoosh onset 99.0: **0.07 frames** off (gate ±2) |
| Object wipe 09_bunty | coverage **1.0 / 1.0** at the two cut frames (gate ≥ 0.95) |
| Sound lead 06_mummy | asked 0.6 s, measured 0.6 s, **0.0 frames** off (gate ±1) |
| Smash cut 08_mummy | −82.0 → −11.2 LUFS, jump **70.8 LU** (gate ≥ 12) |
| Match cut 07_pappu | anchor distance **0.009 W**, size ratio 0.966 (gate ≤ 0.02 W, 0.8-1.25); A (06) reframed 1.025 |
| End fade | luma **0.0** on the last frame |
| Transition whooshes | 1 ≤ 1 |

- **Direction check (`direction_report.json`):** everything passes except `lipsync`, which fails on the synthetic
  proof voice (the same known issue as the earlier proofs), and `set_lines`, which warns (known tangents).
  - The safe zone passes on all shots. Before the match reframe respected the safe box, 07_pappu's face left it
    for 6 frames.
- **Legacy SSIM vs G0:** part1 732/732, horror 434/434, motivational 464/464 frames at SSIM **1.0**
  (`legacy_ssim_gate.json`).
- **Tests:** **1077 passed, 2 skipped**. There are 31 new tests in `tests/test_engine_v2_camera.py`:
  - move curves and the main-move count
  - schema
  - whip frames, smear, fade and retime
  - a 720x1280 render of 5 shots with the gate, plus a dry-telemetry match cut

### Timings (`timings.json`)

- Full render: 21.93 s of video in 7.3-7.9 s with 6 workers and the matte pass, **0.33-0.36 s per second of
  video**.
- Single-frame preview at 1080x1920: warm max **0.049 s**. The first frame of a shot is at most 0.107 s; that
  includes the match-cut solve (34 probe scenes on a 1x1 surface).
- The camera gate takes 5.3 s and the frame strip 3.2 s.

### Proofs (`videos/v2_proofs/G10/`)

- `v2_camera.mp4`, plus its `.direction.json`, `.lipsync.json` and `.matte.npz`.
- `camera_gate.json`, `direction_report.json`, `legacy_ssim_gate.json` and `timings.json`.
- `v2_camera_strip.png`: 4 fps with the telemetry overlay. `v2_camera_shots.png`: the first, middle and last
  frame of each shot.
- `keys/key_t*.png` and `keys_sheet.png` cover these moments:
  - whip: −2, mid, +2
  - punch: before and after
  - snap: tight and out
  - pan: start and end
  - sound lead: before the cut and on it
  - match: A and B
  - smash: A and B
  - wipe: in, cut and out
  - fade, and the last frame

### Known issues

- **Punch-in shortened by the band fit:** a punch-in that would push a close-up out of its size band is scaled
  down by `move_fit`. The proof asked for 0.2 and got 0.125. This is reported in `move_fit`, but the zoom is not
  re-timed.
- **No multiplane pan:** a pan moves the set and the cast together. Only the G9 foreground plate moves with
  depth, and the 40 px pan in 05 is subtle.
- **Snap zoom out:** its tight start is not validated by design (it is exempt from the safe-zone, band and
  set-line checks while `snap` is on).
- **Match reframe:** it applies to a whole shot and gives way to the safe box. When both shots fill the box
  (two close-ups of jittery faces), the match falls back toward the identity and the anchors can miss by more
  than 0.02 W. Pick compatible sizes. In the proof, 06 was changed to a close-up and A is the side that gets
  reframed.
- **Sound lead:** it shifts the line and the shot sfx, but not contact sfx (they stay on the picture).
- **Shake:** a `follow_voice` shake runs for the whole line, not a 0.2-0.4 s window.
- **Lipsync:** the check fails on the synthetic proof voices.
- **`RENDERER_VERSION`:** it was not bumped. v2 output changed, because the zoom punch is now off by default,
  but format 1 output is identical. Bump it if cached v2 renders must be invalidated.

## G11: sound (S16)

### What was built

- **`engine/sound.py` (new): the format-2 sound engine.** `render.build_audio` (v2 branch) calls it. Format 1
  keeps the earlier audio path: the bits are identical.
  - **Five stems:** `voice`, `music`, `ambience`, `sfx` and `foley`. They sum exactly to the mix, because the
    master gain curve (`audio.normalize_loudness(..., want_gain=True)`, which now returns the per-sample gain
    including the true-peak limiter) is applied to every stem. They are written to `<video>.stems/*.wav`, and
    the plan is written to `<video>.sound.json` (lines, events, beats, snaps, quiet windows, priority cuts and
    loudness).
  - **Settings:** the defaults are merged with preset `direction.sound` and then the episode `sound:` value,
    with clamps. Keys: `duck_db` 10, attack 0.04 s, hold 0.3 s, release 0.35 s, `voice_lu` 6 (+1.5 margin),
    `ambience_lu` 20, `climax_quiet` 0.7 s, `quiet_db` −40, `snap` [] (`cuts`, `sfx`), `snap_window` 0.25 s,
    `xfade` 0.08 s, `foley_gain` 1, and the switches ambience, events, footsteps and stems. Shots can set
    `sound: {ambience, climax, snap, events}`.
  - **Ducking:** music and ambience are pulled down under every voiced line with a sidechain envelope (look-ahead
    attack, hold, release).
  - **Voice priority pass:** for each line window, the K-weighted loudness of the voice is compared with the sum
    of the other stems. When it is under `voice_lu` + margin, the others are lowered inside that window (up to 3
    passes).
  - **Ambience generated in code (no samples):** 21 beds: the 20 catalog ids plus `drone`. Each is built from
    parts:
    - room tone, 50 Hz hum, fan flutter
    - babble (sawtooth "voices" with random syllable envelopes)
    - traffic with horns and pass-bys
    - water, rain, wind gusts
    - birds, crickets, bells, cup clinks, keys, chimes, keyboard clacks, a pressure-cooker whistle
    - tanpura and a drone, a hospital monitor
    Location files resolve through `AMBIENCE_ALIASES` (for example `metro-coach` → `metro`, `chai-stall` →
    `market`, `horror-wind` → `wind`). The location's tags are the fallback, then the legacy background map.
    The beds are normalised to voice LUFS − `ambience_lu` and crossfade with equal power at cuts. A sound-lead
    J-cut brings the next bed in early, and split panes mix both beds.
  - **Action sound events:**
    - **Footsteps:** taken from the real walk plans. `stage2._walks` appends each plan to `R["_walk_probe"]`
      while the shots are probed on a 1x1 surface, and `walk.events` gives the foot plants, including shuffle
      steps after arriving. The surface comes from the floor piece (`wood`, `tile`, `metal`, `soft`, `carpet`),
      and the weight from the rig height.
    - **Door open/shut:** from the sampled `open` value of a door prop.
    - **Phone buzz:** from a phone prop's `buzz:`.
    - **Hits:** a hit on each camera shake start, plus lightning thunder. Contact sfx (G5) go to the foley stem.
    Every event is quantised to the first frame that shows the action, using the same float test as the walk.
  - **Beat grid:** the synth bed has an analytic step grid. A music file uses `librosa.beat.beat_track`, or a
    numpy onset/autocorrelation fallback. Half or double tempo is folded into 80-160 BPM, beats are refined to
    onsets, and the tempo is the median beat spacing. `snap: [cuts, sfx]` moves cuts and sfx (sfx `snap: beat`)
    to the nearest beat within `snap_window`. A speaking shot is never made shorter than its line, and a silent
    shot keeps at least 0.5 s.
  - **Climax silence:** shot `sound: {climax: true | {quiet, hit}}` or episode `sound: {climax: <shot id>}`
    lengthens the previous shot by the quiet time. Every stem is at −40 dB in the window, then the optional hit
    lands on the cut.
  - **Master:** −14 LUFS integrated, ≤ −1.5 dBTP (the preset `mix`).
  - **Schema:** `check_shot` and `check_episode` cover the `sound:` keys. Ambience ids are validated against the
    aliases.
- **Small changes elsewhere:**
  - `engine/render.py` (v2 build_audio: retime, beat grid, snap, then `sound.build`; `render_episode` writes the
    stems and `tel["sound"]`)
  - `engine/audio.py` (`want_gain`; legacy numerics identical)
  - `engine/stage2.py` (walk probe hook)
  - `engine/schema.py` (`sound` keys, sfx `snap`)
  - `engine/direction_check.py`: the PENDING `voice_loudest` item is replaced by `sound_checks`, which adds four
    items: `voice_loudest`, `action_sounds`, `climax_silence` (warns when no climax is marked) and `ambience`.
  - `engine/camera.py`: `(1-u)**1.5` became complex on the last shake frame (u = 1+2e-16) and crashed cairo; it
    is now clamped (a G10 bug).
  - `engine/props.py`: in a format-2 shot, a small phone scales its screen inset, shake and buzz lines with its
    height (k = h/220). Format 1 has k = 1, the same drawing.
  - `app/api/pack_vocab.py` and `pack_model.py`: the ambience vocab comes from `engine/sound.AMBIENCE` and now
    includes `drone`. The G11 "planned" row is gone, and location ambience resolves aliases.
  - `pack_kit/` and `EPISODE_FORMAT.md` are regenerated (new section "Sound (format 2)").
  - `app/requirements.txt` adds `librosa>=0.10`. librosa 0.11.0 was installed with numba and llvmlite.
- **Gate: `engine/sound_gate.py` + `tools/sound_gate.py`.** It measures only from the files: the decoded mp4,
  the stems, the telemetry and the plan.
  - `voice_priority`: per line, voice LUFS − others LUFS ≥ 6 LU.
  - `footsteps`: telemetry foot plants (the planted flag goes False → True), compared with 1 ms onsets in the
    foley stem, ±1 frame, plus a stray check.
  - `climax`: window LUFS ≤ −40, ≥ 25 LU under the programme, voice peak ≤ −50 dB, length ≥ 0.4 s, jump ≥ 12 LU.
  - `loudness`: −14 ±1 LUFS and true peak ≤ −1.45 dBTP (−1.5 with a 0.05 tolerance).
  - Extras:
    - `impacts`: hit, door and buzz on their frame
    - `beats`: the snapped cuts and sfx are on a beat, and the detected tempo of the music stem is within 2 %
    - `ambience_floor`: −45 to −30 LUFS in the gaps
    - `stems_sum`: correlation ≥ 0.99
- **`tools/sound_plan.py`:** a PNG of the stem envelopes with the lines, quiet windows, foot plants vs foley
  onsets, events and beats.
- **Proof episode `samples/v2_sound.yaml`** ("Result Day", comedy, 8 shots):
  - a street walk-in (track)
  - a phone buzzing on the chai counter
  - a classroom door opening
  - Sir walking in with a shake hit
  - a two-walker track with an sfx snapped to a beat
  - a silent board shot
  - the 0.7 s climax quiet then a boom on 07
  - home

### Gate results

`videos/v2_proofs/G11/sound_gate.json` (v2_sound, 19.5 s): ALL PASS.

| Gate | Result |
|---|---|
| Voice ≥ others + 6 LU | min **13.78 LU** over 6 lines (01 24.6, 02 17.4, 04 19.2, 05 13.8, 07 30.3, 08 29.9) |
| Footsteps ±1 frame | **24/24** plants with an onset, max **0.026 f**, mean 0.014 f, 24 step sounds, 0 stray |
| Quiet pre-climax | 07_bunty: **0.7 s at −73.4 LUFS**, 59.3 LU under the programme, voice silent, jump **59.4 LU** |
| Loudness | **−14.1 LUFS**, true peak **−4.5 dBTP** (master: input −10.9 → −14.0, limiter 0.6 dB) |
| Impacts | phone-buzz +0.001 f, door-open −0.013 f, hit +0.012 f |
| Beats | cuts snapped to 3.5 / 8.0 / 15.5 s (0.0 f), boing sfx 11.5 s (−0.004 f); librosa on the music stem 119.79 BPM (ratio 0.998), 81 % of beats on the grid |
| Ambience floor | −33.7 and −35.0 LUFS-S in the 2 gaps |
| Stems sum | correlation 0.9976 (AAC vs WAV stems) |

- **Ducking (measured on the stems):** music −51.2 dB inside lines vs −40.9 between, **10.3 dB**. Ambience
  −41.4 vs −34.0, 7.5 dB.
- **Stem loudness:** voice −14.0, music −44.8, ambience −38.9, sfx −21.2, foley −32.7 LUFS.
- **Part 1 as format 2** (`part1_v2_sound.mp4`): the 12 Part 1 shots with the user's real converted lines,
  read-only from `converted/part1`, 30.5 s. ALL PASS.
  - Voice priority min **6.99 LU** over 11 lines. The priority pass lowered the others by 1.33 / 5.9 / 6.27 dB
    under 05_bunty / 07_bunty / 11_sir.
  - −14.1 LUFS, −4.5 dBTP, and the phone buzz lands on its frame (+0.005 f).
  - Footsteps and climax are n/a (no walks or climax marked). Stems sum correlation 1.0.
- **Direction check (`direction_report.json`):** 29 pass, 2 fail, 1 warn. All four new sound items pass. The
  fails are known and not about sound: `lipsync` on the synthetic proof voices, and `layers` must_show (01
  lamp_post, s03 clock: the G9 framing). `set_lines` warns.
- **Legacy SSIM vs G0:** part1 732/732, horror 434/434, motivational 464/464 frames at SSIM **1.0**. The audio is
  bit-identical, max diff 0 (`legacy_ssim_gate.json`). This was re-run after the props.py change.
- **Tests:** **1141 passed, 2 skipped** (baseline 1077). There are 64 new tests in
  `tests/test_engine_v2_sound.py`:
  - settings merge, every location resolving, aliases, the pack catalog equal to the engine list
  - each ambience finite and deterministic
  - footstep and action onsets
  - the meter vs ffmpeg ebur128 (≤ 0.3 LU)
  - beat detection at 100/128/150 BPM, tempo folding, the numpy fallback
  - cut snap that never shortens a line
  - duck gain, the priority pass, the climax retime and windows
  - schema accept/reject/warn
  - a 720x1280 three-shot render through the sound gate and direction check
  - format 1 has no stems

### Timings (`videos/v2_proofs/G11/timings.json`)

- Full render, 6 workers, matte every 6: v2_sound 19.5 s in 9.84 s (**0.50 s per second of video**, the walk and
  matte heavy proof). part1_v2_sound 30.5 s in 10.78 s (**0.35 s/s**).
- v2 audio build: 1.58 s (v2_sound) and 1.46 s (part1 v2). Legacy: 0.68 s.
- Ambience generation: 0.06-0.9 s per 30 s bed.
- librosa runs only for user music files: about 1.2-1.6 s including the import.
- Single-frame preview at 1080x1920: warm max **0.051 s**, mean 0.024 s. The preview has no audio, so it is
  unchanged.
- The sound gate takes 1.6-1.7 s.

### Proofs (`videos/v2_proofs/G11/`)

- `v2_sound.mp4`, plus its `.sound.json`, `.stems/` (5 WAVs), `.direction.json`, `.lipsync.json` and
  `.matte.npz`.
- `sound_gate.json`, `direction_report.json`/`.txt`, `timings.json` and `legacy_ssim_gate.json`.
- `v2_sound_soundplan.png`: the stems over time. The foot plant ticks sit on the foley onsets, the grey quiet
  band is before 07, and the boom is on the cut.
- `v2_sound_strip.png`, `v2_sound_shots.png`, `keys/` and `keys_sheet.png`. The keys cover the walk, the phone
  buzzing on the counter, the door before and after opening, Sir, the beat-snapped two-shot, the quiet board shot,
  the climax close-up and home.
- `part1_v2_sound.mp4` with its sidecars, `part1_v2_sound_gate.json` and `part1_v2_sound_soundplan.png`.
- `ambience_spectrograms.png`: one spectrogram per generated bed.

### Known issues

- **Synthetic audio not judged by ear:** the ambience, babble, foley and stingers are generated and were checked
  only by meters and spectrograms, never by listening. A person should listen to `v2_sound.mp4` (the
  direction-check `watched` item).
- **Music does not change with the beat:** there are no cues per beat or section. Only cuts and sfx snap to the
  grid. The built-in bed is quiet: about −41 LUFS between lines (preset volume 0.09).
- **Packs cannot mark a climax:** the pack importer does not set `sound.climax`. The direction-check `punchline`
  item (pause before a punchline or scare) is still not automated. A `beat: punchline` tag could reuse
  `climax_windows`.
- **Phone buzz needs a phone prop:** a phone held through a `hold:` contact cannot buzz.
- **Glide walkers have no footsteps:** a dog or a wheel glide has no foot plants.
- **Mono mix:** the mix has no stereo panning. The encoder upmixes to the AAC stereo spec.
- **Priority pass can bury an sfx:** it can lower a loud sfx that was meant to sit under a line (it is reported in
  `sound.json` `priority`).
- **librosa is a heavy dependency** (numba and llvmlite). Without it, the numpy fallback is used.
- **`RENDERER_VERSION` not bumped:** v2 audio changed, but bumping it would make the app re-render the user's
  existing videos. Bump it when cached v2 renders must pick up the new sound.
- **Stale stems:** the app does not clean up old `.stems/` directories when a video is deleted.
- **G10 code touched:** the camera shake clamp fixes a crash that this proof found.

## G12: extras (Manim data inserts, physics bake, FX accents)

All three are optional and format-2 only. The app renders without Manim (built-in cairo templates) and without
pymunk (a small built-in integrator). Format 1 ignores the new keys with a warning.

### What was built

- **Data inserts** (`engine/inserts.py`, `tools/manim/insert_scene.py`). Shot key `insert:` with kinds
  `count_up`, `bar_chart`, `scale_compare` and `timeline`. The card sits in the platform safe box (`box: top`,
  `middle`, `bottom`, `full` or a rect, clamped to the safe box).
  - The framing solve takes the card's area out of the safe region (`inserts.free_region`), so the camera frames
    the host's face below or above the card, never under it.
  - With `tools/manim/.venv` (`bash setup.sh manim`, pinned `manim==0.22.1`, its own venv), each insert is baked
    once before the frames, as a transparent PNG sequence with exactly n frames. The cache is
    `.cache/inserts/<sha1 of the job>/`, gitignored.
  - Without Manim, or with `REEL_MANIM=0` or `renderer: native`, the same card is drawn by cairo templates. Both
    use the same beats and the same text sizes (`inserts.text_sizes`).
  - Hindi is shaped correctly in both: Manim through Pango with Kohinoor Devanagari, native through HarfBuzz.
  - The card colours come from the genre preset's `direction.mood_palette`. Nothing is genre-specific in code.
  - Manim notes: `format=png-sequence` is needed (plain `png` keeps only the last frame). A static `wait` writes
    one image, so an always-updating tracker is added. `run_time=(k-.5)/fps` gives exactly k frames.
- **Physics bake** (`engine/physics.py`). Shot key `physics:` with `bodies` of 14 items: phone, paper, note,
  tiffin, key, cup, report-card, book, ball, chalk, slipper, box, brick and debris (a seeded burst of polygons).
  - Bodies start at `x, y` or `from: <cast>`. `release: true` makes `engine/contact.py` drop the held item at `at`.
  - Static colliders: the floor (default: the cast's feet), `walls`, `surfaces` and `heads: [cast]`. A head is a
    circle on the rig head centre (the bonk gag).
  - The bake uses pymunk 7.4 with fixed substeps and runs before the frames. The result is per-frame
    `[x, y, angle, visible]` and impacts `{t, body, speed, with}`.
  - Substeps are automatic: the fastest body moves at most 0.35 of the smallest body per step (6 to 24 per
    frame).
  - The floor and walls are 600 px thick static boxes, so small fast debris cannot tunnel. The first version used
    a thin segment and lost 3 of 6 debris pieces through the floor; the new test caught it.
  - Debris pieces of one burst never hit each other (ShapeFilter group).
  - Every on-screen landing gets a material clack on its first visible frame. Plastic, paper, wood, metal, stone,
    cloth and glass have their own tone. Impacts within 0.12 s merge into one crash, and off-screen landings make
    no sound.
- **FX accents** (`engine/fx.py`). Shot key `fx:` with nine accents in the engine's own flat style, all drawn
  in code (nothing copied):
  - Short accents with a life: `pow` (jittered burst plus shaped text), `impact-star`, `dust-cloud`, `hearts`.
  - Ambient accents for the whole shot: `sweat`, `sparkles`, `rain` (two depths plus splashes), `fog` (one
    union path per bank), `fireflies`.
  - Placement is `x, y` or `of: <cast>` + `part`. The space is `world` (moves with the camera) or `screen`
    (weather defaults to screen).
  - `at: impact` + `body:` puts the accent on a physics body's first impact, scaled to the body's size.
  - `pow`, `impact-star` and `dust-cloud` make a hit or poof sound unless they sit on an impact.
- **Glue** (`engine/extras.py`). It provides:
  - the scene layers (back, front, top), merged into `shots.build_scene` for both the staged and the
    camera-framed paths;
  - character anchors in rest coordinates;
  - the physics floor and head probe;
  - sound events for `engine/sound.py`;
  - the schema check;
  - the prebake before the workers start;
  - the `<video>.extras.json` sidecar.
  - Telemetry writes `extras` records per frame for the gate.
- **Gate** (`engine/extras_gate.py`, `tools/extras_gate.py VIDEO --episode EP --json OUT`):
  - Inserts: drawn on exactly n frames, frame index sequence 0..n-1, card inside the platform safe box, face
    overlap ≤ 0.05. For Manim, the PNG count equals n, the PNG size is right and the edge alpha ≤ 8.
  - Physics: drawn transform equals baked transform. The first frame of each floor landing touches the floor:
    the sink is at most one substep of travel, and the gap is at most the bounce since the impact. Every
    on-screen impact has a foley onset within ±1 frame. Two fresh re-bakes from the episode match the hash.
  - FX: drawn on every frame of the window, with matte ink > 0.
- **Other changes**: `schema.SHOT_KEYS` and options (`fx_accents`, `insert_kinds`, `physics_items`),
  `tools/gen_format_doc.py` labels, a new EPISODE_FORMAT.md section "Inserts, physics and FX (format 2)",
  a `setup.sh manim` step (optional, also tried at the end of a full setup), and `pymunk>=7,<8` in
  `app/requirements.txt`.

### Gate

| Gate | Result |
|---|---|
| Facts insert in the safe box with the right frame count | PASS. v2_facts_inserts: count_up 90/90, bar_chart 96/96, scale_compare 96/96, timeline 102/102 frames drawn, sequence 0..n-1, card inside the safe box, src manim, PNG count = n, face overlap **0.0** (`v2_facts_inserts.extras_gate.json`). In pytest the same checks pass with Manim off (src native). |
| Physics bake deterministic | PASS. All three physics shots of v2_extras re-baked twice from the episode give identical hashes. Max drawn-vs-baked error is 0.0008 px. Landings: s02 3/3, 04 4/4. Impact sounds: s02 3/3, 04 11/11 within ±1 frame. Pytest: pymunk and the built-in fallback are each deterministic over two bakes. |
| FX accents render | PASS. All 12 accents in v2_extras are drawn on every frame of their window with matte ink > 0, covering all 9 kinds. Pytest renders every accent, free-placed and anchored. |
| Works without Manim | PASS. The pytest render runs with `REEL_MANIM=0` and the insert is drawn natively. `manim_python()` is None when disabled or missing. The Manim bake test is skipped when the venv is absent. |
| Legacy SSIM ≥ 0.99 vs G0 | PASS. part1 732/732, horror 434/434, motivational 464/464 frames, SSIM min **1.0** (`legacy_ssim_gate.txt`). |
| Tests | **1180 passed, 2 skipped** (baseline 1141). There are 39 new tests in `tests/test_engine_v2_extras.py`. |

### Timings

- Single-frame preview at 1080x1920, warm: **0.05–0.13 s**. The slowest is the first frame of a physics shot,
  which includes the bake and probe.
- Physics bake: 22–30 ms per shot (12 bodies at 14 substeps: 24 ms).
- Manim bake (cold, its own process): 1.1–2.4 s per insert, 1.9 s for a 96-frame bar chart. It is cached
  afterwards.
- Full render, 6 workers, matte every 6:
  - v2_extras: 16.2 s in 6.6 s (**0.41 s per second of video**).
  - v2_facts_inserts: 12.8 s in 5.8–7.5 s with the bake cached (**0.45–0.58 s/s**), and 12.45 s on the first,
    cold run (four Manim bakes, 6.3 s).
- The extras gate takes 0.2–0.25 s, plus the re-bakes.

### Proofs (`videos/v2_proofs/G12/`)

- `v2_extras.mp4` ("Phone Gaya", 7 shots):
  - The phone is flung at 0.8 s while the arms go up, and leaves the frame.
  - s02: it lands and clatters on the floor with an impact star and a dust cloud, in a low wide shot.
  - A DHADAAM! pow on Sir's shake.
  - Books, a chalk box and plaster bonk Pappu's head.
  - Riya with hearts and sparkles.
  - Bunty in rain and fog.
  - A park at night with fireflies and fog.
- `v2_facts_inserts.mp4` ("Ginti ka Kamaal"): the host points up at four Hindi data cards. Shot sizes and
  angles alternate (full, medium, full low, medium high). Facts are checked and their sources are kept in the
  YAML: Census of India, UN WPP 2024, ISRO.
- Each video comes with its `.extras.json`, `.extras_gate.json`, `.direction.json`, `.sound.json`, `.stems/` and
  `.matte.npz`; `*_strip.png` and `*_shots.png`; and `keys_extras/` and `keys_facts/`. The extras keys include the
  throw, the landing, the pow at 5.2 s, the bonk at 7.55 s, the debris, the hearts, the rain and the fireflies.

### Known issues

- **Open-palm `hands-up` hides a held prop:** this is existing rig behaviour. The proof restages the throw
  (hold at the chest, then fling while the arms go up).
- **Fireflies are subtle in daylight:** they read best on a dark grade.
- **FX `of:` anchoring** is not supported in top-view or split panes. Use `x, y` there.
- **Insert card is drawn after the grade,** so it is not in the matte pass. The gate checks it from telemetry
  instead.
- **Manim strokes are thin** (5 px). This is a cosmetic nicety for later.
- **Debris can end the shot mid-air** (falling after a head bounce). This is correct physics, but a director may
  want a longer shot.
- **Rig-item sizes** are measured from `rig.draw_item` at import time (a few ms).
- **`RENDERER_VERSION` not bumped**, for the same reason as G11.
- **The physics bake is per shot:** bodies do not carry across a cut. s02 restages the landing.

## G13: direction checklist, shot list, format doc, catalog (S17)

### What was built

- **Direction checker complete** (`engine/direction_check.py`). Every §17 item is now automated or manual
  (`PENDING` is empty). New checks:
  - `punchline`: a `beat: punchline|scare` (or climax) shot has 0.4-1 s without voice and with a still camera and
    faces before the hit, and a reaction within 1 s after it (a listener's mood change, a silent / `beat: reaction`
    shot, or a `react:` wave).
  - `ending`: the last beat is a peak (or `cliffhanger:`), the video stops within 1 s of the last voice or sound,
    part 2+ opens with a recap of at most 2 s, and `loop: true` matches frame 1 (SSIM >= 0.6).
  - `frame1_subject`: a face >= 18 % of the height or an object / insert >= 15 % of the frame.
  - `text_safe_box`, `text_size`: every readable text (caption, insert card, `pow` word) inside the platform safe
    box and at least 56 px. The new text telemetry (`engine/textlog.py`) records each text's ink box and font size
    in output px; captions, insert cards (cairo and the Manim replay) and fx words report to it.
  - `key_action_safe`: held objects and the insert card inside the safe box.
  - All numbers are in `DEFAULT_DIRECTION`; a preset's `direction:` block overrides them.
  - `CHECKLIST` groups the checks into the 14 lines the Studio shows (Frame 1, Shots differ, Always moving,
    Eyelines, World, Contact, Emotion, Punchline, Ending, Safe box, Text size, Sound, Format, Watched). A group takes
    the worst status of its checks.
- **Schema**: shot keys `beat` (14 story beats), `time`, `cut`, `shotlist`; episode key `loop`. A v2 punchline /
  scare shot without `lead_in` gets the pause (preset `direction.punch_pause`, default 0.5 s).
- **Captions in format 2** are wrapped and placed inside the safe box (format 1 unchanged). Insert text sizes were
  raised to 56 px minimum: scale_compare values at label size, timeline labels in two staggered rows. The insert
  bake key now includes the Manim template's hash, so a template edit re-bakes (G12 cache bug).
- **API** (`app/api/checklist.py`, routes in `app/api/main.py`):
  - `GET /api/episodes/{ep}/checklist?variant=`: the stored report with state `fresh | stale | missing`. It is stored
    as `videos/<ep>/<variant>.checklist.json`, keyed to the video mtime and the episode file hash.
  - `POST /api/episodes/{ep}/checklist` `{variant, wait}`: runs the checker (a job on the `audio` queue, or inline
    with `wait: true`). It runs on the video and its telemetry sidecar, or as a dry run when there is no video.
  - `PUT /api/episodes/{ep}/checklist/watched`: the manual tick, kept until the video changes.
  - The render job runs the checklist on every new video; a failure there never fails the render.
  - `GET /api/episodes/{ep}/shotlist` gives the text; `POST` `{text, save}` parses it against the raw episode,
    validates it, and saves it only when there are no errors.
- **UI** (`app/ui/studio_ui/sec_render.py`): the Video card's right column has a compact two-column list with one
  icon and a short label per item, a refresh button and a "Watched with sound" checkbox. There is no explanatory
  text; the question is in the hover title. The fake API (`tests/e2e/fake_api.py`) serves the three routes.
- **Shot list** (`engine/shotlist.py`, CLI `tools/shotlist.py export|import`): skill §14 text <-> episode YAML.
  - Each field codec is checked against its reverse.
  - An `Extra:` flow-YAML line holds what has no text form.
  - A per-line memory (`shotlist:` key) keeps hand-written phrases, so text -> YAML -> text is identical.
  - Unknown actions, moods and sounds are kept as text and reported as warnings.
- **EPISODE_FORMAT.md rewritten for format 2** (`tools/gen_format_doc.py`). Generated blocks:
  - RULES: the skill rules with the checker's numbers;
  - SAFEBOX;
  - CHECKLIST;
  - SCHEMA: every key set, including camera, sound, insert, physics and fx keys;
  - OPTIONS: format 1 and format 2 lists, plus the presets' direction keys;
  - SHOTLIST: the example as text;
  - EXAMPLE: the new `samples/v2_college_comedy.yaml`.

  New hand-written parts: how to write an episode, the time-string rule of PACK_V3_SPEC 11.6, `location`, the
  missing keys, and the shot-list grammar. The old "a new shot every 2-3 s" wording is gone.
- **Catalog** (`tools/export_catalog.py`): the output shape is kept.
  - New section `engine` with format, safe box, text minimum, beats, shot (sizes, angles, focus parts, pov masks,
    split, lenses, light, grades, size bands), camera moves and defaults, transitions, cast (emotions, aliases,
    gestures, two-hand, held, chairs, looks, positions), contact actions with keys, fx accents, inserts, physics,
    sound (automatic events, ambience, surfaces, impact materials, stems, synth, instruments), presets (pacing and
    direction blocks), the direction defaults and checklist, every key set, and the shot-list lines.
  - `pieces` and `life` now come from the live engine registry (4 pieces were missing: bin, light_patch, marker,
    pot).
  - CATALOG.md has a new section "Engine (format 2)". PASTE_SHORT is unchanged in size (20 KB).
- **Example episode** `samples/v2_college_comedy.yaml` ("Proxy Ka Jugaad", 7 shots, permanent characters):
  - beats hook to cliffhanger;
  - a give contact;
  - a walk-in;
  - a zoom punch;
  - punchline with a pause;
  - a laugh wave in a silent reaction shot;
  - climax silence;
  - it ends on the cliffhanger.

### Gate

| Gate | Result |
|---|---|
| text -> yaml -> text identical | PASS. A hand-written skill-style list (with free phrases and an unknown sfx) comes back identical, with 0 schema errors and warnings. All 14 samples plus part1 pass yaml -> text -> yaml (semantic equal) -> text (identical), and canonical text needs no memory. |
| Checker runs via the API | PASS. With the real engine: POST wait (dry run, state fresh, 14 groups); the job route on the audio queue; stale after an episode edit; video state and the watched tick (kept on a re-run, dropped for a new video). Shot list GET / POST save round trip. |
| EPISODE_FORMAT doc test | PASS. The generated blocks are up to date. Every key of 9 schema key sets is listed, and every catalog value and location is listed. Safe box, checklist, example and its shot list are included, and the doc agrees with PACK_V3_SPEC (format 2, `location`, time strings, safe box in du). |
| UI shows the checklist | PASS. AppTest: 13 labels with pass/warn/fail icons, the watched checkbox reaches the API, and the refresh runs the check. Screenshot from Playwright: `videos/v2_proofs/G13/ui_video_card_checklist.png`. |
| Catalog complete and fresh | PASS. 30 engine lists are all in catalog.json, and `--check` exits 1 on a stale file. |
| Example proof render | `v2_college_comedy.mp4`, 19.3 s. Frame 1, Shots differ, Always moving, Eyelines, Contact, Punchline (pause 1.85 s, reaction shot), Ending (tail 0.24 s), Safe box, Text size, Sound (-14.1 LUFS, climax silence 0.7 s) and Format all pass. World is a warning (set lines near close-up faces). Emotion fails on lipsync with synthetic voices (known). |
| Facts proof (G12 sample re-rendered) | text_size PASS (20 items, min 56.1 px), text_safe_box PASS, key_action_safe PASS, extras gate all pass. |
| Legacy SSIM >= 0.99 vs G0 | PASS. part1, horror and motivational SSIM min **1.0**. |
| Tests | **1215 passed, 2 skipped** (baseline 1180; 35 new in `tests/test_engine_v2_checklist.py`, 1 updated expectation in `tests/test_engine_v2_harness.py`: punchline / ending are no longer pending). |

### Timings

- Example render: 7.6-8.1 s for 19.3 s of video on 6 workers, about 0.42 s per second of video.
- Facts render (with Manim re-bakes): 7.4-14.2 s for 12.8 s.
- Checker with a video: 3.1 s for 19.3 s. A dry run: 1.7 s.
- Single-frame preview at 1080x1920: 0.075 s warm, 0.115 s cold.

### Known issues

- The punchline pause can be longer than the skill's 1 s when climax silence stacks on the lead-in (1.85 s in the
  example). The check only enforces the minimum.
- `shot_sizes` on the facts sample: medium shots under a top card have a face share of 0.21 against the 0.24 band.
  This was already the case at G12.
- The bar chart bars are short in the 0.52 card.
- Lipsync fails on synthetic proof voices.
- `RENDERER_VERSION` was not bumped. Format 2 captions and insert text changed, but format 1 is identical, and
  earlier v2 stages did not bump it either.
- The Manim text telemetry replays the native layout, not Manim's own glyphs.
- Cut detection for reference reels (skill §16) was not built.

## G14: integration, v2 sample reels (S18)

### What was built

- **Synthetic test voice** (`engine/synthvoice.py`). A deterministic, text-driven voice built on
  `lipsync.synth_segment`:
  - vowels become formant vowels (long aa / ee / oo; ai -> e; au / aw / ou -> o);
  - m / b / p become a closure, s / sh / ch / z / f / j become a hiss, t / d / k / g a burst, and the soft
    consonants a weak schwa;
  - punctuation pauses are `,` 0.18 s, `.!?` 0.26 s and `...` 0.42 s;
  - CAPS words and words before "!" are stressed;
  - the pitch falls over a phrase;
  - the voice comes from the character's age / gender / kind (animals and creatures have their own).

  API: `line(text, who)`, `segments(text)`, `voice_of(who)` and `write_episode(episode, out_dir)`, which writes one
  `<shot id>.wav` per spoken shot. It is not TTS: it only gives the lipsync and sound gates real speech structure.
- **Sample runner** (`tools/v2_samples.py [IDS] [--out DIR] [--keys] [--workers N] [--no-strip]`). For each sample it
  synthesises the voices, renders, runs the direction checker, writes the report (json + txt), a 4 fps strip, a shot
  sheet and (with `--keys`) key frames, and adds a row to `samples.json`. It exits 1 when any automated checklist
  line is not `pass`.
- **Seven v2 samples** (`samples/v2/`). All use format 2, are schema-clean (0 errors, 0 warnings), use only the
  permanent cast, and mark the climax:

  | File | Reel | Genre | Cast, location | Length |
  |---|---|---|---|---|
  | `comedy_test_scene.yaml` | "Papa Ka Call" | comedy | Pappu, Bunty; classroom | 16.5 s |
  | `classroom_hook.yaml` | "Galat Group" | comedy | Bunty, Pappu, Riya, Sharma Sir; classroom | 9.6 s |
  | `horror_short.yaml` | "Peeche Kaun?" | horror | Arjun, Chudail; dark corridor | 15.8 s |
  | `facts_short.yaml` | "Purana Sooraj" | facts | Narrator, Chintu; rooftop at sunrise | 22.1 s |
  | `romance_short.yaml` | "Ek Cutting" | romance | Riya, Arjun; chai tapri | 17.1 s |
  | `motivation_short.yaml` | "Ek Baar Aur" | motivational | Arjun, Sharma Sir; track | 15.5 s |
  | `kids_short.yaml` | "Poore Sau!" | kids | Chintu, Dadi, Tommy; kids' room | 15.8 s |

  - **Comedy test scene**: the prototype test scene rebuilt from data. It has a phone hook, a walk-in, a whip-pan,
    a give, a handshake punchline and a reaction close-up.
  - **Classroom hook**: the skill §15 hook. An insert of the send, then "Kisko gaya?!", a snap-zoom-out class
    react wave, the "yeh meme mera hai?" punchline, and an ECU reaction.
  - **Horror**: a whisper hook, then a scare two-shot with a punch-in and a sting, and a fade to black on a
    cliffhanger.
  - **Facts**: count-up inserts and a timeline insert. The figures are from NASA and BIPM; the sources are in the
    file.
  - **Romance**: a cup hand-off, then a cliffhanger with a hearts accent.
  - **Motivation**: a cool grade turning golden, a sit-to-stand turn, a track shot of the run, and the climax at a
    low angle.
  - **Kids**: a walk-in, a report-card give, the punchline "yeh sau nahi, das hai!", a laugh wave led by Tommy, and a
    cliffhanger.
- **Engine fixes the samples drove** (format 1 untouched):
  - `rig.py` / `stage2.py`: a new internal gesture, `hold-up`. In a medium shot, a small held item (phone, cup,
    note, key, tiffin: `rig.hold_up_ok`) is raised to the upper chest, so the key action sits inside the safe box
    above the lower UI band. Tall items (report card, paper) stay at `hold`, because raised they cover the mouth.
  - `framing.py`, three changes:
    - Held objects are a soft safe-box constraint. Wides and fulls pull back down to `HELD_PULL`; mediums go down
      to the face band and the knee limit.
    - Set-line retries. A `no-room` close-up or medium tries the zoom lens. A feet-visible tangent tries camera
      heights (`LINE_HEIGHT_STEPS`) and wide pull-backs, but only while the eye-level rule holds (`_eye_level_ok`).
      The height tries run on eye-level shots only. A dutch shot keeps its height, because its rolled horizon
      must stay through the eye line.
    - The rest measures also sample the deepest lean of each sit / stand (`ACTION_LEAN_U`). A standing-up face no
      longer dips under the safe box.
  - `acting.py`: a seated entry with a mood change keeps its stance, so the feet no longer slide after a stand.
  - `locations.py`: the grades `dawn`, `dusk` and `day` (no grade) now exist. The doc and the catalog already
    advertised them. EPISODE_FORMAT.md's grade row lists every grade.
  - Gate fixes, so the gates match the engine and the skill:
    - `lipsync_gate`: the time comes from the frame number, not the 3-decimal `t`. This removes off-by-one pause
      frames. The flicker check compares families: a mood blend switching wide <-> grin or closed <-> pursed is
      one shape.
    - `acting_gate`: "together" now means the largest group of channels starting within 4 frames, not "within 4
      frames of the first channel". A hand nudged at onset no longer splits a shocked freeze.
    - `rig_gate`: the height ratio skips walkers, which are shorter mid-stride by design.
    - `direction_check`: `set_clear` and `set_lines` say `info` (instead of `not-checked`) on library locations
      without such pieces or lines. `set_lines` skips faces whose centre is off the frame, as framing does.
      `key_action_safe` skips held items of a walker entering or leaving, as the face check does.

### Gate

| Gate | Result |
|---|---|
| All v2 samples render and pass every automated checklist item | PASS, 7 of 7. Frame 1, Shots differ, Always moving, Eyelines, World, Contact, Emotion, Punchline, Ending, Safe box, Text size, Sound and Format all pass. Watched is manual. |
| Loudness | -14.0 to -14.3 LUFS, true peak <= -4.5 dBTP |
| Climax silence | 0.7 s at -70 to -74 LUFS in every sample |
| Punchline | Pause before the hit 1.15-4.87 s (time without voice), and a reaction shot within 1 s in every sample |
| Ending tail | 0.30-0.95 s |
| Lipsync | Every line has >= 3 shapes (drawn 3-4). Mouths are closed in every pause frame, and brows rise on stressed syllables. |
| Text | The facts sample has 14 texts, the smallest 56.1 px, all inside the safe box |
| Legacy SSIM >= 0.99 | PASS. `tools/golden.py check`: part1, horror_sample and motivational_sample SSIM min **1.0** |
| Single-frame preview at 1080x1920 | 0.10 s warm, 0.15 s cold (limit 0.3 s) |
| Tests | **1250 passed, 2 skipped** in 5 min 40 s (baseline 1215). The 35 new tests are in `tests/test_engine_v2_samples.py`: the sample set and genres, schema-clean samples, shot-list round trip, synthvoice determinism / pauses / voices / >= 3 shapes, hold-up, grades, lipsync families, framing constants, and the checker's library-location info. Three samples are rendered and must pass every automated line; `REEL_TEST_V2_SAMPLES=all` renders all seven. |

Proofs are in `videos/v2_proofs/G14/`: for each sample `<id>.mp4`, `<id>.strip.png` (4 fps), `<id>.shots.png`,
`keys_<id>/`, `<id>.direction_report.txt|json`, and `samples.json`. The key frames and shot sheets were checked
by eye. That review led to these changes:

- the kids report card was moved off the mouth, and the walk-in no longer overlaps Dadi;
- the facts timeline labels no longer touch;
- the motivation stand no longer leaves the safe box.

### Timings

Wall time for 6 workers on this Mac, with checker times of 1.6-2.9 s per sample:

| Sample | Render | Per second of video |
|---|---|---|
| Classroom hook | 4.3 s | 0.45 s |
| Comedy test scene | 7.4 s | 0.45 s |
| Kids | 10.4 s | 0.66 s |
| Facts | 15.6 s | 0.71 s |
| Motivation | 15.4 s | 1.0 s |
| Romance | 17.0 s | 0.99 s |
| Horror | 17.7 s | 1.12 s (the dark grade, fx and the punch-in) |

All seven samples with strips and keys: about 2 minutes. `tests/test_engine_v2_samples.py`: about 33 s.

### Known issues

- The Chudail reads cute rather than scary. That is the G1 character design, which was not changed here.
- The kids report card shows a red cross mark (the drawn item), not the score.
- `hold-up` exists only in medium shots. A held item in a close-up is not raised, so the samples keep held items
  out of close-ups. A tall item in a medium with a big-headed kid (Chintu) cannot be kept in the safe box, so
  that hook is a close-up without the card.
- The zoom-lens fallback for set lines changes the background scale relative to a dolly. It is used only when the
  dolly has no room.
- `render.py` muxes with `-shortest`. When the mix is a few ms shorter than the frame plan, the last video frame
  is dropped (facts and romance: 1 frame). This predates G14. It is not changed because format 1 shares the mux.
- The classroom hook sets `sound: {ambience_lu: 22}`, because the classroom chatter bed was 0.4 LU over the floor
  range in the tail gap.
- `RENDERER_VERSION` was not bumped (format 1 is identical).

## G15: Chanakya (detail tier, scroll, visemes, twin reels)

Built from the reference `lab/chanakya_ref/Chankya.png` and `characters/design/chanakya.md`. No actor's likeness;
all art is original.

### What was built

| Part | Where | Notes |
|---|---|---|
| Detail tier `v2.detail: high` | `engine/hd.py` (new), `rig.build/_dims/draw*` dispatch | Realistic proportions: 7.25 heads, against 3-4.5 for the cartoon cast. A 3D-projected head: a superellipse cross-section with a nose prism and a jaw underside, so the profile and 3/4 views hold. Detailed eyes, brows, nose, ears and lips. Flat fills and cel shapes only (no gradients); riggable through the same IK and joints. Validated in `characters.validate_v2`. |
| Reusable costume parts | `rig.HAIR_STYLES` + `shikha`, `TOPS` + `angavastram`, `BOTTOMS` + `dhoti`, `SHOES` + `toe-ring`; accessories `tripundra`, `hoops`, `rudraksha`, `armbands`, `bracelets`, `janeu` | The angavastram runs from the left shoulder to the right hip, with its free end hanging. The dhoti has pleats and a border, the sandals have toe rings. |
| Character | `characters/chanakya.yaml`, roster `chanakya: {role: Teacher, tags: [chanakya_motivation]}` | Shaved head with a long shikha, tripundra, a red flame urdhva mark, gold hoops, rudraksha mala, arm bands, bracelets. Default stance: `hand-on-hip`. |
| Expressions | `rig.EXPR` + `calm`, `gentle`, `smile`, `knowing`, `stern`, `meditative` (`eyes: closed`); `hd.HD_EXPR` | Every legacy mood still maps (`HD_ALIAS`). |
| Mouth | `hd.VISEMES`: 10 visemes (`rest`, `mbp`, `aa`, `ee`, `eh`, `oh`, `oo`, `fv`, `th`, `s`) | Lips, upper and lower teeth, tongue, lip press and a lower lip under the teeth for f/v. |
| Lip-sync track | `lipsync.fine_track` / `fine_at` (a fine viseme per frame); `lipsync.jaw_track` / `jaw_at` (jaw opening from the RMS envelope) | Both are carried on `lipsync.Voice` (`fine`, `jaw`) through `render.frame_plan` -> `shots` -> `stage2` -> `rig.make_pose`. The cartoon mouths ignore them. |
| Gestures | `hand-on-hip`, `abhaya`, `gyan`, `dhyana`, `explain`, `scroll-read` | Mudra hands are drawn in `hd.draw_hand`. `_hang_elbows` keeps elbows low, so mudras and the scroll have no flared "wings". |
| Poses | cast `pose: padmasana` (`hd.lotus_pose`, lotus legs); `seated: true, chair: stone` (`contact.CHAIRS` + `stone`, a flat rock) | |
| Scroll | `engine/scroll.py` (new); cast `scroll: {text, at, dur, reveal: line, every, close, hold: chest/waist}`; closed `held: scroll` | Text is shaped with HarfBuzz, and the glyph outlines are drawn as cairo paths (ITF Devanagari Demi / Palatino Bold). `text:` is a line, a list, or `{hindi, english}` per language (`scroll.resolve_episode` runs in `render.prepare`). The unroll is animated, the lines reveal one by one, and the paper unrolls between the hands. The arms sit behind the paper, palms behind the rollers and fingers in front. Each arm is foreshortened (`arm_fs`, reported to telemetry and `rig_gate`) so it reaches its roller. Prop text goes to `textlog` (`src: prop`), so the 56 px and safe-box rules apply. Telemetry `rig.scroll = {u, lines, text_px, grip_px}`. |
| Framing for a realistic figure | `rig.face_band_k` / `framing.face_band` / `direction_check.size_metrics` (telemetry `rig.band_k`) | The full, medium and two-shot face bands scale with the head share (the face box as a share of the figure; reference 0.22). The cartoon cast stay at 1.0, so nothing changes for them. Chanakya gets 0.627. Close-up bands do not scale. |
| Page inserts | `framing`: an insert item at least 0.7 as wide as it is tall fills 96 % of the safe width (`TARGET["insert-page"]`) | Phones and cards are unchanged. |
| Locations | `locations/ashram.yaml`, `jungle_clearing.yaml`, `river_ghat.yaml` | Ashram: hut, tulsi, yajna kund, banyan, chatai, dawn. Jungle clearing: banyan and mango, a flat stone. Ghat: steps, river, far shrine, diyas, peepal, dawn. All three pass `tools/location_gate.py`. |
| Sheets | `engine/sheets.py`: `render_expression_sheet`, `render_mouth_sheet`, `render_reference_panel`; `python -m engine.sheets chanakya` also writes `characters/sheets/chanakya_{expressions,mouths}.png` | The model sheet golden is `tests/golden/sheets/chanakya.png`. |
| Twin samples | `samples/v2/chanakya_twin_hi.yaml` / `_en.yaml` (motivational, 7 shots, 28.1 s each) | Both have the same shots, sizes, cameras and `min_seconds`, which cover the longer line of the two. The Hindi reel reads Chanakya Niti 6.7 (कालः पचति भूतानि ...) in Devanagari, the English reel reads a translation. Shot order: hook close-up, the unroll (full, title "चाणक्य नीति" / "Chanakya Niti"), an insert of the page, the stone (full), padmasana (full, high), the climax (medium, low, `point-up`), and a reaction close-up. |
| Docs | `directions/chanakya_motivation.md` (TODOs resolved), `EPISODE_FORMAT.md` (regenerated), `pack_kit/` (regenerated), `samples/v2_showcase.yaml` (+ `10_chanakya`) | |

### Gates

| Gate | Result |
|---|---|
| Model, expression and mouth sheets next to the reference; flat-only matte | `videos/v2_proofs/G15/reference_vs_engine.png`, `chanakya.png`, `chanakya_expressions.png`, `chanakya_mouths.png`. No `Gradient` in `hd.py` or `scroll.py`. A non-antialiased figure render has 49 colours, 28 of them over 0.1 % (gate: 64 / 40). |
| Lip sync: mouth open area against the audio envelope, r >= 0.5 | Test line: **r = 0.60** (the mouth leads by `LEAD_FRAMES` = 1, as drawn). Twin lines: Hindi 0.51-0.60, English 0.60-0.77. The old four-shape openness alone gave 0.23: it saturates on loud speech. |
| Devanagari against a CoreText reference | IoU **0.866-0.940** for the 5 lines (fixtures in `tests/fixtures/devanagari/`, made with a Swift `CTLineDraw` tool). An unshaped control scores 0.14-0.26. No .notdef glyphs and no dotted circles; the conjunct प्त is fewer than 3 glyphs. Proof: `devanagari_vs_coretext.png`. |
| Hand contact while the scroll unrolls, <= 2 px | Telemetry `grip_px` max is **0.0** in both twins (327 scroll frames each). Hand centres are solved onto the roller grips. The unit test sweeps u = 0..1 at front and 3/4. |
| Scroll text >= 56 px | Hindi 61.3-116.7 px, English 66.7-73.5 px. These are both the telemetry `text_px` and the direction check's `text_size`. |
| Twins render and pass direction_check | Both twins **PASS** every automated checklist line. |
| Earlier gates | `tools/golden.py check`: legacy SSIM 1.0 (pass). Location gate passes for all locations. Sheets goldens pass. |

### Tests

New file `tests/test_engine_v2_chanakya.py` with 27 tests:

- yaml and roster;
- 7-7.8 heads;
- band scaling;
- expressions;
- the sheets;
- flat matte;
- 10 visemes;
- lip-sync r;
- Voice pickling;
- Devanagari IoU and invariants;
- per-language text;
- grip sweep;
- unroll timing;
- schema;
- padmasana and stone;
- the three locations;
- twin parity;
- the twins rendered and checked (text px and grip in telemetry).

Updated tests:

- `test_engine_v2_sheets.py` and `test_engine_v2_samples.py`: `chanakya` is permanent.
- `test_engine_v2_rig.py`: bone lengths allow `arm_fs`.
- `test_pack_v3.py`: the stand-in tests remove the shipped `chanakya.yaml`. Since G15 the location, pose and scroll upgrades are ready, and the character upgrade waits.

Full suite: **1284 passed, 2 skipped, 1 failed** in 6 min 53 s (G14 baseline: 1250 passed). The one failure is `test_pack_kit.py::test_generated_kit_files_are_up_to_date`, which passes once `characters/chanakya.yaml` is committed (see Known issues).

### Timings

- Single-frame preview (warm, 1080x1920): **0.06-0.25 s** per shot.
- Twin render with 6 workers: 23-24 s for 28.1 s of video (**0.82-0.85 s per second**). Check 2.9-3.9 s.
- Both twins with strips and keys: about 61 s.

### Known issues

- The look is a flat-cel simplification of the reference. The dhoti reads wider (balloon-like) than the
  reference's draped dhoti, and the free end of the angavastram is a flat panel.
- The upper arms sit behind the open scroll. The arm-band beads show at the shoulders, but the arms themselves are
  hidden. Grip contact is exact by construction (the IK target is the grip).
- In the reading insert the top of the face (eyes) is cut by the frame edge (`hold: waist` keeps it under 10 % H,
  as the insert rule asks).
- Lip-sync r on the Hindi synthetic lines is 0.51-0.54 on some lines: just over the gate. Real recorded voices
  should do better, because the synthetic voice has flat syllable envelopes.
- `tests/test_pack_kit.py::test_generated_kit_files_are_up_to_date` builds the kit from git-tracked characters
  only, so it fails until `characters/chanakya.yaml` is committed. The kit was regenerated, and a simulation with
  the file tracked gives no stale files.
- The disciple (young Chandragupta) is not built.

## G15 retry: the verifier's findings fixed

The first G15 gate failed review. Every finding was fixed at its cause, and the checker now catches the three
defects it missed. The old proofs are kept in `videos/v2_proofs/G15_old/`, and the new ones are in
`videos/v2_proofs/G15/`. Nothing is committed.

### Findings and fixes

| # | Finding | Cause | Fix |
|---|---|---|---|
| 1 | The insert's face was cut at the eyes (shot 03) | The insert-page rule centred the page and let the reader's face hang into the frame top | `framing`: in a page insert, the frame target moves the page down until the focus face's chin is `INSERT_FACE_CLEAR` (2 % H) above the frame top. It stops where the page would leave the safe box. Shot 03 now shows the page, the hands and the rollers, and no face (`face_visible_h` 0.0, object 0.753). New check `insert_faces`: in an insert, a face whose eyes are on screen must lie wholly in the safe box. |
| 2 | The scroll popped closed and open again at the 02->03 cut | Shot 03 restarted the unroll with `at: 0, dur: 0.05s` | New scroll key `open: true`: the scroll starts unrolled and the line reveal starts at `at`. `scroll.resolve_episode` sets it by itself when the previous shot ended with the same character's scroll open. Both twins use `open: true` in shot 03. New check `prop_continuity`: the scroll `u` in the last frame of a shot against the first frame of the next shot. Telemetry u is 1.0 -> 1.0 across the cut. |
| 3 | The point-up arm left the frame (shot 06): elbow outside the frame, hand outside the safe box, the other arm cut at the left edge | The point-up target sat high and wide of the shoulder at full arm length. The medium framing kept only the hands, not the elbows, in the frame, and the raised hand only in the frame, not the safe box | `rig`: the HD point-up is a compact raised forearm beside the head. The upper arm is foreshortened (`arm_fs_u` = `HD_POINT_UP_FS` 0.5, reported to telemetry and checked by `rig_gate`), the elbow is in front of the chest and the finger is at brow height. `framing.measure` gives detail-tier figures `arm_boxes` (the elbows) as soft boxes, and `key_raised` (the raised hand of a `KEY_GESTURES` gesture: point-up, abhaya, explain) as a held-style box that the medium keeps in the safe box. `framing.shifted` moves both with the figure. New check `arms_in_frame`, detail-tier focus figures in full and medium shots: an elbow past a side edge while the shoulder or hand is on screen, or a KEY_GESTURES raised hand outside the safe box. |
| 4 | The explain hand floated (elbow buried in the torso), and the angavastram end went through the stone seat (shot 04) | The explain target was set from the far shoulder of a turned body, and the IK pushed the elbow into the chest. The free end was a rigid standing panel, also drawn when seated | The explain gesture uses the near arm when the body is turned. The HD elbow hangs under the shoulder and the forearm rises from it (`elbow_at`). `draw_end_front` has a seated form: a short drop over the near thigh, hidden on the far hip. |
| 5 | Not realistic enough: balloon dhoti, a puffy shoulder disc, tube arms with mitten hands, a stiff log shikha | Cartoon-tier shapes inside the detail tier | `hd.draw_leg`: a slim, ankle-length dhoti leg with diagonal drape folds and a border. `draw_dhoti_front`: a pleated front panel, a stepped hem and a border; seated, it lies on the lap. `drape_cap`: a flat cloth over the shoulder that follows the arm, with a bordered hem. Arms are one contour (`arm_outline`): the deltoid grows out of the trapezius and never rises above the shoulder slope (`SHOULDER_SLOPE`), the elbow is creased on the concave side and rounded on the convex side, with muscle lines and no ball joint. Hands (`draw_hand_hd`) have jointed fingers with nails for 14 hand kinds. The shikha is a long wavy lock: a 3D centre line with a main lock and three tapering sub-locks. The shoulder joint is lowered (`HD_SHOULDER_DROP`), so the arms hang from the shoulder slope. |
| 6 | The 3/4 head was cut by a straight vertical line | `Head.bounds` used an ellipse silhouette for a superellipse cross-section (SUPER = 3), so the flat-fronted far cheek, eye and brow stood outside it | `Head.bounds` uses the support function, the dual norm (abs(w ca)^q + abs(d sa)^q)^(1/q) with q = p/(p-1). The face tables `_W` and `_ZF` were retuned (temple hollow, cheekbone, cheek hollow). The trapezius fill follows the ink curves exactly, which removes a stray skin blob. |
| 7 | Hindi lip-sync was marginal (r 0.54) | A viseme's openness was its table value times the jaw, so the narrow Hindi vowels barely opened on loud syllables | `hd.mouth_params`: an open viseme opens to a floor of `VIS_OPEN_FLOOR` (0.55) of `aa`, scaled by the jaw (`JAW_BASE` 0.06), and its width change is damped (`VIS_W_K` 0.6). `rest` stays closed. |
| 8 | calm, gentle and knowing looked alike | Close parameter sets | `HD_EXPR`: calm has wide eyes, a level brow and no smile. Gentle has soft eyes (open 0.72), raised inner brows, a smile of 0.62 and lifted lower lids. Knowing has narrowed eyes (0.6), a lowered brow, a strong asymmetry (0.95) and a one-sided smirk. |
| 9 | Commit hygiene | | Not committed (as asked). See Known issues for what a commit must and must not include. |

### Gates (after the fixes)

| Gate | Result |
|---|---|
| Twins pass direction_check | Both twins **PASS** every automated checklist line (37 pass, 6 info, 1 manual). New lines: `insert_faces` pass, `arms_in_frame` pass, `prop_continuity` pass (1 prop across a cut, 0 jumps). Shot sizes 7/7, angles 7/7. |
| What the new checks catch | On the old G15 telemetry: `insert_faces` fails on shot 03; `arms_in_frame` fails on shot 06 (the arm cut at the edge, and the point-up hand outside the safe box); `prop_continuity` fails on the 02->03 cut (u 1.0 -> 0.0). On the G14 samples they pass or report info. |
| Lip-sync, in the engine (mouth open area against the voice envelope, mouth leads 1 frame) | Hindi **0.849-0.919** for the 6 lines (was 0.51-0.60). English **0.907-0.938**. |
| Lip-sync, measured on the rendered mp4 (pixels) | Hindi 0.81-0.91 per shot and English 0.87-0.95, except shot 04: 0.55 / 0.52. Shot 04 is a full shot with a 3/4 head (face 14 % H, mouth about 25 px wide), so the pixel measure is coarse there; the engine's own measure for the line is 0.894 / 0.931. |
| Scroll | `grip_px` max **0.0** over 327 scroll frames in each twin. Text 61.3-116.7 px (Hindi) and 66.7-73.5 px (English); minimum 56. Scroll u: shot 02 0 -> 1, shot 03 1 -> 1. |
| Legacy | `tools/golden.py check`: SSIM min **1.0** (pass). |
| Sheets | `characters/sheets/chanakya{,_expressions,_mouths}.png` regenerated; the golden `tests/golden/sheets/chanakya.png` re-blessed after the intended look change. Proofs: `reference_vs_engine.png`, `chanakya*.png`; `devanagari_vs_coretext.png` copied (the text shaping did not change). |
| Docs | `EPISODE_FORMAT.md` (scroll `open`) and `pack_kit/` (the new checklist ids) regenerated. |

### Timings

- Single-frame preview (warm, 1080x1920): **0.07-0.16 s** per shot.
- Twin render with 6 workers: 28.5 s (English) and 29.4 s (Hindi) for 28.1 s of video: **1.01-1.05 s per second**
  (was 0.82-0.85; the jointed hands, arm contours and shikha cost about 20 %). Check 3.4-4.4 s.

### Tests

`tests/test_engine_v2_chanakya.py` adds 6 tests:

- an insert face cut at the eyes fails `insert_faces`, and a chin-only face passes;
- an elbow past the edge or a raised hand outside the safe box fails `arms_in_frame`, and a cartoon figure is not checked;
- a scroll pop across a cut fails `prop_continuity`, and `resolve_episode` carries an open scroll (unrolled from frame 1);
- the solver and the checker share `KEY_GESTURES`;
- the 3/4 head outline is the cross-section's support at the eye and brow rows (no straight cut);
- calm, gentle and knowing are at least 0.8 apart in their expression parameters.

`tests/test_engine_v2_rig.py`: the upper-arm length check includes `arm_fs_u`.

Full suite: **1284 passed, 2 skipped** in 8 min 30 s, with `test_pack_kit::test_generated_kit_files_are_up_to_date`
deselected. That run started before the 6 new tests were added. Run on their own afterwards, `test_engine_v2_chanakya.py`
gives 33 passed. The deselected test fails only because `characters/chanakya.yaml` is untracked (see Known issues);
`tools/export_catalog.py` regenerated the kit from the working tree.

### Known issues

- `arms_in_frame` checks only detail-tier figures (`band_k` < 1), which the framing solver guarantees. Run on the
  G14 cartoon samples it would flag comedy_test_scene `04_bunty` (phone, an elbow past the edge, 51 frames) and
  facts_short `s06_narrator` (a point-up hand above the safe box, 36 frames). The cartoon cast keep the G14 rule.
- The keys for shot 06 land on a blink at f763 in both twins: the telemetry shows open eyes either side.
- Commit hygiene for whoever commits G15: do not `git add -A`. Leave out `.claude/worktrees/`,
  `docs/VOICE_BAKEOFF.md` and the `characters/{bunty,pappu,principal,sir}.yaml` diffs, which are not G15 work.
  Track `characters/chanakya.yaml` and `characters/design/`: `tests/test_pack_kit.py::test_generated_kit_files_are_up_to_date`
  builds the kit from git-tracked characters only, so it fails until they are tracked.

## G15 retry 2 (Chanakya): elbow pops, the page insert, arm drawing

### Findings and fixes

| # | Finding | Root cause | Fix |
|---|---|---|---|
| 1 | BLOCKER: elbows jumped 133-232 px between frames during `scroll-read` (shot 02 f147; shot 03 f218-386), with the hands still on the rollers | Two-bone IK picks one of two discrete elbow solutions. The scroll-read hang hint lay on the shoulder->roller line, so the rule's tie was crossed by the idle wiggle and the unroll. Any discrete side rule has a tie somewhere (the same flips appeared in other samples: open arms in a turn, a contact reach, a knee at facing 0.2) | `rig.arm_ik` now places the elbow by a continuous **swivel** c in [-1, 1] between the two planar solutions (partial c: the elbow turns through the camera axis, the arm is drawn foreshortened). Each gesture gets a **reference bend** (`_bend_sides`): its swivel on the still body (no sway, bob, breathing, weight, lean) at gesture time 0, with an extra "elbow down" weight (`REF_DOWN` 0.3), averaged over a facing window (`BEND_TURN` 0.3, tent weights) so a turn swivels the elbow over several frames. scroll-read sets its bend outward explicitly. Contact hands blend from the gesture bend to the contact bend by hand travel (`to_c`). Free moves (`contact._arc`) are forward-kinematic arcs with the exact elbow passed as a 6th `hand_to` item; when the two ends bend to opposite sides the forearm swivels (its along/across components blend) instead of sweeping out straight. Acting blends use the drawn bone lengths. Knees use `rig.leg_ik` (continuous swivel; out->forward over facing 0.05-0.55). A profile hand held low in front of the shoulder now hangs its elbow down and back (side fade from ct 0.95, back pull up to 0.5). |
| 1b | Check | none existed | New check **`limb_pops`** (`rig_gate.limb_pops`, `direction_check.check_limb_pops`, Contact group, `limb_pop_px` 40): a middle joint (elbow, knee) whose step relative to its root exceeds its end's step by more than 40 px and is more than `POP_RATIO` 3x it in one frame of a shot is a pop (joints off the frame in both frames are skipped; a striding knee leads its ankle by up to ~2.6x). `limbs_attached` accepts the reported foreshortening (`arm_fs`, `arm_fs_u`, new `leg_fs`) and fails any bone drawn LONGER than its length. `rig_record` always reports the drawn factors. |
| 2 | The shot 03 insert showed the figure from the neck to the sandals; the scroll filled ~30 % of the width | The face-band cap limited the zoom, and `page_text` was missing from `anchors_for` / `_merge` | Page insert: the page with its rollers fills `INSERT_PAGE_FRAME_W` 98 % of the width; only the writing (`scroll.writing_box`, `page_text`) must stay in the safe box; the face-band cap is skipped once the reader's face is cleared off the top. `HOLD_WAIST` 3.2 -> 2.4 (the scroll is held at the chest). Telemetry gives the scroll a `key_box` (its writing) for `key_action_safe`. |
| 3 | HD arm artifacts: a stray stroke at the raised hip arm's elbow, a notch/break in the hanging arm's inner contour, a boxy coat-hanger shoulder | The concave cut kept a cut point on shallow bends; the outline was one Catmull-Rom spline through a corner; the shoulder clamp used a fixed slope | `hd.join`: no cut point below `CREASE_BEND`; a convex arc whose radius goes from the upper arm's to the forearm's width; `_spline_corners` keeps the crease a corner in fill and stroke; the crease line is clipped inside the arm; the shoulder line continues the trapezius slope plus `SHOULDER_ROUND` curvature, faded in from 1.2 to 2.0 upper-arm widths (a raised arm is not dented); the armpit end is not inked. |
| 4 | `test_pack_kit::test_generated_kit_files_are_up_to_date` failed | `characters/chanakya.yaml` untracked | Staged (not committed). `characters/design/` is left unstaged: `test_kit_invariants` requires `characters/design/chanakya.md` to stay untracked. |

### Gates

| Gate | Result |
|---|---|
| Elbow / knee pops | Rendered twins: `limb_pops` **0 pops**, largest excess **0.2 px** (hi and en; was 133-232 px). Dry telemetry of all 11 v2 samples: 0 pops (worst 0-38 px). |
| Twins direction_check | Both **PASS**: 38 pass, 6 info, 1 manual (`limb_pops` new). `limbs_attached` max 0.17 px. |
| Insert (shot 03, u = 1) | Page box width **986-1045 px** of 1080 (91-97 %); writing box [163, 403, 909, 1118] inside the safe box (65-950 x 269-1248); face bottom <= -83 px (off the top); knees ~1548 px, ankles >= 2137 px (feet dropped). The frame runs from the chest to below the knees: with the whole page across 9:16 the bottom cannot reach the waist. |
| Scroll grip | max **0.0 px** over 327 scroll frames per twin. Text 76.6-116.7 px (hi), 73.5-88.3 px (en). |
| Lip-sync (pixels, mouth leads 1 frame) | hi 0.848 / 0.887 / 0.542 / 0.907 / 0.804; en 0.950 / 0.918 / 0.514 / 0.894 / 0.865 (shot 04 is the full shot with a 3/4 head). All >= 0.5. |
| Devanagari | unchanged (`devanagari_vs_coretext.png` copied; tests pass). |
| Legacy | `tools/golden.py check`: SSIM min **1.0**. |
| Sheets | Chanakya sheets regenerated (golden still passes). `pappu` / `principal` goldens re-blessed: the only engine change is the 3/4 view's far arm, which now hangs behind the torso instead of bowing out (the reference-bend rule); their goldens were already at 0.996 from older face drift. |

### Timings

- Single-frame preview (warm, 1080x1920): 0.07-0.16 s per shot.
- Twin render (6 workers): 23.7 s (en) and 25.0 s (hi) for 28.1 s of video: **0.84-0.89 s per second**. Check 2.8-3.9 s.

### Tests

New in `tests/test_engine_v2_chanakya.py`: `limb_pops` flags a synthetic elbow flip and passes the same swing over six
frames, an arm swinging round the shoulder and a striding knee; scroll-read elbows never jump over an unroll with the
idle wiggle or a facing sweep; every gesture turned on the spot at 0.05 facing a frame (full shot) and scroll-read also
in a medium and at 0.1 a frame never pops; the twins' page insert fills the width, keeps the writing safe, the face off
the top and the feet below the frame. `test_engine_v2_rig.py`: bone lengths compared with the recorded drawn factors
(a swivel only shortens).

Full suite: 1292 passed, 2 skipped (8 min 23 s, kit test deselected); the 2 sheet goldens then re-blessed
(`test_engine_v2_sheets.py` 48 passed) and `test_pack_kit.py` 3 passed with `characters/chanakya.yaml` staged.

### Known issues

- Turning on the spot while holding `snatch`, `explain`, `chin`, `hand-on-neck` or `cower` can still swing an elbow
  faster than 40 px a frame (these gestures re-aim or change hands at a facing). The samples and twins pass.
- Fast on-the-spot turns in a medium (figure ~2x the frame) with `hand-on-hip` / `abhaya` held swing the elbow up to
  ~60-100 px a frame (a swivel, not a flip); none of the samples do this.
- Arms near a tie of the reference rule are drawn partly foreshortened (about 20-28 of 198 gesture x facing cases per
  character, e.g. open arms at front c 0.8).
