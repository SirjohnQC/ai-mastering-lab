"""Playback-system simulations (car, earbuds, phone, mono) and their settings file."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

import numpy as np
from scipy.signal import butter, sosfilt

SYSTEMS = ('car', 'earbuds', 'phone', 'mono')

DEFAULT_SETTINGS: dict = {
    'schema': 1,
    'car': {'bass_shelf_hz': 70, 'bass_shelf_db': 6.0, 'top_lowpass_hz': 8000,
            'top_slope_db_oct': 6, 'stereo_blend': 0.7,  # 0 = stereo, 1 = mono
            'noise_db_below_music': 18.0, 'noise_tilt_db_oct': -6.0},
    'earbuds': {'bass_highpass_hz': 60, 'presence_hz': 3000, 'presence_db': 3.0},
    'phone': {'highpass_hz': 400, 'lowpass_hz': 10000},
    'margins': {'vocal_db': 3.0, 'harsh_db': 1.5, 'bass_db': 2.0,
                'mono_min_correlation': 0.0, 'mono_max_loss_db': 3.0, 'mono_max_vocal_drop_db': 3.0,
                'rating_pass': 4},
    'release': {'tp_ok_dbtp': -0.95, 'tp_block_dbtp': -0.5, 'lead_silence_s': 2.0,
                'tail_silence_s': 10.0, 'min_length_s': 30.0, 'accept_lufs_min': -16.0,
                'accept_lufs_max': -12.0, 'spotify_lufs': -14.0},
    'spectrum': {'dc_max': 0.001, 'rumble_below_hz': 20.0, 'rumble_rel_db': -30.0,
                 'hum_prominence_db': 10.0, 'hum_min_harmonics': 2, 'hum_presence': 0.5,
                 'hum_quiet_fraction': 0.10, 'res_min_hz': 150.0, 'res_max_hz': 16000.0,
                 'res_prominence_db': 12.0, 'res_max_width_oct': 0.1667, 'res_min_seconds': 2.0,
                 'res_presence': 0.6, 'res_max_findings': 5, 'res_many_count': 3,
                 'cutoff_min_hz': 15000.0, 'cutoff_max_hz': 20000.0, 'cutoff_drop_db': 30.0,
                 'cutoff_width_hz': 500.0, 'ultrasonic_hz': 20000.0, 'ultrasonic_rel_db': -40.0,
                 'active_floor_dbfs': -60.0,
                 'click_hp_hz': 2000.0, 'click_ratio_db': 45.0, 'click_max_ms': 3.0,
                 'click_merge_ms': 10.0, 'click_median_ms': 50.0, 'click_max_findings': 3,
                 'dropout_frame_ms': 10.0, 'dropout_drop_db': 35.0, 'dropout_min_ms': 20.0,
                 'dropout_max_ms': 500.0, 'dropout_context_s': 1.0, 'dropout_others_db': 6.0,
                 'dropout_context_min_dbfs': -50.0, 'dropout_edge_ms': 5.0},
}


def settings_path(root) -> Path:
    return Path(root) / 'settings' / 'learning_settings.json'


def _merge(defaults: dict, over: dict) -> dict:
    out = copy.deepcopy(defaults)
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding='utf-8')


def _number(value, default):
    """value as the default's numeric type, or None when it is not a finite number."""
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    if isinstance(default, int) and number.is_integer():
        return int(number)
    return number


def coerce_settings(settings: dict) -> tuple[dict, list[str]]:
    """Numeric fields as numbers; an unusable value falls back to its default and is named."""
    out, problems = copy.deepcopy(settings), []
    for section, defaults in DEFAULT_SETTINGS.items():
        if not isinstance(defaults, dict):
            continue
        if not isinstance(out.get(section), dict):
            out[section] = copy.deepcopy(defaults)
            problems.append(section)
            continue
        for key, default in defaults.items():
            number = _number(out[section].get(key), default)
            if number is None:
                out[section][key] = default
                problems.append(f'{section}.{key}')
            else:
                out[section][key] = number
    return out, problems


def load_settings_checked(root) -> tuple[dict, list[str]]:
    """(settings, names of hand-edited values that were unusable and replaced by defaults)."""
    path = settings_path(root)
    if not path.exists():
        _write(path, DEFAULT_SETTINGS)
        return copy.deepcopy(DEFAULT_SETTINGS), []
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise ValueError(f'invalid learning settings file {path}: {exc}') from exc
    if not isinstance(data, dict):
        raise ValueError(f'invalid learning settings file {path}: expected an object')
    return coerce_settings(_merge(DEFAULT_SETTINGS, data))


def load_settings(root) -> dict:
    return load_settings_checked(root)[0]


