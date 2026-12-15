# Voice library and voice tweaks

Two ways to get a better character voice without a paid service: pick a ready reference voice from the **Library**,
or **Tweak** an existing one (pitch, voice size, warmth, reverb, ...). Everything runs locally on the CPU.

The reference voice sets the character's *timbre* (register, voice size, tone colour). Pronunciation and accent
come from your own take: Seed-VC keeps them. A cleaner reference and the tweaks make the sound urban and polished,
but the accent depends on how you perform the line.

## Cast & voices card → Voice options

| Tab | What it does |
|---|---|
| Library | Read-only catalogue (`voices/library/`). Filter by gender / age / style, play, **Use this voice** = copy it as this character's reference (the style picked above the list). |
| Tweak | Preset pills and four sliders (Pitch, Voice size, Warmth, Reverb), **Preview the tweak** B next to the current voice A. **Save as voice** writes the tweaked reference (backup kept); **Save as new** writes it as another character's voice (`voices/<id>.wav`); **Apply as effect** sets the character's line effect. |

Both respect the lock (409 while locked) and refuse while a voice job or a convert that uses the voice is active.
Reverb and colours (phone, radio, megaphone, ghost, inner voice) are line effects: **Save as voice** is disabled for
them (a reference with reverb makes Seed-VC copy the room into every line).

## Engine: `workers/voice_fx.py`

Pure DSP, deterministic (same input + spec = identical bytes). Function `apply(src, dest, spec)` and a CLI:

```
app-env/bin/python workers/voice_fx.py IN.wav OUT.wav --preset calm_sage
app-env/bin/python workers/voice_fx.py IN.wav OUT.wav --params '{"pitch": -1.5, "size": 5, "reverb": 0.2, "space": "hall"}'
app-env/bin/python workers/voice_fx.py --list
```

Chain: load (mono, 48 kHz) → reshape → ffmpeg tone / polish / compression / colour → reverb → colour tail →
peak -3 dBFS, 48 kHz mono PCM16.

- **Reshape**: Praat "Change gender" (praat-parselmouth, PSOLA): pitch with formants kept, formant shift ("voice
  size"), pitch range. Praat's random generator is seeded for each call, so the output is repeatable. WORLD
  (pyworld) is used instead only when `breath` > 0 (Praat cannot add breath). librosa / Rubber Band pitch shifting
  was measured worse (UTMOS 1.4-2.1 against 3.6 for Praat) and is not used.
- **Tone**: ffmpeg `bass` / `equalizer` / `treble`, `deesser`, `acompressor`, `asoftclip`, `chorus`, `tremolo`.
- **Reverb**: a synthetic impulse response (seeded noise tail with separate low / high decay, early reflections,
  pre-delay), calibrated on a speech-shaped probe so `reverb` is the real wet/dry RMS ratio (0.25 = -12 dB);
  convolved with scipy (identical to ffmpeg `afir`). A line gets a short faded tail (room 0.3 s, hall 0.8 s,
  temple / cave 1.2 s). Known limit: the renderer trims each line's quiet ends (engine/audio.py `load_line`,
  threshold 0.02), which removes most of that tail (measured on a real 2.1 s line: hall keeps ~0 s, temple /
  cave ~0.24 s) and ends the reverb at about -30 dB below the peak. Reverb inside the line is kept.
- Clips shorter than 0.1 s skip the reshape step (Praat / WORLD cannot analyse them).

### Spec

`{"preset": <id> | null, "params": {<name>: <value>}}`: the preset's values, then `params` on top. Numbers are
clamped to the ranges below; unknown names are refused (400).

| Param | Range | Default | Meaning |
|---|---|---|---|
| `pitch` | -5 .. 5 | 0 | semitones, formants kept (natural: ±3) |
| `size` | -18 .. 18 | 0 | voice size %: + bigger / older (formants × (1 - size/100)), - smaller / younger (natural: ±12) |
| `range` | 0.6 .. 1.4 | 1 | pitch range factor: < 1 calmer, flatter |
| `breath` | 0 .. 0.4 | 0 | airiness (WORLD) |
| `warmth` | -6 .. 6 | 0 | dB low shelf at 180 Hz (with a small 3 kHz dip) |
| `brightness` | -6 .. 6 | 0 | dB presence at 4 kHz + air at 9 kHz |
| `compress` | 0 .. 1 | 0 | compression amount |
| `reverb` | 0 .. 0.7 | 0 | wet/dry ratio (natural rooms 0.1-0.25, temple / cave 0.3-0.45) |
| `space` | room, hall, temple, cave | room | impulse response used by `reverb` |
| `color` | phone, radio, megaphone, ghost, inner, null | null | character colour chain |
| `polish` | true / false | false | studio polish (presence, de-esser, light compression) |

