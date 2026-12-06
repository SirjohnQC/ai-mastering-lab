# Learning Tab — Project 1 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a LEARNING tab with one reference library and a "good everywhere" verdict per album song (owner ratings + car simulation + mono), with a car listen button and an always-visible "Next step" line.

**Architecture:** Pure-numpy/scipy modules do the work: decode, simulate, measure, library, check, state, next-step. One Qt page (`learning_ui.py`) sits on top of them. The album stem pipeline additionally renders a vocal-only and a rest-only print of the chosen mix. The check applies the master's gain envelope to those prints, so the vocal is measured as processed. The new library writes a schema-1 `settings/reference_learning.json` compat file, so every old caller (`album_mix_evaluation`, `ai_fx_intelligence`, the album pipeline's `reference_path`) keeps working unchanged.

**Tech Stack:** Python 3.10, numpy, scipy, soundfile, pyloudnorm (already used by `loudness_match.py`), PySide6, FFmpeg/ffprobe on PATH (already required for MP3), sounddevice via existing `live_ab.LiveAB`.

**Spec:** `docs/superpowers/specs/2026-12-06-learning-tab-project1-design.md`

## Global Constraints

- No new dependencies: no PyTorch, no Demucs, no vocal separation. Only numpy, scipy, soundfile, pyloudnorm, PySide6 and FFmpeg, which are already used.
- Analyze references over the **whole file**. The MP3 decode must not use `-t` truncation.
- Bitrate: MP3 ≤ 128 kbps → warning, and tonal bands above 16 kHz are excluded from comparisons.
- PASS = headphones rating ≥ 4 **and** earbuds rating ≥ 4 **and** car ✅ **and** mono ✅. Phone and earbuds simulations are notes only, never pass/fail.
- With no ticked references, the whole library is the target. The safety net always compares against the whole library's maximum.
- Margins and simulation parameters live in `settings/learning_settings.json`, not hard-coded at the call sites. Code holds only the defaults.
- Ratings are tied to the sha256 of the master file's bytes. Any change resets the rating to "not rated".
- Only ALBUM-tab masters are checked. A `kind: 'stereo'` track gets tone and mono checks, but no vocal check and no verdict.
- Every user-facing string goes through FR/EN. Every ⚠ gets a plain-words explanation and what to do about it, never just a number.
- The "Next step" line is a hard requirement: it always names one action (with a button when there is one).
- Tests: run with `PYTHONPATH=src python -m pytest <files> -q`. Do not run `tests/test_album_candidates.py` together with others (it breaks collection). About 77 pre-existing failures are baseline; new tests must pass and must not add failures.
- Version becomes `0.30.0` (`src/mastering_lab/version.py`).

## Review Focus

1. **MP3 references with odd formats** (mono, 48 kHz, very short, decode failure). The entry gets an `error` and is listed, but the library and the tab keep working (Task 4 test `test_broken_file_is_listed_not_fatal`).
2. **Album song produced before this version** (no vocal/rest prints in its result). The check reports "produce again to check the vocal" and the Next step says so; it never crashes (Task 6 test `test_old_result_without_prints_asks_reproduce`).
3. **Reference at a different sample rate or length from the song** in the listen button. It is resampled and excerpted, never refused (Task 9 test `test_reference_resampled_and_matched`).
4. **Master re-rendered with identical audio vs changed audio.** Identical keeps the ratings; changed resets them (Task 7 test `test_rating_survives_identical_rerender_and_resets_on_change`).
5. **Old `settings/reference_learning.json` callers after the switch.** `load_active_context` still returns the old shape, built from the ticked (or all) references (Task 4 test `test_compat_file_feeds_old_loader`).

---

### Task 1: Whole-file audio loading, bitrate and file hash

**Files:**
- Create: `src/mastering_lab/learning_audio.py`
- Test: `tests/test_learning_audio.py`

**Interfaces:**
- Produces:
  - `load_audio(path: str | Path) -> tuple[np.ndarray, int]`. Returns float32 `(frames, 2)` (mono is duplicated) and the sample rate. Reads WAV/FLAC with soundfile. MP3 goes through ffmpeg to a temp WAV, the **whole file**, with no `-t`. Raises `ValueError` (unsupported format, silence, fewer than 1 s of audio) or `RuntimeError` (ffmpeg missing or failed).
  - `mp3_bitrate_kbps(path) -> int | None`. Uses ffprobe `format=bit_rate`. Returns None for non-MP3 files or when ffprobe is unavailable.
  - `file_sha256(path) -> str`. Hashes in 1 MiB chunks.
  - `file_signature(path) -> str`. Hash of resolved path + size + mtime_ns (a cheap cache key).

