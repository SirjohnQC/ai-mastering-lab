"""Spectrum check on synthetic masters (48 kHz stereo, 20 s).

The "clean" base is pink noise shaped like a real master's long-term
spectrum: a steep high-pass at 35 Hz (true pink noise has as much energy
in 10-20 Hz as in any other octave, which the rumble rule rightly calls
rumble) and a gentle 4th-order roll-off from 10 kHz (flat pink noise has
far more energy above 20 kHz than music, which the ultrasonic rule
rightly flags). Neither filter is steep enough to look like a lossy cutoff.
"""
import numpy as np
import pytest
import soundfile as sf
from scipy.signal import butter, lfilter, sosfilt

from mastering_lab.learning_simulate import DEFAULT_SETTINGS
from mastering_lab.spectrum_check import scan_spectrum

RATE = 48000
SECONDS = 20
N = RATE * SECONDS
T = np.arange(N) / RATE
S = DEFAULT_SETTINGS['spectrum']


def scan(path):
    return scan_spectrum(path, S)


def _rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.asarray(x, dtype=np.float64) ** 2)))


def pink(level_dbfs=-20.0, seed=7, n=N):
    """Stereo pink noise (Kellet filter on white noise), shaped like a master."""
    rng = np.random.default_rng(seed)
    b = [0.049922035, -0.095993537, 0.050612699, -0.004408786]
    a = [1.0, -2.494956002, 2.017265875, -0.522189400]
    x = lfilter(b, a, rng.standard_normal((n, 2)), axis=0)
    x = sosfilt(butter(8, 35, 'highpass', fs=RATE, output='sos'), x, axis=0)
    x = sosfilt(butter(4, 10000, 'lowpass', fs=RATE, output='sos'), x, axis=0)
    return x * 10 ** ((level_dbfs - _rms_db(x)) / 20)


def sine(freq, level_dbfs, start=0.0, end=SECONDS):
    """Stereo sine with the given RMS level, only between start and end."""
    amp = np.sqrt(2) * 10 ** (level_dbfs / 20)
    y = amp * np.sin(2 * np.pi * freq * T)
    y[(T < start) | (T >= end)] = 0.0
    return np.repeat(y[:, None], 2, axis=1)


def _wav(tmp_path, x, name='master.wav'):
    path = tmp_path / name
    sf.write(str(path), np.asarray(x, dtype=np.float32), RATE, subtype='FLOAT')
    return path


def codes(result):
    return [f['code'] for f in result['findings']]


def test_pink_noise_is_clean(tmp_path):
    result = scan(_wav(tmp_path, pink()))
    assert result['findings'] == []
    assert result['sample_rate'] == RATE
    assert result['duration_s'] == pytest.approx(SECONDS, abs=0.01)


def test_note_sequence_no_findings(tmp_path):
    # 40 notes of 0.5 s, C major scale over 3 octaves (C3..C6), up then down.
    names = [0, 2, 4, 5, 7, 9, 11]
    scale = [130.81 * 2 ** ((12 * octave + step) / 12) for octave in range(3) for step in names]
    scale.append(130.81 * 8)  # C6
    order = scale + scale[-2::-1]
    x = pink()
    for i, freq in enumerate(order[:40]):
        x = x + sine(freq, -26.0, start=0.5 * i, end=0.5 * (i + 1))
    result = scan(_wav(tmp_path, x))
    assert [f for f in result['findings'] if f['severity'] != 'note'] == []


def test_held_bass_note_is_not_hum(tmp_path):
    # 60/120/180 Hz chord only in the loud first half; the quiet half is pink only.
    half = N // 2
    x = pink()
    x[half:] = pink(-35.0, seed=8)[half:]
    for freq in (60, 120, 180):
        x = x + sine(freq, -20.0, end=SECONDS / 2)
    result = scan(_wav(tmp_path, x))
    assert not any(f['code'] == 'hum' for f in result['findings'])


def test_ringing_tone_found_with_time(tmp_path):
    x = pink() + sine(3200, -26.0, start=6, end=16)
    result = scan(_wav(tmp_path, x))
    f = next(f for f in result['findings'] if f['code'] == 'resonance')
    assert abs(f['freq_hz'] - 3200) <= 6 and f['severity'] == 'warn'
    assert f['times'][0][0] == pytest.approx(6, abs=1) and f['times'][0][1] == pytest.approx(16, abs=1)
    assert '3.2 kHz' in f['en']
    assert '3,2 kHz' in f['fr']
    assert f['prominence_db'] >= S['res_prominence_db']


def test_mains_hum_found(tmp_path):
    # Hum at -24 dBFS per harmonic: at -40 dBFS it would sit below the pink
    # noise's own level in a 6 Hz bin at 60 Hz, so nothing could see it.
    x = pink()
    for freq in (60, 120, 180):
        x = x + sine(freq, -24.0)
    result = scan(_wav(tmp_path, x))
    assert any(f['code'] == 'hum' and abs(f['freq_hz'] - 60) <= 6 for f in result['findings'])
    assert not any(f['code'] == 'resonance' and abs(f['freq_hz'] - 180) <= 6 for f in result['findings'])
    hum = next(f for f in result['findings'] if f['code'] == 'hum')
    assert '60 Hz' in hum['en'] and '60 Hz' in hum['fr'] and hum['severity'] == 'warn'


