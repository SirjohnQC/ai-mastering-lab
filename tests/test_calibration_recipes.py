import math
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import numpy as np
import soundfile as sf
from mastering_lab import calibration_recipes as cr
from mastering_lab import plugin_calibration as pc

SHIFT = 100   # fake indices differ from the real ones: settings must come from names

SATURN_NAMES = ['Mix', 'Output Gain', 'Num Active Bands', 'Band 1 Style', 'Band 1 Drive',
                'Band 1 Mix', 'Band 1 Crossover Frequency', 'Band 2 Mix', 'Band 1 Level', 'Band 2 Level']
PROC_NAMES = ['Style', 'Threshold', 'Ratio', 'Knee', 'Attack', 'Release', 'Auto Gain', 'Dry Gain']
PRODS_NAMES = ['Mode', 'Threshold', 'Range', 'High-Pass Frequency']
PROG_NAMES = ['Threshold', 'Ratio', 'Range', 'Style', 'Attack', 'Release']


def inspect_for(names, drop=None):
    return {'name': 'x', 'parameters': [
        {'index': SHIFT + i, 'name': n, 'automatable': True, 'text': ''}
        for i, n in enumerate(names) if n != drop]}


def params_for(names):
    return {n: SHIFT + i for i, n in enumerate(names)}


def saturn_text(name, v):
    if name == 'Band 1 Style':
        return {0.222: 'Warm Tape', 0.037: 'Clean Tube'}.get(round(v, 3), 'Hard Tube')
    if name in ('Output Gain', 'Band 1 Level', 'Band 2 Level'): return f'{(v - 0.5) * 72:.2f} dB'
    if name == 'Num Active Bands': return str(int(round(v * 5)) + 1)
    if name == 'Band 1 Crossover Frequency': return f'{40 * 450 ** v:.2f} Hz'
    return f'{v * 100:.1f}%'


class FakeSaturn:
    """Echoes plausible texts; adds a 2nd harmonic whose level depends on drive (canned table)."""

    def __init__(self, table, drop=None, fail_render=False):
        self.table, self.drop, self.fail_render = table, drop, fail_render
        self.calls = []

    def __call__(self, exe, cmd, *, plugin, **kw):
        self.calls.append(cmd)
        if cmd == 'inspect':
            return inspect_for(SATURN_NAMES, self.drop)
        if self.fail_render: raise RuntimeError('boom')
        sets = dict(kw['parameter_changes'])
        names = {SHIFT + i: n for i, n in enumerate(SATURN_NAMES)}
        x, sr = sf.read(str(kw['input_file']), always_2d=True)
        y = x.copy()
        style = 'tape' if round(sets.get(SHIFT + 3, 0.222), 3) == 0.222 else 'tube'
        drive = sets.get(SHIFT + 4)
        peak = np.abs(x).max()
        if drive is not None and peak > 0:
            r = 10 ** (self.table[style][round(drive, 2)] / 20)
            t = np.arange(len(x)) / sr
            y = x + (r * peak * np.sin(2 * np.pi * 400 * t))[:, None]
        sf.write(str(kw['output_file']), y, sr, subtype='FLOAT')
        return {'parameter_changes': [{'index': i, 'text': saturn_text(names[i], v), 'display_text': None}
                                      for i, v in kw['parameter_changes']]}