def _biquad_sos(b, a) -> np.ndarray:
    return np.array([[b[0] / a[0], b[1] / a[0], b[2] / a[0], 1.0, a[1] / a[0], a[2] / a[0]]])


def _low_shelf(rate: int, freq: float, gain_db: float) -> np.ndarray:
    """RBJ low-shelf biquad (slope S = 1)."""
    a_lin = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * freq / rate
    cw, sw = np.cos(w0), np.sin(w0)
    alpha = sw / 2 * np.sqrt(2.0)
    t = 2 * np.sqrt(a_lin) * alpha
    b = [a_lin * ((a_lin + 1) - (a_lin - 1) * cw + t),
         2 * a_lin * ((a_lin - 1) - (a_lin + 1) * cw),
         a_lin * ((a_lin + 1) - (a_lin - 1) * cw - t)]
    a = [(a_lin + 1) + (a_lin - 1) * cw + t,
         -2 * ((a_lin - 1) + (a_lin + 1) * cw),
         (a_lin + 1) + (a_lin - 1) * cw - t]
    return _biquad_sos(b, a)


def _peaking(rate: int, freq: float, gain_db: float, q: float = 0.8) -> np.ndarray:
    a_lin = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * freq / rate
    cw = np.cos(w0)
    alpha = np.sin(w0) / (2 * q)
    b = [1 + alpha * a_lin, -2 * cw, 1 - alpha * a_lin]
    a = [1 + alpha / a_lin, -2 * cw, 1 - alpha / a_lin]
    return _biquad_sos(b, a)


def _butter(order: int, freq: float, kind: str, rate: int) -> np.ndarray:
    freq = min(float(freq), rate * 0.49)
    return butter(order, freq, btype=kind, fs=rate, output='sos')


def _run(sos: np.ndarray, x: np.ndarray) -> np.ndarray:
    return sosfilt(sos, x, axis=0)


def car_noise(frames: int, rate: int, music_rms: float, settings: dict) -> np.ndarray:
    """Deterministic tilted (pink-ish) cabin noise, shape (frames, 2), at the set level below music_rms."""
    if frames <= 0 or music_rms <= 0:
        return np.zeros((max(frames, 0), 2), dtype=np.float32)
    car = settings['car']
    rng = np.random.default_rng(0)
    white = rng.standard_normal((frames, 2))
    spec = np.fft.rfft(white, axis=0)
    freqs = np.fft.rfftfreq(frames, 1.0 / rate)
    exponent = float(car['noise_tilt_db_oct']) / 6.02
    weight = (np.maximum(freqs, 20.0) / 1000.0) ** exponent
    weight[0] = 0.0  # no DC
    shaped = np.fft.irfft(spec * weight[:, None], n=frames, axis=0)
    rms = float(np.sqrt(np.mean(shaped ** 2)))
    if rms <= 0:
        return np.zeros((frames, 2), dtype=np.float32)
    target = float(music_rms) * 10 ** (-float(car['noise_db_below_music']) / 20)
    return (shaped * (target / rms)).astype(np.float32)


def simulate(audio: np.ndarray, rate: int, system: str, settings: dict, *, noise: bool = True) -> np.ndarray:
    """Return a copy of audio (frames, 2) as heard on the given playback system."""
    if system not in SYSTEMS:
        raise ValueError(f'unknown system: {system}')
    x = np.array(audio, dtype=np.float64, copy=True)
    if system == 'mono':
        x = np.repeat(x.mean(axis=1, keepdims=True), 2, axis=1)
    elif system == 'phone':
        p = settings['phone']
        x = _run(_butter(2, p['highpass_hz'], 'highpass', rate), x)
        x = _run(_butter(2, p['lowpass_hz'], 'lowpass', rate), x)
        x = np.repeat(x.mean(axis=1, keepdims=True), 2, axis=1)
    elif system == 'earbuds':
        e = settings['earbuds']
        x = _run(_butter(2, e['bass_highpass_hz'], 'highpass', rate), x)
        x = _run(_peaking(rate, e['presence_hz'], e['presence_db']), x)
    else:
        c = settings['car']
        blend = float(np.clip(c['stereo_blend'], 0.0, 1.0))
        mid = x.mean(axis=1, keepdims=True)
        x = x * (1 - blend) + mid * blend
        x = _run(_low_shelf(rate, c['bass_shelf_hz'], c['bass_shelf_db']), x)
        order = max(1, int(round(float(c['top_slope_db_oct']) / 6)))
        x = _run(_butter(order, c['top_lowpass_hz'], 'lowpass', rate), x)
        if noise:
            rms = float(np.sqrt(np.mean(np.asarray(audio, dtype=np.float64) ** 2))) if len(x) else 0.0
            x = x + car_noise(len(x), rate, rms, settings)
    return x.astype(np.float32)
