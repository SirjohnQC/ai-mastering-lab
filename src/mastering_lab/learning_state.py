"""Ratings, stored checks and the always-one-action "Next step" for the LEARNING tab.

State lives in settings/learning_state.json, keyed by album track path, so the
ALBUM page (which keeps album_project.json in memory) can never overwrite it.
"""
from __future__ import annotations

import json
import os
from collections import namedtuple
from pathlib import Path

from .learning_check import REASON_TEXT, _NON_FAILING, upgrade_legacy
from .plugin_suggest import load_installed, normalize
from .release_report import is_failed_report, report_for
from .release_rules import overall, qc_sort

SYSTEMS = ('headphones', 'earbuds')
# Statuses of an album song with a rendered master. 'needs_review' masters failed the album QC
# but exist: they are checked and rated like the others, and their QC review is its own step.
PRODUCED = ('qc_pass', 'needs_review')

_NO_REPORT = object()  # report not passed at all: a pre-release caller (until the UI passes it)

NextStep = namedtuple('NextStep', 'code fr en action track')


def _empty() -> dict:
    return {'schema': 1, 'ratings': {}, 'checks': {}, 'release': {}, 'vocal_skipped': {}, 'spectrum_seen': {}}


def state_path(root) -> Path:
    return Path(root) / 'settings' / 'learning_state.json'


def _durable_reports(reports: dict) -> dict:
    """Only reports that are a verdict on the master: a check that failed to run is never kept."""
    return {path: r for path, r in reports.items() if isinstance(r, dict) and not is_failed_report(r)}


