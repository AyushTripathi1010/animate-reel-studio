# Reel Studio episode format (format: 1)

This file describes everything Reel Studio can render. Paste it into a chat and ask for an
**episode pack**; the app imports the pack, I record/upload the voices, and it converts, lip-syncs
and renders a 720x1280, 24 fps vertical reel. No code is ever run from a pack: it is data only.

## Rules for every episode (any genre)

- **Fast pacing:** a new shot every 2–3 seconds. One spoken line = one shot. Use silent shots
  (no speaker) for reactions, reveals and build-ups.
- **Strong first 3 seconds:** open on the most dramatic/funny moment, a close-up, a camera move and an sfx.
- **Expressive:** every cast member gets a mood, and most shots a gesture. Vary shot types and backgrounds.
- **Climax or cliffhanger at the end;** stories may continue in Part 2, Part 3 ...
- **Captions are off by default** (`captions: false`). Turn on per episode only if asked.
- Tone, swearing, colours, music and sfx follow the **genre preset**. Never assume comedy.
- Lines are short (one breath, 1–3 s spoken). Hinglish is written in Latin script.
- Target 15–60 s (`target_seconds`).

## Line ids and audio files

- A **spoken shot** has `speaker:` (a character id) and an id matching `^\d{2,3}_[a-z0-9_]+$`, where the
  part after the first `_` **equals the speaker id**: `01_bunty`, `02_pappu`, `10_principal`.
