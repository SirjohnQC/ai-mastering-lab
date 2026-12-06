"""Whole-file audio loading, MP3 bitrate probe and file hashing for the Learning tab."""
import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf

SUPPORTED = {'.wav', '.flac', '.mp3'}
MIN_SECONDS = 1.0
_SILENCE_PEAK = 1e-5


def _decode_mp3(source):
    ffmpeg = shutil.which('ffmpeg')
    if not ffmpeg:
        raise RuntimeError('MP3 decoding needs FFmpeg. Install it and add it to PATH.')
    fd, name = tempfile.mkstemp(prefix='aml-learn-', suffix='.wav')
    os.close(fd)  # Windows: release the handle before ffmpeg writes
    decoded = Path(name)
    try:
        # Same arguments as reference_learning.extract_features, but no -t: whole file.
        args = [ffmpeg, '-nostdin', '-hide_banner', '-loglevel', 'error', '-y',
                '-i', str(source), '-map', '0:a:0', '-vn',
                '-ac', '2', '-c:a', 'pcm_s16le', str(decoded)]
        try:
            result = subprocess.run(args, capture_output=True, text=True, timeout=300, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError('MP3 decoding timed out.') from exc
        if result.returncode != 0 or decoded.stat().st_size == 0:
            raise RuntimeError('FFmpeg could not decode this MP3: ' + (result.stderr or 'unknown error')[-400:])
        data, rate = sf.read(str(decoded), dtype='float32', always_2d=True)
        return data, rate
    finally:
        try:
            decoded.unlink()
        except OSError:
            pass


def load_audio(path):
    """Return (float32 array shaped (frames, 2), sample_rate) for the whole file."""
    source = Path(path)
    suffix = source.suffix.casefold()
    if suffix not in SUPPORTED:
        raise ValueError('Unsupported format: WAV, FLAC or MP3 required.')
    if suffix == '.mp3':
        data, rate = _decode_mp3(source)
    else:
        data, rate = sf.read(str(source), dtype='float32', always_2d=True)
    if data.shape[1] == 1:
        data = np.repeat(data, 2, axis=1)
    elif data.shape[1] > 2:
        data = data[:, :2]
    data = np.ascontiguousarray(data, dtype=np.float32)
    if len(data) < MIN_SECONDS * rate:
        raise ValueError('Audio is shorter than 1 second.')
    if not np.isfinite(data).all() or float(np.max(np.abs(data))) < _SILENCE_PEAK:
        raise ValueError('Audio is silent.')
    return data, int(rate)


def mp3_bitrate_kbps(path):
    """Bitrate in kbps via ffprobe, or None for non-MP3 files / no ffprobe / failure."""
    source = Path(path)
    if source.suffix.casefold() != '.mp3':
        return None
    ffprobe = shutil.which('ffprobe')
    if not ffprobe:
        return None
    for args in (['-select_streams', 'a:0', '-show_entries', 'stream=bit_rate'],
                 ['-show_entries', 'format=bit_rate']):
        try:
            result = subprocess.run([ffprobe, '-v', 'error', *args,
                                     '-of', 'default=noprint_wrappers=1:nokey=1', str(source)],
                                    capture_output=True, text=True, timeout=15, check=False)
            if result.returncode == 0:
                bits = int(float(result.stdout.strip()))
                if bits > 0:
                    return int(round(bits / 1000))
        except (ValueError, OSError, subprocess.TimeoutExpired):
            pass
    return None


def file_sha256(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def file_signature(path):
    """Cheap cache key: hash of resolved path + size + mtime_ns."""
    source = Path(path).resolve()
    stat = source.stat()
    return hashlib.sha256(f'{source}|{stat.st_size}|{stat.st_mtime_ns}'.encode('utf-8')).hexdigest()