- [ ] **Step 1: Write failing tests**

```python
def test_wav_mono_becomes_stereo_float32(tmp_path):
    p = tmp_path/'m.wav'; sf.write(p, np.full(48000, .1, 'float32'), 48000)
    audio, rate = load_audio(p)
    assert rate == 48000 and audio.shape == (48000, 2) and audio.dtype == np.float32

def test_mp3_is_decoded_whole(tmp_path):   # skip if no ffmpeg
    # write 100 s WAV, encode to MP3 with ffmpeg -b:a 192k, then:
    audio, rate = load_audio(mp3)
    assert abs(len(audio)/rate - 100) < 0.5
    assert mp3_bitrate_kbps(mp3) in range(180, 200)

def test_unsupported_and_silent_raise(tmp_path):
    with pytest.raises(ValueError): load_audio(tmp_path/'x.ogg')
    # silent 2 s WAV -> ValueError

def test_hash_changes_with_content(tmp_path): ...  # same bytes -> same hash, one sample changed -> different
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_audio.py -q`. Expected: FAIL (module missing).
- [ ] **Step 3: Implement `learning_audio.py`** as specified. Reuse the ffmpeg arguments from `reference_learning.extract_features`, without `-t`.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(learning): whole-file audio loading, bitrate probe and file hash`

---

### Task 2: Playback simulations and settings

**Files:**
- Create: `src/mastering_lab/learning_simulate.py`
- Test: `tests/test_learning_simulate.py`

**Interfaces:**
- Produces:
  - `SYSTEMS = ('car', 'earbuds', 'phone', 'mono')`
  - `DEFAULT_SETTINGS: dict`. Default values (Claude's starting values; tuned later):
    ```python
    {'schema': 1,
     'car':     {'bass_shelf_hz': 70, 'bass_shelf_db': 6.0, 'top_lowpass_hz': 8000,
                 'top_slope_db_oct': 6, 'stereo_blend': 0.7,          # 0 = stereo, 1 = mono
                 'noise_db_below_music': 18.0, 'noise_tilt_db_oct': -6.0},
     'earbuds': {'bass_highpass_hz': 60, 'presence_hz': 3000, 'presence_db': 3.0},
     'phone':   {'highpass_hz': 400, 'lowpass_hz': 10000},
     'margins': {'vocal_db': 3.0, 'harsh_db': 1.5, 'bass_db': 2.0,
                 'mono_min_correlation': 0.0, 'mono_max_loss_db': 3.0, 'mono_max_vocal_drop_db': 3.0,
                 'rating_pass': 4}}
    ```
  - `settings_path(root) -> Path` (`root/'settings'/'learning_settings.json'`)
  - `load_settings(root) -> dict`. Writes the defaults if the file is missing. Missing keys are deep-merged from the defaults. An invalid file raises `ValueError`.
  - `simulate(audio: np.ndarray, rate: int, system: str, settings: dict, *, noise: bool = True) -> np.ndarray`. Filters with scipy `sosfilt` (shelf as low-shelf biquad, Butterworth HP/LP). Car `stereo_blend` mixes L/R toward mid. Phone and mono output identical L=R. With `noise=True`, car adds deterministic noise (`np.random.default_rng(0)`), tilted pink-ish, at `noise_db_below_music` below the input's RMS.
  - `car_noise(frames: int, rate: int, music_rms: float, settings: dict) -> np.ndarray`. The same noise on its own, so Task 5 can measure masking with vocal and rest kept separate.

- [ ] **Step 1: Write failing tests**

```python
def test_car_boosts_bass_and_softens_top(): # white noise in; car (noise=False) band levels vs input
    assert level(out, 40, 100) - level(inp, 40, 100) > 3
    assert level(out, 10000, 16000) - level(inp, 10000, 16000) < -3
