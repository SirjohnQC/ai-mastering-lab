# Release-ready: clear report, spectrum check, plugin suggestions, and the Learning follow-ups (design)

Status: APPROVED by the owner on 2026-12-07. The owner said "good for all your decisions", so the calls below are Claude's. Next step after approval: the implementation plan. It builds on the Learning tab, v0.30.0 (`2026-12-06-learning-tab-project1-design.md`).

## Intent

The owner wants to know, for every song, in plain words:
- what the app did to it;
- what it applied;
- what could still sound better;
- whether the file will pass DistroKid and Spotify;
- whether the spectrum has "weird frequencies".

After the analysis, the app should also say which of the owner's installed plugins could help. Today this information is scattered across the ALBUM cards, the LEARNING verdicts, the export review and an advanced whistle scanner. Some of it isn't there at all: nothing checks the finished master for hum, rumble, DC offset, ringing resonances or a lossy-source cutoff.

The owner also asked for four small fixes. Songs with no vocal stem should count as instrumental automatically. A "review QC" master should be fixed automatically rather than waiting for a button the owner doesn't understand. Repeated vocal-check failures should be handled in whatever way is best for the user. The grey ▶ Play button should be fixed.

The owner's standing rule still applies: **always show the next step.**

## Goals

1. **Learning follow-ups (small fixes):**
   - **No vocal stem → instrumental, automatically.** The car vocal row reads "Instrumental: no vocal stem found, vocal check not needed ✅". The song can reach GOOD EVERYWHERE. A single line says how to change it: "Has a vocal? Name its stem file with 'vocal' and produce again." An all-vocal song (a cappella) is handled the same way: "A cappella: no music to compare against ✅".
   - **"Review QC" fixed automatically.**
     - When Auto Master misses its own target, it retries once with the gain corrected from what it measured.
     - If the retry still misses, the result is sorted:
       - True peak above −1 dBTP, or a positive sample peak: this is a real problem, because streaming encoders can distort it. The song is not ready. The step says why in plain words and offers [Produce again].
       - Loudness only off target (between −16 and −12 LUFS), with a safe peak: this is harmless. Spotify turns every song to about −14 anyway, and DistroKid has no loudness rule. The master is accepted automatically, with a plain note such as "Spotify will turn it down 1.3 dB. Nothing to do."
     - There is no manual "accept" button.
   - **Vocal check fails twice → no loop.** The failure is stored with its reason, `album_vocal_status: 'print_failed'`. LEARNING says: "Couldn't prepare Song 2's vocal check: <reason>." It offers [Try again] and [Skip the vocal check for this song]. Skipping is a per-song flag, shown on the song as "vocal not checked (skipped)". The song can then pass on the other checks. Silently treating a vocal song as instrumental would hide a buried vocal, so the skip is shown, never hidden.
   - **Plain ▶ Play** is enabled whenever the master exists, even with no references.
2. **Spectrum check ("weird frequencies")** on each finished master. It is a measured, rule-based scan whose findings are given in plain words, each with a frequency, the times where it happens, a severity, and a picture.
3. **"Ready to upload?" per song**, covering:
   - what was done;
   - DistroKid and Spotify audio requirements;
   - the spectrum check;
   - what could sound better;
   - which installed plugin could help.

   An album summary line appears on the ALBUM tab next to Check & export.
4. **Plugin suggestions.** Every "could sound better" or spectrum finding names one plugin from the owner's scanned inventory, with a starting setting in plain words. These are suggestions only. Applying them is Hermes's job in project 3.

## Non-goals

- No automatic EQ or plugin processing based on the findings (that is project 3).
- No promise that DistroKid or Spotify will "approve" a release. DistroKid also reviews metadata, artwork and rights. The app checks the audio requirements only and says so: "meets the audio requirements", never "approved".
- No AI vision verdict on the spectrogram. The local vision model can make things up, and a measured rule is trustworthy. The picture is for the owner's eyes.
- No new dependencies.

## Anti-goals

- **A wall of numbers.** Every row leads with ✅ / ⚠ / ✖ and a sentence. Numbers come second.
- **A finding with no "so what".** Every ⚠ says what it means, whether it matters for release, and what to do about it: which plugin, which setting, or "nothing to do".
- **False alarms that train the owner to ignore warnings.** Thresholds are conservative. Notes ("ⓘ") are kept apart from problems (⚠ / ✖).
- **Suggesting a plugin the owner doesn't have.**
- **The QC auto-fix hiding a real peak problem.**

## Approaches considered

