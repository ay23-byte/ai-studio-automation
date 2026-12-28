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

Two findings survive on the current revision and are production work, not harness work:

1. **The delivered MP4 is not hash-bound in the Shorts package.** The verifier reports
   *"unverified mandatory gate: the package records no SHA-256 for the final video, so no report can be
   proven to describe this file"* even when pointed at the engine's job directory. Until
   `production_manifest.json` records the render's digest, no independent QA report can be attached to the
   file it certifies — the same binding `core/documentary_release_qa.py` already enforces for documentaries.
2. **No repair history exists for a clean Shorts run.** `recovery_report.json`, `scenes_timed.json` and
   `segment_renders.json` are written only by `src/scene_repair.py`, i.e. only when a repair fires. A case
   that needed no repair therefore has no timeline and no repair history, so it cannot satisfy the evidence
   contract even when it is perfect. The engine must always emit both (with an explicit "no repairs were
   required" outcome); recording them as `PENDING` forever would train people to ignore the column.

Both are listed in the remaining-risk register the report job generates, and both keep the affected cases
out of the pass count until they are genuinely fixed.

### Preflight reality check (operator sandbox)
`scripts/production_acceptance.py preflight` on a sandbox on 2026-12-26 reported **all seven provider
hosts unreachable and all eight credential variables absent**, so the honest count of Stage-1/2 cases
executable there is **0 of 81** — recorded as `BLOCKED` with `egress_blocked`, never as a pass. Those 81
cases therefore execute in GitHub Actions, which holds the credentials. `selfcheck` proves the five ways
this harness refuses to be short-cut (typed streaks, evidence-less passes, uncounted cases, blocked-as-pass,
streaks surviving a production change).
