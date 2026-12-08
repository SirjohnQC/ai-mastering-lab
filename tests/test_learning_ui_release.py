import json
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtWidgets import QApplication

from mastering_lab.learning_simulate import load_settings
from mastering_lab.learning_state import load_state, save_state, spectrum_seen, store_check, vocal_skipped
from mastering_lab.learning_ui import LearningPage
from mastering_lab.release_report import report_key
from mastering_lab.release_rules import PASS_TEXT
from tests.test_learning_ui import fp, verdict, write_album, write_library


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


def clean_report(master_hash, key, spectrum=(), error=None):
    return {'master_hash': master_hash, 'key': key, 'png': None, 'proposals': [], 'error': error,
            'rules': [{'code': 'format', 'severity': 'ok', 'fr': 'Le format convient.', 'en': 'The format fits.'}],
            'spectrum': list(spectrum)}


WARN = {'code': 'hum', 'severity': 'warn', 'fr': 'Un ronflement à 60 Hz.', 'en': 'A hum at 60 Hz.',
        'freq_hz': 60.0, 'suggestion': {'fr': 'Un filtre coupe-bas.', 'en': 'A high-pass filter.'}}


class Reports:
    def __init__(self, root, spectrum=(), error=None):
        self.key, self.calls, self.spectrum, self.error = report_key(load_settings(root)), 0, spectrum, error

    def __call__(self, master_path, master_hash, settings, cache_dir):
        self.calls += 1
        return clean_report(master_hash, self.key, self.spectrum, self.error)


def setup(root, *, car_reasons=(), result_extra=None, spectrum=(), error=None, rated=True):
    write_library(root, targets=[str(root / 'missing_ref.mp3')])
    track, h = write_album(root)
    if result_extra:
        track['result'].update(result_extra)
        (root / 'settings' / 'album_project.json').write_text(
            json.dumps({'schema': 1, 'album': 'A', 'tracks': [track]}), encoding='utf-8')
    state = load_state(root)
    ratings = (5, 5) if rated else (None, None)
    store_check(state, track['path'], verdict(h, car_reasons, 'pass' if not car_reasons and rated else 'incomplete',
                                              ratings, fp(root)))
    if rated:
        state['ratings'][track['path']] = {'master_hash': h, 'headphones': 5, 'earbuds': 5}
    save_state(root, state)
    return track, h, Reports(root, spectrum, error)


def page_for(root, reports, lang='en'):
    page = LearningPage(root, threaded=False, report_fn=reports)
    page.set_language(lang)
    return page


def test_plain_play_enabled_without_references(tmp_path, qapp):
    write_library(tmp_path, entries=[])
    track, _ = write_album(tmp_path)
    page = page_for(tmp_path, Reports(tmp_path))
    assert page.blocks[track['path']].play_button.isEnabled() is True
    assert page.blocks[track['path']].hear_button.isEnabled() is True  # 'song' needs no reference either
    page.close()


def test_release_rows_render(tmp_path, qapp):
    track, h, reports = setup(tmp_path)
    page = page_for(tmp_path, reports)
    block = page.blocks[track['path']]
    assert 'The format fits.' in block.release_label.text()
    assert PASS_TEXT['en'] in block.release_label.text()
    assert 'No weird frequencies' in block.spectrum_label.text()
    assert block.spectrum_seen_button.isHidden()
    assert page.next_step.code == 'done'
    page.set_language('fr')
    assert 'Aucune fréquence bizarre' in block.spectrum_label.text()
    page.close()


def test_release_checking_then_error_text(tmp_path, qapp):
    track, h, reports = setup(tmp_path, error='no ffmpeg')
    page = page_for(tmp_path, reports)
    block = page.blocks[track['path']]
    assert 'no ffmpeg' in block.release_label.text()
    assert page.next_step.code == 'release_error'
    assert 'no ffmpeg' in page.next_label.text()
    page.close()


def test_got_it_marks_seen(tmp_path, qapp):
    track, h, reports = setup(tmp_path, spectrum=[WARN])
    page = page_for(tmp_path, reports)
    block = page.blocks[track['path']]
    assert page.next_step.code == 'review_spectrum'
    assert not block.spectrum_seen_button.isHidden()
    assert 'A hum at 60 Hz.' in block.spectrum_label.text()
    assert 'A high-pass filter.' in block.spectrum_label.text()
    block.spectrum_seen_button.click()
    assert spectrum_seen(load_state(tmp_path), h)
    assert page.next_step.code != 'review_spectrum'
    assert block.spectrum_seen_button.isHidden()
    page.close()


def test_review_spectrum_next_button_scrolls_without_error(tmp_path, qapp):
    track, h, reports = setup(tmp_path, spectrum=[WARN])
    page = page_for(tmp_path, reports)
    assert page.next_step.action == 'review_spectrum'
    page.next_button.click()  # shows the row; the step stays until [Got it]
    assert page.next_step.code == 'review_spectrum'
    page.close()


def test_print_failed_try_again_and_skip(tmp_path, qapp):
    track, h, reports = setup(tmp_path, car_reasons=['print_failed'], rated=False,
                              result_extra={'album_vocal_status': 'print_failed'})
    state = load_state(tmp_path)
    state['checks'][track['path']]['rows']['car']['print_error'] = 'disk full'
    save_state(tmp_path, state)
    page = page_for(tmp_path, reports)
    block = page.blocks[track['path']]
    assert page.next_step.code == 'print_failed'
    assert not block.retry_button.isHidden() and not block.skip_vocal_button.isHidden()
    assert 'disk full' in block.car_label.text()
    assert not page.skip_button.isHidden()
    seen, opened = [], []
    page.reproduceRequested.connect(seen.append)
    page.openAlbum.connect(lambda: opened.append(1))
    page.next_button.click()
    assert seen == [track['path']] and opened == [1]
    block.skip_vocal_button.click()
    assert vocal_skipped(load_state(tmp_path), track['path'])
    assert 'skipped' in block.car_label.text()
    assert page.next_step.code != 'print_failed'
    assert block.skip_vocal_button.isHidden() and block.retry_button.isHidden()
    page.close()


