from mastering_lab import learning_state
from mastering_lab.learning_state import (
    mark_spectrum_seen, next_step, ready_summary, set_vocal_skipped, song_status, spectrum_seen,
    store_check, vocal_skipped)
from mastering_lab.release_report import store_report
from mastering_lab.release_rules import release_settings
from tests.test_learning_state import _lib, _proj, _rated, _row, _state, _verdict

H = {'A': 'hA'}
KEY = 'k'


def _clean(h='hA', **kw):
    r = {'master_hash': h, 'key': KEY, 'rules': [], 'spectrum': [], 'proposals': [], 'png': None, 'error': None}
    r.update(kw)
    return r


def _passing(report=None, row=None, key=KEY):
    s = _state(); _rated(s); store_check(s, 'A', _verdict('hA'))
    if report is not None:
        store_report(s, 'A', report)
    return next_step(_lib(), _proj(row or _row()), s, analyzing=None, hashes=H, report_key=key), s


def _rule(code, severity):
    return {'code': code, 'severity': severity, 'fr': f'{code} fr', 'en': f'{code} en'}


def test_order_print_failed_before_rating(monkeypatch):
    s = _state(); store_check(s, 'A', _verdict('hA', 'incomplete', car=['print_failed'], car_state='no_vocal'))
    s['checks']['A']['rows']['car']['print_error'] = 'FFmpeg missing'
    step = next_step(_lib(), _proj(_row()), s, analyzing=None, hashes=H)
    assert (step.code, step.action, step.track) == ('print_failed', 'print_failed', 'A')
    assert "Couldn't prepare Song 1's vocal check: FFmpeg missing." == step.en


def test_skip_moves_past_print_failed():
    s = _state(); _rated(s)
    store_check(s, 'A', _verdict('hA', 'pass', car=['print_failed'], car_state='pass'))
    assert next_step(_lib(), _proj(_row()), s, analyzing=None, hashes=H).code == 'print_failed'
    set_vocal_skipped(s, 'A', True)
    assert vocal_skipped(s, 'A')
    assert next_step(_lib(), _proj(_row()), s, analyzing=None, hashes=H).code == 'done'
    set_vocal_skipped(s, 'A', False)
    assert not vocal_skipped(s, 'A')


def test_release_checking_then_ready():
    step, s = _passing()
    assert (step.code, step.action) == ('release_checking', None)
    assert 'Song 1' in step.en and 'keep working' in step.en
    store_report(s, 'A', _clean())
    step = next_step(_lib(), _proj(_row()), s, analyzing=None, hashes=H, report_key=KEY)
    assert step.code == 'done' and 'ready to upload' in step.en
    assert next_step(_lib(), _proj(_row()), s, analyzing=None, hashes=H, report_key='other').code == 'release_checking'


def test_release_blocked_peak_text_no_produce_loop(monkeypatch):
    monkeypatch.setattr(learning_state, 'load_installed', lambda: ['FabFilter Pro-L 2'])
    step, _ = _passing(_clean(rules=[_rule('true_peak', 'block')]))
    assert (step.code, step.action, step.track) == ('release_blocked', 'go_album', 'A')
    assert 'retry' in step.en and 'Pro-L 2' in step.en and step.action != 'reproduce'
    monkeypatch.setattr(learning_state, 'load_installed', lambda: None)
    step, _ = _passing(_clean(rules=[_rule('clipping', 'block')]))
    assert 'retry' in step.en and 'Pro-L 2' not in step.en


def test_release_blocked_loudness_and_other_rules():
    row = _row(); row['status'] = 'needs_review'; row['result'] = {'file': 'A.wav', 'output_lufs': -25.0,
                                                                    'output_true_peak_dbtp': -3.0}
    step, _ = _passing(_clean(), row=row)
    assert step.code == 'release_blocked' and '-25.0 LUFS' in step.en and 'raise the quietest groups' in step.en
    assert step.action == 'go_album' and 'Produce it again on the ALBUM tab.' not in step.en
    step, _ = _passing(_clean(rules=[_rule('silent', 'block')]))
    assert step.en == 'Song 1: silent en Produce it again on the ALBUM tab.'


def test_v030_needs_review_loudness_only_reaches_ready():
    row = _row(status='needs_review')
    row['result'] = {'file': 'A.wav', 'output_lufs': -15.2, 'output_true_peak_dbtp': -1.0,
                     'output_sample_peak_dbfs': -1.2}
    step, _ = _passing(_clean(), row=row)
    assert step.code == 'done'


