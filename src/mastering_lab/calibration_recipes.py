"""Calibration recipes for Saturn 2, Pro-C 3, Pro-DS and Pro-G (spec §12.2).

Each recipe: probe = readback check of the normalized values we send (by parameter NAME);
response = short fixed test signal at 3-5 knob values, compared with the numpy stand-in on
the same signal; settings_for(action_params, calibration) = host sets (index, value) that
reproduce the stand-in, with indices taken from calibration['parameters'] by name.
Thresholds given to settings_for are ABSOLUTE dBFS (see premaster_standins).
Recipes never raise: failures come back as {'ok': False/'error': ...} and passes() is False.
"""
from __future__ import annotations

import functools
import math
import uuid
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

from . import premaster_standins as st
from . import proq4
from .plugin_calibration import PROQ4_RECIPE, Recipe

SR = 48000


# ---- shared helpers ---------------------------------------------------------
def _clip(v): return float(min(1.0, max(0.0, v)))


def _norm(anchors, value):
    """anchors: ((normalized, display), ...) with display increasing -> normalized."""
    ns, ds = zip(*anchors)
    return _clip(np.interp(value, ds, ns))


def _match(knobs, resp, target):
    """Knob whose measured response equals target: interpolated if monotonic, else nearest."""
    k, r = np.asarray(knobs, float), np.asarray(resp, float)
    d = np.diff(r)
    if np.all(d < 0): k, r, d = k[::-1], r[::-1], -d
    if np.all(d > 0): return float(np.interp(target, r, k))
    return float(k[int(np.argmin(np.abs(r - target)))])


def _monotonic(vals, up=True, slack=1.0):
    v = np.asarray(vals, float) * (1 if up else -1)
    return bool(len(v) >= 3 and np.all(np.isfinite(v)) and np.all(np.diff(v) > -slack) and v[-1] > v[0])


def _db(v): return float(20 * np.log10(max(float(v), 1e-12)))


def _rms_ratio_db(y, x):
    return float(10 * np.log10(max(np.mean(y ** 2), 1e-24) / max(np.mean(x ** 2), 1e-24)))


def _render(runner, host, plugin, workdir, x, sets):
    wd = Path(workdir); wd.mkdir(parents=True, exist_ok=True)
    tag = uuid.uuid4().hex[:10]        # fresh names: the host can fail to overwrite a file
    src, dst = wd / f'cal_{tag}_in.wav', wd / f'cal_{tag}_out.wav'
    sf.write(str(src), x, SR, subtype='FLOAT')
    res = runner(host, 'render', plugin=plugin, input_file=src, output_file=dst,
                 parameter_changes=[(int(i), float(v)) for i, v in sets])
    y, sr = sf.read(str(dst), dtype='float64', always_2d=True)
    if int(sr) != SR or len(y) < len(x) or y.shape[1] != x.shape[1]:
        raise ValueError(f'Unexpected render: {len(y)} frames at {sr} Hz')
    texts = {int(c['index']): c.get('display_text') or c.get('text') or ''
             for c in res.get('parameter_changes', [])}
    return y[:len(x)], texts


def _check(cases, texts):
    try:
        proq4.verify_readback([{k: c[k] for k in ('index', 'want', 'kind')} for c in cases],
                              [{'index': c['index'], 'text': texts.get(c['index'], '')} for c in cases])
        return None
    except ValueError as exc:
        return str(exc)


def _probe_with(params, build):
    def probe(runner, host, plugin, workdir, inspect=None):
        try:
            if inspect is None: inspect = runner(host, 'inspect', plugin=plugin)
            plist = (inspect or {}).get('parameters', [])
            idx = {role: proq4.index_of(plist, name) for role, name in params.items()}
        except Exception as exc:
            return {'ok': False, 'error': f'{type(exc).__name__}: {exc}'}
        try:
            maps = build(runner, host, plugin, workdir, idx)
        except Exception as exc:
            return {'ok': False, 'index': idx, 'error': f'{type(exc).__name__}: {exc}'}
        return {'index': idx, **maps}
    return probe


