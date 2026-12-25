"""G11 / S16 sound for format-2 episodes: stems, ducking, ambience per location, action sounds, beat grid, silence
before the climax, the final -14 LUFS / -1.5 dBTP master.

Everything is generated in code (numpy / scipy), loaded from user files, or taken from My sounds
(engine/soundlib.py); sounds marked copied are never mixed in: they become cues (<video>.cues.txt).

Stems (each a mono float array at engine.SR, all the length of the episode; their sum is the master mix exactly):

    voice     the spoken lines (styled, censored, voice fx)
    music     the music bed (preset `music`, a user file or the synth), ducked under the voice
    ambience  one generated bed per location (`locations/<id>.yaml ambience:`, else from the location's tags),
              cross-faded at the audio cut (a sound lead brings the next place's air in early), ducked under the voice
    sfx       shot `sfx:` and the transition sounds (whoosh on a whip, hit on a smash cut)
    foley     sounds of visible actions: footsteps on every foot plant of a walk (and the soft steps of a turn on the
              spot), contact actions (tap, pats, plop, creak), a door prop that opens or shuts, a phone prop that
              buzzes, a hit on every camera shake, thunder on lightning

Rules (skill section 11, docs/SKILL_GAP_ANALYSIS.md 11.1-11.3):
* voice is loudest: music and ambience are ducked `duck_db` (default 10 dB) under the voice (look-ahead, held over
  short gaps); then a priority pass makes every line window voice >= (all other stems together) + `voice_lu` (6 LU)
  + `voice_margin`, by lowering only the other stems in that window (an sfx or a footstep under a line is capped)
* silence before the climax: a shot marked `sound: {climax: true}` (or episode `sound: {climax: <shot id>}`) gets
  `climax_quiet` s (default 0.7, skill: 0.4-1 s) of near silence (-40 dB on every stem) before its cut; the shot
  before it holds that much longer, so no line is cut. The climax can land with a hit (`climax: {hit: boom}`)
* beat grid: the synth bed's note grid, or librosa beat tracking (numpy fallback) on a music file, with half / double
  tempo corrected into 80-160 BPM and each beat refined onto its onset. `snap: [cuts, sfx]` (episode / preset) or
  `sound: {snap: beat}` (shot) / sfx `snap: beat` moves a cut or an sfx onto the nearest beat within `snap_window`
* master: the stem sum normalised to the preset `mix` (-14 LUFS, true peak <= -1.5 dBTP, look-ahead limiter); the same
  gain curve is applied to every stem

Settings: DEFAULTS < preset `direction.sound` < episode `sound:`. Shot `sound:` keys: ambience (id | auto | none),
climax (true | {quiet, hit}), snap (beat), events (false = no automatic action sounds in this shot).
"""
import copy
import math
import zlib

import numpy as np

from . import SR

STEMS = ("voice", "music", "ambience", "sfx", "foley")
VERSION = 1

# catalog ids (pack kit `sound.ambience`); every one is generated in code below
AMBIENCE = ["classroom", "office", "home", "street", "metro", "train", "station", "market", "forest", "jungle",
            "temple", "ashram", "river", "rain", "night", "wind", "crowd", "cafe", "hospital", "rooftop", "drone"]
# the names the shipped location files use, and other spellings, -> catalog id
AMBIENCE_ALIASES = {
    "classroom-murmur": "classroom", "school": "classroom", "college": "classroom",
    "office-hum": "office", "work": "office",
    "home-room-tone": "home", "room-tone": "home", "room": "home", "family": "home", "kids": "home",
    "street-traffic": "street", "traffic": "street", "city": "street", "city-plaza": "street", "road": "street",
    "metro-coach": "metro", "transport": "metro", "bus": "metro",
    "metro-station": "station", "platform": "station", "railway": "station",
    "chai-stall": "market", "bazaar": "market", "food": "market", "shop": "market",
    "nature": "forest", "park": "forest", "park-evening": "forest", "garden": "forest", "dawn-birds": "rooftop",
    "birds": "forest", "mountains": "wind", "mountain-wind": "wind", "storm": "rain",
    "temple-bells": "temple", "mythology": "temple", "mandir": "temple",
    "hospital-corridor": "hospital", "clinic": "hospital",
    "stadium-morning": "crowd", "stadium": "crowd", "sports": "crowd", "party": "crowd",
    "horror-wind": "wind", "horror-drone": "drone", "horror": "drone", "haunted": "drone",
    "evening": "night", "crickets": "night", "coffee": "cafe", "restaurant": "cafe", "ghat": "river",
}
# location tags -> ambience (first match in this order)
TAG_ORDER = ["horror", "hospital", "metro", "train", "station", "temple", "ashram", "school", "college", "office",
             "market", "food", "street", "city", "rooftop", "park", "mountains", "nature", "forest", "jungle", "river",
             "rain", "night", "sports", "home", "kids", "family", "indoor"]
TAG_AMBIENCE = {"horror": "drone", "hospital": "hospital", "metro": "metro", "train": "train", "station": "station",
                "temple": "temple", "ashram": "ashram", "school": "classroom", "college": "classroom",
                "office": "office", "market": "market", "food": "market", "street": "street", "city": "street",
                "rooftop": "rooftop", "park": "forest", "mountains": "wind", "nature": "forest", "forest": "forest",
                "jungle": "jungle", "river": "river", "rain": "rain", "night": "night", "sports": "crowd",
                "home": "home", "kids": "home", "family": "home", "indoor": "home"}
# legacy (format-1 drawn) backgrounds -> ambience
LEGACY_AMBIENCE = {"classroom": "classroom", "street": "street", "home": "home", "office": "office",
                   "night-room": "night", "forest": "forest", "temple": "temple", "dark-corridor": "drone",
                   "abandoned-house": "wind", "rooftop-sunrise": "rooftop", "track": "crowd", "gym": "office",
                   "mountains": "wind", "stage": "crowd", "sky": "wind"}

DEFAULTS = {
    "duck_db": 10.0,          # music and ambience under the voice (skill gap 11.1: 6-10 dB)
    "duck_attack": .04,       # s: the duck is fully down this long before the first syllable (look-ahead)
    "duck_release": .35,      # s: back up after the line
    "duck_hold": .3,          # s: gaps between words shorter than this keep the duck down (no pumping)
    "voice_lu": 6.0,          # gate: voice >= all other stems together + this, in every line window
    "voice_margin": 1.5,      # the priority pass aims this many LU past voice_lu
    "ambience_lu": 20.0,      # the ambience bed this far below the voice (before ducking)
    "ambience": True,         # ambience per location
    "events": True,           # automatic action sounds (footsteps, door, phone buzz, hits, thunder)
    "footsteps": True,
    "stems": True,            # write <video>.stems/<stem>.wav and <video>.sound.json
    "climax_quiet": .7,       # s of silence before a climax cut (skill: 0.4-1 s pause before the biggest moment)
    "quiet_db": -40.0,        # level of that silence (every stem)
    "snap": [],               # "cuts" and/or "sfx": snap them onto the music's beat grid
    "snap_window": .25,       # s: the furthest a cut / sfx moves to reach a beat
    "xfade": .08,             # s: ambience cross-fade at a change of place
    "foley_gain": 1.0,        # all action sounds
}
SNAP_KINDS = ("cuts", "sfx")
SHOT_SOUND_KEYS = {"ambience", "climax", "snap", "events"}
EP_SOUND_KEYS = set(DEFAULTS) | {"climax"}
CLIMAX_KEYS = {"quiet", "hit"}
TEMPO_RANGE = (80.0, 160.0)   # beat grid: a tempo outside is taken as a half / double detection and corrected


