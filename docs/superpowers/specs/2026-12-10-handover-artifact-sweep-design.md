# Step 3: the handover, rebuilt as "sounds good + no hidden artifact" (design)

Status: the owner chose to skip the questions ("just get going with your own pick"), so the design calls below are Claude's. Target version: v0.33.0. Branch: `feature/v0.33.0-handover-artifact-sweep`. This builds on step 2 (`2026-12-08-ai-premaster-design.md`, v0.32.0) and on the release-ready spectrum check (`2026-12-07-release-ready-design.md`).

## Intent

The roadmap's step 3 was a "human handover screen", where the owner keeps, adjusts or undoes each AI fix before mastering. When asked, the owner said they need two things from this step and nothing more:

1. **It sounds good** (for an AI song).
2. **No artifact is hidden in the spectrum.**

The owner doesn't want to sit in front of 30 small moves and decide on each one. In their listening check (2026-12-10) the pre-master difference was "very subtle", so a fix-by-fix screen would be busywork. Step 3 therefore becomes: **the AI hunts for hidden artifacts and fixes what it can. The owner gets a short, honest answer per song, can listen to anything that is left, and has one escape hatch if the pre-master makes a song sound worse.**

Suno songs come with their own artifacts: rings and whistles, clicks at the edits, short dropouts. Those are the "hidden" ones. They are masked in the full mix, or too short to show up in the whole-song spectrum that is checked today.

## What is missing today (from the code)

- `spectrum_check.scan_spectrum` runs on the **finished master** only. It looks at the long-term average (DC, rumble, hum, rings over 2 s, lossy cutoff, ultrasonic). Short events (clicks, pops, dropouts) are never looked for.
- The pre-master judge scans the **premix** only for *new* warnings (`judge_mix`). Single stems only get the top-8 ring list from `measure_stem`. An artifact inside one stem that the mix masks is never reported.
- When the judge finds a new ring it can't blame on an EQ move, it keeps all fixes and adds a note (R25). In the acceptance run that happened three times: lead vocal rings at 246 and 369 Hz, guitar at 311 Hz. Nobody ever sees those notes.
- The owner's Before/After choice (`owner_verdict`: after / before / same) is stored, but nothing acts on it. Choosing "Before" changes nothing.
- LEARNING's "hear it" car excerpt plays about 3 dB louder than Before/After (follow-up note). A louder excerpt sounds harsher and misleads the "does it sound good" judgement.

## Goals

1. **Artifact sweep on every stem.** It runs inside the pre-master, on each stem's source and on its final print. It covers the existing spectrum checks plus new short-event checks (clicks/pops, dropouts). Vocal stems also get the existing whistle scan.
2. **Each stem finding gets a label:**
   - *fixed by the AI* (it was in the Suno source and is gone from the print);
   - *in the source, still there*;
   - *added by the pre-master*.
3. **Auto-fix what the toolkit can fix.** One extra pass, judged like every other fix:
   - rings and whistles → dynamic notch (Pro-Q 4);
   - hum → notches;
   - rumble and DC → low cut;
   - ultrasonic → high cut;
   - clicks → a new **de-click stand-in** (numpy; no installed plugin does this).
4. **The pre-master never leaves an artifact it added.** If a finding is "added by the pre-master" after the judge, that stem goes back to its source for this run, and the report says so. This also catches the unblamed R25 rings.
5. **What can't be fixed becomes "Regenerate in Suno".** That covers dropouts, clicks that are too long or too many, and a ring the judge would not let go. Each one shows the stem name and the time, and is saved as a repair marker (`repair_markers`, action `regenerate`, issue `digital_artifact`). The owner fixes it at the source.
6. **The master gets the same short-event checks.** Clicks and dropouts are added to `scan_spectrum`, so the finished file is swept too.
7. **One "Hidden artifacts" row per song in LEARNING:**
   - ✅ "No hidden artifacts: 7 stems and the master checked", or one line per remaining finding with **▶ Listen** (a 4 s excerpt around the time: the stem print alone, then the master);
   - a short "Fixed by the AI" list.
8. **"Sounds good" gets an escape hatch.** When the owner picks **Before** on the existing Before/After choice, the Next step offers **Produce this song without the pre-master** (a per-song override of the album switch). The production is cached, so it is quick. Picking After or Same changes nothing.
9. **Fair listening.** The "hear it" car excerpt is loudness-matched to the Before/After level (follow-up note).
10. **Follow-up m1.** When nothing was printed, "What was done" gets a line saying why.

