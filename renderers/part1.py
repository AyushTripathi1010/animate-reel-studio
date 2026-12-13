import cairo, math, subprocess, wave, os, random
import numpy as np
import sys, glob

AUDIO_DIR, OUT = sys.argv[1], sys.argv[2]

W, H, FPS, SR = 720, 1280, 24, 44100
TAU = 2 * math.pi
os.makedirs("/tmp/reel", exist_ok=True)

# ---------- voices ----------
def read_wav(p):
    with wave.open(p) as w:
        a = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float32) / 32768
        r = w.getframerate()
    return np.interp(np.arange(int(len(a) * SR / r)) * r / SR, np.arange(len(a)), a).astype(np.float32)

LINE_FILES = []
def say(who, text, i):
    """Loads the converted recordings in file-name order, one per speaking shot."""
    global LINE_FILES
    LINE_FILES = LINE_FILES or sorted(glob.glob(os.path.join(AUDIO_DIR, "*.wav")))
    n = sum(1 for sh in SHOTS[:i] if sh[1])
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", LINE_FILES[n], "-ac", "1", "-ar", str(SR),
                    "-c:a", "pcm_s16le", f"/tmp/reel/v{i}.wav"], check=True)
    a = read_wav(f"/tmp/reel/v{i}.wav")
    idx = np.where(np.abs(a) > 0.02)[0]
    if len(idx) == 0:
        sys.exit(f"{LINE_FILES[n]} is silent. Record it again.")
    a = a[idx[0]:idx[-1] + 1]
    return a / (np.abs(a).max() + 1e-6) * 0.8

# ---------- drawing ----------
def rgb(c, h):
    c.set_source_rgb(*[int(h[i:i+2], 16) / 255 for i in (0, 2, 4)])

def ell(c, x, y, rx, ry, fill=None, line=6, rot=0):
    c.save(); c.translate(x, y); c.rotate(rot); c.scale(max(rx, .1), max(ry, .1)); c.arc(0, 0, 1, 0, TAU); c.restore()
    if fill: rgb(c, fill); c.fill_preserve()
    if line: rgb(c, "1b1020"); c.set_line_width(line); c.stroke()
    c.new_path()

def rrect(c, x, y, w, h, r, fill, line=6):
    c.new_sub_path()
    for cx, cy, a in ((x+w-r, y+r, -90), (x+w-r, y+h-r, 0), (x+r, y+h-r, 90), (x+r, y+r, 180)):
        c.arc(cx, cy, r, math.radians(a), math.radians(a+90))
    c.close_path(); rgb(c, fill); c.fill_preserve()
    if line: rgb(c, "1b1020"); c.set_line_width(line); c.stroke()
    c.new_path()

def stroke(c, pts, col, w):
    c.set_line_cap(cairo.LINE_CAP_ROUND); c.set_line_join(cairo.LINE_JOIN_ROUND)
    c.move_to(*pts[0])
    if len(pts) == 3: c.curve_to(*pts[1], *pts[1], *pts[2])
    else:
        for p in pts[1:]: c.line_to(*p)
    rgb(c, col); c.set_line_width(w); c.stroke()

LOOK = {
    "bunty": dict(skin=("f6c49a", "c98a62"), shirt="3f7fd6", hair="2a1a14", w=150, h=175),
    "pappu": dict(skin=("e8ab78", "b0734a"), shirt="e0483a", hair="17101a", w=160, h=170),
    "sir":   dict(skin=("edb688", "b9805a"), shirt="c9b26a", hair="555058", w=168, h=185),
    "prin":  dict(skin=("e0a47a", "a86f4e"), shirt="4b4f66", hair="d8d5d0", w=185, h=180),
}

def hand(c, x, y, skin, kind="open", ang=0):
    c.save(); c.translate(x, y); c.rotate(ang)
    if kind == "point":
        rrect(c, -12, -105, 28, 85, 14, skin, 5)
        ell(c, 0, 0, 40, 38, skin, 5)
    else:
        for k, dx in enumerate((-33, -11, 11, 33)):
            rrect(c, dx - 11, -72 + abs(k - 1.5) * 8, 22, 60, 11, skin, 5)
        ell(c, 0, 0, 44, 40, skin, 5)
        ell(c, -46, -4, 13, 27, skin, 5, -.7)
    c.restore()