def test_phone_and_mono_are_mono(): assert np.allclose(out[:, 0], out[:, 1])
def test_phone_removes_low_end(): assert level(out, 40, 150) - level(inp, 40, 150) < -12
def test_car_noise_is_deterministic_and_at_set_level(): # two calls equal; rms ratio ≈ -18 dB ± 1
def test_settings_file_created_and_merged(tmp_path): # partial file -> missing keys filled from DEFAULT_SETTINGS
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_simulate.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `learning_simulate.py`.**
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(learning): car/earbuds/phone/mono simulations with settings file`

---

### Task 3: Measurements

**Files:**
- Create: `src/mastering_lab/learning_measure.py`
- Test: `tests/test_learning_measure.py`

**Interfaces:**
- Consumes: `simulate`, `SYSTEMS` (Task 2).
- Produces:
  - `THIRD_OCTAVE_HZ: tuple[float, ...]`. Centres from 25 Hz to 20 kHz.
  - `measure(audio, rate, *, max_hz: float | None = None) -> dict`. Keys:
    - `lufs_i`: pyloudnorm.
    - `lra_lu`: 95th − 10th percentile of 3 s short-term loudness, ungated below −70.
    - `true_peak_dbfs`: 4× `resample_poly`.
    - `crest_db`.
    - `bands_db`: list aligned to `THIRD_OCTAVE_HZ`, each band's power relative to total in dB. `None` for bands above `max_hz`.
    - `harsh_db`, `low_db`, `presence_db`: power share of 2–5 kHz, < 120 Hz and 1–4 kHz, relative to total, in dB.
    - `width_db`: `{'low': …, 'mid': …, 'high': …}`. Side/mid power in dB for < 250 Hz, 250 Hz–4 kHz and > 4 kHz.
    - `mono_correlation`.
    - `mono_loss_db`: RMS of (L+R)/2 vs RMS of stereo.
    - `spectral_shares_8`: the old 8 `reference_learning.BANDS_HZ` shares, for the compat file.
  - `measure_systems(audio, rate, settings, *, max_hz=None) -> dict`. Returns `{'plain': measure(...), 'car': ..., 'earbuds': ..., 'phone': ..., 'mono': ...}`; the car measurement includes noise.
  - `vocal_clarity_db(vocal, rest, rate, settings, *, system: str | None = 'car') -> float | None`. `system=None` means no simulation. Otherwise both inputs are passed through `simulate(..., noise=False)`, then `car_noise` (scaled to the RMS of vocal+rest) is added to the rest when system is car. In 400 ms blocks, compute 1–4 kHz power of vocal vs rest(+noise). Keep blocks where the vocal is within 20 dB of its 95th-percentile block level, and return the median ratio in dB. Returns None if no vocal-active block exists.

- [ ] **Step 1: Write failing tests**

```python
def test_harsh_share_rises_with_3k_tone():   # pink noise vs pink noise + 3 kHz sine: harsh_db higher by > 3
def test_bands_above_max_hz_are_none():      # measure(x, 44100, max_hz=16000)['bands_db'][-1] is None
def test_mono_signal_has_correlation_one_and_no_loss()
def test_out_of_phase_signal_collapses():    # R = -L -> mono_correlation < -0.9, mono_loss_db < -20
def test_vocal_clarity_drops_when_rest_louder():
    # vocal = 2 kHz-band noise bursts, rest = pink noise; +6 dB rest -> clarity lower by ≈ 6 (±1.5)
def test_vocal_clarity_none_for_silent_vocal()
def test_measure_systems_keys(): assert set(r) == {'plain', 'car', 'earbuds', 'phone', 'mono'}
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_measure.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `learning_measure.py`.** Compute the spectrum with a Welch PSD (`scipy.signal.welch`, nperseg 8192) on the mid channel for band shares.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(learning): whole-song measurements, per-system measurements and vocal clarity`

---

### Task 4: Reference library, legacy import and compat file

**Files:**
- Create: `src/mastering_lab/learning_library.py`
- Test: `tests/test_learning_library.py`

**Interfaces:**
- Consumes: Task 1 (`load_audio`, `mp3_bitrate_kbps`, `file_signature`), Task 3 (`measure_systems`), Task 2 (`load_settings`).
- Produces:
  - `library_path(root) -> Path` (`settings/reference_library.json`), `SCHEMA = 2`.
  - Library dict: `{'schema': 2, 'entries': [Entry], 'album_targets': [path, ...]}`. Entry: `{'path', 'title', 'signature', 'bitrate_kbps', 'low_bitrate': bool, 'analysis': dict | None, 'error': str}`.
  - `load_library(root) -> dict`. If the file is missing, runs `import_legacy` first. Invalid file → `ValueError`.
  - `save_library(root, library) -> None`. Atomic write (same pattern as `reference_learning.save_library`), then calls `write_compat_file`.
  - `import_legacy(root) -> dict`. Reads `root.parent/'ai-mastering-lab-starter'/'settings'/'reference_learning.json'` if it exists. Entries are added with `analysis=None`. Paths that no longer exist are kept, with `error='missing file'`. Old `active` paths become `album_targets`.
  - `add_paths(library, paths) -> int`. Accepts .wav, .flac and .mp3 only, de-duplicated by resolved path (casefold). Returns the number added.
  - `remove_path(library, path)`; `set_target(library, path, ticked: bool)`. Claude's call: the album's ticks live in the library file (`album_targets`), not in `album_project.json`, so the ALBUM page's in-memory project can't overwrite them. There is only one album project at a time.
  - `needs_analysis(entry) -> bool`. True when the file exists and `analysis` is None or `entry['signature'] != file_signature(path)`.
  - `analyze_entry(entry, settings) -> dict`. Returns an updated copy. Sets `low_bitrate` (≤ 128), `max_hz=16000` when the bitrate is low, `analysis=measure_systems(...)`, and `error=''`. Any exception goes into `error`, with `analysis=None`.
  - `target_entries(library) -> list[Entry]`. Analyzed ticked entries, or all analyzed entries if none are ticked.
  - `write_compat_file(root, library) -> None`. Writes `settings/reference_learning.json` in schema 1: `{'schema': 1, 'entries': [{'path', 'features': {'spectral_shares': ..., 'crest_db': ..., 'rms_dbfs': ..., 'sample_rate': ..., 'duration_seconds': ...}}], 'active': [target paths]}`. Only analyzed entries are included.

- [ ] **Step 1: Write failing tests**

```python
def test_first_load_imports_legacy(tmp_path):
    # root = tmp/'frankenstem'; legacy = tmp/'ai-mastering-lab-starter/settings/reference_learning.json'
    # with 2 entries (one existing file, one missing), active=[existing]
    lib = load_library(root)
    assert len(lib['entries']) == 2 and lib['album_targets'] == [existing]
    assert next(e for e in lib['entries'] if e['path'] == missing)['error'] == 'missing file'
