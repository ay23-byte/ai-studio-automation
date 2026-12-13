# Phase 1–6 execution ledger

Status requires evidence, not PR count. No automatic release without existing certification.

| Phase | Work | Status | Acceptance gate |
|---|---|---|---|
| 1 | Atomic scene retry and final encoding | PR #416 merged after green CI | Real mixed-backend render and interrupted recovery |
| 1 | Map MP4 integration | PR #417 proposed; CI pending | Real map MP4; licensed basemap still missing |
| 1 | Workflow, dependencies, publishing audit | Pending | Real builds and approved private readback |
| 2 | Unified controller and schema | PR #418 merged; P2-004 unified request/mode registry/contracts/renderer abstraction/CLI/workflow implemented on arena branch (PR pending), local real 31 s render through controller PASS | CI plan-matrix + dispatched unified-studio production runs + Phase 1 A01–A12 closure |
| 3 | Strict science parameters and renderer isolation | PR #419 proposed; CI pending | Scientific validation and diverse real animations |
| 4 | Reviewer-bound research and language stages | PRs #418, #420 proposed; CI pending | Live corroborated Hindi script and source/date audit |
| 5 | Existing metering and estimated SRT reused | PR #418 proposed; CI pending | Real speech-aligned captions, mastering, and licensing review |
| 6 | Technical/audio/caption QA and no-release gate | PR #418 proposed; CI pending | Real semantic visual/factual QA and re-render proof |

Production verification requires actual Shorts and 5–30 minute documentary artifacts. Mock tests do not establish production readiness. Continue with existing code inspection and regression tests before each change.

## Known limitations (not production-verified)

PR #417 only adds schematic maps, not real licensed boundaries. PR #418 is opt-in, review-only, and cannot upload. Docuframe requires editorial source and still approval. PR #419 prevents silent default scientific parameters, but cannot validate arbitrary physical simulations. PR #420 checks quoted numbers and duplicates, not semantic truth. Caption timing is estimated, not forced alignment. No 5–30-minute multilingual documentary has passed the integrated production acceptance checklist. Phase 2 unified architecture (P2-004): all 13 modes are invocable after the Phase 3 character storytelling backend (P3-002) and the historical_short content-type fix; no renderer supports 1:1 yet (planner refuses explicitly); sandbox-local runs use offline espeak-ng narration and cannot reach image/TTS providers, so neural-narration and provider-backed evidence must come from dispatched `unified-studio.yml` CI runs.
