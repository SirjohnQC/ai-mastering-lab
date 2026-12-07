# Learning tab: brainstorm notes (IN PROGRESS, not an approved design)

Status: superseded for project 1 by `2026-12-06-learning-tab-project1-design.md` (decisions: option c for references; three projects in order; no vocal separation, own stems only).

## Why (owner's words, summarized)
- Songs are made on a Suno paid plan; beats, lyrics and voice are the owner's own. Suno amplifies them to "studio album" sound.
- The real goal: **sound equally good everywhere**. Hand-tweaking plugins gives mixes that are excellent on computer headphones, OK on earbuds and worse in the car.
- Long-term: the local AI Hermes "takes the wheel" and learns from every song, so it knows what sounds better from the first pass.

## What the owner hears (priorities for what Hermes must be able to change)
1. Guitars: some parts lack distortion/saturation.
2. Not wide enough (stereo width).
3. Vocal sometimes "strangled".
4. In the car: vocals hard to hear, and a metallic edge. Subtle, but there.

## Decided so far
- Feed the tab **songs the owner loves** (references). Mostly MP3s, plus FLAC/WAV when bought. Recommended sources: Bandcamp/Qobuz/7digital lossless; Cambridge-MT multitracks; MUSDB18-HQ. No ripped streams.
- **Qwen-Omni** (local audio model) listens and writes notes. **Audiobox Aesthetics** can score quality. **Hermes** reads everything as text and decides. DSP measurements stay authoritative.

## Proposed by Claude (not yet confirmed by the owner)
- Check each file's bitrate. Warn on ≤128 kbps MP3s and exclude their top end from learning.
- One library = general taste; per album, tick which references are the active target (the old library already had an `active` field).
- **Translation checks**: simulate car, earbuds, phone and mono; measure what changes (low-end swell, vocal masking, 2–5 kHz harshness) for references and the owner's songs; Omni listens to each simulation.
- References must actually steer processing (EQ through the calibrated Pro-Q 4, mix balance, saturation, width), not only pick 1 of 3 near-identical mixes.

## Facts found in the code (v0.29.0)
- `reference_learning.py` and `ReferenceLibraryDialog` work, but FRANKENSTEM's `settings/` has no `reference_learning.json`. The owner's 3 references live in `../ai-mastering-lab-starter/settings/`.
- References are used only in `album_mix_evaluation.choose_candidate`, as a weak hint for choosing among Balanced, Vocal Focus and Punchy, which differ by ±1 dB group gains. This is why it "never worked".
- Hermes today: group gains ±1 dB (`album_ai_brain.py`), picks 1 of 3 mixes, optional EQ (`ai_fx_intelligence.propose_for_wav`).
- Plugin calibration: Pro-Q 4 and Pro-C 3 are calibrated. soothe2, Saturn 2 and Pro-R 2 load with preset/default state only (`fx_chain.py`). Pro-L 2 is assigned but unused. Stem saturation exists (`stem_saturation.py`, heuristic, opt-in). There is no stereo-width processing; width is only measured.
- Omni runs outside Ollama (llama.cpp or Python). Most audio models hear at 16 kHz, so they are deaf above ~8 kHz. GPU: RTX 5070 Ti 16 GB (Qwen2.5-Omni-7B fits quantized; Qwen3-Omni is tight).

## Open questions for the owner
- How should Learning use the per-album active references versus general taste? (The proposal above is pending confirmation.)
- Approaches for running Omni (bundled Python vs llama.cpp server), to be laid out next.

## Agreed order of work
1. UI cleanup check — done, see `docs/UI_AUDIT_2026-12-05.md`.
2. Learning tab (this document).
3. Easy installer (after Omni's dependencies are known).
4. Calibrating soothe2, Saturn 2 and Pro-L 2, when Hermes needs them.
