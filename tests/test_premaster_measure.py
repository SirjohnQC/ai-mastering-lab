import sys
import tempfile
import unittest
import warnings
from pathlib import Path
import numpy as np
import pytest
import soundfile as sf
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from mastering_lab.premaster_measure import measure_stem, measure_song, band_threshold_db


def pinkish(n, rng):
    w = rng.standard_normal(n)
    spec = np.fft.rfft(w)
    f = np.maximum(np.arange(len(spec)), 1)
    x = np.fft.irfft(spec / np.sqrt(f), n)
    return x / np.std(x) * 0.05


class PremasterMeasureTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.rng = np.random.default_rng(1234)

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, x, sr=48000):
        p = self.dir / name
        sf.write(str(p), x.astype('float32'), sr)
        return str(p)

    def test_resonance_found(self):
        sr = 48000
        n = sr * 6
        t = np.arange(n) / sr
        x = pinkish(n, self.rng) + 0.02 * np.sin(2 * np.pi * 744 * t)
        m = measure_stem(self.write('res.wav', np.stack([x, x], 1)))
        self.assertTrue(m['resonances'])
        hz, prom = m['resonances'][0]
        self.assertLess(abs(hz - 744) / 744, 0.02)
        self.assertGreaterEqual(prom, 9)
        self.assertFalse(m['silent'])
        self.assertLessEqual(len(m['resonances']), 8)

    def test_stereo_corr(self):
        n = 48000 * 3
        a = pinkish(n, self.rng)
        b = pinkish(n, self.rng)
        same = measure_stem(self.write('same.wav', np.stack([a, a], 1)))
        diff = measure_stem(self.write('diff.wav', np.stack([a, b], 1)))
        self.assertGreater(same['stereo_corr'], 0.99)
        self.assertLess(diff['stereo_corr'], 0.2)

    def test_silent(self):
        m = measure_stem(self.write('zero.wav', np.zeros((48000 * 2, 2))))
        self.assertTrue(m['silent'])
        self.assertEqual(m['resonances'], [])

    def test_mono_and_44k(self):
        n = 44100 * 3
        mono = measure_stem(self.write('mono.wav', pinkish(n, self.rng), 44100))
        self.assertIn('bands_rel', mono)
        st = measure_stem(self.write('st44.wav', np.stack([pinkish(n, self.rng)] * 2, 1), 44100))
        self.assertEqual(set(st['bands_rel']), set(st['quiet_floor_rel']))
        self.assertGreater(st['stereo_corr'], 0.99)
        self.assertEqual(st['bands_rel'][31.5] <= 0, True)

    def test_keys_and_bands(self):
        n = 48000 * 3
        m = measure_stem(self.write('k.wav', np.stack([pinkish(n, self.rng)] * 2, 1)))
        for k in ('peak_dbfs', 'rms_dbfs', 'active_pct', 'stereo_corr', 'bands_rel',
                  'quiet_floor_rel', 'resonances', 'lowest_real_band_hz', 'silent'):
            self.assertIn(k, m)
        self.assertEqual(max(m['bands_rel'].values()), 0.0)
        self.assertIn(20000, m['bands_rel'])

    def test_song_masking(self):
        n = 48000 * 3
        v = self.write('1 Lead Vocals.wav', np.stack([pinkish(n, self.rng)] * 2, 1))
        g = self.write('2 Guitar.wav', np.stack([pinkish(n, self.rng) * 0.5] * 2, 1))
        z = self.write('3 Bass.wav', np.zeros((n, 2)))
        s = measure_song({'vox': v, 'gtr': g, 'bass': z})
        self.assertEqual(set(s['stems']), {'vox', 'gtr', 'bass'})
        self.assertIn('gtr', s['masking'])
        self.assertNotIn('vox', s['masking'])
        self.assertLess(s['masking']['gtr'], 0)
        s2 = measure_song({'gtr': g})
        self.assertEqual(s2['masking'], {})

    def test_band_threshold(self):
        sr = 48000
        n = sr * 4
        t = np.arange(n) / sr
        x = 0.1 * np.sin(2 * np.pi * 1000 * t) * (1 + 0.5 * np.sin(2 * np.pi * 2 * t))
        p = self.write('bt.wav', np.stack([x, x], 1))
        a = band_threshold_db(p, 1000, 0)
        b = band_threshold_db(p, 1000, -6)
        self.assertAlmostEqual(a - b, 6, places=3)
        self.assertLess(a, 0)
        self.assertGreater(a, -40)
        z = self.write('btz.wav', np.zeros((n, 2)))
        self.assertTrue(np.isfinite(band_threshold_db(z, 1000, 0)))

    def test_no_warnings(self):
        with warnings.catch_warnings():
            warnings.simplefilter('error')
            measure_stem(self.write('z2.wav', np.zeros((48000, 2))))
            measure_stem(self.write('short.wav', pinkish(3000, self.rng)))


if __name__ == '__main__':
    unittest.main()


# ---- R26: ring probe (narrow-band level vs broadband, loudness-independent) ------------
def _probe_wavs(tmp, gain_ring=1.0, scale=1.0, low_rumble=0.0):
    sr = 48000
    n = sr * 3
    t = np.arange(n) / sr
    rng = np.random.default_rng(5)
    x = pinkish(n, rng) + 0.05 * gain_ring * np.sin(2 * np.pi * 744 * t) + low_rumble * np.sin(2 * np.pi * 40 * t)
    p = Path(tmp) / f'p-{gain_ring}-{scale}-{low_rumble}.wav'
    sf.write(p, np.column_stack([x, x]) * scale, sr, subtype='FLOAT')
    return p


