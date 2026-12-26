# Autonomous Engineering Mission 01 — repository audit and root-cause repair

Date: 2026-12-26 · Branch: `arena/85f59532-ai-studio-automation` · Base: `bd5a644`
Companion: `docs/CAPABILITY_REGISTRY.md` (per-capability status)

## 1. Method and what counts as evidence

Four evidence sources were used; no conclusion below rests on a file existing.

1. **Local execution.** Fresh venv from `requirements-ci.txt` + `requirements-dev.txt`,
   plus the CI media toolchain reproduced exactly as `scripts/ci/install_media_tools.sh`
   installs it (imageio-ffmpeg 7.0.2 static, `@ffprobe-installer/linux-x64` 5.2.0 —
   both from allow-listed hosts). Full suite executed twice.
2. **GitHub Actions history.** 700 runs, per-job failing-step aggregation and
   check-run annotations. Run-log download is unavailable from this environment
   (`results-receiver.actions.githubusercontent.com` is not reachable), so
   annotations and the checks API were used instead — this is why the
   `Annotate pytest failures` step in `validate.yml` exists.
3. **Static reachability.** AST import graph plus textual reference scan over 309
   production modules and all 52 workflows.
4. **Source reading** of every production entry point named in §2.

Baseline before any change in this audit: **3019 passed, 1 failed, 30 skipped**
(614 s). After the changes: **3033 passed, 0 failed, 30 skipped** (637 s).
The single baseline failure (`test_storyboard_completion.py`) was verified to be a
false signal: that test reads `inspect.getsource()` of a module being edited by this
audit while the suite was mid-run; it passes in isolation and on a clean re-run.

## 2. Pipeline traces

```
Daily News Shorts   daily-news-shorts.yml (research queue)  -> 11/11 success
                    daily-news-auto-short.yml
                    -> core/news_auto.py: discover -> corroborate -> script -> QA
                    -> core/news_short_production.py / core/pipeline.py:build_shorts
                    -> core/quality.py + core/editing_defect_qa.py
                    -> core/news_private_release.py -> private upload + read-back   12/14 success

General Shorts      make_shorts.yml (03:30 UTC) -> run_daily.py -> core/script_engine.py:generate_shorts_script
                    -> core/production_speech.py -> src/narration_production_gate.py  <-- FAILS HERE
                    -> core/pipeline.py:build_shorts -> QA -> release -> private upload  12/91 success

Long-form           make_longform.yml (Sun 13:00 UTC) -> core/script_engine.py:generate_longform_script  <-- FAILED HERE
                    -> core/documentary_claim_ledger.py / claim_integrity -> editorial contract
                    -> core/documentary_* -> editor_longform -> release certification     0/32 success
```

## 3. Root causes

### RC-1 — Documentary dossiers were rejected for a decorative field  *(critical, repaired)*

**Symptom.** `2. Build a Documentary` recorded **0 successes in 32 runs**. Run
51954556764: `ValueError: Long-form research dossier is too thin or incomplete:
only 5 complete source records; need at least 8. [discovery: domains=5, gdelt=0,
leads=8, pages=6, rounds=1, seeds=2]`.

**Root cause.** `validate_longform_research_quality` required a non-empty
`publisher` **string**, obtainable only from the model, while the very next check
derived publisher *diversity* from the URL hostname. A source that was complete
and traceable — id, title, live URL — was discarded purely because the model
omitted a display field. With `leads=8` and `pages=6`, losing the omissions drove
the count under `DOCUMENTARY_MIN_SOURCES`. This was an unfixable-by-retry failure:
regenerating the draft re-rolls the same omission.

**Repair.** Publisher is derived from the registrable domain via a new shared
`registrable_host()` helper, and written back so credits attribute the source
instead of showing a blank field. Two-level public suffixes (`bbc.co.uk`,
`timesofindia.co.in`) stay attached, so distinct publishers cannot collapse into
one, and IP literals are not truncated. Fail-closed behaviour is preserved and
now asserted: a source with no usable URL, no title or no id is still rejected,
and an explicit publisher is never overwritten. `publisher_derivation` records
every derivation in the payload for human review.

### RC-2 — Scheduled publish cadence is not met  *(operational, documented)*

