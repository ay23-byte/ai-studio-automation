# Review package and private release

Every production mode (documentary, standard Short, daily-news Short) ends the same way:

```text
build workflow  ->  review package (artifact)  ->  human review in the dashboard  ->  release workflow  ->  PRIVATE upload
```

A build workflow never uploads and never receives YouTube credentials. A release
workflow never builds; it only uploads a package a person has approved item by item.

## Where the rules live

| File | Role |
|---|---|
| `core/review_contract.py` | The single authority: manifest v2, decisions v2, and every release rule (`evaluate_release`). |
| `core/review_dashboard.py` | Builds the self-contained `review_dashboard.html`. |
| `core/review_packaging.py` | Helpers shared by the three packagers. |
| `scripts/package_build_for_review.py` | Build-side step: finds the one build and packages it. |
| `scripts/package_longform_review.py`, `package_standard_short_review.py`, `package_daily_news_review.py` | Translate each pipeline's outputs into the shared package. They copy evidence; they never invent it. |
| `scripts/verify_source_run.py` | Confirms a build run may be released (this repository, a build workflow of that mode, successful, same branch). |
| `scripts/apply_review_decisions.py` | Records decisions in a package after checking them. Writes nothing on refusal. |
| `scripts/release_review_package.py` | Checks everything again, uploads PRIVATE, reads the privacy back, writes the release report. |
| `schemas/production-manifest-v2.schema.json`, `schemas/review-decisions-v2.schema.json` | Document the two file formats; tests check them against real packages. |

## Package layout

```text
shared_review_package/
  video.mp4                        the exact file that would be uploaded
  captions.ass
  production_manifest.json         schema v2: job id, video SHA-256, scenes, assets, sources, claims
  review_dashboard.html            open this in a browser
  review_decisions_template.json   everything "pending"
  review_checklist.json / .md
  package_summary.json             REVIEW_REQUIRED or FAIL, with reasons
  qa/technical.json semantic.json audio.json captions.json assets.json
  preview/frames/frame_*.jpg
  assets/                          the visual used by each scene
  evidence/                        licence register, credits, research ledger, source reports
```

The job id identifies the workflow run and pipeline job (or a local timestamp). Each
package additionally has a random `package_instance_id` included in its fingerprint.
Even a same-run rebuild with identical files and timestamps needs fresh decisions.

## Package status

- `REVIEW_REQUIRED`: the package is complete and waits for a person. The build run is green.
- `FAIL`: automated QA failed. The package is kept for inspection but **cannot be approved**,
  and the build run is red. Typical causes: the video does not decode, the configured narrator
  was unavailable and a robotic fallback voice was used, most visuals are fallback cards,
  the documentary gates (visual consistency, licence register, research ledger) did not pass.

There is no automatic "approved" status. `technical` QA must be `PASS` and cannot be
overridden. The other four reports are at best `REVIEW`: an automated pass is evidence for
the reviewer, not the approval.

## Review

1. Open the build run, download its artifact, unzip it.
2. Open `shared_review_package/review_dashboard.html` (inside `build/job_<id>/`).
3. Watch the whole video. Decide every scene, every asset (open the source, confirm the
   licence), every claim and source, and each QA report. Nothing is pre-selected. Optional
   bulk controls require an explicit attestation and notes for each group; they do not
   remove the obligation to inspect each item or resolve missing evidence.
4. Review and confirm the exact title, description, tags, category and synthetic-media
   disclosure. If disclosure is unspecified, inspect it in YouTube Studio before public
   release; the upload does not assert or verify a value in that case.
5. Enter your name, then **Copy for the release workflow** (or download `review_decisions.json`).

The dashboard works offline and stores progress in the browser. It was tested with an
automated DOM (jsdom); opening it from disk in each real browser has not been tested.

## Release

Run **Release approved documentary (Private)** or **Release approved Short (Private)**:

| Input | Value |
|---|---|
| `source_run_id` | The numeric id of the build run (in the run summary and the URL). Never "latest". |
| `video_sha256` | Shown at the top of the dashboard and in the build run summary. |
| `review_decisions` | The text copied from the dashboard. |
| `review_decisions_path` | Alternative for very large reviews: path of a committed decisions file. |
| `confirm_private_upload` | Tick it after reviewing the exact MP4. It is never pre-ticked. |
| `confirm_prior_attempts_checked` | Check previous attempts and YouTube Studio; tick only if this video is not already uploaded and no outcome is unresolved. It is never pre-ticked. |

The release is refused, and nothing is uploaded, when any of these is true:

- the source run is not a successful build of that mode in this repository on the same branch;
- the run's artifacts do not contain exactly one review package;
- the MP4's SHA-256 differs from the input, the manifest, or the decisions (any re-encode invalidates the approval);
- the decisions belong to another job, are older than the package, are incomplete, or reject anything;
- an asset has unknown origin, no licence evidence, or a search-result page as its source;
- a QA report is `FAIL` or missing;
- `PRIVACY` is not `private`, or a publish time is set;
- the YouTube channel cannot be verified as the configured channel.

After the upload the workflow reads the video back from YouTube and requires privacy
`private`, no schedule, the expected channel and the reviewed title, description, tags,
category and any explicitly specified disclosure. The description carries
`AI-STUDIO-REVIEWED-SHA256:<sha>`; this is an identity marker, **not** a checksum of
YouTube's transcoded copy.

On shared local storage, a lock beside the package serializes its builders, decision
writer and release paths. The package's `upload_intent.json` survives ordinary process
termination; a second content-hash lock and intent under the configured build directory
also guard reviewed uploads through `core.uploader`. These guards depend on all processes
using the same paths, compatible current code and functioning filesystem locks. They are
not power-loss durability guarantees. Stop and upgrade older workers before building or
releasing against the same package: older versions may not use this external lock, or may
use a different internal lock, and mixed-version processes are not serialized. When a
known marker and video ID are confirmed, the existing video may be reused; an unresolved
intent on that storage blocks another insertion through cooperating current paths.

A normal rebuild refuses to overwrite a package containing an upload intent, a legacy
release lock, a release report or an upload result. Preserve those files and choose a new
output directory; do not delete the evidence to bypass recovery. A nonempty directory
that is not a completed review package is also preserved. Any rebuilt package requires
fresh decisions.

**Independent GitHub Actions runners do not automatically restore the prior intent or
share either lock.** Search and uploads-playlist visibility may be delayed or incomplete,
and an interrupted runner might not preserve its evidence artifact. A missing marker is
not proof that no upload occurred, and cross-runner duplicate prevention is not
guaranteed. After any interrupted, failed, or unverified attempt, do not retry blindly:
inspect the prior run's reports/intent and the target channel in YouTube Studio, and
reconcile the known video ID and privacy before deciding what to do next. The prior-attempt
checkbox is a human attestation, not durable coordination. Cross-runner coordination
remains an open safety issue.

Exit codes of `scripts/release_review_package.py`: `0` uploaded and verified private,
`2` blocked before upload, `3` uploaded but verification failed (check YouTube Studio),
`1` error. The workflows attempt to retain `release_report.json`, `release_report.md`,
`youtube-upload-result.json` and `upload_intent.json`; a runner failure may prevent this.

Making a video public is not part of an Actions workflow. Use YouTube Studio or the local
Content Calendar's separate exact-snapshot approval; thumbnail URLs are not reliable image
checksums, so inspect the thumbnail in Studio before approving.

## Local uploads

`python run.py upload`, the local dashboard's "Upload as Private" button, `run_daily.py
--upload-latest` and the news runner all go through `core/publish.py`, whose release gate
now includes a `human_review` check (`core/local_review.py`). It calls the same
`evaluate_release` as the release workflows, so a local upload needs a package for the
exact MP4 and complete decisions from its dashboard:

```bash
python run.py review --id 1                                   # build the package, print the dashboard path
python run.py upload --id 1 --decisions review_decisions.json  # record the decisions, then upload private
```

In the local dashboard the same two steps are under "Human review (required before upload)".
The upload is refused, before any YouTube call, when the package is missing, the decisions
are missing or incomplete, the video was re-rendered after the review, the package was
rebuilt, or the decisions belong to another job. `--dry-run` reports the same block.

## Run it locally

```bash
python scripts/package_build_for_review.py --mode shortform        # after a local build
python scripts/validate_review_package.py build/job_1/shared_review_package
python scripts/apply_review_decisions.py build/job_1/shared_review_package review_decisions.json
python -m pytest tests/test_review_contract.py tests/test_review_release_e2e.py -q
```

## Older packages

Packages with `schema_version: 1` can still be inspected, but they name no job, no video
hash and no reviewer, so they can never be released. Earlier v2 packages with the old
partial fingerprint, or without the package instance ID, caption/QA hashes or metadata
confirmation, must also be rebuilt and reviewed again; old decisions are not silently
migrated. Preserve any release-attempt evidence and rebuild into a new directory.
`manual-youtube-private-upload.yml` is retired and uploads nothing.

## What is not verified

The release workflows, the YouTube upload and the read-back have been tested with a fake
uploader only. They have not been run on GitHub Actions against the real channel.