# ------------------------------------------------------------------ settings
def _num(v, default, lo=None, hi=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(x):
        return default
    if lo is not None:
        x = max(lo, x)
    if hi is not None:
        x = min(hi, x)
    return x


def _snap_list(v):
    if v in (None, False, "off", "none"):
        return []
    if v is True:
        return list(SNAP_KINDS)
    if isinstance(v, str):
        v = [v]
    return [str(x) for x in v if str(x) in SNAP_KINDS] if isinstance(v, (list, tuple)) else []


def settings(R):
    """Sound settings: DEFAULTS < preset `direction.sound` < episode `sound:`."""
    out = copy.deepcopy(DEFAULTS)
    dr = (R.get("preset") or {}).get("direction")
    for src in ((dr or {}).get("sound") if isinstance(dr, dict) else None, (R.get("ep") or {}).get("sound")):
        if isinstance(src, dict):
            for k, v in src.items():
                if k in DEFAULTS:
                    out[k] = v
    out["snap"] = _snap_list(out.get("snap"))
    for k, lo, hi in (("duck_db", 0.0, 24.0), ("voice_lu", 0.0, 20.0), ("voice_margin", 0.0, 6.0),
                      ("ambience_lu", 6.0, 40.0), ("climax_quiet", .2, 2.0), ("quiet_db", -80.0, -12.0),
                      ("snap_window", 0.0, 1.0), ("xfade", 0.0, .5), ("foley_gain", 0.0, 4.0),
                      ("duck_attack", 0.0, .3), ("duck_release", .02, 2.0), ("duck_hold", 0.0, 1.0)):
        out[k] = _num(out.get(k), DEFAULTS[k], lo, hi)
    for k in ("ambience", "events", "footsteps", "stems"):
        out[k] = out.get(k) is not False
    return out


def shot_sound(shot):
    s = shot.get("sound")
    return s if isinstance(s, dict) else {}


# ------------------------------------------------------------------ loudness (ITU BS.1770 / EBU R128)
def k_weight(a, sr=SR):
    """BS.1770 K-weighting (shelf + high-pass biquads, coefficients for any rate)."""
    from scipy.signal import lfilter
    f0, G, Q = 1681.974450955533, 3.999843853973347, .7071752369554196
    K = math.tan(math.pi * f0 / sr)
    Vh = 10 ** (G / 20)
    Vb = Vh ** .4996667741545416
    a0 = 1 + K / Q + K * K
    b1 = [(Vh + Vb * K / Q + K * K) / a0, 2 * (K * K - Vh) / a0, (Vh - Vb * K / Q + K * K) / a0]
    a1 = [1.0, 2 * (K * K - 1) / a0, (1 - K / Q + K * K) / a0]
    f0, Q = 38.13547087602444, .5003270373238773
    K = math.tan(math.pi * f0 / sr)
    b2 = [1.0, -2.0, 1.0]
    a2 = [1.0, 2 * (K * K - 1) / (1 + K / Q + K * K), (1 - K / Q + K * K) / (1 + K / Q + K * K)]
    return lfilter(b2, a2, lfilter(b1, a1, np.asarray(a, np.float64)))


def lu(p):
    """Mean square (K-weighted) -> LUFS."""
    return -0.691 + 10 * math.log10(max(float(p), 1e-20))


def block_powers(kw, sr=SR, block=.4, hop=.1):
    """Mean square of each `block` s window every `hop` s of a K-weighted signal -> array (one block for a shorter
    signal)."""
    n, h = int(block * sr), int(hop * sr)
    x2 = np.asarray(kw, np.float64) ** 2
    if len(x2) <= n:
        return np.array([float(x2.mean()) if len(x2) else 0.0])
    cs = np.concatenate([[0.0], np.cumsum(x2)])
    st = np.arange(0, len(x2) - n + 1, h)
    return (cs[st + n] - cs[st]) / n


def integrated(a, sr=SR):
    """Gated integrated loudness (BS.1770-4: 400 ms blocks, 75 % overlap, -70 LUFS absolute and -10 LU relative
    gate) of a mono signal -> LUFS (-inf for silence)."""
    p = block_powers(k_weight(a, sr), sr)
    L = np.array([lu(x) for x in p])
    keep = p[L > -70]
    if not len(keep):
        return float("-inf")
    rel = lu(keep.mean()) - 10
    keep = p[(L > -70) & (L > rel)]
    return lu(keep.mean()) if len(keep) else float("-inf")


def voiced_compare(voice, other, sr=SR, rel_db=20.0):
    """Voice vs everything else in one line window: K-weighted 400 ms blocks (100 ms hop; a window under 400 ms is
    one block); the blocks where the voice is within rel_db of its loudest block count. -> (voice LUFS, other LUFS)
    as the power mean over those blocks."""
    pv = block_powers(k_weight(voice, sr), sr)
    po = block_powers(k_weight(other, sr), sr)
    m = min(len(pv), len(po))
    pv, po = pv[:m], po[:m]
    if not m or pv.max() <= 0:
        return float("-inf"), (lu(po.mean()) if m else float("-inf"))
    sel = pv >= pv.max() * 10 ** (-rel_db / 10)
    return lu(pv[sel].mean()), lu(po[sel].mean())


# ------------------------------------------------------------------ synthesis helpers
def _rng(*key):
    return np.random.default_rng(zlib.crc32("|".join(str(k) for k in key).encode()))


def _sos(kind, f, order=2):
    from scipy.signal import butter
    return butter(order, f, btype=kind, fs=SR, output="sos")


def _filt(x, kind, f, order=2):
    from scipy.signal import sosfilt
    return sosfilt(_sos(kind, f, order), x)


def _norm_rms(x, rms):
    r = float(np.sqrt(np.mean(np.asarray(x, np.float64) ** 2))) if len(x) else 0.0
    return x * (rms / r) if r > 1e-12 else x


def _pink(n, rng):
    """1/f noise by spectral shaping, unit RMS."""
    w = rng.standard_normal(n)
    X = np.fft.rfft(w)
    f = np.arange(len(X), dtype=np.float64)
    f[0] = 1.0
    y = np.fft.irfft(X / np.sqrt(f), n)
    return _norm_rms(y, 1.0)


def _brown(n, rng):
    from scipy.signal import lfilter
    y = lfilter([1.0], [1.0, -.997], rng.standard_normal(n))
    return _norm_rms(y - y.mean(), 1.0)


def _env(n, rng, rate, lo, hi):
    """Smooth random envelope between lo and hi, about `rate` new values per second (cosine interpolation)."""
    k = max(2, int(n / SR * rate) + 2)
    v = rng.uniform(lo, hi, k)
    x = np.linspace(0, k - 1, n)
    i = np.minimum(np.floor(x).astype(int), k - 2)
    w = (1 - np.cos(np.pi * (x - i))) / 2
    return v[i] * (1 - w) + v[i + 1] * w


def _times(n, rng, every, first=None):
    """Random event times (s) with mean spacing `every` (exponential gaps, at least every/4 apart)."""
    out, t = [], (rng.uniform(min(.2, every / 2), every) if first is None else first)
    total = n / SR
    while t < total:
        out.append(t)
        t += max(every / 4, rng.exponential(every))
    return out


def _put(out, clip, t):
    i = int(t * SR)
    if i < 0:
        clip, i = clip[-i:], 0
    m = min(len(clip), len(out) - i)
    if m > 0:
        out[i:i + m] += clip[:m]


def _dec(n, tau):
    return np.exp(-np.arange(n) / (tau * SR))


def _attack(x, ms=.5):
    k = max(1, int(ms / 1000 * SR))
    x = np.array(x, np.float64)
    x[:k] *= np.linspace(0, 1, k)
    return x


def _tone(f, n, phase=0.0):
    return np.sin(2 * np.pi * f * np.arange(n) / SR + phase)


def _sweep(f0, f1, n):
    f = np.linspace(f0, f1, n)
    return np.sin(2 * np.pi * np.cumsum(f) / SR)


# ------------------------------------------------------------------ ambience components (all deterministic)
def _room(n, rng, cut=900):
    return _filt(_pink(n, rng), "lowpass", cut) * _env(n, rng, .3, .85, 1.1)


def _hum(n, rng, f=50.0):            # mains hum: India runs at 50 Hz
    t = np.arange(n) / SR
    return sum(np.sin(2 * np.pi * f * h * t + rng.uniform(0, 6)) / h ** 1.5 for h in (1, 2, 3, 4))


def _fan(n, rng):
    """Ceiling fan: a soft whoosh with a blade-pass flutter (about 4 Hz) and a faint motor hum."""
    t = np.arange(n) / SR
    air = _filt(_pink(n, rng), "bandpass", [120, 1600]) * (1 + .1 * np.sin(2 * np.pi * rng.uniform(3.6, 4.6) * t))
    return air + .12 * _hum(n, rng)


def _babble(n, rng, voices=8, lo=180, hi=2600, rate=4.2):
    """A room of distant voices: each a pitched buzz with a syllable rhythm and phrase gaps."""
    acc = np.zeros(n)
    for _ in range(voices):
        f0 = rng.uniform(100, 260) * (1 + .06 * _env(n, rng, 2, -1, 1))
        ph = np.cumsum(f0) / SR
        buzz = 2 * (ph - np.floor(ph)) - 1          # a sawtooth: every harmonic, filtered below
        syl = _env(n, rng, 2 * rate * rng.uniform(.8, 1.2), 0.0, 1.0) ** 2      # syllables, not a metronome
        phrase = (_env(n, rng, rng.uniform(.4, .9), -1.0, 1.4) > 0).astype(np.float64)
        phrase = _filt(phrase, "lowpass", 8)
        acc += buzz * syl * np.clip(phrase, 0, 1) * rng.uniform(.5, 1.0)
    acc = _filt(acc, "bandpass", [lo, hi])
    acc = acc + .25 * _filt(rng.standard_normal(n), "bandpass", [lo, hi]) * np.std(acc)
    return _filt(acc, "lowpass", 2200)        # distance


def _chirp(rng):
    """One bird phrase: 2-5 quick FM chirps."""
    parts = []
    base = rng.uniform(2600, 5200)
    for _ in range(int(rng.integers(2, 6))):
        n = int(rng.uniform(.04, .11) * SR)
        f0, f1 = base * rng.uniform(.8, 1.1), base * rng.uniform(1.0, 1.4)
        c = _sweep(f0, f1, n) * np.sin(np.pi * np.arange(n) / n) ** 2
        parts += [c, np.zeros(int(rng.uniform(.03, .09) * SR))]
    return np.concatenate(parts)


def _birds(n, rng, every=2.5):
    out = np.zeros(n)
    for t in _times(n, rng, every):
        _put(out, _chirp(rng) * rng.uniform(.4, 1.0), t)
    return out


def _crickets(n, rng):
    out = np.zeros(n)
    for f, every in ((rng.uniform(4200, 4800), .55), (rng.uniform(3700, 4100), .8)):
        k = int(.012 * SR)
        pulse = _tone(f, k) * np.sin(np.pi * np.arange(k) / k)
        for t in _times(n, rng, every, first=rng.uniform(0, .5)):
            for j in range(int(rng.integers(3, 6))):
                _put(out, pulse, t + j * .028)
    return out


def _horn(rng):
    """A desi traffic horn: a two-tone square-ish 'peep', sometimes twice."""
    f = rng.uniform(360, 470)
    n = int(rng.uniform(.18, .45) * SR)
    ph = 2 * np.pi * f * np.arange(n) / SR
    h = sum(np.sin(k * ph) / k for k in (1, 3, 5)) + .7 * sum(np.sin(k * ph * 1.26) / k for k in (1, 3, 5))
    h = _filt(h * np.minimum(1, np.minimum(np.arange(n), n - np.arange(n)) / (.01 * SR)), "lowpass", 2400)
    if rng.random() < .45:
        h = np.concatenate([h, np.zeros(int(.09 * SR)), h * .9])
    return h


def _passby(rng):
    n = int(rng.uniform(2.0, 4.0) * SR)
    x = _filt(_brown(n, rng) + .3 * _pink(n, rng), "bandpass", [70, 1200])
    w = np.exp(-((np.arange(n) - n / 2) / (n / 5)) ** 2)
    return x * w


def _traffic(n, rng):
    out = _filt(_brown(n, rng), "lowpass", 400) * _env(n, rng, .4, .6, 1.2) * .9
    for t in _times(n, rng, 3.0):
        _put(out, _passby(rng) * rng.uniform(.4, 1.0), t)
    for t in _times(n, rng, 6.5):
        _put(out, _horn(rng) * rng.uniform(.12, .3), t)
    return out


def _bell(f, dur=3.0, decay=1.2):
    k = int(dur * SR)
    return sum(w * _tone(f * m, k) * _dec(k, decay / (1 + m * .3)) for m, w in ((1, 1), (2.76, .5), (5.4, .25), (8.9, .1)))


def _clinks(n, rng, every):
    out = np.zeros(n)
    for t in _times(n, rng, every):
        k = int(.15 * SR)
        _put(out, _tone(rng.uniform(2400, 4200), k) * _dec(k, .025) * rng.uniform(.2, .6), t)
    return out


def _keys(n, rng, every=2.0):
    out = np.zeros(n)
    for t in _times(n, rng, every):
        for j in range(int(rng.integers(3, 12))):
            k = int(.006 * SR)
            _put(out, _filt(rng.standard_normal(k), "highpass", 1800) * _dec(k, .0015) * rng.uniform(.15, .35),
                 t + j * rng.uniform(.08, .16))
    return out


def _chime(rng):
    k = int(1.6 * SR)
    a = _bell(659.3, 1.6, .9)[:k]
    b = _bell(523.3, 1.6, .9)[:k]
    out = np.zeros(int(2.2 * SR))
    _put(out, a, 0.0)
    _put(out, b, .45)
    return out


def _clacks(n, rng, every=.95):
    out = np.zeros(n)
    k = int(.08 * SR)
    hit = _filt(rng.standard_normal(k), "bandpass", [150, 1400]) * _dec(k, .012)
    t = .3
    while t < n / SR:
        _put(out, hit, t)
        _put(out, hit * .8, t + .13)
        t += every * rng.uniform(.97, 1.03)
    return out


def _water(n, rng):
    bub = _filt(rng.standard_normal(n), "bandpass", [400, 3200]) * \
        np.clip(_filt(rng.standard_normal(n), "lowpass", 25) * 4, 0, None)
    flow = _filt(_pink(n, rng), "lowpass", 700)
    return .6 * bub + flow


def _rain(n, rng):
    hiss = _filt(_pink(n, rng), "highpass", 900) * _env(n, rng, .3, .8, 1.1)
    drops = np.zeros(n)
    k = int(.004 * SR)
    clip = _filt(rng.standard_normal(k), "highpass", 2000) * _dec(k, .001)
    for t in _times(n, rng, .03):
        _put(drops, clip * rng.uniform(.1, .5), t)
    return hiss + drops


def _gusts(n, rng):
    return _filt(_brown(n, rng), "bandpass", [90, 900]) * _env(n, rng, .35, .25, 1.0)


def _tanpura(n, rng):
    """A soft drone: Pa, Sa', Sa', Sa plucked in turn, each ringing long (a tanpura-like bed, original)."""
    out = np.zeros(n)
    sa = rng.uniform(128, 142)
    seq = (sa * 1.5, sa * 2, sa * 2, sa)
    k = int(3.5 * SR)
    t, j = .1, 0
    while t < n / SR:
        f = seq[j % 4]
        ph = 2 * np.pi * f * np.arange(k) / SR
        s = sum(np.sin(h * ph) / h ** 1.3 for h in range(1, 10)) * _dec(k, 1.4)
        _put(out, _filt(s, "lowpass", 1800), t)
        t += .9
        j += 1
    return out


def _monitor(n, rng):
    out = np.zeros(n)
    k = int(.09 * SR)
    b = _tone(960, k) * np.sin(np.pi * np.arange(k) / k)
    t = rng.uniform(.1, .9)
    while t < n / SR:
        _put(out, b, t)
        t += 1.0
    return out


def _creak_amb(rng):
    k = int(rng.uniform(.6, 1.2) * SR)
    f = np.linspace(rng.uniform(260, 340), rng.uniform(170, 220), k)
    ph = 2 * np.pi * np.cumsum(f) / SR
    rasp = np.sign(np.sin(ph)) * (1 + .5 * rng.standard_normal(k))
    return _filt(rasp, "bandpass", [200, 2200]) * np.sin(np.pi * np.arange(k) / k) ** 2


def _cooker(rng):
    """A distant pressure-cooker whistle (a desi kitchen in the next room)."""
    k = int(1.6 * SR)
    t = np.arange(k) / SR
    f = 2300 + 120 * np.sin(2 * np.pi * 7 * t)
    tone = np.sin(2 * np.pi * np.cumsum(f) / SR)
    hiss = _filt(rng.standard_normal(k), "bandpass", [1800, 3200])
    e = np.minimum(1, t / .5) * np.minimum(1, (1.6 - t) / .2)
    return _filt((tone * .6 + hiss * .5) * e, "lowpass", 2800)


def _drone(n, rng):
    t = np.arange(n) / SR
    lfo = .7 + .3 * np.sin(2 * np.pi * .07 * t)
    low = (np.sin(2 * np.pi * 55 * t) + .8 * np.sin(2 * np.pi * 55.6 * t) + .3 * np.sin(2 * np.pi * 110.4 * t)) * lfo
    swell = _filt(_brown(n, rng), "lowpass", 300) * _env(n, rng, .15, .2, 1.0)
    out = .5 * low + swell
    for tt in _times(n, rng, 9.0, first=rng.uniform(3, 7)):
        _put(out, _creak_amb(rng) * .35, tt)
    return out


def _sporadic(n, rng, fn, every, lo, hi, first=None):
    out = np.zeros(n)
    for t in _times(n, rng, every, first):
        _put(out, fn(rng) * rng.uniform(lo, hi), t)
    return out


def _mix(parts):
    """[(signal, rms or None, peak or None)]: beds are set by RMS, sporadic events by peak, then summed."""
    out = None
    for x, rms, peak in parts:
        if rms is not None:
            x = _norm_rms(x, rms)
        elif peak is not None:
            m = float(np.abs(x).max()) if len(x) else 0.0
            x = x * (peak / m) if m > 1e-12 else x
        out = x if out is None else out + x
    return out


def ambience(aid, n, seed="reel"):
    """Generate `n` samples of ambience `aid` (a catalog id; aliases resolved), float64, unnormalised."""
    aid = resolve_ambience(aid)
    rng = _rng("amb", aid, seed)
    if aid is None:
        return np.zeros(n)
    R_ = rng
    if aid == "classroom":
        return _mix([(_fan(n, R_), .05, None), (_babble(n, R_, 10), .06, None), (_room(n, R_), .02, None)])
    if aid == "office":
        return _mix([(_room(n, R_, 1200), .05, None), (_hum(n, R_), .006, None), (_keys(n, R_), None, .12),
                     (_babble(n, R_, 3, rate=3.5), .012, None)])
    if aid == "home":
        return _mix([(_fan(n, R_), .045, None), (_room(n, R_), .02, None), (_birds(n, R_, 5.0), None, .05),
                     (_sporadic(n, R_, _cooker, 40.0, .8, 1.0, first=R_.uniform(10, 18)), None, .035)])
    if aid == "street":
        return _mix([(_traffic(n, R_), .07, None), (_babble(n, R_, 4, hi=2000), .015, None)])
    if aid == "metro":
        return _mix([(_filt(_brown(n, R_), "lowpass", 220), .08, None),
                     (_filt(_pink(n, R_), "bandpass", [800, 5000]), .015, None), (_clacks(n, R_, 1.3), None, .1),
                     (_sporadic(n, R_, _chime, 22.0, .9, 1.0, first=R_.uniform(6, 12)), None, .06)])
    if aid == "train":
        return _mix([(_filt(_brown(n, R_), "lowpass", 260), .08, None), (_clacks(n, R_, .95), None, .35)])
    if aid == "station":
        return _mix([(_babble(n, R_, 16, hi=2200), .06, None), (_room(n, R_, 600), .03, None),
                     (_sporadic(n, R_, _chime, 18.0, .9, 1.0, first=R_.uniform(4, 9)), None, .08)])
    if aid == "market":
        return _mix([(_babble(n, R_, 14), .07, None), (_clinks(n, R_, 2.5), None, .08),
                     (_sporadic(n, R_, _horn, 9.0, .5, 1.0), None, .05)])
    if aid == "forest":
        return _mix([(_gusts(n, R_), .03, None), (_birds(n, R_, 1.6), None, .12),
                     (_filt(_pink(n, R_), "highpass", 2500), .004, None)])
    if aid == "jungle":
        t = np.arange(n) / SR
        cicada = _filt(R_.standard_normal(n), "bandpass", [5000, 7500]) * \
            (.5 + .5 * np.sin(2 * np.pi * 42 * t)) * _env(n, R_, .2, .2, 1.0)
        return _mix([(cicada, .02, None), (_birds(n, R_, 1.0), None, .14), (_gusts(n, R_), .025, None)])
    if aid == "temple":
        return _mix([(_tanpura(n, R_), .03, None), (_birds(n, R_, 4.0), None, .05),
                     (_sporadic(n, R_, lambda r: _bell(r.uniform(560, 720), 3.0, 1.0), 7.0, .7, 1.0,
                                first=R_.uniform(.5, 3)), None, .14), (_room(n, R_, 700), .015, None)])
    if aid == "ashram":
        return _mix([(_birds(n, R_, 2.2), None, .1), (_gusts(n, R_), .02, None), (_water(n, R_), .012, None),
                     (_sporadic(n, R_, lambda r: _bell(r.uniform(600, 700), 3.0, 1.2), 16.0, .8, 1.0,
                                first=R_.uniform(3, 8)), None, .07)])
    if aid == "river":
        return _mix([(_water(n, R_), .06, None), (_birds(n, R_, 3.5), None, .06)])
    if aid == "rain":
        return _mix([(_rain(n, R_), .06, None), (_filt(_brown(n, R_), "lowpass", 160), .02, None)])
    if aid == "night":
        return _mix([(_crickets(n, R_), None, .08), (_gusts(n, R_), .012, None), (_room(n, R_, 500), .01, None)])
    if aid == "wind":
        return _mix([(_gusts(n, R_), .07, None), (_filt(_pink(n, R_), "bandpass", [600, 3000]) *
                                                  _env(n, R_, .5, .1, 1.0), .01, None)])
    if aid == "crowd":
        return _mix([(_babble(n, R_, 24, hi=2400), .08, None), (_room(n, R_, 500), .02, None)])
    if aid == "cafe":
        return _mix([(_babble(n, R_, 8), .05, None), (_clinks(n, R_, 1.8), None, .1),
                     (_filt(R_.standard_normal(n), "bandpass", [1500, 4500]) * _env(n, R_, .2, 0, 1) ** 4, .006,
                      None)])
    if aid == "hospital":
        return _mix([(_room(n, R_, 1500), .04, None), (_hum(n, R_), .004, None), (_monitor(n, R_), None, .05),
                     (_babble(n, R_, 3, rate=3.0), .01, None)])
    if aid == "rooftop":
        return _mix([(_gusts(n, R_), .04, None), (_filt(_traffic(n, R_), "lowpass", 600), .025, None),
                     (_birds(n, R_, 2.8), None, .08)])
    if aid == "drone":
        return _mix([(_drone(n, R_), .05, None)])
    return np.zeros(n)


def resolve_ambience(v):
    """An ambience name (catalog id, location-file name or alias) -> catalog id, or None ('none' / unknown)."""
    if v in (None, False, "", "none", "off"):
        return None
    s = str(v).strip().lower().replace("_", "-").replace(" ", "-")
    if s in AMBIENCE:
        return s
    if s in AMBIENCE_ALIASES:
        return AMBIENCE_ALIASES[s]
    head = s.split("-")[0]
    if head in AMBIENCE:
        return head
    return AMBIENCE_ALIASES.get(head)


def known_ambience(v):
    return v in ("auto", "none") or resolve_ambience(v) is not None


def location_ambience(bg):
    """The ambience of a location / background id -> catalog id or None (abstract backgrounds: burst, plain)."""
    if not bg:
        return None
    from . import locations
    if locations.has(bg):
        loc = locations.get(bg) or {}
        a = resolve_ambience(loc.get("ambience"))
        if a:
            return a
        tags = set(loc.get("tags") or [])
        for t in TAG_ORDER:
            if t in tags:
                return TAG_AMBIENCE[t]
        fb = loc.get("fallback")
        if fb and fb != bg and fb in LEGACY_AMBIENCE:
            return LEGACY_AMBIENCE[fb]
        return None
    return LEGACY_AMBIENCE.get(bg)


def shot_ambience(R, shot, bg=None):
    """Ambience id for a shot (or one of its phases / panes with background bg)."""
    ss = shot_sound(shot)
    v = ss.get("ambience", "auto")
    if v in (None, "none", False):
        return None
    if v != "auto" and v is not True:
        return resolve_ambience(v)
    return location_ambience(bg if bg is not None else shot.get("background"))


# ------------------------------------------------------------------ foley (sounds of actions)
SURFACES = ("wood", "tile", "metal", "soft", "carpet")
SURFACE_OF = {"wood": "wood", "tiles": "tile", "tile": "tile", "marble": "tile", "stone": "tile", "concrete": "tile",
              "metal": "metal", "dirt": "soft", "grass": "soft", "sand": "soft", "gravel": "soft", "carpet": "carpet",
              "rug": "carpet"}
LEGACY_SURFACE = {"classroom": "wood", "home": "tile", "office": "carpet", "street": "tile", "forest": "soft",
                  "temple": "tile", "track": "soft", "mountains": "soft", "rooftop-sunrise": "tile",
                  "dark-corridor": "tile", "abandoned-house": "wood", "night-room": "wood", "gym": "tile",
                  "stage": "wood"}


def surface_of(bg):
    """The floor surface of a location: its floor / ground piece's `surface`, else by tags."""
    from . import locations
    if bg and locations.has(bg):
        loc = locations.get(bg) or {}
        for ln in ("mg", "bg"):
            for pc in (loc.get("layers", {}).get(ln) or {}).get("pieces", []):
                if pc.get("piece") in ("floor", "ground"):
                    s = SURFACE_OF.get(str((pc.get("params") or {}).get("surface", "")).lower())
                    if s:
                        return s
        tags = set(loc.get("tags") or [])
        if tags & {"nature", "park", "mountains", "forest", "jungle", "sports"}:
            return "soft"
        return "tile"
    return LEGACY_SURFACE.get(bg, "tile")


def footstep(rng, surface="tile", weight=1.0, soft=False):
    """One step (heel then toe), sharp onset on sample 0. weight ~ the walker's size (a child is lighter)."""
    n = int(.16 * SR)
    w = max(.5, min(1.6, weight))
    body_f = 95 / math.sqrt(w)
    body = _tone(body_f * rng.uniform(.9, 1.1), n) * _dec(n, .028)
    thump = _filt(rng.standard_normal(n), "lowpass", 600 / math.sqrt(w)) * _dec(n, .02)
    click = _filt(rng.standard_normal(n), "highpass", 2200) * _dec(n, .003)
    if surface == "wood":
        x = .55 * body + .6 * thump + .35 * click + .4 * _tone(rng.uniform(190, 240), n) * _dec(n, .035)
    elif surface == "metal":
        x = .4 * body + .4 * thump + .5 * click + .25 * _tone(rng.uniform(900, 1300), n) * _dec(n, .06)
    elif surface == "soft":
        grit = _filt(rng.standard_normal(n), "bandpass", [1200, 5500]) * \
            (rng.random(n) < .25) * _dec(n, .045)
        x = .35 * body + .5 * thump + .9 * grit
    elif surface == "carpet":
        x = .5 * body + .7 * _filt(thump, "lowpass", 400) + .05 * click
    else:                                           # tile / stone
        scuff = _filt(rng.standard_normal(n), "bandpass", [900, 4000]) * _dec(n, .018)
        x = .45 * body + .45 * thump + .6 * click + .35 * scuff
    toe_at = int(rng.uniform(.035, .055) * SR)
    x[toe_at:] += .45 * x[:n - toe_at]
    x = _attack(x)
    x = x / (np.abs(x).max() + 1e-12) * .22 * (w ** .5) * (.55 if soft else 1.0)
    return x.astype(np.float32)


def door_sound(kind, rng, dur=.6):
    """kind: 'open' (latch click, then a creak over dur) | 'shut' (a thud and the latch)."""
    if kind == "open":
        k = int(max(.25, dur) * SR)
        f = np.linspace(rng.uniform(330, 420), rng.uniform(200, 260), k)
        ph = 2 * np.pi * np.cumsum(f * (1 + .04 * _env(k, rng, 30, -1, 1))) / SR
        rasp = _filt(np.sign(np.sin(ph)) * (1 + .4 * rng.standard_normal(k)), "bandpass", [250, 2600])
        creak = rasp * np.sin(np.pi * np.arange(k) / k) ** 1.5 * .1
        latch = _filt(rng.standard_normal(int(.03 * SR)), "highpass", 1500) * _dec(int(.03 * SR), .004) * .3
        out = np.zeros(k + int(.05 * SR))
        _put(out, latch, 0.0)
        _put(out, creak, .03)
        return _attack(out).astype(np.float32)
    k = int(.35 * SR)
    thud = _sweep(150, 45, k) * _dec(k, .06) * .6 + _filt(rng.standard_normal(k), "lowpass", 900) * _dec(k, .03) * .5
    latch = _filt(rng.standard_normal(int(.03 * SR)), "highpass", 1500) * _dec(int(.03 * SR), .004) * .35
    _put(thud, latch, .05)
    return _attack(thud).astype(np.float32)


def phone_buzz(rng, dur):
    """A phone on vibrate: 0.4 s buzzes with 0.2 s gaps for `dur` s, a 170 Hz motor rattle."""
    k = int(max(.1, dur) * SR)
    t = np.arange(k) / SR
    ph = 2 * np.pi * rng.uniform(160, 180) * t
    motor = np.tanh(3 * np.sin(ph)) + .3 * np.sin(2 * ph + 1)
    gate = ((t % .6) < .4).astype(np.float64)
    gate = _filt(gate, "lowpass", 60)
    x = _filt(motor * gate, "bandpass", [120, 3000]) * .1
    return _attack(x).astype(np.float32)


# ------------------------------------------------------------------ Stage 0d phone UI sounds (original synths only:
# never a brand's ringtone, message tone or payment chime)
RING_TUNES = [(587.3, 880.0, 740.0, 987.8, 880.0, None, 740.0, 1174.7),       # an own pentatonic figure (D)
              (523.3, 659.3, 784.0, 659.3, 1046.5, None, 784.0, 880.0),
              (659.3, 987.8, 880.0, 740.0, None, 659.3, 987.8, 1318.5)]


def _pluck(f, dur, decay=.18):
    k = int(dur * SR)
    t = np.arange(k) / SR
    x = np.sin(2 * np.pi * f * t) + .35 * np.sin(2 * np.pi * 2 * f * t) + .12 * np.sin(2 * np.pi * 3 * f * t)
    return x * np.exp(-t / decay) * np.minimum(1.0, t / .004)


def ringtone(rng, dur, tune=0):
    """A ringing phone for `dur` s: an original 8-step figure (soft electric-piano pluck) twice, then a rest, looped
    (a 2.4 s cycle)."""
    n = int(max(.2, dur) * SR)
    out = np.zeros(n)
    notes = RING_TUNES[int(tune) % len(RING_TUNES)]
    step = .13
    cyc = 2.4
    t0 = 0.0
    while t0 < dur:
        for rep in range(2):
            for j, f in enumerate(notes):
                if f is None:
                    continue
                at = t0 + rep * (len(notes) * step + .05) + j * step
                if at < dur:
                    _put(out, _pluck(f, .4) * .16, at)
        t0 += cyc
    fade = min(n, int(.03 * SR))
    if fade:
        out[-fade:] *= np.linspace(1, 0, fade)
    return out.astype(np.float32)


def ui_sound(kind, rng):
    """Short phone UI sounds: connect, call-end, msg-in, msg-out, ping, pay-ok, pay-fail, tap."""
    def beep(f, d, a=.14):
        k = int(d * SR)
        x = np.sin(2 * np.pi * f * np.arange(k) / SR) * a
        e = min(k // 2, int(.006 * SR))
        if e:
            x[:e] *= np.linspace(0, 1, e); x[-e:] *= np.linspace(1, 0, e)
        return x
    if kind == "connect":
        out = np.zeros(int(.4 * SR)); _put(out, beep(880, .09), 0.0); _put(out, beep(1320, .12), .14)
    elif kind == "call-end":
        out = np.zeros(int(1.0 * SR))
        for j in range(3):
            _put(out, beep(480, .16, .12), j * .3)
    elif kind == "msg-in":
        out = np.zeros(int(.35 * SR)); _put(out, _pluck(1046.5, .25, .06) * .2, 0.0)
        _put(out, _pluck(1568.0, .25, .07) * .16, .07)
    elif kind == "msg-out":
        k = int(.16 * SR)
        f = np.linspace(500, 1100, k)
        out = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-np.arange(k) / SR / .05) * .14
    elif kind == "ping":
        out = np.zeros(int(.6 * SR)); _put(out, _pluck(1318.5, .5, .12) * .18, 0.0)
        _put(out, _pluck(1975.5, .5, .14) * .14, .1)
    elif kind == "pay-ok":
        out = np.zeros(int(1.0 * SR))
        for j, f in enumerate((784.0, 987.8, 1318.5)):
            _put(out, _pluck(f, .6, .2) * .17, j * .09)
    elif kind == "pay-fail":
        out = np.zeros(int(.6 * SR)); _put(out, beep(220, .18, .12), 0.0); _put(out, beep(196, .26, .12), .22)
    else:                                   # tap
        k = int(.03 * SR)
        out = rng.standard_normal(k) * np.exp(-np.arange(k) / SR / .004) * .08
    return np.asarray(out, np.float32)


def screen_events(R, shot, d):
    """Stage 0d: the phone screens' sounds of a shot (engine/screens.sound_events) -> [(t, kind, clip_fn, info)]."""
    from . import screens
    out = []
    for t, tag, info in screens.sound_events(R, shot, d):
        if tag == "ringtone":
            du = max(.2, float(info.get("until", d)) - t)
            tune = zlib.crc32(str(shot.get("id")).encode()) % len(RING_TUNES)
            out.append((t, "ringtone", lambda r, du=du, tu=tune: ringtone(r, du, tu), {"until": info.get("until")}))
        elif tag == "vibrate":
            du = max(.2, float(info.get("until", d)) - t)
            out.append((t, "phone-buzz", lambda r, du=du: phone_buzz(r, du), {"until": info.get("until")}))
        else:
            out.append((t, tag, lambda r, k=tag: ui_sound(k, r), {}))
    return out


def hit_sound(rng, strength=1.0):
    """An impact (camera shake accent): a falling thump and a crack, sharp onset."""
    k = int(.4 * SR)
    x = _sweep(170, 45, k) * _dec(k, .07) + .8 * _filt(rng.standard_normal(k), "bandpass", [700, 3500]) * \
        _dec(k, .012) + .5 * _filt(rng.standard_normal(k), "lowpass", 300) * _dec(k, .05)
    x = _attack(x)
    return (x / (np.abs(x).max() + 1e-12) * .7 * max(.2, min(1.5, strength))).astype(np.float32)


# G12: physics impacts by material (engine/physics.py SHAPES) and the dust-cloud poof
IMPACT_TONE = {"plastic": (1400, 3800, .018, 520), "metal": (2600, 6500, .09, 1900), "wood": (500, 2200, .03, 260),
               "soft": (300, 1500, .012, 0), "clay": (700, 2600, .025, 610), "rubber": (120, 900, .04, 140),
               "chalk": (1800, 5000, .01, 0), "stone": (400, 3000, .035, 0)}


def impact_sound(rng, material="plastic", strength=1.0, pieces=1):
    """An object landing: a clack shaped by its material (sharp onset), heavier with speed; a debris burst
    layers a few small ticks after the first hit."""
    lo, hi, tau, ring = IMPACT_TONE.get(material, IMPACT_TONE["plastic"])
    k = int(.35 * SR)
    x = _filt(rng.standard_normal(k), "bandpass", [lo, hi]) * _dec(k, tau)
    x += .5 * _filt(rng.standard_normal(k), "lowpass", 260) * _dec(k, .03)
    if ring:
        x += .35 * _tone(ring * rng.uniform(.95, 1.05), k) * _dec(k, tau * 2.2)
    for j in range(min(6, max(0, pieces - 1))):
        at = rng.uniform(.015, .12)
        n = int(.05 * SR)
        tick = _filt(rng.standard_normal(n), "bandpass", [lo, hi]) * _dec(n, .006) * rng.uniform(.25, .5)
        _put(x, tick, at)
    x = _attack(x)
    g = max(.15, min(1.3, strength))
    return (x / (np.abs(x).max() + 1e-12) * .55 * g).astype(np.float32)


def poof_sound(rng):
    """A dust cloud: a soft low puff (sharp start, short airy tail)."""
    k = int(.3 * SR)
    x = _filt(rng.standard_normal(k), "bandpass", [180, 1400]) * _dec(k, .07)
    x += .4 * _sweep(140, 60, k) * _dec(k, .05)
    x = _attack(x)
    return (x / (np.abs(x).max() + 1e-12) * .3).astype(np.float32)


def thunder(rng):
    k = int(3.0 * SR)
    crack = _filt(rng.standard_normal(k), "bandpass", [300, 4000]) * _dec(k, .05)
    roll = _filt(_brown(k, rng), "lowpass", 180) * _dec(k, .9) * _env(k, rng, 3, .5, 1.0)
    x = _attack(.6 * crack + roll)
    return (x / (np.abs(x).max() + 1e-12) * .55).astype(np.float32)


# ------------------------------------------------------------------ action sound events (format 2)
def _has_walk(shot):
    def any_walk(cast):
        return any(isinstance(e, dict) and e.get("walk") is not None for e in (cast or []))
    if any_walk(shot.get("cast")):
        return True
    for ph in shot.get("phases") or []:
        if any_walk(ph.get("cast")):
            return True
    sp = shot.get("split")
    return isinstance(sp, dict) and any(any_walk(p.get("cast")) for p in sp.get("panes") or [])


def walk_plans(R, si, d):
    """{(who, cast index): (plan, plan args)} of the shot's walkers at shot length d. The plans come from one probe
    scene per phase (nothing drawn), so they are the walk model's own (engine/walk.py); the args
    (C, k, mark, spec, off, gap, glide) re-plan the same walk at another length (engine/deadair.py)."""
    shot = R["shots"][si]
    if not R.get("v2") or not _has_walk(shot):
        return {}
    import cairo
    from . import shots as shots_mod, W, H
    from .anim import tsec
    probes = {0.0}
    for ph in shot.get("phases") or []:
        try:
            probes.add(max(0.0, min(d - 1e-3, float(tsec(ph.get("start", 0), d) or 0.0)) + 1e-3))
        except (TypeError, ValueError):
            pass
    plans = {}
    for t in sorted(probes):
        R["_walk_probe"] = []
        try:
            surf = cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)
            shots_mod.build_scene(cairo.Context(surf), R, si, t, d, 0.0, {"_scale": 1.0, "_size": (W, H)})
        finally:
            got = R.pop("_walk_probe", [])
        for who, i, P, args in got:
            if P and abs(float(P.get("_d", d)) - d) < 1e-6:
                plans[(who, i)] = (P, args)
    return plans


