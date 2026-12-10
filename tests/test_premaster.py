"""Task 9: run_premaster orchestrator, with synthetic stems, a fake runner, a fake Hermes
and a fake mixer. No host, no plugins, no Ollama, no real songs."""
import json
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from mastering_lab import premaster
from mastering_lab.premaster import run_premaster, signature_for
from mastering_lab.premaster_rules import RULES_VERSION

SR = 48000
SECONDS = 2.5


_SHARED = ('mastering_lab.stem_mixer', 'mastering_lab.auto_mix_candidates', 'mastering_lab.auto_master')


@pytest.fixture(autouse=True)
def real_modules(monkeypatch):
    """test_album_candidates puts stand-in modules into sys.modules at import time, for the
    whole session. Use the real ones here; monkeypatch puts the stand-ins back afterwards."""
    import importlib
    import sys
    import mastering_lab
    for name in _SHARED:
        mod = sys.modules.get(name)
        if mod is not None and getattr(mod, '__file__', None) is None:
            monkeypatch.delitem(sys.modules, name)
            short = name.rsplit('.', 1)[1]
            if hasattr(mastering_lab, short):
                monkeypatch.delattr(mastering_lab, short)
            importlib.import_module(name)


@pytest.fixture()
def no_sweep(monkeypatch):
    """The artifact sweep (v0.33.0) finds nothing: for tests that count the judge's drops or
    fixes exactly. The sweep has its own tests in test_premaster_sweep.py."""
    from mastering_lab import artifact_sweep
    monkeypatch.setattr(artifact_sweep, 'sweep_stem',
                        lambda path, settings, **kw: {'findings': [], 'error': None})


def _write(folder, name, audio):
    sf.write(folder / f'{name}.wav', audio.astype('float32'), SR, subtype='FLOAT')


@pytest.fixture()
def song(tmp_path):
    folder = tmp_path / 'stems'
    folder.mkdir()
    n = int(SR * SECONDS)
    t = np.arange(n) / SR
    rng = np.random.default_rng(7)
    # Lead vocal: mono, a voiced harmonic tone with a strong 744 Hz ring.
    env = 0.6 + 0.4 * np.sin(2 * np.pi * 2 * t) ** 2
    voice = sum(np.sin(2 * np.pi * 220 * k * t) / k for k in range(1, 12)) * 0.05
    voice = voice + rng.standard_normal(n) * 0.01 + 0.08 * np.sin(2 * np.pi * 744 * t)
    _write(folder, 'Lead Vocals', (voice * env)[:, None])
    # Bass: band-limited low noise (30-300 Hz), pulsing, plus some broadband bleed.
    from scipy import signal
    sos = signal.butter(2, [30, 300], 'bandpass', fs=SR, output='sos')
    bass = signal.sosfilt(sos, rng.standard_normal(n)) * 0.5 * (0.5 + 0.5 * np.abs(np.sin(2 * np.pi * 1.5 * t)))
    bass = bass + 0.01 * rng.standard_normal(n)
    _write(folder, 'Bass', np.column_stack([bass, bass]))
    # Unknown stem: quiet noise.
    other = 0.05 * rng.standard_normal((n, 2))
    _write(folder, 'Stem 3', other)
    root = tmp_path / 'root'
    root.mkdir()
    return {'folder': folder, 'root': root, 'target': tmp_path / 'target',
            'config': _config(folder)}


def _config(folder):
    # Built here, not with stem_mixer.config_template: test_album_candidates replaces that
    # function at import time for the whole session.
    files = sorted(folder.glob('*.wav'), key=lambda p: p.name.casefold())
    return {'schema_version': 1, 'tracks': [
        {'file': str(p.resolve()), 'category': 'vocals' if 'Vocal' in p.stem else 'other',
         'gain_db': 0.0, 'pan': 0.0, 'mute': False, 'eq': False} for p in files]}


def fake_runner(*a, **k):
    raise AssertionError('no real host in tests: every slot must be a stand-in')


def ask_all_yes(payload):
    ids = payload['required_ids']
    return {'decisions': {i: {'apply': True, 'strength': 1.0, 'reason': f'fine {i}'} for i in ids},
            'answers': {q['id']: q['choices'][0] for q in payload['questions']}}


