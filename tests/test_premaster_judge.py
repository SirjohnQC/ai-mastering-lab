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


# ---- notch (R26): narrow-band level at the ring vs broadband must fall ------------
def _probe(hz, level, prom=10.0):
    return {float(hz): {'level_rel_db': level, 'prom_db': prom}}


def _notch_case(hz, before_level, after_level, fix):
    before = _measure(resonances=[[hz, 14.0]], probe=_probe(hz, before_level))
    after = _measure(resonances=[[hz, 14.0]], probe=_probe(hz, after_level))
    return judge_stem(before, after, [fix])


def test_notch_kept_when_ring_level_falls_3db():
    res = _notch_case(744, -20.0, -23.0, _fix('notch', 'notch', hz=744, gain_db=-4, q=8))
    assert res['keep'] == ['notch'] and res['drop'] == []


def test_notch_dropped_when_ring_level_barely_moves():
    res = _notch_case(744, -20.0, -20.5, _fix('notch', 'notch', hz=744, gain_db=-2.5, q=8))
    assert res['keep'] == []
    (d,) = res['drop']
    assert d['family'] == 'notch' and '744' in d['reason_en'] and d['reason_fr']


def test_notch_ignores_prominence_against_smoothed_baseline():
    # The old measure: prominence rose 8 dB because a nearby low cut lowered the baseline.
    # R26 judges the level at the ring, which fell as the notch asked.
    before = _measure(resonances=[[311, 10.0]], probe=_probe(311, -20.0, prom=10.0))
    after = _measure(resonances=[[311, 18.3]], probe=_probe(311, -22.2, prom=18.3))
    res = judge_stem(before, after, [_fix('notch', 'notch', hz=311, gain_db=-2.5, q=8)])
    assert res['keep'] == ['notch']


def test_notch_without_probe_is_unmeasurable_and_kept():
    res = judge_stem(_measure(resonances=[[744, 14.0]]), _measure(resonances=[[744, 14.0]]),
                     [_fix('notch', 'notch', hz=744, gain_db=-2.5, q=8)])
    assert res['keep'] == ['notch']


# R33: any notch (static or dynamic) has done its job when the ring's level at the notch
# centre (vs broadband) fell at least 1 dB; the old depth/range shares are gone.
def test_static_notch_kept_on_1db_fall():
    res = _notch_case(990, -20.0, -21.0, _fix('notch', 'notch', hz=990, gain_db=-2.5, q=8))
    assert res['keep'] == ['notch'] and res['drop'] == []


def test_deep_static_notch_kept_on_1_2db_fall():
    # R16 asked min(3, 0.8 x 6) = 3 dB here; R33 asks only 1 dB.
    res = _notch_case(990, -20.0, -21.2, _fix('notch', 'notch', hz=990, gain_db=-6, q=8))
    assert res['keep'] == ['notch']


def test_static_notch_dropped_below_1db_fall():
    res = _notch_case(990, -20.0, -20.9, _fix('notch', 'notch', hz=990, gain_db=-2.5, q=8))
    (d,) = res['drop']
    assert d['family'] == 'notch' and 'needs 1 dB' in d['reason_en'] and 'il faut 1 dB' in d['reason_fr']


def test_dynamic_notch_kept_on_1db_fall():
    res = _notch_case(744, -20.0, -21.0,
                      _fix('notch_dynamic', 'notch', hz=744, range_db=-8, q=8, threshold_db=-30))
    assert res['keep'] == ['notch']


def test_dynamic_notch_dropped_below_1db_fall():
    res = _notch_case(744, -20.0, -20.8,
                      _fix('notch_dynamic', 'notch', hz=744, range_db=-4, q=8, threshold_db=-30))
    assert [d['family'] for d in res['drop']] == ['notch'] and 'needs 1 dB' in res['drop'][0]['reason_en']


def test_notch_need_rules_are_gone():
    import mastering_lab.premaster_judge as pj
    assert not hasattr(pj, 'notch_need_db') and not hasattr(pj, 'NOTCH_DEPTH_SHARE')
    assert not hasattr(pj, 'DYNAMIC_NOTCH_RANGE_SHARE')
    assert pj.NOTCH_MIN_FALL_DB == 1.0


