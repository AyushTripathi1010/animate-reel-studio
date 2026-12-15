# Reel Studio: where everything is

One page, read from top to bottom. Open it with `./run.sh`; it runs at http://127.0.0.1:8501.

```
 REEL STUDIO                         LIBRARIES  [Characters] [Voices] [Sounds]   <- top bar
 REEL  [ Class Group Disaster · School comedy  v ]                [+ New reel]   <- reel bar
 Class Group Disaster                                             Autopilot (o)
 (1)Story -- (2)Cast & voices -- (3)Record -- (4)Clean & voice -- (5)Sounds -- (6)Video -- (7)Post
 > Next: Record line 3 of 11                                     <- what to do now
 [ step cards, one under the other ]
```

## The top of the page

| Where | What it is for |
|---|---|
| **Characters** (top bar) | Every character: role and tags (pencil), **Add to reel** for the open reel. |
| **Voices** (top bar) | Every library voice: play, star (starred voices are "My voices", listed first), who uses it. To give a character a voice, use step 2. |
| **Sounds** (top bar) | My sounds: browse, upload or record, edit, delete, add to a shot. |
| **Reel** list | Switch to another reel. Everything saves as you go. |
| **New reel** | A blank reel, or one made from an AI pack. |
| **Autopilot** | On: cleaning, voices and the video run by themselves after you record. Off: each step waits for its button. It turns on when you press **Lock all voices**. |
| **Progress bar** | The 7 steps. Green tick = done, pink = your turn, blue = working, grey = not yet, dashed = optional. It stays at the top while you scroll; click a step to jump to it. |
| **Next** strip | One sentence: what to do now, and on the right what the machine is doing. |

## The steps

Each step is a card with a grey hint line that says what it does and what comes next. A finished step folds into
one line; press **Open** to see it again and **Fold** to close it. A step that cannot start yet says
**After step N**. Exactly one card says **Your turn**.

| Step | What you do there |
|---|---|
| **1 Story** | **Lines:** **Edit lines** (table of all lines), **Paste a script** (`Bunty: Arre yaar! (lazy)`). **AI pack:** **Paste AI pack** (text from an AI chat), **Import pack file** (.zip), **Export for AI** (download this reel as a .zip for an AI chat). **Pack images** and **Direction notes and reel type** are below. **Delete this reel** is inside Edit lines and asks first. |
| **2 Cast & voices** | Each character has a row: pick a voice in the list, play it, **Voice options** (library, generate, upload, tweak, whisper, engine), **Lock voice**. **Add character** puts another character in the reel. **Lock all voices** finishes the step (it says what is missing when it cannot). "no whisper" means the reel has a whispered line but the character has no whisper voice yet. |
| **3 Record** | Press the mic (or Space), read the big line, press again. It moves on by itself. **Previous line** / **Next line** (arrow keys), **Upload a take** (a phone recording, or a .zip of all lines), **Edit this line**. A doubtful take asks **Keep this take** or **Record again**. **Undo last take** puts the old take back. |
| **4 Clean & voice** | Runs by itself. **Listen** to any line as *My take*, *Cleaned* or *Character voice*; **Redo this line**. **Options:** run by itself, and **Redo all lines** (tick "Yes, redo every line" first). **Stop** keeps finished lines. |
| **5 Sounds** (optional) | **Add sounds to this reel** (every shot and its sounds) or **Upload or record a sound**. Never blocks the other steps; the sounds go into the next video. |
| **6 Video** | Watch it in the phone frame. **Download video (MP4)**; *Uncensored* / *Clean* (beeped words covered). **Beep out words**, **Cue sheet** (copied sounds to add in the Instagram or YouTube editor, every line in full, with copy and download), **Quality checklist** (**Check again**, and tick "I watched it start to end with sound"). **Options:** make by itself, **Make video again**. |
| **7 Post** | Edit caption and hashtags (they save by themselves), **Copy caption + hashtags**, then post. **Reset caption** asks first. |

## Good to know

- Buttons say what they do ("verb + thing"). Hover any button or the (?) next to a box for a one-line explanation.
- Anything that throws work away asks first: Delete this reel, Unlock voice, Redo all lines, Reset caption, Delete a
  sound that is used in a reel.
- If something the studio needs is missing, a red **Fix setup** card appears at the top: press **Fix setup**.
- If the page says "Engine room not running", restart `./run.sh`.
- The page fits a 1280 x 800 screen; nothing is hidden off to the side.

More detail: the README (each step), [`SOUNDS.md`](SOUNDS.md) (My sounds), [`CAST_SPEC.md`](CAST_SPEC.md) (voices).
