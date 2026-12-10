"""Task 10: the AI pre-master stage inside master_stem_folder (fake premaster/mixer only)."""
import copy
import sys
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

# Imports stay inside the tests: tests/test_album_candidates.py replaces some
# mastering_lab modules with stubs in sys.modules at collection time, for the whole
# session. This fixture hides those stubs (restored afterwards) so the real ones load.
_STUBBED = ('mastering_lab.auto_master', 'mastering_lab.stem_mixer',
            'mastering_lab.auto_mix_candidates')


@pytest.fixture(autouse=True)
def _real_modules(monkeypatch):
    for name in _STUBBED:
        mod = sys.modules.get(name)
        if mod is not None and getattr(mod, '__file__', None) is None:
            monkeypatch.delitem(sys.modules, name)


def _pipeline():
    from mastering_lab import album_stem_pipeline
    return album_stem_pipeline


def _wav(path, hz, amp=0.05):
    t = np.arange(4800) / 48000
    sf.write(str(path), amp * np.sin(2 * np.pi * hz * t), 48000)


@pytest.fixture
def song(tmp_path):
    folder = tmp_path / 'a song' / 'stems'
    folder.mkdir(parents=True)
    for name, hz in [('Lead Vocals', 260), ('Drums', 90)]:
        _wav(folder / (name + '.wav'), hz)
    return tmp_path, folder.resolve()


def _paths(folder):
    return str((folder / 'Lead Vocals.wav').resolve()), str((folder / 'Drums.wav').resolve())


class Mixer:
    def __init__(self):
        self.calls = []

    def __call__(self, folder, config, output, **kw):
        self.calls.append({'config': copy.deepcopy(config), 'prepared': kw.get('prepared'),
                           'has_kw': 'prepared' in kw, 'output': Path(output).name})
        Path(output).write_bytes(b'premix')
        return {'status': 'ok', 'global_safety_gain_db': 0.0}


def _master(source, outdir, *, stop):
    out = Path(outdir) / 'm.wav'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(b'master')
    return {'status': 'qc_pass', 'file': str(out)}


def _decider(config):
    from mastering_lab.auto_mix_candidates import VARIANTS
    return {v: copy.deepcopy(config) for v in VARIANTS}, {'mode': 'fallback'}


def _select(rendered):
    return 'balanced', {'mode': 'test'}


class FakePremaster:
    """Writes a print for the stems named in `which`; returns a report like run_premaster."""

    def __init__(self, which=('Lead Vocals',), *, deesser=(), mode='rules', signature='sig1',
                 empty=False):
        self.which, self.deesser, self.mode = which, deesser, mode
        self.signature, self.empty = signature, empty
        self.calls = []

    def __call__(self, config, folder, target_dir, **kw):
        self.calls.append({'folder': folder, 'target_dir': target_dir, **kw})
        prepared = {}
        out = Path(target_dir) / 'premaster'
        out.mkdir(parents=True, exist_ok=True)
        if not self.empty:
            for i, t in enumerate(config['tracks']):
                if Path(t['file']).stem in self.which:
                    p = out / f'print-{i}.wav'
                    _wav(p, 500, 0.04)
                    prepared[str(i)] = str(p)
        deesser = [str((Path(folder) / (n + '.wav')).resolve()) for n in self.deesser]
        return prepared, {'enabled': True, 'mode': self.mode, 'deesser_stems': deesser,
                          'signature': self.signature, 'stems': {}}


def _run(tmp, folder, mixer, **kw):
    kw.setdefault('ai_decider', _decider)
    kw.setdefault('selection_fn', _select)
    return _pipeline().master_stem_folder(folder, tmp / 'output', render_mix_fn=mixer, master_fn=_master,
                              root=tmp, **kw)


def _index(call, name):
    return next(i for i, t in enumerate(call['config']['tracks']) if Path(t['file']).stem == name)


def test_premaster_print_reaches_the_mixer_with_ai_premaster(song):
    tmp, folder = song
    original = {p.name: p.read_bytes() for p in folder.glob('*.wav')}
    fake, mixer = FakePremaster(), Mixer()
    progress = []
    result = _run(tmp, folder, mixer, premaster=True, premaster_fn=fake, progress=progress.append)
    assert len(fake.calls) == 1
    call = fake.calls[0]
    assert call['root'] == tmp and call['progress'] is not None and 'stop' in call
    variant = mixer.calls[0]
    vi = _index(variant, 'Lead Vocals')
    assert variant['prepared'][str(vi)].endswith(f'print-{vi}.wav')
    track = variant['config']['tracks'][vi]
    assert track['eq'] is True
    assert {'kind': 'ai_premaster'} in track['fx_chain']
    other = variant['config']['tracks'][_index(variant, 'Drums')]
    assert not other['eq'] and other['fx_chain'] == []
    assert result['album_premaster']['mode'] == 'rules'
    assert result['album_premaster_signature'] == 'sig1'
    assert {p.name: p.read_bytes() for p in folder.glob('*.wav')} == original


