# Reel Studio "Studio" page: design scores and merged implementation spec

I changed no project files. I looked at both prototypes' screenshots (desktop record, done, render and setup, plus mobile record) and checked the claims below against the code and against the Streamlit 1.68.0 install in app-env.

**Streamlit features confirmed present in 1.68.0:**
- `st.navigation(position="hidden")`
- `bind=` on selectbox and toggle
- `st.button(shortcut=)`
- `st.audio_input(sample_rate=)`
- `st.html(unsafe_allow_javascript=)`
- `st.space`
- `st.container(key=, horizontal=)`
- `st.fragment(run_every=)`
- `st.pills` and `st.segmented_control`
- `theme.fontFaces` and `server.enableStaticServing`

**Code claims confirmed:**
- tasks.py:114 reports a crashed convert as success.
- tasks.py:72-73 and main.py:477-479 judge freshness by mtime only.
- tasks.py:132 only checks that audio files exist.
- jobs.py:177 `list()` runs without the lock.
- 4_Record.py:96 uses the default 16 kHz mic.
- common.py:93-99 picker bug.
- store.py:79 counts converted files that exist, not fresh ones.
- store.py:156 video file names collide.
- `setup_status.ready` (setup_status.py:96) already ignores voice rows; only the UI shows them.
- The character schema accepts any `voice` mapping (engine/characters.py:162-167), but pack imports overwrite `characters/*.yaml`.
- A legacy root `studio.py` exists, so **do not name the UI package `studio`**.

---

## 1. Scores

Scale is 1–10. For implementation risk, 10 means lowest risk.

| Criterion | Design 1 (proto_native) | Design 2 (flow_proto) |
|---|---|---|
| Fidelity to user direction | **8**: one page; explicit "Next:" banner; drops the look editor, Duplicate/Export and the shot editor | 7: keeps a pill rail that repeats the arrows, plus a look-editor dialog, a shot-editor dialog and Duplicate/Export/Delete (all non-essential) |
| Clarity of next step | **9**: "Next: Record line 9 of 11" banner, one coral card, autopilot activity shown separately | 8: "YOUR TURN" chip and status strip, but no sentence saying what to do |
| Visual appeal | 7: clean, but the progress bar is coral on a blue running card, the mic is stock and small, and the line grid is dense | **9**: 60 px gradient record button (works), indigo progress that matches the running colour, pink-to-orange accent, readable line chips |
| Robustness | **9**: fingerprint taken at planning time (safe in every ordering), failure memo with no retry loop, no full rerun while Record is open, existing files accepted on first run | 7: relies on React keeping the recorder mounted through a full rerun (unverified), auto-retries twice, has a Stop/pause model (good) |
| Implementation risk (10 = lowest) | 7: Director thread, bundled fonts untested | 6: rerun-on-version-change can kill an in-progress take; engine setting stored in pack-owned character YAML |
| Fit with codebase | **9**: engine choice stored in `voices/<cid>.json` next to the lock; reuses existing endpoints | 7: good catch that `state/` must stay out of `episodes/` because `EP_EXTS` includes `.json` |
| **Total** | **49** | 44 |

**Winner: Design 1 as the base.**

**Grafted from Design 2:**
- Gradient mic button CSS and the pink-to-orange "your turn" accent with indigo for running work.
- Episode picker in the header.
- Line chips in place of the 3-column grid.
- Stop/pause endpoint.
- Plain-language error messages.
- Skip the render when its inputs are unchanged.
- Sweep leftover temp files at startup.
- `scroll-margin-top` on cards, and only emit the scroll script when the target changes.
- Space key listener.
- Post card layout (caption and hashtag boxes, gradient Copy button).
- Avenir Next system font, so nothing is downloaded.

---

## 2. Final page layout and states

**Single page:**
- Entry stays `app/ui/Home.py`, so run.sh is unchanged. The `pages/` folder is deleted.
- `client.showSidebarNavigation=false`, and CSS hides the sidebar.
- `layout="centered"`, main column max 760 px.

**Header**
- Logo "Reel Studio".
- Reel switcher (`key="ep_pick"`, `?ep=` in the URL), labelled "Title · Domain label", newest first, with the last-used
  reel from `GET /api/studio/state` as fallback. **New reel** next to it (always secondary; docs/CAST_SPEC.md §8.1).
  Two reels with the same title show their id after the title, so every switcher label is unique (the selectbox
  maps a label to the first option that has it).
- "Engine room updated · restart run.sh" banner when `GET /api/health` `api_version` is older than the page needs.
- Autopilot toggle. It is disabled with the help text "Lock voices first" until every voice the episode uses is locked.

**Next strip, directly under the header**
- Left, bold: `→ Next: Record line 9 of 11`
- Right, muted: autopilot activity, e.g. `Clean & voice · 2 queued`
- This replaces both D2's pill rail and its separate status strip.

**Cards, joined by arrow connectors:**

The current labels and order are in [`UI_GUIDE.md`](UI_GUIDE.md) (owner-facing); this table is the developer view.

