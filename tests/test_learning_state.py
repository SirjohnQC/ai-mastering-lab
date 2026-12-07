import json

import pytest

from mastering_lab.learning_state import (
    NextStep, check_for, load_state, next_step, ratings_for, save_state,
    set_rating, state_path, store_check)


_EMPTY = {'schema': 1, 'ratings': {}, 'checks': {}, 'release': {}, 'vocal_skipped': {}, 'spectrum_seen': {}}


def test_state_roundtrip_and_default(tmp_path):
    assert load_state(tmp_path) == _EMPTY
    s = load_state(tmp_path)
    set_rating(s, 'A', 'h1', 'earbuds', 3)
    save_state(tmp_path, s)
    assert state_path(tmp_path).is_file()
    assert not list(state_path(tmp_path).parent.glob('*.tmp'))
    assert load_state(tmp_path) == s
    state_path(tmp_path).write_text('{broken', encoding='utf-8')
    assert load_state(tmp_path) == _EMPTY


def test_rating_survives_identical_rerender_and_resets_on_change():
    s = {'schema': 1, 'ratings': {}, 'checks': {}}
    set_rating(s, 'A', 'h1', 'earbuds', 5)
    assert ratings_for(s, 'A', 'h1')['earbuds'] == 5
    assert ratings_for(s, 'A', 'h2') == {'headphones': None, 'earbuds': None}
    set_rating(s, 'A', 'h2', 'headphones', 4)
    assert ratings_for(s, 'A', 'h2') == {'headphones': 4, 'earbuds': None}


@pytest.mark.parametrize('stars', [0, 6, -1])
def test_rating_bounds(stars):
    with pytest.raises(ValueError):
        set_rating({'schema': 1, 'ratings': {}, 'checks': {}}, 'A', 'h', 'earbuds', stars)


def test_check_stale_is_none():
    s = {'schema': 1, 'ratings': {}, 'checks': {}}
    v = {'master_hash': 'h1', 'status': 'pass', 'rows': {}}
    store_check(s, 'A', v)
    assert check_for(s, 'A', 'h1') == v
    assert check_for(s, 'A', 'h2') is None
    assert check_for(s, 'B', 'h1') is None


def _lib(n=5, analyzed=5, targets=('t',)):
    entries = [{'path': f'r{i}', 'title': f'r{i}', 'analysis': {} if i < analyzed else None, 'error': None}
               for i in range(n)]
    return {'schema': 2, 'entries': entries, 'album_targets': list(targets)}


def _proj(*rows):
    return {'tracks': [dict(r) for r in rows]}


def _row(path='A', status='qc_pass', title='Song A'):
    return {'path': path, 'title': title, 'kind': 'stems', 'status': status, 'result': {'file': path + '.wav'}}


def _verdict(h, status='pass', car=(), mono=(), car_state=None):
    car_state = car_state or ('fail' if any(r not in ('reproduce', 'no_stems', 'no_vocal_stem', 'no_references') for r in car) else 'pass')
    return {'master_hash': h, 'status': status, 'rows': {
        'headphones': {'state': 'pass', 'stars': 5}, 'earbuds': {'state': 'pass', 'stars': 5},
        'car': {'state': car_state, 'reasons': list(car)},
        'mono': {'state': 'fail' if mono else 'pass', 'reasons': list(mono)},
        'phone': {'state': 'note', 'notes': []}, 'earbuds_sim': {'state': 'note', 'notes': []}}}


def _state(**kw):
    s = {'schema': 1, 'ratings': {}, 'checks': {}}
    s.update(kw)
    return s


def _rated(s, path='A', h='hA', hp=5, eb=5):
    if hp:
        set_rating(s, path, h, 'headphones', hp)
    if eb:
        set_rating(s, path, h, 'earbuds', eb)


