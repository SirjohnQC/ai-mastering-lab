# AI pre-master (v0.32.0): follow-ups left after release

Parked by Ruling R38 at the end of the step 2 work (2026-12-10). Carry into step 3 (human handover screen).

## Owner listening check (2026-12-10)
- Owner: master sounds best, the pre-master difference is very subtle. A stronger pre-master could be considered later.
- LEARNING 'hear it' plays the loudest 60 s of the master through the car sim, about 3 dB louder than Before/After. That makes it sound harsher; consider loudness-matching it to Before/After. **Done in v0.33.0:** when the song has a pre-master, 'hear it' gains the excerpt to the Before/After matched loudness before the car simulation (`prepare_car_pair(..., target_lufs=...)`).
- ALBUM showed a stale 'Run the check for Kids In Love' (a song not in the album) and 'Ready to upload: 0 of 4' with 1 song. Investigate.
- Pro-DS is unused until a calibration step measures its matched threshold (R36).
- With Hermes on, the lead vocal width barely changes (corr 0.997): Hermes scales width down.

## Minor findings from the final re-review
- m1: when nothing was printed, the card says "not kept (whole-mix check)" and "read why", but "What was done" has no line explaining why (album_studio_ui.py:1568, release_report.py:246). **Done in v0.33.0:** "What was done" now says "Pre-master not kept: <the whole-mix check's reason>" (`premaster_done`, test `test_premaster_done_explains_not_kept`).
- m2: flipping the pre-master switch doesn't redraw the cards (album_studio_ui.py:1600).
- m3: the stale reason always says "plugins or rules changed", even for a v0.31 master or one made with the switch off.
- m4: the stale check runs for every card on every redraw, uncached, on the UI thread (cheap: file stats and small JSON reads).
- m5: pruning runs before the new master is written. If mastering is then cancelled while Hermes is down, the Before/After of an already outdated master can be deleted, and LEARNING hides its A/B buttons.
- m6: closing the window can take up to about 25 s in the worst case.
- m7: the "out of date" line wins over a more urgent QC next step.
- m8: one French line has two colons.
- m9: the 180 s limit applies per plugin render, not per stem, so a stem can wait 180 s once for each distinct plugin that hangs.

## Deferred minors from the final-review triage
**Can wait (fail closed, cosmetic, or time cost only):**
- T1: backing markers beat instrument words; Bassoon→bass.
- T2: silent stem `lowest_real_band_hz`/`active_pct` values; the rules handle silent stems via peak.
- T3: low_cut text on 0.0/None (the measure always returns a float); fixed constants; `open_questions` EN-only (Hermes-facing only).
- T4: Low Shelf and slopes 6/18/36/48 unprobed (fail closed); unused local; `text` vs `display_text`; host absolute path.
- T5: needs_attention re-probed every launch (background); `index_of` generic; concurrent `calibrate_all` advisory result; `_save_entry` False ignored; no cross-process lock.
- T6: Pro-G threshold offset; Saturn drive clamp; low-band gate at one operating point; −30 dBFS residual; test gaps on the Pro-C/G/DS measure paths.
- T7: budget test assert swallowed; deadline not hard wall-clock (I2 partly covers this).
- T8: sidecar write failure swallowed; calibration over-invalidation in `_cache_key`; host exe identity (M5); `fixes_for` float(strength); mocked `settings_for` test; no print-without-sidecar test; tuple-return contract; `to_prods` test; a plugin failing every time re-renders each run.
- T9: judge measures the whole print; low and high cut share the `cut` family; one character harm drops all character families; `judge_mix` clarity error goes to mode none; safe-subset untested with untouched stems; `run_premaster` writes learning_settings.json if missing (same as LEARNING at launch; not a stem or config); `notch_need_db` string; odd-folder test uses a fake mixer; `_is_owner` docstring after `return`; misleading comment at premaster.py:382.
- T10: test_album_candidates sys.modules leak (pre-existing); side-effect order; failed pre-master never cached (M12); missing owner-saturation key/root=None tests.
- T11: pre-R20 leftovers; `_premaster_loaded` reset at run start; hint for stereo-only projects; no FR test for the "Pre-master off" line.
- T12: window-wiring test skips in the full run; synchronous worker test; partial/locked cache shown as finished; singleShot after close; FileNotFoundError-prefix detection; unused imports in `_plugin_check_done` (desktop.py:233-234); `HostStopped` swallowed by a broad probe catch (handled: the aborted entry is not saved).
- T13: cache hit reports the original seconds; `judge_stem` not re-run after the drop re-render; `probe()` cold cost; `_notch_key`/`_notch_probe_at` near-duplicate notches.

