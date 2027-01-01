# Mission 05 — Independent Video and Audio Quality Assurance

Same rules as Missions 01–04: nothing is claimed as executed unless a command ran and its output was
read; a gate that could not run must not report success; thresholds carry their justification; and no
threshold is moved to obtain green.

**Baseline:** `main` at `20f18e39` (Mission 04, PR #594, merged). Branch `arena/85f59532-ai-studio-automation`.

## Measured baseline, before any edit

The repository already contains a great deal of QA. Counting only modules whose names advertise it:

| Module | What it actually does (read, not assumed) |
|---|---|
| `core/release_gate.py` | "One upload gate for every pipeline". `evaluate()` → `assert_uploadable()` → `ReleaseBlocked`. |
| `src/studio_quality.py` | "Shared evidence-bound quality report". Always returns `release_eligible: False`. |
| `core/rendered_release_review.py` | VLM review of rendered clips + source-quote validation. Needs credentials and network. |
| `core/documentary_release_qa.py` | Fail-closed final QA bound to the exact Stage 5 MP4 (byte size + sha). |
| `core/editing_defect_qa.py` | Deterministic freeze/flash scan using ffmpeg `freezedetect`. |
| `core/audio_quality.py` | ebur128 loudness, true peak, clipped samples, silencedetect. |
| `src/narration_phrase_qa.py` | **Independent ASR** per narration phrase (`local_faster_whisper` default, Qwen3 optional). |
| `src/narration_speaker_qa.py` | Local speaker-embedding drift; docstring states similarity is not identity proof. |
| `core/visual_relevance_qa.py`, `core/news_short_scene_qa.py` | Per-scene relevance by token overlap; per-scene footage coverage. |
| `core/news_source_verification.py`, `core/scientific_verification.py` | Source-tier gate; deterministic constant/claim spot-checks. |
| `core/footage_licence.py`, `core/dedupe.py` | One licence policy for all providers; duplicate-upload ledger. |
| `core/review_contract.py` | v2 package manifest: `video.sha256`, per-scene assets with provenance and `rights.status="unreviewed"`, `release_authorization="not_authorized"`. |

### The gap that justified this mission

`core/release_gate.py` decides publication. Read line by line, its technical gate is:

```python
quality = _load(report_path)                      # quality_report.json written by the pipeline
status  = str(quality.get("status") or ...)        # the pipeline's own verdict
check("technical_qa", status in {"PASS", "REVIEW"}, ...)
same_file = Path(str(quality["video_path"])).name == video.name    # filename only
check("qa_matches_video", same_file, ...)
```

So the gate (1) adopts the production engine's self-reported status, and (2) binds that report to the
artifact **by filename**. A report left behind by an earlier render under the same name passes. Nothing
in the release path opened the video and measured it. `src/studio_quality.py` is honest about it —
it samples *three frames*, and hardcodes `factual`, `rights`, `editorial` to REVIEW — but it is not what
`release_gate` consults.

That is the defect Mission 05 describes as "does not simply trust the production engine's success status".

## Shipped

**`src/final_video_qa.py`** (≈1,100 lines) — one artifact in, one report out. It re-derives what it
can from the bytes, binds every claim to the file's SHA-256, and separates four verdicts the existing
stack conflates: `PASS`, `WARN`, `FAIL`, and **`UNVERIFIED`** for gates that could not run. A mandatory
gate that is UNVERIFIED blocks publication; "the detector was absent" is never rendered as "no defects
found".

Ten gates: `artifact_binding`, `technical_container`, `visual_frames`, `visual_scenes`, `audio_mix`,
`captions`, `narration_lexical`, `script_quality`, `editorial_claims`, `publishing_compliance`. Each
returns findings carrying the measurement that produced it, plus evidence files (`report.json`,
per-detector JSON, full-decode log, extracted frames) under `qa_independent/`.

**`core/release_gate.py`** gained `independent_final_qa`: runs the validator on the actual file and,
**in the automated path** (`require_human_review=False` — the one that publishes without a person),
a critical finding blocks the upload. In the human path it is recorded as a WARN: flipping enforcement
for every pipeline in one commit would change release behaviour that reviewers are currently the
control for. Two non-silent states: `STUDIO_SKIP_INDEPENDENT_QA` records an operator opt-out as a WARN,
and missing FFmpeg/FFprobe records `UNVERIFIED` (blocking only under `STUDIO_REQUIRE_INDEPENDENT_QA`).

**`scripts/final_video_qa.py`** — CLI for pipeline steps and CI: exit 0 publishable, 1 blocked
(`::error::` annotations per reason), 2 the tool itself could not run.

## What my own defective fixtures caught (the useful part)

Every item below was found by running the validator against an intentionally broken encoded file, not
by reading code. Four of them were bugs in **my** first implementation; one is a live hole in existing
QA.

1. **A corrupt file raised instead of being rejected.** `_probe` threw on `moov atom not found` and the
   exception escaped past every handler. The most important defect on the list behaved like a crash in
   the QA tool — which is exactly how gates get bypassed. FFmpeg failure is now *data*: the report says
   `FAIL: the container cannot be parsed`, keeps the probe error as evidence, and marks the pixel and
   audio gates `UNVERIFIED` with the reason.
2. **`Finding`'s field order silently swallowed measurements.** Call sites passed the numbers
   positionally into a slot that was `scene_id`, so the scene rollup crashed on an unhashable dict.
   Reordered, with a `__post_init__` that raises on a dict scene id or an unknown verdict, so the next
   such mistake fails loudly.
3. **Loudness was judged against a target nobody declared.** My first rule was "±3 LUFS of −14". That
   would have failed every correctly-normalised −16 LUFS documentary master. A mismatch is now critical
   only when the *package* states a target; an inferred format default produces a WARN. Inventing a
   delivery standard is the same error as inventing a confidence score.
4. **Geometry claims were treated as bound when they were not.** A manifest whose probe is not hash-bound
   to these bytes may be lying about the paperwork, not the picture — that case is now a WARN, while
   `artifact_binding` fails it separately and hard.
5. **Script scenes are not package scenes.** `release_gate` fed the validator `script["scenes"]`, which
   for Shorts records `image`/`keywords` and has no `assets` key. My gate reported "4 of 4 scenes declare
   no visual asset" on a build that had four assets in `asset_manifest.json`. Two fixes: a scene schema
   that does not model assets returns `UNVERIFIED` instead of `FAIL`, and the gate now merges the asset
   manifest by scene index. **A gate that false-positives on a good render is a gate that gets switched
   off** — this was the most valuable catch, because the failing tests were `test_local_review` and
   `test_publish_safety`, and the tempting wrong move was to weaken the gate rather than the fixture.

## The audio-discontinuity calibration (why a metric was retired)

The obvious detector — maximum sample-to-sample delta — does not work, and the numbers say so:

| fixture | max Δ | median Δ | max/median | RMS step across boundary | kind |
|---|---|---|---|---|---|
| continuous tone | 0.0231 | 0.0152 | 1.5 | 0.001 | benign |
| two tones hard-joined | 0.0443 | 0.0193 | 2.3 | 0.002 | benign |
| **loud pink-noise bed** | **0.6481** | 0.1021 | 6.3 | 0.052 | **benign** |
| **loud → silence bad join** | 0.6606 | 0.0007 | **939.7** | **0.990** | **defect** |

0.6481 versus 0.6606: no threshold separates a loud music bed from a genuine botched join using max
delta. The shipped rule requires **both** `max/median ≥ 40` (≈6× above the worst benign value) and
`RMS step ≥ 0.50` (10× above it), on windows centred on the scene boundaries the package declares.
Verified end to end: the bad join is reported at `2.00 s`, and the pink-noise bed is **not** flagged.

What it provably cannot do, documented in the module and in `limitations`: a *single-sample* click.
A ±9000/32768 impulse injected into continuous tone measured max Δ 0.0597, ratio 7.9 — inside the benign
band — because AAC 256k smeared it (the pre-encode PCM measured 0.8999). So this gate detects joins,
and makes no click-detection claim. Detecting those needs pre-encode audio and a transient detector.

## A live gap in the existing audio QA

`core/audio_quality.inspect_audio` on a 5-second file whose audio track is `anullsrc` — total silence —
returned:

```
status="REVIEW", issues=[], metrics={"integrated_lufs": -Infinity, "true_peak_dbfs": -Infinity,
                                      "silence_intervals": [{"start": 0.0, "end": 5.0}],
                                      "long_silence_count": 1, "clipped_samples": 0}
```

Nothing downstream treats that as a failure. A silent master is not "a quiet mix"; it is a video with
no narration. `final_video_qa` decides it: `integrated_lufs` at or below −60 (or −Infinity) is
`audio_mix FAIL / CRITICAL`, with the meter output preserved as evidence. The test is
`test_an_inaudible_track_is_critical_even_though_the_shared_screener_says_review`. `core/audio_quality.py`
itself was left untouched: it is a monitored module whose verdicts other pipelines depend on, and
silence still surfaces there as `REVIEW` for a human. Changing it belongs in a separate, deliberate
increment.

## Verification executed

| Run | Result |
|---|---|
| `tests/test_final_video_qa.py` | **49 passed in 52.23 s** — every fixture is a real FFmpeg encode |
| CLI exit codes | defective → `1` with `::error::` reasons; hash-bound valid package → `0` with `publishable=True`; missing file → `2` |
| `tests/test_publish_safety.py`, `test_local_review.py`, `test_build_recovery.py` | **71 passed, 2 subtests** after converting four zero-byte placeholder "videos" to real 2-second encodes with hash-bound reports |
| `test_final_video_qa`, `test_visual_content_qa`, `test_render_capacity`, `test_renderer_capacity_wiring`, `test_quality`, `test_e2e_shorts_render`, `test_longform_review_package`, `test_daily_news_review_package` | **150 passed, 67 subtests in 6 min 02 s** |
| `test_protected_workflow_manifest`, `test_workflow_audit`, `test_v2_protected_boundary` | **23 passed, 103 subtests**; manifest regenerated to 51 workflows / 54 immutable / 269 monitored |

Sample report lines, from executed CLI runs:

```
FINAL-QA clean.mp4  status=WARN publishable=False critical=0 warnings=3 unverified=5 bound=False   (no manifest hash -> blocked)
FINAL-QA clean.mp4  status=WARN publishable=True  critical=0 warnings=3 unverified=3 bound=True     (hash bound -> allowed)
FINAL-QA black.mp4  status=FAIL publishable=False critical=3  -> "render is 100% black frames; nothing was drawn"
```

## Not claimed

* **Independent ASR did not run here.** `faster-whisper` is not in `requirements-ci.txt` and its model
  weights are outside this sandbox's egress allowlist, so `narration_lexical` reports `UNVERIFIED` on
  every artifact in this session. The gate is wired to `src/narration_phrase_qa.py`'s scorer and will
  use it where the engine exists; it is not demonstrated.
* **No text-overflow or layout-reading detector exists here** — that needs OCR, and no OCR engine is
  installed. The safe-area check is a motion-in-band proxy, labelled as one, and can only WARN.
* **No real produced episode was validated in this session** — the fixtures are synthetic encodes.
  The acceptance criterion "every production video receives an independent validation report" is wired
  (release_gate) but not yet demonstrated against a full-length render; that needs a pipeline run.
* `INTEGRATED` statuses in the animation registry remain unmeasured for the majority of capabilities
  (carried over from Mission 04).

## Still open in Mission 05

1. Run the validator against a **real** longform and news render and publish the report as evidence.
2. ASR in CI: a workflow with `faster-whisper` + a small model to prove `narration_lexical` end to end.
3. `narration_speaker_qa` (speaker drift) and `visual_relevance_qa` (relevance) are built but not yet
   composed into this report; both need their engines present to be more than UNVERIFIED lines.
4. Scene-loop enforcement: the three pipelines still run these checks at package level, not per scene.
5. Duplicate-upload and credential checks read the environment; `core/dedupe.py` needs the job's own
   ledger row threaded in to be a real gate rather than an advisory.
6. Music-vs-voice balance is measured as one integrated loudness figure. True ducking quality needs
   stem-level metering, which nothing here does.
