# Reel Studio architecture

Everything runs locally on an Apple Silicon Mac. Three separate Python environments, all made with `uv`:

| venv | Python | Used for |
|---|---|---|
| `app-env/` | 3.11 | FastAPI backend, Streamlit UI, the render engine (`engine/`), tests |
| `svara-env/` | 3.11 | Svara-TTS via `mlx-audio` (voice creation only) |
| `seed-vc/.venv` | 3.10 | Seed-VC voice conversion (torch 2.8 pinned: torchaudio >= 2.9 needs torchcodec to save) |

The app never imports `mlx_audio` or `torch`. It runs the model workers as subprocesses with their own venv Python.

## Folder layout

```
reel_studio/
  run.sh                 starts API (127.0.0.1:8765) + UI (127.0.0.1:8501), opens browser
  setup.sh               one-time install (brew, uv venvs, seed-vc clone, models, tools/iso/iso)
  engine/                data-driven renderer (pure: pycairo + numpy + pyyaml, no web code)
  app/api/               FastAPI backend (jobs, pipeline state, Director, storage, uploads, packs)
  app/ui/                Streamlit UI: one page, Home.py + studio_ui/ (talks to the API only over HTTP)
  workers/               programs run as subprocesses (make_voice, convert_batch, clean_audio,
                         mlx_enhance (DeepFilterNet3 / MossFormer2, svara-env), whisperize)
  tools/iso/iso.swift    Apple voice isolation as a CLI (setup.sh iso builds tools/iso/iso, gitignored)
  presets/<genre>.yaml   genre presets (user editable, user can add more)
  characters/<id>.yaml   character definitions (look + default voice settings); read-only for the Studio
  episodes/<id>.yaml     episodes / reels (shots + lines)
  episodes/<id>.reel.yaml       reel sidecar: domain + extras (characters added by hand)   (tracked)
  episodes/<id>.direction.md    the reel's direction notes, at most 32 KB                (tracked)
  roster/roster.yaml     character roles + domain tags (app-writable, tracked: edits show as git diffs)
  directions/<domain>.md domain briefs (front matter label/genre/languages; _TEMPLATE.md); read-only in the app
  tools/seed_cast.py     idempotent seeding of the cast voices (writes only voices/**)
  samples/               shipped sample episodes (format 1: horror, motivational; format 2: v2_*.yaml)
  samples/v2/            engine v2 sample reels, one per genre (tools/v2_samples.py renders + checks them)
  locations/<id>.yaml    engine v2 location library (layers, set pieces, grade, ambience)
  characters/sheets/     engine v2 model sheets (python -m engine.sheets)
  assets/                user uploaded music / sfx / images (gitignored: assets/user/)
  sounds/                My sounds (gitignored user data): index.json (+ .bak), files/<id>.wav (the edited sound,
                         48 kHz mono 24-bit), source/<id>.wav (the decoded original, for re-editing), trash/
  jobs/sound_drafts/     imported / recorded sounds not saved yet (48 h); jobs/sound_cache/ (peaks, built-ins)
  voices/<char>.wav      reference voice, normal style          (gitignored)
  voices/<char>__whisper.wav, voices/<char>__loud.wav   optional per-style references
  voices/<char>.json     voice meta: lock, engine + opts, per-style source, line effect fx (docs/VOICE_FX.md)
  voices/library/        voice library: library.json + <id>.wav (tools/seed_voice_library.py, tools/seed_cast.py)
  voices/_my_voices.json My voices: starred library ids in display order (gitignored)
  voices/_cast_seed.json what tools/seed_cast.py already did (gitignored)
  raw/<episode>/<line_id>.wav        my recordings (raw/<episode>/.prev/ = previous take, for Undo)
  clean/<episode>/<line_id>.wav+.json   cleaned takes + their fingerprint     (gitignored)
  converted/<episode>/<line_id>.wav+.json  Seed-VC output (+ line effect) + its fingerprint  (gitignored)
  converted/<episode>/.dry/<line_id>.wav+.json  Seed-VC output before the line effect (effect-only redo)
  videos/<episode>/uncensored.mp4, clean.mp4, render.json   renders          (gitignored)
  state/studio.json      last episode, Autopilot per episode, pauses, failure memo (gitignored)
  jobs/                  job logs + status json                 (gitignored)
  tests/                 pytest suite; tests/e2e/ browser checks (local only)
```

