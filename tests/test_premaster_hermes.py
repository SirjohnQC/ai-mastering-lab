import copy
import json
import sys
import unittest
from unittest import mock
from pathlib import Path
from urllib.error import URLError
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from mastering_lab import premaster_hermes as ph
from mastering_lab.premaster_rules import candidates_for, open_questions
from mastering_lab.premaster_roles import role_of

FIX = json.loads((Path(__file__).parent / 'fixtures' / 'premaster_sunrise_measure.json').read_text())['stems']


def measure(name, **over):
    m = copy.deepcopy(FIX[name])
    m['bands_rel'] = {float(k): v for k, v in m['bands_rel'].items()}
    m['quiet_floor_rel'] = {float(k): v for k, v in m['quiet_floor_rel'].items()}
    m.update(over)
    return m


def build(names, **over):
    cands, measures = [], {}
    for n in names:
        m = measure(n, **over.get(n, {}))
        measures[n] = m
        cands += candidates_for(n, role_of({'file': m['file']}), m, {})
    return cands, measures


def good_answer(cands, questions, strength=0.5):
    return {'decisions': {c['id']: {'apply': True, 'strength': strength, 'reason': 'ok'} for c in cands},
            'answers': {q['id']: q['choices'][0] for q in questions}}


class HermesTest(unittest.TestCase):
    def setUp(self):
        self.names = ['0 Lead Vocals']
        self.cands, self.measures = build(self.names)
        self.qs = open_questions(self.cands)

    def test_strengths(self):
        self.assertEqual(ph.STRENGTHS, (0.25, 0.5, 0.75, 1.0))

    def test_valid_accepted(self):
        a = good_answer(self.cands, self.qs)
        dec, rep = ph.decide(self.cands, self.qs, self.measures, ask=lambda p: a)
        self.assertEqual(rep['mode'], 'hermes')
        self.assertEqual(rep['model'], 'hermes3:8b')
        self.assertEqual(set(dec), {c['id'] for c in self.cands})
        self.assertEqual(dec[self.cands[0]['id']]['strength'], 0.5)

    def test_missing_id_fallback(self):
        a = good_answer(self.cands, self.qs)
        gone = self.cands[1]['id']
        del a['decisions'][gone]
        dec, rep = ph.decide(self.cands, self.qs, self.measures, ask=lambda p: a)
        self.assertEqual(rep['mode'], 'fallback')
        self.assertIn(gone, rep['reason'])
        self.assertEqual(set(dec), {c['id'] for c in self.cands})

    def test_extra_id_fallback(self):
        a = good_answer(self.cands, self.qs)
        a['decisions']['nope:x:1'] = {'apply': True, 'strength': 1.0, 'reason': 'x'}
        _, rep = ph.decide(self.cands, self.qs, self.measures, ask=lambda p: a)
        self.assertEqual(rep['mode'], 'fallback')
        self.assertIn('nope:x:1', rep['reason'])

    def test_bad_strength_fallback_not_clamped(self):
        a = good_answer(self.cands, self.qs, strength=0.6)
        dec, rep = ph.decide(self.cands, self.qs, self.measures, ask=lambda p: a)
        self.assertEqual(rep['mode'], 'fallback')
        self.assertTrue(all(d['strength'] == 1.0 for d in dec.values()))

    def test_bool_strength_and_empty_reason_and_extra_root(self):
        for mut in (lambda a: a['decisions'][self.cands[0]['id']].update(strength=True),
                    lambda a: a['decisions'][self.cands[0]['id']].update(reason='  '),
                    lambda a: a['decisions'][self.cands[0]['id']].update(apply='yes'),
                    lambda a: a.update(extra=1)):
            a = good_answer(self.cands, self.qs)
            mut(a)
            with self.assertRaises(ValueError):
                ph.validate(a, self.cands, self.qs)

    def test_list_answer_rejected_not_coerced(self):
        a = good_answer(self.cands, self.qs)
        a['answers'][self.qs[0]['id']] = [self.qs[0]['choices'][0]]
        with self.assertRaises(ValueError):
            ph.validate(a, self.cands, self.qs)

    def test_prompt_shows_plain_string_example(self):
        self.assertIn('plain strings, never lists', ph.SYSTEM)
        self.assertIn('"yes", not ["yes"]', ph.SYSTEM)

    def test_bad_choice(self):
        a = good_answer(self.cands, self.qs)
        a['answers'][self.qs[0]['id']] = 'maybe'
        with self.assertRaises(ValueError):
            ph.validate(a, self.cands, self.qs)

    def test_url_error_reason(self):
        def boom(p):
            raise URLError('refused')
        _, rep = ph.decide(self.cands, self.qs, self.measures, ask=boom)
        self.assertEqual(rep['mode'], 'fallback')
        self.assertTrue(rep['reason'].startswith('URLError: '))

    def test_disabled(self):
        calls = []
        _, rep = ph.decide(self.cands, self.qs, self.measures, ask=lambda p: calls.append(p), enabled=False)
        self.assertEqual(rep['mode'], 'fallback')
        self.assertEqual(rep['reason'], 'Hermes off')
        self.assertEqual(set(rep['fallback_stems'].values()), {'Hermes off'})
        self.assertEqual(calls, [])

    def test_non_loopback_raises_before_request(self):
        with self.assertRaises(ValueError):
            ph.request({}, endpoint='http://example.com:11434')
        with self.assertRaises(ValueError):
            ph.request({}, endpoint='https://127.0.0.1:11434')

    def test_fallback_defaults_and_why(self):
        dec, rep = ph.decide(self.cands, self.qs, self.measures, enabled=False)
        for c in self.cands:
            d = dec[c['id']]
            self.assertTrue(d['apply'])
            self.assertEqual(d['strength'], 1.0)
            self.assertIn(d['reason'], (c['why_en'], c['why_fr']))

    def test_payload_compact(self):
        seen = []
        a = good_answer(self.cands, self.qs)
        ph.decide(self.cands, self.qs, self.measures, ask=lambda p: seen.append(p) or a)
        p = seen[0]
        s = p['stems'][self.names[0]]
        self.assertEqual(s['role'], 'lead_vocal')
        self.assertLessEqual(len(s['measures']), 6)
        self.assertEqual(set(s['candidates'][0]), {'id', 'action', 'summary', 'default'})
        self.assertEqual(p['questions'][0]['id'], self.qs[0]['id'])


