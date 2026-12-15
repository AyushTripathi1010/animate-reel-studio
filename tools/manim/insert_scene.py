"""Render one data insert (bar chart, count-up, scale comparison, timeline) as a transparent PNG sequence.

Runs inside the separate Manim venv (tools/manim/.venv, `bash setup.sh manim`), never in the app venv:

    tools/manim/.venv/bin/python tools/manim/insert_scene.py job.json

job.json (written by engine/inserts.py): {"spec": {...insert...}, "n": frames, "fps": 30, "w": px, "h": px,
"beats": [frame counts per phase], "palette": {...}, "font": "...", "out": "<dir>"}. Writes <out>/0000.png ..
<out>/<n-1>.png (RGBA, exactly n frames) and <out>/meta.json {"frames": n, "manim": version}.

Every play() gets run_time (k - 0.5) / fps so it writes exactly k frames, and an always-updating mobject keeps
waits from being frozen into one image (manim's PNG sequence writes a frozen wait only once). Only the content is
drawn; the engine draws the backing card, so the background stays transparent. Plain Text (Pango) everywhere:
Devanagari works with the system font and no LaTeX is needed.
"""
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path


def _hex(h):
    h = str(h).lstrip("#")
    return "#" + h[:6]


def fmt_num(v, decimals=0, grouping="indian"):
    """1460000000 -> 1,46,00,00,000 (indian) | 1,460,000,000 (western) | 1460000000 (plain)."""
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


