# AI pre-master per stem (v0.32.0)

Status: prepared, not merged. The acceptance numbers below are from before the judge and cache fixes (R25 to R28). The re-run after those fixes has not finished yet: the system stopped it for low memory. The owner's listening check has not been done yet.

## What the owner sees
- ALBUM page: an **AI pre-master** switch, on by default and saved in settings. With it on, each stem is cleaned before the mix. With it off, songs are produced exactly as in v0.31.0. Changing the switch marks masters as needing a re-produce, and the next step says so.
- Per song: a summary line (fixes, stems, Hermes or rule defaults, stand-ins), **Before / After** buttons that play the balanced premix without and with the pre-master at the same loudness, and a "What was done" list: stem, plugin or "stand-in for <plugin>", the move in plain words, and the reason. Fixes the judge dropped are listed under "Tried, not kept" with the judge's reason.
- Status bar: about 1.5 s after launch, a background plugin check starts ("Checking your plugins: Saturn 2 (2 of 5)..."), then says how many plugins are ready and what to do for any that need attention. It never blocks the window.
- Every state has a Next-step line with one action.

## How it works
1. Each stem gets a role from its name (lead vocal, backing vocal, drums, bass, guitar, keys, synth, strings, other).
2. It is measured: third-octave bands, rings, noise floor, stereo correlation, bleed, masking of the lead vocal.
3. Rules turn the measurements into candidate fixes from a small fixed list: low/high cut, bell, notch, dynamic notch, de-harsh, high shelf, saturation, compression, expansion, width, level/mute.
4. Hermes (`hermes3:8b` on Ollama) chooses per fix: apply or not, a strength of 0.25 to 1.0, and a short reason. A bad answer is rejected, not clamped; the rule defaults are used and the report says why.
5. Each move is rendered by the real plugin once it passes its check, or by a stand-in. Prints are written to `<job cache>/premaster/`; the stem files are never changed.
6. A judge re-measures each stem and drops fix families that did not do their job or caused harm, then checks the whole balanced premix (vocal clarity on car, phone, earbuds; spectrum findings; peaks). If the mix gets worse it retries with EQ cuts only, then falls back to no pre-master, and says so.

## Plugins on this machine
From `settings/plugin_calibration.json` and `src/mastering_lab/plugin_inventory.json` on 2026-12-08:

| Slot | Plugin | State |
|---|---|---|
| EQ (cuts, bells, notches, dynamic notch, de-harsh, shelf) | FabFilter Pro-Q 4 | real, check passed |
| Saturation | FabFilter Saturn 2 | real, check passed |
| Compression | FabFilter Pro-C 3 | real, check passed |
| Vocal de-ess | FabFilter Pro-DS | real, check passed (not used in the acceptance run: the judge dropped the lead vocal de-ess) |
| Expansion | FabFilter Pro-G | real, check passed (not used in the acceptance run: the judge dropped it) |
| Width | none yet | stand-in (numpy modulated doubler, high-passed at 250 Hz) |
| Level / mute | none | plain gain |

Timeless 3, Nectar 4 (Dimension, DeEsser and others) and soothe2 are installed but have no recipe yet.

## Acceptance run (Sunrise Always Meant Goodbye, rule defaults, Hermes off)
`FRANKENSTEM_ACCEPTANCE=1 python -m pytest tests/test_premaster_acceptance.py -q -s`, real JUCE host, current calibration. Result: **5 passed, 3 failed.** Thresholds are the spec's and were not changed.

| Check | Target | Measured | Result |
|---|---|---|---|
| Mode | `full` | `full` | pass |
| Balanced premix 300 Hz-2 kHz, After vs Before, loudness-matched | down 0.5 to 2.5 dB | **+0.21 dB** | fail |
| Lead vocal print L/R correlation | below 0.98 | **0.9993** (source 0.9993) | fail |
| Bass print energy at 1.25 kHz and above | down 10 dB or more | -17.93 dB | pass |
| Other | muted | muted (print peak -240 dBFS) | pass |
| First run time | under 120 s | 65.4 s | pass |
| Second run, same cache | under 10 s | **46.9 s** | fail |
| Stem files unchanged | yes | yes (sha256 before = after) | pass |

Whole-mix judge: kept (`ok`). Vocal clarity before / after: car 3.35 / 3.40, phone 3.37 / 3.31, earbuds 3.04 / 3.05. Mix peak before mastering -0.77 / -0.71 dBFS.

