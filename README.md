# Reel Studio

Make animated vertical story reels (720×1280, 24 fps) for Instagram, in any genre, fully on your Mac.
You act out every line; Seed-VC turns your recording into the character's voice (keeping your timing
and emotion); the engine animates faces, lip sync, gestures and camera, and renders the MP4.

Everything runs locally on Apple Silicon (tested on an M4 MacBook). No API keys, no cloud, no cost.

## Install (once)

You need [Homebrew](https://brew.sh). Then, in Terminal:

```bash
cd reel_studio
bash setup.sh
```

This installs `git ffmpeg cairo pkg-config gh portaudio uv`, creates three separate Python
environments with `uv`, clones Seed-VC and downloads the models (about 10 GB, first time only):

| environment | used for |
|---|---|
| `app-env/` (Python 3.11) | the app (FastAPI + Streamlit) and the render engine |
| `svara-env/` (Python 3.11) | Svara-TTS via `mlx-audio`: makes each character's reference voice once |
| `seed-vc/.venv` (Python 3.10, torch 2.8) | Seed-VC: converts your recordings into character voices |

You can re-run any single step later: `bash setup.sh app|svara|svara-model|seedvc|seedvc-models|iso|voices`.
`iso` compiles `tools/iso/iso`, a small Swift wrapper around Apple's voice isolation (AUSoundIsolation) used to
clean your takes; it is optional (without it the ffmpeg cleaner is used). The app shows a **Fix setup** card with a
button whenever something is missing.

## Start

```bash
./run.sh
```

This starts the backend (http://127.0.0.1:8765) and the UI (http://127.0.0.1:8501) and opens your browser.
Both listen on 127.0.0.1 only. Press Ctrl+C in that Terminal window to stop. From here on you never need the terminal.

## The Studio: one page, top to bottom

There is no sidebar and there are no separate pages. The **top bar** holds the three libraries (**Characters**,
**Voices**, **Sounds**); under it the **reel bar** picks the open reel and has **New reel**. Then a 7-step
**progress bar** (it stays at the top while you scroll; click a step to jump to it) and the "Next" strip, which
always says what comes next (`Next: Record line 3 of 11`, `Working: Clean & voice (~40 s left)`). Each step is
a card with a one-line hint; exactly one card is marked **Your turn**, and the page scrolls to it. Finished cards
fold into one row with an **Open** button. Where everything is: [`docs/UI_GUIDE.md`](docs/UI_GUIDE.md).

![Voices](docs/screenshots/studio_voices.png)

**Autopilot** (top right) runs the machine steps by itself: a take is cleaned a second after you record it,
converting starts 15 s after your last take (at once when every line is recorded, or when you press
**Start now**), and the video is made as soon as every line is in character voice. Turning Autopilot off
gives each card its own button instead. It switches on when you press **Lock all voices**, and switches off
again if you unlock a voice it depends on. A failed line is not retried until you change it or press
**Try again**.

| # | Card | What you do | What happens by itself |
|---|---|---|---|
| 0 | **Fix setup** | press **Fix setup** (only shown when a tool, environment or model is missing) | the matching `setup.sh` step runs with a progress bar |
| 1 | **Story** | **Lines:** **Edit lines**, **Paste a script** (`Name: line (direction)`); **AI pack:** **Paste AI pack**, **Import pack file**, **Export for AI**; **Direction notes and reel type** | the script is checked; problems are listed in red |
| 2 | **Cast & voices** | pick a voice per character (My voices first), listen, **Lock voice**; **Voice options** opens library / generate / upload / tweak / whisper / engine; **Add character**; **Lock all voices** | |
| 3 | **Record** | read the line on the teleprompter and record (Space starts and stops the mic); **Previous line** / **Next line**, **Upload a take**, **Edit this line** | the page moves to the next missing line; a take that is silent, clipped, too short/long or noisy asks **Keep this take** or **Record again**; **Undo last take** puts the previous take back |
| 4 | **Clean & voice** | (manual mode) one button; **Listen** to *My take / Cleaned / Character voice* per line, **Redo this line**; **Options**: run by itself, **Redo all lines** (after a tick) | each take is cleaned, then converted into the character's voice |
| 5 | **Sounds** (optional) | **Add sounds to this reel**, **Upload or record a sound** | never blocks the flow; the sounds go into the next video |
| 6 | **Video** | **Beep out words**, **Download video (MP4)** (uncensored and beeped versions), **Cue sheet** for copied sounds, **Check again** (quality checklist); **Options**: make by itself, **Make video again** | the video is made and kept up to date |
| 7 | **Post** | edit caption and hashtags (saved by themselves), **Copy caption + hashtags**, **Reset caption** (asks first) | |

![Record](docs/screenshots/studio_record.png)
![Clean and voice running](docs/screenshots/studio_waiting.png)
![Video](docs/screenshots/studio_video.png)
![Post](docs/screenshots/studio_done.png)

Everything is checked by content, not file dates: change a take, a line's text or style, a voice, the clean
settings or the engine, and only the affected lines are cleaned / converted again and the card says
`Redo 1 changed line` or `Update video (2 lines changed)`.

![A changed line](docs/screenshots/studio_stale.png)

The page also works on a phone-sized window:

![Phone](docs/screenshots/studio_mobile_done.png)

### Clean step

Before conversion every take is cleaned (`workers/clean_audio.py`), into `clean/<episode>/<line>.wav`:

1. noise removal with one of these engines:
   - `iso`: Apple voice isolation via `tools/iso/iso` (its ~56 ms delay is measured by cross-correlation and removed),
   - `dfn`: DeepFilterNet3 (`workers/mlx_enhance.py`, runs in `svara-env` on the GPU),
   - `mossformer2`: MossFormer2 speech enhancement (`starkdmi/MossFormer2-SE-fp16`, runs in `svara-env` on the GPU),
   - `afftdn`: ffmpeg `highpass=70,afftdn=nr=10:nf=-50:tn=1`,
   - `off`;
2. peak normalised to -3 dBFS (at most +12 dB), silence trimmed at both ends (the threshold follows the take's
   own level, so a quiet whisper is kept whole), 44.1 kHz mono 16-bit.

Normal and loud takes are cleaned with `dfn` (DeepFilterNet3, `mlx-community/DeepFilterNet-mlx`, svara-env, GPU
queue), whispers with `mossformer2`, because strong denoisers eat whispers (the bake-off winners). When svara-env or a
model is missing the engine falls back dfn → mossformer2 → iso → afftdn (setup lists both as optional items).
Engine and per-style strengths are in `config.CLEAN_DEFAULTS` (`app/api/config.py`);
`REEL_CLEAN_ENGINE=afftdn ./run.sh` overrides the engine for every style.
Changing them re-cleans and so re-converts the affected lines. Cleaned files are cached (iso is not
deterministic, so a take is never cleaned twice for the same settings).

### Per-style voices

Each spoken line has a style: `normal`, `whisper` or `loud`. Write `style: whisper` on the shot, or let the
direction decide (`whisper`, `whispering`, `fusfusa` → whisper; `shout`, `scream`, `yell`, `loud`, `chilla` →
loud). The rule is `engine.schema.infer_style`, used by the renderer and the app alike. The teleprompter shows the
style, and the renderer uses it too (whispers are quieter and get a secretive look; the mix is normalised to -14 LUFS).

A character can have up to three reference voices: `voices/<id>.wav` (normal), `voices/<id>__whisper.wav` and
`voices/<id>__loud.wav`. A line is converted with the reference of its style, or the normal one when that style
has none (the Cast & voices card marks a style a line needs but the character lacks with `no whisper` / `no loud`).
In **Voice options** you can generate a
style with Svara, upload one, or **Make whisper from normal** (`workers/whisperize.py`, LPC whisperisation).
**Lock** covers all styles of a character.

### Voice library and tweaks

**Voice options → Library** lists ready reference voices (urban, educated Hindi / Hinglish / English: young, professional,
anchor, narrator, calm sage) from `voices/library/`; **Use this voice** makes one the character's voice. Fill the library with
`app-env/bin/python tools/seed_voice_library.py`. **Voice options → Tweak** reshapes a voice (pitch, voice size, warmth,
reverb and presets such as Deeper, Younger, Calm sage, Polished urban): **Save as voice** makes a new reference,
**Apply as effect** colours every converted line of the character (room, hall, temple, phone, radio, ghost, ...).
Details: docs/VOICE_FX.md.

### Voice conversion engines

**Voice options → Engine** picks the converter per character: `seedvc_v1` (default), `seedvc_v1_indic` (only offered when
an Indic fine-tune is in `lab/ckpt/indic/`) and `seedvc_v2`. Quality = diffusion steps (Fast 15, Normal 30, Best 50).

### Sharing the GPU

Seed-VC, Svara, DeepFilterNet and MossFormer2 jobs share one "gpu" queue, so the app never runs two models at once.
If other model jobs run on the same Mac, every gpu job waits for a lock command (the card says `Waiting for the GPU`).
`run.sh` uses `python3 lab/tools/gpu_lock.py` automatically when that file exists; set the variable yourself to use
another command, or to an empty value to turn it off:

```bash
REEL_GPU_LOCK_CMD="python3 $PWD/lab/tools/gpu_lock.py" ./run.sh
```

### Reels, cast and voices

A **reel** is an episode with a domain and a cast. **New reel** (top bar) asks for a title, a domain (School comedy,
Horror, Chanakya, Office friends, or any roster tag), the characters, optional direction notes, the genre and the
language; a domain whose brief has two languages (Chanakya) can make a Hindi + English twin in one go. Then paste
the script or import a pack into it.

- **Cast:** the Cast & voices card lists the speakers, then characters placed in shots, then characters you added
  (**Add character** opens the roster, filtered by domain tag; roles and tags live in `roster/roster.yaml`; the
  **Characters** library in the top bar shows every character, also without a reel).
- **One voice per character, for every reel.** Pick a voice from the row (My voices first, **Browse library** for the
  rest) and press **Lock voice**. A voice another character of the same reel already has is shown "used by X"
  and cannot be picked; the same speaker in a variant or a voice used in other reels only warns. If a change re-converts
  lines in other reels, the Studio asks first; **Unlock voice** asks too, because Autopilot stops in every reel that uses the
  character. The Studio never edits `characters/*.yaml` for voice actions.
- **My voices** is your starred shortlist of the library (the star in the Library tab, or in the **Voices** library
  of the top bar, which also shows who uses each voice).
- **Direction:** each reel has notes (`episodes/<id>.direction.md`), each domain a brief (`directions/<domain>.md`).
  Precedence: reel notes > domain brief > genre preset > the video-direction skill, whose hard rules always hold.
  **Export for AI → Download reel pack (.zip)** downloads a zip with the episode, `BRIEF.md` (cast, notes, brief, rules),
  `EPISODE_FORMAT.md` and the skill, ready for a Claude chat; a pack that comes back with a `direction.md` fills the notes.
- **First-time cast:** after updating, restart `run.sh`, then run `app-env/bin/python tools/seed_cast.py --dry-run` and
  `app-env/bin/python tools/seed_cast.py --api http://127.0.0.1:8765` (adds the two Svara originals to the library,
  writes My voices, gives Bunty, Pappu, Sharma Sir and the Principal their new voices; safe to run again).

Details: docs/CAST_SPEC.md.

### Episode packs

Write scripts outside the app (for example in a Claude chat: paste [`EPISODE_FORMAT.md`](EPISODE_FORMAT.md) and
ask for a pack), then use **Import pack file** on the Story card to upload the zip. Packs are data and media only;
nothing in them is ever executed. Put `style: whisper` / `style: loud` on whispered and shouted lines.

A reel made from a pack has a **From the pack** row on the Story card. **Add pack pictures · N missing** opens
**Pack pictures**: one box per place of the pack ("Abandoned railway waiting room, night"), each picture named in
plain words (Back picture, Front picture), with **Copy image prompt** for an image AI and the upload on the same row.
Until a place has all its pictures its shots use a stand-in place (the box says which shots and which stand-in);
when its last picture is added the shots switch to it by themselves and the video is made again (by itself with
Autopilot, otherwise press **Update video** in step 6). No image AI? **No image AI? Use this place now** in the same
box switches the shots at once and draws the place from simple shapes. **Review pack changes · N** appears only when
the app can now draw parts of the pack it could not draw before (a place waiting for its pictures is never listed
there, so a reel fresh from a pack has nothing to review): it lists each change ("Shots 1-5: the place changes from
Abandoned house to ...") and **Apply these changes** makes them (lines, recordings and voices stay; the video is
made again). Both are optional.

### My sounds

**Sounds** (top bar, and step 5 of the page) keeps your own sound effects for every reel: upload any audio or video
file or a zip, or record a sound played from a phone speaker with the built-in recorder; trim, clean and save it, then
add it to a shot (or write `sfx: [{sound: <id>, at: 1.2}]`). Sounds copied from someone else's video stay out of the
render and are listed as cues to add in Instagram / YouTube. Guide: [`docs/SOUNDS.md`](docs/SOUNDS.md).

## How it fits together

- `engine/`: one data-driven renderer. Episodes (`episodes/*.yaml`), genre presets (`presets/*.yaml`) and
  characters (`characters/*.yaml`) are plain files; a new episode needs no Python. Nothing genre-specific is
  in the engine code. Music and sound effects are synthesised in code or uploaded by you, never copied songs.
- Genre presets shipped: comedy, horror, thriller, drama, romance, motivational, kids. Add your own by
  copying one in `presets/` (or from the app).
- `app/api/`: FastAPI backend: background job queues (`gpu`, `audio`, `render`, `setup`; status, progress, logs in
  `jobs/`), the pipeline state (`GET /api/episodes/{ep}/pipeline`, see [`docs/PIPELINE_API.md`](docs/PIPELINE_API.md)),
  the Autopilot Director, safe uploads (no path traversal, size limits, checked zip entries).
- `app/ui/`: the single Streamlit page (`Home.py` + `studio_ui/`); it only talks to the backend over localhost.
- `workers/`: `make_voice.py` (svara-env), `convert_batch.py` (Seed-VC's venv), `clean_audio.py`,
  `mossformer2_enhance.py` (svara-env) and `whisperize.py`.
- Render from the command line: `app-env/bin/python -m engine.render episodes/part1.yaml converted/part1 videos/part1.mp4 [--no-censor]`
- Architecture notes: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Episode schema: [`EPISODE_FORMAT.md`](EPISODE_FORMAT.md).

## Engine v2 (format 2)

An episode with `format: 2` is drawn by the new pycairo engine at 1080x1920, 30 fps. Format-1 episodes (Part 1,
the old samples) still render exactly as before. Format 2 adds:

- full-body rigged characters;
- shot sizes, angles and camera moves solved per shot;
- eyelines, contact (give, handshake, hug, sit, stand) and acting;
- audio-driven lipsync;
- redrawn locations with colour grades;
- generated sound (stems, ducking, ambience, climax silence);
- data inserts and FX accents.

Every render writes a telemetry sidecar (`<video>.direction.json`). The direction checker turns it into the 14-line
checklist that the Video card shows. The schema, with every key, is in [`EPISODE_FORMAT.md`](EPISODE_FORMAT.md). The
stage-by-stage log is [`docs/ENGINE_V2_LOG.md`](docs/ENGINE_V2_LOG.md).

- **Model sheets**: `characters/sheets/<id>.png` (2400x1560) shows front, 3/4 and side views on one ground line
  with a height ruler, six expressions and the colour swatches for each of the 12 permanent characters:
  - Bunty, Pappu, Sharma Sir, the Principal, Riya and Mummy;
  - the Narrator, Dadi, Chintu and Arjun;
  - Tommy and the Chudail.

  To redraw them, run `app-env/bin/python -m engine.sheets`. Add `--golden` to re-bless the regression goldens after an intended change.
- **Samples**: `samples/v2/*.yaml` holds one short reel per genre, each 10-22 s with the permanent cast:
  - comedy test scene;
  - classroom hook;
  - horror;
  - facts;
  - romance;
  - motivation;
  - kids.

  To render them all, run `app-env/bin/python tools/v2_samples.py [IDS] [--out DIR] [--keys]`. The voices are synthetic and text-driven
  (`engine/synthvoice.py`), so no recordings are needed. The tool renders each sample, runs the checker and writes
  a 4 fps strip, a shot sheet and (with `--keys`) key frames. It exits 1 if any automated checklist line does not
  pass.
- **Check one video**: `app-env/bin/python tools/direction_check.py EPISODE.yaml --video VIDEO.mp4` (no video: a dry run).
- **Shot list text** (skill §14) <-> YAML: `app-env/bin/python tools/shotlist.py export|import`.

Your data stays out of git: `voices/`, `raw/`, `clean/`, `converted/`, `videos/`, `state/`, `jobs/`, venvs, `seed-vc/`,
`tools/iso/iso` and model caches are ignored. Videos are `videos/<episode>/uncensored.mp4` and `videos/<episode>/clean.mp4`
(older `videos/<episode>.mp4` / `<episode>_clean.mp4` files are moved there once).

## Tests

```bash
app-env/bin/python -m pytest tests -q
```

Engine v2 tests are `tests/test_engine_v2_*.py`. `tests/test_engine_v2_samples.py` renders three of the v2 samples
and requires every automated checklist line to pass. Set `REEL_TEST_V2_SAMPLES=all` to render all seven (about 2
minutes).

Covers script parsing, line styles, file naming, job queues, upload/zip safety, pack import, the pipeline states
and the Autopilot timing (with fake clean / Seed-VC workers that speak the real protocol), the Studio page
(Streamlit AppTest against a fake API and the real one), and short renders with synthetic audio.

Browser checks (local only, need Playwright and Chrome): `tests/e2e/smoke_studio.py` (fake API) and
`tests/e2e/real_studio.py` (real API and real workers on a temporary copy of your data: records two takes with
Chrome's fake microphone, then cleans, converts with Seed-VC, renders, plays the video and copies the caption).

## Licences

- **Seed-VC** (https://github.com/Plachtaa/seed-vc) is **GPL-3.0**. It is not included in this repository:
  `setup.sh` clones it (pinned commit) and the app runs it as a separate program.
- **Svara-TTS v1** (`kenpath/svara-tts-v1`, MLX port `mlx-community/svara-tts-v1`) is Apache-2.0.
- **mlx-audio** is MIT. Check the MossFormer2-SE model card before relying on it commercially.
- Check each model's licence and terms before publishing commercially, and only clone voices you have permission to use.

## Old command-line flow

The original scripts still work: `./make.sh part1` (record in the terminal → convert → render with `renderers/part1.py`).
