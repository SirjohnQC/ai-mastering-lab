"""Enhance: shape measurement and the learned Mixea target (numpy/scipy only)."""
from __future__ import annotations

import hashlib
import json
import math
from datetime import date
from pathlib import Path

import numpy as np

from .learning_measure import _lufs_i

BAND_EDGES_HZ: tuple = (20.0, 60.0, 120.0, 250.0, 500.0, 1000.0, 2000.0, 3500.0,
                        5000.0, 8000.0, 12000.0, 16000.0, 20000.0)
BAND_CENTRES_HZ: tuple = tuple(
    math.sqrt(lo * hi) for lo, hi in zip(BAND_EDGES_HZ[:-1], BAND_EDGES_HZ[1:]))
STRENGTHS = {'off': 0.0, 'light': 0.3, 'medium': 0.5}
# Owner listening (2026-12-19, "Everyday" vs Mixea): width follows the target twice as far as tone
# (Mixea was wider), and the two bass bands (20-120 Hz) 1.5x as far (between ours and Mixea's bass).
WIDTH_GAIN = 2.0
BASS_GAIN = 1.5
_BASS_BANDS = 2
# Voice guard (owner, 2026-12-19: "the voice feels a bit less in front"): the voice range widens at
# plain strength, then the mid there gets back the centre share the widening took, at most +1 dB.
VOICE_BANDS = (5, 6, 7)          # 1-2, 2-3.5, 3.5-5 kHz
VOICE_LIFT_MAX_DB = 1.0
_VOICE_GUARD_VERSION = 1
_VOICE_FLOOR_DB = -120.0
LEVEL_NAMES = {'off': ('Désactivé', 'Off'), 'light': ('Léger', 'Light'), 'medium': ('Moyen', 'Medium')}
TARGET_SCHEMA = 1
_FLOOR = 1e-20
_SPREAD_FLOOR_DBFS = -70.0


