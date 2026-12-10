import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
import numpy as np
import soundfile as sf

from mastering_lab import calibration_recipes as cr
from mastering_lab import premaster_render as pr
from mastering_lab import premaster_standins as st
from mastering_lab import proq4
from mastering_lab.premaster_rules import apply_strength

SR = 48000
PQ, SAT, PROC, PROG, PRODS = ('FabFilter Pro-Q 4', 'FabFilter Saturn 2', 'FabFilter Pro-C 3',
                              'FabFilter Pro-G', 'FabFilter Pro-DS')
PATHS = {PQ: 'C:/fake/Pro-Q 4.vst3', SAT: 'C:/fake/Saturn 2.vst3', PROC: 'C:/fake/Pro-C 3.vst3',
         PROG: 'C:/fake/Pro-G.vst3', PRODS: 'C:/fake/Pro-DS.vst3'}
BAND_PARAMS = ['Used', 'Enabled', 'Frequency', 'Gain', 'Q', 'Shape', 'Slope', 'Dynamic Range',
               'Dynamics Auto', 'Threshold']
SHIFT = 1000   # fake indices differ from the real ones: everything must come from names
PROQ_NAMES = {SHIFT + (n - 1) * 30 + i: f'Band {n} {p}' for n in range(1, 25) for i, p in enumerate(BAND_PARAMS)}
PROQ_INSPECT = {'name': 'FabFilter Pro-Q 4', 'parameters': [
    {'index': i, 'name': nm, 'automatable': True, 'text': 'Unused' if nm.endswith('Used') else ''}
    for i, nm in PROQ_NAMES.items()]}
PROC_NAMES = ['Style', 'Threshold', 'Ratio', 'Knee', 'Attack', 'Release', 'Auto Gain', 'Dry Gain']
PROG_NAMES = ['Threshold', 'Ratio', 'Range', 'Style', 'Attack', 'Release']
PRODS_NAMES = ['Mode', 'Threshold', 'Range', 'High-Pass Frequency']
SAT_NAMES = ['Mix', 'Output Gain', 'Num Active Bands', 'Band 1 Style', 'Band 1 Drive', 'Band 1 Mix',
             'Band 1 Crossover Frequency', 'Band 2 Mix', 'Band 1 Level', 'Band 2 Level']


def _params(names, base):
    return {n: base + i for i, n in enumerate(names)}


def _entry(name, version, **extra):
    return {'status': 'ready', 'version': version, 'identity': {'path': PATHS[name], 'sha256_16': name[-6:]},
            'reason': '', **extra}


def calibration(saturn_ready=False, prods_ready=False, prods_matched=False):
    cal = {
        PQ: _entry(PQ, 'proq4-v1', inspect=PROQ_INSPECT,
                   parameters={nm: i for i, nm in PROQ_NAMES.items() if nm.startswith('Band 1 ')}),
        PROC: _entry(PROC, 'proc3-v1', parameters=_params(PROC_NAMES, 2000),
                     response={'threshold_offset_db': -2.2}),
        PROG: _entry(PROG, 'prog-v1', parameters=_params(PROG_NAMES, 3000), maps={'style_value': 0.5},
                     response={'range_db': [3.0, 6.0, 9.0], 'atten_db': [-3.0, -6.0, -9.0]}),
        PRODS: _entry(PRODS, 'prods-v1', parameters=_params(PRODS_NAMES, 4000),
                      response={'range_db': [1.0, 3.0, 6.0], 'reduction_db': [-0.5, -1.5, -3.0]}),
        SAT: _entry(SAT, 'saturn2-v2', parameters=_params(SAT_NAMES, 5000)),
    }
    if not saturn_ready:
        cal[SAT] = {'status': 'needs_attention', 'identity': None, 'reason': 'licence dialog'}
    if prods_matched:
        cal[PRODS]['response']['threshold_offset_db'] = -1.0
    if not prods_ready:
        cal[PRODS] = {'status': 'missing', 'identity': None, 'reason': 'not found'}
    return cal


