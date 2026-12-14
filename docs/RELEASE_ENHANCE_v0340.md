# Release notes: Enhance (v0.34.0)

Status: prepared, not merged. The owner's listening check (below) is still to do.

## What Enhance does
Enhance is a free, gentler "Mixea" inside Auto Master. DistroKid's paid "Enhance audio" (Mixea) made "Everyday" sound better but overdid it. Enhance moves each song only part of the way toward Mixea's measured result, so it adapts to the song and never stacks a move on a band that already has it. Three stages run on the stereo file that reaches `master_song`, before the existing gain and limiter path:
1. **Tone.** A smooth linear-phase EQ, the same on L and R. Per band: `strength x (target - song)`, at most +/-3 dB. The 16-20 kHz band is left alone when the song has almost nothing there.
2. **Width.** A side-only EQ above 150 Hz, -1 to +3 dB. A mono check halves the width moves if the mono fold-down would lose more than 0.5 dB, and the report says so.
3. **Glue.** A gentle stereo-linked compressor (1.6:1, soft knee, at most 3 dB of gain reduction) that shrinks the short-term loudness spread by `strength x 1.3 dB`, net against the input song (the EQ may raise the spread first; the glue makes up for it).

The existing measure, loudness, true-peak limiter and QC path then run unchanged: the master still lands at the usual loudness, never above -1 dBTP, never a sample peak above 0 dBFS. Cancel deletes the temporary file.

## The three levels
- **Off** (0.0): exactly today's Auto Master.
- **Light** (0.3).
- **Medium** (0.5): half of Mixea's move.

## Where to pick it
- **Album screen**: the Enhance selector next to the pre-master switch, saved as `album_enhance` in `album_project.json`. New albums default to Medium. Changing it marks every produced song out of date; the next step is to click Auto Produce Album.
- **Single-song Auto Master**: its own Enhance selector, saved as `enhance` in `settings/auto_master_settings.json`, default Medium.
- Each song's card shows one summary line of what Enhance did.

## Existing albums
An album without `album_enhance` loads as **Off**, so no song goes out of date on its own. The album screen shows: "New: Enhance. Pick Medium and click Auto Produce Album."

## The target and how to re-learn it
- The default target ships in the package: `src/mastering_lab/assets/enhance_target.json` (learned from "Everyday": pre-master against Mixea's file).
- `settings/enhance_target.json`, when present, overrides it. An invalid file is never silently replaced: each song gets "Enhance : cible invalide (reason)" and the next step to fix or delete the file.
- Rebuild it from before/after pairs (several pairs are averaged): `python scripts/learn_enhance_target.py --pair "<premaster.wav>" "<mixea.wav>"`.
- The SHA-256 of the target in use and the strength are part of the master's reuse signature, so re-learning re-masters the songs.

## Tests
- Unit tests cover the stages, clamps, the zero side gain below 150 Hz, dual-mono, short and silent songs, 44.1 and 32 kHz, hot input, cancel, and the signature.
- `tests/test_enhance_acceptance.py` runs on the real "Everyday" premaster at Medium. It is gated: `$env:FRANKENSTEM_ACCEPTANCE='1'; python -m pytest tests/test_enhance_acceptance.py -v -s`. It checks each band's move within 0.75 dB of half of Mixea's, width +1.2 +/- 0.5 dB, spread shrink 0.4-1.0 dB, no new clicks, and a master at -14 +/- 0.3 LUFS with TP at most -1 dBTP.

## Owner listening check
Three files in `E:\Losing Motivation EP\All We Know Is Falling\Master\enhance-check\`, at matched loudness:
- `today.wav`: today's Auto Master (Enhance off).
- `enhanced-medium.wav`: Enhance at Medium.
- `mixea-at-14.wav`: Mixea's file, gain-matched (static gain only).

Pass means "better than now, less aggressive than Mixea". The verdict is the owner's; it is not an automated test.
