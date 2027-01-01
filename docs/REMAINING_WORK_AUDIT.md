# Remaining work audit (Phase 0)

## Current baseline — `44f602f5a8d013688d96278636caa817a2b2f37b`

This branch starts from the merged `main` head above. The earlier sections below are
historical snapshots; this section takes precedence where they disagree. A passing
workflow or merged PR is not by itself proof of a reviewed production video or upload.

### Repository and milestone reconciliation

* M1–M10 are represented on `main`. PR #358 added claim and reviewed-release safeguards;
  PR #359 added local media/checkpoint evidence and recovery safeguards. Both are merged.
* PR #360 added an explicit General Shorts voice choice. PR #361 added a project Thumbnail
  Studio and audition pronunciation controls. PR #364 improved documentary evidence-first
  retries; PR #365 added targeted Hinglish chapter repair. These are merged, but production
  effectiveness is not established merely by their merges.
* PR #352 remains a conflicting draft and its original documentary failed on orphan `C6`.
  PRs #354, #355 and #357 also remain conflicting drafts; their thumbnail, checkpoint and
  claim-repair work overlaps subsequent merges and must not be blindly merged. PR #353
  remains conflicting. PR #356 is a mergeable documentation-only PR whose evidence needs
  updating before use. No PR was merged or closed during this audit.
* PR #362 is a draft documentary replay; its current head had no checks reported at the
  time inspected. PR #363 is a draft isolated Shorts review-build trial. PR #366 is a draft
  documentary replay; its documentary build and unit-test jobs failed. These trial branches
  are evidence records, not a substitute for review against this baseline.

### CI and production evidence

* Main validation [47312146028](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47312146028)
  passed the unit, minimal-news and FFmpeg smoke jobs at `44f602f`. This validates that
  commit, not later branch changes or external production acceptance.
* Documentary trial [47311353335](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47311353335)
  failed at **Build long-form video**, before the review-package step. Its annotation reports
  Hinglish validation failures in chapters 6 and 7; the rejected candidate diagnostics also
  report seven claim-integrity errors, including unsupported numbers. The MP4 upload step
  reported no matching MP4. Diagnostic artifacts exist, but their contents and the full
  draft have not been independently inspected in this restricted environment. No factual
  claim or narration may be declared correct on the basis of these annotations.
* Shorts review-build [47305574500](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47305574500)
  completed its build and package steps with built-in Chatterbox; its private-reference
  steps were explicitly skipped and it performed no upload. An artifact is listed, but
  the finished video, voice quality, facts, licences and human-review decisions have not
  been independently inspected here. Its separate validation run failed unit tests.
* The failing unit-test annotations expose only exit code 1, not a traceback. To investigate
  without changing other branches or running any providers, the exact PR-head source archives
  were tested locally. On PR #363 head `475c57a`, two protected-manifest tests fail because
  `.github/workflows/general-shorts-review-recheck.yml` is absent from the stored manifest.
  On PR #366 head `4cdbb3a`, the same two tests fail because the stored hash of
  `.github/documentary-production-request.json` is stale. These are reproducible failures
  and likely causes of those CI failures; the inaccessible full CI logs prevent ruling out
  additional failures. Each PR owner must deliberately review the protected-file change,
  regenerate the manifest on that PR's own branch and rerun all checks. Do not disable the
  protection or copy a stale manifest into `main`.
* At this baseline, focused local claim, Hinglish, voice and protected-manifest tests passed
  **127 tests and 87 subtests** with the pinned local FFmpeg/FFprobe tools installed.
  Automated signal checks and tone fixtures do not establish speech, words, pronunciation,
  factual support or visual relevance.
* On the active narration-binding branch, the monitored production modules
  `core/pipeline.py`, `core/visual_integrity.py`, `core/news_short_evidence.py` and both review
  package builders changed deliberately; `docs/audit/protected-workflow-manifest.json` was
  regenerated from that checkout. A reviewer must confirm every hash change corresponds to this
  narration/render-identity work and nothing else. Local results on that branch with the pinned
  FFmpeg/FFprobe tools: **1747 pytest passed, 18 skipped, 923 subtests passed** and
  **1709 unittest tests OK**, including real offline FFmpeg Shorts/documentary render tests and
  the new tamper/missing/interrupted identity regressions. Draft PR #367 reports Actions run
  `47322432631` with `unit-tests`, `ffmpeg-smoke` and `news-collect-minimal-env` all **PASS**.
  CI passing code is still not production, upload or release evidence: no new production
  documentary, real provider narration, human review or YouTube read-back was performed.
* Cross-run state is now evidenced rather than assumed: the `automation-state` branch exists
  (`ff3d98e`, `state: news run 47260462307`) and its `publish_ledger.json` records two Shorts
  entries dated 2026-11-13 with `youtube_id` and `privacy_status: private`. This proves the
  save path ran at least once for news; it does **not** prove those remote videos are still
  private, because no YouTube read-back was possible here. The ledger merge was hardened so a
  stale runner (which restored before the upload and saves `built` with a later timestamp)
  cannot downgrade `uploaded`, drop `youtube_id` or lose `privacy_status`; a regression test
  covers both merge orders and determinism. A state save that fails after an upload is still
  undetected, and runner-local locks are not distributed coordination.
