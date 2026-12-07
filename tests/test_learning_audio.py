import shutil
import subprocess

import numpy as np
import pytest
import soundfile as sf

from mastering_lab.learning_audio import file_sha256, file_signature, load_audio, mp3_bitrate_kbps

needs_ffmpeg = pytest.mark.skipif(not (shutil.which('ffmpeg') and shutil.which('ffprobe')),
                                  reason='ffmpeg/ffprobe not on PATH')


def test_wav_mono_becomes_stereo_float32(tmp_path):
    p = tmp_path / 'm.wav'
    sf.write(p, np.full(48000, .1, 'float32'), 48000)
    audio, rate = load_audio(p)
    assert rate == 48000 and audio.shape == (48000, 2) and audio.dtype == np.float32


@needs_ffmpeg
def test_mp3_is_decoded_whole(tmp_path):
    wav = tmp_path / 's.wav'
    t = np.arange(44100 * 100) / 44100
    tone = (0.3 * np.sin(2 * np.pi * 440 * t)).astype('float32')
    sf.write(wav, np.stack([tone, tone], axis=1), 44100)
    mp3 = tmp_path / 's.mp3'
    subprocess.run(['ffmpeg', '-nostdin', '-loglevel', 'error', '-y', '-i', str(wav),
                    '-b:a', '192k', str(mp3)], check=True)
    audio, rate = load_audio(mp3)
    assert abs(len(audio) / rate - 100) < 0.5
    assert mp3_bitrate_kbps(mp3) in range(180, 200)
    assert mp3_bitrate_kbps(wav) is None


def test_unsupported_and_silent_raise(tmp_path):
    with pytest.raises(ValueError):
        load_audio(tmp_path / 'x.ogg')
    silent = tmp_path / 'z.wav'
    sf.write(silent, np.zeros((96000, 2), 'float32'), 48000)
    with pytest.raises(ValueError):
        load_audio(silent)


def test_too_short_raises(tmp_path):
    p = tmp_path / 'short.wav'
    sf.write(p, np.full(1000, .1, 'float32'), 48000)
    with pytest.raises(ValueError):
        load_audio(p)


def test_hash_changes_with_content(tmp_path):
    a, b, c = tmp_path / 'a.bin', tmp_path / 'b.bin', tmp_path / 'c.bin'
    a.write_bytes(b'abc' * 1000)
    b.write_bytes(b'abc' * 1000)
    c.write_bytes(b'abd' + b'abc' * 999)
    assert file_sha256(a) == file_sha256(b) != file_sha256(c)
    assert len(file_sha256(a)) == 64
    assert file_signature(a) == file_signature(a)
    assert file_signature(a) != file_signature(c)
