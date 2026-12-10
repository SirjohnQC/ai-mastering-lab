"""Render the pre-master fixes: each action goes through a slot, real plugin or stand-in.

A slot uses the owner's real plugin (through the JUCE host) only when its calibration is
ready and current; otherwise, or when the real render fails, a numpy stand-in prints the
same move and is labelled as a stand-in. Routing is by ACTION, never by candidate['plugin'].

Fail closed: the source is only read; every print keeps the source frames, sample rate and
channels exactly or raises. A failing fix falls back: real plugin -> stand-in -> fix skipped
(recorded in `failed`). A stand-in that changes the audio's timing raises for the whole stem,
and render_all then leaves that stem untouched.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import subprocess
import tempfile
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy import signal

from . import calibration_recipes as cr
from . import premaster_standins as st
from . import proq4
from .host import HostStopped, run_host
from .plugin_calibration import _INVENTORY, _default_host, _load, _resolve_path
from .premaster_measure import band_threshold_db
from .premaster_rules import RULES_VERSION, apply_strength

RENDER_VERSION = 'premaster-render-v2'
CHAIN_ORDER = ('declick', 'level', 'cut', 'notch', 'deharsh', 'tone', 'expand', 'compress', 'saturation', 'width')
EQ_FAMILIES = ('cut', 'notch', 'deharsh', 'tone')
FAMILY = {'level': 'level', 'low_cut': 'cut', 'high_cut': 'cut', 'notch': 'notch',
          'notch_dynamic': 'notch', 'deharsh_dynamic': 'deharsh', 'bell': 'tone', 'high_shelf': 'tone',
          'expand': 'expand', 'compress': 'compress', 'saturation': 'saturation', 'width': 'width',
          'declick': 'declick'}

PRO_Q, SATURN, PRO_C, PRO_G, PRO_DS = ('FabFilter Pro-Q 4', 'FabFilter Saturn 2', 'FabFilter Pro-C 3',
                                       'FabFilter Pro-G', 'FabFilter Pro-DS')
WIDTH_FOR = 'Nectar 4 Dimension'      # always a stand-in this release
GAIN = 'gain'                          # level/mute: plain gain, imitates no plugin
DYN_OFFSET_DB = {'notch_dynamic': -3.0, 'deharsh_dynamic': -2.0}
VOCAL_ROLES = ('lead_vocal', 'backing_vocal')
PRODS_MIN_HZ = 6000
# Per host render (ruling R37). A plugin that hangs (licence pop-up, crash dialog) costs this
# once per run: after its first timeout the rest of the run uses its stand-in.
HOST_TIMEOUT_S = 180
# Pro-C 3, Pro-G and Pro-DS declare a 64-sample tail. A tail this short is trimmed (as the
# calibration renders do); anything longer (reverb, delay) fails the real render.
MAX_TAIL_S = 0.01
# compress/expand thresholds: stem level + threshold_rel_db, kept inside the knob range
# Pro-C 3 and Pro-G share (-60..0 dB) so the stand-in and the plugin get the same value.
THRESHOLD_MIN_DB = -60.0
NO_ACTIVE_DB = -200.0          # reference_level_db returns -240 when nothing is above -40 dBFS
_RECIPE_VERSION = {r.plugin_name: r.version for r in cr.ALL_RECIPES}
_SAT_STYLES = ('tape', 'tube', 'softclip')
# Failures that may not happen next time (low memory, a file locked by a scanner or the DAW):
# a result carrying one is never cached (Task 8 principle, final review I3).
TRANSIENT_ERRORS = (MemoryError, OSError)


class PremasterStopped(RuntimeError):
    """The owner cancelled: the render stops between slots, or the host was killed."""


def _stopped(stop) -> bool:
    return stop is not None and stop.is_set()


# ---- decisions -> final fixes ---------------------------------------------------
def fixes_for(candidates, decisions) -> dict:
    """Hermes/rule decisions applied to candidates: {stem: [fix]} in candidate order.

    apply False (or no decision) drops the candidate; strength scales it (apply_strength);
    a decision's `params` override wins. For `level` the override is the explicit answer
    (mute / -6 / -12) and replaces the params whole, unscaled.
    """
    out: dict = {}
    for c in candidates:
        d = (decisions or {}).get(c['id'])
        if not isinstance(d, dict) or d.get('apply') is not True:
            continue
        f = apply_strength(c, float(d.get('strength', 1.0)))
        override = d.get('params')
        if override:
            f['params'] = (copy.deepcopy(override) if f['action'] == 'level'
                           else {**f['params'], **copy.deepcopy(override)})
        if d.get('reason'):
            f['decision_reason'] = d['reason']
        out.setdefault(c['stem'], []).append(f)
    return out


# ---- calibration lookups ----------------------------------------------------------
def _ready(cal, name) -> bool:
    e = (cal or {}).get(name)
    if not isinstance(e, dict) or e.get('status') != 'ready':
        return False
    want = _RECIPE_VERSION.get(name)
    return want is None or e.get('version', '') == want


def prods_matched(cal) -> bool:
    """Pro-DS is used for the vocal de-ess only once it passed calibration AND carries a
    threshold matched to the Pro-Q 4 band (R36); until then the Pro-Q 4 dynamic band does it."""
    if not _ready(cal, PRO_DS):
        return False
    off = ((cal or {}).get(PRO_DS, {}).get('response') or {}).get('threshold_offset_db')
    return isinstance(off, (int, float)) and math.isfinite(off)


_inventory_names = None


def _in_inventory(name) -> bool:
    global _inventory_names
    if _inventory_names is None:
        try:
            plugins = json.loads(_INVENTORY.read_text(encoding='utf-8')).get('plugins', [])
            _inventory_names = {p.get('name') for p in plugins}
        except (OSError, ValueError):
            _inventory_names = set()
    return name in _inventory_names


def _plugin_path(cal, name) -> str:
    if not _in_inventory(name):
        raise ValueError(f'{name} is not in the plugin inventory')
    path = ((cal.get(name) or {}).get('identity') or {}).get('path') or _resolve_path(name)
    if not path:
        raise ValueError(f'{name} was not found on this computer')
    return str(path)


# ---- stand-in EQ (RBJ biquads), used when Pro-Q 4 / Pro-DS can't render ----------
_SLOPE_ORDER = {6: 1, 12: 2, 18: 3, 24: 4, 36: 6, 48: 8}


def _rbj(kind, hz, gain_db, q, sr):
    A, w0 = 10 ** (gain_db / 40), 2 * math.pi * hz / sr
    cw, sw = math.cos(w0), math.sin(w0)
    al = sw / (2 * q)
    if kind == 'peak':
        b, a = [1 + al * A, -2 * cw, 1 - al * A], [1 + al / A, -2 * cw, 1 - al / A]
    elif kind == 'highshelf':          # shelf slope S = 1
        al, sA = sw / 2 * math.sqrt(2), math.sqrt(A)
        b = [A * ((A + 1) + (A - 1) * cw + 2 * sA * al), -2 * A * ((A - 1) + (A + 1) * cw),
             A * ((A + 1) + (A - 1) * cw - 2 * sA * al)]
        a = [(A + 1) - (A - 1) * cw + 2 * sA * al, 2 * ((A - 1) - (A + 1) * cw),
             (A + 1) - (A - 1) * cw - 2 * sA * al]
    else:                              # band-pass, 0 dB peak
        b, a = [al, 0.0, -al], [1 + al, -2 * cw, 1 - al]
    return np.asarray(b) / a[0], np.asarray(a) / a[0]


def _dynamic_bell(y, sr, hz, range_db, q, threshold_db):
    """Cut the band only while it is above threshold (2:1), never deeper than range_db."""
    b, a = _rbj('band', hz, 0.0, q, sr)
    bp = signal.lfilter(b, a, y, axis=0)
    env_db = 20 * np.log10(st.envelope(bp, sr, 5, 80) + 1e-9)
    g_db = np.clip((threshold_db - env_db) * 0.5, -abs(range_db), 0.0)
    return y + (10 ** (g_db / 20) - 1)[:, None] * bp


def eq_standin(y, sr, bands):
    y = np.array(y, dtype='float64')
    for f in bands:
        act, p = f['action'], f['params']
        hz = min(float(p['hz']), 0.45 * sr)
        if act in ('low_cut', 'high_cut'):
            order = _SLOPE_ORDER[int(p.get('slope', 12))]
            sos = signal.butter(order, hz, 'highpass' if act == 'low_cut' else 'lowpass', fs=sr, output='sos')
            y = signal.sosfilt(sos, y, axis=0)
        elif act in ('bell', 'notch'):
            b, a = _rbj('peak', hz, float(p['gain_db']), float(p.get('q') or 1.0), sr)
            y = signal.lfilter(b, a, y, axis=0)
        elif act == 'high_shelf':
            b, a = _rbj('highshelf', hz, float(p['gain_db']), 0.7, sr)
            y = signal.lfilter(b, a, y, axis=0)
        elif act in DYN_OFFSET_DB:
            y = _dynamic_bell(y, sr, hz, float(p['range_db']), float(p.get('q') or 1.0), float(p['threshold_db']))
        else:
            raise ValueError(f'Unknown EQ action {act!r}')
    return y


# ---- real renders through the host ------------------------------------------------
class _Ctx:
    def __init__(self, cal, runner, host, sr, workdir, stop=None, timed_out=None):
        self.cal, self.runner, self.host, self.sr, self.workdir = cal, runner, host, sr, Path(workdir)
        self.stop = stop
        self.timed_out = timed_out if timed_out is not None else set()

    def render(self, name, y, sets):
        """One host render of y through plugin `name`; returns (audio, readback list)."""
        if y.shape[1] > 2:
            raise ValueError('the host renders stereo only')
        feed = np.repeat(y, 2, axis=1) if y.shape[1] == 1 else y
        tag = uuid.uuid4().hex[:10]
        src, dst = self.workdir / f'{tag}_in.wav', self.workdir / f'{tag}_out.wav'
        try:
            sf.write(str(src), feed, self.sr, subtype='FLOAT')
            extra = {'stop': self.stop} if self.stop is not None else {}
            try:
                res = self.runner(self.host, 'render', plugin=_plugin_path(self.cal, name), input_file=src,
                                  output_file=dst, parameter_changes=[(int(i), float(v)) for i, v in sets],
                                  timeout=HOST_TIMEOUT_S, **extra)
            except HostStopped as exc:
                raise PremasterStopped('cancelled') from exc
            except subprocess.TimeoutExpired:
                self.timed_out.add(name)        # R37: the rest of the run uses its stand-in
                raise
            tail = int(res.get('tail_samples') or 0)
            if tail < 0 or tail > MAX_TAIL_S * self.sr:
                raise ValueError(f'{name} declared a tail of {tail} samples')
            out, osr = sf.read(str(dst), dtype='float64', always_2d=True)
            want = (feed.shape[0] + tail, feed.shape[1])
            if int(osr) != self.sr or out.shape != want:
                raise ValueError(f'{name} changed frames/rate/channels: {out.shape} at {osr} Hz, '
                                 f'wanted {want} at {self.sr} Hz')
            out = out[:feed.shape[0]]
            if not np.all(np.isfinite(out)):
                raise ValueError(f'{name} produced non-finite samples')
            readback = [{'index': int(c['index']), 'text': c.get('display_text') or c.get('text') or ''}
                        for c in res.get('parameter_changes') or []]
            missing = sorted({int(i) for i, _ in sets} - {r['index'] for r in readback})
            if missing:
                raise ValueError(f'{name}: no readback for parameters {missing}')
        finally:
            src.unlink(missing_ok=True); dst.unlink(missing_ok=True)
        if y.shape[1] == 1:
            out = out.mean(axis=1, keepdims=True)
        return out, readback


def _proq_real(ctx, y, fixes):
    inspect = ctx.cal[PRO_Q].get('inspect') or {}
    changes, expected = proq4.band_changes(inspect, fixes)
    out, readback = ctx.render(PRO_Q, y, changes)
    proq4.verify_readback(expected, [{'index': r['index'], 'text': r['text']} for r in readback])
    by_band = []
    for n in range(1, len(fixes) + 1):
        idx = {int(p['index']) for p in inspect.get('parameters', [])
               if str(p.get('name', '')).startswith(f'Band {n} ')}
        by_band.append([r for r in readback if r['index'] in idx])
    return out, by_band


def _recipe_real(recipe):
    def real(ctx, y, fixes):
        (f,) = fixes
        sets = recipe.settings_for(copy.deepcopy(f['params']), ctx.cal[recipe.plugin_name])
        out, readback = ctx.render(recipe.plugin_name, y, sets)
        return out, [readback]
    return real


def _sat_standin(y, sr, fixes):
    (f,) = fixes
    p = f['params']
    if p.get('style') not in _SAT_STYLES:
        raise ValueError(f"Unknown saturation style {p.get('style')!r}")
    drive, mix = float(p['drive']), float(p['mix'])
    if p.get('band') == 'low':
        return st.saturate_low(y, sr, float(p.get('split_hz') or 200), p['style'], drive, mix)
    return st.saturate(y, sr, p['style'], drive, mix)


def _width_standin(y, sr, fixes):
    if y.shape[1] != 2:
        raise ValueError('width needs a stereo stem')
    return st.width(y, sr, float(fixes[0]['params']['blend']))


def _declick_standin(y, sr, fixes):
    spans = [s for f in fixes for s in f['params']['spans_s']]
    return st.declick(y, sr, spans)


def _level_standin(y, sr, fixes):
    p = fixes[0]['params']
    return st.level(y, gain_db=p.get('gain_db'), mute=bool(p.get('mute')))


def _compress_standin(y, sr, fixes):
    p = fixes[0]['params']
    return st.compress(y, sr, float(p['threshold_db']), float(p['ratio']))[0]


def _expand_standin(y, sr, fixes):
    p = fixes[0]['params']
    return st.expand(y, sr, float(p['threshold_db']), float(p.get('depth_db', -6)), float(p.get('ratio', 2.0)))


def _eq_slot_standin(y, sr, fixes):
    """Band by band: a band that raises is dropped (returned in `skipped`), the rest apply."""
    skipped = {}
    for f in fixes:
        try:
            z = eq_standin(y, sr, [f])
            if not np.all(np.isfinite(z)):
                raise ValueError('stand-in produced non-finite samples')
            y = z
        except Exception as exc:
            skipped[f['id']] = f'{type(exc).__name__}: {exc}'
    return y, skipped


def _validate_eq(f, cal):
    """Raise if this one EQ band can't be printed (missing/unsupported params)."""
    eq_standin(np.zeros((64, 1)), 48000, [f])
    inspect = (cal.get(PRO_Q) or {}).get('inspect')
    if inspect and _ready(cal, PRO_Q):
        proq4.band_changes(inspect, [f])


