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


# ---- Task 2: tone and width moves, curves, FIR application, mono check ----

import threading

from mastering_lab.auto_master import MasteringCancelled


def _rms_db(v):
    return 20.0 * np.log10(np.sqrt(np.mean(np.square(v))))


def test_tone_moves_scale_linearly_and_clamp():
    song = [-40.0] * 12; target = [-38.0] * 12
    assert enhance.tone_moves(song, target, 0.0) == [0.0] * 12
    assert enhance.tone_moves(song, target, 0.3) == pytest.approx([0.6] * 12)
    assert enhance.tone_moves(song, target, 0.5) == pytest.approx([1.0] * 12)
    far = enhance.tone_moves([-50.0] * 12, [-38.0] * 12, 0.5)
    assert max(far) == 3.0
    assert min(enhance.tone_moves([-30.0] * 12, [-38.0] * 12, 0.5)) == -3.0   # past target: pulled back


def test_tone_never_overshoots_target():
    for song in (-45.0, -39.0, -37.0, -30.0):
        m = enhance.tone_moves([song] * 12, [-38.0] * 12, 0.5)[0]
        assert abs((song + m) - (-38.0)) <= abs(song - (-38.0))


def test_quiet_air_band_left_alone():
    song = [-40.0] * 11 + [-80.0]
    assert enhance.tone_moves(song, [-38.0] * 12, 0.5)[11] == 0.0


def test_tone_and_width_none_gives_zero():
    song = [-40.0] * 11 + [None]
    assert enhance.tone_moves(song, [-38.0] * 12, 0.5)[11] == 0.0
    assert enhance.width_moves([-10.0] * 11 + [None], [-2.0] * 12, 0.5)[11] == 0.0


def test_width_moves_clamp_and_no_low_bands():
    w = enhance.width_moves([-10.0] * 12, [-2.0] * 12, 0.5)
    assert w[0] == w[1] == 0.0 and all(v == 3.0 for v in w[2:])
    assert min(enhance.width_moves([0.0] * 12, [-10.0] * 12, 0.5)) == -1.0


def test_side_curve_is_zero_below_150():
    f = np.array([20., 100., 149., 150., 400.])
    c = enhance.curve_db(f, [2.0] * 12, zero_below_hz=150.0)
    assert list(c[:4]) == [0.0, 0.0, 0.0, 0.0] and c[4] == pytest.approx(2.0, abs=0.01)


def test_curve_is_smooth_no_steps():
    f = np.geomspace(20, 20000, 4000)
    c = enhance.curve_db(f, [0, 3, -3, 3, -3, 3, -3, 3, -3, 3, -3, 0])
    assert np.max(np.abs(np.diff(c))) < 0.1


