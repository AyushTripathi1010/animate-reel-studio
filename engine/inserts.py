"""Data inserts for format-2 shots (G12, docs/REPO_EVAL.md plan 3): bar chart, count-up number, scale comparison,
timeline. A shot's `insert:` block is drawn as a graphic panel inside the platform safe box, over the scene.

    insert:
      kind: bar_chart            # bar_chart | count_up | scale_compare | timeline
      title: "भारत की जनसंख्या"
      box: top                   # top | middle | bottom | full | [x0, y0, x1, y1] (design px, kept in the safe box)
      start: 0.1s                # time specs, default the whole shot
      bars: [{label: "1951", value: 36}, {label: "2011", value: 121}]
      unit: " cr"

Two renderers, same timing and layout:
* manim (pinned 0.22.x in its own venv tools/manim/.venv, `bash setup.sh manim`): baked once per render into a
  transparent PNG sequence of exactly n frames, cached under <root>/.cache/inserts/<key>/;
* native: the same templates drawn with pycairo per frame (always available; used for previews, when Manim is not
  installed, when its bake fails, or with `renderer: native`). The app never needs Manim.
"""
import hashlib
import json
import math
import os
import subprocess
import tempfile
from collections import OrderedDict
from pathlib import Path

import cairo

from . import ROOT, W, H
from .anim import tsec
from .flat import INK, src, darker, lighter, rrect_path, ell_path, fill_ink, line, mix

KINDS = ["bar_chart", "count_up", "scale_compare", "timeline"]
BOXES = ["top", "middle", "bottom", "full"]
RENDERERS = ["auto", "manim", "native"]
INSERT_KEYS = {"kind", "title", "box", "start", "end", "renderer", "palette", "card", "font", "bars", "unit", "max",
               "decimals", "grouping", "from", "to", "prefix", "suffix", "label", "items", "shape", "caption",
               "events", "notes", "source", "land"}
VERSION = 1
MANIM_PIN = "0.22"
FONT = "Kohinoor Devanagari"
SAFE = (65 / 1080 * W, 269 / 1920 * H, 950 / 1080 * W, 1248 / 1920 * H)     # design-space platform safe box
PAD = 6.0


# ------------------------------------------------------------------ layout and timing
def box_of(spec):
    """-> (x0, y0, x1, y1) design px, always inside the safe box."""
    x0, y0, x1, y1 = SAFE[0] + PAD, SAFE[1] + PAD, SAFE[2] - PAD, SAFE[3] - PAD
    b = spec.get("box", "top")
    # S17: text >= 56 px; a scale comparison with a caption has four text rows plus its shapes: a taller card
    hh = (y1 - y0) * (.70 if spec.get("kind") == "scale_compare" and spec.get("caption") else .52)
    if b == "full":
        return (x0, y0, x1, y1)
    if b == "middle":
        m = (y0 + y1) / 2
        return (x0, m - hh / 2, x1, m + hh / 2)
    if b == "bottom":
        return (x0, y1 - hh, x1, y1)
    if isinstance(b, (list, tuple)) and len(b) == 4:
        try:
            a = [float(v) for v in b]
        except (TypeError, ValueError):
            a = None
        if a is not None:
            bx0, by0 = max(x0, min(a[0], a[2])), max(y0, min(a[1], a[3]))
            bx1, by1 = min(x1, max(a[0], a[2])), min(y1, max(a[1], a[3]))
            if bx1 - bx0 >= 80 and by1 - by0 >= 60:
                return (bx0, by0, bx1, by1)
    return (x0, y0, x1, y0 + hh)


GAP = 14.0