# slot kind -> (label plugin, real plugin or None, real fn, stand-in fn, standin_for)
_SLOTS = {
    'declick': ('none', None, None, _declick_standin, None),
    'level': (GAIN, None, None, _level_standin, None),
    'eq': (PRO_Q, PRO_Q, _proq_real, _eq_slot_standin, PRO_Q),
    'deess': (PRO_DS, PRO_DS, _recipe_real(cr.PRODS_RECIPE), _eq_slot_standin, PRO_DS),
    'expand': (PRO_G, PRO_G, _recipe_real(cr.PROG_RECIPE), _expand_standin, PRO_G),
    'compress': (PRO_C, PRO_C, _recipe_real(cr.PROC3_RECIPE), _compress_standin, PRO_C),
    'saturation': (SATURN, SATURN, _recipe_real(cr.SATURN2_RECIPE), _sat_standin, SATURN),
    'width': (WIDTH_FOR, None, None, _width_standin, WIDTH_FOR),
}


def _plan_slots(fixes, cal):
    """Chain order: declick, level, Pro-Q 4 (cut, notch, de-harsh, tone), Pro-DS, expand, compress,
    saturation, width. All EQ bands of a stem share one Pro-Q 4 instance."""
    by_family = {fam: [f for f in fixes if FAMILY[f['action']] == fam] for fam in CHAIN_ORDER}
    def to_prods(f):
        try:
            return f.get('role') in VOCAL_ROLES and float(f['params']['hz']) >= PRODS_MIN_HZ
        except (KeyError, TypeError, ValueError):
            return False
    deess = [f for f in by_family['deharsh'] if prods_matched(cal) and to_prods(f)]
    eq = [f for fam in EQ_FAMILIES for f in by_family[fam] if not any(f is d for d in deess)]
    slots = [('declick', [f]) for f in by_family['declick']]
    slots += [('level', [f]) for f in by_family['level']]
    if eq:
        slots.append(('eq', eq))
    slots += [('deess', [f]) for f in deess]
    for fam in ('expand', 'compress', 'saturation', 'width'):
        slots += [(fam, [f]) for f in by_family[fam]]
    return slots