Set `REEL_STUDIO_ROOT` to run the API on another data folder (tests and the e2e run use a temporary copy). Code,
venvs and workers are always taken from the checkout (`config.PROJECT_DIR`).

## Episode file (YAML or JSON) — summary

Full spec lives in `EPISODE_FORMAT.md` (owned by the engine).

```yaml
format: 1
id: part1                 # slug [a-z0-9_-], also the folder name for raw/converted
title: "Class Group Disaster"
series: "College Comedy"
part: 1
genre: comedy             # name of presets/<genre>.yaml
language: hinglish        # hindi | hinglish | english
target_seconds: 35
captions: false
characters: [bunty, pappu, sir, principal]   # ids of characters/<id>.yaml
shots:
  - id: 01_bunty          # spoken line: ^\d{2,3}_[a-z0-9_]+$ ; audio file = <id>.wav ; suffix after first "_" = speaker
    speaker: bunty        # null / missing => silent shot
    dialogue: "Bhenchod, delete kar usko!"
    direction: "Panicked, very fast"
    style: normal         # normal | whisper | loud; optional, inferred from direction (schema.infer_style)
    type: close-up        # close-up | two-shot | phone-screen | reaction | doorway | face-off | group | wide
    background: burst     # named background from engine
    cast:                 # who is on screen (defaults to [speaker])
      - {who: bunty, mood: scared, gesture: hands-up}
    camera: push-in       # static | push-in | pull-out | pan-left | pan-right | shake | zoom-punch
    transition: cut       # optional, preset default otherwise
    min_seconds: 2.0
    lead_in: 0.15
    sfx: [{name: thud, at: 0.0}]
    beep: [{word: "Bhenchod"}, {start: 0.0, end: 0.5}]
  - id: 07_silent         # silent shot: no speaker, no audio file
    type: reaction
    min_seconds: 2.3
```

## Engine public API (contract used by the app)

```python
from engine import schema, render, characters, presets

schema.OPTIONS                     # dict[str, list[str]]: shot_types, backgrounds, moods, gestures,
                                   # cameras, transitions, genres, languages, sfx, kinds, ... (for UI dropdowns)
schema.load_episode(path) -> dict  # YAML or JSON, normalised, defaults filled; raises schema.EpisodeError
schema.validate_episode(data: dict, root: Path | None = None) -> list[str]   # human-readable errors, [] if OK
schema.dump_episode(data, path)    # writes YAML
schema.line_ids(data) -> list[str] # ids of spoken shots, in order
schema.infer_style(shot) -> str    # normal | whisper | loud (explicit `style`, else from `direction`);
                                   # the ONE style rule: app/api/styles.py delegates to it
schema.line_styles(data) -> dict   # {line_id: style}

presets.list_presets() -> list[str]; presets.load_preset(name) -> dict; presets.save_preset(name, data)
characters.list_characters() -> list[str]; characters.load_character(id) -> dict; characters.save_character(d)
characters.render_character_png(char: dict, out_png, mood="idle")

render.render_episode(episode: dict | path, audio_dir, out_mp4, *, censor: bool = True,
                      progress: Callable[[float, str], None] | None = None, root: Path = ROOT) -> dict
      # audio_dir/<line_id>.wav matched BY LINE ID (never by file order); missing audio -> error listing ids
      # censor=True applies beep ranges; False = uncensored
      # levels=True (default): per-style gain (whisper quieter, loud soft-limited) + loudness to -14 LUFS
render.render_shot_preview(episode: dict, shot_index: int, out_png, t: float | None = None, root=ROOT)
      # single frame, no audio needed (fake mouth level)
python -m engine.render EPISODE.yaml AUDIO_DIR OUT.mp4 [--no-censor]       # CLI
```

## Engine v2 (format 2)

