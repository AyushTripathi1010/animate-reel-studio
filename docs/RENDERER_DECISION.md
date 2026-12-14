# Renderer judgement: Remotion vs pycairo (test scene, 7 s, 1080x1920, 30 fps)

## What I checked myself
- I looked at both frame strips, all 8 key frames, and frames I pulled from both MP4s for the walk, the whip pan, the talk and the handshake. Both files are 1080x1920, 30 fps, h264 + aac, 7.0 s long.
- **Feet do not slide in either one.** I measured shoe positions frame by frame. When Bunty has a foot planted, it moves on screen by the same amount as the camera, which I read off Pappu's standing feet:
  - pycairo, frames 11-17: Bunty's foot moved -22 px, Pappu's feet -20 px.
  - Remotion, frames 10-15: -30 px against -28 px.
  - The 2 px gap comes from the 8% push-in, not from sliding.
- **Hands really touch in both.** In the handshake close-ups (frames 166-196), both pairs of hands overlap through the bounces. In the phone pass, both hands hold the phone. In Remotion, Bunty's fingers wrap over Pappu's hand, which reads better.
- **Whip pan:** both are 5 frames with a horizontal smear. Remotion adds speed lines; both read clearly.
- **Eyelines:** in all key frames, each character's pupils point at the other's face. Bunty stays on the left and Pappu on the right (the 180-degree rule holds).
- **Speed, measured again by me (machine load 4-7):**
  - pycairo single still: 0.065 s warm, 0.43 s from a cold start, 145 MB.
  - Remotion single still: 3.4 s from a cold start using the pre-packaged code.
- **Loudness:**
  - pycairo: -15.0 LUFS, peak -1.0 dB. That is already close to Instagram's level.
  - Remotion: -25.8 LUFS, peak -10.2 dB. It needs a loudness pass in Python afterwards.

**Problems I saw**
- **pycairo:**
  - When Bunty holds the phone in his far hand, the hand floats in front of his shirt with no forearm (handshake frame).
  - Pappu's lower hand is half hidden under his shirt hem (phone-pass frame).
  - Arms and legs are thick tubes, hands are mittens, and the outlines are heavy.
  - Bunty has no settling step after he stops walking.
- **Remotion:**
  - Pappu's mouth hangs open in a round "O" with the tongue showing for frames 56-80, in the middle of Bunty's line. It looks like both are talking.
  - In Shot A the blackboard and clock are fully sharp, so the background hardly sits back.
  - Some colours are hard-coded and do not come from the palette.
- **Both:**
  - In Shot B, Pappu's hair reaches about 87-90% of the frame width, right at the edge of the zone where Instagram's buttons sit.
  - Nobody has watched either video in real time with sound.

## Scores (1-10)
| | pycairo | Remotion |
|---|---|---|
| Visual quality / appeal | 6 | 7 |
| Fidelity to the skill | 8 | 8 |
| Render speed (full + single still) | 9 (7.6-12.5 s; 0.07 s still) | 6 (19-30 s; 0.75 s warm, 3.4 s cold, 17 s fully cold) |
| Effort to reach full skill coverage | 7 | 5 |
| Maintainability | 8 | 5 |
| Fits the Python app | 10 | 4 |
| Licence risk for you (higher = safer) | 10 | 6 |
| Offline / free | 10 | 8 |

## Recommendation: stay on pycairo and borrow Remotion's art choices
In plain words:
1. **Remotion looks a bit nicer, but not because it is Remotion.** The polish comes from drawing choices: no outlines, a shaded side on the head, expressive brows, forearms drawn when holding things. pycairo can draw all of these. The real wins (no sliding feet, exact hand contact, eyelines, anticipate and overshoot) come from maths that both prototypes wrote by hand. None of it came built into Remotion.
2. **pycairo is much faster where you feel it.** A preview still takes 0.07 s instead of 0.75-3.4 s, and a full render is about 3x faster. It also uses less memory (2.1 GB against 3.3 GB). That matters on a 16 GB Mac that is also running voice models.
3. **One language, nothing new to install.** pycairo plugs into today's `render_episode` and `render_shot_preview`, and the app and workers do not change. Remotion would add Node and a hidden browser (about 1.5 GB on disk), a second copy of the episode format in TypeScript, and a preview service to keep running.
4. **No licence questions, ever.**

A hybrid (Python decides the shots, Remotion draws them) is not worth it. You would pay Remotion's costs to get advantages that are only about drawing style.

**Licence facts**
- **Remotion 4.0.549** is "source-available", not open source.
  - Free for an individual, including making money from a channel.
  - Free for a company of up to 3 people. Remotion 5 will count contractors too.
  - At 4 or more people you need a paid licence. An app that renders from data probably falls under "Automators": $0.01 per render, at least $100 a month. Please confirm this with Remotion if that happens.
  - You may not sell a modified version of Remotion.
  - Rendering on your own machine sends nothing unless a licence key is passed. Version 5 plans to require a key.
- **pycairo / cairo:** LGPL or MPL. **numpy:** BSD. **ffmpeg with x264:** GPL, and the engine already uses it.
  - All of these are fine for making and publishing videos.
  - GPL only matters if you ever sell or ship the app itself.
- **Art and sound:** all art is original. All sound except your two voice files is generated in code.

