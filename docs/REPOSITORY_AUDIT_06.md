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
| Defect taxonomy | **20 classes** covering all 16 required families, each carrying *family, originating stage, recoverable flag, strategy, root cause*. 15 recoverable, 5 deliberately permanent (`publishing_failure`, `tool_unavailable`, `unclassified_critical`, and — added after merge — `verification_gap`, `binding_mismatch`). |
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
| 1 | Structured defect taxonomy | `DEFECT_CLASSES`, 20 rows | `test_required_defect_class_exists_and_is_routable` ×16 |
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
| 16 | Fault-injection tests | `tests/test_scene_repair.py`, `tests/test_recovery_loop_contract.py` | 108 artifact cases from 83 functions on real FFmpeg encodes, plus 17 cheap contract cases that hold the documented loop in place |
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
| `scripts/scene_repair.py --taxonomy` | 20 classes with stage/recoverable/strategy/root cause + the stage graph |
| `generate_protected_manifest.py` | 51 workflows, 54 immutable files, **273 monitored files** (was 269) |

Real FFmpeg was used for every artifact claim: mis-mastered encodes are genuinely re-normalised and
genuinely re-measured by `src/final_video_qa.validate()`; segment files are genuinely rendered and
compared by SHA-256; the truncated container is genuinely a half-written MP4.

A gap carried in from Mission 05 was closed while regenerating the manifest: `src/final_video_qa.py` —
the module that issues the publish verdict — matched no monitoring pattern, so editing it would not have
been flagged. `src/final_video_qa.py`, `src/scene_repair.py` and `src/render_capacity.py` are now
monitored, and the generator comment records why.

## Post-merge: four holes in the shipped engine

