# Release-ready — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** For every album song, LEARNING says in plain words what was done, whether the file meets the DistroKid/Spotify audio requirements, what the spectrum check found, what could sound better and which installed plugin could help — and the Next step ends at "ready to upload". It also ships the four Learning follow-ups (instrumental by default, QC auto-retry/sort, print_failed, plain ▶ Play).

**Architecture:** Pure modules do the work: `release_rules` (one set of ✅/⚠/✖/ⓘ rules + QC sorting), `spectrum_check` (measured "weird frequencies" scan), `plugin_suggest` (installed-plugin map + structured fix proposals), `release_report` (builds and caches the per-song report, "What was done", "Could sound better"). `learning_state.next_step` gains the new steps; `learning_ui` shows the new rows and runs the report in a background worker; ALBUM reads the results for badges and a summary line.

**Tech Stack:** Python 3.10, numpy, scipy, soundfile, pyloudnorm, PySide6, Pillow (already used by `spectral_vision.py`), FFmpeg on PATH.

**Spec:** `docs/superpowers/specs/2026-12-07-release-ready-design.md` (read the "Settled after the builder check" section: it supersedes the tables above it where they differ).

## Global Constraints

- No new dependencies: only numpy, scipy, soundfile, pyloudnorm, PySide6, FFmpeg (and Pillow, already imported by `spectral_vision`).
- FR/EN for every user-facing string. Every row leads with ✅ / ⚠ / ✖ / ⓘ and a sentence; numbers come second. Every ⚠ says what it means and what to do (plugin + setting, or "nothing to do").
- Never write "approved". The pass text is exactly: EN "Meets DistroKid and Spotify audio requirements. Metadata, artwork and rights are checked by DistroKid when you upload." / FR "Respecte les exigences audio de DistroKid et Spotify. Les métadonnées, la pochette et les droits sont vérifiés par DistroKid à l’envoi."
- Never name a plugin that is not in `src/mastering_lab/plugin_inventory.json`. The inventory is read only, never refreshed.
- Work stays off the GUI thread (QThread workers; `threaded=False` runs them synchronously in tests).
- Results are cached by master sha256 (plus the settings they depend on).
- Thresholds live in `settings/learning_settings.json` under new sections `release` and `spectrum`; code holds only defaults in `learning_simulate.DEFAULT_SETTINGS`, coerced like `margins`.
- Peak thresholds (one set, used by QC sorting and the release row): ✅ true peak ≤ −0.95 dBTP; ⚠ between −0.95 and −0.5; ✖ above −0.5 dBTP or any positive sample peak.
- Always show the next step: every new state has a Next-step line with one action (or a "checking…" line while work runs).
- Tests: `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python -m pytest <files> -q`. Never run `tests/test_album_candidates.py` together with other files. Before Task 1, record the baseline: `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python -m pytest tests -q --ignore=tests/test_album_candidates.py -p no:cacheprovider 2>&1 | tail -n 120 > "$SCRATCH/baseline.txt"` (about 77 pre-existing failures). The suite must end with no failure that is not in the baseline.
- Version becomes `0.31.0`. When done and reviewed: fast-forward `main` to the branch and push (the owner asked for it).

## Review Focus

1. **v0.30.0 projects on first load** (masters with `needs_review`, songs with `no_vocal_stem`, stored verdicts). They must re-sort with no migration: accepted masters show a note, `no_vocal_stem` songs become instrumental ✅, and the existing car/mono verdicts are NOT invalidated by the new settings sections (Task 1 `test_new_sections_do_not_invalidate_verdicts`, Task 4 `test_old_no_vocal_stem_verdict_is_instrumental_pass`, Task 9 `test_v030_needs_review_loudness_only_reaches_ready`).
2. **Music mistaken for problems** — a sustained synth pad, a held bass note, a varied melody. They must give no finding (Task 6 `test_note_sequence_no_findings`, `test_held_bass_note_is_not_hum`).
3. **FFmpeg unavailable or a master that can't be decoded** while building the report. The song shows a plain error with "produce again", never "checking…" forever and never a crash (Task 7 `test_unreadable_master_gives_error_report`, Task 9 `test_report_error_is_a_step`).
4. **Plugin inventory missing or holding only some plugins.** Suggestions fall back down the list, then to generic wording plus "Re-scan plugins in the Plugins menu" (Task 5 `test_missing_inventory_is_generic_with_rescan_hint`).
5. **[Try again] after print_failed while ALBUM is busy, or the same song fails again.** No loop: the flag is honoured on the next batch, and a second failure lands on the same print_failed step with [Skip] still offered (Task 11 `test_request_reproduce_when_busy_only_flags`).

---

### Task 1: One set of release rules and QC sorting

**Files:**
- Create: `src/mastering_lab/release_rules.py`
- Modify: `src/mastering_lab/learning_simulate.py` (`DEFAULT_SETTINGS` gains `release`), `src/mastering_lab/learning_check.py` (`check_fingerprint`)
- Test: `tests/test_release_rules.py`