* The Japan documentary trial is **PREPARED, NOT AUTHORIZED, NOT RUN**; its offline preflight
  (request resolution, gate and upload unit tests) is recorded in
  `docs/JAPAN_DOCUMENTARY_TRIAL_RUNBOOK.md`. It stays blocked until authorization, credential
  presence, artifact retention, a named human reviewer and an authorized private test channel
  are confirmed. Secret listings are unreadable from this session (HTTP 403), so credential
  presence is **UNVERIFIED**; earlier pull-request runs reaching script generation suggest a
  research credential works but do not establish voice or visual provider access.

### Current blockers and priority order

1. **P0 — documentary and voice evidence:** keep claim/source/language gates fail-closed;
   establish exact narration-to-render/package identity and investigate real provider
   failures without treating machine checks as transcription or fact-checking. The original
   `C6` production draft remains unavailable; its successful resolution is not verified.
2. **P0 — external acceptance:** a controlled Japan documentary trial, complete human review,
   and a fresh authorized private YouTube upload/read-back remain **BLOCKED / NOT VERIFIED**.
   No trial is to run until its provider/API and Actions costs, credentials, diagnostic
   artifact access/retention, test channel and explicit authorization are understood.
3. **P1 — reliability:** verify recovery and checkpoint behavior with real offline media;
   preserve upload intents and avoid duplicate attempts. Existing locks and markers do not
   provide distributed coordination or prove an ambiguous upload did not succeed.
4. **P1/P2 — product:** validate the merged Thumbnail Studio, source/rights review and
   workspace paths with real users; public approval must remain separate and version-bound.
5. **P3 — operations/security:** the Streamlit dashboard is not authenticated; do not expose
   it publicly. Dependency scanning, rate limiting, secret storage, SSRF/path boundaries and
   an independent restore drill now exists (`scripts/restore_drill.py`, documented in
   `docs/BACKUP_AND_RESTORE.md`) but has never been run against a real production workspace
   from a separate machine, and archives are neither encrypted nor stored off-site. Some older
   architecture documentation incorrectly describes scheduled automatic private uploads and
   must be reconciled with the current review-first workflows.

The project is **not commercially production-ready**. Full contents of Actions artifacts,
real provider output, a complete human review and a fresh remote YouTube read-back were not
verified during this audit.

## Historical baseline — 2026-12-03 (superseded by the section above)

The current work branch starts at merged `main` commit
`8d2d43ae7b5710ec70d85678c9fe06f34e283b6d`. PR #358 was merged by the repository owner
at 21:22:08 UTC, with PR head `60550cb645d3ff2497d2a671ce177fa0a54260fc`. The historical
Phase 0 audit in sections 1–11 describes the earlier `62bbdd2` baseline; the update below
and the current status table take precedence where they differ. **No real documentary
or YouTube success is implied by the merge.**

### PR #359 work (historical snapshot; now merged)

* Narration now checks phrase count, finite durations, full FFmpeg decode and a
  permissive non-silence threshold before assembling atomically. The report binds the
  assembled audio SHA-256 to its timing and screening evidence. Chatterbox's phrase cache
  uses SHA-256 (older size-only cache entries regenerate). Screening detects some missing,
  corrupted or silent audio; it cannot recognize words, establish completeness or prove
  the speaker is natural. A test tone can pass; complete human listening remains mandatory.
* File-bearing checkpoints verify their recorded SHA-256 outputs; legacy checkpoints
  without digests rerun those stages. Documentary split beats restore all saved parts,
  while Shorts record exact build-relative visual and source-sidecar hashes. Packaging
  refuses missing, altered, unrecorded, escaping or legacy unverified visual evidence
  instead of substituting an old basename. Changed or absent source metadata is not
  upgraded to trusted provenance. Fresh visual-attempt directories prevent a retry from
  inheriting an older sidecar. These local hashes are not signatures against a malicious
  actor who can rewrite both files and records.
* Automatic recovery and manual resume re-read the job while holding both the local job
  and default review-package locks. They refuse completed/linked jobs, existing renders,
  and release-intent/report evidence at the job or default package location. A successful
  offline FFmpeg resume now exercises real finalisation under both locks, alongside the
  contention and failure tests. These locks cover only cooperating processes using the same
  storage and paths; direct pipeline calls, separate runners, nondefault packages and older
  code are not globally serialized.
* Standard Shorts, long-form and reviewed-news packages fail audio QA for missing/failed
  metering or narrators outside the recognised production-adapter allowlist (`edge`,
  `nvidia_magpie`, `chatterbox`). Long-form also refuses an unrecognised/robotic narrator
  before rendering by default. `LONGFORM_ALLOW_ROBOTIC_NARRATION=1` permits a diagnostic
  build but does not make that package releasable. Neither a provider label nor automated
  metering proves speech, spoken words, completeness, voice identity or naturalness.
