# Root cause analysis — three production pipelines

Audited on branch `arena/88b19beb-ai-studio-automation`. Every entry cites a
workflow run GitHub actually executed and the annotation that run published.
Job logs are unreachable from this environment (`EOF` from
`results-receiver.actions.githubusercontent.com`), so evidence comes from run
annotations, the committed `automation-state` evidence branch, and local
reproduction of the failing function on the shipped code.

Status vocabulary: **CONFIRMED** = reproduced locally on the shipped code;
**OBSERVED** = the annotation proves the failure but the mechanism was not
reproduced; **HYPOTHESIS** = inferred, not yet proven.

---

## RC-1 CONFIRMED — Shorts script language gate had no targeted repair

| | |
|---|---|
| Pipeline | General Shorts |
| Run / job | 52350392506 (dispatch, 9m24s, failed), 52292959111, 52096224244, 51935037411, 51774232892 |
| Stage | `Build Shorts video` → `core.content_qa.assert_shorts_script` |
| Exception | `ValueError: Shorts script failed content QA after 2 attempts: Hinglish narration must genuinely mix Hindi in Devanagari with English in Latin script.` |
| Root cause | The gate is whole-script; the retry re-requested a whole new script from the same provider. Nothing forced the model to change the offending lines, so a deterministic provider failed deterministically, and any draft containing valid scenes was discarded with the invalid ones. The error named no scene. |
| Files | `core/script_engine.py`, `core/content_qa.py` |
| Repair | `shorts_language_diagnostics()` (per-scene, names the rule and the offending token) + `_repair_shorts_scene_language()` (bounded, rewrites only invalid scenes, never a passing scene) + provider-chain rotation |
| Regression test | `tests/test_hinglish_generation.py::ShortsTargetedLanguageRepairTests` (4) |
| Evidence | Production run 52354412207 passed the script gate on the first attempt after the repair — the first time any run on this branch advanced past script generation. |

## RC-2 CONFIRMED — Hindi number lexicon split a compound number

| | |
|---|---|
| Pipeline | General Shorts |
| Run | 52292959111 (schedule, 16m46s), same class 51935037411 / 51774232892 |
| Stage | `voice` → `src/narration_production_gate.py` phrase QA |
| Exception | `unresolved=[6] expected='… सीज़ियम तेरह सौ तैंतीस एटम का।' observed='… सीसियम तेरह सौ तैनतीस एटम का' edits=["extra:''->'num1300'", "substitution:'num1333'->'तैनतीस'"]` |
| Root cause | Reproduced: the script side canonicalised `तेरह सौ तैंतीस` → `num1333`; the recognizer wrote the anusvara of `तैंतीस` as a bare homorganic nasal (`तैनतीस`), which is not in the closed number lexicon, so the observed number run stopped at `num1300` and the remainder became an unknown word. A correct narration was reported as a phantom extra token plus a value substitution. |
| Files | `src/narration_phrase_qa.py` |
| Repair | Nasal-insensitive key for the closed Hindi number lexicon (anusvara ≡ homorganic nasal consonant), asserted collision-free at import; no transcript rewriting. Also fixed English compound hundreds (`one hundred twenty five` was `num120`+`five`). |
| Regression test | `tests/test_narration_phrase_qa.py::HindiNumberLexiconSpellingTests` (4) |
| Evidence | The exact run-52292959111 phrase now PASSes locally; चौंतीस/पैंतीस/उनतीस and नौ-vs-नब्बे still REVIEW. |

## RC-3 CONFIRMED — Contradictory Hinglish instruction in both news writers

| | |
|---|---|
| Pipeline | Daily News Shorts |
| Runs | 52409056749, 52275577728, 52153507448, 52088183271, 51989694818 — **all concluded success while producing nothing** |
| Stage | `build_script` → `validate_news_script` → `NoPublishableStory` (a neutral skip) |
| Exception | `Daily news Short skipped: No grounded news script could be written (Hinglish scene 1 drops a single Latin-script word into a Hindi sentence; … scene 2 …; scene 3 …; scene 4 …).` |
| Root cause | Two, both confirmed by reading the shipped prompt next to the validator: (a) `core/news_auto.py` instructed "familiar English news, policy, business and technology terms, names and official terms in Latin script" and `core/news_shorts_writer.py` instructed "English words, technical terms and names in Latin script" — exactly the shape the gate rejects as "a lone Latin word inside a Hindi sentence", so a compliant model still failed; (b) the retry regenerated the whole bulletin, so the model was never told which scene or which word failed. |
| Files | `core/news_auto.py`, `core/news_shorts_writer.py`, `core/content_qa.py` |
| Repair | Instructions now state the gate's contract (embedded single terms in Devanagari; Latin only for complete sentences / 2+ word phrases) with a rhythm example that passes the gate; the failing draft goes through the bounded targeted scene rewrite and is revalidated by the full news gate; diagnostics name the offending token. |
| Regression test | `tests/test_news_language_repair.py` (5) |
| Evidence | Local: a draft rejected twice on `'UPI'` is repaired by re-sending scene 3 only, then accepted by the news gate. |

