"""Short-event detectors (clicks, dropouts, whistles) and the per-stem artifact sweep."""
from __future__ import annotations

import copy

import numpy as np
import soundfile as sf
from scipy.ndimage import median_filter
from scipy.signal import butter, sosfiltfilt

from .learning_simulate import DEFAULT_SETTINGS
from .premaster_judge import RING_TOLERANCE
from .spectrum_check import _clock, _finding, _freq_text, _ranges_text, scan_spectrum

TIME_TOLERANCE_S = 0.05
DECIMATE = 4
LEVEL_EPS = 1e-9
MEDIAN_FLOOR = 1e-5                # |diff| floor so digital silence never reads as a click
TAIL_MAX_DB = 10.0                 # 3-10 ms after a click the level must be back near the background
TAIL_FROM_MS, TAIL_TO_MS = 3.0, 10.0
TAIL_MIN_MS = 5.0                  # less audio than this after a click: dropped, not judged
ACTIVE_RANGE_DB = 40.0
OTHERS_ACTIVE_DBFS = -60.0         # other stems must be audible for a dropout to count
EDGE_ENV_MS = 10.0                 # peak envelope for the fall into a gap (flat down to ~20 Hz)
EDGE_LOOK_MS = 100.0               # how far before a gap its "before" level is read

SUGGESTIONS = {
    'click': ('Régénère ce passage dans Suno, ou laisse l\'IA l\'enlever (anti-clic).',
              'The AI removes it (de-click), or regenerate that bit in Suno.'),
    'dropout': ('Régénère ce passage dans Suno.', 'Regenerate that bit in Suno.'),
    'whistle': ('L\'IA atténue ce sifflement de voix.', 'The AI softens that vocal whistle.'),
    'resonance': ('L\'IA creuse cette résonance.', 'The AI notches that resonance.'),
    'hum': ('L\'IA retire ce ronflement.', 'The AI removes that hum.'),
    'dc_offset': ('L\'IA retire le décalage continu.', 'The AI removes the DC offset.'),
    'rumble': ('L\'IA coupe ce grondement grave.', 'The AI cuts that low rumble.'),
    'ultrasonic': ('L\'IA filtre ce bruit inaudible.', 'The AI filters that inaudible noise.'),
}
DEFAULT_SUGGESTION = ('L\'IA s\'en occupe.', 'The AI handles it.')


# ---------------------------------------------------------------- helpers

def _cfg(cfg: dict | None) -> dict:
    return {**DEFAULT_SETTINGS['spectrum'], **(cfg or {})}


def _at_text(times: list) -> str:
    if all(b - a < 1.0 for a, b in times):
        return ', '.join(_clock(a) for a, _ in times)
    return _ranges_text(times)


def _runs(mask: np.ndarray, gap: int = 0) -> list[tuple[int, int]]:
    """Inclusive (first, last) index runs of True, merging runs at most `gap` apart."""
    idx = np.flatnonzero(mask)
    if not idx.size:
        return []
    breaks = np.flatnonzero(np.diff(idx) > gap + 1)
    firsts = np.concatenate(([idx[0]], idx[breaks + 1]))
    lasts = np.concatenate((idx[breaks], [idx[-1]]))
    return list(zip(firsts.tolist(), lasts.tolist()))


def _mono(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float64)
    return x if x.ndim == 1 else x.mean(axis=1)


# ---------------------------------------------------------------- clicks

