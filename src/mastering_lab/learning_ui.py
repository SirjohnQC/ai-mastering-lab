"""LEARNING page: the Next-step bar, the songs you love, and "good everywhere?" per album song."""
from __future__ import annotations

import copy
import json
import threading
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget,
                               QListWidgetItem, QPushButton, QScrollArea, QVBoxLayout, QWidget)

from .album_project import load_project
from .learning_audio import file_sha256, file_signature
from .learning_check import REASON_TEXT, apply_ratings, check_fingerprint, check_song
from .learning_library import (_key, add_paths, analysis_settings_hash, analyze_entry, load_library,
                               needs_analysis, remove_path, save_library, set_target)
from .learning_player import CarPlayer, prepare_car_pair, prepare_excerpt
from .learning_simulate import DEFAULT_SETTINGS, load_settings_checked
from .learning_state import (PRODUCED, NextStep, blocked_reasons, check_for, load_state, mark_spectrum_seen,
                             next_step, premaster_record, ratings_for, ready_summary, save_state,
                             set_premaster_verdict, set_rating, set_vocal_skipped, song_status,
                             spectrum_seen, store_check, store_premaster_record, vocal_skipped)
from .learning_ui_text import ACTIONS, ALBUM_ACTIONS, TEXT
from .plugin_suggest import load_installed
from .release_report import (ARTIFACTS_PER_SONG, build_report, could_sound_better, hidden_artifacts,
                             report_for, report_key, store_report, what_was_done)
from .release_rules import format_rules, release_settings
from .ui_language import get_language

GREEN, ORANGE, RED, MUTED, ACCENT = '#a6e2bd', '#f2bb8d', '#ff9f9f', '#b3b9c8', '#a99bff'
STYLE = ('QFrame#learningCard {background:#1b1d29;border:1px solid #3a3d50;border-radius:9px}'
         'QFrame#learningNext {background:#292943;border:2px solid #a99bff;border-radius:10px}'
         'QLabel {background:transparent}'
         'QPushButton#learningStar {font-size:17px;padding:0 3px;border:none;background:transparent;'
         'color:#f5d77a} QPushButton#learningStar:disabled {color:#5c6070}'
         'QPushButton#learningLink {border:none;background:transparent;color:#c5b8ff;'
         'text-decoration:underline}'
         'QPushButton#learningPrefer {padding:5px 12px;border:1px solid #3a3d50}'
         'QPushButton#learningPrefer:checked {background:#6256be;color:white;font-weight:700;'
         'border:2px solid #c5b8ff}')
HIGHLIGHT = f'QFrame#learningRateRow {{border:2px solid {ACCENT};border-radius:6px}}'


def _pick(lang: str, pair: tuple[str, str]) -> str:
    return pair[1] if lang == 'en' else pair[0]


def _t(lang: str, key: str, **values) -> str:
    return _pick(lang, TEXT[key]).format(**values)


_PLAIN_REASONS = {'instrumental': '', 'a_cappella': '', 'vocal_skipped': 'ⓘ '}  # not warnings
_SEVERITY_ICON = {'ok': '✅', 'warn': '⚠', 'block': '✖', 'note': 'ⓘ'}


def _reason(lang: str, code: str, print_error=None) -> str:
    text = _pick(lang, REASON_TEXT[code]) if code in REASON_TEXT else code
    if '{reason}' in text:
        text = text.replace('{reason}', str(print_error or '?'))
    return _PLAIN_REASONS.get(code, '⚠ ') + text


def _db(value) -> str:
    return '—' if value is None else f'{value:+.1f} dB'


class LibraryAnalysisWorker(QThread):
    """Analyzes the given entries; the page merges and saves the library after each one."""
    progress = Signal(int, int)
    entry_done = Signal(object)
    done = Signal()

    def __init__(self, entries, settings, parent=None):
        super().__init__(parent)
        self.entries = [dict(e) for e in entries]
        self.settings = settings
        self.stop = threading.Event()

    def run(self):
        total = len(self.entries)
        self.progress.emit(0, total)
        for i, entry in enumerate(self.entries):
            if self.stop.is_set():
                break
            self.entry_done.emit(analyze_entry(entry, self.settings))
            self.progress.emit(i + 1, total)
        self.done.emit()


class CheckWorker(QThread):
    """Runs check_song for each produced track; the page stores each verdict as it arrives."""
    progress = Signal(int, int)
    item = Signal(str, object, str)  # track path, verdict or None, error
    done = Signal()

    def __init__(self, rows, library, settings, ratings, parent=None):
        super().__init__(parent)
        self.rows, self.library, self.settings, self.ratings = rows, library, settings, ratings
        self.stop = threading.Event()

    def run(self):
        total = len(self.rows)
        for i, row in enumerate(self.rows):
            if self.stop.is_set():
                break
            self.progress.emit(i, total)
            try:
                self.item.emit(row['path'], check_song(row, self.library, self.settings,
                                                       self.ratings.get(row['path'], {})), '')
            except Exception as exc:  # check_song guards files; this is the last line of defence
                self.item.emit(row['path'], None, str(exc) or type(exc).__name__)
        self.done.emit()


class ReleaseReportWorker(QThread):
    """Builds the release report for each (track path, master file, master hash) row."""
    item = Signal(str, object)  # track path, report
    done = Signal()

    def __init__(self, rows, report_fn, settings, cache_dir, parent=None):
        super().__init__(parent)
        self.rows, self.report_fn, self.settings, self.cache_dir = rows, report_fn, settings, cache_dir
        self.stop = threading.Event()

    def run(self):
        for path, master, master_hash in self.rows:
            if self.stop.is_set():
                break
            try:
                report = self.report_fn(master, master_hash, self.settings, self.cache_dir)
            except Exception as exc:  # build_report guards itself; this is the last line of defence
                report = {'master_hash': master_hash, 'key': report_key(self.settings), 'rules': [],
                          'spectrum': [], 'png': None, 'proposals': [],
                          'error': str(exc) or type(exc).__name__}
            if not self.stop.is_set():
                self.item.emit(path, report)
        self.done.emit()


def _matched_lufs(track) -> float | None:
    """The pre-master's Before/After matched loudness for `track`, or None without one."""
    report = ((track or {}).get('result') or {}).get('album_premaster')
    match = report.get('loudness_match') if isinstance(report, dict) else None
    target = match.get('matched_lufs') if isinstance(match, dict) else None
    return float(target) if isinstance(target, (int, float)) and not isinstance(target, bool) else None


class CarPairWorker(QThread):
    """Prepares the car-simulated excerpt pair; the page loads and plays it on the GUI thread."""
    done = Signal(str, str, object, str)  # track path, wanted source, pair or None, error

    def __init__(self, track_path, source, song, reference, settings, cache_dir, parent=None, target_lufs=None):
        super().__init__(parent)
        self.args = (track_path, source, song, reference, settings, cache_dir, target_lufs)
        self.stop = threading.Event()

    def run(self):
        track_path, source, song, reference, settings, cache_dir, target_lufs = self.args
        try:
            pair, error = prepare_car_pair(song, reference, settings, cache_dir, target_lufs=target_lufs), ''
        except Exception as exc:  # unreadable file, missing FFmpeg, disk full...
            pair, error = None, str(exc) or type(exc).__name__
        if not self.stop.is_set():
            self.done.emit(track_path, source, pair, error)


class ExcerptWorker(QThread):
    """Prepares one level-matched "Hidden artifacts" excerpt; the page plays it as source 'plain'."""
    done = Signal(str, str, object, str)  # track path, source ('plain'), pair or None, error

    def __init__(self, track_path, path, at_s, target_lufs, cache_dir, parent=None):
        super().__init__(parent)
        self.args = (track_path, path, at_s, target_lufs, cache_dir)
        self.stop = threading.Event()

    def run(self):
        track_path, path, at_s, target_lufs, cache_dir = self.args
        try:
            pair, error = {'plain': prepare_excerpt(path, at_s, cache_dir, target_lufs=target_lufs)}, ''
        except Exception as exc:  # unreadable file, time past the end, disk full...
            pair, error = None, str(exc) or type(exc).__name__
        if not self.stop.is_set():
            self.done.emit(track_path, 'plain', pair, error)


