import numpy as np
import pytest

from mastering_lab.learning_measure import THIRD_OCTAVE_HZ, measure, measure_systems, vocal_clarity_db
from mastering_lab.learning_simulate import DEFAULT_SETTINGS

RATE = 44100


def pink(seconds, seed=0, channels=2):
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    white = rng.standard_normal((n, channels))
    spec = np.fft.rfft(white, axis=0)
    f = np.fft.rfftfreq(n, 1 / RATE)
    f[0] = 1
    spec /= np.sqrt(f)[:, None]
    x = np.fft.irfft(spec, n=n, axis=0)
    return (x / np.abs(x).max() * 0.3).astype(np.float32)


def bandpassed_bursts(seconds, seed=1):
    from scipy.signal import butter, sosfilt
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    x = sosfilt(butter(4, [1500, 3000], 'bandpass', fs=RATE, output='sos'), rng.standard_normal(n))
    env = (np.floor(np.arange(n) / (0.5 * RATE)) % 2 == 0).astype(float)
    x = x * env
    x = x / np.abs(x).max() * 0.3
    return np.stack([x, x], axis=1).astype(np.float32)


def test_harsh_share_rises_with_3k_tone():
    base = pink(4)
    t = np.arange(len(base)) / RATE
    tone = (0.1 * np.sin(2 * np.pi * 3000 * t)).astype(np.float32)[:, None]
    assert measure(base + tone, RATE)['harsh_db'] > measure(base, RATE)['harsh_db'] + 3


def test_bands_above_max_hz_are_none():
    r = measure(pink(3), RATE, max_hz=16000)
    assert r['bands_db'][-1] is None
    assert r['bands_db'][0] is not None
    assert len(r['bands_db']) == len(THIRD_OCTAVE_HZ)
    assert THIRD_OCTAVE_HZ[0] == 25 and THIRD_OCTAVE_HZ[-1] == 20000


def test_mono_signal_has_correlation_one_and_no_loss():
    m = pink(3, channels=1)
    r = measure(np.repeat(m, 2, axis=1), RATE)
    assert r['mono_correlation'] == pytest.approx(1.0, abs=1e-6)
    assert r['mono_loss_db'] == pytest.approx(0.0, abs=0.01)
    assert len(r['spectral_shares_8']) == 8
    assert sum(r['spectral_shares_8']) == pytest.approx(1.0, abs=1e-6)


def test_out_of_phase_signal_collapses():
    m = pink(3, channels=1)
    r = measure(np.concatenate([m, -m], axis=1), RATE)
    assert r['mono_correlation'] < -0.9
    assert r['mono_loss_db'] < -20


def test_vocal_clarity_drops_when_rest_louder():
    vocal = bandpassed_bursts(6)
    rest = pink(6)
    a = vocal_clarity_db(vocal, rest, RATE, DEFAULT_SETTINGS, system=None)
    b = vocal_clarity_db(vocal, rest * 2.0, RATE, DEFAULT_SETTINGS, system=None)
    assert a is not None and b is not None
    assert a - b == pytest.approx(6.0, abs=1.5)


def test_vocal_clarity_with_car_runs():
    assert vocal_clarity_db(bandpassed_bursts(3), pink(3), RATE, DEFAULT_SETTINGS) is not None


def test_vocal_clarity_none_for_silent_vocal():
    assert vocal_clarity_db(np.zeros((RATE * 3, 2), np.float32), pink(3), RATE, DEFAULT_SETTINGS) is None


def test_silence_does_not_raise_or_warn():
    r = measure(np.zeros((RATE, 2), np.float32), RATE)
    assert r['lufs_i'] == -70.0


def test_measure_systems_keys():
    r = measure_systems(pink(2), RATE, DEFAULT_SETTINGS)
    assert set(r) == {'plain', 'car', 'earbuds', 'phone', 'mono'}
