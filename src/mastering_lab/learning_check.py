"""The "good everywhere" check: car, mono and rating rules for one album song."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path

import numpy as np

from .learning_audio import file_sha256, load_audio
from .learning_library import _key, target_entries
from .learning_measure import measure_systems, vocal_clarity_db

THIN_BASS_DB = 6.0

REASON_TEXT: dict[str, tuple[str, str]] = {
    'vocal_buried': (
        'La voix se perd dans l’auto : la musique la couvre. Écoute ▶ pour l’entendre, puis baisse la musique ou monte la voix.',
        'The vocal gets buried in the car: the music covers it. Press ▶ to hear it, then lower the music or raise the vocal.'),
    'harsh': (
        'Les aigus agressifs (2 à 5 kHz) dépassent tes références : ça risque de piquer les oreilles. Adoucis cette zone, puis produis à nouveau.',
        'The harsh upper mids (2 to 5 kHz) are stronger than your references: it may sting the ears. Soften that zone, then produce again.'),
    'bass_swell': (
        'Les basses gonflent plus que dans tes références : dans l’auto ça va bourdonner. Baisse les graves, puis produis à nouveau.',
        'The bass swells more than in your references: it will boom in the car. Lower the lows, then produce again.'),
    'harsh_beyond_library': (
        'Les aigus agressifs sont plus forts que dans toute ta bibliothèque. Adoucis cette zone avant de continuer.',
        'The harsh upper mids are stronger than anything in your library. Soften that zone before moving on.'),
    'bass_beyond_library': (
        'Les basses sont plus fortes que dans toute ta bibliothèque. Baisse les graves avant de continuer.',
        'The bass is stronger than anything in your library. Lower the lows before moving on.'),
    'mono_phase': (
        'En mono, les deux côtés s’annulent : le son devient creux sur un téléphone ou une enceinte seule. Vérifie les effets stéréo et la phase.',
        'In mono the two sides cancel out: the sound turns hollow on a phone or single speaker. Check stereo effects and phase.'),
    'mono_loss': (
        'En mono, le morceau perd beaucoup de volume. Réduis l’élargissement stéréo, puis produis à nouveau.',
        'In mono the song loses a lot of level. Reduce the stereo widening, then produce again.'),
    'mono_vocal_drop': (
        'En mono, la voix recule nettement. Recentre la voix et réduis l’élargissement stéréo.',
        'In mono the vocal drops back clearly. Center the vocal and reduce the stereo widening.'),
    'no_stems': (
        'Ce titre est en stéréo sans pistes séparées : on ne peut pas vérifier la voix. Ajoute les pistes (stems) pour avoir un verdict.',
        'This track is plain stereo without stems: the vocal cannot be checked. Add the stems to get a verdict.'),
    'no_vocal_stem': (
        'Il n’y a pas de piste voix séparée à comparer avec la musique. Ajoute une piste voix, ou accepte de ne pas vérifier la voix.',
        'There is no separate vocal stem to compare with the music. Add a vocal stem, or accept that the vocal is not checked.'),
    'instrumental': (
        'Instrumental : aucune piste voix trouvée, la vérification de la voix n’est pas nécessaire ✅ Il y a une voix ? Nomme son fichier de piste avec « vocal » ou « vox », puis produis à nouveau.',
        'Instrumental: no vocal stem found, vocal check not needed ✅ Has a vocal? Name its stem file with \'vocal\' or \'vox\' and produce again.'),
    'a_cappella': (
        'A cappella : pas de musique à comparer ✅',
        'A cappella: no music to compare against ✅'),
    'print_failed': (
        'Impossible de préparer la vérification de la voix : {reason}.',
        'Couldn\'t prepare the vocal check: {reason}.'),
    'vocal_skipped': (
        'voix non vérifiée (ignorée)',
        'vocal not checked (skipped)'),
    'reproduce': (
        'Ce master est ancien ou ses fichiers sont absents ou illisibles : on ne peut pas le vérifier. Produis ce titre à nouveau.',
        'This master is old, or its files are missing or unreadable: it cannot be checked. Produce this song again.'),
    'no_references': (
        'Aucune référence analysée : on ne sait pas à quoi comparer. Ajoute des morceaux de référence dans la bibliothèque.',
        'No analyzed reference: there is nothing to compare against. Add reference songs to the library.'),
    'vocal_silent': (
        'L’empreinte de la voix semble silencieuse. Produis ce titre à nouveau.',
        'The vocal print seems silent. Produce this song again.'),
    'thin_bass': (
        'Sur un téléphone, les basses disparaissent presque (normal, simple information). Rien à faire.',
        'On a phone the bass nearly disappears (normal, for information only). Nothing to do.'),
    'earbuds_harsh': (
        'Dans des écouteurs, les aigus agressifs dépassent tes références. Pense à les adoucir.',
        'In earbuds the harsh upper mids are above your references. Consider softening them.'),
}

# Reasons that make a row fail; the rest are informational or explain a missing verdict.
_NON_FAILING = {'no_references', 'no_stems', 'no_vocal_stem', 'reproduce',
                'instrumental', 'a_cappella', 'print_failed', 'vocal_skipped'}


def _block_rms(x: np.ndarray, block: int, count: int) -> np.ndarray:
    mono = np.asarray(x, dtype=np.float64)
    if mono.ndim > 1:
        mono = np.sqrt(np.mean(mono ** 2, axis=1))
    else:
        mono = np.abs(mono)
    out = np.empty(count)
    for i in range(count):
        seg = mono[i * block:(i + 1) * block]
        out[i] = float(np.sqrt(np.mean(seg ** 2)))
    return out


def master_envelope(premix, master, rate: int, block_s: float = 0.05) -> np.ndarray:
    """Per-sample master/premix RMS ratio, clipped to [0, 4], with the premix's length."""
    premix = np.asarray(premix)
    master = np.asarray(master)
    total = len(premix)
    n = min(total, len(master))
    block = max(1, int(block_s * rate))
    count = n // block
    if count < 1:
        return np.ones(total)
    pre = _block_rms(premix[:n], block, count)
    mas = _block_rms(master[:n], block, count)
    ratio = np.where(pre > 1e-9, mas / np.maximum(pre, 1e-9), 1.0)
    ratio = np.clip(ratio, 0.0, 4.0)
    centers = (np.arange(count) + 0.5) * block
    env = np.interp(np.arange(n), centers, ratio)
    if n < total:
        env = np.concatenate([env, np.full(total - n, env[-1])])
    return env


