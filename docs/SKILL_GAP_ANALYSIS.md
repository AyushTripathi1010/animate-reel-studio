# Gap analysis: video-direction skill vs the Reel Studio engine

I read everything in scope: all 12 files in `engine/` (4,136 lines), `EPISODE_FORMAT.md`, all 7 presets, all 12 characters, `episodes/part1.yaml`, both samples, the skill and the brief. I wrote no files and edited nothing; this report is the only output. I did not render any video. The baseline numbers below come from the engine's own cast resolver (`render.prepare` and `shots.resolve_cast`), run on CPU without rendering.

**Scope.** The skill applies to every reel in every genre, so each proposal below is generic. Genre values (palette, pacing, how many punch-ins are allowed, length range) live in data, in `presets/<genre>.yaml` under a new `direction:` block. Locations, actions and checks are verbs and objects that work in any genre. The comedy test scene is one test case, not the target.

## Baseline measured on the current content
- **Face safe zone** (face top ≥ 12% of height, face bottom ≤ 75%, face right edge ≤ 88% of width; the skill gives no number for the right edge, so 88% is my proposal):
  - `part1`: 7 faces out of the zone, in 6 of 12 shots.
  - `horror_sample`: 2 faces.
  - `motivational_sample`: 2 faces.
  - The default two-shot right position itself breaks the rule: `shots.py:32` puts the face's right edge at 93% of the width.
  - Examples: `03_pappu` Bunty right edge at 0.93 W; `04_pappu` Pappu face top at 0.09 H; `05_chudail` face bottom at 1.03 H.
- **Global zoom punch on every shot**: 12/12 shots in part1, 7/7 in horror, 7/7 in motivational (`shots.py:426-429`, `presets/*.yaml: zoom_punch`). This breaks "do not zoom on every cut".
- **Output format**: 720x1280 at 24 fps, fixed (`engine/__init__.py:11`). The skill needs 1080x1920 at 24 or 30 fps.
- **Characters are busts**: the torso ends at y=640 and there are no hips, legs or feet (`figures.py:428-431`). Walking, full shots, sitting and hugging cannot be drawn.
- **Movement slides**: `move` and `enter`/`exit` slide a rigid bust (`shots.py:120-141`). The motivational sample's run shot (s03_run) slides.

Effort: **S** = up to 1 day, **M** = 2-4 days, **L** = 1-2 weeks.

"Telemetry" below means a per-frame JSON file the renderer writes next to the MP4. It records each character's face box, pupils, look target, head and body turn, hand and foot positions (with a flag for a planted foot), who holds each object, camera zoom/offset/roll, which layers are present, the background animations ("life") and the audio events.

"Matte pass" means an optional quarter-resolution render where each character and object is a flat unique colour. It gives masks for pixel checks.

---

## 1. Rule-by-rule table (skill sections 1-17)

### §1 Workflow and format
| # | Rule | Status | Evidence | Change needed | Eff | Automatic test |
|---|---|---|---|---|---|---|
| 1.1 | One-line core: who wants what, what goes wrong, twist | missing | only `description`, `notes` (schema.py:27-29) | episode `logline: {want, problem, twist}` | S | validator warns if empty |
| 1.2 | Hook and ending designed first | partial | `cliffhanger`, `next` keys exist but nothing reads them (schema.py:29) | shot `beat:`; first = hook, last = climax/cliffhanger | S | schema check |
| 1.3 | Beats: hook, setup, trouble, escalation, turn, climax, cliffhanger | missing | none | `beat:` enum on shots | S | order check (hook first, cliffhanger last, turn before climax) |
| 1.4 | Shot list, one action or emotion per shot | partial | shots have no action or acting fields | v2 `action:` and `acting:` | S | at most 1 primary action; at most 2 mood changes per character per shot |
| 1.5 | Sound plan, then animate, then checklist | partial | sfx per shot only | export a sound-plan timeline; run the checklist validator | S | report exists after render |
| 1.6 | 9:16 at 1080x1920 | partial | 720x1280 (`__init__.py:11`, render.py:263, EPISODE_FORMAT.md:5,108) | keep 720x1280 as design space; scale the cairo context ×1.5; numpy post-processing uses output size | S-M | ffprobe 1080x1920; legacy frames downscaled have SSIM ≥ 0.98 against the current output |
| 1.7 | 24 or 30 fps | partial | `FPS=24` fixed; literal 24 at shots.py:213, render.py:74,231,263,276 | episode `fps: 24|30` passed through | S | ffprobe frame rate; frame count = round(duration × fps) |
| 1.8 | 2D flat only | partial | radial-gradient head (figures.py:235-241); ghost gradient (627-631); background gradients (backgrounds.py:60-70); soft-light tint and vignette (shots.py:245-268) | `style: flat` render mode (solid fill plus flat shadow shape; banded backgrounds); `legacy` mode kept for part1 | M | matte pass: at most 4 unique colours inside the head mask; no smooth ramps in background rows |
| 1.9 | Faces and key action 12-75% of height, away from the right edge | missing | no check; two-shot slot shots.py:32; violations measured above | framing solver keeps faces inside the safe rectangle; validator | S | telemetry face box out of zone for more than 3 frames (except while `enter` is running) |
| 1.10 | No captions unless asked | has | schema.py:312, render.py:245 | none | – | caption draw count in telemetry = 0 |

