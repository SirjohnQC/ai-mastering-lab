"""Hermes (local Ollama) chooses which premaster fixes to apply and how strongly.

The rules propose candidates; the model only picks among them. Any invalid
answer is rejected (never clamped) and the rule defaults apply instead.
"""
from __future__ import annotations

import copy
import json
import threading
import time
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

STRENGTHS = (0.25, 0.5, 0.75, 1.0)
MUTE_BELOW_PEAK_DB = -50.0
_KEY_MEASURES = ('peak_dbfs', 'rms_dbfs', 'active_pct', 'stereo_corr', 'presence_db', 'lowest_real_band_hz')

SYSTEM = (
    'You are a careful mastering assistant. For each stem you get a few measurements and a list of '
    'candidate fixes. Choose ONLY among the given candidate ids and the given question choices. '
    'Never invent ids or choices. For every candidate return apply (true/false), strength (one of '
    '0.25, 0.5, 0.75, 1.0) and one short plain-language reason. Answer every question with one of its '
    'choices. Return ONLY one JSON object: {"decisions": {id: {"apply": bool, "strength": number, '
    '"reason": str}}, "answers": {question_id: choice}}. No markdown. Answers are plain strings, never lists. '
    'Exact shape example: {"decisions": {"A:low_cut:1": {"apply": true, "strength": 0.75, '
    '"reason": "Removes rumble."}}, "answers": {"A:width:1": "yes", "B:level:1": "-6"}} '
    '(write "yes", not ["yes"]).'
)


def request(payload: dict, *, model='hermes3:8b', endpoint='http://127.0.0.1:11434', timeout=60) -> dict:
    """Ask local Ollama. Loopback http only, checked before any network I/O."""
    parsed = urlparse(endpoint)
    if parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('Only a local Ollama server is allowed for premaster decisions.')
    user = json.dumps(payload, ensure_ascii=False)
    ids = payload.get('required_ids')
    if ids:
        user += ('\nReturn a decision for EVERY one of these ids: ' + json.dumps(ids, ensure_ascii=False)
                 + '\nAnswer each question with exactly one of its listed choices: '
                 + json.dumps({q['id']: q['choices'] for q in payload.get('questions', [])}, ensure_ascii=False))
    body = json.dumps({'model': model, 'stream': False, 'format': 'json',
                       'options': {'temperature': 0, 'num_predict': 1500},
                       'messages': [{'role': 'system', 'content': SYSTEM},
                                    {'role': 'user', 'content': user}]},
                      ensure_ascii=False).encode('utf-8')
    req = Request(endpoint.rstrip('/') + '/api/chat', data=body,
                  headers={'Content-Type': 'application/json'}, method='POST')
    with urlopen(req, timeout=timeout) as response:
        envelope = json.loads(response.read(500_000).decode('utf-8'))
    raw = envelope['message']['content']
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('Empty Hermes answer')
    return json.loads(raw)


def _check_decision(cid, d):
    if not isinstance(d, dict) or set(d) != {'apply', 'strength', 'reason'}:
        raise ValueError(f'Hermes answer: bad decision shape for {cid}')
    if not isinstance(d['apply'], bool):
        raise ValueError(f'Hermes answer: apply must be boolean for {cid}')
    s = d['strength']
    if isinstance(s, bool) or not isinstance(s, (int, float)) or s not in STRENGTHS:
        raise ValueError(f'Hermes answer: strength {s!r} not allowed for {cid}')
    if not isinstance(d['reason'], str) or not d['reason'].strip():
        raise ValueError(f'Hermes answer: empty reason for {cid}')
    return {'apply': d['apply'], 'strength': float(s), 'reason': d['reason'].strip()}


def _yes_no(q) -> bool:
    return sorted(q.get('choices') or []) == ['no', 'yes']


