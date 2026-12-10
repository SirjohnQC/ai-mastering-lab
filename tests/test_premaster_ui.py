"""Task 11: ALBUM pre-master switch, "What was done" lines, LEARNING Before/After and verdict."""
import json
import os
from pathlib import Path

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import numpy as np
import pytest
import soundfile as sf
from PySide6.QtWidgets import QApplication

from mastering_lab.learning_state import load_state, premaster_record, save_state
from mastering_lab.release_report import what_was_done
from tests.test_learning_ui import FakePlayer
from tests.test_learning_ui_release import page_for, setup


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


# ---- sample pre-master report (Task 9 shape) ------------------------------------------------
def sample_report(before=None, after=None, hermes=None):
    return {
        'version': 'r1', 'enabled': True, 'mode': 'full',
        'hermes': hermes or {'mode': 'fallback', 'reason': 'Ollama is off', 'fallback_stems': {}},
        'stems': {
            'Bass': {'role': 'bass', 'applied': [
                {'id': 'B:high_cut', 'action': 'high_cut', 'params': {'hz': 1000, 'slope': 24},
                 'plugin': 'FabFilter Pro-Q 4', 'real': True, 'family': 'cut',
                 'reason_en': 'Nothing musical above 1 kHz.', 'reason_fr': 'Rien au-dessus de 1 kHz.'},
                {'id': 'B:sat', 'action': 'saturation',
                 'params': {'style': 'tube', 'drive': 1.2, 'mix': 0.5, 'band': 'low'},
                 'plugin': 'FabFilter Saturn 2', 'real': False, 'standin_for': 'FabFilter Saturn 2',
                 'family': 'saturation', 'reason_en': 'Tube warmth.', 'reason_fr': 'Chaleur.'}],
                'dropped': [{'family': 'dynamics', 'reason_en': 'did no measurable job',
                             'reason_fr': 'aucun effet mesurable'}],
                'failed': [], 'hermes_reasons': {'B:sat': '<b>Warm</b> it up'}},
            'Drums': {'role': 'drums', 'applied': [], 'dropped': [], 'failed': [], 'hermes_reasons': {}},
        },
        'mix_judge': {}, 'before_wav': before, 'after_wav': after, 'deesser_stems': [],
        'signature': 'sig', 'seconds': 1.0,
    }


def test_what_was_done_premaster_lines_both_languages():
    items = what_was_done({'album_premaster': sample_report(), 'album_selected_candidate': 'balanced'})
    en = [e for _, e in items]
    fr = [f for f, _ in items]
    assert en[0] == 'Bass – FabFilter Pro-Q 4: high cut 1 kHz — "Nothing musical above 1 kHz."'
    assert en[1].startswith('Bass – stand-in for FabFilter Saturn 2: ')
    assert en[1].endswith(' — "<b>Warm</b> it up"')  # Hermes reason, stored verbatim
    assert 'Tried, not kept: Bass dynamics (did no measurable job)' in en
    assert 'Hermes not used: Ollama is off' in en
    assert en.index('Hermes not used: Ollama is off') < en.index('Chosen mix: balanced')
    assert fr[1].startswith('Bass – substitut de FabFilter Saturn 2 : ')
    assert any(f.startswith('Essayé, pas gardé : Bass') and 'aucun effet mesurable' in f for f in fr)
    assert 'Hermes non utilisé : Ollama is off' in fr
    assert not any('Drums' in e for e in en)


def test_what_was_done_premaster_off_and_partial():
    off = {'enabled': True, 'mode': 'none', 'error': 'RuntimeError: boom', 'hermes': {}, 'stems': {}}
    en = [e for _, e in what_was_done({'album_premaster': off})]
    assert en == ['Pre-master off for this song: RuntimeError: boom']
    assert what_was_done({'album_premaster': {'enabled': False}}) == []
    partial = sample_report(hermes={'mode': 'partial', 'fallback_stems': {'Bass': 'bad answer'}})
    en = [e for _, e in what_was_done({'album_premaster': partial})]
    assert 'Hermes not used for Bass: bad answer' in en
    assert not any(e.startswith('Hermes not used:') for e in en)