class FoldTest(unittest.TestCase):
    def test_fx_other_fallback_mute_vs_minus6(self):
        for name, peak, role_params in (('fx quiet', -60.0, {'mute': True}), ('fx loud', -10.0, {'gain_db': -6})):
            c = {'id': f'{name}:level:1', 'stem': name, 'role': 'fx_other', 'code': 'premaster_level',
                 'action': 'level', 'plugin': 'p', 'params': {}, 'evidence': {}, 'severity': 'info',
                 'default': True, 'strength_range': [1, 1], 'family': 'level',
                 'why_en': 'w', 'why_fr': 'w'}
            qs = open_questions([c])
            dec, rep = ph.decide([c], qs, {name: {'peak_dbfs': peak}}, enabled=False)
            self.assertEqual(dec[c['id']]['params'], role_params)

    def test_hermes_answers_fold_and_win(self):
        names = ['0 Lead Vocals', '3 Bass']
        over = {'0 Lead Vocals': {'stereo_corr': 0.99}}
        cands, ms = build(names, **over)
        qs = open_questions(cands)
        kinds = {c['id']: c['action'] for c in cands if any(q['id'] == c['id'] for q in qs)}
        self.assertIn('width', kinds.values())
        def ask(p):
            ids = set(p['required_ids'])
            a = good_answer([c for c in cands if c['id'] in ids], [q for q in qs if q['id'] in ids])
            for qid in a['answers']:
                a['answers'][qid] = 'no'
            return a
        dec, rep = ph.decide(cands, qs, ms, ask=ask)
        self.assertEqual(rep['mode'], 'hermes')
        for cid, act in kinds.items():
            self.assertFalse(dec[cid]['apply'])

    def test_fx_level_answers(self):
        c = {'id': 'fx:level:1', 'stem': 'fx', 'role': 'fx_other', 'code': 'premaster_level',
             'action': 'level', 'plugin': 'p', 'params': {'gain_db': -6}, 'evidence': {}, 'severity': 'info',
             'default': True, 'strength_range': [1, 1], 'family': 'level', 'why_en': 'w', 'why_fr': 'w'}
        qs = open_questions([c])
        for ans, want in (('mute', {'mute': True}), ('-6', {'gain_db': -6}), ('-12', {'gain_db': -12})):
            a = {'decisions': {c['id']: {'apply': False, 'strength': 1.0, 'reason': 'r'}},
                 'answers': {c['id']: ans}}
            dec, _ = ph.decide([c], qs, {'fx': {'peak_dbfs': -3}}, ask=lambda p: a)
            self.assertEqual(dec[c['id']]['params'], want)
            self.assertTrue(dec[c['id']]['apply'])