`format: 2` episodes take the v2 path in `render.render_episode`. Format 1 is unchanged and kept by the legacy
SSIM gate (`tools/golden.py check`, SSIM >= 0.99). The stage-by-stage log, with gates and known issues, is
`docs/ENGINE_V2_LOG.md`.

The engine runs these stages for each frame:

1. **Staging.** `shots.resolve_cast` -> `stage2.place_cast` places the cast in the world with positions, rows,
   walks (`walk.py`), eyelines and turns (`eyeline.py`), contact actions (`contact.py`: give, handshake, hug, sit,
   stand, held items) and acting (`acting.py`: mood blends, react waves, holds).
2. **Rig.** `rig.py` builds full-body characters from `characters/<id>.yaml` (`v2:` block). It poses them with
   gestures, hand kinds, held items and audio visemes (`lipsync.py`), then draws them flat (`flat.py`).
3. **Camera.** `framing.py` solves each shot once, from rest measures of the cast sampled over the shot,
   including the lean of a sit / stand. The solve covers the size band, angle, camera height and horizon, the
   lens (dolly or zoom), the platform safe box for faces and held objects, and set-line tangents.
   `camera.py` adds the moves (push, pan, track, punch, shake) and `transitions.py` the cuts. `topview.py`
   handles `angle: top`.
4. **World.** `locations.py` + `bg2.py` + `pieces.py` draw the redrawn location layers, set pieces, background
   life and colour grade. The art is all original and flat.
5. **Extras.** `inserts.py` (data cards, native or Manim), `physics.py` (baked props), `fx.py` (accents).
6. **Sound.** `sound.py` builds the stems (voice, music, ambience, sfx, foley), ducking, climax silence and the
   beat grid, then mixes to -14 LUFS.
7. **Telemetry.** `telemetry.py` and `textlog.py` write `<video>.direction.json`: per-frame boxes for faces,
   hands, held objects and texts, plus the camera, mouths, moods and the audio events. The picture, the telemetry
   and the matte come from one layer list.

Gates read the telemetry, never the pixels alone:

- `direction_check.py` gives the skill §17 checklist (14 lines). It uses `*_gate.py` for the rig, eyeline, contact,
  acting, lipsync, camera, location, sound and extras. Thresholds live in `DEFAULT_DIRECTION` and in
  `presets/<genre>.yaml` `direction:`.
- `shotlist.py` converts skill §14 text <-> YAML.
- `synthvoice.py` is a deterministic, text-driven synthetic voice (formant vowels, closures, hiss, pauses at
  punctuation, stressed CAPS / "!" words). Tests and `tools/v2_samples.py` use it to render samples without
  recordings. It is not a TTS: it only gives the lipsync and sound gates realistic audio structure.

Genre values live in `presets/<genre>.yaml`. Locations live in `locations/<id>.yaml` and characters in
`characters/<id>.yaml`. The engine code holds none of them.

## Backend (FastAPI, 127.0.0.1:8765)

- **Jobs** (`jobs.py`): one worker thread per queue: `gpu` (Svara voice, Seed-VC convert, DeepFilterNet / MossFormer2
  clean: never two models at once), `audio` (clean with iso / afftdn, whisperize), `render`, `setup`. `jobs/<job_id>.json` (status
  queued|running|done|failed|cancelled, progress 0..1, plain-language message, created/updated) + `jobs/<job_id>.log`.
  Survives restart as read-only history (interrupted jobs are marked). Workers run in their own process group;
  the job file records its pid (`pgid`), the API kills every worker group on exit (`JobManager.shutdown()`), and a
  restart kills a worker a crash left behind, so two model jobs never run side by side. Subprocesses of gpu jobs
  are wrapped in `config.GPU_LOCK_CMD` (env `REEL_GPU_LOCK_CMD`, e.g. `python3 lab/tools/gpu_lock.py`; relative
  paths are resolved against the project folder) when set; time spent waiting for that lock does not count toward
  the job's timeout.