def _has_prints(result: dict) -> bool:
    return all(result.get(k) and Path(result[k]).is_file()
               for k in ('album_vocal_print', 'album_rest_print'))


def processed_prints(result: dict):
    """(vocal, rest, rate) with the master's gain and limiting applied, or None."""
    if not _has_prints(result) or not result.get('file'):
        return None
    premix_path = result.get('album_premix')
    if not premix_path or not Path(premix_path).is_file():
        return None
    try:
        vocal, rate = load_audio(result['album_vocal_print'])
    except ValueError:  # silent or too-short vocal print: the caller says so
        raise
    except (RuntimeError, OSError):
        return None
    try:
        rest, _ = load_audio(result['album_rest_print'])
        premix, _ = load_audio(premix_path)
        master, _ = load_audio(result['file'])
    except (ValueError, RuntimeError, OSError):
        return None
    env = master_envelope(premix, master, rate)[:, None]

    def apply(x):
        e = env if len(env) >= len(x) else np.concatenate([env, np.full((len(x) - len(env), 1), env[-1])])
        return (x * e[:len(x)]).astype(np.float32)

    return apply(vocal), apply(rest), rate


def _rating(stars, margins) -> dict:
    if stars is None:
        return {'state': 'unrated', 'stars': None}
    return {'state': 'pass' if stars >= margins['rating_pass'] else 'fail', 'stars': stars}


def _mean(entries, system, key) -> float:
    return float(np.mean([e['analysis'][system][key] for e in entries]))


def check_fingerprint(library: dict, settings: dict) -> str:
    """What a verdict was measured against: the targets, the whole library and the settings.

    A stored verdict whose fingerprint differs from the current one is out of date.
    """
    def part(entries):
        return sorted([_key(e['path']), e.get('signature') or '', e.get('settings_hash') or '']
                      for e in entries)
    # release/spectrum are checked live (never stored in a verdict): changing them must not stale it.
    hashed = {k: v for k, v in settings.items() if k not in ('release', 'spectrum')}
    analyzed = [e for e in library.get('entries', []) if e.get('analysis') is not None]
    data = {'targets': part(target_entries(library)), 'library': part(analyzed), 'settings': hashed}
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode('utf-8')).hexdigest()


