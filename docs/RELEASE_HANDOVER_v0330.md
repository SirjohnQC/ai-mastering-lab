# Handover: hidden-artifact sweep, escape hatch, fair car level (v0.33.0)

Status: prepared, not merged. Measured on 2026-12-10 on the owner's album *All We Know Is Falling*. **The real-audio acceptance passes 8/8 on the final code** (with R26): the first run takes 88.2 s against the 120 s gate, and the mid-range moves -0.87 dB.

## What the owner sees
- **LEARNING, one "Hidden artifacts" row per song** (under Spectrum):
  - ✅ "No hidden artifacts: 7 stems and the master checked."
  - ⚠ one line per finding still left, stems first, then the master. Example: "Lead vocal: a click at 1:42. Regenerate that bit in Suno. ▶ Listen". **▶ Listen** plays 4 s around the finding (1.5 s before to 2.5 s after): the stem print alone, then the master at the same moment, at the same loudness as Before/After. The row is information only: it has no "Got it" button, and a ⚠ goes away only when the finding is gone (fixed, or that bit regenerated in Suno).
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
   - added (new in the print). An added finding makes the stem play untouched, except a whistle (R30). A stem you muted in the mixer is not swept and does not count as playing for the dropout check (R31).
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

† Swept again after R26 (the audio files directly in the song folder). These two rows give the total clicks, not the false-alarm/possibly-real split. The "before" dropout counts are from the first sweep, which also read the subfolders. Before R26, Everyday read 18 files (5 rings, 10 whistles, 76.3 s) and Voicemail 11 (1 ring, 14.4 s).

- Why 45 and not 42: at 42, Voicemail still had 2 plain false alarms. One was a lead vocal onset at 0:10.03. The other was an event 15 ms before the end of the file, at 1:10.20.
- The one finding left at 45 is Not How things should go, lead vocal, at 2:57.56 (64.8 dB, 0.2 s before the end of the file). It counts as "file edge" by the rule above, but at 65 dB it may be a real click. Listen to it.
- **Dropouts:** the R23 checks took every dropout out. Before them there were 13 to 149 per song at 35 dB, all near a stem's noise floor (-70 to -180 dBFS) or a gradual fall. With 0 left there was no need to take dropouts out of the LEARNING row; they stay in.
- **Rings (R21):** at most 3 per stem (Kids In Love), so rings do not flood the row. The median floor and the tail check (`MEDIAN_FLOOR`, `TAIL_MAX_DB`) held. Silent stems and digital silence gave no clicks.
- **Whistles (R28):** the sweep uses the existing `vocal_whistle` scanner, the same one LIVE STEM uses. It was **not retuned** in this release. It finds a whistle only on vocal stems, and at most 12 per stem. The toolkit softens whistles (dynamic notch), so most should read as "fixed" (ⓘ) rather than ⚠. This has not been checked by listening. Whistles per song (top-level stems, after R26):

  | Song | Whistles | Lead vocal | Backing vocals |
  |---|---|---|---|
  | All We Know is Falling | 8 | 6 | 2 |
  | Bloom | 10 | 10 | 0 |
  | Boys Like Me | 1 | 1 | 0 |
  | Everyday | 7 | 6 | 1 |
  | I Miss you | 14 | 12 | 2 |
  | Kids In Love | 12 | 12 | 0 |
  | Not How things should go | 3 | 3 | 0 |
  | Pretending (Outro) | 5 | 3 | 2 |
  | Sunrise Always Meant Goodbye | 2 | 2 | 0 |
  | Voicemail From 2004 | 0 | 0 | 0 |

  **The LEARNING row never shows all of these.** It shows at most **5 findings per stem and 8 per song**, strongest first (`ARTIFACTS_PER_STEM`, `ARTIFACTS_PER_SONG`). The rest are counted as "and N more". Only what is still left in the print counts; what the AI fixed goes in the ⓘ line.

- **Whistle fixes, final review (R30).** Measured on the lead vocals of Kids In Love and Bloom with the stand-in EQ (`_whistle_findings` → `fixes_for_findings` → `eq_standin` → `_whistle_findings` → `label_findings`). Whistles and rings at one pitch (within 3 %) now share **one** notch band, whatever their times. Whistle bands use **-3 dB** (`SWEEP_WHISTLE_RANGE_DB`), at most 6 per stem (`SWEEP_MAX_WHISTLE_BANDS`), and a stem's EQ never passes Pro-Q 4's 24 bands; a whistle with no band is left. An added whistle never makes a stem play untouched, and a print whistle at a pitch the source never whistles at is not reported (the scanner keeps the strongest peak per frame; once one is notched, a weaker one wins). Band loss = whole-vocal energy lost in each band's ±1/3 octave, worst band.

  | Lead vocal | Before: bands | fixed / left / added | worst band loss | After: bands | fixed / left / added | worst band loss |
  |---|---|---|---|---|---|---|
  | Kids In Love (12 whistles) | 12 | 10 / 2 / 3 (stem reverted) | 6.05 dB | 5 | 3 / 9 / 0 | 2.79 dB |
  | Bloom (10 whistles) | 10 | 8 / 2 / 2 (stem reverted) | 5.54 dB | 4 | 3 / 7 / 1 (4570 Hz at 2:18.58, not reverted) | 2.85 dB |

  Depth tried: -2, -3, -4, -6, -8, -12 dB. At -4 the worst band loss is 3.26 dB (Kids In Love) and 3.24 dB (Bloom), over the 3 dB limit; deeper fixes at most one more whistle. Most whistles are now **left** (⚠, "the fix was not enough: regenerate that bit in Suno") instead of quietly cut 10 dB out of the voice. Not checked by listening.