def _same_shape(y, x, what):
    if y.shape != x.shape:
        raise ValueError(f'{what} changed frames/channels: {y.shape} instead of {x.shape}')


def _run_slot(ctx, kind, fixes, y):
    """Returns (audio, applied entries, failed entries). Stand-in timing change raises."""
    label, real_name, real, standin, standin_for = _SLOTS[kind]
    entry = lambda f: {'id': f['id'], 'action': f['action'], 'params': f['params'], 'plugin': label}
    why = None
    if real_name and _ready(ctx.cal, real_name) and real_name in ctx.timed_out:
        why = f'{real_name} timed out earlier in this run'      # R37: not tried again
    elif real_name and _ready(ctx.cal, real_name):
        try:
            out, readbacks = real(ctx, y, fixes)
            _same_shape(out, y, real_name)
            return out, [{**entry(f), 'real': True, 'readback': rb} for f, rb in zip(fixes, readbacks)], []
        except PremasterStopped:
            raise
        except Exception as exc:
            if _stopped(ctx.stop):
                raise PremasterStopped('cancelled') from exc
            why = f'{type(exc).__name__}: {exc}'
    transient = False

    def failure(f, bad):
        e = {'id': f['id'], 'reason': f'{why}; then stand-in: {bad}' if why else bad}
        if why:
            e['fallback_reason'] = why          # a real render was tried: not cached (render_all)
        if transient:
            e['transient'] = True               # may work next time: not cached
        return e

    skipped = {}
    try:
        out = standin(y, ctx.sr, fixes)
        if isinstance(out, tuple):
            out, skipped = out
        out = np.asarray(out, dtype='float64')
        bad = None if np.all(np.isfinite(out)) else 'stand-in produced non-finite samples'
    except Exception as exc:
        out, bad = None, f'{type(exc).__name__}: {exc}'
        transient = isinstance(exc, TRANSIENT_ERRORS)
    if bad:
        return y, [], [failure(f, bad) for f in fixes]
    _same_shape(out, y, f'stand-in for {label}')          # fail closed: raises for the stem
    extra = {'standin_for': standin_for} if standin_for else {}
    if why:
        extra['fallback_reason'] = why
    return (out, [{**entry(f), 'real': False, **extra} for f in fixes if f['id'] not in skipped],
            [failure(f, skipped[f['id']]) for f in fixes if f['id'] in skipped])


