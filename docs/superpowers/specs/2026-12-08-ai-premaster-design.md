# Step 2: AI pre-master per stem (design)

Status: draft for the owner's approval. The brainstorm history is in `2026-12-08-ai-premaster-notes.md`.

## Why

The owner releases Suno albums through DistroKid. Their target workflow:

1. AI pre-master per stem;
2. human adjustments;
3. AI professional master;
4. a deliverable.

Step 1 (v0.31.0) gave the AI its "eyes": per-song checks, spectrum findings and structured fix proposals. Step 2 gives it "hands". Each stem gets measured, the per-instrument problems the owner hears get fixed using the owner's own plugins, and the result goes into the master.

Today the stems get no EQ or FX at all (`album_stem_pipeline.master_stem_folder` sets `eq=False` and `fx_chain=[]`). Hermes only moves group volumes by ±1 dB.

On 2026-12-08 a throwaway spike rendered this idea on *Sunrise Always Meant Goodbye* (`output/step2-spike/`). The owner's verdict: "the after sounds noticeably better". This design turns that spike into the app.

The long-term goal is for Hermes to take the wheel (memory `frankenstem-goal-hermes-autonomy`). This step gives Hermes real decisions inside guardrails, and logs them so it can learn later (step 5).

## Goals

- Every song made from stems gets an automatic per-stem pre-master, on by default:
  - measure each stem;
  - propose fixes from per-instrument rules;
  - Hermes decides which fixes to apply and how strongly;
  - render them on the owner's plugins;
  - keep them only if re-measuring says the result is better.
- Use the owner's real plugins wherever the app can drive them safely. The app learns to drive them by **calibrating itself**: a background plugin check runs at startup and after plugin changes.
- The owner sees and controls the result:
  - a Before/After A/B;
  - a "What was done" list in plain words, with Hermes's reason for each fix;
  - one switch that turns the whole pre-master off.
- Every decision is recorded, so step 5 (the learning loop) can learn from it.

## Non-goals (later steps)

- The human handover screen, where the owner keeps, adjusts or undoes each fix (step 3). In this step the fixes apply automatically (owner decision, option A).
- Changing Auto Master (step 4).
- Training Hermes (step 5). This step only records the data.
- The paid "teacher AI". The Hermes slot is built so that it can plug in later.
- Calibration recipes for Nectar 4, Timeless 3, soothe2 and the other inventory plugins. They come after this project and use the same mechanism.

## Anti-goals (fails even if it "works")

- **A song fails or gets stuck because of the pre-master.** Any failure (plugin, Hermes, calibration, judge) must fall back:
  - first to the rule defaults;
  - then to the stem untouched;
  - with the reason shown. The song still masters.
- **Startup is blocked or slowed** by the plugin check. It runs in the background. A plugin that hangs (licence pop-up, iLok) is skipped after a timeout and reported. It never freezes the app.
- **Silent changes.** Every applied fix appears in "What was done". A stand-in (numpy imitating a plugin) is never presented as the real plugin.
- **Fixes that make it worse get kept.** The judge decides, not the rules and not Hermes.
- **Removing bleed or noise in a way that sounds weird.** The owner said: turn it down, don't remove it. Muting is only allowed when a stem holds nothing musical.
- **Originals or saved stem configs are modified.** Never. The fixes are prints in the job's cache, as today.
- **Promising "approved".** Say "meets the audio requirements".

## Constraints

- Windows desktop app (PySide/Qt) using the JUCE host `native/build/mastering-host_artefacts/Release/mastering-host.exe` (`host.run_host`). The host already supports:
  - many `--set INDEX:VALUE` in one render;
  - `--state-in` and `--state-out`;
  - readback of `display_text` for every parameter it sets.
