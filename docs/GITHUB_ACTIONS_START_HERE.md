# GitHub Actions: start here

Use the **video build** workflow when you want an MP4. The research queue is a separate discovery-only workflow and does not render video.

## Daily news Short — choose the correct workflow


| Your goal | Workflow | What it actually produces |
|---|---|---|
| **Generate a video (use this)** | [Daily news Short](../.github/workflows/daily-news-auto-short.yml) | Eligible story: MP4 and review package. Skipped story: diagnostic artifact. Scheduled and hand-started runs alike certify and release privately with no human step. No review step and no extra option is involved: the release judges the package. |
| Collect possible news topics only | [Research queue — NO VIDEO](../.github/workflows/daily-news-shorts.yml) | JSON candidate queue ZIP only; no script approval, narration, rendering, MP4 or upload |

**Do not run the Research queue expecting a video.** A green research-queue run only means headline collection and its tests completed.

The video-build workflow runs the complete news Short build and creates a review artifact. A successful workflow run should contain the artifact `news-short-auto-<run id>`. If no MP4 is present, inspect the run summary and `run_report.json`; do not treat a green research-only run as a production success.

## Other video builds

| Workflow | Produces |
|---|---|
| [Create a Short](../.github/workflows/make_shorts.yml) | `shorts-review-<run id>` |
| [Create a Documentary](../.github/workflows/make_longform.yml) | `longform-review-<run id>` |

If documentary generation rejects a parsed draft before a job exists, the build now
attempts to retain each rejected candidate and its claim-integrity report in
`longform-qa-diagnostics-<run id>` (14-day retention). Annotations show issue codes,
not the draft text. These files are **unapproved diagnostics**, not a video, fact check,
or review package. Provider failures before a draft is parsed, abrupt runner loss, or
diagnostic-write failures may leave none. They include generated narration and source
leads; redaction is best-effort, so avoid sensitive input in a public repository and
consider artifact access before sharing.

## Review

Download the artifact, open the review dashboard/package, watch the exact MP4 and inspect the source, visual, audio, subtitle and rights checks. Do not approve a video you have not watched.

## Release (private only)

| Workflow | For |
|---|---|
| [Release approved Short (Private)](../.github/workflows/release_shorts_private.yml) | Standard and daily-news Shorts |
| [Release approved documentary (Private)](../.github/workflows/release_documentary_private.yml) | Documentaries |

Enter the build run id, the MP4 SHA-256 from the dashboard and the copied decisions. Tick the private-upload confirmation and the separate confirmation that you checked prior attempts and YouTube Studio, and found no existing or unresolved upload. The video is uploaded as **private** and unscheduled. Publishing is a separate action in YouTube Studio or through the local calendar's exact-snapshot public approval.

**Before retrying an interrupted or unverified release**, inspect YouTube Studio and the previous run's release report and `upload_intent.json`. Separate Actions runners do not share the local intent ledger, and marker search can be delayed or incomplete: a missing search result does not prove an upload never happened. Do not blindly dispatch another release. See [the recovery limitations](SHARED_REVIEW_PACKAGE.md#release).

## Other workflows

Workflows prefixed with **⚙ Internal** are specialist steps, diagnostics, provider checks, experimental renderers, or parts of multi-step handoffs. Do not run them as the normal video-build entry point unless a specific handoff explicitly instructs you to. They do not replace the main video-build workflow. `manual-youtube-private-upload.yml` is retired and uploads nothing.


## Narration pronunciation

The three production workflows read the repository variable `TTS_PRONUNCIATION_MAP`. Set it to a JSON object with exact words or phrases as keys and how you want them spoken as values. For example, `{"Chandrayaan-3":"चंद्रयान तीन","NISAR":"निसार"}`. Use the same setting in your local environment if you render locally. Overrides affect speech. The script and caption text keep their original spellings.

Chatterbox applies a small built-in list of common technical terms when it uses its Hindi language token. English-only Hinglish passages keep the English language token. Listen to your review render for unfamiliar names, acronyms and pacing before release.
