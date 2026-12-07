import numpy as np
import pytest
import soundfile as sf

from mastering_lab.learning_check import (REASON_TEXT, apply_ratings, check_song, master_envelope,
                                         processed_prints)
from mastering_lab.learning_measure import measure_systems
from mastering_lab.learning_simulate import DEFAULT_SETTINGS as S

RATE = 22050
SECONDS = 6


def pink(seconds, seed=0, channels=1):
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    spec = np.fft.rfft(rng.standard_normal((n, channels)), axis=0)
    f = np.fft.rfftfreq(n, 1 / RATE)
    f[0] = 1
    x = np.fft.irfft(spec / np.sqrt(f)[:, None], n=n, axis=0)
    return x / np.abs(x).max() * 0.3


def vocal(seconds, seed=1):
    from scipy.signal import butter, sosfilt
    rng = np.random.default_rng(seed)
    n = int(seconds * RATE)
    x = sosfilt(butter(4, [1500, 3000], 'bandpass', fs=RATE, output='sos'), rng.standard_normal(n))
    x = x * (np.floor(np.arange(n) / (0.8 * RATE)) % 2 == 0)
    return (x / np.abs(x).max() * 0.1)[:, None]


def stereo(x):
    return np.repeat(x, 2, axis=1).astype(np.float32)


def write(path, audio):
    sf.write(str(path), audio, RATE, subtype='FLOAT')
    return str(path)


def make_row(tmp_path, rest_gain=0.5, kind='stems', prints=True, status='ok', extra_3k=0.0):
    rest = stereo(pink(SECONDS, 3)) * rest_gain
    voc = stereo(vocal(SECONDS))
    if extra_3k:
        t = np.arange(len(rest)) / RATE
        rest = rest + stereo((extra_3k * np.sin(2 * np.pi * 3000 * t))[:, None])
    premix = rest + voc
    master = premix * 2
    dip = slice(int(2 * RATE), int(2.5 * RATE))
    master[dip] *= 0.5
    result = {'file': write(tmp_path / 'master.wav', master),
              'album_premix': write(tmp_path / 'premix.wav', premix)}
    if kind == 'stems':
        if status:
            result['album_vocal_status'] = status
        if prints:
            result['album_vocal_print'] = write(tmp_path / 'vocal.wav', voc)
            result['album_rest_print'] = write(tmp_path / 'rest.wav', rest)
    return {'kind': kind, 'title': 't', 'result': result}


def make_library(highpass=None):
    from scipy.signal import butter, sosfilt
    entries = []
    for i, gain in enumerate((0.9, 1.0, 1.1)):
        rest = pink(SECONDS, 10 + i) * gain * 0.5
        if highpass:
            rest = sosfilt(butter(4, highpass, 'highpass', fs=RATE, output='sos'), rest, axis=0)
        ref = stereo(rest) + stereo(vocal(SECONDS, 20 + i))
        entries.append({'path': f'ref{i}.wav', 'analysis': measure_systems(ref, RATE, S)})
    return {'schema': 2, 'entries': entries, 'album_targets': []}


GOOD = {'headphones': 5, 'earbuds': 4}


def test_envelope_recovers_master_gain(tmp_path):
    row = make_row(tmp_path)
    premix = sf.read(row['result']['album_premix'], dtype='float32')[0]
    master = sf.read(row['result']['file'], dtype='float32')[0]
    env = master_envelope(premix, master, RATE)
    assert len(env) == len(premix)
    assert env[int(0.5 * RATE)] == pytest.approx(2, rel=0.05)
    assert env[int(2.25 * RATE)] == pytest.approx(1, rel=0.05)


def test_envelope_pads_when_master_is_shorter():
    premix = np.full((RATE * 2, 2), 0.1, dtype=np.float32)
    env = master_envelope(premix, premix[:RATE] * 3, RATE)
    assert len(env) == len(premix)
    assert env[-1] == pytest.approx(3, rel=0.05)


def test_processed_prints_absent_is_none(tmp_path):
    assert processed_prints(make_row(tmp_path, prints=False)['result']) is None


def test_clear_song_with_ratings_passes(tmp_path):
    out = check_song(make_row(tmp_path), make_library(), S, GOOD)
    assert out['rows']['car']['reasons'] == []
    assert out['rows']['mono']['state'] == 'pass'
    assert out['status'] == 'pass'
    assert len(out['master_hash']) == 64


def test_buried_vocal_fails_car(tmp_path):
    out = check_song(make_row(tmp_path, rest_gain=1.6), make_library(), S, GOOD)
    assert out['rows']['car']['state'] == 'fail'
    assert 'vocal_buried' in out['rows']['car']['reasons']
    assert out['status'] == 'not_yet'


def test_harsher_than_library_trips_safety_net(tmp_path):
    out = check_song(make_row(tmp_path, extra_3k=0.1), make_library(), S, GOOD)
    car = out['rows']['car']
    assert 'harsh_beyond_library' in car['reasons'] and 'harsh' in car['reasons']
    assert car['harsh_delta_db'] > S['margins']['harsh_db']


