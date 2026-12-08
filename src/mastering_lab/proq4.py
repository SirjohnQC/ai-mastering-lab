"""FabFilter Pro-Q 4 measured mapping, with readback validation.

From user's Pro-Q 4: freq normalized .575188=>1000Hz => 10..30000 log map;
gain normalized .6=> measured +6dB on 1kHz test signal => +/-30 dB map.
Host confirms parameter readback at runtime. No parameter index is trusted
without matching its name from inspect output.
"""
from __future__ import annotations
import math
import re

def frequency_normalized(hz: float) -> float:
    if not 10 <= hz <= 30000: raise ValueError('Frequency out of Pro-Q 4 range')
    return math.log(hz/10) / math.log(3000)

def gain_normalized(db: float) -> float:
    if not -30 <= db <= 30: raise ValueError('Gain out of range')
    return (db+30)/60

def index_of(params: list[dict], name: str) -> int:
    matches = [p for p in params if p.get('name') == name and p.get('automatable')]
    if len(matches) != 1: raise ValueError(f'Expected one automatable {name!r}; got {len(matches)}')
    return int(matches[0]['index'])

def build_changes(inspect: dict, suggestions: list[dict], min_db: float = 0.35,
                  max_bands: int = 7) -> list[tuple[int,float]]:
    if 'Pro-Q 4' not in inspect.get('name',''):
        raise ValueError('Expected FabFilter Pro-Q 4 instance')
    params = inspect.get('parameters', [])
    if not (1 <= max_bands <= 24): raise ValueError('max_bands must be 1..24')
    changes=[]; slot=0
    for s in suggestions:
        db=float(s['recommended_gain_db'])
        if abs(db) < min_db: continue
        slot += 1
        if slot > max_bands: break
        # Use unused bands only, leave pre-existing plugin state untouched if inspecting a preset.
        used_name=f'Band {slot} Used'
        found = [p for p in params if p.get('name')==used_name]
        if len(found)!=1 or found[0].get('text')!='Unused':
            raise ValueError(f'{used_name} is not unused; start with default/clean Pro-Q 4')
        changes.extend([
            (index_of(params,used_name),1.0),
            (index_of(params,f'Band {slot} Enabled'),1.0),
            (index_of(params,f'Band {slot} Frequency'),frequency_normalized(float(s['center_hz']))),
            (index_of(params,f'Band {slot} Gain'),gain_normalized(db)),
        ])
    return changes


# ---- full band mapping (pre-master per-stem EQ) ----
SHAPES = {'bell': 0.0, 'lowshelf': 0.1, 'lowcut': 0.2, 'highshelf': 0.3, 'highcut': 0.4}
SLOPES = {6: .1, 12: .2, 18: .3, 24: .4, 36: .6, 48: .7}
MAX_BANDS = 24
_ACTION_SHAPE = {'low_cut': 'lowcut', 'high_cut': 'highcut', 'bell': 'bell', 'notch': 'bell',
                 'notch_dynamic': 'bell', 'deharsh_dynamic': 'bell', 'high_shelf': 'highshelf'}
_DYNAMIC = ('notch_dynamic', 'deharsh_dynamic')
# Display texts probed on the real Pro-Q 4 (Low Shelf is unprobed, best guess).
SHAPE_TEXT = {'bell': 'Bell', 'lowshelf': 'Low Shelf', 'lowcut': 'Low Cut',
              'highshelf': 'High Shelf', 'highcut': 'High Cut'}


def q_normalized(q: float) -> float:
    if not 0.025 <= q <= 40: raise ValueError('Q out of Pro-Q 4 range')
    return math.log(q / 0.025) / math.log(1600)


def threshold_normalized(db: float) -> float:
    """Pro-Q 4 threshold knob spans -48..0 dB; values are clamped to -48..-0.5."""
    return (min(max(float(db), -48.0), -0.5) + 60) / 60


