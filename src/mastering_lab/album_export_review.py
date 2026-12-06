"""Review the exact WAVs named in an album export's tracklist."""
import json
from pathlib import Path

from .album_release_check import check_album_release
from .auto_master import MasteringCancelled


def review_export(folder, root, language, *, stop=None, progress=None):
    folder = Path(folder).resolve()
    entries = json.loads((folder / 'tracklist.json').read_text(encoding='utf-8'))['tracks']
    if not isinstance(entries, list) or not entries:
        raise ValueError('The export tracklist has no tracks.')
    tracks = []
    for number, entry in enumerate(entries, 1):
        name = entry['file']
        path = (folder / name).resolve()
        if (entry['number'] != number or Path(name).name != name
                or path.parent != folder or path.suffix.lower() != '.wav'):
            raise ValueError(f'Invalid export tracklist entry {number}.')
        tracks.append({'title': entry['title'], 'status': 'needs_review',
                       'result': {'file': str(path)}})
    report = check_album_release(tracks, folder / 'album_release_check.json',
                                 stop=stop, progress=progress)
    if stop is not None and stop.is_set():
        raise MasteringCancelled('Release review cancelled.')
    # Give the model measured evidence and track numbers only.
    evidence = []
    for row in report['tracks']:
        check = row.get('preflight') or {}
        evidence.append({'track': row['number'], 'status': row['status'],
                         'loudness': check.get('loudness'),
                         'issues': check.get('issues', []), 'warnings': check.get('warnings', [])})
    try:
        from .ai_settings_ui import ollama_request, read_ai_preferences

        result = ollama_request('http://127.0.0.1:11434/api/chat', {
            'model': read_ai_preferences(root)['model'], 'stream': False,
            'options': {'num_predict': 300},
            'messages': [{'role': 'system', 'content':
                f'Write a brief album listening checklist in {"French" if language == "fr" else "English"}. '
                'Use only the supplied measurements and track numbers. Put failed checks first. '
                'Transition deltas use whole-track loudness. Suggest what to listen for. '
                'Do not invent artifacts, timestamps, EQ settings, or release approval.'},
                {'role': 'user', 'content': json.dumps({
                    'tracks': evidence, 'transitions': report['listen_transitions']})}],
        }, timeout=45)
        advice = result['message']['content'].strip()
        if not advice:
            raise ValueError('Empty AI advice.')
        report['ai_advice'] = advice[:4000]
    except (OSError, RuntimeError, ValueError, KeyError, TypeError, AttributeError):
        report['ai_advice'] = None
    if stop is not None and stop.is_set():
        raise MasteringCancelled('Release review cancelled.')
    return report
