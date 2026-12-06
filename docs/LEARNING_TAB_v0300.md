# LEARNING tab (v0.30.0)

The LEARNING tab sits between SONG and ADVANCED. It holds the songs you love
(your references) and runs the "good everywhere" check on your album masters.

## What it does

- **Library**: add 2-5 songs you love (WAV or MP3). Each is analysed over the
  whole file. MP3s at 128 kbps or less get a warning and their bands above
  16 kHz are left out of comparisons.
- **Targets**: tick the references the album should follow. With none ticked,
  the whole library is the target.
- **Check**: for every produced ALBUM master, tone, mono, car and vocal checks
  against the library. You rate it on headphones and earbuds and hear it through
  a simulated car.
- **Verdict**: PASS needs headphones >= 4, earbuds >= 4, car OK and mono OK.
  Phone and earbud simulations are notes only.
- **Next step**: a line at the top always names the one thing to do next.
- Ratings are tied to the SHA-256 of the master's bytes. Re-rendering identical
  audio keeps them; changed audio resets them to "not rated".
- Stereo-WAV album tracks get tone and mono checks, but no vocal check and no
  verdict.

Elsewhere in the app: song cards in ALBUM show a badge (Good everywhere /
Not yet / Not rated) and a one-line hint with a "Go to LEARNING" link when the
next step belongs to LEARNING. The SONG page's References button opens this
tab. Reference EQ also lists the library's analysed songs as "♫ title". The old
single external-reference picker in ALBUM is retired (its project key
`external_reference_wav` stays in the file but is ignored).

## Files (all under `settings/`)

| File | Purpose |
| --- | --- |
| `reference_library.json` | The reference library: entries, analysis, ticked targets. |
| `learning_settings.json` | Margins and simulation parameters (code holds defaults only). |
| `learning_state.json` | Ratings, check results (including each song's `vocal_db`) and verdicts. |
| `reference_learning.json` | Compatibility file, rewritten from the library so the old `load_active_context` caller keeps working. Do not edit by hand. |

## One-off margin calibration

Do this once, with the real car:

1. The owner lists which album songs are buried in the real car.
2. Read each song's `vocal_db` from `settings/learning_state.json`.
3. Set `margins.vocal_db` in `settings/learning_settings.json` midway between
   the highest buried value and the lowest clear value.
4. Re-run the check.
