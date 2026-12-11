import importlib.util
import json
from pathlib import Path

import numpy as np
import soundfile as sf

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'sweep_album.py'


def load():
    spec = importlib.util.spec_from_file_location('sweep_album', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _song(folder, click_at=None):
    folder.mkdir(parents=True)
    rate = 22050
    t = np.arange(3 * rate) / rate
    lead = (0.2 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)
    if click_at is not None:
        lead[int(click_at * rate)] += 0.8
    sf.write(str(folder / '0 Lead Vocals.wav'), np.stack([lead, lead], 1), rate)
    sf.write(str(folder / '1 Other.wav'), np.zeros((3 * rate, 2), np.float32), rate)


def test_inputs_project_json_stems_root_and_song_folder(tmp_path):
    mod = load()
    _song(tmp_path / 'stems' / 'A')
    _song(tmp_path / 'stems' / 'B')
    (tmp_path / 'stems' / 'Zipped').mkdir()
    project = tmp_path / 'album_project.json'
    project.write_text(json.dumps({'tracks': [
        {'title': 'Song A', 'kind': 'stems', 'path': str(tmp_path / 'stems' / 'A')},
        {'title': 'Single', 'kind': 'file', 'path': str(tmp_path / 'x.wav')}]}), encoding='utf-8')
    assert mod.song_folders(project) == [('Song A', tmp_path / 'stems' / 'A')]
    assert [t for t, _ in mod.song_folders(tmp_path / 'stems')] == ['A', 'B', 'Zipped']
    assert mod.song_folders(tmp_path / 'stems' / 'B') == [('B', tmp_path / 'stems' / 'B')]


def test_sweep_counts_a_click_and_skips_silence_without_writing(tmp_path, capsys):
    mod = load()
    _song(tmp_path / 'stems' / 'A', click_at=1.5)
    (tmp_path / 'stems' / 'Zipped').mkdir()
    before = {p: p.stat().st_mtime_ns for p in (tmp_path / 'stems').rglob('*')}
    out = tmp_path / 'r.json'
    assert mod.main([str(tmp_path / 'stems'), '--json', str(out)]) == 0
    report = json.loads(out.read_text(encoding='utf-8'))
    stems = report['songs']['A']['stems']
    assert stems['0 Lead Vocals']['click']['count'] == 1
    assert abs(stems['0 Lead Vocals']['click']['at_s'][0] - 1.5) < 0.01
    assert stems['1 Other'] == {'skipped': 'silent'}
    assert report['songs']['Zipped']['error'].startswith('no WAV stems')
    assert {p: p.stat().st_mtime_ns for p in (tmp_path / 'stems').rglob('*')} == before
    assert 'click 1 [1.5]' in capsys.readouterr().out