* Documentary dossiers bind every visual and sidecar (including missing-sidecar state) and
  their previews. The renderer rechecks them and the captions/rights dossier before promoting
  a candidate MP4; a render identity then binds those records plus the script, the screened
  narration WAV/synthesis report and the phrase timings to that video. Content-addressed
  segment reuse also checks inputs, settings, FFmpeg and the cached segment. The long-form
  package requires that identity and rechecks source/sidecar and staged-copy hashes. All three
  package builders stage replacement with backup restoration on ordinary failures. Legacy
  evidence needs rebuilding; crashes can leave a named backup rather than a package in the
  expected location.
* Reviewed-news packages now verify the exact script, visual media and sidecars, scene text,
  per-scene voice reports/audio, video, captions, narration mix and rights records against
  renderer evidence. Avatar replacement updates the video identity; technical and audio QA
  must bind to that video and renderer manifest or the package is blocked. Unbound or missing
  advisory semantic, caption and asset checks remain `REVIEW` and require human inspection;
  a bound failing check blocks approval. News package replacement is also staged. Offline
  real-FFmpeg tests exercise the news renderer through packaging with diagnostic **tones**,
  simulated QA, and a mocked avatar test. Those are not provider, rights, visual-context,
  presenter, spoken-word, human-review or release proof.
* Reviewed-news visual cuts now include the inter-scene narration pauses and final audio
  tail. Cumulative frame rounding prevents drift, and the producer checks actual segment
  and output frame counts. All three editors now start their final mix fade after narration
  ends rather than during the last spoken beat. Older news renders without timing evidence
  must be rebuilt. Diagnostic FFmpeg tests check four source colours around the news cuts
  and the final-tone level in news and Shorts; documentary fade wiring is unit-tested.
  These are not natural-speech, presenter or editorial-quality tests.
* The footage-source workflow runs full unittest discovery, but its previous abbreviated
  dependency install left `filelock`, FastAPI and `pytest` absent in a clean environment;
  their test modules failed to import. It now installs the common CI and development
  requirements and runs `pip check` before testing. The workflow's existing last step still
  attempts live, read-only archive and stock-provider searches on a matching pull request;
  it may use configured provider keys and quota. Its billing and Actions-minute costs have
  not been confirmed, and the live step was not run locally.
* Final local validation on this worktree: `unittest discover` **1,689 tests passed** in a
  clean environment with the footage workflow's corrected requirements; full pytest
  **1,727 passed, 18 skipped, 913 subtests passed** (one Starlette/httpx deprecation
  warning); and the requests/Pillow-only news environment **176 tests passed**.
  Workflow-reliability, protected-manifest and news QA shell regressions passed **67 tests,
  415 subtests**. The skipped pytest cases are opt-in real-animation tests. At that snapshot
  the branch had not yet passed its own GitHub Actions validation; PR #359 later passed and
  was merged. Test tones and fake adapters are not live-provider or YouTube evidence.

### Pull-request reconciliation at the earlier baseline

Checked against current `main` on 2026-12-03. Mergeability is a point-in-time GitHub
assessment; green checks at an older head do not validate a merge with current `main`.
No PR was merged or closed during this reconciliation.

| PR | Current state | Disposition |
|---|---|---|
| #352 | Draft, conflicting; historical validation failed | Retain as historical GPS trial evidence; documentary C6 failure and stale protected manifest still need a successful current trial, not a blind merge. |
| #353 | Open, conflicting; historical checks green | Voice-repository diagnostic is useful; inspect and reconcile against current main before integrating. |
| #354 | Draft, mergeable; historical checks green | Thumbnail Studio remains unmerged. Do not merge a draft or substitute its UI for verified P0 work. |
| #355 | Draft, conflicting; historical checks green | Not merged. The current work branch independently adapts checksum/resume protection, output preservation and visual-path fixes; review its migration limits and do not blindly merge #355. |
| #356 | Open, mergeable; historical checks green | Documentation-only coverage report; review for staleness and overlap with #358 before any merge. |
| #357 | Draft, conflicting; historical checks green | Narrow claim repair is partly superseded by #358; current production claim mapping remains unverified. |
| #302, #86 | Open, mergeable | Older archival-download and visual-beat work; review relevance, tests and current baseline before action. |
| #318, #288, #285, #258, #256, #255, #251, #226, #87, #37, #28, #10, #2 | Open, conflicting | Older work needs individual reconciliation; mergeability is not a substitute for functional or security review. |

### Current CI and trial evidence

* PR #358 final-head validation [47201857045](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47201857045)
  passed unit, minimal-news and FFmpeg jobs. Animation run
  [47201857313](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47201857313)
  passed its Manim, Blender and full-pipeline fallback jobs; two optional jobs were skipped.
* Post-merge `main` validation [47205884748](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47205884748)
  completed **successfully** at `8d2d43a`: `unit-tests`, `news-collect-minimal-env` and
  `ffmpeg-smoke` all passed.
* Documentary run [47201856811](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47201856811)
  completed with the **build skipped**; it is not a production trial or render. The last
  attempted Japan run [47194288280](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47194288280)
  failed pre-render with four integrity errors and two warnings, including orphan `C12`
  and unsupported `1945`. No documentary MP4 was produced or independently inspected.
  The original #352 run failed on `C6`; current safeguards have regression coverage but
  have not been proven against that unrecovered production draft.
