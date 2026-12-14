"""First Auto Master stage: two-pass EBU R128 FFmpeg + independently checked WAV.

This is a technical loudness/true-peak pass, NOT a substitute for tonal mastering,
critical listening, or album consistency checks. Source files are never overwritten.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path


class MasteringError(RuntimeError):
    pass


class MasteringCancelled(MasteringError):
    pass


def _json_report(output: str) -> dict:
    """FFmpeg prints loudnorm JSON to stderr among other diagnostics."""
    for matched in reversed(list(re.finditer(r'\{[^{}]*"input_i"[^{}]*\}', output, re.S))):
        try:
            value = json.loads(matched.group(0))
            if 'input_tp' in value and 'input_lra' in value:
                return value
        except (ValueError, TypeError):
            pass
    raise MasteringError('FFmpeg n’a pas retourné de mesures EBU R128 exploitables. ' + output[-1300:])


def _ffmpeg(args: list[str], *, stop=None, limit=3600) -> str:
    import time
    proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            text=True, errors='replace', encoding='utf-8')
    # communicate(timeout=...) prevents deadlock due to stderr pipe buffers.
    start = time.monotonic()
    while True:
        if stop is not None and stop.is_set():
            proc.kill()
            proc.communicate()
            raise MasteringCancelled('Auto Master annulé. Les fichiers originaux sont intacts.')
        try:
            _out, err = proc.communicate(timeout=0.25)
            break
        except subprocess.TimeoutExpired:
            if time.monotonic() - start > limit:
                proc.kill()
                proc.communicate()
                raise MasteringError('FFmpeg a dépassé le délai autorisé.')
    if proc.returncode:
        raise MasteringError('FFmpeg a échoué : ' + err[-1800:])
    return err


def _measure(ffmpeg: str, source: Path, *, stop=None) -> dict:
    report = _ffmpeg([ffmpeg, '-hide_banner', '-nostats', '-i', str(source),
        '-vn', '-af', 'loudnorm=I=-14:TP=-1:LRA=11:print_format=json',
        '-f', 'null', os.devnull], stop=stop)
    return _json_report(report)


def _probe_wav(path: Path) -> dict:
    import soundfile as sf
    with sf.SoundFile(str(path)) as f:
        return {'sample_rate': f.samplerate, 'channels': f.channels,
                'frames': f.frames, 'format': f.format, 'subtype': f.subtype,
                'duration_seconds': round(f.frames / f.samplerate, 3)}


def _sample_peak(path: Path) -> float:
    import numpy as np
    import soundfile as sf
    peak = 0.0
    with sf.SoundFile(str(path)) as f:
        while True:
            x = f.read(262144, dtype='float32', always_2d=True)
            if not len(x): break
            peak = max(peak, float(np.max(np.abs(x))))
    return 20 * math.log10(peak) if peak > 0 else float('-inf')


def _limiter_filter(gain_db: float, ceiling_db: float, sample_rate: int, resampler: str) -> str:
    # 4x oversampling lets a sample-peak limiter control inter-sample (true) peaks.
    up = f'aresample={sample_rate * 4}' + resampler
    down = f'aresample={sample_rate}' + resampler
    return (f'volume={gain_db:.3f}dB,{up},'
            f'alimiter=limit={10 ** (ceiling_db / 20):.6f}:attack=1:release=60:'
            f'level=disabled:latency=1:asc=1:asc_level=0.5,{down}')


def _render_limited(ffmpeg: str, source: Path, tmp: Path, gain: float, render_tp: float,
                    target_lufs: float, target_tp: float, sample_rate: int, *, stop=None):
    """Static gain + lookahead limiter, corrected from measured passes (at most 3)."""
    ceiling = render_tp - 0.30
    resampler = ':resampler=soxr:precision=28'
    after = None
    for attempt in range(3):
        args = [ffmpeg, '-hide_banner', '-nostats', '-y', '-i', str(source), '-vn', '-af',
                _limiter_filter(gain, ceiling, sample_rate, resampler),
                '-ar', str(sample_rate), '-ac', '2', '-c:a', 'pcm_s24le', str(tmp)]
        try:
            _ffmpeg(args, stop=stop)
        except MasteringCancelled:
            raise
        except MasteringError:
            if not resampler:
                raise
            # FFmpeg builds without libsoxr: use the built-in resampler.
            resampler = ''
            args[args.index('-af') + 1] = _limiter_filter(gain, ceiling, sample_rate, resampler)
            _ffmpeg(args, stop=stop)
        after = _measure(ffmpeg, tmp, stop=stop)
        lufs, tp = float(after['input_i']), float(after['input_tp'])
        if not (math.isfinite(lufs) and math.isfinite(tp)):
            break
        if abs(lufs - target_lufs) <= 0.3 and tp <= target_tp:
            break
        if tp > target_tp:
            ceiling -= 0.3
        gain = max(-30.0, min(24.0, gain + target_lufs - lufs))
    report = {'gain_db': round(gain, 2), 'ceiling_dbfs': round(ceiling, 2),
              'oversampling': 4, 'resampler': 'soxr' if resampler else 'swr',
              'passes': attempt + 1}
    return report, after


def retry_plan(*, target_lufs, target_tp, measured_lufs, measured_tp, sample_peak,
               gain_db, render_tp):
    """Corrected gain/ceiling for the single QC retry, or None when nothing was missed."""
    loud = not math.isfinite(measured_lufs) or abs(measured_lufs - target_lufs) > 1.0
    peak = not math.isfinite(measured_tp) or measured_tp > target_tp or sample_peak > 0.0
    if not (loud or peak):
        return None
    if math.isfinite(measured_lufs):
        gain_db = gain_db + (target_lufs - measured_lufs)
    return {'reason': 'both' if loud and peak else 'loudness' if loud else 'peak',
            'gain_db': round(max(-30.0, min(24.0, gain_db)), 2),
            'render_tp': round(render_tp - 0.5 if peak else render_tp, 2)}


def _qc_issues(measured_lufs, measured_tp, measured_peak, target_lufs, target_tp):
    issues = []
    if not math.isfinite(measured_lufs) or abs(measured_lufs - target_lufs) > 1.0:
        issues.append(f'LUFS hors tolérance : {measured_lufs:.2f} (cible {target_lufs:.1f})')
    if not math.isfinite(measured_tp) or measured_tp > target_tp:
        issues.append(f'True peak trop élevé : {measured_tp:.2f} dBTP (cible {target_tp:.1f})')
    if measured_peak > 0.0:
        issues.append(f'Sample peak positif : {measured_peak:.2f} dBFS')
    return issues


def master_song(source, output_dir, *, target_lufs=-14.0, target_tp=-1.0,
                stop=None, progress=None, ffmpeg_path=None,
                enhance: float = 0.0, enhance_target: dict | None = None) -> dict:
    """Master one stereo WAV with verified output. Returns JSON-compatible report.

    enhance (0..1) > 0 first renders a temporary float WAV through the Enhance stage
    (tone, width, gentle glue); the unchanged measure/render/QC path then reads it.
    """
    source = Path(source).resolve()
    if not source.is_file():
        raise MasteringError(f'Fichier introuvable : {source}')
    if source.suffix.lower() != '.wav':
        raise MasteringError('Auto Master v1 exige un WAV stéréo; les autres formats viendront.')
    ffmpeg = ffmpeg_path or shutil.which('ffmpeg')
    if not ffmpeg:
        raise MasteringError('FFmpeg introuvable. Installe FFmpeg et redémarre AI Mastering Lab.')
    if not (-20 <= target_lufs <= -10 and -2.5 <= target_tp <= -0.5):
        raise MasteringError('Cibles LUFS/TP hors limites de sécurité.')
    try:
        enhance = float(enhance)
    except (TypeError, ValueError) as exc:
        raise MasteringError('Enhance : intensité invalide.') from exc
    if not 0.0 <= enhance <= 1.0:
        raise MasteringError('Enhance : intensité hors limites (0 à 1).')
    meta = _probe_wav(source)
    if meta['channels'] != 2 or meta['frames'] == 0:
        raise MasteringError('Auto Master nécessite un WAV stéréo non vide.')
    dest = Path(output_dir).resolve()
    dest.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S-%f')
    out = dest / f'{source.stem}-master-{stamp}.wav'
    tmp = dest / f'.{source.stem}-master-{stamp}.partial.wav'
    # Enhance renders into a temporary float WAV that every later measure/render reads.
    enh = dest / f'.{source.stem}-enhance-{stamp}.wav' if enhance > 0 else None
    render_src = enh if enh is not None else source
    enhance_report = None
    src_before = None

    def notify(stage, percent):
        if progress: progress(stage, percent)

    # Leave 0.2 dB of encoding/resampling headroom for the -1 dBTP ceiling.
    # This is a stricter INTERNAL render target, not a changed user-facing goal.
    render_tp = target_tp - 0.20

    try:
        notify('Mesure loudness du mix', 10)
        if enh is None:
            before = _measure(ffmpeg, source, stop=stop)
        else:
            src_before = _measure(ffmpeg, source, stop=stop)
            try:
                src_in = (float(src_before['input_i']), float(src_before['input_tp']))
            except (KeyError, TypeError, ValueError) as exc:
                raise MasteringError('Mesures FFmpeg incomplètes : '+str(exc)) from exc
            notify('Enhance : ton, largeur et compression douce', 20)
            from . import enhance as enhance_mod
            try:
                target = enhance_target if enhance_target is not None else enhance_mod.load_target(None)
                enhance_report = enhance_mod.enhance_file(source, enh, enhance, target, stop=stop)
            except MasteringCancelled:
                raise
            except ValueError as exc:
                msg = str(exc)
                raise MasteringError(msg if msg.startswith('Enhance') else f'Enhance : {msg}') from exc
            except Exception as exc:
                detail = f'{type(exc).__name__}: {exc}'
                raise MasteringError(
                    f'Enhance a échoué ({detail}). Prochaine étape : réglez Enhance sur Désactivé et relancez. / '
                    f'Enhance failed ({detail}). Next: set Enhance to Off and run again.') from exc
            enhance_sig = enhance_mod.signature(enhance, target)
            before = _measure(ffmpeg, enh, stop=stop)
        needed = ('input_i', 'input_tp', 'input_lra', 'input_thresh', 'target_offset')
        try:
            values = {k: float(before[k]) for k in needed}
        except (KeyError, TypeError, ValueError) as exc:
            raise MasteringError('Mesures FFmpeg incomplètes : '+str(exc)) from exc
        if not all(math.isfinite(v) for v in values.values()):
            raise MasteringError('Le WAV ne permet pas une mesure loudness fiable (silence ?).')
        notify('Auto Master : normalisation et contrôle des crêtes', 38)
        gain = target_lufs - values['input_i']
        limiter = None
        after = None
        rendered = {}
        # An enhanced float temp can measure above 0 LUFS (hot song + EQ boosts), which
        # loudnorm's measured_I option rejects; such a temp takes the static-gain limiter path.
        if values['input_tp'] + gain <= render_tp and not (enh is not None and values['input_i'] > 0.0):
            # A pure gain change reaches the target: keep loudnorm's linear mode.
            af = (f'loudnorm=I={target_lufs}:TP={render_tp}:LRA=11:'
                  f'measured_I={values["input_i"]}:measured_TP={values["input_tp"]}:'
                  f'measured_LRA={values["input_lra"]}:measured_thresh={values["input_thresh"]}:'
                  f'offset={values["target_offset"]}:linear=true:print_format=json')
            render_report = _ffmpeg([ffmpeg, '-hide_banner', '-nostats', '-y', '-i', str(render_src),
                '-vn', '-af', af, '-ar', str(meta['sample_rate']), '-ac', '2',
                '-c:a', 'pcm_s24le', str(tmp)], stop=stop)
            rendered = _json_report(render_report)
        if rendered.get('normalization_type', 'dynamic') != 'linear':
            # loudnorm would otherwise switch to its dynamic AGC mode, which rides
            # the gain through the song. Use one static gain and an oversampled
            # lookahead limiter instead, then correct the gain from measurements.
            notify('Auto Master : gain fixe et limiteur true peak', 45)
            limiter, after = _render_limited(ffmpeg, render_src, tmp, gain, render_tp,
                                             target_lufs, target_tp, meta['sample_rate'], stop=stop)
            rendered = {'normalization_type': 'limiter'}
        notify('Vérification indépendante du WAV final', 77)
        if after is None:
            after = _measure(ffmpeg, tmp, stop=stop)
        output_meta = _probe_wav(tmp)
        if output_meta['sample_rate'] != meta['sample_rate'] or output_meta['channels'] != 2 or output_meta['subtype'] != 'PCM_24':
            raise MasteringError('Échec vérification : format du WAV exporté incorrect.')
        # FFmpeg loudnorm can introduce a slight leading/trailing delay.
        if abs(output_meta['duration_seconds'] - meta['duration_seconds']) > 0.1:
            raise MasteringError('Échec vérification : durée anormalement différente après mastering.')
        measured_lufs = float(after['input_i'])
        measured_tp = float(after['input_tp'])
        measured_peak = _sample_peak(tmp)
        issues = _qc_issues(measured_lufs, measured_tp, measured_peak, target_lufs, target_tp)
        qc_retry = None
        if issues:
            first_gain = limiter['gain_db'] if limiter else gain
            plan = retry_plan(target_lufs=target_lufs, target_tp=target_tp,
                              measured_lufs=measured_lufs, measured_tp=measured_tp,
                              sample_peak=measured_peak, gain_db=first_gain,
                              render_tp=render_tp)
            if plan:
                notify('Auto Master : nouvelle passe corrigée', 85)
                before_qc = {'lufs': measured_lufs, 'true_peak_dbtp': measured_tp,
                             'sample_peak_dbfs': measured_peak}
                limiter, after = _render_limited(ffmpeg, render_src, tmp, plan['gain_db'],
                                                 plan['render_tp'], target_lufs, target_tp,
                                                 meta['sample_rate'], stop=stop)
                rendered = {'normalization_type': 'limiter'}
                measured_lufs = float(after['input_i'])
                measured_tp = float(after['input_tp'])
                measured_peak = _sample_peak(tmp)
                issues = _qc_issues(measured_lufs, measured_tp, measured_peak,
                                    target_lufs, target_tp)
                qc_retry = {'reason': plan['reason'], 'before': before_qc,
                            'after': {'lufs': measured_lufs, 'true_peak_dbtp': measured_tp,
                                      'sample_peak_dbfs': measured_peak}}
        if stop is not None and stop.is_set():
            raise MasteringCancelled('Auto Master annulé.')
        # Preserve diagnostic WAV on QC failure, but never label it as an approved master.
        if issues:
            rejected = dest / f'{source.stem}-QC-REVIEW-{stamp}.wav'
            tmp.replace(rejected)
            exported = rejected
        else:
            tmp.replace(out)
            exported = out
        result = {
            'status': 'qc_pass' if not issues else 'needs_review',
            'file': str(exported), 'source': str(source), 'input': meta,
            'output': _probe_wav(exported), 'input_lufs': float(before['input_i']),
            'input_true_peak_dbtp': float(before['input_tp']),
            'output_lufs': measured_lufs, 'output_true_peak_dbtp': measured_tp,
            'output_sample_peak_dbfs': measured_peak,
            'target_lufs': target_lufs, 'target_true_peak_dbtp': target_tp,
            'render_true_peak_ceiling_dbtp': render_tp,
            'ffmpeg_normalization_mode': rendered.get('normalization_type', 'unknown'),
            'limiter': limiter,
            'qc_issues': issues,
            'qc_retry': qc_retry,
            'scope': ('Première passe technique : loudness / true peak / PCM24. '
                      'Écoute critique, traitement tonal artistique et cohérence album NON certifiés.'),
        }
        if enh is not None:
            # input_* describe the original song, not the enhanced temp.
            result['input_lufs'], result['input_true_peak_dbtp'] = src_in
            result['enhance'] = enhance_report
            result['enhance_signature'] = enhance_sig
        (exported.with_suffix('.qc.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        notify('Master terminé — rapport QC disponible', 100)
        return result
    except Exception:
        if tmp.exists():
            try: tmp.unlink()
            except OSError: pass
        raise
    finally:
        if enh is not None and enh.exists():
            try: enh.unlink()
            except OSError: pass
