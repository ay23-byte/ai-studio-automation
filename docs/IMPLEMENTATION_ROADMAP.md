# AI Studio implementation roadmap

| Milestone | Focused PR sequence | Exit evidence |
|---|---|---|
| M1 | Audit and project persistence → job/output inventory → per-format production baselines | Additive DB upgrade, project smoke test and run evidence captured under #263 |
| M2 | Authenticated API and typed models → project dashboard → event and job views | UI and API agree on real persisted data. Unauthorized requests are denied. |
| M3 | Project permissions → persisted plans, approvals and conversations → limited tool invocation | An approved request calls a real registered service and records an audit event. |
| M4 | Evidence dossiers → script revisions → editable storyboards | Claims trace to sources and edits persist across restart. |
| M5 | Asset/provider registry → image and video adapters → voice audition and pronunciation | Each enabled capability has provider-level evidence, explicit fallback and bounded cost. |
| M6 | Versioned edit decisions → video/audio/subtitle tracks → incremental FFmpeg exports | Playwright edits a real timeline and an integration test probes the resulting export. |
| M7 | Durable queue → checkpoints and event stream → cancellation and recovery | A worker restart and cancellation preserve audit history and release safety. |
| M8 | Brand profiles → guarded publishing and read-back → analytics | Private upload and analytics measured against real APIs with scoped credentials. |
| M9 | Security and backup → resource profiling → deployment hardening | Cross-project access denied, restore drill passes, limits proven. |
| M10 | End-to-end certification of each shipped format | Traceable project-to-render evidence, human quality review and private upload read-back. |

## Prioritized GitHub issue plan

1. **P0, existing #263.** Record fresh provider, finished MP4, QA and private upload evidence for each pipeline.
2. **P1, [issue #341](https://github.com/ay23-byte/ai-studio-automation/issues/341).** Add persistent creator projects and associate existing render jobs. Ship via the current Streamlit app and protect legacy SQLite databases.
3. **P1.** Introduce versioned project APIs with principal and project checks before adding a hosted frontend.
4. **P1.** Add a durable worker queue and operation contracts before making the AI workspace execute production steps.
5. **P2.** Open scoped issues for evidence, script revisions, scene editing and provider/asset adoption as the preceding contracts are reviewed.
6. **P2.** Introduce the multi-track editor, expand brand and analytics, and certify the production deployment.

Each implementation PR records its acceptance tests, regression risks and rollback. Earlier milestones can be developed in parallel where contracts are independent. Production readiness is declared only after the corresponding evidence is recorded.
