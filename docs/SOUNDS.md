# My sounds

My sounds is your own library of sound effects. You add a sound once, by uploading a file or by recording it, and
then use it in any reel. Everything stays on this Mac. These notes are a practical guide, not legal advice.

Open it with **Sounds** in the top bar (the whole library), or from step 5 **Sounds** on the page: **Add sounds to
this reel** (the sounds of the open reel) or **Upload or record a sound**.

## Adding sounds

### Upload (Add sounds > Upload)

* **Any format works**: WAV, AIFF, FLAC, MP3, M4A/AAC, ALAC, Opus, Ogg, WebM, CAF, WMA, AMR, 3GP and others. A
  **video** (MP4, MOV, MKV, WebM ...) also works: only its sound is kept. A **zip** of sounds is unpacked (nested
  zips are skipped).
* Up to 50 files at once, 500 MB each. A zip may hold 300 files (1 GB unpacked).
* For a long video, write **Start at (mm:ss)**: the 10 minutes from that point are read. A time after the end of the
  file is refused in plain words ("Start at 12.0 s is after the end of this sound (8.4 s)"). Trim to the exact moment in
  the next step.
* Each file becomes a **draft**. A draft that is already in My sounds says "Already in My sounds as ...": press
  **Skip this file** or **Keep both sounds**. Drafts that you do not save are deleted after 48 hours.
* Files are only ever decoded by ffmpeg, without network access and with time and size limits. Nothing in an upload
  is ever run.

### Record (Add sounds > Record)

The recorder captures a sound from any microphone. Typical use: you hear a sound you like on your phone (a reel, a
voice note, a video). Play it on the phone near the Mac and record it here.

1. Press **Start recording**. The first time, Chrome asks for the microphone. Allow it for 127.0.0.1. If it was blocked, click
   the icon at the left of the address bar, allow the microphone, and try again.
2. Pick the microphone in the list if the Mac has several.
3. After the 3-2-1 countdown, play the sound. Watch the meter: green and amber are good. **CLIP** in red means it was
   too loud: turn the phone down and press **Record again**. "Too quiet" means: bring the phone closer or turn it up.
4. Press **Stop recording** (it stops by itself after 30 s), listen, then **Use this take** (or **Record again**).

The recorder switches off the browser's echo cancellation, noise suppression and automatic gain, which would chop
sound effects. It records at 48 kHz. Under the meter it shows the settings the browser actually used. If it says
"Your browser kept its voice processing on", use Chrome.

**Tips for recording from a phone speaker**

* Hold the phone 20-30 cm from the Mac's microphone (on a MacBook, near the keyboard's top left), speaker facing it.
* Phone volume high but not distorted (about 70-80 %). Turn it down if the meter shows CLIP.
* A quiet room: fans, AC and traffic end up in the sound.
* On a Mac, open Control Center > **Mic Mode** while recording and pick **Standard**, not "Voice Isolation" or
  "Wide Spectrum": Voice Isolation removes everything that is not a voice.
* After recording, try **Noise reduction: Light**. It removes the steady hiss of the room and the phone.
* A phone speaker has no bass and the room adds echo. When you have the original file (a voice memo, a screen
  recording), upload it instead: it sounds better than a speaker recording.

If the recorder does not load, start the app with `REEL_SOUND_RECORDER=basic` to use Streamlit's simple recorder (the
browser may then clean up the sound).

## Editing and saving

**Edit & save** on a draft opens the editor:

* **Trim**: the waveform shows the kept part in pink. The trim starts where the app found the sound (silence cut at
  both ends). **Auto trim** cuts the silence again after noise reduction. A steady sound (a fan hum, rain, a crowd)
  has no quiet start or end, so nothing is cut: the note says "Steady sound", not "Very short".
* **Fade in / Fade out** (ms): blank = automatic for the category (short fades for hits, longer for beds).
* **Volume**: on top of the automatic level. Every sound is brought to the loudness of its category (a hit is
  louder than a whoosh, ambience is a quiet bed), so sounds from different sources match.
* **Noise reduction**: Off, Light or Strong. Light for phone-speaker recordings; Strong only for very noisy ones (it
  can make the sound watery).
* **Speech cleanup (AI)**: only for spoken meme lines. It removes everything that is not speech. It needs the voice
  cleaner (Setup: Svara environment) and runs on the GPU queue; then turn on **Use cleaned version**.
* **Preview the edit** plays the sound exactly as it will be saved, with its loudness and any warning.
* **Name and tags**: name (a new upload gets a name no other sound or waiting upload has: "Sound 6", "Fahh 2"), category, tags (type new ones), genres (empty = all genres), a one-line description, and
  "has a voice in it".

The original is kept, so **Edit sound** in the library can trim or clean it again later.

## Where is it from? (this decides if it goes into your videos)

| Origin | In the video? |
|---|---|
| **My own recording** (you made the sound: a slap, a chappal, your own voice) | Yes |
| **Free sound library** with a licence that allows monetized videos (CC0, CC BY, Pixabay, Mixkit, Sonniss GDC, Kenney, BigSoundBank, ZapSplat) | Yes. CC BY and ZapSplat need a credit line (see Credits) |
| **Free sound library** with a licence that does not (CC BY-NC, CC BY-SA, Sampling+, BBC, YouTube Audio Library, Meta Sound Collection) | No: **Cue only** |
| **Copied from a video, film or someone's reel** (also a phone recording of one) | No: **Cue only** |