### Where the report lives
- **A. Inside each LEARNING song block (chosen).** Two new rows, "Spotify & DistroKid" and "Spectrum", plus a "What was done" fold-out and a "Could sound better" list. LEARNING is already the single "is this song good?" place with the Next-step line. ALBUM gets an album summary line.
- **B. A new RELEASE tab.** Cleaner separation, but it adds another place to look, which goes against "crystal clear".
- **C. Only in the export review.** That comes too late: the owner learns about problems after exporting.

### How "weird frequencies" are found
- **A. Measured rules on a short-time spectrum, in numpy/scipy (chosen).** Deterministic and testable, and it gives exact frequencies and times.
- **B. The local vision model (qwen3-vl) reads the spectrogram.** It already exists for whistles, but it is unreliable as a verdict.
- **C. Both.** Vision as a second opinion can come later if A misses things the owner hears.

## The spectrum check (on the master WAV)

The check analyses the whole file. Each check has a severity:
- ✖ blocks "ready to upload";
- ⚠ means it should be looked at;
- ⓘ is a note.

The thresholds below are starting values. They live in `settings/learning_settings.json` under `spectrum`.

| Check | How it is detected (starting values) | Severity | Plain words + suggestion |
|---|---|---|---|
| DC offset | Mean of each channel above 0.001 (−60 dBFS) | ⚠ | "The waveform is off-centre, which wastes headroom." Pro-Q 4 high-pass at 10 Hz. |
| Sub rumble | Energy below 20 Hz more than −30 dB relative to 20–200 Hz | ⚠ | "Inaudible rumble that eats loudness." Pro-Q 4 high-pass 25 Hz, 24 dB/oct. |
| Mains hum | Persistent narrow peaks at 50 or 60 Hz plus ≥ 2 harmonics, standing out ≥ 10 dB from neighbouring frequencies for > 50 % of active time | ⚠ | "Electrical hum at 60 Hz." Pro-Q 4 notches at 60/120/180 Hz, Q 20, −12 dB. |
| Ringing resonance / whistle | A narrow peak (≤ 1/6 octave) between 150 Hz and 16 kHz standing out ≥ 12 dB from a smoothed spectrum, lasting > 2 s, outside the vocal-stem whistle scan's coverage; up to 5 findings with their times | ⚠ | "A tone rings at 3.2 kHz (0:42–1:10)." Pro-Q 4 dynamic notch at that frequency, Q 8, −4 dB; or soothe2 if there are more than 3 resonances in 2–8 kHz. |
| Lossy-source cutoff | Hard drop over 30 dB within 500 Hz, somewhere between 15 and 20 kHz, across the song | ⓘ | "Top end stops at 16 kHz: a source was an MP3 (common with Suno exports). Not a release problem; air EQ can't bring it back." |
| Ultrasonic junk | Energy above 20 kHz (at 44.1/48 kHz) more than −40 dB relative to the full band | ⚠ | "Inaudible high noise that may alias." Pro-Q 4 low-pass 20 kHz. |
| Harshness | Reuses the LEARNING car harshness result | — | Not repeated here. It goes in "Could sound better". |

- Every finding carries `freq_hz`, `times` (up to 3 ranges), `severity`, a `code`, and FR/EN text.
- A spectrogram PNG is rendered with the existing `spectral_vision.render_spectrogram`. Findings are drawn on it as labelled markers.
- Results are cached by master hash plus spectrum settings, the same way LEARNING checks are.

## Spotify & DistroKid row

| Check | Rule | Severity |
|---|---|---|
| Format | WAV, 16- or 24-bit PCM, 44.1 kHz or higher, stereo | ✖ |
| Clipping | Any sample at full scale | ✖ |
| True peak | ≤ −1.0 dBTP | ✖. Above −1 dBTP the master is not ready, because streaming encoders distort it. |
| Silence | Not silent; lead ≤ 2 s, tail ≤ 10 s | Silent ✖; long lead or tail ⓘ |
| Length | ≥ 30 s (Spotify counts a play at 30 s) | ⓘ |
| Loudness | The integrated LUFS is reported. It is never a failure. | ⓘ "Spotify will turn it down X dB" / "…up X dB (limited by peak)" |

The row reuses `release_preflight.analyze_wav` (already used on export) and adds the 30 s length note. Its text makes the scope clear: "Meets DistroKid and Spotify audio requirements. Metadata, artwork and rights are checked by DistroKid when you upload."

## "What was done"

This is a fold-out list in plain words, built from the album result that already exists. Each item appears only when it applies:
- cleanup;
- group gains (for example "vocal +1.5 dB");
- saturation (on which stems);
- de-sizzle;
- the chosen mix;
- Auto Master: "gain +3.2 dB, limiter caught peaks up to 2.1 dB, result −14.1 LUFS / −1.2 dBTP";
- the QC auto-retry, when it happened.

