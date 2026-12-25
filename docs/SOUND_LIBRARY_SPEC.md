# Sound library ("My sounds"): design spec

Status: design for one builder. Branch `sound-library`. Date 2026-12-15.
Inputs: the owner's request (upload, record and reuse sounds in any reel; any audio format), the research in
`lab/sound_research/` (`SOUND_PLAN.md`, `engine_sound_design.md`, `sources.md`, `platforms.md`) and the current code.
This spec builds the research's **Stage 1** (library + import) plus the manual-pick part of **Stage 3** and the cue
sheet part of **Stage 4**. It does **not** build automatic picking, fight clusters or `marker:` keys. The index has
room for them (section 2.4).

Where this spec departs from the research, and why:

| Research said | This spec | Why |
|---|---|---|
| `assets/sounds/<category>/<id>.wav`, YAML index | `sounds/files/<id>.wav`, JSON index `sounds/index.json` | One flat folder means ids never move when the category changes. JSON gives atomic writes and matches `voices/library/library.json`. `/sounds/` is gitignored (user data). |
| 44.1 kHz mono 16-bit | 48 kHz mono 24-bit WAV | The task asks for 48 kHz. The engine still loads at `engine.SR` (44.1 kHz) through `audio.load_any`, which resamples. |
| Refuse copied clips; no "I promise" override | Keep them, but `bake: never` (cue only) by default, with an explicit per-sound "I have the rights" override that needs a written note | The owner asked to save sounds heard elsewhere. They stay out of videos unless the owner records why they may use them. |
| Demuxer from magic bytes (R33, 5 formats) | ffprobe with `-format_whitelist` (about 20 demuxers), then ffmpeg forced to that demuxer | "Any audio format" (AMR, CAF, WMA, video containers). The whitelist still blocks playlists, concat, image and device demuxers. |

---

## 1. Goals and non-goals

