"""Per-role rules: stem measurements -> candidate fixes (no audio, no AI)."""
from __future__ import annotations

import copy

from .premaster_judge import RING_TOLERANCE
from .premaster_measure import band_threshold_db

RULES_VERSION = 'premaster-rules-v5'

PRO_Q = 'FabFilter Pro-Q 4'
SATURN = 'FabFilter Saturn 2'
PRO_C = 'FabFilter Pro-C 3'
PRO_G = 'FabFilter Pro-G'

DAMP, CLAMP, DROP_BELOW = 0.7, 2.5, 0.25
RING_MIN_PROMINENCE = 11.0
MAX_NOTCHES = 4
MUTE_BELOW_PEAK_DB = -50.0
# Ruling R35: Hermes may switch a notch off but never weaken it below its rule depth. A static
# notch stays at its rule gain (spec: -2..-2.5 dB); a dynamic notch's range never goes above
# -3 dB (the rule range is -4). Below that the judge's 1 dB need (R33) is out of reach.
DYN_NOTCH_FLOOR_DB = 3.0

# role -> (factor on lowest real band, min hz, max hz). Factors are tuned so
# the Sunrise measurements land on the cuts heard in the spike.
_LOW_CUT = {
    'lead_vocal': (0.9, 100, 180),
    'backing_vocal': (0.9, 150, 220),
    'guitar': (1.25, 60, 100),
    'bass': (0.95, 25, 40),
    'drums': (1.1, 30, 40),
    'percussion': (1.1, 40, 100),
    'synth': (0.6, 150, 300),
    'keys': (0.6, 150, 300),
    'strings': (1.0, 80, 150),
}


def static_move(raw_db: float):
    """Old-tool limits for a static EQ move: damp to 70 %, clamp +-2.5 dB, drop < 0.25 dB."""
    v = max(-CLAMP, min(CLAMP, raw_db * DAMP))
    return None if abs(v) < DROP_BELOW else round(v, 2)


def _approved(gain_db: float):
    """A move already settled at its final size, run through the same limits."""
    return static_move(gain_db / DAMP)


def _low_cut_hz(role, m):
    f, lo, hi = _LOW_CUT[role]
    base = float(m.get('lowest_real_band_hz') or lo)
    hz = max(lo, min(hi, base * f))
    return int(round(hz / 5.0) * 5)