### §2 Hook (0-3 s)
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 2.1 | Start mid-trouble; no title card, logo, greeting or slow establishing shot | partial | nothing adds title cards, but nothing prevents a slow opener | shot 1 not `wide`/establishing (unless `hook: result-first`); length ≤ 1.8 s | S | telemetry or schema |
| 2.2 | Movement on frame 1 | partial (by accident) | only because of the global zoom punch (shots.py:426) | explicit motion on the focal element | S | frame 0 to frame 2 mean absolute difference ≥ 1.5/255 at 270x480 greyscale, and the focal element moves in telemetry |
| 2.3 | A face or a striking object | partial | close-up is the default | – | S | shot-1 face height ≥ 18% H, or insert/ECU object ≥ 15% of the frame |
| 2.4 | Unanswered question | manual | – | `hook.question` text | S | must exist; human confirms |
| 2.5 | Hook types: mid-disaster / forbidden / impossible / accusation / result-first / surprising fact / object mystery | partial | mid-disaster: close-up + scared works. impossible: duplicate cast works. forbidden: `door` prop (props.py:85-92) but no hand on handle. accusation: `point` is sideways (figures.py:36-37). result-first: no rewind. object mystery: no insert/ECU | point-at-camera hand (foreshortened); `rewind` transition; insert and ECU sizes | M | one sample per hook type renders and passes the checklist |
| 2.6 | The opening is paid off later | missing | – | `hook.payoff: <shot id>` | S | the id exists and comes later |

### §3 Rhythm and cutting
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 3.1 | Shot length by situation (0.6-1.8 / 1.5-2.5 / 1-2 / up to 4 s) | partial | length = max(min, lead-in + voice + tail) (render.py:77-84); preset minimum is 1.8-2.4 s (comedy 2.0, so 0.6-1.8 s punchline shots are impossible); horror maximum 3.4 s < 4 | shot `pace:` class; ranges in preset `direction.shot_seconds`; allow min_seconds below 1 | M | duration inside the range for its class |
| 3.2 | Cut on action, speaker change, key word, sound, reaction or reveal; never mid-word unless cutting to a listener | partial | one line = one shot (render.py:174-191), so never mid-word, but no cut-away to the listener during a line | separate lines from shots (`covers: {line, from, to}`); `cut: {on: ...}` hint; J/L cuts | M | at each cut: if the outgoing line is still voiced, the next shot must show a listener |
| 3.3 | Show the reaction | partial | only manual mood keyframes (shots.py:150-155) | automatic listener layer; `react:` | S-M | within 1 s of a `punchline` there is a shot where the listener's mood changes |
| 3.4 | Pause 0.4-1 s before the punchline | partial | `lead_in` (render.py:81,200) | `beat: punchline` | S | in [t−1.0, t−0.4]: low audio RMS and low frame difference |
| 3.5 | Neighbouring shots differ in size or angle | missing | no check | validator | S | size/angle fields differ, or face-height ratio ≥ 1.3; and SSIM(last frame of shot i, first frame of i+1) < 0.7 |
| 3.6 | Something visible changes at least every second | partial | idle breathing and blinks (figures.py:682,248), but `still` freezes them (shots.py:159-161); many backgrounds are static | `still` becomes `hold` (keeps breath and blinks) | S | sliding 1 s window: frame difference above threshold and at least one telemetry channel changes |

### §4 Shot grammar and angles
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 4.1 | Wide (place + all characters) | partial | `wide` shrinks busts and the body runs off the bottom (shots.py:38-40) | full-body rig plus framing from size | M | whole cast in frame; character height ≤ 45% H |
| 4.2 | Full (head to feet) | missing | no legs (figures.py:428-431) | full-body rig | L | ankles inside the frame; head top ≥ 5% H |
| 4.3 | Medium (waist up, hand gestures) | partial | busts at scale 1; no waist line | frame bottom cut between hips and chest | M | joint positions against the frame edge |
| 4.4 | Close-up | has | `close-up` | – | – | face height 22-40% H |
| 4.5 | Extreme close-up (eyes, mouth, thumb) | missing | scale only, no feature crop | framing target = a feature anchor | S-M | eye or mouth region ≥ 40% of the width |
| 4.6 | Insert (phone, key, note, clock) | missing | props draw at a fixed scale; no key, note or clock props | `size: insert` with a focal prop; new props | M | prop ≥ 30% of the frame; faces < 10% |
| 4.7 | Two-shot | has | `two-shot`, `face-off` | fix the right slot (safe zone) | S | safe zone |
| 4.8 | Over the shoulder | missing | no back-of-head or shoulder drawing | back view of head and torso; foreground shoulder layer | M | foreground character clipped by the frame edge, 20-40% width |
| 4.9 | POV (peephole, phone, doorway) | partial | `phone-screen`, `doorway` (shots.py:41) | generic POV masks | S-M | mask present |
| 4.10 | Split screen (phone calls) | missing | – | two viewports, each with its own camera | M | 2 viewports in telemetry; faces turned inward |
| 4.11 | Angles: low (power), high (weak), tilted (wrong), top (plan) | partial | per-character head tilt only (shots.py:163, figures.py:696); no camera roll, horizon or perspective | `angle:` sets horizon y, camera roll (dutch 8-15°), vertical figure scaling; top-view location variant | M | camera roll in telemetry; horizon y (low < 35% H, high > 65% H) |

