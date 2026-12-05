# End-to-end acceptance report

Evidence recorded 5 December 2026. The tests use isolated workspaces. The table distinguishes provider-backed builds, local media tests, and simulated YouTube responses. Private upload acceptance requires remote YouTube read-back from an authorized production run. Public publishing requires separate approval.

## Test results

| ID | Expected result | Environment and action | Actual result and evidence | Status |
|---|---|---|---|---|
| A | Build a Short and verify its private upload | GitHub Actions Shorts build and local acceptance tests | A prior review build produced a package. Local pipeline tests exercise release, but a fresh unattended upload for this revision has no recorded read-back. [Shorts build](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47305574500) | PARTIAL |
| B | Render and independently verify the full documentary, then verify private upload | Provider-backed documentary trials in GitHub Actions | GPS retrieved 2 of 8 sources and matched 0 of 16 claims. Lensing retrieved 3 of 8 sources and matched 0 of 15 claims. Both stopped before narration. The Japan run tests the source-audit change. [GPS](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47386753313) · [Lensing](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47387649632) · [Japan](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47472482720) | FAIL |
| C | Recover after a worker interruption without duplicate outputs | Local `tests/test_build_recovery.py` | A simulated documentary render timeout resumed the same job. Runner loss and recovery across fresh runners remain unverified. | PARTIAL |
| D | Reuse validated stage artifacts after resuming | Local `tests/test_build_recovery.py` and the repository checkpoint test suite | Tests cover same-job resume, lock contention, and preservation of existing renders. There is no completed provider-backed interruption drill for an 18-minute build. | PARTIAL |
| E | Prevent a second insert for the same approved version | Local `tests/test_publish_safety.py`, `tests/test_automatic_private_release.py`, and `tests/test_review_release_e2e.py` | Local release and guard tests passed. The YouTube transport uses fixtures. No live duplicate insert was attempted. | PARTIAL |
| F | Disallow unauthorized requests, unsafe inputs, and unauthorized publishing | Local `tests/test_projects_api.py` and `tests/test_publish_safety.py` | Local API authentication and publishing guard tests passed. Review of the full deployed surface remains open. See [Security model](SECURITY.md). | PARTIAL |
| G | Restore a backup into a fresh workspace and verify its contents | Local `tests/test_restore_drill.py` and `tests/test_studio_backup.py` | Isolated restore and media validation passed with test data. A production backup restoration is still unverified. See [Backup and restore](BACKUP_AND_RESTORE.md). | PARTIAL |
| H | Install from scratch and execute a basic production workflow | GitHub Actions clean setup and FFmpeg smoke on the PR #372 merge | The documented dependencies resolved on the runner and the FFmpeg, unit, and minimal-news checks passed. A fresh operator installation followed by a credentialed production build remains unverified. [CI run](https://github.com/ay23-byte/ai-studio-automation/actions/runs/47390549380) | PARTIAL |

## Local commands

Run from the repository root with the dependencies in [Installation](INSTALLATION.md).

```bash
python -m pytest -q
python -m pytest -q tests/test_review_release_e2e.py tests/test_build_recovery.py \
  tests/test_restore_drill.py tests/test_studio_backup.py tests/test_publish_safety.py \
  tests/test_automatic_private_release.py tests/test_projects_api.py
```

The source-audit branch recorded 1,767 passed and 18 skipped in the full suite before the final curated-leads test was added. The focused acceptance command passed 88 tests. The final source and storyboard regression selection passed 114 tests.

## Certification decision

Release certification is open. The Japan trial must produce a playable full-length MP4 with verified source passages, narration, English captions, visual rights and attribution, and a report bound to the rendered file. An unattended private-upload result also requires automated documentary evidence to pass the existing release gate and a verified YouTube response.