def render_stem(source, out, fixes, *, root, runner=run_host, host=None, calibration=None, stop=None,
                timed_out=None) -> dict:
    """Print one stem through its fixes. Returns {'out', 'applied', 'failed'}; raises if the
    print would not keep the source's frames, sample rate and channels, and PremasterStopped
    when `stop` is set (checked between slots; a running host is killed). `timed_out` is the
    run's set of plugins that already timed out: they go straight to their stand-in."""
    source, out = Path(source).resolve(), Path(out).resolve()
    if out == source:
        raise ValueError('The pre-master print must not overwrite its source')
    cal = calibration if calibration is not None else _load(root)
    host = str(Path(host).resolve()) if host else _default_host(root)
    info = sf.info(str(source))
    x, sr = sf.read(str(source), dtype='float64', always_2d=True)
    applied, failed, ready_fixes = [], [], []
    ref = None
    for f in copy.deepcopy(list(fixes)):
        try:
            if f.get('action') not in FAMILY:
                raise ValueError(f"Unknown action {f.get('action')!r}")
            p = f['params'] = dict(f.get('params') or {})
            if f['action'] in DYN_OFFSET_DB and p.get('threshold_db') is None:
                p['threshold_db'] = band_threshold_db(source, p['hz'], DYN_OFFSET_DB[f['action']])
            if f['action'] in ('compress', 'expand') and p.get('threshold_db') is None:
                if ref is None:
                    ref = st.reference_level_db(x)
                if ref <= NO_ACTIVE_DB:
                    raise ValueError('stem never rises above -40 dBFS; no level to set a threshold from')
                p['threshold_db'] = min(max(ref + float(p['threshold_rel_db']), THRESHOLD_MIN_DB), 0.0)
            if FAMILY[f['action']] in EQ_FAMILIES:
                _validate_eq(f, cal)
            ready_fixes.append(f)
        except Exception as exc:
            failed.append({'id': f.get('id'), 'reason': f'{type(exc).__name__}: {exc}'})
    y = x
    with tempfile.TemporaryDirectory(prefix='premaster_', ignore_cleanup_errors=True) as wd:
        ctx = _Ctx(cal, runner, host, int(sr), wd, stop=stop, timed_out=timed_out)
        for kind, group in _plan_slots(ready_fixes, cal):
            if _stopped(stop):
                raise PremasterStopped('cancelled')
            y, ok, bad = _run_slot(ctx, kind, group, y)
            applied += ok; failed += bad
    if _stopped(stop):
        raise PremasterStopped('cancelled')
    _same_shape(y, x, 'pre-master chain')
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(f'.{out.stem}.{uuid.uuid4().hex[:8]}.partial.wav')
    try:
        sf.write(str(partial), y, int(sr), subtype='FLOAT')
        got = sf.info(str(partial))
        if (got.frames, got.samplerate, got.channels) != (info.frames, info.samplerate, info.channels):
            raise ValueError('Pre-master print has changed audio timing or channels.')
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
    return {'out': str(out), 'applied': applied, 'failed': failed}