Mission 06 merged as `5f186f25` (PR #596). Re-reading the shipped loop against its own contract — the
`Independent revalidation → Final acceptance` edge, not the tests — found four defects, each of which made
the word **"clean"** mean less than this mission claims it does. All four are fixed here; the numbers below
are measured on this branch, not on `main`.

### 1. "clean" had been defined as *nothing measurable failed*

`classify()` consumed only `validate()["blocking_failures"]`. Mission 05's gate returns a second list,
`publish_blocking_unverified` — the mandatory gates that **could not run** — and its own verdict for that
case is `publish_allowed: False`. Nothing in the recovery engine read it, so a missing measurement was
silently promoted to a pass.

Reproduced on a real encode (`640x360`, clean container) with no manifest:

```
final_video_qa.validate()  -> blocking_failures: []          publish_blocking_unverified: ['artifact_binding']
                          -> publish_allowed:  False
scene_repair.repair_package() -> status: "CLEAN"             publish_allowed: True      # a lie
```

The video was never measured by the binding gate, yet the recovery report licensed publishing it. Fixed by
a fifth permanent class `verification_gap` (permanent *by construction*: no strategy, because no amount of
re-encoding makes a gate run), `qa_certified` as a report key distinct from `repaired`,
`policy.unverified_mandatory_gate_blocks_publish`, and `gate`/`gates` on every blocker row so the reader can
see which measurement is missing. Same package now: `status=BLOCKED`, `publish_allowed=False`,
`qa_certified=False`, blocker `class=verification_gap gate=artifact_binding`,
`attempted_repair="(none: no automated repair exists)"`.

### 2. Final acceptance only re-checked the defects it already knew about

The per-defect loop revalidated for *its own class*, so a repair that traded one defect for another passed.
Separately, an in-place repair leaves stale paperwork: `production_manifest.json` still records the SHA-256
of the superseded bytes, so the binding gate correctly refuses to certify a **genuinely repaired** artifact.
The engine therefore could not certify its own successes.

Fixed with `rebind_manifest()` (bookkeeping only: it runs when and only when this pass replaced the artifact,
it backs the superseded manifest up to `repair/backup/…pre-repair`, and it writes `repair/manifest_rebind.json`)
plus a post-repair re-classification pass: final acceptance now re-measures, classifies **whatever it finds**,
appends newly-found defects as blockers, and records them under `post_repair_findings`. `qa_certified` and
`publish_allowed` are derived from the *last* measurement of the shipped bytes, not the first.

Proved in both directions: a real 1080x1920 mis-mastered short repairs to
`status=REPAIRED publish_allowed=True qa_certified=True`, `post []`, and `final_video_qa.validate()` run
independently on those bytes agrees (`publish_allowed=True`, `hash_matches_manifest=True`); and a repair that
clears loudness while destroying the audio stream ends `publish_allowed=False` with
`remaining_blockers[0].class == "rendering_failure"`.

### 3. My own anti-laundering guard was a tautology

`rebind_manifest` refuses when "the recorded hash does not describe the pre-repair artifact" — but
`repair_package` called it as `before_sha=pre_binding or before_hashes["video"]`, and `pre_binding` **is the
hash the manifest claims**. So the guard compared the paperwork against itself: on a package whose manifest
recorded `ffff…` while the artifact measured `7a33c852…`, the re-bind "succeeded" and wrote `24ef9987…`,
turning a false claim into a matching one. Publishing stayed blocked (defect 4 below existed by then), but
the report claimed `qa_certified: True` — which is precisely the outcome this mission must never produce.

The guard now compares against the **measured** pre-repair hash and refuses outright when no pre-repair
measurement exists. Test evidence: `quietskew2` (clean video, manifest that lied before the pass started)
repairs the audio, refuses the re-bind with `"the recorded hash did not describe the pre-repair artifact"`,
and leaves the false claim on disk where a human can see it: `status=BLOCKED`, exit 1,
`manifest_rebind.skipped` set, `publish_allowed=False`, `qa_certified=False`.

### 4. A contradicted binding was being filed as "we do not understand this"

The same real package produced `unclassified_critical` for *"the manifest's SHA-256 does not match the file
being validated"* — a condition this engine understands perfectly and reports on explicitly. Open item 4
below calls every such occurrence a taxonomy hole; this was one. Added permanent class `binding_mismatch`
(no strategy, on purpose), and routed the *other* meaning of the same gate the other way: `artifact_binding`
"final video cannot be read" is a damaged artifact, so it maps to `rendering_failure`, where re-rendering can
actually help. One gate, two opposite root causes, two honest classes.

### 5. The loop guard checked filenames, not bytes (and always fired)

Two defects in the same five lines. The no-op check compared `set(ctx.changed)` — the *paths* a strategy had
touched — so a repair that rewrote a file with genuinely new bytes was judged "no progress" and a legitimate
second attempt was refused; `state_signature()` now hashes each touched path **with its content**. And the
in-pass loop guard added the current state to `states_seen` *before* testing membership, so
`state in states_seen` was always true and every retryable defect stopped after attempt 1. `test_retry_limit_is_enforced`
caught that: it expects the limit (3), and got 1.

### Taxonomy, after

```
classes: 20   recoverable: 15   permanent: 5
  permanent ids: verification_gap, binding_mismatch, unclassified_critical, tool_unavailable, publishing_failure
strategies: 12   qa matchers: 20   error matchers: 16   stages: 10   families: 10
```

### Verification, after

| Check | Result |
| --- | --- |
| `pytest tests/test_scene_repair.py -q` | **108 passed in 98.74 s** (was 93; +15 cases, 0 removed) |
| Protected-manifest drift guard | regenerated, 51 workflows / 54 immutable / 273 monitored; **12 passed, 71 subtests** |
| CLI on a clean sealed package | `CLEAN publishable=True`, exit 0 |
| CLI on a mis-mastered package | `REPAIRED publishable=True`, manifest re-bound, exit 0; independent `validate()` agrees |
| CLI on a package with a lying manifest | `BLOCKED publishable=False`, exit 1, re-bind refused, false claim preserved |
| CLI `--dry-run` on a defective package | `PLANNED publishable=False`, artifact SHA-256 unchanged (`7a33c85241d8` before and after) |
| CLI on a truncated encode | `BLOCKED`, exit 1, `rendering_failure` deferred + `verification_gap` + `binding_mismatch`, no re-bind attempted |

## Post-merge, part two: the loop became an enforced contract

The four fixes above came from reading the shipped code against the recovery loop as it is drawn in the
mission brief. That picture is now in the repository (`docs/SYSTEM_ARCHITECTURE.md`, *Production
self-recovery loop*), one node per stage of the loop, each labelled with the module and symbol that
implements it — and a picture cannot hold anything in place, so `tests/test_recovery_loop_contract.py`
(17 cases, 0.3 s, deliberately FFmpeg-free so it runs in every job) holds it there.

What the contract test actually catches, each one verified by breaking it on purpose:

| Drift injected | Result |
| --- | --- |
| `src/scene_repair.assert_publish_once` renamed in the diagram | **caught** — `… does not resolve (missing 'publish_once_v2')` |
| `A → F` edge relabelled from *"unresolved or unmeasured critical defect"* to *"anything else"* | **caught** — the edge text *is* the rule, not decoration |
| `A → U` edge relabelled to *"looks shippable"* (dropping `publish_allowed` / `qa_certified`) | **caught** — acceptance may reach a publish only through both words |
| an edge deleted (`F → K`, the checkpoint-resume return path) | **caught** — the required transition set |
| a deferral reported as a pass, an unmeasured gate reported as clean | **caught** by behaviour, not by grep |

It also pinned two things about the code that were worth saying out loud:

* **`qa_certified` had one more way to overstate.** It was derived purely from the last QA payload, so a
  pass holding a *deferred* critical finding could report `status=BLOCKED, qa_certified=True` when that last
  payload happened to be empty — the same category of confusion as hole 1 above, arriving from the opposite
  direction. Certification now also requires that this pass is holding nothing unresolved, so
  `BLOCKED`/`qa_certified=True` is no longer a legal combination.
* **`publishing_failure` is permanent and still names `retry_publish`.** That is intentional — a blocked
  release is an answer from the gate, and the retry is a path a human authorises. The invariant is not
  "permanent classes have no strategy" but "the engine never runs one automatically", and
  `test_a_permanent_class_is_refused_before_any_repair_runs` pins that behaviourally (`outcome=refused`,
  `attempts=0`, no attempt budget consumed).

Verification for this part: `pytest tests/test_recovery_loop_contract.py tests/test_scene_repair.py -q` →
**125 passed in 105.02 s**; the contract file alone runs in 0.28–0.35 s.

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
* **The post-merge fixes were exercised on synthetic job-shaped packages, not on the three pipelines.**
  Each demo package is a real 1080x1920 encode with a real `shared_review_package`, a real sealed manifest
  and real `final_video_qa` verdicts, and the CLI ran the same code path CI runs — but nothing here repaired
  a video that `make_longform.yml`, `make_shorts.yml` or `daily-news-auto-short.yml` produced end to end.
* **Re-binding is proven only against a manifest whose binding this pass made stale.** The engine never
  "repairs" a binding it did not break; whether a `binding_mismatch` on a real job means bad paperwork or a
  bad artifact is a judgement this module deliberately refuses to make.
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
4. **`unclassified_critical` is a growth signal, not a solution.** Twenty QA finding shapes and sixteen
   build-error signatures map today; anything else blocks publishing and waits for a human — correct, but
   every occurrence is a taxonomy hole worth closing. Two of them were closed this way after merge
   (`verification_gap`, `binding_mismatch`), which is the intended feedback loop, not a fix.
5. **Resource rescheduling is advisory until the renderer reads it.** `ctx.plan` and
   `repair/reschedule.json` record the new tier; the build steps must consume them.
