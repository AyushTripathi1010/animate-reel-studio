# Reel pack kit changelog

## v3.1 + craft version (2026-12-25; the pack format is unchanged)
- Every NEW reel made from a pack gets `craft_version: 2` in its episode: the genre's craft numbers (rhythm, hook,
  edit budget, loop default, caption mode, craft) apply to it. A pack never writes this key. Re-importing a pack over
  an existing reel keeps that reel's own craft version, so an old reel keeps its exact look.
- Catalog: the craft version and each genre's rhythm numbers and loop default (Engine section).
- Mythology hook mood is `reverent`: a deity or revered character opens calm, serene or blessing, never shocked.
- Dead-air trim for those reels: silence after a line that nothing asked for is closed to the genre's `max_gap`, and
  the reel ends within the genre's `tail` after its last line or hit. Silent beats, reactions, `pause_before` beyond
  the genre default and punchline pauses are kept, so write a pause where you want one. The direction checklist's
  Ending line now includes the `rhythm` check.
- Camera for those reels: slow pushes settle (moving on the cut, landing at rest) instead of creeping, a static camera
  drifts a few pixels, short shots included (never on a scare or the shot before it), pushes zoom towards the face
  and end with the eyes 30-40 % from the top (a tight shot is framed a little wider so the face stays in the safe
  box), and no two shots in a row get the same kind of move by default (a second push becomes a gentle pull-out; a
  camera your pack writes is kept as written).
- Loop endings: `ending: loop` (the last shot returns to shot 1's set-up: size, angle, colour, and a camera that ends
  on shot 1's opening framing) and `ending: sentence-loop` (the same, and the last line must run on into the first:
  no full stop at its end) are read again. Comedy, facts and kids reels loop by default unless they are a cliffhanger
  or end on black.
- Cut planner for those reels: after the voices are timed, a shot longer than the genre's `max_shot` (comedy 3 s,
  mythology 6 s) is cut at a word boundary of its line (a pause first) into the speaker's own set-up and the person
  listening (a close-up or medium), or a punch-in one size tighter when nobody listens; a scroll page cuts to its
  reader once its last line has been read. The voice, timing and acting run on unchanged across the cut. Shots with a
  walk, a handshake / give / hug, physics, a scare or a match cut stay whole, and the checklist's `rhythm` item names
  them. Short lines (about 2.5 s spoken) still cut best: write one idea per line. The cut goes to the person the line
  names when that person is in the scene. Text comes a line at a time: a data card is cut on each item it reveals, a
  long scroll reveals its lines one by one, and a page insert pushes in a little on every new line.
- Hook for those reels: a reel's `hook:` may now be a mapping `{note, text, style, cold_open}`. `text` (90
  characters at most) is drawn as a big card in the top of the safe box for up to 2.5 s from frame 0, in the style
  `pov`, `question`, `stat`, `warning` or `none` (default: the genre's); `cold_open: <shot number>` plays that shot
  first; `note` stays a direction note (a plain string hook is still a note only). Shot 1 also gets the genre's hook
  defaults where the pack leaves them unset: a close-up, the genre's hook camera (a punch-in at 0.15 s), a non-neutral
  face for the speaker (never for a character whose file says `reverence: deity` or `revered`) already moving on frame
  1, the gesture you wrote for it kept and rising into place, and a count-up on shot 1 lands in 9 frames. Keep line 1 short: the checklist's hook item wants text or voice by 0.5 s and shot 1 within the genre's
  hook length (comedy 2 s).

## v3.1 (2026-12-15, after two field tests; the pack format is unchanged)
- Curly quotes (“ ” ‘ ’) that a chat or word processor put where YAML quotes belong are repaired before reading, also
  inside `[...]` lists and `{...}` maps (colours, assumptions, beep words no longer get lost).
- Copy fix request lists every warning the AI can fix (colours, times, length, gestures, unused look parts), and its
  example FILE line names a real file of the pack.
- Length check: a reel more than 25 % away from its `target_seconds` gets a warning with the words to add or cut;
  PROMPT.md says "about 2 x target_seconds words".
- PROMPT.md: one reel = one video; per-reel `genre` / `domain` / `language` / `target_seconds`; how reel ids are made;
  `part` optional in a series; swear words in `text` + `beep`; `with` per reel and place; reactors need no line;
  held items and two-hand gestures; `scope`; `seat`; background people kinds; reuse catalog characters; ghosts.
- Catalog: two-hand gestures, background_people kinds and poses, seat pieces.
- A ghost (`kind: creature`) with hair or clothes now warns: use `kind: human` with a pale skin for a person-shaped
  ghost.
- A new location or prop whose id another pack already wrote is no longer overwritten: the same definition is
  reused, a different one is saved as `<id>_2`.
- The short paste (`PASTE_SHORT.md`) now keeps the sections on new characters, locations, images, direction rules,
  self-check and fix requests (only shots mode is left out).

## v3 (2026-12-15)
- Reel pack v3: one text bundle (`%% REELPACK BEGIN v3 %%` ... `%% REELPACK END %%`) or a zip; several reels,
  twins (`languages: [hindi, english]`), series (`part`), new characters, locations, props, image prompts.
- Lines mode is the default: the Studio makes the shots (hook, establishing, over-the-shoulder, reactions, walk-ins).
- Every bare time is seconds; times are written as `"0.6s"` or `"40%"`.
- Prop text (scroll, board, sign, note, phone screen) is per-reel data, per language in twins.
- Planned values (Chanakya, scroll, pack locations, new cameras and transitions) are accepted and drawn with a
  fallback until their engine stage; the Reel card offers the upgrade when the stage lands.
- Fix loop: Copy fix request, patch answers, continuation of cut-off answers.
- One design page per character (`characters/<id>.md`), generated by `tools/export_catalog.py`.
- v1 / v2 episode packs (one episode yaml + characters + audio) still import as before.
