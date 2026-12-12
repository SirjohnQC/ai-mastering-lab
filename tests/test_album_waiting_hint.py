"""After an import, waiting songs show the next step: press Auto Produce Album."""
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture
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


def _waiting(path):
    return {'path': str(path), 'kind': 'stems', 'title': path.name, 'status': 'waiting',
            'result': None, 'error': ''}


def test_waiting_songs_point_at_auto_produce(page, tmp_path):
    page.project['tracks'] = [_waiting(tmp_path / 'A'), _waiting(tmp_path / 'B')]
    page._refresh()
    text = page.progress_text.text()
    assert 'Next step' in text and 'Auto Produce Album' in text and '2 songs' in text


def test_no_waiting_hint_when_nothing_waits(page):
    page.project['tracks'] = []
    page._refresh()
    assert 'Auto Produce Album' not in page.progress_text.text()


def test_hint_does_not_overwrite_a_run_message(page, tmp_path):
    page.progress_text.setText('Processing cancelled — progress saved.')
    page.project['tracks'] = [_waiting(tmp_path / 'A')]
    page._refresh()
    assert page.progress_text.text() == 'Processing cancelled — progress saved.'


def test_import_folder_orders_by_number_and_resorts_on_reimport(page, tmp_path):
    import numpy as np
    import soundfile as sf
    album = tmp_path / 'stem'
    album.mkdir()
    for name in ('10- Ten', '02- Two', '01- One'):
        (album / name).mkdir()
        for stem in ('Bass', 'Drums'):
            sf.write(album / name / f'{stem}.wav', np.zeros((100, 2)), 44100)
    page._import_album_folder(str(album))
    assert [t['title'] for t in page.project['tracks']] == ['01- One', '02- Two', '10- Ten']
    page.project['tracks'].reverse()
    page._import_album_folder(str(album))
    assert [t['title'] for t in page.project['tracks']] == ['01- One', '02- Two', '10- Ten']