def test_stem_thresholds_record_the_notch_rule():
    from mastering_lab.premaster_judge import stem_thresholds
    t = stem_thresholds()
    assert t['notch_min_fall_db'] == 1.0
    assert 'notch_depth_share' not in t and 'dynamic_notch_range_share' not in t
    assert '1/24 octave' in t['notch_measure'] and 'static and dynamic' in t['notch_need_db']
    assert t['low_cut_below_share'] == 0.7 and t['new_resonance_rise_db'] == 3.0
    assert t['ring_span_octaves'] == 0.5
    assert t['judge_version'] == 'judge-v5'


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


def test_low_cut_judged_below_0_7_of_cutoff():
    # R27: just under the cutoff the slope barely bites; only < 0.7 x 120 = 84 Hz counts.
    after = _measure(bands_rel={c: (-14.0 if c < 84 else (-10.5 if c < 120 else -10.0)) for c in CENTRES})
    res = judge_stem(_measure(), after, [_fix('low_cut', 'cut', hz=120, slope=24)])
    assert res['keep'] == ['cut']


def test_low_cut_dropped_when_energy_below_0_7_cutoff_unchanged():
    after = _measure(bands_rel={c: (-11.0 if c < 84 else (-16.0 if c < 120 else -10.0)) for c in CENTRES})
    res = judge_stem(_measure(), after, [_fix('low_cut', 'cut', hz=120, slope=24)])
    assert _families(res, 'drop') == ['cut']
    assert '84' in res['drop'][0]['reason_en']


def test_low_cut_kept_when_no_band_below_0_7_cutoff():
    # Drums at 35 Hz: nothing measurable below 24.5 Hz.
    res = judge_stem(_measure(), _measure(), [_fix('low_cut', 'cut', hz=35, slope=24)])
    assert res['keep'] == ['cut']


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


# ---- R25: a new ring is harm only if 3 dB more prominent than in the source, and only
# blamed on EQ families centred within +-1/2 octave of it --------------------------------
def _ring_case(fixes, before_prom=None, after_prom=14.0, hz=2100):
    probe_b = {} if before_prom is None else {float(hz): {'level_rel_db': -30.0, 'prom_db': before_prom}}
    before = _measure(resonances=[], probe=probe_b)
    after = _measure(resonances=[[hz, after_prom]],
                     probe={float(hz): {'level_rel_db': -28.0, 'prom_db': after_prom}})
    return judge_stem(before, after, fixes)


def test_new_ring_blamed_on_bell_within_half_octave():
    res = _ring_case([_fix('bell', 'tone', hz=2500, gain_db=1.5, q=0.7)], before_prom=6.0)
    assert _families(res, 'drop') == ['tone'] and '2100' in res['drop'][0]['reason_en']


def test_new_ring_not_blamed_on_bell_beyond_half_octave():
    res = _ring_case([_fix('bell', 'tone', hz=3500, gain_db=1.5, q=0.7)], before_prom=6.0)
    assert res['keep'] == ['tone'] and res['drop'] == []
    assert res['notes'] and '2100' in res['notes'][0]


@pytest.mark.parametrize('action,family,params', [
    ('saturation', 'saturation', {'style': 'tape', 'drive': 0.6, 'mix': 0.12}),
    ('compress', 'dynamics', {'threshold_rel_db': 2, 'ratio': 2}),
    ('expand', 'dynamics', {'threshold_rel_db': -22, 'depth_db': -6}),
    ('width', 'width', {'blend': 0.18})])
def test_new_ring_never_blamed_on_broadband_families(action, family, params):
    res = _ring_case([_fix(action, family, **params)], before_prom=6.0)
    assert res['keep'] == [family]
    assert res['notes']