For a believable different person move pitch and size together (size ≈ -2 × semitones). Changing only the pitch
barely changes who it sounds like after Seed-VC; voice size changes the identity most (lab measurements below).

### Presets (`GET /api/voice-fx/presets`)

| id | kind | values |
|---|---|---|
| `deeper` | voice | pitch -2.5, size 7 |
| `lighter` | voice | pitch +2, size -5 |
| `older` | voice | pitch -1.5, size 4, breath 0.25, range 0.8, 2.5 kHz dip |
| `younger` | voice | pitch +3, size -10, 5 kHz lift |
| `warm_narrator` | voice | pitch -1.5, size 4, warm low-mids, soft top |
| `bright_young` | voice | pitch +1.5, size -5, presence + air |
| `calm_sage` | voice | pitch -2, size 6, breath 0.15, range 0.8, warm (Chanakya) |
| `polished_urban` | voice | no reshape: tighter lows, clear presence, air |
| `studio` | effect | polish |
| `room` / `hall` / `temple` / `cave` | effect | reverb 0.2 / 0.25 / 0.35 / 0.4 in that space (cave also low-passed) |
| `phone` / `radio` | effect | band-limited, compressed, soft-clipped |
| `megaphone` | effect | narrow band, hard clip, room 0.3 |
| `ghost` | effect | pitch -1.5, chorus, cave 0.6, tremolo |
| `inner_voice` | effect | soft, close, room 0.3 |

Lab evidence (lab/voice_casting/fx_tests, 60 variants + 15 Seed-VC runs): every preset keeps intelligibility (ASR
CER 0.112-0.138 against 0.116); pitch register, formant shift and the narrower pitch range of `calm_sage` carry
through Seed-VC. UTMOS / DNSMOS are English-trained proxies and penalise reverb by design: trust your ears.

## Line effect (per character)

Stored in `voices/<cid>.json` as `fx: {preset, params}` (or absent). `PUT /api/characters/{cid}/fx`.

- `store.voice_meta` normalises it and adds `fx_hash` (`voice_fx.fx_hash`: settings + `FX_VERSION`; null when the
  effect does nothing).
- `pipeline.conv_expect` adds `fx_hash` to the converted line's fingerprint **only when the character has an
  effect**, so records written before this feature stay fresh. Changing the effect makes only that character's
  lines stale.
- The convert job keeps Seed-VC's output before the effect in `converted/<ep>/.dry/<lid>.wav` (+ `.json` record,
  the fingerprint without `fx_hash`). When only the effect changed (or was removed), `plan_convert` finds a dry
  source (`tasks.dry_source`: the `.dry` copy, or the converted file itself when it was made without an effect) and
  the job only re-applies the effect: no Seed-VC run, a fraction of a second per line. **Redo** (force) invalidates
  the dry copy too, so it really runs Seed-VC again.
- The renderer is unchanged: it reads `converted/<ep>/<lid>.wav`, which already has the effect. Its render
  fingerprint has the audio hashes, so the video goes stale as usual.

## Voice library

Folder `voices/library/` (gitignored, like all of `voices/`): `library.json` + `<id>.wav`. Read-only for the app
(the seed tools write it).

```json
{
 "version": 1,
 "voices": [
  {
   "id": "vasant_sage_calm",                  // [a-z0-9][a-z0-9_-]{0,63}; the file is <id>.wav
   "name": "Vasant · sage · calm",
   "description": "Calm, deep sage: measured, shuddh but urban Hindi (Chanakya) (tweaked: calm_sage)",
   "gender": "male",                          // male | female
   "age": "mature",                           // young | adult | mature
   "style": "sage",                           // casual | professional | sage | narrator | anchor | ...
   "language": "hindi",                       // hindi | hinglish | english
   "licence": "Apache-2.0 (maya-research/maya2-native) ...",
   "source": "how the file was made",
   "credit": "Voice made with Maya2 (Apache-2.0); Mimi codec by Kyutai (CC-BY-4.0)",   // optional
   "tags": ["chanakya_hi", "tweak:calm_sage"],                                          // optional
   "seconds": 18.36,                          // optional
   "file": "vasant_sage_calm.wav",            // informational; the app always uses <id>.wav
   "persona": "vasant",                       // optional: the speaker behind the voice; default = the id's first
                                              // token, so vasant_sage and vasant_sage_calm are one persona
   "seeded_by": "seed_voice_library"          // optional: entries the seed tool owns (it replaces them)
  }
 ]
}
```

