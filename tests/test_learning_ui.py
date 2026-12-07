import json
import os
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import numpy as np
import pytest
import soundfile as sf
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from mastering_lab import learning_ui
from mastering_lab.learning_audio import file_sha256
from mastering_lab.learning_check import REASON_TEXT, check_fingerprint
from mastering_lab.learning_library import load_library
from mastering_lab.learning_simulate import load_settings
from mastering_lab.learning_state import load_state, save_state, store_check
from mastering_lab.learning_ui import LearningPage

ANALYSIS = {'plain': {'spectral_shares_8': [0.125] * 8, 'crest_db': 12.0},
            'rms_dbfs': -14.0, 'sample_rate': 44100, 'duration_seconds': 200.0}


@pytest.fixture(autouse=True)
def app():
    return QApplication.instance() or QApplication([])


def write_library(root, entries=None, targets=()):
    if entries is None:
        entries = [{'path': str(root / 'missing_ref.mp3'), 'title': 'Loved song', 'signature': 'x',
                    'bitrate_kbps': 128, 'low_bitrate': True, 'analysis': ANALYSIS, 'error': ''}]
    path = root / 'settings' / 'reference_library.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'schema': 2, 'entries': entries, 'album_targets': list(targets)}),
                    encoding='utf-8')
    return entries


def write_album(root, produced=True):
    master = root / 'song1_master.wav'
    sf.write(str(master), np.zeros((2205, 2), dtype=np.float32) + 0.01, 22050)
    track = {'path': str(root / 'song1'), 'title': 'Song 1', 'kind': 'stems',
             'status': 'qc_pass' if produced else 'waiting', 'result': {'file': str(master)}}
    path = root / 'settings' / 'album_project.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'schema': 1, 'album': 'A', 'tracks': [track]}), encoding='utf-8')
    return track, file_sha256(master)


def fp(root):
    """The fingerprint the page computes for the library and settings now on disk."""
    return check_fingerprint(load_library(root), load_settings(root))


def verdict(master_hash, car_reasons=(), status='incomplete', ratings=(None, None), fingerprint=None):
    def rating(stars):
        if stars is None:
            return {'state': 'unrated', 'stars': None}
        return {'state': 'pass' if stars >= 4 else 'fail', 'stars': stars}
    failing = [r for r in car_reasons if r not in ('no_stems', 'no_vocal_stem', 'reproduce')]
    return {'master_hash': master_hash, 'fingerprint': fingerprint, 'status': status, 'rows': {
        'headphones': rating(ratings[0]), 'earbuds': rating(ratings[1]),
        'car': {'state': 'fail' if failing else 'pass', 'vocal_db': 1.0 if failing else 4.2,
                'harsh_delta_db': 0.4, 'bass_delta_db': -1.0, 'reasons': list(car_reasons)},
        'mono': {'state': 'pass', 'reasons': []},
        'phone': {'state': 'note', 'notes': ['thin_bass']},
        'earbuds_sim': {'state': 'note', 'notes': []}}}


def clean_report_fn(master_path, master_hash, settings, cache_dir):
    """A canned clean release report: the real one needs FFmpeg and real audio."""
    from mastering_lab.release_report import report_key
    return {'master_hash': master_hash, 'key': report_key(settings), 'rules': [], 'spectrum': [],
            'png': None, 'proposals': [], 'error': None}


def make_page(root, lang='en'):
    page = LearningPage(root, threaded=False, report_fn=clean_report_fn)
    page.set_language(lang)
    return page


def test_empty_library_shows_add_songs(tmp_path):
    page = make_page(tmp_path)
    assert page.next_step.action == 'add_songs'
    assert page.next_button.text()
    assert not page.next_button.isHidden()
    assert page.next_label.text() == page.next_step.en
    page.close()


def test_add_songs_button_uses_injected_picker_and_analyzes(tmp_path, monkeypatch):
    song = tmp_path / 'loved.wav'
    sf.write(str(song), np.zeros((100, 2), dtype=np.float32), 22050)
    page = make_page(tmp_path)
    monkeypatch.setattr(page, '_ask_files', lambda: [str(song)])
    monkeypatch.setattr(learning_ui, 'analyze_entry',
                        lambda entry, settings: {**entry, 'analysis': ANALYSIS, 'signature': 's'})
    page.next_button.click()
    lib = json.loads((tmp_path / 'settings' / 'reference_library.json').read_text(encoding='utf-8'))
    assert lib['entries'][0]['analysis'] == ANALYSIS
    assert page.next_step.action == 'tick_targets'
    page.close()


