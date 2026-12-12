import sys
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from mastering_lab.album_ending import finish_ending  # noqa: E402

SR = 48000


def _tone(path, seconds, tail_silence=0.0, subtype='PCM_24'):
    t = np.arange(int(seconds * SR)) / SR
    tone = 0.5 * np.sin(2 * np.pi * 440 * t)
    data = np.concatenate([tone, np.zeros(int(tail_silence * SR))])
    sf.write(path, np.column_stack([data, data]), SR, subtype=subtype)
    return path


def test_abrupt_end_gets_fade_and_two_seconds_of_silence(tmp_path):
    src = _tone(tmp_path / 'in.wav', 10.0)
    out = tmp_path / 'out.wav'
    finish_ending(src, out)
    data, sr = sf.read(out)
    info = sf.info(out)
    assert sr == SR and info.subtype == 'PCM_24' and info.channels == 2
    assert len(data) == int(12.0 * SR)                       # 10 s song + 2 s silence
    assert np.max(np.abs(data[-2 * SR:])) == 0.0             # true digital silence
    last = np.max(np.abs(data[int(9.9 * SR):10 * SR]))       # end of the fade
    assert last < 0.01
    body = np.max(np.abs(data[: 6 * SR]))                    # before the fade: untouched
    assert abs(body - 0.5) < 0.001
    mid = np.max(np.abs(data[int(8.4 * SR):int(8.6 * SR)]))  # halfway through a 3 s fade
    assert 0.15 < mid < 0.35


def test_never_louder_than_the_master(tmp_path):
    src = _tone(tmp_path / 'in.wav', 5.0)
    out = tmp_path / 'out.wav'
    finish_ending(src, out)
    assert np.max(np.abs(sf.read(out)[0])) <= np.max(np.abs(sf.read(src)[0])) + 1e-6


def test_long_existing_silence_is_cut_to_two_seconds(tmp_path):
    src = _tone(tmp_path / 'in.wav', 6.0, tail_silence=9.0)
    out = tmp_path / 'out.wav'
    finish_ending(src, out)
    data, _ = sf.read(out)
    assert abs(len(data) / SR - 8.0) < 0.01


def test_song_shorter_than_the_fade_still_works(tmp_path):
    src = _tone(tmp_path / 'in.wav', 1.0, subtype='PCM_16')
    out = tmp_path / 'out.wav'
    finish_ending(src, out)
    data, _ = sf.read(out)
    assert sf.info(out).subtype == 'PCM_16'
    assert len(data) == 3 * SR and np.max(np.abs(data[-2 * SR:])) == 0.0


def test_lengths_can_be_changed(tmp_path):
    src = _tone(tmp_path / 'in.wav', 6.0)
    out = tmp_path / 'out.wav'
    finish_ending(src, out, fade_s=0.0, silence_s=1.0)
    data, _ = sf.read(out)
    assert len(data) == 7 * SR
    assert np.max(np.abs(data[int(5.9 * SR):6 * SR])) > 0.4   # no fade
