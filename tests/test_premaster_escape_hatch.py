"""v0.33 Task 6: the escape hatch, "produce this song without the pre-master" after Before."""
import json
from pathlib import Path

import pytest

from mastering_lab.learning_state import (next_step, premaster_record, set_premaster_verdict, set_rating,
                                          store_check, store_premaster_record)
from tests.test_learning_state import _lib, _proj, _row, _state, _verdict
from tests.test_premaster_pipeline import FakePremaster, Mixer, _real_modules, _run, song  # noqa: F401
from tests.test_premaster_ui import FakeWorker, _produced, album, qapp, sample_report  # noqa: F401

FR_STEP = 'Chanson 1 : le pré-master te semblait moins bon. Produis cette chanson sans lui.'
EN_STEP = 'Song 1: the pre-master sounded worse to you. Produce this song without it.'


# ---- LEARNING Next step -------------------------------------------------------------------
def _passing(path='A', h='hA', *, verdict='before', enabled=True, row=None):
    s = _state()
    set_rating(s, path, h, 'headphones', 5)
    set_rating(s, path, h, 'earbuds', 5)
    store_check(s, path, _verdict(h))
    store_premaster_record(s, path, h, {'enabled': enabled, 'mode': 'full'} if enabled else {'enabled': False})
    if verdict:
        assert set_premaster_verdict(s, path, h, verdict)
    return s, _proj(row or _row(path))


def test_next_step_offers_no_premaster_after_before_verdict():
    s, proj = _passing()
    step = next_step(_lib(), proj, s, analyzing=None, hashes={'A': 'hA'})
    assert step.code == 'premaster_worse'
    assert (step.fr, step.en) == (FR_STEP, EN_STEP)
    assert step.action == 'produce_no_premaster' and step.track == 'A'
    # Placed before the release rules: it wins over "checking for upload".
    step = next_step(_lib(), proj, s, analyzing=None, hashes={'A': 'hA'}, report_key='k')
    assert step.code == 'premaster_worse'
    # Numbered by album position: the second song.
    s2, _ = _passing('B', 'hB')
    store_check(s2, 'A', _verdict('hA'))
    set_rating(s2, 'A', 'hA', 'headphones', 5)
    set_rating(s2, 'A', 'hA', 'earbuds', 5)
    step = next_step(_lib(), _proj(_row('A'), _row('B')), s2, analyzing=None, hashes={'A': 'hA', 'B': 'hB'})
    assert step.en.startswith('Song 2:') and step.fr.startswith('Chanson 2 :') and step.track == 'B'
    from mastering_lab.learning_ui_text import ACTIONS
    assert ACTIONS['produce_no_premaster'] == ('Produire sans pré-master', 'Produce without pre-master')


@pytest.mark.parametrize('verdict', ['after', 'same', None])
def test_no_offer_for_after_or_same(verdict):
    s, proj = _passing(verdict=verdict)
    assert next_step(_lib(), proj, s, analyzing=None, hashes={'A': 'hA'}).code == 'done'


def test_no_offer_when_already_off():
    row = dict(_row(), premaster_off=True)
    s, proj = _passing(row=row)
    assert next_step(_lib(), proj, s, analyzing=None, hashes={'A': 'hA'}).code == 'done'
    # A master made without the pre-master has nothing to "produce without".
    s, proj = _passing(enabled=False)
    s['premaster']['A']['hA']['owner_verdict'] = 'before'
    assert next_step(_lib(), proj, s, analyzing=None, hashes={'A': 'hA'}).code == 'done'