def _verified(runner, host, plugin, workdir, cases, x=None):
    """Render cases [{'index','value','want','kind'}]; returns (texts-annotated cases, error)."""
    x = np.zeros((4800, 2)) if x is None else x
    _, texts = _render(runner, host, plugin, workdir, x, [(c['index'], c['value']) for c in cases])
    return [{**c, 'text': texts.get(c['index'], '')} for c in cases], _check(cases, texts)


def _response_with(measure, problem):
    def response(runner, host, plugin, workdir, maps):
        try:
            if not (maps or {}).get('ok'): return {'error': (maps or {}).get('error') or 'probe failed'}
            resp = measure(runner, host, plugin, workdir, maps['index'], maps)
        except Exception as exc:
            return {'error': f'{type(exc).__name__}: {exc}'}
        why = problem(resp)
        return {**resp, 'error': why} if why else resp
    return response


def _passes_with(problem):
    def passes(result):
        try:
            maps, resp = (result or {}).get('maps') or {}, (result or {}).get('response') or {}
            return bool(maps.get('ok')) and not resp.get('error') and problem(resp) is None
        except Exception:
            return False
    return passes


def _sets(idx_by_name, values):
    return [(int(idx_by_name[name]), _clip(v)) for name, v in values.items()]


def _tone(hz, db, secs=1.0):
    t = np.arange(int(secs * SR)) / SR
    s = 10 ** (db / 20) * np.sin(2 * np.pi * hz * t)
    return np.stack([s, s], 1)


def _need_threshold(action):
    thr = action.get('threshold_db')
    if thr is None: raise ValueError('threshold_db (absolute dBFS) is required')
    return float(thr)


# ---- Saturn 2 -----------------------------------------------------------------
_SAT = {'mix': 'Mix', 'output': 'Output Gain', 'bands': 'Num Active Bands', 'style': 'Band 1 Style',
        'drive': 'Band 1 Drive', 'band_mix': 'Band 1 Mix', 'crossover': 'Band 1 Crossover Frequency',
        'band2_mix': 'Band 2 Mix', 'band1_level': 'Band 1 Level', 'band2_level': 'Band 2 Level'}
SATURN_STYLE = {'tape': (0.2222222238779068, 'Warm Tape'), 'tube': (0.0370370373129845, 'Clean Tube')}
SAT_DRIVES = (0.0, 0.25, 0.5, 0.75, 1.0)
SAT_REFERENCE = {'tape': (0.5, 0.6), 'tube': (1.2,)}   # rule defaults that must be reachable
SAT_TOLERANCE_DB = 3.0
SAT_LOW_TOLERANCE_DB = 1.0      # low-band mode: 50-200 Hz level change, plugin vs stand-in
SAT_LOW_CHECK = {'style': 'tube', 'drive': 1.2, 'mix': 0.5, 'band': 'low', 'split_hz': 200}


def saturn_gain_normalized(db): return _clip(0.5 + db / 72.0)
def crossover_normalized(hz): return _clip(math.log(hz / 40.0) / math.log(450.0))


@functools.lru_cache(maxsize=1)
def _sat_signal():
    x = _tone(200, -12); x.flags.writeable = False
    return x


@functools.lru_cache(maxsize=1)
def _low_pink():
    """2 s of pink noise at -20 dBFS RMS, low-passed at 400 Hz (seeded)."""
    n = 2 * SR
    F = np.fft.rfft(np.random.default_rng(7).standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / SR)
    F[0] = 0; F[1:] /= np.sqrt(f[1:]); F[f > 400] = 0
    p = np.fft.irfft(F, n)
    p *= 10 ** (-20 / 20) / np.sqrt(np.mean(p ** 2))
    x = np.stack([p, p], 1); x.flags.writeable = False
    return x


def low_band_change_db(y, x, lo=50.0, hi=200.0):
    """Level change of y re x in lo..hi Hz, dB (first channel)."""
    f = np.fft.rfftfreq(len(x), 1 / SR)
    band = (f >= lo) & (f <= hi)
    py = np.abs(np.fft.rfft(y[:len(x), 0]))[band] ** 2
    px = np.abs(np.fft.rfft(x[:, 0]))[band] ** 2
    return float(10 * np.log10(max(py.sum(), 1e-30) / max(px.sum(), 1e-30)))


