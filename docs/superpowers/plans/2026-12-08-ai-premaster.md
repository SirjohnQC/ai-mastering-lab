# AI Pre-master per Stem — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every stems song produced in ALBUM gets an automatic per-stem pre-master (measure → rule candidates → Hermes decides → render on real plugins or stand-ins → judge keeps only what doesn't harm), with a background plugin self-calibration, a Before/After, a "What was done" list and one off-switch — shipped as v0.32.0.

**Architecture:** New `premaster_*` modules produce one aligned "pre-master print" per stem in the job cache; `album_stem_pipeline.master_stem_folder` feeds them to the existing mixer through its `prepared` map (index → wav), ahead of the owner's own saturation/de-sizzle. Each fix action renders through a *slot* that uses the owner's real plugin when `settings/plugin_calibration.json` says it passed, else a numpy stand-in. Everything fails closed to the stem untouched.

**Tech Stack:** Python 3, numpy/scipy/soundfile/pyloudnorm, PySide6 (Qt), JUCE host `native/build/mastering-host_artefacts/Release/mastering-host.exe` via `host.run_host`, local Ollama `hermes3:8b`. Tests: `unittest`-style files run with pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-ai-premaster-design.md` (read it; §-numbers below refer to it). Spike reference code: `output/step2-spike/render_spike.py`, `output/step2-spike/stem_listen.py` (gitignored, on disk).

## Global Constraints

- Never modify source stems or saved stem configs; all prints go under the job's `target_dir/premaster/`.
- Every print keeps the source's frames, samplerate and channels exactly (verify like `stem_saturation.prepare_selected_stems`).
- A pre-master failure never fails a song: fall back per fix → per slot (stand-in) → stem untouched → no pre-master; record the reason.
- Hermes: `hermes3:8b`, loopback-only endpoint guard copied from `album_ai_brain.request_hermes`, `temperature 0`, `format: json`; invalid answers are rejected (never clamped) and rule defaults apply.
- Static moves: damp to 70 %, clamp ±2.5 dB, drop |move| < 0.25 dB. Ring notches: dynamic range ≤ −4 dB on lead vocal; static −2 to −2.5 dB, Q 8 elsewhere. Vocals: never a positive EQ gain above 8 kHz.
- Only plugins in `src/mastering_lab/plugin_inventory.json`; plugin params are found by **name**, never trusted by index alone.
- UI text is bilingual (FR, EN) using the surrounding file's existing pattern (`_album_text(fr, en)` in ALBUM, `_t(lang, key)` in LEARNING); never say "approved", say "meets the audio requirements".
- Always show the next step (memory `frankenstem-always-show-next-step`).
- `master_stem_folder(..., premaster=False)` default keeps every existing test's behaviour; the ALBUM project flag `album_premaster_enabled` defaults to **True**.
- Time budget: pre-master adds ≤ ~2 min per song on the owner's machine (parallel stems + print cache are required).
- Run tests with: `python -m pytest tests/<file> -q` from the repo root. Baseline has pre-existing failures (77 at v0.31.0); a task may not add new ones — compare `python -m pytest tests -q -p no:cacheprovider 2>&1 | tail -3` before/after.

## Review Focus

1. **Stem folders that aren't the Suno 7-stem layout** (2 stems, unknown names like "Stem 3.wav", mono files, 44.1 kHz) — expect conservative `fx_other` recipe, no crash, prints still aligned. Test in Task 1 and Task 9.
2. **A plugin that hangs or shows a licence dialog during the startup check** — expect timeout, "needs attention", stand-in used, app usable. Test in Task 5.
3. **Ollama off / Hermes returns partial or extra ids** — expect rule defaults and "Hermes not used: <reason>" in the report. Test in Task 7.
4. **Re-producing a song after toggling the switch or after a plugin update** — expect the master is not reused (signature differs) and the next step says "produce again". Test in Task 10.
5. **Silent or near-silent stems, and the owner's own saturation on the same stem** — expect `level`/mute only when peak < −50 dBFS, no division-by-zero in measures, and owner saturation replaces pre-master saturation (no stacking). Test in Task 3 and Task 10.

---

### Task 1: Stem roles

**Files:**
- Create: `src/mastering_lab/premaster_roles.py`
- Test: `tests/test_premaster_roles.py`

**Interfaces:**
- Produces: `ROLES: tuple[str, ...] = ('lead_vocal','backing_vocal','drums','percussion','bass','guitar','keys','synth','strings','fx_other')`; `role_of(track: dict) -> str` (track has `file`, optional `category`); `group_of_role(role: str) -> str` returning one of `auto_mix_candidates` groups `vocals|drums|bass|guitars|other`.

- [ ] **Step 1: Write the failing test**

```python
CASES = {'0 Lead Vocals.wav':'lead_vocal','1 Backing Vocals.wav':'backing_vocal','2 Drums.wav':'drums',
         '3 Bass.wav':'bass','4 Guitar.wav':'guitar','5 Synth.wav':'synth','6 Other.wav':'fx_other',
         'Piano.wav':'keys','Keys.wav':'keys','Organ.wav':'keys','Strings.wav':'strings',
         'Percussion.wav':'percussion','Vocals.wav':'lead_vocal','Harmony Vox.wav':'backing_vocal',
         'BGV.wav':'backing_vocal','Stem 3.wav':'fx_other'}