def test_apply_tone_hits_band_gain_and_keeps_length():
    # +2 dB in 1-2 kHz only: a 1.4 kHz sine gains 2 +/- 0.3 dB; a 100 Hz sine gains < 0.3 dB
    sr = 48000
    t = np.arange(sr * 3) / sr
    tone = [0.0] * 12
    tone[5] = 2.0
    mid = slice(sr // 2, -sr // 2)
    for hz, want, tol in ((1400.0, 2.0, 0.3), (100.0, 0.0, 0.3)):
        s = 0.1 * np.sin(2 * np.pi * hz * t)
        x = np.column_stack([s, s])
        y, rep = enhance.apply_tone_width(x, sr, tone, [0.0] * 12)
        assert y.shape == x.shape
        gain = _rms_db(y[mid, 0]) - _rms_db(x[mid, 0])
        assert abs(gain - want) < tol, (hz, gain)
        assert rep['mono_fallback'] is False


def test_side_only_gain_leaves_mid_alone(monkeypatch):
    # side moves +2 dB, tone 0: mid RMS unchanged within 0.05 dB; side above 400 Hz up 2 +/- 0.3 dB;
    # side content at 80 Hz unchanged within 0.1 dB
    monkeypatch.setattr(enhance, 'VOICE_LIFT_MAX_DB', 0.0)   # width stage only; the voice guard is tested below
    sr = 48000
    n = sr * 3
    t = np.arange(n) / sr
    m = np.random.default_rng(5).normal(0, .1, n)
    side_moves = [0.0, 0.0] + [2.0] * 10
    mid = slice(sr // 2, -sr // 2)
    for hz, want, tol in ((1000.0, 2.0, 0.3), (80.0, 0.0, 0.1)):
        s = 0.01 * np.sin(2 * np.pi * hz * t)
        x = np.column_stack([m + s, m - s])
        y, rep = enhance.apply_tone_width(x, sr, [0.0] * 12, side_moves)
        ym = (y[:, 0] + y[:, 1]) / 2.0
        ys = (y[:, 0] - y[:, 1]) / 2.0
        assert abs(_rms_db(ym[mid]) - _rms_db(m[mid])) < 0.05
        assert abs(_rms_db(ys[mid]) - _rms_db(s[mid]) - want) < tol, (hz,)
        assert rep['mono_fallback'] is False and rep['side_db'] == side_moves


def test_mono_fallback_halves_side():
    # anti-phase-heavy signal (side louder than mid) with side +3 dB: report['mono_fallback'] is True
    # and report['side_db'] equals half the requested moves
    sr = 48000
    rng = np.random.default_rng(6)
    a = rng.normal(0, .1, sr * 4)
    b = rng.normal(0, .02, sr * 4)
    x = np.column_stack([a + b, -0.8 * a + b])
    moves = [0.0, 0.0] + [3.0] * 10
    y, rep = enhance.apply_tone_width(x, sr, [0.0] * 12, moves)
    assert rep['mono_fallback'] is True
    assert rep['side_db'] == pytest.approx([v / 2 for v in moves])
    assert np.isfinite(rep['mono_gap_before_db']) and np.isfinite(rep['mono_gap_after_db'])
    assert np.all(np.isfinite(y))


def test_dual_mono_is_finite_and_unchanged_side():
    x = np.repeat(np.random.default_rng(4).normal(0, .1, (48000 * 4, 1)), 2, axis=1)
    shape = enhance.measure_shape(x, 48000)
    side = enhance.width_moves(shape['side_vs_mid_db'], [-5.5] * 12, 0.5)
    y, rep = enhance.apply_tone_width(x, 48000, [0.0] * 12, side)
    assert np.all(np.isfinite(y)) and np.allclose(y[:, 0], y[:, 1], atol=1e-6)
    assert np.isfinite(rep['mono_gap_after_db'])


@pytest.mark.parametrize('sr', [44100, 32000])
def test_other_rates(sr):
    # apply_tone_width on 3 s of noise at sr: same shape out, finite; at 32 kHz tone_moves[11] == 0
    # when measure_shape gives None for that band
    x = np.random.default_rng(7).normal(0, .1, (sr * 3, 2))
    shape = enhance.measure_shape(x, sr)
    tone = enhance.tone_moves(shape['mid_db'], [-40.0] * 12, 0.5)
    side = enhance.width_moves(shape['side_vs_mid_db'], [-5.5] * 12, 0.5)
    y, rep = enhance.apply_tone_width(x, sr, tone, side)
    assert y.shape == x.shape and np.all(np.isfinite(y))
    assert np.isfinite(rep['mono_gap_after_db'])
    if sr == 32000:
        assert shape['mid_db'][11] is None and tone[11] == 0.0


def test_cancel_between_blocks():
    ev = threading.Event(); ev.set()
    with pytest.raises(MasteringCancelled):
        enhance.apply_tone_width(np.zeros((48000, 2)), 48000, [1.0] * 12, [0.0] * 12, stop=ev)


# ---- Task 3: glue ----

def _loud_quiet(sr=48000):
    rng = np.random.default_rng(5); x = rng.normal(0, .05, (sr * 30, 2))
    x[sr * 15:] *= 2.5                                           # ~8 dB louder second half
    return x, sr


def test_glue_shrinks_spread_by_request():
    x, sr = _loud_quiet()
    y, rep = enhance.glue(x, sr, 0.65)
    assert rep['spread_before_db'] - rep['spread_after_db'] == pytest.approx(0.65, abs=0.15)
    assert enhance.short_term_spread_db(y, sr) == pytest.approx(rep['spread_after_db'], abs=0.1)
    assert y.shape == x.shape and np.all(np.isfinite(y))


def test_glue_goal_is_net_against_the_input_spread(monkeypatch):
    # an EQ stage that raises the spread must not eat into the requested shrink
    x, sr = _loud_quiet()
    real = enhance.apply_tone_width

    def raising(x_, sr_, tone, side, *, stop=None):
        y_, tw = real(x_, sr_, tone, side, stop=stop)
        y_ = y_.copy(); y_[sr_ * 15:] *= 1.2                     # +1.6 dB on the loud half
        return y_, tw

    monkeypatch.setattr(enhance, 'apply_tone_width', raising)
    target = enhance.load_target(None)
    y, rep = enhance.enhance_audio(x, sr, 0.5, target)
    net = enhance.short_term_spread_db(x, sr) - enhance.short_term_spread_db(y, sr)
    assert net == pytest.approx(0.5 * target['glue_spread_db'], abs=0.15)


def test_glue_fast_estimate_agrees_with_rendered_spread():
    # the block-rate estimate used by the threshold search predicts the rendered spread
    x, sr = _loud_quiet()
    y, rep = enhance.glue(x, sr, 0.65)
    assert rep['spread_predicted_db'] == pytest.approx(enhance.short_term_spread_db(y, sr), abs=0.1)


def test_glue_light_is_smaller_than_medium():
    x, sr = _loud_quiet()
    assert enhance.glue(x, sr, 0.39)[1]['gr_avg_db'] < enhance.glue(x, sr, 0.65)[1]['gr_avg_db']


def test_glue_caps_at_3db():
    x, sr = _loud_quiet(); assert enhance.glue(x, sr, 20.0)[1]['gr_max_db'] <= 3.0 + 1e-6


def test_glue_no_makeup_gain_and_hot_input():
    x, sr = _loud_quiet(); x = x * 12.0                         # well above 0 dBFS (float)
    y, rep = enhance.glue(x, sr, 0.65)
    assert rep['gr_max_db'] > 0.0
    assert np.all(np.abs(y) <= np.abs(x) + 1e-12)                # gain never above 1
    assert rep['spread_before_db'] - rep['spread_after_db'] == pytest.approx(0.65, abs=0.15)


def test_glue_has_no_gain_steps():
    # gain = y/x on a steady 1 kHz sine with a sudden +12 dB jump: per-sample gain change < 0.01 dB
    sr = 48000; t = np.arange(sr * 30) / sr
    amp = np.where(t < 15.0, 10 ** (-24 / 20), 10 ** (-12 / 20))
    s = amp * np.sin(2 * np.pi * 1000.0 * t)
    x = np.column_stack([s, s])
    y, rep = enhance.glue(x, sr, 0.65)
    assert rep['gr_max_db'] > 0.5
    ok = np.abs(x[:, 0]) > 0.5 * amp
    idx = np.nonzero(ok)[0]
    g_db = 20 * np.log10(y[idx, 0] / x[idx, 0])
    step = np.abs(np.diff(g_db)) / np.diff(idx)                  # dB per sample
    assert step.max() < 0.01


def test_glue_off_short_and_silent():
    x, sr = _loud_quiet()
    y0, r0 = enhance.glue(x, sr, 0.0)
    assert np.array_equal(y0, x) and r0['gr_avg_db'] == 0 and r0['threshold_dbfs'] is None
    short = x[:sr * 2]; assert np.array_equal(enhance.glue(short, sr, 0.65)[0], short)
    silent = np.zeros((sr * 10, 2)); ys, rs = enhance.glue(silent, sr, 0.65)
    assert np.array_equal(ys, silent) and rs['gr_max_db'] == 0 and rs['spread_before_db'] is None


def test_glue_ignores_long_silence():
    x, sr = _loud_quiet(); pad = np.zeros((sr * 20, 2))
    _, a = enhance.glue(x, sr, 0.65); _, b = enhance.glue(np.vstack([pad, x, pad]), sr, 0.65)
    assert b['threshold_dbfs'] == pytest.approx(a['threshold_dbfs'], abs=0.5)


def test_glue_other_rate_and_mono():
    rng = np.random.default_rng(2); sr = 44100
    x = rng.normal(0, .05, (sr * 20, 1)); x[sr * 10:] *= 2.5
    y, rep = enhance.glue(x, sr, 0.65)
    assert y.shape == x.shape
    assert rep['spread_before_db'] - rep['spread_after_db'] == pytest.approx(0.65, abs=0.15)


def test_glue_click_free():
    # find_clicks (artifact_sweep, DEFAULT_SETTINGS['spectrum']) on glue(x) adds no click over x
    from mastering_lab import artifact_sweep as aw
    from mastering_lab.learning_simulate import DEFAULT_SETTINGS
    cfg = DEFAULT_SETTINGS['spectrum']
    sr = 48000; n = sr * 24; t = np.arange(n) / sr
    rng = np.random.default_rng(3)
    pink = np.cumsum(rng.standard_normal(n)); pink -= np.convolve(pink, np.ones(2000) / 2000, 'same')
    pink = pink / np.std(pink) * 0.01
    env = np.where((t // 4) % 2 == 0, 0.1, 0.45)                  # 4 s quiet / loud sections
    mono = env * np.sin(2 * np.pi * 220 * t) + pink
    x = np.column_stack([mono, mono * 0.98])
    y, rep = enhance.glue(x, sr, 0.65)
    assert rep['gr_max_db'] > 0.0
    assert aw.label_findings(aw.find_clicks(x, sr, cfg), aw.find_clicks(y, sr, cfg))['added'] == []


def test_glue_cancel():
    ev = threading.Event(); ev.set()
    x, sr = _loud_quiet()
    with pytest.raises(MasteringCancelled):
        enhance.glue(x, sr, 0.65, stop=ev)


# ---- Task 4: enhance_audio / enhance_file / signature / summary_text ----

def test_signature_changes_with_strength_and_target():
    t = enhance.load_target(None)
    assert enhance.signature(0.0, t) == 'off'
    assert enhance.signature(0.3, t) != enhance.signature(0.5, t)
    assert enhance.signature(0.5, {**t, 'sha256': '0' * 64}) != enhance.signature(0.5, t)
    assert enhance.signature(0.5, t) == f'0.50:w2b1.5v1:{t["sha256"]}'


def test_width_and_bass_follow_target_further_than_tone():
    assert enhance.width_strength(0.5) == pytest.approx(1.0)
    assert enhance.width_strength(0.3) == pytest.approx(0.6)
    assert enhance.width_strength(0.0) == 0.0
    assert enhance.width_strength(0.9) == 1.0
    assert enhance.bass_strength(0.5) == pytest.approx(0.75)
    assert enhance.bass_strength(0.3) == pytest.approx(0.45)
    assert enhance.bass_strength(0.9) == 1.0


def test_enhance_audio_bass_bands_move_further_than_the_rest():
    sr = 48000
    rng = np.random.default_rng(3)
    x = rng.standard_normal((sr * 4, 2)) * 0.05
    shape = enhance.measure_shape(x, sr)
    target = {**enhance.load_target(None),
              'mid_db': [v + 2.0 if v is not None else None for v in shape['mid_db']]}
    _, rep = enhance.enhance_audio(x, sr, 0.5, target)
    assert rep['tone_db'][0] == pytest.approx(1.5, abs=0.02)
    assert rep['tone_db'][1] == pytest.approx(1.5, abs=0.02)
    assert rep['tone_db'][5] == pytest.approx(1.0, abs=0.02)


def test_summary_text_wording():
    rep = {'level': 'medium', 'tone_db': [1, .8, 0, -1.5, -2, -1.9, 0, 1, 1.2, 0, 0, 0],
           'width_db': [0, 0] + [1.0] * 10, 'glue_gr_avg_db': .6, 'mono_fallback': False}
    fr, en = enhance.summary_text(rep)
    assert en == 'Enhance (Medium): bass +0.9 dB, low-mids \u22121.8 dB, presence +1.1 dB, width +1.0 dB, glue 0.6 dB'
    assert fr == ('Enhance (Moyen) : basses +0.9 dB, bas-m\u00e9diums \u22121.8 dB, pr\u00e9sence +1.1 dB, '
                  'largeur +1.0 dB, compression douce 0.6 dB')


def test_summary_text_mono_fallback_and_custom_level():
    rep = {'level': 'custom', 'strength': 0.4, 'tone_db': [0] * 12, 'width_db': [0] * 12,
           'glue_gr_avg_db': 0, 'mono_fallback': True}
    fr, en = enhance.summary_text(rep)
    assert en.startswith('Enhance (0.40): bass +0.0 dB')
    assert en.endswith(' \u00b7 width halved (mono safety)')
    assert fr.endswith(' \u00b7 largeur r\u00e9duite de moiti\u00e9 (mono)')


def _song(sr=48000, seconds=12):
    rng = np.random.default_rng(7)
    n = sr * seconds
    t = np.arange(n) / sr
    mono = .2 * np.sin(2 * np.pi * 80 * t) + .05 * rng.normal(0, 1, n)
    mono[n // 2:] *= 1.8
    return np.column_stack([mono + .02 * rng.normal(0, 1, n), mono - .02 * rng.normal(0, 1, n)]), sr


def test_enhance_audio_report_shape_and_levels():
    x, sr = _song()
    t = enhance.load_target(None)
    y, rep = enhance.enhance_audio(x, sr, 0.5, t)
    assert y.shape == x.shape and np.isfinite(y).all()
    assert rep['level'] == 'medium' and rep['strength'] == 0.5
    assert len(rep['tone_db']) == 12 and len(rep['width_db']) == 12
    assert rep['target_sha256'] == t['sha256']
    for k in ('glue_gr_avg_db', 'glue_gr_max_db'):
        assert rep[k] == round(rep[k], 2)
    assert all(v == round(v, 2) for v in rep['tone_db'] + rep['width_db'])
    assert set(rep['summary']) == {'fr', 'en'} and rep['summary']['en'].startswith('Enhance (Medium)')
    assert enhance.enhance_audio(x, sr, 0.3, t)[1]['level'] == 'light'
    assert enhance.enhance_audio(x, sr, 0.4, t)[1]['level'] == 'custom'


def test_enhance_audio_rejects_non_finite_and_skips_nan_shrink():
    x, sr = _song(seconds=6)
    t = enhance.load_target(None)
    bad = x.copy(); bad[100, 0] = np.nan
    with pytest.raises(ValueError, match='non fini'):
        enhance.enhance_audio(bad, sr, 0.5, t)
    y, rep = enhance.enhance_audio(x, sr, 0.5, {**t, 'glue_spread_db': float('nan')})
    assert rep['glue_gr_avg_db'] == 0.0 and rep['glue_gr_max_db'] == 0.0 and np.isfinite(y).all()


def test_enhance_file_writes_float_at_source_rate(tmp_path):
    x, sr = _song(sr=44100, seconds=6)
    src = tmp_path / 'in.wav'; dst = tmp_path / 'out.wav'
    sf.write(src, x, sr, subtype='PCM_24')
    rep = enhance.enhance_file(src, dst, 0.5, enhance.load_target(None))
    info = sf.info(str(dst))
    assert info.subtype == 'FLOAT' and info.samplerate == 44100 and info.channels == 2
    assert rep['level'] == 'medium'


# ---- Voice guard (2026-12-19): keep the lead vocal in front when widening ----

def _ms_song(side_under_mid_db, seconds=6, sr=48000, seed=11):
    rng = np.random.default_rng(seed)
    m = rng.normal(0, .1, sr * seconds)
    s = rng.normal(0, .1, sr * seconds) * 10 ** (-side_under_mid_db / 20)
    return np.column_stack([m + s, m - s]), sr


def _ms(y):
    return (y[:, 0] + y[:, 1]) / 2, (y[:, 0] - y[:, 1]) / 2


def test_voice_bands_widen_at_plain_strength():
    x, sr = _ms_song(8.0)
    shape = enhance.measure_shape(x, sr)
    target = {**enhance.load_target(None),
              'side_vs_mid_db': [v + 4.0 if v is not None else None for v in shape['side_vs_mid_db']]}
    _, rep = enhance.enhance_audio(x, sr, 0.5, target)
    assert not rep['mono_fallback']
    assert rep['width_db'][5:8] == pytest.approx([2.0] * 3, abs=0.05)
    assert rep['width_db'][3] == pytest.approx(3.0)


@pytest.mark.parametrize('under, move', [(8.0, 1.0), (4.0, 1.0), (2.0, 0.8)])
def test_voice_guard_light_lift(under, move):
    # Owner pick 2026-12-19 ("voice light"): the lift equals the drop in voice-range centre share
    # (a partial give-back), not the side's growth. The voice ends up between width-only and before.
    x, sr = _ms_song(under)
    before = enhance.voice_share_db(*_ms(x), sr)
    y, info = enhance.apply_tone_width(x, sr, [0.0] * 12, [0.0, 0.0] + [move] * 10)
    assert not info['mono_fallback']
    m = (x[:, 0] + x[:, 1]) / 2
    width_only = enhance.voice_share_db(m, (y[:, 0] - y[:, 1]) / 2, sr)
    drop = before - width_only
    assert drop > 0.15
    assert info['voice_lift_db'] == pytest.approx(drop, abs=0.01)
    after = enhance.voice_share_db(*_ms(y), sr)
    assert width_only < after < before


def test_voice_guard_lift_capped(monkeypatch):
    # On noise the mono check halves big side moves before the drop reaches 1 dB, so the cap is
    # proven with a lower cap: a drop of about 0.65 dB must stop at 0.3.
    monkeypatch.setattr(enhance, 'VOICE_LIFT_MAX_DB', 0.3)
    x, sr = _ms_song(2.0)
    _, info = enhance.apply_tone_width(x, sr, [0.0] * 12, [0.0, 0.0] + [3.0] * 10)
    assert info['voice_lift_db'] == pytest.approx(0.3)
    assert enhance.voice_share_db(np.zeros(48000), np.zeros(48000), 48000) is None


def test_voice_guard_no_side_no_lift():
    x = np.repeat(np.random.default_rng(4).normal(0, .1, (48000 * 4, 1)), 2, axis=1)
    _, info = enhance.apply_tone_width(x, 48000, [0.0] * 12, [0.0, 0.0] + [2.0] * 10)
    assert info['voice_lift_db'] == 0.0
    _, info1 = enhance.apply_tone_width(x[:, :1], 48000, [0.0] * 12, [0.0, 0.0] + [2.0] * 10)
    assert info1['voice_lift_db'] == 0.0


def test_voice_guard_silent_voice_range():
    sr = 48000
    tt = np.arange(sr * 4) / sr
    x = np.column_stack([np.sin(2 * np.pi * 100 * tt), 0.5 * np.sin(2 * np.pi * 100 * tt)]) * .3
    y, info = enhance.apply_tone_width(x, sr, [0.0] * 12, [0.0, 0.0] + [2.0] * 10)
    assert np.all(np.isfinite(y)) and info['voice_lift_db'] == 0.0


def test_summary_text_voice_line():
    base = {'level': 'medium', 'tone_db': [0] * 12, 'width_db': [0] * 12,
            'glue_gr_avg_db': 0, 'mono_fallback': False}
    fr, en = enhance.summary_text({**base, 'voice_lift_db': 0.6})
    assert en.endswith(' · voice kept in front +0.6 dB')
    assert fr.endswith(' · voix gardée devant +0.6 dB')
    for rep in ({**base, 'voice_lift_db': 0.04}, base):
        fr, en = enhance.summary_text(rep)
        assert 'voice' not in en and 'voix' not in fr