def _walk():
    """Yield (expected_code, expected_action, NextStep) for states 1..10."""
    out = []
    out.append(('add_songs', 'add_songs', next_step({'entries': [], 'album_targets': []}, _proj(), _state(), analyzing=None, hashes={})))
    out.append(('analyzing', None, next_step(_lib(), _proj(), _state(), analyzing=(1, 5), hashes={})))
    out.append(('add_songs', 'add_songs', next_step(_lib(n=2, analyzed=0), _proj(), _state(), analyzing=None, hashes={})))
    out.append(('tick_targets', 'tick_targets', next_step(_lib(targets=()), _proj(_row()), _state(), analyzing=None, hashes={})))
    out.append(('go_album', 'go_album', next_step(_lib(), _proj(_row(status='waiting')), _state(), analyzing=None, hashes={'A': 'hA'})))
    out.append(('run_check', 'run_check', next_step(_lib(), _proj(_row()), _state(), analyzing=None, hashes={'A': 'hA'})))
    s = _state(); store_check(s, 'A', _verdict('hA', 'incomplete', car=['reproduce'], car_state='no_vocal'))
    out.append(('reproduce', 'reproduce', next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'})))
    s = _state(); store_check(s, 'A', _verdict('hA', 'incomplete', car=['no_stems'], car_state='no_vocal'))
    out.append(('add_stems', 'add_stems', next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'})))
    s = _state(); set_rating(s, 'A', 'hA', 'headphones', 5); store_check(s, 'A', _verdict('hA', 'incomplete'))
    out.append(('play_rate', 'play_rate', next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'})))
    s = _state(); _rated(s); store_check(s, 'A', _verdict('hA', 'not_yet', car=['harsh']))
    out.append(('hear_car', 'hear_car', next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'})))
    s = _state(); _rated(s); store_check(s, 'A', _verdict('hA', 'not_yet', mono=['mono_phase']))
    out.append(('fix_mix', 'go_album', next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'})))
    s = _state(); _rated(s); store_check(s, 'A', _verdict('hA', 'pass'))
    out.append(('done', 'go_album', next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'})))
    return out


def test_next_step_order():
    for code, action, step in _walk():
        assert isinstance(step, NextStep)
        assert (step.code, step.action) == (code, action)


def test_next_step_texts_are_bilingual():
    for _, _, step in _walk():
        assert step.fr.strip() and step.en.strip()
        assert step.fr != step.en


def test_analyzing_shows_counts():
    step = next_step(_lib(n=5, analyzed=2), _proj(), _state(), analyzing=(1, 5), hashes={})
    assert '2 of 5' in step.en and '2 sur 5' in step.fr


def test_skipped_targets_step_is_dropped():
    step = next_step(_lib(targets=()), _proj(_row(status='waiting')), _state(targets_skipped=True),
                     analyzing=None, hashes={})
    assert step.code == 'go_album'


def test_no_tracks_means_go_album():
    step = next_step(_lib(), _proj(), _state(), analyzing=None, hashes={})
    assert step.code == 'go_album' and step.track is None


def test_missing_master_hash_asks_reproduce():
    # No hash for a produced track means its master file is gone: checking can't help.
    step = next_step(_lib(), _proj(_row()), _state(), analyzing=None, hashes={})
    assert (step.code, step.action, step.track) == ('reproduce', 'reproduce', 'A')
    assert 'Song A' in step.en and 'Song A' in step.fr and step.fr != step.en
    s = _state(); store_check(s, 'A', _verdict('', 'incomplete', car=['reproduce'], car_state='no_vocal'))
    assert next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={}).code == 'reproduce'


def test_play_rate_names_song_and_earbuds_first():
    s = _state(); store_check(s, 'A', _verdict('hA', 'incomplete'))
    step = next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'})
    assert 'Song A' in step.en and 'earbuds' in step.en and step.track == 'A'
    _rated(s, eb=5, hp=0)
    step = next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'})
    assert 'headphones' in step.en


def test_not_yet_names_song_and_first_failing_reason():
    s = _state(); _rated(s)
    store_check(s, 'A', _verdict('hA', 'not_yet', car=['harsh', 'bass_swell']))
    step = next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'})
    assert 'Song A' in step.en and 'harsh upper mids' in step.en
    assert 'Fixing comes with Hermes later; for now adjust the mix and run the check again.' in step.en


def test_done_uses_real_count():
    s = _state()
    for p in ('A', 'B', 'C'):
        _rated(s, p, 'h' + p); store_check(s, p, _verdict('h' + p))
    step = next_step(_lib(), _proj(_row('A'), _row('B'), _row('C')), s, analyzing=None,
                     hashes={'A': 'hA', 'B': 'hB', 'C': 'hC'})
    assert step.en == 'All 3 songs are ready to upload. Next: Check & export on the ALBUM tab.'


def test_out_of_date_fingerprint_asks_run_check():
    s = _state(); _rated(s)
    v = _verdict('hA'); v['fingerprint'] = 'f1'
    store_check(s, 'A', v)
    assert check_for(s, 'A', 'hA', 'f1') == v
    assert check_for(s, 'A', 'hA', 'f2') is None
    assert check_for(s, 'A', 'hA') == v  # no fingerprint given: only the master is compared
    step = next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'}, fingerprint='f2')
    assert (step.code, step.action, step.track) == ('run_check', 'run_check', 'A')
    assert next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hA'},
                     fingerprint='f1').code == 'done'


def test_needs_review_master_counts_as_produced():
    rows = (_row('A'), _row('B', status='needs_review', title='Song B'))
    hashes = {'A': 'hA', 'B': 'hB'}
    step = next_step(_lib(), _proj(*rows), _state(), analyzing=None, hashes=hashes)
    assert (step.code, step.track) == ('run_check', 'A')  # not "Produce the album first"
    s = _state()
    for p in ('A', 'B'):
        _rated(s, p, 'h' + p); store_check(s, p, _verdict('h' + p))
    assert next_step(_lib(), _proj(*rows), s, analyzing=None, hashes=hashes).code == 'done'
    # a needs_review song whose master is gone is produced again, like any other
    step = next_step(_lib(), _proj(*rows), s, analyzing=None, hashes={'A': 'hA'})
    assert (step.code, step.track) == ('reproduce', 'B')


def test_song_status_is_honest():
    from mastering_lab.learning_state import song_status
    row = _row()
    assert song_status(_row(status='waiting'), None, None) == 'unproduced'
    assert song_status(row, None, None) == 'reproduce'
    assert song_status(row, 'hA', None) == 'unchecked'
    assert song_status(row, 'hA', _verdict('hA', 'pass')) == 'pass'  # no report passed: pre-release caller
    assert song_status(row, 'hA', _verdict('hA', 'pass'), report=None) == 'checking'
    assert song_status(row, 'hA', _verdict('hA', 'pass'), report={'rules': [], 'spectrum': []}) == 'ready'
    assert song_status(row, 'hA', _verdict('hA', 'not_yet', car=['harsh'])) == 'not_yet'
    for code in ('reproduce', 'no_stems'):
        assert song_status(row, 'hA', _verdict('hA', 'incomplete', car=[code], car_state='no_vocal')) == code
    assert song_status(row, 'hA', _verdict('hA', 'incomplete')) == 'not_rated'