def test_roles(self):
    for name, role in CASES.items():
        self.assertEqual(role_of({'file': f'C:/x/{name}'}), role, name)
def test_groups_map_back(self):
    self.assertEqual(group_of_role('backing_vocal'), 'vocals')
    self.assertEqual(group_of_role('keys'), 'other')
    self.assertEqual({group_of_role(r) for r in ROLES}, {'vocals','drums','bass','guitars','other'})
```

- [ ] **Step 2: Run** `python -m pytest tests/test_premaster_roles.py -q` → FAIL (module missing).
- [ ] **Step 3: Implement** word matching on `category + file stem`, lower-cased; backing markers (`backing`, `bgv`, `harmony`, `choir`, `background`) checked before generic vocal markers (`vocal`, `voice`, `vox`, `chant`); `percussion` before `drums` (`drum`, `kick`, `snare`); keys = `piano|keys|organ|rhodes|clavier`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(premaster): stem roles beyond five groups`.

---

### Task 2: Per-stem measurement

**Files:**
- Create: `src/mastering_lab/premaster_measure.py` (promote `output/step2-spike/stem_listen.py` logic)
- Test: `tests/test_premaster_measure.py`

**Interfaces:**
- Produces: `measure_stem(path: str|Path) -> dict` with keys `peak_dbfs, rms_dbfs, active_pct, stereo_corr, bands_rel: dict[float,float]` (third-octave centres 31.5…20000, dB re loudest band), `quiet_floor_rel: dict[float,float]`, `resonances: list[[hz, prominence_db]]` (150 Hz–12 kHz, prominence ≥ 9 dB, sorted desc, max 8), `lowest_real_band_hz: float` (lowest centre with `bands_rel > -30`), plus `silent: bool` (peak < −90 dBFS). `measure_song(paths: dict[str,str]) -> dict` → `{'stems': {name: measure}, 'masking': {name: db}}` where masking = that stem's 3–6 kHz level minus the lead vocal's (only when a `lead_vocal` exists). `band_threshold_db(path, hz, offset_db) -> float` = 75th-percentile envelope level of an `iirpeak(hz, Q=4)` band on louder-than-median frames + offset (used for Pro-Q dynamic thresholds).