# ---- whole song: parallel, cached ---------------------------------------------------
def _cache_key(source: Path, fixes, cal) -> str:
    stat = source.stat()
    ident = {
        'source': str(source), 'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns,
        'fixes': [{k: f.get(k) for k in ('id', 'action', 'role', 'params')} for f in fixes],
        'calibration': {name: {k: e.get(k) for k in ('status', 'version', 'identity')}
                        for name, e in sorted((cal or {}).items()) if isinstance(e, dict)},
        'rules': RULES_VERSION, 'render': RENDER_VERSION,
    }
    raw = json.dumps(ident, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:16]


def _sidecar(out: Path) -> Path:
    return out.with_suffix('.json')


def _read_cached(out: Path):
    if not out.is_file():
        return None
    try:
        data = json.loads(_sidecar(out).read_text(encoding='utf-8'))
        if isinstance(data, dict) and isinstance(data.get('applied'), list) and isinstance(data.get('failed'), list):
            return {'applied': data['applied'], 'failed': data['failed']}
    except (OSError, ValueError):
        pass
    return None


def _write_sidecar(out: Path, result: dict) -> None:
    target = _sidecar(out)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=target.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump({'applied': result['applied'], 'failed': result['failed']}, fh, indent=1)
        os.replace(tmp, target)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def _untouched(source, reason, fixes=(), *, transient=False):
    extra = {'transient': True} if transient else {}
    return {'out': str(source), 'applied': [],
            'failed': [{'id': f.get('id'), 'reason': reason, **extra} for f in fixes],
            'untouched': True, 'reason': reason, 'cached': False, **extra}