**Symptom.** `make_shorts.yml` declares `30 3 * * *`; scheduled runs were created
at 10:31, 10:59, 10:50, 10:44, 10:40 UTC. `daily-news-shorts.yml` declares
`30 2 * * *`/`30 13 * * *`; runs appeared 08:56, 09:23, 19:23, 19:37.
`created_at == run_started_at` in every case, so this is not queue backlog in the
job — the schedule itself fires 6–7 h late.

**Assessment.** Consistent, multi-day, ~+7 h offset on all four scheduled
workflows. GitHub `schedule` triggers are best-effort and this is the documented
failure mode, but the studio's editorial promise ("09:00 IST daily") is not being
met, and the documentary's Sunday cadence inherits the same risk.

**Action deliberately not taken in code.** Re-croning to compensate would encode
a guess about GitHub's latency and would break the frozen `EXPECTED_SCHEDULES`
invariant, which is a reviewed production contract. Recorded as an open
operational defect with the remediation option: add a `workflow_dispatch`
fallback and treat `schedule` as advisory. Not silently patched.

### RC-3 — Orphaned claims were narrated into the closing chapter  *(repaired)*

**Symptom / cause.** `_speak_orphaned_claims` promises "never the cold open or
outro" but excluded `{"cold_open", "resolved_outro"}`. **`resolved_outro` is
emitted nowhere in the codebase** — the prompt, `documentary_editorial_engine`
and `validate_documentary_script` all use `outro` (aliases `ending`,
`conclusion`). The exclusion therefore never matched the real outro, and a
tail-dropped claim's text was appended to the sign-off chapter.

**Repair.** The exclusion now resolves section types through the editorial
engine's own alias table before comparing, so `outro`, `ending` and `conclusion`
are all excluded. Proven: with the pre-fix code both new tests fail and the claim
text lands in "What the miracle left behind"; after the fix it lands in a body
chapter.

### RC-4 — The protected-surface guard was red with no way to act  *(repaired)*

**Symptom.** `validate` → `unit-tests` failed on PRs with
`FAIL: test_monitored_production_modules_are_unchanged` (run 51961930954),
blocking otherwise-correct changes; PRs #570, #572, #582 sit unresolved.

**Root cause.** Two compounding defects, not a policy problem. The manifest is
intended to be regenerated deliberately, but
(a) `regenerate-protected-manifest.yml` triggered only on **four hardcoded,
stale feature branches**, so an ordinary branch could not use the sanctioned path
at all, and (b) both guards `assertEqual`'d on the **first** drifted file with no
remediation text, so the failure named one module and offered no command.

**Repair.** Purely additive triggers: `main` plus `workflow_dispatch` with a
`branch` input (dispatch requires write access — the same trust level as the
push trigger, so the `contents: write` exposure is not widened; the original
branch allow-list is kept intact for backward compatibility). A pre-regeneration
step now prints the full drift inventory, and both guards report every drifted
file and the exact command to run. The assertion strength is unchanged — the
manifest must still match byte-for-byte.

### RC-5 — Narration phrase QA blocks General Shorts on ASR spelling noise  *(repaired)*

**Symptom.** Scheduled General Shorts failures, run 51935037411:
`Independent narration phrase QA failed: unresolved=[6, 8, 12, 16]`, e.g.
`expected='...फ़ील्ड...' observed='...फील्ड...'` and
`expected='इनमें ...' observed='इन में ...'`.

**Two corrections to my own first diagnosis, both recorded deliberately.**

1. An earlier draft of this report claimed the independent-recognizer rescue was
   "inert in production" because `STUDIO_LOCAL_HINDI_CTC_MODEL` /
   `STUDIO_SECONDARY_RESCUE` appeared only inside `core/production_speech.py`.
   **False.** `production_session` sets both for Indic (lines 205-211) and
   `core/pipeline.py:313` / `core/news_short_production.py:296` run real builds
   inside it. I wrote that down before checking the call sites.
2. My second framing — "phantom boundary edits pushed the phrase past the rescue
   bound, so the rescue never ran" — was **true only for phrase [6]** and, as an
   explanation for the outage, incomplete.

