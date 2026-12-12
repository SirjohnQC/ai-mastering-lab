"""Import album folder: songs follow their folder number (01-, 02-, ... 10-), unnumbered last."""
from pathlib import Path

import numpy as np
import soundfile as sf

from mastering_lab.album_project import (add_entries, discover_album, drop_missing_waiting,
                                         empty_project, order_like, track_number)


def _song(root, name):
    d = root / name
    d.mkdir()
    for stem in ('Bass', 'Drums'):
        sf.write(d / f'{stem}.wav', np.zeros((100, 2)), 44100)
    return d


def test_track_number_reads_the_leading_number():
    assert track_number('01- Kids In Love') == 1
    assert track_number('10- This is something') == 10
    assert track_number('7 Sunrise') == 7
    assert track_number('2_Boys') == 2
    assert track_number('Bloom') is None
    assert track_number('2004 Voicemail') is None   # a year, not a track number


def test_discover_album_sorts_by_number_not_alphabet(tmp_path):
    for name in ('10- Ten', '02- Two', 'Bonus', '01- One', '11- Eleven'):
        _song(tmp_path, name)
    names = [Path(p).name for p, _ in discover_album(tmp_path)]
    assert names == ['01- One', '02- Two', '10- Ten', '11- Eleven', 'Bonus']


def test_reimport_reorders_existing_songs_and_drops_missing_waiting(tmp_path):
    two, one = _song(tmp_path, '02- Two'), _song(tmp_path, '01- One')
    gone = tmp_path / 'Old name'
    project = empty_project()
    add_entries(project, [str(two), str(one)], 'stems')
    project['tracks'].append({'path': str(gone), 'kind': 'stems', 'title': 'Old name',
                              'status': 'waiting', 'result': None, 'error': ''})
    done = {'path': str(tmp_path / 'Gone master.wav'), 'kind': 'stereo', 'title': 'x',
            'status': 'qc_pass', 'result': {'file': 'x'}, 'error': ''}
    project['tracks'].append(done)
    assert drop_missing_waiting(project) == 1          # a produced song is never dropped
    order_like(project, [p for p, _ in discover_album(tmp_path)])
    assert [Path(t['path']).name for t in project['tracks']] == ['01- One', '02- Two', 'Gone master.wav']


def test_song_title_drops_the_folder_number(tmp_path):
    from mastering_lab.album_project import clean_title
    assert clean_title('01- Kids In Love') == 'Kids In Love'
    assert clean_title('10 - This is something') == 'This is something'
    assert clean_title('7_Sunrise') == 'Sunrise'
    assert clean_title('2004 Voicemail') == '2004 Voicemail'
    assert clean_title('Bloom') == 'Bloom'
    project = empty_project()
    add_entries(project, [str(_song(tmp_path, '01- Kids In Love'))], 'stems')
    assert project['tracks'][0]['title'] == 'Kids In Love'


def test_load_project_cleans_titles_saved_with_a_number(tmp_path):
    import json
    from mastering_lab.album_project import load_project
    d = _song(tmp_path, '01- Kids In Love')
    p = tmp_path / 'album_project.json'
    p.write_text(json.dumps({'schema': 1, 'album': 'A', 'tracks': [
        {'path': str(d), 'kind': 'stems', 'title': '01- Kids In Love', 'status': 'waiting',
         'result': None, 'error': ''}]}), encoding='utf-8')
    assert load_project(p)['tracks'][0]['title'] == 'Kids In Love'


def test_delivery_names_have_one_number(tmp_path):
    from mastering_lab.album_delivery import export_album_masters
    t = np.arange(48000) / 48000
    wav = tmp_path / 'm.wav'
    sf.write(wav, 0.3 * np.sin(2 * np.pi * 440 * t), 48000, subtype='PCM_24')
    result = {'status': 'needs_review', 'file': str(wav), 'output_lufs': -15.2,
              'output_true_peak_dbtp': -1.0, 'output_sample_peak_dbfs': -1.3}
    project = {'album': 'Album', 'tracks': [{'title': '01- Kids In Love', 'status': 'needs_review',
                                             'result': result}]}
    dest = tmp_path / 'dest'
    dest.mkdir()
    target = export_album_masters(project, dest)
    assert [p.name for p in Path(target).glob('*.wav')] == ['01-kids-in-love.wav']


def test_delivered_song_ends_with_fade_and_silence(tmp_path):
    from mastering_lab.album_delivery import export_album_masters
    t = np.arange(5 * 48000) / 48000
    wav = tmp_path / 'm.wav'
    sf.write(wav, 0.3 * np.sin(2 * np.pi * 440 * t), 48000, subtype='PCM_24')
    result = {'status': 'needs_review', 'file': str(wav), 'output_lufs': -15.2,
              'output_true_peak_dbtp': -1.0, 'output_sample_peak_dbfs': -1.3}
    project = {'album': 'Album', 'tracks': [{'title': 'Song', 'status': 'needs_review',
                                             'result': result}]}
    dest = tmp_path / 'dest'
    dest.mkdir()
    target = Path(export_album_masters(project, dest))
    data, sr = sf.read(target / '01-song.wav')
    assert len(data) == 7 * sr and np.max(np.abs(data[-2 * sr:])) == 0.0
    assert sf.info(target / '01-song.wav').subtype == 'PCM_24'
    assert sf.read(wav)[0].shape[0] == 5 * 48000   # the master itself is not changed
