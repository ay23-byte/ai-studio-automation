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
