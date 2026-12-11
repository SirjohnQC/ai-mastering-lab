"""Task 4 (v0.33.0): the stem artifact sweep inside run_premaster. Synthetic stems, a fake
runner and a fake mixer (same fixtures as tests/test_premaster.py). No host, no plugins."""
import json
import threading
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from mastering_lab import artifact_sweep, premaster, repair_markers
from mastering_lab.premaster import run_premaster

SR = 48000
SECONDS = 4.0

_SHARED = ('mastering_lab.stem_mixer', 'mastering_lab.auto_mix_candidates', 'mastering_lab.auto_master')


@pytest.fixture(autouse=True)
def real_modules(monkeypatch):
    """test_album_candidates puts stand-in modules into sys.modules at import time."""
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


def _write(folder, name, audio):
    sf.write(folder / f'{name}.wav', audio.astype('float32'), SR, subtype='FLOAT')


def _voice(n, t, rng):
    # Band-limited noise with a syllable envelope: no steady harmonics the sweep would read
    # as rings of their own.
    from scipy import signal
    sos = signal.butter(2, [150, 8000], 'bandpass', fs=SR, output='sos')
    env = 0.6 + 0.4 * np.sin(2 * np.pi * 2 * t) ** 2
    return signal.sosfilt(sos, rng.standard_normal(n)) * 0.1 * env


def _drums(n, t, rng, gap=None):
    from scipy import signal
    sos = signal.butter(2, [60, 6000], 'bandpass', fs=SR, output='sos')
    d = signal.sosfilt(sos, rng.standard_normal(n)) * 0.2
    if gap is not None:
        a = int(gap[0] * SR)
        d[a:a + int(gap[1] * SR)] = 0.0
    return np.column_stack([d, d])


def _make(tmp_path, *, ring=False, gap=None):
    folder = tmp_path / 'song' / 'stems'
    folder.mkdir(parents=True)
    n = int(SR * SECONDS)
    t = np.arange(n) / SR
    rng = np.random.default_rng(11)
    voice = _voice(n, t, rng)
    if ring:
        # Strong enough to outlast the rule notch, weak enough for rule + sweep notch together.
        voice = voice + 0.0115 * np.sin(2 * np.pi * 2400 * t)
    _write(folder, 'Lead Vocals', voice[:, None])
    _write(folder, 'Drums', _drums(n, t, rng, gap))
    _write(folder, 'Stem 3', 0.0005 * rng.standard_normal((n, 2)))   # almost silent: muted
    root = tmp_path / 'root'
    root.mkdir()
    files = sorted(folder.glob('*.wav'), key=lambda p: p.name.casefold())
    config = {'schema_version': 1, 'tracks': [
        {'file': str(p.resolve()), 'category': 'vocals' if 'Vocal' in p.stem else 'other',
         'gain_db': 0.0, 'pan': 0.0, 'mute': False, 'eq': False} for p in files]}
    return {'folder': folder.resolve(), 'root': root, 'target': tmp_path / 'target', 'config': config}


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


def test_sweep_fixes_injected_ring_in_vocal(tmp_path):
    song = _make(tmp_path, ring=True)
    prepared, report = _run(song)
    assert report['mode'] in ('full', 'safe_subset'), report.get('error')
    assert report['artifacts_checked'] is True
    lead = report['stems']['Lead Vocals']
    art = lead['artifacts']
    assert art['error'] is None and art['skipped'] is None and art['reverted'] is False
    assert any(f['code'] in ('resonance', 'whistle') and abs(f['freq_hz'] - 2400) < 60
               for f in art['fixed'])
    assert any('sweep_notch_dynamic' in a['id'] for a in lead['applied'])
    assert set(art) == {'fixed', 'left', 'added', 'reverted', 'skipped', 'error'}
    lead_index = next(str(i) for i, t in enumerate(song['config']['tracks'])
                      if Path(t['file']).stem == 'Lead Vocals')
    assert lead['out'] == prepared[lead_index]         # the print the song was mixed from