| # | Card | Shown | States | Open content (short labels only) | Done summary |
|---|---|---|---|---|---|
| 0 | Fix setup | only if `setup_status.ready` is false | error / running | the first failing item's plain label; **Fix setup** (runs the failing steps in order); progress bar; "Details" popover with paths and log | (hidden when ready) |
| 1 | Story | always | ready / error / done | switcher and New reel are in the reel bar; with no reel only **New reel**. **Edit lines** (`st.dialog` with a data_editor of speaker, dialogue, direction, style; save = PUT + renumber; **Delete this reel** at the bottom, asks first), **Paste a script** (into this reel → `POST /api/episodes/{ep}/script`), **Paste AI pack** and **Import pack file** (both fill this reel), **Export for AI** (.zip), **Direction notes and reel type** expander (reel type, notes, brief); validation errors, one red line each (docs/CAST_SPEC.md §8.3). A reel without shots is "no lines yet" (ready, next: Paste a script) | `Class Group Disaster · 11 lines · School comedy` |
| 2 | Cast & voices | always | locked (no reel / script errors) / ready / error (speakers share a voice) / done | one row per **cast member** (speakers, then characters in shots, then added ones): avatar, name, source chip, role and tags, voice picker (My voices first, "used by X" blocked), play, **Lock voice** / Locked + **Unlock voice** (confirm), **Voice options** → Voice dialog (Library / Generate / Upload / Tweak / Whisper from normal / Engine). **Add character** (roster). Primary **Lock all voices** for the speakers, which also turns Autopilot on (docs/CAST_SPEC.md §8.4) | `4 voices locked · Bunty, Pappu, Sir, Principal` |
| 3 | Record | always | locked / ready / done | numbered dot row (keyed buttons `dot__{i}__{status}`), speaker small caps, dialogue 2.05 rem bold, direction italic, mic (`st.audio_input(sample_rate=48000, key=f"mic_{ep}_{lid}_{take_no}")` inside `container(key="rs_mic")`), row: **Previous line** · **Upload a take** (file or zip; lists the file name per line) · **Edit this line** · **Next line** (`shortcut="Left"/"Right"`). After a clean take: jump to the next missing line, keeping a slim "Saved Line 2 · Pappu ✓ **Undo last take**" row. After a take with a warning: stay on the line with one amber label and **Keep this take** / **Record again** | `11/11 takes · 1 too loud` |
| 4 | Clean & voice | always | locked / waiting / running / ready (manual) / stale / error / done | progress bar with "7 of 11 · ~40 s left"; one chip per line named "Line N · Speaker"; **Listen**: line select + My take / Cleaned / Character voice + one `st.audio`, **Redo this line**; while waiting: "Starts in 12 s" + **Start now**; manual: **Clean & voice N lines**; **Stop**; **Options** popover: run by itself, **Redo all lines** (tick first) | `11 lines in character voice` |
| 5 | Sounds (optional) | once the story has lines | optional / done | **Add sounds to this reel**, **Upload or record a sound** (Sounds dialog, docs/SOUND_LIBRARY_SPEC.md §7) | `3 sounds` |
| 6 | Video | always | locked / running / ready (manual) / stale / error / done | progress while running; stale: "Out of date: 2 lines changed" + **Update video**; ready (manual): **Make video**; version switch Uncensored / Beeped, **Download uncensored video (MP4)** / **Download beeped video (MP4)** (just **Download video (MP4)** with one version); **Beep out words** popover; **Cue sheet**; **Quality tips (optional)** (plain names + what to do; **Check again**; "I watched it" tick); **Options**: make by itself, **Make video again**. The hint follows the state (`flow.STATE_HINTS`) | `Up to date · 0:31 · uncensored + beeped` |
| 7 | Post | always | locked / ready | the same Download buttons as card 6, a copied-sounds warning with **Open cue sheet** when the reel has cues, Caption and Hashtags text areas (save on change), **Copy caption + hashtags** (JS clipboard), **Reset caption** (asks first) | n/a (stays open as the last card) |

**Order (open decision, recommended):** Episode before Voices. The Voices card is scoped to the episode's speakers, and a pack brings new characters. The brief listed Voices first. Swapping is one line in `flow.SECTIONS`, but with Voices first there would be no next step at all when no episode exists.

**State rules** (`next_step()` is a pure function on the backend):
- "Next" is the first card in order whose state is ready, error, or stale in manual mode.
- If no card qualifies, "next" is the first running card. It keeps the running style; the strip says `Working: rendering (~10 s)`.
- Exactly one card carries the `__next` modifier.
- Done cards fold to one row with ✓, title, summary and a tertiary **Edit**. Edit sets `session_state.open=name`, opens that card in place, and does not move the next pointer.
- Locked cards: dashed border, 50% opacity, title plus "Waiting".
- The page scrolls to the next card only when it changes (`session_state["_scrolled"]`), via `st.html(<script>…scrollIntoView…</script>, unsafe_allow_javascript=True)`. The scroll container is `[data-testid=stMain]`.