# ---- worker and reuse --------------------------------------------------------------------
def test_worker_passes_per_row_premaster(tmp_path, monkeypatch):
    from mastering_lab import album_stem_pipeline, premaster
    from mastering_lab.album_studio_ui import AlbumBatchWorker
    on, off = tmp_path / 'on', tmp_path / 'off'
    on.mkdir()
    off.mkdir()
    reuse, master, sigs = {}, {}, []

    def fake_reuse(row, **kw):
        reuse[row['title']] = kw
        return False

    def fake_master(path, target, **kw):
        master[Path(path).name] = kw
        return {'status': 'qc_pass'}

    def sig(folder, root, *, hermes=True):
        sigs.append(Path(folder).name)
        return 'abc'

    monkeypatch.setattr(album_stem_pipeline, 'can_reuse_master', fake_reuse)
    monkeypatch.setattr(album_stem_pipeline, 'master_stem_folder', fake_master)
    monkeypatch.setattr(premaster, 'signature_for', sig)
    rows = [(0, {'path': str(on), 'title': 'on', 'kind': 'stems'}),
            (1, {'path': str(off), 'title': 'off', 'kind': 'stems', 'premaster_off': True})]
    AlbumBatchWorker(rows, tmp_path / 'out', premaster=True, root=tmp_path).run()
    assert master['on']['premaster'] is True and master['off']['premaster'] is False
    assert not master['on'].get('premaster_off_for_song') and master['off']['premaster_off_for_song'] is True
    assert reuse['on']['premaster'] is True and reuse['on']['premaster_signature'] == 'abc'
    assert reuse['off']['premaster'] is False and reuse['off']['premaster_signature'] is None
    assert sigs == ['on']
    # Album switch off: the album reason wins, the song is not marked "off for this song".
    master.clear()
    AlbumBatchWorker(rows, tmp_path / 'out', premaster=False, root=tmp_path).run()
    assert master['off']['premaster'] is False and not master['off'].get('premaster_off_for_song')


def test_can_reuse_master_off_row_rejects_premastered_master(song):
    from mastering_lab.album_stem_pipeline import can_reuse_master
    tmp, folder = song
    on = _run(tmp, folder, Mixer(), premaster=True, premaster_fn=FakePremaster())
    on.setdefault('album_vocal_status', 'ok')
    row = {'kind': 'stems', 'path': str(folder), 'status': 'qc_pass', 'result': on, 'premaster_off': True}
    assert can_reuse_master(row, premaster=True, premaster_signature='sig1')  # sanity: reusable when on
    assert not can_reuse_master(row, premaster=False)                        # what the worker passes
    # R18: the off-for-song master stores its own report, and is reused while the song stays off.
    fake = FakePremaster()
    off = _run(tmp, folder, Mixer(), premaster_fn=fake, premaster_off_for_song=True)
    assert fake.calls == []
    assert off['album_premaster'] == {'enabled': False, 'off_for_song': True}
    assert off['album_premaster_signature'] is None
    row = {'kind': 'stems', 'path': str(folder), 'status': 'qc_pass', 'result': off, 'premaster_off': True}
    assert can_reuse_master(row, premaster=False)
    assert not can_reuse_master(row, premaster=True, premaster_signature='sig1')  # turned back on


def test_hidden_artifacts_says_off_for_this_song():
    from mastering_lab.release_report import hidden_artifacts
    click = {'code': 'click', 'severity': 'warn', 'fr': 'clic', 'en': 'click', 'times': [[3.0, 3.1]]}
    row = hidden_artifacts({'file': 'm.wav', 'album_premaster': {'enabled': False, 'off_for_song': True}},
                           [click])
    assert row['state'] == 'not_checked'
    assert row['reason'] == (
        'pré-master désactivé pour cette chanson (tu as préféré Avant) : les stems n\'ont pas été vérifiés, '
        'écoute-les toi-même avant la sortie',
        'pre-master off for this song (you preferred Before): the stems were not checked, '
        'listen to them yourself before release')
    assert 'ALBUM' not in row['reason'][0] and 'ALBUM' not in row['reason'][1]   # R32: not the switch
    assert [line['en'] for line in row['lines']] == ['Master: click']   # the master check still runs
    album_off = hidden_artifacts({'album_premaster': {'enabled': False}}, None)
    assert album_off['reason'][1] == 'the AI pre-master is off for this album: turn it on in ALBUM, then produce again'


# ---- ALBUM: request, turn back on, the card --------------------------------------------------
def _saved_row(tmp_path):
    saved = json.loads((tmp_path / 'settings' / 'album_project.json').read_text(encoding='utf-8'))
    return saved['tracks'][0]