def click_events(x: np.ndarray, sr: int, cfg: dict) -> list[tuple]:
    """Every click as (ratio dB, start s, end s), strongest first."""
    cfg = _cfg(cfg)
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    n = x.shape[0]
    hp_hz = float(cfg['click_hp_hz'])
    if n < 64 or hp_hz >= sr / 2 * 0.95:
        return []
    sos = butter(4, hp_hz, btype='highpass', fs=sr, output='sos')
    block = DECIMATE
    nb = n // block
    size = max(3, int(round(cfg['click_median_ms'] / 1000 * sr / block)) | 1)
    ratios, diffs, meds = [], [], []
    for ch in range(x.shape[1]):
        d = np.abs(np.diff(sosfiltfilt(sos, x[:, ch]), prepend=0.0))
        env = d[:nb * block].reshape(nb, block).mean(axis=1)
        med = median_filter(env, size=size, mode='nearest')
        med = np.repeat(med, block)
        med = np.concatenate((med, np.full(n - med.size, med[-1] if med.size else MEDIAN_FLOOR)))
        diffs.append(d)
        meds.append(np.maximum(med, MEDIAN_FLOOR))
        ratios.append(20 * np.log10(np.maximum(d, LEVEL_EPS) / np.maximum(med, MEDIAN_FLOOR)))
    ratio = np.min(np.stack(ratios), axis=0)           # must stand out in every channel
    flagged = ratio >= cfg['click_ratio_db']
    gap = int(round(cfg['click_merge_ms'] / 1000 * sr))
    max_len = cfg['click_max_ms'] / 1000 * sr
    events = []
    for a, b in _runs(flagged, gap):
        if b - a + 1 > max_len:
            continue
        if n - (b + 1) < TAIL_MIN_MS / 1000 * sr:
            continue                                   # at the file's very end: can't be judged (R24)
        t0, t1 = b + 1 + int(TAIL_FROM_MS / 1000 * sr), b + 1 + int(TAIL_TO_MS / 1000 * sr)
        t1 = min(t1, n)                                # near the end: the tail that is there
        tail = max(float(d[t0:t1].mean() / m[a]) for d, m in zip(diffs, meds))
        if 20 * np.log10(max(tail, LEVEL_EPS)) > TAIL_MAX_DB:
            continue                                   # energy goes on: a hit, not a click
        events.append((float(ratio[a:b + 1].max()), a / sr, b / sr))
    events.sort(reverse=True)
    return events


def click_finding(events: list[tuple], max_findings) -> list[dict]:
    """The one click finding for `events` (strongest first), showing the strongest few."""
    if not events:
        return []
    keep = sorted(events[:int(max_findings)], key=lambda e: e[1])
    times = [[a, b] for _, a, b in keep]
    text = _at_text(times)
    if len(events) > len(keep):
        fr = f'{len(events)} clics, dont à {text}.'
        en = f'{len(events)} clicks, including at {text}.'
    elif len(events) == 1:
        fr, en = f'Un clic à {text}.', f'A click at {text}.'
    else:
        fr, en = f'{len(events)} clics à {text}.', f'{len(events)} clicks at {text}.'
    finding = _finding('click', 'warn', None, times, events[0][0], fr, en)
    finding['count'] = len(events)
    return [finding]


def find_clicks(x: np.ndarray, sr: int, cfg: dict) -> list[dict]:
    cfg = _cfg(cfg)
    return click_finding(click_events(x, sr, cfg), cfg['click_max_findings'])


# ---------------------------------------------------------------- dropouts

def _frame_db(x: np.ndarray, frame: int, nframes: int) -> np.ndarray:
    seg = x[:nframes * frame].reshape(nframes, frame)
    return 20 * np.log10(np.sqrt((seg ** 2).mean(axis=1)) + LEVEL_EPS)


def _fall_ms(x: np.ndarray, s: int, e: int, sr: int) -> float:
    """How long the stem takes to fall from its level before the gap [s, e) to the gap's own
    level, in ms, read on a short peak envelope (so a low note's zero crossings are no fall)."""
    from scipy.ndimage import maximum_filter1d
    x = np.asarray(x, dtype=np.float64)
    mag = np.abs(x) if x.ndim == 1 else np.abs(x).max(axis=1)
    w = max(1, int(round(EDGE_ENV_MS / 1000 * sr)))
    lo = max(0, s - int(round(EDGE_LOOK_MS / 1000 * sr)))
    seg = mag[lo:min(mag.size, e + w)]
    env = 20 * np.log10(maximum_filter1d(seg, size=w, mode='nearest') + LEVEL_EPS)
    s, e = s - lo, e - lo
    before = env[:max(1, s - w)]
    top = float(np.median(before))
    bottom_at = s + int(np.argmin(env[s:e])) if e > s else s
    bottom = float(env[bottom_at])
    high = np.flatnonzero(env[:bottom_at + 1] >= top - 6.0)
    if not high.size:
        return float('inf')
    i_hi = int(high[-1])
    low = np.flatnonzero(env[i_hi:bottom_at + 1] <= bottom + 6.0)
    i_lo = i_hi + int(low[0]) if low.size else bottom_at
    return (i_lo - i_hi) / sr * 1000