def char(c, who, x, y, s=1.0, mood="idle", mouth=0.0, t=0.0, look=(0, 0), hands=(), tilt=0.0, flip=False):
    """x,y = centre of head."""
    L = LOOK[who]; hw, hh = L["w"], L["h"]; skin, shade = L["skin"]
    c.save(); c.translate(x, y); c.scale(s, s)
    breathe = 4 * math.sin(t * 5)
    jitter = 5 * math.sin(t * 55) if mood in ("scared", "dead") else 0
    c.translate(jitter, 0)
    # body
    c.move_to(-250, 640); c.curve_to(-240, 250, -150, 190 + breathe, 0, 185 + breathe)
    c.curve_to(150, 190 + breathe, 240, 250, 250, 640); c.close_path()
    rgb(c, L["shirt"]); c.fill_preserve(); rgb(c, "1b1020"); c.set_line_width(7); c.stroke()
    c.move_to(95, 215); c.curve_to(190, 250, 225, 350, 232, 640); c.line_to(150, 640); c.close_path()
    c.set_source_rgba(0, 0, 0, .18); c.fill()
    rrect(c, -48, 120, 96, 105, 30, shade, 6)
    if who in ("sir", "prin"):
        c.move_to(-20, 205); c.line_to(20, 205); c.line_to(34, 370); c.line_to(0, 410); c.line_to(-34, 370); c.close_path()
        rgb(c, "8a1f2b"); c.fill()
    stroke(c, [(-62, 195), (0, 255), (62, 195)], "f5eee0", 16)
    c.save(); c.rotate(tilt + .015 * math.sin(t * 3))
    # ears and head with soft 3D shading
    for side in (-1, 1): ell(c, side * hw * .98, 5, 30, 42, shade)
    g = cairo.RadialGradient(-hw * .35, -hh * .4, 10, 0, 0, hh * 1.25)
    for off, col in ((0, "ffe0c0"), (.35, skin), (1, shade)):
        g.add_color_stop_rgb(off, *[int(col[i:i+2], 16) / 255 for i in (0, 2, 4)])
    c.save(); c.scale(hw, hh); c.arc(0, 0, 1, 0, TAU); c.restore()
    c.set_source(g); c.fill_preserve(); rgb(c, "1b1020"); c.set_line_width(7); c.stroke()
    # hair / bald shine
    if who == "bunty":
        c.move_to(-152, -40); c.curve_to(-175, -200, -60, -225, 0, -200); c.curve_to(40, -250, 120, -215, 95, -195)
        c.curve_to(165, -190, 170, -100, 150, -45); c.curve_to(110, -140, 20, -105, -30, -135); c.curve_to(-70, -100, -120, -120, -152, -40)
        rgb(c, L["hair"]); c.fill()
    elif who == "pappu":
        c.move_to(-160, -30); c.curve_to(-200, -240, 10, -300, 150, -235); c.curve_to(95, -225, 90, -215, 175, -150)
        c.curve_to(185, -100, 165, -50, 155, -30); c.curve_to(130, -150, -90, -100, -160, -30)
        rgb(c, L["hair"]); c.fill()
    else:
        for side in (-1, 1):
            for k in range(3): ell(c, side * (hw - 12), -55 + k * 30, 27, 25, L["hair"], 0)
        ell(c, -55, -135, 50, 20, "fff4e2", 0, -.45)
    # eyes
    wide = {"scared": 1.3, "dead": 1.4, "shock": 1.35, "smug": .8, "angry": .85}.get(mood, 1.0)
    blink = .1 if (t * 1.0 + len(who) * .7) % 2.7 < .1 else 1
    for side in (-1, 1):
        ex = side * 62
        ry = 44 * wide * blink
        if mood == "smug": ry *= .7
        ell(c, ex, -28, 45 * min(wide, 1.15), ry, "ffffff", 5)
        if blink == 1:
            pr = 6 if mood in ("dead", "shock") else (10 if mood == "scared" else 18)
            dx, dy = look
            if mood == "scared": dx += .25 * math.sin(t * 23)
            ell(c, ex + dx * 20, -28 + dy * 16, pr, pr, "15080c", 0)
            ell(c, ex + dx * 20 - 5, -34 + dy * 16, pr * .3, pr * .3, "ffffff", 0)
        # brows
        by = -100 - (wide - 1) * 60
        inner, outer = {"angry": (30, -16), "scared": (-30, 8), "dead": (-28, 8), "shock": (-14, -14),
                        "grin": (-8, -8)}.get(mood, (0, 0))
        if mood == "smug": inner, outer = (-30, -26) if side == 1 else (10, 0)
        stroke(c, [(ex - side * 38, by + inner), (ex, by + (inner + outer) / 2 - 10), (ex + side * 42, by + outer)],
               "d8d5d0" if who == "prin" else "1b1020", 19)
        if who in ("sir",):
            c.arc(ex, -28, 60, 0, TAU); rgb(c, "2b2030"); c.set_line_width(9); c.stroke()
    if who == "sir": stroke(c, [(-12, -38), (12, -38)], "2b2030", 9)
    # nose
    ell(c, 0, 25, 26, 30, shade, 0); ell(c, -7, 17, 9, 11, skin, 0)
    # mouth
    my = 88
    o = max(mouth, {"scared": .18, "dead": .55, "shock": .75}.get(mood, 0))
    if o > .08:
        mw = {"grin": 80, "smug": 72, "angry": 68, "shock": 42, "dead": 50}.get(mood, 58) + 8 * o
        mh = 12 + 58 * o
        ell(c, 0, my + 6, mw, mh, "47101c", 6)
        c.save(); c.scale(1, 1); c.arc(0, my + 6, 0, 0, 0); c.restore(); c.new_path()
        ell(c, 0, my + 6 + mh * .55, mw * .5, mh * .32, "e86b78", 0)
        if mh > 20: rrect(c, -mw * .6, my + 8 - mh * .88, mw * 1.2, min(18, mh * .35), 6, "ffffff", 0)
    elif mood in ("grin", "smug"):
        c.move_to(-75, my - 12); c.curve_to(-35, my + 55, 45, my + 50, 80, my - 25 if mood == "smug" else my - 12)
        c.close_path(); rgb(c, "ffffff"); c.fill_preserve(); rgb(c, "1b1020"); c.set_line_width(7); c.stroke()
    elif mood == "scared":
        stroke(c, [(-50, my), (-25, my - 12), (0, my + 4), (25, my - 12), (50, my)], "47101c", 9)
    elif mood == "angry":
        stroke(c, [(-55, my + 18), (0, my - 14), (55, my + 18)], "47101c", 11)
    else:
        stroke(c, [(-45, my), (0, my + 14), (45, my)], "47101c", 9)
    if who in ("sir", "prin"):
        tw = 9 * math.sin(t * 30) if mood == "angry" else 0
        for side in (-1, 1):
            ell(c, side * 42, 62 + side * tw * .4, 52, 19, "d8d5d0" if who == "prin" else "2a2028", 4, side * .18 - tw * .01)
    if mood in ("scared", "dead"):
        for k, sx in enumerate((-125, 128, 105)):
            yy = -105 + ((t * 130 + k * 55) % 150)
            c.move_to(sx, yy - 30); c.curve_to(sx + 24, yy + 2, sx + 14, yy + 18, sx, yy + 18)
            c.curve_to(sx - 14, yy + 18, sx - 24, yy + 2, sx, yy - 30)
            rgb(c, "9be0ff"); c.fill_preserve(); rgb(c, "1b1020"); c.set_line_width(4); c.stroke()
    c.restore()
    for (hx, hy, kind, ang) in hands:
        stroke(c, [(math.copysign(190, hx), 330), (math.copysign(260, hx), max(hy + 150, 260)), (hx, hy + 20)], "1b1020", 76)
        stroke(c, [(math.copysign(190, hx), 330), (math.copysign(260, hx), max(hy + 150, 260)), (hx, hy + 20)], L["shirt"], 62)
        hand(c, hx, hy, skin, kind, ang)
    c.restore()

