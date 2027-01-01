# AI Studio Automation · Phase 0 baseline

**31 December 2026** · [main at b1fa5c1](https://github.com/ay23-byte/ai-studio-automation/commit/b1fa5c1aceab2a8169c938a10fb88fd7969752ac) · Documentation only

**Production readiness remains unproven.** This audit covers D-01 through D-22. No production defect is closed by a local test. The checkout was clean. Neither `docs/STATUS.md` nor `docs/BACKLOG_DETAIL.md` existed at this revision. The session brief defines the targets. GS means General Shorts, LD means long documentaries and NS means News Shorts.

### D-04 · PARTIAL

News generation previously switched Hindi and Hinglish requests to an English template after provider or repair failure. It now fails closed if the requested narration cannot pass the existing targeted repair and source checks. English fallback remains available for English requests. Unknown languages fail before generation. Whole-draft attempts are capped at five. Five regression cases failed before the change. Afterward 123 local tests passed across automation, news language, daily news quality, Hinglish generation and manifest checks. No live mixed-language success is claimed.

Keep a repairable draft when a later news request times out. Recheck the repaired scenes against the sources, reject ambiguous scene IDs and cap redrafts, language repairs and English fallback at five repairs in total. Keep successful repair history under the job and failed attempts under separate script-attempt directories. Store scene indices and hashes without raw narration or provider exceptions.

81 checks and 95 subtests passed with simulated providers. Live multilingual production remains unverified. Based on #624.

## Release decision needed

[Automatic private release](../.github/workflows/automatic-private-release.yml) watches **all three** successful scheduled builds on main unless `AUTOMATIC_PRIVATE_RELEASE` is `off`. Manually dispatched NS builds also qualify. The workflow uses automated review and can confirm a private upload without a human decision bound to the exact MP4 and metadata. The separate LD reminder and the NS build's lack of credentials do not prevent that path. The effective repository variable was not established.

The pending news exception therefore understates the scope. The owner needs to decide whether to retain any exception and authorize workflow changes. No schedule, release setting, approval, workflow, guard or manifest was changed. No workflow was dispatched and no upload was attempted.

## Observed runs

### D-05 · Independent inspection failures · PARTIAL

[Run 53061453199](https://github.com/ay23-byte/ai-studio-automation/actions/runs/53061453199) synthesized 31 English phrases in the five-minute case. The repair artifact recorded TypeError on the first attempt for all 31, with no lexical results. The English one-minute job installed PyAV 18.1.1 and the five-minute job installed 19.2.0. Run 53069545995 then located the TypeError inside av.container.core.open on PyAV 19.2.0. CI now constrains this transitive decoder to 18.1.1 pending live verification.

Inspection exceptions now record the attempt, selected module locations and decoder package versions. They remain unresolved and cannot certify audio. An injected exception first reproduced missing stage information. The phrase, duration, diagnostic and manifest selection then passed 152 tests and 289 subtests. A repeat on the speech host is required.


| Pipeline | Evidence | Interpretation |
| --- | --- | --- |
| NS | [Scheduled build 52943129146](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52943129146) at the baseline failed. Two recovery blockers remained, zero repaired. The release handoff was skipped. | **BROKEN** for this run. The timing repair lacked scenes or a measured duration. Independent QA could not verify artifact binding. The final alert reported an unclassified failure. The [successful collection run](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52942161336) only collected candidates. |
| GS | [Scheduled build 52956391743](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52956391743) at the baseline failed independent narration QA on phrases 12 and 16 with zero uninspected. Both persistence steps succeeded. | **BROKEN** for this run. The [earlier failure](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52737600227) at `7a821dfe` concerned unresolved narration phrases 12, 14 and 16. See D-05 for the current text probe. |
| LD | [Build 52151873146](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52151873146) at `5f186f25` rejected chapter 3 after Hinglish repair. | Historical context only. That job stopped before rendering. No full LD acceptance on this SHA was established. |
| CI | [Validation 52904879717](https://github.com/ay23-byte/ai-studio-automation/actions/runs/52904879717) at the baseline succeeded. | Unit tests, FFmpeg smoke and minimal news collection passed. Production speech was skipped. |

**Why the NS failure persisted.** The build wrapper runs before the packaging step in `daily-news-auto-short.yml`. In `scripts/build_with_recovery.py`, `_awaiting_package` can defer missing binding only when every blocker is a binding gap and the package is absent. The separate sync blocker prevented that deferral. In `src/scene_repair.py`, `strategy_repair_scene_timing` requires scenes and either plan video seconds or manifest duration. The error cannot distinguish which input was absent. It does not establish an audible sync error or hash mismatch. Preserve both checks. Determining the missing field requires inspecting the failed job's pre-package inputs.

## Local baseline

Python 3.12.16 and FFmpeg 7.1.6. The test suites ran in separate worktrees of the same commit to isolate generated files. No dependency was added.

| Command | Exit | Result |
| --- | --- | --- |
| `python run.py doctor` | 0 | WARN, 0 failed and 13 warnings |
| `python -m compileall -q core run.py run_daily.py scripts tests` | 0 | No output |
| `python -m unittest discover -s tests -v` | 1 | Ran 3,024 tests in 2,830.555 s. FAILED (failures=2, skipped=6) |
| `python -m pytest tests -q` | 1 | 2 failed, 3,727 passed, 27 skipped, 4 warnings and 1,443 subtests passed in 3,494.96 s |

### Test findings

The missing-Blender test failed on this host because it discovered Blender 4.3.2. Isolate the absent executable with a temporary path and retain the real configured CLI check separately. No renderer behavior changed. The capacity and protected manifest suites passed 28 tests and 71 subtests.

- `tests/test_footage_engine.py:562` timed the entire scene acquisition, including the successful fast-provider path. Unittest measured 4.614 s and pytest measured 4.989 s against a 2.5 s ceiling. A focused `python -m pytest tests/test_footage_engine.py::EngineTests::test_provider_that_outlives_its_budget_is_left_behind -q` also failed at 5.356 s while the suites were active and at 2.659 s after both stopped. The assertion alone cannot isolate provider waiting from media processing or host load.
- `tests/test_render_capacity.py:103` expected `None` from an actual engine probe. The host returned `Blender 4.3.2`, confirmed by `blender --version`. This test assumes an absent binary without isolating the probe.
- Unittest skipped live speech and independent sync opt-ins, unavailable Remotion/browser dependencies and eSpeak cases. No filters were added to either baseline suite. All three local `test_review_release_e2e` cases and the v2 demo-source refusal test passed. They do not certify a live release.

Doctor reported missing text-provider configuration, Pixabay access, Chatterbox, offline speech fallback, YouTube credentials and notifications, plus unavailable animation and hosted capabilities. The local host cannot establish full production behaviour. No paid provider was used for this audit.

A read-only comparison of `scripts.audit.generate_protected_manifest.build_manifest()` with the parsed `docs/audit/protected-workflow-manifest.json` returned equality. It covers 51 workflow entries, 54 immutable files and 294 monitored files. Git tracks 52 workflow files. `chatterbox-audio-validation.yml` is outside the workflow map. No schedule diff from the supplied baseline.

### Footage validation follow-up

The slow-provider regression took 2.659 seconds against its unchanged 2.5-second ceiling. Profiling measured 0.601 seconds in concurrent search. Representative exposure and picture checks started FFmpeg six times. Both checks now use three independently positioned inputs per invocation and keep the original brightness, geometry and edge checks.

The new invocation-count regression failed on six calls before the repair. The original timing test passed in 1.71 seconds on a focused rerun. All 137 footage, picture, runtime and manifest tests passed. Host contention can still affect timing.

## Defect ledger

The status applies to the named behaviour. PARTIAL denotes a wired path with limited proof. BROKEN identifies a reproduced failure of the requested behaviour. BLOCKED names a missing prerequisite. ORPHANED identifies a tested component with no production caller found. No entry has full production proof.

### P0

| ID | Status | Evidence and outstanding proof |
| --- | --- | --- |
| D-01 | REPAIRED, AWAITING PRODUCTION RUN | At baseline, `src/narration_phrase_qa.py` dropped punctuation before `_continues_number_run` decides whether to join words. Distinct list values can pass as one number. The older date case now passes correctly. See probes below. Full LD impact on this SHA is unmeasured. [D-01 repair evidence](status/D-01.md). |
| D-02 | BLOCKED | `core/voice.py` uses opt-in `normalise_numbers`. It leaves “Caesium-one-thirty-three” unchanged. The tested `expand_number_compounds` produces “Caesium one thirty three” but has no production caller. Requires live TTS and independent ASR evidence on a speech host, then owner approval before changing `NotWiredTests`. [D-02 repair evidence](status/D-02.md). |
| D-03 | PARTIAL | `core/content_qa.py` checks contiguous spoken runs in Shorts validation and diagnostics. Six words passed the helper and seven triggered it. Still need a GS run demonstrating rejection and subsequent compliant output. [D-03 repair evidence](status/D-03.md). |
| D-04 | PARTIAL | `shorts_language_diagnostics` rejected the all-English example below. `core/script_engine.py` calls `_repair_shorts_scene_language` with at most three rounds. LD validates chapter mixing separately. The simulated Hinglish render passed locally. No live proof of successful repair preserving valid scenes. |
| D-05 | PARTIAL | Both current GS substitutions reproduced as REVIEW. Phrase 16 drops a nukta in “नज़ारा” → “नजारा”. Phrase 12 changes “कोन” → “कौन”, a possible meaning change. The earlier “ताक़त” → “ताकत” also returned REVIEW. Require independent audio evidence before accepting equivalences. Keep ambiguous cases in REVIEW. [D-05 repair evidence](status/D-05.md). |
| D-06 | PARTIAL | Automatic news binds selection, verification and script to a job. Rendering rechecks source freshness. An offline encoder retry preserved the audio hash. Pre-job recovery and live speech remain unproved. [D-06 recovery and freshness evidence](status/D-06.md). |
| D-07 | PARTIAL | `core/uploader.py` tracks intent and raises on local persistence errors. `core/publish.py` updates DB, ledger and stage separately after remote verification. `core/news_private_release.py` writes its result before DB and ledger updates. The mocked unknown-outcome test blocked retry without a remote marker. No proof of reconciliation after interrupted bookkeeping across fresh runners. Inspect remote state and intent before any retry. [D-07 repair evidence](status/D-07.md). |
| D-08 | PARTIAL | `core/editing_defect_qa.py:flash_events` checks return to the previous luminance level and documents sampling limits. `core/pipeline.py` writes `scene_timing.json` but the detector does not consume it. The independent path in `src/visual_content_qa.py` also lacks that input. Both `tests/test_final_video_qa.py` controls passed locally, accepting a hard cut and rejecting one white frame. Production boundary evidence is still needed. [D-08 repair evidence](status/D-08.md). |
| D-09 | ORPHANED | A tracked Python search for `cinematic_renderer` and `rae_probe` found only `tests/test_cinematic_renderer.py` and `tests/test_rae_probe.py`. No direct production imports found. This is a sample, not an exhaustive dynamic call graph. No retirement authorized. [D-09 repair evidence](status/D-09.md). |
| D-10 | PARTIAL | Authenticated Streamlit tests cover rotation and library counts beyond 200 jobs. Preview and heading now flag QA failure or missing local video despite a saved approval. Counts represent database records. Browser deployment remains unverified. [D-10 repair evidence](status/D-10.md). |
| D-11 | PARTIAL | `core/jobs.py` projects checkpoints onto 15 shared stages in `src/production_v2/stages.py`. `core/pipeline.py` contains 69 print calls. The Shorts checkpoint labels itself `general_short` before choosing the news-specific route. Verify NS labels and failure detail throughout the logs. [D-11 repair evidence](status/D-11.md). |
| D-12 | PARTIAL | An empty artifact directory returned exit 2 and “Expected exactly one review package in the source artifacts, found 0.” The check fails closed but gives no diagnostic path for missing artifacts versus an unsuccessful build. [D-12 repair evidence](status/D-12.md). |
| D-13 | PARTIAL | `core/news_auto.py:validate_news_script` checks source quantities, fixed attribution terms, 4–5 scenes and 55–120 words. The separate reviewed path in `core/news_short_production.py` accepts 4–6 scenes. No single-story restriction reproduced in these checks. Test varied topics and languages before changing policy. [D-13 repair evidence](status/D-13.md). |
| D-14 | BROKEN | `core/dedupe.py:is_same_subject` missed the translated title pair below. Shared source references or explicit keys may still catch a match. No reliable translation-independent refusal established. [D-14 repair evidence](status/D-14.md). |
| D-15 | BROKEN | `make_longform.yml` selects English. `core/subtitle_translation.py:documentary_subtitle_language("hindi")` raised ValueError under the default English-only policy. The optional `any` policy does not select narration language automatically. [D-15 repair evidence](status/D-15.md). |
| D-16 | BLOCKED | `core/presenter.py` checks the image, model files and device but records a permission reminder. No enforced portrait grant or dedicated GPU worker was established on this path. Requires documented rights and a provisioned SadTalker host. Keep disabled pending proof. [D-16 repair evidence](status/D-16.md). |

### P1

| ID | Status | Evidence and outstanding proof |
| --- | --- | --- |
| D-17 | PARTIAL | Four npm lockfiles exist. No Python lockfile was identified. Of 239 versioned `uses:` lines in workflow YAML, zero ended in a full 40-character SHA. No SBOM or dependency scan was identified in the workflows searched. |
| D-18 | PARTIAL | `README.md` describes automatic NS release. `docs/GITHUB_ACTIONS_START_HERE.md` documents manual decisions. Comments in the NS build still promise explicit review. The separate automatic workflow includes GS and LD schedules. A single authoritative release policy is missing. |
| D-19 | PARTIAL | Provider regression tests, browser rendering tooling, `core/studio_backup.py`, archive integrity tests and a restore preview drill exist. No dashboard Playwright journey or encrypted archive creation was identified. Provider contract coverage and clean-machine restoration remain unproven. |
| D-20 | PARTIAL | `core/pipeline.py` has 3,055 lines. `src/production_v2/pipeline.py:run_pipeline` and `src/studio_controller.py:run_request` coexist with the legacy route. A shared stage vocabulary does not prove one runner or equivalent review packages. |
| D-21 | PARTIAL | Targeted language repair exists. `scripts/build_with_recovery.py:_scene_recovery` can supply a rebuild callback to `src/scene_repair.py`. NS recovery failed in the cited run. Need a controlled single-scene content defect and unchanged hashes for unaffected scenes. |
| D-22 | PARTIAL | GS [state commit 5403189](https://github.com/ay23-byte/ai-studio-automation/commit/5403189a105ece9c4ad994b8c3744d9b1d47c345) records evidence from run 52956391743. NS run 52943129146 persisted state despite build failure. [State commit 57687cd](https://github.com/ay23-byte/ai-studio-automation/commit/57687cd88863e5d3a3f6ccd92691dcb09827caae) names that run and changed region history, seen stories and the publish ledger. `scripts/persist_state.py:save` retries rejected pushes but returns on push success without remote digest comparison. Empty state can be a no-op. No proof of complete post-upload or concurrent-save reconciliation. |

### F-03 · PARTIAL

[F-03 repair evidence](status/F-03.md)

### D-11 · Shared repair history · PARTIAL

Concurrent core repairs could overwrite earlier entries. An unreadable journal could also be mistaken for an empty one. The shared writer now serializes local updates, atomically replaces valid JSON and preserves malformed bytes in a private sibling file. Read or write failures log the error class without exposing paths or exception text. Inspect the job directory when logging reports missing evidence. The writer remains best effort and does not certify a release.

All four new regressions failed before the change. The journal, upload guard and manifest selection then passed 31 tests and 71 subtests. A separate six-process local trial retained 100 of 100 entries. Independent runners without shared storage and live production remain unverified.

## Reproducible checks

From the repository root, use the following offline probes. The first two pairs reproduce the original failure modes on the baseline commit. Comments show current expectations. They do not establish what a voice actually spoke.

```python
from core.content_qa import over_precise_number_phrases, shorts_language_diagnostics
from core.dedupe import is_same_subject
from src.narration_phrase_qa import score

for expected, observed in [
    ("twenty, one", "21"),                   # REVIEW, distinct list preserved
    ("1, 30", "one, thirty"),               # PASS, matching list
    ("15, 1945", "fifteen, nineteen forty-five"),  # PASS
    ("twenty-one", "21"),                    # PASS
    ("12%", "twelve"),                       # REVIEW
    ("the result rose", "the result fell"),  # REVIEW
]:
    print(score(expected, observed, language="english")["status"])
for a, b in [("कोन", "कौन"), ("नज़ारा", "नजारा")]:
    print(score(a, b, language="hinglish")["status"])  # REVIEW
print(score("ताक़त", "ताकत", language="hinglish")["status"])  # REVIEW
for value in ("nine point one two three four", "nine point one two three four five"):
    print(bool(over_precise_number_phrases(value)))  # False, True
script = {"scenes": [{"say": "The moon reflects light from the sun and lights the night sky."}]}
print(shorts_language_diagnostics(script, "hinglish")["invalid_scenes"])  # [0]
print(is_same_subject("Why does the moon shine", "चाँद क्यों चमकता है"))  # False
```

D-12 was measured by calling `scripts.release_review_package.main` with an empty temporary artifact root, `--automated-review --check-only --mode daily_news --source-run-id 1` and the baseline commit as `--build-commit`. No release credentials or upload confirmation were supplied.

### F-08 · PARTIAL

[F-08 repair evidence](status/F-08.md) now covers retries across workers sharing a job directory. Paid production remains disabled by default.

## Hygiene and acceptance boundary

- **H-01** · Literal `\n\n` occurs on line 55 of `.env.example`.
- **H-02** · Git tracks a root file named `-`.
- **H-03** · No root Python lockfile or standard lint/type configuration found. The repository does have npm locks.
- **H-09** · See the release decision and D-18. No hygiene repairs were made.

A1 exited successfully with warnings. A2 failed on both test runners. A12 matches within the manifest's recorded scope. A4 and A7 failed for the observed scheduled GS and NS builds. A11 has a translated-title counterexample. No complete A3, A5–A6, A8–A10 or A13–A16 acceptance is claimed. No 10-, 20- or 30-minute certification was attempted. No deferrals are assumed.

**Next task** · D-02 live comparison of hyphenated number compounds before wiring. Keep the existing import guard in place pending proof and owner approval.

**Rollback** · Revert the D-01 commit including its matching monitored digest. The original baseline commit was documentation only.

### Synthetic disclosure in final QA · REPAIRED, AWAITING PRODUCTION RUN

The News Shorts [run 53124449336](https://github.com/ay23-byte/ai-studio-automation/actions/runs/53124449336) recorded a synthetic flag and the disclosure line in the review description. Independent QA checked the flag but missed the line. For all three formats, preserve the disclosure ahead of length limits when the asset manifest records generated visuals. Check the exact line in the reviewed description and reject missing or negated evidence.

Local replay on 2 January 2027 used the original 26,245,669-byte MP4 and its matching manifest SHA-256. Running `python -m scripts.final_video_qa` changed FAIL (exit 1, one critical finding) to WARN (exit 0, zero critical findings). Both reports had nine warnings and four unverified findings. The disclosure, review contract, protected manifest and final QA suites ran 125 tests successfully. A fresh production build, human approval and private read-back remain unverified.