### §5 Camera
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 5.1 | Punch in 100→125% in 3-5 frames | wrong shape | `zoom-punch` starts zoomed and relaxes over 0.25 s (shots.py:205-206), which reads as a punch out; the global punch is on every shot (shots.py:426-429, comedy.yaml:38) | `punch-in {to, frames, at}` then hold; global punch off for v2 | S | target reached in 3-5 frames and held ≥ 6 frames |
| 5.2 | Slow push in over the whole shot, 5-12% | has | `push-in` 10%, `slow-zoom` 4% (shots.py:195-200) | slow-zoom default 6% | S | delta 5-12% spread over ≥ 90% of the shot |
| 5.3 | Snap zoom out, 4-6 frames | missing | `pull-out` spans the whole shot | new move | S | zoom curve timing |
| 5.4 | Pan 0.3-0.8 s connecting two things | partial | pans span the whole shot at z=1.12 (shots.py:201-204) | `pan {from, to, dur}` | S | duration within range |
| 5.5 | Whip pan, 4-6 frames with smear | missing | – | directional blur in numpy plus a render across the cut | M | horizontal blur energy in 4-6 frames around the cut; whoosh within ±2 frames |
| 5.6 | Track (follows movement) | missing | camera has no target | `track: <who>` | S (after walk) | tracked character's screen x varies ≤ 2% W while its world x changes |
| 5.7 | Shake 0.2-0.4 s | partial | shake lasts the whole shot (shots.py:207-214) | `dur` | S | shake energy inside the window |
| 5.8 | Parallax: back slow, front fast | partial | `bg.shift` with per-element factors in street, forest, mountains, classroom (backgrounds.py:75-76,118-128,198-201,377-379); camera moves every layer equally (shots.py:215-218) | per-layer depth factor in the camera transform | M | displacement ratio BG < MG < FG |
| 5.9 | One main move per shot; no zoom on every cut | violated | 100% of shots get the punch (measured) | global punch off; validator | S | punch-ins ≤ preset share (default 30%); at most 1 main move per shot |

### §6 Transitions
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 6.1 | Hard cut is the default | partial | comedy, kids and motivational default to `whoosh-cut` (presets/comedy.yaml:37), so there is a whoosh on every cut | default `cut` for v2; whoosh only on whip pans | S | number of transition sfx ≤ number of whip pans |
| 6.2 | Match cut | missing | – | `match: {from: anchor, to: anchor}`; framing aligns the two anchors | M | anchor distance ≤ 2% W, size ratio 0.8-1.25 |
| 6.3 | Whip pan | missing | see 5.5 | – | M | see 5.5 |
| 6.4 | Object wipe | missing | – | foreground object crosses the lens; cut at full coverage | M | matte coverage ≥ 95% at the cut frame |
| 6.5 | Sound lead (next scene heard early) | missing | lines start at shot start + lead_in (render.py:200); sfx `at` negative only counts back inside the same shot (render.py:209) | `audio.lead: s` on the next shot | S-M | audio stem onset leads the picture cut by the set amount ±1 frame |
| 6.6 | Smash cut (quiet to loud) | partial | manual: cut + `music:false` + sfx | `smash` transition | S | loudness jump ≥ 12 LU within 2 frames |
| 6.7 | Fade to black | has | shots.py:300-303 | – | – | mean luma ≤ 3/255 at the midpoint |
| 6.8 | Avoid star wipes, spins, random effects | partial | `glitch`, `iris`, `flash` are offered (shots.py:17) | preset `allowed_transitions` | S | validator warns |

### §7 Staging
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 7.1 | BG, MG, FG in every location shot | partial | background, cast, back/front props (shots.py:437-459); no foreground layer; the classroom desk edge is drawn behind the cast (backgrounds.py:76) | layered location stack | M | foreground piece touches a frame edge and covers 3-25% of the frame |
| 7.2 | Background has lower contrast | missing | – | haze blend 15-30% toward the palette background | S | BG RMS contrast ≤ 0.7× MG (matte pass) |
| 7.3 | Foreground softly blurred | missing | – | foreground on its own surface, blurred, then composited | S-M | Laplacian variance of the FG region ≤ 0.3× MG |
| 7.4 | 2-4 story details that never compete with the face | partial | fixed background details | location `details:` slots; lower saturation for details | M | 2-4 details; contrast peak inside the face box |
| 7.5 | 1-2 small background actions | partial | animated in temple, corridor flicker, fog, sky, track, burst (backgrounds.py:223-237,276-282); static in classroom, home, office, street | `life:` actors per location | M | life actor moves and background-region flow > 0 every second |
| 7.6 | Location table | partial or missing | **classroom** (backgrounds.py:67-77): board, scribbles and windows present; teacher desk, clock, fan, blurred students, paper plane missing. **office** (152-162): desks and monitors present; glass cabin, cooler, colleague walking by, printer blink missing. **home** (136-149): sofa and photo frame present; TV, kitchen door, fan, mother peeking missing. **street** (115-133): buildings and road present; stall, kettle, posters, wires, scooters, steam missing. **building entrance, hospital, metro**: missing entirely | data-driven location library (`locations/*.yaml` built from drawable pieces) | L | each location manifest's "must show" items appear in telemetry |
| 7.7 | Entering a building, 5-shot pattern | missing | – | `pattern: enter-building` expands into 5 shots | S | expanded sizes = wide, full from behind, insert, reverse, POV |