def harmonics_db(y):
    """(H2 + H3) power re the 200 Hz fundamental, dB."""
    m = y[len(y) // 4:, 0]
    F = np.abs(np.fft.rfft(m * np.hanning(len(m))))
    f = np.fft.rfftfreq(len(m), 1 / SR)
    a = lambda h: F[np.argmin(np.abs(f - 200 * h))]
    return float(10 * np.log10((a(2) ** 2 + a(3) ** 2) / max(a(1) ** 2, 1e-30) + 1e-30))


def standin_harmonics_db(style, drive):
    return harmonics_db(st.saturate(_sat_signal(), SR, style, drive, 1.0))


def _sat_build(runner, host, plugin, workdir, idx):
    tape, tube = SATURN_STYLE['tape'], SATURN_STYLE['tube']
    c1 = [{'index': idx['style'], 'value': tape[0], 'want': tape[1], 'kind': 'text'},
          {'index': idx['output'], 'value': 0.5, 'want': 0.0, 'kind': 'db'},
          {'index': idx['bands'], 'value': 0.2, 'want': 2, 'kind': 'q'},
          {'index': idx['crossover'], 'value': crossover_normalized(200), 'want': 200, 'kind': 'hz'},
          {'index': idx['mix'], 'value': 1.0, 'want': 100, 'kind': 'q'},
          {'index': idx['band2_mix'], 'value': 0.0, 'want': 0.0, 'kind': 'db'},
          {'index': idx['band1_level'], 'value': saturn_gain_normalized(-6.0), 'want': -6.0, 'kind': 'db'},
          {'index': idx['band2_level'], 'value': 0.5, 'want': 0.0, 'kind': 'db'}]
    c2 = [{'index': idx['style'], 'value': tube[0], 'want': tube[1], 'kind': 'text'}]
    cases1, e1 = _verified(runner, host, plugin, workdir, c1)
    cases2, e2 = _verified(runner, host, plugin, workdir, c2)
    return {'ok': not (e1 or e2), 'error': e1 or e2, 'cases': cases1 + cases2}


def _sat_measure(runner, host, plugin, workdir, idx, maps):
    x = np.array(_sat_signal())
    out = {}
    for style, (val, _) in SATURN_STYLE.items():
        h, g = [], []
        for d in SAT_DRIVES:
            y, _ = _render(runner, host, plugin, workdir, x, [
                (idx['output'], 0.5), (idx['bands'], 0.0), (idx['mix'], 1.0),
                (idx['band_mix'], 1.0), (idx['style'], val), (idx['drive'], d)])
            h.append(harmonics_db(y)); g.append(_rms_ratio_db(y[SR // 4:], x[SR // 4:]))
        out[style] = {'drive': list(SAT_DRIVES), 'h23_db': h, 'gain_db': g,
                      'standin_db': {str(d): standin_harmonics_db(style, d) for d in SAT_REFERENCE[style]}}
    hi = _tone(3000, -12)
    y, _ = _render(runner, host, plugin, workdir, hi, [
        (idx['output'], 0.5), (idx['bands'], 0.2), (idx['crossover'], crossover_normalized(200)),
        (idx['mix'], 1.0), (idx['band_mix'], 1.0), (idx['band2_mix'], 0.0),
        (idx['style'], SATURN_STYLE['tube'][0]), (idx['drive'], 0.5)])
    out['low_band_gain_db'] = _rms_ratio_db(y[SR // 4:], hi[SR // 4:])
    # low-band check: the rule default rendered with the settings we would use, vs the stand-in
    a = SAT_LOW_CHECK
    sets = _sat_settings(a, {'parameters': {_SAT[r]: i for r, i in idx.items()}, 'response': out})
    lo = np.array(_low_pink())
    y, _ = _render(runner, host, plugin, workdir, lo, sets)
    ref = st.saturate_low(lo, SR, a['split_hz'], a['style'], a['drive'], a['mix'])
    out['low_check_db'] = low_band_change_db(y, lo) - low_band_change_db(ref, lo)
    return out


def _sat_problem(resp):
    for style in SATURN_STYLE:
        t = resp.get(style) or {}
        h = t.get('h23_db') or []
        if not _monotonic(h):
            return f'Saturn 2 {style}: harmonics do not grow with drive ({np.round(h, 1).tolist()})'
        for d in SAT_REFERENCE[style]:
            want = standin_harmonics_db(style, d)
            if not (min(h) - SAT_TOLERANCE_DB <= want <= max(h) + SAT_TOLERANCE_DB):
                return f'Saturn 2 {style}: stand-in harmonics {want:.1f} dB at drive {d} out of reach'
    if abs(float(resp.get('low_band_gain_db', 99))) > 6:
        return 'Saturn 2 low-band mode changes the level above the split by more than 6 dB'
    d = float(resp.get('low_check_db', 99))
    if abs(d) > SAT_LOW_TOLERANCE_DB:
        return f'Saturn 2 low band is {d:+.1f} dB off the stand-in at 50-200 Hz (limit {SAT_LOW_TOLERANCE_DB:g} dB)'
    return None


def _sat_settings(action, calibration):
    idx, resp = calibration['parameters'], calibration['response']
    style, drive, mix = action['style'], float(action['drive']), float(action['mix'])
    t = resp[style]
    knob = _match(t['drive'], t['h23_db'], standin_harmonics_db(style, drive))
    v = {_SAT['mix']: mix, _SAT['band_mix']: 1.0, _SAT['style']: SATURN_STYLE[style][0], _SAT['drive']: knob}
    wet_db = float(np.interp(knob, t['drive'], t['gain_db']))       # plugin's wet gain at this knob
    x = _sat_signal()
    if action.get('band') == 'low':
        # Band 1 (below the split) is fully wet, so its level makes the plugin's wet gain equal the
        # stand-in's; Band 2 (above, mix 0) cancels its own measured lift. The global Mix then blends dry
        # exactly like the stand-in; Output Gain stays at 0 dB.
        std_wet = _rms_ratio_db(st.saturate(x, SR, style, drive, 1.0)[SR // 4:], x[SR // 4:])
        lift = float(resp.get('low_band_gain_db', 0.0))
        v.update({_SAT['bands']: 0.2, _SAT['crossover']: crossover_normalized(float(action.get('split_hz') or 200)),
                  _SAT['band2_mix']: 0.0,
                  _SAT['band1_level']: saturn_gain_normalized(max(-12.0, min(12.0, std_wet - wet_db))),
                  _SAT['band2_level']: saturn_gain_normalized(max(-6.0, min(6.0, -lift))),
                  _SAT['output']: 0.5})
    else:
        g = 10 ** (wet_db / 20)
        std = _rms_ratio_db(st.saturate(x, SR, style, drive, mix)[SR // 4:], x[SR // 4:])
        out_db = std - _db(abs((1 - mix) + mix * g))
        v.update({_SAT['bands']: 0.0, _SAT['band1_level']: 0.5, _SAT['band2_level']: 0.5,
                  _SAT['output']: saturn_gain_normalized(max(-6.0, min(6.0, out_db)))})
    return _sets(idx, v)


SATURN2_RECIPE = Recipe('FabFilter Saturn 2', dict(_SAT), _probe_with(_SAT, _sat_build),
                        _response_with(_sat_measure, _sat_problem), _passes_with(_sat_problem), _sat_settings,
                        version='saturn2-v2')


# ---- Pro-C 3 ----------------------------------------------------------------
_PROC = {'style': 'Style', 'threshold': 'Threshold', 'ratio': 'Ratio', 'knee': 'Knee', 'attack': 'Attack',
         'release': 'Release', 'auto_gain': 'Auto Gain', 'dry': 'Dry Gain'}
RATIO_ANCHORS = ((0, 1.0), (0.1, 1.1), (0.2, 1.25), (0.3, 1.5), (0.4, 2.0), (0.5, 2.75), (0.6, 4.0),
                 (0.75, 7.0), (0.9, 10.0))          # Pro-C 3 and Pro-G share this map
PROC_RELEASE = ((0, 10.0), (0.05, 12.9), (0.1, 21.62), (0.2, 56.5), (0.24, 77.02), (0.28, 101.3),
                (0.3, 115.0), (0.32, 129.6), (0.34, 145.2), (0.36, 161.8), (0.38, 179.4), (0.4, 198.2),
                (0.5, 309.5), (0.6, 456.3), (0.75, 784.9), (0.9, 1429.0), (1.0, 2500.0))
PROC_T0, PROC_OFFSETS, PROC_STEPS, PROC_MAX_RMS_DB = -20.0, (-4.0, -2.0, 0.0), (-30, -24, -18, -12, -6), 1.0
_STEP = int(0.3 * SR)


def ratio_normalized(r): return _norm(RATIO_ANCHORS, r)
def threshold60_normalized(db): return _clip((db + 60.0) / 60.0)
def proc_attack_normalized(ms): return _clip(max(ms - 0.005, 0.0) / 250.0) ** (1 / 3)


def _proc_values(thr, ratio, attack=15.0, release=150.0):
    return {'style': 0.0, 'threshold': threshold60_normalized(thr), 'ratio': ratio_normalized(ratio),
            'knee': 0.0, 'attack': proc_attack_normalized(attack), 'release': _norm(PROC_RELEASE, release),
            'auto_gain': 0.0, 'dry': 0.0}


@functools.lru_cache(maxsize=1)
def _steps_signal():
    amp = np.repeat([10 ** (l / 20) for l in PROC_STEPS], _STEP)
    s = amp * np.sin(2 * np.pi * 1000 * np.arange(len(amp)) / SR)
    x = np.stack([s, s], 1); x.flags.writeable = False
    return x


def _step_gr(y, x):
    return [_rms_ratio_db(y[i * _STEP + 2 * _STEP // 3:(i + 1) * _STEP], x[i * _STEP + 2 * _STEP // 3:(i + 1) * _STEP])
            for i in range(len(PROC_STEPS))]


def _proc_build(runner, host, plugin, workdir, idx):
    want = {'style': ('Clean', 'text'), 'threshold': (PROC_T0, 'db'), 'ratio': (2.0, 'q'), 'knee': (0.0, 'db'),
            'attack': (15.0, 'q'), 'release': (150.0, 'q'), 'auto_gain': ('Off', 'text'), 'dry': ('-INF dB', 'text')}
    vals = _proc_values(PROC_T0, 2.0)
    cases, err = _verified(runner, host, plugin, workdir, [
        {'index': idx[k], 'value': vals[k], 'want': w, 'kind': kind} for k, (w, kind) in want.items()])
    return {'ok': err is None, 'error': err, 'cases': cases}


def _proc_measure(runner, host, plugin, workdir, idx, maps):
    x = np.array(_steps_signal())
    std = _step_gr(st.compress(x, SR, PROC_T0, 2.0)[0], x)
    grs, rms, err = [], [], []
    for o in PROC_OFFSETS:
        v = _proc_values(PROC_T0 + o, 2.0)
        y, _ = _render(runner, host, plugin, workdir, x, [(idx[k], v[k]) for k in _PROC])
        g = _step_gr(y, x); grs.append(g)
        d = np.subtract(g, std); rms.append(float(np.sqrt(np.mean(d ** 2)))); err.append(float(d.mean()))
    off = (float(np.interp(0.0, err, PROC_OFFSETS)) if np.all(np.diff(err) > 0) and err[0] <= 0 <= err[-1]
           else PROC_OFFSETS[int(np.argmin(rms))])
    return {'levels': list(PROC_STEPS), 'standin_gr': std, 'offsets': list(PROC_OFFSETS), 'gr': grs,
            'rms_db': rms, 'best_rms_db': min(rms), 'threshold_offset_db': off}


def _proc_problem(resp):
    best, off = resp.get('best_rms_db'), resp.get('threshold_offset_db')
    if best is None or off is None or not math.isfinite(best) or not math.isfinite(off):
        return 'Pro-C 3: no gain-reduction measurement'
    if best > PROC_MAX_RMS_DB:
        return f'Pro-C 3: gain reduction differs from the stand-in by {best:.1f} dB RMS at best'
    return None


def _proc_settings(action, calibration):
    off = float(calibration['response']['threshold_offset_db'])
    v = _proc_values(_need_threshold(action) + off, float(action['ratio']),
                     float(action.get('attack_ms', 15)), float(action.get('release_ms', 150)))
    return _sets(calibration['parameters'], {_PROC[k]: val for k, val in v.items()})


PROC3_RECIPE = Recipe('FabFilter Pro-C 3', dict(_PROC), _probe_with(_PROC, _proc_build),
                      _response_with(_proc_measure, _proc_problem), _passes_with(_proc_problem), _proc_settings,
                      version='proc3-v1')


# ---- Pro-G (downward expander) ----------------------------------------------
_PROG = {'threshold': 'Threshold', 'ratio': 'Ratio', 'range': 'Range', 'style': 'Style',
         'attack': 'Attack', 'release': 'Release'}
PROG_STYLE_VALUES = (0.05, 0.25, 0.5, 0.75, 0.95)
PROG_STYLE_PREFERENCE = ('Vocal', 'Classic', 'Clean')     # never 'Upward' or 'Guitar'
PROG_RANGE = ((0, 0.0), (0.05, 0.1), (0.1, 0.2), (0.2, 3.4), (0.25, 5.0), (0.3, 7.2), (0.4, 11.6),
              (0.5, 16.0), (0.6, 26.0), (0.75, 49.75), (0.9, 91.0), (1.0, 100.0))
PROG_RELEASE = ((0, 0.0), (0.05, 0.429), (0.1, 3.429), (0.2, 27.43), (0.24, 47.41), (0.28, 75.28),
                (0.3, 92.59), (0.32, 112.4), (0.34, 134.8), (0.36, 160.0), (0.38, 188.2), (0.4, 219.5),
                (0.5, 428.7), (0.6, 740.7), (0.75, 1447.0), (0.9, 2500.0), (1.0, 5000.0))
PROG_T0, PROG_RANGES, PROG_TOLERANCE_DB = -20.0, (3.0, 6.0, 9.0), 1.5


def prog_range_normalized(db): return _norm(PROG_RANGE, db)


def _prog_values(thr, ratio, range_db, style_value):
    return {'threshold': threshold60_normalized(thr), 'ratio': ratio_normalized(ratio),
            'range': prog_range_normalized(range_db), 'style': style_value,
            'attack': _clip((2.0 / 1000) ** 0.25), 'release': _norm(PROG_RELEASE, 150.0)}


def _prog_build(runner, host, plugin, workdir, idx):
    vals = _prog_values(PROG_T0, 2.0, 6.0, 0.0)
    want = {'threshold': (PROG_T0, 'db'), 'ratio': (2.0, 'q'), 'range': (6.0, 'q'),
            'attack': (2.0, 'q'), 'release': (150.0, 'q')}
    fixed = [{'index': idx[k], 'value': vals[k], 'want': w, 'kind': kd} for k, (w, kd) in want.items()]
    texts, cases, err = {}, None, None
    for sv in PROG_STYLE_VALUES:          # read the Style names; pick the expander by text
        sets = [(idx['style'], sv)] + ([(c['index'], c['value']) for c in fixed] if cases is None else [])
        _, got = _render(runner, host, plugin, workdir, np.zeros((4800, 2)), sets)
        texts[sv] = got.get(idx['style'], '').strip()
        if cases is None:
            cases, err = [{**c, 'text': got.get(c['index'], '')} for c in fixed], _check(fixed, got)
    pick = next(((t, sv) for t in PROG_STYLE_PREFERENCE for sv, tx in texts.items() if tx == t), None)
    if pick is None and err is None:
        err = f'Pro-G: no expander style among {sorted(set(texts.values()))}'
    return {'ok': err is None and pick is not None, 'error': err, 'cases': cases,
            'style_texts': {str(k): t for k, t in texts.items()},
            'style_text': pick[0] if pick else None, 'style_value': pick[1] if pick else None}


@functools.lru_cache(maxsize=1)
def _prog_signal():
    x = _tone(1000, PROG_T0 - 10); x.flags.writeable = False
    return x


def _atten(y, x): return _rms_ratio_db(y[len(x) // 2:], x[len(x) // 2:])


def _prog_standin_db(depth_db, ratio=2.0):
    x = _prog_signal()
    return _atten(st.expand(x, SR, PROG_T0, depth_db, ratio), x)


def _prog_measure(runner, host, plugin, workdir, idx, maps):
    x = np.array(_prog_signal()); att = []
    for r in PROG_RANGES:
        v = _prog_values(PROG_T0, 2.0, r, maps['style_value'])
        y, _ = _render(runner, host, plugin, workdir, x, [(idx[k], v[k]) for k in _PROG])
        att.append(_atten(y, x))
    return {'range_db': list(PROG_RANGES), 'atten_db': att, 'standin_atten_db': _prog_standin_db(-6)}


def _prog_problem(resp):
    a = resp.get('atten_db') or []
    if not _monotonic(a, up=False, slack=0.5):
        return f'Pro-G: attenuation does not follow Range ({np.round(a, 1).tolist()})'
    want = _prog_standin_db(-6)
    if not (min(a) - PROG_TOLERANCE_DB <= want <= max(a) + PROG_TOLERANCE_DB):
        return f'Pro-G: stand-in attenuation {want:.1f} dB out of reach'
    return None


def _prog_settings(action, calibration):
    resp, ratio = calibration['response'], float(action.get('ratio', 2.0))
    target = _prog_standin_db(float(action.get('depth_db', -6)), ratio)
    rng = _match([0.0] + list(resp['range_db']), [0.0] + list(resp['atten_db']), target)
    v = _prog_values(_need_threshold(action), ratio, rng, calibration['maps']['style_value'])
    return _sets(calibration['parameters'], {_PROG[k]: val for k, val in v.items()})


PROG_RECIPE = Recipe('FabFilter Pro-G', dict(_PROG), _probe_with(_PROG, _prog_build),
                     _response_with(_prog_measure, _prog_problem), _passes_with(_prog_problem), _prog_settings,
                      version='prog-v1')


# ---- Pro-DS (lead-vocal de-ess only) ------------------------------------------
# 'Band Processing' is not automatable in Pro-DS (host refuses to set it): it stays at the
# plugin default ('Wide Band') and is therefore not a required parameter here.
_PRODS = {'mode': 'Mode', 'threshold': 'Threshold', 'range': 'Range', 'hpf': 'High-Pass Frequency'}
PRODS_THRESHOLD = ((0.1, -72.0), (0.2, -48.0), (1.0, 0.0))
PRODS_T0, PRODS_RANGES, PRODS_REF, PRODS_TOLERANCE_DB = -40.0, (1.0, 3.0, 6.0), (7000, -3.0, 2.0), 0.5


def prods_threshold_normalized(db): return _norm(PRODS_THRESHOLD, db)
def prods_hpf_normalized(hz): return _clip(math.log10(hz / 2000.0))
def bell_lower_edge_hz(hz, q): return hz * (math.sqrt(1 + 1 / (4 * q * q)) - 1 / (2 * q))


@functools.lru_cache(maxsize=1)
def _ds_signal():
    """1.5 s of seeded pink noise, high-passed at 5 kHz, in 200 ms bursts, -18 dBFS RMS."""
    n = int(1.5 * SR)
    F = np.fft.rfft(np.random.default_rng(7).standard_normal(n))
    f = np.fft.rfftfreq(n, 1 / SR); F[0] = 0; F[1:] /= np.sqrt(f[1:])
    s = signal.sosfilt(signal.butter(4, 5000, 'high', fs=SR, output='sos'), np.fft.irfft(F, n))
    on, mask, B, G = np.zeros(n), np.zeros(n, bool), int(0.2 * SR), int(0.1 * SR)
    for i in range(0, n - B, B + G):
        on[i:i + B] = 1; mask[i + int(0.05 * SR):i + B] = True
    s = s * on; s *= 10 ** (-18 / 20) / np.sqrt(np.mean(s[on > 0] ** 2))
    x = np.stack([s, s], 1); x.flags.writeable = False; mask.flags.writeable = False
    return x, mask


def _reduction(y):
    x, m = _ds_signal()
    return _rms_ratio_db(y[m], x[m])


def _rbj_bell(x, hz, gain_db, q):
    A, w0 = 10 ** (gain_db / 40), 2 * np.pi * hz / SR
    al = np.sin(w0) / (2 * q)
    return signal.lfilter([1 + al * A, -2 * np.cos(w0), 1 - al * A],
                          [1 + al / A, -2 * np.cos(w0), 1 - al / A], x, axis=0)


def prods_reference_db(hz, range_db, q):
    """Reduction of the burst signal by the Pro-Q 4 de-harsh band at full depth (RBJ bell)."""
    return _reduction(_rbj_bell(_ds_signal()[0], float(hz), -abs(float(range_db)), float(q)))


def _prods_values(thr, range_db, hz, q):
    return {'mode': 0.0, 'threshold': prods_threshold_normalized(thr), 'range': _clip(range_db / 24.0),
            'hpf': prods_hpf_normalized(bell_lower_edge_hz(hz, q))}


def _prods_build(runner, host, plugin, workdir, idx):
    hz, _, q = PRODS_REF
    vals = _prods_values(PRODS_T0, 6.0, hz, q)
    want = {'mode': ('Single Vocal', 'text'), 'threshold': (PRODS_T0, 'db'), 'range': (6.0, 'db'),
            'hpf': (bell_lower_edge_hz(hz, q), 'hz')}
    cases, err = _verified(runner, host, plugin, workdir, [
        {'index': idx[k], 'value': vals[k], 'want': w, 'kind': kd} for k, (w, kd) in want.items()])
    return {'ok': err is None, 'error': err, 'cases': cases}


def _prods_measure(runner, host, plugin, workdir, idx, maps):
    x = np.array(_ds_signal()[0]); red = []
    hz, rng, q = PRODS_REF
    for r in PRODS_RANGES:
        v = _prods_values(PRODS_T0, r, hz, q)
        y, _ = _render(runner, host, plugin, workdir, x, [(idx[k], v[k]) for k in _PRODS])
        red.append(_reduction(y))
    return {'range_db': list(PRODS_RANGES), 'reduction_db': red, 'reference_db': prods_reference_db(hz, rng, q)}


def _prods_problem(resp):
    red = resp.get('reduction_db') or []
    if not _monotonic(red, up=False, slack=0.25):
        return f'Pro-DS: reduction does not follow Range ({np.round(red, 2).tolist()})'
    want = prods_reference_db(*PRODS_REF)
    if not (min(red) - PRODS_TOLERANCE_DB <= want <= max(red) + PRODS_TOLERANCE_DB):
        return f'Pro-DS: Pro-Q 4 de-ess reduction {want:.2f} dB out of reach'
    return None


def _prods_settings(action, calibration):
    resp, hz, q = calibration['response'], float(action['hz']), float(action.get('q', 2))
    target = prods_reference_db(hz, action['range_db'], q)
    rng = _match([0.0] + list(resp['range_db']), [0.0] + list(resp['reduction_db']), target)
    # R36: Pro-DS's Single Vocal detector differs from the Pro-Q band's; only a matched offset
    # may carry the band threshold over. Without one, fail closed (the slot uses the stand-in).
    off = resp.get('threshold_offset_db')
    if not isinstance(off, (int, float)) or not math.isfinite(off):
        raise ValueError('Pro-DS threshold is not matched to the Pro-Q 4 band yet')
    v = _prods_values(_need_threshold(action) + float(off), rng, hz, q)
    return _sets(calibration['parameters'], {_PRODS[k]: val for k, val in v.items()})


PRODS_RECIPE = Recipe('FabFilter Pro-DS', dict(_PRODS), _probe_with(_PRODS, _prods_build),
                      _response_with(_prods_measure, _prods_problem), _passes_with(_prods_problem), _prods_settings,
                      version='prods-v1')

ALL_RECIPES = [PROQ4_RECIPE, SATURN2_RECIPE, PROC3_RECIPE, PRODS_RECIPE, PROG_RECIPE]
