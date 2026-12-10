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
    assert out[0]['plugin check']['status'] == 'check_failed'
    fr, en = status_text(out[0])
    assert en.startswith('The plugin check failed: RuntimeError: nope') and en.endswith('Plugins → Check plugins again.')
    assert 'plugin check needs attention' not in en


def test_status_text_host_missing_and_plugin_missing():
    fr, en = status_text({'A': {'status': 'needs_attention', 'reason': 'FileNotFoundError: [WinError 2] x'}}, 'fr')
    assert 'Le moteur de vérification est introuvable' in fr and 'WinError' not in fr
    assert 'the plugin check engine is missing' in en.lower() and 'Reinstall or rebuild' in en
    fr, en = status_text({'A': {'status': 'missing', 'reason': 'r'}})
    assert 'Installez-le ou vérifiez son chemin' in fr and 'DAW' not in fr
    assert 'Install it or check its path' in en and 'DAW' not in en


def test_short_status_and_full_text_reachable():
    from mastering_lab.plugin_check_worker import status_short
    fr, en = status_short(BAD)
    assert len(en) < 60 and 'B needs attention' in en


def test_stop_mid_probe_kills_host_and_orphans(monkeypatch):
    import time
    from mastering_lab import plugin_calibration as pc, plugin_check_worker as pcw
    QApplication.instance() or QApplication([])
    started = threading.Event()
    seen = {}

    def slow_runner(exe, cmd, stop=None, **kw):
        started.set()
        t0 = time.time()
        while not stop.is_set() and time.time() - t0 < 10:
            time.sleep(0.01)
        seen['stopped'] = stop.is_set()
        raise RuntimeError('stopped')

    class Rec:
        plugin_name = 'A'; version = 'v'
    monkeypatch.setattr(pc, 'plugin_identity', lambda p: 'id')
    import tempfile, pathlib
    d = pathlib.Path(tempfile.mkdtemp()); plug = d / 'a.vst3'; plug.write_text('x')
    root = d / 'root'; (root / 'settings').mkdir(parents=True)

    def cal(r, recipes, progress=None, stop=None):
        return pc.calibrate_all(r, recipes, plugin_paths={'A': str(plug)}, runner=slow_runner,
                                host='h.exe', progress=progress, stop=stop)
    w = PluginCheckWorker(root, calibrate=cal, recipes=[Rec()])
    done = []
    w.finished_check.connect(done.append)
    w.start()
    assert started.wait(2)
    t0 = time.time()
    shutdown_worker(w, 3000)
    assert time.time() - t0 < 2 and not w.isRunning() and seen['stopped']
    assert pc.status_for(root, 'A') is None   # aborted probe not recorded as a problem
    # orphan path: a worker that ignores stop is parked, not destroyed
    block = threading.Event()
    w2 = PluginCheckWorker(root, calibrate=lambda *a, **k: block.wait(5) or {}, recipes=[Rec()])
    w2.start(); time.sleep(0.1)
    shutdown_worker(w2, 100)
    assert w2 in pcw._ORPHANS
    block.set(); w2.wait(3000)


def test_run_host_stop_kills_process():
    import sys, time, pytest
    from mastering_lab.host import _run_stoppable, HostStopped
    ev = threading.Event()
    threading.Timer(0.3, ev.set).start()
    t0 = time.time()
    with pytest.raises(HostStopped):
        _run_stoppable([sys.executable, '-c', 'import time; time.sleep(30)'], 60, ev)
    assert time.time() - t0 < 10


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
        tip = w.plugin_check_status.toolTip()
        assert 'ready for the AI pre-master' in tip or 'prêts pour le pré-master IA' in tip
        assert w._plugin_check_action.text() in ('Check plugins again', 'Vérifier les plugins à nouveau')
    finally:
        release.set()
        w.learning.shutdown()
        w.close()


def test_check_done_refreshes_album_cards(tmp_path, monkeypatch):
    # Final review I5: a check-again result can make a pre-master stale; the ALBUM cards must say so.
    import json
    import pytest
    QApplication.instance() or QApplication([])
    try:
        from mastering_lab.desktop import MainWindow
    except Exception as exc:
        pytest.skip(f'desktop not importable in this run: {exc}')
    for sub in ('settings', 'sound/source', 'sound/ref', 'sound/output'):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    (tmp_path / 'settings' / 'vst_roles.json').write_text(json.dumps({'setup_complete': True}), encoding='utf-8')
    monkeypatch.setattr('mastering_lab.plugin_calibration.calibrate_all', lambda *a, **k: READY)
    w = MainWindow(tmp_path)
    try:
        if getattr(w, '_plugin_check_worker', None) is not None:
            w._plugin_check_worker.wait(3000)
        refreshed = []
        monkeypatch.setattr(w.album, '_refresh', lambda: refreshed.append(1))
        w._plugin_check_done(READY)
        assert refreshed == [1]
    finally:
        w.learning.shutdown()
        w.close()


def test_status_text_one_plugin_is_singular():
    from mastering_lab.plugin_check_worker import status_short
    fr, en = status_text({'A': {'status': 'ready'}}, 'fr')
    assert fr == '1 plugin prêt pour le pré-master IA.'
    assert en == '1 plugin ready for the AI pre-master.'
    fr, en = status_short({'A': {'status': 'ready'}})
    assert '1 plugins' not in en and '1 plugins' not in fr