def test_tick_target_persists(tmp_path):
    entries = write_library(tmp_path)
    page = make_page(tmp_path)
    assert page.next_step.action == 'tick_targets'
    page.library_list.item(0).setCheckState(Qt.Checked)
    lib = json.loads((tmp_path / 'settings' / 'reference_library.json').read_text(encoding='utf-8'))
    assert lib['album_targets'] == [entries[0]['path']]
    assert page.next_step.action == 'go_album'
    assert '128' in page.library_list.item(0).text()
    page.close()


def test_use_whole_library_sets_targets_skipped(tmp_path):
    write_library(tmp_path)
    page = make_page(tmp_path)
    assert not page.skip_button.isHidden()
    page.skip_button.click()
    assert load_state(tmp_path)['targets_skipped'] is True
    assert page.next_step.action == 'go_album'
    assert page.skip_button.isHidden()
    page.close()


def test_go_album_emits_open_album(tmp_path):
    write_library(tmp_path, targets=[str(tmp_path / 'missing_ref.mp3')])
    write_album(tmp_path, produced=False)
    page = make_page(tmp_path)
    opened = []
    page.openAlbum.connect(lambda: opened.append(True))
    assert page.next_step.action == 'go_album'
    page.next_button.click()
    assert opened == [True]
    page.close()


def test_run_check_stores_verdicts_and_emits_status(tmp_path, monkeypatch):
    write_library(tmp_path, targets=[str(tmp_path / 'missing_ref.mp3')])
    track, h = write_album(tmp_path)
    page = make_page(tmp_path)
    assert page.next_step.action == 'run_check'
    monkeypatch.setattr(learning_ui, 'check_song', lambda row, lib, settings, ratings: verdict(h))
    seen = []
    page.statusChanged.connect(seen.append)
    page.next_button.click()
    assert load_state(tmp_path)['checks'][track['path']]['master_hash'] == h
    assert page.next_step.action == 'play_rate'
    assert seen[-1]['tracks'] == {track['path']: 'not_rated'}
    assert seen[-1]['next_step'].action == 'play_rate'
    page.close()


def test_rating_click_saves_state(tmp_path):
    write_library(tmp_path, targets=[str(tmp_path / 'missing_ref.mp3')])
    track, h = write_album(tmp_path)
    page = make_page(tmp_path)
    page.blocks[track['path']].stars['earbuds'][3].click()
    entry = load_state(tmp_path)['ratings'][track['path']]
    assert entry == {'master_hash': h, 'earbuds': 4}
    page.close()


def test_rating_click_recomputes_stored_verdict(tmp_path):
    write_library(tmp_path, targets=[str(tmp_path / 'missing_ref.mp3')])
    track, h = write_album(tmp_path)
    state = load_state(tmp_path)
    store_check(state, track['path'], verdict(h, fingerprint=fp(tmp_path)))
    save_state(tmp_path, state)
    page = make_page(tmp_path)
    seen = []
    page.statusChanged.connect(seen.append)
    page.blocks[track['path']].stars['headphones'][4].click()
    assert seen[-1]['tracks'][track['path']] == 'not_rated'
    page.blocks[track['path']].stars['earbuds'][3].click()
    stored = load_state(tmp_path)['checks'][track['path']]
    assert stored['status'] == 'pass'
    assert stored['rows']['earbuds'] == {'state': 'pass', 'stars': 4}
    assert seen[-1]['tracks'][track['path']] == 'ready'
    assert page.next_step.action == 'go_album' and page.next_step.code == 'done'
    page.close()


def test_failed_car_shows_plain_reason(tmp_path):
    write_library(tmp_path, targets=[str(tmp_path / 'missing_ref.mp3')])
    track, h = write_album(tmp_path)
    state = load_state(tmp_path)
    store_check(state, track['path'], verdict(h, ['vocal_buried'], 'not_yet', (5, 5), fp(tmp_path)))
    state['ratings'][track['path']] = {'master_hash': h, 'headphones': 5, 'earbuds': 5}
    save_state(tmp_path, state)
    page = make_page(tmp_path)
    block = page.blocks[track['path']]
    assert REASON_TEXT['vocal_buried'][1] in block.car_label.text()
    assert REASON_TEXT['thin_bass'][1] in block.notes_label.text()
    assert page.next_step.action == 'hear_car'
    page.next_button.click()  # scrolls to the car row; must not crash
    page.set_language('fr')
    assert REASON_TEXT['vocal_buried'][0] in block.car_label.text()
    page.close()


