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
JUDGE_VERSION = 'judge-v6'       # R25-R28, R33, R34: notches judged one at a time
NOTCH_MIN_FALL_DB = 1.0          # R33: the ring's level at the notch centre (vs broadband) must
                                 # fall this much, static or dynamic (replaces R16/R26 shares)
LOW_CUT_MIN_FALL_DB = 3.0        # energy below LOW_CUT_BELOW x the cutoff must fall this much
LOW_CUT_BELOW = 0.7              # (R27) just under the cutoff the slope barely bites
HIGH_CUT_MIN_FALL_DB = 6.0       # bass bleed (bands >= 1.25 x cut) must fall at least this much
HIGH_CUT_FROM = 1.25             # high_cut judged on bands >= 1.25 x its frequency (1 kHz -> 1.25 kHz)
CLIP_DBFS = -0.1                 # a print peaking at or above this clips
NEW_RESONANCE_DB = 12.0          # a new ring this prominent is harm ...
NEW_RESONANCE_RISE_DB = 3.0      # ... if at least this much more prominent than in the source (R25)
RING_SPAN_OCT = 0.5              # a new ring is blamed on EQ moves centred within +-this octave (R25)
RING_TOLERANCE = 0.03            # rings within 3 % (or 6 Hz) are the same ring
WIDTH_MIN_HZ = 250.0
DECLICK_MAX_RMS_CHANGE_DB = 0.1   # a de-click must not move the stem's level
DECLICK_SPAN_SLACK_S = 0.005       # a click this close to a span still counts as there
WIDTH_MAX_MONO_LOSS_DB = 1.0
REAL_BAND_REL_DB = -30.0        # as premaster_measure: bands below this (vs the loudest) hold nothing real
SILENT_MIX_DB = -120.0           # a mix peaking below this is silence
PEAK_RISE_DB = 3.0               # whole mix: after peak above before peak + this (pre-match) fails

FAMILY = {'level': 'level', 'low_cut': 'cut', 'high_cut': 'cut', 'notch': 'notch',
          'notch_dynamic': 'notch', 'deharsh_dynamic': 'deharsh', 'bell': 'tone', 'high_shelf': 'tone',
          'expand': 'dynamics', 'compress': 'dynamics', 'saturation': 'saturation', 'width': 'width',
          'declick': 'declick'}
CORRECTIVE = ('notch', 'cut', 'declick')
# R25: moves centred on a frequency (cuts and shelves have no centre; cuts are judged by their job)
CENTRED_EQ_ACTIONS = ('bell', 'notch', 'notch_dynamic', 'deharsh_dynamic')
CLARITY_SYSTEMS = ('car', 'phone', 'earbuds')


def _family(f):
    return f.get('family') or FAMILY.get(f.get('action'), f.get('action'))


def _same_ring(a, b):
    return abs(float(a) - float(b)) <= max(6.0, RING_TOLERANCE * float(a))


def _prominence(resonances, hz):
    hits = [float(p) for f, p in (resonances or []) if _same_ring(hz, f)]
    return max(hits) if hits else None


def _probe_at(m, hz):
    """The judge probe (premaster_measure.probe) for this ring, or None when not measured."""
    hits = [v for f, v in ((m or {}).get('probe') or {}).items() if _same_ring(hz, f)]
    return hits[0] if hits else None


def _notch_probe_at(m, hz):
    """R33: the fine-resolution probe at the notch centre when there is one, else the plain probe."""
    hits = [v for f, v in ((m or {}).get('notch_probe') or {}).items() if _same_ring(hz, f)]
    return hits[0] if hits else _probe_at(m, hz)


def _energy(bands, keep):
    vals = [10 ** (float(v) / 10) for c, v in (bands or {}).items() if keep(float(c))]
    return float(np.sum(vals)) if vals else None


def _fall_db(before, after):
    if before is None or after is None or before <= 0:
        return None
    return 10 * np.log10(before / max(after, 1e-30))


