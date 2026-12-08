"""Background plugin self-calibration.

Confirms each plugin loads in the JUCE host and that its parameters, found by
name, display what our mappings expect. Results are cached per plugin identity
(path, size, mtime, hash). The renderer uses a real plugin only when ready().
"""
from __future__ import annotations
import hashlib
import json
import os
import struct
import tempfile
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import proq4
from .host import run_host

CALIBRATION_PATH = 'settings/plugin_calibration.json'
_INVENTORY = Path(__file__).with_name('plugin_inventory.json')
_VST3_DIR = 'C:/Program Files/Common Files/VST3/FabFilter'


@dataclass
class Recipe:
    plugin_name: str
    params: dict
    probe: Callable
    response: Callable
    passes: Callable
    settings_for: Callable | None = None   # Task 6 fills it


# ---- identity / cache -------------------------------------------------------
def _main_binary(path: Path) -> Path:
    if path.is_dir():
        for sub in sorted((path / 'Contents').glob('*')):
            hits = sorted(sub.glob('*.vst3')) if sub.is_dir() else []
            if hits: return hits[0]
        raise FileNotFoundError(f'No binary inside bundle {path}')
    return path


def plugin_identity(path) -> dict:
    binary = _main_binary(Path(path))
    st = binary.stat()
    h = hashlib.sha256()
    with open(binary, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return {'path': str(path), 'size': st.st_size, 'mtime_ns': st.st_mtime_ns,
            'sha256_16': h.hexdigest()[:16]}


def _cache_file(root) -> Path:
    return Path(root) / CALIBRATION_PATH


def _load(root) -> dict:
    try:
        data = json.loads(_cache_file(root).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(root, data: dict) -> None:
    target = _cache_file(root)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=target.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, target)
    except BaseException:
        try: os.unlink(tmp)
        except OSError: pass
        raise


def status_for(root, plugin_name: str) -> dict | None:
    return _load(root).get(plugin_name)


def ready(root, plugin_name: str) -> bool:
    e = status_for(root, plugin_name)
    return bool(e and e.get('status') == 'ready')


# ---- path resolution --------------------------------------------------------
def _resolve_path(name: str) -> str | None:
    try:
        plugins = json.loads(_INVENTORY.read_text(encoding='utf-8')).get('plugins', [])
    except (OSError, ValueError):
        plugins = []
    for p in plugins:
        if p.get('name') == name and p.get('path') and Path(p['path']).exists():
            return p['path']
    short = name.replace('FabFilter ', '')
    fallback = Path(f'{_VST3_DIR}/FabFilter {short}.vst3')
    return str(fallback) if fallback.exists() else None


def _default_host(root) -> str:
    return str((Path(root) / 'native/build/mastering-host_artefacts/Release/mastering-host.exe').resolve())


# ---- probing ----------------------------------------------------------------
def probe_texts(runner, host, plugin, sets, workdir) -> list[str]:
    """Render 0.1 s of silence with the given (index, value) sets; return display texts."""
    workdir = Path(workdir); workdir.mkdir(parents=True, exist_ok=True)
    src, dst = workdir / 'probe_in.wav', workdir / 'probe_out.wav'
    with wave.open(str(src), 'wb') as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(48000)
        w.writeframes(struct.pack('<hh', 0, 0) * 4800)
    res = runner(host, 'render', plugin=plugin, input_file=src, output_file=dst,
                 parameter_changes=list(sets))
    by_index = {int(c['index']): c for c in res.get('parameter_changes', [])}
    out = []
    for idx, _ in sets:
        c = by_index.get(int(idx))
        if c is None: raise ValueError(f'No readback for parameter {idx}')
        out.append(c.get('display_text') or c.get('text') or '')
    return out


# ---- Pro-Q 4 recipe ---------------------------------------------------------
_PROQ4_PARAMS = {'used': 'Band 1 Used', 'enabled': 'Band 1 Enabled', 'frequency': 'Band 1 Frequency',
                 'gain': 'Band 1 Gain', 'shape': 'Band 1 Shape', 'slope': 'Band 1 Slope',
                 'q': 'Band 1 Q', 'dynamic_range': 'Band 1 Dynamic Range',
                 'dynamics_auto': 'Band 1 Dynamics Auto', 'threshold': 'Band 1 Threshold'}
_PROBE_SHAPES = ('lowcut', 'highcut', 'bell', 'highshelf')
_PROBE_SLOPES = (12, 24)


def _proq4_cases() -> list[dict]:
    """One case per band, one parameter each: (param name, value, wanted text/number)."""
    cases = []
    for s in _PROBE_SHAPES:
        cases.append({'name': 'Shape', 'value': proq4.SHAPES[s], 'want': proq4.SHAPE_TEXT[s], 'kind': 'text'})
    for sl in _PROBE_SLOPES:
        cases.append({'name': 'Slope', 'value': proq4.SLOPES[sl], 'want': f'{sl} dB/oct', 'kind': 'text'})
    cases.append({'name': 'Q', 'value': proq4.q_normalized(2.0), 'want': 2.0, 'kind': 'q'})
    cases.append({'name': 'Dynamic Range', 'value': proq4.gain_normalized(-6.0), 'want': -6.0, 'kind': 'db'})
    cases.append({'name': 'Dynamics Auto', 'value': 1.0, 'want': 'Dynamics Manual', 'kind': 'text'})
    cases.append({'name': 'Threshold', 'value': proq4.threshold_normalized(-30.0), 'want': -30.0, 'kind': 'db'})
    return cases


def _proq4_probe(runner, host, plugin, workdir, inspect=None) -> dict:
    if inspect is None:
        inspect = runner(host, 'inspect', plugin=plugin)
    params = inspect.get('parameters', [])
    cases = _proq4_cases()
    sets = []
    for n, c in enumerate(cases, 1):
        c['index'] = proq4.index_of(params, f'Band {n} {c["name"]}')
        sets.append((c['index'], c['value']))
    texts = probe_texts(runner, host, plugin, sets, workdir)
    return {'cases': [{**c, 'text': t} for c, t in zip(cases, texts)]}


def _proq4_response(runner, host, plugin, workdir, maps) -> dict:
    return {}


def _proq4_passes(result: dict) -> bool:
    cases = (result.get('maps') or {}).get('cases') or []
    if not cases: return False
    try:
        proq4.verify_readback(
            [{'index': c['index'], 'want': c['want'], 'kind': c['kind']} for c in cases],
            [{'index': c['index'], 'text': c['text']} for c in cases])
    except ValueError:
        return False
    return True


PROQ4_RECIPE = Recipe('FabFilter Pro-Q 4', dict(_PROQ4_PARAMS), _proq4_probe, _proq4_response, _proq4_passes)


# ---- driver -----------------------------------------------------------------
def _stopped(stop) -> bool:
    if stop is None: return False
    return bool(stop.is_set() if hasattr(stop, 'is_set') else stop())


def _calibrate_one(recipe: Recipe, path: str, root, runner, host, timeout_s) -> dict:
    entry = {'status': 'needs_attention', 'identity': None, 'maps': None, 'response': None, 'reason': ''}
    try:
        entry['identity'] = plugin_identity(path)
        def timed(exe, cmd, **kw):
            return runner(exe, cmd, timeout=timeout_s, **kw)
        insp = timed(host, 'inspect', plugin=path)
        plist = insp.get('parameters', [])
        entry['parameters'] = {name: proq4.index_of(plist, name) for name in recipe.params.values()}
        if recipe.plugin_name == PROQ4_RECIPE.plugin_name:
            entry['inspect'] = {'name': insp.get('name', ''), 'parameters': plist}
        with tempfile.TemporaryDirectory(prefix='calibrate_') as wd:
            maps = recipe.probe(timed, host, path, wd, inspect=insp)
            entry['maps'] = maps
            entry['response'] = recipe.response(timed, host, path, wd, maps)
        if recipe.passes({'maps': entry['maps'], 'response': entry['response']}):
            entry['status'] = 'ready'
        else:
            entry['reason'] = 'Parameter readback did not match the expected mapping'
    except Exception as exc:  # timeouts, OS errors, host/JSON errors: never take the app down
        name = type(exc).__name__
        entry['status'] = 'needs_attention'
        entry['reason'] = (f'timeout after {timeout_s}s (plugin hung or shows a dialog)'
                           if 'Timeout' in name else f'{name}: {exc}')
    return entry


def calibrate_all(root, recipes, *, plugin_paths=None, runner=run_host, host=None,
                  timeout_s=120, progress=None, stop=None) -> dict:
    host = str(Path(host).resolve()) if host else _default_host(root)
    cache = _load(root)
    results: dict = {}
    for recipe in recipes:
        if _stopped(stop): break
        name = recipe.plugin_name
        path = (plugin_paths or {}).get(name) if plugin_paths is not None else _resolve_path(name)
        if not path or not Path(path).exists():
            entry = {'status': 'missing', 'identity': None, 'maps': None, 'response': None,
                     'reason': f'{name} was not found on this computer'}
        else:
            old = cache.get(name)
            try:
                same = bool(old and old.get('status') == 'ready' and old.get('identity') == plugin_identity(path))
            except OSError:
                same = False
            entry = old if same else _calibrate_one(recipe, path, root, runner, host, timeout_s)
        results[name] = entry
        cache[name] = entry
        _save(root, cache)
        if progress: progress(name, entry['status'])
    return results
