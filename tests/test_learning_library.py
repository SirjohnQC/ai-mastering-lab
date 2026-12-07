import json
import shutil
import subprocess

import numpy as np
import pytest
import soundfile as sf

from mastering_lab import reference_learning
from mastering_lab.learning_library import (
    SCHEMA, add_paths, analyze_entry, library_path, load_library, needs_analysis,
    remove_path, save_library, set_target, target_entries,
)
from mastering_lab.learning_simulate import DEFAULT_SETTINGS

RATE = 44100
HAS_FFMPEG = shutil.which('ffmpeg') is not None


def write_wav(path, seconds=2.0, seed=0):
    rng = np.random.default_rng(seed)
    x = (rng.standard_normal((int(seconds * RATE), 2)) * 0.1).astype(np.float32)
    sf.write(str(path), x, RATE)
    return str(path)


def entry(path, **kw):
    e = {'path': str(path), 'title': 'x', 'signature': '', 'bitrate_kbps': None,
         'low_bitrate': False, 'analysis': None, 'error': ''}
    e.update(kw)
    return e


def test_first_load_imports_legacy(tmp_path):
    root = tmp_path / 'frankenstem'
    root.mkdir()
    existing = write_wav(tmp_path / 'a.wav')
    missing = str(tmp_path / 'gone.wav')
    legacy = tmp_path / 'ai-mastering-lab-starter' / 'settings' / 'reference_learning.json'
    legacy.parent.mkdir(parents=True)
    legacy.write_text(json.dumps({'schema': 1, 'entries': [
        {'path': existing, 'features': {}}, {'path': missing, 'features': {}}],
        'active': [existing]}), encoding='utf-8')
    lib = load_library(root)
    assert lib['schema'] == SCHEMA == 2
    assert len(lib['entries']) == 2 and lib['album_targets'] == [existing]
    assert next(e for e in lib['entries'] if e['path'] == missing)['error'] == 'missing file'
    assert next(e for e in lib['entries'] if e['path'] == existing)['analysis'] is None


def test_load_without_legacy_is_empty_and_invalid_raises(tmp_path):
    root = tmp_path / 'frankenstem'
    root.mkdir()
    assert load_library(root) == {'schema': 2, 'entries': [], 'album_targets': []}
    library_path(root).parent.mkdir(parents=True)
    library_path(root).write_text('{"schema": 1}', encoding='utf-8')
    with pytest.raises(ValueError):
        load_library(root)


def test_add_paths_dedupes_and_filters(tmp_path):
    a = write_wav(tmp_path / 'a.wav')
    ogg = tmp_path / 'b.ogg'
    ogg.write_bytes(b'x')
    lib = {'schema': 2, 'entries': [], 'album_targets': []}
    assert add_paths(lib, [a, a, str(ogg)]) == 1
    assert add_paths(lib, [a]) == 0
    assert len(lib['entries']) == 1 and lib['entries'][0]['title'] == 'a'
    assert lib['entries'][0]['signature'] == '' and lib['entries'][0]['analysis'] is None


def test_set_target_remove_and_save_roundtrip(tmp_path):
    root = tmp_path / 'f'
    a = write_wav(tmp_path / 'a.wav')
    lib = {'schema': 2, 'entries': [], 'album_targets': []}
    add_paths(lib, [a])
    set_target(lib, str(tmp_path / 'nope.wav'), True)
    assert lib['album_targets'] == []
    set_target(lib, a, True)
    set_target(lib, a, True)
    assert lib['album_targets'] == [a]
    save_library(root, lib)
    assert load_library(root) == lib
    set_target(lib, a, False)
    assert lib['album_targets'] == []
    set_target(lib, a, True)
    remove_path(lib, a)
    assert lib['entries'] == [] and lib['album_targets'] == []


