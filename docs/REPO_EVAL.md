# Decision memo: 6 GitHub repos for Reel Studio

**Short answer:** none of the six should be installed whole. Each one has a piece worth taking. All of those pieces are free, run locally on your M4, and are licensed for a monetised channel. I tested each one in a throwaway folder and didn't touch the project.

## At a glance

| You asked for | What it actually is | Free / licence | Verdict | What it adds to your reels |
|---|---|---|---|---|
| **Lemo Opuscar** | `lemomo-ai/lemo-opuscar`: a library of 99 "film styles" for Claude Code, where every film is drawn in code. Includes a flat-cartoon character engine. | Free. Code is MIT. Your videos are yours, monetised use is allowed, and the maintainer confirmed this in writing. **Flag:** the style guides (.md text) are non-commercial (CC BY-NC), so read them for ideas but don't copy their text. | **Adopt part of it** | Better-looking characters (thick even outlines, slight line wobble, cel shading, expressive mouth, eyes and brows), lip sync driven by the audio, loudness mastering for the platforms, and a possible third renderer. |
| **Video Shortcraft** | Probably `Vincentwei1021/video-shotcraft` (spelled "shot", not "short"): a Claude skill that makes 16:9 product promos with Remotion. | Free, Apache-2.0. It depends on Remotion, which is free for teams of up to 3 people. | **Adopt part of it** | A licence-tracked library of real sound effects (footsteps, doors, crowds, rain), cuts timed to the music beat, and a check that on-screen text is big enough to read on a phone. |
| **Manim** | `ManimCommunity/manim`: the maths-animation engine behind 3Blue1Brown videos. | Free, MIT. | **Adopt part of it** | Animated charts, numbers counting up ("146 करोड़"), size comparisons, timelines and equations for facts, motivational and mythology reels. Hindi text works. |
| **pixelfx** | `patch-gg/pixelfx`: 244 pixel-art effects such as rain, fog, bats, ghosts, "POW!", confetti and fireflies. | Free, MIT. **Flag:** never copy its gallery font, which is proprietary. | **Adopt part of it (accents only)** | Comedy hit effects and mood details for each genre. They look retro, so either keep them small or redraw them in our flat style. |
| **librosa** | `librosa/librosa`: the standard Python library for analysing audio. | Free, ISC (as permissive as MIT). | **Adopt part of it (highest value)** | Proper mouth shapes (closed, small, wide, round) instead of one opening that grows and shrinks, a check for the pause before a punchline, eyebrow raises on stressed words, and cuts timed to the beat. |
| **React Three Rapier** | `pmndrs/react-three-rapier`: 3D physics for React web scenes. | Free, MIT, with an Apache-2.0 engine underneath. | **Don't use the repo; keep the idea** | It's 3D and flickers in Remotion. A 2D physics tool (pymunk, or Rapier's 2D build) can work out each object's motion once before rendering, which gives falling objects, thrown phones, debris and ragdoll gags. |

## Integration plans

Effort: **S** is about a day, **M** a few days, **L** a week or more.

**1. librosa: audio analysis per line.** Works with either renderer.
- **Where it fits:** a new step after Seed-VC conversion. It reads each converted line and saves its analysis next to the audio, and the renderer reads that file. It runs in the existing Seed-VC Python setup, which already has librosa, so nothing new gets installed.
- **What it adds:**
  - a mouth shape for every frame, plus how open it is
  - where the pauses fall, and the stressed words for eyebrow raises
  - the music bed's tempo and beat times, used to snap cuts and sound effects onto the beat
- **Effort:** M (S for the analysis, M for drawing the new mouth shapes).
- **How to test:** re-render part 1. Check that the mouth closes between words and turns round on "o" and "u" sounds. Clap-test the beat snap. Have the direction checker flag any punchline without a pause of at least 0.4 s before it.
- **Notes:** the first run is about 35 s slower while the library warms up, so do that once during setup. For truer mouth shapes later, the free Rhubarb Lip Sync (MIT) is worth a look; I haven't checked whether it runs natively on Apple Silicon.

**2. Lemo Opuscar: take code only, never the guide text.**
- **2a. Character look.** Rebuild these in our renderer: outlines that stay the same thickness when the camera zooms, a 3-drawing line wobble at 12 fps, hard-edged cel shadows, and a mouth, eyelids and brows driven by a few numbers. In pycairo this is M; if a browser-based renderer wins it's S, because the code can be reused almost as-is. **Test:** render the same scene in old and new styles and compare them during a camera push-in.
- **2b. Lip sync.** This overlaps with librosa. Use its loudness-plus-brightness idea as the core rule inside the librosa step instead of building it twice. Effort S.
- **2c. Mastering.** Its two-pass loudness step to −14 LUFS with a true-peak limit matches our platform specs exactly. Compare it with our current loudness step and keep whichever measures closer. Effort S.
- **2d. Renderer option.** Its "web page drawn frame by frame by a hidden browser, then ffmpeg" approach is a lightweight, MIT-licensed alternative to Remotion with no team-size limit. I tested it on your Mac at about 66 ms per frame. Effort M if we add it to the renderer comparison. Vertical 1080×1920 has to be designed in from the start; the demo I tested hard-codes landscape.

**3. Manim: "data insert" shots.** Works with either renderer.
- **Where it fits:** an optional shot type in the episode pack. You write only the data, for example `{"insert": {"kind": "bar_chart", "data": …}}`. Ready-made templates turn that into a clip with a transparent background, and the renderer places it inside the safe zone like any other layer: a PNG sequence for pycairo, a transparent video for Remotion.
- **Setup:** keep Manim in its own Python setup, pinned to version 0.22.1. Use plain text labels and Typst for equations so you don't need the 5 GB LaTeX install.
- **Effort:** M.
- **How to test:** I already rendered a 1080×1920 Hindi population bar chart with a count-up. Next, drop it into a real facts episode with a presenter character pointing at it, and check the frame count lines up. I saw 170 frames against 174 expected, so the renderer must hold the last frame.

**4. video-shotcraft: three small pieces.**
- **4a. Sound-effects library builder.** Adapt its script into a one-time "build SFX library" tool. Keep CC0 sounds only, so no credits are needed. Its script scrapes the Freesound website; the official Freesound API with a free personal key is the safer route. Effort S. **Test:** fetch footsteps, door and crowd sounds, check the saved licence list, and use them in one episode.
- **4b. Beat grid.** Its method (librosa beat detection, catching half- or double-speed mistakes, cuts within 3 frames of the beat) goes into the librosa step from plan 1. Effort S.
- **4c. Text-size check.** Add "readable text is at least 56 px tall" to the direction checker. Effort S.
- **Remotion only:** if Remotion wins, its flash and whip transitions and its count-up and caption components can be reused for facts and motivational reels. Effort M.

**5. Physics bake (the idea behind React Three Rapier).**
- **Where it fits:** a shot can include a "physics" block. Before rendering, a bake step simulates it at 30 fps and saves each object's position and rotation for every frame. Either renderer just reads frame N.
- **Tool:** pymunk (MIT) if we stay on pycairo; Rapier's 2D build (Apache-2.0, gives identical results across machines) if we go to Remotion.
- **Effort:** M. Ragdolls are L, because the joints need tuning.
- **How to test:** the throw-and-stack test gave identical output on two runs in both engines. Next, a phone-throw gag in a comedy episode, with the checker confirming the motion stays in the safe zone and a sound plays on impact.

**6. pixelfx: accent effects.**
- **Where it fits:** a small script pre-renders chosen effects to transparent frames, and the episode pack places them by time and position: `fx: [{id, at, x, y, scale, palette}]`. Only a short list of reel-safe effects is allowed.
- **Two fixes needed:** export frames a different way to avoid its open dark-halo bug (#4), and tile or crop the small landscape weather frames to fill a vertical frame.
- **Effort:** S–M.
- **Renderer:** with Remotion it can be imported directly; with pycairo the frames are pre-rendered first.
- **Better long-term:** rewrite rain, fireflies and falling leaves as smooth vector particles so drama and horror don't look pixelated.
- **How to test:** a "POW" on a slap in a comedy episode, and fog plus a bat in a horror wide shot. Judge by eye whether the pixel style fits.

## What waits on the renderer decision (Remotion or pycairo)

- **Doesn't depend on it:** librosa analysis, Manim inserts, the sound-effects library, the text-size check, the physics bake (only the engine changes), and mastering.
- **Easier with Remotion or a browser renderer:** reusing the Lemo cartoon code, shotcraft's transitions and components, and importing pixelfx directly.
- **Licence point:** Remotion is free only for individuals and companies of up to 3 people. Lemo's MIT browser renderer is a fallback with no such limit; worth adding to the comparison.
- **Wasted if Remotion is rejected:** shotcraft's components and any React Three Rapier work. Neither is recommended anyway.

## Suggested order

1. librosa analysis and mouth shapes (with Lemo's lip-sync idea).
2. Mastering check.
3. Sound-effects library and text-size check.
4. Manim inserts.
5. Physics bake.
6. pixelfx accents.
7. Lemo character look, once the renderer is decided.

## Questions for you

1. **"Video Shortcraft":** I assumed you meant **video-shotcraft** (27k stars, makes promos). The repo literally named "Video-shortcraft" is a copy of a hacking tool, PentestGPT, with nothing to do with video, so don't download or run it. Is that right, or did you mean a different tool?
2. **"Lemo Opuscar":** the name matches `lemomo-ai/lemo-opuscar` exactly, so I'm fairly sure. But if you meant an **OpusClip**-style tool that cuts long videos into Shorts (openshorts, SupoClip), that's a different category and doesn't fit an original-animation app. SupoClip's AGPL licence is also a red flag. Which did you mean?
3. **Manim:** I picked the Community edition over 3Blue1Brown's own version (ManimGL), because it's more stable and works without a GPU window. Tell me if you specifically wanted 3Blue1Brown's version.

Test files: /private/tmp/claude-501/s/204741632969/scratchpad/repo_eval/ (the cartoon stills are in lemo-opuscar/out/, and the Manim chart composite is manim/test/comp.mp4).