def check_song(row: dict, library: dict, settings: dict, ratings: dict) -> dict:
    margins = settings['margins']
    fingerprint = check_fingerprint(library, settings)
    result = row['result']
    master_path = result.get('file')
    # Hash first: an existing but undecodable master must still store a verdict that
    # matches the page's hash, so the Next step says "produce again", not "run the check".
    try:
        master_hash = file_sha256(master_path)
    except (OSError, TypeError, ValueError):
        master_hash = ''
    try:
        audio, rate = load_audio(master_path)
    except (ValueError, RuntimeError, OSError, TypeError):
        return apply_ratings({'master_hash': master_hash, 'fingerprint': fingerprint,
                              'status': 'incomplete', 'rows': {
            'car': {'state': 'no_vocal', 'vocal_db': None, 'harsh_delta_db': None,
                    'bass_delta_db': None, 'reasons': ['reproduce']},
            'mono': {'state': 'fail', 'reasons': ['reproduce']},
            'phone': {'state': 'note', 'notes': []},
            'earbuds_sim': {'state': 'note', 'notes': []}}}, ratings, settings)
    tone = measure_systems(audio, rate, settings)
    analyzed = [e for e in library['entries'] if e.get('analysis') is not None]
    targets = target_entries(library)

    car_reasons: list[str] = []
    harsh_delta = bass_delta = None
    if targets:
        harsh_delta = tone['car']['harsh_db'] - _mean(targets, 'car', 'harsh_db')
        bass_delta = tone['car']['low_db'] - _mean(targets, 'car', 'low_db')
        if harsh_delta > margins['harsh_db']:
            car_reasons.append('harsh')
        if bass_delta > margins['bass_db']:
            car_reasons.append('bass_swell')
        if tone['car']['harsh_db'] > max(e['analysis']['car']['harsh_db'] for e in analyzed):
            car_reasons.append('harsh_beyond_library')
        if tone['car']['low_db'] > max(e['analysis']['car']['low_db'] for e in analyzed):
            car_reasons.append('bass_beyond_library')
    else:
        car_reasons.append('no_references')

    # Vocal check
    status = result.get('album_vocal_status')
    prints = None
    no_vocal_reason = None
    if row.get('kind') != 'stems':
        no_vocal_reason = 'no_stems'
    elif status == 'no_vocal_stem':
        no_vocal_reason = 'instrumental'
    elif status == 'all_vocal':
        no_vocal_reason = 'a_cappella'
    elif status == 'print_failed':
        no_vocal_reason = 'print_failed'
    elif status != 'ok':
        no_vocal_reason = 'reproduce'
    else:
        try:
            prints = processed_prints(result)
        except ValueError:  # load_audio refuses silent or too-short prints
            prints = False
        if prints is None:
            no_vocal_reason = 'reproduce'

    vocal_db = None
    mono_reasons: list[str] = []
    if prints is False:
        car_state = 'fail'
        car_reasons.insert(0, 'vocal_silent')
    elif no_vocal_reason in ('instrumental', 'a_cappella'):
        car_reasons.insert(0, no_vocal_reason)
        car_state = 'fail' if any(r not in _NON_FAILING for r in car_reasons) else 'pass'
    elif no_vocal_reason:
        car_state = 'no_vocal'
        car_reasons.insert(0, no_vocal_reason)
    else:
        vocal, rest, prate = prints
        vocal_db = vocal_clarity_db(vocal, rest, prate, settings, system='car')
        if vocal_db is None:
            car_reasons.insert(0, 'vocal_silent')
        elif vocal_db < margins['vocal_db']:
            car_reasons.insert(0, 'vocal_buried')
        car_state = 'fail' if any(r not in _NON_FAILING for r in car_reasons) else 'pass'
        mono_db = vocal_clarity_db(vocal, rest, prate, settings, system='mono')
        plain_db = vocal_clarity_db(vocal, rest, prate, settings, system=None)
        if mono_db is not None and plain_db is not None \
                and mono_db - plain_db < -margins['mono_max_vocal_drop_db']:
            mono_reasons.append('mono_vocal_drop')

    plain = tone['plain']
    mono_part = []
    if plain['mono_correlation'] < margins['mono_min_correlation']:
        mono_part.append('mono_phase')
    if plain['mono_loss_db'] < -margins['mono_max_loss_db']:
        mono_part.append('mono_loss')
    mono_reasons = mono_part + mono_reasons

    phone_notes = ['thin_bass'] if tone['phone']['low_db'] < plain['low_db'] - THIN_BASS_DB else []
    earbuds_notes = []
    if targets and tone['earbuds']['harsh_db'] - _mean(targets, 'earbuds', 'harsh_db') > margins['harsh_db']:
        earbuds_notes.append('earbuds_harsh')

    car_row = {'state': car_state, 'vocal_db': vocal_db, 'harsh_delta_db': harsh_delta,
               'bass_delta_db': bass_delta, 'reasons': car_reasons}
    if no_vocal_reason == 'print_failed':
        car_row['print_error'] = result.get('album_vocal_print_error')
    rows = {
        'car': car_row,
        'mono': {'state': 'fail' if mono_reasons else 'pass', 'reasons': mono_reasons},
        'phone': {'state': 'note', 'notes': phone_notes},
        'earbuds_sim': {'state': 'note', 'notes': earbuds_notes},
    }
    return apply_ratings({'master_hash': master_hash, 'fingerprint': fingerprint,
                          'status': 'incomplete', 'rows': rows},
                         ratings, settings)