def test_analyze_wav_and_needs_analysis(tmp_path):
    a = write_wav(tmp_path / 'a.wav')
    e = entry(a)
    assert needs_analysis(e)
    done = analyze_entry(e, DEFAULT_SETTINGS)
    assert e['analysis'] is None
    assert done['error'] == '' and done['analysis']['plain']['spectral_shares_8']
    assert done['analysis']['rms_dbfs'] < 0 and done['analysis']['sample_rate'] == RATE
    assert not needs_analysis(done)
    write_wav(tmp_path / 'a.wav', seconds=3.0, seed=1)
    assert needs_analysis(done)
    assert not needs_analysis(entry(tmp_path / 'gone.wav'))


@pytest.mark.skipif(not HAS_FFMPEG, reason='ffmpeg required')
def test_low_bitrate_mp3_flagged_and_top_excluded(tmp_path):
    wav = write_wav(tmp_path / 'a.wav', seconds=3.0)
    mp3 = tmp_path / 'a.mp3'
    subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-y', '-i', wav,
                    '-b:a', '128k', '-metadata', 'title=Tagged', str(mp3)], check=True)
    e = analyze_entry(entry(mp3), DEFAULT_SETTINGS)
    assert e['error'] == '' and e['low_bitrate']
    assert e['analysis']['plain']['bands_db'][-1] is None


def test_broken_file_is_listed_not_fatal(tmp_path):
    bad = tmp_path / 'bad.wav'
    bad.write_bytes(b'not audio at all')
    e = analyze_entry(entry(bad), DEFAULT_SETTINGS)
    assert e['analysis'] is None and e['error']


def test_targets_fall_back_to_whole_library():
    done = {'plain': {}}
    lib = {'schema': 2, 'album_targets': [], 'entries': [
        entry('/m/a.wav', analysis=done), entry('/m/b.wav', analysis=done),
        entry('/m/c.wav', analysis=None)]}
    assert [e['path'] for e in target_entries(lib)] == ['/m/a.wav', '/m/b.wav']
    lib['album_targets'] = ['/m/b.wav', '/m/c.wav']
    assert [e['path'] for e in target_entries(lib)] == ['/m/b.wav']


def test_compat_file_feeds_old_loader(tmp_path):
    root = tmp_path / 'frankenstem'
    lib = {'schema': 2, 'entries': [], 'album_targets': []}
    paths = [write_wav(tmp_path / f'{n}.wav', seed=i) for i, n in enumerate('abc')]
    add_paths(lib, paths)
    lib['entries'][0] = analyze_entry(lib['entries'][0], DEFAULT_SETTINGS)
    lib['entries'][1] = analyze_entry(lib['entries'][1], DEFAULT_SETTINGS)
    set_target(lib, paths[1], True)
    save_library(root, lib)
    compat = json.loads((root / 'settings' / 'reference_learning.json').read_text(encoding='utf-8'))
    assert compat['schema'] == 1 and len(compat['entries']) == 2
    ctx = reference_learning.load_active_context(root / 'settings' / 'reference_learning.json')
    assert ctx['count'] == 1 and len(ctx['mean_spectral_shares']) == 8
    set_target(lib, paths[1], False)
    save_library(root, lib)
    ctx = reference_learning.load_active_context(root / 'settings' / 'reference_learning.json')
    assert ctx['count'] == 2


def test_settings_change_requires_new_analysis(tmp_path):
    import copy
    e = analyze_entry(entry(write_wav(tmp_path / 'a.wav')), DEFAULT_SETTINGS)
    assert e['settings_hash'] and not needs_analysis(e, DEFAULT_SETTINGS)
    margins_only = copy.deepcopy(DEFAULT_SETTINGS)
    margins_only['margins']['vocal_db'] = 9.0  # margins change verdicts, not measurements
    assert not needs_analysis(e, margins_only)
    car = copy.deepcopy(DEFAULT_SETTINGS)
    car['car']['bass_shelf_db'] = 9.0
    assert needs_analysis(e, car)
    assert not needs_analysis(analyze_entry(e, car), car)
    assert not needs_analysis(e)  # without settings only the file signature counts