def footfalls(R, si, d):
    """Every foot plant of the shot's walkers: [{t (shot s), who, i, foot, settle, shuffle}] (walk_plans)."""
    from . import walk as walk_mod
    plans = {key: P for key, (P, _) in walk_plans(R, si, d).items()}
    if not plans:
        return []
    out = []
    fps = R["out"].fps if R.get("out") else 30
    lo, hi = 1.0 / fps, d - .5 / fps         # a landing on the cut frame or after the last frame is never seen
    for (who, i), P in plans.items():
        if P.get("glide"):
            continue
        for e in walk_mod.events(P, d):
            if lo <= e["t"] < hi:
                out.append({"t": float(e["t"]), "who": who, "i": i, "foot": e["side"], "settle": bool(e["settle"]),
                            "shuffle": False})
        # the turn on the spot after arriving (walk.state): each foot lifts in place and comes down again
        if P.get("mode") == "to" and abs(float(P.get("f_rest", 0.0)) - P["f_walk"]) > .15:
            last = P["falls"][-1]["side"]
            for n_, s_ in enumerate((("L" if last == "R" else "R"), last)):
                tp = P["te"] + .03 + n_ * walk_mod.SHUFFLE_T + walk_mod.SHUFFLE_T
                if lo <= tp < hi:
                    out.append({"t": tp, "who": who, "i": i, "foot": s_, "settle": False, "shuffle": True})
    out.sort(key=lambda e: (e["t"], e["i"]))
    return out


