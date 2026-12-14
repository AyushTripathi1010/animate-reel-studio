# Task: build "Reel Studio", a local web app for making animated story reels in any genre

## Context
I am starting an Instagram channel of animated reels for Indian viewers, in **any genre**: comedy, horror, thriller, drama, romance, motivational, mythology, explainers, kids' stories and more. Comedy is only the first series (Hinglish adult college comedy with swearing, Part 1 exists).

Rules for every genre: fast pacing with a new shot every 2 to 3 seconds, expressive faces and hand gestures, semi-3D cartoon shading, a strong first 3 seconds, a climax or cliffhanger, and stories that can split into Part 1, Part 2 and so on. No on-screen captions by default (allow turning them on per episode). Swearing, tone, colours and sound must follow the chosen genre and never be fixed to comedy. Slow or faceless videos are a failure.

I act out every line myself, then voice conversion turns my recording into a character's voice, keeping my timing and emotion. Svara-TTS is used only once, to create the permanent reference voice of each character. Seed-VC converts my recordings into those voices.

My machine is a MacBook with an M4 chip. Everything runs locally and must be free.

The folder `reel_studio/` (zip attached in this project) is the starting point:
- `setup.sh`: installs Homebrew packages, `svara-env`, and Seed-VC with its own venv
- `make_voices.py`: Svara via `mlx-audio` (model `mlx-community/svara-tts-v1`) writes `voices/<character>.wav`
- `studio.py`: record, convert with `seed-vc/inference.py`, render
- `episodes/part1.txt`: one line per row as `id|dialogue|acting direction`; the id is `NN_character`
- `renderers/part1.py <audio_dir> <out.mp4>`: pycairo + ffmpeg, 720x1280, 24 fps. It maps converted WAVs in file-name order to speaking shots, and drives mouth movement from loudness

The package was only tested with stand-in voices and a fake converter. Mac setup, Svara and Seed-VC have NOT been run. Verify them first.

## Step 1: prove the pipeline (before any UI)
1. Unzip if needed, read all files, run `bash setup.sh`, fix errors.
2. Check the real current APIs and flags of `mlx-audio` and Seed-VC in the installed code. Do not assume.
3. Create the voices, convert one test recording, render Part 1. Tell me what failed and what you changed.

## Step 2: the web app
Stack: Streamlit for the UI, FastAPI for the backend. Streamlit calls FastAPI over localhost. Long jobs (voice creation, conversion, rendering) run in background tasks with job status, progress and readable error logs. Keep the models in separate venvs as now, and give the app its own venv. One command (`./run.sh`) starts both servers and opens the browser. Bind to 127.0.0.1 only.

UI: clean, friendly, step-by-step, usable by someone who never opens a terminal after install.
1. **Setup status:** shows which tools, models and voices are ready, with buttons to fix what is missing.
2. **Characters:** create, preview and regenerate each voice; choose the Svara speaker; or upload my own reference WAV (note that I must have permission to use it). Lock a voice once I like it.
3. **Episodes:** pick a genre preset, language (Hindi, Hinglish, English) and target length; create, edit, duplicate and delete episodes; edit lines (character, dialogue, acting direction, order); import and export a script file.
4. **Record:** one card per line. Record in the browser (`st.audio_input`) or upload a file (wav, m4a, mp3, or a zip of files named by line id). Play, retake, show which lines are missing, warn on silent or clipped audio.
5. **Convert:** convert all or selected lines, compare original with converted, redo any line. Skip unchanged lines.
6. **Render:** make the video, preview it, download the MP4.
7. **Publish kit:** editable Instagram caption and hashtags per episode with a copy button. Do not auto-post.
8. **Beep option:** let me mark words or time ranges per line to beep, and export both clean and uncensored versions.

## Step 3: data-driven renderer
Refactor `renderers/part1.py` into one reusable engine so a new episode needs no new Python code. Nothing genre-specific may be hard-coded in the engine. A genre preset (a config file, user editable) sets the colour palette, lighting, backgrounds, music bed, sound effects, pacing, transitions, voice emotion hints and caption style. Ship presets for comedy, horror, thriller, drama, romance, motivational and kids, and let me create new ones. The character creator must build varied people (age, gender, face shape, skin tone, hair, clothes, accessories) plus simple animals and creatures, and keep each one consistent across episodes. Extend voices beyond the four current ones, including female and narrator voices, and allow any number of characters per episode. Each line or silent shot in the episode (YAML or JSON) picks a shot type (close-up, two-shot, phone screen, reaction, doorway, face-off), background, characters, mood, gesture and camera move. The UI offers these as dropdowns with a single-frame preview. Keep the existing drawing code and make Part 1 look the same as now. Prove the engine works beyond comedy by rendering a short horror sample and a short motivational sample. Music and sound effects must be generated in code or uploaded by me, never copied songs.

## Quality and safety
- Tests for script parsing, file naming, job status and a short render with synthetic audio.
- Handle file names and uploads safely (no path traversal, size limits, check zip entries).
- A clear README with screenshots of each step.

## GitHub
- Initialise git, add a `.gitignore` covering venvs, `seed-vc/`, model caches, `voices/`, `raw/`, `converted/`, `videos/` and any secrets.
- Do not copy Seed-VC into the repo; setup clones it. Check its licence and mention it in the README.
- Create a **private** GitHub repo named `reel-studio` using `gh` and push. If I am not logged in, stop and tell me to run `gh auth login`.
- Before pushing, show me the list of files to be committed.

## How to work
Make a short plan first, then build in the order above and commit after each working step. Test each step by actually running it. Ask me only when you truly need a decision or a permission. At the end, tell me what works, what was not tested, and how to start the app.

## Episode packs (the app needs no LLM or API key)
Scripts are written outside the app, usually in a Claude chat. The app must make the final video from them on its own.
- **Import episode pack:** upload a zip containing the episode YAML or JSON (lines, shots, characters, genre) and optional images, music and pre-recorded audio named by line id. Validate it and show clear errors.
- Packs contain data and media only. Never execute code from an uploaded pack.
- After import I record or upload the voices, and the app converts, lip syncs and renders. Do not rely on adding audio to a ready-made video, because mouth movement and shot length depend on the audio.
- Write `EPISODE_FORMAT.md`: the full schema, every allowed shot, character, background, mood and genre value, and one complete example. I will paste it into a Claude chat so that new packs match the app. Keep it updated when the engine changes.

## Direction skill
`SKILL.md` (video-direction) is attached. Copy it to `.claude/skills/video-direction/SKILL.md` and follow it for the renderer, shot types and episode format. It overrides the earlier "semi-3D" wording: use **2D flat animation only**. The engine needs full-body characters, walking, eye lines, hand contact and object passing, layered locations with background life, and camera moves and transitions from the skill. Build and test these one at a time. You may use Remotion for the renderer if it does this better than pycairo; check its licence and tell me why before switching.
