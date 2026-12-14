"""v0.34 Task 5: Enhance in the album pipeline (reuse signature, worker wiring)."""
import json
from pathlib import Path

import soundfile as sf
import numpy as np

from mastering_lab.album_stem_pipeline import can_reuse_master, source_signature


def _stereo_row(tmp_path):
    src = tmp_path / 'song.wav'
    sf.write(str(src), np.zeros((4800, 2)), 48000)
    master = tmp_path / 'master.wav'
    sf.write(str(master), np.zeros((4800, 2)), 48000)
    result = {'status': 'qc_pass', 'file': str(master),
              'album_source_signature': source_signature(src, 'stereo'),
              'album_auto_cleanup_enabled': False}
    return {'path': str(src), 'kind': 'stereo', 'status': 'qc_pass', 'result': result}


def test_reuse_requires_same_enhance_signature(tmp_path):
    row = _stereo_row(tmp_path)
    assert can_reuse_master(row)
    assert not can_reuse_master(row, enhance_signature='0.50:abc')
    row['result']['enhance_signature'] = '0.50:abc'
    assert can_reuse_master(row, enhance_signature='0.50:abc')
    assert not can_reuse_master(row, enhance_signature='0.30:abc')
    assert not can_reuse_master(row)


def _worker_run(tmp_path, monkeypatch, enhance, captured):
    from mastering_lab import album_stem_pipeline, auto_master, enhance as enh
    from mastering_lab.album_studio_ui import AlbumBatchWorker

    def fake_master_song(path, target, **kw):
        captured['song'] = kw
        return {'status': 'qc_pass'}

    def fake_stereo(path, target, *, master, **kw):
        captured['master'] = master
        master(path, target, stop=None)
        return {'status': 'qc_pass', 'file': 'x.wav'}

    def fake_reuse(row, **kw):
        captured['reuse'] = kw
        return False

    monkeypatch.setattr(auto_master, 'master_song', fake_master_song)
    monkeypatch.setattr(album_stem_pipeline, 'master_album_stereo', fake_stereo)
    monkeypatch.setattr(album_stem_pipeline, 'can_reuse_master', fake_reuse)
    from mastering_lab import album_export_naming
    monkeypatch.setattr(album_export_naming, 'rename_album_master', lambda r, t: r)
    real_load = enh.load_target

    def spy_load(root):
        captured['load'] = captured.get('load', 0) + 1
        return real_load(root)

    monkeypatch.setattr(enh, 'load_target', spy_load)
    src = tmp_path / 'a.wav'
    src.write_bytes(b'x')
    rows = [(0, {'path': str(src), 'title': 'A', 'kind': 'stereo'}),
            (1, {'path': str(src), 'title': 'B', 'kind': 'stereo'})]
    w = AlbumBatchWorker(rows, tmp_path / 'out', root=tmp_path, enhance=enhance)
    items = []
    w.item.connect(lambda i, s, r, e: items.append((i, s, e)))
    w.run()
    return items


def test_worker_passes_strength_and_target(tmp_path, monkeypatch):
    from mastering_lab import enhance as enh
    cap = {}
    _worker_run(tmp_path, monkeypatch, 'medium', cap)
    assert cap['load'] == 1
    assert cap['song']['enhance'] == 0.5
    assert cap['song']['enhance_target']['sha256'] == enh.load_target(tmp_path)['sha256']
    assert cap['reuse']['enhance_signature'] == enh.signature(0.5, cap['song']['enhance_target'])


def test_worker_off_passes_nothing(tmp_path, monkeypatch):
    cap = {}
    _worker_run(tmp_path, monkeypatch, 'off', cap)
    assert 'enhance' not in cap['song'] and 'enhance_target' not in cap['song']
    assert 'load' not in cap
    assert cap['reuse']['enhance_signature'] == 'off'


def test_worker_unknown_strength_is_off(tmp_path, monkeypatch):
    cap = {}
    _worker_run(tmp_path, monkeypatch, 'bogus', cap)
    assert 'enhance' not in cap['song'] and 'load' not in cap


def test_worker_bad_target_keeps_rows_and_explains(tmp_path, monkeypatch):
    (tmp_path / 'settings').mkdir()
    (tmp_path / 'settings' / 'enhance_target.json').write_text('{}', encoding='utf-8')
    cap = {}
    from mastering_lab import album_studio_ui
    from mastering_lab.album_studio_ui import AlbumBatchWorker
    rows = [(0, {'path': 'a', 'title': 'A', 'kind': 'stereo', 'status': 'qc_pass', 'result': {'file': 'm.wav'}}),
            (1, {'path': 'b', 'title': 'B', 'kind': 'stereo'})]
    w = AlbumBatchWorker(rows, tmp_path / 'out', root=tmp_path, enhance='medium')
    items = []
    w.item.connect(lambda i, s, r, e: items.append((i, s, r, e)))
    w.run()
    assert [i[0] for i in items] == [0, 1]
    assert items[0][1:3] == ('qc_pass', {'file': 'm.wav'})   # finished master kept
    assert items[1][1:3] == ('waiting', None)
    for *_, e in items:
        assert e.startswith('Enhance : cible invalide')
        assert 'Next: fix or delete settings/enhance_target.json, or pick Off.' in e


def test_master_album_with_eq_forwards_enhance(tmp_path, monkeypatch):
    from mastering_lab import album_stem_pipeline, auto_master, ai_fx_intelligence
    got = {}
    out = tmp_path / 'm.wav'
    out.write_bytes(b'x')

    def fake_master_song(path, target, **kw):
        got.update(kw)
        return {'file': str(out), 'status': 'qc_pass'}

    monkeypatch.setattr(auto_master, 'master_song', fake_master_song)
    monkeypatch.setattr(ai_fx_intelligence, 'propose_for_wav',
                        lambda *a, **k: {'summary': 's', 'moves': []})
    album_stem_pipeline.master_album_with_eq(tmp_path / 'a.wav', tmp_path, root=tmp_path, plugin=object(),
                                             enhance=0.3, enhance_target={'sha256': 'z'})
    assert got['enhance'] == 0.3 and got['enhance_target'] == {'sha256': 'z'}
    got.clear()
    album_stem_pipeline.master_album_with_eq(tmp_path / 'a.wav', tmp_path, root=tmp_path, plugin=object())
    assert 'enhance' not in got
