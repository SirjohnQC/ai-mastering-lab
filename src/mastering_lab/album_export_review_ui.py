"""Listening queue for an exported album."""
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QHBoxLayout, QLabel,
                               QListWidget, QPlainTextEdit, QPushButton, QVBoxLayout)

from .release_preflight import format_preflight
from .release_rules import format_rules


class ExportReviewDialog(QDialog):
    def __init__(self, report, language, parent=None):
        super().__init__(parent)
        self.language = language
        self.setWindowTitle(self.label('Revue IA de l’export', 'AI Export Review'))
        self.resize(780, 630)
        self.entries = []
        self.pending = []
        self.start_ms = self.end_ms = None
        self.preview_head = False
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.mediaStatusChanged.connect(self._media_status)
        self.player.positionChanged.connect(self._position_changed)
        self.player.errorOccurred.connect(self._playback_error)

        layout = QVBoxLayout(self)
        self.queue = QListWidget()
        layout.addWidget(self.queue, 2)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        layout.addWidget(self.details, 2)
        self.queue.currentRowChanged.connect(self._show_item)
        self.queue.itemDoubleClicked.connect(lambda _: self._play_item())
        buttons = QHBoxLayout()
        self.play_button = QPushButton()
        self.play_button.clicked.connect(self._play_item)
        buttons.addWidget(self.play_button)
        album = QPushButton(self.label('Écouter l’album', 'Play album'))
        album.clicked.connect(self._play_album)
        buttons.addWidget(album)
        stop = QPushButton(self.label('Arrêter', 'Stop'))
        stop.clicked.connect(self._stop)
        buttons.addWidget(stop)
        layout.addLayout(buttons)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        advice = QPlainTextEdit(report['ai_advice'] or self.label(
            'Ollama indisponible. La liste ci-dessus repose sur les mesures.',
            'Ollama unavailable. The queue above uses the measured checks.'))
        advice.setReadOnly(True)
        layout.addWidget(QLabel(self.label('Conseils IA · à vérifier à l’écoute', 'AI advice · verify by listening')))
        layout.addWidget(advice, 1)
        close = QDialogButtonBox(QDialogButtonBox.Close)
        close.rejected.connect(self.reject)
        self.finished.connect(self._stop)
        layout.addWidget(close)

        rows = {row['number']: row for row in report['tracks']}
        self.album_segments = [(row['file'], 'full') for row in rows.values()]
        for row in rows.values():
            if row['status'] in ('needs_review', 'unavailable'):
                self._add_track(row, self.label('À corriger', 'Fix first'))
        for item in report['listen_transitions']:
            left, right = rows[item['from']], rows[item['to']]
            delta = item['delta_lufs']
            self._add(f"{left['title']} → {right['title']} ({delta:+.2f} LU)",
                      self.label('Écoute les 10 dernières secondes puis les 10 premières. '
                                 'L’écart mesuré porte sur les morceaux entiers.',
                                 'Hear the last 10 seconds followed by the first 10 seconds. '
                                 'The measured difference is for the whole tracks.'),
                      [(left['file'], 'tail'), (right['file'], 'head')], transition=True)
        for row in sorted(rows.values(), key=lambda row: row['status'] == 'technical_pass'):
            if row['status'] not in ('needs_review', 'unavailable'):
                label = (self.label('À écouter', 'Listen next') if row['status'] == 'technical_pass_with_notes'
                         else self.label('Contrôle réussi', 'Technical pass'))
                self._add_track(row, label)
        self.queue.setCurrentRow(0)

    def label(self, french, english):
        return french if self.language == 'fr' else english

    def _add_track(self, row, label):
        check = row.get('preflight')
        if row.get('rules'):
            details = format_rules(row['rules'], self.language)
        else:
            details = format_preflight(check, self.language) if check else row['error']
        self._add(f"{label} · {row['number']:02d} · {row['title']}", details,
                  [(row['file'], 'full')] if row['file'] else [])

    def _add(self, title, details, segments, transition=False):
        self.entries.append((details, segments, transition))
        self.queue.addItem(title)

    def _show_item(self, index):
        if index < 0:
            return
        details, segments, transition = self.entries[index]
        self.details.setPlainText(details)
        self.play_button.setText(self.label('Écouter la transition', 'Play transition') if transition
                                 else self.label('Écouter le WAV', 'Play exported WAV'))
        self.play_button.setEnabled(bool(segments))

    def _play_item(self):
        index = self.queue.currentRow()
        if index >= 0:
            self._stop()
            self.pending = list(self.entries[index][1])
            self._play_next()

    def _play_album(self):
        self._stop()
        self.pending = list(self.album_segments)
        self._play_next()

    def _play_next(self):
        self.player.stop()
        if not self.pending:
            self.status.clear()
            return
        file, mode = self.pending.pop(0)
        if not Path(file).is_file():
            self._playback_error(None, self.label('WAV introuvable', 'WAV missing'))
            return
        self.start_ms = -10000 if mode == 'tail' else 0
        self.preview_head = mode == 'head'
        self.status.setText(Path(file).name)
        self.player.setSource(QUrl.fromLocalFile(file))
        if self.player.mediaStatus() == QMediaPlayer.LoadedMedia:
            self._media_status(QMediaPlayer.LoadedMedia)

    def _media_status(self, state):
        if state == QMediaPlayer.LoadedMedia and self.start_ms is not None:
            start, self.start_ms = self.start_ms, None
            self.player.setPosition(max(0, self.player.duration() + start) if start < 0 else start)
            self.end_ms = 10000 if self.preview_head else None
            self.player.play()
        elif state == QMediaPlayer.EndOfMedia:
            self._play_next()

    def _position_changed(self, position):
        if self.end_ms is not None and position >= self.end_ms:
            self.end_ms = None
            self._play_next()

    def _stop(self, *_):
        self.pending.clear()
        self.start_ms = self.end_ms = None
        self.preview_head = False
        self.player.stop()
        self.player.setSource(QUrl())
        self.status.clear()

    def _playback_error(self, _, message):
        self._stop()
        self.status.setText(message)
