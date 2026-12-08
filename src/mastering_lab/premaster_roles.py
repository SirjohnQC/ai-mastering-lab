import re
from pathlib import Path

ROLES: tuple[str, ...] = ('lead_vocal','backing_vocal','drums','percussion','bass','guitar','keys','synth','strings','fx_other')

# Checked in order: backing markers must win over generic vocal markers,
# and percussion must win over drums.
_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('backing_vocal', ('backing', 'bgv', 'harmony', 'choir', 'background')),
    ('lead_vocal', ('vocal', 'voice', 'vox', 'chant')),
    ('percussion', ('percussion', 'perc', 'conga', 'bongo', 'shaker', 'tambourine')),
    ('drums', ('drum', 'kick', 'snare')),
    ('bass', ('bass',)),
    ('guitar', ('guitar',)),
    ('keys', ('piano', 'keys', 'organ', 'rhodes', 'clavier')),
    ('synth', ('synth',)),
    ('strings', ('string',)),
)

_GROUPS: dict[str, str] = {
    'lead_vocal': 'vocals',
    'backing_vocal': 'vocals',
    'drums': 'drums',
    'percussion': 'drums',
    'bass': 'bass',
    'guitar': 'guitars',
}

_TOKEN_SPLIT = re.compile(r'[^a-z0-9]+')

def role_of(track: dict) -> str:
    label = (str(track.get('category', '')) + ' ' + Path(str(track['file'])).stem).lower()
    tokens = [t for t in _TOKEN_SPLIT.split(label) if t]
    for role, markers in _RULES:
        if any(tok.startswith(m) for tok in tokens for m in markers):
            return role
    return 'fx_other'

def group_of_role(role: str) -> str:
    return _GROUPS.get(role, 'other')