def free_region(S, spec):
    """The framing safe region S (x0, y0, x1, y1) minus the insert card: a card at the top pushes faces below it,
    one at the bottom keeps them above it. A middle / full card leaves S as is (the gate reports any overlap)."""
    if not isinstance(spec, dict) or spec.get("kind") not in KINDS:
        return S
    b = box_of(spec)
    x0, y0, x1, y1 = S
    top_room, bot_room = (y1 - (b[3] + GAP)), ((b[1] - GAP) - y0)
    if b[1] - y0 <= 40 and top_room >= (y1 - y0) * .2:      # S17: a tall card still leaves a face row
        return (x0, b[3] + GAP, x1, y1)
    if y1 - b[3] <= 40 and bot_room >= (y1 - y0) * .2:
        return (x0, y0, x1, b[1] - GAP)
    return S


def window(spec, d, fps):
    """-> (f0, n): first frame of the insert in the shot and its frame count (frames f0 .. f0+n-1)."""
    nf = max(1, int(round(d * fps)))
    try:
        t0 = tsec(spec.get("start"), d) if spec.get("start") is not None else 0.0
        t1 = tsec(spec.get("end"), d) if spec.get("end") is not None else d
    except (TypeError, ValueError):
        t0, t1 = 0.0, d
    f0 = max(0, min(nf - 1, int(math.ceil(t0 * fps - 1e-6))))
    f1 = max(f0 + 1, min(nf, int(math.ceil(t1 * fps - 1e-6))))
    return f0, f1 - f0


def text_sizes(box):
    """Em heights (design px) of every text role for a card of this size. Shared by both renderers: the Manim job
    gets them in output px. At 1080 wide a design px is 1.5 output px (title 69 px, labels 48 px)."""
    h = box[3] - box[1]
    ts = {"title": min(48.0, h * .12), "label": min(32.0, h * .085), "value": min(34.0, h * .09),
          "number": min(104.0, h * .3), "sub": min(36.0, h * .095), "caption": min(38.0, h * .1),
          "year": min(40.0, h * .105), "text": min(31.0, h * .085)}
    # S17: readable text is at least 56 output px (font size = 0.8 em; 1 design px = 1.5 output px at 1080 wide)
    return {k: max(MIN_EM, v) for k, v in ts.items()}


MIN_EM = 56.0 / 1.5 / 0.8 + 0.05     # 46.72 design px em box -> 56.06 px font size


def n_items(spec):
    k = spec.get("kind")
    return len(spec.get({"bar_chart": "bars", "scale_compare": "items", "timeline": "events"}.get(k, "x")) or [])


def beats(spec, n):
    """Frame counts of the template's phases (they sum to n). Shared by both renderers."""
    k = spec.get("kind")
    land = spec.get("land")
    if k == "count_up" and isinstance(land, int) and not isinstance(land, bool) and land > 0:
        # B2 hook mode: the title is on screen from the first frame (a one-frame title phase), the number counts from
        # the second and lands on its final value `land` frames in, pops over 4 frames and holds
        bt = min(1, n)
        bc = min(land, n - bt)
        bp = min(4, n - bt - bc)
        return [bt, bc, bp, n - bt - bc - bp]
    t = .16 if spec.get("title") else .06
    m = max(1, n_items(spec))
    if k == "bar_chart":
        fr = [t, .1, .4, .08]
    elif k == "count_up":
        fr = [t, .5, .1]
    elif k == "scale_compare":
        fr = [t] + [.5 / m] * m + [.12]
    else:                                   # timeline
        fr = [t, .12] + [.54 / m] * m
    out, acc, prev = [], 0.0, 0
    for f in fr:
        acc += f
        e = min(n, int(round(acc * n)))
        out.append(e - prev)
        prev = e
    out.append(n - prev)
    return out