* General Shorts scheduled run [47268697173](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47268697173)
  failed at **Fetch private General Shorts voice reference**; the build and review-package
  steps were skipped. Its annotation says `Not Found`, which alone does not distinguish a
  missing repository from an inaccessible or misconfigured reference.
* No fresh authorized private upload/read-back, independent human review of a full video,
  remote duplicate-prevention drill or release certification has been demonstrated.
  Provider-backed trials also require confirmation that the actual provider accounts and
  Actions usage cannot incur charges: `FREE_ONLY_MODE` disables paid AI-video paths, but
  does not prove that configured text/vision accounts or runner minutes are free.

## Merged PR #358 update — 2026-12-03

### Implemented and locally tested

* Claim integrity now reports all detected issues, keeps all claims mapped even when
  labelled unspoken, constrains automatic repair to existing anchored evidence, and
  invalidates stale claim attestations after revisions. This is a heuristic traceability
  check, not independent fact-checking or proof of the production C6 case. Long-form
  generation can now retain opt-in, explicitly rejected draft/report diagnostics before
  a job exists; provider/parse failures or an abrupt runner loss can still leave none.
* Scheduled Shorts/news builds and the documentary follow-on are review-only; private
  release requires separate, complete human decisions for the exact package. The complete
  manifest, a per-build random package identity, video, captions, optional thumbnail and
  QA hashes bind the decisions, including publish metadata. Older packages without the
  instance ID or with a partial fingerprint require rebuilding and new review.
* Local, news, documentary, shared-package and v2 private-release paths recheck the
  reviewed metadata, verified channel and remote privacy. The local public calendar requires
  a separate exact-snapshot approval for the video, remote metadata, disclosure and schedule.
  Decision files and UI confirmations are attestations, not authentication; do not expose
  the unauthenticated dashboard. YouTube does not provide a reliable original-file or
  thumbnail checksum: the SHA marker is description metadata, and the thumbnail still
  needs inspection in Studio.
* Review-package builders, decision writes and release readers share a lock outside the
  replaceable package directory. Rebuilds refuse to erase upload intents, legacy release
  locks, receipts or release reports, and reject unrecognised nonempty output directories.
  A second local content-hash intent guards reviewed core uploads sharing the configured
  build directory. Regression tests cover a real concurrent build/release, process exit,
  ambiguous retries, known-ID recovery and multiple local entry points. Documentary
  certification must also match the digest approved by the human reviewer. The built-in
  v2 adapter routes known-ID reuse through the shared content guard.
* V2 can produce a shared review package and resume a reviewed private release without
  re-rendering; it rejects demo research and declared mock/tone/espeak/silence narrators,
  retains licence URLs and fails closed on unknown remote synthetic provenance. Narrator
  labels are not proof of speech quality. Its disclosure remains unspecified unless
  explicitly supplied; unspecified is not a verified true/false value.

### Validation evidence for the later local changes

* Prior local `unittest discover`: **1,606 tests passed**. Full pytest: **1,643 passed,
  18 skipped, 802 subtests passed**, with one Starlette/httpx deprecation warning. Two later
  diagnostic regressions and the touched modules also passed focused tests. The 18 pytest
  skips were opt-in real Manim/Blender animation cases (`PV2_TEST_REAL_ANIMATIONS` was unset).
* Minimal news environment (requests and Pillow only): **164 tests passed**, with
  non-fatal unclosed-file `ResourceWarning`s in the news writer and one test.
* Explicit FFmpeg smoke: Shorts render **3 passed**; shared/local/v2 review handoff
  **27 passed**; cinematic **2 passed**; release certification **1 passed**; archival
  integration **3 passed**; footage/source adapters **83 passed, 41 subtests passed**.
  Local FFmpeg was 7.0.2; FFprobe was the static build reported as `N-66595-gc2b38619c0`.
* The v2 handoff test uses the real v2 Editor, FFmpeg and FFprobe for a 1080×1920
  H.264/AAC render and decode. Its one-second tone is **not speech**; the QA verdict,
  review decisions and YouTube adapter are fixtures. It does not demonstrate a real
  narrator, an independently reviewed production video or a YouTube upload.
* PR #358 validation run **47194288256** passed all three jobs at older head `54b36dc`.
  In animation run **47194288244**, real Manim and Blender renderer jobs passed but the
  full-demo pipeline fallback failed. Its raw log was inaccessible; a missing `filelock`
  dependency was reproduced locally but the original traceback was not confirmed. The
  later final-head animation run passed after the workflow's dependency change (above).
* Documentary run **47194288280** at `54b36dc` failed before rendering: its annotation
  reports four claim-integrity errors and two warnings, including orphan `C12` and a
  narration year `1945` not recorded in its referenced claims. No MP4 artifact was
  produced. Its full script/report were not retained by that older workflow; do not infer
  which sources support the omitted details. The new diagnostic retention is locally tested
  but has not yet been exercised by a real documentary failure.

### Open safety and production limits