- Hermes is `hermes3:8b` on a local Ollama, loopback only (same guard as `album_ai_brain.request_hermes`), with temperature 0 and JSON format. It is weak at exact numbers, so it chooses among bounded options. It never invents parameter values.
- Only plugins in `plugin_inventory.json` may be used or suggested.
- The UI is bilingual (FR/EN) and must follow the existing text pattern.
- The owner's #1 UX rule: **always show the next step** (memory `frankenstem-always-show-next-step`).
- The rules from the owner's old manual tool apply (blueprint: `E:\Losing Motivation EP\All We Know Is Falling\mastering\make_presets.py`):
  - **Low cut on every stem,** about an octave below the lowest band that still carries real level.
  - **Vocals:**
    - dynamic de-harsh where needed;
    - a small 10 kHz shelf down;
    - **never boost above 8 kHz** (that raises the separation artifacts); air comes from tape saturation instead.
  - **Bass:** low-pass at about 0.8–1 kHz. Compression only once the bleed is gone (that is, after the low-pass).
  - **Guitar, keys and strings:** low cut plus a dynamic de-harsh band around 2.8–3 kHz.
  - **Drums and percussion:** low cut only.
  - **Static moves:** damped to 70%, clamped to ±2.5 dB, and dropped if under 0.25 dB.
  - **Notches on rings:** dynamic on the lead vocal (range up to −4 dB, active only when the ring sounds); static −2 to −2.5 dB, Q 8, on the other stems, as the owner heard in the spike (see §12.5).
  - **"Other" or noise stems:** turn down. Mute only when the stem has no musical content (the spike's "Other": peak −56 dBFS, a whine and nothing else).

## Approaches considered

- **A. Rules plus real Pro-Q 4 now; other plugins swapped in when calibrated.** Fastest route to what the owner heard in the spike, with clean slots for later plugins.
- **B. Hermes (or the teacher AI) proposes moves freely, with the rules only as limits.** More "AI" from day one. But the 8B model is weak at exact EQ values, results vary from run to run, and it's slower.
- **C. Calibrate every plugin first, then build real-plugin chains.** Best match to "use all my VSTs", but nothing new is audible for a long time, and each manual calibration is its own project.

**Chosen (by the owner, 2026-12-08): A, plus self-calibration, plus Hermes deciding.**

- From C: the plugins calibrate themselves through a background check at startup. Manual calibration is not needed; per plugin we write a recipe once.
- From B: Hermes makes the per-song decisions among the rule-generated candidates, and the measurements have the final say.

The owner asked why calibration couldn't run at startup (it can) and why Hermes was left out (it no longer is). Both answers shaped this choice.

## Design

### 1. Where it runs

A new stage in `master_stem_folder`, after `config_template` and before the existing saturation and de-sizzle preparation.

- It writes one **pre-master print** per stem into the job's cache folder (`<target_dir>/premaster/`). Each print has the original length, sample rate and channels, verified the same way `prepare_selected_stems` does.
- The owner's own explicit choices (approved stem saturation, de-sizzle) still apply **on top of** the pre-master print, so a manual choice always has the last word. *(Builder's call: let `prepare_selected_stems` and `prepare_de_sizzle` take the prepared print as their source when one exists.)*
- Hermes's existing group-gain variants (balanced, vocal-focus, punchy), the candidate choice and Auto Master all stay as they are and run on the pre-mastered stems.
- `can_reuse_master` gets a pre-master signature, so a cached master is reused only when it still matches. The signature covers:
  - the rules version;
  - the plugin calibration identities;
  - the switch;
  - the stem sources.

### 2. Stem roles

Five groups is too coarse (keys, synth and strings all land in "other"). A new role detector works from the file name and `category`, the same way `auto_mix_candidates._group` does today. The roles are:

`lead_vocal`, `backing_vocal`, `drums`, `percussion`, `bass`, `guitar`, `keys` (piano, keys, organ), `synth`, `strings`, `fx_other`.

- Suno stem names look like "0 Lead Vocals", "1 Backing Vocals" and so on, and must map correctly.
- Every role maps back to the old five groups, so the gain plan in `album_ai_brain` doesn't change.
- An unknown name gets `fx_other` and the most conservative recipe.

### 3. Measure

A per-stem analyser, promoted from the spike's `output/step2-spike/stem_listen.py`. It measures:

- third-octave band levels on active frames;
- the noise floor in quiet frames;
- narrow resonances (prominence over the smoothed spectrum);
- stereo correlation and side level;
- active percentage, peak and RMS;
- bleed correlations between stems by band;
- masking of the lead vocal by each other stem in the 3–6 kHz band.

The step 1 spectrum findings for the song, if present, are added as extra evidence.

### 4. Rules → candidate fixes

Each role has a recipe that turns the measurements into **candidate fixes**. Candidates use the structured fix-proposal shape from step 1 (`code`, `target`, `plugin`, `action`, `params`, `evidence`, `severity`), plus:

- a `default` flag: whether the rules would apply it with no AI;
- `strength_range`.

Actions form a small fixed vocabulary:

| Action | Params (bounded) | Used for |
|---|---|---|
| `low_cut` | hz, slope 12/24 | every stem |
| `high_cut` | hz, slope | bass (bleed above ~1 kHz) |
| `bell` | hz, gain_db (±2.5), q | mud, presence |
| `notch` | hz, gain_db (−2..−2.5), q | rings on backing vocals, guitar, keys, synth, strings |
| `notch_dynamic` | hz, range_db (0..−4), q, threshold from measurement | rings on the lead vocal |
| `deharsh_dynamic` | hz, range_db, q | vocal 7 kHz; guitar, keys and strings ~3 kHz |
| `high_shelf` | hz, gain_db (≤0 on vocals) | vocal 10 kHz |
| `saturation` | style, drive, mix, band (full/low) | vocal air, guitar sparkle, bass presence |
| `compress` | threshold rel. to stem level, ratio ≤ 3 | vocal, bass |
| `expand` | depth ≤ −6 dB | lead vocal between phrases |
| `width` | blend ≤ 25 % | mono lead vocal |
| `level` | gain_db (−12..0) or mute | fx_other/noise stems |

The starting recipes are exactly what the owner approved by ear in the spike (see `output/step2-spike/README.md`), with the numbers derived from the measurements instead of hard-coded. Damping, clamping and dropping follow the old-tool limits.

### 5. Hermes decides

One Hermes call per song with a compact JSON: each stem's role, its key measurements, and its candidate list with ids. Hermes answers, per candidate:

- `apply`: true or false;
- `strength`: 0.25, 0.5, 0.75 or 1.0, which scales the candidate's move within its range;
- `reason`: one short line in plain words.

It also makes the judgment calls the rules flag as open. Each one is offered as a choice, never a free value. For example:

- "Other: mute or turn down (−6 / −12 dB)?"
- "Lead vocal: add width?"
- "Bass: add low saturation?"

Validation **rejects** a bad answer rather than clamping it (same policy as `album_ai_brain.validate_plan`): unknown ids, missing candidates, values outside the choices. On rejection, timeout or Ollama being off, the rule defaults apply and the report says "Hermes not used: <reason>".

### 6. Render: slots, real plugin or stand-in

Each action renders through a **slot**. A slot uses the owner's real plugin when that plugin's calibration (§8) has passed, and a numpy stand-in otherwise.

| Slot | Real plugin | Stand-in until calibrated |
|---|---|---|
| EQ (low/high cut, bell, shelf, dynamic notch and de-harsh) | **Pro-Q 4, already mapped** | none needed |
| saturation | Saturn 2 | app curves (`album_saturation_preview._shape`), 4× oversampled |
| compress | Pro-C 3 | numpy compressor (spike) |
| expand | Pro-G | numpy expander (spike) |
| de-ess on vocals | Pro-DS | Pro-Q 4 dynamic band at ~7 kHz (real) |
| width | (later: Timeless 3 / Nectar 4 Dimension) | numpy modulated doubler, high-passed at 250 Hz (spike) |
| level / mute | none | gain |

- **One Pro-Q 4 instance per stem holds all its EQ bands.** That is up to 24 bands, 24 parameters each. Every value is read back from `display_text` and checked, and any mismatch rejects that render.
- **The mapping was probed on 2026-12-08:**
  - Shape = index/10 (0 bell, 0.1 low shelf, 0.2 low cut, 0.3 high shelf, 0.4 high cut);
  - Slope: 0.1 = 6, 0.2 = 12, 0.3 = 18, 0.4 = 24, 0.6 = 36, 0.7 = 48 dB/oct;
  - Q = 0.025·1600^n;
  - Gain and Dynamic Range = (dB+30)/60;
  - Threshold = (dB+60)/60 for −48..0 dB;
  - Dynamics Manual = 1;
  - Frequency = ln(Hz/10)/ln(3000).
- **Chain order per stem:** level, then EQ cuts (cuts, notches, de-harsh), then expand, then compress, then saturation, then width.
- A render that fails (plugin error, readback mismatch, length change, a tail declared) falls back to the stand-in for that slot, or skips that fix, and the reason is recorded.

### 7. The judge: keep only what measures better

Two levels.

