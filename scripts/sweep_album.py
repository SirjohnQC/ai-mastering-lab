"""Sweep an album's stems for hidden artifacts and print what the LEARNING row would find.

    python scripts/sweep_album.py <album project json | stems root | one song folder>
        [--click-ratio-db DB] [--dropout-drop-db DB] [--json OUT]

For each song and stem: the click, dropout, resonance and whistle counts with their times
(every finding, not only the shown ones). The stems are only read, never written. Without an
argument, the album project in settings/album_project.json is used.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402

CODES = ('click', 'dropout', 'resonance', 'whistle')
ALL = 1000  # uncapped, as the pre-master's own label check (premaster.UNCAPPED)


def song_folders(target: Path) -> list[tuple[str, Path]]:
    """(title, folder) per song: an album project json, a stems root (one folder per song)
    or a single song folder (one with WAV files in it)."""
    target = Path(target)
    if target.is_file():
        data = json.loads(target.read_text(encoding='utf-8'))
        return [(t.get('title') or Path(t['path']).name, Path(t['path']))
                for t in data.get('tracks', []) if t.get('kind') == 'stems' and t.get('path')]
    if any(target.glob('*.wav')):
        return [(target.name, target)]
    return [(p.name, p) for p in sorted(target.iterdir()) if p.is_dir()]


def _times(f: dict) -> list:
    return [round(float(a), 2) for a, _ in f.get('times') or []]


def sweep_song(folder: Path, settings: dict) -> dict:
    """{'stems': {name: {...}}, 'error': str | None} for one song folder (sources only)."""
    from mastering_lab import artifact_sweep
    from mastering_lab.premaster import _stem_names
    from mastering_lab.premaster_render import VOCAL_ROLES
    from mastering_lab.premaster_roles import role_of
    from mastering_lab.stem_mixer import config_template
    try:
        tracks = config_template(folder)['tracks']
    except (ValueError, OSError) as exc:
        return {'stems': {}, 'error': f'{type(exc).__name__}: {exc}'}
    if not tracks:
        return {'stems': {}, 'error': 'no WAV stems (still zipped?)'}
    names = _stem_names(tracks)
    sources = {n: Path(t['file']) for n, t in zip(names, tracks)}
    nested = [str(Path(t['file']).relative_to(folder)) for t in tracks
              if Path(t['file']).parent != Path(folder)]
    monos = artifact_sweep.load_monos([sources[n] for n in names])
    out = {}
    for n, t in zip(names, tracks):
        t0 = time.monotonic()
        info = sf.info(str(sources[n]))
        data, _ = sf.read(str(sources[n]), dtype='float32', always_2d=True)
        if not data.size or float(np.abs(data).max()) == 0.0:
            out[n] = {'skipped': 'silent'}
            continue
        del data
        others = artifact_sweep.mix_others([sources[m] for m in names if m != n], info.samplerate,
                                           info.frames, monos)
        r = artifact_sweep.sweep_stem(sources[n], settings, others=others, vocal=role_of(t) in VOCAL_ROLES)
        stem = {'role': role_of(t), 'error': r['error'], 'seconds': round(time.monotonic() - t0, 1)}
        for code in CODES:
            found = [f for f in r['findings'] if f['code'] == code]
            if code in ('click', 'dropout'):   # one finding carries every event
                stem[code] = {'count': sum(int(f.get('count', len(f.get('times') or []))) for f in found),
                              'at_s': [x for f in found for x in _times(f)]}
            else:
                stem[code] = {'count': len(found),
                              'at_s': [x for f in found for x in _times(f)],
                              'hz': [round(float(f['freq_hz']), 1) for f in found if f.get('freq_hz') is not None]}
        stem['other'] = sorted({f['code'] for f in r['findings'] if f['code'] not in CODES})
        out[n] = stem
    return {'stems': out, 'error': None, 'nested': nested}


def _settings(click_ratio_db=None, dropout_drop_db=None) -> dict:
    from mastering_lab.learning_simulate import DEFAULT_SETTINGS, load_settings
    try:
        settings = load_settings(ROOT)
    except (ValueError, OSError):
        settings = DEFAULT_SETTINGS
    spectrum = {**DEFAULT_SETTINGS['spectrum'], **(settings.get('spectrum') or {}),
                'res_max_findings': ALL, 'click_max_findings': ALL}
    if click_ratio_db is not None:
        spectrum['click_ratio_db'] = float(click_ratio_db)
    if dropout_drop_db is not None:
        spectrum['dropout_drop_db'] = float(dropout_drop_db)
    return {**settings, 'spectrum': spectrum}


def _line(name: str, stem: dict) -> str:
    if stem.get('skipped'):
        return f'  {name}: skipped ({stem["skipped"]})'
    if stem.get('error'):
        return f'  {name}: not checked: {stem["error"]}'
    parts = []
    for code in CODES:
        c = stem[code]
        at = ', '.join(f'{x:g}' for x in c['at_s'][:12]) + (' ...' if len(c['at_s']) > 12 else '')
        hz = f' Hz {", ".join(f"{h:g}" for h in c["hz"])}' if c.get('hz') else ''
        parts.append(f'{code} {c["count"]}' + (f' [{at}{hz}]' if c['count'] else ''))
    other = f'; also {", ".join(stem["other"])}' if stem['other'] else ''
    return f'  {name} ({stem["role"]}): ' + '; '.join(parts) + other


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument('target', nargs='?', type=Path, default=ROOT / 'settings' / 'album_project.json')
    p.add_argument('--click-ratio-db', type=float)
    p.add_argument('--dropout-drop-db', type=float)
    p.add_argument('--json', type=Path, help='also write every count and time to this file')
    a = p.parse_args(argv)
    settings = _settings(a.click_ratio_db, a.dropout_drop_db)
    spectrum = settings['spectrum']
    print(f'click_ratio_db {spectrum["click_ratio_db"]:g}, dropout_drop_db {spectrum["dropout_drop_db"]:g}')
    report = {'thresholds': {k: spectrum[k] for k in ('click_ratio_db', 'dropout_drop_db')}, 'songs': {}}
    for title, folder in song_folders(a.target):
        t0 = time.monotonic()
        song = sweep_song(folder, settings)
        song['seconds'] = round(time.monotonic() - t0, 1)
        report['songs'][title] = song
        print(f'\n{title} ({song["seconds"]} s)' + (f': {song["error"]}' if song['error'] else ''))
        if song.get('nested'):
            print(f'  NOTE: {len(song["nested"])} WAV file(s) in subfolders are read as stems too '
                  f'(the app does the same): {", ".join(song["nested"][:3])}'
                  + (' ...' if len(song['nested']) > 3 else ''))
        for name, stem in song['stems'].items():
            print(_line(name, stem))
        sys.stdout.flush()
    if a.json:
        a.json.write_text(json.dumps(report, indent=1), encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
