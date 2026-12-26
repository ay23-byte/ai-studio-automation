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

### RC-5 — Narration phrase QA blocks General Shorts on ASR spelling noise  *(diagnosed, not patched)*

**Symptom.** Scheduled GS failures, run 51935037411:
`Independent narration phrase QA failed: unresolved=[6, 8, 12, 16]` with samples
`expected='...फ़ील्ड...' observed='...फील्ड...'`,
`expected='इनमें ...' observed='इन में ...'`.

**Analysis.** The flagged differences are **not mispronunciations**. Each is one
of three decoder conventions: nukta drop on an unseeded loanword, word
join/split, and `ण`/`न` variation. `src/narration_phrase_qa.py` is deliberately
built as a curated allow-list ("Attested same-lexeme spellings, not a general
nukta-stripping rule", 97 seeded spellings + a loanword skeleton scoped to
curated vocabulary) because Devanagari contains real minimal pairs
(`राज़`/`राज`, `क़मर`/`कमर`). The gate is therefore correct **per instance** and
structurally losing: open-vocabulary ASR out-produces the seed list, so every new
Hindi build can block on a word nobody has seeded yet.

Two genuine defects were found and deliberately **not** patched here:

1. **The escape hatch is inert in production.** `src/narration_secondary_asr.py`
   implements `bounded_rescue`: an independent CTC recognizer, blind to the
   reference text, confirming near-misses (≤2 edits, ≥5 tokens) with WER = 0.
   It is reached only when `STUDIO_LOCAL_HINDI_CTC_MODEL` and
   `STUDIO_SECONDARY_RESCUE=bounded-v1` are set, and those are set **only** inside
   `core/production_speech.py`'s calibration scope (`_settings(...)`, line 210) —
   not on the build path that failed. The designed mitigation for exactly this
   failure class never runs in production.
2. **Boundary reconciliation is all-or-nothing.** `word_boundary_v1` fires only
   if the entire phrase's canonical character streams match, so one unseeded
   variant disables it phrase-wide and the traceback invents phantom
   `extra`/`substitution` edits (`extra:''->'इन'`), inflating the reported
   defect count over a single real difference.

A local-window version of (2) was implemented and **reverted** in this audit: it
passed the intended case but broke five existing safety tests —
`test_same_inflection_spelling_never_collapses_nasal_contrast`,
`test_infinitive_segmentation_is_contextual_never_blanket_joining`,
`test_hyphen_word_split_merge_both_directions` — because it did not carry their
deliberate guards (the `ने` ergative/infinitive ambiguity and the hyphen-only
restriction). Shipping it would have weakened a hardened QA module to silence a
symptom, so the finding is recorded instead. Correct remediation: provision the
secondary CTC model on the build path (1), and if (2) is revisited, it must
inherit `word_boundary_v1`'s guards rather than restate them.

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
| GS/Hindi narration throughput | engineering | RC-5 remediation (provision secondary ASR on the build path) |
| Schedule latency | GitHub | RC-2; `schedule` is advisory, cadence guarantees need a dispatch fallback |