def _weight(R, who):
    from . import rig
    C = (R.get("rigs") or {}).get(who)
    if not C or C.get("kind") != "human":
        return 1.0
    try:
        return max(.55, min(1.4, rig.figure_height(C) / 650.0))
    except Exception:     # noqa: BLE001 - a weight is a nicety, never a crash
        return 1.0


def _prop_events(shot, d, fps):
    """Door props that open / shut, phone props that buzz, lightning props -> [(t, kind, clip_fn, info)]."""
    from .anim import tsec, active
    from .props import V
    out = []
    for p in shot.get("props") or []:
        if not isinstance(p, dict):
            continue
        name = p.get("name")
        st = tsec(p.get("start"), d) if p.get("start") is not None else 0.0
        if name == "door" and p.get("open") is not None:
            n = max(2, int(round(d * fps)) + 1)
            ts = np.linspace(0, d, n)
            ov = np.array([max(0.0, min(1.0, V(p, "open", t, d, 0))) if active(p.get("start"), p.get("end"), t, d)
                           else np.nan for t in ts])
            dv = np.diff(ov)
            k = 0
            while k < len(dv):
                if np.isnan(dv[k]) or abs(dv[k]) < 1e-4:
                    k += 1
                    continue
                sgn = np.sign(dv[k])
                j = k
                while j < len(dv) and not np.isnan(dv[j]) and np.sign(dv[j]) == sgn and abs(dv[j]) >= 1e-4:
                    j += 1
                t0, t1 = ts[k], ts[j]
                if sgn > 0:
                    out.append((t0, "door-open", lambda r, du=t1 - t0: door_sound("open", r, du),
                                {"to": round(float(ov[j]), 3)}))
                elif ov[j] <= .05:
                    out.append((t1, "door-shut", lambda r: door_sound("shut", r), {}))
                k = j
        elif name == "phone" and p.get("buzz") is not None:
            te = tsec(p.get("buzz"), d)
            if te is not None and te > st:
                out.append((st, "phone-buzz", lambda r, du=te - st: phone_buzz(r, du), {"until": round(te, 3)}))
        elif name == "lightning":
            times = p.get("at", [0.1])
            for at in (times if isinstance(times, list) else [times]):
                t0 = tsec(at, d)
                if t0 is not None and 0 <= t0 < d:
                    out.append((t0, "thunder", thunder, {}))
    return out


