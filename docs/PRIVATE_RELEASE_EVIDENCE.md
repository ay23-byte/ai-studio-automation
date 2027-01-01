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
unattended release could never certify them, because the rights pages it must read are
refused. That is the decision recorded below.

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

3. **Licence evidence captured and hashed at build time** (owner decision, 2026-12) — see
   `docs/LICENCE_EVIDENCE_POLICY.md`. For providers whose licence pages refuse CI runners
   (currently Pixabay only), the build records the provider's own API record for the exact
   item, hashes it into the manifest, and the review accepts it *only* when the live page
   cannot be read and every policy check passes. Live pages always take precedence, every
   settled URL is written to the receipt (`captured_rights_pages`) and to the release report,
   and an edited record is refused because the manifest identity check fails first.

No upload path, decision contract, QA threshold or manifest rule was changed. The rights
gate still refuses an asset whose recorded licence is unusable, still refuses `facts` without
a readable publisher quote, and still requires a definitive `qa/*.json` PASS.

## Labels

- **UNIT TESTED:** `tests/test_rendered_review_resilience.py` (refused source, refused
  rights page, captured record accepted, edited record refused, release-report annotation,
  daily-news eligibility), `tests/test_licence_evidence.py` (what the policy accepts and
  refuses) and `tests/test_release_blocked_outcome.py` (refusal vs hard failure vs missing
  report).
- **PRODUCTION-OBSERVED:** the re-run above, on the real 70 MB artifact of run 47817243073 —
  receipt without error, unverifiable pages listed, CLI exit 2, classifier exit 0. The
  release-path suites CI runs with real FFmpeg (`test_review_release_e2e`,
  `test_local_review`, `test_v2_real_review_e2e`) pass, 27 tests, in the same job.
- **NOT YET OBSERVED:** the next scheduled *build* → *release* pair. That run is the last
  piece of evidence that the refusal is reported as a warning instead of a red failure.
- **DECIDED (owner, 2026-12): option (b)** — accept licence evidence captured and hashed at
  build time, narrowly: one provider policy at a time, exact licence label and licence page,
  a real item page, an access date, a record digest, and a manifest fingerprint that still
  matches. Documented in `docs/LICENCE_EVIDENCE_POLICY.md`. `facts` is untouched: a claim
  still needs a verbatim quote from a publisher page the review can read.
- **DECIDED (owner, 2026-12): option (c)** — source daily Shorts from providers whose licence
  pages a CI runner can read, in the order the evidence supports. Measured on run 47841960172
  (`docs/audit/licence-page-access.txt`): Wikimedia Commons and the Creative Commons deeds read
  from a runner, Pixabay's item and licence pages return HTTP 403, Openverse's site does too.
  `core/licence_access.py` holds that table and ranks every provider; the still-image chain now
  tries Commons first, then Pixabay (policy), then Openverse, and the stock-video pool keeps
  Coverr first because the measurement says its licence page reads. Re-measure with
  `python scripts/check_licence_access.py`.
- **STILL OPEN:** daily Shorts' *clips* still come from Pixabay when `COVERR_API_KEY` is unset,
  because it is the only keyless stock-video provider. That is an operator/sourcing action,
  not a gate: see `docs/LICENCE_EVIDENCE_POLICY.md`.

## A third cause, measured: the review's only request died on a transient error

`docs/audit/diag-release-certification.txt` runs the real rendered review (real Gemini call)
on the real package of run 47817243073:

| Attempt | Result |
|---|---|
| single bare request to `gemini-3.8-flash` | `503 Server Error` → the whole review recorded `ERROR`, `passed: []` |
| after moving onto `core.gemini` (chain + backoff) | `review_models: ["gemini-3.6-flash"]`, `error: null` |

`_review_clip` was the only Gemini caller in the repository not using the shared policy in
`core.gemini` (model chain, failure classification, backoff, usage log). One 503, or one
retired model id, was enough to make certification impossible — which is exactly what ran
every day. The fix changes the transport only: same prompt, same required PASS per dimension.

### What the working review then said

The model reviewed the clip instead of failing, and found a real defect in that particular
Short:

- audio PASS, captions PASS, semantic PASS, assets PASS for all five scenes;
- `facts` PASS for scenes 1–3 and 5, **BLOCKED for scene 4**: *"The narration falsely states
  that exact details on fund utilization are not available, whereas the report explicitly
  states that at least 75% will go toward debt repayment/interest."*

So automatic release now refuses for a reason a human can act on, and would refuse that
build even if every right page had been readable. The remaining distance is content: the
script must not claim information is unavailable when the sourced report states it, and the
Pixabay rights pages of that pre-fix package are unsettled (new builds carry the captured
records from the policy above).

## The first run with the fixed review, and what it refused for

Build `47977039944` (scheduled, 2026-12-08T03:13Z) produced a package the newly merged code
understood: **4 of 4 assets carried a hashed provider record**, the review returned verdicts
(`review_models: ["gemini-3.5-flash-lite"]`, `error: null`), and every scene came back
`semantic=PASS, audio=PASS, captions=PASS, assets=PASS, facts=PASS` with verbatim quotes.

The release still refused, and `docs/audit/diag-release-certification-47977039944.txt` shows
why — a rule, not the content:

- the package lists **S1 and S2**; its scenes carry **no `source_ids`**;
- the reviewer quoted S1 verbatim in every scene (four for four);
- the review required a quote for **every manifest source**, so the unquoted S2 discarded
  `facts`, which in turn discarded `semantic`.

Two corrections followed, both in the review's own verification:

1. a quote may span the publisher page's line wrapping (whitespace layout is ignored; words,
   order and spelling are not);
2. `facts` requires a quote for every source **a scene or claim relies on** — a source the
   story never uses needs no scene quote. Claims keep their own quote check.

With those, the receipt from that same build would have certified: `assets` (captured
records), `audio`, `captions`, `facts` and `semantic` all pass, so `automated review` would
have been `PASS` and the private upload would have been attempted.

Not yet proven: the upload step itself has never executed, because certification has never
passed before now. The next scheduled build is its first run.

## The last gate before an unattended news upload

Run `47989720099` was started from the Actions tab on `main`, built the Tesla/SpaceX news
Short and finished green. Its release run `47992927759` was **skipped**: the guard accepted
scheduled builds only. Nothing was wrong with the package — it was never judged.

The guard now also accepts a hand-started build of the daily news Short
(`.github/workflows/daily-news-auto-short.yml`). Starting that build is the request to publish.
The documentary and general-Shorts builds remain schedule-only, and the kill switch
(`AUTOMATIC_PRIVATE_RELEASE=off`) is unchanged.

Certification itself is untouched. The package is still judged by `evaluate_release`; a
hand-started run whose package does not certify uploads nothing and says which check refused.