def _as_2d(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    return x


def short_term_spread_db(x: np.ndarray, sr: int) -> float | None:
    """p95 - p10 of plain RMS (dB) over 3 s windows, 1 s hop; windows below -70 dBFS dropped."""
    x = _as_2d(x)
    win, hop = 3 * sr, sr
    levels = []
    for start in range(0, x.shape[0] - win + 1, hop):
        seg = x[start:start + win]
        rms = float(np.sqrt(np.mean(np.square(seg))))
        db = 20.0 * math.log10(max(rms, 1e-12))
        if db >= _SPREAD_FLOOR_DBFS:
            levels.append(db)
    if len(levels) < 2:
        return None
    return float(np.percentile(levels, 95) - np.percentile(levels, 10))


def _band_db(x: np.ndarray, sr: int) -> list:
    """Mean Welch power spectral density (dB per Hz) in each band."""
    from scipy.signal import welch
    freq, psd = welch(x, fs=sr, window='hann', nperseg=8192, scaling='density')
    out = []
    for lo, hi in zip(BAND_EDGES_HZ[:-1], BAND_EDGES_HZ[1:]):
        if lo >= sr / 2.0:
            out.append(None)
            continue
        power = float(psd[(freq >= lo) & (freq < hi)].mean())
        out.append(float(10.0 * np.log10(max(power, _FLOOR))))
    return out


def measure_shape(x: np.ndarray, sr: int) -> dict:
    x = _as_2d(x)
    if x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    lufs = float(_lufs_i(x, sr))
    mid = (x[:, 0] + x[:, 1]) / 2.0
    side = (x[:, 0] - x[:, 1]) / 2.0
    mid_abs, side_abs = _band_db(mid, sr), _band_db(side, sr)
    mid_db = [None if m is None else m - lufs for m in mid_abs]
    svm = [None if (m is None or s is None) else s - m for m, s in zip(mid_abs, side_abs)]
    return {'lufs': lufs, 'mid_db': mid_db, 'side_vs_mid_db': svm,
            'spread_db': short_term_spread_db(x, sr)}


def _asset_path() -> Path:
    return Path(__file__).resolve().parent / 'assets' / 'enhance_target.json'


def _check_list(name: str, values) -> None:
    if not isinstance(values, list) or len(values) != 12:
        raise ValueError(f'{name} must be a list of 12 numbers')
    for v in values:
        if v is None:
            continue
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            raise ValueError(f'{name} has a non-finite value')


def load_target(root: Path | None) -> dict:
    path = None
    if root is not None:
        candidate = Path(root) / 'settings' / 'enhance_target.json'
        if candidate.exists():
            path = candidate
    if path is None:
        path = _asset_path()
    raw = path.read_bytes()
    try:
        data = json.loads(raw.decode('utf-8'))
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValueError(f'unreadable JSON ({exc})') from exc
    if not isinstance(data, dict):
        raise ValueError('target is not an object')
    if data.get('schema') != TARGET_SCHEMA:
        raise ValueError(f'wrong schema {data.get("schema")!r}')
    _check_list('mid_db', data.get('mid_db'))
    _check_list('side_vs_mid_db', data.get('side_vs_mid_db'))
    glue = data.get('glue_spread_db')
    if isinstance(glue, bool) or not isinstance(glue, (int, float)) or not math.isfinite(glue):
        raise ValueError('glue_spread_db is not a finite number')
    data['sha256'] = hashlib.sha256(raw).hexdigest()
    return data


def _mean_bands(rows: list) -> list:
    out = []
    for i in range(12):
        vals = [r[i] for r in rows]
        out.append(None if any(v is None for v in vals) else float(np.mean(vals)))
    return out


def learn_target(pairs: list) -> dict:
    import soundfile as sf
    if not pairs:
        raise ValueError('at least one before/after pair is needed')
    afters, glue, names = [], [], []
    for before, after in pairs:
        xb, srb = sf.read(str(before), dtype='float64', always_2d=True)
        xa, sra = sf.read(str(after), dtype='float64', always_2d=True)
        sb, sa = short_term_spread_db(xb, srb), short_term_spread_db(xa, sra)
        if sb is not None and sa is not None:
            glue.append(sb - sa)
        afters.append(measure_shape(xa, sra))
        names.append({'before': Path(before).name, 'after': Path(after).name})
    return {
        'schema': TARGET_SCHEMA,
        'mid_db': _mean_bands([s['mid_db'] for s in afters]),
        'side_vs_mid_db': _mean_bands([s['side_vs_mid_db'] for s in afters]),
        'glue_spread_db': float(np.mean(glue)) if glue else 0.0,
        'learned_from': names,
        'date': date.today().isoformat(),
    }


# ---- Tone and width moves, EQ curves, linear-phase FIR, mono check ----

_TONE_LIMIT_DB = 3.0
_SIDE_MIN_DB, _SIDE_MAX_DB = -1.0, 3.0
_AIR_FLOOR_DB = -75.0          # band 11 (16-20 kHz) below this re LUFS is left alone
_SIDE_ZERO_BELOW_HZ = 150.0
_MONO_GAP_LIMIT_DB = 0.5
_FIR_SECONDS = 0.085


def _clamp(v: float, lo: float, hi: float) -> float:
    return float(min(hi, max(lo, v)))


def tone_moves(song_mid: list, target_mid: list, strength: float) -> list:
    """Per-band tone moves in dB: strength x (target - song), clamped to +/-3 dB."""
    out = []
    for i, (s, t) in enumerate(zip(song_mid, target_mid)):
        if s is None or t is None or (i == 11 and s < _AIR_FLOOR_DB):
            out.append(0.0)
            continue
        out.append(_clamp(strength * (t - s), -_TONE_LIMIT_DB, _TONE_LIMIT_DB))
    return out


def width_moves(song_sm: list, target_sm: list, strength: float) -> list:
    """Per-band side moves in dB: strength x (target - song), clamped to -1..+3 dB; bands 0-1 are 0."""
    out = []
    for i, (s, t) in enumerate(zip(song_sm, target_sm)):
        if i < 2 or s is None or t is None:
            out.append(0.0)
            continue
        out.append(_clamp(strength * (t - s), _SIDE_MIN_DB, _SIDE_MAX_DB))
    return out


def curve_db(freqs: np.ndarray, moves: list, *, zero_below_hz: float | None = None) -> np.ndarray:
    """Smooth gain curve (dB): linear in log10(f) across band centres, flat outside the end centres.

    With zero_below_hz the gain is 0 at and below that frequency and ramps linearly in log-f
    from 0 there up to the curve value at the 120-250 Hz band centre.
    """
    f = np.asarray(freqs, dtype=np.float64)
    logf = np.log10(np.maximum(f, 1e-3))
    logc = np.log10(np.asarray(BAND_CENTRES_HZ))
    vals = np.asarray([0.0 if m is None else float(m) for m in moves], dtype=np.float64)
    c = np.interp(logf, logc, vals)
    if zero_below_hz is not None:
        c = c.copy()
        lz = math.log10(zero_below_hz)
        lr = float(logc[2])
        if lr > lz:
            ramp = (f > zero_below_hz) & (logf < lr)
            c[ramp] = float(np.interp(lr, logc, vals)) * (logf[ramp] - lz) / (lr - lz)
        c[f <= zero_below_hz] = 0.0
    return c


def _numtaps(sr: int) -> int:
    return 2 * int(round(sr * _FIR_SECONDS)) + 1


def _design_fir(sr: int, db: np.ndarray, grid: np.ndarray) -> np.ndarray:
    from scipy.signal import firwin2
    return firwin2(_numtaps(sr), grid, 10.0 ** (db / 20.0), fs=sr)


def _fir_grid(sr: int) -> np.ndarray:
    nyq = sr / 2.0
    inner = np.geomspace(5.0, nyq * 0.999, 1024)
    return np.concatenate([[0.0], inner, [nyq]])


def _mono_gap_db(mid: np.ndarray, side: np.ndarray, sr: int) -> float:
    """LUFS(stereo) - LUFS(mono fold with M in both channels). Always finite."""
    stereo = np.column_stack([mid + side, mid - side])
    loud = float(_lufs_i(stereo, sr))
    del stereo
    mono = float(_lufs_i(np.column_stack([mid, mid]), sr))
    gap = loud - mono
    return gap if math.isfinite(gap) else 0.0


def voice_share_db(mid: np.ndarray, side: np.ndarray, sr: int) -> float | None:
    """Centre share of the voice range: 10*log10(mid power / (mid + side power)) over VOICE_BANDS."""
    m_db, s_db = _band_db(mid, sr), _band_db(side, sr)
    m = sum(10.0 ** (m_db[i] / 10.0) for i in VOICE_BANDS if m_db[i] is not None)
    sd = sum(10.0 ** (s_db[i] / 10.0) for i in VOICE_BANDS if s_db[i] is not None)
    # None when the voice range is silent (below -120 dB/Hz): no voice there to keep in front.
    if not math.isfinite(m + sd) or m + sd < 10.0 ** (_VOICE_FLOOR_DB / 10.0):
        return None
    return float(10.0 * math.log10(max(m, _FLOOR) / (m + sd)))


def apply_tone_width(x: np.ndarray, sr: int, tone: list, side: list, *, stop=None) -> tuple:
    """Mid gets FIR(tone); side gets FIR(tone + side curve). Linear phase, zero delay.

    Mono check: the stereo-minus-mono gap is measured after the tone stage and after width;
    if it grows by more than 0.5 dB the side moves are halved once.
    """
    from scipy.signal import oaconvolve

    def _conv(sig: np.ndarray, h: np.ndarray) -> np.ndarray:
        if stop is not None and stop.is_set():
            from .auto_master import MasteringCancelled
            raise MasteringCancelled('cancelled')
        return oaconvolve(sig, h, mode='same')

    x = _as_2d(x)
    n_ch = x.shape[1]
    grid = _fir_grid(sr)
    tone_db = curve_db(grid, tone)
    h_tone = _design_fir(sr, tone_db, grid)
    side_moves = [float(v) for v in side]

    if n_ch == 1:
        y = _conv(x[:, 0], h_tone)[:, None]
        return y, {'side_db': [0.0] * 12, 'mono_fallback': False,
                   'mono_gap_before_db': 0.0, 'mono_gap_after_db': 0.0, 'voice_lift_db': 0.0}

    m_raw = (x[:, 0] + x[:, 1]) / 2.0
    mid = _conv(m_raw, h_tone)
    s_raw = (x[:, 0] - x[:, 1]) / 2.0
    s_tone = _conv(s_raw, h_tone)
    gap_before = _mono_gap_db(mid, s_tone, sr)

    def _side_stage(moves: list) -> np.ndarray:
        if not any(moves):
            return s_tone
        db = tone_db + curve_db(grid, moves, zero_below_hz=_SIDE_ZERO_BELOW_HZ)
        return _conv(s_raw, _design_fir(sr, db, grid))

    s_out = _side_stage(side_moves)
    gap_after = _mono_gap_db(mid, s_out, sr)
    fallback = False
    if gap_after - gap_before > _MONO_GAP_LIMIT_DB:
        fallback = True
        side_moves = [v / 2.0 for v in side_moves]
        s_out = _side_stage(side_moves)
        gap_after = _mono_gap_db(mid, s_out, sr)
    # Voice guard: give the mid back the voice-range centre share the width stage took.
    p_before, p_after = voice_share_db(mid, s_tone, sr), voice_share_db(mid, s_out, sr)
    drop = (p_before - p_after) if p_before is not None and p_after is not None else 0.0
    lift = _clamp(drop, 0.0, VOICE_LIFT_MAX_DB) if math.isfinite(drop) else 0.0
    if lift < 1e-3:
        lift = 0.0
    if lift > 0.0:
        lift_moves = [lift if i in VOICE_BANDS else 0.0 for i in range(12)]
        mid = _conv(m_raw, _design_fir(sr, tone_db + curve_db(grid, lift_moves), grid))
    del s_tone, s_raw, m_raw

    y = np.empty((x.shape[0], 2), dtype=np.float64)
    np.add(mid, s_out, out=y[:, 0])
    np.subtract(mid, s_out, out=y[:, 1])
    return y, {'side_db': side_moves, 'mono_fallback': fallback,
               'mono_gap_before_db': float(gap_before), 'mono_gap_after_db': float(gap_after),
               'voice_lift_db': float(lift)}


# ---- Glue: gentle stereo-linked compressor, threshold from short-term spread ----

_GLUE_RATIO = 1.6
_GLUE_KNEE_DB = 6.0
_GLUE_MAX_GR_DB = 3.0
_GLUE_ATTACK_S = 0.030
_GLUE_RELEASE_S = 0.200
_GLUE_BLOCK_S = 0.001
_GLUE_DET_FLOOR_DB = -120.0
_GLUE_MAX_EVALS = 14
_GLUE_SCAN_POINTS = 8
_GLUE_TOL_DB = 0.05


def _glue_off(x: np.ndarray, spread) -> tuple:
    return x, {'gr_avg_db': 0.0, 'gr_max_db': 0.0, 'spread_before_db': spread,
               'spread_after_db': spread, 'threshold_dbfs': None}


def _glue_blocks(x2: np.ndarray, sr: int) -> tuple:
    """Per 1 ms block: detector level (dB, max(L^2, R^2) mean), summed energy (all channels),
    sample count, and the block edges in samples."""
    n, n_ch = x2.shape
    block = max(1, int(round(sr * _GLUE_BLOCK_S)))
    nb = -(-n // block)
    pad = nb * block - n
    det = np.zeros(nb * block, dtype=np.float64)
    energy = np.zeros(nb, dtype=np.float64)
    for ch in range(n_ch):
        sq = np.square(x2[:, ch])
        if pad:
            sq = np.concatenate([sq, np.zeros(pad)])
        np.maximum(det, sq, out=det)
        energy += sq.reshape(nb, block).sum(axis=1)
        del sq
    counts = np.full(nb, block, dtype=np.float64)
    counts[-1] = n - (nb - 1) * block
    power = det.reshape(nb, block).sum(axis=1) / counts
    del det
    level_db = 10.0 * np.log10(np.maximum(power, 10.0 ** (_GLUE_DET_FLOOR_DB / 10.0)))
    edges = np.concatenate([[0.0], np.minimum(np.arange(1, nb + 1) * block, n).astype(np.float64)])
    return level_db, energy, counts, edges, block


def _glue_gr_static(level_db: np.ndarray, thr: float) -> np.ndarray:
    """Soft-knee gain computer: gain reduction in dB (>= 0), capped at 3 dB."""
    slope = 1.0 - 1.0 / _GLUE_RATIO
    over = level_db - thr
    w = _GLUE_KNEE_DB
    gr = np.where(over <= -w / 2.0, 0.0,
                  np.where(over >= w / 2.0, slope * over, slope * (over + w / 2.0) ** 2 / (2.0 * w)))
    return np.minimum(gr, _GLUE_MAX_GR_DB)


def _glue_smooth(gr: np.ndarray, block_s: float) -> np.ndarray:
    """One-pole smoothing in dB at block rate: 30 ms attack (GR rising), 200 ms release."""
    a_att = math.exp(-block_s / _GLUE_ATTACK_S)
    a_rel = math.exp(-block_s / _GLUE_RELEASE_S)
    b_att, b_rel = 1.0 - a_att, 1.0 - a_rel
    out = np.empty(gr.size, dtype=np.float64)
    s = 0.0
    for i, c in enumerate(gr.tolist()):
        if c > s:
            s = a_att * s + b_att * c
        else:
            s = a_rel * s + b_rel * c
        out[i] = s
    return out


def _window_spread(energy: np.ndarray, edges: np.ndarray, n: int, n_ch: int, sr: int):
    """short_term_spread_db evaluated at block rate from per-block energy (cumulative sums;
    energy inside a block is spread evenly over its samples)."""
    win, hop = 3 * sr, sr
    if n < win:
        return None
    cum = np.concatenate([[0.0], np.cumsum(energy)])
    starts = np.arange(0, n - win + 1, hop, dtype=np.float64)
    e = np.interp(starts + win, edges, cum) - np.interp(starts, edges, cum)
    ms = np.maximum(e, 0.0) / (win * n_ch)
    db = 10.0 * np.log10(np.maximum(ms, 1e-24))
    db = db[db >= _SPREAD_FLOOR_DBFS]
    if db.size < 2:
        return None
    return float(np.percentile(db, 95) - np.percentile(db, 10))


def glue(x: np.ndarray, sr: int, shrink_db: float, *, stop=None) -> tuple:
    """Gentle stereo-linked glue compressor (1.6:1, 6 dB soft knee, 30/200 ms, max 3 dB GR,
    no make-up gain). The threshold is searched so the short-term spread shrinks by shrink_db.

    Returns (y, report); report keys: gr_avg_db, gr_max_db, spread_before_db, spread_after_db,
    threshold_dbfs (plus spread_predicted_db, the block-rate estimate, when glue runs).
    """
    def _check_stop() -> None:
        if stop is not None and stop.is_set():
            from .auto_master import MasteringCancelled
            raise MasteringCancelled('cancelled')

    if not shrink_db or shrink_db <= 0:
        return _glue_off(x, None)
    x2 = _as_2d(x)
    n, n_ch = x2.shape
    spread_before = short_term_spread_db(x2, sr)
    if spread_before is None:
        return _glue_off(x, None)
    _check_stop()

    level_db, energy, counts, edges, block = _glue_blocks(x2, sr)
    block_s = block / float(sr)

    # 3 s window levels (non-silent only) give the search range [p10 - 6, p95]. The top is
    # raised to where the detector stops compressing (p99 of the 1 ms levels + half the knee):
    # the peak-of-channels 1 ms detector reads a few dB above the plain window RMS, so at p95
    # the glue already acts and the search could not find small shrinks.
    win, hop = 3 * sr, sr
    cum = np.concatenate([[0.0], np.cumsum(energy)])
    starts = np.arange(0, n - win + 1, hop, dtype=np.float64)
    wl = 10.0 * np.log10(np.maximum(
        (np.interp(starts + win, edges, cum) - np.interp(starts, edges, cum)) / (win * n_ch), 1e-24))
    wl = wl[wl >= _SPREAD_FLOOR_DBFS]
    t_lo = float(np.percentile(wl, 10)) - 6.0
    active = level_db >= _SPREAD_FLOOR_DBFS
    t_hi = float(np.percentile(wl, 95))
    if active.any():
        t_hi = max(t_hi, float(np.percentile(level_db[active], 99)) + _GLUE_KNEE_DB / 2.0)
    base = _window_spread(energy, edges, n, n_ch, sr)

    cache: dict = {}

    def _evaluate(thr: float) -> tuple:
        _check_stop()
        gr = _glue_smooth(_glue_gr_static(level_db, thr), block_s)
        g2 = 10.0 ** (-gr / 10.0)
        after = _window_spread(energy * g2, edges, n, n_ch, sr)
        change = (base - after) if (base is not None and after is not None) else 0.0
        cache[thr] = (change, gr, after)
        return change, gr, after

    # Coarse scan from the highest threshold down. The 3 dB cap makes the spread change rise
    # and then fall again as the threshold drops, so plain bisection over the whole range can
    # go the wrong way; the scan brackets the first crossing on the rising (monotone) side.
    target = float(shrink_db)
    scan = np.linspace(t_hi, t_lo, _GLUE_SCAN_POINTS)
    best_thr, best_err = None, math.inf
    bracket = None
    prev = None
    for thr in scan.tolist():
        change = _evaluate(thr)[0]
        err = abs(change - target)
        if err < best_err:
            best_thr, best_err = thr, err
        if err <= _GLUE_TOL_DB:
            bracket = None
            break
        if change > target and prev is not None:
            bracket = (prev, thr)      # change(prev) < target < change(thr)
            break
        if change > target and prev is None:
            break                      # even the highest threshold over-shrinks: keep it
        prev = thr

    if bracket is not None and best_err > _GLUE_TOL_DB:
        hi_thr, lo_thr = bracket       # hi_thr shrinks too little, lo_thr too much
        for _ in range(_GLUE_MAX_EVALS - len(cache)):
            mid = 0.5 * (hi_thr + lo_thr)
            change = _evaluate(mid)[0]
            err = abs(change - target)
            if err < best_err:
                best_thr, best_err = mid, err
            if err <= _GLUE_TOL_DB:
                break
            if change > target:
                lo_thr = mid
            else:
                hi_thr = mid
    # No bracket and no hit: best_thr is the scan point closest to the target (the cap wins).

    _, gr, predicted = cache[best_thr]
    _check_stop()

    centres = edges[:-1] + (counts - 1.0) / 2.0
    gain_blocks = 10.0 ** (-gr / 20.0)
    y = np.empty_like(x2)
    chunk = 1 << 20
    for a in range(0, n, chunk):
        b = min(n, a + chunk)
        g = np.interp(np.arange(a, b, dtype=np.float64), centres, gain_blocks)
        np.multiply(x2[a:b], g[:, None], out=y[a:b])
    if np.asarray(x).ndim == 1:
        y = y[:, 0]

    gr_avg = float(gr[active].mean()) if active.any() else 0.0
    return y, {'gr_avg_db': gr_avg, 'gr_max_db': float(gr.max()),
               'spread_before_db': float(spread_before),
               'spread_after_db': short_term_spread_db(y, sr),
               'threshold_dbfs': float(best_thr),
               'spread_predicted_db': predicted}


# ---- Whole-song Enhance: tone/width -> glue, report, signature, summary text ----

def _r2(v) -> float:
    return round(float(v), 2) + 0.0          # + 0.0 turns -0.0 into 0.0


def _level(strength: float) -> str:
    for name, value in STRENGTHS.items():
        if value and abs(float(strength) - value) < 1e-9:
            return name
    return 'off' if not strength else 'custom'


def _signed(v: float) -> str:
    """Same format as release_report._signed: one decimal, typographic minus."""
    return f'{v:+.1f}'.replace('-', '\u2212')


def summary_text(report: dict) -> tuple:
    """One line per song, (fr, en)."""
    level = report.get('level', 'custom')
    if level in LEVEL_NAMES:
        name_fr, name_en = LEVEL_NAMES[level]
    else:
        name_fr = name_en = f'{float(report.get("strength", 0.0)):.2f}'
    tone = [float(v) for v in report['tone_db']]
    width = [float(v) for v in report['width_db']]
    bass = float(np.mean(tone[0:2]))
    low_mids = float(np.mean(tone[3:6]))
    presence = float(np.mean(tone[7:9]))
    wide = float(np.mean(width[2:]))
    glue_db = float(report.get('glue_gr_avg_db', 0.0))
    en = (f'Enhance ({name_en}): bass {_signed(bass)} dB, low-mids {_signed(low_mids)} dB, '
          f'presence {_signed(presence)} dB, width {_signed(wide)} dB, glue {glue_db:.1f} dB')
    fr = (f'Enhance ({name_fr}) : basses {_signed(bass)} dB, bas-m\u00e9diums {_signed(low_mids)} dB, '
          f'pr\u00e9sence {_signed(presence)} dB, largeur {_signed(wide)} dB, '
          f'compression douce {glue_db:.1f} dB')
    voice = float(report.get('voice_lift_db', 0.0) or 0.0)
    if voice > 0.05:
        en += f' \u00b7 voice kept in front {_signed(voice)} dB'
        fr += f' \u00b7 voix gard\u00e9e devant {_signed(voice)} dB'
    if report.get('mono_fallback'):
        en += ' \u00b7 width halved (mono safety)'
        fr += ' \u00b7 largeur r\u00e9duite de moiti\u00e9 (mono)'
    return fr, en


def width_strength(strength: float) -> float:
    """How far width follows the target: strength x WIDTH_GAIN, at most the full gap."""
    return min(1.0, float(strength) * WIDTH_GAIN)


def bass_strength(strength: float) -> float:
    """How far the bass bands (20-120 Hz) follow the target: strength x BASS_GAIN, at most the full gap."""
    return min(1.0, float(strength) * BASS_GAIN)


def signature(strength: float, target: dict | None) -> str:
    """Reuse signature: 'off', or '<strength>:<target sha256>'."""
    if not strength:
        return 'off'
    return (f'{float(strength):.2f}:w{WIDTH_GAIN:g}b{BASS_GAIN:g}v{_VOICE_GUARD_VERSION}:'
            f'{(target or {}).get("sha256")}')


def enhance_audio(x: np.ndarray, sr: int, strength: float, target: dict, *, stop=None) -> tuple:
    """measure -> tone/width (linear-phase FIR, mono check) -> glue. Returns (y, report)."""
    x = _as_2d(x)
    if not np.isfinite(x).all():
        raise ValueError('Enhance : audio non fini (NaN/inf)')
    strength = float(strength)
    shape = measure_shape(x, sr)
    s_in = short_term_spread_db(x, sr)
    tone = tone_moves(shape['mid_db'], target['mid_db'], strength)
    bass = tone_moves(shape['mid_db'], target['mid_db'], bass_strength(strength))
    tone[:_BASS_BANDS] = bass[:_BASS_BANDS]
    side = width_moves(shape['side_vs_mid_db'], target['side_vs_mid_db'], width_strength(strength))
    plain = width_moves(shape['side_vs_mid_db'], target['side_vs_mid_db'], strength)
    for i in VOICE_BANDS:
        side[i] = plain[i]
    y, tw = apply_tone_width(x, sr, tone, side, stop=stop)
    shrink = strength * float(target.get('glue_spread_db', 0.0))
    if math.isfinite(shrink):
        goal = shrink
        if shrink > 0 and s_in is not None:
            # the goal is NET against the input: the EQ may have raised the spread already
            s_eq = short_term_spread_db(y, sr)
            if s_eq is not None and math.isfinite(s_in) and math.isfinite(s_eq):
                goal = max(0.0, s_eq - (s_in - shrink))
        y, gl = glue(y, sr, goal, stop=stop)
    else:
        gl = {'gr_avg_db': 0.0, 'gr_max_db': 0.0}
    report = {
        'strength': _r2(strength),
        'level': _level(strength),
        'tone_db': [_r2(v) for v in tone],
        'width_db': [_r2(v) for v in tw['side_db']],
        'glue_gr_avg_db': _r2(gl['gr_avg_db']),
        'glue_gr_max_db': _r2(gl['gr_max_db']),
        'mono_fallback': bool(tw['mono_fallback']),
        'voice_lift_db': _r2(tw.get('voice_lift_db', 0.0)),
        'target_sha256': target.get('sha256'),
    }
    fr, en = summary_text(report)
    report['summary'] = {'fr': fr, 'en': en}
    return y, report


def enhance_file(source: Path, dest: Path, strength: float, target: dict, *, stop=None) -> dict:
    """Read source, enhance, write dest as 32-bit float WAV at the source rate (overs kept)."""
    import soundfile as sf
    x, sr = sf.read(str(source), dtype='float64', always_2d=True)
    y, report = enhance_audio(x, sr, strength, target, stop=stop)
    del x
    if stop is not None and stop.is_set():
        from .auto_master import MasteringCancelled
        raise MasteringCancelled('cancelled')
    sf.write(str(dest), y, sr, subtype='FLOAT', format='WAV')
    return report
