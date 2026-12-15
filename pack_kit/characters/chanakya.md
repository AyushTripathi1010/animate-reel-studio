# Chanakya (`chanakya`)

Status: planned for engine stage G15. Use the id `chanakya` in reels; do not define this character in a pack. Until then the Studio draws a temporary look.

- role: Acharya (teacher)
- tags: chanakya_motivation
- kind: human
- age: old
- gender: male
- personality: Calm, stern teacher; slow deliberate gestures.

## Look (temporary look until the engine stage; the real design is in the design notes)
- height: 0.95
- build: slim
- skin: b0703f
- face: shape long
- hair: bald, color #472214
- top: kurta, color #e3731e
- bottom: pyjama, color #fdaf30
- shoes: sandals, color #6b3a1f
- accessories: tilak, necklace #6b3a1f, earrings
- planned parts: shikha (hair), dhoti (bottoms), angavastram (tops), khadau (shoes), tripundra (accessories), rudraksha (accessories), janeu (accessories)

## Voice
- picked in the Studio's Voices card (one voice for both twins); never a celebrity or actor voice

## Emotions and poses
- emotions (planned, G15): calm, gentle-smile, smile, knowing-smirk, stern, meditative; until then: calm -> idle, gentle-smile -> happy, smile -> happy, knowing-smirk -> smug, stern -> determined, meditative -> idle
- poses (planned, G15): standing-scroll, reading-scroll, seated-stone, padmasana (default: standing-scroll)
- also allowed today: every catalog emotion and gesture
- default held prop: scroll (planned, G15; drawn as paper until then). Each reel gives the scroll its own text: `held: {item: scroll, text: {hindi: [...], english: [...]}}`

## Reference image
- characters/design/chanakya_ref.png

<!-- design notes (from characters/design/chanakya.md) -->
## Design notes

One design file per character lives in `characters/design/<id>.md`; this is Chanakya's. Reference image: `characters/design/chanakya_ref.png` (same as `lab/chanakya_ref/Chankya.png`).

Reference: `chanakya_ref.png` (user-supplied, ChatGPT-generated, 2026-12-15). It shows a full-body front view on the left and a face close-up on the right.

**Where the image and the G15 task text differ, the image wins.** Use it for design elements, proportions and colours. Do not try to match the face to any real actor.

### What the image shows (match these)
- **Head:** fully shaved and smooth. Clean-shaven face, no beard or moustache.
- **Shikha:** long, dark-brown, wavy hair growing from the back of the crown. It falls behind the head and over the left shoulder down to mid-chest. Animate it with a gentle sway.
- **Tilak:** a *tripundra*, which is three horizontal white or cream lines across the forehead. A **red vertical flame-shaped mark** (urdhva) sits over the centre line. This replaces the "red bindu" in the task text.
- **Face:** stern, intense and intelligent.
  - Thick dark eyebrows angled down toward the nose.
  - Deep-set brown eyes and a straight, strong nose.
  - Defined cheekbones and a firm closed mouth.
  - Light nasolabial lines and a lean face.
  - Age reads as 40s.
- **Ears:** gold hoop earrings in both ears.
- **Jewellery:** a rudraksha mala of large brown beads around the neck, down to mid-chest. Rudraksha bands around both upper arms, and rudraksha bracelets on both wrists.
- **Body:** tall, lean and athletic, with realistic adult proportions (about 7.5 heads tall). The torso is bare on his right side.
- **Angavastram:** saffron-orange, draped diagonally from the left shoulder across the chest to the right hip. It has a dark-red border stripe, and the free end hangs down on the left side to about the knee.
- **Dhoti:** golden-yellow, ankle length, with front pleats and a dark-red border at the hem.
- **Feet:** brown leather toe-ring sandals. This replaces "khadau".
- **No janeu is visible.** If you add a thin sacred thread under the angavastram, keep it subtle; it is optional.
- **Default pose:** standing, left hand on hip, right arm relaxed at his side, weight on one leg.

### Colours
Measure the exact hex values from the image yourself; the values below were sampled by hand and may be off.

| Part | Approximate colour |
|---|---|
| Angavastram | #e3731e |
| Dhoti | #fdaf30 |
| Dhoti border | #ae2c19 |
| Hair | #472214 |
| Rudraksha | #662e16 |
| Sheet background | #f9eddc |

Skin is a warm medium-brown; take it from the cheek area of the close-up.

### Style translation (required)
The image is a painted illustration with soft shading. The engine's rule is **2D flat**: flat fills and flat cel-shadow shapes, no gradients or airbrushing.
- Keep the *design*: proportions, costume, colours and facial structure.
- Re-draw it in flat shapes at the "detail: high" tier.
- Render the drape folds as 2–3 flat tone bands, not painted folds.

He must look dignified and real, not cartoonish. He also has to be riggable for the following:
- blink
- 8+ mouth shapes
- smile and smirk
- stern and eyes-closed expressions
- standing, seated on a stone, padmasana with mudras, and reading a scroll
- hand contact with the scroll

### Model sheet to produce
Front, three-quarter and side views, plus the expression sheet and the mouth sheet. Show them next to `chanakya_ref.png` for the verifier.

### Expressions he needs (scripts choose them per line)
- **Calm:** the neutral teaching face. Relaxed brows, steady eyes, mouth closed.
- **Gentle smile:** a small closed-mouth smile, warm eyes. The lower lids lift slightly.
- **Smile:** a fuller smile, with the teeth just visible.
- **Knowing smirk:** one corner of the mouth up, one brow slightly raised.
- **Stern:** the default look in the reference. Brows down, firm mouth.
- **Meditative:** eyes fully closed, smooth and relaxed brows, a faint serene smile, slow breathing visible in the chest and shoulders. Use it in padmasana or seated on the stone, and it must also work while speaking softly.

The mouth must stay realistic in every expression: at least 8 mouth shapes with lips, teeth and tongue, driven by the voice.

### Scroll (default prop)
- He holds a scroll in his hand by default when teaching or standing. He can open it (unroll with both hands, with hand contact) and read from it.
- **The text on the scroll is NOT fixed.** It comes from each reel's data: the shloka, quote or "thought of the day" of that episode. It changes every episode.
- **Twin reels:** every Chanakya topic is made twice, as a Hindi reel and an English reel with the same shots and timing.
  - The scroll text is given per language, for example `held: {item: scroll, text: {hindi: [...], english: [...]}}`.
  - The Hindi reel shows Devanagari, shaped correctly with all conjuncts and matras.
  - The English reel shows English. It may keep the Sanskrit original as a first line when the script asks for it.
  - A plain list means the same text in both reels.
- **Legibility:** at reel size, at least 56 px text height, inside the safe zone. Use a calligraphic but clear font, and wrap long text onto more lines. The reveal is animated, either line by line or as the scroll unrolls.
<!-- end design notes -->