def test_unrated_is_incomplete(tmp_path):
    out = check_song(make_row(tmp_path), make_library(), S, {'headphones': 5, 'earbuds': None})
    assert out['status'] == 'incomplete'
    assert out['rows']['earbuds']['state'] == 'unrated'
    assert out['rows']['headphones'] == {'state': 'pass', 'stars': 5}


def test_low_rating_fails(tmp_path):
    out = check_song(make_row(tmp_path), make_library(), S, {'headphones': 3, 'earbuds': 4})
    assert out['rows']['headphones']['state'] == 'fail'
    assert out['status'] == 'not_yet'


def test_stereo_track_has_no_verdict(tmp_path):
    out = check_song(make_row(tmp_path, kind='stereo'), make_library(), S, GOOD)
    assert out['rows']['car']['state'] == 'no_vocal'
    assert out['rows']['car']['vocal_db'] is None
    assert 'no_stems' in out['rows']['car']['reasons']
    assert out['rows']['car']['harsh_delta_db'] is not None
    assert out['status'] == 'incomplete'


def test_old_result_without_prints_asks_reproduce(tmp_path):
    out = check_song(make_row(tmp_path, prints=False, status=None), make_library(), S, GOOD)
    assert out['rows']['car']['state'] == 'no_vocal'
    assert 'reproduce' in out['rows']['car']['reasons']
    assert out['status'] == 'incomplete'


def test_no_vocal_stem_status(tmp_path):
    out = check_song(make_row(tmp_path, prints=False, status='no_vocal_stem'), make_library(), S, GOOD)
    assert 'no_vocal_stem' in out['rows']['car']['reasons']


def test_empty_library_is_incomplete_with_reason(tmp_path):
    lib = {'schema': 2, 'entries': [], 'album_targets': []}
    out = check_song(make_row(tmp_path), lib, S, GOOD)
    car = out['rows']['car']
    assert car['harsh_delta_db'] is None and car['bass_delta_db'] is None
    assert 'no_references' in car['reasons']
    assert out['status'] == 'incomplete'


def test_silent_vocal_print_fails_car(tmp_path):
    row = make_row(tmp_path)
    sf.write(row['result']['album_vocal_print'], np.zeros((SECONDS * RATE, 2), dtype=np.float32), RATE)
    out = check_song(row, make_library(), S, GOOD)
    assert out['rows']['car']['state'] == 'fail'
    assert 'vocal_silent' in out['rows']['car']['reasons']


def test_out_of_phase_master_fails_mono(tmp_path):
    row = make_row(tmp_path)
    audio, _ = sf.read(row['result']['file'], dtype='float32')
    audio[:, 1] *= -1
    sf.write(row['result']['file'], audio, RATE, subtype='FLOAT')
    out = check_song(row, make_library(), S, GOOD)
    assert out['rows']['mono']['state'] == 'fail'
    assert 'mono_phase' in out['rows']['mono']['reasons']


def test_every_reason_has_text(tmp_path):
    codes = {'vocal_buried', 'harsh', 'bass_swell', 'harsh_beyond_library', 'bass_beyond_library',
             'mono_phase', 'mono_loss', 'mono_vocal_drop', 'no_stems', 'no_vocal_stem', 'reproduce',
             'no_references', 'vocal_silent', 'thin_bass', 'earbuds_harsh'}
    assert codes <= set(REASON_TEXT)
    for fr, en in REASON_TEXT.values():
        assert fr.strip() and en.strip()
    rows = [make_row(tmp_path, rest_gain=1.6, extra_3k=0.1), make_row(tmp_path, kind='stereo'),
            make_row(tmp_path, prints=False, status=None)]
    for row in rows:
        out = check_song(row, make_library(), S, GOOD)['rows']
        for key in ('car', 'mono'):
            assert set(out[key]['reasons']) <= set(REASON_TEXT)
        for key in ('phone', 'earbuds_sim'):
            assert set(out[key]['notes']) <= set(REASON_TEXT)


def test_premix_deleted_asks_reproduce(tmp_path):
    row = make_row(tmp_path)
    import os
    os.remove(row['result']['album_premix'])
    out = check_song(row, make_library(), S, GOOD)
    assert 'reproduce' in out['rows']['car']['reasons']
    assert out['status'] == 'incomplete'


def test_corrupt_premix_asks_reproduce(tmp_path):
    row = make_row(tmp_path)
    open(row['result']['album_premix'], 'wb').write(b'not audio at all')
    out = check_song(row, make_library(), S, GOOD)
    assert 'reproduce' in out['rows']['car']['reasons']
    assert out['rows']['car']['state'] == 'no_vocal'


def test_silent_premix_asks_reproduce_not_vocal_silent(tmp_path):
    row = make_row(tmp_path)
    sf.write(row['result']['album_premix'], np.zeros((SECONDS * RATE, 2), dtype=np.float32), RATE)
    out = check_song(row, make_library(), S, GOOD)
    assert 'reproduce' in out['rows']['car']['reasons']
    assert 'vocal_silent' not in out['rows']['car']['reasons']


