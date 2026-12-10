import copy
import json
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from mastering_lab.premaster_rules import (RULES_VERSION, candidates_for, apply_strength,
                                           open_questions, static_move)
from mastering_lab.premaster_roles import role_of

FIX = json.loads((Path(__file__).parent / 'fixtures' / 'premaster_sunrise_measure.json').read_text())['stems']


def measure(name):
    m = copy.deepcopy(FIX[name])
    m['bands_rel'] = {float(k): v for k, v in m['bands_rel'].items()}
    m['quiet_floor_rel'] = {float(k): v for k, v in m['quiet_floor_rel'].items()}
    return m


def cands(name, **over):
    m = measure(name)
    m.update(over)
    role = role_of({'file': m['file']})
    return candidates_for(name, role, m, {})


def by(cs, action, hz=None):
    return [c for c in cs if c['action'] == action and (hz is None or abs(c['params'].get('hz', 0) - hz) <= hz * 0.02)]


class PremasterRulesTest(unittest.TestCase):
    def test_version(self):
        self.assertEqual(RULES_VERSION, 'premaster-rules-v4')

    def test_lead_vocal(self):
        cs = cands('0 Lead Vocals')
        lc = by(cs, 'low_cut')
        self.assertEqual(len(lc), 1)
        self.assertTrue(120 <= lc[0]['params']['hz'] <= 160)
        nd = by(cs, 'notch_dynamic')
        self.assertEqual(len(nd), 4)
        for hz in (744, 990, 1113, 1482):
            c = by(cs, 'notch_dynamic', hz)
            self.assertEqual(len(c), 1)
            self.assertEqual(c[0]['params']['range_db'], -4)
            self.assertIsNone(c[0]['params']['threshold_db'])
        b = by(cs, 'bell', 3500)[0]
        self.assertEqual(b['params']['gain_db'], 1.5)
        self.assertEqual(by(cs, 'deharsh_dynamic', 7000)[0]['params']['range_db'], -3)
        self.assertEqual(by(cs, 'high_shelf', 10000)[0]['params']['gain_db'], -1)
        self.assertEqual(by(cs, 'expand')[0]['params']['depth_db'], -6)
        self.assertEqual(by(cs, 'compress')[0]['params']['ratio'], 2)
        s = by(cs, 'saturation')[0]['params']
        self.assertEqual((s['style'], s['drive'], s['mix']), ('tape', 0.6, 0.12))
        self.assertEqual(by(cs, 'width')[0]['params']['blend'], 0.18)
        for c in cs:
            self.assertTrue(c['default'])
            self.assertIn(c['family'], 'cut notch deharsh tone saturation dynamics width level'.split())
            self.assertNotIn('approved', (c['why_en'] + c['why_fr']).lower())
            self.assertTrue(c['why_en'] and c['why_fr'])
        ids = [c['id'] for c in cs]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(ids[0].startswith('0 Lead Vocals:'))

    def test_vocals_never_boost_above_8k(self):
        for n in ('0 Lead Vocals', '1 Backing Vocals'):
            for c in cands(n):
                self.assertFalse(c['params'].get('gain_db', 0) > 0 and c['params'].get('hz', 0) > 8000)

    def test_threshold_filled_when_paths_given(self):
        import mastering_lab.premaster_rules as r
        calls = []
        orig = r.band_threshold_db
        r.band_threshold_db = lambda p, hz, off: calls.append((p, hz, off)) or -40.0
        try:
            m = measure('0 Lead Vocals')
            cs = candidates_for('0 Lead Vocals', 'lead_vocal', m, {'paths': {'0 Lead Vocals': 'x.wav'}})
        finally:
            r.band_threshold_db = orig
        self.assertTrue(all(c['params']['threshold_db'] == -40.0 for c in cs
                            if c['action'] in ('notch_dynamic', 'deharsh_dynamic')))
        self.assertIn(('x.wav', 7000, -2), [(p, hz, o) for p, hz, o in calls])
        self.assertIn(('x.wav', 744, -3), [(p, hz, o) for p, hz, o in calls])

    def test_backing_vocals(self):
        cs = cands('1 Backing Vocals')
        for hz in (627, 1254, 311, 1559):
            c = by(cs, 'notch', hz)
            self.assertEqual(len(c), 1)
            self.assertEqual(c[0]['params']['gain_db'], -2.5)
            self.assertEqual(c[0]['params']['q'], 8)
        self.assertAlmostEqual(by(cs, 'low_cut')[0]['params']['hz'], 180, delta=10)

    def test_bass(self):
        cs = cands('3 Bass')
        self.assertEqual(by(cs, 'high_cut')[0]['params'], {'hz': 1000, 'slope': 24})
        self.assertEqual(by(cs, 'low_cut')[0]['params']['hz'], 30)
        s = by(cs, 'saturation')[0]['params']
        self.assertEqual((s['style'], s['band'], s['split_hz'], s['drive'], s['mix']), ('tube', 'low', 200, 1.2, 0.5))
        self.assertEqual(by(cs, 'compress')[0]['params']['ratio'], 2)

    def test_compress_thresholds_match_spike(self):
        # same reference_level_db metric as the spike: lead act+2, bass act+1
        self.assertEqual(by(cands('0 Lead Vocals'), 'compress')[0]['params']['threshold_rel_db'], 2)
        self.assertEqual(by(cands('3 Bass'), 'compress')[0]['params']['threshold_rel_db'], 1)

    def test_guitar(self):
        cs = cands('4 Guitar')
        b = by(cs, 'bell', 180)[0]['params']
        self.assertEqual((b['gain_db'], b['q']), (-2, 1.4))
        for hz in (744, 1248):
            self.assertEqual(len(by(cs, 'notch', hz)), 1)
        self.assertEqual(len(by(cs, 'notch')), 2)
        self.assertEqual(by(cs, 'deharsh_dynamic', 3000)[0]['params']['range_db'], -2)
        s = by(cs, 'saturation')[0]['params']
        self.assertEqual((s['style'], s['drive'], s['mix']), ('tape', 0.5, 0.12))

    def test_drums_only_low_cut(self):
        cs = cands('2 Drums')
        self.assertEqual(len(cs), 1)
        self.assertEqual(cs[0]['action'], 'low_cut')
        self.assertEqual(cs[0]['params']['hz'], 35)

    def test_fx_other_mute_vs_turn_down(self):
        cs = cands('6 Other')
        self.assertEqual(len(cs), 1)
        self.assertEqual(cs[0]['action'], 'level')
        self.assertEqual(cs[0]['params'], {'mute': True})
        cs = cands('6 Other', peak_dbfs=-20.0)
        self.assertEqual(cs[0]['params'], {'gain_db': -6})
        self.assertNotIn('mute', cs[0]['params'])

    def test_plugins_are_in_inventory(self):
        inv = (Path(__file__).resolve().parents[1] / 'src' / 'mastering_lab' / 'plugin_inventory.json').read_text()
        for n in FIX:
            for c in cands(n):
                self.assertIn('"%s"' % c['plugin'], inv, c['plugin'])

    def test_static_move(self):
        self.assertIsNone(static_move(0.2 / 0.7))
        self.assertIsNone(static_move(0.2))
        self.assertEqual(static_move(4.0), 2.5)
        self.assertEqual(static_move(-4.0), -2.5)
        self.assertEqual(static_move(1.0), 0.7)

    def test_apply_strength(self):
        c = by(cands('0 Lead Vocals'), 'bell', 3500)[0]
        self.assertEqual(c['strength_range'], [0, 1.5])
        o = apply_strength(c, 0.5)
        self.assertAlmostEqual(o['params']['gain_db'], 0.75)
        self.assertEqual(c['params']['gain_db'], 1.5)  # input untouched
        self.assertEqual(apply_strength(c, 1.0)['params']['gain_db'], 1.5)
        sat = by(cands('0 Lead Vocals'), 'saturation')[0]
        self.assertAlmostEqual(apply_strength(sat, 0.5)['params']['mix'], 0.06)

    def test_hermes_never_weakens_a_notch_below_its_rule_depth(self):
        # Ruling R35 (final review I1): Hermes may switch a notch off, never weaken it.
        bv = by(cands('1 Backing Vocals'), 'notch')
        self.assertTrue(bv)
        for c in bv:
            full = c['params']['gain_db']
            self.assertEqual(c['strength_range'], [abs(full), abs(full)])
            for s in (0.25, 0.5, 0.75, 1.0):
                self.assertEqual(apply_strength(c, s)['params']['gain_db'], full)
        lead = by(cands('0 Lead Vocals'), 'notch_dynamic')
        self.assertTrue(lead)
        for c in lead:
            self.assertEqual(c['strength_range'], [3.0, 4])
            got = {s: apply_strength(c, s)['params']['range_db'] for s in (0.25, 0.5, 0.75, 1.0)}
            self.assertEqual(got, {0.25: -3.0, 0.5: -3.0, 0.75: -3.0, 1.0: -4})
            self.assertEqual(apply_strength(c, 0.25)['params']['threshold_db'], c['params']['threshold_db'])
        # Non-notch families still scale.
        bell = by(cands('0 Lead Vocals'), 'bell', 3500)[0]
        self.assertAlmostEqual(apply_strength(bell, 0.25)['params']['gain_db'], 0.375)

    def test_open_questions(self):
        cs = []
        for n in ('0 Lead Vocals', '3 Bass', '6 Other'):
            cs += cands(n)
        qs = open_questions(cs)
        self.assertEqual(len(qs), 3)
        by_id = {q['id']: q for q in qs}
        self.assertEqual([q for q in qs if 'Other' in q['id']][0]['choices'], ['mute', '-6', '-12'])
        self.assertEqual(sorted(sorted(q['choices']) for q in qs if 'Other' not in q['id']), [['no', 'yes']] * 2)
        for q in qs:
            self.assertIn('question_en', q)
        self.assertEqual(open_questions(cands('2 Drums')), [])


if __name__ == '__main__':
    unittest.main()
