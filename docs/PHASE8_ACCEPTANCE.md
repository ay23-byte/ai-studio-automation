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
| 1 | dispatched — see run IDs below | dispatched | dispatched (serial queue) | pending |
| 2 | gated on cycle 1 | gated | gated | — |
| 3 | gated on cycle 2 | gated | gated | — |

Run IDs and per-case measured durations are recorded here as cycles complete
(each Shorts/News job annotates `PHASE8_RESULT case=… measured=… verdict=PASS`).
