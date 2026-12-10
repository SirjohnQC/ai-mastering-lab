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


MENU_FR = 'Vérifier les plugins à nouveau'
MENU_EN = 'Check plugins again'
CHECK_KEY = 'plugin check'   # worker-level failure, not a plugin name


def _problems(statuses: dict) -> list[tuple[str, str, str]]:
    """(name, kind, reason); kind is host_missing / missing / failed / attention."""
    out = []
    for name, entry in statuses.items():
        e = entry if isinstance(entry, dict) else {}
        st = e.get('status')
        if st == 'ready':
            continue
        reason = str(e.get('reason') or '').strip() or '?'
        if name == CHECK_KEY or st == 'check_failed':
            kind = 'failed'
        elif st == 'missing':
            kind = 'missing'
        elif reason.startswith('FileNotFoundError'):
            kind = 'host_missing'
        else:
            kind = 'attention'
        out.append((name, kind, reason))
    return out


def status_text(statuses: dict, lang=None, running: tuple | None = None) -> tuple[str, str]:
    """Return (fr, en). `running=(name, i, n)` gives the in-progress line.
    `lang` is accepted for callers that hold it; both languages are always returned."""
    if running:
        name, i, n = running
        return (f'Vérification de vos plugins : {name} ({i} sur {n})…',
                f'Checking your plugins: {name} ({i} of {n})…')
    if not statuses:
        return (f'Aucun résultat de vérification pour le moment. Plugins → {MENU_FR}.',
                f'No plugin check result yet. Plugins → {MENU_EN}.')
    n = len(statuses)
    bad = _problems(statuses)
    if not bad:
        return (f'{_n_fr(n)} pour le pré-master IA.',
                f'{_n_en(n)} ready for the AI pre-master.')
    name, kind, reason = bad[0]
    if kind == 'failed':
        return (f'La vérification des plugins a échoué : {reason}. Plugins → {MENU_FR}.',
                f'The plugin check failed: {reason}. Plugins → {MENU_EN}.')
    if kind == 'host_missing':
        return ('Le moteur de vérification est introuvable : le pré-master IA utilise un substitut pour tous les plugins. '
                f'Réinstallez ou reconstruisez FRANKENSTEM, puis Plugins → {MENU_FR}.',
                'The plugin check engine is missing: the AI pre-master uses a stand-in for every plugin. '
                f'Reinstall or rebuild FRANKENSTEM, then Plugins → {MENU_EN}.')
    ok = n - len(bad)
    more_fr = f' (+{len(bad) - 1} autre(s))' if len(bad) > 1 else ''
    more_en = f' (+{len(bad) - 1} more)' if len(bad) > 1 else ''
    head_fr = f"{ok} sur {_n_fr(n, ok)} ; le pré-master IA utilise un substitut pour les autres. "
    head_en = f'{ok} of {_n_en(n)} ready; the AI pre-master uses a stand-in for the rest. '
    if kind == 'missing':
        return (head_fr + f'{name} est introuvable{more_fr}. Installez-le ou vérifiez son chemin, '
                f'puis Plugins → {MENU_FR}.',
                head_en + f'{name} was not found{more_en}. Install it or check its path, '
                f'then Plugins → {MENU_EN}.')
    return (head_fr + f'{name} demande votre attention : {reason}{more_fr}. '
            f'Ouvrez-le une fois dans votre DAW, puis Plugins → {MENU_FR}.',
            head_en + f'{name} needs attention: {reason}{more_en}. '
            f'Open it once in your DAW, then Plugins → {MENU_EN}.')


def _n_en(n) -> str:
    return f"{n} plugin{'s' if n != 1 else ''}"


def _n_fr(n, ready=None) -> str:
    """'1 plugin prêt', '3 plugins prêts'; 'prêt' agrees with the ready count when given."""
    ready = n if ready is None else ready
    return f"{n} plugin{'s' if n != 1 else ''} prêt{'s' if ready > 1 else ''}"


def status_short(statuses: dict) -> tuple[str, str]:
    """Short (fr, en) line for the permanent status label; the full text goes in the tooltip."""
    n = len(statuses or {})
    bad = _problems(statuses or {})
    if not n:
        return ('Plugins : pas encore vérifiés', 'Plugins: not checked yet')
    if not bad:
        return (_n_fr(n), f'{_n_en(n)} ready')
    name, kind, _ = bad[0]
    if kind in ('failed', 'host_missing'):
        return ('Vérification des plugins impossible', 'Plugin check not possible')
    return (f'{n - len(bad)} sur {_n_fr(n, n - len(bad))} : {name} à voir',
            f'{n - len(bad)} of {_n_en(n)} ready: {name} needs attention')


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
            statuses = {CHECK_KEY: {'status': 'check_failed',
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
