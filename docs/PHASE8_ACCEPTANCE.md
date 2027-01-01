# Phase 8 — Real production testing: 24-case acceptance matrix

Executed in three consecutive cycles over identical fixed inputs. Reliability
target: **72 successful production tests** (24 cases × 3 cycles). Cycle gate:
a cycle repeats only when the previous cycle is fully green; any systematic
failure is fixed and the cycle re-run before counting a repetition.

## The matrix

| Suite | IDs | Durations | Languages | Cases |
|---|---|---|---|---|
| General Shorts | `SH-{30,60}-{EN,HI,HG}` | 30 s, 60 s | English, Hindi, Hinglish | 6 |
| Daily News | `NW-{30,60}-{EN,HI,HG}` | 30 s, 60 s | English, Hindi, Hinglish | 6 |
| Documentary | `DC-{5,10,20,30}m-{EN,HI,HG}` | 5, 10, 20, 30 min | English, Hindi, Hinglish | 12 |
| **Total** | | | | **24** |

## Execution paths (all real production machinery)

- **General Shorts** — `.github/workflows/phase8-acceptance.yml` job
  `general-shorts`: fixed reviewed scripts (`scripts/phase8_cases.py`) through
  the unified controller's original-Shorts engine (Edge narration, stock
  acquisition with licence sidecars, claim + relevance reports, shared
  editing-defect gate, review package).
- **Daily News** — same workflow, job `daily-news`: fixed evidence packet +
  script draft through `prepare_news_short_assets` (real stock acquisition)
  and `render_review_copy` (verified production narration session, strict
  phrase QA, licence register), verified by `verify_rendered_media`. English
  narrates via Chatterbox, Hindi/Hinglish via the qualified Edge Indic voice
  — the same routing as the twice-daily production workflow.
- **Documentary** — `make_longform.yml` dispatches with a fixed topic
  ("How ocean tides work: the Moon's gravity and Earth's rotation"),
  `minutes` and `language` per case. Note: make_longform serialises builds
  through its `studio-build-longform` concurrency group, so the twelve
  documentary cases queue back-to-back; cycle wall-time is dominated by them.
  Evidence: run conclusion + the workflow's measured-build-evidence
  annotation (target vs measured duration).

Content fixtures are deterministic and reviewed at authoring time
(`scripts/phase8_cases.py`, word-count calibrated per duration/language);
everything downstream of the inputs — acquisition, rights, narration QA,
rendering, gates — executes for real. Hinglish General Shorts required
extending the original-Shorts voice contract (mode registry, controller
gate, `build_review`, review-render CLI) — the voice layer already delivered
Hinglish; only the contract gates rejected it.

## Acceptance criteria per case

- **Shorts**: controller completes review-held (`REVIEW_REQUIRED`, upload
  DISABLED); `editing_defect_qa.json` PASS; `claim_report.json` +
  `semantic_qa.json` written; measured MP4 duration within ±25% of target.
- **Daily News**: `production_manifest.json` written;
  `verify_rendered_media` reports `narration_evidence_verified` true;
  `editing_defect_qa.json` PASS; measured duration within ±25% of target.
- **Documentary**: make_longform build job succeeds (its internal duration
  and QA gates pass) and the measured-build-evidence annotation shows the
  target duration met.

## Cycle log

| Cycle | SH (6) | NW (6) | DC (12) | Verdict |
|---|---|---|---|---|
| 1 | in progress (attempts 1–5 below) | in progress | in progress (serial queue) | pending |
| 2 | gated on cycle 1 | gated | gated | — |
| 3 | gated on cycle 2 | gated | gated | — |

Run IDs and per-case measured durations are recorded here as cycles complete
(each Shorts/News job annotates `PHASE8_RESULT case=… measured=… verdict=PASS`).

Cycle 1 attempt history (Shorts run / News run; PASS counts are per attempt):

- Attempt 1 @ main (`51942059452`): 0/12 — harness gaps (secrets, log capture).
- Attempt 2 @ `86b52ed` (`51943730077` / `51943732863`): 0/12 — Roman-Hinglish
  fixtures vs Devanagari ASR; missing render-log capture.
