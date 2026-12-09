"""The pre-master judge (spec §7, §12.1): keep only what measures better, or does no harm.

Per stem, per fix family: corrective families (notch, cut) must do their own measurable job;
character families are kept unless they cause measurable harm. Whole mix: only regressions
count (vocal clarity, new spectrum warnings, peaks); a deliberate tonal shift never fails.
"""
from __future__ import annotations

import numpy as np
import soundfile as sf
from scipy import signal

from .premaster_measure import CENTRES

# ---- thresholds (recorded in the report) ----------------------------------------
NOTCH_MIN_FALL_DB = 3.0          # the targeted ring's prominence must fall min(this, ...
NOTCH_DEPTH_SHARE = 0.8          # ... this share of the notch's own depth) (ruling R16)
LOW_CUT_MIN_FALL_DB = 3.0        # energy below the low cut must fall at least this much
HIGH_CUT_MIN_FALL_DB = 6.0       # bass bleed (bands >= 1.25 x cut) must fall at least this much
HIGH_CUT_FROM = 1.25             # high_cut judged on bands >= 1.25 x its frequency (1 kHz -> 1.25 kHz)
CLIP_DBFS = -0.1                 # a print peaking at or above this clips
NEW_RESONANCE_DB = 12.0          # a new ring this prominent is harm
RING_TOLERANCE = 0.03            # rings within 3 % (or 6 Hz) are the same ring
WIDTH_MIN_HZ = 250.0
WIDTH_MAX_MONO_LOSS_DB = 1.0
REAL_BAND_REL_DB = -30.0        # as premaster_measure: bands below this (vs the loudest) hold nothing real
SILENT_MIX_DB = -120.0           # a mix peaking below this is silence
PEAK_RISE_DB = 3.0               # whole mix: after peak above before peak + this (pre-match) fails

FAMILY = {'level': 'level', 'low_cut': 'cut', 'high_cut': 'cut', 'notch': 'notch',
          'notch_dynamic': 'notch', 'deharsh_dynamic': 'deharsh', 'bell': 'tone', 'high_shelf': 'tone',
          'expand': 'dynamics', 'compress': 'dynamics', 'saturation': 'saturation', 'width': 'width'}
CORRECTIVE = ('notch', 'cut')
CLARITY_SYSTEMS = ('car', 'phone', 'earbuds')


def _family(f):
    return f.get('family') or FAMILY.get(f.get('action'), f.get('action'))


def _same_ring(a, b):
    return abs(float(a) - float(b)) <= max(6.0, RING_TOLERANCE * float(a))


def _prominence(resonances, hz):
    hits = [float(p) for f, p in (resonances or []) if _same_ring(hz, f)]
    return max(hits) if hits else None


def _energy(bands, keep):
    vals = [10 ** (float(v) / 10) for c, v in (bands or {}).items() if keep(float(c))]
    return float(np.sum(vals)) if vals else None


def _fall_db(before, after):
    if before is None or after is None or before <= 0:
        return None
    return 10 * np.log10(before / max(after, 1e-30))


def _hz(v):
    return f'{v / 1000:g} kHz' if v >= 1000 else f'{v:g} Hz'


def notch_need_db(fix) -> float:
    """How far the ring must fall: min(3 dB, 0.8 x the notch depth).

    Depth is gain_db for a static `notch`, range_db for `notch_dynamic` (premaster_rules)."""
    p = fix.get('params') or {}
    depth = p.get('range_db') if fix.get('action') == 'notch_dynamic' else p.get('gain_db')
    if depth is None:
        return NOTCH_MIN_FALL_DB
    return round(min(NOTCH_MIN_FALL_DB, NOTCH_DEPTH_SHARE * abs(float(depth))), 3)


def _check_notch(before, after, fix):
    hz = float(fix['params']['hz'])
    was = _prominence(before.get('resonances'), hz)
    now = _prominence(after.get('resonances'), hz)
    if was is None or now is None:          # not measurable before, or gone below detection after
        return None
    fell = was - now
    need = notch_need_db(fix)
    if fell >= need:
        return None
    return (f'The ring at {hz:g} Hz only fell {fell:.1f} dB (needs {need:g} dB).',
            f'La resonance a {hz:g} Hz n\'a baisse que de {fell:.1f} dB (il faut {need:g} dB).')