The local locks and intent records do not coordinate independent machines, build roots,
fresh GitHub Actions runners, or mixed-version workers that use different/no locks. Stop
and upgrade older workers before operating on the same package; preserve legacy lock files.
These locks are not power-loss durability guarantees. Uploads-playlist
and search results can lag: a missing marker does not establish that an ambiguous upload
failed. The manual workflow's prior-attempt checkbox is a human attestation, not durable
cross-runner deduplication. Preserve prior evidence, inspect YouTube Studio and reconcile
any known ID before considering a retry. A distributed durable coordination mechanism is
still needed for a stronger guarantee.

Standard Shorts and documentaries now record a render identity before any render begins and
update it only after the candidate passes every recheck. The identity hashes the MP4, captions,
visual/rights evidence and the exact script, narration WAV, synthesis report and voice timings;
the standard-Short identity also hashes the asset manifest and scene timings. A render writes
`status: rendering` first, rechecks the voice stage and visual dossier both before and after the
renderer runs, promotes the candidate atomically, and only then writes `status: complete`. The
package builders verify that identity against their own copies and against the build inputs
before touching an existing package, and again after staging. Interrupted, failed, or mismatched
renders keep the previous MP4 and a `rendering` record, and packaging refuses it.

Limits remain. The identity is a local content hash, not a signature or a trusted timestamp: a
process that can rewrite the artifacts and the record together is not detected, and the hashes
do not prove that the WAV contains the requested words or a particular speaker. Existing
documentaries and Shorts rendered before this change have a missing or v1 identity and are
refused at packaging; rebuild them rather than editing the record. Package evidence is only as
strong as the machine and paths that produced it.

No completed Japan documentary MP4, independent full-video QA, fresh authorized YouTube
upload/read-back or production release certification has been obtained in this audit.
The security, deployment, production restore-drill and missing-capability items below remain open.
PR #358's merge and the later main CI result are recorded above; neither establishes production acceptance.

## 1. Scope, method and evidence limits

Inspected: every Python package (`core/`, `src/production_v2/`, `scripts/`, `pages/`,
`backend/api/`, `run.py`, `run_daily.py`, `dashboard.py`), all 38 GitHub Actions workflows,
the 179 test modules, the schemas and configuration, the documentation set, the open pull
requests and the recent Actions runs.

Evidence that could be collected from the audit sandbox:

* **Actions job and step conclusions, and check-run annotations** (read through the
  GitHub API). Annotations carry the failure reason a workflow wrote with `::error::`.
* **Local reproduction.** The complete test suite was run locally against the baseline and
  against PR #352's head, with FFmpeg 7.0.2 and FFprobe present.
* **Source reading** of the production data flow.

Evidence that could **not** be collected here, and is therefore never claimed:

* Raw Actions logs (`results-receiver.actions.githubusercontent.com` is unreachable) and
  job summaries.
* Workflow artifacts, including rendered MP4 files (`productionresultssa*.blob.core.windows.net`
  is unreachable). A run that uploads an MP4 is not a reviewed MP4 in this audit.
* Any live provider, YouTube channel or OAuth account.

Status vocabulary: IMPLEMENTED, UNIT TESTED, INTEGRATION TESTED, CI VERIFIED, PRODUCTION
VERIFIED, PARTIAL, NOT VERIFIED, BLOCKED (needs external access), FAIL.

## 2. Pull-request reconciliation (historical `62bbdd2` snapshot)

The following records the earlier audit; use the current status table above for mergeability
and for work subsequently incorporated in #358.

| PR | Branch | `validate` | Finding |
|---|---|---|---|
| #352 | `studio/documentary-production-certification` | **FAIL** (`unit-tests`) | Review-only documentary trial. The build fails at "Build long-form video" with `Claims are not mapped to narration via claim_refs: C6.` (annotation on run 47123928250). The PR also replaced the Japan request with a GPS request and left the protected manifest stale. |
| #353 | `studio/production-evidence-hardening` | pass | Diagnoses a General Shorts run that could not read the private voice repository. Useful, independent of this work. |
| #354 | `studio/project-thumbnail-studio` | pass | Project Thumbnail Studio with editable designs and JPEG export. Not merged; its work is not present on `main`. |
| #355 | `studio/verified-build-checkpoints` | pass | Resume validates outputs against recorded checksums. Not merged. |
| #356 | `studio/master-prompt-evidence` | pass | Documentation only (`docs/MASTER_PROMPT_STATUS.md`). |
| #357 | `studio/documentary-claim-repair` | pass | Focused claim repair. **Does not fix the C6 failure**: it runs only when the research-quality gate fails, while C6 is raised later by the editorial gate. Its approach (anchored, source-constrained repair) is sound and is superseded by `core/claim_integrity.py` + `core/claim_repair.py`. |

At that earlier baseline, #353–#356 were judged independent of the claim fix. Their
current conflicts, overlap and draft status are recorded in the current table above;
none should be merged or closed automatically.

## 3. Actions evidence (recent runs)

