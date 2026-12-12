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