def _shake_events(shot, d, fps):
    """Camera shakes (a `move: shake` or a `shake:` accent) -> [(t, strength)]: each gets a hit on its first frame."""
    from . import camera as cam_mod
    try:
        sp = cam_mod.parse(shot.get("camera"))
    except Exception:     # noqa: BLE001
        return []
    out = []
    if sp["move"] == "shake" and not sp.get("follow"):
        out.append((cam_mod.timing(sp, d, fps)["start"], float(sp.get("amount") or 10.0) / 10.0))
    sk = sp.get("shake")
    if sk:
        out.append((cam_mod._at(sk.get("at"), d, 0.0), float(sk.get("amount", 10.0)) / 10.0))
    return [(max(0.0, min(d, t)), s) for t, s in out]


def action_events(R, starts, durs, fps, S):
    """Every automatic action sound of the episode -> [{kind, shot, t, at, who?, foot?, clip, stem: foley, ...}]."""
    from . import contact
    out = []
    preset = R.get("preset") or {}
    for i, s in enumerate(R["shots"]):
        d = durs[i]
        ss = shot_sound(s)
        if ss.get("events") is False:
            continue
        # contact actions (engine/contact.py): tap, pats, plop, creak
        for t, name, rec, g in contact.sfx_events(s, d, preset, fps):
            from . import audio
            out.append({"kind": "contact", "name": name, "shot": i, "t": t, "at": starts[i] + t,
                        "clip": audio.synth(rec, R.get("bases")) * g})
        if not S["events"]:
            continue
        rng = _rng("foley", R["ep"].get("id"), s["id"])
        if S["footsteps"]:
            surf = surface_of(s.get("background"))
            for e in footfalls(R, i, d):
                clip = footstep(rng, surf, _weight(R, e["who"]), soft=e["settle"] or e["shuffle"])
                out.append({"kind": "footstep", "shot": i, "t": e["t"], "at": starts[i] + e["t"], "who": e["who"],
                            "i": e["i"], "foot": e["foot"], "settle": e["settle"], "shuffle": e["shuffle"],
                            "surface": surf, "clip": clip})
        manual = [float(x) for x in _sfx_times(s, d)]
        for t, kind, fn, info in _prop_events(s, d, fps):
            out.append(dict(info, kind=kind, shot=i, t=t, at=starts[i] + t, clip=np.asarray(fn(rng), np.float32)))
        if R.get("v2"):
            for t, kind, fn, info in screen_events(R, s, d):
                out.append(dict(info, kind=kind, shot=i, t=t, at=starts[i] + t, clip=np.asarray(fn(rng), np.float32)))
        shakes = []
        for t, strength in _shake_events(s, d, fps):
            if any(abs(t - m) < .12 for m in manual):
                continue                  # the author already put a sound on the impact
            shakes.append(t)
            out.append({"kind": "hit", "shot": i, "t": t, "at": starts[i] + t, "clip": hit_sound(rng, strength)})
        if R.get("v2") and (s.get("physics") or s.get("fx")):
            from . import extras          # G12: physics impacts (per material), fx hits and dust poofs
            for t, kind, info in extras.sound_events(R, i, d, fps):
                if kind in ("hit", "poof") and any(abs(t - m) < .12 for m in manual + shakes):
                    continue
                if kind == "impact":
                    clip = impact_sound(rng, info["material"], info["speed"] / 900.0, info["pieces"])
                elif kind == "poof":
                    clip = poof_sound(rng)
                else:
                    clip = hit_sound(rng, 1.0)
                out.append(dict(info, kind=kind, shot=i, t=t, at=starts[i] + t, clip=clip))
    for e in out:
        e["clip"] = (np.asarray(e["clip"], np.float32) * S["foley_gain"]).astype(np.float32)
        # heard on the first frame that shows it (a foot is drawn planted from the frame at / after its landing; a
        # sound ahead of the picture reads as early, one a few ms behind does not)
        f = math.ceil(e["t"] * fps)
        while f / fps < e["t"]:          # the same float test the walk uses (planted when frame time >= landing)
            f += 1
        while f > 0 and (f - 1) / fps >= e["t"]:
            f -= 1
        e["t_model"] = e["t"]
        e["t"] = f / fps
        e["at"] = starts[e["shot"]] + e["t"]
    return out