def test_sweep_reverts_stem_with_added_artifact(tmp_path, monkeypatch):
    song = _make(tmp_path)
    premaster_dir = str((song['target'] / 'premaster').resolve())
    click = {'code': 'click', 'severity': 'warn', 'freq_hz': None, 'times': [[1.5, 1.501]],
             'prominence_db': 40.0, 'count': 1, 'fr': 'Un clic à 0:02.', 'en': 'A click at 0:02.',
             'suggestion': {'fr': 'x', 'en': 'x'}}

    def fake_sweep(path, settings, *, others=None, vocal=False):
        printed = str(Path(path).resolve()).startswith(premaster_dir)
        return {'findings': [dict(click)] if printed else [], 'error': None}

    monkeypatch.setattr(artifact_sweep, 'sweep_stem', fake_sweep)
    prepared, report = _run(song)
    assert 'error' not in report, report.get('error')
    lead = report['stems']['Lead Vocals']
    assert lead['artifacts']['reverted'] is True
    assert lead['applied'] == []
    assert lead['artifacts']['added'] and lead['artifacts']['added'][0]['code'] == 'click'
    assert lead['reason'] == 'the pre-master added click at 0:02; this stem is left untouched'
    lead_index = next(str(i) for i, t in enumerate(song['config']['tracks'])
                      if Path(t['file']).stem == 'Lead Vocals')
    assert lead_index not in prepared
    source = next(t['file'] for t in song['config']['tracks'] if Path(t['file']).stem == 'Lead Vocals')
    assert Path(lead['out']) == Path(source).resolve()   # reverted: the source is what plays
    for f in lead['artifacts']['left']:
        if f['suggestion']['en'] != 'Regenerate that bit in Suno.':
            assert f['suggestion']['en'].endswith(': regenerate that bit in Suno.')


def test_dropout_becomes_regenerate_marker(tmp_path):
    song = _make(tmp_path, gap=(2.0, 0.1))
    prepared, report = _run(song)
    assert report['mode'] in ('full', 'safe_subset'), report.get('error')
    art = report['stems']['Drums']['artifacts']
    drops = [f for f in art['left'] if f['code'] == 'dropout']
    assert drops, art
    assert drops[0]['suggestion']['en'] == 'Regenerate that bit in Suno.'
    markers = repair_markers.read_markers(song['root'], song['folder'])
    assert len(markers) == 1
    m = markers[0]
    assert m['action'] == 'regenerate' and m['issue'] == 'digital_artifact'
    assert m['notes'] == 'found by the AI sweep: Drums dropout'
    assert 1900 <= m['start_ms'] <= 2100 and m['end_ms'] > m['start_ms']
    # A second (uncached) run does not duplicate the marker.
    for f in (song['target'] / 'premaster').glob('run-*.json'):
        f.unlink()
    _run(song)
    assert len(repair_markers.read_markers(song['root'], song['folder'])) == 1


def test_muted_stem_is_skipped(tmp_path):
    song = _make(tmp_path)
    prepared, report = _run(song)
    other = report['stems']['Stem 3']
    assert any(a['action'] == 'level' and a['params'].get('mute') for a in other['applied'])
    assert other['artifacts']['skipped'] == 'muted'
    assert other['artifacts']['added'] == []


def test_marker_write_failure_is_a_note_not_a_failure(tmp_path, monkeypatch):
    song = _make(tmp_path, gap=(2.0, 0.1))

    def boom(*a, **k):
        raise OSError('disk full')

    monkeypatch.setattr(repair_markers, 'write_markers', boom)
    prepared, report = _run(song)
    assert report['mode'] in ('full', 'safe_subset'), report.get('error')
    assert any('disk full' in n for n in report['notes'])


def test_sweep_error_is_recorded_and_still_cached(tmp_path, monkeypatch):
    song = _make(tmp_path)

    def broken(path, settings, *, others=None, vocal=False):
        return {'findings': [], 'error': 'ValueError: unreadable'}

    monkeypatch.setattr(artifact_sweep, 'sweep_stem', broken)
    prepared, report = _run(song)
    assert report['mode'] in ('full', 'safe_subset'), report.get('error')
    assert report['stems']['Lead Vocals']['artifacts']['error'] == 'ValueError: unreadable'
    assert list((song['target'] / 'premaster').glob('run-*.json'))


def test_sweep_respects_stop(tmp_path, monkeypatch):
    song = _make(tmp_path)
    stop = threading.Event()
    real = artifact_sweep.sweep_stem

    def stopping(path, settings, **kw):
        stop.set()
        return real(path, settings, **kw)

    monkeypatch.setattr(artifact_sweep, 'sweep_stem', stopping)
    prepared, report = _run(song, stop=stop)
    assert prepared == {} and report['mode'] == 'cancelled' and 'error' not in report