## Listen to these: possible real clicks below 45 dB (R29)
The sweep found **117** single-sample spikes between 30 and 44 dB in the top-level stems. They are not shown in the app at 45 dB. These are the 10 strongest on the whole album. Listen to the stem at each time. If one is a real click, regenerate that bit in Suno or lower `click_ratio_db`.

| # | Song | Stem | Time (m:ss.cc) | dB |
|---|---|---|---|---|
| 1 | Kids In Love | 0 Lead Vocals | 1:52.20 | 40.9 |
| 2 | Voicemail From 2004 | 7 Other | 0:59.69 | 40.2 |
| 3 | Voicemail From 2004 | 7 Other (fix) | 0:59.67 | 40.0 |
| 4 | Voicemail From 2004 | 0 Lead Vocals | 0:02.52 | 39.8 |
| 5 | Voicemail From 2004 | 1 Drums | 0:57.68 | 39.7 |
| 6 | Voicemail From 2004 | 1 Drums | 0:58.72 | 39.4 |
| 7 | Everyday | 4 Guitar | 2:23.69 | 39.3 |
| 8 | Voicemail From 2004 | 7 Other (fix) | 1:05.85 | 39.2 |
| 9 | Voicemail From 2004 | 7 Other | 1:05.87 | 39.1 |
| 10 | Everyday | 6 Percussion | 2:30.30 | 38.3 |

The other **107** measure 30 to 38 dB. Rows 2-3 and 8-9 are the same moment in the two "7 Other" files (see "Before you produce").

## Stems in subfolders: fixed (R26)
Before this fix, the production path read **every audio file under a song folder, including subfolders**. `discover_stems` used `rglob`. So Everyday was produced from 18 files: its 8 stems, the 8 bounced stems in `READY FOR M/`, the bounced `Stereo Out`, and `Everyday - premaster.wav`. That is the song about three times over.

**The fix is in this release (ruling R26).** A song's stems are now **the audio files (.wav, .flac, .aiff, .mp3) directly inside its folder**. Subfolders are never read. The formats are the same as before (R27).
- `stem_inspector.discover_stems` reads only the top folder. `stem_mixer.config_template`, `master_stem_folder` and the pre-master all get their stems from it.
- `source_signature`, which says when a master is out of date, now uses the same function, so the two can no longer disagree. (It used to look only at `*.wav`. No song folder on the album has a top-level `.flac`, `.aiff` or `.mp3`, so no master turns out of date because of this.)
- `album_project.discover_album` already looked only at the top folder.
- `scripts/sweep_album.py` uses the same rule.
- There is no separate Suno detection path.
- A test covers this: 3 stems plus a `READY FOR M/` folder holding a bounced stem, a Stereo Out and a premaster. Only the 3 stems are found, and changing a file in the subfolder does not make the master out of date.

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

Final run: 2026-12-10, on the final code (R22 to R26, `click_ratio_db` 45), with about 15 GB free. **8 passed** in 199.5 s. The thresholds are the spec's and were not changed.

| Check | Target | Result |
|---|---|---|
| Mode | `full` | `full` |
| Balanced premix 300 Hz-2 kHz, After vs Before | down 0.5 to 2.5 dB | **-0.87 dB** |
| Lead vocal print L/R correlation | below 0.98 | 0.9691 |
| Bass print at 1.25 kHz and above | down 10 dB or more | -17.93 dB |
| Other | muted | -240 dBFS |
| Second run (same cache) | under 10 s | 0.03 s |
| First run | under 120 s | **88.2 s** |
| Stem files unchanged | yes | yes |

Hermes on (reported, not gated): mid-range -0.74 dB, lead vocal correlation 0.9971, 105.1 s.

The run before R22 failed only the first-run check (124.6 s). The stage-timed run above (107.3 s) was made while the machine was busy with other jobs. This 88.2 s run had memory free.

## Tests
- `python -m pytest tests -q --ignore=tests/test_album_candidates.py`: 79 failed, 1180 passed, 8 skipped, 6 errors (after R26). The failures are the pre-existing baseline (79 failed, 6 errors), none new.
- New in this step:
  - car level matched to the target, and the target is part of the cache key;
  - "hear it" uses the pre-master's matched level, and keeps the master's level without one;
  - a phrase gap with a fade, and a stem near its noise floor, give no dropout;
  - an abrupt 100 ms hole in a held 41 Hz bass note is a dropout;
  - a click under 5 ms from the end is dropped, and one 8 ms from the end is judged on the tail that is there;
  - the sweep CLI reads a project, a stems root and a song folder, and never writes;
  - a song's stems are only the audio files directly in its folder; a `READY FOR M/` subfolder with bounces, a Stereo Out and a premaster is ignored, by the mix and by the out-of-date check (R26).

## Known limits
- No listening has been done on any finding. Every number above comes from inspecting the signal.
- Whistle counts of up to 14 per song are untuned.
- The 63 s run-time target from the design is not met (88 to 107 s). It stays under the 120 s gate.

## Next step for the owner
1. Before producing **Voicemail From 2004**, keep only one of `7 Other.wav` and `7 Other (fix).wav` directly in its song folder (see "Before you produce"). Subfolders such as `READY FOR M/` are no longer read.
2. In ALBUM, produce *Sunrise Always Meant Goodbye* with the AI pre-master on.
3. Open LEARNING. If the Hidden artifacts row shows a ⚠, press **▶ Listen** on one and say whether you hear it. If it is ✅, listen instead to *Not How things should go*, lead vocal, at 2:57.56. That is the one click the sweep still finds on the album.
4. Play **Before** and **After** once and pick one. If you pick Before, use **Produce this song without the pre-master**.