def test_language_switch_updates_next_step(tmp_path):
    page = make_page(tmp_path, 'fr')
    fr_button = page.next_button.text()
    assert page.next_label.text() == page.next_step.fr
    page.set_language('en')
    assert page.next_label.text() == page.next_step.en
    assert page.next_button.text() != fr_button
    page.close()


def test_threaded_analysis_finishes_and_shuts_down(tmp_path, monkeypatch):
    import time
    song = tmp_path / 'loved.wav'
    sf.write(str(song), np.zeros((100, 2), dtype=np.float32), 22050)
    monkeypatch.setattr(learning_ui, 'analyze_entry',
                        lambda entry, settings: {**entry, 'analysis': ANALYSIS, 'signature': 's'})
    page = LearningPage(tmp_path)
    page.set_language('en')
    page._add_paths([str(song)])
    assert page.next_step.code == 'analyzing'
    assert 'Analyzing' in page.analysis_label.text()
    deadline = time.monotonic() + 10
    while page.analyzing is not None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    page.shutdown()
    assert page.analyzing is None
    assert page.library['entries'][0]['analysis'] == ANALYSIS
    assert page.next_step.action == 'tick_targets'
    page.close()


def test_missing_master_shows_reproduce_step(tmp_path):
    write_library(tmp_path, targets=[str(tmp_path / 'missing_ref.mp3')])
    track, _ = write_album(tmp_path)
    os.remove(track['result']['file'])
    page = make_page(tmp_path)
    opened = []
    page.openAlbum.connect(lambda: opened.append(True))
    assert (page.next_step.code, page.next_step.action) == ('reproduce', 'reproduce')
    assert 'Song 1' in page.next_label.text()
    page.next_button.click()
    assert opened == [True]
    page.close()


def test_analysis_pending_marks_step_one_as_waiting(tmp_path, monkeypatch):
    song = tmp_path / 'loved.wav'
    sf.write(str(song), np.zeros((100, 2), dtype=np.float32), 22050)
    page = make_page(tmp_path)
    marks = []
    monkeypatch.setattr(learning_ui, 'analyze_entry',
                        lambda entry, settings: (marks.append(page.steps_label.text()),
                                                 {**entry, 'analysis': ANALYSIS})[1])
    page._add_paths([str(song)])
    assert marks and '⚠' not in marks[0].split('·')[0] and '•' in marks[0].split('·')[0]
    page.close()


def test_no_restart_after_shutdown(tmp_path, monkeypatch):
    song = tmp_path / 'loved.wav'
    sf.write(str(song), np.zeros((100, 2), dtype=np.float32), 22050)
    calls = []
    monkeypatch.setattr(learning_ui, 'analyze_entry',
                        lambda entry, settings: (calls.append(1), {**entry, 'analysis': ANALYSIS})[1])
    page = make_page(tmp_path)
    page.shutdown()
    page._add_paths([str(song)])
    page._on_analysis_done()
    page._run_check()
    assert calls == [] and page._analysis_worker is None and page._check_worker is None
    page.close()


def test_close_event_shuts_down_workers(tmp_path):
    page = make_page(tmp_path)
    page.show()
    page.close()
    assert page._closed


class FakePlayer:
    def __init__(self):
        self.pair, self.playing, self.current, self.closed = None, False, None, False

    def load(self, pair):
        self.pair, self.playing, self.current = pair, False, None

    def play(self, source):
        self.current, self.playing = source, True

    def pause(self):
        self.playing = False

    def stop(self):
        self.playing = False

    def close(self):
        self.closed = True


def car_page(tmp_path, monkeypatch, entries=None, targets=()):
    for name in ('ref_a.wav', 'ref_b.wav'):
        sf.write(str(tmp_path / name), np.zeros((100, 2), dtype=np.float32), 22050)
    if entries is None:
        entries = [{'path': str(tmp_path / n), 'title': n, 'signature': 'x', 'bitrate_kbps': None,
                    'low_bitrate': False, 'analysis': ANALYSIS, 'error': ''} for n in ('ref_a.wav', 'ref_b.wav')]
    write_library(tmp_path, entries, targets)
    track, _ = write_album(tmp_path)
    calls, player = [], FakePlayer()

    def fake_prepare(song, reference, settings, cache_dir, **kw):
        calls.append((Path(song).name, None if reference is None else Path(reference).name, Path(cache_dir)))
        pair = {'song': Path('s.wav')}
        if reference is not None:
            pair['reference'] = Path('r.wav')
        return pair
    monkeypatch.setattr(learning_ui, 'prepare_car_pair', fake_prepare)
    monkeypatch.setattr(learning_ui, 'needs_analysis', lambda entry, settings=None: False)
    page = LearningPage(tmp_path, threaded=False)
    page.set_language('en')
    page._player_factory = lambda: player
    return page, page.blocks[track['path']], calls, player


