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
| [52452068537](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52452068537) | Daily News | English | **script gate passed** (RC-3 fixed); reached audio; failed phrase QA on one misheard proper noun ("Sheikh" heard as "Jake") |
| [52452061074](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52452061074) | General Shorts | English | **script gate passed**; failed phrase QA on a compound-number parse defect (RC-9) |
| [52459932531](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52459932531) | General Shorts | English | RC-9 fixed → that phrase passed; failed on spelling variants + recognizer repetition (RC-11) |
| [52466861741](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52466861741) | General Shorts | English | RC-10 fixed ("one thirty three" = 133 verified); failed on `caesium`→`cesium` + a repeated word (RC-11) |
| [52452366198](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52452366198) | Documentary | English | research passed for a curated topic; structure gate rejected 5 sections (RC-8) |
| [52454701053](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52454701053) | Documentary | English | arbitrary evergreen topic: `gdelt=0, leads=0`, dossier too thin (RC-5) |
| [52456113660](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52456113660) | Documentary | English | research + structure passed; reached audio; phrase QA defects |

## How to fill a cell

1. Dispatch the pipeline workflow for that language and duration.
2. Download the run artifact; confirm the MP4 plays (`ffprobe`).
3. Confirm the QA report inside the artifact is a pass, not a warning.
4. Record the run id + artifact name in this table, and change the cell to PASS.