def test_ring_only_2db_more_prominent_than_source_is_not_new():
    res = _ring_case([_fix('bell', 'tone', hz=2100, gain_db=1.5, q=0.7)], before_prom=12.5, after_prom=14.5)
    assert res['keep'] == ['tone'] and not res['notes']


def test_ring_3db_more_prominent_than_source_is_new():
    res = _ring_case([_fix('deharsh_dynamic', 'deharsh', hz=2000, range_db=-3, q=2)],
                     before_prom=11.0, after_prom=14.0)
    assert _families(res, 'drop') == ['deharsh']


def test_new_ring_blamed_only_on_the_spanning_family():
    fixes = [_fix('bell', 'tone', hz=3500, gain_db=1.5, q=0.7),
             _fix('notch', 'notch', hz=2000, gain_db=-2.5, q=8),
             _fix('saturation', 'saturation', style='tape', drive=0.6, mix=0.12)]
    res = _ring_case(fixes, before_prom=6.0)
    assert _families(res, 'drop') == ['notch']
    assert set(res['keep']) == {'tone', 'saturation'}


def test_new_ring_without_source_probe_falls_back_to_source_ring_list():
    before = _measure(resonances=[[2100, 13.0]])
    after = _measure(resonances=[[2100, 14.0]])
    res = judge_stem(before, after, [_fix('bell', 'tone', hz=2100, gain_db=1.5, q=0.7)])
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


def test_ring_whose_level_did_not_rise_is_not_new():
    # Prominence up 5 dB only because the baseline around it fell: the ring itself got quieter.
    before = _measure(resonances=[], probe={2100.0: {'level_rel_db': -25.0, 'prom_db': 9.0}})
    after = _measure(resonances=[[2100, 14.0]], probe={2100.0: {'level_rel_db': -25.5, 'prom_db': 14.0}})
    res = judge_stem(before, after, [_fix('bell', 'tone', hz=2100, gain_db=1.5, q=0.7)])
    assert res['keep'] == ['tone'] and not res['notes']


def test_new_ring_not_blamed_on_a_low_cut():
    # A cut's slope lowers the baseline next to a harmonic; it has no centre to span a ring.
    before = _measure(resonances=[], probe={223.0: {'level_rel_db': -10.0, 'prom_db': 6.0}})
    after = _measure(resonances=[[223, 14.0]], probe={223.0: {'level_rel_db': -9.0, 'prom_db': 14.0}},
                     bands_rel={c: (-20.0 if c < 126 else -10.0) for c in CENTRES})
    res = judge_stem(before, after, [_fix('low_cut', 'cut', hz=180, slope=24)])
    assert res['keep'] == ['cut'] and res['notes']


def test_new_ring_not_blamed_on_a_shelf():
    res = _ring_case([_fix('high_shelf', 'tone', hz=2000, gain_db=-1.0)], before_prom=6.0)
    assert res['keep'] == ['tone'] and res['notes']


# ---- R32/R33: the notch's job uses the fine-resolution probe at its centre ----------------------
def test_notch_judged_on_notch_probe_when_present():
    before = _measure(probe=_probe(311, -20.0), notch_probe=_probe(311, -30.0))
    after = _measure(probe=_probe(311, -20.5), notch_probe=_probe(311, -32.1))
    res = judge_stem(before, after, [_fix('notch', 'notch', hz=311, gain_db=-2.5, q=8)])
    assert res['keep'] == ['notch']


# ---- R34: notches are judged one at a time, not as a family -------------------------------
def _notch_n(i, hz, **kw):
    f = _fix('notch_dynamic' if 'range_db' in kw else 'notch', 'notch', hz=hz, q=8, **kw)
    f['id'] = f'S:notch:{i}'
    return f