class PerStemTest(unittest.TestCase):
    def setUp(self):
        self.names = ['0 Lead Vocals', '2 Drums', '3 Bass']
        self.cands, self.ms = build(self.names, **{'0 Lead Vocals': {'stereo_corr': 0.99}})
        self.qs = open_questions(self.cands)

    def _ask(self, bad_stem=None, seen=None):
        def ask(p):
            if seen is not None:
                seen.append(p)
            ids = set(p['required_ids'])
            cs = [c for c in self.cands if c['id'] in ids]
            if bad_stem and cs[0]['stem'] == bad_stem:
                return {'decisions': {}, 'answers': {}}
            return good_answer(cs, [q for q in self.qs if q['id'] in ids])
        return ask

    def test_one_request_per_stem_with_own_data(self):
        seen = []
        _, rep = ph.decide(self.cands, self.qs, self.ms, ask=self._ask(seen=seen))
        self.assertEqual(rep['mode'], 'hermes')
        self.assertEqual(rep['fallback_stems'], {})
        self.assertEqual(len(seen), 3)
        for p in seen:
            self.assertEqual(len(p['stems']), 1)
            (stem, s), = p['stems'].items()
            self.assertEqual(p['required_ids'], [c['id'] for c in s['candidates']])
            self.assertTrue(all(i.startswith(stem + ':') for i in p['required_ids']))
            self.assertTrue(all(q['id'].startswith(stem + ':') for q in p['questions']))
        self.assertEqual(sum(len(p['questions']) for p in seen), len(self.qs))

    def test_partial(self):
        dec, rep = ph.decide(self.cands, self.qs, self.ms, ask=self._ask(bad_stem='2 Drums'))
        self.assertEqual(rep['mode'], 'partial')
        self.assertEqual(list(rep['fallback_stems']), ['2 Drums'])
        self.assertNotIn('reason', rep)
        self.assertEqual(set(dec), {c['id'] for c in self.cands})
        vocal = [c['id'] for c in self.cands if c['stem'] == '0 Lead Vocals'][0]
        drum = [c['id'] for c in self.cands if c['stem'] == '2 Drums'][0]
        self.assertEqual(dec[vocal]['strength'], 0.5)
        self.assertEqual(dec[drum]['strength'], 1.0)

    def test_connection_error_stops_early(self):
        calls = []

        def boom(p):
            calls.append(p)
            raise URLError('refused')
        dec, rep = ph.decide(self.cands, self.qs, self.ms, ask=boom)
        self.assertEqual(len(calls), 1)
        self.assertEqual(rep['mode'], 'fallback')
        self.assertTrue(rep['reason'].startswith('URLError: '))
        self.assertEqual(set(rep['fallback_stems']), set(self.names))
        self.assertEqual(set(dec), {c['id'] for c in self.cands})


class _Resp:
    def __init__(self, content):
        self.body = json.dumps({'message': {'content': content}}).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self, n=-1):
        return self.body


