"""One release report per master: preflight, release rules and spectrum findings.

Cached on the master's hash plus the settings that change the result, so it
is recomputed only when the file or those settings change.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

from .learning_check import REASON_TEXT
from .plugin_suggest import load_installed, suggest
from .release_preflight import run_preflight
from .release_rules import evaluate, release_settings
from .spectrum_check import scan_spectrum

REPORT_VERSION = 1
_UNSET = object()


def report_key(settings: dict) -> str:
    payload = json.dumps([REPORT_VERSION, release_settings(settings),
                          (settings or {}).get('spectrum')], sort_keys=True, default=str)
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()


def _empty(master_hash: str, key: str, error: str) -> dict:
    return {'master_hash': master_hash, 'key': key, 'rules': [], 'spectrum': [],
            'png': None, 'proposals': [], 'error': error}


def _png(master_path, scan: dict, spectrum: list, cache_dir: Path, master_hash: str) -> str:
    from .spectral_vision import mark_findings, spectrogram_image
    canvas = spectrogram_image(master_path)
    canvas = mark_findings(canvas, spectrum, sample_rate=scan['sample_rate'],
                           duration_s=scan['duration_s'])
    cache_dir.mkdir(parents=True, exist_ok=True)
    out = cache_dir / f'{master_hash[:16]}-spectrum.png'
    canvas.save(out, format='PNG', optimize=True)
    return str(out)


def build_report(master_path, master_hash: str, settings: dict, cache_dir: Path, *,
                 installed=_UNSET, preflight_fn=run_preflight) -> dict:
    key = report_key(settings)
    try:
        if installed is _UNSET:
            installed = load_installed()
        pre = preflight_fn(master_path, write_report=False)
        rules = evaluate(pre, release_settings(settings))
        scan = scan_spectrum(master_path, settings['spectrum'])
        spectrum, proposals = [], []
        for finding in scan['findings']:
            item = dict(finding)
            if finding['severity'] in ('warn', 'block'):
                sug = suggest(finding['code'], installed, severity=finding['severity'],
                              freq_hz=finding.get('freq_hz'),
                              evidence={'times': finding.get('times'),
                                        'prominence_db': finding.get('prominence_db')})
                item['suggestion'] = {'fr': sug['fr'], 'en': sug['en']}
                if sug['proposal']['action'] != 'none':
                    proposals.append(sug['proposal'])
            spectrum.append(item)
        png = _png(master_path, scan, spectrum, Path(cache_dir), master_hash)
    except Exception as exc:  # decode errors, FFmpeg missing, audio too short
        return _empty(master_hash, key, str(exc) or type(exc).__name__)
    return {'master_hash': master_hash, 'key': key, 'rules': rules, 'spectrum': spectrum,
            'png': png, 'proposals': proposals, 'error': None}


def report_for(state: dict, track_path: str, master_hash: str, key: str) -> dict | None:
    report = ((state or {}).get('release') or {}).get(track_path)
    if report and report.get('master_hash') == master_hash and report.get('key') == key:
        return report
    return None


def is_failed_report(report: dict) -> bool:
    """True when the check could not run (error, or loudness/true peak not measured): no verdict on the master."""
    return bool(report.get('error')) or any(r.get('code') == 'not_measured' for r in report.get('rules') or [])


def store_report(state: dict, track_path: str, report: dict) -> None:
    state.setdefault('release', {})[track_path] = report


# ---- plain-language summaries -------------------------------------------------

def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _signed(v: float) -> str:
    return f'{v:+.1f}'.replace('-', '\u2212')


def _stem_names(keys) -> str:
    names = []
    for k in keys:
        name = Path(str(k)).stem
        if name and name not in names:
            names.append(name)
    return ', '.join(names)


def what_was_done(result: dict) -> list[tuple[str, str]]:
    """(fr, en) lines describing what the pipeline actually did, only for fields present."""
    r = result or {}
    items: list[tuple[str, str]] = []
    cleanup = r.get('album_auto_de_sizzle')
    if isinstance(cleanup, dict) and cleanup:
        names = _stem_names(cleanup)
        items.append((f'Le nettoyage automatique a calmé les passages agressifs sur : {names}',
                      f'Automatic cleanup tamed harsh passages on: {names}'))
    selected = r.get('album_selected_candidate')
    plan = ((r.get('album_ai_decisions') or {}).get('plan') or {})
    gains = plan.get(selected) if isinstance(plan, dict) and selected else None
    parts = [f'{g} {_signed(v)} dB' for g, v in (gains or {}).items() if _num(v) and v != 0]
    if parts:
        txt = ', '.join(parts)
        items.append((f'Gains de groupes : {txt}', f'Group gains: {txt}'))
    sat = r.get('album_stem_saturation')
    if isinstance(sat, list):
        names = _stem_names(e.get('source', '') for e in sat if isinstance(e, dict) and e.get('enabled', True))
        if names:
            items.append((f'Saturation appliquée sur : {names}', f'Saturation applied on: {names}'))
    sizzle = r.get('album_stem_de_sizzle')
    if isinstance(sizzle, dict) and sizzle:
        names = _stem_names(sizzle)
        items.append((f'Réduction des sifflements sur : {names}', f'De-sizzle applied on: {names}'))
    if selected:
        items.append((f'Mix choisi : {selected}', f'Chosen mix: {selected}'))
    lim = r.get('limiter') if isinstance(r.get('limiter'), dict) else {}
    gain = _num(lim.get('gain_db'))
    if gain is None and _num(r.get('output_lufs')) is not None and _num(r.get('input_lufs')) is not None:
        gain = r['output_lufs'] - r['input_lufs']
    out_l, out_tp = _num(r.get('output_lufs')), _num(r.get('output_true_peak_dbtp'))
    if gain is not None:
        en = f'Auto Master: gain {_signed(gain)} dB'
        fr = f'Auto Master : gain {_signed(gain)} dB'
        in_tp = _num(r.get('input_true_peak_dbtp'))
        if r.get('ffmpeg_normalization_mode') == 'limiter' and in_tp is not None and out_tp is not None:
            caught = in_tp + gain - out_tp
            if caught > 0:
                en += f', limiter caught peaks up to {caught:.1f} dB'
                fr += f', le limiteur a retenu des crêtes jusqu\'à {caught:.1f} dB'
        if out_l is not None and out_tp is not None:
            res = f'{_signed(out_l)} LUFS / {_signed(out_tp)} dBTP'
            en += f', result {res}'
            fr += f', résultat {res}'
        items.append((fr, en))
    retry = r.get('qc_retry')
    if isinstance(retry, dict):
        b, a = _num((retry.get('before') or {}).get('lufs')), _num((retry.get('after') or {}).get('lufs'))
        if b is not None and a is not None:
            items.append((f'Cible de volume ratée une fois ; remasterisé automatiquement : {_signed(b)} \u2192 {_signed(a)} LUFS',
                          f'Missed its loudness target once; re-mastered automatically: {_signed(b)} \u2192 {_signed(a)} LUFS'))
    return items


_VERDICT_ORDER = ('vocal_buried', 'harsh', 'harsh_beyond_library', 'bass_swell',
                  'bass_beyond_library', 'mono_phase', 'mono_loss', 'mono_vocal_drop')
_MONO = ('mono_phase', 'mono_loss', 'mono_vocal_drop')
_BASE_CODE = {'harsh_beyond_library': 'harsh', 'bass_beyond_library': 'bass_swell'}
_TARGET = {'vocal_buried': 'vocals', 'bass_swell': 'bass', 'thin_bass': 'bass'}
MAX_IMPROVEMENTS = 5


def _item(code, installed, severity):
    base = _BASE_CODE.get(code, code)
    sug = suggest(base, installed, target=_TARGET.get(base, 'master'), severity=severity)
    if code in _MONO and code in REASON_TEXT:
        sug['proposal'] = {**sug['proposal'], 'code': code, 'action': 'none', 'params': {}}
        fr, en = REASON_TEXT[code]
    else:
        fr, en = sug['fr'], sug['en']
    return base, {'fr': fr, 'en': en, 'proposal': sug['proposal']}


def could_sound_better(verdict, report, ratings, installed, *, pass_stars: int) -> list[dict]:
    rows = ((verdict or {}).get('rows') or {})
    found: list[dict] = []
    seen: set[str] = set()

    def add(code, severity, entry=None):
        base, item = _item(code, installed, severity)
        if base in seen:
            return
        seen.add(base)
        if entry:
            item['fr'], item['en'] = entry
        found.append(item)

    reasons = {c for key in ('car', 'mono') for c in (rows.get(key) or {}).get('reasons') or []}
    for code in _VERDICT_ORDER:
        if code in reasons:
            add(code, 'warn')
    for f in (report or {}).get('spectrum') or []:
        if f.get('severity') in ('warn', 'block') and f.get('code'):
            code = f['code']
            sug = suggest(code, installed, severity=f['severity'], freq_hz=f.get('freq_hz'),
                          evidence={'times': f.get('times'), 'prominence_db': f.get('prominence_db')})
            if code in seen:
                continue
            seen.add(code)
            text = f.get('suggestion') or {}
            found.append({'fr': text.get('fr') or sug['fr'], 'en': text.get('en') or sug['en'],
                          'proposal': sug['proposal']})
    notes = {n for row in rows.values() for n in (row or {}).get('notes') or []}
    for code in ('earbuds_harsh', 'thin_bass'):
        if code in notes:
            add(code, 'note')
    for name, stars in (ratings or {}).items():
        if _num(stars) is not None and stars < pass_stars:
            label = 'earbuds' if name == 'earbuds' else name
            en = (f'You rated it {stars}\u2605 on {label}: listen for what bothers you, '
                  'then tell the app or fix it at the source.')
            fr = (f'Tu as mis {stars}\u2605 sur {label} : \u00e9coute ce qui te g\u00eane, '
                  'puis dis-le \u00e0 l\'app ou corrige-le \u00e0 la source.')
            found.append({'fr': fr, 'en': en, 'proposal': {
                'code': 'low_rating', 'target': 'master', 'plugin': None, 'action': 'none',
                'params': {}, 'evidence': {'rating': name, 'stars': stars}, 'severity': 'note'}})
    return found[:MAX_IMPROVEMENTS]
