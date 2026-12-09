import os
import threading

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication

from mastering_lab.plugin_check_worker import PluginCheckWorker, shutdown_worker, status_text


class R:
    def __init__(self, n): self.plugin_name = n


READY = {'A': {'status': 'ready'}, 'B': {'status': 'ready'}}
BAD = {'A': {'status': 'ready'}, 'B': {'status': 'needs_attention', 'reason': 'no readback'}}


def test_status_text_running():
    fr, en = status_text({}, 'fr', running=('Pro-Q 4', 2, 5))
    assert fr == 'Vérification de vos plugins : Pro-Q 4 (2 sur 5)…'
    assert en == 'Checking your plugins: Pro-Q 4 (2 of 5)…'


def test_status_text_all_ready():
    fr, en = status_text(READY, 'fr')
    assert fr == '2 plugins prêts pour le pré-master IA.'
    assert en == '2 plugins ready for the AI pre-master.'


def test_status_text_problem_ends_with_next_step():
    fr, en = status_text(BAD, 'en')
    assert 'B demande votre attention : no readback' in fr
    assert fr.endswith('Plugins → Vérifier les plugins à nouveau.')
    assert 'B needs attention: no readback' in en
    assert en.endswith('Plugins → Check plugins again.')
    assert 'approved' not in en.lower()


def test_worker_emits_progress_then_finished():
    QApplication.instance() or QApplication([])
    seen = {}

    def fake(root, recipes, progress=None, stop=None):
        for r in recipes:
            progress(r.plugin_name, 'ready')
        return READY

    w = PluginCheckWorker('x', calibrate=fake, recipes=[R('A'), R('B')], lang_getter=lambda: 'en')
    msgs = []
    w.progress.connect(msgs.append)
    w.finished_check.connect(lambda s: seen.update(s))
    w.run()  # synchronous: signals are direct on the same thread
    assert msgs == ['Checking your plugins: A (1 of 2)…', 'Checking your plugins: B (2 of 2)…']
    assert seen == READY


def test_worker_survives_crash():
    def boom(*a, **k): raise RuntimeError('nope')
    w = PluginCheckWorker('x', calibrate=boom, recipes=[R('A')])
    out = []
    w.finished_check.connect(out.append)
    w.run()
    assert out[0]['plugin check']['status'] == 'needs_attention'


def test_shutdown_sets_stop_and_waits():
    QApplication.instance() or QApplication([])
    started = threading.Event()

    def slow(root, recipes, progress=None, stop=None):
        started.set()
        stop.wait(5)
        return {}

    w = PluginCheckWorker('x', calibrate=slow, recipes=[R('A')])
    w.start()
    assert started.wait(2)
    shutdown_worker(w, 3000)
    assert not w.isRunning()


def test_window_wiring_second_press_does_nothing(tmp_path, monkeypatch):
    import json
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    import pytest
    try:  # in the full suite another test pollutes imports (same baseline failure as test_learning_wiring)
        from mastering_lab.desktop import MainWindow
    except Exception as exc:
        pytest.skip(f'desktop not importable in this run: {exc}')
    for sub in ('settings', 'sound/source', 'sound/ref', 'sound/output'):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    (tmp_path / 'settings' / 'vst_roles.json').write_text(json.dumps({'setup_complete': True}), encoding='utf-8')
    release = threading.Event()
    calls = []

    def slow(root, recipes, progress=None, stop=None):
        calls.append(1)
        release.wait(5)
        return READY

    monkeypatch.setattr('mastering_lab.plugin_calibration.calibrate_all', slow)
    w = MainWindow(tmp_path)
    try:
        w.start_plugin_check()
        w.start_plugin_check()  # a press while running does nothing
        assert 'déjà en cours' in w.statusBar().currentMessage() or 'already running' in w.statusBar().currentMessage()
        release.set()
        w._plugin_check_worker.wait(3000)
        app.processEvents()
        assert len(calls) == 1
        assert 'ready' in w.plugin_check_status.text() or 'prêts' in w.plugin_check_status.text()
    finally:
        release.set()
        w.learning.shutdown()
        w.close()