def fake_mix(folder, config, output, prepared=None):
    prepared = prepared or {}
    total = None
    for i, track in enumerate(config['tracks']):
        if track.get('mute'):
            continue
        src = prepared.get(str(i)) if track.get('eq') else None
        x, sr = sf.read(src or track['file'], dtype='float64', always_2d=True)
        if x.shape[1] == 1:
            x = np.repeat(x, 2, axis=1)
        x = x * 10 ** (float(track.get('gain_db', 0)) / 20)
        total = x if total is None else total + x[:len(total)]
    peak = float(np.abs(total).max())
    scale = min(1.0, 10 ** (-3 / 20) / peak)
    Path(output).parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(output), total * scale, SR, subtype='PCM_24')
    return {'status': 'ok', 'output': str(output), 'pre_safety_peak_dbfs': 20 * np.log10(peak),
            'global_safety_gain_db': 20 * np.log10(scale)}


def _run(song, **kw):
    kw.setdefault('ask', ask_all_yes)
    kw.setdefault('runner', fake_runner)
    kw.setdefault('render_mix_fn', fake_mix)
    return run_premaster(song['config'], song['folder'], song['target'], root=song['root'], **kw)


def _index(song, name):
    return next(str(i) for i, t in enumerate(song['config']['tracks']) if Path(t['file']).stem == name)


def test_full_run_prints_every_stem_aligned(song):
    prepared, report = _run(song)
    assert report['mode'] == 'full', report.get('error')
    assert report['version'] == RULES_VERSION and report['enabled'] is True
    assert set(prepared) == {_index(song, n) for n in ('Lead Vocals', 'Bass', 'Stem 3')}
    premaster_dir = (song['target'] / 'premaster').resolve()
    for i, path in prepared.items():
        src = sf.info(song['config']['tracks'][int(i)]['file'])
        got = sf.info(path)
        assert Path(path).resolve().parent == premaster_dir
        assert (got.frames, got.samplerate, got.channels) == (src.frames, src.samplerate, src.channels)
    assert set(report['stems']) == {'Lead Vocals', 'Bass', 'Stem 3'}
    lead = report['stems']['Lead Vocals']
    assert lead['role'] == 'lead_vocal'
    assert any(a['action'] == 'low_cut' for a in lead['applied'])
    assert all(a['real'] is False for s in report['stems'].values() for a in s['applied'])
    assert lead['hermes_reasons'] and all(r.startswith('fine ') for r in lead['hermes_reasons'].values())
    assert report['hermes']['mode'] == 'hermes'
    for key in ('before_wav', 'after_wav'):
        p = Path(report[key])
        assert p.is_file() and p.resolve().parent == premaster_dir
    assert report['mix_judge']['full']['ok'] is True
    assert isinstance(report['seconds'], float) and report['signature']
    json.dumps(report)      # stored on the result: must be JSON-safe


def test_stand_in_bass_print_is_not_reverted_by_the_sweep(song):
    # R7: the stand-in compressor after the 1 kHz high cut no longer makes gain steps that the
    # sweep reads as clicks, so the Bass print is kept.
    prepared, report = _run(song)
    assert report['mode'] == 'full', report.get('error')
    bass = report['stems']['Bass']
    assert bass['artifacts']['reverted'] is False and bass['artifacts']['added'] == []
    assert {a['action'] for a in bass['applied']} >= {'high_cut', 'compress'}
    assert _index(song, 'Bass') in prepared


def test_before_after_are_loudness_matched_and_peak_safe(song):
    import pyloudnorm as pyln
    _, report = _run(song)
    a, _ = sf.read(report['before_wav'], always_2d=True)
    b, _ = sf.read(report['after_wav'], always_2d=True)
    meter = pyln.Meter(SR)
    assert abs(meter.integrated_loudness(a) - meter.integrated_loudness(b)) < 0.1
    assert 20 * np.log10(max(np.abs(a).max(), np.abs(b).max())) <= -0.99


def test_sources_are_never_modified(song):
    before = {p.name: p.read_bytes() for p in song['folder'].iterdir()}
    _run(song)
    assert {p.name: p.read_bytes() for p in song['folder'].iterdir()} == before


def test_mix_judge_failure_falls_back_to_safe_subset(song, monkeypatch):
    calls = []
    real = premaster.judge_mix

    def judge(before, after, settings, **kw):
        calls.append(after)
        res = real(before, after, settings, **kw)
        if len(calls) == 1:
            return {**res, 'ok': False, 'reasons': ['car: vocal clarity fell 4.0 dB']}
        return res
    monkeypatch.setattr(premaster, 'judge_mix', judge)
    prepared, report = _run(song)
    assert report['mode'] == 'safe_subset', report.get('error')
    assert len(calls) == 2
    safe = {'cut', 'notch', 'deharsh'}
    for s in report['stems'].values():
        assert {a['family'] for a in s['applied']} <= safe
    assert report['mix_judge']['full']['ok'] is False and report['mix_judge']['safe_subset']['ok'] is True
    assert prepared and Path(report['after_wav']).is_file()
    # Final review I4: the character fixes the safe subset dropped are named, per stem.
    dropped = report['not_kept_safe_subset']
    assert dropped and all(fams and not set(fams) & safe for fams in dropped.values())