def _check_cut(before, after, fix):
    hz = float(fix['params']['hz'])
    if fix['action'] == 'low_cut':
        keep, need = (lambda c: c < hz), LOW_CUT_MIN_FALL_DB
        en_where, fr_where = f'below {_hz(hz)}', f'sous {_hz(hz)}'
    else:
        edge = HIGH_CUT_FROM * hz
        keep, need = (lambda c: c >= edge), HIGH_CUT_MIN_FALL_DB
        en_where, fr_where = f'above {_hz(edge)}', f'au-dessus de {_hz(edge)}'
    was = _energy(before.get('bands_rel'), keep)
    if was is None or was <= 10 ** (REAL_BAND_REL_DB / 10):
        return None                 # nothing real there to remove: not measurable, not harm
    fell = _fall_db(was, _energy(after.get('bands_rel'), keep))
    if fell is None or fell >= need:
        return None
    return (f'Energy {en_where} only fell {fell:.1f} dB (needs {need:g} dB).',
            f'L\'energie {fr_where} n\'a baisse que de {fell:.1f} dB (il faut {need:g} dB).')


def _harm(before, after):
    """Harm any character family may have caused: clipping or a new strong ring."""
    peak_a, peak_b = after.get('peak_dbfs'), before.get('peak_dbfs')
    if peak_a is not None and peak_a >= CLIP_DBFS and (peak_b is None or peak_a > peak_b):
        return (f'The print clips (peak {peak_a:+.1f} dBFS).',
                f'Le rendu sature (crete {peak_a:+.1f} dBFS).')
    for hz, prom in after.get('resonances') or []:
        if prom >= NEW_RESONANCE_DB and _prominence(before.get('resonances'), hz) is None:
            return (f'A new ring appeared at {hz:g} Hz ({prom:g} dB).',
                    f'Une nouvelle resonance est apparue a {hz:g} Hz ({prom:g} dB).')
    return None


def _check_width(before, after):
    loss_a = after.get('mono_fold_loss_db')
    if not loss_a:
        return None
    loss_b = before.get('mono_fold_loss_db') or {}
    for c in CENTRES:
        if c < WIDTH_MIN_HZ or c not in loss_a:
            continue
        delta = float(loss_a[c]) - float(loss_b.get(c, 0.0))
        if delta < -WIDTH_MAX_MONO_LOSS_DB:
            return (f'In mono the voice loses {-delta:.1f} dB around {c:g} Hz (phones would hear a hole).',
                    f'En mono la voix perd {-delta:.1f} dB vers {c:g} Hz (un trou sur telephone).')
    return None


def judge_stem(before: dict, after: dict, fixes: list) -> dict:
    """{'keep': [family], 'drop': [{'family', 'reason_en', 'reason_fr'}]} for the fixes applied."""
    families = list(dict.fromkeys(_family(f) for f in fixes))
    reasons = {}
    for f in fixes:
        fam = _family(f)
        if fam in reasons:
            continue
        try:
            if fam == 'notch':
                why = _check_notch(before, after, f)
            elif fam == 'cut':
                why = _check_cut(before, after, f)
            else:
                why = None
        except (KeyError, TypeError, ValueError):
            why = None            # unmeasurable: the judge looks for harm, not proof
        if why:
            reasons[fam] = why
    harm = _harm(before, after)
    width = _check_width(before, after) if 'width' in families else None
    for fam in families:
        if fam in reasons or fam in CORRECTIVE:
            continue
        if fam == 'width' and width:
            reasons[fam] = width
        elif harm and fam != 'level':
            reasons[fam] = harm
    return {'keep': [f for f in families if f not in reasons],
            'drop': [{'family': f, 'reason_en': reasons[f][0], 'reason_fr': reasons[f][1]}
                     for f in families if f in reasons]}


def mono_fold_loss(path) -> dict:
    """Per third-octave: mono fold-down power minus the mean channel power, in dB.

    0 dB for a mono (dual-mono) stem; negative where L and R cancel (comb filtering).
    """
    x, sr = sf.read(str(path), dtype='float64', always_2d=True)
    if x.shape[1] == 1:
        return {c: 0.0 for c in CENTRES}
    x = x[:, :2]
    n = int(2 ** round(np.log2(8192 * sr / 48000)))
    f, pl = signal.welch(x[:, 0], sr, nperseg=min(n, len(x)))
    _, pr = signal.welch(x[:, 1], sr, nperseg=min(n, len(x)))
    _, pm = signal.welch(x.mean(1), sr, nperseg=min(n, len(x)))
    out = {}
    for c in CENTRES:
        k = (f >= c / 2 ** (1 / 6)) & (f < c * 2 ** (1 / 6))
        stereo = (pl[k].sum() + pr[k].sum()) / 2 if k.any() else 0.0
        if stereo <= 1e-20:
            out[c] = 0.0
            continue
        # A mono stem folded down keeps its full level (mean of L and R = L), so 0 dB = no loss.
        out[c] = round(float(10 * np.log10(max(pm[k].sum(), 1e-30) / stereo)), 2)
    return out


