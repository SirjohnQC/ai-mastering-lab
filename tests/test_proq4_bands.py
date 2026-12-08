import math
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from mastering_lab import proq4
from mastering_lab.proq4 import (band_changes, verify_readback, q_normalized,
                                 threshold_normalized, SHAPES, SLOPES)

OFFS = {'Used': 0, 'Enabled': 1, 'Frequency': 2, 'Gain': 3, 'Q': 4, 'Shape': 5,
        'Slope': 6, 'Dynamic Range': 9, 'Dynamics Auto': 11, 'Threshold': 12}


def fake_inspect():
    params = []
    for n in range(1, 25):
        for name, off in OFFS.items():
            params.append({'index': 24 * (n - 1) + off, 'name': f'Band {n} {name}',
                           'automatable': True, 'text': 'Unused'})
    return {'name': 'FabFilter Pro-Q 4', 'parameters': params}


def cand(action, **params):
    return {'action': action, 'params': params}


class BandTests(unittest.TestCase):
    def test_low_cut(self):
        ch, exp = band_changes(fake_inspect(), [cand('low_cut', hz=140, slope=24)])
        d = dict(ch)
        self.assertEqual(d[0], 1.0)
        self.assertEqual(d[1], 1.0)
        self.assertEqual(d[5], 0.2)
        self.assertEqual(d[6], 0.4)
        self.assertAlmostEqual(d[2], math.log(14) / math.log(3000))
        self.assertTrue(any(e['kind'] == 'hz' and e['index'] == 2 and e['want'] == 140 for e in exp))

    def test_notch_dynamic(self):
        ch, exp = band_changes(fake_inspect(), [cand('notch_dynamic', hz=744, range_db=-4, q=8,
                                                      threshold_db=-30)])
        d = dict(ch)
        self.assertAlmostEqual(d[9], 26 / 60)
        self.assertEqual(d[11], 1.0)
        self.assertAlmostEqual(d[12], 0.5)
        self.assertEqual(d[3], 0.5)
        self.assertAlmostEqual(d[4], math.log(8 / 0.025) / math.log(1600))
        self.assertIn({'index': 9, 'want': -4, 'kind': 'db'}, exp)

    def test_second_band_offsets_and_static_bell(self):
        ch, _ = band_changes(fake_inspect(), [cand('high_cut', hz=1000, slope=24),
                                              cand('notch', hz=300, gain_db=-3, q=4)])
        d = dict(ch)
        self.assertEqual(d[24], 1.0)
        self.assertEqual(d[5], 0.4)
        self.assertEqual(d[24 + 5], 0.0)
        self.assertAlmostEqual(d[24 + 3], 27 / 60)

    def test_threshold_clamp_and_none(self):
        self.assertAlmostEqual(threshold_normalized(-70), 12 / 60)
        self.assertAlmostEqual(threshold_normalized(0), 59.5 / 60)
        with self.assertRaises(ValueError):
            band_changes(fake_inspect(), [cand('notch_dynamic', hz=744, range_db=-4, q=8,
                                               threshold_db=None)])

    def test_too_many_bands_and_unknown(self):
        with self.assertRaises(ValueError):
            band_changes(fake_inspect(), [cand('bell', hz=1000, gain_db=1, q=1)] * 25)
        with self.assertRaises(ValueError):
            band_changes(fake_inspect(), [cand('wobble', hz=1000)])

    def test_verify_readback(self):
        _, exp = band_changes(fake_inspect(), [cand('notch_dynamic', hz=744, range_db=-4, q=8,
                                                     threshold_db=-30)])
        good = [{'index': 2, 'display_text': '744.00 Hz'}, {'index': 9, 'display_text': '-4.00 dB'},
                {'index': 4, 'display_text': '8.000'}]
        verify_readback(exp, good)
        bad = [dict(good[0], display_text='770.0 Hz')] + good[1:]
        with self.assertRaises(ValueError):
            verify_readback(exp, bad)
        with self.assertRaises(ValueError):
            verify_readback(exp, good[1:])

    def test_khz_and_text(self):
        verify_readback([{'index': 2, 'want': 1200, 'kind': 'hz'}],
                        [{'index': 2, 'display_text': '1.20 kHz'}])
        verify_readback([{'index': 5, 'want': 'Bell', 'kind': 'text'}],
                        [{'index': 5, 'display_text': 'Bell'}])
        with self.assertRaises(ValueError):
            verify_readback([{'index': 5, 'want': 'Bell', 'kind': 'text'}],
                            [{'index': 5, 'display_text': 'Low Cut'}])


if __name__ == '__main__':
    unittest.main()