def palette(spec, preset):
    dr = (preset or {}).get("direction") if isinstance((preset or {}).get("direction"), dict) else {}
    mp = dr.get("mood_palette") or {}
    acc = mp.get("accent") or ((preset or {}).get("palette") or {}).get("accent") or "ffd23f"
    main = mp.get("main") or "1fa3a3"
    bg = mp.get("background") or "10243e"
    r, g, b = (int(bg[i:i + 2], 16) / 255 for i in (0, 2, 4))
    card = bg if (.2126 * r + .7152 * g + .0722 * b) < .35 else "1d2238"
    out = {"card": card, "text": "ffffff", "accent": acc, "muted": "c9d6e6",
           "bars": [acc, main, "ff7a59", "8fd16a", "f2a93b", "b48cf2"]}
    p = spec.get("palette")
    if isinstance(p, dict):
        for k_, v in p.items():
            if k_ in out:
                out[k_] = [str(x).lstrip("#") for x in v] if k_ == "bars" and isinstance(v, list) else str(v).lstrip("#")
    return out


def fmt_num(v, decimals=0, grouping="indian"):
    neg = v < 0
    v = abs(v)
    s = f"{v:.{int(decimals)}f}"
    whole, _, frac = s.partition(".")
    if grouping == "western":
        whole = f"{int(whole):,}"
    elif grouping == "indian" and len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return ("-" if neg else "") + whole + ("." + frac if frac else "")


# ------------------------------------------------------------------ manim bake
def manim_python():
    """Path of the Manim venv's python, or None (not installed, or disabled with REEL_MANIM=0)."""
    if os.environ.get("REEL_MANIM", "1") == "0":
        return None
    p = Path(os.environ.get("REEL_MANIM_PY") or (ROOT / "tools" / "manim" / ".venv" / "bin" / "python"))
    return p if p.exists() else None


def px_size(box, out_w):
    k = out_w / W
    w = int(round((box[2] - box[0]) * k / 2)) * 2
    h = int(round((box[3] - box[1]) * k / 2)) * 2
    return max(16, w), max(16, h)


def job_for(spec, preset, n, fps, out_w):
    box = box_of(spec)
    w, h = px_size(box, out_w)
    content = {k: v for k, v in spec.items() if k not in ("start", "end", "renderer", "notes", "source", "card")}
    k = w / (box[2] - box[0])
    return {"spec": content, "n": int(n), "fps": int(fps), "w": w, "h": h, "beats": beats(spec, n),
            "sizes": {r: round(v * k, 2) for r, v in text_sizes(box).items()}, "box_w": round(box[2] - box[0], 3),
            "palette": palette(spec, preset), "font": spec.get("font", FONT), "version": VERSION, "pin": MANIM_PIN,
            "template": _template_sha()}


def _template_sha():
    """The Manim template's content hash: a template edit re-bakes the cached cards (S17 fix)."""
    p = Path(__file__).resolve().parent.parent / "tools" / "manim" / "insert_scene.py"
    try:
        return hashlib.sha1(p.read_bytes()).hexdigest()[:12]
    except OSError:
        return None


