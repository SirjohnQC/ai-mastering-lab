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
                   'mono_gap_before_db': 0.0, 'mono_gap_after_db': 0.0}

    mid = _conv((x[:, 0] + x[:, 1]) / 2.0, h_tone)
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
    del s_tone, s_raw

    y = np.empty((x.shape[0], 2), dtype=np.float64)
    np.add(mid, s_out, out=y[:, 0])
    np.subtract(mid, s_out, out=y[:, 1])
    return y, {'side_db': side_moves, 'mono_fallback': fallback,
               'mono_gap_before_db': float(gap_before), 'mono_gap_after_db': float(gap_after)}
