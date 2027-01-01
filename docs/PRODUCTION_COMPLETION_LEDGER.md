# Production completion ledger

One entry per completed task: root cause, files, pull request, tests, CI result, end-to-end
result and remaining limits. Statuses use the vocabulary in
`docs/PRODUCTION_READINESS_AUDIT.md`. An entry is never marked beyond what was demonstrated.

## Phase 0 — groundwork (PR #198, merged as `57d7081`)

| Task | Root cause | Status |
|---|---|---|
| Long-form chapter drift | Slate budget ignored the presenter intro | CI VERIFIED (unit tests); offline render showed 0.0 s drift |
| Audio clipping check never fired | Pattern never matched FFmpeg `astats` output | CI VERIFIED |
| Credit slate counted as black/silent video | QA measured the whole file instead of the body | CI VERIFIED |
| 22 tests never ran in CI | pytest-style tests were not collected by `unittest` | CI VERIFIED (`validate` runs pytest) |
| English narration always sent for translation | Missing `needs_translation` check | CI VERIFIED |
| Remakes of already-uploaded topics | Pre-ledger uploads were not consulted | CI VERIFIED |
| Single guarded publish path, duplicate ledger, state branch, health check | New capability | UNIT TESTED; **not verified on Actions or against YouTube** |

Validate run on `main`: 43312611000, both jobs green.

## Phase 1 — stabilization

