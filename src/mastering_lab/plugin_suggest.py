"""Plain-language plugin suggestions and structured fix proposals.

A finding code becomes a bilingual suggestion plus a proposal dict. Only
plugins present in the owner's plugin_inventory.json are ever named.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

INVENTORY_PATH = Path(__file__).with_name('plugin_inventory.json')

PLUGIN_MAP: dict[str, list[str]] = {
    'resonance': ['Pro-Q 4', 'TDR Nova'],
    'hum': ['Pro-Q 4', 'TDR Nova'],
    'dc_offset': ['Pro-Q 4', 'TDR Nova'],
    'rumble': ['Pro-Q 4', 'TDR Nova'],
    'ultrasonic': ['Pro-Q 4', 'TDR Nova'],
    'many_resonances': ['soothe2', 'Pro-Q 4'],
    'harsh': ['soothe2', 'Pro-Q 4'],
    'earbuds_harsh': ['soothe2', 'Pro-Q 4'],
    'sibilance': ['Pro-DS', 'Nectar 4 DeEsser'],
    'vocal_buried': ['Pulsar Vocal Studio', 'Nectar 4', 'Pro-Q 4'],
    'bass_swell': ['Pro-MB', 'Pro-Q 4'],
    'thin_bass': ['Saturn 2', 'Nectar 4 Saturation'],
    'peak': ['Pro-L 2'],
}

_F = (20.0, 20000.0)
ACTIONS: dict[str, dict[str, tuple[float, float]]] = {
    'highpass': {'freq_hz': (10, 200), 'slope_db_oct': (6, 48)},
    'lowpass': {'freq_hz': (12000, 22000), 'slope_db_oct': (6, 48)},
    'notch': {'freq_hz': _F, 'q': (1, 30), 'gain_db': (-24, 0)},
    'dynamic_notch': {'freq_hz': _F, 'q': (1, 30), 'gain_db': (-12, 0)},
    'bell': {'freq_hz': _F, 'q': (0.3, 10), 'gain_db': (-6, 6)},
    'resonance_suppress': {'low_hz': _F, 'high_hz': _F, 'depth': (0, 10)},
    'deess': {'freq_hz': (2000, 12000), 'range_db': (0, 12)},
    'gain': {'gain_db': (-6, 6)},
    'multiband_compress': {'low_hz': _F, 'high_hz': _F, 'range_db': (0, 12)},
    'saturate': {'low_hz': _F, 'high_hz': _F, 'drive_db': (0, 12)},
    'limit': {'ceiling_dbtp': (-3, -0.5)},
    'none': {},
}
SEVERITIES = ('block', 'warn', 'note')


def normalize(name: str) -> str:
    s = name.lower().strip()
    s = re.sub(r'_x64$', '', s)
    s = re.sub(r'[^a-z0-9]', '', s)
    for prefix in ('fabfilter', 'izotope'):
        if s.startswith(prefix):
            s = s[len(prefix):]
            break
    return s


def load_installed(path: Path | None = None) -> list[str] | None:
    try:
        data = json.loads(Path(path or INVENTORY_PATH).read_text(encoding='utf-8'))
        names: list[str] = []
        for entry in data['plugins']:
            name = entry['name']
            if name not in names:
                names.append(name)
        return names
    except (OSError, ValueError, KeyError, TypeError):
        return None


def pick(code: str, installed: list[str] | None) -> str | None:
    for cand in PLUGIN_MAP.get(code, []):
        key = normalize(cand)
        for name in installed or []:
            if key in normalize(name):
                return name
    return None


def validate_proposal(p: dict) -> bool:
    try:
        spec = ACTIONS.get(p['action'])
        params = p['params']
        if spec is None or not isinstance(params, dict) or set(params) != set(spec):
            return False
        for key, (lo, hi) in spec.items():
            v = params[key]
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return False
            if not math.isfinite(v) or not lo <= v <= hi:
                return False
        if 'low_hz' in params and params['low_hz'] >= params['high_hz']:
            return False
        target = p['target']
        return p['severity'] in SEVERITIES and isinstance(target, str) and bool(target)
    except (KeyError, TypeError):
        return False


def _hz(v: float) -> str:
    if v >= 1000:
        return f'{v / 1000:.1f}'.rstrip('0').rstrip('.') + ' kHz'
    return f'{v:g} Hz'


def _clamp(v: float, action: str, key: str) -> float:
    lo, hi = ACTIONS[action][key]
    return min(max(float(v), lo), hi)


def suggest(code: str, installed: list[str] | None, *, target: str = 'master',
            severity: str = 'warn', evidence: dict | None = None, **values) -> dict:
    plugin = pick(code, installed)
    is_proq = plugin is not None and 'proq4' in normalize(plugin)
    freq = values.get('freq_hz')
    action, params = 'none', {}
    if code in ('dc_offset', 'rumble'):
        action = 'highpass'
        params = {'freq_hz': 10, 'slope_db_oct': 12} if code == 'dc_offset' else {'freq_hz': 25, 'slope_db_oct': 24}
        hz = _hz(params['freq_hz'])
        en = f'Add a high-pass filter at {hz} ({params["slope_db_oct"]} dB/oct) to remove the {"DC offset" if code == "dc_offset" else "sub-bass rumble"}'
        fr = f'Ajoute un filtre passe-haut à {hz} ({params["slope_db_oct"]} dB/oct) pour retirer {"le décalage DC" if code == "dc_offset" else "les grondements sub-graves"}'
    elif code == 'hum':
        f0 = _clamp(freq if freq is not None else 50.0, 'notch', 'freq_hz')
        action, params = 'notch', {'freq_hz': f0, 'q': 20, 'gain_db': -12}
        harm = ', '.join(_hz(f0 * k) for k in (1, 2, 3))
        en = f'Add narrow notches (Q 20, -12 dB) at the hum and its harmonics: {harm}'
        fr = f'Ajoute des filtres notch étroits (Q 20, -12 dB) sur le ronflement et ses harmoniques : {harm}'
    elif code == 'resonance':
        f0 = _clamp(freq if freq is not None else 1000.0, 'dynamic_notch', 'freq_hz')
        action, params = 'dynamic_notch', {'freq_hz': f0, 'q': 8, 'gain_db': -4}
        en = f'Add a dynamic EQ notch at {_hz(f0)} (Q 8, up to -4 dB) to tame the resonance'
        fr = f'Ajoute un notch en EQ dynamique à {_hz(f0)} (Q 8, jusqu\'à -4 dB) pour dompter la résonance'
    elif code == 'many_resonances':
        action, params = 'resonance_suppress', {'low_hz': 2000, 'high_hz': 8000, 'depth': 5}
        en = 'Use resonance suppression between 2 kHz and 8 kHz (depth 5) to calm the many resonances'
        fr = 'Utilise la suppression de résonances entre 2 kHz et 8 kHz (profondeur 5) pour calmer les nombreuses résonances'
    elif code == 'ultrasonic':
        action, params = 'lowpass', {'freq_hz': 20000, 'slope_db_oct': 24}
        en = 'Add a low-pass filter at 20 kHz (24 dB/oct) to cut the ultrasonic content'
        fr = 'Ajoute un filtre passe-bas à 20 kHz (24 dB/oct) pour couper le contenu ultrasonique'
    elif code in ('harsh', 'earbuds_harsh'):
        why_en = 'harshness on earbuds' if code == 'earbuds_harsh' else 'harshness'
        why_fr = 'dureté sur écouteurs' if code == 'earbuds_harsh' else 'dureté'
        if is_proq:
            action, params = 'bell', {'freq_hz': 3500, 'q': 1.5, 'gain_db': -2}
            en = f'Add a dynamic bell cut of -2 dB at 3.5 kHz to soften the {why_en}'
            fr = f'Ajoute une cloche dynamique de -2 dB à 3,5 kHz pour adoucir la {why_fr}'
        else:
            action, params = 'resonance_suppress', {'low_hz': 2000, 'high_hz': 5000, 'depth': 4}
            en = f'Use resonance suppression between 2 kHz and 5 kHz (depth 4) to soften the {why_en}'
            fr = f'Utilise la suppression de résonances entre 2 kHz et 5 kHz (profondeur 4) pour adoucir la {why_fr}'
    elif code == 'sibilance':
        action, params = 'deess', {'freq_hz': 6500, 'range_db': 4}
        en = 'De-ess around 6.5 kHz (about 4 dB of reduction) to tame the sibilance'
        fr = 'Applique un de-esser autour de 6,5 kHz (environ 4 dB de réduction) pour calmer les sibilantes'
    elif code == 'vocal_buried':
        target = 'vocals'
        action, params = 'bell', {'freq_hz': 3000, 'q': 1, 'gain_db': 1.5}
        en = 'Add a gentle +1.5 dB bell at 3 kHz on the vocal, or raise the vocal 1 dB'
        fr = 'Ajoute une cloche douce de +1,5 dB à 3 kHz sur la voix, ou monte la voix de 1 dB'
    elif code == 'bass_swell':
        target = 'bass'
        action, params = 'multiband_compress', {'low_hz': 40, 'high_hz': 150, 'range_db': 3}
        en = 'Compress the 40-150 Hz band on the bass (about 3 dB range) to control the swell'
        fr = 'Compresse la bande 40-150 Hz sur la basse (environ 3 dB) pour contrôler le gonflement'
    elif code == 'thin_bass':
        target = 'bass'
        action, params = 'saturate', {'low_hz': 80, 'high_hz': 250, 'drive_db': 3}
        en = 'Add light saturation (3 dB drive) on the bass between 80 and 250 Hz to give it body'
        fr = 'Ajoute une légère saturation (drive 3 dB) sur la basse entre 80 et 250 Hz pour lui donner du corps'
    elif code == 'peak':
        action, params = 'limit', {'ceiling_dbtp': -1.0}
        en = 'Limit the peaks with a true-peak ceiling of -1.0 dBTP'
        fr = 'Limite les crêtes avec un plafond true-peak de -1,0 dBTP'
    else:
        en, fr = 'No automatic suggestion for this finding.', 'Aucune suggestion automatique pour ce constat.'

    if action != 'none':
        if plugin:
            en += f' with {plugin}.'
            fr += f' avec {plugin}.'
        else:
            en += ' (use any EQ or processor you have that can do this).'
            fr += ' (avec n\'importe quel EQ ou processeur capable de le faire).'
            if installed is None:
                en += ' Re-scan plugins in the Plugins menu.'
                fr += ' Analyse à nouveau les plugins dans le menu Plugins.'
    proposal = {'code': code, 'target': target, 'plugin': plugin, 'action': action,
                'params': params, 'evidence': dict(evidence or {}), 'severity': severity}
    return {'fr': fr, 'en': en, 'proposal': proposal}
