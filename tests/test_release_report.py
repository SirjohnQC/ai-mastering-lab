"""Per-song release report on synthetic masters (48 kHz stereo, 24-bit)."""
import copy
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import butter, lfilter, sosfilt

from mastering_lab.learning_simulate import DEFAULT_SETTINGS
from mastering_lab.plugin_suggest import validate_proposal
from mastering_lab.release_report import build_report, report_for, report_key, store_report
from mastering_lab.release_rules import overall
from mastering_lab.spectral_vision import mark_findings, spectrogram_image

RATE = 48000
INV = ['FabFilter Pro-Q 4', 'FabFilter Pro-L 2', 'Nectar 4', 'soothe2_x64', 'TDR Nova']
H = 'h' * 64


def settings():
    return copy.deepcopy(DEFAULT_SETTINGS)


def pink(seconds, rms_dbfs, seed=7):
    n = RATE * seconds
    rng = np.random.default_rng(seed)
    b = [0.049922035, -0.095993537, 0.050612699, -0.004408786]
    a = [1.0, -2.494956002, 2.017265875, -0.522189400]
    x = lfilter(b, a, rng.standard_normal((n, 2)), axis=0)
    x = sosfilt(butter(8, 35, 'highpass', fs=RATE, output='sos'), x, axis=0)
    x = sosfilt(butter(4, 10000, 'lowpass', fs=RATE, output='sos'), x, axis=0)
    return x * 10 ** ((rms_dbfs - 20 * np.log10(np.sqrt(np.mean(x ** 2)))) / 20)


def master(tmp_path, tone_hz=None, name='master.wav'):
    x = pink(35, -17.0)
    if tone_hz:
        t = np.arange(len(x)) / RATE
        x = x + (np.sqrt(2) * 10 ** (-17 / 20) * 1.5 * np.sin(2 * np.pi * tone_hz * t))[:, None]
        x = x * (10 ** (-3 / 20) / np.max(np.abs(x))) if np.max(np.abs(x)) > 0.7 else x
    p = tmp_path / name
    sf.write(str(p), x.astype(np.float32), RATE, subtype='PCM_24')
    return p


def test_report_for_clean_master(tmp_path):
    p = master(tmp_path)
    r = build_report(p, H, settings(), tmp_path / 'cache', installed=INV)
    assert r['error'] is None and overall(r['rules']) == 'ok'
    assert r['spectrum'] == [] and r['proposals'] == [] and Path(r['png']).is_file()


def test_report_resonance_has_suggestion_and_proposal(tmp_path):
    p = master(tmp_path, tone_hz=3200.0)
    r = build_report(p, H, settings(), tmp_path / 'cache', installed=INV)
    assert r['error'] is None
    items = [f for f in r['spectrum'] if f['code'] == 'resonance']
    assert len(r['spectrum']) == 1 and len(items) == 1
    assert 'Pro-Q 4' in items[0]['suggestion']['en']
    assert r['proposals'][0]['action'] == 'dynamic_notch'
    assert validate_proposal(r['proposals'][0]) is True


def test_unreadable_master_gives_error_report(tmp_path):
    r = build_report(tmp_path / 'missing.wav', '', settings(), tmp_path / 'c', installed=INV)
    assert r['error'] and r['rules'] == [] and r['png'] is None
    assert r['spectrum'] == [] and r['proposals'] == []


def test_cache_by_hash_and_settings():
    s = settings()
    key = report_key(s)
    state = {}
    report = {'master_hash': H, 'key': key, 'rules': [], 'spectrum': [], 'png': None,
              'proposals': [], 'error': None}
    store_report(state, 'a.wav', report)
    assert state['release']['a.wav'] is report
    assert report_for(state, 'a.wav', H, key) is report
    assert report_for(state, 'a.wav', 'x' * 64, key) is None
    assert report_for(state, 'b.wav', H, key) is None
    s2 = settings()
    s2['spectrum']['res_prominence_db'] = 6.0
    assert report_key(s2) != key
    s3 = settings()
    s3['margins']['vocal_db'] = 9.0
    assert report_key(s3) == key
    assert report_for(state, 'a.wav', H, report_key(s2)) is None


def test_markers_keep_canvas_size(tmp_path):
    p = master(tmp_path)
    base = spectrogram_image(p)
    marked = mark_findings(base, [{'freq_hz': 3200.0, 'times': [[6, 16]], 'code': 'resonance'}],
                           sample_rate=RATE, duration_s=20.0)
    assert marked.size == base.size
    assert np.any(np.asarray(marked) != np.asarray(base))


def test_what_was_done_has_enhance_line():
    from mastering_lab.release_report import what_was_done
    r = {'enhance': {'summary': {'fr': 'Enhance (Moyen) : x', 'en': 'Enhance (Medium): x'}}}
    assert ('Enhance (Moyen) : x', 'Enhance (Medium): x') in what_was_done(r)
    assert not any('Enhance' in a for a, _ in what_was_done({'enhance': {}}))