- [ ] **Step 1: Write failing tests** with synthetic 48 kHz signals written to a temp dir:
  - pink-ish noise + a 744 Hz sine 15 dB above → `resonances[0][0]` within 2 % of 744 and prominence ≥ 9;
  - identical L/R → `stereo_corr > 0.99`; independent L/R noise → `< 0.2`;
  - an all-zeros file → `silent is True`, no exception, `resonances == []`;
  - mono file and 44.1 kHz file both measure without error (Review Focus 1).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** with the spike's STFT (N=8192 at 48 k, scaled for other rates), active frames = frame RMS > max − 40 dB, Savitzky-Golay smoothing for prominence. Stream long files in blocks where the spike loaded whole (7 × 35 MB is fine whole; keep simple).
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(premaster): per-stem measurement`.

---

### Task 3: Rules → candidate fixes

**Files:**
- Create: `src/mastering_lab/premaster_rules.py`
- Test: `tests/test_premaster_rules.py` (fixture: `tests/fixtures/premaster_sunrise_measure.json` — copy of the spike's `summary` block from `output/step2-spike/sunrise.json`, keys renamed to Task 2's)

**Interfaces:**
- Consumes: `role_of` (Task 1), measure dicts (Task 2).
- Produces: `RULES_VERSION = 'premaster-rules-v1'`; `candidates_for(name: str, role: str, measure: dict, song: dict) -> list[dict]`. Each candidate: `{'id': f'{name}:{action}:{n}', 'stem': name, 'role': role, 'code': str, 'action': str, 'plugin': 'FabFilter Pro-Q 4'|'FabFilter Saturn 2'|..., 'params': dict, 'evidence': dict, 'severity': 'info'|'warn', 'default': bool, 'strength_range': [lo, hi], 'family': str, 'why_fr': str, 'why_en': str}`. Actions & params exactly as spec §4 table (`low_cut{hz,slope}`, `high_cut{hz,slope}`, `bell{hz,gain_db,q}`, `notch{hz,gain_db,q}`, `notch_dynamic{hz,range_db,q,threshold_db}`, `deharsh_dynamic{hz,range_db,q,threshold_db}`, `high_shelf{hz,gain_db}`, `saturation{style,drive,mix,band:'full'|'low',split_hz?}`, `compress{threshold_rel_db,ratio}`, `expand{threshold_rel_db,depth_db}`, `width{blend}`, `level{gain_db}|{mute:true}`). `family` ∈ `cut|notch|deharsh|tone|saturation|dynamics|width|level`. Also `apply_strength(candidate, strength: float) -> dict` scaling gains/ranges/mix/blend linearly from `strength_range[0]` at 0.25 to full at 1.0, and `open_questions(cands) -> list[dict]` listing Hermes judgment calls (`{'id','question_en','choices':[...]}`) for: fx_other level (`mute`|`-6`|`-12`), lead vocal width (`yes`|`no`), bass low saturation (`yes`|`no`).

- [ ] **Step 1: Write failing tests** using the fixture:
  - lead vocal → low_cut hz within 120–160, dynamic notches at 744/990/1113/1482 (±2 %) with `range_db == -4`, `bell 3500 gain 1.5`, `deharsh_dynamic 7000 range -3`, `high_shelf 10000 gain -1`, `expand depth -6`, `compress ratio 2`, `saturation tape drive .6 mix .12`, `width blend .18`; all `default True`.
  - no vocal candidate has `gain_db > 0` with `hz > 8000` (any role `*_vocal`).
  - backing vocals → static `notch` −2.5 Q8 at 627/1254/311/1559, low_cut ≈180.
  - bass → `high_cut hz 1000 slope 24`, `low_cut 30`, `saturation tube band low split_hz 200 drive 1.2 mix .5`, `compress ratio 2`.
  - guitar → `bell 180 −2 q1.4`, static notches 744/1248, `deharsh_dynamic 3000 range -2`, `saturation tape .5 .12`.
  - drums → exactly one candidate, `low_cut 35`.
  - fx_other with peak −56 → `level {mute: True}`; with peak −20 → `level {gain_db: -6}`, never mute (Review Focus 5).
  - a static computed move of 0.2 dB is dropped; 4.0 dB static becomes −2.5 after damping and clamp.
  - `apply_strength(c, .5)` on `bell gain 1.5` gives 0.75 (with `strength_range [0,1.5]`).
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** one recipe function per role; numbers derived from the measure: low cut = one octave below `lowest_real_band_hz` clamped per role (vocal 100–180, backing 150–220, guitar 60–100, bass 25–40, drums 30–40, synth/keys 150–300, strings 80–150); notches from the top resonances ≥ 11 dB prominence (max 4 per stem); thresholds via `band_threshold_db` evidence passed through `song['paths']`. Old-tool damping/clamp/drop applied to static `bell`/`high_shelf` only.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(premaster): per-role rules produce candidate fixes`.

---

### Task 4: Pro-Q 4 full band mapping

**Files:**
- Modify: `src/mastering_lab/proq4.py` (add; keep existing functions untouched)
- Test: `tests/test_proq4_bands.py`

**Interfaces:**
- Produces: `SHAPES = {'bell':0.0,'lowshelf':0.1,'lowcut':0.2,'highshelf':0.3,'highcut':0.4}`, `SLOPES = {6:.1,12:.2,18:.3,24:.4,36:.6,48:.7}`, `q_normalized(q) = ln(q/0.025)/ln(1600)`, `threshold_normalized(db)` = `(clamp(db,-48,-0.5)+60)/60`, `band_changes(inspect: dict, bands: list[dict]) -> tuple[list[tuple[int,float]], list[dict]]` returning host `--set` pairs and expected readbacks `{index, want, kind:'hz'|'db'|'q'|'text'}`; `verify_readback(expected, parameter_changes: list[dict]) -> None` raising `ValueError` on mismatch (Hz/Q rel 2–3 %, dB abs 0.06, text exact). Band dict = Task 3 EQ actions mapped: `low_cut→lowcut`, `high_cut→highcut`, `bell|notch→bell`, `notch_dynamic|deharsh_dynamic→bell gain 0 + Dynamic Range + Dynamics Manual + Threshold`, `high_shelf→highshelf`. Max 24 bands.

