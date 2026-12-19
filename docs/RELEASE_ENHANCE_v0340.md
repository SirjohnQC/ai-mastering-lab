# Release notes: Enhance (v0.34.0)

Status: final. The owner's listening check passed on 2026-12-19 (see below).

## What Enhance does
Enhance is a free, gentler "Mixea" inside Auto Master. DistroKid's paid "Enhance audio" (Mixea) made "Everyday" sound better but overdid it. Enhance moves each song only part of the way toward Mixea's measured result, so it adapts to the song and never stacks a move on a band that already has it. Three stages run on the stereo file that reaches `master_song`, before the existing gain and limiter path:
1. **Tone.** A smooth linear-phase EQ, the same on L and R. Per band: `strength x (target - song)`, at most +/-3 dB. The two bass bands (20-120 Hz) use `1.5 x strength` (`BASS_GAIN`), so bass lands between today's and Mixea's. The 16-20 kHz band is left alone when the song has almost nothing there.
2. **Width.** A side-only EQ above 150 Hz, -1 to +3 dB, using `2 x strength` (`WIDTH_GAIN`, at most the full gap), so Medium follows Mixea's width all the way above 150 Hz. The voice range (1-5 kHz) widens at plain `strength` only, and a light **voice guard** then lifts the mid there by the drop in the voice-range centre share (at most +1 dB, never a cut). It gives back part of the vocal presence the widening took; a full give-back was tried and was too bright on "Everyday" (owner pick: light). The song's line then says "voice kept in front +x.x dB". A mono check halves the width moves if the mono fold-down would lose more than 0.5 dB, and the report says so.
3. **Glue.** A gentle stereo-linked compressor (1.6:1, soft knee, at most 3 dB of gain reduction) that shrinks the short-term loudness spread by `strength x 1.3 dB`, net against the input song (the EQ may raise the spread first; the glue makes up for it).

The existing measure, loudness, true-peak limiter and QC path then run unchanged: the master still lands at the usual loudness, never above -1 dBTP, never a sample peak above 0 dBFS. Cancel deletes the temporary file.

## The three levels
- **Off** (0.0): exactly today's Auto Master.
- **Light** (0.3).
- **Medium** (0.5): half of Mixea's tone move, three quarters of its bass move, all of its width move above 150 Hz.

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
- The SHA-256 of the target in use, the strength, and the width and bass gains are part of the master's reuse signature (`0.50:w2b1.5v1:<sha>`), so re-learning or changing a gain re-masters the songs.

## Tests
- Unit tests cover the stages, clamps, the zero side gain below 150 Hz, dual-mono, short and silent songs, 44.1 and 32 kHz, hot input, cancel, and the signature.
- `tests/test_enhance_acceptance.py` runs on the real "Everyday" premaster at Medium. It is gated: `$env:FRANKENSTEM_ACCEPTANCE='1'; python -m pytest tests/test_enhance_acceptance.py -v -s`. It checks each band's move within 0.75 dB of half of Mixea's (three quarters for the two bass bands), width +1.7 +/- 0.5 dB, spread shrink 0.4-1.0 dB, no new clicks, and a master at -14 +/- 0.3 LUFS with TP at most -1 dBTP.

## Owner listening check
Three files in `E:\Losing Motivation EP\All We Know Is Falling\Master\enhance-check\`, at matched loudness:
- `today.wav`: today's Auto Master (Enhance off).
- `enhanced-medium.wav`: Enhance at Medium.
- `mixea-at-14.wav`: Mixea's file, gain-matched (static gain only).

Pass means "better than now, less aggressive than Mixea". The verdict is the owner's; it is not an automated test.

### Verdict (2026-12-19)
- First pass (tone, width and bass all at half of Mixea): "sounds good, Mixea is a little wider". Two wider versions were rendered; the owner picked the widest (`enhanced-medium-widest.wav`, width x2).
- Then: "Mixea has too much bass, ours not enough, something in the middle". Bass bands set to x1.5 (`enhanced-medium-bass.wav`): 20-60 Hz +1.3 dB and 60-120 Hz +1.2 dB against today, Mixea +1.9 / +2.4. Owner: sounds good.
- Second song, "All We Know Is Falling" (album `balanced` premix, no Mixea file), in `enhance-check-falling\`. This song already has more deep bass than the target, so Enhance trims 20-60 Hz by 1.4 dB and widens by 0.8 dB. Owner: "fuller and cleaner" than today. Enhance adapting in both directions is confirmed by ear.
- Voice: on "Sunrise Always Meant Goodbye" and "All We Know Is Falling" the owner found the voice "a bit less in front" (overall still better). Fix: the voice guard above (design `docs/superpowers/specs/2026-12-19-enhance-voice-guard-design.md`). Measured voice-range centre share (today / before guard / with guard): Sunrise -0.55 / -0.82 / -0.70 dB (guard +0.2 dB); Falling -1.00 / -1.02 / -1.00 dB (guard off: widening barely changed the centre there). Listening files: `enhanced-medium-voice.wav` in `enhance-check-sunrise\` and `enhance-check-falling\`. Owner compared light (`enhanced-medium-voice-light.wav`) with a full give-back (`enhanced-medium-voice-full.wav`, which brightened "Everyday" by +0.5..0.7 dB at 1-5 kHz): **light is the best**. On "All We Know Is Falling" the guard does not act (widening did not move the centre); the voice there is a separate follow-up (likely the 250 Hz-1 kHz cut).
