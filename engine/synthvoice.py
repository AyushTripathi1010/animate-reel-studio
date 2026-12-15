"""Text-driven synthetic voice for tests, proofs and previews (no TTS model, no GPU, deterministic).

The legacy goldens (tools/golden.py) use a buzz with one vowel colour per line. That is fine for "does the picture
change", but a mouth that follows such a buzz can only ever show one open shape, so the lip-sync check (skill §9:
closed / small / wide / round) cannot pass on it. This module reads the romanised dialogue (Hinglish / English)
letter by letter and synthesises a speech-like line with the formant synthesiser of engine/lipsync.py:

* vowels a / e / i / o / u (aa, ee, oo long; ai -> e, au / aw -> o; a final y -> i) -> formant vowels;
* m / b / p -> a lip-closed murmur;
* s, sh, ch, z, f, j, c, x -> a hiss (a fricative);
* t, d, k, g, q -> a short burst (silence then a short hiss);
* n, l, r, v, w, y, h -> short weak schwa transitions (so syllables join up like speech);
* spaces -> a 30 ms break; `,` -> 0.18 s; `.` `!` `?` -> 0.26 s; `...` / `--` -> 0.42 s pauses;
* a word in CAPITALS or followed by `!` is stressed: louder and higher pitched;
* the pitch falls slowly over a phrase (declination) and resets after a pause.

Voice by character: pitch and formant scale from the character's age / gender / kind (characters/*.yaml), or an
explicit `(f0, scale)`. Same text + same voice -> the same samples (bit-identical).

    from engine import synthvoice
    a = synthvoice.line("Kisko gaya?!", voice="bunty")         # float32 mono at engine.SR
    synthvoice.write_episode("samples/v2/horror_short.yaml", out_dir)   # one <shot id>.wav per spoken shot
"""
import re
from pathlib import Path

import numpy as np

from . import SR, ROOT

# (f0 Hz, formant scale) by age / gender; animals and creatures get their own colour
VOICES = {
    ("kid", "male"): (285.0, 1.24), ("kid", "female"): (300.0, 1.26), ("kid", "neutral"): (290.0, 1.25),
    ("teen", "male"): (165.0, 1.06), ("teen", "female"): (235.0, 1.18),
    ("young", "male"): (128.0, 1.0), ("young", "female"): (225.0, 1.16),
    ("adult", "male"): (112.0, .97), ("adult", "female"): (205.0, 1.14),
    ("old", "male"): (104.0, .96), ("old", "female"): (190.0, 1.12),
}
CREATURE = (175.0, 1.08)
ANIMAL = (240.0, 1.2)
DEFAULT = (128.0, 1.0)

VOWEL_S = .105          # a short vowel
LONG_S = .17            # aa / ee / oo
CLOSE_S = .065          # m / b / p murmur
FRIC_S = .07            # s / sh / ch
BURST_S = .045          # t / d / k / g: closure + release
SCHWA_S = .04           # n / l / r / ...
WORD_GAP = .03
PAUSES = {",": .18, ";": .2, ":": .2, ".": .26, "!": .26, "?": .26, "...": .42, "--": .42, "…": .42}
LEVEL, STRESS_LEVEL, WEAK_LEVEL = .42, .62, .22


def voice_of(who, root=None):
    """-> (f0, scale) for a character id (or an explicit tuple / None)."""
    if isinstance(who, (tuple, list)) and len(who) == 2:
        return float(who[0]), float(who[1])
    if not who:
        return DEFAULT
    try:
        from . import characters
        c = characters.load_character(str(who), root or ROOT)
    except Exception:       # noqa: BLE001 - unknown id: the default voice
        return DEFAULT
    kind = c.get("kind", "human")
    if kind == "animal":
        return ANIMAL
    if kind == "creature":
        return CREATURE
    return VOICES.get((c.get("age", "young"), c.get("gender", "male")), DEFAULT)


def _tokens(text):
    """-> [(word, trailing punctuation)]."""
    out = []
    for m in re.finditer(r"([A-Za-zÀ-ɏ']+)|(\.\.\.|--|…|[,;:.!?])", text):
        if m.group(1):
            out.append([m.group(1), ""])
        elif out:
            out[-1][1] += m.group(2)
        else:
            out.append(["", m.group(2)])
    return [(w, p) for w, p in out]


