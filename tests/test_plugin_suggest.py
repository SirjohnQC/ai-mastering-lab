from mastering_lab.plugin_suggest import normalize, pick, suggest, validate_proposal, load_installed, PLUGIN_MAP
INV = ['FabFilter Pro-Q 4', 'FabFilter Pro-L 2', 'Nectar 4', 'Nectar 4 DeEsser', 'soothe2_x64', 'TDR Nova']

def test_normalize():
    assert normalize('FabFilter Pro-Q 4') == 'proq4' and normalize('soothe2_x64') == 'soothe2'

def test_pick_first_installed_and_only_installed():
    assert pick('resonance', INV) == 'FabFilter Pro-Q 4'
    assert pick('vocal_buried', INV) == 'Nectar 4'
    assert pick('sibilance', INV) == 'Nectar 4 DeEsser'
    assert pick('thin_bass', INV) is None
    assert pick('resonance', ['TDR Nova']) == 'TDR Nova'

def test_real_inventory_loads_unique_names():
    names = load_installed()
    assert names and len(names) == len(set(names)) and 'FabFilter Pro-Q 4' in names

def test_suggestion_is_a_valid_proposal_naming_installed_plugin():
    s = suggest('resonance', INV, freq_hz=3200.0, evidence={'times': [[42.0, 70.0]], 'prominence_db': 14.2})
    p = s['proposal']
    assert p['plugin'] == 'FabFilter Pro-Q 4' and p['action'] == 'dynamic_notch'
    assert p['params'] == {'freq_hz': 3200.0, 'q': 8, 'gain_db': -4}
    assert validate_proposal(p) and '3.2 kHz' in s['en'] and 'Pro-Q 4' in s['en']

def test_every_code_valid_with_and_without_plugins():
    for code in PLUGIN_MAP:
        for inv in (INV, [], None):
            s = suggest(code, inv, freq_hz=60.0)
            assert validate_proposal(s['proposal']), code
            assert s['fr'] and s['en']
            for name in ('Pro-Q', 'Nova', 'soothe', 'Pulsar', 'Saturn', 'Pro-MB', 'Pro-DS', 'Nectar', 'Pro-L'):
                if name in s['en']:
                    assert any(name.lower() in i.lower() for i in (inv or [])), (code, name)

def test_missing_inventory_is_generic_with_rescan_hint(tmp_path):
    assert load_installed(tmp_path / 'nope.json') is None
    s = suggest('rumble', None)
    assert s['proposal']['plugin'] is None and 'Re-scan plugins' in s['en']

def test_validate_rejects_out_of_bounds():
    p = suggest('resonance', INV, freq_hz=3200.0)['proposal']
    assert not validate_proposal({**p, 'params': {**p['params'], 'gain_db': -40}})
    assert not validate_proposal({**p, 'action': 'explode'})