The builder maps each field from the existing album result. Anything missing is left out, never shown as "unknown".

## "Could sound better"

This is a short list, most important first, at most 5 items. It is built from:
- the LEARNING verdict reasons (vocal buried, harsh, bass swell, mono, earbuds harsh, thin bass on phone);
- the spectrum findings;
- low ratings.

Each item has:
- the sentence;
- an **installed** plugin;
- a starting setting in plain words.

For example: "Vocal gets buried in the car. Try Pulsar Vocal Studio or Nectar 4 on the vocal stem: +1.5 dB presence around 2–4 kHz, or raise the vocal 1 dB."

## Plugin suggestions

- A small module maps each finding code to an ordered list of plugins, the first one installed wins, plus a setting template. Installed plugins are read from `src/mastering_lab/plugin_inventory.json`, matched by name, case-insensitive.
- Starting map (the builder may extend it):
  - Resonances and hum: Pro-Q 4 → TDR Nova.
  - Many resonances or harshness: soothe2 → Pro-Q 4 dynamic.
  - Sibilance: Pro-DS → Nectar 4 DeEsser.
  - Buried vocal: Pulsar Vocal Studio → Nectar 4 → Pro-Q 4.
  - Bass swell: Pro-MB → Pro-Q 4 dynamic.
  - Rumble, DC and ultrasonic: Pro-Q 4 → TDR Nova.
  - Thin bass on phone: Saturn 2 (bass band) → Nectar 4 Saturation.
  - Peak problems: Pro-L 2.
- When no mapped plugin is installed, the suggestion is written generically ("an EQ notch at …"). A plugin the owner doesn't have is never named.

## Next step and the PASS rule

- **READY TO UPLOAD** (per song) = GOOD EVERYWHERE (or instrumental, a cappella, or vocal-skipped as above) **and** no ✖ in Spotify & DistroKid **and** no ✖ in Spectrum. A ⚠ in Spectrum doesn't block, but it appears in "Could sound better".
- New Next-step codes, placed after the current rating and NOT YET steps:
  - `print_failed` (Try again / Skip vocal check)
  - `release_blocked` ("Song 2: true peak too high for streaming. Produce again.")
  - `review_spectrum` (shown once per song when there are ⚠ findings: "Song 2 has a ringing tone at 3.2 kHz. Look at it: ▶ / picture. Suggested fix: Pro-Q 4 notch.")

  The `review_spectrum` step has a [Got it] button that marks the finding as seen, keyed by master hash.
- The final step changes to: "All 4 songs are ready to upload. Next: Check & export on the ALBUM tab."
- ALBUM summary line: "Ready to upload: 3 of 4 · Song 2: true peak too high", with a link to LEARNING.

## Constraints

- No new dependencies. Use only numpy, scipy, soundfile, pyloudnorm, PySide6 and FFmpeg.
- FR/EN for every string.
- Work stays off the GUI thread.
- Results are cached by master hash.
- Thresholds live in `learning_settings.json` and are coerced like the margins.
- The full suite stays at the baseline: no new failures.
- Version 0.31.0.
- When the work is done and reviewed, merge to `main` (the owner asked for that), using a fast-forward where possible.

## Left to the builder

- The exact peak-picking algorithm and smoothing, within the thresholds above.
- The spectrogram marker drawing style.
- The layout of the fold-out and the list inside the existing song block.
- How the QC retry computes its corrected gain from the measurements Auto Master already takes.
- Test fixtures: synthetic tones, hum, DC and lowpassed noise.

## Settled after the builder check (all Claude's calls; the owner delegated the design)

1. **Peak thresholds.** These are the same numbers for QC sorting and for the Spotify & DistroKid row. They supersede the true-peak row above.
   - ✅ when true peak ≤ −0.95 dBTP. The 0.05 allows for measurement noise around Auto Master's −1 target.
   - ⚠ between −0.95 and −0.5 dBTP: "Very close to the limit; fine for DistroKid, some encoders may add slight distortion."
   - ✖ above −0.5 dBTP, or with any positive sample peak.
   - The numbers live in settings.
2. **QC retry.** The retry runs once, only for Auto Master's own conditions: loudness off by more than 1 LU, true peak over target, or a positive sample peak.
   - On a loudness miss, the gain is corrected from the measured LUFS.
   - On a peak miss, the limiter ceiling is lowered by 0.5 dB and the gain is corrected.
   - The retry is stored as `qc_retry: {reason, before, after}` in the result and shown in "What was done".
   - [Produce again] is never offered for a ✖ that survived the retry, so there is no loop. Instead the step explains that the mix peaks too hard before mastering, points to the ALBUM tab, and suggests Pro-L 2 or lowering the loudest group.