_LEGACY_REASONS = {'no_vocal_stem': 'instrumental', 'all_vocal': 'a_cappella'}


def _migrate_car(rows: dict) -> bool:
    """Map v0.30 car reasons onto today's and recompute the car state like check_song does."""
    car = rows.get('car') or {}
    reasons = car.get('reasons') or []
    if not any(r in _LEGACY_REASONS for r in reasons):
        return False
    car['reasons'] = [_LEGACY_REASONS.get(r, r) for r in reasons]
    car['state'] = 'fail' if any(r not in _NON_FAILING for r in car['reasons']) else 'pass'
    return True


def _status_from_rows(rows: dict) -> str:
    states = [rows.get(k, {}).get('state') for k in ('headphones', 'earbuds', 'car', 'mono')]
    no_refs = 'no_references' in rows.get('car', {}).get('reasons', [])
    if 'unrated' in states or 'no_vocal' in states or no_refs:
        return 'incomplete'
    return 'pass' if all(s == 'pass' for s in states) else 'not_yet'


def upgrade_legacy(verdict: dict) -> dict:
    """The verdict with v0.30 reasons (no_vocal_stem, all_vocal) mapped to instrumental / a_cappella.

    A stored verdict stays current when only these texts changed, so it is upgraded when read.
    Returns the same object when there is nothing to upgrade.
    """
    if not any(r in _LEGACY_REASONS for r in ((verdict.get('rows') or {}).get('car') or {}).get('reasons') or []):
        return verdict
    out = copy.deepcopy(verdict)
    _migrate_car(out['rows'])
    out['status'] = _status_from_rows(out['rows'])
    return out


def apply_ratings(verdict: dict, ratings: dict, settings: dict, *, vocal_skipped: bool = False) -> dict:
    """A copy of the verdict with the rating rows and the status rebuilt from these ratings.

    The one place where PASS / NOT YET / incomplete is decided. 'no_references' in the
    car row means nothing in the library was analyzed, so there is no verdict yet.
    With vocal_skipped, a car row stuck on 'print_failed' is decided from its other reasons.
    """
    margins = settings['margins']
    rows = copy.deepcopy(verdict.get('rows', {}))
    _migrate_car(rows)
    car = rows.get('car', {})
    if vocal_skipped and 'print_failed' in car.get('reasons', []):
        car['reasons'] = ['vocal_skipped' if r == 'print_failed' else r for r in car['reasons']]
        car['state'] = 'fail' if any(r not in _NON_FAILING for r in car['reasons']) else 'pass'
    rows['headphones'] = _rating(ratings.get('headphones'), margins)
    rows['earbuds'] = _rating(ratings.get('earbuds'), margins)
    status = _status_from_rows(rows)
    out = copy.deepcopy(verdict)
    out['rows'] = {'headphones': rows.pop('headphones'), 'earbuds': rows.pop('earbuds'), **rows}
    out['status'] = status
    return out