def band_changes(inspect: dict, bands: list[dict]):
    """Map EQ candidates to host (index, value) pairs plus expected readbacks.

    Each band is a premaster candidate dict ``{'action': ..., 'params': {...}}``
    (actions low_cut, high_cut, bell, notch, notch_dynamic, deharsh_dynamic,
    high_shelf). Band n uses Pro-Q bands 1..n in order. Dynamic actions need
    a non-None ``threshold_db`` (the render step fills it first).
    Returns ``(changes, expected)``; expected items are
    ``{index, want, kind: 'hz'|'db'|'q'|'text'}`` for verify_readback.
    """
    if 'Pro-Q 4' not in inspect.get('name', ''):
        raise ValueError('Expected FabFilter Pro-Q 4 instance')
    if len(bands) > MAX_BANDS: raise ValueError(f'Pro-Q 4 has at most {MAX_BANDS} bands')
    params = inspect.get('parameters', [])
    changes: list[tuple[int, float]] = []
    expected: list[dict] = []
    for n, band in enumerate(bands, 1):
        action = band.get('action'); p = band.get('params', {})
        if action not in _ACTION_SHAPE: raise ValueError(f'Unknown EQ action {action!r}')
        idx = lambda nm: index_of(params, f'Band {n} {nm}')
        def need(key):
            if p.get(key) is None: raise ValueError(f'{action} needs {key!r}')
            return float(p[key])
        hz = need('hz')
        shape = _ACTION_SHAPE[action]
        changes += [(idx('Used'), 1.0), (idx('Enabled'), 1.0),
                    (idx('Shape'), SHAPES[_ACTION_SHAPE[action]]),
                    (idx('Frequency'), frequency_normalized(hz))]
        expected += [{'index': idx('Frequency'), 'want': hz, 'kind': 'hz'},
                     {'index': idx('Used'), 'want': 'Used', 'kind': 'text'},
                     {'index': idx('Enabled'), 'want': 'Enabled', 'kind': 'text'},
                     {'index': idx('Shape'), 'want': SHAPE_TEXT[shape], 'kind': 'text'}]
        if action in ('low_cut', 'high_cut'):
            slope = int(p.get('slope', 12))
            if slope not in SLOPES: raise ValueError(f'Unsupported slope {slope}')
            changes.append((idx('Slope'), SLOPES[slope]))
            expected.append({'index': idx('Slope'), 'want': f'{slope} dB/oct', 'kind': 'text'})
        elif action in _DYNAMIC:
            thr = p.get('threshold_db')
            if thr is None: raise ValueError('threshold_db must be filled before rendering')
            rng = need('range_db'); q = need('q')
            changes += [(idx('Gain'), gain_normalized(0.0)), (idx('Q'), q_normalized(q)),
                        (idx('Dynamic Range'), gain_normalized(rng)),
                        (idx('Dynamics Auto'), 1.0),
                        (idx('Threshold'), threshold_normalized(float(thr)))]
            expected += [{'index': idx('Dynamics Auto'), 'want': 'Dynamics Manual', 'kind': 'text'},
                         {'index': idx('Threshold'), 'kind': 'db',
                          'want': min(max(float(thr), -48.0), -0.5)},
                         {'index': idx('Q'), 'want': q, 'kind': 'q'},
                         {'index': idx('Dynamic Range'), 'want': rng, 'kind': 'db'}]
        else:
            g = need('gain_db')
            changes.append((idx('Gain'), gain_normalized(g)))
            expected.append({'index': idx('Gain'), 'want': g, 'kind': 'db'})
            if p.get('q') is not None:
                q = need('q')
                changes.append((idx('Q'), q_normalized(q)))
                expected.append({'index': idx('Q'), 'want': q, 'kind': 'q'})
    return changes, expected


_NUM = re.compile(r'[-+]?\d+(?:[.,]\d+)?')


def _parse_number(text: str) -> float:
    m = _NUM.search(text or '')
    if not m: raise ValueError(f'No number in readback {text!r}')
    v = float(m.group(0).replace(',', '.'))
    if re.search(r'\bk\s*hz\b', text, re.I): v *= 1000
    return v


def verify_readback(expected: list[dict], parameter_changes: list[dict]) -> None:
    """Raise ValueError if plugin display text differs from what was wanted."""
    by_index = {int(c['index']): c for c in parameter_changes}
    for e in expected:
        c = by_index.get(int(e['index']))
        if c is None: raise ValueError(f"No readback for parameter {e['index']}")
        text = c.get('display_text') or c.get('text') or ''
        kind = e['kind']
        if kind == 'text':
            if text.strip() != str(e['want']).strip():
                raise ValueError(f"Parameter {e['index']}: wanted {e['want']!r}, got {text!r}")
            continue
        got = _parse_number(text); want = float(e['want'])
        if kind == 'db': ok = abs(got - want) <= 0.06
        elif kind == 'hz': ok = abs(got - want) <= 0.02 * abs(want)
        else: ok = abs(got - want) <= 0.03 * abs(want)
        if not ok:
            raise ValueError(f"Parameter {e['index']}: wanted {want:g} ({kind}), got {text!r}")
