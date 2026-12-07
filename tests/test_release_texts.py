"""Plain-language "what was done" and "could sound better" lists."""
from mastering_lab.plugin_suggest import validate_proposal
from mastering_lab.release_report import could_sound_better, what_was_done

INV = ['FabFilter Pro-Q 4', 'FabFilter Pro-L 2', 'Nectar 4', 'soothe2_x64', 'TDR Nova']


def test_what_was_done_skips_missing_fields():
    assert what_was_done({}) == []
    items = what_was_done({'album_selected_candidate': 'punchy', 'ffmpeg_normalization_mode': 'limiter',
        'limiter': {'gain_db': 3.2}, 'input_lufs': -17.3, 'input_true_peak_dbtp': 0.9,
        'output_lufs': -14.1, 'output_true_peak_dbtp': -1.2,
        'qc_retry': {'reason': 'loudness', 'before': {'lufs': -15.8}, 'after': {'lufs': -14.1}}})
    en = ' | '.join(e for _, e in items)
    assert 'punchy' in en and '+3.2 dB' in en and '-14.1 LUFS' in en.replace('\u2212', '-') and '15.8' in en
    assert 'unknown' not in en.lower()


def test_what_was_done_gains_stems_and_cleanup():
    items = what_was_done({
        'album_selected_candidate': 'punchy',
        'album_ai_decisions': {'plan': {'punchy': {'vocals': 1.5, 'drums': -1.0, 'bass': 0.0}}},
        'album_auto_de_sizzle': {'C:/s/2 Drums.wav': [[1, 2]]},
        'album_stem_saturation': [{'source': 'C:/s/0 Lead Vocals.wav', 'enabled': True}]})
    en = ' | '.join(e for _, e in items)
    assert 'vocals +1.5 dB' in en and 'drums \u22121.0 dB' in en and 'bass' not in en
    assert '2 Drums' in en and '0 Lead Vocals' in en


def test_could_sound_better_order_limit_and_installed_only():
    verdict = {'rows': {'car': {'reasons': ['vocal_buried', 'harsh']}, 'mono': {'reasons': ['mono_loss']},
               'phone': {'notes': ['thin_bass']}, 'earbuds_sim': {'notes': ['earbuds_harsh']}}}
    report = {'spectrum': [{'code': 'resonance', 'severity': 'warn', 'freq_hz': 3200.0, 'times': [[42, 70]],
              'prominence_db': 14.0, 'suggestion': {'fr': 'x', 'en': 'A tone rings at 3.2 kHz\u2026'}}]}
    items = could_sound_better(verdict, report, {'headphones': 5, 'earbuds': 3}, INV, pass_stars=4)
    assert len(items) == 5
    assert items[0]['proposal']['code'] == 'vocal_buried' and items[0]['proposal']['target'] == 'vocals'
    assert 'Nectar 4' in items[0]['en'] and 'Pulsar' not in items[0]['en']
    assert all(validate_proposal(i['proposal']) for i in items)


def test_rating_item_and_dedup():
    verdict = {'rows': {'car': {'reasons': ['harsh', 'harsh_beyond_library']}}}
    items = could_sound_better(verdict, None, {'earbuds': 3}, INV, pass_stars=4)
    assert len(items) == 2 and items[1]['proposal']['action'] == 'none' and '3\u2605' in items[1]['en']
    assert all(validate_proposal(i['proposal']) for i in items)


def test_nothing_to_improve_is_empty():
    assert could_sound_better({'rows': {}}, {'spectrum': []}, {'headphones': 5, 'earbuds': 5}, INV, pass_stars=4) == []