def classroom(c, t, shift=0, dark=0.0):
    g = cairo.LinearGradient(0, 0, 0, H)
    g.add_color_stop_rgb(0, .98, .80, .45); g.add_color_stop_rgb(1, .80, .45, .30)
    c.set_source(g); c.paint()
    rrect(c, 60 + shift, 150, 600, 340, 14, "8a5a34", 6)
    rrect(c, 80 + shift, 170, 560, 300, 6, "24584a", 0)
    for k in range(5): stroke(c, [(120 + shift, 215 + k * 52), (120 + shift + 180 + (k * 97) % 250, 215 + k * 52)], "9fc4b4", 6)
    for x in (-70, 690): rrect(c, x + shift * 1.6, 200, 130, 250, 12, "bfe6f5", 8)
    rrect(c, -20, 830 + shift * .3, 760, 50, 10, "a4673c", 7)
    rrect(c, -20, 880, 760, 420, 0, "7c4a2c", 0)
    if dark: c.set_source_rgba(.05, 0, .1, dark); c.paint()

def burst(c, col1, col2, t, cx=360, cy=520):
    rgb(c, col1); c.paint()
    for k in range(18):
        a = k * TAU / 18 + t * .5
        c.move_to(cx, cy); c.arc(cx, cy, 1500, a, a + TAU / 36); c.close_path(); rgb(c, col2); c.fill()