**Cue only** means the sound is never mixed into the MP4. When a reel uses it, the render lowers the music and
ambience at that moment and writes a **cue sheet**: the exact time and the nearest line. You then add the sound in
Instagram's or YouTube's editor, from their licensed sound library. This keeps your channel safe from copyright
claims and muted videos.

**Rights override.** If you really have the rights (the creator gave you written permission, or you bought a
licence), tick **I have the rights to use this sound in my videos** and write who gave the permission or where you
bought it (at least 5 characters). The sound is then mixed into the video like your own. The note and the date are
kept and shown as **Rights noted**. This is your responsibility.

**Famous meme and film sounds**: do not bake them into the video, even if a free site re-uploaded them. Record your own
version instead (your voice, the voice converter, a prop), or keep the original as Cue only.

## Using a sound in a reel

* **From the library**: a sound's **Add to reel** menu picks the shot (`03 · Pappu: "Arre yaar..."`), the time (**At**,
  seconds from the start of the shot; a negative number counts from the end) and the volume.
* **This reel** (step 5: **Add sounds to this reel**) lists every shot with its sounds: change At or Volume and press the
  check mark, remove a sound with the cross, or press **Add sound** to pick one from the library for that shot.
* **In the YAML** (any format):

  ```yaml
  sfx:
    - {sound: chappal-hit, at: 1.2, gain_db: -3}   # a My sounds id
    - {sound: builtin.horror.creak, at: -0.5}      # a built-in sound of any genre
    - {name: thud, at: 0.0}                        # a sound of the reel's own genre (as before)
  ```

  `gain_db` changes the loudness in dB (-40..+20). An unknown id is an error that names the nearest ids; the app's
  add-sound route answers an unknown id with "Did you mean 'chappal-hit' (Chappal hit)?".
* **In packs** (written by an AI): `pack_kit/CATALOG.md` lists your sounds under "My sounds" (only sounds that go into
  the video and have **Show in AI catalog** on). Regenerate it with `app-env/bin/python tools/export_catalog.py`. A
  misspelled id is corrected to the nearest one; a pack never adds sounds to the library.

Built-in sounds (the genre presets' sounds) appear in the library too, marked **Built-in**. They cannot be edited.

## After the render: cues and credits

* `videos/<reel>/<variant>.cues.txt`: one line per Cue only sound: time (mm:ss.d), the sound, where it came from, the
  nearest line. The Video card shows "N copied sounds to add in the Instagram or YouTube editor" and a **Cue sheet**
  button (the Post card repeats the warning with **Open cue sheet**): it opens every line in full (long lines wrap),
  with "Shot 4" and the character's name instead of file ids, a copy icon and **Download cue sheet (.txt)**.
* `videos/<reel>/<variant>.credits.txt`: the credit lines for CC BY and ZapSplat sounds. Paste them into the
  description. They are in the same **Cue sheet** window (or **Sound credits** when there are no cues), with
  **Download credits (.txt)**.

## Deleting and restoring

**Delete sound** moves a sound to `sounds/trash/` for 30 days. A sound that is used in reels shows where ("Used in: reel A
(shots 3, 7)"): after **Delete anyway** those reels wait (their next steps and their video) until you restore it or
take it out of them. Their Story card then keeps the title and lines, says "This reel uses a sound you deleted", and
shows the sound with **Restore sound** (the main button) and **Remove it from this reel**; the Next strip says
"Restore the deleted sound Chappal hit". After 30 days only **Remove it from this reel** is left
(`POST /api/episodes/<reel>/sounds/<id>/remove`). **Deleted sounds** at the bottom of Sounds > Library lists every deleted sound with
the days left and **Restore sound**; Sounds > This reel shows **Restore sound** next to a missing sound too. The API:
`GET /api/sounds/trash`, `POST /api/sounds/<id>/restore`.

## Where the files live (back them up)

```
sounds/index.json        the library (a copy is kept as index.json.bak)
sounds/files/<id>.wav    the edited sound (48 kHz mono, 24-bit) the render uses
sounds/source/<id>.wav   the original, for re-editing
sounds/trash/<id>-<time>/ deleted sounds (30 days): entry.json, files/<id>.wav and source/<id>.wav
```

Restore puts back both the edited sound and its original, so **Edit sound** still works after a restore. (Before
this fix both files went to the same name in the trash and the original was lost; such a restored sound says "The
original of this sound is missing" on Edit sound. Upload it again to edit it.)

`sounds/` is your data: it is never committed to git. Back it up with the rest of your projects (for example copy the
folder to an external drive or a cloud folder).

## Licence quick list (research of 2026-12-15)

| Source | Use in monetized reels | Credit |
|---|---|---|
| Your own recordings | Yes | No |
| Freesound CC0 | Yes (download by hand) | No |
| Freesound CC BY | Yes | Yes: "'Title' by Author (link), CC BY 4.0, edited" |
| Pixabay sound effects | Yes (pick by hand, keep private, skip film/TV/song rips) | No |
| Mixkit | Yes (pick by hand, keep private) | No |
| Sonniss GDC bundles | Yes (keep private) | No |
| Kenney, BigSoundBank | Yes (CC0) | No |
| ZapSplat (free plan) | Yes | Yes: "ZapSplat" |
| Freesound CC BY-NC, Sampling+, CC BY-SA, BBC Sound Effects, YouTube Audio Library, Meta Sound Collection, soundboard sites (MyInstants), any clip from a film, TV show, song or another creator | No: Cue only | - |