def proq_text(name, v):
    kind = name.split(' ', 2)[2]
    if kind == 'Used': return 'Used' if v >= 0.5 else 'Unused'
    if kind == 'Enabled': return 'Enabled' if v >= 0.5 else 'Disabled'
    if kind == 'Frequency': return f'{10 * 3000 ** v:.1f} Hz'
    if kind in ('Gain', 'Dynamic Range'): return f'{v * 60 - 30:+.2f} dB'
    if kind == 'Q': return f'{0.025 * 1600 ** v:.3f}'
    if kind == 'Shape': return {round(s, 2): proq4.SHAPE_TEXT[k] for k, s in proq4.SHAPES.items()}[round(v, 2)]
    if kind == 'Slope': return {round(s, 2): f'{k} dB/oct' for k, s in proq4.SLOPES.items()}[round(v, 2)]
    if kind == 'Dynamics Auto': return 'Dynamics Manual' if v >= 0.5 else 'Dynamics Auto'
    if kind == 'Threshold': return f'{v * 60 - 60:.2f} dB'
    return str(v)


class FakeHost:
    """Copies input to output and echoes plausible readback texts (display_text is null)."""

    def __init__(self, fail=(), short=(), tail=None):
        self.fail, self.short, self.tail = set(fail), set(short), dict(tail or {})
        self.calls = []

    def __call__(self, exe, cmd, *, plugin, input_file=None, output_file=None, parameter_changes=(), **kw):
        name = next(n for n, p in PATHS.items() if p == str(plugin))
        self.calls.append({'plugin': name, 'cmd': cmd, 'sets': list(parameter_changes), 'exe': exe})
        if name in self.fail:
            raise RuntimeError(f'{name} crashed')
        x, sr = sf.read(str(input_file), dtype='float64', always_2d=True)
        if name in self.short:
            x = x[:-100]
        if name in self.tail:                          # host writes length + declared tail
            x = np.vstack([x, np.full((self.tail[name], x.shape[1]), 0.5)])
        sf.write(str(output_file), x, sr, subtype='FLOAT')
        out = []
        for idx, v in parameter_changes:
            text = proq_text(PROQ_NAMES[idx], v) if name == PQ else f'{v:.3f}'
            out.append({'index': idx, 'requested': v, 'actual': v, 'text': text, 'display_text': None})
        return {'status': 'ok', 'parameter_changes': out, 'tail_samples': self.tail.get(name, 0)}


