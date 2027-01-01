# Phase 7 — Automated quality assurance: conformance matrix (2026-12-25)

Machine-readable twin: `docs/phase7_quality_conformance.json` (schema
`studio.phase7_quality_conformance.v1`). Principle: **every generated video is checked
before publishing**; each parameter is enforced by an automated gate that fails closed.
Human review remains mandatory before any private upload; gates are never weakened to
obtain green CI.

| Quality parameter | Target | Enforcement point(s) | Status | Evidence |
|---|---|---|---|---|
| Factual accuracy | All material claims verified | ALL-or-NOTHING source audit + claim-integrity traceability (longform); per-script source re-verification (news); shorts claim contract `claims[]`/`claim_refs` validated fail-closed in the content-QA loop + `claim_report.json` in every Short build | VERIFIED (limit declared: structural traceability, not passage-level corroboration; human review mandatory) | Hubble run `51805324663`: 8/8 sources, 21/21 claims; `tests/test_shorts_claims.py` |
| Narration accuracy | No critical pronunciation errors | Independent per-phrase ASR QA + bounded repair + fail-closed; pronunciation policies | VERIFIED | Dispatch trajectory 6→3→2→1→0 unresolved; production-speech CI live |
| Audio synchronization | Within calibrated tolerance | ≤50 ms initial, p95 ≤150 ms, max ≤250 ms, presence ≥90%; bounded repair; declared highlight onsets verified | VERIFIED | Sync-QA gate tests; remotion acceptance run `51846960384` |
| Visual relevance | Every scene relevant | Brief-driven retrieval + provenance; fallback share gate (blocks upload); v2 visual QA; **new** `core/visual_relevance_qa.py` per-scene deterministic overlap of asset retrieval metadata vs scene brief, `semantic_qa.json` measured in the scorecard; human review still mandatory | VERIFIED_DETERMINISTIC_EVIDENCE (limit declared: metadata overlap, not semantic vision screening) | `tests/test_visual_relevance_qa.py`; scorecard carries the method label |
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
via `write_package_audit` before the gate).

**Gap closure (same phase, this commit):** both recorded honest gaps are now closed with
automated, honestly-labelled evidence — no fake verification:

1. **Shorts claim-level factual audit.** When research leads exist, `SHORTS_PROMPT` also
   requests a top-level `claims[]` array (`claim_id`/`claim_type` ∈ fact·estimate·
   allegation·analysis/`text`/`source_ids`/`evidence`) and per-scene `claim_refs`.
   `core/shorts_claims.py` validates the contract structurally and fails closed — unknown
   source ids, cited claims without evidence, dangling scene `claim_refs`, duplicate ids,
   more than 24 claims — inside the same corrective-regeneration loop as language/phrase QA.
   Every Short build writes `claim_report.json` (`studio.shorts_claim_report.v1`, method
   `structural_traceability_v1`); the scorecard's factual category and mandatory gate read
   it, and unverified claims stay labelled `explicitly_unverified` (never counted as
   verified). The evidence is structural traceability to retrieved leads, not passage-level
   corroboration by a model — the scorecard note says so, and human review remains mandatory.
2. **Automated per-scene relevance without paid vision models.** `core/visual_relevance_qa.py`
   scores every selected asset's retrieval metadata (title/description/tags/creator from the
   provenance sidecars the retrieval layer ranked with) against the scene's own brief (image
   prompt + keywords + spoken line), reusing the retrieval layer's subject-overlap semantics —
   generic footage words ("archival", "footage", "stock") never count as subject matches.
   Fallback cards are relevant by construction (drawn from the scene's own text) and are
   labelled `fallback_card_from_scene_text`, never reported as provider hits. Each Short
   build writes `semantic_qa.json` (`studio.visual_relevance_report.v1`, method
   `deterministic_subject_overlap_v1`), which the scorecard's
   `visual_relevance_storytelling` category now reads as measured evidence with the
   deterministic-method label in its note. This is selection-evidence-level overlap, not
   semantic vision screening — human review remains mandatory before release.
