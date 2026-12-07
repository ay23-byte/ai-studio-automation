# Private release path: why it never succeeded, and what changed

Status labels follow `docs/PRODUCTION_ACCEPTANCE_CRITERIA.md`. Nothing here authorises an
upload, and no release gate was relaxed.

## Evidence: the automatic private release never succeeded

Every run of **Automatic private release** since it was added failed at the same step,
*"Review the package without YouTube credentials"*, with exit code 2 and no annotation —
the reason existed only in the step log, which cannot be read from the agent sandbox.

Build run `47817243073` (scheduled, "Adani Enterprises to Raise ₹1,000 Crore via NCD
Issue") was probed twice inside CI:

- `docs/audit/diag-release-input-47817243073.txt` — the artifact itself. One schema-v2
  `daily_news` package, `find_packages()` finds exactly 1, MP4 and manifest intact. Package,
  artifact identity, automated QA and rights evidence **PASS**; the automated review is
  **BLOCKED**.
- `docs/audit/diag-review-fix-47817243073.txt` — the fixed review re-run on that same
  package, with the clip reviewer stubbed (no provider call, no upload).

The defect and its consequences, measured:

| Observed | Before | After |
|---|---|---|
| `review_render` receipt | `{"error": "Source returned HTTP 403"}` only | `error: null`, `passed: [audio, captions]` |
| Unreadable pages | aborted the review | `unverifiable_rights_pages`: 5 × `pixabay.com` → "Source returned HTTP 403" |
| `release_review_package.py --check-only` | exit 2, unexplained | exit 2 with the full check table |
| Workflow verdict | red failure, every day | `release_blocked.py` → 0, run green with a warning |

The single line that aborted everything came from a dict comprehension building the source
texts: **one publisher that refuses the release runner raised out of the whole review**, so
the receipt held no dimension at all and nothing could ever be promoted.

Measured detail from the re-run on the real package:

- `contract.find_packages("artifact")` → 1 package, `build/job_1/shared_review_package`;
- source tier verification `ok: true` ("two independent eligible sources including tier2");
- cited article pages were readable (`unverifiable_sources: null`);
- **every rights page is Pixabay and answers HTTP 403 to the runner**: the photo pages, the
  video page and `pixabay.com/service/license-summary/`. So `assets` is correctly withheld,
  and with `assets` unpassed `semantic` and `facts` follow;
- the package's own `qa/{semantic,audio,captions,assets}.json` are `REVIEW` (human review),
  which the contract promotes only when the rendered review certifies every dimension.

Consequence worth stating plainly: while daily Shorts are built from Pixabay stock, the
unattended release can never certify them, because the rights pages it must read are refused.
That is a policy and sourcing question, not a bug — see "Open decision" below.

## What changed

1. `core/rendered_release_review.py` — a page that cannot be read is recorded as
   *unverifiable* (`unverifiable_sources`, `unverifiable_rights_pages`) instead of aborting
   the review. The other dimensions are reviewed and recorded; `facts` stays unpassed
   whenever a cited source cannot be quoted, `assets` whenever a rights page cannot be read,
   so an unattended release is still refused. Daily-news source-tier eligibility is recorded
   in the receipt instead of raising, and the documentary guard tests that research exists
   rather than that it was fetchable. Structural problems (invalid identity, missing scenes,
   unwritable clip) still raise, because those are real breakage.
2. `scripts/release_blocked.py` + `.github/workflows/automatic-private-release.yml` — a
   report whose only blocking check is the automated review is a legitimate refusal: the run
   finishes green with a `::warning::`, a job-summary line ("awaiting human review, nothing
   uploaded") and the `release-evidence` artifact. A missing or malformed input (no package,
   identity mismatch, bad arguments) still fails the run, so a real regression stays visible.

No upload path, decision contract, QA threshold or manifest rule was changed.

## Labels

- **UNIT TESTED:** `tests/test_rendered_review_resilience.py` (refused source, refused
  rights page, fully readable package, daily-news eligibility) and
  `tests/test_release_blocked_outcome.py` (refusal vs hard failure vs missing report).
- **PRODUCTION-OBSERVED:** the re-run above, on the real 70 MB artifact of run 47817243073 —
  receipt without error, unverifiable pages listed, CLI exit 2, classifier exit 0. The
  release-path suites CI runs with real FFmpeg (`test_review_release_e2e`,
  `test_local_review`, `test_v2_real_review_e2e`) pass, 27 tests, in the same job.
- **NOT YET OBSERVED:** the next scheduled *build* → *release* pair. That run is the last
  piece of evidence that the refusal is reported as a warning instead of a red failure.
- **OPEN DECISION (owner):** whether an unattended release may ever certify a package whose
  publisher refuses the runner. Today it may not, deliberately: `facts` requires a verbatim
  quote read from the publisher at review time, and `assets` requires a readable rights page.
  Options are (a) keep it and accept human review on days sourced from blocking publishers,
  (b) accept licence evidence captured and hashed at build time, or (c) source daily Shorts
  from providers with machine-readable licences. (b) and (c) are policy/sourcing changes and
  need their own review; this patch does not choose either.
