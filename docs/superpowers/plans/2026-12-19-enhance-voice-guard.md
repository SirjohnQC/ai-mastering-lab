# Enhance Voice Guard Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Keep Enhance's width while the lead vocal stays as far forward as without Enhance.

**Architecture:** All in `src/mastering_lab/enhance.py`. Voice-range bands (5-7, 1-5 kHz) widen at plain strength; after the width stage, the mid gets a capped lift in those bands that restores the voice-range centre share.

**Tech Stack:** Python, numpy, scipy (existing FIR helpers `curve_db`, `_design_fir`, `_fir_grid`, `_band_db`).

**Spec:** `docs/superpowers/specs/2026-12-19-enhance-voice-guard-design.md`

## Global Constraints
- Voice range = bands 5, 6, 7 (1000-2000, 2000-3500, 3500-5000 Hz).
- Lift at most +1.0 dB, never negative.
- Other width bands keep `WIDTH_GAIN` 2; tone, bass (`BASS_GAIN` 1.5) and glue unchanged.
- Summary copy: EN " · voice kept in front +x.x dB", FR " · voix gardée devant +x.x dB" (same `_signed` format), only when the lift > 0.05 dB.
- Run tests with `$env:PYTHONPATH="<worktree>\src"`; the full suite needs `--ignore=tests/test_album_candidates.py`; 85 failures/errors are the known baseline.

## Review Focus
- Mono-fallback halving happens: the lift must be computed after the halved side stage, not before.
- A song with almost no side signal in 1-5 kHz: share drop ~0, lift 0, no NaN.
- Mono (1-channel) input: report has `voice_lift_db` 0.0 and audio is unchanged by the guard.
- Silent voice range (e.g. a test tone at 100 Hz only): `_band_db` floors, no divide-by-zero, lift 0.
- Old cached Enhance masters: signature must differ from `0.50:w2b1.5:<sha>`.

---

### Task 1: Voice guard in Enhance

**Files:**
- Modify: `src/mastering_lab/enhance.py` (constants near `WIDTH_GAIN`; `apply_tone_width`; `enhance_audio`; `summary_text`; `signature`)
- Test: `tests/test_enhance.py`

**Interfaces:**
- Produces: `VOICE_BANDS = (5, 6, 7)`, `VOICE_LIFT_MAX_DB = 1.0`; `voice_share_db(mid: np.ndarray, side: np.ndarray, sr: int) -> float` = 10·log10(Σ mid band power / Σ (mid+side) band power) over `VOICE_BANDS`, from `_band_db` values converted to power (None/floored bands contribute their floor). `apply_tone_width(...)` info dict gains `'voice_lift_db': float`. `enhance_audio` report gains `'voice_lift_db'` (rounded `_r2`). `signature(0.5, t) == f'0.50:w2b1.5v1:{t["sha256"]}'`.

- [ ] **Step 1: Write failing tests** in `tests/test_enhance.py`:
  - `test_signature_changes_with_strength_and_target`: change expected string to `f'0.50:w2b1.5v1:{t["sha256"]}'`.
  - `test_voice_bands_widen_at_plain_strength`: noise song + target with `side_vs_mid_db` 4 dB above the song in all bands; `enhance_audio(x, sr, 0.5, target)` → `rep['width_db'][5:8]` ≈ 2.0 each (0.5×4), `rep['width_db'][3]` ≈ 3.0 (clamped 4.0→3.0 at ×1.0).
  - `test_voice_guard_restores_centre_share`: stereo noise with side 8 dB under mid; `apply_tone_width(x, sr, [0]*12, [0,0]+[1.0]*10)`; measure `voice_share_db` on output mid/side vs input → within 0.15 dB; `0 < info['voice_lift_db'] <= 1.0`.
  - `test_voice_guard_lift_capped`: side moves `[0,0]+[3.0]*10` on a wide input (side 2 dB under mid) → `info['voice_lift_db'] == pytest.approx(1.0)`.
  - `test_voice_guard_no_side_no_lift`: dual-mono input → `info['voice_lift_db'] == 0.0`; mono 1-channel input → `0.0`.
  - `test_summary_text_voice_line`: report with `voice_lift_db` 0.6 → EN ends with `' · voice kept in front +0.6 dB'`, FR with `' · voix gardée devant +0.6 dB'`; 0.04 → no such text; report without the key → no such text (old reports).
- [ ] **Step 2: Run** `python -m pytest tests/test_enhance.py -q` → the new tests FAIL.
- [ ] **Step 3: Implement.**
  - `enhance_audio`: `side = width_moves(..., width_strength(strength))`, then bands in `VOICE_BANDS` replaced by `width_moves(..., strength)` values.
  - `apply_tone_width`: keep the raw mid; after the side stage and any fallback, `drop = voice_share_db(mid, s_tone, sr) - voice_share_db(mid, s_out, sr)`; `lift = clamp(drop, 0, VOICE_LIFT_MAX_DB)`; if `lift > 0`, redo the mid as one FIR of `tone_db + curve_db(grid, [lift if i in VOICE_BANDS else 0 for i in range(12)])` from the raw mid. Mono branch returns `voice_lift_db` 0.0.
  - `summary_text`: append the copy from Global Constraints (`report.get('voice_lift_db', 0) > 0.05`), before the mono-fallback suffix.
  - `signature`: `f'{s:.2f}:w{WIDTH_GAIN:g}b{BASS_GAIN:g}v1:{sha}'`.
- [ ] **Step 4: Run** `python -m pytest tests/test_enhance.py tests/test_album_enhance.py tests/test_auto_master_enhance.py -q` → all PASS.
- [ ] **Step 5: Commit** `feat(enhance): voice guard keeps the lead vocal in front when widening`.

### Task 2: Real-audio checks, listening files, notes

**Files:**
- Modify: `tests/test_enhance_acceptance.py` (only if the "Everyday" numbers move out of range; say which and why in the commit)
- Modify: `docs/RELEASE_ENHANCE_v0340.md` (Width stage text: voice range at plain strength + the guard; reuse signature example `0.50:w2b1.5v1:<sha>`; verdict section: owner's "voice a bit less in front" note and the fix)

**Interfaces:**
- Consumes: Task 1's report key `voice_lift_db`.

- [ ] **Step 1: Run acceptance** `$env:FRANKENSTEM_ACCEPTANCE='1'; python -m pytest tests/test_enhance_acceptance.py -q -s` → PASS, master −14 ± 0.3 LUFS, TP ≤ −1 dBTP. Print `voice_lift_db`.
- [ ] **Step 2: Full suite** with `--ignore=tests/test_album_candidates.py` → the same 85 failures/errors as baseline, nothing new.
- [ ] **Step 3: Render** `enhanced-medium-voice.wav` (Auto Master, Enhance 0.5) into `E:\Losing Motivation EP\All We Know Is Falling\Master\enhance-check-sunrise\` and `...\enhance-check-falling\` from each song's album `balanced.wav` premix; print voice-range centre share for today / enhanced-medium / enhanced-medium-voice and the lift.
- [ ] **Step 4: Update release notes**, commit `docs(enhance): voice guard in release notes`, move local `main` to HEAD (no push).
