"""Persistent, conservative album inventory and QC summaries.

No mixing is performed here. Stereo WAVs can be sent to existing technical Auto
Master. Stem folders are listed but NEVER treated as finished stereo masters.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from datetime import datetime, timezone

SCHEMA = 1


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _track(path, kind):
    path = Path(path).resolve()
    if kind not in ('stereo', 'stems'):
        raise ValueError('Type de piste invalide')
    if kind == 'stereo' and not (path.is_file() and path.suffix.lower() == '.wav'):
        raise ValueError('Auto Master album exige un WAV stéréo existant')
    if kind == 'stems' and not (path.is_dir() and len(list(path.glob('*.wav'))) >= 2):
        raise ValueError('Un dossier stems doit contenir au moins deux WAV')
    return {'path': str(path), 'kind': kind,
            'title': clean_title(path.stem if kind == 'stereo' else path.name),
            'status': 'waiting', 'result': None, 'error': ''}


def empty_project():
    return {'schema': SCHEMA, 'album': 'Mon album', 'created': _now(), 'tracks': [],
            'album_enhance': 'medium'}


def load_project(path):
    path = Path(path)
    if not path.exists():
        return empty_project()
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or data.get('schema') != SCHEMA or not isinstance(data.get('tracks'), list):
        raise ValueError('Projet album incompatible ou invalide')
    seen = set()
    for row in data['tracks']:
        if not isinstance(row, dict) or row.get('kind') not in ('stereo','stems') or not row.get('path'):
            raise ValueError('Entrée album invalide')
        identifier = str(Path(row['path']).resolve()).casefold()
        if identifier in seen:
            raise ValueError('Piste album en double')
        seen.add(identifier)
        if isinstance(row.get('title'), str):
            row['title'] = clean_title(row['title'])  # titles saved with their folder number
    return data


def save_project(path, project):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(project, indent=2, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)


def add_entries(project, paths, kind):
    known = {str(Path(t['path']).resolve()).casefold() for t in project['tracks']}
    added = 0
    for path in paths:
        row = _track(path, kind)
        key = row['path'].casefold()
        if key not in known:
            project['tracks'].append(row)
            known.add(key)
            added += 1
    return added


def discover_album(folder):
    """Only unambiguous 1-level structures; no recursive directory guessing."""
    folder = Path(folder).resolve()
    if not folder.is_dir():
        raise ValueError('Dossier album introuvable')
    songs = [(str(x), 'stereo') for x in sorted(folder.glob('*.wav'))]
    for sub in sorted(p for p in folder.iterdir() if p.is_dir()):
        stem_dir = next((p for p in (sub/'stems', sub/'stem') if p.is_dir()), None)
        if stem_dir and len(list(stem_dir.glob('*.wav'))) >= 2:
            songs.append((str(stem_dir), 'stems'))
            continue
        wavs = sorted(sub.glob('*.wav'))
        if len(wavs) == 1:
            songs.append((str(wavs[0]), 'stereo'))
        elif len(wavs) > 1:
            songs.append((str(sub), 'stems'))
    return sorted(songs, key=_song_order)


_NUMBER = re.compile(r'^\s*(\d{1,3})(?=\s*[-_.)]|\s+\D)')


def track_number(name):
    """The album position a name starts with ("01- Kids In Love" -> 1), or None."""
    match = _NUMBER.match(name)
    return int(match.group(1)) if match else None


_NUMBER_PREFIX = re.compile(r'^\s*\d{1,3}\s*[-_.)]?\s*')


def clean_title(name):
    """The song title without its album position ("01- Kids In Love" -> "Kids In Love").

    The position is added back once, by the album order, on export.
    """
    if track_number(name) is None:
        return name
    return _NUMBER_PREFIX.sub('', name, count=1).strip() or name


def _song_order(item):
    path = Path(item[0])
    name = path.parent.name if path.name.lower() in ('stems', 'stem') else (
        path.stem if path.is_file() else path.name)
    number = track_number(name)
    return (number is None, number or 0, name.casefold())


def drop_missing_waiting(project):
    """Remove songs never produced whose file or folder is gone (renamed or moved). Returns the count."""
    keep = [t for t in project['tracks']
            if t.get('result') or t.get('status', 'waiting') != 'waiting' or Path(t['path']).exists()]
    removed = len(project['tracks']) - len(keep)
    project['tracks'][:] = keep
    return removed


def order_like(project, paths):
    """Put the songs listed in paths in that order, in the slots they already hold; others stay put."""
    rank = {str(Path(p).resolve()).casefold(): i for i, p in enumerate(paths)}
    tracks = project['tracks']
    slots = [i for i, t in enumerate(tracks) if str(Path(t['path']).resolve()).casefold() in rank]
    ordered = sorted((tracks[i] for i in slots),
                     key=lambda t: rank[str(Path(t['path']).resolve()).casefold()])
    for slot, row in zip(slots, ordered):
        tracks[slot] = row



def reorder_tracks(project, ordered_paths):
    """Reorder complete track records without changing QC, sources or references.

    Exact permutation required: no missing, duplicate or extra paths.
    The independent external reference is not part of the tracks collection.
    """
    tracks = project.get('tracks')
    if not isinstance(tracks, list):
        raise ValueError('Invalid track list.')
    existing = [row['path'] for row in tracks]
    requested = list(ordered_paths)
    if (len(existing) != len(set(existing))
            or len(existing) != len(requested)
            or len(requested) != len(set(requested))
            or set(existing) != set(requested)):
        raise ValueError('Track reorder must preserve every original track exactly once.')
    lookup = {row['path']: row for row in tracks}
    project['tracks'] = [lookup[path] for path in requested]
    return project



def move_track_onto(project, source_path, target_path):
    """Move one whole song to the *original index* of another song.

    Dropping ON a card is an intuitive reorder, never replacement or deletion.
    Exact track records (QC/master metadata) remain intact. No external
    reference is inserted into the album inventory.
    """
    tracks = project.get('tracks')
    if not isinstance(tracks,list):
        raise ValueError('Invalid album track list.')
    paths = [track['path'] for track in tracks]
    if (len(paths)!=len(set(paths)) or
            source_path not in paths or target_path not in paths):
        raise ValueError('Drag must refer to two existing album tracks.')
    if source_path == target_path:
        return False
    source_index = paths.index(source_path)
    target_index = paths.index(target_path)
    moved = tracks.pop(source_index)
    tracks.insert(target_index, moved)
    return True


def album_summary(project):
    entries = []
    for idx, row in enumerate(project['tracks'], start=1):
        result = row.get('result') or {}
        entries.append({'track_number': idx, 'title': row['title'], 'kind': row['kind'],
                        'source': row['path'], 'status': row.get('status', 'waiting'),
                        'master': result.get('file'), 'lufs': result.get('output_lufs'),
                        'true_peak_dbtp': result.get('output_true_peak_dbtp'),
                        'qc_issues': result.get('qc_issues', []), 'error': row.get('error',''),
                        'candidates': result.get('album_candidates', {}),
                        'selected_candidate': result.get('album_selected_candidate'),
                        'pipeline': result.get('album_pipeline')})
    passes = [e for e in entries if e['status']=='qc_pass' and isinstance(e['lufs'], (int,float))]
    spread = round(max(e['lufs'] for e in passes) - min(e['lufs'] for e in passes), 2) if len(passes)>=2 else None
    return {'album': project.get('album','Mon album'), 'created_at': _now(),
            'tracks': entries, 'qc_pass_count': len(passes), 'total_tracks': len(entries),
            'integrated_lufs_range_db': spread,
            'warning': 'Comparaison technique seulement. La cohérence artistique et les masters de stems non traités exigent une validation.'}
