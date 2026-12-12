"""Acceptance check for the AI pre-master (spec section 11 and 12.4) on the real song.

Runs only with FRANKENSTEM_ACCEPTANCE=1: it needs the owner's stems, the JUCE host, the
saved plugin calibration and about two minutes. Rule defaults with Hermes off are asserted;
a Hermes run is printed, not asserted. Prints go to a temp folder; the stems never change.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

SONG = Path(r'E:/Losing Motivation EP/All We Know Is Falling/stem/08- Sunrise Always Meant Goodbye')
ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(os.environ.get('FRANKENSTEM_ACCEPTANCE') != '1',
                                reason='set FRANKENSTEM_ACCEPTANCE=1 to run the real acceptance check')

# Thresholds: spec section 12.4 / task 13. Not to be loosened.
MID_DROP_MIN_DB, MID_DROP_MAX_DB = 0.5, 2.5      # balanced premix 300 Hz-2 kHz, after vs before
LEAD_CORR_MAX = 0.98                              # lead vocal after-print L/R correlation
BASS_BLEED_DROP_MIN_DB = 10.0                     # bass after-print energy >= 1.25 kHz
FIRST_RUN_MAX_S = 120.0
CACHED_RUN_MAX_S = 10.0
# v0.33.0 budget: the v0.32.0 first run (48.5 s) x 1.3 for the artifact sweep. Reported, not
# gated: another machine's speed differs; FIRST_RUN_MAX_S stays the gate.
FIRST_RUN_BUDGET_S = 48.5 * 1.3


# ---- measures (mirroring output/step2-spike/stem_listen.py) ------------------------------
def _power_spectrum(x, sr, n=8192):
    """Mean power spectrum of the mono fold, Hann frames of 8192 with 50 % hop (as the spike)."""
    m = x.mean(1)
    hop = n // 2
    frames = 1 + (len(m) - n) // hop
    win = np.hanning(n)
    acc = np.zeros(n // 2 + 1)
    for i in range(frames):                     # framewise: a 4-minute song in modest memory
        acc += np.abs(np.fft.rfft(m[i * hop:i * hop + n] * win)) ** 2
    return np.fft.rfftfreq(n, 1 / sr), acc / max(frames, 1)


def band_db(path, lo, hi=None):
    x, sr = sf.read(str(path), dtype='float64', always_2d=True)
    f, p = _power_spectrum(x, sr)
    k = (f >= lo) & (f < (hi if hi is not None else sr / 2 + 1))
    return 10 * np.log10(p[k].sum() + 1e-20)


def lr_correlation(path):
    x, _ = sf.read(str(path), dtype='float32', always_2d=True)
    if x.shape[1] < 2 or x[:, 0].std() == 0:
        return 1.0
    return float(np.corrcoef(x[::4, 0], x[::4, 1])[0, 1])


def peak_dbfs(path):
    x, _ = sf.read(str(path), dtype='float32', always_2d=True)
    return 20 * np.log10(max(float(np.abs(x).max()) if x.size else 0.0, 1e-12))


def _digest(folder):
    h = hashlib.sha256()
    for p in sorted(folder.glob('*.wav')):
        h.update(p.name.encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def _config():
    """The stem config exactly as album_stem_pipeline.master_stem_folder builds it."""
    from mastering_lab.stem_mixer import config_template
    config = config_template(SONG)
    for t in config['tracks']:
        t['eq'] = False
        t['fx_chain'] = []
    return config


def _stem(report, word):
    names = [n for n in report['stems'] if word.lower() in n.lower()]
    assert names, f'no stem named like {word!r} in {list(report["stems"])}'
    return names[0]


def _print_of(prepared, config, name):
    from mastering_lab.premaster import _stem_names
    i = _stem_names(config['tracks']).index(name)
    return prepared.get(str(i))


def _source_of(config, name):
    from mastering_lab.premaster import _stem_names
    return Path(str(config['tracks'][_stem_names(config['tracks']).index(name)]['file']))


def _summary(report):
    lines = []
    for name, s in report['stems'].items():
        moves = [f"{a.get('action')}{'' if a.get('plugin') is None else ' [' + str(a.get('plugin')) + ']'}"
                 for a in s.get('applied') or []]
        dropped = [f"{d.get('family')} ({d.get('reason_en')})" for d in s.get('dropped') or []]
        lines.append(f'  {name} ({s.get("role")}): {", ".join(moves) or "nothing"}'
                     + (f'; dropped {dropped}' if dropped else '')
                     + (f'; notes {s.get("judge_notes")}' if s.get('judge_notes') else ''))
    return '\n'.join(lines)


@pytest.fixture(scope='module')
def runs(tmp_path_factory):
    if not SONG.is_dir():
        pytest.skip(f'song folder missing: {SONG}')
    from mastering_lab.premaster import run_premaster
    before = _digest(SONG)
    target = tmp_path_factory.mktemp('premaster-acceptance')
    out = {'target': target}
    for key in ('first', 'second'):
        config = _config()
        t0 = time.monotonic()
        prepared, report = run_premaster(copy.deepcopy(config), SONG, target, root=ROOT, hermes=False)
        out[key] = {'config': config, 'prepared': prepared, 'report': report,
                    'wall_s': time.monotonic() - t0}
    config = _config()
    t0 = time.monotonic()
    prepared, report = run_premaster(copy.deepcopy(config), SONG, tmp_path_factory.mktemp('premaster-hermes'),
                                     root=ROOT, hermes=True)
    out['hermes'] = {'config': config, 'prepared': prepared, 'report': report, 'wall_s': time.monotonic() - t0}
    out['sources_unchanged'] = _digest(SONG) == before
    _print_numbers(out)
    return out


def _numbers(run):
    rep, cfg, prep = run['report'], run['config'], run['prepared']
    n = {'mode': rep.get('mode'), 'seconds': rep.get('seconds'), 'wall_s': round(run['wall_s'], 2)}
    if rep.get('before_wav') and rep.get('after_wav'):
        n['mid_300_2k_change_db'] = round(band_db(rep['after_wav'], 300, 2000)
                                          - band_db(rep['before_wav'], 300, 2000), 2)
    lead, bass, other = _stem(rep, 'lead'), _stem(rep, 'bass'), _stem(rep, 'other')
    lp, bp, op = _print_of(prep, cfg, lead), _print_of(prep, cfg, bass), _print_of(prep, cfg, other)
    n['lead_corr_before'] = round(lr_correlation(_source_of(cfg, lead)), 4)
    n['lead_corr_after'] = round(lr_correlation(lp), 4) if lp else None
    n['bass_above_1k25_change_db'] = (round(band_db(bp, 1250) - band_db(_source_of(cfg, bass), 1250), 2)
                                      if bp else None)
    n['other_print_peak_dbfs'] = round(peak_dbfs(op), 1) if op else None
    n['other_applied'] = [(a.get('action'), a.get('params')) for a in rep['stems'][other].get('applied') or []]
    return n


def _print_numbers(out):
    for key in ('first', 'second', 'hermes'):
        rep = out[key]['report']
        print(f'\n=== {key} run (hermes={key == "hermes"}) ===')
        print(json.dumps(_numbers(out[key]), indent=1, default=str))
        print('hermes:', json.dumps({k: rep.get('hermes', {}).get(k)
                                     for k in ('mode', 'reason', 'enabled', 'fallback_stems')}, default=str))
        print('mix judge:', json.dumps({k: v for k, v in (rep.get('mix_judge') or {}).items()
                                        if k != 'stem_thresholds'}, default=str))
        print(_summary(rep) if rep.get('stems') else f'  error: {rep.get("error")}')
    first, herm = out['first']['report'], out['hermes']['report']
    wall = out['first']['wall_s']
    print(f"\n=== first run time: {wall:.1f} s, budget {FIRST_RUN_BUDGET_S:.1f} s "
          f"({'within' if wall <= FIRST_RUN_BUDGET_S else 'OVER'} budget; reported, not gated) ===")
    print('\n=== what Hermes changed vs rule defaults ===')
    if first.get('stems') and herm.get('stems'):
        for name in first['stems']:
            a = {x.get('id'): x for x in first['stems'][name].get('applied') or []}
            b = {x.get('id'): x for x in (herm['stems'].get(name) or {}).get('applied') or []}
            off = sorted(set(a) - set(b))
            on = sorted(set(b) - set(a))
            changed = sorted(i for i in set(a) & set(b) if a[i].get('params') != b[i].get('params'))
            reasons = (herm['stems'].get(name) or {}).get('hermes_reasons') or {}
            if off or on or changed:
                print(f'  {name}: off {off}; on {on}; rescaled {changed}')
            for cid, why in reasons.items():
                print(f'    {cid}: {why}')


def test_mode_is_full(runs):
    assert runs['first']['report'].get('mode') == 'full', runs['first']['report'].get('error') or runs['first']['report'].get('mix_judge')


def test_sources_never_change(runs):
    assert runs['sources_unchanged']


def test_balanced_premix_mids_down(runs):
    rep = runs['first']['report']
    change = band_db(rep['after_wav'], 300, 2000) - band_db(rep['before_wav'], 300, 2000)
    assert -MID_DROP_MAX_DB <= change <= -MID_DROP_MIN_DB, f'300 Hz-2 kHz changed {change:+.2f} dB'


def test_lead_vocal_is_wider(runs):
    r = runs['first']
    p = _print_of(r['prepared'], r['config'], _stem(r['report'], 'lead'))
    assert p, 'lead vocal has no pre-master print'
    corr = lr_correlation(p)
    assert corr < LEAD_CORR_MAX, f'lead vocal L/R correlation {corr:.4f}'


def test_bass_bleed_down(runs):
    r = runs['first']
    name = _stem(r['report'], 'bass')
    p = _print_of(r['prepared'], r['config'], name)
    assert p, 'bass has no pre-master print'
    change = band_db(p, 1250) - band_db(_source_of(r['config'], name), 1250)
    assert change <= -BASS_BLEED_DROP_MIN_DB, f'bass >= 1.25 kHz changed {change:+.2f} dB'


def test_other_is_muted(runs):
    r = runs['first']
    name = _stem(r['report'], 'other')
    applied = r['report']['stems'][name].get('applied') or []
    assert any(a.get('action') == 'level' and (a.get('params') or {}).get('mute') for a in applied), applied
    p = _print_of(r['prepared'], r['config'], name)
    assert p and peak_dbfs(p) <= -120, 'Other print is not silent'


def test_first_run_time(runs):
    assert runs['first']['wall_s'] < FIRST_RUN_MAX_S, f"first run {runs['first']['wall_s']:.1f} s"


def test_cached_run_time(runs):
    assert runs['second']['report'].get('mode') == 'full'
    assert runs['second']['report'] == runs['first']['report']      # R28: the same report
    assert runs['second']['wall_s'] < CACHED_RUN_MAX_S, f"cached run {runs['second']['wall_s']:.1f} s"