Goals (owner's words, summarised):
1. Upload sounds in **any format** (audio or video files, several at once, or a zip). They go into one catalog,
   "My sounds", and can be reused in any reel.
2. **Record** in the studio, for example a phone speaker playing a sound into the Mac mic, with the browser's
   voice processing switched off.
3. Trim, fade, gain and clean up a sound before saving it. Give it a name, category, tags and origin.
4. Browse every sound in one place: My sounds plus the engine's built-in sounds. Play, rename, retag, delete.
5. Put any sound on any shot at a time and volume, from the UI, from the episode YAML or from a pack.
6. Sounds copied from other people's media never end up inside a video by accident. Instead they are listed as
   timed cues to add in the Instagram or YouTube editor.

Non-goals for this build: automatic picking (`triggers`, Picker), fight clusters, `marker:` keys for trending audio,
Freesound API search, the guide-copy video, a near-duplicate (fuzzy) detector beyond a warning, stereo stems.

---

## 2. Storage

### 2.1 Folder layout (data root = `settings.root`, `REEL_STUDIO_ROOT`)

```
sounds/                          USER DATA: gitignored (/sounds/), never in packs, never exported
  index.json                     the library index (2.3); written atomically (tmp + os.replace), .bak kept
  index.json.bak                 previous index (one generation)
  .lock                          fcntl lock file (API + CLI may both write)
  files/<id>.wav                 the sound as used in reels: 48 kHz, mono, pcm_s24le, edited + normalised
  source/<id>.wav                the decoded input before editing (48 kHz mono pcm_s16le, <= 10 min), for re-editing
  source/<id>.cleaned.wav        optional: the speech-cleanup (DeepFilterNet) result of the source
  trash/<id>-<unix>/             deleted sounds (entry.json + files); emptied after 30 days at startup
jobs/                            already gitignored
  tmp/sndimp_<rand>/             per-request decode work dir (in.bin, probe, out.part.wav); deleted in `finally`
                                 (startup `store.sweep_temp` already empties jobs/tmp)
  sound_drafts/<draft_id>/       a draft between import/record and save (2.5); expires after 48 h
  sound_cache/builtin/<sha16>.wav  rendered previews of built-in engine sounds (regenerable)
  sound_cache/peaks/<sha16>.json   waveform peaks per file sha (regenerable)
```

Rules:
* We never keep the uploaded bytes. Only the ffmpeg-decoded PCM is stored (`source/`), so anything odd inside a
  container never reaches the library.
* `.gitignore` gains `/sounds/` and `/assets/sounds/` (the second in case the research path is ever used).
  `jobs/` is already ignored. Tests use `tmp_path` roots, and no audio file is ever committed.
* **The library cannot be reached through `file:`.** `engine/audio.py resolve_asset()` refuses any path that resolves
  inside `<root>/sounds/` or `<root>/jobs/`, with the message "My sounds are used with `sound: <id>`, not `file:`".
  Otherwise `file: sounds/files/x.wav` would bypass `bake: never`.

### 2.2 Ids

* Pattern `^[a-z0-9][a-z0-9-]{1,47}$` (kebab case). Generated from the name (`slugify`, `_` -> `-`). On a clash it
  gets `-2`, `-3` and so on.
* Reserved, refused as library ids: every preset `sfx` name (`schema._sfx_names`), every `audio.SFX_TYPES` entry, and
  anything starting with `builtin`, plus `none`, `auto`, `off`. So `sound: <id>` and `name: <x>` never mean two
  things.
* An id never changes after saving. Rename changes `name` only, because episodes and packs refer to the id.
* Built-in engine sounds get virtual ids (never stored): `builtin.<genre>.<name>` for preset recipes,
  `builtin.synth.<type>` for synth types, and `builtin.ambience.<id>` for ambience beds (audition only, see 5.6).

### 2.3 `sounds/index.json` schema (version 1)

```json
{
  "version": 1,
  "sounds": {
    "chappal-hit": {
      "id": "chappal-hit",
      "name": "Chappal hit",
      "category": "hit",
      "tags": ["chappal", "slap", "mummy"],
      "genres": ["comedy", "family"],
      "description": "Leather slipper smacked on a pillow, dry",
      "has_voice": false,
      "file": "files/chappal-hit.wav",
      "source": "source/chappal-hit.wav",
      "duration": 0.412,
      "sample_rate": 48000,
      "peak_dbfs": -1.0,
      "lufs_m_max": -12.0,
      "lufs_i": null,
      "onset_ms": 2.0,
      "sha256": "<sha256 of files/<id>.wav>",
      "content_sha": "<sha256 of the decoded source PCM (int16 bytes) before any edit>",
      "created": "2026-12-15T10:20:31+05:30",
      "updated": "2026-12-15T10:20:31+05:30",
      "origin": {
        "kind": "own",
        "how": "recording",
        "original_name": "take.wav",
        "original_format": "wav (pcm_s16le, 48000 Hz, 1 ch)",
        "source_name": null, "licence": null, "url": null, "author": null, "credit": null,
        "copied_from": null,
        "rights": {"override": false, "note": null, "date": null}
      },
      "bake": "yes",
      "credit_required": false,
      "ai_catalog": true,
      "gain_db": 0.0,
      "edit": {"start": 0.118, "end": 0.530, "auto_trim": true, "fade_in_ms": 2, "fade_out_ms": 15,
               "gain_db": 0.0, "denoise": "off", "use_cleaned": false, "normalise": true}
    }
  }
}
```

Field rules:

| Field | Type / allowed | Set by |
|---|---|---|
| `name` | 1-60 chars, no control chars | owner |
| `category` | `hit, whoosh, comedy, meme, horror, human, ambience, music, phone-ui, nature, vehicle, other` | owner (suggested from the file name) |
| `tags` | up to 12, each `^[a-z0-9][a-z0-9 -]{0,23}$` (lower-cased, trimmed) | owner |
| `genres` | preset ids (`presets_mod.list_presets`); empty = any | owner |
| `description` | one line, at most 120 chars | owner (goes into the AI catalog) |
| `has_voice` | bool; default true for `meme`, `human` | owner |
| `duration`, `peak_dbfs`, `lufs_m_max`, `lufs_i`, `onset_ms`, `sha256`, `content_sha` | measured | importer (never typed) |
| `origin.kind` | `own` (my own recording) \| `free-library` \| `copied` \| `builtin` (virtual only) | owner |
| `origin.how` | `upload` \| `recording` \| `zip` \| `reedit` | importer |
| `origin.source_name` | free-library: `Freesound`, `Pixabay`, `Mixkit`, `Sonniss GDC`, `Kenney`, `BigSoundBank`, `ZapSplat`, `Other` | owner |
| `origin.licence` | free-library: see 2.6 | owner |
| `origin.url`, `origin.author` | free-library: the item page and the author | owner |
| `origin.credit` | the credit line; generated for `cc-by` as `"<name>" by <author> (<url>), CC BY 4.0, edited` and editable | owner / generated |
| `origin.copied_from` | copied: free text ("Instagram reel by @x", a film name, a link) | owner |
| `origin.rights` | `{override: bool, note: str >= 5 chars when override, date: ISO}`; the note says who granted the rights | owner |
| `bake` | `yes` \| `never`: **derived** on every write by `soundlib.bake_of(entry)` (2.6) and never accepted from input | importer |
| `credit_required` | derived: licence needs a credit | importer |
| `ai_catalog` | show in `pack_kit` My sounds (6.5). Default = `bake == "yes"`; forced false while `bake == "never"` | owner |
| `gain_db` | default volume when the sound is added to a shot, -24..+12 | owner |
| `edit` | the edit recipe that produced `files/<id>.wav` from `source/` (2.7); kept so re-editing starts where you left off | importer |

Unknown keys in an entry are **preserved** on rewrite, for the future auto-pick fields in 2.4.

### 2.4 Reserved for later (auto-pick, research section 6)

`triggers`, `group`, `intensity`, `mood`, `not_genres`, `loop`, `tail_ms`. They are not written now. The reader
keeps them, and `soundlib.validate_entry` only type-checks them when present.

### 2.5 Drafts (`jobs/sound_drafts/<draft_id>/`)

`draft_id = secrets.token_hex(8)` (16 hex chars), checked with `^[0-9a-f]{16}$` on every route. Files:
`meta.json` (`{draft_id, created, how, original_name, original_format, duration, content_sha, suggest, warnings,
duplicate_of, replace}`), `source.wav` (decoded, 48 kHz mono s16), optional `cleaned.wav`, `preview-<hash12>.wav`
(the last 5 kept). Limits: at most 200 drafts and 3 GB in all. The oldest go first, and drafts older than 48 h are
swept at startup and on every `GET /api/sounds/drafts`.

### 2.6 Origin, licence and the bake rule

`soundlib.LICENCES` (from `sources.md` / `engine_sound_design.md` section 2):

| licence id | label | bake | credit |
|---|---|---|---|
| `cc0` | CC0 / public domain | yes | no |
| `cc-by` | CC BY 3.0 / 4.0 | yes | **yes** (author + url required) |
| `pixabay` | Pixabay Content License | yes | no |
| `mixkit` | Mixkit Free License | yes | no |
| `sonniss-gdc` | Sonniss GDC bundle | yes | no |
| `kenney` | Kenney (CC0) | yes | no |
| `bigsoundbank` | BigSoundBank free | yes | no |
| `zapsplat` | ZapSplat basic | yes | **yes** ("ZapSplat") |
| `cc-by-nc`, `cc-by-sa`, `sampling-plus`, `bbc`, `youtube-audio-library`, `meta-sound-collection`, `unknown` | not cleared for monetized reels on both platforms | **never** | - |

```
bake_of(e):
  builtin                          -> yes
  own                              -> yes
  free-library, licence bake=yes   -> yes   (cc-by / zapsplat: save refused until author + url + credit are filled)
  free-library, licence bake=never -> never unless rights.override
  copied                           -> never unless rights.override
```

The UI shows a soft warning when the URL host does not match the source (for example `freesound.org` for
Freesound). Hosts `myinstants.com`, `youtube.com`, `youtu.be`, `instagram.com`, `bbcrewind.co.uk` in a free-library
URL produce the warning "This looks copied, not free-library. Mark it as copied?". The app does not fetch URLs.

### 2.7 Edit and normalise pipeline (`soundlib.process(source, edit, category) -> (float32 48 kHz, report)`)

Order (pure numpy/scipy, deterministic):
1. Take `cleaned.wav` if `use_cleaned`, otherwise `source.wav`.
2. Cut `[start, end]` (seconds into the source). `end: null` means the end of the source.
3. High-pass: 30 Hz (removes DC and rumble). 60 Hz when `denoise: light`, 80 Hz when `denoise: strong`.
4. `denoise` (`off | light | strong`): spectral gating for any kind of sound, not speech-only.
   * STFT (n_fft 2048, hop 512, Hann). The noise profile is the mean magnitude of the quietest 10 % of frames in the
     **whole source**, so a sound that fills the trimmed part still gets a profile from the room tone around it.
   * If those frames are within 6 dB of the median frame there is no quiet part to learn from. The step is skipped
     with the warning `denoise_no_profile`.
   * Mask `G = max(1 - a * N / |X|, floor)`: `a` is 1.5 (light) or 2.5 (strong), `floor` is -12 dB (light) or
     -20 dB (strong). The mask is smoothed over 3 frames x 3 bins to avoid "musical noise". Inverse STFT then
     overlap-add.
5. Auto trim (only when `auto_trim` and the owner did not move the handles; the UI sends the suggested values
   otherwise): see 2.8.
6. Fades: `fade_in_ms` (default 2, or 300 for `ambience`/`music`), `fade_out_ms` (default 15; 200 for `horror`;
   300 for `ambience`/`music`). Equal-power curves.
7. Normalise (`normalise: true`) to the category target (table below). Gain = target - measured, then capped so the
   sample peak is <= -1 dBFS. One-shots are measured as `lufs_m_max` (loudest 400 ms K-weighted block:
   `sound.k_weight(a, sr=48000)` + `sound.block_powers`). Beds (`ambience`, `music`, and any sound > 8 s) are
   measured as integrated `sound.integrated(a, sr=48000)`.
8. Owner `edit.gain_db` (-24..+12). Capped again at -0.3 dBFS peak, with the warning `gain_capped` when the cap bites.
9. Measure `duration, peak_dbfs, lufs_m_max, lufs_i, onset_ms` (`onset_ms` = the `transitions.onset` rule, 10 % /
   5 ms; `onset()` hard-codes `engine.SR`, so add an optional `sr=` parameter, defaulting to SR so callers are unchanged) and write `pcm_s24le` WAV through soundfile (no ffmpeg needed for our own floats).

Category profiles (`soundlib.CATEGORIES`):

| category | kind | target | head pre-roll | default fade out | max saved length | default `has_voice` |
|---|---|---|---|---|---|---|
| hit | one-shot | -12 LUFS-M max | 3 ms | 15 ms | 60 s | no |
| whoosh | one-shot | -16 | 20 ms | 30 ms | 60 s | no |
| comedy | one-shot | -14 | 5 ms | 30 ms | 60 s | no |
| meme | one-shot | -14 | 5 ms | 30 ms | 60 s | yes |
| horror | one-shot | -16 | 20 ms | 200 ms | 60 s | no |
| human | one-shot | -16 | 30 ms | 60 ms | 60 s | yes |
| phone-ui | one-shot | -18 | 3 ms | 15 ms | 60 s | no |
| vehicle | one-shot | -18 | 20 ms | 100 ms | 60 s | no |
| nature | one-shot / bed (> 8 s) | -20 / -28 LUFS-I | 20 ms | 100 ms | 600 s | no |
| other | one-shot | -16 | 10 ms | 30 ms | 60 s | no |
| ambience | bed | -30 LUFS-I | 50 ms | 300 ms | 600 s | no |
| music | bed | -24 LUFS-I | 50 ms | 300 ms | 600 s | no |

**Calibration (stage S1):** before freezing the table, measure the comedy and horror presets' built-in hit, whoosh
and sting recipes with the same meter. Then set the targets so a library sound at 0 dB lands within 3 LU of the
built-in sound of the same role. Write the measured numbers into a comment next to the table. The engine's
voice-priority pass (`sound.enforce_priority`) and the -14 LUFS master still run unchanged after this.

### 2.8 Auto trim (suggestion at draft time; also used when `auto_trim` is set)

* 10 ms RMS windows. `thr = max(-60 dBFS, loudest window - 45 dB, noise floor + 8 dB)`, where the noise floor is
  the 10th percentile window.
* Start = the first window above `thr`, minus the category pre-roll. End = the last window above `thr` plus 80 ms
  (300 ms for beds).
* A sound whose suggested length is < 30 ms is not trimmed. It gets the warning `too_short`.
* The suggestion is returned to the UI as `suggest.trim = [start, end]`, so the trim slider starts there.

### 2.9 Duplicates

`content_sha` = sha256 of the decoded source's int16 PCM bytes (whole decode window, before any edit). Draft
creation looks it up in the index. On a match, `duplicate_of: {id, name}` comes back and the UI offers "Skip" or
"Keep both". Save refuses (409) unless `allow_duplicate: true`. The same file inside a zip and uploaded alone is
caught. The same sound in another container (mp3 vs m4a) is not, and that is fine. Inside one request, two files
with the same `content_sha` give one draft plus the warning `duplicate_in_batch`.

---

## 3. Safe decoding (`app/api/sound_import.py`)

### 3.1 Limits (`app/api/config.py`, new)

```python
SOUND_MAX_UPLOAD = 500 * MB          # one file (phone videos are big; only the audio track is read)
SOUND_MAX_FILES = 50                 # files per request
SOUND_ZIP_MAX_ENTRIES = 300          # sound zips (safety.check_zip max_entries)
SOUND_ZIP_MAX_TOTAL = 1024 * MB      # uncompressed total; MAX_ZIP_RATIO bomb guard as today
SOUND_MAX_INPUT_S = 3 * 3600         # probed duration above this -> refused ("cut it shorter first")
SOUND_DECODE_WINDOW_S = 600          # at most 10 min decoded, from `offset`
SOUND_MIN_S = 0.05                   # shorter decoded audio -> refused
SOUND_PROBE_TIMEOUT_S = 20
SOUND_DECODE_TIMEOUT_S = 120
SOUND_DECODE_CPU_S = 120             # RLIMIT_CPU of the ffmpeg child
SOUND_DECODE_FSIZE = 200 * MB        # RLIMIT_FSIZE of the ffmpeg child (600 s x 48 kHz x 2 B = 57.6 MB)
SOUND_MAX_RECORDING_S = 120          # recorder upper bound (UI default 30)
SOUND_DRAFT_TTL_S = 48 * 3600
SOUND_MAX_DRAFTS = 200
SOUND_LIBRARY_MAX = 5000
SOUND_DEMUXERS = ("wav", "w64", "aiff", "mp3", "aac", "flac", "ogg", "mov", "matroska", "webm", "amr", "amrnb",
                  "amrwb", "caf", "asf", "au", "ac3", "eac3", "mpegts")   # mpegts: some phone recorders
SOUND_DECODERS = (... see 3.3 ...)
```

### 3.2 Flow per file

1. `save_upload(upload, work/"in.bin", SOUND_MAX_UPLOAD)`. The bytes are streamed to the temp dir under
   `jobs/tmp/sndimp_<rand>/` as `in.bin`. The original file name is **never** used as a path. It is kept as text
   only (`original_name`, at most 120 chars, control characters removed, `PurePosixPath(name).name`, so `../../x.wav`
   becomes `x.wav`).
2. **Probe** (3.3). We need format name, duration and at least one audio stream. Otherwise the file is refused with a
   plain error (3.5).
3. **Decode** (3.3) to `out.part.wav`, 48 kHz mono s16, at most `SOUND_DECODE_WINDOW_S` from `offset`. The output
   is checked: it exists, is >= 100 bytes and `duration >= SOUND_MIN_S`.
4. Read with soundfile. Check `peak > -54 dBFS` (else refused: "silent"). Compute `content_sha`, the clipped
   fraction (warning `clipped` when > 0.1 % of samples are at full scale), suggestions (2.8, 4.4) and peaks.
5. Move into the draft dir. `in.bin` is deleted in `finally`.

### 3.3 Command lines (always an argv list, never a shell; env = `{"PATH": "/opt/homebrew/bin:/usr/bin:/bin",
"LC_ALL": "C"}`; `cwd` = the work dir; `stdin=subprocess.DEVNULL`; `preexec_fn` sets `RLIMIT_CPU` and `RLIMIT_FSIZE`
(and `os.setsid` so a timeout kills the group); `timeout=` as in 3.1)

```
WL = ",".join(SOUND_DEMUXERS)