def _sfx_times(shot, d):
    from .anim import tsec
    out = []
    for e in shot.get("sfx") or []:
        try:
            t = tsec(e.get("at", 0), d, unit="sec")
        except (TypeError, ValueError):
            continue
        for k in range(int(e.get("repeat", 1))):
            out.append(t + k * float(e.get("every", .5)))
    return out


# ------------------------------------------------------------------ beat grid
def _refine(beats, y, sr, win=.04):
    """Move each beat onto its onset: the steepest rise of a 2 ms envelope within +-win s."""
    h = max(1, int(.002 * sr))
    m = len(y) // h
    if m < 3:
        return beats
    e = np.sqrt(np.mean(np.asarray(y[:m * h], np.float64).reshape(m, h) ** 2, axis=1))
    rise = np.maximum(0, np.diff(e, prepend=e[0]))
    out = []
    for b in beats:
        k0, k1 = max(0, int((b - win) * sr / h)), min(m, int((b + win) * sr / h) + 1)
        if k1 - k0 < 2:
            out.append(b)
            continue
        k = k0 + int(np.argmax(rise[k0:k1]))
        out.append(k * h / sr)
    return out


def _fix_tempo(tempo, beats):
    beats = list(beats)
    while tempo and tempo < TEMPO_RANGE[0] and len(beats) >= 2:          # half-speed detection: add the off-beats
        mids = [(a + b) / 2 for a, b in zip(beats, beats[1:])]
        beats = sorted(beats + mids)
        tempo *= 2
    while tempo and tempo > TEMPO_RANGE[1] and len(beats) >= 3:          # double-speed: keep every other beat
        beats = beats[::2]
        tempo /= 2
    return tempo, beats


def detect_beats(y, sr=SR):
    """Beat times (s) of a music signal -> (tempo BPM, [beats], method). librosa when installed (onset strength
    + dynamic-programming beat tracker), else a numpy onset-autocorrelation tracker. Half / double tempo errors are
    folded into 80-160 BPM and each beat is refined onto its onset."""
    y = np.asarray(y, np.float32)
    if len(y) < sr:
        return 0.0, [], "none"
    try:
        import librosa
        sr2 = 22050
        y2 = librosa.resample(y, orig_sr=sr, target_sr=sr2) if sr != sr2 else y
        tempo, bt = librosa.beat.beat_track(y=y2, sr=sr2, units="time", tightness=120)
        tempo = float(np.atleast_1d(tempo)[0])
        beats, method = [float(b) for b in bt], "librosa"
    except ImportError:
        tempo, beats = _numpy_beats(y, sr)
        method = "numpy"
    tempo, beats = _fix_tempo(tempo, beats)
    beats = _refine(beats, y, sr)
    if len(beats) >= 4:              # the tracker's tempo is binned: the beats' own median spacing is exact
        tempo = 60.0 / float(np.median(np.diff(beats)))
    return round(tempo, 2), [round(b, 4) for b in beats], method


def _numpy_beats(y, sr):
    hop = 512
    n = len(y) // hop
    e = np.sqrt(np.mean(np.asarray(y[:n * hop], np.float64).reshape(n, hop) ** 2, axis=1))
    flux = np.maximum(0, np.diff(np.log1p(100 * e), prepend=0))
    flux -= flux.mean()
    ac = np.correlate(flux, flux, "full")[n - 1:]
    fr = sr / hop
    lags = np.arange(int(fr * 60 / 180), int(fr * 60 / 60) + 1)
    lags = lags[lags < len(ac)]
    if not len(lags):
        return 0.0, []
    lag = int(lags[np.argmax(ac[lags])])
    best, ph = -1e9, 0
    for p in range(lag):
        sc = flux[p::lag].sum()
        if sc > best:
            best, ph = sc, p
    return 60 * fr / lag, [k / fr for k in range(ph, n, lag)]


def beat_grid(R, total):
    """The music's beat grid for snapping -> {tempo, beats [s], source} or None (no music / a drone)."""
    from . import audio
    cfg = (R.get("preset") or {}).get("music") or {}
    if cfg.get("file"):
        try:
            a = audio.load_any(audio.resolve_asset(cfg["file"], R.get("bases")))
        except audio.AudioError:
            return None
        if not len(a):
            return None
        n = int(total * SR) + SR
        a = np.tile(a, int(math.ceil(n / len(a))))[:n]
        tempo, beats, method = detect_beats(a, SR)
        return {"tempo": tempo, "beats": beats, "source": method} if beats else None
    inst = cfg.get("instrument", "pluck")
    if inst in (None, "none", "drone"):
        return None
    step = float(cfg.get("step", .5))
    if step <= 0:
        return None
    beats = [round(k * step, 4) for k in range(int(total / step) + 1)]
    return {"tempo": round(60.0 / step, 2), "beats": beats, "source": "synth"}


def nearest_beat(t, beats, window):
    if not beats:
        return None
    k = int(np.searchsorted(beats, t))
    best = None
    for j in (k - 1, k):
        if 0 <= j < len(beats) and abs(beats[j] - t) <= window and (best is None or abs(beats[j] - t) < abs(best - t)):
            best = beats[j]
    return best


def snap_cuts(R, durs, fps, grid, S, natural):
    """Move each cut that asks for it (`snap: [cuts]` or the shot's `sound: {snap: beat}`) onto the nearest beat
    within snap_window: the shot before it gets longer or shorter by whole frames. A speaking shot is never
    shortened (its line must finish); a silent one keeps >= 0.5 s. -> (new durs, [{shot, from, to}])."""
    if not grid or not grid.get("beats"):
        return durs, []
    beats = grid["beats"]
    out, moved = list(durs), []
    for i in range(1, len(out)):
        want = "cuts" in S["snap"] or shot_sound(R["shots"][i]).get("snap") == "beat"
        if not want or shot_sound(R["shots"][i]).get("snap") is False:
            continue
        cut = sum(out[:i])
        b = nearest_beat(cut, beats, S["snap_window"])
        if b is None:
            continue
        nd = round((out[i - 1] + (b - cut)) * fps) / fps
        lo = natural[i - 1] if R["shots"][i - 1].get("speaker") else .5
        if nd < lo - 1e-6:
            continue
        if abs(nd - out[i - 1]) > 1e-9:
            moved.append({"shot": i, "from": round(cut, 4), "to": round(cut + nd - out[i - 1], 4),
                          "beat": b})
            out[i - 1] = nd
    return out, moved


# ------------------------------------------------------------------ climax silence
def climaxes(R, S):
    """[(shot index, quiet seconds, hit sfx name or None)] for the shots marked climax (shot `sound: {climax}` or
    episode `sound: {climax: <shot id>}`); never the first shot."""
    ep_c = ((R.get("ep") or {}).get("sound") or {}).get("climax") if isinstance((R.get("ep") or {}).get("sound"),
                                                                               dict) else None
    out = []
    for i, s in enumerate(R["shots"]):
        c = shot_sound(s).get("climax")
        if c is None and ep_c is not None and ep_c == s["id"]:
            c = True
        if not c or i == 0:
            continue
        q, hit = S["climax_quiet"], None
        if isinstance(c, dict):
            q = _num(c.get("quiet"), q, .2, 2.0)
            hit = c.get("hit") if c.get("hit") not in (None, False, "none") else None
        out.append((i, q, hit))
    return out


def retime(R, durs, fps, S):
    """Lengthen the shot before each climax so its silence does not cut a line (a smash cut's quiet already there
    counts). -> new durs."""
    from . import transitions as trn
    out = list(durs)
    for i, q, _hit in climaxes(R, S):
        extra = max(0.0, q - trn.quiet_of(R["shots"][i]))
        out[i - 1] = round((out[i - 1] + extra) * fps) / fps
    return out


def climax_windows(R, starts, S):
    from . import transitions as trn
    out = []
    for i, q, hit in climaxes(R, S):
        q = max(q, trn.quiet_of(R["shots"][i]))
        out.append({"shot": i, "id": R["shots"][i]["id"], "t0": max(0.0, starts[i] - q), "t1": starts[i], "hit": hit})
    return out


# ------------------------------------------------------------------ ducking and priority
def voice_activity(v, sr=SR, hop=.01, rel_db=-35.0, hold=.3, look=.04):
    """Voice activity per `hop` s frame (bool array): RMS above rel_db of the loudest frame, gaps shorter than
    `hold` filled, switched on `look` s early."""
    h = int(hop * sr)
    m = len(v) // h
    if m == 0:
        return np.zeros(0, bool), h
    r = np.sqrt(np.mean(np.asarray(v[:m * h], np.float64).reshape(m, h) ** 2, axis=1))
    pk = r.max()
    act = r > max(pk * 10 ** (rel_db / 20), 1e-5) if pk > 0 else np.zeros(m, bool)
    g = int(round(hold / hop))
    if g > 0 and act.any():
        idx = np.flatnonzero(act)
        for a, b in zip(idx, idx[1:]):
            if 1 < b - a <= g:
                act[a:b] = True
    k = int(round(look / hop))
    if k > 0:
        ext = act.copy()
        for j in range(1, k + 1):
            ext[:-j] |= act[j:]
        act = ext
    return act, h


