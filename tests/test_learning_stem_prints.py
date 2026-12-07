import shutil
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from mastering_lab.album_stem_pipeline import master_stem_folder, can_reuse_master, PIPELINE_ID


def _make_stems(folder, names):
    folder.mkdir(parents=True)
    t = np.arange(24000) / 48000
    for name, hz in names:
        sf.write(folder / (name + '.wav'), 0.4 * np.sin(2 * np.pi * hz * t), 48000)


def _copy_master(source, outdir, *, stop=None):
    outdir.mkdir(parents=True, exist_ok=True)
    out = outdir / 'master.wav'
    shutil.copyfile(source, out)
    return {'status': 'qc_pass', 'file': str(out)}


def _fixed_configs(config):
    mixes = {}
    for i, name in enumerate(('balanced', 'vocal-focus', 'punchy')):
        copy = {**config, 'tracks': [dict(t) for t in config['tracks']]}
        for t in copy['tracks']:
            t['gain_db'] = float(i)  # different safety gain per variant
        mixes[name] = copy
    return mixes, {'mode': 'fallback'}


def _run(tmp_path, names):
    folder = tmp_path / 'song'
    _make_stems(folder, names)
    return master_stem_folder(folder, tmp_path / 'out', master_fn=_copy_master,
                              ai_decider=_fixed_configs, selection_fn=lambda c: ('punchy', {}))


def test_prints_sum_to_selected_premix(tmp_path):
    r = _run(tmp_path, [('lead_vocal', 260), ('guitar', 440), ('drums', 90)])
    v, _ = sf.read(r['album_vocal_print'])
    rest, _ = sf.read(r['album_rest_print'])
    mix, _ = sf.read(r['album_premix'])
    assert r['album_vocal_status'] == 'ok'
    assert v.shape == rest.shape == mix.shape
    assert np.max(np.abs(v)) > 0.01 and np.max(np.abs(rest)) > 0.01
    assert np.max(np.abs(v + rest - mix)) < 1e-3


def test_no_vocal_stem_status(tmp_path):
    r = _run(tmp_path, [('guitar', 440), ('drums', 90)])
    assert r['album_vocal_status'] == 'no_vocal_stem'
    assert r['album_vocal_print'] is None and r['album_rest_print'] is None


def test_all_vocal_status(tmp_path):
    r = _run(tmp_path, [('lead_vocal', 260), ('backing_vocal', 330)])
    assert r['album_vocal_status'] == 'all_vocal'
    assert r['album_rest_print'] is None
    v, _ = sf.read(r['album_vocal_print'])
    mix, _ = sf.read(r['album_premix'])
    assert np.max(np.abs(v - mix)) < 1e-3


def test_old_result_is_not_reused(tmp_path):
    r = _run(tmp_path, [('lead_vocal', 260), ('guitar', 440)])
    row = {'kind': 'stems', 'path': str(tmp_path / 'song'), 'status': 'qc_pass', 'result': r}
    assert r['album_pipeline'] == PIPELINE_ID
    assert can_reuse_master(row)
    old = {**r}
    del old['album_vocal_status']
    assert not can_reuse_master({**row, 'result': old})
    Path(r['album_rest_print']).unlink()
    assert not can_reuse_master(row)


def test_print_failure_does_not_abort_master(tmp_path):
    from mastering_lab.stem_mixer import render_mix
    folder = tmp_path / 'song'
    _make_stems(folder, [('lead_vocal', 260), ('guitar', 440)])
    messages = []

    def picky(f, config, out, **kw):
        if any(t.get('mute') for t in config['tracks']):
            raise RuntimeError('print boom')
        return render_mix(f, config, out, **kw)

    r = master_stem_folder(folder, tmp_path / 'out', render_mix_fn=picky, master_fn=_copy_master,
                           ai_decider=_fixed_configs, selection_fn=lambda c: ('balanced', {}),
                           progress=messages.append)
    assert r['status'] == 'qc_pass'
    assert r['album_vocal_print'] is None and r['album_rest_print'] is None
    assert r['album_vocal_status'] == 'print_failed'
    assert any('impossible' in m for m in messages)