def test_fixes_for_findings_maps_each_code(tmp_path):
    from mastering_lab.premaster_rules import fixes_for_findings
    p = tmp_path / 's.wav'
    t = np.arange(SR * 2) / SR
    sf.write(str(p), (0.1 * np.sin(2 * np.pi * 2400 * t)).astype('float32'), SR)
    found = [
        {'code': 'resonance', 'freq_hz': 2400.0, 'times': [[0, 2]]},
        {'code': 'whistle', 'freq_hz': 6000.0, 'times': [[0, 1]]},
        {'code': 'hum', 'freq_hz': 50.2, 'times': [[0, 2]]},
        {'code': 'rumble', 'freq_hz': None, 'times': []},
        {'code': 'dc_offset', 'freq_hz': None, 'times': []},
        {'code': 'ultrasonic', 'freq_hz': None, 'times': []},
        {'code': 'click', 'freq_hz': None, 'times': [[1.0, 1.001]], 'count': 1},
        {'code': 'click', 'freq_hz': None, 'times': [[1.0, 1.001]], 'count': 21},
        {'code': 'dropout', 'freq_hz': None, 'times': [[1.0, 1.1]], 'count': 1},
    ]
    fixes = fixes_for_findings('V', 'lead_vocal', found, str(p))
    by = {}
    for f in fixes:
        by.setdefault(f['action'], []).append(f)
    assert [f['params']['hz'] for f in by['notch_dynamic']] == [2400.0, 6000.0]
    assert [f['params']['range_db'] for f in by['notch_dynamic']] == [-4, -3]   # ring, whistle (R30)
    assert all(f['params']['q'] == 8 and f['params']['threshold_db'] is not None for f in by['notch_dynamic'])
    assert [f['params']['hz'] for f in by['notch']] == pytest.approx([50.2, 100.4, 150.6])
    assert all(f['params']['gain_db'] == -12 and f['params']['q'] == 20 for f in by['notch'])
    assert by['low_cut'][0]['params'] == {'hz': 25, 'slope': 24} and len(by['low_cut']) == 1
    assert by['high_cut'][0]['params'] == {'hz': 20000, 'slope': 24}
    assert len(by['declick']) == 1
    d = by['declick'][0]
    assert d['params'] == {'spans_s': [[1.0, 1.001]]} and d['plugin'] == 'none' and d['family'] == 'declick'
    assert by['notch_dynamic'][0]['id'] == 'V:sweep_notch_dynamic:1'
    assert by['notch_dynamic'][1]['id'] == 'V:sweep_notch_dynamic:2'
    assert {f['family'] for f in fixes} == {'notch', 'cut', 'declick'}
    assert all(f['stem'] == 'V' and f['role'] == 'lead_vocal' for f in fixes)


def test_declick_fixes_every_click_not_only_the_shown_three(tmp_path):
    # R4: the click finding shows 3 times; the de-click and its judge use all 5.
    from scipy import signal
    song = _make(tmp_path)
    n = int(SR * SECONDS)
    rng = np.random.default_rng(5)
    sos = signal.butter(4, [150, 1500], 'bandpass', fs=SR, output='sos')
    v = signal.sosfilt(sos, rng.standard_normal(n)) * 0.3
    k = int(0.002 * SR)
    click = 0.3 * np.exp(-np.arange(k) / (0.0005 * SR))
    at = (0.5, 1.0, 1.5, 2.5, 3.0)
    for s in at:
        i = int(s * SR)
        v[i:i + k] += click
    _write(song['folder'], 'Lead Vocals', v[:, None])
    # These synthetic clicks are about 47 dB over the bed: pin the v0.33.0 threshold the test
    # was written for, so the de-click mechanics stay tested whatever the default becomes.
    from mastering_lab.learning_simulate import settings_path
    path = settings_path(song['root'])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'spectrum': {'click_ratio_db': 30.0}}), encoding='utf-8')
    prepared, report = _run(song)
    lead = report['stems']['Lead Vocals']
    dec = [a for a in lead['applied'] if a['action'] == 'declick']
    assert len(dec) == 1 and dec[0]['plugin'] == 'none'
    assert [round(a, 2) for a, _ in dec[0]['params']['spans_s']] == list(at)
    shown = [f for f in lead['artifacts']['fixed'] if f['code'] == 'click']
    assert shown and shown[0]['count'] == 5 and len(shown[0]['times']) == 3
    assert not [d for d in lead['dropped'] if d['family'] == 'declick']


