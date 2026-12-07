"""Whole-song measurements for the Learning tab (numpy/scipy/pyloudnorm only)."""
from __future__ import annotations

import numpy as np
from scipy.signal import resample_poly, welch

from .learning_simulate import SYSTEMS, car_noise, simulate
from .reference_learning import BANDS_HZ

THIRD_OCTAVE_HZ: tuple = (
    25.0, 31.5, 40.0, 50.0, 63.0, 80.0, 100.0, 125.0, 160.0, 200.0, 250.0, 315.0,
    400.0, 500.0, 630.0, 800.0, 1000.0, 1250.0, 1600.0, 2000.0, 2500.0, 3150.0,
    4000.0, 5000.0, 6300.0, 8000.0, 10000.0, 12500.0, 16000.0, 20000.0,
)
_FLOOR = 1e-20
_SILENT_LUFS = -70.0


def _db_power(value: float) -> float:
    return float(10.0 * np.log10(max(float(value), _FLOOR)))


def _ratio_db(num: float, den: float) -> float:
    return float(10.0 * np.log10(max(float(num), _FLOOR) / max(float(den), _FLOOR)))


def _rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.square(x, dtype=np.float64)))) if x.size else 0.0


def _band_power(freq: np.ndarray, psd: np.ndarray, lo: float, hi: float) -> float:
    return float(psd[(freq >= lo) & (freq < hi)].sum())


def _lufs_i(audio: np.ndarray, rate: int) -> float:
    import pyloudnorm as pyln
    if len(audio) < int(0.4 * rate) + 1 or not np.any(audio):
        return _SILENT_LUFS
    value = float(pyln.Meter(rate, block_size=0.4).integrated_loudness(audio.astype(np.float64)))
    return value if np.isfinite(value) else _SILENT_LUFS