def test_full_mode_names_no_dropped_character_fixes(song):
    prepared, report = _run(song)
    assert report['mode'] == 'full' and report.get('not_kept_safe_subset') in (None, {})


def test_mix_judge_failing_twice_gives_no_premaster(song, monkeypatch):
    monkeypatch.setattr(premaster, 'judge_mix',
                        lambda *a, **k: {'ok': False, 'reasons': ['peak'], 'thresholds': {}})
    prepared, report = _run(song)
    assert report['mode'] == 'none' and prepared == {}
    assert 'error' not in report
    assert report['mix_judge']['safe_subset']['ok'] is False


def test_render_failure_fails_closed(song, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError('host exploded')
    monkeypatch.setattr(premaster, 'render_all', boom)
    prepared, report = _run(song)
    assert prepared == {}
    assert report == {'enabled': True, 'mode': 'none', 'error': 'RuntimeError: host exploded'}


def test_owner_saturation_replaces_premaster_saturation(song):
    seen = []

    def ask(payload):
        seen.extend(c['action'] for s in payload['stems'].values() for c in s['candidates']
                    if 'Bass' in payload['stems'])
        return ask_all_yes(payload)
    prepared, report = _run(song, ask=ask, owner_saturation={'Bass'})
    assert report['mode'] == 'full', report.get('error')
    assert 'saturation' not in seen and seen       # Hermes never saw it
    assert all(a['action'] != 'saturation' for a in report['stems']['Bass']['applied'])


def test_owner_saturation_accepts_source_paths(song):
    bass = next(t['file'] for t in song['config']['tracks'] if Path(t['file']).stem == 'Bass')
    _, report = _run(song, owner_saturation={bass})
    assert all(a['action'] != 'saturation' for a in report['stems']['Bass']['applied'])


def test_hermes_off_uses_rule_defaults(song):
    def never(payload):
        raise AssertionError('Hermes is off')
    _, report = _run(song, hermes=False, ask=never)
    assert report['mode'] == 'full'
    assert report['hermes']['mode'] == 'fallback' and report['hermes']['reason'] == 'Hermes off'
    assert all(s['hermes_reasons'] == {} for s in report['stems'].values())


def test_drop_fixes_removes_one_notch_by_id_and_other_families_whole():
    plan = {'S': [{'id': 'S:notch:1', 'family': 'notch'}, {'id': 'S:notch:2', 'family': 'notch'},
                  {'id': 'S:bell:1', 'family': 'tone'}, {'id': 'S:low_cut:1', 'family': 'cut'}],
            'T': [{'id': 'T:notch:1', 'family': 'notch'}]}
    out = premaster._drop_fixes(plan, {'S': [{'family': 'notch', 'id': 'S:notch:2', 'hz': 560.0},
                                             {'family': 'tone'}]})
    assert [f['id'] for f in out['S']] == ['S:notch:1', 'S:low_cut:1']
    assert [f['id'] for f in out['T']] == ['T:notch:1']


@pytest.mark.usefixtures('no_sweep')
def test_judge_drop_rerenders_without_only_the_dropped_notch(song, monkeypatch):
    seen = {}

    def judge(before, after, fixes):
        notches = [f for f in fixes if f['family'] == 'notch']
        fams = list(dict.fromkeys(f['family'] for f in fixes))
        if len(notches) < 2:
            return {'keep': fams, 'drop': [], 'notes': []}
        bad = notches[-1]
        seen[bad['id']] = [f['id'] for f in notches[:-1]]
        return {'keep': fams, 'notes': [],
                'drop': [{'family': 'notch', 'id': bad['id'], 'hz': float(bad['params']['hz']),
                          'reason_en': 'weak', 'reason_fr': 'faible'}]}
    monkeypatch.setattr(premaster, 'judge_stem', judge)
    _, report = _run(song)
    assert report['mode'] == 'full', report.get('error')
    assert seen, 'the fixture song needs a stem with two notches'
    checked = 0
    for name, s in report['stems'].items():
        ids = [a['id'] for a in s['applied']]
        for bad, others in seen.items():
            if bad.rsplit(':', 2)[0] == name:
                assert bad not in ids and all(o in ids for o in others), (bad, ids)
                assert [d['id'] for d in s['dropped']] == [bad]
                checked += 1
    assert checked


@pytest.mark.usefixtures('no_sweep')
def test_judge_drop_rerenders_without_dropped_family(song, monkeypatch):
    def judge(before, after, fixes):
        fams = list(dict.fromkeys(f['family'] for f in fixes))
        drop = [f for f in fams if f == 'cut']
        return {'keep': [f for f in fams if f not in drop],
                'drop': [{'family': f, 'reason_en': 'did nothing', 'reason_fr': 'rien'} for f in drop]}
    monkeypatch.setattr(premaster, 'judge_stem', judge)
    prepared, report = _run(song)
    assert report['mode'] == 'full', report.get('error')
    for s in report['stems'].values():
        assert all(a['family'] != 'cut' for a in s['applied'])
    bass = report['stems']['Bass']
    assert [d['family'] for d in bass['dropped']] == ['cut']
    assert bass['dropped'][0]['reason_en'] == 'did nothing'


def test_deesser_stems_lists_sources_with_vocal_deess(song):
    _, report = _run(song)
    lead = next(t['file'] for t in song['config']['tracks'] if Path(t['file']).stem == 'Lead Vocals')
    applied = [a['action'] for a in report['stems']['Lead Vocals']['applied']]
    assert 'deharsh_dynamic' in applied            # the 7 kHz vocal de-ess
    assert report['deesser_stems'] == [str(Path(lead).resolve())]


def test_deess_skip_counts_only_a_de_ess_that_passed_calibration():
    # R36 (final review I6): an unmatched Pro-DS never makes auto de-sizzle skip the vocal.
    prods = {'action': 'deharsh_dynamic', 'plugin': premaster.PRO_DS, 'real': True, 'params': {'hz': 7000}}
    assert premaster._is_deess(prods, prods_matched=True)
    assert not premaster._is_deess(prods, prods_matched=False)
    band = {'action': 'deharsh_dynamic', 'plugin': premaster.PRO_Q, 'real': True, 'params': {'hz': 7000}}
    assert premaster._is_deess(band, prods_matched=False)
    standin = {'action': 'deharsh_dynamic', 'plugin': 'stand-in', 'real': False, 'params': {'hz': 7000}}
    assert premaster._is_deess(standin, prods_matched=False)
    assert not premaster._is_deess({**band, 'params': {'hz': 3000}}, prods_matched=False)


def test_deesser_stems_empty_when_hermes_declines_deess(song):
    def ask(payload):
        ans = ask_all_yes(payload)
        for cid, d in ans['decisions'].items():
            if ':deharsh_dynamic:' in cid:
                d['apply'] = False
        return ans
    _, report = _run(song, ask=ask)
    assert report['deesser_stems'] == []


def test_second_run_reuses_cached_prints(song):
    first, _ = _run(song)
    stamps = {i: Path(p).stat().st_mtime_ns for i, p in first.items()}
    second, report = _run(song)
    assert second == first and report['mode'] == 'full'
    assert {i: Path(p).stat().st_mtime_ns for i, p in second.items()} == stamps


def test_signature_for_matches_report_signature(song):
    _, report = _run(song)
    assert signature_for(song['folder'], song['root'], hermes=True) == report['signature']
    _, off = _run(song, hermes=False)
    assert signature_for(song['folder'], song['root'], hermes=False) == off['signature']
    assert off['signature'] != report['signature']


def test_signature_changes_with_calibration_and_sources(song):
    base = signature_for(song['folder'], song['root'])
    cal = song['root'] / 'settings' / 'plugin_calibration.json'
    cal.parent.mkdir(parents=True, exist_ok=True)
    cal.write_text(json.dumps({'FabFilter Saturn 2': {'status': 'ready', 'version': 'x',
                                                      'identity': {'path': 'p', 'sha256': 'abc'}}}))
    with_cal = signature_for(song['folder'], song['root'])
    assert with_cal != base
    sf.write(song['folder'] / 'Bass.wav', np.zeros((SR, 2), dtype='float32'), SR)
    assert signature_for(song['folder'], song['root']) != with_cal


def test_stop_set_gives_no_premaster(song):
    import threading
    stop = threading.Event()
    stop.set()
    prepared, report = _run(song, stop=stop)
    # Final review I2 / R37 (T9): a cancel is its own outcome, not an error.
    assert prepared == {} and report['mode'] == 'cancelled' and 'error' not in report


def test_stop_during_render_cancels_and_threads_stop_and_timeouts(song, monkeypatch):
    import threading
    stop = threading.Event()
    real = premaster.render_all
    seen = []

    def spy(*a, **k):
        seen.append(k)
        res = real(*a, **k)
        stop.set()                      # the owner presses Cancel during the stem prints
        return res
    monkeypatch.setattr(premaster, 'render_all', spy)
    asked = []
    prepared, report = _run(song, stop=stop, ask=lambda p: asked.append(p) or ask_all_yes(p))
    assert prepared == {} and report['mode'] == 'cancelled' and 'error' not in report
    assert len(seen) == 1 and seen[0]['stop'] is stop and isinstance(seen[0]['timed_out'], set)
    assert not list((song['target'] / 'premaster').glob('run-*.json'))


def test_decide_gets_stop(song, monkeypatch):
    import threading
    stop = threading.Event()
    got = {}
    real = premaster.decide

    def spy(*a, **k):
        got.update(k)
        return real(*a, **k)
    monkeypatch.setattr(premaster, 'decide', spy)
    _run(song, stop=stop)
    assert got['stop'] is stop


def test_one_timed_out_set_for_every_render_of_a_run(song, monkeypatch):
    real = premaster.render_all
    sets = []

    def spy(*a, **k):
        sets.append(k['timed_out'])
        return real(*a, **k)
    monkeypatch.setattr(premaster, 'render_all', spy)
    monkeypatch.setattr(premaster, 'judge_mix',
                        lambda *a, **k: {'ok': False, 'reasons': ['peak'], 'thresholds': {}})
    _run(song)
    assert len(sets) >= 2 and all(s is sets[0] for s in sets)


def test_progress_messages(song):
    msgs = []
    _run(song, progress=msgs.append)
    assert msgs and all(isinstance(m, str) for m in msgs)


# ---- R18: a folder that isn't the Suno layout -----------------------------------------
@pytest.fixture()
def odd_song(tmp_path):
    folder = tmp_path / 'odd'
    folder.mkdir()
    sr = 44100
    n = int(sr * SECONDS)
    t = np.arange(n) / sr
    rng = np.random.default_rng(3)
    mono = 0.2 * np.sin(2 * np.pi * 330 * t) + 0.03 * rng.standard_normal(n)
    sf.write(folder / 'Stem 3.wav', mono.astype('float32'), sr, subtype='PCM_16')      # mono
    pad = 0.1 * rng.standard_normal((n, 2))
    sf.write(folder / 'Zorblax take 2.wav', pad.astype('float32'), sr, subtype='PCM_24')
    root = tmp_path / 'root'
    root.mkdir()
    return {'folder': folder, 'root': root, 'target': tmp_path / 'target', 'config': _config(folder)}


def fake_mix_any_rate(folder, config, output, prepared=None):
    prepared = prepared or {}
    total, rate = None, None
    for i, track in enumerate(config['tracks']):
        src = prepared.get(str(i)) if track.get('eq') else None
        x, sr = sf.read(src or track['file'], dtype='float64', always_2d=True)
        rate = rate or sr
        if x.shape[1] == 1:
            x = np.repeat(x, 2, axis=1)
        total = x if total is None else total + x[:len(total)]
    peak = float(np.abs(total).max())
    scale = min(1.0, 10 ** (-3 / 20) / peak) if peak else 1.0
    sf.write(str(output), total * scale, rate, subtype='PCM_24')
    return {'pre_safety_peak_dbfs': 20 * np.log10(max(peak, 1e-12))}


def test_odd_folder_two_unknown_stems_44k_mono(odd_song):
    prepared, report = run_premaster(odd_song['config'], odd_song['folder'], odd_song['target'],
                                     root=odd_song['root'], hermes=False, runner=fake_runner,
                                     render_mix_fn=fake_mix_any_rate)
    assert report['mode'] == 'full', report.get('error')
    assert {s['role'] for s in report['stems'].values()} == {'fx_other'}
    assert len(prepared) == 2
    for i, path in prepared.items():
        src = sf.info(odd_song['config']['tracks'][int(i)]['file'])
        got = sf.info(path)
        assert (got.frames, got.samplerate, got.channels) == (src.frames, src.samplerate, src.channels)
    assert sf.info(odd_song['folder'] / 'Stem 3.wav').channels == 1
    assert sf.info(report['after_wav']).samplerate == 44100
    assert report['mix_judge']['full']['clarity_before'] == {'car': None, 'phone': None, 'earbuds': None}


def test_odd_folder_all_muted_is_rejected_not_crashed(odd_song):
    # Hermes mutes every stem: the mix judge must refuse a silent After, not crash on it.
    prepared, report = run_premaster(odd_song['config'], odd_song['folder'], odd_song['target'],
                                     root=odd_song['root'], ask=ask_all_yes, runner=fake_runner,
                                     render_mix_fn=fake_mix_any_rate)
    assert 'error' not in report, report.get('error')
    assert report['mode'] == 'none' and prepared == {}
    assert any('silence' in r for r in report['mix_judge']['full']['reasons'])


def test_parts_skips_clarity_when_rates_differ(tmp_path):
    from mastering_lab.premaster import _parts
    sf.write(tmp_path / 'Lead Vocals.wav', np.zeros((4800, 1), dtype='float32'), 48000)
    sf.write(tmp_path / 'Bass.wav', np.zeros((4410, 2), dtype='float32'), 44100)
    cfg = _config(tmp_path)
    names = [Path(t['file']).stem for t in cfg['tracks']]
    sources = {n: Path(t['file']) for n, t in zip(names, cfg['tracks'])}
    assert _parts(cfg, names, sources, {}) is None


# ---- R25/R26: the stem judge gets ring probes; its notes reach the report ---------------
def test_judge_gets_ring_probes_for_notches_and_print_rings(song, monkeypatch):
    seen = {}
    real = premaster.judge_stem

    def judge(before, after, fixes):
        seen[len(seen)] = (before, after, fixes)
        return real(before, after, fixes)
    monkeypatch.setattr(premaster, 'judge_stem', judge)
    _, report = _run(song)
    assert report['mode'] == 'full', report.get('error')
    found = False
    for before, after, fixes in seen.values():
        notch_hz = [float(f['params']['hz']) for f in fixes if f['family'] == 'notch']
        ring_hz = [float(h) for h, _ in after.get('resonances') or []]
        for hz in notch_hz + ring_hz:
            assert any(abs(hz - k) < 1e-6 for k in before['probe']), (hz, before['probe'])
            assert any(abs(hz - k) < 1e-6 for k in after['probe']), (hz, after['probe'])
            found = True
    assert found


def test_judge_notes_reach_the_report(song, monkeypatch):
    def judge(before, after, fixes):
        fams = list(dict.fromkeys(f['family'] for f in fixes))
        return {'keep': fams, 'drop': [], 'notes': ['A new ring at 369 Hz matches no EQ move']}
    monkeypatch.setattr(premaster, 'judge_stem', judge)
    _, report = _run(song)
    assert report['stems']['Lead Vocals']['judge_notes'] == ['A new ring at 369 Hz matches no EQ move']


def test_signature_covers_the_judge_version(song, monkeypatch):
    base = signature_for(song['folder'], song['root'])
    monkeypatch.setattr(premaster, 'JUDGE_VERSION', 'judge-test')
    assert signature_for(song['folder'], song['root']) != base


def test_signature_covers_render_version_host_and_settings(song, monkeypatch):
    # Final review M5: a render change, a rebuilt host or new judge settings mean a new pre-master.
    import os
    from mastering_lab import premaster_render
    from mastering_lab.learning_simulate import settings_path
    from mastering_lab.plugin_calibration import _default_host
    root = song['root']
    base = signature_for(song['folder'], root)
    monkeypatch.setattr(premaster_render, 'RENDER_VERSION', 'render-test')
    assert signature_for(song['folder'], root) != base
    monkeypatch.undo()
    assert signature_for(song['folder'], root) == base
    host = Path(_default_host(root))
    host.parent.mkdir(parents=True, exist_ok=True)
    host.write_bytes(b'host v1')
    with_host = signature_for(song['folder'], root)
    assert with_host != base
    host.write_bytes(b'host v2 rebuilt')
    os.utime(host, (1, 1))
    assert signature_for(song['folder'], root) != with_host
    before = signature_for(song['folder'], root)
    path = settings_path(root)
    existed = path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('{"margins": {"mono_max_vocal_drop_db": 2.5}}', encoding='utf-8')
    assert signature_for(song['folder'], root) != before
    if not existed:
        path.unlink()


def test_signature_never_creates_the_settings_file(song):
    from mastering_lab.learning_simulate import settings_path
    path = settings_path(song['root'])
    if path.exists():
        path.unlink()
    signature_for(song['folder'], song['root'])
    assert not path.exists()


# ---- R28: the whole result is cached by signature ------------------------------------
def _no_work(monkeypatch):
    def boom(*a, **k):
        raise AssertionError('should come from the run cache')
    monkeypatch.setattr(premaster, 'measure_song', boom)
    monkeypatch.setattr(premaster, 'render_all', boom)


def test_identical_second_run_comes_from_the_run_cache(song, monkeypatch):
    first = _run(song)
    assert first[1]['mode'] == 'full'
    _no_work(monkeypatch)
    second = _run(song)
    assert second == first


def test_run_cache_ignored_when_a_file_is_gone(song, monkeypatch):
    prepared, report = _run(song)
    Path(report['after_wav']).unlink()
    calls = []
    real = premaster.measure_song
    monkeypatch.setattr(premaster, 'measure_song', lambda p: calls.append(1) or real(p))
    again, rep2 = _run(song)
    assert calls and rep2['mode'] == 'full' and Path(rep2['after_wav']).is_file()


def test_run_cache_keyed_by_owner_saturation(song, monkeypatch):
    _run(song)
    calls = []
    real = premaster.measure_song
    monkeypatch.setattr(premaster, 'measure_song', lambda p: calls.append(1) or real(p))
    _, rep = _run(song, owner_saturation={'Bass'})
    assert calls
    assert all(a['action'] != 'saturation' for a in rep['stems']['Bass']['applied'])


def test_hermes_fallback_is_not_cached(song, monkeypatch):
    def down(payload):
        raise ConnectionError('Ollama off')
    _, rep = _run(song, ask=down)
    assert rep['hermes']['mode'] != 'hermes'
    calls = []
    real = premaster.measure_song
    monkeypatch.setattr(premaster, 'measure_song', lambda p: calls.append(1) or real(p))
    _run(song, ask=down)
    assert calls


def test_mode_none_is_not_cached(song, monkeypatch):
    monkeypatch.setattr(premaster, 'judge_mix',
                        lambda *a, **k: {'ok': False, 'reasons': ['peak'], 'thresholds': {}})
    _, rep = _run(song)
    assert rep['mode'] == 'none'
    assert not list((song['target'] / 'premaster').glob('run-*.json'))


def test_render_fallback_is_not_cached(song, monkeypatch):
    real = premaster.render_all

    def flaky(*a, **k):
        res = real(*a, **k)
        for r in res.values():
            for e in r.get('applied') or []:
                e['fallback_reason'] = 'Pro-Q 4 timed out'
        return res
    monkeypatch.setattr(premaster, 'render_all', flaky)
    _, rep = _run(song)
    assert rep['mode'] == 'full'
    assert not list((song['target'] / 'premaster').glob('run-*.json'))


def _counting(monkeypatch):
    calls = []
    real = premaster.measure_song
    monkeypatch.setattr(premaster, 'measure_song', lambda p: calls.append(1) or real(p))
    return calls


def test_run_cache_a_b_a_keeps_each_runs_own_before_after(song, monkeypatch):
    # A, then B (different gain) in the same folder, then A again from the cache: A's report
    # must still point at A's Before/After audio, not B's.
    _, rep_a = _run(song)
    audio_a = {k: Path(rep_a[k]).read_bytes() for k in ('before_wav', 'after_wav')}
    song['config']['tracks'][1]['gain_db'] = -6.0
    _, rep_b = _run(song)
    assert rep_b['before_wav'] != rep_a['before_wav'] and rep_b['after_wav'] != rep_a['after_wav']
    song['config']['tracks'][1]['gain_db'] = 0.0
    calls = _counting(monkeypatch)
    _, again = _run(song)
    assert not calls and again == rep_a
    assert {k: Path(again[k]).read_bytes() for k in ('before_wav', 'after_wav')} == audio_a


@pytest.mark.parametrize('field,value', [('gain_db', -3.0), ('pan', 0.4), ('mute', True)])
def test_run_cache_invalidated_by_track_change(song, monkeypatch, field, value):
    _run(song)
    target = next(t for t in song['config']['tracks'] if Path(t['file']).stem == 'Stem 3')
    target[field] = value
    calls = _counting(monkeypatch)
    _run(song)
    assert calls


def test_run_cache_invalidated_by_hermes_flag(song, monkeypatch):
    _run(song)
    calls = _counting(monkeypatch)
    _, rep = _run(song, hermes=False)
    assert calls and rep['hermes']['enabled'] is False


def test_notch_probe_is_fine_at_each_notch_centre(song, monkeypatch):
    # R33: every notch (static or dynamic) is probed on fine frames at its centre.
    calls = []
    real = premaster.probe

    def spy(path, freqs, fine=False):
        calls.append((list(freqs), fine))
        return real(path, freqs, fine=fine)
    monkeypatch.setattr(premaster, 'probe', spy)
    seen = []
    real_judge = premaster.judge_stem
    monkeypatch.setattr(premaster, 'judge_stem', lambda b, a, f: seen.append((b, a, f)) or real_judge(b, a, f))
    _, report = _run(song)
    assert report['mode'] == 'full', report.get('error')
    fine = [fr for fr, is_fine in calls if is_fine]
    assert fine
    notches = 0
    for before, after, fixes in seen:
        for f in fixes:
            if f['family'] == 'notch':
                notches += 1
                hz = float(f['params']['hz'])
                assert any(abs(hz - k) < 1e-6 for fr in fine for k in fr)
                assert any(abs(hz - k) < 1e-6 for k in before['notch_probe'])
                assert any(abs(hz - k) < 1e-6 for k in after['notch_probe'])
    assert notches


@pytest.mark.parametrize('exc', [MemoryError('low memory'), OSError('file locked by the DAW')])
def test_stem_left_untouched_by_an_exception_is_not_run_cached(song, monkeypatch, exc):
    # Final review I3: a transient stem-level failure must not be replayed from the run cache.
    from mastering_lab import premaster_render
    real = premaster_render.render_stem

    def flaky(source, out, fixes, **kw):
        if Path(source).stem == 'Bass':
            raise exc
        return real(source, out, fixes, **kw)
    monkeypatch.setattr(premaster_render, 'render_stem', flaky)
    _, rep = _run(song)
    assert rep['mode'] in ('full', 'safe_subset')
    assert not rep['stems']['Bass']['applied'] and rep['stems']['Bass']['failed']
    assert not list((song['target'] / 'premaster').glob('run-*.json'))
    monkeypatch.setattr(premaster_render, 'render_stem', real)
    _, again = _run(song)
    assert again['stems']['Bass']['applied']


def test_standin_memory_error_is_not_cached(song, monkeypatch):
    # A stand-in that runs out of memory is transient too: neither the print sidecar nor the run.
    from mastering_lab import premaster_render

    def oom(y, sr, fixes):
        raise MemoryError('low memory')
    monkeypatch.setitem(premaster_render._SLOTS, 'saturation',
                        premaster_render._SLOTS['saturation'][:3] + (oom,) + premaster_render._SLOTS['saturation'][4:])
    _, rep = _run(song)
    assert any('MemoryError' in f['reason'] for s in rep['stems'].values() for f in s['failed'])
    pm = song['target'] / 'premaster'
    assert not list(pm.glob('run-*.json'))
    assert not [j for j in pm.glob('stem-*.json')
                if 'MemoryError' in j.read_text(encoding='utf-8')]


# ---- final review M8: old Before/After pairs and stale prints are pruned per song ---------------
def test_old_pairs_runs_and_stale_prints_are_pruned(song):
    sources = {p.name: p.read_bytes() for p in song['folder'].iterdir()}
    out = Path(song['target']) / 'premaster'
    reports = []
    for gain in (0.0, -1.0, -2.0, -3.0):
        song['config']['tracks'][1]['gain_db'] = gain
        reports.append(_run(song)[1])
        if gain == 0.0:     # stale leftovers of an older run (other fixes, other plugins)
            for name in ('stem-0-0123456789abcdef.wav', 'stem-0-0123456789abcdef.json',
                         'before-0123456789abcdef.wav', 'after-0123456789abcdef.wav',
                         'run-0123456789abcdef.json', 'notes.txt'):
                (out / name).write_bytes(b'old')
    runs = sorted(p.name for p in out.glob('run-*.json'))
    assert len(runs) == 3                                   # the current run and the two before it
    assert not Path(reports[0]['before_wav']).exists() and not Path(reports[0]['after_wav']).exists()
    for rep in reports[1:]:
        assert Path(rep['before_wav']).is_file() and Path(rep['after_wav']).is_file()
    for name in ('stem-0-0123456789abcdef.wav', 'stem-0-0123456789abcdef.json',
                 'before-0123456789abcdef.wav', 'after-0123456789abcdef.wav', 'run-0123456789abcdef.json'):
        assert not (out / name).exists(), name
    assert (out / 'notes.txt').exists()                     # only its own kinds of file
    # Every kept run still points at audio that exists, and the sources are never touched.
    for run in out.glob('run-*.json'):
        data = json.loads(run.read_text(encoding='utf-8'))
        assert all(Path(f).is_file() for f in data['prepared'].values())
    assert {p.name: p.read_bytes() for p in song['folder'].iterdir()} == sources


def test_a_cache_hit_keeps_its_own_files_when_pruning(song, monkeypatch):
    _, rep_a = _run(song)
    for gain in (-1.0, -2.0, -3.0):
        song['config']['tracks'][1]['gain_db'] = gain
        _run(song)
    song['config']['tracks'][1]['gain_db'] = -1.0          # still among the last three: a hit
    calls = _counting(monkeypatch)
    prepared, rep = _run(song)
    assert not calls
    assert Path(rep['before_wav']).is_file() and all(Path(f).is_file() for f in prepared.values())