def segments(text):
    """-> [(kind, seconds, level)] for the synthesiser: kind in a e i o u (vowels), m (closure), s (hiss),
    '-' (silence); level scales the segment's loudness (stress)."""
    segs = []
    toks = _tokens(text)
    for wi, (word, punct) in enumerate(toks):
        stressed = "!" in punct or (len(word) > 1 and word.isupper())
        lv = STRESS_LEVEL if stressed else LEVEL
        w = word.lower().replace("'", "")
        i = 0
        while i < len(w):
            ch, nx = w[i], w[i + 1] if i + 1 < len(w) else ""
            pair = ch + nx
            if pair in ("aa", "ee", "oo", "ii", "uu"):
                segs.append(({"aa": "a", "ee": "i", "oo": "u", "ii": "i", "uu": "u"}[pair], LONG_S, lv))
                i += 2
                continue
            if pair == "ai":
                segs.append(("e", LONG_S * .9, lv))
                i += 2
                continue
            if pair in ("au", "aw", "ou"):
                segs.append(("o", LONG_S * .9, lv))
                i += 2
                continue
            if pair in ("sh", "ch", "kh", "ph", "th", "dh", "bh", "gh", "jh"):
                if ch in "bp":
                    segs.append(("m", CLOSE_S, lv))
                elif ch in "tdkg":
                    segs.append(("-", BURST_S * .6, lv))
                    segs.append(("s", BURST_S * .7, lv))
                else:
                    segs.append(("s", FRIC_S, lv))
                i += 2
                continue
            if ch in "aeiou":
                segs.append((ch, VOWEL_S, lv))
            elif ch == "y" and (i == len(w) - 1):
                segs.append(("i", VOWEL_S, lv))
            elif ch in "mbp":
                segs.append(("m", CLOSE_S, lv))
            elif ch in "szfjcxq":
                segs.append(("s", FRIC_S, lv))
            elif ch in "tdkg":
                segs.append(("-", BURST_S * .6, lv))
                segs.append(("s", BURST_S * .5, lv))
            else:                       # n l r v w y h: a weak, short schwa-like glide
                segs.append(("e" if ch in "yl" else "a", SCHWA_S, WEAK_LEVEL))
            i += 1
        gap = max((v for k, v in PAUSES.items() if k in punct), default=None) if punct else None
        if gap is not None:
            segs.append(("-", gap, 0.0))
        elif wi < len(toks) - 1:
            segs.append(("-", WORD_GAP, 0.0))
    while segs and segs[-1][0] == "-":
        segs.pop()
    return segs


def line(text, voice=None, sr=SR, lead=.15, tail=.15, root=None):
    """Synthesise one spoken line -> float32 mono at sr (lead / tail seconds of silence around it)."""
    from .lipsync import synth_segment
    f0, scale = voice_of(voice, root)
    segs = segments(text or "")
    if not segs:
        segs = [("a", .3, LEVEL)]
    parts = [np.zeros(int(lead * sr))]
    phrase_t = 0.0
    for k, (kind, d, lv) in enumerate(segs):
        if kind == "-":
            parts.append(np.zeros(int(d * sr)))
            if d >= .15:
                phrase_t = 0.0          # pitch resets after a pause
            continue
        # declination: the pitch falls ~12 % over a 2 s phrase; stress raises it 15 %
        pitch = f0 * (1.0 - .06 * min(phrase_t, 2.0)) * (1.15 if lv >= STRESS_LEVEL else 1.0)
        x = synth_segment(kind, d, sr, pitch, scale, seed=k, level=max(lv, .05))
        parts.append(x)
        phrase_t += d
    parts.append(np.zeros(int(tail * sr)))
    a = np.concatenate(parts).astype(np.float32)
    return np.clip(a, -.98, .98)


def write_episode(episode, out_dir, root=None, sr=SR):
    """Write one synthetic <shot id>.wav per spoken shot of an episode (path or dict) -> {shot id: path}."""
    import soundfile as sf
    from . import schema
    root = root or ROOT
    ep = schema.load_episode(episode, root) if isinstance(episode, (str, Path)) else \
        schema.normalize_episode(episode, root)
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = {}
    for s in ep["shots"]:
        if s.get("speaker") and (s.get("dialogue") or "").strip():
            p = out_dir / f"{s['id']}.wav"
            sf.write(str(p), line(s["dialogue"], s["speaker"], sr, root=root), sr)
            out[s["id"]] = p
    return out