def _hz(v):
    return f'{v / 1000:g} kHz' if v >= 1000 else f'{v:g} Hz'


def _check_notch(before, after, fix):
    """R26/R33: the level at the notch centre (+-1/24 octave), relative to the stem's broadband
    level, must fall at least NOTCH_MIN_FALL_DB, static or dynamic. Not prominence against a
    smoothed baseline: other EQ moves (a low cut) shift that."""
    hz = float(fix['params']['hz'])
    was, now = _notch_probe_at(before, hz), _notch_probe_at(after, hz)
    if was is None or now is None:          # not measured: the judge looks for harm, not proof
        return None
    fell = float(was['level_rel_db']) - float(now['level_rel_db'])
    need = NOTCH_MIN_FALL_DB
    if fell >= need:
        return None
    return (f'The ring at {hz:g} Hz only fell {fell:.1f} dB (needs {need:g} dB).',
            f'La resonance a {hz:g} Hz n\'a baisse que de {fell:.1f} dB (il faut {need:g} dB).')


def _check_cut(before, after, fix):
    hz = float(fix['params']['hz'])
    if fix['action'] == 'low_cut':
        edge = round(LOW_CUT_BELOW * hz, 1)
        keep, need = (lambda c: c < edge), LOW_CUT_MIN_FALL_DB
        en_where, fr_where = f'below {_hz(edge)}', f'sous {_hz(edge)}'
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


def _clips(before, after):
    """Broadband harm any character family may have caused: clipping."""
    peak_a, peak_b = after.get('peak_dbfs'), before.get('peak_dbfs')
    if peak_a is not None and peak_a >= CLIP_DBFS and (peak_b is None or peak_a > peak_b):
        return (f'The print clips (peak {peak_a:+.1f} dBFS).',
                f'Le rendu sature (crete {peak_a:+.1f} dBFS).')
    return None


def _source_prominence(before, hz):
    p = _probe_at(before, hz)
    if p is not None:
        return float(p['prom_db'])
    return _prominence(before.get('resonances'), hz)


def _new_rings(before, after):
    """R25: rings in the print at least NEW_RESONANCE_DB prominent and at least
    NEW_RESONANCE_RISE_DB more prominent than the source at that frequency. A ring whose own
    level (vs broadband) did not rise is not new: only the smoothed baseline around it fell."""
    out = []
    for hz, prom in after.get('resonances') or []:
        if float(prom) < NEW_RESONANCE_DB:
            continue
        p, q = _probe_at(after, hz), _probe_at(before, hz)
        if p is not None and q is not None and float(p['level_rel_db']) <= float(q['level_rel_db']):
            continue        # its level did not rise: the baseline around it moved, not the ring
        now = float(p['prom_db']) if p is not None else float(prom)
        was = _source_prominence(before, hz)
        if was is None or now - was >= NEW_RESONANCE_RISE_DB:
            out.append((float(hz), float(prom)))
    return out


def _spans(fix, hz) -> bool:
    """A bell, notch or de-harsh band centred within +-1/2 octave of the ring (R25)."""
    if fix.get('action') not in CENTRED_EQ_ACTIONS:
        return False
    try:
        centre = float((fix.get('params') or {})['hz'])
    except (KeyError, TypeError, ValueError):
        return False
    return centre > 0 and abs(np.log2(float(hz) / centre)) <= RING_SPAN_OCT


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


def _check_declick(before, after, fix):
    """Kept only when no click remains over its spans and the level did not move."""
    spans = fix['params']['spans_s']
    for c in after.get('clicks') or []:
        for a, b in c.get('times') or []:
            if any(a <= e + DECLICK_SPAN_SLACK_S and b >= s - DECLICK_SPAN_SLACK_S for s, e in spans):
                return ('The click is still there.', 'Le clic est toujours là.')
    drift = abs(float(after['rms_dbfs']) - float(before['rms_dbfs']))
    if drift >= DECLICK_MAX_RMS_CHANGE_DB:
        return (f'The de-click changed the level ({drift:.2f} dB).',
                f'La suppression des clics a changé le niveau ({drift:.2f} dB).')
    return None