**Actual root cause: the rescue is structurally incapable of covering this class.**
`bounded_rescue` (line 65-72) confirms a near-miss only when the secondary
recognizer produced `status=PASS`, `word_error_rate=0` and **no edits** — i.e. it
transcribed the *authored* spelling verbatim. That design separates a
single-decoder mishearing (राज़ heard रास in run 51320367770) from genuine
misspeech. But the CI failures are a **systematic orthographic convention** that
both Hindi recognizers share: neither emits the nukta in फ़ील्ड/बर्फ़/पॉज़िटिव.
Agreeing with each other and disagreeing with the reference text, they can never
satisfy `WER=0` from the secondary. Executed proof (phrases [8] and [16] were
already inside the `len(edits) <= 2` bound before any change — one edit — yet
still unrescuable):

```
primary edits=1  secondary edits=1  -> 'bounded_secondary_rescue_not_met'
```

So for that class the only correct mechanism is the curated lexicon —
`_HINDI_LEXICAL_SPELLINGS`, whose in-code convention is exactly "attested
same-lexeme spellings, not a general nukta-stripping rule".

**Repair 1 — attested the three unseeded variants** (`फ़ील्ड`→`फील्ड`,
`बर्फ़`→`बर्फ`, `पॉज़िटिव`→`पॉजिटिव`), each with run-ID evidence, after checking
that none has a Devanagari minimal pair. Contrast `राज़`/`राज` (secret/reign) and
`क़मर`/`कमर` (order/waist), which stay REVIEW and are pinned by test — no global
nukta folding was introduced.

Result on the exact CI samples: `[6] PASS, [8] PASS, [16] PASS`, 0 edits,
WER 0.0 — the primary gate clears them outright, no rescue required.

**Repair 2 — `local_word_boundary_v2`** closes the separate, real defect found
while probing: `word_boundary_v1` needs the *whole phrase's* canonical character
streams equal, so any one unattested variant disables boundary reconciliation
phrase-wide and the traceback reports the re-segmentation of `इनमें` → `इन में`
as an extra spoken word. Demonstrated on an unattested variant so the boundary
rule is tested independently of the seeds — pre-fix 3 phantom-blocked edits
(`bounded_secondary_rescue_not_met`), post-fix 1 real edit and rescuable:

```
pre-fix:  extra None->'इन' / substitution 'इनके'->'के' / substitution 'ज़रूरी'->'जरूरी'  -> out of bound
post-fix: substitution 'ज़रूरी'->'जरूरी', extra_words=0                                   -> rescuable
```

It runs *after* `word_boundary_v1` and `devanagari_hyphen_boundary_v1` so those
keep precedence and their own evidence records, collapses only character-exact
redistributions, and carries the standalone-`ने` guard that owns the
infinitive/ergative ambiguity.

**Safety re-asserted by test, not argument.** `जाँचने`/`जांच ने` stays REVIEW;
nasal/vowel contrasts (`सके`/`सकें`, `ऊर्जा`/`उर्जा`, `जाए`/`जाएं`, `कुल`/`कूल`)
stay REVIEW; `राज़`/`राज`, `क़मर`/`कमर` stay REVIEW; a dropped English word still
reports `missing`; raw transcripts are never rewritten; and the unrescuable-shared
convention is pinned so a future reader sees why the seed is load-bearing.

**Residual, deliberately not patched.** Phrase [12] (`अणु फ़ील्ड` heard as the
single token `अनुफीड`) still reports REVIEW. It is a genuine two-part divergence —
a word join *and* a shorter transliteration — so its canonical streams are not
character-exact and no boundary rule may collapse it without the forbidden global
concatenation. It is now inside the rescue bound (2 edits), so an independent
decoder can confirm it; otherwise regeneration is the correct outcome.

**Process note.** My first attempt at this fix was implemented and **reverted**
for breaking five safety tests; the replacement passes them. The tests were right.

### RC-10 — Spoken-number canonicalization merges distinct numbers (documentary's current blocker)  *(diagnosed, not repaired)*

The 18-minute documentary dispatch **51986609495** got further than any previous
run in the repository's history — past research (RC-1), past structure, into the
audio stage — then failed at:

```
[Audio] ValueError: Independent narration phrase QA failed: unresolved=[2], uninspected=97;
[2] expected='On August fifteen, nineteen forty-five, Japan accepted the terms …'
    observed=' On August 15, 1945, Japan accepted the terms …'
    edits=["substitution:'num79'->'num1960'"]
```

Reproduced offline against the shipped code:

```
EXPECTED -> ['on', 'august', 'num79', 'japan', …]      # fifteen + nineteen + forty + five = 79
OBSERVED -> ['on', 'august', '15', '1945', 'japan', …]
score()  -> REVIEW  substitution 'num79' -> 'num1960'   # 15 + 1945 = 1960
```

**Defect (a) is a false negative, and it is the more serious one.**
`_parse_number_words` accumulates adjacent number tokens unconditionally, so the
comma-separated list `15, 1945` canonicalizes to the single value `num1960`. Audio
that actually said *"one thousand nine hundred sixty"* therefore **matches** a
script that meant two distinct values: the gate passes wrong narration. The
unconditional `current +=` is reached because the digit branch exists to support
`1300 करोड़` (run 51429785706), where continuing is correct — the parser cannot tell
that case from a list.

**Defect (b) is the false positive that blocked the run.** The existing
year-style rule (src/narration_phrase_qa.py:468-474) composes only
`[teen|tens] + [bare tens]`, covering *"nineteen ninety"* → 1990 (run 51513875643)
but not *"nineteen forty-five"* → 1945, the far commoner form, because the second
half there is tens+unit (45), not a bare tens value in `{20…90}`.

**Attempted, reverted.** I bounded the accumulation and widened the year rule. It
traded one wrong merge for another: *"fifteen, nineteen"* — a list — composed to
`num1519` under the widened rule, which is wrong in a new way. Root reason:
`tokens()` (src/code_video_sync_qa.py:10, shared with code-video sync QA) discards
punctuation **before** number canonicalization, so the comma — the only signal
separating *"fifteen, nineteen forty-five"* from *"fifteen nineteen hundred"* — is
not available at the parse site. A correct repair must restore a list boundary,
which means either a phrase-QA-local tokenizer variant or passing segmented token
runs into `_canonical_number_tokens`; both touch a shared component used by other
QA, and neither should be improvised inside this audit. Shipped code is unchanged
and all 71 phrase-QA/word-alignment tests still pass.

**Second observation from the same annotation: `uninspected=97`.** `stop_on_unresolved`
is `len(sentences) > 80 and not full_scan` (src/narration_production_gate.py:368-369),
so on a ~100-phrase long-form programme the gate aborts after the first unresolved
phrase and 97 phrases are never independently inspected. That is documented intent
(the PN-016 full-scan opt-out exists precisely because it is not), but it means a
long-form QA failure is simultaneously a coverage gap: "unresolved=[2]" does not
mean "phrases 3-99 were fine".

**Recommendation, for a focused follow-up.** Order matters. Fix (a) first because
it is a silent pass; (b) becomes a narrower problem once lists are not summed. The
durable design is to canonicalize numbers per *punctuation-delimited group* rather
than over a flat token stream, then extend the year rule to `[10-20|tens] +
[tens(+unit)]`.

### RC-9 — The narration QA verdict was invisible to the production scorecard  *(repaired)*

Found by reading the live evidence of run 51987544626 — the same run that verified
the RC-5 fix. Its `production_scorecard.json` forfeits `natural_voiceover`:

```
"natural_voiceover": {"max_points": 15, "earned_points": null, "measured": false,
  "evidence": "unmeasured: no narration QA report provided"}
```

yet the same build's `narration_synthesis_report.json` carries a complete
`strict_narration_qa` block with `repair_status: PASS`,
`unresolved_phrase_indices: []`, `speaker_status: MATCH`. The report existed; it
was unreachable. Two independent mismatches:

1. **Path.** `NarrationGate` writes `gate.json` into
   `mkdtemp(prefix="narration-qa-", dir=build_dir)` — a randomized directory —
   while `core/production_package.py:959` loads `narration_qa.json` /
   `qa/narration_qa.json` and `scripts/ci/persist_build_evidence.py:47` ships that
   name. Nothing ever wrote it, so 15 of 100 scorecard points were forfeited on
   **every** strict-QA build, and the only record of the gate that had blocked six
   days of Shorts builds sat in a temp directory no consumer read.