## Non-goals

- No fix-by-fix keep/undo screen (the owner doesn't want it).
- No stronger pre-master (it could come later, after more listening).
- No change to Auto Master (step 4) and no training (step 5). The new labels and the owner's choices are only recorded.
- No AI vision verdict on spectrograms (same reason as step 1).
- No new dependencies.
- The other parked follow-ups (m2 to m9, T1 to T13, the stale "Kids In Love" line, Pro-DS calibration) stay parked, unless a task touches that exact code anyway.

## Anti-goals (fails even if it works)

- **False alarms.** Suno drums have sharp transients, and songs have real silences and breaks. A click detector that fires on snares, or a dropout detector that fires on a planned stop, teaches the owner to ignore the row. Thresholds are conservative. A dropout counts only when the stem drops out while the other stems keep playing, and only when it is short (20–500 ms). A click counts only when it is broadband and much shorter than a drum hit (≤ 3 ms), and it must stand out from its own stem's local envelope.
- **A "✅ clean" that isn't true.** If a scan fails (unreadable file, too short), the row says "not checked" with the reason, never ✅.
- **The AI making a song worse while hunting artifacts.** Every new fix goes through the judge, and point 4 guarantees no added artifact is left behind.
- **A wall of findings.** At most 5 findings per stem and 8 per song are shown, strongest first. The rest are counted ("and 3 more").
- **Breaking "always show the next step".** Every remaining ⚠ has one action: Listen, Regenerate in Suno, or Got it.

## Approaches considered

- **A. Fix-by-fix handover screen (the roadmap's original idea).** Each fix gets keep, adjust or undo, with A/B. Rejected: the owner's two needs are outcomes, not control. With subtle fixes it is busywork, and it wouldn't find any artifact the AI missed.
- **B. Artifact sweep with auto-fix, plus a short listen-and-escape row (chosen).** It goes after the owner's second need directly, at the stem level where the artifacts hide. It reuses the existing scan, judge, render slots, repair markers and LEARNING block. The owner only acts when something is left over.
- **C. Report only (scan the stems, show the findings, fix nothing).** Cheaper, but the owner would have to do the fixing, and an artifact added by the pre-master could still ship.

## How it works

### Detection (`artifact_sweep.py`, new)
- `sweep_stem(path, settings) -> {'findings': [...], 'error': None}`.
  - It runs `scan_spectrum` (the existing checks, with the stem-tuned `spectrum` settings below).
  - It adds `clicks`: a high-passed (> 2 kHz) first difference, compared against a 50 ms moving median of its own magnitude. A click is an outlier of at least 30 dB (start value), at most 3 ms long, and present in both channels. Runs closer than 10 ms are merged. Up to 3 time ranges are reported, with a count.
  - It adds `dropouts`: 10 ms RMS frames inside the stem's active region. A dropout is a fall of 35 dB or more below the median of the surrounding 1 s, lasting 20–500 ms, while the **sum of the other stems** stays within 6 dB of its own surrounding level. A whole-band silence across all stems is a planned stop, not a dropout.
  - Vocal stems (lead and backing) also get `vocal_whistle.scan_vocal_whistles`. Only its strong candidates (the existing threshold) become `whistle` findings.
- Every finding uses the `spectrum_check` finding shape: `code`, `severity`, `freq_hz`, `times`, `prominence_db`, plus FR/EN text and a suggestion.
- `label_findings(source_findings, print_findings) -> list` matches findings by code, by frequency within RING_TOLERANCE (as in `judge_mix._finding_key`) and by overlapping times for short events. It returns each finding with `origin`: `fixed`, `source` or `added`.
- The master: `scan_spectrum` gets the `clicks` check. Dropouts are not checked on the master, because without stems a dropout can't be told apart from a planned stop. Both appear in the release report's Spectrum row as they do today.
- Thresholds live in `settings/learning_settings.json` under `artifacts` and follow the same pattern as `spectrum`. Their start values are tuned against the owner's real album songs (see Acceptance).

### Fixing (inside `premaster._run`)
After the stem judge and before the whole-mix judge:
1. Sweep the source and the print of each non-silent, non-muted stem, and label the findings.
2. For each `source` finding that has a tool, add a fix to the plan, then render and judge once more:
   - ring or whistle → dynamic notch (`notch`, dynamic, the rules' standard depth);
   - hum → notches;
   - rumble or DC → low cut;
   - ultrasonic → high cut;
   - click → `declick`, a new family and slot with plugin "none" and a numpy stand-in: cubic interpolation over the click span plus 1 ms on each side, only for spans of 3 ms or less.

   The judge gets a `declick` check: the click is gone from the re-sweep, and the RMS of the stem changed by less than 0.1 dB.
3. Sweep the new print again. If any finding is `added`, that stem goes back to its source for this run, with the reason "the pre-master added <finding>; this stem is left untouched". This happens before the whole-mix judge.
4. Every `source` finding still left (no tool, or the judge dropped its fix) gets the suggestion "Regenerate in Suno around <time>". It is written to the song's repair markers, without duplicates, as action `regenerate` and issue `digital_artifact`, with the note "found by the AI sweep".
5. The pre-master report gets `artifacts: {stem: {'fixed': [...], 'left': [...], 'reverted': bool, 'error': str|None}}`. The judge version, rules version and render version go up, so old caches are re-run.

Time budget: the sweep reads each file once per pass. The target is to add no more than 30 % to the first-run time measured in the acceptance run (48.5 s). Cache hits stay under 10 s.

### Showing it (LEARNING song block)
- A new **Hidden artifacts** row, under "Spectrum":
  - ✅ "No hidden artifacts: 7 stems and the master checked."
  - ⚠ "Lead vocal: a click at 1:42. Regenerate that bit in Suno. ▶ Listen". There is one line per remaining finding, stems first, then the master.
  - ⓘ "Fixed by the AI: ring at 1.1 kHz in the guitar, 2 clicks in the drums."
  - "Not checked: <reason>" if a sweep failed.
- **▶ Listen** plays a 4 s excerpt (from 1.5 s before to 2.5 s after the finding) through the existing car player: the stem print alone, then a second click plays the master at the same time. It uses `learning_audio` excerpt helpers and is loudness-matched like Before/After.
- Remaining ⚠ items use the existing "Got it" mechanism (`mark_spectrum_seen`) to stop blocking Ready to upload, exactly like spectrum warnings.

### The escape hatch
- `owner_verdict == 'before'` on the current master → the Next step for that song is "The pre-master sounded worse to you. Produce this song without it." with the button **[Produce without pre-master]**.
- The button sets `premaster_off_songs: [track_path]` in the project (persisted per project, next to the album switch) and starts the usual produce for that song. `can_reuse_master` and the stale check treat a per-song off exactly like the album switch off.
- The ALBUM card says "Pre-master off for this song (you preferred Before)". One click on **Turn it back on** removes the override.
- The choice stays in the learning records (step 5 data).

## Acceptance

Automated (CI-safe, synthetic audio):
- A click (2 ms, broadband) injected into a sine-plus-noise stem is found at the right time. A snare-like hit (20 ms decay) is not.
- A 100 ms dropout in one stem while the others play is found. The same gap across all stems is not.
- A tone injected at 2.4 kHz into a vocal-like stem is found, notched in the pre-master, and labelled `fixed`.
- A forced "added" finding reverts the stem and the report says so.
- De-click: the click is gone and the RMS changes by less than 0.1 dB.
- Labels: fixed, source and added are each tested.
- Per-song override: reuse and stale logic. The Next step after a "Before" verdict.
- The "hear it" excerpt is level-matched within 0.5 dB.

Real audio (manual, `FRANKENSTEM_ACCEPTANCE=1`):
- The step 2 acceptance suite still passes 8 of 8 (mid-range still within -0.5 to -2.5 dB).
- **False-alarm check:** sweep every stem of every song in the owner's album project. Count the click and dropout findings per song and listen to a sample. The target is at most 1 false finding per song. Thresholds are tuned up until that holds, and the final values are recorded in the release doc.
- Run time is within the budget above.

The owner then listens: a song with a ⚠ listed, through ▶ Listen; and one song through Before/After.

## Left to the builder
- The exact detector constants within the stated start values, and the excerpt player wiring details.
- Where the per-song override lives in the project JSON (next to the album pre-master switch).
- FR/EN wording that follows the existing `learning_ui_text` style (FR first).
