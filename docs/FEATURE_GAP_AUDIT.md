# AI Studio feature gap audit

Baseline: `ced0668` on main. Status applies to the specific reusable capability in the row. Full modules remain incomplete until their gaps are closed.

| Module | Reusable capability and evidence | Highest evidenced status | Gap in master spec |
|---|---|---|---|
| A Dashboard | `dashboard.py`, Streamlit review pages, `core/monitoring.py` | IMPLEMENTED | Persistent projects, live job controls, accurate global metrics. Current totals count at most 200 rows and awaiting approval conflates stages. |
| B AI workspace | `core/content_lab.py` offers content assistance | IMPLEMENTED | Controlled tool registry, persisted conversations, permissions, bounded execution and approvals |
| C Research | `core/documentary_research_engine.py`, `core/research_verification.py`, evidence and rights review page, source adapter tests | INTEGRATION TESTED | Unified dossier editor, conflict and numeric review, project versions |
| D Script | `core/script_engine.py`, editorial validators, language and runtime tests | UNIT TESTED | Editable versioned scripts, chapter regeneration UI, exports for creators |
| E Storyboard | Documentary storyboard and visual review modules | UNIT TESTED | Reorderable scene editor, scene revisions, targeted rerenders |
| F Image | `core/images.py`, image provenance reports | UNIT TESTED | Capability-aware gallery, variants and image-to-image |
| G Video | Stock and archival providers, optional AI adapters, real FFmpeg archival fixture tests | INTEGRATION TESTED | Scene generation and replacement UI, model capabilities, provider spend controls |
| H Voice | Chatterbox, Edge, optional Magpie, pronunciation overrides and mocked provider tests | UNIT TESTED | Audition in workspace, waveform and chapter editing. Latest live pronunciation needs listening evidence. |
| I Editor | FFmpeg Shorts and long-form, generated `core/documentary_edl.py`, render tests | INTEGRATION TESTED | Editable multi-track timeline, undo/redo and incremental renders |
| J Thumbnail | `core/thumbnail.py`, existing preview/upload controls | IMPLEMENTED | Compositor, reusable styles and revision history |
| K Brand | Channel profiles in SQLite and Streamlit | IMPLEMENTED | Versioned brand assets and consistent application across all engines |
| L Publishing | Release gate, exact-artifact review, duplicate check, verified private news upload | PRODUCTION VERIFIED (daily news only, older revision) | Fresh certification on main for all modes and a unified publish workspace |
| M Analytics | `core/analytics.py` and Streamlit analytics tab | IMPLEMENTED | Verify OAuth-scoped analytics live, retain historical comparisons and explicit unavailable states |
| N Assets | Build manifests, provenance, credits and local artifacts | IMPLEMENTED | Persistent indexed library, deduplication, tags and portable storage |
| O Settings | `core/config.py`, `core/health.py`, usage reporting and GitHub secrets | IMPLEMENTED | Unified secret references, provider testing, limits and budgets |

## Build and release evidence

- [Main validation](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47062861128) passed at the baseline. Tests include offline FFmpeg renders and three-mode review/release exercises. Offline upload fixtures do not verify OAuth.
- [Daily news production](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47008820498) built and verified a private upload before PR #340.
- [Scheduled General Shorts](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47024098304) failed fetching its private voice reference on the older revision. The repository and audio existed during the prior investigation. Workflow credential access is unverified.
- [Scheduled documentary](https://github.com/ay23-byte/ai-studio-automation/actions/runs/46310769616) failed editorial structure checks before rendering. The current retry repair still needs a live full-length run.
- [PR #340](https://github.com/ay23-byte/ai-studio-automation/pull/340) is merged. The fixes have automated evidence for pronunciation input and source links. The resulting live voice and published description need inspection.

## Cross-cutting gaps

| Priority | Finding |
|---|---|
| P0 | Keep private release safeguards, provenance and review contracts as shared interfaces. Re-certify the production modes under [issue #263](https://github.com/ay23-byte/ai-studio-automation/issues/263). |
| P1 | Jobs, channel profiles and checkpoint directories exist, but the baseline has no project entity or project-owned job views. |
| P1 | Existing SQLite DB and filesystem checkpoints support a retry path. CLI runs and GitHub workflows provide separate coordination. There is no shared durable queue with worker leases, cancellation and a complete transition log. |
| P1 | Streamlit is a trusted local UI. Before exposing a service, require authentication, role and project checks, bounded requests, CSRF protection where applicable, and rate limits. |
| P1 | Some research fetches already check public URLs and sizes. Review those checks across all ingest adapters before accepting arbitrary remote URLs in the application. |
| P2 | Legacy and opt-in production v2 implement similar research, narration, QA and release concerns. Compare contracts with fixtures before consolidation. |
| P2 | Add Playwright coverage for the product UI, provider contract tests for the live adapters and restore tests for both project metadata and media. PostgreSQL and object storage are NOT IMPLEMENTED. |

## Open GitHub work

Issue #263 owns cross-format production certification. Issue #46 tracks a specific news story review. Review #318 against merged #340 before further narration changes. Review #251, #255, #256, #258, and #226 for release/automation overlap. #302, #288, #285, #86 and #10 concern visual or footage paths. #87 concerns script resilience, #37 news discovery, #28 a documentary trial and #2 an optional presenter backend. Treat open PRs as proposals. Compare with current main before reuse.