def test_review_spectrum_once_per_master():
    finding = {'code': 'resonance', 'severity': 'warn', 'fr': 'Une fréquence résonne.',
               'en': 'A tone rings at 3.2 kHz.', 'suggestion': {'fr': 'Utilise Pro-Q 4', 'en': 'Use Pro-Q 4'}}
    step, s = _passing(_clean(spectrum=[finding]))
    assert (step.code, step.action, step.track) == ('review_spectrum', 'review_spectrum', 'A')
    assert 'A tone rings' in step.en and 'Use Pro-Q 4' in step.en
    mark_spectrum_seen(s, 'hA')
    assert spectrum_seen(s, 'hA') and not spectrum_seen(s, 'hB')
    assert next_step(_lib(), _proj(_row()), s, analyzing=None, hashes=H, report_key=KEY).code == 'done'


def test_spectrum_block_finding_blocks():
    step, _ = _passing(_clean(spectrum=[{'code': 'x', 'severity': 'block', 'fr': 'f', 'en': 'bad tone.'}]))
    assert step.code == 'release_blocked' and 'bad tone.' in step.en


def test_report_error_is_a_step():
    step, _ = _passing(_clean(error='FFmpeg missing'))
    assert (step.code, step.action) == ('release_error', 'check_again')
    assert 'FFmpeg missing' in step.en and step.en.endswith('Check again.')
    assert 'Produce it again' not in step.en and 'Vérifie à nouveau' in step.fr


def test_not_measured_block_is_check_again():
    step, _ = _passing(_clean(rules=[_rule('not_measured', 'block'), _rule('format', 'block')]))
    assert (step.code, step.action) == ('release_blocked', 'check_again')
    assert 'Check again.' in step.en


def test_failed_reports_are_never_persisted(tmp_path):
    from mastering_lab.learning_state import load_state, save_state
    s = _state()
    store_report(s, 'err', _clean(error='boom'))
    store_report(s, 'nm', _clean(rules=[_rule('not_measured', 'block')]))
    store_report(s, 'ok', _clean())
    save_state(tmp_path, s)
    assert set(load_state(tmp_path)['release']) == {'ok'}
    assert 'err' in s['release']  # still in memory for this session


def test_blocked_step_uses_user_release_thresholds():
    row = _row(status='needs_review')
    row['result'] = {'file': 'A.wav', 'output_lufs': -15.2, 'output_true_peak_dbtp': -3.0}
    release = {**release_settings({}), 'accept_lufs_min': -14.5}
    step, _ = _passing(_clean(), row=row)
    assert step.code == 'done'
    s = _state(); _rated(s); store_check(s, 'A', _verdict('hA')); store_report(s, 'A', _clean())
    step = next_step(_lib(), _proj(row), s, analyzing=None, hashes=H, report_key=KEY, release=release)
    assert step.code == 'release_blocked'
    assert song_status(row, 'hA', _verdict('hA'), report=_clean(), release=release) == 'release_blocked'
    assert 'loudness' in learning_state.blocked_reasons(_proj(row), s, H, KEY, release)['A'][1]


def test_without_report_key_old_behaviour():
    step, _ = _passing(key=None)
    assert step.code == 'done'


def test_song_status_release_values():
    row, v = _row(), _verdict('hA')
    assert song_status(row, 'hA', v, report=None) == 'checking'
    assert song_status(row, 'hA', v, report=_clean()) == 'ready'
    assert song_status(row, 'hA', v, report=_clean(rules=[_rule('true_peak', 'block')])) == 'release_blocked'
    pf = _verdict('hA', 'incomplete', car=['print_failed'], car_state='no_vocal')
    assert song_status(row, 'hA', pf) == 'print_failed'
    assert song_status(row, 'hA', pf, vocal_skipped=True) == 'not_rated'


def test_ready_summary():
    project = _proj(*(_row(p, title=p) for p in 'ABCD'))
    statuses = {'A': 'ready', 'B': 'release_blocked', 'C': 'ready', 'D': 'ready'}
    assert ready_summary(project, statuses, {'B': ('true peak trop haut', 'true peak too high')}) == (
        'Prêtes à envoyer : 3 sur 4 · Chanson 2 : true peak trop haut',
        'Ready to upload: 3 of 4 · Song 2: true peak too high')
    fr, en = ready_summary(project, {p: 'ready' for p in 'ABCD'}, {})
    assert en == 'Ready to upload: 4 of 4' and fr != en


def test_all_new_steps_bilingual():
    steps = []
    s = _state(); store_check(s, 'A', _verdict('hA', 'incomplete', car=['print_failed'], car_state='no_vocal'))
    steps.append(next_step(_lib(), _proj(_row()), s, analyzing=None, hashes=H))
    steps.append(_passing()[0])
    steps.append(_passing(_clean(rules=[_rule('true_peak', 'block')]))[0])
    steps.append(_passing(_clean(rules=[_rule('silent', 'block')]))[0])
    steps.append(_passing(_clean(error='boom'))[0])
    steps.append(_passing(_clean(spectrum=[{'code': 'r', 'severity': 'warn', 'fr': 'fr x.', 'en': 'en x.'}]))[0])
    steps.append(_passing(_clean())[0])
    for step in steps:
        assert step.fr.strip() and step.en.strip() and step.fr != step.en, step.code
    assert [x.code for x in steps] == ['print_failed', 'release_checking', 'release_blocked',
                                       'release_blocked', 'release_error', 'review_spectrum', 'done']


