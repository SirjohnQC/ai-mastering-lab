import sys
import unittest
import warnings
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import numpy as np
from scipy import signal
from mastering_lab import premaster_standins as ps

SR = 48000


def tone(hz, db, secs=1.0, sr=SR):
    t = np.arange(int(secs * sr)) / sr
    s = 10 ** (db / 20) * np.sin(2 * np.pi * hz * t)
    return np.stack([s, s], 1)


def amp_at(x, hz, sr=SR):
    m = x[len(x) // 4:, 0]
    F = np.abs(np.fft.rfft(m * np.hanning(len(m))))
    f = np.fft.rfftfreq(len(m), 1 / sr)
    return F[np.argmin(np.abs(f - hz))]


class StandinTests(unittest.TestCase):
    def setUp(self):
        w = warnings.catch_warnings(); w.__enter__(); self.addCleanup(w.__exit__, None, None, None)
        warnings.simplefilter('error', RuntimeWarning)

    def test_saturate_shape_and_harmonics(self):
        x = tone(200, -12)
        for style in ('tape', 'tube'):
            y = ps.saturate(x, SR, style, 0.6, 1.0)
            self.assertEqual(y.shape, x.shape)
            self.assertEqual(y.dtype, np.float64)
            h = (amp_at(y, 400) ** 2 + amp_at(y, 600) ** 2) / amp_at(y, 200) ** 2
            h0 = (amp_at(x, 400) ** 2 + amp_at(x, 600) ** 2) / amp_at(x, 200) ** 2
            self.assertGreater(10 * np.log10(h), 10 * np.log10(h0 + 1e-30) + 20, style)

    def test_saturate_low_leaves_highs(self):
        x = tone(80, -10) + tone(3000, -12)
        y = ps.saturate_low(x, SR, 200, 'tube', 1.2, 0.5)
        self.assertEqual(y.shape, x.shape)
        self.assertLess(abs(20 * np.log10(amp_at(y, 3000) / amp_at(x, 3000))), 0.1)
        self.assertGreater(amp_at(y, 160), amp_at(x, 160) * 10)

    def test_compress_gr(self):
        x = tone(1000, -6)
        y, gr = ps.compress(x, SR, -20, 2)
        self.assertEqual(y.shape, x.shape)
        self.assertAlmostEqual(gr, -7, delta=1)

    def test_expand_limited_depth(self):
        x = tone(1000, -40)
        y = ps.expand(x, SR, -20)
        att = 20 * np.log10(amp_at(y, 1000) / amp_at(x, 1000))
        self.assertLess(att, -3)
        self.assertGreaterEqual(att, -6.1)

    def test_width_decorrelates_and_folds_down(self):
        rng = np.random.default_rng(1)
        m = rng.standard_normal(SR * 2) * 0.1
        x = np.stack([m, m], 1)
        y = ps.width(x, SR, 0.18)
        self.assertEqual(y.shape, x.shape)
        self.assertLess(np.corrcoef(y[:, 0], y[:, 1])[0, 1], 0.98)
        f, px = signal.welch(x.mean(1), SR, nperseg=8192)
        _, py = signal.welch(y.mean(1), SR, nperseg=8192)
        c = 250.0
        while c < 16000:
            k = (f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))
            loss = 10 * np.log10(py[k].sum() / px[k].sum())
            self.assertGreaterEqual(loss, -1.0, c)
            c *= 2 ** (1 / 3)

    def test_level(self):
        x = tone(1000, -6)
        self.assertTrue(np.all(ps.level(x, mute=True) == 0))
        self.assertEqual(ps.level(x, mute=True).shape, x.shape)
        np.testing.assert_allclose(ps.level(x, gain_db=-6), x * 10 ** (-6 / 20))
        np.testing.assert_allclose(ps.level(x), x)

    def test_reference_level(self):
        x = tone(1000, -6)
        x[: SR // 2] = 0
        # near-zero samples of the sine fall under -40 dBFS, so slightly above -9.03
        self.assertAlmostEqual(ps.reference_level_db(x), -8.83, delta=0.1)
        self.assertLess(ps.reference_level_db(np.zeros((100, 2))), -200)


if __name__ == '__main__':
    unittest.main()