### §8 Interaction
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 8.1 | Characters look at each other, not the camera | partial | automatic look is horizontal only, ±0.8 (shots.py:173-184); part1 uses `look: center` a lot | look-at resolves to the other face as (dx, dy) | S | angle between pupil vector and target face ≤ 15° |
| 8.2 | 180-degree rule | missing | no check across shots | validator; `cross: true` allows a crossing | S | for shots with both A and B, the sign of (xA − xB) stays the same |
| 8.3 | Heads turn before bodies | missing | figures are frontal; `flip` is instant (figures.py:680-681) | separate head and body facing (3/4 views); `turn` action with the head leading by 3-6 frames | M-L | head turn starts ≥ 2 frames before body turn |
| 8.4 | Listener reacts while the speaker talks | partial | listeners only blink and breathe | automatic listen layer (nods on stressed peaks, brows, blinks) | M | listener motion every 1 s; an expression change every 3 s or less |
| 8.5 | Pupils and head point at the other face; height difference sets the eyeline | partial | pupils ±20/16 (figures.py:269-276); `size` only shifts y (shots.py:143-146) | vertical eyeline from character height | S-M | sign of dy matches whether the target face is higher or lower |
| 8.6 | Handshake: offer, look at hand, same pixel, 2-3 bounces, release | missing | hands sit at fixed gesture positions (figures.py:31-74); no IK | arm IK plus contact constraint; `handshake` action | M | hand-to-hand distance ≤ 1 px during contact; 2-3 bounce peaks; B looks at the hand before contact |
| 8.7 | Walking: legs cycle, body bobs, background scrolls, no foot sliding, walkers out of step | missing | rigid slide (shots.py:120-141) | walk cycle where the body moves only by the planted foot's displacement (no sliding by construction) | L | planted-foot drift ≤ 0.5 px/frame; head bob 1-3% H at step frequency; walkers 10-40% out of phase; background scroll = body speed × depth |
| 8.8 | Handing an object (A's hand, both touch, B's hand) | missing | the `phone` prop floats freely (props.py:27-42); held items exist only for the phone/texting gestures (figures.py:44-52,661-666) | attach objects to grip points; ownership changes A → both → B | M | object-to-grip distance ≤ 2 px every frame; both hands touch for ≥ 3 frames |
| 8.9 | Phone call: split screen or cut back and forth, facing inward | partial | no split screen | split viewports; inward facing | M | A faces right, B faces left |
| 8.10 | Argument: lean in, tighter shots, faster cuts, then one sudden wide silence | partial | all manual | `scene: argument` pattern check; lean needs a spine | S | shots get tighter, lengths shrink, last shot wide with low RMS |
| 8.11 | Slapstick fight: wind-up, impact frame with shake, dust or stars, aftermath; no blood | partial | shake only | impact frame, dust and stars props | S-M | 1-2 frame impact frame plus shake plus hit sound within ±1 frame |
| 8.12 | Group reacts in a wave, 3-6 frames apart | partial | `time_offset` only shifts idle motion (shots.py:159) | `wave: {who, gap_frames}` | S | reaction onsets 3-6 frames apart |
| 8.13 | Hug (front arm drawn over the other body) | missing | draw order is per character only | draw order per limb across characters | M-L | front arm drawn above the other torso; contact |
| 8.14 | Sit and stand (lean forward first; chair reacts) | missing | no hips or legs; no chair | rig plus chair prop | M | hips move forward before rising; chair squash event |