class _TrackBlock(QFrame):
    def __init__(self, page: 'LearningPage', track: dict, number: int):
        super().__init__()
        self.setObjectName('learningCard')
        self.track, self.number = track, number
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        top = QHBoxLayout()
        self.header = QLabel()
        self.header.setStyleSheet('font-size:14px;font-weight:650')
        self.badge = QLabel()
        top.addWidget(self.header, 1)
        top.addWidget(self.badge)
        layout.addLayout(top)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.play_frame = QFrame()  # plain ▶: the master as-is, for the earbuds/headphones ratings
        play = QHBoxLayout(self.play_frame)
        play.setContentsMargins(4, 0, 4, 0)
        self.play_button, self.play_hint = QPushButton(), QLabel()
        self.play_button.setEnabled(False)
        self.play_button.clicked.connect(lambda: page._car_click(track['path'], 'plain'))
        self.play_hint.setStyleSheet(f'color:{MUTED};font-size:11px')
        play.addWidget(self.play_button)
        play.addWidget(self.play_hint, 1)
        layout.addWidget(self.play_frame)
        self.rate_rows, self.stars, self.rate_names, self.rate_states = {}, {}, {}, {}
        for system in ('headphones', 'earbuds'):
            row = QFrame()
            row.setObjectName('learningRateRow')
            h = QHBoxLayout(row)
            h.setContentsMargins(4, 0, 4, 0)
            name = QLabel()
            name.setMinimumWidth(110)
            h.addWidget(name)
            buttons = []
            for n in range(1, 6):
                b = QPushButton('☆')
                b.setObjectName('learningStar')
                b.setCursor(Qt.PointingHandCursor)
                b.clicked.connect(lambda _=False, s=system, v=n: page._rate(track['path'], s, v))
                h.addWidget(b)
                buttons.append(b)
            state = QLabel()
            state.setWordWrap(True)
            h.addWidget(state, 1)
            layout.addWidget(row)
            self.rate_rows[system], self.stars[system] = row, buttons
            self.rate_names[system], self.rate_states[system] = name, state
        self.car_frame = QFrame()
        car = QHBoxLayout(self.car_frame)
        car.setContentsMargins(4, 0, 4, 0)
        self.car_label = QLabel()
        self.car_label.setWordWrap(True)
        car.addWidget(self.car_label, 1)
        self.hear_button, self.ref_button = QPushButton(), QPushButton()
        self.hear_button.clicked.connect(lambda: page._car_click(track['path'], 'song'))
        self.ref_button.clicked.connect(lambda: page._car_click(track['path'], 'reference'))
        for b in (self.hear_button, self.ref_button):
            b.setEnabled(False)
            car.addWidget(b, 0, Qt.AlignTop)
        layout.addWidget(self.car_frame)
        self.mono_label, self.notes_label = QLabel(), QLabel()
        for label in (self.mono_label, self.notes_label):
            label.setWordWrap(True)
            label.setContentsMargins(4, 0, 4, 0)
            layout.addWidget(label)
        self.notes_label.setStyleSheet(f'color:{MUTED};font-size:11px')
        self.vocal_frame = QFrame()  # a failed vocal print: try again, or go on without it
        vocal = QHBoxLayout(self.vocal_frame)
        vocal.setContentsMargins(4, 0, 4, 0)
        self.retry_button, self.skip_vocal_button = QPushButton(), QPushButton()
        self.retry_button.clicked.connect(lambda: page._retry_vocal(track['path']))
        self.skip_vocal_button.clicked.connect(lambda: page._skip_vocal(track['path']))
        vocal.addWidget(self.retry_button)
        vocal.addWidget(self.skip_vocal_button)
        vocal.addStretch()
        layout.addWidget(self.vocal_frame)
        # AI pre-master Before/After: the balanced premix without/with it, loudness-matched.
        self.premaster_frame = QFrame()
        pm = QHBoxLayout(self.premaster_frame)
        pm.setContentsMargins(4, 0, 4, 0)
        self.before_button, self.after_button = QPushButton(), QPushButton()
        self.before_button.clicked.connect(lambda: page._premaster_click(track['path'], 'before'))
        self.after_button.clicked.connect(lambda: page._premaster_click(track['path'], 'after'))
        self.premaster_caption = QLabel()
        self.premaster_caption.setStyleSheet(f'color:{MUTED};font-size:11px')
        pm.addWidget(self.before_button)
        pm.addWidget(self.after_button)
        pm.addWidget(self.premaster_caption)
        pm.addStretch()
        layout.addWidget(self.premaster_frame)
        self.prefer_frame = QFrame()
        pref = QHBoxLayout(self.prefer_frame)
        pref.setContentsMargins(4, 0, 4, 0)
        self.prefer_label = QLabel()
        self.prefer_label.setStyleSheet(f'color:{MUTED};font-size:11px')
        pref.addWidget(self.prefer_label)
        self.prefer_buttons = {}
        for verdict in ('before', 'after', 'same'):
            b = QPushButton()
            b.setObjectName('learningPrefer')
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, v=verdict: page._premaster_verdict(track['path'], v))
            pref.addWidget(b)
            self.prefer_buttons[verdict] = b
        pref.addStretch()
        layout.addWidget(self.prefer_frame)
        self.release_label = QLabel()
        self.release_label.setWordWrap(True)
        self.release_label.setContentsMargins(4, 0, 4, 0)
        layout.addWidget(self.release_label)
        self.spectrum_frame = QFrame()
        spectrum = QHBoxLayout(self.spectrum_frame)
        spectrum.setContentsMargins(4, 0, 4, 0)
        self.spectrum_label = QLabel()
        self.spectrum_label.setWordWrap(True)
        spectrum.addWidget(self.spectrum_label, 1)
        self.spectrum_picture_button, self.spectrum_seen_button = QPushButton(), QPushButton()
        self.spectrum_picture_button.clicked.connect(self._open_picture)
        self.spectrum_seen_button.clicked.connect(lambda: page._spectrum_seen(track['path']))
        for b in (self.spectrum_picture_button, self.spectrum_seen_button):
            spectrum.addWidget(b, 0, Qt.AlignTop)
        layout.addWidget(self.spectrum_frame)
        # Hidden artifacts: what the stem sweep and the master check left, each with ▶ Listen.
        self.artifacts_frame = QFrame()
        arts = QVBoxLayout(self.artifacts_frame)
        arts.setContentsMargins(4, 0, 4, 0)
        arts.setSpacing(2)
        self.artifacts_label = QLabel()
        self.artifacts_label.setTextFormat(Qt.PlainText)  # stem names and sweep errors: never rich text
        self.artifacts_label.setWordWrap(True)
        arts.addWidget(self.artifacts_label)
        self.artifact_rows, self.artifact_texts, self.artifact_buttons = [], [], []
        for i in range(ARTIFACTS_PER_SONG):
            row = QFrame()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            text, button = QLabel(), QPushButton()
            text.setTextFormat(Qt.PlainText)
            text.setWordWrap(True)
            button.clicked.connect(lambda _=False, n=i: page._excerpt_click(track['path'], n))
            h.addWidget(text, 1)
            h.addWidget(button, 0, Qt.AlignTop)
            arts.addWidget(row)
            self.artifact_rows.append(row)
            self.artifact_texts.append(text)
            self.artifact_buttons.append(button)
        self.artifacts_extra = QLabel()
        self.artifacts_extra.setTextFormat(Qt.PlainText)
        self.artifacts_extra.setWordWrap(True)
        self.artifacts_extra.setStyleSheet(f'color:{MUTED};font-size:11px')
        arts.addWidget(self.artifacts_extra)
        layout.addWidget(self.artifacts_frame)
        self.artifact_lines: list[dict] = []
        self.artifact_phase: dict[int, int] = {}  # line index -> 1 when its next click plays the master
        self.picture_path = ''
        self.done_toggle = QPushButton()
        self.done_toggle.setCheckable(True)
        self.done_toggle.setObjectName('learningLink')
        self.done_toggle.setCursor(Qt.PointingHandCursor)
        self.done_label = QLabel()
        self.done_label.setTextFormat(Qt.PlainText)  # carries Hermes's reasons: never rich text
        self.done_label.setWordWrap(True)
        self.done_label.setContentsMargins(14, 0, 4, 0)
        self.done_label.setVisible(False)
        self.done_toggle.toggled.connect(lambda _on: self._sync_done())
        layout.addWidget(self.done_toggle, 0, Qt.AlignLeft)
        layout.addWidget(self.done_label)
        self.better_label = QLabel()
        self.better_label.setWordWrap(True)
        self.better_label.setContentsMargins(4, 0, 4, 0)
        layout.addWidget(self.better_label)
        self._ready = False
        self._lang = 'en'

    def _open_picture(self):
        if self.picture_path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.picture_path))

    def _sync_done(self):
        on = self.done_toggle.isChecked()
        self.done_toggle.setText(_t(self._lang, 'done_toggle_open' if on else 'done_toggle_closed'))
        self.done_label.setVisible(on and self._ready)

    def update_view(self, lang, master_hash, verdict, ratings, pass_stars, view=None):
        view = view or {}
        report, better = view.get('report'), view.get('better') or []
        produced = self.track.get('status') in PRODUCED
        self.header.setText(_t(lang, 'song', n=self.number, title=self.track.get('title', '')))
        if not produced or not master_hash:
            key, color = ('unproduced', ORANGE)
        elif verdict is None:
            key, color = ('unchecked', MUTED)
        else:
            key = verdict.get('status', 'incomplete')
            color = {'pass': GREEN, 'not_yet': ORANGE}.get(key, MUTED)
        self.badge.setText(_t(lang, key if key in TEXT else 'incomplete'))
        self.badge.setStyleSheet(f'color:{color};font-weight:700')
        ready = produced and bool(master_hash)
        review = ready and self.track.get('status') == 'needs_review'
        loudness = ''
        if review and report and not report.get('error') and not view.get('blocked'):
            loudness = next((r.get(lang, '') for r in report.get('rules') or []
                             if r.get('code') == 'loudness'), '')
        self.detail.setVisible(not ready or bool(loudness))
        self.detail.setText(loudness if ready else _t(lang, 'missing_master' if produced else 'unproduced_detail'))
        for widget in (self.play_frame, *self.rate_rows.values(), self.car_frame, self.mono_label,
                       self.notes_label, self.release_label, self.done_toggle):
            widget.setVisible(ready)
        self._ready, self._lang = ready, lang
        self._update_premaster(lang, ready, view.get('premaster_verdict'))
        self._update_release(lang, ready, report, better, view)
        self._sync_done()
        car_reasons = ((verdict or {}).get('rows', {}).get('car', {}).get('reasons') or [])
        failed = ready and 'print_failed' in car_reasons and not view.get('skipped')
        for widget in (self.vocal_frame, self.retry_button, self.skip_vocal_button):
            widget.setVisible(failed)
        self.retry_button.setText(_t(lang, 'retry'))
        self.skip_vocal_button.setText(_t(lang, 'skip_vocal'))
        self.play_hint.setText(_t(lang, 'play_hint'))
        for system in ('headphones', 'earbuds'):
            stars = ratings.get(system)
            self.rate_rows[system].setStyleSheet('')
            self.rate_names[system].setText(_t(lang, system))
            for i, b in enumerate(self.stars[system]):
                b.setText('★' if stars and i < stars else '☆')
                b.setToolTip(f'{i + 1}/5')
            if stars is None:
                text, color = _t(lang, f'rate_{system}'), MUTED
            elif stars >= pass_stars:
                text, color = '✅', GREEN
            else:
                text, color = _t(lang, 'low_rating', n=pass_stars), ORANGE
            self.rate_states[system].setText(text)
            self.rate_states[system].setStyleSheet(f'color:{color}')
        sep = ' : ' if lang == 'fr' else ': '
        if verdict is None:
            self.car_label.setText(f'{_t(lang, "car")}{sep}{_t(lang, "run_first")}')
            self.mono_label.setText(f'{_t(lang, "mono")}{sep}—')
            self.notes_label.setText('')
            return
        rows = verdict.get('rows', {})
        car = rows.get('car', {})
        values = _t(lang, 'car_values', vocal=_db(car.get('vocal_db')),
                    harsh=_db(car.get('harsh_delta_db')), bass=_db(car.get('bass_delta_db')))
        mark = {'pass': '✅', 'fail': '⚠'}.get(car.get('state'), _t(lang, 'car_no_vocal'))
        lines = [f'{_t(lang, "car")}{sep}{values}   {mark}']
        lines += [_reason(lang, code, car.get('print_error')) for code in car.get('reasons', [])]
        self.car_label.setText('\n'.join(lines))
        mono = rows.get('mono', {})
        mono_lines = [f'{_t(lang, "mono")}{sep}' + ('ok ✅' if mono.get('state') == 'pass' else '⚠')]
        mono_lines += [_reason(lang, code) for code in mono.get('reasons', [])]
        self.mono_label.setText('\n'.join(mono_lines))
        notes = []
        for row_key, label_key in (('phone', 'phone_sim'), ('earbuds_sim', 'earbuds_sim')):
            codes = rows.get(row_key, {}).get('notes', [])
            body = ' '.join(_pick(lang, REASON_TEXT[c]) if c in REASON_TEXT else c for c in codes)
            notes.append(f'{_t(lang, label_key)} — {_t(lang, "note")}{sep}{body or _t(lang, "note_none")}')
        self.notes_label.setText('\n'.join(notes))

    def premaster_pair(self) -> dict | None:
        """{'before', 'after'} wav paths when both exist on disk, else None."""
        report = (self.track.get('result') or {}).get('album_premaster')
        if not isinstance(report, dict):
            return None
        pair = {'before': report.get('before_wav'), 'after': report.get('after_wav')}
        if all(p and Path(p).is_file() for p in pair.values()):
            return {k: Path(p) for k, p in pair.items()}
        return None

    def _update_premaster(self, lang, ready, verdict):
        shown = ready and self.premaster_pair() is not None
        for widget in (self.premaster_frame, self.before_button, self.after_button, self.premaster_caption):
            widget.setVisible(shown)
        self.before_button.setText(_t(lang, 'premaster_before'))
        self.after_button.setText(_t(lang, 'premaster_after'))
        for b in (self.before_button, self.after_button):
            b.setToolTip(_t(lang, 'premaster_ab_tip'))
        self.premaster_caption.setText(_t(lang, 'premaster_same_loudness'))
        self.prefer_frame.setVisible(shown and verdict is not False)
        self.prefer_label.setText(_t(lang, 'premaster_prefer'))
        for key, b in self.prefer_buttons.items():
            b.setChecked(verdict == key)
            b.setText(('✓ ' if verdict == key else '') + _t(lang, f'prefer_{key}'))

    def _update_artifacts(self, lang, shown, master_findings):
        """The "Hidden artifacts" row, for songs made from stems, once the master's check is in."""
        result = self.track.get('result') or {}
        stems_song = self.track.get('kind') == 'stems' or isinstance(result.get('album_premaster'), dict)
        visible = shown and stems_song
        self.artifacts_frame.setVisible(visible)
        view = hidden_artifacts(result, master_findings) if visible else None
        lines = list((view or {}).get('lines') or [])
        if lines != self.artifact_lines:
            self.artifact_phase = {}
        self.artifact_lines = lines
        head = [_t(lang, 'artifacts_title')]
        if view is not None and view['state'] == 'clean':
            head.append(_t(lang, 'artifacts_clean', n=max(0, view['checked'] - 1)))
        elif view is not None and view['state'] == 'not_checked':
            head.append(_t(lang, 'artifacts_not_checked', reason=_pick(lang, view['reason'])))
        self.artifacts_label.setText('\n'.join(head))
        for i, (row, text, button) in enumerate(zip(self.artifact_rows, self.artifact_texts,
                                                    self.artifact_buttons)):
            line = self.artifact_lines[i] if i < len(self.artifact_lines) else None
            row.setVisible(line is not None)
            button.setVisible(line is not None)
            text.setText(f'⚠ {line[lang]}' if line else '')
            button.setText(_t(lang, 'listen_master' if self.artifact_phase.get(i) else 'listen'))
        extra = []
        if view is not None and view['more']:
            extra.append(_t(lang, 'artifacts_more', n=view['more']))
        fixed = (view or {}).get('fixed') or []
        if fixed:
            items = [_pick(lang, pair) for pair in fixed[:ARTIFACTS_PER_SONG]]
            if len(fixed) > ARTIFACTS_PER_SONG:
                items.append(_t(lang, 'artifacts_more', n=len(fixed) - ARTIFACTS_PER_SONG))
            extra.append(_t(lang, 'artifacts_fixed', items='; '.join(items)))
        self.artifacts_extra.setText('\n'.join(extra))
        self.artifacts_extra.setVisible(bool(extra))

    def _update_release(self, lang, ready, report, better, view):
        sep = ' : ' if lang == 'fr' else ': '
        title = _t(lang, 'release_title')
        if report is None:
            self.release_label.setText(f'{title}{sep}{_t(lang, "release_checking")}')
        elif report.get('error'):
            self.release_label.setText(f'{title}{sep}{_t(lang, "release_error", error=report["error"])}')
        else:
            self.release_label.setText(f'{title}\n{format_rules(report.get("rules") or [], lang)}')
        shown = ready and report is not None and not report.get('error')
        self.spectrum_frame.setVisible(shown)
        findings = (report or {}).get('spectrum') or []
        lines = [_t(lang, 'spectrum_clean')] if not findings else []
        for f in findings:
            line = f'{_SEVERITY_ICON.get(f.get("severity"), "ⓘ")} {f.get(lang, "")}'
            if (f.get('suggestion') or {}).get(lang):
                line += f' {f["suggestion"][lang]}'
            lines.append(line)
        self.spectrum_label.setText(f'{_t(lang, "spectrum_title")}\n' + '\n'.join(lines))
        png = (report or {}).get('png')
        self.picture_path = png if png and Path(png).is_file() else ''
        self.spectrum_picture_button.setText(_t(lang, 'spectrum_picture'))
        self.spectrum_picture_button.setVisible(bool(self.picture_path))
        self.spectrum_seen_button.setText(_t(lang, 'spectrum_got_it'))
        unseen = any(f.get('severity') == 'warn' for f in findings) and not view.get('seen')
        self.spectrum_seen_button.setVisible(unseen)
        self._update_artifacts(lang, shown, findings)
        done = what_was_done(self.track.get('result') or {})
        self.done_label.setText('\n'.join('• ' + pair[1 if lang == 'en' else 0] for pair in done)
                                or _t(lang, 'done_none'))
        self.better_label.setVisible(ready and bool(better))
        self.better_label.setText(f'{_t(lang, "better_title")}\n' + '\n'.join(
            '• ' + item['en' if lang == 'en' else 'fr'] for item in better))


