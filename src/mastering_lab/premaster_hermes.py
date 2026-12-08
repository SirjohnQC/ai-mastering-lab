"""Hermes (local Ollama) chooses which premaster fixes to apply and how strongly.

The rules propose candidates; the model only picks among them. Any invalid
answer is rejected (never clamped) and the rule defaults apply instead.
"""
from __future__ import annotations

import copy
import json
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
    '"reason": str}}, "answers": {question_id: choice}}. No markdown.'
)


def request(payload: dict, *, model='hermes3:8b', endpoint='http://127.0.0.1:11434', timeout=60) -> dict:
    """Ask local Ollama. Loopback http only, checked before any network I/O."""
    parsed = urlparse(endpoint)
    if parsed.scheme != 'http' or parsed.hostname not in ('localhost', '127.0.0.1', '::1'):
        raise ValueError('Only a local Ollama server is allowed for premaster decisions.')
    body = json.dumps({'model': model, 'stream': False, 'format': 'json',
                       'options': {'temperature': 0, 'num_predict': 1500},
                       'messages': [{'role': 'system', 'content': SYSTEM},
                                    {'role': 'user', 'content': json.dumps(payload, ensure_ascii=False)}]},
                      ensure_ascii=False).encode('utf-8')
    req = Request(endpoint.rstrip('/') + '/api/chat', data=body,
                  headers={'Content-Type': 'application/json'}, method='POST')
    with urlopen(req, timeout=timeout) as response:
        envelope = json.loads(response.read(500_000).decode('utf-8'))
    raw = envelope['message']['content']
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError('Empty Hermes answer')
    return json.loads(raw)


def validate(answer: dict, candidates: list, questions: list) -> dict:
    """Reject (never clamp) anything outside the candidates, strengths and choices."""
    if not isinstance(answer, dict) or set(answer) != {'decisions', 'answers'}:
        raise ValueError('Hermes answer: bad root keys')
    decisions, answers = answer['decisions'], answer['answers']
    if not isinstance(decisions, dict) or not isinstance(answers, dict):
        raise ValueError('Hermes answer: decisions/answers must be objects')
    ids = {c['id'] for c in candidates}
    missing, extra = sorted(ids - set(decisions)), sorted(set(decisions) - ids)
    if missing:
        raise ValueError(f'Hermes answer: missing candidate id(s) {missing}')
    if extra:
        raise ValueError(f'Hermes answer: unknown candidate id(s) {extra}')
    out = {}
    for cid in (c['id'] for c in candidates):
        d = decisions[cid]
        if not isinstance(d, dict) or set(d) != {'apply', 'strength', 'reason'}:
            raise ValueError(f'Hermes answer: bad decision shape for {cid}')
        if not isinstance(d['apply'], bool):
            raise ValueError(f'Hermes answer: apply must be boolean for {cid}')
        s = d['strength']
        if isinstance(s, bool) or not isinstance(s, (int, float)) or s not in STRENGTHS:
            raise ValueError(f'Hermes answer: strength {s!r} not allowed for {cid}')
        if not isinstance(d['reason'], str) or not d['reason'].strip():
            raise ValueError(f'Hermes answer: empty reason for {cid}')
        out[cid] = {'apply': d['apply'], 'strength': float(s), 'reason': d['reason'].strip()}
    qmap = {q['id']: q for q in questions}
    if set(answers) != set(qmap):
        raise ValueError(f'Hermes answer: answers must cover exactly {sorted(qmap)}')
    for qid, choice in answers.items():
        if choice not in qmap[qid]['choices'] or isinstance(choice, bool):
            raise ValueError(f'Hermes answer: {choice!r} is not a choice for {qid}')
    return {'decisions': out, 'answers': dict(answers)}


def _summary(c):
    p = c.get('params') or {}
    bits = ', '.join(f'{k}={v}' for k, v in p.items())
    return f"{c['plugin']}: {bits}. {c['why_en']}"


def _payload(candidates, questions, measures):
    stems = {}
    for c in candidates:
        s = stems.setdefault(c['stem'], {
            'role': c['role'],
            'measures': {k: (measures.get(c['stem']) or {}).get(k) for k in _KEY_MEASURES
                         if (measures.get(c['stem']) or {}).get(k) is not None},
            'candidates': []})
        s['candidates'].append({'id': c['id'], 'action': c['action'], 'summary': _summary(c),
                                'default': c['default']})
    return {'stems': stems,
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


def _fallback(candidates, questions, measures, reason):
    decisions = {c['id']: {'apply': bool(c['default']), 'strength': 1.0,
                           'reason': c.get('why_en') or c.get('why_fr') or c['code']}
                 for c in candidates}
    _fold(decisions, _fallback_answers(candidates, questions, measures), candidates)
    return decisions, {'mode': 'fallback', 'reason': reason}


def decide(candidates, questions, measures, *, ask=None, enabled=True, model='hermes3:8b'):
    """Return (decisions, report). Never raises; falls back to rule defaults."""
    try:
        if not enabled:
            return _fallback(candidates, questions, measures, 'Hermes off')
        payload = _payload(candidates, questions, measures)
        raw = (ask or (lambda p: request(p, model=model)))(payload)
        checked = validate(raw, candidates, questions)
        decisions = copy.deepcopy(checked['decisions'])
        _fold(decisions, checked['answers'], candidates)
        return decisions, {'mode': 'hermes', 'model': model, 'answers': checked['answers']}
    except Exception as exc:
        try:
            return _fallback(candidates, questions, measures, f'{type(exc).__name__}: {exc}')
        except Exception as exc2:  # defensive: malformed candidates
            return {}, {'mode': 'fallback', 'reason': f'{type(exc2).__name__}: {exc2}'}