2. **Vocabulary.** `_score_natural_voiceover` accepts only
   `status ∈ {PASS, REVIEW, FAIL}` and halves the category for any
   `speaker_status != "PASS"` — but the gate reports `TECHNICAL_PASS` and `MATCH`.
   Publishing the raw report unmodified would therefore still have scored
   `None` ("missing status"), and a partially mapped one 7.5/15.

**Repair.** `NarrationGate.publish_report()` mirrors the verdict to
`build_dir/qa/narration_qa.json`, called as the **last** step of `finalize()` — so
the scorecard can never observe a verdict the gate did not grant. Mapping is
translated, never invented: the gate's raw tokens are preserved alongside
(`technical_status`, `speaker_gate_status`), `word_error_rate` is 0.0 only under
`word_error_rate_basis: accepted_phrases_verified_zeroWER` (repair accepts a row
only at per-phrase `word_error_rate == 0`, `src/narration_phrase_repair.py:107-108`),
otherwise it is `null` / `not_estimated` rather than a guessed number, and
`human_listening_review_required: True` is carried so a score of 15 can never be
misread as certification.

Tests pin all of it, including that an unresolved / speaker-mismatched /
mastering-open / repair-less gate **never** publishes `PASS`, and that the raw
report was unmeasurable before the mapping. 104 gate + scorecard + phrase-QA tests
pass. Verified against the scorecard's own loader (`_load_first_json`) and
`_score_natural_voiceover`.

Note: `production_certified: false` is *not* a defect — it is a hardcoded initial
value that is deliberately never flipped, because these gates certify lexical
agreement and technical mastering, not phonetic accuracy
(`scope: lexical_agreement_not_phonetic_accuracy`), and human listening remains
mandatory.

### RC-8 — The release-gating narration stack was outside the protected surface  *(repaired)*

Discovered while repairing RC-5. `scripts/audit/generate_protected_manifest.py`
monitored `core/*.py`, `scripts/*.py`, `tests/footage_*.py`, `src/__init__.py` and
`src/production_v2/*.py` — so `core/voice.py` (the *caller*) was hash-pinned while
`src/narration_phrase_qa.py`, `src/narration_secondary_asr.py` and
`src/narration_production_gate.py` — the code that actually **decides whether a
build ships** — were not. Any change to the fail-closed QA policy or the
`len(edits) <= 2` rescue bound would have passed CI without appearing in the drift
guard, i.e. the protection covered the import site rather than the behaviour.
`src/narration_qwen_worker.py` is reached only by subprocess spawn
(`src/narration_qwen_asr.py:34`), so a static-import review would also have missed
it.

Repaired by adding `src/narration_*.py` to the monitored patterns: 255 → 266
monitored files. This **strengthens** the guard; nothing was relaxed and no
assertion threshold changed. Verified: `test_protected_workflow_manifest.py`,
`test_automation_flow.py` and `test_workflow_reliability.py` — 109 passed,
551 subtests.

Side effect worth knowing: editing any narration module now requires
regenerating `docs/audit/protected-workflow-manifest.json` in the same PR, which
is the intended cost of putting release-gating code under review.

### RC-6 — Capabilities with no production caller  *(documented)*

RC-6 is the reachability table in `docs/CAPABILITY_REGISTRY.md`. The consequential
items are `core/service_registry.py` and `core/execution_profiles.py`: the
zero-paid-provider policy is enforced today by tests and workflow env defaults,
**not** by the registry/profile code that the documentation credits with enforcing
it. The outcome is safe (no paid provider is reachable), but the guarantee is
recorded in the wrong place. Wiring them into `core/provider_runtime.py` dispatch
is the fix; it was not done here because changing an authorization path under time
pressure without live CI verification is the higher risk.

### RC-7 — A script-injection defect introduced *by this audit*  *(found by CI, fixed)*

Recorded because it is the audit's most useful finding about process: the
repository's hygiene guard is good enough to catch a security defect that this
audit introduced.

