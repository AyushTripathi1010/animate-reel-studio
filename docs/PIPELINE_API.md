# Studio pipeline API (contract between `app/api` and `app/ui/studio_ui`)

Source of truth: `app/api/pipeline.py` (`compute()`), `app/api/director.py`, `app/api/main.py`.
Tests that pin it: `tests/test_app_pipeline.py`, `tests/test_app_director.py`.

## GET `/api/episodes/{ep}/pipeline[?lite=1]` and GET `/api/pipeline[?lite=1]` (no episode chosen)

One call per full page run. `lite=1` (for the 1.5 s fragments) drops only the bulky parts:
`sections.record.lines` and the `caption` / `hashtags` / `saved` keys of `sections.publish`. Everything else is identical.
404 when the episode does not exist (`/api/pipeline` is the "no episode yet" page).

```jsonc
{
  "episode": "ep1",                 // null on /api/pipeline
  "order": ["setup", "episode", "cast", "record", "process", "render", "publish"],
  "rev": "1eed0d85e56e",            // changes when anything but progress/message/eta/countdown changes
  "lite": false,
  "next": {"section": "record", "state": "ready", "text": "Check line 2: too loud"},
  "activity": "Converting 01_bunty (1/2) · 1 queued",   // null when no job of the episode is active
  "autopilot": {"on": true, "process": true, "render": true,
                "allowed": true,                         // false => the toggle is disabled
                "blockers": []},                         // short labels, e.g. "Bunty's voice is not locked"
  "sections": {
    "setup":   {"state": "done", "missing": [{"key": "ffmpeg", "label": "ffmpeg", "fix": "brew"}], "job": null},
    "episode": {"state": "done", "id": "ep1", "title": "Test", "genre": "comedy", "lines": 2,
                "errors": [], "summary": "Test · 2 lines · comedy",
                "missing_sounds": [],   // deleted sounds the reel still uses: [{id, name, shots, can_restore,
                                        // in_trash, days_left}]; title and lines still filled in (state error)
                "domain": "school_comedy", "domain_label": "School comedy",   // sidecar, or guessed from the genre
                "domain_guessed": true, "has_notes": false, "brief": "school_comedy"},  // brief: id or null
    "cast": {"state": "done", "summary": "2 voices locked · Bunty, Pappu",
             "shared": [],                          // [["Bunty", "Pappu"]]: speakers sharing one voice (state error)
             "chars": [{"id": "bunty", "name": "Bunty",
                        "role": "Student", "tags": ["school_comedy"],   // roster/roster.yaml
                        "source": "speaks",                // speaks | in_shots | added (reel cast order)
                        "lines": 1, "speaks": true,        // only speakers gate the flow
                        "voice": {"key": "lib:abhay_young", "library_id": "abhay_young", "name": "Abhay · young",
                                  "persona": "abhay", "in_library": true, "starred": true},
                        "conflict": null,                  // {"kind": "same_voice"|"same_persona", "with": [cid]}
                        "fx": null,
                        "look": "8abacb1378",              // avatar cache key (hash of the look)
                        "mtime": 1797247518.07,            // normal voice file mtime (player cache-buster)
                        "has_voice": true, "locked": true,
                        "engine": "seedvc_v1", "engine_label": "Seed-VC", "engine_installed": true,
                        "styles": {"normal":  {"exists": true,  "mtime": 1797247518.07},
                                   "whisper": {"exists": false, "mtime": null},
                                   "loud":    {"exists": false, "mtime": null}},
                        "needs": ["normal", "whisper"],    // styles this episode's lines of this speaker use
                        "job": null}]},                    // active voice / whisperize job id for this character
    "record": {"state": "ready", "recorded": 2, "total": 2,
               "next_line": "02_pappu", "next_index": 2,   // first line that is missing or has an unaccepted warning
               "warnings": {"02_pappu": ["clipped"]},      // only takes not yet accepted with /keep
               "summary": "2/2 takes",
               "lines": [{"id": "01_bunty", "speaker": "bunty", "dialogue": "...", "direction": "fast",
                          "style": "normal", "raw": "ok", "messages": [], "duration": 1.0,
                          "has_prev": false}]},            // full only; has_prev => Undo possible
    "process": {"state": "waiting", "auto": true, "progress": 0.5, "done": 1, "total": 2,
                "todo": 0,                       // usable lines (take ok/accepted) still to clean or convert
                "todo_voice": 0,                 // ... of which still need converting (0 = only cleaning left)
                "message": null, "job": null,    // active clean/convert job (running first)
                "eta_s": null, "starts_in_s": null,   // starts_in_s only while state == "waiting"
                "paused": false, "error": null,  // first failed line's plain message
                "summary": null,                 // "11 lines in character voice" when done
                "lines": {"01_bunty": {"raw": "ok", "clean": "fresh", "voice": "fresh", "error": null,
                                       "style": "normal", "voice_style": "normal",
                                       "audio": {"raw": "0ab856092d", "clean": "0ab856092d",
                                                 "converted": "0ab856092d"}}}},  // content tags, ?v= cache-busters
    "render": {"state": "locked", "auto": true, "job": null, "progress": null, "message": null,
               "starts_in_s": null,
               "videos": {"uncensored": {"exists": false, "fresh": false, "wanted": true, "mtime": null, "size": null},
                          "clean":      {"exists": false, "fresh": false, "wanted": false, "mtime": null, "size": null}},
               "wanted": ["uncensored"],          // + "clean" when any line has beeps
               "stale": ["uncensored"],           // wanted variants that are missing or out of date
               "changed": [],                     // line ids whose audio differs from the last uncensored render
               "has_beeps": false, "paused": false, "error": null,
               "summary": null},                  // "Up to date" ("Up to date · uncensored + beeped" with two)
    "publish": {"state": "locked", "caption": "...", "hashtags": "#comedy ...", "saved": false}
  }
}
```

