"""G9 test helper: an image-backed location (three original procedural PNG layers, like an AI image pack would
deliver) written into a folder: <dir>/locations/lake_dusk.yaml + <dir>/assets/locations/lake_dusk/{bg,mg,fg}.png.

bg: an opaque painterly plate with gradients and noise (the engine must snap it flat); mg: real transparency (a
jetty, a boat, two trees); fg: reeds on a pure green chroma background (keyed out by the engine)."""
from pathlib import Path

import numpy as np

YAML = """location: 1
id: lake_dusk
name: Lake at dusk (image layers)
tags: [outdoor, nature, lake, dusk, romance]
fallback: park
light: {time: dusk, dir: upper-right, rim: "ffd6a0"}
palette: {sky: "f2a679", wall: "c98a7a", floor: "5a6e8a", accent: "ffd27a", dark: "2a2438", foliage: "3e5a4a"}
set: {extent: [-360, 1080], stand_y: 960, horizon_y: 600}
layers:
  bg: {haze: 0.15, image: {file: bg.png}}
  mg: {image: {file: mg.png}}
  fg: {blur: 9, image: {file: fg.png, chroma: "00ff00"}}
life:
  - {type: birds, count: 6}
  - {type: fireflies, count: 10}
must_show: []
"""


def _noise(rng, h, w, amp):
    return rng.normal(0, amp, (h, w, 1))


def make_image_location(root, size=(720, 1280)):
    """Write the YAML and the three layers under `root`; -> the asset folder."""
    from PIL import Image, ImageDraw
    root = Path(root)
    (root / "locations").mkdir(parents=True, exist_ok=True)
    adir = root / "assets" / "locations" / "lake_dusk"
    adir.mkdir(parents=True, exist_ok=True)
    (root / "locations" / "lake_dusk.yaml").write_text(YAML)
    w, h = size
    rng = np.random.default_rng(3)
    # bg: gradient sky, sun, two hill bands, the lake with ripples (gradients + noise on purpose)
    y = np.linspace(0, 1, h)[:, None, None]
    sky = (1 - y) * np.array([250, 196, 140]) + y * np.array([226, 120, 110])
    img = np.broadcast_to(sky, (h, w, 3)).copy()
    im = Image.fromarray(np.clip(img + _noise(rng, h, w, 6), 0, 255).astype(np.uint8))
    d = ImageDraw.Draw(im)
    d.ellipse([w * .55, h * .30, w * .80, h * .30 + w * .25], fill=(255, 226, 150))
    d.polygon([(0, h * .52), (w * .3, h * .40), (w * .62, h * .50), (w, h * .42), (w, h * .62), (0, h * .62)],
              fill=(150, 104, 120))
    d.polygon([(0, h * .58), (w * .45, h * .50), (w, h * .58), (w, h * .66), (0, h * .66)], fill=(108, 84, 110))
    d.rectangle([0, h * .64, w, h], fill=(92, 112, 150))
    for k in range(40):
        yy = h * .66 + rng.random() * h * .3
        xx = rng.random() * w
        d.line([(xx, yy), (xx + 30 + rng.random() * 50, yy)], fill=(140, 150, 180), width=3)
    im.save(adir / "bg.png")
    # mg: transparent; a jetty from the right, a little boat, two trees on the left bank
    mg = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(mg)
    d.polygon([(w * .55, h * .74), (w, h * .70), (w, h * .80), (w * .55, h * .78)], fill=(120, 78, 52, 255))
    for k in range(5):
        x = w * (.6 + k * .09)
        d.rectangle([x, h * .75, x + 8, h * .84], fill=(90, 58, 40, 255))
    d.polygon([(w * .18, h * .78), (w * .40, h * .78), (w * .36, h * .82), (w * .22, h * .82)], fill=(170, 60, 50, 255))
    for x, s in ((w * .06, 1.0), (w * .2, .8)):
        d.rectangle([x - 8 * s, h * .52, x + 8 * s, h * .70], fill=(70, 50, 40, 255))
        d.ellipse([x - 70 * s, h * .40, x + 70 * s, h * .58], fill=(60, 96, 76, 255))
    mg.save(adir / "mg.png")
    # fg: reeds at both bottom corners on a pure chroma green ground
    fg = Image.new("RGB", (w, h), (0, 255, 0))
    d = ImageDraw.Draw(fg)
    for cx in (0, w):
        d.ellipse([cx - w * .28, h * .88, cx + w * .28, h * 1.1], fill=(34, 60, 46))     # a dark bank in each corner
    for k in range(24):
        side = k % 2
        x = (rng.random() * w * .24) if side == 0 else (w - rng.random() * w * .24)
        top = h * (.74 + rng.random() * .12)
        d.polygon([(x - 12, h), (x + 12, h), (x + 2 + (rng.random() - .5) * 40, top)], fill=(40, 70, 52))
        d.ellipse([x - 8, top - 30, x + 8, top + 6], fill=(110, 70, 40))
    fg.save(adir / "fg.png")
    return adir