- **Pipeline state** (`pipeline.py`, `records.py`): every cleaned / converted / rendered file has a JSON record with
  the fingerprint of its inputs (take sha1, clean settings, reference voice sha1 of the style actually used, engine +
  opts, line text for renders). A line is `fresh` only when its record matches; mtimes are never trusted.
  `GET /api/episodes/{ep}/pipeline` returns every card's state, the one `next` step and the Autopilot status in one
  call; the exact JSON is in [`PIPELINE_API.md`](PIPELINE_API.md).
- **Director** (`director.py`): a background thread (`REEL_DIRECTOR=0` disables it; tests call `tick(now)`) that,
  per episode with Autopilot on, submits: clean for takes at least 1 s old; convert 15 s after the last take, at once
  when all lines are recorded, or on Start now, but only after pending cleans so one Seed-VC job gets the whole batch;
  render 3 s after everything is fresh. Failed lines are remembered by input fingerprint and not retried until their
  inputs change or Try again is pressed. Stop pauses a stage until Resume: it waits for the cancelled jobs to end
  before taking the pause fingerprint, and a result a worker reports after the cancel is ignored. Manual starts
  (`/pipeline/run`, `/retry`) are refused (409) while a blocker stands (unlocked voice, script errors, setup).
- **Inputs are snapshots**: a clean / convert job copies each take (and reference voice) into its own folder when it
  starts and checks the sha1 against the plan; changed items are dropped and planned again. The worker reads the
  copies, so the record written on `OK` always names the audio that was actually processed. The old record of a file
  is invalidated as soon as the worker starts that item (a kill before `OK` leaves it stale, never wrongly fresh).
- **Clean job**: `app-env/bin/python workers/clean_audio.py items.json [--iso tools/iso/iso] [--svara-python ...]`;
  settings per style from `config.CLEAN_DEFAULTS` (normal/loud `dfn`, whisper `mossformer2`, with fallbacks;
  `REEL_CLEAN_ENGINE` overrides every style).
- **Voice job**: `svara-env/bin/python workers/make_voice.py --speaker "Hindi (Female)" --text ... --out ...`
  (per style); **whisperize**: `workers/whisperize.py` makes `<id>__whisper.wav` from the normal voice.
- **Convert job** (`vc_engines.py`): `seed-vc/.venv/bin/python workers/convert_batch.py items.json` (cwd `seed-vc/`)
  loads the models once and converts a list of (cleaned take, per-item target voice, dest). Engines: `seedvc_v1`,
  `seedvc_v1_indic` (`--checkpoint/--config` from `lab/ckpt/indic/`), `seedvc_v2` (`--model v2`).
- **Render job**: `engine.render.render_episode` for each wanted variant (`uncensored`, plus `clean` when any line
  has beeps) into `videos/<ep>/`; refused when a line's audio is not fresh.
- **Local only**: the API listens on 127.0.0.1, answers only requests whose Host is `127.0.0.1` / `localhost` / `[::1]`
  (DNS rebinding) and refuses state-changing requests a web page sends from any other origin (403).
- **Uploads**: safe slugs only, size limits, zip entries checked (no absolute paths, no `..`, no symlinks, max entries,
  max total uncompressed size, allowed extensions only). Audio normalised to 44.1 kHz mono WAV via ffmpeg; a new take
  keeps the previous one for Undo and gets quality warnings (silent, clipped, too short/long, noisy).