- Attempt 3 @ `3bc9ae4` (`51946036639` / `51946039039`): 1/12 (SH-30-EN).
- Attempt 4 @ `252fc3e` (`51949355619` / `51949357889`): 1/12 (SH-30-HI).
- Attempt 5 @ `a2add1b` (`51951698001` / `51951700875`): 5/12, all Shorts —
  SH-30-EN 31.07s, SH-30-HI 28.50s, SH-60-EN 56.13s, SH-60-HI 55.47s,
  SH-60-HG 59.30s. SH-30-HG failed on a deterministic flash-frame clip
  effect; all News cases failed (sanitized-clip sidecar loss at 60s,
  opening still-image freeze at 30s).

Documentary (topic: Hubble Space Telescope; tides topic failed audit 0/15
twice and was replaced). DC-5m-hindi: script-word overshoot refusal
(948 > 792 @144wpm). DC-5m-english: narration phrase QA unresolved=[11, 23]
on the generated script — re-dispatch with a fresh generation. DC-5m-hinglish:
queued. 10/20/30-minute cases follow once the 5-minute trio resolves.

---

## Production acceptance harness (Mission 07)

Phase 8 proved *connectivity* — every component is wired to a real backend and a 30-second MP4 can come out.
Mission 07 asks the harder question: does every pipeline produce **professional** output, repeatedly,
without an operator fixing things in between. That question needs a ledger, not a prose cycle log, because
the claim "three consecutive green cycles" must be **derived** from evidence rather than typed in by the
person who wants it to be true.

`scripts/production_acceptance.py` is that ledger. It owns the 81-case map, the mandatory-evidence
contract, the environment preflight, the cycle derivation and the readiness rule.

### The 81 cases

| Stage | Cases | Where they execute |
| --- | --- | --- |
| 1 — deterministic matrix | 24 × 3 cycles = **72** | `phase8-acceptance.yml` (`general-shorts`, `daily-news`) + `make_longform.yml` (documentary) |
| 2 — live end-to-end | **9** | dispatched runs against real providers with real research inputs |
| — preflight | counted, never passed | recorded per case as the measurement behind a `BLOCKED` verdict |

Stage-1 shape: Daily News 30/60 s, General Shorts 30/60 s and Documentary 5/10/20/30 min, each in
English, Hindi and Hinglish — `2×3 + 2×3 + 4×3 = 24`. `--suite stage1` prints the matrix and the engine
entry point each case exercises.

### Mandatory evidence per case

`commit_sha, configuration, input_script, research_dossier, narration, word_timestamps, storyboard,
visual_asset_manifest, animation_manifest, timeline, rendered_video, independent_qa_report,
repair_history, execution_logs, resource_usage, verdict`.

The recorder collects whatever it can find from the engine's own artifacts (`--build-dir`), writes it to a
bundle, hashes each item, and **downgrades a `PASSED` verdict to `PENDING_MEASUREMENTS` when required
evidence is missing**. A missing measurement is never a pass, and a green job with no MP4 on disk cannot
become an accepted case. `BLOCKED` requires a blocker code *and* evidence — an infrastructure blocker must
cite the measurement that proved it, so it can never become a convenient excuse.

### The readiness rule

`evaluate()` returns `certified_ready` only when every gate holds:

* all 24 matrix cases `PASSED`, with complete evidence, **on one identical production-code digest**, in
  **three consecutive cycles** (72 executions);
* all 9 live end-to-end cases `PASSED` with complete evidence;
* the 45 stage-3 reliability scenarios, 96 stage-4 output inspections and 9 stage-5 publishing cases all
  `PASSED`.

The digest is the hash of files under `core/ src/ scripts/ app/ domains/ plugins/ integrations/
workflows/ requirements*.py|.txt`, so editing the production code **restarts the count** — and only a
docs/test-only change leaves cycles comparable. A non-`PASSED` case does not end a streak; it disqualifies
that cycle.

### Running it

```bash
python scripts/production_acceptance.py preflight --json-out build/acceptance/preflight.json
python scripts/production_acceptance.py verdict --case SH-30-EN --cycle 1 --verdict PASSED \
    --bundle build/phase8/shorts-30-english/acceptance \
    --ledger build/acceptance/ledger-cycle1.jsonl --build-dir build/job_1 --build-dir "$PHASE8_OUT"
python scripts/production_acceptance.py report --ledger build/acceptance/merged.jsonl \
    --preflight build/acceptance/preflight.json --output-dir build/acceptance --annotate
python scripts/production_acceptance.py selfcheck
```

