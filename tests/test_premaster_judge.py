"""Task 9: per-stem judge (spec §7 / §12.1) and whole-mix judge."""
import copy

import numpy as np
import pytest
import soundfile as sf

from mastering_lab.premaster_judge import judge_mix, judge_stem, mono_fold_loss
from mastering_lab.premaster_measure import CENTRES
from mastering_lab.learning_simulate import DEFAULT_SETTINGS


def _measure(**kw):
    m = {'peak_dbfs': -6.0, 'rms_dbfs': -20.0, 'active_pct': 90, 'stereo_corr': 0.5,
         'bands_rel': {c: -10.0 for c in CENTRES}, 'quiet_floor_rel': {c: -30.0 for c in CENTRES},
         'resonances': [], 'lowest_real_band_hz': 31.5, 'silent': False, 'presence_db': -30.0}
    m.update(kw)
    return m


def _fix(action, family, **params):
    return {'id': f'S:{action}:1', 'action': action, 'family': family, 'params': params}


def _families(res, key):
    return [d['family'] for d in res[key]] if key == 'drop' else list(res[key])


# ---- notch: the ring's prominence must fall >= 3 dB ----------------------------
def test_notch_kept_when_ring_falls_3db():
    before = _measure(resonances=[[744, 14.0]])
    after = _measure(resonances=[[744, 10.5]])
    res = judge_stem(before, after, [_fix('notch_dynamic', 'notch', hz=744, range_db=-4, q=8)])
    assert res['keep'] == ['notch'] and res['drop'] == []


def test_notch_kept_when_ring_no_longer_detected():
    res = judge_stem(_measure(resonances=[[744, 14.0]]), _measure(resonances=[]),
                     [_fix('notch', 'notch', hz=744, gain_db=-2.5, q=8)])
    assert res['keep'] == ['notch']


def test_notch_dropped_when_ring_barely_moves():
    before = _measure(resonances=[[744, 14.0]])
    after = _measure(resonances=[[745, 12.5]])
    res = judge_stem(before, after, [_fix('notch', 'notch', hz=744, gain_db=-2.5, q=8)])
    assert res['keep'] == []
    (d,) = res['drop']
    assert d['family'] == 'notch' and '744' in d['reason_en'] and d['reason_fr']


# R16: the ring must fall min(3 dB, 0.8 x the notch's own depth).
def test_static_notch_2_5db_kept_on_2_1db_fall():
    res = judge_stem(_measure(resonances=[[990, 14.0]]), _measure(resonances=[[990, 11.9]]),
                     [_fix('notch', 'notch', hz=990, gain_db=-2.5, q=8)])
    assert res['keep'] == ['notch'] and res['drop'] == []


def test_static_notch_2_5db_dropped_on_1db_fall():
    res = judge_stem(_measure(resonances=[[990, 14.0]]), _measure(resonances=[[990, 13.0]]),
                     [_fix('notch', 'notch', hz=990, gain_db=-2.5, q=8)])
    (d,) = res['drop']
    assert d['family'] == 'notch' and 'needs 2 dB' in d['reason_en'] and 'il faut 2 dB' in d['reason_fr']


def test_dynamic_notch_4db_kept_on_3db_fall():
    res = judge_stem(_measure(resonances=[[744, 14.0]]), _measure(resonances=[[744, 11.0]]),
                     [_fix('notch_dynamic', 'notch', hz=744, range_db=-4, q=8, threshold_db=-30)])
    assert res['keep'] == ['notch']


def test_dynamic_notch_4db_dropped_below_3db_fall():
    res = judge_stem(_measure(resonances=[[744, 14.0]]), _measure(resonances=[[744, 11.3]]),
                     [_fix('notch_dynamic', 'notch', hz=744, range_db=-4, q=8, threshold_db=-30)])
    assert [d['family'] for d in res['drop']] == ['notch'] and 'needs 3 dB' in res['drop'][0]['reason_en']


def test_stem_thresholds_record_the_notch_rule():
    from mastering_lab.premaster_judge import stem_thresholds
    t = stem_thresholds()
    assert t['notch_min_fall_db'] == 3.0 and t['notch_depth_share'] == 0.8
    assert 'notch depth' in t['notch_need_db']


# ---- cut: energy below the low cut must fall >= 3 dB -----------------------------
def test_low_cut_kept_when_energy_below_falls():
    before = _measure()
    after = _measure(bands_rel={c: (-16.0 if c < 120 else -10.0) for c in CENTRES})
    res = judge_stem(before, after, [_fix('low_cut', 'cut', hz=120, slope=24)])
    assert res['keep'] == ['cut']