def speaker(c, x, y, p):
    rrect(c, x - 75, y - 130, 150, 260, 22, "332a3a", 8)
    ell(c, x, y - 60, 34 + 8 * p, 34 + 8 * p, "8d86a0", 6); ell(c, x, y + 55, 52 + 14 * p, 52 + 14 * p, "8d86a0", 6)
    for k in range(3):
        if p > .1:
            c.arc(x, y, 130 + k * 45 + p * 20, -.6, .6); rgb(c, "ffffff"); c.set_line_width(12); c.stroke()

# ---------- shots ----------
def s1(c, t, m, d):  # Bunty panic close-up
    burst(c, "2b4a8f", "34589f", t)
    char(c, "bunty", 360, 560, 1.7 + .06 * t, "scared", m, t, hands=((-175, 250, "open", -.4), (175, 250, "open", .4)))

def s2(c, t, m, d):  # Pappu chill
    classroom(c, t, -20 * t)
    w = math.sin(t * 9) * .25
    char(c, "pappu", 350, 560, 1.35, "smug", m, t, hands=((235, 40 + 20 * math.sin(t * 9), "open", w),))
    rrect(c, 650, 500 + 20 * math.sin(t * 9), 70, 130, 14, "15151c", 6)

def s3(c, t, m, d):  # two shot, pointing
    classroom(c, t, 15 * t)
    char(c, "bunty", 525, 640, .95, "scared", 0, t, look=(-1, 0))
    char(c, "pappu", 190, 590, 1.0, "grin", m, t, look=(1, 0), hands=((245, 130 + 14 * math.sin(t * 14), "point", 1.45),))

def s4(c, t, m, d):  # phone recording
    burst(c, "3a1f4f", "472860", t * .4)
    char(c, "pappu", 360, 300, 1.05, "grin", m, t, look=(0, 1))
    c.save(); c.translate(360, 870); c.rotate(.03 * math.sin(t * 7))
    rrect(c, -200, -270, 400, 620, 46, "121218", 10); rrect(c, -176, -238, 352, 560, 22, "e8f2ea", 0)
    for k in (-1, 0, 1): ell(c, k * 62, -150 - (14 if k == 0 else 0), 34, 34, "7f8c99", 4)
    for k in range(17):
        h = 8 + abs(math.sin(t * 17 + k * 1.7)) * 120 * min(1, m * 2 + .1)
        stroke(c, [(-144 + k * 18, -h / 2), (-144 + k * 18, h / 2)], "1f9d61", 10)
    ell(c, 0, 190, 62 + 8 * math.sin(t * 8), 62 + 8 * math.sin(t * 8), "e53935", 7)
    c.restore()
    hand(c, 130, 1170, LOOK["pappu"]["skin"][0], "point", -.7)

def s5(c, t, m, d):  # snatch and send
    classroom(c, t, 40 * math.sin(t * 8) * max(0, 1 - t))
    x = 360 + 90 * math.sin(min(t, .5) * TAU * 2)
    char(c, "bunty", x, 540, 1.3, "shock", m, t, tilt=.12 * math.sin(t * 12),
         hands=((-120, 300, "open", .9), (130, 280, "open", -.9)))
    py = 920 - max(0, t - .7) * 900
    rrect(c, 300, py, 120, 210, 22, "121218", 7)
    if t > .7:
        for k in range(3): stroke(c, [(320 + k * 40, py + 240), (320 + k * 40, py + 370)], "ffffff", 12)

def s6(c, t, m, d):  # smile dies
    burst(c, "b8572e", "c4653a", 0)
    k = min(1, t / (d * .55))
    mood = "grin" if k < .4 else ("idle" if k < .8 else "dead")
    char(c, "pappu", 360, 570, 1.5 + .25 * k, mood, m, t if mood == "dead" else 0.4)
    if k >= .8: c.set_source_rgba(.2, .3, .6, .25); c.paint()