# probe
ffprobe -hide_banner -v error -protocol_whitelist file,pipe -format_whitelist WL
        -show_entries format=format_name,duration,size:stream=index,codec_type,codec_name,sample_rate,channels,duration
        -of json in.bin

# decode (DEMUX = first name of format_name, e.g. "mov" from "mov,mp4,m4a,3gp,3g2,mj2"; AIDX = first audio stream index)
ffmpeg -nostdin -hide_banner -v error -protocol_whitelist file,pipe -format_whitelist WL
       -codec_whitelist DECODERS -max_streams 32
       [-ss OFFSET] -t 600 -f DEMUX -i in.bin
       -map 0:AIDX -vn -sn -dn -map_metadata -1 -map_chapters -1
       -ac 1 -ar 48000 -c:a pcm_s16le -fs 200M -f wav -y out.part.wav
```

* `-format_whitelist` was checked on this Mac (ffmpeg 9.1). `concat` lists and `.m3u8` files are refused, and m4a,
  ogg/opus, caf, wma and mp4-with-video probe fine with the list above.
* `DECODERS`: `pcm_s8,pcm_u8,pcm_s16le,pcm_s16be,pcm_s24le,pcm_s24be,pcm_s32le,pcm_s32be,pcm_f32le,pcm_f32be,
  pcm_f64le,pcm_f64be,pcm_alaw,pcm_mulaw,adpcm_ima_wav,adpcm_ms,mp3,mp3float,mp2,mp2float,aac,aac_fixed,aac_at,alac,
  alac_at,flac,vorbis,opus,libopus,amrnb,amrwb,amr_nb_at,wmav1,wmav2,wmapro,ac3,eac3,gsm_ms`. The S1 format test
  must pass with this list. If a real phone file is refused for a missing decoder, review it and add it with a test.
* Duration: `format.duration` or the audio stream's `duration`. Missing or > `SOUND_MAX_INPUT_S` -> refused.
  Longer than the decode window -> decoded and given the warning `long_input` ("Only 10 min from 00:00 were loaded.
  Set *Start at* to load another part.").
* Nothing from the file is executed. Metadata, cover art and chapters are dropped (`-map_metadata -1`,
  `-map_chapters -1`, `-vn`).

### 3.4 Zips

`POST /api/sounds/drafts` accepts `.zip` files among the uploads: `safety.extract_zip(z, work/"zip", allowed_exts=
SOUND_EXTS, ignore_unknown=True, unique_names=True, max_entries=SOUND_ZIP_MAX_ENTRIES, max_total=
SOUND_ZIP_MAX_TOTAL)`. This keeps the existing traversal, absolute path, symlink, encryption, bomb ratio and
declared-size checks. Junk (`__MACOSX`, `._*`) is skipped. `SOUND_EXTS` is a broad list (`.wav .wave .bwf .w64 .aif
.aiff .aifc .mp3 .m4a .m4b .aac .adts .flac .ogg .oga .opus .amr .awb .3gp .3g2 .webm .weba .caf .wma .asf .au .snd
.mp4 .mov .mkv .mka .ac3 .ts`). It only decides which entries are tried. Each entry then goes through 3.2 steps 2-5.
Nested zips are skipped with a note. Each entry is named `zip:<entry path>` in errors. Each entry gets `how: zip`.

### 3.5 Errors (plain English; `UnsafeError` -> 400, `TooLarge` -> 413)

| Case | Message |
|---|---|
| empty upload | "This file is empty." |
| over the size limit | "This file is too large (limit 500 MB)." |
| probe fails / format not on the whitelist | "Reel Studio cannot read this file as sound or video (it looks like `<format or 'unknown'>`)." |
| no audio stream | "This file has no sound in it (a video without an audio track?)." |
| too long | "This file is 3 h 20 min long. Cut it to under 3 hours first." |
| decoder not allowed / decode error / timeout | "The sound in this file could not be decoded (`<last ffmpeg line, at most 200 chars>`)." |
| silent | "The sound is silent. Check the volume or the microphone." |
| too short | "The sound is shorter than 0.05 s." |
| zip: unsafe entry / too many / bomb | the existing `check_zip` messages |

In a multi-file request, one bad file never fails the others. The response lists per-file errors (4.2).

---

## 4. API

New module `app/api/sounds.py` (library, drafts, usage, episode sfx edits) and `app/api/sounds_api.py` (an
`APIRouter`, included in `main.py` with `app.include_router(sounds_api.router)`, so the existing `local_only`
middleware and exception handlers apply). Engine logic lives in `engine/soundlib.py` (section 5.1). The engine never
imports the app. `config.API_VERSION` goes from 3 to **4**, so an old API makes the UI ask for a restart. All ids
are checked with `SOUND_ID_RE` / `DRAFT_RE` before any path is built. Paths come only from `safety.safe_join`.

### 4.1 Library

| Method, path | Request | Response | Errors |
|---|---|---|---|
| `GET /api/sounds/meta` | - | `{categories: [{id, label, kind, target, has_voice}], licences: [{id, label, bake, credit}], sources: [...], origins: [{id, label}], limits: {...}, speech_cleanup: {available: bool, why: str}}` | - |
| `GET /api/sounds` | query `q`, `category` (repeatable), `tag` (repeatable), `origin` (`own,free-library,copied,builtin`), `genre`, `bake` (`yes,never`), `sort` (`new,name,used`), `limit` (<= 100, default 30), `offset` | `{total, sounds: [summary], facets: {categories: {id: n}, tags: {tag: n}, origins: {id: n}}}`. Summary: `id, name, category, tags, genres, duration, origin_kind, licence, bake, credit_required, has_voice, ai_catalog, gain_db, created, used: n, builtin: bool, audio: "/api/sounds/<id>/audio?v=<sha8>"`. Built-ins are included unless `origin` excludes them | 400 bad filter |
| `GET /api/sounds/{sid}` | - | full entry + `used_in: [{ep, title, shots: [shot ids]}]` | 404 |
| `GET /api/sounds/{sid}/audio` | `?v=` cache buster | `FileResponse(files/<id>.wav, media_type="audio/wav")`. Built-in: synthesized at `engine.SR` once into `sound_cache/builtin/` (ambience: 10 s) | 404 |
| `GET /api/sounds/{sid}/peaks` | `bins` (100-2000, default 600) | `{duration, peaks: [[min, max], ...]}` (cached by sha) | 404 |
| `PATCH /api/sounds/{sid}` | any of `name, category, tags, genres, description, has_voice, gain_db, ai_catalog, origin: {kind, source_name, licence, url, author, credit, copied_from, rights: {override, note}}` | updated entry. A **category change re-processes** `files/<id>.wav` from `source/` with the stored `edit` (a new target and new fades when they were defaults). `bake`, `credit_required` and `updated` are recomputed | 400 validation (with field names), 404, 400 "Built-in sounds are read-only" |
| `POST /api/sounds/{sid}/reedit` | - | a draft made from `source/<id>.wav` with the stored `edit`, `meta.replace = sid` -> `{draft}` (4.2) | 404, 409 "source missing (sound imported before re-editing existed)" |
| `GET /api/sounds/{sid}/usage` | - | `{used_in: [...]}` | 404 |
| `DELETE /api/sounds/{sid}` | `?force=false` | not used: moved to `trash/` -> `{deleted: sid}` | **409** `{detail: "Used in 2 reels", used_in: [...]}` when used and `force` is false; with `force=true` it is trashed anyway and those reels then show a validation error naming the missing id (with the "restore" hint) |
| `POST /api/sounds/{sid}/restore` | - | restores the newest trash copy -> entry | 404, 409 id taken |

Usage scan: `sounds.usage()` parses every episode (`store` listing, `yaml.safe_load`) and collects
`shots[].sfx[].sound`. It is cached by the `(name, mtime_ns, size)` of the files in `episodes/`. Episodes in
`samples/` are not scanned.

### 4.2 Drafts (import and record)

| Method, path | Request | Response | Errors |
|---|---|---|---|
| `POST /api/sounds/drafts` | multipart `files` (1..50; audio, video or `.zip`), form `how` (`upload` \| `recording`), optional `offset` (s, for long videos) | `{drafts: [draft], errors: [{file, message}]}` (200 even when some files fail; 400 only when **all** fail) | 413 one file over the limit (only that file is in `errors`; the request goes on) |
| `GET /api/sounds/drafts` | - | `{drafts: [draft]}` newest first (expired swept) | - |
| `GET /api/sounds/drafts/{did}` | - | `draft` | 404 |
| `GET /api/sounds/drafts/{did}/audio` | `variant=source\|cleaned\|preview`, `h=<hash12>` for preview | wav | 404 |
| `GET /api/sounds/drafts/{did}/peaks` | `bins` | as 4.1 | 404 |
| `POST /api/sounds/drafts/{did}/preview` | `{category, edit}` | `{hash, audio: "/api/sounds/drafts/<did>/audio?variant=preview&h=<hash>", duration, peak_dbfs, lufs_m_max, lufs_i, warnings}`. Cached per `(edit, category)` hash; runs in the threadpool | 400 edit out of range, 404 |
| `POST /api/sounds/drafts/{did}/cleanup` | `{mode: "speech"}` | `{job}`: a job on the **gpu** queue (so `config.GPU_LOCK_CMD`, i.e. `REEL_GPU_LOCK_CMD` / `lab/tools/gpu_lock.py`, wraps it, like every gpu job) running `workers/clean_audio.py` with `cfg = pipeline.clean_cfg("normal")` and `engine: "dfn"`, `sample_rate: 48000`, trim off, writing `cleaned.wav` | 409 "Speech cleanup needs the voice cleaner (Setup: Svara environment)" when DeepFilterNet is unavailable; 404 |
| `POST /api/sounds/drafts/{did}/save` | 4.3 | **201** `{sound: entry, warnings}` | 400 validation; 404; **409** `{detail, duplicate_of}`; 409 replace target missing; 507 library full (`SOUND_LIBRARY_MAX`) |
| `DELETE /api/sounds/drafts/{did}` | - | `{deleted}` | 404 |

`draft` = `{draft_id, created, how, original_name, original_format, duration, sample_rate_in, channels_in,
peak_dbfs, clipped_fraction, warnings: [code], messages: [text], duplicate_of: {id, name} | null, replace: sid |
null, has_cleaned: bool, suggest: {name, category, tags, trim: [s, e], has_voice}, audio: url, peaks_url}`.

Suggestions (`sounds.suggest(original_name, duration)`): the name comes from the file stem (`IMG_1234`, `Recording
12`, `New Recording 3`, `WhatsApp Audio 2026-...`, `PTT-...` give "Sound <n>"). Then category keywords
(`chappal|slap|punch|thud|hit -> hit`, `whoosh|swish|swoosh -> whoosh`, `laugh|cry|gasp|burp|snore|scream -> human`,
`rain|bird|wind|water -> nature`, `horn|auto|car|bike|train -> vehicle`, `ring|notification|ping|typing ->
phone-ui`, `ghost|horror|creak -> horror`, `crowd|street|room|traffic -> ambience`, else `other`; a duration >
20 s gives `ambience`). Tags are the remaining name words that are not stop words.

Warning codes (with `messages` text from `sounds.WARNING_TEXT`): `clipped`, `quiet` (peak < -30 dBFS: "Very quiet:
hold the phone closer or turn it up"), `long_input`, `too_short`, `duplicate_in_batch`, `denoise_no_profile`,
`gain_capped`, `video_audio` ("Sound taken from a video file").

### 4.3 Save request (`SaveSound`, pydantic)

```json
{
  "name": "Chappal hit", "category": "hit", "tags": ["chappal", "slap"], "genres": ["comedy"],
  "description": "Leather slipper on a pillow", "has_voice": false, "gain_db": 0,
  "origin": {"kind": "free-library", "source_name": "Freesound", "licence": "cc-by",
             "url": "https://freesound.org/s/12345/", "author": "someone", "credit": null,
             "copied_from": null, "rights": {"override": false, "note": null}},
  "ai_catalog": null,
  "edit": {"start": 0.118, "end": 0.53, "auto_trim": false, "fade_in_ms": 2, "fade_out_ms": 15, "gain_db": 0,
           "denoise": "off", "use_cleaned": false, "normalise": true},
  "replace": null,
  "allow_duplicate": false
}
```

Validation (400 with a list of `{field, message}`):
* `name` is 1-60 chars. `category` is in the list. `tags` <= 12 and each matches the pattern. `genres` are known
  presets. `description` <= 120.
* `edit.start >= 0`, `edit.end > start + 0.03` and within the source. The result after trim must be <= the category's
  max length. `fade_in_ms` is 0-2000, `fade_out_ms` 0-5000, `gain_db` -24..12, `denoise` is in the enum, and
  `use_cleaned` needs `cleaned.wav`.
* `origin.kind` is `own | free-library | copied`. Free-library needs `source_name` and `licence`. A licence with
  `credit` needs `author` and `url`, and a credit is generated if empty. Copied needs `copied_from` (at least 3
  chars). `rights.override` needs `rights.note` (at least 5 chars), and the date is set by the server.
* `replace`: the id must exist and must equal the draft's `meta.replace`. The id, `created` and `origin.how` stay;
  `origin.how` becomes `reedit` only for brand-new saves from a re-edit.
* The new id comes from the name (2.2). The response returns it.

Write order (all under the library lock): process into `sounds/files/.<id>.tmp.wav`; copy the source into
`sounds/source/.<id>.tmp.wav`; `os.replace` both; write the index atomically; delete the draft. If any step fails,
the temp files are removed and the index is untouched.

### 4.4 Using sounds in a reel (episode edits)

| Method, path | Request | Response | Errors |
|---|---|---|---|
| `GET /api/episodes/{ep}/sfx` | - | `{genre, shots: [{id, n, speaker, dialogue, sfx: [{i, kind: sound\|name\|file\|recipe, sound, name, file, label, at, gain_db, repeat, bake, playable_url}]}], sounds_missing: [ids]}` | 404 |
| `POST /api/episodes/{ep}/shots/{shot_id}/sfx` | `{sound: id}` or `{name: preset-or-synth}`, `at` (float, -60..60; negative = from the end), `gain_db` (-24..12, default = the sound's `gain_db`) | `{shot, sfx: [...], warnings}`. Appends `{sound: id, at: 1.2, gain_db: -3}` (`gain_db` is left out when 0). A `builtin.<genre>.<name>` of the reel's own genre is written as `{name: <name>}`, `builtin.synth.<t>` as `{name: <t>}`, and another genre's as `{sound: builtin.<genre>.<name>}` | 404 shot/sound; 400 bad at/gain; 409 while a render of this reel is running (`busy(episode=ep, kind="render")`) |
| `PATCH /api/episodes/{ep}/shots/{shot_id}/sfx/{i}` | `{expect: {sound\|name\|file: value}, at?, gain_db?}` | as above | 404; **409** when `expect` does not match entry `i` (the episode changed meanwhile) |
| `DELETE /api/episodes/{ep}/shots/{shot_id}/sfx/{i}` | `?expect_sound=` / `?expect_name=` | as above | 404, 409 |
| `GET /api/episodes/{ep}/cues` | `variant` (`uncensored` default) | `{cues: [...], credits: [...], cues_text, credits_text}` from the last render's `.sound.json` (5.4) | 404 no render |

Edits load the episode with `store.load_episode`, change only that shot's `sfx` list, and save with
`store.save_episode` (validation warnings are returned). Then `director.kick(ep)`, like `put_episode`. Other keys
are never touched.

---

## 5. Engine

### 5.1 `engine/soundlib.py` (new, about 450 lines; pure engine: numpy, scipy, soundfile, json; no app imports)

```python
LIB = "sounds"                                     # under the data root
CATEGORIES = {...}                                 # 2.7 table
LICENCES = {...}                                   # 2.6 table
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
def lib_dir(root) -> Path
def index(root) -> dict                            # {id: entry}; cached by (mtime_ns, size) of index.json; bad entries skipped + warned once
def get(sid, root) -> dict | None
def bake_of(entry) -> "yes" | "never"
def credit_of(entry) -> str | None
def is_builtin(sid) -> bool
def builtins(root) -> list[dict]                   # virtual entries (genre presets, synth types, ambience)
def builtin_recipe(sid, root) -> dict | None       # builtin.<genre>.<name> -> preset recipe; builtin.synth.<t> -> {"type": t}
def resolve(entry, R) -> dict                      # see 5.2; {"clip": np.ndarray|None, "cue": dict|None, "info": dict}
def clip(sid, root) -> np.ndarray                  # LRU (16 items) of audio.load_any(files/<id>.wav) at engine.SR
def nearest(sid, root, n=3) -> list[str]           # difflib over library ids + names + builtin ids
def reserved_ids(root) -> set[str]
# importer helpers (also used by the app)
def process(source_f32_48k, edit, category) -> tuple[np.ndarray, dict]
def suggest_trim(a, sr, category) -> tuple[float, float]
def measure(a, sr) -> dict
def denoise(a, sr, level, profile_from=None) -> tuple[np.ndarray, list[str]]
def write_index(root, data)                        # atomic + .bak + fcntl lock
def sounds_sha(episode, root) -> str | None        # hash of {id: (sha256, bake)} for the sounds an episode uses; None if none
```

### 5.2 Resolution rules (shot `sfx` entries; format 2 `sound.build` **and** format 1 `render.build_audio`)

A new helper `render._sfx_audio(e, R) -> (clip | None, info)` replaces the two direct
`audio.synth(_recipe(e, preset), R["bases"])` calls in the shot-sfx loops. `_recipe` stays as it is for `name`/`file`.

1. `file:` -> unchanged (`resolve_asset`, now with the `sounds/`/`jobs/` guard from 2.1).
2. `sound: builtin.synth.<type>` -> `{"type": type}` plus the entry's recipe keys -> `audio.synth`.
3. `sound: builtin.<genre>.<name>` -> `copy.deepcopy(load_preset(genre).sfx[name])` (a string recipe is a file
   path, as `_recipe` handles today) -> `audio.synth`.
4. `sound: <library id>`:
   * Missing -> the schema already reported an error (5.3). At render time this raises `AudioError("sound '<id>' is
     not in My sounds (nearest: a, b, c)")`.
   * `bake == "never"` -> **no audio**. `info.cue = {sound, name, origin, copied_from, shot, at}` is collected.
   * Otherwise -> `soundlib.clip(id)`. A `sha256` mismatch with the file (edited outside the app) gives a warning,
     and the plan records the actual sha.
5. `name:` -> unchanged (preset name, then synth type). For a `name` that is neither but **is** a library id: the
   schema warns "use `sound: <id>`" and the engine resolves it as `sound:`. Old episodes keep their behaviour,
   because no library id can equal a preset name or synth type (2.2).
6. `sound` together with `name`/`file`/`type` -> schema error.

Level: `g = gain * 10 ** (gain_db / 20)`. `gain` is the existing linear key and `gain_db` is new. Both apply to
**every** sfx kind (name/file/sound). `vol` stays a recipe parameter. `repeat`, `every` and `snap` work for `sound:`
like any sfx. Placement: library files are already aligned to their onset (pre-roll <= 50 ms), and the existing
`trn.onset(a)` beat-snap logic applies unchanged.

Stems: library one-shots go on the **sfx** stem, like any shot sfx. Ducking, the climax quiet,
`enforce_priority`, the master and `sound_gate` stay unchanged. Format 1 mixes them into its single mix.

### 5.3 Schema (`engine/schema.py`)

* `SFX_KEYS += {"sound", "gain_db"}`.
* Normalisation (`_norm` sfx): a bare string stays `{"name": x}` (unchanged).
* Checks, per shot sfx:
  * `sound` must be a string. It is a builtin id that exists, or a library id in `soundlib.index(root)`. Otherwise:
    `"<where>: sfx sound '<x>' is not in My sounds or the built-in sounds. Nearest: a, b, c"` (**error**).
    Validation without a root (`with_root=False`) skips the library lookup and keeps the format check.
  * A `bake: never` sound gives a **warning**: `"sfx sound '<id>' is copied / not cleared: it will not be in the
    video; the render lists it as a cue to add in Instagram / YouTube"`.
  * `gain_db` must be a number in -40..+20 (error outside). Warning outside -24..+12.
  * Rule 6 of 5.2 (error).
* `tools/gen_format_doc.py` regenerates SCHEMA (the `sfx[]` key list). It must **not** read the user library: the
  OPTIONS block gets the line "My sounds: `sound: <id>` (ids from the Sounds window / pack_kit catalog)" as fixed text.

### 5.4 Cues and credits (render outputs)

* `sound.build` (format 2) gathers `cues`. For each one it also **makes room**: music and ambience are ducked by
  `duck_db` over `[t, t + duration of the sound]` (+0.1 s on each side). The window uses the same gain-curve helper
  as the voice ducking. Nothing else changes.
* `info["cues"] = [{t0, t1, shot, shot_id, sound, name, category, copied_from, gain_db, near: "<speaker>: <first 6
  words of the line>"}]`, `info["credits"] = [credit lines of the cc-by / zapsplat sounds used]`,
  `info["sounds"] = [{id, sha256, bake}]`. Each sfx event in the plan gains `sound: <id>` and `gain_db`.
  Cue events go into `events` as `{"kind": "cue", ...}`.
* `write_stems` writes `<video>.cues.txt` when cues exist and `<video>.credits.txt` when credits exist, next to
  `.sound.json`. The `.part` stem is stripped, as `sound_path` does. The legacy renderer writes the same two files
  from its own list (format 1 has no plan json; the cue list goes into the render `info` too).
* `<video>.cues.txt` format (times `mm:ss.d`; the owner places them by eye in the phone editor):

```
Sounds to add in the app: pappu_ep07 (uncensored, 31.4 s)
These sounds are NOT in the video (copied or not cleared). Add them in Instagram (Edits / Reels editor:
"Import audio" takes the sound of any phone video of 5 s or more) or in YouTube Shorts.
Keep the Short under 60 s if you add any in-app music.

00:05.2 - 00:06.7  shot 05_pappu (after Pappu: "arre yaar main toh bas...")  "Fahh shout"  from: Instagram reel @x  volume -3 dB
```

* `tasks.render_job`: the job message adds "· 2 sounds to add in the app" when cues exist.
* **Render freshness:** `pipeline.render_expect` gains `"sounds_sha": soundlib.sounds_sha(data, root)` and
  `RENDER_KEYS` gains `"sounds_sha"`. An episode without library sounds gives `None`, which equals the missing key
  in old records, so **existing videos do not go stale**. Re-editing a used sound (new sha), or flipping its bake,
  marks the reel "Out of date", and autopilot re-renders it.

### 5.5 Unchanged contracts (compatibility)

* `{name: x}`, `{file: sfx/x.wav}`, bare strings, `gain`, `vol`, recipe keys, `repeat`/`every`/`snap`: no change in
  output for any existing episode. The golden and legacy SSIM tests must stay green. The plan json gains keys only
  when library sounds are used.
* Pack zips' `sfx/<file>` stay pack assets in `assets/user/<ep>/sfx/`. Packs never write to `sounds/`.
* The engine headers saying "no copied sounds" are rewritten to: "generated in code, user files, or sounds from
  My sounds; sounds marked copied are never mixed in (they become cues)".

### 5.6 Built-in sounds in the browser

`soundlib.builtins(root)` lists:
* every preset's `sfx` recipes as `builtin.<genre>.<name>` (category guess from the name: `whoosh*` -> whoosh;
  `thud, hit, slam, punch, boom` -> hit; `boing, pop, honk` -> comedy; `heartbeat, sting, drone` -> horror;
  `beep, ding, ping` -> phone-ui; else other);