class _Builder:
    def __init__(self, name, role, m, song, id_prefix=''):
        self.name, self.role, self.m = name, role, m
        self.path = (song.get('paths') or {}).get(name)
        self.id_prefix = id_prefix
        self.out = []
        self.count = {}

    def add(self, action, plugin, family, params, code, why_en, why_fr, evidence=None,
            severity='info', strength_range=None):
        n = self.count[action] = self.count.get(action, 0) + 1
        self.out.append({
            'id': f'{self.name}:{self.id_prefix}{action}:{n}', 'stem': self.name, 'role': self.role,
            'code': code, 'action': action, 'plugin': plugin, 'params': params,
            'evidence': evidence or {}, 'severity': severity, 'default': True,
            'strength_range': strength_range if strength_range is not None else _default_range(action, params),
            'family': family, 'why_fr': why_fr, 'why_en': why_en,
        })

    def low_cut(self, slope=24):
        hz = _low_cut_hz(self.role, self.m)
        low = self.m.get('lowest_real_band_hz')
        self.add('low_cut', PRO_Q, 'cut', {'hz': hz, 'slope': slope}, 'premaster_low_cut',
                 f'Nothing useful below about {low:g} Hz; cut the rumble at {hz} Hz.',
                 f'Rien d\'utile sous environ {low:g} Hz; on coupe les graves parasites a {hz} Hz.',
                 {'lowest_real_band_hz': low})

    def rings(self, dynamic, gain_db=-2.5, min_hz=0, q=8):
        res = [r for r in self.m.get('resonances', [])
               if r[1] >= RING_MIN_PROMINENCE and r[0] >= min_hz]
        res = sorted(res, key=lambda r: -r[1])[:MAX_NOTCHES]
        for hz, prom in sorted(res):
            ev = {'hz': hz, 'prominence_db': prom}
            sev = 'warn' if prom >= 18 else 'info'
            if dynamic:
                self.add('notch_dynamic', PRO_Q, 'notch',
                         {'hz': hz, 'range_db': -4, 'q': q, 'threshold_db': self._thr(hz, -3)},
                         'premaster_ring_notch',
                         f'A ring at {hz} Hz sticks out by {prom:g} dB; dip it only when it rings.',
                         f'Une resonance a {hz} Hz depasse de {prom:g} dB; on la baisse seulement quand elle sonne.',
                         ev, sev)
            else:
                self.add('notch', PRO_Q, 'notch', {'hz': hz, 'gain_db': gain_db, 'q': q},
                         'premaster_ring_notch',
                         f'A ring at {hz} Hz sticks out by {prom:g} dB; notch it.',
                         f'Une resonance a {hz} Hz depasse de {prom:g} dB; on la creuse.',
                         ev, sev)

    def _thr(self, hz, offset):
        if self.path is None:
            return None
        return band_threshold_db(self.path, hz, offset)

    def deharsh(self, hz, range_db, q=2):
        self.add('deharsh_dynamic', PRO_Q, 'deharsh',
                 {'hz': hz, 'range_db': range_db, 'q': q, 'threshold_db': self._thr(hz, -2)},
                 'premaster_deharsh',
                 f'Soften the {hz} Hz area only when it gets harsh.',
                 f'Adoucit la zone {hz} Hz seulement quand elle devient dure.')

    def bell(self, hz, gain_db, q, why_en, why_fr, code):
        g = _approved(gain_db)
        if g is None:
            return
        self.add('bell', PRO_Q, 'tone', {'hz': hz, 'gain_db': g, 'q': q}, code, why_en, why_fr)

    def saturation(self, style, drive, mix, why_en, why_fr, band='full', split_hz=None):
        p = {'style': style, 'drive': drive, 'mix': mix, 'band': band}
        if split_hz:
            p['split_hz'] = split_hz
        self.add('saturation', SATURN, 'saturation', p, 'premaster_saturation', why_en, why_fr)

    def compress(self, threshold_rel_db, ratio, why_en, why_fr):
        # threshold_rel_db is relative to premaster_standins.reference_level_db (active RMS),
        # the spike's metric: lead vocal +2, bass +1 (approved by ear).
        self.add('compress', PRO_C, 'dynamics',
                 {'threshold_rel_db': threshold_rel_db, 'ratio': ratio}, 'premaster_compress',
                 why_en, why_fr)


def _default_range(action, params):
    if action == 'notch':                       # R35: not scaled
        return [abs(params['gain_db']), abs(params['gain_db'])]
    if action == 'notch_dynamic':               # R35: -3 dB floor
        full = abs(params['range_db'])
        return [min(DYN_NOTCH_FLOOR_DB, full), full]
    for key in ('gain_db', 'range_db', 'depth_db', 'mix', 'blend'):
        if key in params:
            return [0, abs(params[key])]
    if action == 'compress':
        return [1, params['ratio']]
    return [1, 1]


