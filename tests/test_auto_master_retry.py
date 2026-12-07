def test_retry_plan_values():
    from mastering_lab.auto_master import retry_plan
    kw = dict(target_lufs=-14.0, target_tp=-1.0, gain_db=3.0, render_tp=-1.2)
    assert retry_plan(measured_lufs=-14.5, measured_tp=-1.1, sample_peak=-1.3, **kw) is None
    p = retry_plan(measured_lufs=-15.6, measured_tp=-1.1, sample_peak=-1.3, **kw)
    assert p == {'reason': 'loudness', 'gain_db': 4.6, 'render_tp': -1.2}
    p = retry_plan(measured_lufs=-14.2, measured_tp=-0.7, sample_peak=-0.8, **kw)
    assert p['reason'] == 'peak' and p['render_tp'] == -1.7
    assert retry_plan(measured_lufs=-16.0, measured_tp=-0.7, sample_peak=0.1, **kw)['reason'] == 'both'


def _src(tmp_path):
    import numpy as np, soundfile as sf
    sr = 48000; t = np.arange(sr * 5) / sr
    s = .075 * np.sin(2 * np.pi * 220 * t)
    src = tmp_path / 'in.wav'; sf.write(src, np.column_stack([s, s]), sr, subtype='PCM_24')
    return src


def test_master_song_retries_a_loudness_miss(tmp_path, monkeypatch):
    # Shift the first render's final measurement by -2.5 LU: the retry must run and pass.
    # (_render_limited already self-corrects inside its own passes, so the shift is applied
    # to what it returns, i.e. the measurement master_song's QC sees.)
    from mastering_lab import auto_master
    src = _src(tmp_path)
    real, calls = auto_master._render_limited, []
    def fake(*args, **kw):
        limiter, after = real(*args, **kw); calls.append(1)
        if len(calls) == 1:
            after = dict(after); after['input_i'] = str(float(after['input_i']) - 2.5)
        return limiter, after
    monkeypatch.setattr(auto_master, '_render_limited', fake)
    r = auto_master.master_song(src, tmp_path / 'out')
    assert r['status'] == 'qc_pass'
    assert r['qc_retry']['reason'] == 'loudness'
    assert abs(r['qc_retry']['before']['lufs'] - r['qc_retry']['after']['lufs']) > 1.5


def test_clean_master_has_no_retry(tmp_path):
    from mastering_lab import auto_master
    r = auto_master.master_song(_src(tmp_path), tmp_path / 'out')
    assert r['status'] == 'qc_pass' and r['qc_retry'] is None