## What changes for Part 1
- **Part 1 can stay exactly as it is.** Old episode files keep the current renderer: bust characters, 720x1280 at 24 fps, gradient heads, a zoom punch on every shot. A test will check this frame by frame.
- **A new-style Part 1 would not look the same.** New episodes use flat 2D, full-body characters, 1080x1920 at 30 fps, and no automatic zoom or whoosh on every cut. Bunty and Pappu keep their colours, hair and faces, but their bodies, outlines and proportions change.
- **Your choice:**
  - Leave Part 1 as published and start Part 2 in the new style. Part 2 should open with a 2 s recap.
  - Or re-render Part 1 so the series matches.

## Build plan on pycairo: one stage at a time, each with a test gate
These are the gap analysis stages, adapted. Two rules apply to every stage:
- **Old episodes:** Part 1 and both samples must still render matching the current output (SSIM 0.99 or better, i.e. near-identical).
- **Genre values live in data:** genre settings go in `presets/<genre>.yaml` under `direction:`, never in code, because the skill covers every genre.

| Stage | What gets built | Gate |
|---|---|---|
| S0 | A per-frame data file written next to each video, the colour-mask pass, a direction checker and a frame-strip tool | The checker reproduces today's numbers: faces out of the safe zone 7 / 2 / 2; zoom punch on 100% of shots |
| S1 | 1080x1920 output, `fps: 24\|30` | ffprobe shows the size and fps; single-still time recorded |
| S2 | Flat style plus an art pass borrowing from Remotion (no outlines, head shadow side, forearm drawn when a far hand holds something, layering per limb, slimmer limbs) | At most 4 colours inside the head; no gradients in the background; you approve a side-by-side image |
| S3 | Safe-zone framing (faces between 12% and 75% of height, right edge at most 88% of width) | No safe-zone failures on the migrated samples |
| S4 | Full-body rig, ported from `cairo/rig.py`, using heights from the character files | Feet on the ground within 1 px; face sizes match character heights within 5% |
| S5 | Shot sizes and angles (wide to close-up and extreme close-up, insert, over-the-shoulder, POV, split screen; low, high, tilted, top) | Face and body size bands per shot size; neighbouring shots differ |
| S6 | Walk with a settling step, tracking camera, parallax per layer | Planted-foot slide ≤ 0.5 px per frame; body bob 1-3% of height; background scroll matches walking speed |
| S7 | Eyelines and head-then-body turns | Pupils within 10° of the other face; head moves at least 2 frames before the body; sides kept |
| S8 | Handshake | Hands ≤ 1 px apart; 2-3 bounces; B looks at the offered hand first |
| S9 | Handing over objects (`give`) | Object ≤ 2 px from the hand; held by A, then both, then B; both touch for at least 3 frames |
| S10 | Acting: anticipate, act, overshoot, settle; blinks every 2-4 s; `hold` instead of frozen; automatic listener reactions with the mouth closed | Blink gaps 2-4 s; a change at least every second for each character; the listener's mouth stays closed while the other speaks |
| S11 | Mouth shapes from audio (closed, small, wide, round) | Synthetic vowel test; at least 3 shapes per line; mouth closed in pauses |
| S12 | Layered location library (background, characters, foreground, details, background actions) as data | Layer, blur and contrast checks; background action moves every second |
| S13 | Camera moves with the skill's timings; zoom punch off for new episodes | Zoom curve timings; at most 1 main move per shot |
| S14 | Transitions: whip pan (already working), match cut, object wipe, sound lead, smash cut | Smear plus whoosh within ±2 frames; ≥ 95% frame coverage at an object wipe |
| S15 | The skill's genre palettes as preset data; rim light | At most 5 colour families; character-to-background contrast |
| S16 | Sound: separate stems, music ducked under voices, ambience per location, footsteps and other action sounds, silence before the climax | Voice at least 6 LU above everything else; -14 LUFS ±1; footsteps within ±1 frame of each step |
| S17 | Checklist page in the app; import and export of the shot-list text; `EPISODE_FORMAT.md` rewritten | Text → YAML → text round trip is identical |
| S18 | Integration: this test scene, the skill's §15 hook example, plus horror, facts, romance, motivation and kids samples | Every automatic check passes; only the items that need a person are left for review |

S4, S6-S9, S11 and the whip pan already exist in prototype form in `lab/renderer_proto/cairo/`. The 8-12 week estimate should shrink somewhat.

**Before relying on either result:** watch both MP4s once with sound to judge lip-sync and the feel of the walk. Nobody has done that yet.

## Side-by-side images for you (left: pycairo, right: Remotion)
- /Users/ayushtripathi/Video_render/reel_studio/lab/renderer_proto/compare_1_walk_in.png
- /Users/ayushtripathi/Video_render/reel_studio/lab/renderer_proto/compare_2_eyeline_talk.png
- /Users/ayushtripathi/Video_render/reel_studio/lab/renderer_proto/compare_3_phone_pass.png
- /Users/ayushtripathi/Video_render/reel_studio/lab/renderer_proto/compare_4_handshake.png

The two videos:
- /Users/ayushtripathi/Video_render/reel_studio/lab/renderer_proto/cairo/test_scene.mp4
- /Users/ayushtripathi/Video_render/reel_studio/lab/renderer_proto/remotion/out/test_scene.mp4

I edited nothing outside the comparison images. My working crops are in /private/tmp/claude-501/s/204741632969/scratchpad/, for example hs_both.png and whip_both.png.