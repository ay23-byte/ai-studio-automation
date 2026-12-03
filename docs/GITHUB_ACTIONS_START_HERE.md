# GitHub Actions: start here

Use the **video build** workflow when you want an MP4. The research queue is a separate discovery-only workflow and does not render video.

## Daily news Short — choose the correct workflow


| Your goal | Workflow | What it actually produces |
|---|---|---|
| **Generate a video (use this)** | [Daily news Short](../actions/workflows/daily-news-auto-short.yml) | Eligible story: MP4 and review package. Skipped story: diagnostic artifact. Manual runs enable private release only when **upload** is selected on main. Scheduled builds on main allow private release after QA. |
| Collect possible news topics only | [Research queue — NO VIDEO](../actions/workflows/daily-news-shorts.yml) | JSON candidate queue ZIP only; no script approval, narration, rendering, MP4 or upload |

**Do not run the Research queue expecting a video.** A green research-queue run only means headline collection and its tests completed.

The video-build workflow runs the complete news Short build and creates a review artifact. A successful workflow run should contain the artifact `news-short-auto-<run id>`. If no MP4 is present, inspect the run summary and `run_report.json`; do not treat a green research-only run as a production success.

## Other video builds

| Workflow | Produces |
|---|---|
| [Create a Short](../actions/workflows/make_shorts.yml) | `shorts-review-<run id>` |
| [Create a Documentary](../actions/workflows/make_longform.yml) | `longform-review-<run id>` |

## Review

Download the artifact, open the review dashboard/package, watch the exact MP4 and inspect the source, visual, audio, subtitle and rights checks. Do not approve a video you have not watched.

## Release (private only)

| Workflow | For |
|---|---|
| [Release approved Short (Private)](../actions/workflows/release_shorts_private.yml) | Standard and daily-news Shorts |
| [Release approved documentary (Private)](../actions/workflows/release_documentary_private.yml) | Documentaries |

Enter the build run id, the MP4 SHA-256 from the dashboard and the copied decisions, and tick the confirmation. The video is uploaded as **private** and unscheduled. Publishing is done by you in YouTube Studio.

## Other workflows

Workflows prefixed with **⚙ Internal** are specialist steps, diagnostics, provider checks, experimental renderers, or parts of multi-step handoffs. Do not run them as the normal video-build entry point unless a specific handoff explicitly instructs you to. They do not replace the main video-build workflow. `manual-youtube-private-upload.yml` is retired and uploads nothing.


## Narration pronunciation

The three production workflows read the repository variable `TTS_PRONUNCIATION_MAP`. Set it to a JSON object with exact words or phrases as keys and how you want them spoken as values. For example, `{"Chandrayaan-3":"चंद्रयान तीन","NISAR":"निसार"}`. Use the same setting in your local environment if you render locally. Overrides affect speech. The script and caption text keep their original spellings.

Chatterbox applies a small built-in list of common technical terms when it uses its Hindi language token. English-only Hinglish passages keep the English language token. Listen to your review render for unfamiliar names, acronyms and pacing before release.
