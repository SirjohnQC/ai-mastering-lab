# Release-ready report (v0.31.0)

## What the owner sees
- LEARNING page: after the listening checks, the next step runs to "ready to upload". Each master gets a release report: plain-language rows that start with a status icon (green check, warning, cross, info) and a sentence, numbers second. A warning always says what it means and what to do (plugin plus setting, or "nothing to do").
- A spectrogram PNG with the findings marked, a "what was done" list, and a "could sound better" list (at most 5 items) with Try again / Skip actions.
- ALBUM page: a "ready to upload" badge per track and a summary line for the album.
- If the audio meets the rules the pass text is shown: "Meets DistroKid and Spotify audio requirements. Metadata, artwork and rights are checked by DistroKid when you upload."
- Every state has a Next-step line with one action (or "checking..." while work runs). Work runs off the GUI thread.

## Rules and thresholds (settings/learning_settings.json, sections `release` and `spectrum`)
Code holds defaults in `learning_simulate.DEFAULT_SETTINGS`.

Release: true peak ok <= -0.95 dBTP; warn between -0.95 and -0.5; block above -0.5 dBTP or any positive sample peak (`tp_ok_dbtp`, `tp_block_dbtp`). Lead silence 2.0 s, tail silence 10.0 s, minimum length 30 s. Loudness accepted -16 to -12 LUFS, Spotify reference -14 LUFS.

Spectrum: DC offset max 0.001; rumble below 20 Hz, relative -30 dB; hum prominence 10 dB with 2 harmonics minimum; resonances 150 Hz-16 kHz, prominence 12 dB, width <= 1/6 octave, at least 2 s, up to 5 findings (3 or more = "many"); lowpass cutoff search 15-20 kHz with 30 dB drop; ultrasonic above 20 kHz at -40 dB; active floor -60 dBFS.

Known limits: rumble measured -29.9 dB against the -30 dB limit on other real files, so borderline rumble warnings are possible. Hum detection works at about -30 dBFS and louder. The warn paths (rumble, hum, resonance) were not exercised on the 4 real masters; they are covered by synthetic tests only.

## Where state lives
- `settings/learning_state.json`: ratings, checks, `release` (cached report per track path, keyed by master sha256 and a hash of the settings the report depends on), `vocal_skipped`, `spectrum_seen`. Separate from `settings/album_project.json` so the ALBUM page cannot overwrite it.
- `settings/learning_settings.json`: thresholds.
- Spectrogram PNGs: cache directory, named by master hash.
- `src/mastering_lab/plugin_inventory.json`: read only; no plugin outside it is ever suggested.

## Proposal format
Each suggestion carries a proposal dict: `{code, target, plugin, action, params, evidence, severity}`. `action` is `none` when nothing can be done automatically. Target is `master`, `vocals` or `bass`. Proposals are validated by `plugin_suggest.validate_proposal`.

## Acceptance run (4 album masters, default thresholds)
Spectrum check CLI: all four masters "clean". Full report via `build_report`:

| Song | block | warn | spectrum findings | could sound better |
|---|---|---|---|---|
| 1 (141704) | 0 | 0 | 0 | none |
| 2 (141735) | 0 | 0 | 0 | none |
| 3 (141758) | 0 | 0 | 0 | none |
| 4 (141822) | 0 | 0 | 0 | none |

Output for every song (true peak -1.49 / -1.50 / -1.50 / -1.49 dBTP):

```
✅ The format fits: stereo 24-bit WAV, 48000 Hz.
✅ No digital clipping.
✅ True peak is under the limit (-1.49 dBTP).
ⓘ Spotify will play it at about the same level. Nothing to do.
Meets DistroKid and Spotify audio requirements. Metadata, artwork and rights are checked by DistroKid when you upload.
```

Checked by eye: no forbidden wording, no plugin is named, there are no warnings so no "so what" is missing.

## Threshold changes
None. The acceptance run met the target (no block, at most 1 warn per song) with the spec values.