def find_dropouts(x: np.ndarray, others: np.ndarray | None, sr: int, cfg: dict) -> list[dict]:
    if others is None:
        return []
    cfg = _cfg(cfg)
    stem = _mono(x)
    oth = _mono(others)
    n = stem.size
    oth = np.pad(oth, (0, max(0, n - oth.size)))[:n]
    frame = max(1, int(round(cfg['dropout_frame_ms'] / 1000 * sr)))
    nf = n // frame
    if nf < 3:
        return []
    ms = frame / sr * 1000
    db = _frame_db(stem, frame, nf)
    odb = _frame_db(oth, frame, nf)
    window = 2 * max(1, int(round(cfg['dropout_context_s'] * 1000 / ms))) + 1
    ctx = median_filter(db, size=window, mode='nearest')
    octx = median_filter(odb, size=window, mode='nearest')
    loud = np.flatnonzero(db >= db.max() - ACTIVE_RANGE_DB)
    first, last = int(loud[0]), int(loud[-1])
    candidate = db <= ctx - cfg['dropout_drop_db']
    found = []
    for a, b in _runs(candidate):
        length_ms = (b - a + 1) * ms
        if not (cfg['dropout_min_ms'] <= length_ms <= cfg['dropout_max_ms']):
            continue
        if a < first or b > last:
            continue
        span = slice(a, b + 1)
        if np.median(octx[span]) < OTHERS_ACTIVE_DBFS:
            continue
        if abs(np.median(odb[span]) - np.median(octx[span])) > cfg['dropout_others_db']:
            continue                                   # the others stopped too: planned
        side = 3                                       # R23: the stem plays on both sides
        if min(db[max(0, a - side):a].max(initial=-np.inf),
               db[b + 1:b + 1 + side].max(initial=-np.inf)) < cfg['dropout_context_min_dbfs']:
            continue                                   # near its own noise floor: not a hole
        if _fall_ms(x, a * frame, (b + 1) * frame, sr) > cfg['dropout_edge_ms']:
            continue                                   # a fade or a phrase end, not a cut
        found.append((float(ctx[span].mean() - db[span].mean()), a * frame / sr, (b + 1) * frame / sr))
    if not found:
        return []
    found.sort(key=lambda e: e[1])
    times = [[a, b] for _, a, b in found[:3]]
    text = _at_text(times)
    plural = len(found) > 1
    fr = (f'{len(found)} coupures soudaines (dont à {text}).' if plural
          else f'Une coupure soudaine à {text}.')
    en = (f'{len(found)} sudden dropouts (including at {text}).' if plural
          else f'A sudden dropout at {text}.')
    finding = _finding('dropout', 'warn', None, times, max(e[0] for e in found), fr, en)
    finding['count'] = len(found)
    return [finding]


# ---------------------------------------------------------------- whistles

def _whistle_findings(path) -> list[dict]:
    from .vocal_whistle import scan_vocal_whistles
    out = []
    for w in scan_vocal_whistles(path):
        text = _at_text([[w['start'], w['end']]])
        hz = float(w['hz'])
        fr = f'Un sifflement de voix vers {_freq_text(hz, "fr")} à {text}.'
        en = f'A vocal whistle near {_freq_text(hz, "en")} at {text}.'
        out.append(_finding('whistle', 'warn', hz, [[w['start'], w['end']]], None, fr, en))
    return out


# ---------------------------------------------------------------- sweep