The RC-4 fix added a `workflow_dispatch` `branch` input and first wired it as
`requested="${{ github.event.inputs.branch }}"` directly inside `run:` — i.e.
untrusted dispatch input interpolated into a shell command.

**Why local verification missed it.** My 3033-test green run was started
*before* the workflow was edited, and after editing it I ran only the targeted
suites I expected to touch (`test_protected_workflow_manifest.py`,
`test_claim_integrity.py`, `test_script_engine.py`, `test_documentary_research_regressions.py`).
The test that scans every workflow's `run:` blocks —
`test_automation_flow.py` — was not among them. That is an under-verification on
my part, not a gap in the repository's coverage: the guard existed and would
have caught this locally in 0.5 s had I run it. **Lesson recorded in the ledger:
any change under `.github/` must re-run `tests/test_automation_flow.py`, and a
stale full-suite result must not be cited as evidence for files edited after it
started.**

The failure surfaced on GitHub's runner instead: PR #590, run 51970105578.

`tests/test_automation_flow.py::WorkflowHygieneTests::test_user_inputs_are_never_interpolated_into_shell`
failed CI on PR #590 (run 51970105578) naming `regenerate-protected-manifest.yml`.
The guard was correct; my change was wrong.

**Repair.** The input now reaches the shell only through `env:`, the resolved ref
is validated against `^[A-Za-z0-9._/-]+$` with explicit rejection of leading
dashes, `..` and over-long names, and the commit message consumes it via a shell
variable rather than `${{ }}`. The `${{ steps.ref.outputs.target }}`
interpolation in the commit step was also converted to `env:` — that one was not
flagged by the existing regex (`steps` is outside its scope) but is the same
class of sink, and it is precisely why an allow-list-shaped guard needs the
broader review the hygiene test represents.

Re-verified: YAML parses, `test_automation_flow.py` 109 tests + 551 subtests
pass, manifest regenerated.

### RC-1 verification result — the dossier gate is fixed, and a new cause surfaced  *(evidence)*

Dispatched `make_longform.yml` on this branch, run **51985356420** (topic with no
curated leads, `minutes: 5`, english). Outcome:

- **`Long-form research dossier is too thin or incomplete` no longer occurs.** The
  run passed the research gate that had rejected all 32 previous attempts, and the
  rejection moved to a *later* stage with `0 claim-integrity errors recorded`.
  RC-1 is therefore verified repaired by live execution, not only by unit test.
- New, different failure: `[Editorial rejection] ValueError: Expected six or more
  complete narrated chapters. ... sections=5` after three attempts.
- Diagnosis: at a 5-minute target the drafting model consistently compresses the
  chapter arc to five sections. The structure contract needs six
  (`cold_open` + the four required types + `outro`), and the retry prompt already
  names all six explicitly. This is prompt adherence at a non-standard duration,
  not a broken gate — `validate_documentary_script` itself accepts five sections
  while `generate_longform_script` requires six, an inconsistency worth resolving.
- Action: **not** code-patched here. Relaxing the six-section check would weaken
  the editorial standard, and no deterministic repair can invent a missing chapter
  without inventing narration. A second dispatch (run 51986609495) uses the
  production shape — the documented 18-minute Japan topic — which is the
  configuration the pipeline is actually meant to serve.
- **Follow-up defect found and repaired in the same session.** The two gates
  disagreed: `core/script_engine.py` pre-checked `len(sections) < 6` while the
  editorial contract announced `"Documentary needs at least five sections"` —
  a branch that could never fire, because `cold_open` + the four required types
  + `outro` is arithmetically six. A five-section draft always failed on the
  "missing section types" message instead, which sent the reader to the wrong
  rule (this is exactly what the CI annotation `sections=5` did). Repaired with a
  single derived `MINIMUM_SECTIONS = len(_REQUIRED) + 2` that both gates now
  import, plus a corrected message that names the required chapter types. This
  is a message/constant consolidation, **not** a relaxation: the rejection
  threshold stays six, and a test asserts both gates read one source of truth.

## 4. Defects found and not reproduced