def test_dc_offset_found(tmp_path):
    result = scan(_wav(tmp_path, pink() + 0.01))
    assert codes(result) == ['dc_offset']
    assert result['findings'][0]['severity'] == 'warn'


def test_rumble_found(tmp_path):
    result = scan(_wav(tmp_path, pink() + sine(10, -12.0)))
    assert 'rumble' in codes(result)
    f = next(f for f in result['findings'] if f['code'] == 'rumble')
    assert f['severity'] == 'warn' and f['prominence_db'] > S['rumble_rel_db']


def test_lossy_cutoff_is_a_note(tmp_path):
    # An MP3 decoder zeroes every band above its cutoff, a true brick wall.
    # A Butterworth low-pass (even 16th order) only falls about 6 dB in the
    # first 500 Hz, which no "30 dB within 500 Hz" rule can call a cutoff,
    # so the fixture zeroes the spectrum above 16 kHz instead.
    x = pink(-14.0)
    spec = np.fft.rfft(x, axis=0)
    spec[np.fft.rfftfreq(N, 1 / RATE) > 16000] = 0
    x = np.fft.irfft(spec, n=N, axis=0)
    result = scan(_wav(tmp_path, x))
    f = next(f for f in result['findings'] if f['code'] == 'lossy_cutoff')
    assert f['severity'] == 'note' and 15500 <= f['freq_hz'] <= 16500
    assert '16 kHz' in f['en'] and '16 kHz' in f['fr']
    assert [f for f in result['findings'] if f['severity'] != 'note'] == []


def test_butterworth_lowpass_is_not_a_cutoff(tmp_path):
    x = sosfilt(butter(16, 16000, fs=RATE, output='sos'), pink(), axis=0)
    assert 'lossy_cutoff' not in codes(scan(_wav(tmp_path, x)))


def test_ultrasonic_found(tmp_path):
    result = scan(_wav(tmp_path, pink() + sine(22000, -20.0)))
    assert 'ultrasonic' in codes(result)
    assert next(f for f in result['findings'] if f['code'] == 'ultrasonic')['severity'] == 'warn'


def test_ultrasonic_skipped_below_44100(tmp_path):
    rate = 32000
    n = rate * 5
    rng = np.random.default_rng(3)
    x = rng.standard_normal((n, 2)) * 0.1  # white noise: lots of top end
    path = tmp_path / 'low.wav'
    sf.write(str(path), x.astype(np.float32), rate, subtype='FLOAT')
    assert 'ultrasonic' not in codes(scan_spectrum(path, S))


def test_many_resonances_grouped(tmp_path):
    x = pink()
    for freq in (2500, 3500, 4500, 5500, 6500):
        x = x + sine(freq, -26.0)
    found = codes(scan(_wav(tmp_path, x)))
    assert 'many_resonances' in found and found.count('resonance') <= 1


def test_finding_shape(tmp_path):
    x = pink() + sine(3200, -26.0, start=6, end=16) + 0.01
    for f in scan(_wav(tmp_path, x))['findings']:
        assert set(f) == {'code', 'severity', 'freq_hz', 'times', 'prominence_db', 'fr', 'en'}
        assert f['severity'] in ('warn', 'note', 'block')
        assert len(f['times']) <= 3
        assert f['fr'] and f['en'] and f['fr'] != f['en']


def test_unreadable_raises(tmp_path):
    path = tmp_path / 'x.wav'
    path.write_text('not audio at all', encoding='utf-8')
    with pytest.raises(ValueError):
        scan(path)


def test_too_short_raises(tmp_path):
    path = tmp_path / 'short.wav'
    sf.write(str(path), np.zeros((1000, 2), dtype=np.float32), RATE, subtype='FLOAT')
    with pytest.raises(ValueError):
        scan(path)


def test_settings_section_is_coerced():
    from mastering_lab.learning_simulate import coerce_settings
    settings = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULT_SETTINGS.items()}
    settings['spectrum']['res_prominence_db'] = 'loud'
    out, problems = coerce_settings(settings)
    assert out['spectrum']['res_prominence_db'] == 12.0
    assert 'spectrum.res_prominence_db' in problems


def _tone_noise(seed=3, noise_dbfs=-40.0):
    rng = np.random.default_rng(seed)
    mono = 10 ** (-18 / 20) * np.sin(2 * np.pi * 220 * T) + 10 ** (noise_dbfs / 20) * rng.standard_normal(N) * 0.3
    return np.stack([mono, mono * 0.98], axis=1)


def test_scan_spectrum_reports_click(tmp_path):
    x = _tone_noise(noise_dbfs=-60.0)   # a quiet bed: the click stands out past click_ratio_db (45 dB)
    n = int(0.002 * RATE)
    shape = 0.5 * np.exp(-np.arange(n) / (0.0005 * RATE))
    i = int(5.0 * RATE)
    x[i:i + n, :] += shape[:, None]
    found = [f for f in scan(_wav(tmp_path, x))['findings'] if f['code'] == 'click']
    assert len(found) == 1
    assert found[0]['severity'] == 'warn'
    assert abs(found[0]['times'][0][0] - 5.0) < 0.02


def test_scan_spectrum_clean_master_has_no_click(tmp_path):
    assert 'click' not in codes(scan(_wav(tmp_path, _tone_noise())))