**Removed from the UI entirely:**
- Home's instruction text and every `st.caption` help line.
- The sidebar picker and its job captions.
- Setup tool paths and environment rows.
- The characters list, the new-character form and the YAML/look editor.
- The episodes table, Duplicate and Export.
- The shot-by-shot editor with frame preview, and the manual Renumber/Reorder buttons.
- Retake (delete), the genre hint and peak numbers.
- Convert's multiselect, force option and quality slider.
- Render's variant checkboxes.
- The Beep page and its time-range editor (ranges still work in YAML).
- Job log expanders (logs only under "Technical details" on an error).

Confirm with the user: dropping the look editor, the new-character form and the shot editor.

---

## 3. Rerun model (UI)

- **Each full rerun makes one call:** `GET /api/episodes/{ep}/pipeline`. Avatars, options and the episode list are cached (`st.cache_data(ttl=…)`, keyed by hash). There are no per-line GETs.
- **Fragments:**
  - The Clean & voice card, the Video card and the Next strip are each `@st.fragment(run_every=1.5 if state in ("running","waiting") else None)`.
  - They read `GET /pipeline?lite=1` (`rev`, states, progress), cached 1 s in `session_state` and shared between them.
- **Full reruns:** `st.rerun(scope="app")` only when `lite.next` changes **and** the Record card is not the open or next card.
  - While Record is active the fragments update only themselves, so a background change can never remount the recorder.
  - This replaces D2's "React keeps it mounted" assumption. Still verify it in Playwright step 4.
- **Saving a take:** `save_take(ep, lid, blob)` posts the upload, then:
  - no warnings: `cur_line = next_missing`, `take_no += 1`, rerun;
  - warnings: store them for the inline Keep/Redo row.
  - The upload uses the sha1 dedupe from today's 4_Record.py:99-104.
- **Errors:** API errors show as one red line inside the card (`api.call(..., quiet=True)`). If the API is down, one banner: "Engine room not running – restart run.sh".

---

## 4. Backend: freshness, pipeline, autopilot

### 4.1 Freshness records (new `app/api/pipeline.py`)

| Record | Fields |
|---|---|
| `clean/<ep>/<lid>.json` | `{src_sha1 (raw), cfg_hash (clean engine+params), v}` |
| `converted/<ep>/<lid>.json` | `{src_kind: clean\|raw, src_sha1, voice_sha1, speaker, engine, opts_hash, fx_hash? (only when the character has a line effect, docs/VOICE_FX.md), legacy?}` |
| `videos/<ep>/render.json` | per variant: `{episode_sha (beeps count only for the clean variant), chars_sha, preset_sha, audio:{lid:sha1}, renderer_v, finished}` |

- **Hash cache:** `sha1_cached(path)` is an in-memory dict keyed by `(path, st_mtime_ns, size)`. `audio_quality` gets the same cache.
- **Existing files without a record:**
  - On first `compute()`, a converted file counts as fresh if its mtime is at least `max(raw, voice)`; a record with `legacy:true` is written.
  - Today's 4 stale part1 lines stay stale, and nothing is re-converted in bulk.
- **Video paths:**
  - New layout: `videos/<ep>/uncensored.mp4` and `videos/<ep>/clean.mp4`.
  - Old `videos/<ep>[_clean].mp4` files are moved once at startup.
- **Studio state:** `state/studio.json` (new `settings.state`), **never under `episodes/`**:
  ```json
  {"last_episode": "...",
   "autopilot": {"<ep>": {"on": true, "process": true, "render": true}},
   "paused": {"<ep>:<stage>": "<input_fp>"},
   "accepted": {"<ep>": ["<lid>", ...]}}
  ```
- **Functions:**
  - `line_state(ep, shot)` returns `{raw: missing|ok|warn|accepted, quality, clean: missing|stale|fresh|running, voice: missing|stale|fresh|running|failed, error}`.
  - `compute(ep)` returns the full pipeline JSON.
  - `next_step(P)` is pure.

### 4.2 `GET /api/episodes/{ep}/pipeline[?lite=1]`

```
{rev, next:{section,text}, autopilot:{on,process,render,allowed,blockers:[...]},
 sections:{setup:{state,missing}, episode:{state,title,lines,errors},
  cast:{state,chars:[{id,name,has_voice,locked,engine}]},
  record:{state,recorded,total,next_line,warnings:{lid:[..]}},
  process:{state,progress,message,job,eta_s,starts_in_s,lines:{lid:{raw,clean,voice,error}}},
  render:{state,job,videos:{uncensored:{fresh,mtime,size},clean:{...}},changed:[lid..],has_beeps},
  publish:{state,caption,hashtags}}}
```

### 4.3 Director (new `app/api/director.py`)

**Thread setup**
- One daemon thread, started in a FastAPI lifespan handler.
- Disabled when `REEL_DIRECTOR=0`; the tests call `tick(now)` directly.
- Waits on an Event with a 1 s timeout.
- Woken by `kick(ep)`, which is called by every API change and by the JobManager `on_finish` hook.