In CI the `acceptance-report` job merges every per-case ledger from the uploaded artifacts and emits the
verdict as annotations, because operators triaging a run can read annotations and artifacts but not
necessarily runner logs.

### Documentary wiring

Twelve of the 24 matrix cases are documentary durations, so `make_longform.yml` records into the same
ledger. It gained one dispatch input, `acceptance_cycle` (bounded choice, default `0`): a scheduled or
ad-hoc build therefore **cannot** advance an acceptance streak, and durations outside the matrix
(15/18/22/25/28 min) are skipped with an `ACCEPTANCE_SKIP` annotation instead of inventing a case id the
matrix does not define.

Two gaps surfaced while wiring it, both now closed for real rather than by relaxing the contract:

* **A documentary build wrote no execution log at all** — its transcript lived only in the transient
  Actions step log, so the mandatory "execution logs" evidence could not exist. The build step now tees
  its output through `scripts/redact_stream.py` (which uses `core.llm.redact`, the repository's existing
  credential-stripping convention) into `output/build.log`.
* **Nothing measured the delivered runtime.** A green documentary job with a 12-second MP4 would have been
  recorded as a pass, because `make_longform.yml` has no inline duration assertion the way the phase8 jobs
  do. `record_case` now enforces the band itself: outside `target ± 25 %` a `PASSED` becomes `FAILED`, and
  a deterministic case with no measured runtime becomes `PENDING_MEASUREMENTS`. When no measurement is
  supplied, the harness derives one by probing the render with `ffprobe` and stores
  `evidence/media_probe.json`. Live cases are exempt, since an outage replay or a resumed checkpoint has no
  single render to measure.

Oversized renders are **bound by hash instead of copied**: a 30-minute MP4 duplicated inside the evidence
bundle would blow the artifact budget, so the bundle records `sha256` + size + path
(`evidence/rendered_video_reference.json`) and the row flags `video_by_reference`. Evidence copies are
likewise capped at 2 MiB, keeping head and tail and writing the omission marker into the copy — a bundle
must never imply it holds a transcript it dropped.

### Independent QA is now produced, not assumed

The first CI cycle on this harness returned four Shorts jobs that passed every phase-8 gate yet recorded as
`PENDING_MEASUREMENTS` with `evidence_missing=timeline,independent_qa_report,repair_history`. That was the
contract working: the original-Shorts engine writes no file called `timeline.json` (it writes
`scenes_timed.json` / `segment_renders.json` / `production_manifest.json`), writes `recovery_report.json`
only when a repair actually ran, and **never ran the independent verifier at all**. So each gap was closed
at its source rather than by loosening the checklist:

* the aliases above now name the artifacts the engines really write;
* both case jobs gained an **Independent QA of the delivered render** step that runs
  `scripts/final_video_qa.py` — which re-measures the MP4 from the file and review package only, never from
  the engine's exit status — and writes `qa_independent/report.json` where the collector looks. The step sits
  *before* the verdict step, because `job.status` feeds the ledger: a QA failure must turn the row `FAILED`,
  not leave a green job that skipped the check.

One correction matters. The first cycle with that step turned **five previously green Shorts jobs red**,
because `scripts/final_video_qa.py` exits non-zero when publication is blocked — and every Stage-1 case is
*deliberately* review-held (`release_eligible=false`), since this mission authorises no public publishing.
Treating the exit code as the pass criterion conflated "may be published" with "is technically sound". The
step now judges the report's own `status` (the measured outcome of re-inspecting the MP4) and records
`publish_allowed=false` as a notice, exactly as designed. A gate that manufactures failures is as misleading
as one that hides them.

Evidence lookup also had to become shallowest-then-newest recursive: the engines write
`production_manifest.json` a directory below the job root, and a non-recursive matcher reported real
artifacts as missing — a harness that invents blockers would eventually be worked around instead of trusted.

A job that passes its own assertions but cannot produce the evidence is exactly the failure mode this
harness was built to refuse, and it did: nothing was counted that had not been measured.

