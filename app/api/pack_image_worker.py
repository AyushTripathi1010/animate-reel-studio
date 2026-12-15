"""Decode and re-encode ONE untrusted image (reel pack v3, docs/PACK_V3_SPEC.md 6.6 / 11.8).

Run only as a separate process with a timeout (app/api/pack_images.py):
    python -I pack_image_worker.py <mode> <src> <dest> <role> <chroma hex>
mode: process | probe. Prints one JSON line. Imports nothing from the app; only Pillow.
"""
import json
import sys
import warnings


def limits():
    try:
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (30, 30))
        try:
            resource.setrlimit(resource.RLIMIT_AS, (3 << 30, 3 << 30))
        except (ValueError, OSError):
            pass
    except Exception:  # noqa: BLE001
        pass


MAX_SIDE = 4096
MAX_PIXELS = 16_777_216
MAX_BYTES = 20 * 1024 * 1024


def sniff(head: bytes):
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if head.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "WEBP"
    return None


def out(**kw):
    print(json.dumps(kw))
    sys.exit(0)


def main():
    mode, src, dest, role, chroma = sys.argv[1:6]
    limits()
    import PIL
    from PIL import Image, ImageFile, ImageOps
    if tuple(int(x) for x in PIL.__version__.split(".")[:3] if x.isdigit()) < (10, 0, 1):
        out(ok=False, error="Pillow 10.0.1 or newer is required to read images")
    ImageFile.LOAD_TRUNCATED_IMAGES = False
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    warnings.simplefilter("error", Image.DecompressionBombWarning)
    with open(src, "rb") as f:
        blob = f.read(MAX_BYTES + 1)
    if len(blob) > MAX_BYTES:
        out(ok=False, error="larger than 20 MB")
    fmt = sniff(blob[:16])
    if fmt is None:
        out(ok=False, error="not a PNG, JPEG or WebP image (SVG, GIF, TIFF, HEIC are refused)")
    import io
    try:
        im = Image.open(io.BytesIO(blob), formats=[fmt])
        w, h = im.size
        if w > MAX_SIDE or h > MAX_SIDE or w * h > MAX_PIXELS:
            out(ok=False, error=f"{w}x{h} is too large (max {MAX_SIDE} px a side, 16.7 MP)")
        if getattr(im, "is_animated", False) or getattr(im, "n_frames", 1) > 1:
            out(ok=False, error="animated images are refused")
        im.load()
    except Exception as e:  # noqa: BLE001
        out(ok=False, error=f"cannot decode: {type(e).__name__}")
    fixes, warns = [], []
    try:
        im = ImageOps.exif_transpose(im)
    except Exception:  # noqa: BLE001
        pass
    has_alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
    im = im.convert("RGBA") if has_alpha else im.convert("RGB")
    key = tuple(int(chroma[i:i + 2], 16) for i in (0, 2, 4)) if len(chroma) == 6 else (0, 255, 0)
    if has_alpha:
        a = im.getchannel("A")
        lo, _hi = a.getextrema()
        has_alpha = lo < 250
    border_chroma = False
    rgb = im.convert("RGB")
    W, H = rgb.size
    px = rgb.load()
    samples = [px[x, 0] for x in range(0, W, max(1, W // 40))] + [px[x, H - 1] for x in range(0, W, max(1, W // 40))]
    samples += [px[0, y] for y in range(0, H, max(1, H // 40))] + [px[W - 1, y] for y in range(0, H, max(1, H // 40))]
    for cand in ((0, 255, 0), (255, 0, 255)):
        near = sum(1 for p in samples if sum((p[i] - cand[i]) ** 2 for i in range(3)) <= 60 * 60)
        if near >= len(samples) * 0.4:
            border_chroma = True
            if cand != key and role in ("mg", "fg", "prop"):
                key = cand
    if mode == "probe":
        out(ok=True, w=W, h=H, alpha=bool(has_alpha), chroma_border=border_chroma, format=fmt)
    if role == "bg":
        im = im.convert("RGB")
        r = W / H
        if not 0.5 <= r <= 0.8:
            nw = min(W, int(H * 0.5625)) if r > 0.8 else W
            nh = H if r > 0.8 else min(H, int(W / 0.5625))
            left, top = (W - nw) // 2, (H - nh) // 2
            im = im.crop((left, top, left + nw, top + nh))
            fixes.append(f"cropped from {W}x{H} to {nw}x{nh} (portrait)")
    elif role in ("mg", "fg", "prop"):
        if not has_alpha:
            import numpy as np
            arr = np.asarray(im.convert("RGBA")).copy()
            d2 = ((arr[..., :3].astype(np.int32) - np.array(key, np.int32)) ** 2).sum(axis=2)
            mask = d2 <= 60 * 60
            keyed = int(mask.sum())
            if keyed < 0.01 * mask.size:
                out(ok=False, error="no transparency and no flat chroma background to key out "
                                    f"(use pure #{''.join(f'{c:02x}' for c in key)} or a transparent PNG)")
            arr[mask] = 0
            im = Image.fromarray(arr, "RGBA")
            fixes.append(f"background #{''.join(f'{c:02x}' for c in key)} keyed out")
    elif role == "ref":
        im = im.convert("RGB")
        if max(im.size) > 2048:
            im.thumbnail((2048, 2048))
    w2, h2 = im.size
    if role in ("bg", "mg", "fg") and min(w2, h2) < 720:
        s = 1080 / min(w2, h2)
        im = im.resize((round(w2 * s), round(h2 * s)), Image.LANCZOS)
        warns.append(f"small image ({w2}x{h2}) upscaled; 1152x2048 is recommended")
    clean = Image.frombytes(im.mode, im.size, im.tobytes())     # pixels only: no EXIF, ICC, text chunks
    clean.save(dest, format="PNG")
    prev = clean.copy()
    prev.thumbnail((256, 256))
    prev.save(dest[:-4] + "_preview.png", format="PNG")
    out(ok=True, w=clean.size[0], h=clean.size[1], alpha=clean.mode == "RGBA", fixes=fixes, warnings=warns,
        format=fmt)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        print(json.dumps({"ok": False, "error": f"{type(e).__name__}"}))
