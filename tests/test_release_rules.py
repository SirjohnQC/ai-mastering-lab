from mastering_lab.release_rules import peak_verdict, qc_sort, evaluate, overall, format_rules
from mastering_lab.learning_simulate import DEFAULT_SETTINGS
R = DEFAULT_SETTINGS['release']

def _pf(**kw):
    pf = {'file': {'sample_rate': 48000, 'channels': 2, 'format': 'WAV', 'subtype': 'PCM_24', 'duration_seconds': 200.0},
          'audio': {'sample_peak_dbfs': -1.5, 'clipped_frames': 0, 'nonfinite_samples': 0,
                    'initial_silence_seconds': 0.1, 'final_silence_seconds': 1.0},
          'loudness': {'integrated_lufs': -12.7, 'true_peak_dbtp': -1.1, 'lra_lu': 6.0}, 'issues': [], 'warnings': []}
    for k, v in kw.items():
        sect, key = k.split('__')
        if pf[sect] is None: pf[sect] = {}
        pf[sect][key] = v
    return pf

def test_peak_thresholds():
    assert peak_verdict(-0.95, -1.2, R) == 'ok'
    assert peak_verdict(-0.7, -1.0, R) == 'warn'
    assert peak_verdict(-0.4, -1.0, R) == 'block'
    assert peak_verdict(-1.2, 0.01, R) == 'block'
    assert peak_verdict(None, -3.0, R) == 'block'

def test_qc_sort():
    base = {'status': 'needs_review', 'output_true_peak_dbtp': -1.0, 'output_sample_peak_dbfs': -1.3}
    assert qc_sort({'status': 'qc_pass'}) == ('pass', None)
    assert qc_sort({**base, 'output_lufs': -15.3}) == ('accepted', None)
    assert qc_sort({**base, 'output_lufs': -17.0}) == ('blocked', 'loudness')
    assert qc_sort({**base, 'output_lufs': -14.0, 'output_true_peak_dbtp': -0.3}) == ('blocked', 'peak')
    assert qc_sort({**base, 'output_lufs': float('nan')}) == ('blocked', 'loudness')

def test_clean_file_meets_requirements_with_loudness_note():
    rows = evaluate(_pf(), R)
    assert overall(rows) == 'ok'
    loud = next(r for r in rows if r['code'] == 'loudness')
    assert loud['severity'] == 'note' and '1.3 dB' in loud['en'] and 'down' in loud['en']
    text = format_rules(rows, 'en')
    assert 'Meets DistroKid and Spotify audio requirements' in text and 'approved' not in text.lower()

def test_blocks_and_notes():
    assert overall(evaluate(_pf(audio__clipped_frames=3), R)) == 'block'
    assert overall(evaluate(_pf(file__subtype='FLOAT'), R)) == 'block'
    assert overall(evaluate(_pf(file__sample_rate=32000), R)) == 'block'
    assert overall(evaluate(_pf(loudness__true_peak_dbtp=-0.7), R)) == 'warn'
    pf = _pf(); pf['loudness'] = None
    assert any(r['code'] == 'not_measured' and r['severity'] == 'block' for r in evaluate(pf, R))
    rows = evaluate(_pf(audio__final_silence_seconds=12.0, file__duration_seconds=25.0), R)
    assert {r['code']: r['severity'] for r in rows}['tail_silence'] == 'note'
    assert {r['code']: r['severity'] for r in rows}['length'] == 'note'
    assert overall(rows) == 'ok'
    assert 'Meets' not in format_rules(evaluate(_pf(audio__clipped_frames=1), R), 'en')

def test_every_row_bilingual():
    for row in evaluate(_pf(audio__final_silence_seconds=12.0), R):
        assert row['fr'] and row['en'] and row['fr'] != row['en']

def test_new_sections_do_not_invalidate_verdicts():
    import copy
    from mastering_lab.learning_check import check_fingerprint
    lib = {'entries': [], 'album_targets': []}
    old = {k: v for k, v in DEFAULT_SETTINGS.items() if k not in ('release', 'spectrum')}
    new = copy.deepcopy(DEFAULT_SETTINGS); new['release']['tp_block_dbtp'] = -0.3
    assert check_fingerprint(lib, old) == check_fingerprint(lib, new)


def test_loudness_row_wording():
    from mastering_lab.release_rules import _loudness_row, release_settings
    rel = release_settings({})
    same = _loudness_row(-14.0, -1.5, rel)
    assert same['en'] == 'Spotify will play it at about the same level. Nothing to do.'
    assert 'montera' not in same['fr'] and 'même niveau' in same['fr']
    up = _loudness_row(-16.0, -3.0, rel)  # room for the full 2 dB
    assert up['en'] == 'Spotify will turn it up about 2.0 dB. Nothing to do.'
    limited = _loudness_row(-16.0, -1.5, rel)  # only 0.5 dB of room
    assert limited['en'] == 'Spotify will turn it up about 0.5 dB (limited by peak). Nothing to do.'
    assert _loudness_row(-12.7, -1.0, rel)['en'] == 'Spotify will turn it down 1.3 dB. Nothing to do.'
