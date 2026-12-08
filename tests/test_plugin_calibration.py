import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from mastering_lab import plugin_calibration as pc
from mastering_lab import proq4

OFFS = {'Used': 0, 'Enabled': 1, 'Frequency': 2, 'Gain': 3, 'Q': 4, 'Shape': 5,
        'Slope': 6, 'Dynamic Range': 9, 'Dynamics Auto': 11, 'Threshold': 12}


def fake_inspect(drop=None):
    params = []
    for n in range(1, 25):
        for name, off in OFFS.items():
            if drop == f'Band {n} {name}':
                continue
            params.append({'index': 24 * (n - 1) + off, 'name': f'Band {n} {name}',
                           'automatable': True, 'text': 'Unused'})
    return {'name': 'FabFilter Pro-Q 4', 'parameters': params}


class FakeRunner:
    def __init__(self, drop=None, wrong=False, exc=None):
        self.calls = []; self.drop = drop; self.wrong = wrong; self.exc = exc

    def __call__(self, executable, command, *, plugin, **kw):
        self.calls.append((command, str(plugin)))
        if self.exc: raise self.exc
        if command == 'inspect':
            return fake_inspect(self.drop)
        out = []
        for idx, v in kw['parameter_changes']:
            off = idx % 24
            name = next(k for k, o in OFFS.items() if o == off)
            out.append({'index': idx, 'text': self._text(name, v), 'display_text': None})
        Path(kw['output_file']).write_bytes(b'x')
        return {'parameter_changes': out}

    def _text(self, name, v):
        import math
        if self.wrong: return 'garbage'
        if name == 'Shape':
            return proq4.SHAPE_TEXT[min(proq4.SHAPES, key=lambda k: abs(proq4.SHAPES[k] - v))]
        if name == 'Slope':
            return f'{min(proq4.SLOPES, key=lambda k: abs(proq4.SLOPES[k] - v))} dB/oct'
        if name == 'Q': return f'{0.025 * 1600 ** v:.2f}'
        if name == 'Dynamic Range': return f'{v * 60 - 30:.1f} dB'
        if name == 'Threshold': return f'{v * 60 - 60:.1f} dB'
        if name == 'Dynamics Auto': return 'Dynamics Manual' if v >= 0.5 else 'Dynamics Auto'
        return 'x'


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(); self.addCleanup(self.td.cleanup)
        self.root = Path(self.td.name)
        self.plug = self.root / 'FabFilter Pro-Q 4.vst3'
        self.plug.write_bytes(b'binary-one')
        self.paths = {'FabFilter Pro-Q 4': str(self.plug)}
        self.host = str(self.root / 'host.exe')

    def run_cal(self, runner, **kw):
        return pc.calibrate_all(self.root, [pc.PROQ4_RECIPE], plugin_paths=self.paths,
                                runner=runner, host=self.host, **kw)

    def test_ready_cached_and_skipped(self):
        r = FakeRunner()
        res = self.run_cal(r)
        e = res['FabFilter Pro-Q 4']
        self.assertEqual(e['status'], 'ready', e)
        self.assertTrue((self.root / pc.CALIBRATION_PATH).exists())
        self.assertEqual(e['parameters']['Band 1 Shape'], 5)
        self.assertIn('parameters', e['inspect'])
        self.assertTrue(pc.ready(self.root, 'FabFilter Pro-Q 4'))
        self.assertEqual(pc.status_for(self.root, 'FabFilter Pro-Q 4')['status'], 'ready')
        n = len(r.calls)
        self.run_cal(r)
        self.assertEqual(len(r.calls), n)

    def test_changed_binary_recalibrates(self):
        r = FakeRunner(); self.run_cal(r); n = len(r.calls)
        self.plug.write_bytes(b'binary-two-longer')
        self.run_cal(r)
        self.assertGreater(len(r.calls), n)

    def test_recipe_version_change_recalibrates(self):
        import dataclasses
        r = FakeRunner(); e = self.run_cal(r)['FabFilter Pro-Q 4']; n = len(r.calls)
        self.assertEqual(e['version'], pc.PROQ4_RECIPE.version)
        self.assertTrue(pc.PROQ4_RECIPE.version)
        bumped = dataclasses.replace(pc.PROQ4_RECIPE, version='proq4-test-v9')
        e2 = pc.calibrate_all(self.root, [bumped], plugin_paths=self.paths, runner=r,
                              host=self.host)['FabFilter Pro-Q 4']
        self.assertGreater(len(r.calls), n)           # same identity, new version -> recalibrated
        self.assertEqual(e2['version'], 'proq4-test-v9')
        n = len(r.calls)
        pc.calibrate_all(self.root, [bumped], plugin_paths=self.paths, runner=r, host=self.host)
        self.assertEqual(len(r.calls), n)             # same version -> cached

    def test_timeout_needs_attention_and_continues(self):
        other = pc.Recipe(plugin_name='Other', params={}, probe=lambda *a, **k: {},
                          response=lambda *a, **k: {}, passes=lambda r: True)
        op = self.root / 'Other.vst3'; op.write_bytes(b'o')
        calls = []
        def runner(exe, cmd, *, plugin, **kw):
            calls.append(str(plugin))
            if 'Pro-Q' in str(plugin): raise subprocess.TimeoutExpired('host', 1)
            return {'name': 'Other', 'parameters': []}
        res = pc.calibrate_all(self.root, [pc.PROQ4_RECIPE, other], runner=runner, host=self.host,
                               plugin_paths={**self.paths, 'Other': str(op)})
        self.assertEqual(res['FabFilter Pro-Q 4']['status'], 'needs_attention')
        self.assertIn('timeout', res['FabFilter Pro-Q 4']['reason'].lower())
        self.assertEqual(res['Other']['status'], 'ready')
        self.assertFalse(pc.ready(self.root, 'FabFilter Pro-Q 4'))

    def test_missing_plugin(self):
        res = pc.calibrate_all(self.root, [pc.PROQ4_RECIPE], runner=FakeRunner(), host=self.host,
                               plugin_paths={'FabFilter Pro-Q 4': str(self.root / 'nope.vst3')})
        self.assertEqual(res['FabFilter Pro-Q 4']['status'], 'missing')

    def test_wrong_text_needs_attention(self):
        res = self.run_cal(FakeRunner(wrong=True))
        self.assertEqual(res['FabFilter Pro-Q 4']['status'], 'needs_attention')

    def test_missing_param_needs_attention(self):
        res = self.run_cal(FakeRunner(drop='Band 1 Threshold'))
        e = res['FabFilter Pro-Q 4']
        self.assertEqual(e['status'], 'needs_attention')
        self.assertIn('Threshold', e['reason'])

    def test_stop_returns_early_cache_valid(self):
        ev = threading.Event(); ev.set()
        r = FakeRunner()
        res = self.run_cal(r, stop=ev)
        self.assertEqual(r.calls, [])
        self.assertNotIn('FabFilter Pro-Q 4', res)
        p = self.root / pc.CALIBRATION_PATH
        if p.exists(): json.loads(p.read_text())
        self.assertEqual([x.name for x in p.parent.glob('*.tmp')] if p.parent.exists() else [], [])

    def test_progress_called(self):
        seen = []
        self.run_cal(FakeRunner(), progress=lambda name, status: seen.append((name, status)))
        self.assertEqual(seen[-1], ('FabFilter Pro-Q 4', 'ready'))

    def test_probe_texts_prefers_display_text(self):
        def runner(exe, cmd, *, plugin, parameter_changes, output_file, **kw):
            return {'parameter_changes': [{'index': i, 'text': 't', 'display_text': 'd' if i == 1 else None}
                                          for i, _ in parameter_changes]}
        out = pc.probe_texts(runner, self.host, 'p', [(0, .5), (1, .5)], self.root)
        self.assertEqual(out, ['t', 'd'])

    def test_identity_bundle(self):
        b = self.root / 'X.vst3' / 'Contents' / 'x86_64-win'; b.mkdir(parents=True)
        (b / 'X.vst3').write_bytes(b'abc')
        ident = pc.plugin_identity(self.root / 'X.vst3')
        self.assertEqual(set(ident), {'path', 'size', 'mtime_ns', 'sha256_16'})
        self.assertEqual(ident['size'], 3)

    def test_corrupt_cache_and_non_dict_entry(self):
        f = self.root / pc.CALIBRATION_PATH; f.parent.mkdir(parents=True)
        f.write_text('{not json')
        self.assertIsNone(pc.status_for(self.root, 'FabFilter Pro-Q 4'))
        f.write_text(json.dumps({'FabFilter Pro-Q 4': 'oops'}))
        self.assertIsNone(pc.status_for(self.root, 'FabFilter Pro-Q 4'))
        self.assertFalse(pc.ready(self.root, 'FabFilter Pro-Q 4'))
        res = self.run_cal(FakeRunner())
        self.assertEqual(res['FabFilter Pro-Q 4']['status'], 'ready')

    def test_save_failure_does_not_abort(self):
        other = pc.Recipe(plugin_name='Other', params={}, probe=lambda *a, **k: {},
                          response=lambda *a, **k: {}, passes=lambda r: True)
        op = self.root / 'Other.vst3'; op.write_bytes(b'o')
        from unittest import mock
        with mock.patch.object(pc.os, 'replace', side_effect=PermissionError('locked')):
            res = pc.calibrate_all(self.root, [pc.PROQ4_RECIPE, other], runner=FakeRunner(),
                                   host=self.host, plugin_paths={**self.paths, 'Other': str(op)})
        self.assertEqual(set(res), {'FabFilter Pro-Q 4', 'Other'})
        self.assertEqual(res['Other']['status'], 'ready')

    def test_raising_progress(self):
        def bad(*a): raise RuntimeError('ui gone')
        res = self.run_cal(FakeRunner(), progress=bad)
        self.assertEqual(res['FabFilter Pro-Q 4']['status'], 'ready')

    def test_merge_preserves_other_writer(self):
        inner = FakeRunner()
        cache = self.root / pc.CALIBRATION_PATH
        def runner(exe, cmd, **kw):
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({'Zed': {'status': 'ready'}}))
            return inner(exe, cmd, **kw)
        self.run_cal(runner)
        data = json.loads(cache.read_text())
        self.assertEqual(data['Zed'], {'status': 'ready'})
        self.assertEqual(data['FabFilter Pro-Q 4']['status'], 'ready')

    def test_concurrent_call_returns_immediately(self):
        r = FakeRunner()
        with pc._RUN_LOCK:
            res = self.run_cal(r)
        self.assertEqual(r.calls, [])
        self.assertEqual(res, {})


if __name__ == '__main__':
    unittest.main()
