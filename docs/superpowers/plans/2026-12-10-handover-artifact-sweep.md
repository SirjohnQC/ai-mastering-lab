# Handover: hidden-artifact sweep + sounds-good escape hatch, implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Find and fix the artifacts hidden in each stem (clicks, dropouts, rings and whistles, and the existing spectrum checks), never ship an artifact the pre-master added, show one honest "Hidden artifacts" row per song, and let the owner produce a song without the pre-master when Before sounded better.

**Architecture:** There is one new detection module, `artifact_sweep.py` (pure numpy/scipy, and it reuses `spectrum_check` and `vocal_whistle`). `premaster._run` calls it after the stem judge: it labels each finding fixed, source or added; turns the fixable source findings into one extra fix pass; puts back the source of any stem with an added finding; and writes "regenerate" repair markers. Click detection also goes into `scan_spectrum`, so the master is swept too. On the UI side, there is a LEARNING row plus an excerpt player, and a per-track `premaster_off` flag honoured by the ALBUM worker, the reuse check and the cards.

**Tech Stack:** Python 3.10, numpy, scipy, soundfile, pyloudnorm, PySide6, pytest/unittest.

**Spec:** `docs/superpowers/specs/2026-12-10-handover-artifact-sweep-design.md`

## Global Constraints

- No new dependencies.
- The version goes to `0.33.0` in `src/mastering_lab/version.py`, `pyproject.toml` and `README.md`.
- UI text is bilingual, FR first, in the existing `_t`/`_album_text`/`_step(code, fr, en, ...)` style. The owner's rule applies: always show the next step.
- Never say "approved". Say "meets the audio requirements".
- Plugins: only those in `plugin_inventory.json`. De-click is a stand-in with plugin label `none` (no installed plugin does it).
- Stem source files are never written.
- Findings shown: at most 5 per stem and 8 per song, strongest first; the rest are counted ("and N more" / "et N de plus").
- A sweep error is shown as "not checked: <reason>", never as ✅.
- Detector start values (all in `learning_simulate.DEFAULT_SETTINGS['spectrum']`):
  - `click_hp_hz` 2000.0, `click_ratio_db` 30.0, `click_max_ms` 3.0, `click_merge_ms` 10.0, `click_median_ms` 50.0, `click_max_findings` 3;
  - `dropout_frame_ms` 10.0, `dropout_drop_db` 35.0, `dropout_min_ms` 20.0, `dropout_max_ms` 500.0, `dropout_context_s` 1.0, `dropout_others_db` 6.0.
- Versions go up so old caches re-run: `RULES_VERSION` to `premaster-rules-v4`, `RENDER_VERSION` to `premaster-render-v2`, `JUDGE_VERSION` to `judge-v6`.
- Plan call (a deviation from the spec text): the detector settings live under the existing `spectrum` section, not a new `artifacts` section, because `scan_spectrum(path, spectrum)` already receives it and `report_key` already hashes it. The per-song override is a track flag `premaster_off: true` on the ALBUM project row, not a project-level list.

## Review Focus

1. **A drum stem full of sharp snares/hats raises clicks.** Expected: none, because a hit lasts longer than 3 ms. The test goes in Task 1 (a 20 ms decaying noise burst train gives no finding).
2. **A song with a planned full stop (all stems silent for 300 ms).** Expected: no dropout. Task 1 tests it. A mono stem, or a stem shorter than the others, must not crash the "others" sum either (Task 1, `test_dropout_others_shorter_or_mono`).
3. **A muted or silent stem** (the "Other" stem is muted by the pre-master). Expected: not swept and not "added", and the report says it was skipped. The test goes in Task 4.
4. **A cache hit from a v0.32 run has no `artifacts` key.** Expected: the LEARNING row says "not checked yet: produce again", never ✅, and nothing crashes. The test goes in Task 5.
5. **The owner chooses Before, then turns the pre-master back on.** Expected: the override is gone, the next produce applies the pre-master, and the "Before" Next step doesn't come back for the new master (the verdict is per master hash). The test goes in Task 6.

---

### Task 1: Short-event detectors and the stem sweep

**Files:**
- Create: `src/mastering_lab/artifact_sweep.py`
- Modify: `src/mastering_lab/learning_simulate.py` (`DEFAULT_SETTINGS['spectrum']`: add the 12 keys from Global Constraints)
- Test: `tests/test_artifact_sweep.py`

