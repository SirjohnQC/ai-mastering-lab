# Learning tab — Project 1: Reference library + "good everywhere" check (design)

Status: design, awaiting the owner's approval. Next step after approval: write the implementation plan (superpowers:writing-plans). Builds on `2026-12-05-learning-tab-notes.md`.

## Intent

The owner makes songs on a Suno paid plan (their own beats, lyrics and voice). Hand-tweaked mixes sound excellent on computer headphones, OK on earbuds and worse in the car: the vocal gets hard to hear and there's a subtle metallic edge. The goal is songs that **sound good everywhere**.

The Learning tab is split into three projects, done in order:
1. **This one:** a single reference library, plus a "good everywhere" check per song (car simulation, mono, earbuds/phone hints, and the owner's own ratings).
2. Omni listening: Qwen-Omni writes listening notes next to the measurements.
3. References steer processing: Hermes gets real controls (EQ, width, saturation, vocal level) aimed at the references and at passing the check.

Project 1 tells us what "worse in the car" looks like in numbers. Projects 2 and 3 build on those numbers.

## Goals

- One **LEARNING** tab that replaces the three old reference systems (Song header **References** dialog, Album **Reference and album tools**, and the reference part of ADVANCED · Reference EQ).
- A reference library of songs the owner loves (MP3, FLAC, WAV), analyzed **over the whole song** with richer measurements than today.
- **References for each album:** the owner ticks 2–5 references as that album's target. The rest of the library acts as a safety net (decided: option c).
- A **"good everywhere" verdict** for each album song, built from:
  - **Headphones and earbuds:** the owner's own star rating (they check these by ear).
  - **Car:** a simulation (the car is hard to check in person).
  - **Mono:** a technical check.
  - **Phone and earbuds simulations:** hints only, never pass/fail.
- A **listen button** for the car simulation: hear the song "through the car", then flip to a reference through the same car.

## Non-goals

- No automatic fixing. NOT YET only says which system failed and why. Fixing is project 3.
- No AI listening (project 2).
- No vocal separation and no PyTorch. The owner always has stems for their own songs, and references are compared only on tone checks that don't need a vocal.
- No calibration of soothe2, Saturn 2 or Pro-L 2.

## Anti-goals (a failure even if it works)

- A verdict the owner can't trust: "car ✅" on a song that is clearly buried in their real car.
- A page full of numbers. The tab leads with the verdict, and numbers are secondary.
- Making the app harder to install: no new heavy dependencies. The current stack is numpy, scipy, soundfile, sounddevice and PySide6.
- The owner not knowing what to do next, or what the app is waiting for (see "Always show the next step").
- A fourth reference system. The old ones must be removed or redirected, not left alongside.

## Always show the next step (owner's request)

The owner's words: "the worst was not knowing what was the next step or what the user had to do." This is a hard requirement, not polish.

- The top of the tab has one **"Next step"** line that always names the single next action and has a button for it when there is one. It is driven by state, in this order:
  1. Library empty → "Add 2–5 songs you love (drag MP3/FLAC/WAV here)." [Add songs]
  2. References still analyzing → "Analyzing 2 of 5 songs… you can keep working." (no action)
  3. No references ticked for this album → "Tick the songs this album should sound like." (or continue with the whole library)
  4. Album songs not produced yet → "Produce the album first." [Go to ALBUM]
  5. Check not run, or out of date → "Run the check." [Run check]
  6. A song missing a rating → "Listen to Song 2 on your earbuds, then rate it." [▶ Play] [★ rate]
  7. A song NOT YET → "Song 2: the vocal gets buried in the car. Hear it: ▶. Fixing comes with Hermes (project 3); for now, adjust the mix and re-run." 
  8. All pass → "All 4 songs are good everywhere. Next: Check & export on the ALBUM tab." [Go to ALBUM]
- Each section shows a small step number and status (① Songs you love ✓ · ② Album target ✓ · ③ Check · ④ Your ears) so the owner can see where they are in the process.
- Every ⚠ says in plain words what it means and what the owner can do about it. Never just a number.
- Long-running work (analysis, simulations) always shows progress and what comes after it.
- The same next-step line appears as a hint on the ALBUM tab when Learning has something waiting.

## The verdict

```
SONG 2 — "…"                          ✅ GOOD EVERYWHERE / ⚠ NOT YET
  Headphones  ★★★★★ (you)             ✅
  Earbuds     ★★★★☆ (you)             ✅
  Car (sim)   vocal +4.2 · harsh +0.4 ✅   ▶ hear it   ▶ reference
  Mono        ok                       ✅
  Phone (sim) thin bass (typical)      note
```

- **PASS** = headphones ✅ and earbuds ✅ (owner rating ≥ 4/5) **and** car ✅ **and** mono ✅.
- With no rating yet, that row shows "rate on earbuds" / "rate on headphones" and the song has no verdict yet. The other rows still show.
- **Car ✅** requires all three:
  - **Vocal clarity:** in the car simulation (with road noise), the vocal stem stays above the rest of the mix by at least the *vocal margin* in the 1–4 kHz band. Measured on the owner's stems.
  - **Harshness:** the 2–5 kHz share of the master, through the car, is no more than the ticked references' level + a *harshness margin*.
  - **Low-end swell:** below about 120 Hz, the master through the car is no more than the references' level + a *bass margin*.
- **Safety net (option c):** the song's harshness and bass are also checked against the whole library's maximum. If the song exceeds anything the owner loves, car is ⚠ even when the ticked references would allow it. With no ticked references, the whole library is the target.
- **Mono ✅:** correlation and mid/side loss stay inside a fixed technical limit, and the vocal doesn't drop out. It fails only on a real collapse.
- **Calibrating the margins:** the starting values are Claude's call. They are then tuned once on the owner's 4 album songs: the owner says which songs are buried in their real car, and the vocal margin is set between them. Margins live in a settings file, not in code.

## Measurements (per reference and per song master)

Analyzed over the whole file. For decoding MP3s, reuse or extend what `reference_learning.py` does today; it currently samples only about 18 s of a 4-minute MP3, which must be fixed.

- Integrated loudness and short-term loudness range; true peak; crest.
- Tonal balance: fine bands, at least 1/3 octave, normalized for loudness. This replaces today's 8 coarse shares.
- 2–5 kHz harshness share; low-end share (< 120 Hz); 1–4 kHz presence.
- Stereo width (side/mid ratio per band) and mono correlation.
- The same tone measurements **through each simulation** (car, earbuds, phone, mono).
- **Bitrate check:** warn on MP3s at 128 kbps or below, and exclude their top end (above about 16 kHz) from tonal learning.

Song-only measurement: the **vocal-vs-music ratio** through the car, taken from the stems. Vocal stems are identified with the existing `stem_inspector.classify_stem`.

## The simulations

These are tunable sound models: filters and noise built in numpy/scipy. Claude's call: no recorded car impulse responses (hard to license, can't be tuned to the owner's car).

- **Car:** cabin bass boost (around 40–100 Hz), softened top end above about 8 kHz, near-mono listening position, and road/engine noise at a set level below the music.
- **Earbuds:** small-driver curve (bass roll-off depends on fit, mild presence peak).
- **Phone speaker:** mono, heavy high-pass around 300–500 Hz, limited top end.
- **Mono:** L+R fold-down.

Each simulation renders a WAV that can be played (needed for the listen button) and is measured from that same audio. The simulation parameters live in a settings file, so they can be adjusted to the owner's car later.

## Listening

The car row's **▶ hear it** plays the song's master through the car simulation. **▶ reference** plays a ticked reference through the same simulation, loudness-matched. This reuses the app's existing live A/B player (`live_ab.py` / Album A/B preview).

## The library

- Stored in FRANKENSTEM's `settings/` (new schema; it replaces `reference_learning.json`).
- **First run:** import entries from `../ai-mastering-lab-starter/settings/reference_learning.json` when the files still exist, and re-analyze them with the new measurements. Missing files are listed but not fatal.
- Add with drag-and-drop or a file picker; remove; re-analyze.
- Per album: a tick box per reference marks it "target for this album". Stored with the album project. The old `active` field maps to this.
- Analysis runs in the background with progress shown, and results are cached by file signature.

## Owner ratings

- New per song, in the Learning tab: two star ratings, **Headphones** and **Earbuds** (1–5).
- They are saved per album song, kept across re-renders of the same song, and reset to "not rated" when the master changes (by file signature). Claude's call: an old rating of a different master shouldn't pass a new one.
- They are separate from the existing mix-choice ratings (`mix_preferences.json`), which stay as they are.

## What happens to the old reference systems

- Song header **References** button → opens the LEARNING tab.
- Album **Reference and album tools** (the single external reference) → its use in `album_intelligence` / `album_mix_evaluation` / `album_stem_pipeline` reads the album's ticked references from the new library instead. The UI button goes away.
- Old code that calls `reference_learning.load_active_context` (`ai_fx_intelligence`, `album_mix_evaluation`) keeps working: it gets a context built from the new library's ticked references, in the shape it expects today.
- ADVANCED · Reference EQ stays a separate advanced lab (out of scope), but its reference file picker can choose from the library.

## Where it shows

- A new **LEARNING** tab after ALBUM and SONG. Sections: *Songs you love* (library + album ticks) and *Good everywhere?* (one block per album song, as sketched above).
- Album song cards get a small badge (✅ / ⚠ / "not rated").
- All strings in French and English through the existing language helpers.

## Approaches considered (for measuring the vocal)

- **A. Estimate the vocal from the stereo mix** (mid channel, 1–4 kHz). Light, but distorted guitars in the same range fool it, and vocal clarity is the owner's #1 car complaint.
- **B. Separate references with Demucs** (PyTorch, about 2–3 GB). Allows true vocal-vs-vocal comparison with references, at the cost of a heavy install.
- **C. A first, B later.**
- **Chosen: own stems only.** The owner always has stems, so their vocal is measured directly from them. The vocal check uses an absolute margin calibrated on the owner's songs, and references are compared on tone checks that don't need a vocal (harshness, bass, tonal balance, width). No PyTorch in project 1. Demucs can come back later if the owner wants "as clear as my favourite records".

## Settled after the builder check

- **Measure the vocal as processed, not raw** (Claude's call). The album pipeline applies Hermes group gains, optional saturation, de-sizzle and the Auto Master limiter, and those can move the vocal-vs-rest ratio by about as much as the margin. So the check renders a *vocal-only* and a *rest-only* version through the same chain and settings as the chosen master, and scales them to the master's level. This new render path is the largest technical item.
- **Which mix is checked** (owner left it to Claude): the masters produced by the ALBUM tab (Auto Produce Album) only. Hand mixes made outside the pipeline are not checked in project 1. That could be added later as "drop your final WAV + vocal-only WAV".
- **Album tracks without stems** (`kind: 'stereo'`; Claude's call). Tone checks and mono correlation still run. The vocal row says "can't check the vocal: no stems", and the song gets no verdict. The Next-step line says: "Song 3 has no stems: add its stem folder to check the vocal."
- **Rating identity** (Claude's call). A rating is tied to a hash of the master's audio content, not to path/size/mtime. A re-render that yields identical audio keeps the rating; any change to the audio resets it to "not rated" and the Next-step line asks for a new listen.
- **Margin calibration** (Claude's call). This is a one-off tuning session with the owner after the first build: they say which album songs are buried in their real car, and the value goes into the settings file with a note in the docs. No in-app calibration UI in project 1.
- **"▶ reference" playback.** `live_ab.prepare_tracks` refuses tracks with different lengths or sample rates, so reference playback needs resample/trim or its own playback path. This is left to the builder, but it must be budgeted.

## Left to the builder

- Exact filter shapes, noise spectrum and starting margin values (they are tuned afterwards).
- Where the analysis code lives (a new module vs extending `reference_learning.py`).
- Layout details of the tab, within the sketch above.
- Version bump (next minor after 0.29.1) and tests in the project's existing style.
