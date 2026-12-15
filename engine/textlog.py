"""On-screen text telemetry (S17): every readable text the frame draws, with its box and size in output pixels.

The renderer opens a sink per telemetry frame (`start()` ... `stop()` -> list); text drawers call `record()` right
after they build a text path and before they fill it. A record is
    {"src": "caption" | "insert" | "fx" | ..., "text": first 40 chars, "box": [x0, y0, x1, y1] output px (the path's
     ink extents through the current matrix), "px": font size (em) in output px}
The direction check reads them (`text_safe_box`, `text_size`: readable text >= 56 px, docs/REPO_EVAL.md 4c).
Nothing is recorded (and nothing costs time) when no sink is open.
"""
import math

_SINK = None


def start():
    global _SINK
    _SINK = []


def stop():
    global _SINK
    out, _SINK = _SINK, None
    return out or []


def active():
    return _SINK is not None


def record(c, src, text, font_size):
    """c: cairo context whose current path is the text; font_size in user units."""
    if _SINK is None:
        return
    m = c.get_matrix()
    k = math.sqrt(abs(m.xx * m.yy - m.xy * m.yx))
    try:
        x0, y0, x1, y1 = c.fill_extents()
    except Exception:       # noqa: BLE001
        return
    if x1 <= x0 or y1 <= y0:
        return
    pts = [c.user_to_device(x, y) for x, y in ((x0, y0), (x1, y0), (x0, y1), (x1, y1))]
    box = [round(min(p[0] for p in pts), 1), round(min(p[1] for p in pts), 1),
           round(max(p[0] for p in pts), 1), round(max(p[1] for p in pts), 1)]
    _SINK.append({"src": src, "text": str(text)[:40], "box": box, "px": round(float(font_size) * k, 1)})
