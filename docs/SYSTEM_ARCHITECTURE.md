# AI Studio system architecture

Audit baseline: main at `ced0668` (PR #340), December 3, 2026.

## Current architecture

```mermaid
flowchart TD
    C["CLI and GitHub Actions"] --> P["Existing production pipelines"]
    S["Streamlit dashboard and review pages"] --> D["SQLite jobs and channels"]
    P --> D
    P --> V["Research, model and media adapters"]
    P --> F["FFmpeg and job checkpoints"]
    F --> R["MP4, provenance and QA artifacts"]
    R --> G["Review and private release gates"]
    G --> Y["YouTube upload and read-back"]
    V2["Opt-in production v2 CLI"] --> R
```

`run.py` and `run_daily.py` drive general Shorts and long-form. `scripts/run_daily_news_short.py` drives automated news. `core/pipeline.py`, the two `core/editor_*.py` modules and `core/voice.py` own the existing production path. `src/production_v2/` has its own pipeline, checkpoint, artifact and publishing code. Keep it available as an opt-in engine. Decide where to consolidate only after comparing artifact contracts and passing parity tests.

## Target architecture

```mermaid
flowchart TD
    U["Creator workspace"] --> A["Authenticated versioned API"]
    A --> P["Projects and revision history"]
    A --> Q["Durable job queue and events"]
    Q --> W["Workers and controlled AI tools"]
    W --> E["Existing production services"]
    E --> M["Media and review artifacts"]
    E --> G["Approval and private release"]
    G --> Y["YouTube verification"]
    P --> D["SQLite or PostgreSQL"]
    Q --> D
    M --> S["Local or object storage"]
```

Use shared application services from the current Streamlit UI first. Extract a network API only when ownership and authorization can be enforced on every request. Keep provider credentials and subprocess invocation on the backend. Workers should invoke named operations with validated inputs. The AI workspace should submit through the same authorization and job service as the UI. Keep publication approval and upload read-back behind the existing release gates.

## Production self-recovery loop

Audits 05 and 06 shipped this loop; audit 06's follow-up closed the two ways it could report success on
an unmeasured artifact. `tests/test_recovery_loop_contract.py` fails if the diagram and the code drift.

```mermaid
flowchart TD
    P["Production<br/>scripts/build_with_recovery.main"] --> Q["Independent QA<br/>src/final_video_qa.validate"]
    Q -->|"blocking_failures"| C["Defect classification<br/>src/scene_repair.classify"]
    Q -->|"publish_blocking_unverified"| C
    C --> R["Root-cause identification<br/>src/scene_repair.DEFECT_CLASSES"]
    R --> T["Targeted repair<br/>src/scene_repair.STRATEGIES"]
    T --> G["Dependency-aware invalidation<br/>src/scene_repair.downstream"]
    G --> N["Partial regeneration<br/>src/scene_repair.repair_package"]
    N --> V["Independent revalidation<br/>src/scene_repair.run_final_qa"]
    V -->|"defect cleared, new state"| T
    V --> A["Final acceptance<br/>src/scene_repair.repair_package"]
    A -->|"publish_allowed and qa_certified"| U["Publish once<br/>src/scene_repair.assert_publish_once"]
    A -->|"unresolved or unmeasured critical defect"| F["Explicit failure<br/>scripts/scene_repair.main"]
    F -->|"checkpoint resume"| K["Checkpoint resume<br/>src/scene_repair.resume_chapter_render"]
    K --> P
```

All three pipelines enter through the same node: `make_longform.yml`, `make_shorts.yml` and
`daily-news-auto-short.yml` each call `scripts/build_with_recovery.py`, which calls independent QA, hands
the verdict to the repair engine, and converges at one publishing decision point.

Two rules hold the loop honest, and both are load-bearing because they were each violated once by this
project's own code:

* **An unmeasured gate is not a pass.** Independent QA separates what it measured (`blocking_failures`)
  from what it could not run (`publish_blocking_unverified`). The classification node reads both. A defect
  class exists for the second case (`verification_gap`, permanent, no strategy) precisely because
  re-encoding cannot make a gate run, and reporting an unmeasured artifact as repaired is the one outcome
  the recovery layer must never produce.
* **Unresolved means unresolved.** Any critical finding that is not *provably* cleared blocks publishing —
  including `deferred` (the engine knew and could not act) and anything the final re-measurement turns up
  that was not in the report which started the pass. A repair that fixes loudness and destroys the audio
  stream ends `BLOCKED`, not `REPAIRED`.

Repair is targeted, never whole-video: `downstream()` derives which stages a re-done stage invalidates, and
only the invalidated segment-cache entries are dropped, so unaffected scenes keep their bytes. Retries are
bounded (`max_attempts`, env `SCENE_REPAIR_ATTEMPTS`, default 2, clamped to 0–4) and a repeated attempt is
refused when the artifact state is byte-identical to the one that already failed (`state_signature`).
Publishing is idempotent per artifact SHA-256 (`assert_publish_once`) and repair claims are ledger-backed, so
a restarted job cannot run the same repair twice concurrently or upload the same file twice.

Not shown: `src/scene_repair.stage_checkpoint` seals production stages by hash so an interrupted run resumes
from the first unfinished stage, and `src/render_capacity` supplies resource-aware parallelism. Neither
changes delivery geometry, resolution, or aspect — recovery may go slower, never lower quality.
