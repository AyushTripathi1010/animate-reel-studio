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

There is no sidebar and there are no separate pages. Each step is a card; the cards flow down the page joined
by arrows. Exactly one card is marked **Your turn**, the strip at the top always says what comes next
(`Next: Record line 3 of 11`, `Working: cleaning + converting (~40 s)`, `Next: Download and post`), and the page
scrolls to that card. Finished cards fold into one row with an **Edit** button.

![Voices](docs/screenshots/studio_voices.png)

**Autopilot** (top right) runs the machine steps by itself: a take is cleaned a second after you record it,
converting starts 15 s after your last take (at once when every line is recorded, or when you press
**Start now**), and the video is made as soon as every line is in character voice. Turning Autopilot off
gives each card its own button instead. It switches on when you press **Lock all voices**, and switches off
again if you unlock a voice it depends on. A failed line is not retried until you change it or press
**Try again**.

| # | Card | What you do | What happens by itself |
|---|---|---|---|
| 0 | **Fix setup** | press **Fix it** (only shown when a tool, environment or model is missing) | the matching `setup.sh` step runs with a progress bar |
| 1 | **Episode** | pick an episode at the top; **Edit lines**, **Paste script** (`Name: line (direction)`), **Import pack** | the script is checked; problems are listed in red |
| 2 | **Voices** | listen, **Change** (generate with Svara, upload, make a whisper voice, pick the engine), **Lock all voices** | |
| 3 | **Record** | read the line on the teleprompter and record (Space starts and stops the mic) | the page moves to the next missing line; a take that is silent, clipped, too short/long or noisy asks **Keep** or **Redo**; **Undo** puts the previous take back |
| 4 | **Clean & voice** | (manual mode) one button; listen to *Mine / Cleaned / Character* per line, **Redo** a line | each take is cleaned, then converted into the character's voice |
| 5 | **Video** | **Beep words**, **Download MP4** (uncensored and clean) | the video is made and kept up to date |
| 6 | **Post** | edit caption and hashtags, **Copy caption + hashtags** | |

![Record](docs/screenshots/studio_record.png)
![Clean and voice running](docs/screenshots/studio_waiting.png)
![Video](docs/screenshots/studio_video.png)
![Post](docs/screenshots/studio_done.png)

Everything is checked by content, not file dates: change a take, a line's text or style, a voice, the clean
settings or the engine, and only the affected lines are cleaned / converted again and the card says
`Redo 1 changed line` or `Update the video (2 lines changed)`.

![A changed line](docs/screenshots/studio_stale.png)

The page also works on a phone-sized window:

![Phone](docs/screenshots/studio_mobile_done.png)

### Clean step

Before conversion every take is cleaned (`workers/clean_audio.py`), into `clean/<episode>/<line>.wav`:

1. noise removal with one of these engines:
   - `iso`: Apple voice isolation via `tools/iso/iso` (its ~56 ms delay is measured by cross-correlation and removed),
   - `mossformer2`: MossFormer2 speech enhancement (`starkdmi/MossFormer2-SE-fp16`, runs in `svara-env` on the GPU),
   - `afftdn`: ffmpeg `highpass=70,afftdn=nr=10:nf=-50:tn=1`,
   - `off`;
2. peak normalised to -3 dBFS (at most +12 dB), silence trimmed at both ends (the threshold follows the take's
   own level, so a quiet whisper is kept whole), 44.1 kHz mono 16-bit.

Whispered lines get a gentler setting (iso mix 70 %, afftdn `nr=6`), because strong denoisers eat whispers.
The default engine is `iso` when `tools/iso/iso` is built, else `afftdn`. Engine and per-style strengths are
in `config.CLEAN_DEFAULTS` (`app/api/config.py`); `REEL_CLEAN_ENGINE=afftdn ./run.sh` overrides the engine.
Changing them re-cleans and so re-converts the affected lines. Cleaned files are cached (iso is not
deterministic, so a take is never cleaned twice for the same settings).

### Per-style voices

Each spoken line has a style: `normal`, `whisper` or `loud`. Write `style: whisper` on the shot, or let the
direction decide (`whisper`, `whispering`, `fusfusa` → whisper; `shout`, `scream`, `yell`, `loud`, `chilla` →
loud). The rule is `engine.schema.infer_style`, used by the renderer and the app alike. The teleprompter shows the
style, and the renderer uses it too (whispers are quieter and get a secretive look; the mix is normalised to -14 LUFS).

A character can have up to three reference voices: `voices/<id>.wav` (normal), `voices/<id>__whisper.wav` and
`voices/<id>__loud.wav`. A line is converted with the reference of its style, or the normal one when that style
has none (the Voices card marks missing styles a line needs with `whisper?`). In **Change** you can generate a
style with Svara, upload one, or **Make whisper from normal** (`workers/whisperize.py`, LPC whisperisation).
**Lock** covers all styles of a character.

### Voice library and tweaks

**Change → Library** lists ready reference voices (urban, educated Hindi / Hinglish / English: young, professional,
anchor, narrator, calm sage) from `voices/library/`; **Use** makes one the character's voice. Fill the library with
`app-env/bin/python tools/seed_voice_library.py`. **Change → Tweak** reshapes a voice (pitch, voice size, warmth,
reverb and presets such as Deeper, Younger, Calm sage, Polished urban): **Save as voice** makes a new reference,
**Apply as effect** colours every converted line of the character (room, hall, temple, phone, radio, ghost, ...).
Details: docs/VOICE_FX.md.

### Voice conversion engines

**Change → Engine** picks the converter per character: `seedvc_v1` (default), `seedvc_v1_indic` (only offered when
an Indic fine-tune is in `lab/ckpt/indic/`) and `seedvc_v2`. Quality = diffusion steps (Fast 15, Normal 30, Best 50).

### Sharing the GPU

Seed-VC, Svara and MossFormer2 jobs share one "gpu" queue, so the app never runs two models at once. If other
model jobs run on the same Mac, start the app with a lock command and every gpu job waits for it (the card says
`Waiting for the GPU`):

```bash
REEL_GPU_LOCK_CMD="python3 $PWD/lab/tools/gpu_lock.py" ./run.sh
```

### Episode packs

Write scripts outside the app (for example in a Claude chat: paste [`EPISODE_FORMAT.md`](EPISODE_FORMAT.md) and
ask for a pack), then use **Import pack** on the Episode card to upload the zip. Packs are data and media only;
nothing in them is ever executed. Put `style: whisper` / `style: loud` on whispered and shouted lines.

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

Your data stays out of git: `voices/`, `raw/`, `clean/`, `converted/`, `videos/`, `state/`, `jobs/`, venvs, `seed-vc/`,
`tools/iso/iso` and model caches are ignored. Videos are `videos/<episode>/uncensored.mp4` and `videos/<episode>/clean.mp4`
(older `videos/<episode>.mp4` / `<episode>_clean.mp4` files are moved there once).

## Tests

```bash
app-env/bin/python -m pytest tests -q
```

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
