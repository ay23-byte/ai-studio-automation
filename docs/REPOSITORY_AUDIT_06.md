# Mission 06 — Automatic Scene Repair and Production Self-Recovery

Same rules as Missions 01–05: nothing is claimed as executed unless a command ran and its output was
read; a check that could not run must not report success; no threshold is moved to obtain green; and a
recovery is only real if the artifact that gets published changed, not if a log line says so.

**Baseline:** `main` at `90ede33d` (Mission 05, PR #595, merged). Branch
`arena/85f59532-ai-studio-automation` from `bd5a6444`.

## Measured baseline, before any edit

Recovery was not absent from this repository — it was *job-level*. Reading each module rather than
trusting its name:

| Module | Granularity | What it actually does |
|---|---|---|
| `core/recovery.py` (284 L) | whole **job** | `classify_error` (exception-class → retryable), `can_resume`, `rebuild_guard`, `resume`, `finalise`, `write_failure_report`. `BUILD_RECOVERY_ATTEMPTS` default **1**. |
| `scripts/build_with_recovery.py` (266 L) | whole **job** | The wrapper all three production workflows already use. Exit 3 passes through; a failed job is resumed once; a pre-job failure re-runs the command once. `_guard_success` refuses a success the stage ledger contradicts. |
| `core/editor_longform.py::_cached_seg` | per **segment** | `lseg{i}.mp4` + `lseg{i}.key` sidecar (schema 2: source identity, settings, grade, W/H, encoding, renderer/motion/parallax/ffmpeg SHA-256). A matching key means the segment is reused, byte-identical. |
| `core/claim_repair.py` | per **claim** | Bounded one-pass claim repair with an audit trail. |
| `src/narration_phrase_repair.py` | per **phrase** | Opt-in TTS re-synthesis of selected phrases. |
| `src/code_video_sync_repair.py` / `code_video_recovery.py` | per **timing bundle** | Audio-bound re-timing; raises `FileExistsError` rather than overwriting. |
| `core/documentary_source_repair.py` | per **source** | Source-evidence re-fetch. |
| `core/repair_history.py` | job | `record_repair(build_dir)` appends a history entry. |
| `src/render_capacity.py` | host | `quality_plan()` → tier/workers/preset/`qa_scan_frames`; any scale change is gated behind `STUDIO_ALLOW_QUALITY_SCALING`. |
| `core/documentary_stage_gates.py` | stage | Six-stage machine-readable contract with required artifacts per stage. |

### The gap that justified this mission

Ask the baseline a simple question: *the render finished, but scene 7 has no visuals and the mix is
15 dB off target — what happens?*

Nothing. `build_with_recovery.py` looks at the **exit code**. The pipeline reached zero, so the wrapper
returns `_guard_success(0, …)`, and the artifact goes to the release gate, which (post Mission 05) can
now *detect* the defect — and blocks. Detection had been fixed; recovery had not. The only remedy the
system had was a full job rebuild (`recovery.resume`), which re-runs research, re-synthesises every
phrase, and re-renders every segment to fix one scene. Two of the mission's seventeen requirements —
*targeted* repair and *no unnecessary full-video regeneration* — had no implementation at all, and the
other fifteen (defect taxonomy, root cause, dependency invalidation, retry bounds, loop prevention,
resumability, duplicate suppression, structured reports, recoverable-vs-permanent, publish blocking,
fault injection) had no home.

There was also a quieter hazard. Mission 05 shipped `blocking_failures` — a machine-readable list of
critical findings — and **nothing consumed it for repair**. The findings ended their life as a red X.

## Shipped

**`src/scene_repair.py`** (≈1,590 lines) — the repair engine: classify → root-cause → targeted repair →
dependency-aware invalidation → partial regeneration → independent revalidation → acceptance or explicit
failure.

| Piece | Content |
|---|---|
| Stage graph | 10 stages (`research → script → narration/visuals → animation → captions → assembly → mix → technical → publish`) with `DEPENDS_ON` and a transitive `downstream()`. Re-doing `script` invalidates 8 stages; re-doing `mix` invalidates only `technical, publish`. |
| Defect taxonomy | **18 classes** covering all 16 required families, each carrying *family, originating stage, recoverable flag, strategy, root cause*. 15 recoverable, 3 deliberately permanent (`publishing_failure`, `tool_unavailable`, `unclassified_critical`). |
| Classification | 18 gate+message matchers bound to the vocabulary Mission 05's QA actually emits, plus 16 error-text matchers for the failure path where no artifact exists. Deduplicated by (class, scene) — see below. |
| Strategies | 12 targeted repairs: `renorm_mix`, `repair_subtitle_timing`, `repair_scene_timing`, `replace_visual_asset`, `rerender_scenes`, `regenerate_narration_phrase`, `rewrite_script_segment`, `repair_claims`, `regenerate_animation`, `provider_fallback`, `reschedule_resource`, `retry_publish`. |
| Loop guard | `fingerprint(class, scene, strategy, artifact SHA-256)` + "no new artifact state" + NOOP detection, **persisted across passes** via `recovery_report.json`, so a restarting CI job does not get a fresh budget forever. |
| Idempotency | `repair/ledger.json`: `claim_repair`/`release_repair` (one pass per defect, stale claims expire after 30 min) and `assert_publish_once` keyed on the artifact's SHA-256 (one publish per artifact, checked before upload, recorded only after it succeeds). |
| Checkpoints | `Checkpoint` (per-unit, hash-bound, corrupt checkpoint ignored) and `resume_chapter_render()`; `stage_checkpoint()` seals each production stage against the existing six-stage contract and names the resume point. |
| Entry points | `repair_package()` (explicit inputs) and `recover_build()` (a job directory in, a verdict out — the one call pipelines and operators make). |

**`scripts/scene_repair.py`** (141 lines) — operator CLI. Exit `0` clean/repaired, `1` defects survived,
`2` the tool could not run. `--dry-run`, `--error`, `--checkpoint`, `--taxonomy`, `--json-out`,
`::error::` annotations.

**Integration into the real production paths.** All three workflows already funnel their build command
through `scripts/build_with_recovery.py` (`make_longform.yml:394`, `make_shorts.yml:256-257`,
`daily-news-auto-short.yml:163`). That wrapper is now the convergence point — no workflow file was
edited, so the protected boundary held:

* every "the build command returned" path routes through `_finished()` → independent QA → scene repair;
  a build whose artifact still carries an unresolved critical defect **exits non-zero** instead of green;
* on a failed job the repair loop runs **before** `recovery.resume()`, so a defective scene is
  re-encoded rather than the whole video rebuilt; when repair clears every defect, `resume` is never
  called (asserted in tests);
* segment rebuilding is delegated to a `render_segment` provider that calls the pipeline's *own* builder.
  The engine decides **what to invalidate**; the pipeline keeps the only implementation of **how to
  render**. Reimplementing `_cached_seg`'s key format here would have been a drift hazard — a key that
  mismatches silently re-renders everything, and a key that matches wrongly ships a stale scene;
* `_publish()` refuses when unresolved defects remain and refuses the *same bytes* twice.

## Defects my own tests caught (the useful part)

Nine of them, each found by running something rather than reading it. All of them were in code that
imported cleanly.

1. **A deferred critical defect left `publish_allowed: True`.** The worst one. `unresolved` was
   `{"open", "permanent"}`, so a critical finding the engine could not act on (no model provider, say)
   was counted neither as repaired nor as blocking. On a real package the independent QA had just
   reported critical visual repetition, it was deferred, and the report said publishable. Fixed:
   `unresolved = [d for d in defects if d.status != "repaired"]`. Publishing now requires proof, not
   absence of bad news.
2. **`REPLAYED` was used but never defined.** Two recovery paths (held claim, loop guard) would have
   raised `NameError` the first time they were needed. Import succeeded; CI would have been green until
   the day a duplicate pass happened. Found by an AST pass over the module checking every uppercase name
   used against every name assigned.
3. **`transient` was passed to `RepairOutcome` and read back, but the dataclass had no such field** —
   `TypeError` inside the ffmpeg-failure path, i.e. the retry-on-transient logic could never have run.
4. **The matcher `r"srt|ass|subtitle|captions"` matched "a**ss**et" and "**Ass**ertionError".** Two
   unrelated failures were classified as subtitle errors and sent to the caption repair. Found by the
   parametrised build-error test; fixed with `\b` guards, which is now documented in the table.
5. **`install()` would have moved a WAV onto the video path.** The loudness repair derives its target
   from the artifact's extension; the first version's condition let a standalone mix file claim
   `ctx.video`, which would have replaced an MP4 with a WAV. Rewritten as an explicit container-suffix
   rule with a comment saying why.
6. **The loop guard read `recovery_report.json` through a constant the writer never used.** The report
   was written to a literal filename while history was read via `REPORT_NAME`; the two drifted, so
   cross-pass attempt counting — the thing that stops a restarting CI job looping forever — was dead.
   One constant now, used at both sites.
7. **The mastering repair wrote a sidecar nobody shipped.** `renorm_mix` produced `repair/narration_mix.wav`
   and left the deliverable untouched, so revalidation correctly still failed. A repair that does not
   reach the published file is not a repair; the strategy now rebuilds the audio *into* the container with
   `-c:v copy` and installs it with the superseded bytes preserved under `repair/backup/`.
8. **`resume_chapter_render` never created its output directory**, so a first run reported every chapter
   `failed` — the opposite of resumable. It also trusted a renderer's return value as a path when
   `write_bytes()` returns a byte count; it now falls back to the target it handed the renderer and
   refuses to mark a unit done on anything it cannot read.
9. **The wrapper called `max_attempts()` without importing it.** The note in CI would have read
   *"Scene repair raised NameError: name 'max_attempts' is not defined"* and recovery would have
   silently done nothing forever. Caught by the wrapper-level integration test, which then asserts
   `resume` is never called when repair succeeds — the first run of that test is what exposed it.

Two smaller honesty fixes came out of the same pass: `assert_publish_once` no longer records a publish
before the upload happens (a failed upload would have wedged the job against a publish that never
occurred), and a dry run reports `PLANNED` instead of claiming "no new artifact state; refusing to repeat
the same repair" for a mode that deliberately writes nothing.

## Requirement coverage

| # | Requirement | Where | Evidence |
|---|---|---|---|
| 1 | Structured defect taxonomy | `DEFECT_CLASSES`, 18 rows | `test_required_defect_class_exists_and_is_routable` ×16 |
| 2 | Targeted repair strategies | `STRATEGIES`, 12 | `test_strategies_cover_every_required_repair_action` |
| 3 | Dependency-aware invalidation | `DEPENDS_ON`, `downstream()`, `invalidated` on every outcome | `test_stage_graph_is_dependency_aware` |
| 4 | Preserve unaffected scenes/assets | `strategy_rerender_scenes` deletes one key; `replace_visual_asset` edits one scene | `test_only_the_defective_segment_cache_is_invalidated` asserts siblings by SHA-256 |
| 5 | Bounded retries | `max_attempts()`, `budget` | `test_retry_limit_is_enforced`, `test_attempts_default_and_clamp` |
| 6 | Prevent infinite loops | fingerprint + state guard + persisted history + claim ledger | `test_history_carries_across_passes…`, `test_a_held_claim_makes_the_second_pass_report_a_replay` |
| 7 | Checkpoint-based recovery | `Checkpoint`, `stage_checkpoint()` | `test_stage_checkpoint_names_the_resume_point`, `test_checkpoint_*` |
| 8 | Resumable chapter render | `resume_chapter_render()` | `test_interrupted_chapter_render_resumes_without_repeating_finished_work` |
| 9 | Provider fallback | `strategy_provider_fallback` over a caller-supplied authorised chain | `test_provider_fallback_*` |
| 10 | Resource-aware scheduling | `strategy_reschedule_resource` via `render_capacity.quality_plan()` | `test_reschedule_never_touches_delivery_geometry` |
| 11 | No duplicate jobs/publishes | `repair/ledger.json` | `test_duplicate_repair_job_is_refused`, `test_wrapper_refuses_to_publish_a_repaired_artifact_twice` |
| 12 | Structured failure report | `remaining_blockers` with classification, root cause, scene, attempted repair, retry count, revalidation result, next action | `test_permanent_failure_report_is_actionable` |
| 13 | Recoverable vs permanent | `recoverable` flag; unmatched findings escalate, never vanish | `test_unclassified_critical_finding_is_reported_not_dropped` |
| 14 | No lower-quality substitution | geometry copied with `-c:v copy`; scaling gated by the caller's plan | `test_mastering_defect_is_repaired_in_place_and_revalidated`, `test_reschedule_refuses_to_scale_without_authorisation` |
| 15 | Never publish with critical defects | `publish_allowed` requires zero unresolved **and** revalidation | `test_publish_is_blocked_while_any_critical_defect_remains` |
| 16 | Fault-injection tests | `tests/test_scene_repair.py` | 93 collected cases from 68 functions, 52 s |
| 17 | Integrate into all three workflows | `scripts/build_with_recovery.py` | `test_wrapper_exposes_the_recovery_hook_for_all_three_pipelines`, `test_wrapper_recovers_a_mis_mastered_build_without_rebuilding_it` |

## Verification executed

| Command | Result |
|---|---|
| `pytest tests/test_scene_repair.py` | **93 passed** (68 functions + parametrised taxonomies) in 52.22 s |
| 16-suite recovery/repair/contract sweep | **359 passed, 556 subtests** in 68.19 s |
| `test_final_video_qa test_visual_content_qa test_documentary_segment_integrity test_cinematic_ffmpeg_render` | **86 passed** in 85.23 s |
| `test_final_video_qa test_publish_safety test_local_review` (Mission 05 regression) | **120 passed, 2 subtests** in 202.97 s |
| manifest + boundary + workflow reliability | **69 passed, 581 subtests**; **16 passed, 103 subtests** |
| `scripts/scene_repair.py /tmp/rdemo/good --quiet` | `RECOVERY status=CLEAN … publishable=True revalidated=True` → **EXIT 0** |
| `scripts/scene_repair.py /tmp/rdemo/quiet` | `audio_mastering repaired gate=audio_mix attempts=1`, `replaced: final.mp4 <- final.mp4 (audio_mix)`, `status=REPAIRED publishable=True` → **EXIT 0** |
| `scripts/scene_repair.py /tmp/rdemo/broken` (truncated container) | `rendering_failure deferred`, `::error:: … needs a render_segment callable`, `status=BLOCKED publishable=False` → **EXIT 1** |
| `scripts/scene_repair.py <dir> --dry-run` | `status=PLANNED publishable=False` → EXIT 0, artifact SHA unchanged (asserted in tests) |
| `scripts/scene_repair.py <dir> --error "MemoryError: cannot allocate buffer"` (no build at all) | `resource_exhaustion deferred`, `publishable=False` → **EXIT 1** |
| `scripts/scene_repair.py --taxonomy` | 18 classes with stage/recoverable/strategy/root cause + the stage graph |
| `generate_protected_manifest.py` | 51 workflows, 54 immutable files, **273 monitored files** (was 269) |

Real FFmpeg was used for every artifact claim: mis-mastered encodes are genuinely re-normalised and
genuinely re-measured by `src/final_video_qa.validate()`; segment files are genuinely rendered and
compared by SHA-256; the truncated container is genuinely a half-written MP4.

A gap carried in from Mission 05 was closed while regenerating the manifest: `src/final_video_qa.py` —
the module that issues the publish verdict — matched no monitoring pattern, so editing it would not have
been flagged. `src/final_video_qa.py`, `src/scene_repair.py` and `src/render_capacity.py` are now
monitored, and the generator comment records why.

## Not claimed

* **No production build was run end-to-end.** All three workflows require provider credentials and
  network egress this sandbox does not have. The integration is demonstrated by driving the real
  wrapper (`bwr.main`) with a real defective artifact through stubbed DB/recovery seams, and by reading
  the three workflow call sites. The wrapper's own behaviour on a real job is the part not executed here.
* **No narration is re-synthesised in these tests.** There is no TTS provider in this environment, so
  `regenerate_narration_phrase` returns `UNAVAILABLE` and the defect is *deferred* — which blocks
  publishing. That is the designed behaviour and it is what the test asserts; it is not proof that a real
  phrase repair works, and the mission does not get to claim that from a stub.
* **Animation engines are not installed here** (Manim/Blender are CI-only), so `regenerate_animation` is
  exercised through its unavailable-provider path only.
* **Claim repair delegates to `core.claim_repair`** and inherits its bounds (one pass, `deficit`); this
  mission adds routing and reporting, not a new fact-checker.
* **Speaker consistency and pronunciation** are classified and routed, but the underlying evidence still
  comes from Mission 05's lexical/speaker proxies. A pronunciation defect cannot be judged by this engine;
  the taxonomy says so in its `note`.
* **`stage_checkpoint` measures presence and hash, not content.** A stage whose artifact exists and
  matches its recorded hash is "complete"; whether that artifact is *correct* is the six-stage contract's
  job, which this module does not duplicate.
* **Resumable chapter rendering is provided and tested, but the current documentary editor renders in a
  single pass.** Its real resume substrate is the hash-verified segment cache (`lseg{i}`), not per-chapter
  files. `resume_chapter_render` is the API for builds that do emit chapter files; claiming the longform
  pipeline writes chapter-per-file today would be false.

## Still open

1. **A scene re-render needs the pipeline's renderer.** Without a `render_segment` provider the segment
   strategy invalidates the cache and defers; the wrapper's failure path then still re-runs the job
   (partial rebuild, since only the invalidated key misses). A `render_segment` that calls
   `editor_longform.render()` directly — skipping research, voice and visuals — would make the
   documentary rebuild truly scene-scoped instead of stage-scoped.
2. **`src/visual_content_qa.py` is still outside the monitored set**, for the same reason
   `final_video_qa.py` was. It gates releases and should be added.
3. **Caption repair produces an SRT, not burned-in ASS.** The pipelines burn subtitles, so a caption
   timing fix also needs the assembly step; the strategy invalidates `assembly` to say so, but nothing
   yet regenerates the ASS file.
4. **`unclassified_critical` is a growth signal, not a solution.** Fifteen QA finding shapes map today;
   anything else blocks publishing and waits for a human — correct, but every occurrence is a taxonomy
   hole worth closing.
5. **Resource rescheduling is advisory until the renderer reads it.** `ctx.plan` and
   `repair/reschedule.json` record the new tier; the build steps must consume them.