def test_add_paths_dedupes_and_filters(tmp_path): # .ogg ignored, same path twice -> 1
def test_low_bitrate_mp3_flagged_and_top_excluded(tmp_path):   # skip if no ffmpeg; 128k mp3
    e = analyze_entry(entry, DEFAULT_SETTINGS)
    assert e['low_bitrate'] and e['analysis']['plain']['bands_db'][-1] is None
def test_broken_file_is_listed_not_fatal(tmp_path):            # garbage .wav
    e = analyze_entry(entry, DEFAULT_SETTINGS); assert e['analysis'] is None and e['error']
def test_targets_fall_back_to_whole_library()
def test_compat_file_feeds_old_loader(tmp_path):
    save_library(root, lib_with_two_analyzed_one_ticked)
    ctx = reference_learning.load_active_context(root/'settings/reference_learning.json')
    assert ctx['count'] == 1 and len(ctx['mean_spectral_shares']) == 8
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_library.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `learning_library.py`.**
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(learning): reference library with legacy import and compat file`

---

### Task 5: Vocal-only and rest-only prints in the album pipeline

**Files:**
- Modify: `src/mastering_lab/album_stem_pipeline.py` (`master_stem_folder`, after the selected candidate is mastered, about line 247; `can_reuse_master`, the stems branch)
- Test: `tests/test_learning_stem_prints.py`

**Interfaces:**
- Produces:
  - New result keys on stems masters:
    - `album_vocal_print`, `album_rest_print`: WAV paths in `target_dir`, or None.
    - `album_vocal_status`: `'ok' | 'no_vocal_stem' | 'all_vocal'`.
  - `render_stem_prints(folder, mix_config, prepared, target_dir, selected_report, render_fn) -> dict`. Copies the selected `mix_config`. Vocal tracks are those with `track['category'] == 'vocals'` (set by `config_template` via `classify_stem`). Renders `vocal.wav` (non-vocal tracks muted) and `rest.wav` (vocal tracks muted) with the same `prepared` prints and FX flags. Each print is then rescaled by `10**((selected_report['global_safety_gain_db'] - own_report['global_safety_gain_db'])/20)`, so that vocal + rest ≈ the selected premix sample-for-sample. Returns the three keys above.
- `can_reuse_master`: for `kind == 'stems'`, return False when `album_vocal_status` is missing. When it is `'ok'`, also return False if either print file is missing. This makes old masters re-render once.

- [ ] **Step 1: Write failing tests** using the injectable `render_mix_fn` / `master_fn` / `ai_decider` / `selection_fn`, as the existing `tests/test_album_stems_batch.py` does, but with the real `stem_mixer.render_mix` and a fake `master_fn` that copies the premix:

```python
def test_prints_sum_to_selected_premix(tmp_path):
    # stems: lead_vocal.wav, guitar.wav, drums.wav (short sines)
    r = master_stem_folder(folder, out, master_fn=copy_master, ai_decider=fixed_configs, selection_fn=lambda c: 'balanced')
    v, rest, mix = read(r['album_vocal_print']), read(r['album_rest_print']), read(r['album_premix'])
    assert r['album_vocal_status'] == 'ok' and np.max(np.abs(v + rest - mix)) < 1e-3
