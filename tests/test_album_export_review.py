import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from mastering_lab.album_export_review import review_export


def test_export_review_uses_delivered_paths_and_survives_ollama_failure(tmp_path, monkeypatch):
    export = tmp_path / 'delivery'
    export.mkdir()
    wave = export / '01-song.wav'
    sf.write(wave, np.zeros((4800, 2)), 48000, subtype='PCM_24')
    original = wave.read_bytes()
    manifest = {'tracks': [{'number': 1, 'title': 'Private title', 'file': wave.name}]}
    (export / 'tracklist.json').write_text(json.dumps(manifest), encoding='utf-8')
    requests = []

    def unavailable(url, payload, **kwargs):
        requests.append((url, payload))
        raise RuntimeError('Offline')

    monkeypatch.setattr('mastering_lab.ai_settings_ui.ollama_request', unavailable)
    result = review_export(export, tmp_path, 'en')
    assert result['ai_advice'] is None
    assert result['tracks'][0]['status'] == 'needs_review'
    assert Path(result['tracks'][0]['file']) == wave
    assert (export / 'album_release_check.json').is_file()
    assert wave.read_bytes() == original
    assert requests[0][0].startswith('http://127.0.0.1:')
    evidence = json.dumps(requests[0][1])
    assert 'Private title' not in evidence and wave.name not in evidence


def test_export_review_rejects_paths_outside_delivery(tmp_path):
    (tmp_path / 'tracklist.json').write_text(json.dumps({
        'tracks': [{'number': 1, 'title': 'Song', 'file': '../other.wav'}],
    }), encoding='utf-8')
    with pytest.raises(ValueError, match='Invalid export tracklist'):
        review_export(tmp_path, tmp_path, 'en')
