import json
import os
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtWidgets import QApplication

from mastering_lab.learning_state import NextStep


@pytest.fixture(scope='module')
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    from mastering_lab.desktop import MainWindow
    for sub in ('settings', 'sound/source', 'sound/ref', 'sound/output'):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    (tmp_path / 'settings' / 'vst_roles.json').write_text(
        json.dumps({'setup_complete': True}), encoding='utf-8')
    w = MainWindow(tmp_path)
    yield w
    w.learning.shutdown()
    w.close()


def tab_texts(w):
    return [w.workspace.tabText(i) for i in range(w.workspace.count())]


def test_learning_tab_sits_after_song(window):
    texts = tab_texts(window)
    assert texts[:3] == ['ALBUM', 'SONG', 'LEARNING']
    assert texts[3:] == ['ADVANCED  ·  STEM+ Console', 'ADVANCED  ·  Reference EQ']
    tip = window.workspace.tabToolTip(2)
    assert 'good-everywhere' in tip or 'bon partout' in tip


def test_references_button_opens_learning(window):
    window.auto_studio.references_header_button.click()
    assert window.workspace.currentWidget() is window.learning


def test_learning_open_album_switches_tab(window):
    window.workspace.setCurrentWidget(window.learning)
    window.learning.openAlbum.emit()
    assert window.workspace.currentWidget() is window.album


def test_album_hides_external_reference_picker(window):
    page = window.album
    assert page.external_ref_select.isHidden()
    assert page.external_ref_clear.isHidden()
    assert page.external_reference_label.isHidden()
    assert page.album_tools_toggle.text() in ('Outils d’album', 'Album tools')


def test_album_batch_gets_no_external_reference(window, monkeypatch):
    from mastering_lab import album_studio_ui
    seen = {}

    class FakeWorker:
        def __init__(self, rows, target, parent=None, **kwargs):
            seen.update(kwargs)
            for name in ('item', 'stage', 'done', 'finished'):
                setattr(self, name, type('Sig', (), {'connect': lambda self, f: None})())

        def start(self):
            pass

        def isRunning(self):
            return False

    monkeypatch.setattr(album_studio_ui, 'AlbumBatchWorker', FakeWorker)
    page = window.album
    page.project['external_reference_wav'] = str(Path('whatever.wav'))
    page.project['tracks'] = [{'path': 'a', 'title': 'A', 'kind': 'stereo', 'status': 'waiting'}]
    page.album_eq.setChecked(False)
    page._run()
    assert 'external_reference_wav' in seen and seen['external_reference_wav'] is None
    assert page.project['external_reference_wav']  # key kept in the file


def test_card_badge_from_status(window):
    page = window.album
    page.project['tracks'] = [{'path': 'a.wav', 'title': 'A', 'kind': 'stereo', 'status': 'waiting'}]
    page.set_learning_status({'a.wav': 'pass', 'unknown.wav': 'not_yet'},
                             NextStep('done', 'x', 'x', None, None))
    texts = [lbl.text() for lbl in page.track_list.findChildren(__import__('PySide6.QtWidgets', fromlist=['QLabel']).QLabel)]
    assert any('✅' in t for t in texts)
    page.set_learning_status({'a.wav': 'not_yet'}, NextStep('x', 'x', 'x', None, None))
    texts = [lbl.text() for lbl in page.track_list.findChildren(__import__('PySide6.QtWidgets', fromlist=['QLabel']).QLabel)]
    assert any('⚠' in t for t in texts)


def test_hint_shown_for_learning_steps_only(window):
    page = window.album
    page.set_learning_status({}, NextStep('add_songs', 'Ajoute', 'Add songs', 'add_refs', None))
    assert page.learning_hint.isVisibleTo(page)
    assert 'Add songs' in page.learning_hint_text.text() or 'Ajoute' in page.learning_hint_text.text()
    page.set_learning_status({}, NextStep('go_album', 'a', 'a', 'go_album', None))
    assert not page.learning_hint.isVisibleTo(page)
    page.set_learning_status({}, NextStep('done', 'a', 'a', None, None))
    assert not page.learning_hint.isVisibleTo(page)
    page.set_learning_status({}, None)
    assert not page.learning_hint.isVisibleTo(page)


def test_reference_eq_lists_library_entries(app, tmp_path):
    from mastering_lab.desktop import MainWindow
    (tmp_path / 'settings').mkdir()
    (tmp_path / 'settings' / 'vst_roles.json').write_text(json.dumps({'setup_complete': True}))
    analysis = {'plain': {'spectral_shares_8': [0.125] * 8, 'crest_db': 12.0}, 'rms_dbfs': -14.0,
                'sample_rate': 44100, 'duration_seconds': 200.0}
    entries = [{'path': str(tmp_path / 'x.mp3'), 'title': 'Loved', 'signature': 's', 'analysis': analysis, 'error': ''},
               {'path': str(tmp_path / 'y.mp3'), 'title': 'Broken', 'signature': 's', 'analysis': None, 'error': 'bad'}]
    (tmp_path / 'settings' / 'reference_library.json').write_text(
        json.dumps({'schema': 2, 'entries': entries, 'album_targets': []}), encoding='utf-8')
    w = MainWindow(tmp_path)
    try:
        labels = [w.ref.itemText(i) for i in range(w.ref.count())]
        assert '♫ Loved' in labels and '♫ Broken' not in labels
    finally:
        w.learning.shutdown()
        w.close()


