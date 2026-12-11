import numpy as np
import pytest
import soundfile as sf

from mastering_lab import artifact_sweep as aw
from mastering_lab.learning_simulate import DEFAULT_SETTINGS

SR = 48000
CFG = DEFAULT_SETTINGS['spectrum']


def _db(x):
    return 10 ** (x / 20)


def _base(seconds=8.0, seed=1):
    rng = np.random.default_rng(seed)
    n = int(SR * seconds)
    t = np.arange(n) / SR
    tone = _db(-18) * np.sin(2 * np.pi * 220 * t)
    white = rng.standard_normal(n)
    pink = np.cumsum(white)
    pink = pink - np.convolve(pink, np.ones(2000) / 2000, mode='same')
    pink = pink / np.std(pink) * _db(-40)
    mono = tone + pink
    return np.stack([mono, mono * 0.98], axis=1)


def test_click_found():
    x = _base()
    n = int(0.002 * SR)
    shape = 0.5 * np.exp(-np.arange(n) / (0.0005 * SR))
    i = int(3.0 * SR)
    x[i:i + n, :] += shape[:, None]
    found = aw.find_clicks(x, SR, CFG)
    assert len(found) == 1
    assert found[0]['code'] == 'click'
    assert abs(found[0]['times'][0][0] - 3.0) < 0.02


def test_snare_hits_are_not_clicks():
    x = _base()
    rng = np.random.default_rng(5)
    n = int(0.1 * SR)
    env = np.exp(-np.arange(n) / (0.02 * SR))
    for k in range(1, 15):
        i = int(k * 0.5 * SR)
        burst = rng.standard_normal(n) * env * _db(-6) / 3
        x[i:i + n, :] += burst[:, None]
    assert aw.find_clicks(x, SR, CFG) == []


def _steady_others(n):
    t = np.arange(n) / SR
    return _db(-20) * np.sin(2 * np.pi * 330 * t)


def test_dropout_found_when_others_play():
    x = _base()
    x[int(4.0 * SR):int(4.1 * SR), :] = 0
    found = aw.find_dropouts(x, _steady_others(len(x)), SR, CFG)
    assert len(found) == 1 and found[0]['code'] == 'dropout'
    a, b = found[0]['times'][0]
    assert 3.95 <= a and b <= 4.15


def test_planned_stop_is_not_dropout():
    x = _base()
    others = _steady_others(len(x))
    x[int(4.0 * SR):int(4.1 * SR), :] = 0
    others[int(4.0 * SR):int(4.1 * SR)] = 0
    assert aw.find_dropouts(x, others, SR, CFG) == []


def test_dropout_too_long_is_not_dropout():
    x = _base()
    x[int(3.0 * SR):int(5.0 * SR), :] = 0
    assert aw.find_dropouts(x, _steady_others(len(x)), SR, CFG) == []


def test_dropout_without_others_is_empty():
    x = _base()
    x[int(4.0 * SR):int(4.1 * SR), :] = 0
    assert aw.find_dropouts(x, None, SR, CFG) == []


def test_dropout_others_shorter_or_mono():
    x = _base()
    x[int(4.0 * SR):int(4.1 * SR), :] = 0
    others = _steady_others(len(x) - SR)
    assert isinstance(aw.find_dropouts(x, others, SR, CFG), list)


def test_phrase_gap_with_a_fade_is_not_dropout():
    # R23: a phrase that fades out over 60 ms and back in is sung, not a hole.
    x = _base()
    a, b, fade = int(4.0 * SR), int(4.1 * SR), int(0.06 * SR)
    x[a - fade:a, :] *= np.linspace(1, 0, fade)[:, None]
    x[a:b, :] = 0
    x[b:b + fade, :] *= np.linspace(0, 1, fade)[:, None]
    assert aw.find_dropouts(x, _steady_others(len(x)), SR, CFG) == []


def test_stem_near_its_noise_floor_is_not_dropout():
    # R23: a stem playing around -60 dBFS: an abrupt hole in it is below what can be heard.
    x = _base() * _db(-42)
    x[int(4.0 * SR):int(4.1 * SR), :] = 0
    assert aw.find_dropouts(x, _steady_others(len(x)), SR, CFG) == []


def test_abrupt_hole_in_a_sustained_bass_is_a_dropout():
    # R23: a real 100 ms hole in a held low note is still found (the zero crossings of a
    # 41 Hz note are no "fall").
    n = int(8.0 * SR)
    t = np.arange(n) / SR
    bass = _db(-12) * np.sin(2 * np.pi * 41.2 * t)
    x = np.stack([bass, bass], axis=1)
    x[int(4.0 * SR):int(4.1 * SR), :] = 0
    found = aw.find_dropouts(x, _steady_others(len(x)), SR, CFG)
    assert len(found) == 1 and found[0]['code'] == 'dropout'
    a, b = found[0]['times'][0]
    assert 3.95 <= a and b <= 4.15


def _click_at_end(before_end_ms):
    x = _base(seconds=4.0)
    n = int(0.002 * SR)
    shape = 0.5 * np.exp(-np.arange(n) / (0.0005 * SR))
    i = len(x) - int(before_end_ms / 1000 * SR)
    x[i:i + n, :] += shape[:min(n, len(x) - i), None]
    return x


