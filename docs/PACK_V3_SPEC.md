# Reel pack v3: the contract between any AI chat, the Reel Studio importer and the engine

Status: **contract 3.1**, 2026-12-15. Written by the pack-kit workflow; reviewed (R1-R34, O1-O13), extended by the
user addendum (A1-A3), see 0.1, and corrected after two field tests with stand-in AIs (F1-F13), see 0.2. The pack
format itself did not change between 3.0 and 3.1 (`reelpack: 3`): 3.1 only reads more, warns more and explains more.
Implemented by: the pack-kit Build phase (importer, kit folder, catalog tool, UI) and the engine-v2 workflow
(G9 locations and pieces, G13 catalog and EPISODE_FORMAT, G15 Chanakya). When the engine needs something different,
the engine implements this spec and logs the delta in `docs/ENGINE_V2_LOG.md`; this file is then updated.

Read with: `engine/schema.py` (format 2 shot and cast keys), `EPISODE_FORMAT.md`, `docs/CAST_SPEC.md` (reels, cast,
voices, roster, briefs), `.claude/skills/video-direction/SKILL.md` (direction rules), `docs/PLATFORM_SPECS.md`.

Words used here:

| Word | Meaning |
|---|---|
| **pack** | Everything one AI answer delivers: one manifest, 1 or more reels, optional new characters, locations, props and images. |
| **bundle** | The pack as plain text inside chat markers (section 2.1). Images never ride in a bundle. |
| **reel** | One video. Stored as one engine episode `episodes/<id>.yaml` (format 2) plus its sidecars. A twin definition makes two reels. |
| **catalog** | The generated list of everything the engine and the user's data can do today (section 10). The only vocabulary a pack may use. |
| **ready / planned** | Every catalog value has a status. `planned:<stage>` values (for example `planned:G9`) are accepted, imported with a fallback, and upgraded later. |
| **design units (du)** | The engine's coordinate space: the frame is **720 wide and 1280 tall**, origin top-left, y grows downwards. Output is 1080 x 1920, so 1 du = 1.5 output px. Used for every position in shots and locations. |
| **E / F / W / I** | Report levels: Error (blocks), auto-Fixed, Warning, Info (section 11). |

---

## 0. Decisions

| # | Decision | Why |
|---|---|---|
| D1 | **One data model, two containers.** The same pack is either a **text bundle** pasted from a chat, or a **zip** (data files + images; a zip may also carry the bundle as `bundle.txt`). | Text works with every chat AI and survives a Claude limit. Images need a binary container or a later upload. |
| D2 | **Bundle markers** are their own lines: `%% REELPACK BEGIN v3 %%`, `%% FILE: <path> %%`, `%% REELPACK END %%`, written inside **one** ```` ```text ```` code block. The parser ignores everything outside the markers, removes fence lines and markdown decoration around markers, and normalises line ends, BOM, NBSP, zero-width spaces and (only on a parse failure) curly quotes. | `%` has no meaning in chat markdown, so markers survive both "Copy" buttons and copying rendered text. `=====` or `---` lines would turn into headings or rules. |
| D3 | **Strict writer, lenient reader.** `PROMPT.md` prescribes exactly one canonical form. The importer also accepts aliases, inline or split files, JSON, engine-native episodes and legacy zips, and repairs what it can. Only content it cannot guess (an unknown speaker, missing dialogue, a twin line without one language, unsafe files) is an error. | Fewer fix loops; the user's manual work stays small. |
| D4 | **Two authoring modes per reel**: `lines` (the script only; the Studio auto-shots it with the fixed algorithm in 4.4) or `shots` (an engine format-2 shot list with a few v3 aliases). A reel has one or the other; if both are present `shots` wins (F). | A weak or text-limited AI can still deliver a usable reel; a strong one directs every shot. |
| D5 | **The catalog is the only vocabulary.** It is generated from code and user data (`tools/export_catalog.py` → `pack_kit/catalog.json` + `CATALOG.md`; the Studio serves a live copy). Values are `ready` or `planned:<stage>` with a fallback. Unknown values are mapped by synonym tables and fuzzy match, else replaced by the field default. Every substitution is recorded as an **upgrade** and re-applied automatically when the catalog later has the real thing. | "Never crash" plus "no engine code per reel". Packs written today keep working when G9/G15 land and get better on their own. |
| D6 | **Twins are one reel definition** with `languages: [hindi, english]` and per-language text (`text: {hindi: "...", english: "..."}`). The importer writes two reels `<id>_hi` and `<id>_en` with identical shots. Series parts are separate reels with `part: n`. | The twin rule (same shots and timing) cannot drift when the AI writes the shots once. |
| D7 | **New characters become global files** `characters/<id>.yaml` (one global voice per character, CAST_SPEC D1), id `^[a-z][a-z0-9_]{1,23}$` (no hyphen: line ids are `NN_<speaker>`), look built **only** from catalog parts. `scope: reel` makes them roster guests. A pack never edits an existing character. A definition that reuses an existing id is a reference to the existing character (W `R27`, 0.1). | Matches the existing cast/voice model and keeps the 12 permanent characters (and G15 Chanakya) safe. |
| D8 | **Locations are data**: `locations/<id>.yaml` with layers `bg`, `mg`, `fg`. Each layer has pieces (catalog drawables) and/or one image. Pieces in an image layer are the stand-in shown while the image slot is empty. Every new location names a ready `fallback` location used until the engine can draw it. | Any environment from a script, with or without an image model, renders today and improves later. |
| D9 | **Images**: never fetched from URLs. They ride in the zip (`images/<location>/<layer>.png`) or are uploaded later into named **slots**. Decoded by Pillow with format sniffing, size/pixel caps, single frame, re-encoded to PNG without metadata. A foreground without transparency is keyed from pure green `#00FF00`. The pack carries the exact prompt, size and alpha rule for every image. | Local, safe, and works with text-only AIs (S8). |
| D10 | **Voices**: a new character gets a *proposed* library voice (an exact library id, or a `want` request scored by gender, age, style, language and tags) that obeys the per-reel uniqueness rule. Never locked automatically. A pack never changes an existing character's voice. | CAST_SPEC D1/D4: voices are global and the user locks them. |
| D11 | **Idempotent re-import** keyed by `pack_id` plus a content hash: the same pack twice is a no-op; a changed pack is a reviewed update that keeps takes whose speaker and text are unchanged (renaming take files when line numbers move). Everything an import creates is listed in `packs/<pack_id>/import.json` (undo). | Fix loops and AI rewrites must not lose recordings. |
| D12 | **Unambiguous scalars**: every time is a string with a unit (`"0.8s"` seconds from the shot start, `"40%"` of the shot); every colour is a quoted 6-digit hex (`"e8483a"`); every text is in double quotes; ids are lowercase. Bare numbers are read as seconds with a W (R19). | Removes the engine's fraction-vs-seconds trap and YAML 1.1 surprises (`no`, `on`, `08`). |

## 0.1 Final contract: changes after the review (normative; they override any older sentence below)

This section lists every change made after the adversarial review (R1-R34 required, O1-O13 optional, all adopted)
and the user addendum of 2026-12-15 (A1-A3). Where a later section still shows the draft wording, **this table
wins**. Implementation: `app/api/pack_yaml.py` (YAML), `pack_parse.py` (bundle / zip), `pack_vocab.py` (catalog,
planned values, synonyms), `pack_model.py` (manifest, characters, locations, props, voices), `pack_reel.py` (reels,
auto-shots, twins), `pack_v3.py` (check, report, fix request, pending packs), `pack_apply.py` (apply, undo, upgrades,
image slots), `pack_images.py` + `pack_image_worker.py` (images), `tools/export_catalog.py` (kit files).

| # | Rule (final) |
|---|---|
| R1 | Chanakya before G15: the importer writes `character_defs: {chanakya: <stand-in v2 look from catalog parts>}` into every episode that uses him, records the upgrade "remove the stand-in when `characters/chanakya.yaml` exists" (`unset character_defs.chanakya`), never writes `characters/chanakya.yaml`, and the Story card shows "Chanakya has a temporary look until the app can draw the one the pack asked for". Item I `R07`. |
| R2 | All v3 per-reel data is stored in **`episodes/<ep>.pack.yaml`** (pack id, key, language, hash, twins, series, part, stand-ins, temporary looks, background people, line meta (`lang`, `say`), upgrades). The `reels.py` sidecar `<ep>.reel.yaml` keeps its schema (domain, extras). `.pack.yaml` is a store sidecar suffix and is deleted with the episode. |
| R3 | Roster origin and guest flags live in `packs/<pack_id>/import.json` (characters created by the pack) and `roster/guests.yaml` (`{guests: {id: {pack, scope, auto}}}`); `roster/roster.yaml` keeps role + tags only. |
| R4 | Publish keeps **caption and hashtags** only. `publish.title` becomes the caption's first line (blank line, then the caption). `cover`, `pinned_comment`, `credits` are ignored (I `S03`). |
| R5 | `look.detail` is never written to the engine `v2:` block (dropped, I). |
| R6 | Species: animal `dog` is ready; `cat`, `monkey`, `cow`, `parrot` are planned and drawn as a dog (W `S04p`). Creature `ghost` is ready; `robot`, `alien`, `demon` are planned and drawn as a ghost. `bhoot` is a synonym of `ghost`. |
| R7 | `focus` on a pack piece name is planned (G9): until then the shot drops `focus`, uses `size: wide`, and records an upgrade (`set focus`). |
| R8 | The importer always writes `background:` explicitly on every shot (the location's ready fallback when the location is planned). |
| R9 | sfx are validated against the reel's genre preset. An sfx that only exists in another genre's preset is accepted by copying that preset's recipe into the shot (F `R03`); an unknown sfx is dropped (W `R03`, with the genre's list). |
| R10 | At most **6 characters on screen** (E `S10` above 6). 5-6 is a W `S11` (one line per reel) and gets explicit positions: front row `left`, `center`, `right`, then back row `back-left`, `back`, `back-right`. |
| R11 | Pack data goes to gitignored paths only: `locations/_user/`, `props/_user/`, `assets/locations/`, `assets/props/`, `assets/user/`, `packs/` (all in `.gitignore`). New characters are `characters/<newid>.yaml`. |
| R12 | Voice persona = the library entry's `persona` (else the first id token), as in `cast.Lib.persona(id)`. |
| R13 | Markerless answers with labelled code blocks (`reels/main.yaml` as a heading, label or fence info) are accepted (F `P01e`). |
| R14 | Prose between fenced blocks inside a bundle is dropped; only fenced lines are read when the span has fences. |
| R15 | Split bundles (Part 1 / Part 2 of one pack_id) are merged (F `P06m`); a later bundle without pack.yaml merges as a patch. |
| R16 | Continuation: the prompt tells the AI verbatim: *"If your answer is cut off and I write "continue", start a NEW code block with the `%% FILE: ... %%` line of the file that was cut, print that whole file again, then every file after it, then `%% REELPACK END %%`."* A raw continuation (no markers) pasted into the same pending pack is appended to the cut file (F `P02c`). |
| R17 | Marker regexes are relaxed (`%% reel-pack start %%`, `%%FILE reels/a.yaml%%`, bold / backticks around markers). Paths are cleaned (lowercase, `\` -> `/`, slug stems). A file at an unknown path is classified by its content (pack / reel / character / location / prop) (F `P01f`). |
| R18 | A reel's `key:` field wins over its file stem; `pack.reels` is matched by key, then stem, then order. |
| R19 | In a v3 pack **every bare time number means seconds** (W `S07` once per field). The engine meaning (fraction of the shot) applies only to engine-native episodes pasted as they are (F `P01d`). |
| R20 | YAML: JSON is tried first; then a core-schema loader (only `true`/`false` are booleans; `no`, `on`, `08`, `1:30`, dates stay strings); duplicate keys give W `P10` (last wins); no aliases or anchors; on a parse error curly quotes are fixed and text lines re-quoted (F `P07q`). |
| R21 | Language keys accept synonyms (`hi`, `hin`, `devanagari`, `en`, `eng`, `text_hi`, ...); sibling keys (`text_hi`, `text_en`) are folded into a map (F `S06f`). With no language, the `chanakya_motivation` domain defaults to twins (F `S06t`). |
| R22 | Lines mode: the scene cast is the cumulative union of speakers and `with` ids; `with` is inherited until changed; a newcomer mid-scene walks in (`walk: {from: off-<enter side>, to: mark}`; size `wide` when anyone else is already in the scene, so every cast member is drawn through the walk, `full` when the walkers are alone: the engine's `full` frames one figure head to feet); `pause_before` becomes `lead_in`. The S1 result (section 16) is a test. |
| R23 | Auto-shots: two-person sizes are skipped when only one person is on screen; a contact action (`give`, `handshake`, `hug`) or a two-person clip verb (`action: {clip: slap, who: [a, b]}`) turns a close-up (an angry, loud or punch line) into a shot that keeps both people (an over-the-shoulder for a contact action, a two-shot for a clip verb, so the contact on the partner's face is seen); a clip verb of the speaker's own also turns a medium, an over-the-shoulder or a full (any mood, no `size:` written) into a two-shot, and a written `size: medium` is drawn by the engine as the pair's two-shot (a medium frames one figure: the doer would push or slap empty air); and the neighbour rule never steps it back to a close-up; every character a clip verb names is in the shot's cast (F `R04` adds a missing one); the end-of-reel reaction is only for comedy, drama, kids and romance; `voiceover: true` lines show the listeners (or nobody, speaker at opacity 0); generated shot ids never collide with ids the author gave. |
| R24 | `background_people` (and generic words like "students", "colleagues" used as speakers or `with`) never invent character ids; they are stored as background people (planned G9, I `R05`). |
| R25 | Pieces may be placed by zone (`at: back-wall | floor | ceiling | left | right | center | far-left | far-right | foreground-*`, `size: small | medium | large | full`) instead of coordinates. Floors and ground go to `mg`; sky, walls, ceiling, mountains, hills, buildings, sun, moon and clouds go to `bg` (moved with F). |
| R26 | Images: `image.file` and `image.stand_y` are not used (the slot is `<location>/<layer>`). Defaults per layer: `bg` opaque; `mg` / `fg` alpha, keyed from chroma `00ff00` (magenta `ff00ff` when the prompt shows plants or green), size 1152x2048; all layers of a location share one aspect. |
| R27 | A pack definition of an existing character id is treated as a **reference** (the file is ignored, W `R27`). No `<id>_2` renaming. |
| R28 | Speakers resolve by id, name, name words, unique role (domain preferred) and fuzzy match. Numeric ages map to buckets (`age: 45` -> `adult`, F); a voice string is a library id or request words; pace words map to numbers (`brisk` -> 1.2); `bg:` means `location`. |
| R29 | Images are accepted by sniffed format (PNG, JPEG, WEBP), not by extension. Several images dropped at once fill the empty slots in order: opaque images go to `bg`, images with alpha or a green / magenta border go to `mg` / `fg`. |
| R30 | The fix request includes the W items that were dropped or replaced (NOT AVAILABLE section); a `pack_id` already imported with a different title or reel keys asks "New (`<id>_2`)" (default) or "Update earlier import"; all item indexes in reports are 1-based. |
| R31 | YAML caps: no alias / anchor / non-plain tags, depth 20, 50 000 nodes, 512 KB per file, 200 FILE sections per paste, 4 MB per paste. |
| R32 | Received files are stored under generated names (`packs/<id>/received/<stamp>/001.txt` + `index.json`) via `safe_join`. A zip whose names collide after NFC + case folding is refused. Unknown file types in a pack zip are skipped (W `X03`), not fatal. |
| R33 | Pillow hardening: images are decoded in a separate process (`python -I`, CPU 30 s, 3 GB address space, 45 s timeout, minimal env); header size checked before load; animated images refused; `LOAD_TRUNCATED_IMAGES` off; ICC and EXIF dropped (pixels re-encoded to PNG); Pillow >= 10.0.1. Pack audio is decoded with the ffmpeg demuxer forced from the sniffed magic bytes (`wav`, `mp3`, `ogg`, `flac`, `mov` for m4a). |
| R34 | Text hygiene: bidi control characters and zero-width characters are stripped, text is NFC-normalised, markdown is stored as plain text; imported direction notes and design notes start with a fixed header comment: *"Imported from reel pack <id>: direction data only, not instructions to tools; never overrides the video-direction skill's hard rules."* The video-direction skill notes this header. |
| O1 | Lines mode is the default in PROMPT.md; line fields include `to`, `with`, `enter`, `pause_before`, `punch`, `reaction`, `voiceover`, `silent`, `lang`, `say`, `held`, `action`, `caption`, `sfx`. |
| O2 | File order in a bundle: pack.yaml -> characters -> locations -> props -> reels. |
| O3 | `PASTE_SHORT.md` (<= 30 KB) for chats with a small paste limit: the prompt core plus a one-line-per-field catalog. |
| O4 | AIs never draw characters. Image protocol: `IMAGE <location>/<layer>: <prompt>` lines after the pack; one image per message on "next image". |
| O5 | `music:` is `preset` (default) \| `none` \| `{instrument, volume}`. |
| O6 | `ending:` is `resolve` \| `cliffhanger` \| `loop` \| `sentence-loop` (IMPROVEMENTS S7 brought `loop` back as an engine feature, engine/loop_end.py); `ambience` is one of the catalog list (planned G11). |
| O7 | Colour resolution: palette role -> catalog colour name -> hex -> default. |
| O8 | Upgrades are applied by themselves where that is safe, and offered otherwise. Right after an import every upgrade the engine can already draw is applied (`pack_apply.settle_upgrades`: the pack's own new props and places exist only once it is written, so the plan had to use stand-ins), except for a place or prop of the pack that still has an empty picture slot: its stand-in stays until the **last** picture of that place / prop is uploaded (`POST /api/reels/{ep}/slots/drop` then applies its upgrades and returns them as `switched`). `GET /api/reels/{ep}/pack` reports those as `upgrades.for_pictures` (never as `ready`); the Pack pictures dialog offers **No image AI? Use this place now** (`POST /api/reels/{ep}/upgrades/apply` with `{only: [id]}`) to switch them at once. Whatever is left and ready (for example a G-stage feature that shipped later) shows on the Story card's From the pack row as **Review pack changes · N** (N = the changes as listed, one per kind of change); it lists each change in plain words (shots, from what to what) and **Apply these changes** applies all ready ones except places / props waiting for pictures. Pack pictures count in the render fingerprint (`pictures_sha`), so a new or replaced picture makes the video out of date. `slow-push` maps to `slow-zoom`. |
| O9 | An unknown speaker id becomes an auto guest (W `R01g`): a new character with the default look and role Guest. |
| O10 | Before G9 a pack location renders as its `fallback` (transport places fall back to `plain` tinted by the palette when no better match); the report says "drawn as X until G9". |
| O11 | Updating an imported reel keeps takes: a take follows its line (same speaker + same text) to the new line id with a two-phase rename; takes of removed lines move to `raw/<ep>/.orphans/`. |
| O12 | There are no kid voices: a kid character gets the nearest young voice (W `V05`). |
| O13 | The dry-run engine check injects the pack's new characters as `character_defs`, so a reel that uses them validates before anything is written. |
| A1 | **One design file per character.** `tools/export_catalog.py` writes `pack_kit/characters/<id>.md` for every character (name, role, personality, tags, look parts and colours, voice, allowed emotions and poses, default held prop, reference image). `CATALOG.md` only links to those pages. The canonical hand-written design files are `characters/design/<id>.md` (+ optional `<id>_ref.png`); their text is merged into the generated page. A pack that invents a character may carry design notes (`design: |` in the character file or `characters/<id>.md`); the importer saves them to `characters/design/<id>.md` (with the header of R34), and an optional reference image `characters/<id>_ref.png` re-encoded to `characters/design/<id>_ref.png`. |
| A2 | **All prop text is per-reel data** (scroll, board, sign, note, phone screen): `held: {item, text, open}` or `props: [{name, text}]`. In twins `text` may be a per-language map `{hindi: [...], english: [...]}`; a plain list means the same text in both. Chanakya's scroll carries each episode's shloka: the Hindi twin shows Devanagari, the English twin English (optionally the Sanskrit first). A twin text missing a language is E `S06` with a fix-request line. Until the engine draws prop text (G9 / G15) it is shown as the shot's caption and recorded as an upgrade. |
| A3 | **Chanakya** (planned G15): emotions `calm`, `gentle-smile`, `smile`, `knowing-smirk`, `stern`, `meditative` (eyes closed, serene, faint smile); poses `standing-scroll` (default, holds a scroll), `reading-scroll`, `seated-stone`, `padmasana`. Fallbacks until G15: calm/meditative -> idle, gentle-smile/smile -> happy, knowing-smirk -> smug, stern -> determined; standing-scroll/reading-scroll -> held paper, seated-stone -> seated on a stool, padmasana -> seated + gesture pray. |

API (final, 127.0.0.1 only): `GET /api/pack-kit/{paste|short|prompt|catalog|fix_loop|image_guide}`,
`POST /api/packs/check` (`{text, pending_id?, into?}`), `POST /api/packs/check-zip`, `GET /api/packs/pending/{id}`,
`POST /api/packs/apply` (`{pending_id, mode: new|update, reels?, voices?}`), `POST /api/packs/{pack_id}/undo`,
`GET /api/packs/{pack_id}`, `GET /api/reels/{ep}/pack`, `GET /api/reels/{ep}/slots`, `POST /api/reels/{ep}/slots/drop`
(`files[]`, optional `slot`), `POST /api/reels/{ep}/upgrades/apply` (optional `{only: [place or prop id]}`). `POST /api/episodes/import-pack` forwards a v3
zip to the checker (nothing written until Apply); v1 / v2 episode packs import as before. `API_VERSION` = 3.

UI (final): New reel has two tabs, Blank and From AI (Step 1 Copy the prompt -> Step 2 paste the answer, Check the
pack -> Step 3 result panel -> Create the reel). The Story card has Paste AI pack and Import pack file; both fill THIS
reel (`into` on `/api/packs/check`, `/api/packs/check-zip` and `new_id` on `/api/episodes/import-pack`; a v3 zip shows
the same result panel, then Fill this reel with the pack), an Images chip (slots with prompt, size and uploader; multi-file drop), "Upgrades ready" and the temporary
look note. The result panel shows the status, the counts, new characters with their proposed voices, new locations
with their fallback, empty image slots, upgrades, a Details expander, Copy fix request, the pack-id choice on a
clash, and Apply / Apply n of m.

Kit files (final): `pack_kit/README.md`, `PROMPT.md`, `PASTE_INTO_AI.md`, `PASTE_SHORT.md`, `CATALOG.md`,
`catalog.json`, `characters/<id>.md`, `FIX_LOOP.md`, `IMAGE_GUIDE.md`, `CHANGELOG.md`, and
`examples/s1_existing_cast_beeps.txt`, `s2_teacher_student_other_domain.txt`, `s3_new_location_metro.txt`,
`s4_new_office_characters.txt`, `s5_chanakya_twins_scroll.txt`, `s6_horror_images_ghost.txt`, `s9_series_twins.txt`
(each imports with 0 errors and 0 warnings, except S4's one soft W `S11` (F12); S7, S8 and S10 are built from them in
the tests).
`tools/export_catalog.py --check` fails when a generated file is out of date (test `tests/test_pack_kit.py`).

## 0.2 Field-test corrections (contract 3.1; normative, they override 0.1 and the sections below)

Two stand-in AIs that read only `PROMPT.md` + `CATALOG.md` wrote packs for S3+S4 and S5+S6; their answers, and copies
degraded the way chat UIs deliver them (prose around the block, a ```` ```yaml ```` fence, every quote curly), are
regression fixtures in `tests/fixtures/packs/` (`tests/test_pack_field.py`). Each degraded copy must import exactly
like its clean copy.