def test_probe_level_is_loudness_independent(tmp_path):
    from mastering_lab.premaster_measure import probe
    a = probe(_probe_wavs(tmp_path), [744])[744]
    b = probe(_probe_wavs(tmp_path, scale=0.25), [744])[744]
    assert abs(a['level_rel_db'] - b['level_rel_db']) < 0.05
    assert a['prom_db'] > 9


def test_probe_level_falls_with_the_ring(tmp_path):
    from mastering_lab.premaster_measure import probe
    loud = probe(_probe_wavs(tmp_path), [744])[744]['level_rel_db']
    soft = probe(_probe_wavs(tmp_path, gain_ring=0.5), [744])[744]['level_rel_db']
    assert loud - soft > 3


def test_probe_ignores_energy_removed_far_below(tmp_path):
    # A low cut removing rumble far below must not make the ring look louder by much
    # (the old prominence-vs-smoothed-baseline measure moved several dB here).
    from mastering_lab.premaster_measure import probe
    with_rumble = probe(_probe_wavs(tmp_path, low_rumble=0.02), [744])[744]['level_rel_db']
    without = probe(_probe_wavs(tmp_path), [744])[744]['level_rel_db']
    assert abs(with_rumble - without) < 1.5


# ---- R33: a notch's job is measured at its centre (+-1/24 octave) on fine frames ----------
def _peaking(x, sr, hz, gain_db, q):
    from scipy import signal as sg
    A = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * hz / sr
    alpha = np.sin(w0) / (2 * q)
    b = [1 + alpha * A, -2 * np.cos(w0), 1 - alpha * A]
    a = [1 + alpha / A, -2 * np.cos(w0), 1 - alpha / A]
    return sg.lfilter(b, a, x, axis=0)


def _notch_wavs(tmp_path, hz, gain_db=-2.5, q=8):
    sr = 48000
    rng = np.random.default_rng(11)
    x = pinkish(sr * 6, rng)
    st = np.column_stack([x, x])
    src, out = tmp_path / 'src.wav', tmp_path / 'out.wav'
    sf.write(src, st, sr, subtype='FLOAT')
    sf.write(out, _peaking(st, sr, hz, gain_db, q), sr, subtype='FLOAT')
    return src, out


def _theory_centre_fall(hz, gain_db, q, sr=48000):
    """Power-average fall of the peaking filter over hz x 2^(+-1/24)."""
    from scipy import signal as sg
    A = 10 ** (gain_db / 40)
    w0 = 2 * np.pi * hz / sr
    alpha = np.sin(w0) / (2 * q)
    b = [1 + alpha * A, -2 * np.cos(w0), 1 - alpha * A]
    a = [1 + alpha / A, -2 * np.cos(w0), 1 - alpha / A]
    f = np.linspace(hz * 2 ** (-1 / 24), hz * 2 ** (1 / 24), 2001)
    _, h = sg.freqz(b, a, worN=f, fs=sr)
    return -10 * np.log10((np.abs(h) ** 2).mean())


def _fine_fall(src, out, hz):
    from mastering_lab.premaster_measure import probe
    return (probe(src, [hz], fine=True)[float(hz)]['level_rel_db']
            - probe(out, [hz], fine=True)[float(hz)]['level_rel_db'])


@pytest.mark.parametrize('hz', [311, 744])
def test_fine_probe_at_notch_centre_matches_the_filter(tmp_path, hz):
    # R33: on long frames (1.5 Hz bins) the +-1/24 octave band at 311 Hz spans ~17 bins, so
    # the measured fall is what the filter does there, within 0.15 dB.
    src, out = _notch_wavs(tmp_path, hz)
    fell = _fine_fall(src, out, hz)
    assert abs(fell - _theory_centre_fall(hz, -2.5, 8)) < 0.15, (fell, _theory_centre_fall(hz, -2.5, 8))


def _judge_notch(src, out, hz, gain_db):
    from mastering_lab.premaster_judge import judge_stem
    from mastering_lab.premaster_measure import probe
    fix = {'id': 'S:notch:1', 'action': 'notch', 'family': 'notch',
           'params': {'hz': float(hz), 'gain_db': gain_db, 'q': 8.0}}
    before = {'resonances': [], 'notch_probe': probe(src, [hz], fine=True)}
    after = {'resonances': [], 'notch_probe': probe(out, [hz], fine=True)}
    return judge_stem(before, after, [fix])


@pytest.mark.parametrize('hz', [311, 744])
def test_2_5db_q8_notch_on_a_synthetic_stem_is_kept(tmp_path, hz):
    # R33 (re-targets R32's unreachable >= 2 dB test): the -2.5 dB Q8 notch does its job.
    src, out = _notch_wavs(tmp_path, hz, gain_db=-2.5)
    assert _fine_fall(src, out, hz) >= 1.0
    res = _judge_notch(src, out, hz, -2.5)
    assert res['keep'] == ['notch'] and res['drop'] == []


@pytest.mark.parametrize('hz', [311, 744])
def test_0db_notch_on_a_synthetic_stem_is_dropped(tmp_path, hz):
    src, out = _notch_wavs(tmp_path, hz, gain_db=0.0)
    res = _judge_notch(src, out, hz, 0.0)
    assert res['keep'] == [] and [d['family'] for d in res['drop']] == ['notch']