### What the first real cycles measured (SHA 9575ef0, 2026-12-28)

Every row below is an annotation from a completed Actions run, not a local estimate.

| Run | Revision | Result |
| --- | --- | --- |
| 52219765876 | `ee747e9` (main, before this harness) | 10 of 12 case jobs failed. Shorts died in `Isolated renderer exceeded its time budget`; the decisive assertion was unreadable because nothing persisted it |
| 52224627066 | `8c08a9e` | 4 Shorts jobs green; each recorded `verdict=PENDING_MEASUREMENTS evidence_missing=timeline,independent_qa_report,repair_history` |
| 52224783794 | `8c08a9e` | first documentary row: `DC-5m-EN verdict=FAILED` — research stage rejected the dossier (5 complete source records, need 8; 4 publisher domains, need 5) |
| 52230299766 | `2914737` | independent QA step wired but pointed at the wrong directory: `status=FAIL critical=0 unverified=7` — a false alarm this harness created and then fixed |
| 52234187532 | `9575ef0` | Shorts `INDEPENDENT_QA status=FAIL critical=1..3`, `evidence_missing=repair_history`; documentary path unchanged |

Two claims were made here on the strength of CI annotations alone. On the current revision I verified each
against the code and against a real execution, and **one of them was wrong**. Recording that matters more
than the original finding:

**Retracted — "the Shorts MP4 is not hash-bound".** It is bound. `scripts/package_standard_short_review.py`
calls `core.review_contract.build_manifest`, which writes `video.sha256`. Proven by running the real packager
and the real verifier against a real rendered MP4:

```
rendered video: /tmp/.../output/shorts_7.mp4 11854462 bytes
manifest video sha : 08421ad2d88f46b3cc1c9784b6bc2ce028a60202f5530df5902321c9f4e83f3a
actual video sha   : 08421ad2d88f46b3cc1c9784b6bc2ce028a60202f5530df5902321c94f... (equal)
BINDING PRESENT    : True
```

The annotation *"the package records no SHA-256 for the final video"* was produced by my own CI step passing
`--package build/job_7`; the binding lives in `build/job_7/shared_review_package/`. Pointed at the package,
`artifact_binding` disappears from the verifier's unverified gates. A harness that invents production defects
is as harmful as one that hides them, so the step now resolves the package directory explicitly and fails
loudly when no `production_manifest.json` exists anywhere.

**Restated — the Shorts acceptance job never ran the self-recovery loop.** Not "repair produces no clean
report": `src/scene_repair.py` already writes `status: CLEAN` when nothing needed repair. The documentary job
reaches the loop through `scripts/build_with_recovery.py`; the Shorts/News jobs invoked neither, so
`recovery_report.json` could not exist. Fixed by calling the repository's own entry point
(`scripts/scene_repair.py <job dir> --json-out ...`) before independent QA, so repaired bytes are what get
certified and a clean run still leaves explicit evidence.

**Also fixed — the timeline artifact was misnamed in the contract.** `core/pipeline.py` writes
`scene_timing.json` for every Short; my aliases only listed `scenes_timed.json`, which only `scene_repair.py`
writes when a repair runs. So a perfect build reported a missing timeline. `scene_timing.json` is now an
alias, and a guard test asserts every artifact in `scripts/ci/persist_build_evidence.py:ALLOWLIST` is
reachable from the evidence contract — that guard immediately exposed three more unreachables
(`gate.json`, `production_scorecard.json`, `reproducibility_manifest.json`), now mapped, with
`reproducibility_manifest.json` satisfying `configuration` and the gate records collected as a separate
optional `production_gates` item rather than folded into independent QA, because a stage gate the pipeline
ran itself is not an independent verdict on the delivered file.

**One observation kept open.** Repairing that package produced
`repair_scene_timing reported 'applied' without changing any artifact bytes` and the pass ended
`RECOVERY status=BLOCKED ... publishable=False`. The refusal is correct behaviour — the plan claimed 12 s and
the artifact measured 6 s, and silently rewriting the plan to match a render nobody proved right would be
exactly the laundering #597 guards against. But the fixture that produced it used a patched probe, so the
mismatch was synthetic. Whether `repair_scene_timing` can ever close a *real* duration mismatch stays open
until a genuine case shows it.

