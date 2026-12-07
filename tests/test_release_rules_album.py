import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from mastering_lab import album_release_check
from mastering_lab.album_delivery import export_album_masters
from mastering_lab.album_stem_pipeline import can_reuse_master
from tests.test_learning_stem_prints import _run


def _wav(path):
    t = np.arange(48000) / 48000
    sf.write(path, 0.3 * np.sin(2 * np.pi * 440 * t), 48000, subtype='PCM_24')
    return path


def _project(tmp_path, tp):
    wav = _wav(tmp_path / 'song.wav')
    result = {'status': 'needs_review', 'file': str(wav), 'output_lufs': -15.2,
              'output_true_peak_dbtp': tp, 'output_sample_peak_dbfs': -1.3}
    return {'album': 'Album', 'tracks': [{'title': 'Ma chanson', 'status': 'needs_review',
                                          'result': result}]}


def test_export_accepts_loudness_only_review(tmp_path):
    dest = tmp_path / 'dest'
    dest.mkdir()
    target = export_album_masters(_project(tmp_path, -1.0), dest)
    assert len(list(Path(target).glob('*.wav'))) == 1


def test_export_refuses_peak_blocked_review(tmp_path):
    dest = tmp_path / 'dest'
    dest.mkdir()
    with pytest.raises(ValueError, match='Ma chanson'):
        export_album_masters(_project(tmp_path, -0.2), dest)


def _preflight(clipped=0, final_silence=0.0):
    return {'status': 'technical_pass', 'issues': [], 'warnings': [],
            'file': {'format': 'WAV', 'subtype': 'PCM_24', 'sample_rate': 48000,
                     'channels': 2, 'duration_seconds': 200.0},
            'audio': {'sample_peak_dbfs': -1.5, 'clipped_frames': clipped,
                      'nonfinite_samples': 0, 'initial_silence_seconds': 0.0,
                      'final_silence_seconds': final_silence},
            'loudness': {'integrated_lufs': -14.0, 'true_peak_dbtp': -1.2, 'lra_lu': 5.0}}


def _check(tmp_path, monkeypatch, report):
    monkeypatch.setattr(album_release_check, 'run_preflight', lambda *a, **k: report)
    wav = _wav(tmp_path / 'm.wav')
    tracks = [{'title': 'A', 'status': 'qc_pass', 'result': {'file': str(wav)}}]
    out = album_release_check.check_album_release(tracks, tmp_path / 'r.json')
    return out['tracks'][0]


def test_release_check_status_from_rules(tmp_path, monkeypatch):
    row = _check(tmp_path, monkeypatch, _preflight(clipped=2))
    assert row['status'] == 'needs_review'
    assert any(r['code'] == 'clipping' and r['severity'] == 'block' for r in row['rules'])
    row = _check(tmp_path, monkeypatch, _preflight(final_silence=5.0))
    assert row['status'] == 'technical_pass'
    row = _check(tmp_path, monkeypatch, _preflight(final_silence=12.0))
    assert row['status'] == 'technical_pass_with_notes'
    text = album_release_check.format_album_release({'tracks': [row], 'listen_transitions': []})
    assert 'Silence' in text


def test_reuse_accepted_review_and_force_flag(tmp_path):
    r = _run(tmp_path, [('lead_vocal', 260), ('guitar', 440)])
    r.update(status='needs_review', output_lufs=-15.0, output_true_peak_dbtp=-1.0,
             output_sample_peak_dbfs=-1.2)
    row = {'kind': 'stems', 'path': str(tmp_path / 'song'), 'status': 'needs_review', 'result': r}
    assert can_reuse_master(row)
    assert not can_reuse_master({**row, 'result': {**r, 'output_true_peak_dbtp': -0.2}})
    assert not can_reuse_master({**row, 'force_reproduce': True})