def candidates_for(name: str, role: str, measure: dict, song: dict) -> list:
    b = _Builder(name, role, measure, song or {})
    m = measure
    if role == 'fx_other':
        quiet = m.get('silent') or m.get('peak_dbfs', 0) < MUTE_BELOW_PEAK_DB
        if quiet:
            b.add('level', PRO_Q, 'level', {'mute': True}, 'premaster_level',
                  'This stem is almost silent; mute it so only noise is removed.',
                  'Ce stem est presque silencieux; on le coupe pour retirer le bruit.',
                  {'peak_dbfs': m.get('peak_dbfs')}, strength_range=[1, 1])
        else:
            b.add('level', PRO_Q, 'level', {'gain_db': -6}, 'premaster_level',
                  'Unknown stem; turn it down a little to be safe.',
                  'Stem inconnu; on le baisse un peu par prudence.',
                  {'peak_dbfs': m.get('peak_dbfs')}, strength_range=[1, 1])
        return b.out
    if role not in _LOW_CUT:
        return b.out
    if m.get('silent'):
        return b.out

    if role == 'lead_vocal':
        b.low_cut()
        b.rings(dynamic=True, min_hz=500)
        b.bell(3500, 1.5, 0.7, 'A touch of presence around 3.5 kHz so the voice sits forward.',
               'Un peu de presence vers 3,5 kHz pour garder la voix devant.', 'premaster_presence')
        b.deharsh(7000, -3)
        g = _approved(-1)
        b.add('high_shelf', PRO_Q, 'tone', {'hz': 10000, 'gain_db': g}, 'premaster_air_trim',
              'Take 1 dB off the top end; air comes from saturation instead.',
              'On retire 1 dB dans l\'aigu; l\'air vient de la saturation.')
        b.add('expand', PRO_G, 'dynamics', {'threshold_rel_db': -20, 'depth_db': -6}, 'premaster_expand',
              'Turn the gaps between phrases down a little (breaths, bleed).',
              'On baisse un peu les silences entre les phrases (souffles, bleed).')
        b.compress(2, 2, 'Light 2:1 compression to even out the voice.',
                   'Compression legere 2:1 pour egaliser la voix.')
        b.saturation('tape', 0.6, 0.12, 'A little tape adds air without EQ boost above 8 kHz.',
                     'Un peu de bande ajoute de l\'air sans boost EQ au-dessus de 8 kHz.')
        if m.get('stereo_corr', 0) >= 0.95:
            b.add('width', 'FabFilter Timeless 3', 'width', {'blend': 0.18}, 'premaster_width',
                  'The voice is mono; a light doubler (18 %) gives it some width.',
                  'La voix est mono; un leger doubleur (18 %) lui donne de la largeur.',
                  {'stereo_corr': m.get('stereo_corr')})
    elif role == 'backing_vocal':
        b.low_cut()
        b.rings(dynamic=False, gain_db=-2.5)
    elif role == 'bass':
        b.low_cut()
        b.add('high_cut', PRO_Q, 'cut', {'hz': 1000, 'slope': 24}, 'premaster_high_cut',
              'Nothing musical in the bass above 1 kHz; that is bleed and rings.',
              'Rien de musical dans la basse au-dessus de 1 kHz; ce sont des fuites.')
        b.saturation('tube', 1.2, 0.5, 'Tube warmth on the low band only, for presence on small speakers.',
                     'Chaleur a lampes sur le bas seulement, pour la presence sur petits haut-parleurs.',
                     band='low', split_hz=200)
        b.compress(1, 2, 'Gentle 2:1 compression to steady the bass.',
                   'Compression douce 2:1 pour stabiliser la basse.')
    elif role == 'guitar':
        b.low_cut()
        b.bell(180, -2, 1.4, 'Trim the mud around 180 Hz.', 'On retire la boue vers 180 Hz.', 'premaster_mud')
        b.rings(dynamic=False, gain_db=-2.5, min_hz=250)
        b.deharsh(3000, -2, q=1.5)
        b.saturation('tape', 0.5, 0.12, 'A touch of tape for sparkle with no top-end EQ boost.',
                     'Une touche de bande pour le brillant, sans boost EQ dans l\'aigu.')
    elif role in ('synth', 'keys', 'strings'):
        b.low_cut()
        b.rings(dynamic=False, gain_db=-2.0, min_hz=250)
        if role != 'synth':
            b.deharsh(3000, -2, q=1.5)
    else:  # drums, percussion: low cut only
        b.low_cut(slope=12 if role == 'percussion' else 24)
    return b.out


# ---- the artifact sweep (v0.33.0): stem findings -> corrective fixes ---------------------
SWEEP_NOTCH_RANGE_DB = -4
SWEEP_NOTCH_Q = 8
HUM_NOTCH_GAIN_DB = -12
HUM_NOTCH_Q = 20
HUM_HARMONICS = (1, 2, 3)
SWEEP_LOW_CUT = {'hz': 25, 'slope': 24}
SWEEP_HIGH_CUT = {'hz': 20000, 'slope': 24}
DECLICK_MAX_COUNT = 20          # more clicks than this: regenerate in Suno, not a de-click
_SWEEP_ACTION = {'resonance': 'notch_dynamic', 'whistle': 'notch_dynamic', 'hum': 'notch',
                 'rumble': 'low_cut', 'dc_offset': 'low_cut', 'ultrasonic': 'high_cut',
                 'click': 'declick'}
_SWEEP_FR = {'resonance': 'une resonance', 'whistle': 'un sifflement'}


def sweep_fix_action(finding: dict):
    """The action the toolkit uses for this finding, or None when there is no fix (dropout,
    too many clicks, anything unknown): regenerate that bit in Suno."""
    code = finding.get('code')
    if code == 'click' and int(finding.get('count') or len(finding.get('times') or [])) > DECLICK_MAX_COUNT:
        return None
    if code in ('resonance', 'whistle', 'hum') and finding.get('freq_hz') is None:
        return None
    return _SWEEP_ACTION.get(code)