class RecipeTests(unittest.TestCase):
    def setUp(self):
        w = warnings.catch_warnings(); w.__enter__(); self.addCleanup(w.__exit__, None, None, None)
        warnings.simplefilter('error', RuntimeWarning)
        self.td = tempfile.TemporaryDirectory(); self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        tape = cr.standin_harmonics_db('tape', 0.6)
        tube = cr.standin_harmonics_db('tube', 1.2)
        self.table = {'tape': {0.0: -60.0, 0.25: -50.0, 0.5: tape, 0.75: -20.0, 1.0: -10.0},
                      'tube': {0.0: -55.0, 0.25: -45.0, 0.5: -35.0, 0.75: tube, 1.0: -12.0}}

    def calibrate(self, recipe, runner):
        plug = self.root / f'{recipe.plugin_name}.vst3'; plug.write_bytes(b'bin')
        return pc.calibrate_all(self.root, [recipe], runner=runner, host=str(self.root / 'h.exe'),
                                plugin_paths={recipe.plugin_name: str(plug)})[recipe.plugin_name]

    def test_all_recipes_list(self):
        self.assertEqual([r.plugin_name for r in cr.ALL_RECIPES],
                         ['FabFilter Pro-Q 4', 'FabFilter Saturn 2', 'FabFilter Pro-C 3',
                          'FabFilter Pro-DS', 'FabFilter Pro-G'])
        self.assertIs(cr.ALL_RECIPES[0], pc.PROQ4_RECIPE)
        for r in cr.ALL_RECIPES[1:]:
            self.assertTrue(callable(r.settings_for), r.plugin_name)

    def test_saturn_ready_and_picks_matching_drive(self):
        e = self.calibrate(cr.SATURN2_RECIPE, FakeSaturn(self.table))
        self.assertEqual(e['status'], 'ready', e)
        idx = e['parameters']
        sets = dict(cr.SATURN2_RECIPE.settings_for(
            {'style': 'tape', 'drive': 0.6, 'mix': 0.12, 'band': 'full'}, e))
        self.assertAlmostEqual(sets[idx['Band 1 Drive']], 0.5, places=3)
        self.assertAlmostEqual(sets[idx['Band 1 Style']], 0.2222, places=3)
        self.assertAlmostEqual(sets[idx['Mix']], 0.12, places=6)
        self.assertEqual(sets[idx['Num Active Bands']], 0.0)
        self.assertTrue(all(0 <= v <= 1 for v in sets.values()))
        low = dict(cr.SATURN2_RECIPE.settings_for(
            {'style': 'tube', 'drive': 1.2, 'mix': 0.5, 'band': 'low', 'split_hz': 200}, e))
        self.assertAlmostEqual(low[idx['Band 1 Drive']], 0.75, places=3)
        self.assertAlmostEqual(low[idx['Band 1 Style']], 0.037, places=3)
        self.assertAlmostEqual(low[idx['Num Active Bands']], 0.2)
        self.assertAlmostEqual(40 * 450 ** low[idx['Band 1 Crossover Frequency']], 200, delta=1)
        self.assertEqual(low[idx['Band 2 Mix']], 0.0)

    def test_saturn_low_mode_compensates_band1_level(self):
        e = self.calibrate(cr.SATURN2_RECIPE, FakeSaturn(self.table))
        self.assertEqual(e['status'], 'ready', e)
        idx, resp = e['parameters'], e['response']
        self.assertLessEqual(abs(resp['low_check_db']), cr.SAT_LOW_TOLERANCE_DB)
        resp['tube']['gain_db'] = [3.0] * 5                 # plugin's wet band is 3 dB hot
        resp['low_band_gain_db'] = 1.0                      # and lifts the band above the split by 1 dB
        low = dict(cr.SATURN2_RECIPE.settings_for(
            {'style': 'tube', 'drive': 1.2, 'mix': 0.5, 'band': 'low', 'split_hz': 200}, e))
        x = cr._sat_signal()
        want = cr._rms_ratio_db(cr.st.saturate(x, cr.SR, 'tube', 1.2, 1.0)[cr.SR // 4:], x[cr.SR // 4:]) - 3.0
        self.assertAlmostEqual((low[idx['Band 1 Level']] - 0.5) * 72, want, places=3)
        self.assertAlmostEqual((low[idx['Band 2 Level']] - 0.5) * 72, -1.0, places=3)
        self.assertAlmostEqual(low[idx['Output Gain']], 0.5)
        full = dict(cr.SATURN2_RECIPE.settings_for({'style': 'tube', 'drive': 1.2, 'mix': 0.5}, e))
        self.assertEqual(full[idx['Band 1 Level']], 0.5)

    def test_saturn_low_band_mismatch_not_ready(self):
        class Hot(FakeSaturn):                              # boosts lows only in low-band mode
            def __call__(self, exe, cmd, *, plugin, **kw):
                out = super().__call__(exe, cmd, plugin=plugin, **kw)
                sets = dict(kw.get('parameter_changes') or [])
                if cmd == 'render' and sets.get(SHIFT + 2) == 0.2:
                    y, sr = sf.read(str(kw['output_file']), always_2d=True)
                    sf.write(str(kw['output_file']), y * 10 ** (3 / 20), sr, subtype='FLOAT')
                return out
        e = self.calibrate(cr.SATURN2_RECIPE, Hot(self.table))
        self.assertEqual(e['status'], 'needs_attention')
        self.assertIn('low band', e['reason'])

    def test_saturn_response_failure_not_ready(self):
        e = self.calibrate(cr.SATURN2_RECIPE, FakeSaturn(self.table, fail_render=True))
        self.assertEqual(e['status'], 'needs_attention')
        maps = cr.SATURN2_RECIPE.probe(FakeSaturn(self.table), 'h', 'p', self.root,
                                       inspect=inspect_for(SATURN_NAMES))
        resp = cr.SATURN2_RECIPE.response(FakeSaturn(self.table, fail_render=True), 'h', 'p', self.root, maps)
        self.assertIn('error', resp)
        self.assertFalse(cr.SATURN2_RECIPE.passes({'maps': maps, 'response': resp}))

    def test_saturn_far_from_standin_not_ready(self):
        flat = {s: {k: -100.0 + 4 * k for k in v} for s, v in self.table.items()}   # grows, far too low
        e = self.calibrate(cr.SATURN2_RECIPE, FakeSaturn(flat))
        self.assertEqual(e['status'], 'needs_attention')
        self.assertIn('out of reach', e['reason'])   # the recipe's own reason reaches the cache

    def test_missing_param_passes_false(self):
        cases = [(cr.SATURN2_RECIPE, SATURN_NAMES), (cr.PROC3_RECIPE, PROC_NAMES),
                 (cr.PRODS_RECIPE, PRODS_NAMES), (cr.PROG_RECIPE, PROG_NAMES)]
        for recipe, names in cases:
            self.assertEqual(sorted(recipe.params.values()), sorted(names), recipe.plugin_name)
            calls = []
            def runner(*a, **kw):
                calls.append(a); raise AssertionError('must not render')
            maps = recipe.probe(runner, 'h', 'p', self.root, inspect=inspect_for(names, drop=names[1]))
            self.assertIn(names[1], maps.get('error', ''))
            self.assertFalse(recipe.passes({'maps': maps, 'response': {}}), recipe.plugin_name)
            self.assertFalse(recipe.passes({'maps': None, 'response': None}))
            self.assertEqual(calls, [])

    def test_proc3_auto_gain_off_and_offset(self):
        idx = params_for(PROC_NAMES)
        cal = {'parameters': idx, 'maps': {'ok': True}, 'response': {'threshold_offset_db': -2.5}}
        sets = dict(cr.PROC3_RECIPE.settings_for({'threshold_db': -20.0, 'ratio': 2.0}, cal))
        self.assertEqual(sets[idx['Auto Gain']], 0.0)
        self.assertEqual(sets[idx['Dry Gain']], 0.0)
        self.assertEqual(sets[idx['Knee']], 0.0)
        self.assertAlmostEqual(sets[idx['Threshold']], (-22.5 + 60) / 60)
        self.assertAlmostEqual(sets[idx['Ratio']], 0.4)
        self.assertAlmostEqual(250 * sets[idx['Attack']] ** 3, 15, delta=0.1)
        self.assertEqual(sets[idx['Style']], 0.0)

    def test_proc3_passes(self):
        maps = {'ok': True, 'cases': []}
        good = {'threshold_offset_db': -2.6, 'best_rms_db': 0.3}
        self.assertTrue(cr.PROC3_RECIPE.passes({'maps': maps, 'response': good}))
        self.assertFalse(cr.PROC3_RECIPE.passes({'maps': maps, 'response': {**good, 'best_rms_db': 4.0}}))
        self.assertFalse(cr.PROC3_RECIPE.passes({'maps': maps, 'response': {'error': 'x'}}))

    def test_prog_style_chosen_by_text(self):
        def texts(name, v):
            if name == 'Style':
                return ['Classic', 'Clean', 'Vocal', 'Guitar', 'Upward'][min(4, int(v * 5))]
            return {'Threshold': f'{v * 60 - 60:.2f} dB', 'Ratio': '2.00:1', 'Range': '6.00 dB',
                    'Attack': '2.000 ms', 'Release': '150.0 ms'}[name]
        names = {SHIFT + i: n for i, n in enumerate(PROG_NAMES)}
        def runner(exe, cmd, *, plugin, **kw):
            sf.write(str(kw['output_file']), np.zeros((4800, 2)), 48000, subtype='FLOAT')
            return {'parameter_changes': [{'index': i, 'text': texts(names[i], v)}
                                          for i, v in kw['parameter_changes']]}
        maps = cr.PROG_RECIPE.probe(runner, 'h', 'p', self.root, inspect=inspect_for(PROG_NAMES))
        self.assertTrue(maps['ok'], maps)
        self.assertEqual(maps['style_text'], 'Vocal')
        self.assertTrue(0.4 <= maps['style_value'] < 0.6)
        cal = {'parameters': params_for(PROG_NAMES), 'maps': maps,
               'response': {'range_db': [3.0, 6.0, 9.0], 'atten_db': [-3.0, -6.0, -9.0]}}
        sets = dict(cr.PROG_RECIPE.settings_for({'threshold_db': -40.0, 'depth_db': -6}, cal))
        idx = cal['parameters']
        self.assertEqual(sets[idx['Style']], maps['style_value'])
        self.assertAlmostEqual(sets[idx['Range']], cr.prog_range_normalized(6.0), places=2)
        self.assertAlmostEqual(sets[idx['Threshold']], 20 / 60)
        self.assertAlmostEqual(sets[idx['Ratio']], 0.4)

    def test_prods_maps_range_and_threshold(self):
        idx = params_for(PRODS_NAMES)
        ref = cr.prods_reference_db(7000, -3, 2)
        self.assertLess(ref, -0.3)
        cal = {'parameters': idx, 'maps': {'ok': True},
               'response': {'range_db': [1.0, 3.0, 6.0], 'reduction_db': [ref, 2 * ref, 4 * ref],
                            'threshold_offset_db': 0.0}}
        sets = dict(cr.PRODS_RECIPE.settings_for(
            {'hz': 7000, 'range_db': -3, 'q': 2, 'threshold_db': -35.0}, cal))
        self.assertAlmostEqual(sets[idx['Range']], 1 / 24, places=4)
        self.assertAlmostEqual(sets[idx['Threshold']], 25 / 60)
        # R36: the matched offset moves the Pro-Q band threshold to Pro-DS's detector.
        cal['response']['threshold_offset_db'] = -6.0
        sets = dict(cr.PRODS_RECIPE.settings_for(
            {'hz': 7000, 'range_db': -3, 'q': 2, 'threshold_db': -35.0}, cal))
        self.assertAlmostEqual(sets[idx['Threshold']], cr.prods_threshold_normalized(-41.0))
        # No matched threshold: Pro-DS is never set from the Pro-Q band threshold (fails closed).
        del cal['response']['threshold_offset_db']
        with self.assertRaises(ValueError):
            cr.PRODS_RECIPE.settings_for({'hz': 7000, 'range_db': -3, 'q': 2, 'threshold_db': -35.0}, cal)
        self.assertEqual(sets[idx['Mode']], 0.0)
        self.assertAlmostEqual(2000 * 10 ** sets[idx['High-Pass Frequency']], 5465, delta=30)
        with self.assertRaises(ValueError):
            cr.PRODS_RECIPE.settings_for({'hz': 7000, 'range_db': -3, 'q': 2, 'threshold_db': None}, cal)

    def test_maps(self):
        self.assertAlmostEqual(cr.ratio_normalized(2.0), 0.4)
        self.assertAlmostEqual(cr.ratio_normalized(1.5), 0.3)
        self.assertAlmostEqual(cr.ratio_normalized(1.375), 0.25)
        self.assertAlmostEqual(cr.prog_range_normalized(5.44), 0.26, places=3)
        self.assertTrue(math.isclose(cr.prods_threshold_normalized(-60), 0.15))
        self.assertAlmostEqual(cr.prods_threshold_normalized(-30), 0.5)


if __name__ == '__main__':
    unittest.main()