def test_finding_past_the_cap_is_not_added(tmp_path, monkeypatch):
    # The shown list holds the strongest 5 rings. A ring that was 6th in the source and moves
    # into the print's top 5 is not something the pre-master added.
    song = _make(tmp_path)
    premaster_dir = str((song['target'] / 'premaster').resolve())

    def ring(hz):
        return {'code': 'resonance', 'severity': 'warn', 'freq_hz': hz, 'times': [[0.0, 4.0]],
                'prominence_db': 13.0, 'fr': 'x', 'en': 'x', 'suggestion': {'fr': 'x', 'en': 'x'}}

    def fake_sweep(path, settings, *, others=None, vocal=False):
        if not vocal:
            return {'findings': [], 'error': None}
        printed = str(Path(path).resolve()).startswith(premaster_dir)
        capped = (settings.get('spectrum') or {}).get('res_max_findings', 5) <= 5
        if printed:
            return {'findings': [ring(1100.0)], 'error': None}
        return {'findings': [] if capped else [ring(1100.0)], 'error': None}

    monkeypatch.setattr(artifact_sweep, 'sweep_stem', fake_sweep)
    prepared, report = _run(song)
    art = report['stems']['Lead Vocals']['artifacts']
    assert art['reverted'] is False and art['added'] == []


def test_standin_high_cut_and_compress_make_no_clicks(tmp_path):
    # R7: a bass-like source (low content, a little broadband bleed) through the stand-in
    # chain 1 kHz high cut + compressor: the print has no clicks.
    from scipy import signal
    from mastering_lab import premaster_render
    n = int(SR * SECONDS)
    t = np.arange(n) / SR
    rng = np.random.default_rng(7)
    sos = signal.butter(2, [30, 300], 'bandpass', fs=SR, output='sos')
    bass = signal.sosfilt(sos, rng.standard_normal(n)) * 0.5 * (0.5 + 0.5 * np.abs(np.sin(2 * np.pi * 1.5 * t)))
    bass = bass + 0.01 * rng.standard_normal(n)
    src = tmp_path / 'Bass.wav'
    sf.write(str(src), np.column_stack([bass, bass]).astype('float32'), SR, subtype='FLOAT')
    base = {'stem': 'Bass', 'role': 'bass', 'plugin': 'x', 'evidence': {}, 'severity': 'info',
            'default': True, 'strength_range': [1, 1], 'why_en': '', 'why_fr': '', 'code': 'c'}
    fixes = [{**base, 'id': 'Bass:high_cut:1', 'action': 'high_cut', 'family': 'cut',
              'plugin': premaster_render.PRO_Q, 'params': {'hz': 1000, 'slope': 24}},
             {**base, 'id': 'Bass:compress:1', 'action': 'compress', 'family': 'dynamics',
              'plugin': premaster_render.PRO_C, 'params': {'threshold_rel_db': 1, 'ratio': 2}}]
    root = tmp_path / 'root'
    root.mkdir()
    res = premaster_render.render_stem(src, tmp_path / 'print.wav', fixes, root=root, runner=fake_runner)
    assert {a['action'] for a in res['applied']} == {'high_cut', 'compress'}
    y, sr = sf.read(res['out'], always_2d=True)
    assert artifact_sweep.find_clicks(y, sr, {'click_max_findings': 1000}) == []


def test_sweep_cut_drop_keeps_the_rule_cut_pass_1_kept(tmp_path, monkeypatch):
    # Review fix 1: the judge drops the `cut` family as a whole. In the sweep pass that may
    # only remove the sweep's own cut, never the rule low cut pass 1 already kept.
    song = _make(tmp_path)
    ultra = {'code': 'ultrasonic', 'severity': 'warn', 'freq_hz': None, 'times': [],
             'prominence_db': -30.0, 'fr': 'x', 'en': 'x', 'suggestion': {'fr': 'x', 'en': 'x'}}

    def fake_sweep(path, settings, *, others=None, vocal=False):
        return {'findings': [dict(ultra)] if vocal else [], 'error': None}

    def judge(before, after, fixes):
        fams = list(dict.fromkeys(f['family'] for f in fixes))
        if any(':sweep_high_cut:' in f['id'] for f in fixes):
            return {'keep': [f for f in fams if f != 'cut'], 'notes': [],
                    'drop': [{'family': 'cut', 'reason_en': 'cut did nothing', 'reason_fr': 'coupe inutile'}]}
        return {'keep': fams, 'drop': [], 'notes': []}

    monkeypatch.setattr(artifact_sweep, 'sweep_stem', fake_sweep)
    monkeypatch.setattr(premaster, 'judge_stem', judge)
    prepared, report = _run(song)
    assert report['mode'] in ('full', 'safe_subset'), report.get('error')
    lead = report['stems']['Lead Vocals']
    ids = [a['id'] for a in lead['applied']]
    assert 'Lead Vocals:low_cut:1' in ids
    assert not any('sweep_high_cut' in i for i in ids)
    assert [d['id'] for d in lead['dropped']] == ['Lead Vocals:sweep_high_cut:1']
    left = [f for f in lead['artifacts']['left'] if f['code'] == 'ultrasonic']
    assert left and left[0]['suggestion'] == {'fr': 'coupe inutile', 'en': 'cut did nothing'}


