"""Background check of the owner's FabFilter plugins (spec section 8).

Runs `calibrate_all` once off the GUI thread. Each plugin ends up ready, or the
AI pre-master uses a numpy stand-in for it. The check never loops: the caller
starts it once at startup and once per menu press.
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QThread, Signal

# Workers that outlived a bounded wait on close; kept referenced so Qt never
# destroys a QThread that is still running.
_ORPHANS: list = []


def _problems(statuses: dict) -> list[tuple[str, str]]:
    out = []
    for name, entry in statuses.items():
        e = entry if isinstance(entry, dict) else {}
        if e.get('status') != 'ready':
            out.append((name, str(e.get('reason') or '').strip() or '?'))
    return out


def status_text(statuses: dict, lang=None, running: tuple | None = None) -> tuple[str, str]:
    """Return (fr, en). `running=(name, i, n)` gives the in-progress line.
    `lang` is accepted for callers that hold it; both languages are always returned."""
    if running:
        name, i, n = running
        return (f'Vérification de vos plugins : {name} ({i} sur {n})…',
                f'Checking your plugins: {name} ({i} of {n})…')
    if not statuses:
        return ('Aucun résultat de vérification pour le moment. Plugins → Vérifier les plugins à nouveau.',
                'No plugin check result yet. Plugins → Check plugins again.')
    n = len(statuses)
    bad = _problems(statuses)
    if not bad:
        return (f'{n} plugins prêts pour le pré-master IA.',
                f'{n} plugins ready for the AI pre-master.')
    name, reason = bad[0]
    more_fr = f' (+{len(bad) - 1} autre(s))' if len(bad) > 1 else ''
    more_en = f' (+{len(bad) - 1} more)' if len(bad) > 1 else ''
    return (f'{n - len(bad)} sur {n} plugins prêts ; le pré-master IA utilise un substitut pour les autres. '
            f'{name} demande votre attention : {reason}{more_fr}. '
            'Ouvrez-le une fois dans votre DAW, puis Plugins → Vérifier les plugins à nouveau.',
            f'{n - len(bad)} of {n} plugins ready; the AI pre-master uses a stand-in for the rest. '
            f'{name} needs attention: {reason}{more_en}. '
            'Open it once in your DAW, then Plugins → Check plugins again.')


class PluginCheckWorker(QThread):
    progress = Signal(str)
    finished_check = Signal(object)

    def __init__(self, root, parent=None, *, calibrate=None, recipes=None, lang_getter=None):
        super().__init__(parent)
        self.root = root
        self.stop = threading.Event()
        self._calibrate = calibrate
        self._recipes = recipes
        self._lang_getter = lang_getter

    def _lang(self) -> str:
        try:
            if self._lang_getter:
                return self._lang_getter()
            from .ui_language import get_language
            return get_language()
        except Exception:
            return 'fr'

    def _emit_running(self, names: list[str], i: int) -> None:
        fr, en = status_text({}, running=(names[i - 1], i, len(names)))
        self.progress.emit(en if self._lang() == 'en' else fr)

    def run(self):
        statuses: dict = {}
        try:
            calibrate = self._calibrate
            recipes = self._recipes
            if calibrate is None:
                from .plugin_calibration import calibrate_all as calibrate
            if recipes is None:
                from .calibration_recipes import ALL_RECIPES as recipes
            names = [r.plugin_name for r in recipes]
            done = [0]
            if names:
                self._emit_running(names, 1)

            def on_progress(_name, _status):
                done[0] += 1
                if done[0] < len(names) and not self.stop.is_set():
                    self._emit_running(names, done[0] + 1)

            statuses = calibrate(self.root, recipes, progress=on_progress, stop=self.stop)
        except Exception as exc:  # the check must never take the app down
            statuses = {'plugin check': {'status': 'needs_attention',
                                         'reason': f'{type(exc).__name__}: {exc}'}}
        self.finished_check.emit(statuses)


def shutdown_worker(worker: PluginCheckWorker | None, timeout_ms: int = 5000) -> None:
    """Ask the worker to stop and wait a bounded time; never block the close."""
    if worker is None or not worker.isRunning():
        return
    worker.stop.set()
    if not worker.wait(timeout_ms):
        worker.setParent(None)
        _ORPHANS.append(worker)
