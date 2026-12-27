# Mission 02 — Unified Professional Production Architecture

Scope: unify Daily News, General Shorts and Documentary production onto one shared
contract so that every pipeline reports the same stages, resumes from the same kind of
checkpoint, and cannot report success that its own record contradicts.

Rules inherited from Mission 01: an item is `VERIFIED` only when a real command was
executed and its output observed. Unit and contract evidence never upgrades an item to
`VERIFIED`; it stays `IMPLEMENTED`/`INTEGRATED` until a production render proves it.

**Baseline:** `cb6a721` on `arena/85f59532-ai-studio-automation` (PR #591 head).
**Verification suite:** 3102 tests, 1384 subtests (see *Evidence* below).

---

## The architectural decision, and why

The target diagram shows one orchestrator above three pipelines. The repository already
contains two orchestrators: `core/pipeline.py` (2,922 lines, what the three production
workflows actually run) and `src/production_v2/pipeline.py` (4,725 lines across 31
modules, tested but reachable from nothing — `grep -rn production_v2 run.py run_daily.py
.github/workflows/` returned no production caller).

Building a v3 or rewriting `core/pipeline.py` would have violated items 16 (preserve
CLI/API/workflow compatibility) and 18 (do not delete a path before its replacement is
verified) and would have left the studio unproven in the middle. Instead the shared
contract was extracted **as its own module that both stacks project onto**, and the one
wrapper all three workflows already share — `scripts/build_with_recovery.py` — now
enforces it.

```
core/pipeline.py  ──Checkpoint──┐
core/news_short_production.py ──StageLedger──┤──> src/production_v2/stages.py
scripts/build_with_recovery.py ──guard───────┘         (15-stage contract)
```

This is why the same commit can honour items 5, 16 and 18 at once: no engine was
duplicated, no entry point changed shape, and nothing was deleted.

## The contract

`src/production_v2/stages.py` defines fifteen canonical stages in order:

`input, research, script, storyboard, narration, visual_plan, assets, motion_graphics,
timeline, editing, mastering, qa, repair, export, publish`

Required per content type: documentary 13, general_short 12, news_short 11. `publish` is
not required for news_short because publication is a separate authorised step, and a
safety spine — `narration, timeline, mastering, qa, export` — is mandatory for every
content type. `timeline` was itself missing from the Shorts path: the subtitle stage was
checkpointed only in the documentary builder, so it is now marked from the caption
artifacts that actually exist (`subs.ass`, `subtitle_translation.json`) — and `mark()`
refuses to store `done` when a declared output is missing or empty, so the ledger cannot
claim a timeline the build never wrote. Legacy `Checkpoint.mark()` names fold onto it (`voice`→`narration`,
`subtitles`→`timeline`, `render`→`export`, `quality`→`qa`, `pictures`→`assets`,
`rights`→`publish`, `visuals`→`visual_plan`); unknown names pass through unchanged,
because telemetry must never be the reason a render fails.

Artifacts: `production_stages.json` (authoritative record) and `production_events.jsonl`
(appended event stream, secrets redacted through `JsonLogger`).

---

## Item status

| # | Item | Status | Evidence / remaining gap |
|---|---|---|---|
| 1 | Audit before structural change | VERIFIED | Measured before editing: 4 legacy stage names vs 7 v2 names vs 15 required; 0 `Checkpoint` uses in `news_short_production.py`; 70 `print()` in `core/pipeline.py`; no production caller of `production_v2`. |
| 2 | Shared orchestrator created/consolidated | PARTIAL | The shared layer is the stage contract plus the recovery wrapper, used by 3/3 pipelines. A single orchestrator *class* still does not own all three; `core/pipeline.py` remains the executor. |
| 3 | Standardized pipeline I/O | PARTIAL | Stage I/O and verdict schema (`production_finalization_v1`) are now common. Per-pipeline manifests (`production_manifest.json` vs the Shorts manifest) still differ in shape. |
| 4 | Shared engines | PARTIAL | Narration, timeline, mastering, QA and rendering engines are shared through `core/*` and now report through one contract. `src/production_v2` engines remain unused by production — the honest blocker for this item. |
| 5 | Config profiles, not duplicated engines | IMPLEMENTED | `content_type` + `STAGES.required_for` make the per-pipeline difference data, not code: one contract, three required-sets. No second stage engine was added. |
| 6 | English/Hindi/Hinglish native in all three | PARTIAL | Shorts now render Hinglish **offline end to end** with Hinglish captions (proved by a real render below). News accepts all three with Hinglish author prompts (`core/news_auto.py:295`, `core/news_shorts_writer.py:295`). Documentary narration accepts all three but burned-in captions stay English unless `DOCUMENTARY_SUBTITLE_POLICY=any` (`core/subtitle_translation.py:84`). |
| 7 | Remove the General Shorts Hinglish restriction | VERIFIED | The restriction was real, and it was two-layered. (a) `shorts_subtitle_language()` raised `ValueError` for any non-English Shorts caption language. (b) `needs_translation()` returned True whenever Devanagari was present, so even with the gate lifted the captions were sent to an LLM to be "translated into" the language they were already written in -- a key-free build could never finish a Hinglish Short. Both are fixed: a caption language matching the spoken language now resolves, and already-Hinglish text (mixed script *or* roman-Hindi) needs no provider. `tests/test_e2e_shorts_render.py` renders a real Hinglish Short with `_ask_gemini` patched to fail the test on any call. |
| 8 | Unified scene schema | PARTIAL | Stage/timeline contracts unified. `Scene`/`VisualSpec` in `src/production_v2/models.py` still lack **quality requirements**, so a scene cannot state its own acceptance bar. |
| 9 | Deterministic config, reproducible execution | IMPLEMENTED | Existing reproducibility manifests retained; the ledger adds ordered stage identity. Not re-proven across machines in this session. |
| 10 | Provider adapters with capability detection | VERIFIED | Pre-existing `core/provider_runtime.py` (capability detection, bounded retry with backoff/jitter, per-provider circuit breakers). No new retry engine was added — items 10/13 were already satisfied on the legacy side. |
| 11 | Checkpointing + resumable production | PARTIAL | Shorts and Documentary checkpoint per stage with digest re-verification (`core/jobs.py`), now projected onto the contract. Daily News records the contract but does not checkpoint/resume — its render is still restart-from-zero. |
| 12 | Structured logging + stage observability | PARTIAL | `production_events.jsonl` gives every pipeline a timestamped, levelled, run-scoped event stream. `core/pipeline.py` still contains 70 `print()` calls that have not been migrated. |
| 13 | Centralized errors, bounded retries, circuit breakers | VERIFIED | `core/provider_runtime.py` + `scripts/build_with_recovery.py` resume/retry policy; exit code 3 is passed through untouched so a gate refusal is never retried into a success. |
| 14 | **Failed stages cannot silently produce success** | **VERIFIED** | See the four independent proofs below. |
| 15 | Resource-aware CPU/GPU/cloud execution | NOT_STARTED | Sandbox is 2 CPUs / 3.8 GiB / no GPU; nothing was claimed here. Requires real heterogeneous runners. |
| 16 | Preserve CLI/API/workflow compatibility | VERIFIED | `run.py`, `run_daily.py` and all three workflow files unchanged. Full suite: 3102 passed, 0 failed. Existing e2e renders pass unmodified. |
| 17 | Integrate into actual production entry points | VERIFIED (contract layer) | All three pipelines now write the shared artifacts from inside their real render functions — proved by rendering, not by calling the ledger directly. |
| 18 | Remove obsolete paths only after replacement verified | HONOURED | Nothing was deleted or deprecated. `checkpoint.json` remains authoritative for `core/run_report.py:320`, which still reads it — the ledger is additive. |

---

## Item 14, four independent proofs

1. **Contract tests (48 passed, 13 subtests)** — `tests/test_production_stage_contract.py`.
   A recorded `failed` stage overturns `finalize(overall_status="success")` even when
   every other stage passed. A required stage with *no* record also blocks a success
   claim. A waiver (`allow_skipped_required`) rescues only a stage explicitly recorded as
   `skipped`: it cannot rescue an absent record, cannot rescue a failure, and waiving
   every required stage still fails a thin ledger.
2. **Real Shorts render (1 passed, 61.65 s)** —
   `tests/test_e2e_shorts_render.py` drives the actual `pipeline.build_shorts` used by
   `make_shorts.yml` and asserts on the files the *pipeline* wrote. Its `narration` entry
   carries `reported_as: "voice"`, and `finalize("success")` correctly answers **failed**,
   because only 4 of 12 required stages are instrumented. That is the honest state, and
   the reason item 14 is verified while completeness stays gated.
3. **Real Daily News render (2 passed, 33.39 s)** —
   `tests/test_e2e_reviewed_news_render.py` renders through `render_review_copy` and
   asserts the verdict is `success` with `missing_stages == []` and `failed_stages == []`,
   and that `research` is `reused` rather than claimed. When `script` was not recorded the
   contract answered `failed` — caught by the test before shipping, which is the guard
   working, not misfiring.
4. **The shared wrapper** — `_guard_success()` runs on all three success paths of
   `scripts/build_with_recovery.py` (initial run, post-resume, post-retry). A recorded
   failure turns exit 0 into exit 1. Missing-required-stage is reported as a notice and
   only blocks under `STUDIO_STAGE_CONTRACT_STRICT=1`; promoting it to a hard block is
   deferred until the builders record the remaining stages, because failing every build
   for absent telemetry would bury the signal instead of creating it. This behaviour is
   pinned by `test_incomplete_telemetry_does_not_break_a_good_build_today`.

Ledger discovery walks up to five directory levels and skips `.`-prefixed and
`__pycache__` directories: Shorts/Documentary write at `<build>/job_<id>/`, Daily News at
`<output>/build/`. A single-level glob left the News record invisible to the wrapper —
every News build would have passed with no contract check at all.

## Two bugs the tests caught before they shipped

* `Checkpoint(ledger=False)` still constructed a ledger, so the documented way to opt out
  of projection did not work. Fixed with an early `return None` in the `ledger` property.
* A News review build could never reach `success`: `finalize` counted a skipped-but-
  required stage as missing, which would have made the wrapper overturn every News run in
  CI for a stage the pipeline legitimately does not own. Resolved by crediting upstream
  work honestly (`reused`, backed by the approved script's source references) rather than
  by relaxing the gate.

---

## Remaining work, in priority order

1. Instrument the unrecorded contract stages in `core/pipeline.py` (`input, research,
   script, storyboard, visual_plan, motion_graphics, editing, mastering`), then promote
   the wrapper's missing-stage notice to a hard block.
2. Item 11: give `core/news_short_production.py` a real `Checkpoint` so News resumes
   instead of restarting.
3. Item 8: add `quality_requirements` to `Scene`/`VisualSpec`, then fold it into the
   `qa` stage record.
4. Items 4/17: reach `src/production_v2` from production, or retire it. Today it is a
   tested component disconnected from the system it was written for.
5. Item 12: migrate `core/pipeline.py`'s 70 `print()` calls onto the event stream.
6. Items 4/6: a real Hinglish and Hindi **documentary** render, and a decision on the
   documentary English-only caption policy. The Shorts path is proven offline; the
   documentary path still routes non-English caption requests through the policy gate.
7. Item 7 follow-up: a Hinglish **live-provider** run in CI. Offline proof here is a
   rendered file plus provider-free captions; glyph coverage of the burned-in
   Devanagari was asserted in the `.ass` source, not read back off the pixels.
8. Item 14 follow-up: add the post-translation check for a Hindi caption target, which
   today is verified for English and Hinglish only (pinned by
   `test_hindi_target_behaviour_is_unchanged`).
7. Item 15: resource-aware execution — unmeasurable in this sandbox; must not be claimed.

## How to run the verification

```bash
export PATH=/tmp/mediabin:$PATH          # ffmpeg and ffprobe
.venv/bin/python -m pytest tests/test_production_stage_contract.py -q
.venv/bin/python -m pytest tests/test_e2e_shorts_render.py \
                          tests/test_e2e_reviewed_news_render.py -q   # real renders
.venv/bin/python -m pytest tests -q                                   # full suite
```

`src/production_v2/stages.py` is a monitored protected file: editing it requires
`scripts/audit/generate_protected_manifest.py` and committing the regenerated manifest in
the same pull request, so the diff states exactly which production behaviour moved.