def tone_noise(n=SR // 2, ch=2, seed=3):
    rng = np.random.default_rng(seed)
    t = np.arange(n) / SR
    s = 0.1 * rng.standard_normal(n) + 0.2 * np.sin(2 * np.pi * 440 * t) * (t > 0.1)
    return np.repeat(s[:, None], ch, axis=1)


def fix(fid, action, params, role='guitar', stem='Gtr'):
    return {'id': fid, 'stem': stem, 'role': role, 'action': action, 'params': params,
            'plugin': 'ignored', 'strength_range': [0, 1]}


EQ_FIXES = [
    fix('Gtr:low_cut:1', 'low_cut', {'hz': 80, 'slope': 24}),
    fix('Gtr:bell:1', 'bell', {'hz': 180, 'gain_db': -2.0, 'q': 1.4}),
    fix('Gtr:notch:1', 'notch', {'hz': 744, 'gain_db': -2.5, 'q': 8}),
    fix('Gtr:deharsh_dynamic:1', 'deharsh_dynamic', {'hz': 3000, 'range_db': -2, 'q': 1.5, 'threshold_db': None}),
]


class Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory(); self.addCleanup(self.td.cleanup)
        self.dir = Path(self.td.name)
        self.src = self.dir / 'Gtr.wav'
        sf.write(str(self.src), tone_noise(), SR, subtype='PCM_24')

    def render(self, fixes, host=None, cal=None, src=None):
        self.host = host or FakeHost()
        return pr.render_stem(src or self.src, self.dir / 'out.wav', fixes, root=self.dir,
                              runner=self.host, host='C:/fake/host.exe', calibration=cal or calibration())


class FixesForTests(unittest.TestCase):
    def test_drops_unapplied_scales_and_override_wins(self):
        cands = [
            {**fix('A:bell:1', 'bell', {'hz': 3500, 'gain_db': 1.5, 'q': 0.7}, stem='A'), 'strength_range': [0, 1.5]},
            {**fix('A:width:1', 'width', {'blend': 0.18}, stem='A'), 'strength_range': [0, 0.18]},
            {**fix('O:level:1', 'level', {'mute': True}, role='fx_other', stem='O'), 'strength_range': [1, 1]},
        ]
        decisions = {'A:bell:1': {'apply': True, 'strength': 0.5, 'reason': 'r'},
                     'A:width:1': {'apply': False, 'strength': 1.0, 'reason': 'r'},
                     'O:level:1': {'apply': True, 'strength': 0.5, 'reason': 'r', 'params': {'gain_db': -12}}}
        out = pr.fixes_for(cands, decisions)
        self.assertEqual(sorted(out), ['A', 'O'])
        self.assertEqual([f['id'] for f in out['A']], ['A:bell:1'])
        self.assertEqual(out['A'][0]['params'], apply_strength(cands[0], 0.5)['params'])
        self.assertAlmostEqual(out['A'][0]['params']['gain_db'], 0.75)
        # the explicit answer is used verbatim: not scaled, and the old mute is gone
        self.assertEqual(out['O'][0]['params'], {'gain_db': -12})
        self.assertEqual(cands[2]['params'], {'mute': True})    # candidates untouched

    def test_missing_decision_is_not_applied(self):
        self.assertEqual(pr.fixes_for([fix('A:bell:1', 'bell', {'hz': 1, 'gain_db': 1})], {}), {})


class SlotTests(Base):
    def test_all_eq_bands_in_one_proq_call_with_readback(self):
        res = self.render(EQ_FIXES)
        self.assertEqual([c['plugin'] for c in self.host.calls], [PQ])
        self.assertEqual(Path(self.host.calls[0]['exe']), Path('C:/fake/host.exe'))
        self.assertTrue(Path(self.host.calls[0]['exe']).is_absolute())
        names = [PROQ_NAMES[i] for i, _ in self.host.calls[0]['sets']]
        self.assertEqual(sum(n.endswith(' Used') for n in names), 4)
        self.assertIn('Band 3 Threshold', names)           # R1: dynamic threshold filled (cut, notch, deharsh, tone)
        self.assertEqual(res['failed'], [])
        self.assertEqual([a['id'] for a in res['applied']], [EQ_FIXES[i]['id'] for i in (0, 2, 3, 1)])
        for a in res['applied']:
            self.assertTrue(a['real']); self.assertEqual(a['plugin'], PQ); self.assertNotIn('standin_for', a)
            self.assertTrue(a['readback'])
        thr = next(a for a in res['applied'] if a['id'].startswith('Gtr:deharsh'))['params']['threshold_db']
        from mastering_lab.premaster_measure import band_threshold_db
        self.assertAlmostEqual(thr, band_threshold_db(self.src, 3000, -2), places=6)

    def test_eq_bands_ordered_cut_notch_deharsh_tone(self):
        self.render(list(reversed(EQ_FIXES)))
        sets = dict(self.host.calls[0]['sets'])
        shape = lambda n: proq_text(f'Band {n} Shape', sets[next(i for i, nm in PROQ_NAMES.items() if nm == f'Band {n} Shape')])
        self.assertEqual([shape(n) for n in (1, 2, 3, 4)], ['Low Cut', 'Bell', 'Bell', 'Bell'])

    def test_readback_mismatch_falls_back_to_eq_standin(self):
        host = FakeHost()
        orig = proq_text
        with mock.patch(f'{__name__}.proq_text', lambda n, v: '999 Hz' if n.endswith('Frequency') else orig(n, v)):
            res = self.render(EQ_FIXES, host=host)
        self.assertEqual(res['failed'], [])
        for a in res['applied']:
            self.assertFalse(a['real']); self.assertEqual(a['standin_for'], PQ)
            self.assertIn('wanted', a['fallback_reason'])

    def test_saturn_not_ready_uses_standin_without_host(self):
        f = fix('Gtr:saturation:1', 'saturation', {'style': 'tape', 'drive': 0.5, 'mix': 0.12, 'band': 'full'})
        res = self.render([f])
        self.assertEqual(self.host.calls, [])
        self.assertEqual(res['applied'], [{'id': f['id'], 'action': 'saturation', 'params': f['params'],
                                           'plugin': SAT, 'real': False, 'standin_for': SAT}])
        y, _ = sf.read(res['out'], always_2d=True)
        x, _ = sf.read(str(self.src), always_2d=True)
        np.testing.assert_allclose(y, st.saturate(x, SR, 'tape', 0.5, 0.12), atol=1e-6)

    def test_saturn_ready_renders_real(self):
        f = fix('B:saturation:1', 'saturation', {'style': 'tube', 'drive': 1.2, 'mix': 0.5, 'band': 'low',
                                                 'split_hz': 200}, role='bass')
        cal = calibration(saturn_ready=True)
        with mock.patch.object(cr.SATURN2_RECIPE, 'settings_for', return_value=[(5000, 0.3)]) as s:
            res = self.render([f], cal=cal)
        s.assert_called_once_with(f['params'], cal[SAT])
        self.assertEqual([c['plugin'] for c in self.host.calls], [SAT])
        self.assertTrue(res['applied'][0]['real'])

    def test_proc_failure_retries_as_standin_not_failed(self):
        f = fix('V:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2}, role='lead_vocal')
        res = self.render([f], host=FakeHost(fail={PROC}))
        self.assertEqual([c['plugin'] for c in self.host.calls], [PROC])
        self.assertEqual(res['failed'], [])
        a = res['applied'][0]
        self.assertFalse(a['real']); self.assertEqual(a['standin_for'], PROC)
        self.assertIn('crashed', a['fallback_reason'])
        x, _ = sf.read(str(self.src), always_2d=True)
        thr = st.reference_level_db(x) - 7
        self.assertAlmostEqual(a['params']['threshold_db'], thr, places=6)
        y, _ = sf.read(res['out'], always_2d=True)
        np.testing.assert_allclose(y, st.compress(x, SR, thr, 2)[0], atol=1e-6)

    def test_relative_threshold_becomes_absolute_for_real_plugin(self):
        f = fix('V:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2}, role='lead_vocal')
        self.render([f])
        x, _ = sf.read(str(self.src), always_2d=True)
        sets = dict(self.host.calls[0]['sets'])
        want = cr.threshold60_normalized(st.reference_level_db(x) - 7 - 2.2)
        self.assertAlmostEqual(sets[2000 + PROC_NAMES.index('Threshold')], want, places=6)

    def test_host_wrong_length_or_tail_falls_back_per_slot(self):
        e = fix('V:expand:1', 'expand', {'threshold_rel_db': -20, 'depth_db': -6}, role='lead_vocal')
        c = fix('V:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2}, role='lead_vocal')
        res = self.render([c, e], host=FakeHost(short={PROG}, tail={PROC: 4800}))
        self.assertEqual([x['plugin'] for x in self.host.calls], [PROG, PROC])   # expand before compress
        self.assertEqual([(a['id'], a['real']) for a in res['applied']], [(e['id'], False), (c['id'], False)])
        self.assertIn('frames', res['applied'][0]['fallback_reason'])
        self.assertIn('tail', res['applied'][1]['fallback_reason'])
        self.assertEqual(sf.info(res['out']).frames, sf.info(str(self.src)).frames)

    def test_quiet_stem_skips_level_relative_dynamics(self):
        src = self.dir / 'quiet.wav'
        sf.write(str(src), tone_noise() * 10 ** (-50 / 20), SR, subtype='FLOAT')
        c = fix('V:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2}, role='lead_vocal')
        e = fix('V:expand:1', 'expand', {'threshold_rel_db': -20, 'depth_db': -6}, role='lead_vocal')
        res = self.render([c, e], src=src)
        self.assertEqual(self.host.calls, [])
        self.assertEqual(res['applied'], [])
        self.assertEqual([f['id'] for f in res['failed']], [c['id'], e['id']])
        self.assertIn('-40 dBFS', res['failed'][0]['reason'])
        np.testing.assert_allclose(sf.read(res['out'])[0], sf.read(str(src))[0], atol=1e-7)

    def test_threshold_clamped_to_knob_range(self):
        c = fix('V:compress:1', 'compress', {'threshold_rel_db': -70, 'ratio': 2}, role='lead_vocal')
        res = self.render([c])
        self.assertEqual(res['applied'][0]['params']['threshold_db'], -60.0)

    def test_bad_eq_band_fails_alone(self):
        bad = fix('Gtr:high_cut:1', 'high_cut', {'hz': 1000, 'slope': 30})
        for cal in (calibration(), {**calibration(), PQ: {'status': 'needs_attention'}}):
            res = self.render(EQ_FIXES + [bad], cal=cal)
            self.assertEqual([f['id'] for f in res['failed']], [bad['id']])
            self.assertEqual(sorted(a['id'] for a in res['applied']), sorted(f['id'] for f in EQ_FIXES))
        self.assertEqual(self.host.calls, [])
        res = self.render(EQ_FIXES + [bad])
        self.assertTrue(all(a['real'] for a in res['applied']))     # good bands still go to Pro-Q 4

    def test_eq_standin_drops_only_the_band_that_raises(self):
        x = tone_noise()
        bad = fix('Gtr:bell:9', 'bell', {'hz': 500, 'q': 1})          # no gain_db
        out, skipped = pr._eq_slot_standin(x, SR, EQ_FIXES[:1] + [bad])
        self.assertEqual(list(skipped), [bad['id']])
        np.testing.assert_allclose(out, pr.eq_standin(x, SR, EQ_FIXES[:1]))

    def test_deharsh_without_hz_fails_alone(self):
        d = fix('V:deharsh_dynamic:1', 'deharsh_dynamic', {'range_db': -3, 'q': 2, 'threshold_db': -30},
                role='lead_vocal')
        lc = fix('V:low_cut:1', 'low_cut', {'hz': 140, 'slope': 24}, role='lead_vocal')
        res = self.render([d, lc], cal=calibration(prods_ready=True))
        self.assertEqual([f['id'] for f in res['failed']], [d['id']])
        self.assertEqual([a['id'] for a in res['applied']], [lc['id']])

    def test_short_declared_tail_is_trimmed_and_real(self):
        c = fix('V:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2}, role='lead_vocal')
        res = self.render([c], host=FakeHost(tail={PROC: 64}))
        self.assertTrue(res['applied'][0]['real'])
        y, _ = sf.read(res['out'], always_2d=True)
        x, _ = sf.read(str(self.src), always_2d=True)
        self.assertEqual(y.shape, x.shape)
        np.testing.assert_allclose(y, x, atol=1e-6)        # the tail's 0.5 padding is cut off

    def test_vocal_deess_goes_to_prods_when_ready(self):
        d = fix('V:deharsh_dynamic:1', 'deharsh_dynamic', {'hz': 7000, 'range_db': -3, 'q': 2, 'threshold_db': None},
                role='lead_vocal')
        lc = fix('V:low_cut:1', 'low_cut', {'hz': 140, 'slope': 24}, role='lead_vocal')
        res = self.render([d, lc], cal=calibration(prods_ready=True, prods_matched=True))
        self.assertEqual([c['plugin'] for c in self.host.calls], [PQ, PRODS])
        self.assertEqual(sum(PROQ_NAMES[i].endswith(' Used') for i, _ in self.host.calls[0]['sets']), 1)
        self.assertEqual({a['id']: a['plugin'] for a in res['applied']}, {lc['id']: PQ, d['id']: PRODS})
        # without Pro-DS it stays a Pro-Q 4 band
        res = self.render([d, lc])
        self.assertEqual([c['plugin'] for c in self.host.calls], [PQ])
        self.assertEqual({a['plugin'] for a in res['applied']}, {PQ})

    def test_vocal_deess_stays_on_proq_until_prods_threshold_is_matched(self):
        # R36 (final review I6): Pro-DS passed calibration but carries no matched threshold.
        d = fix('V:deharsh_dynamic:1', 'deharsh_dynamic', {'hz': 7000, 'range_db': -3, 'q': 2, 'threshold_db': None},
                role='lead_vocal')
        lc = fix('V:low_cut:1', 'low_cut', {'hz': 140, 'slope': 24}, role='lead_vocal')
        res = self.render([d, lc], cal=calibration(prods_ready=True))
        self.assertEqual([c['plugin'] for c in self.host.calls], [PQ])
        self.assertEqual({a['id']: a['plugin'] for a in res['applied']}, {lc['id']: PQ, d['id']: PQ})
        self.assertFalse(pr.prods_matched(calibration(prods_ready=True)))
        self.assertTrue(pr.prods_matched(calibration(prods_ready=True, prods_matched=True)))
        self.assertFalse(pr.prods_matched(calibration(prods_matched=True)))     # not ready

    def test_width_and_level_always_standins(self):
        w = fix('V:width:1', 'width', {'blend': 0.18}, role='lead_vocal')
        res = self.render([w])
        self.assertEqual(self.host.calls, [])
        self.assertEqual(res['applied'][0]['standin_for'], 'Nectar 4 Dimension')
        self.assertFalse(res['applied'][0]['real'])
        m = fix('O:level:1', 'level', {'mute': True}, role='fx_other')
        res = self.render([m])
        self.assertEqual(self.host.calls, [])
        self.assertEqual(res['applied'][0]['plugin'], 'gain'); self.assertNotIn('standin_for', res['applied'][0])
        self.assertEqual(np.abs(sf.read(res['out'])[0]).max(), 0.0)

    def test_eq_standin_when_proq_not_ready(self):
        cal = calibration(); cal[PQ] = {'status': 'needs_attention'}
        res = self.render(EQ_FIXES, cal=cal)
        self.assertEqual(self.host.calls, [])
        self.assertEqual({(a['real'], a['standin_for']) for a in res['applied']}, {(False, PQ)})
        y, _ = sf.read(res['out'], always_2d=True)
        x, _ = sf.read(str(self.src), always_2d=True)
        self.assertTrue(np.all(np.isfinite(y)))
        self.assertLess(np.sqrt(np.mean(y ** 2)), np.sqrt(np.mean(x ** 2)))   # cuts only

    def test_stale_calibration_version_is_not_ready(self):
        cal = calibration(); cal[PROC]['version'] = 'proc3-v0'
        res = self.render([fix('V:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2})], cal=cal)
        self.assertEqual(self.host.calls, [])
        self.assertFalse(res['applied'][0]['real'])

    def test_standin_error_records_failed_and_skips_fix(self):
        w = fix('V:saturation:1', 'saturation', {'style': 'nope', 'drive': 0.5, 'mix': 0.1, 'band': 'full'})
        res = self.render([w])
        self.assertEqual(res['applied'], [])
        self.assertEqual([f['id'] for f in res['failed']], [w['id']])
        y, _ = sf.read(res['out'], always_2d=True)
        x, _ = sf.read(str(self.src), always_2d=True)
        np.testing.assert_allclose(y, x, atol=1e-6)

    def test_mono_source_keeps_one_channel(self):
        src = self.dir / 'mono.wav'
        sf.write(str(src), tone_noise(ch=1), SR, subtype='PCM_24')
        res = self.render(EQ_FIXES + [fix('G:width:1', 'width', {'blend': 0.2})], src=src)
        info = sf.info(res['out'])
        self.assertEqual((info.channels, info.frames, info.samplerate), (1, SR // 2, SR))
        self.assertTrue(all(a['real'] for a in res['applied']))
        self.assertEqual([f['id'] for f in res['failed']], ['G:width:1'])

    def test_source_never_modified(self):
        before = hashlib.sha256(self.src.read_bytes()).hexdigest()
        self.render(EQ_FIXES)
        self.assertEqual(hashlib.sha256(self.src.read_bytes()).hexdigest(), before)

    def test_standin_changing_length_raises(self):
        c = fix('V:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2})
        with mock.patch.object(st, 'compress', lambda x, *a, **k: (x[:-10], 0.0)):
            with self.assertRaises(ValueError):
                self.render([c], host=FakeHost(short={PROC}))
        self.assertFalse((self.dir / 'out.wav').exists())


class RenderAllTests(Base):
    def setUp(self):
        super().setUp()
        self.voc = self.dir / 'Voc.wav'
        sf.write(str(self.voc), tone_noise(seed=9), SR, subtype='PCM_24')
        self.drums = self.dir / 'Drums.wav'
        sf.write(str(self.drums), tone_noise(seed=5), SR, subtype='PCM_24')
        self.stems = {'Gtr': self.src, 'Voc': self.voc, 'Drums': self.drums}
        self.plan = {'Gtr': EQ_FIXES,
                     'Voc': [fix('Voc:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2}, stem='Voc')]}

    def run_all(self, host, **kw):
        return pr.render_all(self.stems, self.plan, self.dir / 'premaster', root=self.dir, runner=host,
                             host='C:/fake/host.exe', calibration=kw.pop('cal', calibration()), **kw)

    def test_parallel_render_names_and_cache_hit(self):
        h1 = FakeHost()
        first = self.run_all(h1, workers=3)
        self.assertEqual(len(h1.calls), 2)
        self.assertEqual(first['Drums'], {'out': str(self.drums), 'applied': [], 'failed': [],
                                          'untouched': True, 'reason': 'no fixes', 'cached': False})
        for i, name in ((0, 'Gtr'), (1, 'Voc')):
            out = Path(first[name]['out'])
            self.assertEqual(out.parent, (self.dir / 'premaster').resolve())
            self.assertRegex(out.name, rf'^stem-{i}-[0-9a-f]{{16}}\.wav$')
            self.assertFalse(first[name]['cached'])
        h2 = FakeHost()
        second = self.run_all(h2)
        self.assertEqual(h2.calls, [])
        for name in ('Gtr', 'Voc'):
            self.assertTrue(second[name]['cached'])
            self.assertEqual(second[name]['out'], first[name]['out'])
            self.assertEqual(second[name]['applied'], first[name]['applied'])

    def test_transient_real_failure_is_not_cached(self):
        first = self.run_all(FakeHost(fail={PROC}))
        self.assertIn('fallback_reason', first['Voc']['applied'][0])
        h = FakeHost()
        second = self.run_all(h)
        self.assertFalse(second['Voc']['cached'])
        self.assertTrue(second['Voc']['applied'][0]['real'])
        self.assertTrue(second['Gtr']['cached'])                    # the clean print still hits
        self.assertEqual([c['plugin'] for c in h.calls], [PROC])
        self.assertTrue(self.run_all(FakeHost())['Voc']['cached'])

    def test_standin_by_design_is_cached(self):
        cal = calibration(); cal[PROC] = {'status': 'needs_attention'}
        self.plan['Voc'].append(fix('Voc:width:1', 'width', {'blend': 0.18}, stem='Voc'))
        self.run_all(FakeHost(), cal=cal)
        h = FakeHost()
        res = self.run_all(h, cal=cal)
        self.assertTrue(res['Voc']['cached']); self.assertEqual(h.calls, [])

    def test_cache_key_changes_with_fixes_calibration_and_rules(self):
        a = self.run_all(FakeHost())['Voc']['out']
        self.plan['Voc'][0] = {**self.plan['Voc'][0], 'params': {'threshold_rel_db': -8, 'ratio': 2}}
        b = self.run_all(FakeHost())['Voc']['out']
        cal = calibration(); cal[PROC]['identity'] = {**cal[PROC]['identity'], 'sha256_16': 'other'}
        c = self.run_all(FakeHost(), cal=cal)['Voc']['out']
        with mock.patch.object(pr, 'RULES_VERSION', 'premaster-rules-v999'):
            d = self.run_all(FakeHost(), cal=cal)['Voc']['out']
        self.assertEqual(len({a, b, c, d}), 4)

    def test_failing_stem_is_reported_untouched(self):
        with mock.patch.object(st, 'compress', lambda x, *a, **k: (x[:-10], 0.0)):
            res = self.run_all(FakeHost(fail={PROC}))
        v = res['Voc']
        self.assertEqual(v['out'], str(self.voc))
        self.assertTrue(v['untouched'])
        self.assertIn('frames', v['reason'])
        self.assertEqual(v['applied'], [])
        self.assertEqual([f['id'] for f in v['failed']], ['Voc:compress:1'])
        self.assertFalse(res['Gtr'].get('untouched'))          # other stems still rendered
        self.assertEqual(list((self.dir / 'premaster').glob('stem-1-*')), [])



class StopAndTimeoutTests(Base):
    """Final review I2 / ruling R37: stop reaches the host, a hung plugin costs one timeout."""

    def setUp(self):
        super().setUp()
        self.voc = self.dir / 'Voc.wav'
        sf.write(str(self.voc), tone_noise(seed=9), SR, subtype='PCM_24')
        self.stems = {'Gtr': self.src, 'Voc': self.voc}
        self.plan = {'Gtr': EQ_FIXES,
                     'Voc': [fix('Voc:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2}, stem='Voc')]}

    run_all = RenderAllTests.run_all

    def test_host_timeout_is_180_s_and_stop_reaches_the_host(self):
        import threading
        self.assertEqual(pr.HOST_TIMEOUT_S, 180)
        seen = []

        class Spy(FakeHost):
            def __call__(self, *a, **kw):
                seen.append((kw.get('timeout'), kw.get('stop')))
                return super().__call__(*a, **kw)
        stop = threading.Event()
        pr.render_stem(self.src, self.dir / 'out.wav', EQ_FIXES, root=self.dir, runner=Spy(),
                       host='C:/fake/host.exe', calibration=calibration(), stop=stop)
        self.assertEqual(seen, [(180, stop)])

    def test_stop_between_slots_raises_and_skips_the_rest(self):
        import threading
        stop = threading.Event()

        class Stopper(FakeHost):
            def __call__(self, *a, **kw):
                stop.set()                      # the owner presses Cancel during Pro-Q 4
                return super().__call__(*a, **kw)
        h = Stopper()
        comp = fix('Gtr:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2})
        with self.assertRaises(pr.PremasterStopped):
            pr.render_stem(self.src, self.dir / 'out.wav', EQ_FIXES + [comp], root=self.dir, runner=h,
                           host='C:/fake/host.exe', calibration=calibration(), stop=stop)
        self.assertEqual([c['plugin'] for c in h.calls], [PQ])
        self.assertFalse((self.dir / 'out.wav').exists())

    def test_host_stopped_is_a_stop_not_a_stand_in(self):
        import threading
        from mastering_lab.host import HostStopped
        stop = threading.Event()

        def killed(*a, **kw):
            stop.set()
            raise HostStopped('stopped')
        with self.assertRaises(pr.PremasterStopped):
            pr.render_stem(self.src, self.dir / 'out.wav', EQ_FIXES, root=self.dir, runner=killed,
                           host='C:/fake/host.exe', calibration=calibration(), stop=stop)

    def test_render_all_skips_queued_jobs_once_stopped(self):
        import threading
        stop = threading.Event(); stop.set()
        h = FakeHost()
        res = self.run_all(h, stop=stop)
        self.assertEqual(h.calls, [])
        for name in ('Gtr', 'Voc'):
            self.assertTrue(res[name]['untouched']); self.assertEqual(res[name]['reason'], 'cancelled')
        self.assertEqual(list((self.dir / 'premaster').glob('stem-*.json')), [])

    def test_first_timeout_sends_that_plugin_to_its_stand_in_for_the_run(self):
        import subprocess

        class Hangs(FakeHost):
            def __call__(self, exe, cmd, *, plugin, **kw):
                if str(plugin) == PATHS[PROC]:
                    self.calls.append({'plugin': PROC})
                    raise subprocess.TimeoutExpired('mastering-host', kw.get('timeout'))
                return super().__call__(exe, cmd, plugin=plugin, **kw)
        self.plan['Gtr'] = EQ_FIXES + [fix('Gtr:compress:1', 'compress', {'threshold_rel_db': -7, 'ratio': 2})]
        h = Hangs()
        timed_out = set()
        res = self.run_all(h, workers=1, timed_out=timed_out)
        self.assertEqual(timed_out, {PROC})
        self.assertEqual([c['plugin'] for c in h.calls].count(PROC), 1)
        comps = [a for r in res.values() for a in r['applied'] if a['action'] == 'compress']
        self.assertEqual(len(comps), 2)
        self.assertTrue(all(a['real'] is False and a.get('fallback_reason') for a in comps))
        # Later renders in the same run (judge re-render, safe subset) skip the plugin at once.
        h2 = Hangs()
        self.plan['Voc'] = [fix('Voc:compress:1', 'compress', {'threshold_rel_db': -8, 'ratio': 2}, stem='Voc')]
        self.run_all(h2, timed_out=timed_out)
        self.assertNotIn(PROC, [c['plugin'] for c in h2.calls])


HOST_EXE = Path(__file__).resolve().parents[1] / 'native/build/mastering-host_artefacts/Release/mastering-host.exe'
CAL_FILE = Path(__file__).resolve().parents[1] / 'settings/plugin_calibration.json'


@unittest.skipUnless(HOST_EXE.is_file() and CAL_FILE.is_file() and
                     json.loads(CAL_FILE.read_text(encoding='utf-8')).get(PQ, {}).get('status') == 'ready',
                     'real host and a ready Pro-Q 4 calibration are needed')
class RealHostTest(Base):
    def test_real_proq4_renders_and_reads_back(self):
        cal = json.loads(CAL_FILE.read_text(encoding='utf-8'))
        res = pr.render_stem(self.src, self.dir / 'real.wav', EQ_FIXES, root=Path(__file__).resolve().parents[1],
                             calibration=cal)
        self.assertEqual(res['failed'], [])
        self.assertTrue(all(a['real'] for a in res['applied']), res['applied'])
        info, src = sf.info(res['out']), sf.info(str(self.src))
        self.assertEqual((info.frames, info.samplerate, info.channels), (src.frames, src.samplerate, src.channels))


if __name__ == '__main__':
    unittest.main()
