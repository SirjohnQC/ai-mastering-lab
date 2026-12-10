# AI pre-master per stem (v0.32.0)

Status: prepared, not merged. The acceptance numbers below were measured on 2026-12-09, after the judge and cache fixes (R25 to R28), the run-key Before/After files, the 1 dB notch rule (R33) and notches judged one at a time (R34). All 8 checks pass (mid-range -0.88 dB, target -0.5 to -2.5 dB): the pre-master meets the audio requirements. The owner's listening check has not been done yet.

## What the owner sees
- ALBUM page: an **AI pre-master** switch, on by default and saved in settings. With it on, each stem is cleaned before the mix. With it off, songs are produced exactly as in v0.31.0. Changing the switch marks masters as needing a re-produce, and the next step says so.
- Per song: a summary line (fixes, stems, Hermes or rule defaults, stand-ins), **Before / After** buttons that play the balanced premix without and with the pre-master at the same loudness, and a "What was done" list: stem, plugin or "stand-in for <plugin>", the move in plain words, and the reason. Fixes the judge dropped are listed under "Tried, not kept" with the judge's reason; a dropped notch is listed on its own with its frequency.
- Status bar: about 1.5 s after launch, a background plugin check starts ("Checking your plugins: Saturn 2 (2 of 5)..."), then says how many plugins are ready and what to do for any that need attention. It never blocks the window.
- Every state has a Next-step line with one action.

## How it works
1. Each stem gets a role from its name (lead vocal, backing vocal, drums, bass, guitar, keys, synth, strings, other).
2. It is measured: third-octave bands, rings, noise floor, stereo correlation, bleed, masking of the lead vocal.
3. Rules turn the measurements into candidate fixes from a small fixed list: low/high cut, bell, notch, dynamic notch, de-harsh, high shelf, saturation, compression, expansion, width, level/mute.
4. Hermes (`hermes3:8b` on Ollama) chooses per fix: apply or not, a strength of 0.25 to 1.0, and a short reason. A bad answer is rejected, not clamped; the rule defaults are used and the report says why.
5. Each move is rendered by the real plugin once it passes its check, or by a stand-in. Prints are written to `<job cache>/premaster/`; the stem files are never changed.
6. A judge re-measures each stem and drops fix families that did not do their job or caused harm (notches one at a time), then checks the whole balanced premix (vocal clarity on car, phone, earbuds; spectrum findings; peaks). If the mix gets worse it retries with EQ cuts only, then falls back to no pre-master, and says so.

## Plugins on this machine
From `settings/plugin_calibration.json` and `src/mastering_lab/plugin_inventory.json` on 2026-12-08:

| Slot | Plugin | State |
|---|---|---|
| EQ (cuts, bells, notches, dynamic notch, de-harsh, shelf) | FabFilter Pro-Q 4 | real, check passed |
| Saturation | FabFilter Saturn 2 | real, check passed |
| Compression | FabFilter Pro-C 3 | real, check passed |
| Vocal de-harsh / de-ess | FabFilter Pro-DS | real, check passed (kept on the lead vocal) |
| Expansion | FabFilter Pro-G | real, check passed (kept on the lead vocal) |
| Width | stand-in for Nectar 4 Dimension | stand-in (numpy modulated doubler, high-passed at 250 Hz) |
| Level / mute | none | plain gain |

Timeless 3, Nectar 4 (Dimension, DeEsser and others) and soothe2 are installed but have no recipe yet.

## Acceptance run (Sunrise Always Meant Goodbye, rule defaults, Hermes off)
`FRANKENSTEM_ACCEPTANCE=1 python -m pytest tests/test_premaster_acceptance.py -q -s`, real JUCE host, current calibration, 2026-12-09. Result: **8 passed** (116.4 s for all three runs). Thresholds are the spec's and were not changed.

| Check | Target | First run | Second run (same cache) | Result |
|---|---|---|---|---|
| Mode | `full` | `full` | `full` | pass |
| Balanced premix 300 Hz-2 kHz, After vs Before, loudness-matched | down 0.5 to 2.5 dB | -0.88 dB | -0.88 dB | pass |
| Lead vocal print L/R correlation | below 0.98 | 0.9691 (source 0.9993) | 0.9691 | pass |
| Bass print energy at 1.25 kHz and above | down 10 dB or more | -17.93 dB | -17.93 dB | pass |
| Other | muted | muted (print peak -240 dBFS) | muted | pass |
| Run time | first under 120 s, second under 10 s | 48.5 s | 0.01 s, same report | pass |
| Stem files unchanged | yes | yes (sha256 before = after) | yes | pass |

Whole-mix judge: kept (`ok`). Vocal clarity before / after: car 3.35 / 3.42, phone 3.37 / 3.35, earbuds 3.04 / 3.00 (allowed drop 3 dB). Mix peak before mastering -0.77 / -0.96 dBFS.