| Run | Workflow | Result | Note |
|---|---|---|---|
| 47123928250 | Documentary build on PR #352 | FAIL, step "Build long-form video" | `[Research] Long-form script failed, nothing was built: ValueError: Claims are not mapped to narration via claim_refs: C6.` No MP4 was produced (`No files were found with the provided path: output/longform_*.mp4`). |
| 47120731351 | Documentary build on PR #352 (first attempt) | FAIL, same step | Same class of failure. |
| 47123928240 | `validate` on PR #352 | FAIL, job `unit-tests` | Root cause in §6.2. `news-collect-minimal-env` and `ffmpeg-smoke` passed. |
| 47120316902 | `validate` on `main` (`62bbdd2`) | pass | All three jobs. |
| 47161709859 | `validate` on PR #358, head `6246ffe` | CANCELLED / not verified | `unit-tests` exhausted its 20-minute job limit at `Install FFmpeg and FFprobe`; both test steps were skipped. The other two jobs passed. No CI test-suite success may be claimed for this run. |
| 47161710112 | Documentary build on PR #358, head `6246ffe` | FAIL | Claim integrity reported nine errors, including `S1`, `S2`, `S3`, `S4`, `S8` used as unknown `claim_refs` in section 4. The script failed before rendering; no MP4 was produced. A different failure does not establish that the original C6 production case is resolved. |
| 47167713815 | `validate` on PR #358, head `e56c56e` | pass | All three jobs passed at this older head. This does not validate subsequent changes. |
| 47167713774 | Documentary build on PR #358, head `e56c56e` | FAIL | Four integrity errors and one warning, including unknown `S1`, `S5`, `S8` claim references and unsupported numeric narration. Failed before rendering; no MP4. Full script and report were not recovered. |
| 47024098304 | General Shorts (scheduled) | FAIL | Private voice repository unreadable; diagnosed by #353. |
| 47146535514 | Daily news Short | pass | Build for automatic private release; upload read-back not visible from here. |

## 4. Existing functionality

| Area | What exists | Status |
|---|---|---|
| Projects | Persistent SQLite projects, plans, jobs, stages (`core/projects.py`, `core/db.py`, `backend/api/app.py`) | INTEGRATION TESTED |
| AI workspace | Approved script plans per project (`core/workspace.py`) | UNIT TESTED |
| Script Studio | Versioned revisions, storyboard edits, per-source and per-claim human review (`core/script_studio.py`, `pages/6_Script_Studio.py`) | INTEGRATION TESTED |
| Research | Documentary research engine, source-evidence capture, research verification reports, human review states (`core/documentary_research_engine.py`, `core/research_verification.py`, `core/source_evidence.py`) | INTEGRATION TESTED; live providers NOT VERIFIED here |
| Claims | Claim ledger with source IDs and evidence notes; Stage 2 editorial gate | PARTIAL — see §6.1 |
| Storyboard | Visual beats, anchors, completion and validation (`core/documentary_storyboard.py`) | UNIT TESTED |
| Assets | Asset Studio, licensing, provenance, archival and footage providers (`core/asset_studio.py`, `core/footage_*.py`, `core/asset_licensing.py`) | INTEGRATION TESTED with offline providers; live providers NOT VERIFIED here |
| Voice | Edge, Chatterbox, Magpie and espeak providers, auditions, pronunciation map, fallback report (`core/voice.py`) | UNIT TESTED; production voice depends on runner access to the private reference |
| Editing | Long-form and Shorts editors, EDL, finishing, timeline previews (`core/editor_*.py`, `core/documentary_edl.py`, `core/timeline*.py`) | INTEGRATION TESTED with real FFmpeg |
| Rendering | FFmpeg pipeline with real renders in CI (`ffmpeg-smoke`) | CI VERIFIED for Shorts, review packages and cinematic renders |
| QA | Content, visual, audio, caption, semantic and release QA; stage gates; release certification | INTEGRATION TESTED |
| Checkpoints | Job checkpoints, resume, recovery scripts (`core/jobs.py`, `core/recovery.py`, `scripts/build_with_recovery.py`) | PARTIAL — this unmerged branch verifies output digests and guards local resume; distributed coordination and production validation remain open |
| Thumbnails | Pipeline thumbnail compositor and uploader (`core/thumbnail.py`) | PARTIAL — the project Thumbnail Studio is only in #354 |
| Publishing | Private-by-default uploader, approval gate, read-back verification, duplicate ledger (`core/uploader.py`, `core/publish.py`, `core/release_gate.py`) | UNIT TESTED with a fake uploader; no fresh YouTube read-back on this baseline |
| Channel Studio | Channel identity, analytics shapes (`core/channel_studio.py`) | UNIT TESTED; credentialed analytics NOT VERIFIED |
| Backups | Studio backup, integrity check and isolated restore drill (`core/studio_backup.py`, `scripts/restore_drill.py`) | UNIT TESTED; local drill only, no production disaster-recovery run, off-site retention or encryption |
| Shorts | Daily news and general Shorts pipelines, dedupe, schedules | CI VERIFIED builds; scheduled run 47024098304 failed on the private voice |

## 5. Verified functionality (historical `62bbdd2` baseline)