def test_click_too_close_to_the_file_end_is_dropped():
    # R24: under 5 ms of audio after it: nothing to judge its tail on.
    assert aw.find_clicks(_click_at_end(4.0), SR, CFG) == []


def test_click_near_the_file_end_is_judged_on_the_tail_there():
    # R24: 8 ms before the end, the 3-10 ms tail runs past the end: the 3-6 ms that exist
    # are quiet, so it is a click.
    found = aw.find_clicks(_click_at_end(8.0), SR, CFG)
    assert len(found) == 1 and abs(found[0]['times'][0][0] - (4.0 - 0.008)) < 0.005


def test_sweep_stem_error_is_reported(tmp_path):
    r = aw.sweep_stem(tmp_path / 'nope.wav', {'spectrum': CFG})
    assert r['findings'] == []
    assert r['error'].startswith('ValueError')


def test_sweep_stem_finds_injected_tone_and_whistle(tmp_path):
    x = _base()
    t = np.arange(len(x)) / SR
    x += (_db(-24) * np.sin(2 * np.pi * 2400 * t))[:, None]
    p = tmp_path / 'stem.wav'
    sf.write(str(p), x, SR, subtype='FLOAT')
    r = aw.sweep_stem(p, {'spectrum': CFG}, vocal=True)
    assert r['error'] is None
    hits = [f for f in r['findings'] if f['code'] in ('resonance', 'whistle')
            and f['freq_hz'] is not None and abs(f['freq_hz'] - 2400) < 30]
    assert hits
    assert all('suggestion' in f and f['suggestion']['fr'] and f['suggestion']['en']
               for f in r['findings'])
    assert all(f['code'] != 'lossy_cutoff' for f in r['findings'])


def test_sweep_stem_finds_6k_vocal_whistle(tmp_path):
    # scan_vocal_whistles searches 3.5-12 kHz: a steady 6 kHz whistle on a vocal stem.
    x = _base()
    t = np.arange(len(x)) / SR
    on = (t >= 2.0) & (t < 4.0)
    x += (_db(-30) * np.sin(2 * np.pi * 6000 * t) * on)[:, None]
    p = tmp_path / 'vocal.wav'
    sf.write(str(p), x, SR, subtype='FLOAT')
    r = aw.sweep_stem(p, {'spectrum': CFG}, vocal=True)
    assert r['error'] is None
    hits = [f for f in r['findings'] if f['code'] == 'whistle']
    assert hits and abs(hits[0]['freq_hz'] - 6000) < 30
    assert 1.5 < hits[0]['times'][0][0] < 2.5
    assert not [f for f in aw.sweep_stem(p, {'spectrum': CFG}, vocal=False)['findings']
                if f['code'] == 'whistle']


def test_label_findings_fixed_source_added():
    res_a = {'code': 'resonance', 'freq_hz': 2400.0, 'times': [[1.0, 5.0]]}
    res_b = {'code': 'resonance', 'freq_hz': 2440.0, 'times': [[1.0, 5.0]]}
    res_far = {'code': 'resonance', 'freq_hz': 2600.0, 'times': [[1.0, 5.0]]}
    click_a = {'code': 'click', 'freq_hz': None, 'times': [[3.0, 3.0]]}
    click_b = {'code': 'click', 'freq_hz': None, 'times': [[3.03, 3.03]]}
    click_far = {'code': 'click', 'freq_hz': None, 'times': [[6.0, 6.0]]}
    out = aw.label_findings([res_a, click_a], [res_b, click_b])
    assert out['source'] == [res_b, click_b] and out['fixed'] == [] and out['added'] == []
    out = aw.label_findings([res_a, click_a], [res_far, click_far])
    assert out['fixed'] == [res_a, click_a]
    assert out['added'] == [res_far, click_far] and out['source'] == []
    dc = {'code': 'dc', 'freq_hz': None, 'times': []}
    assert aw.label_findings([dc], [dict(dc)])['source'] == [dc]


def test_mix_others(tmp_path):
    a, b, c = tmp_path / 'a.wav', tmp_path / 'b.wav', tmp_path / 'c.wav'
    sf.write(str(a), np.full((100, 2), 0.1), SR, subtype='FLOAT')
    sf.write(str(b), np.full((300, 2), 0.2), SR, subtype='FLOAT')
    sf.write(str(c), np.full((100, 2), 0.5), 44100, subtype='FLOAT')
    m = aw.mix_others([a, b, c], SR, 200)
    assert m.shape == (200,)
    assert m[0] == pytest.approx(0.3) and m[150] == pytest.approx(0.2)


def test_dc_offset_finding_gets_its_own_suggestion():
    # R33: the finding code is 'dc_offset'; it must not fall back to the generic text.
    f = aw._suggest({'code': 'dc_offset'})
    assert f['suggestion'] == {'fr': 'L\'IA retire le décalage continu.', 'en': 'The AI removes the DC offset.'}
    assert 'dc' not in aw.SUGGESTIONS
