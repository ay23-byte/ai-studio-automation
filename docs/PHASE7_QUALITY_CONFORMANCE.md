# Phase 7 — Automated quality assurance: conformance matrix (2026-12-25)

Machine-readable twin: `docs/phase7_quality_conformance.json` (schema
`studio.phase7_quality_conformance.v1`). Principle: **every generated video is checked
before publishing**; each parameter is enforced by an automated gate that fails closed.
Human review remains mandatory before any private upload; gates are never weakened to
obtain green CI.

| Quality parameter | Target | Enforcement point(s) | Status | Evidence |
|---|---|---|---|---|
| Factual accuracy | All material claims verified | ALL-or-NOTHING source audit + claim-integrity traceability (longform); per-script source re-verification (news); research leads + sources (shorts) | VERIFIED longform / PARTIAL shorts (honest gap recorded) | Hubble run `51805324663`: 8/8 sources, 21/21 claims; 2/8-source builds refused |
| Narration accuracy | No critical pronunciation errors | Independent per-phrase ASR QA + bounded repair + fail-closed; pronunciation policies | VERIFIED | Dispatch trajectory 6→3→2→1→0 unresolved; production-speech CI live |
| Audio synchronization | Within calibrated tolerance | ≤50 ms initial, p95 ≤150 ms, max ≤250 ms, presence ≥90%; bounded repair; declared highlight onsets verified | VERIFIED | Sync-QA gate tests; remotion acceptance run `51846960384` |
| Visual relevance | Every scene relevant | Brief-driven retrieval + provenance; fallback share gate (blocks upload); v2 visual QA; human review | ENFORCED (semantic scoring without paid models = human review; honest gap recorded) | fallback-gate tests; v2 qa tests |
| Black or frozen frames | Zero unintended | Universal editing-defect gate (freeze + flash) in every pipeline; blackdetect metrics; source sanitizer | VERIFIED | ffmpeg-gated CI fixtures; production-v2-smoke SUCCESS |
| Audio clipping | Zero | astats out-of-range samples > 0 → FAIL (isolated stem); mastering TECHNICAL_PASS incl. true peak | VERIFIED | audio gate tests |
| Missing assets | Zero | §23 package audit (15 items) + **new required `package_completeness` release check** — missing/incomplete audit blocks release | VERIFIED | `ReleaseGatePackageCompletenessTests` |
| Copyright compliance | Verified asset permissions | Conservative licence gate; provenance manifest; licence+URL music sidecars; original underscore otherwise | VERIFIED | licence register + provenance tests |
| Publishing reliability | No duplicate uploads | `upload_guard` dedupe (marker + video_sha256, never uploads on uncertainty); approval bound to SHA-256; private-only | VERIFIED | upload guard tests |
| Failed scenes | Automatically repaired or rejected | Narration phrase repair; sync repair; animation repair; b-roll replacement; v2 repair loop; build recovery; fail-closed rejection | VERIFIED | repair-loop tests; live 6→3→2→1→0 trajectory |

**Phase-7 work in this session:** the only unenforced target at a publishing boundary was
"Missing assets — Zero": `audit_output_package` reported completeness but the release gate
did not require it. `core/release_gate.py` now carries a required `package_completeness`
check for every format; fixtures mirror production (every real build writes the §23 audit
via `write_package_audit` before the gate). Honest gaps are recorded, never faked:
Shorts claim-level audit and paid-model-free semantic relevance (human review is the control).