def validate(answer: dict, candidates: list, questions: list) -> dict:
    """Reject (never clamp) anything outside the candidates, strengths and choices.

    A question shares its candidate's id. Hermes may answer only one of the two: a missing
    decision is derived from the question's answer, and a missing yes/no answer from the
    decision's apply. Both missing, or a level question without its answer, is rejected."""
    if not isinstance(answer, dict) or set(answer) != {'decisions', 'answers'}:
        raise ValueError('Hermes answer: bad root keys')
    decisions, answers = answer['decisions'], answer['answers']
    if not isinstance(decisions, dict) or not isinstance(answers, dict):
        raise ValueError('Hermes answer: decisions/answers must be objects')
    qmap = {q['id']: q for q in questions}
    unknown = sorted(set(answers) - set(qmap))
    if unknown:
        raise ValueError(f'Hermes answer: answers must cover exactly {sorted(qmap)}')
    for qid, choice in answers.items():
        if isinstance(choice, bool) or not isinstance(choice, str) or choice not in qmap[qid]['choices']:
            raise ValueError(f'Hermes answer: {choice!r} is not a choice for {qid}')
    ids = {c['id'] for c in candidates}
    missing = sorted(ids - set(decisions) - set(answers))
    extra = sorted(set(decisions) - ids)
    if missing:
        raise ValueError(f'Hermes answer: missing candidate id(s) {missing}')
    if extra:
        raise ValueError(f'Hermes answer: unknown candidate id(s) {extra}')
    out = {}
    answers = dict(answers)
    for cid in (c['id'] for c in candidates):
        if cid in decisions:
            out[cid] = _check_decision(cid, decisions[cid])
        else:                                   # answered as a question only
            q = qmap[cid]
            out[cid] = {'apply': True, 'strength': 1.0,
                        'reason': f'Answered "{answers[cid]}" to: {q.get("question_en") or cid}'}
    for qid, q in qmap.items():
        if qid in answers:
            continue
        if qid in out and _yes_no(q):           # decided as a candidate only
            answers[qid] = 'yes' if out[qid]['apply'] else 'no'
        else:
            raise ValueError(f'Hermes answer: answers must cover exactly {sorted(qmap)}')
    return {'decisions': out, 'answers': answers}


def _summary(c):
    p = c.get('params') or {}
    bits = ', '.join(f'{k}={v}' for k, v in p.items())
    return f"{c['plugin']}: {bits}. {c['why_en']}"


def _payload(stem, cands, questions, measures):
    """One stem only: its role, 6 key measures, its candidates and its questions."""
    m = measures.get(stem) or {}
    return {'stems': {stem: {
                'role': cands[0]['role'],
                'measures': {k: m[k] for k in _KEY_MEASURES if m.get(k) is not None},
                'candidates': [{'id': c['id'], 'action': c['action'], 'summary': _summary(c),
                                'default': c['default']} for c in cands]}},
            'required_ids': [c['id'] for c in cands],
            'questions': [{'id': q['id'], 'question': q['question_en'], 'choices': q['choices']}
                          for q in questions],
            'strengths': list(STRENGTHS)}


def _fallback_answers(candidates, questions, measures):
    by_id = {c['id']: c for c in candidates}
    out = {}
    for q in questions:
        c = by_id.get(q['id'], {})
        if c.get('action') == 'level':
            peak = (measures.get(c.get('stem')) or {}).get('peak_dbfs')
            out[q['id']] = 'mute' if isinstance(peak, (int, float)) and peak < MUTE_BELOW_PEAK_DB else '-6'
        else:
            out[q['id']] = 'yes'
    return out


def _fold(decisions, answers, candidates):
    """Answers win over decisions; the render needs no extra logic."""
    by_id = {c['id']: c for c in candidates}
    for qid, ans in answers.items():
        c, d = by_id.get(qid), decisions.get(qid)
        if not c or d is None:
            continue
        if c['action'] == 'level':
            d['params'] = {'mute': True} if ans == 'mute' else {'gain_db': int(ans)}
            d['apply'] = True
        elif c['action'] in ('width', 'saturation'):
            d['apply'] = ans == 'yes'