def test_premaster_off_is_unchanged(song):
    tmp, folder = song
    fake, mixer = FakePremaster(), Mixer()
    result = _run(tmp, folder, mixer, premaster_fn=fake)
    assert fake.calls == []
    assert all(not c['has_kw'] for c in mixer.calls)
    assert all(not t['eq'] and not t['fx_chain'] for c in mixer.calls for t in c['config']['tracks'])
    assert not result['album_premaster'].get('enabled')
    assert result['album_premaster_signature'] is None


@pytest.mark.parametrize('fake', [FakePremaster(mode='none', signature=None),
                                  FakePremaster(empty=True)])
def test_premaster_none_or_empty_proceeds_dry_but_keeps_report(song, fake):
    tmp, folder = song
    fake.calls = []
    mixer = Mixer()
    result = _run(tmp, folder, mixer, premaster=True, premaster_fn=fake)
    assert all(not c['has_kw'] for c in mixer.calls)
    assert all(not t['fx_chain'] for c in mixer.calls for t in c['config']['tracks'])
    assert result['album_premaster']['enabled'] is True
    assert result['album_premaster']['mode'] == fake.mode


def test_owner_saturation_reads_premaster_print_and_wins(song, monkeypatch):
    tmp, folder = song
    vocal, _ = _paths(folder)
    seen = []

    def processor(source, output, *, style, drive, mix):
        seen.append(str(source))
        data, rate = sf.read(str(source))
        sf.write(str(output), data * 0.9, rate)

    from mastering_lab import album_saturation_preview
    monkeypatch.setattr(album_saturation_preview, 'process_saturation_wav', processor)
    fake, mixer = FakePremaster(), Mixer()
    sat = {vocal: {'enabled': True, 'style': 'tape', 'drive': 0.6, 'mix': 0.12}}
    _run(tmp, folder, mixer, premaster=True, premaster_fn=fake, stem_saturation=sat)
    # The pre-master is told the owner owns saturation on that stem (so it drops its own).
    assert {str(Path(k).resolve()) for k in fake.calls[0]['owner_saturation']} == {vocal}
    variant = mixer.calls[0]
    vi = _index(variant, 'Lead Vocals')
    assert len(seen) == 1 and seen[0].endswith(f'print-{vi}.wav')
    assert 'saturated_stems' in variant['prepared'][str(vi)]
    kinds = [f['kind'] for f in variant['config']['tracks'][vi]['fx_chain']]
    assert kinds == ['ai_premaster', 'approved_stem_saturation']


def test_auto_de_sizzle_skips_premaster_deesser_stems(song, monkeypatch):
    tmp, folder = song
    vocal, _ = _paths(folder)
    from mastering_lab import de_sizzle
    scanned = []
    monkeypatch.setattr(de_sizzle, 'auto_sizzle_passages',
                        lambda path, *, stop=None: scanned.append(str(path)) or [])
    result = _run(tmp, folder, Mixer(), premaster=True, auto_cleanup=True,
                  premaster_fn=FakePremaster(deesser=('Lead Vocals',)))
    assert vocal not in scanned
    # Final review I4 / spec 12.3: the skip is recorded so "What was done" can say so.
    assert [Path(p).stem for p in result['album_auto_de_sizzle_skipped']] == ['Lead Vocals']
    # Without the pre-master the vocal is still scanned.
    scanned.clear()
    result = _run(tmp, folder, Mixer(), auto_cleanup=True)
    assert vocal in scanned
    assert result['album_auto_de_sizzle_skipped'] == []


def test_auto_stem_sizzle_skip_unit(song, monkeypatch):
    _, folder = song
    vocal, _ = _paths(folder)
    from mastering_lab import de_sizzle
    scanned = []
    monkeypatch.setattr(de_sizzle, 'auto_sizzle_passages',
                        lambda path, *, stop=None: scanned.append(str(path)) or [{'start': 0}])
    config = {'tracks': [{'file': vocal, 'category': 'vocals'}]}
    assert de_sizzle.auto_stem_sizzle(config, {}, skip={vocal.upper()}) == {}
    assert scanned == []
    assert de_sizzle.auto_stem_sizzle(config, {}) == {vocal: [{'start': 0}]}


