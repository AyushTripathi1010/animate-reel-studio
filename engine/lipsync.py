"""S11 lip sync: per-line audio analysis -> mouth shapes (visemes), openness, pauses and stressed syllables.

Pure numpy + scipy (no librosa: its numba warm-up costs ~35 s per process and render workers would pay it; the
features below are the ones librosa would give: RMS, band energies, spectral flatness, LPC formants, an
autocorrelation pitch track, an onset-strength style envelope with peak picking).

Shapes (skill §9: "at least closed, small, wide and round"):

* closed: silence (a gap, the line's lead-in / tail) and lip closures (an m / b / p murmur: voiced, very little
  energy above 900 Hz);
* small: consonants and weak vowels (s, sh, t, k, a schwa), and soft syllable edges;
* wide: open and spread vowels (a / aa: high F1; e / i / ee: high F2);
* round: rounded back vowels (o / u / oo: low F1 and low F2).

Analysis runs at 100 Hz (10 ms hop, 30 ms window, 11025 Hz analysis rate); the shape for a video frame is the
energy-weighted vote of the 100 Hz frames inside it. The track is then smoothed (3-frame majority, every shape held
>= MIN_HOLD frames) and leads the sound by LEAD_FRAMES (the mouth shapes a sound just before it is heard).

Stress: syllable nuclei are the peaks of the 250-2500 Hz energy envelope; a nucleus is stressed when it is loud
and / or high-pitched for the line (z-scores), at most one per STRESS_EVERY s, and every line with two or more
nuclei has at least one. Each stressed nucleus raises the speaker's brows (engine/acting.py) on a short pulse.

The analysis of a line (`analyze`) is a plain dict; `sidecar` / `read_sidecar` save and load it as
`<line>.lipsync.json` next to the audio (tools/lipsync.py) and the renderer uses such a file when its audio hash,
fps and VERSION match, else it analyses the line itself (a few ms per line).
"""
import hashlib
import json
import math
from pathlib import Path

import numpy as np

VERSION = 1
SHAPES = ("closed", "small", "wide", "round")
CODE = {"closed": "C", "small": "S", "wide": "W", "round": "R"}
DECODE = {v: k for k, v in CODE.items()}

ASR = 11025            # analysis sample rate
HOP = .010             # 100 Hz analysis frames
WIN = .030
LPC_ORDER = 10         # LPC order at ASR (F1, F2 and F3 plus the tilt; a higher order locks onto the harmonics of a
                       # high voice)
SILENCE_DB = -30.0     # below the line's loud level (95th percentile) by this much: silence
FLOOR_DBFS = -55.0     # absolute floor
FRIC_HI = .45          # share of 2.5-5 kHz energy above which a frame is a fricative / burst (s, sh, ch, t)
FRIC_FLAT = .30        # ... and the spectrum this flat (geometric / arithmetic mean, 300-5000 Hz)
NASAL_LO = .965        # share of energy below 900 Hz for a lip-closed murmur (m, b) ...
NASAL_F1 = 380.0       # ... with F1 this low ...
NASAL_DB = -9.0        # ... and quieter than the loud level by this much
# vowels in the speaker's own vowel space (z-scores of the scaled F1 / F2, see `profile`)
PRIOR = (480.0, 120.0, 1450.0, 400.0)   # population mean / spread of scaled F1, F2 (Hz) a short line leans on
PRIOR_N = 60           # loud voiced frames (0.6 s) the prior counts as
WIDE_Z1 = .5           # open vowel (a, aa): F1 this far above the speaker's mean
WIDE_Z2 = .55          # spread vowel (e, i, ee): F2 this far above
ROUND_Z2 = -.55        # rounded vowel (o, u): F2 this far below ...
ROUND_Z1 = .35         # ... with F1 under this
WEAK_DB = -18.0        # a vowel frame this far under the loud level reads as small
MIN_HOLD = 2           # frames every shape is held at least
LEAD_FRAMES = 1        # the mouth leads the sound by this many frames
PAUSE_MIN = .12        # a silence at least this long inside a line is a pause (the mouth must close)
STRESS_EVERY = .55     # s between stressed syllables at least
STRESS_PER_S = 1 / 1.1  # at most this many stressed syllables per second of speech
STRESS_Z = .35         # a stressed nucleus scores at least this (except the line's single strongest)
STRESS_RISE, STRESS_HOLD, STRESS_FALL = .12, .08, .40   # s: the brow pulse around a stressed nucleus


