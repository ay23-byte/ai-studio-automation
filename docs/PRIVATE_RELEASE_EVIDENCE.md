# Private release path: why it refused, and what changed

Status labels follow `docs/PRODUCTION_ACCEPTANCE_CRITERIA.md`. Nothing here authorises an
upload, and no release gate was relaxed.

## Evidence: the automatic private release never succeeded

Workflow runs of **Automatic private release** since it was added: 8 failures, 1 skipped,
0 successes. Every failure stopped at the same step, *"Review the package without YouTube
credentials"*, with exit code 2 and no message in the annotation — the reason was only in
the step log, which the operator could not read from the agent sandbox.

Build run `47817243073` (scheduled, "Adani Enterprises to Raise ₹1,000 Crore via NCD
Issue") produced a **correct** artifact. Downloading it in a temporary diagnostic workflow
produced `docs/audit/diag-release-input-47817243073.txt`:

- one schema-v2 review package at `build/job_1/shared_review_package`, `mode=daily_news`,
  `video.mp4` present — `contract.find_packages()` finds exactly 1, so no package/contract
  mismatch exists;
- package identity, artifact identity and rights evidence all **PASS**;
- the automated review is **BLOCKED** because
  `qa/{semantic,audio,captions,assets}.json` are `REVIEW` (human-review states), the
  package needs an automated claim and source review report, and
  **"Rendered review did not pass assets, audio, captions, facts, semantic. Source returned
  HTTP 403"**.

The last line was the defect. In `core/rendered_release_review.py`, one publisher that
answers the release runner with HTTP 403 (or times out, or serves a non-text response)
raised out of `review_render`, so the receipt carried **only** an error and no dimension was
reviewed at all. Because the daily pipeline routinely cites publishers that block datacentre
IPs, the unattended release could never certify any daily Short.

## What changed

1. `core/rendered_release_review.py` — a page that cannot be read is now recorded as
   *unverifiable* (`unverifiable_sources`, `unverifiable_rights_pages`) instead of aborting
   the review. The remaining dimensions are reviewed and recorded; `facts` stays unpassed
   whenever a cited source cannot be quoted, and `assets` stays unpassed whenever a rights
   page cannot be read, so an unattended release is still refused. Daily-news source-tier
   eligibility (`verify_fact_sources`) is likewise recorded in the receipt as a result
   rather than a crash. Structural problems (invalid identity, missing scenes, unwritable
   clip) still raise, because those are real breakage.
2. `scripts/release_blocked.py` + `.github/workflows/automatic-private-release.yml` — a
   report whose only blocking check is *automated review* is a legitimate refusal: the run
   now finishes green with a `::warning::`, a job-summary line ("awaiting human review,
   nothing uploaded") and the `release-evidence` artifact. A missing or malformed input
   (no package, identity mismatch, bad arguments) still fails the run, so a real
   regression stays visible.

No upload path, decision contract, QA threshold or manifest rule was changed.

## Evidence and labels

- **UNIT TESTED:** `tests/test_rendered_review_resilience.py` (4 tests: refused source,
  refused rights page, fully readable package, daily-news eligibility) and
  `tests/test_release_blocked_outcome.py` (3 tests: refusal vs hard failure vs missing
  report). Affected release suites — `test_workflow_reliability`,
  `test_automatic_private_release`, `test_release_plumbing`, `test_review_release_e2e`,
  `test_daily_news_review_package`, `test_review_contract`, `test_workflow_audit` — pass
  (150 tests). Full local discovery: 1,741 tests, 0 failures (the 14 errors are sandbox
  gaps: no Streamlit/FFmpeg).
- **NOT VERIFIED:** the next scheduled build's release run. That run is the evidence that
  the refusal is reported as a warning instead of a red failure.
- **BLOCKED / open decision:** whether an unattended release may ever certify a package
  whose publisher refuses the release runner. Today it cannot, deliberately: `facts`
  requires a verbatim quote read from the publisher at review time. Options for the owner
  are (a) keep it and accept human review for such days, or (b) allow quotes to be checked
  against text captured and hashed at build time, which is a policy change and needs its
  own review.
