"""The LEARNING "Hidden artifacts" row: what the stem sweep and the master check left, and the excerpts."""
import math

import numpy as np
import soundfile as sf

from mastering_lab.learning_player import prepare_excerpt
from mastering_lab.release_report import hidden_artifacts, premaster_done


def finding(code='click', at=10.0, prom=20.0, severity='warn', suggestion=True):
    f = {'code': code, 'severity': severity, 'freq_hz': None, 'times': [[at, at + 0.01]],
         'prominence_db': prom, 'fr': f'Un {code} à {at:g}.', 'en': f'A {code} at {at:g}.'}
    if suggestion:
        f['suggestion'] = {'fr': 'Régénère ce passage dans Suno.', 'en': 'Regenerate that bit in Suno.'}
    return f


def art(fixed=(), left=(), added=(), reverted=False, skipped=None, error=None):
    return {'fixed': list(fixed), 'left': list(left), 'added': list(added), 'reverted': reverted,
            'skipped': skipped, 'error': error}


def result_for(tmp_path, stems, mode='full', checked=True):
    folder = tmp_path / 'stems'
    folder.mkdir(exist_ok=True)
    for name in stems:
        (folder / f'{name}.wav').write_bytes(b'')
    report = {'enabled': True, 'mode': mode, 'notes': [],
              'stems': {n: {'role': 'other', 'applied': [], 'artifacts': a} for n, a in stems.items()}}
    if checked:
        report['artifacts_checked'] = True
    return {'file': str(tmp_path / 'master.wav'), 'album_source': str(folder), 'album_premaster': report}


def test_hidden_artifacts_clean(tmp_path):
    result = result_for(tmp_path, {'Drums': art(), 'Bass': art(), 'Pad': art(skipped='silent')})
    out = hidden_artifacts(result, [])
    assert out['state'] == 'clean'
    assert out['checked'] == 3          # two swept stems plus the master; the silent one is not counted
    assert out['lines'] == [] and out['more'] == 0 and out['reason'] is None


def test_hidden_artifacts_fixed_list_and_reverted_stem(tmp_path):
    result = result_for(tmp_path, {
        'Guitar': art(fixed=[finding('resonance', 3.0)]),
        'Drums': art(added=[finding('click', 5.0)], reverted=True)})
    result['album_premaster']['stems']['Drums']['reason'] = 'the pre-master added click at 0:05; internal'
    out = hidden_artifacts(result, [])
    assert out['state'] == 'clean'
    en = ' '.join(e for _, e in out['fixed'])
    fr = ' '.join(f for f, _ in out['fixed'])
    assert 'Guitar: A resonance at 3' in en
    assert 'Drums: A click at 5' in en and 'pre-master put back to the original' in en
    assert 'pré-master retiré, original gardé' in fr
    assert 'internal' not in en             # the English-only internal reason is never shown


def test_hidden_artifacts_left_lines_capped(tmp_path):
    stems = {name: art(left=[finding('click', at=10.0 * i + k, prom=10.0 + k) for i in range(4)])
             for k, name in enumerate(('Lead', 'Bass', 'Keys'))}
    result = result_for(tmp_path, stems)
    out = hidden_artifacts(result, [])
    assert out['state'] == 'left'
    assert len(out['lines']) == 8 and out['more'] == 4
    proms = [l['stem'] for l in out['lines']]
    assert proms[:4] == ['Keys'] * 4         # strongest first
    first = out['lines'][0]
    assert first['code'] == 'click' and first['at_s'] == 2.0
    assert first['path'] == str(tmp_path / 'stems' / 'Keys.wav')   # untouched or no print stored: the source
    assert first['en'] == 'Keys: A click at 2. Regenerate that bit in Suno.'
    assert first['fr'] == 'Keys : Un click à 2. Régénère ce passage dans Suno.'


def test_hidden_artifacts_five_per_stem_and_master_lines(tmp_path):
    result = result_for(tmp_path, {'Lead': art(left=[finding('click', at=float(i)) for i in range(7)])})
    master = [finding('click', at=30.0, prom=50.0),
              {'code': 'hum', 'severity': 'warn', 'times': [], 'fr': 'x', 'en': 'y'}]
    out = hidden_artifacts(result, master)
    assert len(out['lines']) == 6 and out['more'] == 2
    assert [l['stem'] for l in out['lines']] == ['Lead'] * 5 + [None]   # stems first, then the master
    m = out['lines'][-1]
    assert m['stem'] is None and m['path'] == str(tmp_path / 'master.wav') and m['at_s'] == 30.0
    assert m['en'].startswith('Master: A click at 30.')
    assert sum(1 for l in out['lines'] if l['stem'] is None) == 1   # only clicks come from the master


def test_hidden_artifacts_v032_report_not_checked(tmp_path):
    result = result_for(tmp_path, {'Lead': art()}, checked=False)
    for stem in result['album_premaster']['stems'].values():
        stem.pop('artifacts')
    out = hidden_artifacts(result, [])
    assert out['state'] == 'not_checked'
    assert out['reason'] == ('produis à nouveau pour vérifier les stems', 'produce again to check the stems')
    assert out['checked'] == 1
    for report in ({'enabled': True, 'mode': 'none', 'error': 'boom'}, {'enabled': True, 'mode': 'cancelled'}):
        out = hidden_artifacts({'album_premaster': report}, [])
        assert out['state'] == 'not_checked' and out['reason'][1] == 'produce again to check the stems'


