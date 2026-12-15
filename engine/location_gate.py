"""G9 gate (S12 layered locations, S15 colour): automatic measurements of a location's layers.

layer_frames(name, t) draws the bg, mg and fg layers of a library location separately (as the engine does) and
composited; measure(name) runs every check on them:

  layers      bg drawn (opaque), mg present (>= 1 % of the frame), fg present when the YAML has one
  fg          the fg touches a frame edge and covers 3-25 % of the frame; it is blurred: its Laplacian variance is
              <= FG_SHARP x the mg layer's (both over a flat grey); it stays out of the face safe box
  contrast    the bg is lower in contrast than the mg: the 95th percentile of the bg's luminance gradient (where the
              bg is visible) <= BG_CONTRAST x the mg's
  life        the background life visibly moves in every 1 s window (pixel change > LIFE_PIX of the frame)
  must_show   every must_show piece is at least 30 % inside the 720x1280 rest frame and not a flat patch
  colours     <= 5 hue families (12 hue bins of 30 deg, S >= .2 and V >= .2, a bin counts at >= 3 % of the
              frame; adjacent counted bins make one family)

  camera      the set through a REAL shot camera (camera_check: a wide two-shot of bunty and pappu staged by the
              engine, three moments of the shot): every bg / mg image plate covers the whole frame by itself
              (plate_cover >= PLATE_COVER: where the plate's own pixels land on the device), and in a probe render
              (plates not extended, the set's base painted PROBE_KEY, no haze) no pixel of the frame is left
              uncovered by the bg plate (bg_uncovered <= BG_UNCOVERED): no stretched edge pixels, no cut

char_contrast(R, si, t) measures each character against the background around it (matte pass): CIE76 delta E of
the mean colours >= CHAR_DE, or a luminance ratio >= CHAR_LUM.
"""
import math

import cairo
import numpy as np

from . import W, H
from . import locations as L

FG_SHARP = .3              # blurred fg Laplacian variance <= this x the same fg drawn sharp
BG_CONTRAST = .9
LIFE_PIX = .0002
FG_COVER = (.03, .25)
HUE_MIN_SHARE = .03
MAX_FAMILIES = 5
CHAR_DE = 25.0
CHAR_LUM = 1.8
PLATE_COVER = .999
BG_UNCOVERED = .0005
CAM_CAST = ("bunty", "pappu")