def _v030_verdict(reason, status='incomplete'):
    v = _verdict('hA', status, car=[reason], car_state='no_vocal')
    return v


def test_v030_no_vocal_stem_verdict_reads_as_instrumental():
    for legacy, new in (('no_vocal_stem', 'instrumental'), ('all_vocal', 'a_cappella')):
        s = _state(); _rated(s); store_check(s, 'A', _v030_verdict(legacy))
        verdict = learning_state.check_for(s, 'A', 'hA')
        assert verdict['rows']['car']['reasons'] == [new]
        assert verdict['rows']['car']['state'] == 'pass' and verdict['status'] == 'pass'
        assert song_status(_row(), 'hA', verdict) == 'pass'
        step = next_step(_lib(), _proj(_row()), s, analyzing=None, hashes=H)
        assert step.code == 'done'  # no fix_mix / hear_car loop
        assert song_status(_row(), 'hA', verdict, report=_clean()) == 'ready'


def test_v030_verdict_still_waits_for_ratings():
    s = _state(); store_check(s, 'A', _v030_verdict('no_vocal_stem', status='incomplete'))
    s['checks']['A']['rows']['earbuds'] = {'state': 'unrated', 'stars': None}
    assert next_step(_lib(), _proj(_row()), s, analyzing=None, hashes=H).code == 'play_rate'


def test_apply_ratings_maps_legacy_reasons():
    from mastering_lab.learning_check import apply_ratings
    from mastering_lab.learning_simulate import DEFAULT_SETTINGS
    out = apply_ratings(_v030_verdict('no_vocal_stem'), {'headphones': 5, 'earbuds': 5}, DEFAULT_SETTINGS)
    assert out['rows']['car']['reasons'] == ['instrumental'] and out['status'] == 'pass'


def test_review_spectrum_text_names_only_the_picture_button():
    rep = _clean(spectrum=[{'code': 'hum', 'severity': 'warn', 'fr': 'f', 'en': 'A hum.', 'suggestion': {'fr': 'x', 'en': 'a filter'}}])
    step, _ = _passing(rep)
    assert step.code == 'review_spectrum' and '▶' not in step.en and '▶' not in step.fr
    assert 'Show the picture' in step.en


def test_premaster_record_round_trips_with_verdict(tmp_path):
    import pytest
    from mastering_lab.learning_state import (load_state, premaster_record, save_state,
                                              set_premaster_verdict, store_premaster_record)
    report = {'enabled': True, 'mode': 'full', 'before_wav': 'b.wav', 'after_wav': 'a.wav',
              'hermes': {'mode': 'hermes'}, 'stems': {'Bass': {'hermes_reasons': {'x': '<i>why</i>'}}}}
    s = load_state(tmp_path)
    store_premaster_record(s, 'A', 'hA', report)
    assert report['before_wav'] == 'b.wav'  # the result itself is not touched
    rec = premaster_record(s, 'A', 'hA')
    assert rec['owner_verdict'] is None and 'before_wav' not in rec and 'after_wav' not in rec
    assert premaster_record(s, 'A', 'other') is None
    set_premaster_verdict(s, 'A', 'hA', 'after')
    with pytest.raises(ValueError):
        set_premaster_verdict(s, 'A', 'hA', 'louder')
    save_state(tmp_path, s)
    back = premaster_record(load_state(tmp_path), 'A', 'hA')
    assert back['owner_verdict'] == 'after'
    assert back['stems']['Bass']['hermes_reasons']['x'] == '<i>why</i>'
    assert back['mode'] == 'full'


def test_premaster_records_kept_per_master_hash(tmp_path):
    from mastering_lab.learning_state import (load_state, premaster_record, save_state,
                                              set_premaster_verdict, store_premaster_record)
    s = load_state(tmp_path)
    store_premaster_record(s, 'A', 'h1', {'enabled': True, 'mode': 'full'})
    set_premaster_verdict(s, 'A', 'h1', 'before')
    store_premaster_record(s, 'A', 'h2', {'enabled': True, 'mode': 'safe_subset'})  # re-produced
    set_premaster_verdict(s, 'A', 'h2', 'same')
    assert set_premaster_verdict(s, 'A', 'h3', 'after') is False
    save_state(tmp_path, s)
    back = load_state(tmp_path)
    assert premaster_record(back, 'A', 'h1')['owner_verdict'] == 'before'
    assert premaster_record(back, 'A', 'h1')['mode'] == 'full'
    assert premaster_record(back, 'A', 'h2')['owner_verdict'] == 'same'
    assert premaster_record(back, 'A', 'h2')['mode'] == 'safe_subset'
    assert premaster_record(back, 'A', 'h3') is None
