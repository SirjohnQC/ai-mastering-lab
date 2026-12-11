"""Hear a song, and a reference, through the simulated car: one loudness-matched excerpt pair."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

from .learning_audio import file_signature, load_audio
from .learning_simulate import simulate
from .live_ab import LiveAB


def loudest_start(audio: np.ndarray, rate: int, seconds: float) -> int:
    """First sample of the loudest `seconds` window (per-second energy, whole-second steps)."""
    window = max(1, int(round(seconds)))
    total = len(audio) // rate
    if total <= window:
        return 0
    mono = audio[:total * rate].astype(np.float64).mean(axis=1)
    energy = (mono.reshape(total, rate) ** 2).mean(axis=1)
    sums = np.convolve(energy, np.ones(window), mode='valid')
    return int(np.argmax(sums)) * rate


MAX_MATCH_ATTENUATION_DB = 12.0  # never turn either source down by more than this to match the other
SILENCE_FLOOR = -70.0  # below this a source is treated as silent: never match against it


def _loudness(audio: np.ndarray, rate: int) -> float:
    """Integrated LUFS; RMS dBFS when pyloudnorm cannot measure (too short or silent)."""
    try:
        import pyloudnorm as pyln
        value = float(pyln.Meter(rate).integrated_loudness(audio.astype(np.float64)))
        if math.isfinite(value):
            return value
    except Exception:
        pass
    rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2))) if len(audio) else 0.0
    return 20 * math.log10(max(rms, 1e-9))


def _resample(audio: np.ndarray, from_rate: int, to_rate: int) -> np.ndarray:
    if from_rate == to_rate:
        return audio
    g = math.gcd(from_rate, to_rate)
    return resample_poly(audio, to_rate // g, from_rate // g, axis=0).astype(np.float32)


def _cache_key(paths: list, seconds: float, settings: dict, target_lufs: float | None = None) -> str:
    parts = [file_signature(p) if p is not None else 'none' for p in paths]
    parts += [repr(float(seconds)), json.dumps(settings.get('car', settings), sort_keys=True)]
    if target_lufs is not None:  # old keys stay valid for the unmatched pair
        parts.append(f'target={float(target_lufs)!r}')
    return hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()[:24]


def _write(path: Path, audio: np.ndarray, rate: int) -> None:
    tmp = path.with_name(path.name + '.part')
    sf.write(str(tmp), audio, rate, subtype='FLOAT', format='WAV')
    os.replace(tmp, path)


def prepare_car_pair(song_master, reference, settings: dict, cache_dir, *, seconds: float = 60.0,
                     target_lufs: float | None = None) -> dict:
    """Excerpt, car-simulate and loudness-match the song and the reference.

    Returns {'song': wav, 'reference': wav}; with reference=None only {'song': wav}.
    The excerpt is the song's loudest `seconds`; the reference starts at the same relative position.
    Both come out at the song's sample rate and with the same length. With `target_lufs` (the
    pre-master's Before/After level), each excerpt is first gained to that integrated loudness,
    before the car simulation, so the road noise stays relative to the music. The louder one is
    then attenuated to the quieter (after simulation). Cached by file signatures, seconds, car
    settings and the target.
    """
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    key = _cache_key([song_master, reference], seconds, settings, target_lufs)
    out = {'song': cache / f'{key}_song.wav'}
    if reference is not None:
        out['reference'] = cache / f'{key}_reference.wav'
    if all(p.exists() for p in out.values()):
        return out

    song, rate = load_audio(song_master)
    start = loudest_start(song, rate, seconds)
    length = min(len(song) - start, int(round(seconds * rate)))
    excerpt = song[start:start + length]
    ref_excerpt = None
    if reference is not None:
        ref, ref_rate = load_audio(reference)
        ref_len = min(len(ref), int(round(seconds * ref_rate)))
        ref_start = int(len(ref) * start / len(song))
        ref_start = max(0, min(ref_start, len(ref) - ref_len))
        ref_excerpt = _resample(ref[ref_start:ref_start + ref_len], ref_rate, rate)
        length = min(length, len(ref_excerpt))
        excerpt, ref_excerpt = excerpt[:length], ref_excerpt[:length]
    if target_lufs is not None:
        excerpt = _match_level(excerpt, rate, target_lufs)
        if ref_excerpt is not None:
            ref_excerpt = _match_level(ref_excerpt, rate, target_lufs)
    heard = {'song': simulate(excerpt, rate, 'car', settings, noise=True)}
    if ref_excerpt is not None:
        heard['reference'] = simulate(ref_excerpt, rate, 'car', settings, noise=True)
        levels = {name: _loudness(a, rate) for name, a in heard.items()}
        quiet = min(levels.values())
        for name, audio in heard.items():
            if quiet < SILENCE_FLOOR:
                break  # one side is (near) silent: matching would mute the other
            heard[name] = (audio * np.float32(10 ** (-min(levels[name] - quiet, MAX_MATCH_ATTENUATION_DB) / 20))).astype(np.float32)
    for name, audio in heard.items():
        _write(out[name], audio, rate)
    return out


EXCERPT_PEAK_DBFS = -1.0
EXCERPT_LUFS_MIN_S = 0.4  # pyloudnorm needs one 400 ms block; shorter excerpts are matched on RMS


def _excerpt_level(audio: np.ndarray, rate: int) -> float:
    if len(audio) < EXCERPT_LUFS_MIN_S * rate:
        rms = float(np.sqrt(np.mean(audio.astype(np.float64) ** 2))) if len(audio) else 0.0
        return 20 * math.log10(max(rms, 1e-9))
    return _loudness(audio, rate)


def _match_level(audio: np.ndarray, rate: int, target_lufs: float) -> np.ndarray:
    """`audio` gained to `target_lufs` (RMS under 0.4 s); (near) silence is left as it is."""
    level = _excerpt_level(audio, rate)
    if level <= SILENCE_FLOOR:   # never turn (near) silence up to the target
        return audio
    return (audio * np.float32(10 ** ((float(target_lufs) - level) / 20))).astype(np.float32)


def prepare_excerpt(path, at_s: float, cache_dir, *, before_s: float = 1.5, after_s: float = 2.5,
                    target_lufs: float | None = None) -> Path:
    """A cached WAV of `path` from `before_s` before to `after_s` after `at_s` (clipped to the file).

    With `target_lufs`, it is gain-matched to that integrated loudness, measured over the
    excerpt (RMS under 0.4 s); the sample peak never goes above -1 dBFS.
    """
    source = Path(path)
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    parts = [file_signature(source), repr(float(at_s)), repr(float(before_s)), repr(float(after_s)),
             'none' if target_lufs is None else repr(float(target_lufs))]
    out = cache / f"{hashlib.sha256('|'.join(parts).encode('utf-8')).hexdigest()[:24]}_excerpt.wav"
    if out.exists():
        return out
    if source.suffix.casefold() == '.mp3':
        audio, rate = load_audio(source)
        start = max(0, int(round((at_s - before_s) * rate)))
        stop = min(len(audio), int(round((at_s + after_s) * rate)))
        audio = audio[start:stop]
    else:
        info = sf.info(str(source))
        rate = int(info.samplerate)
        start = max(0, int(round((at_s - before_s) * rate)))
        stop = min(int(info.frames), int(round((at_s + after_s) * rate)))
        audio, _ = sf.read(str(source), start=start, stop=max(start, stop), dtype='float32', always_2d=True)
    if not len(audio):
        raise ValueError('The excerpt is empty: the time is past the end of the file.')
    audio = np.ascontiguousarray(audio, dtype=np.float32)
    if target_lufs is not None:
        audio = _match_level(audio, rate, target_lufs)
    peak = float(np.max(np.abs(audio))) if audio.size else 0.0
    ceiling = 10 ** (EXCERPT_PEAK_DBFS / 20)
    if peak > ceiling:
        audio = audio * np.float32(ceiling / peak)
    _write(out, audio.astype(np.float32), rate)
    return out


class CarPlayer:
    """Thin wrapper over LiveAB: flipping song/reference keeps the playback position."""

    def __init__(self, ab=None):
        self.ab = ab if ab is not None else LiveAB()

    def load(self, pair: dict) -> None:
        self.ab.load({name: Path(p) for name, p in pair.items()})

    @property
    def playing(self) -> bool:
        return bool(self.ab.playing)

    @property
    def current(self):
        return self.ab.selected

    def play(self, source: str) -> None:
        self.ab.choose(source)
        self.ab.play()

    def pause(self) -> None:
        self.ab.pause()

    def stop(self) -> None:
        self.ab.stop()

    def close(self) -> None:
        self.ab.stop()
        self.ab.close()