# ---- ALBUM switch -----------------------------------------------------------------------------
@pytest.fixture
def album(qapp, tmp_path, monkeypatch):
    from mastering_lab import album_studio_ui
    monkeypatch.setattr(album_studio_ui, 'get_language', lambda: 'en')
    for sub in ('settings', 'sound/output'):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    p = album_studio_ui.AlbumStudioPage(tmp_path)
    yield p
    p.close()


class _Sig:
    def connect(self, *_):
        pass


class FakeWorker:
    made = []

    def __init__(self, rows, target, parent=None, **kw):
        self.rows, self.kw = rows, kw
        self.item = self.stage = self.done = self.finished = _Sig()
        FakeWorker.made.append(self)

    def start(self):
        pass

    def isRunning(self):
        return False


def test_switch_default_on_and_worker_gets_premaster(album, tmp_path, monkeypatch):
    from mastering_lab import album_studio_ui
    assert album.premaster.isChecked()
    assert album.premaster.isVisibleTo(album)  # above the advanced settings, not hidden
    assert album.premaster.text() == 'AI pre-master per stem (EQ and fixes on your plugins)'
    assert album.production_flow.text() == 'Analyze stems → AI pre-master → Mix → Master → QC'
    assert 'The AI pre-master already EQs each stem.' in album.album_eq.toolTip()
    assert not album.premaster_next.isVisibleTo(album)
    album.project['tracks'] = [{'path': str(tmp_path / 'song'), 'title': 'S', 'kind': 'stems',
                                'status': 'waiting', 'result': None, 'error': None}]
    FakeWorker.made = []
    monkeypatch.setattr(album_studio_ui, 'AlbumBatchWorker', FakeWorker)
    album._run()
    assert FakeWorker.made[-1].kw['premaster'] is True
    assert Path(FakeWorker.made[-1].kw['root']) == tmp_path


def test_unchecking_saves_and_shows_next_step(album, tmp_path):
    album.premaster.setChecked(False)
    saved = json.loads((tmp_path / 'settings' / 'album_project.json').read_text(encoding='utf-8'))
    assert saved['album_premaster_enabled'] is False
    assert 'AI pre-master' not in album.production_flow.text()
    assert album.premaster_next.isVisibleTo(album)
    assert album.premaster_next.text() == 'Next: produce the songs again to apply this change.'
    album.premaster.setChecked(True)
    assert album.production_flow.text() == 'Analyze stems → AI pre-master → Mix → Master → QC'
    saved = json.loads((tmp_path / 'settings' / 'album_project.json').read_text(encoding='utf-8'))
    assert saved['album_premaster_enabled'] is True


def test_saved_off_flag_is_respected(qapp, tmp_path, monkeypatch):
    from mastering_lab import album_studio_ui
    monkeypatch.setattr(album_studio_ui, 'get_language', lambda: 'en')
    (tmp_path / 'settings').mkdir(parents=True)
    (tmp_path / 'settings' / 'album_project.json').write_text(json.dumps(
        {'schema': 1, 'album': 'A', 'tracks': [], 'album_premaster_enabled': False}), encoding='utf-8')
    p = album_studio_ui.AlbumStudioPage(tmp_path)
    assert not p.premaster.isChecked()
    p.close()


def test_worker_passes_root_and_signature(tmp_path, monkeypatch):
    from mastering_lab import album_stem_pipeline, premaster
    from mastering_lab.album_studio_ui import AlbumBatchWorker
    folder = tmp_path / 'song'
    folder.mkdir()
    seen = {}

    def reuse(row, **kw):
        seen['reuse'] = kw
        return False

    def master(path, target, **kw):
        seen['master'] = kw
        return {'status': 'qc_pass'}

    sig_calls = []

    def sig(f, root, *, hermes=True):
        sig_calls.append((Path(f), Path(root), hermes))
        return 'abc'

    monkeypatch.setattr(album_stem_pipeline, 'can_reuse_master', reuse)
    monkeypatch.setattr(album_stem_pipeline, 'master_stem_folder', master)
    monkeypatch.setattr(premaster, 'signature_for', sig)
    rows = [(0, {'path': str(folder), 'title': 'S', 'kind': 'stems'})]
    w = AlbumBatchWorker(rows, tmp_path / 'out', premaster=True, root=tmp_path)
    w.run()
    assert sig_calls == [(folder, tmp_path, True)]
    assert seen['reuse']['premaster'] is True and seen['reuse']['premaster_signature'] == 'abc'
    assert seen['master']['premaster'] is True and Path(seen['master']['root']) == tmp_path

    def broken(*a, **k):
        raise OSError('no calibration file')

    monkeypatch.setattr(premaster, 'signature_for', broken)
    w = AlbumBatchWorker(rows, tmp_path / 'out', premaster=True, root=tmp_path)
    w.run()
    assert seen['reuse']['premaster_signature'] is None

    sig_calls.clear()
    monkeypatch.setattr(premaster, 'signature_for', sig)
    w = AlbumBatchWorker(rows, tmp_path / 'out', premaster=False, root=tmp_path)
    w.run()
    assert sig_calls == []
    assert seen['reuse']['premaster'] is False and seen['master']['premaster'] is False