def test_left_suggestions_end_with_an_action():
    from mastering_lab.premaster import NOT_KEPT, REVERTED
    for text in (REVERTED, NOT_KEPT):
        assert text['en'].endswith(': regenerate that bit in Suno.')
        assert text['fr'].endswith(' : régénère ce passage dans Suno.')


# ---- final-review fix wave (R30, R31) ---------------------------------------------------------
def _tone_file(tmp_path):
    p = tmp_path / 'v.wav'
    t = np.arange(SR * 2) / SR
    sf.write(str(p), (0.1 * np.sin(2 * np.pi * 2400 * t)).astype('float32'), SR)
    return str(p)


def _whistle(hz, at):
    return {'code': 'whistle', 'severity': 'warn', 'freq_hz': hz, 'times': [[at, at + 0.4]],
            'prominence_db': None, 'fr': 'x', 'en': 'x', 'suggestion': {'fr': 'x', 'en': 'x'}}


def test_whistles_at_one_pitch_share_one_notch_band(tmp_path):
    from mastering_lab.premaster_rules import SWEEP_WHISTLE_RANGE_DB, fixes_for_findings
    found = [_whistle(3523.2, 10.0), _whistle(3558.1, 70.0), _whistle(3545.0, 130.0), _whistle(4700.0, 40.0)]
    fixes = fixes_for_findings('V', 'lead_vocal', found, _tone_file(tmp_path))
    bands = [f for f in fixes if f['action'] == 'notch_dynamic']
    assert len(bands) == 2
    first = bands[0]
    assert 3523.2 <= first['params']['hz'] <= 3558.1 and first['evidence']['merged'] == 3
    assert first['evidence']['times'] == [[10.0, 10.4], [70.0, 70.4], [130.0, 130.4]]
    assert all(f['params']['range_db'] == SWEEP_WHISTLE_RANGE_DB for f in bands)
    assert SWEEP_WHISTLE_RANGE_DB == -3                  # R30: measured, <= 3 dB band loss


def test_whistle_and_ring_at_one_pitch_share_the_ring_band(tmp_path):
    from mastering_lab.premaster_rules import SWEEP_NOTCH_RANGE_DB, fixes_for_findings
    ring = {'code': 'resonance', 'freq_hz': 4000.0, 'times': [[0.0, 2.0]]}
    fixes = fixes_for_findings('V', 'lead_vocal', [_whistle(4050.0, 1.0), ring], _tone_file(tmp_path))
    assert len(fixes) == 1
    assert fixes[0]['params']['range_db'] == SWEEP_NOTCH_RANGE_DB and fixes[0]['code'] == 'sweep_resonance'


def test_sweep_eq_bands_stay_within_pro_q_limit(tmp_path):
    from mastering_lab import proq4
    from mastering_lab.premaster_rules import (EQ_MAX_BANDS, SWEEP_MAX_WHISTLE_BANDS, eq_band_count,
                                               fixes_for_findings)
    assert EQ_MAX_BANDS == proq4.MAX_BANDS
    path = _tone_file(tmp_path)
    many = [_whistle(3600.0 * 1.1 ** k, float(k)) for k in range(12)]       # 12 distinct pitches
    fixes = fixes_for_findings('V', 'lead_vocal', many, path)
    assert len(fixes) == SWEEP_MAX_WHISTLE_BANDS
    hum = {'code': 'hum', 'freq_hz': 50.0, 'times': [[0, 2]]}
    cut = {'code': 'rumble', 'freq_hz': None, 'times': []}
    fixes = fixes_for_findings('V', 'lead_vocal', [hum, cut] + many, path, max_bands=3)
    assert eq_band_count(fixes) == 3
    assert [f['action'] for f in fixes] == ['notch', 'notch', 'notch']      # cut and whistles wait
    assert fixes_for_findings('V', 'lead_vocal', many, path, max_bands=0) == []


