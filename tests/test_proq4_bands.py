import math
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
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
                {'index': 4, 'display_text': '8.000'}, {'index': 0, 'text': 'Used'},
                {'index': 1, 'text': 'Enabled'}, {'index': 5, 'text': 'Bell'},
                {'index': 11, 'text': 'Dynamics Manual'}, {'index': 12, 'text': '-30.0 dB'}]
        verify_readback(exp, good)
        bad = [dict(good[0], display_text='770.0 Hz')] + good[1:]
        with self.assertRaises(ValueError):
            verify_readback(exp, bad)
        with self.assertRaises(ValueError):
            verify_readback(exp, good[1:])

    def test_probed_texts_pinned(self):
        # strings probed on the real Pro-Q 4 via mastering-host render
        bands = [cand('low_cut', hz=140, slope=24), cand('high_shelf', hz=10000, gain_db=-1),
                 cand('notch_dynamic', hz=744, range_db=-4, q=8, threshold_db=-30)]
        _, exp = band_changes(fake_inspect(), bands)
        texts = {e['index']: e['want'] for e in exp if e['kind'] == 'text'}
        self.assertEqual(texts[5], 'Low Cut')
        self.assertEqual(texts[6], '24 dB/oct')
        self.assertEqual(texts[0], 'Used')
        self.assertEqual(texts[1], 'Enabled')
        self.assertEqual(texts[24 + 5], 'High Shelf')
        self.assertEqual(texts[48 + 5], 'Bell')
        self.assertEqual(texts[48 + 11], 'Dynamics Manual')
        self.assertIn({'index': 48 + 12, 'want': -30.0, 'kind': 'db'}, exp)

    def test_wrong_shape_detected(self):
        _, exp = band_changes(fake_inspect(), [cand('low_cut', hz=140, slope=24)])
        rb = [{'index': 2, 'text': '140.00 Hz'}, {'index': 0, 'text': 'Used'},
              {'index': 1, 'text': 'Enabled'}, {'index': 6, 'text': '24 dB/oct'},
              {'index': 5, 'text': 'Bell'}]
        with self.assertRaises(ValueError):
            verify_readback(exp, rb)
        rb[-1]['text'] = 'Low Cut'
        verify_readback(exp, rb)

    def test_missing_key_is_valueerror(self):
        with self.assertRaises(ValueError):
            band_changes(fake_inspect(), [cand('bell', hz=500, q=1)])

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