def _k_weight(x: np.ndarray, rate: int) -> np.ndarray:
    """ITU-R BS.1770 K-weighting (high shelf then high pass), axis 0."""
    from scipy.signal import lfilter
    k = np.tan(np.pi * 1681.9744509555319 / rate)
    q = 0.7071752369554196
    vh = 10 ** (3.999843853973347 / 20)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    b = [(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0]
    a = [1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0]
    x = lfilter(b, a, x, axis=0)
    k = np.tan(np.pi * 38.13547087613982 / rate)
    q = 0.5003270373238773
    a0 = 1 + k / q + k * k
    return lfilter([1.0, -2.0, 1.0], [1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0], x, axis=0)


def _lra(audio: np.ndarray, rate: int) -> float:
    """95th - 10th percentile of 3 s short-term loudness (hop 1 s), only dropping blocks below -70."""
    win, hop = 3 * rate, rate
    if len(audio) < win or not np.any(audio):
        return 0.0
    x = _k_weight(audio.astype(np.float64), rate)
    n = (len(x) - win) // hop + 1
    energy = np.array([np.sum(np.mean(np.square(x[i * hop:i * hop + win]), axis=0)) for i in range(n)])
    energy = energy[energy > 0]
    if energy.size == 0:
        return 0.0
    loud = -0.691 + 10 * np.log10(energy)
    loud = loud[loud >= _SILENT_LUFS]
    if loud.size < 2:
        return 0.0
    return float(np.percentile(loud, 95) - np.percentile(loud, 10))


def _true_peak_dbfs(audio: np.ndarray) -> float:
    if not audio.size:
        return -120.0
    up = resample_poly(audio.astype(np.float32), 4, 1, axis=0)
    peak = max(float(np.abs(up).max()), float(np.abs(audio).max()))
    return float(20 * np.log10(max(peak, 1e-6)))


def measure(audio, rate: int, *, max_hz: float | None = None) -> dict:
    """Measure a stereo (frames, 2) float array."""
    x = np.asarray(audio, dtype=np.float32)
    if x.ndim == 1:
        x = np.stack([x, x], axis=1)
    left, right = x[:, 0].astype(np.float64), x[:, 1].astype(np.float64)
    mid, side = (left + right) / 2, (left - right) / 2

    rms_all = _rms(x)
    peak = float(np.abs(x).max()) if x.size else 0.0
    crest = float(20 * np.log10(peak / rms_all)) if rms_all > 0 and peak > 0 else 0.0

    nperseg = min(8192, max(256, len(mid)))
    freq, psd = welch(mid, fs=rate, nperseg=nperseg)
    _, psd_side = welch(side, fs=rate, nperseg=nperseg)
    total = float(psd.sum())

    bands = []
    for c in THIRD_OCTAVE_HZ:
        lo, hi = c * 2 ** (-1 / 6), c * 2 ** (1 / 6)
        if (max_hz is not None and c > max_hz) or lo >= rate / 2:
            bands.append(None)
        else:
            bands.append(_ratio_db(_band_power(freq, psd, lo, hi), total))

    shares = np.array([_band_power(freq, psd, lo, hi) for lo, hi in BANDS_HZ])
    share_sum = float(shares.sum())
    shares_8 = [float(s / share_sum) if share_sum > 0 else 0.0 for s in shares]

    width = {}
    for name, (lo, hi) in {'low': (0, 250), 'mid': (250, 4000), 'high': (4000, np.inf)}.items():
        width[name] = _ratio_db(_band_power(freq, psd_side, lo, hi), _band_power(freq, psd, lo, hi))

    denom = float(np.sqrt(np.sum(left ** 2) * np.sum(right ** 2)))
    corr = float(np.sum(left * right) / denom) if denom > 0 else 1.0
    mono_rms = _rms(mid)
    mono_loss = float(20 * np.log10(mono_rms / rms_all)) if rms_all > 0 and mono_rms > 0 else (
        0.0 if rms_all == 0 else -120.0)

    return {
        'lufs_i': _lufs_i(x, rate),
        'lra_lu': _lra(x, rate),
        'true_peak_dbfs': _true_peak_dbfs(x),
        'crest_db': crest,
        'bands_db': bands,
        'harsh_db': _ratio_db(_band_power(freq, psd, 2000, 5000), total),
        'low_db': _ratio_db(_band_power(freq, psd, 0, 120), total),
        'presence_db': _ratio_db(_band_power(freq, psd, 1000, 4000), total),
        'width_db': width,
        'mono_correlation': corr,
        'mono_loss_db': mono_loss,
        'spectral_shares_8': shares_8,
    }


def measure_systems(audio, rate: int, settings: dict, *, max_hz: float | None = None) -> dict:
    out = {'plain': measure(audio, rate, max_hz=max_hz)}
    for system in SYSTEMS:
        out[system] = measure(simulate(audio, rate, system, settings, noise=True), rate, max_hz=max_hz)
    return out


def vocal_clarity_db(vocal, rest, rate: int, settings: dict, *, system: str | None = 'car'):
    """Median 1-4 kHz vocal-to-rest ratio (dB) over vocal-active 400 ms blocks, or None."""
    v = np.asarray(vocal, dtype=np.float32)
    r = np.asarray(rest, dtype=np.float32)
    n = min(len(v), len(r))
    v, r = v[:n], r[:n]
    if system is not None:
        v = simulate(v, rate, system, settings, noise=False)
        r = simulate(r, rate, system, settings, noise=False)
        if system == 'car' and n:
            rms = _rms(v + r)
            r = r + car_noise(n, rate, rms, settings)
    vm = v.astype(np.float64).mean(axis=1)
    rm = r.astype(np.float64).mean(axis=1)
    block = int(0.4 * rate)
    count = n // block
    if count < 1:
        return None
    window = np.hanning(block)
    freq = np.fft.rfftfreq(block, 1 / rate)
    mask = (freq >= 1000) & (freq < 4000)
    levels, vp, rp = [], [], []
    for i in range(count):
        seg_v = vm[i * block:(i + 1) * block]
        seg_r = rm[i * block:(i + 1) * block]
        levels.append(_rms(seg_v))
        vp.append(float(np.sum(np.abs(np.fft.rfft(seg_v * window))[mask] ** 2)))
        rp.append(float(np.sum(np.abs(np.fft.rfft(seg_r * window))[mask] ** 2)))
    levels = np.array(levels)
    ref = float(np.percentile(levels, 95))
    if ref <= 1e-9:
        return None
    active = levels >= ref * 10 ** (-20 / 20)
    if not active.any():
        return None
    ratios = [_ratio_db(vp[i], rp[i]) for i in np.flatnonzero(active)]
    return float(np.median(ratios))
