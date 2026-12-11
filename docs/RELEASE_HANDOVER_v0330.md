# Handover: hidden-artifact sweep, escape hatch, fair car level (v0.33.0)

Status: prepared, not merged. Measured on 2026-12-10 on the owner's album *All We Know Is Falling*. **The real-audio acceptance (8 checks) has not been run on the final code.** The machine had about 3 GB of free memory and the run needs 8 GB, so per the brief it was stopped, not forced. The last full acceptance run (before R22 to R24) failed only the run-time check (124.6 s against the 120 s gate). Every other check passed. The final code's first run measures 107.3 s.

## What the owner sees
- **LEARNING, one "Hidden artifacts" row per song** (under Spectrum):
  - ✅ "No hidden artifacts: 7 stems and the master checked."
  - ⚠ one line per finding still left, stems first, then the master. Example: "Lead vocal: a click at 1:42. Regenerate that bit in Suno. ▶ Listen". **▶ Listen** plays 4 s around the finding (1.5 s before to 2.5 s after): the stem print alone, then the master at the same moment, at the same loudness as Before/After. "Got it" clears a ⚠ like a spectrum warning.
  - ⓘ what the AI fixed on its own, for example "ring at 1.1 kHz in the guitar, 2 clicks in the drums".
  - "Not checked: <reason>" if a stem could not be swept.
- **Escape hatch.** When you pick **Before** on Before/After, the Next step offers **Produce this song without the pre-master**. The ALBUM card then says "Pre-master off for this song (you preferred Before)", with **Turn it back on**. Picking After or Same changes nothing.
- **Fair "hear it" level.** When the song has a pre-master, LEARNING's car "hear it" now plays the master excerpt at the same loudness as Before/After (`loudness_match.matched_lufs`). The gain goes on before the car noise, so the noise stays where it was. Before, it played about 3 dB louder, which made it sound harsher. Without a pre-master nothing changes.
- **"What was done"** says why when the pre-master was not kept (follow-up m1).

## How the sweep works
1. Each stem's source is swept: rings and hum (spectrum check), clicks, dropouts (only while the other stems play), and whistles on vocal stems.
2. After the pre-master prints, each print is swept again. Every finding is labelled:
   - fixed (gone in the print);
   - left (still there);
   - added (new in the print). An added finding makes the stem play untouched.
3. If a finding is left and the toolkit has a fix for it (notch, de-click, cut), the fix is rendered once, judged, and dropped if it did harm.
4. Anything no tool can reach becomes "Regenerate that bit in Suno". It is written once to the song's repair markers (`regenerate`, `digital_artifact`). A dropout is always left: no filter fills a hole.
5. Your stem files are only read, never written.

## Final thresholds (`settings → spectrum`)
| Setting | Value | Why |
|---|---|---|
| `click_ratio_db` | **45.0** | Started at 30 and went up 3 dB at a time until no song had more than 1 plain false alarm (see below). |
| `dropout_drop_db` | 35.0 | Unchanged. The two new checks below removed every false alarm. |
| `dropout_context_min_dbfs` | **-50.0** (new) | The stem's own level just before and just after the gap must be at least this. A stem playing near its noise floor has no audible hole. |
| `dropout_edge_ms` | **5.0** (new) | The fall into the gap must take at most this long, measured on a 10 ms peak envelope. A fade or the end of a phrase is not a cut. |
| Click tail at the file end | fixed | A click whose 3-10 ms tail runs past the end of the file is judged on the tail that is there. With under 5 ms of audio after it, it is dropped. |

There was no listening in this step. False alarms were sorted by inspecting the signal (rulings R20, R23 and R24):
- A **click** is a single-sample spike or step.
- A **drum or note onset** has energy that lasts 20 ms after the event.
- A **file edge** is anything in the first 0.15 s or the last 0.25 s.
- A **dropout** is a false alarm when the stem is near its noise floor, or when it falls gradually (8-60 ms).

## Album sweep, counts per song
`python scripts/sweep_album.py "E:/Losing Motivation EP/All We Know Is Falling/stem"`, final thresholds, every finding (not only the 3 shown). Five songs are still zipped (no WAV stems): Don't Hate Me, Drunk On Regret, Feels Like Heaven, Something's holding me back, This is something anyone would do.

Clicks per song: plain false alarms (onset or file edge) / possibly real spikes, at each `click_ratio_db`:

| Song | 30 | 33 | 36 | 39 | 42 | **45** | Dropouts at 35 (before → after R23) | Rings | Whistles | Sweep time |
|---|---|---|---|---|---|---|---|---|---|---|
| All We Know is Falling | 5/8 | 3/3 | 0/0 | 0/0 | 0/0 | **0/0** | 22 → 0 | 1 | 8 | 26.7 s |
| Bloom | 42/1 | 6/1 | 1/0 | 0/0 | 0/0 | **0/0** | 35 → 0 | 0 | 10 | 32.7 s |
| Boys Like Me | 10/3 | 1/2 | 0/0 | 0/0 | 0/0 | **0/0** | 13 → 0 | 1 | 1 | 22.8 s |
| Everyday (8 stems, R26)† | 35 | 15 | 8 | 1 | 0 | **0** | 126 → 0 | 1 | 7 | 16.8 s |
| I Miss you | 4/0 | 0/0 | 0/0 | 0/0 | 0/0 | **0/0** | 149 → 0 | 0 | 14 | 40.3 s |
| Kids In Love | 12/10 | 3/6 | 0/4 | 0/1 | 0/0 | **0/0** | 70 → 0 | 5 | 12 | 32.1 s |
| Not How things should go | 13/1 | 2/0 | 1/0 | 1/0 | 1/0 | **1/0** | 13 → 0 | 1 | 3 | 33.3 s |
| Pretending (Outro) | 8/2 | 2/0 | 0/0 | 0/0 | 0/0 | **0/0** | 41 → 0 | 2 | 5 | 18.9 s |
| Sunrise Always Meant Goodbye | 30/3 | 4/0 | 0/0 | 0/0 | 0/0 | **0/0** | 27 → 0 | 4 | 2 | 30.5 s |
| Voicemail From 2004 (9 stems, R26)† | 84 | 43 | 21 | 11 | 2 | **0** | 14 → 0 | 0 | 0 | 7.1 s |

† Swept again after R26 (the WAV files directly in the song folder). These two rows give the total clicks, not the false-alarm/possibly-real split. The "before" dropout counts are from the first sweep, which also read the subfolders. Before R26, Everyday read 18 files (5 rings, 10 whistles, 76.3 s) and Voicemail 11 (1 ring, 14.4 s).

- Why 45 and not 42: at 42, Voicemail still had 2 plain false alarms. One was a lead vocal onset at 0:10.03. The other was an event 15 ms before the end of the file, at 1:10.20.
- The one finding left at 45 is Not How things should go, lead vocal, at 2:57.56 (64.8 dB, 0.2 s before the end of the file). It counts as "file edge" by the rule above, but at 65 dB it may be a real click. Listen to it.
- **Dropouts:** the R23 checks took every dropout out. Before them there were 13 to 149 per song at 35 dB, all near a stem's noise floor (-70 to -180 dBFS) or a gradual fall. With 0 left there was no need to take dropouts out of the LEARNING row; they stay in.
- **Rings (R21):** at most 3 per stem (Kids In Love), so rings do not flood the row. The median floor and the tail check (`MEDIAN_FLOOR`, `TAIL_MAX_DB`) held. Silent stems and digital silence gave no clicks.
- **Whistles:** up to 14 per song (I Miss you), on vocal stems only. Whistles were not part of the false-alarm tuning. The toolkit softens them (dynamic notch), so most should read as "fixed" (ⓘ) rather than ⚠. This has not been checked by listening.