### Enums

| Field | Values |
|---|---|
| section `state` | `locked` `ready` `running` `waiting` `stale` `paused` `error` `done` |
| setup | `done` (ready) · `error` (something missing) · `running` (a setup job is active) |
| episode | `ready` (no episode / no lines) · `error` (validation errors) · `done` |
| cast | `locked` (no episode, script errors) · `ready` (also a reel with no lines yet) · `running` (every missing voice is being made) · `error` (two speakers share a voice) · `done` (every speaker's voice exists and is locked) |
| record | `locked` · `ready` · `done` |
| process | `locked` (no usable take, or work to do while the voices are not all locked) · `running` · `error` · `paused` · `waiting` (Autopilot will start it, or takes still missing) · `stale` (manual: some converted lines are out of date) · `ready` (manual: lines to do) · `done` |
| render | `locked` (lines not all fresh, or no video yet while the voices are not all locked) · `running` · `error` · `paused` · `waiting` (Autopilot) · `stale` (manual, an old video exists) · `ready` (manual, no video yet) · `done` |
| publish | `locked` · `ready` |

Unlocking a voice changes nothing by itself: a finished Clean & voice step stays `done` and a finished video stays
`done` (watchable, downloadable) until the voice really changes. Work that would need the voices waits until
**Lock all voices**: lines to voice make Clean & voice `locked` (and the video `locked`, as after any changed line);
a video to make again for another reason (a sound added meanwhile) shows as `stale`, still watchable.
| line `raw` | `missing` `ok` `warn` `accepted` |
| line `clean` | `missing` `stale` `fresh` `running` `failed` |
| line `voice` | `missing` `stale` `fresh` `running` `failed` |
| line `style` / `voice_style` | `normal` `whisper` `loud` (`voice_style` = the reference actually used: the style's own voice, else normal) |
| record `warnings` codes | `silent` `clipped` `too_short` `too_long` `noisy` `unreadable` |

### `next`

`next_step()` is pure: the first card in `order` whose state is `ready`, `error`, `stale` or `paused`; otherwise the
first `running` / `waiting` card; otherwise `publish`. Exactly one card is next. `next.text` is the short label for the
Next strip, e.g. `New reel`, `Paste a script`, `Pick a voice for Bunty`, `Pick another voice for Bunty or Pappu`,
`Lock all voices`, `Record line 3 of 11`, `Check line 2: too loud`,
`Clean & voice starts in 12 s`, `Clean 11 takes`, `Clean & voice 11 lines`, `Working: Clean & voice (~40 s left)`, `Clean & voice failed on some lines: try again`,
`Paused: resume Clean & voice`, `Update video (2 lines changed)`, `Download and post`.

## Actions

| Method + path | Body | Returns |
|---|---|---|
| PUT `/api/episodes/{ep}/autopilot` | `{on?, process?, render?}` | `{on, process, render}`; **409** `{detail, blockers}` when turning on with blockers. Turning on clears pauses. |
| POST `/api/episodes/{ep}/voices/lock` | `{autopilot: true}` | `{locked: [cid], missing: [cid], autopilot, blockers?}` (Lock all voices of the speakers, then Autopilot on); **409** while two speakers share a voice |
| POST `/api/episodes/{ep}/pipeline/run` | `{stage: "process"\|"render", lines?: [lid], force?: bool}` | `{started: [job_id], requested, pipeline: <lite>}`. Manual start / Start now / Redo this line (`lines` + `force`) / Redo all (`force`) / Make video. Coalesced (a second start never 409s); **409** only while a blocker stands (`detail` = the first blocker). |
| POST `/api/episodes/{ep}/pipeline/stop` | `{stage?}` (default both) | `{cancelled: [job_id], paused: [stage], pipeline}`; returns after the cancelled jobs have ended; the card shows `paused` until Resume or its inputs change |
| POST `/api/episodes/{ep}/pipeline/resume` = `/retry` | `{stage?, lines?}` | `{started, pipeline}`; clears pause + failure memo; in manual mode also starts the stage; **409** while a blocker stands |
| PUT `/api/episodes/{ep}[?renumber=true]` | the episode | `{id, warnings, episode, renamed}`; `renumber=true` renumbers the line ids in the same step (Edit lines); **409**, nothing saved, while lines are being cleaned or converted |
| POST `/api/episodes/{ep}/recordings/{lid}` | multipart `file` | `{line_id, warnings, messages, duration, peak, ...}`; previous take kept for Undo |
| POST `/api/episodes/{ep}/recordings/{lid}/keep` | — | accept this exact take despite its warning |
| POST `/api/episodes/{ep}/recordings/{lid}/undo` | — | swap back the previous take (`has_previous`, quality fields) |
| GET `/api/episodes/{ep}/audio/{raw\|clean\|converted}/{lid}` | — | WAV (use `?v=<lines[lid].audio[kind]>`) |
| GET `/api/episodes/{ep}/video/{uncensored\|clean}[?download=true]` | — | MP4 (files are `videos/<ep>/uncensored.mp4`, `videos/<ep>/clean.mp4`) |
| GET / PUT `/api/studio/state` | `{last_episode}` | `{last_episode, autopilot}` (stored in `state/studio.json`) |
| GET `/api/characters/{cid}/voice` | — | meta: `{exists, mtime, locked, engine, engine_opts, source, speaker, text, styles: {normal\|whisper\|loud: {exists, mtime, source, ...}}}` |
| GET `/api/characters/{cid}/voice.wav?style=normal\|whisper\|loud` | — | WAV, 404 if that style has no voice |
| POST `/api/characters/{cid}/voice/generate` | `{speaker, text, style?, seed?}` | job (gpu queue, Svara); 409 locked / busy |
| POST `/api/characters/{cid}/voice/upload?style=` | multipart `file`, form `permission=true` | meta + `quality` + `remade`; 409 locked / busy. A new **normal** voice removes a whisper made from the old one ("Make whisper from normal"; backup kept) and makes it again (`remade: ["whisper"]`); uploaded / generated style voices are kept. Same for `voice/generate` |
| POST `/api/characters/{cid}/voice/whisperize` | — | job (audio queue): makes `<cid>__whisper.wav` from the normal voice |
| DELETE `/api/characters/{cid}/voice?style=whisper\|loud` | — | removes that style (lines fall back to normal) |
| POST `/api/characters/{cid}/voice/lock` | `{locked}` | meta (the **Lock voice** button: one global voice per character); unlocking adds `autopilot_off: [ep]` (Autopilot switched off in every reel that uses the character). **409** `{detail: {message, conflict}}` when locking a voice another cast member of a shared reel has. The lock covers every style. |
| PUT `/api/characters/{cid}/voice/engine` | `{engine, opts: {steps?, cfg?}}` | meta; 409 while locked, 400 unknown / not installed |
| GET `/api/voice-fx/presets`, POST `/api/characters/{cid}/voice/fx-preview` / `fx-apply`, PUT `/api/characters/{cid}/fx`, GET `/api/voice-library`, GET `/api/voice-library/{id}.wav`, POST `/api/characters/{cid}/voice/from-library` | see docs/VOICE_FX.md | voice tweaks, line effect, voice library. The voice meta has `fx` (`{preset, params}` or null) and `fx_hash`; `cast.chars[]` has `fx` |
| GET `/api/health` | — | `{ok, api_version, ...}`; the UI shows "Engine room updated · restart run.sh" when `api_version` is older than it needs |
| Reels, roster, My voices, directions | see docs/CAST_SPEC.md §4 | `POST /api/reels`, `GET /api/reels/{ep}`, `PUT /api/reels/{ep}/meta\|extras\|direction`, `POST /api/episodes/{ep}/script`, `GET /api/episodes/{ep}/export?fmt=zip`, `GET/PUT /api/roster[/{cid}]`, `GET /api/voice-library?for=`, `PUT /api/voice-library/{lid}/star`, `GET /api/characters/{cid}/usage`, `GET /api/directions[/{domain}]`. `from-library` takes `episode` and `dry_run` and returns `affected`; generate / upload / fx-apply return `affected` |
| GET `/api/vc/engines` (alias `/api/vc-engines`) | — | `[{id, label, quality, installed, default}]` ids: `seedvc_v1`, `seedvc_v1_indic`, `seedvc_v2` |

### My sounds (`app/api/sounds_api.py`; docs/SOUNDS.md, docs/SOUND_LIBRARY_SPEC.md section 4)

| Method + path | Body | Returns |
|---|---|---|
| GET `/api/sounds/meta` | — | `{categories, licences, sources, origins, limits, speech_cleanup: {available, why}, denoise, edit_defaults}` |
| GET `/api/sounds?q=&category=&tag=&origin=&genre=&bake=&sort=new\|name\|used&limit=&offset=` | — | `{total, sounds: [summary], facets: {categories, tags, origins}}`; built-ins (`builtin.<genre>.<name>`) after My sounds |
| GET / POST `/api/sounds/drafts` | POST: multipart `files` (≤ 50; any audio or video format, zips), form `how=upload\|recording`, `offset` (s) | `{drafts: [draft], errors: [{name, error}]}`; **400** when every file failed (**413** too large) |
| GET / DELETE `/api/sounds/drafts/{did}`; GET `.../audio?variant=source\|cleaned\|preview&h=`, `.../peaks?bins=` | — | draft view / WAV / `{duration, peaks}` |
| POST `/api/sounds/drafts/{did}/preview` | `{category, edit}` | `{hash, audio, duration, peak_dbfs, lufs_m_max, warnings, messages}` |
| POST `/api/sounds/drafts/{did}/cleanup` | `{mode: "speech"}` | `{job}` (gpu queue, DeepFilterNet); **409** when the cleaner is not installed |
| POST `/api/sounds/drafts/{did}/save` | `SaveSound` `{name, category, tags, genres, description, has_voice, gain_db, origin: {kind: own\|free-library\|copied, source_name, licence, url, author, credit, copied_from, rights: {override, note}}, ai_catalog, edit, replace, allow_duplicate}` | **201** `{sound, warnings, messages}`; **409** `{detail, duplicate_of}`; **507** library full |
| GET / PATCH / DELETE `/api/sounds/{sid}[?force=true]` | PATCH: any SaveSound field but `edit` | entry with `used_in`; DELETE **409** `{detail, used_in}` unless `force` (moves to `sounds/trash/`) |
| GET `/api/sounds/{sid}/audio`, `/peaks`, `/usage`; POST `/reedit`, `/restore` | — | WAV / peaks / `{used_in}` / `{draft}` / entry |
| GET `/api/episodes/{ep}/sfx` | — | `{genre, shots: [{id, n, speaker, dialogue, sfx: [{i, kind, sound, name, file, label, at, gain_db, bake, playable_url}]}], sounds_missing}` |
| POST `/api/episodes/{ep}/shots/{shot}/sfx` | `{sound \| name, at, gain_db?}` | `{shot, sfx, warnings}`; **409** while the reel renders |
| PATCH / DELETE `/api/episodes/{ep}/shots/{shot}/sfx/{i}` | PATCH `{expect: {sound\|name\|file}, at?, gain_db?}`; DELETE `?expect_sound=\|expect_name=\|expect_file=` | `{shot, sfx, warnings}`; **409** when the row changed meanwhile |
| GET `/api/episodes/{ep}/cues?variant=` | — | `{cues, credits, cues_text, credits_text}` of the last render; **404** not rendered |

Job JSON (`GET /api/jobs/{id}`): `message` is plain language for known failures (out of memory, disk full, killed,
offline...); the original text is in `detail`, the log in `log_tail`. Interrupted jobs have `interrupted: true`
(`killed_leftover: true` when their worker was still running and was killed at restart). Clean / convert results
list `changed`: items whose input changed between planning and the job's start (not processed; planned again).

All requests: the `Host` must be `127.0.0.1`, `localhost` or `[::1]` (add names with `REEL_ALLOWED_HOSTS`), and a
POST / PUT / DELETE carrying an `Origin` (a web page) must come from one of those hosts, else **403**.

## Timing (Autopilot, `app/api/config.py`)

A take is cleaned once it is 1 s old (`CLEAN_SETTLE_S`). Converting starts 15 s after the last new take
(`CONVERT_QUIET_S`), at once when every line is recorded, or on `pipeline/run {stage: "process"}` (Start now).
The video is made when every line is fresh and nothing changed for 3 s (`RENDER_SETTLE_S`). A failed line is not
retried automatically until its input changes or Try again is pressed.
