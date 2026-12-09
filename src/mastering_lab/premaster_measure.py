"""Per-stem measurement for AI pre-master (levels, third-octave balance, resonances, stereo)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

from .premaster_roles import role_of

CENTRES = [31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000,
           1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000, 20000]
SILENT_PEAK_DB = -90.0
_FLOOR = 1e-12


def _db(v):
    return 20 * np.log10(np.maximum(v, _FLOOR))


def _pdb(v):
    return 10 * np.log10(np.maximum(v, 1e-20))


def _load(path):
    x, sr = sf.read(str(path), dtype='float32', always_2d=True)
    if x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    elif x.shape[1] > 2:
        x = x[:, :2]
    return x, sr


def _frame_size(sr):
    return int(2 ** round(np.log2(8192 * sr / 48000)))


def _band_sum(power, freqs, c):
    k = (freqs >= c / 2 ** (1 / 6)) & (freqs < c * 2 ** (1 / 6))
    return power[k].sum() if k.any() else 0.0


def measure_stem(path) -> dict:
    x, sr = _load(path)
    m = x.mean(1)
    peak = float(_db(np.abs(x).max())) if x.size else -240.0
    rms = float(_db(np.sqrt((m.astype('float64') ** 2).mean()))) if m.size else -240.0
    silent = bool(peak < SILENT_PEAK_DB)

    N = _frame_size(sr)
    hop = N // 2
    if len(m) < N:
        m = np.pad(m, (0, N - len(m)))
        x = np.pad(x, ((0, N - len(x)), (0, 0)))
    frames = 1 + (len(m) - N) // hop
    idx = np.arange(N)[None, :] + hop * np.arange(frames)[:, None]
    win = signal.get_window('hann', N)
    M = np.abs(np.fft.rfft(m[idx] * win, axis=1)) ** 2
    freqs = np.fft.rfftfreq(N, 1 / sr)
    fdb = _db(np.sqrt((m[idx].astype('float64') ** 2).mean(1)))
    active = fdb > fdb.max() - 40
    active_pct = float(active.mean() * 100)

    Ma = M[active].mean(0)
    bands = {c: float(_pdb(_band_sum(Ma, freqs, c))) for c in CENTRES}
    peakb = max(bands.values())
    rel = {c: round(v - peakb, 1) for c, v in bands.items()}

    q = active & (fdb < np.percentile(fdb[active], 15)) if active.sum() > 10 else active
    Mq = M[q].mean(0) if q.any() else Ma
    floor_rel = {c: round(float(_pdb(_band_sum(Mq, freqs, c))) - bands[c], 1) for c in CENTRES}

    l, r = x[::4, 0].astype('float64'), x[::4, 1].astype('float64')
    if l.std() > 1e-9 and r.std() > 1e-9:
        corr = float(np.corrcoef(l, r)[0, 1])
    else:
        corr = 1.0

    res = []
    if not silent:
        sp = _pdb(Ma)
        win_len = min(301, (len(sp) - 1) // 2 * 2 - 1)
        if win_len > 5:
            prom = sp - signal.savgol_filter(sp, win_len, 2)
            pk, _ = signal.find_peaks(prom, height=9, distance=20)
            res = [[round(float(freqs[p])), round(float(prom[p]), 1)]
                   for p in pk if 150 <= freqs[p] <= 12000]
            res = sorted(res, key=lambda t: -t[1])[:8]

    real = [c for c in CENTRES if rel[c] > -30]
    return dict(
        peak_dbfs=round(peak, 1), rms_dbfs=round(rms, 1), active_pct=round(active_pct),
        stereo_corr=round(corr, 3), bands_rel=rel, quiet_floor_rel=floor_rel,
        resonances=res, lowest_real_band_hz=float(real[0]) if real else 0.0, silent=silent,
        presence_db=round(float(_pdb(_band_sum_range(Ma, freqs, 3000, 6000))), 1),
    )


def _band_sum_range(power, freqs, lo, hi):
    k = (freqs >= lo) & (freqs < hi)
    return power[k].sum() if k.any() else 0.0


def measure_song(paths: dict) -> dict:
    stems = {name: measure_stem(p) for name, p in paths.items()}
    lead = next((n for n, p in paths.items() if role_of({'file': str(p)}) == 'lead_vocal'), None)
    masking = {}
    if lead is not None and not stems[lead]['silent']:
        for n, m in stems.items():
            if n != lead:
                masking[n] = round(m['presence_db'] - stems[lead]['presence_db'], 1)
    return {'stems': stems, 'masking': masking}


def band_threshold_db(path, hz, offset_db) -> float:
    """75th-percentile level of an iirpeak(hz, Q=4) band on louder-than-median frames + offset."""
    x, sr = _load(path)
    m = x.mean(1).astype('float64')
    hz = min(float(hz), sr / 2 * 0.95)
    b, a = signal.iirpeak(hz / (sr / 2), 4)
    y = signal.lfilter(b, a, m)
    blk = max(int(0.05 * sr), 1)
    nb = len(y) // blk
    if nb < 1:
        return float(_db(np.sqrt((y ** 2).mean() if len(y) else 0.0)) + offset_db)
    env = _db(np.sqrt((y[:nb * blk].reshape(nb, blk) ** 2).mean(1)))
    loud = env[env >= np.median(env)]
    return float(np.percentile(loud, 75) + offset_db)


# ---- ring probe for the judge (ruling R26) ------------------------------------------------
PROBE_HALF_OCT = 1 / 24          # narrow band: +-1/24 octave around the ring (about a Q8 notch)
PROBE_TOLERANCE = 0.03           # prominence: the max within 3 % (or 6 Hz) of the ring


PROBE_FRAME_FACTOR = 4           # R32: 4 x the measure_stem frame (32768 at 48 kHz, 1.5 Hz bins)


def _active_spectrum(path, factor=1):
    """(freqs, mean power spectrum of the mono fold on active frames), as measure_stem;
    `factor` lengthens the frame for finer frequency resolution."""
    x, sr = _load(path)
    m = x.mean(1).astype('float64')
    N = _frame_size(sr) * int(factor)
    hop = N // 2
    if len(m) < N:
        m = np.pad(m, (0, N - len(m)))
    frames = 1 + (len(m) - N) // hop
    win = signal.get_window('hann', N)
    freqs = np.fft.rfftfreq(N, 1 / sr)
    acc = np.zeros(len(freqs))
    levels = np.empty(frames)
    for i in range(frames):                      # framewise: modest memory on long songs
        seg = m[i * hop:i * hop + N]
        levels[i] = _db(np.sqrt((seg ** 2).mean()))
    active = levels > levels.max() - 40
    count = 0
    for i in np.nonzero(active)[0]:
        seg = m[i * hop:i * hop + N]
        acc += np.abs(np.fft.rfft(seg * win)) ** 2
        count += 1
    return freqs, acc / max(count, 1)


def probe(path, freqs_hz, q=None) -> dict:
    """{hz: {'level_rel_db', 'prom_db'}} for each requested frequency.

    level_rel_db: power in a narrow band around hz minus the stem's broadband power (dB), so
    it does not depend on how loud the stem is, and other EQ moves (a low cut far below) barely
    move it. The band is +-1/24 octave, or, for a frequency given a Q in `q` ({hz: Q}, a
    notch), the notch's own -3 dB bandwidth hz +- hz/(2Q) (R32), on a long frame (1.5 Hz bins
    at 48 kHz) so a Q8 band at 300 Hz spans many bins. prom_db: prominence over the smoothed
    spectrum at hz, as measure_stem's rings (on the measure_stem frame)."""
    q = {float(k): float(v) for k, v in (q or {}).items() if v}
    f, p = _active_spectrum(path)
    fine = _active_spectrum(path, PROBE_FRAME_FACTOR) if q else None
    total = float(p.sum())
    sp = _pdb(p)
    win_len = min(301, (len(sp) - 1) // 2 * 2 - 1)
    prom = sp - signal.savgol_filter(sp, win_len, 2) if win_len > 5 else np.zeros_like(sp)
    out = {}
    for hz in freqs_hz:
        hz = float(hz)
        k = (f >= hz * 2 ** -PROBE_HALF_OCT) & (f <= hz * 2 ** PROBE_HALF_OCT)
        if not k.any():
            k = np.abs(f - hz) == np.abs(f - hz).min()
        w = np.abs(f - hz) <= max(6.0, PROBE_TOLERANCE * hz)
        if not w.any():
            w = k
        level = float(_pdb(p[k].sum()) - _pdb(total))
        if hz in q:
            ff, fp = fine
            half = hz / (2 * q[hz])
            kk = (ff >= hz - half) & (ff <= hz + half)
            if not kk.any():
                kk = np.abs(ff - hz) == np.abs(ff - hz).min()
            level = float(_pdb(fp[kk].sum()) - _pdb(fp.sum()))
        out[hz] = {'level_rel_db': round(level, 2),
                   'prom_db': round(float(prom[w].max()), 2)}
    return out
