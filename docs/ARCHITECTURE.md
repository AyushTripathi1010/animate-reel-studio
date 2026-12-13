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
  setup.sh               one-time install (brew, uv venvs, seed-vc clone)
  engine/                data-driven renderer (pure: pycairo + numpy + pyyaml, no web code)
  app/api/               FastAPI backend (jobs, storage, uploads, packs)
  app/ui/                Streamlit UI (talks to the API only over HTTP)
  workers/               scripts run inside the model venvs (make_voice.py, convert_batch.py)
  presets/<genre>.yaml   genre presets (user editable, user can add more)
  characters/<id>.yaml   character definitions (look + voice settings)
  episodes/<id>.yaml     episodes (shots + lines)
  samples/               shipped sample episodes (horror, motivational)
  assets/                user uploaded music / sfx / images (gitignored: assets/user/)
  voices/<char>.wav      reference voices                       (gitignored)
  raw/<episode>/<line_id>.wav        my recordings               (gitignored)
  converted/<episode>/<line_id>.wav  Seed-VC output              (gitignored)
  videos/<episode>[_clean].mp4       renders                     (gitignored)
  jobs/                  job logs + status json                 (gitignored)
  tests/
```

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

presets.list_presets() -> list[str]; presets.load_preset(name) -> dict; presets.save_preset(name, data)
characters.list_characters() -> list[str]; characters.load_character(id) -> dict; characters.save_character(d)
characters.render_character_png(char: dict, out_png, mood="idle")

render.render_episode(episode: dict | path, audio_dir, out_mp4, *, censor: bool = True,
                      progress: Callable[[float, str], None] | None = None, root: Path = ROOT) -> dict
      # audio_dir/<line_id>.wav matched BY LINE ID (never by file order); missing audio -> error listing ids
      # censor=True applies beep ranges; False = uncensored
render.render_shot_preview(episode: dict, shot_index: int, out_png, t: float | None = None, root=ROOT)
      # single frame, no audio needed (fake mouth level)
python -m engine.render EPISODE.yaml AUDIO_DIR OUT.mp4 [--no-censor]       # CLI
```

## Backend (FastAPI, 127.0.0.1:8765)

- Jobs: in-process thread pool (1 GPU worker for svara/seed-vc, 1 for renders). `jobs/<job_id>.json` (status queued|running|done|failed, progress 0..1, message, created/updated) + `jobs/<job_id>.log`. Survives restart as read-only history.
- Voice job: `svara-env/bin/python workers/make_voice.py --speaker "Hindi (Female)" --text ... --out voices/<id>.wav`.
- Convert job: `seed-vc/.venv/bin/python workers/convert_batch.py` loads Seed-VC models ONCE, converts a list of (source, target_voice, dest). Skips lines whose converted file is newer than both raw and voice.
- Uploads: safe slugs only, size limits, zip entries checked (no absolute paths, no `..`, no symlinks, max entries, max total uncompressed size, allowed extensions only). Audio normalised to 44.1 kHz mono WAV via ffmpeg.
- Episode packs: zip with one episode .yaml/.json, optional `characters/*.yaml`, `audio/<line_id>.(wav|m4a|mp3)`, `music/`, `sfx/`, `images/`. Data only, never executed.
