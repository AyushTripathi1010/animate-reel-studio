# Reels, cast, voices and direction: implementation spec

Status: **implemented** on branch `cast-roster` (2026-12-15). This copy is updated to match the build, including the 19
required changes from the review (marked "R#n" where they changed the first draft). It implements the user's verdict on the blind voice audition (`lab/my_voice_audition/listen/key.csv`,
`REPORT.md`) plus the requests that came with it: My voices shortlist, a cast per reel, unique voices, permanent locks,
a character roster with domain tags, a New reel action, direction notes and domain briefs, and DeepFilterNet cleaning.

Read with: `docs/STUDIO_SPEC.md` (page, cards, Director), `docs/PIPELINE_API.md` (pipeline JSON), `docs/VOICE_FX.md`
(library), `.claude/skills/video-direction/SKILL.md` (direction rules).

---

## 0. Decisions in one screen

| # | Decision | Why |
|---|---|---|
| D1 | **One global voice per character**: `voices/<cid>.wav`. No per-reel overrides. | A recurring character must sound the same in every reel. Seed-VC copies only the timbre (the language comes from the user's own recording), so even the Hindi and English Chanakya twins can share one voice. No case in the user's scenarios needs an override. |
| D2 | **"Lock" (the **Lock voice** button) means locked for all reels.** The existing lock flag is already global. It is relabelled, and it keeps gating Process (a speaker's voice must be locked before its lines are converted). | This is the same flag and the same gate, so there is no new state. |
| D3 | **A reel's cast is derived:** speakers, then characters placed in shots, then extras the user added. The episode's own `characters:` list is **ignored** for the cast. | `engine.schema.normalize_episode` merges speakers and cast into `characters`, and `PUT /api/episodes` writes the merged list back. So the stored list cannot tell extras apart and never shrinks when a speaker leaves the script. |
| D4 | **Uniqueness is a hard rule wherever two characters share a reel** (every reel, not only the open one). Same persona means a warning. Sharing a voice with a character who never appears in the same reel means a warning. | Covers R3. It also stays true when the same pair later meets in another reel. |
| D5 | **New data lives in new files or in gitignored user data**: `roster/roster.yaml` (tracked), `directions/*.md` (tracked), `episodes/<ep>.reel.yaml` and `episodes/<ep>.direction.md` (tracked, like `.publish.yaml`), `voices/_my_voices.json` and `voices/_cast_seed.json` (gitignored). `characters/*.yaml` are read-only. | Respects the concurrency constraints. A leading `_` can never collide with a character id (`SLUG_RE` needs `[a-z0-9]` first), so `voices/_*.json` is never a character's voice meta. |
| D6 | **The Studio stops writing `characters/*.yaml` on voice actions.** `store._sync_character_voice` is removed. `voices/<cid>.json` is the source of truth for `locked`/`speaker`/`text`, and the yaml `voice:` block is only a fallback default. | Finding: lock/unlock currently calls `save_character`, which re-dumps the yaml. That reformats it and drops comments. Part of today's uncommitted diff in `characters/{bunty,pappu,sir,principal}.yaml` (`locked: false -> true` and the re-flowed `v2:` block) comes from this, not from the engine work. |
| D7 | Clean defaults: **normal/loud = `dfn`** (DeepFilterNet3, svara-env MLX), **whisper = `mossformer2`**. `iso`/`afftdn`/`off` stay available. The engine is part of the clean fingerprint, so every take re-cleans and re-converts exactly once. | Bake-off winner (`lab/RESULTS.md`, `docs/VOICE_BAKEOFF.md`). |
| D8 | Domain = one brief file `directions/<domain>.md` with front matter (label, default genre). Roster tags use the same ids. Precedence: **reel notes > domain brief > genre preset > video-direction skill defaults**. The skill's hard rules are never overridden. | R7. |

User-facing naming: the first card is renamed **Reel** (was Episode), and the header gets **New reel**. API paths keep `episodes`, and
new reel-level routes live under `/api/reels/{ep}` (same id space).

---

## 1. Files this work touches

**May change:** `app/api/{main,store,pipeline,director,tasks,config,voicefx,packs,setup_status}.py`, new
`app/api/cast.py`, new `app/api/reels.py`, `workers/clean_audio.py`, new `workers/mlx_enhance.py` (dfn and mossformer2;
`workers/mossformer2_enhance.py` is now a thin wrapper around it), `app/ui/studio_ui/*` (new `dialogs_cast.py`), new
`roster/roster.yaml`, new `directions/{_TEMPLATE,school_comedy,horror,chanakya_motivation,office_friends}.md`, new
`tools/seed_cast.py`, `run.sh` (GPU lock env), tests `tests/test_app_{cast,reels,clean_mlx}.py` (new),
`tests/test_tools_seed_cast.py` (new), updated `tests/test_app_{api,director,pipeline,voice_fx}.py`, `tests/app_fixtures.py`,
`tests/test_ui_studio.py`, `tests/e2e/fake_api.py`, docs `STUDIO_SPEC.md`, `ARCHITECTURE.md`, `PIPELINE_API.md`,
`VOICE_FX.md`, `README.md`. The skill file is not touched.

**Must not change:** `engine/*`, `samples/*`, `EPISODE_FORMAT.md`, `tools/gen_format_doc.py`, any existing
`characters/*.yaml`, `characters/sheets/*`, `tests/test_engine_*`. Code reads `characters/*.yaml` only through
`store.load_character` (read-only). No test writes into the real tree. Every test uses `REEL_STUDIO_ROOT` and a tmp root
(`tests/app_fixtures.py`).

**Runtime:** the user's app keeps running on 8501/8765 from the main tree. Never stop it. Test instances use other ports.
Any model run (DFN, MossFormer2, Seed-VC, whisperize when it runs under the GPU queue) goes through
`lab/tools/gpu_lock.py`. `run.sh` exports `REEL_GPU_LOCK_CMD="python3 lab/tools/gpu_lock.py"` when that file exists and the
variable is not already set (an empty value set by the user still disables the lock). `whisperize` is a CPU job on the audio
queue and takes no GPU lock.

---

## 2. Data model

### 2.1 Voice library additions: `voices/library/library.json` (gitignored)

* A new optional entry field is **`persona`**. `voicefx.library()` returns `persona = entry.persona or id.split("_")[0]`, and
  `LIB_FIELDS` gains `persona`. Existing Maya2 entries need no edit (`abhay_young` and `abhay_young_polished` both give `abhay`).
* There are two new entries, written by `tools/seed_cast.py` (`seeded_by: "seed_cast"`, so `tools/seed_voice_library.py` keeps
  them; it replaces only its own entries):

| id | from | persona | gender/age/style | name |
|---|---|---|---|---|
| `svara_pappu_original` | `lab/voice_backup_2026-12-15/pappu.wav` (Svara "Bhojpuri (Male)") | `svara_bhojpuri_m` | male / young / casual | Svara · Bhojpuri male (Pappu's first voice) |
| `svara_sir_original` | `lab/voice_backup_2026-12-15/sir.wav` (Svara "Maithili (Male)") | `svara_maithili_m` | male / adult / professional | Svara · Maithili male (Sharma Sir's first voice) |

  Each entry also has `language: hinglish` and `tags: [young_male|mature_male, svara, original]`. `source` gives the Svara speaker, the text
  from `voices/<cid>.json`, and the backup path. `licence`: *"Svara-TTS v1 is fine-tuned from Llama 3.2 (Llama-3.2-derived).
  Use under the Llama 3.2 Community License and Acceptable Use Policy; keep the attribution 'Built with Llama' with the
  licence notice. Synthetic speaker, no real person cloned."* `credit`: *"Voice made with Svara-TTS v1 (Built with Llama)"*.

### 2.2 My voices: `voices/_my_voices.json` (gitignored, app-writable)

```json
{"version": 1, "starred": ["abhay_young", "shaunak_young", "..."], "updated": 1797300000.0}
```
* The order is the display order (new stars go to the end). Ids are `voicefx.LIB_ID_RE`. Unknown or missing-file ids stay in the
  file but are reported under `missing` and hidden from pickers.
* Seed (13, from the decoded verdict): `abhay_young`, `abhay_young_polished`, `shaunak_young`, `akshat_young`,
  `svara_pappu_original`, `vasant_sage_calm`, `anirban_sage`, `siddhant_anchor_polished`, `siddhant_professional_deeper`,
  `vasant_sage`, `siddhant_anchor`, `anirban_sage_calm`, `svara_sir_original`.
* If the file is missing, the API treats My voices as empty (no implicit seed at runtime). The seed tool creates it.

### 2.3 Roster: `roster/roster.yaml` (tracked, app-writable via `PUT /api/roster/{cid}`)

```yaml
version: 1
characters:
  bunty:     {role: Student,     tags: [school_comedy, office_friends]}
  pappu:     {role: Student,     tags: [school_comedy, office_friends]}
  sir:       {role: Teacher,     tags: [school_comedy]}
  principal: {role: Principal,   tags: [school_comedy]}
  riya:      {role: Student,     tags: [school_comedy, office_friends]}
  chintu:    {role: Kid,         tags: [school_comedy, family]}
  chudail:   {role: Ghost,       tags: [horror]}
  dadi:      {role: Grandmother, tags: [horror, family]}
  tommy:     {role: Dog,         tags: [horror]}
  narrator:  {role: Host,        tags: [chanakya_motivation]}
  arjun:     {role: Runner,      tags: [chanakya_motivation]}
  mummy:     {role: Mother,      tags: [family]}
```
* Tags are slugs (`SLUG_RE`), at most 12 per character. `role` is at most 40 chars, with control characters stripped. Name, description, kind and
  look always come from `characters/<cid>.yaml` (read-only), and `v2.personality` is shown as the description when present.
* `office_friends` on bunty, pappu and riya follows the user's Uno scenario, and the user can edit it.
* A character missing from the roster shows with no tags (filter "Untagged"). A roster entry without a yaml is ignored (listed
  under `orphans` in GET). Deleting a character removes its roster entry.
* Atomic write (`records.write_json` pattern: tmp + `os.replace`, yaml dump `sort_keys=False`) under `cast._lock`. The read cache
  is keyed by mtime.

### 2.4 Reel sidecar: `episodes/<ep>.reel.yaml` (tracked)

```yaml
version: 1
domain: office_friends      # null = Other (no brief)
extras: [riya]              # characters added by hand (New reel picks + Roster "Add"); order kept
created: 2026-12-15T10:00:00
```
* `store.list_episode_ids()` also excludes `*.reel.yaml` explicitly (the dot already fails `check_slug`, but be explicit).
* `delete_episode` removes `<ep>.reel.yaml` and `<ep>.direction.md`. `duplicate_episode` copies both. Import pack with
  `overwrite` keeps an existing sidecar.
* A legacy reel without a sidecar gets `domain` guessed from genre for display only (comedy→school_comedy,
  horror→horror, else null; motivational is not guessed because not every motivational reel is Chanakya). The guess is
  never written until the user changes something.

### 2.5 Direction notes: `episodes/<ep>.direction.md` (tracked)

Plain markdown, UTF-8, at most 32 KB. An empty save deletes the file. Path is `safe_join(settings.episodes, check_slug(ep) + ".direction.md")`.

### 2.6 Domain briefs: `directions/<domain>.md` (tracked, `settings.directions = root/"directions"`)

Front matter (YAML between `---` lines):
```yaml
---
label: Office friends
genre: comedy                      # default preset for a new reel of this domain
languages: [hinglish]              # chanakya: [hindi, english] (twin rule)
---
```
* The domain list is every `directions/*.md` except files starting with `_` (`_TEMPLATE.md`), plus every roster tag without a
  brief (label = tag title-cased, genre = null, `brief: false`). Ids are `SLUG_RE`; at most 64 KB of a file is read.
  Briefs are **read-only in the app** (edit the files; no PUT route, no brief editor). Contents: §9.

### 2.7 Voice meta: `voices/<cid>.json` (changes)

* **Lock precedence:** if the json has a `locked` key, it wins. The yaml `voice.locked` is used only when the json has none.
  This replaces the OR in `store.voice_meta`, which today makes unlock impossible once the yaml says `true` and the yaml stops being written.
* `_sync_character_voice` is deleted. `save_voice_meta` never touches `characters/`.
* The provenance (`library_id`, `library_name`, `licence`) is unchanged and is set by every library install.

### 2.8 Voice identity and persona (`app/api/cast.py`)

```
voice_key(cid):  None if voices/<cid>.wav missing
                 "lib:<id>"  if meta.library_id is set and sha1(voice) == sha1(library/<id>.wav)
                 "lib:<id>"  else if sha1(voice) equals any library wav (index sha1 -> id, sha1_cached)
                 "file:<sha1[:16]>" otherwise (generated / uploaded / tweaked)
persona(cid):    library persona for "lib:" keys; for a tweaked library voice (meta.library_id set, sha differs)
                 the persona of meta.library_id; else None
```
* With the sha index, today's `voices/pappu.wav` resolves to `lib:svara_pappu_original` once that entry exists, so the old
  voice is recognised as "taken" correctly.
* `voice_index()` maps `{cid: {key, persona, library_id, name, locked, exists, mtime}}` for all characters (12 sha1
  lookups, cached by mtime).

### 2.9 Reel cast (`reels.reel_cast(ep, data, sidecar)`)

The order is:
1. Speakers, in order of their first line (`store.spoken_shots`). `source: "speaks"`, `lines: n`.
2. Characters placed in shots (`shot.cast[].who`, `phases[].cast[].who`, `split.panes[].cast[].who`; the same walk as
   `engine.schema.normalize_episode`, copied read-only into `reels.py`). `source: "in_shots"`.
3. `sidecar.extras` not already listed. `source: "added"`.

Speakers are **always** listed, even when `characters/<cid>.yaml` does not exist (R#4): a speaker without a voice must show
up as a row, or the blocker "X has no voice" would have no row to fix it in. Unknown ids are skipped only for characters
placed in shots and for extras. Ids defined inline in the episode (`character_defs`) count as known. `episode.characters`
is not used (D3).
`reels_using(cid)` = reels whose `reel_cast` contains cid. It is used for "used in", uniqueness and the change impact. For safety
actions (autopilot off on unlock, refusing a character delete), use `reels_using(cid) ∪ {reels whose episode.characters
contains cid}`, so the check over-approximates rather than misses one.

---

## 3. Seeding and migration: `tools/seed_cast.py` (idempotent)

`app-env/bin/python tools/seed_cast.py [--root R] [--dry-run] [--backup-dir lab/voice_backup_2026-12-15] [--api URL]`

| Step | Action | Idempotency |
|---|---|---|
| 1 Library | Copy the two backup wavs to `voices/library/svara_{pappu,sir}_original.wav` and add/replace the `seeded_by: seed_cast` entries (atomic write of library.json, keeping all other entries). | Skip when an entry of this tool exists and the file sha1 matches. Both entries are checked **before** anything is written: an entry with that id and `seeded_by != seed_cast`, or a missing backup wav, stops the tool (exit 2) with `voices/` unchanged. |
| 2 My voices | Write `voices/_my_voices.json` with the 13 ids. | Only when the file does not exist (`--force-shortlist` rewrites it). |
| 3 Cast | bunty=`abhay_young`, pappu=`shaunak_young`, sir=`siddhant_anchor_polished`, principal=`vasant_sage_calm` (four personas). For each: back up `voices/<cid>{,__whisper,__loud}.wav` (`store.backup_voice`), install the library wav as normal, set meta `source: library, library_id, library_name, licence, engine: seedvc_v1, engine_opts {steps: 30, cfg: 0.7}` (the audition settings), **keep the existing `locked` value** (all four are locked today), and remove any whisper/loud reference of the old persona (backup kept). **Bunty only** (R#13): copy the audited whisper reference `lab/my_voice_audition/refs/abhay_young__whisper.wav` (`--whisper-dir`) as his whisper, meta `source: whisperize`, `made_for: lib:abhay_young`. No whisper is made for the other three (their whisper lines use the normal voice until the user makes one; "Make whisper from normal" runs on the CPU audio queue, no GPU lock). | `voices/_cast_seed.json {"assignments": {"bunty": "abhay_young", ...}, "done": <time>}`. A character already listed there, or whose `voice_key` already equals the target, is skipped. A later user change is never undone. |
| 4 Report | Print what changed and which reels go stale. | |

* It writes only `voices/**`. It never writes `characters/`, `episodes/` or `roster/`. A test asserts this by comparing bytes.
* With `--api http://127.0.0.1:8765`, it refuses (exit 3) while `GET /api/jobs?active=true` shows a `convert`, `voice` or
  `whisperize` job for one of the four characters.
* `--dry-run` prints every step and writes nothing. Exit codes: 0 ok, 2 refused (foreign entry, missing backup), 3 busy
  (`--api`).
* Bunty's line 07 needs a real whisper re-take (user action).
* **The audition post chain is not in the app (R#14).** The blind-audition clips the user judged were converted and then
  post-processed by the lab scripts (`lab/my_voice_audition`); the Studio converts with the same engine and settings but has no
  post step after conversion. The app's lines can therefore sound different from the clips the user picked, which is why the
  rollout has a listening gate (step 5). The engine-free follow-up is a fingerprinted post step (§13).

**Rollout order** (one re-clean and re-convert pass, no wasted GPU):
1. **Merge and restart `run.sh` as one step** (R#1). The UI reads `api_version` from `GET /api/health`; an engine room older
   than the page shows "Engine room updated · restart run.sh".
2. Turn Autopilot off for `part1` (`PUT /api/episodes/part1/autopilot {"on": false}`).
3. `app-env/bin/python tools/seed_cast.py --dry-run`, then `app-env/bin/python tools/seed_cast.py --api http://127.0.0.1:8765`.
4. Turn Autopilot on for `part1`: every take re-cleans (dfn for normal/loud, mossformer2 for whisper) and re-converts with the
   new voices once, then the video renders.
5. **Gate:** the user listens to the rendered `part1` before new reels are made with the cast. If a voice sounds wrong in
   context, change it now (Unlock, pick, Lock): only that character's lines re-convert.

---

## 4. API

All routes sit behind the existing `local_only` middleware (local Host, same-origin for unsafe methods). Every id goes
through `check_slug` (`ep`, `cid`, `domain`, tags) or `voicefx.check_lib_id`, and every path goes through `safe_join`. Text
bodies have size limits. No route accepts a path. Errors use the existing shape. Structured 409s use
`HTTPException(409, detail={"message": ..., "conflict": {...}})` (the UI's `api._detail` already reads `message`).

### 4.1 Voice library and My voices

| Method | Path | Body | Returns | Errors |
|---|---|---|---|---|
| GET | `/api/voice-library` | `?for=cid[,cid...]` (≤30) | `{voices: [{...existing, persona, starred, used_by: [cid]}], my_voices: [id], missing: [id]}` (`voices` stays backward compatible). With `for`: also `status: {cid: {lid: {blocked_by, same_persona_as, also_voice_of, current}}}` from `cast.voice_status`, **the same function** the API uses to refuse a pick (R#12), so picker labels and 409s never disagree. | 400 bad id |
| PUT | `/api/voice-library/{lid}/star` | `{starred: bool}` | `{my_voices, missing}` | 400 bad id; 404 when starring an id with no entry or file (unstarring always works, which cleans stale ids) |
| GET | `/api/voice-library/{lid}.wav` | – | existing | existing |

Star and unstar never touch any character's voice. Unstarring a voice in use is allowed, and the character keeps it (§5.3).

### 4.2 Roster

| Method | Path | Body | Returns | Errors |
|---|---|---|---|---|
| GET | `/api/roster` | – | `{domains: [{id, label, genre, languages, brief: bool}], tags: [..], characters: [{id, name, description, kind, role, tags, look, voice: {key, library_id, name, persona, locked, exists, mtime}, reels: [ep]}], orphans: [cid]}` | – |
| PUT | `/api/roster/{cid}` | `{tags?: [slug], role?: str \| null}` | the character row | 404 no `characters/<cid>.yaml`; 400 bad tag or too long |

`reels` comes from a reel index, which loads each episode once per call (cached for 5 s by the episode files' mtimes).

### 4.3 Reels

| Method | Path | Body / query | Returns | Errors / rules |
|---|---|---|---|---|
| POST | `/api/reels` | `{title (1-200), domain?: slug\|null, genre?: preset, language?: hinglish\|hindi\|english, languages?: [lang] (twin), characters?: [cid] (≤20), notes?: str (≤32 KB), id?: slug}` | `{id, ids, warnings}` | 400 unknown domain, genre, language or character, NUL in notes; 413 notes too long; 409 when an explicit `id` exists. Without `id`, the id is `slugify(title)` cut to **56 chars** with `_2`, `_3`, ... appended. Genre defaults to the domain's genre, else `comedy`; language to the brief's first language, else `hinglish`. Writes **only** `episodes/<id>.yaml` (`shots: []`, **`characters: []`**), `<id>.reel.yaml` (`extras: picks`) and `<id>.direction.md` when there are notes. Sets `last_episode`. Never touches voices or other reels. **Twin (R#8):** `languages` with 2+ entries makes one reel per language, ids `<base>_hi` / `<base>_en` (`_hg` for hinglish), titles "Title · Hindi" / "Title · English", same domain, extras and notes. `id` is the first. |
| GET | `/api/reels/{ep}` | – | `{id, title, genre, language, domain, domain_label, domain_guessed, extras, notes, brief: {id, label, genre, languages, text} \| null (the brief itself; the pipeline's `sections.episode.brief` is the id), precedence: [..], cast: [{id, name, source, lines, speaks}]}` | 404 |
| PUT | `/api/reels/{ep}/meta` | `{domain?: slug\|null, genre?: preset, language?: lang}` | the reel | 400 unknown. Genre and language edit the **raw** episode file (`store.read_raw_file` + `save_episode`), never the normalised episode, which would bake the old preset's shot defaults into every shot (R#7). Domain goes to the sidecar. Then `director.kick`. |
| PUT | `/api/reels/{ep}/extras` | `{add?: [cid], remove?: [cid]}` | `{extras, cast, warnings}` | 404 unknown character. Removing a speaker or a placed character is a no-op with the warning "Bunty is in the script". Adding a character whose voice collides with another cast member returns a warning (no block: the script could create the same situation, and §5.2 handles it). Then `director.kick`. |
| GET | `/api/reels/{ep}/direction` | – | `{notes, updated, domain, brief, precedence: [..]}` | 404 |
| PUT | `/api/reels/{ep}/direction` | `{notes: str}` | `{notes, updated}` | 413 over 32 KB; NUL bytes refused (400) |
| POST | `/api/episodes/{ep}/script` | multipart `file` (.txt/.yaml/.yml/.json ≤ `MAX_TEXT_UPLOAD`), `replace: bool=false` | `{id, warnings, lines}` | Imports a script **into this reel** (reuses `packs.parse_script`), editing the raw file (R#7). A `.txt` script replaces only `shots` (and adds its speakers to `characters`); a yaml/json upload may also set other keys. `title`, `genre`, `language`, `series`, `part` and the sidecars stay otherwise. 409 when the reel already has lines and `replace` is false; `process_busy(ep)` gives a 409 while cleaning or converting; script errors give 422. Existing takes stay with matching line ids. |
| GET | `/api/episodes/{ep}/export?fmt=zip` | – | zip `<ep>/episode.yaml` (the raw file), `<ep>/BRIEF.md`, `<ep>/direction.md` (if any), `<ep>/EPISODE_FORMAT.md` and `<ep>/video-direction.md` (R#6, read from the code folder when present) | 400 bad fmt. Names are generated, never taken from user input. |

There is no `brief.md` route (dropped): the brief is inside the zip. `BRIEF.md` contains the title, domain, genre and language; a cast table (name, id, role, tags, speaks/in shots/added, voice name);
the direction notes; the **precedence line**; the domain brief inlined; then "Follow EPISODE_FORMAT.md and the video-direction
skill; its hard rules (2D flat, full-body staging, 9:16 1080x1920, faces 12-75% of height, right edge clear) always
apply". `packs.import_pack` also reads `direction.md` from the pack's **top level** only (after the usual single-folder unwrap;
nested `*/direction.md` files are ignored), at most 32 KB, UTF-8, no NUL bytes, else the import fails with 422 (R#5). It is
stored as the reel's notes when the reel has none or when `overwrite` is set, so a Claude chat can return notes with the shot
list (the format note is an engine follow-up, §13). The report has `direction: bool`. Other `.md` files in a pack
(`BRIEF.md`, `EPISODE_FORMAT.md`, `directions/*`) are ignored and never written.

### 4.4 Directions (domain briefs)

| Method | Path | Body | Returns | Errors |
|---|---|---|---|---|
| GET | `/api/directions` | – | `[{id, label, genre, languages, size, mtime}]` (no `_`-files) | – |
| GET | `/api/directions/{domain}` | – | `{id, label, genre, languages, text}` | 400 bad id; 404 |

Read-only: `PUT /api/directions` and the brief editor were dropped. Briefs are tracked files the user (or Claude) edits.

### 4.5 Character voice (global) with reel checks

| Method | Path | Body | Change |
|---|---|---|---|
| POST | `/api/characters/{cid}/voice/from-library` | `{library_id, style="normal", episode?: slug, dry_run?: bool}` | **Extended.** For `style=normal`: (1) 409 when locked ("Locked for all reels. Unlock first."); (2) re-picking the current voice is a no-op (`unchanged: true`); (3) `voice_busy(cid)` gives a 409; (4) **uniqueness** (§5.1) gives a 409 with `detail: {message, conflict: {with, with_name, reel, reel_title}}`; (5) install via `_install_voice` (backup kept); (6) **style follow**: whisper/loud references not made for this voice are backed up and removed, and the whisper is re-made by `whisperize` (`tasks.refresh_derived_styles(cid, new_key)`: style installs record `made_for: <normal voice key>`; on a library pick a style is removed when it is `source: whisperize` or its `made_for` differs from the new key). Returns `{...meta, warnings: [..], affected: [{id, title, source, lines, converted}]}`. `dry_run`: no change; returns `{ok, locked, conflict, message, warnings, affected}` for the confirm step. Whisper/loud picks skip the uniqueness check. **`episode` (R#18):** the reel the pick is made from. `affected` lists every reel that uses the character except `episode`, which is listed only when it already has converted lines of the character (they re-convert). The UI confirms only when `affected` is non-empty. |
| GET | `/api/characters/{cid}/usage` | – | `{locked, reels: [{id, title, source, lines, converted}]}` |
| POST | `/api/characters/{cid}/voice/lock` | `{locked}` | **Extended:** locking returns 409 when the voice collides (same key) with another character in any shared reel ("Same voice as Pappu in Part 1. Pick another first."). Unlocking is unchanged and returns `autopilot_off` (now via `reels_using ∪ characters`). |
| POST | `/api/episodes/{ep}/voices/lock` | existing | **Extended:** 409 while any two speakers of the reel share a voice key. |
| upload / generate / fx-apply | existing | existing | A **normal** upload or fx-apply runs the same uniqueness check first (an upload of the same file as another character's voice gives a 409). Generate, upload and fx-apply return `affected` (R#11). Style follow (`made_for`) applies to library picks; upload and generate keep the old rule (only `whisperize`-derived styles are removed). |

`episodes_using` in `main.py` and `director.autopilot_off_for_character` switch to `reels.reels_using_safe(cid)`.
`delete_character` also refuses while the character is in any sidecar `extras`.

### 4.6 Lock and busy rules (summary)

| Action | Refused when |
|---|---|
| change normal voice (library/upload/generate/fx) | character locked (409); voice/whisperize job for cid or convert job using cid active (409); collision in a shared reel (409) |
| lock | no voice (400); collision in a shared reel (409) |
| unlock | never (UI confirms first; Autopilot turns off in every reel that uses the character) |
| star/unstar, roster edit, direction edit, extras add/remove, reel meta | never busy-blocked (no audio files change); extras and meta call `director.kick` |
| script into reel | lines exist and not `replace` (409); clean/convert active (409) |
| New reel | id exists (409) |

---

## 5. Uniqueness and lock semantics

### 5.1 Rule

For a proposed voice key K for character C (normal style):
* **Block (409)** if any reel R in `reels_using(C)` has another cast member D (any source) with `voice_key(D) == K`.
  The message names D and R: "Already Pappu's voice (Part 1)".
* **Warn** if any R has D with `persona(D) == persona(K)` ("Same speaker as Pappu (abhay)").
* **Warn** if some character E outside all of C's reels has `voice_key(E) == K` ("Also Pappu's voice in other reels").
* A character always keeps its own current voice: re-picking the same key is a no-op (200, `unchanged: true`).

### 5.2 Edge cases

| Case | Behaviour |
|---|---|
| A locked voice collides with an in-reel choice | The unlocked character's picker shows the locked character's voice disabled ("used by Sharma Sir"). The API blocks it (§5.1). A locked character's voice is never changed implicitly. |
| Two characters already share a voice (legacy, or a new reel puts two cross-reel sharers together via script or extras) | The pipeline cast marks both rows `conflict: {kind: "same_voice", with}`. If both **speak** in this reel, a blocker appears ("Bunty and Pappu share a voice"), the cast state is `error`, and the next step points there. If one of them only appears in shots or was added, the rows show a warning and nothing blocks. Fix: pick another voice for the unlocked one, or Unlock one (confirm). |
| Unstarring a voice in use | Allowed. The character keeps it. The picker lists the current voice first (marked "current") even when it is not in My voices. |
| Library voice file removed from disk (or library.json entry gone) | The character keeps working: `voices/<cid>.wav` is a copy. The key falls back to `file:<sha>`, and the row shows `meta.library_name` with "not in library". `my_voices.missing` lists it, and pickers hide it. |
| Character removed from the script | It drops out of the cast unless it is an extra. Its global voice, lock and other reels are untouched. Old raw/converted files of removed lines stay (as today). |
| Two reels share a character | One voice. Changing it from reel B needs it unlocked. Unlocking turns Autopilot off in A and B (existing behaviour). The change returns `affected`, and the UI confirm shows "Part 1 · 12 lines re-convert". A's lines go `stale` (voice sha1 in the fingerprint) and re-convert when A is resumed. |
| Same persona (abhay_young vs abhay_young_polished) | Allowed with a visible warning chip "same speaker as X" on both rows. |
| Svara originals | Separate personas (`svara_bhojpuri_m`, `svara_maithili_m`), not "svara". |
| A whisper/loud-only reference shared by two characters | Not checked (styles fall back per character). The normal voice decides identity. |
| Lock after the seed | The four seeded characters stay locked with the new voices. Changing them goes through Unlock (confirm). |
| A reel with only a teacher and a student | The cast lists exactly those two. Only speakers gate Process. |

### 5.3 Picker contents (any character, any voice)

The order is: current voice (or "Own voice" / "No voice") → My voices (starred, file present) → "Browse library" (opens the
Voice dialog on the Library tab: My voices first, then All library, filterable). Each option is labelled `Name` plus one
suffix: `· used by X` (blocked: picking it makes no API call and shows "Already X's voice (Reel)"), `· same speaker as X`
(warn), or `· also X` (cross-reel warn). The labels come from one `GET /api/voice-library?for=<unlocked cast ids>` per card
render (cached 30 s, invalidated after every voice change).

---

## 6. Pipeline changes (`GET /api/episodes/{ep}/pipeline`)

`sections.cast.chars[]` (one call per rerun stays true; the cross-reel scan is **not** done here):

```json
{"id": "bunty", "name": "Bunty", "look": "…", "role": "Student", "tags": ["school_comedy", "office_friends"],
 "source": "speaks|in_shots|added", "lines": 6,
 "voice": {"key": "lib:abhay_young", "library_id": "abhay_young", "name": "Abhay · young", "persona": "abhay",
           "starred": true, "in_library": true},
 "speaks": true,
 "conflict": null | {"kind": "same_voice|same_persona", "with": ["pappu"]},
 "...existing fields": "has_voice, locked, engine, engine_label, engine_installed, fx, styles, needs, job, mtime"}
```
* `A["cast"]` now covers all cast rows; each has `speaks` (R#2). Blockers, counts, the card subtitle, Lock all and the next
  text consider **speakers only**: no voice, not locked, engine missing, or `same_voice` with another speaker. Voice jobs are
  fetched whenever the cast is non-empty (extras can have voice jobs too).
* `cstate`: `locked` when the episode is missing or has script errors. With zero lines it is **`ready`** (R#3), so the user can
  open the card and pre-pick voices while the Story card (earlier in the order) stays the next step. A speaker `same_voice`
  conflict gives `error`, and `sections.cast.shared` lists the name pairs.
* `shared_with` was dropped: cross-reel information comes from `GET /api/voice-library?for=` and `/usage`.
* `sections.episode` gains `domain`, `domain_label`, `domain_guessed`, `has_notes`, `brief` (id or null).
* `next_step` texts: conflict "Pick another voice for Bunty or Pappu"; no reel "New reel"; a reel without lines "Paste the
  script".
* `GET /api/episodes` rows gain `domain`, `domain_label` and `mtime` (newest of the episode file and its sidecars; R#16).

---

## 7. Clean engine: DeepFilterNet (`dfn`)

* `config.CLEAN_ENGINES = ("dfn", "iso", "mossformer2", "afftdn", "off")`, `DFN_MODEL = "mlx-community/DeepFilterNet-mlx"`.
* `CLEAN_DEFAULTS["styles"]`: `normal: {engine: "dfn"}`, `loud: {engine: "dfn"}`, `whisper: {engine: "mossformer2"}`
  (iso_mix/afftdn values kept for fallbacks). `REEL_CLEAN_ENGINE`, when set, overrides **every** style (ops/tests). Otherwise the
  style engine wins.
* `pipeline.clean_cfg`: `dfn` → `cfg["model"] = DFN_MODEL`. **Fallback** when not installed (no `svara-env/bin/python`, or
  no `mlx_audio/sts/models/<pkg>` in svara-env site-packages, or the model missing from the HF cache): `dfn` →
  `mossformer2` if installed, else `iso`, else `afftdn`; `mossformer2` → `iso` (mix 70 for whisper), else `afftdn`. The
  fallback changes the fingerprint, as `iso` → `afftdn` does today.
* **Availability (R#15):** `pipeline.ml_cleaners()` probes once and caches the answer **for the process lifetime**
  (`dfn_available()` / `clean_available(engine)` read it; installing the model needs a `run.sh` restart, the same rule as
  other setup changes). `REEL_ML_CLEANERS` pins the answer (comma list, empty = none); `tests/app_fixtures.py` sets it empty so
  tests never depend on the machine, and the tests monkeypatch both branches.
* Worker: `workers/clean_audio.py` gains `dfn` handled like `mossformer2`: items are batched, and one svara-env process loads the model once.
  `workers/mlx_enhance.py {mossformer2|dfn} ITEMS.json` (or `mossformer2_enhance.py --model dfn`) uses
  `DeepFilterNetModel.from_pretrained()` + `enhance_array(x)` on the 48 kHz mono pre-processed take. The output is padded or cropped
  to the input length (as in `lab/bin/lib/mlx_denoise.py`), `mx.random.seed(0)`, `HF_HUB_OFFLINE=1`, and uses the protocol
  `LOADING | LOADED | OK | ITEM_ERROR | ERROR`. Post-processing (`align`, trim, peak −3 dBFS, 44.1 kHz) is unchanged.
* `tasks.clean_queue`: `gpu` when any item uses `dfn` or `mossformer2`, so the gpu queue prefix `REEL_GPU_LOCK_CMD` applies.
* `setup_status`: optional, **status-only** items `clean:dfn` and `clean:mossformer2` (R#19): "installed" or "not installed ·
  using <fallback>". There is no fix step (nothing is downloaded by the app; setup.sh already installs svara-env and the
  models are in the HF cache).
* **Latency:** dfn runs on the **gpu** queue, so a clean waits behind a running conversion or another model job (the GPU lock).
  The model itself is fast (measured: load 0.2 s, a 1.5 s take in 0.06 s on this Mac).
* **Fingerprint impact:** `clean_cfg_hash` covers `engine` and `model`, so after the upgrade every cleaned take is `stale` →
  re-clean → the cleaned sha1 changes → the converted `src_sha1` differs → every line re-converts → render goes stale. That happens once,
  and that is intended (§3 rollout). `CLEAN_VERSION` stays 2. Whisper lines that were cleaned by `iso` (mix 70) also re-clean
  with `mossformer2`. The Director needs no logic change: it already batches clean before convert and uses `fp` per line.

---

## 8. UI (single page, arrow-flow cards, dialogs instead of pages, no instruction text)

No dialog opens another dialog (R#10): a confirm needed inside the Voice dialog is shown **inline** in it; the cast row's
confirms (`voice_confirm`, `unlock_confirm`) are dialogs opened from the card. `dialogs.show_pending` routes `new_reel`,
`roster`, `voice_confirm` and `unlock_confirm` to `dialogs_cast.py`.

### 8.1 Top bar: reel switcher + New reel

```
 > Reel Studio     [ Uno Night · Office friends      v ]  ( + New reel )
 Uno Night
 Office friends · 14 lines · comedy                               Autopilot ( o)
```
* The switcher is `pick_episode` (key `ep_pick`), `format_func = "Title · Domain label"`, sorted newest first (`mtime`).
* **New reel** (`rs_new`) is always visible and always `secondary`; with no reels the Story card carries the primary New reel
  (`ep_new`). On success: `_select_ep = id`, close; the Story card is the next step ("Paste the script").
* When `GET /api/health` (cached 2 min) has no `api_version` or an older one than the page needs (`api.API_VERSION = 2`), a
  banner says "Engine room updated · restart run.sh" (R#1).

### 8.2 New reel dialog (`dialogs_cast.new_reel_dialog`)

```
+-- New reel ----------------------------------------------------+
| Title       [ Uno Night                                      ] |
| Domain      (Chanakya)(Horror)(Office friends)(School comedy)  |
|             (Family)                                           |
| ( ) All characters                                             |
| Characters  [Bunty x] [Pappu x] [Riya]                         |
| Direction   [ Optional                                       ] |
| Genre [ comedy v ]   Language (Hinglish)(Hindi)(English)       |
|                                               ( Create reel )  |
+----------------------------------------------------------------+
```
* Keys: `nr_title`, `nr_domain` (segmented control from `GET /api/roster` `domains`, optional), `nr_all` (toggle: every
  character instead of the domain's), `nr_chars` (pills, multi; picks survive a domain change), `nr_notes`, `nr_genre`
  (selectbox "Genre", set to the domain's genre when the domain changes), `nr_lang` (segmented control; it gains
  **"Hindi + English"** when the domain's brief lists two or more languages, and that option is preselected for such a
  domain: Create then sends `languages: ["hindi", "english"]` and makes the twin, R#8), `nr_go`.

### 8.3 Card 1 "Reel"

```
+-- 1  Reel ---------------------------------------------- done --+
| Uno Night · 14 lines · Office friends                           |
| ( Edit lines ) ( Paste a script ) ( Paste AI pack ) ( Import pack file ) ( Export for AI )    |
| > Direction · notes · Office friends                            |
|   [ Domain: Office friends v ]                                  |
|   [ Bunty loses every round; boss walks in at the end ...     ] |
|   ( Save )                              ( Office friends brief v ) |
+-----------------------------------------------------------------+
```
* With no reels, the card only shows **New reel** (primary, `ep_new`).
* **Paste a script** (`ep_paste`), **Paste AI pack** (`ep_aipack`) and **Import pack file** (`ep_pack`) fill **this** reel. Paste posts the parsed text to
  `POST /api/episodes/{ep}/script`; the title and genre fields are gone. Import pack file sends `new_id = ep`, `overwrite = true`.
  When the reel already has lines, both dialogs show a "Replace lines" checkbox that must be ticked first.
* **Export** is a popover with one `st.download_button` "Pack for Claude (.zip)" (`ep_zip`); its data is a callable, so the
  zip is built only when clicked.
* **Direction** is an `st.expander`: a Domain selectbox (`ep_domain_{ep}`, saves via `PUT /api/reels/{ep}/meta` on change), the
  notes `text_area` (`ep_notes_{ep}`) and **Save** (`ep_notes_save`, `PUT /api/reels/{ep}/direction`), and a read-only popover
  with the brief's markdown (`ep_brief`). There is no brief editor.

### 8.4 Card 2 "Voices": cast rows

```
+-- 2  Voices ------------------------------------------ 1 to lock --+
| [av] Bunty  (speaks 6)                                               |
|      Student school comedy  office friends                           |
|      [ Abhay · young                         v ]  (>)  (tune) ( Lock voice ) |
| [av] Pappu  (speaks 5)                                               |
|      Shaunak · young   (>)   * Locked   ( Unlock )                   |
| [av] Riya  (added)                                         ( x )     |
|      [ No voice                              v ]  (tune)             |
| ! Bunty and Pappu share a voice                                      |
| ( + Character )                                  ( Lock all voices ) |
+---------------------------------------------------------------------+
```
* Row (`tile__{cid}__{status}`): avatar, name, source chip ("speaks n", "in shots", "added"), role and tag chips (two plus
  "+n"), style marks. Second line (`cast_ctl_{cid}`):
  * unlocked: voice selectbox `cast_v_{cid}` (§5.3), play, tune icon `vchange_{cid}` (Voice dialog: Library, Generate, Upload,
    Tweak, Whisper from normal, Engine), **Lock voice** `cast_lock_{cid}` (when there is a voice);
  * locked: the voice name, play, "Locked", **Unlock** `cast_unlock_{cid}` which opens `unlock_confirm` ("Autopilot turns off
    in: Part 1, Uno Night", buttons Unlock / Cancel).
  * **x** `cast_rm_{cid}` on "added" rows removes the extra.
* Picking a voice: a `· used by X` option makes **no API call** and shows "Already X's voice (Reel)"; otherwise
  `from-library` with `dry_run` and `episode`. If `affected` is non-empty, `voice_confirm` opens (one line per reel,
  "2 lines re-convert", buttons Change `vc_go` / Cancel); else the pick applies at once. The selectbox always shows the real
  voice until a change lands. The selectbox callback cannot rerun the page itself, so the card reruns the app once after it.
* Conflicts: one line each; `flow.err` for two speakers on one voice, a warning line otherwise.
* **+ Character** (`cast_add`) opens the Characters dialog filtered by the reel's domain. **Lock all voices** (`lock_all`) acts
  on speakers only; with a speaker conflict it reads "Fix shared voice" and is disabled.

### 8.5 Voice dialog (changes)

```
+-- Voice ---------------------------------------------------------+
| [av] Bunty   Unlocked                                            |
| Also in: Part 1, Uno Night                                       |
| Library | Generate | Upload | Tweak | Whisper from normal | Engine |
| Style (normal)(whisper)(loud)                                    |
| ! Part 1        ( Change · 12 lines re-convert ) ( Cancel )      |  <- inline confirm
| My voices                                                        |
|  (*) Abhay · young        young · male · casual   (>)  ( Use )   |
|  (*) Shaunak · young      young · male · casual   (>)  [ Pappu's ] disabled |
|  (*) Abhay · polished     ... · same speaker as Pappu (>) ( Use ) |
| All library  (male)(female) (young)(adult)(mature) (casual)(sage)|
|  ( ) Akshat · young       young · male · casual   (>)  ( Use )   |
+------------------------------------------------------------------+
```
* **The Lock toggle is gone (R#9):** locking and unlocking happen on the cast row, and Unlock always asks first.
* "Also in:" lists the other reels using the character (`GET /api/characters/{cid}/usage`, R#11).
* Star buttons (`vl_star_{lid}`) call `PUT /api/voice-library/{lid}/star`. "All library" excludes starred rows and keeps the
  filters (`vl_f_{field}_{cid}`). Use (`vl_use_{cid}_{lid}`) follows the dry-run flow with `episode`; a pick with `affected`
  shows the inline confirm (`vl_ok_{cid}` / `vl_no_{cid}`). Taken voices show a disabled button with the owner's name; the
  current voice shows a disabled "Current".

### 8.6 Characters dialog (`dialogs_cast.roster_dialog`)

```
+-- Characters ----------------------------------------------------+
| (All)(School comedy)(Horror)(Chanakya)(Office friends)(Family)(Untagged) |
| [av] Riya      Student  school comedy  office     Nivedita (edit)  ( Add )   |
| [av] Chintu    Kid  school comedy  family         no voice (edit)  ( Add )   |
| [av] Bunty     Student  school comedy  office     Abhay    (edit)  In reel   |
| Extras appear where the shot list places them.                    |
+------------------------------------------------------------------+
```
* One `GET /api/roster` (cached 30 s, invalidated after edits). Tag filter `ro_tag`. Add (`ro_add_{cid}`) calls
  `PUT /api/reels/{ep}/extras {add}` and keeps the dialog open; warnings show inline.
* The edit popover (`ro_edit_{cid}`): Role (`ro_role_{cid}`), Tags (`ro_tags_{cid}`, `st.multiselect(accept_new_options=True)`),
  Save (`ro_save_{cid}`) → `PUT /api/roster/{cid}`. This writes the tracked `roster/roster.yaml`, so tag edits show up as git
  diffs.
* The one short label above is the only explanatory text (R5).

### 8.7 Visual and quality notes

* Reuses `theme.css` (`.vt`, `.nm`, `.st`); adds `.chip`, `.src`, `.tags`, `.vname`, `.warnt`. Material icons only, no emojis.
  On narrow screens the row controls wrap and the selectbox takes the full width.
* Every new control has a stable `key` (listed above) so AppTest drives it.
* The page still makes exactly one `/pipeline` call per run; the extra reads (`/api/reels/{ep}`, `/api/roster`,
  `/api/voice-library?for=`, `/usage`, `/api/health`) are cached in the session and only happen when their card or dialog is open.

---

## 9. Domain briefs: `directions/` contents

Each brief is about 60-120 lines with a fixed set of sections. Each one starts with: *"Defaults for this domain on top of
`.claude/skills/video-direction/SKILL.md`. Never overrides its hard rules: 2D flat, full-body staging, 9:16 1080x1920,
faces and key action within 12-75% of the height, right edge clear, no captions unless asked."* Sections:
`World` · `Recurring locations` (engine background now / TODO location) · `Regular cast and acting traits` ·
`Camera and pacing` · `Signature shots` · `Props` · `Do / Don't` · `Sound` · `Hooks that fit` · `TODO for the engine`.

### 9.1 `_TEMPLATE.md`
Front matter (`label`, `genre`, `languages`) and the section headings, each with a one-line hint.

### 9.2 `school_comedy.md` (genre comedy, hinglish)
* World: Indian college, Sharma Sir's class, the principal's cabin, the corridor, the canteen, the gate. Adult students.
* Locations: `classroom` (exists), principal cabin (`office` as a stand-in; TODO location), corridor (`dark-corridor` is
  horror-lit, so TODO a day corridor), canteen/chai tapri (`street`; TODO stall details).
* Cast traits: Bunty (panics first: big eyes, sweat, hands up); Pappu (chill swag, lazy smirk, leans back, the instigator);
  Sharma Sir (slow evil calm, glasses glint, a long silence before the punishment); Principal (deep offended voice, moustache twitch,
  bigger and balder); Riya (sharp-tongued, eye-roll, the one who is right); Chintu (kid cameo, family crossover).
* Pacing: 30-45 s, 1-2 s cuts, a punch-in on every insult, a reaction after every punchline, a 0.4-1 s pause before the hit.
* Signature shots: Sir turns slowly from the board (extreme close-up on the glasses glint), Bunty's sweat-drop close-up, a two-shot whisper on the bench,
  the reveal of the principal's cabin door, the full-class wide shot when everyone turns.
* Props: phone, report-card, paper, tiffin (engine held items). Sound: bench creak, chalk squeak, bell, sting.
* Don't: no caste, religion or disability jokes. Beeps are allowed. A whispered line says "whisper" in its direction.

### 9.3 `horror.md` (genre horror)
* World: the old haveli, the village at night. Locations: `abandoned-house`, `dark-corridor`, `night-room`, `forest`,
  `temple` (all exist).
* Cast: Saaya/chudail (floats, sways, spooky-cute rather than gory), Dadi (storyteller, the warning), Tommy (the dog sees
  what nobody else sees: barks at an empty doorway), with Riya/Bunty as the ordinary victims.
* Pacing: 30-60 s, holds up to 4 s with something moving, slow push-ins, the reveal in stages (sound, then a part, then the whole), and one big scare
  after silence. Signature shots: a POV through a door crack, a reflection, a lantern flicker, Tommy's head turning. Props: lantern (TODO),
  phone torch (TODO). Don't: no gore. Sound: silence, drone, creak, a whisper behind the camera.

### 9.4 `chanakya_motivation.md` (genre motivational, languages [hindi, english])
* **Twin-video rule:** every Chanakya reel is made twice, Hindi and English, with the same shots and timing, as two reels
  `<id>_hi` (language hindi) and `<id>_en` (language english). **New reel → Language: Hindi + English** creates both at once
  (R#8). Both reels use the same character voices (D1). Only the recordings differ.
* World: an ancient ashram and a forest. Teachings are framed by a modern parallel (Narrator or Arjun).
* Locations: ashram courtyard (TODO), **a jungle clearing with a flat stone** (TODO, since `forest` is night-only), `temple`,
  `mountains` / `rooftop-sunrise` (exist) for the rise beat, river bank (TODO).
* The user's examples, as signature staging: **Chanakya holds a scroll** (TODO held item `scroll`); **sits in an ashram**;
  **sits on a stone in a jungle**; **seated meditation pose like the Buddha** (TODO pose `seated cross-legged / dhyana`, hands in
  the lap).
* Cast: Chanakya (TODO character: shikha tuft, white or saffron dhoti and angavastram, rudraksha; calm, sharp eyes, slow
  deliberate gestures, one raised finger on the key line), disciple (TODO, young Chandragupta), Narrator (modern host),
  Arjun (the modern struggler). Voice suggestion from My voices: the `anirban_sage*` voices (the Principal is seeded with `vasant_sage_calm`.
  Chanakya and the Principal rarely share a reel, so reusing that exact voice would only give a cross-reel warning, but a
  distinct persona keeps the channel's voices recognisable).
* Pacing: gentle 2-3 s cuts. Struggle first (cold, small in frame), then the teaching (warm, held close-up), then the rise (low angle). One
  idea per reel. Don't: no mockery of sacred or historical figures; quotes must be attributable (check them).

### 9.5 `office_friends.md` (genre comedy)
* World: an Indian IT office after hours, with a friend group of 4-6. Locations: `office` (exists), pantry/break-room table (TODO),
  meeting room (TODO), a **top view of the table** for card games (engine `topview` exists for the classroom, TODO for a table).
* Scenario: **Bunty and Pappu play Uno with friends in the office.** Props: a generic colour-card game with **no UNO logo,
  name art or Mattel branding** on screen (TODO prop `cards`). Saying "Uno" in dialogue is fine.
* Cast: Bunty, Pappu, Riya + **TODO new characters (do not create yamls now)**: (1) the sore loser who flips the table, (2) the
  rule-lawyer with a phone rulebook, (3) the quiet one who always wins, (4) the boss who walks in at the worst moment, (5)
  optional newbie. Each needs a look sheet (`characters/sheets/`), a roster entry (`office_friends`) and a voice from a
  persona not yet used in the group.
* Signature shots: the "+4" slam punch-in, a row of faces reacting, the boss entering in a wide shot, a card insert. Sound: card slap, groan
  chorus, keyboard clatter, door.

### 9.6 Precedence and "no directions given"
The engine renders the shot list. It does not read briefs or notes. Briefs and notes steer whoever writes the shot list
(a Claude chat via the exported pack, or Claude Code). The order is: **reel direction notes > domain brief > genre preset
(`presets/<genre>.yaml`) > video-direction skill defaults**. Hard rules always hold. Without notes, the domain brief applies.
Without a domain ("Other"), the preset and the skill apply. A separate skill file per domain is **not** needed. One skill plus
data briefs keeps one rulebook. The exported `BRIEF.md` carries the precedence line and the hard rules, so the skill file
itself was not changed.

### 9.7 Environments (answer to "will the engine handle a new environment?")
Only the existing backgrounds are drawn (classroom, street, home, office, night-room, forest, temple, stage,
dark-corridor, abandoned-house, rooftop-sunrise, track, gym, mountains, sky, plus flat fills). A script that names another place
(metro, church, ashram, jungle stone, pantry) fails validation with "unknown background". Adding a place is engine work (plan
S12: `locations/*.yaml` layered location library) and needs Claude Code. The briefs list the TODO locations, so the engine
queue knows what to build. The cast and voices from this spec work unchanged in any environment.

---

## 10. Tests (all on a tmp root via `app_fixtures`; the fake engine; no GPU unless asked; the existing suite stays green)

**`tests/test_app_cast.py`** (25): library persona default and override; star / unstar / unknown id / missing file, and
starring never touches a voice; voice key by meta, by sha and `file:` for uploads; a tweaked voice keeps its persona; a
removed library file falls back to `file:`; roster GET / PUT / 404 and "never writes `characters/`"; block in a shared reel
(API 409 and the `?for=` picker status agree); same-persona warning; cross-reel warning that becomes a lock 409 once the pair
meets in a reel; re-pick is a no-op; `dry_run` and `affected`; `/usage`; lock collision; unlock turns Autopilot off only in the
reels that use the character; json lock wins and the yaml is untouched; library install follows styles (`made_for`); upload of
another character's file is blocked; generate returns `affected`; delete refused while the character is an extra; pipeline cast
rows and the speakers-only gate.

**`tests/test_app_reels.py`** (26): New reel creates only its files (byte comparison of the whole tree) and writes
`characters: []`; id suffix, 56-char cap, explicit-id 409, bad id 400; unknown domain / genre / character / language 400, NUL
400, long notes 413; genre from the domain (and `comedy` for a tag without a brief); **Hindi + English twin**; cast derivation
order (shots, phases, split panes, extras; stored `characters` ignored; unknown placed ids skipped); a `character_defs`
speaker is listed and blocks; a teacher + student reel shows two; extras add / remove warnings and 404 / 400; direction limits,
empty save deletes, path traversal; briefs list / get (no `_TEMPLATE`) and the real briefs follow the template; **a genre change
edits the raw file and leaves no baked shot defaults**; script into a reel keeps meta and sidecars, 409 on lines and while busy,
400 on a bad extension; export zip contents (episode.yaml, BRIEF.md, direction.md, EPISODE_FORMAT.md, video-direction.md) and a
re-import reads direction.md; pack direction.md 32 KB / UTF-8 / nested / traversal; import keeps notes unless overwrite;
sidecars ignored by the episode list, copied by duplicate, removed by delete; zero lines gives cast `ready`; speaker conflict
blocks and sets `error`; extra conflict only warns; every new unsafe route returns 403 for a foreign Origin; health has
`api_version`.

**`tests/test_app_pipeline.py`** (new and updated): dfn defaults for normal / loud and mossformer2 for whisper; env override;
fallback chain; `ml_cleaners` cached for the process and pinned by `REEL_ML_CLEANERS`; a dfn change marks clean and voice stale
exactly once; the clean cfg hash test pins the engine; the shared-voice next text.

**`tests/test_app_clean_mlx.py`** (6 + 1 opt-in): one svara-env process per model with a fake svara python (`OK` /
`ITEM_ERROR`), a load failure fails only its takes, no svara-env, `mlx_enhance.fit` pads / crops, usage errors, the
mossformer2 wrapper. `REEL_TEST_MLX=1` runs a real DeepFilterNet pass under `lab/tools/gpu_lock.py` (measured: passes).

**`tests/test_tools_seed_cast.py`** (8): the whole seed and a second run with no change; Bunty's whisper (`made_for`); old
voices backed up; locks kept; `characters/`, `episodes/`, `roster/` byte-identical; a user change after seeding is not undone;
shortlist only when missing (and `--force-shortlist`); `--dry-run` writes nothing; a foreign entry or a missing backup stops
with `voices/` unchanged; the `--api` busy check.

**`tests/test_ui_studio.py`** (AppTest; 15 new, 4 updated): api_version banner; switcher label with the domain and New reel
secondary; New reel dialog (domain filter, picks, notes, genre, create selects it, the Story card is next); twin option for a
two-language domain; cast rows (sources, roles, Unlock / Lock / remove, "used by" labels, Browse); a taken pick makes no API
call; a pick that re-converts asks first; a pick without affected reels applies at once; Unlock voice asks; Lock voice
posts; Voice dialog has no lock toggle, My voices before All library, owner-labelled disabled Use, star; Characters dialog
filter / Add / tag save; Direction save and the Export download button; Paste a script fills the current reel via `/script`;
real-API picker blocks and applies. The existing checks (single page, exactly one next card, one pipeline call per run under
0.6 s) still hold.

---

## 11. Docs to update

* `docs/STUDIO_SPEC.md`: new §2 rows (New reel, switcher, Story card, Voices rows, dialogs); §4.5 DFN defaults and fallback;
  §8 API additions table (link to this file).
* `docs/ARCHITECTURE.md`: folder layout (`roster/`, `directions/`, `episodes/<ep>.reel.yaml|.direction.md`,
  `voices/_my_voices.json`, `voices/_cast_seed.json`), the cast derivation, one global voice, and the "Studio never writes characters/" rule.
* `docs/PIPELINE_API.md`: `sections.cast.chars[]` new fields, conflict blocker, `sections.episode` domain fields, new routes.
* `docs/VOICE_FX.md`: `persona`, star API, svara entries and their licence.
* `README.md`: a short section "Reels, cast and voices" (New reel → pick domain and characters → paste script → pick voices
  → Lock voice; Export for AI; briefs in `directions/`).

---

## 12. Implementation order

1. Store fixes (D6 lock precedence, no yaml writes) and their tests. 2. `cast.py` (library persona, My voices, voice key,
roster) and routes. 3. `reels.py` (sidecars, cast derivation, New reel, extras, direction, script-into-reel, export,
briefs) and routes. 4. Uniqueness and style follow in the voice routes. 5. Pipeline cast section and blockers. 6. DFN clean
engine. 7. UI: top bar, New reel, Story card, Voices rows, Library tab, Roster, confirms. 8. `directions/*.md`,
`roster/roster.yaml`. 9. `tools/seed_cast.py`. 10. Docs. 11. Rollout per §3 (with the user's go-ahead, because it re-converts part1).

---

## 13. Engine follow-ups (this work must NOT do them)

1. **EPISODE_FORMAT.md / `tools/gen_format_doc.py`:** document the pack's `direction.md` and `BRIEF.md`, the reel sidecars, and
   "read `directions/<domain>.md` first" in "How to answer when asked for a new episode".
2. **`engine/schema.py`:** optionally accept `domain` as an episode key (today it would be an "unknown key" warning; this spec keeps it in the
   sidecar). Optionally stop persisting the merged `characters` list (D3), or add `extras`.
3. **S12 locations** needed by the briefs: metro platform, church, ashram courtyard, a day-lit jungle clearing with a flat
   stone, river bank, office pantry/meeting room with a table, day corridor, principal cabin, canteen stall details.
4. **Props/poses:** held item `scroll`, prop `cards` (generic, unbranded), `lantern`, phone torch, a seated cross-legged
   meditation pose (dhyana mudra), a sitting-on-stone pose, a top view of a table.
5. **New characters (yaml + sheet + v2 sheet test):** Chanakya, the young disciple, and 2-5 office friends (§9.5), each followed
   by a roster entry and a voice audition.
6. **`characters/{bunty,pappu,sir,principal}.yaml`:** today's uncommitted diff includes Studio lock-sync rewrites (`voice.locked`,
   the re-flowed `v2:` block, a dropped comment). Whoever commits the engine v2 work should keep the intended look edits and restore
   the formatting. `voice.locked` in the yaml is then legacy (`voices/<cid>.json` wins).
7. **Twin videos:** the renderer and captions for an English twin (`language: english`) need no new voice work. Any per-language
   on-screen text is engine work.
8. **Renderer loudness:** keep whisper and loud levels (STUDIO_SPEC §4.5 caveat), relevant now that cleaning changes.
9. **Fingerprinted post step (R#14, engine-free but its own change):** the audition clips were post-processed after conversion
   (`lab/my_voice_audition` chain); the app has no post step. Add an optional per-character post chain after convert, with its
   settings in the convert fingerprint, so changing it re-processes exactly the affected lines.
10. **Bunty / Pappu similarity check:** `abhay_young` and `shaunak_young` are different personas but both young casual male
    voices. After the rollout render (§3 step 5) check that the two are easy to tell apart in the same scene; if not, move one
    of them to another My voices pick. A speaker-embedding distance check in the picker would be a later improvement.

---

## 14. Known limitations

* Voice uniqueness is checked by file identity (sha1 / library id) and persona, not by how a voice sounds. Two different
  library voices can still sound alike (see §13.10).
* The picker labels come from a cached `?for=` read (30 s); the API check at apply time is authoritative, so a stale label can
  at worst show a 409 message instead of a disabled option.
* `ml_cleaners()` is cached for the process: installing svara-env or the DFN model needs a `run.sh` restart before dfn is used.
* dfn cleaning runs on the gpu queue and waits behind conversions.
* `roster/roster.yaml`, the reel sidecars and direction notes are tracked files the app writes: tag, extras and notes edits
  show up as git diffs (intended, they are project data).
* Paste a script into a reel with lines needs "Replace lines"; there is no line-level merge.
* Engine schema does not know `domain` / `extras`; they live only in sidecars (§13.2).

### 14.1 Verification fixes (adversarial pass, 2026-12-15)

* **Empty reel with the real engine.** `engine/schema.py` refuses `shots: []` ("'shots' must be a non-empty list"), so a
  new reel loaded as an error: the Story card said "Fix the script (1 problem)", the Voices card was locked with no rows and
  `GET /api/episodes/{ep}` answered 400. The Studio now treats that one error on a reel without shots as "no lines yet":
  `store.load_episode` returns the engine's normalised form with `shots: []` (`normalize_episode`), and
  `store.validate(..., allow_empty=True)` drops that error for the pipeline, `GET /api/episodes/{ep}`, the validate
  route and `save_episode` warnings. Imports, script uploads and the render keep the engine's rule. The engine itself
  is unchanged (follow-up: let `check_episode` accept an empty reel, then remove the API shim).
* **Reel switcher labels are unique.** Two reels with the same title (e.g. "Homework excuse" twice) had the same label;
  the selectbox maps a label back to the first option with it, so opening a dialog on the older reel switched the page
  to the newer one (and the dialog worked on the other reel). Shared titles now get the id after the title
  ("Homework excuse · homework_excuse_2 · School comedy"); the unlock and change-voice confirms do the same.
* **Starred voices are visible.** Material Symbols draws `star` and `star_outline` alike; a starred library voice now has
  a filled gold star (key `vl_starred_<id>`, CSS `FILL 1`). The library rows also keep the name column wide (the star
  button had taken the growing first column).
* BRIEF.md says "(1 line)" instead of "(1 lines)".
* **Domain brief in the Story card.** `GET /api/reels/{ep}` returns the brief itself (`{id, label, genre, languages,
  text}`); the Direction expander used it as a domain id and asked for `/api/directions/<the dict>`, so the brief
  popover showed a 400 "Invalid domain" error instead of the brief. The UI now shows the returned text (and fetches only
  when it gets an id); the fake API returns the same shape as the real one.
* **A legacy reel keeps its guessed domain.** A reel without a sidecar shows a domain guessed from its genre (part1:
  comedy → School comedy). The first sidecar write (adding an extra) stored `domain: null`, so the reel lost its domain,
  label and brief. `save_sidecar` now writes the guess into the first sidecar unless the call sets the domain itself.
  (If part1 was already touched by the old build, set its domain once in Direction → Domain.)
* The brief popover shows the brief without its YAML front matter.