### §9 Acting
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 9.1 | Eyes, brows, mouth and hands act together | partial | mood drives the face (figures.py:13-24); gesture is set separately | emotion preset → default gesture and pose | S | at least 2 channels change within 4 frames |
| 9.2 | Anticipate, act, overshoot, settle | partial | `back` ease exists (anim.py:37-40); gestures and moods switch instantly | blended pose changes: anticipation 3 frames, act 4-6, overshoot 2-3, settle 4-6 | M | trajectory shows a pre-move in the opposite direction, then an overshoot peak, then settling |
| 9.3 | Blink every 2-4 s | partial | fixed 2.7 s period (figures.py:248) | seeded random interval 2-4 s | S | blink intervals fall in [2, 4] s |
| 9.4 | No character is ever frozen | violated | `still` (shots.py:159-161), used in part1 06_pappu | `hold` keeps breathing and blinks; legacy `still` kept for part1 | S | per character, every 1 s window has a change |
| 9.5 | Emotion table (9 emotions) | partial | has: happy, angry, scared (sweat, tiny pupils), shocked, sad, smug. Partial: confused = `thinking` (figures.py:289,401). Missing: suspicious; embarrassed gaze-away and hand on neck; body poses (lean in, shrink back, slump, chin up, freeze then jolt) | new moods `confused`, `suspicious`, `embarrassed`; gestures `scratch-head`, `hand-on-neck`; body poses | M | render each emotion and assert its features |
| 9.6 | Mouth shapes from audio: closed, small, wide, round | partial | openness only, from RMS (render.py:229-234, figures.py:364-372) | visemes from RMS plus spectral band ratio (round vs wide), hold ≥ 2 frames; Rhubarb Lip Sync (MIT) as a later option | M | synthetic /a/ /i/ /u/ and silence give wide / wide / round / closed; real lines use ≥ 3 shapes and close in gaps ≥ 120 ms |
| 9.7 | Face, clothes, height and colours identical in every shot | partial | YAML plus stable seed (characters.py:67-69,187-305); height changes with per-shot `scale` (part1 shot 03: Bunty 0.95 vs Pappu 1.0) | scale comes from character height and shot size; per-shot `scale` becomes camera zoom | M | in-shot face-height ratios = height ratios ±5%; character colours ΔE < 3 across shots |

### §10 Colour and light
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 10.1 | Four or five colours per scene | missing | backgrounds have their own palettes (backgrounds.py:19-52) | derive the location palette from the preset palette | M | k-means on the frame without ink: ≤ 5 hue families with ≥ 3% area (plus skin) |
| 10.2 | Characters contrast with the background | missing | – | validator; automatic rim or outline boost | S-M | contrast ratio ≥ 1.8:1 or ΔE ≥ 25 between character and surrounding background (matte pass) |
| 10.3 | Colour changes when the mood changes | partial | per-shot tint and `bg.colors`; lighting is one global setting per preset (shots.py:258) | per-beat `grade:` | S | Lab distance across a `turn` beat boundary |
| 10.4 | Genre palettes (8 moods) | partial | 7 presets exist but their colours do not match the skill (comedy: accent ffcc33 and blue bursts, comedy.yaml:4-7); no `facts` or `mythology` preset; palette schema is only `accent` + `burst` (presets.py:18) | `palette: {background, main, accent}` from skill §10; add facts and mythology presets | S-M | dominant background colour within ΔE 10 of the preset value; accent ≤ 10% of the area |
| 10.5 | One clear light source | partial | body shadow is always on the right (figures.py:449-450); backgrounds light themselves | scene `light: {dir}` shared by characters and props | S-M | shadow side is the same for all characters |
| 10.6 | Flat shadows as darker shapes | partial | torso shadow only; no ground shadows | contact shadow under the feet | S | a shadow touches each character's feet |
| 10.7 | Rim light on dark backgrounds | missing | – | rim stroke on the light side when background luma < 0.25 | S | rim pixels present |

### §11 Sound
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 11.1 | Voice is loudest | partial | lines peak at 0.8 (audio.py:212), music 0.06-0.09, some sfx up to 1.0; no ducking; mix limiter and LUFS normalisation (audio.py:348,460-494) | render stems; duck music and ambience 6-10 dB under the voice; cap sfx | S-M | in voiced windows the voice stem is ≥ other stems + 6 LU; −14 LUFS ±1; true peak ≤ −1.5 dBTP |
| 11.2 | Ambience per location | missing | – | location `ambience:` generated in code | S-M | non-voice floor between −45 and −30 LUFS-S |
| 11.3 | A sound for every visible action | partial | sfx are manual | actions emit sound events (footsteps, slap, rustle, creak) | M | each action has a sound onset within ±1 frame |
| 11.4 | Whoosh on whip pans | partial | transition sfx map exists (render.py:201-205) but is tied to `whoosh-cut` | tie it to whip pans | S | onset within ±2 frames of the whip midpoint |
| 11.5 | Hit on punches | missing | – | automatic hit on punch-in | S | onset within ±1 frame |
| 11.6 | Music changes with the beat | partial | one bed plus per-shot mute (render.py:214-218; audio.py:266-324) | `music_cue` per beat | M | change in the music stem within ±0.2 s of the cue |
| 11.7 | Silence before the biggest moment | partial | manual `music:false` | `beat: climax` ducks everything 0.3-1 s before | S | pre-window RMS ≤ −30 dBFS |
| 11.8 | Original or licensed music only | has | synthesised music or user files; safe paths (audio.py:132-156) | – | – | pack checker |