def cache_key(job):
    return hashlib.sha1(json.dumps(job, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:20]


def cache_dir(root, key):
    return Path(root) / ".cache" / "inserts" / key


def cached(root, job):
    """-> the cache dir when a complete PNG sequence of this job exists, else None."""
    cd = cache_dir(root, cache_key(job))
    try:
        meta = json.loads((cd / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if meta.get("frames") == job["n"] and (cd / f"{job['n'] - 1:04d}.png").exists():
        return cd
    return None


def run_manim(root, job, timeout=None):
    """Bake one job with Manim -> (status, info). status: cached | manim | padded | failed | unavailable."""
    cd = cached(root, job)
    if cd is not None:
        return "cached", {"dir": str(cd), "frames": job["n"]}
    py = manim_python()
    if py is None:
        return "unavailable", {}
    cd = cache_dir(root, cache_key(job))
    tmp_out = cd.with_name(cd.name + ".part")
    import shutil
    shutil.rmtree(tmp_out, ignore_errors=True)
    job2 = dict(job, out=str(tmp_out))
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(job2, f, ensure_ascii=False)
        jp = f.name
    try:
        r = subprocess.run([str(py), str(ROOT / "tools" / "manim" / "insert_scene.py"), jp], capture_output=True,
                           text=True, timeout=timeout or max(120, job["n"] * 2))
    except (OSError, subprocess.TimeoutExpired) as e:
        return "failed", {"error": str(e)[:300]}
    finally:
        os.unlink(jp)
    if r.returncode != 0:
        shutil.rmtree(tmp_out, ignore_errors=True)
        return "failed", {"error": (r.stderr or r.stdout).strip()[-600:]}
    pngs = sorted(tmp_out.glob("[0-9][0-9][0-9][0-9].png"))
    got = len(pngs)
    status = "manim"
    if got == 0:
        shutil.rmtree(tmp_out, ignore_errors=True)
        return "failed", {"error": "manim wrote no frames"}
    if got != job["n"]:
        # never expected (every play is frame-exact); hold the last frame / drop extras so the count is right
        status = "padded"
        for k in range(got, job["n"]):
            shutil.copyfile(pngs[-1], tmp_out / f"{k:04d}.png")
        for p in pngs[job["n"]:]:
            p.unlink()
    meta = json.loads((tmp_out / "meta.json").read_text(encoding="utf-8"))
    meta.update(frames=job["n"], manim_frames=got, key=cache_key(job))
    (tmp_out / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    shutil.rmtree(cd, ignore_errors=True)
    tmp_out.rename(cd)
    return status, {"dir": str(cd), "frames": job["n"], "manim_frames": got}


def bake(R, durs, log=None):
    """Before the frames: bake every format-2 insert of the episode with Manim (when installed and not
    `renderer: native`). -> report rows; the frame workers find the PNGs by the same cache key."""
    rows = []
    if not R.get("v2"):
        return rows
    fps = R["out"].fps
    for i, s in enumerate(R["shots"]):
        spec = s.get("insert")
        if not isinstance(spec, dict) or spec.get("kind") not in KINDS:
            continue
        sg = s.get("_seg")
        if sg and sg.get("k"):
            continue            # B1 cut planner: a later piece of a cut shot shows the same card (piece 0's bake)
        f0, n = window(spec, float(sg["D"]) if sg else durs[i], fps)   # a piece runs on its shot's clock
        job = job_for(spec, R["preset"], n, fps, R["out"].width)
        row = {"shot": i, "id": s["id"], "kind": spec["kind"], "n": n, "f0": f0, "w": job["w"], "h": job["h"],
               "key": cache_key(job)}
        if spec.get("renderer", "auto") == "native":
            row["status"] = "native"
        else:
            import time
            t0 = time.time()
            st, info = run_manim(R["root"], job)
            row.update(status=st, seconds=round(time.time() - t0, 2), **{k: v for k, v in info.items() if k != "dir"})
            if st in ("failed", "unavailable") and log:
                log(f"insert {s['id']}: manim {st} ({info.get('error', 'not installed')}); drawn natively")
        rows.append(row)
    R["_insert_bake"] = rows
    return rows


# ------------------------------------------------------------------ per-frame drawing
_PNG = OrderedDict()


def _png(path):
    s = _PNG.get(path)
    if s is None:
        s = cairo.ImageSurface.create_from_png(str(path))
        _PNG[path] = s
        while len(_PNG) > 6:
            _PNG.popitem(last=False)
    else:
        _PNG.move_to_end(path)
    return s


def frame_state(R, si, t, d):
    """-> None or {spec, fi, n, box, job, src} for shot si at time t."""
    shot = R["shots"][si]
    spec = shot.get("insert")
    if not R.get("v2") or not isinstance(spec, dict) or spec.get("kind") not in KINDS:
        return None
    fps = R["out"].fps if R.get("out") else 30
    f0, n = window(spec, d, fps)
    f = int(round(t * fps))
    fi = f - f0
    if fi < 0 or fi >= n:
        return None
    out_w = R["out"].width if R.get("out") else 1080
    st = {"spec": spec, "fi": fi, "n": n, "box": box_of(spec), "src": "native"}
    if spec.get("renderer", "auto") != "native":
        job = job_for(spec, R["preset"], n, fps, out_w)
        cd = cached(R["root"], job)
        if cd is not None:
            st.update(src="manim", dir=cd, w=job["w"], h=job["h"])
    return st


def card_alpha(fi, n, spec, d, fps):
    a = min(1.0, (fi + 1) / 5.0)
    if spec.get("end") is not None:
        a = min(a, (n - fi) / 4.0)
    return max(0.0, a)


def draw(c, R, si, t, d, st=None):
    """Draw the insert of shot si on context c (design-space matrix, frame anchored). -> state or None."""
    st = st or frame_state(R, si, t, d)
    if st is None:
        return None
    spec, fi, n = st["spec"], st["fi"], st["n"]
    fps = R["out"].fps if R.get("out") else 30
    x0, y0, x1, y1 = st["box"]
    pal = palette(spec, R["preset"])
    a = card_alpha(fi, n, spec, d, fps)
    pop = .92 + .08 * min(1.0, (fi + 1) / 5.0)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    c.save()
    c.translate(cx, cy); c.scale(pop, pop); c.translate(-cx, -cy)
    c.push_group()
    if spec.get("card", True) is not False:
        rrect_path(c, x0 + 3, y0 + 6, x1 - x0, y1 - y0, 22); src(c, "000000", .28); c.fill()
        rrect_path(c, x0, y0, x1 - x0, y1 - y0, 22); fill_ink(c, pal["card"], 4.0, .975)
        rrect_path(c, x0 + 10, y0 + 10, x1 - x0 - 20, 6, 3); src(c, pal["accent"]); c.fill()
    if st["src"] == "manim":
        img = _png(Path(st["dir"]) / f"{fi:04d}.png")
        c.save()
        c.translate(x0, y0)
        c.scale((x1 - x0) / img.get_width(), (y1 - y0) / img.get_height())
        c.set_source_surface(img, 0, 0)
        c.get_source().set_filter(cairo.FILTER_GOOD)
        c.paint()
        c.restore()
        from . import textlog
        if textlog.active():
            # S17 text telemetry: the Manim card has the native card's layout and text sizes (text_sizes); replay
            # the native layout on a recording surface with the same matrix so the frame lists its text
            rc = cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None))
            rc.set_matrix(c.get_matrix())
            native(rc, spec, fi, n, (x0, y0, x1, y1), pal)
    else:
        native(c, spec, fi, n, (x0, y0, x1, y1), pal)
    c.pop_group_to_source()
    c.paint_with_alpha(a)
    c.restore()
    return st


# ------------------------------------------------------------------ native templates (pycairo)
def _text(c, s, x, y, px, col, anchor="c", max_w=None, bold=True):
    """Text with its em box px tall, centred (anchor c) / left (l) at x, baseline-centre at y. -> width."""
    from . import shots
    s = str(s)
    fs = px * .8
    sh = shots._shape(c, s, fs)
    face = shots._hb_font()[3] if (sh and shots._hb_font()) else FONT
    c.select_font_face(face, cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    c.set_font_size(fs)
    wdt = sh[1] if sh else c.text_extents(s).x_advance
    if max_w and wdt > max_w:
        fs *= max_w / wdt
        c.set_font_size(fs)
        sh = shots._shape(c, s, fs)
        wdt = sh[1] if sh else c.text_extents(s).x_advance
    xx = x - wdt / 2 if anchor == "c" else x
    yy = y + fs * .35
    if sh:
        c.glyph_path([cairo.Glyph(g, xx + gx, yy + gy) for g, gx, gy in sh[0]])
    else:
        c.move_to(xx, yy); c.text_path(s)
    from . import textlog
    textlog.record(c, "insert", s, fs)
    src(c, col); c.fill()
    return wdt


def _phase(beats_, fi, k):
    """Progress 0..1 of phase k at frame fi."""
    a = sum(beats_[:k])
    b = beats_[k]
    if b <= 0:
        return 1.0 if fi >= a else 0.0
    return max(0.0, min(1.0, (fi - a + 1) / b))


def _smooth(u):
    return u * u * (3 - 2 * u)


def native(c, spec, fi, n, box, pal):
    x0, y0, x1, y1 = box
    w, h = x1 - x0, y1 - y0
    B = beats(spec, n)
    TS = text_sizes(box)
    kind = spec.get("kind")
    top = y0 + 18
    if spec.get("title"):
        u = _phase(B, fi, 0)
        px = TS["title"]
        c.save()
        c.rectangle(x0, y0, w * min(1.0, u * 1.15) + 1, h); c.clip()
        _text(c, spec["title"], (x0 + x1) / 2, top + px * .6, px, pal["text"], max_w=w * .92)
        c.restore()
        top += px * 1.35
    grouping = spec.get("grouping", "indian")
    dec = int(spec.get("decimals", 0))
    if kind == "bar_chart":
        bars = spec.get("bars") or []
        nb = max(1, len(bars))
        vmax = float(spec.get("max") or max([float(b.get("value", 0)) for b in bars] + [1e-9]))
        lab_px, val_px = TS["label"], TS["value"]
        base = y1 - lab_px * 1.6
        usable = base - (top + val_px * 1.2)
        slot = w * .9 / nb
        bw = slot * .62
        ua = _phase(B, fi, 1)
        line(c, [(x0 + w * .03, base), (x0 + w * .03 + w * .94 * ua, base)], pal["text"], 3.0)
        p = _smooth(_phase(B, fi, 2))
        for i, b in enumerate(bars):
            cx = x0 + w * .05 + slot * (i + .5)
            c.save(); c.translate(0, (1 - ua) * 8); src(c, pal["muted"], ua)
            _text(c, b.get("label", ""), cx, base + lab_px * .85, lab_px, pal["muted"], max_w=slot * .95)
            c.restore()
            if p <= 0:
                continue
            v = float(b.get("value", 0)) * p
            bh = usable * v / vmax
            col = str(b.get("color", pal["bars"][i % len(pal["bars"])])).lstrip("#")
            if bh > .5:
                c.rectangle(cx - bw / 2, base - bh, bw, bh); fill_ink(c, col, 3.4)
                c.rectangle(cx + bw * .22, base - bh + 2, bw * .26, max(0.0, bh - 4)); src(c, darker(col, .86)); c.fill()
            _text(c, fmt_num(v, dec, grouping) + str(spec.get("unit", "")), cx, base - bh - val_px * .55, val_px,
                  pal["text"], max_w=slot * .98)
    elif kind == "count_up":
        v0, v1 = float(spec.get("from", 0)), float(spec.get("to", 100))
        u = _phase(B, fi, 1)
        e = 1 - (1 - u) ** 3
        v = v0 + (v1 - v0) * e
        pu = _phase(B, fi, 2)
        sc = 1 + .12 * math.sin(math.pi * pu) if pu < 1 else 1.0
        num_px = TS["number"]
        cy = (top + y1) / 2 - (num_px * .2 if spec.get("label") else 0)
        if u > 0:
            c.save(); c.translate((x0 + x1) / 2, cy); c.scale(sc, sc)
            _text(c, str(spec.get("prefix", "")) + fmt_num(v, dec, grouping) + str(spec.get("suffix", "")), 0, 0,
                  num_px, pal["accent"], max_w=w * .94)
            c.restore()
            if spec.get("label"):
                _text(c, spec["label"], (x0 + x1) / 2, cy + num_px * .95, TS["sub"], pal["muted"],
                      max_w=w * .9)
    elif kind == "scale_compare":
        items = spec.get("items") or []
        m = max(1, len(items))
        vmax = max([float(it.get("value", 1)) for it in items] + [1e-9])
        lab_px = TS["label"]
        base = y1 - lab_px * 2.6
        cp = TS["caption"]
        cap_y = None
        if spec.get("caption"):
            cap_y = top + cp * .55
            top += cp * 1.25
        avail = base - top - 6
        slot = w * .92 / m
        rmax = min(avail / 2, slot * .46 * (1.25 if m == 2 else 1.0))
        radii = [max(2.0, rmax * math.sqrt(float(it.get("value", 1)) / vmax)) for it in items]
        gap = (w * .92 - sum(2 * r for r in radii)) / (m + 1)
        x = x0 + w * .04
        for i, it in enumerate(items):
            x += gap + radii[i]
            u = _smooth(_phase(B, fi, 1 + i))
            r = radii[i] * u
            col = str(it.get("color", pal["bars"][i % len(pal["bars"])])).lstrip("#")
            if r > .5:
                if spec.get("shape") == "square":
                    c.rectangle(x - r, base - 2 * r, 2 * r, 2 * r)
                else:
                    ell_path(c, x, base - r, r, r)
                fill_ink(c, col, 3.4)
            if u > 0:
                _text(c, it.get("label", ""), x, base + lab_px * .8, lab_px, pal["text"], max_w=max(slot * .95, 2 * radii[i]))
                _text(c, it.get("text", fmt_num(float(it.get("value", 0)), dec, grouping) + str(spec.get("unit", ""))),
                      x, base + lab_px * 1.95, lab_px, pal["muted"], max_w=max(slot * .95, 2 * radii[i]), bold=False)
            x += radii[i]
        if spec.get("caption"):
            u = _phase(B, fi, 1 + m)
            if u > 0:
                c.save(); c.translate((x0 + x1) / 2, cap_y)
                k = 1.4 - .4 * _smooth(u)
                c.scale(k, k)
                _text(c, spec["caption"], 0, 0, cp, pal["accent"], max_w=w * .9)
                c.restore()
    elif kind == "timeline":
        evs = spec.get("events") or []
        m = max(1, len(evs))
        y = (top + y1) / 2 + 4 - (TS["text"] * .6 if m >= 3 else 0.0)      # S17: room for the staggered row
        lx0, lx1 = x0 + w * .06, x1 - w * .06
        u = _phase(B, fi, 1)
        line(c, [(lx0, y), (lx0 + (lx1 - lx0) * u, y)], pal["text"], 4.0)
        step = (lx1 - lx0) / m
        for i, e in enumerate(evs):
            ue = _smooth(_phase(B, fi, 2 + i))
            if ue <= 0:
                continue
            x = lx0 + step * (i + .5)
            col = str(e.get("color", pal["bars"][i % len(pal["bars"])])).lstrip("#")
            ell_path(c, x, y, 17 * ue, 17 * ue); fill_ink(c, col, 3.2)
            yr_px, tx_px = TS["year"], TS["text"]
            c.save(); c.translate(0, (1 - ue) * -10)
            _text(c, e.get("label", e.get("year", "")), x, y - 30 - yr_px * .4, yr_px, pal["accent"], max_w=step * .98)
            c.restore()
            c.save(); c.translate(0, (1 - ue) * 10)
            # S17: texts >= 56 px; with 3+ events the texts take two staggered rows, so each may be ~2 steps wide
            stag = m >= 3
            dy = tx_px * 1.15 if stag and i % 2 else 0.0
            _text(c, e.get("text", ""), x, y + 32 + tx_px * .5 + dy, tx_px, pal["text"],
                  max_w=step * (1.9 if stag else .96), bold=False)
            c.restore()


# ------------------------------------------------------------------ schema
def check(where, spec, v2, errs, warns):
    if spec is None:
        return
    if not v2:
        warns.append(f"{where}: insert needs format: 2 (ignored)")
        return
    if not isinstance(spec, dict):
        errs.append(f"{where}: insert must be a mapping {{kind, title, box, ...data}}")
        return
    k = spec.get("kind")
    if k not in KINDS:
        errs.append(f"{where}: insert kind '{k}'. Allowed: {', '.join(KINDS)}")
        return
    for key in spec:
        if key not in INSERT_KEYS:
            warns.append(f"{where}: insert: unknown key '{key}' (ignored)")
    from .anim import valid_tspec
    for key in ("start", "end"):
        if key in spec and not valid_tspec(spec[key]):
            errs.append(f"{where}: insert {key}: bad time {spec[key]!r}")
    if spec.get("renderer", "auto") not in RENDERERS:
        errs.append(f"{where}: insert renderer '{spec.get('renderer')}'. Allowed: {', '.join(RENDERERS)}")
    b = spec.get("box", "top")
    if isinstance(b, list):
        if len(b) != 4 or not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in b):
            errs.append(f"{where}: insert box must be top|middle|bottom|full or [x0, y0, x1, y1] (design px)")
        else:
            x0, y0, x1, y1 = SAFE
            if min(b[0], b[2]) < x0 or max(b[0], b[2]) > x1 or min(b[1], b[3]) < y0 or max(b[1], b[3]) > y1:
                warns.append(f"{where}: insert box {b} is moved inside the safe box "
                             f"[{x0:.0f}, {y0:.0f}, {x1:.0f}, {y1:.0f}]")
    elif b not in BOXES:
        errs.append(f"{where}: insert box '{b}'. Allowed: {', '.join(BOXES)} or [x0, y0, x1, y1]")

    def nums(rows, key, what):
        if not isinstance(rows, list) or not rows:
            errs.append(f"{where}: insert {k} needs {key}: [{what}]")
            return
        for j, r in enumerate(rows):
            if not isinstance(r, dict):
                errs.append(f"{where}: insert {key} {j + 1} must be a mapping {{{what}}}")
            elif "value" in what and (isinstance(r.get("value"), bool) or not isinstance(r.get("value"), (int, float))):
                errs.append(f"{where}: insert {key} {j + 1}: value must be a number")
            elif "value" in what and r["value"] < 0:
                errs.append(f"{where}: insert {key} {j + 1}: value must be >= 0")
    if k == "bar_chart":
        nums(spec.get("bars"), "bars", "label, value")
        if isinstance(spec.get("bars"), list) and len(spec["bars"]) > 8:
            warns.append(f"{where}: insert bar_chart has {len(spec['bars'])} bars (more than 8 are hard to read)")
    elif k == "scale_compare":
        nums(spec.get("items"), "items", "label, value")
        if isinstance(spec.get("items"), list) and len(spec["items"]) > 4:
            warns.append(f"{where}: insert scale_compare has {len(spec['items'])} items (2-3 read best)")
    elif k == "timeline":
        nums(spec.get("events"), "events", "label, text")
        if isinstance(spec.get("events"), list) and len(spec["events"]) > 6:
            warns.append(f"{where}: insert timeline has {len(spec['events'])} events (more than 6 are hard to read)")
    elif k == "count_up":
        for key in ("from", "to"):
            if key in spec and (isinstance(spec[key], bool) or not isinstance(spec[key], (int, float))):
                errs.append(f"{where}: insert count_up {key} must be a number")
        if "to" not in spec:
            errs.append(f"{where}: insert count_up needs to: <number>")
        ld = spec.get("land")
        if ld is not None and (isinstance(ld, bool) or not isinstance(ld, int) or not 4 <= ld <= 60):
            errs.append(f"{where}: insert count_up land must be a whole number of frames, 4-60")
    if spec.get("grouping") is not None and spec["grouping"] not in ("indian", "western", "plain"):
        errs.append(f"{where}: insert grouping must be indian, western or plain")
