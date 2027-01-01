# Phase 1–6 execution status

Status requires evidence, not PR count. No automatic release without existing
certification. This table reflects merged work and observed run evidence as of
2026-12-15 (main at PR #478); the append-only evidence trail lives in
`docs/PHASE_1_6_EXECUTION_LEDGER.md`.

| Phase | Work | Status | Acceptance gate |
|---|---|---|---|
| 1 | Atomic scene retry, recovery, preflight, failure reports, reliability evidence | **MERGED** (#416, #417, #419, #421, #426, #431–#458); interrupted-recovery + consecutive-render + reliability-evidence runs PASS | **§4.7 A01–A12:** (a) real passing documentary build + human review — in flight (only remaining blocker); (b) real resumed V2 production run — **CLOSED** (PR #478; dispatches 49584792254, 49588431904); (c) real resource-exhaustion drill during a render — **CLOSED** (PR #478; dispatch 49584784604 SUCCESS); (d) repeated production-like runs — **CLOSED for Shorts/News/V2**, closes for longform with (a) |
| 2 | Unified controller, schema-v2 request, modes, contracts, renderer abstraction, CLI, unified workflow | **MERGED** (#418, #425, #430, #459); plan-matrix green on every PR; dispatched production runs per engine; all-green dispatch 49194820654 | Certified for dispatch-based production runs; certification still references Phase 1 A01–A12 closure |
| 3 | Strict science parameters, renderer acceptance, character storytelling backend, SVG kinds | **MERGED** (#427, #460, #461); renderer-acceptance green on dispatches | Scientific validation + diverse real animations evidenced via renderer-acceptance; character modes invocable |
| 4 | Source provenance, claim dates, narration fit, localization numbers, research acceptance | **MERGED** (#420, #422, #428, #462); research-acceptance green on PRs; §7.4 scientific verification discharged by P6-003 (#467) | Live corroborated scripts evidenced through source-audit/claim-integrity gates on real longform runs (fail-closed runs root-caused and fixed, #473–#477) |
| 5 | Actual narration timing, subtitle correspondence, production packaging, editing director, language-aware voices | **MERGED** (#424, #463, #464, #465); three-language news builds succeeded (§8.9) | Speech-aligned captions + mastering evidenced on news builds; deferred: word-level Edge timing (§8.2), v2 VTT sidecar (§8.6), longform thumbnails (§8.7), artifact listening review (A02/§8.9), per-format loudness targets (§8.3) |
| 6 | Independent QA + autonomous repair loop (§9.1–9.8) | **MERGED** (#423, #466–#478); §9 audit complete; repair loop + media depth + scientific QA + cross-stage repair history + minutes/language/claim gates landed | Phase 6 close-out recorded in the ledger with explicit open items (9.4 charts/dimensional deferred; 9.8 shared normalizer deferred until a second consumer); independent-QA acceptance run 49194820654 ALL GREEN |

Production verification requires actual Shorts and 5–30 minute documentary artifacts.
Mock tests do not establish production readiness. Continue with existing code inspection
and regression tests before each change.

## Known limitations (not production-verified)

- **A01–A12 §4.7 (Phase 1) is not fully closed** — see the Phase 1 row; documentary
  acceptance + human review is the long pole.
- No real YouTube upload or read-back has ever been executed; every automated path
  stops at REVIEW_REQUIRED with `upload: DISABLED` (by design).
- Listening-based artifact review (narration/audio) and word-level caption timing are
  human/deferred items.
- PR #417 schematic maps only; licensed basemap still missing.
- Docuframe requires editorial source and still approval (enforced).
- Caption timing is span-estimated, not forced-aligned (word-level deferred).
- No 5–30-minute multilingual documentary has yet passed the integrated production
  acceptance checklist (attempts fail-closed at gates as designed; fixes #473–#477).
- Sandbox-local runs use offline espeak-ng narration; neural-TTS and provider-backed
  evidence comes from dispatched CI runs.
- Phase 3 character modes require the Phase 3 backend (merged #460); no renderer
  supports 1:1 aspect (planner refuses explicitly).