## Listen to these: possible real clicks below 45 dB
These single-sample spikes measure 30 to 44 dB. They are not shown in the app at 45 dB. Listen to the stem at each time (m:ss.cc, with dB in brackets). If one is a real click, regenerate that bit in Suno or lower `click_ratio_db`. 117 events in all, strongest first per stem. (The first sweep also listed 39 events in Everyday's `READY FOR M/` bounces. Since R26 those files are not stems, so they are left out.)

| Song | Stem | Count | Times (dB) |
|---|---|---|---|
| All We Know is Falling | 6 Synth | 8 | 3:05.31 (36), 3:05.36 (34), 3:05.39 (34), 3:05.05 (32), 3:05.28 (32), 3:05.34 (32), 3:05.44 (31), 3:05.21 (30) |
| Bloom | 2 Drums | 1 | 3:06.62 (33) |
| Boys Like Me | 0 Lead Vocals | 3 | 2:28.21 (36), 0:34.05 (35), 2:22.58 (32) |
| Everyday | 0 Lead Vocals | 4 | 2:30.30 (36), 2:30.99 (32), 1:03.67 (31), 2:31.34 (31) |
| Everyday | 1 Backing Vocals | 1 | 2:27.96 (31) |
| Everyday | 2 Drums | 2 | 2:27.95 (36), 2:30.31 (31) |
| Everyday | 4 Guitar | 10 | 2:23.69 (39), 2:30.30 (36), 2:31.00 (34), 0:05.22 (33), 1:03.67 (33), 2:23.72 (32), 2:32.04 (32), 2:29.95 (32), 2:32.02 (32), 2:23.86 (30) |
| Everyday | 6 Percussion | 4 | 2:30.30 (38), 2:27.95 (37), 2:29.95 (36), 2:32.08 (32) |
| Kids In Love | 0 Lead Vocals | 2 | 1:52.20 (41), 1:52.16 (34) |
| Kids In Love | 3 Bass | 7 | 0:04.91 (37), 0:03.86 (36), 0:18.98 (36), 0:55.22 (33), 0:48.58 (31), 0:06.30 (30), 0:04.76 (30) |
| Kids In Love | 6 Percussion | 1 | 1:29.88 (30) |
| Not How things should go | 0 Lead Vocals | 1 | 0:17.79 (31) |
| Pretending (Outro) | 6 Percussion | 2 | 0:07.70 (32), 0:03.72 (31) |
| Sunrise Always Meant Goodbye | 2 Drums | 3 | 0:09.60 (32), 1:38.44 (31), 2:27.50 (30) |
| Voicemail From 2004 | 0 Lead Vocals | 2 | 0:02.52 (40), 0:00.30 (36) |
| Voicemail From 2004 | 1 Drums | 23 | 0:57.68 (40), 0:58.72 (39), 0:56.10 (36), 0:57.18 (36), 0:58.76 (36), 0:55.80 (35), 0:58.60 (34), 0:56.22 (33), 0:58.53 (33), 0:56.07 (33), 0:57.52 (33), 0:57.48 (33), 0:58.70 (33), 0:58.69 (32), 0:55.84 (32), 0:55.75 (31), 0:58.88 (31), 0:58.26 (31), 0:57.17 (31), 0:57.51 (31), 0:56.27 (30), 0:55.78 (30), 0:57.14 (30) |
| Voicemail From 2004 | 6 Synth | 1 | 0:43.10 (30) |
| Voicemail From 2004 | 7 Other (fix) | 21 | 0:59.67 (40), 1:05.85 (39), 0:00.28 (38), 0:02.50 (36), 0:57.66 (36), 0:10.38 (35), 0:56.09 (35), 1:04.57 (35), 0:55.79 (34), 0:57.46 (34), 0:57.38 (33), 0:56.22 (33), 0:57.49 (32), 0:55.77 (32), 0:57.19 (32), 0:57.99 (32), 1:04.66 (31), 1:08.56 (31), 1:03.29 (31), 1:06.88 (30), 0:58.54 (30) |
| Voicemail From 2004 | 7 Other | 21 | 0:59.69 (40), 1:05.87 (39), 0:00.30 (38), 0:02.52 (37), 0:57.68 (36), 0:10.40 (35), 1:04.59 (35), 0:56.12 (34), 0:57.48 (34), 0:55.81 (34), 0:57.40 (33), 0:56.24 (33), 0:57.52 (32), 0:57.21 (32), 0:55.79 (32), 0:58.01 (32), 1:04.69 (31), 1:08.58 (31), 1:03.31 (31), 0:58.57 (30), 1:06.91 (30) |

The stretches worth hearing first:
- Everyday 2:23-2:32. Several stems spike at the same moments, which suggests coherent stops or edits rather than random clicks.
- Voicemail 0:55-0:59, in the drums and "Other".
- Kids In Love, lead vocal at 1:52.20.
- Kids In Love, bass at 0:03-0:05.

## Stems in subfolders: fixed (R26)
Before this fix, the production path read **every audio file under a song folder, including subfolders**. `discover_stems` used `rglob`. So Everyday was produced from 18 files: its 8 stems, the 8 bounced stems in `READY FOR M/`, the bounced `Stereo Out`, and `Everyday - premaster.wav`. That is the song about three times over.

**The fix is in this release (ruling R26).** A song's stems are now **the WAV files directly inside its folder**. Subfolders are never read.
- `stem_inspector.discover_stems` reads only the top folder. `stem_mixer.config_template`, `master_stem_folder` and the pre-master all get their stems from it.
- `source_signature`, which says when a master is out of date, now uses the same function, so the two can no longer disagree.
- `album_project.discover_album` already looked only at the top folder.
- `scripts/sweep_album.py` uses the same rule.
- There is no separate Suno detection path.
- A test covers this: 3 stems plus a `READY FOR M/` folder holding a bounced stem, a Stereo Out and a premaster. Only the 3 stems are found, and changing a file in the subfolder does not make the master out of date.
- Side effect: only `.wav` files count as stems now. Before, `.mp3`, `.flac` and `.aiff` files in a song folder were also picked up.

What each song is mixed from now:
- **Everyday** (8): 0 Lead Vocals, 1 Backing Vocals, 2 Drums, 3 Bass, 4 Guitar, 5 Keyboard, 6 Percussion, 7 Strings. `READY FOR M/` is ignored.
- **Voicemail From 2004** (9): 0 Lead Vocals, 1 Drums, 2 Bass, 3 Guitar, 4 Keyboard, 5 Percussion, 6 Synth, **7 Other (fix)**, **7 Other**. `female voice/` is ignored.

## Before you produce
- **Voicemail From 2004** has two files numbered 7 in its song folder: `7 Other.wav` and `7 Other (fix).wav`. Both are read as stems, so "Other" plays twice. We did not guess which one belongs. Move the one you don't want out of the folder (for example into a subfolder) before producing Voicemail.
- No other song has two stems with the same number.

## Run time (ruling R22)
The first-run budget stays at 120 s. To make the sweep cheaper with the same result:
- One uncapped sweep per file content. The shown (capped) list is derived from it instead of a second sweep.
- The source sweep is computed once and reused.
- The other stems are read once per song.
- A print is swept again only if its bytes changed.

On *Sunrise Always Meant Goodbye* (Hermes off), the report before and after this change is identical on every stem: artifacts, applied fixes and dropped fixes. First-run stages:

| Stage | Before R22 | After R22 |
|---|---|---|
| Measure | 3.7 s | 3.9 s |
| Render prints | 14.9 s | 15.3 s |
| Judge re-render | 5.2 s | 13.8 s* |
| Artifact sweep | 50.0 s | 34.6 s |
| Sweep fixes | 31.5 s | 16.0 s |
| Whole-mix check | 25.8 s | 23.8 s |
| **Total** | **131.2 s** | **107.3 s** |

\* Same work; the machine was also running other jobs during that run. The budget from the brief (48.5 s × 1.3 = 63 s) is reported, not gated: the sweep alone costs more than 30 % on this machine.

## Acceptance run (Sunrise Always Meant Goodbye, Hermes off)
`FRANKENSTEM_ACCEPTANCE=1 PYTHONPATH="$(pwd)/src" python -m pytest tests/test_premaster_acceptance.py -q -s -p no:cacheprovider`

Last full run: 2026-12-10, before R22 to R24, with `click_ratio_db` 45. Thresholds are the spec's and were not changed.

| Check | Target | Result |
|---|---|---|
| Mode | `full` | `full` |
| Balanced premix 300 Hz-2 kHz, After vs Before | down 0.5 to 2.5 dB | -0.87 dB |
| Lead vocal print L/R correlation | below 0.98 | 0.9691 |
| Bass print at 1.25 kHz and above | down 10 dB or more | -17.93 dB |
| Other | muted | -240 dBFS |
| Second run (same cache) | under 10 s | 0.05 s |
| First run | under 120 s | **124.6 s: fail** (the fix is R22, below) |
| Stem files unchanged | yes | yes |

Hermes on (reported, not gated): mid-range -0.74 dB, lead vocal correlation 0.9971, 145.2 s.

After R22, a stage-timed first run on the final thresholds took 107.3 s. The pre-master report was identical before and after R22. The 8-check run itself has to be repeated with 8 GB free.

## Tests
- `python -m pytest tests -q --ignore=tests/test_album_candidates.py`: 79 failed, 1179 passed, 8 skipped, 6 errors. The failures are the pre-existing baseline (79 failed, 6 errors), none new.
- New in this step:
  - car level matched to the target, and the target is part of the cache key;
  - "hear it" uses the pre-master's matched level, and keeps the master's level without one;
  - a phrase gap with a fade, and a stem near its noise floor, give no dropout;
  - an abrupt 100 ms hole in a held 41 Hz bass note is a dropout;
  - a click under 5 ms from the end is dropped, and one 8 ms from the end is judged on the tail that is there;
  - the sweep CLI reads a project, a stems root and a song folder, and never writes.

## Known limits
- No listening has been done on any finding. Every number above comes from inspecting the signal.
- Only `.wav` files count as stems (R26).
- Whistle counts of up to 14 per song are untuned.
- The 63 s run-time target from the design is not met (about 107 s). It stays under the 120 s gate.

## Next step for the owner
0. Free memory (at least 8 GB; a process called "Discovery-d" was using about 9 GB). Then run `FRANKENSTEM_ACCEPTANCE=1 PYTHONPATH="$(pwd)/src" python -m pytest tests/test_premaster_acceptance.py -q -s -p no:cacheprovider` and check it says **8 passed**.
1. Before producing **Voicemail From 2004**, keep only one of `7 Other.wav` and `7 Other (fix).wav` directly in its song folder (see "Before you produce"). Subfolders such as `READY FOR M/` are no longer read.
2. In ALBUM, produce *Sunrise Always Meant Goodbye* with the AI pre-master on.
3. Open LEARNING. If the Hidden artifacts row shows a ⚠, press **▶ Listen** on one and say whether you hear it. If it is ✅, listen instead to *Not How things should go*, lead vocal, at 2:57.56. That is the one click the sweep still finds on the album.
4. Play **Before** and **After** once and pick one. If you pick Before, use **Produce this song without the pre-master**.
