# Documentary recovery and production trials

Run the renderer with the same work directory after an interruption. Individual shot caches verify the source and settings. Completed picture chapters are separately keyed by encoded inputs, timing, transition choices and renderer hashes. A saved chapter is reused only if the stored bytes still match. The final join reapplies boundary transitions, overlays, subtitles, narration and mix. Review chapter_progress.json under render_work. Recovery requires the same work directory or a persistent directory configured through `STUDIO_CHAPTER_CACHE`. The current production workflows do not transfer chapter or Edge caches between GitHub runners. A new runner may need to rebuild all chapters.

## Narration

Unverified Edge takes stay in the local job folder until synthesis finishes. Shared phrase checkpoints require `STUDIO_EDGE_CACHE`, `STUDIO_STRICT_NARRATION_QA=1` and exact lexical QA. Recovered audio goes through QA again. Edit config/pronunciation_memory.json to persist reviewed word spellings per language. Numbers are excluded. The explicit pronunciation map takes priority. Never promote automatic speech recognition guesses into the dictionary.

## Retention

Run `python -m scripts.import_retention curves.json` with a JSON object keyed by shorts or documentary. Each value is a list of videos with a unique id and a retention array of evenly sampled audience ratios, from start through end. Use at least 11 samples per video. Use separate exports for the two formats in one file. The command writes only aggregate statistics to config/retention_feedback.json. Commit that file to share the profile with cloud builds. No channel token or viewer identifiers are needed. With at least three videos, a median loss of eight percentage points in a timeline decile can prompt a closer framing in that interval. Text graphics are protected. Absent data makes no audience adjustment.

## Repeated production trials

This integration leaves all workflows unchanged. Creating a trial workflow and starting a run require separate approval. On an approved trial branch, generate the review-only workflow using `python -m scripts.documentary_series --generate trial/pr614-series > .github/workflows/documentary-series.yml`. Use the branch name supplied to the generator. The workflow runs on push to that branch and uses the documentary request for topic and language. Each of three cycles tests 10, 20 and 30 minutes. Each job measures final stream boundaries, checks the output digest and production scorecard, and requires the existing duration and evidence ledger to pass. Individual builds can take up to six hours. Review artifacts are separate per cycle and duration. A successful series covers only the requested topic and language. It does not replace multilingual acceptance, independent editorial review or publishing authorization.