def test_low_cut_dropped_when_energy_below_unchanged():
    before = _measure()
    after = _measure(bands_rel={c: (-11.0 if c < 120 else -10.0) for c in CENTRES})
    res = judge_stem(before, after, [_fix('low_cut', 'cut', hz=120, slope=24)])
    assert _families(res, 'drop') == ['cut'] and res['keep'] == []


def test_low_cut_kept_when_nothing_real_below_it():
    # Below the cut only window leakage (< -30 dB vs the loudest band): nothing to measure.
    before = _measure(bands_rel={c: (-40.0 if c < 40 else -10.0) for c in CENTRES})
    res = judge_stem(before, before, [_fix('low_cut', 'cut', hz=40, slope=24)])
    assert res['keep'] == ['cut']


# ---- bass high_cut: bands >= 1.25 kHz must fall >= 6 dB ---------------------------
def test_bass_high_cut_kept_when_bleed_falls_6db():
    after = _measure(bands_rel={c: (-20.0 if c >= 1250 else -10.0) for c in CENTRES})
    res = judge_stem(_measure(), after, [_fix('high_cut', 'cut', hz=1000, slope=24)])
    assert res['keep'] == ['cut']


def test_bass_high_cut_dropped_when_bleed_falls_less_than_6db():
    after = _measure(bands_rel={c: (-14.0 if c >= 1250 else -10.0) for c in CENTRES})
    res = judge_stem(_measure(), after, [_fix('high_cut', 'cut', hz=1000, slope=24)])
    assert _families(res, 'drop') == ['cut']
    assert '1.25' in res['drop'][0]['reason_en'] or '1250' in res['drop'][0]['reason_en']


# ---- character families: kept unless they harm ------------------------------------
CHARACTER = [('bell', 'tone', {'hz': 3500, 'gain_db': 1.5, 'q': 0.7}),
             ('saturation', 'saturation', {'style': 'tape', 'drive': 0.6, 'mix': 0.12}),
             ('compress', 'dynamics', {'threshold_rel_db': 2, 'ratio': 2})]


@pytest.mark.parametrize('action,family,params', CHARACTER)
def test_character_kept_with_tonal_change_only(action, family, params):
    after = _measure(bands_rel={c: (-7.0 if c >= 3150 else -10.0) for c in CENTRES})
    res = judge_stem(_measure(), after, [_fix(action, family, **params)])
    assert res['keep'] == [family] and res['drop'] == []


@pytest.mark.parametrize('action,family,params', CHARACTER)
def test_character_dropped_when_it_clips(action, family, params):
    res = judge_stem(_measure(peak_dbfs=-3.0), _measure(peak_dbfs=-0.05), [_fix(action, family, **params)])
    assert _families(res, 'drop') == [family]
    assert 'clip' in res['drop'][0]['reason_en'].lower()


def test_character_not_blamed_for_clipping_already_in_source():
    res = judge_stem(_measure(peak_dbfs=0.0), _measure(peak_dbfs=-0.05),
                     [_fix('saturation', 'saturation', style='tape', drive=0.6, mix=0.12)])
    assert res['keep'] == ['saturation']


@pytest.mark.parametrize('action,family,params', CHARACTER)
def test_character_dropped_on_new_resonance(action, family, params):
    before = _measure(resonances=[[744, 14.0]])
    after = _measure(resonances=[[744, 14.0], [2100, 12.5]])
    res = judge_stem(before, after, [_fix(action, family, **params)])
    assert _families(res, 'drop') == [family]
    assert '2100' in res['drop'][0]['reason_en']


def test_character_kept_when_new_peak_is_below_12db():
    after = _measure(resonances=[[2100, 11.0]])
    res = judge_stem(_measure(), after, [_fix('bell', 'tone', hz=3500, gain_db=1.5, q=0.7)])
    assert res['keep'] == ['tone']


# ---- width: mono fold-down must not lose > 1 dB in any band >= 250 Hz --------------
def _loss(value_at=None, db=0.0):
    return {c: (db if c == value_at else 0.0) for c in CENTRES}


def test_width_kept_when_mono_fold_is_safe():
    before = _measure(mono_fold_loss_db=_loss())
    after = _measure(mono_fold_loss_db=_loss(1000, -0.6))
    res = judge_stem(before, after, [_fix('width', 'width', blend=0.18)])
    assert res['keep'] == ['width']


def test_width_dropped_when_mono_fold_combs():
    before = _measure(mono_fold_loss_db=_loss())
    after = _measure(mono_fold_loss_db=_loss(1000, -1.8))
    res = judge_stem(before, after, [_fix('width', 'width', blend=0.18)])
    assert _families(res, 'drop') == ['width']
    assert '1000' in res['drop'][0]['reason_en'] or '1 kHz' in res['drop'][0]['reason_en']


