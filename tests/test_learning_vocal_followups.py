from pathlib import Path

from mastering_lab.album_stem_pipeline import can_reuse_master, master_stem_folder
from mastering_lab.learning_check import apply_ratings, check_song
from mastering_lab.learning_simulate import DEFAULT_SETTINGS as S

from test_learning_check import GOOD, make_library, make_row
from test_learning_stem_prints import _copy_master, _fixed_configs, _make_stems


def test_vox_is_vocal():
    from mastering_lab.stem_inspector import classify_stem
    assert classify_stem(Path('Vox.wav')) == 'vocals'


def test_old_no_vocal_stem_verdict_is_instrumental_pass(tmp_path):
    out = check_song(make_row(tmp_path, prints=False, status='no_vocal_stem'), make_library(), S, GOOD)
    car = out['rows']['car']
    assert car['state'] == 'pass'
    assert 'instrumental' in car['reasons']
    assert car['vocal_db'] is None
    assert out['status'] == 'pass'


def test_instrumental_still_fails_on_harsh(tmp_path):
    out = check_song(make_row(tmp_path, prints=False, status='no_vocal_stem', extra_3k=0.1),
                     make_library(), S, GOOD)
    assert out['rows']['car']['state'] == 'fail'
    assert 'instrumental' in out['rows']['car']['reasons']


def test_a_cappella_passes(tmp_path):
    out = check_song(make_row(tmp_path, prints=False, status='all_vocal'), make_library(), S, GOOD)
    assert 'a_cappella' in out['rows']['car']['reasons']
    assert out['rows']['car']['state'] == 'pass'
    assert out['status'] == 'pass'


def test_print_failed_blocks_verdict_until_skipped(tmp_path):
    row = make_row(tmp_path, prints=False, status='print_failed')
    row['result']['album_vocal_print_error'] = 'disk full'
    v = check_song(row, make_library(), S, GOOD)
    car = v['rows']['car']
    assert car['state'] == 'no_vocal'
    assert car['reasons'][0] == 'print_failed'
    assert car['print_error'] == 'disk full'
    assert v['status'] == 'incomplete'
    skipped = apply_ratings(v, {'headphones': 5, 'earbuds': 5}, S, vocal_skipped=True)
    assert skipped['status'] == 'pass'
    assert 'vocal_skipped' in skipped['rows']['car']['reasons']
    assert 'print_failed' not in skipped['rows']['car']['reasons']
    assert apply_ratings(v, {'headphones': 5, 'earbuds': 5}, S)['status'] == 'incomplete'


def _picky_run(tmp_path, fail_when):
    from mastering_lab.stem_mixer import render_mix
    folder = tmp_path / 'song'
    _make_stems(folder, [('lead_vocal', 260), ('guitar', 440)])
    calls = []

    def picky(f, config, out, **kw):
        if any(t.get('mute') for t in config['tracks']):
            calls.append(1)
            if fail_when(len(calls)):
                raise RuntimeError('print boom')
        return render_mix(f, config, out, **kw)

    r = master_stem_folder(folder, tmp_path / 'out', render_mix_fn=picky, master_fn=_copy_master,
                           ai_decider=_fixed_configs, selection_fn=lambda c: ('balanced', {}))
    return folder, r, calls


def test_pipeline_retries_prints_then_stores_print_failed(tmp_path):
    folder, r, calls = _picky_run(tmp_path, lambda n: True)
    assert r['album_vocal_status'] == 'print_failed'
    assert 'print boom' in r['album_vocal_print_error']
    assert r['album_vocal_print'] is None and r['album_rest_print'] is None
    assert len(calls) >= 2
    row = {'kind': 'stems', 'path': str(folder), 'status': 'qc_pass', 'result': r}
    assert can_reuse_master(row) is True


def test_pipeline_second_print_attempt_can_succeed(tmp_path):
    _, r, calls = _picky_run(tmp_path, lambda n: n == 1)
    assert r['album_vocal_status'] == 'ok'
    assert len(calls) >= 2
