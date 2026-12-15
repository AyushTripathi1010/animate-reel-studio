# Image guide (location layers)

A pack location may have one image per layer. Images are optional: without them the location is drawn from its
pieces (stand-in pieces stay under an image layer while its slot is empty).

| Layer | What it shows | Format |
|---|---|---|
| `bg` | the full background plate: walls, sky, far objects, empty floor in the middle | opaque, portrait 1152x2048 |
| `mg` | objects at the characters' depth (benches, tables) on flat `#00FF00` green | 1152x2048, keyed |
| `fg` | objects close to the camera (pillar, plant, desk edge) on flat `#00FF00` green | 1152x2048, keyed |

- Use flat `#FF00FF` magenta instead of green when the layer has plants, leaves or anything green.
- All layers of one location: same size, same flat 2D vector style, same palette (the pack's `palette` hex values).
- Never people, characters, animals, text, letters, logos, watermarks or borders. Characters are drawn by the Studio.
- No gradients, no texture, no photos, no 3D renders.

Prompt template (fill the brackets):

> Flat 2D vector illustration, [layer role] for a vertical 9:16 animated cartoon reel. [Place, time, three to five
> objects]. [Light]. Eye-level camera, horizon at about 44% from the top, floor visible in the bottom 35%, open empty
> floor in the middle for characters. Limited palette of [hex list]: flat colour shapes, simple flat shadow shapes,
> no gradients, no texture, no photo, no 3D render. No people, no animals, no characters, no text, no letters, no
> logos, no watermark, no border. Portrait 1152x2048.

In the chat: the AI prints `IMAGE <location>/<layer>: <prompt>` lines after the pack and makes one image per message
when you write "next image".

In the Studio: put images in the pack zip as `images/<location>/<layer>.png` (or `.jpg` / `.webp`), or drop them on
the Story card's Pack pictures window (From the pack > Add pack pictures) later. Several images dropped at once fill the empty slots in order: opaque images go to
`bg`, images with transparency or a green / magenta border go to `mg` / `fg`. Every image is decoded in a separate
process, checked (size, pixels, single frame), re-encoded as PNG without metadata, and keyed if needed.