# ---- LEARNING Before/After and the record -----------------------------------------------------
def _wav(path):
    sf.write(str(path), np.zeros((2205, 2), dtype=np.float32) + 0.01, 22050)
    return str(path)


def test_before_after_buttons_only_when_both_wavs(tmp_path, qapp):
    track, h, reports = setup(tmp_path, result_extra={
        'album_premaster': sample_report(before=_wav(tmp_path / 'b.wav'), after=str(tmp_path / 'gone.wav'))})
    page = page_for(tmp_path, reports)
    block = page.blocks[track['path']]
    assert block.before_button.isHidden() and block.after_button.isHidden()
    page.close()


def test_before_after_play_and_verdict(tmp_path, qapp):
    before, after = _wav(tmp_path / 'b.wav'), _wav(tmp_path / 'a.wav')
    track, h, reports = setup(tmp_path, result_extra={'album_premaster': sample_report(before, after)})
    page = page_for(tmp_path, reports)
    block = page.blocks[track['path']]
    assert not block.before_button.isHidden() and not block.after_button.isHidden()
    assert block.before_button.text() == '▶ Before' and block.after_button.text() == '▶ After'
    assert block.premaster_caption.text() == '(same loudness)'
    player = FakePlayer()
    page._player_factory = lambda: player
    block.after_button.click()
    assert {k: str(v) for k, v in player.pair.items()} == {'before': before, 'after': after}
    assert player.current == 'after' and player.playing
    record = premaster_record(load_state(tmp_path), track['path'], h)
    assert record is not None and record['owner_verdict'] is None
    assert 'before_wav' not in record and 'after_wav' not in record
    assert record['stems']['Bass']['hermes_reasons']['B:sat'] == '<b>Warm</b> it up'
    block.prefer_buttons['after'].click()
    assert premaster_record(load_state(tmp_path), track['path'], h)['owner_verdict'] == 'after'
    page.set_language('fr')
    assert block.before_button.text() == '▶ Avant' and block.premaster_caption.text() == '(même volume)'
    page.close()


def test_hermes_reason_never_rendered_as_rich_text(tmp_path, qapp):
    from PySide6.QtCore import Qt
    track, h, reports = setup(tmp_path, result_extra={'album_premaster': sample_report()})
    page = page_for(tmp_path, reports)
    block = page.blocks[track['path']]
    assert block.done_label.textFormat() == Qt.PlainText
    assert '<b>Warm</b> it up' in block.done_label.text()
    page.close()


def test_record_stored_once_per_master(tmp_path, qapp):
    track, h, reports = setup(tmp_path, result_extra={'album_premaster': sample_report()})
    page = page_for(tmp_path, reports)
    state = load_state(tmp_path)
    state['premaster'][track['path']][h]['owner_verdict'] = 'same'
    save_state(tmp_path, state)
    page.refresh()  # an existing record for this master is never overwritten
    assert premaster_record(load_state(tmp_path), track['path'], h)['owner_verdict'] == 'same'
    page.close()


# ---- fix round 1: R19 song-card summary + next step, R21 hint toggles back --------------------
def test_hint_hides_when_switch_returns_to_loaded_value(album):
    assert album.premaster.isChecked()
    album.premaster.setChecked(False)
    assert album.premaster_next.isVisibleTo(album)
    album.premaster.setChecked(True)
    assert not album.premaster_next.isVisibleTo(album)


def _produced(tmp_path, report, status='qc_pass'):
    master = tmp_path / 'm.wav'
    master.write_bytes(b'x')
    return {'path': str(tmp_path / 'song'), 'title': 'S', 'kind': 'stems', 'status': status, 'error': None,
            'result': {'status': status, 'file': str(master), 'album_premaster': report}}


