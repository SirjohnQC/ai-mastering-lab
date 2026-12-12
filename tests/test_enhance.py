import json

import numpy as np
import pytest
import soundfile as sf

from mastering_lab import enhance

SPEC_MID = [-37.9, -27.4, -30.9, -38.6, -41.6, -45.3, -47.4, -50.8, -54.9, -55.8, -61.5, -71.1]


def test_spread_of_steady_noise_is_small_and_stepped_noise_is_6db():
    sr = 8000
    rng = np.random.default_rng(1)
    steady = rng.normal(0, .1, (sr * 20, 2))
    assert enhance.short_term_spread_db(steady, sr) < 0.3
    stepped = steady.copy()
    stepped[sr * 10:] *= 2      # +6 dB second half
    assert 5.5 < enhance.short_term_spread_db(stepped, sr) < 6.5


def test_spread_none_when_short_or_silent():
    assert enhance.short_term_spread_db(np.zeros((48000 * 10, 2)), 48000) is None
    assert enhance.short_term_spread_db(np.ones((48000 * 2, 2)) * .1, 48000) is None


def test_shape_pink_vs_white_tilt_and_side_vs_mid():
    # white noise: per-band dB rises with bandwidth; side = 0.5*mid amplitude -> -6 dB everywhere
    sr = 48000
    rng = np.random.default_rng(2)
    m = rng.normal(0, .1, sr * 10)
    s = .5 * rng.normal(0, .1, sr * 10)
    shape = enhance.measure_shape(np.column_stack([m + s, m - s]), sr)
    assert len(shape['mid_db']) == 12
    assert all(abs(v + 6.0) < 0.5 for v in shape['side_vs_mid_db'])
    assert abs(shape['mid_db'][11] - shape['mid_db'][0]) < 1.0   # white noise is flat per Hz


def test_shape_band_above_nyquist_is_none():
    shape = enhance.measure_shape(np.random.default_rng(3).normal(0, .1, (32000 * 5, 2)), 32000)
    assert shape['mid_db'][11] is None and shape['mid_db'][10] is not None


def test_load_target_prefers_settings_and_rejects_bad(tmp_path):
    packaged = enhance.load_target(None)
    assert len(packaged['mid_db']) == 12 and len(packaged['sha256']) == 64
    (tmp_path / 'settings').mkdir()
    bad = dict(packaged)
    bad.pop('sha256')
    bad['mid_db'] = bad['mid_db'][:11]
    (tmp_path / 'settings' / 'enhance_target.json').write_text(json.dumps(bad))
    with pytest.raises(ValueError):
        enhance.load_target(tmp_path)


def test_load_target_uses_settings_file_when_valid(tmp_path):
    good = dict(enhance.load_target(None))
    good.pop('sha256')
    good['glue_spread_db'] = 0.5
    (tmp_path / 'settings').mkdir()
    (tmp_path / 'settings' / 'enhance_target.json').write_text(json.dumps(good))
    got = enhance.load_target(tmp_path)
    assert got['glue_spread_db'] == 0.5 and got['sha256'] != enhance.load_target(None)['sha256']


def _write_pair(tmp_path, tag, seed, bump_db):
    from scipy.signal import butter, sosfilt
    sr = 48000
    rng = np.random.default_rng(seed)
    n = sr * 12
    env = np.where(np.arange(n) < n // 2, 1.0, 0.5 + 0.1 * seed)[:, None]
    before = rng.normal(0, .1, (n, 2)) * env
    sos = butter(2, [60, 120], btype='band', fs=sr, output='sos')
    gain = 10 ** (bump_db / 20) - 1
    after = before + gain * sosfilt(sos, before, axis=0)
    after = after * np.where(np.arange(n) < n // 2, 1.0, 1.2)[:, None]
    b, a = tmp_path / f'{tag}_b.wav', tmp_path / f'{tag}_a.wav'
    sf.write(str(b), before, sr, subtype='FLOAT')
    sf.write(str(a), after, sr, subtype='FLOAT')
    return b, a, before, after, sr


def test_learn_target_averages_pairs(tmp_path):
    b1, a1, xb1, xa1, sr = _write_pair(tmp_path, 'one', 1, 2.0)
    b2, a2, xb2, xa2, _ = _write_pair(tmp_path, 'two', 2, 2.0)
    t = enhance.learn_target([(b1, a1), (b2, a2)])
    s1 = enhance.measure_shape(sf.read(str(a1), dtype='float64')[0], sr)
    s2 = enhance.measure_shape(sf.read(str(a2), dtype='float64')[0], sr)
    lo, hi = sorted([s1['mid_db'][1], s2['mid_db'][1]])
    assert lo - 1e-9 <= t['mid_db'][1] <= hi + 1e-9
    spreads = [enhance.short_term_spread_db(xb, sr) - enhance.short_term_spread_db(xa, sr)
               for xb, xa in ((xb1, xa1), (xb2, xa2))]
    assert t['glue_spread_db'] == pytest.approx(np.mean(spreads), abs=1e-3)
    assert t['learned_from'][0] == {'before': b1.name, 'after': a1.name}
    assert t['schema'] == enhance.TARGET_SCHEMA


def test_packaged_target_matches_spec_table():
    t = enhance.load_target(None)
    assert all(abs(a - b) <= 1.0 for a, b in zip(t['mid_db'], SPEC_MID))
    assert 0.8 <= t['glue_spread_db'] <= 1.8
