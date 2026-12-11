"""AI pre-master orchestrator: roles -> measure -> rule candidates -> Hermes decides -> render
prints -> judge per stem and per mix -> loudness-matched Before/After.

Fail closed: any error returns no prints and mode 'none'; a pre-master failure never fails
the song. Sources are only read; prints and the Before/After wavs live under
<target_dir>/premaster/.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

from . import artifact_sweep, repair_markers
from .premaster_hermes import decide
from .premaster_judge import JUDGE_VERSION, judge_mix, judge_stem, mono_fold_loss, stem_thresholds
from .premaster_measure import measure_song, measure_stem, probe
from .premaster_render import (FAMILY, PRO_C, PRO_DS, PRO_G, PRO_Q, PRODS_MIN_HZ, SATURN, VOCAL_ROLES,
                               fixes_for, render_all, uncacheable)
from .premaster_roles import group_of_role, role_of
from .premaster_rules import (EQ_MAX_BANDS, RULES_VERSION, candidates_for, eq_band_count,
                              fixes_for_findings, open_questions, same_pitch, sweep_fix_action)

SAFE_FAMILIES = ('cut', 'notch', 'deharsh', 'declick')
CALIBRATED_PLUGINS = (PRO_Q, SATURN, PRO_C, PRO_DS, PRO_G)
MATCH_PEAK_DBFS = -1.0          # Before/After: both stay at or below this sample peak
MATCH_MAX_LUFS = -14.0          # ... and never louder than this (as the spike)


# ---- signature (shared by the report and can_reuse_master) ------------------------------
def _stem_sources(folder) -> str:
    from .album_stem_pipeline import source_signature
    try:
        return source_signature(folder, 'stems')
    except (ValueError, OSError):
        return 'none'


def _host_identity(root):
    """The plugin host exe as path, size and mtime: a rebuilt host means a new pre-master (M5)."""
    from .plugin_calibration import _default_host
    try:
        path = Path(_default_host(root))
        st = path.stat()
        return [str(path).casefold(), st.st_size, st.st_mtime_ns]
    except (OSError, ValueError):
        return 'missing'


def _settings_identity(root):
    """Hash of the effective learning settings (the mix judge's margins). Read only: a missing
    file means the defaults, so the file the first run writes keeps the same identity."""
    from .learning_simulate import DEFAULT_SETTINGS, settings_path
    settings = DEFAULT_SETTINGS
    if settings_path(root).exists():
        settings = _load_settings(root)
    raw = json.dumps(settings, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:16]


def _signature(folder, root, hermes) -> str:
    from .plugin_calibration import status_for
    cal = {}
    for name in CALIBRATED_PLUGINS:
        e = status_for(root, name)
        cal[name] = None if e is None else {k: e.get(k) for k in ('identity', 'version', 'status')}
    from . import premaster_render
    ident = {'rules': RULES_VERSION, 'judge': JUDGE_VERSION, 'calibration': cal,
             'render': premaster_render.RENDER_VERSION, 'host': _host_identity(root),
             'settings': _settings_identity(root),
             'stems': _stem_sources(folder), 'hermes': bool(hermes)}
    raw = json.dumps(ident, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:16]


def signature_for(folder: Path, root: Path, *, hermes: bool = True) -> str:
    """The report's `signature`, computed without running anything (for can_reuse_master)."""
    return _signature(Path(folder).resolve(), root, hermes)


# ---- helpers ------------------------------------------------------------------------------
class _Stopped(RuntimeError):
    pass


def _check_stop(stop):
    if stop is not None and stop.is_set():
        raise _Stopped('cancelled')


def _say(progress, text):
    if progress:
        try:
            progress(text)
        except Exception:
            pass


def _stem_names(tracks) -> list:
    names, seen = [], set()
    for i, t in enumerate(tracks):
        n = Path(str(t['file'])).stem
        if n in seen:
            n = f'{n} ({i})'
        seen.add(n)
        names.append(n)
    return names


def _is_owner(name, path, owner) -> bool:
    if not owner:
        return False
    """owner_saturation may hold stem names or source paths (stem_saturation keys)."""
    keys = {str(k) for k in owner}
    if name in keys:
        return True
    target = str(Path(path).resolve()).casefold()
    return any(str(Path(k).resolve()).casefold() == target for k in keys)


def _load_settings(root) -> dict:
    from .learning_simulate import DEFAULT_SETTINGS, load_settings
    try:
        return load_settings(root)
    except (ValueError, OSError):
        return copy.deepcopy(DEFAULT_SETTINGS)


def _drop_fixes(plan, dropped):
    """dropped: {stem: [judge drop entry]}. An entry with an 'id' (a notch, R34) removes that
    fix only; one without removes its whole family."""
    out = {}
    for s, fs in plan.items():
        entries = dropped.get(s) or []
        ids = {d['id'] for d in entries if d.get('id')}
        fams = {d['family'] for d in entries if not d.get('id')}
        out[s] = [f for f in fs if f.get('id') not in ids and f['family'] not in fams]
    return out


def _safe(plan):
    return {s: [f for f in fs if f['family'] in SAFE_FAMILIES] for s, fs in plan.items()}


def _printed(res) -> bool:
    return bool(res) and not res.get('untouched') and bool(res.get('applied'))


def _parts(config, names, sources, prints):
    """(vocal, rest, rate) summed from the files the mix uses, with each track's gain and pan.

    None when there is no vocal, or when the stems' sample rates differ (no honest sum then;
    the mixer refuses that folder anyway). Mono stems go through the mixer's own _stereo."""
    from .stem_mixer import _stereo
    vocal = rest = None
    rate = None
    for t, name in zip(config['tracks'], names):
        if t.get('mute'):
            continue
        x, sr = sf.read(str(prints.get(name) or sources[name]), dtype='float32', always_2d=True)
        if rate is not None and sr != rate:
            return None
        rate = rate or sr
        y = _stereo(x[:, :2], float(t.get('gain_db', 0)), float(t.get('pan', 0))).astype('float32')
        is_vocal = group_of_role(role_of(t)) == 'vocals'
        acc = vocal if is_vocal else rest
        if acc is None:
            acc = y
        else:
            n = max(len(acc), len(y))
            acc = np.pad(acc, ((0, n - len(acc)), (0, 0))) + np.pad(y, ((0, n - len(y)), (0, 0)))
        if is_vocal:
            vocal = acc
        else:
            rest = acc
    if vocal is None or rate is None:
        return None
    if rest is None:
        rest = np.zeros_like(vocal)
    n = max(len(vocal), len(rest))
    return (np.pad(vocal, ((0, n - len(vocal)), (0, 0))), np.pad(rest, ((0, n - len(rest)), (0, 0))), rate)


def _render_mix(fn, folder, config, names, prints, out):
    cfg = copy.deepcopy(config)
    prepared = {}
    for i, (t, name) in enumerate(zip(cfg['tracks'], names)):
        t['eq'] = False
        t['fx_chain'] = []
        if name in prints:
            prepared[str(i)] = prints[name]
            t['eq'] = True
    report = fn(folder, cfg, out, prepared=prepared) if prepared else fn(folder, cfg, out)
    if not Path(out).is_file():
        raise RuntimeError(f'mixer produced no {Path(out).name}')
    return report or {}


def write_matched(before_raw, after_raw, before_out, after_out) -> dict:
    """Loudness-match two mixes (pyloudnorm) to a common target, both <= -1 dBFS sample peak."""
    import pyloudnorm as pyln
    a, sr = sf.read(str(before_raw), dtype='float64', always_2d=True)
    b, sr_b = sf.read(str(after_raw), dtype='float64', always_2d=True)
    if sr != sr_b:
        raise ValueError('Before and After mixes have different sample rates')
    meter = pyln.Meter(sr)
    pk = lambda m: 20 * np.log10(max(float(np.abs(m).max()) if m.size else 0.0, 1e-12))
    la, lb = meter.integrated_loudness(a), meter.integrated_loudness(b)
    if not (np.isfinite(la) and np.isfinite(lb)):
        raise ValueError('Before/After mix is silent; nothing to loudness-match')
    target = min(MATCH_MAX_LUFS, la + (MATCH_PEAK_DBFS - pk(a)), lb + (MATCH_PEAK_DBFS - pk(b)))
    ga, gb = target - la, target - lb
    for x, g, out in ((a, ga, before_out), (b, gb, after_out)):
        partial = Path(out).with_name(Path(out).stem + '.partial.wav')
        try:
            sf.write(str(partial), x * 10 ** (g / 20), sr, subtype='PCM_24')
            partial.replace(out)
        finally:
            partial.unlink(missing_ok=True)
    return {'matched_lufs': round(float(target), 2), 'before_gain_db': round(float(ga), 2),
            'after_gain_db': round(float(gb), 2)}


def _fixes_index(plan):
    return {f['id']: f for fs in plan.values() for f in fs}


def _applied_entries(res, index):
    out = []
    for a in res.get('applied') or []:
        f = index.get(a.get('id'), {})
        out.append({**a, 'family': f.get('family'), 'role': f.get('role'),
                    'reason_en': f.get('why_en'), 'reason_fr': f.get('why_fr')})
    return out


def _is_deess(entry, *, prods_matched=False) -> bool:
    """A vocal de-ess that passed calibration actually ran (R36): the Pro-Q 4 band or its
    stand-in, or Pro-DS only when its threshold is matched. Drives the auto de-sizzle skip."""
    if entry.get('action') != 'deharsh_dynamic':
        return False
    if entry.get('plugin') == PRO_DS and entry.get('real'):
        return bool(prods_matched)
    if entry.get('plugin') == PRO_DS:
        return True
    try:
        return float((entry.get('params') or {}).get('hz')) >= PRODS_MIN_HZ
    except (TypeError, ValueError):
        return False


# ---- whole-run cache (ruling R28) ---------------------------------------------------------------
def _run_key(signature, config, owner_saturation, settings) -> str:
    """The signature plus what it leaves out but the run depends on: the track gains/pans/mutes,
    the owner's saturation choices (they remove candidates) and the mix-judge settings."""
    tracks = [{k: t.get(k) for k in ('file', 'category', 'gain_db', 'pan', 'mute')}
              for t in config['tracks']]
    ident = {'signature': signature, 'tracks': tracks,
             'owner_saturation': sorted(str(k) for k in (owner_saturation or ())),
             'settings': settings}
    raw = json.dumps(ident, sort_keys=True, ensure_ascii=False, default=str).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()[:16]


def _read_run(path: Path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        prepared, report = data['prepared'], data['report']
        files = list(prepared.values()) + [report.get('before_wav'), report.get('after_wav')]
        if not isinstance(prepared, dict) or not all(f and Path(f).is_file() for f in files):
            return None
        return prepared, report
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def _cacheable(report) -> bool:
    """Only a clean result: kept prints, no error, Hermes answered for every stem when it was on,
    no real plugin that fell back this time, and no stem left untouched by an exception or a
    transient error (each may work next time: Task 8 principle, final review I3)."""
    if report.get('error') or report.get('mode') not in ('full', 'safe_subset'):
        return False
    h = report.get('hermes') or {}
    if h.get('enabled') and h.get('mode') != 'hermes':
        return False
    for s in (report.get('stems') or {}).values():
        if s.get('transient') or uncacheable((s.get('applied') or []) + (s.get('failed') or [])):
            return False
    return True


def _write_run(path: Path, prepared, report) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump({'prepared': prepared, 'report': report}, fh, indent=1)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


KEEP_RUNS = 3      # this run and the two before it (an A/B/A switch is still a cache hit)
_PRUNABLE = ('before-*.wav', 'after-*.wav', 'stem-*.wav', 'stem-*.json', 'run-*.json')


def _prune(out_dir: Path, keep, sources, current_run=None) -> None:
    """M8: delete this song's old Before/After pairs, stale prints and run records. Keeps the
    current run, the KEEP_RUNS most recent run records and everything they point at, and every
    file in `keep`; only its own kinds of file in its own folder; never a source."""
    try:
        if current_run is not None and Path(current_run).is_file():
            os.utime(current_run)            # a reused run counts as the most recent
        runs = sorted(out_dir.glob('run-*.json'), key=lambda p: p.stat().st_mtime_ns, reverse=True)
        keep = {Path(k).resolve() for k in keep if k}
        for run in runs[:KEEP_RUNS]:
            keep.add(run.resolve())
            try:
                data = json.loads(run.read_text(encoding='utf-8'))
                rep = data.get('report') or {}
                for f in list((data.get('prepared') or {}).values()) + [rep.get('before_wav'), rep.get('after_wav')]:
                    if f:
                        keep.add(Path(f).resolve())
            except (OSError, ValueError, AttributeError):
                pass
        keep |= {p.with_suffix('.json') for p in keep if p.suffix == '.wav'}    # print sidecars
        never = {Path(s).resolve() for s in sources}
        for pattern in _PRUNABLE:
            for f in out_dir.glob(pattern):
                r = f.resolve()
                if r in keep or r in never or r.parent != out_dir.resolve():
                    continue
                try:
                    f.unlink()
                except OSError:
                    pass                      # in use (a player has it open): next run
    except OSError:
        pass


def _notch_freqs(applied_fixes) -> list:
    return list(dict.fromkeys(float(f['params']['hz']) for f in applied_fixes
                              if f.get('family') == 'notch'
                              and (f.get('params') or {}).get('hz') is not None))


def _probe_freqs(applied_fixes, after) -> list:
    hz = [float(f['params']['hz']) for f in applied_fixes
          if f.get('family') == 'notch' and (f.get('params') or {}).get('hz') is not None]
    hz += [float(h) for h, _ in after.get('resonances') or []]
    return list(dict.fromkeys(hz))


def _all_clicks(path, spectrum) -> list:
    """Every click, not only the shown ones (ruling R4): de-click spans and the judge need all."""
    x, sr = sf.read(str(path), dtype='float32', always_2d=True)
    return artifact_sweep.find_clicks(x, sr, {**(spectrum or {}), 'click_max_findings': ALL_CLICKS})


def _judge_print(res, before_measure, source, index, spectrum) -> dict:
    """judge_stem on one print: measure it, add the probes and clicks its fixes need."""
    after = measure_stem(res['out'])
    before = dict(before_measure)
    applied_fixes = [index[a['id']] for a in res['applied'] if a.get('id') in index]
    if any(f['family'] == 'width' for f in applied_fixes):
        before['mono_fold_loss_db'] = mono_fold_loss(source)
        after['mono_fold_loss_db'] = mono_fold_loss(res['out'])
    freqs = _probe_freqs(applied_fixes, after)
    if freqs:                       # R25/R26: ring level and prominence, source vs print
        before['probe'], after['probe'] = probe(source, freqs), probe(res['out'], freqs)
    notch_hz = _notch_freqs(applied_fixes)
    if notch_hz:                    # R33: each notch's job, at its centre on fine frames
        before['notch_probe'] = probe(source, notch_hz, fine=True)
        after['notch_probe'] = probe(res['out'], notch_hz, fine=True)
    declicks = [f for f in applied_fixes if f['family'] == 'declick']
    if declicks:
        after['clicks'] = _all_clicks(res['out'], spectrum)     # R5: never judged blind
        before['rms_dbfs'], after['rms_dbfs'] = _declick_levels(source, declicks)
    return judge_stem(before, after, applied_fixes)


def _declick_levels(source, declicks):
    """(source RMS, de-clicked source RMS) in dBFS, unrounded. The judge's level check is about
    the de-click alone: the print's level also moves with every other fix of its chain."""
    from .premaster_standins import declick
    x, sr = sf.read(str(source), dtype='float64', always_2d=True)
    y = declick(x, sr, [s for f in declicks for s in f['params']['spans_s']])
    rms = lambda z: float(20 * np.log10(max(float(np.sqrt((z.mean(axis=1) ** 2).mean())), 1e-12)))
    return rms(x), rms(y)


def _rerender(sources, plan, which, results, out_dir, render_kw, stop) -> set:
    """Render `which` stems again from `plan` and put the results in `results`. The full stem
    dict keeps each print's stem-<index> name; stems not re-planned come back 'no fixes' at no
    cost and are ignored here. Returns the files made."""
    again = render_all(sources, {n: plan[n] for n in which if n in plan}, out_dir, **render_kw)
    _check_stop(stop)
    for n in which:
        res = again.get(n) or {}
        results[n] = res if _printed(res) else {'out': str(sources[n]), 'applied': [],
                                               'failed': res.get('failed') or [], 'untouched': True,
                                               'reason': res.get('reason') or 'nothing left to apply',
                                               **({'transient': True} if res.get('transient') else {})}
    return {r.get('out') for r in again.values()}


# ---- the artifact sweep (v0.33.0) ------------------------------------------------------------
ALL_CLICKS = 1000
UNCAPPED = {'res_max_findings': 1000, 'click_max_findings': ALL_CLICKS}


def _digest(path) -> str:
    """A file's content hash: a re-rendered print with the same bytes is not swept again."""
    h = hashlib.blake2b(digest_size=16)
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


class _SweepError(Exception):
    pass

REGENERATE = {'fr': 'Régénère ce passage dans Suno.', 'en': 'Regenerate that bit in Suno.'}
STILL_THERE = {'fr': 'La correction n\'a pas suffi : régénère ce passage dans Suno.',
               'en': 'The fix was not enough: regenerate that bit in Suno.'}
REVERTED = {'fr': 'Ce stem reste tel quel (le pré-master y ajoutait un défaut) : régénère ce passage dans Suno.',
            'en': 'This stem is left untouched (the pre-master added a flaw to it): regenerate that bit in Suno.'}
NOT_KEPT = {'fr': 'Le pré-master n\'a pas été gardé pour cette chanson : régénère ce passage dans Suno.',
            'en': 'The pre-master was not kept for this song: regenerate that bit in Suno.'}


def _whistles_at(findings, hz) -> bool:
    """Whether the source whistles at this pitch at any time (R30)."""
    return any(f.get('code') == 'whistle' and f.get('freq_hz') is not None
               and same_pitch(f['freq_hz'], hz) for f in findings)


def _is_muted(res) -> bool:
    return _printed(res) and any(a.get('action') == 'level' and (a.get('params') or {}).get('mute')
                                 for a in res.get('applied') or [])


def _drop_reason(n, finding, drops):
    """The judge's reason for dropping the sweep fix this finding asked for, or None."""
    fam = FAMILY.get(sweep_fix_action(finding))
    hits = [d for d in drops if d.get('family') == fam
            and (not d.get('id') or str(d['id']).startswith(f'{n}:sweep_'))]
    if not hits:
        return None
    if finding.get('freq_hz') is not None and any(d.get('hz') is not None for d in hits):
        hz = float(finding['freq_hz'])
        hits.sort(key=lambda d: abs(float(d['hz']) - hz) if d.get('hz') is not None else float('inf'))
    return {'fr': hits[0].get('reason_fr'), 'en': hits[0].get('reason_en')}


def _sweep_only(drop, sweep_fixes) -> list:
    """The sweep pass may drop only the sweep's own fixes, never one pass 1 already kept. A
    family-wide drop (cut, declick) becomes one entry per sweep fix of that family, by id."""
    ids = {f['id'] for f in sweep_fixes}
    out = []
    for d in drop:
        if d.get('id'):
            if d['id'] in ids:
                out.append(d)
            continue
        out += [{**d, 'id': f['id']} for f in sweep_fixes if f['family'] == d.get('family')]
    return out


def _left(n, findings, drops, fallback) -> list:
    """Source findings still in the final output, each with what to do about it."""
    out = []
    for f in findings:
        g = dict(f)
        if sweep_fix_action(f) is None:
            g['suggestion'] = dict(REGENERATE)
        else:
            g['suggestion'] = _drop_reason(n, f, drops) or dict(fallback)
        out.append(g)
    return out


def _at(finding) -> str:
    from .spectrum_check import _clock
    times = finding.get('times') or []
    return _clock(times[0][0]) if times else 'all along'


def _sweep_markers(root, folder, artifacts, notes) -> None:
    """A `regenerate` repair marker per span of each left finding the toolkit can't fix.
    Never duplicates (same note and start); a failed write is a note, not a failed run."""
    new = []
    for n, a in artifacts.items():
        for f in a['left']:
            if sweep_fix_action(f) is not None:
                continue
            for s, e in f.get('times') or []:
                start = int(float(s) * 1000)
                new.append({'start_ms': start, 'end_ms': max(start + 1, int(np.ceil(float(e) * 1000))),
                            'action': 'regenerate', 'issue': 'digital_artifact',
                            'notes': f"found by the AI sweep: {n} {f['code']}"})
    if not new:
        return
    try:
        existing = repair_markers.read_markers(root, folder)
        seen = {(m['notes'], m['start_ms']) for m in existing}
        add = []
        for m in new:
            if (m['notes'], m['start_ms']) not in seen:
                seen.add((m['notes'], m['start_ms']))
                add.append(m)
        if add:
            repair_markers.write_markers(root, folder, existing + add)
    except Exception as exc:
        notes.append(f'repair markers not saved: {type(exc).__name__}: {exc}')


def _sweep_stems(names, sources, roles, measures, results, plan, index, settings, *, root, folder,
                 out_dir, render_kw, stop, progress, muted=frozenset()) -> dict:
    """Sweep each stem's source and current output for artifacts. Source findings still in the
    print get toolkit fixes (re-render once, judge, drop, re-render once); a stem whose print
    adds an artifact is left untouched; what no fix can reach becomes a `regenerate` marker.
    Stems the owner muted (`muted`, R31) are not swept and are not in the others' sum. A
    whistle is never 'added' unless the source whistles at that pitch somewhere (R30), and an
    added whistle never makes the stem play untouched: notching one whistle lets a weaker bin
    win the scanner's frame.
    Updates `results` and `index` in place. Returns {'artifacts', 'plan', 'made', 'judged',
    'reasons', 'source', 'notes'}."""
    spectrum = settings.get('spectrum') or {}
    uncapped = {**settings, 'spectrum': {**spectrum, **UNCAPPED}}
    art, src_found, labels, ctx, extras = {}, {}, {}, {}, {}
    made, judged, reasons, notes, drops = set(), {}, {}, [], {}
    swept, monos = {}, {}

    def sweep(n, path, full=False):
        """One uncapped sweep per file content (R22): the shown (capped) list is derived from
        it, and a file swept before is not swept again until its bytes change."""
        key = (n, str(path), _digest(path))
        if key not in swept:
            others, vocal = ctx[n]
            r = artifact_sweep.sweep_stem(path, uncapped, others=others, vocal=vocal)
            if r['error']:
                raise _SweepError(r['error'])
            swept[key] = r
        r = swept[key]
        return copy.deepcopy(r['findings']) if full else artifact_sweep.cap_findings(r, settings)

    def label(n):
        """label_findings on the shown (capped) findings, then checked against uncapped
        sweeps: a finding that only moved past the cap (another ring rose or fell) is
        neither 'added' nor 'fixed'."""
        res = results.get(n) or {}
        if not _printed(res):
            return {'fixed': [], 'source': list(src_found[n]), 'added': []}
        lab = artifact_sweep.label_findings(src_found[n], sweep(n, res['out']))
        if lab['added']:
            every = sweep(n, sources[n], True)
            lab['added'] = [f for f in artifact_sweep.label_findings(lab['added'], every)['fixed']
                            if f.get('code') != 'whistle' or _whistles_at(every, f['freq_hz'])]
        if lab['fixed']:
            check = artifact_sweep.label_findings(lab['fixed'], sweep(n, res['out'], True))
            lab['fixed'], lab['source'] = check['fixed'], lab['source'] + check['source']
        # No filter fills a hole: a print's filters only soften its edges past the R23 edge
        # check, so a source dropout is always left, never 'fixed'.
        holes = [f for f in lab['fixed'] if f.get('code') == 'dropout']
        if holes:
            lab['fixed'] = [f for f in lab['fixed'] if f.get('code') != 'dropout']
            lab['source'] = lab['source'] + holes
        return lab

    def full_clicks(n, f):
        if f.get('code') == 'click' and sweep_fix_action(f) == 'declick':
            every = [g for g in sweep(n, sources[n], True) if g.get('code') == 'click']
            if every:
                return {**f, 'times': every[0]['times']}
        return f

    def others_of(n, info):
        if not monos:               # every source read once per song, not once per stem (R22)
            monos.update(artifact_sweep.load_monos([sources[m] for m in names]))
        return artifact_sweep.mix_others([sources[m] for m in names if m != n and m not in muted],
                                         info.samplerate, info.frames, monos)

    for n in names:
        _check_stop(stop)
        a = art[n] = {'fixed': [], 'left': [], 'added': [], 'reverted': False, 'skipped': None, 'error': None}
        if n in muted:
            a['skipped'] = 'muted'
            continue
        if measures[n].get('silent'):
            a['skipped'] = 'silent'
            continue
        if _is_muted(results.get(n) or {}):
            a['skipped'] = 'muted'
            continue
        try:
            info = sf.info(str(sources[n]))
            ctx[n] = (others_of(n, info), roles[n] in VOCAL_ROLES)
            src_found[n] = sweep(n, sources[n])
            labels[n] = label(n)
            fx = fixes_for_findings(n, roles[n], [full_clicks(n, f) for f in labels[n]['source']],
                                    str(sources[n]), EQ_MAX_BANDS - eq_band_count(plan.get(n)))
        except _Stopped:
            raise
        except _SweepError as exc:
            a['error'] = str(exc)
            labels.pop(n, None)
            continue
        except (ValueError, OSError, RuntimeError) as exc:
            a['error'] = f'{type(exc).__name__}: {exc}'
            labels.pop(n, None)
            continue
        if fx:
            extras[n] = fx

    if extras:
        _say(progress, f'{folder.name}: pre-master, fixing what the sweep found in {len(extras)} stem(s)')
        for n, fx in extras.items():
            plan[n] = list(plan.get(n) or []) + fx
            index.update({f['id']: f for f in fx})
        made |= _rerender(sources, plan, list(extras), results, out_dir, render_kw, stop)
        for n in extras:
            _check_stop(stop)
            if _printed(results[n]):
                v = _judge_print(results[n], measures[n], sources[n], index, spectrum)
                judged[n] = {**v, 'drop': _sweep_only(v['drop'], extras[n])}
                if judged[n]['drop']:
                    drops[n] = judged[n]['drop']
        if drops:
            plan = _drop_fixes(plan, drops)
            made |= _rerender(sources, plan, list(drops), results, out_dir, render_kw, stop)
        for n in extras:
            _check_stop(stop)
            try:
                labels[n] = label(n)
            except _Stopped:
                raise
            except _SweepError as exc:
                art[n]['error'] = str(exc)
                labels.pop(n, None)
            except (ValueError, OSError, RuntimeError) as exc:
                art[n]['error'] = f'{type(exc).__name__}: {exc}'
                labels.pop(n, None)

    for n, lab in labels.items():
        a = art[n]
        flaws = [f for f in lab['added'] if f.get('code') != 'whistle']
        if flaws:
            f = flaws[0]
            reasons[n] = f"the pre-master added {f['code']} at {_at(f)}; this stem is left untouched"
            results[n] = {'out': str(sources[n]), 'applied': [], 'failed': [], 'untouched': True,
                          'reason': reasons[n]}
            plan[n] = []            # the safe subset must not print it again
            a.update(added=lab['added'], reverted=True, left=_left(n, src_found[n], [], REVERTED))
        else:
            a.update(fixed=lab['fixed'], added=lab['added'],
                     left=_left(n, lab['source'], drops.get(n) or [], STILL_THERE))
    _sweep_markers(root, folder, art, notes)
    return {'artifacts': art, 'plan': plan, 'made': made, 'judged': judged, 'reasons': reasons,
            'source': src_found, 'notes': notes}


# ---- the run ---------------------------------------------------------------------------------
def run_premaster(config: dict, folder: Path, target_dir: Path, *, root: Path, hermes=True, ask=None,
                  runner=None, render_mix_fn=None, stop=None, progress=None,
                  owner_saturation=frozenset()) -> tuple:
    """(prepared {track index: print path}, report). Never raises. A cancel (stop set) gives
    mode 'cancelled' with no prints, never an error (ruling R37)."""
    try:
        return _run(config, folder, target_dir, root=root, hermes=hermes, ask=ask, runner=runner,
                    render_mix_fn=render_mix_fn, stop=stop, progress=progress,
                    owner_saturation=owner_saturation)
    except _Stopped:
        return {}, {'enabled': True, 'mode': 'cancelled'}
    except Exception as exc:
        if stop is not None and stop.is_set():
            return {}, {'enabled': True, 'mode': 'cancelled'}
        return {}, {'enabled': True, 'mode': 'none', 'error': f'{type(exc).__name__}: {exc}'}


def _run(config, folder, target_dir, *, root, hermes, ask, runner, render_mix_fn, stop, progress,
         owner_saturation):
    start = time.monotonic()
    folder = Path(folder).resolve()
    out_dir = (Path(target_dir) / 'premaster').resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    signature = _signature(folder, root, hermes)
    tracks = config['tracks']
    names = _stem_names(tracks)
    sources = {n: Path(str(t['file'])).resolve() for n, t in zip(names, tracks)}
    roles = {n: role_of(t) for n, t in zip(names, tracks)}
    # One set per run: a real plugin that timed out once uses its stand-in for every later
    # render of this run (ruling R37). `stop` reaches the host, which is killed on cancel.
    render_kw = {'root': root, 'stop': stop, 'timed_out': set()}
    if runner is not None:
        render_kw['runner'] = runner

    settings = _load_settings(root)
    run_key = _run_key(signature, config, owner_saturation, settings)
    run_cache = out_dir / f'run-{run_key}.json'
    _check_stop(stop)
    hit = _read_run(run_cache)
    if hit is not None:
        _say(progress, f'{folder.name}: pre-master, reusing the last identical run')
        _prune(out_dir, [], sources.values(), current_run=run_cache)
        return hit

    _say(progress, f'{folder.name}: pre-master, measuring {len(names)} stems')
    song = measure_song(sources)
    measures = song['stems']
    song_ctx = {**song, 'paths': {n: str(p) for n, p in sources.items()}}

    candidates = []
    for n in names:
        cands = candidates_for(n, roles[n], measures[n], song_ctx)
        if _is_owner(n, sources[n], owner_saturation):
            cands = [c for c in cands if c['action'] != 'saturation']       # spec §12.3
        candidates += cands
    questions = open_questions(candidates)

    _check_stop(stop)
    _say(progress, f'{folder.name}: pre-master, ' + ('Hermes decides' if hermes else 'rule defaults'))
    decisions, hermes_report = decide(candidates, questions, measures, ask=ask, enabled=bool(hermes),
                                      stop=stop)

    _check_stop(stop)
    _say(progress, f'{folder.name}: pre-master, rendering stem prints')
    plan = fixes_for(candidates, decisions)
    index = _fixes_index(plan)
    results = render_all(sources, plan, out_dir, **render_kw)
    made = {r.get('out') for r in results.values()}
    _check_stop(stop)       # a cancelled render leaves stems untouched: never judge or keep that

    # ---- per-stem judge: drop families (notches one by one, R34), re-render once ----
    _check_stop(stop)
    dropped = {}
    judged = {}
    spectrum = settings.get('spectrum') or {}
    for n in names:
        res = results.get(n) or {}
        if not _printed(res):
            continue
        judged[n] = _judge_print(res, measures[n], sources[n], index, spectrum)
        if judged[n]['drop']:
            dropped[n] = judged[n]['drop']
    if dropped:
        _say(progress, f'{folder.name}: pre-master, re-rendering {len(dropped)} stem(s) without dropped fixes')
        plan = _drop_fixes(plan, dropped)
        made |= _rerender(sources, plan, list(dropped), results, out_dir, render_kw, stop)

    # ---- artifact sweep: fix what the toolkit can, revert what the print added, mark the rest ----
    _check_stop(stop)
    _say(progress, f'{folder.name}: pre-master, sweeping the stems for artifacts')
    sweep = _sweep_stems(names, sources, roles, measures, results, plan, index, settings, root=root,
                         folder=folder, out_dir=out_dir, render_kw=render_kw, stop=stop, progress=progress,
                         muted=frozenset(n for n, t in zip(names, tracks) if t.get('mute')))
    plan, made = sweep['plan'], made | sweep['made']
    for n, v in sweep['judged'].items():
        old = judged.get(n) or {}
        judged[n] = {'drop': (old.get('drop') or []) + v['drop'],
                     'notes': list(dict.fromkeys((old.get('notes') or []) + v.get('notes', [])))}

    # ---- whole mix: balanced premix before/after, then safe subset, then none ----
    from .auto_mix_candidates import candidate_configs
    from .stem_mixer import render_mix
    mix_fn = render_mix_fn or render_mix
    balanced = candidate_configs(config)['balanced']
    prints = {n: r['out'] for n, r in results.items() if _printed(r)}

    _check_stop(stop)
    _say(progress, f'{folder.name}: pre-master, checking the whole mix')
    raw_before, raw_after, raw_safe = (out_dir / 'mix-before-raw.wav', out_dir / 'mix-after-raw.wav',
                                       out_dir / 'mix-safe-raw.wav')
    rep_before = _render_mix(mix_fn, folder, balanced, names, {}, raw_before)
    parts_before = _parts(balanced, names, sources, {})
    mode, final_raw, mix_judge = 'none', None, {}
    not_kept = {}           # stem -> character families the safe subset left out (I4)

    from .premaster_judge import clarity
    from .spectrum_check import scan_spectrum
    memo = {}

    def clarity_once(parts, s):         # the Before side is measured once, not per check
        if parts is parts_before:
            if 'clarity' not in memo:
                memo['clarity'] = clarity(parts, s)
            return memo['clarity']
        return clarity(parts, s)

    def scan_once(path, spectrum):
        if str(path) == str(raw_before):
            if 'scan' not in memo:
                memo['scan'] = scan_spectrum(path, spectrum)
            return memo['scan']
        return scan_spectrum(path, spectrum)

    def check(raw, chosen):
        rep = _render_mix(mix_fn, folder, balanced, names, chosen, raw)
        return judge_mix(str(raw_before), str(raw), settings,
                         before_parts=parts_before, after_parts=_parts(balanced, names, sources, chosen),
                         before_peak_db=rep_before.get('pre_safety_peak_dbfs'),
                         after_peak_db=rep.get('pre_safety_peak_dbfs'),
                         clarity_fn=clarity_once, scan_fn=scan_once)

    if prints:
        mix_judge['full'] = check(raw_after, prints)
        if mix_judge['full']['ok']:
            mode, final_raw = 'full', raw_after
        else:
            _check_stop(stop)
            _say(progress, f'{folder.name}: pre-master, retrying with EQ cuts only')
            safe_plan = _safe(plan)
            safe = render_all(sources, safe_plan, out_dir, **render_kw)
            made |= {r.get('out') for r in safe.values()}
            _check_stop(stop)
            safe_prints = {n: r['out'] for n, r in safe.items() if _printed(r)}
            if safe_prints:
                mix_judge['safe_subset'] = check(raw_safe, safe_prints)
                if mix_judge['safe_subset']['ok']:
                    not_kept = {n: fams for n, r in results.items() if _printed(r)
                                for fams in [sorted({a.get('family') for a in _applied_entries(r, index)
                                                     if a.get('family') not in SAFE_FAMILIES})] if fams}
                    mode, final_raw, results, prints = 'safe_subset', raw_safe, safe, safe_prints
            else:
                mix_judge['safe_subset'] = {'ok': False, 'reasons': ['no safe fixes to print'],
                                            'reasons_fr': ['aucune correction sûre à imprimer']}
    if mode == 'none':
        results, prints = {}, {}
        for n, a in sweep['artifacts'].items():      # nothing printed: every finding is left
            if n in sweep['source'] and not a['reverted']:
                a.update(fixed=[], added=[], left=_left(n, sweep['source'][n], [], NOT_KEPT))

    before_wav = after_wav = None
    match = None
    _check_stop(stop)
    if final_raw is not None:
        # Named by run key: another run (other gains, Hermes, owner saturation) in this folder
        # must never overwrite the audio a cached report points at.
        before_wav, after_wav = out_dir / f'before-{run_key}.wav', out_dir / f'after-{run_key}.wav'
        match = write_matched(raw_before, final_raw, before_wav, after_wav)

    # ---- report --------------------------------------------------------------------
    fallback_stems = hermes_report.get('fallback_stems') or {}
    hermes_used = hermes_report.get('mode') in ('hermes', 'partial')
    stems_report, deesser = {}, []
    try:
        from .plugin_calibration import _load as _load_calibration
        from .premaster_render import prods_matched
        matched_ds = prods_matched(_load_calibration(root))
    except Exception:
        matched_ds = False
    for n in names:
        res = results.get(n) or {}
        applied = _applied_entries(res, index) if _printed(res) else []
        stem_ids = [c['id'] for c in candidates if c['stem'] == n]
        reasons = ({cid: decisions[cid]['reason'] for cid in stem_ids if cid in decisions}
                   if hermes_used and n not in fallback_stems else {})
        stems_report[n] = {'role': roles[n], 'applied': applied,
                           'dropped': (judged.get(n) or {}).get('drop', []),
                           'judge_notes': (judged.get(n) or {}).get('notes', []),
                           'failed': res.get('failed') or [], 'hermes_reasons': reasons,
                           'artifacts': sweep['artifacts'][n],
                           'out': str(res.get('out') or sources[n])}   # the print, or the source
        if n in sweep['reasons']:
            stems_report[n]['reason'] = sweep['reasons'][n]
        if res.get('transient'):
            stems_report[n]['transient'] = True
        if any(_is_deess(a, prods_matched=matched_ds) for a in applied):
            deesser.append(str(sources[n]))
    prepared = {str(i): prints[n] for i, n in enumerate(names) if n in prints}
    report = {
        'version': RULES_VERSION, 'enabled': True, 'mode': mode,
        'hermes': {**hermes_report, 'enabled': bool(hermes)},
        'stems': stems_report,
        'mix_judge': {**mix_judge, 'stem_thresholds': stem_thresholds()},
        'not_kept_safe_subset': not_kept,
        'before_wav': str(before_wav) if before_wav else None,
        'after_wav': str(after_wav) if after_wav else None,
        'loudness_match': match,
        'deesser_stems': deesser,
        'artifacts_checked': True,
        'notes': sweep['notes'],
        'signature': signature,
        'seconds': round(float(time.monotonic() - start), 2),
    }
    report = json.loads(json.dumps(report, default=_jsonable))
    if _cacheable(report):
        try:
            _write_run(run_cache, prepared, report)
        except Exception:
            pass        # no cache: the next run simply does the work again
    if mode in ('full', 'safe_subset'):
        _prune(out_dir, made | {str(before_wav), str(after_wav)}, sources.values(),
               current_run=run_cache)
    return prepared, report


def _jsonable(v):
    if isinstance(v, (np.floating, np.integer)):
        return v.item()
    if isinstance(v, (set, frozenset, tuple)):
        return list(v)
    return str(v)
