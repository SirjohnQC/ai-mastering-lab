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
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        r = measure(np.zeros((RATE, 2), np.float32), RATE)
    assert r['lufs_i'] == -70.0


def sine(freq, seconds, amp, phase=0.0):
    t = np.arange(int(seconds * RATE)) / RATE
    x = (amp * np.sin(2 * np.pi * freq * t + phase)).astype(np.float32)
    return np.stack([x, x], axis=1)


def test_lra_zero_for_steady_and_positive_for_alternating():
    steady = pink(15)
    assert measure(steady, RATE)['lra_lu'] < 1.0
    quiet = steady[:RATE * 5]
    alt = np.concatenate([quiet, quiet * 0.1, quiet, quiet * 0.1, quiet, quiet * 0.1])
    assert measure(alt, RATE)['lra_lu'] > 10.0


def test_true_peak_and_crest_of_known_sine():
    r = measure(sine(1000, 2, 0.5), RATE)
    assert r['true_peak_dbfs'] == pytest.approx(-6.02, abs=0.2)
    assert r['crest_db'] == pytest.approx(3.01, abs=0.2)


def test_true_peak_sees_intersample_peak():
    # fs/4 sine at 45 degrees: samples peak at 0.707 of amplitude, true peak is the full amplitude
    x = sine(RATE / 4, 1, 1.0, np.pi / 4)
    r = measure(x, RATE)
    assert float(np.abs(x).max()) == pytest.approx(0.7071, abs=0.01)
    assert r['true_peak_dbfs'] > -1.0


def test_lufs_of_known_sine():
    # two channels of mean-square 0.125 sum to 0.25 -> 10*log10(0.25) = -6.02 LUFS (K-weight gain at 1 kHz cancels the -0.691 offset)
    r = measure(sine(1000, 3, 0.5), RATE)
    assert r['lufs_i'] == pytest.approx(-6.02, abs=0.3)


def test_width_db_mono_vs_decorrelated():
    m = pink(3, channels=1)
    mono = measure(np.repeat(m, 2, axis=1), RATE)['width_db']
    assert all(v < -60 for v in mono.values())
    wide = measure(pink(3, seed=5), RATE)['width_db']
    assert all(abs(v) < 3 for v in wide.values())


def test_measure_systems_keys():
    r = measure_systems(pink(2), RATE, DEFAULT_SETTINGS)
    assert set(r) == {'plain', 'car', 'earbuds', 'phone', 'mono'}
