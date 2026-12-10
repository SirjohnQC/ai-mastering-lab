"""De-click stand-in, its render slot and its judge check (v0.33.0 task 3)."""
import numpy as np
import soundfile as sf

from mastering_lab import artifact_sweep, learning_simulate, premaster_render as pr
from mastering_lab import premaster_standins as st
from mastering_lab.premaster_judge import judge_stem

SR = 48000
CFG = {**learning_simulate.DEFAULT_SETTINGS['spectrum']}
SPAN = [1.0, 1.002]


def _clicky(seed=1, n=SR * 2):
    rng = np.random.default_rng(seed)
    t = np.arange(n) / SR
    s = 0.2 * np.sin(2 * np.pi * 440 * t) + 0.002 * rng.standard_normal(n)
    x = np.stack([s, s], axis=1)
    i0, i1 = int(SPAN[0] * SR), int(SPAN[1] * SR)
    x[i0:i1] += 0.6
    return x


def _rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(x ** 2)))


def test_declick_removes_click_and_keeps_level():
    x = _clicky()
    assert artifact_sweep.find_clicks(x, SR, CFG)
    y = st.declick(x, SR, [SPAN])
    assert y.shape == x.shape
    assert artifact_sweep.find_clicks(y, SR, CFG) == []
    assert abs(_rms_db(y) - _rms_db(x)) < 0.1


def test_declick_leaves_long_span():
    x = _clicky()
    assert np.array_equal(st.declick(x, SR, [[1.0, 1.010]]), x)


def test_render_stem_declick_standin(tmp_path):
    src = tmp_path / 'S.wav'
    sf.write(str(src), _clicky(), SR, subtype='FLOAT')
    f = {'id': 'S:declick:1', 'stem': 'S', 'role': 'guitar', 'action': 'declick', 'family': 'declick',
         'plugin': 'none', 'params': {'spans_s': [SPAN]}}

    def runner(*a, **k):
        raise AssertionError('runner must not be used')

    res = pr.render_stem(src, tmp_path / 'out.wav', [f], root=tmp_path, runner=runner,
                         host='C:/fake/host.exe', calibration={})
    assert res['failed'] == []
    assert [(a['id'], a['plugin'], a['real']) for a in res['applied']] == [('S:declick:1', 'none', False)]
    y, _ = sf.read(res['out'], always_2d=True)
    assert artifact_sweep.find_clicks(y, SR, CFG) == []


def _measure(rms):
    return {'peak_dbfs': -6.0, 'rms_dbfs': rms, 'bands_rel': {}, 'resonances': []}


FIX = {'id': 'S:declick:1', 'action': 'declick', 'family': 'declick', 'params': {'spans_s': [SPAN]}}


def test_judge_keeps_working_declick():
    res = judge_stem(_measure(-20.0), {**_measure(-20.02), 'clicks': []}, [FIX])
    assert res['keep'] == ['declick'] and res['drop'] == []


def test_judge_drops_declick_when_click_remains():
    after = {**_measure(-20.0), 'clicks': [{'code': 'click', 'times': [[1.001, 1.0015]], 'count': 1}]}
    res = judge_stem(_measure(-20.0), after, [FIX])
    assert res['keep'] == []
    assert res['drop'][0]['family'] == 'declick'
    assert 'still there' in res['drop'][0]['reason_en']
    assert 'toujours là' in res['drop'][0]['reason_fr']


def test_judge_drops_declick_when_level_moves():
    res = judge_stem(_measure(-20.0), {**_measure(-19.8), 'clicks': []}, [FIX])
    assert res['keep'] == [] and 'level' in res['drop'][0]['reason_en']