def test_car_buttons_hear_flip_and_toggle(tmp_path, monkeypatch):
    page, block, calls, player = car_page(tmp_path, monkeypatch)
    assert block.hear_button.isEnabled() and block.ref_button.isEnabled()
    block.hear_button.click()
    assert player.current == 'song' and player.playing
    assert calls == [('song1_master.wav', 'ref_a.wav', tmp_path / 'output' / 'learning_cache')]
    block.ref_button.click()
    assert player.current == 'reference' and player.playing
    assert len(calls) == 1  # flipped without preparing again
    block.ref_button.click()
    assert not player.playing  # clicking the playing source pauses
    page.close()


def test_car_reference_defaults_to_ticked_target_and_dropdown_changes_it(tmp_path, monkeypatch):
    entries = [{'path': str(tmp_path / n), 'title': n, 'signature': 'x', 'bitrate_kbps': None,
                'low_bitrate': False, 'analysis': ANALYSIS, 'error': ''} for n in ('ref_a.wav', 'ref_b.wav')]
    page, block, calls, player = car_page(tmp_path, monkeypatch, entries, targets=[entries[1]['path']])
    assert page.ref_combo.count() == 2
    block.hear_button.click()
    assert calls[-1][1] == 'ref_b.wav'
    page.ref_combo.setCurrentIndex(0)
    block.hear_button.click()
    assert calls[-1][1] == 'ref_a.wav'
    page.close()


def test_car_without_reference_disables_reference_button(tmp_path, monkeypatch):
    entries = [{'path': str(tmp_path / 'ref_a.wav'), 'title': 'a', 'signature': 'x', 'bitrate_kbps': None,
                'low_bitrate': False, 'analysis': None, 'error': ''}]
    monkeypatch.setattr(learning_ui, 'analyze_entry', lambda entry, settings: {**entry, 'analysis': None})
    page, block, calls, player = car_page(tmp_path, monkeypatch, entries)
    assert not block.ref_button.isEnabled() and block.ref_button.toolTip()
    assert block.hear_button.isEnabled()
    block.hear_button.click()
    assert calls[-1][1] is None and player.current == 'song'
    page.close()


def test_car_failure_is_explained_and_buttons_recover(tmp_path, monkeypatch):
    page, block, calls, player = car_page(tmp_path, monkeypatch)

    def boom(*a, **k):
        raise ValueError('cannot decode')
    monkeypatch.setattr(learning_ui, 'prepare_car_pair', boom)
    block.hear_button.click()
    assert 'cannot decode' in page.error_label.text() and block.hear_button.isEnabled()
    assert player.current is None
    page.close()


def test_shutdown_stops_car_player(tmp_path, monkeypatch):
    page, block, calls, player = car_page(tmp_path, monkeypatch)
    block.hear_button.click()
    page.shutdown()
    assert not player.playing and player.closed
    block.ref_button.click()  # ignored after shutdown
    assert len(calls) == 1
    page.close()


def test_threaded_car_prepare_plays_and_shuts_down(tmp_path, monkeypatch):
    import time
    page, block, calls, player = car_page(tmp_path, monkeypatch)
    page.threaded = True
    block.hear_button.click()
    assert not block.hear_button.isEnabled() and 'Preparing' in block.hear_button.toolTip()
    assert 'Preparing car listen' in page.car_status.text()
    deadline = time.monotonic() + 10
    while player.current is None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert player.current == 'song' and block.hear_button.isEnabled()
    page.shutdown()
    page.close()


def test_car_buttons_disabled_without_master(tmp_path, monkeypatch):
    page, block, calls, player = car_page(tmp_path, monkeypatch)
    (tmp_path / 'song1_master.wav').unlink()
    page.refresh()
    block = next(iter(page.blocks.values()))
    assert not block.hear_button.isEnabled() and not block.ref_button.isEnabled()
    assert 'ALBUM' in block.hear_button.toolTip()
    page.close()


