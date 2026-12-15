---
label: Chanakya motivation
genre: motivational
languages: [hindi, english]
---
# Chanakya motivation direction brief

> Defaults for this domain on top of `.claude/skills/video-direction/SKILL.md`. Never overrides its hard rules:
> 2D flat, full-body staging, 9:16 1080x1920, faces and key action within 12-75% of the height, right edge clear,
> no captions unless asked. Precedence: reel direction notes > this brief > genre preset > skill defaults.

## Twin-video rule
Every Chanakya reel is made twice, in Hindi and in English, with the same shots and timing: two reels `<id>_hi`
(language hindi) and `<id>_en` (language english). In the Studio pick **New reel → Chanakya motivation →
Language: Hindi + English**; it creates both, with the same direction notes and characters. Write the shot list
once, then give each reel its own dialogue. Both reels use the same character voices (one voice per character);
only the recordings differ.

## World
An ancient ashram and the forest around it. One teaching of Chanakya per reel, framed by a modern parallel: the
Narrator (modern host) or Arjun (a young runner who struggles) lives the problem today, Chanakya gives the answer.

## Recurring locations
- `ashram` (G15): ashram at dawn: thatched hut, tulsi on its stand, yajna kund with a flame, banyan, chatai mat.
- `jungle_clearing` (G15): a day-lit clearing, banyan and mango trees, a flat stone (sit with `seated: true,
  chair: stone`).
- `temple` (exists): the teaching in the evening.
- `mountains`, `rooftop-sunrise` (exist): the rise beat at the end.
- `river_ghat` (G15): a riverside ghat at dawn: stone steps, the river, a far shrine, diyas, a peepal.
- Modern parallel: `track`, `gym`, `street`, `home`, `office` (exist).

## Regular cast and acting traits
- Chanakya (`chanakya`, G15, `detail: high`: realistic proportions, detailed face, flat cel style). Shaved
  head with a long shikha, tripundra and a red urdhva tilak, gold hoops, rudraksha mala, arm bands, saffron
  angavastram over a golden dhoti with a red border, toe-ring sandals. Calm, sharp eyes, slow deliberate
  gestures, one raised finger (`point-up`) on the key line. Moods: `calm`, `gentle`, `smile`, `knowing`, `stern`,
  `meditative` (eyes closed). Gestures: `hand-on-hip` (his default stance), `explain`, `abhaya`, `point-up`,
  `gyan` / `dhyana` (mudras), `scroll-read`.
- Disciple (young Chandragupta): not built yet (a later stage).
- Narrator (`narrator`): calm, confident modern host; open hands, steady eye contact.
- Arjun (`arjun`): the modern struggler; determined brows, always slightly out of breath.
- Voice suggestion for Chanakya, from My voices: an `anirban_sage*` voice. The Principal is seeded with
  `vasant_sage_calm`; Chanakya and the Principal rarely share a reel, but a separate speaker keeps the channel's
  voices recognisable.

## Signature staging (the user's own examples)
- **Chanakya holds a scroll**: closed in one hand with `held: scroll`; open between both hands with
  `scroll: {text: {hindi: [...], english: [...]}, at: "0.3s", dur: "1.6s", reveal: line, every: "0.6s"}` (the
  hands stay on the rollers; the text is shaped Devanagari or English for the reel's language; `hold: waist`
  lowers the page for an insert so the face stays out of it). Keep the text 56 px or more: about 4-5 short lines
  in an insert (`size: insert, focus: {who: chanakya, part: item}`), a title of 1-2 words in a full shot.
- **Chanakya sits in an ashram** (courtyard, under the tree).
- **Chanakya sits on a stone in a jungle**: `location: jungle_clearing`, cast `seated: true, chair: stone`.
- **Seated meditation pose like the Buddha**: cast `pose: padmasana` with `gesture: dhyana` (hands in the lap)
  or `gyan` (hands on the knees), mood `meditative` or `calm`.

## Camera and pacing
- 30-60 s, gentle 2-3 s cuts.
- Three movements: the struggle first (cold colours, the character small in frame), then the teaching (warm, a
  held close-up of Chanakya), then the rise (low angle, sunrise).
- One idea per reel. Let the key line land on its own, with 0.5-1 s of stillness after it.

## Signature shots
- Wide of the ashram at dawn, Chanakya small and still in the centre.
- Close-up of the scroll unrolling (insert), then his face.
- The raised finger on the key line.
- Arjun falling / stopping, then the same frame at the end with him rising (low angle, `sun-rays`).

## Props
- Props that exist: `sun-rays`, `sparkles`, `fog`, `candle`, `trophy` (the modern win).
- Held item `scroll` (closed) and the cast `scroll:` mapping (open, with text); poses `padmasana` and `chair: stone`.

## Do / Don't
- Do: quotes must be attributable; check every Chanakya line against a source before it goes in.
- Do: keep the modern parallel concrete (an exam, a race, a job), never preachy.
- Don't: no mockery of sacred or historical figures; Chanakya is never a joke.
- Don't: no religious claims beyond the teaching itself.

## Sound
Soft tanpura or flute drone, birds at dawn, wind in the trees; the modern part with city sound. Music swells on
the rise.

## Hooks that fit
Surprising fact (a verified Chanakya line), Result first (the win, then "teen saal pehle..."), Mid-disaster
(Arjun falls).

## TODO for the engine
- Done (G15): Chanakya (+ model, expression and mouth sheets), `ashram`, `jungle_clearing`, `river_ghat`, the
  scroll, `padmasana`, `chair: stone`. Example twin: `samples/v2/chanakya_twin_hi.yaml` / `_en.yaml`.
- Still to do: the young disciple (Chandragupta).