**Interfaces:**
- Produces:
  - `find_clicks(x: np.ndarray, sr: int, cfg: dict) -> list[dict]`. `x` has shape (n, ch), float. It returns spectrum_check-shape findings: `code='click'`, `severity='warn'`, `freq_hz=None`, `times` (up to `click_max_findings` ranges), `prominence_db` (the strongest ratio), FR/EN text with the times, and an extra `count: int`.
  - `find_dropouts(x: np.ndarray, others: np.ndarray | None, sr: int, cfg: dict) -> list[dict]`, with `code='dropout'` and `severity='warn'`. When `others` is None, it returns [].
  - `sweep_stem(path, settings: dict, *, others: np.ndarray | None = None, vocal: bool = False) -> dict`, returning `{'findings': list[dict], 'error': str | None}`. The findings are `scan_spectrum(path, settings.get('spectrum'))` minus `lossy_cutoff`, plus clicks, plus dropouts, plus (with `vocal`) whistles. Each finding gets `suggestion: {'fr','en'}`. On ValueError, OSError or RuntimeError it returns `{'findings': [], 'error': '<Type>: <msg>'}`.
  - `label_findings(source: list[dict], printed: list[dict]) -> dict`, returning `{'fixed': [...], 'source': [...], 'added': [...]}`:
    - *fixed* = in the source and not in the print;
    - *source* = in both (the print's copy is kept);
    - *added* = in the print only.

    Matching: same `code`. If both have `freq_hz`, they are within `max(6, RING_TOLERANCE*hz)` (import `RING_TOLERANCE` from `premaster_judge`). If both have `times`, at least one range overlaps within 0.05 s. With neither, the code alone matches.
  - `mix_others(paths: list, sr: int, length: int) -> np.ndarray`: the mono sum of the other stems, padded or trimmed to `length`. A stem with a different rate is skipped.
  - `WHISTLE_MIN_SCORE: float`: whistle candidates below this score are ignored. The start value is the scan's own eligibility; add an explicit cut of 0.
  - Whistle findings use `code='whistle'`, `freq_hz`, `times` from the scan's `start` and `end`, and `severity='warn'`.

- [ ] **Step 1: Write the failing tests** in `tests/test_artifact_sweep.py`. Use synthetic 48 kHz stereo audio built in the test (sine 220 Hz at -18 dBFS plus pink-ish noise at -40 dBFS, 8 s):
  - `test_click_found`: inject a 2 ms ±0.5 step-plus-decay into both channels at 3.0 s. Expect `len(find_clicks(...)) == 1`, `f['code'] == 'click'`, and `abs(f['times'][0][0] - 3.0) < 0.02`.
  - `test_snare_hits_are_not_clicks`: add noise bursts every 0.5 s with 20 ms exponential decay at -6 dBFS. Expect `find_clicks(...) == []`.
  - `test_dropout_found_when_others_play`: zero the stem for 100 ms at 4.0 s; `others` is a steady sine. Expect one `dropout` with a time range inside 3.95–4.15.
  - `test_planned_stop_is_not_dropout`: the same gap in the stem and in `others`. Expect [].
  - `test_dropout_too_long_is_not_dropout`: a 2 s gap in the stem only. Expect [] (over `dropout_max_ms`; that's a part, not a glitch).
  - `test_dropout_others_shorter_or_mono`: `others` is 1-D and 1 s shorter than `x`. No exception, and the result is a list.
  - `test_sweep_stem_error_is_reported`: on a path that doesn't exist, `error` starts with `"OSError"` or `"RuntimeError"` (soundfile), and `findings == []`.
  - `test_sweep_stem_finds_injected_tone_and_whistle`: inject a 2.4 kHz sine at -24 dBFS for the whole file, `vocal=True`. Expect a finding with code `resonance` or `whistle` whose `freq_hz` is within 30 Hz of 2400.
  - `test_label_findings_fixed_source_added`: three hand-made findings check each bucket, including the freq tolerance (2400 matches 2440; 2400 does not match 2600) and the times overlap for clicks.
- [ ] **Step 2: Run** `python -m pytest tests/test_artifact_sweep.py -q`. Expected: FAIL (ModuleNotFoundError).
- [ ] **Step 3: Implement `artifact_sweep.py`.**
  - Clicks: high-pass with a 4th-order Butterworth at `click_hp_hz` (sosfiltfilt), take the per-channel |first difference|, and compare it to a moving median over `click_median_ms` (scipy.ndimage.median_filter on a 4× decimated envelope, upsampled back). Flag samples where `20*log10(d/median) >= click_ratio_db` in **every** channel. Merge flagged runs closer than `click_merge_ms`. Keep only runs no longer than `click_max_ms`.
  - Dropouts: frame RMS over `dropout_frame_ms`. A dropout is a run of frames at least `dropout_drop_db` below the median of the frames within `dropout_context_s` on each side, lasting between `dropout_min_ms` and `dropout_max_ms`, inside the stem's active region (frames within 40 dB of the stem's max). It counts only when `others` RMS over the same frames is within `dropout_others_db` of its own context median.
  - Text: FR "Un clic à 1:42." / EN "A click at 1:42." Use `spectrum_check._ranges_text` for the times. Suggestions:
    - click: "the AI removes it (de-click)" / "l'IA l'enlève (anti-clic)";
    - dropout: "Regenerate that bit in Suno" / "Régénère ce passage dans Suno".
- [ ] **Step 4: Run** `python -m pytest tests/test_artifact_sweep.py -q`. Expected: all PASS. Also run `python -m pytest tests -q -k "learning_simulate or settings"`: there must be no new failure from the added default keys (settings-hash tests may pin the defaults; update only the pinned dicts, not the logic).
- [ ] **Step 5: Commit** `feat(sweep): click, dropout and whistle detectors with stem sweep and finding labels`.

### Task 2: Clicks on the master's spectrum check

**Files:**
- Modify: `src/mastering_lab/spectrum_check.py` (`scan_spectrum`)
- Modify: `src/mastering_lab/release_report.py` (the `REPORT_VERSION` bump, so cached master reports are rebuilt)
- Test: `tests/test_spectrum_check.py` (add to it)

**Interfaces:**
- Consumes: `artifact_sweep.find_clicks` (Task 1). Import it lazily inside `scan_spectrum` to avoid an import cycle, since `artifact_sweep` imports `spectrum_check`.
- Produces: `scan_spectrum(path, spectrum)` findings may now include `code='click'`, which flows into the release report's Spectrum row and the existing `review_spectrum` Next step unchanged.

- [ ] **Step 1: Failing tests:**
  - `test_scan_spectrum_reports_click`: a synthetic master with a 2 ms click at 5 s. Expect one finding with `code == 'click'` and severity `warn`.
  - `test_scan_spectrum_clean_master_has_no_click`: a sine plus noise. Expect no click.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** `scan_spectrum` reads the file once with `sf.read(..., always_2d=True)` only when active audio exists, calls `find_clicks` and extends the findings. Bump `REPORT_VERSION` by one.
- [ ] **Step 4: Run** `python -m pytest tests/test_spectrum_check.py tests/test_release_report.py -q`. Expected: PASS.
- [ ] **Step 5: Commit** `feat(spectrum): the master check finds clicks`.

### Task 3: De-click stand-in, its slot and its judge check

**Files:**
- Modify: `src/mastering_lab/premaster_standins.py` (add `declick`)
- Modify: `src/mastering_lab/premaster_render.py` (`CHAIN_ORDER`, `FAMILY`, `_SLOTS`, `_plan_slots`, `RENDER_VERSION`)
- Modify: `src/mastering_lab/premaster_judge.py` (`FAMILY`, `CORRECTIVE`, `_check_declick`, `JUDGE_VERSION`, `stem_thresholds`)
- Modify: `src/mastering_lab/release_report.py` (`_plain_move` gets a `declick` text)
- Test: `tests/test_premaster_declick.py`

**Interfaces:**
- Produces:
  - `premaster_standins.declick(x: np.ndarray, rate: int, spans_s: list[list[float]], pad_ms: float = 1.0, max_ms: float = 3.0) -> np.ndarray`. It replaces each span (plus pad on each side) with a cubic interpolation (`scipy.interpolate.CubicSpline`) through 4 ms of samples on each side, per channel. Spans longer than `max_ms` are left alone. It returns a new array of the same shape.
  - A fix with `action='declick'`, `family='declick'`, `plugin='none'`, `params={'spans_s': [[a, b], ...]}`.
  - `CHAIN_ORDER` starts `('declick', 'level', ...)`, so de-click runs first, on the raw source.
  - `_SLOTS['declick'] = ('none', None, None, _declick_standin, None)`.
  - Judge: a `declick` family is kept when the re-measured print has no `click` finding overlapping its spans (`artifact_sweep.find_clicks` on the print, with the default spectrum cfg) **and** `abs(rms_after - rms_before) < 0.1` dB. Otherwise it is dropped, with the reason "the click is still there" / "le clic est toujours là" or "the de-click changed the level". `judge_stem(before, after, fixes)` reads `after['clicks']` (a list of findings) and `before['rms_dbfs']`/`after['rms_dbfs']`. The caller (Task 4) sets `after['clicks']`.
  - `_plain_move('declick', params)` gives ("removes N click(s)", "enlève N clic(s)").

- [ ] **Step 1: Failing tests:**
  - `test_declick_removes_click_and_keeps_level`: a sine plus noise with a 2 ms click. After `declick`, `find_clicks` returns [] and the RMS changed by less than 0.1 dB.
  - `test_declick_leaves_long_span`: a 10 ms span gives the output unchanged (`np.array_equal`).
  - `test_render_stem_declick_standin`: `render_stem` with one declick fix and `runner` unused. The result's `applied` holds the fix with plugin label `none`.
  - `test_judge_keeps_working_declick` and `test_judge_drops_declick_when_click_remains`: build the `before`/`after` dicts by hand.
- [ ] **Step 2: Run** `python -m pytest tests/test_premaster_declick.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** as in the Interfaces. Bump `RENDER_VERSION` to `premaster-render-v2` and `JUDGE_VERSION` to `judge-v6`, and add `declick_max_rms_change_db: 0.1` to `stem_thresholds()`.
- [ ] **Step 4: Run** `python -m pytest tests -q -k "premaster"`. Expected: no new failures against the baseline (record the baseline first with `python -m pytest tests -q -k premaster 2>&1 | tail -3`).
- [ ] **Step 5: Commit** `feat(premaster): de-click stand-in slot and its judge check`.

### Task 4: The sweep inside the pre-master run

**Files:**
- Modify: `src/mastering_lab/premaster.py` (`_run`, the report)
- Modify: `src/mastering_lab/premaster_rules.py` (`RULES_VERSION`; add `fixes_for_findings`)
- Test: `tests/test_premaster_sweep.py`

**Interfaces:**
- Consumes: `sweep_stem`, `label_findings` and `mix_others` (Task 1); the declick fix (Task 3); `repair_markers.read_markers` and `write_markers`.
- Produces:
  - `premaster_rules.fixes_for_findings(stem: str, role: str, findings: list[dict], path: str) -> list[dict]`. It returns fix dicts in the `_Builder.add` shape, with ids `f'{stem}:sweep_{action}:{n}'`:
    - `resonance` or `whistle` → `notch_dynamic` with `{'hz', 'range_db': -4, 'q': 8, 'threshold_db': band_threshold_db(path, hz, -3)}`;
    - `hum` → static `notch`es at the fundamental ×1, 2 and 3 with `gain_db=-12, q=20`;
    - `rumble` or `dc_offset` → `low_cut` `{'hz': 25, 'slope': 24}`;
    - `ultrasonic` → `high_cut` `{'hz': 20000, 'slope': 24}`;
    - `click` → `declick` `{'spans_s': f['times']}`, but only when `count <= 20`;
    - anything else → nothing.
  - The `stems_report[n]` key `artifacts` is `{'fixed': [...], 'left': [...], 'added': [...], 'reverted': bool, 'skipped': str | None, 'error': str | None}`. `left` holds the source findings still in the final print, each with `suggestion` "Regenerate that bit in Suno" when the toolkit has no fix, or the judge's drop reason when it does.
  - The report's top-level `artifacts_checked: True`. A song report without it (a v0.32 cache) means "not checked" (Task 5).
- Flow, inserted after the dropped-fix re-render and before "whole mix":
  1. For each stem `n` in `names`: `others = mix_others([sources[m] for m in names if m != n], sr, length)`. Sweep the source (`vocal=roles[n] in VOCAL_ROLES`), then the current output (the print if printed, else the source). Skip it with `skipped='silent'` when `measures[n]['silent']`, or `'muted'` when the stem's applied fixes contain a mute (`action == 'level'` and `params.get('mute')`).
  2. `lab = label_findings(src, out)`. `extra = fixes_for_findings(n, roles[n], lab['source'], str(sources[n]))`. When any stem has extras, add them to `plan[n]` and re-render those stems once (`render_all`). Re-measure them with `measure_stem`, and set `after['clicks']` from a fresh `find_clicks` on the print. Run `judge_stem`, drop what it drops (one more re-render for those stems at most), and re-sweep and re-label.
  3. When `lab['added']` is not empty: `results[n] = {'out': str(sources[n]), 'applied': [], 'failed': [], 'untouched': True, 'reason': f"the pre-master added {code} at {time}; this stem is left untouched"}` and `reverted=True`.
  4. For each `left` finding without a toolkit fix: append a marker `{'start_ms', 'end_ms', 'action': 'regenerate', 'issue': 'digital_artifact', 'note': 'found by the AI sweep: <stem> <code>'}` to `repair_markers` for the song folder. Skip it if a marker with the same note and start already exists. Write once per song; a write failure goes in `notes` and does not fail the run.
  5. `_check_stop(stop)` runs between stems.
- Bump `RULES_VERSION` to `premaster-rules-v4`.

- [ ] **Step 1: Failing tests.** Use a fake `runner` and `render_mix_fn` as the existing `tests/test_premaster*.py` do. Copy their fixtures: find them with `grep -l "render_mix_fn" tests/`. Build a 3-stem synthetic song folder (vocal, drums, other):
  - `test_sweep_fixes_injected_ring_in_vocal`: a 2.4 kHz tone in the vocal. The report's `artifacts.fixed` holds a resonance or whistle near 2400, and the vocal's `applied` holds a `sweep_notch_dynamic` fix.
  - `test_sweep_reverts_stem_with_added_artifact`: monkeypatch `artifact_sweep.sweep_stem` to return a click only for print paths. The stem ends `untouched`, and `artifacts.reverted is True` with the reason text.
  - `test_dropout_becomes_regenerate_marker`: a 100 ms gap in the drums while the others play. `left` holds a dropout with the "Suno" suggestion, and `repair_markers.read_markers(root, folder)` has one `regenerate` marker. Running it again doesn't duplicate the marker.
  - `test_muted_stem_is_skipped`: the "other" stem is muted by the rules, so `skipped == 'muted'` and there is no `added`.
  - `test_sweep_respects_stop`: set `stop` before the sweep, so `_Stopped`/cancelled behaves as today.
- [ ] **Step 2: Run** `python -m pytest tests/test_premaster_sweep.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** the flow above in `_run`. Keep it in a helper `_sweep_stems(...) -> dict` in `premaster.py`, so `_run` grows by about 10 lines.
- [ ] **Step 4: Run** `python -m pytest tests -q -k "premaster or sweep"`. Expected: no new failures against the baseline.
- [ ] **Step 5: Commit** `feat(premaster): stem artifact sweep with auto-fix, revert of added artifacts and Suno markers`.

### Task 5: "Hidden artifacts" row and ▶ Listen in LEARNING

**Files:**
- Modify: `src/mastering_lab/release_report.py` (add `hidden_artifacts(result: dict, master_findings: list[dict]) -> dict`; m1 line in `premaster_done`)
- Modify: `src/mastering_lab/learning_player.py` (add `prepare_excerpt`)
- Modify: `src/mastering_lab/learning_ui.py` (a row in `_TrackBlock`, the listen handler)
- Modify: `src/mastering_lab/learning_ui_text.py` (the texts)
- Test: `tests/test_hidden_artifacts.py`, plus additions to the existing LEARNING UI test file (`grep -l "_TrackBlock\|LearningPage" tests/`)

**Interfaces:**
- Produces:
  - `release_report.hidden_artifacts(result, master_findings) -> dict`, returning `{'state': 'clean'|'left'|'not_checked', 'checked': int, 'lines': [{'fr','en','stem','code','at_s','path'}], 'more': int, 'fixed': [(fr, en)], 'reason': (fr, en) | None}`:
    - `checked` = the number of swept stems plus 1 for the master;
    - `path` is the stem print (or the source when untouched) for stem lines, and the master for master lines;
    - `at_s` = the first time of the finding, or None;
    - 'not_checked' applies when `result['album_premaster']` lacks `artifacts_checked`, or when the pre-master is off or none; then `reason` is "produce again to check the stems" / "produis à nouveau pour vérifier les stems". A stem with `error` adds its own "not checked" line.
    - Master lines come from the release report's spectrum findings with code `click`.
    - Order: strongest first, capped at 5 per stem and 8 in total, with the rest counted in `more`.
  - `learning_player.prepare_excerpt(path, at_s: float, cache_dir, *, before_s=1.5, after_s=2.5, target_lufs: float | None = None) -> Path`: a cached WAV excerpt. When `target_lufs` is set, it is gain-matched to that integrated loudness, measured over the excerpt with pyloudnorm, falling back to RMS for excerpts under 0.4 s. The peak is capped at -1 dBFS.
  - The LEARNING block row `artifacts_frame` with `artifacts_label` and up to 8 `▶` buttons. A click calls `LearningPage._excerpt_click(track_path, line_index)`, which prepares the excerpt on a worker (the CarPairWorker pattern) with `target_lufs = report['loudness_match']['matched_lufs']` when present, and plays it through the existing car player as source `'plain'`.
- Texts (FR / EN):
  - `artifacts_title` "Artefacts cachés" / "Hidden artifacts";
  - `artifacts_clean` "✅ Aucun artefact caché : {n} stems et le master vérifiés." / "✅ No hidden artifacts: {n} stems and the master checked.";
  - `artifacts_fixed` "ⓘ Corrigé par l'IA : {items}." / "ⓘ Fixed by the AI: {items}.";
  - `artifacts_more` "et {n} de plus" / "and {n} more";
  - `artifacts_not_checked` "Pas vérifié : {reason}." / "Not checked: {reason}.";
  - `listen` "▶ Écouter" / "▶ Listen".
- m1: `premaster_done` gets a line when `mode == 'none'` and a whole-mix reason exists: "Pre-master not kept: <judge reason>" / "Pré-master non gardé : <raison>".

- [ ] **Step 1: Failing tests:**
  - `test_hidden_artifacts_clean`, `test_hidden_artifacts_left_lines_capped` (12 findings give 8 lines and `more == 4`), `test_hidden_artifacts_v032_report_not_checked` (Review Focus 4), `test_hidden_artifacts_stem_error_line`, and `test_premaster_done_explains_not_kept` (m1).
  - `test_prepare_excerpt_level_matched`: the excerpt's loudness is within 0.5 dB of `target_lufs`, and its length is 4 s.
  - UI: the row is visible with ✅ text for a clean report, and the ▶ buttons count equals the lines.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement.** The row sits directly under `spectrum_frame`. Remaining stem findings don't add a new blocking step: master clicks already flow through `review_spectrum` and "Got it". Stem `left` lines are informational ⚠ with ▶ Listen, and their Suno marker is already written.
- [ ] **Step 4: Run** `python -m pytest tests -q -k "learning or release_report or hidden"`. Expected: no new failures.
- [ ] **Step 5: Commit** `feat(learning): Hidden artifacts row with level-matched Listen excerpts`.

### Task 6: Escape hatch, "produce this song without the pre-master"

**Files:**
- Modify: `src/mastering_lab/learning_state.py` (`next_step` gets a rule; `PREMASTER_WORSE` code)
- Modify: `src/mastering_lab/learning_ui_text.py` (the action and text)
- Modify: `src/mastering_lab/learning_ui.py` (signal `produceWithoutPremaster = Signal(str)`, `_on_next` branch)
- Modify: `src/mastering_lab/desktop.py:189` (connect it to `album.request_without_premaster`)
- Modify: `src/mastering_lab/album_studio_ui.py`:
  - the worker `run` uses a per-row `premaster`;
  - `_premaster_signature` returns None when the row is off;
  - `_premaster_stale`, the card line and the button;
  - `request_without_premaster` and `premaster_back_on`.
- Test: `tests/test_premaster_escape_hatch.py`

**Interfaces:**
- Produces:
  - Track flag `row['premaster_off'] = True`.
  - Worker: `use = self.premaster and not row.get('premaster_off')` is passed as `premaster=` to both `can_reuse_master` and `master_stem_folder`.
  - `AlbumStudio.request_without_premaster(track_path: str)`: sets the flag plus `force_reproduce`, saves, and runs when idle.
  - `AlbumStudio.premaster_back_on(track_path: str)`: clears the flag, sets `force_reproduce`, and saves (it doesn't auto-run; the card's Next step says to produce again).
  - `_premaster_stale` treats `premaster_off` like the switch being off for that track.
  - The card summary when the flag is set: "Pré-master désactivé pour cette chanson (tu as préféré Avant)" / "Pre-master off for this song (you preferred Before)". There is a small button **Turn it back on** / **Le réactiver**.
  - `learning_state.next_step`: a rule placed just before the release rules. For the first song whose current master's `premaster_record(...)['owner_verdict'] == 'before'`, whose master has the pre-master enabled, and whose track has no `premaster_off`, return `_step('premaster_worse', FR, EN, 'produce_no_premaster', path)`:
    - FR: "Chanson {n} : le pré-master te semblait moins bon. Produis cette chanson sans lui."
    - EN: "Song {n}: the pre-master sounded worse to you. Produce this song without it."

    The `ACTIONS` label for `produce_no_premaster` is "Produire sans pré-master" / "Produce without pre-master".

- [ ] **Step 1: Failing tests:**
  - `test_next_step_offers_no_premaster_after_before_verdict`.
  - `test_no_offer_for_after_or_same`.
  - `test_no_offer_when_already_off`.
  - `test_worker_passes_per_row_premaster`: a fake `master_stem_folder` records its `premaster` kwarg; two rows, one off.
  - `test_can_reuse_master_off_row_rejects_premastered_master`.
  - `test_back_on_clears_flag_and_new_master_has_no_before_offer` (Review Focus 5: a verdict stored for hash A, the new master hash B, so there's no offer).
  - `test_stale_line_respects_row_off`.
- [ ] **Step 2: Run** them. Expected: FAIL.
- [ ] **Step 3: Implement** as in the Interfaces.
- [ ] **Step 4: Run** `python -m pytest tests -q -k "album or learning_state or escape"`. Expected: no new failures.
- [ ] **Step 5: Commit** `feat(album): produce one song without the pre-master after the owner preferred Before`.

### Task 7: Fair "hear it" level, version 0.33.0, release doc and the real-audio acceptance

**Files:**
- Modify: `src/mastering_lab/learning_player.py` (`prepare_car_pair(..., target_lufs: float | None = None)`; part of the cache key)
- Modify: `src/mastering_lab/learning_ui.py` (`_car_click` passes the song's `loudness_match.matched_lufs` when the song has a pre-master report)
- Modify: `src/mastering_lab/version.py`, `pyproject.toml`, `README.md` (0.33.0)
- Create: `scripts/sweep_album.py` (CLI: `python scripts/sweep_album.py <album project json or stems root>` prints per song and stem the click, dropout, resonance and whistle counts with times)
- Create: `docs/RELEASE_HANDOVER_v0330.md`
- Modify: `tests/test_premaster_acceptance.py` (keep it passing under the new versions; add the run-time budget of the first run at 48.5 s × 1.3, about 63 s, reported rather than gated if the machine differs)
- Modify: `docs/superpowers/specs/2026-12-08-ai-premaster-followups.md` (mark the car level and m1 as done)
- Test: `tests/test_learning_player.py` (add to it)

- [ ] **Step 1: Failing test:** `test_car_pair_song_only_matched_to_target`. With `reference=None` and `target_lufs=-20`, the simulated song excerpt's integrated loudness is within 0.5 dB of -20, measured **before** the car noise is added: apply the gain to the excerpt before `simulate`, so the noise stays relative.
- [ ] **Step 2: Run** it. Expected: FAIL.
- [ ] **Step 3: Implement**, then bump the version.
- [ ] **Step 4: Run** the full suite, `python -m pytest tests -q 2>&1 | tail -5`. Expected: the same failures as the recorded baseline and no new ones.
- [ ] **Step 5: Real audio** (needs about 8 GB free memory; check with `Get-CimInstance Win32_OperatingSystem | Select FreePhysicalMemory` first, and if it's short, stop and ask the owner):
  1. `FRANKENSTEM_ACCEPTANCE=1 python -m pytest tests/test_premaster_acceptance.py -q -s` must pass 8 of 8. Record the mid-range and the run time.
  2. `python scripts/sweep_album.py` on the owner's album stems. Count the click and dropout findings per song. If any song has more than 1 that is plainly a drum hit or a planned stop (check by listening to the excerpt time in the stem), raise `click_ratio_db` or `dropout_drop_db` in steps of 3 dB until it holds, then repeat 1.
  3. Write the doc with the final thresholds, the counts per song, the run times, what the owner sees, and the next step for the owner (listen to one ⚠ through ▶ Listen; one Before/After).
- [ ] **Step 6: Commit** `release: v0.33.0 handover (hidden-artifact sweep, escape hatch, fair car level)`.
