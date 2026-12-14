<p align="center">
  <img src="src/mastering_lab/assets/frankenstem-wordmark.svg" alt="FRANKENSTEM — AI Mastering Lab" width="800">
</p>

# FRANKENSTEM · AI Mastering Lab

A local Windows studio for stem mixing, comparing alternatives, technical mastering and album preparation. The current desktop application reports **v0.34.0**. Audio processing uses Python, FFmpeg and an optional native JUCE/VST3 host; local Ollama models provide optional advice.

## Start with the music

1. **Import** one song’s stems. Check the selected tracks and enter a song title.
2. **Produce** three premix alternatives: Balanced, Vocal Focus and Punchy.
3. **Compare** the mixes and available compression previews. Listen before choosing; the heart approves compression for mastering. Without an approved compression choice, the original premix is used.
4. **Master** the selected source, listen to the result and review QC/pre-release checks before collecting the WAV.

The window opens on the **ALBUM** tab: add your songs, run **Auto Produce Album**, then **Check & export**. The steps above live in the **SONG** tab for one song at a time. **References** (SONG header) manages local reference profiles. **ADVANCED · STEM+ Console** exposes individual stem controls, and **ADVANCED · Reference EQ** is the older reference-EQ candidate tool.

Original audio remains local. Premixes are not final masters, and passing technical checks does not replace listening.

## Run the desktop app

On Windows, double-click **Start FRANKENSTEM.bat**. It uses the project's virtual environment if present, or Python on PATH. For first-time setup, use the commands below.

Use Python 3.10+ on Windows. From the repository root in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[analysis,dev]" -r requirements-gui.txt sounddevice Pillow
python scripts/desktop.py
```

Install FFmpeg and make `ffmpeg`/`ffprobe` available on PATH for mastering and audio conversion. Build the native host and configure installed, licensed plugins for the VST3 features; see [native build instructions](native/README.md). Pro-Q 4/Pro-C 3 workflows require compatible installed plugins and, for calibrated compression previews, local calibration. Ollama is optional for advice; availability of each audio operation depends on its local tools.

This is a source checkout workflow. The desktop and package versions are both `0.34.0`. The startup loading card displays the FRANKENSTEM logo and version; the main workspace keeps a simple text heading.

## AI pre-master per stem (v0.32.0)

In ALBUM, the **AI pre-master** switch (on by default) cleans each stem before the mix: low cuts, ring notches, de-harsh, bass bleed low-pass, light saturation, compression, expansion and vocal width, with Hermes choosing within fixed limits. Your real FabFilter plugins render each move once their startup check passes; otherwise a stand-in does. A judge keeps only the fixes that measure better, and **Before/After** plays the balanced premix without and with the pre-master at the same loudness. Your stem files are never changed. With the switch off, songs are produced as in v0.31.0. See [the release notes](docs/RELEASE_PREMASTER_v0320.md).

## Enhance (v0.34.0)

**Enhance** is a free, gentler take on DistroKid's paid "Enhance audio": it moves each song part of the way toward a learned target for tone, stereo width and loudness consistency, then Auto Master sets the final level as usual. Three levels: **Off**, **Light** and **Medium**. Pick it on the album screen (then click Auto Produce Album) or on the single-song Auto Master screen. New albums and the single-song screen default to **Medium**; albums made before v0.34.0 load as **Off**, so nothing goes out of date on its own. See [the release notes](docs/RELEASE_ENHANCE_v0340.md).

## Hidden artifacts, escape hatch and fair car level (v0.33.0)

The pre-master now sweeps every stem for hidden artifacts: clicks, dropouts, rings and vocal whistles. It fixes what its tools can (notch, de-click, cut). It leaves a stem untouched if its print would add an artifact. Anything it cannot fix is written to the song's repair markers as "Regenerate that bit in Suno". In LEARNING, a **Hidden artifacts** row lists what is left, with **▶ Listen** (the stem print, then the master, at the Before/After loudness). If you pick **Before**, the Next step offers **Produce this song without the pre-master**. The car "hear it" now plays at the same loudness as Before/After. `python scripts/sweep_album.py <stems root>` lists every finding per song and stem, without writing anything. A song's stems are the audio files (.wav, .flac, .aiff, .mp3) directly in its folder; subfolders (such as READY FOR M) are not read. See [the release notes](docs/RELEASE_HANDOVER_v0330.md).

## Analyze, fix and learn from your ratings

In Compare, rate the three Original premixes from 1 to 5, save your favorite, then use **Use my ratings to create the next pass**. Recent scores now reach the actual generation proposal, as well as future recommendations. Each approved pass creates new WAVs and can be rated again.

For EQ corrections, use **Analyze and propose an EQ fix**, compare Before/After, record your preference, and explicitly choose **Use this EQ version for mastering** if you want that rendered correction as the source. Read [how analysis, corrections and learning connect](docs/AI_FEEDBACK_LOOP.md), including the limits of spectrogram review and automatic cleanup.

## UI and workflow review

In the ALBUM tab, **Check & export** writes the masters and then reviews the exported folder (the one containing `tracklist.json`). The review checks those WAVs, shows tracks with failed checks first, and lets you audition flagged transitions. Ollama adds listening advice when available. The measured queue and playback also work offline.

The [UI review and improvement proposal](docs/UI_FLOW_REVIEW.md) records findings, implemented improvements and the next recommended changes. This iteration adds a reusable vector logo, a clearer bilingual workflow, readable disabled actions, keyboard focus cues and scrolling for smaller displays.

Brand assets:

- [App icon](src/mastering_lab/assets/frankenstem-icon.svg)
- [Wordmark](src/mastering_lab/assets/frankenstem-wordmark.svg)
- [Brand usage](docs/BRAND.md)

## Validation

Focused UI regression checks (no user audio or plugin rendering):

```powershell
$env:PYTHONPATH = 'src'
$env:QT_QPA_PLATFORM = 'offscreen'
python -m pytest -q tests/test_studio_workflow.py tests/test_auto_studio_ui.py tests/test_import_layout.py tests/test_guided_lock.py tests/test_reimport_navigation.py
```

The full historical suite currently has collection conflicts from test modules replacing `sys.modules`, plus stale source/version assertions. See the review for the baseline and validation scope. End-to-end playback, device behavior and licensed VST rendering still require Windows listening tests.

## Project notes

- [Architecture](docs/ARCHITECTURE.md)
- [Live audio engine](docs/FRANKENSTEM_LIVE_AUDIO_ENGINE_v0270.md)
- [Album workflow](docs/ALBUM_INTELLIGENCE_v0250.md)
- [Compression diagnostic module (archived README)](docs/COMPRESSION_DIAGNOSTICS_v0232.md)

Audio, plugin binaries, renders, caches and personal settings are excluded from Git. The older README was specific to a v0.23.2 diagnostic patch; it is preserved as historical documentation rather than presented as installation instructions for the current app.
