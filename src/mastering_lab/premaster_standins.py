"""Numpy stand-ins for the pre-master fixes: the sound the owner approved in the step 2 spike.

Promoted from output/step2-spike/render_spike.py, numerically faithful at 48 kHz. Every
function takes and returns an (n, 2) float64 array of the same shape.

Thresholds here are ABSOLUTE dBFS. Candidates carry `threshold_rel_db` (relative to the
stem); the render step converts it with the spike's convention:

    threshold_db = reference_level_db(stem) + threshold_rel_db

where reference_level_db is the RMS of the samples louder than -40 dBFS peak ("active RMS").
"""
from __future__ import annotations

import numpy as np
from scipy import signal

from .saturation_curves import _shape   # == album_saturation_preview._shape

ACTIVE_FLOOR_DB = -40.0
COMP_KNEE_DB = 6.0                # compressor soft knee, full width (R7)
_SPIKE_RATE = 48000


def _db(v):
    return 20 * np.log10(np.maximum(v, 1e-12))


def reference_level_db(x) -> float:
    """Spike's stem level: RMS of samples whose peak (over channels) is above -40 dBFS."""
    x = np.asarray(x, dtype='float64')
    if x.size == 0: return -240.0
    loud = x[np.abs(x).max(1) > 10 ** (ACTIVE_FLOOR_DB / 20)]
    if loud.size == 0: return -240.0
    return float(_db(np.sqrt(np.mean(loud ** 2))))


def envelope(x, rate, att_ms, rel_ms):
    """One-pole peak follower on 64-sample block maxima (spike algorithm)."""
    lvl = np.abs(x).max(1)
    if lvl.size == 0: return lvl
    a, r = np.exp(-1 / (rate * att_ms / 1000)), np.exp(-1 / (rate * rel_ms / 1000))
    blk = 64; n = len(lvl) // blk * blk
    pk = np.r_[lvl[:n].reshape(-1, blk).max(1), [lvl[n:].max()] if n < len(lvl) else []]
    a, r = a ** blk, r ** blk
    env = np.empty_like(pk); e = 0.0
    for i, v in enumerate(pk):
        e = a * e + (1 - a) * v if v > e else r * e + (1 - r) * v
        env[i] = e
    return np.repeat(env, blk)[:len(lvl)]


def compress(x, rate, threshold_db, ratio, attack_ms=15, release_ms=150):
    """Soft-knee feed-forward compressor; returns (y, max_gr_db) with max_gr_db <= 0.

    The gain is smoothed in dB with a one-pole filter (as expand()): the envelope moves in
    64-sample blocks, and unsmoothed gain steps read as clicks once a high cut removes the
    stem's own highs (ruling R7)."""
    x = np.asarray(x, dtype='float64')
    env_db = _db(envelope(x, rate, attack_ms, release_ms) + 1e-9)
    over = env_db - threshold_db
    half = COMP_KNEE_DB / 2
    above = np.where(over >= half, over, np.where(over > -half, (over + half) ** 2 / (2 * COMP_KNEE_DB), 0.0))
    gr = -above * (1 - 1 / ratio)
    k = 0.995 ** (_SPIKE_RATE / rate)          # the spike's 0.995 at 48 kHz, as expand()
    gr = signal.lfilter([1 - k], [1, -k], gr)
    return x * (10 ** (gr / 20))[:, None], float(gr.min()) if gr.size else 0.0


def expand(x, rate, threshold_db, depth_db=-6, ratio=2.0):
    """Downward expander below threshold, never more than depth_db, gain smoothed."""
    x = np.asarray(x, dtype='float64')
    env_db = _db(envelope(x, rate, 2, 150) + 1e-9)
    under = np.maximum(threshold_db - env_db, 0)
    g = np.maximum(-under * (ratio - 1), depth_db)
    k = 0.995 ** (_SPIKE_RATE / rate)          # the spike's 0.995 at 48 kHz
    g = signal.lfilter([1 - k], [1, -k], g)
    return x * (10 ** (g / 20))[:, None]


def saturate(x, rate, style, drive, mix):
    """The app's saturation curves with 4x oversampling, blended dry/wet."""
    x = np.asarray(x, dtype='float64')
    up = signal.resample_poly(x, 4, 1, axis=0)
    wet = signal.resample_poly(_shape(up, style, drive), 1, 4, axis=0)[:len(x)]
    return x * (1 - mix) + wet * mix


def saturate_low(x, rate, split_hz, style, drive, mix):
    """Saturate only the band below split_hz; adds its new harmonics, keeps the rest."""
    x = np.asarray(x, dtype='float64')
    sos = signal.butter(4, split_hz, 'low', fs=rate, output='sos')
    low = signal.sosfiltfilt(sos, x, axis=0)
    sat = saturate(low, rate, style, drive, 1.0)
    return x + mix * (sat - low)


def width(x, rate, blend):
    """Doubler: two modulated short delays (14 / 21 ms) L/R, high-passed at 250 Hz."""
    x = np.asarray(x, dtype='float64')
    m = x.mean(1); n = len(m); t = np.arange(n) / rate

    def vdelay(ms, depth_ms, hz):
        d = (ms + depth_ms * np.sin(2 * np.pi * hz * t)) * rate / 1000
        return np.interp(np.arange(n) - d, np.arange(n), m, left=0)

    hp = signal.butter(2, 250, 'high', fs=rate, output='sos')
    L = signal.sosfilt(hp, vdelay(14, 1.2, 0.31)); R = signal.sosfilt(hp, vdelay(21, 1.5, 0.23))
    return x + blend * np.stack([L, R], 1)


def level(x, gain_db=None, mute=False):
    x = np.asarray(x, dtype='float64')
    if mute: return np.zeros_like(x)
    if gain_db is None: return x.copy()
    return x * 10 ** (gain_db / 20)


def declick(x, rate, spans_s, pad_ms=1.0, max_ms=3.0):
    """Replace each click span (plus pad_ms each side) with a cubic through 4 ms of samples on
    each side, per channel. Spans longer than max_ms are left alone. Returns a new array."""
    from scipy.interpolate import CubicSpline
    y = np.array(x, dtype='float64', copy=True)
    if y.ndim != 2 or len(y) == 0:
        return y
    n = len(y)
    pad = int(round(pad_ms * rate / 1000))
    ctx = max(2, int(round(4 * rate / 1000)))
    for a, b in spans_s or []:
        if (float(b) - float(a)) * 1000 > max_ms + 1e-9:
            continue
        i0 = max(int(round(float(a) * rate)) - pad, 0)
        i1 = min(int(round(float(b) * rate)) + pad + 1, n)        # exclusive
        left = np.arange(max(i0 - ctx, 0), i0)
        right = np.arange(i1, min(i1 + ctx, n))
        if i1 <= i0 or len(left) + len(right) < 4:
            continue
        idx = np.r_[left, right]
        gap = np.arange(i0, i1)
        for c in range(y.shape[1]):
            y[gap, c] = CubicSpline(idx, x[idx, c])(gap)
    return y