* the synth types as `builtin.synth.<type>` with default parameters;
* `sound.AMBIENCE` beds as `builtin.ambience.<id>`. These are **audition only**: "Add to shot" is replaced by the
  hint "used automatically by locations; per shot: `sound: {ambience: <id>}`".

They are read-only and always `bake: yes`. Their previews are rendered once per recipe hash into
`jobs/sound_cache/builtin/`.

---

## 6. Packs and the catalog

### 6.1 Pack v3 (`app/api/pack_reel.py norm_sfx`, `app/api/pack_vocab.py`)

* `Vocab` gains `my_sounds` (`{id: {name, category, tags, bake, ai_catalog}}`, from `<settings.root>/sounds/
  index.json`) and `builtin_sounds` (the ids from 5.6). `_sig()` adds the `(mtime_ns, size)` of `sounds/index.json`.
  `version()` includes the sorted library ids, so the catalog version changes when sounds are added.
* `norm_sfx` resolution order (where `n` = `sound` or else `name`):
  1. `file:` -> unchanged.
  2. `x.sound` (or `x.name`) is a library id -> `{sound: id, at, gain_db?}`. A `bake: never` sound -> also W
     `R03` "sound '<id>' is copied / not cleared: it becomes a cue, not part of the video".
  3. `builtin.<genre>.<name>` / `builtin.synth.<t>` -> as 4.4 (own genre -> `name`).
  4. Preset name or synth type -> `{name}` (today's behaviour; `{sound: boom}` in old packs still means the preset
     `boom`).
  5. Another genre's recipe -> F `R03` (today).
  6. Fuzzy: `difflib.get_close_matches(n, preset names + synth types + library ids + library names (slugged), 1,
     0.8)` -> F `R03` "sfx '<n>' -> '<match>'".
  7. Else W `R03` dropped. The message lists the genre's names **and** up to 5 library ids with the closest
     name/tags.
