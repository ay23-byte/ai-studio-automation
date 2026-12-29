# Pipeline acceptance matrix

Nine required cases (3 pipelines × 3 languages), then the documentary duration
ladder. A cell is only **PASS** when a real workflow run produced a complete,
playable artifact that independent QA accepted, and the run id is recorded here.

## Short-form (30–60 s, vertical 1080×1920)

| Pipeline | English | Hindi | Hinglish |
|---|---|---|---|
| Daily News Shorts | NOT RUN | NOT RUN | NOT RUN |
| General Shorts | NOT RUN | NOT RUN | NOT RUN |

## Documentary (horizontal 1920×1080)

| Minutes | English | Hindi | Hinglish |
|---|---|---|---|
| 5 | NOT RUN | NOT RUN | NOT RUN |
| 10 | NOT RUN | NOT RUN | NOT RUN |
| 15 | NOT RUN | NOT RUN | NOT RUN |
| 30 | NOT RUN | NOT RUN | NOT RUN |

## Stability (three consecutive rounds on unchanged code)

NOT RUN. No pipeline has one successful end-to-end artifact yet, so a
three-round repeat would measure nothing.

## Runs executed during this campaign (evidence, not acceptance)

| Run | Pipeline | Language | Result |
|---|---|---|---|
| [52350392506](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52350392506) | General Shorts | Hinglish | failed — script language gate (RC-1) |
| [52354412207](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52354412207) | General Shorts | Hinglish | **script gate passed** (RC-1 fixed), failed on a dropped hyphenated number (RC-6) |
| [52357415815](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52357415815) | General Shorts | Hinglish | failed on a 13-word cardinal (RC-7) |
| [52362021132](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52362021132) | General Shorts | Hinglish | model returned English-only; repair path defects fixed |
| [52367422910](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52367422910) | Narration (all) | en/hi/hinglish | **PASS** — 1/5/10/15/20/30-min real narration, strict QA |
| [52409056749](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52409056749) | Daily News | Hinglish | concluded success, produced nothing (RC-3) |

## How to fill a cell

1. Dispatch the pipeline workflow for that language and duration.
2. Download the run artifact; confirm the MP4 plays (`ffprobe`).
3. Confirm the QA report inside the artifact is a pass, not a warning.
4. Record the run id + artifact name in this table, and change the cell to PASS.