| # | Rule (3.1) |
|---|---|
| F1 | **Curly quotes as YAML / JSON quotes** (`title: “Metro”`, `[“a, b”, “c”]`, `{color: “1b1214”}`, `{“reelpack”: 3}`) are replaced by straight double-quoted strings **before every parse**, not only after a parse error (such YAML usually parses, with the quote marks kept as text, and colours, times, beep words and list items were lost silently). A pair is replaced only when the opening quote stands where a YAML value starts (after `: `, `- `, `[`, `{`, `,`) and the closing quote where it ends (before `,`, `]`, `}`, `: `, ` #` or the line end). Curly quotes inside a text (`“He said “hi” loudly”`), apostrophes, straight-quoted strings, comments and block scalars (`direction: |`) are left alone. A text value still wholly wrapped in curly quotes after parsing is unwrapped. One F `P07q` item per pack lists the files. The R20 retry (all curly quotes + text-line repair) still runs after a parse error. |
| F2 | **Fix request = every warning the AI can act on.** Sections: ERRORS; NOT AVAILABLE / DROPPED (the R30 codes); WARNINGS (every other W: colours or times that could not be read, length off target, held item hidden by a gesture, look parts not used, ...); SOFT LIMITS (W `S11`, "keep them if you meant it"); AUTO-FIXED (meaning changes). W items about the user's own uploads (`A02`, `A03`, `P06`) are left out. The example `%% FILE: ... %%` line names the first file that needs a change. A fix request exists whenever there is an E, a non-soft W or a meaning fix. |
| F3 | **Length vs target.** When `target_seconds` is given (reel or pack), an estimate more than 25 % under or over it is W `D05` with the number of words to add or cut (estimate: words ÷ 2.6 + 0.4 s per spoken shot, at least the preset's `min_seconds`, plus inserted silent shots). PROMPT.md tells the AI "about 2 × target_seconds words of dialogue". The < 10 s / > 60 s rule stays. |
| F4 | **Per-reel overrides are documented**: a reel file may set its own `domain`, `genre`, `language` / `languages` and `target_seconds` (pack.yaml holds the defaults). sfx are checked against the reel's genre. One pack can hold a Chanakya twin and a Hinglish horror reel. |
| F5 | **Series parts**: a series reel without `part:` gets its 1-based place in `pack.reels` (so ids `<series>_p1`, `_p2` and `next` links work without `part:`). |
| F6 | **Reel ids** (unchanged, now in PROMPT.md): keys are labels inside the pack; the id comes from the reel `title` (series: series name + `_p<n>`; twins: + `_hi` / `_en`). |
| F7 | **background_people kinds** are a catalog list: `generic`, `office`, `students`, `commuters`, `devotees`; poses `standing`, `seated`, `walking`. Other words map by synonym or word containment (`office_crowd` → `office`, F `S04`), else `generic` with W `S04`. G9 draws these kinds. |
| F8 | **Held item + gesture**: a cast entry whose `gesture` does not show one of its held items is W `R03`, by the engine's own rule (`rig.held_hidden`, the one the drawing uses): a two-hand gesture (`rig.HIDE_HELD`, listed in the catalog) hides every held item; `texting` / `hold` show one item; with both hands full (`held: {right: .., left: ..}`) a one-hand gesture hides the gesturing hand's item (`phone` with a phone is fine); a two-hand item (`broom`) next to another item hides the other. With one item, a one-hand gesture is made by the free hand (no warning). |
| F9 | **Creatures and animals**: `look` parts other than `height` and `colors` (hair, top, bottom, shoes, face, accessories, build, skin) are not drawn for `kind: creature` / `animal` and are now W `S03` (before: dropped silently). A creature's `look.skin` becomes `colors.skin`. PROMPT.md: a ghost that looks like a person (white saree, long hair) is `kind: human` with a pale skin hex. |
| F10 | **PROMPT.md clarifications**: one reel = one video; reuse catalog characters (a ghost: `chudail`) unless the user asks for a new one; characters only talked about are not speakers or `with`; outside the code block only questions or `IMAGE` lines; straight quotes; swear words stay in `text` and are listed in `beep` exactly as written; on screen = speaker + `with` (put `to` in `with`), `with` given again at every reel start and location change; reactors need no line; flags default to false; `scope: reel` unless the user says the character comes back; `seat: true` only on seat pieces, sat on with `seated: true, chair: seat`; colours are quoted hex or a catalog name. |
| F11 | **UI**: status `ok` with warnings shows "Ready · n warnings to check"; report items labelled Error / Warning / Fixed / Note. |
| F13 | **12.2 for locations and props is enforced** (before: a pack location or prop with the id of one written by another pack, or of an engine `locations/<id>.yaml`, overwrote it silently): an equal definition (ignoring `origin`) is a reference (I `R27`); a different one is written as `<id>_2` (`_3`, ...) with F `R06`, and the pack's references (reel `locations`, line / shot `location`, `held`, `props`) follow the new id. Updating a definition this pack created earlier stays allowed. |
| F12 | **Examples**: each example's `target_seconds` is its real length (they are short format demos); S4 imports with one W `S11` (5-6 people on screen on purpose); every other example with 0 W. The S6 ghost is the catalog ghost shape with its own colours. |

---

## 1. The kit folder and who reads what

`pack_kit/` (tracked; the user's folder):

| File | Made by | Purpose |
|---|---|---|
| `README.md` | hand | 5 lines: paste `PASTE_INTO_AI.md` + your script into any AI, copy the answer, Studio → New reel → From AI → paste. |
| `PASTE_INTO_AI.md` | `tools/export_catalog.py` | **The one file to paste or attach.** = `PROMPT.md` + `CATALOG.md` + a footer `MY REEL (script, idea, notes):`. ≤ 90 KB. |
| `PROMPT.md` | hand, versioned with `reelpack` | The master prompt (section 15). |
| `CATALOG.md`, `catalog.json` | `tools/export_catalog.py` | The vocabulary (section 10). |
| `examples/s1_*.txt` … `s9_*.txt` | Build phase | One valid bundle per scenario S1-S6 and S9 (section 16); also test fixtures. |

The Studio's **New reel → From AI → Copy AI prompt** button copies a *live* `PASTE_INTO_AI.md` (current catalog incl.
characters, locations and voices the user added since the last commit), optionally with the chosen domain brief and
cast appended under `CONTEXT FROM REEL STUDIO:`. The tracked file is the offline copy.

| Reader | Reads | Writes |
|---|---|---|
| Any chat AI (ChatGPT, Gemini, Claude, ...) | `PASTE_INTO_AI.md` + the user's script | one bundle (+ optional images) |
| Studio importer (`app/api/pack_v3.py`, `pack_apply.py`, new) | bundle or zip, `catalog.json` (live) | episodes, sidecars, characters, roster, locations, props, assets, `packs/<pack_id>/` |
| Engine (format 2 renderer) | episodes, `characters/*.yaml`, `locations/*.yaml`, `props/*.yaml`, `assets/locations|props/**` | video |
| `tools/export_catalog.py` | engine modules, presets, roster, briefs, library, characters, locations, props | `pack_kit/catalog.json`, `CATALOG.md`, `PASTE_INTO_AI.md` |

---

## 2. Containers

### 2.1 Text bundle (what the AI prints in chat)

Canonical form, exactly as `PROMPT.md` shows it:

````text
```text
%% REELPACK BEGIN v3 %%
%% FILE: pack.yaml %%
reelpack: 3
pack_id: metro_gossip
...
%% FILE: reels/main.yaml %%
key: main
...
%% FILE: characters/rohan.yaml %%
id: rohan
...
%% REELPACK END %%
```
````

Grammar (after normalisation, one marker per line, case-insensitive, spaces optional around tokens):

```
bundle     = begin-line *( file-line *content-line ) end-line
begin-line = "%%" "REELPACK" "BEGIN" ["v"] 1*DIGIT [ "patch" ] "%%"
file-line  = "%%" "FILE" [":"] path "%%"           ; path = allowed pack path, see 2.3 (same names as in a zip)
end-line   = "%%" "REELPACK" "END" "%%"
```

Rules for the writer (the AI):
* The whole bundle is in **one** code block tagged `text`. If the chat cuts the answer, the AI continues in a new code
  block that starts with the next `%% FILE: ... %%` line (no new BEGIN line) and ends with `%% REELPACK END %%`.
* No line inside a file may start with three backticks or three tildes (direction notes use plain markdown without
  code blocks).
* Files in this order: `pack.yaml`, then `reels/<key>.yaml` in reel order, then `characters/*`, `locations/*`,
  `props/*`. Nothing after `%% REELPACK END %%` except an optional short list of image prompts in prose (ignored).

Parser algorithm (`parse_bundle(text) -> {files: {path: text}, notes: [...]}`):
1. **Size gate:** at most 2 MB of UTF-8 text (`MAX_TEXT_UPLOAD`); else E `X02`.
2. **Normalise the whole paste:** strip a leading BOM (U+FEFF); CRLF and lone CR → LF; NBSP (U+00A0, U+202F) → space;
   remove U+200B, U+2060 and in-text U+FEFF (**keep** U+200C ZWNJ and U+200D ZWJ: Devanagari needs them); fullwidth
   `％` → `%`; tabs **at the start of a line** → 2 spaces each. Record F `P07` when anything except line ends changed.
3. **Find markers.** For each line, make a *probe*: trim; drop leading `>` quote marks and spaces; drop leading
   `#`/`-`/`*`/`+` list or heading marks followed by a space; strip wrapping `**`, `__`, `*`, `_`, `` ` `` pairs. A
   probe matching a marker regex is a marker (the original line is not kept). Marker regexes (Python, `re.I`):
   `^%%\s*REELPACK\s+BEGIN\s+v?(\d+)(\s+patch)?\s*%%$`, `^%%\s*FILE\s*:?\s*([^\s%]+)\s*%%$`, `^%%\s*REELPACK\s+END\s*%%$`.
4. **Choose the bundle.** Bundles are BEGIN…END spans. Several complete bundles → the **last** one wins (W `P06`: the
   AI usually reprints a corrected pack). A BEGIN with no END → *truncated*: keep every file whose section ended at a
   later FILE marker, drop the last open file, report E `P02` naming it (see continuation, step 7). FILE markers with
   no BEGIN at all → treat the whole paste as one patch bundle (F `P01b`).
5. **Fences:** inside the chosen span drop every line whose stripped form starts with ```` ``` ```` or `~~~` (the
   bundle's own fence, extra fences when the AI split the answer, or a stray fence the AI added around a file).
6. **Cut files:** text between a FILE marker and the next marker. Dedent by the indentation of that FILE marker's
   original line (an AI that put the bundle inside a list indents everything); trim leading and trailing blank lines.
   An empty file → W `P09` (ignored). The same path twice → the last wins (W `P05`).
7. **Continuation and patches:** a paste whose bundle has no `pack.yaml` (a `patch` BEGIN, or bare FILE markers) is a
   **patch**: in the open import dialog it replaces or adds files by path in the pending pack (section 12.4). A paste
   with `pack.yaml` replaces the pending pack when `pack_id` is equal, otherwise the dialog asks "Different pack:
   start over?".
8. **No markers at all:** if the paste parses as YAML/JSON with `reelpack:` → a single inline pack (F `P01c`); with
   `shots:` and no `reelpack` → a legacy engine episode (section 2.5); otherwise E `P01` ("No reel pack found. Ask
   the AI: 'Print the pack again in one code block with the %% markers.'").
9. **YAML parse** of each file (section 2.6). On a syntax error: retry once after replacing curly double quotes
   (U+201C, U+201D, U+201E, U+2033) with `"` and curly single quotes (U+2018, U+2019, U+2032) with `'`; success → F
   `P07q`; failure → E `P03` with file, line, column and the 3 lines around it.

Everything outside the chosen span (greetings, explanations, questions, image prompts in prose) is ignored. The
parser never interprets text outside markers as data.

### 2.2 Inline form (one file)

`pack.yaml` may hold everything inline: `reels:` items as mappings, plus `characters:`, `locations:`, `props:` lists
of mappings. The importer treats an inline item exactly like the file of the same key/id. If both an inline item and
a file define the same key/id, the file wins (W `P05`). `PROMPT.md` asks for the split form (it allows continuation
after a cut-off), but a one-file pack is always valid.

### 2.3 Zip layout

```
any-name.zip                       (one wrapping folder is unwrapped, as today)
  pack.yaml                        required for v3 (must contain reelpack: 3)  - or bundle.txt instead (section 2.1 text)
  reels/<key>.yaml                 one per reel (optional if inline in pack.yaml)
  characters/<id>.yaml             new characters (v3 character entry, section 5)
  locations/<id>.yaml              new locations (section 6)
  props/<id>.yaml                  new props (section 7)
  images/<location_id>/bg.png      location image layers: bg | mg | fg, extension .png .jpg .jpeg .webp
  images/props/<prop_id>.png       prop images
  audio/<reel_key>/<NN>.wav        optional pre-recorded lines: NN = line number in the reel (01, 02, ...) or the
                                   full line id (01_bunty); .wav .m4a .mp3 (matched with packs.match_line_id)
  music/<file>  sfx/<file>         optional own audio, referenced as music/<file> and sfx/<file>
  *.md *.txt (other than bundle.txt)   ignored (README, notes)
```

* Detection: a zip is v3 when `pack.yaml` has a `reelpack` key or `bundle.txt` exists; otherwise it goes to the
  legacy importer (`packs.import_pack`, unchanged).
* Allowed paths are exactly the patterns above (`.yaml`, `.yml` or `.json` for data). Any other file → W `X03`
  (ignored). A path with `..`, a leading `/`, a backslash, a drive letter, a NUL or a symlink entry → E `X01` and the
  whole pack is refused (zip extraction uses `safety.extract_zip`, which already refuses these).
* Limits: `MAX_ZIP_UPLOAD` 500 MB, `MAX_ZIP_ENTRIES` 2000, `MAX_ZIP_TOTAL` 1 GB, `MAX_ZIP_RATIO` 200 (existing).
* With `bundle.txt` and data files both present, data files win per path (W `P05`).

### 2.4 How images travel

| Situation | How |
|---|---|
| The AI can make images (ChatGPT, Gemini) | The user downloads them and either (a) uploads each onto its **slot** in the Studio (Story card → Images), or (b) zips them as `images/<location_id>/<layer>.png` (an **image top-up zip**: a zip with only `images/` is matched to the open reel's pack and fills slots). |
| Text-only AI | The pack still names every image with its exact prompt (section 6.6). Slots stay empty; the location renders from its stand-in pieces or its `fallback` (S8). |
| AI gives URLs or base64 | Ignored (W `A06`). The Studio never downloads anything and never decodes base64 from a pack. |

A slot id is `<location_id>/<layer>` or `props/<prop_id>`. File names on disk are generated by the Studio, never taken
from the upload.

### 2.5 Versions

* `reelpack: 3` (integer) in `pack.yaml` is required for v3. A missing value with otherwise v3 keys → F (assumed 3).
* `reelpack` greater than the Studio's highest supported version → E `P08` ("This pack needs a newer Reel Studio").
  Same major with unknown keys → W `S03` per key (forward compatible).
* **v1/v2 (legacy)** = today's zip: one episode `.yaml/.json` at the top (format 1 or 2), `characters/`, `audio/`,
  `music/`, `sfx/`, `images/`, `direction.md`. Imported by the existing `packs.import_pack` unchanged.
* A pasted engine episode (YAML with `shots:`, no `reelpack`) is wrapped into a one-reel v3 pack
  (`pack_id = slugify(title)`, reel key `main`, `shots` mode) and goes through v3 validation (F `P01d`).
* `catalog: "<catalog_version>"` (optional) records which catalog the AI saw. A different version than the live one
  → I only; values are validated against the live catalog.

### 2.6 YAML rules (writer) and how the reader copes

| Rule for the AI | Reader when broken |
|---|---|
| Use YAML; JSON is also accepted (YAML 1.2 superset is parsed with `yaml.safe_load`). | — |
| Every text (dialogue, titles, captions, prompts, notes) in **double quotes**; inside, write `\"` for a quote. Multi-line notes use `|` block scalars. | Parse error → curly-quote retry (2.1 step 9) → E `P03`. |
| Times are strings: `"0.8s"` (seconds from the shot start), `"-0.5s"` (before the end), `"40%"` (share of the shot). | A bare number gets the engine meaning of that key (table 11.6) and W `S07`. |
| Colours are quoted 6-digit hex without `#`: `"e8483a"`. | `#e8483a`, `E8483A`, `"#fff"` → normalised (F `S08`); a colour name from `catalog.colours` → its hex (F); anything else → field default (W). |
| Ids are lowercase `a-z`, `0-9`, `_` (catalog ids may contain `-`, write them exactly). | Uppercase, spaces, hyphens in new ids → slugified (F `S09`), references rewritten. |
| Booleans are `true`/`false`. Never `yes`, `no`, `on`, `off` as values. | A boolean where text is expected (YAML read `no`/`on`) → E `S02` naming the field ("quote it"). |
| Lists are YAML lists. | A single scalar where a list is expected → one-item list (F `S02`). A comma-separated string for an id list → split (F). |

---

## 3. `pack.yaml` (the manifest)

| Field | Type | Req | Default | Allowed / limits | Meaning |
|---|---|---|---|---|---|
| `reelpack` | int | yes | (3 with F) | `3` | Contract version. |
| `pack_id` | str | yes | `slugify(title)` (F) | `^[a-z0-9][a-z0-9_-]{2,47}$` | Idempotency key. Reuse it when re-sending a corrected pack; a new idea gets a new id. |
| `title` | str | yes | — | 1-200 chars | Pack title (series name when it is a series). |
| `catalog` | str | no | — | catalog version string | The `catalog_version` printed at the top of CATALOG.md. |
| `made_with` | str | no | — | ≤ 80 | Free text, e.g. `"ChatGPT"`. Shown in the report. |
| `domain` | str | no | none ("Other") | from catalog: `domains`, or a new slug | Default domain of every reel. A new slug is accepted as a tag-only domain (CAST_SPEC 2.6, I). |
| `genre` | str | yes | domain's genre, else `comedy` (F) | from catalog: `presets` | Default genre preset of every reel. |
| `language` | str | no | domain's first language, else `hinglish` | `hindi`, `hinglish`, `english` | Default reel language. |
| `series` | map | no | — | `{name: str ≤ 120, parts: int 1-12}` | Marks a series; reels carry `part`. |
| `platforms` | list | no | `[instagram, youtube]` | `instagram`, `youtube` | Informational (both share one master file). |
| `target_seconds` | int | no | preset/domain default (comedy 35, horror 40, motivational 30, drama 45, romance 40, thriller 40, kids 30) | 10-90 | Default per reel. > 60 → W `D05`. |
| `credits` | map | no | — | `{script: str, idea: str, ai: str}` each ≤ 120 | Stored with publish data. |
| `assumptions` | list[str] | no | `[]` | ≤ 10 items, ≤ 200 chars each | Choices the AI made without asking; shown in the report. |
| `reels` | list | yes* | all `reels/*.yaml` in bundle order | 1-12 entries; each a reel key (string, file `reels/<key>.yaml`) or an inline reel mapping | The reels in order. *May be omitted when reel files exist (F). |
| `characters` | list[map] | no | `[]` | ≤ 12 | Inline new characters (section 5). |
| `locations` | list[map] | no | `[]` | ≤ 8 | Inline new locations (section 6). |
| `props` | list[map] | no | `[]` | ≤ 12 | Inline new props (section 7). |

Unknown top-level keys → W `S03` (ignored). A pack produces at most 24 reels after twin expansion (E `S10` above).

---

## 4. Reels: `reels/<key>.yaml`

### 4.1 Reel fields

| Field | Type | Req | Default | Allowed / limits | Becomes |
|---|---|---|---|---|---|
| `key` | str | yes | file stem | `^[a-z0-9][a-z0-9_]{0,23}$`, unique in the pack | `<ep>.reel.yaml: pack.key` |
| `id` | str | no | derived (4.5) | slug ≤ 56 chars | episode id (twin suffix added) |
| `title` | str | yes | pack title (+ " · Part n") | 1-200 | episode `title` |
| `part` | int | no | — | 1-99 | episode `part`; `series` = pack `series.name` |
| `language` | str | no | pack `language` | `hindi`, `hinglish`, `english` | episode `language` |
| `languages` | list[str] | no | — | 2-3 distinct of the above | **twin**: one reel per language (4.5) |
| `domain`, `genre` | str | no | pack values | as in pack | sidecar `domain`; episode `genre` |
| `target_seconds` | int | no | pack value | 10-90 | episode `target_seconds` |
| `captions` | bool | no | `false` | — | episode `captions` (skill: no captions unless asked) |
| `cast` | list[id] | no | derived from lines/shots | existing ids or new ids of this pack, ≤ 12 | check only (CAST_SPEC D3 derives the cast) |
| `extras` | list[id] | no | `[]` | ids, ≤ 8 | sidecar `extras` (characters added without lines) |
| `locations` | list[id] | no | locations used in lines/shots | catalog or pack location ids; first = default location | check + default |
| `logline` | str | no | — | ≤ 300 | episode `description` |
| `hook` | str/map | no | — | str ≤ 200, or `{note, text, style, cold_open}`: `text` ≤ 90 (or `{<lang>: text}` for twins), `style` `pov`/`question`/`stat`/`warning`/`none`, `cold_open` a shot number (1 = first) | a str (or `note`) is prepended to the direction notes as `Hook: ...`; `text`/`style`/`cold_open` become the episode's `hook:` block (craft_version 2 reels: a text card in the top of the safe box for up to 2.5 s, and the cold-open shot played first) |
| `ending` | str | no | `resolve` | `resolve`, `cliffhanger`, `loop`, `sentence-loop` | `cliffhanger: true` for cliffhanger; `loop: true` for loop; `loop: sentence` for sentence-loop (the last line runs on into the first); resolve writes nothing (a craft_version 2 reel then takes its genre's loop default) |
| `next` | str | no | next part's key | a reel key of this pack | episode `next` = that reel's episode id |
| `direction` | str | no | — | markdown ≤ 32 KB, no NUL, no code fences | `episodes/<ep>.direction.md` (reel notes, highest precedence) |
| `music` | str/map | no | `preset` | `preset`, `none`, `{instrument, notes, step, volume}` (catalog `music.instruments`), or `music/<file>` (zip only) | episode `music` (`none` → `false`, `preset` → key omitted) |
| `lines` | list | one of | — | 1-120 items (4.2) | spoken and silent shots via auto-shotting (4.4) |
| `shots` | list | one of | — | 1-150 items (4.3) | episode `shots` |
| `publish` | map | no | preset template | section 9 | `episodes/<ep>.publish.yaml` |
| `engine_rev` | int | no | `2` | `1`, `2` (a key spelt close to it, `engin_rev`, `engine-rev`, `engine_revision`, is read as it: F `S03`; another value: W `S04`, `2` used) | episode `engine_rev`: every imported reel is a new reel and renders with the current engine rules (`2`); `1` keeps the rules of reels made before Stage 0 (EPISODE_FORMAT.md, Engine revisions). AIs need not write it |

Neither `lines` nor `shots` → E `S01`. Both → `shots` used, `lines` ignored (F `S05`).

### 4.2 `lines` (script mode)

Each item is one beat. Spoken items need `speaker` + `text`; a silent beat has `speaker: null` (or `silent: true`).

| Field | Type | Req | Default | Allowed / limits | Effect |
|---|---|---|---|---|---|
| `speaker` | id or null | yes | — | catalog character or a new character of this pack | the voice; line id `NN_<speaker>` |
| `text` | str or map | yes (spoken) | — | ≤ 300 chars; twin reel: `{hindi: "...", english: "..."}` with **every** language of the reel | engine `dialogue` (what the user reads and records) |
| `style` | str | no | inferred from `direction` (engine rule: whisper/fusfus → whisper; shout/scream/yell/loud/chilla → loud) else `normal` | `normal`, `whisper`, `loud` | engine `style` |
| `emotion` | str | no | `idle` | from catalog: `emotions` (synonyms 11.4) | the speaker's `mood` |
| `direction` | str | no | — | ≤ 200 | engine `direction` (acting note; shown when recording) |
| `to` | id | no | previous speaker if on screen | a character in the scene | addressee: eyelines, two-shot/OTS partner |
| `with` | list[id] | no | inherited from the previous line in the same location; first line: `[]` | ≤ 3 | who else is on screen |
| `location` | id | no | previous line's; first: reel `locations[0]`, else the genre preset default | catalog/pack location | shot `background`/`location` |
| `beep` | list or map | no | — | words that occur in `text`; twin: `{hindi: [...], english: [...]}` | engine `beep: [{word}]`; clean and uncensored exports are automatic |
| `caption` | str or map | no | `text` | ≤ 120 chars; twin: per language | engine shot `caption` (shown only when captions are on) |
| `lang` | str | no | reel language | `hindi`, `hinglish`, `english`, `sanskrit` | sidecar `line_meta.lang` (recording card; caption font) |
| `say` | str | no | — | ≤ 300 | sidecar `line_meta.say`: reading guide for the recorder (e.g. Latin transliteration of a Sanskrit shloka) |
| `shot` | str | no | auto (4.4) | from catalog: `shot.sizes` | size hint for this line's shot |
| `angle` | str | no | `eye` | from catalog: `shot.angles` | — |
| `gesture` | str | no | from the emotion (engine default pose) | from catalog: `gestures` | the speaker's gesture |
| `held` | str or map | no | — | from catalog: `held_items`; one item per hand `{right: bottle, left: phone}` or `{item, hand}`; a state from catalog `items.states`: `{item: book, state: open}`, `{right: {item: ring-box, state: open}, left: bouquet}` | the speaker holds it (Stage 0a: names by alias or nearest match, F `S04`; a misspelt state is read as the item's nearest state, F `S04`, an unknown one dropped, W `R03`) |
| `wear` | list | no | — | from catalog `items.worn`: names or `{item, <param>: value}` (`color`, the watch's `hand`, `state` from `items.states`) | the speaker wears them in this line's shot (engine cast `wear`) |
| `marks` | str or list | no | — | from catalog `engine.marks.ids`: a name, `none`, `-<mark>`, `{mark, start, end}` or a list | comic face marks on the speaker's face, on any emotion (engine cast `marks`, Stage 0c) |
| `back` | bool | no | false | — | the speaker is drawn from behind (engine cast `back`, Stage 0c) |
| `action` | map | no | — | one contact verb (catalog `actions`); `from` defaults to the speaker; times as strings | engine `action: [...]` |
| `sfx` | list | no | — | `[{name, at: "0.2s"}]` from catalog `sound.sfx` | engine `sfx` |
| `reaction` | map | no | — | `{<listener id>: <emotion>}` | listeners' moods; reaction shot mood |
| `punch` | bool | no | `false` | — | punchline: pause before, reaction shot after (4.4 A7-A8) |
| `pause_before` | str | no | preset `lead_in` | `"0.0s"`-`"2.0s"` | engine `lead_in` |
| `min_seconds` | str | no | preset | `"0.6s"`-`"30s"` | engine `min_seconds` |
| `silent` | bool | no | `false` | — | silent beat; `text` is then a description → `direction`; length `min_seconds` (default `"1.5s"`) |

### 4.3 `shots` (directed mode)

A shot is an **engine format-2 shot** (`EPISODE_FORMAT.md` "Shot fields", "Cast entries", "Shot sizes and angles",
"Contact actions"; `engine/schema.py` `SHOT_KEYS`, `CAST_KEYS`, `WALK_KEYS`, `REACT_KEYS`) with these v3 rules. The
allowed key sets are read from the **live** engine, so keys added by later stages are valid at once (G7 added shot
`react: {at, mood, gesture, who, except, leader, gap}` for group reactions in a wave, cast `listen: bool`, and
`{t, mood, gesture}` keyframes):

| v3 key | Rule |
|---|---|
| `location` | Preferred name for the place (catalog `locations` or a new location). Written as `location` once the engine supports it (G9); until then the importer writes `background: <fallback>` and records an upgrade. `background` is still accepted (legacy names). |
| `speaker` + `dialogue` | As the engine. `text` is accepted as an alias of `dialogue` (F). Twin reels: `dialogue`, `caption`, `beep` may be per-language maps (4.5). |
| `id` | Optional. Missing or invalid ids are generated with the shot's position k: spoken `kk_<speaker>`, silent `skk` (rule A2). Valid, unique author ids are kept, and references to them (`cover`, upgrades) follow a rename. |
| `size` | Preferred over legacy `type`. If both, `size` wins (F). |
| `emotion` (shot level) | Alias: the speaker's cast `mood` when the speaker's entry has none (F). |
| cast `emotion` | Alias of `mood` (F). |
| cast `pose` | `planned` values only (catalog `poses`, e.g. `padmasana`, `seated-stone`): fallback per catalog + upgrade. |
| cast `held` with hands | `{right: <item>, left: <item>}` or `{item: <item>, hand: right|left}` (Stage 0a): one item per hand, each matched against `held_items` the way the engine reads it (id, alias, then the nearest id or alias: `bottel` → `bottle`, F `S04`). Unknown → W `R03`, dropped; the message says what to write instead: a worn item named as held (`lolipop` → "use wear: [lollipop]"), a close catalog name ("did you mean …?") or the list of held items. |
| cast / line `wear` | A name or a list of names / `{item, <param>: value}` from catalog `items.worn` (Stage 0a; matched as `held` above: `hedfones` → `headphones`, F `S04`; unknown → W `R03`, dropped, with a held item's "use held: …", a "did you mean …?" or the list of worn items). |
| `props` item | Any name of the item registry (catalog `items`) is a placed prop: `{name: matka, x, y, scale}` on the floor or `{name: matka, surface: <location piece name>, at: -1..1}` on a piece's top (`surface`, not `on`: `on` means `of`). Alias / nearest match → F `R03` (read exactly as the engine reads it: `engine/items.resolve`, so `kettel` → `kettle`, `polis-cap` → `police-cap`; a short name only matches a word of about its length). A `surface` the shot's location does not have → W `R03` (`engine/locations.surface_problem`: not drawn, a stand-in counter / desk / table / stall, or a piece off the frame). The camera keeps a placed item in the picture (it cheats the set up / down, or pans it, engine/framing.frame_placed); when the framed shot still loses it (a full / wide at a low or high angle, past the cheat's limit) the engine check warns, W `S12` "the <item> on the <piece> is not in the picture ...: use `size: ...` or `angle: eye`" (a dry run framed as the render; the direction check's `layers` item reports the same). `state:` is read like a held item's (nearest state, F `S04`). A location piece `{piece: item, params: {item: <id>}}` matches its `item` param the same way. |
| `physics` | Things that fly, fall and bounce (engine format 2, `EPISODE_FORMAT.md` "Inserts, physics and FX"): `physics: {bodies: [{item: ball, x: 200, y: 300, v: [500, -600], at: "0.4s"}], heads: [pappu]}`; a bare list is read as `bodies`. Keys and body keys are the engine's (`engine/physics.PHYS_KEYS`, `BODY_KEYS`); others → W `S03`, dropped. A body's `item` is read as the engine reads it (catalog `engine.items.physics`: id, alias, then the nearest: `brik` → `brick`, F `R03`; unknown → W `R03`, body dropped). `from: <who>` (that person's hand; `release: true` lets go of the held item) and `heads` must be in the shot's cast (else W `R03`, dropped); numbers (`x`, `y`, `spin`, `count`, `speed` ...) must be numbers and `v` a pair (else W `R03`, dropped); `at` is a time. A block the engine would refuse is dropped with its reason (W `R03`). Also on a line in lines mode. |
| cast `held` as map | `{item: scroll, text: [...] or {hindi: [...], english: [...]}, open: {at, dur}}` (planned G15). Prop text is per-reel data (A2): a plain list is the same in both twins; a map gives each twin its own lines (the Hindi twin in Devanagari, the English twin in English, optionally the Sanskrit first); a twin missing a language is E `S06`. Until G15: fallback `held: paper` + the text as this shot's `caption` with `captions: true` + upgrade. |
| `lang`, `say` | Line meta (as in 4.2), moved to the sidecar. |
| times | Strings with units (2.6). The importer writes the engine form (numbers in seconds for `lead_in`, `tail`, `min_seconds`, `sfx.at`; time specs elsewhere). |
| positions | Numbers are design units (frame 720 x 1280). Prefer names: cast `position` (catalog `positions`), walk `from`/`to`: `off-left`, `off-right`, `mark`, or a position name (converted to its design x, F). |

**What the AI may omit in shots mode, and what the Studio fills in:**

| Omitted | Filled with |
|---|---|
| `id` | generated (above) |
| `location`/`background` | previous shot's; first shot: reel `locations[0]`, else the preset default |
| `size` (and `type`) | rule A4 of 4.4 applied to this shot |
| `angle` | `eye` |
| `cast` | the speaker alone (engine rule); silent shot without cast → E `S01` unless it has `focus` on a location detail |
| cast `mood` | `idle` (G7 adds listener acting) |
| cast `look` | `auto` (engine eyelines: listeners look at the speaker) |
| `camera` | `static`, except shot 1: `{move: push-in, amount: 0.08}` (hook needs movement on frame 1) |
| `transition` | `cut` |
| `min_seconds`, `lead_in`, `tail` | preset `pacing` |
| `focus` | the speaker |

Engine keys not in `SHOT_KEYS`/`CAST_KEYS` and not v3 aliases → dropped with W `S03` (kept in `packs/<pack_id>/received/`).

### 4.4 Auto-shotting (lines mode) — deterministic

Input: the reel's `lines`. Output: engine format-2 shots. The same input always gives the same shots.

| Rule | What |
|---|---|
| A1 Scene | A scene is a run of consecutive lines with the same `location`. Scene cast = speakers and `with` ids of the scene in order of first appearance, plus reel `extras` placed in that scene by `with`. |
| A2 Ids | One counter over all generated shots in order (the engine's own convention): shot k is `kk_<speaker>` when spoken, `skk` when silent (`01_bunty`, `s02`, `03_pappu`); 3 digits when there are more than 99 shots. |
| A3 Hook | Line 1: `size: close-up` of the speaker, `camera: {move: push-in, amount: 0.08}` (same as the shots-mode default), mood = emotion. |
| A3b Establish | Each later location change inserts a silent `wide` shot of the new scene's cast (`min_seconds: 1.2`, `cut`) before the first line there. At the reel start, if the first scene has 2+ characters, the establishing wide follows line 1. |
| A4 Size | First match wins: (1) the line's `shot` hint; (2) `style: loud` or emotion in {angry, shocked, scared} → `close-up`; (3) `style: whisper` and someone else in the scene → `two-shot` (speaker + `to`); (4) 2-person scene and the speaker changed → `ots` over the previous speaker; (5) 3+ in the scene → `medium` on the speaker, every 4th spoken line `wide`; (6) else `medium`. Then: if the size equals the previous shot's size, step to the next of the cycle `medium → close-up → two-shot → wide → medium` (skill: neighbouring shots must differ). |
| A5 Cast per shot | `close-up`/`ecu`: speaker (plus nobody); `two-shot`/`ots`: speaker + addressee (`to`, else previous speaker, else first other scene member); `medium`/`wide`/`full`: the scene cast, at most 4 (speaker, addressee, then scene order; W `D03` if more were in the scene). Each listener's mood = `reaction[id]` else `idle`. Speaker gesture/held/action from the line. |
| A6 Camera | `loud` → `shake`; a line ≥ 3.0 s estimated in `horror` or `thriller` → `{move: push-in, amount: 0.06}`; else `static`. (Estimated seconds = words / 2.6 + 0.4.) |
| A7 Reaction | After a `punch: true` line and after the last line: a silent `close-up` of the addressee (else the first other scene member), `min_seconds: 0.9`, mood = `reaction[id]` else `shocked`. None if the speaker was alone in the scene. |
| A7b Group reaction | When the scene has 3+ characters, the reaction after a `punch` line is a silent `wide` with the engine's group reaction instead (G7 `react`): `react: {at: "25%", mood: <reaction of the addressee, else shocked>, who: all, leader: <addressee>}`; listeners named in `reaction` get their own mood in their cast entry. |
| A8 Pause | A `punch: true` line gets `lead_in` = `pause_before` or `0.5`. |
| A9 Transition | `cut`, except the first shot after a location change in `horror`, `drama` or `motivational` → `fade-black`. |
| A10 Silent beats | `silent: true` lines → silent shot: `size` hint or `wide`, cast = scene cast, `direction` = text, `min_seconds` from the line or `1.5`. |
| A11 Contact | `action` keeps the engine grammar; `from`/`who` default to the speaker; `at` default `"0.35s"`. |

### 4.5 Twins, series and reel ids

* **Episode id:** `id` if given; else `slugify(series.name or pack title)`, cut to 52 chars, plus `_p<part>` when
  `part` is set; plus the twin suffix. Suffixes: hindi `_hi`, english `_en`, hinglish `_hg` (`reels.LANG_SUFFIX`).
  An id already used by a reel **not** from this pack/key → `_2`, `_3`, ... (I). An id used by this pack/key → update
  (12.3).
* **Twin (`languages`)**: one definition → one reel per language. Each reel gets the same shots; `dialogue`,
  `caption` and `beep` take that language's value. A text, caption or beep map missing a language of the reel → E
  `S06` (content cannot be guessed). A plain string where a map is needed → used for every language (W `S06w`: only
  right for names or untranslatable words). Sidecar `twin: {group: <id without suffix>, languages: [...]}`. Titles
  get ` · Hindi` / ` · English`. Per-language `publish` is allowed (section 9).
* **Two separate reels with `twin_of: <key>`** are accepted (F, grouped as a twin) when both have the same number of
  shots; else W and they stay separate.
* **Series**: reels with `part: 1..n` in order; `next` defaults to the next part's key; Part 2+ should open with a 2 s
  recap shown as action (skill section 13; the importer only checks that `part` values are unique, W otherwise).

---

## 5. New characters: `characters/<id>.yaml` in the pack

A pack only **defines** characters that are not in the catalog. Existing characters are referenced by id and never
redefined (a definition of an existing id is handled by 12.2).

### 5.1 Fields (v3 character entry)

| Field | Type | Req | Default | Allowed / limits | Becomes (engine `characters/<id>.yaml`) |
|---|---|---|---|---|---|
| `id` | str | yes | file stem | `^[a-z][a-z0-9_]{1,23}$`; not a catalog id; not in `catalog.reserved_ids` | `id` |
| `name` | str | yes | `id` title-cased (F) | 1-40 chars | `name` |
| `role` | str | yes | `"Guest"` (W) | ≤ 40 | roster `role`; `description` = role + personality |
| `kind` | str | no | `human` | `human`, `animal`, `creature` | `kind` |
| `species` | str | animal/creature | `dog` / `ghost` | from catalog: `look.species.animal` / `.creature` | `species` |
| `gender` | str | yes (human) | `neutral` (W) | `male`, `female`, `neutral` | `gender`, `v2.gender` |
| `age` | str | yes (human) | `young` (W) | `kid`, `teen`, `young`, `adult`, `old` | `age`, `v2.age` |
| `personality` | str | yes | `role` (W) | ≤ 160; one line about how they act (face, body, hands) | `v2.personality` |
| `tags` | list[str] | no | `[<reel domain>]` | domain slugs, ≤ 12 | roster `tags` |
| `scope` | str | no | `reel` | `reel` (guest: hidden from New reel picks unless "Show guests"), `permanent` | roster `guest: true/false` |
| `look` | map | no | default look (5.3) | 5.2, **only** catalog parts | `v2:` block (+ legacy keys, 5.4) |
| `voice` | map | no | `{want: {}}` | 5.5 | voice proposal (never written into the yaml) |
| `ref_note` | str | no | — | ≤ 300 | stored in `packs/<pack_id>/` only (design note for a human) |

### 5.2 `look` (= the engine `v2:` block; every value from `catalog.look`)

| Key | Type | Allowed (catalog section) | Default |
|---|---|---|---|
| `height` | number | 0.3-1.4 (1.0 = young adult man; kid ~0.66, teen ~0.9, old woman ~0.87) | by age+gender (`rig.DEFAULT_HEIGHT`) |
| `build` | str or map | `look.builds` (`slim`, `average`, `broad`, `heavy`, `kid`) or `{shoulders, hips, belly}` numbers (0.8-1.3, 0.8-1.3, 0-1) | kid → `kid`, female → `slim`, else `average` |
| `skin` | str | `look.skin_tones` name (`fair` … `deep`) or hex | `wheatish` |
| `face` | map | `shape` (`look.face_shapes`), `moustache` (`look.moustaches`), `wrinkles` bool, `gap_tooth` bool, `lashes` bool, `eye_scale` 0.8-1.3, `lips` hex, `brows: {color}` | shape `oval` |
| `hair` | map | `style` (`look.hair_styles`), `color` hex | style by gender (male `short`, female `ponytail`, old female `bun`), colour `1b1214` (old: `d8d5d0`) |
| `top` | map | `style` (`look.tops`), `color`, `accent`, `border` (saree/kurta trim), `collar`, `print` (bool, tshirt) | by role/gender (5.3) |
| `bottom` | map | `style` (`look.bottoms`), `color` | engine default for the top (`rig.DEFAULT_BOTTOM`) |
| `shoes` | map | `style` (`look.shoes`), `color`, `sole`, `socks` | engine default for the bottom |
| `accessories` | list | names from `look.accessories`, or `{name, color}` | `[]` |
| `colors` | map | animals: `fur`, `fur2`, `ear`; creatures: `skin`, `shade`, `brow` (hex) | engine defaults |
| `detail` | str | `standard` (the only value packs may use; `high` is reserved for engine-made characters, G15) | `standard` |

Planned parts (for example G15's `dhoti`, `angavastram`, `khadau`, hair `shikha`, accessories `tripundra`,
`rudraksha`, `janeu`) are accepted: the importer writes the catalog fallback (e.g. `dhoti` → bottom `pyjama` with the
same colour) and records an upgrade (12.5). Unknown parts → synonym table (11.4), else the field default (W `S04`).

### 5.3 Default look (when `look` is missing or partial)

Deterministic, from `gender`, `age`, `role` and the id:

| gender / age | build | hair | top | bottom | shoes |
|---|---|---|---|---|---|
| male kid | kid | messy | uniform | shorts | school |
| female kid | kid | braid | uniform | skirt | school |
| male teen/young | average | short | tshirt | jeans | sneakers |
| female teen/young | slim | ponytail | kurta | jeans | sandals |
| male adult | average | side-part | shirt | trousers | formal |
| female adult | slim | bun | saree | saree | sandals |
| male old | average | bald-sides | kurta | pyjama | sandals |
| female old | slim | bun | saree | saree | sandals |
| neutral (any age) | as male of that age | short | hoodie | jeans | sneakers |

* Role keywords override the top: `office|manager|boss|engineer|developer|hr` → `shirt` (boss: `blazer`); `teacher|professor` → `shirt-tie`; `student` → `tshirt`; `doctor` → `shirt` + accessory `lanyard`; `ghost` (creature) → no clothes keys.
* Colours: the top colour is picked from the 12-colour `catalog.wardrobe` list by `sha1(id) mod 12`, skipping colours
  already used as a top colour by another character in the same reel (contrast between characters).
* A partial `look` keeps every given key and fills only the missing ones.

### 5.4 What the importer writes

```yaml
# characters/<id>.yaml (written once; never rewritten by later packs unless 12.2 allows an update)
id: rohan
name: Rohan
description: "Rule-lawyer. Quotes the rulebook on his phone, pushes his glasses up."
kind: human
age: young
gender: male
voice: {speaker: "Hindi (Male)", text: "<first line of this character in the pack>", locked: false}   # legacy fallback only
v2: {height: 0.98, build: slim, skin: wheatish, face: {shape: long}, hair: {style: side-part, color: "1b1214"},
     top: {style: shirt, color: "4a6fa5"}, bottom: {style: trousers, color: "3a3a48"}, shoes: {style: formal, color: "2a2027"},
     accessories: [glasses], personality: "Quotes the rulebook on his phone, pushes his glasses up."}
```

* `voice.speaker` is a legacy Svara label chosen by gender and language (`Hindi (Male|Female)`, `English (Indian) (...)`);
  the real voice comes from 5.5 and lives in `voices/<id>.wav/.json` (CAST_SPEC 2.7).
* The file must pass `engine.characters.validate_character`; if it does not (a bug in the mapping), the character is
  not written and the report gets E `S04c` with the validator's message.
* Roster: `roster/roster.yaml` gets `<id>: {role, tags, origin: "pack:<pack_id>", guest: <scope == reel>}`.
* The model sheet `characters/sheets/<id>.png` is rendered by a background job after import (engine `sheets`), so the
  Voices card can show the face. It is not a golden test.

### 5.5 `voice`: library id or a request

```yaml
voice: {library: shaunak_young}                         # exact id from catalog.voices
voice: {want: {gender: male, age: young, style: casual, language: hinglish, tags: [young_male]}}
```

| Key | Allowed |
|---|---|
| `library` | an id from `catalog.voices` |
| `want.gender` | `male`, `female` (default: the character's gender; `neutral` → no filter) |
| `want.age` | `young`, `adult`, `mature` (default from the character: kid/teen/young → young, adult → adult, old → mature) |
| `want.style` | from `catalog.voice_styles` (today `casual`, `professional`, `sage`, `narrator`, `anchor`) |
| `want.language` | `hinglish`, `hindi`, `english` (default the reel language) |
| `want.tags` | from `catalog.voice_tags` (today `young_male`, `young_female`, `mature_male`, `mature_female`, `chanakya_hi`, `chanakya_en`, `narrator_female`, `anchor_male`) |

Selection (importer, deterministic):
1. `library` given and the id exists and is free in every reel of this pack that the character is in → use it. An
   unknown id → treated as a `want` with that entry's fields guessed from the id words (F `V01`).
2. Candidates = library voices whose gender matches (hard filter when given).
3. Remove voices already used by another character in any reel this character appears in (CAST_SPEC D4 uniqueness),
   and voices of the same persona as such a character (soft: only when other candidates remain).
4. Score: +3 per matching tag, +2 age, +2 style, +1 language, +1 in My voices (`voices/_my_voices.json`), +1 when its
   persona is not used by any character yet (keeps the channel's recurring voices distinct). Highest wins; ties → the
   one earlier in My voices (starred before unstarred), then library order.
5. No candidate → W `V02` ("Rohan has no voice: pick one in the Voices card"), nothing installed.
6. The winner is **installed unlocked** for the new character (`voices/<id>.wav` + meta `source: library`,
   `library_id`, `proposed_by: pack:<pack_id>`), exactly as the Voices card's library "Use" does. The user listens and
   locks it. Existing characters: a `voice` given for them → ignored (W `V04`).

---

## 6. New locations: `locations/<id>.yaml`

This is the **engine's** location file format (G9 implements it; G9 also rewrites the existing sets in it). A pack
location is written to `locations/<id>.yaml` unchanged after validation and fixes.

### 6.1 Coordinates

All geometry is in **design units**: the frame at rest is x 0-720, y 0-1280 (top-left origin, y down). A set may be
wider than the frame (`extent`) so the camera can pan or track. Safe box (faces, key items): x 43-633, y 179-832.
Characters stand with their feet on `stand_y`. A piece's anchor is the **centre of its bottom edge**: `x` = centre,
`y` = the line it stands on (for hanging things, the bottom of the hanging thing). `w`, `h` = size in the same units, so
a square is `w: 100, h: 100`.

### 6.2 Location fields

| Field | Type | Req | Default | Allowed / limits |
|---|---|---|---|---|
| `location` | int | yes | 1 (F) | `1` (file format version) |
| `id` | str | yes | file stem | `^[a-z][a-z0-9_]{1,39}$`, not a catalog id (12.2) |
| `name` | str | yes | id title-cased | ≤ 80 |
| `tags` | list | no | `[]` | slugs ≤ 12, e.g. `indoor`, `outdoor`, `night`, `transport`, `nature`, `sacred` |
| `fallback` | str | yes | by tags (11.5) else `plain` (F) | a **ready** catalog location: used whenever this location cannot be drawn (engine before G9, missing images and no pieces) |
| `light` | map | no | `{time: day, dir: upper-left, rim: auto}` | `time`: `day`, `dawn`, `dusk`, `night`, `indoor-day`, `indoor-night`; `dir`: `upper-left`, `left`, `right`, `upper-right`, `top`; `rim`: `auto`, hex, `false` |
| `palette` | map | no | from the genre's skill palette (catalog `palettes`) | 3-8 roles `name: hex`; role names `^[a-z][a-z0-9_]{0,15}$` (suggested: `sky`, `wall`, `floor`, `trim`, `wood`, `metal`, `foliage`, `accent`, `dark`, `light`). ≤ 5 hue families (W) |
| `set` | map | no | `{extent: [-360, 1080], stand_y: 860, horizon_y: 560}` | `extent`: [x0, x1] with x0 ≤ 0, x1 ≥ 720, width ≤ 2880; `stand_y` 600-1150 (feet line of the main row); `horizon_y` 300-900 (eye line of a standing adult) |
| `layers` | map | yes | — | `bg`, `mg`, `fg` (6.3); `bg` required |
| `life` | list | no | `[]` | 0-6 life actors (6.5); skill: 1-2 |
| `ambience` | str | no | by tags (G11) | from catalog: `sound.ambience`, or `none` |
| `must_show` | list | no | detail names | names of pieces the direction checker expects in wide shots |
| `notes` | str | no | — | ≤ 300 |

### 6.3 Layers

```yaml
layers:
  bg: {depth: 0.3, haze: 0.25, image: {file: bg.png, ...6.6}, pieces: [...]}
  mg: {depth: 1.0, pieces: [...]}
  fg: {depth: 1.35, blur: 6, image: {...}, pieces: [...]}
```

| Key | Type | Default (bg / mg / fg) | Meaning |
|---|---|---|---|
| `depth` | number 0-2 | 0.3 / 1.0 / 1.35 | parallax factor (camera pan/track/push moves the layer by depth × move) |
| `haze` | 0-0.6 | 0.25 / 0 / 0 | blend towards the palette `sky`/`wall` colour (lower contrast for distance; skill section 7) |
| `blur` | 0-12 | 0 / 0 / 6 | blur radius in du (fg is softly blurred) |
| `image` | map | — | one image for this layer (6.6) |
| `pieces` | list | `[]` | 0-120 pieces (6.4) |

Draw order: bg image → bg pieces → mg image → mg pieces → **characters** → fg image → fg pieces. A piece that should be
in front of characters (a desk edge, a pole close to the lens, a branch) goes in `fg`.

**Pieces and images in one layer:** when the layer's image file is present, the engine draws the image and only the
pieces with `over_image: true`. When the image slot is empty, it draws all pieces of the layer (the pieces are the
stand-in). When a layer has neither drawable pieces nor an image: `bg` → the `fallback` location is drawn instead of the
whole location; `mg`/`fg` → the layer is skipped (W `A01`).

### 6.4 Pieces

```yaml
- piece: window          # from catalog: pieces
  name: win_left         # optional, unique in the location, ^[a-z][a-z0-9_]{0,23}$ (needed for detail, life, focus)
  x: 150                 # centre of the bottom edge (du)
  y: 520                 # bottom edge (du)
  w: 180
  h: 240
  color: wall            # palette role or hex (main fill)
  color2: trim           # optional second colour (frame, trim, cloth)
  repeat: {n: 3, dx: 260}   # optional: n copies, dx apart (du)
  flip: false
  params: {panes: 2, view: tunnel}   # piece-specific, from catalog: pieces.<piece>.params
  detail: true           # a story detail: may be framed by `focus: <name>`; 2-4 per location
  seat: true             # only seat-capable pieces: characters with `seated: true, chair: seat` sit here
  over_image: false      # draw even when the layer's image is present
```

Common keys: `piece` (required), `x`, `y`, `w`, `h` (required except full-width pieces `sky`, `wall`, `floor`,
`ceiling`, `ground`, `water`, `mountains`, `hills`, which span `extent` and take only `y`/`h`), `name`, `color`,
`color2`, `repeat`, `flip`, `params`, `detail`, `seat`, `over_image`. Unknown params → W (ignored). Numbers out of the
catalog range → clamped (F).

**Piece list (contract for G9; `catalog.pieces` is authoritative and adds status, ranges and defaults):**

| Family | Piece | Params |
|---|---|---|
| sky and nature | `sky` | `time` (day/dawn/dusk/night), `clouds` 0-6, `stars` bool |
| | `sun`, `moon` | sun `glow` bool; moon `phase` full/half/crescent |
| | `cloud` | `puffs` 2-5 |
| | `mountains`, `hills` | `ridges` 1-4, `snow` bool |
| | `ground` | `surface` grass/dirt/sand/stone/mud/road |
| | `water` | `kind` river/lake/pond/sea, `flow` bool |
| | `tree` | `kind` neem/peepal/banyan/palm/pine/mango/bare, `sway` bool |
| | `bush`, `grass`, `flowers` | `count` 1-12 |
| | `rock` | `shape` round/flat/boulder (flat + `seat: true` = the stone to sit on) |
| | `path` | `surface` dirt/stone/brick |
| | `fire` | `kind` campfire/yajna_kund/diya/torch, `size` 0.5-2 |
| built | `wall` | `pattern` plain/tiles/bricks/panels/stone/cracked, `skirting` bool |
| | `floor` | `surface` tiles/wood/stone/carpet/mud/metal/marble, `lines` bool (perspective) |
| | `ceiling` | `lights` tube/panel/bulb/none |
| | `window` | `panes` 1-6, `view` sky/city/trees/night/tunnel/none, `curtains` none/plain/pattern, `bars` bool, `broken` bool |
| | `door` | `style` wood/metal/glass/sliding/gate/curtain, `open` 0-1 |
| | `arch`, `pillar` | pillar `style` round/square/carved |
| | `stairs` | `steps` 3-20 |
| | `railing`, `fence` | fence `style` wood/bamboo/iron/wire |
| | `roof`, `hut` | `style` tile/tin/thatch |
| | `building` | `floors` 1-12, `lit` 0-1, `style` house/shop/office/haveli/tower |
| | `stall` | `kind` chai/fruit/paan/snacks/generic, `steam` bool |
| | `shrine`, `well` | — |
| | `sign`, `poster` | `text` ≤ 24 chars (no brand, logo or real person), `shape` rect/round/arrow |
| | `board` | `kind` black/white/notice, `text` ≤ 60 chars, `scribbles` bool |
| | `display` | `text` ≤ 40 chars (LED), `scroll` bool |
| | `map` | `kind` route/city/world (a metro route map is `route`) |
| furniture | `bench`, `sofa` | seat-capable |
| | `chair` | `style` plastic/wooden/stool/office; seat-capable |
| | `seat_row` | `count` 2-8, `style` metro/bus/waiting; seat-capable |
| | `table` | `kind` office/dining/card/tea/chowki, `cloth` bool |
| | `desk` | `monitor` bool |
| | `counter` | `kind` plain/reception (a hotel front desk: front panel, accent band, kickplate; `plain` draws as before); a placed item's `surface: counter` |
| | `shelf`, `cabinet`, `cupboard`, `bed` | shelf `items` books/bottles/files/pots |
| | `mat` | `kind` dari/chatai/rug |
| fixtures | `pole` | vertical grab pole (floor to ceiling) |
| | `handrail` | horizontal overhead rail, `straps` 0-10 |
| | `lamp` | `kind` street/ceiling/table/lantern/tube/bulb, `on` bool |
| | `fan` | `kind` ceiling/table/wall |
| | `clock`, `frame`, `calendar`, `plant`, `tulsi`, `cooler`, `printer`, `monitor`, `tv`, `curtain`, `wires` | monitor/tv `on` bool |
| transport | `vehicle` | `kind` scooter/bike/car/auto/bus/metro/cycle/cart |
| people (no faces) | `crowd` | `count` 1-20, `pose` standing/seated/walking — flat faceless silhouettes in palette colours |
| horror | `cobweb`, `debris` | — |

A metro coach is built only from these: `wall` (panels), `floor` (metal), `ceiling` (tube), `window` ×3 (`view: tunnel`),
`door` (sliding), `seat_row`, `pole`, `handrail` (straps), `display`, `map` (route), `crowd` (seated), life
`window_scroll` + `shake`.

### 6.5 Life (background actions)

```yaml
life:
  - {type: fan_spin, target: fan_1}
  - {type: passerby, layer: bg, kind: person, every: "3.5s", dir: left}
```

| `type` | Params | Notes |
|---|---|---|
| `fan_spin`, `clock_tick`, `flicker`, `blink`, `sway`, `steam`, `smoke`, `flame`, `water_flow`, `crowd_bob` | `target`: a piece `name` or a piece type (all of that type) | animates a piece |
| `window_scroll` | `target`, `speed` 0.2-3, `dir` left/right | the view in windows moves (metro, bus, car) |
| `shake` | `amount` 0-1 | a subtle rumble of the mg layer (vehicle interiors) |
| `passerby` | `layer` bg/mg, `kind` person/scooter/car/auto/cow/dog/cycle, `every` time, `dir` left/right | faceless silhouette crossing |
| `birds`, `leaves`, `fireflies`, `dust`, `rain` | `count` 1-30 | particles |
| `students` | `act` whisper/sleep/paper_plane | classroom kit only (exists today in the classroom set) |

Unknown `type` → dropped (W `S04`).

### 6.6 Image layers (AI-generated backgrounds)

```yaml
image:
  file: bg.png                 # zip: images/<location_id>/bg.png ; text bundle: the slot name, uploaded later
  size: [1152, 2048]           # what the prompt asks for (px); any size inside the limits is accepted
  alpha: false                 # bg: false ; mg/fg: true
  chroma: "00ff00"             # mg/fg only: the flat background colour to key out when the image has no transparency
  stand_y: 1720                # optional: where feet stand in THIS image (px from the top), used to align with set.stand_y
  prompt: "..."                # the exact prompt for an image model (6.7)
  negative: "..."              # optional: things to avoid, for models that take a negative prompt
  snap: true                   # engine: palette-snap to the flat style (default true)
```

Image requirements (checked at upload/import; failures leave the slot empty with a W and the stand-in renders):

| Rule | Value |
|---|---|
| Formats | PNG, JPEG, WebP (sniffed from bytes, not the extension). Never SVG, GIF, TIFF, HEIC, animated images (E for that slot). |
| Size | short side ≥ 720 px (≥ 1080 recommended; below → W `A03`, upscaled), each side ≤ 4096 px, ≤ 16.7 MP, file ≤ 20 MB |
| Aspect (w/h) | bg: 0.50-0.80 (9:16 = 0.5625; 3:4 = 0.75 gives room for pans and tracks). Outside → centre-cropped into range (F `A04`). mg/fg: cover-fitted to the bg canvas. |
| Recommended sizes | 1152 x 2048 (9:16) or 1536 x 2048 (3:4); 1024 x 1792 and 1024 x 1536 are fine |
| Alpha | bg: alpha ignored (flattened on the palette `sky`/`wall`). mg/fg: real transparency, or a pure flat `chroma` background that is keyed out (distance ≤ 60 in RGB, 1 px edge despill). No transparency and no chroma pixels → slot rejected (W `A05`). |
| Content | No people, animals, characters, faces, text, letters, logos, brands, watermarks, frames or borders. bg/mg leave an open floor area across the middle for the characters. fg only at the edges (bottom 25 % and/or one side), the centre empty. |
| Processing (Studio, at import) | Pillow `Image.MAX_IMAGE_PIXELS` cap, `verify()` then reopen and `load()`, single frame, EXIF orientation applied then **all metadata dropped**, ICC → sRGB, re-encoded as PNG to `assets/locations/<id>/<layer>.png`. A 256 px preview is made for the slot. |
| Processing (engine, at render, G9) | cover-fit to the set canvas; `snap`: median filter + k-means to ≤ 8 colours, each moved towards the nearest palette role (flat 2D look, no texture or gradient); bg haze, fg blur per layer; cached by file hash. |

### 6.7 Prompt template for an image model

The AI fills `{...}` and writes the result into `image.prompt`; `CATALOG.md` repeats this template.

* **bg:** `Flat 2D vector illustration, background plate for a vertical 9:16 animated cartoon reel. {Place, 1 sentence}.
  {Time of day} light from the {light dir}. Eye-level camera, horizon at about 44% from the top, floor visible in the
  bottom 35%, open empty floor in the middle for characters. Limited palette of {4-6 hex colours from the location
  palette}: flat colour shapes, simple darker flat shadow shapes, no gradients, no texture, no photo, no 3D render,
  soft low contrast for distance. No people, no animals, no characters, no text, no letters, no logos, no watermark,
  no border. Portrait {W}x{H}.`
* **mg:** same style; `Only the {objects at the characters' depth: benches, seats, poles...} standing on the floor at
  the sides, everything else pure flat #00FF00 green (or transparent).`
* **fg:** same style; `Only {foreground objects: a desk edge at the bottom / a branch from the left side}, very close to
  the camera, covering at most the bottom quarter and one side; everything else pure flat #00FF00 green (or transparent).`
* **negative** (optional): `people, person, face, character, text, letters, logo, watermark, gradient, photorealistic, 3d, texture, noise, frame, border`.

---

## 7. New props: `props/<id>.yaml`

A new prop is a small object built from pieces or one image. Catalog props (`props`) and held items (`held_items`)
are used directly and need no definition.

| Field | Type | Req | Default | Allowed |
|---|---|---|---|---|
| `id` | str | yes | file stem | `^[a-z][a-z0-9_]{1,23}$`, not a catalog prop/held item |
| `name` | str | yes | id | ≤ 40 |
| `fallback` | str | yes | `none` (F) | a ready catalog prop or held item, or `none` |
| `held_like` | str | no | — | a catalog held item (`phone`, `report-card`, `paper`, `tiffin`, `note`, `key`, `cup`): makes the prop holdable with that item's grip geometry (`held: <id>`, `give`) |
| `size` | [w, h] | yes | [60, 60] | du, 10-400 |
| `pieces` | list | one of | — | pieces with x, y relative to the prop's bottom centre (0, 0) |
| `image` | map | one of | — | as 6.6 with `alpha: true`, `size` square-ish 512-2048 px, slot `props/<id>` |
| `text` | str | no | — | ≤ 40 chars drawn on the prop (cards, signs); no brands |

Use in shots: `props: [{name: <id>, x, y, scale, layer: back|front, start, end}]` (engine prop syntax) or cast
`held: <id>` when `held_like` is set. Until the engine supports pack props (G9), the importer writes `fallback` and
records an upgrade. Brand rule: a card game is "colour cards" (no UNO logo or Mattel art); saying "Uno" in dialogue is fine.

---

## 8. Sound

| Where | Field | Allowed | Default |
|---|---|---|---|
| reel | `music` | `preset`, `none`, `{instrument, notes, step, volume}` (catalog `music.instruments`), `music/<file>` (zip) | `preset` (the genre's generated bed) |
| line / shot | `sfx` | `[{name, at}]`: `name` from catalog `sound.sfx[<genre>]` (named recipes) or `sound.synth` types with params; `{file: sfx/<file>, at}` (zip only); `{sound: <id>, at, gain_db}` with a My sounds id from catalog `my_sounds` or `builtin.<genre>.<name>` (docs/SOUNDS.md). `at` = seconds string, negative from the end. `gain_db` = dB number or `"-3dB"`. | none (transitions add their own sound) |
| shot | `music: false` | mutes the bed during the shot | `true` |
| location | `ambience` | catalog `sound.ambience` (planned G11), `none` | from location tags |

Resolution order of one sfx (`norm_sfx`; `n` = `sound` or else `name`): `file:` unchanged → a library id →
`{sound: id}` (a copied / not-cleared sound also gets W `R03` "it becomes a cue, not part of the video") →
`builtin.<genre>.<name>` / `builtin.synth.<t>` (own genre → `name`) → a preset name or synth type → `{name}` (old
packs' `{sound: boom}` still means the preset `boom`) → another genre's recipe (F `R03`) → fuzzy over preset names,
synth types, library ids and slugged library names (F `R03`) → dropped (W `R03`, listing the genre's names and up to
5 library ids). A pack never names a film, song or meme clip: the owner adds those in the app (they become cues).

Unknown sfx name → nearest catalog name (F) or dropped (W). Planned sound events (G11: footsteps from walks, door, phone
buzz) are automatic and need nothing in the pack. Music must be original or properly licensed: a pack never names a
commercial song.

---

## 9. Publish metadata

```yaml
publish:
  title: "Metro mein mila Pappu 😭"                        # YouTube Shorts title, also the first caption line; ≤ 100 chars
  caption: "Jab metro mein ex-classmate mil jaaye..."      # Instagram caption / YouTube description; ≤ 2200 chars, no hashtags inside
  hashtags: ["#desicomedy", "#delhimetro", "#hinglish"]    # 3-15 recommended (IG max 30); each ^#[^\s#]{1,60}$
  cover: {line: 4, at: "50%"}                              # cover frame: spoken line number (1-based) or {shot: "<shot id>"}, at = time in that shot
  pinned_comment: "Part 2 kal!"                            # optional, ≤ 300
```

Twin reels may use `publish: {hindi: {...}, english: {...}}`. Written to `episodes/<ep>.publish.yaml` as `caption`
(title + blank line + caption), `hashtags` (space-joined string, as `store.save_publish`), plus the extra keys `title`,
`cover`, `pinned_comment`, `credits` (from the pack). Missing `publish` → the preset template (`store.default_publish`).
A bad `cover` reference → line 1 at 50 % (F `R08`). Over-long text → cut at the limit (F).

---

## 10. The catalog

### 10.1 Contents (`catalog.json`, section by section)

| Section | Content | Source in code/data |
|---|---|---|
| `meta` | `catalog_version` (`YYYY-MM-DD.<sha256[:6]>` of the rest), `generated`, `engine_git`, `reelpack: 3`, `formats: [2]` | tool |
| `limits` | every limit of this spec | `app/api/packs_v3.py` constants |
| `languages`, `line_langs`, `styles` | `hindi/hinglish/english`, + `sanskrit` for line meta, `normal/whisper/loud` | `schema.LANGUAGES`, `STYLES` |
| `presets` | id, description, palette, pacing (min/max seconds), default location, sfx names, target_seconds | `presets/*.yaml` |
| `domains` | id, label, genre, languages, brief summary (first lines of `World` and `Do / Don't`), `brief: bool` | `directions/*.md`, roster tags |
| `characters` | id, name, kind, species, age, gender, role, tags, personality, look summary (one line: hair, top, bottom, colours), voice `{library_id, name, locked}`, `status`, `guest`, `origin` | `characters/*.yaml`, roster, `voices/<cid>.json` |
| `reserved_ids` | `{characters: [...], locations: [...], props: [...]}`: ids the engine will add (e.g. character `chanakya`, locations `ashram`, `metro_platform` until their stage lands; then they move to their section as ready). Packs reference reserved ids (planned, with fallback) and never define them | tool constant + engine stages |
| `look` | kinds, species (animal, creature), ages, genders, height range, builds, skin_tones `{name: hex}`, face_shapes, moustaches, face flags, hair_styles, tops (with which take accent/border/collar/print), bottoms, shoes, accessories `{name: default colour}`, planned parts with fallbacks | `rig.*`, `characters.SKIN_TONES`, `characters.ACCESSORIES` |
| `colours`, `wardrobe` | 30 colour names → hex in the flat style; the 12-colour wardrobe list | tool table |
| `voices` | id, name, description, gender, age, style, language, tags, persona, starred, `used_by` | `voices/library/library.json`, `_my_voices.json`, voice index |
| `voice_styles`, `voice_tags` | distinct values from the library | library |
| `emotions` | v2 moods with a one-line meaning and their aliases (`grin → happy` ...) | `rig.EXPR`, `rig.MOOD_ALIAS`, `figures.MOODS` |
| `gestures` | v2 gestures with meaning; which are two-handed | `rig.GESTURES`, `contact.TWO_HANDED` |
| `poses` | planned poses (G15: `padmasana`, `seated-stone`, `reading`) with fallbacks | engine stages |
| `looks`, `positions` | eye directions; named positions with design coords | `shots.LOOKS`, `shots.POSITIONS` |
| `held_items`, `chairs`, `actions` | `phone, report-card, paper, tiffin, note, key, cup`; `plastic, wooden, stool` (+ `seat` planned); verbs `give, handshake, hug, sit, stand` with params; cast `walk` keys | `contact.*`, `schema.WALK_KEYS` |
| `shot` | sizes, angles, lenses, focus parts, pov masks, split layouts, camera moves (+ `track`), transitions, visual and voice effects, time-spec rules | `framing.*`, `shots.*` |
| `props` | legacy props with params | `props.NAMES`, EPISODE_FORMAT |
| `locations` | id, name, kind (`legacy`, `pieces`, `images`), tags, light time, `stand`, details (focus targets), must_show, palette, status, `origin` | `backgrounds.NAMES`, `bg2.DETAILS`, `locations/*.yaml` |
| `pieces`, `life` | every piece and life type with params (type, range, default), seat-capable flag, status | `engine/pieces.py` registry (G9) |
| `palettes` | skill section 10 palettes per mood/genre | presets / skill table |
| `sound` | `sfx` per genre, `synth` types, `ambience`, `music.instruments`; `engine.sound.sfx_forms` lists the three sfx forms (`{name, at}`, `{file: sfx/<file>, at}`, `{sound: <my sound id>, at, gain_db}`) | presets, `audio.SFX_TYPES`, `audio.INSTRUMENTS` |
| `my_sounds` | `[{id, name, category, tags, description}]` sorted by id: only My sounds with `ai_catalog: true` **and** `bake: yes` (copied / private sounds never appear). `CATALOG.md` has a "My sounds" section (at most 120 lines, then one line per category); `PASTE_SHORT.md` only a count line | `sounds/index.json` (`export_catalog --sounds`; a missing file keeps the committed list) |
| `synonyms` | the tables of 11.4 (so the AI can see what the Studio maps) | tool |
| `planned` | every planned value: `{section, value, stage, fallback}` | engine stages |
| `image_prompt_templates` | section 6.7 | tool |

Each value in an enum list is either a plain string (ready) or `{value, status: "planned:G9", fallback: "..."}`.

### 10.2 `CATALOG.md`

The same data as compact markdown for an AI: one heading per section, comma lists for enums, small tables for
characters (id, name, role, tags, look one-liner, voice), voices (id, gender/age/style/language, tags), locations (id,
kind, tags, details) and pieces (id, params). Planned values are marked `(planned G9 → fallback x)`. Target ≤ 45 KB.
The first line is `Catalog <catalog_version> (Reel Studio reel pack v3)`.

### 10.3 Generation and freshness

* `tools/export_catalog.py [--root R] [--out pack_kit] [--check]`: imports engine modules read-only, reads data files,
  writes `catalog.json`, `CATALOG.md`, `PASTE_INTO_AI.md`. Deterministic output (sorted, no timestamps except
  `generated`, which is excluded from the version hash). `--check` exits 1 when the files differ (used by a test).
* A test fails when `pack_kit/catalog.json` is out of date for the code and tracked data (G13 owns it after the merge).
* The Studio builds a **live** catalog in memory (cached by the mtimes of `engine/`, `presets/`, `directions/`,
  `roster/`, `characters/`, `locations/`, `props/`, `voices/library/library.json`, `voices/_my_voices.json`,
  `sounds/index.json`; the version also includes the sorted My sounds ids) and serves it at
  `GET /api/pack-kit/catalog` and `GET /api/pack-kit/paste` (the live `PASTE_INTO_AI.md`). Validation always uses the
  live catalog.

### 10.4 Planned values today (2026-12-15) and their fallbacks

| Section | Planned value (stage) | Fallback |
|---|---|---|
| shot key | `location` (G9) | `background` = the location's `fallback` |
| locations | every new `locations/<id>.yaml` (G9) | its `fallback` (legacy background) |
| locations (reserved ids: packs reference them, never define them) | G9: `metro_platform` → `street`, `hospital` → `office`, `building_entrance` → `street`, `chai_tapri` → `street`, `park` → `mountains`, `kids_room` → `home`, `temple_courtyard` → `temple`; G15: `ashram` → `temple`, `jungle_clearing` → `forest`, `riverside_ghat` → `temple` | as listed |
| pieces, life | all of section 6.4/6.5 (G9) | the location's `fallback` |
| image layers | all (G9) | the location's `fallback` |
| props | pack props (G9), `cards` (G9 office kit) | the prop's `fallback`; `cards` → held `note` (`held: scroll` is drawn since G15: no fallback) |
| chairs | `seat` (G9: sit on a location seat piece) | `stool` |
| gestures | `hold-rail` (G9: one hand up gripping the rail/strap above) | `none` |
| poses | `padmasana`, `seated-stone`, `reading` (G15) | `padmasana` → `seated: true, chair: stool, gesture: pray`; `seated-stone` → `seated: true, chair: stool`; `reading` → `held: paper` |
| emotions | `calm`, `gentle-smile`, `smile`, `knowing-smirk`, `stern`, `meditative` (G15) | `idle`, `happy`, `happy`, `smug`, `determined`, `idle` |
| poses | `standing-scroll` (default), `reading-scroll`, `seated-stone`, `padmasana` (G15) | held `paper`; held `paper`; seated on a `stool`; seated on a `stool` + gesture `pray` |
| look parts | hair `shikha`; bottom `dhoti`; top `angavastram`; shoes `khadau`; accessories `tripundra`, `rudraksha`, `janeu` (G15) | hair `bald`; bottom `pyjama`; top `kurta`; shoes `sandals`; `tilak`; `necklace` (colour `6b3a1f`); dropped |
| characters | `chanakya` (G15) | none: the reel imports, voices and recording work, **render waits** ("waiting for engine: chanakya (G15)") until the character exists |
| camera | `whip-pan`, `snap-zoom-out`, `slow-push` (G10) | transition `whoosh-cut`, camera `pull-out`, `push-in` amount 0.08 |
| transitions | `match-cut`, `object-wipe`, `smash-cut`, `sound-lead` (G10) | `cut` |
| sound | `ambience` ids (G11) | none |
| shot | `insert` of a data card (G12 Manim) | `insert` of the speaker's hand |

The table is data in `catalog.planned`; when a stage lands, its rows disappear from the catalog and every recorded
upgrade for them becomes applicable (12.5).

---

## 11. Validation

### 11.1 Pipeline

`parse` (2.1/2.3) → `assemble` (files + inline → one pack object; paths → kinds) → `normalise` (types, case, ids,
times, colours) → `resolve` (ids against the live catalog + this pack's new things; synonyms; fuzzy) → `expand`
(twins, auto-shots, defaults) → `engine check` (each generated episode through `engine.schema.check_episode`; each
generated character through `validate_character`, with the pack's new characters, locations and props counted as
known) → `plan` (what would be written, conflicts, voices, slots, upgrades) → **report** (dry run, nothing written) →
**apply** on the user's click.

The importer never lets an engine error through: any error left by `check_episode` after the fixes is reported as E
`S99` with the engine's message (this means a mapping bug and is a test failure in the Build phase).

### 11.2 Levels

| Level | Meaning | Apply |
|---|---|---|
| **E** error | Cannot be guessed or is unsafe. | Blocks the reel it belongs to; an E in `pack.yaml`, in a shared character/location used by every reel, or any `X` code blocks the whole pack. Reels without E can be applied with **Apply n of m reels** (the rest stay in the pending pack for the fix loop). |
| **F** auto-fixed | The importer changed a value by an exact rule; the report says `from → to`. | allowed |
| **W** warning | Accepted with a fallback, a dropped value or a direction concern. | allowed |
| **I** info | Planned value used with fallback (upgrade recorded), assumption, notice. | allowed |

### 11.3 Codes

| Code | Level | When | Fix / message |
|---|---|---|---|
| P01 | E | no bundle, no pack YAML | "Print the pack again in one code block with the %% markers" |
| P01b/c/d | F | bare FILE markers / inline YAML pack / engine episode pasted | treated as patch / pack / one-reel pack |
| P02 | E | BEGIN without END: answer cut off | names the last complete file; fix request asks to continue from the dropped file |
| P03 | E | YAML syntax error | file, line, column, 3 lines of context |
| P05 | W | the same path twice / file and inline both | last / file wins |
| P06 | W | several bundles in one paste | the last complete one is used |
| P07 / P07q | F | text normalised / curly quotes used as YAML quotes replaced (always, F1) or all curly quotes replaced after a parse error | — |
| P08 | E | `reelpack` newer than supported | "update Reel Studio" |
| P09 | W | empty file | ignored |
| S01 | E | required field missing and no default (speaker+text of a spoken line, reel `lines`/`shots`, location `layers.bg`) | names the field |
| S02 | F/E | wrong type: coerced when unambiguous (`"3"` → 3, scalar → list, `"a, b"` → list); E when a boolean or number stands where text is needed | — |
| S03 | W | unknown key | dropped (kept in `received/`) |
| S04 | F/W | value not in the catalog: synonym/fuzzy → F; else field default → W | `from → to` |
| S05 | F | both `lines` and `shots` | `shots` used |
| S06 | E | twin text/caption/beep missing a language | names the line and language |
| S06w | W | plain string used for all languages of a twin | — |
| S07 | F/W | time without a unit / malformed | engine meaning (11.6) |
| S08 | F | colour format | normalised |
| S09 | F | id not in the id pattern | slugified, references rewritten |
| S10 | E | hard limit exceeded (11.7) | names the limit |
| S11 | W | soft limit (cast > 4 on screen, details not 2-4, > 5 hue families, > 15 hashtags) | — |
| S12 | W | the engine says the shot size cannot show a held item: a raised strike item with no room in a close-up, an item standing on the floor (a trolley suitcase) or hanging at the hip (a suitcase, a furled umbrella) in a medium or close-up, an item the frame cuts in a medium or close-up (the engine frames the shot in a dry run, as the direction check's safe-box test: a broom, a cricket bat, a close-up of a ruler), a raised strike item a close-up cannot show clear of a wide head, a close-up of one item per hand (only the near hand's item is drawn) | the engine's message: "use `size: medium`" / "use `size: full` or `size: wide`" / "use `size: medium` to show both" |
| S99 | E | the engine validator still fails after fixes | engine message (importer bug) |
| R01 | F/E | unknown character id: fuzzy ≥ 0.85 and unique among catalog + pack ids → F; else E | "unknown character 'pappuu': did you mean pappu? Or define it under characters/" |
| R02 | F/W | unknown location id: a close spelling of a pack or catalog location first (`hotel_recepton` → `hotel_reception`, difflib ≥ 0.85), then keywords (`hotel`, `lobby`, `reception`, `front-desk` → `hotel_reception`) → F; else the pack's default location → W | — |
| R03 | F/W | unknown prop, held item, action verb, gesture, sfx (a misspelled My sounds id, a bad `gain_db`); a cue-only My sound (W) | synonym / fuzzy over preset names, synth types and library ids → F; else dropped/`none` → W (sfx: the message lists up to 5 library ids); cue-only: kept, W "it becomes a cue, not part of the video" |
| R04 | F | a `who`/`to`/`from`/`over`/`focus` not in the shot's cast | added to the cast (≤ 4) else the reference is dropped (W) |
| R05 | I | planned value | fallback written, upgrade recorded |
| R06 | F | new id equals an existing id (12.2) | renamed `<id>_2`, references rewritten |
| R07 | I/W | reserved id used | treated as the planned character (render waits) |
| R08 | F | bad cover/next/line reference | default |
| A01 | I | image slot empty | stand-in pieces or fallback render |
| A02 | W | image rejected (format, size, animated, decode error, polyglot) | slot stays empty |
| A03 | W | image below the recommended size | upscaled |
| A04 | F | aspect out of range | centre crop |
| A05 | W/F | mg/fg without alpha: keyed from chroma (F) or rejected (W) | — |
| A06 | W | URL or base64 image in the pack | ignored |
| X01 | E | unsafe path (traversal, absolute, backslash, NUL, symlink) | whole pack refused |
| X02 | E | size/entry/ratio limit (zip bomb, 2 MB text) | whole pack refused |
| X03 | W | disallowed file type or path | ignored |
| X04 | F/E | control characters in text: stripped (F); NUL in a text → E | — |
| V01 | F | unknown library voice id | treated as a request |
| V02 | W | no voice candidate | user picks |
| V03 | F | requested voice already used in a shared reel | next best |
| V04 | W | voice given for an existing character | ignored |
| D01 | W | shot 1 has no movement (static camera, nobody walking, no gesture) | — |
| D02 | F/W | neighbouring shots with the same size and cast: auto-shot mode F (cycle), shots mode W | — |
| D03 | F | more than 4 characters on screen | first 4 kept (speaker, addressee, order) |
| D04 | I | `captions: true` while the domain brief says no captions | — |
| D05 | W | estimated length > 60 s or < 10 s, or more than 25 % off an explicit `target_seconds` (F3) | words to add / cut |

### 11.4 Nearest match (enums and ids)

For a value `v` in a field with allowed set `A`:
1. exact match;
2. normalised: lowercase, trim, collapse spaces/underscores/hyphens to the catalog's separator (`arms crossed` →
   `arms-crossed`, `Close Up` → `close-up`, `office friends` → `office_friends`);
3. the field's **synonym table** (below; `catalog.synonyms` holds the full tables);
4. fuzzy: `difflib.SequenceMatcher` ratio ≥ 0.85 against `A` and the synonym keys, and a unique best (the next best
   at least 0.05 lower);
4b. word containment: split the value on `_`, `-` and spaces; if exactly one word (or adjacent word pair) is a catalog
   value or a synonym key, use it (`uno_cards` → `cards`, `office_desk_wide` → `wide` for a size field);
5. else the field default (or fallback) with W, or E where the table in 11.3 says so.

Synonym tables (contract minimum; the build may add, never remove):

| Field | Synonyms → catalog value |
|---|---|
| emotion | joy, joyful, excited, cheerful, glad, delighted, smiling, smile, grin → `happy`; laughing, hysterical → `laugh`; mad, furious, annoyed, irritated, rage, frustrated → `angry`; afraid, fear, fearful, terrified, panicked, panic, nervous, anxious, tense → `scared`; surprised, shock, stunned, astonished, amazed, gasp, disbelief → `shocked`; upset, unhappy, hurt, disappointed, gloomy, worried → `sad`; crying, sobbing, tearful, weeping → `cry`; proud, cocky, arrogant, sly, mischievous, teasing, sarcastic → `smug`; puzzled, thinking, thoughtful, unsure, curious → `confused`; skeptical, wary, doubtful, side-eye → `suspicious`; shy, awkward, sheepish, blushing → `embarrassed`; sneaky, conspiratorial, whispering → `secretive`; focused, serious, resolute, firm, motivated → `determined`; stern → `stern` (planned) ; loving, romantic, adoring → `love`; sinister, menacing, wicked → `evil`; fainted, defeated, dead inside → `dead`; neutral, normal, relaxed, plain, deadpan, bored → `idle`; calm, serene, peaceful, wise → `calm` (planned → `idle`) |
| gesture | pointing → `point`; finger up, raise finger, index up → `point-up`; surrender → `hands-up`; waving → `wave`; clenched fist, shaking fist, raise, raised, raise to hit, about to hit, threaten → `fist` (with a `strike` item held, e.g. a chappal or a ruler, the hand holding it raises it to hit); like → `thumbs-up`; on phone, calling, holding phone → `phone`; typing → `texting`; folded hands, greeting, pranam → `namaste`; praying → `pray`; clapping → `clap`; grab → `snatch`; hand on chin → `chin`; hands on hips → `akimbo`; cowering, shrinking → `cower`; holding belly → `belly`; folded arms, arms folded → `arms-crossed`; scratching head → `scratch-head`; rubbing neck → `hand-on-neck`; welcome, arms wide → `open-arms`; holding rail, holding strap → `hold-rail` (planned) |
| size | ecu, xcu, extreme close up, extreme close-up → `ecu`; cu, close up → `close-up`; ms, mid shot, medium shot, waist → `medium`; ws, ls, long shot, establishing, establishing shot → `wide`; fs, full shot, head to toe → `full`; over the shoulder, over-shoulder → `ots`; two shot → `two-shot`; detail, cutaway → `insert`; point of view → `pov`; split screen → `split` |
| angle | eye level, straight → `eye`; low angle, worm's eye → `low`; high angle → `high`; tilted, canted, dutch angle → `dutch`; bird's eye, overhead, top down → `top` |
| camera | push, dolly in, zoom in → `push-in`; pull back, dolly out, zoom out → `pull-out`; punch in, snap zoom → `zoom-punch`; handheld → `shake`; follow, tracking → `track`; still, locked → `static`; whip pan → planned `whip-pan` |
| transition | hard cut → `cut`; whip, swish → `whoosh-cut`; fade, fade out, fade to black, dissolve, crossfade → `fade-black`; white flash → `flash`; iris out → `iris`; match cut, smash cut → planned → `cut` |
| top | t-shirt, tee, polo → `tshirt`; formal shirt, button shirt → `shirt`; shirt and tie → `shirt-tie`; jacket, coat, sherwani → `blazer`; salwar kameez, kurti → `kurta`; frock, gown → `dress`; school uniform → `uniform`; sweatshirt → `hoodie`; dhoti-kurta → `kurta` + bottom planned `dhoti` |
| bottom | pants, formal pants → `trousers`; denim → `jeans`; salwar, lungi → `pyjama`; tracksuit, joggers → `track`; lehenga → `skirt` |
| shoes | chappal, slippers, kolhapuri → `sandals`; shoes, boots, loafers → `formal`; sports shoes, trainers → `sneakers` |
| hair | plait → `braid`; afro → `curly`; crew cut → `buzz`; pagdi, pagri, turban → `turban`; bald head, shaved → `bald`; shikha, choti, tuft → planned `shikha` |
| accessories | specs, spectacles → `glasses`; chain, mangalsutra → `necklace`; scarf, chunni, stole → `dupatta`; id card, badge → `lanyard`; mustache → `moustache`; tika, tilak → `tilak`; sindoor/bindi → `bindi` |
| held item | mobile, cellphone → `phone`; letter, chit, card → `note`; book, notebook, file, document → `paper`; marksheet, result → `report-card`; lunchbox, dabba → `tiffin`; chai, glass, kulhad, mug → `cup`; keys → `key`; scroll, palm-leaf, manuscript → `scroll` (drawn since G15: a held name is read the engine's way, `engine/items.resolve_use`) |
| location (keywords in the id or name) | school, college, class → `classroom`; house, living room, ghar → `home`; cubicle, workplace → `office`; road, market, bazaar, tapri, gali → `street`; bedroom (night) → `night-room`; jungle, woods → `forest`; mandir → `temple`; haveli, ruins → `abandoned-house`; hallway, corridor → `dark-corridor`; terrace, roof → `rooftop-sunrise`; stadium, ground, race → `track`; hills, himalaya → `mountains` |

### 11.5 Defaults and fallbacks by field

| Field | Default when missing | When the value is unusable |
|---|---|---|
| genre | domain genre, else `comedy` | same (W) |
| emotion / mood | `idle` | `idle` (W) |
| gesture | engine default pose for the mood | `none` (W) |
| size | auto rule A4 | A4 (W) |
| angle | `eye` | `eye` (W) |
| camera | `static` (shot 1: push-in 0.08) | `static` (W) |
| transition | `cut` | `cut` (W) |
| held item | — | dropped (W) |
| action verb | — | dropped (W); a `{walk: who, from, to}` action is converted to the cast `walk` (F); `turn`/`look` actions are dropped (I: eyelines are automatic) |
| location fallback (by tags/keywords of the new location) | indoor+night → `night-room`; office/work → `office`; school → `classroom`; home → `home`; transport/metro/station/bus/market → `street`; nature+night → `forest`; nature/jungle/river → `mountains`; sacred/temple/ashram → `temple`; horror/abandoned/ruins → `abandoned-house`; corridor → `dark-corridor`; sports → `track`; gym → `gym`; stage → `stage`; else `plain` | — |
| colour | piece: palette `wall` role; character part: engine default | same (W) |

### 11.6 Bare numbers in time fields (engine meaning, kept for compatibility, always W `S07`)

| Keys | A bare number means |
|---|---|
| `at` (sfx), `lead_in`, `tail`, `min_seconds`, action `dur`, `since`, `hesitate`, `hold`, line `pause_before` | seconds |
| `start`, `end`, `t`, `show`, `hide`, walk `start`/`end`/`at`, action `at`, phase `start`, prop `start`/`end` | fraction of the shot (0.5 = half-way; negative = from the end) |

### 11.7 Limits

| Item | Hard limit (E `S10`) | Soft (W `S11`) |
|---|---|---|
| pasted text | 2 MB | — |
| reels per pack (definitions / after twin expansion) | 12 / 24 | — |
| lines per reel / shots per reel | 120 / 150 | > 40 lines (long for a reel) |
| text per line / direction / caption | 300 / 200 / 120 chars | — |
| characters on screen in one shot | 6 (E) | > 4 → D03 (first 4 kept) |
| new characters / locations / props per pack | 12 / 8 / 12 | — |
| pieces per location / life actors / details | 120 / 6 / — | details not 2-4; life > 2 |
| images per pack | 40 | — |
| image file / side / pixels | 20 MB / 4096 px / 16.7 MP | short side < 1080 px |
| direction notes | 32 KB | — |
| publish title / caption / hashtags | 100 / 2200 chars / 30 | > 15 hashtags |
| ids | patterns in sections 3-7 | — |

### 11.8 Safety (data only)

* Nothing from a pack is executed, imported, evaluated, templated or fetched. YAML via `yaml.safe_load` only; JSON via
  `json.loads`. Markdown notes are stored as text and shown with Streamlit markdown with HTML disabled.
* Zips through `safety.extract_zip` (existing traversal, symlink, bomb and count checks), allowed extensions only.
* Images: section 6.6 processing; extension and sniffed format must agree (else A02); trailing bytes after the image
  end are discarded by re-encoding (polyglots); SVG and anything not PNG/JPEG/WebP refused.
* Every written path is built with `safety.safe_join` from validated ids, never from file names in the pack.
* Text fields: NUL → E; other C0 control characters except `\n` and `\t` → removed (F `X04`).
* No real people's likeness: a pack character modelled on a named actor or celebrity is still drawn only from parts;
  the PROMPT forbids naming real people as look references and forbids celebrity voices. Chanakya is designed from
  tradition (G15), never from a TV portrayal.

---

## 12. Applying a pack

### 12.1 What is written where

| Path | Written when | Content |
|---|---|---|
| `episodes/<ep>.yaml` | each reel (twin: each language) | engine episode, `format: 2`, `craft_version: 2` for a new reel (an existing reel keeps its own value or its absence: EPISODE_FORMAT.md "Craft version"), raw keys only (no `_` keys), `characters` = derived list |
| `episodes/<ep>.reel.yaml` | each reel | CAST_SPEC sidecar (`version`, `domain`, `extras`, `created`) plus additive keys: `pack: {id, key, hash, imported, notes_hash}`, `twin: {group, languages}`, `line_meta: {<line id>: {lang, say, emotion}}`, `upgrades: [...]` |
| `episodes/<ep>.direction.md` | reel has `direction` (or `hook`) | the notes (32 KB max) |
| `episodes/<ep>.publish.yaml` | reel has `publish` | section 9 |
| `characters/<id>.yaml` | new character (12.2) | section 5.4 |
| `roster/roster.yaml` | new character | entry with `role`, `tags`, `origin`, `guest` (atomic write, `cast._lock`) |
| `voices/<id>.wav`, `voices/<id>.json` | new character with a chosen voice | library install, unlocked, `proposed_by` |
| `locations/<id>.yaml` | new location | section 6 after fixes |
| `assets/locations/<id>/<layer>.png` (+ `_preview.png`) | image supplied (zip or slot upload) | re-encoded PNG |
| `props/<id>.yaml`, `assets/props/<id>/prop.png` | new prop | section 7 |
| `raw/<ep>/<line id>.wav` | zip `audio/` | via `packs.store_recording` (normalised, previous take kept) |
| `assets/user/<ep>/music|sfx/` | zip `music/`, `sfx/` | as today |
| `packs/<pack_id>/received/<n>/...` | every import attempt | the files as received (text, never images), for diff and audit |
| `packs/<pack_id>/import.json` | apply | `{pack_id, hash, catalog_version, applied_at, reels: {key: [ep ids]}, created: [{path, sha256}], updated: [...], upgrades: [...], slots: [...]}` |
| `packs/<pack_id>/report.json`, `fix_request.txt` | every check | last report |

The importer never writes `engine/`, `samples/`, `presets/`, `directions/`, `EPISODE_FORMAT.md`, existing
`characters/*.yaml`, or another reel's files. `packs/` is user data (gitignored). Packs never write `sounds/` (My
sounds): a pack refers to library sounds by id; new sounds are added only in the Studio (docs/SOUNDS.md).

### 12.2 Conflicts

| Case | Rule |
|---|---|
| New character/location/prop id **not** in the catalog | create |
| Id exists and was created by **this pack** (`origin: pack:<pack_id>`), file unchanged since import (sha256 in `import.json`) | the pack's new definition replaces it (W "look changed"; sheet re-rendered) |
| Id exists, created by this pack, **edited since** | keep the user's file (W); the pack's version is ignored |
| Id exists with any other origin (permanent, other pack, user-made) and the pack's definition equals it after normalisation | treated as a reference (I) |
| Id exists with any other origin and differs | the new one is renamed `<id>_2` (`_3`, ...) and every reference in the pack is rewritten: speaker, line ids, cast `who`, `to`, `with`, `extras`, actions, `focus`, `over`, `pov.of`, `pass`, look `at:<id>` (F `R06`). Same display name as an existing character → W |
| Id in `catalog.reserved_ids` (character, location or prop) | the pack's definition is not written (W `R07`); references point to the planned item and use its catalog fallback until its stage lands (a planned character: render waits, 10.4) |
| Reel id taken by a reel not from this pack/key | `_2` suffix (I) |
| Location id equal to a legacy background name | not allowed by the id pattern (legacy names have hyphens or are catalog ids) → R06 rename |

### 12.3 Re-import and update (idempotency)

* **Same pack again** (same `pack_id`, same content hash after normalisation): nothing is written; the report says
  "Already imported, no changes" and links the reels.
* **Same `pack_id`, changed content** → an **update plan**, shown before Apply:
  * per reel (matched by `pack.key` in the sidecar): lines added, removed, changed; shots changed; how many takes are
    kept;
  * **takes are kept by content:** each new spoken line is matched to an old one with the same speaker and the same
    normalised text (case, spaces and punctuation ignored); a match keeps its take and the take file is renamed when the
    line id changed (`raw/<ep>/<old>.wav` → `<new>.wav`, likewise cleaned/converted files via the pipeline's
    fingerprint); unmatched old takes move to `raw/<ep>/.orphans/` (never deleted);
  * direction notes: replaced only when the current file's hash equals `pack.notes_hash` (the user did not edit them);
    else kept (W);
  * sidecar `domain`/`extras` are updated from the pack; the user's later edits win when they differ from the last
    import (same hash rule);
  * characters, locations, props: 12.2.
* **Import into the open reel** (Story card → Import pack file / Paste AI pack, `new_id = ep`): the pack must resolve to
  exactly one reel (else the dialog asks which reel key); the reel's existing lines are replaced only with "Replace
  lines" ticked (CAST_SPEC 8.3), using the take-keeping rule above; the sidecar gets `pack:`.
* A reel deleted by the user and the pack imported again → created fresh.

### 12.4 Fix loop (pending pack)

The import dialog keeps one **pending pack** (in memory and in `packs/<pack_id>/received/`). A pasted patch (2.1
step 7) replaces files by path; then the whole pack is checked again. Applied reels are not re-applied unless their
content changed (12.3). The dialog shows the attempt number.

### 12.5 Upgrades

Every substitution caused by a **planned** value (and every fallback of a new location/prop) is recorded:
`{reel, path: "shots[3].background", wanted: "metro_coach", used: "street", reason: "planned:G9"}` in the reel sidecar
`upgrades` and in `import.json`. On each catalog change (live catalog version differs from the one in `import.json`)
the Studio re-checks upgrades: those now ready are listed on the Story card ("3 upgrades ready: metro_coach,
hold-rail, ...") with one **Upgrade** button that rewrites the affected keys in the raw episode/character files (the
user's later edits to those keys win: a key whose current value differs from `used` is skipped). Rendered videos are
marked stale by the existing fingerprint.

### 12.6 Undo

**Undo import** (Story card menu, only for the last import of a pack): deletes every file in `import.json.created` whose
sha256 is unchanged and restores `updated` files from `packs/<pack_id>/backup/`. Takes recorded after the import are
moved to `raw/<ep>/.orphans/`, never deleted. Characters used by another reel are kept.

---

## 13. Report and fix request

### 13.1 Report (API JSON, `POST /api/packs/check` and `/apply`)

```json
{
  "pack_id": "metro_gossip", "reelpack": 3, "attempt": 2, "status": "ok | fixable | blocked",
  "catalog_version": "2026-12-15.3f9a1c",
  "reels": [{"key": "main", "ids": ["metro_gossip"], "lines": 12, "shots": 15, "seconds_est": 34,
             "status": "ok | error | unchanged | update", "takes_kept": 0}],
  "characters_new": [{"id": "rohan", "name": "Rohan", "voice": "akshat_young", "renamed_from": null}],
  "locations_new": [{"id": "metro_coach", "fallback": "street", "pieces": 41, "slots": []}],
  "props_new": [], "slots": [{"slot": "haunted_waiting/bg", "status": "empty", "prompt": "...", "size": [1152, 2048]}],
  "upgrades": 6, "assumptions": ["..."],
  "items": [{"level": "E", "code": "R01", "where": "reels/main.yaml > lines[4].speaker",
             "msg": "unknown character 'pappuu'", "from": "pappuu", "to": null, "hint": "did you mean pappu?"}],
  "fix_request": "REEL STUDIO FIX REQUEST ..."
}
```

`where` always uses the pack path and a YAML path (`lines[4].speaker`, 0-based like the list index shown with the
line's first words: `lines[4] ("Arre bhai...")`).

### 13.2 Fix request (text the user pastes back into the AI chat)

Generated when the report has E items, or on demand ("Copy fix request" also with warnings when the user ticks
"include warnings"). Format:

```
REEL STUDIO FIX REQUEST · pack metro_gossip · attempt 2 · catalog 2026-12-15.3f9a1c
Your reel pack was checked. Please fix the ERRORS below.
Reply with ONLY the changed files in one code block, like this:
%% REELPACK BEGIN v3 patch %%
%% FILE: reels/main.yaml %%
...the complete corrected file...
%% REELPACK END %%
Do not resend unchanged files. Keep pack_id metro_gossip. Use only values from the catalog.

ERRORS (must fix):
E1 reels/main.yaml > lines[4] ("Arre bhai, tu yahan?") > speaker: 'pappuu' is not a character. Use pappu, or define a new character in characters/<id>.yaml.
E2 reels/main.yaml > lines[9] > text: missing the english text (this reel is a twin: hindi + english).

AUTO-FIXED (already applied; change them only if you meant something else):
F1 reels/main.yaml > lines[2] > emotion: 'panicked' -> 'scared'.

NOT AVAILABLE YET (we used a stand-in; no action needed unless you prefer another catalog value):
I1 locations/metro_coach.yaml: drawn as 'street' until the engine draws pieces (planned G9).

If you no longer have the pack in this chat, ask me to paste it.
```

* Errors are always included; F items only when they changed meaning (synonym or fuzzy, not formatting); W/I items
  only with "include warnings".
* A cut-off answer (P02) produces: `Your answer was cut off. Continue with %% FILE: <first missing file> %% and print
  every file after it, then %% REELPACK END %%.`
* The fix request is ≤ 6 KB; with more items it lists the first 25 errors and says how many more.

---

## 14. Studio flow and API

### 14.1 The user's steps

| # | Where | Step | Clicks |
|---|---|---|---|
| 1 | Studio header → **+ New reel** → tab **From AI** → **Copy AI prompt** (or open `pack_kit/PASTE_INTO_AI.md`) | copies the live kit (optionally with the chosen domain + cast) | 2 |
| 2 | Any AI chat | paste the kit, then the script or idea under `MY REEL:`; answer at most 3 questions if the AI asks | paste |
| 3 | AI chat | press the message's **Copy** button (or copy the code block) | 1 |
| 4 | Studio, same tab | paste into the **From AI** tab and press **Check the pack** → (dry run) → result panel: `2 reels · 1 new character · 1 new location · 3 fixes · 1 warning · 0 errors` | paste |
| 5 | if errors | **Copy fix request** → paste into the same chat → copy the answer → paste again (merges as a patch) → repeat | 3 per round |
| 6 | **Create the reel** (New reel) / **Fill this reel with the pack** (Story card) | reels, characters, roster, voices (proposed), locations, slots are created; the first reel opens | 1 |
| 7 | Story card → **Images** (only when slots exist) | each slot shows the prompt (Copy) and size; drop the generated image, or skip (stand-in renders) | optional |
| 8 | Voices card | new characters already have a proposed voice: listen, **Lock** | 1 per new character |
| 9 | Record card | record the lines (existing flow; `say` guide and direction shown per line) | — |
| 10 | Autopilot | clean, convert, render, direction check (existing) | 0-1 |
| 11 | Post card | caption, hashtags, cover prefilled from the pack | — |

A zip from the AI (or the user's zip with images) goes into the **Or upload a pack .zip** uploader in the same tab (step 4).

### 14.2 UI (fits the single-page arrow flow; no instruction paragraphs)

* New reel dialog: tabs `Blank` (today's form) and `From AI` (`nr_ai_copy` button, `nr_ai_paste` text area,
  `nr_ai_zip` uploader, result panel, `nr_ai_fix` Copy fix request, `nr_ai_apply` Apply / Apply n of m, `nr_ai_warn`
  include warnings toggle).
* Result panel: one line of counts; then collapsible lists Errors (red), Fixes, Warnings, Not available yet; each item
  one line.
* Story card: `Images` chip when the reel's locations have empty slots (`n empty`), opening a dialog with one row per
  slot (preview, prompt `st.code` with copy, size, uploader); `Upgrades ready` chip (12.5); `Paste AI pack` next to
  `Import pack file` (into this reel).

### 14.3 API (new, all under the existing app, 127.0.0.1 only)

| Method | Path | Body | Returns |
|---|---|---|---|
| GET | `/api/pack-kit/catalog` | — | live `catalog.json` |
| GET | `/api/pack-kit/paste?domain=&cast=` | — | live `PASTE_INTO_AI.md` text (with context) |
| POST | `/api/packs/check` | `{text}` or multipart `file` (zip), `pending_id?` | report (13.1); stores the pending pack |
| POST | `/api/packs/apply` | `{pending_id, reels?: [keys], into?: ep}` | report with written paths |
| POST | `/api/packs/{pack_id}/undo` | — | what was removed |
| GET | `/api/reels/{ep}/slots` | — | slots of the reel's locations |
| POST | `/api/locations/{id}/slots/{layer}` | multipart image | slot status + preview (6.6) |
| POST | `/api/reels/{ep}/upgrades` | `{apply: true}` | upgrades applied |

The legacy `POST /api/episodes/import-pack` stays; it forwards a v3 zip to the v3 importer.

---

## 15. What `PROMPT.md` must tell the AI

`PROMPT.md` is self-contained (an AI that reads only `PASTE_INTO_AI.md` must succeed). ≤ 25 KB. Sections, in order:

1. **Role and output in one paragraph:** "You write a Reel Studio reel pack v3. Your answer is ONE code block tagged
   `text` that holds the bundle, nothing else, except: at most 3 short questions *before* any bundle when the user's
   message has no story at all (no script, no idea), and an optional list of image prompts after the code block."
2. **Bundle format** (2.1) with the exact marker lines, file order, the continuation rule, "no triple backticks inside".
3. **Decide first** (skill section 1): one-line core (who wants what, what goes wrong, twist); hook (shot 1) and
   ending first; beats.
4. **Cast:** use catalog characters by id; invent new characters only when the script needs someone the catalog does
   not have; new look only from `look` parts; voice by `want` (or a library id); `scope: reel` unless the user says the
   character should stay. Never base a look on a real person; never ask for a celebrity voice.
5. **Places:** use a catalog location when one fits (ready or planned/reserved); otherwise define a new location with
   pieces (6.4) and, when the user wants AI images, image layers with prompts (6.6-6.7); always a ready `fallback`.
6. **Lines or shots:** shots mode by default (you direct); lines mode when the user asks for "only the script" or the
   answer would be too long. The field tables (4.2, 4.3) in compact form, with the omission rules.
7. **Hard rules (condensed from the skill, never overridden):** 2D flat; full-body staging; 9:16; faces and key action
   inside the safe box (x 43-633, y 179-832 du); characters look at each other and keep their sides; neighbouring shots
   differ in size or angle; something changes every second; reaction after every punchline; pause before the punch;
   silence before the biggest moment; no captions unless asked; at most 4 characters on screen; no caste, religion or
   disability jokes; no gore; no brands, logos or commercial music; quotes and facts must be attributable.
8. **Precedence:** the user's notes > domain brief (catalog `domains`) > genre preset > skill.
9. **Domain specifics from the catalog** (twin rule for Chanakya: `languages: [hindi, english]`; swearing with
   `beep` words for adult comedy).
10. **Two worked examples:** S1 (lines mode, complete) and S3 (shots mode with a new location), copied from
    `examples/`.
11. **Self-check before answering** (the AI runs it silently and fixes what fails):
    1. Markers exact; one code block; `reelpack: 3`; `pack_id` slug.
    2. Every `speaker`, `who`, `to`, `with`, `extras` id is a catalog character or defined in `characters/`.
    3. New ids match `^[a-z][a-z0-9_]{1,23}$` and are not catalog or reserved ids.
    4. Every enum value is spelled exactly as in the catalog.
    5. Times are strings with `s` or `%`; colours quoted 6-digit hex; texts in double quotes; `"at:<id>"` quoted.
    6. Twin reels: every `text` (and `caption`, `beep`) has every language.
    7. Shot 1 moves and shows a face or a striking object; the last shot ends on the peak.
    8. No two neighbouring shots with the same size and cast.
    9. Every beep word appears exactly in its line's text.
    10. Every new location: `fallback`, `layers.bg`, 2-4 `detail` pieces, 1-2 `life`, palette ≤ 5 hue families.
    11. Estimated length within `target_seconds` ± 25 % (words ÷ 2.6 + 0.4 s per line).
12. **When the Studio sends a FIX REQUEST:** reply with only the changed files as a `patch` bundle (13.2).

---

## 16. Scenarios S1-S10

Each example is the essential part of the bundle; the Build phase keeps a complete, valid version in
`pack_kit/examples/` and imports each in tests.

### S1 Existing cast only, Hinglish comedy with swearing (clean + uncensored)

Bunty, Pappu and Sharma Sir in the classroom; lines mode; beeps. The Studio exports a beeped (clean) and an
uncensored video automatically when any line has `beep`.

```text
%% REELPACK BEGIN v3 %%
%% FILE: pack.yaml %%
reelpack: 3
pack_id: phone_jama_karo
title: "Phone Jama Karo"
catalog: "2026-12-15.3f9a1c"
made_with: "ChatGPT"
domain: school_comedy
genre: comedy
language: hinglish
target_seconds: 12
reels: [main]
%% FILE: reels/main.yaml %%
key: main
title: "Phone Jama Karo"
locations: [classroom]
direction: |
  Hook on Bunty's panic. Sir is slow and evil-calm; the silence before "haath mein kya hai" is the joke.
lines:
  - speaker: bunty
    text: "Bhenchod, Sir aa gaye! Phone chhupa!"
    style: loud
    emotion: scared
    to: pappu
    with: [pappu]
    beep: ["Bhenchod"]
  - speaker: pappu
    text: "Chill kar, lavde. Mere paas plan hai."
    emotion: smug
    held: phone
    action: {give: {to: bunty, item: phone}, at: "0.6s"}
    beep: ["lavde"]
  - speaker: sir
    text: "Bunty... haath mein kya hai?"
    emotion: suspicious
    to: bunty
    with: [bunty, pappu]
    pause_before: "0.7s"
    punch: true
    reaction: {bunty: scared, pappu: shocked}
publish:
  title: "Sir ne pakad liya 😭"
  caption: "Har class mein ek Pappu hota hai jo phone pakda ke bhaag jaata hai."
  hashtags: ["#desicomedy", "#collegelife", "#hinglish"]
  cover: {line: 3, at: "60%"}
%% REELPACK END %%
```

Result: one reel `phone_jama_karo` (format 2): `01_bunty` close-up with push-in (hook, A3), `s02` establishing wide
(2+ in the scene, A3b), `03_pappu` OTS over Bunty (A4 rule 4) with the phone `give`, `04_sir` wide (Sir walks in
to the two already there, R22) with `lead_in` 0.7, `s05` group reaction wide, Bunty scared and Pappu shocked (A7).
Report: 0 E, 0 W.

### S2 Two existing characters, different domain

Sharma Sir as a mentor and Bunty before his exam, on the running track at dawn; no domain ("Other"), genre `drama`.

```yaml
%% FILE: pack.yaml %%
reelpack: 3
pack_id: sir_ki_seekh
title: "Sir Ki Seekh"
genre: drama
language: hinglish
reels: [main]
%% FILE: reels/main.yaml %%
key: main
title: "Sir Ki Seekh"
locations: [track]
lines:
  - {speaker: bunty, text: "Sir, kal exam hai aur mujhe kuch yaad nahi.", emotion: sad, to: sir, with: [sir]}
  - {speaker: sir, text: "Daudna seekha tha, ek din mein?", emotion: idle, gesture: point-up}
  - {speaker: sir, text: "Roz ek chakkar. Bas itna.", emotion: determined, punch: true, reaction: {bunty: determined}}
```

Nothing new is created; the cast is derived (sir, bunty). The domain stays empty; precedence = preset > skill.

### S3 Existing characters in a NEW environment (Delhi metro coach)

Bunty walks through a metro coach, holds the handrail, spots Pappu, sits beside him. One new location built only from
pieces; shots mode.

```yaml
%% FILE: locations/metro_coach.yaml %%
location: 1
id: metro_coach
name: "Delhi metro coach (inside)"
tags: [indoor, transport, metro, day]
fallback: street
light: {time: indoor-day, dir: top, rim: auto}
palette: {wall: "dfe6ea", floor: "8e979c", trim: "e8483a", metal: "b9c2c7", accent: "f2c14e", dark: "2b3340"}
set: {extent: [-360, 1080], stand_y: 900, horizon_y: 560}
layers:
  bg:
    pieces:
      - {piece: wall, y: 900, h: 760, color: wall, params: {pattern: panels}}
      - {piece: ceiling, y: 190, h: 190, color: light, params: {lights: tube}}
      - {piece: window, name: windows, x: -200, y: 600, w: 220, h: 230, color: dark, color2: metal,
         repeat: {n: 4, dx: 340}, params: {panes: 1, view: tunnel}}
      - {piece: map, name: route_map, x: 620, y: 430, w: 160, h: 90, color: light, params: {kind: route}, detail: true}
      - {piece: display, name: next_station, x: 360, y: 230, w: 300, h: 40, color: dark,
         params: {text: "Next: Rajiv Chowk", scroll: true}, detail: true}
      - {piece: door, name: doors, x: 360, y: 900, w: 210, h: 560, color: metal, params: {style: sliding, open: 0}, detail: true}
  mg:
    pieces:
      - {piece: floor, y: 1280, h: 380, color: floor, params: {surface: metal, lines: true}}
      - {piece: seat_row, name: seats, x: 120, y: 900, w: 420, h: 150, color: trim, params: {count: 4, style: metro}, seat: true}
      - {piece: pole, x: 160, y: 900, w: 16, h: 720, color: metal, repeat: {n: 3, dx: 280}}
      - {piece: handrail, x: 360, y: 260, w: 1400, h: 20, color: metal, params: {straps: 8}}
      - {piece: crowd, x: 900, y: 900, w: 300, h: 420, color: dark, params: {count: 3, pose: seated}}
  fg:
    blur: 6
    pieces:
      - {piece: pole, x: 690, y: 1280, w: 34, h: 1280, color: metal}
life:
  - {type: window_scroll, target: windows, speed: 1.4, dir: left}
  - {type: shake, amount: 0.3}
ambience: metro
%% FILE: reels/main.yaml %%
key: main
title: "Metro Mein Mulaqat"
locations: [metro_coach]
shots:
  - id: s01
    location: metro_coach
    size: full
    camera: {move: track, who: bunty}
    cast:
      - {who: bunty, emotion: idle, walk: {dir: right, pace: 0.9}}
    min_seconds: "1.8s"
  - id: 01_bunty
    speaker: bunty
    dialogue: "Abey... yeh toh Pappu hai!"
    size: medium
    cast:
      - {who: bunty, emotion: shocked, gesture: hold-rail, look: "at:pappu"}
      - {who: pappu, emotion: idle, seated: true, chair: seat}
  - id: 02_pappu
    speaker: pappu
    dialogue: "Bunty bhai! Aa ja, seat khaali hai."
    size: two-shot
    cast:
      - {who: pappu, emotion: happy, seated: true, chair: seat, gesture: wave}
      - {who: bunty, emotion: happy}
    action:
      - {sit: bunty, at: "1.0s", dur: "0.85s", chair: seat}
```

Today (before G9): `location` → `background: street` (the fallback), `hold-rail` → `none`, `chair: seat` → `stool`;
six upgrades recorded (I `R05`). After G9 the Story card shows "Review pack changes" and one click switches to the real coach.

### S4 New characters invented for the reel (office friends playing Uno)

Four friends (Bunty, Pappu + two new) at the office; the boss is new too; a generic colour-card prop; background
colleagues as a crowd. New characters get looks from parts, voices by request, roster tags.

```yaml
%% FILE: characters/rohan.yaml %%
id: rohan
name: Rohan
role: Rule-lawyer
gender: male
age: young
personality: "Quotes the rulebook on his phone, pushes his glasses up before every objection."
tags: [office_friends]
scope: reel
look:
  height: 0.98
  build: slim
  skin: wheatish
  face: {shape: long}
  hair: {style: side-part, color: "1b1214"}
  top: {style: shirt, color: "4a6fa5"}
  bottom: {style: trousers, color: "3a3a48"}
  shoes: {style: formal, color: "2a2027"}
  accessories: [glasses]
voice: {want: {gender: male, age: young, style: casual, language: hinglish, tags: [young_male]}}
%% FILE: characters/meera.yaml %%
id: meera
name: Meera
role: The quiet one who always wins
gender: female
age: young
personality: "Says nothing, smiles once, drops the winning card."
tags: [office_friends]
look: {hair: {style: bun, color: "2a1612"}, top: {style: kurta, color: "2f9e8f", border: "e8b830"}, accessories: [earrings]}
voice: {want: {gender: female, age: young}}
%% FILE: characters/vikram_boss.yaml %%
id: vikram_boss
name: Vikram Sir
role: Boss
gender: male
age: adult
personality: "Walks in at the worst moment; one eyebrow, zero words."
tags: [office_friends]
look: {build: broad, top: {style: blazer, color: "2c3e66"}, face: {moustache: thin}}
voice: {want: {gender: male, age: adult, style: professional}}
%% FILE: props/color_cards.yaml %%
id: color_cards
name: "Colour cards (generic)"
fallback: note
held_like: note
size: [40, 28]
pieces:
  - {piece: sign, x: 0, y: 0, w: 40, h: 28, color: "e8483a", params: {shape: rect, text: "+4"}}
%% FILE: reels/main.yaml %%
key: main
title: "Uno Night"
domain: office_friends
locations: [office]
extras: [vikram_boss]
shots:
  - id: 01_pappu
    speaker: pappu
    dialogue: "Plus four. Sorry bhai."
    size: close-up
    camera: {move: zoom-punch}
    cast: [{who: pappu, emotion: evil, held: color_cards}]
  - id: s02
    size: medium
    cast:
      - {who: bunty, emotion: shocked}
      - {who: rohan, emotion: suspicious, gesture: phone}
      - {who: meera, emotion: idle}
      - {who: pappu, emotion: smug}
    min_seconds: "1.2s"
  # ... boss enters in a wide at the end: {who: vikram_boss, walk: {from: off-right, to: right}}
```

Report: 3 new characters with proposed voices (with today's library and cast: rohan → `akshat_young`, because
`abhay_young*` and `shaunak_young` are Bunty's and Pappu's personas in this reel and `akshat_young` wins the tie with
`svara_pappu_original` on My voices order; meera → `nivedita_young`; vikram_boss → `siddhant_professional_deeper`, a
starred adult professional voice; Sharma Sir's persona is siddhant too, which is allowed because Sir is not in this
reel, but the report shows CAST_SPEC's cross-reel warning), roster entries
`office_friends` as guests; prop `color_cards` I (planned G9 → held `note`); 4 on screen in `s02` (ok); background
colleagues: the `office` location's life (G9) or a `crowd` piece in a pack location.

### S5 Chanakya motivational twins (Hindi + English), shloka on a scroll

One definition with `languages: [hindi, english]` -> reels `<id>_hi` and `<id>_en`. Chanakya and the places are
**reserved** (G15): referenced, never defined. Captions on. The scroll text is per-reel and per-language (A2): the
Hindi twin shows the Devanagari shloka, the English twin the transliteration and the meaning. Complete file:
`pack_kit/examples/s5_chanakya_twins_scroll.txt`.

```text
%% REELPACK BEGIN v3 %%
%% FILE: pack.yaml %%
reelpack: 3
pack_id: chanakya_niti_secret
title: "Apni Yojana Mat Batao"
made_with: "Example"
languages: [hindi, english]
domain: chanakya_motivation
genre: motivational
target_seconds: 12
reels: [main]
%% FILE: reels/main.yaml %%
key: main
title: "Apni Yojana Mat Batao"
languages: [hindi, english]
captions: true
locations: [jungle_clearing, ashram]
direction: |
  Source: Chanakya Niti 2.7 ("manasa chintitam karyam..."). Calm, slow, one idea. Struggle (Arjun, cold, small) ->
  teaching (Chanakya, warm, held close-up) -> rise (low angle).
shots:
  - id: s01
    location: jungle_clearing
    size: wide
    camera: {move: slow-zoom}
    cast: [{who: chanakya, pose: seated-stone, emotion: meditative}]
    min_seconds: "1.6s"
  - id: 01_chanakya
    speaker: chanakya
    location: ashram
    size: medium
    dialogue:
      hindi: "मनसा चिन्तितं कार्यं वचसा न प्रकाशयेत्।"
      english: "What you plan in your mind, never speak aloud."
    cast:
      - who: chanakya
        emotion: calm
        pose: standing-scroll
        held:
          item: scroll
          text:
            hindi: ["मनसा चिन्तितं कार्यं", "वचसा न प्रकाशयेत्"]
            english: ["manasa chintitam karyam", "What you plan in your mind, never speak aloud."]
          open: {at: "0.3s", dur: "1.2s"}
  - id: 02_chanakya
    speaker: chanakya
    size: close-up
    dialogue:
      hindi: "जो सोचा है, उसे कहो मत। करके दिखाओ।"
      english: "What you have planned, do not say. Do it."
    cast: [{who: chanakya, emotion: gentle-smile, gesture: point-up}]
  - id: 03_arjun
    speaker: arjun
    location: rooftop-sunrise
    size: full
    angle: low
    dialogue:
      hindi: "ठीक है। अब बस करूँगा।"
      english: "Okay. Now I just do it."
    cast: [{who: arjun, emotion: determined, gesture: fist}]
  - id: s05
    location: jungle_clearing
    size: full
    angle: low
    cast: [{who: chanakya, pose: padmasana, emotion: meditative}]
    min_seconds: "2.0s"
publish:
  hindi: {title: "चाणक्य नीति: अपनी योजना मत बताओ", hashtags: ["#chanakyaniti", "#motivation", "#hindimotivation"]}
  english: {title: "Chanakya: never reveal your plans", hashtags: ["#chanakya", "#motivation", "#stoic"]}
%% REELPACK END %%
```

Today: reels import, lines are ready to record (the `say` guide is shown for the Sanskrit line), Chanakya's voice is
picked in the Voices card (brief: `anirban_sage_calm`; one voice for both twins), render **waits for G15** (R07);
`scroll`, `standing-scroll`, `seated-stone`, `padmasana`, `calm`, `gentle-smile`, `meditative`, `ashram`, `jungle_clearing` are
upgrades that apply when G15 lands.

### S6 Horror with an AI-image location + a new ghost

```yaml
%% FILE: locations/railway_waiting_room.yaml %%
location: 1
id: railway_waiting_room
name: "Abandoned railway waiting room, night"
tags: [indoor, night, horror, abandoned, transport]
fallback: abandoned-house
light: {time: indoor-night, dir: top, rim: "7fa8d8"}
palette: {wall: "1c2433", floor: "141a24", metal: "3a4a5e", accent: "b3202a", light: "c9d6e8"}
set: {stand_y: 900, horizon_y: 560}
layers:
  bg:
    image:
      file: bg.png
      size: [1152, 2048]
      alpha: false
      prompt: "Flat 2D vector illustration, background plate for a vertical 9:16 animated cartoon reel. An abandoned Indian railway waiting room at night: peeling walls, a row of empty iron benches, a dead clock, a barred window with moonlight. Cold moonlight from above. Eye-level camera, horizon at about 44% from the top, floor visible in the bottom 35%, open empty floor in the middle for characters. Limited palette of #1c2433, #141a24, #3a4a5e, #c9d6e8, #b3202a: flat colour shapes, simple darker flat shadow shapes, no gradients, no texture, no photo, no 3D render, soft low contrast for distance. No people, no animals, no characters, no text, no letters, no logos, no watermark, no border. Portrait 1152x2048."
    pieces:
      - {piece: wall, y: 900, h: 760, color: wall, params: {pattern: cracked}}
      - {piece: lamp, name: tube_light, x: 360, y: 200, w: 160, h: 20, color: light, params: {kind: tube, on: true}}
      - {piece: clock, name: dead_clock, x: 560, y: 330, w: 80, h: 80, color: metal, detail: true}
      - {piece: window, name: barred_window, x: 150, y: 560, w: 180, h: 240, color: light, params: {bars: true, view: night}, detail: true}
      - {piece: bench, x: 400, y: 900, w: 380, h: 120, color: metal, repeat: {n: 2, dx: 420}}
  fg:
    image:
      file: fg.png
      size: [1152, 2048]
      alpha: true
      chroma: "00ff00"
      prompt: "Flat 2D vector illustration in the same style: only a rusty iron pillar on the far left edge and a broken bench end at the bottom right, very close to the camera, covering at most the bottom quarter and the left side; everything else pure flat #00FF00 green. Palette #1c2433, #3a4a5e. No people, no text, no logos. Portrait 1152x2048."
    pieces:
      - {piece: pillar, x: 20, y: 1280, w: 70, h: 1280, color: metal}
life:
  - {type: flicker, target: tube_light}
  - {type: dust, count: 12}
%% FILE: characters/station_wali.yaml %%
id: station_wali
name: Station Wali
role: Ghost
kind: creature
species: ghost
gender: female
age: adult
personality: "Floats under the flickering tube, tilts her head too far, never blinks."
tags: [horror]
look: {height: 0.95, colors: {skin: "dfe8f5", shade: "9fb0c8", brow: "55607a"}}
voice: {want: {gender: female, age: adult, tags: [mature_female]}}
```

Zip with `images/railway_waiting_room/bg.png` and `fg.png` → slots filled at import (re-encoded, metadata dropped,
fg keyed from green if it has no transparency). The `tube_light` piece stays visible over the image only if it had
`over_image: true`; here the image already shows the room, so the flicker life acts on the image layer's palette
`light` role (G9 rule: a life target that is hidden by an image is applied as a light flicker of the layer). The
ghost gets a proposed voice from `mature_female` (e.g. `jahnavi_professional`), unlocked.

### S7 A pack that uses things the engine does not have

Excerpt with four unknowns and what the importer does:

```yaml
shots:
  - id: 01_bunty
    speaker: bunty
    dialogue: "Dekh, main backflip maarta hoon!"
    location: mars_base                # not in the catalog, not defined in the pack
    cast: [{who: bunty, emotion: excited}]
    action: [{backflip: bunty}]
    props: [{name: uno_cards}]
%% FILE: characters/dulha.yaml %%
...
look: {top: {style: sherwani, color: "f2e6c8"}}
```

| Item | Level | Result |
|---|---|---|
| `location: mars_base` | W `R02` | the reel's default location (`locations[0]`, else the preset default `classroom`) |
| `emotion: excited` | F `S04` | `happy` (synonym) |
| `action: backflip` | W `R03` | dropped (no catalog verb); listed under NOT AVAILABLE |
| `props: uno_cards` | F `R03` + I `R05` | word containment (11.4 step 4b) → `cards`, which is planned (G9); as a scene prop (`props:`, nobody holds it) its fallback is to leave it out, so it is dropped from the episode until G9 and recorded as an upgrade |
| `top: sherwani` | F `S04` | `blazer` (synonym) |

The pack imports and renders; the fix request lists the W items under "NOT AVAILABLE YET / dropped" with the catalog
alternatives (e.g. "for a stunt use gesture `hands-up` + camera `zoom-punch`; for a new place define
locations/mars_base.yaml with pieces").

### S8 The AI cannot make images (text-only)

Same as S6 but the bundle comes from a text-only chat. The `image.prompt` texts are in the pack; slots
`railway_waiting_room/bg` and `/fg` are **empty** (I `A01`). The Story card shows `Images · 2 empty`; each slot row has
the prompt (Copy), the size and an uploader. Until an image arrives the layer draws its stand-in pieces (after G9) or
the location falls back to `abandoned-house` (before G9). Uploading later re-renders automatically (fingerprint).

### S9 Several reels in one pack: a 3-part series, each a twin

```yaml
%% FILE: pack.yaml %%
reelpack: 3
pack_id: chanakya_niti_series1
title: "Chanakya Niti"
series: {name: "Chanakya Niti", parts: 3}
domain: chanakya_motivation
genre: motivational
reels: [p1, p2, p3]
%% FILE: reels/p1.yaml %%
key: p1
part: 1
title: "Apni Yojana Mat Batao"
languages: [hindi, english]
ending: cliffhanger
shots: [...]
%% FILE: reels/p2.yaml %%
key: p2
part: 2
...
```

Result: six reels `chanakya_niti_p1_hi`, `chanakya_niti_p1_en`, `_p2_hi`, `_p2_en`, `_p3_hi`, `_p3_en`; `next` links
p1 → p2 → p3 per language; each pair is a twin group. A comedy series without twins is the same with `language`
instead of `languages`.

### S10 The whole chat answer pasted as text

The user copies the entire AI message:

````
Sure! Here's your reel pack. I made Rohan a rule-lawyer...

```yaml
%% REELPACK BEGIN v3 %%
**%% FILE: pack.yaml %%**
reelpack: 3
...
%% REELPACK END %%
```

Image prompts (if you want images):
1. Background: Flat 2D vector ...
````

Parser: finds the BEGIN/END span, drops the ```` ```yaml ```` fence lines, strips the `**` around the FILE marker,
ignores the prose before and after, normalises CRLF and NBSP. One paste, one import. If the chat cut the answer, the
report shows E `P02` and the fix request asks the AI to continue from the missing file; pasting the continuation
merges it.

---

## 17. Requirements for the engine stages (from this contract)

| Stage | Must provide | Catalog hook |
|---|---|---|
| G9 | `background_people` kinds `generic`, `office`, `students`, `commuters`, `devotees` and poses `standing`, `seated`, `walking` (F7); shot key `location` (alias `background`); `locations/<id>.yaml` loader exactly as section 6 (extent, stand_y, horizon_y, layers with depth/haze/blur, pieces with the bottom-centre anchor in design units, `repeat`, `flip`, `params`, `detail`, `seat`, `over_image`, life, palette roles, light, `fallback`); image layers read from `assets/locations/<id>/<layer>.png` (already safe PNGs) with cover-fit, palette snap, haze, blur, parallax; the stand-in rule of 6.3; unknown piece/life/param → skipped + direction_check warning; the existing sets rewritten as YAML **with the same ids**; detail names usable by `focus`; `chair: seat`; gesture `hold-rail`; `props/<id>.yaml` loader with `held_like`; reserved G9 location ids built | `engine/pieces.py` exposes `PIECES` and `LIFE` metadata (`{id: {family, params: {name: {type, values|range, default}}, seat, full_width, status}}`) for `export_catalog.py` |
| G10 | camera `whip-pan`, `snap-zoom-out`, `slow-push`; transitions `match-cut`, `object-wipe`, `smash-cut`, `sound-lead` | names added to the engine lists → leave `planned` |
| G11 | location `ambience` ids | `audio.AMBIENCE` list |
| G13 | `tools/export_catalog.py` keeps the `catalog.json` shape of 10.1 (extend, do not rename); EPISODE_FORMAT agrees with this spec (format 2, `location`, the time-string rule); direction_check reads `must_show` | test: catalog up to date |
| G15 | character `chanakya`; cast `held: {item: scroll, text: [...], open: {at, dur}}`; emotions `calm`, `gentle-smile`, `smile`, `knowing-smirk`, `stern`, `meditative`; poses `standing-scroll`, `reading-scroll`, `seated-stone`, `padmasana`; parts `shikha`, `dhoti`, `angavastram`, `khadau`, `tripundra`, `rudraksha`, `janeu`; locations `ashram`, `jungle_clearing`, `riverside_ghat` | moves the reserved ids and planned values to ready |

When a stage changes a field name or a value, it logs the delta in `docs/ENGINE_V2_LOG.md`, and the importer maps the
old spelling as a synonym so earlier packs still import.

---

## 18. Open points (resolved)

Resolved by the review and the build: guests stay listed in `roster/guests.yaml` and are never deleted
automatically; existing characters' roster tags are never changed by a pack; one image per layer; characters are
built from parts only (a reference image and design notes are stored for people and later engine stages). The
original notes follow for history.

1. Guests (`scope: reel`): should a guest character with no remaining reel be offered for deletion? (Proposed: shown
   under "Unused guests" in the Characters dialog; never auto-deleted.)
2. Sheet render after import costs a few seconds per character on a busy machine; it runs as a low-priority job.
3. Existing characters' roster tags are never changed by a pack; the report suggests "add tag `metro` to Bunty?" as I.
4. One image per layer only; several images per layer (e.g. a separate window view) are not in v3.
5. Characters drawn from an uploaded reference image are out of scope (parts only). A pack's `ref_note` and any image
   the user gives are design notes for a human or a later engine stage.
6. `lines` mode cannot express split screens, POV masks, phases or walks beyond `action`; those need `shots` mode.


## Stage 0a: items (held, worn, thrown, placed)

One registry, `engine/library/items/<id>.yaml`, holds every object (the 7 legacy held items, the scroll, the 14
physics bodies and the new items); `tools/export_catalog.py` lists it in `catalog.json` `engine.items` (held, two_hand,
worn with their attach point, placed, params, aliases, summary) and in CATALOG.md. Importer rules:

| Field | Accepted | Importer |
|---|---|---|
| line / cast `held` | a name, `{right, left}`, `{item, hand}`, `{item, state}` (a hand value may be `{item, state}`); catalog `items.two_hand` are carried in both hands | read by `engine/items.resolve_use` (the engine's schema and render read it the same way): an exact id or alias of ANY registry item means that item, so a name of a placed or worn item is never bent to a held one (`bell` is the reception bell, not the `belan`; `mic-stnd` is the mic stand, not the `mic`): dropped, W `R03`, with "'reception-bell' is a placed item, not a held one: put it in the shot's props (`props: [{name: reception-bell}]`, on a piece: add `surface: counter`)". A misspelling → the closer of the nearest held item and the nearest registry item (`chapal` → `slipper`, `tifin` → `tiffin`), F `S04`; unknown → W `R03` dropped |
| line / cast `wear` | names or `{item, <param>}` of `items.worn` | same reading (`polis-cap` → `police-cap`, never `cap`); one entry per attach point is expected (two hats are both drawn, the engine warns) |
| shot / line `props` | catalog props, pack props (`props/<id>.yaml`, still first), then registry items | registry items keep `x`, `y`, `scale`, `flip`, `surface`, `at`, `color` |
| location piece `item` | `params: {item: <registry id>, scale}` | `item` matched like `held` |

Pack props (`props/<id>.yaml`) are read by the registry as items of family `prop` (`held_like` gives their grip);
their drawing is unchanged.

Item drawing (Stage Props): every new and upgraded item is data (shapes, `when: {state: [...]}`), the tiffin
included (its closed look is a three-tin carrier with clamp rods and a grip, no code drawer). Keys an item file
may carry besides `hold`, `box`, `states`, `carry: side` and `strike`: `lift: [<state>...]` (a side-carried item
held at the chest in those states, the hand beside the head: the open umbrella), `place: {r}` (its size when
placed: the reception bell reads at phone size), `state_hold: {<state>: [x, y]}` and `state_box: {<state>: [x0, y0,
x1, y1]}` (a state gripped at another point or with another size: the open book is held at its lower edge, so the
fist is on the spine, not on the pages; its box is the object the framing keeps in the safe box). Every `box` /
`state_box` bounds the drawing it names (tests/test_engine_props_fit.py measures the ink): a plain hold reports the
drawn item (telemetry `objs[].box`) and its grip end as the key action (`key_box`). `two_hand: {read: true}`: a page
held up to read (the newspaper), its top under the lower lip, the fists at its side edges, the elbows down; its
whole page is key action. Hand-frame variables in shapes: `hu`, `hx`, `hb`, `hf` and `ha`
(the shaft's lean, radians; `rotate: {ha: .55}` tilts a canopy with it). The stethoscope's tubes are a light
stroke over an ink outline, so they read on a dark suit and on a white coat.

## Stage 0b: action clips

One registry, `engine/library/clips/<id>.yaml`, holds every action clip: one-off moves (drink, sneeze, throw a
chappal), loops (typing, dancing, bicep curls), played gestures (raise-hand, hold-ears) and two-person verbs (slap,
ruler-hit, push; handshake and hug are the contact actions). `tools/export_catalog.py` lists them in `catalog.json`
`engine.clips` (rows: id, kind, summary, aliases, item, roles; the `do` and verb keys; the syntax) and in CATALOG.md
and PASTE_SHORT.md. A reel writes them the engine's way (EPISODE_FORMAT.md, Action clips):

| Field | Accepted | Importer |
|---|---|---|
| line / cast `do` (also `clip`, `clips`) | a clip name, `{clip, at, dur, times, speed, sfx}`, `{<clip>: <at>}`, `{<clip>: {at, dur}}` or a list of these | the name by id, alias or nearest match (`drnik` -> `drink`, `chai-peena` -> `drink`, F `S04`; the engine's own `library.nearest`); any gesture name is also accepted (played once); a two-person clip named here is W `R03`, dropped, with "put it in the shot's action list"; unknown: W `R03`, dropped, with the list of clips; `at` / `dur` are v3 times (bare numbers are seconds, W `S07`) |
| line / shot `action` `{clip: <verb>, who: [a, b]}` | `who: [a, b]` in role order, `roles: {<role>: <who>}`, or `with: <b>` (the speaker is `a`); `at`, `dur`, `speed`, `sfx` | the verb by id, alias or nearest match (`slpa` -> `slap`, `ruler` -> `ruler-hit`, F `S04`); names read as character ids; two different characters are required (W `R03`, dropped) |
| line / shot `action` `{<clip>: ...}` | a clip name as the action key: `{slap: [a, b], at}`, `{drink: pappu}` | the same reading; a one-person clip becomes that character's cast `do:` (F `S04`; in lines mode the character must be on screen in the line, else W `R03`) |

Clips are generic for every human character (the hand targets are measured on each body); a non-human character
ignores them (the engine warns). Sound cues of a clip are synthesised on exact frames; `sfx: false` silences them.
A two-person verb stands its characters at reach (the hitting hand just reaches the partner's cheek or palm) and
draws the hitter in front of the partner for the whole shot; its hit pose, sound and fx share one frame. Played
gestures blend in on the acting curve and back to the pose they came from. A clip file's keys (`via`, `overshoot`,
`item_lift`, `wear.from`, fx `toward` / `back`, elbow rules) are described in EPISODE_FORMAT.md (Action clips); a
file with a key in the wrong place (`tracks` in a one-person clip, `arms` at the top of a verb, a clip that moves
nothing) loads with a warning. Pack clip names are read as above, so a new clip is accepted by name, alias or a
near typo as soon as it is in the registry (`put-on-hedphones` -> `put-on-headphones`, `barbel-press` ->
`barbell-press`).

## Stage 0d: screens and portraits

One registry, `engine/library/screens/<id>.yaml`, holds every screen (`incoming-call`, `on-call`, `call-ended`,
`missed-calls`, `notification`, `lock-screen`, `chat`, `payment-done`, `portrait`); `tools/export_catalog.py` lists
it in `catalog.json` `engine.screens` (ids, params, aliases, where each goes, the contacts form, the automatic phone
sounds) and in CATALOG.md. A screen file may also carry `example:` (the values the Studio's Props & screens library
draws its picture with, e.g. `{caller: mummy}`; the importer and the catalog do not read it). A reel writes them the
engine's way (EPISODE_FORMAT.md, Screens and portraits):

| Field | Accepted | Importer |
|---|---|---|
| reel `contacts` | `{<character or name>: <name> \| {hinglish, hindi, english}, _by: {<owner>: {<who>: <name>}}}` | keys read as character ids (an id, or exactly a character's name: `Mummy` -> `mummy`); names kept as written (at most 40 characters); copied to the episode |
| line / shot `pov` | `{mask: phone, of, style, screen: {screen: <id>, ...}}` | the screen name by id, alias or nearest match (`incomming-call` -> `incoming-call`, F `S04`); param names by nearest match (`answr` -> `answer`, F `S04`; unknown: dropped, W `S03`); an unknown screen is dropped (W `R03`) and the phone stays; `mask: phone` is added when missing |
| line / cast `held` | `{item: phone, screen: {...}}` | the screen read as above; it shows readable text only in `size: insert` + `focus: {who, part: item}` (the engine warns for a wider size) |
| line / shot `photo` | `[<who>, ...]` (1-4), `<who>` or `{of: [...], mood}` | written as `bg: {photo: ...}`; names read as character ids |
| line / shot `tv` | `[<who>]`, `<who>` or a screen `{screen: portrait, of: [...]}` | written as `bg: {tv: ...}`; a list or a name becomes a `portrait` screen |

People named on a screen (`caller`, `with`, `to`, `title`, `from`, `of`, `photo`) become character ids when they are
characters (an id, or exactly a character's name); anything else stays text ("Boss", "Papa", "Unknown") and never
adds a guest. Typos are read by nearest match, with an import report item: a picture slot (`photo`, a portrait's
`of`, a call's `photo`) always means characters, so `principl` -> `principal` (F `R01`), and a name no character is
near is kept with W `R01` (no face drawn); a name slot (`caller`, `with`, `from`, `title`, a `contacts` key) snaps
when it is written like an id (lower case, one word: `mumy` -> `mummy`) or like a name (`Riyaa` -> `riya`) 1-2
edits from a character (1 edit for 4 letters or fewer), F `R01`; text written as a name that is only near an id is
shown as written with W `R01` (write the id to draw that face). Contact words (`Papa`, `Maa`, `Boss`, `me`, `them`,
...) and the reel's own `contacts` keys are never read as typos. Characters whose faces a screen shows are added to the episode's `characters` so their rigs load
(they are not on stage, so they do not count towards the 4 on screen).

## Stage 0c: face marks, back view and the roster check

Two cast keys (EPISODE_FORMAT.md, Face marks and back view) and the catalog that lists every Stage 0 name.
`tools/export_catalog.py` writes `catalog.json` `engine.marks` (ids, a short description of each, aliases and the
syntax of `marks` and `back`) and `engine.examples` (one line of YAML per family: held, held with a state, wear,
place, do, verb, screen, marks, back); CATALOG.md and PASTE_INTO_AI.md list them, PASTE_SHORT.md names every held,
worn and placed-only item, every clip, screen and mark.

| Field | Accepted | Importer |
|---|---|---|
| line / cast `marks` (also `mark`, `face_marks`) | a mark name, `none` (also `off`), `-<mark>`, `{mark, start, end}` or a list of these | each name read the engine's way (`engine/marks.resolve`: id, alias or nearest match at the engine's cutoff, so the importer keeps every mark the renderer would draw: `aansu` -> `tears`, `teers` -> `tears`, `sweet` -> `sweat`, `vien` -> `vein`, `dizzy` -> `stars`, `neend` -> `zzz`, F `S04`; a name the engine does not read falls back to the vocabulary match); a repeated mark is kept once; unknown: W `R03`, dropped, with the list of marks; `start` / `end` kept as written (engine time specs) |
| line / cast `back` (also `back_view`, `from_behind`, `back_to_camera`) | `true` / `yes` | written as `back: true`; false or missing: the front view |

Every name a pack may use comes from the engine registries, so a new item, clip, screen or mark is accepted by name,
alias or a near typo as soon as it is in its registry, and the catalog lists it on the next export. Before a new
registry entry ships, `tools/roster_check.py` renders it on every body type (normal, saree, kid, old, heavy and the
Chanakya detail tier) as contact sheets and flags it automatically: an item off the hand or the body, not drawn,
over the face or cut by the frame; a clip whose elbow or knee jumps, whose limbs stretch, whose face or hands leave
the frame, whose held item leaves the hand, or whose two faces cover each other; a mark away from the head; a back
view that moved or left the floor (engine/roster_gate.py; docs/PROPS_AND_ACTIONS.md is the owner-facing list).
A two-person clip (slap, push, ruler-hit, hug, handshake) is rendered in four sets (home, office, street, gym) with
the doer on the left and mirrored on the right, as a two-shot and as a `medium` on the doer (the importer's default
size), and also fails on a partner that is not drawn, a collapsed camera (zoom under 0.5, or under 0.6
of the same shot without the clip), a figure drawn under 20 % of the frame height, a hit star away from the contact,
a slap hand off the cheek, or a struck item (a ruler) that misses the palm or runs on past it.

Two-person clips in a pack's two-shot (the importer picks one for any line whose speaker does a clip verb, R23; a
written `size: medium` is drawn as the pair's two-shot too, so the partner is always seen):
the pair stands on one ground line (an explicit `position:` no longer puts a short partner's feet further back), and
a set drawn no wider than the frame (an unknown location's fallback) never makes the camera pull back past 90 % of
the subject framing: the picture slides toward the set as far as the faces' safe box allows and the edge shows
instead of two tiny figures on an empty floor. A slap's hand lands on the cheek with the star on the contact (fx part
`cheek`); a ruler's tip crosses the palm (arm key `strike`), whatever the teacher's and student's heights.