#### Resolved: the repair could not reach the artifact

Re-checked against the current code rather than left as an observation, and it was a real gap.
`strategy_repair_scene_timing` re-derives boundaries, writes `repair/scenes_timed.json`, updates the
in-memory manifest and reports `APPLIED` with `invalidated=("assembly", "captions", "mix", "technical")` —
**and nothing consumed that invalidation**. No strategy and no loop step ever regenerated the MP4, so a
timing repair could not clear a timing defect: the artifact stayed byte-identical, the next measurement
reported the same defect, and the loop ended `BLOCKED`. That is mission requirement 13 — *"repair changes
must reach the final video"* — enforced by construction instead of asserted.

`src/scene_repair.py` gains `rebuild_artifact()`, called from the loop after any strategy that invalidates a
stage in `RENDER_BOUND_STAGES`:

* it invokes the pipeline's own injected `render_segment` (`scripts/build_with_recovery.py` wraps the
  checkpoint resume, so the rebuild stays partial) — never a re-implementation;
* the rebuilt path is appended to `ctx.replaced`, so `rebind_manifest()` re-binds `production_manifest.json`
  and the new bytes stay hash-bound;
* **byte-identical output is reported as a no-op**, never as success;
* with no renderer injected the report says *"the delivered artifact was not regenerated"* and revalidation —
  not this engine — decides whether the defect cleared, so publishing stays blocked;
* **a strategy that already shipped a replacement through `ctx.install()` does not trigger a rebuild**, or the
  loop would discard its own repair and re-render the whole job. The first version keyed only on
  `invalidated` and `test_wrapper_recovers_a_mis_mastered_build_without_rebuilding_it` failed — that test is
  now the regression guard.

Three regression tests in `tests/test_scene_repair.py`: a timing repair that regenerates the artifact and
changes its bytes; the same repair with no renderer, which must admit the artifact is untouched and stay
unpublishable; and the in-place-repair guard.

**Still open:** whether `repair_scene_timing` clears a *production* duration mismatch has to be shown on real
rendered bytes by a dispatch cycle, not by a fixture with a patched probe.

### Cycle 1 on `a3fe4d9` (run 52243605853) — and a second retraction

Six Shorts cycles ran on the corrected harness. The recovery pass executed in all six (the wiring from this
PR works), and independent QA now measures the binding instead of declaring it unverifiable. The remaining
findings it reported were **not** production defects either — they were a second bug in my own step:

```
ACCEPTANCE_REPAIR status=BLOCKED classified=3 repaired=0 deferred=1 permanent=2 revalidated=True publishable=False
  verification_gap  -> mandatory gate 'artifact_binding' could not be evaluated
  binding_mismatch  -> "the manifest's SHA-256 does not match the file being validated"
  rendering_failure  -> "no segment cache and no renderer was injected" (CLI pass, correctly deferred)
INDEPENDENT_QA status=FAIL critical=4 warnings=11 unverified=4   (SH-60-HI)
   "recorded byte size differs from the file on disk"
   "true peak 0.40 dBTP exceeds the -1.0 dB ceiling"
```

The QA step chose the artifact with `find "$PHASE8_OUT" -name '*.mp4' | sort -rn | head -1` — the **largest
MP4 in the tree**. Packaging renames the delivered video to `video.mp4`, and the case directory keeps the
engine-named copy beside it, so a size race can validate a file the manifest never bound. `build/scratch/probe_bm.py`
reproduced the exact CI ordering (harness manifest → `create_review_package` → flatten-copy → `scene_repair.py`
→ QA) and showed the packaged `video.mp4` and the copied artifact carry the same `08421ad2…` hash: the
mismatch was invented by the path selection, not found in the artifact.

The step now resolves the package first, reads the video name out of `production_manifest.json`, and **aborts
if that file is missing** instead of guessing — certifying an unbound file yields a verdict about nothing.
`tests/test_acceptance_workflow_wiring.py::test_independent_qa_certifies_the_artifact_the_manifest_binds`
pins it for both render jobs. Both step scripts were checked with `bash -n` and the file with a strict YAML
loader that rejects duplicate keys.