- Numbers give the order: `01_`, `02_`, … (three digits allowed for long episodes).
- The audio for a line is `audio/<line_id>.wav` (or `.m4a` / `.mp3`). Audio is matched **by id, never by file order**.
- A **silent shot** has `speaker: null` (or no speaker and no dialogue) and any id like `s07_reveal`. It needs no audio.
- Shot length = `max(min_seconds, lead_in + voiced length + tail)`. Silent shots last `min_seconds`
  (capped at the preset's `pacing.max_seconds`).

## Line styles (normal / whisper / loud)

Every spoken line has a `style`. **Always write it** on whispered and shouted lines:

```yaml
  - id: 04_riya
    dialogue: "Dadi... koi hai wahan."
    direction: "Whisper, scared"     # whispered lines say "whisper" in the direction too
    style: whisper
```

- `whisper`: converted with the character's whisper voice (if it has one), sits quieter in the mix, and when the
  speaker's cast entry has **no `mood`** the face defaults to `secretive` with a smaller mouth.
- `loud`: shouts and screams: the character's loud voice (if it has one), denser (soft-limited) in the mix.
- `normal`: everything else (the default).
- Without `style`, the direction decides: it contains *whisper*, *whispering* or *fusfusa* -> `whisper`;
  *shout*, *scream*, *yell*, *loud* or *chilla* -> `loud`; otherwise `normal`. An explicit `style` always wins.

The final mix is normalised to about -14 LUFS (true peak <= -1.5 dBTP; preset `mix`), and each style's level and
look come from the preset `styles` block, so whispers stay quieter than shouts.

## Episode pack (zip) layout

```
my_episode.zip
  episode.yaml            # or episode.json — exactly one, at the root (required)
  characters/<id>.yaml    # optional: new characters used by the episode
  audio/<line_id>.wav     # optional: pre-recorded lines (.wav | .m4a | .mp3)
  music/<file>.mp3|wav    # optional: own music bed (referenced as music/<file>)
  sfx/<file>.wav          # optional: own sound effects (referenced as sfx/<file>)
  images/<file>.png       # optional
```

Only these folders and file types are used. Paths inside the YAML are **relative** (`music/bed.mp3`,
`sfx/boom.wav`); absolute paths and `..` are refused. Never put code in a pack.

## Episode fields

| field | required | meaning |
|---|---|---|
| `format` | no | `1` (default: Part 1 and the samples, 720x1280 at 24 fps, look frozen) or `2` (new renderer path: 1080x1920 at 30 fps, platform encoder settings, per-frame telemetry for the direction checker) |
| `renderer` | no | `legacy` or `v2`; `renderer: v2` is the same as `format: 2` |
| `fps` | no | `24`, `30` or `60` (default 30 for format 2, 24 for format 1) |
| `resolution` | no | `1080x1920` (default for format 2) or `720x1280` (default for format 1) |
| `id` | yes | slug `[a-z0-9_-]`, e.g. `part2` (also the folder name for recordings) |
| `title` | yes | display title |
| `series`, `part` | no | series name and part number |
| `genre` | yes | a genre preset (list below) — sets palette, lighting, music, sfx, pacing |
| `language` | yes | `hindi`, `hinglish` or `english` |
| `target_seconds` | no | planned length |
| `captions` | no | `false` (default) / `true` |
| `characters` | yes | list of character ids used (files in characters/) |
| `character_defs` | no | inline characters: `{id: {kind: human, ...}}` (same fields as a character file) |
| `music` | no | `false` (no music), a file `music/bed.mp3`, or a mapping overriding the preset music (see Music) |
| `shots` | yes | list of shots (below) |
| `end` | no | format 2: `fade-black` fades the last shot out to black (time passes, or the end); default a hard end |
| `sound` | no | format 2: sound settings for the whole episode (see Sound, format 2): `{snap: [cuts, sfx], climax: 09_bunty, duck_db: 10, ambience: true, events: true, stems: true}` |

## Shot fields

| field | meaning |
|---|---|
| `id` | line id (spoken) or any slug (silent) |
| `speaker` | character id, or `null` for a silent shot |
| `dialogue` | the line, exactly as it should be spoken |
| `direction` | acting direction for me (e.g. "Whisper, scared"). A whispered line must say **whisper** here |
| `style` | how the line is spoken: `normal`, `whisper` or `loud` (spoken shots only; see Line styles) |
| `type` | shot type (layout of the cast). Default `close-up` |
| `background` | background name. Default from the genre preset |
| `bg` | background options: `colors` (mapping, or `[c1, c2]` for `burst`), `shift` (px, anim; parallax pan), `dark` (0..1), `speed` (animation speed), `flicker` (dark-corridor) |
| `cast` | who is on screen (default: just the speaker). List of cast entries (below), drawn in order |
| `camera` | camera move, or `{move: shake, amount: 14, follow_voice: true}`. Format 2: the skill's timed moves, one main move per shot (see Camera moves and transitions) |
| `camera: {move: track, who: <id>}` | format 2: the camera trucks with a walker (cast `walk:`): the walker stays put on screen, the room scrolls past by depth (far window view slowest, wall, ceiling fans faster, floor sheared under the feet) |
| `transition` | how this shot starts (the cut into it). Default from the preset; format 2: a hard `cut` (see Camera moves and transitions) |
| `min_seconds` | minimum shot length (seconds) |
| `lead_in` | seconds of picture before the voice starts (reaction time) |
| `tail` | seconds after the voice ends (preset default 0.25) |
| `sfx` | sound effects: `[{name: thud, at: 0.0}, ...]` |
| `beep` | censor words or ranges: `[{word: "x"}, {start: 0.2, end: 0.6}]` |
| `props` | props: `[{name: candle, x: 600, y: 1100}, ...]` |
| `effects` | visual or voice effects: `[{name: tint, color: "334d99", alpha: 0.25, start: 0.4}]` |
| `music` | `false` mutes the music bed during this shot |
| `sound` | format 2: `{ambience: street, climax: true, snap: beat, events: false}` (see Sound, format 2) |
| `phases` | sub-shots inside one shot (see Phases) |
| `captions` | per-shot override of the episode `captions` |
| `pass` | format 2: hand an object from one cast member to another: `{item: phone, from: pappu, to: bunty, at: "0.5s", dur: 1.0}`. An alias of the `give` action (see Contact actions) |
| `action` | format 2: contact verbs, a list: `give`, `handshake`, `hug`, `sit`, `stand` (see Contact actions) |
| `react` | format 2: a group reaction, `{at: "62%", mood: shocked, who: [bunty, pappu, riya], leader: bunty}` (or a list of them): the leader reacts first, the others follow in a wave 3-6 frames apart (see Acting) |
| `light` | format 2: key light direction for the cel shadows: `upper-left` (default), `left`, `right`, `upper-right`, `top`. Genre default in `presets/<genre>.yaml` under `direction: {light: ...}` |
| `rim` | format 2: rim light colour (hex), `auto` (default: on for dark backgrounds) or `false` |
| `size` | format 2: shot size, framed by the camera (see Shot sizes and angles): `wide`, `full`, `medium`, `close-up`, `ecu`, `insert`, `two-shot`, `ots`, `pov`, `split` |
| `angle` | format 2: camera angle: `eye` (default), `low`, `high`, `dutch`, `top`; or `{type: dutch, roll: 12}` |
| `focus` | format 2: what the camera frames: a cast id, a list of ids, `{who: bunty, part: mouth}` (`face`, `eyes`, `mouth`, `hand`, `item`), or a location detail (`clock`, `board`, `window`, `fan`, `poster`, `chai`, `teacher-desk`; home: `clock`, `photo`, `calendar`, `window`, `sofa`, `plant`). Default: the speaker |
| `over` | format 2, `size: ots`: whose shoulder the camera looks over (a cast id; drawn from behind, cut by the frame edge) |
| `pov` | format 2, `size: pov`: `{mask: phone, of: bunty}`; masks `phone`, `peephole`, `doorway`, `binoculars`, `keyhole`, `none` |
| `split` | format 2, `size: split`: `{layout: rows, panes: [pane, pane]}` (`rows` or `cols`); each pane has its own `cast`, `background`, `size`, `focus`, `angle` |
| `cross` | format 2: `true` lets this shot swap who stands left and right in the scene (a deliberate 180-degree cross: someone walks past the other, the camera moves round). Default `false`: the engine keeps each pair on the side the scene first showed them, re-slotting a cast listed in another order, and the check warns about an explicit `x`/`position` that swaps them |
| `insert` | format 2: a data card in the safe box: `{kind: bar_chart, title: ..., bars: [...], box: top}` (see Inserts, physics and FX) |
| `physics` | format 2: baked props that fly, fall and bounce: `{bodies: [{item: phone, from: bunty, at: 0.8s, v: [700, -800], release: true}]}` |
| `fx` | format 2: flat accents: `[{id: pow, at: 0.5s, text: "DHADAAM!"}, {id: sweat, of: pappu}, {id: rain}]` |

Canvas coordinates: 720 wide x 1280 tall, origin top-left. A character's `x, y` is the **centre of its head**;
at `scale: 1` the head is ~170 px tall and the body reaches 640 px below the head centre.

## Cast entries

| field | meaning |
|---|---|
| `who` | character id (required) |
| `mood` | a mood, or keyframes `[{t: 0, mood: grin}, {t: 0.4, mood: idle}, {t: 0.8, mood: dead}]`. Format 2: a keyframe may also set `gesture:` (`{t: "62%", mood: angry, gesture: point}`), and every change is acted (anticipate, act, overshoot, settle; see Acting) |
| `gesture` | a gesture; `gesture_side: left` mirrors it |
| `look` | eye direction: name, `auto` (default: look at the speaker / nearest person), `at:<id>`, `[x, y]` (-1..1, each may be an anim), or keyframes `[{t: 0, look: down}, {t: "1.6s", look: center}]`. Format 2: pupils and head aim at the target's eyes on screen (a child looks up at a parent, the parent down; the head pitches too). The listener looks at the speaker; a person framed alone looks off the frame edge on the side the scene put the other person. A new target turns the head first and the body ~0.14 s later (feet step round); after a cut a character starts on the target it had and turns within 0.12 s (preset `direction: {cut_turn: false}` turns that off) |
| `position` | named position (instead of the shot type's layout slot) or `[x, y]` |
| `x`, `y`, `scale`, `tilt`, `opacity` | optional number overrides (each may be an anim). Without them the shot type layout decides |
| `move` | `{from: [x, y], to: [x, y], start: 0, end: 1, ease: inout}` |
| `enter` / `exit` | `left`, `right`, `top`, `bottom` — slide in at the start / out at the end |
| `talking` | lip-sync to this shot's voice (default: true only for the speaker) |
| `show` / `hide` | time spec: appear after / disappear after (e.g. `show: "-0.7s"` = last 0.7 s only) |
| `time_offset` | seconds added to this figure's idle animation (so copies don't move in sync) |
| `still` | format 1: freeze idle animation (breathing, blinking). Format 2: a hold: gestures stop, breathing, blinks and a small idle sway go on (no character is ever frozen) |
| `listen` | format 2: `false` turns off this character's automatic listener reactions (default: a non-speaking human nods, raises brows, smiles or squints with the mouth closed while someone speaks) |
| `z` | draw order (higher = in front). Format 2 then draws the figure whose feet are lower in front, and someone pointing at a neighbour in front of them |
| `held` | format 2: an object held at the chest: `phone`, `report-card`, `paper`, `tiffin`, `note`, `key`, `cup` |
| `seated` | format 2: `true` seats this character on a chair for the whole shot (a later `stand` action gets up from it) |
| `chair` | format 2, with `seated`: `plastic` (default, red), `wooden`, `stool` |
| `safe` | format 2: `false` lets this face leave the platform safe box (default: faces, and the hand of a key-action gesture such as `point`, `thumbs-up`, `wave` or a held object, are kept inside it) |
| `floor` | format 2: `false` lets this figure stand above the location's floor line (on a bed, a wall, a branch). Default: feet are planted on the floor; a shot can move the line with `bg: {floor: <design y>}` or turn it off with `bg: {floor: false}` |
| `facing` | format 2: body turn -1 (screen left, profile) .. 0 (front) .. 1 (screen right); default: towards the person looked at |
| `ground` | format 2: design y (0-1280) of the line the feet stand on, instead of the face position `y`. Characters with the same `scale` and `ground` stand in one row: one scale, feet on one line, so their real heights show (a slot row does the same) |
| `crouch` | format 2: knee bend 0..1 (feet stay planted, the hips drop); default from the pose (`cower` 0.25) |
| `weight` | format 2: hips shifted over one foot, -1 (screen left) .. 1 (screen right) |
| `shadow` | format 2: `false` turns off this figure's ground shadow (default: on wherever the figure stands on a floor) |
| `walk` | format 2: the figure walks (no foot sliding: every footfall stays planted until that foot lifts). To a mark: `{from: off-left, to: 300, start: "0.2s", end: "2.4s", pace: 1.0}` (`from`/`to`: design x, `off-left`, `off-right`, or omitted = the figure's own place; without `end` it arrives 0.45 s before the shot ends), with a settle step and a turn on the spot when it faces someone. Through the shot (walk-and-talk): `{dir: right, pace: 1.0}`; several walkers walk together at one speed, a third of a step out of sync. Optional `facing` 0.2..1, `phase` 0..1, `lead` R/L, `steps` |

Format 2 (`format: 2`) draws the full-body v2 rigs and accepts more moods (`happy`, `shocked`, `confused`,
`suspicious`, `embarrassed`, ...) and gestures (`cower`, `belly`, `arms-crossed`, `scratch-head`,
`hand-on-neck`, `open-arms`, `hold`). Format-1 episodes keep the list in Allowed values.

## Shot sizes and angles (format 2)

A format-2 shot with `size:` or `angle:` is framed by a camera instead of the shot type's slots: the cast stands
in one row on the location's floor, and the camera moves (dolly) and turns to frame the subject. Layers keep
their depth, so the room behind grows less than the subject when the camera moves in.

| size | what the frame shows (measured at 1080x1920) |
|---|---|
| `wide` | the whole set; the tallest figure at most 45 % of the height |
| `full` | head to feet; face 10-25 % of the height, ankles in frame |
| `medium` | head to between hips and knees; face 24-38 % |
| `close-up` | head and shoulders; face 38-58 % |
| `ecu` | one feature (`focus: {who, part: eyes}` or `mouth`) at least 40 % of the width |
| `insert` | an object (a held item: `part: item`, a hand, or a location detail) at least 30 % of the frame, faces under 10 % |
| `two-shot` | two people, each face 8-30 % |
| `ots` | over the shoulder of `over:` (seen from behind, 18-42 % of the width) onto the subject (face 18-40 %) |
| `pov` | through a mask (`pov: {mask, of}`): what that character sees |
| `split` | two panes (`rows` or `cols`), each its own scene; faces fill at least 40 % of the pane's safe height and look inward |

| angle | camera |
|---|---|
| `eye` | at the subject's eye height; the horizon goes through the eyes |
| `low` | low, looking up: the horizon below 65 % of the height, the walls lean in at the top |
| `high` | high, looking down: the horizon above 35 % of the height, walls lean in at the bottom |
| `dutch` | tilted 8-15 degrees (default 11; `{type: dutch, roll: -12}`): something is wrong |
| `top` | straight down on a plan of the room (desks, heads, the fan's shadow) |

Neighbouring shots must differ in size or angle (or the face size by at least 1.3x); the direction check
reports a repeat as a fail and a same-size reverse shot as a warning. Faces stay in the platform safe box; an
ECU or insert keeps its feature in the box instead, a face the camera framed off the frame on purpose is exempt.
A camera-framed shot turns the genre's automatic zoom punch off (`zoom_punch: true` turns it back on).
On the redrawn classroom and home, the camera keeps thin and small set pieces off the cast for the whole shot,
as a film crew would. A ceiling fan that would meet a face (a low-angle close-up puts the ceiling line behind the
head) is moved sideways a little, or left out of that shot. The steel lota is moved or left out when a figure
would cut it to a sliver, and a fan mostly hidden behind a figure is treated the same way. Strong set lines
(cornice, dado, skirting) are kept off a big face's crown and off its mouth, chin and neck: when no feet are in
the frame, the camera moves the whole set up or down a little for the shot. Nothing needs to be written in the
episode; the direction checks `set_clear` and `set_lines` verify it.

Old shot types map onto sizes (a shot with only `type:` keeps its slot layout and reports this size):

| type | size |
|---|---|
| `close-up`, `reaction` | `close-up` |
| `two-shot`, `face-off` | `two-shot` |
| `phone-screen` | `pov` (mask `phone`) |
| `doorway` | `full` |
| `group`, `wide` | `wide` |

A shot with `size:` and no `type:` takes the type of its size (`full` -> `wide`, `medium`/`ots` -> `two-shot`,
others -> `close-up`) for type-based defaults such as the background.

## Contact actions (format 2)

A shot's `action:` list makes characters touch each other or an object. Contact is exact: both hands of a
handshake land on the same pixel, every hand holding an object grips it, and the pair is cheated closer together
(or apart) for the whole shot when they stand out of reach. Each partner looks at the other from about 0.55 s
before the action (head first, then the body).

```yaml
action:
  - {give: {from: pappu, to: bunty, item: phone}, at: "0.45s", dur: "1.25s"}
  - {handshake: [sir, bunty], at: "0.35s", hesitate: "0.55s", bounces: 3, hold: "1.6s"}
  - {hug: [mummy, chintu], at: "0.3s", dur: "2.0s"}
  - {sit: bunty, at: "0.15s", dur: "0.85s", chair: wooden}
  - {stand: bunty, at: "1.9s", dur: "0.8s"}
```

| verb | what happens | options |
|---|---|---|
| `give` | the giver pulls the object back a little, reaches to a point between them; the receiver's open hand takes the other side; both hold it (at least 3 frames); the giver lets go and the receiver pulls it to the chest. Items: `phone`, `report-card`, `paper`, `tiffin`, `note`, `key`, `cup` | `{from, to, item}`, `at`, `dur` (default 1.2 s) |
| `handshake` | the first one offers the hand, the other stares at it (`hesitate`), leans back a touch, reaches; two or three shared bounces; an optional still `hold`; the release. Uses the right hand unless it holds something | `[offerer, other]` (or `offer: <id>`), `at`, `hesitate` (default 0.4 s), `bounces` (`2` or `3`), `hold` (default 0) |
| `hug` | both lean in with planted feet, each near arm wraps over the other's back (drawn over the other body), a small squeeze with two pats, the release. A taller partner bends down to a short one | `[a, b]`, `at`, `dur` (default 2.2 s) |
| `sit` | lean forward, the pelvis goes back and down onto the chair, the chair squashes on landing | `<id>`, `at`, `dur` (default 0.85 s), `chair` |
| `stand` | lean forward, slide the hips forward, then rise over the feet. Gets up from the `sit` before it or a `seated` cast entry's chair | `<id>`, `at`, `dur` |

Every verb also takes `since: "1.2s"` instead of `at` (the action started that long before this shot: the insert
of hands after a two-shot, `size: insert` with `focus: {who: bunty, part: hand}`) and `sfx: false` (no tap, pats,
plop or creak; a preset can redefine `contact-tap`, `contact-pat`, `contact-plop`, `contact-creak` under `sfx:`).
Skill §8: show a handshake in a two-shot, then an insert of the hands, then faces.

## Acting (format 2)

Every character acts on its own; the episode only names the moods (video-direction skill §9).

- **Mood changes are acted, not switched.** A mood keyframe (or a `react:` beat) runs anticipate (a small move
  the other way, about 3 frames), act and overshoot (past the new pose, 4-6 + 2-3 frames), settle (4-6 frames).
  Eyes, brows, mouth, hands and body change together. `shocked` freezes for a moment and then jolts; `sad` and
  `suspicious` move slowly.
- **Every emotion has a body.** `happy` bounces with open arms; `angry` leans in with fists (or `gesture: point`);
  `scared` shrinks back and cowers; `shocked` throws the hands up and leans back; `sad` slumps with the head down
  and moves slowly; `smug` leans back chin up, arms crossed; `confused` tilts the head and scratches it;
  `suspicious` narrows the eyes, glances sideways, strokes the chin and leans in slowly; `embarrassed` looks away
  with a forced grin and a hand on the neck. Close-ups play the body lean smaller.
- **Never frozen.** Blinks every 2-4 s, breathing, a small idle sway and head drift on every character, always.
- **Listeners react with the mouth closed.** While someone speaks, every other human nods, raises the brows, tilts
  the head, smiles or squints every 1.0-1.7 s; a listener's grin becomes a closed smile and a dropped jaw a pressed
  mouth. `listen: false` on a cast entry turns this off; `talking: true` makes someone lip-sync instead.
- **Group reactions in a wave.** `react: {at, mood, who, leader, gap}` (`who`: `all` or a list, `except`, `gap`:
  frames or `[lo, hi]`, default 3-6). Mood keys of two or more characters at the same moment also become a wave,
  led by the speaker.

The direction check items `acting` and `emotion` measure all of this on the render (tools/acting_gate.py).

## Lip sync (format 2)

Nothing to write in the episode: the mouth follows each line's recorded audio (engine/lipsync.py, skill §9).

- **Four mouth shapes from the sound:** `closed` (gaps, the lead-in and tail, m / b / p), `small` (consonants such
  as s, sh, t and weak vowels), `wide` (a, aa, e, i, ee) and `round` (o, u, oo), each held at least 2 frames, the
  mouth one frame ahead of the sound. How open it is follows the loudness. The mood flavours the shape: a happy
  wide mouth is a grin, an angry one a shout (and its small one clenched teeth); a closed mouth keeps the mood's
  closed line (smile, smirk, wavy).
- **Pauses close the mouth.** Every silence of 0.12 s or more inside a line shows closed lips.
- **Stressed syllables raise the brows.** The loud / high syllables of a line (about one a second) lift the
  speaker's brows for a moment.
- A speaker's lines share one voice profile, so a short line is read against the speaker's other lines. A voice
  heard over a loudspeaker or off screen (`talking: false` everywhere) moves no mouth.

A render writes `<video>.lipsync.json` (every line's shapes, pauses and stressed syllables); `tools/lipsync.py`
writes the same per line (`<line>.lipsync.json`) and `tools/lipsync_gate.py` checks a render.

## Camera moves and transitions (format 2)

The video-direction skill's camera (§5) and cuts (§6). **One main move per shot**: a shot's `camera` has one
`move`; the only extra is a `shake:` accent (an impact). The old global zoom punch is **off** in format 2
(`zoom_punch: true` turns it back on, and the checker then counts it as a second move when the shot also moves).
Do not zoom on every cut: a punch means something only when the shots around it are calm.

| `camera` move | what it does (format 2) | keys (defaults) |
|---|---|---|
| `static` | no move | |
| `push-in`, `slow-push` | slow push in over the whole shot (tension, intimacy); skill 5-12 % | `amount` (0.1 / 0.08) |
| `slow-zoom` | the same, gentle | `amount` (0.06) |
| `pull-out` | slow pull back over the whole shot | `amount` (0.1) |
| `punch-in` | holds, then at `at` punches in to 100-125 % in 3-5 frames and holds (realisation, punchline) | `amount` (0.2), `at` (0.3 s), `frames` (4) |
| `snap-zoom-out` | starts tight on the subject's face, at `at` snaps out to the framed size in 4-6 frames ("everyone heard it") | `amount` (0.4), `at` (0.3 s), `frames` (5) |
| `pan-left`, `pan-right`, `pan` | holds, then pans in 0.3-0.8 s and holds (connect two things); `pan` takes `dir: left\|right` | `amount` (50 design px), `dur` (0.6 s), `at` (centred) |
| `shake` | an impact shake of 0.2-0.4 s that dies away (`follow_voice: true` shakes with the voice instead, the whole line) | `amount` (10), `at` (0), `dur` (0.3 s) |
| `track` | follows a walker (see Shot sizes and angles / cast `walk:`) | `who` |
| `whip-pan` | no move inside the shot: the shot opens with a whip-pan transition (below) | `dir`, `frames` |
| `zoom-punch` | legacy: starts zoomed and relaxes over 0.25 s (reads as a punch out; prefer `punch-in`) | `amount` (0.2) |

`at` is seconds (`"1.2s"` or `1.2`) or a share of the shot (`"40%"`); negative seconds count from the end. Add an
impact shake to any move: `camera: {move: slow-push, shake: {at: "1.4s", dur: 0.3, amount: 8}}`. On sized shots the
camera solver may shorten a move so the faces stay in the safe box and the size band (the telemetry records the
fit). A snap zoom out frames only its end: its tight start may crop the rest of the frame.

`transition` is the cut **into** the shot. A value is a name or `{type: ..., keys}`:

| `transition` | picture | sound | keys (defaults) |
|---|---|---|---|
| `cut` | hard cut (the format-2 default) | | `lead` (a J-cut, see sound-lead) |
| `whip-pan` | over `frames` (4-6) frames across the cut the old shot whips away and the new one whips in, smeared sideways | a whoosh whose onset is on the whip's midpoint | `frames` (5), `dir` (`left`), `dist` (0.5 of the width) |
| `object-wipe` | a passer-by's back (`person`), a `pillar` or a `dark` shape crosses right in front of the lens over `frames` frames; it covers the whole frame at the cut (change of place) | | `object` (`person`), `frames` (8), `dir` (`right`), `colour` |
| `match-cut` | the new shot is reframed (a constant zoom, at most 1.6x) so its `to` anchor lands where the `from` anchor was on the last frame; when the new anchor is the bigger one, the old shot is zoomed instead | | `from`, `to` (cast ids; default the subjects), `part` (`face` or `body`) |
| `sound-lead` | hard cut; the old shot holds `lead` s longer | the new shot's line (and its sfx) starts `lead` s before the cut (the next scene is heard early) | `lead` (0.5 s, max 1.5) |
| `smash-cut` | hard cut; the old shot holds `quiet` s longer | near silence (-40 dB) for `quiet` s, then a hit on the cut (quiet to loud) | `quiet` (0.6 s; skill 0.4-1), `sfx` |
| `fade-black` | 0.3 s fade to black and back (time passes) | | `out`, `in` (0.3 s) |
| `whoosh-cut` | hard cut | a whoosh at the cut (format 1's comedy default; in format 2 only when written) | |
| `flash`, `glitch`, `iris` | allowed, but the skill says avoid random effects: format 2 warns | | |

Whooshes go only on whip pans (and an explicit `whoosh-cut`). A preset can rename the transition sounds with
`direction: {transition_sfx: {whip-pan: whoosh, smash-cut: slam}}`; a name missing from the preset's `sfx` uses a
built-in whoosh / thud. `sfx: null` on a transition silences it. Example:

```yaml
end: fade-black
shots:
  - {id: 02_pappu, ..., size: medium, transition: {type: whip-pan, frames: 5, dir: left}}
  - {id: 03_sir, ..., size: close-up, camera: {move: punch-in, amount: 0.2, at: 0.45s, frames: 4}}
  - {id: 06_mummy, ..., transition: {type: sound-lead, lead: 0.6}}
  - {id: 08_mummy, ..., transition: {type: smash-cut, quiet: 0.6}, camera: {move: static, shake: {at: 0.2s, dur: 0.3}}}
  - {id: 09_bunty, ..., transition: {type: object-wipe, object: person, frames: 8}}
```

## Sound (format 2)

A format-2 render mixes five **stems** and writes them next to the video: `<video>.stems/voice.wav`, `music.wav`,
`ambience.wav`, `sfx.wav`, `foley.wav` (they add up to the final mix exactly), plus the sound plan
`<video>.sound.json` (line windows, ambience per shot, every sound event with its frame, beat grid, silences).
Everything is generated in code; nothing is copied.

- **Voice is loudest.** Music and ambience duck 10 dB under every line (`duck_db`, 6-12), then any sound still too
  loud under a line (an sfx, a footstep) is lowered until the voice is at least **6 LU** above everything else.
- **Ambience per location.** Each location has a generated bed: `classroom`, `office`, `home`, `street`, `metro`, `train`, `station`, `market`, `forest`, `jungle`, `temple`, `ashram`, `river`, `rain`, `night`, `wind`, `crowd`, `cafe`, `hospital`, `rooftop`, `drone`. The location file's
  `ambience:` picks it (location-file names like `classroom-murmur` work too), else the location's tags. Override on a
  shot with `sound: {ambience: rain}` or `sound: {ambience: none}`. A sound lead brings the next place's air in early.
- **A sound for every visible action** (automatic; `sound: {events: false}` on a shot turns them off): a footstep on
  every foot plant of a `walk:` (wood, tile, metal, soft ground or carpet from the location's floor), the contact
  actions (tap, pats, plop, creak), a `door` prop whose `open` animates (creak, or a thud when it shuts), a `phone`
  prop with `buzz:` (vibrate until that time), a hit on every camera `shake`, thunder on `lightning`. Each lands on the
  first frame that shows the action.
- **Silence before the biggest moment.** Mark the climax shot with `sound: {climax: true}` (or episode
  `sound: {climax: <shot id>}`): the shot before it holds 0.7 s longer in near silence (`{climax: {quiet: 0.6, hit:
  boom}}`: 0.4-1 s, an optional sfx on the cut).
- **On the beat.** `sound: {snap: [cuts, sfx]}` moves cuts (by whole frames, never cutting a line short) and sfx
  onto the music's beat (the synth bed's grid, or librosa beat tracking of a `music:` file) when one is within
  0.25 s. Per shot: `sound: {snap: beat}` (this shot's cut) and per sfx: `{name: boing, at: 1.1, snap: beat}`.
- The master is normalised to **-14 LUFS**, true peak <= -1.5 dBTP; the same gain is applied to every stem.
- Genre defaults live in the preset: `direction: {sound: {duck_db: 10, ambience_lu: 20, climax_quiet: 0.7}}`.

```yaml
sound: {snap: [cuts, sfx]}
shots:
  - {id: 01_bunty, ..., location: street, cast: [{who: bunty, walk: {from: off-left}}]}    # footsteps, street air
  - {id: s03_door, ..., props: [{name: door, open: {from: 0, to: 0.9, start: 0.25s, end: 1.0s}}]}   # creak
  - {id: 07_bunty, ..., sound: {climax: {quiet: 0.7, hit: boom}}}                           # silence, then the hit
```

Check a render: `app-env/bin/python tools/sound_gate.py videos/x.mp4` (voice >= others + 6 LU, footsteps within
1 frame of the drawn plants, the quiet window, -14 LUFS) and `tools/sound_plan.py videos/x.mp4` (a picture of the
stems).

## Inserts, physics and FX (format 2)

All three are optional and only for `format: 2`; a format-1 episode ignores them (with a warning).

**Data inserts (`insert:`)** put a chart card inside the platform safe box while the host keeps acting: the camera
frames faces below (or above) the card, never under it. Kinds: `count_up` (`from`, `to`, `decimals`, `prefix`,
`suffix`, `label`), `bar_chart` (`bars: [{label, value}]`, `unit`), `scale_compare` (`items: [{label, value, text}]`,
`caption`; circle areas to scale), `timeline` (`events: [{label, text}]`). Common keys: `title`, `box` (`top`,
`middle`, `bottom`, `full` or `[x0, y0, x1, y1]` design px, kept inside the safe box), `start` / `end` (time specs),
`palette` (colours; default from the genre preset's `direction.mood_palette`), `card`, `renderer` (`auto` (default), `manim`, `native`), `source` (where the numbers come from: keep
it, facts must be checked). Hindi and other scripts are shaped correctly. With Manim installed (`bash setup.sh manim`,
its own venv in `tools/manim/.venv`) the card is a Manim animation baked once to a transparent PNG sequence
(cached in `.cache/inserts/`); without it the built-in cairo templates draw the same card. `REEL_MANIM=0` turns
Manim off.

**Physics (`physics:`)** bakes props with a 2D physics engine (pymunk; a small built-in integrator if it is missing)
before the frames are drawn, so every frame, preview and re-render is identical. `bodies:` items: `phone`, `paper`,
`note`, `tiffin`, `key`, `cup`, `report-card`, `book`, `ball`, `chalk`, `slipper`, `box`, `brick`, `debris`
(`count`, `speed`: a burst of pieces). A body starts at `x, y` (design px) or `from: <cast id>` (the hand; with
`release: true` the character lets go of its `held` item at `at`), with `v: [vx, vy]` px/s, `spin` deg/s, `size` /
`scale`, `bounce`, `color`, `layer` (`front`, `back`). Block keys: `floor` (default: the cast's feet), `walls`,
`surfaces: [[x0, y0, x1, y1]]`, `heads: [cast id]` (a head the props bounce off), `gravity`, `seed`, `sound`.
Every landing on screen makes a material sound on its frame (plastic, paper, wood, metal, stone...).

**FX accents (`fx:`)**, drawn in the engine's flat style: `pow` (`text:`), `impact-star`, `dust-cloud`, `hearts`
(short, with a life), `sweat`, `sparkles`, `rain`, `fog`, `fireflies` (ambient, the whole shot). Keys: `at` /
`dur` / `end`, `x, y` or `of: <cast id>` + `part` (`face`, `head`, `hand`, `body`, `feet`), `scale`, `count`,
`color`, `space` (`world` moves with the camera, `screen` stays; weather is screen by default), `layer`
(`front`, `back`, `top`). `at: impact` with `body: <physics id>` puts the accent on that body's first impact.
`pow`, `impact-star` and `dust-cloud` make a hit / poof sound.

```yaml
shots:
  - {id: 01_host, ..., cast: [{who: narrator, gesture: point-up}],
     insert: {kind: bar_chart, title: "आबादी (करोड़ में)", box: top, source: "Census of India",
              bars: [{label: "1951", value: 36.1}, {label: "2011", value: 121.1}]}}
  - {id: 02_pappu, ..., physics: {heads: [pappu], bodies: [{id: book, item: book, x: 330, y: -60, at: 0.4s}]},
     fx: [{id: impact-star, at: impact, body: book}, {id: sweat, of: pappu, at: 1.5s}]}
  - {id: 03_bunty, ..., grade: night, fx: [{id: rain}, {id: fog, y: 1060}]}
```

Check a render: `app-env/bin/python tools/extras_gate.py videos/x.mp4 --episode x.yaml` (insert frame count and
order, card inside the safe box and off the faces, drawn == baked physics, landings on the floor, impact sounds
within 1 frame, a fresh re-bake is identical, every accent drawn on its frames).

## Time specs and animations

- **Time spec:** a plain number in `t`, `start`, `end`, `show`, `hide` is a **fraction of the shot** (0.5 = half-way;
  negative counts from the end). `"0.8s"` is seconds from the shot start, `"-0.7s"` = 0.7 s before the end, `"40%"` = fraction.
  **Exception:** `sfx[].at` is in seconds (negative = from the end).
- **Anim** (any numeric `x`, `y`, `scale`, `tilt`, `opacity`, prop numbers, `bg.shift`, `bg.dark`):
  - `1.3` constant
  - `{from: 1.5, to: 1.75, start: 0, end: 0.55, ease: out}` tween (`dur: 0.25` seconds may replace `end`; `by: 0.25` may replace `to`)
  - `{value: 1.7, rate: 0.06, start: "0.8s"}` grow by `rate` per second after `start`
  - `{value: 360, amp: 90, freq: 12.6, phase: 0, until: "0.5s", decay: 1.0}` wobble `amp*sin(freq*t+phase)` (rad/s)
  - `[{t: 0, v: 0}, {t: 0.5, v: 1, ease: step}]` keyframes
  - keys can be combined (tween + rate + wobble add up).

## Props

All props accept `layer: back|front`, `start`, `end` (time specs). Numbers accept anims.

- `phone`: `x, y` (centre), `w, h, r, line`, `screen` (colour), `buzz` (time spec: buzzes until), `streaks` (time spec: motion streaks after)
- `phone-recorder` / `voice-note`: big phone recording a voice note; waveform follows the voice. `x, y`, `of` (whose hand)
- `speaker`: loudspeaker `x, y`, `pulse: voice` (booms with the voice, `base`) or a number
- `cable`: `points: [[x, y], [x, y], [x, y]]`, `color`, `width`
- `doorway-light`: bright open doorway behind the cast (`x, y, w, h, color`)
- `door`: `x, y, w, h`, `open` (0..1 anim), `color`
- `glint`: shine rays on a character: `of: <id>`, `at: [dx, dy]` (head units), `radius`, `freq`
- `souls-leaving`: ghost copies rising out of characters: `who: [ids]`, `xs`, `y`, `rise`, `scale`, `alpha`
- `sweat-drops`, `question-marks`: `of: <id>`
- `speed-lines`: `color`, `count`, `x, y` (centre)
- `hearts`, `sparkles`, `confetti`: `count`, `color`/`colors`
- `rain`: `intensity`, `color`; `lightning`: `at: [time specs]` (flash + bolt); `fog`: `alpha`, `y`, `color`
- `candle`: `x, y, scale`; `sun-rays`: `x, y, alpha, spin, rays`; `chalkboard`: `x, y, w, h` (no text)
- `eyes-in-dark`: `count`, `color`; `shadow-figure`: `x, y, scale, alpha`; `trophy`: `x, y, scale`

Shot types add props automatically: `phone-screen` adds `phone-recorder`, `doorway` adds `doorway-light`
(and darkens the background).

## Effects

- Visual: `dark-overlay {alpha, color}`, `tint {color, alpha}`, `vignette {strength}`, `flash-pulse {freq, alpha}`,
  `red-pulse {alpha}`, `desaturate {amount}`, `grain {amount}` — all accept `start`/`end`.
- Voice (change the line's audio): `speaker-echo` (heard through a loudspeaker), `phone-voice`, `reverb`, `robot-voice`.

## Sound effects

`sfx: [{name: thud, at: 0.0}, {name: heartbeat, at: 0, repeat: 12, every: 0.28}, {file: sfx/boom.wav, at: 0.2}]`

- `name` is a named sfx of the genre preset (list below) or a synth type with parameters
  (`{name: tone, freq: 880, dur: 0.2}`, `{name: slide, f0: 300, f1: 900, dur: 0.3}` …). Extra keys override the recipe (`vol`, `freq` …).
- `file:` plays an uploaded file from the pack's `sfx/` folder. `gain` scales loudness.
- Cuts get the preset's transition sound automatically (e.g. a whoosh on `whoosh-cut`).

## Beeps (censoring)

`beep: [{word: "Bhenchod"}, {start: 0.0, end: 0.5}]`

- `{start, end}` are **exact**, in seconds from the **first voiced sound** of the line's recording (after silence trimming).
- `{word: x}` is **approximate**: the word's character position in `dialogue` is spread proportionally over the voiced
  span (plus 60 ms padding). Use `occurrence: 2` for the second occurrence. Use time ranges when it must be exact.
- The app exports a censored (beeped, 1 kHz) and an uncensored version.

## Music

The preset's music bed is generated in code. Override per episode:
`music: {instrument: pad, notes: [220, 262, 330], step: 0.5, volume: 0.06}`, use your own file
`music: music/bed.mp3` (from the pack), or `music: false`. Mute it on single shots with `music: false` on the shot.

## Phases (several beats in one shot)

```yaml
phases:
  - {start: 0, background: burst, cast: [], props: [{name: speaker, x: 360, y: 600, pulse: voice}]}
  - {start: 0.45, background: classroom, props: [], cast: [{who: bunty, mood: dead}]}
```

A phase replaces `background`, `bg`, `cast`, `props`, `effects`, `camera` or `type` from its `start` (time spec) onwards.

## Characters (characters/<id>.yaml)

The character file is the single source of a character's look and voice: it draws the same in every episode.

```yaml
id: riya                      # [a-z0-9_-]
name: Riya
kind: human                   # human | animal | creature
age: young                    # human only
gender: female
face_shape: heart
skin: wheatish                # named tone, hex, or {base, shade, light}
hair: {style: ponytail, color: "2a1612"}
clothes: {style: hoodie, color: "8a4fd1", accent: "e8b830"}
accessories: [earrings, {name: bindi, color: "d01c2c"}]
build: {w: 1.0, h: 1.0}       # optional body width/height scale
size: 1.0                     # optional overall size (kids default 0.78)
voice: {speaker: "Hindi (Female)", text: "Sample sentence for the voice.", locked: false}
```

Animals: `{kind: animal, species: dog, colors: {fur: "c68a4e", fur2: "f3dcc0"}, accessories: [collar]}`.
Creatures: `{kind: creature, species: ghost}` (optional `colors`, `skin`, `hair`, `clothes`).
Every character supports every mood, gesture and lip sync.

**v2 look (format 2).** The `v2:` block is the character's permanent full-body look. It is drawn the same in
every format-2 episode and on its model sheet `characters/sheets/<id>.png` (front, 3/4 and side views, six
expressions). `python -m engine.sheets` redraws the sheets; `python -m engine.sheets --golden` re-blesses the
regression goldens in `tests/golden/sheets/` after an intended change.

```yaml
v2:
  height: 1.04                # 1.0 = young adult man; kids ~0.66, dadi 0.86
  build: {shoulders: 1.0, hips: 1.0, belly: 0.0}   # or slim | average | broad | heavy | kid
  skin: "c98b5f"
  face: {shape: oval, moustache: thin, gap_tooth: false, wrinkles: false}
  hair: {style: spiky, color: "1d1619"}
  top: {style: tshirt, color: "2f7fd6"}           # tshirt shirt-tie shirt kurta saree hoodie blazer uniform ...
  bottom: {style: jeans, color: "2b3452"}         # jeans trousers shorts pyjama track skirt saree
  shoes: {style: sneakers, color: "f2f0ea"}       # sneakers formal sandals running school
  accessories: [bindi, glasses, {name: necklace, color: "e8b830"}]
  personality: "One line: how the character acts."
```

## Allowed values

<!-- OPTIONS:BEGIN (generated by tools/gen_format_doc.py) -->
**Genres (`genre:`; one per presets/<name>.yaml):** `comedy`, `drama`, `facts`, `horror`, `kids`, `motivational`, `mythology`, `romance`, `thriller`

**Languages (`language:`):** `hindi`, `hinglish`, `english`

**Line styles (`style:` on spoken shots):** `normal`, `whisper`, `loud`

**Shot types (`type:`):** `close-up`, `two-shot`, `phone-screen`, `reaction`, `doorway`, `face-off`, `group`, `wide`

**Backgrounds (`background:`):** `classroom`, `burst`, `plain`, `gradient`, `phone-bg`, `street`, `home`, `office`, `night-room`, `forest`, `temple`, `stage`, `dark-corridor`, `abandoned-house`, `rooftop-sunrise`, `track`, `gym`, `mountains`, `sky`

**Moods (`cast[].mood`):** `idle`, `grin`, `smug`, `angry`, `scared`, `shock`, `dead`, `sad`, `cry`, `love`, `determined`, `thinking`, `evil`, `laugh`, `shy`, `secretive`

**Gestures (`cast[].gesture`):** `none`, `point`, `point-up`, `hands-up`, `wave`, `facepalm`, `fist`, `shrug`, `thumbs-up`, `phone`, `texting`, `namaste`, `pray`, `clap`, `snatch`, `chin`, `akimbo`, `salute`

**Gesture side (`cast[].gesture_side`):** `right`, `left`

**Look directions (`cast[].look`; or [x, y] with x,y in -1..1):** `center`, `camera`, `left`, `right`, `up`, `down`, `up-left`, `up-right`, `down-left`, `down-right`, `auto`, `at:<character id>`

**Named positions (`cast[].position`):** `center`, `left`, `right`, `far-left`, `far-right`, `front`, `back`, `back-left`, `back-right`

**Camera moves (`camera:`):** `static`, `push-in`, `pull-out`, `pan-left`, `pan-right`, `shake`, `zoom-punch`, `slow-zoom`, `slow-push`, `punch-in`, `snap-zoom-out`, `pan`, `whip-pan`

**Transitions (`transition:`):** `cut`, `whoosh-cut`, `flash`, `fade-black`, `glitch`, `iris`, `whip-pan`, `match-cut`, `object-wipe`, `smash-cut`, `sound-lead`

**Props (`props[].name`):** `phone`, `phone-recorder`, `voice-note`, `speaker`, `cable`, `doorway-light`, `door`, `glint`, `souls-leaving`, `sweat-drops`, `question-marks`, `speed-lines`, `hearts`, `rain`, `lightning`, `candle`, `fog`, `sparkles`, `sun-rays`, `chalkboard`, `eyes-in-dark`, `shadow-figure`, `confetti`, `trophy`

**Visual effects (`effects[].name`):** `dark-overlay`, `tint`, `vignette`, `flash-pulse`, `desaturate`, `grain`, `red-pulse`

**Voice effects (`effects[].name`, change the line's audio):** `speaker-echo`, `phone-voice`, `reverb`, `robot-voice`

**Synth sfx types (usable directly as `sfx[].name` with params):** `tone`, `slide`, `thud`, `whoosh`, `noise`, `riser`, `chord`, `heartbeat`, `beep`, `bell`, `glitch`, `wind`, `sub-drop`, `hit`, `file`

**Music instruments (`music.instrument`):** `pluck`, `piano`, `pad`, `drone`, `pulse`, `none`

**Eases (animations):** `linear`, `in`, `out`, `inout`, `step`, `back`

**Character kinds (`kind:`):** `human`, `animal`, `creature`

**Animals (`species:` when kind: animal):** `dog`, `cat`, `monkey`, `cow`, `parrot`

**Creatures (`species:` when kind: creature):** `ghost`, `robot`, `alien`, `demon`, `bhoot`

**Ages (`age:`):** `kid`, `teen`, `young`, `adult`, `old`

**Genders (`gender:`):** `male`, `female`, `neutral`

**Face shapes (`face_shape:`):** `oval`, `round`, `square`, `long`, `heart`

**Skin tones (`skin:`; or any hex colour, or {base, shade, light}):** `fair`, `light`, `wheatish`, `honey`, `medium`, `tan`, `dusky`, `brown`, `deep`

**Hair styles (`hair.style`):** `short`, `spiky`, `messy`, `bald`, `bald-sides`, `long`, `bun`, `ponytail`, `braid`, `curly`, `turban`, `hijab`, `side-part`, `buzz`, `none`

**Clothes (`clothes.style`):** `tshirt`, `shirt-tie`, `shirt`, `kurta`, `saree`, `hoodie`, `blazer`, `uniform`, `dress`, `sheet`, `suit`

**Accessories (`accessories:`; name or {name, color}):** `glasses`, `round-glasses`, `sunglasses`, `moustache`, `beard`, `bindi`, `earrings`, `nose-ring`, `cap`, `tie`, `necklace`, `dupatta`, `tilak`, `lanyard`, `collar`

**Svara voice speakers (`voice.speaker`):** `Hindi (Male)`, `Hindi (Female)`, `Bengali (Male)`, `Bengali (Female)`, `Marathi (Male)`, `Marathi (Female)`, `Telugu (Male)`, `Telugu (Female)`, `Kannada (Male)`, `Kannada (Female)`, `Tamil (Male)`, `Tamil (Female)`, `Malayalam (Male)`, `Malayalam (Female)`, `Gujarati (Male)`, `Gujarati (Female)`, `Punjabi (Male)`, `Punjabi (Female)`, `Assamese (Male)`, `Assamese (Female)`, `Bhojpuri (Male)`, `Bhojpuri (Female)`, `Magahi (Male)`, `Magahi (Female)`, `Maithili (Male)`, `Maithili (Female)`, `Chhattisgarhi (Male)`, `Chhattisgarhi (Female)`, `Bodo (Male)`, `Bodo (Female)`, `Dogri (Male)`, `Dogri (Female)`, `Nepali (Male)`, `Nepali (Female)`, `Sanskrit (Male)`, `Sanskrit (Female)`, `English (Indian) (Male)`, `English (Indian) (Female)`

**Caption positions (preset `captions.position`):** `top`, `middle`, `bottom`

**FX accents (`fx[].id`, format 2):** `pow`, `impact-star`, `dust-cloud`, `sweat`, `rain`, `fog`, `fireflies`, `sparkles`, `hearts`

**Data insert kinds (`insert.kind`, format 2):** `bar_chart`, `count_up`, `scale_compare`, `timeline`

**Physics items (`physics.bodies[].item`, format 2):** `phone`, `paper`, `note`, `tiffin`, `key`, `cup`, `report-card`, `book`, `ball`, `chalk`, `slipper`, `box`, `brick`, `debris`

**Named sound effects per genre preset (`sfx[].name`):**

- `comedy`: `boing`, `boom`, `click`, `deflate`, `ding`, `heartbeat`, `phone-ping`, `pop`, `ring`, `sad-trombone`, `slam`, `soul-rise`, `swoosh-up`, `thud`, `whoosh`
- `drama`: `bell`, `ding`, `heartbeat`, `phone-ping`, `slam`, `sting`, `thud`, `whoosh`
- `facts`: `click`, `ding`, `pop`, `riser`, `swoosh-up`, `thud`, `whoosh`
- `horror`: `bell`, `boom`, `creak`, `ding`, `glitch`, `heartbeat`, `phone-ping`, `riser`, `slam`, `sting`, `thud`, `thunder`, `whisper`, `whoosh`, `wind`
- `kids`: `boing`, `ding`, `phone-ping`, `pop`, `slide-down`, `sparkle`, `thud`, `whoosh`
- `motivational`: `boom`, `ding`, `footsteps`, `heartbeat`, `impact`, `riser`, `sparkle`, `thud`, `whoosh`
- `mythology`: `bell`, `boom`, `conch`, `ding`, `sting`, `thud`, `whoosh`
- `romance`: `ding`, `heartbeat`, `phone-ping`, `pop`, `sparkle`, `thud`, `whoosh`
- `thriller`: `boom`, `ding`, `glitch`, `heartbeat`, `hit`, `phone-ping`, `riser`, `slam`, `thud`, `tick`, `whoosh`

**Characters shipped in characters/:** `arjun`, `bunty`, `chintu`, `chudail`, `dadi`, `mummy`, `narrator`, `pappu`, `principal`, `riya`, `sir`, `tommy`
<!-- OPTIONS:END -->

## Complete example

<!-- EXAMPLE:BEGIN (generated by tools/gen_format_doc.py) -->
```yaml
# Horror sample: girl + ghost + dadi. ~18 s, 7 shots, one silent shot, cliffhanger.
format: 1
id: horror_sample
title: "Purani Haveli"
series: "Raat Ki Kahaniyan"
part: 1
genre: horror
language: hinglish
target_seconds: 18
captions: false
characters: [dadi, riya, chudail]
shots:
  - id: 01_dadi
    dialogue: "Us haveli mein raat ko mat jaana, beta."
    direction: "Whisper, scared, slow"
    style: whisper                 # normal | whisper | loud (picks the whisper voice, quieter in the mix)
    type: close-up
    background: night-room
    cast: [{who: dadi, mood: scared, gesture: pray, scale: 1.3, y: 600}]
    props: [{name: candle, x: 600, y: 1100}]
    camera: slow-zoom
    sfx: [{name: wind, at: 0}]

  - id: 02_riya
    dialogue: "Dadi, bhoot-woot kuch nahi hota!"
    direction: "Laughing it off, confident"
    type: two-shot
    background: home
    cast:
      - {who: dadi, mood: sad, look: at:riya}
      - {who: riya, mood: smug, gesture: shrug}
    camera: static

  - id: s03_corridor             # silent: Riya walks into the dark corridor
    speaker: null
    type: wide
    background: dark-corridor
    bg: {flicker: 2}
    cast:
      - {who: riya, mood: scared, look: right, move: {from: [140, 800], to: [360, 790], ease: out}}
    props: [{name: eyes-in-dark, count: 2}]
    camera: push-in
    min_seconds: 2.4
    sfx: [{name: creak, at: 0.3}, {name: heartbeat, at: 1.0, repeat: 2, every: 0.6}]

  - id: 04_riya
    dialogue: "Kaun... kaun hai wahan?"
    direction: "Trembling, breathy"
    type: close-up
    background: dark-corridor
    cast: [{who: riya, mood: scared, gesture: hands-up, look: left}]
    props: [{name: shadow-figure, x: 640, y: 520, scale: 0.9, alpha: {from: 0, to: 0.8, start: 0.4, end: 0.9}}]
    camera: push-in
    lead_in: 0.3
    sfx: [{name: heartbeat, at: 0, repeat: 3, every: 0.55}]

  - id: 05_chudail
    dialogue: "Tumne mujhe kyun jagaya..."
    direction: "Slow, flat, echoing"
    type: close-up
    background: abandoned-house
    transition: flash
    cast: [{who: chudail, mood: evil, enter: bottom}]
    props: [{name: lightning, at: [0.05]}, {name: fog, alpha: 0.3}]
    effects: [{name: reverb}]
    camera: shake
    music: false
    sfx: [{name: sting, at: 0}, {name: thunder, at: 0.05}]

  - id: 06_riya
    dialogue: "Dadiii!"
    direction: "Scream"
    style: loud
    type: reaction
    background: burst
    bg: {colors: ["2a0608", "3a0a10"], speed: 3}
    transition: glitch
    cast: [{who: riya, mood: shock, gesture: hands-up}]
    props: [{name: speed-lines, color: "ff5050"}]
    camera: {move: shake, amount: 16, follow_voice: true}
    min_seconds: 1.8
    sfx: [{name: slam, at: 0}]

  - id: 07_dadi
    dialogue: "Maine kaha tha na... wo laut aayi hai."
    direction: "Calm, creepy smile at the end"
    type: close-up
    background: night-room
    transition: fade-black
    cast:
      - who: dadi
        mood: [{t: 0, mood: sad}, {t: 0.6, mood: evil}]
        look: center
    props: [{name: candle, x: 130, y: 1100, scale: 0.9}, {name: eyes-in-dark, count: 4}]
    effects: [{name: red-pulse, start: 0.6, alpha: 0.2}]
    camera: push-in
    music: false
    sfx: [{name: riser, at: 0.3}, {name: boom, at: -0.6}]
```
<!-- EXAMPLE:END -->

## How to answer when asked for a new episode

1. Give `episode.yaml` exactly in this format, plus `characters/<id>.yaml` for any new character.
2. Keep 6–20 shots, a new shot every 2–3 s, a strong opening and a cliffhanger.
3. Use only the allowed values above. Spoken line ids are `NN_<speaker>`.
4. Give every whispered line `style: whisper` (and "whisper" in its direction) and every shouted line `style: loud`.
5. Then list the lines to record: `line_id | dialogue | acting direction`.