### §12 Genre playbooks (as preset `direction:` data, never hard-coded)
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 12.1 | Comedy: 30-45 s, 1-2 s cuts, punch-ins on insults, reaction after each punchline, at least one visual gag | partial | comedy pacing 2.0-3.0 s; punch on every shot | preset `direction:` values; `punchline` and `gag` tags | S | validator using that preset's values |
| 12.2 | Horror: holds up to 4 s, FG framing, POV, reflections, staged reveal (sound, part, whole), one scare after silence | partial | horror maximum 3.4 s (horror.yaml:37); no reflections; no staged reveal | `reveal:` stages; mirror prop | M | exactly one `scare`, with silence before it; reveal stages in order |
| 12.3 | Facts: one verified fact per beat shown with an object, scale or map; host points; sources kept; labels allowed | missing | no facts preset; no labels or numbers on screen (captions only, shots.py:382-418) | facts preset; `label`/`number` elements; map and scale-compare props; `sources:` and `claims:` | M | every `fact` shot has a source and a focal prop; no long run of talking-head-only shots |
| 12.4 | Thriller: clues in inserts, clocks, a reveal that reframes an earlier frame | partial | no insert size, no clock prop | `clue` tag; `reveal.reframes: <shot>` | M | clue shots are inserts; the reference exists |
| 12.5 | Drama and romance: 2-3 s holds, slow push, warm light | partial | presets roughly match | – | S | median shot length 2-3 s |
| 12.6 | Motivation: cold and small in frame, then warm and low angle | partial | per-shot tint only | needs angle and framing (4.11, 9.7) | S | colour temperature and character height trend |
| 12.7 | Kids and mythology: gentler 2-3 s cuts, bigger gestures | partial | kids preset exists; no mythology preset; no gesture-amplitude setting | mythology preset; `gesture_scale` | S | median shot length; no glitch or shake |

### §13 Ending and parts
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 13.1 | End on the peak; stop within 1 s | partial | tail 0.2-0.4 s, but `min_seconds` can hold the last shot longer | validator | S | last voice or sound onset to the end ≤ 1.0 s |
| 13.2 | Cliffhanger visible on screen | partial | `cliffhanger` key exists but is unused | last shot `beat: cliffhanger` plus an action | S | schema check plus manual confirmation |
| 13.3 | Part 2 opens with a 2 s recap shown as action | missing | – | `beat: recap` | S | if part > 1, recap ≤ 2.0 s, then the hook |
| 13.4 | Loop ending | missing | – | `loop: true` | S | SSIM(last frame, first frame) ≥ 0.6 or anchors match |

### §14-17
| # | Rule | Status | Evidence | Change | Eff | Test |
|---|---|---|---|---|---|---|
| 14 | Shot list format (time, location, size+angle, frame layers, action, acting, camera, cut, audio) | partial | shot keys (schema.py:30-34) have no time, size/angle, layers, action, acting, cut or audio grouping | schema v2 (Part 2) plus text import/export of the shot list | M | text → YAML → text round trip is identical; v1 renders are unchanged |
| 15 | Classroom hook example (ECU thumb, CU eyes, medium, snap to wide with a wave of heads, low-angle teacher) | missing | needs insert/ECU, snap zoom, wave, low angle | ship as `samples/hook_example.yaml` when those features exist | S | final integration gate |
| 16 | Studying reference reels (cut detection, frames at ≥ 4 fps, shot log) | missing | no tool | `tools/study_reel.py`: ffmpeg `select='gt(scene,0.3)'`, `fps=4`, contact sheets, CSV log (start, length, size, angle, move, layers, action, sound, why); user-owned files only | S | on our own render, detected cuts = planned cuts ±1 frame |
| 17 | Delivery checklist | missing | no validator | Part 3 | M | – |

Smaller issues outside the skill's numbered rules:
- `schema.py:310` and `from_txt` default the genre to `comedy`, and `backgrounds.DEFAULTS["classroom"]` uses comedy colours. A genre default is hard-coded into the engine, which the brief forbids. Make the genre a required field, or give the default preset a neutral name.
- `EPISODE_FORMAT.md:9-12` tells script writers "a new shot every 2-3 s" and "open on a close-up, a camera move and an sfx". This contradicts skill §3 and §5 and needs rewriting to the skill's wording.

---

## 2. Proposed episode and shot schema (aligned with §14, backward compatible)

```yaml
format: 2                    # optional. A missing field or 1 means today's behaviour, frame for frame
fps: 30                      # 24 | 30 (default 24 for format 1)
resolution: 1080x1920        # design space stays 720x1280; output is scaled
logline: {want: "...", problem: "...", twist: "..."}
hook: {type: mid-disaster, question: "Kisko gaya?", payoff: 09_pappu}
loop: false
sources: []                  # facts genre: [{id: s1, title, url}]
lines:                       # optional. If absent, every spoken shot is its own line (v1 rule)
  - {id: 01_bunty, speaker: bunty, dialogue: "...", direction: "...", style: normal}
shots:
  - id: 01_bunty             # spoken-shot id rule unchanged
    time: "0.0-3.5"          # planned; the validator compares it with the render
    beat: hook               # hook|setup|trouble|escalation|turn|climax|cliffhanger|recap|punchline|scare|reaction|fact|clue|gag
    pace: establishing       # argument|dialogue|establishing|suspense (ranges come from the preset)
    location: classroom      # v1 alias: background
    size: full               # wide|full|medium|close-up|ecu|insert|two-shot|ots|pov|split (v1 alias: type)
    angle: eye               # eye|low|high|dutch|top
    frame:
      fg: [{piece: desk-edge, side: bottom-left, blur: 6}]
      mg: [bunty, pappu]     # = cast; the full v1 cast entries are still accepted here
      bg: {details: [board-scribbles, wall-clock, window], life: [ceiling-fan, {student: whisper}, {student: sleep}]}
    action:                  # verbs compiled into poses; generic, not genre-specific
      - {walk: bunty, from: off-left, to: mark-left, end: "1.8s"}
      - {turn: [bunty, pappu], to: each-other, at: "1.8s"}     # head first, body 3-6 frames later
      - {give: {from: pappu, to: bunty, object: phone}, at: "0.4s", dur: "0.8s"}
      - {handshake: [bunty, pappu], at: "1.6s", bounces: 3}
    acting:
      bunty: {emotion: [{t: 0, e: panicked}], arc: auto}       # automatic anticipate/act/overshoot/settle
      pappu: {emotion: smug, listen: auto}                     # automatic listener reactions
    camera: {move: slow-push, amount: 0.08, track: bunty}      # one main move
    cut: {on: speaker-change, transition: {type: whip-pan, frames: 5, dir: left}}
    audio: {line: 01_bunty, covers: [0, 1], lead: 0, ambience: auto, sfx: [{name: whoosh, at: -0.1}], music: {cue: bed}}
```