EQ_MAX_BANDS = 24                # Pro-Q 4 has at most 24 bands per instance (proq4.MAX_BANDS)
# R30, measured on Kids In Love and Bloom lead vocals (stand-in EQ, merged bands): at -3 dB the
# whole vocal loses at most 2.85 dB in any band's +-1/3 octave; at -4 dB it is 3.26 dB (limit 3).
SWEEP_WHISTLE_RANGE_DB = -3
SWEEP_MAX_WHISTLE_BANDS = 6      # more whistle pitches than this are left as they are
_EQ_FAMILIES = ('cut', 'notch', 'deharsh', 'tone')
_EQ_ACTIONS = {'low_cut': 'cut', 'high_cut': 'cut', 'notch': 'notch', 'notch_dynamic': 'notch',
               'deharsh_dynamic': 'deharsh', 'bell': 'tone', 'high_shelf': 'tone'}


def eq_band_count(fixes: list) -> int:
    """How many Pro-Q 4 bands these fixes take (cuts, notches, de-harsh, tone)."""
    return sum(1 for f in fixes or [] if _EQ_ACTIONS.get(f.get('action')) in _EQ_FAMILIES)


def same_pitch(a: float, b: float) -> bool:
    """Two tones within RING_TOLERANCE (or 6 Hz) are the same pitch."""
    a, b = float(a), float(b)
    return abs(a - b) <= max(6.0, RING_TOLERANCE * min(a, b))


def merge_tones(findings: list) -> list:
    """Whistle and ring findings grouped by pitch (R30): one group per pitch, whatever the
    times. Each group: {'hz', 'codes', 'findings'}; rings first, then whistle groups with the
    most occurrences first (the order bands are given out in)."""
    tones = sorted((f for f in findings if sweep_fix_action(f) == 'notch_dynamic'),
                   key=lambda f: float(f['freq_hz']))
    groups = []                       # a tone joins the group whose centre is within tolerance
    for f in tones:
        hz = float(f['freq_hz'])
        if groups and same_pitch(groups[-1]['hz'], hz):
            g = groups[-1]
            g['findings'].append(f)
            g['hz'] = (float(g['findings'][0]['freq_hz']) + hz) / 2
        else:
            groups.append({'hz': hz, 'findings': [f]})
    out = []
    for g in groups:
        out.append({'hz': round(g['hz'], 1), 'codes': sorted({f['code'] for f in g['findings']}),
                    'findings': g['findings']})
    out.sort(key=lambda g: ('resonance' not in g['codes'], -len(g['findings']), g['hz']))
    return out