# ------------------------------------------------------------------ signal helpers
def _resample(a, sr):
    if sr == ASR:
        return np.asarray(a, np.float64)
    from scipy.signal import resample_poly
    g = math.gcd(int(sr), ASR)
    return resample_poly(np.asarray(a, np.float64), ASR // g, int(sr) // g)


def _frames(x, n_win, n_hop):
    n = 1 + max(0, (len(x) - n_win) // n_hop)
    pad = np.zeros(n_win + n_hop * n)
    pad[:len(x)] = x[:len(pad)]
    idx = np.arange(n_win)[None, :] + n_hop * np.arange(n)[:, None]
    return pad[idx]


def _lpc(fr, order):
    """Autocorrelation LPC (Levinson-Durbin) for every row of fr -> (n, order + 1) coefficients."""
    n = fr.shape[0]
    nf = 1 << int(math.ceil(math.log2(2 * fr.shape[1])))
    sp = np.fft.rfft(fr, nf, axis=1)
    r = np.fft.irfft(np.abs(sp) ** 2, nf, axis=1)[:, :order + 1]
    r[:, 0] *= 1.0 + 1e-6
    r[:, 0] += 1e-12
    a = np.zeros((n, order + 1)); a[:, 0] = 1.0
    err = r[:, 0].copy()
    for i in range(1, order + 1):
        acc = r[:, i] + np.sum(a[:, 1:i] * r[:, i - 1:0:-1], axis=1) if i > 1 else r[:, 1].copy()
        k = -acc / err
        a_new = a.copy()
        a_new[:, i] = k
        if i > 1:
            a_new[:, 1:i] = a[:, 1:i] + k[:, None] * a[:, i - 1:0:-1]
        a = a_new
        err = err * (1 - k * k)
        err = np.maximum(err, 1e-12)
    return a


def _formants(a_lpc):
    """-> (F1, F2) per row from LPC roots (Hz; nan when not found): resonances with bandwidth < 500 Hz."""
    n = a_lpc.shape[0]
    f1 = np.full(n, np.nan); f2 = np.full(n, np.nan)
    for i in range(n):
        rts = np.roots(a_lpc[i])
        rts = rts[np.imag(rts) > 0.01]
        if not len(rts):
            continue
        ang = np.angle(rts)
        fr = ang * ASR / (2 * np.pi)
        bw = -np.log(np.abs(rts) + 1e-12) * ASR / np.pi
        ok = (fr > 180) & (fr < 4000) & (bw < 500)
        fr = np.sort(fr[ok])
        if len(fr) >= 1 and fr[0] < 1100:
            f1[i] = fr[0]
            rest = fr[fr > fr[0] + 250]
            if len(rest):
                f2[i] = rest[0]
    return f1, f2


def _pitch(fr):
    """Normalised-autocorrelation pitch (Hz, nan when unvoiced) per row (30 ms at ASR: f0 >= 70 Hz)."""
    nf = 1 << int(math.ceil(math.log2(2 * fr.shape[1])))
    x = fr - fr.mean(axis=1, keepdims=True)
    sp = np.fft.rfft(x, nf, axis=1)
    r = np.fft.irfft(np.abs(sp) ** 2, nf, axis=1)[:, :fr.shape[1]]
    r = r / (r[:, :1] + 1e-12)
    lo, hi = int(ASR / 450), min(fr.shape[1] - 1, int(ASR / 70))
    seg = r[:, lo:hi]
    j = np.argmax(seg, axis=1)
    pk = seg[np.arange(len(j)), j]
    f0 = ASR / (lo + j)
    f0[pk < .45] = np.nan
    return f0


# ------------------------------------------------------------------ analysis
def features(a, sr):
    """-> dict of 100 Hz feature tracks for mono audio a at sample rate sr."""
    x = _resample(a, sr)
    nw, nh = int(WIN * ASR), int(HOP * ASR)
    fr = _frames(x, nw, nh)
    n = fr.shape[0]
    rms = np.sqrt(np.mean(fr ** 2, axis=1) + 1e-12)
    db = 20 * np.log10(rms + 1e-9)
    win = np.hanning(nw)
    nfft = 512
    spec = np.abs(np.fft.rfft(fr * win, nfft, axis=1)) ** 2 + 1e-12
    fq = np.fft.rfftfreq(nfft, 1 / ASR)
    band = lambda lo, hi: spec[:, (fq >= lo) & (fq < hi)].sum(axis=1)
    lo_e, mid_e, hi_e = band(80, 900), band(900, 2500), band(2500, 5000)
    tot = lo_e + mid_e + hi_e
    sel = (fq >= 300) & (fq < 5000)
    flat = np.exp(np.mean(np.log(spec[:, sel]), axis=1)) / np.mean(spec[:, sel], axis=1)
    vow = 10 * np.log10(band(250, 2500) + 1e-12)
    pe = np.append(fr[:, :1], fr[:, 1:] - .95 * fr[:, :-1], axis=1) * win
    f1, f2 = _formants(_lpc(pe, LPC_ORDER))
    f0 = _pitch(fr)
    return dict(n=n, db=db, lo=lo_e / tot, mid=mid_e / tot, hi=hi_e / tot, flat=flat, vow=vow, f1=f1, f2=f2, f0=f0,
                dur=len(a) / sr)


def _scale(F):
    """Speaker formant scale: children and women have shorter vocal tracts (formants ~15-25 % higher)."""
    f0 = F["f0"][np.isfinite(F["f0"])]
    if len(f0) < 5:
        return 1.0
    m = float(np.median(f0))
    return float(np.clip(1.0 + (m - 130.0) / 400.0, 1.0, 1.22))


def _vowel_frames(F, k):
    """Scaled (F1, F2) of the line's loud voiced frames (the speaker's vowel space)."""
    db = F["db"]
    ref = float(np.percentile(db, 95)) if len(db) else -20.0
    ok = (db - ref > -12) & np.isfinite(F["f1"]) & np.isfinite(F["f2"]) & np.isfinite(F["f0"])
    return F["f1"][ok] / k, F["f2"][ok] / k


def profile(Fs):
    """Speaker profile from the feature tracks of one or more of the speaker's lines -> dict(k, f1m, f1s, f2m, f2s,
    n): the formant scale k (from the pooled pitch) and the mean / spread of the scaled F1 and F2 over the loud
    voiced frames, shrunk towards PRIOR by PRIOR_N frames (a short line leans on the prior; an episode's worth of
    lines on the speaker's own vowel space: voice conversion moves formants)."""
    f0 = np.concatenate([F["f0"][np.isfinite(F["f0"])] for F in Fs]) if Fs else np.zeros(0)
    k = float(np.clip(1.0 + (float(np.median(f0)) - 130.0) / 400.0, 1.0, 1.22)) if len(f0) >= 5 else 1.0
    a1, a2 = [], []
    for F in Fs:
        x1, x2 = _vowel_frames(F, k)
        a1.append(x1); a2.append(x2)
    f1 = np.concatenate(a1) if a1 else np.zeros(0)
    f2 = np.concatenate(a2) if a2 else np.zeros(0)
    n = len(f1)
    w = n / (n + PRIOR_N)
    out = {"k": round(k, 4), "n": int(n)}
    for key, x, (pm, ps) in (("f1", f1, PRIOR[:2]), ("f2", f2, PRIOR[2:])):
        m = float(x.mean()) if n else pm
        v = float(x.var()) if n else ps * ps
        out[key + "m"] = round(w * m + (1 - w) * pm, 2)
        out[key + "s"] = round(math.sqrt(w * v + (1 - w) * ps * ps), 2)
    return out


def classify(F, prof=None):
    """-> (shape index per 100 Hz frame (0 closed .. 3 round), loud level dB, rel dB per frame). prof: the speaker
    profile (default: from this line alone)."""
    db = F["db"]
    ref = float(np.percentile(db, 95)) if len(db) else -20.0
    rel = db - ref
    P = prof or profile([F])
    k = P["k"]
    sil = (rel < SILENCE_DB) | (db < FLOOR_DBFS)
    out = np.zeros(F["n"], np.int8)
    z1 = (F["f1"] / k - P["f1m"]) / P["f1s"]
    z2 = (F["f2"] / k - P["f2m"]) / P["f2s"]
    f1 = F["f1"] / k
    for i in range(F["n"]):
        if sil[i]:
            continue
        if F["hi"][i] > FRIC_HI and F["flat"][i] > FRIC_FLAT * .5 or F["flat"][i] > FRIC_FLAT and F["hi"][i] > .25:
            out[i] = 1                                  # fricative / burst: teeth just apart
            continue
        if F["lo"][i] > NASAL_LO and rel[i] < NASAL_DB and (not np.isfinite(F["f2"][i]) or f1[i] < NASAL_F1):
            continue                                    # m / b murmur: lips together
        if not np.isfinite(z1[i]):
            out[i] = 1
            continue
        if z1[i] >= WIDE_Z1 or (np.isfinite(z2[i]) and z2[i] >= WIDE_Z2):
            out[i] = 2
        elif z1[i] < ROUND_Z1 and (not np.isfinite(z2[i]) or z2[i] < ROUND_Z2):
            out[i] = 3
        else:
            out[i] = 1
    # a weak vowel frame (far below the loud level) reads as small, not wide / round
    out[(out >= 2) & (rel < WEAK_DB)] = 1
    return out, ref, rel


def _vote(cls, rel, nfr, fps):
    """100 Hz shapes -> one shape per video frame (energy-weighted vote; any closed majority wins silence)."""
    vis = np.zeros(nfr, np.int8)
    w = np.clip(rel + 40, 0, None)
    for f in range(nfr):
        a, b = int(round(f / fps / HOP)), int(round((f + 1) / fps / HOP))
        b = max(b, a + 1)
        c, ww = cls[a:b], w[a:b]
        if not len(c):
            continue
        score = np.bincount(c, weights=ww + 1e-3, minlength=4)
        if (c == 0).mean() >= .5:
            vis[f] = 0
        else:
            score[0] = 0
            vis[f] = int(np.argmax(score))
    return vis


def _smooth(vis):
    """3-frame majority (an isolated frame takes its neighbours' shape), then hold every run >= MIN_HOLD frames."""
    v = vis.copy()
    for i in range(1, len(v) - 1):
        if v[i - 1] == v[i + 1] != v[i]:
            v[i] = v[i - 1]
    i = 0
    while i < len(v):
        j = i
        while j < len(v) and v[j] == v[i]:
            j += 1
        if j - i < MIN_HOLD and len(v) >= MIN_HOLD:
            # too short: merge into the longer neighbour run (a closed gap of 1 frame next to speech opens)
            left = v[i - 1] if i > 0 else None
            right = v[j] if j < len(v) else None
            fill = left if right is None else (right if left is None else
                                                (left if _runlen(v, i - 1, -1) >= _runlen(v, j, 1) else right))
            if fill is not None:
                v[i:j] = fill
                i = max(0, i - MIN_HOLD)
                continue
        i = j
    return v


def _runlen(v, i, step):
    n, c = 0, v[i]
    while 0 <= i < len(v) and v[i] == c:
        n += 1; i += step
    return n


def _pauses(sil100, dur):
    """-> [(start, end)] s of silences inside the line (not its ends) at least PAUSE_MIN long."""
    out, i, n = [], 0, len(sil100)
    while i < n:
        if sil100[i]:
            j = i
            while j < n and sil100[j]:
                j += 1
            s, e = i * HOP, min(dur, j * HOP)
            if i > 0 and j < n and e - s >= PAUSE_MIN:
                out.append((round(s, 3), round(e, 3)))
            i = j
        else:
            i += 1
    return out


def _stress(F, rel, sil):
    """-> (nuclei [(t, score)], stressed [(t, strength 0..1)])."""
    from scipy.signal import find_peaks
    env = F["vow"].copy()
    k = 5
    env = np.convolve(env, np.ones(k) / k, mode="same")
    ref = float(np.percentile(env, 95))
    pk, prop = find_peaks(env, prominence=3.0, distance=int(.12 / HOP))
    pk = np.array([p for p in pk if env[p] > ref - 20 and not sil[p]], int)
    if not len(pk):
        return [], []
    e = env[pk]
    st = np.log2(np.nan_to_num(F["f0"], nan=0.0) + 1e-9) * 12
    pitch = []
    for p in pk:
        seg = F["f0"][max(0, p - 4):p + 5]
        seg = seg[np.isfinite(seg)]
        pitch.append(float(np.median(12 * np.log2(seg))) if len(seg) else np.nan)
    pitch = np.array(pitch)
    z = (e - e.mean()) / (e.std() + 1.5)
    if np.isfinite(pitch).sum() >= 2:
        pv = pitch[np.isfinite(pitch)]
        zp = np.where(np.isfinite(pitch), (pitch - pv.mean()) / (pv.std() + 1.5), 0.0)
        z = z + .6 * zp
    del st
    nuclei = [(round(p * HOP + WIN / 2, 3), round(float(s), 3)) for p, s in zip(pk, z)]
    speech = float((~sil).sum() * HOP)
    nmax = max(1, int(round(speech * STRESS_PER_S)))
    order = np.argsort(-z)
    chosen = []
    for j in order:
        t = nuclei[j][0]
        if len(chosen) >= nmax:
            break
        if chosen and z[j] < STRESS_Z:
            break
        if any(abs(t - c[0]) < STRESS_EVERY for c in chosen):
            continue
        chosen.append((t, float(z[j])))
    if len(pk) < 2:
        chosen = []
    zs = [c[1] for c in chosen]
    top = max(zs) if zs else 1.0
    stressed = sorted((t, round(float(np.clip(.6 + .4 * s / max(top, 1e-6), .6, 1.0)), 3)) for t, s in chosen)
    return nuclei, stressed


def analyze(a, sr, fps=30, prof=None, F=None):
    """Analyse one (trimmed) line -> dict(version, fps, dur, frames, vis (codes string), open [0..1 per frame],
    pauses [(s, e)], nuclei [(t, score)], stress [(t, strength)], level_db). Frame f covers [f / fps, (f+1) / fps)
    of the line's audio (before the LEAD_FRAMES shift, which `at` applies)."""
    a = np.asarray(a, np.float64)
    dur = len(a) / float(sr)
    nfr = max(1, int(math.ceil(dur * fps)))
    if len(a) < int(WIN * sr) + 2 or not np.isfinite(a).all() or np.abs(a).max() < 1e-5:
        return dict(version=VERSION, fps=fps, dur=round(dur, 4), frames=nfr, vis="C" * nfr, open=[0.0] * nfr,
                    pauses=[], nuclei=[], stress=[], level_db=-120.0)
    F = features(a, sr) if F is None else F
    P = prof or profile([F])
    cls, ref, rel = classify(F, P)
    sil = cls == 0
    sil_true = (rel < SILENCE_DB) | (F["db"] < FLOOR_DBFS)
    vis = _smooth(_vote(cls, rel, nfr, fps))
    # openness: loudness (dB above the gate) with a jaw term from F1; 0 when closed
    op = np.zeros(nfr)
    k = P["k"]
    for f in range(nfr):
        a0, b0 = int(round(f / fps / HOP)), max(int(round((f + 1) / fps / HOP)), int(round(f / fps / HOP)) + 1)
        r = rel[a0:b0]
        if not len(r) or vis[f] == 0:
            continue
        lv = float(np.clip((r.max() + 26.0) / 22.0, 0, 1))
        f1 = F["f1"][a0:b0] / k
        f1 = f1[np.isfinite(f1)]
        jaw = float(np.clip((np.median(f1) - 300) / 500, 0, 1)) if len(f1) else .3
        op[f] = round(max(.12, min(1.0, .7 * lv + .3 * jaw)) if lv > 0 else .12, 3)
    nuclei, stressed = _stress(F, rel, sil_true)
    fine = fine_track(F, P, cls, rel, vis, nfr, fps)
    jaw = jaw_track(F, vis, nfr, fps)
    return dict(version=VERSION, fps=fps, dur=round(dur, 4), frames=nfr, fine=fine, jaw=jaw,
                vis="".join(CODE[SHAPES[i]] for i in vis), open=[float(x) for x in op],
                pauses=_pauses(sil_true, dur), nuclei=nuclei, stress=stressed, level_db=round(ref, 2), profile=P)


# G15 fine visemes (the detail-tier mouth set, engine/hd.py VISEMES): a refinement of the four-shape track, never
# a different family: closed -> rest / mbp; small -> s / fv / th / eh; wide -> aa / ee; round -> oh / oo
FINE_CODE = {"rest": "R", "mbp": "M", "aa": "A", "ee": "E", "eh": "H", "oh": "O", "oo": "U", "fv": "F", "th": "T",
             "s": "S"}
FINE_DECODE = {v: k for k, v in FINE_CODE.items()}
FINE_FAMILY = {0: "RM", 1: "SFTH", 2: "AE", 3: "OU"}
FINE_DEFAULT = {0: "R", 1: "H", 2: "A", 3: "O"}
FRIC_S_HI = .55        # a fricative this bright (2.5-5 kHz share) is an s / sh (teeth together), else f / v
TONGUE_F1 = 420.0      # a weak voiced consonant frame with F1 under this: l / n / t / d (tongue tip shows)


def fine_track(F, P, cls, rel, vis, nfr, fps):
    """-> one fine viseme code per video frame (see FINE_CODE), consistent with the four-shape track `vis`."""
    k = P["k"]
    z1 = (F["f1"] / k - P["f1m"]) / P["f1s"]
    n = F["n"]
    sil = (rel < SILENCE_DB) | (F["db"] < FLOOR_DBFS)
    code = np.empty(n, dtype="<U1")
    for i in range(n):
        c_ = cls[i]
        if sil[i]:
            code[i] = "R"
        elif c_ == 0:
            code[i] = "M"
        elif c_ == 1:
            fric = F["hi"][i] > FRIC_HI and F["flat"][i] > FRIC_FLAT * .5 or F["flat"][i] > FRIC_FLAT and F["hi"][i] > .25
            burst = fric and any(sil[j] or cls[j] == 0 for j in range(max(0, i - 4), i))
            if burst:
                code[i] = "T"
            elif fric:
                code[i] = "S" if F["hi"][i] > FRIC_S_HI else "F"
            elif np.isfinite(F["f1"][i]) and F["f1"][i] / k < TONGUE_F1:
                code[i] = "T"
            else:
                code[i] = "H"
        elif c_ == 2:
            code[i] = "A" if np.isfinite(z1[i]) and z1[i] >= WIDE_Z1 else "E"
        else:
            code[i] = "O" if np.isfinite(z1[i]) and z1[i] > -.45 else "U"
    w = np.clip(rel + 40, 0, None)
    out = []
    for f in range(nfr):
        a, b = int(round(f / fps / HOP)), int(round((f + 1) / fps / HOP))
        b = max(b, a + 1)
        fam = FINE_FAMILY[int(vis[f])]
        score = {}
        for j in range(a, min(b, n)):
            if code[j] in fam:
                score[code[j]] = score.get(code[j], 0.0) + float(w[j]) + 1e-3
        out.append(max(score, key=score.get) if score else FINE_DEFAULT[int(vis[f])])
    return "".join(out)


def jaw_track(F, vis, nfr, fps):
    """G15: continuous jaw opening per video frame (0..1): the frame's mean RMS against the line's loud level,
    compressed; 0 on closed frames. The detail-tier mouth opens with it (the four-shape `open` saturates on loud
    speech; a realistic jaw follows the envelope syllable by syllable)."""
    rms = 10 ** (F["db"] / 20.0)
    ref = float(np.percentile(rms, 95)) if len(rms) else 1.0
    out = []
    for f in range(nfr):
        a, b = int(round(f / fps / HOP)), int(round((f + 1) / fps / HOP))
        b = max(b, a + 1)
        seg = rms[a:b]
        if not len(seg) or int(vis[f]) == 0 or ref <= 0:
            out.append(0.0)
            continue
        out.append(round(float(np.clip(np.mean(seg) / ref, 0, 1.15) ** .8), 3))
    return out


def jaw_at(L, tl, fps):
    if L is None or not L.get("jaw"):
        return None
    lf = float(L.get("fps") or fps)
    j = int(math.floor(tl * lf + 1e-6)) + LEAD_FRAMES
    if 0 <= j < int(L["frames"]):
        return float(L["jaw"][j])
    return 0.0


def fine_at(L, tl, fps):
    """Fine viseme name at line time tl (same frame as `at`), or None (no fine track / outside the line)."""
    if L is None or not L.get("fine"):
        return None
    lf = float(L.get("fps") or fps)
    j = int(math.floor(tl * lf + 1e-6)) + LEAD_FRAMES
    n = int(L["frames"])
    if j < 0 or j >= n:
        return "rest" if 0 <= j < n + MIN_HOLD else None
    return FINE_DECODE.get(L["fine"][j])


def analyze_lines(lines, fps=30):
    """lines: [(line id, mono audio, sample rate, speaker)] -> {line id: analysis}. The lines of one speaker share
    one profile (their pooled vowel space), so a short line is judged against the speaker's other lines."""
    feats = {lid: features(a, sr) for lid, a, sr, _ in lines
             if len(a) >= int(WIN * sr) + 2 and np.isfinite(a).all() and np.abs(a).max() >= 1e-5}
    by_sp = {}
    for lid, _, _, sp in lines:
        if lid in feats:
            by_sp.setdefault(sp, []).append(feats[lid])
    profs = {sp: profile(Fs) for sp, Fs in by_sp.items()}
    return {lid: analyze(a, sr, fps, prof=profs.get(sp), F=feats.get(lid)) for lid, a, sr, sp in lines}


# ------------------------------------------------------------------ lookup (render time)
def stress_pulse(L, tl):
    """0..1 brow-raise weight at line time tl (s): a smoothstep rise STRESS_RISE before each stressed nucleus, a
    hold, then a smooth fall."""
    best = 0.0
    for t0, s in L.get("stress") or ():
        d = tl - t0
        if d < -STRESS_RISE or d > STRESS_HOLD + STRESS_FALL:
            continue
        if d < 0:
            u = 1 + d / STRESS_RISE
        elif d <= STRESS_HOLD:
            u = 1.0
        else:
            u = 1 - (d - STRESS_HOLD) / STRESS_FALL
        u = u * u * (3 - 2 * u)
        best = max(best, u * float(s))
    return best


def at(L, tl, fps):
    """-> (shape name or None, openness, stress pulse) at line time tl (s since the line's first sample). None
    outside the line (the mouth keeps the expression's rest shape): the track starts LEAD_FRAMES early, and after
    its last frame the lips stay closed for MIN_HOLD frames before the rest shape returns (no one-frame shape at the
    end of a line)."""
    if L is None:
        return None, 0.0, 0.0
    lf = float(L.get("fps") or fps)
    j = int(math.floor(tl * lf + 1e-6)) + LEAD_FRAMES
    n = int(L["frames"])
    sp = stress_pulse(L, tl)
    if j < 0:
        return None, 0.0, sp
    if j >= n:
        return ("closed", 0.0, sp) if j < n + MIN_HOLD else (None, 0.0, sp)
    return DECODE[L["vis"][j]], float(L["open"][j]), sp


def in_pause(L, tl, edge=1.0 / 30):
    """True when line time tl is inside one of the line's pauses (minus `edge` s at each end for the lead)."""
    for s, e in L.get("pauses") or ():
        if s + edge <= tl <= e - edge:
            return True
    return False


class Voice(float):
    """A frame's mouth value for format 2 with lip sync: the float is the openness (0..1, what the engine used as
    the voice level), `vis` the mouth shape (None outside the line: the expression's rest mouth) and `stress` the
    brow-raise pulse (0..1). Arithmetic gives plain floats; pickles for the render workers."""

    def __new__(cls, level, vis=None, stress=0.0, fine=None, jaw=None):
        o = float.__new__(cls, level)
        o.vis = vis
        o.stress = float(stress)
        o.fine = fine
        o.jaw = jaw
        return o

    def __reduce__(self):
        return (Voice, (float(self), self.vis, self.stress, self.fine, self.jaw))

    def __repr__(self):
        return f"Voice({float(self):.3f}, {self.vis!r}, {self.stress:.2f})"


# ------------------------------------------------------------------ sidecars
def audio_sha1(path):
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()


def sidecar_path(audio_path):
    p = Path(audio_path)
    return p.with_name(p.stem + ".lipsync.json")


def _jsonable(L):
    return json.loads(json.dumps(L, default=float))


def sidecar(L, audio_path=None, out=None, line_id=None):
    """Write one line's analysis as JSON (default: <line>.lipsync.json next to its audio; tools/lipsync.py) -> path."""
    d = dict(L)
    if audio_path is not None:
        d["audio"] = Path(audio_path).name
        d["audio_sha1"] = audio_sha1(audio_path)
    if line_id:
        d["id"] = line_id
    p = Path(out) if out else sidecar_path(audio_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(_jsonable(d), indent=1))
    return p


def _lead(R, i):
    """The line's start in its shot: lead_in less a sound lead (S14: the line starts before the cut)."""
    from . import transitions
    return float(R["shots"][i].get("lead_in", 0)) - transitions.audio_shift(R, i)


def tel_block(R, A):
    """The telemetry header's `lipsync` block: per spoken shot (index as a string) its line id, lead-in, the
    analysis fps, length, shape track, pauses and stressed syllables (line time; engine/lipsync_gate.py)."""
    out = {"version": VERSION, "lead_frames": LEAD_FRAMES, "pause_min": PAUSE_MIN, "shots": {}}
    for i, L in sorted((A.get("lipsync") or {}).items()):
        s = R["shots"][i]
        out["shots"][str(i)] = {"id": s["id"], "speaker": s.get("speaker"), "lead": _lead(R, i),
                                "fps": L["fps"], "dur": L["dur"], "frames": L["frames"], "vis": L["vis"],
                                "pauses": [list(p) for p in L["pauses"]],
                                "stress": [[float(t), float(v)] for t, v in L["stress"]],
                                "nuclei": [[float(t), float(v)] for t, v in L["nuclei"]]}
    return _jsonable(out)


def write_episode(out_mp4, R, A):
    """`<video>.lipsync.json` next to a render: every spoken line's full analysis (shape track, openness, pauses,
    stress, speaker profile) -> path."""
    out_mp4 = Path(out_mp4)
    p = out_mp4.with_name(out_mp4.stem + ".lipsync.json")
    lines = {}
    for i, L in sorted((A.get("lipsync") or {}).items()):
        s = R["shots"][i]
        lines[s["id"]] = dict(L, shot=i, speaker=s.get("speaker"), lead=_lead(R, i),
                              summary=summary(L))
    p.write_text(json.dumps(_jsonable({"version": VERSION, "episode": R["ep"].get("id"), "lines": lines}),
                            indent=1))
    return p


def shape_counts(L):
    """-> {shape: frames} of a line's track."""
    out = {s: 0 for s in SHAPES}
    for ch in L["vis"]:
        out[DECODE[ch]] += 1
    return out


def summary(L):
    c = shape_counts(L)
    return dict(shapes=sum(1 for v in c.values() if v >= MIN_HOLD), counts=c, pauses=len(L["pauses"]),
                stress=len(L["stress"]), nuclei=len(L["nuclei"]), dur=L["dur"])


# ------------------------------------------------------------------ synthetic speech (tests, the gate tool)
VOWELS = {"a": (730, 1090, 2440), "i": (280, 2250, 2900), "e": (420, 2000, 2600), "o": (460, 820, 2450),
          "u": (310, 870, 2250)}
EXPECT = {"a": "wide", "i": "wide", "e": "wide", "o": "round", "u": "round", "-": "closed", "s": "small",
          "m": "closed"}


def synth_segment(kind, dur, sr=44100, f0=120.0, scale=1.0, seed=0, level=.5):
    """One synthetic segment: a vowel ('a', 'i', 'e', 'o', 'u': a glottal pulse train through formant resonators),
    '-' silence, 's' (hiss: high-passed noise) or 'm' (a nasal murmur: a buzz low-passed under 500 Hz)."""
    from scipy.signal import lfilter, butter
    n = int(dur * sr)
    t = np.arange(n) / sr
    rng = np.random.default_rng(seed)
    if kind == "-":
        return rng.normal(0, 1e-4, n)
    if kind == "s":
        b, a = butter(4, 3500 / (sr / 2), "high")
        x = lfilter(b, a, rng.normal(0, 1, n))
        return x / (np.abs(x).max() + 1e-9) * level * .5
    f = f0 * (1 + .03 * np.sin(2 * np.pi * 4 * t))
    ph = np.cumsum(f) / sr
    saw = (ph % 1.0)
    src = (saw - .5) - .5 * np.sin(2 * np.pi * ph)       # bright glottal-ish source, -12 dB/oct-ish after filters
    src = src + rng.normal(0, .01, n)
    if kind == "m":
        b, a = butter(4, 450 / (sr / 2), "low")
        x = lfilter(b, a, src)
        x = lfilter(b, a, x)
        return x / (np.abs(x).max() + 1e-9) * level * .22
    x = src
    for fq, bw in zip(np.array(VOWELS[kind]) * scale, (90, 110, 160)):
        r = math.exp(-math.pi * bw / sr)
        th = 2 * math.pi * fq / sr
        x = lfilter([1 - r], [1, -2 * r * math.cos(th), r * r], x)
    env = np.minimum(1, np.minimum(t / .02, (dur - t) / .02))
    x = x * env
    return x / (np.abs(x).max() + 1e-9) * level


def synth_line(spec, sr=44100, f0=120.0, scale=1.0):
    """spec: [(kind, seconds)] -> (audio, [(kind, start, end)])."""
    parts, marks, t = [], [], 0.0
    for i, (k, d) in enumerate(spec):
        parts.append(synth_segment(k, d, sr, f0, scale, seed=i))
        marks.append((k, t, t + d))
        t += d
    return np.concatenate(parts).astype(np.float32), marks


def vowel_test(fps=30, voices=((120.0, 1.0), (230.0, 1.2), (300.0, 1.3))):
    """Synthetic vowel test -> {"pass", "rows": [{voice, kind, expect, got (majority), share}]}: every segment's
    inner frames (one frame trimmed at each end for the lead and the hold) must take the expected shape."""
    spec = [("-", .3), ("a", .45), ("-", .25), ("i", .45), ("-", .2), ("u", .45), ("s", .2), ("e", .4),
            ("m", .25), ("o", .45), ("-", .3)]
    rows, ok = [], True
    for f0, sc in voices:
        a, marks = synth_line(spec, 44100, f0, sc)
        L = analyze(a, 44100, fps)
        for kind, s, e in marks:
            fr = [f for f in range(L["frames"]) if s + 1.5 / fps <= f / fps and (f + 1) / fps <= e - .5 / fps]
            got = [at(L, f / fps, fps)[0] or "closed" for f in fr]
            exp = EXPECT[kind]
            share = (sum(g == exp for g in got) / len(got)) if got else 0.0
            maj = max(set(got), key=got.count) if got else None
            good = share >= .8
            ok &= good
            rows.append(dict(voice=f"f0 {int(f0)} x{sc}", kind=kind, expect=exp, got=maj, share=round(share, 3),
                             ok=good))
    return {"pass": bool(ok), "rows": rows}
