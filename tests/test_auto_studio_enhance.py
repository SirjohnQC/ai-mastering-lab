import json
import os
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from unittest.mock import MagicMock, patch
from PySide6.QtWidgets import QApplication

from mastering_lab import auto_studio_ui, ui_language
from mastering_lab.auto_studio_ui import AutoMasterWorker, AutoStudioPage
from mastering_lab.master_report_i18n import format_master_result

_app = QApplication.instance() or QApplication([])


@pytest.fixture
def page(tmp_path):
    ui_language.set_language('en')
    with patch.object(AutoStudioPage, '_restore'):
        p = AutoStudioPage(tmp_path, MagicMock())
    yield p
    ui_language.set_language('fr')
    p.deleteLater()


def _wav(path):
    sf.write(path, np.zeros((4800, 2), dtype='float32'), 48000)
    return path


def base_result():
    return {'status': 'qc_pass', 'output_lufs': -14.0, 'target_lufs': -14.0,
            'output_true_peak_dbtp': -1.2, 'target_true_peak_dbtp': -1.0,
            'output': {'sample_rate': 48000}, 'file': 'x.wav', 'qc_issues': []}


def test_selector_defaults_to_medium_and_saves(page, tmp_path):
    assert page.master_enhance.currentData() == 'medium'
    page.master_enhance.setCurrentIndex(page.master_enhance.findData('light'))
    saved = json.loads((tmp_path / 'settings' / 'auto_master_settings.json').read_text(encoding='utf-8'))
    assert saved['enhance'] == 'light'


def test_save_preserves_other_keys_and_survives_bad_json(page, tmp_path):
    path = tmp_path / 'settings' / 'auto_master_settings.json'
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps({'other': 1}), encoding='utf-8')
    page.master_enhance.setCurrentIndex(page.master_enhance.findData('off'))
    assert json.loads(path.read_text(encoding='utf-8')) == {'other': 1, 'enhance': 'off'}
    path.write_text('{bad', encoding='utf-8')
    page.master_enhance.setCurrentIndex(page.master_enhance.findData('light'))
    assert json.loads(path.read_text(encoding='utf-8')) == {'enhance': 'light'}


def test_start_passes_enhance_to_worker(page, tmp_path, monkeypatch):
    captured = {}

    class Stub:
        def __init__(self, *a, **kw):
            captured.update(kw)
        def isRunning(self): return False
        class _S:
            def connect(self, *_): pass
        stage = completed = failed = _S()
        def start(self): pass

    monkeypatch.setattr(auto_studio_ui, 'AutoMasterWorker', Stub)
    page._master_input = _wav(tmp_path / 'a.wav')
    page._start_master()
    assert captured['enhance'] == 'medium' and Path(captured['root']) == tmp_path


def test_changing_level_after_master_reenables_and_says_next(page, tmp_path):
    out = _wav(tmp_path / 'out.wav')
    page._master_input = _wav(tmp_path / 'a.wav')
    page._master_result = {'file': str(out)}
    page._master_completed_key = page._master_key()
    page._update_master_button()
    assert not page.master_run.isEnabled()
    page.master_enhance.setCurrentIndex(page.master_enhance.findData('off'))
    assert page.master_run.isEnabled()
    assert page.master_status.text() == 'Next: click ✦ AUTO MASTER to apply the new Enhance setting.'


def _run_worker(monkeypatch, tmp_path, **kw):
    seen = {}
    from mastering_lab import auto_master
    monkeypatch.setattr(auto_master, 'master_song',
                        lambda *a, **k: seen.update(k) or {'status': 'qc_pass'})
    w = AutoMasterWorker(tmp_path / 'a.wav', tmp_path, **kw)
    failures = []
    w.failed.connect(failures.append)
    w.run()
    return seen, failures


def test_worker_passes_target(monkeypatch, tmp_path):
    kw, _ = _run_worker(monkeypatch, tmp_path, enhance='medium', root=tmp_path)
    assert kw['enhance'] == 0.5 and len(kw['enhance_target']['sha256']) == 64


def test_worker_off_calls_plain_master(monkeypatch, tmp_path):
    kw, _ = _run_worker(monkeypatch, tmp_path, enhance='off', root=tmp_path)
    assert 'enhance_target' not in kw and kw.get('enhance', 0.0) == 0.0


@pytest.mark.parametrize('content', ['{bad', None])
def test_worker_bad_target_fails_with_next_step(monkeypatch, tmp_path, content):
    (tmp_path / 'settings').mkdir()
    target = tmp_path / 'settings' / 'enhance_target.json'
    if content is None:
        target.mkdir()   # unreadable as a file: OSError
    else:
        target.write_text(content, encoding='utf-8')
    kw, failures = _run_worker(monkeypatch, tmp_path, enhance='light', root=tmp_path)
    assert not kw
    assert failures and failures[0].startswith('Enhance : cible invalide (')
    assert 'Prochaine étape : corrigez ou supprimez settings/enhance_target.json, ou choisissez Désactivé.' in failures[0]
    assert failures[0].endswith('Next: fix or delete settings/enhance_target.json, or pick Off.')


def test_report_shows_enhance_line():
    r = base_result() | {'enhance': {'summary': {'fr': 'Enhance (Moyen) : x', 'en': 'Enhance (Medium): x'}}}
    assert 'Enhance (Medium): x' in format_master_result(r, 'en')[1]
    assert 'Enhance (Moyen) : x' in format_master_result(r, 'fr')[1]
    assert 'Enhance' not in format_master_result(base_result(), 'en')[1]


def test_selector_is_retranslated_on_language_switch(page):
    assert page.master_enhance.itemText(0) == 'Off'
    ui_language.set_language('fr')
    page._language = 'fr'
    page._apply_language()
    from mastering_lab.enhance import LEVEL_NAMES
    assert page.master_enhance.itemText(0) == LEVEL_NAMES['off'][0]
    assert page.master_enhance.toolTip().startswith('Finition douce')
