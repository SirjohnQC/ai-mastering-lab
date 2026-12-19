# Enhance voice guard (short design, 2026-12-19)

## Why
Owner listening on Enhance Medium (width x2, bass x1.5): "Sunrise Always Meant Goodbye" and "All We Know Is Falling" sound better overall, but "the voice feels a bit less in front". Cause: the side-only width EQ raises the sides; the lead vocal sits in the centre (mid), so after loudness matching it ends up relatively lower. The narrowest song (Sunrise, width +2.0 dB) shows it most.

## Goal
Keep Enhance's width and overall gain, but the voice stays as far forward as without Enhance.
Non-goals: no stems, no AI, no change to tone, bass, glue or the levels.
Anti-goal: a voice louder than today (this is a guard, not a vocal boost).

## Approaches (owner picked A)
- **A. Voice-range guard by rule (picked).** Gentler width in 1-5 kHz, then a small mid lift to restore the centre share there. Works for album and single song, cheap. Trade-off: guitars in 1-5 kHz widen a bit less.
- B. Measure the real voice with the vocal stem. Most exact, but album-only and more work. Next step if A is not enough.
- C. Hermes picks between a "wide" and a "voice-forward" render. Needs ratings to learn from, and A or B to make the voice-forward render. Later.

## Design
1. **Gentler width in the voice range.** Bands 5-7 (1-2, 2-3.5, 3.5-5 kHz) follow the width target at plain `strength` (as before the 2026-12-19 tuning), not `2 x strength`. Other bands above 150 Hz keep `WIDTH_GAIN` 2.
2. **Centre-share give-back (light, owner pick).** Voice-range centre share `P = mid energy / (mid + side energy)` over 1-5 kHz. Tone EQ moves mid and side equally, so only width changes P. After the width stage (and after a mono-fallback halving, if any), if P dropped, lift the mid in bands 5-7 by the drop in dB, **at most +1.0 dB**, through the same smooth linear-phase curve. Never cut.
3. **Report.** The Enhance report gets `voice_lift_db`; the song's summary line adds "voice kept in front +x.x dB" / "voix gardée devant +x.x dB" when the lift is above 0.05 dB.
4. **Signature.** The reuse signature gains a voice-guard marker (e.g. `0.50:w2b1.5v1:<sha>`), so songs mastered with today's Enhance are re-mastered.

## Checks
- Unit tests: voice-range width uses plain strength; P after the guard is back to P before (within 0.1 dB) when the drop is under 1 dB; the lift is capped at 1 dB and never negative; mono files are unchanged.
- The "Everyday" acceptance check still passes (update its width expectation only if the gentler voice range moves it, and say so).
- Owner listening: new `enhanced-medium-voice.wav` for "Sunrise Always Meant Goodbye" and "All We Know Is Falling", next to today's files.

## Left to the builder
Exact place of the P measurement (inside `apply_tone_width`, after the side stage), the FIR reuse, and the test signals.

## Owner ruling after review (2026-12-19)
Review found that "lift by the drop in P" gives back only part of the share (8-49% on test noise); an exact restore needs a lift equal to the side's voice-range growth. Both were rendered. The exact one hit the 1 dB cap on "Everyday" (+0.5..0.7 dB at 1-5 kHz against the signed-off version). Owner listened and picked **light** (lift = drop in P, as built). The "P back within 0.1 dB" check is replaced by: lift equals the drop, and the share ends between width-only and before.