def test_sweep_never_passes_24_bands_in_a_stem(tmp_path, monkeypatch):
    song = _make(tmp_path)
    many = [_whistle(3600.0 * 1.1 ** k, 0.5 + 0.1 * k) for k in range(12)]
    rings = [{'code': 'resonance', 'severity': 'warn', 'freq_hz': 300.0 * 1.2 ** k, 'times': [[0.0, 4.0]],
              'prominence_db': 13.0, 'fr': 'x', 'en': 'x', 'suggestion': {'fr': 'x', 'en': 'x'}}
             for k in range(22)]

    def fake_sweep(path, settings, *, others=None, vocal=False):   # every finding stays in the print
        return {'findings': [dict(f) for f in rings + many] if vocal else [], 'error': None}

    monkeypatch.setattr(artifact_sweep, 'sweep_stem', fake_sweep)
    seen = []
    real_render_all = premaster.render_all

    def spy(sources, plan, out_dir, **kw):
        seen.extend(plan.values())
        return real_render_all(sources, plan, out_dir, **kw)

    monkeypatch.setattr(premaster, 'render_all', spy)
    prepared, report = _run(song)
    assert 'error' not in report, report.get('error')
    from mastering_lab.premaster_rules import eq_band_count
    assert seen and max(eq_band_count(p) for p in seen) <= 24
    assert any(any(f['id'].startswith('Lead Vocals:sweep_') for f in p) for p in seen)


def test_notched_whistle_revealing_a_weaker_bin_does_not_revert(tmp_path, monkeypatch):
    song = _make(tmp_path)
    premaster_dir = str((song['target'] / 'premaster').resolve())

    def fake_sweep(path, settings, *, others=None, vocal=False):
        if not vocal:
            return {'findings': [], 'error': None}
        if str(Path(path).resolve()).startswith(premaster_dir):
            # 3000 Hz: a pitch the source never whistles at; 4010 Hz at 3.0 s: a pitch it does.
            return {'findings': [_whistle(3000.0, 1.0), _whistle(4010.0, 3.0)], 'error': None}
        return {'findings': [_whistle(4000.0, 1.0)], 'error': None}

    monkeypatch.setattr(artifact_sweep, 'sweep_stem', fake_sweep)
    prepared, report = _run(song)
    assert 'error' not in report, report.get('error')
    lead = report['stems']['Lead Vocals']
    art = lead['artifacts']
    assert art['reverted'] is False and lead.get('untouched') is not True
    assert lead['applied']
    assert [f['freq_hz'] for f in art['added']] == [4010.0]       # reported, but no revert
    assert any(f['freq_hz'] == 4000.0 for f in art['fixed'])


def test_owner_muted_track_is_not_swept_nor_in_the_others(tmp_path, monkeypatch):
    song = _make(tmp_path, gap=(2.0, 0.1))
    drums = next(t for t in song['config']['tracks'] if Path(t['file']).stem == 'Drums')
    drums['mute'] = True
    drums_path = str(Path(drums['file']).resolve())
    swept, summed = [], []
    real_sweep, real_mix = artifact_sweep.sweep_stem, artifact_sweep.mix_others

    def spy_sweep(path, *a, **k):
        swept.append(str(Path(path).resolve()))
        return real_sweep(path, *a, **k)

    def spy_mix(paths, *a, **k):
        summed.extend(str(Path(p).resolve()) for p in paths)
        return real_mix(paths, *a, **k)

    monkeypatch.setattr(artifact_sweep, 'sweep_stem', spy_sweep)
    monkeypatch.setattr(artifact_sweep, 'mix_others', spy_mix)
    prepared, report = _run(song)
    assert 'error' not in report, report.get('error')
    art = report['stems']['Drums']['artifacts']
    assert art['skipped'] == 'muted'
    assert art['left'] == [] and art['fixed'] == [] and art['added'] == []
    assert drums_path not in swept
    assert summed and drums_path not in summed
    assert repair_markers.read_markers(song['root'], song['folder']) == []   # its dropout: no marker