def test_no_vocal_stem_status(tmp_path): # stems without a vocal name -> 'no_vocal_stem', prints None
def test_old_result_is_not_reused(): # row result without album_vocal_status -> can_reuse_master False
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_stem_prints.py tests/test_album_stems_batch.py -q`. Expected: the new tests FAIL; existing ones unchanged.
- [ ] **Step 3: Implement** `render_stem_prints` and wire it into `master_stem_folder` (call it only with the real renderer, or with the injected `render_mix_fn` when given). Update `can_reuse_master`.
- [ ] **Step 4: Run the same command.** Expected: the new tests PASS, and `test_album_stems_batch.py` has no new failures.
- [ ] **Step 5: Commit** `feat(album): render vocal-only and rest-only prints of the chosen mix`

---

### Task 6: The check and verdict

**Files:**
- Create: `src/mastering_lab/learning_check.py`
- Test: `tests/test_learning_check.py`

**Interfaces:**
- Consumes: Tasks 1–5 (`load_audio`, `file_sha256`, `simulate`, `measure_systems`, `vocal_clarity_db`, `target_entries`, result keys `file`, `album_premix`, `album_vocal_print`, `album_rest_print`, `album_vocal_status`).
- Produces:
  - `master_envelope(premix, master, rate, block_s=0.05) -> np.ndarray`. Per-block RMS ratio master/premix (clipped to [0, 4]), linearly interpolated to per-sample. This captures Auto Master's static gain + limiter.
  - `processed_prints(result) -> tuple[np.ndarray, np.ndarray, int] | None`. Vocal and rest prints × envelope. None if the prints are absent.
  - `check_song(row: dict, library: dict, settings: dict, ratings: dict) -> dict`. `row` is an album project track (`kind`, `title`, `result`). `ratings` is `{'headphones': int | None, 'earbuds': int | None}`. Returns:
    ```python
    {'master_hash': str, 'status': 'pass' | 'not_yet' | 'incomplete',
     'rows': {'headphones': {'state': 'pass' | 'fail' | 'unrated', 'stars': n},
              'earbuds':    {...},
              'car':   {'state': 'pass' | 'fail' | 'no_vocal', 'vocal_db': float | None,
                        'harsh_delta_db': float, 'bass_delta_db': float, 'reasons': [code, ...]},
              'mono':  {'state': 'pass' | 'fail', 'reasons': [...]},
              'phone': {'state': 'note', 'notes': [code, ...]},
              'earbuds_sim': {'state': 'note', 'notes': [...]}}}
    ```
  - Rules (exact):
    - car `vocal_db < margins.vocal_db` → reason `vocal_buried`.
    - `harsh_delta_db` = song car `harsh_db` − mean target car `harsh_db`; `> margins.harsh_db` → `harsh`.
    - `bass_delta_db` is the same on `low_db`; `> margins.bass_db` → `bass_swell`.
    - Safety net: song car `harsh_db` > max over the **whole library** car `harsh_db` → `harsh_beyond_library`; the same for `low_db` → `bass_beyond_library`.
    - Mono: correlation < `mono_min_correlation` → `mono_phase`; `mono_loss_db < -mono_max_loss_db` → `mono_loss`; `vocal_clarity_db(system='mono') - vocal_clarity_db(system=None) < -mono_max_vocal_drop_db` → `mono_vocal_drop`.
    - Rating `≥ margins.rating_pass` → pass; lower → fail; None → unrated.
    - status: any unrated, `no_vocal`, or no analyzed library entry → `incomplete`; all four (headphones, earbuds, car, mono) pass → `pass`; otherwise `not_yet`.
    - `stereo` rows and `album_vocal_status != 'ok'` → car `state='no_vocal'`, with reason `no_stems` / `no_vocal_stem` / `reproduce` (prints missing on a stems row).
    - Phone notes: `thin_bass` when phone `low_db` is more than 6 dB below plain (typical, informational). Earbuds notes: `earbuds_harsh` when earbuds `harsh_db` − target earbuds `harsh_db` > `harsh_db` margin.
  - `REASON_TEXT: dict[str, tuple[str, str]]`: (fr, en) plain-words copy plus what to do. For example, `'vocal_buried': ('La voix se perd dans l’auto : la musique la couvre. Écoute ▶ pour l’entendre.', 'The vocal gets buried in the car: the music covers it. Press ▶ to hear it.')`. Every code above needs an entry.

- [ ] **Step 1: Write failing tests** with synthetic WAVs (pink-noise rest, band-limited vocal bursts, master = premix × 2 with a short −6 dB dip):

```python
def test_envelope_recovers_master_gain(): # envelope ≈ 2 outside dip, ≈ 1 in dip (±5%)
def test_clear_song_with_ratings_passes(): assert check_song(row, lib, S, {'headphones': 5, 'earbuds': 4})['status'] == 'pass'
def test_buried_vocal_fails_car(): # rest +10 dB -> rows['car']['state'] == 'fail' and 'vocal_buried' in reasons; status 'not_yet'
def test_harsher_than_library_trips_safety_net(): # song with +6 dB 3 kHz vs all refs -> 'harsh_beyond_library'
def test_unrated_is_incomplete(): status == 'incomplete' and rows['earbuds']['state'] == 'unrated'
def test_stereo_track_has_no_verdict(): rows['car']['state'] == 'no_vocal' and status == 'incomplete'
def test_old_result_without_prints_asks_reproduce(): 'reproduce' in rows['car']['reasons']
def test_every_reason_has_text(): # all codes emitted by check_song are in REASON_TEXT with non-empty fr and en
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_check.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `learning_check.py`.**
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(learning): good-everywhere check with car, mono and rating rules`

---

### Task 7: Learning state (ratings, checks) and the Next-step logic

**Files:**
- Create: `src/mastering_lab/learning_state.py`
- Test: `tests/test_learning_state.py`

Claude's call: ratings and checks live in `settings/learning_state.json`, keyed by album track path. They are not stored in `album_project.json`, because the ALBUM page holds that file in memory and would overwrite them.

**Interfaces:**
- Produces:
  - `state_path(root)`, `load_state(root) -> dict` (`{'schema': 1, 'ratings': {}, 'checks': {}}` when missing), `save_state(root, state)` (atomic).
  - `set_rating(state, track_path, master_hash, system: 'headphones' | 'earbuds', stars: int)`. Stars must be 1–5, else `ValueError`.
  - `ratings_for(state, track_path, master_hash) -> {'headphones': int | None, 'earbuds': int | None}`. Returns all None when the stored hash differs.
  - `store_check(state, track_path, verdict)`; `check_for(state, track_path, master_hash) -> dict | None` (None when stale).
  - `NextStep = namedtuple('NextStep', 'code fr en action track')`. `action` is one of `'add_songs' | 'tick_targets' | 'go_album' | 'run_check' | 'play_rate' | 'hear_car' | 'reproduce' | 'add_stems' | None`.
  - `next_step(library, project, state, *, analyzing: tuple[int, int] | None, hashes: dict[str, str]) -> NextStep`. `hashes` maps track path → current master sha256. Checked in this exact order; the first match wins:
    1. no library entries → `add_songs`
    2. `analyzing` not None → code `analyzing`, action None, text contains "2 of 5"-style counts
    3. no analyzed entries and nothing analyzing → `add_songs` (all failed)
    4. `album_targets` empty → `tick_targets`. This step is skipped once the user has dismissed it (`state['targets_skipped'] is True`).
    5. any album track without a `qc_pass` result → `go_album`
    6. any track whose `check_for(...)` is None → `run_check`
    7. a track whose check has car reason `reproduce` → `reproduce`; `no_stems` → `add_stems`
    8. a track with an unrated system → `play_rate`, naming the song and the system (earbuds first)
    9. a track with status `not_yet` → `hear_car` when car failed, otherwise `go_album`. The text names the song and the first reason in plain words (`REASON_TEXT`), plus "Fixing comes with Hermes later; for now adjust the mix and run the check again."
    10. all pass → code `done`, action `go_album`, text "All N songs are good everywhere. Next: Check & export on the ALBUM tab."

- [ ] **Step 1: Write failing tests**

```python
def test_rating_survives_identical_rerender_and_resets_on_change():
    set_rating(s, 'A', 'h1', 'earbuds', 5)
    assert ratings_for(s, 'A', 'h1')['earbuds'] == 5 and ratings_for(s, 'A', 'h2')['earbuds'] is None