Pull request: [#199](https://github.com/ay23-byte/ai-studio-automation/pull/199). Results are in
the table at the end of this section.

### 1.1 Daily news collection crashed on a missing voice package (brief 3A)

* **Problem:** scheduled run 43305710825 failed with `ModuleNotFoundError: No module named 'edge_tts'`.
* **Root cause:** `core/voice.py` imported the optional Edge TTS package at module level. The
  collect workflow installs only `requests` and `Pillow`, and its test glob picks up
  `tests/test_news_language_voice.py`, which needs `core.voice` only for voice *selection*.
  Reproduced locally in a virtualenv with those two packages (109 tests, 1 import error).
* **Fix:** the package is loaded when speech is synthesised. A missing package raises
  `VoiceProviderUnavailable` with the install command, is not retried per voice or per attempt,
  and the cascade moves on to the offline voice with the reason written to
  `narration_synthesis_report.json`. If no provider exists at all, narration stops with one
  actionable message. `run.py doctor` reports the narration provider. The workflow keeps its
  minimal install; no heavyweight package was added and no test was removed.
* **Also fixed:** the narration report named the configured voice even when a fallback voice
  had spoken; it now records the voice actually used.
* **Files:** `core/voice.py`, `core/health.py`, `.github/workflows/daily-news-shorts.yml`,
  `.github/workflows/validate.yml`, `tests/test_optional_voice_provider.py`.
* **Regression tests:** import and voice selection with the package blocked (child process);
  every `test_*news*.py` module imports with only the collect workflow's packages; no per-voice
  retry for a missing package; fallback reason recorded; no-provider failure; workflows that
  render narration install the provider. New CI job `news-collect-minimal-env` runs the news
  tests in the exact minimal environment on every pull request.
* **Rollback:** revert the commit; no data or schema change.
* **Status:** UNIT TESTED locally (135 news tests pass with only `requests` + `Pillow`).
  CI VERIFIED on the pull request (`news-collect-minimal-env` job). The scheduled workflow
  itself is re-run after merge.

### 1.2 Gemini reliability (brief 3B)

* **Problem:** three call sites answered the same questions differently.
* **Root causes:** two different hard-coded fallback lists (`core/config.py` and
  `core/news_shorts_writer.py`); an invalid key looked like any rejected request, so the news
  writer tried every model with the same dead key; the news writer used fixed 10/30/60 s waits
  without jitter; a non-JSON HTTP body escaped as a raw decoder error; nothing recorded which
  model served a request; the visual check turned a retired model id into an "error" for every
  shot instead of using the next model; an unset repository variable (empty string) could
  remove all fallbacks.
* **Fix:** `core/gemini.py` holds the policy once: the only default model ids, validation of
  ids before they reach a URL, failure classification (invalid key, unknown model, rate limit,
  server error, transient, bad request, network, malformed), bounded backoff with jitter under
  a hard cap, `Retry-After` in seconds or HTTP-date form, and a usage record
  (`output/logs/llm_usage.jsonl`, no prompts, no keys). All three call sites use it. Generated
  scripts carry a `generation` block naming the provider and model. An invalid key stops at
  once with the secret to fix. `run.py doctor` validates the configured chain.
* **Files:** `core/gemini.py` (new), `core/config.py`, `core/script_engine.py`,
  `core/news_shorts_writer.py`, `core/visual_semantics.py`, `core/llm.py`, `core/health.py`,
  `tests/test_gemini_policy.py`, `tests/test_news_gemini_fallback.py`,
  `tests/test_news_shorts_writer.py`.
* **Existing tests changed, and why:** `tests/test_news_shorts_writer.py` asserted exact sleeps
  of 10/30 s and the writer's private two-model default. Jitter is now part of the delay, so
  those tests pin jitter to zero and keep the same assertions; a new test asserts the jitter
  itself. The default-list tests now assert the shared chain and still assert order and
  de-duplication with explicit lists. No assertion was removed.
* **Limits:** all HTTP is mocked; **no real Gemini request was made**. Nine workflows still pin
  model ids in YAML. The news writer still has no non-Gemini fallback provider.
* **Rollback:** revert the commit. The `generation` key in scripts is additive.
* **Status:** UNIT TESTED.

### 1.3 News script draft failures gave no reason (issue #46)

* **Problem:** `/approve-script` failed three times on 2026-11-12 (runs 43220778290,
  43264312306, 43266538505) and the issue comment only said "check the logs".
* **Root cause of the failures:** UNKNOWN. The packet passes the source gate when replayed
  locally; the step ran 3–10 minutes, which points at Gemini availability or draft validation.
  Logs are not reachable from the audit sandbox.
* **Fix (diagnostics, not a behaviour change to any gate):**
  `scripts/draft_reviewed_news_short.py` classifies the failure (packet rejected, credentials,
  provider unavailable, validation failed, configuration), exits with a distinct code, writes a
  redacted `draft_failure.json`, a job summary and an error annotation; the workflow posts the
  category, detail, models tried and next step on the issue.
* **Files:** `scripts/draft_reviewed_news_short.py`, `.github/workflows/news-script-draft.yml`,
  `tests/test_news_gemini_fallback.py`.
* **Limits:** `issue_comment` workflows run from `main`, so this cannot be exercised from the
  pull request. It is verified only when you next comment `/approve-script` after the merge.
* **Status:** UNIT TESTED.

### 1.4 Database and concurrency (brief 3C)

* **Finding:** no defect found. The existing design (transactions, `busy_timeout`, backup before
  migration, JSON-only state branch) held up under new tests.
* **Added:** `tests/test_db_safety.py` (parallel writers, rollback, one ledger row per topic
  under concurrency, backup restore after corruption, backup pruning, idempotent re-init, Git
  ignore rules, no workflow commits a database or media file).
* **Open decision:** `db/studio.sqlite` is still tracked in Git (six historical rows). It was
  not removed because deleting your data needs your authorization.
* **Not verified at the time:** the `automation-state` branch did not exist on GitHub yet.
  *Status update 2026-12-04:* the branch now exists (`ff3d98e`, latest commit
  `state: news run 47260462307`) with `state/publish_ledger.json` and daily-news caches. Its
  ledger records two 2026-11-13 Shorts entries with `youtube_id` and `privacy_status: private`.
  The remote privacy of those videos was **not** re-read during this audit.
* **Status:** UNIT TESTED.

### 1.5 Validate workflow (brief 3D)

* Run 43312611000 inspected: `unit-tests` and `ffmpeg-smoke` both succeeded.
* `validate.yml` gained per-job timeouts, a concurrency group (a newer push to a pull request
  cancels the older run; runs on `main` are never cancelled) and the minimal-environment job.

### Results

| Check | Result |
|---|---|
| Local `pytest tests -q` | 612 passed, 67 subtests (527 before this phase) |
| Local `python -m unittest discover -s tests` | 590 tests OK |
| Local news tests with only `requests` + `Pillow` | 135 tests OK (was: 109 tests, 1 import error) |
| Tracked database unchanged | sha256 prefix `6e3232feda4015cc` before and after |
| Pull-request checks on #199 (first commit `0c67ce8`) | All four passed: `unit-tests`, `ffmpeg-smoke`, `news-collect-minimal-env` (validate run 43318019701) and `unit-and-live-checks` (run 43318021641) |
| `validate` on `main` after merge | Happens after this file is merged; recorded in the Phase 2 entry |
| "Daily news Shorts — research queue" re-run on `main` | Happens after this file is merged; recorded in the Phase 2 entry |

### Carried forward

Job summaries on the remaining production workflows; repository-variable overrides for model ids
in nine workflows; the dead `REPLICATE_API_TOKEN` reference; Node 20 action deprecations; bare
`ffmpeg`/`ffprobe` calls in `core/voice.py`, `core/audio_quality.py`, `core/editor_longform.py`;
review of the seven open pull requests; everything marked NOT VERIFIED in the audit.

### Phase 1 follow-up (recorded in Phase 2)

| Check | Result |
|---|---|
| Pull-request checks on #199 (second commit `0333021`) | All four passed (validate run 43318628501, footage validation run 43318628933) |
| PR #199 | Merged into `main` as `0e2ba44` |
| `validate` on `main` after the merge | Run 43319210500: success, all three jobs (`unit-tests`, `ffmpeg-smoke`, `news-collect-minimal-env`) |
| "Daily news Shorts — research queue" re-run on `main` | **Still pending.** Workflows cannot be dispatched from the audit sandbox (HTTP 403) and no scheduled run had started by 23:07 UTC on 2026-11-12; the next schedule is 02:30 UTC. The fix is covered by the `news-collect-minimal-env` job, but the scheduled workflow itself is NOT VERIFIED |
| Issue #46 `/approve-script` re-run | Not re-run by the owner yet; cause of the three failures remains UNKNOWN |

## Phase 2 — reliability

Results are in the table at the end of this section.

### 2.1 Production runs gave no account of themselves

* **Problem.** A failed or skipped run of `make_shorts.yml`, `daily-news-auto-short.yml` or
  `make_longform.yml` showed a red or green mark and a log. `run_daily.py` exits 0 without
  building anything in three different situations, so "green" did not mean "a video exists".
* **Root cause.** The facts were already written to disk by the pipeline, but nothing collected
  them, and the failure alert was a fixed sentence without a reason.
* **Change.** `core/run_report.py` assembles one report per run from the job row and the
  per-job evidence files; `scripts/write_job_summary.py` writes the GitHub job summary,
  `output/run_report.json` and one run annotation, and always exits 0;
  `scripts/alert_on_failure.py` sends the outcome and reason to the notification channels.
  Outcomes: uploaded, built and upload blocked, built, skipped, failed.
  `core/publish.py` now records whether the stored privacy was actually read back from YouTube
  (`privacy_verified`) so the summary does not assume it.
  `scripts/upload_documentary_artifact.py` leaves `youtube-upload-failure.json` when it refuses
  or fails, so a blocked documentary upload has a stated reason.
* **Honesty rules in the report.** A job is only reported if its build directory exists in this
  run; missing evidence prints "not recorded"; a job marked done without its file is a failure;
  a notification older than the run (default window 3 hours, `RUN_REPORT_SINCE` to set it
  exactly) is never quoted as the reason. The last rule was added after a sandbox check quoted
  an unrelated earlier alert as the reason for a skipped run.
* **Known cosmetic issue.** `core/notify.py` also appends each notification to the job summary,
  so those lines appear above the report table.
* **Status.** UNIT TESTED (`tests/test_run_report.py`, 19 tests), demonstrated on two sandbox
  renders. **NOT VERIFIED on Actions**: none of the three workflows has run since.

### 2.2 Model ids were pinned in workflow YAML

* **Root cause.** Ten workflow files contained model ids (Phase 1 said nine literal plus two
  overridable; the correct split is below): eight as literals and two
  (`news-script-draft.yml`, `news-short-one-click.yml`) as the default of a `vars.` expression.
  Retiring a model meant editing up to ten files.
* **Change.** No workflow contains a model id. Workflows pass `vars.GEMINI_MODEL` /
  `vars.GEMINI_FALLBACK_MODELS` (or the `…_LONGFORM` pair); empty selects a built-in chain.
  The three documentary workflows used a different order (lite model first), so that order
  became the `longform` profile in `core/gemini.py`, selected with `GEMINI_PROFILE=longform`.
  **No workflow's effective model order changed.** The live-validation preflight now checks the
  configured chain instead of one literal id. `run.py doctor` names the source of the chain.
* **Status.** UNIT TESTED (profile tests; a test rejects `gemini-<digit>` in any workflow file).

### 2.3 Action versions, and a latent break in state persistence

* **Problem.** Node 20 actions were being force-run on Node 24 (annotation on run 43319210500).
* **Finding while upgrading.** `actions/checkout` v6 and later keep the credential in a file
  under `$RUNNER_TEMP`, referenced by `includeIf.gitdir`. `scripts/persist_state.py` copied
  `http.*.extraheader` from `.git/config` into its temporary clone, so after the upgrade the
  push to `automation-state` would have been unauthenticated. The same script cloned before
  applying any credential, and it treated *any* `ls-remote` failure as "the branch does not
  exist yet", which would silently start a run with an empty duplicate ledger.
* **Change.** `persist_state.py` takes the credential from `GITHUB_TOKEN` (passed by both
  workflows), or from either checkout layout, and hands it to git through `GIT_CONFIG_*`
  environment variables (never argv, never written to the clone); network commands are retried
  three times with a 180 s limit; an unreachable remote is an error; git output is scrubbed.
  Then the hosted workflows moved to `checkout@v7`, `setup-python@v7`, `upload-artifact@v7`,
  `download-artifact@v8`, `github-script@v9`, `setup-node@v7`, `cache@v6`. The self-hosted
  Windows workflow was left on the Node 20 majors.
* **Status.** Credential handling is UNIT TESTED against real git for both checkout layouts.
  *Status update 2026-12-04:* the push is now observed — `automation-state` exists at `ff3d98e`
  after a news run saved its state — but this audit did not itself exercise a rejected-push
  merge against the live branch, and a failed state save after an upload remains undetected. `checkout`, `setup-python`, `setup-node` and
  `upload-artifact` are exercised by pull-request checks (see Results); `download-artifact`,
  `github-script` and `cache` are not.

### 2.4 A build that failed part-way was lost

* **Root cause.** Checkpoints make a job resumable, but a GitHub runner is discarded when the
  job ends, so `run.py resume` could never be used on Actions.
* **Change.** `scripts/build_with_recovery.py` wraps the build command in the two scheduled
  workflows. A job created by the run that failed for a possibly transient reason is resumed
  once from its checkpoint and then recorded like a normal build (ledger, topic queue, news
  "seen" cache). A failure before any job exists reruns the command once. Configuration,
  credential, content-gate, quality-gate and release-block failures are never retried. Bounded
  by `BUILD_RECOVERY_ATTEMPTS` (default 1).
* **Evidence.** Sandbox, real pipeline: the demo Short was built with the render stage forced
  to raise; the wrapper resumed job 1, the log shows `reusing completed stage 'voice'`, and the
  result is a 27.2 s 1080x1920 H.264/AAC file with exit code 0. Narration in the sandbox is a
  test tone and all four visuals are fallback cards (no provider is reachable there), so this
  demonstrates the recovery mechanics, not output quality. The four visuals were fetched again
  on the resume: that is the existing rule that a resumed job retries any fallback card. Reuse
  of real downloaded visuals on resume was not exercised in this run.
* **Status.** UNIT TESTED (`tests/test_build_recovery.py`, 15 tests) and demonstrated in the
  sandbox. NOT VERIFIED on Actions. Long-form jobs are not resumed automatically.

### 2.5 Smaller items carried from Phase 1

| Item | Result |
|---|---|
| Script engine said "temporarily unavailable" for unknown model ids and malformed replies | The final error now distinguishes: every model returned 404 (a configuration problem), no usable reply without any rate limit or outage, or a genuine temporary outage. UNIT TESTED |
| Quality score in the log differed from the report (92 vs 72) | The technical check printed its score before the fallback-visual deduction. The final figure is now printed too. UNIT TESTED |
| Bare `ffmpeg`/`ffprobe` in `core/voice.py`, `core/audio_quality.py`, `core/editor_longform.py` | Now honour `FFMPEG_BINARY` / `FFPROBE_BINARY` like the rest of the code |
| No tests for the health checks added in Phase 1 | Added (model configuration, profile warning, narration provider levels) |
| `news-story-review.yml` had no timeout or concurrency group | Added; a test requires a timeout on every job |
| Unused variable in `core/news_shorts_writer.py` | Removed |
| `.env.example` pinned model ids | Now empty with an explanation, so a copied `.env` follows the built-in chain |

### Results

| Check | Result |
|---|---|
| Local `pytest tests -q` | **683 passed**, 284 subtests (612 after Phase 1) |
| Local `python -m unittest discover -s tests` | Ran 661 tests, OK |
| Local news tests with only `requests` + `Pillow` | 135 tests OK |
| Tracked database unchanged | sha256 prefix `6e3232feda4015cc` before and after |
| All 30 workflow files parse as YAML | Yes (PyYAML) |
| Pull-request checks on #200, first commit `aac36dc` | All nine passed, across seven workflows (runs 43328216839 `validate`, 43328216791, 43328216822, 43328216703, 43328216880, 43328216936, 43328217018). Because this change touches every workflow file, the path-filtered workflows ran as well |
| Upgraded actions actually executed by those runs | `checkout@v7`, `setup-python@v7`, `upload-artifact@v7`, `setup-node@v7`. The Node 20 warning for `checkout` and `setup-python` is gone |
| Upgraded actions **not** executed | `download-artifact@v8`, `github-script@v9`, `cache@v6` (manual or issue-triggered workflows only) |
| Remaining runner annotations | Node 20 warning for `FedericoCarboni/setup-ffmpeg@v3` in `documentary-e2e-smoke.yml` (v3 is its newest release); notice that `ubuntu-latest` moves to Ubuntu 26 |
| Misleading annotation found and fixed | A unit test printed a `::error::` line, which GitHub showed as a failure annotation on two passing runs. The test now captures that output (second commit) |

### Not done in Phase 2, and why

* **Correction to Phase 1: `REPLICATE_API_TOKEN` is not a dead reference.** Phase 1 reported
  that no Python code reads it. That was wrong: `core/images.py` has an optional paid
  text-to-video adapter that reads it. The adapter runs only when `FREE_ONLY_MODE` is off and
  `AI_VIDEO_ENABLED=1` and a model is configured; every workflow that sets `AI_VIDEO_ENABLED`
  sets it to `0`, and `news-short-one-click.yml` passes the token to a step that also sets
  `FREE_ONLY_MODE=1`. So it cannot incur cost as configured, and nothing was removed. The
  recommendation to delete the reference is withdrawn; the audit row is corrected.
* No workflow was dispatched: the sandbox cannot dispatch workflows. Everything that depends on
  a real run of `make_shorts.yml`, `daily-news-auto-short.yml` or `make_longform.yml` is
  NOT VERIFIED.
* The tracked `db/studio.sqlite` decision is still open; the file is unchanged.

### Carried forward

Documentary end-to-end proof and the open documentary pull requests (#86, #87, #28, #10) in
Phase 3; a fixed-packet news Short end-to-end test and #37 in Phase 5; a real private upload
with privacy read-back and #154 in Phase 6; dashboard tests and the operator documents in
Phase 7. Long-form automatic resume; job summaries on the manual review/upload workflows.

## PN-015 — Repeated multilingual live acceptance (PR #546, pending)

- Prior single baseline live run [50523231349](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50523231349) passed actual English, Hindi and Hinglish lexical, ECAPA speaker and technical mastering checks. Artifact [17325100283](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50523231349/artifacts/17325100283) downloaded and inspected: all three final programme/master audio hashes match reports; FFprobe measured master durations 10.280 s, 18.264 s, 11.240 s respectively.
- Gap: a single successful smoke run does not prove three consecutive runs. Added `tools/repeated_narration_smoke.py` and eight offline regression tests; local tests passed. The new gate performs three sequential fresh subprocesses with repeat indices 1–3, records failures without skipping later repeats, requires all nine cases and checks each final narration/master hash against independently generated QA evidence. The workflow must upload three separate repeat packages plus an aggregate report. Seeded English/Hinglish programme duplicates fail; Hindi invokes the existing fixed stock Edge provider afresh rather than claiming unsupported client-side seeding.
- Acceptance: **IMPLEMENTED / LIVE REPEATS PENDING**. Only the prior baseline is live-verified. The repeated workflow must run on the PR's final head; no full-duration, human listening, audiovisual or production-release certification is claimed.

## PN-016 — Full-duration narration acceptance (stacked on PN-015)

- Implemented a review-only 18-case real production narration matrix: English, Hindi, Hinglish × 1/5/10/15/20/30 minutes. The input is a controlled original teaching corpus sized once using a fresh same-language calibration anchor; no repeated audio, silence padding or duration adjustment is used to manufacture a pass. Acceptance requires actual duration within 90–110% of target (30-minute cases are capped at the existing 1800-second strict inspection limit), exact immutable script and audio hashes, successful existing production phrase-repair, speaker and technical mastering gates, and full phrase timing coverage. Each case preserves audio and QA reports; the aggregate requires all 18 unique results and no failed matrix job.
- Scalability fix: reuse one local Faster-Whisper model per resolved model directory/process, without caching recognition results or changing consensus/lexical thresholds. Seven phrase QA tests passed in an isolated dependency-light test checkout (mocked recognizer/probe); five matrix-contract regression tests and six focused protected workflow tests passed locally.
- Production engine is Chatterbox for English/Hinglish and the explicit fixed stock Hindi Edge voice for Hindi. This is a controlled voice experiment, not an arbitrary-topic video or phonetic/human listening certification. Independent secondary Hindi CTC is not provisioned by the matrix; its live acceptance remains outstanding. No upload or release credentials. Existing workflow/security invariants preserved.
- Status: **IMPLEMENTED / REAL MATRIX PENDING**. PN-015 must pass and merge before this stacked PR is retargeted to main and full repository validation is required. Inspect duration-case outputs; correct failed cases without weakening gates. No production publishing or certification claimed.

- **PN-016 corrective update (2026-12-20, PR #547):** [English 30-min job 156097487090](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50588654970/job/156097487090) failed before programme synthesis: its live calibration requested more words than the original finite corpus; the empty evidence folder caused a secondary artifact-upload error. The same run recorded genuine English 1/5/10-minute passes (55.005, 287.120, 571.993 seconds) with lexical/speaker/mastering checks. Expanded the corpus with a second bank of unique topic-bound English/Hindi sentences (used only after the original bank), removed a repeated generic question, and preserved reference audio, synthesis report, calibration measurements and diagnostics before script sizing. Local regression suite: six tests passed, including all 18 case designs at five calibration rates (65/150/208.084/230/260 WPM), early-failure evidence, and existing strict gates. At the fastest allowed calibration, actual production chunking (extracted from unchanged core.voice) yields 243/215/394 English/Hindi/Hinglish chunks, below the 500-phrase limit and without duplicates. No relaxation of duration, lexical, mastering, speaker, or publishing gates. Fresh real matrix still required; do not treat historical successful short cases as final-head acceptance.

- **PN-016 phrase-QA corrective update (2026-12-20, PR #547):** Latest [run 50595249891](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50595249891) passed English 1/5/10 min but failed English 15 min and Hindi 1 min at strict lexical repair. Retrieved actual failed evidence: English 15 artifact 17358930384 had 1 unresolved of 86 phrases (article substitution); earlier English 20 artifact 17358411560 had 1 unresolved of 133 (conjunction substitution). Earlier Hindi 1 artifact 17353178447 had 4/4 unresolved, with repeated spelling/word disagreements and a RuntimeError on retry; Hindi 5 artifact 17353334030 showed the same pattern. No phonetic correctness inferred from ASR alone. Source defect: Edge recovery passed invalid unsigned `0%`; generic repair aborted the remaining budget on synthesis errors. Corrected to `+0%`, continued bounded retries after transient synthesis errors while retaining identity checks, and added three bounded Chatterbox delivery candidates plus complete-sentence resynthesis on later attempts for both providers. The whole original phrase still must be independently recognized with zero edits; speaker/mastering, duration and publishing gates are unchanged. Rejected samples (up to 12 per case, tied to inspected hashes) are retained to distinguish pronunciation faults from recognition disagreements. 15 isolated gate/repair tests and six duration-contract tests passed locally (mocked external providers/models); audited core voice fingerprint updated only for the intentional change. Persistent Hindi spelling disagreements may remain; actual strict matrix outcomes and human listening/secondary recognition remain unverified. Fresh CI required.

- **PN-016 mastering corrective update (2026-12-20, PR #547):** On head `6b320ae`, [English five-minute job 156159287931](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50608509211/job/156159287931) passed lexical and speaker checks but failed technical mastering. Downloaded actual failed evidence artifact 17361066101; measured -16.03 LUFS, -1.32 dBTP, 1.9 LU range, no clipped samples or long silences, 286.516 s programme. The specified -1.5 dBTP target (existing 0.1 dB verification tolerance) was exceeded after normalization/resampling. Mastering now permits up to three measured normalization attempts from the same premaster, with stricter internal TP derived from measured overshoot plus 0.15 dB processing margin and an internal floor of -6 dBTP. Each candidate is independently inspected at the unchanged original acceptance target; only isolated peak overshoots can retry. Loudness, speaker, lexical, clipping, silence, chapter, timing and source-integrity gates remain unchanged. Per-attempt measurements and acceptance decisions persist in the mastering report. Seven focused local tests passed, including a real FFmpeg synthetic-signal test, the observed overshoot regression, exhausted retries and non-peak rejection; actual five-minute narration and the remaining live matrix must still pass on the new head. No production certification or publishing claimed.

- **PN-016 Hindi recognition and malformed synthesis correction (2026-12-20, PR #547):** Latest [run 50614017001](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50614017001) passed the real English 1/5/10/15-minute cases on head `efe06be`, including the five-minute mastering regression; [Hindi one-minute job 156176572814](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50614017001/job/156176572814) failed phrase QA. Downloaded actual evidence artifact 17368948180: 4/4 phrases remained unresolved after all three synthesis retries, with persistent spellings such as निरीक्षण/निरीक्षन and ध्वनि/ध्वनी; the 5/10/15-minute Hindi cases also failed phrase QA on the prior head. This establishes persistent lexical disagreement, not whether the speaker or recognizer is at fault. The review-only duration matrix now provisions the official Hindi-fine-tuned [ARTPARK-IISc/Vaani Whisper checkpoint](https://huggingface.co/ARTPARK-IISc/whisper-large-v3-vaani-hindi/tree/63b5cc7c542373350b6be1d8f8823291dce54b26) at a pinned revision, converts local safetensors to CTranslate2 int8 and serializes the model's local tokenizer; English/Hinglish retain the existing primary recognizer. The language-to-model choice is fixed before programme recognition, recorded in every case and required by the aggregate. No reference conditioning, ASR voting by desired output, vocabulary removal, spelling substitutions or lexical threshold relaxation. Conversion fails closed; independent secondary ASR is still not provisioned or claimed in this matrix. Actual Hindi recognition accuracy/model conversion require fresh live results.
- Earlier [English 30-minute job 156159287883](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50608509211/job/156159287883) aborted at Chatterbox phrase 59/162 because a 0.06-second, 2958-byte WAV failed the minimum duration check. The initial synthesizer now regenerates the same phrase/provider/voice/delivery at most three times on rejected media/probe results, screens each actual candidate before content-hashed cache publication, and fails closed if exhausted; unavailable providers are not retried. Existing completed phrases and all lexical/speaker/mastering/immutable-text gates remain intact. The matrix prioritizes all one-minute language cases before long cases, cancels future superseded PR runs, and avoids pip wheel caching to conserve space during model provisioning. All 18 cases remain mandatory, read-only and fail-closed; no publishing. **42 isolated focused tests passed**, including real FFmpeg mastering, five new malformed-audio recovery tests and eight duration-contract tests (model download/convert and TTS calls mocked). Protected workflow/core hashes updated solely for these intentional changes. Actual all-duration matrix, human listening, secondary recognition and downstream video acceptance remain pending.

- **PN-016 converter compatibility and turnaround correction (2026-12-20, PR #547):** Latest [Hindi one-minute job 156241428451](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50634780404/job/156241428451) failed before recognition: installed CTranslate2 4.9.4 downloaded the pinned official model, then rejected the unsupported CLI flag `--load_as_float16` (actual usage lists `--model`, `--output_dir`, `--quantization`, `--copy_files`; evidence artifact 17369871418). Removed the unsupported flag and added an installed-CLI capability check before checkpoint download; pin the already-observed voice/ASR dependency versions, without changing the selected recognizer or lexical gate. Captured usage is reproduced by a strict command regression, and incompatibility fails before a costly download, not via model fallback. The previous [English 15-minute job](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50614017001/job/156176572745) spent ~134 minutes in CPU phrase synthesis alone (10:54–13:08 UTC); running 18 cases concurrently bounded by three runners is expensive and needlessly continues after a definitive failure. The duration workflow now starts three real one-minute preflight jobs; only a successful preflight launches the separate 15-case matrix, with up to six standard runners. Both stages fail fast on a failed case; the always-run aggregator marks missing, skipped or cancelled cases as failures and requires both stage results and all 18 distinct live passes. Superseded PR heads are cancelled by the existing concurrency group. Reuse the same job steps via YAML anchors, avoid installing FFmpeg when present, and cap Chatterbox threads to the available runner CPUs (max four). No paid runner or provider, publishing, threshold change, audio reuse or acceptance bypass. 44 isolated focused tests (includes the real FFmpeg mastering test and new parsed-workflow and converter-interface regressions) plus four targeted protected-workflow tests passed; the protected workflow fingerprint and explicit staged regression were updated deliberately. Actual Hindi model conversion, full live matrix and measured speedup on the new head remain pending; even with this scheduling improvement, real 20–30 minute CPU synthesis may take hours.

- **PN-016 Hindi lexical and bounded clause recovery (2026-12-20, PR #547):** [Run 50636354537](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50636354537) successfully downloaded, converted and used the pinned Vaani Hindi specialist model; repository validation [50636354554](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50636354554) passed. [Hindi preflight job 156246525402](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50636354537/job/156246525402) rejected only one of four phrases (previous generic recognizer rejected all four). Downloaded fresh artifact 17370876113 and inspected every attempt: final rejected phrase had two substitutions, साफ/साफ़ and सके/सकें, after the other substitutions were repaired. The first is an attested same-lexeme orthographic variant (Hindwi's [स्पष्ट](https://www.hindwi.org/hindi-dictionary/meaning-of-spasht) entry uses both forms; [Rekhta](https://www.rekhtadictionary.com/meaning-of-saaf?lang=hi) gives the nukta form); versioned lexical normalization now recognizes just that exact word pair, retains raw transcripts and lists the explicit equivalence. No generalized nukta, vowel, nasalization or grammatical form removal: सके/सकें, विवरण/विवर्ण, ऊष्मा/उष्मा and other genuine substitutions still fail. The actual last rejected transcript remains REVIEW at 1/32 words after the legitimate spelling is normalized. The evidence does not establish whether the remaining mismatch was pronounced or recognized incorrectly; audio listening was unavailable in the executor.
- Explicit Hindi Edge now gets one additional bounded recovery candidate only for unresolved phrases (four retries maximum; English/Hinglish remain at three). The extra candidate uses natural connective/punctuation clause boundaries with at least five words on each side and a distinct -6% delivery rate. Every component reconstructs the exact original text; no replacing disputed words, switching narrator, conditioning ASR on intended text, padding, or accepting partial phrase recognition. The assembled complete phrase must pass independent zero-edit lexical verification before the existing speaker/mastering gates. Existing successful phrases do not regenerate; preflight and fail-fast staging remain unchanged. **56 isolated local checks passed** (47 narration unit/real-FFmpeg tests, five malformed-audio tests, four protected-workflow checks), including tests reproducing the observed final mismatch, negative contrasts, bounded fourth retry and exact text/voice identity. TTS/ASR acceptance in these regression tests is mocked; fresh live Hindi preflight and 18-case matrix remain required. No phonetic, secondary-ASR, production or publication certification claimed.

- **PN-016 systematic Hindi QA corrective update (2026-12-20, PR #547):** The final-head validation run 50638201483 passed, but live Hindi one-minute job 156252143349 failed. Actual artifact 17370798713 showed 3/4 grouped phrases passed; every one of five original/repair candidates for phrase 1 was recognized with the grammatical substitution सके → सकें (some also misrecognized ऊष्मा or विवरण). Changing rate or joining regenerated clauses repeatedly did not solve it. ASR alone cannot establish whether the voice mispronounces the word or the decoder predicts the wrong inflection. Replace blind repeated full-paragraph attempts in controlled Hindi acceptance with actual individually synthesized and independently inspected complete sentences, retaining every original word and all timing, speaker, mastering and duration requirements. Before programme synthesis, the one-minute Hindi case now tests both sides of fixed, different-text nasal contrast pairs using actual stock voice audio, with frozen candidate order (Madhur then Swara; beam 5 then 1); exact zero-edit positives and rejection of the opposite transcript are mandatory. The first qualified configuration is fixed for that entire matrix, and may select the alternate stock voice before calibration (never mid-video). Each longer Hindi case downloads only the same-run successful preflight summary and verifies its voice/configuration and qualification hash; aggregate rejects missing or inconsistent qualification. Raw contrast transcripts/audio, failed attempts, and actual programme evidence are archived; no ASR transcript replacement, nasalization normalization, score threshold relaxation, provider change, or test skipping. Three short preflights complete independently for diagnostics; 15 long cases still require all three to succeed. Local 55 narration tests and 5 invalid-audio regression tests passed (mocked provider and ASR, real FFmpeg mastering fixture); four audited manifest consistency checks passed. Live voice qualification, real matrix, human listening, independent secondary ASR provisioning and all-pipeline integration remain pending. No claim that either voice or decoding configuration has actually passed; if both fail the contrast gate, preserve the evidence and stop instead of wasting long-running jobs.

- **PN-016 live contrast finding and alternate backend (2026-12-20):** The newly implemented live qualification ran on b4d6899, job 156257883286, artifact 17372052199. Both stock Hindi Edge voices at beam widths 5 and 1 returned सकें for both सके and सकें; the second जाए/जाएँ contrast also collapsed to the same output for each voice. Actual archived Swara second-pair PCM signals were both 1.768685 s with unaligned Pearson waveform correlation 0.9975 overall and 0.9984 over their final 300 ms; this strongly suggests a synthesis-side issue, but correlation is not phonetic or human listening proof. This is no longer treated as a recoverable rate error. The existing independent multilingual Chatterbox Hindi backend is now an explicit first candidate under the unchanged positive/negative contrast contract; exact selection is frozen before calibration across all durations, never chosen per programme phrase. If it fails, the two controlled Edge candidates remain eligible only on fresh exact qualification. Hindi can use Chatterbox's existing default speaker throughout (no cloning or mid-video switch); provider identity, same-voice speaker check, full text, zero-edit ASR and every other gate remain mandatory. If no provider/decoder qualifies, a pinned public Hindi Wav2Vec2 CTC model (Harveenchadha/hindi_base_wav2vec2 at c372b40c39a67efbe26dcf01859ad9997e6042c7) independently transcribes archived contrast audio with the plain local greedy processor and weights-only loading. Its raw positive and negative evidence is diagnostic only and cannot override a failed qualification. The actual 18 programme cases remain mandatory. No claim Chatterbox passes until fresh live evidence exists. The previous complete validation and two current smoke jobs passed; local 56 narration and five Chatterbox recovery tests pass. No paid providers, upload or release.

- **PN-016 missing checkpoint transport correction (2026-12-21, PR #547):** On head `78537fc`, [validation 50741011419](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50741011419) succeeded (unit tests, news collector, FFmpeg). In [live run 50741011418](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50741011418), model warming verified the official revision, but the restored GitHub cache was only 1,882,254 bytes in both Indic jobs. Hindi job 156576528447 and Hinglish job 156576528515 both failed explicitly on missing `model-00001-of-00002.safetensors`. Cache-hit metadata was not proof of complete multi-gigabyte weights. Removed shared-cache transport as a required dependency; each Indic case locally provisions the exact pinned files without a recursive Hub tree request, with existing bounded rate-aware retries and SHA256 validation of both shards. Hinglish now provisions before reference/calibration synthesis, as Hindi already does. No alternate model, quality-gate change, job exclusion or release. Regression coverage reproduces metadata-only restore with broken weight symlinks, fetches only missing files, verifies actual fixture hashes, and requires both Indic cases to report provisioning failures before synthesis. The protected workflow manifest reflects the transport change; all 18 independent live cases and all three stage results remain mandatory. This correction addresses the actual infrastructure failure, not a claim of PN-016 completion. The separate real-audio diagnostic run 50740038670 also found remaining lexical questions (`तरंगें/तरंगे` and `विद्युत/विद्यत`); those cannot be treated as verified pronunciation or waived.

- **PN-016 repaired-pace duration feedback (2026-12-21, PR #547):** [Latest live run 50742948273](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50742948273) proves the missing-model correction: Hindi 57.453s and Hinglish 54.898s both passed the complete one-minute lexical/speaker/mastering gates; [repository validation 50742948293](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50742948293) passed all three jobs. English job 156582160379 failed **only the final duration gate**, 44.45s vs an unchanged 54–66s window. Actual artifact 17414285500 shows the 59-word calibration measured 22.065s (160.435 WPM), then the 155-word programme's second group initially produced incorrect audio (13.02s), was repaired and independently passed at 8.927s. All five final phrases passed lexical QA, speaker MATCH and mastering TECHNICAL_PASS (-16.05 LUFS, -1.5 dBTP); the final effective pace was 209.22 WPM, not the unverified calibration estimate. Added at most three complete programme attempts, allowing a different contiguous whole-sentence prefix only when all provider, immutable-text/audio, lexical, speaker, mastering, timing checks passed and the sole remaining error is measured duration. Choose using measured WPM/duration only (no sentence skipping, content-conditioned selection, silence padding, looping, speed stretching, provider switch or relaxed threshold); keep exact 90–110% window and absolute 1800s cap. From the actual measured 155 words / 44.45s the deterministic next prefix is 216 words, estimated 61.94s; actual audio must still pass. Every attempt retains script, evidence hashes, QA, timings and rejected-duration audio; final output only on complete fresh PASS. Regression tests recreate the live failure, prove two complete verify calls, reject unrelated quality/timing failures without retry, bound exhaustion, and check shortening and 30-min cap. 87 local narration tests + 6 malformed-audio recovery + 1 schedule regression passed (94 focused, not real matrix certification). The separate actual Hindi diagnostic 50743171140 completed all 16 probes: alternative spellings did not resolve `तरंगें` in two contexts or `विद्युत` in the specific review sentence, despite `विद्युत ऊर्जा` passing. No nasal deletion equivalence, dropping terms, pronunciation claim, or bypass added; further real 5–30 minute results remain required.

- **PN-016 historical failure regression and confirmed lexical fixes (2026-12-21, PR #547):** [Actual duration run 50746200129](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50746200129) completed with all three one-minute cases and English five-minute passing; Hindi five-minute failed 4/40 phrases and Hinglish five-minute failed 7/48. All longer cases remained blocked. Downloaded both real failed evidence archives (17418191525, 17421496058). [Targeted clause test 50759329027](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50759329027/job/156634516422) generated complete original Hindi text with natural finite-predicate + कि/और boundaries, fixed narrator and independently decoded joined audio: #12 विद्युत now PASS; #28 जाँचना/जांचना (dictionary-attested exact spelling) PASS on original archived audio. #16 ध्वनि/द्वानी and #25 तार्किक/तार के remain unresolved; float32/bfloat16, auto/declared language and boundary silence decoder diagnostics did not fix these. Independent Kokoro diagnostic showed stock voices did not reliably preserve nasal contrast controls; it is not promoted. Hinglish actual transcript rescoring now passes #22 stars/स्टार्स, #28 materials/मटेरियल्स, #38 waves/वेव्स on individually preserved prior attempts. Add exact cross-script lexical forms only in genuinely mixed sentences including electricity/इलेक्ट्रिसिटी, and extend the existing strictly contextual oblique infinitive boundary alignment to mixed sentences. Never normalize यह/ये, तार्किक/तार के, ध्वनि/द्वानी, missing articles, plural changes or different words. Extend existing final bounded clause candidate to Hindi-bearing Hinglish Chatterbox sentences without increasing retries, keep fixed voice and whole-phrase exact verification; this particular new recovery still needs real audio evidence. Correct overwritten Edge repair cache identity to retain both the version and fixed pronunciation plan. 

  Added an explicit SAME-RUN historical regression corpus of all eleven original failed sentences in the Hindi/Hinglish one-minute preflight, using the production synthesizer, unchanged strict full-text independent ASR, same reference voice, mastering and complete phrase timings. Preserve raw evidence and failure. The unchanged one-minute programmes must still separately pass; aggregation rejects missing/altered regression hashes, duplicate programme audio and incomplete QA. Five-minute and longer stage dependencies remain unchanged. This avoids spending another hour synthesizing a whole five-minute programme merely to rediscover a known lexical error. 93 focused narration tests + 6 malformed-audio + 1 schedule regression passed locally (100 checks; voice/ASR fixtures mocked outside real diagnostic jobs). Real historical stress and remaining failures are **not yet all passed**. Separate [independent decoder diagnostic](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50765223605) evaluates pinned code-switch ASR models on the exact archived audio and positive/negative controls; no alternate model or threshold waiver is promoted without evidence. No production/publication certification.

- **PN-016 real narrator qualification root-cause correction (2026-12-21):** Final-head run 50765457287 passed repository validation and English one-minute, but Hindi historical regression rejected the same two whole sentences after all bounded repair attempts. Actual [artifact 17424085841](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50765457287/artifacts/17424085841) confirmed indices 1 ध्वनि→द्वानी and 2 तार्किक→तार के; #0 विद्युत passed actual final clause repair and #3 passed. The prior qualification selected Swara merely because its nasal contrasts passed, without screening the actual historical stress vocabulary. [New targeted actual voice diagnostic 50770013284](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50770013284/job/156670110291) generated all four unchanged full sentences using one fixed **hi-IN-MadhurNeural, -6%, +0Hz, nasal-mark** and the pinned unprompted Hindi Qwen decoder. [Downloaded evidence 17425320274](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50770013284/artifacts/17425320274) contains 12/12 exact positive passes (four stress sentences, eight minimal-contrast controls), and all eight opposite controls REVIEW. Swara failed तार्किक even under two constituent splits and a conjunct-joiner input and failed one nasal contrast at that rate. Do not promote changes to spelling, text, score threshold, or phonetic-certification claim. Prefer the actually verified Madhur configuration, reuse the identical fixed -6% complete-sentence candidate in the bounded production repair path, and require the exact historical stress screening before choosing a voice; if a candidate fails, evaluate the alternate fixed narrator, caching only identical spoken-input settings within the same qualification. Preserve the screen SHA256 and the original independent contrast checks; the separate full original historical regression and all 18 duration cases remain mandatory. Production and qualification use the same extracted fixed-voice repair implementation.

- **Conditioning-reference failure isolated from diagnostic PR #548:** its accidental PR validation failed solely because three temporary research workflows are outside the protected workflow inventory; do not update production's protected baseline to admit those diagnostics. Its fresh Hinglish one-minute job 156660781549 independently failed speaker consistency. Actual artifact 17423947558 shows 17-word reference at 23.769s / 42.913 WPM (program calibration 150.323 WPM); three of five reference/window similarities were below the unchanged 0.75 gate while adjacent windows were 0.890–0.915. Abnormally slow reference had been accepted solely by the old 6–30s duration budget. Introduce broad 75–240 WPM corruption screen and independent exact pinned ASR on actual PCM phrase clips for Hinglish conditioning references before accepting them, with unchanged provider, text, hashes, complete timing coverage, maximum three distinct fixed anchors, preserved failed candidate audio/report. No mid-program speaker switching, speaker-score selection, threshold lowering, trimming or duration override. Regression reproduces actual 23.769s rejected sample, checks real PCM segmentation and immutable ASR evidence; 96 focused narration + 7 malformed-audio/schedule tests pass locally. Fresh reference, speaker, remaining Hinglish stress and full duration acceptance pending; no claim of production certification.

- **PN-016 mixed-language narrator and phrase boundaries (2026-12-21, PR #547).** [Run 50771490938](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50771490938/job/156675343654) passed Hindi and English. The Hinglish preflight combined seven historical sentences into four groups and failed two. Even with a fixed narrator, [six delivery variants](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50777964573) lost the English article or noun when the decoder heard the full mixed sentence. The controlled Hinglish case now pins Madhur across reference, calibration, speech and repairs, keeps sentence boundaries, and inspects multiword English spans independently with the same unprompted Qwen model. Every span contributes to the original script and timing checks. The reviewed core/voice.py fingerprint records this opt-in behavior. Production schedules, publishing, other voice defaults, scoring thresholds and matrix dependencies are unchanged.

  [Live one-minute diagnostic](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50779043056/job/156700428789) passed the unchanged seven-sentence regression (53.279 seconds) and the separate programme (58.759 seconds), including lexical, speaker and mastering checks. Its [five-minute sibling](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50779043056/job/156700429328) inspected all 39 phrases. Only #34 failed. The provider now receives एनर्जी in mixed speech while the lexical target remains energy. The independent [five-minute retest](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50782189648) is pending at this writing. [Longer excerpts](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50779883567) verified the sky, the Earth and the climate, and showed measurement written as मेजरमेंट across four contexts. Exact loanword spelling is accepted only in mixed speech. The translation मापन remains a failure. [Pronoun controls](https://github.com/ay23-byte/ai-studio-automation/actions/runs/50781855524) verified both parts of a Hindi clause whose last आप was otherwise missing before the English span. A missing pronoun still fails. 104 local narration tests and eight recovery and manifest checks passed. Full 18-case acceptance and professional listening review remain open.
