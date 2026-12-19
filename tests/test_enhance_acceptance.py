"""Acceptance check for Enhance (spec section 7) on the owner's real "Everyday" premaster.

Runs only with FRANKENSTEM_ACCEPTANCE=1. Thresholds come from the spec and are not to be
loosened. Per-band moves, width and spread are printed (use -s) so a failure can be read.
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from mastering_lab import enhance
from mastering_lab.artifact_sweep import find_clicks, label_findings
from mastering_lab.auto_master import master_song
from mastering_lab.learning_simulate import DEFAULT_SETTINGS

SRC = Path(r'E:/Losing Motivation EP/All We Know Is Falling/Master/Everyday - premaster.wav')
MIXEA_MOVE = [1.8, 2.4, 0.4, -3.2, -4.4, -1.9, 0.7, 2.1, 2.6, 1.5, -0.2, -1.1]    # spec section 2

pytestmark = pytest.mark.skipif(os.environ.get('FRANKENSTEM_ACCEPTANCE') != '1',
                                reason='set FRANKENSTEM_ACCEPTANCE=1 to run the real acceptance check')


def _side_vs_mid_whole_db(x: np.ndarray) -> float:
    """Whole-song 10*log10(sum side^2 / sum mid^2)."""
    x = x.astype(np.float64)
    mid, side = (x[:, 0] + x[:, 1]) / 2, (x[:, 0] - x[:, 1]) / 2
    return float(10 * np.log10((side ** 2).sum() / (mid ** 2).sum()))


def test_everyday_medium():
    x, sr = sf.read(SRC, dtype='float32', always_2d=True)
    y, rep = enhance.enhance_audio(x, sr, 0.5, enhance.load_target(None))
    a, b = enhance.measure_shape(x, sr), enhance.measure_shape(y, sr)
    moves = [b['mid_db'][i] - a['mid_db'][i] for i in range(12)]
    width = _side_vs_mid_whole_db(y) - _side_vs_mid_whole_db(x)
    shrink = a['spread_db'] - b['spread_db']
    cfg = copy.deepcopy(DEFAULT_SETTINGS['spectrum'])
    lab = label_findings(find_clicks(x, sr, cfg), find_clicks(y, sr, cfg))
    want = [MIXEA_MOVE[i] * (0.75 if i < 2 else 0.5) for i in range(12)]   # bass bands: BASS_GAIN 1.5
    print('\nband moves (dB):  got / target (half of Mixea, three quarters for bass)')
    for i in range(12):
        print(f'  band {i:2d}: {moves[i]:+.2f} / {want[i]:+.2f}'
              f'  (diff {moves[i] - want[i]:+.2f}){"  exempt" if i == 11 else ""}')
    print(f'width: {width:+.2f} dB (want 1.7 +/- 0.5)')
    print(f'spread: {a["spread_db"]:.2f} -> {b["spread_db"]:.2f}, shrink {shrink:.2f} (want 0.4-1.0)')
    print('new clicks:', lab['added'])
    for i in range(11):                                        # 16-20 kHz exempt
        assert abs(moves[i] - want[i]) <= 0.75, i
    assert abs(width - 1.7) <= 0.5            # WIDTH_GAIN 2 (owner verdict 2026-12-19)
    assert 0.4 <= shrink <= 1.0
    assert not lab['added']


def test_everyday_master(tmp_path):
    r = master_song(SRC, tmp_path, enhance=0.5)
    print(f"\nmaster: {r['output_lufs']:.2f} LUFS, {r['output_true_peak_dbtp']:.2f} dBTP, "
          f"sample peak {r['output_sample_peak_dbfs']:.2f} dBFS")
    assert abs(r['output_lufs'] + 14) <= 0.3 and r['output_true_peak_dbtp'] <= -1.0
    assert r['output_sample_peak_dbfs'] <= 0.0