def _arr(s):
    s.flush()
    h, w, st = s.get_height(), s.get_width(), s.get_stride()
    return np.frombuffer(s.get_data(), np.uint8).reshape(h, st // 4, 4)[:, :w].copy()


def layer_frames(name, t, w=540, h=960, bgp=None):
    """-> {bg, mg, fg, comp}: BGRA uint8 arrays (premultiplied) of the separately drawn layers and the picture."""
    k = w / W
    out = {}
    for key, lay in (("bg", ("bg",)), ("mg", ("mg",))):
        s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        c = cairo.Context(s); c.scale(k, k)
        L.draw_set(c, name, t, 3.0, bgp or {}, None, None, layers=lay)
        out[key] = _arr(s)
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(s); c.scale(k, k)
    if L.has_fg(name, None, bgp):
        L.draw_fg(c, name, t, 3.0, bgp or {}, c.get_matrix())
    out["fg"] = _arr(s)
    # the same fg drawn sharp (no blur, no shade): the reference for the blur measurement
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(s); c.scale(k, k)
    loc = L.get(name)
    if loc is not None and L.has_fg(name, None, bgp):
        L.draw_fg_design(c, loc, t, L.palette(loc), bgp)
    out["fg_sharp"] = _arr(s)
    # mg objects only (no full-width floor / ground bands): the contrast reference
    full = [pc.get("name") or pc["piece"] for pc in (loc["layers"].get("mg") or {}).get("pieces", []) if pc["full"]] \
        if loc is not None else []
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(s); c.scale(k, k)
    L.draw_set(c, name, t, 3.0, dict(bgp or {}, hide=list((bgp or {}).get("hide") or []) + full), None, None,
               layers=("mg",))
    out["mg_obj"] = _arr(s)
    comp = out["bg"].astype(np.float32)
    for key in ("mg", "fg"):
        a = out[key][..., 3:4].astype(np.float32) / 255.0
        comp = out[key].astype(np.float32) + comp * (1 - a)
    out["comp"] = np.clip(comp + .5, 0, 255).astype(np.uint8)
    return out


def camera_frames(name, w=540, h=960, cast=CAM_CAST, size="wide", times=(0.0, .5, 1.0)):
    """The location's set layers (bg, floor; no cast drawn) through the real camera of a staged shot: a format-2
    episode with one `size` shot of `cast` at `name`, framed by engine/framing like any render.
    -> [(t, BGRA frame, BGRA probe frame, plate probes [{layer, box (device px)}])], or None when the cast cannot
    be loaded."""
    from . import render, framing
    from pathlib import Path
    ctx = dict(L._CTX)
    root = Path(ctx["root"])
    if any(not (root / "characters" / f"{c_}.yaml").is_file() for c_ in cast):
        return None
    ep = {"format": 2, "id": "gate_camera", "title": "gate camera", "genre": "comedy", "captions": False,
          "characters": list(cast), "shots": [{"id": "s1", "location": name, "size": size, "min_seconds": 2.0,
                                               "cast": [{"who": c_} for c_ in cast]}]}
    if ctx["extra"]:
        ep["_dir"] = str(ctx["extra"][0])
    out = []
    try:
        R = render.prepare(ep, root)
        d = render.preview_lengths(R)[0]
        for u in times:
            pics = []
            for probe in (False, True):
                s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
                c = cairo.Context(s); c.scale(w / W, w / W)
                _, layers, _ = framing.build_scene(c, R, 0, d * u, d, 0.0)
                L.PROBE = [] if probe else None
                for kind, key, fn in layers:
                    if kind == "bg":
                        fn(c)
                pics.append((_arr(s), L.PROBE))
                L.PROBE = None
            out.append((d * u, pics[0][0], pics[1][0], pics[1][1]))
    finally:
        L.PROBE = None
        L._CTX.clear(); L._CTX.update(ctx)
    return out


def camera_check(name, w=540, h=960):
    """-> {ok, value, note} of the `camera` gate item (see the module doc)."""
    fr = camera_frames(name, w, h)
    if fr is None:
        return {"ok": True, "value": None, "note": "cast not available: camera check skipped"}
    key = np.array([int(L.PROBE_KEY[4:6], 16), int(L.PROBE_KEY[2:4], 16), int(L.PROBE_KEY[0:2], 16)], np.int16)
    cov, unc = {}, 0.0
    for t, a, pa, probes in fr:
        if any(pr["layer"] == "bg" for pr in probes):
            unc = max(unc, float((np.abs(pa[..., :3].astype(np.int16) - key).max(-1) <= 2).mean()))
        for pr in probes:
            x0, y0, x1, y1 = pr["box"]
            ix = max(0.0, min(x1, w) - max(x0, 0.0)) * max(0.0, min(y1, h) - max(y0, 0.0))
            cov[pr["layer"]] = min(cov.get(pr["layer"], 1.0), ix / float(w * h))
    ok = all(v >= PLATE_COVER for v in cov.values()) and unc <= BG_UNCOVERED
    return {"ok": bool(ok), "value": {"plates": sorted(cov), "plate_cover": {k: round(v, 4) for k, v in cov.items()},
                                      "bg_uncovered": round(unc, 5), "frames": len(fr)}}


def _lum(a):
    return (a[..., 2] * .2126 + a[..., 1] * .7152 + a[..., 0] * .0722).astype(np.float32)


def _over_grey(a):
    al = a[..., 3:4].astype(np.float32) / 255.0
    return a[..., :3].astype(np.float32) + 128.0 * (1 - al)


def _lap_var(rgb, mask):
    lm = rgb[..., 2] * .2126 + rgb[..., 1] * .7152 + rgb[..., 0] * .0722
    lap = np.zeros_like(lm)
    lap[1:-1, 1:-1] = (lm[:-2, 1:-1] + lm[2:, 1:-1] + lm[1:-1, :-2] + lm[1:-1, 2:] - 4 * lm[1:-1, 1:-1])
    m = mask.copy()
    m[0, :] = m[-1, :] = False
    m[:, 0] = m[:, -1] = False
    return float(lap[m].var()) if m.any() else 0.0


def _dilate(mask, r):
    out = mask.copy()
    for _ in range(r):
        o = out.copy()
        o[1:] |= out[:-1]; o[:-1] |= out[1:]; o[:, 1:] |= out[:, :-1]; o[:, :-1] |= out[:, 1:]
        out = o
    return out


def _box_sum(x, r):
    """Sum over a (2r+1)^2 window (zero outside), same shape."""
    c = np.cumsum(np.cumsum(np.pad(x, [(r + 1, r), (r + 1, r)] + [(0, 0)] * (x.ndim - 2)), 0), 1)
    return c[2 * r + 1:, 2 * r + 1:] - c[:-2 * r - 1, 2 * r + 1:] - c[2 * r + 1:, :-2 * r - 1] + c[:-2 * r - 1, :-2 * r - 1]


def _erode(mask, r):
    return ~_dilate(~mask, r)


def _grad_p95(lm, mask):
    gx = np.zeros_like(lm); gy = np.zeros_like(lm)
    gx[:, 1:] = np.abs(np.diff(lm, axis=1)); gy[1:] = np.abs(np.diff(lm, axis=0))
    g = np.maximum(gx, gy)
    v = g[mask]
    v = v[v > 0.5]
    return float(np.percentile(v, 95)) if len(v) else 0.0


def _edge_mean(lm, mask, share=.01):
    """Mean of the strongest `share` of luminance steps inside mask: how hard the drawn lines are (scales linearly
    with a haze, independent of how much flat area the layer has)."""
    gx = np.zeros_like(lm); gy = np.zeros_like(lm)
    gx[:, 1:] = np.abs(np.diff(lm, axis=1)); gy[1:] = np.abs(np.diff(lm, axis=0))
    g = np.maximum(gx, gy)[mask]
    if not len(g):
        return 0.0
    n = max(50, int(len(g) * share))
    return float(np.sort(g)[-n:].mean())


def hue_families(a, mask=None):
    """-> (families, bins): hue families of the picture (S >= .2, V >= .2; a 30 deg bin counts at >= 3 %)."""
    rgb = a[..., [2, 1, 0]].astype(np.float32) / 255.0
    mx, mn = rgb.max(-1), rgb.min(-1)
    v, s = mx, np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    d = np.maximum(mx - mn, 1e-6)
    hue = np.where(mx == r, ((g - b) / d) % 6, np.where(mx == g, (b - r) / d + 2, (r - g) / d + 4)) * 60
    ok = (s >= .2) & (v >= .2)
    if mask is not None:
        ok &= mask
    n = a.shape[0] * a.shape[1]
    bins = np.bincount((hue[ok] // 30).astype(int) % 12, minlength=12) / n
    on = bins >= HUE_MIN_SHARE
    if on.all():
        return 1, [round(float(x), 4) for x in bins]
    fam = 0
    for i in range(12):
        if on[i] and not on[i - 1]:
            fam += 1
    return fam, [round(float(x), 4) for x in bins]


def measure(name, t0=0.5, w=540, h=960, bgp=None, camera=True):
    """-> {id, kind, checks: {id: {ok, value, note}}, ok, ms (time to draw one frame)}"""
    import time
    loc = L.get(name)
    if loc is None:
        return {"id": name, "ok": False, "checks": {"exists": {"ok": False, "value": None, "note": "unknown"}}}
    t_0 = time.time()
    F = layer_frames(name, t0, w, h, bgp)
    ms = (time.time() - t_0) * 1000
    ch = {}
    bga, mga, fga = F["bg"][..., 3], F["mg"][..., 3], F["fg"][..., 3]
    mg_cov = float((mga > 127).mean())
    fg_cov = float((fga > 127).mean())
    has_fg_yaml = bool(L.has_fg(name, None, bgp))
    ch["layers"] = {"ok": bool((bga == 255).all() and mg_cov >= .01 and (fg_cov > 0 or not has_fg_yaml)),
                    "value": {"bg_opaque": bool((bga == 255).all()), "mg_cover": round(mg_cov, 4),
                              "fg_cover": round(fg_cov, 4)}}
    fgm = fga > 127
    edge = bool(fgm[0].any() or fgm[-1].any() or fgm[:, 0].any() or fgm[:, -1].any())
    sx0, sy0, sx1, sy1 = (int(v * w / W) for v in L.SAFE_DU)
    in_safe = float(fgm[sy0:sy1, sx0:sx1].mean()) if fgm.any() else 0.0
    region = _dilate((fga > 8) | (F["fg_sharp"][..., 3] > 8), 3)
    fg_lv = _lap_var(_over_grey(F["fg"]), region) if fgm.any() else 0.0
    sh_lv = _lap_var(_over_grey(F["fg_sharp"]), region) if fgm.any() else 0.0
    ratio = fg_lv / max(sh_lv, 1e-6)
    ch["fg"] = {"ok": bool(fgm.any() and edge and FG_COVER[0] <= fg_cov <= FG_COVER[1] and ratio <= FG_SHARP
                           and in_safe <= .02),
                "value": {"cover": round(fg_cov, 4), "touches_edge": edge, "lap_var": round(fg_lv, 1),
                          "sharp_lap_var": round(sh_lv, 1), "sharp_ratio": round(ratio, 3),
                          "in_safe_box": round(in_safe, 4)}}
    lb = _lum(F["bg"])
    lo = _lum(F["mg_obj"].astype(np.float32) + 0)
    moa = F["mg_obj"][..., 3]
    bg_vis = (mga < 8) & (fga < 8)
    mg_vis = _dilate(moa > 247, 2) & (fga < 8)
    # mg objects composited over the bg so their outlines are measured against what is behind them
    al = moa[..., None].astype(np.float32) / 255.0
    lo = _lum(F["mg_obj"].astype(np.float32) + F["bg"].astype(np.float32) * (1 - al))
    bgc, mgc = _edge_mean(lb, bg_vis), _edge_mean(lo, mg_vis)
    ch["contrast"] = {"ok": bool(mgc > 0 and bgc <= BG_CONTRAST * mgc),
                      "value": {"bg_edge": round(bgc, 2), "mg_edge": round(mgc, 2), "ratio": round(bgc / max(mgc, 1e-6), 3)}}
    # life: frames every 0.5 s over 4 s; every 1 s window has a visible change
    times = [t0 + .5 * i for i in range(9)]
    comps = [F["comp"]] + [layer_frames(name, tt, w, h, bgp)["comp"] for tt in times[1:]]
    diffs = []
    for a, b in zip(comps, comps[1:]):
        dd = np.abs(a[..., :3].astype(np.int16) - b[..., :3].astype(np.int16)).max(-1)
        diffs.append(float((dd > 12).mean()))
    win = [max(diffs[i], diffs[i + 1]) for i in range(len(diffs) - 1)]
    states = [tuple(x["v"] for x in L.life_state(name, tt)) for tt in times]
    ch["life"] = {"ok": bool(loc["life"] and min(win) > LIFE_PIX and len(set(states)) > 1),
                  "value": {"actors": [lf["type"] for lf in loc["life"]], "min_window_change": round(min(win), 5),
                            "changes": [round(x, 5) for x in diffs]}}
    det = L.details(name) or {}
    miss = []
    k = w / W
    for nm in loc["must_show"]:
        b = det.get(nm)
        if not b:
            miss.append(nm); continue
        x0, y0, x1, y1 = b
        if x1 - x0 > 1.5 * W:              # a full-width band (ground, peaks): its frame-wide part counts
            x0, x1 = 0.0, float(W)
        ix = max(0.0, min(x1, W) - max(x0, 0.0)) * max(0.0, min(y1, H) - max(y0, 0.0))
        if ix / max(1e-6, (x1 - x0) * (y1 - y0)) < .3 and ix < .02 * W * H:
            miss.append(nm); continue
        cx0, cy0, cx1, cy1 = (int(max(0, v * k)) for v in (max(x0, 0), max(y0, 0), min(x1, W), min(y1, H)))
        patch = F["comp"][cy0:cy1, cx0:cx1, :3]
        if patch.size == 0 or float(patch.std()) < 2.0:
            miss.append(nm)
    ch["must_show"] = {"ok": not miss and bool(loc["must_show"]) or (not loc["must_show"] and loc["kind"] == "images"),
                       "value": {"must_show": list(loc["must_show"]), "missing": miss}}
    fam, bins = hue_families(F["comp"])
    ch["colours"] = {"ok": fam <= MAX_FAMILIES, "value": {"families": fam, "bins": bins}}
    if camera:
        ch["camera"] = camera_check(name, w, h)
    return {"id": loc["id"], "kind": loc["kind"], "checks": ch, "ok": all(v["ok"] for v in ch.values()),
            "ms": round(ms, 1), "warnings": L.warnings_for(name)}


def _lab(rgb):
    c = rgb / 255.0
    c = np.where(c > .04045, ((c + .055) / 1.055) ** 2.4, c / 12.92)
    M = np.array([[.4124, .3576, .1805], [.2126, .7152, .0722], [.0193, .1192, .9505]])
    xyz = c @ M.T / np.array([.95047, 1.0, 1.08883])
    f = np.where(xyz > .008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def char_contrast(R, si, t=None, w=540, h=960):
    """-> [{who, de, lum_ratio, ok}] for every character of shot si: its mean colour against a ring of the
    picture 4-14 px around its matte."""
    from . import render, shots
    from .render import preview_lengths
    d = preview_lengths(R)[si]
    t = d / 2 if t is None else t
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    render.draw_full_frame(s, R, si, t, d, 0.0, 0)
    pic = _arr(s)[..., [2, 1, 0]].astype(np.float32)
    legend = {}
    lab_img = shots.matte_frame(R, si, t, d, 0.0, w, h, legend)
    out = []
    for key, idv in legend.items():
        if not key.startswith("char:"):
            continue
        m = lab_img == idv
        if m.sum() < 50:
            continue
        ring = _dilate(m, 14) & ~_dilate(m, 4) & (lab_img == 0)
        if ring.sum() < 50:
            continue
        # local separation along the silhouette: at every edge pixel, the mean fill just inside (outline excluded)
        # against the mean picture just outside (both over a 15 px window); median delta E and luminance ratio
        fill = _erode(m, 3)
        edge = m & ~_erode(m, 1)
        S_in, n_in = _box_sum(pic * fill[..., None], 7), _box_sum(fill.astype(np.float32), 7)
        S_out, n_out = _box_sum(pic * ring[..., None], 7), _box_sum(ring.astype(np.float32), 7)
        ok_px = edge & (n_in > 8) & (n_out > 8)
        if ok_px.sum() < 30:
            continue
        a = S_in[ok_px] / n_in[ok_px][:, None]
        b = S_out[ok_px] / n_out[ok_px][:, None]
        des = np.sqrt(((_lab(a) - _lab(b)) ** 2).sum(-1))
        w_ = np.array([.2126, .7152, .0722], np.float32)
        ya, yb = a @ w_ / 255 + .05, b @ w_ / 255 + .05
        rat = np.maximum(ya, yb) / np.minimum(ya, yb)
        de, ratio = float(np.median(des)), float(np.median(rat))
        out.append({"who": key.split(":", 1)[1].split("#")[0], "de": round(de, 1), "lum_ratio": round(ratio, 2),
                    "ok": de >= CHAR_DE or ratio >= CHAR_LUM})
    return out