def main(job_path):
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    from manim import (config, Scene, Text, Rectangle, Line, Dot, Circle, Square, VGroup, ValueTracker,
                       always_redraw, Write, FadeIn, Create, GrowFromCenter, GrowFromEdge, linear, smooth,
                       UP, DOWN, LEFT, RIGHT, ORIGIN)
    import manim
    n, fps, wpx, hpx = int(job["n"]), int(job["fps"]), int(job["w"]), int(job["h"])
    tmp = Path(tempfile.mkdtemp(prefix="reel_manim_"))
    config.pixel_width = wpx
    config.pixel_height = hpx
    config.frame_rate = fps
    config.frame_height = 8.0
    config.frame_width = 8.0 * wpx / hpx
    config.transparent = True
    config.format = "png-sequence"
    config.media_dir = str(tmp)
    config.disable_caching = True
    config.verbosity = "ERROR"
    config.progress_bar = "none"
    config.output_file = "frames"
    config.write_to_movie = True
    ppu = hpx / 8.0                        # pixels per manim unit
    ppu_k = wpx / max(1.0, float(job.get("box_w", wpx)))    # output px per design px
    FW, FH = config.frame_width, 8.0
    spec, pal, font = job["spec"], job["palette"], job.get("font", "Kohinoor Devanagari")
    beats = [int(b) for b in job["beats"]]
    SZ = job["sizes"]                      # em heights in output px per text role (engine/inserts.text_sizes)
    kind = spec.get("kind")
    TXT, ACC = _hex(pal["text"]), _hex(pal["accent"])
    BARS = [_hex(c) for c in pal["bars"]]
    MUTED = _hex(pal.get("muted", "9fb3c8"))

    def T(s, px, color=TXT, weight="BOLD"):
        """Text whose em box is `px` output pixels tall."""
        t = Text(str(s), font=font, font_size=48, color=color, weight=weight)
        ref = Text("Hg", font=font, font_size=48, weight=weight)
        t.scale(px / ppu / max(ref.height, 1e-6))
        return t

    def rt(k):
        return (max(1, k) - .5) / fps

    class Insert(Scene):
        def play_k(self, k, *anims, **kw):
            if k <= 0:
                return
            if anims:
                self.play(*anims, run_time=rt(k), **kw)
            else:
                self.wait(rt(k))

        def construct(self):
            tick = ValueTracker(0)
            tick.add_updater(lambda m, dt: m.increment_value(dt))
            self.add(tick)                       # keeps every wait frame-by-frame
            title = spec.get("title")
            top = FH / 2 - .35
            ttl = None
            if title:
                ttl = T(title, SZ["title"])
                if ttl.width > FW * .92:
                    ttl.scale_to_fit_width(FW * .92)
                ttl.move_to([0, top - ttl.height / 2, 0])
                top = ttl.get_bottom()[1] - .35
            body_top, body_bot = top, -FH / 2 + .3
            getattr(self, "k_" + kind)(beats, ttl, body_top, body_bot)

        # ---------------- bar chart: bars grow together, values count with them
        def k_bar_chart(self, beats, ttl, top, bot):
            b_title, b_axis, b_grow, b_vals, b_hold = beats
            bars = spec.get("bars") or []
            vmax = float(spec.get("max") or max([float(b.get("value", 0)) for b in bars] + [1e-9]))
            nb = max(1, len(bars))
            lab_px = SZ["label"]
            val_px = SZ["value"]
            base_y = bot + lab_px / ppu * 1.5
            usable = (top - val_px / ppu * 1.4) - base_y
            slot = FW * .9 / nb
            bw = slot * .62
            x0 = -FW * .45 + slot / 2
            axis = Line([-FW * .47, base_y, 0], [FW * .47, base_y, 0], color=TXT, stroke_width=4)
            labels = VGroup(*[T(b.get("label", ""), lab_px, MUTED).move_to([x0 + i * slot, base_y - lab_px / ppu * .8, 0])
                              for i, b in enumerate(bars)])
            for lb in labels:
                if lb.width > slot * .95:
                    lb.scale_to_fit_width(slot * .95)
            p = ValueTracker(0.0)
            unit = str(spec.get("unit", ""))
            dec = int(spec.get("decimals", 0))

            def bar_group():
                g = VGroup()
                for i, b in enumerate(bars):
                    v = float(b.get("value", 0)) * p.get_value()
                    hh = max(1e-3, usable * v / vmax)
                    col = _hex(b["color"]) if b.get("color") else BARS[i % len(BARS)]
                    r = Rectangle(width=bw, height=hh, fill_color=col, fill_opacity=1, stroke_color="#22161f",
                                  stroke_width=5)
                    r.move_to([x0 + i * slot, base_y + hh / 2, 0])
                    g.add(r)
                return g

            def val_group():
                g = VGroup()
                if p.get_value() <= 0:
                    return g
                for i, b in enumerate(bars):
                    v = float(b.get("value", 0)) * p.get_value()
                    hh = usable * v / vmax
                    t = T(fmt_num(v, dec, spec.get("grouping", "indian")) + unit, val_px)
                    if t.width > slot * .98:
                        t.scale_to_fit_width(slot * .98)
                    t.move_to([x0 + i * slot, base_y + hh + val_px / ppu * .62, 0])
                    g.add(t)
                return g
            bg = always_redraw(bar_group)
            vg = always_redraw(val_group)
            if ttl is not None:
                self.play_k(b_title, Write(ttl))
            else:
                self.play_k(b_title)
            self.play_k(b_axis, Create(axis), FadeIn(labels, shift=UP * .2))
            self.add(bg, vg)
            self.play_k(b_grow, p.animate.set_value(1.0), rate_func=smooth)
            self.play_k(b_vals + b_hold)

        # ---------------- count-up: one big number
        def k_count_up(self, beats, ttl, top, bot):
            b_title, b_count, b_pop, b_hold = beats
            v0, v1 = float(spec.get("from", 0)), float(spec.get("to", 100))
            dec = int(spec.get("decimals", 0))
            pre, suf = str(spec.get("prefix", "")), str(spec.get("suffix", ""))
            num_px = SZ["number"]
            p = ValueTracker(0.0)
            cy = (top + bot) / 2 + (.2 if spec.get("label") else 0)
            lab = None
            if spec.get("label"):
                lab = T(spec["label"], SZ["sub"], MUTED)
                if lab.width > FW * .9:
                    lab.scale_to_fit_width(FW * .9)

            def number():
                v = v0 + (v1 - v0) * p.get_value()
                t = T(pre + fmt_num(v, dec, spec.get("grouping", "indian")) + suf, num_px, ACC)
                if t.width > FW * .94:
                    t.scale_to_fit_width(FW * .94)
                t.move_to([0, cy, 0])
                return t
            num = always_redraw(number)
            if ttl is not None:
                self.play_k(b_title, Write(ttl))
            else:
                self.play_k(b_title)
            self.add(num)
            if lab is not None:
                lab.next_to(num, DOWN, buff=.3)
                self.add(lab)
            self.play_k(b_count, p.animate.set_value(1.0), rate_func=lambda u: 1 - (1 - u) ** 3)
            num.clear_updaters()
            up = b_pop // 2
            self.play_k(up, num.animate.scale(1.12))
            self.play_k(b_pop - up, num.animate.scale(1 / 1.12))
            self.play_k(b_hold)

        # ---------------- scale comparison: shapes with area proportional to value
        def k_scale_compare(self, beats, ttl, top, bot):
            b_title, *b_items, b_cap, b_hold = beats
            items = spec.get("items") or []
            vmax = max([float(it.get("value", 1)) for it in items] + [1e-9])
            ni = max(1, len(items))
            lab_px = SZ["label"]
            cap = spec.get("caption")
            ct = None
            if cap:
                ct = T(cap, SZ["caption"], ACC)
                if ct.width > FW * .9:
                    ct.scale_to_fit_width(FW * .9)
                ct.move_to([0, top - SZ["caption"] / ppu * .55, 0])
                top -= SZ["caption"] / ppu * 1.25
            avail_h = top - bot - lab_px / ppu * 3.2
            slot = FW * .92 / ni
            rmax = min(avail_h / 2, slot * .46 * (1.25 if ni == 2 else 1.0))
            base = bot + lab_px / ppu * 2.6
            shape = spec.get("shape", "circle")
            groups = []
            xs = []
            x = -FW * .46
            radii = [max(.04, rmax * math.sqrt(float(it.get("value", 1)) / vmax)) for it in items]
            gap = (FW * .92 - sum(2 * r for r in radii)) / (ni + 1)
            for r in radii:
                x += gap + r
                xs.append(x)
                x += r
            for i, it in enumerate(items):
                r = radii[i]
                col = _hex(it["color"]) if it.get("color") else BARS[i % len(BARS)]
                if shape == "square":
                    m = Square(side_length=2 * r, fill_color=col, fill_opacity=1, stroke_color="#22161f",
                               stroke_width=5)
                else:
                    m = Circle(radius=r, fill_color=col, fill_opacity=1, stroke_color="#22161f", stroke_width=5)
                m.move_to([xs[i], base + r, 0])
                lb = T(it.get("label", ""), lab_px, TXT)
                if lb.width > max(slot * .95, 2 * r):
                    lb.scale_to_fit_width(max(slot * .95, 2 * r))
                lb.move_to([xs[i], base - lab_px / ppu * .8, 0])
                vl = T(it.get("text", fmt_num(float(it.get("value", 0)), int(spec.get("decimals", 0)),
                                             spec.get("grouping", "indian")) + str(spec.get("unit", ""))),
                       lab_px, MUTED, "NORMAL")
                if vl.width > max(slot * .95, 2 * r):
                    vl.scale_to_fit_width(max(slot * .95, 2 * r))
                vl.move_to([xs[i], base - lab_px / ppu * 1.95, 0])
                groups.append((m, lb, vl))
            if ttl is not None:
                self.play_k(b_title, Write(ttl))
            else:
                self.play_k(b_title)
            for (m, lb, vl), k in zip(groups, b_items):
                self.play_k(k, GrowFromEdge(m, DOWN), FadeIn(lb, shift=UP * .15), FadeIn(vl))
            if ct is not None:
                self.play_k(b_cap, FadeIn(ct, scale=1.4))
            else:
                self.play_k(b_cap)
            self.play_k(b_hold)

        # ---------------- timeline: a line, then one event at a time
        def k_timeline(self, beats, ttl, top, bot):
            b_title, b_line, *b_ev, b_hold = beats
            evs = spec.get("events") or []
            ne = max(1, len(evs))
            yr_px, tx_px = SZ["year"], SZ["text"]
            y = (top + bot) / 2 + .1 + (tx_px * .6 / ppu if ne >= 3 else 0.0)    # room for the staggered row
            x0, x1 = -FW * .44, FW * .44
            ln = Line([x0, y, 0], [x1, y, 0], color=TXT, stroke_width=6)
            if ttl is not None:
                self.play_k(b_title, Write(ttl))
            else:
                self.play_k(b_title)
            self.play_k(b_line, Create(ln), rate_func=linear)
            step = (x1 - x0) / ne
            for i, (e, k) in enumerate(zip(evs, b_ev)):
                x = x0 + step * (i + .5)
                col = _hex(e["color"]) if e.get("color") else BARS[i % len(BARS)]
                dot = Dot([x, y, 0], radius=17 * ppu_k / ppu, color=col, stroke_color="#22161f", stroke_width=4)
                yr = T(e.get("label", e.get("year", "")), yr_px, ACC)
                if yr.width > step * .98:
                    yr.scale_to_fit_width(step * .98)
                yr.move_to([x, y + (30 * ppu_k + yr_px * .4) / ppu, 0])
                tx = T(e.get("text", ""), tx_px, TXT, "NORMAL")
                stag = ne >= 3             # S17: texts >= 56 px in two staggered rows (same as the native card)
                tw = step * (1.9 if stag else .96)
                if tx.width > tw:
                    tx.scale_to_fit_width(tw)
                dy = tx_px * 1.15 if stag and i % 2 else 0.0
                tx.move_to([x, y - (32 * ppu_k + tx_px * .5 + dy) / ppu, 0])
                self.play_k(k, GrowFromCenter(dot), FadeIn(yr, shift=DOWN * .2), FadeIn(tx, shift=UP * .2))
            self.play_k(b_hold)

    Insert().render()
    seq = sorted((tmp / "images").rglob("*.png"))
    out = Path(job["out"])
    out.mkdir(parents=True, exist_ok=True)
    for k, p in enumerate(seq):
        shutil.move(str(p), out / f"{k:04d}.png")
    (out / "meta.json").write_text(json.dumps({"frames": len(seq), "manim": manim.__version__, "n": n,
                                               "w": wpx, "h": hpx}), encoding="utf-8")
    shutil.rmtree(tmp, ignore_errors=True)
    print(json.dumps({"frames": len(seq), "out": str(out)}))


if __name__ == "__main__":
    main(sys.argv[1])
