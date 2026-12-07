import json

import numpy as np
import pytest

from mastering_lab import learning_simulate as ls

RATE = 44100


def _noise(seconds=4.0, seed=1):
    rng = np.random.default_rng(seed)
    return (rng.standard_normal((int(RATE * seconds), 2)) * 0.1).astype(np.float32)


def level(x, lo, hi):
    mono = np.asarray(x, dtype=np.float64).mean(axis=1)
    spec = np.abs(np.fft.rfft(mono)) ** 2
    freqs = np.fft.rfftfreq(len(mono), 1.0 / RATE)
    band = (freqs >= lo) & (freqs <= hi)
    return 10 * np.log10(spec[band].sum() + 1e-20)


def test_car_boosts_bass_and_softens_top():
    inp = _noise()
    out = ls.simulate(inp, RATE, 'car', ls.DEFAULT_SETTINGS, noise=False)
    assert level(out, 40, 100) - level(inp, 40, 100) > 3
    assert level(out, 10000, 16000) - level(inp, 10000, 16000) < -3


def test_simulate_does_not_mutate_and_keeps_shape():
    inp = _noise(1.0)
    before = inp.copy()
    for system in ls.SYSTEMS:
        out = ls.simulate(inp, RATE, system, ls.DEFAULT_SETTINGS)
        assert out.shape == inp.shape
    assert np.array_equal(inp, before)


@pytest.mark.parametrize('system', ['phone', 'mono'])
def test_phone_and_mono_are_mono(system):
    inp = _noise()
    out = ls.simulate(inp, RATE, system, ls.DEFAULT_SETTINGS)
    assert np.allclose(out[:, 0], out[:, 1])


def test_phone_removes_low_end():
    inp = _noise()
    out = ls.simulate(inp, RATE, 'phone', ls.DEFAULT_SETTINGS)
    assert level(out, 40, 150) - level(inp, 40, 150) < -12


def test_car_noise_is_deterministic_and_at_set_level():
    rms = 0.1
    a = ls.car_noise(RATE * 3, RATE, rms, ls.DEFAULT_SETTINGS)
    b = ls.car_noise(RATE * 3, RATE, rms, ls.DEFAULT_SETTINGS)
    assert np.array_equal(a, b)
    assert a.shape == (RATE * 3, 2)
    ratio_db = 20 * np.log10(np.sqrt(np.mean(a.astype(np.float64) ** 2)) / rms)
    assert ratio_db == pytest.approx(-18.0, abs=1.0)
    assert not np.any(ls.car_noise(1000, RATE, 0.0, ls.DEFAULT_SETTINGS))


def test_settings_file_created_and_merged(tmp_path):
    s = ls.load_settings(tmp_path)
    assert s == ls.DEFAULT_SETTINGS
    assert ls.settings_path(tmp_path).exists()
    ls.settings_path(tmp_path).write_text(json.dumps({'car': {'bass_shelf_db': 9.0}}), encoding='utf-8')
    s = ls.load_settings(tmp_path)
    assert s['car']['bass_shelf_db'] == 9.0
    assert s['car']['top_lowpass_hz'] == 8000
    assert s['phone'] == ls.DEFAULT_SETTINGS['phone']
    assert s['margins']['rating_pass'] == 4


def test_invalid_settings_file_raises(tmp_path):
    p = ls.settings_path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_text('{nope', encoding='utf-8')
    with pytest.raises(ValueError):
        ls.load_settings(tmp_path)


def test_hand_edited_wrong_types_are_coerced_or_defaulted(tmp_path):
    path = ls.settings_path(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'margins': {'rating_pass': '4', 'vocal_db': '2.5', 'harsh_db': 'loud',
                                            'bass_db': True},
                                'car': {'stereo_blend': None}, 'phone': 7}), encoding='utf-8')
    s, problems = ls.load_settings_checked(tmp_path)
    assert s['margins']['rating_pass'] == 4 and isinstance(s['margins']['rating_pass'], int)
    assert s['margins']['vocal_db'] == 2.5
    assert s['margins']['harsh_db'] == ls.DEFAULT_SETTINGS['margins']['harsh_db']
    assert s['margins']['bass_db'] == ls.DEFAULT_SETTINGS['margins']['bass_db']
    assert s['car']['stereo_blend'] == ls.DEFAULT_SETTINGS['car']['stereo_blend']
    assert s['phone'] == ls.DEFAULT_SETTINGS['phone']
    assert set(problems) == {'margins.harsh_db', 'margins.bass_db', 'car.stereo_blend', 'phone'}
    assert ls.load_settings(tmp_path) == s