class RequestTest(unittest.TestCase):
    def test_request_shape(self):
        with mock.patch.object(ph, 'urlopen', return_value=_Resp('{"decisions": {}, "answers": {}}')) as uo:
            out = ph.request({'required_ids': ['a']}, timeout=7)
        self.assertEqual(out, {'decisions': {}, 'answers': {}})
        req = uo.call_args[0][0]
        self.assertEqual(req.full_url, 'http://127.0.0.1:11434/api/chat')
        self.assertEqual(uo.call_args[1]['timeout'], 7)
        body = json.loads(req.data)
        self.assertEqual(body['format'], 'json')
        self.assertEqual(body['options']['temperature'], 0)
        self.assertEqual(body['model'], 'hermes3:8b')
        self.assertIn('EVERY one of these ids', body['messages'][1]['content'])

    def test_empty_content_raises(self):
        with mock.patch.object(ph, 'urlopen', return_value=_Resp('  ')):
            with self.assertRaises(ValueError):
                ph.request({})

    def test_guard_before_urlopen(self):
        for ep in ('http://0.0.0.0:11434', 'http://127.0.0.2:11434', 'http://example.com', 'https://localhost'):
            with mock.patch.object(ph, 'urlopen') as uo:
                with self.assertRaises(ValueError):
                    ph.request({}, endpoint=ep)
                uo.assert_not_called()

    def test_loopback_accepted(self):
        for ep in ('http://localhost:11434', 'http://[::1]:11434'):
            with mock.patch.object(ph, 'urlopen', return_value=_Resp('{}')) as uo:
                self.assertEqual(ph.request({}, endpoint=ep), {})
                uo.assert_called_once()


class BudgetTest(unittest.TestCase):
    def test_deadline_sends_rest_to_fallback(self):
        names = ['0 Lead Vocals', '2 Drums', '3 Bass']
        cands, ms = build(names)
        qs = open_questions(cands)
        clock = [0.0]
        calls = []

        def ask(p):
            calls.append(p)
            clock[0] += 50.0
            ids = set(p['required_ids'])
            return good_answer([c for c in cands if c['id'] in ids], [q for q in qs if q['id'] in ids])
        with mock.patch.object(ph.time, 'monotonic', side_effect=lambda: clock[0]):
            dec, rep = ph.decide(cands, qs, ms, ask=ask, deadline_s=90)
        self.assertEqual(len(calls), 2)
        self.assertEqual(rep['mode'], 'partial')
        self.assertEqual(rep['fallback_stems'], {'3 Bass': 'time budget'})
        self.assertEqual(set(dec), {c['id'] for c in cands})

    def test_request_timeout_capped_by_remaining(self):
        cands, ms = build(['0 Lead Vocals'])
        qs = open_questions(cands)
        clock = [0.0]

        def fake_request(p, *, model, timeout):
            self.assertEqual(timeout, 60)
            raise ValueError('stop')
        with mock.patch.object(ph.time, 'monotonic', side_effect=lambda: clock[0]), \
                mock.patch.object(ph, 'request', side_effect=fake_request):
            ph.decide(cands, qs, ms)
        seen = []
        clock[0] = 0.0

        def fake2(p, *, model, timeout):
            seen.append(timeout)
            raise ValueError('stop')
        with mock.patch.object(ph.time, 'monotonic', side_effect=lambda: clock[0]), \
                mock.patch.object(ph, 'request', side_effect=fake2):
            ph.decide(cands, qs, ms, deadline_s=20)
        self.assertEqual(seen, [20])

    def test_no_candidates(self):
        dec, rep = ph.decide([], [], {})
        self.assertEqual(dec, {})
        self.assertEqual((rep['mode'], rep['reason']), ('fallback', 'no candidates'))

    def test_yes_forces_apply(self):
        c = {'id': 'v:width:1', 'stem': 'v', 'role': 'lead_vocal', 'code': 'premaster_width',
             'action': 'width', 'plugin': 'p', 'params': {'blend': 0.18}, 'evidence': {}, 'severity': 'info',
             'default': True, 'strength_range': [0, 0.18], 'family': 'width', 'why_en': 'w', 'why_fr': 'w'}
        qs = open_questions([c])
        a = {'decisions': {c['id']: {'apply': False, 'strength': 0.5, 'reason': 'r'}},
             'answers': {c['id']: 'yes'}}
        dec, _ = ph.decide([c], qs, {}, ask=lambda p: a)
        self.assertTrue(dec[c['id']]['apply'])