**Compatibility rules**
1. Format 1 files load, validate and render exactly as today. This is gated by a golden-frame test on part1 and both samples (SSIM ≥ 0.99).
2. Each new key is additive and changes the render only when present. They go into `SHOT_KEYS`/`EPISODE_KEYS`; unknown keys still only warn (schema.py:466-468).
3. Aliases:

   | v1 | v2 |
   |---|---|
   | `type: close-up` | `size: close-up` |
   | `type: reaction` | `size: close-up` + `beat: reaction` |
   | `type: two-shot` | `size: two-shot` |
   | `type: face-off` | `size: two-shot` + `layout: face-off` |
   | `type: phone-screen` | `size: pov`, phone mask |
   | `type: doorway` | `size: full` + `doorway` piece |
   | `type: group`, `type: wide` | `size: wide` |
   | `background` | `location` (each old background becomes a single-layer legacy location) |
   | `cast` | `frame.mg` |
   | camera `push-in` | `slow-push` |
   | camera `zoom-punch` | `legacy-punch` (same behaviour) |
   | transition `whoosh-cut` | `cut` + whoosh sfx |

4. The normaliser builds a v2 view of every v1 shot for the validator and the UI, but `dump_episode` writes back only the keys the author wrote. This is the same pattern as `_style_auto` (schema.py:134-142).
5. Defaults that break the skill (global zoom punch, `whoosh-cut` default, `min_seconds` 2.0, `still`) change only when `format: 2`, so Part 1 still looks the same.
6. Section 14 text form (`SHOT 03 | 3.7-5.6s | Classroom | TWO-SHOT, eye level` / Frame / Action / Acting / Camera | Cut / Audio) can be imported and exported to and from this YAML. That lets a script written in a chat drop straight in.
7. Genre thresholds go in `presets/<genre>.yaml: direction:` (duration range, shot-second ranges per pace class, punch-in share, allowed transitions, required tags, palette). These are merged over a `DEFAULT_DIRECTION` that holds the skill's own numbers.

## 3. Automated direction checklist (§17)

**Building blocks**
- New `engine/telemetry.py`: the renderer writes `<video>.direction.json` (compact per-frame arrays) and can optionally run the matte pass.
- New `engine/direction_check.py`: `check(episode, video, telemetry=None, stems=None) -> report`, plus a command line. The app runs it as a "check" job after each render. The UI lists each item as pass / warn / fail / manual, with thumbnails and time links. Publish shows a warning until the manual items are ticked.
- With no telemetry (an imported video, or a different renderer such as Remotion), the checker falls back to pixel and audio checks and marks the rest "not checked". The skill's own last checklist line says to state what could not be checked.
- The telemetry format is independent of the renderer. Fixing it now keeps the Remotion decision open.

| §17 question | Automated checks | Manual remainder |
|---|---|---|
| Frame 1 stops a scroll with sound off? | motion frame 0 to 2; face ≥ 18% H or insert object ≥ 15%; no title card; contrast standard deviation of frame 0 | still image of frame 1 shown for review |
| Every shot different from the one before? | size/angle fields; face-height ratio ≥ 1.3; SSIM < 0.7 across the cut; scene-detected cuts = planned cuts ±1 frame | – |
| Nothing happening for more than 1 s? | sliding 1 s window: frame difference plus telemetry changes; per-character blinks within [2, 4] s; no frozen characters | – |
| Characters look at each other and keep their sides? | pupil-to-target angle ≤ 15°; listener looks at speaker; 180° side consistency; head turn ≥ 2 frames before body; safe zone | – |
| Location, background life and foreground present? | 3 layers; FG touches an edge and covers 3-25%; FG blur metric; BG contrast ≤ 0.7× MG; ≥ 1 life actor moving; location "must show" items present | – |
| Hands and objects actually touch? | handshake ≤ 1 px; grip ≤ 2 px; ownership A → both → B; matte masks touch after 2 px dilation; planted-foot slide ≤ 0.5 px/frame | – |
| Emotion shows without dialogue? | focal character has a non-idle mood; face ≥ 6% H on emotion beats; ≥ 2 acting channels change together | mute-viewing review of the frame strip |
| Punchline or scare preceded by a pause and followed by a reaction? | low motion and low audio 0.4-1 s before; listener mood change within 1 s after | – |
| Ending makes the viewer want the next part? | last beat is climax or cliffhanger; ends ≤ 1 s after the last event; recap for part > 1; loop SSIM | human judgement |
| Watched with sound; frame strip checked? | always produce a frame strip (4 fps) and contact sheets per shot; voice ≥ other stems + 6 LU; LUFS and true peak; 1080x1920; 24/30 fps; h264 + aac | the "watched in full" box must be ticked by a person |