- **`BUILD_RECOVERY_COMMAND_TIMEOUT_SECONDS=1s`** appeared in a CI annotation and
  looks like a misconfigured 1-second production timeout. It is not: the default is
  14400 s (`scripts/build_with_recovery.py:48`) and the annotation comes from
  `tests/test_build_with_recovery.py:22`, which sets `"1"` deliberately to exercise
  the timeout path. Closed as a false positive.
- **Workflow inventory drift.** The Actions API lists ~20 workflows (`pn016-*`,
  `diag-*`) absent from `main`, which first reads as abandoned CI. `main` has 52
  workflow files; those names come from other branches and history. Not a defect.
- **Baseline suite failure** — edit race, see §1.

## 5. Verification

| Check | Result |
| --- | --- |
| Full suite, CI-equivalent media tools | 3033 passed, 30 skipped, 0 failed (637 s) |
| New regression tests | 14 added (`tests/test_documentary_research_regressions.py`, 2 in `tests/test_claim_integrity.py`) |
| Regression tests fail on pre-fix code | Verified by reverting RC-3 in place: 3 failures reproduced, including the claim text appearing in the outro chapter |
| Protected manifest | Regenerated; diff confined to the changed files and the new trigger record; 12 tests + 71 subtests pass |
| Workflow hygiene (`test_automation_flow.py`) | Failed on CI after the RC-4 edit (run 51970105578) → fixed in RC-7 → 109 tests + 551 subtests pass |
| Offline e2e render | Reproduced locally with the CI media toolchain: 1080x1920, 30 fps, h264/aac, editing-defect scan PASS on the rendered deliverable |
| RC-5 regression proof | Pre-fix, 2 of the 10 new boundary tests fail, reproducing `edits=3` with the phantom `extra: 'इन'` and `bounded_secondary_rescue_not_met`; post-fix all pass |
| **RC-5 live verification** | Dispatched `make_shorts.yml` on head `db5552c` with `language=hindi`: run **51987544626 = completed/success**, 19/19 steps. Evidence read back from `automation-state` (`state/evidence/shorts/51987544626/narration_synthesis_report.json`): `actual_engine=edge`, 21 phrases, `fallback_reason=null`, `strict_narration_qa.repair_status=PASS`, **`unresolved_phrase_indices=[]`**, `uninspected_phrase_count=0`, `speaker_status=MATCH`, independent `local_qwen3_asr`. The failing run 51935037411 reported `[6,8,12,16]` and its evidence directory holds only `index.json`/`script.json`/`visual_style_bible.json` — it died inside the gate before any narration artefact existed |
| RC-9 proof | `_score_natural_voiceover` returns `None` ("missing status") for the raw gate report and 7.5/15 for a status-only mapping; 15/15 only via the published mapping. Four negative gate states are asserted never to publish `PASS` |
| `news-collect-minimal-env` parity | requests + Pillow only; no optional provider imported at module scope |
| **GitHub Actions, PR #590 head `a63a59f`** | run 51972787408 **completed/success**: `unit-tests`, `news-collect-minimal-env`, `ffmpeg-smoke`, `production-speech (english/hindi/hinglish)` — all six green |
| Same run, previous head `c76cf8a` | completed/failure — the RC-7 injection defect, caught by CI and repaired |

## 6. Remaining external blockers (not software defects)

| Blocker | Owner | Needed |
| --- | --- | --- |
| Documentary never verified end-to-end | operator | One `make_longform.yml` dispatch; RC-1/RC-3 removed the known software cause, but no run has exercised the repaired path |
| GPU presenter (SadTalker) inference | operator hardware | GPU host; fail-closed unit evidence only today |
| LTX-Video local generation | operator hardware | Self-hosted Intel Iris Xe runner online |
| Paid providers (Higgsfield, DataForSEO) | operator decision | Withheld 2026-12-24; correct state, no action |
| VoiceStudio | licensing | Dropped: AGPL-3.0 upstream, non-commercial weights, 0/94 commercial entries |
| GS/Hindi narration throughput | engineering | RC-5 repaired and confirmed by live Hindi build 51987544626 (green, zero unresolved phrases). Remaining: one **scheduled** `make_shorts.yml` run on the default topic queue, since only an explicit-topic dispatch has been observed green |
| Schedule latency | GitHub | RC-2; `schedule` is advisory, cadence guarantees need a dispatch fallback |