def test_rating_bounds(): # 0 and 6 raise ValueError
def test_next_step_order(): # one parametrized test walking states 1→10, asserting code/action at each
def test_next_step_texts_are_bilingual(): # every NextStep returned in the walk has non-empty fr and en
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_state.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `learning_state.py`.**
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(learning): ratings/check state and next-step logic`

---

### Task 8: LEARNING page UI

**Files:**
- Create: `src/mastering_lab/learning_ui.py`
- Test: `tests/test_learning_ui.py` (offscreen Qt: `os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')`, as in `tests/test_rated_learning.py`)

**Interfaces:**
- Consumes: Tasks 4, 6, 7; `album_project.load_project`; `ui_language` for the current language (`QSettings` key as used by `ui_language.py`).
- Produces:
  - `class LearningPage(QWidget)` with `__init__(self, root: Path, parent=None)`.
  - Signals: `openAlbum = Signal()`, `statusChanged = Signal(object)`. The second is emitted with `{track_path: 'pass' | 'not_yet' | 'incomplete'}` plus the current `NextStep`, after every check, rating or library change.
  - `refresh()`: reloads `settings/album_project.json`, the library and the state, recomputes master hashes, and updates everything.
  - `set_language(lang: str)`.
  - Layout, top to bottom:
    1. **Next-step bar**: text + one action button whose label and handler come from `NextStep.action`. Hidden when the action is None. A "Use whole library" link for `tick_targets` sets `targets_skipped`.
    2. **Step strip**: ① Songs you love · ② Album target · ③ Check · ④ Your ears, each ✓ / • / ⚠.
    3. **① Songs you love**: a list (title, format/bitrate, ⚠ low bitrate, error text, "target" checkbox), drag-and-drop of files, [Add songs…], [Remove], with analysis progress "Analyzing 2 of 5…".
    4. **③/④ Good everywhere?**: one block per album track, as in the spec sketch. Each block has a verdict header, headphones/earbuds star buttons (1–5), a car row with values, ▶ hear it and ▶ reference, a mono row and phone/earbuds notes, with every reason shown via `REASON_TEXT`. Plus a [Run check] button.
  - `LibraryAnalysisWorker(QThread)`: analyzes entries where `needs_analysis`, emits `progress(done, total)`, saves the library after each entry.
  - `CheckWorker(QThread)`: runs `check_song` for each `qc_pass` track, stores the results, emits `done`.