## RC-4 CONFIRMED — Documentary language repair echoed the wrong chapter index

| | |
|---|---|
| Pipeline | Documentary |
| Run | 52151873146 (schedule, 33m49s) |
| Stage | `Build long-form video` → `_try_longform_language_fallback` |
| Exception | `Provider rejections: chapter 3 via groq: Invalid language repair for chapter 2.; chapter 3 via nvidia: Network failure … Read timed out. (read timeout=180).` |
| Root cause | The repair request said "repair chapter 3" (1-based prose) while the JSON contract showed the zero-based index 2 and never stated the convention, so the provider echoed the number it had just read and a correct repair was rejected as malformed. The rejection then printed the zero-based index, reporting chapter 3 as "chapter 2". |
| Files | `core/script_engine.py` |
| Repair | The request states the contract explicitly and the payload carries both numbers; the rejection is 1-based and shows supplied vs returned index. |
| Regression test | `tests/test_hinglish_generation.py::test_off_by_one_repair_reply_names_the_right_chapter` |

## RC-5 OBSERVED — Documentary research discovery returned nothing

| | |
|---|---|
| Pipeline | Documentary |
| Run | 52224783794 (9m57s), 52151873146 |
| Exception | `Long-form research dossier is too thin or incomplete: only 5 complete source records; need at least 8; only 4 distinct publisher domains; need at least 5; only 5 structured claims; need at least 15. [discovery: gdelt=0, leads=0]` |
| Root cause | Both free discovery engines returned zero records. The gate is fail-closed and correctly refused to render. Whether `gdelt=0` is a transport failure, a rate limit, or an empty result is **not** provable from the annotation. Locally `api.gdeltproject.org` refuses TLS from this sandbox (`SSLZeroReturnError`), so the live path cannot be characterised here. |
| Files | `core/news_research.py`, `core/documentary_research_engine.py` |
| Status | **OPEN.** Reported, not claimed fixed. |

## RC-6 CONFIRMED — A hyphenated number cost an entire build

| | |
|---|---|
| Pipeline | General Shorts |
| Run | 52354412207 (15m38s) |
| Exception | `unresolved=[13] expected='Caesium-one-thirty-three atoms vibrate at a staggering rate.' observed='Cesium atoms vibrate at a staggering rate.'` |
| Root cause | A real dropped phrase. Hyphenation is a presentation choice ("one-thirty-three" ≡ "one thirty three"), but the hyphenated shape is what the voice and the recognizer both mangle, and bounded re-synthesis of the same string reproduced it. |
| Repair | `core/spoken_numbers.expand_number_compounds()` written and unit-tested, then **deliberately not wired**: `tests/test_spoken_numbers.py::NotWiredTests` forbids importing that library into a production module without live narration verification. The gate was honoured rather than relaxed. |
| Status | **OPEN with repair staged.** |

## RC-7 CONFIRMED — An unverifiable cardinal burned the whole synthesis budget

| | |
|---|---|
| Pipeline | General Shorts |
| Run | 52357415815 (24m01s) |
| Exception | `unresolved=[8] expected='… नौ अरब इक्यानवे करोड़ बानवे लाख छह सौ इक्कीस हजार सात सौ सतहत्तर बार …' observed='… 9 अरब 17 करोड़ 8177621777 बार …'` |
| Root cause | A thirteen-word cardinal (9,919,821,777). The recognizer normalised it into a garbled digit run, so no bounded re-synthesis could ever verify it. Also simply bad writing for a 60-second Short. |
| Repair | Script-time gate: a number that consumes ≥7 tokens of the production number grammars fails the scene with an actionable message and routes into the targeted scene rewrite, before any audio exists. |
| Regression test | `tests/test_hinglish_generation.py::OverPreciseSpokenNumberTests` (4) |

## RC-8 OBSERVED — Hinglish compliance is stochastic

Run 52357415815 produced genuine Hinglish; run 52362021132 on the same code
returned English-only narration twice **and** again on the repair round. A
monolingual answer is refused rather than silently produced (correct
fail-closed behaviour), but Hinglish end-to-end reliability is therefore an
open question, not a solved one. Two defects in the *repair path* were found and
fixed from that run: the repair round re-asked the model that had just failed,
and the diagnosis was truncated on the run page.

---

## RC-9 CONFIRMED and FIXED — British-style compound numbers split at "and"