* `gain_db` passes through (numbers or `"-3dB"` strings; anything else -> F dropped with `S07`-style wording).
* Line-level `sfx` (O1) goes through the same function.

### 6.2 `tools/export_catalog.py`

* New option `--sounds PATH` (default `<root>/sounds/index.json`). It works like `--voices`: when the file is
  missing, the `my_sounds` list of the existing `pack_kit/catalog.json` is kept, so `tests/test_pack_kit.py` and
  `--check` keep working in a checkout without user data. `build(root, voices_path, design_dir, sounds_path=None)`
  keeps its old positional signature.
* `catalog.json` gains `"my_sounds": [{"id", "name", "category", "tags", "description"}]`, sorted by id. Only
  entries with `ai_catalog: true` **and** `bake: yes` are listed. Copied or private sounds never appear unless the
  owner ticked the rights override **and** left "show in AI catalog" on.
  `engine.sound` gains `"sfx_forms": ["{name, at}", "{file: sfx/<file>, at}", "{sound: <my sound id>, at,
  gain_db}"]`.
* `CATALOG.md` gains a section after the sound values:

```
## My sounds (the owner's library: write sfx: [{sound: <id>, at: "1.2s", gain_db: -3}])
- chappal-hit — Chappal hit (hit; chappal, slap): leather slipper on a pillow
...
```

  At most 120 lines. Beyond that: one line per category with its ids (`hit (34): chappal-hit, ...`) up to the
  CATALOG.md size target in PACK_V3_SPEC 10.2. `PASTE_SHORT.md` gets only `My sounds: 48 (hit 12, human 9, ...);
  ids in CATALOG.md` to stay under 30 KB.