- [ ] **Step 1: Write failing tests**

```python
def test_empty_library_shows_add_songs(tmp_path): page = LearningPage(root); assert page.next_button.text() and page.next_step.action == 'add_songs'
def test_tick_target_persists(tmp_path):  # check the box -> reference_library.json album_targets updated
def test_rating_click_saves_state(tmp_path): # fixture album with qc_pass result and master file; click 4★ earbuds -> learning_state.json has 4
def test_failed_car_shows_plain_reason(tmp_path): # inject verdict with 'vocal_buried' -> block label contains REASON_TEXT['vocal_buried'][1]
def test_language_switch_updates_next_step(tmp_path)
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_ui.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement `learning_ui.py`.** Follow the album page's look (dark theme colors from `studio_brand.py`).
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(learning): LEARNING page with next-step bar, library, ratings and verdicts`

---

### Task 9: Car listen button

**Files:**
- Create: `src/mastering_lab/learning_player.py`
- Modify: `src/mastering_lab/learning_ui.py` (connect ▶ hear it / ▶ reference)
- Test: `tests/test_learning_player.py`

Claude's call: the comparison uses a 60 s excerpt taken around the song's loudest 60 s (usually a chorus), and the reference excerpt starts at the same relative position. This keeps `LiveAB`'s equal-length rule, and flipping keeps the playback position.

**Interfaces:**
- Consumes: `load_audio`, `simulate`, `load_settings`, `live_ab.LiveAB`, `loudness_match` idea (pyloudnorm).
- Produces:
  - `prepare_car_pair(song_master: Path, reference: Path, settings: dict, cache_dir: Path, *, seconds: float = 60.0) -> dict[str, Path]`. Returns `{'song': wav, 'reference': wav}`. Both are excerpted, the reference is resampled to the song's rate (`scipy.signal.resample_poly`), both are passed through `simulate(..., 'car')`, and both are loudness-matched to the quieter one (attenuate only). Written as float WAVs in `cache_dir`, keyed by both file signatures (re-used when present).
  - `CarPlayer` (thin wrapper): `load(pair)`, `play('song' | 'reference')`, `stop()`. It uses `LiveAB.load` / `choose`, so switching keeps the position.

- [ ] **Step 1: Write failing tests**