def _read_mono(p):
    try:
        data, rate = sf.read(str(p), dtype='float32', always_2d=True)
    except (RuntimeError, OSError, ValueError):
        return None
    return rate, data.mean(axis=1)


def load_monos(paths: list) -> dict:
    """{str(path): (rate, mono)} for the readable ones: read once, then mix_others per stem."""
    out = {}
    for p in paths:
        got = _read_mono(p)
        if got is not None:
            out[str(p)] = got
    return out


def mix_others(paths: list, sr: int, length: int, monos: dict | None = None) -> np.ndarray:
    """Mono sum of the other stems, padded or trimmed to `length`; other rates are skipped.
    `monos` (from load_monos) saves reading each file again for every stem of a song."""
    total = np.zeros(length, dtype=np.float64)
    for p in paths:
        got = monos.get(str(p)) if monos is not None else _read_mono(p)
        if got is None:
            continue
        rate, mono = got
        if rate != sr:
            continue
        mono = mono[:length]
        total[:mono.size] += mono
    return total


RES_ALL = CLICKS_ALL = 1000          # uncapped: every ring and click, not only the shown ones


def sweep_stem(path, settings: dict, *, others: np.ndarray | None = None,
               vocal: bool = False) -> dict:
    """{'findings', 'error', 'click_events'}: click_events lets cap_findings show the strongest
    clicks of an uncapped sweep without sweeping again."""
    cfg = _cfg((settings or {}).get('spectrum'))
    try:
        scan = scan_spectrum(path, cfg, keep_click_events=True)
        findings = [f for f in scan['findings'] if f['code'] != 'lossy_cutoff']
        data, rate = sf.read(str(path), dtype='float32', always_2d=True)
        findings += find_dropouts(data, others, rate, cfg)
        if vocal:
            findings += _whistle_findings(path)
    except (ValueError, OSError, RuntimeError) as exc:
        return {'findings': [], 'error': f'{type(exc).__name__}: {exc}', 'click_events': []}
    for f in findings:
        _suggest(f)
    return {'findings': findings, 'error': None, 'click_events': scan.get('click_events') or []}


def _suggest(f: dict) -> dict:
    fr, en = SUGGESTIONS.get(f['code'], DEFAULT_SUGGESTION)
    f['suggestion'] = {'fr': fr, 'en': en}
    return f


def cap_findings(swept: dict, settings: dict) -> list[dict]:
    """The findings a sweep with `settings`' caps shows, derived from an uncapped sweep_stem
    result: the strongest res_max_findings rings, and the click finding for the strongest
    click_max_findings clicks (when the sweep kept its click events)."""
    cfg = _cfg((settings or {}).get('spectrum'))
    events = swept.get('click_events')
    out, rings = [], 0
    for f in swept['findings']:
        if f['code'] == 'resonance':
            rings += 1
            if rings > int(cfg['res_max_findings']):
                continue
        elif f['code'] == 'click' and events:
            out += [_suggest(g) for g in click_finding(events, cfg['click_max_findings'])]
            continue
        out.append(copy.deepcopy(f))
    return out


# ---------------------------------------------------------------- labels

def _same(a: dict, b: dict) -> bool:
    if a.get('code') != b.get('code'):
        return False
    fa, fb = a.get('freq_hz'), b.get('freq_hz')
    if fa is not None and fb is not None:
        if abs(float(fa) - float(fb)) > max(6.0, RING_TOLERANCE * float(fa)):
            return False
    ta, tb = a.get('times'), b.get('times')
    if ta and tb:
        return any(s1 <= e2 + TIME_TOLERANCE_S and s2 <= e1 + TIME_TOLERANCE_S
                   for s1, e1 in ta for s2, e2 in tb)
    return True


def label_findings(source: list[dict], printed: list[dict]) -> dict:
    fixed, kept = [], []
    for s in source:
        match = next((p for p in printed if _same(s, p)), None)
        (kept if match is not None else fixed).append(match if match is not None else s)
    added = [p for p in printed if not any(_same(s, p) for s in source)]
    return {'fixed': fixed, 'source': kept, 'added': added}