- [ ] **Step 1: Write failing tests** against a fake inspect payload built from names `Band {n} Used|Enabled|Frequency|Gain|Q|Shape|Slope|Dynamic Range|Dynamics Auto|Threshold` at indices `24*(n-1)+{0,1,2,3,4,5,6,9,11,12}`:
  - `low_cut 140/24` → sets `(0,1.0),(1,1.0),(5,0.2),(6,0.4)` and freq normalized `ln(14)/ln(3000)`;
  - `notch_dynamic 744 range -4 thr -30` → `(9, 26/60)`, `(11,1.0)`, `(12, 0.5)`;
  - `verify_readback` passes on `'744.00 Hz','-4.00 dB','8.000'` and raises on `'770.0 Hz'` when 744 Hz was wanted;
  - a 25th band raises `ValueError`.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(proq4): full band mapping incl. shape, slope, Q, dynamics`.

---

### Task 5: Plugin self-calibration framework + Pro-Q 4 recipe

**Files:**
- Create: `src/mastering_lab/plugin_calibration.py`
- Test: `tests/test_plugin_calibration.py`

**Interfaces:**
- Consumes: `host.run_host`, `proq4` (Task 4).
- Produces:
  - `CALIBRATION_PATH = 'settings/plugin_calibration.json'` (relative to app root).
  - `class Recipe` (dataclass): `plugin_name: str` (inventory name), `params: dict[str,str]` role→parameter name, `probe(runner, host, plugin, workdir) -> dict` (value→text maps), `response(runner, host, plugin, workdir, maps) -> dict`, `passes(result) -> bool`.
  - `plugin_identity(path) -> dict` `{path, size, mtime_ns, sha256_16}` (hash of the `.vst3` bundle's main binary or the file).
  - `calibrate_all(root, recipes: list[Recipe], *, runner=run_host, host=None, timeout_s=120, progress=None, stop=None) -> dict` writing the cache atomically and returning `{plugin_name: {'status': 'ready'|'needs_attention'|'missing', 'identity':..., 'maps':..., 'response':..., 'reason': str}}`; skips a plugin whose cached identity matches and status is `ready`.
  - `status_for(root, plugin_name) -> dict|None`; `ready(root, plugin_name) -> bool`.
  - `PROQ4_RECIPE` — probes Shape/Slope/Q/Dynamic Range/Threshold text at the Task 4 normalized values in one host render (24 bands × 1 param per render, as the spike's `probe.py`) and passes when every text matches Task 4's mapping.
  - Probe helper `probe_texts(runner, host, plugin, sets: list[tuple[int,float]], workdir) -> list[str]` rendering a 0.1 s silent 48 kHz stereo WAV and returning `display_text` per set.

- [ ] **Step 1: Write failing tests** with a fake runner:
  - fake returns correct texts → status `ready`, cache file written, second call does **not** invoke the runner (identity unchanged);
  - changing the fake plugin file's bytes → recalibrates;
  - fake runner raising `subprocess.TimeoutExpired` → `needs_attention` with reason containing "timeout", next plugin still processed (Review Focus 2);
  - plugin path missing → `missing`;
  - `stop` set → returns early, cache not corrupted (atomic write via temp + replace).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** (pass `timeout=timeout_s` through `run_host`). **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(calibration): background plugin self-calibration framework, Pro-Q 4 recipe`.

---

### Task 6: Stand-ins + Saturn 2 / Pro-C 3 / Pro-DS / Pro-G recipes

**Files:**
- Create: `src/mastering_lab/premaster_standins.py`, `src/mastering_lab/calibration_recipes.py`
- Test: `tests/test_premaster_standins.py`, `tests/test_calibration_recipes.py`

**Interfaces:**
- Produces (stand-ins, all `np.ndarray (n,2) float64 → same shape`, rate arg): `saturate(x, rate, style, drive, mix)`, `saturate_low(x, rate, split_hz, style, drive, mix)`, `compress(x, rate, threshold_db, ratio, attack_ms=15, release_ms=150) -> (y, max_gr_db)`, `expand(x, rate, threshold_db, depth_db=-6, ratio=2.0)`, `width(x, rate, blend)`, `level(x, gain_db=None, mute=False)`. Use the spike's algorithms (`render_spike.py`) and `album_saturation_preview._shape`.
- Produces (recipes): `SATURN2_RECIPE`, `PROC3_RECIPE`, `PRODS_RECIPE`, `PROG_RECIPE`, `ALL_RECIPES = [PROQ4_RECIPE, SATURN2_RECIPE, PROC3_RECIPE, PRODS_RECIPE, PROG_RECIPE]`, and per recipe `settings_for(action_params: dict, calibration: dict) -> list[tuple[int,float]]` returning the host sets that reproduce the stand-in (spec §12.2). Parameter names (verified 2026-12-08 by `inspect`):
  - Saturn 2: `Mix`(5), `Output Gain`(2, default −1 dB → set 0 dB), `Num Active Bands`(6), `Band 1 Style`(10), `Band 1 Drive`(11), `Band 1 Mix`(17), `Band 1 Crossover Frequency`(22) for low-band mode with 2 bands.
  - Pro-C 3: `Style`(0), `Threshold`(1), `Ratio`(4), `Knee`(5), `Attack`(7), `Release`(8), `Auto Gain`(19 → set Off), `Dry Gain`(17).
  - Pro-DS: `Mode`(0 Single Vocal), `Threshold`(1), `Range`(2), `Band Processing`(3), `High-Pass Frequency`(10).
  - Pro-G: `Threshold`(0), `Ratio`(2), `Range`(4), `Style`(5 → an expander style), `Attack`(6), `Release`(7).
  Each recipe's `response` renders a fixed test signal (Saturn: 200 Hz sine at −12 dBFS, measures H2+H3 level re fundamental at 3–5 drive values; Pro-C 3: 1 kHz tone stepping −30→−6 dBFS, measures steady GR; Pro-G: tone at 10 dB below threshold, measures attenuation; Pro-DS: pink-noise bursts high-passed at 5 kHz, measures reduction) and stores the response table; `settings_for` picks the knob value whose measured response is closest to the stand-in's response on the same signal.

