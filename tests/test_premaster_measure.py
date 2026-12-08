import sys
import tempfile
import unittest
import warnings
from pathlib import Path
import numpy as np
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