def s7(c, t, m, d):  # sir's phone buzzes
    classroom(c, t, 0, .15)
    mood = "idle" if t < .8 else "angry"
    char(c, "sir", 340, 520, 1.3 + .12 * max(0, t - .8), mood, 0, t, look=(.7, 1) if t < 1.6 else (0, 0))
    bx = 8 * math.sin(t * 60) if t < .9 else 0
    rrect(c, 500 + bx, 900, 130, 220, 24, "121218", 8); rrect(c, 516 + bx, 922, 98, 176, 10, "9ff0b8", 0)
    if t < 1.0:
        for k in range(3): stroke(c, [(660 + k * 18, 940 - k * 20), (660 + k * 18, 1070 + k * 20)], "ffffff", 9)

def s8(c, t, m, d):  # both freeze, souls leave
    burst(c, "3b3f66", "454a75", t * .2)
    for who, x in (("bunty", 190), ("pappu", 535)):
        c.save(); c.push_group()
        char(c, who, x, 520 - t * 130, .55, "dead", 0, t)
        c.pop_group_to_source(); c.paint_with_alpha(.4 if t > .15 else 0); c.restore()
    char(c, "bunty", 190, 790, .92, "dead", m, t, look=(1, 0))
    char(c, "pappu", 535, 810, .92, "dead", 0, t + .3, look=(-1, 0))

def s9(c, t, m, d):  # sir connects speaker
    classroom(c, t, -10 * t)
    speaker(c, 600, 480, 0)
    char(c, "sir", 300, 610, 1.3 + .05 * t, "smug", m, t,
         hands=((150 + 50 * min(1, t), 70, "point", .9),))
    stroke(c, [(510, 700), (690, 900), (610, 612)], "1b1020", 12)

def s10(c, t, m, d):  # speaker booms, class reacts
    sh = 14 * math.sin(t * 40) * m
    c.translate(sh, sh * .5)
    if t < d * .45:
        burst(c, "c62828", "d83a30", t * 2); speaker(c, 360, 600, .3 + m)
    else:
        classroom(c, t, 0)
        for i, (x, y, s) in enumerate(((140, 420, .48), (385, 390, .48), (615, 430, .48))):
            char(c, ("bunty", "pappu", "bunty")[i], x, y, s, "shock", 0, t + i, look=(0, 1))
        turn = min(1, max(0, t - d * .6) * 4)
        char(c, "bunty", 360, 850, 1.05, "dead", 0, t, look=(-turn, 0))

def s11(c, t, m, d):  # principal in doorway
    classroom(c, t, 0, .45)
    rrect(c, 130, 170, 460, 1100, 14, "fff0b8", 14)
    s = 1.05 + .3 * min(1, t / d)
    char(c, "prin", 360, 560, s, "angry", m, t)
    p = max(0, math.sin(t * 6))
    for a in range(8):
        an = a * TAU / 8 + t
        x, y = 360 - 55 * s + math.cos(an) * 30 * p, 560 - 135 * s + math.sin(an) * 30 * p
        stroke(c, [(360 - 55 * s, 560 - 135 * s), (x, y)], "ffffff", 6)

def s12(c, t, m, d):  # two bald heads close in
    k = min(1, t / 1.6)
    burst(c, "7a1020", "8c1828", t)
    char(c, "bunty", 360, 850, .9, "scared", 0, t, look=(math.sin(t * 6), -.6))
    char(c, "sir", -90 + 240 * k, 380, 1.0, "angry", m, t, look=(.8, .7), tilt=.18)
    char(c, "prin", 810 - 240 * k, 390, .95, "angry", 0, t, look=(-.8, .7), tilt=-.18)
    if t > d - .7: char(c, "bunty", 360, 640, 2.0, "dead", 0, t)

SHOTS = [  # fn, speaker, line, minimum seconds, lead-in
    (s1, "bunty", "भेनचोद, डिलीट कर उसको!", 2.0, .15),
    (s2, "pappu", "अरे लवड़े, चिल।", 1.7, .1),
    (s3, "pappu", "इस भोसड़ीवाले की हमेशा गांड फटी रहती है।", 2.4, .1),
    (s4, "pappu", "शर्मा टकलू, तेरी अटेंडेंस की माँ की...", 2.6, .1),
    (s5, "bunty", "किसको गया?", 1.8, .6),
    (s6, "pappu", "क्लास ग्रुप।", 2.2, 1.0),
    (s7, None, "", 2.3, 0),
    (s8, "bunty", "गए।", 2.0, .7),
    (s9, "sir", "सब सुनेंगे।", 2.4, .7),
    (s10, "note", "शर्मा टकलू!", 3.0, .2),
    (s11, "prin", "टकलू?", 2.6, 1.0),
    (s12, "sir", "बता बेटा, कौन सा वाला?", 3.8, .7),
]

