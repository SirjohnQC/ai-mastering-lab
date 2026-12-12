# Enhance: a free, gentler "Mixea" inside Auto Master (v0.34.0)

Status: APPROVED by the owner on 2026-12-12.
Date: 2026-12-12
Branch: `feature/v0.34.0-enhance`. It starts from `feat/album-fade-out` (0c548f1), which is still waiting for the owner's merge OK.

## 1. Intent

DistroKid offers an "Enhance audio" button on a release, sold at about 120 USD. Behind it is Mixea, DistroKid's AI mastering. The owner used it once, on "Everyday".

The owner's verdict: Mixea "sounds better but overdoes it". A middle point between what FRANKENSTEM makes now and what Mixea does "would be miles better". The owner wants FRANKENSTEM to do this for free, for every song, on every album.

Success:
- An Enhanced master of "Everyday" sounds clearly better than today's Auto Master.
- It sounds less aggressive than Mixea's version.
- It still meets the DistroKid/Spotify audio requirements: -1 dBTP, and no sample peak above 0 dBFS.

## 2. What Mixea did to "Everyday" (measured 2026-12-12)

Files compared, all in `E:\Losing Motivation EP\All We Know Is Falling\Master\`:
- `Everyday - premaster.wav`: the input given to Mixea.
- `Everydaypremaster-mastered.wav`: Mixea's output. It is 143 samples late.
- `Everyday.wav`: the owner's own October master.

| | Pre-master | Mixea | Owner Oct master |
|---|---|---|---|
| Integrated loudness | -16.1 LUFS | -11.3 LUFS | -11.0 LUFS |
| True peak | +0.4 dBTP | **+0.8 dBTP** (sample peak 0.0 dBFS) | -2.0 dBTP |
| Short-term spread, p95−p10 of 3 s RMS | 6.1 dB | 4.8 dB | 2.3 dB |
| Side vs mid, whole song | -7.9 dB | -5.5 dB | -7.4 dB |

Mixea's tone change on the mid channel, with both files at the same loudness:

| Band (Hz) | 20-60 | 60-120 | 120-250 | 250-500 | 500-1k | 1k-2k | 2k-3.5k | 3.5k-5k | 5k-8k | 8k-12k | 12k-16k | 16k-20k |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Change (dB) | +1.8 | +2.4 | +0.4 | -3.2 | -4.4 | -1.9 | +0.7 | +2.1 | +2.6 | +1.5 | -0.2 | -1.1 |
| Mixea output shape (dB re LUFS) | -37.9 | -27.4 | -30.9 | -38.6 | -41.6 | -45.3 | -47.4 | -50.8 | -54.9 | -55.8 | -61.5 | -71.1 |

Width: side-vs-mid rose by about +2 dB in every band, 20 Hz to 20 kHz.

Dynamics: quiet sections were raised about 0.7 dB more than loud ones. Quiet sections also got a much larger bass boost (+5.4 dB at 20-60 Hz, against +2.6 dB in loud sections). So Mixea runs some multiband upward compression on top of a static "smile" EQ.

What this tells us:
- Mixea is a smile EQ (more bass, a scooped 250 Hz–2 kHz, more 3.5–8 kHz), plus +2 dB of width, gentle glue, and +5 dB of loudness.
- Its peaks break the -1 dBTP rule. FRANKENSTEM must never do that.

## 3. Goals

1. **Halfway, adapted to each song (approach B, picked by the owner).** Each song is measured, then moved a set fraction of the way toward Mixea's output shape. The default strength is "Medium" (0.5). A song that already sits near the target in a band gets little change there. A song past the target is pulled back toward it.
2. **Width.** The side channel moves toward Mixea's side-vs-mid, by the same fraction.
3. **Glue.** Gentle broadband compression that takes back about half of Mixea's narrowing of the dynamics.
4. **Same safety as today.** The result goes through the existing Auto Master gain and true-peak limiter, with the same QC and the same single automatic retry.
5. **Owner control.** An album-level "Enhance" choice: Off / Light (0.3) / Medium (0.5, default). Changing it marks every song as out of date. The next-step hint then says: click Auto Produce Album.
6. **Visible.** Each song's report lists what Enhance did, in plain words, in English and French. For example: "Enhance (Medium): bass +0.9 dB, low-mids -1.8 dB, presence +1.1 dB, width +1.0 dB, glue 0.6 dB."

## 4. Non-goals

- No loudness change. The Auto Master target stays -14 LUFS (my call). Mixea's +5 dB is loudness, not tone. Being louder is not what the owner said made it better.
- No multiband upward compression in v1 (my call). Mixea lifting the bass in quiet sections is a big part of "overdoes it".
- No reference-track targeting. That stays roadmap step 4, which can later add a nudge toward the 5 references on top of Enhance.
- No new plugins or VSTs. Enhance is pure numpy/scipy, so it is deterministic and testable.
- No per-song Enhance switch in v1. Album level only (my call); a per-song switch can come later through LEARNING, the same way as "produce without pre-master".

## 5. Anti-goals (failure even if it "works")

- Any output above -1 dBTP, or any sample peak above 0 dBFS.
- Pushing any band past Mixea's target shape. Each band only moves part of the way toward the target and never overshoots it.

  The owner decided (2026-12-12, option 1) that Enhance follows Mixea's shape and their ear. The LEARNING car check against the references stays a warning they can read; it does not cap Enhance. So a song the car check flags as harsh or bassy may still get some bass or presence lift if it sits below Mixea's shape.
- Widening the low end. Nothing below 150 Hz gets wider, so bass stays mono-safe (my call; Mixea did widen it).
- Pumping, clicks or audible artifacts from the compressor. The v0.33.0 sweep found clicks caused by a compressor with abrupt gain steps; the same lesson applies here.
- A silent change. The owner must always see Enhance's state and what it did.

## 6. The design

### 6.1 Where it runs

Enhance is a stage inside `auto_master.master_song`, before the existing gain and limiter path.
- New keyword: `enhance: float = 0.0`. 0 means off, and the code path is then byte-for-byte today's.
- When `enhance > 0`, the source is processed into a temporary 32-bit float WAV next to the output. That WAV then goes through the unchanged measure → loudnorm-linear-or-limiter → QC → retry path. The temporary file is always deleted, cancelled runs included.
- Cancellation is checked between Enhance's blocks.
- The album pipeline (`master_stem_folder`, `master_album_stereo`) passes the album's Enhance strength through.
- Single-song Auto Master passes its own Enhance choice (Off / Light / Medium, default Medium).
- The Enhance strength becomes part of the master's reuse signature, so changing it re-masters the song.

### 6.2 Target

The target lives in a data file, `settings/enhance_target.json`:
- 12-band mid shape in dB relative to integrated LUFS (row 2 of the table above);
- 12-band side-vs-mid in dB;
- the glue amount;
- the file names and date it was learned from.

A small script, `scripts/learn_enhance_target.py`, rebuilds the file from any before/after pair. The owner can then feed it more Mixea songs later, and several pairs are averaged.

### 6.3 Tone (static EQ)

1. Measure the song's mid-channel 12-band shape, the same way as in §2 (Welch, relative to its own LUFS).
2. For each band: `move = strength × (target − song)`, clamped to ±3 dB.
3. Smooth the moves into one linear-phase or minimum-phase EQ curve (builder's choice). Interpolate across band centres on a log-frequency axis. No steps.
4. Apply the same curve to L and R, so the stereo image is not changed by the EQ.
5. Leave the 16-20 kHz band alone if the song's own level there is below -75 dB re LUFS, so near-empty air is not boosted.

### 6.4 Width

1. Convert to mid/side.
2. Per band above 150 Hz: `side_gain = strength × (target_sm − song_sm)`, clamped to -1…+3 dB. Below 150 Hz the side gain is 0.
3. Apply as a smooth side-only EQ curve, then convert back to L/R.
4. Check mono compatibility: the mono fold-down loudness must not drop more than 0.5 dB compared with the input. If it does, halve the width gains and say so in the report.

### 6.5 Glue

- Gentle broadband compressor on the stereo-linked signal: ratio about 1.5–2:1, slow attack (about 30 ms), auto or program-dependent release (about 150–300 ms), soft knee.
- The gain envelope is smoothed, with no sample-rate steps.
- The threshold is set from the song's measured short-term spread, so the spread shrinks by `strength × 1.3 dB`. That is half of Mixea's 1.3 dB at Medium; Light is smaller.
- Maximum gain reduction is 3 dB.

### 6.6 Report

The per-song report gains an `enhance` block:
- strength;
- the per-band tone moves and width moves actually applied;
- glue gain reduction (average and maximum);
- whether the mono-safety fallback fired.

The album screen shows one summary line per song (§3.6). The LEARNING tab needs no new row in v1.

### 6.7 UI

The album screen gets an "Enhance" selector (Off / Light / Medium) next to the existing pre-master switch. It is saved as `album_enhance` in `album_project.json`, default `"medium"`.

The tooltip is plain and bilingual: "Gentle Mixea-style polish: clearer middle, a bit more bass and presence, a bit wider. Medium is half of Mixea."

The next-step hint always says what to do after a change (see the memory rule "Always show the next step").

### 6.8 Version

v0.34.0, with `docs/RELEASE_ENHANCE_v0340.md`. Version constants are bumped wherever v0.33.0 set them.

## 7. Acceptance

Automated:
- `enhance=0` output is identical to today's on a test signal.
- Strength 0 / 0.3 / 0.5 scale the moves linearly.
- Clamps hold.
- No side gain below 150 Hz.
- TP ≤ -1 dBTP and sample peak ≤ 0 dBFS on a hot synthetic input.
- Cancel deletes the temporary WAV.
- The reuse signature changes with strength.

Real audio, gated by `FRANKENSTEM_ACCEPTANCE` like the existing acceptance tests, on `Everyday - premaster.wav` at Medium:
- Each band's move lands within ±0.75 dB of half of Mixea's move from §2. 16-20 kHz is exempt.
- Width rises by +1.2 ± 0.5 dB.
- Short-term spread shrinks by 0.4–1.0 dB.
- LUFS is -14 ± 0.3, TP ≤ -1 dBTP.
- The click detector from the v0.33.0 sweep finds no new clicks against the input.

Owner listening check: Enhanced "Everyday" against today's Auto Master and against Mixea's file, at matched loudness. Pass means "better than now, less aggressive than Mixea".

## 8. Approaches considered

- **A. One fixed "Mixea at half" curve on every song.** Simple, but it piles the same bass and presence onto every song, even songs that already have plenty. Rejected.
- **B. Move each song halfway toward Mixea's output shape (picked by the owner).** It adapts to each song, so it never stacks a move on a band that is already there.
- **C. Aim at the owner's 5 references (roadmap step 4).** It fixes the car-check findings, but it is not the sound the owner said they liked. Kept for later, as a layer on top of B.

## 9. Calls made after the builder check (mine; the owner can overrule)

- **Pipeline order.** Enhance runs last, on the stereo file that reaches `master_song`. That is after the pre-master, de-sizzle and Hermes's reference-driven EQ. It measures that signal, so whatever the earlier stages already moved is taken into account and not doubled. The earlier stages stay as they are.
- **Existing albums.** An album without `album_enhance` loads as Off, so nothing goes out of date on its own. The album screen then shows a next step: "New: Enhance. Pick Medium and click Auto Produce Album." New albums default to Medium.
- **Mono check (§6.4).** It compares the stereo-minus-mono loudness gap just before and just after the width stage. The fallback fires if that gap grows by more than 0.5 dB.
- **Target changes.** The SHA-256 of `enhance_target.json` goes into the reuse signature along with the strength. Re-learning the target therefore re-masters the songs.
- **Scope.** Album songs (stems and stereo WAV) and the single-song Auto Master screen. The owner changed this on 2026-12-12: a single WAV can be enhanced too. The single-song selector defaults to Medium and is saved in `settings/auto_master_settings.json`.

## 10. Left to the builder

- FIR vs IIR EQ, filter lengths, how bands are split for the side EQ.
- The exact compressor design, within §6.5 and the anti-goals.
- Test-signal design.
- Where the selector sits in the album screen layout.
- Wording of the report line, within §3.6.