- [ ] **Step 1: Write failing stand-in tests:** saturate preserves shape/length and adds H2/H3 energy; `saturate_low` leaves content above 1 kHz within 0.1 dB; `compress` on a −6 dBFS tone with threshold −20 ratio 2 gives max GR ≈ −7 dB (±1); `expand` attenuates a tone 20 dB under threshold by ≤ 6 dB; `width` drops L/R correlation of a mono signal below 0.98 and mono fold-down loses ≤ 1 dB per third-octave above 250 Hz; `level(mute=True)` is all zeros.
- [ ] **Step 2: Write failing recipe tests** with a fake runner returning canned `parameter_changes`/rendered WAVs: `settings_for` for Saturn 2 picks the drive whose canned H2+H3 matches the stand-in's measured value; Pro-C 3 sets `Auto Gain` Off; each recipe's `passes` is False when a required parameter name is absent from inspect.
- [ ] **Step 3: Run** both → FAIL. **Step 4: Implement.** **Step 5: Run** → PASS.
- [ ] **Step 6 (manual, real host):** `python -c "from mastering_lab.plugin_calibration import calibrate_all; from mastering_lab.calibration_recipes import ALL_RECIPES; import json; print(json.dumps({k:v['status'] for k,v in calibrate_all('.', ALL_RECIPES).items()}))"` with `PYTHONPATH=src` → expect five plugins `ready` (or a clear `needs_attention` reason), total under ~10 min.
- [ ] **Step 7: Commit** `feat(premaster): stand-ins and Saturn 2 / Pro-C 3 / Pro-DS / Pro-G calibration recipes`.

---

### Task 7: Hermes decides

**Files:**
- Create: `src/mastering_lab/premaster_hermes.py`
- Test: `tests/test_premaster_hermes.py`

**Interfaces:**
- Consumes: candidates + `open_questions` (Task 3).
- Produces: `STRENGTHS = (0.25, 0.5, 0.75, 1.0)`; `request(payload: dict, *, model='hermes3:8b', endpoint='http://127.0.0.1:11434', timeout=60) -> dict`; `validate(answer: dict, candidates: list[dict], questions: list[dict]) -> dict` → `{'decisions': {cid: {'apply': bool, 'strength': float, 'reason': str}}, 'answers': {qid: choice}}`, raising `ValueError` on: missing/extra candidate ids, strength not in `STRENGTHS`, empty reason, answer not in that question's choices, extra root keys. `decide(candidates, questions, measures, *, ask=None, enabled=True) -> (decisions: dict, report: dict)`; report `{'mode': 'hermes'|'fallback', 'reason'?: str, 'model'?: str}`. Fallback decisions = each candidate's `default` at strength 1.0, reason = its `why_*` text; fallback answers = the rule default per question (`mute` when peak < −50 else `-6`; width `yes`; bass saturation `yes`).