def test_version_is_0_33_0():
    from mastering_lab.version import APP_VERSION
    assert APP_VERSION == '0.33.0'


def _write_album(root, titles):
    tracks = [{'path': str(root / t), 'title': t, 'kind': 'stems', 'status': 'waiting'} for t in titles]
    (root / 'settings' / 'album_project.json').write_text(
        json.dumps({'schema': 1, 'album': 'A', 'tracks': tracks}), encoding='utf-8')


def test_opening_learning_tab_reloads_album_songs(window, tmp_path):
    window.workspace.setCurrentWidget(window.album)
    _write_album(tmp_path, ['One', 'Two'])
    assert window.learning.blocks == {}
    window.workspace.setCurrentWidget(window.learning)
    assert len(window.learning.blocks) == 2
    first = window.learning.blocks[str(tmp_path / 'One')]
    window.workspace.setCurrentWidget(window.album)
    window.workspace.setCurrentWidget(window.learning)  # same songs: cards kept, nothing rebuilt
    assert window.learning.blocks[str(tmp_path / 'One')] is first
    window.workspace.setCurrentWidget(window.album)
    _write_album(tmp_path, ['One'])
    window.workspace.setCurrentWidget(window.learning)
    assert list(window.learning.blocks) == [str(tmp_path / 'One')]


def test_reopening_learning_tab_picks_up_a_fixed_library(window, tmp_path):
    lib = tmp_path / 'settings' / 'reference_library.json'
    lib.write_text('{broken', encoding='utf-8')
    window.workspace.setCurrentWidget(window.learning)
    assert window.learning.next_step.code == 'library_broken'
    assert not window.learning.add_button.isEnabled()
    window.workspace.setCurrentWidget(window.album)
    lib.write_text(json.dumps({'schema': 2, 'entries': [], 'album_targets': []}), encoding='utf-8')
    window.workspace.setCurrentWidget(window.learning)
    assert window.learning.next_step.code == 'add_songs'
    assert window.learning.add_button.isEnabled()


def _badges(page):
    from PySide6.QtWidgets import QLabel
    return [lbl.text() for lbl in page.track_list.findChildren(QLabel)]


@pytest.mark.parametrize('status,english', [('not_rated', 'Not rated'), ('unchecked', 'Not checked'),
                                            ('reproduce', 'Produce again'), ('no_stems', 'No stems'),
                                            ('unproduced', 'Not checked')])
def test_card_badge_names_the_real_state(window, monkeypatch, status, english):
    from mastering_lab import album_studio_ui
    monkeypatch.setattr(album_studio_ui, 'get_language', lambda: 'en')
    page = window.album
    page.project['tracks'] = [{'path': 'a.wav', 'title': 'A', 'kind': 'stems', 'status': 'waiting'}]
    page.set_learning_status({'a.wav': status}, NextStep('x', 'x', 'x', None, None))
    texts = _badges(page)
    assert any(english in t for t in texts)
    if english != 'Not rated':
        assert not any('Not rated' in t for t in texts)


@pytest.mark.parametrize('code', ['fix_mix', 'release_blocked'])
def test_hint_shown_for_album_side_fixes(window, code):
    page = window.album
    page.set_learning_status({}, NextStep(code, 'Corrige', 'Fix it', 'go_album', 'a.wav'))
    assert page.learning_hint.isVisibleTo(page)
    assert 'Fix it' in page.learning_hint_text.text() or 'Corrige' in page.learning_hint_text.text()


@pytest.mark.parametrize('lang', ['fr', 'en'])
def test_learning_tooltip_status_error_and_reference_hint_follow_language(window, monkeypatch, lang):
    from mastering_lab import album_studio_ui, ui_language
    monkeypatch.setattr(ui_language, 'get_language', lambda: lang)
    monkeypatch.setattr(album_studio_ui, 'get_language', lambda: lang)
    window._language_changed(lang)
    tip = window.workspace.tabToolTip(window.workspace.indexOf(window.learning))
    hint = window.album.reference_hint.text()
    assert 'LEARNING' in hint and 'guider le choix du prémix puis' not in hint
    if lang == 'en':
        assert tip == 'Songs you love and the good-everywhere check.' and 'now live in the LEARNING tab' in hint
    else:
        assert 'bon partout' in tip and 'maintenant dans l’onglet LEARNING' in hint
    monkeypatch.setattr(window.album, 'set_learning_status',
                        lambda *a: (_ for _ in ()).throw(RuntimeError('boom')))
    window._learning_status_changed({'tracks': {}, 'next_step': None})
    message = window.statusBar().currentMessage()
    assert 'boom' in message
    assert message.startswith('LEARNING status not shown' if lang == 'en' else 'Statut LEARNING non affiché')


def test_readme_and_package_agree_with_the_app_version():
    # Final review M9: README and pyproject never contradict the app version.
    import re
    from pathlib import Path
    from mastering_lab.version import APP_VERSION
    repo = Path(__file__).resolve().parents[1]
    py = (repo / 'pyproject.toml').read_text(encoding='utf-8')
    assert re.search(r'^version = "([^"]+)"', py, re.M).group(1) == APP_VERSION
    readme = (repo / 'README.md').read_text(encoding='utf-8')
    assert f'**v{APP_VERSION}**' in readme and f'`{APP_VERSION}`' in readme
    assert '0.29.1' not in readme