def _notch_key(f):
    return f.get('id') or f"notch@{float(f['params']['hz']):g}"


def _nearest_spanning_notch(fixes, hz):
    """R34: of the notches spanning a new ring (+-1/2 octave), the one centred nearest it."""
    spanning = [f for f in fixes if _family(f) == 'notch' and _spans(f, hz)]
    if not spanning:
        return None
    return min(spanning, key=lambda f: abs(np.log2(float(hz) / float(f['params']['hz']))))


def judge_stem(before: dict, after: dict, fixes: list) -> dict:
    """{'keep': [family], 'drop': [{'family', 'reason_en', 'reason_fr'}], 'notes'} for the fixes
    applied. Notches are judged one at a time (R34): each dropped notch has its own entry with
    its fix 'id' and 'hz'; 'notch' stays in keep while any notch is kept. Other families are
    judged as a whole (spec §7)."""
    families = list(dict.fromkeys(_family(f) for f in fixes))
    notches = [f for f in fixes if _family(f) == 'notch']
    reasons, notch_reasons = {}, {}
    for f in fixes:
        fam = _family(f)
        if fam != 'notch' and fam in reasons:
            continue
        try:
            if fam == 'notch':
                why = _check_notch(before, after, f)
            elif fam == 'cut':
                why = _check_cut(before, after, f)
            elif fam == 'declick':
                why = _check_declick(before, after, f)
            else:
                why = None
        except (KeyError, TypeError, ValueError):
            why = None            # unmeasurable: the judge looks for harm, not proof
        if why and fam == 'notch':
            notch_reasons.setdefault(_notch_key(f), why)
        elif why:
            reasons[fam] = why
    notes = []
    # R25: a new ring is blamed only on the EQ families centred near it (corrective included);
    # saturation, dynamics and width are never blamed for a ring. R34: of the notches, only
    # the one centred nearest the ring is blamed.
    for hz, prom in _new_rings(before, after):
        why = (f'A new ring appeared at {hz:g} Hz ({prom:g} dB).',
               f'Une nouvelle resonance est apparue a {hz:g} Hz ({prom:g} dB).')
        blamed = list(dict.fromkeys(_family(f) for f in fixes
                                    if _family(f) != 'notch' and _spans(f, hz)))
        notch = _nearest_spanning_notch(fixes, hz)
        if not blamed and notch is None:
            notes.append(f'A new ring at {hz:g} Hz ({prom:g} dB) matches no EQ move within '
                         f'1/2 octave; all fixes kept.')
        for fam in blamed:
            reasons.setdefault(fam, why)
        if notch is not None:
            notch_reasons.setdefault(_notch_key(notch), why)
    clip = _clips(before, after)
    width = _check_width(before, after) if 'width' in families else None
    for fam in families:
        if fam in reasons or fam in CORRECTIVE:
            continue
        if fam == 'width' and width:
            reasons[fam] = width
        elif clip and fam != 'level':
            reasons[fam] = clip
    drop = []
    for fam in families:
        if fam == 'notch':
            seen = set()
            for f in notches:
                key = _notch_key(f)
                if key in notch_reasons and key not in seen:
                    seen.add(key)
                    r = notch_reasons[key]
                    drop.append({'family': 'notch', 'id': f.get('id'),
                                 'hz': float(f['params']['hz']),
                                 'reason_en': r[0], 'reason_fr': r[1]})
        elif fam in reasons:
            drop.append({'family': fam, 'reason_en': reasons[fam][0], 'reason_fr': reasons[fam][1]})
    notch_left = any(_notch_key(f) not in notch_reasons for f in notches)
    return {'keep': [f for f in families
                     if (notch_left if f == 'notch' else f not in reasons)],
            'drop': drop, 'notes': notes}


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


_SYSTEM_FR = {'car': 'auto', 'phone': 'téléphone', 'earbuds': 'écouteurs'}


