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
