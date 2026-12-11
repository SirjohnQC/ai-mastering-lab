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


def _swept(tmp_path, stems, loudness=None):
    folder = tmp_path / 'stems_src'
    folder.mkdir(exist_ok=True)
    for name in stems:
        (folder / f'{name}.wav').write_bytes(b'')
    return {'album_source': str(folder), 'album_premaster': {
        'enabled': True, 'mode': 'full', 'artifacts_checked': True, 'notes': [], 'loudness_match': loudness,
        'stems': {n: {'role': 'other', 'applied': [], 'artifacts': {
            'fixed': [], 'left': left, 'added': [], 'reverted': False, 'skipped': None, 'error': None}}
            for n, left in stems.items()}}}


def _click(at):
    return {'code': 'click', 'severity': 'warn', 'freq_hz': None, 'times': [[at, at + 0.01]],
            'prominence_db': 30.0, 'fr': f'Un clic à {at:g}.', 'en': f'A click at {at:g}.',
            'suggestion': {'fr': 'Régénère ce passage dans Suno.', 'en': 'Regenerate that bit in Suno.'}}


def test_hidden_artifacts_row_clean(tmp_path, qapp):
    track, h, reports = setup(tmp_path, result_extra=_swept(tmp_path, {'Drums': [], 'Bass': []}))
    page = page_for(tmp_path, reports)
    block = page.blocks[track['path']]
    assert not block.artifacts_frame.isHidden()
    assert 'Hidden artifacts' in block.artifacts_label.text()
    assert '✅ No hidden artifacts: 2 stems and the master checked.' in block.artifacts_label.text()
    assert sum(not b.isHidden() for b in block.artifact_buttons) == 0
    assert page.next_step.code == 'done'        # informational: no new blocking step
    page.set_language('fr')
    assert '✅ Aucun artefact caché : 2 stems et le master vérifiés.' in block.artifacts_label.text()
    page.close()


def test_hidden_artifacts_row_lines_and_listen(tmp_path, qapp, monkeypatch):
    from mastering_lab import learning_ui
    from tests.test_learning_ui import FakePlayer
    extra = _swept(tmp_path, {'Lead': [_click(12.0), _click(40.0)], 'Bass': []},
                   loudness={'matched_lufs': -18.5})
    track, h, reports = setup(tmp_path, result_extra=extra, spectrum=[_click(70.0)])
    calls = []

    def fake_excerpt(path, at_s, cache_dir, **kw):
        calls.append((path, at_s, kw.get('target_lufs')))
        return tmp_path / 'excerpt.wav'
    monkeypatch.setattr(learning_ui, 'prepare_excerpt', fake_excerpt)
    page = page_for(tmp_path, reports)
    player = FakePlayer()
    page._player_factory = lambda: player
    block = page.blocks[track['path']]
    shown = [b for b in block.artifact_buttons if not b.isHidden()]
    assert len(shown) == 3                  # two Lead clicks and the master click
    assert all(b.text() == '▶ Listen' for b in shown)
    assert 'Lead: A click at 12. Regenerate that bit in Suno.' in block.artifact_texts[0].text()
    assert page.next_step.code == 'review_spectrum'    # the master click flows through the spectrum row
    shown[0].click()
    assert calls == [(str(tmp_path / 'stems_src' / 'Lead.wav'), 12.0, -18.5)]
    assert player.pair == {'plain': tmp_path / 'excerpt.wav'} and player.current == 'plain'
    assert player.playing
    assert shown[0].text() == '▶ Master'      # the next click plays the master at the same time
    assert shown[2].text() == '▶ Listen'      # a master line plays the master only
    master = track['result']['file']
    shown[0].click()
    assert calls[-1] == (master, 12.0, -18.5) and player.playing
    assert shown[0].text() == '▶ Listen'
    shown[0].click()                          # a third click starts over with the stem
    assert calls[-1][0] == str(tmp_path / 'stems_src' / 'Lead.wav') and len(calls) == 3
    shown[2].click()
    assert calls[-1] == (master, 70.0, -18.5)
    assert shown[2].text() == '▶ Listen'
    page.set_language('fr')
    assert shown[0].text() == '▶ Master' and shown[1].text() == '▶ Écouter'
    page.close()


def test_hidden_artifacts_row_plays_the_stored_print(tmp_path, qapp, monkeypatch):
    from mastering_lab import learning_ui
    extra = _swept(tmp_path, {'Lead': [_click(12.0)]})
    extra['album_premaster']['stems']['Lead']['out'] = str(tmp_path / 'stem-0-print.wav')
    (tmp_path / 'stem-0-print.wav').write_bytes(b'')
    track, h, reports = setup(tmp_path, result_extra=extra)
    calls = []
    monkeypatch.setattr(learning_ui, 'prepare_excerpt',
                        lambda path, at_s, cache_dir, **kw: calls.append(path) or tmp_path / 'e.wav')
    page = page_for(tmp_path, reports)
    from tests.test_learning_ui import FakePlayer
    page._player_factory = FakePlayer
    page.blocks[track['path']].artifact_buttons[0].click()
    assert calls == [str(tmp_path / 'stem-0-print.wav')]
    page.close()


def test_hear_in_car_uses_the_premaster_matched_level(tmp_path, qapp, monkeypatch):
    from mastering_lab import learning_ui
    from tests.test_learning_ui import FakePlayer
    extra = _swept(tmp_path, {'Lead': []}, loudness={'matched_lufs': -18.5})
    track, h, reports = setup(tmp_path, result_extra=extra)
    calls = []

    def fake_prepare(song, reference, settings, cache_dir, **kw):
        calls.append(kw.get('target_lufs'))
        return {'song': tmp_path / 's.wav'}
    monkeypatch.setattr(learning_ui, 'prepare_car_pair', fake_prepare)
    (tmp_path / 'missing_ref.mp3').write_bytes(b'x')  # the library's reference, so it can be signed
    page = page_for(tmp_path, reports)
    page._player_factory = FakePlayer
    page.blocks[track['path']].hear_button.click()
    assert calls == [-18.5]
    page.close()


def test_hear_in_car_without_premaster_keeps_the_master_level(tmp_path, qapp, monkeypatch):
    from mastering_lab import learning_ui
    from tests.test_learning_ui import FakePlayer
    track, h, reports = setup(tmp_path)
    calls = []

    def fake_prepare(song, reference, settings, cache_dir, **kw):
        calls.append(kw.get('target_lufs'))
        return {'song': tmp_path / 's.wav'}
    monkeypatch.setattr(learning_ui, 'prepare_car_pair', fake_prepare)
    (tmp_path / 'missing_ref.mp3').write_bytes(b'x')  # the library's reference, so it can be signed
    page = page_for(tmp_path, reports)
    page._player_factory = FakePlayer
    page.blocks[track['path']].hear_button.click()
    assert calls == [None]
    page.close()