3. **Where state lives.**
   - In `learning_state.json`:
     - "Skip vocal check": keyed by track path, so it survives re-renders.
     - Spectrum "Got it": keyed by master hash.
   - In the album result: `print_failed` with its reason, written by the stem pipeline.
   - "Accepted with a note" is **computed** from the measured numbers each time and never stored. This means the v0.30.0 `needs_review` masters are re-sorted automatically when the app loads, with no migration.
   - Existing `no_vocal_stem` songs become instrumental ✅ immediately.
4. **Whistle scan.** The old vocal-stem whistle scan (STEM+ Console, manual) stays as it is and is not part of the report. The master spectrum check is the only spectrum source in the report, covering 150 Hz–16 kHz. There is no merging.
5. **Guarding against music being mistaken for problems.** A finding needs all three of these:
   - the peak is narrow (≤ 1/6 octave);
   - its frequency is stable (within ±1 FFT bin);
   - it is stationary: present in at least 60 % of active frames, with low level variation compared with the music around it.

   Hum also needs at least 2 harmonics, and it must be present in the quietest 10 % of active frames, where bass notes are unlikely to be held.

   Acceptance has two parts:
   - synthetic fixtures (tone, hum, DC, rumble, low-passed noise) are detected, and clean pink noise or a varied note sequence gives no findings;
   - on the owner's 4 current album masters the check produces no ✖ and at most 1 ⚠ per song. If it produces more, the thresholds are raised and the change is noted in the docs.
6. **Plugin matching.** Names are normalised: lower case, spaces, hyphens and `_x64` removed, vendor prefixes ("fabfilter", "izotope") dropped. A match is a substring match on the normalised name. Bundle and file entries with the same name count as one.
   - The inventory is read only and never refreshed. If it is missing, the suggestion is generic and adds "Re-scan plugins in the Plugins menu".
   - Single Nectar modules are mapped directly. For example, EQ suggestions can name "Nectar 4 Equalizer" and sibilance suggestions "Nectar 4 DeEsser".
7. **Vocal detection** stays `stem_inspector.classify_stem`. Claude's call: add `'vox'` to its vocal keywords, so a "Vox.wav" is not silently treated as instrumental. The hint says "name its stem file with 'vocal' or 'vox'".
8. **One set of release rules.**
   - A single function (`release_rules.evaluate(preflight_result, settings)`) turns `analyze_wav` output into the ✅/⚠/✖/ⓘ rows. LEARNING and the ALBUM export review both use it, so the same file always gets the same verdict.
   - Clipping uses `analyze_wav`'s definition (≥ 0.9999).
   - Tail silence ⓘ at > 10 s and length ⓘ at < 30 s replace the old warnings.
9. **When things are analysed.** The spectrum and release analysis runs from LEARNING's existing refresh (at startup, when the tab opens, after a batch), in the background, cached by master hash. Songs not analysed yet show "checking…" and never "not ready". ALBUM's summary reads the cached results.
10. **Merge.** `main` already equals this branch (`d19a0ca`). The finished work is fast-forwarded to `main` and pushed, as the owner asked. This spec is committed with the work.

## Added at approval: findings are fixes the AI can apply later

The owner's goal is a workflow in which the AI analyses and fixes the pre-master, the owner adjusts, and the AI then masters to a professional, deliverable grade. This design is step 1 of that path: the AI's "eyes". To prepare for step 2, every "could sound better" item and every spectrum finding is also stored as a **structured fix proposal**, not only as text:

```json
{"code": "resonance", "target": "master" | "<stem group>", "plugin": "FabFilter Pro-Q 4",
 "action": "dynamic_notch", "params": {"freq_hz": 3200, "q": 8, "gain_db": -4},
 "evidence": {"times": [[42.0, 70.0]], "prominence_db": 14.2}, "severity": "warn"}
```

- Proposals are stored with the check result in `learning_state.json`, keyed by master hash.
- `params` use a small fixed vocabulary per action, bounded like Hermes's EQ moves. A later step can then validate them and run them through the existing plugin host (`fx_chain` / `render_approved_eq`).
- Nothing applies them in this project.

Roadmap, for context only and not in scope:
2. AI pre-master: per-stem, per-instrument fixes on the installed plugins, kept only if re-measuring shows an improvement.
3. A handover screen where the owner keeps, adjusts or undoes each fix with A/B before mastering.
4. AI master: tonal balance toward the references, then Pro-L 2 and the release check.
5. A learning loop: ratings, car checks and keep/undo decisions train the AI.