**What is genuinely left for Shorts after this correction**, to be confirmed by the next cycle rather than
asserted: the audio findings (`true peak 0.40 dBTP` over the -1.0 dB ceiling, 2 out-of-range samples) are
real measurements of the delivered file and remain the production defect to fix; `rendering_failure` deferred
because the CLI repair pass runs without a rebuild provider — the in-pipeline loop (`scripts/build_with_recovery.py`)
does supply one, so a cycle on the new head will show whether `rebuild_artifact()` closes the loop.

### Cycle 2 on `186609b` (run 52248052545) — the QA fix landed, and exposed a third wrong directory

The manifest-driven artifact selection worked. Every measured Shorts job went from `critical=4` to:

```
INDEPENDENT_QA status=WARN publishable=True critical=0 warnings=4..9 unverified=4
```

No job reported "the manifest's SHA-256 does not match the file being validated" any more — that finding was
produced entirely by the size race, and it disappeared when the artifact started being read out of
`production_manifest.json`. This is the proof that the retraction was correct and not a convenient excuse.

What remained `BLOCKED` was the repair pass itself, for the *same* reason one level up:

```
ACCEPTANCE_REPAIR status=BLOCKED classified=3 repaired=0 deferred=1 permanent=2 revalidated=True
  binding_mismatch  -> production_manifest.json contradicts these bytes
  verification_gap  -> mandatory gate 'artifact_binding' could not be evaluated
  rendering_failure -> no segment cache and no renderer was injected (CLI pass; correctly deferred)
```

Every job logged `ACCEPTANCE_REPAIR target=build/job_1` — including the three 30 s jobs whose package had
just certified at `critical=0`. The step ran `scripts/scene_repair.py "$JOB_DIR"` against the engine scratch
directory, which holds no `production_manifest.json` at all, so the same artifact read as clean through the
package and as uncertifiable through the engine directory. **That is the behaviour being fixed in the commit
this section accompanies — it is not yet visible in run 52248052545.** The step now resolves
`shared_review_package` first and repairs that, falling back to `build/job_*` only when no package exists,
and labels the fallback (`role=engine directory (no review package exists yet)`) so the log never implies
the shipped package was repaired when it was not.

Pinned by `test_the_recovery_pass_repairs_the_package_that_gets_certified`.

Three of six jobs never reached QA at all, and the reason is a real production blocker rather than harness
noise: `run.log tail: {"status": "ERROR", "error": "Isolated renderer exited with code 1"}` for
`SH-60-EN`/`SH-60-HI`/`SH-60-HING` (the known isolated-renderer failure). With no render there is no package,
and the QA step now says so and stops — `::error::no shared review package (production_manifest.json) found
under build/phase8/shorts-60-english or build/`. That is the intended shape of the failure: the strict
resolution added in this PR turns "certify whatever MP4 is lying around" into "refuse to certify an artifact
nobody bound", so a missing render surfaces as a missing render instead of as a phantom binding defect.

