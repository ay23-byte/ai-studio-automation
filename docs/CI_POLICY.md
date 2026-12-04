# CI policy

What runs on every change, what may merge, and what costs money.

## 1. Required checks on every PR to `main`

Workflow `.github/workflows/validate.yml`, all three jobs:

| Job | What it proves |
|---|---|
| `unit-tests` | `compileall`, `unittest discover`, full `pytest`, protected-file manifest, and that `db/studio.sqlite` is not tracked. Installs pinned FFmpeg/FFprobe so real-media tests actually run. |
| `ffmpeg-smoke` | Renders and probes a small video with the same pinned tools. |
| `news-collect-minimal-env` | Runs the news tests with only `requests` + `Pillow`, reproducing the scheduled environment so an optional-provider import cannot break it. |

A pull request merges only when these are green and a human has reviewed it. The agent
that prepared a branch never merges it; the owner does. Do not use auto-merge.

## 2. Protected files

`docs/audit/protected-workflow-manifest.json` freezes workflows and production modules by
SHA-256. If you change a monitored file:

1. change it deliberately,
2. regenerate the manifest (`python scripts/audit/generate_protected_manifest.py`),
3. explain in the PR why each hash changed.

Adding a new file does not invalidate the manifest, but regenerating it records the new
file too. Never regenerate to hide an unintended edit, and never delete entries.

## 3. Cost and provider rules

- Default policy is **zero-paid**. `FREE_ONLY_MODE=1` blocks paid generation.
- Pull requests never receive repository secrets. Fork PRs are refused by the
  documentary resolver outright.
- A provider-backed documentary build runs from a same-repository PR **only** when the
  newest commit message contains `[documentary-run]`, or from the manual "Run workflow"
  form, or the weekly schedule. Do not add the marker to ordinary commits.
- Actions minutes, free-tier quotas and artifact storage are real limits: a documentary
  build has a 300-minute job timeout, the release job 90 minutes.

## 4. Artifacts and retention

- Release evidence (intent, report, decisions, upload result) is uploaded with
  `retention-days: 90`.
- Build workflows upload review packages and diagnostics per their own settings.
- Artifacts are convenience evidence, not permanent storage. Anything that must survive
  belongs in the commit, the `automation-state` branch (JSON only) or a backup archive.
- Never upload secrets, `.env`, databases or personal data as artifacts.

## 5. State and branches

- `automation-state` is a machine-written orphan branch holding JSON only. Only
  `scripts/persist_state.py` writes it; never merge it into `main`.
- `main` must stay deployable. Emergency fixes follow the same test and review path.
- Concurrency groups prevent two release runs for the same source build and cancel
  superseded PR validation runs (main runs are never cancelled).

## 6. Workflows that are not required checks

Documentary production, archival trials, voice audition, footage-source validation,
animation and release workflows are manual, scheduled or marker-triggered. Their
existence is not evidence that they passed, and a skipped job is not a pass. Record the
run URL and conclusion when citing them.

## 7. When CI is red

- Reproduce locally with the pinned tools
  (`bash scripts/ci/install_media_tools.sh` inside Actions, or the manual steps in
  [INSTALLATION.md](INSTALLATION.md)).
- Do not disable, skip or weaken a test to get green, and do not report a skipped test as
  a pass.
- If the failure is a protected-manifest mismatch, treat it as a review signal first.
- If a failure is caused by an external provider or a missing credential, classify it as
  BLOCKED and keep the evidence; do not retry blindly.