```python
def test_reference_resampled_and_matched(tmp_path):
    # song 48 kHz 120 s, reference 44.1 kHz 200 s
    pair = prepare_car_pair(song, ref, DEFAULT_SETTINGS, tmp_path)
    a, ra = sf.read(pair['song']); b, rb = sf.read(pair['reference'])
    assert ra == rb == 48000 and len(a) == len(b) == 60*48000
    assert abs(lufs(a) - lufs(b)) < 0.5
def test_short_song_uses_whole_song(tmp_path): # 40 s song -> 40 s excerpt
def test_cache_reused(tmp_path): # second call does not rewrite (mtime unchanged)
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_player.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement** `learning_player.py` and connect the buttons. The reference played is the first ticked target, or the first analyzed entry when none is ticked; there is a small dropdown to pick another. Cache dir: `root/'output'/'learning_cache'`.
- [ ] **Step 4: Run the tests.** Expected: PASS.
- [ ] **Step 5: Commit** `feat(learning): hear the song and a reference through the simulated car`

---

### Task 10: Wire into the app, retire old reference entry points, version and docs

**Files:**
- Modify: `src/mastering_lab/desktop.py` (tab insertion near lines 168–185; `refresh_files` about line 578)
- Modify: `src/mastering_lab/auto_studio_ui.py` (`references_header_button` about line 415, handler about line 1059)
- Modify: `src/mastering_lab/album_studio_ui.py` (external reference picker widgets near lines 1145 and 1537–1605; the batch worker call about line 2017; song card badge near line 1873)
- Modify: `src/mastering_lab/version.py` → `0.30.0`
- Create: `docs/LEARNING_TAB_v0300.md`
- Test: `tests/test_learning_wiring.py`

**Interfaces:**
- Consumes: `LearningPage` (Task 8): `openAlbum`, `statusChanged`, `refresh()`, `set_language()`.
- Produces:
  - Tab order: **ALBUM · SONG · LEARNING · ADVANCED · STEM+ Console · ADVANCED · Reference EQ**. LEARNING tooltip: "Songs you love and the good-everywhere check."
  - `AutoStudioPage.openLearning = Signal()`. The References header button emits it instead of opening `ReferenceLibraryDialog`, and desktop switches to the LEARNING tab.
  - Album page:
    - Hide `external_ref_select`, `external_ref_clear` and `external_reference_label`. The toggle text becomes "Album tools" / "Outils d’album".
    - `AlbumBatchWorker` and `AlbumIntelligenceWorker` get `external_reference_wav=None` (the library flows in via `reference_path`, which is the compat file).
    - The `project['external_reference_wav']` key is left in the file but ignored.
  - `AlbumStudioPage.set_learning_status(status: dict, next_step)`. Each song card shows a badge (✅ Good everywhere / ⚠ Not yet / • Not rated). The album page shows a one-line hint with the Next-step text and a "Go to LEARNING" link when the next step belongs to Learning (any action other than `go_album`).
  - After an album batch finishes, desktop calls `learning.refresh()`.
  - Reference EQ (`desktop.refresh_files`): also lists the library's analyzed entries in `self.ref`, as "♫ <title>".
  - `docs/LEARNING_TAB_v0300.md`: what the tab does, where the files live (`reference_library.json`, `learning_settings.json`, `learning_state.json`, compat `reference_learning.json`), and the **one-off margin calibration procedure**:
    1. The owner lists which album songs are buried in the real car.
    2. Read each song's `vocal_db` from `learning_state.json`.
    3. Set `margins.vocal_db` midway between the highest buried and the lowest clear value.
    4. Re-run the check.

- [ ] **Step 1: Write failing tests** (offscreen Qt, constructing `MainWindow` only if the existing wiring tests do; otherwise the pages alone):

```python
def test_learning_tab_sits_after_song(): # tab texts order contains ['ALBUM', 'SONG', 'LEARNING', ...]
def test_references_button_opens_learning(): # click -> currentWidget is the learning page
def test_album_hides_external_reference_picker(): assert not page.external_ref_select.isVisible() ...
def test_album_batch_gets_no_external_reference(): # monkeypatch AlbumBatchWorker, start batch, captured kwarg is None
def test_card_badge_from_status(): page.set_learning_status({path: 'pass'}, step) -> card text contains '✅'
def test_version_is_0_30_0(): assert APP_VERSION == '0.30.0'
```

- [ ] **Step 2: Run** `PYTHONPATH=src python -m pytest tests/test_learning_wiring.py -q`. Expected: FAIL.
- [ ] **Step 3: Implement the wiring, version bump and doc.**
- [ ] **Step 4: Run** `PYTHONPATH=src python -m pytest tests/test_learning_*.py -q`. Expected: all PASS. Then run the full suite (`PYTHONPATH=src python -m pytest tests -q --ignore=tests/test_album_candidates.py`) and compare the failure list against the pre-work baseline: there must be no new failures, except version-pinned tests that expected 0.29.1, which should be updated.
- [ ] **Step 5: Launch the app** (`python scripts/desktop.py`) and confirm visually: LEARNING tab present, the Next step reads "Add 2–5 songs you love…" or, if the legacy import worked, "Analyzing…". Take a screenshot.
- [ ] **Step 6: Commit** `feat: LEARNING tab wired in, old reference entry points retired, v0.30.0`