**Three defects in this PR were all the same mistake** — pointing a verifier or a repairer at a directory
that is not the delivered package: the QA `--package` path (#599), the QA artifact selection (this PR), and
the repair target (this PR). Each produced findings that looked like production failures. Two of the three
were caught by re-running the repository's own packaging code against a real rendered MP4 rather than by
reading logs, which is why `build/scratch/probe_bm.py` is kept and referenced.

**Still open after cycle 2, and genuinely production:** the audio measurements on the delivered file
(`true peak 0.40 dBTP` against the `-1.0 dB` ceiling, 2 out-of-range samples) and the remaining
`unverified=4` gates. `rebuild_artifact()` was not exercised by this cycle either — the Shorts CLI pass runs
without a rebuild provider, and the in-pipeline loop only invokes it when a defect is classified as a segment
repair, so the timing-repair-to-artifact path still needs a case that triggers it.

### Cycle 3 on `706a689` (run 52251322129) — the repair pass certifies the package

The target fix is confirmed by measurement, not argument. For `SH-60-HI`, whose review package exists:

```
ACCEPTANCE_REPAIR target=build/phase8/shorts-60-hindi/original_shorts_review/shorts_1/shared_review_package role=review package
ACCEPTANCE_REPAIR status=CLEAN classified=0 repaired=0 deferred=0 permanent=0 revalidated=True certified=True publishable=True
INDEPENDENT_QA  status=WARN publishable=True critical=0 warnings=9 unverified=4
```

`binding_mismatch` and *"mandatory gate 'artifact_binding' could not be evaluated"* do not appear at all once
the loop runs against the certified directory. Across cycles 1–3 the same artifact was reported as
uncertifiable only when a step was pointed somewhere else; no Shorts artifact ever had a broken binding.
Jobs whose render never happened keep the labelled fallback (`role=engine directory (no review package
exists yet)`), which is the honest outcome: nothing packaged, nothing repaired, and the log says so.

That closes the Shorts evidence chain for `artifact_binding`, `repair-history` and `timeline`: a real cycle
now produces a clean recovery report **and** an independent QA verdict on the same bytes. What is still open
on production grounds, from these same runs: the audio measurements (`true peak 0.40 dBTP` against the
`-1.0 dB` ceiling, 2 out-of-range samples), `unverified=4` gates per case, the isolated-renderer failure on
the 60 s cases, and `rebuild_artifact()`, which no cycle has yet had a reason to invoke.

### Cycle on `e17da7e` (run 52260135120, `suite=all`) — Shorts certified end to end; News shows real blockers

Derived render budgets removed the timeout: no job reported *"Isolated renderer exceeded its time budget"*
again. `SH-30-EN` became the first case in this mission to satisfy every real signal:

```
ACCEPTANCE_REPAIR target=build/phase8/shorts-30-english/original_shorts_review/shorts_1/shared_review_package role=review package
ACCEPTANCE_REPAIR status=CLEAN classified=0 repaired=0 deferred=0 permanent=0 revalidated=True certified=True publishable=True
INDEPENDENT_QA  status=WARN publishable=True critical=0 warnings=4 unverified=4
PHASE8_RESULT   case=SH-30-EN cycle=1 measured=31.07s verdict=PASS
ACCEPTANCE_CASE id=SH-30-EN verdict=FAILED          <-- contradicts all four lines above
```

The contradiction was mine: the QA step asserted `status == "PASS"`, while `src/final_video_qa.py:16` documents
`WARN` as *"the gate ran and found something that must be seen but is not disqualifying"* and derives
`publish_allowed = not (blocking or hard_unverified)`. The step had installed a second, undocumented gate that
contradicted the one it invoked, and it discarded a passing artifact as a failure. The assertion now enforces
the gate's own predicate — `FAIL`/`UNVERIFIED` fatal, blocking findings fatal, `publish_allowed` mandatory —
and records advisory and unverified gates as an annotation instead of silently promoting them to blockers.
Nothing was relaxed: every condition the gate itself treats as disqualifying is still required, and more
detail reaches the ledger than before.

**Daily News is genuinely blocked, and for production reasons rather than harness ones.** `NW-30-EN` reported
`missing=visual_asset_manifest,independent_qa_report,execution_logs`, `no shared review package`, and its own
asset stage refused to render:

```
final_mp4_rendered: false
editorial_status: draft_assets_require_human_visual_and_rights_review
next_gate: Human must inspect every asset, verify the exact source/licence terms and attribution ...
```

plus a measured editing defect on the stream that did get assembled:
`frozen video segment at 0.00s (duration 1.333333)` — the mission's *Daily News frozen frames* item, now with
`frames_in_stream: 885, sampled_frames: 885, sampling_stride: 1` as evidence. The news pipeline stops at asset
review instead of producing a review-held MP4, so no News case can reach independent QA until that is resolved
— either by licensed providers clearing the rights gate in CI, or by the pipeline rendering the video and
carrying `release_eligible=false` to packaging. The latter is a production change, not a gate weakening:
review-held delivery still cannot publish.

### News chain repair: the packager was reachable only from tests

Run 52260135120 showed the news render *succeeding* (Chatterbox narrated: `1 phrases; 0 reused from cache;
1 synthesized`) and then the job jumping straight to independent QA, so
`scripts/package_daily_news_review.py` never ran and no `shared_review_package` existed. Everything downstream
was an artefact of that gap: `no shared review package`, `ACCEPTANCE_REPAIR skipped`, and
`missing=visual_asset_manifest,independent_qa_report,execution_logs`. Grep confirmed the packager is imported
only by `tests/test_daily_news_review_package.py` and `tests/test_e2e_reviewed_news_render.py` — mission §1's
"available only through tests" category, not a broken component.

The daily-news job now runs the chain that `news-short-review-render.yml` already ships, copied rather than
invented: `scripts/qa_news_short.py` → human-review boundary assertion →
`scripts/package_daily_news_review.py` → `scripts/validate_review_package.py`, strictly before the recovery
pass and independent QA, writing to the directory those steps already search. Two properties are asserted, not
assumed: the QA report must keep `publication_ready=false` / `human_review_required=true` (acceptance can never
produce a publish-ready news run), and a technical `FAIL` stops the case rather than being packaged around.

**Real News defect kept open, unfixed by this change:** `editing_defect_qa` measured
`frozen video segment at 0.00s (duration 1.333333)` over `frames_in_stream: 885, sampling_stride: 1` with
`status: FAIL, production_certified: false`. That is the mission's Daily News frozen-frames item reproducing on
a genuine render, and it is now the next blocker — packaging cannot make a frozen opening acceptable, which is
why the technical QA gate is wired ahead of packaging instead of after it.

#### Corrected diagnosis: the standard news renderer can reproduce the freeze

The earlier mean-luma probe reported a short static run on a noise-graded flat
source, but it did not use the production FFmpeg `freezedetect` gate
(`n=0.003:d=1.2`). Mean-luma variation from grain does not establish motion.
The failed English job (run 52260135120, job 161611716996) calls
`render_review_copy` in `core/news_short_production.py`; the presence of Chatterbox
logs does not establish that the avatar renderer ran.

A controlled real-video fixture with a 1.5-second held leader and subsequent
moving content reproduces the defect through the unmodified production
`_render_media_timeline` at 1080×1920: the actual gate reports a 1.533333-second
opening freeze after encoding and concatenation.

The repair scans black-sanitized approved video, removes frozen footage by
selecting the longest contiguous moving window, and verifies both the trimmed
intermediate and the final portrait segment. The original approved asset and
its provenance sidecar are unchanged, timing remains frame-exact, and the
segment evidence records the chosen window and detected freeze intervals. If
there is no usable moving window or the rendered portrait remains frozen, the
renderer fails with an actionable reviewed-asset replacement error, rather
than hiding the defect using noise or substituting unapproved material. The
existing programme-level editing QA remains unchanged.

Regression tests exercise the real encoder and gate on a held leader, an
entirely frozen clip, and an ordinary moving clip. These establish the
controlled reproduction and repair, not successful live news acceptance; the
original CI case and full multilingual acceptance matrix still need reruns.

PR #604's initial CI exposed two older reviewed-news integration fixtures
that looped 0.8-second solid-colour videos over a longer final narration tail.
The new segment gate correctly rejected the resulting freeze, even though
the individual source was shorter than the gate's minimum duration. Both
fixtures now contain a moving geometric marker on the same dominant colour,
preserving their timing, cut-colour, provenance and narration assertions.
A separate regression explicitly checks that short static footage still
fails when looping extends it beyond the freeze tolerance; no detector
threshold or production check is relaxed.

The subsequent PR #604 workflow attempt 52344172485 passed its full
unittest discovery (2,937 tests, six skipped) and syntax check, but the
20-minute job cap cancelled the live provider discovery step after about
four minutes. The internal footage-validation job now reserves explicit
22-minute full-suite and 15-minute live-search budgets inside a 45-minute
job, with completed provider counts/statuses printed immediately. No
provider acceptance threshold, credential requirement, or test is removed.
This addresses the observed budget collision, not proof of live provider
availability; the fresh workflow still has to complete.

### Preflight reality check (operator sandbox)
`scripts/production_acceptance.py preflight` on a sandbox on 2026-12-26 reported **all seven provider
hosts unreachable and all eight credential variables absent**, so the honest count of Stage-1/2 cases
executable there is **0 of 81** — recorded as `BLOCKED` with `egress_blocked`, never as a pass. Those 81
cases therefore execute in GitHub Actions, which holds the credentials. `selfcheck` proves the five ways
this harness refuses to be short-cut (typed streaks, evidence-less passes, uncounted cases, blocked-as-pass,
streaks surviving a production change).