**Each tick, for every episode with Autopilot on:**
```
P = pipeline.compute(ep)
if P.blockers: return        # setup not ready | speaker voice missing/unlocked | validation errors
if paused(ep, stage, fp): skip that stage
clean_todo = raw ok/accepted, clean != fresh, raw_age > 1 s, no failure memo for this input
  -> if no active clean(ep): submit clean_job(ep, clean_todo) on queue "audio"
conv_todo = clean fresh, voice != fresh, no failure memo
  -> if no active convert(ep) and (now - last_raw_change >= 15 s or no lines missing or kicked "now"):
       submit one convert_job per engine group on "gpu" (each item carries its plan-time fingerprint)
all lines voice fresh, any wanted variant stale, nothing active for ep, now - last_change >= 3 s
  -> submit render_job(ep, stale variants only) on "render"
```

**Rules**
- The Director never receives a 409; it checks for active jobs itself. If inputs change mid-job, the next tick notices and submits again.
- **Failures:** `failed[(ep, stage, lid, input_fp)]` prevents automatic retries. A new take changes `input_fp`, which clears it, and so does `POST /pipeline/retry`.
  - Exception: a job marked "Interrupted" by a restart is resubmitted once and does not count as a failure.
- **Stop** (`POST /pipeline/stop`) cancels the episode's clean, convert and render jobs and sets `paused[ep:stage] = current fp`. The card shows "Paused · Resume". The stage resumes on Resume or when its inputs change.
- **Unlocking any voice** sets autopilot `on=false` for every episode that uses that character.
- **Manual mode** (Autopilot off, or a per-stage Auto switch off): card buttons call `POST /pipeline/run {stage, lines?, force?}`, which uses the same submit path and is coalesced, never refused.

### 4.4 Race safety (from D1)

- A convert item carries `{src_sha1, voice_sha1, speaker, engine, opts_hash}` as hashed **at planning time**.
- When the worker prints `OK lid`, the API side writes the `.json` record with that fingerprint.
- If the take changed during the job, the record no longer matches, so the line shows stale and is redone. The order of events does not matter.
- Render refuses any line that is not fresh (`audio=converted`), and uses the record hashes in `render.json`.

### 4.5 Clean step (`workers/clean_audio.py`, app-env; queue "audio", or "gpu" for dfn / mossformer2)

- **Input:** JSON items `{src, dest}`. Writes `.part.wav`, then `os.replace`, then the record (written by the API from `OK` lines).
- **Engines and defaults (built, docs/CAST_SPEC.md §7):** normal and loud use `dfn` (DeepFilterNet3,
  `mlx-community/DeepFilterNet-mlx` v3, MLX in svara-env via `workers/mlx_enhance.py`), whisper uses `mossformer2`. Fallback
  when not installed: dfn → mossformer2 → iso → afftdn (mossformer2 → iso → afftdn). Availability is probed once per API
  process (`pipeline.ml_cleaners()`; env `REEL_ML_CLEANERS` pins it). `REEL_CLEAN_ENGINE` overrides every style. The engine
  and model are in the clean fingerprint, so switching re-cleans and re-converts each take once. Both MLX engines run on the
  **gpu** queue (under `REEL_GPU_LOCK_CMD`), so a clean can wait behind a conversion; the model itself is fast (load about
  0.2 s, a take in well under 0.1 s). Setup lists both as optional, status-only items.
- **Steps:**
  1. Highpass at 70 Hz.
  2. Denoise with the style's engine (above), padded or cropped to the input length. Whisper-safe: mossformer2 or iso mix 70 / afftdn `nr=6`, no gate.
  3. Trim using 30 ms RMS windows; threshold `max(-45 dBFS, noise_floor + 10 dB)`; keep 120 ms before speech and 200 ms after.
  4. Peak-normalise to -3 dBFS, at most +12 dB.
  5. Write 44.1 kHz mono.
- **No per-line LUFS normalisation.**
- **Caveat:** the renderer already peak-normalises every line to 0.8 (engine/audio.py:212), so whisper and shout levels are flattened at render time anyway. Keeping them different needs an optional renderer change in phase 5 (per-line gain from `clean.json`, and the final mix at about -14 LUFS).
- **"Mostly noise" warning:** add a speech-ratio check to `safety.audio_quality` (safety.py:193).

### 4.6 Voice-conversion engines (new `app/api/vc_engines.py`)

- `ENGINES = {"seedvc_v1": {label, python, worker, cwd, args(opts), queue:"gpu", installed()}, "seedvc_v2": {...}}`
- Choice stored in `voices/<cid>.json` as `engine` and `engine_opts` (steps, cfg), not in `characters/*.yaml`, which pack imports overwrite.
- `PUT /api/characters/{cid}/voice/engine` returns 409 while the voice is locked.
- `setup_status` checks only the engines actually in use.

---

## 5. Visual design

### `.streamlit/config.toml` (replace)

