"""Ratings, stored checks and the always-one-action "Next step" for the LEARNING tab.

State lives in settings/learning_state.json, keyed by album track path, so the
ALBUM page (which keeps album_project.json in memory) can never overwrite it.
"""
from __future__ import annotations

import json
import os
from collections import namedtuple
from pathlib import Path

from .learning_check import REASON_TEXT, _NON_FAILING

SYSTEMS = ('headphones', 'earbuds')
# Statuses of an album song with a rendered master. 'needs_review' masters failed the album QC
# but exist: they are checked and rated like the others, and their QC review is its own step.
PRODUCED = ('qc_pass', 'needs_review')

NextStep = namedtuple('NextStep', 'code fr en action track')


def _empty() -> dict:
    return {'schema': 1, 'ratings': {}, 'checks': {}}


def state_path(root) -> Path:
    return Path(root) / 'settings' / 'learning_state.json'


def load_state(root) -> dict:
    try:
        data = json.loads(state_path(root).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    data.setdefault('schema', 1)
    for key in ('ratings', 'checks'):
        if not isinstance(data.get(key), dict):
            data[key] = {}
    return data


def save_state(root, state: dict) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    try:
        tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding='utf-8')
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
    return verdict


def _step(code, fr, en, action, track=None) -> NextStep:
    return NextStep(code, fr, en, action, track)


def _reasons(verdict: dict, row: str) -> list[str]:
    return list(verdict.get('rows', {}).get(row, {}).get('reasons', []))


def song_status(track: dict, master_hash: str | None, verdict: dict | None) -> str:
    """One honest word per album song for the ALBUM badges.

    'pass', 'not_yet', 'not_rated', 'unchecked', 'reproduce', 'no_stems', 'no_vocal_stem'
    or 'unproduced'. `verdict` must be the current one (None when missing or out of date).
    """
    if track.get('status') not in PRODUCED:
        return 'unproduced'
    if not master_hash:
        return 'reproduce'
    if verdict is None:
        return 'unchecked'
    if verdict.get('status') in ('pass', 'not_yet'):
        return verdict['status']
    car = _reasons(verdict, 'car')
    for code in ('reproduce', 'no_stems', 'no_vocal_stem'):
        if code in car:
            return code
    return 'unchecked' if 'no_references' in car else 'not_rated'


def _first_failing(verdict: dict) -> str | None:
    for row in ('car', 'mono'):
        for code in _reasons(verdict, row):
            if code not in _NON_FAILING:
                return code
    return None


def next_step(library: dict, project: dict, state: dict, *,
              analyzing: tuple[int, int] | None, hashes: dict, fingerprint: str | None = None) -> NextStep:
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
    t = car_has('no_vocal_stem')
    if t:
        return _step('no_vocal_stem',
                     f'« {t["title"]} » n’a pas de piste voix reconnue : nomme le fichier voix avec « voix » ou « vocal » dans son nom, puis produis à nouveau sur l’onglet ALBUM.',
                     f'“{t["title"]}” has no recognized vocal stem: name the vocal file so it contains “vocal” or “voix”, then produce again on the ALBUM tab.',
                     'go_album', t['path'])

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
        if t.get('status') == 'needs_review':
            return _step('needs_review',
                         f'Vérifie le contrôle qualité de la chanson {n} (« {t["title"]} ») sur l’onglet ALBUM : son master ne l’a pas passé.',
                         f'Review the QC of Song {n} (“{t["title"]}”) on the ALBUM tab: its master did not pass it.',
                         'go_album', t['path'])

    n = len(tracks)
    return _step('done',
                 f'{"Les" if n > 1 else "La"} {n} chanson{"s sont bonnes" if n > 1 else " est bonne"} partout. Ensuite : Vérifier et exporter sur l’onglet ALBUM.',
                 f'All {n} songs are good everywhere. Next: Check & export on the ALBUM tab.',
                 'go_album')