| | |
|---|---|
| Pipeline | General Shorts (English) |
| Run | 52452061074 |
| Exception | `unresolved=[1] expected='... nine billion one hundred and ninety-two million six hundred ...' observed='... 9,192,631,770 ...' edits=["missing:'num9000000100'", "missing:'and'", "missing:'num92000600'", "missing:'and'"]` |
| Root cause | The English number grammar treated every "and" as the end of a number, so "nine billion one hundred and ninety-two million six hundred and thirty-one thousand seven hundred and seventy" parsed as `num9000000100`+"and"+`num92000600`+"and"+`num31700`+"and"+`num70`. The narration was correct and the value identical. British/Indian English puts "and" *inside* numbers, which is how every script in this repo is written. |
| Repair | "and" is absorbed only when the previous consumed word is a scale/hundred word and the next word is a sub-hundred number word; `two and three` still parses as two numbers. |
| Regression test | `tests/test_narration_phrase_qa.py::EnglishNumberWithAndTests` (3) |
| Verified | Run 52459932531 no longer fails on this phrase. |

## RC-10 CONFIRMED and FIXED — a leading unit word was not read as a hundreds figure

| | |
|---|---|
| Pipeline | General Shorts (English) |
| Run | 52459932531 |
| Exception | `unresolved=[2] expected='Enter the caesium one thirty three atom' observed='Enter the caesium-133 atom' edits=["missing:'num133'"]` |
| Root cause | "one thirty three" parsed as `num1` + `num33` while the recognizer writes 133 — the same isotope. The year-style rule already handled 11–19 ("nineteen ninety" = 1990) but not a leading unit. |
| Repair | A leading unit word announces a three-digit reading: "one thirty three" = 133, "three forty five" = 345. The trade-off (a clock time "one thirty" now reads as 130) is recorded in `reports/KNOWN_LIMITATIONS.md`. |
| Regression test | `tests/test_narration_phrase_qa.py::LeadingUnitHundredsReadingTests` (3) |
| Verified | Run 52466861741: `[2]` no longer appears; the same phrase now verifies. |

## RC-8 CONFIRMED and FIXED — the documentary prompt never stated the section floor

| | |
|---|---|
| Pipeline | Documentary |
| Run | 52452366198 |
| Exception | `Expected six or more complete narrated chapters. keys=...;sections=5` |
| Root cause | The gate requires 1 cold_open + 4 required types + 1 outro = 6, but the prompt only said "retain the five-chapter investigative spine where relevant … replace it with a topic-appropriate investigation", inviting the merge that the gate rejects. |
| Repair | The runtime block states the hard gate, names the required `section_type` values, and takes both numbers from `core.documentary_editorial_engine` so prompt and gate cannot drift. |
| Regression test | `tests/test_hinglish_generation.py::LongformStructureContractTests` (2) |
| Verified | Run 52456113660 passed the structure gate. |

## RC-11 OPEN — English narration QA flags standard spelling variants and recognizer repetition

| | |
|---|---|
| Pipeline | General Shorts / Documentary (English) |
| Runs | 52459932531, 52466861741, 52456113660 |
| Exception | `unresolved=[3] edits=["substitution:'caesium'->'cesium'", "extra:''->'because'"]`, `[5] GPS -> GPA's`, `[15] 'superbubble' -> 'aso'/'aso'` |
| Assessment | The audio is correct; the *recognizer* writes the American spelling of the same element (`caesium`/`cesium` are both standard), repeats a word, or garbles an acronym. The gate compares tokens literally, so these are reported as defects and the build is refused. Run 52452068537 shows the same class for a proper noun ("Sheikh" heard as "Jake"). |
| Status | **OPEN, and deliberately not patched at the end of this session.** Accepting a variant means deciding, with evidence, which recognizer disagreements are surface and which are meaning. That is a policy change to a production gate; it needs its own verified run, not a speculative late edit. Recorded in `reports/KNOWN_LIMITATIONS.md`. |

## RC-5 UPDATE — documentary discovery is curated-topic-bound

A documentary on "the physics of how a caesium atomic clock defines the second"
never gets sources: `gdelt=0` (no 7-day news coverage for an evergreen physics
topic) and `leads=0` (the curated catalogue only has `japan`, `cargo ships`,
`hubble`). Run 52452366198 on a curated topic got past research; run 52454701053
on the arbitrary topic failed at 2 sources. This is a product limitation, not a
crash: the gate refuses to render an unsupported dossier. Adding a keyless
academic discovery provider (e.g. Crossref) is the obvious next step and is
recorded as such rather than half-built.

## Cross-cutting observations

- **A neutral "skip" hides a dead pipeline.** The news workflow reported success
  for days while producing nothing. Acceptance must key on artifacts, not on
  exit status.
- **Instructions and validators drifted apart.** RC-3 (and the same shape in the
  documentary prompt) shows a prompt and the gate that judges it were written
  independently. Every Hinglish instruction should carry an example line that
  the gate accepts — now pinned by tests.
- **The narration engine is not the bottleneck.** `narration-duration-acceptance`
  run 52367422910 synthesised and independently verified real narration for
  English, Hindi and Hinglish at 1, 5, 10, 15, 20 and 30 minutes (all jobs
  passed, 4h49m wall clock). Long-form narration at 30 minutes is
  production-verified; the failures are in script/assembly paths.