def test_hidden_artifacts_stem_error_line(tmp_path):
    result = result_for(tmp_path, {'Lead': art(left=[finding()], error='ValueError: unreadable'),
                                   'Bass': art()})
    out = hidden_artifacts(result, [])
    assert out['state'] == 'left'
    assert out['checked'] == 2           # Bass and the master; Lead was not checked
    assert len(out['lines']) == 1        # the error wins over its left findings
    line = out['lines'][0]
    assert line['code'] == 'not_checked' and line['stem'] == 'Lead' and line['path'] is None
    assert 'ValueError: unreadable' in line['en'] and 'Produce again' in line['en']
    assert 'Produis à nouveau' in line['fr']


def test_premaster_done_explains_not_kept():
    judged = {'enabled': True, 'mode': 'none', 'stems': {},
              'mix_judge': {'full': {'ok': False, 'reasons': ['peak rose 3.5 dB'],
                                     'reasons_fr': ['la crête a monté de 3.5 dB']}}}
    en = [e for _, e in premaster_done(judged)]
    assert any(e.startswith('AI pre-master not kept: ') and 'peak rose 3.5 dB' in e for e in en)
    nothing = {'enabled': True, 'mode': 'none', 'stems': {}, 'mix_judge': {}}
    items = premaster_done(nothing)
    assert items == [("Pré-master IA non gardé : aucun stem n'avait de correction à garder ; "
                      'la chanson a été produite sans lui.',
                      'AI pre-master not kept: no stem had a fix to keep; the song was produced without it.')]


def _loudness(x, rate):
    import pyloudnorm as pyln
    return pyln.Meter(rate).integrated_loudness(x.astype(np.float64))


def test_prepare_excerpt_level_matched(tmp_path):
    rate = 44100
    t = np.arange(rate * 12) / rate
    x = (0.05 * np.sin(2 * math.pi * 440 * t)).astype(np.float32)
    src = tmp_path / 'stem.wav'
    sf.write(str(src), np.stack([x, x], axis=1), rate)
    out = prepare_excerpt(src, 6.0, tmp_path / 'cache', target_lufs=-20.0)
    y, r = sf.read(str(out), always_2d=True)
    assert r == rate and abs(len(y) / rate - 4.0) < 1e-3
    assert abs(_loudness(y, rate) - (-20.0)) < 0.5
    assert prepare_excerpt(src, 6.0, tmp_path / 'cache', target_lufs=-20.0) == out   # cached
    loud = prepare_excerpt(src, 0.5, tmp_path / 'cache', target_lufs=0.0)          # capped at -1 dBFS
    z, _ = sf.read(str(loud), always_2d=True)
    assert len(z) == int(round(3.0 * rate))   # clipped at the file start
    assert 20 * math.log10(np.abs(z).max()) <= -1.0 + 1e-3


def test_hidden_artifacts_uses_the_stored_print_path(tmp_path):
    result = result_for(tmp_path, {'Lead': art(left=[finding()]), 'Bass': art(left=[finding(at=3.0)])})
    result['album_premaster']['stems']['Lead']['out'] = str(tmp_path / 'premaster' / 'stem-0-abc.wav')
    out = hidden_artifacts(result, [])
    paths = {l['stem']: l['path'] for l in out['lines']}
    assert paths['Lead'] == str(tmp_path / 'premaster' / 'stem-0-abc.wav')
    assert paths['Bass'] == str(tmp_path / 'stems' / 'Bass.wav')     # an older report: the source


def test_hidden_artifacts_premaster_off_says_turn_it_on():
    off = ('le pré-master IA est désactivé pour cet album : active-le dans ALBUM, puis produis à nouveau',
           'the AI pre-master is off for this album: turn it on in ALBUM, then produce again')
    for report in ({'enabled': False}, {}, None):
        out = hidden_artifacts({'album_premaster': report}, [])
        assert out['state'] == 'not_checked' and out['reason'] == off


def test_hidden_artifacts_eight_stem_lines_push_the_master_into_more(tmp_path):
    stems = {'Lead': art(left=[finding('click', at=float(i), prom=10.0) for i in range(5)]),
             'Bass': art(left=[finding('click', at=float(i), prom=5.0) for i in range(3)])}
    result = result_for(tmp_path, stems)
    out = hidden_artifacts(result, [finding('click', at=30.0, prom=60.0)])   # louder, but the master comes last
    assert len(out['lines']) == 8 and out['more'] == 1
    assert all(l['stem'] is not None for l in out['lines'])
    assert [l['stem'] for l in out['lines']] == ['Lead'] * 5 + ['Bass'] * 3


def test_hidden_artifacts_error_lines_come_first(tmp_path):
    result = result_for(tmp_path, {'Lead': art(left=[finding(prom=90.0)]), 'Bass': art(error='boom')})
    out = hidden_artifacts(result, [finding(at=30.0, prom=99.0)])
    assert [l['code'] for l in out['lines']] == ['not_checked', 'click', 'click']
    assert [l['stem'] for l in out['lines']] == ['Bass', 'Lead', None]
