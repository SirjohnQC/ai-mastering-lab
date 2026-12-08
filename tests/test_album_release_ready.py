import os
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtWidgets import QApplication

from mastering_lab.learning_state import NextStep


@pytest.fixture(scope='module')
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(qapp, tmp_path, monkeypatch):
    from mastering_lab import album_studio_ui
    monkeypatch.setattr(album_studio_ui, 'get_language', lambda: 'en')
    for sub in ('settings', 'sound/output'):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    p = album_studio_ui.AlbumStudioPage(tmp_path)
    yield p
    p.close()


def _track(path, **extra):
    row = {'path': path, 'title': 'Song', 'kind': 'stems', 'status': 'waiting', 'result': None, 'error': None}
    row.update(extra)
    return row


def test_summary_line_shown(tmp_path, page):
    step = NextStep('all_pass', 'x', 'x', None, None)
    page.set_learning_status({}, step,
                             ('Prêt…', 'Ready to upload: 3 of 4 · Song 2: true peak too high'))
    assert page.ready_summary_label.isVisibleTo(page)
    assert '3 of 4' in page.ready_summary_label.text()
    page.set_learning_status({}, step, None)
    assert not page.ready_summary_label.isVisibleTo(page)


def test_card_status_sorts_needs_review(tmp_path, page):
    master = tmp_path / 'm.wav'
    master.write_bytes(b'x')
    ok = {'status': 'needs_review', 'file': str(master), 'output_true_peak_dbtp': -1.5,
          'output_sample_peak_dbfs': -2.0, 'output_lufs': -14.0}
    text, _ = page._card_status(_track('a.wav', status='needs_review', result=ok))
    assert 'accepted' in text
    bad = dict(ok, output_true_peak_dbtp=1.0)
    text, _ = page._card_status(_track('a.wav', status='needs_review', result=bad))
    assert 'Peaks too high' in text


def test_badges_new_statuses(page):
    assert 'no_vocal_stem' not in page.LEARNING_BADGES
    for key in ('ready', 'release_blocked', 'print_failed', 'checking'):
        assert key in page.LEARNING_BADGES
    assert page.LEARNING_ALBUM_FIXES == ('fix_mix', 'release_blocked')


def test_request_reproduce_when_busy_only_flags(tmp_path, page, monkeypatch):
    page.project['tracks'] = [_track('a.wav')]
    monkeypatch.setattr(page, '_busy', lambda: True)
    monkeypatch.setattr(page, '_run', lambda: pytest.fail('must not run while busy'))
    page.request_reproduce('a.wav')
    assert page.project['tracks'][0]['force_reproduce'] is True


def test_request_reproduce_runs_batch_when_idle(tmp_path, page, monkeypatch):
    page.project['tracks'] = [_track('a.wav')]
    calls = []
    monkeypatch.setattr(page, '_run', lambda: calls.append(1))
    page.request_reproduce('a.wav')
    assert calls == [1]
    assert page.project['tracks'][0]['force_reproduce'] is True


def test_item_result_clears_force_reproduce(page):
    page.project['tracks'] = [_track('a.wav', force_reproduce=True)]
    page._item_result(0, 'qc_pass', {'status': 'qc_pass'}, None)
    assert 'force_reproduce' not in page.project['tracks'][0]


def test_desktop_wires_try_again():
    src = (Path(__file__).parents[1] / 'src' / 'mastering_lab' / 'desktop.py').read_text(encoding='utf-8')
    assert 'reproduceRequested.connect' in src and 'request_reproduce' in src
    assert "payload.get('summary')" in src


def test_card_status_loudness_block_is_not_peaks(tmp_path, page):
    master = tmp_path / 'm.wav'
    master.write_bytes(b'x')
    quiet = {'status': 'needs_review', 'file': str(master), 'output_true_peak_dbtp': -3.0,
             'output_sample_peak_dbfs': -4.0, 'output_lufs': -25.0}
    text, _ = page._card_status(_track('a.wav', status='needs_review', result=quiet))
    assert 'Loudness off target' in text
    assert 'Peaks' not in text


def test_broken_settings_file_does_not_kill_refresh(tmp_path, page):
    (tmp_path / 'settings' / 'learning_settings.json').write_text('{ not json', encoding='utf-8')
    master = tmp_path / 'm.wav'
    master.write_bytes(b'x')
    page.project['tracks'] = [_track('a.wav', status='needs_review', result={
        'status': 'needs_review', 'file': str(master), 'output_true_peak_dbtp': -1.5,
        'output_sample_peak_dbfs': -2.0, 'output_lufs': -14.0})]
    page._refresh()
    assert page.track_list.count() == 1
    assert page._release_settings()['tp_block_dbtp'] == -0.5
