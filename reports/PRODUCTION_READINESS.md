# Production readiness — measured, not asserted

Snapshot: branch `arena/88b19beb-ai-studio-automation`, head at the commit that
fixed the news instruction/repair path. Read `reports/KNOWN_LIMITATIONS.md`
before quoting any number here.

Readiness is graded on **evidence**, using four levels:

- **L4 — production verified:** a real workflow produced a complete, playable
  artifact that independent QA accepted, and the run is linked.
- **L3 — pipeline executes, artifact incomplete:** the real workflow advances
  past the stage that used to block it.
- **L2 — components verified independently:** the stage is proven by tests or a
  dedicated workflow, but not inside the end-to-end pipeline.
- **L1 — diagnosed only.**

## Summary

| Pipeline | Level | What is proven | What is missing |
|---|---|---|---|
| Daily News Shorts | **L2** | News research/collection, dedupe and grounding tests pass; the script-language contradiction that silently killed every scheduled run for days is repaired and unit-pinned; collection runs nightly in CI (`news-collect-minimal-env`). | No end-to-end MP4 from this branch yet. |
| General Shorts | **L2** | Script gate + targeted repair proven by tests and by production run 52354412207 (the first run to pass the script gate); narration synthesis + independent ASR verification proven to 30 minutes by run 52367422910. | No end-to-end MP4 from this branch yet; Hinglish depends on stochastic model compliance. |
| Documentary | **L2** | Narration at 5/10/15/20/30 min for all three languages verified by run 52367422910 (real Chatterbox synthesis + strict phrase QA + mastering + speaker check). | Research discovery (`gdelt=0, leads=0`) is open; no end-to-end MP4. |

## Component-level readiness (shared infrastructure)

| Component | Level | Evidence |
|---|---|---|
| Narration synthesis (Chatterbox, CPU) | L4 | `narration-duration-acceptance` run 52367422910: 1/5/10/15/20/30-minute cases × english/hindi/hinglish all passed with the strict production gate, real audio durations and mastering checks |
| Independent ASR phrase QA + bounded repair | L4 | Same run; plus `tests/test_narration_phrase_qa.py` (84 tests) and `tests/test_narration_phrase_repair.py` |
| Script content QA (language, length, unsafe claims, science) | L3 | `tests/test_hinglish_generation.py` (48), proven inside production run 52354412207 |
| Number verification in narration | L3 | `tests/test_narration_phrase_qa.py`; RC-2/RC-7 repaired |
| CI (`validate`, unit tests) | L4 | PR #605: `unit-tests` + `ffmpeg-smoke` + preflight for all three languages **pass** |
| Workflow integrity (protected manifest) | L4 | `tests/test_protected_workflow_manifest.py` (12) |
| Rendering / assembly (ffmpeg composition) | L2 | `ffmpeg-smoke` passes; no full-length render from this branch |
| Motion graphics (Manim/Blender/Remotion/Docuframe) | L1–L2 | Integration tests exist; not exercised by a successful end-to-end run |
| Publishing | not exercised | Deliberately disabled for acceptance (no upload authorization used) |

## Explicit non-claims

- No acceptance case in `reports/PIPELINE_ACCEPTANCE_MATRIX.md` is marked
  **PASS** unless a linked run produced a real artifact.
- The 30-minute documentary is **not** claimed as production-verified. Only its
  narration is (run 52367422910).
- A green CI badge is not readiness. CI verifies contracts, not videos.
