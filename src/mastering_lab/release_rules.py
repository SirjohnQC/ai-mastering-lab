"""One set of release rules: DistroKid/Spotify audio requirements and QC sorting.

Pure functions, no I/O. Thresholds come from the ``release`` settings section.
"""
from __future__ import annotations

import copy
import math

PASS_TEXT = {
    'en': ('Meets DistroKid and Spotify audio requirements. Metadata, artwork and rights '
           'are checked by DistroKid when you upload.'),
    'fr': ('Respecte les exigences audio de DistroKid et Spotify. Les métadonnées, la pochette '
           'et les droits sont vérifiés par DistroKid à l’envoi.'),
}
_ICONS = {'ok': '✅', 'warn': '⚠', 'block': '✖', 'note': 'ⓘ'}
_SILENCE_FLOOR_DBFS = -60.0  # same threshold as release_preflight


def _defaults() -> dict:
    from .learning_simulate import DEFAULT_SETTINGS
    return DEFAULT_SETTINGS['release']


def release_settings(settings: dict) -> dict:
    out = copy.deepcopy(_defaults())
    over = (settings or {}).get('release')
    if isinstance(over, dict):
        out.update(over)
    return out


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def peak_verdict(true_peak_dbtp, sample_peak_dbfs, release: dict) -> str:
    if not _finite(true_peak_dbtp):
        return 'block'
    if _finite(sample_peak_dbfs) and sample_peak_dbfs > 0:
        return 'block'
    if true_peak_dbtp > release['tp_block_dbtp']:
        return 'block'
    if true_peak_dbtp > release['tp_ok_dbtp']:
        return 'warn'
    return 'ok'


def qc_sort(result: dict, release: dict | None = None) -> tuple[str, str | None]:
    release = release or _defaults()
    status = result.get('status')
    if status == 'qc_pass':
        return 'pass', None
    if status != 'needs_review':
        return 'blocked', 'unknown'
    if peak_verdict(result.get('output_true_peak_dbtp'), result.get('output_sample_peak_dbfs'),
                    release) == 'block':
        return 'blocked', 'peak'
    lufs = result.get('output_lufs')
    if not _finite(lufs) or not release['accept_lufs_min'] <= lufs <= release['accept_lufs_max']:
        return 'blocked', 'loudness'
    return 'accepted', None


def _row(code: str, severity: str, fr: str, en: str) -> dict:
    return {'code': code, 'severity': severity, 'fr': fr, 'en': en}


def _format_row(f: dict) -> dict:
    container, subtype = f.get('format'), f.get('subtype')
    rate, channels = f.get('sample_rate') or 0, f.get('channels')
    problems_fr, problems_en = [], []
    if container not in ('WAV', 'WAVEX'):
        problems_fr.append(f'conteneur {container} au lieu de WAV')
        problems_en.append(f'container {container} instead of WAV')
    if subtype not in ('PCM_16', 'PCM_24'):
        problems_fr.append(f'format {subtype} au lieu de PCM 16 ou 24 bits')
        problems_en.append(f'format {subtype} instead of 16 or 24-bit PCM')
    if rate < 44100:
        problems_fr.append(f'{rate} Hz (minimum 44100 Hz)')
        problems_en.append(f'{rate} Hz (minimum 44100 Hz)')
    if channels != 2:
        problems_fr.append(f'{channels} canal(aux) au lieu de 2 (stéréo)')
        problems_en.append(f'{channels} channel(s) instead of 2 (stereo)')
    if problems_en:
        return _row('format', 'block',
                    'Le format ne convient pas : ' + ', '.join(problems_fr) + '. Exporte en WAV stéréo 16 ou 24 bits, 44,1 kHz ou plus.',
                    'The format does not fit: ' + ', '.join(problems_en) + '. Export a stereo 16 or 24-bit WAV at 44.1 kHz or higher.')
    bits = 24 if subtype == 'PCM_24' else 16
    return _row('format', 'ok',
                f'Le format convient : WAV stéréo {bits} bits, {rate} Hz.',
                f'The format fits: stereo {bits}-bit WAV, {rate} Hz.')


def _loudness_row(lufs: float, tp: float, release: dict) -> dict:
    diff = release['spotify_lufs'] - lufs
    room = -1.0 - tp  # how far Spotify can turn it up before the peak gets too close to the limit
    limited = diff > room
    change = -diff if diff < 0 else max(0.0, min(diff, room))
    if abs(change) < 0.05:
        return _row('loudness', 'note',
                    'Spotify le jouera à peu près au même niveau. Rien à faire.',
                    'Spotify will play it at about the same level. Nothing to do.')
    amount = f'{abs(change):.1f}'
    if diff < 0:
        return _row('loudness', 'note',
                    f'Spotify baissera le niveau de {amount} dB. Rien à faire.',
                    f'Spotify will turn it down {amount} dB. Nothing to do.')
    return _row('loudness', 'note',
                f'Spotify montera le niveau d’environ {amount} dB{" (limité par le pic)" if limited else ""}. Rien à faire.',
                f'Spotify will turn it up about {amount} dB{" (limited by peak)" if limited else ""}. Nothing to do.')