Entries whose `<id>.wav` is missing are not listed. `GET /api/voice-library` returns `{voices: [{id, name,
description, gender, age, style, language, persona, licence, source, credit, tags, seconds, mtime, starred, used_by}],
my_voices: [id], missing: [id]}`; with `?for=cid,...` also `status` per character and voice (docs/CAST_SPEC.md §4.1).
`POST /api/characters/{cid}/voice/from-library {library_id, style, episode?, dry_run?}` copies the file as that style's
reference (backup kept; meta `source: library`, `library_id`, `licence`). For the normal style it refuses (409) a voice
another cast member of a shared reel already has, and replaces whisper / loud references not made for the new voice.

**My voices:** a starred subset of the library in `voices/_my_voices.json` (`PUT /api/voice-library/{id}/star
{starred}`); pickers show My voices first, then the whole library. Starring never changes any character's voice.

**Svara originals:** `tools/seed_cast.py` adds `svara_pappu_original` (persona `svara_bhojpuri_m`) and
`svara_sir_original` (`svara_maithili_m`), the first voices of Pappu and Sharma Sir, with `seeded_by: seed_cast`.
Licence: Svara-TTS v1 is fine-tuned from Llama 3.2, so use is under the Llama 3.2 Community License and Acceptable Use
Policy, and the attribution "Built with Llama" goes with the licence notice (credit: "Voice made with Svara-TTS v1
(Built with Llama)"). The speakers are synthetic; no real person is cloned.

**Seeding:** `app-env/bin/python tools/seed_voice_library.py` copies the 28 voice-casting candidates
(`lab/voice_casting/cast/cast_manifest.json`: Maya2 Native personas reading urban office / business Hinglish,
formal news Hindi, calm "sage" Hindi and English, plus tweaked variants) into `voices/library/`. Entries added by
hand (no `seeded_by`) are kept. Re-running is safe.

**Licences:** Maya2 Native is Apache-2.0; its Mimi codec is CC-BY-4.0, so credit "Kyutai Mimi" (for example in the
video description). The personas are synthetic, so no real person is cloned; monetised use is fine. The tweak tools
are GPL-3 (praat-parselmouth, this ffmpeg build) or MIT (pyworld); the GPL covers the tools, not the audio they make.

## API

| Method | Path | Body | Result |
|---|---|---|---|
| GET | `/api/voice-fx/presets` | — | `{presets: [{id, kind: voice\|effect, label, description, values}], params: {name: {default, min, max}}, spaces, colors, version}` |
| POST | `/api/characters/{cid}/voice/fx-preview` | `{style, preset?, params?}` | `audio/wav`, first 20 s of that style's reference through the effect; nothing saved. 404 no voice, 400 bad spec |
| POST | `/api/characters/{cid}/voice/fx-apply` | `{style, preset?, params?, to?, to_style?, new?}` | voice meta (`source: fx`, `made_from`, `fx_applied`). Writes the tweaked reference to `to` (default: this character). 400 for reverb / colour, 409 locked / busy, 409 with `new: true` when `to` already has that voice (the UI's **Save as new** sends it) |
| PUT | `/api/characters/{cid}/fx` | `{preset?, params?}` or `null` | voice meta with `fx`, `fx_hash`. 409 locked / busy |
| GET | `/api/voice-library[?for=cid,...]` | — | `{voices: [...], my_voices, missing[, status]}` |
| PUT | `/api/voice-library/{id}/star` | `{starred}` | `{my_voices, missing}`; 404 when starring an unknown id |
| GET | `/api/voice-library/{id}.wav` | — | WAV |
| POST | `/api/characters/{cid}/voice/from-library` | `{library_id, style, episode?, dry_run?}` | voice meta + `warnings`, `affected`; `dry_run` changes nothing and returns `{ok, locked, conflict, message, warnings, affected}`. 404 unknown id, 409 locked / busy / voice taken in a shared reel |

## Install

`app-env` needs `praat-parselmouth`, `pyworld`, `scipy` and `setuptools<81` (pyworld imports `pkg_resources`); they
are in `app/requirements.txt`, so `./setup.sh app` installs them. ffmpeg comes from Homebrew (`./setup.sh brew`).
