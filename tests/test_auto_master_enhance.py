"""Enhance stage inside master_song (real FFmpeg, like test_auto_master.py)."""
import threading

import numpy as np
import pytest
import soundfile as sf

from mastering_lab import auto_master, enhance
from mastering_lab.auto_master import MasteringCancelled, MasteringError, master_song


def _write_song(path, sr=48000, seconds=8):
    t = np.arange(sr * seconds) / sr
    rng = np.random.default_rng(11)
    sig = .1 * np.sin(2 * np.pi * 110 * t) + .03 * np.sin(2 * np.pi * 2500 * t) + .01 * rng.normal(0, 1, t.size)
    sf.write(path, np.column_stack([sig, np.roll(sig, 13)]), sr, subtype='PCM_24')
    return path


def _leftovers(d):
    return list(d.rglob('.*-enhance-*')) + list(d.rglob('*.partial*'))


def test_enhance_zero_is_todays_path(tmp_path, monkeypatch):
    p = _write_song(tmp_path / 'in.wav')

    def boom(*a, **k):
        raise AssertionError('enhance_file must not run when enhance == 0')
    monkeypatch.setattr(enhance, 'enhance_file', boom)
    a = master_song(p, tmp_path / 'a')
    b = master_song(p, tmp_path / 'b', enhance=0.0)
    xa, _ = sf.read(a['file']); xb, _ = sf.read(b['file'])
    assert np.array_equal(xa, xb)
    assert set(a) == set(b) and 'enhance' not in b and 'enhance_signature' not in b


def _hot_song(path, sr=48000, seconds=10):
    t = np.arange(sr * seconds) / sr
    bass = np.sign(np.sin(2 * np.pi * 55 * t)) * .7
    rng = np.random.default_rng(5)
    hats = rng.uniform(-1, 1, t.size) * .3
    sig = bass + hats
    sig = sig / np.max(np.abs(sig))                # 0 dBFS
    sf.write(path, np.column_stack([sig, np.roll(sig, 7)]), sr, subtype='FLOAT')
    return path, sig, sr


def test_enhanced_master_meets_requirements_on_hot_input(tmp_path):
    p, sig, sr = _hot_song(tmp_path / 'hot.wav')
    crest = 20 * np.log10(np.max(np.abs(sig)) / np.sqrt(np.mean(sig ** 2)))
    assert crest < 6.0
    x, _ = sf.read(p)
    shape = enhance.measure_shape(x, sr)
    hot_target = {'schema': 1, 'mid_db': [v + 6.0 for v in shape['mid_db']],
                  'side_vs_mid_db': list(shape['side_vs_mid_db']), 'glue_spread_db': 0.5,
                  'sha256': 'f' * 64}
    r = master_song(p, tmp_path, enhance=0.5, enhance_target=hot_target)
    assert r['status'] == 'qc_pass' and r['output_true_peak_dbtp'] <= -1.0
    assert r['output_sample_peak_dbfs'] <= 0.0 and abs(r['output_lufs'] + 14) <= 0.3
    assert r['enhance']['level'] == 'medium' and r['source'] == str(p.resolve())
    assert max(r['enhance']['tone_db']) == pytest.approx(3.0, abs=0.01)
    assert r['enhance_signature'] == enhance.signature(0.5, hot_target)
    assert r['input_lufs'] == pytest.approx(float(auto_master._measure(
        __import__('shutil').which('ffmpeg'), p.resolve())['input_i']), abs=0.05)
    assert not list(tmp_path.glob('.*-enhance-*.wav'))


def test_enhance_keeps_rate_44k(tmp_path):
    p = _write_song(tmp_path / 'in44.wav', sr=44100)
    r = master_song(p, tmp_path / 'out', enhance=0.3)
    assert r['output']['sample_rate'] == 44100
    assert r['enhance']['level'] == 'light'
    assert not _leftovers(tmp_path)


def test_cancel_during_enhance_deletes_temp(tmp_path, monkeypatch):
    p = _write_song(tmp_path / 'in.wav')
    stop = threading.Event()

    def cancelling_glue(*a, **k):
        stop.set()
        raise MasteringCancelled('cancelled')
    monkeypatch.setattr(enhance, 'glue', cancelling_glue)
    with pytest.raises(MasteringCancelled):
        master_song(p, tmp_path / 'out', enhance=0.5, stop=stop)
    assert not _leftovers(tmp_path)


def test_non_finite_audio_becomes_mastering_error(tmp_path, monkeypatch):
    p = _write_song(tmp_path / 'in.wav')

    def bad(*a, **k):
        raise ValueError('Enhance : audio non fini (NaN/inf)')
    monkeypatch.setattr(enhance, 'enhance_audio', bad)
    with pytest.raises(MasteringError, match='non fini'):
        master_song(p, tmp_path / 'out', enhance=0.5)
    assert not _leftovers(tmp_path)


def test_out_of_range_enhance_rejected(tmp_path):
    p = _write_song(tmp_path / 'in.wav', seconds=1)
    with pytest.raises(MasteringError):
        master_song(p, tmp_path, enhance=1.5)
    with pytest.raises(MasteringError):
        master_song(p, tmp_path, enhance=-0.1)


def test_unexpected_enhance_failure_is_bilingual_with_next_step(tmp_path, monkeypatch):
    p = _write_song(tmp_path / 'in.wav')

    def boom(*a, **k):
        raise OSError('disk full')
    monkeypatch.setattr(enhance, 'enhance_audio', boom)
    with pytest.raises(MasteringError) as info:
        master_song(p, tmp_path / 'out', enhance=0.5)
    text = str(info.value)
    assert not isinstance(info.value, MasteringCancelled)
    assert 'Prochaine étape' in text and 'Next: set Enhance to Off and run again.' in text
    assert 'OSError: disk full' in text
    assert not _leftovers(tmp_path)