def test_four_notches_one_weak_keeps_the_other_three():
    hzs, falls = [744, 990, 1113, 1482], [2.0, 1.5, 1.2, 0.8]
    fixes = [_notch_n(i + 1, hz, range_db=-3, threshold_db=-30) for i, hz in enumerate(hzs)]
    before = _measure(notch_probe={float(h): {'level_rel_db': -20.0, 'prom_db': 8.0} for h in hzs})
    after = _measure(notch_probe={float(h): {'level_rel_db': -20.0 - d, 'prom_db': 8.0}
                                  for h, d in zip(hzs, falls)})
    res = judge_stem(before, after, fixes)
    assert res['keep'] == ['notch']
    (d,) = res['drop']
    assert d['family'] == 'notch' and d['id'] == 'S:notch:4' and d['hz'] == 1482.0
    assert '1482' in d['reason_en'] and 'needs 1 dB' in d['reason_en'] and d['reason_fr']


def test_every_weak_notch_is_listed_and_family_gone_when_all_fail():
    fixes = [_notch_n(1, 311, gain_db=-2.5), _notch_n(2, 627, gain_db=-2.5)]
    before = _measure(notch_probe={311.0: {'level_rel_db': -20.0, 'prom_db': 8.0},
                                   627.0: {'level_rel_db': -20.0, 'prom_db': 8.0}})
    after = _measure(notch_probe={311.0: {'level_rel_db': -20.5, 'prom_db': 8.0},
                                  627.0: {'level_rel_db': -20.2, 'prom_db': 8.0}})
    res = judge_stem(before, after, fixes)
    assert res['keep'] == []
    assert [(d['id'], d['hz']) for d in res['drop']] == [('S:notch:1', 311.0), ('S:notch:2', 627.0)]


def test_harm_ring_blames_only_the_nearest_spanning_notch():
    # Ring at 492 Hz: 400 Hz (0.30 oct) and 560 Hz (0.19 oct) both span it; only 560 is blamed.
    fixes = [_notch_n(1, 400, gain_db=-2.5), _notch_n(2, 560, gain_db=-2.5),
             _notch_n(3, 1500, gain_db=-2.5)]
    np_b = {float(h): {'level_rel_db': -20.0, 'prom_db': 8.0} for h in (400, 560, 1500)}
    np_a = {float(h): {'level_rel_db': -22.0, 'prom_db': 8.0} for h in (400, 560, 1500)}
    before = _measure(resonances=[], probe={492.0: {'level_rel_db': -30.0, 'prom_db': 6.0}},
                      notch_probe=np_b)
    after = _measure(resonances=[[492, 14.6]], probe={492.0: {'level_rel_db': -28.0, 'prom_db': 14.6}},
                     notch_probe=np_a)
    res = judge_stem(before, after, fixes)
    assert res['keep'] == ['notch']
    (d,) = res['drop']
    assert d['id'] == 'S:notch:2' and d['hz'] == 560.0 and '492' in d['reason_en']


def test_harm_ring_still_blames_a_spanning_bell_as_a_family():
    fixes = [_fix('bell', 'tone', hz=2500, gain_db=1.5, q=0.7), _notch_n(1, 2000, gain_db=-2.5)]
    res = _ring_case(fixes, before_prom=6.0)
    fams = sorted(d['family'] for d in res['drop'])
    assert fams == ['notch', 'tone']
    assert [d.get('id') for d in res['drop'] if d['family'] == 'tone'] == [None]


def test_judge_version_is_v5():
    from mastering_lab.premaster_judge import JUDGE_VERSION
    assert JUDGE_VERSION == 'judge-v5'


def test_mix_reasons_come_in_french_too():
    # Final review I4: the ALBUM page shows why the whole-mix check said no, in both languages.
    warn = {'code': 'resonance', 'severity': 'warn', 'freq_hz': 2100.0}
    res = _mix_judge(_clar(6.0), _clar(6.0 - MARGIN - 0.5), [], [warn], before_peak=-6.0, after_peak=-2.0)
    assert len(res['reasons_fr']) == len(res['reasons']) == 3
    assert res['reasons_fr'][0].startswith('auto : la clarté de la voix a baissé de')
    assert res['reasons_fr'][1] == 'nouvelle alerte de spectre : resonance à 2100 Hz'
    assert res['reasons_fr'][2].startswith('la crête a monté de 4.0 dB')
    assert _mix_judge(_clar(6), _clar(6))['reasons_fr'] == []
