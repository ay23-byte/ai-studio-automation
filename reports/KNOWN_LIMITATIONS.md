# Known limitations and blockers

Honest list. Nothing here is hidden behind a green check.

## Hard blockers (need a human decision or a resource this environment lacks)

1. **No API credentials in the repair environment.** `GEMINI_API_KEY`,
   `GROQ_API_KEY`, `NVIDIA_API_KEY` and friends exist only as GitHub Actions
   secrets. All pipeline execution therefore happens through dispatched
   workflows (~5–40 minutes each), not locally. Local work is limited to unit
   tests and deterministic reproduction.
2. **No ffmpeg/ffprobe in the repair environment.** No local render or file
   inspection is possible; artifact inspection must happen in a runner.
3. **Job logs are unreachable** (`EOF` from
   `results-receiver.actions.githubusercontent.com` and the blob host). Evidence
   is taken from run annotations and the `automation-state` evidence branch. The
   workflow already compensates with one `::error` annotation per defect.
4. **Documentary research discovery** returned `gdelt=0, leads=0`. Whether that
   is transport, rate limiting or an empty query result cannot be established
   from here. It needs a runner with egress and a recorded provider response.

## Pipeline limitations

5. **Hinglish compliance is stochastic.** The model returns genuine Hinglish on
   some dispatches and English-only on others (52357415815 vs 52362021132).
   A monolingual answer is refused, not silently shipped.
6. **News "success" is not production.** `NoPublishableStory` is a neutral skip;
   the workflow exits 0 while producing nothing. Acceptance must key on
   artifacts. A follow-up should make an unattended scheduled skip visible.
7. **The hyphenated-number repair is staged but unwired** (RC-6):
   `expand_number_compounds()` is unit-tested, and
   `tests/test_spoken_numbers.py::NotWiredTests` forbids importing the
   spoken-numbers library into production without live narration verification.
8. **No video artifact has been produced by this branch.** The acceptance matrix
   is empty by design, not by oversight.
9. **Motion-graphics engines** (Manim, Blender, Remotion, Docuframe, Vecteezy)
   are integration-tested but were not exercised by a successful end-to-end run
   in this campaign.
10. **Publishing/subtitles upload** was not exercised. No upload authorization
    was used; no video was published.

## Environmental notes

11. GitHub-hosted CPUs only; no CUDA. The narration path is CPU-compatible and
    proven at 30 minutes, but it dominates wall-clock time (4h49m for the full
    duration matrix at 6 widths × 3 languages).
12. Concurrency groups serialize builds per pipeline
    (`studio-build-shortform`, `studio-build-daily-news`, documentary), so
    parallel acceptance runs queue rather than race.