* `validate` on `main` (`62bbdd2`): `unit-tests`, `news-collect-minimal-env` and
  `ffmpeg-smoke` all pass (run 47120316902).
* Locally, on the baseline: 1,547 tests collected; the suite passes except for the two
  manifest tests that this branch's own edits are expected to invalidate.
* FFmpeg-dependent tests execute with a real encoder in the `ffmpeg-smoke` job; they are
  not skipped there.
* The private-release code path is exercised end to end with a fake uploader and real
  FFmpeg (`tests/test_review_release_e2e.py`).

## 6. Critical bugs

### 6.1 Documentary claim mapping (P0, reproduced)

* **Symptom.** `Claims are not mapped to narration via claim_refs: C6.`
* **Data flow.** `generate_longform_script` → language gate → storyboard gate →
  research-quality gate → `validate_documentary_script` (Stage 2) → runtime gate.
  The Stage 2 gate raised on the *first* problem with a one-line message.
* **Root cause.** A model draft may contain a claim that no section references. The only
  response was a full-script rewrite (up to three attempts), which is expensive, loses
  good material and often reproduces the same orphan. There was no data model that
  distinguished a mapping error from a claim the narration never states, no stable
  section identity, and no validation output that named the segments to fix.
* **Why #357 does not fix it.** Its repair runs only when `validate_longform_research_quality`
  fails. In the failing run the dossier passed that gate and failed later at Stage 2.
* **Fix on this branch.** `core/claim_integrity.py` and `core/claim_repair.py` (commit
  `f0ff8ae`), wired into `core/script_engine.py` and `core/documentary_editorial_engine.py`.
  Follow-up work retains the old gate: every unmapped claim remains an error even if labelled
  `unspoken`. Source IDs used as claim IDs can be corrected only against an existing source
  link and a matching narration anchor, with an audit record and pending human review.
  Numeric checks are heuristic, not a proof of coverage or source support; written-out
  numbers and semantic meaning require human review. Machine repair no longer creates
  claim-to-source links from an unverified model suggestion. The original C6 case has
  offline regression coverage but has **not** been verified by a successful production run.

### 6.2 Failing `unit-tests` job on PR #352 (P0, reproduced)

* **Failing tests.** `test_protected_workflow_manifest`:
  `test_manifest_matches_a_fresh_read_of_the_checkout` and
  `test_protected_workflow_file_set_and_hashes_are_unchanged`.
* **Root cause.** Commit `a77715e` changed the protected file
  `.github/documentary-production-request.json` without regenerating
  `docs/audit/protected-workflow-manifest.json`. The manifest test is doing its job.
* **Process gap.** Nothing forces a protected-file change and the manifest to move
  together, so a production trial can leave the branch red.
* **New CI blocker.** Run 47161709859 was cancelled after 20 minutes in the unit job's
  FFmpeg installation step. Neither unittest nor pytest ran. A pinned, checksum-locked
  fallback installer replaces that apt-dependent step on this branch; both full test
  commands and the separate FFmpeg smoke job remain in place. Run 47167713815 passed
  all jobs at head `e56c56e`; later branch changes need their own CI result.

### 6.3 Chatterbox reference fingerprint cache (P1, reproduced)

`core/voice.py` memoised the reference-audio digest on
`(st_dev, st_ino, st_size, st_mtime_ns, st_ctime_ns)`. Two in-place writes of the same
size inside one filesystem timestamp tick leave that tuple unchanged, so the previous
speaker's fingerprint was reused. The test
`test_reference_identity_is_part_of_phrase_cache_signature` fails on filesystems with
coarse timestamps and passes elsewhere: a flaky test and a real voice-consistency bug.
Fixed on this branch by hashing the content on every call.

### 6.4 Documentary production has no completed MP4 (P0)

The documented trial attempts failed during research, before any render. No documentary
MP4 from this trial has been obtained or independently reviewed, and a fresh successful
long-form production, private upload and remote read-back have not been demonstrated.
Offline real-FFmpeg and fake-uploader tests exercise parts of the downstream path but do
not establish production acceptance.

### 6.5 Private YouTube upload is not verified on this baseline (P0)

Uploads are private by default and read-back is implemented, but the only recorded
read-backs are from older runs and were not inspected here. A fresh private upload and
remote privacy read-back are required before any upload claim.

## 7. Security review (preliminary, historical baseline)

Items 8–9 below describe gaps found at `62bbdd2`; #358 added exact-snapshot public
approval and stricter read-back to the reviewed release paths described above. A fresh
credentialed security and upload audit is still required, and unreviewed or low-level
entry points must not be assumed safe merely from those tests.

Positive findings from a static pass over `core/`, `scripts/`, `src/`, `pages/`, `backend/`:

* no `shell=True`, `eval`, `exec`, `pickle.load` or `yaml.load` in production code;
* every `subprocess` call site is covered by a static timeout test
  (`tests/test_runtime_limits.py`), and every HTTP request by a timeout test;
* no hardcoded key, token or secret pattern; secrets come from the environment;
* the local API requires a ≥32-character bearer token compared with
  `secrets.compare_digest`, validates input with strict pydantic models and restricts
  hosts with `TrustedHostMiddleware`;