def load_state(root) -> dict:
    try:
        data = json.loads(state_path(root).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    data.setdefault('schema', 1)
    for key in ('ratings', 'checks', 'release', 'vocal_skipped', 'spectrum_seen'):
        if not isinstance(data.get(key), dict):
            data[key] = {}
    data['release'] = _durable_reports(data['release'])
    if not isinstance(data.get('premaster', {}), dict):
        data['premaster'] = {}
    return data


def save_state(root, state: dict) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    try:
        durable = {**state, 'release': _durable_reports(state.get('release') or {})}
        tmp.write_text(json.dumps(durable, indent=2, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, path)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def set_rating(state: dict, track_path: str, master_hash: str, system: str, stars: int) -> None:
    if system not in SYSTEMS:
        raise ValueError(f'unknown system: {system!r}')
    if isinstance(stars, bool) or not isinstance(stars, int) or not 1 <= stars <= 5:
        raise ValueError('stars must be an integer from 1 to 5')
    entry = state.setdefault('ratings', {}).get(track_path)
    if not entry or entry.get('master_hash') != master_hash:
        entry = {'master_hash': master_hash}
        state['ratings'][track_path] = entry
    entry[system] = stars


def ratings_for(state: dict, track_path: str, master_hash: str) -> dict:
    entry = state.get('ratings', {}).get(track_path)
    if not entry or entry.get('master_hash') != master_hash:
        return {'headphones': None, 'earbuds': None}
    return {s: entry.get(s) for s in SYSTEMS}


def store_check(state: dict, track_path: str, verdict: dict) -> None:
    state.setdefault('checks', {})[track_path] = verdict


def check_for(state: dict, track_path: str, master_hash: str, fingerprint: str | None = None) -> dict | None:
    """The stored verdict if it is for this master and (given a fingerprint) these references and settings."""
    verdict = state.get('checks', {}).get(track_path)
    if not verdict or not master_hash or verdict.get('master_hash') != master_hash:
        return None
    if fingerprint is not None and verdict.get('fingerprint') != fingerprint:
        return None  # references, library or settings changed since: out of date
    return upgrade_legacy(verdict)


def set_vocal_skipped(state: dict, track_path: str, skipped: bool) -> None:
    store = state.setdefault('vocal_skipped', {})
    if skipped:
        store[track_path] = True
    else:
        store.pop(track_path, None)


def vocal_skipped(state: dict, track_path: str) -> bool:
    return bool((state.get('vocal_skipped') or {}).get(track_path))


def mark_spectrum_seen(state: dict, master_hash: str) -> None:
    state.setdefault('spectrum_seen', {})[master_hash] = True


def spectrum_seen(state: dict, master_hash: str) -> bool:
    return bool((state.get('spectrum_seen') or {}).get(master_hash))


# ---- AI pre-master learning record (spec section 10): nothing learns from it yet ----------
PREMASTER_VERDICTS = ('after', 'before', 'same')
_PREMASTER_WAVS = ('before_wav', 'after_wav')


def store_premaster_record(state: dict, track_path: str, master_hash: str, report: dict) -> None:
    """Keep the pre-master report of this master (without the wav paths) and an empty verdict.

    Records are kept per (song, master hash): a re-produced song keeps the earlier masters'
    records and verdicts, for the later learning loop."""
    record = json.loads(json.dumps({k: v for k, v in (report or {}).items() if k not in _PREMASTER_WAVS},
                                   default=str))
    record['owner_verdict'] = None
    songs = state.setdefault('premaster', {})
    if not isinstance(songs.get(track_path), dict):
        songs[track_path] = {}
    songs[track_path][master_hash] = record


def premaster_record(state: dict, track_path: str, master_hash: str) -> dict | None:
    if not master_hash:
        return None
    song = (state.get('premaster') or {}).get(track_path)
    record = song.get(master_hash) if isinstance(song, dict) else None
    return record if isinstance(record, dict) else None


def set_premaster_verdict(state: dict, track_path: str, master_hash: str, verdict: str) -> bool:
    """The owner's Before/After preference. False when there is no record for this master."""
    if verdict not in PREMASTER_VERDICTS:
        raise ValueError(f'unknown pre-master verdict: {verdict!r}')
    record = premaster_record(state, track_path, master_hash)
    if record is None:
        return False
    record['owner_verdict'] = verdict
    return True


def _step(code, fr, en, action, track=None) -> NextStep:
    return NextStep(code, fr, en, action, track)


def _reasons(verdict: dict, row: str) -> list[str]:
    return list(verdict.get('rows', {}).get(row, {}).get('reasons', []))


_PEAK_ROWS = ('true_peak', 'clipping')


def _track_result(track: dict) -> dict:
    result = dict(track.get('result') or {})
    result.setdefault('status', track.get('status'))
    return result


def _release_block(track: dict, report: dict, release: dict | None = None):
    """Why this checked master can't be uploaded: ('peak'|'loudness'|'rule'|'spectrum', detail) or None.

    detail is the blocking rule row or spectrum finding (None for peak/loudness from the QC sort).
    """
    blocks = [r for r in report.get('rules') or [] if r.get('severity') == 'block']
    blocks.sort(key=lambda r: r.get('code') != 'not_measured')  # a check that could not run comes first
    if any(r.get('code') in _PEAK_ROWS for r in blocks):
        return 'peak', None
    qc, why = qc_sort(_track_result(track), release)
    if qc == 'blocked' and why == 'peak':
        return 'peak', None
    if qc == 'blocked' and why == 'loudness':
        return 'loudness', None
    if blocks or overall(report.get('rules') or []) == 'block':
        return 'rule', blocks[0] if blocks else None
    if qc == 'blocked':
        return 'rule', None
    for f in report.get('spectrum') or []:
        if f.get('severity') == 'block':
            return 'spectrum', f
    return None


_SHORT = {'peak': ('crête (true peak) trop haute', 'true peak too high'),
          'loudness': ('volume loin de la cible', 'loudness far from the target')}


def blocked_reasons(project: dict, state: dict, hashes: dict, key: str, release: dict | None = None) -> dict:
    """{track path: (fr, en)} short reason, for each song whose current report blocks the upload."""
    out = {}
    for t in project.get('tracks', []):
        report = report_for(state, t['path'], hashes.get(t['path']), key)
        if not report or report.get('error'):
            continue
        block = _release_block(t, report, release)
        if block is None:
            continue
        kind, detail = block
        if kind in _SHORT:
            out[t['path']] = _SHORT[kind]
        elif detail:
            out[t['path']] = (detail.get('fr', ''), detail.get('en', ''))
        else:
            out[t['path']] = ('contrôle qualité non passé', 'quality check not passed')
    return out


def song_status(track: dict, master_hash: str | None, verdict: dict | None, *,
                report=_NO_REPORT, vocal_skipped: bool = False, release: dict | None = None) -> str:
    """One honest word per album song for the ALBUM badges.

    'ready', 'checking', 'release_blocked', 'pass', 'print_failed', 'not_yet', 'not_rated', 'unchecked',
    'reproduce', 'no_stems' or 'unproduced'. `verdict` must be the current one (None when missing
    or out of date) and `report` the current release report (None while it is being made; left
    out entirely, a passing verdict stays plain 'pass' like before the release check existed).
    An instrumental or a cappella song passes: it is not a status of its own.
    """
    if track.get('status') not in PRODUCED:
        return 'unproduced'
    if not master_hash:
        return 'reproduce'
    if verdict is None:
        return 'unchecked'
    if verdict.get('status') == 'pass':
        if report is _NO_REPORT:
            return 'pass'
        if report is None:
            return 'checking'
        if report.get('error') or _release_block(track, report, release) is not None:
            return 'release_blocked'
        return 'ready'
    if verdict.get('status') == 'not_yet':
        return 'not_yet'
    car = _reasons(verdict, 'car')
    for code in ('reproduce', 'no_stems'):
        if code in car:
            return code
    if 'print_failed' in car and not vocal_skipped:
        return 'print_failed'
    return 'unchecked' if 'no_references' in car else 'not_rated'


def ready_summary(project: dict, statuses: dict, blocked_reasons: dict) -> tuple[str, str]:
    """('Prêts à envoyer : 3 sur 4 · …', 'Ready to upload: 3 of 4 · Song 2: true peak too high')."""
    tracks = project.get('tracks', [])
    ready = sum(1 for t in tracks if statuses.get(t['path']) == 'ready')
    fr = f'Prêtes à envoyer : {ready} sur {len(tracks)}'
    en = f'Ready to upload: {ready} of {len(tracks)}'
    for n, t in enumerate(tracks, 1):
        if t['path'] in blocked_reasons:
            why_fr, why_en = blocked_reasons[t['path']]
            return f'{fr} · Chanson {n} : {why_fr}', f'{en} · Song {n}: {why_en}'
    return fr, en


def _first_failing(verdict: dict) -> str | None:
    for row in ('car', 'mono'):
        for code in _reasons(verdict, row):
            if code not in _NON_FAILING:
                return code
    return None


def next_step(library: dict, project: dict, state: dict, *,
              analyzing: tuple[int, int] | None, hashes: dict, fingerprint: str | None = None,
              report_key: str | None = None, release: dict | None = None) -> NextStep:
    """The one thing the owner should do now. The first matching rule wins."""
    entries = library.get('entries', [])
    if not entries:
        return _step('add_songs',
                     'Ajoute quelques chansons que tu aimes dans la bibliothèque.',
                     'Add a few songs you like to the library.', 'add_songs')
    if analyzing is not None:
        done, total = analyzing
        n = min(done + 1, total)  # the song being analyzed right now
        return _step('analyzing',
                     f'Analyse de {n} sur {total} chansons… tu peux continuer à travailler.',
                     f'Analyzing {n} of {total} songs… you can keep working.', None)
    if not any(e.get('analysis') is not None for e in entries):
        return _step('add_songs',
                     'Aucune chanson n’a pu être analysée. Ajoute d’autres chansons (MP3 ou WAV lisibles).',
                     'None of the songs could be analyzed. Add other songs (readable MP3 or WAV).',
                     'add_songs')
    if not library.get('album_targets') and state.get('targets_skipped') is not True:
        return _step('tick_targets',
                     'Coche les chansons dont cet album doit se rapprocher (ou utilise toute la bibliothèque).',
                     'Tick the songs this album should sound like (or use the whole library).',
                     'tick_targets')

    tracks = project.get('tracks', [])
    if not tracks or any(t.get('status') not in PRODUCED for t in tracks):
        return _step('go_album',
                     'Produis d’abord l’album : va sur l’onglet ALBUM.',
                     'Produce the album first.', 'go_album')

    checks: dict[str, dict] = {}
    for t in tracks:
        h = hashes.get(t['path'])
        if not h:  # produced, but the master file can't be read: checking can't help
            return _step('reproduce',
                         f'Le master de « {t["title"]} » est introuvable ou illisible : produis-la à nouveau sur l’onglet ALBUM.',
                         f'The master of “{t["title"]}” is missing or unreadable: produce it again on the ALBUM tab.',
                         'reproduce', t['path'])
        verdict = check_for(state, t['path'], h, fingerprint)
        if verdict is None:
            return _step('run_check',
                         f'Lance la vérification de « {t["title"]} ».',
                         f'Run the check for “{t["title"]}”.', 'run_check', t['path'])
        checks[t['path']] = verdict

    def car_has(code):
        return next((t for t in tracks if code in _reasons(checks[t['path']], 'car')), None)

    t = car_has('reproduce')
    if t:
        return _step('reproduce',
                     f'« {t["title"]} » a été produite avec une ancienne version ou ses fichiers sont illisibles : produis-la à nouveau.',
                     f'“{t["title"]}” was produced with an older version or its files are unreadable: produce it again.',
                     'reproduce', t['path'])
    t = car_has('no_stems')
    if t:
        return _step('add_stems',
                     f'« {t["title"]} » est en stéréo sans pistes séparées : ajoute les stems pour pouvoir vérifier la voix.',
                     f'“{t["title"]}” is plain stereo without stems: add the stems so the vocal can be checked.',
                     'add_stems', t['path'])
    for n, t in enumerate(tracks, 1):
        car = checks[t['path']].get('rows', {}).get('car', {})
        if 'print_failed' in car.get('reasons', []) and not vocal_skipped(state, t['path']):
            reason = car.get('print_error') or '?'
            return _step('print_failed',
                         f'Impossible de préparer la vérification de la voix de la chanson {n} : {reason}.',
                         f'Couldn\'t prepare Song {n}\'s vocal check: {reason}.',
                         'print_failed', t['path'])

    for t in tracks:
        rated = ratings_for(state, t['path'], hashes[t['path']])
        for system in ('earbuds', 'headphones'):
            if rated[system] is None:
                fr_sys = 'les écouteurs' if system == 'earbuds' else 'le casque'
                return _step('play_rate',
                             f'Écoute « {t["title"]} » sur {fr_sys} et donne-lui une note de 1 à 5 étoiles.',
                             f'Listen to “{t["title"]}” on {system} and give it 1 to 5 stars.',
                             'play_rate', t['path'])

    later_fr = 'La correction viendra avec Hermes plus tard ; pour l’instant, ajuste le mix et relance la vérification.'
    later_en = 'Fixing comes with Hermes later; for now adjust the mix and run the check again.'
    for t in tracks:
        verdict = checks[t['path']]
        if verdict.get('status') == 'pass':
            continue
        code = _first_failing(verdict)
        car_failed = verdict.get('rows', {}).get('car', {}).get('state') == 'fail'
        if code and code in REASON_TEXT:
            why_fr, why_en = REASON_TEXT[code]
        else:
            why_fr = 'Une note est inférieure à 4 étoiles ou la vérification est incomplète.'
            why_en = 'A rating is below 4 stars or the check is incomplete.'
        return _step('hear_car' if car_failed else 'fix_mix',
                     f'« {t["title"]} » n’est pas encore prête : {why_fr} {later_fr}',
                     f'“{t["title"]}” is not there yet: {why_en} {later_en}',
                     'hear_car' if car_failed else 'go_album', t['path'])

    for n, t in enumerate(tracks, 1):
        if t.get('premaster_off'):
            continue
        record = premaster_record(state, t['path'], hashes[t['path']])
        if record and record.get('enabled') and record.get('owner_verdict') == 'before':
            return _step('premaster_worse',
                         f'Chanson {n} : le pré-master te semblait moins bon. Produis cette chanson sans lui.',
                         f'Song {n}: the pre-master sounded worse to you. Produce this song without it.',
                         'produce_no_premaster', t['path'])

    if report_key is not None:
        step = _release_step(tracks, state, hashes, report_key, release)
        if step:
            return step

    n = len(tracks)
    if n == 1:
        fr = 'Ta chanson est prête à être envoyée. Ensuite : Vérifier et exporter sur l’onglet ALBUM.'
        en = 'Your song is ready to upload. Next: Check & export on the ALBUM tab.'
    else:
        fr = f'Les {n} chansons sont prêtes à être envoyées. Ensuite : Vérifier et exporter sur l’onglet ALBUM.'
        en = f'All {n} songs are ready to upload. Next: Check & export on the ALBUM tab.'
    return _step('done', fr, en, 'go_album')


def _has_pro_l2() -> bool:
    return any('prol2' in normalize(name) for name in load_installed() or [])


def _blocked_step(n: int, t: dict, kind: str, detail) -> NextStep:
    again_fr, again_en = 'Produis-la à nouveau sur l’onglet ALBUM.', 'Produce it again on the ALBUM tab.'
    if kind == 'peak':
        pro_l2 = _has_pro_l2()
        fr = (f'Chanson {n} : le true peak est trop haut pour le streaming, même après un nouvel essai automatique. '
              'Le mix crête trop fort avant le mastering : baisse le groupe le plus fort sur l’onglet ALBUM'
              f'{" (ou utilise Pro-L 2 dessus)" if pro_l2 else ""}, puis produis à nouveau.')
        en = (f'Song {n}: true peak too high for streaming, even after an automatic retry. '
              'The mix peaks too hard before mastering: lower the loudest group on the ALBUM tab'
              f'{" (or use Pro-L 2 on it)" if pro_l2 else ""}, then produce again.')
    elif kind == 'loudness':
        lufs = (t.get('result') or {}).get('output_lufs')
        txt = f'{lufs:.1f}' if isinstance(lufs, (int, float)) and not isinstance(lufs, bool) else '?'
        fr = (f'Chanson {n} : le volume reste hors cible après le nouvel essai automatique ({txt} LUFS). '
              'Le mix est très faible ou très dynamique : monte les groupes les plus faibles sur l’onglet ALBUM, puis produis à nouveau.')
        en = (f'Song {n}: loudness is still off target after the automatic retry ({txt} LUFS). '
              'The mix is very quiet or very dynamic: raise the quietest groups on the ALBUM tab, then produce again.')
    elif (detail or {}).get('code') == 'not_measured':
        return _step('release_blocked',
                     f'Chanson {n} : la vérification avant l’envoi n’a pas pu mesurer le volume et le true peak (FFmpeg). Vérifie à nouveau.',
                     f'Song {n}: the release check could not measure loudness and true peak (FFmpeg). Check again.',
                     'check_again', t['path'])
    else:
        why_fr = (detail or {}).get('fr') or 'Le contrôle qualité n’est pas passé.'
        why_en = (detail or {}).get('en') or 'The quality check did not pass.'
        fr, en = f'Chanson {n} : {why_fr} {again_fr}', f'Song {n}: {why_en} {again_en}'
    return _step('release_blocked', fr, en, 'go_album', t['path'])


def _release_step(tracks: list, state: dict, hashes: dict, key: str, release: dict | None = None) -> NextStep | None:
    """Release checking, errors, blocks and the spectrum look, in that order (None when all clear)."""
    reports = {}
    for n, t in enumerate(tracks, 1):
        report = report_for(state, t['path'], hashes[t['path']], key)
        if report is None:
            return _step('release_checking',
                         f'Vérification de la chanson {n} avant l’envoi… tu peux continuer à travailler.',
                         f'Checking Song {n} for upload… you can keep working.', None, t['path'])
        if report.get('error'):
            err = report['error']
            return _step('release_error',
                         f'Chanson {n} : la vérification avant l’envoi n’a pas pu se faire : {err}. Vérifie à nouveau.',
                         f'Song {n}: the release check could not run: {err}. Check again.',
                         'check_again', t['path'])
        reports[t['path']] = report
    for n, t in enumerate(tracks, 1):
        block = _release_block(t, reports[t['path']], release)
        if block:
            return _blocked_step(n, t, *block)
    for n, t in enumerate(tracks, 1):
        report = reports[t['path']]
        if spectrum_seen(state, hashes[t['path']]):
            continue
        finding = next((f for f in report.get('spectrum') or [] if f.get('severity') == 'warn'), None)
        if finding is None:
            continue
        sug = finding.get('suggestion') or {}
        fix_fr = (sug.get('fr') or 'un réglage doux avec un égaliseur ou un filtre').rstrip('.')
        fix_en = (sug.get('en') or 'a gentle fix with an EQ or a filter').rstrip('.')
        return _step('review_spectrum',
                     f'La chanson {n} a un point à regarder : {finding.get("fr", "")} Regarde-le : bouton « Voir l’image ». Correction suggérée : {fix_fr}.',
                     f'Song {n} has something to look at: {finding.get("en", "")} Look at it: “Show the picture” button. Suggested fix: {fix_en}.',
                     'review_spectrum', t['path'])
    return None
