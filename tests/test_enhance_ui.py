"""Task 6: ALBUM Enhance selector, saved key, next-step hints and the per-song card line."""
import json
import os

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import pytest
from PySide6.QtWidgets import QApplication, QLabel

from tests.test_premaster_ui import FakeWorker


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def album(qapp, tmp_path, monkeypatch):
    from mastering_lab import album_studio_ui
    monkeypatch.setattr(album_studio_ui, 'get_language', lambda: 'en')
    for sub in ('settings', 'sound/output'):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    p = album_studio_ui.AlbumStudioPage(tmp_path)
    yield p
    p.close()


def _produced(tmp_path, **result_extra):
    master = tmp_path / 'm.wav'
    master.write_bytes(b'x')
    result = {'status': 'qc_pass', 'file': str(master)}
    result.update(result_extra)
    return {'path': str(tmp_path / 'song'), 'title': 'S', 'kind': 'stereo', 'status': 'qc_pass',
            'error': None, 'result': result}


def _current_signature(album, level):
    from mastering_lab import enhance
    return enhance.signature(enhance.STRENGTHS[level], enhance.load_target(album.root))


def test_new_album_defaults_to_medium(album):
    assert album.enhance.currentData() == 'medium'
    assert [album.enhance.itemData(i) for i in range(3)] == ['off', 'light', 'medium']
    assert [album.enhance.itemText(i) for i in range(3)] == ['Off', 'Light', 'Medium']
    assert 'Medium is half of Mixea.' in album.enhance.toolTip()
    assert not album.enhance_next.isVisibleTo(album)


def test_existing_album_without_key_is_off_and_says_new(qapp, tmp_path, monkeypatch):
    from mastering_lab import album_studio_ui
    monkeypatch.setattr(album_studio_ui, 'get_language', lambda: 'en')
    (tmp_path / 'settings').mkdir(parents=True)
    (tmp_path / 'sound/output').mkdir(parents=True)
    track = _produced(tmp_path)
    (tmp_path / 'settings' / 'album_project.json').write_text(json.dumps(
        {'schema': 1, 'album': 'A', 'tracks': [track]}), encoding='utf-8')
    p = album_studio_ui.AlbumStudioPage(tmp_path)
    try:
        assert p.enhance.currentData() == 'off'
        assert p.enhance_next.isVisibleTo(p)
        assert p.enhance_next.text() == 'New: Enhance. Pick Medium and click ✦ Auto Produce Album.'
        assert p._enhance_card_text(track) == ('', '')   # nothing goes out of date on its own
    finally:
        p.close()


def test_unknown_saved_value_becomes_off(qapp, tmp_path, monkeypatch):
    from mastering_lab import album_studio_ui
    (tmp_path / 'settings').mkdir(parents=True)
    (tmp_path / 'sound/output').mkdir(parents=True)
    (tmp_path / 'settings' / 'album_project.json').write_text(json.dumps(
        {'schema': 1, 'album': 'A', 'tracks': [], 'album_enhance': 'extreme'}), encoding='utf-8')
    p = album_studio_ui.AlbumStudioPage(tmp_path)
    try:
        assert p.enhance.currentData() == 'off'
    finally:
        p.close()


def test_changing_saves_marks_songs_stale_and_shows_next(album, tmp_path):
    album.enhance.setCurrentIndex(album.enhance.findData('off'))
    album._enhance_loaded = 'off'   # as if the album had been loaded with Off
    track = _produced(tmp_path, enhance_signature='off')
    album.project['tracks'] = [track]
    album._refresh()
    assert album._enhance_card_text(track) == ('', '')
    album.enhance.setCurrentIndex(album.enhance.findData('medium'))
    saved = json.loads((tmp_path / 'settings' / 'album_project.json').read_text(encoding='utf-8'))
    assert saved['album_enhance'] == 'medium'
    assert album.enhance_next.isVisibleTo(album)
    assert album.enhance_next.text() == 'Next: click ✦ Auto Produce Album to apply Enhance.'
    assert album._enhance_card_text(track) == ('Enhance out of date (setting changed)',
                                               'Next: click ✦ Auto Produce Album.')
    texts = [w.text() for w in album.findChildren(QLabel) if w.objectName() == 'enhanceSummary']
    assert texts == ['Enhance out of date (setting changed)\nNext: click ✦ Auto Produce Album.']
    # back to the loaded value: the hint hides again
    album.enhance.setCurrentIndex(album.enhance.findData('off'))
    assert not album.enhance_next.isVisibleTo(album)


def test_run_passes_enhance_and_hides_hint(album, tmp_path, monkeypatch):
    from mastering_lab import album_studio_ui
    album.project['tracks'] = [_produced(tmp_path, enhance_signature='off')]
    album.enhance.setCurrentIndex(album.enhance.findData('light'))
    assert album.enhance_next.isVisibleTo(album)
    FakeWorker.made = []
    monkeypatch.setattr(album_studio_ui, 'AlbumBatchWorker', FakeWorker)
    album._run()
    assert FakeWorker.made[-1].kw['enhance'] == 'light'
    assert not album.enhance_next.isVisibleTo(album)


def test_card_shows_summary_when_current(album, tmp_path):
    sig = _current_signature(album, 'medium')
    track = _produced(tmp_path, enhance_signature=sig,
                      enhance={'summary': {'fr': 'Enhance : moyen', 'en': 'Enhance: medium'}})
    assert album._enhance_card_text(track) == ('Enhance: medium', '')
    assert album._enhance_card_text({'path': 'x', 'status': 'pending', 'result': None}) == ('', '')


def test_bad_target_does_not_crash_card(album, tmp_path):
    (tmp_path / 'settings' / 'enhance_target.json').write_text('{ not json', encoding='utf-8')
    track = _produced(tmp_path, enhance_signature='off')
    assert album._enhance_card_text(track) == ('', '')
    album.project['tracks'] = [track]
    album._refresh()


def test_run_with_bad_target_warns_and_keeps_project(album, tmp_path, monkeypatch):
    from mastering_lab import album_studio_ui
    (tmp_path / 'settings' / 'enhance_target.json').write_text('{}', encoding='utf-8')
    track = _produced(tmp_path)
    album.project['tracks'] = [track]
    shown = []
    monkeypatch.setattr(album_studio_ui.QMessageBox, 'warning',
                        lambda *a, **k: shown.append(a[-1]))
    album.enhance.setCurrentIndex(album.enhance.findData('medium'))
    album._run()
    assert getattr(album, '_worker', None) is None
    assert len(shown) == 1 and 'Next: fix or delete settings/enhance_target.json, or pick Off.' in shown[0]
    assert album.project['tracks'][0]['result'] == track['result']


def test_off_with_bad_target_still_flags_enhanced_song_stale(album, tmp_path):
    (tmp_path / 'settings' / 'enhance_target.json').write_text('{}', encoding='utf-8')
    album._enhance_target_cache = None
    album.enhance.setCurrentIndex(album.enhance.findData('off'))
    track = _produced(tmp_path, enhance_signature='enhance:0.5:abc')
    assert album._enhance_card_text(track)[0] == 'Enhance out of date (setting changed)'
