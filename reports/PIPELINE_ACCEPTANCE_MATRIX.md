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

## Latest English runs (narration repaired end to end)

| Run | Result |
|---|---|
| [52501938797](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52501938797) | **complete MP4 built**: package audit lists final_mp4, captions, thumbnail, citations, narration QA (WER 0.000), visual QA, scorecard, reproducibility manifest. Failed only on `artifact_binding`, which the packaging step — running later — had not yet written. Fixed. |
| [52510978759](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52510978759) | failed narration on `one eighty-six thousand four hundredth` (ordinal denominator). Fixed. |
| [52519953340](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52519953340) | failed narration on `GPS` heard as `GPA's`. Fixed. |
| [52524973404](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52524973404) | **narration passed in full**; reached rendering and failed the video QA: 5.6% black (16.1–19.3 s) and a frozen segment at 17.17 s (2.07 s). Asset defect, correctly refused. |

## Where the English path now stands

Every English run reaches narration and fails on at most two phrases. The
systematic decoder conventions are folded (British/US spelling, `and` inside
numbers, three-digit readings, split numbers, decade readings). What remains is
the recognizer mishearing a number or a verb ending (`133` heard as `1333`,
`nineteen sixty-eight` heard as `1967`, `turned` heard as `turn`). Those are
deliberately **not** folded: folding them would let a wrong value pass, which is
the one thing this pipeline must never do.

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
| [52475297056](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52475297056) | General Shorts | English | **1 phrase** from a video: `133` heard `13-3` (decoder split, now folded) |
| [52475312355](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52475312355) | Daily News | English | **1 phrase** from a video: `unfavourable`→`unfavorable` (now folded) |
| [52479606695](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52479606695) | General Shorts | English | **1 phrase**: `nineteen fifties` vs `1950s` (decade reading, now parsed) |
| [52479622110](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52479622110) | Daily News | English | build failed with no recorded reason; recovery classified its own gaps (diagnostics fixed) |
| [52488719864](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52488719864) | General Shorts | English | 2 phrases: ASR heard `1333` for `133` and `1967` for nineteen sixty-eight — **not folded** (a wrong number must fail) |
| [52488738582](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52488738582) | Daily News | English | **skipped**: no story cleared the corroboration bar; the run still concluded SUCCESS — guard now fails a dispatch that builds nothing |

## How to fill a cell

1. Dispatch the pipeline workflow for that language and duration.
2. Download the run artifact; confirm the MP4 plays (`ffprobe`).
3. Confirm the QA report inside the artifact is a pass, not a warning.
4. Record the run id + artifact name in this table, and change the cell to PASS.