class LearningPage(QWidget):
    openAlbum = Signal()
    reproduceRequested = Signal(str)  # track path: produce this song again on the ALBUM tab
    produceWithoutPremaster = Signal(str)  # track path: produce this song again without the AI pre-master
    statusChanged = Signal(object)  # {'tracks': {path: song_status(...)}, 'next_step': NextStep, 'summary': (fr, en)}

    def __init__(self, root: Path, parent=None, *, threaded: bool = True, report_fn=None):
        super().__init__(parent)
        self.root = Path(root)
        self.report_fn = report_fn or build_report
        self._report_worker = None
        self._report_tried = set()  # (path, hash, key) already handed to a worker: never looped
        self._installed, self._installed_loaded = None, False
        self.threaded = threaded  # False runs workers synchronously (tests)
        self.lang = get_language()
        self.library = {'schema': 2, 'entries': [], 'album_targets': []}
        self.project, self.state = {'tracks': []}, load_state(self.root)
        self.settings = copy.deepcopy(DEFAULT_SETTINGS)
        self.hashes, self._hash_cache, self._tried = {}, {}, set()
        self.analyzing = self.checking = None
        self._analysis_worker = self._check_worker = None
        self.next_step: NextStep | None = None
        self.blocks: dict[str, _TrackBlock] = {}
        self._block_order = None
        self._texts: list[tuple[object, str]] = []
        self._errors: list[tuple[str, str]] = []
        self._message = self._message_library = ''
        self._check_errors: list[tuple[str, str]] = []
        self._check_fp = ''
        self._library_ok = True
        self._car_worker = self._car_player = None
        self._car_pending = None
        self._car_loaded = None  # key of the pair now in the player
        self._car_preparing = False
        self._car_error = ''
        self._ref_choice = None  # path picked in the dropdown
        self._player_factory = CarPlayer
        self._car_timer = QTimer(self)
        self._car_timer.setInterval(500)
        self._car_timer.timeout.connect(self._poll_car)
        self._building = False
        self._closed = False  # after shutdown(): no new workers, late signals ignored
        app = QApplication.instance()
        if app is not None:  # embedded pages get no closeEvent when the app quits
            app.aboutToQuit.connect(self.shutdown)
        self.setAcceptDrops(True)
        self.setStyleSheet(STYLE)
        self._build()
        self.refresh()

    # ---- layout -------------------------------------------------------
    def _label(self, key, style=''):
        label = QLabel()
        label.setWordWrap(True)
        if style:
            label.setStyleSheet(style)
        self._texts.append((label, key))
        return label

    def _button(self, key, handler, primary=False):
        b = QPushButton()
        if primary:
            b.setObjectName('primary')
        b.clicked.connect(handler)
        self._texts.append((b, key))
        return b

    def _build(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        content = QWidget()
        self.scroll.setWidget(content)
        outer.addWidget(self.scroll)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(30, 20, 30, 20)
        layout.setSpacing(12)
        layout.addWidget(self._label('title', 'font-size:23px;font-weight:750'))
        layout.addWidget(self._label('intro', 'color:#b7c0d1'))

        bar = QFrame()
        bar.setObjectName('learningNext')
        bar_layout = QVBoxLayout(bar)
        bar_layout.addWidget(self._label('next', f'color:{ACCENT};font-size:11px;font-weight:700'))
        row = QHBoxLayout()
        self.next_label = QLabel()
        self.next_label.setWordWrap(True)
        self.next_label.setStyleSheet('font-size:15px;font-weight:600')
        row.addWidget(self.next_label, 1)
        self.next_button = QPushButton()
        self.next_button.setObjectName('primary')
        self.next_button.clicked.connect(self._on_next)
        row.addWidget(self.next_button, 0, Qt.AlignVCenter)
        bar_layout.addLayout(row)
        self.skip_button = self._button('skip', self._skip_targets)
        self.skip_button.setObjectName('learningLink')
        self.skip_button.setCursor(Qt.PointingHandCursor)
        bar_layout.addWidget(self.skip_button, 0, Qt.AlignLeft)
        layout.addWidget(bar)

        self.steps_label = QLabel()
        self.steps_label.setWordWrap(True)
        self.steps_label.setStyleSheet('color:#c9cfe0;font-size:12px')
        layout.addWidget(self.steps_label)
        self.error_label = QLabel()
        self.error_label.setWordWrap(True)
        self.error_label.setStyleSheet(f'color:{RED}')
        layout.addWidget(self.error_label)

        lib_card = QFrame()
        lib_card.setObjectName('learningCard')
        lib = QVBoxLayout(lib_card)
        lib.addWidget(self._label('step1', 'font-size:16px;font-weight:700'))
        lib.addWidget(self._label('library_hint', f'color:{MUTED};font-size:11px'))
        self.library_list = QListWidget()
        self.library_list.setMinimumHeight(140)
        self.library_list.itemChanged.connect(self._on_item_changed)
        lib.addWidget(self.library_list)
        buttons = QHBoxLayout()
        self.add_button = self._button('add', self._add_songs)
        self.remove_button = self._button('remove', self._remove_selected)
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.remove_button)
        buttons.addStretch()
        lib.addLayout(buttons)
        self.analysis_label = QLabel()
        self.analysis_label.setWordWrap(True)
        self.analysis_label.setStyleSheet('color:#b8c4de')
        lib.addWidget(self.analysis_label)
        layout.addWidget(lib_card)

        layout.addWidget(self._label('check_title', 'font-size:16px;font-weight:700'))
        ref_row = QHBoxLayout()
        self.ref_label = self._label('car_ref_label', f'color:{MUTED}')
        ref_row.addWidget(self.ref_label)
        self.ref_combo = QComboBox()
        self.ref_combo.setMinimumWidth(260)
        self.ref_combo.currentIndexChanged.connect(self._on_ref_changed)
        ref_row.addWidget(self.ref_combo)
        self.car_status = QLabel()
        self.car_status.setStyleSheet(f'color:{ACCENT}')
        ref_row.addWidget(self.car_status)
        ref_row.addStretch()
        layout.addLayout(ref_row)
        self.no_tracks_label = self._label('no_tracks', f'color:{MUTED}')
        layout.addWidget(self.no_tracks_label)
        self.blocks_layout = QVBoxLayout()
        self.blocks_layout.setSpacing(9)
        layout.addLayout(self.blocks_layout)
        check_row = QHBoxLayout()
        self.run_check_button = self._button('run_check', self._run_check, primary=True)
        check_row.addWidget(self.run_check_button)
        self.check_label = QLabel()
        self.check_label.setWordWrap(True)
        self.check_label.setStyleSheet('color:#b8c4de')
        check_row.addWidget(self.check_label, 1)
        layout.addLayout(check_row)
        layout.addStretch()

    # ---- data ---------------------------------------------------------
    def refresh(self):
        """Reload the album project, library, state and settings; recompute hashes; redraw.

        Cheap and idempotent (master hashes are cached by file signature, song cards are
        rebuilt only when the album's song list changes), so it runs on every tab visit.
        """
        self._errors = []
        try:
            self.project = load_project(self.root / 'settings' / 'album_project.json')
        except (OSError, ValueError) as exc:
            self.project = {'tracks': []}
            self._errors.append(('album_broken', str(exc)))
        try:
            self.library = load_library(self.root)
            self._library_ok = True
        except (OSError, ValueError) as exc:
            self.library = {'schema': 2, 'entries': [], 'album_targets': []}
            self._library_ok = False
            self._errors.append(('library_broken', str(exc)))
        self.state = load_state(self.root)
        try:
            self.settings, fixed = load_settings_checked(self.root)
            if fixed:
                self._errors.append(('settings_fixed', ', '.join(fixed)))
        except (OSError, ValueError) as exc:
            self.settings = copy.deepcopy(DEFAULT_SETTINGS)
            self._errors.append(('settings_broken', str(exc)))
        self._compute_hashes()
        self._store_premaster_records()
        self._update()
        self._start_analysis()
        self._report_tried.clear()  # only the automatic rerun after a worker is loop-guarded
        self._start_reports()

    def _compute_hashes(self):
        """sha256 of each produced master, cached by cheap file signature for this session."""
        self.hashes = {}
        for track in self.project.get('tracks', []):
            master = (track.get('result') or {}).get('file')
            if track.get('status') not in PRODUCED or not master:
                continue
            try:
                signature = file_signature(master)
                cached = self._hash_cache.get(master)
                if not cached or cached[0] != signature:
                    cached = (signature, file_sha256(master))
                    self._hash_cache[master] = cached
            except OSError:
                continue
            self.hashes[track['path']] = cached[1]

    def _store_premaster_records(self):
        """One pre-master learning record per (song, master hash); an existing one is kept."""
        changed = False
        for track in self.project.get('tracks', []):
            report = (track.get('result') or {}).get('album_premaster')
            h = self.hashes.get(track.get('path'))
            if h and isinstance(report, dict) and premaster_record(self.state, track['path'], h) is None:
                store_premaster_record(self.state, track['path'], h, report)
                changed = True
        if changed:
            self._save_state()

    def _fingerprint(self) -> str:
        return check_fingerprint(self.library, self.settings)

    def _current_check(self, path):
        h = self.hashes.get(path)
        return check_for(self.state, path, h, self._fingerprint()) if h else None

    def _compute_next(self) -> NextStep:
        if not self._library_ok:
            error = next(e for k, e in self._errors if k == 'library_broken')
            return NextStep('library_broken', TEXT['library_broken'][0].format(error=error),
                            TEXT['library_broken'][1].format(error=error), None, None)
        if self.checking is not None:
            n, total = min(self.checking[0] + 1, self.checking[1]), self.checking[1]
            return NextStep('checking', TEXT['checking_step'][0].format(n=n, total=total),
                            TEXT['checking_step'][1].format(n=n, total=total), None, None)
        return next_step(self.library, self.project, self.state, analyzing=self.analyzing,
                         hashes=self.hashes, fingerprint=self._fingerprint(),
                         report_key=report_key(self.settings), release=release_settings(self.settings))

    def _report(self, path):
        h = self.hashes.get(path)
        return report_for(self.state, path, h, report_key(self.settings)) if h else None

    def _statuses(self) -> dict:
        return {t['path']: song_status(t, self.hashes.get(t['path']), self._current_check(t['path']),
                                       report=self._report(t['path']),
                                       vocal_skipped=vocal_skipped(self.state, t['path']),
                                       release=release_settings(self.settings))
                for t in self.project.get('tracks', [])}

    def _summary(self, statuses: dict) -> tuple[str, str]:
        return ready_summary(self.project, statuses,
                             blocked_reasons(self.project, self.state, self.hashes, report_key(self.settings),
                                             release_settings(self.settings)))

    # ---- rendering ----------------------------------------------------
    def _update(self, *, library=True, emit=True):
        self.next_step = self._compute_next()
        lang = self.lang
        for widget, key in self._texts:
            widget.setText(_t(lang, key))
        self.next_label.setText(_pick(lang, (self.next_step.fr, self.next_step.en)))
        action = self.next_step.action
        self.next_button.setVisible(action is not None)
        if action is not None:
            self.next_button.setText(_pick(lang, ACTIONS.get(action, ACTIONS['go_album'])))
        self.skip_button.setVisible(action in ('tick_targets', 'print_failed'))
        if action == 'print_failed':
            self.skip_button.setText(_t(lang, 'skip_vocal'))
        self._render_steps()
        if library:
            self._render_library()
        self._render_analysis_text()
        self._render_blocks()
        errors = [_t(lang, key, error=err) for key, err in self._errors]
        if self._car_error:
            errors.append(_t(lang, 'car_failed', error=self._car_error))
        if self._message:
            errors.append(self._message)
        self.error_label.setText('\n'.join(errors))
        self.error_label.setVisible(bool(errors))
        has_rows = any(t.get('status') in PRODUCED for t in self.project.get('tracks', []))
        self.run_check_button.setEnabled(has_rows and self.checking is None)
        self.add_button.setEnabled(self._library_ok)
        self.remove_button.setEnabled(self._library_ok)
        if emit:
            statuses = self._statuses()
            self.statusChanged.emit({'tracks': statuses, 'next_step': self.next_step,
                                     'summary': self._summary(statuses)})

    def _render_steps(self):
        entries = self.library.get('entries', [])
        if any(e.get('analysis') is not None for e in entries):
            s1 = '✓'
        else:  # waiting while the first analysis runs; ⚠ only once nothing could be analyzed
            s1 = '⚠' if entries and self.analyzing is None else '•'
        s2 = '✓' if self.library.get('album_targets') or self.state.get('targets_skipped') is True else '•'
        tracks = self.project.get('tracks', [])
        checks = [self._current_check(t['path']) for t in tracks]
        s3 = '•'
        if tracks and all(checks):
            failed = any(c['rows'].get(k, {}).get('state') in ('fail', 'no_vocal')
                         for c in checks for k in ('car', 'mono'))
            s3 = '⚠' if failed else '✓'
        rated = [ratings_for(self.state, t['path'], self.hashes.get(t['path'], '')) for t in tracks]
        stars = [r[s] for r in rated for s in ('headphones', 'earbuds')]
        s4 = '•'
        if tracks and all(v is not None for v in stars):
            s4 = '⚠' if any(v < self.settings['margins']['rating_pass'] for v in stars) else '✓'
        parts = zip(('step1', 'step2', 'step3', 'step4'), (s1, s2, s3, s4))
        self.steps_label.setText('   ·   '.join(f'{_t(self.lang, k)} {m}' for k, m in parts))

    def _render_library(self):
        lang = self.lang
        targets = {_key(p) for p in self.library.get('album_targets', [])}
        self._building = True
        self.library_list.clear()
        for entry in self.library.get('entries', []):
            parts = [entry.get('title') or Path(entry['path']).stem, Path(entry['path']).suffix[1:].upper()]
            if entry.get('bitrate_kbps'):
                parts.append(f'{entry["bitrate_kbps"]} kbps')
            if entry.get('error'):
                parts.append(_t(lang, 'unreadable', error=entry['error']))
            elif entry.get('analysis') is None:
                parts.append(_t(lang, 'pending'))
            if entry.get('low_bitrate'):
                parts.append(_t(lang, 'low_bitrate'))
            item = QListWidgetItem(' · '.join(parts))
            item.setToolTip(entry['path'])
            item.setData(Qt.UserRole, entry['path'])
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if _key(entry['path']) in targets else Qt.Unchecked)
            self.library_list.addItem(item)
        self._building = False

    def _render_analysis_text(self):
        if self.analyzing is not None:
            done, total = self.analyzing
            self.analysis_label.setText(_t(self.lang, 'analyzing', n=min(done + 1, total), total=total))
        elif self._message_library:
            self.analysis_label.setText(_t(self.lang, self._message_library))
        else:
            self.analysis_label.setText('')
        if self.checking is not None:
            done, total = self.checking
            self.check_label.setText(_t(self.lang, 'checking', n=min(done + 1, total), total=total))
        else:
            self.check_label.setText('\n'.join(_t(self.lang, 'check_failed', title=t, error=e)
                                               for t, e in self._check_errors))

    def _render_blocks(self):
        tracks = self.project.get('tracks', [])
        order = [t['path'] for t in tracks]
        if order != self._block_order:
            for block in self.blocks.values():
                self.blocks_layout.removeWidget(block)
                block.deleteLater()
            self.blocks = {}
            for n, track in enumerate(tracks, 1):
                block = _TrackBlock(self, track, n)
                self.blocks_layout.addWidget(block)
                self.blocks[track['path']] = block
            self._block_order = order
        self.no_tracks_label.setVisible(not tracks)
        pass_stars = self.settings['margins']['rating_pass']
        blocked = blocked_reasons(self.project, self.state, self.hashes, report_key(self.settings),
                                  release_settings(self.settings))
        for track in tracks:
            path = track['path']
            h = self.hashes.get(path, '')
            ratings, verdict, report = ratings_for(self.state, path, h), self._current_check(path), self._report(path)
            better = self._better(path, h, verdict, report, ratings, pass_stars)
            record = premaster_record(self.state, path, h) if h else None
            self.blocks[path].track = track  # the reloaded project's copy
            self.blocks[path].update_view(
                self.lang, h, verdict, ratings, pass_stars,
                {'report': report, 'better': better, 'blocked': path in blocked,
                 'premaster_verdict': False if record is None else record.get('owner_verdict'),
                 'seen': bool(h) and spectrum_seen(self.state, h), 'skipped': vocal_skipped(self.state, path)})
        self._render_car_controls()

    def _better(self, path, master_hash, verdict, report, ratings, pass_stars) -> list[dict]:
        """The "could sound better" list; kept in the state as structured proposals when it changes."""
        if verdict is None or report is None or report.get('error'):
            return []
        if not self._installed_loaded:
            self._installed, self._installed_loaded = load_installed(), True
        better = could_sound_better(verdict, report, ratings, self._installed, pass_stars=pass_stars)
        entry = {'master_hash': master_hash, 'items': [item['proposal'] for item in better]}
        current = (self.state.get('proposals') or {}).get(path)
        if current != entry and not (current is None and not better):
            self.state.setdefault('proposals', {})[path] = entry
            self._save_state()
        return better

    def _analyzed(self) -> list[dict]:
        return [e for e in self.library.get('entries', [])
                if e.get('analysis') is not None and not e.get('error')]

    def _car_reference(self) -> str | None:
        """Dropdown choice, else the first ticked analyzed target, else the first analyzed entry."""
        analyzed = self._analyzed()
        if not analyzed:
            return None
        paths = [e['path'] for e in analyzed]
        if self._ref_choice in paths:
            return self._ref_choice
        targets = {_key(p) for p in self.library.get('album_targets', [])}
        return next((p for p in paths if _key(p) in targets), paths[0])

    def _render_car_controls(self):
        lang, analyzed = self.lang, self._analyzed()
        current = self._car_reference()
        self.ref_combo.blockSignals(True)
        self.ref_combo.clear()
        for entry in analyzed:
            self.ref_combo.addItem(entry.get('title') or Path(entry['path']).stem, entry['path'])
            if entry['path'] == current:
                self.ref_combo.setCurrentIndex(self.ref_combo.count() - 1)
        self.ref_combo.blockSignals(False)
        self.ref_combo.setVisible(bool(analyzed))
        self.ref_label.setVisible(bool(analyzed))  # never a caption without its dropdown
        self.car_status.setText(_t(lang, 'car_preparing') if self._car_preparing else '')
        playing = self._car_player is not None and self._car_player.playing
        now = self._car_player.current if playing else None
        busy = self._car_preparing or self._closed
        for block in self.blocks.values():
            for button, source, text, tip in ((block.play_button, 'plain', 'play', 'play_tip'),
                                              (block.hear_button, 'song', 'hear', 'car_hear_tip'),
                                              (block.ref_button, 'reference', 'reference', 'car_ref_tip')):
                playing_this = (now == source and self._car_loaded and self._car_loaded[0] == block.track['path']
                                and self._car_loaded[1] != 'excerpt')
                label = _t(lang, text)
                button.setText(('⏸' + label[1:]) if playing_this and label.startswith('▶') else label)
                master = (block.track.get('result') or {}).get('file')
                has_master = bool(master) and Path(master).is_file()
                button.setEnabled(not busy and has_master and (source in ('song', 'plain') or current is not None))
                button.setToolTip(_t(lang, 'car_preparing' if self._car_preparing else
                                     'car_no_master' if not has_master else
                                     'car_no_reference' if source == 'reference' and current is None else tip))
            for button, source, text in ((block.before_button, 'before', 'premaster_before'),
                                         (block.after_button, 'after', 'premaster_after')):
                playing_this = now == source and self._car_loaded and self._car_loaded[0] == block.track['path']
                label = _t(lang, text)
                button.setText(('⏸' + label[1:]) if playing_this else label)
                button.setEnabled(not busy)
            for i, button in enumerate(block.artifact_buttons):
                line = block.artifact_lines[i] if i < len(block.artifact_lines) else None
                button.setEnabled(not busy and bool(line and line.get('path')))

    def _on_ref_changed(self, _index):
        self._ref_choice = self.ref_combo.currentData()

    # ---- car listening ---------------------------------------------------
    def _car_click(self, track_path, source):
        if self._closed or self._car_preparing:
            return
        track = next((t for t in self.project.get('tracks', []) if t['path'] == track_path), None)
        master = (track or {}).get('result', {}).get('file')
        reference = self._car_reference()  # None: the song is heard alone
        if not master or (source == 'reference' and reference is None):
            return
        target = _matched_lufs(track)  # heard at the Before/After level when there is a pre-master
        self._car_error = ''
        try:
            if source == 'plain':  # the master as-is: nothing to prepare
                key = (track_path, 'plain', file_signature(master))
            else:
                key = (track_path, file_signature(master), reference,
                       file_signature(reference) if reference else '',
                       json.dumps(self.settings, sort_keys=True), target)
        except OSError as exc:
            self._car_error = str(exc)
            self._update(library=False, emit=False)
            return
        if self._car_loaded == key and self._car_player is not None:
            self._car_play(source)
            return
        if source == 'plain':
            self._car_pending = key
            self._on_car_ready(track_path, source, {'plain': Path(master)}, '')
            return
        worker = CarPairWorker(track_path, source, master, reference, copy.deepcopy(self.settings),
                               self.root / 'output' / 'learning_cache', self, target_lufs=target)
        worker.done.connect(self._on_car_ready)  # bound method: runs on the GUI thread
        self._car_worker, self._car_preparing, self._car_pending = worker, True, key
        self._update(library=False, emit=False)
        self._launch(worker)

    def _premaster_click(self, track_path, source):
        """▶ Before / ▶ After: the loudness-matched premixes, flipped in place in the same player."""
        if self._closed or self._car_preparing:
            return
        block = self.blocks.get(track_path)
        pair = block.premaster_pair() if block is not None else None
        if pair is None:
            return
        self._car_error = ''
        try:
            key = (track_path, 'premaster', file_signature(pair['before']), file_signature(pair['after']))
        except OSError as exc:
            self._car_error = str(exc)
            self._update(library=False, emit=False)
            return
        if self._car_loaded == key and self._car_player is not None:
            self._car_play(source)
            return
        self._car_pending = key
        self._on_car_ready(track_path, source, pair, '')

    def _excerpt_click(self, track_path, line_index):
        """▶ Listen on a "Hidden artifacts" line: a 4 s excerpt around it, level-matched to Before/After."""
        if self._closed or self._car_preparing:
            return
        block = self.blocks.get(track_path)
        lines = block.artifact_lines if block is not None else []
        line = lines[line_index] if 0 <= line_index < len(lines) else None
        path = (line or {}).get('path')
        if not path:
            return
        # A stem line: the stem print alone, then a second click plays the master at the same
        # time; a third starts over. A master line plays the master only.
        master = (block.track.get('result') or {}).get('file')
        stem_line = line.get('stem') is not None
        if stem_line and block.artifact_phase.get(line_index) and master:
            path, block.artifact_phase[line_index] = master, 0
        else:
            block.artifact_phase[line_index] = 1 if stem_line and master else 0
        at_s = line.get('at_s')
        at_s = 1.5 if at_s is None else float(at_s)   # "all along": the first 4 s
        target = _matched_lufs(block.track)
        self._car_error = ''
        try:
            key = (track_path, 'excerpt', str(path), at_s, target, file_signature(path))
        except OSError as exc:
            self._car_error = str(exc)
            self._update(library=False, emit=False)
            return
        if self._car_loaded == key and self._car_player is not None:
            self._car_play('plain')
            return
        worker = ExcerptWorker(track_path, path, at_s, target, self.root / 'output' / 'learning_cache', self)
        worker.done.connect(self._on_car_ready)  # bound method: runs on the GUI thread
        self._car_worker, self._car_preparing, self._car_pending = worker, True, key
        self._update(library=False, emit=False)
        self._launch(worker)

    def _premaster_verdict(self, track_path, verdict):
        h = self.hashes.get(track_path)
        if h and set_premaster_verdict(self.state, track_path, h, verdict):
            self._save_state()
        self._update(library=False)

    def _on_car_ready(self, track_path, source, pair, error):
        key = self._car_pending
        self._car_worker, self._car_preparing = None, False
        if self._closed:
            return
        if pair is not None:
            self._car_loaded = None  # a failed load leaves the player unusable: never reuse it
            try:
                if self._car_player is None:
                    self._car_player = self._player_factory()
                self._car_player.load(pair)
                self._car_loaded = key
                self._car_play(source)
                return
            except Exception as exc:  # no audio device, unreadable cache file...
                error = str(exc) or type(exc).__name__
        self._car_error = error
        self._update(library=False, emit=False)

    def _car_play(self, source):
        try:
            player = self._car_player
            if player.playing and player.current == source:
                player.pause()  # clicking the playing source pauses; the other one flips in place
            else:
                player.play(source)
        except Exception as exc:
            self._car_error = str(exc) or type(exc).__name__
        if self._car_player.playing:
            self._car_timer.start()
        self._update(library=False, emit=False)

    def _poll_car(self):
        if self._closed or self._car_player is None or not self._car_player.playing:
            self._car_timer.stop()  # playback ended (or paused): refresh the button labels once
            if not self._closed:
                self._update(library=False, emit=False)

    # ---- actions ------------------------------------------------------
    def set_language(self, lang: str):
        self.lang = 'en' if lang == 'en' else 'fr'
        self._update(emit=False)

    def _save_state(self) -> bool:
        try:
            save_state(self.root, self.state)
        except OSError as exc:
            self._message = _t(self.lang, 'save_failed', error=exc)
            return False
        self._message = ''
        return True

    def _save_library(self) -> bool:
        try:
            save_library(self.root, self.library)
        except OSError as exc:
            self._message = _t(self.lang, 'save_failed', error=exc)
            return False
        self._message = ''
        return True

    def _on_next(self):
        action = self.next_step.action if self.next_step else None
        track = self.next_step.track if self.next_step else None
        block = self.blocks.get(track) if track else None
        if action == 'add_songs':
            self._add_songs()
        elif action == 'tick_targets':
            self.scroll.ensureWidgetVisible(self.library_list)
            self.library_list.setFocus()
        elif action in ALBUM_ACTIONS:
            self.openAlbum.emit()
        elif action == 'run_check':
            self._run_check()
        elif action == 'play_rate' and block:
            rated = ratings_for(self.state, track, self.hashes.get(track, ''))
            system = 'earbuds' if rated['earbuds'] is None else 'headphones'
            block.rate_rows[system].setStyleSheet(HIGHLIGHT)
            self.scroll.ensureWidgetVisible(block.rate_rows[system])
            block.stars[system][0].setFocus()
            player = self._car_player
            playing_it = (player is not None and player.playing and player.current == 'plain'
                          and self._car_loaded and self._car_loaded[0] == track)
            if not playing_it:  # [▶ Play] [★ rate]: start the song as-is, never pause it
                self._car_click(track, 'plain')
        elif action == 'check_again' and track:
            self._check_again(track)
        elif action == 'print_failed' and track:
            self._retry_vocal(track)
        elif action == 'review_spectrum' and block:
            self.scroll.ensureWidgetVisible(block.spectrum_frame)
        elif action == 'hear_car' and block:
            self.scroll.ensureWidgetVisible(block.car_frame)
        elif action == 'produce_no_premaster' and track:
            self.produceWithoutPremaster.emit(track)
            self.openAlbum.emit()

    def _check_again(self, track_path):
        """Drop the failed release check of this song and run it again."""
        (self.state.get('release') or {}).pop(track_path, None)
        self._report_tried = {k for k in self._report_tried if k[0] != track_path}
        self._start_reports()
        self._update(library=False)

    def _retry_vocal(self, track_path):
        self.reproduceRequested.emit(track_path)
        self.openAlbum.emit()

    def _skip_vocal(self, track_path):
        set_vocal_skipped(self.state, track_path, True)
        verdict = self._current_check(track_path)
        if verdict:
            h = self.hashes.get(track_path, '')
            store_check(self.state, track_path, apply_ratings(
                verdict, ratings_for(self.state, track_path, h), self.settings, vocal_skipped=True))
        self._save_state()
        self._update(library=False)

    def _spectrum_seen(self, track_path):
        h = self.hashes.get(track_path)
        if not h:
            return
        mark_spectrum_seen(self.state, h)
        self._save_state()
        self._update(library=False)

    def _skip_targets(self):
        if self.next_step is not None and self.next_step.code == 'print_failed':
            self._skip_vocal(self.next_step.track)
            return
        self.state['targets_skipped'] = True
        self._save_state()
        self._update(library=False)

    def _ask_files(self) -> list[str]:
        files, _ = QFileDialog.getOpenFileNames(self, _t(self.lang, 'pick_title'), '',
                                                'Audio (*.mp3 *.flac *.wav)')
        return files

    def _add_songs(self):
        if self._library_ok:
            self._add_paths(self._ask_files())

    def _add_paths(self, paths):
        if not self._library_ok or not paths:
            return
        added = add_paths(self.library, paths)
        self._message_library = '' if added else 'nothing_added'
        if added:
            self._save_library()
        self._update()
        self._start_analysis()

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]
        event.acceptProposedAction()
        self._add_paths(paths)

    def _remove_selected(self):
        item = self.library_list.currentItem()
        if item is None or not self._library_ok:
            return
        remove_path(self.library, item.data(Qt.UserRole))
        self._save_library()
        self._update()

    def _on_item_changed(self, item):
        if self._building or not self._library_ok:
            return
        set_target(self.library, item.data(Qt.UserRole), item.checkState() == Qt.Checked)
        self._save_library()
        self._update(library=False)  # never rebuild the list from inside its own signal

    def _rate(self, path, system, stars):
        h = self.hashes.get(path)
        if not h:
            return
        set_rating(self.state, path, h, system, stars)
        current = check_for(self.state, path, h, self._fingerprint())
        if current:
            store_check(self.state, path,
                        apply_ratings(current, ratings_for(self.state, path, h), self.settings,
                                      vocal_skipped=vocal_skipped(self.state, path)))
        self._save_state()
        self._update(library=False)

    # ---- workers ------------------------------------------------------
    def _launch(self, worker):
        if self.threaded:
            worker.finished.connect(worker.deleteLater)
            worker.start()
        else:
            worker.run()

    def _start_analysis(self):
        if self._closed or not self._library_ok or self._analysis_worker is not None:
            return
        todo = []
        for entry in self.library.get('entries', []):
            if not needs_analysis(entry, self.settings):
                continue
            try:
                attempt = (_key(entry['path']), file_signature(entry['path']),
                           analysis_settings_hash(self.settings))
            except OSError:
                continue
            if attempt not in self._tried:  # a failed file is not retried until it changes
                self._tried.add(attempt)
                todo.append(entry)
        if not todo:
            return
        worker = LibraryAnalysisWorker(todo, self.settings, self)
        worker.progress.connect(self._on_analysis_progress)
        worker.entry_done.connect(self._on_entry_done)
        worker.done.connect(self._on_analysis_done)
        self._analysis_worker = worker
        self.analyzing = (0, len(todo))
        self._update(library=False, emit=False)
        self._launch(worker)

    def _start_reports(self):
        if self._closed or self._report_worker is not None:
            return
        key, rows = report_key(self.settings), []
        for track in self.project.get('tracks', []):
            path, h = track['path'], self.hashes.get(track['path'])
            master = (track.get('result') or {}).get('file')
            if (h and master and Path(master).is_file() and (path, h, key) not in self._report_tried
                    and report_for(self.state, path, h, key) is None):
                rows.append((path, master, h))
                self._report_tried.add((path, h, key))
        if not rows:
            return
        worker = ReleaseReportWorker(rows, self.report_fn, copy.deepcopy(self.settings),
                                     self.root / 'output' / 'release_cache', self)
        worker.item.connect(self._on_report_item)
        worker.done.connect(self._on_reports_done)
        self._report_worker = worker
        self._launch(worker)

    def _on_report_item(self, path, report):
        if self._closed:
            return
        store_report(self.state, path, report)
        self._save_state()
        self._update(library=False)

    def _on_reports_done(self):
        self._report_worker = None
        self._start_reports()  # a master or setting changed while it ran: never leave a report missing

    def _on_analysis_progress(self, done, total):
        if self._closed:
            return
        self.analyzing = (done, total)
        self._update(library=False, emit=False)

    def _on_entry_done(self, updated):
        if self._closed:
            return
        key = _key(updated['path'])
        for i, entry in enumerate(self.library['entries']):
            if _key(entry['path']) == key:  # removed meanwhile: dropped
                self.library['entries'][i] = updated
                self._save_library()
                break
        self._update()

    def _on_analysis_done(self):
        self._analysis_worker = None
        self.analyzing = None
        if self._closed:
            return
        self._update()
        self._start_analysis()  # songs added while analyzing

    def _run_check(self):
        if self._closed or self._check_worker is not None:
            return
        rows = [t for t in self.project.get('tracks', []) if t.get('status') in PRODUCED]
        if not rows:
            return
        ratings = {t['path']: ratings_for(self.state, t['path'], self.hashes.get(t['path'], ''))
                   for t in rows}
        self._check_fp = self._fingerprint()  # what these verdicts are measured against
        worker = CheckWorker(copy.deepcopy(rows), copy.deepcopy(self.library),
                             copy.deepcopy(self.settings), ratings, self)
        worker.progress.connect(self._on_check_progress)
        worker.item.connect(self._on_check_item)
        worker.done.connect(self._on_check_done)
        self._check_worker = worker
        self._check_errors = []
        self.checking = (0, len(rows))
        self._update(library=False, emit=False)
        self._launch(worker)

    def _on_check_progress(self, done, total):
        if self._closed:
            return
        self.checking = (done, total)
        self._update(library=False, emit=False)

    def _on_check_item(self, path, verdict, error):
        if self._closed:
            return
        if verdict is None:
            title = next((t.get('title', '') for t in self.project.get('tracks', [])
                          if t['path'] == path), path)
            self._check_errors.append((title, error))
        else:  # ratings may have changed while the check ran
            ratings = ratings_for(self.state, path, verdict.get('master_hash', ''))
            verdict = {**verdict, 'fingerprint': self._check_fp}
            store_check(self.state, path, apply_ratings(verdict, ratings, self.settings,
                                                        vocal_skipped=vocal_skipped(self.state, path)))
            self._save_state()
        self._update(library=False)

    def _on_check_done(self):
        self._check_worker = None
        self.checking = None
        if self._closed:
            return
        self._update(library=False)
        self._report_tried.clear()
        self._start_reports()

    def shutdown(self):
        """Stop background work for good and wait for it. Safe to call more than once."""
        self._closed = True
        self._car_timer.stop()
        if self._car_player is not None:
            try:
                self._car_player.stop()
                self._car_player.close()
            except Exception:
                pass
        for worker in self.findChildren(QThread):
            worker.stop.set()
            worker.wait()

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
