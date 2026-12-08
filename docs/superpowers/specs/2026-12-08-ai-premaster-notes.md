# Step 2: AI pre-master per stem. Brainstorm notes (in progress)

Status: brainstorming. No design doc yet. These notes are the handoff between sessions; the owner runs `/clear` between them.

**NEXT ACTION:** the spike is RENDERED (2026-12-08). Wait for the owner's listening verdict on `output/step2-spike/sunrise-before.wav` vs `sunrise-after.wav` (and `stems/`), then bring it back into the brainstorm: approaches, then the design doc, then the plan.

## Spike result (2026-12-08)

- Script: `output/step2-spike/render_spike.py`; per-stem list in `output/step2-spike/README.md`; numbers in `spike_log.json`.
- Both files matched at -16.6 LUFS, no limiter (peaks -1.7 / -1.0 dBFS).
- **Pro-Q 4 is now fully drivable** through the host: shape, slope, Q, dynamic range and threshold mappings were probed and every value read back correctly:
  - Shape = index/10 (0 bell, 0.1 low shelf, 0.2 low cut, 0.3 high shelf, 0.4 high cut, 0.5 notch, 0.7 band pass, 0.8 tilt, 1.0 all pass);
  - Slope: 0.1 = 6, 0.2 = 12, 0.3 = 18, 0.4 = 24, 0.6 = 36, 0.7 = 48 dB/oct;
  - Q = 0.025·1600^norm; Gain and Dynamic Range = (dB+30)/60;
  - Threshold = (dB+60)/60 for -48..0 dB (non-linear below); Dynamics Auto = 0, Manual = 1;
  - 24 parameters per band (band N base = (N-1)·24).
- Stand-ins (numpy): Pro-G expander, Pro-C 3 compression, Saturn 2 (app curves), doubler for width.
- Measured effect: mix 300 Hz–2 kHz down ~1.2 dB, 2k+ up ~0.5 dB; lead vocal correlation 0.999 → 0.969 (subtle width); bass above 1 kHz down 11–28 dB, but the low-band saturation added little 300–800 Hz (about +1 dB relative): bass "presence" may need a stronger move.

## Decided by the owner

- **Fixes are applied automatically** (option A). The AI's fixes go straight into the master until step 3 (the handover screen) exists. The owner gets a Before/After A/B and a "What was done" list, and one switch turns it all off.
- The blueprint is the owner's old manual tool, at `E:\Losing Motivation EP\All We Know Is Falling\mastering\`:
  - `make_presets.py` writes per-stem Pro-Q 4 `.ffp` presets;
  - `make_sheets.py` writes the worksheets, for example `worksheets\stem - Everyday.txt`.

  The owner wants this done **automatically, using all of their VSTs** (the old tool only used Pro-Q 4).
- What the owner hears (it varies by song):
  - drums are usually best;
  - guitar can sound flat;
  - the vocal should be wider and more precise;
  - the bass sometimes feels absent;
  - piano is good but not perfect;
  - the "other" stem holds unwanted noises, but removing them sounds weird because of the bleed, so **turn them down, don't remove them**.

## Rules from the old tool (keep them)

- **Low cut on every stem,** placed an octave below the lowest band that still carries real level.
- **Vocals:**
  - dynamic de-harsh bands at 3k and 7k;
  - a small 10k shelf down;
  - **never boost above 8 kHz** (that raises the separation artifacts); use Saturn 2 tape for air instead.
- **Bass:** low-pass at about 800 Hz to 1 kHz (everything above is bleed). The old rule was no compressor, because it raises the junk between notes. That only holds while the bleed is still there.
- **Guitar, keys and strings:** low cut plus a dynamic de-harsh band at 2.8k.
- **Drums and percussion:** low cut only.
- **Size limits on moves:**
  - damp each correction to 70%;
  - clamp to ±2.5 dB;
  - drop moves under 0.25 dB.
- **Pro-Q 4 `.ffp` encoding** (verified in the old README):
  - Frequency = log2(Hz);
  - Gain = dB;
  - Q = 0.025·1600^norm;
  - Shape: 0 bell, 1 lowshelf, 2 lowcut, 3 highshelf, 4 highcut;
  - Dynamic Range < 0 ducks.

## Measured on Sunrise Always Meant Goodbye

Seven stems, 48 kHz, 16-bit, 183.7 s. The script is `output/step2-spike/stem_listen.py` and the raw numbers are in `output/step2-spike/sunrise.json` (gitignored). The proposed fixes use the owner's plugins.

