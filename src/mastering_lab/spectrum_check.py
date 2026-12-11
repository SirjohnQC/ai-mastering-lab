"""Measured spectrum check on a finished master ("weird frequencies").

Scans the whole file in blocks and reports, in plain FR/EN words, DC offset,
sub rumble, mains hum, ringing resonances, a lossy-source cutoff and
ultrasonic content. Thresholds come from the ``spectrum`` settings section
(defaults in ``learning_simulate.DEFAULT_SETTINGS``). No plugin names here.

Memory: the audio is never loaded whole. What grows with the song is the
short-time level grid kept for the resonance and hum checks (float16, bins
up to about 20 kHz: roughly 5 MB per minute at 48 kHz).
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import numpy as np
import soundfile as sf
from numpy.lib.stride_tricks import sliding_window_view
from scipy.ndimage import median_filter
from scipy.signal import butter, get_window, sosfilt

from .learning_simulate import DEFAULT_SETTINGS

MAX_BIN_HZ = 6.0
FRAMES_PER_READ = 64
HUM_BASES = (50.0, 60.0)
HUM_HARMONICS = range(2, 7)        # 2nd to 6th harmonic are checked
HUM_NEIGHBOURS = (3, 10)           # bins either side used as "neighbouring frequencies"
RUMBLE_REF_TOP_HZ = 200.0
RUN_GAP_S = 1.0                    # presence gaps up to this long stay in one run
MANY_BAND_HZ = (2000.0, 8000.0)
MAX_TIMES = 3
LOG_POINTS_PER_OCT = 48
_EPS = 1e-20


# ---------------------------------------------------------------- formatting

def _freq_text(freq_hz: float, lang: str) -> str:
    if freq_hz >= 1000:
        text = f'{freq_hz / 1000:.1f}'
        if text.endswith('.0'):
            text = text[:-2]
        if lang == 'fr':
            text = text.replace('.', ',')
        return f'{text} kHz'
    return f'{round(freq_hz):d} Hz'


def _clock(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    return f'{seconds // 60}:{seconds % 60:02d}'


def _ranges_text(times: list) -> str:
    return ', '.join(f'{_clock(a)}–{_clock(b)}' for a, b in times)


def _finding(code, severity, freq_hz, times, prominence_db, fr, en) -> dict:
    return {'code': code, 'severity': severity,
            'freq_hz': None if freq_hz is None else round(float(freq_hz), 1),
            'times': [[round(float(a), 2), round(float(b), 2)] for a, b in times],
            'prominence_db': None if prominence_db is None else round(float(prominence_db), 1),
            'fr': fr, 'en': en}


# ---------------------------------------------------------------- reading

def _n_fft(rate: int) -> int:
    n = 256
    while rate / n > MAX_BIN_HZ:
        n *= 2
    return n


def _open(path) -> sf.SoundFile:
    try:
        return sf.SoundFile(str(path))
    except (RuntimeError, OSError, ValueError, TypeError) as exc:
        raise ValueError(f'cannot read audio file {path}: {exc}') from exc


def _measure(path, cfg: dict) -> dict:
    """One pass over the file: frame levels, long-term spectrum, DC and rumble energies."""
    with _open(path) as f:
        rate, channels, total = int(f.samplerate), int(f.channels), int(f.frames)
        n_fft = _n_fft(rate)
        hop = n_fft // 2
        if rate <= 0 or total < n_fft:
            raise ValueError(f'audio too short for a spectrum check: {path}')
        bin_hz = rate / n_fft
        n_bins = n_fft // 2 + 1
        keep = min(n_bins, int(math.ceil(max(cfg['res_max_hz'] * 2 ** (1 / 3), 400.0) / bin_hz)) + 16)
        window = get_window('hann', n_fft)
        scale = 2.0 / window.sum() ** 2
        below = float(cfg['rumble_below_hz'])
        sos_sub = np.vstack([butter(8, below, 'lowpass', fs=rate, output='sos'),
                             butter(2, below / 6, 'highpass', fs=rate, output='sos')])
        sos_ref = butter(4, [below, RUMBLE_REF_TOP_HZ], 'bandpass', fs=rate, output='sos')
        zi_sub = np.zeros((sos_sub.shape[0], 2, channels))
        zi_ref = np.zeros((sos_ref.shape[0], 2, channels))
        sums = np.zeros(channels)
        counted = 0
        sub_energy = ref_energy = 0.0
        longterm = np.zeros(n_bins)
        levels, rms = [], []
        offsets = np.arange(n_fft)
        try:
            blocks = f.blocks(blocksize=hop * (FRAMES_PER_READ + 1), overlap=hop,
                              dtype='float64', always_2d=True)
            for j, block in enumerate(blocks):
                new = block if j == 0 else block[hop:]
                sums += new.sum(axis=0)
                counted += len(new)
                sub, zi_sub = sosfilt(sos_sub, new, axis=0, zi=zi_sub)
                ref, zi_ref = sosfilt(sos_ref, new, axis=0, zi=zi_ref)
                sub_energy += float(np.sum(sub ** 2))
                ref_energy += float(np.sum(ref ** 2))
                mono = block.mean(axis=1)
                count = (len(mono) - n_fft) // hop + 1
                if count <= 0:
                    continue
                frames = mono[np.arange(count)[:, None] * hop + offsets]
                rms.append(np.sqrt(np.mean(frames ** 2, axis=1)))
                power = np.abs(np.fft.rfft(frames * window, axis=1)) ** 2 * scale
                longterm += power.sum(axis=0)
                levels.append((10 * np.log10(power[:, :keep] + _EPS)).astype(np.float16))
        except (RuntimeError, OSError) as exc:
            raise ValueError(f'cannot read audio file {path}: {exc}') from exc
    if not levels:
        raise ValueError(f'audio too short for a spectrum check: {path}')
    rms = np.concatenate(rms)
    return {'rate': rate, 'duration_s': total / rate, 'n_fft': n_fft, 'hop': hop,
            'bin_hz': bin_hz, 'levels': np.concatenate(levels),
            'rms_db': 20 * np.log10(rms + 1e-12), 'longterm': longterm / len(rms),
            'dc': sums / max(counted, 1), 'sub_energy': sub_energy, 'ref_energy': ref_energy}


# ---------------------------------------------------------------- helpers

def _frame_times(m: dict, t0: int, t1: int) -> tuple[float, float]:
    rate, hop, n_fft = m['rate'], m['hop'], m['n_fft']
    start = (t0 * hop + (n_fft - hop) / 2) / rate
    end = (t1 * hop + (n_fft + hop) / 2) / rate
    return max(0.0, start), min(m['duration_s'], end)


def _runs(present: np.ndarray, gap_frames: int) -> list[tuple[int, int]]:
    """Index ranges of True values, joining gaps of up to gap_frames frames."""
    idx = np.flatnonzero(present)
    if not len(idx):
        return []
    breaks = np.flatnonzero(np.diff(idx) > gap_frames + 1)
    starts = np.concatenate([[idx[0]], idx[breaks + 1]])
    ends = np.concatenate([idx[breaks], [idx[-1]]])
    return list(zip(starts.tolist(), ends.tolist()))


def _pick_times(m: dict, runs: list[tuple[int, int]]) -> list[list[float]]:
    """At most MAX_TIMES merged time ranges (the longest ones), in time order."""
    spans = sorted(_frame_times(m, a, b) for a, b in runs)
    merged: list[list[float]] = []
    for a, b in spans:
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    longest = sorted(merged, key=lambda r: r[1] - r[0], reverse=True)[:MAX_TIMES]
    return sorted(longest)


def _gap_frames(m: dict) -> int:
    return max(1, int(round(RUN_GAP_S * m['rate'] / m['hop'])))


class _Baseline:
    """Smoothed spectrum: median over +-1/3 octave, on a log-frequency grid."""

    def __init__(self, bin_hz: float, k_lo: int, k_hi: int, n_kept: int):
        f_lo = max(2 * bin_hz, k_lo * bin_hz / 2 ** (2 / 3))
        f_hi = (n_kept - 2) * bin_hz
        n = int(math.log2(f_hi / f_lo) * LOG_POINTS_PER_OCT) + 1
        pos = f_lo * 2 ** (np.arange(n) / LOG_POINTS_PER_OCT) / bin_hz
        self.i0 = np.minimum(np.floor(pos).astype(int), n_kept - 2)
        self.w0 = pos - self.i0
        back = np.log2(np.arange(k_lo, k_hi + 1) * bin_hz / f_lo) * LOG_POINTS_PER_OCT
        back = np.clip(back, 0, n - 1.000001)
        self.j0 = np.floor(back).astype(int)
        self.v0 = back - self.j0
        self.size = 2 * (LOG_POINTS_PER_OCT // 3) + 1

    def __call__(self, levels: np.ndarray) -> np.ndarray:
        on_grid = levels[:, self.i0] * (1 - self.w0) + levels[:, self.i0 + 1] * self.w0
        smooth = median_filter(on_grid, size=(1, self.size), mode='nearest')
        return smooth[:, self.j0] * (1 - self.v0) + smooth[:, self.j0 + 1] * self.v0


def _parabolic(levels_db: np.ndarray, p: int, bin_hz: float) -> float:
    a, b, c = levels_db[p - 1], levels_db[p], levels_db[p + 1]
    denom = a - 2 * b + c
    shift = 0.5 * (a - c) / denom if denom < 0 else 0.0
    return (p + float(np.clip(shift, -0.5, 0.5))) * bin_hz


def _width_oct(mean_db: np.ndarray, p: int, first_bin: int, bin_hz: float) -> float:
    """-6 dB width of the peak at index p, in octaves (crossings interpolated).

    mean_db[0] is FFT bin first_bin."""
    target = mean_db[p] - 6.0

    def crossing(step):
        i = p
        while 0 < i < len(mean_db) - 1 and mean_db[i + step] > target:
            i += step
        nxt = i + step
        if not 0 <= nxt < len(mean_db):
            return None
        frac = (mean_db[i] - target) / max(mean_db[i] - mean_db[nxt], 1e-9)
        return (first_bin + i + step * frac) * bin_hz

    lo, hi = crossing(-1), crossing(1)
    if lo is None or hi is None or lo <= 0:
        return math.inf
    return math.log2(hi / lo)


# ---------------------------------------------------------------- checks

def _check_dc(m: dict, cfg: dict) -> list[dict]:
    if float(np.max(np.abs(m['dc']))) <= cfg['dc_max']:
        return []
    return [_finding('dc_offset', 'warn', None, [], None,
                     'La forme d’onde est décentrée, ce qui gaspille de la marge.',
                     'The waveform is off-centre, which wastes headroom.')]


def _check_rumble(m: dict, cfg: dict) -> list[dict]:
    if m['ref_energy'] <= 0:
        return []
    rel = 10 * math.log10(max(m['sub_energy'], _EPS) / m['ref_energy'])
    if rel <= cfg['rumble_rel_db']:
        return []
    return [_finding('rumble', 'warn', None, [], rel,
                     'Grondement inaudible qui mange du volume.',
                     'Inaudible rumble that eats loudness.')]


def _check_hum(m: dict, cfg: dict, active: np.ndarray) -> tuple[list[dict], list[float]]:
    levels, bin_hz = m['levels'], m['bin_hz']
    n_active = int(active.sum())
    if not n_active:
        return [], []
    quiet_count = max(1, int(math.ceil(cfg['hum_quiet_fraction'] * n_active)))
    active_idx = np.flatnonzero(active)
    quiet = active_idx[np.argsort(m['rms_db'][active_idx], kind='stable')[:quiet_count]]
    near, far = HUM_NEIGHBOURS
    best = None
    for base in HUM_BASES:
        proms = []
        for n in [1, *HUM_HARMONICS]:
            k = int(round(n * base / bin_hz))
            if k + far >= levels.shape[1]:
                break
            peak = levels[:, k - 1:k + 2].astype(np.float32).max(axis=1)
            side = [i for i in range(k - far, k + far + 1) if abs(i - k) >= near and i >= 1]
            ref = np.median(levels[:, side].astype(np.float32), axis=1)
            proms.append(peak - ref)
        if len(proms) < 1 + cfg['hum_min_harmonics']:
            continue
        loud = np.array(proms) >= cfg['hum_prominence_db']
        present = loud[0] & (loud[1:].sum(axis=0) >= cfg['hum_min_harmonics']) & active
        share = present[active_idx].mean()
        quiet_share = present[quiet].mean()
        if share > cfg['hum_presence'] and quiet_share > cfg['hum_presence']:
            if best is None or share > best[1]:
                best = (base, share, present, float(np.median(proms[0][present])))
    if best is None:
        return [], []
    base, _, present, prominence = best
    k = int(round(base / bin_hz))
    power = np.mean(10 ** (levels[present, k - 2:k + 3].astype(np.float64) / 10), axis=0)
    p = int(np.argmax(power[1:4])) + 1
    freq = _parabolic(10 * np.log10(power + _EPS), p, bin_hz) + (k - 2) * bin_hz
    times = _pick_times(m, _runs(present, _gap_frames(m)))
    label = f'{int(base)} Hz'
    finding = _finding('hum', 'warn', freq, times, prominence,
                       f'Ronflement électrique à {label}.', f'Electrical hum at {label}.')
    return [finding], [base * n for n in [1, *HUM_HARMONICS]]


def _resonance_candidates(m: dict, cfg: dict, active: np.ndarray) -> list[dict]:
    levels, bin_hz = m['levels'], m['bin_hz']
    n_kept = levels.shape[1]
    k_lo = max(2, int(math.ceil(cfg['res_min_hz'] / bin_hz)))
    k_hi = min(n_kept - 3, int(math.floor(cfg['res_max_hz'] / bin_hz)))
    if k_hi <= k_lo:
        return []
    baseline = _Baseline(bin_hz, k_lo, k_hi, n_kept)
    threshold = cfg['res_prominence_db']
    masks = []
    for a in range(0, len(levels), 256):
        chunk = levels[a:a + 256].astype(np.float32)
        band = chunk[:, k_lo:k_hi + 1]
        peak = (band >= chunk[:, k_lo - 1:k_hi]) & (band >= chunk[:, k_lo + 1:k_hi + 2])
        masks.append(peak & (band - baseline(chunk) >= threshold))
    mask = np.concatenate(masks)
    present = mask.copy()                 # frequency stable within +-1 bin
    present[:, 1:] |= mask[:, :-1]
    present[:, :-1] |= mask[:, 1:]
    present &= active[:, None]

    frames_per_s = m['rate'] / m['hop']
    min_frames = cfg['res_min_seconds'] * frames_per_s
    gap = _gap_frames(m)
    context_frames = int(round(min_frames))
    seen: set[int] = set()
    found = []
    for c in np.flatnonzero(present.sum(axis=0) >= min_frames * cfg['res_presence']):
        runs = []
        for t0, t1 in _runs(present[:, c], gap):
            # Presence is counted against the run plus res_min_seconds of music
            # either side, so a note held a little over 2 s does not count as
            # stationary, while a tone ringing through a whole section does.
            context = slice(max(0, t0 - context_frames), t1 + context_frames + 1)
            share = present[t0:t1 + 1, c].sum() / max(1, active[context].sum())
            if (t1 - t0 + 1) / frames_per_s > cfg['res_min_seconds'] and share >= cfg['res_presence']:
                runs.append((t0, t1))
        if not runs:
            continue
        in_runs = np.zeros(len(levels), dtype=bool)
        for t0, t1 in runs:
            in_runs[t0:t1 + 1] = True
        frames = np.flatnonzero(in_runs & present[:, c])
        k = k_lo + int(c)
        reach = max(8, int(math.ceil(k * (2 ** (1 / 6) - 1))) + 3)   # the 1/3-octave band around k
        a, b = max(1, k - reach), min(n_kept - 1, k + reach)
        sub = levels[frames, a:b + 1].astype(np.float32)
        mean_db = 10 * np.log10(np.mean(10 ** (sub / 10), axis=0) + _EPS)
        p = k - a - 1 + int(np.argmax(mean_db[k - a - 1:k - a + 2]))
        peak_bin = a + p
        if peak_bin in seen or not k_lo <= peak_bin <= k_hi:
            continue
        seen.add(peak_bin)
        if _width_oct(mean_db, p, a, bin_hz) > cfg['res_max_width_oct']:
            continue
        # Stationary: the peak's level varies less than half as much as its 1/3-octave band.
        half_band = max(6, int(math.ceil(peak_bin * (2 ** (1 / 6) - 1))))
        side = [i - a for i in range(peak_bin - half_band, peak_bin + half_band + 1)
                if abs(i - peak_bin) >= 3 and a <= i <= b]
        stds = sub.std(axis=0)
        if not side or stds[p] >= 0.5 * float(np.median(stds[side])):
            continue
        chunk = levels[frames].astype(np.float32)
        prominence = float(np.median(chunk[:, peak_bin] - baseline(chunk)[:, peak_bin - k_lo]))
        found.append({'bin': peak_bin, 'freq': _parabolic(mean_db, p, bin_hz) + a * bin_hz,
                      'prominence': prominence, 'runs': runs})
    return found


def _check_resonances(m: dict, cfg: dict, active: np.ndarray, hum_freqs: list[float]) -> list[dict]:
    bin_hz = m['bin_hz']
    hum_bins = [int(round(f / bin_hz)) for f in hum_freqs]
    kept: list[dict] = []
    for cand in sorted(_resonance_candidates(m, cfg, active), key=lambda r: -r['prominence']):
        if any(abs(cand['bin'] - h) <= 1 for h in hum_bins):
            continue
        if any(abs(cand['bin'] - k['bin']) <= 2 for k in kept):
            continue
        kept.append(cand)
    out = []
    lo, hi = MANY_BAND_HZ
    grouped = [r for r in kept if lo <= r['freq'] <= hi]
    if len(grouped) > cfg['res_many_count']:
        kept = [r for r in kept if r not in grouped]
        runs = [run for r in grouped for run in r['runs']]
        times = _pick_times(m, runs)
        count = len(grouped)
        out.append(_finding(
            'many_resonances', 'warn', None, times, max(r['prominence'] for r in grouped),
            f'Plusieurs fréquences résonnent entre 2 et 8 kHz ({count} pics, {_ranges_text(times)}).',
            f'Several tones ring between 2 and 8 kHz ({count} peaks, {_ranges_text(times)}).'))
    for r in kept[:int(cfg['res_max_findings'])]:
        times = _pick_times(m, r['runs'])
        ranges = _ranges_text(times)
        out.append(_finding(
            'resonance', 'warn', r['freq'], times, r['prominence'],
            f'Une fréquence résonne à {_freq_text(r["freq"], "fr")} ({ranges}).',
            f'A tone rings at {_freq_text(r["freq"], "en")} ({ranges}).'))
    return out


def _check_cutoff(m: dict, cfg: dict) -> list[dict]:
    bin_hz = m['bin_hz']
    spectrum = 10 * np.log10(m['longterm'] + _EPS)
    w = max(2, int(round(cfg['cutoff_width_hz'] / bin_hz)))
    q = max(1, w // 4)                  # short median windows at f and at f + width
    k_lo = max(int(math.ceil(cfg['cutoff_min_hz'] / bin_hz)), q)
    k_hi = min(int(math.floor(cfg['cutoff_max_hz'] / bin_hz)), len(spectrum) - 1 - w)
    if k_hi < k_lo:
        return []
    medians = np.median(sliding_window_view(spectrum, q + 1), axis=1)  # medians[i] = median of [i, i+q]
    ks = np.arange(k_lo, k_hi + 1)
    drops = medians[ks - q] - medians[ks + w - q]   # level at f minus level at f + width
    hits = np.flatnonzero(drops > cfg['cutoff_drop_db'])
    if not len(hits):
        return []
    # The highest drop, taken from where it starts: past a brick wall the
    # window leakage keeps falling, and that tail is not the cutoff.
    last = start = int(hits[-1])
    while start > 0 and drops[start - 1] > cfg['cutoff_drop_db']:
        start -= 1
    k0 = int(ks[start])
    before = medians[k0 - q]
    region = spectrum[k0 - q:int(ks[last]) + w + 1]
    freq = (k0 - q + int(np.argmax(region < before - cfg['cutoff_drop_db'] / 2))) * bin_hz
    drop = float(drops[start:last + 1].max())
    return [_finding(
        'lossy_cutoff', 'note', freq, [], drop,
        f'Les aigus s’arrêtent à {_freq_text(freq, "fr")} : une source était un MP3 '
        '(courant avec les exports Suno). Pas un problème pour la sortie ; '
        'un EQ d’air ne peut pas les ramener.',
        f'Top end stops at {_freq_text(freq, "en")}: a source was an MP3 '
        '(common with Suno exports). Not a release problem; air EQ can’t bring it back.')]


def _check_ultrasonic(m: dict, cfg: dict) -> list[dict]:
    rate = m['rate']
    if rate < 44100 or rate / 2 <= cfg['ultrasonic_hz']:
        return []
    freqs = np.arange(len(m['longterm'])) * m['bin_hz']
    total = float(m['longterm'][1:].sum())
    high = float(m['longterm'][freqs > cfg['ultrasonic_hz']].sum())
    if total <= 0 or high <= 0:
        return []
    rel = 10 * math.log10(high / total)
    if rel <= cfg['ultrasonic_rel_db']:
        return []
    return [_finding('ultrasonic', 'warn', None, [], rel,
                     'Bruit aigu inaudible qui peut créer du repliement (aliasing).',
                     'Inaudible high noise that may alias.')]


# ---------------------------------------------------------------- entry points

def scan_spectrum(path: str | Path, spectrum: dict, *, keep_click_events: bool = False) -> dict:
    """Findings for one master WAV. Raises ValueError for unreadable or too-short audio.
    keep_click_events adds 'click_events' (every click, strongest first) for the sweep."""
    cfg = {**DEFAULT_SETTINGS['spectrum'], **(spectrum or {})}
    m = _measure(path, cfg)
    active = m['rms_db'] > cfg['active_floor_dbfs']
    findings = _check_dc(m, cfg) + _check_rumble(m, cfg)
    events = []
    if active.any():
        hum, hum_freqs = _check_hum(m, cfg, active)
        findings += hum + _check_resonances(m, cfg, active, hum_freqs)
        findings += _check_cutoff(m, cfg) + _check_ultrasonic(m, cfg)
        from .artifact_sweep import click_events, click_finding  # lazy: it imports this module
        data, rate = sf.read(str(path), dtype='float32', always_2d=True)
        events = click_events(data, rate, cfg)
        findings += click_finding(events, cfg['click_max_findings'])
    out = {'sample_rate': m['rate'], 'duration_s': round(m['duration_s'], 3), 'findings': findings}
    if keep_click_events:
        out['click_events'] = events
    return out


def format_finding(f: dict) -> str:
    """`severity code freq times prominence`, one line, for the CLI."""
    freq = '-' if f['freq_hz'] is None else f'{f["freq_hz"]:.1f}Hz'
    times = ','.join(f'{a:.1f}-{b:.1f}s' for a, b in f['times']) or '-'
    prom = '-' if f['prominence_db'] is None else f'{f["prominence_db"]:+.1f}dB'
    return f'{f["severity"]} {f["code"]} {freq} {times} {prom}'


def main(argv: list[str] | None = None) -> int:
    paths = sys.argv[1:] if argv is None else argv
    if not paths:
        print('usage: python -m mastering_lab.spectrum_check <wav> [...]')
        return 2
    status = 0
    for path in paths:
        print(path)
        try:
            result = scan_spectrum(path, DEFAULT_SETTINGS['spectrum'])
        except ValueError as exc:
            print(f'  error {exc}')
            status = 1
            continue
        for f in result['findings']:
            print('  ' + format_finding(f))
        if not result['findings']:
            print('  clean')
    return status


if __name__ == '__main__':
    raise SystemExit(main())