# ---- whole mix ------------------------------------------------------------------------
def clarity(parts, settings) -> dict:
    """Vocal clarity on car, phone and earbuds from (vocal, rest, rate); None when no vocal."""
    from .learning_measure import vocal_clarity_db
    if not parts:
        return {s: None for s in CLARITY_SYSTEMS}
    vocal, rest, rate = parts
    return {s: vocal_clarity_db(vocal, rest, rate, settings, system=s) for s in CLARITY_SYSTEMS}


def _peak_db(path):
    x, _ = sf.read(str(path), dtype='float64', always_2d=True)
    return float(20 * np.log10(max(float(np.abs(x).max()) if x.size else 0.0, 1e-12)))


def _scan(scan_fn, path, settings):
    try:
        return [f for f in scan_fn(path, settings.get('spectrum') or {}).get('findings', [])
                if f.get('severity') == 'warn'], None
    except (ValueError, OSError, RuntimeError) as exc:
        return None, f'{type(exc).__name__}: {exc}'


def _finding_key(f):
    hz = f.get('freq_hz')
    return f.get('code'), None if hz is None else round(float(hz) / max(6.0, RING_TOLERANCE * float(hz)))


def judge_mix(before_wav, after_wav, settings, *, before_parts=None, after_parts=None,
              before_peak_db=None, after_peak_db=None, clarity_fn=None, scan_fn=None) -> dict:
    """{'ok', 'reasons', ...}: not ok on a clarity drop beyond the step 1 margin, a new spectrum
    warning, or a peak rise of more than 3 dB before loudness matching."""
    margin = float(settings['margins']['mono_max_vocal_drop_db'])
    if scan_fn is None:
        from .spectrum_check import scan_spectrum as scan_fn
    clarity_fn = clarity_fn or clarity
    reasons, notes = [], []
    cb, ca = clarity_fn(before_parts, settings), clarity_fn(after_parts, settings)
    for system in CLARITY_SYSTEMS:
        b, a = (cb or {}).get(system), (ca or {}).get(system)
        if b is None or a is None:
            continue
        if b - a > margin:
            reasons.append(f'{system}: vocal clarity fell {b - a:.1f} dB (limit {margin:g} dB)')
    warn_b, err_b = _scan(scan_fn, before_wav, settings)
    warn_a, err_a = _scan(scan_fn, after_wav, settings)
    if err_b or err_a:
        notes.append(f'spectrum not checked: {err_a or err_b}')
    else:
        known = {_finding_key(f) for f in warn_b}
        for f in warn_a:
            if _finding_key(f) not in known:
                hz = f.get('freq_hz')
                reasons.append(f"new spectrum warning: {f.get('code')}" + (f' at {hz:g} Hz' if hz else ''))
    pb = before_peak_db if before_peak_db is not None else _peak_db(before_wav)
    pa = after_peak_db if after_peak_db is not None else _peak_db(after_wav)
    if pa <= SILENT_MIX_DB < pb:
        reasons.append('the pre-master silences the whole mix')
    elif pa > pb + PEAK_RISE_DB:
        reasons.append(f'peak rose {pa - pb:.1f} dB (limit {PEAK_RISE_DB:g} dB)')
    return {'ok': not reasons, 'reasons': reasons, 'notes': notes,
            'clarity_before': cb, 'clarity_after': ca,
            'peak_before_db': round(pb, 2), 'peak_after_db': round(pa, 2),
            'thresholds': {'clarity_drop_db': margin, 'peak_rise_db': PEAK_RISE_DB,
                           'silent_mix_db': SILENT_MIX_DB,
                           'clarity_systems': list(CLARITY_SYSTEMS)}}


def stem_thresholds() -> dict:
    return {'notch_min_fall_db': NOTCH_MIN_FALL_DB, 'notch_depth_share': NOTCH_DEPTH_SHARE,
            'notch_need_db': f'min({NOTCH_MIN_FALL_DB:g}, {NOTCH_DEPTH_SHARE:g} x notch depth)', 'low_cut_min_fall_db': LOW_CUT_MIN_FALL_DB,
            'high_cut_min_fall_db': HIGH_CUT_MIN_FALL_DB, 'high_cut_from': HIGH_CUT_FROM,
            'cut_unmeasurable_below_rel_db': REAL_BAND_REL_DB,
            'clip_dbfs': CLIP_DBFS, 'new_resonance_db': NEW_RESONANCE_DB,
            'width_max_mono_loss_db': WIDTH_MAX_MONO_LOSS_DB, 'width_min_hz': WIDTH_MIN_HZ}