- **Lead vocal:**
  - Measured:
    - mono (correlation 0.999);
    - energy piles up at 700 Hz–1.1 kHz, with narrow rings at 744, 990, 1113 and 1482 Hz (+12 to 15 dB);
    - 3–5 kHz sits 13–17 dB down;
    - between phrases there is rumble below 125 Hz and hiss above 5 kHz.
  - Fixes:
    - Pro-Q 4: low cut at about 140 Hz, dynamic notches −3 to −5 dB, and a wide +1.5 dB at 3.5k;
    - Pro-DS;
    - light Pro-C 3;
    - Pro-G as a soft expander, about −6 dB;
    - width from a low-blend doubler (Nectar 4 Dimension, or Timeless 3 short delays).
- **Guitar:**
  - Measured:
    - louder than the vocal in 3–6 kHz (by 2.1 dB), which masks it;
    - mud at 160–200 Hz;
    - rings at 744, 164 and 1248 Hz;
    - dull above 6k;
    - its air band follows the drums closely (0.69), which is cymbal bleed.
  - Fixes:
    - Pro-Q 4: low cut at 80 Hz, −2 dB at 180 Hz, notches, and a dynamic −2 dB at 2.8–3.2k;
    - Saturn 2 light tape for sparkle (no top EQ boost).
- **Bass:**
  - Measured:
    - almost nothing at 250–800 Hz (−24 to −46 dB), which is why it is "absent" on small speakers;
    - above 1k there is only bleed and rings (1.4k, 2.3k, 3.4k);
    - the level swings by about 9 dB.
  - Fixes:
    - Saturn 2 warm tube on the low band only, to create harmonics;
    - Pro-Q 4: low cut at 30 Hz and low-pass at about 1k;
    - gentle Pro-C 3.
- **Backing vocals:**
  - Measured: already wide (0.70), with rings at 627 Hz (+24 dB), 1254 and 311 Hz.
  - Fix: Pro-Q 4 notches and a low cut at about 180 Hz.
- **Drums:**
  - Measured: clean.
  - Fix: a low cut at 35 Hz only.
- **Synth:**
  - Measured: bright and wide, with some vocal bleed and rings at 369 Hz–1.1k.
  - Fix: a low cut at about 250 Hz and small notches.
- **Other:**
  - Measured: almost silent (peak −56 dBFS), holding a 1.6 kHz whine and its harmonics.
  - Fix: here it can be muted. When "other" holds real music, the rule is to turn it down instead.

## Facts from the codebase that matter

- Today the stems get no EQ or FX (`album_stem_pipeline.master_stem_folder` sets `eq=False` and `fx_chain=[]`). Only the user's saturation and de-sizzle run, and both are numpy, not VSTs. Hermes sets group gains of ±1 dB only (`album_ai_brain`).
- Only 5 groups exist (`auto_mix_candidates._group`). Keys, synth and strings fall into "other". Proposal: give keys/piano and the noise stems their own rules.
- **Only Pro-Q 4 can be controlled precisely today** (`proq4.py`, `ai_fx_intelligence.render_approved_eq`, with readback checking).
  - The JUCE host (`native/src/main.cpp`, `host.run_host`) accepts many `--set INDEX:VALUE` in one render, plus `--state-in` and `--state-out`.
  - Saturn 2, Pro-C 3 (partly calibrated: `pro_c3_calibration.py`), Pro-DS, Pro-G, Nectar and soothe2 need parameter calibration before the AI can drive them. That is the parked "calibrate plugins" task.
- Step 1 left structured fix proposals in `learning_state.json` and the LEARNING checks (car, phone, earbuds, spectrum). They can be the "keep only if it measures better" judge.

## The spike (throwaway, not app code)

- **Goal:** let the owner hear whether this direction is right before designing it.
- **Output:**
  - `output/step2-spike/sunrise-before.wav`: stems summed as they are.
  - `output/step2-spike/sunrise-after.wav`: stems with the fixes, then summed.
  - Both loudness-matched, with a short readme of what was applied to each stem.
- **Tools:**
  - Pro-Q 4 through the host where its mapping is known (see `proq4.py` and `eq_audition` calibration);
  - the app's numpy saturation (`album_saturation_preview` / `stem_saturation`) standing in for Saturn 2;
  - numpy or scipy for anything the host can't drive yet (expander, doubler). Note in the readme which ones were stand-ins.
- Do not change app code. Do not master; at most a quick peak-safe gain so both files can be compared.

## Still open (for after the spike)

- The paid "teacher AI" (see memory `frankenstem-teacher-ai-idea`): it proposes moves from the numbers, and the measurements decide.
- Calibrating plugins: which ones and in what order, as part of step 2.
- How width is done (a doubler on the stem, or a blend with the backing vocal).
- The approaches message, then the design doc, then the builder check, then the plan.