* `pack_kit/PROMPT.md`, sfx rule: "sfx: a name from the genre's list, or a My sounds id as `{sound: <id>, at,
  gain_db}`. Never name a film, song or meme clip: the owner adds those in the app."
* The committed `pack_kit/*` is regenerated in the worktree. There is no library there, so the committed
  `my_sounds` is `[]` and the section says "(none yet)".

---

## 7. UI (Streamlit)

New `app/ui/studio_ui/dialogs_sound.py` (the Sounds dialog), `app/ui/studio_ui/recorder.py` (the recorder
component) and CSS in `theme.css` (prefix `snd-`). The dialog is registered like `dialogs_cast`:
`DIALOGS = ("sounds", "sound_delete")` and `show()`, dispatched from `dialogs.show_pending`. `open_dialog("sounds",
ep=ep, view=..., shot=...)`.

### 7.1 Where it opens

| Place | Control | Opens |
|---|---|---|
| Top bar (`page._run`, `rs_top`, after "New reel") | button **Sounds** (`key="rs_sounds"`, `:material/library_music:`) | `view="library"` |
| Step 5 Sounds card (`sec_sounds.render`) | button **Add sounds to this reel** (`key="ep_sounds"`); **Upload or record a sound** | `view="reel"` / `view="add"` |
| Video card (`sec_render.player`, under the stats) when the last render has cues or credits | "**2 sounds to add in the app**" warn line + popover (`key="vid_cues"`) with `st.code(cues_text)`; "Credits" popover with `st.code(credits_text)` | - (data from `GET /api/episodes/{ep}/cues`) |

### 7.2 Sounds dialog (`@st.dialog("Sounds", width="large")`)

Top: `st.segmented_control` with views **This reel** (only with a reel) · **Library** · **Add sounds**. The default
comes from the dialog args. An **Edit** sub-view replaces the content while a draft is being edited (state in
`st.session_state["snd"]`), with a "Back" button.

**Library view**
* Search box, category `st.pills` (multi), origin select (All · My recordings · Free library · Copied · Built-in),
  tag multiselect (facets), sort (Newest · Name · Most used). 15 rows per page with Prev/Next.
* Row: name (bold) + id (small mono), category chip, badges (`Built-in`, `Mine`, licence such as `CC0` or `CC BY:
  credit`, red `Cue only` for `bake: never`, `Rights noted` when overridden), duration, "used in N reels",
  `st.audio(url)`.
* Row actions (popover `⋯`): **Add to reel** (inline: shot select labelled `03 · Pappu: "Arre yaar…"`, At (s,
  step 0.1, negative = from the end), Volume slider -24..+12 dB (default = the sound's `gain_db`), Add -> POST 4.4,
  then a toast). The others are for library sounds only: **Name and tags** (inline form: name, category, tags, genres,
  description, has voice, origin fields, rights override + note, "Show in AI catalog", default volume -> PATCH),
  **Edit sound** (POST reedit -> Edit view) and **Delete sound** (opens `sound_delete`: "Used in: reel A (shots 03, 07),
  reel B. Deleting breaks those reels until you remove it or restore it." Buttons **Delete anyway** / Cancel; when
  unused: "Move to trash").
* When a target shot came in through the dialog args (from This reel's "+ Add sound"), the Add row is preselected
  with that shot.

**Add sounds view** (two columns)
* **Upload**: `st.file_uploader("Sound files, videos or a zip", type=None, accept_multiple_files=True)`, an optional
  "Start at (mm:ss)" field for long videos, and an **Import** button (`flow.act` POST, timeout 600). Results:
  per-file errors listed, then the drafts.
* **Record**: the recorder component (7.3).
* **Drafts list** (from `GET /api/sounds/drafts`): name, duration, warnings, duplicate notice ("Already in My sounds
  as 'Chappal hit'": Skip / Keep both), **Edit & save**, Discard.

**Edit view (a draft)**
* Waveform: inline SVG from `peaks` (no new dependency), with the kept region shaded, plus the source player.
* **Trim**: `st.slider` range (step 0.01 s) starting at `suggest.trim`; toggle **Auto trim**; number inputs Fade in /
  Fade out (ms); slider **Volume** (-24..+12 dB); segmented **Noise reduction** Off · Light · Strong (help: "for
  sounds recorded from a phone speaker"); button **Speech cleanup (AI)** (only when available; help: "only for
  spoken meme lines: it removes non-speech sounds"). It starts the job, shows progress, then a "Use cleaned version"
  toggle. **Preview the edit** button -> `st.audio` of the preview with its loudness and warnings.
* **Details form**: name, category, tags (`st.multiselect(accept_new_options=True)` from existing tags), genres,
  one-line description, has voice.
* **Where is it from?** (radio): *My own recording* · *Free sound library* · *Copied from a video, film or someone's
  reel*.
  * Free library: source select, licence select (labels from `/api/sounds/meta`; a "never" licence shows the red
    note "Not cleared for monetized reels: it will be kept out of videos"), page URL, author, credit line (filled
    for CC BY).
  * Copied: "Where from?" text, an info box ("Kept out of your videos. When you use it, the render lists the exact
    time so you can add it in Instagram or YouTube."), checkbox **I have the rights to use this sound in my
    videos**, and a required note ("who gave permission / where you bought it").
* **Save sound** (and, with a reel open, **Save and add to reel**, which goes to Library with the Add row open). A 409
  duplicate shows "Keep both" (`allow_duplicate`).

**This reel view**
* One block per shot: `03 · Pappu: "…"`. Its sfx rows: label (built-in name / file / My sound name + badges), At,
  Volume, a play button (small `st.audio`), **Save** (PATCH with `expect`), **Remove** (DELETE with `expect`).
  "+ Add sound" switches to Library with `shot` set.
* Bottom: "Copied sounds: not inside the last video" (the cue sheet of the last render, in the owner's words: `dialogs_sound.human_cues`), and the credits.

### 7.3 Recorder component (`recorder.py`)

`st.components.v2.component("rs_sound_recorder", html=..., css=..., js=...)` (Streamlit 1.68 here has
`components.v2`). It renders in the page itself (not an iframe), on `http://127.0.0.1:<port>`, which counts as a
secure origin for `getUserMedia`.

JS behaviour:
* `navigator.mediaDevices.getUserMedia({audio: {echoCancellation: false, noiseSuppression: false,
  autoGainControl: false, channelCount: 1, sampleRate: 48000, deviceId}})`. A device `<select>` comes from
  `enumerateDevices()` (labels appear after the first permission).
* `new AudioContext({sampleRate: 48000})`. An AudioWorklet (inline Blob URL) copies Float32 frames. An
  `AnalyserNode` drives the **level meter** (peak dBFS bar, green/amber/red, a red "CLIP" light held for 1 s, a
  "too quiet" hint when the peak stays < -40 dBFS for 2 s).
* Buttons: **Record** -> **countdown** 3-2-1 (setting: 0/3/5 s) -> recording with a timer -> **Stop** (auto stop at
  `max_s`, default 30, at most `SOUND_MAX_RECORDING_S`) -> playback (`<audio>` from a Blob URL) -> **Retake**
  (discard, back to idle) or **Use this take**.
* "Use this take" encodes a 16-bit PCM WAV (48 kHz, mono) and calls `setTriggerValue("take", {wav_b64, sr,
  seconds, peak_db, clipped, nonce})` exactly once. That is at most 120 s = 11.5 MB of base64, well under
  Streamlit's `server.maxMessageSize`.
* It shows the actual `track.getSettings()` (sampleRate, echoCancellation...). When a browser ignores a constraint,
  a note says "Your browser kept its voice processing on: sounds may be changed".
* On a permission error: "Allow the microphone for 127.0.0.1 in Chrome's address bar, then try again."

Python: on a new `nonce`, decode the base64 and `api.post("/api/sounds/drafts", files={"files": ("recording.wav",
blob)}, data={"how": "recording"})`, then switch to the Edit view for the new draft (origin preset to *My own
recording*). Errors keep the take in the component (as `sec_record.save_take` does) with **Save again**.

**Fallback:** if the component cannot register (an older Streamlit, or `REEL_SOUND_RECORDER=basic`), use
`st.audio_input("Record", sample_rate=48000)` with the note "Basic recorder: the browser may change the sound
(noise suppression on)". Same upload path.

### 7.4 UI API client

`app/ui/studio_ui/api.py` is unchanged. Media URLs use `api.media_url` (the browser loads previews straight from
the API, as videos do). Caches: `api.cached("sounds:list:<query>", 10)` and invalidation by the `sounds:` prefix
after every write. `episode_data` is invalidated by the `epdata:` prefix after sfx edits.

---

## 8. Docs to write or change

* **`docs/SOUNDS.md`** (new, owner-facing, plain English): what My sounds is; adding sounds (upload any file, a
  video, a zip; record); recording tips (phone 20-30 cm from the Mac's mic, phone volume high but not distorted, a
  quiet room, macOS Control Center Mic Mode "Standard" not "Voice Isolation", Light noise reduction for speaker
  captures, Retake when the meter shows CLIP); trimming and saving; the three origins and what "Cue only" means;
  the rights override; using a sound in a reel (Sounds button, the YAML form, in packs); the cue sheet and credits;
  deleting and restoring; where files live and backing up `sounds/`; the licence quick list (from `sources.md`);
  "never bake famous meme / film clips; record your own version" (SOUND_PLAN section 2). It is not legal advice.
* **`EPISODE_FORMAT.md`**: the "Sound effects" section gains the `sound:` and `gain_db` forms with an example, the
  cue / credit files and the `builtin.*` ids. SCHEMA/OPTIONS are regenerated (`tools/gen_format_doc.py`). Rule 13
  ("Original characters, music and art only") gains: "recorded sounds only from My sounds; copied ones become
  cues".
* **`docs/PACK_V3_SPEC.md`**: section 8 sfx row + the resolution order (6.1); 10.1 `my_sounds` + `engine.sound.
  sfx_forms`; 10.3 the signature includes `sounds/index.json`; 11.3 R03 wording (library ids, cue-only warning);
  12.1 "packs never write `sounds/`".
* `docs/ARCHITECTURE.md` / `docs/PIPELINE_API.md`: the new modules and routes (one table each). `README.md`: one line.

---

## 9. Tests (no audio files committed; everything generated in `tmp_path` with ffmpeg at test time)

Fixture `tests/sound_fixtures.py`: `make_media(tmp, kind)` generates a 0.6 s sine-burst-with-silence signal with
`ffmpeg -f lavfi -i "aevalsrc=..."` (plus `color` video where needed). Formats are skipped with a reason when
`ffmpeg -encoders` lacks the encoder (this Mac has no AMR or libvorbis encoder; AMR decoding is then tested only
when an encoder exists).

**`tests/test_sound_import.py`** (S1)
* Formats (parametrised): wav s16 / s24 / f32 / u8, w64, aiff, flac, mp3, m4a aac, m4a alac (voice memo), ogg opus
  (WhatsApp), webm opus, ogg vorbis (`vorbis -strict -2`), caf, wma (wmav2), au (mulaw), 3gp aac, mp4 h264+aac
  video, mov video, mkv, amr (skip if no encoder). Each decodes to 48 kHz mono, the duration is within 20 ms, and
  the trim suggestion brackets the burst.
* Stereo with different channels -> mono mix. 8 kHz / 96 kHz input -> 48 kHz.
* Safety: a PNG renamed `.mp3` -> "cannot read". A text file -> refused. An mp4 with video only -> "no sound". A
  `concat` list and an `.m3u8` named `.wav` -> refused (format whitelist). A 2-hour silent flac / 4-hour wav header
  (lying duration) -> `too long` or decode capped at 600 s with `long_input`. A `-fs`/RLIMIT_FSIZE cap is
  respected. A timeout is enforced (monkeypatch a tiny timeout on a long decode). Original name `../../evil.wav` ->
  stored as text `evil.wav`, nothing written outside the draft dir. Empty file -> "empty". Over the size limit ->
  413.
* Zip: several formats in one zip -> several drafts. `../x.wav` entry -> refused. A symlink entry -> refused. 301
  entries -> refused. A zip bomb (high ratio, > 10 MB) -> refused. A nested zip -> skipped with a note. `__MACOSX`
  -> ignored. Two identical files -> one draft + `duplicate_in_batch`.
* No subprocess call has a shell. Every ffmpeg/ffprobe argv contains `-protocol_whitelist file,pipe` and
  `-format_whitelist` (assert on a recorded fake `subprocess.run`).

**`tests/test_soundlib.py`** (S1): `process` (trim, fades, gain cap, normalise per category within 0.5 LU, denoise
lowers a noise-only stretch by >= 8 dB (light) without cutting the burst peak by > 2 dB, `denoise_no_profile`);
`suggest_trim`; `bake_of` table; id generation and reserved names; atomic index write keeps `.bak` and unknown keys;
the index cache picks up a rewrite.

**`tests/test_sound_api.py`** (S2, `REEL_STUDIO_ROOT` = tmp, the `TestClient` pattern of `test_app_api.py`):
multi-file upload with one bad file (200 + errors); preview hash caching; save -> 201, files exist, entry fields;
duplicate -> 409 then `allow_duplicate`; PATCH category re-processes (new sha); PATCH on builtin -> 400; reedit +
replace keeps the id; delete unused -> trash; delete used -> 409 with `used_in`, `force` -> trashed, restore;
drafts expire; cleanup when unavailable -> 409 (and with a fake worker + gpu queue the job runs with
`GPU_LOCK_CMD` prefixed); `GET /api/sounds` filters and facets; builtin audio renders; peaks; episode sfx
POST/PATCH/DELETE with `expect` (409 on mismatch); cues endpoint; host/origin middleware still blocks a cross-site
POST to `/api/sounds/drafts`; `API_VERSION == 4`.

**`tests/test_sound_engine.py`** (S3): a short format-2 episode (the fixtures from `test_engine_v2_sound.py`) with a
tmp root library:
* `sfx: [{sound: test-boom, at: 0.2, gain_db: -3}]` -> sfx stem energy starts at the right sample (+-1 ms); the
  plan event has `sound`, `gain_db`; `sound_gate` passes (voice priority, -14 LUFS); stems still sum to the mix.
* `gain_db: -6` vs `0` -> 6 dB lower on the sfx stem (before the master gain).
* A copied sound -> no energy, `info.cues` one entry, `.cues.txt` written with `mm:ss.d`, music/ambience ducked in
  the window; with `rights.override` it is baked.
* A cc-by sound -> `.credits.txt`.
* `builtin.comedy.<name>` in a horror reel resolves.
* Unknown id -> schema error with nearest ids. `sound` + `name` -> error. `name: <library id>` -> warning + plays.
* `file: sounds/files/x.wav` -> refused (the `resolve_asset` guard).
* A format-1 episode with `sound:` -> mixed.
* `render_expect`: unchanged (`None`) for an episode without library sounds; it changes when a used sound is
  re-edited.
* Every existing engine test stays green (legacy SSIM 1.0, goldens).

**`tests/test_sound_catalog.py`** (S4): `export_catalog.build(..., sounds_path=tmp index)` lists only `ai_catalog
&& bake yes`; carry-over when the path is missing; the CATALOG.md section and its cap; `PASTE_SHORT` stays < 30 KB
with 500 fake sounds; `test_pack_kit.py` still passes. Pack: `{sound: <id>}` -> kept; `{sound: boom}` (preset) ->
name; a misspelled id -> F R03 fuzzy; unknown -> W R03 with library suggestions; a copied id -> W cue-only;
`gain_db` passes through; the vocab version changes when the index changes.

**`tests/test_ui_sounds.py`** (S5, AppTest + the Fake transport of `test_ui_studio.py`): the top-bar Sounds button
opens the dialog in Library; the episode card button opens This reel; filters call the right query; Add to reel
posts the right body; Delete shows `used_in` and "Delete anyway" sends `force=true`; the Edit view saves with the
right origin fields (copied + override needs a note: the button is disabled without one); the recorder fallback
(`REEL_SOUND_RECORDER=basic`) shows `st.audio_input`; the Video card shows the cue count.

**Manual / screenshot run** (S5): the app copy on 127.0.0.1:8865 / 8601 (section 10). Chrome/Chromium through
Playwright (the browsers are already in `~/Library/Caches/ms-playwright`) with `--use-fake-ui-for-media-stream
--use-fake-device-for-media-stream --use-file-for-fake-audio-capture=<generated beep wav>` to drive the recorder.
Screens go to `/Users/ayushtripathi/Video_render/reel_studio/lab/sound_build/screens/`: `01_topbar_sounds_button`,
`02_library_builtin_and_mine`, `03_add_sounds_upload_results`, `04_edit_trim_waveform`, `05_origin_copied_rights`,
`06_recorder_idle_meter`, `07_recorder_recording`, `08_this_reel_view`, `09_add_to_shot`, `10_delete_used_warning`,
`11_video_card_cues`.

---

## 10. Stage plan (one builder)

Work only in `/Users/ayushtripathi/Video_render/reel_studio/.claude/worktrees/sound-library` (branch
`sound-library`). Python: `/Users/ayushtripathi/Video_render/reel_studio/app-env/bin/python`. Commit at the end of
each stage after `git status` (no `sounds/`, `jobs/`, `videos/`, `lab/`, venvs or audio staged), with the trailer
`Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. Run the full suite before each commit. No pip installs
are needed (numpy, scipy, soundfile and Streamlit 1.68 with components v2 are already in app-env; no pyloudnorm or
noisereduce).

| Stage | Content | Done when | Est. |
|---|---|---|---|
| **S1 Library core + safe import** | `engine/soundlib.py` (index, ids, categories, licences, `bake_of`, DSP: process / trim / denoise / measure; builtins); `app/api/sound_import.py` (probe, decode, zip, errors); config limits; `.gitignore` `/sounds/`, `/assets/sounds/`; calibration of the category table | `test_sound_import.py`, `test_soundlib.py` green; the format matrix passes on this Mac | 1 day |
| **S2 API** | `app/api/sounds.py`, `sounds_api.py`, router include, drafts + sweep at startup (`main.startup`), library CRUD, trash/restore, usage cache, builtin previews, peaks, episode sfx routes, cues route, speech-cleanup job (gpu queue), `API_VERSION = 4` | `test_sound_api.py` green; the existing app tests green | 1 day |
| **S3 Engine use** | `render._sfx_audio`, `sound.build` + `build_audio` changes, `gain_db`, `resolve_asset` guard, schema keys/checks, cues (duck window) + credits files, plan keys, `render_expect` `sounds_sha`, `tasks.render_job` message, header docstrings, `gen_format_doc` regenerate | `test_sound_engine.py` green; **all** engine tests, goldens and legacy SSIM unchanged | 1 day |
| **S4 Packs + catalog** | `pack_vocab` (my_sounds, sig, version), `norm_sfx` order, `export_catalog --sounds`, regenerate `pack_kit/*`, PROMPT.md rule | `test_sound_catalog.py`, `test_pack_kit.py`, `test_pack_v3.py`, `test_pack_field.py` green | 0.5 day |
| **S5 UI** | `dialogs_sound.py`, `recorder.py` (+ fallback), top bar / episode card / Video card hooks, CSS; then run the copy on 8865/8601, Playwright screenshots, stop it | `test_ui_sounds.py` + `test_ui_studio.py` green; 11 screenshots; a manual record -> edit -> save -> add to shot -> render -> hear it | 1.5 days |
| **S6 Docs + wrap-up** | `docs/SOUNDS.md`, EPISODE_FORMAT.md, PACK_V3_SPEC.md, ARCHITECTURE/PIPELINE_API tables, README line; a final full test run | docs reviewed against the code; full suite green | 0.5 day |
| | **Total** | | **about 5.5 days** |

Running the copy for screenshots (never touch 8765/8501 or the main repo):

```
cd /Users/ayushtripathi/Video_render/reel_studio/.claude/worktrees/sound-library
REEL_STUDIO_ROOT=$PWD /Users/ayushtripathi/Video_render/reel_studio/app-env/bin/python -m uvicorn app.api.main:app \
    --host 127.0.0.1 --port 8865 --log-level warning > jobs/api_8865.log 2>&1 &
REEL_API=http://127.0.0.1:8865 /Users/ayushtripathi/Video_render/reel_studio/app-env/bin/python -m streamlit run \
    app/ui/Home.py --server.address 127.0.0.1 --server.port 8601 --server.headless true \
    --browser.gatherUsageStats false --server.maxUploadSize 500 > jobs/ui_8601.log 2>&1 &
# ... screenshots ...; then kill exactly those two PIDs
```

Seed the screenshot library through the API (generated tones, a recorded fake-device take and one "copied" entry).
The worktree's `sounds/` stays gitignored.

---

## 11. Risks and open points

* **Browser constraints:** Chrome respects `echoCancellation/noiseSuppression/autoGainControl: false`. macOS's own
  Mic Mode (Voice Isolation) can still process the input. The docs tell the owner to pick "Standard". The recorder
  shows the actual track settings.
* **Speaker-to-mic quality:** phone speakers have no bass, and room echo cannot be removed. Light noise reduction
  helps with hiss only. The docs recommend a phone voice memo of the original file (screen-record audio) where
  possible.
* **Copied sounds:** the override is the owner's responsibility. The app records the note and the date, shows a
  "Rights noted" badge, and still never lists such sounds in packs unless "Show in AI catalog" stays on. A famous
  film or meme clip should be re-created instead (SOUND_PLAN section 2). The docs say so plainly.
* **A codec missing from `SOUND_DECODERS`** for some phone file: a clear error. Adding it is a one-line change with
  a test.
* **Large libraries:** the list endpoint pages results, the usage scan is cached, and the index is one JSON file
  (5000 entries is about 3 MB: fine).
* **Later (research stages 2-4):** auto-pick fields (2.4), `marker:` keys for trending audio sharing the cue sheet
  format of 5.4, an "Export for Instagram Import audio" 5 s phone video of a cue sound, and the guide copy.

---

## 12. Implementation notes (changes made while building)

* **Category loudness targets** were recalibrated against the measured built-ins (the first table was 3-9 LU
  hotter than the presets' own sounds): hit -14, whoosh -22, comedy -19, meme -16, horror -19, human -18, phone-ui
  -22, vehicle -20, other -18 LUFS (momentary max); beds: ambience -30, music -24, nature -28 (LUFS integrated).
  `engine/soundlib.py CATEGORIES` lists the measurements. The -1 dBFS peak ceiling wins over the target for very
  peaky hits.
* **Noise reduction** takes its noise profile from the quietest 10 % of frames and compares it with the 90th
  percentile frame (not the median): a phone-speaker capture is mostly noise, and the median rule skipped it.
* **Auto trim** applies the "too short" rule (30 ms) to the length above the threshold, not to the padded length.
* **Waveform**: `st.html` sanitises SVG away, so the editor draws the waveform with plain divs (scaled to the
  draft's loudest peak).
* **Upload errors** are `{file, message}` per file (the UI shows "name: message").
* The recorder's HTML lives in the component's shadow root (`isolate_styles`); browser tests reach it with
  shadow-piercing locators.