- **My sounds** (docs/SOUNDS.md, design in docs/SOUND_LIBRARY_SPEC.md):

  | Module | Role |
  |---|---|
  | `engine/soundlib.py` | the library (pure engine): index read/write (atomic, `.bak`, fcntl lock), ids, categories and their loudness targets, licences and the bake rule (`yes` / `never` = cue only), built-in ids (`builtin.<genre>.<name>`), `sfx_audio` (used by both renderers), DSP (trim, fades, noise reduction, normalise), cue sheet and credits text |
  | `app/api/sound_import.py` | safe decoding of any upload: ffprobe / ffmpeg as argv subprocesses with `-protocol_whitelist file,pipe`, demuxer / decoder allow-lists, CPU / file-size rlimits, a timeout that kills the process group, size and duration limits |
  | `app/api/sounds.py` | drafts (`jobs/sound_drafts/`), save, library list / patch / re-edit / delete (trash, restore), usage scan of the episodes, peaks, episode sfx edits (with `expect`), cues |
  | `app/api/sounds_api.py` | the `/api/sounds*`, `/api/episodes/{ep}/sfx`, `/shots/{id}/sfx` and `/cues` routes (PIPELINE_API.md) |
  | `app/ui/studio_ui/dialogs_sound.py`, `recorder.py` | the Sounds dialog and the browser recorder (voice processing off, 48 kHz) |

  Render: `sfx: [{sound: <id>, at, gain_db}]` resolves in `soundlib.sfx_audio`; a `bake: never` sound is not mixed:
  the beds duck at its time and the render writes `<video>.cues.txt` (and `<video>.credits.txt` for CC BY /
  ZapSplat). The render fingerprint gains `sounds_sha` (None for reels without library sounds). Speech cleanup of a
  draft runs DeepFilterNet on the gpu queue (`tasks.sound_cleanup_job`).
- **Episode packs**: zip with one episode .yaml/.json, optional `characters/*.yaml`, `audio/<line_id>.(wav|m4a|mp3)`,
  `music/`, `sfx/`, `images/`. Data only, never executed.

- **Reels and cast** (`reels.py`, `cast.py`, docs/CAST_SPEC.md): a reel's cast is derived, never stored: speakers (always
  listed), then characters placed in shots, then the sidecar's extras. The episode's own `characters:` list is ignored.
  **One global voice per character** (`voices/<cid>.wav`); "Lock" (the **Lock voice** button) means locked for all reels. A voice is identified by its
  library id or file sha1 and a persona; two characters that share any reel may not share a voice (409), the same persona
  or a shared voice across reels only warns. `GET /api/voice-library?for=` gives the picker the same status the API checks.
- **The Studio never writes `characters/`.** Voice actions never write `characters/`: `voices/<cid>.json` holds the lock,
  speaker and engine (its `locked` wins over the yaml's `voice.locked`, which is only a default for a voice never touched
  here). Roster roles and tags live in `roster/roster.yaml`.
- **Directions**: briefs (`directions/*.md`) and reel notes steer whoever writes the shot list (the exported pack's
  `BRIEF.md` carries them); the engine does not read them. Precedence: reel notes > domain brief > genre preset > the
  video-direction skill, whose hard rules always hold.
- **Clean engines**: normal/loud default to DeepFilterNet3 (`dfn`), whisper to MossFormer2, both on the gpu queue through
  `workers/mlx_enhance.py` in svara-env; availability is probed once per process (`pipeline.ml_cleaners()`), with the
  fallback dfn → mossformer2 → iso → afftdn.
- **API version**: `GET /api/health` returns `api_version` (`config.API_VERSION`); the UI shows "Engine room updated ·
  restart run.sh" when the running API is older than the page.

## UI (Streamlit, 127.0.0.1:8501)

One page (`app/ui/Home.py` → `studio_ui/page.py`), no sidebar. Each run makes one `GET .../pipeline` call; cards
(`sec_setup`, `sec_episode`, `sec_voices`, `sec_record`, `sec_process`, `sec_render`, `sec_post`) draw themselves from
their section, joined by arrows (`flow.py`). Cards that change by themselves (Clean & voice, Video, the Next strip,
voice tiles while a voice is made) are `st.fragment(run_every=1.5)` that poll `?lite=1` and rerun the page when a
state changes, except while you are recording or a dialog is open. The top bar has the reel switcher ("Title · Domain"),
**New reel** and **Sounds** (`dialogs_sound.py`: Library, Add sounds with upload and the recorder, This reel). Dialogs (`dialogs.py`): Edit lines, Paste a script (into the current reel), Import pack file (into the current reel), Fix line, Voice
(library with My voices first / generate / upload / tweak / whisper from normal / engine); `dialogs_cast.py`: New reel,
Characters (roster), voice change confirm, unlock confirm. A dialog never opens another dialog. The UI never infers line
styles itself: it shows the API's `style` and only writes `style` when you change it.