1. **Per stem, per fix family.** After rendering, re-measure the stem and check that each fix did its own job:
   - the ring's prominence went down;
   - energy below the low cut went down;
   - bleed above the bass low-pass went down;
   - no new resonance or spectrum finding appeared;
   - no clipping;
   - level change within bounds.

   A fix family that didn't do its job is dropped, and the stem is re-rendered without it.
2. **Whole mix.** The balanced premix is rendered with and without the pre-master, loudness-matched, and run through the step 1 measures (`learning_measure.measure_systems`, vocal clarity for car, phone and earbuds) and `spectrum_check`. If the pre-master makes the whole mix measurably worse:
   - first retry with a safe subset (EQ cuts only, no boosts, saturation or width);
   - then fall back to no pre-master;
   - and say so.

The exact thresholds are left to the builder, starting from step 1's margins. They are recorded in the report.

### 8. Plugin self-calibration (background check)

- **When it runs:** at app startup, and whenever a plugin's file hash or version changes. It runs in the background and never blocks the UI. Results are cached in `settings/plugin_calibration.json`, keyed by plugin path, version and file hash.
- **A recipe for each plugin,** written once in code, says:
  1. which parameters matter, by name (never by index alone);
  2. how to map the normalized value to the displayed value, by probing many values in batches through `render --set` on a short silent file and fitting from the `display_text` (that is how Pro-Q 4 was mapped in minutes);
  3. one or two **audio response tests** with test signals. For example:
     - Saturn 2: the harmonic levels a sine produces at several drives;
     - Pro-C 3: the gain reduction on a step tone at a given threshold and ratio;
     - Pro-G: the attenuation below threshold;
     - Pro-DS: the reduction on sibilant noise bursts.
  4. pass or fail tolerances.
- **This project ships recipes for:**
  - Pro-Q 4, which formalizes the probe that already works;
  - Saturn 2;
  - Pro-C 3, which absorbs or reuses `pro_c3_calibration.py` where it fits;
  - Pro-DS;
  - Pro-G.
- **Safety:**
  - a per-plugin timeout, about 2 minutes;
  - a plugin that hangs, crashes or shows a licence dialog is marked "needs attention", and its slot keeps the stand-in;
  - the check never retries in a loop. It tries again on the next startup or when the owner presses "Check plugins again".
- **What the owner sees:** progress in the Plugins status, for example "Checking your plugins: Saturn 2 (2 of 5)…", then "4 of 5 plugins ready. Pro-DS needs attention: open it once in your DAW to clear its licence prompt, then press Check plugins again." There is always a next step.

### 9. What the owner sees (ALBUM)

```
ALBUM ─ Sunrise Always Meant Goodbye                 [✓ AI pre-master  ●on]
  Pre-master: 23 fixes on 6 stems · Hermes decided · 2 stand-ins
  [ ▶ Before ]  [ ▶ After ]   (same loudness)
  What was done ▾
    Lead vocal  – Pro-Q 4: notched 4 rings (744, 990, 1113, 1482 Hz)
                  "Rings stand 12–15 dB out; dynamic so the tone stays."
                – width (stand-in for Nectar Dimension): +18 % — "Vocal is mono."
    Bass        – Pro-Q 4: low-pass 1 kHz — "Above 1 kHz is guitar bleed."
    Other       – muted — "Only a 1.6 kHz whine, no music."
    …
  Next: listen to Before/After, then Check & export.
```

- **The switch** is global, in ALBUM, on by default, and stored in settings. When it's off, songs are produced exactly as in v0.31.0. Toggling it marks masters as needing a re-produce through the signature, and the next step says so.
- **Before/After** plays the balanced premix without and with the pre-master, loudness-matched. It doesn't play the masters: rendering a second master would double the time, and the premix isolates what the pre-master did. *(Builder's call.)* It reuses the existing A/B player (`album_ab_preview` / `learning_player`).
- **"What was done"** extends `release_report.what_was_done`. Each line gives:
  - the stem;
  - the plugin, or "stand-in for <plugin>";
  - the move in plain words;
  - Hermes's reason.

  Dropped fixes are listed under "Tried, not kept" with the judge's reason.

### 10. The learning record

For every produced song, a pre-master record is stored with the song's entry in `learning_state.json`:

- the measurements summary;
- the candidates;
- Hermes's choices and reasons (or the fallback reason);
- slot by slot, whether the real plugin or a stand-in rendered it;
- the judge's results;
- the owner's later A/B or rating verdict, when given.

Nothing learns from it yet. Step 5 does.

### 11. Release

- Version v0.32.0, with a short release doc in the style of `docs/RELEASE_READY_v0310.md`.
- Acceptance: produce *Sunrise Always Meant Goodbye* in the app. The After must match the spike's direction:
  - mix 300 Hz–2 kHz down by about 1 dB;
  - lead vocal correlation below 0.98;
  - bass bleed above 1 kHz down by 10 dB or more;
  - the judge keeps the fixes;
  - the owner confirms by ear.
- Merge to `main` and push, as the owner wants for finished work.

### 12. Settled at the builder check (Claude's calls, owner to check)

1. **The judge looks for harm, not proof of improvement.**
   - Corrective fixes (low cut, high cut, notches, de-harsh) must do their own measurable job (§7).
   - Character fixes (presence bell, saturation, compression, expansion, width) are kept unless they cause measurable harm:
     - clipping;
     - a new resonance or spectrum finding;
     - vocal clarity worse on car, phone or earbuds by more than step 1's margin;
     - and for width, a mono fold-down that loses more than 1 dB in any third-octave band of the lead vocal (to catch comb filtering on phones).
   - On the whole mix, a deliberate tonal shift is **not** counted against it. The whole-mix judge only looks for regressions (clarity, new spectrum findings, peaks), never for "sounds different".
2. **Real plugins aim at the sound the owner approved.** Each recipe's audio response test also measures the stand-in's response on the same test signal (harmonic level for saturation, gain reduction for compression and expansion). The recipe then picks the plugin setting that comes closest. This adds only a small search over 3–5 values on the knob that matters.
   - Vocal de-ess moves to Pro-DS once Pro-DS passes, matched to the Pro-Q 4 band's reduction in the same way.
   - Acceptance runs on whatever is calibrated on the owner's machine. The owner's ear is the final check, because those plugin sounds are new to them.
3. **Existing processing.**
   - **Automatic de-sizzle** is skipped on any stem the pre-master already de-essed. It still runs on the other stems. This avoids double de-essing in the default run.
   - **The owner's approved stem saturation** on a stem **replaces** the pre-master's saturation on that stem (no stacking). The owner's choice wins.
   - **The owner's manual de-sizzle passages** still apply on top, since they're targeted repairs.
   - **"Hermes corrective EQ"** on the premix (`album_corrective_eq_enabled`, off by default) is unchanged and runs after, as today. Its tooltip gains one line: "the AI pre-master already EQs each stem".
   - All of this goes into the `can_reuse_master` signature and into "What was done".
4. **Defaults and acceptance.** Every move the owner heard in the spike is `default=true`, including the presence bell, saturation, expansion, width and bass low saturation. Hermes may switch them off or scale them down for a song.
   - **The acceptance numbers in §11 are checked on the rule defaults with Hermes off,** so the test is deterministic.
   - A second run with Hermes on is reported (what it changed and why), but is not gated on numbers.
5. **Ring notches:** as the owner heard them. Dynamic on the lead vocal, static on the other stems (§4 table). A static `notch` is part of the vocabulary.
6. **Time budget:** the pre-master may add about 2 minutes per song on the owner's machine at most. That makes parallel stem rendering and caching the pre-master prints (by source hash plus plan) **must-haves**.
   - The judge re-renders a stem at most once (without the dropped families).
   - The whole-mix check renders at most two extra premixes: with the pre-master, and the safe subset only if needed.

## Left to the builder

- Module names and boundaries. A suggestion:
  - `premaster_roles`;
  - `premaster_measure`;
  - `premaster_rules`;
  - `premaster_hermes`;
  - `premaster_render`;
  - `premaster_judge`;
  - `plugin_calibration` (plus one recipe module per plugin).
- Exact judge thresholds, the numeric formulas inside each recipe, and stand-in DSP details. Start from the spike code.
- Performance: parallel stems, caching pre-master prints by source hash plus plan.
- How the background calibration thread reports into the existing Plugins UI.
- Tests: unit tests for the role detection, rules, Hermes validation (accept and reject), Pro-Q 4 mapping, the slot fallback and the judge decisions. The host and Ollama are faked in unit tests. One slow, opt-in acceptance test uses the real host.