def test_width_ignores_bands_below_250hz():
    after = _measure(mono_fold_loss_db=_loss(125, -4.0))
    res = judge_stem(_measure(mono_fold_loss_db=_loss()), after, [_fix('width', 'width', blend=0.18)])
    assert res['keep'] == ['width']


def test_family_is_derived_from_action_when_missing():
    f = _fix('low_cut', 'cut', hz=120, slope=24)
    del f['family']
    after = _measure(bands_rel={c: (-16.0 if c < 120 else -10.0) for c in CENTRES})
    assert judge_stem(_measure(), after, [f])['keep'] == ['cut']


def test_mono_fold_loss_flags_comb_filtering(tmp_path):
    sr = 48000
    t = np.arange(sr * 2) / sr
    rng = np.random.default_rng(1)
    x = rng.standard_normal(len(t)) * 0.1
    mono = np.column_stack([x, x])
    sf.write(tmp_path / 'mono.wav', mono, sr)
    d = 24     # 0.5 ms: first comb notch at 1 kHz when folded to mono
    comb = np.column_stack([x, -np.roll(x, d)])
    sf.write(tmp_path / 'comb.wav', comb, sr)
    assert max(abs(v) for c, v in mono_fold_loss(tmp_path / 'mono.wav').items() if c >= 250) < 0.2
    assert min(v for c, v in mono_fold_loss(tmp_path / 'comb.wav').items() if c >= 250) < -3


# ---- whole mix -----------------------------------------------------------------
MARGIN = DEFAULT_SETTINGS['margins']['mono_max_vocal_drop_db']


def _mix_judge(before_clarity, after_clarity, before_findings=(), after_findings=(),
               before_peak=-3.0, after_peak=-3.0):
    clar = {'before': before_clarity, 'after': after_clarity}
    finds = {'before.wav': list(before_findings), 'after.wav': list(after_findings)}
    return judge_mix('before.wav', 'after.wav', copy.deepcopy(DEFAULT_SETTINGS),
                     before_parts='before', after_parts='after',
                     before_peak_db=before_peak, after_peak_db=after_peak,
                     clarity_fn=lambda parts, settings: clar[parts],
                     scan_fn=lambda path, spectrum: {'findings': finds[path]})


def _clar(car, phone=5.0, earbuds=5.0):
    return {'car': car, 'phone': phone, 'earbuds': earbuds}


def test_mix_clarity_drop_beyond_margin_fails():
    res = _mix_judge(_clar(6.0), _clar(6.0 - MARGIN - 0.5))
    assert res['ok'] is False
    assert any('car' in r for r in res['reasons'])


def test_mix_clarity_drop_within_margin_ok():
    res = _mix_judge(_clar(6.0), _clar(6.0 - MARGIN + 0.5))
    assert res['ok'] is True and res['reasons'] == []


def test_mix_tonal_change_only_is_ok():
    # Same clarity, same findings, same peaks: a deliberate tone shift never fails.
    res = _mix_judge(_clar(6.0, 4.0, 3.0), _clar(6.4, 4.2, 3.9))
    assert res['ok'] is True


def test_mix_new_warn_finding_fails_but_known_one_does_not():
    warn = {'code': 'resonance', 'severity': 'warn', 'freq_hz': 2100.0}
    info = {'code': 'cutoff', 'severity': 'info', 'freq_hz': 16000.0}
    assert _mix_judge(_clar(6), _clar(6), [], [warn])['ok'] is False
    assert _mix_judge(_clar(6), _clar(6), [warn], [warn])['ok'] is True
    assert _mix_judge(_clar(6), _clar(6), [], [info])['ok'] is True


def test_mix_peak_jump_over_3db_fails():
    assert _mix_judge(_clar(6), _clar(6), before_peak=-6.0, after_peak=-2.5)['ok'] is False
    assert _mix_judge(_clar(6), _clar(6), before_peak=-6.0, after_peak=-3.5)['ok'] is True


def test_mix_silenced_by_premaster_fails():
    assert _mix_judge(_clar(None, None, None), _clar(None, None, None),
                      before_peak=-6.0, after_peak=-240.0)['ok'] is False


def test_mix_missing_clarity_is_not_a_failure():
    assert _mix_judge(_clar(None, None, None), _clar(None, None, None))['ok'] is True


def test_mix_report_records_thresholds():
    res = _mix_judge(_clar(6), _clar(6))
    assert res['thresholds']['clarity_drop_db'] == MARGIN
    assert res['thresholds']['peak_rise_db'] == 3.0
