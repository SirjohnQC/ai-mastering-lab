"""Reference library for the Learning tab (schema 2) with legacy import and a schema-1 compat file."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path

import numpy as np

from .learning_audio import file_signature, load_audio, mp3_bitrate_kbps
from .learning_measure import measure_systems

SCHEMA = 2
SUPPORTED = {'.wav', '.flac', '.mp3'}
LOW_BITRATE_KBPS = 128
LOW_BITRATE_MAX_HZ = 16000


def library_path(root) -> Path:
    return Path(root) / 'settings' / 'reference_library.json'


def _compat_path(root) -> Path:
    return Path(root) / 'settings' / 'reference_learning.json'


def _key(path) -> str:
    return os.path.normcase(str(Path(path).resolve())).casefold()


def _empty() -> dict:
    return {'schema': SCHEMA, 'entries': [], 'album_targets': []}


def _new_entry(path) -> dict:
    return {'path': str(path), 'title': Path(path).stem, 'signature': '', 'bitrate_kbps': None,
            'low_bitrate': False, 'analysis': None, 'error': ''}


def import_legacy(root) -> dict:
    """Build a library from the old reference_learning.json (entries unanalyzed)."""
    library = _empty()
    legacy = Path(root).parent / 'ai-mastering-lab-starter' / 'settings' / 'reference_learning.json'
    if not legacy.is_file():
        return library
    try:
        data = json.loads(legacy.read_text(encoding='utf-8'))
        raw_entries = data.get('entries', []) if isinstance(data, dict) else []
        active = data.get('active', []) if isinstance(data, dict) else []
    except (OSError, ValueError):
        return library
    seen = set()
    for item in raw_entries:
        path = item.get('path') if isinstance(item, dict) else None
        if not isinstance(path, str) or _key(path) in seen:
            continue
        seen.add(_key(path))
        entry = _new_entry(path)
        if not Path(path).exists():
            entry['error'] = 'missing file'
        library['entries'].append(entry)
    keys = {_key(e['path']) for e in library['entries']}
    for path in active:
        if isinstance(path, str) and _key(path) in keys and path not in library['album_targets']:
            library['album_targets'].append(path)
    return library


def load_library(root) -> dict:
    path = library_path(root)
    if not path.exists():
        return import_legacy(root)
    data = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(data, dict) or data.get('schema') != SCHEMA
            or not isinstance(data.get('entries'), list)
            or not isinstance(data.get('album_targets'), list)):
        raise ValueError('Invalid reference library file.')
    return data


def _atomic_write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,
                                     prefix='.library-', suffix='.tmp', delete=False) as handle:
        tmp = Path(handle.name)
    try:
        with open(tmp, 'w', encoding='utf-8') as out:
            json.dump(data, out, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save_library(root, library) -> None:
    _atomic_write_json(library_path(root), library)
    write_compat_file(root, library)


def add_paths(library, paths) -> int:
    known = {_key(e['path']) for e in library['entries']}
    added = 0
    for raw in paths:
        if Path(str(raw)).suffix.casefold() not in SUPPORTED or _key(raw) in known:
            continue
        known.add(_key(raw))
        library['entries'].append(_new_entry(raw))
        added += 1
    return added


def remove_path(library, path) -> None:
    key = _key(path)
    library['entries'] = [e for e in library['entries'] if _key(e['path']) != key]
    library['album_targets'] = [p for p in library['album_targets'] if _key(p) != key]


def set_target(library, path, ticked: bool) -> None:
    key = _key(path)
    entry = next((e for e in library['entries'] if _key(e['path']) == key), None)
    if entry is None:
        return
    others = [p for p in library['album_targets'] if _key(p) != key]
    library['album_targets'] = [*others, entry['path']] if ticked else others


def analysis_settings_hash(settings) -> str:
    """Hash of the simulation settings an analysis depends on (margins only affect verdicts)."""
    used = {k: v for k, v in settings.items() if k not in ('schema', 'margins')}
    return hashlib.sha256(json.dumps(used, sort_keys=True).encode('utf-8')).hexdigest()[:16]


def needs_analysis(entry, settings=None) -> bool:
    """True when the file is new or changed, or (given settings) was measured with other ones."""
    path = Path(entry['path'])
    if not path.is_file():
        return False
    if entry.get('analysis') is None:
        return True
    if settings is not None and entry.get('settings_hash') != analysis_settings_hash(settings):
        return True
    try:
        return entry.get('signature') != file_signature(path)
    except OSError:
        return False


def analyze_entry(entry, settings) -> dict:
    """Return an updated copy of the entry; failures are recorded in 'error'."""
    out = dict(entry)
    try:
        path = Path(entry['path'])
        signature = file_signature(path)
        bitrate = mp3_bitrate_kbps(path)
        low = bitrate is not None and bitrate <= LOW_BITRATE_KBPS
        audio, rate = load_audio(path)
        analysis = measure_systems(audio, rate, settings, max_hz=LOW_BITRATE_MAX_HZ if low else None)
        rms = float(np.sqrt(np.mean(np.square(audio.astype(np.float64)))))
        analysis['rms_dbfs'] = round(20 * math.log10(max(rms, 1e-12)), 2)
        analysis['sample_rate'] = int(rate)
        analysis['duration_seconds'] = round(len(audio) / rate, 2)
        out.update(signature=signature, bitrate_kbps=bitrate, low_bitrate=low,
                   analysis=analysis, error='', settings_hash=analysis_settings_hash(settings))
    except Exception as exc:  # corrupt files raise various soundfile/ffmpeg errors
        out.update(analysis=None, error=str(exc) or type(exc).__name__)
    return out


def target_entries(library) -> list:
    analyzed = [e for e in library['entries'] if e.get('analysis') is not None]
    ticked = {_key(p) for p in library['album_targets']}
    chosen = [e for e in analyzed if _key(e['path']) in ticked]
    return chosen or analyzed


def write_compat_file(root, library) -> None:
    """Write the schema-1 file that reference_learning.load_active_context reads."""
    entries, active = [], []
    targets = {_key(e['path']) for e in target_entries(library)}
    for e in library['entries']:
        a = e.get('analysis')
        if a is None:
            continue
        entries.append({'path': e['path'], 'features': {
            'spectral_shares': a['plain']['spectral_shares_8'],
            'crest_db': a['plain']['crest_db'],
            'rms_dbfs': a['rms_dbfs'],
            'sample_rate': a['sample_rate'],
            'duration_seconds': a['duration_seconds'],
        }})
        if _key(e['path']) in targets:
            active.append(e['path'])
    _atomic_write_json(_compat_path(root), {'schema': 1, 'entries': entries, 'active': active})