def uncacheable(entries) -> bool:
    """True when an applied/failed entry says the result may differ next time: a real plugin
    fell back, or a transient error (memory, locked file) or an exception left a stem untouched."""
    return any(isinstance(e, dict) and ('fallback_reason' in e or e.get('transient')) for e in entries)


def render_all(stems: dict, plan: dict, out_dir, *, workers=4, root, calibration=None, stop=None,
               timed_out=None, **kw) -> dict:
    """Render every stem's print in parallel; {stem: result}. A stem that can't be printed
    safely is reported `untouched` with its source as `out`; it never fails the song. Once
    `stop` is set, queued and running stems come back untouched with reason 'cancelled'.
    Pass the same `timed_out` set to every call of one run (ruling R37)."""
    timed_out = timed_out if timed_out is not None else set()
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cal = calibration if calibration is not None else _load(root)
    results, jobs = {}, {}
    for index, (name, src) in enumerate(stems.items()):
        src = Path(src).resolve()
        fixes = list((plan or {}).get(name) or [])
        if not fixes:
            results[name] = _untouched(src, 'no fixes')
            continue
        try:
            jobs[name] = (src, out_dir / f'stem-{index}-{_cache_key(src, fixes, cal)}.wav', fixes)
        except Exception as exc:
            results[name] = _untouched(src, f'{type(exc).__name__}: {exc}', fixes, transient=True)

    def one(name):
        src, out, fixes = jobs[name]
        if _stopped(stop):
            return _untouched(src, 'cancelled', fixes, transient=True)
        hit = _read_cached(out)
        if hit is not None:
            return {'out': str(out), **hit, 'cached': True}
        try:
            res = render_stem(src, out, fixes, root=root, calibration=cal, stop=stop, timed_out=timed_out, **kw)
        except PremasterStopped:
            return _untouched(src, 'cancelled', fixes, transient=True)
        except Exception as exc:
            # Any stem-level exception: the stem stays untouched this time only (I3).
            return _untouched(src, f'{type(exc).__name__}: {exc}', fixes, transient=True)
        # A real plugin that failed this time (timeout, crash, licence dialog) or a transient
        # stand-in error may work next time: no sidecar, so the next run renders again.
        if not uncacheable(res['applied'] + res['failed']):
            try:
                _write_sidecar(out, res)
            except Exception:
                pass    # no sidecar: the print is simply rendered again next time
        return {**res, 'cached': False}

    if jobs:
        with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
            for name, res in zip(list(jobs), pool.map(one, list(jobs))):
                results[name] = res
    return {name: results[name] for name in stems}