* uploads are private by default; public release is gated on an explicit approval.

Risks and gaps to address:

1. **No rate limiting** on the local API or the Streamlit dashboard.
2. **The dashboard has no authentication.** It is safe only as a localhost application;
   a hosted deployment would expose project data and actions.
3. **OAuth refresh tokens live in environment variables / GitHub secrets.** There is no
   encrypted token store, rotation or per-channel scoping.
4. **Actions are pinned by tag, not by commit SHA** (supply chain).
5. **The protected manifest is regenerated by hand.** A stale manifest is a review-process
   failure, not a code failure, and nothing prevents it.
6. **Path handling** for artifacts and downloads must be reviewed for traversal and SSRF;
   the static pass did not find a user-controlled path that reaches the filesystem without
   validation, but this needs a dedicated test, not a grep.
7. **No dependency scanning** in CI.
8. **Public-release authorization is not version-bound** in the existing uploader:
   `ALLOW_PUBLIC_PUBLISH` and `authorized=True` can permit scheduling or a visibility
   change without matching the exact reviewed video and current remote metadata. This is
   an open P0 safety gap, not a verified approval policy.
9. **Some local upload paths treat remote read-back as best-effort**, despite the requested
   mandatory private-privacy verification. Strict Channel Studio release is different;
   every upload path must fail closed before recording success.

## 8. Test failures, flakiness and coverage gaps

* PR #352: two manifest tests fail (§6.2). Reproduced locally.
* Chatterbox fingerprint test: environment-dependent (§6.3).
* 18 tests skip when optional tools are absent. The `ffmpeg-smoke` job installs FFmpeg so
  the render tests run there; the `unit-tests` job also installs FFmpeg.
* No test covers a *successful* `generate_longform_script` run with claim repair before
  this branch; no test covers claim references through reordering, regeneration or
  versioning before this branch.
* CI has no lint, static-analysis, type-check, security or workflow-lint job.

## 9. Technical debt

* `core/pipeline.py` (1,941 lines) and `core/script_engine.py` (~1,800 lines) are large;
  `generate_longform_script` mixes generation, repair and validation.
* 38 workflows, several of them near-duplicates for the three pipelines.
* Model IDs and provider lists are configured per workflow.
* The documentation set is large (43 files) but has no installation, configuration,
  provider, runbook, security, backup, CI-policy, acceptance or release documents.
* No container or compose definition; deployment is local-only by design.

## 10. Missing production capabilities

* Long-form documentary: no completed, validated MP4; no production report.
* Shorts: reproducible generation exists; a fresh private-reference run is blocked on
  runner access to the private voice repository (#353).
* #355 remains unmerged; this branch independently adds local checkpoint verification,
  with production validation outstanding. The project Thumbnail Studio (#354) is unmerged.
* Analytics has no credentialed run; date and channel filters exist only in part.
* Backup, isolated restore and a machine-readable drill now exist (`scripts/restore_drill.py`,
  `docs/BACKUP_AND_RESTORE.md`) and are tested locally; no production disaster-recovery run,
  off-site retention, archive encryption or operator-signed evidence exists.
* No Docker/Compose, health checks or structured deployment story.
* Eleven of the thirteen required documents did not exist at the audit baseline. On
  this branch `docs/INSTALLATION.md`, `docs/CONFIGURATION.md`, `docs/PROVIDER_SETUP.md`,
  `docs/SECURITY.md`, `docs/CI_POLICY.md`, `docs/BACKUP_AND_RESTORE.md` and
  `docs/JAPAN_DOCUMENTARY_TRIAL_RUNBOOK.md` were added and were checked against the code
  and workflows, not against a production run. Acceptance and release reports still
  exist only as templates/historical documents until a real trial is recorded.

## 11. Prioritized plan (historical; current status above)

**P0 — unblock production**

1. Claim-integrity model, evidence-based repair and tests (done on this branch, commit
   `f0ff8ae`).
2. Fix the failing `unit-tests` root causes: regenerate the protected manifest with every
   protected-file change; remove the stat-keyed reference digest cache (done).
3. Re-run the documentary production trial on this branch and validate the MP4.
4. Verify the private upload path with a remote privacy read-back.
5. Confirm that missing narration or invalid output stops the stage (fail-closed tests
   exist; re-verify after the claim change).

**P1 — reliability**

6. Merge or supersede #353–#356; add resume output verification and the Thumbnail Studio.
7. Voice: deterministic provider tests, silence/corrupt-audio detection evidence,
   Japanese pronunciation entries.
8. CI: lint, static analysis, security and workflow validation; a CI policy document.

**P2 — product completeness**

9. Research quality report per production; contradiction and freshness checks.
10. Dashboard states and real metrics; analytics with freshness indicators.
11. Channel Studio upload history and audit trail.

**P3 — commercial readiness**

12. Security audit with automated boundary tests; dependency scanning; action pinning.
13. Backup and disaster-recovery drill and document.
14. Docker/Compose for optional hosted deployment, with the local path kept primary.
15. Acceptance report and release certification with evidence for every claim.