def test_song_card_premaster_summary_and_next_step(album, tmp_path):
    from PySide6.QtWidgets import QLabel
    report = sample_report(_wav(tmp_path / 'b.wav'), _wav(tmp_path / 'a.wav'))
    track = _produced(tmp_path, report)
    summary, nxt = album._premaster_card_text(track)
    assert summary == 'Pre-master: 2 fixes on 1 stems · Hermes not used · 1 stand-ins'
    assert nxt == 'Next: listen to Before/After in LEARNING, then Check & export.'
    album.project['tracks'] = [track]
    album._refresh()
    texts = [w.text() for w in album.findChildren(QLabel) if w.objectName() == 'premasterSummary']
    assert texts == ['\n'.join((summary, nxt))]
    # A more urgent LEARNING step for this song wins: no competing next step.
    album._learning_tracks = {track['path']: 'release_blocked'}
    assert album._premaster_card_text(track) == (summary, '')
    album._learning_tracks = {}
    # A failed QC wins too.
    bad = _produced(tmp_path, report, status='error')
    assert album._premaster_card_text(bad)[1] == ''
    # No wavs: summary only.
    assert album._premaster_card_text(_produced(tmp_path, sample_report()))[1] == ''


def test_song_card_premaster_modes(album, tmp_path, monkeypatch):
    from mastering_lab import album_studio_ui
    hermes = sample_report(hermes={'mode': 'hermes', 'fallback_stems': {}})
    assert 'Hermes decided ·' in album._premaster_card_text(_produced(tmp_path, hermes))[0]
    partial = sample_report(hermes={'mode': 'partial', 'fallback_stems': {'Bass': 'x'}})
    assert 'Hermes decided some stems' in album._premaster_card_text(_produced(tmp_path, partial))[0]
    off = {'enabled': True, 'mode': 'none', 'error': 'boom'}
    assert album._premaster_card_text(_produced(tmp_path, off)) == ('Pre-master off for this song', '')
    assert album._premaster_card_text(_produced(tmp_path, {'enabled': False})) == ('', '')
    monkeypatch.setattr(album_studio_ui, 'get_language', lambda: 'fr')
    fr = album._premaster_card_text(_produced(tmp_path, hermes))[0]
    assert fr == 'Pré-master : 2 corrections sur 1 stems · Hermes a décidé · 1 substituts'


def test_what_was_done_lists_a_dropped_notch_with_its_hz():
    rep = sample_report()
    rep['stems']['Bass']['dropped'] = [{'family': 'notch', 'id': 'B:notch:2', 'hz': 1482.0,
                                        'reason_en': 'The ring at 1482 Hz only fell 0.8 dB (needs 1 dB).',
                                        'reason_fr': 'La resonance a 1482 Hz ...'}]
    items = what_was_done({'album_premaster': rep, 'album_selected_candidate': 'balanced'})
    en = [e for _, e in items]
    fr = [f for f, _ in items]
    assert 'Tried, not kept: Bass notch 1482 Hz (The ring at 1482 Hz only fell 0.8 dB (needs 1 dB).)' in en
    assert any(f.startswith('Essayé, pas gardé : Bass creux 1482 Hz') for f in fr)


def test_close_never_destroys_a_running_album_worker(album, monkeypatch):
    # Final review I2: a worker still inside a pre-master is kept alive (orphaned), not destroyed.
    import threading
    from PySide6.QtCore import QThread
    from mastering_lab import album_studio_ui, plugin_check_worker
    release = threading.Event()

    class Stuck(QThread):
        def __init__(self, parent):
            super().__init__(parent)
            self.cancelled = False

        def cancel(self):
            self.cancelled = True           # a hung host ignores it for a while

        def run(self):
            release.wait(10)
    w = Stuck(album)
    album._worker = w
    w.start()
    monkeypatch.setattr(album_studio_ui.AlbumStudioPage, 'SHUTDOWN_WAIT_MS', 100)
    try:
        album.shutdown()
        assert w.cancelled
        assert w.isRunning() and w.parent() is None
        assert w in plugin_check_worker._ORPHANS
    finally:
        release.set()
        w.wait(5000)
        if w in plugin_check_worker._ORPHANS:
            plugin_check_worker._ORPHANS.remove(w)