def test_failed_load_is_not_reused_and_is_explained(tmp_path, monkeypatch):
    page, block, calls, player = car_page(tmp_path, monkeypatch)
    block.hear_button.click()  # successful song load: _car_loaded is the song key
    good_key = page._car_loaded
    assert good_key is not None and len(calls) == 1
    orig = player.load
    player.load = lambda pair: (_ for _ in ()).throw(RuntimeError('device gone'))
    page.ref_combo.setCurrentIndex(1)  # other reference: a new pair must be loaded
    block.ref_button.click()
    assert page._car_loaded is None and 'device gone' in page.error_label.text()
    player.load = orig
    page.ref_combo.setCurrentIndex(0)  # back to the key that was loaded before the failure
    assert page._car_loaded is None
    block.hear_button.click()
    assert len(calls) == 3 and page._car_loaded == good_key and player.current == 'song'
    page.close()


def test_needs_review_track_with_master_is_enabled(tmp_path, monkeypatch):
    page, block, calls, player = car_page(tmp_path, monkeypatch)
    block.track['status'] = 'needs_review'
    page.refresh()
    block = next(iter(page.blocks.values()))
    assert block.hear_button.isEnabled() and 'ALBUM' not in block.hear_button.toolTip()
    page.close()


def test_label_refreshes_when_playback_ends(tmp_path, monkeypatch):
    page, block, calls, player = car_page(tmp_path, monkeypatch)
    block.hear_button.click()
    assert block.hear_button.text().startswith('⏸') and page._car_timer.isActive()
    player.playing = False  # track ended on its own
    page._poll_car()
    assert block.hear_button.text().startswith('▶') and not page._car_timer.isActive()
    page.close()


def test_undecodable_master_leads_to_reproduce_not_endless_check(tmp_path):
    write_library(tmp_path, targets=[str(tmp_path / 'missing_ref.mp3')])
    track, h = write_album(tmp_path)  # 0.1 s master: exists, hashes, but load_audio refuses it
    page = make_page(tmp_path)
    assert page.next_step.action == 'run_check'
    page.next_button.click()  # the real check_song
    assert load_state(tmp_path)['checks'][track['path']]['master_hash'] == h
    assert (page.next_step.code, page.next_step.action) == ('reproduce', 'reproduce')
    page.close()


def test_wrong_type_settings_do_not_crash_and_are_explained(tmp_path):
    write_library(tmp_path, targets=[str(tmp_path / 'missing_ref.mp3')])
    track, h = write_album(tmp_path)
    (tmp_path / 'settings' / 'learning_settings.json').write_text(
        json.dumps({'margins': {'rating_pass': '4', 'harsh_db': 'loud'}}), encoding='utf-8')
    state = load_state(tmp_path)
    state['ratings'][track['path']] = {'master_hash': h, 'headphones': 3, 'earbuds': 5}
    save_state(tmp_path, state)
    page = make_page(tmp_path)  # str rating_pass used to raise TypeError while rendering
    assert page.settings['margins']['rating_pass'] == 4
    assert 'margins.harsh_db' in page.error_label.text() and 'default is used' in page.error_label.text()
    assert 'under 4 stars' in page.blocks[track['path']].rate_states['headphones'].text()
    page.set_language('fr')
    assert 'valeur par défaut' in page.error_label.text()
    page.close()


def test_stored_verdict_goes_out_of_date_when_targets_or_settings_change(tmp_path):
    entries = [{'path': str(tmp_path / n), 'title': n, 'signature': 'x', 'bitrate_kbps': None,
                'low_bitrate': False, 'analysis': ANALYSIS, 'error': ''} for n in ('ref_a.mp3', 'ref_b.mp3')]
    write_library(tmp_path, entries, targets=[entries[0]['path']])
    track, h = write_album(tmp_path)
    state = load_state(tmp_path)
    store_check(state, track['path'], verdict(h, status='pass', ratings=(5, 5), fingerprint=fp(tmp_path)))
    state['ratings'][track['path']] = {'master_hash': h, 'headphones': 5, 'earbuds': 5}
    save_state(tmp_path, state)
    page = make_page(tmp_path)
    assert page.next_step.code == 'done'
    page.library_list.item(1).setCheckState(Qt.Checked)  # one more target
    assert (page.next_step.code, page.next_step.action) == ('run_check', 'run_check')
    page.library_list.item(1).setCheckState(Qt.Unchecked)  # back to what was checked
    assert page.next_step.code == 'done'
    settings = tmp_path / 'settings' / 'learning_settings.json'
    data = json.loads(settings.read_text(encoding='utf-8'))
    data['margins']['harsh_db'] = 0.5
    settings.write_text(json.dumps(data), encoding='utf-8')
    page.refresh()
    assert page.next_step.action == 'run_check'
    assert page.blocks[track['path']].badge.text() == 'not checked yet'
    page.close()