def judge_mix(before_wav, after_wav, settings, *, before_parts=None, after_parts=None,
              before_peak_db=None, after_peak_db=None, clarity_fn=None, scan_fn=None) -> dict:
    """{'ok', 'reasons', ...}: not ok on a clarity drop beyond the step 1 margin, a new spectrum
    warning, or a peak rise of more than 3 dB before loudness matching."""
    margin = float(settings['margins']['mono_max_vocal_drop_db'])
    if scan_fn is None:
        from .spectrum_check import scan_spectrum as scan_fn
    clarity_fn = clarity_fn or clarity
    reasons, reasons_fr, notes = [], [], []
    cb, ca = clarity_fn(before_parts, settings), clarity_fn(after_parts, settings)
    for system in CLARITY_SYSTEMS:
        b, a = (cb or {}).get(system), (ca or {}).get(system)
        if b is None or a is None:
            continue
        if b - a > margin:
            reasons.append(f'{system}: vocal clarity fell {b - a:.1f} dB (limit {margin:g} dB)')
            reasons_fr.append(f'{_SYSTEM_FR.get(system, system)} : la clarté de la voix a baissé de '
                              f'{b - a:.1f} dB (limite {margin:g} dB)')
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
                reasons_fr.append(f"nouvelle alerte de spectre : {f.get('code')}" + (f' à {hz:g} Hz' if hz else ''))
    pb = before_peak_db if before_peak_db is not None else _peak_db(before_wav)
    pa = after_peak_db if after_peak_db is not None else _peak_db(after_wav)
    if pa <= SILENT_MIX_DB < pb:
        reasons.append('the pre-master silences the whole mix')
        reasons_fr.append('le pré-master rend tout le mix silencieux')
    elif pa > pb + PEAK_RISE_DB:
        reasons.append(f'peak rose {pa - pb:.1f} dB (limit {PEAK_RISE_DB:g} dB)')
        reasons_fr.append(f'la crête a monté de {pa - pb:.1f} dB (limite {PEAK_RISE_DB:g} dB)')
    return {'ok': not reasons, 'reasons': reasons, 'reasons_fr': reasons_fr, 'notes': notes,
            'clarity_before': cb, 'clarity_after': ca,
            'peak_before_db': round(pb, 2), 'peak_after_db': round(pa, 2),
            'thresholds': {'clarity_drop_db': margin, 'peak_rise_db': PEAK_RISE_DB,
                           'silent_mix_db': SILENT_MIX_DB,
                           'clarity_systems': list(CLARITY_SYSTEMS)}}


def stem_thresholds() -> dict:
    return {'notch_min_fall_db': NOTCH_MIN_FALL_DB,
            'notch_need_db': f'static and dynamic: ring falls >= {NOTCH_MIN_FALL_DB:g} dB',
            'notch_judged': 'one at a time; a harm ring blames only the nearest spanning notch (R34)',
            'notch_measure': ('level at the notch centre (hz +- 1/24 octave, 1.5 Hz bins) '
                              'minus broadband level'),
            'low_cut_min_fall_db': LOW_CUT_MIN_FALL_DB, 'low_cut_below_share': LOW_CUT_BELOW,
            'high_cut_min_fall_db': HIGH_CUT_MIN_FALL_DB, 'high_cut_from': HIGH_CUT_FROM,
            'cut_unmeasurable_below_rel_db': REAL_BAND_REL_DB,
            'clip_dbfs': CLIP_DBFS, 'new_resonance_db': NEW_RESONANCE_DB,
            'new_resonance_rise_db': NEW_RESONANCE_RISE_DB, 'ring_span_octaves': RING_SPAN_OCT,
            'judge_version': JUDGE_VERSION,
            'width_max_mono_loss_db': WIDTH_MAX_MONO_LOSS_DB, 'width_min_hz': WIDTH_MIN_HZ,
            'declick_max_rms_change_db': DECLICK_MAX_RMS_CHANGE_DB}
