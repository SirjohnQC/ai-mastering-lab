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
from mastering_lab.learning_check import REASON_TEXT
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


def verdict(master_hash, car_reasons=(), status='incomplete', ratings=(None, None)):
    def rating(stars):
        if stars is None:
            return {'state': 'unrated', 'stars': None}
        return {'state': 'pass' if stars >= 4 else 'fail', 'stars': stars}
    failing = [r for r in car_reasons if r not in ('no_stems', 'no_vocal_stem', 'reproduce')]
    return {'master_hash': master_hash, 'status': status, 'rows': {
        'headphones': rating(ratings[0]), 'earbuds': rating(ratings[1]),
        'car': {'state': 'fail' if failing else 'pass', 'vocal_db': 1.0 if failing else 4.2,
                'harsh_delta_db': 0.4, 'bass_delta_db': -1.0, 'reasons': list(car_reasons)},
        'mono': {'state': 'pass', 'reasons': []},
        'phone': {'state': 'note', 'notes': ['thin_bass']},
        'earbuds_sim': {'state': 'note', 'notes': []}}}


def make_page(root, lang='en'):
    page = LearningPage(root, threaded=False)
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
    assert seen[-1]['tracks'] == {track['path']: 'incomplete'}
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
    store_check(state, track['path'], verdict(h))
    save_state(tmp_path, state)
    page = make_page(tmp_path)
    seen = []
    page.statusChanged.connect(seen.append)
    page.blocks[track['path']].stars['headphones'][4].click()
    assert seen[-1]['tracks'][track['path']] == 'incomplete'
    page.blocks[track['path']].stars['earbuds'][3].click()
    stored = load_state(tmp_path)['checks'][track['path']]
    assert stored['status'] == 'pass'
    assert stored['rows']['earbuds'] == {'state': 'pass', 'stars': 4}
    assert seen[-1]['tracks'][track['path']] == 'pass'
    assert page.next_step.action == 'go_album' and page.next_step.code == 'done'
    page.close()


def test_failed_car_shows_plain_reason(tmp_path):
    write_library(tmp_path, targets=[str(tmp_path / 'missing_ref.mp3')])
    track, h = write_album(tmp_path)
    state = load_state(tmp_path)
    store_check(state, track['path'], verdict(h, ['vocal_buried'], 'not_yet', (5, 5)))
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
