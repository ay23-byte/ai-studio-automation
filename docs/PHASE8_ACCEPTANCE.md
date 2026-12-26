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
