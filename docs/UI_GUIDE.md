# Reel Studio: where everything is

One page, read from top to bottom. Open it with `./run.sh`; it runs at http://127.0.0.1:8501.

```
 REEL STUDIO          LIBRARIES  [Characters] [Voices] [Sounds] [Props & screens]   <- top bar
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
| **Voices** (top bar) | Every library voice: play, star (starred voices are "My voices", listed first), and who uses it ("Used by Sharma Sir, Bunty", or "Not used by any character yet"). To give a character a voice, use step 2. |
| **Sounds** (top bar) | My sounds: browse, upload or record, edit, delete, add to a shot. Deleted sounds wait 30 days in **Deleted sounds** at the bottom of the Library, each with **Restore sound**. A reel that still uses a deleted sound waits (its title and lines stay): its Story card shows the sound with **Restore sound** (the main button) or **Remove it from this reel**, and the Next strip says "Restore the deleted sound Chappal hit". An edit you left unfinished shows in Add sounds > Drafts as "Unfinished edit of ..." with **Finish editing** or **Discard changes** (the saved sound stays as it is); pressing **Edit sound** again opens that same unfinished edit, never a second copy. A steady sound (a hum, rain, room tone, a crowd) is kept whole and says "Steady sound (no quiet start or end to cut): nothing was trimmed." in grey with an (i): it is information, not a problem (problems are yellow with a warning sign). |
| **Props & screens** (top bar) | Everything the video can draw, one card each with its picture drawn by the video engine: **Things** (to hold, carry in both hands, wear, set on a table or desk, throw), **Phone screens** (incoming call, chat, missed calls, payment done ...) and **Actions** (one person: drink, wave, facepalm ...; loops: typing, dance ...; two people: slap, hug, handshake ...; an action's picture plays). Search by name or in plain words ("chai", "call"); a typo still finds it ("Did you mean: Bottle (bottle)?"). The chips under the search narrow the list (Hold, Wear, In the set, Two people ...). Each card has one plain line on how to use it and **Name to use** (`bottle`): the exact name to write in a script or an AI pack. **How to use** shows the line to write in the shot (`held: bottle`), how to ask an AI chat in words ("Pappu holds a bottle"), the other names it understands and, for an action, five moments of it. **Add to shot** (reels made from an AI pack) opens a short form: the shot ("Shot 1 · Bunty: ..."), who holds / wears / does it, the hand, the look (open / closed), what it stands on (only the tables, desks and counters of that shot's place; anything else is refused with what the place has), when an action starts, and for a phone screen **Phone in the hand** or **Whole picture is the phone** plus what it needs (the caller's name). **Add to shot** saves it (only that shot is written again: the rest of the reel's file, its comments included, stays as it was) and the video is made again (by itself with Autopilot, otherwise **Update video**); **Back to the library** goes back without changing anything. A thrown thing (ball, brick ...) has no Add to shot: its card gives the physics line to write (`physics: {bodies: [{item: ball, x: 200, y: 300, v: [500, -600]}]}`), the same in a script and an AI pack. A blank reel made here uses the first layout: its cards have no Add to shot and one line says so (use the names in an AI pack). |
| **Reel** list | Switch to another reel. Everything saves as you go. Two reels with the same title show as "Uno Night" and "Uno Night (2)"; New reel and the pack check warn you before that happens (change the title in Edit lines). |
| **New reel** | A blank reel, or one made from an AI pack. |
| **Autopilot** | On: cleaning, voices and the video run by themselves after you record. Off: each step waits for its button. It turns on when you press **Lock all voices**. |
| **Progress bar** | The 7 steps, with one word under each (see the table below). It stays at the top while you scroll; click a step to jump to it. |
| **Next** strip | One sentence: what to do now, and on the right what the machine is doing. It uses the same names as the steps and buttons. |

### The words on the progress bar

| Word | Meaning |
|---|---|
| **done** | finished (open it to see or change it) |
| **your turn** | the one step to do now (pink) |
| **working** | Reel Studio is doing this step by itself; wait or keep working (blue) |
| **needs you** | something went wrong: open the step to see what (red) |
| **can start** | you may already do this step, but finish the "your turn" step first |
| **not yet** | waits for an earlier step (grey) |
| **optional** | you can skip it (step 5 Sounds) |

### The label on the right of each step card

**Your turn**, **Done**, **Working**, **Starting** (begins by itself in a few seconds), **Can start**, **Needs you**,
**Out of date** (something changed after it was made: do it again), **Paused**, **Optional**, and **After step N**
(waits for that step: it always names the step that is really holding it back, which is not always the one just
above).

## The steps

Each step is a card with a grey hint line that says what it does and what comes next. A finished step folds into
one line; press **Open** to see it again and **Fold** to close it. A step that cannot start yet says
**After step N**. Exactly one card says **Your turn**.

| Step | What you do there |
|---|---|
| **1 Story** | **Lines:** **Edit lines** (table of all lines), **Paste a script** (`Bunty: Arre yaar! (lazy)`). **AI pack:** **Paste AI pack** (the text an AI chat wrote) and **Import pack file** (a pack .zip) both fill **this** reel (to make a new reel from a pack use **New reel > From AI**); **Export for AI** downloads this reel as a .zip for an AI chat. **Direction notes and reel type** is below. A reel made from a pack has a **From the pack** row: **Add pack pictures · N missing** opens **Pack pictures**: one box per place (for example "Abandoned railway waiting room, night"), each picture named (Back picture, Front picture) with **Copy image prompt** for an image AI and the upload on the same row. The box says what happens: until the place has all its pictures its shots use a stand-in ("All shots of this reel use a stand-in place (Abandoned house) for now"; shot numbers count the shots without a line too, and the box says so when the reel has any); when the last picture is added they switch to it by themselves and the video is made again (by itself with Autopilot, otherwise press **Update video** in step 6). No image AI? **No image AI? Use this place now** in the same box switches the shots at once and draws the place from simple shapes (adding the pictures is better). **Review pack changes · N** appears only when the app can now draw parts of the pack it could not draw before; a place waiting for its pictures is never listed there, so a reel fresh from a pack has none. It lists each change in plain words and **Apply these changes** makes them; lines, recordings and voices stay, the video is made again. Both are optional. A reel without a pack has no such row. **Delete this reel** is inside Edit lines and asks first. If the reel uses a sound you deleted, this card says so in one sentence and offers **Restore sound** or **Remove it from this reel** (Edit lines cannot fix it). |
| **2 Cast & voices** | Each character has a row: pick a voice in the list, play it, **Voice options** (library, generate, upload, tweak, whisper, engine), **Lock voice**. A locked row has **Unlock voice** instead (it explains what unlocking does and asks first). Unlocking keeps your takes, the voiced lines and the video; until you press **Lock all voices** again nothing new is voiced and the video is not made again. **Add character** puts another character in the reel. **Lock all voices** finishes the step; while a character still has no voice the button is grey and the line next to it says who ("Riya still needs a voice: pick one on its row"), the same name the Next strip uses ("Pick a voice for Riya"). A yellow "no whisper" / "no loud" means the reel has such lines but the character has no such voice yet, so the normal voice says them (fine to keep); the line under the rows says how to add one. |
| **3 Record** | Press the mic (or Space), read the big line, press again. It moves on by itself. **Previous line** / **Next line** (arrow keys), **Upload a take** (a phone recording for this line, or a .zip with one file per line; it shows the file name for every line, four at a time: scroll the list for the rest), **Edit this line**. A doubtful take (almost silent, too loud, too short, mostly noise) asks **Keep this take** or **Record again**; the Next strip says the same word ("Check line 1: almost silent"). "Saved Line 2 · Pappu" confirms a take; **Undo last take** puts the old one back. |
| **4 Clean & voice** | Runs by itself with Autopilot on; otherwise press **Clean & voice N lines**. While it works the hint says what comes next: with Autopilot on the video is made by itself, with it off press **Make video** in step 6 (**Update video** when a video was made before). With Autopilot off, a take that still waits for **Keep this take** / **Record again** makes this step say **After step 3** (it never says "starts soon" when nothing will start). One chip per line (Line 1 · Bunty ...). **Listen** to any line as *My take*, *Cleaned* or *Character voice*; **Redo this line**. **Options:** run by itself, and **Redo all lines** (tick "Yes, redo every line" first). **Stop** keeps finished lines. |
| **5 Sounds** (optional) | **Add sounds to this reel** (every shot as "Shot 2 · Bunty: ..." and its sounds, with **Add sound** per shot) or **Upload or record a sound**. Never blocks the other steps; the sounds go into the next video. A sound marked **Cue only** (copied from someone else's video) stays out of your video: the Cue sheet in step 6 says when to add it in the Instagram or YouTube editor. |
| **6 Video** | The main button is **Make video** (the first time, with Autopilot off) or **Update video** (something changed after the last video: it says how many lines). Watch it in the phone frame. With beeped words there are two versions: the switch *Uncensored* / *Beeped* picks which one you watch, and the button under it says which one you download (**Download uncensored video (MP4)** or **Download beeped video (MP4)**; with one version it is just **Download video (MP4)**). **Beep out words**, **Cue sheet** (copied sounds to add in the Instagram or YouTube editor, every line in full as "Shot 1 (during Bunty's line: ...)" when the sound plays while that line is spoken, or "Shot 4 (after Sharma Sir's line: ...)" for a shot with no line of its own, always with the character's name, with copy and download). The card's subtitle says "Up to date"; it names the versions only when there are two ("uncensored + beeped"), **Quality tips (optional)**: an automatic check that lists what could look better, in plain words, with what to do; your video is ready to post either way. **Check again**, and tick "I watched it start to end with sound". **Options:** make by itself, **Make video again**. |
| **7 Post** | The same Download buttons as step 6. If the reel uses copied sounds, a yellow line says how many to add in the Instagram or YouTube editor before you post, with **Open cue sheet**. Edit caption and hashtags (they save by themselves), **Copy caption + hashtags**, then post. **Reset caption** asks first. |

## New reel

- **Blank: write it here** — only the **Title** is needed (if another reel already has it, a yellow line says so) (press **Create reel** with an empty title and it asks you
  to type one first). **Reel type**
  picks the house rules and offers its characters first; **Video style** is the pace and mood of the video (the reel
  type sets it for you). **Language**: Hinglish, Hindi or English. Reel types made in two languages (Chanakya
  motivation) also offer "Hindi + English (2 reels)": it makes two reels, one per language, and the button then says
  **Create 2 reels**.
- **From AI: paste a pack** — Step 1 **Copy the prompt** (Full is best; Short is for a chat that will not take a long
  message), Step 2 paste the AI's answer and press **Check the pack** (or upload a pack .zip), Step 3 read the check
  and press **Create the reel**. Under the result, chips name each new character with the voice the app picked for it ("New character: Station Wali (voice: Jahnavi · professional)"; you can pick another in step 2 before locking) and **New place**, and
  **Pictures to add · N** with one line on adding them later from the Story card. When the check finds nothing to fix, Step 2 turns green ("Done") and Step 3 says
  nothing else is needed. When it finds errors, **Copy the fix request for the AI**, send it to the same chat, and
  paste the AI's fixed answer into Step 2. **Start over with another answer** forgets the pack.

## Good to know

- Buttons say what they do ("verb + thing"). Hover any button or the (?) next to a box for a one-line explanation.
- Anything that throws work away asks first: Delete this reel, Unlock voice, Redo all lines, Reset caption, Delete
  sound (a deleted sound can be restored for 30 days: Sounds > Library > Deleted sounds).
- Lines are called **Line 1, Line 2 ...** (only spoken shots) and shots **Shot 1, Shot 2 ...** (every camera view),
  always with the character's name (Sharma Sir, not `sir`). The file names like `01_bunty` only matter for a .zip of
  takes; Upload a take lists them.
- **Clean** means one thing: step 4 **Clean & voice** removes room noise from your takes. The video with covered
  words is the **beeped** video.
- If something the studio needs is missing, a red **Fix setup** card appears at the top: press **Fix setup**.
- If the page says "Engine room not running", restart `./run.sh`.
- The page fits a 1280 x 800 screen; nothing is hidden off to the side.

More detail: the README (each step), [`SOUNDS.md`](SOUNDS.md) (My sounds), [`CAST_SPEC.md`](CAST_SPEC.md) (voices),
[`PROPS_AND_ACTIONS.md`](PROPS_AND_ACTIONS.md) (every thing, screen and action, the same list as Props & screens).
