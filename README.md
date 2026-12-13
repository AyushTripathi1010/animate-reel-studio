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

You can re-run any single step later: `bash setup.sh app|svara|svara-model|seedvc|seedvc-models|voices`.
The app's **Setup** page runs these for you with a button.

## Start

```bash
./run.sh
```

This starts the backend (http://127.0.0.1:8765) and the UI (http://127.0.0.1:8501) and opens your browser.
Both listen on 127.0.0.1 only. Press Ctrl+C in that Terminal window to stop. From here on you never need the terminal.

## Step by step

### 1. Setup
Shows which tools, environments, models and voices are ready. Anything missing has a **Fix** button.

![Setup](docs/screenshots/setup.png)

### 2. Characters
Create, preview and regenerate character voices with any Svara speaker (38 voices: Hindi, Bhojpuri,
Marathi, English (Indian) and more, male and female), or upload your own reference WAV
(**only use a voice you have permission to use**). Lock a voice once you like it so it never changes.
Build the look: age, gender, face shape, skin tone, hair, clothes, accessories, or an animal/creature.

![Characters](docs/screenshots/characters.png)

### 3. Episodes
Pick a genre preset, language (Hindi, Hinglish, English) and target length. Create, edit, duplicate,
delete, import and export episodes. Each line is one shot: character, dialogue, acting direction, shot type,
background, who is on screen, mood, gesture, camera move and transition, all from dropdowns, with a
single-frame preview.

![Episodes](docs/screenshots/episodes.png)
![Edit lines](docs/screenshots/episodes_edit.png)

**Episode packs:** write scripts outside the app (for example in a Claude chat: paste
[`EPISODE_FORMAT.md`](EPISODE_FORMAT.md) and ask for a pack), then use **Import → Episode pack** to upload
the zip. Packs are data and media only; nothing in them is ever executed.

### 4. Record
One card per line with the dialogue, acting direction and genre voice hints. Record in the browser or
upload a file (wav, m4a, mp3), or a zip of files named by line id (`01_bunty.wav`). Shows missing lines and
warns about silent or clipped takes.

![Record](docs/screenshots/record.png)

### 5. Convert
Converts all or selected lines into the character voices (Seed-VC models load once per batch).
Unchanged lines are skipped. Compare original and converted audio side by side and redo any line.

![Convert](docs/screenshots/convert.png)

### 6. Render
Makes the video (clean and/or uncensored), shows progress, plays it and lets you download the MP4.
Mouth movement and shot lengths come from your audio, so always render from recordings, never by
putting audio on top of a finished video.

![Render](docs/screenshots/render.png)

### 7. Publish kit
Editable Instagram caption and hashtags per episode (defaults come from the genre) with a copy button.
Nothing is posted automatically.

![Publish](docs/screenshots/publish.png)

### 8. Beep
Mark words or exact time ranges per line to beep. Render exports a **clean** (beeped) and an
**uncensored** version. Word positions are estimated from the text; time ranges are exact.

![Beep](docs/screenshots/beep.png)

## How it fits together

- `engine/`: one data-driven renderer. Episodes (`episodes/*.yaml`), genre presets (`presets/*.yaml`) and
  characters (`characters/*.yaml`) are plain files; a new episode needs no Python. Nothing genre-specific is
  in the engine code. Music and sound effects are synthesised in code or uploaded by you, never copied songs.
- Genre presets shipped: comedy, horror, thriller, drama, romance, motivational, kids. Add your own by
  copying one in `presets/` (or from the app).
- `app/api/`: FastAPI backend with background jobs (status, progress, logs in `jobs/`), safe uploads
  (no path traversal, size limits, checked zip entries).
- `app/ui/`: Streamlit pages; they only talk to the backend over localhost.
- `workers/`: `make_voice.py` (runs in `svara-env`) and `convert_batch.py` (runs in Seed-VC's venv).
- Render from the command line: `app-env/bin/python -m engine.render episodes/part1.yaml converted/part1 videos/part1.mp4 [--no-censor]`
- Architecture notes: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md). Episode schema: [`EPISODE_FORMAT.md`](EPISODE_FORMAT.md).

Your data stays out of git: `voices/`, `raw/`, `converted/`, `videos/`, `jobs/`, venvs, `seed-vc/` and model caches are ignored.

## Tests

```bash
app-env/bin/python -m pytest tests -q
```

Covers script parsing, file naming, job status, upload/zip safety, pack import, and short renders with synthetic audio.

## Licences

- **Seed-VC** (https://github.com/Plachtaa/seed-vc) is **GPL-3.0**. It is not included in this repository:
  `setup.sh` clones it (pinned commit) and the app runs it as a separate program.
- **Svara-TTS v1** (`kenpath/svara-tts-v1`, MLX port `mlx-community/svara-tts-v1`) is Apache-2.0.
- **mlx-audio** is MIT.
- Check each model's licence and terms before publishing commercially, and only clone voices you have permission to use.

## Old command-line flow

The original scripts still work: `./make.sh part1` (record in the terminal → convert → render with `renderers/part1.py`).