def duck_gain(v, n, S, sr=SR):
    """Gain curve (n samples) that ducks the bed stems S['duck_db'] under the voice stem v (attack / release)."""
    act, h = voice_activity(v, sr, hold=S["duck_hold"], look=S["duck_attack"])
    lo = 10 ** (-S["duck_db"] / 20)
    if not len(act):
        return np.ones(n, np.float32)
    tgt = np.where(act, lo, 1.0)
    g = np.empty_like(tgt)
    cur = 1.0
    a_att = 1 - math.exp(-1 / max(1e-3, S["duck_attack"] / (h / sr) / 3)) if S["duck_attack"] > 0 else 1.0
    a_rel = 1 - math.exp(-1 / max(1e-3, S["duck_release"] / (h / sr) / 3))
    for k, x in enumerate(tgt):
        cur += (x - cur) * (a_att if x < cur else a_rel)
        g[k] = cur
    # the look-ahead already moved the target early: make sure the duck is fully down at the first voiced frame
    g = np.minimum(g, np.where(act, lo * 1.0001, 1.0)) if S["duck_attack"] > 0 else g
    out = np.interp(np.arange(n), np.arange(len(g)) * h + h / 2, g).astype(np.float32)
    return out


def _window_gain(n, i0, i1, gain, ramp):
    g = np.ones(n, np.float32)
    i0, i1 = max(0, i0), min(n, i1)
    if i1 <= i0:
        return g
    g[i0:i1] = gain
    r = max(1, ramp)
    a = max(0, i0 - r)
    g[a:i0] = np.linspace(1.0, gain, i0 - a, dtype=np.float32) if i0 > a else g[a:i0]
    b = min(n, i1 + r)
    g[i1:b] = np.linspace(gain, 1.0, b - i1, dtype=np.float32) if b > i1 else g[i1:b]
    return g


def enforce_priority(stems, windows, S, sr=SR):
    """Each line window: lower every non-voice stem (smooth 30 ms ramps) until voice >= others + voice_lu +
    voice_margin. -> [{line, cut_db}]."""
    out = []
    target = S["voice_lu"] + S["voice_margin"]
    n = len(stems["voice"])
    for w in windows:
        i0, i1 = int(w["t0"] * sr), min(n, int(w["t1"] * sr))
        if i1 - i0 < int(.05 * sr):
            continue
        total_cut = 0.0
        for _ in range(3):
            v = stems["voice"][i0:i1]
            o = sum(stems[k][i0:i1] for k in STEMS if k != "voice")
            Lv, Lo = voiced_compare(v, o, sr)
            if not math.isfinite(Lv) or not math.isfinite(Lo):
                break
            need = Lo - Lv + target
            if need <= .05:
                break
            g = _window_gain(n, i0, i1, 10 ** (-need / 20), int(.03 * sr))
            for k in STEMS:
                if k != "voice":
                    stems[k] *= g
            total_cut += need
        if total_cut > 0:
            out.append({"line": w["id"], "cut_db": round(total_cut, 2)})
    return out


def apply_quiet(stems, windows, S, sr=SR, ramp=.04):
    """Near silence (quiet_db) on every stem inside each window; a short ramp in, none out (the moment lands)."""
    q = 10 ** (S["quiet_db"] / 20)
    for t0, t1 in windows:
        i0, i1 = int(t0 * sr), int(t1 * sr)
        for k in STEMS:
            a = stems[k]
            j1 = min(i1, len(a))
            if j1 <= i0:
                continue
            g = np.full(j1 - i0, q, np.float32)
            r = min(len(g), int(ramp * sr))
            if r > 0:
                g[:r] = np.linspace(1.0, q, r, dtype=np.float32)
            a[i0:j1] *= g


# ------------------------------------------------------------------ the whole sound build
class Stems:
    def __init__(self, total):
        self.total = total
        n = int(total * SR) + SR
        self.a = {k: np.zeros(n, np.float32) for k in STEMS}

    def put(self, stem, clip, t, g=1.0):
        a = self.a[stem]
        i = int(round(t * SR))
        clip = np.asarray(clip, np.float32)
        if i < 0:
            clip, i = clip[-i:], 0
        m = min(len(clip), len(a) - i)
        if m > 0:
            a[i:i + m] += clip[:m] * g


def ambience_segments(R, starts, durs):
    """[(t0, t1, ambience id, shot index)] in episode seconds; a sound lead switches the place's air at the audio cut
    (the lead's start), a phase with its own background switches at the phase start; split panes mix their places."""
    from . import transitions as trn
    from .anim import tsec
    segs = []
    n = len(R["shots"])
    total = sum(durs)
    acut = [max(0.0, starts[i] - (trn.sfx_shift(R, i) if i else 0.0)) for i in range(n)] + [total]
    for i, s in enumerate(R["shots"]):
        t0, t1 = acut[i], acut[i + 1]
        if t1 <= t0:
            continue
        sp = s.get("split")
        if isinstance(sp, dict) and sp.get("panes"):
            ids = sorted({shot_ambience(R, s, p.get("background") or s.get("background")) for p in sp["panes"]} - {None})
            for a in ids:
                segs.append((t0, t1, a, i, 1 / math.sqrt(len(ids))))
            continue
        cuts = [(t0, s.get("background"))]
        for ph in s.get("phases") or []:
            if ph.get("background"):
                try:
                    tp = starts[i] + float(tsec(ph.get("start", 0), durs[i]) or 0.0)
                except (TypeError, ValueError):
                    continue
                if t0 < tp < t1:
                    cuts.append((tp, ph["background"]))
        cuts.sort()
        for j, (a, bg) in enumerate(cuts):
            b = cuts[j + 1][0] if j + 1 < len(cuts) else t1
            aid = shot_ambience(R, s, bg)
            if aid:
                segs.append((a, b, aid, i, 1.0))
    return segs


def build_ambience(R, starts, durs, total, S, level_lufs):
    """The ambience stem: one continuous bed per id (coming back to a place continues its air), each normalised to
    level_lufs, laid over its segments with equal-power cross-fades. -> (array, [segment records])."""
    n = int(total * SR) + SR
    out = np.zeros(n, np.float64)
    segs = ambience_segments(R, starts, durs)
    beds = {}
    xf = int(S["xfade"] * SR)
    recs = []
    for t0, t1, aid, i, g in segs:
        if aid not in beds:
            b = ambience(aid, n, R["ep"].get("id") or "reel")
            L = integrated(b[:min(n, int(30 * SR))])
            beds[aid] = b * (10 ** ((level_lufs - L) / 20) if math.isfinite(L) else 0.0)
        i0, i1 = int(t0 * SR), min(n, int(t1 * SR))
        a0, a1 = max(0, i0 - xf // 2), min(n, i1 + xf // 2)
        w = np.ones(a1 - a0)
        k = i0 - a0 + xf // 2
        if a0 > 0 and k > 1:
            w[:k] = np.sin(np.linspace(0, np.pi / 2, k)) ** 2
        k2 = a1 - (i1 - xf // 2)
        if a1 < n and k2 > 1:
            w[-k2:] = np.cos(np.linspace(0, np.pi / 2, k2)) ** 2
        out[a0:a1] += beds[aid][a0:a1] * np.sqrt(np.maximum(w, 0)) * g
        recs.append({"t0": round(t0, 4), "t1": round(t1, 4), "id": aid, "shot": i,
                     "location": R["shots"][i].get("background")})
    return out.astype(np.float32), recs


def build(R, clips, starts, durs, total, events, fps, levels, grid=None, snapped=None, quiet_extra=()):
    """Mix a format-2 episode as stems -> dict(mix, stems, loudness, info, events). clips: the styled line audio per
    shot (silent shots: a 1-sample array); events: the audio event list being built (line / transition / sfx
    records are already in it), the foley events are appended."""
    from . import audio, transitions as trn
    from .anim import tsec
    from .render import _sfx_audio, cue_record, mix_settings
    S = settings(R)
    shots = R["shots"]
    preset = R["preset"]
    pc = preset["pacing"]
    st = Stems(total)
    n = len(st.a["voice"])
    line_windows = []
    for i, s in enumerate(shots):
        if s.get("speaker"):
            at = starts[i] + float(s.get("lead_in", pc["lead_in"])) - trn.audio_shift(R, i)
            st.put("voice", clips[i], at)
            line_windows.append({"id": s["id"], "shot": i, "t0": max(0.0, at), "t1": at + len(clips[i]) / SR})
    for at, name, rec, ty, i in trn.sound_events(R, starts, durs, fps):
        a = audio.synth(rec, R["bases"])
        st.put("sfx", a, at)
        events.append({"kind": "transition", "type": ty, "shot": i, "name": name, "at": round(at, 4),
                       "onset": round(at + trn.onset(a), 4), "recipe": rec})
    beats = (grid or {}).get("beats") or []
    sfx_snaps = []
    cues, credits, used = [], [], {}
    for i, s in enumerate(shots):
        for e in s.get("sfx") or []:
            a, inf = _sfx_audio(e, R)
            at = tsec(e.get("at", 0), durs[i], unit="sec") - trn.sfx_shift(R, i)
            g = inf["g"]
            t_abs = starts[i] + at
            if inf.get("sound") and not str(inf["sound"]).startswith("builtin"):
                used[inf["sound"]] = {"id": inf["sound"], "sha256": inf.get("sha256"), "bake": inf.get("bake")}
            if inf.get("credit") and inf["credit"] not in credits:
                credits.append(inf["credit"])
            if a is None:          # My sounds marked copied / not cleared: a cue for the phone editor, not mixed in
                for k in range(int(e.get("repeat", 1))):
                    c = cue_record(R, i, t_abs + k * float(e.get("every", .5)), e, inf)
                    cues.append(c)
                    events.append({"kind": "cue", "shot": i, "sound": c["sound"], "name": c["name"],
                                   "at": c["t0"], "end": c["t1"]})
                continue
            extra = {}
            if e.get("sound") is not None:
                extra["sound"] = e["sound"]
            if e.get("gain_db") is not None:
                extra["gain_db"] = e["gain_db"]
            label = e.get("name") or e.get("file") or e.get("sound")
            if beats and (e.get("snap") == "beat" or ("sfx" in S["snap"] and e.get("snap") is not False)):
                b = nearest_beat(t_abs + trn.onset(a), beats, S["snap_window"])
                if b is not None:
                    nt = b - trn.onset(a)
                    sfx_snaps.append({"shot": i, "name": label, "from": round(t_abs, 4),
                                      "to": round(nt, 4), "beat": b})
                    t_abs = nt
            for k in range(int(e.get("repeat", 1))):
                tk = t_abs + k * float(e.get("every", .5))
                st.put("sfx", a, tk, g)
                events.append({"kind": "sfx", "shot": i, "name": label, "at": round(tk, 4),
                               "onset": round(tk + trn.onset(a), 4), **extra})
    # climax: silence before it, an optional hit on the cut
    cl = climax_windows(R, starts, S)
    for c in cl:
        if c["hit"]:
            rec = trn.sfx_recipe(R, c["hit"])
            a = audio.synth(rec, R["bases"])
            at = starts[c["shot"]] - trn.onset(a)
            st.put("sfx", a, at)
            events.append({"kind": "climax-hit", "shot": c["shot"], "name": c["hit"], "at": round(at, 4),
                           "onset": round(starts[c["shot"]], 4)})
    # actions -> foley
    foley = action_events(R, starts, durs, fps, S)
    for e in foley:
        st.put("foley", e["clip"], e["at"])
        rec = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in e.items() if k != "clip"}
        rec["f"] = int(math.floor(e["at"] * fps + .5))
        events.append(dict(rec, kind="foley", type=e["kind"]))
    # music bed
    import bisect

    def muted(t):
        j = bisect.bisect_right(starts, t) - 1
        return 0 <= j < len(shots) and shots[j].get("music", True) is False
    bed = audio.music_bed(preset.get("music"), total, muted, R["bases"])
    st.put("music", bed[:n], 0.0)
    # ambience, set against the voice's own loudness
    v_l = integrated(st.a["voice"]) if line_windows else float("-inf")
    ref = v_l if math.isfinite(v_l) else -20.0
    amb_recs = []
    if S["ambience"]:
        amb, amb_recs = build_ambience(R, starts, durs, total, S, ref - S["ambience_lu"])
        st.a["ambience"][:len(amb)] += amb[:n]
    # duck the beds under the voice
    if line_windows and S["duck_db"] > 0:
        g = duck_gain(st.a["voice"], n, S)
        st.a["music"] *= g
        st.a["ambience"] *= g
    # make room for the cue sounds the owner adds in the phone editor: the beds are ducked over each cue
    for c in cues:
        lo = 10 ** (-max(S["duck_db"], 6.0) / 20)
        g = _window_gain(n, int((c["t0"] - .1) * SR), int((c["t1"] + .1) * SR), lo, int(.05 * SR))
        st.a["music"] *= g
        st.a["ambience"] *= g
    # silence: smash-cut quiets (S14) and climax windows
    quiet = [tuple(w) for w in trn.quiet_windows(R, starts)] + [(c["t0"], c["t1"]) for c in cl] + list(quiet_extra)
    if quiet:
        apply_quiet(st.a, quiet, S)
    prio = enforce_priority(st.a, line_windows, S)
    stems = {k: v[:int(total * SR)] for k, v in st.a.items()}
    mix = sum(stems[k].astype(np.float64) for k in STEMS).astype(np.float32)
    loud = None
    ms = mix_settings(preset) if levels else None
    if ms:
        mix, loud = audio.normalize_loudness(mix, ms[0], ms[1], want_gain=True)
        gc = loud.pop("_gain")
        stems = {k: (v * gc).astype(np.float32) for k, v in stems.items()}
    info = {"version": VERSION, "settings": {k: v for k, v in S.items()}, "stems": list(STEMS),
            "lines": [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in w.items()} for w in line_windows],
            "ambience": amb_recs, "voice_lufs_pre": round(v_l, 2) if math.isfinite(v_l) else None,
            "ambience_target_pre": round(ref - S["ambience_lu"], 2) if S["ambience"] else None,
            "climax": [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in c.items()} for c in cl],
            "quiet": [[round(a, 4), round(b, 4)] for a, b in quiet], "priority": prio,
            "beats": grid, "snapped_cuts": list(snapped or []), "snapped_sfx": sfx_snaps,
            "foley": len(foley), "footsteps": sum(1 for e in foley if e["kind"] == "footstep")}
    if cues or credits or used:          # only reels that use My sounds get these keys
        info.update(cues=cues, credits=credits, sounds=list(used.values()))
    return {"mix": mix, "stems": stems, "loudness": loud, "info": info, "quiet": quiet}