Extra checks from §5, §10 and §12: one main camera move per shot; punch-in share; ≤ 5 colour families; character-to-background contrast; preset duration and shot-length ranges; required genre tags (gag, scare, fact sources).

## 4. Staged build, one feature at a time, each stage with a gate

Every stage also must keep the **format-1 golden test** passing (part1 and both samples, SSIM ≥ 0.99) and the existing `tests/test_engine_*.py`. Schema keys are added in the stage that renders them.

| Stage | Feature | Test gate |
|---|---|---|
| S0 | Harness: telemetry sidecar, matte pass, `direction_check` skeleton, frame-strip and contact-sheet tool, golden frames for v1 | the checker runs on current renders and reproduces the baseline above (7 / 2 / 2 safe-zone faces; punch on 100% of shots) |
| S1 | 1080x1920 output from the 720 design space; `fps: 24|30` | ffprobe size and fps; downscaled SSIM ≥ 0.98; single-frame preview time recorded |
| S2 | `style: flat` (no gradients, flat shadow shapes, light direction); legacy mode for part1 | ≤ 4 colours in the head mask; no ramps in background rows; shadow side follows light direction |
| S3 | Safe-zone framing and fixed layout slots | zero safe-zone failures on the samples migrated to v2 |
| S4 | Full-body rig (hips, legs, feet, forearms; 2-bone IK; existing heads and torsos reused); ground contact shadows; heights from character data | feet on the ground line ±1 px; face-height ratio = height ratio ±5% |
| S5 | Shot sizes and angles as framing (wide, full, medium, CU, ECU, insert, OTS, POV, split; eye, low, high, dutch, top) | per-size face or body bands; horizon and roll per angle; neighbouring-shot difference check |
| S6 | Walk cycle, track camera, per-layer parallax | slide ≤ 0.5 px/frame; bob 1-3% H; background scroll = speed × depth ±2%; walkers out of phase |
| S7 | Eyelines and head/body turns (3/4 heads, vertical eyeline) | angle ≤ 10°; head leads body ≥ 2 frames; 180° side consistency |
| S8 | Hand IK, contact constraint, `handshake` action | ≤ 1 px during contact; 2-3 bounces; B looks at the hand first |
| S9 | Object attachment and the `give` action | grip ≤ 2 px every frame; ownership sequence; both touch ≥ 3 frames |
| S10 | Acting: anticipation and overshoot curves, blinks every 2-4 s, `hold` instead of `still`, listener layer, new moods, gestures and body poses | blink intervals; ≥ 1 change per second per character; overshoot found in trajectories |
| S11 | Visemes from audio (closed, small, wide, round) | synthetic vowel test; ≥ 3 shapes per real line; mouth closed in gaps |
| S12 | Layered location library (BG, MG, FG, details, life, BG haze, FG blur); skill §7 locations; old backgrounds wrapped as legacy | layer, blur and contrast checks; life motion; "must show" items |
| S13 | Camera moves with skill timings; global zoom punch off for v2 | zoom curve timings; ≤ 1 main move per shot; punch-in share |
| S14 | Transitions: whip pan with smear, match cut, object wipe, sound lead (separate lines from shots), smash cut | blur energy plus whoosh ±2 frames; anchor alignment; coverage ≥ 95%; audio lead ±1 frame; loudness jump ≥ 12 LU |
| S15 | Colour: skill §10 palettes, facts and mythology presets, palette-derived locations, rim light, per-beat grade | ≤ 5 colour families; contrast ratio; background colour ΔE ≤ 10 from the preset |
| S16 | Sound: stems, ducking, ambience per location, sound events from actions, cues per beat, silence before the climax | voice ≥ others + 6 LU; footsteps on foot plants ±1 frame; quiet pre-climax window |
| S17 | Full checklist in the app (UI page, gating before publish), shot-list text import/export, `EPISODE_FORMAT.md` rewritten through `tools/gen_format_doc.py`, `tools/study_reel.py` | round-trip test; detected cuts = planned cuts |
| S18 | Integration | the comedy test scene, the §15 hook example and one v2 sample each for horror, facts, romance, motivation and kids all render and pass every automated item; only the manual items are left for review |

**Rough total**: S4 rig (L), S6 walk (L), S12 locations (L), plus about 10 M stages and several S. That is about 8-12 weeks of focused agent work. S0-S3 are worth doing first whichever renderer wins, because the telemetry format and the checker do not depend on the renderer.

**Not done**: I did not render or analyse any frames, so every threshold above is proposed and needs calibrating in S0 on the current renders. The safe-zone numbers ignore camera zoom and use each face's ellipse size × scale. I read only the header of `tests/test_app_director.py` from `app/`.