What was kept per stem:
- Lead vocal: low cut (Pro-Q 4) only. Dropped: notches ("the ring at 744 Hz only fell 2.2 dB, needs 3 dB"), and presence bell, de-harsh, expansion/compression, saturation and width, all with the same reason: "a new ring appeared at 369 Hz (13 dB)".
- Backing vocals: low cut (Pro-Q 4). Notches dropped ("ring at 311 Hz only fell -8.3 dB").
- Drums: nothing ("energy below 35 Hz only fell 2.0 dB, needs 3 dB").
- Bass: low cut and low-pass (Pro-Q 4), compression (Pro-C 3), low saturation (Saturn 2).
- Guitar: low cut, mud bell, de-harsh (Pro-Q 4), saturation (Saturn 2). Notches dropped ("ring at 1248 Hz only fell 1.4 dB").
- Synth: low cut (Pro-Q 4). Notches dropped ("ring at 369 Hz only fell -9.5 dB").
- Other: muted.

Why the three misses (fixed since by rulings R25 to R28, see below; numbers to be re-measured):
- The lead vocal width and the mix mid-cut depend on the lead vocal and the ring notches, which the stem judge dropped. A negative "fall" (-8.3, -9.5 dB) means the measured ring prominence went up after the notch; the ring is measured against the smoothed spectrum, and a nearby low cut lowers that baseline. The "new ring at 369 Hz" on the lead vocal is blamed on every character family at once.
- Only the stem prints are cached. The second run still measures every stem and renders two balanced premixes.

## Judge and cache fixes (R25 to R28)
- R25: a new ring counts only if it is at least 3 dB more prominent than in the source at that frequency, and its own level rose. It is blamed only on a bell, notch or de-harsh band centred within 1/2 octave of it. Saturation, compression, expansion and width are only blamed for clipping (and width for the mono fold-down). If no band is near, all fixes are kept and the stem gets a note.
- R26: a notch is judged on the level at the ring (+-1/24 octave) relative to the stem's broadband level, not on prominence. Static notches must fall min(3, 0.8 x depth) dB; dynamic notches min(3, 0.5 x range) dB.
- R27: a low cut is judged on the energy below 0.7 x its frequency (3 dB); nothing real there means kept.
- R28: the whole result is cached by the pre-master signature (plus track gains, the owner's saturation choices and the judge settings). An identical second run returns the same report. Fallbacks and errors are not cached.

## Second run with Hermes on (reported, not gated)
Hermes answered for 6 of 7 stems (`partial`); the bass answer was rejected ("missing candidate id 3 Bass:saturation:1"), so the bass used the rule defaults. What Hermes changed against the rule defaults:
- Other: turned down -6 dB instead of muted (print peak -61.8 dBFS).
- Guitar: different strengths for the mud bell, de-harsh and saturation.
- Everything else as the defaults. The judge then dropped the same families as in the Hermes-off run.
Mix 300 Hz-2 kHz: +0.12 dB. Lead vocal correlation 0.9993. Bass at 1.25 kHz and above -17.93 dB. Time 95.8 s (includes the Hermes calls).

## Where state lives
- Prints and Before/After: `<output>/premixes/<song>-<hash>/premaster/`; prints are cached by source, plan, calibration and rules version.
- Plugin check results: `settings/plugin_calibration.json`.
- Pre-master record per song: with the song's entry in `settings/learning_state.json`.
- The switch: `album_premaster_enabled` in `settings/album_project.json`.

## Known limits
- Width is a stand-in until a Timeless 3 or Nectar 4 Dimension recipe exists.
- Nectar 4, Timeless 3 and soothe2 recipes come later.
- The teacher AI (a paid model coaching Hermes on first runs) comes later.
- The acceptance targets above are not all met yet; see the three misses.
- When the audio meets the rules, the release check says it "meets the audio requirements". Listening is still the final check.

## Next step for the owner
1. Launch FRANKENSTEM and look at the status bar: about 1.5 s after launch it should show the plugin check, then how many plugins are ready.
2. In ALBUM, with the **AI pre-master** switch on, produce *Sunrise Always Meant Goodbye*.
3. Open LEARNING and play **Before** and **After**. Say whether After sounds better, the same, or worse.
