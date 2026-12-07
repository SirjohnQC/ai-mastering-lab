"""One release report per master: preflight, release rules and spectrum findings.

Cached on the master's hash plus the settings that change the result, so it
is recomputed only when the file or those settings change.
"""
from __future__ import annotations
import hashlib
import json
from pathlib import Path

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


def store_report(state: dict, track_path: str, report: dict) -> None:
    state.setdefault('release', {})[track_path] = report