- [ ] **Step 1: Write failing tests:** valid answer accepted; answer missing one id → fallback with reason mentioning the id; extra id → fallback; strength 0.6 → fallback; `ask` raising `URLError` → `{'mode':'fallback','reason':'URLError: …'}`; `enabled=False` → fallback reason "Hermes off"; non-loopback endpoint → `ValueError` before any request (Review Focus 3).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement** (system prompt: choose only among given ids/choices, one short plain reason each, JSON only; payload compact: per stem role + 6 key measures + candidates `{id, action, summary, default}`). **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(premaster): Hermes chooses fixes within guardrails`.

---

### Task 8: Render slots

**Files:**
- Create: `src/mastering_lab/premaster_render.py`
- Test: `tests/test_premaster_render.py`

**Interfaces:**
- Consumes: Tasks 3, 4, 5, 6.
- Produces: `CHAIN_ORDER = ('level','cut','notch','deharsh','tone','expand','compress','saturation','width')` (EQ families `cut|notch|deharsh|tone` share one Pro-Q 4 instance); `render_stem(source: Path, out: Path, fixes: list[dict], *, root: Path, runner=run_host, host=None, calibration: dict) -> dict` returning `{'out': str, 'applied': [{'id','plugin','real': bool,'standin_for'?: str,'readback'?: list}], 'failed': [{'id','reason'}]}`; slot choice: EQ always Pro-Q 4 if `ready` else numpy RBJ biquads stand-in; saturation→Saturn 2|`saturate*`; compress→Pro-C 3|`compress`; expand→Pro-G|`expand`; vocal `deharsh_dynamic` at ≥ 6 kHz → Pro-DS when ready else stays a Pro-Q 4 band; width→`width` (always stand-in this release, `standin_for: 'Nectar 4 Dimension'`); level→`level`. A failing real render retries that slot as its stand-in once, then records it in `failed`. Output must match source frames/rate/channels or raise. `render_all(stems: dict[str,Path], plan: dict[str,list], out_dir, *, workers=4, **kw) -> dict` using `ThreadPoolExecutor`; cache: output name `stem-{index}-{sha16(source identity + json(fixes) + calibration identities + RULES_VERSION)}.wav`, reused if present.

- [ ] **Step 1: Write failing tests** with a fake runner that copies input to output and echoes `display_text`: fixes on a short stem produce one Pro-Q 4 call holding all EQ bands; when calibration says Saturn 2 not ready, `applied` shows `real False, standin_for 'FabFilter Saturn 2'`; fake runner raising for Pro-C 3 → stand-in used and id not in `failed`; fake returning wrong length → stem raises and `render_all` reports the stem as untouched (Global Constraint: fail closed); cache hit makes zero runner calls.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `feat(premaster): render slots, real plugin or stand-in`.

---

### Task 9: Judge + orchestrator

**Files:**
- Create: `src/mastering_lab/premaster_judge.py`, `src/mastering_lab/premaster.py`
- Test: `tests/test_premaster_judge.py`, `tests/test_premaster.py`

**Interfaces:**
- Consumes: Tasks 1–3, 7, 8; `learning_measure.measure_systems`, `learning_measure.vocal_clarity_db`, `spectrum_check.scan_spectrum`, `stem_mixer.render_mix`, `learning_state` settings loader for the systems config (use the same settings object LEARNING uses: `learning_settings.json`).
- Produces:
  - `judge_stem(before: dict, after: dict, fixes: list[dict]) -> dict` (`before/after` = Task 2 measures) → `{'keep': [family], 'drop': [{'family','reason_en','reason_fr'}]}` per spec §7/§12.1: `notch` kept if the targeted ring's prominence fell ≥ 3 dB; `cut` if energy below cut fell ≥ 3 dB; bass `high_cut` if bands ≥ 1.25 kHz fell ≥ 6 dB; character families kept unless clipping (peak ≥ −0.1 dBFS), a new resonance ≥ 12 dB appeared, or for `width` mono fold-down loses > 1 dB in any third-octave ≥ 250 Hz.
  - `judge_mix(before_wav, after_wav, settings) -> dict` → `{'ok': bool, 'reasons': [...]}`; not ok if vocal clarity (car/phone/earbuds) drops by more than the step 1 margin `settings['margins']` uses, or `scan_spectrum` reports a `warn` finding absent before, or after peak > before peak + 3 dB pre-match. Tonal difference alone never fails.
  - `run_premaster(config: dict, folder: Path, target_dir: Path, *, root: Path, hermes=True, ask=None, runner=None, render_mix_fn=None, stop=None, progress=None, owner_saturation: set[str]=frozenset()) -> tuple[dict[str,str], dict]` → (`prepared` index→print path, `report`). Flow: roles → measure → candidates (drop `saturation` candidates for stems in `owner_saturation`, spec §12.3) → Hermes decide → `render_all` → per-stem judge (re-render once without dropped families) → render balanced premix before/after with `render_mix_fn or render_mix` → `judge_mix`; if not ok retry with safe subset (families `cut|notch|deharsh` only) then none → write loudness-matched `before.wav`/`after.wav` (pyloudnorm, common target ≤ −1 dBFS peak, as the spike) under `target_dir/premaster/`.
  - Report shape (stored as `album_premaster` on the result): `{'version': RULES_VERSION, 'enabled': True, 'mode': 'full'|'safe_subset'|'none', 'hermes': {...}, 'stems': {name: {'role', 'applied': [...], 'dropped': [...], 'failed': [...], 'hermes_reasons': {id: reason}}}, 'mix_judge': {...}, 'before_wav', 'after_wav', 'deesser_stems': [source paths de-essed], 'signature': str, 'seconds': float}`. `signature` = sha16 of RULES_VERSION + calibration identities/status + stem source signatures + hermes on/off.
  - Any exception inside → `({}, {'enabled': True, 'mode': 'none', 'error': str})`.
  - `signature_for(folder: Path, root: Path, *, hermes: bool = True) -> str` — the same `signature` computed without running anything (used by `can_reuse_master`).

- [ ] **Step 1: Write failing judge tests** with hand-built before/after measure dicts for each rule above (keep and drop case each), and `judge_mix` with fake measures (clarity −0.5 dB beyond margin → not ok; only tonal change → ok).
- [ ] **Step 2: Write failing orchestrator tests** on a temp folder of 3 synthetic stems (`Lead Vocals` mono with a 744 Hz ring, `Bass`, `Stem 3`) with fake runner + fake `ask` + fake `render_mix_fn`: returns prepared for every non-skipped stem, prints aligned, report `mode 'full'`; fake mix judge failure path yields `mode 'safe_subset'`; exception in `render_all` yields `mode 'none'` and empty prepared; `owner_saturation` stem has no saturation in `applied`.
- [ ] **Step 3: Run** → FAIL. **Step 4: Implement.** **Step 5: Run** → PASS.
- [ ] **Step 6: Commit** `feat(premaster): judge and orchestrator`.

---

### Task 10: Pipeline integration

**Files:**
- Modify: `src/mastering_lab/album_stem_pipeline.py` (`master_stem_folder` ~228–383, `can_reuse_master` 37–75), `src/mastering_lab/stem_saturation.py` (`prepare_selected_stems`), `src/mastering_lab/de_sizzle.py` (`auto_stem_sizzle`)
- Test: `tests/test_premaster_pipeline.py`

**Interfaces:**
- Consumes: `run_premaster` (Task 9).
- Produces: `master_stem_folder(..., premaster: bool = False, premaster_fn=None)`; result keys `album_premaster` (report) and `album_premaster_signature`; `can_reuse_master(row, *, ..., premaster: bool = False)` returns False when `bool(result.get('album_premaster', {}).get('enabled')) != premaster` or (premaster and saved signature != current calibration-inclusive signature computed by `premaster.signature_for(folder, root)`). `prepare_selected_stems(..., sources: dict[str,str] | None = None)` — when given, the processor reads `sources[str(index)]` instead of `track['file']` and the cache identity includes that input file's size/mtime. `auto_stem_sizzle(config, manual, *, skip: set[str] = frozenset(), ...)` skips sources in `skip`.
- Order inside `master_stem_folder` when `premaster`: `run_premaster(owner_saturation=set(validated saturation keys))` → `prepared = dict(premaster_prepared)` → `auto_stem_sizzle(..., skip=set(report['deesser_stems']))` → `prepare_selected_stems(..., sources=prepared)` merged into `prepared` → `prepare_de_sizzle(...)` (already chains via `prepared.get(key, source)`) → existing variants. Tracks with a key in `prepared` get `eq=True`, `fx_chain` gains `{'kind':'ai_premaster'}`.

- [ ] **Step 1: Write failing tests** (reuse `tests/test_album_stems_batch.py` setup style): with `premaster=True` and a fake `premaster_fn` returning a prepared print, the fake mixer receives `prepared` containing it and `fx_chain` includes `ai_premaster`; with `premaster=False` behaviour identical to today (existing assertions); owner saturation reads the pre-master print (`sources`) and is the only saturation (Review Focus 5); auto de-sizzle skipped for `deesser_stems`; `can_reuse_master` False after toggling `premaster` and after the signature changes (Review Focus 4).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** new tests + `tests/test_album_stems_batch.py tests/test_album_saturation_v0264.py tests/test_de_sizzle.py` → PASS.
- [ ] **Step 5: Commit** `feat(album): AI pre-master stage in the stems pipeline`.

---

### Task 11: ALBUM switch, What was done, Before/After, learning record

**Files:**
- Modify: `src/mastering_lab/album_studio_ui.py` (options block ~1320–1340, `_update_production_flow` ~1460, worker `__init__`/`run` ~44–100), `src/mastering_lab/release_report.py` (`what_was_done` 106–168), `src/mastering_lab/learning_ui.py` (song detail ~380, uses `CarPlayer`), `src/mastering_lab/learning_ui_text.py`, `src/mastering_lab/learning_state.py`
- Test: `tests/test_premaster_ui.py`, extend `tests/test_learning_state_release.py`

**Interfaces:**
- Consumes: result `album_premaster` (Task 9/10).
- Produces: project flag `album_premaster_enabled` (default True); checkbox placed **above** "advanced" (visible, not hidden) with text `('Pré-master IA par stem (EQ et corrections sur vos plugins)', 'AI pre-master per stem (EQ and fixes on your plugins)')`; production flow text when on: `('Analyse des stems → Pré-master IA → Mix → Mastering → QC', 'Analyze stems → AI pre-master → Mix → Master → QC')`; toggling saves and shows `('Prochaine étape : produire à nouveau les chansons pour appliquer ce changement.', 'Next: produce the songs again to apply this change.')`; worker gets `premaster: bool` and passes it to `master_stem_folder` and `can_reuse_master`. Corrective-EQ checkbox tooltip gains `('Le pré-master IA égalise déjà chaque stem.', 'The AI pre-master already EQs each stem.')`. `what_was_done` adds, first, one line per stem with applied fixes: `"{stem} – {plugin or 'stand-in for '+plugin}: {plain move}" + ' — "' + reason + '"'`, then `"Tried, not kept: {stem} {family} ({reason})"`, then `"Hermes not used: {reason}"` when fallback, then `"Pre-master off for this song: {error}"` when `mode == 'none'` with error. LEARNING song detail: two buttons `▶ Before` / `▶ After` (FR `▶ Avant` / `▶ Après`) visible only when `before_wav`/`after_wav` exist, loading `CarPlayer` with `{'before':…, 'after':…}`, caption `(same loudness)` / `(même volume)`. `learning_state.store_premaster_record(state, track_path, master_hash, report)` and `premaster_record(state, track_path, master_hash)`; stored record = report minus wav paths plus `{'owner_verdict': None}`; `set_premaster_verdict(state, track_path, master_hash, verdict: 'after'|'before'|'same')` called when the owner presses a small "I prefer: Before / After / Same" row under the buttons. `LearningPage.refresh` calls `store_premaster_record` once per (track, master hash) whose result has `album_premaster` and no record yet.

- [ ] **Step 1: Write failing tests:** default project → checkbox checked and worker receives `premaster=True`; unchecking saves `False` and updates the flow text; `what_was_done` on a sample report yields the applied line with "stand-in for FabFilter Saturn 2", the "Tried, not kept" line and the Hermes fallback line, in both languages; song detail shows Before/After buttons only when both wavs exist; record round-trips through `save_state`/`load_state` with verdict set.
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** new tests + `tests/test_learning_ui.py tests/test_learning_ui_release.py tests/test_album_release_ready.py` → PASS (no new failures).
- [ ] **Step 5: Commit** `feat(ui): AI pre-master switch, what was done, before/after`.

---

### Task 12: Startup plugin check in the app

**Files:**
- Modify: `src/mastering_lab/desktop.py` (startup after `win.show()` ~840; Plugins menu ~103)
- Create: `src/mastering_lab/plugin_check_worker.py`
- Test: `tests/test_plugin_check_worker.py`

**Interfaces:**
- Consumes: `calibrate_all`, `ALL_RECIPES` (Tasks 5–6); plugin paths from `plugin_inventory.json` (match by `name`).
- Produces: `class PluginCheckWorker(QThread)` with signals `progress(str)` and `finished_check(object)` (the status dict); `status_text(statuses: dict, lang) -> tuple[str, str]` giving `(fr, en)`: while running `Vérification de vos plugins : {name} ({i} sur {n})…` / `Checking your plugins: {name} ({i} of {n})…`; done all ready `{n} plugins prêts pour le pré-master IA.` / `{n} plugins ready for the AI pre-master.`; with problems `… {name} demande votre attention : {reason}. Ouvrez-le une fois dans votre DAW, puis Plugins → Vérifier les plugins à nouveau.` / `… {name} needs attention: {reason}. Open it once in your DAW, then Plugins → Check plugins again.` Started with `QTimer.singleShot(1500, …)` after `start_ollama_check`; permanent status-bar label; menu action `Check plugins again` (forces recalibration of `needs_attention` ones only).

- [ ] **Step 1: Write failing tests** for `status_text` (three cases, both languages) and worker run with a fake `calibrate_all` emitting progress then finished (use `QCoreApplication` like existing worker tests, e.g. `tests/test_learning_wiring.py`).
- [ ] **Step 2: Run** → FAIL. **Step 3: Implement.** **Step 4: Run** → PASS.
- [ ] **Step 5: Manual check:** `Start FRANKENSTEM.bat`; window appears immediately, status bar shows progress, then the ready line; UI stays responsive during the check.
- [ ] **Step 6: Commit** `feat(desktop): background plugin check at startup`.

---

### Task 13: Acceptance, release v0.32.0, merge

**Files:**
- Create: `tests/test_premaster_acceptance.py` (skipped unless env `FRANKENSTEM_ACCEPTANCE=1`), `docs/RELEASE_PREMASTER_v0320.md`
- Modify: `src/mastering_lab/version.py` (`APP_VERSION = '0.32.0'`), `README.md` (one short section)

- [ ] **Step 1: Write the acceptance test** on `E:/Losing Motivation EP/All We Know Is Falling/stem/Sunrise Always Meant Goodbye` with `hermes=False` (spec §12.4), real host, current calibration: assert `mode == 'full'`; balanced premix after vs before (loudness-matched): 300 Hz–2 kHz down 0.5–2.5 dB; lead vocal after-print L/R correlation < 0.98; bass after-print energy ≥ 1.25 kHz down ≥ 10 dB; `Other` muted; total pre-master time < 120 s (second run with cache < 10 s). Then run once with `hermes=True` and print what Hermes changed (not asserted).
- [ ] **Step 2: Run** `set FRANKENSTEM_ACCEPTANCE=1 && python -m pytest tests/test_premaster_acceptance.py -q -s` → PASS; paste the printed numbers into the release doc.
- [ ] **Step 3: Full suite** `python -m pytest tests -q -p no:cacheprovider` → no failures beyond the v0.31.0 baseline list.
- [ ] **Step 4: Write** `docs/RELEASE_PREMASTER_v0320.md` in the style of `docs/RELEASE_READY_v0310.md`: what's new, the switch, which plugins are real vs stand-in on this machine, acceptance numbers, known limits (width is a stand-in; Nectar/Timeless/soothe2 recipes later; teacher AI later).
- [ ] **Step 5: Owner listening check:** produce *Sunrise Always Meant Goodbye* in ALBUM with the switch on, play Before/After in LEARNING; the owner confirms by ear (spec §11). Do not merge before this.
- [ ] **Step 6: Commit** `release: v0.32.0 AI pre-master per stem`, then fast-forward/merge to `main` and push (owner's standing preference).