def evaluate(preflight: dict, release: dict) -> list[dict]:
    f = preflight.get('file') or {}
    a = preflight.get('audio') or {}
    loud = preflight.get('loudness')
    rows = [_format_row(f)]

    if (a.get('nonfinite_samples') or 0) > 0:
        rows.append(_row('nonfinite', 'block',
                         'Le fichier contient des échantillons invalides (non finis). Réexporte le master.',
                         'The file contains invalid (non-finite) samples. Export the master again.'))
    clipped = a.get('clipped_frames') or 0
    if clipped > 0:
        rows.append(_row('clipping', 'block',
                         f'Le son sature : {clipped} frame(s) au maximum numérique. Baisse le plafond du limiteur.',
                         f'The audio clips: {clipped} frame(s) at digital maximum. Lower the limiter ceiling.'))
    else:
        rows.append(_row('clipping', 'ok', 'Aucune saturation numérique.', 'No digital clipping.'))

    if loud is None:
        rows.append(_row('not_measured', 'block',
                         'Impossible de mesurer le volume et le true peak (FFmpeg).',
                         "Couldn't measure loudness and true peak (FFmpeg)."))
    else:
        tp, lufs = loud.get('true_peak_dbtp'), loud.get('integrated_lufs')
        verdict = peak_verdict(tp, a.get('sample_peak_dbfs'), release)
        tp_txt = f'{tp:.2f}' if _finite(tp) else '?'
        if verdict == 'ok':
            rows.append(_row('true_peak', 'ok',
                             f'Le true peak est sous la limite ({tp_txt} dBTP).',
                             f'True peak is under the limit ({tp_txt} dBTP).'))
        elif verdict == 'warn':
            rows.append(_row('true_peak', 'warn',
                             f'Le true peak est proche de la limite ({tp_txt} dBTP) : l’encodage Spotify peut saturer. Mets le plafond du limiteur à −1 dBTP.',
                             f'True peak is close to the limit ({tp_txt} dBTP): Spotify encoding may clip. Set the limiter ceiling to -1 dBTP.'))
        else:
            rows.append(_row('true_peak', 'block',
                             f'Le true peak est trop haut ({tp_txt} dBTP). Baisse le plafond du limiteur à −1 dBTP.',
                             f'True peak is too high ({tp_txt} dBTP). Lower the limiter ceiling to -1 dBTP.'))

    sample_peak = a.get('sample_peak_dbfs')
    if not _finite(sample_peak) or sample_peak < _SILENCE_FLOOR_DBFS:
        rows.append(_row('silent', 'block',
                         'Le fichier semble silencieux. Vérifie l’export.',
                         'The file appears silent. Check the export.'))

    lead = a.get('initial_silence_seconds') or 0.0
    if lead > release['lead_silence_s']:
        rows.append(_row('lead_silence', 'note',
                         f'Silence de {lead:.1f} s au début. Coupe-le si ce n’est pas voulu.',
                         f'{lead:.1f} s of silence at the start. Trim it if unintended.'))
    tail = a.get('final_silence_seconds') or 0.0
    if tail > release['tail_silence_s']:
        rows.append(_row('tail_silence', 'note',
                         f'Silence de {tail:.1f} s à la fin. Coupe-le si ce n’est pas voulu.',
                         f'{tail:.1f} s of silence at the end. Trim it if unintended.'))
    duration = f.get('duration_seconds')
    if _finite(duration) and duration < release['min_length_s']:
        rows.append(_row('length', 'note',
                         'Moins de 30 s : Spotify compte une écoute à 30 s.',
                         'Under 30 s: Spotify counts a play at 30 s.'))

    if loud is not None and _finite(loud.get('integrated_lufs')) and _finite(loud.get('true_peak_dbtp')):
        rows.append(_loudness_row(loud['integrated_lufs'], loud['true_peak_dbtp'], release))
    return rows


def overall(rows: list[dict]) -> str:
    severities = {r['severity'] for r in rows}
    return 'block' if 'block' in severities else 'warn' if 'warn' in severities else 'ok'


def format_rules(rows: list[dict], lang: str) -> str:
    lang = 'fr' if lang == 'fr' else 'en'
    lines = [f"{_ICONS[r['severity']]} {r[lang]}" for r in rows]
    if overall(rows) != 'block':
        lines.append(PASS_TEXT[lang])
    return '\n'.join(lines)