def fixes_for_findings(stem: str, role: str, findings: list, path: str,
                       max_bands: int = EQ_MAX_BANDS) -> list:
    """Corrective fixes for the sweep's source findings, in the _Builder.add shape, with ids
    `<stem>:sweep_<action>:<n>`. One low cut and one high cut at most. Whistles and rings at
    the same pitch share one notch band (R30); the EQ bands made never pass `max_bands` (the
    room left in the stem's Pro-Q 4), and at most SWEEP_MAX_WHISTLE_BANDS go to whistles. A
    whistle with no band is left as it is."""
    b = _Builder(stem, role, {}, {'paths': {stem: path}}, id_prefix='sweep_')
    room = [max(0, int(max_bands))]

    def take():
        if room[0] <= 0:
            return False
        room[0] -= 1
        return True

    cut_done = set()
    for f in findings:
        action = sweep_fix_action(f)
        if action in (None, 'notch_dynamic'):
            continue
        code, ev = f['code'], {'finding': f['code'], 'times': f.get('times') or []}
        if action == 'notch':
            base = float(f['freq_hz'])
            for k in HUM_HARMONICS:
                hz = round(base * k, 2)
                if not take():
                    break
                b.add('notch', PRO_Q, 'notch', {'hz': hz, 'gain_db': HUM_NOTCH_GAIN_DB, 'q': HUM_NOTCH_Q},
                      'sweep_hum', f'Electrical hum: notch {hz:g} Hz.',
                      f'Ronflement electrique : on creuse {hz:g} Hz.', {**ev, 'hz': hz}, 'warn')
        elif action in ('low_cut', 'high_cut'):
            if action in cut_done or not take():
                continue
            cut_done.add(action)
            if action == 'low_cut':
                b.add('low_cut', PRO_Q, 'cut', dict(SWEEP_LOW_CUT), 'sweep_' + code,
                      'Remove the inaudible rumble and offset below 25 Hz.',
                      'On retire le grondement et le decalage inaudibles sous 25 Hz.', ev, 'warn')
            else:
                b.add('high_cut', PRO_Q, 'cut', dict(SWEEP_HIGH_CUT), 'sweep_' + code,
                      'Filter the inaudible noise above 20 kHz.',
                      'On filtre le bruit inaudible au-dessus de 20 kHz.', ev, 'warn')
        elif action == 'declick':
            spans = [[float(a), float(e)] for a, e in f.get('times') or []]
            if spans:
                b.add('declick', 'none', 'declick', {'spans_s': spans}, 'sweep_click',
                      'Smooth over the clicks the sweep found.',
                      'On efface les clics trouves par le balayage.', ev, 'warn', strength_range=[1, 1])
    whistle_bands = 0
    for g in merge_tones(findings):
        whistle = 'resonance' not in g['codes']     # a ring's band also covers a whistle there
        if whistle and whistle_bands >= SWEEP_MAX_WHISTLE_BANDS:
            continue
        if not take():
            break
        whistle_bands += whistle
        hz, n = g['hz'], len(g['findings'])
        code = 'whistle' if whistle else 'resonance'
        times = sorted(t for f in g['findings'] for t in f.get('times') or [])
        ev = {'finding': code, 'times': times, 'hz': hz, 'merged': n}
        b.add('notch_dynamic', PRO_Q, 'notch',
              {'hz': hz, 'range_db': SWEEP_WHISTLE_RANGE_DB if whistle else SWEEP_NOTCH_RANGE_DB,
               'q': SWEEP_NOTCH_Q, 'threshold_db': band_threshold_db(path, hz, -3)},
              'sweep_' + code,
              f'The sweep found a {code} at {hz:g} Hz'
              + (f' ({n} times)' if n > 1 else '') + '; dip it only when it rings.',
              f'Le balayage a trouve {_SWEEP_FR.get(code, code)} a {hz:g} Hz'
              + (f' ({n} fois)' if n > 1 else '') + '; on la baisse seulement quand elle sonne.',
              ev, 'warn')
    return b.out


_SCALED = ('gain_db', 'range_db', 'depth_db', 'mix', 'blend')


def apply_strength(candidate: dict, strength: float) -> dict:
    """Scale a candidate's move by `strength` (0.25..1.0); never below strength_range[0].

    Notches (R35) are not scaled like the other families: a static notch keeps its rule gain,
    a dynamic notch's range is scaled but never above -3 dB. Hermes may only switch them off."""
    c = copy.deepcopy(candidate)
    c['strength'] = strength
    if c['action'] == 'notch':
        return c
    if c['action'] == 'notch_dynamic':
        full = c['params'].get('range_db')
        if full is not None:
            floor = min(DYN_NOTCH_FLOOR_DB, abs(full))
            mag = min(max(abs(full) * strength, floor), abs(full))
            c['params']['range_db'] = round(-mag, 4)
        return c
    lo, hi = c['strength_range']
    for k in _SCALED:
        if k in c['params'] and c['params'][k] is not None:
            full = c['params'][k]
            mag = max(abs(full) * strength, lo)
            mag = min(mag, max(abs(full), lo))
            c['params'][k] = round(mag if full >= 0 else -mag, 4)
    if c['action'] == 'compress':
        c['params']['ratio'] = round(1 + (c['params']['ratio'] - 1) * strength, 4)
    c['strength'] = strength
    return c


def open_questions(cands: list) -> list:
    qs = []
    for c in cands:
        if c['action'] == 'level' and c['role'] == 'fx_other':
            qs.append({'id': c['id'], 'question_en': f"{c['stem']}: mute or turn down (-6 / -12 dB)?",
                       'choices': ['mute', '-6', '-12']})
        elif c['action'] == 'width' and c['role'] == 'lead_vocal':
            qs.append({'id': c['id'], 'question_en': f"{c['stem']}: add width?", 'choices': ['yes', 'no']})
        elif c['action'] == 'saturation' and c['role'] == 'bass' and c['params'].get('band') == 'low':
            qs.append({'id': c['id'], 'question_en': f"{c['stem']}: add low saturation?",
                       'choices': ['yes', 'no']})
    return qs