def test_missing_master_does_not_crash(tmp_path):
    import os
    row = make_row(tmp_path)
    os.remove(row['result']['file'])
    out = check_song(row, make_library(), S, GOOD)
    assert out['status'] == 'incomplete'
    assert 'reproduce' in out['rows']['car']['reasons']
    assert out['master_hash'] == ''


def _add_60hz(row, sign):
    audio, _ = sf.read(row['result']['file'], dtype='float32')
    tone = 0.5 * np.sin(2 * np.pi * 60 * np.arange(len(audio)) / RATE).astype(np.float32)
    audio[:, 0] += tone
    audio[:, 1] += sign * tone
    sf.write(row['result']['file'], audio, RATE, subtype='FLOAT')


def test_bass_swell_fires(tmp_path):
    row = make_row(tmp_path)
    _add_60hz(row, 1)
    out = check_song(row, make_library(highpass=200), S, GOOD)['rows']
    assert 'bass_swell' in out['car']['reasons']


def test_mono_loss_fires(tmp_path):
    row = make_row(tmp_path)
    _add_60hz(row, -1)
    out = check_song(row, make_library(), S, GOOD)['rows']
    assert 'mono_loss' in out['mono']['reasons']


def test_apply_ratings_recomputes_rows_and_status(tmp_path):
    out = check_song(make_row(tmp_path), make_library(), S, {'headphones': None, 'earbuds': None})
    assert out['status'] == 'incomplete'
    rated = apply_ratings(out, GOOD, S)
    assert rated is not out and out['rows']['earbuds']['state'] == 'unrated'
    assert rated['rows']['earbuds'] == {'state': 'pass', 'stars': 4}
    assert rated['status'] == 'pass'
    assert rated['master_hash'] == out['master_hash']
    fresh = check_song(make_row(tmp_path), make_library(), S, GOOD)
    assert {**rated, 'master_hash': ''} == {**fresh, 'master_hash': ''}
    assert apply_ratings(out, {'headphones': 3, 'earbuds': 5}, S)['status'] == 'not_yet'
    assert apply_ratings(out, {'headphones': 5, 'earbuds': None}, S)['status'] == 'incomplete'


def test_apply_ratings_keeps_incomplete_without_references(tmp_path):
    lib = {'schema': 2, 'entries': [], 'album_targets': []}
    out = check_song(make_row(tmp_path), lib, S, {'headphones': None, 'earbuds': None})
    assert apply_ratings(out, GOOD, S)['status'] == 'incomplete'
    stereo_out = check_song(make_row(tmp_path, kind='stereo'), make_library(), S, {})
    assert apply_ratings(stereo_out, GOOD, S)['status'] == 'incomplete'


@pytest.mark.parametrize('kind', ['silent', 'corrupt'])
def test_undecodable_master_keeps_its_hash_and_asks_reproduce(tmp_path, kind):
    from mastering_lab.learning_audio import file_sha256
    row = make_row(tmp_path)
    master = tmp_path / 'master.wav'
    if kind == 'silent':
        sf.write(str(master), np.zeros((3 * RATE, 2), dtype=np.float32), RATE)
    else:
        master.write_bytes(b'RIFF not really a wave file')
    out = check_song(row, make_library(), S, GOOD)
    assert out['master_hash'] == file_sha256(master)
    assert out['rows']['car']['reasons'] == ['reproduce']
    assert out['status'] == 'incomplete'


def test_missing_master_has_empty_hash(tmp_path):
    row = make_row(tmp_path)
    row['result']['file'] = str(tmp_path / 'gone.wav')
    assert check_song(row, make_library(), S, GOOD)['master_hash'] == ''


def test_fingerprint_follows_targets_library_and_settings(tmp_path):
    import copy
    from mastering_lab.learning_check import check_fingerprint
    lib = make_library()
    base = check_fingerprint(lib, S)
    assert check_fingerprint(copy.deepcopy(lib), copy.deepcopy(S)) == base
    ticked = copy.deepcopy(lib); ticked['album_targets'] = ['ref1.wav']
    assert check_fingerprint(ticked, S) != base
    removed = copy.deepcopy(lib); removed['entries'].pop()
    assert check_fingerprint(removed, S) != base
    pending = copy.deepcopy(lib); pending['entries'].append({'path': 'new.wav', 'analysis': None})
    assert check_fingerprint(pending, S) == base  # not analyzed yet: not used by the check
    changed = copy.deepcopy(lib); changed['entries'][0]['signature'] = 'other'
    assert check_fingerprint(changed, S) != base
    edited = copy.deepcopy(S); edited['margins']['harsh_db'] = 9.0
    assert check_fingerprint(lib, edited) != base
    assert check_song(make_row(tmp_path), lib, S, GOOD)['fingerprint'] == base
