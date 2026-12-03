# Remaining work audit (Phase 0)

Baseline: `main` at `62bbdd2` (M10 merged, PR #351), audited on 2026-12-03 from the
`arena/cfb906b7-ai-studio-automation` branch. Sections 1–11 retain the baseline findings
and original plan; this update distinguishes later work from production verification.

## Branch update — 2026-12-03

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

* Full `unittest discover`: **1,604 passed**. Full pytest: **1,643 passed, 18 skipped,
  802 subtests passed**, with one Starlette/httpx deprecation warning. Two later diagnostic
  regressions and the touched modules also passed focused tests. The 18 skips are the
  opt-in real Manim/Blender animation cases (`PV2_TEST_REAL_ANIMATIONS` was unset).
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
* PR #358 validation run **47194288256** passed all three jobs at head `54b36dc`; it does
  not validate later changes. In separate animation run **47194288244**, real Manim and
  Blender renderer jobs passed but the full-demo pipeline fallback failed. Its raw log was
  inaccessible; a missing `filelock` dependency was reproduced locally, and the workflow
  now installs and preflights it, but that change has not yet passed a new Actions run.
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

No completed Japan documentary MP4, independent full-video QA, fresh authorized YouTube
upload/read-back or production release certification has been obtained in this audit.
The security, deployment, restore-drill and missing-capability items below remain open.
No merge should be inferred from local tests or older CI results.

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

## 2. Pull-request reconciliation

| PR | Branch | `validate` | Finding |
|---|---|---|---|
| #352 | `studio/documentary-production-certification` | **FAIL** (`unit-tests`) | Review-only documentary trial. The build fails at "Build long-form video" with `Claims are not mapped to narration via claim_refs: C6.` (annotation on run 47123928250). The PR also replaced the Japan request with a GPS request and left the protected manifest stale. |
| #353 | `studio/production-evidence-hardening` | pass | Diagnoses a General Shorts run that could not read the private voice repository. Useful, independent of this work. |
| #354 | `studio/project-thumbnail-studio` | pass | Project Thumbnail Studio with editable designs and JPEG export. Not merged; its work is not present on `main`. |
| #355 | `studio/verified-build-checkpoints` | pass | Resume validates outputs against recorded checksums. Not merged. |
| #356 | `studio/master-prompt-evidence` | pass | Documentation only (`docs/MASTER_PROMPT_STATUS.md`). |
| #357 | `studio/documentary-claim-repair` | pass | Focused claim repair. **Does not fix the C6 failure**: it runs only when the research-quality gate fails, while C6 is raised later by the editorial gate. Its approach (anchored, source-constrained repair) is sound and is superseded by `core/claim_integrity.py` + `core/claim_repair.py`. |

No open PR duplicates merged work. #353–#356 are independent of the claim fix and remain
open for the owner to merge or close; this branch does not close them.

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
| Checkpoints | Job checkpoints, resume, recovery scripts (`core/jobs.py`, `core/recovery.py`, `scripts/build_with_recovery.py`) | PARTIAL — #355 adds output verification on resume and is unmerged |
| Thumbnails | Pipeline thumbnail compositor and uploader (`core/thumbnail.py`) | PARTIAL — the project Thumbnail Studio is only in #354 |
| Publishing | Private-by-default uploader, approval gate, read-back verification, duplicate ledger (`core/uploader.py`, `core/publish.py`, `core/release_gate.py`) | UNIT TESTED with a fake uploader; no fresh YouTube read-back on this baseline |
| Channel Studio | Channel identity, analytics shapes (`core/channel_studio.py`) | UNIT TESTED; credentialed analytics NOT VERIFIED |
| Backups | Studio backup, integrity check and isolated restore drill (`core/studio_backup.py`) | UNIT TESTED |
| Shorts | Daily news and general Shorts pipelines, dedupe, schedules | CI VERIFIED builds; scheduled run 47024098304 failed on the private voice |

## 5. Verified functionality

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

Both trial runs failed during research, before any render. No documentary MP4 exists on
the current implementation, so nothing downstream of the render (QA, approval, private
upload, read-back) has been exercised for the long-form path on this baseline.

### 6.5 Private YouTube upload is not verified on this baseline (P0)

Uploads are private by default and read-back is implemented, but the only recorded
read-backs are from older runs and were not inspected here. A fresh private upload and
remote privacy read-back are required before any upload claim.

## 7. Security review (preliminary)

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
* Checkpoint resume verification (#355) and the project Thumbnail Studio (#354) are
  unmerged.
* Analytics has no credentialed run; date and channel filters exist only in part.
* Backup and restore drill exists in tests; no disaster-recovery document.
* No Docker/Compose, health checks or structured deployment story.
* Eleven of the thirteen required documents do not exist.

## 11. Prioritized plan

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