def write_stems(out_mp4, A, R=None):
    """<video>.stems/<stem>.wav (16-bit, the master's scale: they sum to the mix) and <video>.sound.json (the sound
    plan: lines, ambience segments, events, beats, climax, quiet windows, priority cuts, settings). -> (dir, json)."""
    import json
    from pathlib import Path
    from . import audio
    out_mp4 = Path(out_mp4)
    stem = out_mp4.stem[:-5] if out_mp4.stem.endswith(".part") else out_mp4.stem
    d = out_mp4.with_name(stem + ".stems")
    d.mkdir(parents=True, exist_ok=True)
    for k, v in (A.get("stems") or {}).items():
        audio.write_wav(d / f"{k}.wav", np.clip(v, -1, 1))
    info = dict(A.get("sound") or {})
    info["events"] = [e for e in (A.get("events") or [])]
    info["sr"] = SR
    info["duration"] = round(float(A.get("total") or 0.0), 4)
    info["stems_dir"] = d.name
    info["loudness"] = A.get("loudness")
    p = out_mp4.with_name(stem + ".sound.json")
    p.write_text(json.dumps(_jsonable(info), indent=1))
    return d, p


def write_cues(out_mp4, cues, credits, title="", variant="", total=None):
    """<video>.cues.txt (the sounds to add in the phone editor, mm:ss.d) and <video>.credits.txt (CC BY / ZapSplat
    credit lines), next to the video; stale ones from an earlier render are removed. -> (cues path, credits path)."""
    from pathlib import Path
    from . import soundlib
    out_mp4 = Path(out_mp4)
    stem = out_mp4.stem[:-5] if out_mp4.stem.endswith(".part") else out_mp4.stem
    cp, kp = out_mp4.with_name(stem + ".cues.txt"), out_mp4.with_name(stem + ".credits.txt")
    if cues:
        cp.write_text(soundlib.cues_text(cues, title, variant, total), encoding="utf-8")
    else:
        cp.unlink(missing_ok=True)
    if credits:
        kp.write_text(soundlib.credits_text(credits, title), encoding="utf-8")
    else:
        kp.unlink(missing_ok=True)
    return (cp if cues else None), (kp if credits else None)


def load_plan(video):
    import json
    p = sound_path(video)[0]
    return json.loads(p.read_text()) if p.exists() else {}


def sound_path(video):
    from pathlib import Path
    p = Path(video)
    stem = p.stem[:-5] if p.stem.endswith(".part") else p.stem
    return p.with_name(stem + ".sound.json"), p.with_name(stem + ".stems")


def _jsonable(o):
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_jsonable(v) for v in o]
    if isinstance(o, (np.floating,)):
        return float(o)
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, float) and not math.isfinite(o):
        return None
    return o


# ------------------------------------------------------------------ schema
def check_shot(where, v, fmt2, errs, warns):
    if v is None:
        return
    if not isinstance(v, dict):
        errs.append(f"{where}: sound must be a mapping like {{ambience: street, climax: true, snap: beat}}")
        return
    if not fmt2:
        warns.append(f"{where}: sound needs format: 2 (ignored by the legacy renderer)")
    for k in v:
        if k not in SHOT_SOUND_KEYS:
            warns.append(f"{where}: sound: unknown key '{k}' (ignored; use {', '.join(sorted(SHOT_SOUND_KEYS))})")
    a = v.get("ambience")
    if a is not None and not (isinstance(a, str) and known_ambience(a)):
        warns.append(f"{where}: sound ambience '{a}' unknown (the location's own is used; pick one of: auto, none, "
                     f"{', '.join(AMBIENCE)})")
    c = v.get("climax")
    if c is not None and not isinstance(c, (bool, dict)):
        errs.append(f"{where}: sound climax must be true or {{quiet: 0.7, hit: boom}}")
    if isinstance(c, dict):
        for k in c:
            if k not in CLIMAX_KEYS:
                warns.append(f"{where}: sound climax: unknown key '{k}' (ignored)")
        q = c.get("quiet")
        if q is not None:
            try:
                qf = float(q)
                if not .2 <= qf <= 2.0:
                    errs.append(f"{where}: sound climax quiet must be 0.2-2 s (skill: 0.4-1 s)")
                elif not .4 <= qf <= 1.0:
                    warns.append(f"{where}: sound climax quiet {qf} s is outside the skill's 0.4-1 s")
            except (TypeError, ValueError):
                errs.append(f"{where}: sound climax quiet must be seconds")
    sn = v.get("snap")
    if sn not in (None, False, "beat"):
        errs.append(f"{where}: sound snap must be beat (or false)")
    if v.get("events") not in (None, True, False):
        errs.append(f"{where}: sound events must be true or false")


def check_episode(data, fmt2, errs, warns):
    v = data.get("sound")
    if v is None:
        return
    if not isinstance(v, dict):
        errs.append("episode: sound must be a mapping like {snap: [cuts], climax: 09_bunty}")
        return
    if not fmt2:
        warns.append("episode: sound needs format: 2 (ignored by the legacy renderer)")
    for k in v:
        if k not in EP_SOUND_KEYS:
            warns.append(f"episode: sound: unknown key '{k}' (ignored)")
    sn = v.get("snap")
    if sn is not None and sn is not False and sn != "off":
        vals = [sn] if isinstance(sn, str) else sn
        if not isinstance(vals, list) or any(x not in SNAP_KINDS for x in vals):
            errs.append("episode: sound snap must be cuts, sfx, [cuts, sfx] or off")
    c = v.get("climax")
    if c is not None:
        ids = [s.get("id") for s in data.get("shots") or [] if isinstance(s, dict)]
        if c not in ids:
            errs.append(f"episode: sound climax '{c}' is not a shot id")
        elif ids and ids[0] == c:
            warns.append("episode: sound climax on the first shot has no silence before it (ignored)")
    for k in ("duck_db", "voice_lu", "ambience_lu", "climax_quiet", "snap_window", "foley_gain"):
        if k in v:
            try:
                float(v[k])
            except (TypeError, ValueError):
                errs.append(f"episode: sound {k} must be a number")
    if "duck_db" in v:
        try:
            dd = float(v["duck_db"])
            if not 6 <= dd <= 12:
                warns.append(f"episode: sound duck_db {dd} is outside 6-12 dB (skill gap 11.1)")
        except (TypeError, ValueError):
            pass