def test_car_settings_change_reanalyzes_references(tmp_path, monkeypatch):
    from mastering_lab.learning_library import analysis_settings_hash
    song = tmp_path / 'loved.wav'
    sf.write(str(song), np.zeros((100, 2), dtype=np.float32), 22050)
    calls = []

    def fake(entry, settings):
        calls.append(settings['car']['bass_shelf_db'])
        return {**entry, 'analysis': ANALYSIS, 'signature': 's',
                'settings_hash': analysis_settings_hash(settings)}
    monkeypatch.setattr(learning_ui, 'analyze_entry', fake)
    page = make_page(tmp_path)
    page._add_paths([str(song)])
    page.refresh()
    assert calls == [6.0]  # unchanged settings: not analyzed again
    settings = tmp_path / 'settings' / 'learning_settings.json'
    data = json.loads(settings.read_text(encoding='utf-8'))
    data['car']['bass_shelf_db'] = 9.0
    settings.write_text(json.dumps(data), encoding='utf-8')
    page.refresh()
    assert calls == [6.0, 9.0]
    page.close()


def test_needs_review_song_is_not_called_unproduced(tmp_path):
    write_library(tmp_path, targets=[str(tmp_path / 'missing_ref.mp3')])
    track, h = write_album(tmp_path)
    project = json.loads((tmp_path / 'settings' / 'album_project.json').read_text(encoding='utf-8'))
    project['tracks'][0]['status'] = 'needs_review'
    (tmp_path / 'settings' / 'album_project.json').write_text(json.dumps(project), encoding='utf-8')
    page = make_page(tmp_path)
    block = page.blocks[track['path']]
    assert page.next_step.action == 'run_check' and 'Produce the album' not in page.next_label.text()
    assert block.badge.text() != 'not produced yet' and block.detail.isHidden()
    assert not block.rate_rows['earbuds'].isHidden() and page.run_check_button.isEnabled()
    page.close()


def test_plain_play_button_plays_master_as_is_and_toggles(tmp_path, monkeypatch):
    page, block, calls, player = car_page(tmp_path, monkeypatch)
    assert block.play_button.isEnabled() and block.play_button.text() == '▶ Play'
    assert 'no simulation' in block.play_button.toolTip()
    block.play_button.click()
    assert player.pair == {'plain': tmp_path / 'song1_master.wav'} and player.current == 'plain'
    assert calls == []  # nothing simulated
    assert block.play_button.text().startswith('⏸') and block.hear_button.text().startswith('▶')
    block.play_button.click()
    assert not player.playing  # clicking the playing song pauses it
    block.hear_button.click()  # car listening loads its own pair
    assert player.current == 'song' and len(calls) == 1
    page.set_language('fr')
    assert block.play_button.text() == '▶ Écouter'
    page.close()


def test_rate_next_step_plays_the_song(tmp_path, monkeypatch):
    page, block, calls, player = car_page(tmp_path, monkeypatch, targets=[str(tmp_path / 'ref_a.wav')])
    track_path = block.track['path']
    state = load_state(tmp_path)
    store_check(state, track_path, verdict(page.hashes[track_path], fingerprint=fp(tmp_path)))
    save_state(tmp_path, state)
    page.refresh()
    block = page.blocks[track_path]
    assert page.next_step.action == 'play_rate'
    assert page.next_button.text() == '▶ Play and rate ↓'
    page.next_button.click()
    assert player.current == 'plain' and player.playing
    page.next_button.click()  # pressing it again keeps the song playing
    assert player.playing
    page.close()


def test_plain_play_disabled_without_master(tmp_path, monkeypatch):
    page, block, calls, player = car_page(tmp_path, monkeypatch)
    (tmp_path / 'song1_master.wav').unlink()
    page.refresh()
    block = next(iter(page.blocks.values()))
    assert not block.play_button.isEnabled() and 'ALBUM' in block.play_button.toolTip()
    page.close()


def test_reference_caption_hidden_with_its_dropdown(tmp_path):
    page = make_page(tmp_path)  # empty library: no dropdown
    assert page.ref_combo.isHidden() and page.ref_label.isHidden()
    page.close()
    write_library(tmp_path)
    page = make_page(tmp_path)
    assert not page.ref_combo.isHidden() and not page.ref_label.isHidden()
    page.close()