What was kept per stem:
- Lead vocal: low cut, dynamic notches at 744, 990 and 1113 Hz, presence bell, high shelf (Pro-Q 4), de-harsh (Pro-DS), expansion (Pro-G), compression (Pro-C 3), saturation (Saturn 2), width (stand-in for Nectar 4 Dimension). Dropped: the 1482 Hz notch ("the ring at 1482 Hz only fell 0.8 dB (needs 1 dB)"). Notes: new rings at 246 Hz (19.9 dB) and 369 Hz (13 dB) match no EQ move within 1/2 octave, so all fixes are kept.
- Backing vocals: low cut and three notches (Pro-Q 4). Dropped: the 627 Hz notch, nearest the new ring ("a new ring appeared at 492 Hz (14.6 dB)", harm under R25).
- Drums: low cut (Pro-Q 4).
- Bass: low cut and low-pass (Pro-Q 4), compression (Pro-C 3), saturation (Saturn 2).
- Guitar: low cut, two notches, mud bell, de-harsh (Pro-Q 4), saturation (Saturn 2). Note: new ring at 311 Hz (14.2 dB), no EQ move near it.
- Synth: low cut and four notches (Pro-Q 4).
- Other: muted.

How the mid-range got there: -0.15 dB with the old notch needs, -0.43 dB with the 1 dB rule (R33), -0.88 dB once notches were judged one at a time (R34). Nothing else was tuned and no threshold was changed.

## Judge and cache fixes (R25 to R28)
- R25: a new ring counts only if it is at least 3 dB more prominent than in the source at that frequency, and its own level rose. It is blamed only on a bell, notch or de-harsh band centred within 1/2 octave of it. Saturation, compression, expansion and width are only blamed for clipping (and width for the mono fold-down). If no band is near, all fixes are kept and the stem gets a note.
- R26: a notch is judged on the level at the ring (+-1/24 octave) relative to the stem's broadband level, not on prominence. (R33 replaced the need: see below.)
- R27: a low cut is judged on the energy below 0.7 x its frequency (3 dB); nothing real there means kept.
- R28: the whole result is cached by the pre-master signature (plus track gains, the owner's saturation choices and the judge settings). An identical second run returns the same report. Fallbacks and errors are not cached.

## Notch rule (R33, replaces R16, R26's needs and R32)
A notch, static or dynamic, has done its job when the ring's level at the notch centre (+- 1/24 octave, on a fine spectrum of about 1.5 Hz bins averaged over the whole print), relative to the stem's broadband level, fell at least 1 dB. A notch is dropped only when it fell less than 1 dB, or when a new ring is blamed on it (R25). The old needs (min(3, 0.8 x depth) and min(3, 0.5 x range)) could not be reached by a -2.5 dB Q 8 notch. The judge version is now `judge-v4`, so older cached runs are measured again. Other checks are unchanged.

## Notches judged one at a time (R34)
Each notch is judged on its own: it is dropped when its ring fell less than 1 dB, or when a new ring appears and it is the notch centred nearest that ring (within 1/2 octave). The stem's other notches stay. Every other family is still judged as a whole. The judge still re-renders at most once. The judge version is now `judge-v5`.

## Third run with Hermes on (reported, not gated)
Pre-master mode `full`; Hermes answered for 6 of 7 stems (`partial`). The bass answer was rejected ("missing candidate id 3 Bass:saturation:1"), so the bass used the rule defaults. What Hermes changed against the rule defaults:
- Lead vocal: different strengths for the bell, high shelf, de-harsh, expansion, compression, saturation and width.
- Guitar: different strengths for the mud bell, the two notches, de-harsh and saturation.
- Synth: different strengths for the four notches.
- Other: turned down -6 dB instead of muted (print peak -61.8 dBFS).
- Nothing turned on or off.

Then the judge dropped all four lead vocal dynamic notches one by one: with Hermes's strengths the rings at 744, 990 and 1113 Hz fell 0.9 dB and 1482 Hz fell 0.3 dB, each needing 1 dB. (The acceptance printout lists the 744, 990 and 1113 Hz notches as "off" against the Hermes-off run; that is the judge, not Hermes.) It also dropped the backing vocal notch nearest the new 492 Hz ring. Guitar and synth notches were kept.
Results: mix 300 Hz-2 kHz -0.32 dB (not gated; Hermes-off run is the gate). Lead vocal correlation 0.9972. Bass at 1.25 kHz and above -17.93 dB. Clarity after: car 3.49, phone 3.47, earbuds 3.03. Mix peak -0.91 dBFS. Time 63.0 s, including the Hermes calls.

## Where state lives
- Prints and Before/After: `<output>/premixes/<song>-<hash>/premaster/`; prints are cached by source, plan, calibration and rules version.
- Plugin check results: `settings/plugin_calibration.json`.
- Pre-master record per song: with the song's entry in `settings/learning_state.json`.
- The switch: `album_premaster_enabled` in `settings/album_project.json`.

## Known limits
- Width is a stand-in until a Timeless 3 or Nectar 4 Dimension recipe exists.
- Nectar 4, Timeless 3 and soothe2 recipes come later.
- The teacher AI (a paid model coaching Hermes on first runs) comes later.
- With Hermes on, the mid-range cut is smaller (-0.32 dB): Hermes scales the lead vocal's notches down until each falls just under 1 dB, so the judge drops them. The Hermes-off run (-0.88 dB) is the one gated.
- New rings on the lead vocal (246 and 369 Hz) and guitar (311 Hz) are noted but not traced to any EQ move; all fixes on those stems are kept.
- When the audio meets the rules, the release check says it "meets the audio requirements". Listening is still the final check.

## Next step for the owner
1. Launch FRANKENSTEM and look at the status bar: about 1.5 s after launch it should show the plugin check, then how many plugins are ready.
2. In ALBUM, with the **AI pre-master** switch on, produce *Sunrise Always Meant Goodbye*.
3. Open LEARNING and play **Before** and **After**. Say whether After sounds better, the same, or worse.