class StopTest(unittest.TestCase):
    """Final review I2 / ruling R37: the Hermes step gives up as soon as the owner cancels."""

    def setUp(self):
        self.cands, self.ms = build(['0 Lead Vocals', '3 Bass'])
        self.qs = open_questions(self.cands)

    def test_stop_set_asks_nothing(self):
        import threading
        stop = threading.Event(); stop.set()
        calls = []
        dec, rep = ph.decide(self.cands, self.qs, self.ms, ask=lambda p: calls.append(p), stop=stop)
        self.assertEqual(calls, [])
        self.assertTrue(rep.get('cancelled'))
        self.assertEqual(set(dec), {c['id'] for c in self.cands})       # still a full rule plan

    def test_hung_hermes_call_gives_up_on_stop(self):
        import threading
        import time as _t
        stop = threading.Event()
        threading.Timer(0.2, stop.set).start()

        def hung(payload):
            _t.sleep(5)
            return {}
        t0 = _t.monotonic()
        _, rep = ph.decide(self.cands, self.qs, self.ms, ask=hung, stop=stop)
        self.assertLess(_t.monotonic() - t0, 2.0)
        self.assertTrue(rep.get('cancelled'))


class QuestionIdTest(unittest.TestCase):
    """A question shares its candidate's id (e.g. Bass:saturation:1). Hermes often answers only
    one of the two; the other is derived, never invented (T13, final review triage)."""

    def setUp(self):
        self.cands, self.ms = build(['3 Bass'])
        self.qs = open_questions(self.cands)
        self.qid = self.qs[0]['id']
        self.assertTrue(self.qid.endswith(':saturation:1'))

    def test_decision_missing_but_question_answered(self):
        a = good_answer(self.cands, self.qs)
        del a['decisions'][self.qid]
        a['answers'][self.qid] = 'no'
        dec, rep = ph.decide(self.cands, self.qs, self.ms, ask=lambda p: a)
        self.assertEqual(rep['mode'], 'hermes', rep)
        self.assertFalse(dec[self.qid]['apply'])
        self.assertIn('no', dec[self.qid]['reason'])

    def test_answer_missing_but_decision_given(self):
        a = good_answer(self.cands, self.qs)
        a['answers'] = {}
        a['decisions'][self.qid]['apply'] = False
        dec, rep = ph.decide(self.cands, self.qs, self.ms, ask=lambda p: a)
        self.assertEqual(rep['mode'], 'hermes', rep)
        self.assertFalse(dec[self.qid]['apply'])
        self.assertEqual(rep['answers'][self.qid], 'no')

    def test_both_missing_is_still_rejected(self):
        a = good_answer(self.cands, self.qs)
        del a['decisions'][self.qid]
        a['answers'] = {}
        _, rep = ph.decide(self.cands, self.qs, self.ms, ask=lambda p: a)
        self.assertEqual(rep['mode'], 'fallback')

    def test_level_question_still_needs_its_answer(self):
        c = {'id': 'fx:level:1', 'stem': 'fx', 'role': 'fx_other', 'code': 'premaster_level',
             'action': 'level', 'plugin': 'p', 'params': {'gain_db': -6}, 'evidence': {}, 'severity': 'info',
             'default': True, 'strength_range': [1, 1], 'family': 'level', 'why_en': 'w', 'why_fr': 'w'}
        qs = open_questions([c])
        a = {'decisions': {c['id']: {'apply': True, 'strength': 1.0, 'reason': 'r'}}, 'answers': {}}
        _, rep = ph.decide([c], qs, {'fx': {'peak_dbfs': -3}}, ask=lambda p: a)
        self.assertEqual(rep['mode'], 'fallback')


if __name__ == '__main__':
    unittest.main()