**Interfaces:**
- Produces:
  - `DEFAULT_SETTINGS['release'] = {'tp_ok_dbtp': -0.95, 'tp_block_dbtp': -0.5, 'lead_silence_s': 2.0, 'tail_silence_s': 10.0, 'min_length_s': 30.0, 'accept_lufs_min': -16.0, 'accept_lufs_max': -12.0, 'spotify_lufs': -14.0}`
  - `peak_verdict(true_peak_dbtp: float | None, sample_peak_dbfs: float | None, release: dict) -> str` — `'ok' | 'warn' | 'block'`; `None`/non-finite true peak → `'block'`.
  - `qc_sort(result: dict, release: dict | None = None) -> tuple[str, str | None]` — `('pass', None)` for `status == 'qc_pass'`; for `needs_review`: `('blocked', 'peak')` when `peak_verdict(output_true_peak_dbtp, output_sample_peak_dbfs)` is `'block'`; `('blocked', 'loudness')` when `output_lufs` is non-finite or outside `[accept_lufs_min, accept_lufs_max]`; else `('accepted', None)`. Any other status → `('blocked', 'unknown')`. `release=None` uses the defaults. Computed every time, never stored.
  - `evaluate(preflight: dict, release: dict) -> list[dict]` — rows `{'code', 'severity': 'ok'|'warn'|'block'|'note', 'fr', 'en'}` from `release_preflight.analyze_wav` output. Codes and severities: `format` (block unless container WAV/WAVEX, subtype PCM_16/PCM_24, rate ≥ 44100, 2 channels), `nonfinite` (block, only when > 0), `clipping` (block when `clipped_frames` > 0, i.e. analyze_wav's ≥ 0.9999), `true_peak` (`peak_verdict`), `not_measured` (block, only when `loudness` is None: "Couldn't measure loudness and true peak (FFmpeg)."), `silent` (block when the WAV is silent), `lead_silence` (note when > `lead_silence_s`), `tail_silence` (note when > `tail_silence_s`), `length` (note when < `min_length_s`: "Under 30 s: Spotify counts a play at 30 s."), `loudness` (always note when measured: "Spotify will turn it down 1.3 dB. Nothing to do." / "Spotify will turn it up about X dB (limited by peak)." with X = min(spotify_lufs − lufs, −1 − true_peak) clamped ≥ 0).
  - `overall(rows: list[dict]) -> str` — `'block'` if any block, else `'warn'` if any warn, else `'ok'`.
  - `format_rules(rows: list[dict], lang: str) -> str` — one line per row, `✅`/`⚠`/`✖`/`ⓘ` + text; when `overall(rows) != 'block'` the last line is the exact pass sentence from Global Constraints.
  - `release_settings(settings: dict) -> dict` — `settings.get('release')` merged over the defaults.
- `check_fingerprint(library, settings)` hashes `settings` **without** the `release` and `spectrum` keys.

- [ ] **Step 1: Write the failing tests** in `tests/test_release_rules.py`:

```python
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
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_release_rules.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `release_rules.py` with the signatures above, add the `release` section to `DEFAULT_SETTINGS`, and strip `release`/`spectrum` in `check_fingerprint`.
- [ ] **Step 4: Run** `PYTHONPATH=src python -m pytest tests/test_release_rules.py tests/test_learning_check.py tests/test_learning_simulate.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(release): one set of release rules and QC sorting`.

---

### Task 2: Auto Master retries once when it misses its own target

**Files:**
- Modify: `src/mastering_lab/auto_master.py` (`master_song`)
- Test: `tests/test_auto_master_retry.py`

**Interfaces:**
- Produces: `retry_plan(*, target_lufs, target_tp, measured_lufs, measured_tp, sample_peak, gain_db, render_tp) -> dict | None` (module-level, pure). Returns None when nothing is missed (|lufs − target| ≤ 1.0, tp ≤ target_tp, sample_peak ≤ 0). Otherwise `{'reason': 'loudness'|'peak'|'both', 'gain_db': gain_db + (target_lufs − measured_lufs) (when lufs finite; else gain_db), 'render_tp': render_tp − 0.5 when the peak missed, else render_tp}`. Gain clamped to [−30, 24].
- `master_song` result gains `qc_retry: {'reason', 'before': {'lufs', 'true_peak_dbtp', 'sample_peak_dbfs'}, 'after': {...}} | None`. The retry runs once, re-rendering through `_render_limited` with the planned gain and render_tp; `issues` are recomputed from the retry's measurements. The gain used by the first render is `limiter['gain_db']` on the limiter path, `target_lufs − input_i` on the linear path. A retry that still misses keeps today's behaviour (QC-REVIEW file, `needs_review`); `release_rules.qc_sort` sorts it later.

- [ ] **Step 1: Write the failing tests:**

```python
def test_retry_plan_values():
    from mastering_lab.auto_master import retry_plan
    kw = dict(target_lufs=-14.0, target_tp=-1.0, gain_db=3.0, render_tp=-1.2)
    assert retry_plan(measured_lufs=-14.5, measured_tp=-1.1, sample_peak=-1.3, **kw) is None
    p = retry_plan(measured_lufs=-15.6, measured_tp=-1.1, sample_peak=-1.3, **kw)
    assert p == {'reason': 'loudness', 'gain_db': 4.6, 'render_tp': -1.2}
    p = retry_plan(measured_lufs=-14.2, measured_tp=-0.7, sample_peak=-0.8, **kw)
    assert p['reason'] == 'peak' and p['render_tp'] == -1.7
    assert retry_plan(measured_lufs=-16.0, measured_tp=-0.7, sample_peak=0.1, **kw)['reason'] == 'both'

def test_master_song_retries_a_loudness_miss(tmp_path, monkeypatch):
    # Shift the first post-render measurement by -2.5 LU: the retry must run and pass.
    import numpy as np, soundfile as sf
    from mastering_lab import auto_master
    sr = 48000; t = np.arange(sr * 5) / sr
    s = .075 * np.sin(2 * np.pi * 220 * t)
    src = tmp_path / 'in.wav'; sf.write(src, np.column_stack([s, s]), sr, subtype='PCM_24')
    real, calls = auto_master._measure, []
    def fake(ffmpeg, path, *, stop=None):
        out = dict(real(ffmpeg, path, stop=stop)); calls.append(path)
        if len(calls) == 2:
            out['input_i'] = str(float(out['input_i']) - 2.5)
        return out
    monkeypatch.setattr(auto_master, '_measure', fake)
    r = auto_master.master_song(src, tmp_path / 'out')
    assert r['status'] == 'qc_pass'
    assert r['qc_retry']['reason'] == 'loudness'
    assert abs(r['qc_retry']['before']['lufs'] - r['qc_retry']['after']['lufs']) > 1.5
```

Also assert in the existing `test_real_wav_master_and_qc` path that a clean master has `qc_retry is None` (add one line to the new file's second test via a separate un-patched run, or a third test `test_clean_master_has_no_retry`).

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_auto_master_retry.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `retry_plan` and the single retry in `master_song`.
- [ ] **Step 4: Run** `PYTHONPATH=src python -m pytest tests/test_auto_master_retry.py tests/test_auto_master.py -q`. Expected: PASS (same as baseline for `test_auto_master.py`).
- [ ] **Step 5: Commit** `feat(master): one automatic QC retry with corrected gain/ceiling`.

---

### Task 3: Album release check, export and reuse use the same rules

**Files:**
- Modify: `src/mastering_lab/release_preflight.py` (tail-silence warning 3 s → 10 s; short-duration warning 10 s → 30 s; messages and `_issue_to_english` patterns updated to match), `src/mastering_lab/album_release_check.py`, `src/mastering_lab/album_export_review_ui.py`, `src/mastering_lab/album_delivery.py`, `src/mastering_lab/album_stem_pipeline.py` (`can_reuse_master`)
- Test: `tests/test_release_rules_album.py`; update the matching assertions in `tests/test_release_preflight.py` / `tests/test_album_export_review.py` only where they pin the old 3 s / 10 s numbers.

**Interfaces:**
- Consumes: `evaluate`, `overall`, `format_rules`, `qc_sort` (Task 1).
- `check_album_release(tracks, target, *, stop=None, progress=None, release=None)`: each measured row gains `row['rules'] = evaluate(report, release or defaults)` and its `status` comes from them: block → `'needs_review'`, warn or any note other than `loudness` → `'technical_pass_with_notes'`, else `'technical_pass'`. `format_album_release` prints `format_rules(row['rules'], 'fr')` instead of raw issues/warnings when `rules` exists.
- `ExportReviewDialog` details for a track show `format_rules(row['rules'], language)` when present.
- `export_album_masters(project, destination, *, stop=None, progress=None, release=None)`: a track is exportable when `qc_sort(result, release)[0] in ('pass', 'accepted')` and the WAV checks hold (status `needs_review` accepted is exportable).
- `can_reuse_master(row, ...)`: accepts `row['status']`/`result['status']` of `needs_review` when `qc_sort(result)[0] == 'accepted'`; returns False when `row.get('force_reproduce')` is truthy.

- [ ] **Step 1: Write the failing tests:**

```python
def test_export_accepts_loudness_only_review(tmp_path): ...
    # project with one track: status 'needs_review', result {'status': 'needs_review', 'file': <real 24-bit wav>,
    # 'output_lufs': -15.2, 'output_true_peak_dbtp': -1.0, 'output_sample_peak_dbfs': -1.3}
    # export_album_masters(project, tmp_path/'dest') succeeds and copies 1 file.
def test_export_refuses_peak_blocked_review(tmp_path): ...
    # same with output_true_peak_dbtp=-0.2 -> ValueError naming the song.
def test_release_check_status_from_rules(tmp_path, monkeypatch): ...
    # monkeypatch album_release_check.run_preflight to return a preflight dict with clipped_frames=2
    # -> row['status'] == 'needs_review' and any(r['code']=='clipping' for r in row['rules']);
    # with final_silence_seconds=5.0 and nothing else -> 'technical_pass'.
def test_reuse_accepted_review_and_force_flag(tmp_path): ...
    # build a reusable stems row as in tests/test_learning_stem_prints.py::_run, then set
    # row/result status 'needs_review' with output_lufs -15.0, tp -1.0, sample -1.2 -> can_reuse_master True;
    # output_true_peak_dbtp -0.2 -> False; row['force_reproduce']=True -> False.
```

Write these bodies in full (fixture helpers may be copied from `tests/test_learning_stem_prints.py`).
- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_release_rules_album.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the changes listed above.
- [ ] **Step 4: Run** `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python -m pytest tests/test_release_rules_album.py tests/test_release_preflight.py tests/test_album_export_review.py tests/test_learning_stem_prints.py -q`. Expected: PASS (or baseline failures only).
- [ ] **Step 5: Commit** `feat(album): release check, export and reuse share the release rules`.

---

### Task 4: Instrumental by default, print_failed, vocal skip

**Files:**
- Modify: `src/mastering_lab/stem_inspector.py` (`classify_stem` vocal keywords gain `'vox'`), `src/mastering_lab/album_stem_pipeline.py` (`master_stem_folder`), `src/mastering_lab/learning_check.py` (`REASON_TEXT`, `_NON_FAILING`, `check_song`, `apply_ratings`)
- Test: `tests/test_learning_vocal_followups.py`; update `tests/test_learning_stem_prints.py::test_print_failure_does_not_abort_master` (spec change: the status is now `print_failed`).

**Interfaces:**
- Pipeline: `render_stem_prints` is attempted **twice**; if both raise, the result holds `album_vocal_print: None, album_rest_print: None, album_vocal_status: 'print_failed', album_vocal_print_error: str(exc)` and the master still completes. `can_reuse_master` keeps such a master (no loop); only `force_reproduce` (Task 3) re-renders it.
- `check_song` vocal part:
  - `album_vocal_status == 'no_vocal_stem'` → car reason `'instrumental'`; `'all_vocal'` → `'a_cappella'`. Both are non-failing; the car state is then `'fail'` if any other failing reason (harsh, bass…) else `'pass'`; `vocal_db` None.
  - `'print_failed'` → car state `'no_vocal'`, reason `'print_failed'` (non-failing, no verdict), and the car row stores `print_error` = `album_vocal_print_error`.
- `apply_ratings(verdict, ratings, settings, *, vocal_skipped: bool = False)`: when `vocal_skipped` and the car row has `'print_failed'`, the car row becomes state `'pass'`/`'fail'` from its other reasons, `'print_failed'` is replaced by `'vocal_skipped'` (non-failing), and the status is decided as usual.
- `REASON_TEXT` new keys (FR/EN): `instrumental` — EN "Instrumental: no vocal stem found, vocal check not needed ✅ Has a vocal? Name its stem file with 'vocal' or 'vox' and produce again."; `a_cappella` — EN "A cappella: no music to compare against ✅"; `print_failed` — EN "Couldn't prepare the vocal check: {reason}." (UI formats `{reason}`); `vocal_skipped` — EN "vocal not checked (skipped)". `_NON_FAILING` gains all four.

- [ ] **Step 1: Write the failing tests:**

```python
def test_vox_is_vocal():
    from pathlib import Path
    from mastering_lab.stem_inspector import classify_stem
    assert classify_stem(Path('Vox.wav')) == 'vocals'

def test_old_no_vocal_stem_verdict_is_instrumental_pass(tmp_path):
    # row kind 'stems', result album_vocal_status 'no_vocal_stem', a readable master (sine), one analyzed
    # library entry whose car harsh/low are far above the master's -> check_song(...) with ratings 5/5:
    # car state 'pass', 'instrumental' in car reasons, verdict status 'pass'.

def test_a_cappella_passes(tmp_path):  # same with 'all_vocal' -> 'a_cappella', status 'pass'

def test_print_failed_blocks_verdict_until_skipped(tmp_path):
    # album_vocal_status 'print_failed', album_vocal_print_error 'disk full' -> car state 'no_vocal',
    # reasons[0] == 'print_failed', car['print_error'] == 'disk full', status 'incomplete';
    # apply_ratings(v, {'headphones': 5, 'earbuds': 5}, S, vocal_skipped=True) -> status 'pass',
    # 'vocal_skipped' in car reasons.

def test_pipeline_retries_prints_then_stores_print_failed(tmp_path):
    # like test_print_failure_does_not_abort_master with a renderer that fails every muted render:
    # r['album_vocal_status'] == 'print_failed', 'print boom' in r['album_vocal_print_error'],
    # the muted renderer was called at least 2 times; can_reuse_master(row) is True.

def test_pipeline_second_print_attempt_can_succeed(tmp_path):
    # renderer fails only the FIRST muted render -> r['album_vocal_status'] == 'ok'.
```

Write the bodies in full; reuse `_make_stems`, `_copy_master`, `_fixed_configs` from `tests/test_learning_stem_prints.py` and the library/verdict fixtures from `tests/test_learning_check.py`.
- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_vocal_followups.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement**, and change `test_print_failure_does_not_abort_master` to assert `r['album_vocal_status'] == 'print_failed'`.
- [ ] **Step 4: Run** `PYTHONPATH=src python -m pytest tests/test_learning_vocal_followups.py tests/test_learning_stem_prints.py tests/test_learning_check.py tests/test_stem_inspector.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(learning): instrumental/a cappella pass, print_failed with skip`.

---

### Task 5: Plugin suggestions and structured fix proposals

**Files:**
- Create: `src/mastering_lab/plugin_suggest.py`
- Test: `tests/test_plugin_suggest.py`

**Interfaces:**
- `normalize(name: str) -> str` — lower case; remove spaces, hyphens, underscores-suffix `_x64`; drop leading `fabfilter` / `izotope`. `'FabFilter Pro-Q 4' -> 'proq4'`, `'soothe2_x64' -> 'soothe2'`.
- `load_installed(path: Path | None = None) -> list[str] | None` — display names from `plugin_inventory.json` (`plugins[*].name`), bundle and file entries with the same name counted once, order kept. None when the file is missing or unreadable.
- `PLUGIN_MAP: dict[str, list[str]]` (code → ordered candidates, spec "Starting map"): `resonance`, `hum`, `dc_offset`, `rumble`, `ultrasonic` → `['Pro-Q 4', 'TDR Nova']`; `many_resonances`, `harsh`, `earbuds_harsh` → `['soothe2', 'Pro-Q 4']`; `sibilance` → `['Pro-DS', 'Nectar 4 DeEsser']`; `vocal_buried` → `['Pulsar Vocal Studio', 'Nectar 4', 'Pro-Q 4']`; `bass_swell` → `['Pro-MB', 'Pro-Q 4']`; `thin_bass` → `['Saturn 2', 'Nectar 4 Saturation']`; `peak` → `['Pro-L 2']`.
- `pick(code: str, installed: list[str] | None) -> str | None` — first candidate whose normalized name is a substring of an installed normalized name; returns the **installed** display name. Never a name not in `installed`.
- `ACTIONS` vocabulary with bounds: `highpass {freq_hz 10–200, slope_db_oct 6–48}`, `lowpass {freq_hz 12000–22000, slope_db_oct 6–48}`, `notch {freq_hz 20–20000, q 1–30, gain_db −24–0}`, `dynamic_notch {freq_hz 20–20000, q 1–30, gain_db −12–0}`, `bell {freq_hz 20–20000, q 0.3–10, gain_db −6–6}`, `resonance_suppress {low_hz, high_hz 20–20000, depth 0–10}`, `deess {freq_hz 2000–12000, range_db 0–12}`, `gain {gain_db −6–6}`, `multiband_compress {low_hz, high_hz 20–20000, range_db 0–12}`, `saturate {low_hz, high_hz 20–20000, drive_db 0–12}`, `limit {ceiling_dbtp −3–−0.5}`, `none {}`.
- `validate_proposal(p: dict) -> bool` — known action, exactly that action's params, all finite and within bounds, `severity in ('block','warn','note')`, `target` a non-empty string.
- `suggest(code: str, installed: list[str] | None, *, target: str = 'master', severity: str = 'warn', evidence: dict | None = None, **values) -> dict` — returns `{'fr', 'en', 'proposal'}`. `proposal` = `{'code', 'target', 'plugin': pick(...) or None, 'action', 'params', 'evidence', 'severity'}` and must pass `validate_proposal`. Settings per code (spec table): `dc_offset` highpass 10 Hz/12; `rumble` highpass 25 Hz/24; `hum` notch at `freq_hz` (50/60), Q 20, −12 dB (text lists the harmonics); `resonance` dynamic_notch `freq_hz`, Q 8, −4 dB; `many_resonances` resonance_suppress 2000–8000, depth 5; `ultrasonic` lowpass 20000/24; `harsh`/`earbuds_harsh` resonance_suppress 2000–5000 depth 4 (or Pro-Q 4 dynamic bell −2 dB at 3.5 kHz when picked plugin is Pro-Q 4); `sibilance` deess 6500 Hz, 4 dB; `vocal_buried` bell 3000 Hz Q 1 +1.5 dB on target `vocals` ("…or raise the vocal 1 dB"); `bass_swell` multiband_compress 40–150 Hz range 3 dB on target `bass`; `thin_bass` saturate 80–250 Hz drive 3 dB on target `bass`; `peak` limit −1.0. With no plugin picked the text is generic ("an EQ notch at 3.2 kHz…"); with `installed is None` it adds "Re-scan plugins in the Plugins menu." / "Analyse à nouveau les plugins dans le menu Plugins.".

- [ ] **Step 1: Write the failing tests:**

```python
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
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_plugin_suggest.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `plugin_suggest.py`.
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(release): installed-plugin suggestions as structured fix proposals`.

---

### Task 6: Spectrum check ("weird frequencies")

**Files:**
- Create: `src/mastering_lab/spectrum_check.py`
- Modify: `src/mastering_lab/learning_simulate.py` (`DEFAULT_SETTINGS['spectrum']`)
- Test: `tests/test_spectrum_check.py`

**Interfaces:**
- `DEFAULT_SETTINGS['spectrum'] = {'dc_max': 0.001, 'rumble_below_hz': 20.0, 'rumble_rel_db': -30.0, 'hum_prominence_db': 10.0, 'hum_min_harmonics': 2, 'hum_presence': 0.5, 'hum_quiet_fraction': 0.10, 'res_min_hz': 150.0, 'res_max_hz': 16000.0, 'res_prominence_db': 12.0, 'res_max_width_oct': 0.1667, 'res_min_seconds': 2.0, 'res_presence': 0.6, 'res_max_findings': 5, 'res_many_count': 3, 'cutoff_min_hz': 15000.0, 'cutoff_max_hz': 20000.0, 'cutoff_drop_db': 30.0, 'cutoff_width_hz': 500.0, 'ultrasonic_hz': 20000.0, 'ultrasonic_rel_db': -40.0, 'active_floor_dbfs': -60.0}` (all numbers so `coerce_settings` handles them).
- `scan_spectrum(path: str | Path, spectrum: dict) -> dict` — `{'sample_rate', 'duration_s', 'findings': [finding, ...]}`; whole file, read in blocks (bounded memory), mono sum for the spectrum, per-channel mean for DC. Raises `ValueError` for unreadable/too-short audio.
- `finding = {'code', 'severity': 'warn'|'note'|'block', 'freq_hz': float | None, 'times': [[start_s, end_s], ...] (≤ 3, merged ranges), 'prominence_db': float | None, 'fr', 'en'}` with codes `dc_offset`, `rumble`, `hum`, `resonance` (≤ `res_max_findings`, strongest first), `many_resonances` (when more than `res_many_count` resonances fall in 2–8 kHz; replaces those), `lossy_cutoff` (note), `ultrasonic` (only when sample rate ≥ 44100 and Nyquist > `ultrasonic_hz`). Text is the plain sentence from the spec table, e.g. EN "A tone rings at 3.2 kHz (0:42–1:10)." — no plugin names here (Task 7 adds suggestions).
- Algorithm (fixed by the spec, details left to you): STFT with a Hann window giving ≤ 6 Hz bins (n_fft 8192 at 44.1/48 kHz, hop n_fft/2); "active" frames have RMS above `active_floor_dbfs`. A resonance candidate is a bin whose level exceeds a smoothed spectrum (median over ±1/3 octave) by ≥ `res_prominence_db`, whose −6 dB width is ≤ `res_max_width_oct`, whose frequency stays within ±1 bin, which is present in ≥ `res_presence` of active frames and lasts > `res_min_seconds`, and whose level standard deviation over those frames is lower than half that of the surrounding 1/3-octave band. Hum = a stationary narrow peak at 50 or 60 Hz (±1 bin) with ≥ `hum_min_harmonics` harmonics also prominent ≥ `hum_prominence_db`, present in > `hum_presence` of active frames **and** in the quietest `hum_quiet_fraction` of active frames. Resonances within ±1 bin of a hum harmonic are dropped. Cutoff = the highest frequency in [`cutoff_min_hz`, `cutoff_max_hz`] where the long-term spectrum drops > `cutoff_drop_db` within `cutoff_width_hz`.
- CLI: `python -m mastering_lab.spectrum_check <wav> [...]` prints each file's findings as `severity code freq times prominence` (used by Task 12).

- [ ] **Step 1: Write the failing tests** (fixtures built in the test with numpy/scipy, 48 kHz stereo, 20 s, pink noise at about −20 dBFS RMS via `scipy.signal.lfilter` on white noise with a fixed seed):

```python
S = DEFAULT_SETTINGS['spectrum']
def test_pink_noise_is_clean(tmp_path):       assert scan(_wav(tmp_path, pink()))['findings'] == []
def test_note_sequence_no_findings(tmp_path):  # 40 notes of 0.5 s, C major scale over 3 octaves, on pink noise
    assert [f for f in scan(...)['findings'] if f['severity'] != 'note'] == []
def test_held_bass_note_is_not_hum(tmp_path):  # a 60 Hz + 120 Hz + 180 Hz chord, only in the loud half; quiet half is pink only
    assert not any(f['code'] == 'hum' for f in scan(...)['findings'])
def test_ringing_tone_found_with_time(tmp_path):  # pink + 3200 Hz sine at -26 dBFS from 6 s to 16 s
    f = next(f for f in scan(...)['findings'] if f['code'] == 'resonance')
    assert abs(f['freq_hz'] - 3200) <= 6 and f['severity'] == 'warn'
    assert f['times'][0][0] == pytest.approx(6, abs=1) and f['times'][0][1] == pytest.approx(16, abs=1)
    assert '3.2 kHz' in f['en']
def test_mains_hum_found(tmp_path):            # 60/120/180 Hz at -40 dBFS throughout, pink at -20 dBFS
    assert any(f['code'] == 'hum' and abs(f['freq_hz'] - 60) <= 6 for f in scan(...)['findings'])
    assert not any(f['code'] == 'resonance' and abs(f['freq_hz'] - 180) <= 6 for f in scan(...)['findings'])
def test_dc_offset_found(tmp_path):            # pink + 0.01 constant
def test_rumble_found(tmp_path):               # pink + 10 Hz sine at -12 dBFS
def test_lossy_cutoff_is_a_note(tmp_path):     # pink low-passed with butter(16, 16000, fs=48000, output='sos')
    f = next(f for f in scan(...)['findings'] if f['code'] == 'lossy_cutoff')
    assert f['severity'] == 'note' and 15500 <= f['freq_hz'] <= 16500
def test_ultrasonic_found(tmp_path):           # pink + 22 kHz sine at -20 dBFS
def test_many_resonances_grouped(tmp_path):    # 5 steady tones at 2.5/3.5/4.5/5.5/6.5 kHz
    codes = [f['code'] for f in scan(...)['findings']]
    assert 'many_resonances' in codes and codes.count('resonance') <= 1
def test_unreadable_raises(tmp_path):          # a text file named x.wav -> ValueError
```

Write the bodies in full (`scan = lambda p: scan_spectrum(p, S)`).
- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_spectrum_check.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `spectrum_check.py` and the settings section.
- [ ] **Step 4: Run** `PYTHONPATH=src python -m pytest tests/test_spectrum_check.py tests/test_learning_simulate.py -q`. Expected: PASS, and the file runs in under 60 s.
- [ ] **Step 5: Commit** `feat(release): measured spectrum check on the master`.

---

### Task 7: The per-song release report, picture and cache

**Files:**
- Create: `src/mastering_lab/release_report.py`
- Modify: `src/mastering_lab/spectral_vision.py` (add markers)
- Test: `tests/test_release_report.py`

**Interfaces:**
- Consumes: `release_preflight.run_preflight`, `release_rules.evaluate`/`release_settings`, `spectrum_check.scan_spectrum`, `plugin_suggest.suggest`/`load_installed`, `spectral_vision.spectrogram_image`.
- `spectral_vision.mark_findings(canvas: Image.Image, findings: list[dict], *, sample_rate: int, duration_s: float, width=640, height=256) -> Image.Image` — draws, for each finding with a `freq_hz` inside the drawn range, a marker at that frequency over its time ranges with a short label ("3.2 kHz"). Uses the same geometry as `spectrogram_image` (factor it into one helper `_freq_y(hz, sample_rate, height)`; do not change existing output).
- `REPORT_VERSION = 1`
- `report_key(settings: dict) -> str` — sha256 of `REPORT_VERSION`, `settings['release']`, `settings['spectrum']`.
- `build_report(master_path, master_hash: str, settings: dict, cache_dir: Path, *, installed=..., preflight_fn=run_preflight) -> dict` →
  `{'master_hash', 'key', 'rules': [...], 'spectrum': [finding + {'suggestion': {'fr','en'}}...], 'png': str | None, 'proposals': [proposal...], 'error': None}`. Spectrum ⚠/✖ findings get `suggest(code, installed, freq_hz=..., evidence={'times', 'prominence_db'}, severity=...)`; notes (`lossy_cutoff`) get no proposal. The PNG is written to `cache_dir / f'{master_hash[:16]}-spectrum.png'`. Any exception (decode, FFmpeg missing) returns the same shape with `rules: [], spectrum: [], png: None, proposals: [], error: str(exc)`. `installed` defaults to `load_installed()`.
- `report_for(state: dict, track_path: str, master_hash: str, key: str) -> dict | None` and `store_report(state, track_path, report)` — stored at `state['release'][track_path]`; current only when both hash and key match.

- [ ] **Step 1: Write the failing tests:**

```python
def test_report_for_clean_master(tmp_path):
    # 35 s pink-noise master at about -14 LUFS, 24-bit 48 kHz, peak well under -1 dBTP;
    # r = build_report(p, 'h'*64, DEFAULT_SETTINGS_copy, tmp_path/'cache', installed=INV)
    assert r['error'] is None and overall(r['rules']) == 'ok'
    assert r['spectrum'] == [] and r['proposals'] == [] and Path(r['png']).is_file()
def test_report_resonance_has_suggestion_and_proposal(tmp_path):
    # same + 3200 Hz tone -> one spectrum item with suggestion en containing 'Pro-Q 4',
    # r['proposals'][0]['action'] == 'dynamic_notch' and validate_proposal(...) is True
def test_unreadable_master_gives_error_report(tmp_path):
    r = build_report(tmp_path/'missing.wav', '', S, tmp_path/'c', installed=INV)
    assert r['error'] and r['rules'] == [] and r['png'] is None
def test_cache_by_hash_and_settings():
    # store_report then report_for(same hash, same key) -> report; other hash -> None;
    # report_key differs when settings['spectrum']['res_prominence_db'] changes; does NOT change for margins.
def test_markers_keep_canvas_size(tmp_path):
    # mark_findings(spectrogram_image(p), [{'freq_hz': 3200.0, 'times': [[6, 16]], 'code': 'resonance'}],
    # sample_rate=48000, duration_s=20.0).size == spectrogram_image(p).size, and pixels differ
```

`build_report` calls `preflight_fn(master_path, write_report=False)`; the tests use the real default (FFmpeg is on PATH here). Write the bodies in full.
- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_release_report.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `PYTHONPATH=src python -m pytest tests/test_release_report.py tests/test_spectral_vision.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(release): per-song release report with marked spectrogram, cached by hash`.

---

### Task 8: "What was done" and "Could sound better"

**Files:**
- Modify: `src/mastering_lab/release_report.py`
- Test: `tests/test_release_texts.py`

**Interfaces:**
- `what_was_done(result: dict) -> list[tuple[str, str]]` — (fr, en) items, in this order, each only when its field exists and applies: cleanup (`album_auto_de_sizzle` non-empty → "Automatic cleanup tamed harsh passages on: <stem names>"); group gains (`album_ai_decisions` / selected candidate's report group gains → "vocal +1.5 dB, drums −1.0 dB", only non-zero ones); saturation (`album_stem_saturation` → stems); de-sizzle (`album_stem_de_sizzle` → stems); chosen mix (`album_selected_candidate` → "Chosen mix: punchy"); Auto Master ("Auto Master: gain +3.2 dB, limiter caught peaks up to 2.1 dB, result −14.1 LUFS / −1.2 dBTP" — gain from `limiter.gain_db` or `output_lufs − input_lufs`; the limiter clause only when `ffmpeg_normalization_mode == 'limiter'`, its amount = `input_true_peak_dbtp + gain − output_true_peak_dbtp` when positive); QC retry (`qc_retry` → "Missed its loudness target once; re-mastered automatically: −15.8 → −14.1 LUFS"). Never "unknown": read the real keys from a current `settings/album_project.json` result and from `album_stem_pipeline.master_stem_folder` before writing the mapping.
- `could_sound_better(verdict: dict | None, report: dict | None, ratings: dict, installed, *, pass_stars: int) -> list[dict]` — at most 5 items `{'fr', 'en', 'proposal'}`, most important first: verdict car/mono failing reasons (`vocal_buried`, `harsh`, `harsh_beyond_library`, `bass_swell`, `bass_beyond_library`, `mono_phase`, `mono_loss`, `mono_vocal_drop`), then spectrum ⚠ findings (from `report['spectrum']`, reusing their suggestion), then notes `earbuds_harsh`, `thin_bass`, then a rating below `pass_stars` ("You rated it 3★ on earbuds: listen for what bothers you…", proposal action `none`). Codes map to `plugin_suggest.suggest` with targets: `vocal_buried` → `vocals`, `bass_swell`/`bass_beyond_library`/`thin_bass` → `bass`, others `master`; mono codes use action `none` with plain advice from `REASON_TEXT`. Duplicate codes collapse into one item.

- [ ] **Step 1: Write the failing tests:**

```python
def test_what_was_done_skips_missing_fields():
    assert what_was_done({}) == []
    items = what_was_done({'album_selected_candidate': 'punchy', 'ffmpeg_normalization_mode': 'limiter',
        'limiter': {'gain_db': 3.2}, 'input_lufs': -17.3, 'input_true_peak_dbtp': 0.9,
        'output_lufs': -14.1, 'output_true_peak_dbtp': -1.2,
        'qc_retry': {'reason': 'loudness', 'before': {'lufs': -15.8}, 'after': {'lufs': -14.1}}})
    en = ' | '.join(e for _, e in items)
    assert 'punchy' in en and '+3.2 dB' in en and '-14.1 LUFS' in en.replace('−', '-') and '15.8' in en
    assert 'unknown' not in en.lower()

def test_could_sound_better_order_limit_and_installed_only():
    verdict = {'rows': {'car': {'reasons': ['vocal_buried', 'harsh']}, 'mono': {'reasons': ['mono_loss']},
               'phone': {'notes': ['thin_bass']}, 'earbuds_sim': {'notes': ['earbuds_harsh']}}}
    report = {'spectrum': [{'code': 'resonance', 'severity': 'warn', 'freq_hz': 3200.0, 'times': [[42, 70]],
              'prominence_db': 14.0, 'suggestion': {'fr': 'x', 'en': 'A tone rings at 3.2 kHz…'}}]}
    items = could_sound_better(verdict, report, {'headphones': 5, 'earbuds': 3}, INV, pass_stars=4)
    assert len(items) == 5
    assert items[0]['proposal']['code'] == 'vocal_buried' and items[0]['proposal']['target'] == 'vocals'
    assert 'Nectar 4' in items[0]['en'] and 'Pulsar' not in items[0]['en']
    assert all(validate_proposal(i['proposal']) for i in items)

def test_nothing_to_improve_is_empty():
    assert could_sound_better({'rows': {}}, {'spectrum': []}, {'headphones': 5, 'earbuds': 5}, INV, pass_stars=4) == []
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_release_texts.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command. Expected: PASS.
- [ ] **Step 5: Commit** `feat(release): plain "what was done" and "could sound better" lists`.

---

### Task 9: Next step to "ready to upload"

**Files:**
- Modify: `src/mastering_lab/learning_state.py`
- Test: `tests/test_learning_state_release.py`; update `tests/test_learning_state.py` where it pins the removed `no_vocal_stem` / `needs_review` steps and the old `done` text (spec change).

**Interfaces:**
- Consumes: `qc_sort`, `overall` (Task 1); `report_for` (Task 7).
- State helpers: `set_vocal_skipped(state, track_path, skipped: bool)`, `vocal_skipped(state, track_path) -> bool` (`state['vocal_skipped'][track_path]`, survives re-renders); `mark_spectrum_seen(state, master_hash)`, `spectrum_seen(state, master_hash) -> bool` (`state['spectrum_seen'][master_hash]`). `load_state` makes these dicts (and `release`) exist.
- `next_step(library, project, state, *, analyzing, hashes, fingerprint=None, report_key: str | None = None)`. Order after the existing `reproduce` and `add_stems` steps:
  1. `print_failed` (replaces the `no_vocal_stem` step): first track whose car row has `print_failed` and is not skipped → EN "Couldn't prepare Song {n}'s vocal check: {reason}." action `print_failed`.
  2. `play_rate`, then the NOT YET loop, unchanged.
  3. `report_key is None` → skip 4–6 (old callers keep today's behaviour up to `done`).
  4. A track with no current report → code `release_checking`, action None, EN "Checking Song {n} for upload… you can keep working.". A report with `error` → code `release_error`, action `reproduce`, EN "Couldn't check Song {n} for upload ({error}). Produce it again on the ALBUM tab.".
  5. `release_blocked`, action `go_album`, first track with `overall(rules) == 'block'` or `qc_sort(result)[0] == 'blocked'` or a spectrum finding with severity `block`. Peak/clipping text (spec settled #2): EN "Song {n}: true peak too high for streaming, even after an automatic retry. The mix peaks too hard before mastering: lower the loudest group on the ALBUM tab (or use Pro-L 2 on it), then produce again." (name Pro-L 2 only if installed — take `installed` from `plugin_suggest.load_installed()` once per call). Loudness-blocked: "…loudness is far from the target ({lufs} LUFS)…". Other rule blocks: the row's own text + "Produce it again on the ALBUM tab.".
  6. `review_spectrum`, action `review_spectrum`, first track with a ⚠ finding whose master hash is not `spectrum_seen`: EN "Song {n} has {first finding's plain words} Look at it: ▶ / picture. Suggested fix: {plugin or generic}."
  7. `done` (now "ready"): EN "All {n} songs are ready to upload. Next: Check & export on the ALBUM tab." (singular form for 1), action `go_album`.
  The old `needs_review` step is removed (QC sorting replaces it).
- `song_status(track, master_hash, verdict, *, report=None, vocal_skipped=False)` adds `'ready'` (verdict pass and report present, no block), `'release_blocked'`, `'print_failed'`, `'checking'` (verdict pass, report missing), `'instrumental'` is not a status (it passes). `'no_vocal_stem'` is no longer returned.
- `ready_summary(project, statuses: dict, blocked_reasons: dict[str, tuple[str, str]]) -> tuple[str, str]` — EN "Ready to upload: 3 of 4 · Song 2: true peak too high" (the first blocked song's short reason; with none, just the count).

- [ ] **Step 1: Write the failing tests** (reuse `_lib`, `_proj`, `_row`, `_state`, `_rated`, `_verdict` from `tests/test_learning_state.py` by importing them):

```python
def test_order_print_failed_before_rating(): ...      # car ['print_failed'] unrated -> code 'print_failed'
def test_skip_moves_past_print_failed(): ...          # set_vocal_skipped + verdict pass -> not 'print_failed'
def test_release_checking_then_ready(): ...            # pass verdict, report_key='k', no report -> 'release_checking', action None;
                                                        # store_report(clean report) -> 'done', 'ready to upload' in en
def test_release_blocked_peak_text_no_produce_loop(): ... # rules with true_peak block -> 'release_blocked', action 'go_album',
                                                        # 'retry' in en, 'Produce again' button text not used (action != 'reproduce')
def test_v030_needs_review_loudness_only_reaches_ready(): ...  # row status needs_review, output_lufs -15.2, tp -1.0 -> 'done'
def test_review_spectrum_once_per_master(): ...       # warn finding -> 'review_spectrum'; mark_spectrum_seen(h) -> 'done'
def test_report_error_is_a_step(): ...                # report error 'FFmpeg missing' -> 'release_error', action 'reproduce'
def test_without_report_key_old_behaviour(): ...      # report_key None + pass verdict -> 'done'
def test_ready_summary(): ...                          # 4 songs, 3 ready, one blocked peak -> en == 'Ready to upload: 3 of 4 · Song 2: true peak too high'
def test_all_new_steps_bilingual(): ...               # every step above has fr != en, both non-empty
```

Write the bodies in full. Update the old tests that expect `no_vocal_stem`/`needs_review` steps or the old `done` wording.
- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_state_release.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `PYTHONPATH=src python -m pytest tests/test_learning_state_release.py tests/test_learning_state.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(learning): next step runs to "ready to upload"`.

---

### Task 10: LEARNING page — new rows, report worker, buttons, ▶ Play fix

**Files:**
- Modify: `src/mastering_lab/learning_ui.py`, `src/mastering_lab/learning_ui_text.py`
- Test: `tests/test_learning_ui_release.py`

**Interfaces:**
- Consumes: Tasks 4, 7, 8, 9.
- `LearningPage(root, parent=None, *, threaded=True, report_fn=None)` — `report_fn` defaults to `release_report.build_report` (tests inject a fake).
- New signal `reproduceRequested = Signal(str)` (track path), emitted by [Try again].
- `ReleaseReportWorker(QThread)` with `item = Signal(str, object)` (track path, report) and `done = Signal()`; started from `refresh()` and after a check finishes, for produced tracks whose report is missing or stale (`report_for(... report_key(self.settings))`); stores each report with `store_report` and `_save_state()`. One worker at a time; stopped in `shutdown()`.
- `_TrackBlock` additions (all FR/EN through `TEXT`):
  - `release_label` — "Spotify & DistroKid" row: `format_rules(rules, lang)` or "checking…" while missing or the report error text.
  - `spectrum_label` + `spectrum_picture_button` (opens the PNG with `QDesktopServices.openUrl`) + `spectrum_seen_button` [Got it] (calls `mark_spectrum_seen(state, master_hash)`, saves, updates; visible only while ⚠ findings are unseen). Lines: ✅ "No weird frequencies found." or one line per finding: icon + plain words + suggestion.
  - `done_toggle` (checkable `QPushButton` "What was done ▸/▾") + `done_label` (hidden until toggled), from `what_was_done(track['result'])`.
  - `better_label` — "Could sound better" list from `could_sound_better(...)`, hidden when empty. When the list (verdict + report present) changes, store it at `state['proposals'][track_path] = {'master_hash', 'items': [proposal...]}`.
  - `retry_button` [Try again] and `skip_vocal_button` [Skip the vocal check for this song], visible only when the car row has `print_failed` (not skipped). Skip → `set_vocal_skipped(state, path, True)`, re-apply `apply_ratings(..., vocal_skipped=True)` to the stored verdict, save, update.
  - Car row text uses the new reasons (instrumental / a cappella ✅, `print_failed` with its `print_error`, "vocal not checked (skipped)").
  - The `needs_review_detail` line is replaced: accepted masters show the loudness note from the release row (no QC wording); blocked ones show nothing extra (the Next step explains).
- ▶ Play: in `_render_car_controls`, the `plain` button is enabled whenever the master file exists (condition `source in ('song', 'plain') or current is not None`).
- `_compute_next` passes `report_key=report_key(self.settings)`. `_on_next` handles `print_failed` (emit `reproduceRequested(track)` and `openAlbum`) and `review_spectrum` (scroll to the block's spectrum row). The skip button in the Next bar is shown for `tick_targets` (today's text) and for `print_failed` (text "Skip the vocal check for this song").
- `_statuses()` passes `report` and `vocal_skipped` to `song_status`; `statusChanged` payload gains `'summary': ready_summary(...)`.
- `ACTIONS` gains `print_failed` ('Réessayer', 'Try again') and `review_spectrum` ('Voir ↓', 'Show it ↓'). `ALBUM_ACTIONS` is unchanged: `release_blocked` uses action `go_album` and `release_error` uses `reproduce`, both already in it.

- [ ] **Step 1: Write the failing tests** (offscreen Qt, `threaded=False`, a tmp root with `settings/album_project.json` holding one stems track whose result points at a real short WAV master, a library with one analyzed entry, and `report_fn` returning a canned report):

```python
def test_plain_play_enabled_without_references(tmp_path, qapp): ...
    # empty library -> block.play_button.isEnabled() is True
def test_release_rows_render(tmp_path, qapp): ...
    # canned clean report -> 'Meets DistroKid and Spotify audio requirements' in block.release_label.text() (lang 'en')
    # and 'No weird frequencies' in block.spectrum_label.text()
def test_got_it_marks_seen(tmp_path, qapp): ...
    # report with a warn finding -> page.next_step.code == 'review_spectrum', button visible;
    # click -> spectrum_seen(state, hash) and next step code != 'review_spectrum'
def test_print_failed_try_again_and_skip(tmp_path, qapp): ...
    # result album_vocal_status 'print_failed' -> next code 'print_failed'; next button emits reproduceRequested(path);
    # clicking block.skip_vocal_button stores vocal_skipped and the car text contains 'skipped'
def test_what_was_done_folds(tmp_path, qapp): ...
    # done_label hidden; toggle -> visible and contains 'Chosen mix'
def test_report_worker_runs_once_per_hash(tmp_path, qapp): ...
    # report_fn call count is 1 after two refresh() calls with the same master
def test_statuses_payload_has_summary(tmp_path, qapp): ...
```

Write the bodies in full, using the fixtures style of `tests/test_learning_ui.py`.
- [ ] **Step 2: Run** `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python -m pytest tests/test_learning_ui_release.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python -m pytest tests/test_learning_ui_release.py tests/test_learning_ui.py tests/test_learning_wiring.py -q`. Expected: PASS (update old UI tests only where they pin the removed `needs_review_detail` text or the old ▶ Play condition).
- [ ] **Step 5: Commit** `feat(learning): release report rows, Got it, Try again / Skip, plain Play fix`.

---

### Task 11: ALBUM badges, summary line, Try again wiring

**Files:**
- Modify: `src/mastering_lab/album_studio_ui.py`, `src/mastering_lab/desktop.py`
- Test: `tests/test_album_release_ready.py`

**Interfaces:**
- `LEARNING_BADGES` gains `'ready': ('✅ Prête à envoyer', '✅ Ready to upload')`, `'release_blocked': ('✖ Pas prête', '✖ Not ready')`, `'print_failed': ('• Voix non vérifiée', '• Vocal check failed')`, `'checking': ('• Vérification…', '• Checking…')`; `'no_vocal_stem'` entry removed. `LEARNING_ALBUM_FIXES = ('fix_mix', 'release_blocked')`.
- `set_learning_status(status, next_step, summary=None)` — `summary` (fr, en) is shown in a new `ready_summary_label` next to "✓ Check & export" with a "Go to LEARNING" link; hidden when None.
- `_card_status(track)` for `needs_review`: `qc_sort(result)` → accepted: ('Master accepté (note)', 'Master accepted (note)') green; blocked: ('Crêtes trop fortes', 'Peaks too high') red.
- `request_reproduce(track_path: str)` — sets `track['force_reproduce'] = True`, saves, and starts the batch (`_run`) when not busy; when busy it only flags (the next batch honours it). The batch item handler clears `force_reproduce` when it stores a new result.
- `_export_album` passes `release=release_settings(load_settings(self.root))`.
- `desktop.py`: `learning.reproduceRequested` → `album.request_reproduce`; `_learning_status_changed` passes `payload.get('summary')`.

- [ ] **Step 1: Write the failing tests** (offscreen, an `AlbumStudioPage` on a tmp root as in `tests/test_learning_wiring.py`):

```python
def test_summary_line_shown(tmp_path, qapp): ...
    # page.set_learning_status({...}, step, ('Prêt…', 'Ready to upload: 3 of 4 · Song 2: true peak too high'))
    # -> ready_summary_label visible and text contains '3 of 4' (lang en)
def test_card_status_sorts_needs_review(tmp_path, qapp): ...
    # accepted -> 'accepted' in text; peak-blocked -> 'Peaks too high'
def test_request_reproduce_when_busy_only_flags(tmp_path, qapp, monkeypatch): ...
    # monkeypatch page._busy -> True and page._run -> fail if called; request_reproduce(path) sets force_reproduce
def test_request_reproduce_runs_batch_when_idle(tmp_path, qapp, monkeypatch): ...
    # page._run replaced by a recorder -> called once
def test_desktop_wires_try_again(): ...
    # source-level: 'reproduceRequested.connect' and 'request_reproduce' in desktop.py
```

- [ ] **Step 2: Run** `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python -m pytest tests/test_album_release_ready.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `PYTHONPATH=src QT_QPA_PLATFORM=offscreen python -m pytest tests/test_album_release_ready.py tests/test_learning_wiring.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(album): ready-to-upload badges and summary, Try again wiring`.

---

### Task 12: Acceptance on the owner's masters, docs, version 0.31.0

**Files:**
- Modify: `src/mastering_lab/version.py` (`APP_VERSION = '0.31.0'`), any version test that pins 0.30.0, `src/mastering_lab/learning_simulate.py` (only if thresholds must rise)
- Create: `docs/RELEASE_READY_v0310.md`

- [ ] **Step 1: Run the spectrum check on the 4 current album masters:** list them with `python -c "import json;[print(t['result']['file']) for t in json.load(open('settings/album_project.json',encoding='utf-8'))['tracks'] if t.get('result')]"`, then `PYTHONPATH=src python -m mastering_lab.spectrum_check <the four paths>`. Expected: no `block` and at most 1 `warn` per song. If more: raise the relevant thresholds in `DEFAULT_SETTINGS['spectrum']` (never below the spec values), re-run Task 6 tests, and record each change and the reason in the docs file.
- [ ] **Step 2: Build the full report for the 4 masters** with a short script calling `build_report` (cache dir under the scratchpad) and print `format_rules` + the "could sound better" items in EN. Check by eye: no "approved", no plugin outside the inventory, every ⚠ has a "so what". Paste the output into the docs file under "Acceptance run".
- [ ] **Step 3: Write `docs/RELEASE_READY_v0310.md`** (what the owner sees, the rules and thresholds, where state lives, the proposal format, the acceptance run, threshold changes) and bump the version.
- [ ] **Step 4: Run the full suite** with the baseline command from Global Constraints and compare: `diff` of failing test ids against `baseline.txt` shows no new failure. Also run `tests/test_album_candidates.py` alone and compare with its own baseline.
- [ ] **Step 5: Commit** `release: v0.31.0 release-ready report (docs, acceptance run)`.

---

### Task 13: Final review, merge to main, push

- [ ] **Step 1:** Whole-branch review (superpowers:requesting-code-review) against this plan and the spec; fix findings in one wave and re-review.
- [ ] **Step 2:** `git checkout main && git merge --ff-only codex/frankenstem-studio-ui` (if not fast-forwardable: stop and ask the owner), then `git push origin main` and push the branch.
- [ ] **Step 3:** Tell the owner in plain words what is new, the Next step on their album now, and that it is safe to /clear.