```toml
[client]
toolbarMode = "minimal"
showSidebarNavigation = false
[browser]
gatherUsageStats = false
[server]
address = "127.0.0.1"
[theme]
base = "dark"
primaryColor = "#FF4F87"
backgroundColor = "#0D0F14"
secondaryBackgroundColor = "#181C24"
textColor = "#E9ECF2"
borderColor = "#262C37"
linkColor = "#FF8FB1"
font = "'Avenir Next', 'Helvetica Neue', system-ui, sans-serif"
headingFont = "'Avenir Next', 'Helvetica Neue', system-ui, sans-serif"
codeFont = "'SF Mono', Menlo, monospace"
baseRadius = "0.85rem"
buttonRadius = "full"
baseFontSize = 15
greenColor = "#34D399"
orangeColor = "#F5B841"
redColor = "#F2555A"
blueColor = "#7C8CFF"
```

Avenir Next ships with macOS, so nothing is downloaded. Devanagari falls back to the system Devanagari fonts. Bundling Baloo 2 is optional for phase 5.

### Design tokens

| State | Token | Colour |
|---|---|---|
| Next | `--rs-next` | #FF4F87 → #FF9A3D gradient |
| Running | `--rs-run` | #7C8CFF |
| Done | `--rs-done` | #34D399 |
| Stale / warning | `--rs-stale` | #F5B841 |
| Error | `--rs-err` | #F2555A |
| Locked | `--rs-dim` | #5A6273 |

- Surface: #13161D. Line: #262C37.
- Soft backgrounds: each state colour at 12% alpha.
- Radius: card 18 px, chip 999 px.
- Type: title 1.6 rem/800, card title 1.05 rem/700, prompter line 2.05 rem/800 (1.6 rem below 640 px), labels 0.8 rem.

### `app/ui/studio_ui/theme.css`

Injected with `st.markdown("<style>…</style>", unsafe_allow_html=True)`; `st.html` drops `<style>` in 1.68.

```css
:root{--rs-surface:#13161D;--rs-line:#262C37;--rs-dim:#5A6273;--rs-run:#7C8CFF;--rs-done:#34D399;--rs-stale:#F5B841;--rs-err:#F2555A;--rs-next:linear-gradient(180deg,#FF4F87,#FF9A3D)}
[data-testid="stSidebar"],[data-testid="stSidebarCollapsedControl"],[data-testid="stSidebarNav"]{display:none!important}
[data-testid="stMainBlockContainer"]{max-width:760px;padding-top:2rem}
[data-testid="stMain"]{background:radial-gradient(900px 300px at 50% -80px,rgba(255,79,135,.10),transparent 70%)}
[class*="st-key-card__"]{position:relative;background:var(--rs-surface);border:1px solid var(--rs-line);border-radius:18px;
  padding:1rem 1.2rem 1.1rem 1.45rem;overflow:hidden;scroll-margin-top:5.5rem}
[class*="st-key-card__"]::before{content:"";position:absolute;left:0;top:0;bottom:0;width:4px;background:var(--rs-dim)}
[class*="st-key-card__"][class*="__next"]{border-color:rgba(255,79,135,.55);box-shadow:0 0 0 1px rgba(255,79,135,.25),0 18px 50px -18px rgba(255,79,135,.35)}
[class*="st-key-card__"][class*="__next"]::before{background:var(--rs-next)}
[class*="st-key-card__"][class*="__done"]{padding:.6rem 1rem .6rem 1.3rem}
[class*="st-key-card__"][class*="__done"]::before{background:var(--rs-done)}
[class*="st-key-card__"][class*="__running"]{background:linear-gradient(180deg,rgba(124,140,255,.07),var(--rs-surface) 55%)}
[class*="st-key-card__"][class*="__running"]::before{background:var(--rs-run)}
[class*="st-key-card__"][class*="__running"] [data-testid="stProgress"] div[role="progressbar"]>div>div{background:var(--rs-run)!important}
[class*="st-key-card__"][class*="__stale"]::before{background:var(--rs-stale)}
[class*="st-key-card__"][class*="__error"]{border-color:rgba(242,85,90,.5)}
[class*="st-key-card__"][class*="__error"]::before{background:var(--rs-err)}
[class*="st-key-card__"][class*="__locked"]{background:transparent;border-style:dashed;opacity:.5}
.rs-arrow{display:flex;flex-direction:column;align-items:center;height:32px;margin:-.4rem 0}
.rs-arrow i{width:2px;flex:1;background:var(--rs-line)}
.rs-arrow b{border-left:6px solid transparent;border-right:6px solid transparent;border-top:7px solid var(--rs-line)}
.rs-arrow.done i{background:var(--rs-done)}.rs-arrow.done b{border-top-color:var(--rs-done)}
.rs-arrow.next i{background:linear-gradient(var(--rs-done),#FF4F87)}.rs-arrow.next b{border-top-color:#FF4F87}
.rs-arrow.running i{background:repeating-linear-gradient(180deg,var(--rs-run) 0 5px,transparent 5px 10px);background-size:2px 20px;animation:rs-flow .8s linear infinite}
.rs-arrow.running b{border-top-color:var(--rs-run)}
@keyframes rs-flow{to{background-position:0 20px}}
.rs-chip{display:inline-block;font-size:.72rem;font-weight:700;letter-spacing:.04em;padding:.15rem .55rem;border-radius:999px;margin:.15rem .2rem 0 0;border:1px solid var(--rs-line);color:var(--rs-dim)}
.rs-chip.ok{color:var(--rs-done);border-color:rgba(52,211,153,.4);background:rgba(52,211,153,.1)}
.rs-chip.run{color:#fff;background:var(--rs-run);border-color:var(--rs-run)}
.rs-chip.clean{color:var(--rs-run);border-color:var(--rs-run)}
.rs-chip.err{color:var(--rs-err);border-color:rgba(242,85,90,.5)}
.rs-next{display:flex;justify-content:space-between;gap:1rem;padding:.7rem 1rem;border-radius:14px;
  background:rgba(255,79,135,.08);border:1px solid rgba(255,79,135,.35);font-weight:700}
.rs-next small{font-weight:500;color:#9AA3B2}
.tp-spk{font-size:.75rem;font-weight:800;letter-spacing:.08em;color:#FF8FB1;text-transform:uppercase}
.tp-line{font-size:2.05rem;font-weight:800;line-height:1.2;margin:.2rem 0}
.tp-dir{font-style:italic;color:#9AA3B2}
.st-key-rs_mic [data-testid="stAudioInputActionButton"]{width:60px;height:60px;min-width:60px;border-radius:50%!important;
  background:linear-gradient(135deg,#FF4F87,#FF8A3D)!important;color:#fff!important;box-shadow:0 0 0 6px rgba(255,79,135,.15)}
[class*="st-key-dot__"] button{width:30px;height:30px;min-height:30px;padding:0;border-radius:50%}
[class*="st-key-dot__"][class*="__ok"] button{background:rgba(52,211,153,.15);color:var(--rs-done)}
[class*="st-key-dot__"][class*="__warn"] button{background:rgba(245,184,65,.15);color:var(--rs-stale)}
[class*="st-key-dot__"][class*="__cur"] button{background:#FF4F87;color:#fff;box-shadow:0 0 0 3px rgba(255,79,135,.3)}
.st-key-rs_phone video{border-radius:26px;border:7px solid #000;max-width:300px;margin:0 auto;display:block}
.st-key-rs_copy button{background:linear-gradient(90deg,#FF4F87,#FF9A3D)!important;color:#fff!important;border:0}
@media (max-width:640px){.tp-line{font-size:1.6rem}.rs-next{flex-direction:column}}
```

