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

4a. **English narration is repaired; the blocker moved to footage.**
   Spoken-form and gate repairs landed: hyphenated numbers are spoken
   ("Caesium-133" -> "one hundred and thirty-three"), an ordinal denominator is
   refused at script time instead of failing forever, GPS is delivered as
   letters, and British/US spellings, "and" inside numbers, three-digit and
   decade readings and decoder-split numbers are folded. Run 52524973404 passed
   the entire narration stage and reached rendering, where the video QA refused
   the render: 5.6% black (16.1-19.3 s) and a frozen segment at 17.17 s. The next
   work is stock/clip selection and the black-frame repair path, not narration.

4a-bis. **Residual recognizer mishearings are not folded.**
   Seven conventions are now folded after being proven on real runs (British/US
   spelling `-our`, `-re`, `-ll-`, `ae/oe`, `-eable`; `and` inside a number;
   three-digit readings "one thirty three"; a number the decoder split in two;
   decade readings "nineteen fifties"). What remains is the recognizer hearing a
   different value or word: `133` → `1333`, `nineteen sixty-eight` → `1967`,
   `turned` → `turn`, `GPS` → `GPA's`, `Sheikh` → `Jake`. Those are real
   disagreements on the audio and are **not** folded — accepting them would let
   a wrong number or name pass verification. Each English run currently fails on
   one or two such phrases after all bounded re-syntheses.

4b. **Documentary discovery is bound to a curated catalogue.** GDELT only
   covers recent news, and `assets/documentary_research_leads.json` covers three
   subjects (`japan`, `cargo ships`, `hubble`). Any other evergreen topic fails
   the dossier gate with `gdelt=0, leads=0`. A keyless academic discovery
   provider is the next step.

4c. **Clock times regress under RC-10's repair.** "one thirty" now canonicalises
   to 130 where the recognizer writes two numbers. Not observed in production;
   recorded because it is a real trade-off.

5. **Hinglish compliance is stochastic.** The model returns genuine Hinglish on
   some dispatches and English-only on others (52357415815 vs 52362021132).
   A monolingual answer is refused, not silently shipped.
6. **News "success" is not production — now guarded for dispatches.** Run
   52488738582 skipped ("no story was corroborated") and concluded SUCCESS with
   no MP4. An explicit `workflow_dispatch` that produces nothing now fails with
   an actionable annotation naming the recorded `skip_reason`; the schedule may
   still skip, because some days genuinely have no story that clears the
   corroboration bar. Acceptance still keys on artifacts, never on exit status.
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