def test_back_on_clears_flag_and_new_master_has_no_before_offer(album, tmp_path, monkeypatch):
    runs = []
    monkeypatch.setattr(album, '_run', lambda: runs.append(1))
    track = _produced(tmp_path, sample_report())
    album.project['tracks'] = [track]
    album.request_without_premaster(track['path'])
    assert track['premaster_off'] is True and track['force_reproduce'] is True
    assert _saved_row(tmp_path)['premaster_off'] is True
    assert runs == [1]                                  # idle: produced now
    album.request_without_premaster('missing')          # unknown song: nothing happens
    assert runs == [1]
    # The song was produced without it (R18 report), then the owner turns it back on.
    track.pop('force_reproduce')
    track['result'] = _produced(tmp_path, {'enabled': False, 'off_for_song': True})['result']
    album.premaster_back_on(track['path'])
    assert 'premaster_off' not in track and track['force_reproduce'] is True
    saved = _saved_row(tmp_path)
    assert 'premaster_off' not in saved and saved['force_reproduce'] is True
    assert runs == [1]                                  # not run: the card says produce again
    assert album._premaster_card_text(track) == (
        'Pre-master out of date (plugins or rules changed)',
        'Next: produce again to apply the AI pre-master.')
    album.premaster_back_on('missing')                  # unknown song: nothing happens
    # Review Focus 5: "Before" was for master A; the new master B has no verdict: no offer.
    s, _ = _passing('A', 'hA')
    store_premaster_record(s, 'A', 'hB', {'enabled': True, 'mode': 'full'})
    store_check(s, 'A', _verdict('hB'))
    set_rating(s, 'A', 'hB', 'headphones', 5)
    set_rating(s, 'A', 'hB', 'earbuds', 5)
    assert premaster_record(s, 'A', 'hA')['owner_verdict'] == 'before'
    assert next_step(_lib(), _proj(_row()), s, analyzing=None, hashes={'A': 'hB'}).code == 'done'


def test_stale_line_respects_row_off(album, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QPushButton
    from mastering_lab import album_studio_ui
    assert album.premaster.isChecked()
    # Flag set, the pre-mastered master is still the current one: produce again without it.
    on = dict(_produced(tmp_path, sample_report()), premaster_off=True)
    assert album._premaster_card_text(on) == (
        'This master has the AI pre-master; it is now off for this song',
        'Next: produce again to master without the AI pre-master.')
    # Produced without it for this song: never "out of date", says why, offers to turn it back on.
    off = dict(_produced(tmp_path, {'enabled': False, 'off_for_song': True}), premaster_off=True)
    assert album._premaster_card_text(off) == ('Pre-master off for this song (you preferred Before)',
                                               'Next: check it in LEARNING, then Check & export.')
    album._learning_tracks = {off['path']: 'release_blocked'}      # a more urgent step wins
    assert album._premaster_card_text(off)[1] == ''
    album._learning_tracks = {}
    album.project['tracks'] = [off]
    album._refresh()
    buttons = [b for b in album.findChildren(QPushButton) if b.objectName() == 'premasterBackOn']
    assert [b.text() for b in buttons] == ['Turn it back on']
    buttons[0].click()
    assert 'premaster_off' not in album.project['tracks'][0]
    # Album switch off: the album's own switch is what matters, no per-song line or button.
    album.project['tracks'][0]['premaster_off'] = True
    album.premaster.setChecked(False)
    assert album._premaster_card_text(off) == ('', '')
    album._refresh()
    card = album.track_list.itemWidget(album.track_list.item(0))
    assert not [b for b in card.findChildren(QPushButton) if b.objectName() == 'premasterBackOn']
    album.premaster.setChecked(True)
    # Without the flag the same master is stale while the switch is on.
    plain = _produced(tmp_path, {'enabled': False})
    assert album._premaster_card_text(plain)[0] == 'Pre-master out of date (plugins or rules changed)'
    monkeypatch.setattr(album_studio_ui, 'get_language', lambda: 'fr')
    off = dict(_produced(tmp_path, {'enabled': False, 'off_for_song': True}), premaster_off=True)
    assert album._premaster_card_text(off)[0] == 'Pré-master désactivé pour cette chanson (tu as préféré Avant)'


def test_learning_button_emits_produce_without_premaster(tmp_path, qapp):
    from mastering_lab.learning_state import NextStep
    from mastering_lab.learning_ui import LearningPage
    page = LearningPage(tmp_path, threaded=False)
    got, opened = [], []
    page.produceWithoutPremaster.connect(got.append)
    page.openAlbum.connect(lambda: opened.append(1))
    page.next_step = NextStep('premaster_worse', FR_STEP, EN_STEP, 'produce_no_premaster', 'A')
    page._on_next()
    assert got == ['A'] and opened == [1]