Prototype references:
- `/private/tmp/claude-501/s/204741632969/scratchpad/ui_audit/proto_native/studio.css`: card, flow and dot rules.
- `/private/tmp/claude-501/s/204741632969/scratchpad/ui_audit/flow_proto/studio_proto.py`: mic, chip and phone rules.

### Keyboard

- Native `st.button(shortcut=...)` for Back and Skip (Left and Right).
- One guarded `keydown` listener (`window.__rsKeys`) injected via `st.html(unsafe_allow_javascript=True)`. Space clicks `.st-key-rs_mic [data-testid=stAudioInputActionButton]`, and keys are ignored while focus is in an input or textarea. This is phase 5.

---

## 6. Audit bugs to fix, in priority order

**P0: correctness, and required before Autopilot**
1. Render uses stale audio: tasks.py:131-134 only checks that files exist. Refuse lines that are not fresh, and write `render.json`.
2. A Seed-VC crash is reported as success: tasks.py:114. Add `if code != 0 and len(ok) < n: raise JobError(<unconverted ids>)`.
3. Freshness by mtime only: tasks.py:72-73 and main.py:477-479. Replace with fingerprint records (§4.1).
4. Renumber keeps the old speaker's converted audio: store.py:184-198 renames converted files and keeps their mtime. With fingerprints, the speaker mismatch marks them stale; also rename the `clean/` files and the `.json` records.
5. Retake, renumber or reorder during a convert: main.py:507-515, 342-353, 424-442. Use plan-time fingerprints. `renumber`/`reorder` return 409 while a clean or convert is active for the episode. `delete_recording` also removes the cleaned take and the records.
6. Reload switches to the first episode: common.py:93-99. Use the `bind="query-params"` picker plus the stored last episode.
7. `JobManager.list()` and `get()` run without the lock: jobs.py:174-186. Take `self.lock`.
8. Mic records at 16 kHz: 4_Record.py:96. Use `sample_rate=48000` in the new Record card.

**P1**

9. "N converted" counts files that exist: store.py:79. Count fresh lines only, through `pipeline`.
10. Video name clash: store.py:156-160. Move to `videos/<ep>/{uncensored,clean}.mp4` with migration.
11. `busy()` returns 409 instead of coalescing, and its check-then-submit is not atomic: main.py:65-68 and jobs.py:157-172. Add `jobs.find_active(ep, kind)`; the Director and `/pipeline/run` coalesce.
12. Voice upload is not serialised: main.py:245-269. Return 409 if a voice or convert job using that character is active, then `kick`.
13. Temp folders leak: tasks.py:24/47 and 87/112. Use `try/finally`, and sweep `jobs/tmp`, `*.part.wav` and `*.part.mp4` at startup.
14. Clean step and trim: engine/audio.py:203-212's 0.02 peak trim is defeated by noise. Fixed upstream by the clean step's RMS trim; leave the engine unchanged.
15. Job history is never pruned: jobs.py:142-154. Keep the last 200 jobs or 14 days, pruned at load.
16. Raw files of deleted shots are reused: store.py:112-119, 184-198. On renumber, move unmapped targets to `raw/<ep>/.trash/` instead of overwriting.
17. Create episode warns about an empty shot list: main.py:319-330. Drop that warning on create (Paste a script will normally fill the shots).