def _fallback(candidates, questions, measures, reason=None):
    decisions = {c['id']: {'apply': bool(c['default']), 'strength': 1.0,
                           'reason': c.get('why_en') or c.get('why_fr') or c['code']}
                 for c in candidates}
    _fold(decisions, _fallback_answers(candidates, questions, measures), candidates)
    return decisions


_CONN = (URLError, ConnectionError, TimeoutError)


class _Cancelled(Exception):
    pass


def _ask_stoppable(call, stop):
    """Run one Hermes call off-thread and give up as soon as `stop` is set (ruling R37).
    The abandoned call ends on its own (its request timeout bounds it); its answer is ignored."""
    box = {}

    def run():
        try:
            box['answer'] = call()
        except BaseException as exc:          # handed back to the caller below
            box['error'] = exc
    worker = threading.Thread(target=run, name='premaster-hermes', daemon=True)
    worker.start()
    while worker.is_alive():
        if stop.wait(0.1):
            raise _Cancelled('cancelled')
    if 'error' in box:
        raise box['error']
    return box.get('answer')


def decide(candidates, questions, measures, *, ask=None, enabled=True, model='hermes3:8b',
           deadline_s=90, stop=None):
    """Return (decisions, report). Asks Hermes once per stem; never raises.

    An invalid answer sends only that stem to rule defaults. A connection error
    stops further requests and every remaining stem falls back. Once `stop` is set, no more
    stems are asked (a call in flight is abandoned) and the report carries 'cancelled'.
    """
    stems = {}
    start = time.monotonic()
    try:
        if not candidates:
            return {}, {'mode': 'fallback', 'reason': 'no candidates', 'fallback_stems': {}}
        for c in candidates:
            stems.setdefault(c['stem'], []).append(c)
        qids = {}
        for q in questions:
            qids[q['id']] = q
        decisions, bad, answers = {}, {}, {}
        down = None if enabled else 'Hermes off'
        cancelled = False
        for stem, cs in stems.items():
            qs = [qids[c['id']] for c in cs if c['id'] in qids]
            remaining = deadline_s - (time.monotonic() - start)
            if stop is not None and stop.is_set():
                cancelled = True
            if down:
                bad[stem] = down
            elif cancelled:
                bad[stem] = 'cancelled'
            elif remaining <= 0:
                bad[stem] = 'time budget'
            else:
                try:
                    payload = _payload(stem, cs, qs, measures)
                    call = ((lambda: ask(payload)) if ask else
                            (lambda: request(payload, model=model, timeout=min(60, remaining))))
                    raw = call() if stop is None else _ask_stoppable(call, stop)
                    checked = validate(raw, cs, qs)
                    d = copy.deepcopy(checked['decisions'])
                    _fold(d, checked['answers'], cs)
                    decisions.update(d)
                    answers.update(checked['answers'])
                    continue
                except _Cancelled:
                    cancelled = True
                    bad[stem] = 'cancelled'
                except _CONN as exc:
                    down = f'{type(exc).__name__}: {exc}'
                    bad[stem] = down
                except Exception as exc:
                    bad[stem] = f'{type(exc).__name__}: {exc}'
            decisions.update(_fallback(cs, qs, measures))
        flag = {'cancelled': True} if cancelled else {}
        if not bad:
            return decisions, {'mode': 'hermes', 'model': model, 'answers': answers, 'fallback_stems': {}}
        if len(bad) < len(stems):
            return decisions, {'mode': 'partial', 'model': model, 'answers': answers, 'fallback_stems': bad,
                               **flag}
        reason = down or ('cancelled' if cancelled and set(bad.values()) == {'cancelled'} else
                          '; '.join(f'{k}: {v}' for k, v in bad.items()))
        return decisions, {'mode': 'fallback', 'reason': reason, 'fallback_stems': bad, **flag}
    except Exception as exc:
        return {}, {'mode': 'fallback', 'reason': f'{type(exc).__name__}: {exc}', 'fallback_stems': {}}