def test_what_was_done_folds(tmp_path, qapp):
    track, h, reports = setup(tmp_path, result_extra={'album_selected_candidate': 'warm'})
    page = page_for(tmp_path, reports)
    block = page.blocks[track['path']]
    assert block.done_label.isHidden()
    block.done_toggle.click()
    assert not block.done_label.isHidden()
    assert 'Chosen mix' in block.done_label.text()
    block.done_toggle.click()
    assert block.done_label.isHidden()
    page.close()


def test_report_worker_runs_once_per_hash(tmp_path, qapp):
    track, h, reports = setup(tmp_path)
    page = page_for(tmp_path, reports)
    assert reports.calls == 1
    page.refresh()
    page.refresh()
    assert reports.calls == 1
    page.close()


def test_could_sound_better_stores_proposals(tmp_path, qapp):
    track, h, reports = setup(tmp_path, spectrum=[WARN])
    page = page_for(tmp_path, reports)
    block = page.blocks[track['path']]
    assert not block.better_label.isHidden()
    assert 'A high-pass filter.' in block.better_label.text()
    stored = load_state(tmp_path)['proposals'][track['path']]
    assert stored['master_hash'] == h and stored['items']
    page.close()


def test_statuses_payload_has_summary(tmp_path, qapp):
    track, h, reports = setup(tmp_path)
    page = page_for(tmp_path, reports)
    seen = []
    page.statusChanged.connect(seen.append)
    page.refresh()
    payload = seen[-1]
    assert payload['tracks'][track['path']] == 'ready'
    assert payload['summary'][1].startswith('Ready to upload: 1 of 1')
    page.close()


def test_report_queued_when_hash_changes_during_run(tmp_path, qapp):
    track, h, reports = setup(tmp_path)
    (tmp_path / 'settings' / 'learning_state.json').unlink()  # no report cached yet
    state = load_state(tmp_path)
    store_check(state, track['path'], verdict(h, (), 'pass', (5, 5), fp(tmp_path)))
    save_state(tmp_path, state)
    box = {}
    hashes = []

    def fn(master_path, master_hash, settings, cache_dir):
        hashes.append(master_hash)
        if len(hashes) == 1:  # the song is produced again while the first report is being made
            import numpy as np
            import soundfile as sf
            sf.write(master_path, np.zeros((2205, 2), dtype=np.float32) + 0.02, 22050)
            box['page'].refresh()
        return clean_report(master_hash, reports.key)

    box['page'] = page = LearningPage.__new__(LearningPage)  # the stub needs the page during __init__
    LearningPage.__init__(page, tmp_path, threaded=False, report_fn=lambda *a: fn(*a))
    assert len(hashes) == 2 and hashes[0] != hashes[1]
    assert page._report(track['path']) is not None
    page.close()


def test_next_bar_skip_skips_the_vocal_check(tmp_path, qapp):
    track, h, reports = setup(tmp_path, car_reasons=['print_failed'], rated=False,
                              result_extra={'album_vocal_status': 'print_failed'})
    page = page_for(tmp_path, reports)
    assert page.next_step.code == 'print_failed'
    assert page.skip_button.text() == 'Skip the vocal check for this song'
    page.skip_button.click()
    assert vocal_skipped(load_state(tmp_path), track['path'])
    assert page.next_step.code != 'print_failed'
    page.close()


def test_report_regenerates_after_hash_goes_a_b_a(tmp_path, qapp):
    import numpy as np
    import soundfile as sf
    track, h_a, reports = setup(tmp_path)
    master = track['result']['file']
    page = page_for(tmp_path, reports)
    assert reports.calls == 1
    original = open(master, 'rb').read()
    sf.write(master, np.zeros((2205, 2), dtype=np.float32) + 0.02, 22050)  # B
    page.refresh()
    assert reports.calls == 2
    open(master, 'wb').write(original)  # back to A
    page.refresh()
    assert reports.calls == 3
    assert page.next_step.code != 'release_checking'
    assert page._report(track['path']) is not None
    page.close()


def test_failed_release_check_is_retried_by_check_again(tmp_path, qapp):
    track, h, reports = setup(tmp_path, error='no ffmpeg')
    page = page_for(tmp_path, reports)
    assert page.next_step.action == 'check_again' and reports.calls == 1
    assert 'Check again' in page.next_button.text()
    saved = json.loads((tmp_path / 'settings' / 'learning_state.json').read_text(encoding='utf-8'))
    assert not saved['release']  # a failed check is never stored on disk
    reports.error = None  # the transient failure is gone
    page.next_button.click()
    assert reports.calls == 2
    assert page.next_step.code == 'done'
    page.close()


def test_failed_release_check_retries_after_restart(tmp_path, qapp):
    track, h, reports = setup(tmp_path, error='no ffmpeg')
    page_for(tmp_path, reports).close()
    reports.error = None
    page = page_for(tmp_path, reports)
    assert reports.calls == 2 and page.next_step.code == 'done'
    page.close()