**Fixed by deleting the pages** (make sure the new cards don't repeat them):
- conv cache-buster uses `raw_mtime` (5_Convert.py:53): use the conv sha.
- Render enabled with validation errors (6_Render.py:33).
- Voice job panel not filtered by character (2_Characters.py:110): filter by `params.key`.
- Empty beep editor (8_Beep.py:47).
- Polling every 2 s forever (common.py:148).
- Created-episode message lost on rerun (3_Episodes.py:82-84).

---

## 7. Files

**Add**
- `app/ui/studio_ui/__init__.py`. Not named `studio`, because the root `studio.py` CLI would clash.
- `app/ui/studio_ui/api.py`: `call`/`get`/`post`/`put` with quiet in-card errors; `pipeline(ep, lite)` with a 1 s session cache.
- `app/ui/studio_ui/flow.py`: `SECTIONS`, `inject_css()`, `card(name, state)`, `head()`, `arrow(state)`, `done_row()`, `next_strip()`, `scroll_to()`, `install_keys()`.
- `app/ui/studio_ui/theme.css`
- Card files: `sec_setup.py`, `sec_episode.py`, `sec_voices.py`, `sec_record.py`, `sec_process.py`, `sec_render.py`, `sec_post.py`.
- `app/ui/studio_ui/dialogs.py`: import pack, paste script, edit lines, change voice, fix line text.
- `app/api/pipeline.py`, `app/api/director.py`, `app/api/vc_engines.py`
- `workers/clean_audio.py`
- `tests/test_app_pipeline.py`, `tests/test_app_director.py`, `tests/test_ui_studio.py`, `tests/e2e/smoke_studio.py` (local only)

**Change**
- `app/ui/Home.py`: rewritten as the Studio entry: `set_page_config(layout="centered", initial_sidebar_state="collapsed")`, CSS, header, loop over sections.
- `app/ui/common.py`: keep `call`/`get`/`post`/`put`/`delete`/`media_url`/`options`; delete `page`, `sidebar`, `need_episode`, `show_job`, `job_panel`, `started`.
- `.streamlit/config.toml`: §5.
- `app/api/main.py`: lifespan (Director plus startup sweep and video migration); new endpoints (§8); `_line_status` → `pipeline.line_state`; `kick(ep)` in `put_episode`, `put_beep`, `put_character`, `put_preset`, `voice_generate`/`upload`/`lock`, `upload_recording`, recordings zip, `import_pack`, `delete_recording`; 409 guards (P0-5, P1-12); `get_audio` accepts `kind=clean`.
- `app/api/jobs.py`: `QUEUES += ("audio",)`; locking; `find_active`; `on_finish` listeners called in `_worker` after `save()`; pruning.
- `app/api/tasks.py`: `plan_convert` uses fingerprints and the clean input; `convert_job(ep, items, engine)` writes records from `OK` lines with the plan-time fingerprint, plus the crash fix and `finally`; `render_job` refuses stale lines, writes `render.json`, skips when unchanged, uses the new paths; `clean_job`; plain-language error map (e.g. MPS out of memory → "Your Mac ran out of graphics memory. Close other apps and press Try again.").
- `app/api/store.py`: `clean_path`, record helpers, new `video_path` plus migration, renumber covers `clean/` and the records, fresh-only counts.
- `app/api/packs.py:96` `store_recording`: write to a temp file then `os.replace`; copy the previous take to `raw/<ep>/.prev/<lid>.wav`; `kick`.
- `app/api/config.py`: `settings.clean`, `settings.state`, `CLEAN_DEFAULTS`.
- `app/api/safety.py`: "mostly noise" warning; cached quality.
- `app/api/setup_status.py`: add the clean engine and the in-use VC engines (voice rows already don't affect `ready`).
- `setup.sh`: optional DeepFilterNet step.
- `README.md` and `docs/ARCHITECTURE.md`: folder layout (`clean/`, `state/`, `videos/<ep>/`) and the single-page UI.

**Delete**
- `app/ui/pages/` (8 files, about 820 LOC).

**Keep**
- All existing API endpoints. Duplicate, export, renumber, reorder, preview-shot and the `/convert` and `/render` routes stay for scripts and tests, though the UI no longer calls some of them.

---

## 8. API additions

| Method | Path | Notes |
|---|---|---|
| GET | `/api/episodes/{ep}/pipeline[?lite=1]` | §4.2 |
| PUT | `/api/episodes/{ep}/autopilot {on, process?, render?}` | 409 with blockers if a voice is missing or unlocked |
| POST | `/api/episodes/{ep}/pipeline/run {stage, lines?, force?}` | manual start, coalesced |
| POST | `/api/episodes/{ep}/pipeline/stop` | cancel and pause |
| POST | `/api/episodes/{ep}/pipeline/retry {stage?, lines?}` | clears the failure memo and pause |
| POST | `/api/episodes/{ep}/recordings/{lid}/keep` | accept a take with a warning |
| POST | `/api/episodes/{ep}/recordings/{lid}/undo` | restore from `.prev` |
| GET | `/api/episodes/{ep}/audio/clean/{lid}` | via `get_audio` kind |
| GET / PUT | `/api/studio/state` | last episode |
| PUT | `/api/characters/{cid}/voice/engine {engine, opts}` | 409 while locked |
| PUT | `/api/characters/{cid}/fx {preset, params} \| null` | line effect; 409 while locked (docs/VOICE_FX.md) |
| | reels, roster, My voices, directions, script into a reel, export zip, voice usage | docs/CAST_SPEC.md §4 |

---

## 9. Test plan

**`tests/test_app_pipeline.py`** (app_fixtures, fake engine)
1. Table-driven `next_step()` and card-state cases: no episode, setup broken, voice unlocked, part recorded, warned take, converting, all fresh, retake, voice regenerated, speaker renumbered, engine changed, beep changed (only clean goes stale), dialogue changed (video stale, lines fresh), error. Each case asserts **exactly one** next.
2. Legacy acceptance: converted file newer than its inputs counts as fresh; older counts as stale.
3. The sha cache invalidates on mtime or size change.
4. Video path migration.
5. Fresh-only counts in `episode_summary`.
6. `state/*.json` never appears in `/api/episodes`.

**`tests/test_app_director.py`**
- Fake clean and convert workers: python scripts that copy src to dest and print `OK`, with a "hold" file to pause them.
- `tick(now)` driven by a fake clock.
- Cases:
  1. Clean waits for the take to settle.
  2. Convert waits 15 s, or until all lines are recorded, or a "now" kick.
  3. Render waits for convert; no duplicate jobs.
  4. Retake while a convert is held: the line is stale afterwards and a second convert follows.
  5. Worker exits -9 after one OK: job failed, one record written.
  6. Failure memo: no automatic retry; `/retry` clears it.
  7. Stop pauses; Resume works.
  8. Restart: a new JobManager over a running job's JSON gives "Interrupted", one resubmit, `.part` cleanup.
  9. Each blocker halts everything.
  10. Unlocking a voice turns autopilot off.
  11. `jobs.list` from other threads during submits.
  12. The "audio" queue works.
  13. Render skipped when hashes are unchanged.

**`tests/test_ui_studio.py`**
- `AppTest.from_file("app/ui/Home.py")`, with `studio_ui.api.call` routed to a FastAPI `TestClient` over the fixture root.
- Assert:
  1. No page navigation and no sidebar elements.
  2. Exactly one keyed container containing `__next`.
  3. Next strip text is correct.
  4. Setup is absent when ready and present when broken.
  5. Done cards show one row with an `Edit` button; Edit opens the card.
  6. Autopilot toggle is disabled while voices are unlocked, and calls the API when enabled.
  7. Clicking a dot changes the line.
  8. `save_take()` advances to the next missing line; a warned take shows Keep/Redo.
  9. Caption autosaves.
  10. One `/pipeline` call per rerun.
  11. Each run under 300 ms.

**Playwright smoke** (`tests/e2e/smoke_studio.py`, local only; reuse `/private/tmp/claude-501/s/204741632969/scratchpad/pwenv`)
- Chrome with `--use-fake-device-for-media-stream --use-file-for-fake-audio-capture`, on a `zz_` episode.
- Steps:
  1. Record 3 lines and check auto-advance.
  2. The page scrolls to the next card.
  3. Screenshots at 1440 and 390 px, with no `stException`.
  4. **A background fragment update during an in-progress recording does not drop the take.**
  5. Copy writes to the clipboard.
  6. Reload keeps `?ep=`.

---

## 10. Phases

1. **Correctness:** fingerprints and `pipeline.py`, all P0/P1 fixes, video paths, `state/`, job locks and pruning, with tests. About 600 LOC.
2. **Studio page in manual mode:** replaces the pages; theme and CSS; the `/pipeline` endpoint. About 1,300 LOC added, about 1,000 removed. The UI can go live here.
3. **Director / Autopilot:** `/autopilot`, `/run`, `/stop`, `/retry`, keep, undo. About 300 LOC.
4. **Clean step and VC engine registry**, once the research agent picks the tools. About 250 LOC.
5. **Polish:** Space-to-record, drawing frames once and muxing the clean audio with `-c:v copy`, per-line gain and final-mix loudness in the renderer, optional bundled Baloo 2.

**Open decisions for the user:**
- Section order: Episode before Voices (recommended), or Voices first.
- Is it OK to drop the look editor, the new-character form and the shot editor?
- When to start converting: after 15 s of quiet, or only when every line is recorded?