# ---------- audio ----------
def env(n, k=6): return np.exp(-np.linspace(0, k, n))
def tone(f, d, k=6, v=.3):
    n = int(d * SR); return (np.sin(TAU * f * np.arange(n) / SR) * env(n, k) * v).astype(np.float32)
def whoosh(d=.35, v=.35):
    n = int(d * SR); a = np.random.default_rng(1).standard_normal(n).astype(np.float32)
    a = np.convolve(a, np.ones(25) / 25, "same"); return (a * np.sin(np.linspace(0, math.pi, n)) * v * 3).astype(np.float32)
def thud(v=.7):
    n = int(.4 * SR); f = np.linspace(140, 40, n)
    return (np.sin(TAU * np.cumsum(f) / SR) * env(n, 5) * v).astype(np.float32)
def slide(f0, f1, d, v=.22):
    n = int(d * SR); f = np.linspace(f0, f1, n)
    return (np.sin(TAU * np.cumsum(f) / SR) * v).astype(np.float32)

clips, starts, durs = [], [], []
t0 = 0.0
for i, (fn, who, line, mn, lead) in enumerate(SHOTS):
    a = say(who, line, i) if who else np.zeros(1, np.float32)
    if who == "note":
        e = a.copy(); e[int(.12 * SR):] += .5 * a[:-int(.12 * SR)]; a = np.clip(e * 1.2, -1, 1)
    d = max(mn, lead + len(a) / SR + .25)
    d = round(d * FPS) / FPS
    clips.append(a); starts.append(t0); durs.append(d); t0 += d
TOTAL = t0
mix = np.zeros(int(TOTAL * SR) + SR, np.float32)
def put(a, t, g=1.0):
    i = int(t * SR); n = min(len(a), len(mix) - i); mix[i:i+n] += a[:n] * g

for i, sh in enumerate(SHOTS):
    put(clips[i], starts[i] + sh[4])
    if i: put(whoosh(.22, .18), starts[i] - .1)
S = starts
put(thud(), S[0]); put(slide(300, 900, .25), S[4] + .7); put(tone(1320, .15), S[4] + .95)
put(slide(520, 180, 1.0, .15), S[5] + 1.0 - .8)
put(tone(1568, .5), S[6] + .05); put(tone(2093, .7), S[6] + .2); put(thud(.5), S[6] + .8)
put(slide(400, 1200, 1.2, .1), S[7] + .1); put(tone(880, .1), S[8] + .2)
put(thud(.9), S[9]); put(thud(1.0), S[10] + .05); put(tone(2600, .5, 5, .15), S[10] + .1)
for k in range(12): put(tone(65, .18, 4, .5), S[11] + k * .28)
put(thud(1.0), S[11] + durs[11] - .7)
for k in range(int(TOTAL / .5)):   # light comedy pluck bed
    if not (S[6] <= k * .5 < S[8] or k * .5 >= S[9]):
        put(tone([196, 247, 294, 247, 220, 262, 330, 262][k % 8], .3, 7, .09), k * .5)
mix = np.tanh(mix[:int(TOTAL * SR)] * 1.1)
with wave.open("/tmp/reel/mix.wav", "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
    w.writeframes((mix * 32000).astype(np.int16).tobytes())

# ---------- render ----------
ff = subprocess.Popen(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{W}x{H}", "-r", str(FPS),
    "-i", "-", "-i", "/tmp/reel/mix.wav", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
    "-c:a", "aac", "-b:a", "160k", "-shortest", OUT], stdin=subprocess.PIPE)
surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
for i, (fn, who, line, mn, lead) in enumerate(SHOTS):
    a = clips[i]; n = SR // FPS; peak = np.abs(a).max() + 1e-6
    for f in range(int(round(durs[i] * FPS))):
        t = f / FPS
        j = int((t - lead) * SR)
        m = 0.0
        if who and 0 <= j < len(a):
            m = min(1.0, float(np.sqrt(np.mean(a[j:j+n] ** 2))) / peak * 3)
        c = cairo.Context(surf)
        z = 1 + .12 * max(0, 1 - t / .18) + .012 * t   # zoom punch on each cut
        c.translate(W / 2, H * .45); c.scale(z, z); c.translate(-W / 2, -H * .45)
        fn(c, t, m, durs[i])
        surf.flush(); ff.stdin.write(bytes(surf.get_data()))
ff.stdin.close(); ff.wait()
print("total", round(TOTAL, 1), [round(x, 1) for x in durs], [round(x, 2) for x in starts])