def test_manual_de_sizzle_chains_on_premaster_print(song, monkeypatch):
    tmp, folder = song
    vocal, _ = _paths(folder)
    from mastering_lab import de_sizzle
    sources = []

    def render(source, output, markers, *, stop=None):
        sources.append(str(source))
        data, rate = sf.read(str(source))
        sf.write(str(output), data, rate)

    monkeypatch.setattr(de_sizzle, 'render_passages', render)
    mixer = Mixer()
    _run(tmp, folder, mixer, premaster=True, premaster_fn=FakePremaster(),
         de_sizzle={vocal: [{'start': 0.0, 'end': 0.05}]})
    vi = _index(mixer.calls[0], 'Lead Vocals')
    assert len(sources) == 1 and sources[0].endswith(f'print-{vi}.wav')
    kinds = [f['kind'] for f in mixer.calls[0]['config']['tracks'][vi]['fx_chain']]
    assert kinds == ['ai_premaster', 'approved_de_sizzle']


def test_saturation_cache_identity_follows_the_input_print(song):
    from mastering_lab.stem_saturation import prepare_selected_stems
    tmp, folder = song
    vocal, _ = _paths(folder)
    config = {'tracks': [{'file': vocal}]}
    sat = {vocal: {'enabled': True, 'style': 'tape', 'drive': 0.6, 'mix': 0.12}}
    printed = tmp / 'print.wav'
    _wav(printed, 500)
    seen = []

    def processor(source, output, *, style, drive, mix):
        seen.append(str(source))
        data, rate = sf.read(str(source))
        sf.write(str(output), data, rate)

    dest = tmp / 'sat'
    first, rows = prepare_selected_stems(config, sat, dest, processor=processor,
                                         sources={'0': str(printed)})
    assert seen == [str(printed)] and rows[0]['source'] == vocal
    again, _ = prepare_selected_stems(config, sat, dest, processor=processor,
                                      sources={'0': str(printed)})
    assert again == first and len(seen) == 1           # unchanged print: cache hit
    _wav(printed, 700, 0.07)                           # print changes
    import os
    st = printed.stat()
    os.utime(printed, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
    changed, _ = prepare_selected_stems(config, sat, dest, processor=processor,
                                        sources={'0': str(printed)})
    assert changed != first and len(seen) == 2         # never the stale saturated file
    plain, _ = prepare_selected_stems(config, sat, dest, processor=processor)
    assert plain['0'] not in (first['0'], changed['0']) and seen[-1] == vocal


def _row(folder, result):
    return {'kind': 'stems', 'path': str(folder), 'status': 'qc_pass', 'result': result}


def test_can_reuse_master_follows_premaster_toggle_and_signature(song):
    can_reuse_master = _pipeline().can_reuse_master
    tmp, folder = song
    on = _run(tmp, folder, Mixer(), premaster=True, premaster_fn=FakePremaster())
    on.setdefault('album_vocal_status', 'ok')
    row = _row(folder, on)
    assert can_reuse_master(row, premaster=True, premaster_signature='sig1')
    assert not can_reuse_master(row)                                   # toggled off
    assert not can_reuse_master(row, premaster=True, premaster_signature='sig2')
    assert not can_reuse_master(row, premaster=True, premaster_signature=None)
    off = _run(tmp, folder, Mixer())
    row = _row(folder, off)
    assert can_reuse_master(row)
    assert not can_reuse_master(row, premaster=True, premaster_signature='sig1')
    # A failed pre-master (no signature) is never reused as a pre-mastered job.
    failed = _run(tmp, folder, Mixer(), premaster=True,
                  premaster_fn=FakePremaster(mode='none', signature=None))
    assert not can_reuse_master(_row(folder, failed), premaster=True, premaster_signature='sig1')


def test_cancel_during_premaster_stops_the_song(song, monkeypatch):
    import threading
    from mastering_lab import de_sizzle
    from mastering_lab.auto_master import MasteringCancelled
    tmp, folder = song
    stop = threading.Event()
    scanned = []
    monkeypatch.setattr(de_sizzle, 'auto_sizzle_passages',
                        lambda path, *, stop=None: scanned.append(str(path)) or [])

    def cancelled(config, folder, target_dir, **kw):
        stop.set()
        return {}, {'enabled': True, 'mode': 'cancelled'}

    mixer = Mixer()
    with pytest.raises(MasteringCancelled):
        _run(tmp, folder, mixer, premaster=True, premaster_fn=cancelled, stop=stop,
             auto_cleanup=True)
    assert mixer.calls == [] and scanned == []          # nothing runs after the cancel
